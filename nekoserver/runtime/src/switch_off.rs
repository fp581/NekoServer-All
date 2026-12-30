//! "Prepare to switch off" (DASHBOARD.md, "Switch your server off"): before someone opens
//! the case or moves the server, no new task starts, running ones end by themselves, the
//! apps close in order, Docker stops and every drive is written out. The page then says
//! that it is safe, and has the buttons that switch the server off or restart it.
//!
//! Nothing it stops may stay stopped. What it stops is in a note on the system drive first
//! (note.rs), and four ways lead back:
//! - after `PAUSE_SECS` without a switch-off, everything starts again;
//! - after any restart, planned or not, the resume service starts what the note names
//!   (after.rs), and systemd starts the timers itself: they are stopped, never disabled;
//! - this program, ended by force, is started again by systemd and goes on from the note;
//! - any step that fails starts everything again, and the page says why.
//!
//! It holds the operation lock and the backups' lock while the apps are closed, so whatever
//! gives way to those gives way to this too. While it still waits it holds neither: a backup
//! in line for the lock would give way to it for hours, and it would wait for that backup.
//! The dashboard's own buttons are refused meanwhile all the same (`pausing`).
pub(crate) mod after;
mod close;
mod machine;
mod note;
pub(crate) mod page;
mod starts;
mod waits;

use crate::{
    clean_stop,
    common::{self, Error, Result},
    control::random_hex,
    words::{filled, listed, How, Technical},
    Args,
};
use close::Which;
use note::{fact, Ask, Files, Note, Phase, Power, Saved};
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    path::Path,
};

/// Seconds the server stays ready before everything starts again by itself: changing a
/// drive takes about half an hour, and the apps are back the same evening.
const PAUSE_SECS: u64 = 2 * 3600;
/// The shortest and longest pause `--pause` takes (the lab shortens it).
const PAUSE_RANGE: std::ops::RangeInclusive<u64> = 10..=24 * 3600;
/// Seconds a task at work is waited for. No task of NekoServer's takes this long.
const LONGEST_WAIT: f64 = 12.0 * 3600.0;
/// Seconds a family member's backup to this server is waited for, as before a restart for
/// Linux updates: theirs goes on with the next one.
const FAMILY_WAIT: f64 = 20.0 * 60.0;
/// Seconds between two looks at the tasks at work, and at what a person pressed.
const LOOK_SECS: u64 = 3;
const ASK_SECS: u64 = 1;
/// Seconds the server gets to switch off or restart once told to.
const GOING_SECS: f64 = 10.0 * 60.0;
/// How often this program may have ended by force before it only starts everything again.
const MOST_TRIES: f64 = 3.0;
const DOCKER: &str = "docker.service";
/// What starts a service by itself.
const STARTERS: [&str; 2] = [".timer", ".path"];
/// The shared folders and the home addresses, in the order they stop. Docker comes last.
const SHARES: [&str; 5] = [
    "smbd.service",
    "smb.service",
    "nmbd.service",
    "nmb.service",
    "nekoserver-gateway-lan.service",
];
const DOCKER_UNITS: [&str; 2] = ["docker.socket", DOCKER];
/// The drive Linux runs from, written out after the others.
const SYSTEM_DRIVE: &str = "/";

