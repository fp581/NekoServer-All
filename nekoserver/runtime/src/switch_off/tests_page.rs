//! The page's buttons in every state, pressed twice, by two people, and on an old page.
use super::{
    note::{self, Ask, Note, Phase, Power},
    page::{files_in, Page, FIELDS, LONGER, LOOK, PREPARE, RESTART_NOW, START, SWITCH_OFF_NOW},
};
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
};

const UPTIME: f64 = 1000.0;
const ENDS: f64 = 4600.0;

/// The page beside a stand-in systemd: the units that run, and what was started.
struct Desk {
    page: Page,
    running: Arc<Mutex<Vec<String>>>,
    started: Arc<Mutex<Vec<String>>>,
    folder: PathBuf,
}
impl Desk {
    fn new(name: &str) -> Desk {
        let folder = crate::testkit::temp_dir().join(format!(
            "neko-switch-off-page-{name}-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        let running: Arc<Mutex<Vec<String>>> = Arc::default();
        let started: Arc<Mutex<Vec<String>>> = Arc::default();
        let (runs, starts) = (running.clone(), started.clone());
        let systemd = move |args: &[&str]| match args[1] {
            "is-active" => {
                let active = runs.lock().unwrap().iter().any(|unit| unit == args[2]);
                (0, if active { "active" } else { "inactive" }.to_string())
            }
            "list-units" => (0, runs.lock().unwrap().join(" loaded activating\n")),
            _ => {
                starts.lock().unwrap().push(args.join(" "));
                (0, String::new())
            }
        };
        let clock = || ("boot".to_string(), UPTIME);
        Desk {
            page: Page::new(files_in(&folder), Arc::new(systemd), Arc::new(clock)),
            running,
            started,
            folder,
        }
    }
    /// A preparation "ab" in `phase`, its program at work.
    fn at(name: &str, phase: Phase) -> Desk {
        let desk = Desk::new(name);
        desk.runs(super::fact("unit"));
        let mut note = Note::new("ab", "boot", 0.0, 0.0);
        note.turn(phase);
        note.set("ends", ENDS);
        note.save(&files_in(&desk.folder).note).unwrap();
        desk
    }
    fn runs(&self, unit: &str) {
        self.running.lock().unwrap().push(unit.to_string());
    }
    fn press(&self, op: &str, more: Value) -> Value {
        let mut request = json!({"op": op, "id": "ab", "local": true});
        for (key, value) in more.as_object().unwrap() {
            request[key] = value.clone();
        }
        self.page.answer(Path::new("/nonexistent"), op, &request)
    }
    /// What the program finds.
    fn asked(&self) -> Option<Ask> {
        note::take_ask(&files_in(&self.folder).ask, "ab")
    }
    fn started(&self) -> Vec<String> {
        self.started.lock().unwrap().clone()
    }
}
impl Drop for Desk {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.folder);
    }
}
const ALL: [Phase; 6] = [
    Phase::Waiting,
    Phase::Closing,
    Phase::Ready,
    Phase::Going,
    Phase::Starting,
    Phase::Left,
];

