//! The family member's side: back up the photos, Nextcloud's files and the folders added to
//! the nest, retry by itself
//! when the connection breaks, list the restore points and restore one.
//!
//! What the page shows comes from `client/status.json`, which only this file writes:
//!
//! - `state`: `idle`, `scanning` (restic is looking at the files), `uploading`,
//!   `waiting_retry` (the connection broke; `next_retry_at` says when it tries again; or
//!   a restore is at work, and `before_hold` keeps what was said before),
//!   `completed`, `completed_unreadable` (a backup was saved but some files could not be
//!   read: `unreadable` names them) or `failed` (`error_kind` says why: `credentials`,
//!   `storage_full`, `no_repository`, `folders`, `gave_up`, `this_server`);
//! - `last_success`: the last backup restic saved, files it could not read left out, and
//!   only after the nest was asked again and listed it. A backup that was cut off is
//!   never one;
//! - `progress`, `attempt`, `unreadable`, `usage` (the slot: at least this much used, nearly full at 90%; `full` after a backup that did not fit).
//!
//! Only one backup runs at a time (a lock file); a backup that was running when the
//! server stopped is found by the next tick and tried again. Trying again runs the same
//! restic backup: what restic already saved in the repository's index is not sent again.
use super::invite::Invite;
use super::restic::{self, Event, Kind, Restic};
use super::{read, write, Place};
use crate::common::{self, Error, Result};
use crate::words::{counted, filled, listed, sentences, Forms, Given, How, Technical};
use serde_json::{json, Value};
use std::fs::File;
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, Instant};

/// Said of a nest at this server's own address: a nest is always another machine, so a
/// program on this server answering there would receive this home's files.
pub const AT_THIS_SERVER: &str = "This invite is for your own server, but a nest is always another machine. Pair again with the invite from your family member's nest";

/// The waits before each new try, in minutes: about four hours in all, and up to about
/// seven when the nest does not answer at all (restic waits up to 15 minutes for it on
/// each try). A nest still unreachable after that is left until the next scheduled
/// backup, and said so.
pub const RETRY_MINUTES: [u64; 8] = [2, 5, 10, 20, 40, 60, 60, 60];
/// The slot is said to be nearly full from here on, on the nest, which measures its disk.
pub const NEARLY_FULL: f64 = 0.95;
/// This home measures only what its restore points use (restic's index): the nest's disk
/// also holds files nothing uses any more until the tidy-up frees them, restic's index and
/// the filesystem's own room (a few percent), so this home says "nearly full" earlier.
const NEARLY_FULL_HERE: f64 = 0.90;
/// The longest one restic backup may run before it is stopped (and tried again).
const BACKUP_LIMIT: Duration = Duration::from_secs(20 * 3600);
/// How often the page's progress is written while restic runs.
const PROGRESS_EVERY: Duration = Duration::from_secs(3);
/// The states a backup is at work in.
pub(crate) const RUNNING: [&str; 2] = ["scanning", "uploading"];
/// The tag on every Family Nest snapshot.
const TAG: &str = "nekoserver-nest";

/// Why a backup starts.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    /// "Back up now" on the page.
    Asked,
    /// The time chosen for it came.
    Scheduled,
    /// An earlier try failed on the way, and its wait is over.
    Retry,
}

/// The invite this home was paired with, or None before pairing.
pub fn paired(place: &Place) -> Option<Invite> {
    Invite::from_value(&read(&place.pairing_file()))
}

/// The pairing for a job that reaches the nest, at the nest's address now: Tailscale is
/// asked for the address of the nest's name, and a new one (the nest added to Tailscale
/// again) is followed and kept. The invite and the Recovery Kit hold the old address,
/// so without this the backups would fail with "connection lost" for good.
fn paired_now(place: &Place) -> Option<Invite> {
    let mut invite = paired(place)?;
    if invite.host_name.is_empty() {
        return Some(invite);
    }
    let tool = place.settings["tailscale"].as_str().unwrap_or("tailscale");
    let (code, said) = common::probe(&[tool, "ip", "-4", &invite.host_name], 20);
    let now = said.lines().next().unwrap_or("").trim().to_string();
    if code == 0 && now != invite.address && crate::nest::invite::tailscale_ipv4(&now) {
        println!("{}", filled(
            "Family Nest: the nest {name} has a new Tailscale address, {new} (it was {old}). Your server uses the new one.",
            &[
                ("name", &Technical(&invite.host_name)),
                ("new", &Technical(&now)),
                ("old", &Technical(&invite.address)),
            ],
        ));
        invite.address = now;
        let _ = common::atomic_json(&place.pairing_file(), &invite.to_value());
    }
    Some(invite)
}

/// restic, opening this home's repository at the nest.
pub fn restic_for(place: &Place, invite: &Invite) -> Restic {
    Restic {
        program: place.restic.clone(),
        repository: invite.repository(),
        password: invite.key.clone(),
        cache: place.cache(),
    }
}

fn secrets(invite: &Invite) -> [&str; 2] {
    [invite.password.as_str(), invite.key.as_str()]
}

/// The folders to back up, from the page's settings.
pub fn folders(settings: &Value) -> Vec<PathBuf> {
    settings["folders"]
        .as_array()
        .map(|list| {
            list.iter()
                .filter_map(Value::as_str)
                .map(PathBuf::from)
                .collect()
        })
        .unwrap_or_default()
}

/// The key of a nest's settings.json that names the apps' folders (APP_FOLDERS) the person
/// unticked. One not named there is backed up, so a server from before this setting and a
/// new pairing both send them.
pub const OPTED_OUT: &str = "opted_out";

/// The apps whose files go to every nest unless they are unticked: Immich's photo library
/// and Nextcloud's files, by their ids in the "app_folders" of the nest's own settings.
/// Setup writes there where each one is now, for the apps this server has
/// (modules/family_nest.py), so a moved library is followed.
pub const APP_FOLDERS: [&str; 2] = [PHOTOS_ID, CLOUD_ID];
pub const PHOTOS_ID: &str = "photos";
pub const CLOUD_ID: &str = "cloud";

/// The folder of one app's files (APP_FOLDERS), and whether it is ticked for this nest.
pub struct AppFolder {
    pub id: &'static str,
    pub path: PathBuf,
    pub chosen: bool,
}

/// The apps' folders this server has, as `settings` (the page's) choose them.
pub fn app_folders(place: &Place, settings: &Value) -> Vec<AppFolder> {
    let opted_out = settings[OPTED_OUT].as_array();
    APP_FOLDERS
        .into_iter()
        .filter_map(|id| {
            let path = PathBuf::from(place.settings["app_folders"][id].as_str()?);
            let chosen = !opted_out.is_some_and(|ids| ids.iter().any(|o| o == id));
            path.is_absolute().then_some(AppFolder { id, path, chosen })
        })
        .collect()
}

/// Everything chosen for the backups to this nest: the folders the person added, then the
/// apps' folders that are ticked, but for one a folder before it holds already.
pub fn chosen_folders(place: &Place, settings: &Value) -> Vec<PathBuf> {
    let mut chosen = folders(settings);
    for app in app_folders(place, settings) {
        if app.chosen && !chosen.iter().any(|folder| app.path.starts_with(folder)) {
            chosen.push(app.path);
        }
    }
    chosen
}

/// What the apps need to come back after a disaster, on the media drive: always backed up
/// to every nest with the chosen folders (the owner's decision of 2026-12-20), so a
/// Recovery Kit brings the apps back without anyone knowing to choose these folders.
/// Setup's restore puts them back in their places on a new server, where setup and the
/// recovery menu find them. restic encrypts them on their way; the nest's own key could
/// open them, as it can the chosen folders (THREAT-MODEL.md), but for the password lists,
/// which stay sealed with the backup password.
pub const ALWAYS: [(&str, &str); 4] = [
    (
        "backups/password-lists",
        "the list of app passwords, sealed with your backup password",
    ),
    (
        "backups/media-applications",
        "the apps' settings (the nightly app backup)",
    ),
    (
        "backups/immich-database",
        "Immich's database copies (albums, people, faces)",
    ),
    (
        "backups/nextcloud-nightly",
        "Nextcloud's settings, program and database (its nightly backup)",
    ),
];

/// The folders of ALWAYS this server has, each with what it is: those that are there and
/// hold something (a media drive not mounted shows only an empty folder).
pub fn always_included(place: &Place) -> Vec<(PathBuf, &'static str)> {
    let media = place.settings["media_mount"]
        .as_str()
        .or(place.settings["data_mount"].as_str())
        .unwrap_or("");
    let Ok(media) = common::mount_path(media) else {
        return vec![];
    };
    ALWAYS
        .iter()
        .map(|(folder, what)| (media.join(folder), *what))
        .filter(|(path, _)| holds_something(path))
        .collect()
}

/// Which backup is due now, if any. `always`: something goes along that nobody typed (an
/// app's files, or something of ALWAYS), so a backup is scheduled also with no folder added.
pub fn due(
    settings: &Value,
    status: &Value,
    today: &(String, u32),
    now: u64,
    asked: bool,
    always: bool,
) -> Option<Why> {
    if asked {
        return Some(Why::Asked);
    }
    if status["state"] == "waiting_retry" && status["next_retry_at"].as_u64().unwrap_or(0) <= now {
        return Some(Why::Retry);
    }
    let time = settings["time"].as_str().unwrap_or("02:00");
    let last = status["last_scheduled_day"].as_str().unwrap_or("");
    ((always || !folders(settings).is_empty()) && super::daily_due(time, last, today))
        .then_some(Why::Scheduled)
}

/// A backup that says it is at work while nobody holds the lock was cut off (the
/// server stopped, the service was killed): it waits to be tried again at once.
pub fn cut_off(mut status: Value, now: u64) -> Value {
    if RUNNING.contains(&status["state"].as_str().unwrap_or("")) {
        // Counted as a try, so a backup that keeps stopping before restic even runs (its
        // status not written, restic not starting) runs out of tries instead of starting
        // again every 10 minutes for ever.
        let attempt = status["attempt"].as_u64().unwrap_or(0) + 1;
        status["attempt"] = json!(attempt);
        if retry_wait(attempt as usize).is_none() {
            status["state"] = json!("failed");
            status["error_kind"] = json!("gave_up");
            status["next_retry_at"] = Value::Null;
            status["message"] = json!("The backup kept stopping before it could finish. The next scheduled backup tries again. Your earlier backups are not affected.");
            return status;
        }
        status["state"] = json!("waiting_retry");
        status["next_retry_at"] = json!(now);
        status["message"] = json!("The last backup stopped half way. It starts again now.");
    }
    status
}

/// The backup's status, with a backup cut off (see cut_off) written as such at once: one
/// that ran out of tries is due no more, so nothing else would write it, and the page
/// would show "Sending the backup" with nothing at work until the next scheduled one.
/// Called with the backup's lock held.
fn status_now(place: &Place, now: u64) -> Result<Value> {
    let file = place.client_file("status.json");
    let saved = read(&file);
    let status = cut_off(saved.clone(), now);
    if status != saved {
        write(&file, &status)?;
    }
    Ok(status)
}

/// The wait before try number `attempt` (counted from 1 after the first failure), or
/// None when there are no tries left.
pub fn retry_wait(attempt: usize) -> Option<Duration> {
    RETRY_MINUTES
        .get(attempt.checked_sub(1)?)
        .map(|m| Duration::from_secs(m * 60))
}

/// Every 10 minutes: a backup that is due runs now.
pub fn tick(place: &Place) -> Result<()> {
    let Some(invite) = paired_now(place) else {
        return Ok(());
    };
    let Ok(lock) = common::lock(&place.client_file("backup.lock")) else {
        return Ok(()); // a backup is at work
    };
    let mut status = status_now(place, super::now())?;
    // A nest not reached since this server was paired with it is asked now and then (once
    // an hour) whether its slot holds restore points from before, also with no backup due,
    // so the page and the alerts say it as soon as the nest answers.
    let record = pairing(place);
    if record["old_points"] == "unknown"
        && super::now().saturating_sub(record["asked_at"].as_u64().unwrap_or(0)) >= 3600
    {
        let mut asked = record;
        asked["asked_at"] = json!(super::now());
        write(&place.client_file("pairing.json"), &asked)?;
        let _ = refresh_snapshots(place, &invite);
    }
    // Said on the page and in the alerts, or the backups would stop with no word of why: a
    // restore at work ends by itself, so it is a wait; setup's restore left unfinished
    // waits for a person, so it is a failure. What the status said before the hold is kept
    // in before_hold and comes back once the hold ends.
    if let Some(hold) = backup_held(place) {
        if begin_hold(&mut status, hold) {
            write(&place.client_file("status.json"), &status)?;
        }
        return Ok(());
    }
    let settings = read(&place.client_file("settings.json"));
    let mut asked = place.client_file("run-now").exists();
    let waited_for_a_person = waits_for_a_person(&status);
    if end_hold(&mut status) {
        // Once setup's restore was answered No to (or the hold of older restore points
        // ended), a backup runs at once where the schedule runs them. Run to the end,
        // setup's restore asks for that backup itself (completed).
        if waited_for_a_person {
            asked |= on_schedule(place, &settings);
        }
        write(&place.client_file("status.json"), &status)?;
    }
    let always = !always_included(place).is_empty() || !chosen_folders(place, &settings).is_empty();
    match due(
        &settings,
        &status,
        &super::local_now(),
        super::now(),
        asked,
        always,
    ) {
        Some(why) => Backup::new(place, invite, settings, status, lock).run(why),
        None => Ok(()),
    }
}

/// `status` says `hold`, and keeps what it said before; false when it says so already.
fn begin_hold(status: &mut Value, hold: Hold) -> bool {
    let state = if hold.waits_for_a_person() {
        "failed"
    } else {
        "waiting_retry"
    };
    if status["hold"] == hold.id() && status["state"] == state {
        return false;
    }
    if status.get("before_hold").is_none() {
        status["before_hold"] = before_hold(status);
    }
    status["state"] = json!(state);
    held(status, hold);
    true
}

/// `status` says again what it said before its hold; false when it was not held.
fn end_hold(status: &mut Value) -> bool {
    let kept = status
        .as_object_mut()
        .and_then(|fields| fields.remove("before_hold"));
    let before = match kept {
        Some(before) => before,
        None if waits_for_a_person(status) => before_hold(status),
        None => return false,
    };
    if let Some(fields) = status.as_object_mut() {
        fields.remove("hold");
        for key in ["state", "message"] {
            match &before[key] {
                Value::Null => fields.remove(key),
                said => fields.insert(key.into(), said.clone()),
            };
        }
    }
    true
}

/// The status as the page shows it. status.json names a hold until the next tick, up to 10
/// minutes after it ended, so a hold is asked about again here: the page never says that a
/// restore is running beside that restore's result.
pub fn status_shown(place: &Place) -> Value {
    let mut status = read(&place.client_file("status.json"));
    if hold_of(&status).is_some() {
        match backup_held(place) {
            Some(hold) => begin_hold(&mut status, hold),
            None => end_hold(&mut status),
        };
    }
    status
}

/// What the card says again once a hold ends: what it said before. A status setup's
/// unfinished restore held already has no note of that (an earlier version kept none): it
/// said "Backup completed." if its last backup did not fail, and nothing otherwise.
fn before_hold(status: &Value) -> Value {
    if !waits_for_a_person(status) {
        json!({"state": status["state"], "message": status["message"]})
    } else if status["last_success"].is_object() && status["error_kind"].is_null() {
        json!({"state": "completed", "message": "Backup completed."})
    } else {
        json!({})
    }
}

/// Whether a backup to this nest is at work: its job holds the nest's backup.lock and is
/// not only waiting to try again. A nest asleep at night keeps a backup waiting for hours,
/// and a restart only cuts that wait off: the next tick tries again.
pub fn backup_running(place: &Place) -> bool {
    let lock = place.client_file("backup.lock");
    lock.exists()
        && common::lock(&lock).is_err()
        && read(&place.client_file("status.json"))["state"] != "waiting_retry"
}

/// Whether a backup to any nest is at work now (see backup_running).
pub fn backup_at_work(place: &Place) -> bool {
    place
        .nests()
        .iter()
        .any(|id| backup_running(&place.for_nest(id)))
}

/// What a job's "running" mark says once the job was cut off.
pub const CUT_OFF: &str =
    "This stopped half way, perhaps because your server restarted. Try again.";

/// What to do once setup's restore into the folders' own places has stopped: only setup
/// finishes it, never a restore from the page into a new folder.
pub const FINISH_IN_SETUP: &str = "Backups wait until setup's restore has put the folders back in their original places. Run setup again on your server to finish it, or choose Continue without restoring there: sudo bash install.sh";

/// What a restore from a restore point the nest no longer has says (its tidy-up removed it
/// after the page listed it).
pub const POINT_GONE: &str = "This backup is no longer at the nest, because the nest's clean-up deleted it. Press Refresh backup list and choose another backup";

/// restic's reason for a restore or its listing that failed, said as POINT_GONE when the
/// restore point is gone.
fn restore_reason(stderr: &str, invite: &Invite) -> String {
    match stderr.contains("no matching ID found") {
        true => POINT_GONE.to_string(),
        false => restic::reason(stderr, &secrets(invite)),
    }
}

/// Why "Back up now" is refused while a restore is at work (see backup_held).
pub const RESTORE_AT_WORK: &str = "A restore is running. You can back up when it has finished.";

/// Why the backups wait while setup's restore into the folders' own places is unfinished.
pub const SETUP_RESTORE_UNFINISHED: &str = "Backups wait, because setup's restore did not finish putting the folders back in their original places. A backup now would save half-restored folders as your newest backup. Run setup again on your server to finish that restore, or choose Continue without restoring there: sudo bash install.sh";

/// Why no backup may start now, if one may not. Not while a restore from any nest is at
/// work: setup's restore puts the snapshot's folders in the settings before it has
/// finished, and a backup of half-restored folders would be saved as the newest restore
/// point (and called "Backed up"). Nor while setup's restore into the folders' own places
/// is unfinished: setup stopped part-way keeps the timer on for the nest's side
/// (family_nest.py), and those folders may be half restored. Nor while this nest holds
/// restore points from before this server was paired with it (see pairing).
pub fn backup_held(place: &Place) -> Option<Hold> {
    if any_restore_at_work(place) {
        return Some(Hold::RestoreAtWork);
    }
    let unfinished = place.for_nest("").client_file("restore-original.json");
    if unfinished.exists() {
        return Some(Hold::SetupRestore);
    }
    (pairing(place)["old_points"] == "held").then_some(Hold::OldPoints)
}

/// Why the backups to a nest are held (`backup_held`). Saved in status.json as its id
/// ("hold") beside the words the page shows ("message"), so that any release knows the
/// hold whatever its words.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Hold {
    /// A restore is at work: it ends by itself.
    RestoreAtWork,
    /// Setup's restore into the folders' own places is unfinished.
    SetupRestore,
    /// The nest holds restore points from before this server was paired with it.
    OldPoints,
}

impl Hold {
    const ALL: [Hold; 3] = [Hold::RestoreAtWork, Hold::SetupRestore, Hold::OldPoints];

    /// The id saved in status.json "hold". A format, never reworded or translated.
    pub fn id(self) -> &'static str {
        match self {
            Hold::RestoreAtWork => "restore_at_work",
            Hold::SetupRestore => "setup_restore",
            Hold::OldPoints => "old_points",
        }
    }

    /// What the page and "Back up now" say of it.
    pub fn words(self) -> &'static str {
        match self {
            Hold::RestoreAtWork => RESTORE_AT_WORK,
            Hold::SetupRestore => SETUP_RESTORE_UNFINISHED,
            Hold::OldPoints => OLD_POINTS_HELD,
        }
    }

    /// A hold only a person ends (setup's restore, or a choice on the page), as opposed
    /// to a restore at work, which ends by itself.
    pub fn waits_for_a_person(self) -> bool {
        self != Hold::RestoreAtWork
    }
}

/// `status` says `hold`: its words, and its id beside them.
fn held(status: &mut Value, hold: Hold) {
    status["message"] = json!(hold.words());
    status["hold"] = json!(hold.id());
}

/// The hold a status names (status.json, or a nest's row on the dashboard): its "hold"
/// id; for one an earlier release wrote without an id, its words (OLD_HOLD_WORDS).
pub fn hold_of(status: &Value) -> Option<Hold> {
    match status["hold"].as_str() {
        Some(id) => Hold::ALL.into_iter().find(|hold| hold.id() == id),
        None => OLD_HOLD_WORDS
            .iter()
            .find(|(_, words)| status["message"] == *words)
            .map(|(hold, _)| *hold),
    }
}

/// Why the backups to a nest wait while its slot holds restore points from before this
/// server was paired with it (pairing.json "held").
pub const OLD_POINTS_HELD: &str = "Backups to this nest wait. It holds backups from before your server was paired with it, for example from the server this one replaces. New backups would make the nest's clean-up delete those older backups. Restore them first. Run setup again on your server (sudo bash install.sh). If it asks about a restore, choose Restore from Family Nest. If it doesn't ask, restore the folders on the Family Nest page. If you don't need these backups, press Start new backups on the Family Nest page.";

