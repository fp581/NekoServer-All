//! What each drive's own counters did over the days, and what that says of the drive.
//!
//! One file for each drive, named by the drive's own identity (drive_health.rs drive_id), on
//! the system drive: it must be there when the drive it is about is gone, and it follows the
//! drive to another socket. A count alone says nothing of when it happened, so the first one
//! seen is only the starting point: a drive is judged by what grows after it.
//!
//! A count is taken as true once two readings in a row hold it (`settled`), so one odd answer
//! never raises an alert. The collector is the only program that writes these files.
use crate::{
    common::{self, Result},
    drive_health::{is_drive_id, Counter, Reading},
    space_history::day_number,
};
use chrono::{DateTime, Local};
use serde_json::{json, Value};
use std::{
    fs,
    path::PathBuf,
    time::{Duration, SystemTime},
};

/// The folder of the histories, in the one of the known drives (known_drives.rs NOTE).
const FOLDER: &str = "/var/lib/nekoserver-drives/health";
const FORMAT: &str = "neko-drive-health-v1";
/// Far more than KEPT_DAYS days and KEPT_MONTHS months take.
const READ_LIMIT: usize = 4_000_000;
/// Every day of this many days is kept, then one a month.
const KEPT_DAYS: i64 = 400;
const KEPT_MONTHS_DAYS: i64 = 5 * 366;
const MONTH_DAYS: i64 = 30;
/// How long the history of a drive that is not seen any more is kept.
const KEPT_UNSEEN: Duration = Duration::from_secs(400 * 86_400);

const DAY: f64 = 86_400.0;
/// Two readings closer together than this are one.
const APART: f64 = 240.0;
/// How soon a drive that calls itself failing is asked a second time.
pub const ASK_AGAIN: f64 = 300.0;
/// How far ahead the newest reading may lie (a clock a little off). Further ahead, the clock
/// was wrong and was put back: the readings from the future go.
const CLOCK_AHEAD: i64 = 2;

/// The days in which damage that grows counts, and cable errors.
const DAMAGE_DAYS: i64 = 30;
const CABLE_DAYS: i64 = 7;
/// Cable errors in CABLE_DAYS, on two days or more, from which the cable is to be checked,
/// and in one day alone.
const CABLE_ERRORS: u64 = 10;
const CABLE_ERRORS_A_DAY: u64 = 100;
/// Growth in DAMAGE_DAYS from which a drive is failing, and not only watched. It could not
/// give its data back this often; or this often while more places became unreadable; or this
/// many places became unreadable and this many were replaced. Chosen with
/// lab/check_drive_rules.py to say so of fewer than 1 in 500 drives a year that did not fail:
/// less damage than this is common on drives that go on for years.
const FAILING_LOST: u64 = 150;
const FAILING_LOST_AND_UNREADABLE: u64 = 50;
const FAILING_UNREADABLE: u64 = 500;
const FAILING_REPLACED: u64 = 20;
/// Unreadable places that are said at once; fewer are said once they stay for a day.
const MANY_UNREADABLE: u64 = 10;
/// Replaced places a drive may have when it is first seen without a word about it.
const REPLACED_BEFORE: u64 = 100;
/// The finding about them.
const FROM_BEFORE: &str = "replaced_before";
/// How long unreadable places must be gone before the drive is well again.
const REPAIRED_AFTER: f64 = 14.0 * DAY;

/// How a drive is: nothing found, a sign of damage to watch, or failing. A format.
pub const FINE: &str = "fine";
pub const WATCH: &str = "watch";
pub const REPLACE: &str = "replace";

/// What the drive's tests of itself found (drive_test.rs).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Tests {
    pub failed: bool,
    /// The same part failed on another night too.
    pub failed_again: bool,
    /// When the drive last passed a whole round.
    pub passed_at: f64,
    /// The drive takes no test.
    pub none: bool,
}

