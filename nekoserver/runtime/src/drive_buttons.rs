//! The buttons about a drive's health, for the control service: "Test this drive", "Stop this
//! test" and "I checked the cable". Each request names the drive by its id only, and only a
//! drive in the collector's last reading is taken.
use crate::{
    assist, common, control::refuse, drive_health::is_drive_id, known_drives::text, quiet,
};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

const TEST: &str = "app_drive_test";
const TEST_STOP: &str = "app_drive_test_stop";
const CABLE_CHECKED: &str = "app_drive_cable_checked";
/// Those requests' field.
pub const FIELDS: [&str; 1] = ["drive"];
pub fn is_op(op: &str) -> bool {
    [TEST, TEST_STOP, CABLE_CHECKED].contains(&op)
}

/// When each drive's cable was checked, in the control service's own folder; the collector
/// reads it (drive_care.rs).
pub const CHECKED: &str = "/etc/nekoserver-control/cables.json";
const CHECKED_FORMAT: &str = "neko-cables-v1";
/// The most drives kept there, those checked last first.
const CHECKED_KEPT: usize = 50;
const STATUS_LIMIT: usize = 4_000_000;
/// Long enough for a test at work to be stopped (its service ends after the drive's answer).
const SYSTEMCTL_SECONDS: u64 = 15;

const STARTED: &str = "The test starts now. It stops by itself when a backup or an update starts, and goes on afterwards.";
const TEST_NOT_STARTED: &str = "The test could not start. Try again in a minute.";
const STOPPED: &str = "The test stops now.";
const TEST_NOT_STOPPED: &str = "The test did not stop. Try again in a minute.";
const TASK_AT_WORK: &str = "A backup, an update, a check or another task is running on your server, so the test did not start. Try again when it is done.";
const ONE_AT_A_TIME: &str =
    "NekoServer is testing another drive now. Try again when that test is done.";
const NOT_TESTED: &str = "NekoServer can't test this drive now. Server health says why.";
const NO_DRIVE: &str = "This drive is not connected any more. Reload the page and try again.";
const THANKS: &str =
    "Thank you. NekoServer counts again from now, and tells you if errors come back.";

/// A fact of shared.json's "drive_test" block (setup reads the same).
fn fact(key: &str) -> &'static str {
    common::shared("drive_test", key)
}

