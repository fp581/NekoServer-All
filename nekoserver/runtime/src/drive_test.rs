//! Each drive tests itself once a month, a part at a time, when nothing else is at work.
//!
//! The drive does the test: it reads its own surface, and NekoServer only starts it, looks how
//! far it is and stops it (self_test.rs has the only commands given). A hard drive is read in
//! parts of about PART_MINUTES, so that a backup never waits for a test and a test is never
//! begun from the start again. An SSD does its own short test. The test gives way: every
//! STEP_SECONDS the program looks whether another task has begun, and stops the drive's test
//! when one has. The part is then done again another night.
//!
//! `nekoserver-drive-test.timer` runs `night` at quiet hours, and "Test this drive now" on
//! the dashboard `asked` (drive_care.rs). Both keep what was done in one note (NOTE), beside
//! the drives' histories (drive_history.rs), which say which drives there are and which are
//! failing: a failing drive is not worked harder. Only this program writes that note, one
//! run at a time.
use crate::{
    array_health::{line, md_arrays},
    collect,
    common::{self, num, Result},
    drive_history::{self, day_of, Folder, Tests},
    known_drives::{names_in, pulled_from_btrfs, text},
    quiet,
    self_test::{self, Able, State, Test},
    Args,
};
use chrono::{DateTime, Datelike, Local, Months, Timelike};
use serde_json::{json, Value};
use std::{
    collections::BTreeSet,
    fs,
    path::{Path, PathBuf},
    thread,
    time::Duration,
};

const NOTE: &str = "round.json";
const FORMAT: &str = "neko-drive-tests-v1";
const READ_LIMIT: usize = 1_000_000;
/// One run at a time.
const LOCK: &str = "test.lock";
/// How long the program waits for one that is just ending.
const LOCK_WAIT: Duration = Duration::from_secs(30);

/// How much of a hard drive's surface is read at a time, in minutes by the drive's own
/// estimate; the smaller part is for a night with less room, and for a drive whose test had
/// to give way.
const PART_MINUTES: u64 = 45;
const SMALL_PART_MINUTES: u64 = 20;
/// The hour from which no test runs at night any more.
const NIGHT_ENDS: u32 = 7;
/// The time kept free between a test and the next task of NekoServer's, in seconds.
const MARGIN: f64 = 900.0;
/// How often the program looks whether to give way, and how often it asks the drive how far
/// it is (a short test at every step), in seconds.
const STEP_SECONDS: u64 = 15;
const LOOK_SECONDS: u64 = 60;
/// How long a drive gets to begin a test.
const BEGIN_SECONDS: u64 = 120;
/// Answers in a row that cannot be read before the drive counts as gone.
const SILENT_LOOKS: u32 = 5;
/// How many times its own estimate a test may take.
const TOO_LONG: u64 = 3;
/// Nights in a row on which the drive cut its test off, or never ended it, before NekoServer
/// asks less of it.
const PATIENT_NIGHTS: u64 = 3;
/// Nights without a chance before a sleeping drive is woken for its test, once a night.
const NIGHTS_ASLEEP: i64 = 10;
/// Short tests a drive in a USB case must finish before its whole surface is read: many cases
/// send the drive to sleep, or cut its test off.
const USB_SHORT_TESTS: u64 = 2;
/// A hard drive this warm (°C) is not worked harder.
const TOO_WARM: f64 = 50.0;
/// How long the program watches whether a drive is in use, and what counts as use (bytes a
/// second).
const WATCH_SECONDS: u64 = 120;
const IN_USE: u64 = 5_000_000;
/// The longest a test somebody asked for waits for other tasks and goes on, in seconds, and
/// how long it waits before it tries again.
const ASKED_LIMIT: u64 = 3 * 86_400;
const ASKED_WAIT: u64 = 60;
/// The bits of smartctl's exit code that say the test was not started.
const EXIT_NOT_STARTED: i32 = 0b111;

/// The computer, as the program sees it (a test gives its own).
trait World {
    /// Runs smartctl: its exit code and answer.
    fn ask(&self, command: &[String]) -> (i32, Value);
    fn quiet(&self) -> bool;
    fn now(&self) -> DateTime<Local>;
    fn wait(&self, seconds: u64);
    /// Seconds until the next backup, check or update night.
    fn free(&self) -> f64;
    /// Which of these disks are in use.
    fn in_use(&self, devs: &[String]) -> BTreeSet<String>;
    /// This start of the computer.
    fn boot(&self) -> String;
    /// Linux tests its drives on a schedule of its own (smartd).
    fn own_schedule(&self) -> bool;
}