/// Everything this asks of the server (machine.rs; the tests give a stand-in).
pub(crate) trait Machine {
    /// Which start of the server this is.
    fn boot(&self) -> String;
    /// Seconds since that start: no change of the clock moves it.
    fn uptime(&self) -> f64;
    fn now(&self) -> f64;
    /// The clock was set from the internet, so times from before a restart can be compared.
    fn clock_is_right(&self) -> bool;
    fn wait(&self, seconds: u64);
    /// NekoServer's units that are in `states`.
    fn units(&self, states: &str) -> Result<Vec<String>>;
    fn systemctl(&self, verb: &str, unit: &str) -> bool;
    /// A task at work that no service shows, in words.
    fn beside_services(&self) -> Option<String>;
    /// The task that holds one of the two locks, in words.
    fn holder(&self) -> Option<String>;
    fn family_backup(&self) -> Option<String>;
    /// A change to the drives that keeps the apps stopped until it is finished, in words.
    fn drives_change(&self) -> Option<String>;
    /// Both locks, or None while another program has one.
    fn hold(&self) -> Result<Option<Vec<File>>>;
    fn containers(&self, which: Which) -> Result<Vec<Value>>;
    /// Closes apps with clean_stop's second try; `again` runs before that second stop.
    fn stop_apps(&self, apps: &[clean_stop::App], again: &dyn Fn() -> Result<()>) -> Result<()>;
    fn stop(&self, ids: &[&str]) -> Result<()>;
    fn state(&self, id: &str) -> Result<Value>;
    /// Starts a container of the note, stopped at `since` (the clock), or its replacement.
    fn start(&self, row: &Value, since: f64) -> Result<()>;
    /// Whether the app answers at its address; None for one that has none.
    fn answers(&self, app: &str) -> Option<bool>;
    /// The drives something of NekoServer's is on, each with its disks.
    fn drives(&self) -> Vec<Value>;
    /// Every disk but the USB backup drive.
    fn disks(&self) -> Vec<Value>;
    /// The drive is open at its folder, and is the one setup chose.
    fn in_place(&self, drive: &Value) -> bool;
    fn write_out(&self, folder: &Path) -> Result<()>;
    fn cable_errors(&self, disk: &Value) -> Option<u64>;
    fn power(&self, how: Power) -> bool;
}

/// Why everything starts again. The page has words of its own for each.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Why {
    /// A person pressed Start everything again.
    Asked,
    /// Nobody switched the server off in time.
    TimeUp,
    /// A task did not finish in LONGEST_WAIT.
    TooLong,
    /// A step failed.
    Failed,
    /// Linux did not switch off or restart.
    StillOn,
}
impl Why {
    fn word(self) -> &'static str {
        match self {
            Why::Asked => "asked",
            Why::TimeUp => "time_up",
            Why::TooLong => "too_long",
            Why::Failed => "failed",
            Why::StillOn => "still_on",
        }
    }
}

/// One preparation, from its note to its end.
struct Run<'a> {
    machine: &'a dyn Machine,
    files: &'a Files,
    note: Note,
    held: Vec<File>,
    pause: f64,
}

/// The start that finishes it (switch_off/after.rs).
pub(crate) use after::run as resume;

pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let pause = a.number("pause", PAUSE_SECS)?;
    if !PAUSE_RANGE.contains(&pause) {
        return Err(Error::new(
            "The pause of this command must be between 10 seconds and 24 hours",
        ));
    }
    let server = machine::Server::new(&a.path("config")?)?;
    carry_on(&server, &Files::default(), pause as f64)
}

/// A new preparation, or the one a stopped program left.
fn carry_on(machine: &dyn Machine, files: &Files, pause: f64) -> Result<()> {
    let boot = machine.boot();
    let note = match Note::read(&files.note) {
        Saved::Nothing => {
            let _ = fs::remove_file(&files.ask);
            let id = random_hex(8)?;
            Note::new(&id, &boot, machine.now(), machine.uptime())
        }
        Saved::Damaged => {
            // The timers and services it had stopped are not known any more.
            for everything in ["multi-user.target", "timers.target"] {
                machine.systemctl("start", everything);
            }
            return after::start_every_app(machine, files);
        }
        // The server was started since: that start finishes it.
        Saved::Whole(note) if note.text("boot") != boot => {
            return after::after_start(machine, files, note)
        }
        Saved::Whole(note) => note,
    };
    let mut run = Run {
        machine,
        files,
        note,
        held: vec![],
        pause,
    };
    run.pick_up();
    run.carry_through();
    Ok(())
}
/// Starts again what the note of a program that is not there any more names.
fn start_the_rest(machine: &dyn Machine, files: &Files, note: Note) {
    let mut run = Run {
        machine,
        files,
        note,
        held: vec![],
        pause: 0.0,
    };
    if run.note.phase() != Phase::Left {
        run.start_because(Why::Failed, PROGRAM_STOPPED);
    }
    run.start_again();
}