#[test]
fn it_starts_once_and_a_second_press_changes_nothing() {
    let desk = Desk::new("prepare");
    let start = format!("systemctl start --no-block {}", super::fact("unit"));
    assert_eq!(desk.press(PREPARE, json!({}))["ok"], true);
    assert_eq!(desk.started(), [start.as_str()]);
    desk.runs(super::fact("unit"));
    assert_eq!(desk.press(PREPARE, json!({}))["ok"], true);
    assert_eq!(desk.started().len(), 1);
}
#[test]
fn it_does_not_start_over_an_upgrade_a_check_or_apps_left_behind() {
    let upgrade = Desk::new("upgrade");
    upgrade.runs("nekoserver-upgrade@v2.2.0.service");
    let checking = Desk::new("checking");
    checking.runs(super::fact("resume"));
    let left = Desk::at("left-behind", Phase::Left);
    left.running.lock().unwrap().clear();
    for (desk, words) in [
        (&upgrade, "upgrading"),
        (&checking, "still checking"),
        (&left, "Start everything again"),
    ] {
        let refused = desk.press(PREPARE, json!({}));
        assert_eq!(refused["error"], "E47", "{words}");
        assert!(
            refused["message"].as_str().unwrap().contains(words),
            "{refused}"
        );
        let look = desk.press(LOOK, json!({}));
        assert!(look["refused"].as_str().unwrap().contains(words), "{look}");
        assert!(desk.started().is_empty(), "{words}");
    }
}
/// Switch off and Restart only once it is safe.
#[test]
fn switch_off_is_refused_before_it_is_ready() {
    for phase in ALL {
        for (op, how) in [(SWITCH_OFF_NOW, Power::Off), (RESTART_NOW, Power::Restart)] {
            let desk = Desk::at("not-yet", phase);
            let answer = desk.press(op, json!({}));
            let ready = phase == Phase::Ready;
            assert_eq!(answer["ok"] == true, ready, "{phase:?} {op}: {answer}");
            assert_eq!(desk.asked(), ready.then_some(Ask::Power(how)), "{phase:?}");
        }
    }
    // Nothing prepared at all.
    let desk = Desk::new("nothing");
    let refused = desk.press(SWITCH_OFF_NOW, json!({}));
    assert!(refused["message"]
        .as_str()
        .unwrap()
        .contains("Your apps are running"));
    // Still waiting: the refusal names the task.
    let desk = Desk::at("names", Phase::Waiting);
    let mut note = Note::new("ab", "boot", 0.0, 0.0);
    note.set(
        "waits",
        json!({"said": "The music backup is running now.", "since": 1.0}),
    );
    note.save(&files_in(&desk.folder).note).unwrap();
    let refused = desk.press(SWITCH_OFF_NOW, json!({}));
    assert!(refused["message"]
        .as_str()
        .unwrap()
        .contains("The music backup"));
}
/// A backup, update, restore or upgrade started in a terminal after it was ready.
#[test]
fn switch_off_is_refused_while_a_task_is_at_work() {
    for unit in [
        "nekoserver-app-backup.service",
        "nekoserver-update-now@immich:ab.service",
        "nekoserver-restore.service",
        "nekoserver-upgrade@v2.2.0.service",
    ] {
        let desk = Desk::at("busy", Phase::Ready);
        desk.runs(unit);
        let refused = desk.press(SWITCH_OFF_NOW, json!({}));
        assert_eq!(refused["error"], "E47", "{unit}");
        let said = refused["message"].as_str().unwrap();
        assert!(said.contains("Nothing was switched off."), "{said}");
        assert_eq!(desk.asked(), None, "{unit}");
    }
}
/// From another device it is asked once more, and the server checks that it was.
#[test]
fn from_another_device_switching_off_needs_the_extra_yes() {
    let desk = Desk::at("away", Phase::Ready);
    for op in [SWITCH_OFF_NOW, RESTART_NOW] {
        let refused = desk.press(op, json!({"local": false}));
        assert_eq!(refused["error"], "E42", "{op}");
        assert_eq!(desk.asked(), None);
        let taken = desk.press(op, json!({"local": false, "away_ok": true}));
        assert_eq!(taken["ok"], true, "{op}: {taken}");
        assert!(desk.asked().is_some());
    }
}
#[test]
fn start_everything_again_is_there_in_every_phase_but_the_last() {
    for phase in ALL {
        let desk = Desk::at("start", phase);
        let answer = desk.press(START, json!({}));
        assert_eq!(answer["ok"] == true, phase != Phase::Going, "{phase:?}");
        let passed_on = ![Phase::Going, Phase::Starting].contains(&phase);
        assert_eq!(desk.asked(), passed_on.then_some(Ask::Start), "{phase:?}");
    }
    // Its program is gone: the press starts it, in every phase.
    for phase in ALL {
        let desk = Desk::at("start-dead", phase);
        desk.running.lock().unwrap().clear();
        assert_eq!(desk.page.state()["now"]["stopped"], phase != Phase::Left);
        assert_eq!(desk.press(START, json!({}))["ok"], true, "{phase:?}");
        assert_eq!(desk.started().len(), 1, "{phase:?}");
    }
}
#[test]
fn more_time_is_given_once_for_each_end_shown() {
    let desk = Desk::at("longer", Phase::Ready);
    assert_eq!(desk.press(LONGER, json!({"ends": ENDS}))["ok"], true);
    assert_eq!(desk.asked(), Some(Ask::Longer));
    // The program moved the end: the other person's page still shows the first one.
    let mut note = Note::new("ab", "boot", 0.0, 0.0);
    note.turn(Phase::Ready);
    note.set("ends", ENDS + 7200.0);
    note.save(&files_in(&desk.folder).note).unwrap();
    for old in [json!({"ends": ENDS}), json!({}), json!({"ends": "x"})] {
        assert_eq!(desk.press(LONGER, old)["error"], "E47");
        assert_eq!(desk.asked(), None);
    }
    let waiting = Desk::at("longer-early", Phase::Waiting);
    assert_eq!(waiting.press(LONGER, json!({"ends": ENDS}))["error"], "E47");
}
/// One person starts the apps while another switches off: the first press counts.
#[test]
fn two_people_at_once_do_not_undo_each_other() {
    let desk = Desk::at("two", Phase::Ready);
    assert_eq!(desk.press(START, json!({}))["ok"], true);
    assert_eq!(desk.press(SWITCH_OFF_NOW, json!({}))["error"], "E47");
    assert_eq!(desk.press(START, json!({}))["ok"], true);
    assert_eq!(desk.asked(), Some(Ask::Start));
}
/// A page left open since an earlier preparation never acts on this one.
#[test]
fn an_old_page_changes_nothing() {
    let desk = Desk::at("old", Phase::Ready);
    for op in [START, LONGER, SWITCH_OFF_NOW, RESTART_NOW] {
        for id in [json!("cd"), json!(""), Value::Null] {
            let refused = desk.press(op, json!({"id": id, "ends": ENDS}));
            assert_eq!(refused["error"], "E47", "{op}");
        }
    }
    assert_eq!(desk.asked(), None);
    assert!(desk.started().is_empty());
}
#[test]
fn every_device_sees_how_far_it_is_and_only_this_starts_end() {
    let desk = Desk::at("state", Phase::Ready);
    let state = desk.page.state();
    let now = &state["now"];
    assert_eq!(
        (&now["phase"], &now["stopped"]),
        (&json!("ready"), &json!(false))
    );
    assert_eq!(now["seconds_left"], ENDS - UPTIME);
    let last = files_in(&desk.folder).last;
    let ended =
        |boot: &str| json!({"format": super::fact("format"), "boot": boot, "state": "running"});
    for (boot, shown) in [("boot", true), ("an earlier one", false)] {
        crate::common::atomic_json(&last, &ended(boot)).unwrap();
        assert_eq!(desk.page.state()["last"].is_object(), shown, "{boot}");
    }
}
/// Every field an op reads is one the web server passes on.
#[test]
fn every_field_the_page_sends_is_read() {
    let source = include_str!("page.rs");
    for field in source.split("request[\"").skip(1) {
        let field = &field[..field.find('"').unwrap()];
        assert!(FIELDS.contains(&field) || field == "local", "{field}");
    }
}