/// A drive that may be tested.
#[derive(Clone, Debug)]
struct Drive {
    id: String,
    dev: String,
    by_id: String,
    usb: bool,
    failing: bool,
}
impl Drive {
    fn path(&self) -> String {
        format!("/dev/{}", self.dev)
    }
}
/// The connected drives that have a history, each in a mirror that lacks nothing or in none.
fn drives(disks: &[Value], folder: &Folder, weak: &BTreeSet<String>) -> Vec<Drive> {
    let known = folder.known();
    let of = |disk: &Value| {
        let by_id = text(&disk["by_id"]);
        let (id, history) = known
            .iter()
            .find(|(_, history)| !by_id.is_empty() && history["by_id"] == by_id)?;
        let alone = disk["array"]
            .as_str()
            .is_none_or(|array| !weak.contains(array));
        alone.then(|| Drive {
            id: id.clone(),
            dev: text(&disk["dev"]).into(),
            by_id: by_id.into(),
            usb: disk["transport"] == "usb",
            failing: history["level"] == drive_history::REPLACE,
        })
    };
    disks.iter().filter_map(of).collect()
}

/// The month whose round belongs to this day. The 1st is the monthly check's, so a new round
/// begins on the 2nd.
fn round_of(now: DateTime<Local>) -> String {
    let day = now.date_naive();
    let month = if day.day() == 1 {
        day.checked_sub_months(Months::new(1)).unwrap_or(day)
    } else {
        day
    };
    month.format("%Y-%m").to_string()
}

/// How a test ended.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Ending {
    Passed,
    Failed(Option<u64>),
    /// NekoServer stopped it for another task.
    GaveWay,
    /// The drive ended it before it was done, or did not begin it.
    Cut,
    /// It did not end in time.
    Stuck,
    /// The drive does not answer any more.
    Gone,
}