/// Where the buttons read and write, and how they run systemctl (a test gives its own).
struct Desk<'a> {
    status: PathBuf,
    request: PathBuf,
    checked: PathBuf,
    quiet: &'a dyn Fn() -> bool,
    systemctl: &'a dyn Fn(&[&str]) -> bool,
    /// Whether a service is starting or running.
    at_work: &'a dyn Fn(&str) -> bool,
}
/// A request of the page (the PIN is already checked). `config`: the dashboard's settings.
pub fn answer(config: &Path, op: &str, request: &Value) -> Value {
    let cfg = common::json(config, 2_000_000);
    let desk = Desk {
        status: assist::STATUS.into(),
        request: fact("request").into(),
        checked: CHECKED.into(),
        quiet: &|| quiet::now(Path::new(text(&cfg["data_mount"]))),
        systemctl: &|words| {
            let command: Vec<&str> = ["systemctl"].iter().chain(words).copied().collect();
            common::probe(&command, SYSTEMCTL_SECONDS).0 == 0
        },
        at_work: &assist::unit_active,
    };
    desk.answer(op, text(&request["drive"]), common::now())
}
impl Desk<'_> {
    fn answer(&self, op: &str, id: &str, now: f64) -> Value {
        let Some(smart) = self.drive(id) else {
            return refuse("E47", NO_DRIVE);
        };
        match op {
            TEST => self.test(id, &smart),
            TEST_STOP => self.stop(),
            CABLE_CHECKED => self.cable_checked(id, now),
            _ => refuse(
                "E42",
                "This request is not supported. Reload the page and try again.",
            ),
        }
    }
    /// The health of the drive with this id in the collector's last reading.
    fn drive(&self, id: &str) -> Option<Value> {
        let status = common::json(&self.status, STATUS_LIMIT);
        let rows = |v: &Value| v.as_array().cloned().unwrap_or_default();
        let members = rows(&status["arrays"])
            .into_iter()
            .flat_map(|array| rows(&array["members"]));
        let mut drives = rows(&status["storage"])
            .into_iter()
            .chain(members)
            .map(|row| row["smart"].clone());
        drives.find(|smart| is_drive_id(id) && smart["id"] == id)
    }
    fn test(&self, id: &str, smart: &Value) -> Value {
        let test = &smart["self_test"];
        let refused = test["cannot"].is_string() || test["own_schedule"] == true;
        if refused || smart["status"] == "fail" {
            return refuse("E47", NOT_TESTED);
        }
        if (self.at_work)(fact("now_unit")) {
            return refuse("E47", ONE_AT_A_TIME);
        }
        if !(self.quiet)() {
            return refuse("E47", TASK_AT_WORK);
        }
        // A part of the night's round at work gives way to the test asked for.
        (self.systemctl)(&["stop", fact("unit")]);
        let asked = common::atomic_json(&self.request, &json!({"drive": id}));
        let start = ["start", "--no-block", fact("now_unit")];
        if asked.is_err() || !(self.systemctl)(&start) {
            return refuse("E46", TEST_NOT_STARTED);
        }
        json!({"ok": true, "message": STARTED})
    }
    fn stop(&self) -> Value {
        let units = ["stop", "--no-block", fact("now_unit"), fact("unit")];
        if (self.systemctl)(&units) {
            json!({"ok": true, "message": STOPPED})
        } else {
            refuse("E46", TEST_NOT_STOPPED)
        }
    }
    fn cable_checked(&self, id: &str, now: f64) -> Value {
        let mut note = common::json(&self.checked, STATUS_LIMIT);
        if note["format"] != CHECKED_FORMAT || !note["drives"].is_object() {
            note = json!({"format": CHECKED_FORMAT, "drives": {}});
        }
        note["drives"][id] = json!(now);
        keep_newest(&mut note["drives"]);
        match common::atomic_json(&self.checked, &note) {
            Ok(()) => json!({"ok": true, "message": THANKS}),
            Err(_) => refuse("E46", crate::serve::error_message("E46")),
        }
    }
}
fn keep_newest(checked: &mut Value) {
    let Some(drives) = checked.as_object_mut() else {
        return;
    };
    let mut dates: Vec<(f64, String)> = drives
        .iter()
        .map(|(id, at)| (at.as_f64().unwrap_or(0.0), id.clone()))
        .collect();
    dates.sort_by(|a, b| b.0.total_cmp(&a.0));
    for (_, id) in dates.iter().skip(CHECKED_KEPT) {
        drives.remove(id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{cell::RefCell, fs};

    const ID: &str = "0123456789abcdef";
    const NOW: f64 = 1_800_000_000.0;

    /// The desk over a made-up status, with what systemctl was told.
    struct Page {
        root: PathBuf,
        told: RefCell<Vec<String>>,
        quiet: bool,
        at_work: bool,
    }
    impl Page {
        fn new(name: &str, smart: Value) -> Page {
            let root = crate::testkit::temp_dir()
                .join(format!("neko-drive-buttons-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            fs::create_dir_all(&root).unwrap();
            let status = json!({"storage": [{"id": "os", "smart": {"status": "unknown"}},
                {"id": "media_hdd", "smart": smart}]});
            fs::write(root.join("status.json"), status.to_string()).unwrap();
            Page {
                root,
                told: RefCell::default(),
                quiet: true,
                at_work: false,
            }
        }
        fn press(&self, op: &str, id: &str) -> Value {
            let desk = Desk {
                status: self.root.join("status.json"),
                request: self.root.join("request.json"),
                checked: self.root.join("cables.json"),
                quiet: &|| self.quiet,
                systemctl: &|words| {
                    self.told.borrow_mut().push(words.join(" "));
                    true
                },
                at_work: &|_| self.at_work,
            };
            desk.answer(op, id, NOW)
        }
    }
    impl Drop for Page {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }
    fn healthy() -> Value {
        json!({"id": ID, "status": "pass", "self_test": {"cannot": null}})
    }

    #[test]
    fn a_test_asked_for_takes_the_place_of_the_nights() {
        let page = Page::new("start", healthy());
        assert_eq!(page.press(TEST, ID)["ok"], true);
        assert_eq!(
            page.told.borrow()[..],
            [
                "stop nekoserver-drive-test.service",
                "start --no-block nekoserver-drive-test-now.service"
            ]
        );
        let request = common::json(&page.root.join("request.json"), 1000);
        assert_eq!(request, json!({"drive": ID}));
    }
    #[test]
    fn no_test_starts_when_it_must_not() {
        let refused = |page: Page, id: &str| {
            let answer = page.press(TEST, id);
            assert_eq!(answer["error"], "E47", "{answer}");
            assert!(page.told.borrow().is_empty());
        };
        // Another drive, a name that is no id, and one that takes no test.
        refused(Page::new("unknown", healthy()), "fedcba9876543210");
        refused(Page::new("path", healthy()), "../../etc/passwd");
        let mut cannot = healthy();
        cannot["self_test"]["cannot"] = json!("no_tests");
        refused(Page::new("cannot", cannot), ID);
        // A failing drive is not worked harder.
        let mut failing = healthy();
        failing["status"] = json!("fail");
        refused(Page::new("failing", failing), ID);
        let mut busy = Page::new("busy", healthy());
        busy.quiet = false;
        refused(busy, ID);
        let mut other = Page::new("other", healthy());
        other.at_work = true;
        refused(other, ID);
    }
    #[test]
    fn a_checked_cable_is_noted_with_its_time() {
        let page = Page::new("cable", healthy());
        assert_eq!(page.press(CABLE_CHECKED, ID)["ok"], true);
        let note = common::json(&page.root.join("cables.json"), 10_000);
        assert_eq!(note["drives"][ID], NOW);
        let mut many = json!({});
        for n in 0..60 {
            many[format!("{n:02}")] = json!(f64::from(n));
        }
        keep_newest(&mut many);
        assert_eq!(many.as_object().unwrap().len(), CHECKED_KEPT);
        assert!(many["09"].is_null() && many["10"].is_number());
    }
}
