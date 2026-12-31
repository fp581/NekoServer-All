//! Tailscale machines of the server's own. Each is
//! a Tailscale container of its own, signed in once by the owner from the dashboard, and
//! offering one thing only. Shared with a family member, it lets them reach that and
//! nothing else of this server, with no access rule:
//!
//! - the nest (compose/family-nest.yaml): the backup service lives in its network;
//! - the library (compose/family-library.yaml): it passes the ports of the apps it
//!   offers (Jellyfin, Navidrome, Seerr) through to their containers, one port each.
//!
//! The container's sign-in link must hold until someone uses it, so
//! the container runs tailscaled itself and the link is read from `tailscale status`
//! whenever the page asks; and a name a thrown-away sign-in took stays taken, so the page
//! shows the name Tailscale gave, not the one asked for.

use crate::common;
use crate::words::{filled, Technical};
use serde_json::{json, Value};

/// One of the server's own Tailscale machines.
pub struct Machine {
    /// Its container.
    pub container: &'static str,
    /// What its name adds to the server's: "home-pc" gives "home-pc-nest".
    pub suffix: &'static str,
    /// What it is called at the start of a sentence.
    pub what: &'static str,
}

/// The nest's machine: family members reach the backup service there.
pub const NEST: Machine = Machine {
    container: "nekoserver-nest-tailscale",
    suffix: "nest",
    what: "Family Nest's Tailscale machine",
};

/// The family library's machine: family members stream from it.
pub const LIBRARY: Machine = Machine {
    container: "nekoserver-library-tailscale",
    suffix: "library",
    what: "The family library's Tailscale machine",
};

/// One port the library machine passes through to an app's container: Tailscale port
/// `port` to `target` ("jellyfin:8096", the app's name on the apps' Docker network).
/// A list of these, written by setup, is all the machine offers: a new kind of thing to
/// share is one more entry, not new code here.
#[derive(Debug, Clone, PartialEq)]
pub struct Pass {
    pub app: String,
    pub port: u16,
    pub target: String,
}

impl Pass {
    /// The passes setup wrote ([{"app", "port", "target"}]); an entry that is not one is
    /// left out, so nothing odd ever reaches the `tailscale serve` command line.
    pub fn list(passes: &Value) -> Vec<Pass> {
        let plain = |s: &str| {
            !s.is_empty()
                && s.bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
        };
        passes
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|p| {
                let app = p["app"].as_str()?;
                let port = u16::try_from(p["port"].as_u64()?).ok()?;
                let target = p["target"].as_str()?;
                let (host, to) = target.split_once(':')?;
                (plain(app) && port > 0 && plain(host) && to.parse::<u16>().is_ok()).then(|| Pass {
                    app: app.to_string(),
                    port,
                    target: target.to_string(),
                })
            })
            .collect()
    }
}

impl Machine {
    /// The machine's state, for the page: "on" (signed in: its name and address),
    /// "sign_in" (waiting for the owner, with the link once there is one), "starting",
    /// or "off" (its container did not answer: not running, or Docker is slow).
    pub fn status(&self) -> Value {
        match self.tailscale(&["status", "--json"], 20) {
            Some(said) => serde_json::from_str(&said)
                .map(|found: Value| state_of(&found))
                .unwrap_or_else(|_| json!({"state": "starting"})),
            None => json!({"state": "off"}),
        }
    }

    /// The name asked for the machine: this server's own Tailscale name and the suffix
    /// ("home-pc" gives "home-pc-nest"), or "nekoserver-nest" when it has none.
    pub fn wanted_name(&self, server: &str) -> String {
        let short = server.split('.').next().unwrap_or("").trim();
        let plain: String = short
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || *c == '-')
            .collect();
        // A Tailscale name is at most 63 characters, the "-" and suffix included.
        let room = 62 - self.suffix.len();
        match plain.trim_matches('-') {
            "" => format!("nekoserver-{}", self.suffix),
            name => format!("{}-{}", &name[..name.len().min(room)], self.suffix),
        }
    }

    /// Ask the container for a sign-in link: `tailscale up` with the wanted name, cut
    /// short after 5 seconds, since it would wait for the owner. Its exit code and words
    /// say nothing then, so what counts is its status afterwards: a link, or signed in.
    pub fn ask_sign_in(&self, server: &str) -> common::Result<()> {
        let name = format!("--hostname={}", self.wanted_name(server));
        self.tailscale(&["up", &name, "--timeout=5s"], 30);
        let said = common::last_stderr();
        for _ in 0..5 {
            let now = self.status();
            if now["state"] == "on" || now["link"].is_string() {
                return Ok(());
            }
            std::thread::sleep(std::time::Duration::from_secs(1));
        }
        let why = if said.is_empty() {
            "it gave no reason"
        } else {
            &said
        };
        Err(common::Error::new(&filled(
            "{machine} did not answer: {reason}",
            &[("machine", &self.what), ("reason", &why)],
        )))
    }

    /// Make the machine pass through exactly `passes`, and nothing else. Only what
    /// differs is changed: the page asks often, and turning a port off and on again
    /// would cut a film someone is watching.
    pub fn serve(&self, passes: &[Pass]) -> common::Result<()> {
        let current = self
            .tailscale(&["serve", "status", "--json"], 20)
            .and_then(|said| serde_json::from_str(&said).ok())
            .unwrap_or(json!({}));
        for step in serve_steps(&current, passes) {
            let words: Vec<&str> = step.iter().map(String::as_str).collect();
            if self.tailscale(&words, 30).is_none() {
                return Err(common::Error::new(&filled(
                    "{machine} did not accept the change (tailscale {command})",
                    &[
                        ("machine", &self.what),
                        ("command", &Technical(step.join(" "))),
                    ],
                )));
            }
        }
        Ok(())
    }

    /// `tailscale <words>` in the machine's container: what it said, or None when it
    /// failed (no container, or Tailscale refused).
    pub fn tailscale(&self, words: &[&str], seconds: u64) -> Option<String> {
        let mut command = vec!["docker", "exec", self.container, "tailscale"];
        command.extend_from_slice(words);
        match common::probe(&command, seconds) {
            (0, said) => Some(said),
            _ => None,
        }
    }
}