/// The program at work: the drives and its note.
struct Program<'a> {
    world: &'a dyn World,
    folder: &'a Folder,
    drives: Vec<Drive>,
    note: Value,
}
impl Program<'_> {
    fn new<'a>(world: &'a dyn World, folder: &'a Folder, drives: Vec<Drive>) -> Program<'a> {
        Program {
            world,
            folder,
            drives,
            note: read_note(folder),
        }
    }
    fn save(&self) -> Result<()> {
        common::atomic_json(&self.folder.0.join(NOTE), &self.note)
    }
    fn record(&mut self, drive: &Drive) -> &mut Value {
        let record = &mut self.note["drives"][drive.id.as_str()];
        record["by_id"] = json!(drive.by_id);
        record
    }
    fn today(&self) -> i64 {
        day_of(self.world.now().timestamp() as f64)
    }

    /// One run of the timer: a few short tests, or one long part.
    fn night(&mut self) -> Result<()> {
        if self.world.now().hour() >= NIGHT_ENDS || !self.world.quiet() {
            return Ok(());
        }
        let own_schedule = self.world.own_schedule();
        self.note["own_schedule"] = json!(own_schedule);
        if own_schedule {
            self.read_other_tests();
            return self.save();
        }
        let due = self.due();
        self.save()?;
        if due.is_empty() {
            return Ok(());
        }
        let devs: Vec<String> = due.iter().map(|drive| drive.dev.clone()).collect();
        let in_use = self.world.in_use(&devs);
        for drive in due.iter().filter(|drive| !in_use.contains(&drive.dev)) {
            if !self.world.quiet() {
                break;
            }
            let done = self.next_test(drive, false)?;
            if done.is_some_and(|(test, _)| test != Test::Short) {
                break;
            }
        }
        Ok(())
    }
    /// The drives whose test of this month is not done, the one that waited longest first.
    fn due(&mut self) -> Vec<Drive> {
        let now = self.world.now();
        let (round, today) = (round_of(now), self.today());
        let mut due = vec![];
        for drive in self
            .drives
            .clone()
            .into_iter()
            .filter(|drive| !drive.failing)
        {
            let record = self.record(&drive);
            // A part that failed is read again on another night, not twice in one.
            let failed_today = record["failures"]
                .as_array()
                .and_then(|failures| failures.last())
                .is_some_and(|failure| failure["day"] == today);
            if record["done"] == round.as_str() || failed_today {
                continue;
            }
            if !record["since"].is_i64() {
                record["since"] = json!(today);
                record["begun"] = json!(round);
            }
            due.push((record["tested_at"].as_f64().unwrap_or(0.0), drive));
        }
        due.sort_by(|a, b| a.0.total_cmp(&b.0));
        due.into_iter().map(|(_, drive)| drive).collect()
    }

    /// The next test of this drive, done: which one and how it ended. None when it cannot be
    /// tested now. `asked`: somebody pressed "Test this drive", so a sleeping drive is woken
    /// and the next task is not waited for.
    fn next_test(&mut self, drive: &Drive, asked: bool) -> Result<Option<(Test, Ending)>> {
        let Some(answer) = self.answer(drive, asked) else {
            return self.save().map(|()| None);
        };
        let able = Able::of(&answer);
        if too_warm(&answer, &able) || matches!(self_test::state(&answer), State::Running(_)) {
            return self.save().map(|()| None); // a test somebody else started is left alone
        }
        self.describe(drive, &able);
        let cannot = if able.old_tool {
            Some("old_tool")
        } else {
            (!able.tests).then_some("no_tests")
        };
        self.record(drive)["cannot"] = json!(cannot);
        if cannot.is_some() {
            self.finish_round(drive);
            return self.save().map(|()| None);
        }
        let Some((test, minutes)) = self.choose(drive, &able, asked) else {
            return self.save().map(|()| None);
        };
        let ending = self.run(drive, &test, minutes)?;
        self.take_down(drive, &able, &test, ending);
        self.save()?;
        Ok(Some((test, ending)))
    }
    /// What the drive says of itself now. None while it sleeps, unless it had no chance for
    /// NIGHTS_ASLEEP nights: it is then woken, once a night.
    fn answer(&mut self, drive: &Drive, asked: bool) -> Option<Value> {
        let today = self.today();
        let (code, answer) = self.world.ask(&self_test::ask(&drive.path(), asked));
        if asked || code != crate::drive_health::EXIT_ASLEEP {
            return answer["smartctl"].is_object().then_some(answer);
        }
        let record = self.record(drive);
        let last_chance = record["tested_day"].as_i64().max(record["since"].as_i64());
        let waited = today - last_chance.unwrap_or(today);
        if waited < NIGHTS_ASLEEP || record["woken_day"] == today {
            return None;
        }
        record["woken_day"] = json!(today);
        let (_, answer) = self.world.ask(&self_test::ask(&drive.path(), true));
        answer["smartctl"].is_object().then_some(answer)
    }
    /// What the page says about the drive's test: which one it gets, and how long it takes.
    fn describe(&mut self, drive: &Drive, able: &Able) {
        let whole = able.turning && able.long_minutes > 0;
        let short_only = !whole || self.record(drive)["short_only"] == true;
        let record = self.record(drive);
        record["blocks"] = json!(able.blocks);
        record["whole"] = json!(!short_only);
        record["minutes"] = json!(if short_only {
            able.short_minutes
        } else {
            able.long_minutes
        });
    }
    /// The test to do now, with the minutes it takes; None when there is no time for it.
    fn choose(&mut self, drive: &Drive, able: &Able, asked: bool) -> Option<(Test, u64)> {
        let left = if asked {
            f64::INFINITY
        } else {
            self.minutes_left()
        };
        let fits = |minutes: u64| minutes as f64 <= left;
        let short = (Test::Short, able.short_minutes);
        let record = self.record(drive);
        let proven = !drive.usb || record["short_passed"].as_u64().unwrap_or(0) >= USB_SHORT_TESTS;
        if record["whole"] != true || !proven {
            return fits(able.short_minutes).then_some(short);
        }
        if !able.in_parts || able.blocks == 0 {
            // The whole surface at once, in a night with room for it; else the short test.
            let long = (Test::Long, able.long_minutes);
            return [long, short]
                .into_iter()
                .find(|(_, minutes)| fits(*minutes));
        }
        let sizes = if record["small"] == true {
            &[SMALL_PART_MINUTES][..]
        } else {
            &[PART_MINUTES, SMALL_PART_MINUTES][..]
        };
        let minutes = *sizes.iter().find(|minutes| fits(**minutes))?;
        let from = record["next"].as_u64().filter(|n| *n < able.blocks);
        Some((part_from(from.unwrap_or(0), able, minutes), minutes))
    }
    /// Minutes until the night ends, or until MARGIN before the next task.
    fn minutes_left(&self) -> f64 {
        let now = self.world.now();
        let gone = f64::from(now.num_seconds_from_midnight());
        let night = f64::from(NIGHT_ENDS) * 3600.0 - gone;
        night.min(self.world.free() - MARGIN) / 60.0
    }

    /// Starts the test and stays with it until it ends or must give way.
    fn run(&mut self, drive: &Drive, test: &Test, minutes: u64) -> Result<Ending> {
        let dev = drive.path();
        let (now, boot) = (self.world.now().timestamp(), self.world.boot());
        let before = self_test::log(&self.world.ask(&self_test::look(&dev)).1);
        let part = match test {
            Test::Part { from, to } => json!([from, to]),
            _ => Value::Null,
        };
        let today = self.today();
        let record = self.record(drive);
        record["at_work"] = json!({"boot": boot, "part": part, "percent": 0});
        record["tested_at"] = json!(now);
        record["tested_day"] = json!(today);
        // Noted before it starts: a run that is cut off leaves word of what to stop.
        self.save()?;
        let (code, _) = self.world.ask(&self_test::start(&dev, test));
        let ending = if code >= 0 && code & EXIT_NOT_STARTED == 0 {
            self.stay_with(drive, test, minutes, &before)?
        } else {
            Ending::Cut
        };
        // Also after a start that got no answer: the drive may have begun all the same.
        if code < 0 || matches!(ending, Ending::GaveWay | Ending::Stuck) {
            self.world.ask(&self_test::stop(&dev));
        }
        self.record(drive)["at_work"] = Value::Null;
        Ok(ending)
    }
    fn stay_with(
        &mut self,
        drive: &Drive,
        test: &Test,
        minutes: u64,
        before: &Value,
    ) -> Result<Ending> {
        let every = if *test == Test::Short {
            STEP_SECONDS
        } else {
            LOOK_SECONDS
        };
        let limit = (TOO_LONG * minutes * 60).max(BEGIN_SECONDS * 2);
        let (mut waited, mut silent, mut begun) = (0, 0, false);
        while waited < limit {
            self.world.wait(STEP_SECONDS);
            waited += STEP_SECONDS;
            if !self.world.quiet() {
                return Ok(Ending::GaveWay);
            }
            if waited % every != 0 {
                continue;
            }
            let answer = self.world.ask(&self_test::look(&drive.path())).1;
            let state = self_test::state(&answer);
            silent = if state == State::Unread {
                silent + 1
            } else {
                0
            };
            match state {
                State::Running(percent) => {
                    begun = true;
                    self.show_percent(drive, percent)?;
                }
                State::Unread if silent >= SILENT_LOOKS => return Ok(Ending::Gone),
                State::Unread => {}
                // The drive still tells of its last test until the new one is in its list.
                _ if !begun && self_test::log(&answer) == *before => {
                    if waited >= BEGIN_SECONDS {
                        return Ok(Ending::Cut);
                    }
                }
                State::Passed | State::Never => return Ok(Ending::Passed),
                State::Failed(block) => return Ok(Ending::Failed(block)),
                State::Cut => return Ok(Ending::Cut),
            }
        }
        Ok(Ending::Stuck)
    }
    fn show_percent(&mut self, drive: &Drive, percent: u64) -> Result<()> {
        let record = self.record(drive);
        if record["at_work"]["percent"] == percent {
            return Ok(());
        }
        record["at_work"]["percent"] = json!(percent);
        self.save()
    }

    /// What the ending means for the drive's round.
    fn take_down(&mut self, drive: &Drive, able: &Able, test: &Test, ending: Ending) {
        let (now, today) = (self.world.now().timestamp(), self.today());
        let record = self.record(drive);
        match ending {
            Ending::Passed => {
                record["cut"] = Value::Null;
                record["stuck"] = Value::Null;
                self.passed(drive, able, test);
            }
            Ending::Failed(block) => {
                let failure = json!({"day": today, "part": test.part(), "block": block});
                push(&mut record["failures"], failure);
                record["last"] = json!({"at": now, "passed": false});
            }
            Ending::GaveWay => record["small"] = json!(true),
            Ending::Cut => {
                if count_night(&mut record["cut"], today) >= PATIENT_NIGHTS {
                    self.ask_less(drive, test);
                }
            }
            Ending::Stuck => {
                if count_night(&mut record["stuck"], today) >= PATIENT_NIGHTS {
                    record["remark"] = json!("no_end");
                    self.finish_round(drive);
                }
            }
            Ending::Gone => {}
        }
    }
    fn passed(&mut self, drive: &Drive, able: &Able, test: &Test) {
        let now = self.world.now().timestamp();
        let record = self.record(drive);
        let whole = match test {
            Test::Part { to, .. } => {
                record["next"] = json!(to + 1);
                to + 1 >= able.blocks
            }
            Test::Long => true,
            Test::Short => {
                let passed = record["short_passed"].as_u64().unwrap_or(0) + 1;
                record["short_passed"] = json!(passed);
                // In a USB case the first short tests only show that the case lets them end.
                record["whole"] != true || !able.in_parts
            }
        };
        if whole {
            record["last"] = json!({"at": now, "passed": true});
            record["passed_at"] = json!(now);
            record["failures"] = json!([]);
            record["remark"] = Value::Null;
            self.finish_round(drive);
        }
    }
    /// The drive's test was cut off night after night. A USB case that stops the long test
    /// may let the short one end; one that stops that too is left until next month.
    fn ask_less(&mut self, drive: &Drive, test: &Test) {
        let record = self.record(drive);
        record["cut"] = Value::Null;
        if drive.usb && *test != Test::Short {
            record["short_only"] = json!(true);
        } else {
            record["remark"] = json!(if drive.usb { "usb_cut" } else { "no_end" });
            self.finish_round(drive);
        }
    }
    /// Nothing more to do for this drive until the next month's round.
    fn finish_round(&mut self, drive: &Drive) {
        let round = round_of(self.world.now());
        let record = self.record(drive);
        record["done"] = json!(round);
        for key in ["since", "begun", "next", "small", "stuck"] {
            record[key] = Value::Null;
        }
    }

    /// Somebody pressed "Test this drive": its whole test, from the start, that waits while
    /// another task is at work and then goes on.
    fn asked(&mut self, id: &str) -> Result<()> {
        let found = self.drives.iter().find(|drive| drive.id == id).cloned();
        let Some(drive) = found.filter(|drive| !drive.failing) else {
            return Ok(());
        };
        let (round, today) = (round_of(self.world.now()), self.today());
        let record = self.record(&drive);
        for key in ["done", "next", "remark"] {
            record[key] = Value::Null;
        }
        record["asked"] = json!(true);
        record["since"] = json!(today);
        record["begun"] = json!(round);
        self.save()?;
        self.see_it_through(&drive)?;
        self.record(&drive)["asked"] = Value::Null;
        self.save()
    }
    fn see_it_through(&mut self, drive: &Drive) -> Result<()> {
        let began = self.world.now().timestamp();
        let mut cut = 0;
        while (self.world.now().timestamp() - began) < ASKED_LIMIT as i64 {
            let ending = if self.world.quiet() {
                self.next_test(drive, true)?.map(|(_, ending)| ending)
            } else {
                None
            };
            if self.record(drive)["done"].is_string() {
                return Ok(());
            }
            match ending {
                Some(Ending::Passed) => {}
                // The same part is read again on another night before the drive is judged.
                Some(Ending::Failed(_) | Ending::Stuck) => return Ok(()),
                Some(Ending::Cut | Ending::Gone) => {
                    cut += 1;
                    if cut >= PATIENT_NIGHTS {
                        return Ok(());
                    }
                }
                Some(Ending::GaveWay) | None => self.world.wait(ASKED_WAIT),
            }
        }
        Ok(())
    }

    /// Linux tests the drives itself: NekoServer starts none, and reads how those ended.
    fn read_other_tests(&mut self) {
        let (now, today) = (self.world.now().timestamp(), self.today());
        for drive in self.drives.clone() {
            let (_, answer) = self.world.ask(&self_test::ask(&drive.path(), false));
            let state = self_test::state(&answer);
            if matches!(state, State::Unread | State::Running(_)) {
                continue;
            }
            let newest = self_test::log(&answer)[0].clone();
            let record = self.record(&drive);
            let first_look = !record.as_object().is_some_and(|r| r.contains_key("other"));
            let seen = record["other"] == newest;
            record["other"] = newest;
            if seen || first_look {
                continue; // an ending from before NekoServer looked is no news
            }
            match state {
                State::Passed => {
                    record["last"] = json!({"at": now, "passed": true});
                    record["passed_at"] = json!(now);
                    record["failures"] = json!([]);
                }
                State::Failed(block) => {
                    let failure = json!({"day": today, "part": "other", "block": block});
                    push(&mut record["failures"], failure);
                    record["last"] = json!({"at": now, "passed": false});
                }
                _ => {}
            }
        }
    }

    /// A run that was cut off may have left a test at work: stopped when it began since the
    /// computer started. One from before is gone with the start, and its part is done again.
    fn stop_left_over(&mut self) -> Result<()> {
        let boot = self.world.boot();
        for drive in self.drives.clone() {
            let record = self.record(&drive);
            let left = record["at_work"]["boot"] == boot.as_str();
            record["at_work"] = Value::Null;
            record["asked"] = Value::Null;
            if left {
                let look = self.world.ask(&self_test::look(&drive.path())).1;
                if matches!(self_test::state(&look), State::Running(_)) {
                    self.world.ask(&self_test::stop(&drive.path()));
                }
            }
        }
        self.save()
    }
}
/// The part of the surface that the drive reads in about `minutes`, from block `from` on. A
/// rest too small for a part of its own is taken with it.
fn part_from(from: u64, able: &Able, minutes: u64) -> Test {
    let size = able.blocks / able.long_minutes.max(1) * minutes;
    let end = from.saturating_add(size.max(1));
    let last = able.blocks.saturating_sub(1);
    let to = if end + size / 10 >= last {
        last
    } else {
        end - 1
    };
    Test::Part { from, to }
}
fn too_warm(answer: &Value, able: &Able) -> bool {
    let warm = num(&answer["temperature"]["current"], TOO_WARM, 150.0).is_number();
    (able.turning && warm) || crate::drive_health::too_hot(answer)
}
fn push(list: &mut Value, entry: Value) {
    if !list.is_array() {
        *list = json!([]);
    }
    if let Some(rows) = list.as_array_mut() {
        rows.push(entry);
    }
}
/// Counts a night, once: how many there were since the last test that ended.
fn count_night(nights: &mut Value, today: i64) -> u64 {
    let before = nights["nights"].as_u64().unwrap_or(0);
    let count = if nights["day"] == today {
        before
    } else {
        before + 1
    };
    *nights = json!({"day": today, "nights": count});
    count
}

