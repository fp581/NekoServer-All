//! What each person chose for the dashboard's look (the Themes page): the theme, light or
//! dark, the text size and the cat's motion, kept on the server so that it follows the
//! person to every device they open the dashboard on, not kept in each browser alone.
//!
//! A person is who Tailscale says is asking (the login Tailscale Serve names), or "this
//! server" for the browser on the server's own desktop. Someone on the home network has no
//! name here: their choice stays in their browser, and the page says so.
//!
//! One small file for each person, named after a hash of who they are (a login is never
//! a file name), in the dashboard's own state folder. Only the choices the page offers are
//! kept: anything else in a request is refused.
use crate::common;
use serde_json::{json, Value};
use std::path::Path;

/// People remembered at most; past it nobody new is added (a tailnet has few).
pub const MOST: usize = 500;
const FORMAT: &str = "neko-preferences-v1";
/// The choices that are one of a few words, each with what it may be. ("look", the theme
/// itself, is checked by theme_name.)
const CHOICES: [(&str, &[&str]); 3] = [
    ("theme", &["light", "dark", "system"]),
    ("size", &["normal", "large", "tv"]),
    ("motion", &["system", "on", "off"]),
];

/// A theme's name is no longer than this.
const NAME_MOST: usize = 32;

/// A theme ("look") is named by letters, digits and "-" (the page knows which exist; a
/// saved one the page does not have falls back there).
fn theme_name(name: &str) -> bool {
    (1..=NAME_MOST).contains(&name.len())
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

/// The key the choices of the server's own browser are kept under. A format: their file
/// is named after it.
const ON_SERVER: &str = "local";

/// (the key the choices are kept under, the name the page shows) of who is asking; None
/// for someone with no name here (the home network).
pub fn who(login: Option<&str>, local: bool) -> Option<(String, String)> {
    match (login, local) {
        (Some(login), _) => Some((format!("login:{login}"), login.to_string())),
        (None, true) => Some((ON_SERVER.to_string(), "this server".to_string())),
        (None, false) => None,
    }
}

/// The choices of a request, when every one is a choice the page offers; None otherwise.
pub fn checked(asked: &Value) -> Option<Value> {
    let asked = asked.as_object()?;
    let mut kept = serde_json::Map::new();
    for (key, value) in asked {
        let value = value.as_str()?;
        let known = match key.as_str() {
            "look" => theme_name(value),
            other => CHOICES
                .iter()
                .any(|(name, values)| *name == other && values.contains(&value)),
        };
        if !known {
            return None;
        }
        kept.insert(key.clone(), json!(value));
    }
    (!kept.is_empty()).then_some(Value::Object(kept))
}

fn file(folder: &Path, key: &str) -> std::path::PathBuf {
    folder.join(format!("{}.json", common::sha(key.as_bytes())))
}

/// What a person chose before, or null.
pub fn read(folder: &Path, key: &str) -> Value {
    let found = common::json(&file(folder, key), 4096);
    if found["format"] == FORMAT && found["who"] == key {
        checked(&found["choices"]).unwrap_or(Value::Null)
    } else {
        Value::Null
    }
}

/// A person's choices kept. Err when they are not choices, the folder is full of other
/// people, or the file could not be written.
pub fn save(folder: &Path, key: &str, asked: &Value) -> std::result::Result<Value, &'static str> {
    let asked = checked(asked).ok_or("E42")?;
    // Only what was sent changes: a device that switches to light keeps the theme chosen on
    // another one.
    let mut choices = match read(folder, key) {
        Value::Object(kept) => kept,
        _ => serde_json::Map::new(),
    };
    for (name, value) in asked.as_object().into_iter().flatten() {
        choices.insert(name.clone(), value.clone());
    }
    let choices = Value::Object(choices);
    let path = file(folder, key);
    if !path.exists() {
        let people = std::fs::read_dir(folder).map(Iterator::count).unwrap_or(0);
        if people >= MOST {
            return Err("E42");
        }
    }
    common::atomic_json(
        &path,
        &json!({"format": FORMAT, "who": key, "choices": choices}),
    )
    .map_err(|_| "E40")?;
    Ok(choices)
}

