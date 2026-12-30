//! What the dashboard shows of the space, put together from the daily readings
//! (space_history.rs), the forecast (space_forecast.rs) and the weekly measurement
//! (space_measure.rs), with the alerts that follow from them.
//!
//! It adds to the collector's readings: a "forecast" in the row of each filesystem's first
//! role (one drive for everything has one forecast), and "space": what takes the space, and
//! whether the next monthly check and app updates have room.
use crate::{
    common,
    maintenance::next_room,
    nest::size_words,
    space_forecast::{self, Forecast, History, Space},
    space_history::{self, day_number, Filesystem},
    space_measure::{self, APP, DOCKER},
    storage,
    words::{counted, filled, sentences, Forms},
};
use chrono::{DateTime, Days, Local, NaiveDate};
use serde_json::{json, Value};
use std::path::Path;

/// Days ahead of the monthly check or the update night an alert says that it has no room.
const ALERT_DAYS: f64 = 7.0;
/// Growth between two measurements below which a row "hardly changed" (bytes).
const HARDLY_CHANGED: u64 = 1_000_000_000;
/// Growth is said over four weeks, and a few days for a measurement that came late.
const GROWTH_DAYS: i64 = 31;

fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
/// `day` (counted since 1970-01-01) as `shape` says it.
fn date(day: i64, shape: &str) -> String {
    let since = Days::new(u64::try_from(day).unwrap_or(0));
    let date = NaiveDate::default().checked_add_days(since);
    date.unwrap_or_default().format(shape).to_string()
}
const DAY: &str = "%-d %B";
const WEEKDAY: &str = "%A, %-d %B";
/// "34 GB": a size said with "about", so without decimals.
fn about(bytes: u64) -> String {
    const WHOLE: std::ops::Range<u64> = 1_000_000_000..1_000_000_000_000;
    if WHOLE.contains(&bytes) {
        filled(
            "{count} GB",
            &[("count", &((bytes + 500_000_000) / 1_000_000_000))],
        )
    } else {
        size_words(bytes)
    }
}

/// The media drive's key in the settings' "storage".
const MEDIA: &str = "media_hdd";
/// A filesystem with what is known of it.
struct Drive {
    place: Filesystem,
    /// Its card's name.
    name: String,
    /// The filesystem's type, "" for the system drive.
    kind: String,
}
impl Drive {
    fn has(&self, role: &str) -> bool {
        self.place.roles.iter().any(|mine| role == mine)
    }
    fn free(&self) -> u64 {
        self.place.total.saturating_sub(self.place.used)
    }
}
fn drives(status: &Value, cfg: &Value, mounted: &[Value]) -> Vec<Drive> {
    let found = space_history::filesystems(&status["storage"], mounted, &space_history::uuid_at);
    let row = |place: &Filesystem| mounted.iter().find(|row| row["id"] == place.name);
    found
        .into_iter()
        .map(|place| {
            let shown = row(&place).unwrap_or(&Value::Null);
            let name = if holds_only_photos(cfg, &place.name) {
                "Your photo drive".to_string()
            } else {
                text(&shown["name"]).to_string()
            };
            let kind = text(&shown["fstype"]).to_string();
            Drive { place, name, kind }
        })
        .collect()
}
/// Whether an Extra drive holds the photos and nothing else NekoServer put there.
fn holds_only_photos(cfg: &Value, drive: &str) -> bool {
    let on_it = |section: &str| -> Vec<&String> {
        let places = cfg[section].as_object().into_iter().flatten();
        places
            .filter(|(_, place)| *place == drive)
            .map(|(what, _)| what)
            .collect()
    };
    common::extra_drive(cfg, drive)
        && on_it("locations") == ["photos"]
        && on_it("installed").is_empty()
        && common::made_on(cfg, drive).is_empty()
}

/* ---------- the room the next tasks need ---------- */

