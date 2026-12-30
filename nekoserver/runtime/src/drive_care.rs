//! The collector's part of the drives' health: each reading taken into the drive's history,
//! judged by it, and shown with what the drive's tests of itself found.
use crate::{
    common,
    drive_buttons::CHECKED,
    drive_health::{is_drive_id, plain_finding, reading, smart_said},
    drive_history::{self, Folder, FINE, REPLACE},
    drive_test::Results,
    known_drives::text,
};
use chrono::{DateTime, Local};
use serde_json::{json, Value};
use std::path::Path;

const CHECKED_LIMIT: usize = 64_000;

/// One answer of a drive, as smartctl gave it.
pub struct Answer<'a> {
    pub said: &'a Value,
    pub code: i32,
    /// Who the drive is (collect.rs own_identity), with its id.
    pub drive: &'a Value,
    /// Another connected drive gives the same identity.
    pub twin: bool,
}

/// The histories, the tests' results, and when each drive's cable was checked.
pub struct Care {
    folder: Folder,
    results: Results,
    checked: Value,
}
impl Care {
    pub fn here() -> Care {
        // Unit tests never read this PC's own files (as apps::journals).
        let checked = if cfg!(test) {
            Value::Null
        } else {
            common::json(Path::new(CHECKED), CHECKED_LIMIT)["drives"].clone()
        };
        Care {
            folder: Folder::here(),
            results: Results::here(),
            checked,
        }
    }
    /// How long the reading `old` holds: less for a drive that just called itself failing,
    /// and no longer once its test ended or its cable was checked.
    pub fn holds_for(&self, old: &Value, interval: f64) -> f64 {
        let id = text(&old["id"]);
        let asked_at = old["checked_at"].as_f64().unwrap_or(0.0);
        let cable = self.checked[id].as_f64().unwrap_or(0.0);
        if cable.max(self.results.changed_at(id)) > asked_at {
            0.0
        } else if old["ask_again"] == true {
            interval.min(drive_history::ASK_AGAIN)
        } else {
            interval
        }
    }
    /// The row `r` of one answer (drive_health.rs smart_summary) judged by the drive's
    /// history, once there is one. A drive that does not answer now keeps what is known.
    pub fn judge(&self, r: &mut Value, answer: &Answer, now: f64) {
        let read = reading(answer.said);
        let Some(id) = answer.drive["id"].as_str().filter(|id| is_drive_id(id)) else {
            if read.is_some() {
                r["no_history"] = json!("no_identity");
            }
            return;
        };
        if answer.twin {
            r["no_history"] = json!("twins");
            return;
        }
        let mut h = self.folder.read(id);
        if let Some(read) = &read {
            if drive_history::note(&mut h, read, now) {
                let (status, code) = plain_finding(answer.said, answer.code);
                h["plain"] = json!({"status": status, "code": code, "wear": r["wear_percent"]});
                h["by_id"] = answer.drive["by_id"].clone();
            }
        } else if !h["at"].is_number() {
            return;
        }
        if let Some(at) = self.checked[id].as_f64() {
            drive_history::cable_checked(&mut h, at);
        }
        drive_history::judge(&mut h, &self.results.tests(id), now);
        if let Err(why) = self.folder.write(id, &h, now) {
            eprintln!("A drive's health could not be noted: {why}");
        }
        fill(r, &h, id, now);
    }
    /// `r` with how the drive's test of itself is now.
    pub fn with_test(&self, mut r: Value, now: f64) -> Value {
        let id = text(&r["id"]).to_string();
        if let (false, Some(at)) = (id.is_empty(), DateTime::from_timestamp(now as i64, 0)) {
            r["self_test"] = self.results.shown(&id, at.with_timezone(&Local));
        }
        r
    }
}
/// The row with what the history says of the drive.
fn fill(r: &mut Value, h: &Value, id: &str, now: f64) {
    let asleep = r["reason_code"] == "asleep";
    let answered = r["status"] != "unknown";
    let level = text(&h["level"]);
    if level != FINE {
        r["status"] = json!(if level == REPLACE { "fail" } else { "warning" });
        smart_said(r, text(&h["code"]));
    } else if answered || asleep {
        r["status"] = h["plain"]["status"].clone();
        smart_said(r, text(&h["plain"]["code"]));
    }
    if r["wear_percent"].is_null() {
        r["wear_percent"] = h["plain"]["wear"].clone();
    }
    r["id"] = json!(id);
    r["asleep"] = json!(asleep);
    r["level"] = json!(level);
    r["found"] = h["found"].clone();
    r["cable"] = json!(drive_history::cable_errors(h, now));
    r["ask_again"] = json!(drive_history::to_ask_again(h));
    r["details"] = drive_history::details(h);
    r["read_at"] = h["at"].clone();
    r["new_history"] = json!(drive_history::is_new(h, now));
}

