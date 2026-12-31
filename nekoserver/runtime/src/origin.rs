//! Which apps drive, or which Linux install, each backup was made from, so that the
//! backups made before a drive was replaced or Linux was installed again are never
//! deleted to make way for backups of the new, empty one. Without this, the first nights
//! after a new SSD and setup backed up the fresh, empty apps and, keeping the newest few,
//! deleted the last good backups, while the dashboard said "Passed" (RECOVERY.md,
//! "Backups from before a new drive").
//!
//! Every backup records where it came from ("origin") in its manifest or note:
//! - The apps' backups (app settings, Nextcloud, the database copies, the password
//!   lists, the monthly snapshots): a random id NekoServer writes once on the apps drive, `installer/origin.json`.
//!   It travels with the apps' data: a move to a new drive (migrate.py copies every file),
//!   a cloned SSD or the SSD put into another PC keep it, so their backups stay one line;
//!   a new drive, or a filesystem made again on the old one, starts without it and gets a
//!   new one. The app backups never hold it, so a restore never brings an old one back.
//! - The host backup (Steam saves, Samba's accounts, the owner's chosen folders): Linux's
//!   own machine id, scrambled (it is never written to a backup drive as it is). It stays
//!   the same across restarts, updates and a move of the system disk, and is new with a
//!   new Linux install.
//!
//! A backup made before origins were recorded (2.0.0-rc.12 and earlier) has none. One
//! made before the apps drive's filesystem (for the host backup: this Linux install) came
//! into being cannot be of it, so it counts as another's ("earlier"); one made since, as
//! this one's, so an ordinary upgrade holds nothing.
//!
//! A backup of another origin is held: retention, making room on a full drive and the
//! weekly copies never remove it, and new backups go on being made beside it. It stays
//! until the owner restores that kind of backup from that origin (the recovery menu and
//! setup write that), or says the old backups may go (the dashboard's Backups page, or
//! `nekoserver-runtime old-backups --config <settings> --release`). Both are written in
//! one record per kind, `installer/old-backups/<kind>.json`: the origins whose backups
//! may go. No time limit ends a hold: the held backups are told on the dashboard with
//! their size, and a drive that fills says that they are what takes the room.
use crate::common::{self, Error, Result};
use crate::words::{counted, filled, Forms, Technical};
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::BTreeSet;
use std::fs;
use std::path::Path;

/// The apps drive's own id, on the apps drive.
pub(crate) const APPS_RECORD: &str = "installer/origin.json";
const FORMAT: &str = "neko-origin-v1";
/// The origin of a backup made before origins were recorded, and before the drive (or
/// the Linux install) the backups are made from now came into being.
pub(crate) const EARLIER: &str = "earlier";
/// Linux's machine id, the host backup's origin.
const MACHINE_ID: &str = "/etc/machine-id";

/// The kinds of backups, each with its own record of the origins that may go (shared.json
/// "old_backups", which the recovery menu's restores write too).
pub(crate) fn record(data: &Path, kind: &str) -> std::path::PathBuf {
    let folder = common::SHARED["old_backups"]["folder"]
        .as_str()
        .expect("shared.json names the old backups' folder");
    data.join(folder).join(format!("{kind}.json"))
}

/// Where backups now come from (`id`), and since when (`since`, seconds: when the apps
/// drive's filesystem, or this Linux install, came into being; UNKNOWN when Linux cannot say).
///
/// 2.0.0-rc.13 could never tell and wrote UNKNOWN on every apps drive (`dated`).
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct Origin {
    pub id: String,
    pub since: f64,
}

/// `Origin::since` when Linux cannot say: every backup without an origin is then this one's.
const UNKNOWN: f64 = 0.0;