/// GET or POST /api/preferences, answered: {"ok", "who": the name shown or null, "local":
/// whether the browser is on the server itself (the page words it; `who` is only shown),
/// "kept": whether choices can be kept here for them, "preferences": theirs or null}.
pub fn answer(
    folder: Option<&Path>,
    login: Option<&str>,
    local: bool,
    post: bool,
    body: &[u8],
) -> std::result::Result<(u16, Vec<u8>), &'static str> {
    let person = who(login, local);
    let on_server = person.as_ref().is_some_and(|(key, _)| key == ON_SERVER);
    let kept = folder.is_some() && person.is_some();
    let mut preferences = Value::Null;
    if let (Some(folder), Some((key, _))) = (folder, &person) {
        preferences = if post {
            let asked: Value = serde_json::from_slice(body).map_err(|_| "E42")?;
            save(folder, key, &asked)?
        } else {
            read(folder, key)
        };
    } else if post {
        // Nobody to keep it for: the page keeps it in the browser, and is told so.
        serde_json::from_slice::<Value>(body)
            .ok()
            .and_then(|asked| checked(&asked))
            .ok_or("E42")?;
    }
    let said = json!({
        "ok": true,
        "who": person.map(|(_, name)| name),
        "local": on_server,
        "kept": kept,
        "preferences": preferences,
    });
    Ok((200, serde_json::to_vec(&said).map_err(|_| "E40")?))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn folder(name: &str) -> std::path::PathBuf {
        let path =
            crate::testkit::temp_dir().join(format!("neko-prefs-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&path);
        std::fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn only_the_choices_the_page_offers_are_kept() {
        let good = json!({"look": "professional", "theme": "light", "size": "tv", "motion": "off"});
        assert_eq!(checked(&good), Some(good.clone()));
        assert_eq!(
            checked(&json!({"theme": "dark"})),
            Some(json!({"theme": "dark"}))
        );
        for bad in [
            json!({}),
            json!([]),
            json!({"theme": "blue"}),
            json!({"look": "../etc"}),
            json!({"look": ""}),
            json!({"look": "x".repeat(33)}),
            json!({"theme": 1}),
            json!({"theme": "dark", "other": "x"}),
        ] {
            assert_eq!(checked(&bad), None, "{bad}");
        }
    }

    #[test]
    fn each_person_has_their_own_and_the_home_network_has_none() {
        let dir = folder("people");
        let amy = who(Some("amy@example.com"), false).unwrap();
        let server = who(None, true).unwrap();
        assert_eq!(amy.1, "amy@example.com");
        assert_eq!(server.1, "this server");
        assert_eq!(who(None, false), None);
        assert_eq!(read(&dir, &amy.0), Value::Null);
        save(&dir, &amy.0, &json!({"look": "neko", "theme": "light"})).unwrap();
        save(&dir, &server.0, &json!({"look": "professional"})).unwrap();
        assert_eq!(
            read(&dir, &amy.0),
            json!({"look": "neko", "theme": "light"})
        );
        assert_eq!(read(&dir, &server.0), json!({"look": "professional"}));
        // A login is never a file name.
        for entry in std::fs::read_dir(&dir).unwrap() {
            let name = entry.unwrap().file_name().into_string().unwrap();
            assert!(
                name.len() == 69 && name.ends_with(".json") && !name.contains('@'),
                "{name}"
            );
        }
        assert_eq!(save(&dir, &amy.0, &json!({"theme": "pink"})), Err("E42"));
        assert_eq!(
            read(&dir, &amy.0),
            json!({"look": "neko", "theme": "light"})
        );
        // One choice sent changes that one: the rest is kept as it was.
        assert_eq!(
            save(&dir, &amy.0, &json!({"theme": "dark"})),
            Ok(json!({"look": "neko", "theme": "dark"}))
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_answer_says_who_and_whether_it_is_kept() {
        let dir = folder("answer");
        let said = |r: std::result::Result<(u16, Vec<u8>), &'static str>| -> Value {
            serde_json::from_slice(&r.unwrap().1).unwrap()
        };
        let first = said(answer(Some(&dir), Some("amy@x"), false, false, b""));
        assert_eq!(
            first,
            json!({"ok": true, "who": "amy@x", "local": false, "kept": true, "preferences": null})
        );
        // The server's own browser is said by a flag, not by the name shown.
        let own = said(answer(Some(&dir), None, true, false, b""));
        assert_eq!(own["local"], true);
        assert_eq!(own["who"], "this server");
        let saved = said(answer(
            Some(&dir),
            Some("amy@x"),
            false,
            true,
            br#"{"look":"neko"}"#,
        ));
        assert_eq!(saved["preferences"], json!({"look": "neko"}));
        assert_eq!(
            said(answer(Some(&dir), Some("amy@x"), false, false, b""))["preferences"],
            json!({"look": "neko"})
        );
        // The home network: nobody to keep it for, said so; a choice sent is still checked.
        let home = said(answer(Some(&dir), None, false, true, br#"{"look":"neko"}"#));
        assert_eq!(
            home,
            json!({"ok": true, "who": null, "local": false, "kept": false, "preferences": null})
        );
        assert_eq!(answer(Some(&dir), None, false, true, b"{}"), Err("E42"));
        assert_eq!(
            answer(Some(&dir), Some("amy@x"), false, true, b"not json"),
            Err("E42")
        );
        // A server started without a folder for them keeps nothing.
        assert_eq!(
            said(answer(None, Some("amy@x"), false, false, b""))["kept"],
            false
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn nobody_new_is_added_once_the_folder_is_full() {
        let dir = folder("full");
        for n in 0..MOST {
            std::fs::write(dir.join(format!("{n}.json")), b"{}").unwrap();
        }
        assert_eq!(
            save(&dir, "login:new@x", &json!({"theme": "dark"})),
            Err("E42")
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
}
