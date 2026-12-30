//! What takes the space on each drive, measured once a week at night: the four kinds of
//! files, the backups, each app and Docker, by their fixed folders. No file's name is kept.
//! With it, what the next monthly check and app updates need (next_room.rs).
//!
//! `space-sizes.json`, beside the collector's space.json and in a file of its own, so that
//! the two programs never write one file:
//! `{"weeks": [{"day": n, "used": {"media_hdd": bytes}, "rows": [{"id": "movies", "drive":
//! "media_hdd", "bytes": n}]}], "next": {"reserve": bytes, "unfinished": bytes, "to_come":
//! bytes, "monthly": [{"drive", "bytes", "reserve"}], "updates": {"jellyfin": [...]}}}`.
//! A row's `bytes` is null when its folder took too long.
//!
//! It gives way: it starts only while nothing else is at work (quiet.rs), and ends within
//! seconds of anything else starting. Nothing is written before the end, so one cut off
//! leaves the last measurement.
use crate::{
    apps, backup, backup_here, collect,
    common::{self, Result},
    maintenance::next_room::{self, Ahead},
    quiet,
    space_history::day_number,
    Args,
};
use serde_json::{json, Map, Value};
use std::{
    path::{Path, PathBuf},
    thread,
    time::Duration,
};

const FILE: &str = "space-sizes.json";
/// Far more than KEPT_WEEKS weeks take.
const READ_LIMIT: usize = 2_000_000;
const KEPT_WEEKS: usize = 104;
/// The most one folder may take, in seconds.
const FOLDER_LIMIT: u64 = 30 * 60;
/// How often it looks whether something else is at work now.
const LOOK_EVERY: Duration = Duration::from_secs(15);
/// Days between two measurements at least: one done late in the week does not make the
/// next Sunday's say a week's growth of a day.
const DAYS_BETWEEN: i64 = 4;
/// 1970-01-04 was a Sunday, and days are counted from the 1st.
const FIRST_SUNDAY: i64 = 3;

/// The ids of the rows that are no app's and no kind's.
pub const BACKUPS: &str = "backups";
pub const DOCKER: &str = "docker";
/// How an app's row is told from a kind's.
pub const APP: &str = "app:";

/// The Sunday on `day` or before it.
fn sunday(day: i64) -> i64 {
    day - (day - FIRST_SUNDAY).rem_euclid(7)
}
/// Whether this week's measurement is still to be done.
fn due(last: Option<i64>, today: i64) -> bool {
    // One dated ahead was made while the clock was wrong.
    last.is_none_or(|last| today >= next_day(last) || last > today)
}
/// The first day after `last` a measurement is due on.
pub fn next_day(last: i64) -> i64 {
    (sunday(last) + 7).max(last + DAYS_BETWEEN)
}
/// The measurements so far: None when there are none, or the file can't be read.
pub fn kept(folder: &Path) -> Option<Value> {
    let kept = common::json(&folder.join(FILE), READ_LIMIT);
    kept["weeks"].is_array().then_some(kept)
}
pub fn day_of(week: &Value) -> Option<i64> {
    week["day"].as_i64()
}

/* ---------- what is measured ---------- */