/// The apps drive's origin, written now when the drive has none yet. Called by the
/// backup jobs only, with the apps drive (`data`) checked to be in place: never onto the
/// empty folder a missing drive leaves.
pub(crate) fn apps(data: &Path) -> Result<Origin> {
    if let Some(found) = apps_written(data) {
        return Ok(dated(data, found));
    }
    let path = data.join(APPS_RECORD);
    if path.exists() {
        // Damaged: a new id. Backups of the one lost are held, never deleted, and told.
        println!("{}", filled(
            "NekoServer couldn't read the apps drive's record of which drive it is ({file}), so it gets a new one. Backups made before are kept until you restore from them or delete them. Immich's database copies are kept until you delete them.",
            &[("file", &Technical(path.display()))],
        ));
    }
    let made = Origin {
        id: crate::control::random_hex(16)?,
        since: born(data),
    };
    let body = written(&made);
    let temp = data.join(format!("installer/.origin-{}.json", std::process::id()));
    common::atomic_json(&temp, &body)?;
    // Two jobs may start at once: the first one's id stays, the other reads it.
    let placed = match path.exists() {
        true => fs::rename(&temp, &path).map_err(Error::from),
        false => common::rename_noreplace(&temp, &path),
    };
    let _ = fs::remove_file(&temp);
    if placed.is_err() {
        return apps_written(data).ok_or_else(|| {
            Error::new(
                "NekoServer couldn't write its record of which drive this is on the apps drive",
            )
        });
    }
    Ok(made)
}

/// `found`, the apps drive's origin as written, with when the drive came into being filled in
/// where the record does not say it (the recovery menu reads it there).
///
/// That can only hold more backups than before, never fewer: a backup without an origin made
/// before that time stops being this drive's own, and the others stay as they were. So it is
/// right for a drive replaced under those releases, and safe for one whose files were moved
/// here from another drive: their oldest backups are then held until the owner lets them go.
fn dated(data: &Path, found: Origin) -> Origin {
    if found.since > UNKNOWN {
        return found;
    }
    let found = Origin {
        since: born(data),
        ..found
    };
    if found.since > UNKNOWN {
        // A record that cannot be written now is filled in by the next job: this one knows
        // the time all the same, and must not hold fewer backups because the drive is full.
        let _ = common::atomic_json(&data.join(APPS_RECORD), &written(&found));
    }
    found
}
/// What the apps drive's record holds of its origin.
fn written(origin: &Origin) -> Value {
    json!({"format": FORMAT, "id": origin.id, "since": origin.since})
}

/// The apps drive's origin as written, or None (no backup job has run on it yet).
pub(crate) fn apps_written(data: &Path) -> Option<Origin> {
    let saved = common::json(&data.join(APPS_RECORD), 4096);
    let id = saved["id"].as_str().filter(|id| {
        saved["format"] == FORMAT && id.len() == 32 && id.bytes().all(|c| c.is_ascii_hexdigit())
    })?;
    Some(Origin {
        id: id.to_string(),
        since: saved["since"].as_f64().unwrap_or(UNKNOWN),
    })
}

/// This Linux install's origin, from its machine id (`machine_id`: /etc/machine-id).
pub(crate) fn system_at(machine_id: &Path) -> Result<Origin> {
    let text = common::bytes(machine_id, 4096)?;
    let id = String::from_utf8_lossy(&text).trim().to_string();
    if id.len() < 16 {
        return Err(Error::new(&filled(
            "The server settings backup can't tell this Linux installation apart from another one, because {file} holds no machine ID",
            &[("file", &Technical(machine_id.display()))],
        )));
    }
    Ok(Origin {
        id: common::sha(format!("nekoserver backup origin\n{id}").as_bytes())[..32].to_string(),
        since: born(machine_id),
    })
}
pub(crate) fn system() -> Result<Origin> {
    system_at(Path::new(MACHINE_ID))
}

/// When `path` came into being, or UNKNOWN.
fn born(path: &Path) -> f64 {
    common::born(path).unwrap_or(UNKNOWN)
}