/// The program's note, or a new one.
fn read_note(folder: &Folder) -> Value {
    let found = common::json(&folder.0.join(NOTE), READ_LIMIT);
    if found["format"] == FORMAT && found["drives"].is_object() {
        found
    } else {
        json!({"format": FORMAT, "drives": {}})
    }
}
/// What the collector reads of the note.
pub struct Results(Value);
impl Results {
    pub fn here() -> Results {
        Results(read_note(&Folder::here()))
    }
    fn of(&self, id: &str) -> &Value {
        &self.0["drives"][id]
    }
    /// What the drive's tests found, for its judgement.
    pub fn tests(&self, id: &str) -> Tests {
        let record = self.of(id);
        let failures = record["failures"].as_array().map_or(&[][..], Vec::as_slice);
        let again = |(n, failure): (usize, &Value)| {
            let earlier = &failures[..n];
            earlier
                .iter()
                .any(|e| e["part"] == failure["part"] && e["day"] != failure["day"])
        };
        Tests {
            failed: !failures.is_empty(),
            failed_again: failures.iter().enumerate().any(again),
            passed_at: record["passed_at"].as_f64().unwrap_or(0.0),
            none: record["cannot"].is_string(),
        }
    }
    /// When a test of the drive last ended with an answer about it.
    pub fn changed_at(&self, id: &str) -> f64 {
        self.of(id)["last"]["at"].as_f64().unwrap_or(0.0)
    }
    /// What the page shows of the drive's test.
    pub fn shown(&self, id: &str, now: DateTime<Local>) -> Value {
        let record = self.of(id);
        let at_work = &record["at_work"];
        let begun = record["begun"].as_str();
        json!({
            "running": at_work.is_object(),
            "asked": record["asked"] == true,
            "percent": percent_done(record),
            "last": record["last"],
            "whole": record["whole"],
            "minutes": record["minutes"],
            "cannot": record["cannot"],
            "remark": if record["short_only"] == true { json!("usb_short") } else { record["remark"].clone() },
            "late": begun.is_some_and(|begun| begun != round_of(now)),
            "own_schedule": self.0["own_schedule"] == true,
            "waiting": begun.is_some(),
        })
    }
}
/// How much of the drive's whole test is done, in percent, the part at work counted in. None
/// before anything is.
fn percent_done(record: &Value) -> Option<u64> {
    let at_work = &record["at_work"];
    let part_done = at_work["percent"].as_u64();
    let part = (at_work["part"][0].as_u64(), at_work["part"][1].as_u64());
    let blocks = match (part, part_done) {
        ((Some(from), Some(to)), Some(percent)) => from + (to - from) / 100 * percent,
        (_, Some(percent)) => return Some(percent),
        _ => record["next"].as_u64()?,
    };
    let all = record["blocks"].as_u64().filter(|all| *all > 0)?;
    Some((u128::from(blocks) * 100 / u128::from(all)).min(99) as u64)
}

