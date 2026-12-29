//! "Who can see this dashboard" in the dashboard's Settings, on the control service's side
//! (control.rs; the PIN is already checked for what the page asks).
//!
//! - `added`: the logins the owner added, for the web server's own check (owner.rs). It is
//!   read from the settings each time, so a change counts at the next request.
//! - `state`: the server's own Tailscale account, the people added, and the other people
//!   Tailscale knows in the same network, so nobody has to type a login. Tailscale is only
//!   asked.
//! - `change`: someone added or removed, or "Keep it only for me". It is written as
//!   request.json in this service's own folder and made by dashboard_owners.py as root, in
//!   a service of its own: that checks it as setup does and saves the settings.
//!
//! The names of the files and the service come from shared.json ("dashboard_owners"), which
//! dashboard_owners.py reads too.
use crate::common::{self, SHARED};
use crate::control::{random_hex, refuse};
use crate::media_folders::Runner;
use crate::owner::{self, Network, Person};
use crate::words::{filled, Technical};
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::{Arc, Mutex, TryLockError},
};

fn fact(key: &str) -> &'static str {
    SHARED["dashboard_owners"][key].as_str().unwrap_or("")
}
/// How long the change may take, in seconds: the settings saved and the dashboard told. The
/// web server waits longer (serve.rs NEST_WAIT).
const CHANGE_SECONDS: u64 = 120;
const SETTINGS_LIMIT: usize = 2_000_000;

const STILL_SAVING: &str =
    "Another change to this list is still being saved. Try again in a moment.";
const NOT_STARTED: &str = "The change couldn't be made, so the list is as it was. Try again. If it keeps failing, run setup again: sudo bash install.sh";
const WHICH: &str = "Add someone, or remove someone? Reload the page and try again.";
const WHO: &str =
    "Type the person's Tailscale login. It often looks like an e-mail address, for example sam@example.com.";
const ALREADY_YOURS: &str =
    "{login} is the account your server uses. It can always see the dashboard, so there is nothing to change.";
const FROM_OUTSIDE: &str = "{login} can't be added. Their device belongs to another Tailscale network, and your server can't be sure who uses it. Invite them to your own Tailscale network first. Then add them here.";

/// The logins the owner added, as the settings say them now.
fn kept(config: &Path) -> Value {
    common::json(config, SETTINGS_LIMIT)["dashboard"]["owners"].clone()
}
/// For the web server's own check: {"ok", "owners"}.
pub fn added(config: Option<&Path>) -> Value {
    json!({"ok": true, "owners": config.map_or(Value::Null, kept)})
}

/// The list's folder, how it starts the service, and where Tailscale is asked.
pub struct Owners {
    folder: PathBuf,
    run: Runner,
    tailscale: PathBuf,
    one: Mutex<()>,
}
impl Default for Owners {
    fn default() -> Self {
        Owners::new(
            PathBuf::from(fact("folder")),
            Arc::new(|args| common::probe(args, CHANGE_SECONDS)),
            PathBuf::from(owner::TAILSCALE),
        )
    }
}
impl Owners {
    pub fn new(folder: PathBuf, run: Runner, tailscale: PathBuf) -> Self {
        Owners {
            folder,
            run,
            tailscale,
            one: Mutex::new(()),
        }
    }

    /// What Settings shows: `account` (null when the server has none), `owners` (the people
    /// added), `people` (the others Tailscale knows in this network), `chosen` (the owner
    /// has said who may see it) and `tailscale` (whether it answered).
    pub fn state(&self, config: &Path) -> Value {
        let kept = kept(config);
        let answered = owner::network(&self.tailscale);
        let network = answered.as_ref();
        let account = network.and_then(|n| n.account.as_ref()).map(shown);
        let people = network.map_or(&[][..], |n| n.people.as_slice());
        let owners: Vec<Value> = kept
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(|login| json!({"login": login, "name": name_of(people, login)}))
            .collect();
        let others: Vec<Value> = people
            .iter()
            .filter(|one| !owner::listed(&kept, &one.login))
            .map(shown)
            .collect();
        json!({"ok": true, "account": account, "owners": owners, "people": others,
            "chosen": kept.is_array(), "tailscale": network.is_some()})
    }

    /// One change ("add", "remove" or "only_me"), made before this returns. The answer has
    /// the new state too.
    pub fn change(&self, config: &Path, request: &Value) -> Value {
        let _one = match self.one.try_lock() {
            Ok(held) => held,
            Err(TryLockError::Poisoned(held)) => held.into_inner(),
            Err(TryLockError::WouldBlock) => return refuse("E47", STILL_SAVING),
        };
        let asked = match self.checked(request) {
            Ok(asked) => asked,
            Err(refused) => return refused,
        };
        let result = self.made(&asked);
        let message = result["message"].as_str().unwrap_or(NOT_STARTED);
        if result["state"] != "done" {
            return refuse("E47", message);
        }
        let mut answer = self.state(config);
        answer["message"] = json!(message);
        answer
    }

    /// The change in the form dashboard_owners.py reads, or its refusal.
    fn checked(&self, request: &Value) -> Result<Value, Value> {
        let change = request["change"].as_str().unwrap_or("");
        if change == "only_me" {
            return Ok(json!({"change": change}));
        }
        if !["add", "remove"].contains(&change) {
            return Err(refuse("E42", WHICH));
        }
        let login = request["login"].as_str().unwrap_or("").trim();
        if !owner::plain_login(login) {
            return Err(refuse("E42", WHO));
        }
        if change == "add" {
            let network = owner::network(&self.tailscale).unwrap_or_default();
            if let Some(why) = cannot_be_added(&network, login) {
                return Err(refuse("E42", &filled(why, &[("login", &Technical(login))])));
            }
        }
        Ok(json!({"change": change, "login": login}))
    }

