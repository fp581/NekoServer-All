//! The weekly protected app updates' bookkeeping (MONTHLY-MAINTENANCE.md, "Weekly app
//! updates"). The daily check writes down each new version it finds for an app and when it
//! first saw it; the weekly update installs the newest one that has settled (waited
//! `maintenance.settle_days`, 7 by default, so a bad release has time to be reported), or
//! the one you chose "Install at the next update night" for on the dashboard. A waiting
//! version is dropped only when the image goes back to what the app runs; one that a newer
//! build followed is still installed once it has settled. Kept on the SSD, root's only:
//! the found version's settings hold the app's passwords, like its compose files.
use crate::common::{self, Error, Result};
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
};

/// Everything here lives on the SSD, under this folder.
pub(crate) const FOLDER: &str = "backups/updates";
const PENDING: &str = "pending.json";
const APPROVED: &str = "approved.json";
const PENDING_FORMAT: &str = "neko-pending-updates-v1";
const APPROVED_FORMAT: &str = "neko-approved-updates-v1";
pub(crate) const SETTLE_DAYS: u64 = 7;
const DAY: f64 = 86_400.0;

/// The days a new version waits (maintenance.settle_days, 1 to 30; 7 when not set).
pub(crate) fn settle_days(cfg: &Value) -> u64 {
    cfg["maintenance"]["settle_days"]
        .as_u64()
        .filter(|d| (1..=30).contains(d))
        .unwrap_or(SETTLE_DAYS)
}
/// The images a model runs, as one short name: what tells two versions apart.
pub(crate) fn signature(model: &Value) -> String {
    let mut images: Vec<String> = model["services"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(service, v)| format!("{service}={}", v["image"].as_str().unwrap_or("")))
        .collect();
    images.sort();
    common::sha(images.join("\n").as_bytes())[..16].to_string()
}
fn folder(data: &Path) -> PathBuf {
    data.join(FOLDER)
}
/// One writer at a time for pending.json and approved.json: an approval from the
/// dashboard and the check's cleanup after an update each read a file and write it back
/// whole, so two at once would keep only one's change while both said it was saved. The
/// check's own read-modify-write of pending.json runs under the monthly
/// lock, which the update night holds too, so it is not raced by those.
const LOCK: &str = "updates.lock";
pub(crate) fn hold(data: &Path) -> Result<fs::File> {
    hold_for(data, std::time::Duration::from_secs(30))
}
fn hold_for(data: &Path, wait: std::time::Duration) -> Result<fs::File> {
    common::directory(&folder(data), 0o700)?;
    common::lock_wait(&folder(data).join(LOCK), wait)
}
/// Where a found version's settings are kept (its model, an Immich release's files).
pub(crate) fn candidate_folder(data: &Path, app: &str, sig: &str) -> PathBuf {
    folder(data).join("candidates").join(format!("{app}-{sig}"))
}
fn read(path: &Path, format: &str) -> Value {
    let value = common::json(path, 2_000_000);
    if value["format"] == format && value["apps"].is_object() {
        value
    } else {
        json!({"format": format, "apps": {}})
    }
}
/// The versions found and not installed yet (a missing or broken file: none).
pub(crate) fn pending(data: &Path) -> Value {
    read(&folder(data).join(PENDING), PENDING_FORMAT)
}
pub(crate) fn save_pending(data: &Path, pending: &Value) -> Result<()> {
    common::directory(&folder(data), 0o700)?;
    common::atomic_json(&folder(data).join(PENDING), pending)
}
/// The versions you chose to install at the next update night, by app.
pub(crate) fn approved(data: &Path) -> Value {
    read(&folder(data).join(APPROVED), APPROVED_FORMAT)
}
/// "Install at the next update night" for the version `sig` of `app` (the dashboard).
/// Only a version the check found can be chosen.
pub(crate) fn approve(data: &Path, app: &str, sig: &str) -> Result<String> {
    let _held = hold(data)?;
    let found = pending(data);
    let Some(version) = found["apps"][app]
        .as_array()
        .into_iter()
        .flatten()
        .find(|c| c["sig"] == sig)
        .map(|c| c["version"].as_str().unwrap_or("").to_string())
    else {
        return Err(Error::new("This version is no longer waiting to be installed. Press Check for updates to check again."));
    };
    let mut chosen = approved(data);
    chosen["apps"][app] = json!(sig);
    common::directory(&folder(data), 0o700)?;
    common::atomic_json(&folder(data).join(APPROVED), &chosen)?;
    Ok(version)
}
/// Note the version `sig` the check found for `app` (`version`: how it is shown), with
/// when it was first seen; a version already noted keeps its first time. Most images
/// publish a new build every day or two, so keeping only the newest few would never let
/// one wait `settle_days` (each would go before it had). Kept instead (`keeps`): the
/// newest, the oldest one still settling that the update night may install (it is the
/// next to be installed), the newest one that has settled and that the night may install,
/// the newest new major version (it waits for you to choose it, `major_jump`, so it never
/// stands in for one the night installs) and the one you chose to install; the others go,
/// with their downloaded settings. At most five sets of images per app stay on the SSD,
/// and only while a new major waits behind a newer version of the one the app runs.
pub(crate) fn record(
    data: &Path,
    pending: &mut Value,
    app: &str,
    found_now: (&str, &Version),
    now: f64,
    settle_days: u64,
) -> Result<bool> {
    let (sig, version) = found_now;
    let mut found: Vec<Value> = pending["apps"][app].as_array().cloned().unwrap_or_default();
    let new = !found.iter().any(|c| c["sig"] == sig);
    if new {
        let mut row = version.saved();
        row["sig"] = json!(sig);
        row["first_seen"] = json!(now);
        found.push(row);
    }
    let chosen = approved(data)["apps"][app].as_str().map(str::to_string);
    let installable = |c: &Value| !major_jump(pending, app, c);
    let (kept, dropped) = keeps(found, now, settle_days, chosen.as_deref(), &installable);
    for c in dropped {
        remove_candidate(data, app, c["sig"].as_str().unwrap_or(""))?;
    }
    pending["apps"][app] = json!(kept);
    Ok(new)
}
/// Which versions found stay (newest first) and which go (see `record`).
fn keeps(
    mut found: Vec<Value>,
    now: f64,
    settle_days: u64,
    chosen: Option<&str>,
    installable: &dyn Fn(&Value) -> bool,
) -> (Vec<Value>, Vec<Value>) {
    let seen = |c: &Value| c["first_seen"].as_f64().unwrap_or(0.0);
    found.sort_by(|a, b| seen(b).total_cmp(&seen(a)));
    let settled = |c: &Value| now - seen(c) >= settle_days as f64 * DAY;
    let mut wanted: Vec<usize> = vec![0];
    if let Some(i) = found.iter().rposition(|c| !settled(c) && installable(c)) {
        wanted.push(i); // the oldest still settling
    }
    if let Some(i) = found.iter().position(|c| settled(c) && installable(c)) {
        wanted.push(i); // the newest that has settled
    }
    if let Some(i) = found.iter().position(|c| !installable(c)) {
        wanted.push(i); // the newest new major, for you to choose
    }
    if let Some(i) = found
        .iter()
        .position(|c| chosen.is_some_and(|s| c["sig"] == s))
    {
        wanted.push(i);
    }
    let (mut kept, mut dropped) = (vec![], vec![]);
    for (i, c) in found.into_iter().enumerate() {
        if wanted.contains(&i) {
            kept.push(c);
        } else {
            dropped.push(c);
        }
    }
    (kept, dropped)
}
/// What `app` runs now, as the check last saw it (shown on the Updates page).
pub(crate) fn note_installed(pending: &mut Value, app: &str, version: &Version, now: f64) {
    pending["installed"][app] = version.saved();
    pending["installed"][app]["checked_at"] = json!(now);
}
/// A version as the update check shows it, and what kind of words those are.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Version {
    /// How it is shown: the maker's version label ("4.0.15.2941-ls290", "v2.1.0"), or the
    /// day the image was built, in words.
    pub shown: String,
    /// Whether `shown` is the maker's own label, whose leading number is the major version.
    pub labelled: bool,
}
impl Version {
    pub fn label(shown: &str) -> Version {
        Version {
            shown: shown.to_string(),
            labelled: true,
        }
    }
    pub fn built(shown: &str) -> Version {
        Version {
            shown: shown.to_string(),
            labelled: false,
        }
    }
    /// As pending.json keeps it: its words ("version") and their kind beside them
    /// ("version_kind", LABEL or BUILD_DATE, a format).
    pub fn saved(&self) -> Value {
        let kind = if self.labelled { LABEL } else { BUILD_DATE };
        json!({"version": self.shown, "version_kind": kind})
    }
}
/// The kinds of a saved version (pending.json "version_kind"): the maker's label, or the
/// day the image was built.
const LABEL: &str = "label";
const BUILD_DATE: &str = "build_date";
/// The major version of a saved version (a version found, or the one installed): the
/// leading number of its label, none for a build day. A version saved by 2.0.0-rc.13 or
/// earlier has no kind: its words alone, read as those releases read them (a label begins
/// with its number, a build day's words with a letter, "new build of ...").
fn major_of(saved: &Value) -> Option<u64> {
    let words = saved["version"].as_str().unwrap_or("");
    match saved["version_kind"].as_str() {
        Some(BUILD_DATE) => None,
        _ => words
            .trim_start_matches('v')
            .split(|c: char| !c.is_ascii_digit())
            .next()?
            .parse::<u64>()
            .ok(),
    }
}
/// The app runs what the check found: nothing waits for it but Immich's next major, which
/// is looked for beside the releases of the one installed (immich_upgrade.rs) and waits for
/// you to choose it.
pub(crate) fn forget_same_major(data: &Path, pending: &mut Value, app: &str) -> Result<()> {
    let found: Vec<Value> = pending["apps"][app].as_array().cloned().unwrap_or_default();
    let (majors, done): (Vec<Value>, Vec<Value>) = found
        .into_iter()
        .partition(|c| waits_beside(pending, app, c));
    if majors.is_empty() {
        return forget(data, pending, app);
    }
    for c in done {
        remove_candidate(data, app, c["sig"].as_str().unwrap_or(""))?;
    }
    pending["apps"][app] = json!(majors);
    Ok(())
}
/// A newer Immich major, which no release of the major installed takes the place of.
fn waits_beside(pending: &Value, app: &str, found: &Value) -> bool {
    let newer = major_of(found) > major_of(&pending["installed"][app]);
    app == "immich" && newer && major_jump(pending, app, found)
}
/// What the update to the version `sig` needs (immich_upgrade.rs), noted for the Updates page.
pub(crate) fn note_needs(pending: &mut Value, app: &str, sig: &str, needs: Value) {
    let found = pending["apps"][app].as_array_mut().into_iter().flatten();
    for c in found.filter(|c| c["sig"] == sig) {
        c["needs"] = needs.clone();
    }
}
/// Nothing found for `app` waits any more.
pub(crate) fn forget(data: &Path, pending: &mut Value, app: &str) -> Result<()> {
    for c in pending["apps"][app].as_array().cloned().unwrap_or_default() {
        remove_candidate(data, app, c["sig"].as_str().unwrap_or(""))?;
    }
    if let Some(apps) = pending["apps"].as_object_mut() {
        apps.remove(app);
    }
    Ok(())
}
/// Apps switched off since (not in `names`): their versions waiting, with their images,
/// and their rows on the Updates page go.
pub(crate) fn forget_all_but(data: &Path, pending: &mut Value, names: &[String]) -> Result<()> {
    for list in ["apps", "installed"] {
        let gone: Vec<String> = pending[list]
            .as_object()
            .into_iter()
            .flat_map(|apps| apps.keys())
            .filter(|app| !names.contains(app))
            .cloned()
            .collect();
        for app in gone {
            forget(data, pending, &app)?;
            if let Some(installed) = pending["installed"].as_object_mut() {
                installed.remove(&app);
            }
        }
    }
    Ok(())
}
/// After `sig` was installed: the app runs its version, and it and every version found
/// before it are done with; so is every version of an earlier Immich major, whenever it was
/// found, since it can't read the database of the one installed.
pub(crate) fn installed(data: &Path, app: &str, sig: &str) -> Result<()> {
    let _held = hold(data)?;
    let mut found = pending(data);
    let list: Vec<Value> = found["apps"][app].as_array().cloned().unwrap_or_default();
    let this = list.iter().find(|c| c["sig"] == sig);
    if let Some(c) = this.filter(|c| c["version"].is_string()) {
        found["installed"][app] = json!({"version": c["version"], "version_kind": c["version_kind"],
            "checked_at": common::now()});
    }
    let at = this
        .and_then(|c| c["first_seen"].as_f64())
        .unwrap_or(f64::MAX);
    let (done, left): (Vec<Value>, Vec<Value>) = list.into_iter().partition(|c| {
        let before = c["first_seen"].as_f64().unwrap_or(0.0) <= at;
        let passed = app == "immich" && major_of(c) < major_of(&found["installed"][app]);
        passed || (before && !waits_beside(&found, app, c))
    });
    for c in done {
        remove_candidate(data, app, c["sig"].as_str().unwrap_or(""))?;
    }
    found["apps"][app] = json!(left);
    save_pending(data, &found)?;
    drop(_held);
    unchoose(data, app, sig)
}
/// The version `sig` you chose for `app` was installed, or failed its checks: later
/// update nights go back to the newest settled version instead of trying it again.
pub(crate) fn unchoose(data: &Path, app: &str, sig: &str) -> Result<()> {
    let _held = hold(data)?;
    let mut chosen = approved(data);
    if chosen["apps"][app] == sig {
        if let Some(apps) = chosen["apps"].as_object_mut() {
            apps.remove(app);
        }
        common::atomic_json(&folder(data).join(APPROVED), &chosen)?;
    }
    Ok(())
}
fn remove_candidate(data: &Path, app: &str, sig: &str) -> Result<()> {
    if sig.is_empty() || !sig.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Ok(());
    }
    let path = candidate_folder(data, app, sig);
    if fs::symlink_metadata(&path).is_ok() {
        fs::remove_dir_all(common::safe(&path)?)?;
    }
    Ok(())
}
/// Whether the version `found` of `app` (as pending.json keeps it) is a new major version,
/// as the images label their versions ("4.0.15.2941-ls290", "v2.1.0": the leading number,
/// `major_of`). Breaking changes come with a new major, so it is installed only when you
/// choose it on the dashboard, never by itself. Nextcloud has a major rule of its own (its
/// setting), and an image without a version label is not held.
pub(crate) fn major_jump(pending: &Value, app: &str, found: &Value) -> bool {
    let now = &pending["installed"][app];
    app != "nextcloud" && matches!((major_of(now), major_of(found)), (Some(a), Some(b)) if a != b)
}
/// The version of `app` the weekly update installs now, or None: the one you chose to
/// install, else the newest one that has waited `settle_days` and is no new major
/// version. A version whose settings or images are not here any more (`ready`) is
/// passed over.
pub(crate) fn due(
    pending: &Value,
    approved: &Value,
    app: &str,
    now: f64,
    settle_days: u64,
    ready: &dyn Fn(&str) -> bool,
) -> Option<Value> {
    let found = pending["apps"][app].as_array()?;
    let chosen = approved["apps"][app].as_str();
    if let Some(c) = found.iter().find(|c| c["sig"].as_str() == chosen) {
        if ready(c["sig"].as_str().unwrap_or("")) {
            let mut c = c.clone();
            c["approved"] = json!(true);
            return Some(c);
        }
    }
    found
        .iter()
        .filter(|c| settled(c, settle_days, now))
        .filter(|c| !major_jump(pending, app, c))
        .find(|c| ready(c["sig"].as_str().unwrap_or("")))
        .cloned()
}
/// Whether the version `found` has waited `settle_days`.
pub(crate) fn settled(found: &Value, settle_days: u64, now: f64) -> bool {
    now - found["first_seen"].as_f64().unwrap_or(now) >= settle_days as f64 * DAY
}
/// "Update now": exactly the version `sig` you chose on the dashboard, whatever its
/// settling or a version chosen earlier for the update night; None when it is not
/// waiting (or its downloaded settings are gone).
pub(crate) fn exact(
    pending: &Value,
    app: &str,
    sig: &str,
    ready: &dyn Fn(&str) -> bool,
) -> Option<Value> {
    pending["apps"][app]
        .as_array()?
        .iter()
        .find(|c| c["sig"].as_str() == Some(sig) && ready(sig))
        .cloned()
}
/// Whether `sig` looks like a version signature (as `signature` writes them).
pub(crate) fn valid_signature(sig: &str) -> bool {
    (8..=64).contains(&sig.len()) && sig.bytes().all(|c| c.is_ascii_hexdigit())
}
/// The image IDs of every version found and not installed yet: the clean-up after an
/// update must not remove them (the daily check downloaded them for a later night).
pub(crate) fn waiting_images(data: &Path) -> std::collections::BTreeSet<String> {
    let mut out = std::collections::BTreeSet::new();
    let found = pending(data);
    for (app, list) in found["apps"].as_object().into_iter().flatten() {
        for c in list.as_array().into_iter().flatten() {
            let folder = candidate_folder(data, app, c["sig"].as_str().unwrap_or(""));
            out.extend(crate::maintenance::immich_upgrade::saved_image(&folder));
            let saved = common::json(&folder.join("candidate.json"), 64_000);
            for image in saved["images"].as_object().into_iter().flatten() {
                if let Some(image) = image.1.as_str() {
                    out.insert(image.to_string());
                }
            }
        }
    }
    out
}
/// For the dashboard: each app's version now and the versions waiting, with when each
/// installs by itself and whether you chose it (`chosen`: immich_upgrade.rs `choices`).
/// Names, sizes and dates only, never a setting.
pub(crate) fn for_dashboard(data: &Path, settle_days: u64, now: f64, chosen: &Value) -> Value {
    let found = pending(data);
    let mut apps = serde_json::Map::new();
    for (app, seen) in found["installed"].as_object().into_iter().flatten() {
        apps.insert(
            app.clone(),
            json!({"app": app, "installed": common::sanitize(seen["version"].as_str().unwrap_or("")),
                "checked_at": seen["checked_at"].as_f64().map(|t| t.min(now)), "waiting": []}),
        );
    }
    for (app, list) in found["apps"].as_object().into_iter().flatten() {
        let entry = apps.entry(app.clone()).or_insert_with(
            || json!({"app": app, "installed": "", "checked_at": null, "waiting": []}),
        );
        for c in list.as_array().into_iter().flatten() {
            let first = c["first_seen"].as_f64().unwrap_or(now).min(now);
            if let Some(waiting) = entry["waiting"].as_array_mut() {
                waiting.push(json!({
                    "sig": c["sig"],
                    "version": common::sanitize(c["version"].as_str().unwrap_or("")),
                    "first_seen": first,
                    "installs_from": first + settle_days as f64 * DAY,
                    "approved": chosen["apps"][app.as_str()] == c["sig"],
                    "major": major_jump(&found, app, c),
                    "needs": c["needs"],
                }));
            }
        }
    }
    json!({"settle_days": settle_days, "apps": apps.into_iter().map(|(_, v)| v).collect::<Vec<_>>()})
}

