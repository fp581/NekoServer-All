//! The start after "Prepare to switch off": what it had stopped is started again, and the
//! drives and the apps are checked, as someone may have had the case open. A missing drive is
//! said at once and is never held back; only what a start explains is (`explains`),
//! and only for a while.
use super::{
    at_work, close, ended_as, fact, machine,
    note::{self, Files, Note, Saved},
    record, start_the_rest, starts, Machine, Which, DOCKER,
};
use crate::{
    common::{self, Result},
    drive_return,
    words::filled,
    Args,
};
use serde_json::{json, Value};
use std::fs::File;

/// Seconds the drives get to be there after the start.
const DRIVES_SECS: f64 = 180.0;
/// Seconds Docker gets: it waits for its drives itself.
const DOCKER_SECS: f64 = 600.0;
/// Seconds from the start of the check until an app that does not answer gets its alert.
const APPS_SECS: f64 = 900.0;
/// Seconds the internet gets before its own alerts count again.
const NETWORK_SECS: f64 = 600.0;
const LOOK_SECS: u64 = 5;
/// The longest time switched off that is said: past it the clock is the likelier reason.
const LONGEST_OFF: f64 = 90.0 * 86_400.0;
/// How long a preparation that did not get ready is an alert.
const NOT_READY_SECS: f64 = 12.0 * 3600.0;
/// The states `last` can have besides super::ended_as's.
const CHECKING: &str = "checking";
const DRIVE_MISSING: &str = "drive_missing";

pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let server = machine::Server::new(&a.path("config")?)?;
    finish(&server, &Files::default(), &machine::at_work)
}
/// Finishes the note, if there is one. `program_runs`: the program that wrote it is still at
/// work, and does it itself.
pub(super) fn finish(
    machine: &dyn Machine,
    files: &Files,
    program_runs: &dyn Fn() -> bool,
) -> Result<()> {
    match Note::read(&files.note) {
        Saved::Nothing => Ok(()),
        _ if program_runs() => Ok(()),
        Saved::Damaged => start_every_app(machine, files),
        Saved::Whole(note) if note.text("boot") != machine.boot() => {
            after_start(machine, files, note)
        }
        Saved::Whole(note) => {
            start_the_rest(machine, files, note);
            Ok(())
        }
    }
}

/// The note can't be read, so nobody knows which apps ran: every one that is meant to run is
/// started.
pub(super) fn start_every_app(machine: &dyn Machine, files: &Files) -> Result<()> {
    println!("Switch off: the note of the stopped apps can't be read, so every app is started.");
    wait_for_docker(machine);
    let began = machine.now();
    let rows = machine.containers(Which::MeantToRun)?;
    let left = starts::containers(machine, &rows, began, &mut |_| {});
    let boot = machine.boot();
    let mut note = Note::new("", &boot, began, machine.uptime());
    let last = json!({"format": fact("format"), "id": "", "boot": boot, "planned": false,
        "state": ended_as(&left), "why": "note_damaged", "from": began, "to": machine.now(),
        "left": close::apps_of(&left), "left_ids": close::ids_of(&left)});
    record(&mut note, files, &last, left);
    Ok(())
}
fn wait_for_docker(machine: &dyn Machine) {
    let until = machine.uptime() + DOCKER_SECS;
    while !machine.systemctl("is-active", DOCKER) && machine.uptime() < until {
        machine.wait(LOOK_SECS);
    }
}

