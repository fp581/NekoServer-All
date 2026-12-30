//! What a person is told about a drive's health: the alerts, and the phone's lines.
//!
//! Two problems ask for two different first steps. Errors on the way to the drive ask for a
//! look at its cable, and damage in the drive asks for a new drive.
use crate::{
    drive_health::finding_words,
    drive_history::FINE,
    known_drives::text,
    words::{counted, filled, listed, Forms, Given, How, Technical},
};
use serde_json::{json, Value};

const MOVE_ON: &str = "It may stop working at any time, and what is on it with it. Check that the Backups page shows recent completed backups. Then move its files to a new drive while it still works: connect the new drive and, in the NekoServer folder, run sudo python3 migrate.py list. STORAGE.md explains how, under \"Moving to a bigger drive\".";
const MOVE_LINUX: &str = "It may stop working at any time. Your apps and files are on the other drives. Check that the Backups page shows recent completed backups, and move Linux to a new drive soon. RECOVERY.md explains how, under \"Replace the OS and reattach the existing store\".";
const MOVE_ALL: &str = "It may stop working at any time, and Linux and what is on it with it. Check that the Backups page shows recent completed backups, and move to a new drive soon. RECOVERY.md explains how.";
const PLAN: &str = "It still works, but plan to replace it, and keep the backups running. To move its files to a new drive, run this command in the NekoServer folder: sudo python3 migrate.py. STORAGE.md explains how, under \"Moving to a bigger drive\".";
const PLAN_SYSTEM: &str = "It still works, but plan to replace it, and keep the backups running.";
const FAILING: &str = "{found}. The drive itself is failing, so a new cable does not help. {what} Until then, avoid big copies to this drive.";
const WATCHED: &str = "{found} The drive still works. Check that the Backups page shows recent completed backups, and have a new drive ready. NekoServer keeps watching this drive and tells you if it gets worse.";
const WORN: &str = "It has used {percent}% of the writing it was made for. {what}";

const FEW_UNREADABLE: Forms = Forms::new(
    "{count} place on it could not be read.",
    "{count} places on it could not be read.",
);
const LOST_DATA: Forms = Forms::new(
    "{count} time in the last 30 days it could not give back its data.",
    "{count} times in the last 30 days it could not give back its data.",
);
const REPLACED_SOME: Forms = Forms::new(
    "It replaced {count} worn place with a spare one in the last 30 days.",
    "It replaced {count} worn places with spare ones in the last 30 days.",
);
const REPLACED_BEFORE: Forms = Forms::new(
    "It had already replaced {count} worn place with a spare one when NekoServer first looked.",
    "It had already replaced {count} worn places with spare ones when NekoServer first looked.",
);
const TEST_FAILED: &str = "Its test of itself found a part that does not work as it should. NekoServer has that part tested again on another night.";
const CABLE: Forms = Forms::new(
    "The connection between your server and this drive made {count} error in the last 7 days. The drive itself shows no sign of failing. Data is sent again after such an error, so nothing is known to be lost. Switch your server off, then unplug the drive's data cable at both ends and push it in firmly again, or use another cable. Switch your server on and press \"I checked the cable\".",
    "The connection between your server and this drive made {count} errors in the last 7 days. The drive itself shows no sign of failing. Data is sent again after such an error, so nothing is known to be lost. Switch your server off, then unplug the drive's data cable at both ends and push it in firmly again, or use another cable. Switch your server on and press \"I checked the cable\".",
);
const SAME_DRIVE: &str = "{drives} are the same drive. {said}";
const MEMBER_WATCHED: &str = "This drive in the mirror shows a sign of damage: {drive}. {found}. The mirror still has all its copies. Have a new drive ready. NekoServer keeps watching this drive and tells you if it gets worse.";
const MEMBER_CABLE: &str = "The drive is {drive}. {said}";

/// The findings that speak of an SSD's wear, which is age and not damage.
const WORN_CODES: [&str; 2] = ["nvme_worn", "ssd_worn"];
/// The findings that speak of data the drive could not read.
const READING_CODES: [&str; 2] = ["few_unreadable", "lost_data"];
/// The findings that speak of worn places replaced.
const REPLACING_CODES: [&str; 2] = ["replaced_some", "replaced_before"];

/// One alert about a drive: its kind ("smart", "cable"), whether it is urgent, its title and
/// what it says.
#[derive(Debug, PartialEq)]
pub struct Said {
    pub kind: &'static str,
    pub urgent: bool,
    pub title: String,
    pub detail: String,
}

