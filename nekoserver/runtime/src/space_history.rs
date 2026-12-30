//! How full each drive was, one reading a day, for the forecast (space_forecast.rs).
//!
//! `space.json`, beside the collector's own state:
//! `{"drives": {"<filesystem UUID>": {"name": "media_hdd", "days": [[day, total, used, own], …]}},
//! "events": [[day, job], …]}`. `day` counts the calendar days of this server since 1970-01-01, and the
//! sizes are bytes. `own` is what NekoServer's monthly and update snapshots take of `used`:
//! they grow for a few months and then stop, which is not the household's own growth. An event
//! is a change on the Drives page (its job's name) that moved or deleted files.
use crate::{
    common::{self, Result},
    maintenance,
    words::filled,
};
use chrono::{DateTime, Datelike, Local, NaiveDate, NaiveTime};
use serde_json::{json, Value};
use std::{fs, path::Path};

const FILE: &str = "space.json";
/// Where a file that can't be read is moved, so that counting can start again. Only the last
/// one is kept.
const DAMAGED: &str = "space.json.damaged";
/// Far more than KEPT_DRIVES drives with KEPT_DAYS readings each take.
const READ_LIMIT: usize = 4_000_000;
/// Days a reading is kept, and a drive that is no longer here.
const KEPT_DAYS: i64 = 400;
/// The most drives kept, those read last first.
const KEPT_DRIVES: usize = 20;
/// Days the newest reading may lie ahead of today (a clock a little off). Further ahead, the
/// clock was wrong and was put back: the readings from the future go.
const CLOCK_AHEAD: i64 = 2;

/// A filesystem as it is now. One that holds both the apps and the films is one of these.
#[derive(Debug, PartialEq)]
pub struct Filesystem {
    pub uuid: String,
    /// The first role it has: "os", "data_ssd", "media_hdd" or an Extra drive's ("d3").
    pub name: String,
    /// Every role it has, the first one too.
    pub roles: Vec<String>,
    pub total: u64,
    pub used: u64,
}

/// The time of day from which the day's reading is taken: the night's tasks have usually
/// ended by then.
fn morning() -> NaiveTime {
    NaiveTime::from_hms_opt(6, 30, 0).unwrap_or_default()
}
pub fn day_number(day: NaiveDate) -> i64 {
    i64::from(day.num_days_from_ce() - NaiveDate::default().num_days_from_ce())
}

/// The filesystems that answered just now, from the dashboard's own rows (`disks`: space and
/// state; `mounted`: the UUID and the folder of each). `uuid_at` names the filesystem at a
/// folder, for the system drive, whose UUID the settings don't hold. One without any
/// UUID is left out: its readings could not be told from another drive's.
pub fn filesystems(
    disks: &Value,
    mounted: &[Value],
    uuid_at: &dyn Fn(&Path) -> Option<String>,
) -> Vec<Filesystem> {
    let mut found: Vec<Filesystem> = vec![];
    for place in mounted {
        let row = disks
            .as_array()
            .into_iter()
            .flatten()
            .find(|row| row["id"] == place["id"]);
        let space = row.and_then(|row| Some((row["total"].as_u64()?, row["used"].as_u64()?)));
        let Some((total, used)) = space else {
            continue;
        };
        let saved = place["uuid"].as_str().filter(|uuid| !uuid.is_empty());
        let uuid = match saved {
            Some(uuid) => Some(uuid.to_string()),
            None => uuid_at(Path::new(place["mount"].as_str().unwrap_or(""))),
        };
        let Some(uuid) = uuid else {
            continue;
        };
        let role = place["id"].as_str().unwrap_or("").to_string();
        if let Some(known) = found.iter_mut().find(|f| f.uuid == uuid) {
            known.roles.push(role);
            continue;
        }
        found.push(Filesystem {
            uuid,
            name: role.clone(),
            roles: vec![role],
            total,
            used,
        });
    }
    found
}
/// The UUID of the filesystem open at `folder`, by the kernel's own list.
pub fn uuid_at(folder: &Path) -> Option<String> {
    let entry = common::mount_table_entry(folder)?;
    let (uuid, _) = entry.split_once(' ')?;
    (!uuid.is_empty()).then(|| uuid.to_string())
}

