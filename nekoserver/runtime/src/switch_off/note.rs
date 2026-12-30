//! What "Prepare to switch off" writes down: the note of what it stopped (on the system
//! drive, so it outlives a power cut and a missing drive), what a person pressed meanwhile,
//! and how the last one ended.
use crate::common::{self, Result};
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
};

pub(super) fn fact(key: &str) -> &'static str {
    common::shared("switch_off", key)
}
/// The largest of these files that is read back.
const LIMIT: usize = 1_000_000;

/// Where the files are (the tests use a folder of their own).
pub(crate) struct Files {
    pub note: PathBuf,
    pub last: PathBuf,
    pub ask: PathBuf,
}
impl Default for Files {
    fn default() -> Self {
        // Unit tests never read this PC's own files (as apps::journals).
        let place = |key: &str| {
            if cfg!(test) {
                Path::new("/nonexistent/neko-tests").join(key)
            } else {
                PathBuf::from(fact(key))
            }
        };
        Files {
            note: place("note"),
            last: place("last"),
            ask: place("ask"),
        }
    }
}

/// How far it is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Phase {
    /// No new task starts, and those at work are waited for.
    Waiting,
    /// The apps, the shared folders and Docker are being stopped, and the drives written out.
    Closing,
    /// It is safe to switch off.
    Ready,
    /// The server was told to switch off, or to restart.
    Going,
    /// Everything is being started again.
    Starting,
    /// Started again, except the apps the note still names. Nothing is held any more.
    Left,
}
impl Phase {
    const WORDS: [(Phase, &'static str); 6] = [
        (Phase::Waiting, "waiting"),
        (Phase::Closing, "closing"),
        (Phase::Ready, "ready"),
        (Phase::Going, "going"),
        (Phase::Starting, "starting"),
        (Phase::Left, "left"),
    ];
    pub(crate) fn word(self) -> &'static str {
        let row = Phase::WORDS.iter().find(|(phase, _)| *phase == self);
        row.map_or("", |(_, word)| word)
    }
    fn of(word: &str) -> Option<Phase> {
        let row = Phase::WORDS.iter().find(|(_, known)| *known == word);
        row.map(|(phase, _)| *phase)
    }
}

/// Switch off, or restart.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Power {
    Off,
    Restart,
}
impl Power {
    /// systemctl's word for it, which the note keeps.
    pub(crate) fn word(self) -> &'static str {
        match self {
            Power::Off => "poweroff",
            Power::Restart => "reboot",
        }
    }
    fn of(word: &str) -> Option<Power> {
        [Power::Off, Power::Restart]
            .into_iter()
            .find(|power| power.word() == word)
    }
}

/// What a person pressed while it is at work.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Ask {
    /// "Start everything again", or Cancel.
    Start,
    /// "Give me 2 more hours".
    Longer,
    Power(Power),
}
impl Ask {
    const START: &'static str = "start";
    const LONGER: &'static str = "longer";
    pub(crate) fn word(self) -> &'static str {
        match self {
            Ask::Start => Ask::START,
            Ask::Longer => Ask::LONGER,
            Ask::Power(power) => power.word(),
        }
    }
    fn of(word: &str) -> Option<Ask> {
        match word {
            Ask::START => Some(Ask::Start),
            Ask::LONGER => Some(Ask::Longer),
            other => Power::of(other).map(Ask::Power),
        }
    }
}