/// The next monthly check or update night.
struct Task<'a> {
    /// Its job's id: MONTHLY or UPDATES.
    job: &'static str,
    at: f64,
    /// What it needs, as space_measure.rs kept it: one row for each drive (and app).
    needs: Vec<&'a Value>,
    /// What it deletes itself on the media drive when it needs the room.
    freed: u64,
}
const MONTHLY: &str = "maintenance";
const UPDATES: &str = "updates";
impl Task<'_> {
    /// What it needs on `drive`, with the reserve it keeps free there; None when it needs
    /// nothing there.
    fn needed_on(&self, drive: &Drive, reserve: u64) -> Option<u64> {
        let (mut stays, mut passes, mut kept_free, mut any) = (0, 0, 0, false);
        for row in self
            .needs
            .iter()
            .filter(|row| drive.has(text(&row["drive"])))
        {
            let bytes = row["bytes"].as_u64().unwrap_or(0);
            any = true;
            // The snapshots of several updates stay on the media drive, one beside the
            // other. The copy that lets an update be undone is there only while it runs.
            if row["drive"] == MEDIA {
                stays += bytes;
            } else {
                passes = bytes.max(passes);
            }
            if row["reserve"] == true {
                kept_free = next_room::share(reserve, drive.place.total);
            }
        }
        any.then_some(stays + passes + kept_free)
    }
    fn shown(&self, drive: &Drive, reserve: u64) -> Option<Value> {
        let needed = self.needed_on(drive, reserve)?;
        let freed = if drive.has(MEDIA) { self.freed } else { 0 };
        let free = drive.free().saturating_add(freed);
        Some(
            json!({"task": self.job, "drive": drive.place.name, "at": self.at,
            "needed": needed, "enough": free >= needed,
            "said": room_said(self, &drive.name, needed, free)}),
        )
    }
}
/// The apps with a version that installs by itself at `at`, or was chosen for that night.
fn updated_at(status: &Value, at: f64) -> Vec<&str> {
    let installs = |version: &Value| {
        let settled = version["installs_from"]
            .as_f64()
            .is_some_and(|from| from <= at);
        version["approved"] == true || (version["major"] != true && settled)
    };
    let apps = status["waiting_updates"]["apps"].as_array();
    apps.into_iter()
        .flatten()
        .filter(|app| {
            app["waiting"]
                .as_array()
                .into_iter()
                .flatten()
                .any(&installs)
        })
        .map(|app| text(&app["app"]))
        .collect()
}
/// When the job `id` runs next by its schedule.
fn next_run(status: &Value, id: &str) -> Option<f64> {
    let jobs = status["backups"].as_array()?;
    let timer = &jobs.iter().find(|job| job["id"] == id)?["timer"];
    (timer["active"] == true).then(|| timer["next_run_at"].as_f64())?
}
/// The monthly check and the update night that are planned. `next`: what was measured.
fn planned<'a>(status: &Value, next: &'a Value) -> Vec<Task<'a>> {
    let rows = |needs: &'a Value| needs.as_array().into_iter().flatten();
    let monthly = next_run(status, MONTHLY).map(|at| Task {
        job: MONTHLY,
        at,
        needs: rows(&next["monthly"]).collect(),
        freed: next["unfinished"].as_u64().unwrap_or(0),
    });
    let updates = next_run(status, UPDATES).map(|at| Task {
        job: UPDATES,
        at,
        needs: updated_at(status, at)
            .into_iter()
            .flat_map(|app| rows(&next["updates"][app]))
            .collect(),
        freed: 0,
    });
    monthly.into_iter().chain(updates).collect()
}
/// Whether each drive has the room the planned tasks need, one row for each task and drive.
fn next_tasks(status: &Value, drives: &[Drive], next: &Value) -> Vec<Value> {
    let reserve = next["reserve"].as_u64().unwrap_or(0);
    let mut found = vec![];
    for task in planned(status, next) {
        found.extend(drives.iter().filter_map(|drive| task.shown(drive, reserve)));
    }
    found
}
fn room_said(task: &Task, drive: &str, needed: u64, free: u64) -> String {
    let night = DateTime::from_timestamp(task.at as i64, 0).unwrap_or_default();
    let sentence = match (task.job == MONTHLY, free >= needed) {
        (true, true) => "{drive}: the next monthly check on {date} needs about {needed}, and {free} is free.",
        (true, false) => "{drive}: the next monthly check on {date} needs about {needed}, and {free} is free. Free up {short} before then, or NekoServer can't take the monthly snapshot of your apps.",
        (false, true) => "{drive}: the app updates on {date} need about {needed}, and {free} is free.",
        (false, false) => "{drive}: the app updates on {date} need about {needed}, and {free} is free. Free up {short} before then, or some apps are not updated that night.",
    };
    filled(
        sentence,
        &[
            ("drive", &drive),
            ("date", &night.with_timezone(&Local).format(WEEKDAY)),
            ("needed", &about(needed)),
            ("free", &about(free)),
            ("short", &about(needed.saturating_sub(free))),
        ],
    )
}