/// The look after a planned start, told in `last` as it goes.
struct Look<'a> {
    machine: &'a dyn Machine,
    files: &'a Files,
    last: Value,
    began: f64,
}
/// The first start since the server was switched off, restarted, or lost its power.
pub(super) fn after_start(machine: &dyn Machine, files: &Files, mut note: Note) -> Result<()> {
    let boot = machine.boot();
    let mut look = Look {
        machine,
        files,
        last: json!({"format": fact("format"), "id": note.text("id"), "boot": boot,
            "planned": true, "state": CHECKING, "from": note.number("started_at"),
            "to": machine.now(), "forced": note.names("forced")}),
        began: machine.uptime(),
    };
    look.wait_for_drives(&note);
    if look.needed_drive_missing() {
        // Docker waits for that drive too. Once it is connected, or at the next start, this
        // runs again (drive_return.rs).
        look.end(DRIVE_MISSING);
        // From now on the time since the switch-off is not all time off.
        note.set("asked_at", Value::Null);
        return note.save(&files.note);
    }
    look.compare_disks(&note);
    let rows = note.rows("containers").to_vec();
    // A change to the drives that stopped half way keeps the apps stopped until it is done.
    let left = match machine.drives_change() {
        Some(change) => {
            look.last["reason"] = json!(change);
            rows
        }
        None => look.start(&rows),
    };
    look.wait_for_answers(note.rows("containers"), &left);
    look.time_off(&note);
    look.last["left"] = json!(close::apps_of(&left));
    look.last["left_ids"] = json!(close::ids_of(&left));
    look.last["state"] = json!(ended_as(&left));
    look.last["to"] = json!(machine.now());
    note.set("boot", boot);
    record(&mut note, files, &look.last, left);
    Ok(())
}
impl Look<'_> {
    fn tell(&self) {
        if let Err(e) = common::atomic_json(&self.files.last, &self.last) {
            println!("Switch off: {e}");
        }
    }
    fn end(&mut self, state: &str) {
        self.last["state"] = json!(state);
        self.last["to"] = json!(self.machine.now());
        self.tell();
    }
    fn passed(&self) -> f64 {
        self.machine.uptime() - self.began
    }

    /// Each noted drive: whether it is in place, and whether its disk is there at all. Told
    /// from the first look on.
    fn wait_for_drives(&mut self, note: &Note) {
        loop {
            let here = self.machine.disks();
            let drives = note.rows("drives").iter();
            let drives: Vec<Value> = drives.map(|drive| self.seen(drive, &here)).collect();
            let all = drives.iter().all(|drive| drive["there"] == true);
            self.last["drives"] = json!(drives);
            self.tell();
            if all || self.passed() >= DRIVES_SECS {
                return;
            }
            self.machine.wait(LOOK_SECS);
        }
    }
    fn seen(&self, drive: &Value, here: &[Value]) -> Value {
        let disks = drive["disks"].as_array().map_or(&[][..], Vec::as_slice);
        json!({"words": drive["words"], "needed": drive["needed"], "disk": disks.first(),
            "there": self.machine.in_place(drive),
            "connected": disks.iter().any(|disk| has(here, disk))})
    }
    fn needed_drive_missing(&self) -> bool {
        let drives = self.last["drives"].as_array().into_iter().flatten();
        let mut needed = drives.filter(|drive| drive["needed"] == true);
        needed.any(|drive| drive["there"] != true)
    }
    /// A mirror's lost disk, a new disk, and a drive whose cable made errors since.
    fn compare_disks(&mut self, note: &Note) {
        let (before, here) = (note.rows("disks"), self.machine.disks());
        if before.is_empty() || here.is_empty() {
            return; // Not listed this time: nothing can be said.
        }
        let lost = before
            .iter()
            .filter(|disk| disk["role"] == "mirror_member" && !has(&here, disk));
        let new = here.iter().filter(|disk| !has(before, disk));
        let cable = here.iter().filter(|disk| self.more_errors(before, disk));
        let found = [
            ("lost_disks", json!(lost.collect::<Vec<_>>())),
            ("new_disks", json!(new.collect::<Vec<_>>())),
            ("cables", json!(cable.collect::<Vec<_>>())),
        ];
        for (key, disks) in found {
            self.last[key] = disks;
        }
    }
    fn more_errors(&self, before: &[Value], disk: &Value) -> bool {
        let known = before.iter().find(|one| same(one, disk));
        let had = known.and_then(|one| one["cable_errors"].as_u64());
        let has = self.machine.cable_errors(disk);
        matches!((had, has), (Some(had), Some(has)) if has > had)
    }

    /// The noted apps started, with no backup or change beside it; those that did not start.
    fn start(&mut self, rows: &[Value]) -> Vec<Value> {
        let _held = self.locks();
        wait_for_docker(self.machine);
        // Whatever runs now was started by this start of the server.
        let since = self.machine.now() - self.machine.uptime();
        let total = close::apps_of(rows).len();
        let machine = self.machine;
        starts::containers(machine, rows, since, &mut |left| {
            let left = close::apps_of(left);
            self.last["apps"] = json!({"total": total, "running": total - left.len()});
            self.last["starting"] = json!(left);
            self.tell();
        })
    }
    /// The two locks, or none after a while: apps left stopped for good are worse than a
    /// start beside a task that never ends (as drive_return::JOBS_WAIT).
    fn locks(&self) -> Vec<File> {
        let until = self.machine.uptime() + drive_return::JOBS_WAIT.as_secs_f64();
        loop {
            match self.machine.hold() {
                Ok(Some(held)) => return held,
                Ok(None) if self.machine.uptime() < until => self.machine.wait(LOOK_SECS),
                Ok(None) => return vec![],
                Err(e) => {
                    println!("Switch off: {e}");
                    return vec![];
                }
            }
        }
    }
    /// The apps with an address answer, or their time is up and their own alerts follow.
    fn wait_for_answers(&mut self, rows: &[Value], left: &[Value]) {
        let total = close::apps_of(rows).len();
        let silent = |row: &&Value| {
            let app = close::address_of(row);
            app.and_then(|app| self.machine.answers(app)) == Some(false)
        };
        let runs = |row: &&Value| !left.iter().any(|one| one["id"] == row["id"]);
        loop {
            let waiting: Vec<Value> = rows.iter().filter(runs).filter(silent).cloned().collect();
            // An app can be both: its database did not start, and so it does not answer.
            let not_ready = close::apps_of(&[&waiting[..], left].concat()).len();
            self.last["apps"] = json!({"total": total, "running": total - not_ready});
            self.last["starting"] = json!(close::apps_of(&waiting));
            self.tell();
            if waiting.is_empty() || self.passed() >= APPS_SECS {
                return;
            }
            self.machine.wait(LOOK_SECS);
        }
    }
    /// How long the server was off, only when both ends are known: it was told to switch off,
    /// and its clock is right.
    fn time_off(&mut self, note: &Note) {
        let Some(asked) = note.number("asked_at") else {
            return;
        };
        let started = self.machine.now() - self.machine.uptime();
        let off = started - asked;
        if self.machine.clock_is_right() && (0.0..=LONGEST_OFF).contains(&off) {
            self.last["off_seconds"] = json!(off);
        }
    }
}
fn has(disks: &[Value], disk: &Value) -> bool {
    disks.iter().any(|one| same(one, disk))
}
/// The same disk, by its model and serial number. One that says no serial number is taken for
/// the same, so it is never called new or lost.
fn same(one: &Value, other: &Value) -> bool {
    one["model"] == other["model"]
        && (one["serial"].is_null()
            || other["serial"].is_null()
            || one["serial"] == other["serial"])
}