/// Whether `status` is held until a person ends the hold (`Hold::waits_for_a_person`).
fn waits_for_a_person(status: &Value) -> bool {
    hold_of(status).is_some_and(Hold::waits_for_a_person)
}

/// The words of the holds as releases up to 2.0.0-rc.13 wrote them into status.json,
/// with no "hold" id beside them: a status left in them by an earlier release is still
/// known as its hold. Never shown, never reworded.
const OLD_HOLD_WORDS: [(Hold, &str); 5] = [
    // 2.0.0-rc.13 and earlier.
    (
        Hold::RestoreAtWork,
        "A restore is running. Back up once it has finished.",
    ),
    // 2.0.0-rc.13.
    (
        Hold::SetupRestore,
        "Backups wait: setup's restore did not finish putting the folders back in their own places. A backup now would save half-restored folders as your newest backup. Run setup again on your server to finish that restore, or answer No to it there: sudo bash install.sh",
    ),
    (
        Hold::OldPoints,
        "Backups to this nest wait. It holds backups from before your server was paired with it, for example from the server this one replaces. New backups would make the nest's clean-up delete those older backups. Restore them first: run setup again and choose Restore from a Family Nest (sudo bash install.sh), or restore folders on the Family Nest page. If you do not need them, choose Start new backups on the Family Nest page.",
    ),
    // 2.0.0-rc.12 and earlier.
    (
        Hold::SetupRestore,
        "Backups wait: setup's restore into the folders' own places did not finish, and a backup now would save half-restored folders as the newest restore point. Run  sudo bash install.sh  on this server to finish that restore, or answer No to it there.",
    ),
    (
        Hold::OldPoints,
        "Backups to this nest wait: it holds backups from before this server was paired with it (from the server this one replaces, say), and new backups would push those older restore points out at the nest's tidy-up. Restore them first (run  sudo bash install.sh  and choose Restore from a Family Nest, or restore folders on the Family Nest page). If you do not need them, choose Start new backups on the Family Nest page.",
    ),
];

/// This pairing's record (pairing.json): when this server was paired with the nest's slot
/// ("at"), and whether that slot held restore points from before ("old_points"):
/// "unknown" until the nest has listed them once, then "none", or "held" until setup's
/// restore into the folders' own places has completed ("restored") or the owner chose to
/// start new backups ("new_chosen"). In a disaster whose restore waits (the nest asleep
/// while setup ran), new backups of the new, nearly empty folders would otherwise go to
/// the same slot, and the nest's tidy-up would count them as the newest and age out every
/// restore point from before. A pairing made before this record existed has none, and
/// holds nothing.
pub fn pairing(place: &Place) -> Value {
    read(&place.client_file("pairing.json"))
}

/// The record of a pairing with a new slot (page.rs paired_with).
pub fn new_pairing(place: &Place) -> Result<()> {
    write(
        &place.client_file("pairing.json"),
        &json!({"at": super::now(), "old_points": "unknown"}),
    )
}

fn old_points_unknown(place: &Place) -> bool {
    pairing(place)["old_points"] == "unknown"
}

/// Once the nest has listed this home's restore points (`points`, restore_points): a
/// pairing that does not know yet learns whether its slot held any from before it. One
/// dated in the future does not count: it is no backup from before.
fn note_old_points(place: &Place, points: &[Value]) -> Result<()> {
    let mut record = pairing(place);
    if record["old_points"] != "unknown" {
        return Ok(());
    }
    let old: Vec<&Value> = points
        .iter()
        .filter(|p| p["since_pairing"] == false && p["future"] != true)
        .collect();
    record["old_points"] = json!(if old.is_empty() { "none" } else { "held" });
    if let Some(newest) = old.first() {
        record["found"] = json!({"count": old.len(), "newest": newest["time"], "id": newest["id"]});
    }
    record["decided_at"] = json!(super::now());
    write(&place.client_file("pairing.json"), &record)
}

/// The hold of older restore points ended (`how`: "restored" or "new_chosen"); false when
/// there was none.
fn end_old_points_hold(place: &Place, how: &str) -> Result<bool> {
    let mut record = pairing(place);
    if record["old_points"] != "held" {
        return Ok(false);
    }
    record["old_points"] = json!(how);
    record["ended_at"] = json!(super::now());
    write(&place.client_file("pairing.json"), &record)?;
    Ok(true)
}

/// "Start new backups" on the page: the owner does not need the restore points from before
/// (or has restored what they need into folders of their own). A backup runs at once
/// where the schedule runs them.
pub fn start_new_backups(place: &Place) -> Result<()> {
    if !end_old_points_hold(place, "new_chosen")? {
        return Err(Error::new(
            "Backups to this nest are not waiting because of older backups",
        ));
    }
    if on_schedule(place, &read(&place.client_file("settings.json"))) {
        common::atomic(&place.client_file("run-now"), b"", 0o600)?;
    }
    Ok(())
}

/// Whether a restore is at work: its mark says "running" and its job holds the restore's
/// lock, or the mark is younger than a minute (its job may be starting). A mark left by
/// a restore cut off (a power cut, a restart, the job killed) is written "failed", so the
/// scheduled backups go on.
pub fn restore_at_work(place: &Place) -> bool {
    let file = place.client_file("restore.json");
    let mut mark = read(&file);
    if mark["state"] != "running" {
        return false;
    }
    let since = mark["at"]
        .as_u64()
        .or(mark["started_at"].as_u64())
        .unwrap_or(0);
    if super::now().saturating_sub(since) < 60 {
        return true;
    }
    // Held while the mark is rewritten, so a restore cannot start meanwhile.
    let Ok(_free) = common::lock(&place.client_file("restore.lock")) else {
        return true;
    };
    mark["state"] = json!("failed");
    mark["message"] = json!(match mark["original"] == true {
        true => filled(
            "This stopped half way, perhaps because your server restarted. {next}",
            &[("next", &FINISH_IN_SETUP)]
        ),
        false => CUT_OFF.to_string(),
    });
    let _ = write(&file, &mark);
    false
}

/// Whether a restore from any of this home's nests is at work: each writes into the
/// folders that every nest backs up.
pub fn any_restore_at_work(place: &Place) -> bool {
    place
        .nests()
        .iter()
        .any(|id| restore_at_work(&place.for_nest(id)))
}

/// "Back up now" (nekoserver-nest@backup.service, which the page starts).
pub fn backup_now(place: &Place) -> Result<()> {
    let invite = paired_now(place)
        .ok_or_else(|| Error::new("Your server is not connected to a Family Nest yet"))?;
    let lock = common::lock(&place.client_file("backup.lock"))
        .map_err(|_| Error::new("A backup is already running"))?;
    if let Some(hold) = backup_held(place) {
        return Err(Error::new(hold.words()));
    }
    let status = status_now(place, super::now())?;
    let settings = read(&place.client_file("settings.json"));
    Backup::new(place, invite, settings, status, lock).run(Why::Asked)
}

/// One backup, with its tries.
struct Backup<'a> {
    place: &'a Place,
    invite: Invite,
    settings: Value,
    status: Value,
    lock: File,
    /// What the apps need was saved on its own during this run (always_alone).
    always_saved: bool,
}

/// What one restic run ended with.
struct Ended {
    kind: Kind,
    snapshot: String,
    reason: String,
    unreadable: Vec<String>,
    unreadable_count: u64,
    /// What was sent to the nest, when restic says it.
    data_sent: Option<u64>,
    files_new: u64,
    /// The files restic read and saved.
    total_files: u64,
}

impl Ended {
    /// A run that saved nothing, with its kind and reason.
    fn stopped(kind: Kind, reason: String) -> Ended {
        Ended {
            kind,
            snapshot: String::new(),
            reason,
            unreadable: vec![],
            unreadable_count: 0,
            data_sent: None,
            files_new: 0,
            total_files: 0,
        }
    }
}

/// What the end of a try leads to: another try, the end (given up, said already), or the
/// backup saved or failed.
enum Then {
    TryAgain,
    Stop,
    Saved(Ended),
    Failed(Ended),
}

impl<'a> Backup<'a> {
    fn new(
        place: &'a Place,
        invite: Invite,
        settings: Value,
        mut status: Value,
        lock: File,
    ) -> Self {
        // What the card said before a restore's hold is never put back over this backup's
        // own words, whether it starts at the next tick or at "Back up now".
        if let Some(fields) = status.as_object_mut() {
            fields.remove("before_hold");
            fields.remove("hold");
        }
        Backup {
            place,
            invite,
            settings,
            status,
            lock,
            always_saved: false,
        }
    }

    /// The chosen folders that are there (and those that are not), with what the apps need
    /// to come back (ALWAYS) after them, but for what a chosen folder holds already. Each
    /// of ALWAYS is noted with its size for the page (always_included).
    fn what_to_back_up(&mut self) -> (Vec<PathBuf>, Vec<PathBuf>) {
        let (mut present, missing) = split_present(&chosen_folders(self.place, &self.settings));
        let mut noted = vec![];
        for (path, what) in always_included(self.place) {
            noted.push(json!({"path": path, "what": what, "bytes": bytes_here(&path)}));
            if !present.iter().any(|chosen| path.starts_with(chosen)) {
                present.push(path);
            }
        }
        self.status["always_included"] = json!(noted);
        (present, missing)
    }

    /// Whether each app's files (Immich's photos, Nextcloud's files) were part of this backup.
    fn app_files_sent(&self) -> (bool, bool) {
        let apps = app_folders(self.place, &self.settings);
        let sent = |id: &str| {
            apps.iter()
                .any(|app| app.id == id && app.chosen && holds_something(&app.path))
        };
        (sent(PHOTOS_ID), sent(CLOUD_ID))
    }

    /// One try of the whole backup. After one that did not fit, what the apps need goes
    /// first: the whole one would again fill the room those files need, and what it leaves
    /// behind stays until the nest's clean-up. When not even they fit, the rest is not tried.
    fn try_whole(&mut self, present: &[PathBuf]) -> Result<Then> {
        let was_full = self.status["usage"]["full"] == true;
        if was_full && !self.always_saved {
            let ended = self.always_alone(present)?;
            if let Some(ended) = ended.filter(|ended| ended.kind == Kind::StorageFull) {
                return Ok(Then::Failed(ended));
            }
        }
        let ended = self.attempt(present)?;
        self.after_attempt(ended, present)
    }

    /// When the slot is too small for everything, ALWAYS is backed up on its own (noted in
    /// `always_saved`), so the nest holds a restore point a new server can bring the apps
    /// back from. None when there is nothing to send apart from what was `tried`.
    fn always_alone(&mut self, tried: &[PathBuf]) -> Result<Option<Ended>> {
        let always: Vec<PathBuf> = always_included(self.place)
            .into_iter()
            .map(|(path, _)| path)
            .filter(|path| tried.contains(path))
            .collect();
        if always.is_empty() || always.len() == tried.len() {
            return Ok(None);
        }
        let ended = self.attempt(&always)?;
        self.always_saved = matches!(ended.kind, Kind::Done | Kind::DoneWithUnreadable)
            && self.confirmed(&ended.snapshot).unwrap_or(false);
        if self.always_saved {
            self.status["always_saved"] = json!({"at": super::now(), "snapshot": ended.snapshot});
        }
        Ok(Some(ended))
    }

    fn save(&self) -> Result<()> {
        write(&self.place.client_file("status.json"), &self.status)
    }

    fn say(&mut self, state: &str, message: &str) -> Result<()> {
        if let Some(fields) = self.status.as_object_mut() {
            fields.remove("hold");
        }
        self.status["state"] = json!(state);
        self.status["message"] = json!(message);
        self.status["at"] = json!(super::now());
        self.save()
    }

    /// `say` a hold: its words, and its id beside them (`held`).
    fn say_held(&mut self, state: &str, hold: Hold) -> Result<()> {
        self.status["state"] = json!(state);
        held(&mut self.status, hold);
        self.status["at"] = json!(super::now());
        self.save()
    }

    fn run(mut self, why: Why) -> Result<()> {
        let _ = std::fs::remove_file(self.place.client_file("run-now"));
        if why != Why::Retry {
            self.status["attempt"] = json!(0);
        }
        if why == Why::Scheduled {
            self.status["last_scheduled_day"] = json!(super::local_now().0);
        }
        let Some(mut present) = self.ready_to_back_up()? else {
            return Ok(());
        };
        loop {
            self.read_settings_again(&mut present);
            self.status["started_at"] = json!(super::now());
            self.status["progress"] = Value::Null;
            // restic first waits for the nest (up to 15 minutes when it does not answer);
            // its first progress line says it is looking at the files.
            self.say("scanning", "Connecting to the nest.")?;
            let then = match self.old_points_listed()? {
                Some(then) => then,
                None => {
                    if pairing(self.place)["old_points"] == "held" {
                        return self.say_held("failed", Hold::OldPoints);
                    }
                    self.try_whole(&present)?
                }
            };
            match then {
                Then::TryAgain => {}
                Then::Stop => return Ok(()),
                Then::Saved(ended) => return self.saved(&ended),
                Then::Failed(ended) => return self.failed_with(&ended),
            }
        }
    }

    /// The folders to back up, or None when the backup can not begin (said on the page).
    fn ready_to_back_up(&mut self) -> Result<Option<Vec<PathBuf>>> {
        // A missing or too old restic is said on the page, not only in the journal, so the
        // page never keeps saying "Backed up" while every backup fails.
        if let Err(e) = restic::new_enough(&self.place.restic) {
            self.status["error_kind"] = json!("restic");
            self.say("failed", &filled(
                "{error}. Run setup again on your server to install a version of restic that Family Nest can use: sudo bash install.sh",
                &[("error", &e)],
            ))?;
            return Ok(None);
        }
        let (present, missing) = self.what_to_back_up();
        if present.is_empty() {
            self.status["error_kind"] = json!("folders");
            let words = if missing.is_empty() {
                "No folders are chosen to back up. Choose them on the Family Nest page.".to_string()
            } else {
                filled(
                    "None of the folders to back up can be found, or they are empty: {folders}. If they are on a drive, check that it is connected. Your earlier backups at the nest are not affected. You can change what is backed up on the Family Nest page.",
                    &[("folders", &Technical(list_words(&missing)))],
                )
            };
            self.say("failed", &words)?;
            return Ok(None);
        }
        self.status["missing_folders"] = json!(missing
            .iter()
            .map(|p| p.display().to_string())
            .collect::<Vec<_>>());
        if super::own_address(self.place).as_deref() == Some(self.invite.address.as_str()) {
            self.status["error_kind"] = json!("this_server");
            self.say("failed", AT_THIS_SERVER)?;
            return Ok(None);
        }
        Ok(Some(present))
    }

    /// Read again before each try, so a speed limit, or a folder added, removed or unticked
    /// during the wait, counts for this try. Settings that can not be read change nothing.
    fn read_settings_again(&mut self, present: &mut Vec<PathBuf>) {
        let fresh = read(&self.place.client_file("settings.json"));
        if fresh["folders"].is_array() {
            self.settings = fresh;
            let (now_present, _) = self.what_to_back_up();
            if !now_present.is_empty() {
                *present = now_present;
            }
        }
    }

    /// Never a first backup to a slot before it is known whether it holds restore points
    /// from before this pairing (see pairing): the nest lists them first. None when they
    /// are known.
    fn old_points_listed(&mut self) -> Result<Option<Then>> {
        if !old_points_unknown(self.place) {
            return Ok(None);
        }
        let kind = refresh_snapshots(self.place, &self.invite)?;
        if kind == Kind::Done {
            return Ok(None);
        }
        let reason = read(&self.place.client_file("snapshots.json"))["error"]
            .as_str()
            .unwrap_or("")
            .to_string();
        let lost = Ended::stopped(kind, reason);
        if !kind.transient() {
            return Ok(Some(Then::Failed(lost)));
        }
        self.try_again_or_stop(&lost).map(Some)
    }

    /// What one try's end leads to.
    fn after_attempt(&mut self, ended: Ended, present: &[PathBuf]) -> Result<Then> {
        match ended.kind {
            Kind::Done | Kind::DoneWithUnreadable => match self.confirmed(&ended.snapshot) {
                Ok(true) => Ok(Then::Saved(ended)),
                Ok(false) => {
                    let lost = Ended {
                        kind: Kind::Other,
                        reason: "The nest doesn't list the backup that was just sent".into(),
                        ..ended
                    };
                    self.try_again_or_stop(&lost)
                }
                Err(e) => {
                    let lost = Ended {
                        kind: Kind::Network,
                        reason: e.to_string(),
                        ..ended
                    };
                    self.try_again_or_stop(&lost)
                }
            },
            kind if kind.transient() => self.try_again_or_stop(&ended),
            _ => {
                if ended.kind == Kind::StorageFull && !self.always_saved {
                    self.always_alone(present)?;
                }
                Ok(Then::Failed(ended))
            }
        }
    }

    fn try_again_or_stop(&mut self, ended: &Ended) -> Result<Then> {
        Ok(match self.try_again(ended)? {
            true => Then::TryAgain,
            false => Then::Stop,
        })
    }

    /// One restic backup, its progress written for the page as it goes.
    fn attempt(&mut self, present: &[PathBuf]) -> Result<Ended> {
        let restic = restic_for(self.place, &self.invite);
        let mut args = restic::args(&[
            "backup",
            "--json",
            "--host",
            &self.invite.user,
            "--tag",
            TAG,
        ]);
        if let Some(kib) =
            restic::upload_limit_kib(self.settings["limit_mbps"].as_f64().unwrap_or(0.0))
        {
            args.extend(["--limit-upload".to_string(), kib.to_string()]);
        }
        for exclude in ["*.tmp", ".Trash-*", "$RECYCLE.BIN"] {
            args.extend(["--exclude".to_string(), exclude.to_string()]);
        }
        args.extend(present.iter().map(|p| p.display().to_string()));
        let mut ended = Ended {
            kind: Kind::Other,
            snapshot: String::new(),
            reason: String::new(),
            unreadable: vec![],
            unreadable_count: 0,
            data_sent: None,
            files_new: 0,
            total_files: 0,
        };
        let mut written = Instant::now();
        let mut failure = String::new();
        let status_path = self.place.client_file("status.json");
        let status = &mut self.status;
        let finished = restic.stream(&args, BACKUP_LIMIT, &mut |line| match restic::event(line) {
            Event::Progress { percent, bytes_done, total_bytes, files_done, total_files, seconds_remaining } => {
                let state = if bytes_done == 0 { "scanning" } else { "uploading" };
                status["state"] = json!(state);
                status["message"] = json!(if state == "scanning" { "Reading the files to back up." } else { "Sending the backup to the nest." });
                status["progress"] = json!({"percent": percent, "bytes_done": bytes_done, "total_bytes": total_bytes,
                    "files_done": files_done, "total_files": total_files, "seconds_remaining": seconds_remaining});
                if written.elapsed() >= PROGRESS_EVERY {
                    status["at"] = json!(super::now());
                    let _ = write(&status_path, status);
                    written = Instant::now();
                }
            }
            Event::Unreadable { item, .. } => {
                ended.unreadable_count += 1;
                if ended.unreadable.len() < 20 && !item.is_empty() {
                    ended.unreadable.push(item);
                }
            }
            Event::Summary { snapshot_id, data_sent, files_new, total_files, .. } => {
                ended.snapshot = snapshot_id;
                ended.data_sent = data_sent;
                ended.files_new = files_new;
                ended.total_files = total_files;
            }
            Event::Failed { message } => failure = message,
            Event::Other => {}
        })?;
        let said = format!("{}\n{failure}", finished.stderr);
        ended.kind = restic::kind(finished.code, &said);
        if matches!(ended.kind, Kind::Done | Kind::DoneWithUnreadable) && ended.snapshot.is_empty()
        {
            ended.kind = Kind::Other; // restic said done, but named no snapshot: not a backup
        }
        ended.reason = restic::reason(&said, &secrets(&self.invite));
        Ok(ended)
    }

    /// The nest lists the snapshot restic just saved.
    fn confirmed(&self, snapshot: &str) -> Result<bool> {
        let restic = restic_for(self.place, &self.invite);
        let done = restic.run(
            &restic::args(&["snapshots", "--json", "--no-lock", snapshot]),
            Duration::from_secs(300),
        )?;
        if done.code != 0 {
            return Err(Error::new(&restic::reason(
                &done.stderr,
                &secrets(&self.invite),
            )));
        }
        let listed: Value = serde_json::from_str(done.stdout.trim()).unwrap_or(Value::Null);
        Ok(listed.as_array().is_some_and(|list| {
            list.iter()
                .any(|s| s["id"] == snapshot || s["short_id"] == snapshot)
        }))
    }