/* ---------- the forecast ---------- */

/// What the next tasks need on `drive`, with the snapshots still to come and the reserve.
fn reserved(drive: &Drive, tasks: &[Value], next: &Value) -> u64 {
    let on_it = tasks
        .iter()
        .filter(|task| drive.place.name == text(&task["drive"]));
    let most = on_it.filter_map(|task| task["needed"].as_u64()).max();
    let reserve = next["reserve"].as_u64().unwrap_or(DEFAULT_RESERVE);
    let to_come = if drive.has(MEDIA) {
        next["to_come"].as_u64().unwrap_or(0)
    } else {
        0
    };
    most.unwrap_or(0)
        .max(next_room::share(reserve, drive.place.total))
        .saturating_add(to_come)
}
/// The reserve while nothing was measured yet (maintenance's own default, 20 GB).
const DEFAULT_RESERVE: u64 = 20 << 30;

fn forecast(drive: &Drive, history: &Value, reserved: u64, today: i64) -> Forecast {
    let total = drive.place.total as f64;
    let history = History::of(history, &drive.place.uuid, total, today);
    let space = Space {
        total,
        used: drive.place.used as f64,
        reserved: reserved as f64,
    };
    let words: space_forecast::Words = (&|day| date(day, DAY), &|bytes| about(bytes as u64));
    space_forecast::forecast(&history, &space, today, &drive.name, words)
}
fn forecast_row(drive: &Drive, found: Forecast, fastest: Option<&str>) -> Value {
    let shared = common::is_nfs(&drive.kind) && !found.said.is_empty();
    let others = if shared {
        "Other devices can save on it as well."
    } else {
        ""
    };
    let said = sentences(
        [found.said.as_str(), others]
            .iter()
            .filter(|s| !s.is_empty()),
    );
    let soon = found.soon.map(|title| {
        json!({"title": title, "detail": soon_detail(&drive.place.name, found.a_week, fastest)})
    });
    json!({"state": found.state, "said": said, "left": found.left, "soon": soon})
}
/// What the alert ahead of a full drive says: how fast it fills, with what, and what to do.
fn soon_detail(drive: &str, a_week: Option<f64>, fastest: Option<&str>) -> String {
    let pace = a_week.map(|bytes| {
        filled(
            "It grew by about {size} a week lately.",
            &[("size", &about(bytes as u64))],
        )
    });
    let what = fastest.map(|what| filled("What grows most there: {what}.", &[("what", &what)]));
    let advice = match drive {
        "os" => "Free up space there.",
        "data_ssd" => "Free up space there, or move to a bigger drive.",
        "media_hdd" => "Delete what you no longer watch, or add a drive on the Drives page.",
        _ => "Delete what you no longer need there, or add a drive on the Drives page.",
    };
    let said = [pace, what, Some(advice.to_string())];
    sentences(said.iter().flatten())
}

/* ---------- what takes the space ---------- */