/// The computer itself.
struct Server {
    data: PathBuf,
    boot: String,
}
impl World for Server {
    fn ask(&self, command: &[String]) -> (i32, Value) {
        const ANSWER_SECONDS: u64 = 60;
        let command: Vec<&str> = command.iter().map(String::as_str).collect();
        let (code, said) = common::probe(&command, ANSWER_SECONDS);
        (code, serde_json::from_str(&said).unwrap_or(Value::Null))
    }
    fn quiet(&self) -> bool {
        quiet::now(&self.data)
    }
    fn now(&self) -> DateTime<Local> {
        Local::now()
    }
    fn wait(&self, seconds: u64) {
        thread::sleep(Duration::from_secs(seconds));
    }
    fn free(&self) -> f64 {
        let now = common::now();
        let next = collect::JOBS
            .iter()
            .chain([&*collect::CARDS_JOB])
            // Hourly where it is on, so there is never room before it: it is given way to.
            .filter(|job| job.0 != "archive")
            .filter_map(|job| collect::timer_of(job.2)["next_run_at"].as_f64());
        next.map(|at| at - now)
            .filter(|left| *left > 0.0)
            .fold(f64::INFINITY, f64::min)
    }
    fn in_use(&self, devs: &[String]) -> BTreeSet<String> {
        if film_open(Path::new("/proc")) {
            return devs.iter().cloned().collect();
        }
        let read = || fs::read_to_string("/proc/diskstats").unwrap_or_default();
        let before = read();
        self.wait(WATCH_SECONDS);
        busy_disks(&before, &read(), devs)
    }
    fn boot(&self) -> String {
        self.boot.clone()
    }
    fn own_schedule(&self) -> bool {
        const SETTINGS: [&str; 2] = ["/etc/smartd.conf", "/etc/smartmontools/smartd.conf"];
        const SERVICES: [&str; 2] = ["smartd.service", "smartmontools.service"];
        let scheduled = |file: &&str| fs::read_to_string(file).is_ok_and(|text| schedules(&text));
        SETTINGS.iter().any(scheduled)
            && SERVICES.iter().any(|unit| crate::assist::unit_active(unit))
    }
}
/// Whether smartd's settings have it start tests (its directive `-s`).
fn schedules(settings: &str) -> bool {
    settings
        .lines()
        .filter(|line| !line.trim_start().starts_with('#'))
        .any(|line| line.split_whitespace().any(|word| word == "-s"))
}
/// The disks that read or wrote IN_USE or more between two readings of /proc/diskstats.
fn busy_disks(before: &str, after: &str, devs: &[String]) -> BTreeSet<String> {
    const SECTOR: u64 = 512;
    let sectors = |stats: &str, dev: &str| -> u64 {
        let rows = stats
            .lines()
            .map(|line| line.split_whitespace().collect::<Vec<_>>());
        let mut of_dev = rows.filter(|row| row.get(2) == Some(&dev));
        let row = of_dev.next().unwrap_or_default();
        // Sectors read and sectors written.
        let number = |n: usize| row.get(n).and_then(|word| word.parse::<u64>().ok());
        number(5).unwrap_or(0) + number(9).unwrap_or(0)
    };
    let busy = |dev: &&String| {
        let moved = sectors(after, dev).saturating_sub(sectors(before, dev));
        moved * SECTOR >= IN_USE * WATCH_SECONDS
    };
    devs.iter().filter(busy).cloned().collect()
}
/// Whether Jellyfin has a film open: it is being played, or read for another reason.
fn film_open(proc: &Path) -> bool {
    const READ_FILMS: [&str; 2] = ["ffmpeg", "jellyfin"];
    const FILMS: [&str; 9] = [
        "mkv", "mp4", "avi", "m4v", "ts", "mov", "webm", "m2ts", "mpg",
    ];
    let plays = |process: &fs::DirEntry| {
        let name = fs::read_to_string(process.path().join("comm")).unwrap_or_default();
        READ_FILMS.contains(&name.trim())
    };
    let film = |file: PathBuf| {
        let kind = file.extension().and_then(|kind| kind.to_str());
        kind.is_some_and(|kind| FILMS.contains(&kind.to_ascii_lowercase().as_str()))
    };
    let open_files = |process: fs::DirEntry| fs::read_dir(process.path().join("fd"));
    fs::read_dir(proc)
        .into_iter()
        .flatten()
        .flatten()
        .filter(plays)
        .flat_map(|process| open_files(process).into_iter().flatten().flatten())
        .filter_map(|open| fs::read_link(open.path()).ok())
        .any(film)
}