/// What `tailscale status --json` says, as the page needs it.
pub fn state_of(found: &Value) -> Value {
    let me = &found["Self"];
    match found["BackendState"].as_str().unwrap_or("") {
        "Running" => {
            let dns = me["DNSName"].as_str().unwrap_or("").trim_end_matches('.');
            let address = me["TailscaleIPs"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .find(|ip| ip.contains('.'));
            json!({
                "state": "on",
                // The name the Machines page shows (a name taken earlier gets "-1").
                "name": dns.split('.').next().unwrap_or(""),
                "host_name": dns,
                "address": address,
            })
        }
        "NeedsLogin" | "NeedsMachineAuth" => json!({
            "state": "sign_in",
            "link": found["AuthURL"].as_str().filter(|u| u.starts_with("https://login.tailscale.com/")),
        }),
        _ => json!({"state": "starting"}),
    }
}

/// The `tailscale serve` commands that turn `current` (`tailscale serve status --json`:
/// {"TCP": {"8096": {"TCPForward": "jellyfin:8096"}}}) into `wanted`: a port no longer
/// wanted is turned off, a wanted one that is missing is added (kept in the machine's
/// state, so it holds across restarts). A port already passed on is left alone,
/// whatever Tailscale wrote for its target, as long as it ends with the same port:
/// rewriting it would cut what is playing.
pub fn serve_steps(current: &Value, wanted: &[Pass]) -> Vec<Vec<String>> {
    let open = current["TCP"].as_object().cloned().unwrap_or_default();
    let mut steps = vec![];
    for port in open.keys() {
        if !wanted.iter().any(|p| p.port.to_string() == *port) {
            steps.push(vec!["serve".into(), format!("--tcp={port}"), "off".into()]);
        }
    }
    for pass in wanted {
        let forward = open
            .get(&pass.port.to_string())
            .and_then(|p| p["TCPForward"].as_str())
            .unwrap_or("");
        let to = pass.target.rsplit(':').next().unwrap_or("");
        if !forward.ends_with(&format!(":{to}")) {
            steps.push(vec![
                "serve".into(),
                "--bg".into(),
                format!("--tcp={}", pass.port),
                format!("tcp://{}", pass.target),
            ]);
        }
    }
    steps
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_signed_in_nest_shows_the_name_tailscale_gave_it() {
        let found = json!({"BackendState": "Running", "Self": {
            "DNSName": "nekotest-nest-1.tail4772a4.ts.net.",
            "TailscaleIPs": ["100.110.79.102", "fd7a:115c:a1e0::1"]}});
        assert_eq!(
            state_of(&found),
            json!({"state": "on", "name": "nekotest-nest-1",
                "host_name": "nekotest-nest-1.tail4772a4.ts.net", "address": "100.110.79.102"})
        );
    }

    #[test]
    fn a_nest_waiting_for_its_owner_gives_only_tailscale_s_own_link() {
        let waiting = json!({"BackendState": "NeedsLogin",
            "AuthURL": "https://login.tailscale.com/a/g8a9a449fa272ac0b"});
        assert_eq!(
            state_of(&waiting)["link"],
            "https://login.tailscale.com/a/g8a9a449fa272ac0b"
        );
        let odd = json!({"BackendState": "NeedsLogin", "AuthURL": "https://example.com/x"});
        assert_eq!(state_of(&odd), json!({"state": "sign_in", "link": null}));
        assert_eq!(
            state_of(&json!({"BackendState": "Starting"}))["state"],
            "starting"
        );
    }

    /// A fake `docker` that does what the real `tailscale up` does when cut after 5
    /// seconds: the link and the timeout on its error output, nothing on its standard
    /// output, exit code 1; its status then holds `$STATUS`.
    const FAKE_DOCKER: &str = r#"#!/bin/sh
case "$4" in
  up) echo "To authenticate, visit: https://login.tailscale.com/a/abc" >&2
      echo "${UP_ERROR:-timeout waiting for Tailscale service to enter a Running state}" >&2
      exit 1 ;;
  status) echo "$STATUS" ;;
