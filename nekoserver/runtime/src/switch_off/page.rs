//! "Prepare to switch off" on the control service's side (control.rs; the PIN is already
//! checked for every op). The page only asks: the program does the work (switch_off.rs), and
//! goes on when the page is closed. What the page shows comes from the note, so every device
//! shows the same, and a second press finds what the first one started.
use super::{
    fact, machine,
    note::{self, Ask, Files, Note, Phase, Power, Saved},
    waits,
};
use crate::{assist, collect, common, control::refuse, media_folders::Runner, words::filled};
use serde_json::{json, Value};
use std::{
    path::Path,
    sync::{Arc, Mutex, PoisonError},
};

pub(crate) const LOOK: &str = "app_switch_off_look";
pub(crate) const PREPARE: &str = "app_switch_off_prepare";
pub(crate) const START: &str = "app_switch_off_cancel";
pub(crate) const LONGER: &str = "app_switch_off_longer";
pub(crate) const SWITCH_OFF_NOW: &str = "app_switch_off_now";
pub(crate) const RESTART_NOW: &str = "app_restart_now";
/// The fields of these ops, beside the PIN's: which preparation the page showed (`id`), when
/// it said that everything starts again (`ends`), and the extra yes from another device.
pub(crate) const FIELDS: [&str; 3] = ["id", "ends", "away_ok"];
pub(crate) fn is_op(op: &str) -> bool {
    [LOOK, PREPARE, START, LONGER, SWITCH_OFF_NOW, RESTART_NOW].contains(&op)
}

const OLD_PAGE: &str =
    "This page is out of date. It shows how things are now in a few seconds. Nothing was changed.";
const NOT_SAFE_YET: &str =
    "It is not safe to switch off yet. NekoServer is still closing your apps. This page says when it is safe.";
const NOT_PREPARED: &str =
    "Your apps are running, so nothing was switched off. Press Prepare to switch off first.";
const STILL_WAITING: &str =
    "It is not safe to switch off yet. {task} This page says when it is safe.";
const JUST_STARTED: &str = "{task} Nothing was switched off. Try again when it is done.";
const SWITCHING_OFF: &str = "Your server is already switching off.";
const STARTING: &str = "Everything is already starting again.";
const LEFT: &str =
    "Some apps did not start again after the last time. Press Start everything again first.";
const STILL_CHECKING: &str =
    "Your server has just started and is still checking everything. Try again in a few minutes.";
const NOT_AT_HOME: &str = "You opened this page from another device. If nobody is near your server, nobody can switch it on again. Reload the page and try again.";
const NOT_STARTED: &str = "This couldn't start, so nothing was changed. Try again. If it keeps failing, restart your server.";
const ONE_AT_A_TIME: &str =
    "Someone pressed another button here a moment ago. Wait a few seconds, then look again.";

pub(crate) struct Page {
    files: Files,
    run: Runner,
    /// This start of the server, and the seconds since then.
    clock: Arc<dyn Fn() -> (String, f64) + Send + Sync>,
    /// Two presses at once are answered one after the other.
    one: Mutex<()>,
}
impl Default for Page {
    fn default() -> Self {
        Page::new(
            Files::default(),
            Arc::new(|args| common::probe(args, 30)),
            Arc::new(|| {
                let boot = std::fs::read_to_string("/proc/sys/kernel/random/boot_id");
                let uptime = collect::uptime().unwrap_or(0.0);
                (boot.unwrap_or_default().trim().to_string(), uptime)
            }),
        )
    }
}
impl Page {
    pub(crate) fn new(
        files: Files,
        run: Runner,
        clock: Arc<dyn Fn() -> (String, f64) + Send + Sync>,
    ) -> Page {
        Page {
            files,
            run,
            clock,
            one: Mutex::new(()),
        }
    }
    /// Whether the service `unit` is at work.
    fn runs(&self, unit: &str) -> bool {
        let (_, said) = (self.run)(&["systemctl", "is-active", unit]);
        matches!(said.trim(), "active" | "activating" | "reloading")
    }