/// The local calendar day of a time, counted since 1970-01-01.
pub fn day_of(now: f64) -> i64 {
    DateTime::from_timestamp(now as i64, 0)
        .map_or(0, |at| day_number(at.with_timezone(&Local).date_naive()))
}

/// The folder of the histories (a test gives its own).
pub struct Folder(pub PathBuf);
impl Folder {
    pub fn here() -> Folder {
        // Unit tests never read this PC's own histories (as apps::journals).
        let folder = if cfg!(test) {
            "/nonexistent/neko-tests"
        } else {
            FOLDER
        };
        Folder(folder.into())
    }
    fn file(&self, id: &str) -> PathBuf {
        self.0.join(format!("{id}.json"))
    }
    /// The history of the drive `id`, or a new one.
    pub fn read(&self, id: &str) -> Value {
        let found = common::json(&self.file(id), READ_LIMIT);
        if whole(&found) {
            found
        } else {
            json!({"format": FORMAT, "days": [], "level": FINE})
        }
    }
    /// Saves a history. One that could not be read is set aside first, and once a day the
    /// histories of drives not seen for long go.
    pub fn write(&self, id: &str, history: &Value, now: f64) -> Result<()> {
        let file = self.file(id);
        let before = common::json(&file, READ_LIMIT);
        if file.exists() && !whole(&before) {
            let aside = format!("{id}.json.damaged-{}", day_of(now));
            fs::rename(&file, self.0.join(aside))?;
        }
        if before["at"].as_f64().map(day_of) != Some(day_of(now)) {
            self.drop_unseen();
        }
        common::atomic_json(&file, history)
    }
    fn drop_unseen(&self) {
        let old = |file: &fs::DirEntry| {
            let changed = file.metadata().and_then(|about| about.modified());
            let age = changed
                .ok()
                .and_then(|at| SystemTime::now().duration_since(at).ok());
            age.is_some_and(|age| age > KEPT_UNSEEN)
        };
        let files = fs::read_dir(&self.0).into_iter().flatten().flatten();
        for file in files.filter(old) {
            let _ = fs::remove_file(file.path());
        }
    }
    /// The drives that have a history: each one's id and history.
    pub fn known(&self) -> Vec<(String, Value)> {
        let files = crate::known_drives::names_in(&self.0).into_iter();
        files
            .filter_map(|name| name.strip_suffix(".json").map(str::to_string))
            .filter(|id| is_drive_id(id))
            .map(|id| (id.clone(), self.read(&id)))
            .collect()
    }
}
fn whole(history: &Value) -> bool {
    history["format"] == FORMAT && history["days"].is_array()
}