/// The fields of a judged row that are shown with it, kept from one collection to the next.
pub const SHOWN: [&str; 9] = [
    "id",
    "asleep",
    "level",
    "found",
    "cable",
    "details",
    "no_history",
    "read_at",
    "new_history",
];

#[cfg(test)]
mod tests {
    use super::*;
    use crate::drive_health::smart_summary;
    use std::path::PathBuf;

    const NOW: f64 = 1_800_000_000.0;
    const HALF_HOUR: f64 = 1800.0;
    const ID: &str = "0123456789abcdef";

    fn care(name: &str) -> (Care, PathBuf) {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-care-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&folder);
        let care = Care {
            folder: Folder(folder.clone()),
            results: Results::here(),
            checked: Value::Null,
        };
        (care, folder)
    }
    fn hdd(unreadable: u64, cable: u64) -> Value {
        json!({"smartctl": {"exit_status": 0}, "smart_status": {"passed": true}, "ata_smart_attributes": {"table": [
            {"id": 197, "name": "Current_Pending_Sector", "raw": {"value": unreadable}},
            {"id": 199, "name": "UDMA_CRC_Error_Count", "raw": {"value": cable}}]}})
    }
    fn judged(care: &Care, said: &Value, code: i32, now: f64) -> Value {
        let mut r = smart_summary(said, code, false);
        let drive = json!({"id": ID, "by_id": "ata-X"});
        let answer = Answer {
            said,
            code,
            drive: &drive,
            twin: false,
        };
        care.judge(&mut r, &answer, now);
        r
    }

    #[test]
    fn a_sleeping_drive_keeps_what_is_known_of_it() {
        let (care, folder) = care("asleep");
        let asleep = json!({"smartctl": {"exit_status": 3}});
        // Nothing is known yet: not healthy, and not failing.
        let r = judged(&care, &asleep, 3, NOW);
        assert_eq!(
            (&r["status"], &r["reason_code"]),
            (&json!("unknown"), &json!("asleep"))
        );
        judged(&care, &hdd(0, 0), 0, NOW);
        let r = judged(&care, &asleep, 3, NOW + HALF_HOUR);
        assert_eq!((&r["status"], &r["asleep"]), (&json!("pass"), &json!(true)));
        assert_eq!(r["read_at"], NOW);
        // An answer that cannot be read is "could not check", never healthy.
        let r = judged(&care, &Value::Null, -1, NOW + HALF_HOUR);
        assert_eq!(
            (&r["status"], &r["reason_code"]),
            (&json!("unknown"), &json!("unread"))
        );
        std::fs::remove_dir_all(folder).unwrap();
    }
    #[test]
    fn a_warning_stays_while_the_drive_does_not_answer() {
        let (care, folder) = care("stays");
        for at in [0.0, HALF_HOUR, 90_000.0] {
            judged(&care, &hdd(3, 0), 0, NOW + at);
        }
        for (said, code) in [(json!({"smartctl": {}}), 3), (Value::Null, -1)] {
            let r = judged(&care, &said, code, NOW + 95_000.0);
            assert_eq!(
                (&r["status"], &r["level"]),
                (&json!("warning"), &json!("watch"))
            );
            assert_eq!(
                (&r["reason_code"], &r["found"]),
                (&json!("few_unreadable"), &json!(3))
            );
        }
        std::fs::remove_dir_all(folder).unwrap();
    }
    #[test]
    fn a_reading_is_asked_again_when_something_happened_since() {
        let (mut care, _) = care("again");
        let old = json!({"id": ID, "checked_at": NOW, "ask_again": false});
        assert_eq!(care.holds_for(&old, HALF_HOUR), HALF_HOUR);
        let failing = json!({"id": ID, "checked_at": NOW, "ask_again": true});
        assert_eq!(
            care.holds_for(&failing, HALF_HOUR),
            drive_history::ASK_AGAIN
        );
        care.checked = json!({ ID: NOW + 5.0 });
        assert_eq!(care.holds_for(&old, HALF_HOUR), 0.0);
    }
    #[test]
    fn a_drive_that_cannot_be_told_apart_has_no_history() {
        let (care, folder) = care("twins");
        let said = hdd(0, 0);
        for (drive, twin, why) in [
            (json!({"id": ID}), true, "twins"),
            (Value::Null, false, "no_identity"),
        ] {
            let mut r = smart_summary(&said, 0, false);
            let answer = Answer {
                said: &said,
                code: 0,
                drive: &drive,
                twin,
            };
            care.judge(&mut r, &answer, NOW);
            assert_eq!(r["no_history"], why);
            assert!(r["id"].is_null());
        }
        assert!(!folder.exists());
    }
}