/// One row: its folders are on one drive.
#[derive(Debug, PartialEq)]
struct Part {
    id: String,
    /// The drive's key in the settings' "storage".
    drive: String,
    folders: Vec<PathBuf>,
}
/// The drive a place of the settings' "locations" or "installed" stands for.
fn drive_key(place: &str) -> &str {
    match place {
        "ssd" => "data_ssd",
        "media" => "media_hdd",
        extra => extra,
    }
}
/// The four kinds of files setup has a place for.
const KINDS: [&str; 4] = ["photos", "movies", "music", "cloud"];
fn kinds(cfg: &Value) -> Result<Vec<Part>> {
    let part = |kind: &&str| -> Result<Part> {
        let kind = *kind;
        let fallback = common::SHARED["locations"][kind]["default"].as_str();
        let place = cfg["locations"][kind]
            .as_str()
            .or(fallback)
            .unwrap_or("media");
        let root = common::files_root(cfg, kind)?;
        let folders = common::shared_list(&["locations", kind, "folders"]);
        Ok(Part {
            id: kind.to_string(),
            drive: drive_key(place).to_string(),
            folders: folders.iter().map(|folder| root.join(folder)).collect(),
        })
    };
    KINDS.iter().map(part).collect()
}
/// The apps' own folders: each app of the settings, and Ask Neko's model.
fn app_parts(cfg: &Value, data: &Path) -> Vec<Part> {
    let assistant = (cfg["assistant"]["wanted"] == true).then_some("assistant");
    let chosen = apps::installed(cfg).into_iter().chain(assistant);
    chosen
        .map(|app| Part {
            id: format!("{APP}{app}"),
            drive: drive_key(cfg["installed"][app].as_str().unwrap_or("ssd")).to_string(),
            folders: vec![data.join("appdata").join(app)],
        })
        .collect()
}
/// Everything that gets a row. A folder on another computer (NFS) is left out: reading its
/// tree over the network can take hours.
fn parts(cfg: &Value, data: &Path, media: &Path) -> Result<Vec<Part>> {
    let mut found = kinds(cfg)?;
    found.extend(app_parts(cfg, data));
    found.push(Part {
        id: BACKUPS.into(),
        drive: backup_here::backups_key(cfg).into(),
        folders: ["backups", "photos/archive"].map(|f| media.join(f)).into(),
    });
    found.push(Part {
        id: DOCKER.into(),
        drive: "data_ssd".into(),
        folders: vec![data.join("docker-engine")],
    });
    found.retain(|part| {
        let filesystem = &cfg["storage"][part.drive.as_str()]["fstype"];
        !common::is_nfs(filesystem.as_str().unwrap_or(""))
    });
    Ok(found)
}
/// The folders of other parts that lie inside `part`'s: the music's downloads are in the
/// films' downloads folder, and must not count twice.
fn inside<'a>(part: &Part, all: &'a [Part]) -> Vec<&'a Path> {
    let others = all.iter().filter(|other| other.id != part.id);
    others
        .flat_map(|other| &other.folders)
        .map(PathBuf::as_path)
        .filter(|folder| part.folders.iter().any(|mine| folder.starts_with(mine)))
        .collect()
}
/// The size of `folders` together, without what is mounted in them and without `skip`. One
/// `du` for all of them, so a file with two names in them (a download, and the same film in
/// the library) counts once. None when it took too long; du ends with an error for a file
/// deleted while it looked, and its sizes are still right.
fn size_of(folders: &[PathBuf], skip: &[&Path], seconds: u64) -> Option<u64> {
    let there: Vec<String> = folders
        .iter()
        .filter(|folder| folder.is_dir())
        .map(|folder| folder.display().to_string())
        .collect();
    if there.is_empty() {
        return Some(0);
    }
    let skipped: Vec<String> = skip
        .iter()
        .map(|folder| format!("--exclude={}", folder.display()))
        .collect();
    let options = ["du", "-s", "-x", "-B1", "--apparent-size"].into_iter();
    let args: Vec<&str> = options
        .chain(skipped.iter().map(String::as_str))
        .chain(["--"])
        .chain(there.iter().map(String::as_str))
        .collect();
    let (_, said) = common::command(&args, seconds).ok()?;
    let sizes: Vec<u64> = said
        .lines()
        .filter_map(|line| line.split_whitespace().next()?.parse().ok())
        .collect();
    (!sizes.is_empty()).then(|| sizes.iter().sum())
}
/// How much is used now on each drive of the settings, and on the system drive.
fn used(cfg: &Value, data: &Path, media: &Path) -> Map<String, Value> {
    let main = [
        ("os", Path::new("/")),
        ("data_ssd", data),
        ("media_hdd", media),
    ]
    .map(|(drive, folder)| (drive.to_string(), folder.to_path_buf()));
    let others = common::drives_watched(cfg)
        .into_iter()
        .filter_map(|drive| Some((drive.clone(), common::drive_folder(cfg, &drive)?)));
    main.into_iter()
        .chain(others)
        .filter_map(|(drive, folder)| Some((drive, json!(collect::usage(&folder)?.1))))
        .collect()
}
fn measure(cfg: &Value, data: &Path, media: &Path, today: i64) -> Result<Value> {
    let all = parts(cfg, data, media)?;
    let rows: Vec<Value> = all
        .iter()
        .map(|part| {
            let bytes = size_of(&part.folders, &inside(part, &all), FOLDER_LIMIT);
            json!({"id": part.id, "drive": part.drive, "bytes": bytes})
        })
        .collect();
    Ok(json!({"day": today, "used": used(cfg, data, media), "rows": rows}))
}

/* ---------- the room the next tasks need ---------- */

