//! Whether the backup a job's report speaks of is on the drive the settings name now.
//!
//! The reports are on the apps drive (`reports/jobs/<job>.json`), the backups on another:
//! when that drive is replaced by an empty one, the reports stay and still say "pass" for
//! copies that are not there. So a report's last success counts only while its copy can be
//! found: the newest copy of that job on the drive is about as new as the success. That
//! needs no record of the drive, so it holds for reports of older releases too, and a
//! person who copied the backups to a bigger drive keeps their results.
//!
//! The USB backup drive is not connected most of the time, so its reports are judged by the
//! drive's UUID, which each report records ("drive"); for a report without one (written by
//! 2.0.0-rc.13 or earlier), by the drive its file checks name (`old_usb_drive`).
//!
//! Only names in the job's own folder are read, never a file tree: the collector asks every
//! minute.
use crate::{
    common::{self, num},
    inventory, ledger, maintenance, nextcloud_nightly,
};
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::OnceLock,
};

/// The jobs whose copies are on the drive the backups are on.
const ON_BACKUPS_DRIVE: [&str; 6] = [
    "archive",
    "database",
    "applications",
    "host",
    "music",
    "maintenance",
];
/// The weekly USB copy.
pub(crate) const USB: &str = "external";
/// The longest a run takes from naming its copy to its success, with room to spare
/// (seconds). The longest one, the monthly check, may take 18 hours.
const LONGEST_RUN: f64 = 2.0 * 86_400.0;

/// What is known of a job's last completed backup when it is not on the drive in use now.
#[derive(Debug, PartialEq)]
pub(crate) struct Earlier {
    /// When it completed; None when no run ever completed.
    pub at: Option<f64>,
    /// It was made on a drive with another identity: the drive was replaced. False when
    /// that is not known (an older release's report) or the copy went from the same drive.
    pub replaced: bool,
}

/// The USB drive this process copies to (`usb_is`): the weekly copy's own settings file does
/// not name it, its command line does.
static USB_DRIVE: OnceLock<String> = OnceLock::new();
pub(crate) fn usb_is(uuid: &str) {
    let _ = USB_DRIVE.set(uuid.to_string());
}

/// The drive the backups are on, as its key in the settings' "storage".
pub(crate) fn backups_key(cfg: &Value) -> &str {
    cfg["locations"]["backups"]
        .as_str()
        .filter(|name| common::extra_drive(cfg, name))
        .unwrap_or("media_hdd")
}

/// The UUID of the drive job `job` writes its copies to; None for a job that makes none
/// there, or when these settings do not say.
fn drive_of<'a>(cfg: &'a Value, job: &str) -> Option<&'a str> {
    if job == USB {
        cfg["photos"]["external_backup_uuid"]
            .as_str()
            .or_else(|| USB_DRIVE.get().map(String::as_str))
    } else if ON_BACKUPS_DRIVE.contains(&job) {
        cfg["storage"][backups_key(cfg)]["uuid"]
            .as_str()
            .filter(|uuid| !uuid.is_empty())
    } else {
        None
    }
}