fn part_name(id: &str) -> String {
    match (id, id.strip_prefix(APP)) {
        (DOCKER, _) => "The apps' program files (Docker)".into(),
        (_, Some("assistant")) => "Ask Neko (its AI model)".into(),
        (_, Some("jellyfin")) => "Jellyfin (its pictures and lists)".into(),
        (_, Some("immich")) => "Immich (its database)".into(),
        (_, Some(app)) => {
            let known = common::APPS.iter().find(|row| row.0 == app);
            let name = known.map_or(app, |row| row.1);
            filled("{app} (its settings and data)", &[("app", &name)])
        }
        _ => storage::kind_name(id),
    }
}
/// The bytes of row `id` in a week's measurement, while it was on the same drive.
fn earlier_bytes(week: &Value, id: &str, drive: &Drive) -> Option<u64> {
    let rows = week["rows"].as_array()?;
    let row = rows.iter().find(|row| row["id"] == id)?;
    drive
        .has(text(&row["drive"]))
        .then(|| row["bytes"].as_u64())?
}
/// What is used on `drive` beside its measured rows.
fn rest(week: &Value, drive: &Drive) -> Option<u64> {
    let used = drive
        .place
        .roles
        .iter()
        .find_map(|role| week["used"][role].as_u64())?;
    let rows = week["rows"].as_array()?.iter();
    let measured = rows.filter(|row| drive.has(text(&row["drive"])));
    Some(used.saturating_sub(measured.filter_map(|row| row["bytes"].as_u64()).sum()))
}
/// How much a row grew, in words; "" while there is nothing to compare it with.
fn grown_said(now: u64, before: Option<u64>) -> String {
    let Some(before) = before else {
        return String::new();
    };
    let sentence = if now.abs_diff(before) < HARDLY_CHANGED {
        "hardly changed"
    } else if now > before {
        "grew {size}"
    } else {
        "got {size} smaller"
    };
    filled(sentence, &[("size", &about(now.abs_diff(before)))])
}
const EVERYTHING_ELSE: &str = "Everything else";
const LINUX: &str = "Linux and other programs";
/// The rows of one drive, the biggest first and the rest last, and the name of the one that
/// grew most. None for a drive with no measured row.
fn drive_sizes(drive: &Drive, week: &Value, before: Option<&Value>) -> Option<Value> {
    let ids = week["rows"].as_array()?.iter();
    let mut rows: Vec<(u64, &str)> = ids
        .filter(|row| drive.has(text(&row["drive"])) && row["bytes"] != 0)
        .map(|row| (row["bytes"].as_u64().unwrap_or(0), text(&row["id"])))
        .collect();
    if rows.is_empty() {
        return None;
    }
    rows.sort_by(|a, b| b.cmp(a));
    let was = |id: &str| before.and_then(|week| earlier_bytes(week, id, drive));
    let grew = |(bytes, id): &(u64, &str)| Some((bytes.checked_sub(was(id)?)?, part_name(id)));
    let fastest = rows.iter().filter_map(grew).max();
    let mut shown: Vec<Value> = rows
        .iter()
        .map(|(bytes, id)| match bytes {
            0 => json!({"name": part_name(id), "size": null, "said": "not measured this week"}),
            _ => json!({"name": part_name(id), "size": bytes, "said": grown_said(*bytes, was(id))}),
        })
        .collect();
    if let Some(bytes) = rest(week, drive) {
        let name = if drive.has("os") {
            LINUX
        } else {
            EVERYTHING_ELSE
        };
        let before = before.and_then(|week| rest(week, drive));
        shown.push(json!({"name": name, "size": bytes, "said": grown_said(bytes, before)}));
    }
    Some(
        json!({"drive": drive.place.name, "name": drive.name, "rows": shown,
        "fastest": fastest.filter(|(bytes, _)| *bytes >= HARDLY_CHANGED).map(|(_, name)| name),
        "estimated": drive.kind == "btrfs"}),
    )
}
/// The panel "What takes the space": when it was measured, and each drive's rows.
fn sizes(drives: &[Drive], weeks: &[Value]) -> Value {
    let Some((week, day)) = weeks
        .last()
        .and_then(|week| Some((week, space_measure::day_of(week)?)))
    else {
        return Value::Null;
    };
    let recent = |earlier: &&Value| {
        space_measure::day_of(earlier).is_some_and(|then| then < day && day - then <= GROWTH_DAYS)
    };
    let before = weeks.iter().find(recent);
    let growth = match before.and_then(space_measure::day_of) {
        Some(then) => counted(
            ((day - then + 3) / 7).max(1),
            &Forms::new(
                "The growth is that of the last week.",
                "The growth is that of the last {count} weeks.",
            ),
            &[],
        ),
        None => filled(
            "How much each one grows is shown from {date} on.",
            &[("date", &date(space_measure::next_day(day), DAY))],
        ),
    };
    let measured = filled("Measured on {date}.", &[("date", &date(day, WEEKDAY))]);
    let rows = drives
        .iter()
        .filter_map(|drive| drive_sizes(drive, week, before));
    json!({"said": sentences([measured, growth]), "drives": rows.collect::<Vec<_>>()})
}