/// What the readings (collect.rs) and the alerts take from here, as /api/status shows it:
/// `paused` (the apps are stopped on purpose now), `held` (a planned start is being checked),
/// `network` (it was a few minutes ago), `away` (the last pause: no backup is late for it),
/// `not_ready` (why the last preparation failed), `left` (apps that did not start again).
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Pause(Value);
impl Pause {
    pub(crate) fn now() -> Pause {
        let files = Files::default();
        let uptime = crate::collect::uptime().unwrap_or(f64::MAX);
        let boot = std::fs::read_to_string("/proc/sys/kernel/random/boot_id").unwrap_or_default();
        let paused = at_work(&files, &machine::at_work);
        let last = note::last(&files.last);
        Pause::of(&last, paused, (boot.trim(), uptime, common::now()))
    }
    pub(super) fn of(last: &Value, paused: bool, (boot, uptime, now): (&str, f64, f64)) -> Pause {
        let here = last["boot"] == boot;
        let planned = here && last["planned"] == true;
        let recent = last["to"]
            .as_f64()
            .is_some_and(|to| now - to < NOT_READY_SECS);
        let left = here && !paused && last["state"] == "left";
        let failed = ["failed", "too_long"].iter().any(|why| last["why"] == *why);
        let failed = failed && here && recent && !paused && !left;
        Pause(json!({
            "paused": paused,
            "held": planned && last["state"] == CHECKING && uptime <= APPS_SECS,
            "network": planned && uptime <= NETWORK_SECS,
            "away": {"from": last["from"], "to": last["to"]},
            "not_ready": failed.then(|| last["reason"].clone()),
            "left": if left { last["left"].clone() } else { json!([]) },
            "left_ids": if left { last["left_ids"].clone() } else { json!([]) },
        }))
    }
    /// No pause at all.
    #[cfg(test)]
    pub(crate) fn none() -> Pause {
        Pause(json!({}))
    }
    pub(crate) fn value(&self) -> &Value {
        &self.0
    }
    pub(crate) fn paused(&self) -> bool {
        self.0["paused"] == true
    }
    /// When a backup counts as last made, for "is it late?": the hours the server was off, or
    /// getting ready for it, are not its fault. One that was late already stays late.
    pub(crate) fn excused(&self, made: Option<f64>, most: f64) -> Option<f64> {
        let away = &self.0["away"];
        let (Some(at), Some(from), Some(to)) = (made, away["from"].as_f64(), away["to"].as_f64())
        else {
            return made;
        };
        if from >= at && from - at <= most {
            Some(to.max(at))
        } else {
            made
        }
    }
}
/// Alerts of an app, or of a service that is stopped with the apps.
const OF_THE_APPS: [&str; 7] = [
    "app:",
    "media-failure",
    "media-stale",
    "subtitles:unreached",
    "download-vpn",
    "startup:docker.service",
    "startup:smb",
];
const OF_THE_GATEWAY: &str = "startup:nekoserver-gateway-lan.service";
const OF_THE_NETWORK: [&str; 2] = ["heartbeat:delivery", "tailscale:"];
/// Whether the pause or the start after it explains the alert `id`, from /api/status
/// "switch_off". A drive's alert, or a mirror's, is never explained by it.
pub(crate) fn explains(reading: &Value, id: &str) -> bool {
    let begins = |kinds: &[&str]| kinds.iter().any(|kind| id.starts_with(kind));
    let stopped = reading["paused"] == true || reading["held"] == true;
    let told_apart = id.strip_prefix("app:").is_some_and(|app| {
        let left = reading["left_ids"].as_array();
        left.is_some_and(|left| left.iter().any(|one| one == app))
    });
    (stopped && (begins(&OF_THE_APPS) || begins(&[OF_THE_GATEWAY])))
        || (reading["network"] == true && begins(&OF_THE_NETWORK))
        || told_apart
}
/// The alerts of a preparation that failed, or of apps that did not start again: (id, level,
/// title, detail).
pub(crate) const NOT_READY: &str = "switch-off:not-ready";
pub(crate) const APPS_LEFT: &str = "switch-off:apps";
pub(crate) fn alerts(reading: &Value) -> Vec<(&'static str, &'static str, String, String)> {
    let mut found = vec![];
    if let Some(reason) = reading["not_ready"].as_str() {
        found.push((
            NOT_READY,
            "warning",
            "Your server isn't ready to switch off".to_string(),
            filled(
                "NekoServer started your apps again, because this got in the way: {reason}. Go to Server health and press Prepare to switch off to try again.",
                &[("reason", &reason.trim_end_matches('.'))],
            ),
        ));
    }
    let left = reading["left"].as_array().map_or(&[][..], Vec::as_slice);
    if !left.is_empty() {
        let names = left.iter().filter_map(Value::as_str);
        found.push((
            APPS_LEFT,
            "critical",
            "Some apps did not start again".to_string(),
            filled(
                "After Prepare to switch off, these apps did not start: {apps}. Nothing was deleted. Press Start everything again on the Home page, or restart your server.",
                &[("apps", &crate::words::listed(names, crate::words::How::And))],
            ),
        ));
    }
    found
}