/// A drive as a sentence names it ("the Media drive"), or begins with it ("The Media drive").
/// One with two roles is named by both.
fn named(row: &Value, begins: bool) -> String {
    let the = |drive: &Value, sentence: &str| {
        let name = text(&drive["name"]);
        if crate::drives::extra(text(&drive["id"])) {
            name.to_string()
        } else {
            filled(sentence, &[("name", &Given(name))])
        }
    };
    let own = the(row, if begins { "The {name}" } else { "the {name}" });
    let others = row["smart"]["also"].as_array().into_iter().flatten();
    let names = std::iter::once(own).chain(others.map(|other| the(other, "the {name}")));
    listed(names, How::And)
}
/// What is under a drive's row that decides what to do: Linux, the files, or both.
fn holds(row: &Value) -> (bool, bool) {
    let shared = row["smart"]["also"].is_array();
    let system = row["id"] == "os";
    (system, shared || !system)
}
fn advice(row: &Value, failing: bool) -> &'static str {
    match (holds(row), failing) {
        ((true, true), true) => MOVE_ALL,
        ((true, false), true) => MOVE_LINUX,
        ((false, _), true) => MOVE_ON,
        ((true, _), false) => PLAN_SYSTEM,
        ((false, _), false) => PLAN,
    }
}

/// The alerts about the drive of this row (collect.rs storage), its heat left out. None for
/// one that another row's alert already speaks of (`say_once`).
pub fn alerts(row: &Value) -> Vec<Said> {
    let smart = &row["smart"];
    // A mirror speaks of damage in its drives and of their cables, not of their age.
    let of_mirror = smart["in_mirror"].is_string();
    if smart["said_by"].is_string() || (of_mirror && smart["level"] != FINE) {
        return vec![];
    }
    let mut said: Vec<Said> = health(row).into_iter().collect();
    let errors = smart["cable"].as_u64().filter(|_| !of_mirror);
    said.extend(errors.map(|errors| Said {
        kind: "cable",
        urgent: false,
        title: filled(
            "Check the cable of {drive}",
            &[("drive", &named(row, false))],
        ),
        detail: counted(errors, &CABLE, &[]),
    }));
    if smart["also"].is_array() {
        let drives = named(row, true);
        for alert in &mut said {
            alert.detail = filled(SAME_DRIVE, &[("drives", &drives), ("said", &alert.detail)]);
        }
    }
    said
}
fn health(row: &Value) -> Option<Said> {
    let smart = &row["smart"];
    let failing = match text(&smart["status"]) {
        "fail" => true,
        "warning" => false,
        _ => return None,
    };
    // A reading kept by 2.0.0-rc.13 or earlier has no code, only its words.
    let code = crate::drive_health::smart_code(smart).unwrap_or("");
    Some(Said {
        kind: "smart",
        urgent: failing,
        title: title(row, code, failing),
        detail: detail(row, code, failing),
    })
}
fn title(row: &Value, code: &str, failing: bool) -> String {
    let sentence = if failing {
        return filled("Replace {drive}", &[("drive", &named(row, false))]);
    } else if WORN_CODES.contains(&code) {
        "{drive} is worn"
    } else if READING_CODES.contains(&code) {
        "{drive} has trouble reading a few places"
    } else if REPLACING_CODES.contains(&code) {
        "{drive} shows signs of wear"
    } else if code == "test_failed" {
        "{drive} did not pass its self-test"
    } else {
        "{drive} may fail"
    };
    filled(sentence, &[("drive", &named(row, true))])
}
fn detail(row: &Value, code: &str, failing: bool) -> String {
    let what = advice(row, failing);
    let words = match finding_words(code) {
        "" => "Its own health check (SMART) reports errors",
        words => words,
    };
    if failing {
        return filled(FAILING, &[("found", &words), ("what", &what)]);
    }
    let found = row["smart"]["found"].as_u64();
    let watched = |found: String| filled(WATCHED, &[("found", &found)]);
    match (code, found) {
        ("few_unreadable", Some(n)) => watched(counted(n, &FEW_UNREADABLE, &[])),
        ("lost_data", Some(n)) => watched(counted(n, &LOST_DATA, &[])),
        ("replaced_some", Some(n)) => watched(counted(n, &REPLACED_SOME, &[])),
        ("replaced_before", Some(n)) => watched(counted(n, &REPLACED_BEFORE, &[])),
        ("test_failed", _) => watched(TEST_FAILED.into()),
        ("nvme_worn" | "ssd_worn", _) => match row["smart"]["wear_percent"].as_f64() {
            Some(percent) => filled(WORN, &[("percent", &percent), ("what", &what)]),
            None => filled("{found}. {what}", &[("found", &words), ("what", &what)]),
        },
        _ => filled("{found}. {what}", &[("found", &words), ("what", &what)]),
    }
}

