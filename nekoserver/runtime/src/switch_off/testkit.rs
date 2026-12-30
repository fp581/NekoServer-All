//! A server for the tests of "Prepare to switch off": its apps, services, tasks and drives,
//! and a clock that only moves when something waits. It can be killed at any question put to
//! it, as a power cut or SIGKILL would.
use super::{
    carry_on,
    close::{self, tests::container, Which},
    note::{self, Ask, Files, Note, Power, Saved},
    page::files_in,
    waits, Machine, DOCKER, PAUSE_SECS,
};
use crate::{
    clean_stop,
    common::{Error, Result},
};
use serde_json::{json, Value};
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    fs::{self, File},
    panic::{catch_unwind, resume_unwind, AssertUnwindSafe},
    path::{Path, PathBuf},
};

pub(super) const TIMERS: [&str; 4] = [
    "nekoserver-app-backup.timer",
    "nekoserver-streaming-sync.path",
    "nekoserver-heartbeat.timer",
    "nekoserver-dashboard-collect.timer",
];
pub(super) const SERVICES: [&str; 5] = [
    "smb.service",
    "nekoserver-gateway-lan.service",
    "docker.socket",
    DOCKER,
    "nekoserver-control.service",
];
/// The clock (seconds since 1970) when the server started.
const STARTED: f64 = 1_000_000.0;

pub(super) struct Fake {
    pub boot: RefCell<String>,
    pub up: Cell<f64>,
    booted_at: Cell<f64>,
    pub active: RefCell<Vec<String>>,
    /// Services at work, each until this many seconds after the start.
    pub tasks: RefCell<Vec<(String, f64)>>,
    /// A family member's backup, until then.
    pub family_until: Cell<f64>,
    /// Another program holds a lock.
    pub locked: Cell<bool>,
    /// Containers as `docker inspect` gives them, by ID.
    pub docker: RefCell<BTreeMap<String, Value>>,
    /// Stopped by a command, so Docker does not start them at the next start.
    by_hand: RefCell<Vec<String>>,
    /// Containers that do not start, that do not stop, and that are ended by force.
    pub broken: RefCell<Vec<String>>,
    pub stuck: RefCell<Vec<String>>,
    pub killed: RefCell<Vec<String>>,
    /// Services that do not stop.
    pub stubborn: RefCell<Vec<String>>,
    /// Drives (their folder) that are away, and those that cannot save.
    pub away: RefCell<Vec<String>>,
    pub full: RefCell<Vec<String>>,
    pub disks: RefCell<Vec<Value>>,
    pub drives_change: RefCell<Option<String>>,
    /// Apps that do not answer yet, until this many seconds after the start.
    pub silent_until: Cell<f64>,
    /// Everything done to the server, in order.
    pub done: RefCell<Vec<String>>,
    /// The program is ended after this many questions.
    pub dies_after: Cell<Option<usize>>,
    /// What a person presses, and when (seconds since the start).
    pub presses: RefCell<Vec<(f64, Ask)>>,
    /// The server really goes off when it is told to.
    pub obeys: Cell<bool>,
    off: Cell<bool>,
    pub files: Files,
    folder: PathBuf,
}
/// What ends a program from outside.
struct Killed;