    fn saved(mut self, ended: &Ended) -> Result<()> {
        // A backup with a few files skipped is still a restore point, so it counts as a
        // backup: a folder in use skips a file most nights, and the page and the phone
        // would otherwise say "No backup for N days" while one arrives every night. One
        // that could not read many of its files (a drive gone half-way, permissions
        // changed) is no backup to count on, though the nest keeps it: said as a failure,
        // with "Last successful backup" left as it was, so the alerts say it at once.
        if mostly_unreadable(ended) {
            self.status["error_kind"] = json!("unreadable");
            self.status["unreadable"] =
                json!({"count": ended.unreadable_count, "items": ended.unreadable});
            self.status["progress"] = Value::Null;
            let words = filled(
                "The backup reached the nest, but {count} of {all} files and folders couldn't be read, so NekoServer doesn't count it as a completed backup. Check the files listed below: their drive may not be connected, or your server may not be allowed to read them. Then press Back up now. Your earlier backups at the nest are kept, but the nest's clean-up counts this one as the newest.",
                &[
                    ("count", &ended.unreadable_count),
                    ("all", &(ended.unreadable_count + ended.total_files)),
                ],
            );
            self.say("failed", &words)?;
            let _ = refresh_snapshots(self.place, &self.invite);
            return Ok(());
        }
        self.status["last_success"] = json!({"at": super::now(), "snapshot": ended.snapshot, "files_new": ended.files_new, "data_sent": ended.data_sent});
        self.status["attempt"] = json!(0);
        self.status["next_retry_at"] = Value::Null;
        self.status["error_kind"] = Value::Null;
        self.status["last_error"] = Value::Null;
        self.status["progress"] = Value::Null;
        // A size that could not be read keeps the last one known.
        let usage = self.usage();
        if !usage.is_null() {
            self.status["usage"] = usage;
        }
        if ended.kind == Kind::Done {
            self.status["unreadable"] = Value::Null;
            self.say("completed", &completed_words(ended.data_sent))?;
        } else {
            self.status["unreadable"] =
                json!({"count": ended.unreadable_count, "items": ended.unreadable});
            let words = counted(
                ended.unreadable_count,
                &Forms::new(
                    "Backup completed, but {count} file or folder couldn't be read and was left out. Files that are open in another program, or that your server isn't allowed to read, are skipped.",
                    "Backup completed, but {count} files or folders couldn't be read and were left out. Files that are open in another program, or that your server isn't allowed to read, are skipped.",
                ),
                &[],
            );
            self.say("completed_unreadable", &words)?;
        }
        let _ = refresh_snapshots(self.place, &self.invite);
        Ok(())
    }

    /// Wait and try again, or give up when there are no tries left. False: given up.
    fn try_again(&mut self, ended: &Ended) -> Result<bool> {
        // Stopped by the 20-hour limit of one run: not a failure. A big first backup (1 TB
        // at a 10 Mbps limit takes days) would otherwise use up every try and give up; it
        // goes on instead, each run sending what the nest does not have yet.
        let ran = super::now().saturating_sub(self.status["started_at"].as_u64().unwrap_or(0));
        if ended.kind == Kind::Interrupted && ran + 60 >= BACKUP_LIMIT.as_secs() {
            self.status["attempt"] = json!(0);
        }
        let attempt = self.status["attempt"].as_u64().unwrap_or(0) as usize + 1;
        self.status["attempt"] = json!(attempt);
        self.status["last_error"] = json!(ended.reason);
        let Some(wait) = retry_wait(attempt) else {
            if ended.kind == Kind::NoRepository {
                // Still no repository after about four hours: the slot is gone.
                self.status["error_kind"] = json!("no_repository");
                self.status["next_retry_at"] = Value::Null;
                let words = super::connect::not_found(&self.invite.from);
                self.say("failed", &words)?;
                return Ok(false);
            }
            self.status["error_kind"] = json!("gave_up");
            self.status["next_retry_at"] = Value::Null;
            self.say("failed", &filled(
                "The nest couldn't be reached for several hours, so this backup stopped trying. The next scheduled backup tries again. Your earlier backups at the nest are not affected. The last reason: {reason}",
                &[("reason", &ended.reason)],
            ))?;
            return Ok(false);
        };
        let at = super::now() + wait.as_secs();
        self.status["next_retry_at"] = json!(at);
        // error_kind says why a backup *failed*; a wait to try again is not a failure, so
        // an earlier failure's kind must not stay beside "Trying again".
        self.status["error_kind"] = Value::Null;
        let named: &crate::words::Named = &[
            ("wait", &counted(wait.as_secs() / 60, &common::MINUTES, &[])),
            ("reason", &ended.reason),
        ];
        let words = filled(
            match ended.kind {
                Kind::Locked => "The nest is busy deleting old backups or checking the ones it keeps. This backup tries again automatically.",
                Kind::Interrupted => "The backup stopped half way. It tries again automatically, and doesn't send again what the nest already has.",
                Kind::NoRepository => "The nest can't find your backups right now. Your space there may not be connected yet. Trying again automatically in {wait}.",
                Kind::Network => "The connection to the nest was lost. Trying again automatically in {wait}. What the nest already has is not sent again.",
                // Not every failure is the connection: said with restic's own reason.
                _ => "The backup stopped. Trying again automatically in {wait}. What the nest already has is not sent again. Reason: {reason}",
            },
            named,
        );
        self.say("waiting_retry", &words)?;
        // Waits in steps, so "Back up now" during the wait starts it at once.
        let until = Instant::now() + wait;
        while Instant::now() < until {
            if self.place.client_file("run-now").exists() {
                let _ = std::fs::remove_file(self.place.client_file("run-now"));
                break;
            }
            std::thread::sleep(Duration::from_secs(5).min(until - Instant::now()));
        }
        // The nest forgotten during the wait ("Stop backing up") ends this backup: its
        // folder went with the lock this job holds, and a nest paired in its place since is
        // another one, with its own folders. A new slot's invite pasted during the wait is
        // the nest the next try goes to, with its own tries and none of the old slot's
        // results; the same slot at a new address, or with a bigger size, keeps them.
        use std::os::unix::fs::MetadataExt;
        let held = self.lock.metadata()?;
        let kept = std::fs::metadata(self.place.client_file("backup.lock"))
            .is_ok_and(|now| (now.dev(), now.ino()) == (held.dev(), held.ino()));
        let Some(invite) = paired_now(self.place).filter(|_| kept) else {
            return Ok(false);
        };
        // A restore started during the wait holds this try too, or it would save
        // half-restored folders as the newest restore point: the next tick tries again
        // once the hold ends.
        if let Some(hold) = backup_held(self.place) {
            self.say_held("waiting_retry", hold)?;
            return Ok(false);
        }
        if !invite.same_slot(&self.invite) {
            self.status = json!({"attempt": 0, "missing_folders": self.status["missing_folders"]});
            self.always_saved = false;
        }
        self.invite = invite;
        Ok(true)
    }

    fn failed_with(mut self, ended: &Ended) -> Result<()> {
        let who = if self.invite.from.is_empty() {
            "the nest's owner".to_string()
        } else {
            self.invite.from.clone()
        };
        let words = match ended.kind {
            Kind::StorageFull => {
                let full = "Your space at the nest is full. This backup didn't fit in the {size} GB that {who} gives you. Your earlier backups are not affected.";
                let apps = if self.always_saved {
                    "The app settings and databases that a new server needs were saved separately, so they can still be restored."
                } else {
                    "The app settings and databases that a new server needs could not be saved this time either."
                };
                let has_apps = !always_included(self.place).is_empty();
                let advice = full_advice(self.app_files_sent());
                let named: &crate::words::Named =
                    &[("size", &self.invite.quota_gb), ("who", &Given(&who))];
                sentences(
                    [
                        Some(filled(full, named)),
                        has_apps.then(|| apps.to_string()),
                        Some(filled(advice, named)),
                    ]
                    .into_iter()
                    .flatten(),
                )
            }
            Kind::Credentials => filled(
                "The nest refused your server's login or key. Press Test the connection, or ask {who} for a new invite.",
                &[("who", &Given(&who))],
            ),
            Kind::NoRepository => super::connect::not_found(&who),
            _ => filled("The backup failed: {reason}", &[("reason", &ended.reason)]),
        };
        // The slot full: its use is asked again, so the meter beside "Your space is full" is
        // never the last success's figure. When restic cannot say, the meter says only
        // that it is full.
        if ended.kind == Kind::StorageFull {
            let mut usage = self.usage();
            if usage.is_null() {
                usage = json!({"quota_gb": self.invite.quota_gb});
            }
            usage["full"] = json!(true);
            self.status["usage"] = usage;
        }
        self.status["error_kind"] = json!(ended.kind.name());
        self.status["last_error"] = json!(ended.reason);
        self.status["next_retry_at"] = Value::Null;
        self.status["progress"] = Value::Null;
        self.say("failed", &words)
    }

    /// How full the slot is, as far as this home can tell: what its repository holds
    /// (restic's index, no files read) against the slot's size.
    fn usage(&self) -> Value {
        let restic = restic_for(self.place, &self.invite);
        let Ok(done) = restic.run(
            &restic::args(&["stats", "--json", "--no-lock", "--mode", "raw-data"]),
            Duration::from_secs(600),
        ) else {
            return Value::Null;
        };
        usage_from_stats(done.code, &done.stdout, self.invite.quota_gb)
    }
}

/// What a backup that did not fit says last: whose files it left unsaved, by whether
/// Immich's photos and Nextcloud's files were part of it, and what to do. Backing up less is
/// no advice: the earlier backups at the nest still hold those files and keep their space.
fn full_advice(app_files: (bool, bool)) -> &'static str {
    match app_files {
        (true, true) => "Your photos and Nextcloud files were not saved this time. Ask {who} for a bigger space. Then press Back up now on the Family Nest page.",
        (true, false) => "Your photos were not saved this time. Ask {who} for a bigger space. Then press Back up now on the Family Nest page.",
        (false, true) => "Your Nextcloud files were not saved this time. Ask {who} for a bigger space. Then press Back up now on the Family Nest page.",
        (false, false) => "Ask {who} for a bigger space. Then press Back up now on the Family Nest page.",
    }
}

/// What a completed backup says, with how much was sent when restic says it.
fn completed_words(sent: Option<u64>) -> String {
    match sent {
        Some(sent) => filled(
            "Backup completed. New data sent: {size}.",
            &[("size", &super::size_words(sent))],
        ),
        None => "Backup completed.".to_string(),
    }
}

/// Whether a backup skipped so many files that it is no backup to count on: a thousand or
/// more, or a tenth or more of them (when at least ten were skipped, so one file open in
/// another program in a small folder never counts).
fn mostly_unreadable(ended: &Ended) -> bool {
    let skipped = ended.unreadable_count;
    skipped >= 1000 || (skipped >= 10 && skipped * 10 >= skipped + ended.total_files)
}

/// The slot's use from `restic stats --json`, or Null when restic could not say (it
/// failed, or said no size): never 0 % used, which would look like an empty slot.
fn usage_from_stats(code: i32, stdout: &str, quota_gb: u64) -> Value {
    let stats: Value = serde_json::from_str(stdout.trim()).unwrap_or(Value::Null);
    match stats["total_size"].as_u64() {
        Some(used) if code == 0 => usage_value(used, quota_gb),
        _ => Value::Null,
    }
}

/// The slot's use in the page's words: at least this much (`at_least`; see NEARLY_FULL_HERE).
pub fn usage_value(used: u64, quota_gb: u64) -> Value {
    let quota = quota_gb.saturating_mul(1_000_000_000);
    let share = if quota == 0 {
        0.0
    } else {
        used as f64 / quota as f64
    };
    json!({"bytes": used, "quota_gb": quota_gb, "percent": (share * 1000.0).round() / 10.0,
        "nearly_full": share >= NEARLY_FULL_HERE, "at_least": true})
}

/// The chosen folders that are there, and those that are not. An empty folder counts as
/// not there: on a drive that is not connected only its empty mount point is left, and
/// backing that up as "Backed up" would, after a week, let the nest's tidy-up drop the
/// good daily restore points.
fn split_present(wanted: &[PathBuf]) -> (Vec<PathBuf>, Vec<PathBuf>) {
    wanted
        .iter()
        .cloned()
        .partition(|p| p.is_absolute() && holds_something(p))
}

/// Whether `folder` is there and is not empty.
fn holds_something(folder: &Path) -> bool {
    std::fs::read_dir(folder).is_ok_and(|mut entries| entries.next().is_some())
}

fn list_words(paths: &[PathBuf]) -> String {
    listed(paths.iter().map(|p| p.display()), How::And)
}

/// The restore points, newest first, written for the page (snapshots.json); how restic's
/// listing ended. A pairing that does not know yet learns from them whether its slot held
/// restore points from before it (note_old_points).
pub fn refresh_snapshots(place: &Place, invite: &Invite) -> Result<Kind> {
    let restic = restic_for(place, invite);
    let done = restic.run(
        &restic::args(&["snapshots", "--json", "--no-lock"]),
        Duration::from_secs(600),
    )?;
    let kind = restic::kind(done.code, &done.stderr);
    let found = if done.code == 0 {
        let listed: Value = serde_json::from_str(done.stdout.trim()).unwrap_or(json!([]));
        let points = restore_points(&listed, pairing(place)["at"].as_i64());
        note_old_points(place, &points)?;
        json!({"at": super::now(), "snapshots": points})
    } else {
        let mut old = read(&place.client_file("snapshots.json"));
        if let Some(map) = old.as_object_mut() {
            map.remove("asking_at");
        }
        old["error"] = json!(restic::reason(&done.stderr, &secrets(invite)));
        old["error_kind"] = json!(kind.name());
        old["error_at"] = json!(super::now());
        old
    };
    write(&place.client_file("snapshots.json"), &found)?;
    Ok(kind)
}

/// restic's snapshot list as the page shows it: newest first, with what each holds (its
/// folders, and the files and bytes restic looked at, which restic 0.17 and later note in
/// each snapshot, so a nearly empty restore point is told from a full one). A restore
/// point dated more than a day ahead of this server's clock (`future`) comes last: added
/// with this home's key by someone else, or by a server whose clock was wrong, it is never
/// offered as the newest (the nest's tidy-up stops for it too). `paired_at`: when this
/// server was paired with the nest (pairing), so each point says whether it was made
/// since then (`since_pairing`), or null when that is not known.
pub fn restore_points(listed: &Value, paired_at: Option<i64>) -> Vec<Value> {
    let at = |s: &Value| {
        chrono::DateTime::parse_from_rfc3339(s["time"].as_str().unwrap_or(""))
            .ok()
            .map(|t| t.timestamp())
    };
    let future_from = common::now() as i64 + super::host::FUTURE_SLACK;
    let mut points: Vec<Value> = listed
        .as_array()
        .map(|list| {
            list.iter()
                .map(|s| json!({"id": s["id"], "short_id": s["short_id"], "time": s["time"], "paths": s["paths"], "host": s["hostname"],
                    "files": s["summary"]["total_files_processed"], "bytes": s["summary"]["total_bytes_processed"],
                    "future": at(s).is_some_and(|t| t > future_from),
                    "since_pairing": paired_at.map(|p| at(s).is_some_and(|t| t >= p))}))
                .collect()
        })
        .unwrap_or_default();
    points.sort_by_key(|p| (p["future"] == true, std::cmp::Reverse(at(p))));
    points
}

/// nekoserver-nest@snapshots.service
pub fn snapshots(place: &Place) -> Result<()> {
    let invite = paired_now(place)
        .ok_or_else(|| Error::new("Your server is not connected to a Family Nest"))?;
    refresh_snapshots(place, &invite).map(drop)
}

/// The most entries one folder's listing keeps for the page.
pub const BROWSE_LIMIT: usize = 2000;

/// A restore point's folder as the page may ask for it: absolute, with no "..", no NUL
/// and no trailing "/" (but "/" itself).
pub fn browse_path(path: &str) -> Option<String> {
    let trimmed = if path.len() > 1 {
        path.trim_end_matches('/')
    } else {
        path
    };
    let plain = trimmed.starts_with('/')
        && !trimmed.contains('\0')
        && trimmed.len() <= 4096
        && !trimmed.split('/').any(|part| part == ".." || part == ".");
    plain.then(|| trimmed.to_string())
}

/// The entries of `folder` in what `restic ls --json <snapshot> <folder>` printed (one
/// JSON object a line: the snapshot first, then the folder itself and what is directly in
/// it): folders first, then files, by name; at most `BROWSE_LIMIT` (and whether some were
/// left out).
pub fn folder_entries(printed: &str, folder: &str) -> (Vec<Value>, bool) {
    let mut entries: Vec<Value> = printed
        .lines()
        .filter_map(|line| serde_json::from_str::<Value>(line).ok())
        .filter(|node| node["struct_type"] == "node")
        .filter(|node| {
            let path = node["path"].as_str().unwrap_or("");
            Path::new(path).parent() == Some(Path::new(folder)) && path != folder
        })
        .map(|node| {
            json!({"name": node["name"], "path": node["path"], "type": node["type"],
                "size": node["size"], "mtime": node["mtime"]})
        })
        .collect();
    entries.sort_by(|a, b| {
        (a["type"] != "dir", a["name"].as_str()).cmp(&(b["type"] != "dir", b["name"].as_str()))
    });
    let cut = entries.len() > BROWSE_LIMIT;
    entries.truncate(BROWSE_LIMIT);
    (entries, cut)
}

/// nekoserver-nest@browse.service: one folder of a restore point, for "Bring back one
/// file".
/// restic lists only what is directly in a folder it is given, so a big backup is looked
/// through folder by folder, never all at once.
pub fn browse(place: &Place) -> Result<()> {
    let invite = paired_now(place)
        .ok_or_else(|| Error::new("Your server is not connected to a Family Nest"))?;
    let request = read(&place.client_file("browse-request.json"));
    let snapshot = request["snapshot"].as_str().unwrap_or("").to_string();
    let folder = browse_path(request["path"].as_str().unwrap_or(""));
    let result = place.client_file("browse.json");
    let (Some(folder), true) = (
        folder,
        !snapshot.is_empty() && snapshot.bytes().all(|c| c.is_ascii_hexdigit()),
    ) else {
        return write(
            &result,
            &json!({"at": super::now(), "error": "Choose a backup and a folder"}),
        );
    };
    let restic = restic_for(place, &invite);
    let done = restic.run(
        &restic::args(&["ls", "--json", "--no-lock", &snapshot, &folder]),
        Duration::from_secs(600),
    )?;
    let found = if done.code == 0 {
        let (entries, cut) = folder_entries(&done.stdout, &folder);
        json!({"at": super::now(), "snapshot": snapshot, "path": folder, "entries": entries, "cut": cut})
    } else {
        json!({"at": super::now(), "snapshot": snapshot, "path": folder,
            "error": restic::reason(&done.stderr, &secrets(&invite))})
    };
    write(&result, &found)
}

/// nekoserver-nest@check.service: the connection test (connect.rs).
pub fn check(place: &Place) -> Result<()> {
    let invite = paired_now(place)
        .ok_or_else(|| Error::new("Your server is not connected to a Family Nest"))?;
    let restic = restic_for(place, &invite);
    let tailscale = place.settings["tailscale"]
        .as_str()
        .unwrap_or("tailscale")
        .to_string();
    write(
        &place.client_file("check.json"),
        &json!({"running": true, "at": super::now()}),
    )?;
    let found = super::connect::Test {
        invite: &invite,
        restic: &restic,
        tailscale: &tailscale,
    }
    .run();
    write(&place.client_file("check.json"), &found)?;
    // Reached at last: a pairing that does not know yet asks whether its slot holds
    // restore points from before it, so the page says so at once.
    if found["result"] == "ok" && old_points_unknown(place) {
        let _ = refresh_snapshots(place, &invite);
    }
    Ok(())
}

/// One of the system's own folders, or a folder inside one (never restored into). A path
/// that climbs with ".." may lead into any of them, so it counts as one too. /var/spool
/// holds the system's scheduled jobs (cron's tables).
pub fn system_folder(path: &Path) -> bool {
    if path.components().any(|part| part == Component::ParentDir) {
        return true;
    }
    [
        "/",
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/lib",
        "/lib64",
        "/proc",
        "/root",
        "/run",
        "/sbin",
        "/sys",
        "/usr",
        "/var/lib",
        "/var/log",
        "/var/spool",
    ]
    .iter()
    .any(|system| path == Path::new(system) || (*system != "/" && path.starts_with(system)))
}

/// Where a restore may write: an absolute folder that is not there yet, or empty, and
/// not one of the system's own. Restoring never overwrites a file.
pub fn restore_target(target: &str) -> Result<PathBuf> {
    let path = PathBuf::from(target);
    if !path.is_absolute() {
        return Err(Error::new("Choose a full folder path, starting with /"));
    }
    common::safe(&path)?;
    if system_folder(&path) {
        return Err(Error::new(
            "This is one of the system's own folders. Choose another folder for the restored files",
        ));
    }
    if path.exists() && (!path.is_dir() || std::fs::read_dir(&path)?.next().is_some()) {
        return Err(Error::new("This folder is not empty. Restored files go into a new or empty folder, so that nothing is overwritten"));
    }
    if let Some(drive) = drive_not_mounted(&path) {
        return Err(Error::new(&filled(
            "This folder is on the drive at {folder}, which is not connected. The files would be saved on the system drive instead. Connect the drive, or choose a folder on a connected drive",
            &[("folder", &Technical(drive.display()))],
        )));
    }
    Ok(path)
}