/// The new reading taken into the history: whether it counts (one too soon after the last,
/// or dated before it, does not).
pub fn note(h: &mut Value, reading: &Reading, now: f64) -> bool {
    let today = day_of(now);
    drop_the_future(h, today);
    if h["at"].as_f64().is_some_and(|at| now < at + APART) {
        return false;
    }
    let readings = h["readings"].as_u64().unwrap_or(0);
    if readings == 0 {
        h["first_at"] = json!(now);
    }
    let mut day = json!({"day": today});
    for (key, &count) in &reading.counts {
        let settled = h["last"][*key]
            .as_u64()
            .map_or(count, |last| last.min(count));
        let start = h["start"][*key].as_u64();
        // The first two readings are the starting point: one of them may be odd.
        if start.is_none() || readings < 2 {
            h["start"][*key] = json!(start.map_or(count, |start| start.max(count)));
        }
        h["settled"][*key] = json!(settled);
        day[*key] = json!(settled);
    }
    h["last"] = json!(reading.counts);
    h["readings"] = json!(readings + 1);
    h["at"] = json!(now);
    if let Some(hours) = reading.hours {
        h["hours"] = json!(hours);
    }
    note_day(h, day, today);
    note_own_verdict(h, reading.own, now);
    note_unreadable(h, now);
    true
}
/// A clock that ran ahead and was put back left readings from the future: they go.
fn drop_the_future(h: &mut Value, today: i64) {
    let ahead = h["at"]
        .as_f64()
        .is_some_and(|at| day_of(at) > today + CLOCK_AHEAD);
    if ahead {
        h["at"] = Value::Null;
        if let Some(days) = h["days"].as_array_mut() {
            days.retain(|row| day_number_of(row) <= today);
        }
    }
}
fn day_number_of(row: &Value) -> i64 {
    row["day"].as_i64().unwrap_or(0)
}
/// The highest counts of each day; the old days thinned to one a month.
fn note_day(h: &mut Value, mut day: Value, today: i64) {
    let Some(days) = h["days"].as_array_mut() else {
        return;
    };
    if days.last().is_some_and(|row| day_number_of(row) == today) {
        let earlier = days.pop().unwrap_or_default();
        for (key, count) in earlier.as_object().into_iter().flatten() {
            let higher = count.as_u64().max(day[key.as_str()].as_u64());
            day[key.as_str()] = json!(higher);
        }
    }
    days.push(day);
    let mut month_kept = i64::MIN;
    days.retain(|row| {
        let day = day_number_of(row);
        let recent = day > today - KEPT_DAYS;
        let keep = recent || (day > today - KEPT_MONTHS_DAYS && day >= month_kept + MONTH_DAYS);
        if keep && !recent {
            month_kept = day;
        }
        keep
    });
}
/// The drive's own verdict counts once a second reading says the same.
fn note_own_verdict(h: &mut Value, own: Option<&str>, now: f64) {
    h["own"] = match own {
        None => Value::Null,
        Some(code) => {
            let before = h["own"]["code"].is_string();
            json!({"code": code, "again": before,
                "since": if before { h["own"]["since"].clone() } else { json!(now) }})
        }
    };
}
/// Since when there are unreadable places, and since when none.
fn note_unreadable(h: &mut Value, now: f64) {
    let Some(count) = count(h, Counter::Unreadable) else {
        return;
    };
    let since = |before: &Value, holds: bool| match (holds, before.is_number()) {
        (false, _) => Value::Null,
        (true, true) => before.clone(),
        (true, false) => json!(now),
    };
    let before = &h["unreadable_since"];
    h["unreadable_since"] = json!({
        "some": since(&before["some"], count > 0),
        "none": since(&before["none"], count == 0),
    });
}
/// Whether the drive says it is failing and was not asked a second time yet.
pub fn to_ask_again(h: &Value) -> bool {
    h["own"]["again"] == false
}

/// The name this counter is judged by: the standard's statistics when the drive has them.
fn key(h: &Value, counter: Counter) -> Option<&'static str> {
    let mut keys = counter.keys().into_iter();
    keys.find(|key| h["last"][*key].is_u64())
}
/// How high a counter is now.
pub fn count(h: &Value, counter: Counter) -> Option<u64> {
    h["settled"][key(h, counter)?].as_u64()
}
/// How much a counter grew since the drive was first seen.
pub fn since_start(h: &Value, counter: Counter) -> Option<u64> {
    let start = h["start"][key(h, counter)?].as_u64()?;
    Some(count(h, counter)?.saturating_sub(start))
}
/// By how much a counter grew on each day since `from` on which it grew. Only a count higher
/// than every one before it is growth, so one that goes up and down does not grow. `known`
/// is a count that needs no word any more (the cable was checked at it).
fn growth(h: &Value, counter: Counter, from: i64, known: u64) -> Vec<u64> {
    let Some(key) = key(h, counter) else {
        return vec![];
    };
    let mut highest = h["start"][key].as_u64().unwrap_or(0).max(known);
    let mut grown = vec![];
    for day in h["days"].as_array().into_iter().flatten() {
        let Some(count) = day[key].as_u64().filter(|count| *count > highest) else {
            continue;
        };
        if day_number_of(day) >= from {
            grown.push(count - highest);
        }
        highest = count;
    }
    grown
}