/* ---------- for the collector ---------- */

/// Adds the forecasts and "space" to the collector's readings (`status`). `folder`: where
/// the readings and the measurements are kept, None while the apps drive is away.
pub fn add(status: &mut Value, cfg: &Value, mounted: &[Value], folder: Option<&Path>, now: f64) {
    let (Some(folder), Some(at)) = (folder, DateTime::from_timestamp(now as i64, 0)) else {
        return;
    };
    let today = day_number(at.with_timezone(&Local).date_naive());
    let history = space_history::kept(folder).unwrap_or_else(|| json!({"drives": {}}));
    let measured = space_measure::kept(folder).unwrap_or_default();
    let found = drives(status, cfg, mounted);
    let tasks = next_tasks(status, &found, &measured["next"]);
    let weeks = measured["weeks"].as_array().map_or(&[][..], Vec::as_slice);
    let sizes = sizes(&found, weeks);
    for drive in &found {
        let shown = sizes["drives"].as_array().into_iter().flatten();
        let fastest = shown
            .filter(|row| row["drive"] == drive.place.name)
            .find_map(|row| row["fastest"].as_str());
        let reserved = reserved(drive, &tasks, &measured["next"]);
        let row = forecast_row(drive, forecast(drive, &history, reserved, today), fastest);
        let rows = status["storage"].as_array_mut().into_iter().flatten();
        for shown in rows.filter(|shown| shown["id"] == drive.place.name) {
            shown["forecast"] = row.clone();
        }
    }
    let next = if measured["next"].is_object() {
        json!(tasks)
    } else {
        Value::Null
    };
    status["space"] = json!({"sizes": sizes, "next": next});
}