/// The note: `phase`, `boot` (the start of the server it was written in), `id`,
/// `started_at` (the clock) and `began` (seconds since the server's start, which no clock
/// change moves), `units` and `containers` that were stopped, the `drives` and `disks` that
/// were there, `ends` (seconds since the start: when everything starts again by itself), and
/// what the page says.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Note(Value);
/// What is in the note's place.
#[derive(Debug, PartialEq)]
pub(crate) enum Saved {
    Nothing,
    Damaged,
    Whole(Note),
}
impl Note {
    pub(crate) fn new(id: &str, boot: &str, now: f64, uptime: f64) -> Note {
        Note(json!({
            "format": fact("format"), "id": id, "boot": boot, "phase": Phase::Waiting.word(),
            "started_at": now, "began": uptime, "tries": 1, "units": [], "containers": [],
        }))
    }
    pub(crate) fn read(path: &Path) -> Saved {
        if fs::symlink_metadata(path).is_err() {
            return Saved::Nothing;
        }
        let found = common::json_from(path, LIMIT).unwrap_or_default();
        let phase = found["phase"].as_str().and_then(Phase::of);
        let whole = found["format"] == fact("format")
            && phase.is_some()
            && found["containers"].is_array()
            && found["units"].is_array();
        if whole {
            Saved::Whole(Note(found))
        } else {
            Saved::Damaged
        }
    }
    pub(crate) fn save(&self, path: &Path) -> Result<()> {
        common::atomic_json(path, &self.0)
    }
    pub(crate) fn phase(&self) -> Phase {
        // Read back only with a known phase (Note::read).
        Phase::of(self.text("phase")).unwrap_or(Phase::Starting)
    }
    pub(crate) fn turn(&mut self, phase: Phase) {
        self.set("phase", phase.word());
    }
    pub(crate) fn text(&self, key: &str) -> &str {
        self.0[key].as_str().unwrap_or("")
    }
    pub(crate) fn number(&self, key: &str) -> Option<f64> {
        self.0[key].as_f64()
    }
    pub(crate) fn is(&self, key: &str) -> bool {
        self.0[key] == true
    }
    pub(crate) fn rows(&self, key: &str) -> &[Value] {
        self.0[key].as_array().map_or(&[], Vec::as_slice)
    }
    pub(crate) fn names(&self, key: &str) -> Vec<String> {
        let rows = self.rows(key).iter().filter_map(Value::as_str);
        rows.map(str::to_string).collect()
    }
    pub(crate) fn value(&self, key: &str) -> &Value {
        &self.0[key]
    }
    pub(crate) fn set(&mut self, key: &str, value: impl Into<Value>) {
        self.0[key] = value.into();
    }
    /// `values` added to the list `key`, each once.
    pub(crate) fn add(&mut self, key: &str, values: impl IntoIterator<Item = Value>) {
        let mut all = self.rows(key).to_vec();
        for value in values {
            if !all.contains(&value) {
                all.push(value);
            }
        }
        self.0[key] = Value::Array(all);
    }
}

/// How the last one ended (or how far the look after a start is), for the page and the
/// alerts; Null when there is none.
pub(crate) fn last(path: &Path) -> Value {
    let found = common::json(path, LIMIT);
    if found["format"] == fact("format") {
        found
    } else {
        Value::Null
    }
}

/// What was pressed for the preparation `id` and not taken yet.
pub(super) fn pending(path: &Path, id: &str) -> Option<Ask> {
    let found = common::json(path, LIMIT);
    let ours = found["id"].as_str() == Some(id);
    found["ask"].as_str().filter(|_| ours).and_then(Ask::of)
}
pub(super) fn write_ask(path: &Path, id: &str, ask: Ask) -> Result<()> {
    common::atomic_json(path, &json!({"id": id, "ask": ask.word()}))
}
/// The same, taken: it is answered once. One for an earlier preparation is dropped.
pub(super) fn take_ask(path: &Path, id: &str) -> Option<Ask> {
    let ask = pending(path, id);
    let _ = fs::remove_file(path);
    ask
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let folder = crate::testkit::temp_dir().join(format!(
            "neko-switch-off-note-{name}-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }

    #[test]
    fn a_note_is_read_back_as_it_was_written_and_a_damaged_one_is_told() {
        let folder = scratch("round");
        let path = folder.join("note.json");
        assert_eq!(Note::read(&path), Saved::Nothing);
        let mut note = Note::new("ab", "boot-1", 1000.0, 50.0);
        for (phase, word) in Phase::WORDS {
            note.turn(phase);
            assert_eq!(note.text("phase"), word);
            note.save(&path).unwrap();
            assert_eq!(Note::read(&path), Saved::Whole(note.clone()));
        }
        for bad in [
            "",
            "{",
            "[]",
            r#"{"format": "neko-switch-off-v1", "phase": "?"}"#,
        ] {
            fs::write(&path, bad).unwrap();
            assert_eq!(Note::read(&path), Saved::Damaged, "{bad}");
        }
        fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn a_name_is_noted_once() {
        let mut note = Note::new("ab", "boot-1", 1000.0, 50.0);
        note.add("units", [json!("a.timer"), json!("b.timer")]);
        note.add("units", [json!("b.timer"), json!("c.timer")]);
        assert_eq!(note.names("units"), ["a.timer", "b.timer", "c.timer"]);
    }
    #[test]
    fn what_was_pressed_is_taken_once_and_only_for_its_own_preparation() {
        let folder = scratch("ask");
        let path = folder.join("ask.json");
        for ask in [
            Ask::Start,
            Ask::Longer,
            Ask::Power(Power::Off),
            Ask::Power(Power::Restart),
        ] {
            write_ask(&path, "ab", ask).unwrap();
            assert_eq!(pending(&path, "ab"), Some(ask));
            assert_eq!(take_ask(&path, "ab"), Some(ask));
            assert_eq!(take_ask(&path, "ab"), None);
        }
        // Pressed on a page left open since an earlier one: dropped, never obeyed later.
        write_ask(&path, "ab", Ask::Power(Power::Off)).unwrap();
        assert_eq!(take_ask(&path, "cd"), None);
        assert!(!path.exists());
        fs::remove_dir_all(&folder).unwrap();
    }
}