/// What NekoServer's own snapshots take on the media drive: the sizes of the few archives in
/// each snapshot's folder.
pub fn own_snapshots(media: &Path) -> u64 {
    let monthly = maintenance::monthly_runs(media).unwrap_or_default();
    let updates = maintenance::update_runs(media).unwrap_or_default();
    let folders = [
        (maintenance::MONTHLY_FOLDER, monthly),
        (maintenance::UPDATE_FOLDER, updates),
    ];
    let runs = folders
        .iter()
        .flat_map(|(folder, runs)| runs.iter().map(move |run| media.join(folder).join(run)));
    runs.map(|run| files_in(&run)).sum()
}
/// The size of the files in `folder` itself.
pub fn files_in(folder: &Path) -> u64 {
    let entries = fs::read_dir(folder).into_iter().flatten().flatten();
    entries
        .filter_map(|entry| entry.metadata().ok())
        .filter(fs::Metadata::is_file)
        .map(|file| file.len())
        .sum()
}

/// The Drives page's jobs that put files on a drive or take them away: what they change in a
/// week says nothing of how fast the household fills it.
const MOVES_FILES: [&str; 6] = [
    "move",
    "back",
    "delete_old",
    "mirror_add",
    "retry",
    "give_up",
];
/// The day and the name of the Drives page's last job (its result), when it moved files.
/// It counts also when it failed: part of the files may have moved.
fn moved_files(result: &Value) -> Option<(i64, &str)> {
    let job = result["job"].as_str()?;
    let ended = DateTime::from_timestamp(result["finished_at"].as_f64()? as i64, 0)?;
    let day = day_number(ended.with_timezone(&Local).date_naive());
    MOVES_FILES.contains(&job).then_some((day, job))
}