/* ---------- NekoServer's own releases (the NekoServer tab) ---------- */

/// Where NekoServer is published, and what the daily check found there (on the SSD).
pub(crate) const RELEASES: &str =
    "https://api.github.com/repos/fp581/NekoServer-All/releases?per_page=30";
const RELEASE_FILE: &str = "nekoserver.json";
/// "v0.43.0" (stable) or "v0.43.0Beta" (beta), as MONTHLY-MAINTENANCE.md says: the
/// numbers, and whether it is a beta. Other spellings real releases were published with
/// are read too ("v0.46.1-beta", "v0.47.0-Beta", "0.47.4-beta" without the v), so they
/// are still recognised. Any other tag (a typo) is no release. The rule is setup's too
/// (shared.json "release_tag", upgrade.py TAG).
pub(crate) fn release_version(tag: &str) -> Option<((u64, u64, u64), bool)> {
    let rule = format!("^(?:{})$", common::SHARED["release_tag"].as_str()?);
    let caps = regex::Regex::new(&rule).ok()?.captures(tag)?;
    let n = |i: usize| caps[i].parse::<u64>().ok();
    Some(((n(1)?, n(2)?, n(3)?), caps.get(4).is_some()))
}
/// A release's rank: its numbers, its stage (0 a beta, 1 a release candidate, 2 the
/// release itself) and the pre-release's own number, so ranks sort as SemVer does:
/// 2.0.0-beta.1 < 2.0.0-beta.2 < 2.0.0-rc.1 < 2.0.0. From a tag or a number ("v2.0.0-beta.2",
/// "1.2.1"); the unnumbered beta tags before 2.0.0 ("v0.46.1-beta") rank as the release
/// of their numbers. setup's rule too (neko_common.tag_rank).
pub(crate) type Rank = (u64, u64, u64, u8, u64);
pub(crate) fn release_rank(text: &str) -> Option<Rank> {
    let rule = format!("^v?(?:{})$", common::SHARED["release_number"].as_str()?);
    if let Some(caps) = regex::Regex::new(&rule).ok()?.captures(text) {
        let n = |i: usize| {
            caps.get(i)
                .map_or(Some(0), |m| m.as_str().parse::<u64>().ok())
        };
        let stage = match caps.get(4).map(|m| m.as_str()) {
            Some("beta") => 0,
            Some(_) => 1,
            None => 2,
        };
        return Some((n(1)?, n(2)?, n(3)?, stage, n(5)?));
    }
    let ((major, minor, patch), beta) = release_version(text)?;
    // From 2.0.0 every beta is numbered: an unnumbered or mistyped beta tag there
    // ("v2.0.0-Beta.3") ranks before every numbered one, never as the release itself.
    let stage = if beta && (major, minor, patch) >= (2, 0, 0) {
        0
    } else {
        2
    };
    Some((major, minor, patch, stage, 0))
}
/// The release channel (maintenance.nekoserver_channel): "stable" (the default) offers
/// stable releases only, "beta" stable and beta releases.
pub(crate) fn channel(cfg: &Value) -> &'static str {
    match cfg["maintenance"]["nekoserver_channel"].as_str() {
        Some("beta") => "beta",
        _ => "stable",
    }
}
/// The channel chosen with "Join the beta" or "Leave the beta" on the Updates page, kept
/// next to the release check. It is the newer choice, so it wins over the settings file:
/// setup run again from a folder whose my-config.json still says "stable" never undoes
/// it (release_folder.py reads this file too).
const CHANNEL_FILE: &str = "release-channel.json";
fn chosen(data: &Path) -> Option<&'static str> {
    match common::json(&folder(data).join(CHANNEL_FILE), 4_000)["channel"].as_str() {
        Some("beta") => Some("beta"),
        Some("stable") => Some("stable"),
        _ => None,
    }
}
/// The server's channel: the one chosen on the dashboard, else the settings file's.
pub(crate) fn server_channel(cfg: &Value, data: &Path) -> &'static str {
    chosen(data).unwrap_or_else(|| channel(cfg))
}
/// Keeps the channel chosen on the dashboard ("beta" or "stable").
pub(crate) fn choose_channel(data: &Path, channel: &str, now: f64) -> Result<()> {
    common::directory(&folder(data), 0o700)?;
    common::atomic_json(
        &folder(data).join(CHANNEL_FILE),
        &json!({"format": "neko-release-channel-v1", "channel": channel, "chosen_at": now}),
    )
}
/// Whether the release `tag` is a beta or a release candidate.
fn pre_release(tag: &str) -> bool {
    release_version(tag).is_some_and(|(_, beta)| beta)
}
/// The newest release newer than `current` on `channel`, from GitHub's list: never a
/// draft, never a tag outside the channels, and on the stable channel never a beta (nor
/// a release GitHub marks as a pre-release). Only a newer rank is offered (release_rank):
/// from 2.0.0 each beta and release candidate is numbered and keeps its own folder
/// (`installer/releases/v2.0.0-rc.13`, the way back), so a server on 2.0.0-beta.1 is
/// offered 2.0.0-beta.2, then 2.0.0-rc.1, then 2.0.0. The betas before 2.0.0 were not
/// numbered and shared their release's folder: of an old beta and the release of the
/// same numbers, the release is chosen, and neither is offered to a server on them.
pub(crate) fn newest_release(releases: &Value, channel: &str, current: &str) -> Option<Value> {
    // Of an old beta and a release of the same numbers ("v0.47.0-Beta", "v0.47.0"), the release.
    let now = (release_rank(current)?, true);
    releases
        .as_array()?
        .iter()
        .filter(|r| r["draft"] != true)
        .filter_map(|r| {
            let tag = r["tag_name"].as_str()?;
            let (_, beta) = release_version(tag)?;
            let allowed = channel == "beta" || (!beta && r["prerelease"] != true);
            let rank = (release_rank(tag)?, !beta);
            (allowed && rank.0 > now.0).then_some((rank, r))
        })
        .max_by(|a, b| a.0.cmp(&b.0))
        .map(|(_, r)| {
            json!({
                "tag": r["tag_name"],
                "name": common::sanitize(r["name"].as_str().unwrap_or("")),
                "published_at": r["published_at"],
                "notes": r["html_url"],
            })
        })
}
/// Note what the check found: the newest release offered (or none).
pub(crate) fn save_release(
    data: &Path,
    channel: &str,
    available: Option<Value>,
    now: f64,
) -> Result<()> {
    common::directory(&folder(data), 0o700)?;
    // When the check first found the release offered: the update night installs it once
    // it has waited the settle days from then, as an app's new version does.
    let before = common::json(&folder(data).join(RELEASE_FILE), 64_000);
    let available = available.map(|mut found| {
        let seen = before["available"]["first_seen"]
            .as_f64()
            .filter(|_| before["available"]["tag"] == found["tag"]);
        found["first_seen"] = json!(seen.unwrap_or(now));
        found
    });
    common::atomic_json(
        &folder(data).join(RELEASE_FILE),
        &json!({"format": "neko-release-check-v1", "channel": channel, "available": available, "checked_at": now}),
    )
}
/// Whether the update night installs NekoServer's new releases by itself
/// (maintenance.nekoserver_auto_upgrade; on unless it is false).
pub(crate) fn auto_upgrade(cfg: &Value) -> bool {
    cfg["maintenance"]["nekoserver_auto_upgrade"] != false
}
/// The release the update night upgrades to, or None: the one offered, once it has
/// waited the settle days since the check first found it. Pressing Upgrade NekoServer on
/// the dashboard does not wait.
pub(crate) fn release_due(cfg: &Value, data: &Path, now: f64) -> Option<String> {
    release_due_for(cfg, data, now, crate::VERSION)
}
fn release_due_for(cfg: &Value, data: &Path, now: f64, current: &str) -> Option<String> {
    if !auto_upgrade(cfg) {
        return None;
    }
    let shown = release_shown(data, current);
    let tag = shown["available"]["tag"].as_str()?;
    if put_back(data, tag) {
        return None;
    }
    let saved = common::json(&folder(data).join(RELEASE_FILE), 64_000);
    let first_seen = saved["available"]["first_seen"].as_f64()?;
    (now - first_seen >= settle_days(cfg) as f64 * DAY).then(|| tag.to_string())
}
/// Whether the last upgrade to `tag` failed and was put back. The update night does not
/// try such a release again: it did, every week, each time building it, running two
/// setups and restarting every app twice. The Upgrade button still installs it. One that
/// changed nothing (refused, or its download failed) is tried again, unless an earlier try
/// at it was put back or it waits for setup in a terminal (upgrade.py reported).
pub(crate) fn put_back(data: &Path, tag: &str) -> bool {
    let last = common::json(
        &data.join("reports/jobs/upgrade.json"),
        common::REPORT_LIMIT,
    );
    last["tag"] == tag
        && ["partial", "fail"].contains(&last["status"].as_str().unwrap_or(""))
        && (last["nothing_changed"] != true || last["put_back_before"] == true)
}
/// Whether the last upgrade to `tag` was refused before it changed anything (a restart
/// waiting, a full SSD) and the system updates have not run since: the update night then
/// runs the weekly security updates instead, so a release refused every week never stops
/// them, and the restart they bring may be what the release waits for.
pub(crate) fn refused_since_system_updates(data: &Path, tag: &str) -> bool {
    let report = |job: &str| {
        common::json(
            &data.join(format!("reports/jobs/{job}.json")),
            common::REPORT_LIMIT,
        )
    };
    let (last, system) = (report("upgrade"), report("system_updates"));
    last["tag"] == tag
        && last["nothing_changed"] == true
        && last["finished_at"].as_f64() > system["finished_at"].as_f64()
}
/// What the NekoServer tab shows: names, dates and a link only.
pub(crate) fn release_for_dashboard(data: &Path) -> Value {
    release_shown(data, crate::VERSION)
}
/// The same, for a server running `current`: a release is offered only while it is newer.
/// The daily check's note stays until its next run, so right after an upgrade it may
/// still name the release now running; that one must not be offered again.
fn release_shown(data: &Path, current: &str) -> Value {
    let saved = common::json(&folder(data).join(RELEASE_FILE), 64_000);
    if saved["format"] != "neko-release-check-v1" {
        // No release check yet (a new server, one offline): the channel chosen is said all
        // the same, so the button never offers "Join the beta" to a server that joined.
        return chosen(data).map_or_else(|| json!({}), |c| json!({"channel": c}));
    }
    let notes = saved["available"]["notes"]
        .as_str()
        .filter(|u| u.starts_with("https://github.com/fp581/NekoServer-All/releases/"));
    // Left the beta since the check: the beta it found is not offered any more.
    let channel = chosen(data).map_or_else(|| saved["channel"].clone(), |c| json!(c));
    let allowed = |tag: &&str| newer(tag, current) && (channel == "beta" || !pre_release(tag));
    json!({
        "channel": channel,
        "checked_at": saved["checked_at"],
        "available": saved["available"]["tag"].as_str().filter(allowed).map(|tag| json!({
            "tag": tag,
            "name": saved["available"]["name"],
            "published_at": saved["available"]["published_at"],
            "first_seen": saved["available"]["first_seen"],
            "notes": notes,
        })),
    })
}
/// The release the check offered, when `tag` is it: what the dashboard may start.
pub(crate) fn offered(data: &Path, tag: &str) -> bool {
    offered_to(data, tag, crate::VERSION)
}
fn offered_to(data: &Path, tag: &str, current: &str) -> bool {
    release_shown(data, current)["available"]["tag"] == tag
}
/// Whether the release `tag` is newer than the version `current` (2.0.0-beta.2 is newer
/// than 2.0.0-beta.1).
fn newer(tag: &str, current: &str) -> bool {
    match (release_rank(tag), release_rank(current)) {
        (Some(release), Some(running)) => release > running,
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn scratch(name: &str) -> PathBuf {
        let p =
            crate::testkit::temp_dir().join(format!("neko-updates-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&p);
        fs::create_dir_all(&p).unwrap();
        p
    }
    const NOW: f64 = 1_800_000_000.0;
    #[test]
    fn the_update_night_upgrades_to_a_release_once_it_has_waited() {
        let data = scratch("release-due");
        let found = || Some(json!({"tag": "v1.3.0", "name": "", "published_at": "", "notes": ""}));
        let cfg = json!({"maintenance": {}});
        save_release(&data, "stable", found(), NOW).unwrap();
        assert_eq!(release_due_for(&cfg, &data, NOW + 6.0 * DAY, "1.2.1"), None);
        // A later check keeps when the release was first found.
        save_release(&data, "stable", found(), NOW + 3.0 * DAY).unwrap();
        assert_eq!(
            release_due_for(&cfg, &data, NOW + 7.0 * DAY, "1.2.1").as_deref(),
            Some("v1.3.0")
        );
        // Tried once and put back: not again by itself (the Upgrade button still can).
        let report = data.join("reports/jobs/upgrade.json");
        std::fs::create_dir_all(report.parent().unwrap()).unwrap();
        std::fs::write(&report, r#"{"tag": "v1.3.0", "status": "partial"}"#).unwrap();
        assert_eq!(release_due_for(&cfg, &data, NOW + 7.0 * DAY, "1.2.1"), None);
        // Refused, or its download failed: nothing changed, so it is still due. The update
        // night runs the security updates instead until they have run since, then the release.
        std::fs::write(
            &report,
            r#"{"tag": "v1.3.0", "status": "partial", "nothing_changed": true}"#,
        )
        .unwrap();
        assert!(!refused_since_system_updates(&data, "v1.3.0"));
        let refused =
            r#"{"tag": "v1.3.0", "status": "partial", "nothing_changed": true, "finished_at": 5}"#;
        std::fs::write(&report, refused).unwrap();
        assert_eq!(
            release_due_for(&cfg, &data, NOW + 7.0 * DAY, "1.2.1").as_deref(),
            Some("v1.3.0")
        );
        assert!(refused_since_system_updates(&data, "v1.3.0"));
        // Refused after an earlier try was put back: still left alone.
        let again = r#"{"tag": "v1.3.0", "status": "partial", "nothing_changed": true, "put_back_before": true}"#;
        std::fs::write(&report, again).unwrap();
        assert_eq!(release_due_for(&cfg, &data, NOW + 7.0 * DAY, "1.2.1"), None);
        std::fs::write(&report, refused).unwrap();
        let system = data.join("reports/jobs/system_updates.json");
        std::fs::write(&system, r#"{"status": "pass", "finished_at": 6}"#).unwrap();
        assert!(!refused_since_system_updates(&data, "v1.3.0"));
        std::fs::remove_file(&system).unwrap();
        std::fs::write(&report, r#"{"tag": "v1.2.9", "status": "partial"}"#).unwrap();
        assert_eq!(
            release_due_for(&cfg, &data, NOW + 7.0 * DAY, "1.2.1").as_deref(),
            Some("v1.3.0")
        );
        std::fs::remove_file(&report).unwrap();
        // Switched off, or already running it: never.
        let off = json!({"maintenance": {"nekoserver_auto_upgrade": false}});
        assert_eq!(
            release_due_for(&off, &data, NOW + 30.0 * DAY, "1.2.1"),
            None
        );
        assert_eq!(
            release_due_for(&cfg, &data, NOW + 30.0 * DAY, "1.3.0"),
            None
        );
        // A newer release found waits again from when it was found.
        let newer = Some(json!({"tag": "v1.4.0", "name": "", "published_at": "", "notes": ""}));
        save_release(&data, "stable", newer, NOW + 8.0 * DAY).unwrap();
        assert_eq!(release_due_for(&cfg, &data, NOW + 9.0 * DAY, "1.2.1"), None);
        let _ = fs::remove_dir_all(&data);
    }
    #[test]
    fn update_now_installs_the_version_shown_not_one_chosen_earlier() {
        let found = json!({"apps": {"jellyfin": [
            {"sig": "bbbbbbbb", "version": "10.11.2", "first_seen": NOW},
            {"sig": "aaaaaaaa", "version": "10.11.1", "first_seen": NOW - 8.0 * DAY},
        ]}});
        let chosen = json!({"apps": {"jellyfin": "aaaaaaaa"}});
        let ready = |_: &str| true;
        // The update night's selector prefers the one chosen for the night...
        assert_eq!(
            due(&found, &chosen, "jellyfin", NOW, 0, &ready).unwrap()["sig"],
            "aaaaaaaa"
        );
        // ...but Update now installs exactly the newer one you pressed it for.
        assert_eq!(
            exact(&found, "jellyfin", "bbbbbbbb", &ready).unwrap()["version"],
            "10.11.2"
        );
        assert!(exact(&found, "jellyfin", "cccccccc", &ready).is_none());
        assert!(exact(&found, "jellyfin", "bbbbbbbb", &|s: &str| s != "bbbbbbbb").is_none());
        assert!(valid_signature("0123abcd") && !valid_signature("../x") && !valid_signature("abc"));
    }
    /// Immich 3's fixes come and go while Immich 4 waits for the owner; once Immich 4 is
    /// installed, nothing of Immich 3 waits any more.
    #[test]
    fn immichs_next_major_waits_beside_the_fixes_of_the_one_installed() {
        let data = scratch("immich-major");
        let mut found = pending(&data);
        let (fix, major) = (Version::label("v3.4.4"), Version::label("v4.0.1"));
        note_installed(&mut found, "immich", &Version::label("v3.4.3"), NOW);
        let old = NOW - 9.0 * DAY;
        record(&data, &mut found, "immich", ("aaaaaaaa", &major), old, 7).unwrap();
        note_needs(&mut found, "immich", "aaaaaaaa", json!({"minutes": 25}));
        record(
            &data,
            &mut found,
            "immich",
            ("bbbbbbbb", &fix),
            old + DAY,
            7,
        )
        .unwrap();
        save_pending(&data, &found).unwrap();
        let sigs = |found: &Value| -> Vec<String> {
            let rows = found["apps"]["immich"]
                .as_array()
                .cloned()
                .unwrap_or_default();
            let sig = |row: &Value| row["sig"].as_str().unwrap().to_string();
            rows.iter().map(sig).collect()
        };
        // The night installs the fix, never the major.
        let none = json!({"apps": {}});
        let tonight = due(&found, &none, "immich", NOW, 7, &|_| true).unwrap();
        assert_eq!(tonight["sig"], "bbbbbbbb");
        installed(&data, "immich", "bbbbbbbb").unwrap();
        let mut found = pending(&data);
        assert_eq!(sigs(&found), ["aaaaaaaa"]);
        // The check finds the fix running: the major still waits, with what it needs.
        forget_same_major(&data, &mut found, "immich").unwrap();
        save_pending(&data, &found).unwrap();
        let page = for_dashboard(&data, 7, NOW, &none);
        let row = &page["apps"][0]["waiting"][0];
        assert_eq!(
            (&row["major"], &row["needs"]["minutes"]),
            (&json!(true), &json!(25))
        );
        // Another app's list is emptied as always.
        record(&data, &mut found, "radarr", ("cccccccc", &major), NOW, 7).unwrap();
        forget_same_major(&data, &mut found, "radarr").unwrap();
        assert!(found["apps"]["radarr"].is_null());
        // A later fix of Immich 3, found after Immich 4: it goes too once Immich 4 runs.
        let later = Version::label("v3.4.5");
        record(&data, &mut found, "immich", ("dddddddd", &later), NOW, 7).unwrap();
        save_pending(&data, &found).unwrap();
        installed(&data, "immich", "aaaaaaaa").unwrap();
        assert!(sigs(&pending(&data)).is_empty());
        let _ = fs::remove_dir_all(&data);
    }
    #[test]
    fn a_new_version_waits_its_settling_days_unless_you_choose_it() {
        let data = scratch("settle");
        let mut found = pending(&data);
        assert!(record(
            &data,
            &mut found,
            "jellyfin",
            ("aaaa", &Version::label("10.11.1")),
            NOW - 8.0 * DAY,
            7
        )
        .unwrap());
        assert!(record(
            &data,
            &mut found,
            "jellyfin",
            ("bbbb", &Version::label("10.11.2")),
            NOW - 2.0 * DAY,
            7
        )
        .unwrap());
        // Seen again: it keeps the day it was first seen.
        assert!(!record(
            &data,
            &mut found,
            "jellyfin",
            ("bbbb", &Version::label("10.11.2")),
            NOW,
            7
        )
        .unwrap());
        save_pending(&data, &found).unwrap();
        let ready = |_: &str| true;
        let none = json!({"apps": {}});
        // The newest that has settled: 10.11.1 (8 days), not 10.11.2 (2 days).
        let due_now = due(&found, &none, "jellyfin", NOW, 7, &ready).unwrap();
        assert_eq!(due_now["sig"], "aaaa");
        // With 1 settling day, 10.11.2 (2 days) has settled too, and is the newest.
        assert_eq!(
            due(&found, &none, "jellyfin", NOW, 1, &ready).unwrap()["sig"],
            "bbbb"
        );
        // Chosen on the dashboard: installed at the next night, settled or not.
        assert_eq!(approve(&data, "jellyfin", "bbbb").unwrap(), "10.11.2");
        let chosen = approved(&data);
        let picked = due(&found, &chosen, "jellyfin", NOW, 7, &ready).unwrap();
        assert_eq!(
            (picked["sig"].as_str(), picked["approved"].as_bool()),
            (Some("bbbb"), Some(true))
        );
        // Only a version the check found can be chosen.
        assert!(approve(&data, "jellyfin", "cccc").is_err());
        // Two approvals one after the other, each under the lock: both choices survive.
        let mut found = pending(&data);
        record(
            &data,
            &mut found,
            "sonarr",
            ("dddd", &Version::label("4.0.1")),
            NOW,
            7,
        )
        .unwrap();
        save_pending(&data, &found).unwrap();
        approve(&data, "sonarr", "dddd").unwrap();
        assert_eq!(approved(&data)["apps"]["jellyfin"], "bbbb");
        assert_eq!(approved(&data)["apps"]["sonarr"], "dddd");
        // While another writer holds the lock, an approval waits instead of writing over it.
        let held = hold(&data).unwrap();
        assert!(hold_for(&data, std::time::Duration::from_millis(50)).is_err());
        drop(held);
        hold_for(&data, std::time::Duration::from_millis(50)).unwrap();
        // Every writer of approved.json takes the lock.
        let source = include_str!("updates.rs");
        for name in ["pub(crate) fn approve(", "pub(crate) fn unchoose("] {
            let body = &source[source.find(name).unwrap()..];
            let body = &body[..body.find("\n}\n").unwrap()];
            assert!(body.contains("hold(data)?"), "{name}");
        }
        // A chosen version that failed is chosen no more: the newest settled one is due
        // again, and another app's choice stays.
        unchoose(&data, "sonarr", "eeee").unwrap();
        unchoose(&data, "jellyfin", "bbbb").unwrap();
        let chosen = approved(&data);
        assert_eq!(
            due(&found, &chosen, "jellyfin", NOW, 7, &ready).unwrap()["sig"],
            "aaaa"
        );
        assert_eq!(chosen["apps"]["sonarr"], "dddd");
        assert!(
            include_str!("maintenance.rs").contains("crate::updates::unchoose(data, &app, &sig)?;")
        );
        // Settings or images gone: passed over.
        assert!(due(&found, &none, "jellyfin", NOW, 7, &|s: &str| s != "aaaa").is_none());
        // Nothing waits for an app with nothing found.
        assert!(due(&found, &none, "immich", NOW, 7, &ready).is_none());
        // A new major version waits for you, however long it has settled; a version of
        // the major it runs still goes in by itself, and so does the major you chose.
        let mut found = pending(&data);
        note_installed(
            &mut found,
            "radarr",
            &Version::label("5.2.6.9671-ls250"),
            NOW,
        );
        let (major, minor) = (
            ("ffff", &Version::label("6.0.0.1-ls1")),
            ("abab", &Version::label("5.2.7.1-ls251")),
        );
        record(&data, &mut found, "radarr", major, NOW - 9.0 * DAY, 7).unwrap();
        save_pending(&data, &found).unwrap();
        assert!(due(&found, &none, "radarr", NOW, 7, &ready).is_none());
        let page = for_dashboard(&data, 7, NOW, &approved(&data));
        let radarr = page["apps"]
            .as_array()
            .unwrap()
            .iter()
            .find(|a| a["app"] == "radarr");
        assert_eq!(radarr.unwrap()["waiting"][0]["major"], true);
        record(&data, &mut found, "radarr", minor, NOW - 8.0 * DAY, 7).unwrap();
        save_pending(&data, &found).unwrap();
        let first = due(&found, &none, "radarr", NOW, 7, &ready).unwrap();
        assert_eq!(first["sig"], "abab");
        approve(&data, "radarr", "ffff").unwrap();
        let chosen = due(&found, &approved(&data), "radarr", NOW, 7, &ready).unwrap();
        assert_eq!(chosen["sig"], "ffff");
        // Nextcloud keeps its own major rule; an image with no version label is not held.
        note_installed(&mut found, "nextcloud", &Version::label("31.0.6"), NOW);
        let step = Version::label("32 (a new major version you approved)");
        assert!(!major_jump(&found, "nextcloud", &step.saved()));
        let built = Version::built("new build of 2026-12-01");
        assert!(!major_jump(&found, "sonarr", &built.saved()));
        // A build day is never a major version, however it is worded.
        note_installed(&mut found, "sonarr", &Version::label("4.0.1"), NOW);
        let reworded = Version::built("2026-12-01 build");
        assert!(!major_jump(&found, "sonarr", &reworded.saved()));
        assert!(major_jump(
            &found,
            "sonarr",
            &Version::label("5.0.0").saved()
        ));
        // A version saved by 2.0.0-rc.13 or earlier, with no kind: its words, as then.
        let old = |words: &str| json!({"version": words});
        assert!(!major_jump(
            &found,
            "sonarr",
            &old("new build of 2026-12-01")
        ));
        assert!(major_jump(&found, "sonarr", &old("5.0.0")));
        let _ = fs::remove_dir_all(data);
    }
    /// Every order in which builds of the major Radarr runs (5) and of a new major (6, which
    /// waits for you) arrive two days apart: whenever the night would install a version
    /// found, one is still kept, and at each check the one it would install is kept itself.
    /// The newest settled version used to be kept whatever its major, so once a new major
    /// had settled, the older version of 5 the night would install was dropped.
    #[test]
    fn the_version_the_night_would_install_is_always_kept() {
        let data = scratch("installable");
        let none = json!({"apps": {}});
        let ready = |_: &str| true;
        for builds in 1..=6u32 {
            for majors in 0..1u32 << builds {
                let mut kept = pending(&data);
                note_installed(&mut kept, "radarr", &Version::label("5.0.0.1-ls1"), NOW);
                let mut all = kept.clone();
                all["apps"]["radarr"] = json!([]);
                for build in 0..builds {
                    let major = if majors >> build & 1 == 1 { 6 } else { 5 };
                    let (sig, version) =
                        (format!("{build:04}"), format!("{major}.{build}.0.1-ls1"));
                    let seen = NOW + f64::from(build) * 2.0 * DAY;
                    record(
                        &data,
                        &mut kept,
                        "radarr",
                        (&sig, &Version::label(&version)),
                        seen,
                        7,
                    )
                    .unwrap();
                    all["apps"]["radarr"]
                        .as_array_mut()
                        .unwrap()
                        .push(json!({"sig": sig, "version": version, "first_seen": seen}));
                    let at = |now: f64| {
                        (
                            due(&kept, &none, "radarr", now, 7, &ready).map(|c| c["sig"].clone()),
                            due(&all, &none, "radarr", now, 7, &ready).map(|c| c["sig"].clone()),
                        )
                    };
                    // The newest new major stays for you to choose.
                    let sigs = |p: &Value| -> Vec<Value> {
                        p["apps"]["radarr"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .map(|c| c["sig"].clone())
                            .collect()
                    };
                    if let Some(major) = (0..=build).rev().find(|b| majors >> b & 1 == 1) {
                        assert!(sigs(&kept).contains(&json!(format!("{major:04}"))));
                    }
                    let (kept_now, all_now) = at(seen);
                    assert_eq!(
                        kept_now, all_now,
                        "builds {builds}, majors {majors:b}, at build {build}"
                    );
                    for later in 1..=20 {
                        let (kept_then, all_then) = at(seen + f64::from(later) * DAY);
                        assert_eq!(
                            kept_then.is_some(),
                            all_then.is_some(),
                            "builds {builds}, majors {majors:b}, {later} days after build {build}"
                        );
                    }
                }
            }
        }
        let _ = fs::remove_dir_all(data);
    }
    #[test]
    fn an_installed_version_and_those_before_it_are_done_with() {
        let data = scratch("installed");
        let mut found = pending(&data);
        for (sig, at) in [("aaaa", 30.0), ("bbbb", 20.0), ("cccc", 10.0)] {
            record(
                &data,
                &mut found,
                "immich",
                (sig, &Version::label(sig)),
                NOW - at * DAY,
                7,
            )
            .unwrap();
            fs::create_dir_all(candidate_folder(&data, "immich", sig)).unwrap();
        }
        save_pending(&data, &found).unwrap();
        approve(&data, "immich", "bbbb").unwrap();
        installed(&data, "immich", "bbbb").unwrap();
        let left = pending(&data);
        let sigs: Vec<&str> = left["apps"]["immich"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| c["sig"].as_str().unwrap())
            .collect();
        assert_eq!(sigs, ["cccc"]);
        assert!(!candidate_folder(&data, "immich", "aaaa").exists());
        assert!(candidate_folder(&data, "immich", "cccc").exists());
        assert!(approved(&data)["apps"]["immich"].is_null());
        // The Updates page shows the version installed at once, not at the next check.
        assert_eq!(
            for_dashboard(&data, 7, NOW, &approved(&data))["apps"][0]["installed"],
            "bbbb"
        );
        // A new build every day (most images): the one waiting longest is kept until it
        // has settled, so an update night always finds one (keeping only the newest few,
        // all younger than the settling days, would never install anything).
        let mut found = pending(&data);
        let mut due_on = None;
        for day in 0..12 {
            let now = NOW + day as f64 * DAY;
            record(
                &data,
                &mut found,
                "sonarr",
                (&format!("{day:04}"), &Version::label("x")),
                now,
                7,
            )
            .unwrap();
            assert!(found["apps"]["sonarr"].as_array().unwrap().len() <= 4);
            if due_on.is_none()
                && due(
                    &found,
                    &json!({"apps": {}}),
                    "sonarr",
                    now,
                    7,
                    &|_: &str| true,
                )
                .is_some()
            {
                due_on = Some(day);
            }
        }
        assert_eq!(due_on, Some(7));
        // The version you chose stays too, however old.
        approve(&data, "sonarr", "0000").ok();
        forget(&data, &mut found, "sonarr").unwrap();
        assert!(found["apps"]["sonarr"].is_null());
        // An app switched off: its version waiting and its row go; the others stay.
        let mut found = json!({"apps": {"lidarr": [{"sig": "ab"}], "radarr": [{"sig": "cd"}]},
            "installed": {"lidarr": {"version": "1"}, "radarr": {"version": "2"}, "bazarr": {}}});
        let folder = candidate_folder(&data, "lidarr", "ab");
        fs::create_dir_all(&folder).unwrap();
        forget_all_but(&data, &mut found, &["radarr".to_string()]).unwrap();
        assert_eq!(
            found,
            json!({"apps": {"radarr": [{"sig": "cd"}]}, "installed": {"radarr": {"version": "2"}}})
        );
        assert!(!folder.exists());
        let _ = fs::remove_dir_all(data);
    }
    #[test]
    fn a_server_that_chose_no_channel_is_offered_stable_releases_only() {
        let release = |tag: &str, beta: bool| json!({"tag_name": tag, "prerelease": beta});
        let list = json!([
            release("v1.0.1-beta", true),
            release("v1.0.1", false),
            release("v1.0.2-beta", true),
            release("v1.0.0", false),
        ]);
        // A 0.52.3 server whose settings say "beta" (as older templates set it) is
        // offered 1.0.0, the stable release.
        let beta = json!({"maintenance": {"nekoserver_channel": "beta"}});
        assert_eq!(
            newest_release(&json!([release("v1.0.0", false)]), channel(&beta), "0.52.3").unwrap()
                ["tag"],
            "v1.0.0"
        );
        // 1.0.0 with no channel chosen: 1.0.1, never a beta.
        assert_eq!(
            newest_release(&list, channel(&json!({"maintenance": {}})), "1.0.0").unwrap()["tag"],
            "v1.0.1"
        );
        // An owner who chose "beta" is offered the newest beta.
        assert_eq!(
            newest_release(&list, channel(&beta), "1.0.0").unwrap()["tag"],
            "v1.0.2-beta"
        );
        // The settings that come with NekoServer choose stable.
        let template: Value = serde_json::from_str(include_str!("../../config.json")).unwrap();
        assert_eq!(channel(&template), "stable");
    }

    #[test]
    fn only_a_release_on_your_channel_and_newer_than_this_one_is_offered() {
        let list = json!([
            {"tag_name": "v0.44.0Beta", "draft": true, "prerelease": true},
            {"tag_name": "v0.43.1Beta", "prerelease": true, "html_url": "https://github.com/fp581/NekoServer-All/releases/tag/v0.43.1Beta"},
            {"tag_name": "v0.43.0", "prerelease": false},
            {"tag_name": "v0.42.0Bata", "prerelease": false},
            {"tag_name": "V0.50.0Beta", "prerelease": false},
            {"tag_name": "v0.41.0Beta", "prerelease": true},
            {"tag_name": "v0.42.0-beta", "prerelease": false},
        ]);
        // A tag like "v0.46.1-beta" is a beta even when GitHub does not mark it as a
        // pre-release, so the stable channel never gets it.
        assert_eq!(release_version("v0.46.1-beta"), Some(((0, 46, 1), true)));
        // Tags without the v, or with a capital "Beta", are read too.
        assert_eq!(release_version("0.47.4-beta"), Some(((0, 47, 4), true)));
        assert_eq!(release_version("v0.47.0-Beta"), Some(((0, 47, 0), true)));
        assert_eq!(release_version("0.48.0"), Some(((0, 48, 0), false)));
        // The numbered pre-releases from 2.0.0 on: never moved, the next one gets the next number.
        assert_eq!(release_version("v2.0.0-beta.1"), Some(((2, 0, 0), true)));
        assert_eq!(release_version("v2.0.0-rc.1"), Some(((2, 0, 0), true)));
        let ranks: Vec<_> = [
            "v1.2.3",
            "v2.0.0-beta.1",
            "v2.0.0-beta.2",
            "v2.0.0-beta.10",
            "2.0.0-rc.1",
            "v2.0.0",
        ]
        .iter()
        .map(|t| release_rank(t).unwrap())
        .collect();
        assert!(ranks.windows(2).all(|w| w[0] < w[1]), "{ranks:?}");
        assert_eq!(release_rank("v0.46.1-beta"), Some((0, 46, 1, 2, 0)));
        // From 2.0.0 an unnumbered beta tag is a beta, before every numbered one.
        assert_eq!(release_rank("v2.0.0-beta"), Some((2, 0, 0, 0, 0)));
        assert_eq!(release_rank("v2.0.0-Beta.3"), Some((2, 0, 0, 0, 0)));
        assert!(release_rank("v2.0.0-Beta.3") < release_rank("v2.0.0-beta.1"));
        assert_eq!(release_rank("v2.0.0-beta.x"), None);
        // A server on a beta is offered the next one, and the release after it.
        assert!(newer("v2.0.0-beta.2", "2.0.0-beta.1"));
        assert!(!newer("v2.0.0-beta.1", "2.0.0-beta.2"));
        assert!(newer("v2.0.0", "2.0.0-rc.1"));
        let listed = json!([{"tag_name": "v2.0.0-beta.1"}, {"tag_name": "v2.0.0-beta.2"}, {"tag_name": "v1.2.3"}]);
        assert_eq!(
            newest_release(&listed, "beta", "2.0.0-beta.1").unwrap()["tag"],
            "v2.0.0-beta.2"
        );
        assert!(newest_release(&listed, "beta", "2.0.0-beta.2").is_none());
        assert!(newest_release(&listed, "stable", "1.2.1").unwrap()["tag"] == "v1.2.3");
        // A numbered beta is read as a release: a server on the beta channel is offered
        // it, one on the stable channel is not.
        let released =
            json!([{"tag_name": "v2.0.0-beta.2", "prerelease": true}, {"tag_name": "v1.2.4"}]);
        assert_eq!(
            newest_release(&released, "beta", "1.2.4").unwrap()["tag"],
            "v2.0.0-beta.2"
        );
        assert!(newest_release(&released, "stable", "1.2.4").is_none());
        for typo in [
            "v0.47.4-bata",
            "V0.47.4",
            "v0.47",
            "0.47.4-beta x",
            "v0.47.4beta2",
        ] {
            assert_eq!(release_version(typo), None, "{typo}");
        }
        let unprefixed = json!([{"tag_name": "0.47.4-beta"}, {"tag_name": "v0.47.3-beta"}]);
        assert_eq!(
            newest_release(&unprefixed, "beta", "0.47.3").unwrap()["tag"],
            "0.47.4-beta"
        );
        let dashed =
            json!([{"tag_name": "v0.46.1-beta", "prerelease": false}, {"tag_name": "v0.46.0Beta"}]);
        assert_eq!(
            newest_release(&dashed, "beta", "0.46.0").unwrap()["tag"],
            "v0.46.1-beta"
        );
        assert!(newest_release(&dashed, "stable", "0.46.0").is_none());
        // Beta: the newest beta or stable, never a draft or a typo.
        assert_eq!(
            newest_release(&list, "beta", "0.42.1").unwrap()["tag"],
            "v0.43.1Beta"
        );
        // Stable: betas are never offered.
        assert_eq!(
            newest_release(&list, "stable", "0.42.1").unwrap()["tag"],
            "v0.43.0"
        );
        // Nothing newer: nothing offered; a stable release beats its own beta.
        assert!(newest_release(&list, "beta", "0.43.1").is_none());
        let same = json!([{"tag_name": "v0.43.1"}, {"tag_name": "v0.43.1Beta"}]);
        assert_eq!(
            newest_release(&same, "beta", "0.43.0").unwrap()["tag"],
            "v0.43.1"
        );
        // The stable of the numbers it runs is not offered (upgrade.py would refuse it).
        assert!(newest_release(&same, "beta", "0.43.1").is_none());
        assert!(newest_release(&same, "stable", "0.43.1").is_none());
        assert!(include_str!("../../upgrade.py").contains("numbers(tag) <= numbers(VERSION)"));
        // A release GitHub marks as a pre-release is not stable, whatever its tag.
        let marked = json!([{"tag_name": "v0.43.0", "prerelease": true}]);
        assert!(newest_release(&marked, "stable", "0.42.1").is_none());
        assert_eq!(
            channel(&json!({"maintenance": {"nekoserver_channel": "stable"}})),
            "stable"
        );
        assert_eq!(channel(&json!({})), "stable");
        assert_eq!(
            channel(&json!({"maintenance": {"nekoserver_channel": "beta"}})),
            "beta"
        );
        // What the dashboard sees, and the only tag it may start an upgrade to.
        let data = scratch("release");
        save_release(&data, "beta", newest_release(&list, "beta", "0.42.1"), NOW).unwrap();
        let shown = release_shown(&data, "0.42.1");
        assert_eq!(shown["available"]["tag"], "v0.43.1Beta");
        // The version running is the reading's own "version"; the check's note names none,
        // which would stay the old one after an upgrade until the next check.
        assert!(shown.get("installed").is_none());
        assert!(shown["available"]["notes"]
            .as_str()
            .unwrap()
            .ends_with("/v0.43.1Beta"));
        assert!(offered_to(&data, "v0.43.1Beta", "0.42.1"));
        assert!(!offered_to(&data, "v0.43.0", "0.42.1"));
        // Upgraded since the check: the release now running is not offered again.
        assert!(release_shown(&data, "0.43.1")["available"].is_null());
        assert!(!offered_to(&data, "v0.43.1Beta", "0.43.1"));
        assert!(release_shown(&data, "0.44.0")["available"].is_null());
        let _ = fs::remove_dir_all(data);
    }
    #[test]
    fn the_dashboard_sees_names_and_dates_only() {
        let data = scratch("dashboard");
        let mut found = pending(&data);
        record(
            &data,
            &mut found,
            "nextcloud",
            ("abcd", &Version::label("32.0.1")),
            NOW - DAY,
            7,
        )
        .unwrap();
        save_pending(&data, &found).unwrap();
        note_installed(&mut found, "nextcloud", &Version::label("32.0.0"), NOW);
        save_pending(&data, &found).unwrap();
        let shown = for_dashboard(&data, 7, NOW, &approved(&data));
        let app = &shown["apps"][0];
        assert_eq!(
            (app["app"].as_str(), app["installed"].as_str()),
            (Some("nextcloud"), Some("32.0.0"))
        );
        assert_eq!(app["waiting"][0]["installs_from"], json!(NOW + 6.0 * DAY));
        assert_eq!(app["waiting"][0]["approved"], false);
        assert_eq!(shown["settle_days"], 7);
        assert_eq!(settle_days(&json!({"maintenance": {"settle_days": 3}})), 3);
        assert_eq!(
            settle_days(&json!({"maintenance": {"settle_days": 99}})),
            SETTLE_DAYS
        );
        assert_eq!(settle_days(&json!({})), SETTLE_DAYS);
        // Two models differing in one image are two versions.
        let a = json!({"services": {"web": {"image": "sha256:1"}, "db": {"image": "sha256:2"}}});
        let b = json!({"services": {"db": {"image": "sha256:2"}, "web": {"image": "sha256:3"}}});
        assert_ne!(signature(&a), signature(&b));
        assert_eq!(signature(&a), signature(&a.clone()));
        let _ = fs::remove_dir_all(data);
    }

    #[test]
    fn the_channel_chosen_on_the_dashboard_wins_and_a_beta_found_goes_when_it_is_left() {
        let data = crate::testkit::temp_dir().join(format!("neko-channel-{}", std::process::id()));
        let stable = json!({"maintenance": {"nekoserver_channel": "stable"}});
        assert_eq!(server_channel(&stable, &data), "stable");
        choose_channel(&data, "beta", 1.0).unwrap();
        assert_eq!(server_channel(&stable, &data), "beta");
        let found = json!({"tag": "v2.0.0-beta.2", "name": "", "notes": ""});
        save_release(&data, "beta", Some(found), 2.0).unwrap();
        assert_eq!(
            release_shown(&data, "1.2.4")["available"]["tag"],
            "v2.0.0-beta.2"
        );
        choose_channel(&data, "stable", 3.0).unwrap();
        let shown = release_shown(&data, "1.2.4");
        assert_eq!(shown["channel"], "stable");
        assert!(shown["available"].is_null(), "{shown}");
        std::fs::remove_dir_all(&data).unwrap();
    }
}