/// The needs of a task as they are kept, each with the drive it is on: the media drive, the
/// apps drive, or the drive `own` an app is kept on.
fn needs(found: Vec<Ahead>, (data, media): (&Path, &Path), own: &str) -> Value {
    let row = |need: Ahead| {
        let drive = if need.folder == media {
            "media_hdd"
        } else if need.folder == data {
            "data_ssd"
        } else {
            own
        };
        json!({"drive": drive, "bytes": need.bytes, "reserve": need.reserve})
    };
    json!(found.into_iter().map(row).collect::<Vec<_>>())
}
fn next_tasks(cfg: &Value, data: &Path, media: &Path) -> Result<Value> {
    let covered = next_room::apps(cfg)?;
    let (unfinished, to_come) = next_room::monthly_snapshots(cfg, media);
    let mut next = json!({"reserve": next_room::reserve(cfg), "unfinished": unfinished,
        "to_come": to_come, "monthly": [], "updates": {}});
    if covered.is_empty() {
        return Ok(next);
    }
    let monthly = next_room::of_monthly_check(cfg, data, &covered)?;
    next["monthly"] = needs(monthly, (data, media), "");
    for app in &covered {
        let own = cfg["installed"][app.as_str()].as_str().unwrap_or("");
        let found = next_room::of_update(cfg, data, app)?;
        next["updates"][app.as_str()] = needs(found, (data, media), own);
    }
    Ok(next)
}

/* ---------- the command ---------- */