/// One sign of damage: its finding (drive_health.rs SMART_REASONS), whether it alone means
/// that the drive is failing, and its number for the alert.
#[derive(Clone, Debug, PartialEq)]
struct Sign {
    code: String,
    failing: bool,
    found: u64,
}
fn sign(code: &str, failing: bool, found: u64) -> Option<Sign> {
    Some(Sign {
        code: code.into(),
        failing,
        found,
    })
}
fn own_sign(h: &Value) -> Option<Sign> {
    let code = h["own"]["code"]
        .as_str()
        .filter(|_| h["own"]["again"] == true)?;
    sign(code, true, 0)
}
fn test_sign(tests: &Tests) -> Option<Sign> {
    if tests.failed_again {
        sign("test_failed_again", true, 0)
    } else if tests.failed {
        sign("test_failed", false, 0)
    } else {
        None
    }
}
fn unreadable_sign(h: &Value, now: f64) -> Option<Sign> {
    let places = count(h, Counter::Unreadable)?;
    // By the last reading, not by the clock: a drive that slept since has not said it again.
    let read_at = h["at"].as_f64().unwrap_or(now);
    let since = h["unreadable_since"]["some"].as_f64();
    let for_a_day = since.is_some_and(|since| read_at - since >= DAY);
    if places >= MANY_UNREADABLE || for_a_day {
        sign("few_unreadable", false, places)
    } else {
        None
    }
}
fn lost_data_sign(h: &Value, now: f64) -> Option<Sign> {
    let lost = damage(h, Counter::Uncorrectable, now);
    let unreadable = damage(h, Counter::Unreadable, now);
    if lost >= FAILING_LOST || (unreadable > 0 && lost >= FAILING_LOST_AND_UNREADABLE) {
        sign("lost_data_again", true, lost)
    } else if lost > 0 {
        sign("lost_data", false, lost)
    } else {
        None
    }
}
fn replaced_sign(h: &Value, now: f64) -> Option<Sign> {
    let sum = damage(h, Counter::Replaced, now);
    if sum > 0 {
        return sign("replaced_some", false, sum);
    }
    // Many from before NekoServer looked: said until the drive was found well once.
    let start = h["start"][key(h, Counter::Replaced)?].as_u64()?;
    let before = start.min(count(h, Counter::Replaced)?);
    if before < REPLACED_BEFORE || !h["well_again"].is_null() {
        return None;
    }
    sign(FROM_BEFORE, false, before)
}
/// Many more unreadable places and many more replaced ones, both in DAMAGE_DAYS.
fn spreading_sign(h: &Value, now: f64) -> Option<Sign> {
    let unreadable = damage(h, Counter::Unreadable, now);
    let spreads =
        unreadable >= FAILING_UNREADABLE && damage(h, Counter::Replaced, now) >= FAILING_REPLACED;
    spreads
        .then(|| sign("two_signs", true, unreadable))
        .flatten()
}
/// How much a counter grew in DAMAGE_DAYS.
fn damage(h: &Value, counter: Counter, now: f64) -> u64 {
    growth(h, counter, day_of(now) - DAMAGE_DAYS, 0)
        .iter()
        .sum()
}
/// What the signs together say: the one that means the drive is failing, else the first.
fn finding(h: &Value, tests: &Tests, now: f64) -> Option<Sign> {
    let signs: Vec<Sign> = [
        own_sign(h),
        test_sign(tests),
        spreading_sign(h, now),
        lost_data_sign(h, now),
        unreadable_sign(h, now),
        replaced_sign(h, now),
    ]
    .into_iter()
    .flatten()
    .collect();
    let failing = signs.iter().find(|sign| sign.failing).cloned();
    failing.or_else(|| signs.into_iter().next())
}
/// The history's level brought up to date, once two readings are in it. "Failing" never ends
/// by itself; a sign to watch ends only once the drive is well again.
pub fn judge(h: &mut Value, tests: &Tests, now: f64) {
    if h["level"] == REPLACE || h["readings"].as_u64().unwrap_or(0) < 2 {
        return;
    }
    let watched = h["level"] == WATCH;
    let found = finding(h, tests, now);
    // An old count stays as it is, so it does not keep the warning up.
    let nothing_new = found.as_ref().is_none_or(|sign| sign.code == FROM_BEFORE);
    if watched && nothing_new && well_again(h, tests, now) {
        h["well_again"] = json!({"at": now, "places": h["code"] == "few_unreadable"});
        h["level"] = json!(FINE);
        h["code"] = Value::Null;
    } else if let Some(found) = found {
        h["level"] = json!(if found.failing { REPLACE } else { WATCH });
        h["code"] = json!(found.code);
        h["found"] = json!(found.found);
        if !watched {
            h["since"] = json!(now);
        }
    }
}
/// No unreadable place for REPAIRED_AFTER, and a whole test passed since the warning. A drive
/// that takes no test is well once no sign is left.
fn well_again(h: &Value, tests: &Tests, now: f64) -> bool {
    let read_at = h["at"].as_f64().unwrap_or(now);
    let clean = match count(h, Counter::Unreadable) {
        Some(_) => h["unreadable_since"]["none"]
            .as_f64()
            .is_some_and(|since| read_at - since >= REPAIRED_AFTER),
        None => true,
    };
    let since = h["since"].as_f64().unwrap_or(now);
    clean && (tests.none || tests.passed_at > since)
}