impl Run<'_> {
    fn save(&self) -> Result<()> {
        self.note.save(&self.files.note)
    }
    fn turn(&mut self, phase: Phase) -> Result<()> {
        self.note.turn(phase);
        self.save()
    }
    fn passed(&self, since: &str) -> f64 {
        let since = self.note.number(since);
        since.map_or(0.0, |at| self.machine.uptime() - at)
    }
    fn start_because(&mut self, why: Why, reason: &str) {
        self.note.set("why", why.word());
        self.note.set("reason", common::sanitize(reason));
        self.note.turn(Phase::Starting);
    }

    /// The step a note of an earlier try is taken up at: with the apps closed, the locks must
    /// be free to take, as this program's end let them go.
    fn pick_up(&mut self) {
        if !self.files.note.exists() {
            return;
        }
        let tries = self.note.number("tries").unwrap_or(0.0) + 1.0;
        self.note.set("tries", tries);
        let closed = matches!(self.note.phase(), Phase::Closing | Phase::Ready);
        if tries > MOST_TRIES && !matches!(self.note.phase(), Phase::Starting | Phase::Left) {
            self.start_because(Why::Failed, PROGRAM_STOPPED);
        } else if closed {
            match self.machine.hold() {
                Ok(Some(held)) => self.held = held,
                Ok(None) => self.start_because(Why::Failed, PROGRAM_STOPPED),
                Err(e) => self.start_because(Why::Failed, &e.to_string()),
            }
        }
    }

    /// Each phase in turn. A step that fails starts everything again.
    fn carry_through(&mut self) {
        if let Err(e) = self.save() {
            self.start_because(Why::Failed, &e.to_string());
        }
        loop {
            let step = match self.note.phase() {
                Phase::Waiting => self.wait_for_tasks(),
                Phase::Closing => self.close(),
                Phase::Ready => self.rest(),
                Phase::Going => self.go(),
                Phase::Starting | Phase::Left => return self.start_again(),
            };
            if let Err(e) = step {
                println!("Switch off: {e}");
                self.start_because(Why::Failed, &e.to_string());
            }
        }
    }

    fn asked(&self) -> Option<Ask> {
        note::take_ask(&self.files.ask, self.note.text("id"))
    }
    /// Whether a person asked for everything back: the next step is then the start.
    fn called_off(&mut self) -> Result<bool> {
        let asked = self.asked() == Some(Ask::Start);
        if asked {
            self.start_because(Why::Asked, "");
            self.save()?;
        }
        Ok(asked)
    }

    /// No new task starts, and every one at work comes to its own end.
    fn wait_for_tasks(&mut self) -> Result<()> {
        if !self.note.is("timers_stopped") {
            self.stop_timers()?;
        }
        while !self.called_off()? {
            if self.passed("began") > LONGEST_WAIT {
                let task = self.note.value("waits")["said"].as_str().unwrap_or("");
                let task = task.to_string();
                self.start_because(Why::TooLong, &task);
                return self.save();
            }
            self.close_downloads()?;
            match self.task_at_work()? {
                Some(said) => self.wait_for(&said)?,
                None if self.family_first()? => {}
                None => {
                    if let Some(held) = self.machine.hold()? {
                        // One that began just before the locks were taken still ends first.
                        if self.services_at_work()?.is_none() {
                            self.held = held;
                            self.note.set("waits", Value::Null);
                            return self.turn(Phase::Closing);
                        }
                    }
                }
            }
            self.machine.wait(LOOK_SECS);
        }
        Ok(())
    }
    /// The timers and folder watches stop, so no task starts. The next start of the server
    /// brings them back whatever happens here.
    fn stop_timers(&mut self) -> Result<()> {
        let starts_tasks = |unit: &String| {
            STARTERS.iter().any(|kind| unit.ends_with(kind)) && !waits::keeps_going(unit)
        };
        let timers: Vec<String> = self.machine.units("active")?;
        let timers: Vec<String> = timers.into_iter().filter(starts_tasks).collect();
        self.stop_units(&timers)?;
        self.note.set("timers_stopped", true);
        self.save()
    }
    /// Stops each of `units` that is active, noted before.
    fn stop_units(&mut self, units: &[String]) -> Result<()> {
        let active = |unit: &&String| self.machine.systemctl("is-active", unit);
        let running: Vec<String> = units.iter().filter(active).cloned().collect();
        self.note
            .add("units", running.iter().map(|unit| json!(unit)));
        self.save()?;
        for unit in &running {
            self.machine.systemctl("stop", unit);
            if self.machine.systemctl("is-active", unit) {
                return Err(Error::new(&filled(
                    "{unit} did not stop",
                    &[("unit", &Technical(unit))],
                )));
            }
        }
        Ok(())
    }
    fn services_at_work(&self) -> Result<Option<String>> {
        let units = self.machine.units(waits::AT_WORK)?;
        Ok(waits::task_among(&units).or_else(|| self.machine.beside_services()))
    }
    /// Nothing that a switch-off would cut off is at work, now that the apps are closed.
    fn nothing_in_the_way(&self) -> Result<bool> {
        let units = self.machine.units(waits::AT_WORK)?;
        let task = waits::task_in_the_way(&units);
        Ok(task.is_none() && self.machine.beside_services().is_none())
    }
    fn task_at_work(&self) -> Result<Option<String>> {
        Ok(self.services_at_work()?.or_else(|| self.machine.holder()))
    }
    /// The page says what is waited for, and since when.
    fn wait_for(&mut self, said: &str) -> Result<()> {
        if self.note.value("waits")["said"] == said {
            return Ok(());
        }
        let since = self.machine.now();
        self.note
            .set("waits", json!({"said": said, "since": since}));
        self.save()
    }
    /// Whether a family member's backup is still waited for. After FAMILY_WAIT it is only
    /// said: switched off now, it goes on with their next one.
    fn family_first(&mut self) -> Result<bool> {
        let Some(said) = self.machine.family_backup() else {
            self.note.set("family", Value::Null);
            return Ok(false);
        };
        if self.note.number("family_since").is_none() {
            self.note.set("family_since", self.machine.uptime());
        }
        if self.passed("family_since") > FAMILY_WAIT {
            self.note.set("family", said);
            return Ok(false);
        }
        self.wait_for(&said)?;
        Ok(true)
    }
    /// qBittorrent closes as soon as no task at work would miss it: closed, it goes on where
    /// it was after the start, and what the family had paused itself stays paused.
    fn close_downloads(&mut self) -> Result<()> {
        if self.note.is("downloads_closed") {
            return Ok(());
        }
        let units = self.machine.units(waits::AT_WORK)?;
        // A lock that no service explains is an app restarted on the Apps page, say.
        let explained = waits::task_among(&units).is_some() || self.machine.holder().is_none();
        let free = waits::downloads_may_close(&units)
            && explained
            && self.machine.beside_services().is_none()
            && self.machine.systemctl("is-active", DOCKER);
        if !free {
            return Ok(());
        }
        let running = self.machine.containers(Which::Running)?;
        let downloads = running
            .into_iter()
            .filter(|row| close::text(row, "service") == close::DOWNLOADS);
        self.note_containers(downloads.collect());
        // Not closed in time: it is tried again with the other apps.
        if let Err(e) = self.close_noted(&|_| true) {
            println!("Switch off: {e}");
        }
        self.note.set("downloads_closed", true);
        self.save()
    }

    /// Adds containers to the note; one that is there keeps its row, with its new layer.
    fn note_containers(&mut self, found: Vec<Value>) {
        let mut rows = self.note.rows("containers").to_vec();
        for one in found {
            match rows.iter_mut().find(|row| row["id"] == one["id"]) {
                Some(known) => known["layer"] = one["layer"].clone(),
                None => rows.push(one),
            }
        }
        self.note.set("containers", rows);
    }
    /// Closes the noted containers that `chosen` picks, marked as stopped by this before.
    fn close_noted(&mut self, chosen: &dyn Fn(&Value) -> bool) -> Result<()> {
        let mut rows = self.note.rows("containers").to_vec();
        for row in rows.iter_mut().filter(|row| chosen(row)) {
            row["stopping"] = json!(true);
        }
        self.note.set("containers", rows.clone());
        self.note.set("stopped_at", self.machine.now());
        self.save()?;
        let picked: Vec<&Value> = rows.iter().filter(|row| chosen(row)).collect();
        // Before a second try's stop: an app started since `stopped_at` is taken for one
        // that runs again (app_snapshot::running_since).
        let (note, files, machine) = (&self.note, self.files, self.machine);
        let again = || {
            let mut later = note.clone();
            later.set("stopped_at", machine.now());
            later.save(&files.note)
        };
        let forced = close::close_layer(self.machine, &picked, &again)?;
        self.note.set("stopped_at", self.machine.now());
        self.note.add("forced", forced.into_iter().map(Value::from));
        self.save()
    }
    /// The apps, the shared folders and Docker, then every drive written out. "Safe" is said
    /// only after all of it.
    fn close(&mut self) -> Result<()> {
        if self.note.rows("drives").is_empty() {
            self.note_drives();
        }
        // Docker stopped already (this program was ended by force right after): no app runs.
        if self.machine.systemctl("is-active", DOCKER) {
            let running = self.machine.containers(Which::Running)?;
            self.note_containers(running);
            let layers = self.note.rows("containers").iter().map(close::layer_of);
            for layer in 0..=layers.max().unwrap_or(0) {
                if self.called_off()? {
                    return Ok(());
                }
                self.close_noted(&|row| close::layer_of(row) == layer)?;
            }
        }
        self.stop_units(&SHARES.map(String::from))?;
        self.stop_units(&DOCKER_UNITS.map(String::from))?;
        self.note.set("writing", true);
        self.save()?;
        self.write_out()?;
        self.note.set("ends", self.machine.uptime() + self.pause);
        self.turn(Phase::Ready)
    }
    /// The drives as they are now, so a missing one is known after the start.
    fn note_drives(&mut self) {
        let mut disks = self.machine.disks();
        for disk in &mut disks {
            disk["cable_errors"] = json!(self.machine.cable_errors(disk));
        }
        self.note.set("drives", self.machine.drives());
        self.note.set("disks", disks);
    }
    fn write_out(&mut self) -> Result<()> {
        let mut unplugged = vec![];
        for drive in self.note.rows("drives") {
            if self.machine.in_place(drive) {
                self.machine
                    .write_out(Path::new(close::text(drive, "folder")))?;
            } else {
                unplugged.push(drive["words"].clone());
            }
        }
        self.note.set("unplugged", unplugged);
        self.machine.write_out(Path::new(SYSTEM_DRIVE))
    }

    /// Safe to switch off: until someone does, or the time is up.
    fn rest(&mut self) -> Result<()> {
        loop {
            match self.asked() {
                Some(Ask::Start) => {
                    self.start_because(Why::Asked, "");
                    return self.save();
                }
                Some(Ask::Longer) => {
                    let ends = self.note.number("ends").unwrap_or(0.0);
                    self.note.set("ends", ends + self.pause);
                    self.save()?;
                }
                Some(Ask::Power(how)) if self.nothing_in_the_way()? => {
                    self.note.set("asked", how.word());
                    self.note.set("asked_at", self.machine.now());
                    self.note.set("going_since", self.machine.uptime());
                    return self.turn(Phase::Going);
                }
                // The page says which task began, from the same look (page.rs).
                Some(Ask::Power(_)) | None => {}
            }
            let ends = self.note.number("ends").unwrap_or(0.0);
            if self.machine.uptime() >= ends {
                self.start_because(Why::TimeUp, "");
                return self.save();
            }
            self.machine.wait(ASK_SECS);
        }
    }
    /// The server is told to switch off or restart. Still here after GOING_SECS: everything starts again.
    fn go(&mut self) -> Result<()> {
        // This program was gone meanwhile, and a person asked for the apps instead.
        if self.called_off()? {
            return Ok(());
        }
        let how = match self.note.text("asked") {
            word if word == Power::Restart.word() => Power::Restart,
            _ => Power::Off,
        };
        let in_time = |run: &Run| run.passed("going_since") < GOING_SECS;
        if in_time(self) && self.machine.power(how) {
            while in_time(self) {
                self.machine.wait(LOOK_SECS);
            }
        }
        self.start_because(Why::StillOn, "");
        self.save()
    }

    /// Everything the note names runs again: Docker, the apps, the shared folders and the
    /// timers, in that order, so no backup finds an app closed. Nothing here ends early.
    fn start_again(&mut self) {
        if let Err(e) = self.turn(Phase::Starting) {
            println!("Switch off: {e}");
        }
        let units = self.note.names("units");
        let starter = |unit: &&String| STARTERS.iter().any(|kind| unit.ends_with(kind));
        let (timers, services): (Vec<&String>, Vec<&String>) = units.iter().partition(starter);
        let of_docker = |unit: &&String| DOCKER_UNITS.contains(&unit.as_str());
        let (docker, shares): (Vec<&String>, Vec<&String>) =
            services.into_iter().rev().partition(of_docker);
        let mut refused = self.start_units(&docker);
        let since = self.note.number("stopped_at").unwrap_or(0.0);
        let rows = self.note.rows("containers").to_vec();
        let left = starts::containers(self.machine, &rows, since, &mut |_| {});
        refused.extend(self.start_units(&shares));
        refused.extend(self.start_units(&timers));
        self.held.clear();
        self.end(left, &refused);
    }
    fn start_units(&self, units: &[&String]) -> Vec<String> {
        let refuses = |unit: &&&String| {
            self.machine.systemctl("reset-failed", unit);
            !self.machine.systemctl("start", unit)
        };
        let refused = units.iter().filter(refuses);
        refused.map(|unit| unit.to_string()).collect()
    }
    /// How it ended, for the page. A failure here only says so: an error would have systemd
    /// begin a new preparation.
    fn end(&mut self, left: Vec<Value>, refused: &[String]) {
        if !refused.is_empty() {
            println!(
                "{}",
                filled(
                    "Switch off: these services did not start again: {units}",
                    &[("units", &Technical(listed(refused, How::And)))],
                )
            );
        }
        let last = json!({
            "format": fact("format"), "id": self.note.text("id"), "boot": self.machine.boot(),
            "planned": false, "state": ended_as(&left),
            "why": self.note.text("why"), "reason": self.note.text("reason"),
            "from": self.note.number("started_at"), "to": self.machine.now(),
            "left": close::apps_of(&left), "left_ids": close::ids_of(&left),
            "services": refused,
        });
        record(&mut self.note, self.files, &last, left);
    }
}
/// The word `last` keeps for how it ended.
fn ended_as(left: &[Value]) -> &'static str {
    if left.is_empty() {
        "running"
    } else {
        "left"
    }
}
const PROGRAM_STOPPED: &str = "NekoServer's program for it was stopped before it was done";

