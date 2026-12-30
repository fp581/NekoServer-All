//! What the page about a broken or missing drive is told (dashboard/app.js, renderBroken):
//! which drive it is, what was on it, and which copies of that NekoServer knows of.
//!
//! The page may never promise a file, so each copy says only what is known of it: a backup
//! on a connected drive is found there by its name and date, and one on the USB backup
//! drive, in a Family Nest or on backup cards is known from its last finished run. What is
//! really on the USB backup drive is looked at by the Restore page's own job, on request.
//!
//! A drive that is gone is remembered (MEMORY): after setup has put another one in its
//! place, nothing else says what was on it, and that is when its files are brought back.
//! Nothing here changes a drive or its files.
use crate::{
    apps, backup_here,
    common::{self, Result, SHARED},
    drives,
    known_drives::{self, text},
    nest::{self, Place},
};
use serde_json::{json, Value};
use std::{cell::OnceCell, path::Path};

/// The drives that are gone, in the collector's own folder on the system drive: it must be
/// there when the apps drive is the one that is gone.
const MEMORY: &str = "/var/lib/nekoserver-drives/lost.json";
const FORMAT: &str = "neko-lost-drives-v1";
const READ_LIMIT: usize = 1_000_000;
/// How long the page goes on saying how to bring the files back once a drive was replaced.
const AFTER_REPLACED: f64 = 30.0 * 86_400.0;
/// The apps' settings and logins, beside the kinds of files.
const APPS: &str = "apps";
/// Where the nightly backups of the apps' settings are on the media drive.
const APP_NIGHTS: &str = "backups/media-applications";
/// What a drive that is gone is (`state` in its row).
const MISSING: &str = "missing";
/// It lost one of the drives its files are spread over, without a second copy.
const ARRAY: &str = "array";
/// It is in a network storage box.
const NAS: &str = "nas";
/// It was gone, and the settings name another drive now, or none.
const REPLACED: &str = "replaced";

fn rows(list: &Value) -> impl Iterator<Item = &Value> {
    list.as_array().into_iter().flatten()
}
/// The place ("ssd", "media", "d3") of a drive of the settings ("data_ssd", "media_hdd", "d3").
fn place_of(id: &str) -> &str {
    match id {
        "data_ssd" => "ssd",
        "media_hdd" => "media",
        extra => extra,
    }
}
fn place_words(place: &str) -> String {
    drives::drive_words(place).unwrap_or_default()
}
fn uuid_of<'a>(cfg: &'a Value, id: &str) -> &'a str {
    text(&cfg["storage"][id]["uuid"])
}

type PairedNest = (String, String, Value);

/// One reading of the collector, as this module needs it.
struct World<'a> {
    cfg: &'a Value,
    /// The reading so far: its drives, disks, mirrors, backups, cards and kinds of files.
    s: &'a Value,
    /// The note of the known drives, and the health readings (known_drives.rs).
    note: &'a Value,
    smart: &'a Value,
    /// When the newest copy of a backup job was made, looked for on the backups' drive. None
    /// when it has none, or is not connected.
    newest: &'a dyn Fn(&str) -> Option<f64>,
    /// Each paired nest: its id here, whose it is, and its backups, newest first.
    nests: &'a [PairedNest],
    now: f64,
}