/// One alert for one drive: a drive with two roles is spoken of by its first row, which then
/// names both ("also"), and one that is part of a mirror by the mirror's own alert.
pub fn say_once(rows: &mut Value, arrays: &Value) {
    let Some(rows) = rows.as_array_mut() else {
        return;
    };
    for at in 0..rows.len() {
        let id = rows[at]["smart"]["id"].clone();
        if !id.is_string() {
            continue;
        }
        if let Some(mirror) = mirror_with(arrays, &id) {
            rows[at]["smart"]["in_mirror"] = mirror;
            continue;
        }
        let first = rows[..at].iter().position(|row| row["smart"]["id"] == id);
        if let Some(first) = first {
            let other = json!({"id": rows[at]["id"], "name": rows[at]["name"]});
            rows[at]["smart"]["said_by"] = rows[first]["id"].clone();
            let also = &mut rows[first]["smart"]["also"];
            let mut others = also.as_array().cloned().unwrap_or_default();
            others.push(other);
            *also = json!(others);
        }
    }
}
/// The mirror (two drives or more) that has this drive in it.
fn mirror_with(arrays: &Value, id: &Value) -> Option<Value> {
    let members = |array: &Value| array["members"].as_array().cloned().unwrap_or_default();
    let mut mirrors = arrays.as_array()?.iter();
    mirrors
        .find(|array| {
            let members = members(array);
            members.len() > 1 && members.iter().any(|member| member["smart"]["id"] == *id)
        })
        .map(|array| array["id"].clone())
}
/// What a mirror's row says while one of its drives shows a sign of damage.
pub fn member_watched(drive: &str, health: &Value) -> String {
    filled(
        MEMBER_WATCHED,
        &[
            ("drive", &Technical(drive)),
            ("found", &text(&health["reason"])),
        ],
    )
}
/// The alerts about the cables of the drives in this mirror: each drive's id, and what it says.
pub fn member_cables(array: &Value) -> Vec<(String, String)> {
    let members = array["members"].as_array().into_iter().flatten();
    members
        .filter_map(|member| {
            let smart = &member["smart"];
            let said = counted(smart["cable"].as_u64()?, &CABLE, &[]);
            let drive = Technical(text(&smart["drive"]));
            let detail = filled(MEMBER_CABLE, &[("drive", &drive), ("said", &said)]);
            Some((text(&smart["id"]).to_string(), detail))
        })
        .collect()
}
pub const MEMBER_CABLE_TITLE: &str = "Check the cable of a drive in your mirror";