/// Returns once `quiet` says that something else is at work, asked every `pause`.
fn until_busy(quiet: &dyn Fn() -> bool, pause: Duration) {
    while quiet() {
        thread::sleep(pause);
    }
}
/// Ends this program as soon as something else is at work. systemd then ends the `du` it
/// started too (they are one service), and nothing was written yet.
fn give_way(data: PathBuf) {
    thread::spawn(move || {
        until_busy(&|| quiet::now(&data), LOOK_EVERY);
        println!("Another task started, so NekoServer stopped measuring. It tries again later.");
        std::process::exit(0);
    });
}
/// The measurements with this one added.
fn with_week(kept: Option<Value>, week: Value, next: Value) -> Value {
    let mut weeks = kept
        .and_then(|mut kept| kept["weeks"].as_array_mut().map(std::mem::take))
        .unwrap_or_default();
    let today = day_of(&week);
    // Those dated ahead were made while the clock was wrong.
    weeks.retain(|earlier| day_of(earlier) < today);
    weeks.push(week);
    weeks.drain(..weeks.len().saturating_sub(KEPT_WEEKS));
    json!({"weeks": weeks, "next": next})
}
/// `space-measure`: started a few times each night (modules/maintenance.py), it measures
/// once a week.
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::json(&cfgpath, 2_000_000);
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let media = common::mount_path(cfg["media_mount"].as_str().unwrap_or(""))?;
    backup::guard(&cfgpath, &data, &media)?;
    let folder = data.join("dashboard-state");
    let earlier = kept(&folder);
    let last = earlier
        .as_ref()
        .and_then(|kept| day_of(kept["weeks"].as_array()?.last()?));
    let today = day_number(chrono::Local::now().date_naive());
    if !due(last, today) {
        println!("NekoServer has measured what takes the space this week already.");
        return Ok(());
    }
    if !quiet::now(&data) {
        println!("Another task is running, so NekoServer measures what takes the space later.");
        return Ok(());
    }
    give_way(data.clone());
    let week = measure(&cfg, &data, &media, today)?;
    let next = next_tasks(&cfg, &data, &media).unwrap_or_else(|e| {
        println!("{e}");
        Value::Null
    });
    common::directory(&folder, 0o700)?;
    common::atomic_json(&folder.join(FILE), &with_week(earlier, week, next))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{cell::Cell, fs};

    fn scratch(name: &str) -> PathBuf {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-measure-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }
    fn file(path: &Path, size: usize) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, vec![1; size]).unwrap();
    }
    fn settings(root: &Path) -> Value {
        json!({
            "data_mount": root.join("ssd"), "media_mount": root.join("hdd"),
            "storage": {"data_ssd": {"fstype": "ext4"}, "media_hdd": {"fstype": "ext4"}},
            "media": {"services": ["jellyfin"]}, "locations": {"music": "media"}
        })
    }

    #[test]
    fn it_measures_on_a_sunday_or_the_first_night_after() {
        // 1970-01-04 and 2027-01-03 were Sundays.
        assert_eq!((sunday(3), sunday(9), sunday(10)), (3, 3, 10));
        let day = 20_821;
        assert_eq!(sunday(day + 6), day);
        assert!(due(None, day + 3));
        assert!(due(Some(day - 7), day));
        assert!(due(Some(day - 7), day + 1), "Sunday's was missed");
        assert!(!due(Some(day), day) && !due(Some(day), day + 6));
        // The first one on a Friday: not again two days later.
        assert!(!due(Some(day - 2), day) && due(Some(day - 2), day + 2));
        assert_eq!(next_day(day), day + 7);
        assert_eq!(next_day(day - 2), day + 2);
        // Made while the clock was ahead.
        assert!(due(Some(day + 90), day));
    }
    #[test]
    fn a_file_with_two_names_and_a_folder_in_another_kinds_count_once() {
        let root = scratch("once");
        let hdd = root.join("hdd");
        file(&hdd.join("library/downloads/film.mkv"), 100_000);
        fs::create_dir_all(hdd.join("library/movies")).unwrap();
        fs::hard_link(
            hdd.join("library/downloads/film.mkv"),
            hdd.join("library/movies/film.mkv"),
        )
        .unwrap();
        file(&hdd.join("library/downloads/music/song.flac"), 300_000);
        let cfg = settings(&root);
        let week = measure(&cfg, &root.join("ssd"), &hdd, 7).unwrap();
        let bytes = |id: &str| {
            let rows = week["rows"].as_array().unwrap();
            let row = rows.iter().find(|row| row["id"] == id).unwrap();
            assert_eq!(row["drive"], "media_hdd", "{id}");
            row["bytes"].as_u64().unwrap()
        };
        // A folder itself takes some room too.
        let (films, music) = (bytes("movies"), bytes("music"));
        fs::remove_dir_all(&root).unwrap();
        assert!((100_000..200_000).contains(&films), "{films}");
        assert!((300_000..400_000).contains(&music), "{music}");
    }
    #[test]
    fn each_app_and_kind_is_measured_on_the_drive_it_is_on() {
        let root = scratch("drives");
        let mut cfg = settings(&root);
        cfg["storage"]["d3"] = json!({"fstype": "ext4"});
        cfg["storage"]["d4"] = json!({"fstype": "nfs4"});
        cfg["installed"] = json!({"jellyfin": "d3"});
        cfg["locations"] = json!({"movies": "d4", "backups": "d3"});
        let found = parts(&cfg, &root.join("ssd"), &root.join("hdd")).unwrap();
        let on: Vec<(&str, &str)> = found
            .iter()
            .map(|part| (part.id.as_str(), part.drive.as_str()))
            .collect();
        fs::remove_dir_all(&root).unwrap();
        assert_eq!(
            on,
            [
                ("photos", "data_ssd"),
                ("music", "data_ssd"),
                ("cloud", "media_hdd"),
                ("app:jellyfin", "d3"),
                ("backups", "d3"),
                ("docker", "data_ssd")
            ]
        );
    }
    #[test]
    fn a_folder_that_takes_too_long_has_no_size() {
        let root = scratch("slow");
        file(&root.join("a/file"), 10);
        assert_eq!(size_of(&[root.join("a")], &[], 0), None);
        assert_eq!(size_of(&[root.join("not-there")], &[], 0), Some(0));
        fs::remove_dir_all(&root).unwrap();
    }
    #[test]
    fn the_measurement_stops_when_a_backup_starts() {
        let looks = Cell::new(0);
        let quiet = || {
            looks.set(looks.get() + 1);
            looks.get() < 4
        };
        until_busy(&quiet, Duration::from_millis(1));
        assert_eq!(looks.get(), 4);
    }
    #[test]
    fn the_file_never_grows_without_end() {
        let mut kept = None;
        for week in 0..KEPT_WEEKS as i64 + 10 {
            kept = Some(with_week(kept, json!({"day": week * 7}), Value::Null));
        }
        let weeks = kept.as_ref().unwrap()["weeks"].as_array().unwrap().clone();
        assert_eq!(weeks.len(), KEPT_WEEKS);
        assert_eq!(day_of(&weeks[0]), Some(70));
        // One made while the clock was ahead goes with the next.
        let after = with_week(kept, json!({"day": 100}), Value::Null);
        let days: Vec<i64> = after["weeks"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(day_of)
            .collect();
        assert_eq!(days, [70, 77, 84, 91, 98, 100]);
    }
    #[test]
    fn a_need_names_the_drive_it_is_on() {
        let (data, media) = (Path::new("/srv/n"), Path::new("/mnt/m"));
        let need = |folder: &str, reserve: bool| Ahead {
            folder: folder.into(),
            bytes: 5,
            reserve,
        };
        let found = vec![
            need("/srv/n", true),
            need("/mnt/m", true),
            need("/mnt/nekoserver-drives/d3/nekoserver", false),
        ];
        assert_eq!(
            needs(found, (data, media), "d3"),
            json!([{"drive": "data_ssd", "bytes": 5, "reserve": true},
                {"drive": "media_hdd", "bytes": 5, "reserve": true},
                {"drive": "d3", "bytes": 5, "reserve": false}])
        );
    }
}