/// The last completed backup of `job`, by its report `saved`, when it is not on the drive in
/// use now; None while the report stands. `look`: the backups' drive is connected and
/// answers, so its folders may be read (never judged otherwise: a drive that is away keeps
/// its results).
pub(crate) fn earlier(cfg: &Value, job: &str, saved: &Value, look: bool) -> Option<Earlier> {
    let success = moment(&saved["last_success"]);
    let last = last_completed(saved);
    let at = success.or_else(|| moment(&last["at"]));
    let now = drive_of(cfg, job)?;
    let is_another = |drive: &Value| drive.as_str().is_some_and(|drive| drive != now);
    let replaced = is_another(&last["drive"]);
    // Done in part: a copy may have been made, though the job never completed here.
    let in_part = saved["status"] == "partial";
    let here = if job == USB {
        let made_on = match &saved["drive"] {
            Value::Null => old_usb_drive(cfg, now),
            recorded => recorded.clone(),
        };
        !is_another(&made_on) && (success.is_some() || in_part)
    } else if look && media_named(cfg) {
        let newest = newest_copy(cfg, job);
        match success {
            Some(at) => newest.is_some_and(|made| made + LONGEST_RUN >= at),
            None => newest.is_some(),
        }
    } else {
        return None;
    };
    (!here && (at.is_some() || in_part)).then_some(Earlier { at, replaced })
}
/// Where a report says what its last completed backup was made on: itself, or "earlier" once
/// a run moved it there (`starts_on_this_drive`) and none has completed since.
fn last_completed(saved: &Value) -> &Value {
    if saved["last_success"].is_null() && saved["earlier"].is_object() {
        &saved["earlier"]
    } else {
        saved
    }
}
fn moment(v: &Value) -> Option<f64> {
    num(v, 0.0, f64::MAX).as_f64()
}
/// The USB drive the file checks of the weekly copy name (reports/integrity.json), for a
/// report that names none: the drive in use now when one of them names it.
fn old_usb_drive(cfg: &Value, now: &str) -> Value {
    let data = Path::new(cfg["data_mount"].as_str().unwrap_or(""));
    let checks = common::json(&data.join("reports/integrity.json"), 20_000_000);
    let named: Vec<&Value> = ["usb_photos", "usb_nextcloud"]
        .iter()
        .map(|section| &checks["sections"][section]["drive"])
        .filter(|drive| drive.is_string())
        .collect();
    named
        .iter()
        .find(|drive| **drive == now)
        .or(named.first())
        .map_or(Value::Null, |drive| (*drive).clone())
}

/// `row`, the report of a run of `job` that starts now, as a report of the drive in use now:
/// it names that drive, and a success `old` has from another drive moves to "earlier", so
/// it never becomes this drive's (`look`: as for `earlier`). "earlier" stays once a run has
/// completed here: a restore test from before then opened a backup that is not on this drive.
pub(crate) fn starts_on_this_drive(
    mut row: Value,
    cfg: &Value,
    job: &str,
    old: &Value,
    look: bool,
) -> Value {
    let Some(drive) = drive_of(cfg, job) else {
        return row;
    };
    if let Some(before) = earlier(cfg, job, old, look) {
        row["last_success"] = Value::Null;
        row["earlier"] = json!({"at": before.at, "drive": last_completed(old)["drive"]});
    } else if old["earlier"].is_object() {
        row["earlier"] = old["earlier"].clone();
    }
    row["drive"] = json!(drive);
    row
}
/// `row`, the report of a run of `job` that ended, with when this drive first held a backup of
/// it noted beside the "earlier" one ("here_since"): the first run that left a copy here.
pub(crate) fn ended_on_this_drive(mut row: Value, cfg: &Value, job: &str, look: bool) -> Value {
    let noted = !row["earlier"].is_object() || !row["earlier"]["here_since"].is_null();
    let ran = row["status"] == "pass" || row["status"] == "partial";
    if !noted && ran && (look || job == USB) && earlier(cfg, job, &row, look).is_none() {
        row["earlier"]["here_since"] = row["finished_at"].clone();
    }
    row
}
/// From when on a restore test speaks for the backups of the job whose report is `saved`, when
/// its drive was replaced: one that worked before this drive held a backup opened one that is
/// not on it. `now` while it holds none (`gone`, or no run completed since the change); None
/// when no earlier drive is known.
pub(crate) fn tests_count_from(saved: &Value, gone: bool, now: f64) -> Option<f64> {
    let before = &saved["earlier"];
    let here_since = moment(&before["here_since"]);
    if gone || (before.is_object() && here_since.is_none() && saved["last_success"].is_null()) {
        return Some(now);
    }
    here_since.or_else(|| moment(&before["at"]))
}
/// The backups' drive is the one the settings name, connected where they say.
pub(crate) fn connected(cfg: &Value) -> bool {
    let key = backups_key(cfg);
    let place = if key == "media_hdd" { "media" } else { key };
    common::drive_folder(cfg, place)
        .is_some_and(|folder| crate::backup::checked_drive(cfg, key, &folder).is_ok())
}