/// The rows for the page. Asked for every minute: the nests are read, and the note of what
/// is gone is written, only when there is something to say.
pub fn reading(cfg: &Value, s: &Value, smart: &Value, now: f64) -> Vec<Value> {
    let memory = Path::new(MEMORY);
    let before = remembered(memory);
    let note = known_drives::read_note(Path::new(known_drives::NOTE));
    // Looked at once, and only when a drive is gone.
    let backups_here = OnceCell::new();
    let newest = |job: &str| {
        backups_here
            .get_or_init(|| backup_here::connected(cfg))
            .then(|| backup_here::newest_copy(cfg, job))
            .flatten()
    };
    let mut world = World {
        cfg,
        s,
        note: &note,
        smart,
        newest: &newest,
        nests: &[],
        now,
    };
    let known = gone_drives(&world, &before);
    if known != before {
        if let Err(why) = remember(memory, &known) {
            eprintln!("The drives that are gone could not be noted: {why}");
        }
    }
    if known.is_empty() {
        return Vec::new();
    }
    let nests = nests_now(cfg);
    world.nests = &nests;
    told(&world, &known)
}
fn remembered(path: &Path) -> Vec<Value> {
    let found = common::json(path, READ_LIMIT);
    if found["format"] == FORMAT {
        rows(&found["drives"]).cloned().collect()
    } else {
        Vec::new()
    }
}
fn remember(path: &Path, drives: &[Value]) -> Result<()> {
    common::atomic_json(path, &json!({"format": FORMAT, "drives": drives}))
}
/// The nests this server is paired with, each with the list of its backups as last read.
fn nests_now(cfg: &Value) -> Vec<PairedNest> {
    if cfg["nest"]["enabled"] != true {
        return Vec::new();
    }
    let settings = nest::read(Path::new(nest::fact("settings")));
    let Ok(place) = Place::from_settings(&settings) else {
        return Vec::new();
    };
    let one = |id: String| {
        let nest = place.for_nest(&id);
        let invite = nest::client::paired(&nest)?;
        let listed = nest::read(&nest.client_file("snapshots.json"));
        Some((id, invite.from, listed["snapshots"].clone()))
    };
    place.nests().into_iter().filter_map(one).collect()
}

/// The drives that are gone now, with what was known of each `before`, then those whose place
/// another drive has taken since.
fn gone_drives(world: &World, before: &[Value]) -> Vec<Value> {
    let mut found: Vec<Value> = rows(&world.s["storage"])
        .filter_map(|drive| gone_now(world, drive))
        .map(|row| as_known(row, before))
        .collect();
    let others = before.iter().filter(|old| {
        !found
            .iter()
            .any(|row| row["id"] == old["id"] && row["uuid"] == old["uuid"])
    });
    let others: Vec<Value> = others.filter_map(|old| gone_before(world, old)).collect();
    found.extend(others);
    found
}
/// The row of a drive of the settings when it is gone.
fn gone_now(world: &World, drive: &Value) -> Option<Value> {
    let id = text(&drive["id"]);
    if id == "os" {
        return None;
    }
    let array = array_without_copies(world, id);
    let missing = drive["status"] == "missing";
    let state = match array {
        _ if missing && drive["network"] == true => NAS,
        Some(_) => ARRAY,
        None if missing => MISSING,
        None => return None,
    };
    Some(json!({
        "id": id, "name": drive["name"], "uuid": uuid_of(world.cfg, id), "state": state,
        "since": world.now, "disks": disks_of(world, id, array),
        "encrypted": noted_here(world, id).is_some_and(|noted| noted["encrypted"] == true),
        "array": array.map(|a| a["id"].clone()),
        "kinds": kinds_on(world, id), "apps": apps_on(world.cfg, id),
    }))
}
/// The array under the drive `id` that spread its files without a second copy and lost a
/// drive. One that is not open any more is known by what the note says it held.
fn array_without_copies<'a>(world: &World<'a>, id: &str) -> Option<&'a Value> {
    let holds = |list: &Value| rows(list).any(|held| held == id);
    rows(&world.s["arrays"]).find(|a| {
        let noted = &world.note["arrays"][text(&a["known_as"])]["holds"];
        a["no_copies"] == true && a["status"] == "degraded" && (holds(&a["holds"]) || holds(noted))
    })
}
/// The note of the drive `id`. None when it is of the drive that had this place before.
fn noted_here<'a>(world: &World<'a>, id: &str) -> Option<&'a Value> {
    Some(&world.note["drives"][id]).filter(|noted| noted["uuid"] == uuid_of(world.cfg, id))
}
/// The disks to name. None when the note is of the drive that had this place before.
fn disks_of(world: &World, id: &str, array: Option<&Value>) -> Value {
    let failed = array.map(|a| &a["failed"]);
    if let Some(failed) = failed.filter(|f| f.is_array()) {
        return failed.clone();
    }
    let Some(noted) = noted_here(world, id) else {
        return json!([]);
    };
    let connected: Vec<Value> = rows(&world.s["disks"]).cloned().collect();
    json!(known_drives::disks_under(noted, &connected, world.smart))
}
/// `row` as it was first seen: since when it is gone, and how big its files were. A look at
/// the drives while it is away finds none of them.
fn as_known(mut row: Value, before: &[Value]) -> Value {
    let same = |old: &&Value| old["id"] == row["id"] && old["uuid"] == row["uuid"];
    let Some(old) = before.iter().find(same) else {
        return row;
    };
    row["since"] = old["since"].clone();
    for kind in row["kinds"].as_array_mut().into_iter().flatten() {
        let earlier = rows(&old["kinds"])
            .find(|k| k["folder"] == kind["folder"] && k["bytes"].as_u64().is_some());
        if let Some(earlier) = earlier {
            kind["bytes"] = earlier["bytes"].clone();
            kind["measured_at"] = earlier["measured_at"].clone();
        }
    }
    row
}
/// A drive that was gone and is not now: None once it is connected again, or was replaced a
/// while ago. One that is there but not open yet stays noted as it was.
fn gone_before(world: &World, old: &Value) -> Option<Value> {
    let id = text(&old["id"]);
    if uuid_of(world.cfg, id) == text(&old["uuid"]) {
        let row = rows(&world.s["storage"]).find(|d| d["id"] == id);
        return row
            .filter(|d| d["status"] != "mounted")
            .map(|_| old.clone());
    }
    let held_files = rows(&old["kinds"]).any(|k| k["made"] != true && k["kind"] != "backups");
    let held_apps = rows(&old["apps"]).next().is_some();
    let at = old["replaced_at"].as_f64().unwrap_or(world.now);
    if !(held_files || held_apps) || world.now - at > AFTER_REPLACED {
        return None;
    }
    let mut row = old.clone();
    row["state"] = json!(REPLACED);
    row["replaced_at"] = json!(at);
    Some(row)
}