/// "I checked the cable" was pressed at `at`: errors count from here on.
pub fn cable_checked(h: &mut Value, at: f64) {
    if h["cable_checked"]["at"]
        .as_f64()
        .is_some_and(|known| known >= at)
    {
        return;
    }
    let mut known = json!({"at": at});
    for key in Counter::Cable.keys() {
        // The last reading as it came: an error it already holds is not a new one.
        known[key] = json!(h["last"][key].as_u64().max(h["settled"][key].as_u64()));
    }
    h["cable_checked"] = known;
}
/// The cable errors of the last days, when they ask for a look at the cable: enough of them,
/// and no sign of damage, which comes first.
pub fn cable_errors(h: &Value, now: f64) -> Option<u64> {
    let today = day_of(now);
    let key = key(h, Counter::Cable)?;
    let known = h["cable_checked"][key].as_u64().unwrap_or(0);
    let grown = growth(h, Counter::Cable, today - CABLE_DAYS + 1, known);
    let sum: u64 = grown.iter().sum();
    let often = grown.len() > 1 && sum >= CABLE_ERRORS;
    let at_once = grown.iter().any(|errors| *errors >= CABLE_ERRORS_A_DAY);
    let damaged = [
        Counter::Unreadable,
        Counter::Uncorrectable,
        Counter::Replaced,
    ]
    .iter()
    .any(|counter| !growth(h, *counter, today - DAMAGE_DAYS, 0).is_empty());
    ((often || at_once) && !damaged && h["level"] == FINE).then_some(sum)
}

/// Whether NekoServer began to follow this drive less than a day ago.
pub fn is_new(h: &Value, now: f64) -> bool {
    h["first_at"].as_f64().is_none_or(|first| now - first < DAY)
}

/// What the page shows under "About this drive's health".
pub fn details(h: &Value) -> Value {
    let row =
        |counter: Counter| json!({"count": count(h, counter), "new": since_start(h, counter)});
    json!({
        "since": h["first_at"],
        "hours": h["hours"],
        "unreadable": row(Counter::Unreadable),
        "replaced": row(Counter::Replaced),
        "cable": row(Counter::Cable),
        "well_again": h["well_again"],
    })
}

#[cfg(test)]
#[path = "tests_drive_history.rs"]
mod tests;