/// The end: `last` for the page, and the note gone once every app was started. The apps that
/// did not start stay in it, for the page's button and the next start of the server.
fn record(note: &mut Note, files: &Files, last: &Value, left: Vec<Value>) {
    let told = common::atomic_json(&files.last, last);
    let settled = if left.is_empty() {
        remove(&files.note)
    } else {
        note.set("containers", left);
        note.set("units", json!([]));
        note.turn(Phase::Left);
        note.save(&files.note)
    };
    if let Err(e) = common::first_error(told, settled) {
        println!("Switch off: {e}");
    }
}
/// Removes a file; one that is not there is fine.
fn remove(path: &Path) -> Result<()> {
    match fs::remove_file(path) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e.into()),
        _ => Ok(()),
    }
}

/// The server is getting ready to be switched off, is ready, or is starting its apps again:
/// nothing else may start a task or an app. False once its program is not there any more,
/// so a note can never hold the server for good.
pub(crate) fn pausing() -> bool {
    at_work(&Files::default(), &machine::at_work)
}
/// The same, once it has begun to close the apps: a drive that comes back now is mounted
/// afterwards. While tasks are still waited for, the drive's return is one of them; it must
/// not wait for this in turn.
pub(crate) fn apps_closed() -> bool {
    closed(&Files::default(), &machine::at_work)
}
fn closed(files: &Files, program_runs: &dyn Fn() -> bool) -> bool {
    let waiting =
        matches!(Note::read(&files.note), Saved::Whole(note) if note.phase() == Phase::Waiting);
    !waiting && at_work(files, program_runs)
}
fn at_work(files: &Files, program_runs: &dyn Fn() -> bool) -> bool {
    match Note::read(&files.note) {
        Saved::Whole(note) => note.phase() != Phase::Left && program_runs(),
        Saved::Damaged => program_runs(),
        Saved::Nothing => false,
    }
}

#[cfg(test)]
mod testkit;
#[cfg(test)]
mod tests_after;
#[cfg(test)]
mod tests_page;
#[cfg(test)]
mod tests_run;