impl Fake {
    pub(super) fn new(name: &str) -> Fake {
        let folder = crate::testkit::temp_dir()
            .join(format!("neko-switch-off-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        let all = [
            container("immich", "immich-server", "database:service_healthy:true"),
            container("immich", "database", ""),
            container("jellyfin", "jellyfin", ""),
            container("qbittorrent", "qbittorrent", ""),
            stopped(container("sonarr", "sonarr", "")),
        ];
        let docker = all.map(|one| (close::text(&one, "Id").to_string(), one));
        let active = TIMERS.iter().chain(&SERVICES);
        Fake {
            boot: RefCell::new("boot-1".into()),
            up: Cell::new(100.0),
            booted_at: Cell::new(STARTED),
            active: RefCell::new(active.map(|unit| unit.to_string()).collect()),
            tasks: RefCell::default(),
            family_until: Cell::new(0.0),
            locked: Cell::new(false),
            docker: RefCell::new(docker.into()),
            // Sonarr was stopped by its owner long ago.
            by_hand: RefCell::new(vec!["sonarr-sonarr".into()]),
            broken: RefCell::default(),
            stuck: RefCell::default(),
            killed: RefCell::default(),
            stubborn: RefCell::default(),
            away: RefCell::default(),
            full: RefCell::default(),
            disks: RefCell::new(vec![disk("SSD", "s1"), disk("HDD", "h1")]),
            drives_change: RefCell::default(),
            silent_until: Cell::new(0.0),
            done: RefCell::default(),
            dies_after: Cell::new(None),
            presses: RefCell::default(),
            obeys: Cell::new(true),
            off: Cell::new(false),
            files: files_in(&folder),
            folder,
        }
    }
    /// The program, until it ends or is ended: whether it came to its own end.
    pub(super) fn run(&self) -> bool {
        self.lives(|| carry_on(self, &self.files, PAUSE_SECS as f64))
    }
    pub(super) fn lives(&self, program: impl FnOnce() -> Result<()>) -> bool {
        match catch_unwind(AssertUnwindSafe(program)) {
            Ok(result) => {
                result.unwrap();
                true
            }
            Err(why) if why.is::<Killed>() => false,
            Err(why) => resume_unwind(why),
        }
    }
    /// The server switched off, however it came to that, and started `later` seconds after.
    pub(super) fn starts_again(&self, later: f64) {
        self.booted_at
            .set(self.booted_at.get() + self.up.get() + later);
        self.up.set(20.0);
        self.off.set(false);
        self.dies_after.set(None);
        self.boot.borrow_mut().push('x');
        self.locked.set(false);
        self.tasks.borrow_mut().clear();
        *self.active.borrow_mut() = TIMERS
            .iter()
            .chain(&SERVICES)
            .map(|u| u.to_string())
            .collect();
        self.docker_starts();
    }
    /// Every service, timer and app that ran at first runs now, what its owner had stopped
    /// is still stopped, and nothing is left to do.
    pub(super) fn everything_runs(&self) -> std::result::Result<(), String> {
        let active = self.active.borrow();
        for unit in TIMERS.iter().chain(&SERVICES) {
            if !active.iter().any(|one| one == unit) {
                return Err(format!("{unit} is stopped"));
            }
        }
        for (id, one) in self.docker.borrow().iter() {
            let runs = one["State"]["Running"] == true;
            if runs == (id == "sonarr-sonarr") {
                return Err(format!("{id} running: {runs}"));
            }
        }
        match Note::read(&self.files.note) {
            Saved::Nothing => Ok(()),
            found => Err(format!("{found:?}")),
        }
    }
    pub(super) fn note(&self) -> Note {
        match Note::read(&self.files.note) {
            Saved::Whole(note) => note,
            other => panic!("{other:?}"),
        }
    }
    pub(super) fn last(&self) -> Value {
        note::last(&self.files.last)
    }
    pub(super) fn press(&self, at: f64, ask: Ask) {
        self.presses.borrow_mut().push((at, ask));
    }
    pub(super) fn did(&self, what: &str) -> bool {
        self.done.borrow().iter().any(|one| one == what)
    }
    pub(super) fn position(&self, what: &str) -> usize {
        let done = self.done.borrow();
        let at = done.iter().position(|one| one == what);
        at.unwrap_or_else(|| panic!("no {what} in {done:?}"))
    }
    fn does(&self, what: String) {
        self.done.borrow_mut().push(what);
    }
    /// One question to the server: the last one, when the program is to be ended here.
    fn asked(&self) {
        if let Some(left) = self.dies_after.get() {
            if left == 0 {
                resume_unwind(Box::new(Killed));
            }
            self.dies_after.set(Some(left - 1));
        }
    }
    fn set_running(&self, id: &str, running: bool, code: i64) {
        let mut docker = self.docker.borrow_mut();
        let one = docker.get_mut(id).expect("a container");
        one["State"] = json!({"Running": running, "ExitCode": code});
        let mut by_hand = self.by_hand.borrow_mut();
        by_hand.retain(|other| other != id);
        if !running {
            by_hand.push(id.to_string());
        }
    }
    /// Docker starts what nobody stopped by a command.
    fn docker_starts(&self) {
        for (id, one) in self.docker.borrow_mut().iter_mut() {
            let by_hand = self.by_hand.borrow().contains(id);
            one["State"] = json!({"Running": !by_hand, "ExitCode": 0});
        }
    }
    fn docker_answers(&self) -> Result<()> {
        if self.active.borrow().iter().any(|unit| unit == DOCKER) {
            Ok(())
        } else {
            Err(Error::new("Docker is not running"))
        }
    }
}
impl Drop for Fake {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.folder);
    }
}
fn stopped(mut one: Value) -> Value {
    one["State"] = json!({"Running": false, "ExitCode": 0});
    one
}
pub(super) fn disk(model: &str, serial: &str) -> Value {
    json!({"model": model, "serial": serial, "size_bytes": 4_000_000_000_000u64, "dev": "sda",
        "drive_words": null, "role": "none", "errors": 0})
}