    /// The service's answer to this change; Null when it gave none.
    fn made(&self, asked: &Value) -> Value {
        let Ok(id) = random_hex(8) else {
            return Value::Null;
        };
        let mut request = asked.clone();
        request["id"] = json!(id);
        let written = fs::create_dir_all(&self.folder).is_ok()
            && common::atomic_json(&self.folder.join(fact("request")), &request).is_ok();
        // A oneshot: systemctl returns once it has ended.
        if !written || (self.run)(&["systemctl", "start", fact("unit")]).0 != 0 {
            return Value::Null;
        }
        let result = common::json(&self.folder.join(fact("result")), SETTINGS_LIMIT);
        if result["id"] == request["id"] {
            result
        } else {
            Value::Null
        }
    }
}

fn shown(person: &Person) -> Value {
    json!({"login": person.login, "name": person.name})
}
/// The name Tailscale has for a login; "" for someone not in the network now.
fn name_of<'a>(people: &'a [Person], login: &str) -> &'a str {
    people
        .iter()
        .find(|one| one.login.eq_ignore_ascii_case(login))
        .map_or("", |one| &one.name)
}
/// Why this login can't be added, or None. Someone Tailscale does not know here yet can be:
/// it counts once they have joined the network.
fn cannot_be_added(network: &Network, login: &str) -> Option<&'static str> {
    let is = |one: &str| one.eq_ignore_ascii_case(login);
    if network.account.as_ref().is_some_and(|a| is(&a.login)) {
        return Some(ALREADY_YOURS);
    }
    let here = network.people.iter().any(|one| is(&one.login));
    (!here && network.outsiders.iter().any(|one| is(one))).then_some(FROM_OUTSIDE)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::owner::tests::{stand_in_tailscale, FRIEND_LOGIN, OWNER_LOGIN, RELATIVE_LOGIN};

    /// The list in a folder of its own, with a stand-in Tailscale and a stand-in service
    /// that answers `state` with the id of the request, and saves "sam" when it is "done".
    fn list(name: &str, state: &'static str) -> (Owners, PathBuf, PathBuf) {
        let root =
            crate::testkit::temp_dir().join(format!("neko-owners-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let config = root.join("config.json");
        fs::write(&config, r#"{"dashboard": {}}"#).unwrap();
        stand_in_tailscale(&root.join("tailscaled.sock"));
        let (folder, settings) = (root.join("owners"), config.clone());
        let run: Runner = Arc::new(move |args: &[&str]| {
            assert_eq!(args, ["systemctl", "start", fact("unit")]);
            let asked = common::json(&folder.join(fact("request")), 4096);
            if state == "done" {
                let now = json!({"dashboard": {"owners": [asked["login"]]}});
                fs::write(&settings, now.to_string()).unwrap();
            }
            let result = json!({"id": asked["id"], "state": state, "message": "Said."});
            common::atomic_json(&folder.join(fact("result")), &result).unwrap();
            (0, String::new())
        });
        let owners = Owners::new(root.join("owners"), run, root.join("tailscaled.sock"));
        (owners, config, root)
    }

    #[test]
    fn someone_offered_by_tailscale_is_added_and_no_longer_offered() {
        let (owners, config, root) = list("add", "done");
        let before = owners.state(&config);
        assert_eq!(before["account"]["login"], OWNER_LOGIN);
        assert_eq!(
            before["people"],
            json!([{"login": RELATIVE_LOGIN, "name": "Sam"}])
        );
        assert_eq!(
            (&before["chosen"], &before["owners"]),
            (&json!(false), &json!([]))
        );
        let after = owners.change(&config, &json!({"change": "add", "login": RELATIVE_LOGIN}));
        assert_eq!(after["message"], "Said.", "{after}");
        assert_eq!(
            after["owners"],
            json!([{"login": RELATIVE_LOGIN, "name": "Sam"}])
        );
        assert_eq!(
            (&after["chosen"], &after["people"]),
            (&json!(true), &json!([]))
        );
        assert_eq!(added(Some(&config))["owners"], json!([RELATIVE_LOGIN]));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn what_cannot_be_added_is_refused_before_anything_starts() {
        let (owners, config, root) = list("refused", "done");
        for (request, code) in [
            (json!({"change": "add", "login": OWNER_LOGIN}), "E42"),
            (json!({"change": "add", "login": FRIEND_LOGIN}), "E42"),
            (json!({"change": "add", "login": "two words"}), "E42"),
            (json!({"change": "add"}), "E42"),
            (json!({"change": "everyone"}), "E42"),
            (json!({}), "E42"),
        ] {
            assert_eq!(owners.change(&config, &request)["error"], code, "{request}");
        }
        assert!(!root.join("owners").exists(), "nothing was started");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_change_the_service_refused_says_its_words() {
        let (owners, config, root) = list("busy", "refused");
        let answer = owners.change(&config, &json!({"change": "only_me"}));
        assert_eq!(
            (answer["error"].as_str(), answer["message"].as_str()),
            (Some("E47"), Some("Said."))
        );
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_service_that_gave_no_answer_is_said() {
        let (owners, config, root) = list("silent", "done");
        let silent = Owners {
            run: Arc::new(|_: &[&str]| (1, String::new())),
            ..owners
        };
        let answer = silent.change(&config, &json!({"change": "only_me"}));
        assert_eq!(answer["message"], NOT_STARTED);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn without_settings_nobody_is_added() {
        assert_eq!(added(None)["owners"], Value::Null);
        assert_eq!(
            added(Some(Path::new("/nonexistent")))["owners"],
            Value::Null
        );
    }
}