/// Whether this server has files of `kind`: its app is installed.
fn has_kind(cfg: &Value, kind: &str) -> bool {
    match kind {
        "photos" => common::immich_wanted(cfg),
        // Closed while files of an earlier lost drive are still to come back.
        "cloud" => cfg["nextcloud"]["enabled"] == true || cfg["nextcloud"]["closed"] == true,
        "movies" | "music" => {
            let installed = apps::installed(cfg);
            rows(&SHARED["apps"])
                .filter(|app| installed.contains(&text(&app["id"])))
                .any(|app| rows(&app["groups"]).any(|group| group == kind))
        }
        _ => true,
    }
}
/// What was on the drive `id`: each kind of files that has its place there, then each folder
/// the Media folders page made on it.
fn kinds_on(world: &World, id: &str) -> Vec<Value> {
    let place = place_of(id);
    let placed = kinds_here(world).filter(|k| k["place"] == place).map(|k| {
        let bytes = k["bytes"].as_u64().filter(|bytes| *bytes > 0);
        json!({"kind": k["kind"], "words": k["words"], "bytes": bytes,
            "measured_at": bytes.map(|_| k["measured_at"].clone()),
            "folder": folder_of(world.cfg, text(&k["kind"]))})
    });
    placed.chain(made_folders(world.cfg, id)).collect()
}
fn kinds_here<'a>(world: &World<'a>) -> impl Iterator<Item = &'a Value> {
    let cfg = world.cfg;
    rows(&world.s["data_kinds"]).filter(move |k| has_kind(cfg, text(&k["kind"])))
}
fn made_folders(cfg: &Value, id: &str) -> Vec<Value> {
    let mut found = Vec::new();
    for (kind, row) in cfg["placement"].as_object().into_iter().flatten() {
        for entry in rows(&row["extra"]).filter(|entry| entry["made"] == id) {
            found.push(
                json!({"kind": kind, "words": crate::storage::kind_name(kind),
                "folder": entry["path"], "made": true}),
            );
        }
    }
    found
}
/// Where a kind of files is, as a nest's backup names it. None for the backups.
fn folder_of(cfg: &Value, kind: &str) -> Option<String> {
    let folder = rows(&SHARED["locations"][kind]["folders"])
        .next()?
        .as_str()?;
    let root = common::files_root(cfg, kind).ok()?;
    Some(root.join(folder).display().to_string())
}
/// The apps whose settings were on the drive, by name.
fn apps_on(cfg: &Value, id: &str) -> Vec<&'static str> {
    let own_drive = |app: &str| cfg["installed"][app].as_str().unwrap_or("ssd");
    apps::installed(cfg)
        .into_iter()
        .filter(|app| own_drive(app) == place_of(id))
        .map(apps::app_name)
        .collect()
}