/// The drive /etc/fstab mounts at a folder holding `path`, when it is not mounted now.
fn drive_not_mounted(path: &Path) -> Option<PathBuf> {
    let fstab = std::fs::read_to_string("/etc/fstab").unwrap_or_default();
    let table = std::fs::read_to_string("/proc/self/mountinfo").unwrap_or_default();
    drive_not_mounted_in(&fstab, &table, path)
}
fn drive_not_mounted_in(fstab: &str, table: &str, path: &Path) -> Option<PathBuf> {
    fstab
        .lines()
        .filter(|line| !line.trim_start().starts_with('#'))
        .filter_map(|line| line.split_whitespace().nth(1))
        // Rebuilt from its parts, so "/mnt/photos/" is the mount table's "/mnt/photos".
        .map(|field| {
            Path::new(&common::mount_table_name(field))
                .components()
                .collect::<PathBuf>()
        })
        .filter(|mount| mount != Path::new("/") && path.starts_with(mount))
        .find(|mount| {
            common::mount_table_entry_in(table, mount, Path::new("/dev/disk/by-uuid")).is_none()
        })
}

/// Whether `folder` is below one of NekoServer's own drives (the apps drive, the media
/// drive or an Extra drive) that is mounted now: what restic writes there lands on that
/// drive, never on the system disk beside it.
fn on_own_drive(settings: &Value, folder: &Path) -> bool {
    let table = std::fs::read_to_string("/proc/self/mountinfo").unwrap_or_default();
    on_own_drive_in(settings, &table, folder)
}
fn on_own_drive_in(settings: &Value, table: &str, folder: &Path) -> bool {
    let own = |place: &Path| {
        place.parent() == Some(Path::new(common::EXTRA_MOUNTS))
            || ["data_mount", "media_mount"]
                .iter()
                .any(|key| settings[*key].as_str().map(Path::new) == Some(place))
    };
    let mounted = |place: &Path| {
        common::mount_table_entry_in(table, place, Path::new("/dev/disk/by-uuid"))
            .is_some_and(|found| !common::waits_for_first_use(&found))
    };
    // A link on the way could lead off the drive.
    common::safe(folder).is_ok()
        && folder
            .ancestors()
            .skip(1)
            .any(|place| own(place) && mounted(place))
}

/// The folders of a backup that may go back to their own places on a new server (setup's
/// "restore from a Family Nest"), and those left out. A file already there is kept
/// (restore_into), so a folder still on a drive that survived is not restored a second time.
/// `settings`: the nest's, which name the apps drive and the media drive.
pub fn original_places(settings: &Value, paths: &[String]) -> Result<(Vec<String>, Vec<String>)> {
    let (mut kept, mut left_out) = (Vec::new(), Vec::new());
    for path in paths {
        let folder = Path::new(path);
        if !folder.is_absolute() {
            return Err(Error::new("This backup holds a folder without a full path"));
        }
        // The folders come from the snapshot, which the nest stores, so they are not
        // trusted: a made-up one naming /usr/local/sbin or /root/.ssh (empty on a new
        // server) would be restored there as root. Family Nest backs up the home's own
        // folders, never the system's.
        if system_folder(folder) {
            return Err(Error::new(&filled(
                "This restore was refused, because the backup holds {folder}, one of the system's own folders. Family Nest never backs those up",
                &[("folder", &Technical(path))],
            )));
        }
        // Its folder's parent missing, or its drive not mounted: the drive it lived on (or
        // the account) is not on this server now. Restored in its place, restic would write
        // it onto the system disk and could fill it, so it is left out, and the other
        // folders still go back. On NekoServer's own drives a missing parent says nothing: a
        // new drive has no photos/ or cloud/ yet, because setup makes them after this
        // restore. restic makes them, with the owner and mode the backup holds of them.
        let has_place = folder.parent().is_some_and(Path::is_dir) || on_own_drive(settings, folder);
        if has_place && drive_not_mounted(folder).is_none() {
            kept.push(path.clone());
        } else {
            left_out.push(path.clone());
        }
    }
    Ok((kept, left_out))
}

/// One restic restore of `includes` from `snapshot` into `target`, each file checked as
/// it is written: restic's last status or summary line. `beat` is given each line restic
/// says while it is at work (null for one that is no JSON).
fn restore_into(
    restic: &Restic,
    invite: &Invite,
    snapshot: &str,
    target: &Path,
    includes: &[String],
    overwrite: &str,
    beat: &mut dyn FnMut(&Value),
) -> Result<Value> {
    // The new folder opens for everyone, like the folders restic restores inside it: each
    // file keeps its own owner and mode, so a private file stays private.
    if target != Path::new("/") {
        common::directory(target, 0o755)?;
    }
    // The SELinux label belongs to this computer, not the backup, so restores leave it
    // alone: otherwise restic removes the label from files a backup from a system without
    // SELinux brings back, SELinux refuses, and the restore fails though every byte is in
    // place. `overwrite` is "never" (a file already there is kept) or "if-changed" (a file
    // that differs from the backup is written again). --exclude-xattr and --overwrite need
    // restic 0.17 (minimum_restic).
    let mut args = restic::args(&[
        "restore",
        snapshot,
        "--json",
        "--verify",
        "--exclude-xattr",
        "security.selinux",
        "--overwrite",
        overwrite,
        "--target",
    ]);
    args.push(target.display().to_string());
    for path in includes {
        args.extend(["--include".to_string(), include_pattern(path)]);
    }
    let mut last = Value::Null;
    // No time limit: hundreds of GB over a home upload take days, and a restore stopped
    // part-way starts over in a new folder, so a limit would stop it every time.
    let done = restic.stream(&args, Duration::MAX, &mut |line| {
        let said = serde_json::from_str::<Value>(line).unwrap_or(Value::Null);
        beat(&said);
        if said["message_type"] == "status" || said["message_type"] == "summary" {
            last = said;
        }
    })?;
    if done.code != 0 {
        // What restic said about the files themselves, not only its last line ("There
        // were 18 errors" says nothing about what went wrong).
        let reason = restore_reason(&done.stderr, invite);
        return Err(Error::new(&match restore_problems(&done.stderr) {
            Some(problems) => format!("{reason}: {problems}"),
            None => reason,
        }));
    }
    Ok(last)
}

/// A file's device, inode number and status change time: which file it is, whatever its
/// name, and that nothing changed it since (a new file that reuses a deleted file's inode
/// number has a later time).
type FileId = (u64, u64, i64);

/// The files under `path` that plain_files_only would change (device files, and files with
/// the set-user-ID or set-group-ID bit), as they are before a restore writes there: they
/// are the owner's, so they stay as they are. Links are not followed.
fn special_files(path: &Path, found: &mut Vec<FileId>) {
    use std::os::unix::fs::{FileTypeExt, MetadataExt};
    let Ok(meta) = std::fs::symlink_metadata(path) else {
        return;
    };
    let kind = meta.file_type();
    if kind.is_dir() {
        for entry in std::fs::read_dir(path).into_iter().flatten().flatten() {
            special_files(&entry.path(), found);
        }
    } else if kind.is_block_device()
        || kind.is_char_device()
        || (kind.is_file() && meta.mode() & 0o6000 != 0)
    {
        found.push((meta.dev(), meta.ino(), meta.ctime()));
    }
}

/// Takes the set-user-ID and set-group-ID bits off each file under `path` and removes its
/// device files, but for those in `spare` (there before the restore: the owner's).
/// restic, running as root, gives each file the owner and mode its snapshot
/// names, and the snapshot comes from the nest, so a program in it must never run as its
/// owner, nor a device file open a disk. Each folder is opened without following links,
/// so a link put in place meanwhile never leads the walk anywhere else.
fn plain_files_only(path: &Path, spare: &[FileId]) -> Result<()> {
    use std::fs::{OpenOptions, Permissions};
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt, PermissionsExt};
    let Ok(meta) = std::fs::symlink_metadata(path) else {
        return Ok(());
    };
    let kind = meta.file_type();
    if !kind.is_dir() && spare.contains(&(meta.dev(), meta.ino(), meta.ctime())) {
        return Ok(());
    }
    let open = |flags| {
        OpenOptions::new()
            .read(true)
            .custom_flags(flags | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC)
            .open(path)
    };
    if kind.is_block_device() || kind.is_char_device() {
        std::fs::remove_file(path)?;
    } else if kind.is_dir() {
        let folder = open(libc::O_DIRECTORY)?;
        let inside = PathBuf::from(format!("/proc/self/fd/{}", folder.as_raw_fd()));
        for entry in std::fs::read_dir(&inside)? {
            plain_files_only(&inside.join(entry?.file_name()), spare)?;
        }
    } else if kind.is_file() && meta.mode() & 0o6000 != 0 {
        let file = open(0)?;
        let mode = file.metadata()?.mode();
        file.set_permissions(Permissions::from_mode(mode & 0o1777))?;
    }
    Ok(())
}

/// restic's --include pattern that matches exactly `path`: restic reads [ ] * ? as a
/// pattern, so a folder named "Holiday [2024]" would match nothing and the restore would
/// end well having restored nothing. Each of them, and the backslash, is escaped.
fn include_pattern(path: &str) -> String {
    let mut pattern = String::with_capacity(path.len());
    for c in path.chars() {
        if matches!(c, '[' | ']' | '*' | '?' | '\\') {
            pattern.push('\\');
        }
        pattern.push(c);
    }
    pattern
}

/// restic's per-file restore errors, said in a line: how many, and the first one in its
/// own words (JSON "error" messages, or the plain "ignoring error for <file>: <why>").
pub fn restore_problems(stderr: &str) -> Option<String> {
    let found: Vec<String> = stderr
        .lines()
        .filter_map(|line| {
            if let Ok(v) = serde_json::from_str::<Value>(line) {
                if v["message_type"] == "error" {
                    let item = v["item"].as_str().unwrap_or("");
                    let why = v["error"]["message"].as_str().unwrap_or("");
                    return Some(format!("{item}: {why}"));
                }
                return None;
            }
            line.strip_prefix("ignoring error for ").map(str::to_string)
        })
        .collect();
    let first = found.first()?;
    Some(match found.len() {
        1 => crate::common::sanitize(first),
        n => filled(
            "{count} files couldn't be restored. The first: {first}",
            &[("count", &n), ("first", &crate::common::sanitize(first))],
        ),
    })
}

/// How far restic is with one part of a restore, from a line of its `restore --json`: None
/// until it has restored something. Its total holds only what this part has to write (a
/// file already there is left out), and is complete before the first byte is written.
fn restore_progress(said: &Value, part: usize, parts: usize) -> Option<Value> {
    let above_zero = |key: &str| said[key].as_u64().filter(|bytes| *bytes > 0);
    let total = above_zero("total_bytes")?;
    let done = above_zero("bytes_restored")?.min(total);
    Some(
        json!({"percent": done as f64 / total as f64, "bytes_done": done, "total_bytes": total, "part": part, "parts": parts}),
    )
}

/// Whether `progress` is written for the page, `since` the last time: now and then, and at
/// once when a part has all its bytes, because restic says nothing more while it checks them.
fn worth_showing(shown: &Value, progress: &Value, since: Duration) -> bool {
    let all_there = progress["bytes_done"] == progress["total_bytes"];
    progress != shown && (all_there || since >= PROGRESS_EVERY)
}

/// The restore's state (restore.json), its progress written for the page as it goes.
struct RestoreShown<'a> {
    state: &'a mut Value,
    file: &'a Path,
    written: Instant,
}

impl RestoreShown<'_> {
    fn show(&mut self, progress: Value) {
        if worth_showing(&self.state["progress"], &progress, self.written.elapsed()) {
            self.state["progress"] = progress;
            let _ = write(self.file, self.state);
            self.written = Instant::now();
        }
    }
}

/// Each group of folders restored with its own overwrite rule: the bytes restored, and how
/// it ended (the first group that failed stops the rest). An empty group is skipped, but
/// for the whole backup (`everything`), which names no folders and restores them all.
/// `beat` is called at each line restic says, with how far it is when the line tells.
fn restore_groups(
    restic: &Restic,
    invite: &Invite,
    snapshot: &str,
    target: &Path,
    groups: [(Vec<String>, &str); 2],
    everything: bool,
    beat: &mut dyn FnMut(Option<Value>),
) -> (u64, Result<()>) {
    let runs: Vec<(Vec<String>, &str)> = groups
        .into_iter()
        .filter(|(group, overwrite)| !group.is_empty() || (everything && *overwrite == "never"))
        .collect();
    let mut bytes = 0;
    for (i, (group, overwrite)) in runs.iter().enumerate() {
        let mut told = |said: &Value| beat(restore_progress(said, i + 1, runs.len()));
        match restore_into(
            restic, invite, snapshot, target, group, overwrite, &mut told,
        ) {
            Ok(last) => bytes += last["bytes_restored"].as_u64().unwrap_or(0),
            Err(e) => return (bytes, Err(e)),
        }
    }
    (bytes, Ok(()))
}