/// How full a drive is when it has the alert "is filling up" (collect.rs).
pub const FULL_PERCENT: f64 = 90.0;
/// The kinds of the two alerts, each followed by the drive's id.
pub const ROOM_NEXT: &str = "room-next";
pub const SPACE_SOON: &str = "space-soon";
/// The alerts, as (id, title, detail), each a warning.
pub fn alerts(status: &Value) -> Vec<(String, String, String)> {
    let mut found = vec![];
    for row in status["storage"].as_array().into_iter().flatten() {
        let soon = &row["forecast"]["soon"];
        // A drive this full has an alert of its own, which says how long it lasts.
        let full = row["used_percent"].as_f64().unwrap_or(0.0) >= FULL_PERCENT;
        if let Some(title) = soon["title"].as_str().filter(|_| !full) {
            let id = format!("{SPACE_SOON}:{}", text(&row["id"]));
            found.push((id, title.to_string(), text(&soon["detail"]).to_string()));
        }
    }
    let now = status["generated_at"].as_f64().unwrap_or(0.0);
    for task in status["space"]["next"].as_array().into_iter().flatten() {
        let near = task["at"]
            .as_f64()
            .is_some_and(|at| at - now <= ALERT_DAYS * 86_400.0);
        let id = format!("{ROOM_NEXT}:{}", text(&task["drive"]));
        // One alert a drive: the monthly check comes first in the list.
        if task["enough"] == false && near && !found.iter().any(|alert| alert.0 == id) {
            let title = if task["task"] == MONTHLY {
                "Not enough room for the next monthly check"
            } else {
                "Not enough room for the next app updates"
            };
            found.push((id, title.to_string(), text(&task["said"]).to_string()));
        }
    }
    found
}
/// Whether the readings show that every task planned has room on `drive`: the evidence that
/// its alert is over, not only that the night has passed.
pub fn has_room(status: &Value, drive: &str) -> bool {
    status["space"]["next"].as_array().is_some_and(|tasks| {
        tasks
            .iter()
            .filter(|task| task["drive"] == drive)
            .all(|task| task["enough"] == true)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    const GB: u64 = 1_000_000_000;
    const TB: u64 = 1000 * GB;
    /// Sunday 3 January 2027, at noon.
    fn sunday() -> DateTime<Local> {
        let day = NaiveDate::from_ymd_opt(2027, 1, 3).unwrap();
        let noon = day.and_hms_opt(12, 0, 0).unwrap();
        noon.and_local_timezone(Local).single().unwrap()
    }
    fn drive(id: &str, name: &str, total: u64, used: u64) -> Drive {
        Drive {
            place: Filesystem {
                uuid: id.into(),
                name: id.into(),
                roles: vec![id.into()],
                total,
                used,
            },
            name: name.into(),
            kind: "ext4".into(),
        }
    }
    fn media(used: u64) -> Drive {
        drive("media_hdd", "Media drive", 4 * TB, used)
    }
    fn in_days(days: f64) -> f64 {
        sunday().timestamp() as f64 + days * 86_400.0
    }
    fn job(id: &str, days: f64) -> Value {
        json!({"id": id, "timer": {"active": true, "next_run_at": in_days(days)}})
    }

    #[test]
    fn a_size_with_about_has_no_decimals() {
        let sizes = [512_000_000, 33_600_000_000, 999 * GB, 2_100 * GB].map(about);
        assert_eq!(sizes, ["512 MB", "34 GB", "999 GB", "2.1 TB"]);
    }
    #[test]
    fn the_next_monthly_check_says_whether_it_has_room() {
        let status = json!({"backups": [job("maintenance", 4.0)]});
        let next = json!({"reserve": 20 * GB, "unfinished": 5 * GB,
            "monthly": [{"drive": "media_hdd", "bytes": 14 * GB, "reserve": true}]});
        let said = |used: u64| next_tasks(&status, &[media(used)], &next)[0].clone();
        let enough = said(3 * TB);
        assert_eq!(enough["enough"], true);
        assert_eq!(
            enough["said"],
            "Media drive: the next monthly check on Thursday, 7 January needs about 34 GB, and 1.0 TB is free."
        );
        // 16 GB free, and 5 GB of an unfinished snapshot that the night deletes.
        let short = said(4 * TB - 16 * GB);
        assert_eq!(short["enough"], false);
        assert_eq!(
            short["said"],
            "Media drive: the next monthly check on Thursday, 7 January needs about 34 GB, and 21 GB is free. Free up 13 GB before then, or NekoServer can't take the monthly snapshot of your apps."
        );
        // Switched off: nothing is planned.
        let off = json!({"backups": [{"id": "maintenance", "timer": {"active": false, "next_run_at": 1.0}}]});
        assert!(next_tasks(&off, &[media(TB)], &next).is_empty());
    }
    #[test]
    fn the_update_night_counts_only_the_versions_it_installs() {
        let waiting = |app: &str, version: Value| json!({"app": app, "waiting": [version]});
        let status = json!({"backups": [job("updates", 3.0)], "waiting_updates": {"apps": [
            waiting("jellyfin", json!({"installs_from": in_days(1.0)})),
            waiting("sonarr", json!({"installs_from": in_days(2.0)})),
            waiting("radarr", json!({"installs_from": in_days(5.0)})),
            waiting("immich", json!({"installs_from": in_days(1.0), "major": true})),
            {"app": "bazarr", "waiting": []}
        ]}});
        let needs = |ssd: u64, hdd: u64| {
            json!([{"drive": "data_ssd", "bytes": ssd * GB, "reserve": true},
            {"drive": "media_hdd", "bytes": hdd * GB, "reserve": true}])
        };
        let next = json!({"reserve": 20 * GB, "updates": {"jellyfin": needs(6, 9),
            "sonarr": needs(2, 3), "radarr": needs(50, 50), "immich": needs(70, 70)}});
        let both = [drive("data_ssd", "Apps drive", TB, 0), media(0)];
        let needed: Vec<u64> = next_tasks(&status, &both, &next)
            .iter()
            .filter_map(|task| task["needed"].as_u64())
            .collect();
        // One undo copy at a time on the apps drive; every snapshot on the media drive.
        assert_eq!(needed, [26 * GB, 32 * GB]);
        // One drive for everything needs both.
        let mut one = media(0);
        one.place.roles.push("data_ssd".into());
        let task = &next_tasks(&status, &[one], &next)[0];
        assert_eq!(task["needed"], json!(38 * GB));
    }
    #[test]
    fn an_alert_comes_a_week_ahead_and_once_for_a_drive() {
        let task = |task: &str, days: f64, enough: bool| json!({"task": task, "drive": "media_hdd", "at": in_days(days), "enough": enough, "said": "x"});
        let ids = |next: Value| -> Vec<(String, String)> {
            let status = json!({"generated_at": in_days(0.0), "space": {"next": next}});
            alerts(&status).into_iter().map(|a| (a.0, a.1)).collect()
        };
        let monthly = "Not enough room for the next monthly check";
        assert_eq!(
            ids(json!([
                task(MONTHLY, 6.0, false),
                task(UPDATES, 3.0, false)
            ])),
            [("room-next:media_hdd".to_string(), monthly.to_string())]
        );
        assert!(ids(json!([task(MONTHLY, 8.0, false), task(UPDATES, 3.0, true)])).is_empty());
        let far = json!({"space": {"next": [task(MONTHLY, 8.0, false)]}});
        assert!(!has_room(&far, "media_hdd") && has_room(&far, "data_ssd"));
        assert!(
            !has_room(&json!({}), "media_hdd"),
            "nothing measured proves nothing"
        );
    }
    #[test]
    fn the_rows_say_what_grew_and_what_grew_most() {
        let week = |day: i64, films: u64, cloud: Value| {
            json!({"day": day, "used": {"media_hdd": 3100 * GB}, "rows": [
                {"id": "movies", "drive": "media_hdd", "bytes": films * GB},
                {"id": "cloud", "drive": "media_hdd", "bytes": cloud},
                {"id": "backups", "drive": "media_hdd", "bytes": 740 * GB},
                {"id": "app:jellyfin", "drive": "data_ssd", "bytes": 5 * GB},
                {"id": "photos", "drive": "media_hdd", "bytes": 0}
            ]})
        };
        let day = 20_821;
        let first = week(day - 28, 2062, json!(116 * GB));
        let alone = sizes(&[media(TB)], std::slice::from_ref(&first));
        assert_eq!(
            alone["said"],
            "Measured on Sunday, 6 December. How much each one grows is shown from 13 December on."
        );
        assert_eq!(alone["drives"][0]["rows"][0]["said"], "");
        let shown = sizes(
            &[media(TB)],
            &[first.clone(), week(day, 2100, json!(96 * GB))],
        );
        assert_eq!(
            shown["said"],
            "Measured on Sunday, 3 January. The growth is that of the last 4 weeks."
        );
        let rows: Vec<(&str, &str)> = shown["drives"][0]["rows"]
            .as_array()
            .unwrap()
            .iter()
            .map(|row| (text(&row["name"]), text(&row["said"])))
            .collect();
        assert_eq!(
            rows,
            [
                ("Films and shows", "grew 38 GB"),
                ("Backups", "hardly changed"),
                ("Nextcloud files", "got 20 GB smaller"),
                ("Everything else", "got 18 GB smaller")
            ]
        );
        assert_eq!(shown["drives"][0]["fastest"], "Films and shows");
        let slow = sizes(&[media(TB)], &[first, week(day, 2100, Value::Null)]);
        let rows = slow["drives"][0]["rows"].as_array().unwrap();
        assert!(rows
            .iter()
            .any(|row| row["said"] == "not measured this week"));
    }
    #[test]
    fn only_a_drive_with_nothing_but_photos_is_the_photo_drive() {
        let mut cfg = json!({"storage": {"d3": {}}, "locations": {"photos": "d3", "music": "ssd"}});
        assert!(holds_only_photos(&cfg, "d3"));
        assert!(!holds_only_photos(&cfg, "media_hdd"));
        cfg["installed"] = json!({"jellyfin": "d3"});
        assert!(!holds_only_photos(&cfg, "d3"));
    }
    /// The whole way: the two files as they are on the apps drive, and what the page and the
    /// alerts are given.
    #[test]
    fn the_readings_on_the_drive_become_the_forecast_on_the_page() {
        let folder = crate::testkit::temp_dir().join(format!("neko-report-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        let today = day_number(sunday().date_naive()) + 1; // a Monday
        let used = |weeks_ago: i64| 3600 * GB - weeks_ago as u64 * 100 * GB;
        let days: Vec<Value> = (1..=56)
            .rev()
            .map(|ago| json!([today - ago, 4 * TB, used((ago + 6) / 7 - 1), 0]))
            .collect();
        let history = json!({"drives": {"one": {"name": "data_ssd", "days": days}}, "events": []});
        fs::write(folder.join("space.json"), history.to_string()).unwrap();
        let place = |id: &str, name: &str| {
            (
                json!({"id": id, "status": "mounted", "total": 4 * TB, "used": 3600 * GB}),
                json!({"id": id, "name": name, "uuid": "one", "mount": "/x", "fstype": "nfs4"}),
            )
        };
        let (rows, mounted): (Vec<Value>, Vec<Value>) = [
            place("data_ssd", "Apps drive"),
            place("media_hdd", "Media drive"),
        ]
        .into_iter()
        .unzip();
        let mut status = json!({"storage": rows, "backups": []});
        add(
            &mut status,
            &json!({}),
            &mounted,
            Some(&folder),
            in_days(1.0),
        );
        fs::remove_dir_all(&folder).unwrap();
        let found = &status["storage"][0]["forecast"];
        // 379 GB up to the reserve of 20 GiB, at 100 GB a week.
        assert_eq!(
            found["said"],
            "Apps drive is 90% full. At this rate about four weeks are left. Other devices can save on it as well."
        );
        assert!(
            status["storage"][1]["forecast"].is_null(),
            "one drive, one forecast"
        );
        assert_eq!(
            alerts(&status),
            [(
                "space-soon:data_ssd".to_string(),
                "Apps drive may be full in about four weeks".to_string(),
                "It grew by about 100 GB a week lately. Free up space there, or move to a bigger drive.".to_string()
            )]
        );
        assert!(status["space"]["next"].is_null() && status["space"]["sizes"].is_null());
        // Without the apps drive there is nothing to say.
        let mut away = json!({"storage": [{"id": "os"}]});
        add(&mut away, &json!({}), &[], None, in_days(1.0));
        assert!(away["space"].is_null());
    }
}