/// The remembered drives as the page shows them, each with the copies known of now.
fn told(world: &World, gone: &[Value]) -> Vec<Value> {
    let away: Vec<&str> = gone
        .iter()
        .filter(|row| row["state"] != REPLACED)
        .map(|row| place_of(text(&row["id"])))
        .collect();
    let safe: Vec<Value> = kinds_here(world)
        .filter(|k| !away.contains(&text(&k["place"])))
        .map(|k| json!({"words": k["words"], "drive": k["place_words"]}))
        .collect();
    let reports = rows(&world.s["storage"])
        .any(|drive| drive["id"] == "data_ssd" && drive["status"] == "mounted");
    let shown = |row: &Value| {
        let mut row = row.clone();
        for kind in row["kinds"].as_array_mut().into_iter().flatten() {
            let copies = copies_of(world, text(&kind["kind"]), text(&kind["folder"]), &away);
            kind["copies"] = json!(copies);
        }
        let settings = Path::new(text(&world.cfg["media_mount"])).join(APP_NIGHTS);
        row["app_copies"] = json!(copies_of(world, APPS, &settings.to_string_lossy(), &away));
        if row["id"] == "data_ssd" {
            row["apps_back"] = json!(apps_back(world, &row["apps"]));
        }
        row["safe"] = json!(safe);
        // The reports of the backups are on the apps drive.
        row["reports"] = json!(reports);
        row
    };
    gone.iter().map(shown).collect()
}
/// For the apps drive, which holds the programs that read a backup: when the newest nightly copy
/// of each app was made, by its name on the backups' drive. No backup is opened. Null when there
/// is none, or that drive is not connected.
fn apps_back(world: &World, apps: &Value) -> Vec<Value> {
    let drive = place_words(backup_here::backups_key(world.cfg));
    let made = |app: &Value| {
        let job = if text(app) == apps::app_name("immich") {
            "database"
        } else {
            "applications"
        };
        (world.newest)(job).filter(|at| at.is_finite())
    };
    rows(apps)
        .map(|app| json!({"app": app, "at": made(app), "drive": drive}))
        .collect()
}
/// The copies of one kind of files NekoServer knows of: `on` says where, `at` when.
fn copies_of(world: &World, kind: &str, folder: &str, away: &[&str]) -> Vec<Value> {
    let nightly = match kind {
        "photos" => Some("archive"),
        "music" => Some("music"),
        APPS => Some("applications"),
        _ => None,
    };
    let mut found = Vec::new();
    if let Some(at) = nightly.and_then(world.newest) {
        // An archive without a record of its runs has no date (backup_here.rs).
        found.push(json!({"on": "server", "at": at.is_finite().then_some(at),
            "drive": place_words(backup_here::backups_key(world.cfg))}));
    }
    if ["photos", "cloud", APPS].contains(&kind) {
        found.extend(usb_copy(world.s));
    }
    found.extend(nest_copies(world.nests, folder));
    let cards = &world.s["cards"]["set"]["last_write_at"];
    if ["photos", "cloud"].contains(&kind) && cards.is_number() {
        found.push(json!({"on": "cards", "at": cards}));
    }
    found.extend(old_copies(world.s, kind, away));
    found
}
/// The weekly USB copy, by its last run that finished, and whether its drive is connected.
fn usb_copy(s: &Value) -> Option<Value> {
    let job = rows(&s["backups"]).find(|job| job["id"] == backup_here::USB)?;
    let at = job["last_success"].as_f64()?;
    let here = rows(&s["disks"]).any(|disk| disk["role"] == "offline_backup");
    Some(json!({"on": "usb", "at": at, "here": here}))
}
/// For each nest, its newest backup that has `folder` in it. The newest of all may be from
/// after the drive went, without it.
fn nest_copies(nests: &[PairedNest], folder: &str) -> Vec<Value> {
    let holds = |point: &&Value| {
        point["future"] != true
            && !folder.is_empty()
            && rows(&point["paths"]).any(|path| Path::new(folder).starts_with(text(path)))
    };
    let newest = |(id, from, points): &PairedNest| {
        let point = rows(points).find(holds)?;
        let at = chrono::DateTime::parse_from_rfc3339(text(&point["time"])).ok()?;
        // The backup by its id, so the restore asked for here is the one the page named.
        Some(
            json!({"on": "nest", "nest": id, "from": from, "at": at.timestamp(),
            "snapshot": point["id"]}),
        )
    };
    nests.iter().filter_map(newest).collect()
}
/// The copies a move left on a drive that is still there.
fn old_copies(s: &Value, kind: &str, away: &[&str]) -> Vec<Value> {
    rows(&s["data_kinds"])
        .filter(|k| k["kind"] == kind)
        .flat_map(|k| rows(&k["old_copies"]))
        .filter(|copy| copy["drive_away"] != true && !away.contains(&text(&copy["place"])))
        .map(|copy| json!({"on": "old", "at": copy["at"], "drive": copy["place_words"]}))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const NOW: f64 = 1_798_500_000.0;
    const WEEK: f64 = 7.0 * 86_400.0;
    const PHOTOS: &str = "/mnt/nekoserver-media/photos/immich-library";

    fn cfg() -> Value {
        json!({
            "data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"data_ssd": {"uuid": "u-ssd"}, "media_hdd": {"uuid": "u-hdd"}, "d3": {"uuid": "u-d3"}},
            "locations": {"photos": "media", "cloud": "media", "music": "d3"},
            "photos": {"deploy_immich": true},
            "nextcloud": {"enabled": true},
            "media": {"services": ["jellyfin", "navidrome"]},
        })
    }
    fn kind(kind: &str, place: &str, bytes: u64) -> Value {
        json!({"kind": kind, "words": crate::storage::kind_name(kind), "place": place,
            "place_words": place_words(place), "bytes": bytes, "measured_at": NOW - WEEK, "old_copies": []})
    }
    /// The reading of a server whose drives in `gone` are missing.
    fn status(gone: &[&str]) -> Value {
        let drive = |id: &str, name: &str| {
            let there = !gone.contains(&id);
            json!({"id": id, "name": name, "status": if there { "mounted" } else { "missing" }})
        };
        json!({
            "storage": [drive("os", "System drive"), drive("data_ssd", "Apps drive"),
                drive("media_hdd", "Media drive"), drive("d3", "Extra drive d3")],
            "disks": [], "arrays": [],
            "data_kinds": [kind("backups", "media", 9), kind("photos", "media", 600), kind("movies", "media", 1800),
                kind("music", "d3", 50), kind("cloud", "media", 88)],
            "backups": [{"id": "external", "last_success": NOW - WEEK}],
        })
    }
    fn note() -> Value {
        json!({"arrays": {}, "drives": {"media_hdd": {"uuid": "u-hdd", 
            "disks": [{"model": "WDC WD40EFRX", "serial": "WD-1", "size_bytes": 4_000_787_030_016u64}]}}})
    }
    /// What `gone_drives` and `told` say, with the newest copies `newest` and the `nests`.
    fn said(
        cfg: &Value,
        s: &Value,
        before: &[Value],
        newest: &dyn Fn(&str) -> Option<f64>,
        nests: &[PairedNest],
        now: f64,
    ) -> (Vec<Value>, Vec<Value>) {
        let world = World {
            cfg,
            s,
            note: &note(),
            smart: &Value::Null,
            newest,
            nests,
            now,
        };
        let gone = gone_drives(&world, before);
        let shown = told(&world, &gone);
        (gone, shown)
    }
    const NO_COPIES: &dyn Fn(&str) -> Option<f64> = &|_| None;
    fn plain(cfg: &Value, s: &Value, before: &[Value], now: f64) -> (Vec<Value>, Vec<Value>) {
        said(cfg, s, before, NO_COPIES, &[], now)
    }
    fn of<'a>(row: &'a Value, kind: &str) -> &'a Value {
        rows(&row["kinds"]).find(|k| k["kind"] == kind).unwrap()
    }
    fn names(row: &Value) -> Vec<&str> {
        rows(&row["kinds"]).map(|k| text(&k["kind"])).collect()
    }

    #[test]
    fn a_server_with_all_its_drives_says_nothing() {
        let (gone, shown) = plain(&cfg(), &status(&[]), &[], NOW);
        assert!(gone.is_empty() && shown.is_empty());
        // Another drive in its place, or one that did not answer, is not a lost drive.
        let mut s = status(&[]);
        for other in ["wrong_drive", "unavailable", "not_configured"] {
            s["storage"][2]["status"] = json!(other);
            assert!(plain(&cfg(), &s, &[], NOW).0.is_empty(), "{other}");
        }
    }
    #[test]
    fn a_missing_media_drive_says_which_it_is_what_was_on_it_and_what_is_safe() {
        let (_, shown) = plain(&cfg(), &status(&["media_hdd"]), &[], NOW);
        let [row] = &shown[..] else {
            panic!("{shown:?}")
        };
        assert_eq!(row["state"], MISSING);
        assert_eq!(row["disks"][0]["serial"], "WD-1");
        assert_eq!(row["disks"][0]["answers"], false);
        assert_eq!(names(row), ["backups", "photos", "movies", "cloud"]);
        assert_eq!(of(row, "photos")["bytes"], 600);
        assert_eq!(of(row, "photos")["folder"], PHOTOS);
        assert_eq!(
            row["safe"],
            json!([{"words": "Music", "drive": "Extra drive d3"}])
        );
        assert_eq!(row["apps"], json!([]));
        assert_eq!(row["reports"], true);
        assert_eq!(row["encrypted"], false);
    }
    #[test]
    fn the_drive_noted_before_in_that_place_is_never_named() {
        let mut other = cfg();
        other["storage"]["media_hdd"]["uuid"] = json!("u-new");
        let (_, shown) = plain(&other, &status(&["media_hdd"]), &[], NOW);
        assert_eq!(shown[0]["disks"], json!([]));
    }
    #[test]
    fn only_a_backup_nekoserver_knows_of_is_a_copy() {
        let archive = |job: &str| (job == "archive").then_some(NOW - WEEK);
        let mut s = status(&["d3", "media_hdd"]);
        let (_, shown) = plain(&cfg(), &s, &[], NOW);
        let media = &shown[0];
        assert_eq!(
            of(media, "photos")["copies"],
            json!([{"on": "usb", "at": NOW - WEEK, "here": false}])
        );
        for none in ["movies", "backups"] {
            assert_eq!(of(media, none)["copies"], json!([]), "{none}");
        }
        assert_eq!(of(&shown[1], "music")["copies"], json!([]));

        // Never finished: no copy. Connected: said, for the page's own look at it.
        s["backups"][0]["last_success"] = Value::Null;
        let (_, shown) = said(&cfg(), &s, &[], &archive, &[], NOW);
        let photos = &of(&shown[0], "photos")["copies"];
        assert_eq!(photos.as_array().unwrap().len(), 1);
        assert_eq!(photos[0]["on"], "server");
        assert_eq!(photos[0]["drive"], "Media drive");
        s["backups"][0]["last_success"] = json!(NOW);
        s["disks"] = json!([{"role": "offline_backup"}]);
        s["cards"] = json!({"set": {"last_write_at": NOW}});
        let (_, shown) = plain(&cfg(), &s, &[], NOW);
        let cloud = &of(&shown[0], "cloud")["copies"];
        assert_eq!(cloud[0]["here"], true);
        assert_eq!(cloud[1]["on"], "cards");
    }
    #[test]
    fn a_nests_backup_counts_only_when_the_folder_is_in_it() {
        let point = |time: &str, paths: Value, future: bool| json!({"id": &time[..10], "time": time, "paths": paths, "future": future});
        let points = json!([
            // The first backup after the drive went holds nothing of it.
            point("2026-12-29T02:00:00Z", json!(["/srv/nekoserver/x"]), false),
            point("2026-12-28T02:00:00Z", json!([PHOTOS]), false),
            point(
                "2026-12-27T02:00:00Z",
                json!([PHOTOS, "/mnt/nekoserver-media/cloud"]),
                false
            ),
            point(
                "2036-12-27T02:00:00Z",
                json!(["/mnt/nekoserver-media"]),
                true
            ),
        ]);
        let nests = [("n2".to_string(), "Mum".to_string(), points)];
        let mut s = status(&["media_hdd"]);
        s["backups"] = json!([]);
        let (_, shown) = said(&cfg(), &s, &[], NO_COPIES, &nests, NOW);
        let row = &shown[0];
        let day = |date: &str| {
            chrono::DateTime::parse_from_rfc3339(date)
                .unwrap()
                .timestamp()
        };
        assert_eq!(
            of(row, "photos")["copies"],
            json!([{"on": "nest", "nest": "n2", "from": "Mum", "at": day("2026-12-28T02:00:00Z"),
                "snapshot": "2026-12-28"}])
        );
        assert_eq!(
            of(row, "cloud")["copies"][0]["at"],
            day("2026-12-27T02:00:00Z")
        );
        assert_eq!(of(row, "movies")["copies"], json!([]));
        // The backups have no folder of their own to look for.
        assert_eq!(of(row, "backups")["copies"], json!([]));
    }
    #[test]
    fn an_old_copy_counts_only_on_a_drive_that_is_there() {
        let mut s = status(&["d3"]);
        s["data_kinds"][3]["old_copies"] = json!([
            {"place": "media", "place_words": "Media drive", "at": NOW},
            {"place": "d4", "place_words": "Extra drive d4", "at": NOW, "drive_away": true},
        ]);
        let (_, shown) = plain(&cfg(), &s, &[], NOW);
        assert_eq!(
            of(&shown[0], "music")["copies"],
            json!([{"on": "old", "at": NOW, "drive": "Media drive"}])
        );
        s["storage"][2]["status"] = json!("missing");
        let (_, shown) = plain(&cfg(), &s, &[], NOW);
        assert_eq!(of(&shown[1], "music")["copies"], json!([]));
    }
    #[test]
    fn without_the_apps_drive_the_reports_are_not_there_and_the_backups_on_the_media_drive_are() {
        let mut s = status(&["data_ssd"]);
        s["backups"] = json!([{"id": "external", "last_success": null}]);
        let nightly = |job: &str| (job == "applications").then_some(NOW);
        let (_, shown) = said(&cfg(), &s, &[], &nightly, &[], NOW);
        let row = &shown[0];
        assert_eq!(row["reports"], false);
        assert_eq!(
            row["apps"],
            json!(["Jellyfin", "Immich", "Navidrome", "Nextcloud"])
        );
        assert_eq!(
            row["app_copies"],
            json!([{"on": "server", "at": NOW, "drive": "Media drive"}])
        );
        let back = |app: &str| rows(&row["apps_back"]).find(|a| a["app"] == app).unwrap();
        assert_eq!(back("Jellyfin")["at"], NOW);
        // Immich's albums and people are in its database, which has a nightly copy of its own.
        assert_eq!(back("Immich")["at"], Value::Null);
    }
    #[test]
    fn a_folder_the_media_folders_page_made_is_said_apart() {
        let mut made = cfg();
        let path = "/mnt/nekoserver-drives/d3/media/tv";
        made["locations"]["music"] = json!("media");
        made["placement"] =
            json!({"movies": {"extra": [{"path": path, "made": "d3"}, {"path": "/mnt/x"}]}});
        let mut s = status(&["d3"]);
        s["data_kinds"][3]["place"] = json!("media");
        let (gone, shown) = plain(&made, &s, &[], NOW);
        assert_eq!(names(&shown[0]), ["movies"]);
        assert_eq!(of(&shown[0], "movies")["made"], true);
        assert_eq!(of(&shown[0], "movies")["folder"], path);
        // Disconnected and given up by hand: nothing is left to bring back.
        made["storage"].as_object_mut().unwrap().remove("d3");
        s["storage"].as_array_mut().unwrap().pop();
        assert!(plain(&made, &s, &gone, NOW).0.is_empty());
    }
    #[test]
    fn a_drive_without_copies_is_named_by_the_disk_that_failed() {
        let failed = json!([{"model": "ST4000VN008", "serial": "Z1"}]);
        let mut s = status(&[]);
        s["arrays"] = json!([{"id": "md-md0", "status": "degraded", "no_copies": true, "holds": ["media_hdd"],
            "failed": failed}]);
        let (_, shown) = plain(&cfg(), &s, &[], NOW);
        assert_eq!(shown[0]["state"], ARRAY);
        assert_eq!(shown[0]["array"], "md-md0");
        assert_eq!(shown[0]["disks"], failed);
        // A mirror keeps its files: not on this page.
        s["arrays"][0]["no_copies"] = json!(false);
        assert!(plain(&cfg(), &s, &[], NOW).0.is_empty());
    }
    #[test]
    fn a_drive_of_a_network_storage_box_is_said_as_one() {
        let mut s = status(&["media_hdd"]);
        s["storage"][2]["network"] = json!(true);
        assert_eq!(plain(&cfg(), &s, &[], NOW).1[0]["state"], NAS);
    }
    #[test]
    fn what_was_on_it_is_remembered_until_it_is_back_or_long_replaced() {
        let (first, _) = plain(&cfg(), &status(&["media_hdd"]), &[], NOW);
        // A look while it is away measures nothing: the size from before stays.
        let mut away = status(&["media_hdd"]);
        away["data_kinds"][1]["bytes"] = json!(0);
        let later = NOW + 3600.0;
        let (gone, _) = plain(&cfg(), &away, &first, later);
        assert_eq!(gone, first, "nothing to write again");
        assert_eq!(of(&gone[0], "photos")["bytes"], 600);
        // Connected, and not open yet: still noted. Open: forgotten.
        let mut opening = status(&[]);
        opening["storage"][2]["status"] = json!("unavailable");
        assert_eq!(plain(&cfg(), &opening, &gone, later).0, gone);
        assert!(plain(&cfg(), &status(&[]), &gone, later).0.is_empty());

        // Setup put another drive in its place.
        let mut new = cfg();
        new["storage"]["media_hdd"]["uuid"] = json!("u-new");
        let (replaced, shown) = plain(&new, &status(&[]), &gone, later);
        assert_eq!(shown[0]["state"], REPLACED);
        assert_eq!(shown[0]["replaced_at"], later);
        assert_eq!(shown[0]["disks"][0]["serial"], "WD-1");
        assert_eq!(of(&shown[0], "photos")["copies"][0]["on"], "usb");
        assert_eq!(
            shown[0]["safe"].as_array().unwrap().len(),
            5,
            "no drive is away now"
        );
        let soon = later + AFTER_REPLACED;
        assert_eq!(plain(&new, &status(&[]), &replaced, soon).0, replaced);
        assert!(plain(&new, &status(&[]), &replaced, soon + 1.0)
            .0
            .is_empty());
        // The new one goes too: both are said, each with its own.
        let (both, _) = plain(&new, &status(&["media_hdd"]), &replaced, later);
        assert_eq!(both.len(), 2);
        assert_eq!(both[0]["state"], MISSING);
        assert_eq!(both[1]["state"], REPLACED);
    }
    #[test]
    fn a_damaged_memory_is_none() {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-lost-drives-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let path = folder.join("lost.json");
        assert!(remembered(&path).is_empty());
        std::fs::write(&path, "{\"format\": ").unwrap();
        assert!(remembered(&path).is_empty());
        let drives = [json!({"id": "d3", "uuid": "u-d3"})];
        remember(&path, &drives).unwrap();
        assert_eq!(remembered(&path), drives);
        std::fs::remove_dir_all(&folder).unwrap();
    }
}