/// nekoserver-nest@restore.service: the restore the page asked for (restore-request.json).
pub fn restore(place: &Place) -> Result<()> {
    let invite = paired_now(place)
        .ok_or_else(|| Error::new("Your server is not connected to a Family Nest"))?;
    let _lock = common::lock(&place.client_file("restore.lock"))
        .map_err(|_| Error::new("A restore is already running"))?;
    let request = read(&place.client_file("restore-request.json"));
    let snapshot = request["snapshot"].as_str().unwrap_or("").to_string();
    // "original" tells setup run again that the last restore is its own restore into the
    // folders' places, so it waits for it or says how it ended.
    let mut state = json!({"state": "running", "snapshot": snapshot, "target": request["target"], "original": request["original"] == true, "started_at": super::now(), "message": "Restoring."});
    let result_path = place.client_file("restore.json");
    // Setup's restore into the folders' own places keeps, until it completes, the folders
    // it found missing or empty at its first try ("filled"). A try cut off left the file
    // restic was writing may be incomplete: tried again, those folders hold only what the
    // restore wrote, so files there that differ from the backup are written again. Folders
    // that held files already (a drive that survived) keep them: they may be newer than
    // the backup. It also keeps the programs and device files those held ("spare"), which
    // stay as they are, and when a try last wrote ("seen"), so a folder changed after that
    // by someone else ("changed") is never written over.
    let unfinished = place.client_file("restore-original.json");
    let again = request["original"] == true && unfinished.exists();
    let mut mark = match again {
        true => read(&unfinished),
        false => json!({}),
    };
    write(&result_path, &state)?;
    let ran = std::cell::Cell::new(false);
    let outcome = (|| -> Result<Value> {
        if snapshot.is_empty() || !snapshot.bytes().all(|c| c.is_ascii_hexdigit()) {
            return Err(Error::new("Choose a backup to restore from"));
        }
        let mut paths: Vec<String> = request["paths"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect();
        let asked = json!(paths);
        let restic = restic_for(place, &invite);
        // No folders named is the whole backup (the dashboard's "everything"), only ever
        // into a folder of its own: setup's restore puts back the folders the restore point
        // names, and one that names none restores nothing.
        let everything = paths.is_empty() && request["original"] != true;
        let (mut not_here, mut left_out) = (Vec::new(), Vec::new());
        if again {
            changed_since_cut_off(&mut mark);
            write(&unfinished, &mark)?;
        }
        let listed = |key: &str| mark[key].as_array().cloned().unwrap_or_default();
        let (filled, changed) = (listed("filled"), listed("changed"));
        let cut_off = |p: &String| again && filled.contains(&json!(p));
        let rewrite = |p: &String| cut_off(p) && !changed.contains(&json!(p));
        let (target, place_words) = if request["original"] == true {
            (paths, left_out) = original_places(&place.settings, &paths)?;
            not_here = not_here_words(&left_out, cut_off);
            let too_big;
            (paths, too_big) = fitting(&restic, &invite, &snapshot, &paths)?;
            not_here.extend(no_room_words(&too_big));
            left_out.extend(too_big.into_iter().map(|(path, _)| path));
            not_here.extend(changed_words(&paths, |p| cut_off(p) && !rewrite(p)));
            if !again {
                mark = first_try_marks(&paths);
                write(&unfinished, &mark)?;
            }
            let words = folders_words(&paths);
            (PathBuf::from("/"), words)
        } else {
            let target = restore_target(request["target"].as_str().unwrap_or(""))?;
            room_for(&restic, &invite, &snapshot, &paths, &target)?;
            let words = Some(target.display().to_string());
            (target, words)
        };
        // The folders the restore writes into: each folder's own place, or the chosen one.
        let written: Vec<PathBuf> = match request["original"] == true {
            true => paths.iter().map(PathBuf::from).collect(),
            false => vec![target.clone()],
        };
        let (written_again, kept): (Vec<String>, Vec<String>) =
            paths.into_iter().partition(rewrite);
        let rewrites = !written_again.is_empty();
        let groups = [(kept, "never"), (written_again, "if-changed")];
        // While restic writes, setup's restore notes now and then that it is still at work,
        // so a try after this one tells its files from those put there later.
        let mut last_beat = super::now();
        let mut shown = RestoreShown {
            state: &mut state,
            file: &result_path,
            written: Instant::now(),
        };
        let mut beat = |progress: Option<Value>| {
            if let Some(progress) = progress {
                shown.show(progress);
            }
            if request["original"] == true && super::now() >= last_beat + 60 {
                last_beat = super::now();
                mark["seen"] = json!(last_beat);
                let _ = write(&unfinished, &mark);
            }
        };
        ran.set(true);
        let (bytes, ended) = restore_groups(
            &restic, &invite, &snapshot, &target, groups, everything, &mut beat,
        );
        // Also after a restore that stopped: the files it wrote stay.
        let spare: Vec<FileId> = serde_json::from_value(mark["spare"].clone()).unwrap_or_default();
        for folder in written {
            plain_files_only(&folder, &spare)?;
        }
        ended?;
        Ok(
            json!({"bytes": bytes, "target": place_words, "rewrites": rewrites, "not_here": sentences(not_here), "asked": asked, "left_out": left_out}),
        )
    })();
    state["finished_at"] = json!(super::now());
    state["progress"] = Value::Null;
    // A restore that reached restic is a restore test of this nest: the dashboard's
    // "Restore tried" reads it for this nest alone (collect.rs nest_restore_word). One
    // refused before restic ran (no restore point chosen, a folder not empty) says
    // nothing about the backups.
    if ran.get() {
        restore_tested(place, outcome.is_ok());
    }
    match outcome {
        Ok(done) => completed(
            place,
            &mut state,
            &done,
            request["original"] == true,
            &unfinished,
        ),
        Err(e) => restore_stopped(&mut state, &e, request["original"] == true),
    }
    write(&result_path, &state)
}

/// The note setup's restore into the folders' own places keeps at its first try: the
/// folders it found missing or empty ("filled"), the programs and device files the others
/// hold ("spare"), and when it last wrote ("seen").
fn first_try_marks(paths: &[String]) -> Value {
    let filled: Vec<&String> = paths
        .iter()
        .filter(|p| holds_no_files(Path::new(p)))
        .collect();
    let mut spare = Vec::new();
    for path in paths.iter().filter(|p| !filled.contains(p)) {
        special_files(Path::new(path), &mut spare);
    }
    json!({"filled": filled, "spare": spare, "seen": super::now()})
}

/// The folders a restore into their own places writes, in words (None: none of them).
fn folders_words(paths: &[String]) -> Option<String> {
    (!paths.is_empty()).then(|| listed(paths, How::And))
}

/// The dashboard's "Restore tried": how the last restore that reached restic ended.
fn restore_tested(place: &Place, completed: bool) {
    let tested =
        json!({"state": if completed { "completed" } else { "failed" }, "at": super::now()});
    let _ = write(&place.client_file("restore-tested.json"), &tested);
}

/// A restore that stopped, said in its result.
fn restore_stopped(state: &mut Value, e: &Error, original: bool) {
    state["state"] = json!("failed");
    let again = match original {
        true => FINISH_IN_SETUP,
        false => "You can restore again into a new folder. That starts from the beginning.",
    };
    state["message"] = json!(filled(
        "The restore stopped: {error}. Files restored so far are kept. {again}",
        &[("error", &e), ("again", &again)]
    ));
}

/// How long after a try's last note that it was at work (`seen`) its own writes may still
/// be dated: restic --json reports progress many times a second, but the note is written
/// at most once a minute, and restic may finish a file it had begun a while later.
const SEEN_SLACK: u64 = 300;

/// Adds to `mark["changed"]` each folder of `mark["filled"]` where something changed after
/// the cut-off try last wrote (`mark["seen"]`, with SEEN_SLACK): a file put there or
/// changed. Such a folder is no longer only what the restore wrote, so it is never written
/// over again. With no note of when (an older release's try), every folder holding a file
/// counts as changed.
fn changed_since_cut_off(mark: &mut Value) {
    let seen = mark["seen"].as_u64().map_or(0, |seen| seen + SEEN_SLACK);
    let mut changed: Vec<Value> = mark["changed"].as_array().cloned().unwrap_or_default();
    for folder in mark["filled"].as_array().into_iter().flatten() {
        let Some(path) = folder.as_str() else {
            continue;
        };
        if !changed.contains(folder) && changed_after(Path::new(path), seen) {
            changed.push(folder.clone());
        }
    }
    mark["changed"] = json!(changed);
}

/// Whether a file under `path` (a folder's own times do not count: setup may make or
/// set up folders between tries) changed after `seen`, in seconds since 1970: its status
/// change time, which a restore cannot set back. Links are not followed.
fn changed_after(path: &Path, seen: u64) -> bool {
    use std::os::unix::fs::MetadataExt;
    let Ok(meta) = std::fs::symlink_metadata(path) else {
        return false;
    };
    match meta.is_dir() {
        true => std::fs::read_dir(path)
            .into_iter()
            .flatten()
            .flatten()
            .any(|entry| changed_after(&entry.path(), seen)),
        false => meta.ctime() > seen as i64,
    }
}

/// What setup's restore into the folders' own places says of the folders the cut-off try
/// was filling where something changed since (`changed`): nothing when there are none.
fn changed_words(paths: &[String], changed: impl Fn(&String) -> bool) -> Option<String> {
    let late: Vec<&String> = paths.iter().filter(|p| changed(p)).collect();
    (!late.is_empty()).then(|| {
        filled(
            "These folders changed after the earlier restore stopped half way, so nothing in them was overwritten: {folders}. A file that was being restored then may be incomplete. To be sure, also restore these folders into a new folder on the Family Nest page, and compare them.",
            &[("folders", &Technical(listed(late, How::And)))],
        )
    })
}

/// What setup's restore into the folders' own places says of the folders it left out
/// (`left_out`, their drive or the folder they were in not on this server): nothing when
/// there are none.
fn not_here_words(left_out: &[String], cut_off: impl Fn(&String) -> bool) -> Vec<String> {
    let mut not_here = Vec::new();
    if !left_out.is_empty() {
        not_here.push(filled(
            "These folders were not restored, because the drive or the folder they were in is not on your server: {folders}. When their drive is connected, run setup again (sudo bash install.sh) and choose Restore from Family Nest. That puts them back in their original places. Or restore them on the Family Nest page, into a folder you choose.",
            &[("folders", &Technical(listed(left_out, How::And)))],
        ));
    }
    // A folder the cut-off try wrote into, its drive gone now, may keep a half-written
    // file. The other folders still go back: that drive may never return.
    let late: Vec<&String> = left_out.iter().filter(|p| cut_off(p)).collect();
    if !late.is_empty() {
        not_here.push(filled(
            "The earlier restore stopped half way while it was restoring these folders: {folders}. A file there may be incomplete. When their drive is connected again, restore them into a new folder and keep that copy.",
            &[("folders", &Technical(listed(late, How::And)))],
        ));
    }
    not_here
}

/// The restore's `state` once it completed with `done`. Setup's restore into the folders'
/// own places (`original`) has completed then: its mark goes, and the folders it was asked
/// for are chosen for the backups.
fn completed(place: &Place, state: &mut Value, done: &Value, original: bool, unfinished: &Path) {
    state["state"] = json!("completed");
    state["bytes"] = done["bytes"].clone();
    // The folders not restored, so the card and setup say it worked only in part.
    state["left_out"] = done["left_out"].clone();
    let restored = match done["target"].as_str() {
        Some(target) => filled(
            "Restore completed. The files are in {folder}.",
            &[("folder", &Technical(target))],
        ),
        None => "Nothing was restored.".to_string(),
    };
    let kept = match done["rewrites"] == true {
        true => "Files that the earlier restore left incomplete were written again. Files that were there before it are kept.",
        false => "No existing file was overwritten.",
    };
    let not_here = done["not_here"].as_str().unwrap_or("");
    state["message"] = json!(sentences(
        [restored.as_str(), kept, not_here]
            .iter()
            .filter(|s| !s.is_empty())
    ));
    if original {
        let _ = std::fs::remove_file(unfinished);
        // What the nest held from before this pairing is back in place: new backups may
        // follow it. Not when a folder was left out (no room, or its drive not here): new
        // backups would then push out the only copy of it. Setup asks about it again
        // (family_nest.py restore_answer), or the owner restores it from the page and
        // chooses Start new backups (as after a restore into a new folder).
        let all_back = done["left_out"].as_array().is_none_or(|l| l.is_empty());
        if all_back {
            if let Err(e) = end_old_points_hold(place, "restored") {
                println!("{}", filled(
                    "Family Nest: the restore completed, but NekoServer couldn't start the backups again: {error}. Press Start new backups on the Family Nest page.",
                    &[("error", &e)],
                ));
            }
        } else if pairing(place)["old_points"] == "held" {
            state["message"] = json!(filled(
                "{done} Backups to this nest wait until then, so the nest keeps the folders that were left out. If you restore them on the Family Nest page, press Start new backups there afterwards.",
                &[("done", &state["message"].as_str().unwrap_or(""))],
            ));
        }
        if let Err(e) = back_up_restored(place, &done["asked"]) {
            println!("{}", filled(
                "Family Nest: NekoServer couldn't add these folders to the backups: {error}. Choose them on the Family Nest page.",
                &[("error", &e)],
            ));
        }
        // A backup to every nest whose schedule runs, as "Back up now" asks for one: it
        // starts once the restore's hold ends, and only after setup's own restore.
        for id in place.nests() {
            let nest = place.for_nest(&id);
            if on_schedule(&nest, &read(&nest.client_file("settings.json"))) {
                let _ = common::atomic(&nest.client_file("run-now"), b"", 0o600);
            }
        }
    }
}

/// Whether the schedule backs up to a nest: folders chosen, and a time not "off".
fn on_schedule(place: &Place, settings: &Value) -> bool {
    settings["time"] != "off" && !chosen_folders(place, settings).is_empty()
}

/// A restore into a new folder refused when its files (all of `snapshot` when no `paths`
/// are named) would not fit on that folder's drive with room to spare: it would otherwise
/// fill the drive, often the one Linux runs from, and stop the apps.
fn room_for(
    restic: &Restic,
    invite: &Invite,
    snapshot: &str,
    paths: &[String],
    target: &Path,
) -> Result<()> {
    let mut words = vec!["ls", "--json", "--no-lock", "--recursive", snapshot];
    words.extend(paths.iter().map(String::as_str));
    let mut needed = 0u128;
    let done = restic.stream(&restic::args(&words), Duration::MAX, &mut |line| {
        if let Ok(v) = serde_json::from_str::<Value>(line) {
            if v["struct_type"] == "node" && v["type"] == "file" {
                needed += u128::from(v["size"].as_u64().unwrap_or(0));
            }
        }
    })?;
    if done.code != 0 {
        return Err(Error::new(&restore_reason(&done.stderr, invite)));
    }
    let drive = target
        .ancestors()
        .find(|a| a.exists())
        .unwrap_or(Path::new("/"));
    let free = common::free_bytes(drive)?;
    if needed + common::RESERVE > free {
        return Err(Error::new(&filled(
            "There is not enough free space for these files. They need {needed}, and the drive of {folder} has {free} free. Choose a folder on a drive with more free space, or fewer folders",
            &[
                ("needed", &super::size_words(needed as u64)),
                ("folder", &Technical(target.display())),
                ("free", &super::size_words(free as u64)),
            ],
        )));
    }
    Ok(())
}

/// The bytes of the files under each of `paths` in `snapshot` (restic's listing; no file
/// is read).
fn sizes_in(
    restic: &Restic,
    invite: &Invite,
    snapshot: &str,
    paths: &[String],
) -> Result<Vec<u64>> {
    let mut words = vec!["ls", "--json", "--no-lock", "--recursive", snapshot];
    words.extend(paths.iter().map(String::as_str));
    let mut sizes = vec![0u64; paths.len()];
    let done = restic.stream(&restic::args(&words), Duration::MAX, &mut |line| {
        let Ok(v) = serde_json::from_str::<Value>(line) else {
            return;
        };
        if v["struct_type"] != "node" || v["type"] != "file" {
            return;
        }
        let file = Path::new(v["path"].as_str().unwrap_or(""));
        if let Some(i) = paths.iter().position(|p| file.starts_with(p)) {
            sizes[i] = sizes[i].saturating_add(v["size"].as_u64().unwrap_or(0));
        }
    })?;
    if done.code != 0 {
        return Err(Error::new(&restore_reason(&done.stderr, invite)));
    }
    Ok(sizes)
}

/// The bytes of the files under `path` on this server (links not followed).
fn bytes_here(path: &Path) -> u64 {
    let Ok(meta) = std::fs::symlink_metadata(path) else {
        return 0;
    };
    match meta.is_dir() {
        true => std::fs::read_dir(path)
            .into_iter()
            .flatten()
            .flatten()
            .map(|entry| bytes_here(&entry.path()))
            .sum(),
        false => meta.len(),
    }
}

/// A folder left out of setup's restore for want of room, and the bytes it still needs.
type TooBig = (String, u64);

/// Setup's restore into the folders' own places: the folders whose files fit on their
/// drive with room to spare (common::RESERVE), and those that do not, with the bytes each
/// still needs. A new server's disk can be smaller than the old one's, and restic would
/// otherwise fill it, often the disk Linux runs from. What is in a folder already counts
/// as restored (a file there is kept), so a try after a cut-off one asks only for the rest.
/// Folders on one drive share its room, in the order the restore point names them.
fn fitting(
    restic: &Restic,
    invite: &Invite,
    snapshot: &str,
    paths: &[String],
) -> Result<(Vec<String>, Vec<TooBig>)> {
    use std::os::unix::fs::MetadataExt;
    if paths.is_empty() {
        return Ok((vec![], vec![]));
    }
    let sizes = sizes_in(restic, invite, snapshot, paths)?;
    let mut room: std::collections::HashMap<u64, u128> = std::collections::HashMap::new();
    let (mut fits, mut too_big) = (vec![], vec![]);
    for (path, size) in paths.iter().zip(sizes) {
        let needed = size.saturating_sub(bytes_here(Path::new(path)));
        let drive = Path::new(path)
            .ancestors()
            .find(|a| a.exists())
            .unwrap_or(Path::new("/"));
        let device = std::fs::metadata(drive)?.dev();
        let free = match room.get(&device) {
            Some(free) => *free,
            None => common::free_bytes(drive)?.saturating_sub(common::RESERVE),
        };
        if u128::from(needed) <= free {
            room.insert(device, free - u128::from(needed));
            fits.push(path.clone());
        } else {
            room.insert(device, free);
            too_big.push((path.clone(), needed));
        }
    }
    Ok((fits, too_big))
}

/// What setup's restore into the folders' own places says of the folders left out for want
/// of room: nothing when there are none.
fn no_room_words(too_big: &[TooBig]) -> Option<String> {
    let named = too_big.iter().map(|(path, needed)| {
        filled(
            "{folder} (it needs {size} more)",
            &[
                ("folder", &Technical(path)),
                ("size", &super::size_words(*needed)),
            ],
        )
    });
    (!too_big.is_empty()).then(|| {
        filled(
            "These folders were not restored, because their drive doesn't have enough free space for them and 2 GB to spare: {folders}. When you have made room, run setup again (sudo bash install.sh) and choose Restore from Family Nest. That puts them back in their original places. Or restore them on the Family Nest page, into a folder on a drive with more free space.",
            &[("folders", &listed(named, How::And))],
        )
    })
}

/// Whether `folder` holds no file at any depth: missing, or only empty folders and
/// lost+found, as on a new disk or with the folders setup makes.
fn holds_no_files(folder: &Path) -> bool {
    !folder.exists()
        || std::fs::read_dir(folder).is_ok_and(|found| {
            found.flatten().all(|entry| {
                entry.file_name() == "lost+found"
                    || (entry.file_type().is_ok_and(|kind| kind.is_dir())
                        && holds_no_files(&entry.path()))
            })
        })
}

/// After a restore into the folders' own places worked, those folders are backed up to the
/// nest from now on, when none are chosen yet (a new pairing has none). Also the ones left
/// out (`paths` is every folder asked for): dropped from the list, a folder would go
/// unbacked with no word of it, while one that is chosen and missing is named on the page
/// and in the alerts until the owner takes it off. Done by the job itself, so it holds
/// also when nobody waits for the restore (setup let go with Ctrl+C). Only after it
/// worked: chosen before, a failed restore would leave the next backup to save the empty
/// folders as the newest restore point. The apps' own folders (app_folders) are left to
/// their ticks: listed here too, unticking one would change nothing.
fn back_up_restored(place: &Place, paths: &Value) -> Result<()> {
    let file = place.client_file("settings.json");
    let mut settings = read(&file);
    let apps = app_folders(place, &settings);
    let asked: Vec<&str> = paths
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|path| !apps.iter().any(|app| app.path == Path::new(path)))
        .collect();
    if !folders(&settings).is_empty() || asked.is_empty() {
        return Ok(());
    }
    settings["folders"] = json!(asked);
    write(&file, &settings)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A hold written in the words of an earlier release (no "hold" id) is still known,
    /// so the card does not keep its old words once the hold is over.
    #[test]
    fn a_hold_in_the_earlier_words_is_still_known() {
        for (hold, said) in OLD_HOLD_WORDS {
            let status = json!({"state": "failed", "message": said});
            assert_eq!(hold_of(&status), Some(hold), "{said}");
            assert_eq!(waits_for_a_person(&status), hold.waits_for_a_person());
        }
        assert!(!waits_for_a_person(&json!({"message": RESTORE_AT_WORK})));
        assert_eq!(hold_of(&json!({"message": "Backup completed."})), None);
    }

    /// A hold is known by its id, whatever the words beside it, and the ids are a format.
    #[test]
    fn a_hold_is_known_by_its_id_not_its_words() {
        for hold in Hold::ALL {
            let mut status = json!({"message": "Reworded"});
            held(&mut status, hold);
            status["message"] = json!("Reworded");
            assert_eq!(hold_of(&status), Some(hold));
        }
        let ids = Hold::ALL.map(Hold::id);
        assert_eq!(ids, ["restore_at_work", "setup_restore", "old_points"]);
        // An id this release does not know is no hold, whatever the words say.
        let unknown = json!({"hold": "later_kind", "message": SETUP_RESTORE_UNFINISHED});
        assert_eq!(hold_of(&unknown), None);
    }

    #[test]
    fn the_restored_folders_are_backed_up_from_then_on() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nest-restored-{}", std::process::id()));
        let place =
            Place::from_settings(&json!({"data_mount": root.display().to_string()})).unwrap();
        std::fs::create_dir_all(place.client()).unwrap();
        let file = place.client_file("settings.json");
        write(&file, &json!({"folders": [], "time": "02:00"})).unwrap();
        back_up_restored(&place, &json!(["/srv/photos"])).unwrap();
        assert_eq!(read(&file)["folders"], json!(["/srv/photos"]));
        assert_eq!(read(&file)["time"], "02:00");
        // Folders chosen already are kept.
        back_up_restored(&place, &json!(["/elsewhere"])).unwrap();
        assert_eq!(read(&file)["folders"], json!(["/srv/photos"]));
        let source = include_str!("client.rs");
        let body = &source[source.find("pub fn restore(").unwrap()..];
        assert!(body.contains("back_up_restored(place, &done[\"asked\"])"));
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A place whose server has Immich and Nextcloud, their files in photos/ and cloud/.
    fn with_app_folders(root: &Path, place: Place) -> Place {
        let mut place = place;
        place.settings["app_folders"] =
            json!({"photos": root.join("photos"), "cloud": root.join("cloud")});
        place
    }

    /// A stand-in for restic that notes the folders of each backup it is asked for in
    /// `args`, and refuses it at once.
    fn restic_that_notes_backups(root: &Path) {
        use std::os::unix::fs::PermissionsExt;
        let script = format!(
            "#!/bin/sh\ncase \"$*\" in *version*) echo 'restic 0.18.1';; *backup*) echo \"$@\" > {}/args; exit 12;; esac\n",
            root.display()
        );
        let restic = root.join("no-restic");
        std::fs::write(&restic, script).unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
    }

    #[test]
    fn the_apps_folders_are_chosen_until_they_are_unticked() {
        let (root, place, _) = paired_place("app-folders");
        let (photos, cloud) = (root.join("photos"), root.join("cloud"));
        // A server without these apps has only the folders added.
        let added = json!({"folders": ["/srv/docs"]});
        assert_eq!(chosen_folders(&place, &added), [PathBuf::from("/srv/docs")]);
        let place = with_app_folders(&root, place);
        // Settings from before the ticks, and those of a new pairing, name no opt-out.
        assert_eq!(
            chosen_folders(&place, &added),
            [PathBuf::from("/srv/docs"), photos.clone(), cloud.clone()]
        );
        assert_eq!(
            chosen_folders(&place, &json!({"opted_out": ["photos"]})),
            std::slice::from_ref(&cloud)
        );
        // One a folder added by hand is, or holds, is not sent twice.
        for held in [&photos, &root] {
            let typed = json!({"folders": [held], "opted_out": ["cloud"]});
            assert_eq!(chosen_folders(&place, &typed), std::slice::from_ref(held));
        }
        let _ = std::fs::remove_dir_all(&root);
    }

    /// With no folder added, a backup is scheduled and carries the apps' files; the folder
    /// of a drive that is away is named, and the other still goes.
    #[test]
    fn a_backup_carries_the_apps_files_and_names_one_that_is_away() {
        let (root, place, _) = paired_place("app-files");
        let place = with_app_folders(&root, place);
        restic_that_notes_backups(&root);
        let (photos, cloud) = (root.join("photos"), root.join("cloud"));
        std::fs::create_dir_all(&photos).unwrap(); // the empty folder a drive opens at
        std::fs::create_dir_all(&cloud).unwrap();
        std::fs::write(cloud.join("letter.txt"), "a file").unwrap();
        let settings = json!({"folders": [], "time": "00:00"});
        write(&place.client_file("settings.json"), &settings).unwrap();
        tick_when_free(&place);
        let args = std::fs::read_to_string(root.join("args")).unwrap();
        assert!(args.contains(&*cloud.to_string_lossy()), "{args}");
        assert!(!args.contains(&*photos.to_string_lossy()), "{args}");
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["missing_folders"], json!([photos]), "{status}");
        // Both away: no backup, and the reason is said.
        std::fs::remove_file(cloud.join("letter.txt")).unwrap();
        std::fs::remove_file(root.join("args")).unwrap();
        when_free(&place, "backup.lock");
        backup_now(&place).unwrap();
        assert!(!root.join("args").exists());
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["error_kind"], "folders");
        let said = status["message"].as_str().unwrap();
        assert!(said.contains("check that it is connected"), "{said}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_folder_unticked_during_the_wait_is_left_out_of_the_next_try() {
        let (root, place, invite) = paired_place("app-unticked");
        let place = with_app_folders(&root, place);
        let (photos, cloud) = (root.join("photos"), root.join("cloud"));
        for folder in [&photos, &cloud] {
            std::fs::create_dir_all(folder).unwrap();
            std::fs::write(folder.join("file"), "x").unwrap();
        }
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let mut backup = Backup::new(&place, invite, json!({"folders": []}), json!({}), lock);
        let mut present = backup.what_to_back_up().0;
        assert_eq!(present, [photos, cloud.clone()]);
        // Settings that can not be read change nothing.
        backup.read_settings_again(&mut present);
        assert_eq!(present.len(), 2);
        let unticked = json!({"folders": [], "opted_out": ["photos"]});
        write(&place.client_file("settings.json"), &unticked).unwrap();
        backup.read_settings_again(&mut present);
        assert_eq!(present, [cloud]);
        drop(backup);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_backup_that_did_not_fit_names_the_files_and_only_what_helps() {
        for (sent, files) in [
            (
                (true, true),
                "Your photos and Nextcloud files were not saved",
            ),
            ((true, false), "Your photos were not saved"),
            ((false, true), "Your Nextcloud files were not saved"),
            ((false, false), ""),
        ] {
            let said = full_advice(sent);
            assert!(said.starts_with(files), "{said}");
            assert!(said.contains("Ask {who} for a bigger space"), "{said}");
            // The earlier backups keep their space, whatever the next one leaves out.
            assert!(
                !said.contains("untick") && !said.contains("fewer"),
                "{said}"
            );
        }
    }

    #[test]
    fn restored_app_folders_stay_with_their_ticks() {
        let (root, place, _) = paired_place("app-restored");
        let place = with_app_folders(&root, place);
        let file = place.client_file("settings.json");
        write(&file, &json!({"folders": [], "time": "02:00"})).unwrap();
        back_up_restored(&place, &json!([root.join("photos"), root.join("cloud")])).unwrap();
        assert_eq!(read(&file)["folders"], json!([]));
        // They are on the schedule all the same.
        assert!(on_schedule(&place, &read(&file)));
        back_up_restored(&place, &json!([root.join("photos"), "/srv/docs"])).unwrap();
        assert_eq!(read(&file)["folders"], json!(["/srv/docs"]));
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A place under a new folder of the temporary folder, paired with a nest, with no
    /// restic to run.
    fn paired_place(name: &str) -> (PathBuf, Place, Invite) {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nest-{name}-{}", std::process::id()));
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "restic": root.join("no-restic").display().to_string(),
            "tailscale": root.join("no-tailscale").display().to_string()}))
        .unwrap();
        std::fs::create_dir_all(place.client()).unwrap();
        let invite = Invite {
            address: "100.101.102.103".into(),
            host_name: String::new(),
            port: 8765,
            user: "nest-k3x9q2".into(),
            password: "a".repeat(32),
            key: "b".repeat(40),
            quota_gb: 500,
            from: "Grandma's house".into(),
        };
        common::atomic_json(&place.pairing_file(), &invite.to_value()).unwrap();
        (root, place, invite)
    }

    /// Waits until the job lock `name` is free: a test beside this one whose child was
    /// forked while this test's last job held the lock keeps its descriptor (and the lock)
    /// until the child runs its program, and a job that finds the lock held does nothing.
    fn when_free(place: &Place, name: &str) {
        crate::testkit::until_free(&place.client_file(name));
    }

    /// `tick`, once backup.lock is free (when_free).
    fn tick_when_free(place: &Place) {
        when_free(place, "backup.lock");
        tick(place).unwrap();
    }

    #[test]
    fn no_backup_runs_while_setups_restore_into_place_is_unfinished() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("tick-unfinished");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!("#!/bin/sh\ntouch {}/ran\n", root.display()),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        write(&place.client_file("restore-original.json"), &json!({})).unwrap();
        std::fs::write(place.client_file("run-now"), "").unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(!root.join("ran").exists());
        // Said on the page and in the alerts, and "Back up now" waits too.
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "failed");
        assert_eq!(status["message"], SETUP_RESTORE_UNFINISHED);
        assert_eq!(status["hold"], "setup_restore");
        when_free(&place, "backup.lock");
        let refused = backup_now(&place).unwrap_err().to_string();
        assert_eq!(refused, SETUP_RESTORE_UNFINISHED);
        assert!(!root.join("ran").exists());
        // Finished (or answered No): the next tick backs up, and the message goes.
        let settings = json!({"folders": [root.display().to_string()]});
        write(&place.client_file("settings.json"), &settings).unwrap();
        std::fs::remove_file(place.client_file("restore-original.json")).unwrap();
        std::fs::remove_file(place.client_file("run-now")).unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(root.join("ran").exists());
        let status = read(&place.client_file("status.json"));
        assert_ne!(status["message"], SETUP_RESTORE_UNFINISHED);
        assert!(status.get("hold").is_none(), "{status}");
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A server paired anew (a rebuild, with the Recovery Kit) whose slot holds restore
    /// points from before that pairing: its backups wait, or the new, nearly empty folders
    /// would push those restore points out at the nest's tidy-up.
    #[test]
    fn a_new_pairing_with_older_restore_points_holds_the_backups() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("old-points");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\ncase \"$*\" in\n*version*) echo 'restic 0.18.1';;\n*snapshots*) echo '[{{\"id\":\"old1\",\"short_id\":\"old1\",\"time\":\"2026-01-01T02:00:00Z\",\"paths\":[\"/srv/photos\"]}}]';;\n*backup*) touch {}/ran; exit 12;;\nesac\n",
                root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let folder = root.join("photos");
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(folder.join("new.jpg"), "made since").unwrap();
        write(
            &place.client_file("settings.json"),
            &json!({"folders": [folder], "time": "02:00"}),
        )
        .unwrap();
        // Paired just now, as paired_with records it.
        write(
            &place.client_file("pairing.json"),
            &json!({"at": super::super::now(), "old_points": "unknown"}),
        )
        .unwrap();
        std::fs::write(place.client_file("run-now"), "").unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(!root.join("ran").exists(), "a backup went to the slot");
        let pairing = read(&place.client_file("pairing.json"));
        assert_eq!(pairing["old_points"], "held");
        assert_eq!(pairing["found"]["newest"], "2026-01-01T02:00:00Z");
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["message"], OLD_POINTS_HELD);
        assert_eq!(status["hold"], "old_points");
        when_free(&place, "backup.lock");
        assert_eq!(backup_now(&place).unwrap_err().to_string(), OLD_POINTS_HELD);
        // The owner chooses to start new backups: a backup runs at once.
        start_new_backups(&place).unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(root.join("ran").exists());
        assert_eq!(
            read(&place.client_file("pairing.json"))["old_points"],
            "new_chosen"
        );
        // A slot holding no restore point from before the pairing holds nothing.
        std::fs::remove_file(root.join("ran")).unwrap();
        write(
            &place.client_file("pairing.json"),
            &json!({"at": 1_000_000_000, "old_points": "unknown"}),
        )
        .unwrap();
        std::fs::write(place.client_file("run-now"), "").unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(root.join("ran").exists());
        assert_eq!(
            read(&place.client_file("pairing.json"))["old_points"],
            "none"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    /// "Start new backups" while a folder setup's restore left out is still missing: it stays
    /// chosen, and is named as missing (the page and collect.rs nest_backup_alerts say it).
    #[test]
    fn start_new_backups_keeps_and_names_a_folder_that_is_missing() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("new-backups-missing");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            "#!/bin/sh\ncase \"$*\" in\n*version*) echo 'restic 0.18.1';;\n*backup*) exit 12;;\nesac\n",
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let (documents, photos) = (root.join("documents"), root.join("photos"));
        std::fs::create_dir_all(&documents).unwrap();
        std::fs::write(documents.join("a.txt"), "restored").unwrap();
        let settings = json!({"folders": [documents, photos], "time": "02:00"});
        write(&place.client_file("settings.json"), &settings).unwrap();
        write(
            &place.client_file("pairing.json"),
            &json!({"at": 5, "old_points": "held"}),
        )
        .unwrap();
        start_new_backups(&place).unwrap();
        tick_when_free(&place.for_nest(""));
        assert_eq!(read(&place.client_file("settings.json")), settings);
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["missing_folders"], json!([photos]), "{status}");
        let _ = std::fs::remove_dir_all(&root);
    }

    /// Setup's restore into the folders' own places ends the hold: what was there before
    /// is back, and new backups may follow.
    #[test]
    fn setups_restore_ends_the_hold_of_older_restore_points() {
        let (root, place, _) = paired_place("old-points-restored");
        let held = json!({"at": 5, "old_points": "held", "found": {"count": 1}});
        write(&place.client_file("pairing.json"), &held).unwrap();
        write(
            &place.client_file("settings.json"),
            &json!({"folders": ["/x"], "time": "02:00"}),
        )
        .unwrap();
        let mut state = json!({"state": "running", "original": true});
        completed(
            &place,
            &mut state,
            &json!({}),
            true,
            &place.client_file("restore-original.json"),
        );
        assert_eq!(
            read(&place.client_file("pairing.json"))["old_points"],
            "restored"
        );
        assert!(backup_held(&place).is_none());
        // Not when a folder was left out: new backups would push out its only copy.
        write(&place.client_file("pairing.json"), &held).unwrap();
        completed(
            &place,
            &mut state,
            &json!({"left_out": ["/srv/films"]}),
            true,
            &place.client_file("restore-original.json"),
        );
        assert_eq!(backup_held(&place), Some(Hold::OldPoints));
        assert!(state["message"]
            .as_str()
            .unwrap()
            .contains("Start new backups"));
        // A restore into a new folder from the page leaves it: the owner chooses.
        completed(
            &place,
            &mut state,
            &json!({}),
            false,
            &place.client_file("restore-original.json"),
        );
        assert_eq!(backup_held(&place), Some(Hold::OldPoints));
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A hold as 2.0.0-rc.13 and earlier wrote it: its words, with no id beside them.
    fn old_words(hold: Hold) -> &'static str {
        OLD_HOLD_WORDS.iter().find(|(h, _)| *h == hold).unwrap().1
    }

    #[test]
    fn setups_restore_finished_after_an_upgrade_backs_up_at_once() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-finished");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!("#!/bin/sh\ntouch {}/ran\n", root.display()),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let settings = json!({"folders": [root.display().to_string()]});
        write(&place.client_file("settings.json"), &settings).unwrap();
        // Held by an earlier version, which kept no note of what it said before; setup's
        // restore then runs again to finish it. Today's scheduled backup is done, so only
        // the backup at once can run.
        let today = super::super::local_now().0;
        let held = json!({"state": "failed", "message": old_words(Hold::SetupRestore), "last_success": {"at": 5}, "last_scheduled_day": today});
        write(&place.client_file("status.json"), &held).unwrap();
        write(&place.client_file("restore-original.json"), &json!({})).unwrap();
        let mark = json!({"state": "running", "original": true, "at": super::super::now()});
        write(&place.client_file("restore.json"), &mark).unwrap();
        tick_when_free(&place.for_nest(""));
        // What comes back once the restore ends is what the card said before setup's
        // hold, never the hold's failure.
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["message"], RESTORE_AT_WORK);
        assert_eq!(status["before_hold"]["message"], "Backup completed.");
        // Finished: a backup runs at once.
        let mut state = json!({"state": "running", "original": true});
        completed(
            &place,
            &mut state,
            &json!({}),
            true,
            &place.client_file("restore-original.json"),
        );
        write(&place.client_file("restore.json"), &state).unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(root.join("ran").exists());
        // A later restore from a second nest holds the backups too, and its end starts none:
        // the scheduled one runs at its time.
        std::fs::remove_file(root.join("ran")).unwrap();
        let backed_up = json!({"state": "completed", "message": "Backup completed.", "last_scheduled_day": today});
        write(&place.client_file("status.json"), &backed_up).unwrap();
        let second = place.for_nest("n2");
        std::fs::create_dir_all(second.client()).unwrap();
        write(&second.pairing_file(), &json!({})).unwrap();
        let mark = json!({"state": "running", "at": super::super::now()});
        write(&second.client_file("restore.json"), &mark).unwrap();
        tick_when_free(&place.for_nest(""));
        assert_eq!(
            read(&place.client_file("status.json"))["message"],
            RESTORE_AT_WORK
        );
        write(
            &second.client_file("restore.json"),
            &json!({"state": "completed"}),
        )
        .unwrap();
        tick_when_free(&place.for_nest(""));
        assert!(!root.join("ran").exists());
        assert_eq!(
            read(&place.client_file("status.json"))["message"],
            "Backup completed."
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn setups_restore_that_stops_says_only_setup_finishes_it() {
        let (root, place, _) = paired_place("original-stops");
        for (original, words) in [(true, FINISH_IN_SETUP), (false, "into a new folder")] {
            let request = json!({"snapshot": "", "original": original});
            write(&place.client_file("restore-request.json"), &request).unwrap();
            when_free(&place, "restore.lock");
            restore(&place).unwrap();
            let result = read(&place.client_file("restore.json"));
            assert_eq!(result["state"], "failed");
            assert!(
                result["message"].as_str().unwrap().contains(words),
                "{result}"
            );
        }
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn the_end_of_the_hold_backs_up_only_where_the_schedule_would() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("hold-ends");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!("#!/bin/sh\ntouch {}/ran\n", root.display()),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        // A nest set to "Off", and one with no folders chosen: no backup, and no failure.
        for settings in [
            json!({"folders": [root.display().to_string()], "time": "off"}),
            json!({}),
        ] {
            write(&place.client_file("settings.json"), &settings).unwrap();
            let held = json!({"state": "failed", "message": old_words(Hold::SetupRestore), "last_success": {"at": 5}});
            write(&place.client_file("status.json"), &held).unwrap();
            tick_when_free(&place.for_nest(""));
            assert!(!root.join("ran").exists());
            assert_eq!(
                read(&place.client_file("status.json")),
                json!({"last_success": {"at": 5}, "state": "completed", "message": "Backup completed."})
            );
            // One with no backup yet says so.
            write(
                &place.client_file("status.json"),
                &json!({"state": "failed", "message": old_words(Hold::SetupRestore)}),
            )
            .unwrap();
            tick_when_free(&place.for_nest(""));
            assert_eq!(read(&place.client_file("status.json")), json!({}));
            // A backup that failed before the hold still says so once the hold ends.
            let full = json!({"state": "failed", "message": "The nest is full.", "error_kind": "storage_full", "last_success": {"at": 5}});
            write(&place.client_file("status.json"), &full).unwrap();
            write(&place.client_file("restore-original.json"), &json!({})).unwrap();
            tick_when_free(&place.for_nest(""));
            assert_eq!(
                read(&place.client_file("status.json"))["message"],
                SETUP_RESTORE_UNFINISHED
            );
            std::fs::remove_file(place.client_file("restore-original.json")).unwrap();
            tick_when_free(&place.for_nest(""));
            assert_eq!(read(&place.client_file("status.json")), full);
        }
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn no_backup_goes_to_a_nest_at_this_server_s_own_address() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, invite) = paired_place("backup-self");
        // A backup that reaches restic ends at once (a refused key), never waiting to retry.
        let restic = format!(
            "echo restic 0.18.0\necho \"$@\" >> {}/args\ncase \"$*\" in *backup*) exit 12;; esac",
            root.display()
        );
        for (tool, script) in [
            ("no-restic", restic),
            ("no-tailscale", format!("echo {}", invite.address)),
        ] {
            std::fs::write(root.join(tool), format!("#!/bin/sh\n{script}\n")).unwrap();
            std::fs::set_permissions(root.join(tool), std::fs::Permissions::from_mode(0o755))
                .unwrap();
        }
        let folder = root.join("photos");
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(folder.join("a.jpg"), "a photo").unwrap();
        write(
            &place.client_file("settings.json"),
            &json!({"time": "02:00", "folders": [folder]}),
        )
        .unwrap();
        backup_now(&place).unwrap();
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "failed");
        assert_eq!(status["message"], AT_THIS_SERVER);
        assert!(!std::fs::read_to_string(root.join("args"))
            .unwrap()
            .contains("backup"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_into_place_cut_off_writes_its_files_again() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-again");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho \"$@\" > {}/args\n",
                root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        // Photos is empty but for lost+found and an empty folder, as on a new disk; Documents
        // is on a drive that survived.
        let photos = root.join("photos");
        let documents = root.join("documents");
        std::fs::create_dir_all(photos.join("lost+found")).unwrap();
        std::fs::create_dir_all(photos.join("2026")).unwrap();
        std::fs::create_dir_all(&documents).unwrap();
        std::fs::write(documents.join("newer.txt"), "saved after the backup").unwrap();
        let paths = json!([
            photos.display().to_string(),
            documents.display().to_string()
        ]);
        let request = json!({"snapshot": "ab12", "paths": paths, "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        let args = || std::fs::read_to_string(root.join("args")).unwrap();
        // The first try is cut off.
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho \"$@\" >> {}/args\nexit 1\n",
                root.display()
            ),
        )
        .unwrap();
        when_free(&place, "restore.lock");
        restore(&place).unwrap();
        assert!(args().contains("--overwrite never"));
        assert!(!args().contains("if-changed"));
        // A restore from the dashboard in between does not make the next try forget it.
        write(
            &place.client_file("restore.json"),
            &json!({"state": "completed"}),
        )
        .unwrap();
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho \"$@\" >> {}/args\n",
                root.display()
            ),
        )
        .unwrap();
        std::fs::remove_file(root.join("args")).unwrap();
        when_free(&place, "restore.lock");
        restore(&place).unwrap();
        let tried = args();
        let line = |overwrite: &str| {
            tried
                .lines()
                .find(|l| l.contains(overwrite))
                .unwrap()
                .to_string()
        };
        assert!(line("if-changed").contains("photos") && !line("if-changed").contains("documents"));
        assert!(line("never").contains("documents") && !line("never").contains("photos"));
        let ended = read(&place.client_file("restore.json"));
        assert_eq!(ended["state"], "completed");
        assert!(ended["message"].as_str().unwrap().contains("written again"));
        assert!(!place.client_file("restore-original.json").exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A program that was in a folder on a drive that survived, before setup's restore
    /// into place, keeps its mode: only what the restore wrote is made plain.
    #[test]
    fn a_restore_into_place_leaves_the_files_that_were_there_as_they_were() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-theirs-kept");
        let documents = root.join("documents");
        std::fs::create_dir_all(&documents).unwrap();
        let tool = documents.join("tool");
        std::fs::write(&tool, "").unwrap();
        std::fs::set_permissions(&tool, std::fs::Permissions::from_mode(0o4755)).unwrap();
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\ncase \"$*\" in *restore*) touch {d}/restored && chmod 4755 {d}/restored;; esac\n",
                d = documents.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let request = json!({"snapshot": "ab12", "paths": [documents], "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        restore(&place).unwrap();
        assert_eq!(
            read(&place.client_file("restore.json"))["state"],
            "completed"
        );
        let mode = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o7777;
        assert_eq!(mode(&tool), 0o4755);
        assert_eq!(mode(&documents.join("restored")), 0o755);
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A folder the cut-off try was filling, where something changed after that try: the
    /// next try writes nothing over it, and says that a file there may be may be incomplete.
    #[test]
    fn a_restore_tried_again_never_writes_over_files_put_there_since() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-again-owner");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho \"$@\" >> {}/args\nexit 1\n",
                root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let (photos, music) = (root.join("photos"), root.join("music"));
        std::fs::create_dir_all(&photos).unwrap();
        std::fs::create_dir_all(&music).unwrap();
        let paths = json!([photos.display().to_string(), music.display().to_string()]);
        let request = json!({"snapshot": "ab12", "paths": paths, "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        when_free(&place, "restore.lock");
        restore(&place).unwrap();
        // Ten minutes later the owner puts a photo of their own in the folder.
        let unfinished = place.client_file("restore-original.json");
        let mut mark = read(&unfinished);
        mark["seen"] = json!(super::super::now() - 600);
        write(&unfinished, &mark).unwrap();
        std::fs::write(photos.join("mine.jpg"), "the owner's").unwrap();
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho \"$@\" >> {}/args\n",
                root.display()
            ),
        )
        .unwrap();
        std::fs::remove_file(root.join("args")).unwrap();
        when_free(&place, "restore.lock");
        restore(&place).unwrap();
        let tried = std::fs::read_to_string(root.join("args")).unwrap();
        let line = |overwrite: &str| {
            tried
                .lines()
                .find(|l| l.contains(overwrite))
                .map(str::to_string)
        };
        assert!(
            line("never").unwrap().contains(&*photos.to_string_lossy()),
            "{tried}"
        );
        assert!(
            line("if-changed")
                .unwrap()
                .contains(&*music.to_string_lossy()),
            "{tried}"
        );
        assert!(
            !line("if-changed")
                .unwrap()
                .contains(&*photos.to_string_lossy()),
            "{tried}"
        );
        let message = read(&place.client_file("restore.json"))["message"]
            .as_str()
            .unwrap()
            .to_string();
        assert!(
            message.contains(&format!("overwritten: {}.", photos.display())),
            "{message}"
        );
        assert!(message.contains("may be incomplete"), "{message}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_tried_again_without_the_drive_it_was_writing_restores_the_others() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-late-drive");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho \"$@\" >> {}/args\n",
                root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let late = "/home/an-old-user-not-here/Album";
        let photos = root.join("photos");
        std::fs::create_dir_all(&photos).unwrap();
        let photos = photos.display().to_string();
        let unfinished = place.client_file("restore-original.json");
        write(&unfinished, &json!({"filled": [late, photos]})).unwrap();
        let request = json!({"snapshot": "ab12", "paths": [late, photos], "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        restore(&place).unwrap();
        assert!(std::fs::read_to_string(root.join("args"))
            .unwrap()
            .contains(&photos));
        let ended = read(&place.client_file("restore.json"));
        assert_eq!(ended["state"], "completed");
        assert_eq!(ended["left_out"], json!([late]));
        let message = ended["message"].as_str().unwrap();
        assert!(
            message.contains(&format!(
                "stopped half way while it was restoring these folders: {late}"
            )),
            "{message}"
        );
        assert!(!unfinished.exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    /// Setup's restore into the folders' own places on a smaller disk: a folder whose files
    /// do not fit on its drive (with room to spare) is left out and named, the others go
    /// back. What a cut-off try already wrote counts as there, so a retry fits as well.
    #[test]
    fn a_restore_into_place_leaves_out_a_folder_that_does_not_fit() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-room");
        let (photos, docs) = (root.join("photos"), root.join("docs"));
        std::fs::create_dir_all(&photos).unwrap();
        std::fs::create_dir_all(&docs).unwrap();
        let node = |path: &Path, size: u64| {
            format!(
                "{{\"struct_type\":\"node\",\"type\":\"file\",\"path\":\"{}\",\"size\":{size}}}",
                path.display()
            )
        };
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\ncase \"$*\" in\n*ls\\ --json*) echo '{}'; echo '{}';;\n*restore*) echo \"$@\" >> {}/args;;\nesac\n",
                node(&photos.join("big.mov"), 1 << 60),
                node(&docs.join("a.txt"), 10),
                root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let paths = json!([photos.display().to_string(), docs.display().to_string()]);
        let request = json!({"snapshot": "ab12", "paths": paths, "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        restore(&place).unwrap();
        let args = std::fs::read_to_string(root.join("args")).unwrap();
        assert!(args.contains(&*docs.to_string_lossy()), "{args}");
        assert!(!args.contains(&*photos.to_string_lossy()), "{args}");
        let ended = read(&place.client_file("restore.json"));
        assert_eq!(ended["state"], "completed");
        assert_eq!(ended["left_out"], json!([photos.display().to_string()]));
        // It stays chosen for the backups, or it would go unbacked with no word of it.
        assert_eq!(
            read(&place.client_file("settings.json"))["folders"],
            paths,
            "a folder left out was dropped from the backups"
        );
        let message = ended["message"].as_str().unwrap();
        assert!(
            message.contains("doesn't have enough free space"),
            "{message}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_into_place_with_every_folder_left_out_restores_nothing() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-none-here");
        let restic = root.join("no-restic");
        let script = format!("#!/bin/sh\necho \"$@\" >> {}/args\n", root.display());
        std::fs::write(&restic, script).unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        // Never the whole backup into "/": only its folders were asked for.
        let gone = "/home/an-old-user-not-here/Documents";
        let request = json!({"snapshot": "ab12", "paths": [gone], "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        restore(&place).unwrap();
        assert!(!root.join("args").exists());
        let ended = read(&place.client_file("restore.json"));
        assert_eq!(ended["state"], "completed");
        assert_eq!(ended["left_out"], json!([gone]));
        let message = ended["message"].as_str().unwrap();
        assert!(message.starts_with("Nothing was restored."), "{message}");
        assert!(message.contains(gone), "{message}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_point_naming_no_folder_puts_nothing_back_in_place() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-no-folder");
        let restic = root.join("no-restic");
        let script = format!("#!/bin/sh\necho \"$@\" >> {}/args\n", root.display());
        std::fs::write(&restic, script).unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        // Never the whole backup into "/": a restore point names its folders.
        let request = json!({"snapshot": "ab12", "paths": [], "original": true});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        restore(&place).unwrap();
        assert!(!root.join("args").exists());
        let ended = read(&place.client_file("restore.json"));
        assert!(ended["message"]
            .as_str()
            .unwrap()
            .starts_with("Nothing was restored."));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_of_everything_runs_restic_once_for_the_whole_backup() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-all");
        let restic = root.join("no-restic");
        // Its listing says the backup's one file is `size` bytes.
        let fake = |size: u64| {
            std::fs::write(
                &restic,
                format!(
                    "#!/bin/sh\necho \"$@\" >> {}/args\ncase \"$*\" in *ls\\ --json*) echo '{{\"struct_type\":\"node\",\"type\":\"file\",\"size\":{size}}}';; esac\n",
                    root.display()
                ),
            )
            .unwrap();
            std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        };
        fake(1);
        // The dashboard names no folders when every one is ticked.
        let into = root.join("restored").display().to_string();
        let request = json!({"snapshot": "ab12", "target": into, "paths": []});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        when_free(&place, "restore.lock");
        restore(&place).unwrap();
        // The person who asked opens it without sudo.
        let mode = std::fs::metadata(root.join("restored"))
            .unwrap()
            .permissions()
            .mode();
        assert_eq!(mode & 0o777, 0o755);
        let args = std::fs::read_to_string(root.join("args")).unwrap();
        let restores: Vec<&str> = args
            .lines()
            .filter(|l| l.contains("restore ab12"))
            .collect();
        assert_eq!(restores.len(), 1, "{args}");
        assert!(restores[0].contains("--overwrite never") && !restores[0].contains("--include"));
        // restic counts the folders it makes as files: no count of files is said.
        assert!(read(&place.client_file("restore.json"))
            .get("files")
            .is_none());
        // It counts as a restore test of this nest.
        assert_eq!(
            read(&place.client_file("restore-tested.json"))["state"],
            "completed"
        );
        // A backup bigger than the room on the folder's drive is never started.
        std::fs::remove_dir_all(root.join("restored")).unwrap();
        std::fs::remove_file(root.join("args")).unwrap();
        fake(1 << 60);
        when_free(&place, "restore.lock");
        restore(&place).unwrap();
        let ended = read(&place.client_file("restore.json"));
        assert!(ended["message"]
            .as_str()
            .unwrap()
            .contains("Choose a folder on a drive with more free space"));
        assert!(!std::fs::read_to_string(root.join("args"))
            .unwrap()
            .contains("restore ab12"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_never_leaves_a_program_that_runs_as_its_owner() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-setuid");
        let into = root.join("restored");
        // A program outside, reached through a link the backup holds, keeps its mode.
        let outside = root.join("outside");
        std::fs::write(&outside, "").unwrap();
        std::fs::set_permissions(&outside, std::fs::Permissions::from_mode(0o4755)).unwrap();
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\ncase \"$*\" in *restore*) mkdir -p {into}/home/bin && touch {into}/home/bin/run && chmod 6750 {into}/home/bin/run && ln -s {outside} {into}/home/link; exit 1;; esac\n",
                into = into.display(),
                outside = outside.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let request = json!({"snapshot": "ab12", "target": into, "paths": ["/home"]});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        // restic stops part-way: the files it wrote are still made plain.
        restore(&place).unwrap();
        assert_eq!(read(&place.client_file("restore.json"))["state"], "failed");
        let mode = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o7777;
        assert_eq!(mode(&into.join("home/bin/run")), 0o750);
        assert_eq!(mode(&outside), 0o4755);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restores_progress_is_read_from_restics_lines() {
        let status = json!({"message_type": "status", "percent_done": 0.25, "total_files": 5, "total_bytes": 400, "bytes_restored": 100});
        assert_eq!(
            restore_progress(&status, 1, 2),
            Some(
                json!({"percent": 0.25, "bytes_done": 100, "total_bytes": 400, "part": 1, "parts": 2})
            )
        );
        // Never above the whole.
        let more = json!({"message_type": "summary", "total_bytes": 400, "bytes_restored": 500});
        let whole = restore_progress(&more, 1, 1).unwrap();
        assert_eq!(whole["percent"], 1.0);
        assert_eq!(whole["bytes_done"], 400);
        // Nothing restored yet, every file there already, or a line that is no progress.
        for said in [
            json!({"message_type": "status", "percent_done": 0, "total_bytes": 400}),
            json!({"message_type": "summary", "files_skipped": 4, "bytes_skipped": 400}),
            Value::Null,
        ] {
            assert_eq!(restore_progress(&said, 1, 1), None, "{said}");
        }
    }

    #[test]
    fn a_restores_progress_is_written_now_and_then_and_when_all_is_there() {
        let at = |done: u64| json!({"bytes_done": done, "total_bytes": 400});
        let soon = PROGRESS_EVERY / 2;
        assert!(!worth_showing(&Value::Null, &at(100), soon));
        assert!(worth_showing(&Value::Null, &at(100), PROGRESS_EVERY));
        assert!(!worth_showing(&at(100), &at(100), PROGRESS_EVERY));
        assert!(worth_showing(&at(100), &at(400), soon));
        assert!(!worth_showing(&at(400), &at(400), soon));
    }

    /// The page reads the progress while restic is at work, and none once it has ended.
    #[test]
    fn a_restore_at_work_shows_how_far_it_is() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("restore-progress");
        let restic = root.join("no-restic");
        // restic waits until the page's file holds the progress (ten seconds at most).
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\n[ \"$1\" = ls ] && exit 0\necho '{{\"message_type\":\"summary\",\"total_bytes\":400,\"bytes_restored\":400}}'\nfor i in $(seq 100); do grep -q bytes_done '{shown}' && break; sleep 0.1; done\ncp '{shown}' '{root}/seen'\n",
                shown = place.client_file("restore.json").display(),
                root = root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let request = json!({"snapshot": "ab12", "target": root.join("restored"), "paths": []});
        write(&place.client_file("restore-request.json"), &request).unwrap();
        restore(&place).unwrap();
        let seen = read(&root.join("seen"));
        assert_eq!(seen["state"], "running", "{seen}");
        assert_eq!(
            seen["progress"],
            json!({"percent": 1.0, "bytes_done": 400, "total_bytes": 400, "part": 1, "parts": 1})
        );
        let ended = read(&place.client_file("restore.json"));
        assert_eq!(ended["state"], "completed", "{ended}");
        assert!(ended["progress"].is_null(), "{ended}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_has_no_time_limit() {
        let source = include_str!("client.rs");
        let body = &source[source.find("fn restore_into(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        assert!(body.contains("restic.stream(&args, Duration::MAX,"));
    }

    #[test]
    fn a_try_says_it_connects_until_restic_looks_at_the_files() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, invite) = paired_place("connecting");
        let restic = root.join("no-restic");
        let status = place.client_file("status.json");
        std::fs::write(
            &restic,
            format!(
                "#!/bin/sh\ncase \"$*\" in\n*version*) echo 'restic 0.18.1 compiled with go1.24';;\n*backup\\ --json*) cp '{}' '{}/seen'; echo '{{\"message_type\":\"summary\",\"snapshot_id\":\"abc123\"}}';;\n*snapshots*) echo '[{{\"id\":\"abc123\"}}]';;\nesac\n",
                status.display(),
                root.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let settings = json!({"folders": [root.display().to_string()]});
        Backup::new(&place, invite, settings, json!({}), lock)
            .run(Why::Asked)
            .unwrap();
        let seen: Value =
            serde_json::from_str(&std::fs::read_to_string(root.join("seen")).unwrap()).unwrap();
        assert_eq!(seen["message"], "Connecting to the nest.");
        assert_eq!(read(&status)["state"], "completed");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_completed_backup_says_what_was_sent_only_when_it_is_known() {
        assert_eq!(
            completed_words(Some(3_200_000_000)),
            format!(
                "Backup completed. New data sent: {}.",
                super::super::size_words(3_200_000_000)
            )
        );
        assert_eq!(completed_words(None), "Backup completed.");
    }

    #[test]
    fn a_backup_with_files_skipped_still_counts_as_a_backup() {
        let (root, place, invite) = paired_place("skipped");
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let ended = Ended {
            kind: Kind::DoneWithUnreadable,
            snapshot: "abc123".into(),
            reason: String::new(),
            unreadable: vec!["/srv/Downloads/part.tmp".into()],
            unreadable_count: 1,
            data_sent: Some(10),
            files_new: 1,
            total_files: 0,
        };
        let failed_before =
            json!({"last_error": "rest:http://nest-k3x9q2:***@100.101.102.103:8765/ unreachable"});
        Backup::new(&place, invite, json!({}), failed_before, lock)
            .saved(&ended)
            .unwrap();
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "completed_unreadable");
        assert_eq!(status["last_error"], Value::Null);
        assert_eq!(status["last_success"]["snapshot"], "abc123");
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A backup that did not fit asks the slot's use again, so the meter beside "The nest
    /// is full" is never the last success's figure, and says it is at least that much.
    #[test]
    fn a_full_slot_measures_its_use_again_and_says_at_least() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, invite) = paired_place("full-usage");
        let restic = root.join("no-restic");
        std::fs::write(
            &restic,
            "#!/bin/sh\ncase \"$*\" in *stats*) echo '{\"total_size\": 470000000000}';; esac\n",
        )
        .unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let before = json!({"usage": usage_value(100_000_000_000, 500)});
        let full = Ended::stopped(Kind::StorageFull, "507 Insufficient Storage".into());
        Backup::new(&place, invite, json!({}), before, lock)
            .failed_with(&full)
            .unwrap();
        let usage = read(&place.client_file("status.json"))["usage"].clone();
        assert_eq!(usage["percent"], 94.0);
        assert_eq!(usage["full"], true);
        assert_eq!(usage["at_least"], true);
        // What this home can measure leaves out room the nest's disk takes besides: it is
        // said to be nearly full from 90% on.
        assert_eq!(usage["nearly_full"], true);
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A backup in which most files could not be read is saved at the nest, but is no
    /// backup to count on: it is said as a failure, and "Last successful backup" stays.
    #[test]
    fn a_backup_that_could_not_read_most_files_is_not_a_success() {
        let (root, place, invite) = paired_place("mostly-unreadable");
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let ended = Ended {
            kind: Kind::DoneWithUnreadable,
            snapshot: "abc123".into(),
            reason: String::new(),
            unreadable: vec!["/srv/photos/a.jpg".into()],
            unreadable_count: 500,
            data_sent: Some(10),
            files_new: 1,
            total_files: 100,
        };
        let before = json!({"last_success": {"at": 5, "snapshot": "good1"}});
        Backup::new(&place, invite, json!({}), before, lock)
            .saved(&ended)
            .unwrap();
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "failed");
        assert_eq!(status["error_kind"], "unreadable");
        assert_eq!(status["last_success"]["snapshot"], "good1");
        assert!(
            status["message"].as_str().unwrap().contains("500 of 600"),
            "{status}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    /// What the apps need to come back (the password lists, the apps' settings, Immich's
    /// and Nextcloud's database copies) always goes to the nest, also with no folder
    /// chosen; a copy kept inside a chosen folder is not named twice.
    #[test]
    fn what_the_apps_need_is_always_backed_up() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("always");
        let restic = root.join("no-restic");
        let script = format!("#!/bin/sh\ncase \"$*\" in *version*) echo 'restic 0.18.1';; *backup*) echo \"$@\" >> {}/args; exit 12;; esac\n", root.display());
        std::fs::write(&restic, script).unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        for (folder, file) in [
            ("backups/immich-database", "immich-1.sql"),
            ("backups/password-lists", "list"),
        ] {
            std::fs::create_dir_all(root.join(folder)).unwrap();
            std::fs::write(root.join(folder).join(file), "x").unwrap();
        }
        std::fs::create_dir_all(root.join("backups/nextcloud-nightly")).unwrap(); // empty: left out
        write(
            &place.client_file("settings.json"),
            &json!({"folders": [], "time": "02:00"}),
        )
        .unwrap();
        backup_now(&place).unwrap();
        let args = std::fs::read_to_string(root.join("args")).unwrap();
        assert!(
            args.contains(&*root.join("backups/immich-database").to_string_lossy()),
            "{args}"
        );
        assert!(
            args.contains(&*root.join("backups/password-lists").to_string_lossy()),
            "{args}"
        );
        assert!(!args.contains("nextcloud-nightly"), "{args}");
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["always_included"][0]["bytes"], 1);
        // Chosen as a folder already: named once.
        std::fs::remove_file(root.join("args")).unwrap();
        let backups = root.join("backups").display().to_string();
        write(
            &place.client_file("settings.json"),
            &json!({"folders": [backups], "time": "02:00"}),
        )
        .unwrap();
        when_free(&place, "backup.lock");
        backup_now(&place).unwrap();
        let args = std::fs::read_to_string(root.join("args")).unwrap();
        assert!(!args.contains("immich-database"), "{args}");
        let _ = std::fs::remove_dir_all(&root);
    }

    /// A slot too small for everything: once the backup with the chosen folders did not
    /// fit, what the apps need is saved separately, and the page says so. The next backup
    /// sends that first, and says outright when not even that fits.
    #[test]
    fn a_full_slot_still_takes_what_the_apps_need() {
        use std::os::unix::fs::PermissionsExt;
        let (root, place, _) = paired_place("always-first");
        let photos = root.join("photos");
        std::fs::create_dir_all(&photos).unwrap();
        std::fs::write(photos.join("a.jpg"), "a photo").unwrap();
        std::fs::create_dir_all(root.join("backups/immich-database")).unwrap();
        std::fs::write(root.join("backups/immich-database/immich-1.sql"), "x").unwrap();
        let restic = root.join("no-restic");
        let script = format!(
            "#!/bin/sh\nfull() {{ echo 'Fatal: 507 Insufficient Storage (507)' >&2; exit 1; }}\ncase \"$*\" in\n*version*) echo 'restic 0.18.1';;\n*backup*{photos}*) echo everything >> {root}/order; full;;\n*backup*) echo apps >> {root}/order; [ -e {root}/no-room ] && full; echo '{{\"message_type\":\"summary\",\"snapshot_id\":\"s1\"}}';;\n*snapshots*) echo '[{{\"id\":\"s1\"}}]';;\nesac\n",
            photos = photos.display(),
            root = root.display()
        );
        std::fs::write(&restic, script).unwrap();
        std::fs::set_permissions(&restic, std::fs::Permissions::from_mode(0o755)).unwrap();
        // The photos are Immich's own folder, which nobody had to add.
        let place = with_app_folders(&root, place);
        write(
            &place.client_file("settings.json"),
            &json!({"folders": [], "time": "02:00"}),
        )
        .unwrap();
        backup_now(&place).unwrap();
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["error_kind"], "storage_full");
        let said = status["message"].as_str().unwrap();
        assert!(
            said.contains(
                "Your photos were not saved this time. Ask Grandma's house for a bigger space."
            ),
            "{said}"
        );
        assert_eq!(status["always_saved"]["snapshot"], "s1");
        assert!(
            status["message"]
                .as_str()
                .unwrap()
                .contains("saved separately"),
            "{status}"
        );
        let order = || std::fs::read_to_string(root.join("order")).unwrap();
        assert_eq!(order(), "everything\napps\n");
        // The next backup: what the apps need goes first, and once.
        std::fs::remove_file(root.join("order")).unwrap();
        when_free(&place, "backup.lock");
        backup_now(&place).unwrap();
        assert_eq!(order(), "apps\neverything\n");
        let said = read(&place.client_file("status.json"))["message"].to_string();
        assert!(said.contains("saved separately"), "{said}");
        // Not even that fits: said, and the rest is not tried.
        std::fs::remove_file(root.join("order")).unwrap();
        std::fs::write(root.join("no-room"), "").unwrap();
        when_free(&place, "backup.lock");
        backup_now(&place).unwrap();
        assert_eq!(order(), "apps\n");
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["error_kind"], "storage_full");
        let said = status["message"].as_str().unwrap();
        assert!(said.contains("could not be saved this time"), "{said}");
        assert!(!said.contains("saved separately"), "{said}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn back_up_now_waits_for_a_restore() {
        let (root, place, _) = paired_place("busy");
        write(
            &place.client_file("restore.json"),
            &json!({"state": "running", "at": super::super::now()}),
        )
        .unwrap();
        let refused = backup_now(&place).unwrap_err().to_string();
        assert!(refused.starts_with("A restore is running"), "{refused}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_at_work_says_the_backups_wait_for_it() {
        let (root, place, invite) = paired_place("restore-holds");
        let before = json!({"state": "completed", "message": "Backed up. 1.2 GB new.", "last_success": {"at": 5}});
        write(&place.client_file("status.json"), &before).unwrap();
        let mark = json!({"state": "running", "at": super::super::now()});
        write(&place.client_file("restore.json"), &mark).unwrap();
        tick_when_free(&place.for_nest(""));
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "waiting_retry");
        assert_eq!(status["message"], RESTORE_AT_WORK);
        assert_eq!(status_shown(&place), status);
        // The restore done, the card says again what it said before, also before the tick.
        write(
            &place.client_file("restore.json"),
            &json!({"state": "completed"}),
        )
        .unwrap();
        assert_eq!(status_shown(&place), before);
        // Or why the backups wait now.
        let held = json!({"at": 5, "old_points": "held"});
        write(&place.client_file("pairing.json"), &held).unwrap();
        assert_eq!(status_shown(&place)["message"], OLD_POINTS_HELD);
        std::fs::remove_file(place.client_file("pairing.json")).unwrap();
        std::fs::remove_file(place.client_file("restore.json")).unwrap();
        tick_when_free(&place.for_nest(""));
        assert_eq!(read(&place.client_file("status.json")), before);
        // "Back up now" pressed between the restore's end and the next tick keeps its own
        // words once that tick comes.
        write(&place.client_file("restore.json"), &mark).unwrap();
        tick_when_free(&place.for_nest(""));
        std::fs::remove_file(place.client_file("restore.json")).unwrap();
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let status = read(&place.client_file("status.json"));
        let mut backup = Backup::new(&place, invite, json!({}), status, lock);
        backup.say("failed", "The nest is full.").unwrap();
        drop(backup);
        tick_when_free(&place.for_nest(""));
        assert_eq!(
            read(&place.client_file("status.json"))["message"],
            "The nest is full."
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_started_during_the_wait_holds_the_next_try() {
        let (root, place, invite) = paired_place("held-retry");
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let ended = Ended {
            kind: Kind::Network,
            snapshot: String::new(),
            reason: "no route".into(),
            unreadable: vec![],
            unreadable_count: 0,
            data_sent: None,
            files_new: 0,
            total_files: 0,
        };
        let mark = json!({"state": "running", "at": super::super::now()});
        write(&place.client_file("restore.json"), &mark).unwrap();
        // "Back up now" ends the wait at once.
        write(&place.client_file("run-now"), &json!({})).unwrap();
        let mut backup = Backup::new(&place, invite, json!({}), json!({}), lock);
        assert!(!backup.try_again(&ended).unwrap());
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "waiting_retry");
        assert_eq!(status["message"], RESTORE_AT_WORK);
        // Setup's restore into the folders' places left unfinished holds the try as well.
        // Only setup finishes it, so the next tick says it as a failure, which reaches
        // Needs attention and the phone, not as a wait that ends by itself.
        std::fs::remove_file(place.client_file("restore.json")).unwrap();
        write(&place.client_file("restore-original.json"), &json!({})).unwrap();
        write(&place.client_file("run-now"), &json!({})).unwrap();
        assert!(!backup.try_again(&ended).unwrap());
        drop(backup);
        tick_when_free(&place.for_nest(""));
        let status = read(&place.client_file("status.json"));
        assert_eq!(status["state"], "failed");
        assert_eq!(status["message"], SETUP_RESTORE_UNFINISHED);
        let _ = std::fs::remove_dir_all(&root);
    }

    fn today() -> (String, u32) {
        ("2026-11-30".to_string(), 3 * 60)
    }

    #[test]
    fn backups_are_due_when_asked_retried_or_scheduled() {
        let settings = json!({"folders": ["/srv/share/Photos"], "time": "02:00"});
        let none = json!({"last_scheduled_day": "2026-11-30"});
        assert_eq!(
            due(&settings, &none, &today(), 1000, true, false),
            Some(Why::Asked)
        );
        assert_eq!(due(&settings, &none, &today(), 1000, false, false), None);
        let yesterday = json!({"last_scheduled_day": "2026-11-29"});
        assert_eq!(
            due(&settings, &yesterday, &today(), 1000, false, false),
            Some(Why::Scheduled)
        );
        let waiting = json!({"state": "waiting_retry", "next_retry_at": 900, "last_scheduled_day": "2026-11-30"});
        assert_eq!(
            due(&settings, &waiting, &today(), 1000, false, false),
            Some(Why::Retry)
        );
        assert_eq!(due(&settings, &waiting, &today(), 800, false, false), None);
        // No folders chosen: nothing is scheduled. "off": only when asked.
        assert_eq!(
            due(
                &json!({"time": "02:00"}),
                &yesterday,
                &today(),
                1000,
                false,
                false
            ),
            None
        );
        // ... unless what the apps need is there: it is always backed up.
        assert_eq!(
            due(
                &json!({"time": "02:00"}),
                &yesterday,
                &today(),
                1000,
                false,
                true
            ),
            Some(Why::Scheduled)
        );
        assert_eq!(
            due(
                &json!({"folders": ["/a"], "time": "off"}),
                &yesterday,
                &today(),
                1000,
                false,
                false
            ),
            None
        );
    }

    #[test]
    fn a_restore_cut_off_never_holds_the_backups_up() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nest-restore-{}", std::process::id()));
        let place =
            Place::from_settings(&json!({"data_mount": root.display().to_string()})).unwrap();
        std::fs::create_dir_all(place.client()).unwrap();
        let mark = place.client_file("restore.json");
        let old = super::super::now() - 3600;
        // Cut off an hour ago, its lock free: it is not at work, and is said as stopped.
        write(&mark, &json!({"state": "running", "started_at": old})).unwrap();
        when_free(&place, "restore.lock");
        assert!(!restore_at_work(&place));
        assert_eq!(read(&mark)["state"], "failed");
        assert_eq!(read(&mark)["message"], CUT_OFF);
        // Setup's own restore says that only setup finishes it.
        write(
            &mark,
            &json!({"state": "running", "started_at": old, "original": true}),
        )
        .unwrap();
        when_free(&place, "restore.lock");
        assert!(!restore_at_work(&place));
        assert!(read(&mark)["message"]
            .as_str()
            .unwrap()
            .ends_with(FINISH_IN_SETUP));
        // Its job holds the lock: at work, however long it has run.
        write(&mark, &json!({"state": "running", "started_at": old})).unwrap();
        let held = crate::testkit::lock_now(&place.client_file("restore.lock"));
        assert!(restore_at_work(&place));
        drop(held);
        // Just written by the page: its job may be starting.
        write(
            &mark,
            &json!({"state": "running", "at": super::super::now()}),
        )
        .unwrap();
        assert!(restore_at_work(&place));
        // A backup is at work only while its job holds the backup's lock.
        assert!(!backup_at_work(&place));
        let held = crate::testkit::lock_now(&place.client_file("backup.lock"));
        assert!(backup_at_work(&place));
        // Only waiting to try again: a restart may cut that wait off.
        write(
            &place.client_file("status.json"),
            &json!({"state": "waiting_retry"}),
        )
        .unwrap();
        assert!(!backup_at_work(&place));
        drop(held);
        assert!(!backup_at_work(&place));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_restore_from_one_nest_holds_the_backups_to_every_nest() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nest-restores-{}", std::process::id()));
        let place =
            Place::from_settings(&json!({"data_mount": root.display().to_string()})).unwrap();
        let second = place.for_nest("n2");
        std::fs::create_dir_all(place.client()).unwrap();
        std::fs::create_dir_all(place.private()).unwrap();
        write(&second.pairing_file(), &json!({})).unwrap();
        let mark = json!({"state": "running", "at": super::super::now()});
        write(&place.client_file("restore.json"), &mark).unwrap();
        assert!(!restore_at_work(&second));
        assert!(any_restore_at_work(&second));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_backup_cut_off_is_tried_again_at_once() {
        let was = json!({"state": "uploading", "last_success": {"at": 5}});
        let now = cut_off(was, 777);
        assert_eq!(now["state"], "waiting_retry");
        assert_eq!(now["next_retry_at"], 777);
        // And it never became a success.
        assert_eq!(now["last_success"]["at"], 5);
        assert_eq!(
            cut_off(json!({"state": "completed"}), 1)["state"],
            "completed"
        );
        // Cut off again and again (it never reached restic): counted, and it ends.
        let mut status = json!({"state": "scanning"});
        for _ in 0..20 {
            status = cut_off(status, 1);
            if status["state"] == "failed" {
                break;
            }
            status["state"] = json!("scanning");
        }
        assert_eq!(status["state"], "failed");
        assert_eq!(status["error_kind"], "gave_up");
    }

    #[test]
    fn a_backup_waiting_to_try_again_takes_a_new_invite() {
        let (root, place, invite) = paired_place("new-invite");
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let mut backup = Backup::new(
            &place,
            invite.clone(),
            json!({}),
            json!({"attempt": 3, "last_success": {"at": 5}}),
            lock,
        );
        let new = Invite {
            user: "nest-new111".into(),
            ..invite
        };
        common::atomic_json(&place.pairing_file(), &new.to_value()).unwrap();
        // "Back up now" ends the wait at once.
        write(&place.client_file("run-now"), &json!({})).unwrap();
        let lost = Ended {
            kind: Kind::Network,
            snapshot: String::new(),
            reason: "connection lost".into(),
            unreadable: vec![],
            unreadable_count: 0,
            data_sent: None,
            files_new: 0,
            total_files: 0,
        };
        assert!(backup.try_again(&lost).unwrap());
        assert_eq!(
            (backup.invite.clone(), backup.status["attempt"].clone()),
            (new, json!(0))
        );
        assert!(backup.status["last_success"].is_null());
        // "Stop backing up" during the wait, and another nest paired in the same place.
        std::fs::remove_dir_all(place.client()).unwrap();
        let _other = crate::testkit::lock_now(&place.client_file("backup.lock"));
        write(&place.client_file("run-now"), &json!({})).unwrap();
        assert!(!backup.try_again(&lost).unwrap());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_backup_waiting_to_try_again_keeps_its_history_when_the_nest_moves() {
        let (root, place, invite) = paired_place("nest-moved");
        let lock = crate::testkit::lock_now(&place.client_file("backup.lock"));
        let history = json!({"attempt": 3, "last_success": {"at": 5}, "last_scheduled_day": 9});
        let mut backup = Backup::new(&place, invite.clone(), json!({}), history, lock);
        let moved = Invite {
            address: "100.64.0.9".into(),
            quota_gb: 900,
            ..invite.clone()
        };
        common::atomic_json(&place.pairing_file(), &moved.to_value()).unwrap();
        write(&place.client_file("run-now"), &json!({})).unwrap();
        let lost = Ended {
            kind: Kind::Network,
            snapshot: String::new(),
            reason: "connection lost".into(),
            unreadable: vec![],
            unreadable_count: 0,
            data_sent: None,
            files_new: 0,
            total_files: 0,
        };
        assert!(backup.try_again(&lost).unwrap());
        assert_eq!(backup.invite, moved);
        assert_eq!(backup.status["last_success"]["at"], 5);
        assert_eq!(backup.status["last_scheduled_day"], 9);
        // The nest forgotten during the wait ends the backup.
        std::fs::remove_file(place.pairing_file()).unwrap();
        write(&place.client_file("run-now"), &json!({})).unwrap();
        assert!(!backup.try_again(&lost).unwrap());
        // A second nest forgotten (its folder goes, lock and all) and another family member
        // paired in its place: the backup of the old nest's folders ends instead of going
        // to them.
        let second = place.for_nest("n2");
        std::fs::create_dir_all(second.client()).unwrap();
        let lock = crate::testkit::lock_now(&second.client_file("backup.lock"));
        let other = Invite {
            user: "nest-other1".into(),
            ..invite.clone()
        };
        let mut backup = Backup::new(&second, invite, json!({}), json!({}), lock);
        std::fs::remove_dir_all(second.client()).unwrap();
        std::fs::create_dir_all(second.client()).unwrap();
        common::atomic_json(&second.pairing_file(), &other.to_value()).unwrap();
        write(&second.client_file("run-now"), &json!({})).unwrap();
        assert!(!backup.try_again(&lost).unwrap());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_backup_out_of_tries_is_said_as_failed_at_once() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nest-gave-up-{}", std::process::id()));
        let place =
            Place::from_settings(&json!({"data_mount": root.display().to_string()})).unwrap();
        std::fs::create_dir_all(place.client()).unwrap();
        let file = place.client_file("status.json");
        let last = RETRY_MINUTES.len() as u64;
        write(&file, &json!({"state": "uploading", "attempt": last})).unwrap();
        assert_eq!(status_now(&place, 1).unwrap()["state"], "failed");
        assert_eq!(read(&file)["state"], "failed");
        assert_eq!(read(&file)["error_kind"], "gave_up");
        // A status that was not cut off is left as it is.
        write(&file, &json!({"state": "completed"})).unwrap();
        assert_eq!(status_now(&place, 1).unwrap()["state"], "completed");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn retries_are_bounded() {
        assert_eq!(retry_wait(0), None);
        assert_eq!(retry_wait(1), Some(Duration::from_secs(120)));
        assert_eq!(
            retry_wait(RETRY_MINUTES.len()),
            Some(Duration::from_secs(3600))
        );
        assert_eq!(retry_wait(RETRY_MINUTES.len() + 1), None);
        assert!(RETRY_MINUTES.iter().sum::<u64>() <= 5 * 60);
    }

    #[test]
    fn the_slot_is_nearly_full_at_90_percent_of_what_this_home_measures() {
        assert_eq!(usage_value(89_000_000_000, 100)["nearly_full"], false);
        assert_eq!(usage_value(90_000_000_000, 100)["nearly_full"], true);
        assert_eq!(usage_value(95_000_000_000, 100)["percent"], 95.0);
        assert_eq!(usage_value(1, 0)["nearly_full"], false);
        // restic could not say: no size at all, never 0 % used.
        assert_eq!(
            usage_from_stats(0, r#"{"total_size": 5000000000}"#, 10)["percent"],
            50.0
        );
        assert_eq!(usage_from_stats(1, "", 10), Value::Null);
        assert_eq!(usage_from_stats(0, "{}", 10), Value::Null);
        assert_eq!(usage_from_stats(1, r#"{"total_size": 0}"#, 10), Value::Null);
    }

    #[test]
    fn restore_points_are_newest_first() {
        let listed = json!([
            {"id": "aa", "short_id": "a", "time": "2026-11-28T02:00:00Z", "paths": ["/x"], "hostname": "h"},
            {"id": "bb", "short_id": "b", "time": "2026-11-30T02:00:00Z", "paths": ["/x"], "hostname": "h"}]);
        let points = restore_points(&listed, None);
        assert_eq!(points[0]["id"], "bb");
        assert_eq!(points[1]["host"], "h");
    }

    /// A restore point dated in the future is never shown as the newest: it is listed
    /// last, and said to be dated in the future.
    #[test]
    fn a_restore_point_dated_in_the_future_is_listed_last_and_said() {
        let later = (chrono::Utc::now() + chrono::Duration::days(90)).to_rfc3339();
        let listed = json!([
            {"id": "ff", "time": later, "paths": ["/x"]},
            {"id": "aa", "time": "2026-11-28T02:00:00Z", "paths": ["/x"]},
            {"id": "bb", "time": "2026-11-30T02:00:00Z", "paths": ["/x"]}]);
        let points = restore_points(&listed, None);
        let ids: Vec<&str> = points.iter().map(|p| p["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["bb", "aa", "ff"]);
        assert_eq!(points[2]["future"], true);
        assert_eq!(points[0]["future"], false);
    }

    #[test]
    fn a_new_server_gets_its_folders_back_in_their_places() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-original-{}", std::process::id()));
        let full = root.join("Music");
        std::fs::create_dir_all(&full).unwrap();
        std::fs::write(full.join("kept.mp3"), "already exists").unwrap();
        // A folder that is still there (its drive survived) goes back in its place too,
        // never beside it a second time: restic keeps every file already there.
        let paths = [root.join("Photos"), full].map(|p| p.display().to_string());
        assert_eq!(
            original_places(&json!({}), &paths).unwrap(),
            (paths.to_vec(), vec![])
        );
        std::fs::remove_dir_all(&root).unwrap();
        // A backup naming a system folder (only a made-up one could) is never restored.
        for system in [
            "/root/.ssh",
            "/usr/local/sbin",
            "/etc",
            "/var/spool/cron",
            "/home/a/../../etc",
        ] {
            assert!(
                original_places(&json!({}), &[system.to_string()]).is_err(),
                "{system}"
            );
        }
        // A folder of a drive (or an account) this server does not have, its parent
        // missing, is left out rather than restored onto the system disk; the others
        // still go back.
        let elsewhere = "/home/an-old-user-not-here/Documents".to_string();
        let both = [elsewhere.clone(), "/tmp/Photos".to_string()];
        assert_eq!(
            original_places(&json!({}), &both).unwrap(),
            (vec!["/tmp/Photos".to_string()], vec![elsewhere])
        );
    }

    #[test]
    fn a_restore_never_goes_under_a_drive_that_is_not_mounted() {
        let fstab = "# media\nUUID=a /srv/media ext4 defaults 0 2\nUUID=b /mnt/extra\\040one ext4 nofail 0 2\nUUID=c / ext4 defaults 0 1\nUUID=d /mnt/photos/ ext4 nofail 0 2\n";
        let table = "22 1 8:2 / / rw - ext4 /dev/sda2 rw\n40 22 8:17 / /mnt/extra\\040one rw - ext4 /dev/sdb1 rw\n41 22 8:33 / /mnt/photos rw - ext4 /dev/sdc1 rw\n";
        let away = |path: &str| drive_not_mounted_in(fstab, table, Path::new(path));
        assert_eq!(
            away("/srv/media/Restored from Family Nest"),
            Some(PathBuf::from("/srv/media"))
        );
        assert_eq!(away("/mnt/extra one/Restored"), None);
        // An fstab folder written with a trailing slash is the same folder.
        assert_eq!(away("/mnt/photos/Album"), None);
        assert_eq!(away("/home/anna/Restored"), None);
    }

    /// A new media drive has none of the folders the apps' folders are in: setup makes them
    /// after this restore. Their drive is what counts, and only NekoServer's own drives do.
    #[test]
    fn a_folder_on_a_mounted_drive_of_nekoserver_has_its_place_before_its_parents_are_made() {
        let media =
            crate::testkit::temp_dir().join(format!("nest-own-drive-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&media);
        std::fs::create_dir_all(&media).unwrap();
        std::os::unix::fs::symlink("/", media.join("link")).unwrap();
        let settings = json!({"data_mount": "/srv/nekoserver", "media_mount": media});
        let system =
            "22 1 8:2 / / rw - ext4 /dev/sda2 rw\n41 22 8:3 / /home rw - ext4 /dev/sda3 rw\n";
        let table = format!(
            "{system}42 22 8:17 / {} rw - ext4 /dev/sdb1 rw\n43 22 8:33 / /mnt/nekoserver-drives/d3 rw - ext4 /dev/sdc1 rw\n44 22 0:50 / /mnt/nekoserver-drives/d4 rw - autofs systemd-1 rw\n",
            media.display()
        );
        let has_place = |table: &str, folder: &Path| on_own_drive_in(&settings, table, folder);
        let photos = media.join("photos/immich-library");
        assert!(has_place(&table, &photos));
        let films = Path::new("/mnt/nekoserver-drives/d3/media/movies");
        assert!(has_place(&table, films));
        // The drive not mounted: only its empty mount folder on the system disk is there.
        assert!(!has_place(system, &photos));
        assert!(!has_place(system, films));
        let leads_off = media.join("link/photos/immich-library");
        // A share that is not mounted yet, a drive with no part in NekoServer, an app folder
        // whose drive is away, and a link that leads off the drive.
        for other in [
            Path::new("/mnt/nekoserver-drives/d4/media/movies"),
            Path::new("/home/an-old-user-not-here/Documents"),
            Path::new("/srv/nekoserver/photos/immich-library"),
            leads_off.as_path(),
        ] {
            assert!(!has_place(&table, other), "{}", other.display());
        }
        // Named by the settings but not mounted, it is left out, and the folder whose parent
        // is there goes back as before.
        let (away, here) = (photos.display().to_string(), media.join("Family Documents"));
        let here = here.display().to_string();
        assert_eq!(
            original_places(&settings, &[away.clone(), here.clone()]).unwrap(),
            (vec![here], vec![away])
        );
        std::fs::remove_dir_all(&media).unwrap();
    }

    #[test]
    fn restores_never_go_over_files() {
        let dir = crate::testkit::temp_dir().join(format!("nest-restore-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        assert!(restore_target("relative/folder").is_err());
        assert!(restore_target("/etc/restored").is_err());
        assert!(restore_target("/").is_err());
        assert!(restore_target(&dir.display().to_string()).is_ok());
        std::fs::create_dir_all(&dir).unwrap();
        assert!(restore_target(&dir.display().to_string()).is_ok());
        std::fs::write(dir.join("kept.txt"), "mine").unwrap();
        assert!(restore_target(&dir.display().to_string())
            .unwrap_err()
            .to_string()
            .contains("not empty"));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_folder_lists_what_is_directly_in_it_folders_first() {
        let printed = [
            r#"{"time":"2026-12-02T10:00:00Z","struct_type":"snapshot","id":"ab"}"#,
            r#"{"name":"photos","type":"dir","path":"/srv/photos","struct_type":"node"}"#,
            r#"{"name":"b.jpg","type":"file","path":"/srv/photos/b.jpg","size":20,"struct_type":"node"}"#,
            r#"{"name":"2025","type":"dir","path":"/srv/photos/2025","struct_type":"node"}"#,
            r#"{"name":"a.jpg","type":"file","path":"/srv/photos/a.jpg","size":10,"struct_type":"node"}"#,
            r#"{"name":"deep.jpg","type":"file","path":"/srv/photos/2025/deep.jpg","struct_type":"node"}"#,
        ]
        .join("\n");
        let (entries, cut) = folder_entries(&printed, "/srv/photos");
        let names: Vec<_> = entries
            .iter()
            .map(|e| e["name"].as_str().unwrap())
            .collect();
        assert_eq!(names, ["2025", "a.jpg", "b.jpg"]);
        assert!(!cut);
        assert_eq!(entries[1]["path"], "/srv/photos/a.jpg");
    }

    #[test]
    fn only_a_plain_absolute_folder_is_browsed() {
        assert_eq!(browse_path("/srv/photos/").as_deref(), Some("/srv/photos"));
        assert_eq!(browse_path("/").as_deref(), Some("/"));
        for bad in ["srv/photos", "/srv/../etc", "/srv/./x", ""] {
            assert_eq!(browse_path(bad), None, "{bad}");
        }
    }

    #[test]
    fn a_folder_name_restic_would_read_as_a_pattern_is_restored_as_it_is() {
        assert_eq!(include_pattern("/home/a/Photos"), "/home/a/Photos");
        assert_eq!(
            include_pattern("/home/a/Holiday [2024]/best*?"),
            "/home/a/Holiday \\[2024\\]/best\\*\\?"
        );
        assert_eq!(include_pattern("/srv/a\\b"), "/srv/a\\\\b");
    }
    #[test]
    fn a_restore_s_errors_are_said_in_restic_s_own_words() {
        let json_errors = [
            r#"{"message_type":"error","error":{"message":"xattr.LRemove: permission denied"},"during":"restore","item":"/srv/a.txt"}"#,
            r#"{"message_type":"error","error":{"message":"xattr.LRemove: permission denied"},"during":"restore","item":"/srv/b.txt"}"#,
            "Fatal: There were 2 errors",
        ]
        .join("\n");
        assert_eq!(
            restore_problems(&json_errors).unwrap(),
            "2 files couldn't be restored. The first: /srv/a.txt: xattr.LRemove: permission denied"
        );
        let plain = "ignoring error for /srv/a.txt: xattr.LRemove /x security.selinux: permission denied\nFatal: There were 1 errors";
        assert!(restore_problems(plain)
            .unwrap()
            .starts_with("/srv/a.txt: xattr.LRemove"));
        assert_eq!(restore_problems("Fatal: wrong password"), None);
    }
}