/// Takes the day's reading of each filesystem that has none yet, and notes with it the
/// Drives page's last job (`moved`). `own` gives what NekoServer's snapshots take on a
/// filesystem; it is asked only for a reading that is due.
fn read_today(
    folder: &Path,
    seen: &[Filesystem],
    own: &dyn Fn(&Filesystem) -> u64,
    moved: Option<(i64, &str)>,
    now: DateTime<Local>,
) -> Result<()> {
    if now.time() < morning() {
        return Ok(());
    }
    let today = day_number(now.date_naive());
    let mut history = saved(folder)?;
    let mut due = false;
    for filesystem in seen {
        let drive = &mut history["drives"][filesystem.uuid.as_str()];
        let mut days = drive["days"].as_array().cloned().unwrap_or_default();
        if days
            .last()
            .is_some_and(|row| day_of(row) > today + CLOCK_AHEAD)
        {
            days.retain(|row| day_of(row) <= today);
        }
        if days.last().is_some_and(|row| day_of(row) >= today) {
            continue;
        }
        days.retain(|row| day_of(row) > today - KEPT_DAYS);
        days.push(json!([
            today,
            filesystem.total,
            filesystem.used,
            own(filesystem)
        ]));
        *drive = json!({"name": filesystem.name, "days": days});
        due = true;
    }
    if !due {
        return Ok(());
    }
    drop_old_drives(&mut history, today);
    note_event(&mut history, moved, today);
    common::atomic_json(&folder.join(FILE), &history)
}
/// Adds the Drives page's job once, and drops the events older than the readings.
fn note_event(history: &mut Value, moved: Option<(i64, &str)>, today: i64) {
    let Some(events) = history["events"].as_array_mut() else {
        return;
    };
    events.retain(|event| day_of(event) > today - KEPT_DAYS);
    if let Some((day, job)) = moved {
        let event = json!([day, job]);
        if !events.contains(&event) {
            events.push(event);
        }
    }
}
fn day_of(row: &Value) -> i64 {
    row[0].as_i64().unwrap_or(0)
}
/// The history as the forecast reads it: None when there is none, or it can't be read.
pub fn kept(folder: &Path) -> Option<Value> {
    let history = common::json(&folder.join(FILE), READ_LIMIT);
    (history["drives"].is_object() && history["events"].is_array()).then_some(history)
}
/// The history kept so far, or an empty one. A file that can't be read is set aside.
fn saved(folder: &Path) -> Result<Value> {
    if let Some(history) = kept(folder) {
        return Ok(history);
    }
    let file = folder.join(FILE);
    if file.exists() {
        fs::rename(&file, folder.join(DAMAGED))?;
    }
    Ok(json!({"drives": {}, "events": []}))
}
/// Drives not read for KEPT_DAYS go, and those beyond KEPT_DRIVES, so the file never grows
/// without end.
fn drop_old_drives(history: &mut Value, today: i64) {
    let Some(drives) = history["drives"].as_object_mut() else {
        return;
    };
    let last = |drive: &Value| {
        let days = drive["days"].as_array();
        days.and_then(|days| days.last()).map_or(0, day_of)
    };
    drives.retain(|_, drive| last(drive) > today - KEPT_DAYS);
    let mut newest: Vec<(i64, String)> = drives
        .iter()
        .map(|(uuid, drive)| (last(drive), uuid.clone()))
        .collect();
    newest.sort_by(|a, b| b.cmp(a));
    for (_, uuid) in newest.iter().skip(KEPT_DRIVES) {
        drives.remove(uuid);
    }
}
/// The collector's part: the reading of the day, from its own rows (`status`). `backups`:
/// the drive the backups are on. A failure is only logged: the dashboard's readings matter
/// more.
pub fn note(
    folder: &Path,
    status: &Value,
    mounted: &[Value],
    (media, backups): (&Path, &str),
    now: f64,
) {
    let Some(now) = DateTime::from_timestamp(now as i64, 0) else {
        return;
    };
    let seen = filesystems(&status["storage"], mounted, &uuid_at);
    let moved = moved_files(&status["storage_job"]["result"]);
    let own = |filesystem: &Filesystem| {
        if filesystem.roles.iter().any(|role| role == backups) {
            own_snapshots(media)
        } else {
            0
        }
    };
    if let Err(e) = read_today(folder, &seen, &own, moved, now.with_timezone(&Local)) {
        println!(
            "{}",
            filled(
                "The day's free space of the drives was not saved: {error}",
                &[("error", &e)]
            )
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::{Days, TimeZone};
    use std::path::PathBuf;

    const TB: u64 = 1_000_000_000_000;

    fn scratch(name: &str) -> PathBuf {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-space-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }
    fn media(used: u64) -> Filesystem {
        Filesystem {
            uuid: "uuid-media".into(),
            name: "media_hdd".into(),
            roles: vec!["media_hdd".into()],
            total: 4 * TB,
            used,
        }
    }
    fn at(day: u32, hour: u32, minute: u32) -> DateTime<Local> {
        Local
            .with_ymd_and_hms(2027, 1, day, hour, minute, 0)
            .unwrap()
    }
    fn days(folder: &Path, uuid: &str) -> Vec<Value> {
        let history = common::json(&folder.join(FILE), READ_LIMIT);
        let kept = history["drives"][uuid]["days"].as_array();
        kept.cloned().unwrap_or_default()
    }
    fn take(folder: &Path, used: u64, now: DateTime<Local>) {
        read_today(folder, &[media(used)], &|_| 7, None, now).unwrap();
    }

    #[test]
    fn each_drive_gets_one_reading_a_day_after_the_nights_tasks() {
        let folder = scratch("daily");
        take(&folder, TB, at(4, 6, 29));
        assert!(!folder.join(FILE).exists(), "the night is not over");
        take(&folder, TB, at(4, 6, 30));
        take(&folder, 2 * TB, at(4, 18, 0));
        take(&folder, 2 * TB, at(5, 7, 0));
        let first = day_number(NaiveDate::from_ymd_opt(2027, 1, 4).unwrap());
        assert_eq!(first, 20_822);
        assert_eq!(
            days(&folder, "uuid-media"),
            [
                json!([first, 4 * TB, TB, 7]),
                json!([first + 1, 4 * TB, 2 * TB, 7])
            ]
        );
        let history = common::json(&folder.join(FILE), READ_LIMIT);
        assert_eq!(history["drives"]["uuid-media"]["name"], "media_hdd");
        assert_eq!(history["events"], json!([]));
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn a_drive_connected_later_in_the_day_still_gets_its_reading() {
        let folder = scratch("later");
        take(&folder, TB, at(4, 7, 0));
        let extra = Filesystem {
            uuid: "uuid-d3".into(),
            name: "d3".into(),
            ..media(5)
        };
        read_today(&folder, &[media(TB), extra], &|_| 0, None, at(4, 12, 0)).unwrap();
        assert_eq!(days(&folder, "uuid-media").len(), 1);
        assert_eq!(days(&folder, "uuid-d3").len(), 1);
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn the_file_never_grows_without_end() {
        let folder = scratch("bounded");
        let start = at(4, 12, 0);
        for day in 0..(KEPT_DAYS as u64 + 30) {
            take(&folder, TB, start + Days::new(day));
        }
        assert_eq!(days(&folder, "uuid-media").len(), KEPT_DAYS as usize);
        let size = fs::metadata(folder.join(FILE)).unwrap().len();
        assert!(size < 20_000, "{size} bytes for one drive");
        // Other drives, long after: the first one goes, and only the newest stay.
        let later = start + Days::new(2 * KEPT_DAYS as u64);
        let many: Vec<Filesystem> = (0..KEPT_DRIVES + 5)
            .map(|n| Filesystem {
                uuid: format!("uuid-{n}"),
                ..media(1)
            })
            .collect();
        read_today(&folder, &many, &|_| 0, None, later).unwrap();
        let history = common::json(&folder.join(FILE), READ_LIMIT);
        assert_eq!(history["drives"].as_object().unwrap().len(), KEPT_DRIVES);
        assert!(history["drives"]["uuid-media"].is_null());
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn readings_of_a_clock_that_was_ahead_go_once_it_is_right_again() {
        let folder = scratch("clock");
        take(&folder, TB, at(4, 12, 0));
        take(&folder, TB, at(6, 12, 0));
        // One or two days ahead: nothing is added until the day comes.
        take(&folder, TB, at(5, 12, 0));
        assert_eq!(days(&folder, "uuid-media").len(), 2);
        take(&folder, TB, at(25, 12, 0));
        take(&folder, TB, at(7, 12, 0));
        let kept: Vec<i64> = days(&folder, "uuid-media").iter().map(day_of).collect();
        assert_eq!(kept, [20_822, 20_824, 20_825]);
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn a_damaged_file_is_set_aside_and_counting_starts_again() {
        let folder = scratch("damaged");
        fs::write(folder.join(FILE), "{\"drives\": [").unwrap();
        take(&folder, TB, at(4, 12, 0));
        assert_eq!(days(&folder, "uuid-media").len(), 1);
        assert!(folder.join(DAMAGED).is_file());
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn a_filesystem_with_two_roles_is_read_once_and_one_that_is_away_not_at_all() {
        let disks = json!([
            {"id": "os", "total": 100, "used": 40},
            {"id": "data_ssd", "total": 500, "used": 50},
            {"id": "media_hdd", "total": 500, "used": 50},
            {"id": "d3", "total": null, "used": null},
            {"id": "d4", "total": 9, "used": 1}
        ]);
        let mounted = [
            json!({"id": "os", "uuid": "", "mount": "/"}),
            json!({"id": "data_ssd", "uuid": "one", "mount": "/srv/nekoserver"}),
            json!({"id": "media_hdd", "uuid": "one", "mount": "/mnt/nekoserver-media"}),
            json!({"id": "d3", "uuid": "three", "mount": "/mnt/d3"}),
            json!({"id": "d4", "uuid": "", "mount": "/mnt/d4"}),
        ];
        let system = |folder: &Path| (folder == Path::new("/")).then(|| "root".to_string());
        let found = filesystems(&disks, &mounted, &system);
        let said: Vec<(&str, &str, u64)> = found
            .iter()
            .map(|f| (f.uuid.as_str(), f.name.as_str(), f.used))
            .collect();
        assert_eq!(said, [("root", "os", 40), ("one", "data_ssd", 50)]);
        assert_eq!(found[1].roles, ["data_ssd", "media_hdd"]);
    }
    #[test]
    fn a_change_on_the_drives_page_is_noted_once_with_the_days_reading() {
        let folder = scratch("events");
        let ended = at(3, 20, 0).timestamp();
        let result = |job: &str| json!({"job": job, "finished_at": ended, "state": "done"});
        assert_eq!(moved_files(&result("look")), None);
        assert_eq!(
            moved_files(&json!({"job": "move", "finished_at": null})),
            None
        );
        let moving = result("move");
        let moved = moved_files(&moving);
        assert_eq!(moved, Some((20_821, "move")));
        for day in [4, 5] {
            read_today(&folder, &[media(TB)], &|_| 0, moved, at(day, 12, 0)).unwrap();
        }
        assert_eq!(kept(&folder).unwrap()["events"], json!([[20_821, "move"]]));
        let later = at(5, 12, 0) + Days::new(KEPT_DAYS as u64);
        read_today(&folder, &[media(TB)], &|_| 0, None, later).unwrap();
        assert_eq!(kept(&folder).unwrap()["events"], json!([]));
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn the_snapshots_sizes_are_their_archives() {
        let media = scratch("own");
        let monthly = media.join(maintenance::MONTHLY_FOLDER).join("100-1");
        let update = media.join(maintenance::UPDATE_FOLDER).join("200-1");
        let other = media.join(maintenance::MONTHLY_FOLDER).join("notes");
        for (folder, size) in [(&monthly, 10), (&update, 5), (&other, 1000)] {
            fs::create_dir_all(folder).unwrap();
            fs::write(folder.join("data.tar"), vec![0; size]).unwrap();
        }
        assert_eq!(own_snapshots(&media), 15);
        fs::remove_dir_all(&media).unwrap();
    }
}