    /// What every device shows without the PIN: how far it is, and how the last one ended.
    pub(crate) fn state(&self) -> Value {
        let (boot, uptime) = (self.clock)();
        let mut last = note::last(&self.files.last);
        if last["boot"] != boot.as_str() {
            last = Value::Null; // of an earlier start: nothing to say any more
        }
        let now = match Note::read(&self.files.note) {
            Saved::Whole(note) if note.text("boot") == boot => self.shown(&note, uptime),
            // The start that finishes it is at work, and says so in `last`.
            _ => Value::Null,
        };
        json!({"now": now, "last": last})
    }
    fn shown(&self, note: &Note, uptime: f64) -> Value {
        let phase = note.phase();
        // Its program is not there: nothing goes on until someone presses the button.
        let stopped = phase != Phase::Left && !self.runs(fact("unit"));
        let ends = note.number("ends");
        json!({"id": note.text("id"), "phase": phase.word(), "stopped": stopped,
            "timers_stopped": note.is("timers_stopped"),
            "downloads_closed": note.is("downloads_closed"), "writing": note.is("writing"),
            "waits": note.value("waits"), "family": note.value("family"),
            "apps": super::close::apps_of(note.rows("containers")),
            "forced": note.names("forced"), "unplugged": note.names("unplugged"),
            "asked": note.value("asked"), "ends": ends,
            "seconds_left": ends.map(|ends| (ends - uptime).max(0.0))})
    }