/// Which backups of one kind are held: those of another origin than `now`, but those the
/// owner let go (restored from, or said may go).
#[derive(Clone, Debug)]
pub(crate) struct Held {
    pub kind: &'static str,
    now: Origin,
    released: BTreeSet<String>,
}
impl Held {
    /// For backups of `kind` made from `now`, with the record of the origins that may go
    /// on the apps drive (`data`).
    pub(crate) fn new(kind: &'static str, now: Origin, data: &Path) -> Held {
        let saved = common::json(&record(data, kind), 1_000_000);
        let released = saved["released"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect();
        Held {
            kind,
            now,
            released,
        }
    }
    /// What a backup made now records.
    pub(crate) fn stamp(&self) -> Value {
        json!(self.now.id)
    }
    /// A backup's origin: the one it recorded (`origin`), or, recorded none, by when it
    /// was made (`made`, seconds).
    pub(crate) fn origin_of(&self, origin: &Value, made: f64) -> String {
        match origin.as_str() {
            Some(found) => found.to_string(),
            None if made >= self.now.since => self.now.id.clone(),
            None => EARLIER.to_string(),
        }
    }
    /// Whether the backup is held (see `origin_of`).
    pub(crate) fn holds(&self, origin: &Value, made: f64) -> bool {
        let of = self.origin_of(origin, made);
        of != self.now.id && !self.released.contains(&of)
    }
    /// The held snapshots in a snapshot folder (`common::complete_snapshots`): each name
    /// with its origin.
    fn snapshots(&self, root: &Path) -> Result<Vec<(String, String)>> {
        let mut held = vec![];
        for ((_, micros, _), name) in common::complete_snapshots(root)? {
            let manifest = common::json(&root.join(&name).join("manifest.json"), 128_000_000);
            let made = micros as f64 / 1e6;
            if self.holds(&manifest["origin"], made) {
                held.push((name, self.origin_of(&manifest["origin"], made)));
            }
        }
        Ok(held)
    }
    /// What the job's report says of the held backups in `folder` (`names` there, each a
    /// file or folder), with their origins.
    pub(crate) fn report(&self, folder: &Path, names: &[String], origins: &[String]) {
        let bytes: u128 = names
            .iter()
            .map(|name| {
                let path = folder.join(name);
                match fs::symlink_metadata(&path) {
                    Ok(meta) if meta.is_dir() => crate::backup::tree_bytes(&path),
                    Ok(meta) => u128::from(std::os::unix::fs::MetadataExt::blocks(&meta)) * 512,
                    Err(_) => 0,
                }
            })
            .sum();
        let origins: BTreeSet<&String> = origins.iter().collect();
        REPORT.with(|report| {
            report.borrow_mut()[self.kind][folder.to_string_lossy().as_ref()] = json!({
                "count": names.len(), "bytes": bytes as u64, "origins": origins,
            });
        });
        if !names.is_empty() {
            println!(
                "Backups: {} kept: {}",
                self.kept_words(names.len(), bytes),
                crate::words::listed(names.iter(), crate::words::How::And)
            );
        }
    }
    /// The held snapshots in `root`, reported (`report`), by name.
    pub(crate) fn snapshots_reported(&self, root: &Path) -> Result<Vec<String>> {
        let (names, origins): (Vec<String>, Vec<String>) =
            self.snapshots(root)?.into_iter().unzip();
        self.report(root, &names, &origins);
        Ok(names)
    }
    /// A backup that did not fit (`short`), told that the held backups (`held`, in
    /// `folder`) take part of the room, and are kept all the same.
    pub(crate) fn taking_room(&self, short: Error, folder: &Path, held: &[String]) -> Error {
        if held.is_empty() {
            return short;
        }
        let bytes: u128 = held
            .iter()
            .map(|name| crate::backup::tree_bytes(&folder.join(name)))
            .sum();
        Error::new(&filled(
            "{short}. Backups from before take part of the space: {kept}",
            &[
                ("short", &short),
                ("kept", &self.kept_words(held.len(), bytes)),
            ],
        ))
    }
    /// "2 backups from before the apps drive was replaced (3.1 GB) are kept until you
    /// restore from them or say on the dashboard that they may go" (RESTORED_BY_HAND: only
    /// until you say so).
    pub(crate) fn kept_words(&self, count: usize, bytes: u128) -> String {
        let forms = match self.kind {
            "host" => Forms::new(
                "{count} backup from before Linux was installed again ({size}) is kept until you restore from it, or until you press Delete old backups on the Backups page",
                "{count} backups from before Linux was installed again ({size}) are kept until you restore from them, or until you press Delete old backups on the Backups page",
            ),
            RESTORED_BY_HAND => Forms::new(
                "{count} backup from before the apps drive was replaced ({size}) is kept until you press Delete old backups on the Backups page",
                "{count} backups from before the apps drive was replaced ({size}) are kept until you press Delete old backups on the Backups page",
            ),
            _ => Forms::new(
                "{count} backup from before the apps drive was replaced ({size}) is kept until you restore from it, or until you press Delete old backups on the Backups page",
                "{count} backups from before the apps drive was replaced ({size}) are kept until you restore from them, or until you press Delete old backups on the Backups page",
            ),
        };
        counted(
            count,
            &forms,
            &[("size", &crate::usb_app_settings::size_said(bytes))],
        )
    }

    /// Of the backups in `folder` (each name with its manifest or note, and when it was
    /// made), the held ones, reported (`report`); the others are returned, the only ones
    /// retention may take.
    pub(crate) fn sort_out(&self, folder: &Path, found: Vec<(String, Value, f64)>) -> Vec<String> {
        let (held, free): (Vec<_>, Vec<_>) = found
            .into_iter()
            .partition(|(_, record, made)| self.holds(&record["origin"], *made));
        let origins: Vec<String> = held
            .iter()
            .map(|(_, record, made)| self.origin_of(&record["origin"], *made))
            .collect();
        let names: Vec<String> = held.into_iter().map(|(name, _, _)| name).collect();
        self.report(folder, &names, &origins);
        free.into_iter().map(|(name, _, _)| name).collect()
    }
}

/// The apps' kinds of backups, which record the apps drive's origin.
const APPS_KINDS: [&str; 4] = ["apps", "nextcloud", "immich", "passwords"];
/// The kind only a person restores, by hand (Immich's database copies, RECOVERY.md):
/// NekoServer cannot tell when that was done, so no restore ends their hold.
pub(crate) const RESTORED_BY_HAND: &str = "immich";
thread_local! {
    /// The held backups of the apps' kinds this job works with (`working_for_apps`).
    static JOB: RefCell<Vec<Held>> = const { RefCell::new(vec![]) };
}
/// A job that makes or copies the apps' database copies, password lists or app settings
/// copies works for the apps drive `data` (checked to be in place): what it makes records
/// that drive's origin, and its retention keeps the held ones (`job`).
pub(crate) fn working_for_apps(data: &Path) -> Result<()> {
    let now = apps(data)?;
    let held = APPS_KINDS.map(|kind| Held::new(kind, now.clone(), data));
    JOB.with(|job| *job.borrow_mut() = held.to_vec());
    Ok(())
}
/// The held backups of `kind` for this job; None outside a job that works for the apps
/// drive (nothing is then held, as before origins were recorded).
pub(crate) fn job(kind: &str) -> Option<Held> {
    JOB.with(|job| job.borrow().iter().find(|held| held.kind == kind).cloned())
}
/// What a backup of `kind` made now records (Null outside such a job).
pub(crate) fn job_stamp(kind: &str) -> Value {
    job(kind).map_or(Value::Null, |held| held.stamp())
}

thread_local! {
    /// What this run found held, by kind and place, for the job's report (see `taken`).
    static REPORT: RefCell<Value> = RefCell::new(json!({}));
}
/// What the job found held, once, for its report ("old_backups"); None when it looked at
/// no backups of another origin.
pub(crate) fn taken() -> Option<Value> {
    let found = REPORT.with(|report| report.replace(json!({})));
    found
        .as_object()
        .is_some_and(|kinds| !kinds.is_empty())
        .then_some(found)
}

/// Let the backups of `origins` of `kind` go: normal retention takes them from now on.
pub(crate) fn release(data: &Path, kind: &str, origins: &[String]) -> Result<()> {
    let path = record(data, kind);
    let mut saved = common::json(&path, 1_000_000);
    let mut released: BTreeSet<String> = saved["released"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_string)
        .collect();
    released.extend(origins.iter().cloned());
    saved["format"] = json!("neko-old-backups-v1");
    saved["released"] = json!(released);
    common::atomic_json(&path, &saved)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    /// Linux stamps files with the time of its last clock tick, a little before now (seconds).
    const CLOCK_STEP: f64 = 1.0;

    pub(crate) fn scratch(name: &str) -> std::path::PathBuf {
        let root = crate::testkit::temp_dir().join(format!(
            "neko-origin-{name}-{}-{}",
            std::process::id(),
            common::now()
        ));
        fs::create_dir_all(root.join("installer")).unwrap();
        root
    }

    /// Before any backup a test makes: all without an origin count as the drive's own.
    const LONG_AGO: f64 = 1.0;

    /// The job now works for the apps drive `data` whose id is `letter` 32 times (made
    /// LONG_AGO: rc.12's backups count as its own).
    pub(crate) fn as_drive(data: &Path, letter: char) -> String {
        let id = letter.to_string().repeat(32);
        let record = json!({"format": FORMAT, "id": id, "since": LONG_AGO});
        common::atomic_json(&data.join(APPS_RECORD), &record).unwrap();
        working_for_apps(data).unwrap();
        id
    }

    /// The apps drive keeps one id: written once, read back the same, and the same for
    /// a second job; a drive copied whole (migrate.py) has the same; a new drive another.
    #[test]
    fn the_apps_drive_keeps_one_id_that_moves_with_its_files() {
        let (one, other) = (scratch("one"), scratch("other"));
        let first = apps(&one).unwrap();
        assert_eq!(first.id.len(), 32);
        assert_eq!(apps(&one).unwrap(), first);
        assert_eq!(apps_written(&one), Some(first.clone()));
        assert_ne!(apps(&other).unwrap().id, first.id);
        let copied = scratch("copied");
        fs::copy(one.join(APPS_RECORD), copied.join(APPS_RECORD)).unwrap();
        assert_eq!(apps(&copied).unwrap().id, first.id);
        // A damaged record gets a new id, so backups made before are held, never lost.
        fs::write(one.join(APPS_RECORD), b"{").unwrap();
        assert_ne!(apps(&one).unwrap().id, first.id);
        for root in [one, other, copied] {
            let _ = fs::remove_dir_all(root);
        }
    }

    /// No restore ends the hold of Immich's database copies, so none is promised.
    #[test]
    fn immichs_database_copies_are_kept_until_they_are_deleted() {
        let now = Origin {
            id: "a".repeat(32),
            since: LONG_AGO,
        };
        let data = Path::new("/nonexistent");
        let said = |kind| Held::new(kind, now.clone(), data).kept_words(2, 1_000_000_000);
        assert!(!said(RESTORED_BY_HAND).contains("restore"));
        assert!(said(RESTORED_BY_HAND).contains("Delete old backups"));
        assert!(said("apps").contains("until you restore from them"));
    }

    /// The record says when the drive came into being, on every build: 0 would make every
    /// backup from before origins were recorded this drive's own, free to be deleted.
    #[test]
    fn a_new_drives_record_says_when_it_came_into_being() {
        let before = common::now();
        let data = scratch("born");
        let since = apps(&data).unwrap().since;
        assert!(
            (before - CLOCK_STEP..=common::now()).contains(&since),
            "since {since}, made after {before}"
        );
        assert_eq!(apps_written(&data).unwrap().since, since);
        let _ = fs::remove_dir_all(data);
    }

    /// The record rc.13 wrote on every apps drive (since 0), and one that lost its
    /// time, are filled in with when the drive came into being, their id kept. The rc.12
    /// backups from before it, until then free to be deleted, are held from the next job on;
    /// what was held before still is.
    #[test]
    fn a_record_that_never_said_when_is_filled_in_and_only_holds_more() {
        let id = "a".repeat(32);
        for never_said in [json!(0.0), Value::Null] {
            let data = scratch("never-said");
            let record = json!({"format": FORMAT, "id": id, "since": never_said});
            common::atomic_json(&data.join(APPS_RECORD), &record).unwrap();
            let before = Held::new("apps", apps_written(&data).unwrap(), &data);
            let now = apps(&data).unwrap();
            assert_eq!(now.id, id);
            assert!((now.since - common::now()).abs() < 60.0, "{now:?}");
            assert_eq!(apps_written(&data), Some(now.clone()));
            let after = Held::new("apps", now.clone(), &data);
            let (old, new) = (now.since - 86_400.0, now.since + 60.0);
            assert!(!before.holds(&Value::Null, old) && after.holds(&Value::Null, old));
            assert!(!after.holds(&Value::Null, new));
            assert!(!after.holds(&json!(id), old));
            let other = json!("b".repeat(32));
            assert!(before.holds(&other, new) && after.holds(&other, new));
            let _ = fs::remove_dir_all(data);
        }
    }
    /// A record that says when keeps it: files moved to a new drive bring it along.
    #[test]
    fn a_record_that_says_when_is_left_as_it_is() {
        let data = scratch("said");
        let record = json!({"format": FORMAT, "id": "a".repeat(32), "since": 1000.0});
        common::atomic_json(&data.join(APPS_RECORD), &record).unwrap();
        assert_eq!(apps(&data).unwrap().since, 1000.0);
        assert_eq!(common::json(&data.join(APPS_RECORD), 4096), record);
        let _ = fs::remove_dir_all(data);
    }

    /// The host backup's origin comes from the machine id, never the id itself.
    #[test]
    fn the_host_origin_is_the_machine_id_scrambled() {
        let root = scratch("machine");
        fs::write(
            root.join("machine-id"),
            "0123456789abcdef0123456789abcdef\n",
        )
        .unwrap();
        let found = system_at(&root.join("machine-id")).unwrap();
        // The same as the recovery menu works out (backup_origin.py and its test).
        assert_eq!(found.id, "ac0f91af13ff973baee76c1e5eb32129");
        assert_eq!(system_at(&root.join("machine-id")).unwrap(), found);
        fs::write(root.join("machine-id"), "").unwrap();
        assert!(system_at(&root.join("machine-id")).is_err());
        let _ = fs::remove_dir_all(root);
    }

    /// Held: another origin's backups, and those made before origins were recorded and
    /// before the drive came into being; not this origin's, not those let go.
    #[test]
    fn another_origins_backups_are_held_until_let_go() {
        let data = scratch("held");
        let now = Origin {
            id: "b".repeat(32),
            since: 1000.0,
        };
        let held = Held::new("apps", now.clone(), &data);
        assert!(!held.holds(&json!("b".repeat(32)), 2000.0));
        assert!(held.holds(&json!("a".repeat(32)), 2000.0));
        // rc.12's backups: by when they were made.
        assert!(held.holds(&Value::Null, 999.0));
        assert!(!held.holds(&Value::Null, 1000.0));
        release(&data, "apps", &["a".repeat(32)]).unwrap();
        let held = Held::new("apps", now.clone(), &data);
        assert!(!held.holds(&json!("a".repeat(32)), 2000.0));
        assert!(held.holds(&Value::Null, 999.0));
        // One kind's release is that kind's alone.
        assert!(Held::new("host", now.clone(), &data).holds(&json!("a".repeat(32)), 2000.0));
        release(&data, "apps", &[EARLIER.to_string()]).unwrap();
        assert!(!Held::new("apps", now, &data).holds(&Value::Null, 999.0));
        let _ = fs::remove_dir_all(data);
    }

    /// A snapshot published as the nightly jobs do, recording `origin`.
    fn publish(root: &Path, origin: &Value, keep: u64, held: &Held) -> String {
        let stage = crate::backup::stage_snapshot(root).unwrap();
        fs::write(stage.payload.join("settings.db"), vec![1u8; 4096]).unwrap();
        let kept = held.snapshots_reported(root).unwrap();
        let manifest = json!({"format": "neko-media-snapshot-v1", "origin": origin});
        crate::backup::publish_snapshot(root, &stage, &[], || Ok(()), &manifest, keep, &kept)
            .unwrap();
        stage.name.clone()
    }
    fn names(root: &Path) -> Vec<String> {
        common::complete_snapshots(root)
            .unwrap()
            .into_iter()
            .map(|(_, name)| name)
            .collect()
    }

    /// The review's case: the apps SSD dies, a new one is put in and setup run, and the
    /// nightly backups (app settings, Nextcloud, host) start again at once with fresh,
    /// empty apps. Night after night, whatever number of backups the settings keep, every
    /// backup from before the new drive stays (rc.12 deleted them after `keep` nights);
    /// those of the new drive are kept by count as before. Once the owner restored from
    /// them, or said they may go, the old ones go like any other.
    #[test]
    fn backups_from_before_a_new_drive_outlive_any_number_of_nights() {
        for keep in 1..=7 {
            let data = scratch(&format!("nights-{keep}"));
            let root = data.join("hdd");
            common::directory(&root, 0o700).unwrap();
            let (old, new) = (
                Origin {
                    id: "a".repeat(32),
                    since: 0.0,
                },
                Origin {
                    id: "b".repeat(32),
                    since: 0.0,
                },
            );
            let before = Held::new("apps", old, &data);
            let good: Vec<String> = (0..3)
                .map(|_| publish(&root, &before.stamp(), keep, &before))
                .collect();
            let good = &good[good.len().saturating_sub(keep as usize)..];
            let after = Held::new("apps", new.clone(), &data);
            let mut empty = vec![];
            for _ in 0..10 {
                empty.push(publish(&root, &after.stamp(), keep, &after));
            }
            let left = names(&root);
            assert!(
                good.iter().all(|name| left.contains(name)),
                "keep {keep}: {left:?}"
            );
            assert_eq!(
                left.len(),
                good.len() + keep as usize,
                "keep {keep}: {left:?}"
            );
            assert!(empty[10 - keep as usize..]
                .iter()
                .all(|name| left.contains(name)));
            // Taken: what the job's report says.
            let said = taken().unwrap();
            let row = &said["apps"][root.to_string_lossy().as_ref()];
            assert_eq!(row["count"], good.len(), "{said}");
            assert_eq!(row["origins"], json!(["a".repeat(32)]));
            // The owner restored from them, or said they may go: normal retention again.
            release(&data, "apps", &["a".repeat(32)]).unwrap();
            let after = Held::new("apps", new, &data);
            let last = publish(&root, &after.stamp(), keep, &after);
            let left = names(&root);
            assert_eq!(left.len(), keep as usize, "keep {keep}: {left:?}");
            assert!(left.contains(&last));
            let _ = fs::remove_dir_all(data);
        }
    }

    /// Backups made by rc.12 and earlier record no origin: those made before the apps
    /// drive's filesystem came into being are held, those made since are this drive's.
    #[test]
    fn earlier_releases_backups_are_judged_by_when_the_drive_came_into_being() {
        let data = scratch("earlier");
        let root = data.join("hdd");
        common::directory(&root, 0o700).unwrap();
        for name in ["snapshot-1000000000-1", "snapshot-3000000000-1"] {
            common::directory(&root.join(name), 0o700).unwrap();
            fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
        }
        let now = Origin {
            id: "b".repeat(32),
            since: 2000.0,
        };
        let held = Held::new("apps", now, &data);
        assert_eq!(
            held.snapshots_reported(&root).unwrap(),
            ["snapshot-1000000000-1"]
        );
        assert_eq!(
            taken().unwrap()["apps"][root.to_string_lossy().as_ref()]["origins"],
            json!([EARLIER])
        );
        let _ = fs::remove_dir_all(data);
    }

    /// A full drive: making room never removes a backup from before the new drive, and
    /// when only removing them would make the room, the backup fails and says they are
    /// what takes it, and that they are kept.
    #[test]
    fn making_room_never_takes_the_backups_from_before() {
        let data = scratch("room");
        let root = data.join("hdd");
        common::directory(&root, 0o700).unwrap();
        let before = Held::new(
            "apps",
            Origin {
                id: "a".repeat(32),
                since: 0.0,
            },
            &data,
        );
        let good = [
            publish(&root, &before.stamp(), 3, &before),
            publish(&root, &before.stamp(), 3, &before),
        ];
        let after = Held::new(
            "apps",
            Origin {
                id: "b".repeat(32),
                since: 0.0,
            },
            &data,
        );
        let empty = publish(&root, &after.stamp(), 3, &after);
        let newer = publish(&root, &after.stamp(), 3, &after);
        let kept = after.snapshots_reported(&root).unwrap();
        assert_eq!(kept, good);
        let room = |_: u128| "short of room".to_string();
        let short = crate::backup::make_room(&root, u128::MAX, &kept, &room)
            .map_err(|short| after.taking_room(short, &root, &kept))
            .unwrap_err()
            .to_string();
        assert!(
            short.contains("2 backups from before the apps drive was replaced"),
            "{short}"
        );
        assert!(
            short.contains("are kept until you restore from them"),
            "{short}"
        );
        assert_eq!(
            names(&root),
            [
                good[0].clone(),
                good[1].clone(),
                empty.clone(),
                newer.clone()
            ]
        );
        // Enough room by removing a new drive's older backup: only that one goes.
        let free = common::free_bytes(&root).unwrap();
        let removed = crate::backup::make_room(&root, free + 1, &kept, &room).unwrap_or_default();
        assert!(removed.is_empty() || removed == [empty], "{removed:?}");
        assert!(good.iter().all(|name| root.join(name).is_dir()));
        let _ = taken();
        let _ = fs::remove_dir_all(data);
    }
}
