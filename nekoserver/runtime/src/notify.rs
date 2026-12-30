//! ntfy delivery from sanitized local monitoring, with durable deduplication.
use crate::{
    common::{self, Error, Result},
    drive_health::is_drive_id,
    words::filled,
    Args,
};
use regex::Regex;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
};
#[cfg(test)]
pub(crate) fn label_of(id: &str) -> Option<String> {
    label(id)
}
fn label(id: &str) -> Option<String> {
    // A phone alert is read on a lock screen with no context: each names what needs
    // attention, and health_message adds where to go (go_to). It is the same line for
    // "Urgent", "Still urgent" and "Fixed", so it names the problem by its kind only: the
    // dashboard's alert says the exact state.
    if let Some(said) = fixed_label(id) {
        return Some(said.to_string());
    }
    let (kind, key) = id.split_once(':')?;
    match kind {
        "nest" => nest_label(key),
        "nas" => nas_label(key),
        "share" => share_label(key),
        "startup" => startup_label(key),
        "array-lost" | "array-rebuild" | "array-errors" => array_label(kind, key),
        "mount" | "space" | "smart" | "heat" | "cable" if crate::drives::extra(key) => {
            // An extra drive (d3 to d99): one gone, full or failing reaches the phone too.
            Some(filled(
                drive_words(kind),
                &[("drive", &filled("Extra drive {key}", &[("key", &key)]))],
            ))
        }
        "setup" => setup_label(key),
        "cable" if is_drive_id(key) => Some("Check the cable of a drive in your mirror.".into()),
        _ => named_label(kind, key),
    }
}
/// The phone line of an alert whose id is the whole of it.
fn fixed_label(id: &str) -> Option<&'static str> {
    Some(match id {
        "monitoring-stale" => "Your server's status is out of date.",
        "nas:hold" => {
            "Your apps are paused: a drive on the network storage box stopped saving files."
        }
        "memory-pressure" => "Your server is low on memory.",
        "temperature" => "Your server's processor is too hot.",
        "media-stale" => "App health checks are out of date.",
        "media-failure" => "An app failed its check.",
        "subtitles:unreached" => {
            "Bazarr can't reach Sonarr or Radarr, so no new subtitles are found."
        }
        "backup-key" => "Your monthly backups store app passwords unencrypted.",
        // One id for a sign-in that ran out and one never made (collect.rs, alerts), so
        // the label must not say "signed out" to a server that was never signed in.
        "tailscale:login" => "Phone access needs a Tailscale sign-in.",
        "tailscale:off" => "Phone access is off: Tailscale is switched off.",
        "tailscale:expiry" => "Your server's Tailscale sign-in expires soon.",
        crate::collect::OWNER_CHOICE => "Choose who else may see your dashboard.",
        "heartbeat:delivery" => {
            "Your server can't reach the outside service that sends outage warnings."
        }
        "nest:machine:nest" | "nest:machine:library" => {
            "A Family Nest Tailscale machine needs signing in."
        }
        "battery" => "Your server is running on battery power.",
        crate::collect::WEAK_CHARGER => {
            "Your server's battery is running down while its charger is connected."
        }
        crate::collect::VPN_DOWN => "Downloads stopped: the download VPN is not connected.",
        crate::collect::VPN_NOT_APPLIED => {
            "Switching the download VPN on or off didn't take effect."
        }
        crate::collect::STORAGE_CHANGE => "A change on the Drives page needs attention.",
        crate::collect::MEDIA_CHANGE => "A change to your media folders didn't go as planned.",
        crate::collect::ADD_CHANGE => {
            "An app added or removed on the Add apps page needs attention."
        }
        crate::collect::WAY_BACK_STOPPED => {
            "The NekoServer upgrade failed, and so did going back to the earlier release."
        }
        crate::collect::STREAMING_KEY_NEEDED => "Streaming in Jellyfin needs a free TMDB key.",
        "home-network" => "Your server's address on your home network changed.",
        "name-lookup" => "Your server can't look up names on the internet.",
        "internet" => "Your server can't reach the internet.",
        "notifications:delivery" => "Phone alerts couldn't be delivered for a while.",
        crate::collect::CARDS_QUIET => "No backup card written for a while.",
        "timezone:changed" => {
            "Your server's time zone changed: backups may now pause your apps during the day."
        }
        "backup:same-drive" => "Your backups are on the same drive as your files.",
        crate::collect::REPLACED_DRIVE => {
            "The drive for your backups doesn't hold the earlier ones."
        }
        _ => return None,
    })
}
/// The phone line of a setup:<step> alert (collect.rs setup_alerts): a step of setup that
/// did not finish.
fn setup_label(key: &str) -> Option<String> {
    let plain = !key.is_empty()
        && key.len() <= 40
        && key.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    plain.then(|| "Setup couldn't finish a step.".to_string())
}
/// The phone line of an array-lost, array-rebuild or array-errors alert.
fn array_label(kind: &str, key: &str) -> Option<String> {
    let (array, name) = match key.split_once('-')? {
        ("btrfs", short) => ("Btrfs pool {name}", short),
        ("md", device) => ("RAID array {name}", device),
        _ => return None,
    };
    let said = match kind {
        "array-lost" => "{array} has lost a drive.",
        "array-rebuild" => "{array} is rebuilding.",
        _ => "{array} reports drive errors.",
    };
    Some(filled(
        said,
        &[("array", &filled(array, &[("name", &name)]))],
    ))
}
/// The phone line of a mirror's array-lost alert when its failed drive is known: the one
/// line that needs more than the alert's id (mirror_words.rs).
fn failed_drive_line(s: &Value, id: &str) -> Option<String> {
    let mirror = id.strip_prefix("array-lost:")?;
    let mut rows = s["arrays"].as_array()?.iter();
    crate::mirror_words::phone_line(rows.find(|row| row["id"] == mirror)?)
}
/// The lines that name a drive, kept with the problems about to be sent: "Fixed" then says
/// the same line, though the drive is not in the mirror any more.
fn keep_lines(s: &Value, events: &[(String, bool, String)], entries: &mut Value) {
    for (id, recovered, _) in events {
        if !*recovered {
            let line = failed_drive_line(s, id).or_else(|| crate::drive_words::phone_line(s, id));
            if let Some(line) = line {
                entries[id]["line"] = json!(line);
            }
        }
    }
}
/// The phone line of a drive, backup, app, file check or major update alert.
fn named_label(kind: &str, key: &str) -> Option<String> {
    let name = match kind {
        "mount" | "space" | "smart" | "heat" | "cable" => match key {
            "data_ssd" => "Apps drive",
            "media_hdd" => "Media drive",
            "os" => "System drive",
            _ => return None,
        },
        "backup" => Some(common::job_name(key)).filter(|name| !name.is_empty())?,
        "app" => match key {
            "jellyfin" => "Jellyfin",
            "navidrome" => "Navidrome",
            "sonarr" => "Sonarr",
            "radarr" => "Radarr",
            "bazarr" => "Bazarr",
            "lidarr" => "Lidarr",
            "prowlarr" => "Prowlarr",
            "seerr" => "Seerr",
            "qbittorrent" => "qBittorrent",
            "immich" => "Immich",
            "nextcloud" => "Nextcloud",
            _ => return None,
        },
        "integrity" => crate::collect::CHECKS
            .iter()
            .find(|(id, _)| *id == key)
            .map(|(_, name)| *name)?,
        "major-update" => match key {
            "immich" => "Immich",
            "nextcloud" => "Nextcloud",
            _ => return None,
        },
        _ => return None,
    };
    let said = match kind {
        "mount" | "space" | "smart" | "heat" | "cable" => drive_words(kind),
        "backup" => "{name}: the latest run didn't fully complete, a run is overdue, or its schedule is off.",
        "major-update" => "A new major version of {name} is available.",
        "integrity" => "{name}: some files failed the file check or are missing.",
        _ => "{name} needs attention.",
    };
    Some(filled(said, &[("name", &name), ("drive", &name)]))
}
/// The label of a nest:<what>:<id> alert.
fn nest_label(key: &str) -> Option<String> {
    let (what, id) = key.split_once(':')?;
    let nest = matches!(id, "first" | "n2" | "n3" | "n4");
    let slot = !id.is_empty()
        && id.len() <= 64
        && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-');
    let said = match what {
        // nest:<what>:<nest> (collect.rs nest_backup_alerts): this home's own backups.
        "backup" if nest => "Your backups to a Family Nest need attention.",
        "dated" if nest => "Some of your Family Nest backups are dated in the future.",
        "kit" if nest => "No up-to-date Recovery Kit is saved for your Family Nest.",
        // nest:<what>:<slot id> (collect.rs nest_alerts): a slot kept here, said
        // without the person's name.
        "late" if slot => "A family member's backups to your Family Nest have stopped.",
        "check" if slot => "The weekly check found damage in a family member's backups.",
        "future" if slot => "A family member's space has backups dated in the future.",
        _ => return None,
    };
    Some(said.to_string())
}
/// The label of a nas:<target> alert.
fn nas_label(key: &str) -> Option<String> {
    // nas:<target's iSCSI name>: only a plain name is said.
    let plain = !key.is_empty()
        && key.len() <= 223
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".:-_".contains(&b));
    plain.then(|| "Your network storage box is not connected.".to_string())
}
/// The label of a share:<what> alert.
fn share_label(key: &str) -> Option<String> {
    // share:<what it holds> (collect.rs share_alerts): a folder of the person's own
    // on a network share (films or music used where they are), not answering, with
    // the apps that use it stopped. Without a label here the phone would never hear of
    // it, though the dashboard shows it as urgent.
    let plain = !key.is_empty()
        && key.len() <= 20
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b));
    plain.then(|| "A shared folder on your network is not responding.".to_string())
}
/// The label of a startup:<unit> alert.
fn startup_label(key: &str) -> Option<String> {
    // startup:<unit> (won't start after a restart), startup:<unit>:failed, or
    // startup:<unit>:silent (running, yet not answering: a Docker that hangs).
    let (unit, said) = [
        (":failed", "{name} stopped with an error."),
        (":silent", "{name} is not responding."),
    ]
    .iter()
    .find_map(|(end, said)| Some((key.strip_suffix(end)?, *said)))
    .unwrap_or((key, "{name} won't start after a restart."));
    let name = crate::collect::STARTUP.iter().find(|u| u.0 == unit)?.1;
    Some(filled(said, &[("name", &name)]))
}
/// What a drive alert says, by its kind (`{drive}`: the drive's name). A drive's "mount"
/// alert covers every way it can be out of reach (not connected, a different drive, not
/// responding, file system errors, not taking new files), so its line names none of them.
fn drive_words(kind: &str) -> &'static str {
    match kind {
        "mount" => "{drive} needs attention.",
        "space" => "{drive} is filling up.",
        "heat" => "{drive} is too hot.",
        "cable" => "Check the cable of your {drive}.",
        _ => "{drive} may fail.",
    }
}
fn endpoint(s: &str) -> bool {
    let re =
        Regex::new(r"^https://[A-Za-z0-9][A-Za-z0-9.-]*(?::([0-9]{1,5}))?/[A-Za-z0-9_-]{1,128}$")
            .unwrap();
    re.captures(s).is_some_and(|c| {
        c.get(1)
            .is_none_or(|v| v.as_str().parse::<u16>().is_ok_and(|p| p > 0))
    })
}
fn settings(cfg: &Value, key: &str, default: u64, low: u64, high: u64) -> Result<u64> {
    let n = if cfg.get(key).is_none() {
        default
    } else {
        cfg[key]
            .as_u64()
            .ok_or_else(|| Error::new("Invalid notification setting"))?
    };
    if !(low..=high).contains(&n) {
        return Err(Error::new("Notification setting out of range"));
    }
    Ok(n)
}
/// How old the collector's snapshot may be: what it says itself (collect.rs late_after,
/// the page's and acceptance's answer too); for a snapshot that does not say, the most
/// it could be (a 5-minute interval).
fn max_age(s: &Value) -> f64 {
    s["late_after"]
        .as_u64()
        .filter(|v| (180..=630).contains(v))
        .unwrap_or_else(|| crate::collect::late_after(300)) as f64
}
/// A snapshot of the dashboard's collector that is recent and has its lists.
fn fresh_snapshot(s: &Value, now: f64) -> bool {
    let oldest = now - max_age(s);
    s["format"] == "neko-dashboard-v1"
        && s["generated_at"]
            .as_f64()
            .is_some_and(|t| t.is_finite() && t >= oldest && t <= now + crate::collect::LATE_AHEAD)
        && s["alerts"].is_array()
        && s["applications"].is_array()
        && s["storage"].is_array()
        && s["backups"].is_array()
}
/// The kinds of alert each drive has: it is away, it is full, its health, its heat and its
/// cable.
const DRIVE_ALERTS: [&str; 5] = ["mount", "space", "smart", "heat", "cable"];
/// Everything that can alert, as unknown until evidence clears it. The ids come from the
/// same lists the dashboard uses, so a newly monitored app or job is covered automatically.
fn watched_ids() -> BTreeSet<String> {
    let apps = crate::collect::APPS
        .iter()
        .map(|(id, ..)| format!("app:{id}"));
    let jobs = crate::collect::JOBS
        .iter()
        .chain([&*crate::collect::CARDS_JOB])
        .map(|(id, ..)| format!("backup:{id}"));
    let drives = ["data_ssd", "media_hdd", "os"]
        .iter()
        .flat_map(|d| DRIVE_ALERTS.map(|kind| format!("{kind}:{d}")));
    let checks = crate::collect::CHECKS
        .iter()
        .map(|(id, _)| format!("integrity:{id}"));
    let services = crate::collect::STARTUP
        .iter()
        .flat_map(|(unit, _)| [format!("startup:{unit}"), format!("startup:{unit}:failed")]);
    apps.chain(jobs)
        .chain(drives)
        .chain(checks)
        .chain(services)
        .filter(|id| label(id).is_some())
        .collect()
}
/// The id an alert has on the phone, where its words follow from its id alone: an upgrade
/// that could not be put back is told from one that only failed.
fn phone_id<'a>(s: &Value, id: &'a str) -> &'a str {
    if id == crate::collect::WAY_BACK_ALERT && crate::collect::way_back_stopped(s) {
        crate::collect::WAY_BACK_STOPPED
    } else {
        id
    }
}
/// The snapshot's alerts that have a message of their own, by id, with their level.
fn active_alerts(s: &Value) -> BTreeMap<String, String> {
    let mut active = BTreeMap::new();
    for alert in s["alerts"].as_array().into_iter().flatten().take(100) {
        let id = phone_id(s, alert["id"].as_str().unwrap_or(""));
        let level = alert["level"].as_str().unwrap_or("");
        if label(id).is_some() && ["critical", "warning"].contains(&level) {
            active.insert(id.into(), level.into());
        }
    }
    active
}
fn observations(s: &Value, now: f64) -> (BTreeMap<String, String>, BTreeSet<String>, bool) {
    // Everything that can alert starts as unknown and is cleared only by explicit
    // evidence below (a running, not unhealthy app; a passed job; a mounted, checked
    // drive), so "Fixed" is never sent for a job that is merely running again or an
    // app whose state cannot be read.
    let mut unknown = watched_ids();
    if !fresh_snapshot(s, now) {
        let active = BTreeMap::from([("monitoring-stale".to_string(), "warning".to_string())]);
        return (active, unknown, false);
    }
    let active = active_alerts(s);
    // An extra drive's alerts are watched while the drive is on the list: "Fixed"
    // only once its row says it is back.
    for row in s["storage"].as_array().into_iter().flatten() {
        let id = row["id"].as_str().unwrap_or("");
        if crate::drives::extra(id) {
            unknown.extend(DRIVE_ALERTS.map(|kind| format!("{kind}:{id}")));
        }
    }
    recovered_apps_and_jobs(s, &mut unknown);
    recovered_services_and_checks(s, &mut unknown);
    recovered_drives(s, &mut unknown);
    not_known_yet(s, &mut unknown);
    (active, unknown, true)
}
/// Apps running, healthy and answering, and backups that passed: recovered.
fn recovered_apps_and_jobs(s: &Value, unknown: &mut BTreeSet<String>) {
    for row in s["applications"].as_array().into_iter().flatten() {
        // Running, healthy and answering (as the dashboard shows it): only then recovered.
        // "responding" is true only when the hourly check reached the app and it answered;
        // null (no current check yet, or the app restarted since the last one) is not
        // evidence, so the alert waits for the next check.
        if row["state"] == "running"
            && !["unhealthy", "starting"].contains(&row["health"].as_str().unwrap_or(""))
            && row["responding"] == true
        {
            unknown.remove(&format!("app:{}", row["id"].as_str().unwrap_or("")));
        }
    }
    for row in s["backups"].as_array().into_iter().flatten() {
        if row["status"] == "pass" {
            unknown.remove(&format!("backup:{}", row["id"].as_str().unwrap_or("")));
        }
    }
}
/// Services enabled at boot or no longer failed, and checksum checks with nothing
/// damaged after a full check: recovered.
fn recovered_services_and_checks(s: &Value, unknown: &mut BTreeSet<String>) {
    // A service is good again only when it is listed (the check ran) and is enabled at
    // boot, or no longer failed: a missing list never counts as recovered.
    for row in s["startup"].as_array().cloned().unwrap_or_default() {
        let unit = row["unit"].as_str().unwrap_or("");
        if row["enabled"] == true {
            unknown.remove(&format!("startup:{unit}"));
        }
        let running = if crate::collect::stays_running(unit) {
            row["active"] == "active"
        } else {
            row["active"].is_string() && row["active"] != "failed"
        };
        if running {
            unknown.remove(&format!("startup:{unit}:failed"));
        }
    }
    // A check is good again only when its latest results list no damaged files, and a
    // full check (every copy read) has run: a quick run alone proves nothing.
    for row in s["integrity"].as_array().cloned().unwrap_or_default() {
        if row["full_at"].as_f64().is_some_and(|t| t > 0.0)
            && ["damaged", "both_damaged", "disagree", "missing"]
                .iter()
                .all(|k| row[k].as_u64() == Some(0))
        {
            unknown.remove(&format!("integrity:{}", row["id"].as_str().unwrap_or("")));
        }
    }
}
/// Drives mounted, writable and without errors (and their space read, their SMART
/// passed, their health read without heat): recovered.
fn recovered_drives(s: &Value, unknown: &mut BTreeSet<String>) {
    for row in s["storage"].as_array().into_iter().flatten() {
        let id = row["id"].as_str().unwrap_or("");
        if row["status"] == "mounted"
            && row["read_only"] != true
            && row["waiting"] != true
            && row["fs_errors"].as_u64().unwrap_or(0) == 0
        {
            unknown.remove(&format!("mount:{id}"));
            if row["used_percent"].is_number() {
                unknown.remove(&format!("space:{id}"));
            }
        }
        if row["status"] == "mounted" && row["smart"]["status"] == "pass" {
            unknown.remove(&format!("smart:{id}"));
        }
        let health_read = ["pass", "warning", "fail"]
            .iter()
            .any(|s| row["smart"]["status"] == *s);
        if row["status"] == "mounted" && health_read && row["smart"]["too_hot"] == false {
            unknown.remove(&format!("heat:{id}"));
        }
        if row["status"] == "mounted" && health_read && row["smart"]["cable"].is_null() {
            unknown.remove(&format!("cable:{id}"));
        }
    }
}
/// What the snapshot says it could not read this time: unknown, never recovered.
fn not_known_yet(s: &Value, unknown: &mut BTreeSet<String>) {
    for row in s["arrays"].as_array().into_iter().flatten() {
        if row["status"] == "unknown" {
            for kind in ["array-lost", "array-rebuild", "array-errors"] {
                unknown.insert(format!("{kind}:{}", row["id"].as_str().unwrap_or("")));
            }
        }
    }
    // The outside monitor's check-ins: "unknown" while its schedule is set up means its
    // status could not be read, never that it is reached again. Switched off, the alert is
    // dropped quietly (retired).
    if s["heartbeat"]["status"] == "unknown" && s["heartbeat"]["timer"]["installed"] == true {
        unknown.insert("heartbeat:delivery".into());
    }
    // An upgrade that could not be put back is over only once its record is gone.
    if s["nekoserver_release"]["upgrading"] != false {
        unknown.insert(crate::collect::WAY_BACK_STOPPED.into());
    }
    tailscale_not_known(s, unknown);
    connections_not_known(s, unknown);
    if s["media"]["status"] != "current" {
        unknown.insert("media-failure".into());
        unknown.insert("subtitles:unreached".into());
    }
    // The home-network address: back only once the connections could be listed.
    if s["home_network"]["status"] == "unknown" {
        unknown.insert("home-network".into());
    }
    // Name lookup and the internet: back only once a name was found again. A missing or old
    // result says nothing, and nor does the alert left out because another one says the same.
    if s["name_lookup"]["status"] != crate::name_lookup::WORKS {
        unknown.extend(["name-lookup", "internet"].map(String::from));
    }
    if !s["metrics"]["memory_percent"].is_number() {
        unknown.insert("memory-pressure".into());
    }
    if !s["metrics"]["temperature"].is_number() {
        unknown.insert("temperature".into());
    }
}
/// The Tailscale alerts whose recovery its state can't show yet.
fn tailscale_not_known(s: &Value, unknown: &mut BTreeSet<String>) {
    // Tailscale's sign-in: only a state it reported counts. While it can't be asked (no
    // answer, a reply that can't be read) neither alert has recovered, and while it is
    // signed out the time left on its sign-in isn't known either.
    let tailscale = s["tailscale"]["state"].as_str().unwrap_or("");
    if ![
        "Running",
        "Starting",
        "Stopped",
        "NeedsLogin",
        "NeedsMachineAuth",
        "NoState",
    ]
    .contains(&tailscale)
    {
        unknown.insert("tailscale:login".into());
        unknown.insert("tailscale:off".into());
        unknown.insert("tailscale:expiry".into());
        unknown.insert(crate::collect::OWNER_CHOICE.into());
    } else if tailscale == "NeedsLogin" {
        unknown.insert("tailscale:expiry".into());
    }
}
/// The NAS connections and shared folders that have not answered yet.
fn connections_not_known(s: &Value, unknown: &mut BTreeSet<String>) {
    // A NAS connection is back only when Linux says its session is logged in.
    for t in s["network_storage"]["targets"]
        .as_array()
        .into_iter()
        .flatten()
    {
        if t["state"] != "connected" {
            unknown.insert(format!("nas:{}", t["target"].as_str().unwrap_or("")));
        }
    }
    // A shared folder is back only when its check says it answers; while it is not
    // ready (its alert left out because its drive is away, say), it has not recovered.
    for row in s["shared_folders"]["shares"]
        .as_array()
        .into_iter()
        .flatten()
    {
        if row["ready"] != true {
            unknown.insert(format!("share:{}", row["holds"].as_str().unwrap_or("")));
        }
    }
}
fn send(cfg: &Value, runtime: &Path, message: &str, priority: u8) -> Result<()> {
    let url = cfg["endpoint"].as_str().unwrap_or("");
    let token = if cfg.get("token").is_none() {
        ""
    } else {
        cfg["token"]
            .as_str()
            .ok_or_else(|| Error::new("Invalid token"))?
    };
    if !endpoint(url)
        || token.len() > 512
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    {
        return Err(Error::new("Invalid private notification destination"));
    }
    // JSON quoted strings also satisfy curl's double-quoted configuration syntax.
    let mut config=format!("url = {}\nrequest = \"POST\"\nheader = \"Title: NekoServer health\"\nheader = \"Content-Type: text/plain; charset=utf-8\"\nheader = \"Priority: {}\"\ndata-binary = {}\n",serde_json::to_string(url)?,priority,serde_json::to_string(message)?);
    if !token.is_empty() {
        config.push_str(&format!(
            "header = {}\n",
            serde_json::to_string(&format!("Authorization: Bearer {token}"))?
        ));
    }
    common::deliver(
        runtime,
        "delivery.curl",
        &config,
        "Notification delivery failed",
    )
}
/// What is no longer looked after, so an alert sent about it is dropped without a
/// "Fixed" (nothing recovered): a backup switched off with its app, an app taken out
/// of the selection (the dashboard lists every app set up, running or not).
fn retired(s: &Value) -> BTreeSet<String> {
    let listed: BTreeSet<String> = s["applications"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|r| r["id"].as_str().map(|id| format!("app:{id}")))
        .collect();
    let mut out: BTreeSet<String> = crate::collect::APPS
        .iter()
        .map(|(id, ..)| format!("app:{id}"))
        .filter(|id| !listed.contains(id))
        .collect();
    out.extend(
        s["backups"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|r| r["status"] == "disabled")
            .filter_map(|r| r["id"].as_str().map(|id| format!("backup:{id}"))),
    );
    // New backups were made on the replaced drive: the earlier ones are still not on it, so
    // nothing was "fixed".
    out.insert(crate::collect::REPLACED_DRIVE.into());
    // Backup cards switched off: their job and their reminder are gone with them.
    if fresh_without_cards(s) {
        out.insert("backup:cards".into());
        out.insert(crate::collect::CARDS_QUIET.into());
    }
    // An earlier release judged a drive by its counts alone. On the first day of the drive's
    // history such an alert goes without a word: nothing in the drive was fixed.
    out.extend(
        s["storage"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|r| r["smart"]["new_history"] == true && r["smart"]["status"] == "pass")
            .filter_map(|r| r["id"].as_str().map(|id| format!("smart:{id}"))),
    );
    // The outside monitor switched off: nothing to reach any more.
    if s["heartbeat"]["timer"]["installed"] == false {
        out.insert("heartbeat:delivery".into());
    }
    out
}
fn fresh_without_cards(s: &Value) -> bool {
    s["cards"]["enabled"] != true
}
/// Alerts the phone gets without a sound, even when new: a reminder of something to do
/// some day, not a problem.
const QUIET: [&str; 1] = [crate::collect::CARDS_QUIET];
/// What the status lists now, for alerts about things that may go away on purpose.
struct Listed {
    arrays: BTreeSet<String>,
    /// The drives in them, by their ids.
    members: BTreeSet<String>,
    nas: BTreeSet<String>,
    /// The shared folders checked, or None when their check could not be read (the
    /// app SSD away, say): then none of them is known to be back, nor gone.
    shares: Option<BTreeSet<String>>,
}
impl Listed {
    fn of(s: &Value) -> Self {
        let ids = |rows: &Value, key: &str| -> BTreeSet<String> {
            rows.as_array()
                .into_iter()
                .flatten()
                .filter_map(|r| r[key].as_str().map(String::from))
                .collect()
        };
        Listed {
            arrays: ids(&s["arrays"], "id"),
            members: s["arrays"]
                .as_array()
                .into_iter()
                .flatten()
                .flat_map(|array| array["members"].as_array().into_iter().flatten())
                .filter_map(|member| member["smart"]["id"].as_str().map(String::from))
                .collect(),
            nas: ids(&s["network_storage"]["targets"], "target"),
            shares: s["shared_folders"]["shares"]
                .is_array()
                .then(|| ids(&s["shared_folders"]["shares"], "holds")),
        }
    }
    /// A shared folder whose check could not be read: not known to be back.
    fn unread(&self, id: &str) -> bool {
        id.starts_with("share:") && self.shares.is_none()
    }
    /// An array gone from the list was stopped or taken out on purpose, and a NAS
    /// connection no longer kept (its drive moved off the NAS, the setting switched off)
    /// has nothing to recover: their alerts are dropped without a "Fixed".
    fn vanished(&self, id: &str) -> bool {
        id.split_once(':').is_some_and(|(kind, key)| {
            (kind.starts_with("array-") && !self.arrays.contains(key))
                || (kind == "cable" && is_drive_id(key) && !self.members.contains(key))
                || (kind == "nas" && !self.nas.contains(key))
                || (kind == "share" && self.shares.as_ref().is_some_and(|s| !s.contains(key)))
        })
    }
}
/// Is this alert a reminder: a problem already sent at this level (or more urgent), sent
/// again by the 12-hour repeat? A problem that became urgent since is not.
fn reminder(entry: &Value, level: &str) -> bool {
    entry["last_sent"].is_number() && (level != "critical" || entry["sent_level"] == "critical")
}
/// ntfy's priority for one message: 5 (urgent: long vibrations, and through the phone's
/// quiet hours where it allows) only for an urgent problem that is new or newly urgent; 3
/// (the phone's normal sound) for other news; 2 (low: no sound or vibration) when the
/// message holds only reminders, so a problem first sent at 3 am does not wake the house
/// again at 3 am every night until it is fixed.
fn priority(events: &[(String, bool, String)], entries: &Value) -> u8 {
    let news: Vec<_> = events
        .iter()
        .filter(|(id, recovered, level)| {
            *recovered || !(reminder(&entries[id.as_str()], level) || QUIET.contains(&id.as_str()))
        })
        .collect();
    if news
        .iter()
        .any(|(_, recovered, level)| !*recovered && level == "critical")
    {
        5
    } else if !news.is_empty() {
        3
    } else {
        2
    }
}
/// The least time between two messages about the same unchanged problem, in seconds. A drive's
/// health or cable stays as it is until somebody has a new drive or time to look: said again
/// once a week, and at once when it becomes urgent.
fn least_repeat(id: &str) -> u64 {
    const WEEK: u64 = 7 * 86_400;
    let slow = ["smart:", "cable:"].iter().any(|kind| id.starts_with(kind));
    if slow {
        WEEK
    } else {
        0
    }
}
/// Pure transition logic; only successfully delivered events advance deduplication.
fn plan(
    s: &Value,
    previous: &Value,
    now: f64,
    debounce: u64,
    repeat: u64,
) -> (Value, Vec<(String, bool, String)>) {
    let (active, unknown, fresh) = observations(s, now);
    let mut state = kept_state(previous);
    let mut events = vec![];
    for (id, level) in &active {
        let every = repeat.max(least_repeat(id));
        if problem_due(&mut state["entries"], id, level, now, (debounce, every)) {
            events.push((id.clone(), false, level.clone()));
        }
    }
    let keys = state["entries"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect::<Vec<_>>();
    let seen = Seen {
        active: &active,
        unknown: &unknown,
        gone: if fresh { retired(s) } else { BTreeSet::new() },
        listed: Listed::of(s),
        fresh,
    };
    for id in keys {
        let entries = &mut state["entries"];
        if seen.dropped(&id) {
            entries.as_object_mut().unwrap().remove(&id);
        } else if seen.cleared(&id) {
            if !entries[&id]["last_sent"].is_number() {
                entries.as_object_mut().unwrap().remove(&id);
            } else if recovery_due(&mut entries[&id], now, debounce) {
                events.push((id, true, "recovered".into()));
            }
        }
    }
    (state, events)
}
/// The alerts' state from the last run, or a new one when there is none of this format.
fn kept_state(previous: &Value) -> Value {
    let mut state = if previous["format"] == "neko-notifications-v1" {
        previous.clone()
    } else {
        json!({"format":"neko-notifications-v1","entries":{},"attempts":0})
    };
    if !state["entries"].is_object() {
        state["entries"] = json!({});
    }
    state
}
/// What this run saw of the alerts it already knows.
struct Seen<'a> {
    /// The problems now, with their level.
    active: &'a BTreeMap<String, String>,
    /// The ones whose state could not be read.
    unknown: &'a BTreeSet<String>,
    /// Things no longer looked after (an app switched off, say).
    gone: BTreeSet<String>,
    listed: Listed,
    /// The readings are this run's own.
    fresh: bool,
}
impl Seen<'_> {
    /// An alert dropped quietly: of a kind no longer known, or about something no longer
    /// looked after or listed, and not a problem now.
    fn dropped(&self, id: &str) -> bool {
        let vanished = self.fresh && self.listed.vanished(id);
        label(id).is_none()
            || ((self.gone.contains(id) || vanished) && !self.active.contains_key(id))
    }
    /// A problem that fresh readings show is over.
    fn cleared(&self, id: &str) -> bool {
        !self.active.contains_key(id)
            && self.fresh
            && !self.unknown.contains(id)
            && !self.listed.unread(id)
    }
}
/// A problem that is active now: its entry kept (made on its first sight), and whether a
/// message is due: it lasted the debounce time (a drive that is gone and an upgrade that
/// could not be put back: at once), and was
/// never sent, was sent `repeat` seconds ago, or got worse (warning to critical).
fn problem_due(
    entries: &mut Value,
    id: &str,
    level: &str,
    now: f64,
    (debounce, repeat): (u64, u64),
) -> bool {
    if !entries[id].is_object() {
        entries[id] = json!({"first_seen":now,"last_sent":null,"sent_level":null});
    }
    // Back before its recovery was sent: the same problem, still the one sent.
    if let Some(row) = entries[id].as_object_mut() {
        row.remove("cleared_at");
    }
    let row = &entries[id];
    let first = row["first_seen"]
        .as_f64()
        .filter(|t| t.is_finite() && *t <= now)
        .unwrap_or(now);
    let sent = row["last_sent"]
        .as_f64()
        .filter(|t| t.is_finite() && *t <= now);
    let due = sent.is_none_or(|t| now - t >= repeat as f64)
        || (level == "critical" && row["sent_level"] == "warning");
    let at_once = id.starts_with("mount:") || id == crate::collect::WAY_BACK_STOPPED;
    due && (now - first >= debounce as f64 || at_once)
}
/// A recovery is sent once it lasted as long as a problem must before it is sent, so one
/// that lasts a moment does not send RECOVERED and then the alert again.
fn recovery_due(entry: &mut Value, now: f64, debounce: u64) -> bool {
    let cleared = entry["cleared_at"]
        .as_f64()
        .filter(|t| t.is_finite() && *t <= now)
        .unwrap_or(now);
    entry["cleared_at"] = json!(cleared);
    now - cleared >= debounce as f64
}
/// Why the last message was not sent: "unreachable" (the alert server was not reached at
/// all: the internet down, say) or "refused" (it answered no); null when it was sent.
/// The dashboard's advice follows it (collect.rs alerts).
fn why_not_sent(sent: &Result<()>) -> Value {
    match sent {
        Ok(()) => Value::Null,
        Err(e) if common::unreached(e) => json!("unreachable"),
        Err(_) => json!("refused"),
    }
}
fn report(runtime: &Path, state: &Value, now: f64, pending: usize) -> Result<()> {
    common::atomic(
        &runtime.join("delivery.json"),
        &serde_json::to_vec(
            &json!({"format":"neko-delivery-v1","generated_at":now,"status":state["delivery_status"].as_str().unwrap_or("unknown"),"reason":state["delivery_reason"],"last_success":state["last_success"],"last_attempt":state["last_attempt"],"next_attempt":state["next_attempt"],"pending":pending}),
        )?,
        0o644,
    )
}
/// How many alerts the delivery record (delivery.json) says are waiting to be sent. A
/// test message sends none of them, so `notify --test` keeps the number instead of
/// writing "pending 0" over alerts that are still waiting.
fn still_waiting(runtime: &Path) -> usize {
    common::json(&runtime.join("delivery.json"), 64000)["pending"]
        .as_u64()
        .map_or(0, |n| n.min(1000) as usize)
}
/// Is a message due now? A retry is never set more than an hour ahead, so one further
/// ahead was set while the clock was ahead: it is ignored, or alerts would wait until the
/// clock reached it again (days, after a clock put back by days).
fn delivery_due(next_attempt: &Value, now: f64) -> bool {
    next_attempt
        .as_f64()
        .is_none_or(|t| t <= now || t > now + 3600.0)
}
/// The most the alert state file may hold (bytes).
const STATE_LIMIT: usize = 256_000;
/// What alerts were sent and when, from `path` (state.json). A file that is not valid JSON
/// (cut short by a power cut, edited by hand) is set aside beside it, with the date in its
/// name, and the alerts start fresh. Otherwise every run would fail with "Invalid JSON"
/// for good, and the dashboard would show the alerts only as stale.
fn alert_state(path: &Path, now: f64) -> Result<Value> {
    if !path.exists() {
        return Ok(json!({}));
    }
    if let Ok(state) = serde_json::from_slice(&common::bytes(path, STATE_LIMIT)?) {
        return Ok(state);
    }
    let stamp = chrono::DateTime::from_timestamp(now as i64, 0)
        .map(|d| d.format("%Y%m%dT%H%M%SZ").to_string())
        .unwrap_or_else(|| (now as i64).to_string());
    let aside = path.with_file_name(format!("state.json.damaged-{stamp}"));
    common::rename_noreplace(path, &aside)?;
    eprintln!(
        "The phone alert record {} was damaged (not valid JSON). It was moved to {} and alerts start fresh: a problem already sent may be sent once more. Nothing else to do.",
        path.display(),
        aside.display()
    );
    Ok(json!({}))
}
/// What `notify --test` says in the terminal: whether the alert server took the test, and
/// that a test the server took is not yet one that arrived (an alert server takes a topic
/// name with a typo in it just the same), so the person knows what to check.
const TEST_TAKEN: &str = "The alert server accepted the test message. Look at your phone now: a message from NekoServer saying \"NekoServer test\" should be there. If it is not, check that the ntfy app follows exactly the same address. Check too that your phone lets ntfy show notifications. NOTIFICATIONS.md says how to change the address.";
const TEST_NOT_TAKEN: &str = "The test message was not sent. The alert server turned it down, or your server couldn't reach it. Check that your server is connected to the internet. Then check the alert address and access token too. NOTIFICATIONS.md says how to change them.";
/// The test's outcome as the words to print, or the error that says what to check.
fn test_said(sent: Result<()>) -> Result<&'static str> {
    sent.map(|()| TEST_TAKEN)
        .map_err(|_| Error::new(TEST_NOT_TAKEN))
}
/// The alert record after `notify --test`. A test the server took while alerts were
/// failing proves it can be reached again: the alerts still waiting go at the next run
/// (within a minute), instead of waiting out the retry delay (up to an hour after a long
/// network outage) while the record already says "pass".
fn after_test(old: Value, taken: bool, now: f64) -> Value {
    let mut state = if old.is_object() { old } else { json!({}) };
    state["format"] = json!("neko-notifications-v1");
    state["last_attempt"] = json!(now);
    if taken && state["delivery_status"] == "fail" {
        state["attempts"] = json!(0);
        state["next_attempt"] = json!(now);
    }
    state["delivery_status"] = json!(if taken { "pass" } else { "fail" });
    if taken {
        state["last_success"] = json!(now);
    }
    state
}
/// How the notifications' settings file is called when it is missing or damaged.
const WHAT_FOR: &str = "the phone alerts";
/// The message for `events`: one line each (a reminder says "still": it is the problem
/// already sent, not a new one).
fn health_message(events: &[(String, bool, String)], entries: &Value) -> String {
    let mut message = String::from("NekoServer health update\n");
    for (id, recovered, level) in events {
        let still = !*recovered && reminder(&entries[id.as_str()], level);
        let line = match (*recovered, level.as_str(), still) {
            (true, ..) => "Fixed: {problem}",
            (_, "critical", true) => "Still urgent: {problem} {go}",
            (_, "critical", false) => "Urgent: {problem} {go}",
            (_, _, true) => "Still needs attention: {problem} {go}",
            _ => "Needs attention: {problem} {go}",
        };
        let named = entries[id.as_str()]["line"].as_str().map(str::to_string);
        let problem = named.or_else(|| label(id)).unwrap_or_else(|| id.clone());
        message.push_str(&filled(line, &[("problem", &problem), ("go", &go_to(id))]));
        message.push('\n');
    }
    message.trim_end().to_string()
}
/// Where a phone alert sends the person: the dashboard page that shows it and what to do.
fn go_to(id: &str) -> &'static str {
    match id {
        crate::collect::STORAGE_CHANGE => return "Check the drive change in Drives.",
        crate::collect::ADD_CHANGE => return "Open Add apps to see what to do.",
        crate::collect::MEDIA_CHANGE => return "Open Media folders.",
        // What failed is its label; this is what still works and the one thing to do.
        crate::collect::WAY_BACK_STOPPED => {
            return "The dashboard shows which apps are running. Open Updates for the command that fixes it."
        }
        "memory-pressure" => return "Open Processes.",
        "temperature" => return "Open Fans & lights.",
        "media-stale" | "media-failure" => return "Open Server health.",
        "backup:same-drive" => return "Open Backups.",
        crate::collect::REPLACED_DRIVE => return "Open Alerts to see what to do.",
        crate::collect::CARDS_QUIET => return "Open Backup cards.",
        _ => {}
    }
    let (kind, key) = id.split_once(':').unwrap_or((id, ""));
    match kind {
        "mount" | "space" | "smart" | "heat" | "array-lost" | "array-rebuild" | "array-errors" => {
            "Open Drives."
        }
        "nest" => "Open Family Nest.",
        "startup" => "Open Server health.",
        "app" | "subtitles" | "download-vpn" | "jellyfin" => "Open Apps.",
        "integrity" => "Open Backups.",
        "major-update" => "Open Updates.",
        "backup"
            if [
                "updates",
                "update_check",
                "upgrade",
                "system_updates",
                "system_updates_monthly",
            ]
            .contains(&key) =>
        {
            "Open Updates."
        }
        "backup" => "Open Backups.",
        _ => "Open Alerts on the dashboard.",
    }
}
pub fn run(a: &Args) -> Result<()> {
    // Run as a user of its own since 2.1: the settings come as systemd's copy.
    let config_path = common::private_settings(
        &a.path("config")?,
        WHAT_FOR,
        "Private root-owned delivery config required",
    )?;
    let cfg = common::settings_json(&config_path, WHAT_FOR, 64000)?;
    if !endpoint(cfg["endpoint"].as_str().unwrap_or("")) {
        return Err(Error::new("Notification destination requires setup"));
    }
    let debounce = settings(&cfg, "debounce_seconds", 180, 0, 3600)?;
    let repeat = settings(&cfg, "repeat_seconds", 43200, 3600, 604800)?;
    let minimum = settings(&cfg, "minimum_interval_seconds", 300, 60, 3600)?;
    let root = common::safe(&a.path("state")?)?;
    let runtime = common::safe(&a.path("runtime")?)?;
    for p in [&root, &runtime] {
        private_folder(p)?;
    }
    let _lock = common::lock(&root.join("worker.lock"))?;
    let path = root.join("state.json");
    let old = alert_state(&path, common::now())?;
    let destination = common::sha(format!("{}:{}", cfg["endpoint"], cfg["token"]).as_bytes());
    let old = if old["destination"] == destination {
        old
    } else {
        json!({})
    };
    if a.flag("test") {
        return send_test(&cfg, &runtime, old, (&path, &destination));
    }
    let snapshot = common::json(&a.path("snapshot")?, 2_000_000);
    let now = common::now();
    let (mut state, events) = plan(&snapshot, &old, now, debounce, repeat);
    state["destination"] = json!(destination);
    let mut pending = events.len();
    let due = delivery_due(&state["next_attempt"], now);
    let mut failed = false;
    if !events.is_empty() && due {
        let urgency = priority(&events, &state["entries"]);
        keep_lines(&snapshot, &events, &mut state["entries"]);
        let message = health_message(&events, &state["entries"]);
        state["last_attempt"] = json!(now);
        let sent = send(&cfg, &runtime, &message, urgency);
        state["delivery_reason"] = why_not_sent(&sent);
        if sent.is_ok() {
            record_sent(&mut state, &events, now, minimum);
            pending = 0;
        } else {
            failed = true;
            record_failed(&mut state, now);
        }
    }
    common::atomic_json(&path, &state)?;
    report(&runtime, &state, now, pending)?;
    if failed {
        return Err(Error::new(
            "A phone alert couldn't be sent. NekoServer tries again at the next check",
        ));
    }
    Ok(())
}
/// A folder of the alerts' own: made if missing, private and the user's this runs as
/// (root, or the service's own user since 2.1).
fn private_folder(p: &Path) -> Result<()> {
    common::directory(p, 0o700)?;
    use std::os::unix::fs::MetadataExt;
    let euid = common::euid();
    if fs::metadata(p)?.mode() & 0o077 != 0 || fs::metadata(p)?.uid() != euid {
        return Err(Error::new("Private notification directory required"));
    }
    Ok(())
}
/// Setup's test message sent, and what it did recorded (`path`: the state file,
/// `destination`: the address it went to, hashed).
fn send_test(
    cfg: &Value,
    runtime: &Path,
    old: Value,
    (path, destination): (&Path, &str),
) -> Result<()> {
    let now = common::now();
    let result = send(cfg, runtime, "NekoServer test: your phone alerts work.", 3);
    let mut state = after_test(old, result.is_ok(), now);
    state["delivery_reason"] = why_not_sent(&result);
    state["destination"] = json!(destination);
    common::atomic_json(path, &state)?;
    report(runtime, &state, now, still_waiting(runtime))?;
    test_said(result).map(|said| println!("{said}"))
}
/// The message reached the phone: each problem sent is marked with its level, each
/// recovery forgotten, and the next message waits at least `minimum` seconds.
fn record_sent(state: &mut Value, events: &[(String, bool, String)], now: f64, minimum: u64) {
    for (id, recovered, level) in events {
        if *recovered {
            state["entries"].as_object_mut().unwrap().remove(id);
        } else {
            state["entries"][id]["last_sent"] = json!(now);
            state["entries"][id]["sent_level"] = json!(level);
        }
    }
    state["attempts"] = json!(0);
    state["last_success"] = json!(now);
    state["delivery_status"] = json!("pass");
    state["next_attempt"] = json!(now + minimum as f64);
}
/// The message did not get through: tried again after a wait that doubles with each
/// failure (one minute, up to an hour).
fn record_failed(state: &mut Value, now: f64) {
    let attempts = state["attempts"]
        .as_u64()
        .unwrap_or(0)
        .saturating_add(1)
        .min(10);
    state["attempts"] = json!(attempts);
    state["delivery_status"] = json!("fail");
    state["next_attempt"] =
        json!(now + (60u64 * 2u64.pow((attempts - 1).min(6) as u32)).min(3600) as f64);
}
#[cfg(test)]
mod tests {
    /// A stand-in alert server stopped, then started again: a test the server takes sends
    /// the waiting alerts at the next run instead of leaving them behind the retry delay.
    #[test]
    fn a_test_taken_after_failures_lets_the_waiting_alerts_go_at_the_next_run() {
        let failing = json!({"format":"neko-notifications-v1","entries":{},"attempts":7,
            "delivery_status":"fail","next_attempt":4600.0});
        let state = after_test(failing.clone(), true, 1000.0);
        assert_eq!(state["delivery_status"], "pass");
        assert_eq!(state["attempts"], 0);
        assert!(delivery_due(&state["next_attempt"], 1000.0));
        // Not taken: the retry delay stays.
        let state = after_test(failing, false, 1000.0);
        assert!(!delivery_due(&state["next_attempt"], 1000.0));
        // After a delivery that worked, the pause between messages is kept.
        let sent = json!({"delivery_status":"pass","next_attempt":1200.0,"attempts":0});
        assert!(!delivery_due(
            &after_test(sent, true, 1000.0)["next_attempt"],
            1000.0
        ));
    }
    /// A server not reached at all (here a port nothing listens on, with the real curl) is
    /// told apart from one that refuses the topic or token, so an internet outage does not
    /// tell the person to run setup again.
    #[test]
    fn an_alert_server_not_reached_is_told_from_one_that_refuses() {
        let runtime = crate::testkit::temp_dir()
            .join(format!("neko-notify-unreached-{}", std::process::id()));
        common::directory(&runtime, 0o700).unwrap();
        let cfg = json!({"endpoint": "https://127.0.0.1:48001/neko-test", "token": ""});
        let sent = send(&cfg, &runtime, "test", 3);
        std::fs::remove_dir_all(&runtime).unwrap();
        assert_eq!(why_not_sent(&sent), json!("unreachable"), "{sent:?}");
        // Told by its kind, not by how its words end.
        let reworded = sent.map_err(|e| e.reworded("Reworded"));
        assert_eq!(why_not_sent(&reworded), json!("unreachable"));
        let lookalike = Err(Error::new(&format!("Refused: {}", common::UNREACHED)));
        assert_eq!(why_not_sent(&lookalike), json!("refused"));
        let refused = Err(Error::new("Notification delivery failed"));
        assert_eq!(why_not_sent(&refused), json!("refused"));
        assert_eq!(why_not_sent(&Ok(())), Value::Null);
    }
    /// `notify --test` keeps the delivery record's count of alerts still waiting to be
    /// sent (a test sends none of them), never writing "pending 0" over it.
    #[test]
    fn a_test_message_keeps_the_number_of_alerts_still_waiting() {
        let runtime =
            crate::testkit::temp_dir().join(format!("neko-notify-waiting-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&runtime);
        std::fs::create_dir_all(&runtime).unwrap();
        assert_eq!(still_waiting(&runtime), 0, "no record yet");
        let state = json!({"delivery_status":"fail","next_attempt":4600.0});
        report(&runtime, &state, 1000.0, 3).unwrap();
        assert_eq!(still_waiting(&runtime), 3);
        // What --test writes: the test's own outcome, and the alerts still waiting.
        let tested = after_test(state, true, 1100.0);
        report(&runtime, &tested, 1100.0, still_waiting(&runtime)).unwrap();
        let record = common::json(&runtime.join("delivery.json"), 64000);
        assert_eq!(record["pending"], 3);
        assert_eq!(record["status"], "pass");
        let run = include_str!("notify.rs");
        let test_branch = &run[run.find("if a.flag(\"test\") {").unwrap()..];
        assert!(test_branch.starts_with(
            "if a.flag(\"test\") {
        return send_test("
        ));
        let test_branch = &run[run.find("fn send_test(").unwrap()..];
        let test_branch = &test_branch[..test_branch.find("test_said(result)").unwrap()];
        assert!(test_branch.contains("report(runtime, &state, now, still_waiting(runtime))"));
        std::fs::remove_dir_all(&runtime).unwrap();
    }
    /// A home-network address that changed reaches the phone too, and is
    /// not called recovered while the connections can't be listed.
    #[test]
    fn a_changed_home_address_is_sent_and_recovers_only_when_seen() {
        assert!(label("home-network").is_some());
        assert!(label("battery").is_some());
        assert!(label(crate::collect::WEAK_CHARGER).is_some());
        let mut s = json!({"format":"neko-dashboard-v1","generated_at":2000.0,
            "alerts":[],"applications":[],"storage":[],"backups":[],"media":{"status":"current"},
            "home_network":{"status":"unknown"}});
        let (_, unknown, _) = observations(&s, 2000.);
        assert!(unknown.contains("home-network"));
        s["home_network"] = json!({"status": "ok"});
        let (_, unknown, _) = observations(&s, 2000.);
        assert!(!unknown.contains("home-network"));
    }
    /// The documented test command against a local ntfy stand-in, with a typo in the topic
    /// name: the terminal says clearly whether the server took the test and what to check.
    #[test]
    fn the_test_command_says_what_happened_and_what_to_check() {
        let taken = test_said(Ok(())).unwrap();
        assert!(taken.contains("accepted the test message"));
        assert!(taken.contains("Look at your phone"));
        assert!(taken.contains("follows exactly the same address"));
        let refused = test_said(Err(Error::new("Notification delivery failed")))
            .unwrap_err()
            .to_string();
        assert!(refused.contains("connected to the internet"), "{refused}");
        assert!(
            refused.contains("alert address and access token"),
            "{refused}"
        );
        for said in [taken, refused.as_str()] {
            assert!(said.contains("NOTIFICATIONS.md says how to change"));
        }
    }
    /// A state.json cut short is set aside and the alerts start fresh, instead of every
    /// run failing with "Invalid JSON".
    #[test]
    fn a_damaged_alert_state_is_set_aside_with_its_date_and_alerts_start_fresh() {
        let dir =
            crate::testkit::temp_dir().join(format!("neko-notify-state-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("state.json");
        fs::write(&path, b"{\"format\":\"neko-notif").unwrap();
        let now = 1_800_000_000.0; // 2027-01-15 08:00:00 UTC
        assert_eq!(alert_state(&path, now).unwrap(), json!({}));
        assert!(!path.exists());
        let aside = dir.join("state.json.damaged-20270115T080000Z");
        assert_eq!(fs::read(&aside).unwrap(), b"{\"format\":\"neko-notif");
        // A good file is read as it is; none at all is a fresh start.
        fs::write(&path, br#"{"attempts":2}"#).unwrap();
        assert_eq!(alert_state(&path, now).unwrap(), json!({"attempts": 2}));
        fs::remove_file(&path).unwrap();
        assert_eq!(alert_state(&path, now).unwrap(), json!({}));
        fs::remove_dir_all(&dir).unwrap();
    }
    #[test]
    fn a_retry_time_from_a_clock_that_was_ahead_never_holds_alerts_back() {
        let now = 1_800_000_000.0;
        assert!(delivery_due(&serde_json::json!(null), now));
        assert!(delivery_due(&serde_json::json!(now - 1.0), now));
        // A retry or the minimum interval still waits (both are at most an hour).
        assert!(!delivery_due(&serde_json::json!(now + 300.0), now));
        assert!(!delivery_due(&serde_json::json!(now + 3600.0), now));
        // Set a day ahead, before the clock was put back: due now.
        assert!(delivery_due(&serde_json::json!(now + 86400.0), now));
    }
    #[test]
    fn every_monitored_app_and_job_can_notify() {
        // Alerts without a label are dropped, so every id the dashboard can raise needs one.
        for &(job, ..) in crate::collect::JOBS.iter() {
            assert!(label(&format!("backup:{job}")).is_some(), "backup:{job}");
        }
        for &(app, ..) in crate::collect::APPS.iter() {
            assert!(label(&format!("app:{app}")).is_some(), "app:{app}");
        }
        for app in ["immich", "nextcloud"] {
            assert!(
                label(&format!("major-update:{app}")).is_some(),
                "major-update:{app}"
            );
        }
        // The names the Backups page and the glossary use.
        for (job, name) in [
            ("external", "Weekly USB copy: "),
            ("applications", "Nightly app backup: "),
        ] {
            let said = label(&format!("backup:{job}")).unwrap();
            assert!(said.starts_with(name), "{said}");
        }
        assert_eq!(
            label("backup:maintenance").unwrap(),
            "Monthly check: the latest run didn't fully complete, a run is overdue, or its schedule is off."
        );
        assert_eq!(
            label("array-lost:md-md0").unwrap(),
            "RAID array md0 has lost a drive."
        );
        assert_eq!(
            label("array-errors:btrfs-aabbccdd").unwrap(),
            "Btrfs pool aabbccdd reports drive errors."
        );
        assert!(label("array-lost:nonsense").is_none());
        // Every drive and setup alert the dashboard raises reaches the phone too.
        for id in [
            "mount:d3",
            "space:d3",
            "smart:d42",
            "heat:d42",
            "cable:d42",
            "cable:0123456789abcdef",
            "timezone:changed",
            "backup:same-drive",
            "setup:apps",
        ] {
            assert!(label(id).is_some(), "{id}");
        }
        assert_eq!(
            label("mount:d3").unwrap(),
            "Extra drive d3 needs attention."
        );
        assert!(label("mount:d1").is_none() && label("setup:a b").is_none());
    }
    /// The phone names the drive, and says the same line when it is fixed.
    #[test]
    fn a_failed_drive_is_named_on_the_phone_and_when_it_is_fixed() {
        let id = "array-lost:md-md0".to_string();
        let row = json!({"id": "md-md0", "name": "RAID1 array md0", "holds_names": ["Media drive"],
            "layout": "raid1", "failed": [{"model": "WDC WD40EFRX", "serial": "WD-WCC7K1234567",
                "size_bytes": 4_000_787_030_016u64}]});
        let sent = |snapshot: Value, entries: &mut Value, recovered: bool| {
            let events = [(id.clone(), recovered, "critical".to_string())];
            keep_lines(&snapshot, &events, entries);
            health_message(&events, entries)
        };
        let mut entries = json!({});
        let line =
            "Media drive: a mirror lost a drive. WDC WD40EFRX, 4.0 TB, serial number WD-WCC7K1234567.";
        assert_eq!(
            sent(json!({"arrays": [row]}), &mut entries, false),
            format!("NekoServer health update\nUrgent: {line} Open Drives.")
        );
        // The mirror is whole again, and names no failed drive any more.
        let whole = json!({"arrays": [{"id": "md-md0", "status": "healthy"}]});
        assert_eq!(
            sent(whole, &mut entries, true),
            format!("NekoServer health update\nFixed: {line}")
        );
        // No drive named: the line of the alert's id, as before.
        let unnamed = json!({"arrays": [{"id": "md-md0", "unsure": "no_note"}]});
        assert!(sent(unnamed, &mut json!({}), false)
            .ends_with("Urgent: RAID array md0 has lost a drive. Open Drives."));
    }
    /// A degraded array alerts once, recovers only when its row is back and healthy, and
    /// is dropped silently when the array itself is taken away.
    #[test]
    fn an_array_alert_recovers_only_with_the_array_listed_again() {
        let alerts = json!([{"id":"array-lost:md-md0","level":"critical"}]);
        let degraded = |now: f64| {
            let mut s = snapshot(now, alerts.clone());
            s["arrays"] = json!([{"id":"md-md0","status":"degraded"}]);
            s
        };
        let (state, events) = plan(&degraded(1000.), &json!({}), 1000., 180, 43200);
        assert!(events.is_empty(), "debounced at first sight");
        let (mut state, events) = plan(&degraded(1200.), &state, 1200., 180, 43200);
        assert_eq!(
            events,
            vec![(
                "array-lost:md-md0".to_string(),
                false,
                "critical".to_string()
            )]
        );
        state["entries"]["array-lost:md-md0"]["last_sent"] = json!(1200.0);
        // Health unreadable: no recovery is claimed.
        let mut blind = snapshot(1400., json!([]));
        blind["arrays"] = json!([{"id":"md-md0","status":"unknown"}]);
        let (_, events) = plan(&blind, &state, 1400., 180, 43200);
        assert!(events.is_empty(), "{events:?}");
        // Whole again: the alert is gone and the array reports healthy -> recovered.
        let mut whole = snapshot(1500., json!([]));
        whole["arrays"] = json!([{"id":"md-md0","status":"healthy"}]);
        // (debounce 0: what is tested is the evidence; the wait has its own test)
        let (_, events) = plan(&whole, &state, 1500., 0, 43200);
        assert_eq!(
            events,
            vec![(
                "array-lost:md-md0".to_string(),
                true,
                "recovered".to_string()
            )]
        );
        // The array was stopped or taken out: dropped, nothing "recovered".
        let mut gone = snapshot(1600., json!([]));
        gone["arrays"] = json!([]);
        let (after, events) = plan(&gone, &state, 1600., 180, 43200);
        assert!(events.is_empty(), "{events:?}");
        assert!(after["entries"]["array-lost:md-md0"].is_null());
    }
    use super::*;
    fn snapshot(now: f64, alerts: Value) -> Value {
        json!({"format":"neko-dashboard-v1","generated_at":now,"alerts":alerts,"applications":[{"id":"sonarr","state":"running","health":"healthy","responding":true}],"storage":[],"backups":[],"media":{"status":"current"},"metrics":{"temperature":40}})
    }
    /// A Tailscale or outside-monitor state that could not be read does not clear their
    /// alerts: "Fixed" is never sent for a problem nobody has looked at.
    #[test]
    fn an_unreadable_sign_in_or_check_in_is_not_recovered() {
        let opened = |id: &str| {
            json!({"format":"neko-notifications-v1","attempts":0,
                "entries":{id:{"first_seen":0.0,"last_sent":10.0,"sent_level":"warning"}}})
        };
        let ids =
            |e: &Vec<(String, bool, String)>| e.iter().map(|(i, ..)| i.clone()).collect::<Vec<_>>();
        for (id, blind, seen) in [
            (
                "tailscale:login",
                json!(null),
                json!({"state":"Running","days_left":null}),
            ),
            (
                "tailscale:login",
                json!({"state":"unknown","days_left":null}),
                json!({"state":"Running","days_left":90}),
            ),
            (
                "tailscale:expiry",
                json!({"state":"NeedsLogin","days_left":null}),
                json!({"state":"Running","days_left":null}),
            ),
        ] {
            let mut s = snapshot(1000., json!([]));
            s["tailscale"] = blind;
            let (state, e) = plan(&s, &opened(id), 1000., 180, 43200);
            assert!(e.is_empty(), "{id}: {e:?}");
            assert!(state["entries"][id].is_object(), "{id}");
            s["tailscale"] = seen;
            // (debounce 0: what is tested is the evidence; the wait has its own test)
            let (_, e) = plan(&s, &opened(id), 1000., 0, 43200);
            assert_eq!(ids(&e), [id]);
        }
        let mut s = snapshot(1000., json!([]));
        s["heartbeat"] = json!({"status":"unknown","timer":{"installed":true}});
        let (state, e) = plan(&s, &opened("heartbeat:delivery"), 1000., 180, 43200);
        assert!(
            e.is_empty() && state["entries"]["heartbeat:delivery"].is_object(),
            "{e:?}"
        );
        s["heartbeat"] = json!({"status":"pass","timer":{"installed":true}});
        // (debounce 0: what is tested is the evidence; the wait has its own test)
        let (_, e) = plan(&s, &opened("heartbeat:delivery"), 1000., 0, 43200);
        assert_eq!(ids(&e), ["heartbeat:delivery"]);
        // Switched off: dropped, nothing sent.
        s["heartbeat"] = json!({"status":"unknown","timer":{"installed":false}});
        let (state, e) = plan(&s, &opened("heartbeat:delivery"), 1000., 180, 43200);
        assert!(
            e.is_empty() && state["entries"]["heartbeat:delivery"].is_null(),
            "{e:?}"
        );
    }
    /// The lookup's result missing, old or changed to another failure is no recovery.
    #[test]
    fn name_lookup_and_the_internet_are_back_only_once_a_name_was_found() {
        use crate::name_lookup::{INTERNET_DOWN, NOT_KNOWN, WORKS};
        let sent = |id: &str| {
            json!({"format":"neko-notifications-v1","attempts":0,
                "entries":{id:{"first_seen":0.0,"last_sent":10.0,"sent_level":"warning"}}})
        };
        for id in ["name-lookup", "internet"] {
            assert!(label(id).is_some(), "{id}");
            let mut s = snapshot(1000., json!([]));
            for not_back in [Value::Null, json!(NOT_KNOWN), json!(INTERNET_DOWN)] {
                s["name_lookup"] = json!({"status": not_back});
                let (state, e) = plan(&s, &sent(id), 1000., 0, 43200);
                assert!(e.is_empty(), "{id}: {e:?}");
                assert!(state["entries"][id].is_object(), "{id}");
            }
            s["name_lookup"] = json!({"status": WORKS});
            let (_, e) = plan(&s, &sent(id), 1000., 0, 43200);
            assert_eq!(e, [(id.to_string(), true, "recovered".to_string())]);
        }
    }
    /// A NAS connection recovers only when Linux says it is logged in again, and
    /// a connection no longer kept is dropped quietly; a read-only drive is not "back".
    #[test]
    fn a_nas_connection_recovers_only_when_logged_in_again() {
        let id = "nas:iqn.2026-11.lab.nas:media";
        assert_eq!(
            label(id).as_deref(),
            Some("Your network storage box is not connected.")
        );
        assert!(label("nas:x;rm").is_none());
        let opened = json!({"format":"neko-notifications-v1","attempts":0,
            "entries":{id:{"first_seen":0.0,"last_sent":10.0,"sent_level":"critical"}}});
        let mut s = snapshot(1000., json!([]));
        s["network_storage"] =
            json!({"targets": [{"target": "iqn.2026-11.lab.nas:media", "state": "reconnecting"}]});
        let (_, e) = plan(&s, &opened, 1000., 180, 43200);
        assert!(e.is_empty(), "{e:?}");
        s["network_storage"]["targets"][0]["state"] = json!("connected");
        // (debounce 0: what is tested is the evidence; the wait has its own test)
        let (_, e) = plan(&s, &opened, 1000., 0, 43200);
        assert_eq!(e[0].0, id);
        s["network_storage"] = Value::Null;
        let (state, e) = plan(&s, &opened, 1000., 180, 43200);
        assert!(e.is_empty() && state["entries"][id].is_null(), "{e:?}");
        let mount = json!({"format":"neko-notifications-v1","attempts":0,
            "entries":{"mount:media_hdd":{"first_seen":0.0,"last_sent":10.0,"sent_level":"critical"}}});
        let mut s = snapshot(1000., json!([]));
        s["storage"] = json!([{"id": "media_hdd", "status": "mounted", "read_only": true}]);
        let (_, e) = plan(&s, &mount, 1000., 180, 43200);
        assert!(e.is_empty(), "{e:?}");
    }
    #[test]
    fn rejects_destination_injection() {
        for s in [
            "http://host/topic",
            "https://user:secret@host/topic",
            "https://host/topic?x=y",
            "https://host/topic\nheader=x",
            "https://host:0/topic",
        ] {
            assert!(!endpoint(s));
        }
        assert!(endpoint("https://ntfy.example:8443/private_topic"));
    }
    #[test]
    fn transient_failure_is_debounced() {
        let s = snapshot(1000., json!([{"id":"app:sonarr","level":"warning"}]));
        let (state, e) = plan(&s, &json!({}), 1000., 180, 43200);
        assert!(e.is_empty());
        let (_, e) = plan(
            &snapshot(1200., s["alerts"].clone()),
            &state,
            1200.,
            180,
            43200,
        );
        assert_eq!(e.len(), 1);
    }
    #[test]
    fn mount_alert_is_immediate() {
        let (_, e) = plan(
            &snapshot(1000., json!([{"id":"mount:data_ssd","level":"critical"}])),
            &json!({}),
            1000.,
            180,
            43200,
        );
        assert_eq!(e.len(), 1);
    }
    /// The upgrade failed and going back failed too: said at once, with where to go, and
    /// "Fixed" only once the upgrade's record is gone.
    #[test]
    fn a_way_back_that_stopped_is_sent_at_once_and_fixed_when_its_record_is_gone() {
        let alert = json!([{"id": "backup:upgrade", "level": "critical"}]);
        let mut s = snapshot(1000., alert.clone());
        s["nekoserver_release"] =
            json!({"upgrading": true, "upgrade_progress": {"phase": "back_failed"}});
        let (mut state, events) = plan(&s, &json!({}), 1000., 180, 43200);
        assert_eq!(
            events,
            vec![(
                crate::collect::WAY_BACK_STOPPED.to_string(),
                false,
                "critical".to_string()
            )]
        );
        assert_eq!(
            health_message(&events, &state["entries"]),
            "NekoServer health update\nUrgent: The NekoServer upgrade failed, and so did going back to the earlier release. The dashboard shows which apps are running. Open Updates for the command that fixes it."
        );
        record_sent(&mut state, &events, 1000., 300);
        // A reading without the apps drive says nothing about it.
        let (state, events) = plan(&snapshot(1100., json!([])), &state, 1100., 0, 43200);
        assert!(events.is_empty(), "{events:?}");
        let mut done = snapshot(1200., json!([]));
        done["nekoserver_release"] = json!({"upgrading": false, "upgrade_progress": null});
        let (_, events) = plan(&done, &state, 1200., 0, 43200);
        assert_eq!(
            events,
            vec![(
                crate::collect::WAY_BACK_STOPPED.to_string(),
                true,
                "recovered".to_string()
            )]
        );
        // An upgrade that only failed keeps its own message, after the usual wait.
        let (_, events) = plan(&snapshot(1000., alert), &json!({}), 1000., 180, 43200);
        assert!(events.is_empty(), "{events:?}");
    }
    #[test]
    fn unsent_recovery_is_silent() {
        let (state, _) = plan(
            &snapshot(1000., json!([{"id":"app:sonarr","level":"warning"}])),
            &json!({}),
            1000.,
            180,
            43200,
        );
        let (state, e) = plan(&snapshot(1100., json!([])), &state, 1100., 180, 43200);
        assert!(e.is_empty());
        assert!(state["entries"].as_object().unwrap().is_empty());
    }
    #[test]
    fn stale_input_never_recovers_reported_problem() {
        let previous = json!({"format":"neko-notifications-v1","entries":{"app:sonarr":{"last_sent":1000,"first_seen":900,"sent_level":"warning"}}});
        let (_, e) = plan(&json!({}), &previous, 2000., 0, 43200);
        assert!(!e.iter().any(|(_, r, _)| *r));
    }
    #[test]
    fn a_recovery_that_lasts_a_moment_sends_nothing() {
        // A problem that goes away for one reading does not send RECOVERED.
        let sent = json!({"format":"neko-notifications-v1","entries":{"app:sonarr":{"last_sent":1000,"first_seen":900,"sent_level":"warning"}}});
        let alert = json!([{"id":"app:sonarr","level":"warning"}]);
        let (state, e) = plan(&snapshot(1100., json!([])), &sent, 1100., 180, 43200);
        assert!(e.is_empty(), "{e:?}");
        // Back a minute later: no RECOVERED, and no new alert (it was sent already).
        let (state, e) = plan(&snapshot(1160., alert.clone()), &state, 1160., 180, 43200);
        assert!(e.is_empty(), "{e:?}");
        assert!(state["entries"]["app:sonarr"]["cleared_at"].is_null());
        // Gone for good: RECOVERED once it has stayed away as long as the debounce.
        let (state, e) = plan(&snapshot(1200., json!([])), &state, 1200., 180, 43200);
        assert!(e.is_empty(), "{e:?}");
        let (_, e) = plan(&snapshot(1380., json!([])), &state, 1380., 180, 43200);
        assert_eq!(e, vec![("app:sonarr".into(), true, "recovered".into())]);
    }
    #[test]
    fn reported_problem_recovers_on_fresh_input() {
        let previous = json!({"format":"neko-notifications-v1","entries":{"app:sonarr":{"last_sent":1000,"first_seen":900,"sent_level":"warning"}}});
        let (_, e) = plan(&snapshot(2000., json!([])), &previous, 2000., 0, 43200);
        assert_eq!(e, vec![("app:sonarr".into(), true, "recovered".into())]);
    }
    #[test]
    fn service_alerts_notify_and_recover_only_with_evidence() {
        // Every service the collector watches can raise both of its alerts.
        for (unit, _) in crate::collect::STARTUP.iter() {
            assert!(
                label(&format!("startup:{unit}")).is_some(),
                "startup:{unit}"
            );
            assert!(
                label(&format!("startup:{unit}:failed")).is_some(),
                "startup:{unit}:failed"
            );
        }
        assert_eq!(
            label("startup:smb.service:failed").unwrap(),
            "Shared folders (Samba) stopped with an error."
        );
        assert_eq!(
            label("startup:docker.service:silent").unwrap(),
            "Apps (Docker) is not responding."
        );
        let alert = json!([{"id":"startup:smb.service:failed","level":"critical"}]);
        let (_, e) = plan(&snapshot(1000., alert), &json!({}), 1000., 0, 43200);
        assert_eq!(
            e,
            vec![(
                "startup:smb.service:failed".into(),
                false,
                "critical".into()
            )]
        );
        let previous = json!({"format":"neko-notifications-v1","entries":{"startup:smb.service:failed":{"last_sent":1000}}});
        // The alert is gone but the service list is missing (systemctl failed): no recovery.
        let (_, e) = plan(&snapshot(2000., json!([])), &previous, 2000., 0, 43200);
        assert!(e.is_empty(), "{e:?}");
        // Listed and running again: recovered.
        let mut s = snapshot(2000., json!([]));
        s["startup"] = json!([{"unit":"smb.service","enabled":true,"active":"active"}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert_eq!(
            e,
            vec![(
                "startup:smb.service:failed".into(),
                true,
                "recovered".into()
            )]
        );
    }
    #[test]
    fn an_alert_about_something_no_longer_looked_after_is_dropped_quietly() {
        let previous = json!({"format":"neko-notifications-v1","entries":{
            "backup:archive":{"last_sent":1000},"app:qbittorrent":{"last_sent":1000}}});
        let mut s = snapshot(2000., json!([]));
        s["backups"] = json!([{"id":"archive","status":"disabled"}]);
        // qBittorrent is not in the list any more: taken out of the selection.
        let (state, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(
            e.is_empty(),
            "no RECOVERED for what was switched off: {e:?}"
        );
        assert!(state["entries"].as_object().unwrap().is_empty(), "{state}");
    }
    #[test]
    fn an_app_that_runs_but_does_not_answer_has_not_recovered() {
        let previous =
            json!({"format":"neko-notifications-v1","entries":{"app:sonarr":{"last_sent":1000}}});
        let mut s = snapshot(2000., json!([]));
        s["applications"] =
            json!([{"id":"sonarr","state":"running","health":"unknown","responding":false}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(e.is_empty(), "{e:?}");
        let shown = crate::collect::alerts(&s);
        assert!(shown
            .as_array()
            .unwrap()
            .iter()
            .any(|a| a["id"] == "app:sonarr" && a["level"] == "critical"));
    }
    #[test]
    fn an_app_whose_answer_is_not_known_yet_has_not_recovered() {
        // A missing or null "responding" (no current check, or the app restarted since
        // the last one) is not a recovery; only a check that reached the app and got an
        // answer is.
        let previous =
            json!({"format":"neko-notifications-v1","entries":{"app:sonarr":{"last_sent":1000}}});
        for responding in [Value::Null, json!("maybe")] {
            let mut s = snapshot(2000., json!([]));
            s["applications"] = json!([{"id":"sonarr","state":"running","health":"healthy","responding":responding}]);
            let (_, e) = plan(&s, &previous, 2000., 0, 43200);
            assert!(e.is_empty(), "{e:?}");
        }
        let mut s = snapshot(2000., json!([]));
        s["applications"] = json!([{"id":"sonarr","state":"running","health":"healthy"}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(e.is_empty(), "{e:?}");
        s["applications"] =
            json!([{"id":"sonarr","state":"running","health":"healthy","responding":true}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert_eq!(e, vec![("app:sonarr".into(), true, "recovered".into())]);
    }
    #[test]
    fn unknown_app_is_not_recovered() {
        let previous =
            json!({"format":"neko-notifications-v1","entries":{"app:sonarr":{"last_sent":1000}}});
        let mut s = snapshot(2000., json!([]));
        s["applications"] = json!([{"id":"sonarr","state":"unknown"}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(e.is_empty());
    }
    #[test]
    fn recovery_needs_evidence_for_every_monitored_app_and_job() {
        // Alerts were open; now Nextcloud's state is unknown and the failed jobs are only
        // running again. None of that proves recovery.
        let previous = json!({"format":"neko-notifications-v1","entries":{
            "app:nextcloud":{"last_sent":1000},
            "backup:maintenance":{"last_sent":1000},
            "backup:music":{"last_sent":1000}}});
        let mut s = snapshot(2000., json!([]));
        s["applications"] = json!([{"id":"nextcloud","state":"unknown"}]);
        s["backups"] =
            json!([{"id":"maintenance","status":"running"},{"id":"music","status":"running"}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(e.is_empty(), "{e:?}");
        // Real evidence: Nextcloud running and both jobs passed.
        s["applications"] =
            json!([{"id":"nextcloud","state":"running","health":"healthy","responding":true}]);
        s["backups"] = json!([{"id":"maintenance","status":"pass"},{"id":"music","status":"pass"}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert_eq!(e.len(), 3, "{e:?}");
    }
    #[test]
    fn every_app_and_job_needs_evidence_before_recovery() {
        let mut s = snapshot(2000., json!([]));
        s["applications"] = json!([]);
        let (_, unknown, _) = observations(&s, 2000.);
        for &(job, ..) in crate::collect::JOBS.iter() {
            assert!(unknown.contains(&format!("backup:{job}")), "{job}");
        }
        for &(app, ..) in crate::collect::APPS.iter() {
            assert!(unknown.contains(&format!("app:{app}")), "{app}");
        }
        for (check, _) in crate::collect::CHECKS {
            assert!(unknown.contains(&format!("integrity:{check}")), "{check}");
        }
    }
    #[test]
    fn damaged_backup_copies_alert_and_recover_only_when_the_checks_are_clean() {
        let previous = json!({"format":"neko-notifications-v1","entries":{"integrity:usb_photos":{"last_sent":1000}}});
        let mut s = snapshot(2000., json!([]));
        // No results yet: not a recovery.
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(e.is_empty(), "{e:?}");
        // Clean lists from quick runs only (no full check yet): still not a recovery.
        s["integrity"] = json!([{"id":"usb_photos","damaged":0,"both_damaged":0,"disagree":0,"missing":0,"full_at":null}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert!(e.is_empty(), "{e:?}");
        s["integrity"] = json!([{"id":"usb_photos","damaged":0,"both_damaged":0,"disagree":0,"missing":0,"full_at":1500.0}]);
        let (_, e) = plan(&s, &previous, 2000., 0, 43200);
        assert_eq!(e.len(), 1);
        assert!(label("integrity:usb_photos")
            .unwrap()
            .contains("failed the file check or are missing"));
    }
    #[test]
    fn untrusted_titles_and_ids_are_not_sent() {
        let (_, e) = plan(
            &snapshot(
                2000.,
                json!([{"id":"SECRET","level":"critical","title":"PRIVATE"},{"id":"app:sonarr","level":"warning","title":"PRIVATE"}]),
            ),
            &json!({}),
            2000.,
            0,
            43200,
        );
        assert_eq!(e.len(), 1);
        assert!(!label(&e[0].0).unwrap().contains("PRIVATE"));
    }
}

#[cfg(test)]
mod review_tests {
    use super::*;
    /// Every alert the collector can raise, all at once: each one must have a label, or
    /// the phone never hears about it.
    #[test]
    fn every_collector_alert_can_reach_the_phone() {
        let mut both = vec![];
        for (state, days_left) in [
            ("NeedsLogin", Value::Null),
            ("Running", json!(3.0)),
            ("Stopped", Value::Null),
        ] {
            let drives: Vec<Value> = ["os", "data_ssd", "media_hdd"]
                .iter()
                .flat_map(|id| {
                    [
                        json!({"id": id, "name": id, "status": "missing", "smart": {"status": "fail"}}),
                        json!({"id": id, "name": id, "status": "mounted", "used_percent": 99.0, "smart": {"status": "warning", "too_hot": true}}),
                    ]
                })
                .collect();
            let s = json!({
                "notifications": {"status": "fail"},
                "heartbeat": {"status": "stale"},
                "name_lookup": {"status": crate::name_lookup::LOOKUP_DOWN},
                "tailscale": {"state": state, "days_left": days_left, "owner_choice": "others"},
                "startup": crate::collect::STARTUP.iter().map(|(u, n)| json!({"unit": u, "name": n, "active": "failed", "enabled": false})).collect::<Vec<_>>(),
                "storage": drives,
                "metrics": {"memory_percent": 99.0, "temperature": 99.0},
                "applications": crate::collect::APPS.iter().map(|(id, name, ..)| json!({"id": id, "name": name, "state": "exited"})).collect::<Vec<_>>(),
                "backups": crate::collect::JOBS.iter().map(|(id, name, ..)| json!({"id": id, "name": name, "status": "fail", "timer": {"installed": true}})).collect::<Vec<_>>(),
                "backup_key": false,
                "integrity": crate::collect::CHECKS.iter().map(|(id, name)| json!({"id": id, "name": name, "damaged": 1})).collect::<Vec<_>>(),
                "updates": [{"app": "immich", "name": "Immich"}, {"app": "nextcloud", "name": "Nextcloud"}],
                "media": {"status": "stale", "counts": {"fail": 1}},
                "shared_folders": {"held": ["jellyfin"], "shares": [{"holds": "movies", "path": "/mnt/tank/films", "share": "nas:/tank", "ready": false, "apps": ["jellyfin"]}]},
            });
            both.extend(crate::collect::alerts(&s).as_array().unwrap().clone());
        }
        let ids: BTreeSet<&str> = both.iter().filter_map(|a| a["id"].as_str()).collect();
        for id in [
            "share:movies",
            "tailscale:login",
            "tailscale:off",
            "tailscale:expiry",
            crate::collect::OWNER_CHOICE,
            "backup-key",
            "heartbeat:delivery",
            "name-lookup",
            "heat:data_ssd",
        ] {
            assert!(ids.contains(id), "{id} not raised: {ids:?}");
        }
        for id in &ids {
            assert!(label(id).is_some(), "no label for {id}");
        }
    }
    /// A 5-minute collection interval is allowed: a reading 200 s old is current, and its
    /// alerts are acted on.
    #[test]
    fn a_slower_collector_is_not_monitoring_unavailable() {
        let now = 10_000.0;
        let s = json!({"format":"neko-dashboard-v1","generated_at":now-200.0,"collect_interval":300,"late_after":crate::collect::late_after(300),
            "alerts":[{"id":"mount:media_hdd","level":"critical"}],"applications":[],"storage":[],"backups":[]});
        let (_, events) = plan(&s, &json!({}), now, 0, 43200);
        assert!(
            events.iter().any(|e| e.0 == "mount:media_hdd"),
            "{events:?}"
        );
        assert!(
            !events.iter().any(|e| e.0 == "monitoring-stale"),
            "{events:?}"
        );
        // At the default interval a reading 200 s old is late (never stricter than 3
        // minutes): the snapshot says so itself, as it tells the page (one rule).
        let mut late = s.clone();
        late["collect_interval"] = json!(60);
        late["late_after"] = json!(crate::collect::late_after(60));
        let (_, events) = plan(&late, &json!({}), now, 0, 43200);
        assert!(
            events.iter().any(|e| e.0 == "monitoring-stale"),
            "{events:?}"
        );
    }
    /// The 12-hour reminder of a problem already sent goes at a low priority, not ntfy's
    /// urgent one, so a problem first sent at night does not wake the phone every night
    /// it lasts.
    #[test]
    fn only_a_new_urgent_problem_is_sent_as_urgent() {
        let snapshot = |now: f64, alerts: Value| json!({"format":"neko-dashboard-v1","generated_at":now,"alerts":alerts,"applications":[{"id":"sonarr","state":"running","health":"healthy","responding":true}],"storage":[],"backups":[],"media":{"status":"current"},"metrics":{"temperature":40}});
        let alerts = json!([{"id":"app:jellyfin","level":"critical"}]);
        let (state, events) = plan(
            &snapshot(1000., alerts.clone()),
            &json!({}),
            1000.,
            0,
            43200,
        );
        assert_eq!(priority(&events, &state["entries"]), 5);
        // Sent at 1000 (as run() records a delivered message), still there 12 hours on.
        let mut sent = state;
        sent["entries"]["app:jellyfin"]["last_sent"] = json!(1000.);
        sent["entries"]["app:jellyfin"]["sent_level"] = json!("critical");
        let later = 1000. + 43200.;
        let (state, events) = plan(&snapshot(later, alerts), &sent, later, 0, 43200);
        assert_eq!(events.len(), 1, "{events:?}");
        assert_eq!(priority(&events, &state["entries"]), 2);
        // A new warning beside the reminder: the phone's normal sound.
        let both =
            json!([{"id":"app:jellyfin","level":"critical"},{"id":"app:sonarr","level":"warning"}]);
        let (state, events) = plan(&snapshot(later, both), &sent, later, 0, 43200);
        assert_eq!(events.len(), 2, "{events:?}");
        assert_eq!(priority(&events, &state["entries"]), 3);
        // Sent as a warning, urgent now: that is news, sent as urgent.
        let mut warned = sent.clone();
        warned["entries"]["app:jellyfin"]["sent_level"] = json!("warning");
        let urgent = json!([{"id":"app:jellyfin","level":"critical"}]);
        let (state, events) = plan(&snapshot(1500., urgent), &warned, 1500., 0, 43200);
        assert_eq!(priority(&events, &state["entries"]), 5);
    }
    /// A shared folder of films on the network not answering (Jellyfin stopped for it)
    /// reaches the phone, as it is urgent on the dashboard, and is back only once its check
    /// says it answers again.
    #[test]
    fn a_shared_folder_that_does_not_answer_reaches_the_phone_and_recovers_on_evidence() {
        let snapshot = |shares: Value, alerts: Value| json!({"format":"neko-dashboard-v1","generated_at":1000.0,"alerts":alerts,"applications":[],"storage":[],"backups":[],"media":{"status":"current"},"metrics":{"temperature":40,"memory_percent":10},"shared_folders":{"shares":shares}});
        let row = |ready: bool| json!([{"holds": "movies", "ready": ready}]);
        let alert = json!([{"id": "share:movies", "level": "critical"}]);
        let (_, events) = plan(&snapshot(row(false), alert), &json!({}), 1000., 0, 43200);
        assert_eq!(
            events,
            vec![("share:movies".to_string(), false, "critical".to_string())]
        );
        let sent = json!({"format":"neko-notifications-v1","attempts":0,
            "entries":{"share:movies":{"first_seen":0.0,"last_sent":10.0,"sent_level":"critical"}}});
        // Its check could not be read (the app SSD away): not back.
        let (_, events) = plan(&snapshot(Value::Null, json!([])), &sent, 1000., 0, 43200);
        assert!(events.is_empty(), "{events:?}");
        // Not ready, its alert left out (its drive is away): not back either.
        let (_, events) = plan(&snapshot(row(false), json!([])), &sent, 1000., 0, 43200);
        assert!(events.is_empty(), "{events:?}");
        let (_, events) = plan(&snapshot(row(true), json!([])), &sent, 1000., 0, 43200);
        assert_eq!(
            events,
            vec![("share:movies".to_string(), true, "recovered".to_string())]
        );
        // Taken out of the settings: dropped, nothing recovered.
        let (state, events) = plan(&snapshot(json!([]), json!([])), &sent, 1000., 0, 43200);
        assert!(
            events.is_empty() && state["entries"]["share:movies"].is_null(),
            "{events:?}"
        );
    }

    /// Backup cards: their job and their reminder have labels for the phone;
    /// the reminder makes no sound, even when it is news; both go quietly away when the
    /// switch is turned off.
    #[test]
    fn the_backup_cards_reminder_is_sent_without_a_sound() {
        assert_eq!(
            label("backup:cards").as_deref(),
            Some("Backup cards: the latest run didn't fully complete, a run is overdue, or its schedule is off.")
        );
        assert_eq!(
            label("cards:quiet").as_deref(),
            Some("No backup card written for a while.")
        );
        let entries = json!({});
        let quiet = vec![("cards:quiet".to_string(), false, "warning".to_string())];
        assert_eq!(priority(&quiet, &entries), 2);
        let full = vec![("backup:cards".to_string(), false, "warning".to_string())];
        assert_eq!(priority(&full, &entries), 3);
        let gone = retired(&json!({"backups": []}));
        assert!(gone.contains("backup:cards") && gone.contains("cards:quiet"));
        assert!(
            !retired(&json!({"backups": [], "cards": {"enabled": true}})).contains("cards:quiet")
        );
    }
}
/// The short functions split out of `run` to keep it simple: what a send records.
/// `run` itself needs root; `plan` and `not_known_yet` are tested through `plan`.
#[cfg(test)]
mod split_helpers {
    use super::*;

    #[test]
    fn a_sent_message_marks_its_problems_and_forgets_its_recoveries() {
        let mut state = json!({"entries": {"mount:media": {}, "app:jellyfin": {"last_sent": 1.0}}, "attempts": 4});
        let events = vec![
            ("mount:media".to_string(), false, "critical".to_string()),
            ("app:jellyfin".to_string(), true, "recovered".to_string()),
        ];
        record_sent(&mut state, &events, 1000.0, 300);
        assert_eq!(
            state["entries"],
            json!({"mount:media": {"last_sent": 1000.0, "sent_level": "critical"}})
        );
        assert_eq!(state["attempts"], 0);
        assert_eq!(state["last_success"], 1000.0);
        assert_eq!(state["delivery_status"], "pass");
        assert_eq!(state["next_attempt"], 1300.0);
    }

    #[test]
    fn a_failed_message_waits_longer_each_time_up_to_an_hour() {
        let mut state = json!({"entries": {"mount:media": {}}});
        let mut waits = vec![];
        for _ in 0..12 {
            record_failed(&mut state, 1000.0);
            waits.push(state["next_attempt"].as_f64().unwrap() - 1000.0);
        }
        assert_eq!(
            waits[..8],
            [60.0, 120.0, 240.0, 480.0, 960.0, 1920.0, 3600.0, 3600.0]
        );
        assert_eq!(state["attempts"], 10);
        assert_eq!(state["delivery_status"], "fail");
        // Nothing sent: the entries stay as they were.
        assert_eq!(state["entries"], json!({"mount:media": {}}));
    }
}

/// When a problem or a recovery is due, what proves a drive recovered, and the
/// message's words.
#[cfg(test)]
mod split_tests {
    use super::*;

    const NOW: f64 = 100_000.0;

    /// A first sighting dated later than now (a clock put back) counts from now: with no
    /// wait it is sent at once, never held back by a time still to come.
    #[test]
    fn a_problem_first_seen_in_the_future_counts_from_now() {
        let mut entries =
            json!({"app:x":{"first_seen":NOW + 5000.0,"last_sent":null,"sent_level":null}});
        assert!(problem_due(
            &mut entries,
            "app:x",
            "warning",
            NOW,
            (0, 43200)
        ));
    }

    /// A message sent later than now (the clock put back) does not hold the next one back.
    #[test]
    fn a_message_sent_in_the_future_does_not_hold_the_next_back() {
        let mut entries =
            json!({"app:x":{"first_seen":0.0,"last_sent":NOW + 5000.0,"sent_level":"warning"}});
        assert!(problem_due(
            &mut entries,
            "app:x",
            "warning",
            NOW,
            (300, 43200)
        ));
    }

    /// One sent a moment ago waits for the repeat; once the repeat has passed it goes
    /// again, and one that became urgent goes at once.
    #[test]
    fn a_problem_just_sent_waits_for_the_repeat() {
        let entry = |sent: f64, level: &str| json!({"app:x":{"first_seen":0.0,"last_sent":sent,"sent_level":level}});
        let times = (300, 43200);
        assert!(!problem_due(
            &mut entry(NOW - 10.0, "warning"),
            "app:x",
            "warning",
            NOW,
            times
        ));
        assert!(problem_due(
            &mut entry(NOW - 43200.0, "warning"),
            "app:x",
            "warning",
            NOW,
            times
        ));
        assert!(problem_due(
            &mut entry(NOW - 10.0, "warning"),
            "app:x",
            "critical",
            NOW,
            times
        ));
        assert!(!problem_due(
            &mut entry(NOW - 10.0, "critical"),
            "app:x",
            "critical",
            NOW,
            times
        ));
    }

    /// A recovery dated later than now counts from now, and the date kept is now.
    #[test]
    fn a_recovery_cleared_in_the_future_counts_from_now() {
        let mut entry = json!({"cleared_at":NOW + 5000.0});
        assert!(recovery_due(&mut entry, NOW, 0));
        assert_eq!(entry["cleared_at"], json!(NOW));
        let mut entry = json!({"cleared_at":NOW - 10.0});
        assert!(!recovery_due(&mut entry, NOW, 300));
        assert!(recovery_due(&mut entry, NOW + 290.0, 300));
    }

    /// A drive is recovered only when it is mounted, writable, not waiting and without
    /// errors; its space only when it was read, its SMART only when it passed.
    #[test]
    fn a_drive_is_recovered_only_on_full_evidence() {
        let drives = ["good", "ro", "waiting", "errors", "nospace", "gone"];
        let mut unknown: BTreeSet<String> = ["mount", "space", "smart"]
            .iter()
            .flat_map(|kind| drives.iter().map(move |d| format!("{kind}:{d}")))
            .collect();
        let s = json!({"storage":[
            {"id":"good","status":"mounted","used_percent":40,"fs_errors":0,"smart":{"status":"pass"}},
            {"id":"ro","status":"mounted","read_only":true,"used_percent":40,"smart":{"status":"fail"}},
            {"id":"waiting","status":"mounted","waiting":true,"used_percent":40},
            {"id":"errors","status":"mounted","fs_errors":3,"used_percent":40},
            {"id":"nospace","status":"mounted","smart":{"status":"pass"}},
            {"id":"gone","status":"missing","used_percent":40,"smart":{"status":"pass"}}
        ]});
        recovered_drives(&s, &mut unknown);
        let left: BTreeSet<String> = [
            "mount:ro",
            "space:ro",
            "smart:ro",
            "mount:waiting",
            "space:waiting",
            "smart:waiting",
            "mount:errors",
            "space:errors",
            "smart:errors",
            "space:nospace",
            "mount:gone",
            "space:gone",
            "smart:gone",
        ]
        .iter()
        .map(|id| id.to_string())
        .collect();
        assert_eq!(unknown, left);
    }
    /// A drive has cooled down once its health was read and says so; a sleeping drive says
    /// nothing of its heat.
    #[test]
    fn a_drive_has_cooled_down_only_when_its_health_was_read() {
        let mut unknown: BTreeSet<String> = ["cool", "hot", "asleep"]
            .map(|d| format!("heat:{d}"))
            .into();
        let s = json!({"storage":[
            {"id":"cool","status":"mounted","smart":{"status":"pass","too_hot":false}},
            {"id":"hot","status":"mounted","smart":{"status":"pass","too_hot":true}},
            {"id":"asleep","status":"mounted","smart":{"status":"unknown","too_hot":false}}
        ]});
        recovered_drives(&s, &mut unknown);
        assert_eq!(
            unknown,
            ["heat:asleep", "heat:hot"].map(String::from).into()
        );
    }

    /// The first day of a drive's history ends an earlier release's alert without a "Fixed";
    /// later, an alert that ended is said to be fixed.
    #[test]
    fn an_alert_the_new_rules_do_not_know_goes_without_a_word() {
        let row = |new: bool| {
            json!({"storage": [{"id": "media_hdd", "status": "mounted",
                "smart": {"status": "pass", "new_history": new}}]})
        };
        assert!(retired(&row(true)).contains("smart:media_hdd"));
        assert!(!retired(&row(false)).contains("smart:media_hdd"));
    }
    /// A drive's health is said once and then once a week, not twice a day, and at once when it
    /// gets worse.
    #[test]
    fn a_drives_unchanged_health_is_not_said_every_day() {
        const HOUR: f64 = 3600.0;
        let mut entries = json!({});
        let mut due = |id: &str, level: &str, at: f64| {
            let every = 43_200u64.max(least_repeat(id));
            let due = problem_due(&mut entries, id, level, at, (180, every));
            if due {
                entries[id]["last_sent"] = json!(at);
                entries[id]["sent_level"] = json!(level);
            }
            due
        };
        for id in ["smart:media_hdd", "cable:media_hdd"] {
            assert!(!due(id, "warning", HOUR));
            assert!(due(id, "warning", 2.0 * HOUR));
            assert!(!due(id, "warning", 60.0 * HOUR), "{id}");
            assert!(due(id, "critical", 61.0 * HOUR), "{id}");
            assert!(due(id, "critical", (61.0 + 7.0 * 24.0) * HOUR), "{id}");
        }
        assert!(!due("space:media_hdd", "warning", HOUR));
        assert!(due("space:media_hdd", "warning", 2.0 * HOUR));
        assert!(due("space:media_hdd", "warning", 15.0 * HOUR));
    }

    /// Each line of the message: "still" only for a reminder of a problem, never for a
    /// recovery, even of a problem sent before.
    #[test]
    fn still_is_said_only_for_a_reminder() {
        let entries = json!({
            "memory-pressure":{"last_sent":1.0,"sent_level":"warning"},
            "temperature":{"last_sent":1.0,"sent_level":"warning"},
            "media-stale":{"last_sent":null}
        });
        let events = vec![
            ("memory-pressure".to_string(), false, "warning".to_string()),
            ("temperature".to_string(), true, "warning".to_string()),
            ("media-stale".to_string(), false, "critical".to_string()),
        ];
        assert_eq!(
            health_message(&events, &entries),
            "NekoServer health update\n\
             Still needs attention: Your server is low on memory. Open Processes.\n\
             Fixed: Your server's processor is too hot.\n\
             Urgent: App health checks are out of date. Open Server health."
        );
    }
}