/// The phone's line for the alert `id` about a drive's health, by what was found.
pub fn phone_line(s: &Value, id: &str) -> Option<String> {
    let key = id.strip_prefix("smart:")?;
    let mut rows = s["storage"].as_array()?.iter();
    let row = rows.find(|row| row["id"] == key)?;
    let code = text(&row["smart"]["reason_code"]);
    let sentence = if row["smart"]["status"] == "fail" {
        "Replace your {drive}: it is failing."
    } else if WORN_CODES.contains(&code) {
        "Your {drive} is worn. Plan to replace it."
    } else if READING_CODES.contains(&code) {
        "{drive}: a few places can't be read."
    } else {
        "{drive} may fail."
    };
    // An Extra drive's card also says what is on it, which stays out of a phone alert.
    let drive = match crate::drives::extra(key) {
        true => filled("Extra drive {key}", &[("key", &key)]),
        false => text(&row["name"]).to_string(),
    };
    Some(filled(sentence, &[("drive", &drive)]))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(id: &str, name: &str, smart: Value) -> Value {
        json!({"id": id, "name": name, "status": "mounted", "smart": smart})
    }
    fn media(smart: Value) -> Value {
        row("media_hdd", "Media drive", smart)
    }
    fn only(row: &Value) -> Said {
        let mut said = alerts(row);
        assert_eq!(said.len(), 1, "{said:?}");
        said.remove(0)
    }

    #[test]
    fn a_failing_drive_asks_for_a_new_one() {
        let failing = media(json!({"status": "fail", "reason_code": "test_failed_again"}));
        let said = only(&failing);
        assert_eq!((said.kind, said.urgent), ("smart", true));
        assert_eq!(said.title, "Replace the Media drive");
        for words in [
            "It did not pass its self-test, twice. The drive itself is failing, so a new cable does not help.",
            "may stop working at any time",
            "Backups",
            "migrate.py list",
            "avoid big copies",
        ] {
            assert!(said.detail.contains(words), "{}", said.detail);
        }
        // The system drive is not moved with migrate.py: Linux is put on a new drive.
        let system = only(&row(
            "os",
            "System drive",
            json!({"status": "fail", "reason_code": "failed"}),
        ));
        assert!(
            system.detail.contains("Replace the OS"),
            "{}",
            system.detail
        );
        assert!(!system.detail.contains("migrate.py"), "{}", system.detail);
    }
    #[test]
    fn each_sign_to_watch_says_what_was_counted() {
        let watched = |code: &str, found: u64| {
            only(&media(
                json!({"status": "warning", "reason_code": code, "found": found}),
            ))
        };
        let few = watched("few_unreadable", 3);
        assert_eq!(
            few.title,
            "The Media drive has trouble reading a few places"
        );
        assert!(few
            .detail
            .starts_with("3 places on it could not be read. The drive still works."));
        assert!(watched("few_unreadable", 1)
            .detail
            .starts_with("1 place on it"));
        assert!(watched("lost_data", 2)
            .detail
            .starts_with("2 times in the last 30 days"));
        let wear = watched("replaced_some", 1);
        assert_eq!(wear.title, "The Media drive shows signs of wear");
        assert!(wear
            .detail
            .starts_with("It replaced 1 worn place with a spare one"));
        assert_eq!(
            watched("test_failed", 0).title,
            "The Media drive did not pass its self-test"
        );
        let worn = only(&media(
            json!({"status": "warning", "reason_code": "ssd_worn", "wear_percent": 94}),
        ));
        assert_eq!(worn.title, "The Media drive is worn");
        assert!(worn
            .detail
            .starts_with("It has used 94% of the writing it was made for."));
    }
    #[test]
    fn cable_errors_ask_for_the_cable() {
        let said = only(&row(
            "d3",
            "Extra drive d3 (Films)",
            json!({"status": "pass", "reason_code": "passed", "cable": 214}),
        ));
        assert_eq!((said.kind, said.urgent), ("cable", false));
        assert_eq!(said.title, "Check the cable of Extra drive d3 (Films)");
        assert!(said.detail.contains("made 214 errors in the last 7 days"));
        assert!(said
            .detail
            .contains("The drive itself shows no sign of failing."));
    }
    #[test]
    fn one_drive_gives_one_alert() {
        let failing = json!({"status": "fail", "reason_code": "failed", "id": "a"});
        let mut rows = json!([
            row("os", "System drive", failing.clone()),
            row("data_ssd", "Apps drive", failing.clone()),
            media(json!({"status": "pass", "id": "b"})),
        ]);
        say_once(&mut rows, &json!([]));
        let said = only(&rows[0]);
        assert_eq!(said.title, "Replace the System drive and the Apps drive");
        assert!(said
            .detail
            .starts_with("The System drive and the Apps drive are the same drive."));
        assert!(alerts(&rows[1]).is_empty() && alerts(&rows[2]).is_empty());
        // In a mirror, the mirror's own alert names the drive.
        let mut rows = json!([media(failing)]);
        let mirror = json!([{"id": "btrfs-x", "members": [
            {"smart": {"id": "a"}}, {"smart": {"id": "b"}}]}]);
        say_once(&mut rows, &mirror);
        assert!(alerts(&rows[0]).is_empty());
        // Age is no damage, so the mirror says nothing of it.
        rows[0]["smart"]["status"] = json!("warning");
        rows[0]["smart"]["reason_code"] = json!("ssd_worn");
        rows[0]["smart"]["level"] = json!(FINE);
        assert_eq!(only(&rows[0]).title, "The Media drive is worn");
    }
    #[test]
    fn the_phone_says_what_the_alert_does() {
        let line = |id: &str, smart: Value| {
            let name = if id == "d3" {
                "Extra drive d3 (Amy's films)"
            } else {
                "Media drive"
            };
            phone_line(
                &json!({"storage": [row(id, name, smart)]}),
                &format!("smart:{id}"),
            )
        };
        assert_eq!(
            line("media_hdd", json!({"status": "fail"})).unwrap(),
            "Replace your Media drive: it is failing."
        );
        assert_eq!(
            line(
                "d3",
                json!({"status": "warning", "reason_code": "few_unreadable"})
            )
            .unwrap(),
            "Extra drive d3: a few places can't be read."
        );
        assert_eq!(
            line(
                "media_hdd",
                json!({"status": "warning", "reason_code": "nvme_worn"})
            )
            .unwrap(),
            "Your Media drive is worn. Plan to replace it."
        );
        assert_eq!(
            line(
                "media_hdd",
                json!({"status": "warning", "reason_code": "replaced_some"})
            )
            .unwrap(),
            "Media drive may fail."
        );
        assert_eq!(phone_line(&json!({"storage": []}), "smart:media_hdd"), None);
    }
}