/// The mirrors that lack a drive, are being filled or do not say how they are.
fn weak_mirrors(block: &Path, btrfs: &Path) -> BTreeSet<String> {
    let mut weak: BTreeSet<String> = md_arrays(block)
        .iter()
        .filter(|row| !["healthy", "warning"].contains(&text(&row["status"])))
        .map(|row| text(&row["id"]).to_string())
        .collect();
    for uuid in names_in(btrfs) {
        let members = btrfs.join(&uuid).join("devinfo");
        let missing = |id: &String| line(&members.join(id).join("missing"));
        let lacks = names_in(&members)
            .iter()
            .any(|id| missing(id).as_deref() == Some("1"));
        if lacks || !pulled_from_btrfs(&uuid).is_empty() {
            weak.insert(format!("btrfs-{uuid}"));
        }
    }
    weak
}

/// The command `drive-test`: the night's run, the test somebody asked for (`request` names the
/// file that says which drive), or the end of a run that was cut off (`abort`).
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfg = common::json(&a.path("config")?, 2_000_000);
    let folder = Folder::here();
    let ending = a.flag("abort");
    let _lock = match common::lock_wait(&folder.0.join(LOCK), LOCK_WAIT) {
        Ok(held) => held,
        // Another run is at work: the night's comes again, and what it does is not this one's
        // to stop.
        Err(_) if ending || !a.flag("request") => return Ok(()),
        Err(why) => return Err(why),
    };
    let server = Server {
        data: PathBuf::from(text(&cfg["data_mount"])),
        boot: line(Path::new("/proc/sys/kernel/random/boot_id")).unwrap_or_default(),
    };
    let disks = crate::drives::disks(&cfg);
    // A test left behind is stopped on every drive, also in a mirror that lost one since.
    let all = drives(&disks, &folder, &BTreeSet::new());
    Program::new(&server, &folder, all).stop_left_over()?;
    if ending {
        return Ok(());
    }
    let weak = weak_mirrors(Path::new("/sys/block"), Path::new("/sys/fs/btrfs"));
    let mut program = Program::new(&server, &folder, drives(&disks, &folder, &weak));
    match a.0.get("request") {
        Some(file) => program.asked(text(&common::json(Path::new(file), 64_000)["drive"])),
        None => program.night(),
    }
}

#[cfg(test)]
#[path = "tests_drive_test.rs"]
mod tests;
