//! The files that come back after their drive was lost: one line per kind (shared.json
//! "restoring", which lost_files.py writes and neko_common.restoring_state reads the same
//! way). Until a kind is back, its app is not missing by mistake, and a backup that keeps only
//! its newest runs must not save a folder without its files.
use crate::common::{self, SHARED};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

const READ_LIMIT: usize = 1_000_000;
/// A line's states that say the files are not in their place yet.
const NOT_BACK: [&str; 3] = ["waiting", "copying", "failed"];
/// Back, with the app told.
const BACK: &str = "done";

fn file() -> PathBuf {
    let facts = &SHARED["storage_jobs"];
    let fact = |key: &str| facts[key].as_str().unwrap_or_default();
    Path::new(fact("state")).join(fact("restoring"))
}
/// The list in `path`: null without one, and `{"unreadable": true}` for one that is there and
/// cannot be read, which counts as "nothing is back yet".
fn list_in(path: &Path) -> Value {
    if std::fs::symlink_metadata(path).is_err() {
        return Value::Null;
    }
    let found = common::json(path, READ_LIMIT);
    if found["format"] == SHARED["storage_jobs"]["restoring_format"] && found["lines"].is_array() {
        found
    } else {
        json!({"unreadable": true})
    }
}
fn lines(list: &Value) -> impl Iterator<Item = &Value> {
    list["lines"].as_array().into_iter().flatten()
}
fn not_back(line: &Value) -> bool {
    line["state"]
        .as_str()
        .is_some_and(|s| NOT_BACK.contains(&s))
}

/// Whether a lost drive's files are still to come back, of any kind.
pub fn any_awaited() -> bool {
    any_awaited_in(&list_in(&file()))
}
fn any_awaited_in(list: &Value) -> bool {
    list["unreadable"] == true || lines(list).any(not_back)
}
/// Whether the app of `kind` waits: until its files are back and it was told so.
pub fn app_waits(list: &Value, kind: &str) -> bool {
    lines(list).any(|line| line["kind"] == kind && line["state"] != BACK)
}
/// The kinds whose restore stopped and waits for the person, by name.
pub fn stopped(list: &Value) -> Vec<String> {
    lines(list)
        .filter(|line| line["state"] == "failed")
        .filter_map(|line| line["kind"].as_str())
        .map(crate::storage::kind_name)
        .collect()
}
/// /api/status "restoring": the list without the names of the files that did not come back,
/// which are the person's own (Storage::state gives them, behind the PIN).
pub fn shown() -> Value {
    without_names(list_in(&file()))
}
fn without_names(mut list: Value) -> Value {
    let Some(rows) = list["lines"].as_array_mut() else {
        return list;
    };
    for line in rows {
        let names = line["not_restored"].as_array().map_or(0, Vec::len);
        line["left_out"] = json!(names);
        line["words"] = json!(crate::storage::kind_name(
            line["kind"].as_str().unwrap_or_default()
        ));
        if let Some(fields) = line.as_object_mut() {
            fields.remove("not_restored");
        }
    }
    list
}
/// The names of the files that did not come back, by kind.
pub fn names_left_out() -> Value {
    let list = list_in(&file());
    let named = lines(&list).filter_map(|line| {
        let names = line["not_restored"].as_array().filter(|n| !n.is_empty())?;
        Some((line["kind"].as_str()?.to_string(), json!(names)))
    });
    Value::Object(named.collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn list(lines: Value) -> Value {
        json!({"format": SHARED["storage_jobs"]["restoring_format"], "lines": lines})
    }

    #[test]
    fn files_are_awaited_until_they_are_in_their_place() {
        for state in NOT_BACK {
            assert!(
                any_awaited_in(&list(json!([{"kind": "photos", "state": state}]))),
                "{state}"
            );
        }
        for state in ["placed", BACK] {
            assert!(
                !any_awaited_in(&list(json!([{"kind": "photos", "state": state}]))),
                "{state}"
            );
        }
        assert!(!any_awaited_in(&Value::Null));
    }
    #[test]
    fn an_app_waits_until_it_was_told_that_its_files_are_back() {
        let list = list(
            json!([{"kind": "photos", "state": "placed"}, {"kind": "cloud", "state": "done"}]),
        );
        assert!(app_waits(&list, "photos"));
        assert!(!app_waits(&list, "cloud"));
        assert!(!app_waits(&list, "music"));
        assert!(!app_waits(&Value::Null, "photos"));
    }
    #[test]
    fn a_restore_that_stopped_is_named() {
        let list = list(
            json!([{"kind": "photos", "state": "failed"}, {"kind": "cloud", "state": "copying"}]),
        );
        assert_eq!(stopped(&list), ["Photos"]);
        assert!(stopped(&Value::Null).is_empty());
    }
    #[test]
    fn a_list_that_cannot_be_read_counts_as_not_back() {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-restoring-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let path = folder.join("restoring.json");
        assert_eq!(list_in(&path), Value::Null);
        for damaged in [
            "{\"format\": ",
            "{}",
            "{\"format\": \"neko-restoring-v1\", \"lines\": 5}",
        ] {
            std::fs::write(&path, damaged).unwrap();
            assert!(any_awaited_in(&list_in(&path)), "{damaged}");
        }
        let whole = list(json!([]));
        common::atomic_json(&path, &whole).unwrap();
        assert_eq!(list_in(&path), whole);
        std::fs::remove_dir_all(&folder).unwrap();
    }
    #[test]
    fn the_status_counts_the_files_left_out_and_never_names_them() {
        let list = list(
            json!([{"kind": "cloud", "state": "done", "not_restored": ["amy/files/diary.txt"]}]),
        );
        let shown = without_names(list);
        assert_eq!(shown["lines"][0]["left_out"], 1);
        assert_eq!(shown["lines"][0]["words"], "Nextcloud files");
        assert!(!shown.to_string().contains("diary"));
    }
}