/// The settings say where the media drive is, which every backup folder is under.
fn media_named(cfg: &Value) -> bool {
    cfg["media_mount"].as_str().is_some_and(|m| !m.is_empty())
}
/// When a copy was made, by its name; None for a name that is no copy's.
type Made = fn(&str) -> Option<f64>;
/// When the newest copy of `job` on the backups' drive was made; None when there is none.
pub(crate) fn newest_copy(cfg: &Value, job: &str) -> Option<f64> {
    let media = Path::new(cfg["media_mount"].as_str().unwrap_or(""));
    if job == "archive" {
        return archive_copied(&archive_folder(cfg, media));
    }
    let (folders, made): (&[&str], Made) = match job {
        "database" => (&["backups/immich-database"], dump_made),
        "applications" => (
            &["backups/media-applications", nextcloud_nightly::FOLDER],
            snapshot_made,
        ),
        "host" => (&["backups/host-user"], snapshot_made),
        "music" => (&["backups/music/snapshots"], numbered_made),
        "maintenance" => (&[maintenance::MONTHLY_FOLDER], numbered_made),
        _ => return None,
    };
    folders
        .iter()
        .filter_map(|folder| fs::read_dir(media.join(folder)).ok())
        .flatten()
        .flatten()
        .filter_map(|entry| made(&entry.file_name().to_string_lossy()))
        .reduce(f64::max)
}
/// The photo archive's folder on the drive mounted at `media`.
fn archive_folder(cfg: &Value, media: &Path) -> PathBuf {
    let named = cfg["photos"]["archive_dir"].as_str();
    media.join(
        named
            .and_then(|folder| common::relative(folder).ok())
            .unwrap_or_else(|| PathBuf::from("photos/archive")),
    )
}
/// When the photo archive was last copied to, as its own record of its runs says. An archive
/// from before that record was kept (0.40.0 and earlier) has its list of checksums: it is
/// there, and when it was last copied to is not known.
fn archive_copied(archive: &Path) -> Option<f64> {
    let record = common::json(
        &archive.join(inventory::FOLDER).join(inventory::LAST_RUN),
        64_000,
    );
    let at = record["at"]
        .as_str()
        .and_then(|at| chrono::NaiveDateTime::parse_from_str(at, "%Y%m%dT%H%M%SZ").ok())
        .map(|at| at.and_utc().timestamp() as f64);
    at.or_else(|| {
        archive
            .join(ledger::LEDGER)
            .is_file()
            .then_some(f64::INFINITY)
    })
}
/// Whether the photo archive on the drive now is the one the file check result `section`
/// was made on (`look` as for `earlier`).
pub(crate) fn archive_is_the_checked_one(cfg: &Value, section: &Value, look: bool) -> bool {
    let checked = moment(&section["at"]).unwrap_or(0.0);
    !(look && media_named(cfg))
        || newest_copy(cfg, "archive").is_some_and(|made| made + LONGEST_RUN >= checked)
}
/// The UUID of the drive the photo archive is on; None when the settings do not say.
pub(crate) fn archive_drive(cfg: &Value) -> Option<&str> {
    drive_of(cfg, "archive")
}
/// Whether the full check of `at` that the file check result `section` tells of read the
/// photo archive on the drive now (`look` as for `earlier`). It counts only for the drive it
/// names. One that names none (2.0.0-rc.13 or earlier, whose quick runs also kept the date of
/// a check of the drive before) counts when the archive's folder was there already.
///
/// When Linux does not know when that folder was made, it does not count: a check the drive
/// never had is worse than one asked for again, and the next monthly check names its drive.
pub(crate) fn archive_checked_here(cfg: &Value, section: &Value, at: f64, look: bool) -> bool {
    if let (Some(checked), Some(now)) = (section["drive"].as_str(), archive_drive(cfg)) {
        return checked == now;
    }
    let media = Path::new(cfg["media_mount"].as_str().unwrap_or(""));
    !(look && media_named(cfg))
        || common::born(&archive_folder(cfg, media)).is_some_and(|made| made <= at)
}
/// `immich-<UTC stamp>.sql`.
fn dump_made(name: &str) -> Option<f64> {
    crate::backup::is_dump("immich", name).then(|| crate::backup::dump_time(name))
}
/// `snapshot-<microseconds>-<process>`.
fn snapshot_made(name: &str) -> Option<f64> {
    numbered_made(name.strip_prefix("snapshot-")?)
}
/// `<microseconds>-<process>`.
fn numbered_made(name: &str) -> Option<f64> {
    let (micros, _) = name.split_once('-')?;
    micros.parse::<f64>().ok().map(|micros| micros / 1e6)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn settings(root: &Path, drive: &str) -> Value {
        json!({"data_mount": root.join("data"), "media_mount": root.join("media"),
            "storage": {"media_hdd": {"uuid": drive}, "d4": {"uuid": "uuid-4"}}})
    }
    fn begin(cfg: &Value, old: &Value, at: f64) -> Value {
        let row =
            json!({"status": "running", "started_at": at, "last_success": old["last_success"]});
        starts_on_this_drive(row, cfg, "host", old, true)
    }
    /// The report of a run names its drive, and a success from another drive never becomes
    /// this one's, through failed runs until one completes here.
    #[test]
    fn a_run_on_a_new_drive_starts_a_history_of_its_own() {
        let root = crate::testkit::temp_dir().join(format!("neko-here-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let cfg = settings(&root, "new");
        let old = json!({"status": "pass", "last_success": 1000.0, "drive": "old"});
        let first = begin(&cfg, &old, 2000.0);
        assert_eq!(first["drive"], "new");
        assert!(first["last_success"].is_null());
        assert_eq!(first["earlier"], json!({"at": 1000.0, "drive": "old"}));
        // It failed: the next run still knows both, and the page too.
        let mut failed = first.clone();
        failed["status"] = json!("fail");
        let second = begin(&cfg, &failed, 3000.0);
        assert_eq!(second["earlier"], first["earlier"]);
        let known = earlier(&cfg, "host", &second, true).unwrap();
        assert_eq!(
            known,
            Earlier {
                at: Some(1000.0),
                replaced: true
            }
        );
        // Another drive again, before any run completed on that one.
        let third = begin(&settings(&root, "newest"), &second, 4000.0);
        assert_eq!(third["earlier"], json!({"at": 1000.0, "drive": "old"}));
        // A run that completed here: its own success stays, with what was before.
        let copy = root.join("media/backups/host-user/snapshot-3000000000-1");
        fs::create_dir_all(copy).unwrap();
        let mut done = json!({"status": "pass", "last_success": 3001.0, "drive": "new"});
        done["earlier"] = first["earlier"].clone();
        let next = begin(&cfg, &done, 5000.0);
        assert_eq!(next["last_success"], json!(3001.0));
        assert_eq!(next["earlier"], first["earlier"]);
        assert_eq!(earlier(&cfg, "host", &done, true), None);
        // That copy gone from the same drive: no other drive is said to have held it.
        fs::remove_dir_all(root.join("media/backups")).unwrap();
        let gone = earlier(&cfg, "host", &done, true).unwrap();
        assert_eq!(
            gone,
            Earlier {
                at: Some(3001.0),
                replaced: false
            }
        );
        // A job that makes no backup there names no drive.
        let row = starts_on_this_drive(json!({}), &cfg, "updates", &old, true);
        assert_eq!(row, json!({}));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_backups_drive_is_the_one_they_were_moved_to() {
        let mut cfg = settings(Path::new("/nowhere"), "hdd");
        assert_eq!(
            (backups_key(&cfg), drive_of(&cfg, "host")),
            ("media_hdd", Some("hdd"))
        );
        cfg["locations"] = json!({"backups": "d4"});
        assert_eq!(
            (backups_key(&cfg), drive_of(&cfg, "host")),
            ("d4", Some("uuid-4"))
        );
        assert_eq!(drive_of(&cfg, "upgrade"), None);
    }
    /// Linux does not know when the archive's folder was made (/proc keeps no birth times): a
    /// check that names no drive does not count, one that names this drive does.
    #[test]
    fn a_check_that_may_be_another_drives_does_not_count() {
        let mut cfg = settings(Path::new("/nowhere"), "hdd");
        cfg["media_mount"] = json!("/proc");
        cfg["photos"] = json!({"archive_dir": "self"});
        assert_eq!(common::born(Path::new("/proc/self")), None);
        let counts = |section: Value| archive_checked_here(&cfg, &section, common::now(), true);
        assert!(!counts(json!({})));
        assert!(counts(json!({"drive": "hdd"})));
        assert!(!counts(json!({"drive": "old"})));
        // The drive is away: nothing is judged that the result itself does not say.
        assert!(archive_checked_here(&cfg, &json!({}), 5e8, false));
    }
    /// The first run that leaves a copy here is noted once; a restore test counts from then on.
    #[test]
    fn restore_tests_count_from_the_first_backup_on_the_drive() {
        let root = crate::testkit::temp_dir().join(format!("neko-tests-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let cfg = settings(&root, "new");
        let old = json!({"status": "pass", "last_success": 1000.0, "drive": "old"});
        let ended = |mut row: Value, status: &str, at: f64| {
            row["status"] = json!(status);
            row["finished_at"] = json!(at);
            if status == "pass" {
                row["last_success"] = json!(at);
            }
            ended_on_this_drive(row, &cfg, "host", true)
        };
        let from = |saved: &Value| {
            let gone = earlier(&cfg, "host", saved, true).is_some();
            tests_count_from(saved, gone, 9000.0)
        };
        assert_eq!(from(&old), Some(9000.0), "no run on the new drive yet");
        let failed = ended(begin(&cfg, &old, 2000.0), "fail", 2001.0);
        assert_eq!(from(&failed), Some(9000.0));
        let empty = ended(begin(&cfg, &failed, 2500.0), "partial", 2501.0);
        assert_eq!(from(&empty), Some(9000.0), "done in part, no copy made");
        // The drive is away: what is known of its reports still stands.
        assert_eq!(tests_count_from(&empty, false, 9000.0), Some(9000.0));
        fs::create_dir_all(root.join("media/backups/host-user/snapshot-3000000000-1")).unwrap();
        let first = ended(begin(&cfg, &empty, 3000.0), "pass", 3001.0);
        assert_eq!(from(&first), Some(3001.0));
        let next = ended(begin(&cfg, &first, 4000.0), "pass", 4001.0);
        assert_eq!(from(&next), Some(3001.0), "noted once");
        // Another new drive: the count begins again.
        fs::remove_dir_all(root.join("media/backups")).unwrap();
        let again = begin(&settings(&root, "newest"), &next, 5000.0);
        assert_eq!(from(&again), Some(9000.0));
        // No change of drive is known: every test counts.
        assert_eq!(
            tests_count_from(&json!({"last_success": 5.0}), false, 9.0),
            None
        );
        let _ = fs::remove_dir_all(root);
    }
    /// A run done in part with no copy at all is not said to have an earlier backup.
    #[test]
    fn a_report_that_never_completed_claims_nothing() {
        let cfg = settings(Path::new("/nowhere"), "hdd");
        let none = |saved: Value| earlier(&cfg, "host", &saved, true);
        assert_eq!(none(json!({})), None);
        assert_eq!(none(json!({"status": "fail", "last_success": null})), None);
        assert_eq!(
            none(json!({"status": "partial", "last_success": null})),
            Some(Earlier {
                at: None,
                replaced: false
            })
        );
        // The drive is away: nothing is judged.
        let passed = json!({"status": "pass", "last_success": 5e8});
        assert_eq!(earlier(&cfg, "host", &passed, false), None);
    }
}