impl Machine for Fake {
    fn boot(&self) -> String {
        self.boot.borrow().clone()
    }
    fn uptime(&self) -> f64 {
        self.up.get()
    }
    fn now(&self) -> f64 {
        self.booted_at.get() + self.up.get()
    }
    fn clock_is_right(&self) -> bool {
        true
    }
    fn wait(&self, seconds: u64) {
        self.asked();
        if self.off.get() {
            resume_unwind(Box::new(Killed));
        }
        self.up.set(self.up.get() + seconds as f64);
        let due = |press: &(f64, Ask)| press.0 <= self.up.get();
        let at = self.presses.borrow().iter().position(due);
        if let Some(at) = at {
            let (_, ask) = self.presses.borrow_mut().remove(at);
            note::write_ask(&self.files.ask, self.note().text("id"), ask).unwrap();
        }
    }
    fn units(&self, states: &str) -> Result<Vec<String>> {
        self.asked();
        if states != waits::AT_WORK {
            let active = self.active.borrow();
            let ours = active.iter().filter(|unit| unit.starts_with("nekoserver-"));
            return Ok(ours.cloned().collect());
        }
        let tasks = self.tasks.borrow();
        let busy = tasks.iter().filter(|(_, until)| *until > self.up.get());
        Ok(busy.map(|(unit, _)| unit.clone()).collect())
    }
    fn systemctl(&self, verb: &str, unit: &str) -> bool {
        self.asked();
        let is_active = || self.active.borrow().iter().any(|one| one == unit);
        match verb {
            "is-active" => return is_active(),
            "reset-failed" => return true,
            "stop" if self.stubborn.borrow().iter().any(|one| one == unit) => {}
            "stop" => {
                self.active.borrow_mut().retain(|one| one != unit);
                if unit == DOCKER {
                    // It closes the others itself, and starts them again when it starts.
                    let mut docker = self.docker.borrow_mut();
                    for one in docker.values_mut() {
                        one["State"]["Running"] = json!(false);
                    }
                }
            }
            "start" if is_active() => {}
            "start" => {
                self.active.borrow_mut().push(unit.to_string());
                if unit == DOCKER {
                    self.docker_starts();
                }
            }
            other => panic!("systemctl {other}"),
        }
        self.does(format!("{verb} {unit}"));
        true
    }
    fn beside_services(&self) -> Option<String> {
        None
    }
    fn holder(&self) -> Option<String> {
        self.locked.get().then(|| "Another task.".to_string())
    }
    fn family_backup(&self) -> Option<String> {
        (self.up.get() < self.family_until.get()).then(|| "Amy's backup.".to_string())
    }
    fn drives_change(&self) -> Option<String> {
        self.drives_change.borrow().clone()
    }
    fn hold(&self) -> Result<Option<Vec<File>>> {
        self.asked();
        Ok((!self.locked.get()).then(Vec::new))
    }
    fn containers(&self, which: Which) -> Result<Vec<Value>> {
        self.asked();
        self.docker_answers()?;
        let all: Vec<Value> = self.docker.borrow().values().cloned().collect();
        Ok(close::containers(&json!(all), which))
    }
    fn stop_apps(&self, apps: &[clean_stop::App], _: &dyn Fn() -> Result<()>) -> Result<()> {
        let ids: Vec<&str> = apps.iter().map(|(_, id)| *id).collect();
        self.stop(&ids)
    }
    fn stop(&self, ids: &[&str]) -> Result<()> {
        for id in ids {
            self.asked();
            self.docker_answers()?;
            self.does(format!("close {id}"));
            let has = |list: &RefCell<Vec<String>>| list.borrow().iter().any(|one| one == id);
            if !has(&self.stuck) {
                self.set_running(id, false, if has(&self.killed) { 137 } else { 0 });
            }
        }
        Ok(())
    }
    fn state(&self, id: &str) -> Result<Value> {
        self.docker_answers()?;
        Ok(self.docker.borrow()[id]["State"].clone())
    }
    fn start(&self, row: &Value, _: f64) -> Result<()> {
        self.asked();
        self.docker_answers()?;
        let id = close::text(row, "id");
        if self.broken.borrow().iter().any(|one| one == id) {
            return Err(Error::new("It did not start again"));
        }
        self.does(format!("run {id}"));
        self.set_running(id, true, 0);
        Ok(())
    }
    fn answers(&self, app: &str) -> Option<bool> {
        let port = crate::common::app_port(app);
        port.map(|_| self.up.get() >= self.silent_until.get())
    }
    fn drives(&self) -> Vec<Value> {
        let row = |words: &str, folder: &str, serial: &str, needed: bool| {
            let disks = self.disks.borrow();
            let own: Vec<Value> = disks
                .iter()
                .filter(|d| d["serial"] == serial)
                .cloned()
                .collect();
            json!({"key": words, "words": words, "folder": folder, "disks": own, "needed": needed})
        };
        vec![
            row("Apps drive", "/ssd", "s1", true),
            row("Media drive", "/hdd", "h1", true),
            row("Extra drive d3", "/d3", "e1", false),
        ]
    }
    fn disks(&self) -> Vec<Value> {
        self.disks.borrow().clone()
    }
    fn in_place(&self, drive: &Value) -> bool {
        let folder = close::text(drive, "folder");
        !self.away.borrow().iter().any(|one| one == folder)
    }
    fn write_out(&self, folder: &Path) -> Result<()> {
        self.asked();
        let folder = folder.to_string_lossy().into_owned();
        if self.full.borrow().contains(&folder) {
            return Err(Error::new("Not everything could be saved"));
        }
        self.does(format!("write out {folder}"));
        Ok(())
    }
    fn cable_errors(&self, disk: &Value) -> Option<u64> {
        disk["errors"].as_u64()
    }
    fn power(&self, how: Power) -> bool {
        self.asked();
        self.does(how.word().to_string());
        self.off.set(self.obeys.get());
        true
    }
}