esac
"#;

    #[test]
    #[ignore = "started by sign_in_is_judged_by_the_status_afterwards with a fake docker"]
    fn sign_in_with_the_fake_docker() {
        match std::env::var("WANT").unwrap().as_str() {
            "ok" => NEST.ask_sign_in("home-pc").unwrap(),
            why => assert_eq!(
                NEST.ask_sign_in("home-pc").unwrap_err().to_string(),
                format!("Family Nest's Tailscale machine did not answer: {why}")
            ),
        }
    }

    #[test]
    fn sign_in_is_judged_by_the_status_afterwards() {
        use std::os::unix::fs::PermissionsExt;
        let dir =
            crate::testkit::temp_dir().join(format!("neko-fake-docker-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("docker"), FAKE_DOCKER).unwrap();
        std::fs::set_permissions(dir.join("docker"), std::fs::Permissions::from_mode(0o755))
            .unwrap();
        let path = format!("{}:{}", dir.display(), std::env::var("PATH").unwrap());
        let link = r#"{"BackendState":"NeedsLogin","AuthURL":"https://login.tailscale.com/a/abc"}"#;
        for (status, up_error, want) in [
            (link, "", "ok"),
            (r#"{"BackendState":"Running"}"#, "", "ok"),
            (
                r#"{"BackendState":"NeedsLogin"}"#,
                "backend error: no network",
                "backend error: no network",
            ),
        ] {
            let run = std::process::Command::new(crate::testkit::this_test_program())
                .args([
                    "--exact",
                    "nest::machine::tests::sign_in_with_the_fake_docker",
                ])
                .args(["--ignored", "--nocapture"])
                .env("PATH", &path)
                .env("STATUS", status)
                .env("UP_ERROR", up_error)
                .env("WANT", want)
                .output()
                .unwrap();
            let said = String::from_utf8_lossy(&run.stdout);
            assert!(
                run.status.success() && said.contains("1 passed"),
                "{want}: {said}"
            );
        }
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn each_machine_is_named_after_its_server() {
        assert_eq!(
            NEST.wanted_name("home-pc.tail4772a4.ts.net"),
            "home-pc-nest"
        );
        assert_eq!(NEST.wanted_name("nekotest"), "nekotest-nest");
        assert_eq!(NEST.wanted_name(""), "nekoserver-nest");
        assert_eq!(NEST.wanted_name("we$ird name"), "weirdname-nest");
        assert_eq!(LIBRARY.wanted_name("home-pc"), "home-pc-library");
        assert_eq!(LIBRARY.wanted_name(""), "nekoserver-library");
        for machine in [NEST, LIBRARY] {
            assert!(machine.wanted_name(&"a".repeat(80)).len() <= 63);
        }
    }

    fn passes() -> Vec<Pass> {
        Pass::list(&json!([
            {"app": "jellyfin", "port": 8096, "target": "jellyfin:8096"},
            {"app": "seerr", "port": 5055, "target": "seerr:5055"},
        ]))
    }

    #[test]
    fn only_plain_passes_are_taken() {
        assert_eq!(passes().len(), 2);
        let odd = json!([
            {"app": "jellyfin", "port": 8096, "target": "jellyfin:8096 --funnel"},
            {"app": "jellyfin", "port": 0, "target": "jellyfin:8096"},
            {"app": "Jellyfin", "port": 8096, "target": "jellyfin:8096"},
            {"app": "jellyfin", "port": 8096, "target": "jellyfin"},
            {"app": "jellyfin", "port": 70000, "target": "jellyfin:8096"},
        ]);
        assert_eq!(Pass::list(&odd), vec![]);
        assert_eq!(Pass::list(&json!(null)), vec![]);
    }

    #[test]
    fn serving_changes_only_what_differs() {
        let words =
            |steps: Vec<Vec<String>>| steps.into_iter().map(|s| s.join(" ")).collect::<Vec<_>>();
        // Nothing passed on yet: both are added, in the background (kept for good).
        assert_eq!(
            words(serve_steps(&json!({}), &passes())),
            [
                "serve --bg --tcp=8096 tcp://jellyfin:8096",
                "serve --bg --tcp=5055 tcp://seerr:5055"
            ]
        );
        // Already there: nothing to do, however Tailscale wrote the target.
        let there = json!({"TCP": {"8096": {"TCPForward": "jellyfin:8096"},
            "5055": {"TCPForward": "172.18.0.4:5055"}}});
        assert!(serve_steps(&there, &passes()).is_empty());
        // An app taken out: its port is closed, the others are left as they are.
        let more = json!({"TCP": {"8096": {"TCPForward": "jellyfin:8096"},
            "4533": {"TCPForward": "navidrome:4533"}}});
        assert_eq!(
            words(serve_steps(&more, &passes())),
            [
                "serve --tcp=4533 off",
                "serve --bg --tcp=5055 tcp://seerr:5055"
            ]
        );
    }
}