    /// The answer to one of the page's ops. `config`: the dashboard's settings.
    pub(crate) fn answer(&self, config: &Path, op: &str, request: &Value) -> Value {
        if op == LOOK {
            return self.look(config);
        }
        let _one = self.one.lock().unwrap_or_else(PoisonError::into_inner);
        if op == PREPARE {
            return self.prepare();
        }
        let Some(note) = self.of_the_page(request) else {
            return refuse("E47", self.nothing_there(op));
        };
        match op {
            START => self.start_again(&note),
            LONGER => self.longer(&note, request),
            SWITCH_OFF_NOW => self.switch(&note, Power::Off, request),
            RESTART_NOW => self.switch(&note, Power::Restart, request),
            _ => refuse("E42", crate::control::NOT_SUPPORTED),
        }
    }
    /// The preparation the page showed, while it is still the one at work.
    fn of_the_page(&self, request: &Value) -> Option<Note> {
        match Note::read(&self.files.note) {
            Saved::Whole(note) if request["id"] == note.text("id") => Some(note),
            _ => None,
        }
    }
    fn nothing_there(&self, op: &str) -> &'static str {
        if [SWITCH_OFF_NOW, RESTART_NOW].contains(&op)
            && Note::read(&self.files.note) == Saved::Nothing
        {
            NOT_PREPARED
        } else {
            OLD_PAGE
        }
    }

    /// What the question shows before anything is pressed: what runs now, and whether a
    /// computer is connected to the shared folders.
    fn look(&self, config: &Path) -> Value {
        let units = self.at_work();
        let data = common::json(config, 2_000_000)["data_mount"].clone();
        let lock =
            Path::new(data.as_str().unwrap_or("/nonexistent")).join("installer/recovery.lock");
        let listed: Vec<String> = units.split_whitespace().map(str::to_string).collect();
        let busy = waits::task_among(&listed)
            .or_else(waits::beside_services)
            .or_else(|| waits::holder(&lock))
            .or_else(waits::family_backup);
        json!({"ok": true, "busy": busy, "refused": self.not_now(&units),
            "shares_in_use": shares_in_use(&connections())})
    }
    fn at_work(&self) -> String {
        let state = format!("--state={}", waits::AT_WORK);
        let ask = [
            "systemctl",
            "list-units",
            "--plain",
            "--no-legend",
            &state,
            "nekoserver-*",
        ];
        let lines = (self.run)(&ask).1;
        let units = lines.lines().filter_map(|l| l.split_whitespace().next());
        units.collect::<Vec<_>>().join(" ")
    }
    fn not_now(&self, units: &str) -> Option<String> {
        if self.runs(fact("resume")) {
            return Some(STILL_CHECKING.into());
        }
        match Note::read(&self.files.note) {
            Saved::Whole(note) if note.phase() == Phase::Left => Some(LEFT.into()),
            _ => waits::refused(units),
        }
    }
    /// The program started. Pressed again while it is at work, it changes nothing.
    fn prepare(&self) -> Value {
        if self.runs(fact("unit")) {
            return json!({"ok": true});
        }
        if let Some(why) = self.not_now(&self.at_work()) {
            return refuse("E47", &why);
        }
        self.begin()
    }
    fn begin(&self) -> Value {
        match (self.run)(&["systemctl", "start", "--no-block", fact("unit")]).0 {
            0 => json!({"ok": true}),
            _ => refuse("E47", NOT_STARTED),
        }
    }
    fn start_again(&self, note: &Note) -> Value {
        match note.phase() {
            Phase::Going if self.runs(fact("unit")) => refuse("E47", SWITCHING_OFF),
            Phase::Starting if self.runs(fact("unit")) => json!({"ok": true, "message": STARTING}),
            _ => self.pass_on(note, Ask::Start),
        }
    }
    /// Once for each end the page showed: two people who press at the same moment get two
    /// more hours, not four.
    fn longer(&self, note: &Note, request: &Value) -> Value {
        let same = note.number("ends").is_some() && request["ends"].as_f64() == note.number("ends");
        if note.phase() != Phase::Ready || !same {
            return refuse("E47", OLD_PAGE);
        }
        self.pass_on(note, Ask::Longer)
    }
    /// Only when it is safe, only with no task at work, and from another device only with the
    /// extra yes.
    fn switch(&self, note: &Note, how: Power, request: &Value) -> Value {
        let task = note.value("waits")["said"].as_str();
        match (note.phase(), task) {
            (Phase::Ready, _) if self.runs(fact("unit")) => {}
            (Phase::Waiting, Some(task)) => {
                return refuse("E47", &filled(STILL_WAITING, &[("task", &task)]))
            }
            (Phase::Going, _) => return refuse("E47", SWITCHING_OFF),
            (Phase::Left | Phase::Starting, _) => return refuse("E47", NOT_PREPARED),
            _ => return refuse("E47", NOT_SAFE_YET),
        }
        if request["local"] != true && request["away_ok"] != true {
            return refuse("E42", NOT_AT_HOME);
        }
        let units: Vec<String> = self
            .at_work()
            .split_whitespace()
            .map(str::to_string)
            .collect();
        if let Some(task) = waits::task_among(&units).or_else(waits::beside_services) {
            return refuse("E47", &filled(JUST_STARTED, &[("task", &task)]));
        }
        self.pass_on(note, Ask::Power(how))
    }
    /// Written down for the program, which looks every second; it is started when it is not
    /// there any more. Another person's press that is still waiting is never replaced.
    fn pass_on(&self, note: &Note, ask: Ask) -> Value {
        let id = note.text("id");
        let waiting = note::pending(&self.files.ask, id);
        if waiting.is_some_and(|other| other != ask) && self.runs(fact("unit")) {
            return refuse("E47", ONE_AT_A_TIME);
        }
        match note::write_ask(&self.files.ask, id, ask) {
            Ok(()) => self.begin(),
            Err(_) => refuse("E47", NOT_STARTED),
        }
    }
}
/// The kernel's lists of connections.
fn connections() -> Vec<String> {
    let tables = crate::serve::CONNECTION_TABLES.iter();
    tables
        .filter_map(|table| std::fs::read_to_string(table).ok())
        .collect()
}
/// Whether a computer is connected to the shared folders (Samba's port), so someone may have
/// files open. Which files, only that computer knows for sure.
fn shares_in_use(tables: &[String]) -> bool {
    const SAMBA: u16 = 445;
    const CONNECTED: &str = "01";
    tables
        .iter()
        .flat_map(|table| table.lines().skip(1))
        .any(|line| {
            let mut fields = line.split_whitespace().skip(1);
            let here = fields.next().and_then(crate::serve::table_address);
            here.is_some_and(|at| at.port() == SAMBA) && fields.nth(1) == Some(CONNECTED)
        })
}
/// The files in a folder of a test's own.
#[cfg(test)]
pub(crate) fn files_in(folder: &Path) -> Files {
    Files {
        note: folder.join("note.json"),
        last: folder.join("last.json"),
        ask: folder.join("ask.json"),
    }
}
