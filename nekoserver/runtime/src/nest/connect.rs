//! "Test the connection": from this home to its nest, one step at a time, so the page
//! can say which one failed and what to do about it:
//!
//! 1. Is the nest online in Tailscale? (`tailscale status`; offline, or not shared with
//!    this account at all.) Is the connection direct or relayed? (`tailscale ping`.)
//! 2. Does the nest's backup service answer on its port? (a TCP connection.)
//! 3. Does it take this slot's login? (an HTTP request for the repository's config:
//!    401 is a wrong login, 404 a slot that is not there now: removed, or its drive not
//!    connected at the nest.)
//! 4. Does the repository key open the repository? (`restic cat config`.)
use super::invite::Invite;
use super::restic::{self, Restic};
use crate::common;
use crate::words::{filled, Given};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

/// What the Tailscale side said about the nest.
#[derive(Debug, PartialEq, Eq)]
pub enum Peer {
    Online,
    Offline,
    /// Not in this server's Tailscale at all: not shared with this account yet.
    Unknown,
    /// Tailscale itself is not running here.
    NoTailscale,
}

/// The nest in `tailscale status --json`, found by its address. A machine this server
/// only shared out (`ShareeNode`) is listed too, but this server cannot open connections
/// to it: until its owner shares it back, it counts as not shared.
pub fn peer_in_status(status: &Value, address: &str) -> Peer {
    if status["BackendState"] != "Running" {
        return Peer::NoTailscale;
    }
    let Some(peers) = status["Peer"].as_object() else {
        return Peer::Unknown;
    };
    for peer in peers.values() {
        let ips = peer["TailscaleIPs"].as_array().cloned().unwrap_or_default();
        if ips.iter().any(|ip| ip == address) {
            return if peer["ShareeNode"] == true {
                Peer::Unknown
            } else if peer["Online"] == true {
                Peer::Online
            } else {
                Peer::Offline
            };
        }
    }
    Peer::Unknown
}

/// How the packets travel, from `tailscale ping`'s answer: "pong from nest
/// (100.101.102.103) via 203.0.113.9:41641 in 23ms" is direct, "via DERP(fra)" relayed
/// through Tailscale's relay in Frankfurt. The last answer counts: Tailscale starts
/// through a relay and switches to direct once it has found a way through both routers.
/// `tailscale ping`'s own words for an answer, the route it came by, and a relay. Tailscale
/// prints them in English only, and its `ping` has no output for programs (no --json, as of
/// tailscale 1.104 here; the nest runs tailscale/tailscale:stable): kept as they are, and
/// pinned by the test below.
const PONG: &str = "pong from";
const VIA: &str = " via ";
const RELAY: &str = "DERP(";
pub fn path_in_ping(said: &str) -> Option<(String, String)> {
    let line = said.lines().rfind(|l| l.contains(PONG))?;
    let via = line.split(VIA).nth(1)?.split_whitespace().next()?;
    if let Some(relay) = via.strip_prefix(RELAY).and_then(|r| r.strip_suffix(')')) {
        Some(("relayed".into(), relay.to_string()))
    } else {
        Some(("direct".into(), String::new()))
    }
}

/// The answer of the backup service to `GET /<user>/config` with the slot's login: the
/// HTTP status, or None when nothing answered.
pub fn login_answer(invite: &Invite, limit: Duration) -> Option<u16> {
    let address: SocketAddr = format!("{}:{}", invite.address, invite.port).parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&address, limit).ok()?;
    stream.set_read_timeout(Some(limit)).ok()?;
    stream.set_write_timeout(Some(limit)).ok()?;
    // HTTP's Basic login is standard base64: the URL-safe one with its two letters swapped.
    let login = super::invite::encode(format!("{}:{}", invite.user, invite.password).as_bytes())
        .replace('-', "+")
        .replace('_', "/");
    let padding = "=".repeat((4 - login.len() % 4) % 4);
    let request = format!(
        "HEAD /{}/config HTTP/1.1\r\nHost: {}:{}\r\nAuthorization: Basic {login}{padding}\r\nConnection: close\r\n\r\n",
        invite.user, invite.address, invite.port
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut head = [0u8; 256];
    let n = stream.read(&mut head).ok()?;
    let line = String::from_utf8_lossy(&head[..n]);
    line.split_whitespace().nth(1)?.parse().ok()
}

/// Whether anything answers on the nest's port.
pub fn port_open(invite: &Invite, limit: Duration) -> bool {
    format!("{}:{}", invite.address, invite.port)
        .parse::<SocketAddr>()
        .is_ok_and(|a| TcpStream::connect_timeout(&a, limit).is_ok())
}

/// One finished test: each step's result and the verdict in words.
pub struct Test<'a> {
    pub invite: &'a Invite,
    pub restic: &'a Restic,
    pub tailscale: &'a str,
}

impl Test<'_> {
    pub fn run(&self) -> Value {
        let (code, status) = common::probe(&[self.tailscale, "status", "--json"], 20);
        let status: Value = if code == 0 {
            serde_json::from_str(&status).unwrap_or(Value::Null)
        } else {
            Value::Null
        };
        let peer = peer_in_status(&status, &self.invite.address);
        let path = if peer == Peer::Online {
            let (_, said) = common::probe(
                &[
                    self.tailscale,
                    "ping",
                    "--c",
                    "3",
                    "--timeout",
                    "5s",
                    &self.invite.address,
                ],
                30,
            );
            path_in_ping(&said)
        } else {
            None
        };
        let port = port_open(self.invite, Duration::from_secs(8));
        let login = if port {
            login_answer(self.invite, Duration::from_secs(8))
        } else {
            None
        };
        let key = if login == Some(200) {
            let done = self.restic.run(
                &restic::args(&["cat", "config", "--no-lock"]),
                Duration::from_secs(60),
            );
            Some(
                done.map(|d| restic::kind(d.code, &d.stderr))
                    .unwrap_or(restic::Kind::Other),
            )
        } else {
            None
        };
        verdict(&self.invite.from, peer, path, port, login, key)
    }
}

/// What this home is told when the nest has no repository for its slot right now: the
/// connection test, a backup and setup's restore say the same.
pub fn not_found(who: &str) -> String {
    let who = if who.is_empty() {
        "the nest's owner"
    } else {
        who
    };
    filled(
        "The nest can't find your space right now. The space was removed, or its drive is not connected at {who}'s server. Ask {who} whether their Family Nest page says \"Its drive is not connected\" for your space. If it does, your backups are still there: the drive must be connected, or the server restarted. Don't ask {who} to delete your space and make it again: that deletes the backups in it.",
        &[("who", &Given(who))],
    )
}

/// The page's words for what the steps found. `who` is who keeps the nest.
pub fn verdict(
    who: &str,
    peer: Peer,
    path: Option<(String, String)>,
    port: bool,
    login: Option<u16>,
    key: Option<restic::Kind>,
) -> Value {
    let who = if who.is_empty() {
        "the nest's owner"
    } else {
        who
    };
    // Tailscale keeps a machine "online" for many minutes after it left; one that answers
    // neither ping nor its port is offline.
    let peer = if peer == Peer::Online && path.is_none() && !port {
        Peer::Offline
    } else {
        peer
    };
    let (result, message) = match (&peer, port, login, key) {
        (_, true, Some(200), Some(restic::Kind::Done)) => ("ok", "Connected. Your backups can reach the nest.".to_string()),
        (_, true, Some(200), Some(restic::Kind::Credentials)) => ("invalid_credentials", "The nest accepted the login, but the backup key in the invite is wrong. Paste the invite again, exactly as you were given it.".to_string()),
        (_, true, Some(200), _) => ("service_unreachable", "The nest answered, but NekoServer couldn't open your backups there. Try again in a few minutes.".to_string()),
        (_, true, Some(401 | 403), _) => ("invalid_credentials", filled(
            "The nest refused your server's login. Ask {who} whether your space was removed, or ask for a new invite.",
            &[("who", &Given(who))],
        )),
        // rest-server answers 404 alike for a slot removed and for one whose drive is not
        // connected at the nest (its image is not mounted): making the slot again would
        // delete the only copy, so the words ask about the drive first.
        (_, true, Some(404), _) => ("slot_not_found", not_found(who)),
        (_, true, _, _) => ("service_unreachable", filled(
            "Something answered at the nest's address, but it was not the nest's backup service. Ask {who} to restart their server.",
            &[("who", &Given(who))],
        )),
        (Peer::NoTailscale, false, _, _) => ("offline", "Tailscale is not running on your server. Run setup again to connect it, then test again.".to_string()),
        // Which of the two Tailscale steps is missing, said plainly (FAMILY-NEST.md): the
        // share (step 1), or the access rule (step 2).
        (Peer::Unknown, false, _, _) => ("not_shared", filled(
            "Step 1 is missing: {who}'s server is not shared with your Tailscale account. Ask {who} to share it with your Tailscale login. Tailscale then sends you a link by email: open it to accept the share. Then test again.",
            &[("who", &Given(who))],
        )),
        (Peer::Offline, false, _, _) => ("offline", filled(
            "The nest is offline: {who}'s server is switched off or has no internet. Your backups wait, and NekoServer tries again automatically.",
            &[("who", &Given(who))],
        )),
        (Peer::Online, false, _, _) => ("no_access", filled(
            "Step 2 is missing: {who}'s server is online in your Tailscale, but it doesn't let your server reach its backup service. Ask {who} to add the access rule shown for your space on their Family Nest page to Tailscale's Access controls, and to check that Family Nest is switched on there. Then test again.",
            &[("who", &Given(who))],
        )),
    };
    let (connection, relay) = path.unwrap_or_default();
    json!({
        "at": super::now(),
        "result": result,
        "message": message,
        "peer": match peer { Peer::Online => "online", Peer::Offline => "offline", Peer::Unknown => "not_shared", Peer::NoTailscale => "no_tailscale" },
        "connection": connection,
        "relay": relay,
        "service": port,
        "login": login,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_nest_is_found_by_its_address() {
        let status = json!({"BackendState": "Running", "Peer": {
            "k1": {"TailscaleIPs": ["100.101.102.103", "fd7a::1"], "Online": true},
            "k2": {"TailscaleIPs": ["100.90.1.1"], "Online": false},
            "k3": {"HostName": "nest", "TailscaleIPs": ["100.126.195.3"], "Online": true, "ShareeNode": true}}});
        assert_eq!(peer_in_status(&status, "100.101.102.103"), Peer::Online);
        assert_eq!(peer_in_status(&status, "100.90.1.1"), Peer::Offline);
        // Shared out by this server only: the nest's owner has not shared theirs back.
        assert_eq!(peer_in_status(&status, "100.126.195.3"), Peer::Unknown);
        assert_eq!(peer_in_status(&status, "100.64.9.9"), Peer::Unknown);
        assert_eq!(
            peer_in_status(&json!({"BackendState": "Stopped"}), "100.90.1.1"),
            Peer::NoTailscale
        );
    }

    #[test]
    fn direct_and_relayed_are_told_apart() {
        assert_eq!(
            path_in_ping("pong from nest (100.101.102.103) via DERP(fra) in 41ms\n"),
            Some(("relayed".into(), "fra".into()))
        );
        assert_eq!(
            path_in_ping("pong from nest (100.101.102.103) via DERP(fra) in 41ms\npong from nest (100.101.102.103) via 203.0.113.9:41641 in 12ms\n"),
            Some(("direct".into(), String::new()))
        );
        assert_eq!(
            path_in_ping("pong from nest (100.101.102.103) via 203.0.113.9:41641 in 12ms"),
            Some(("direct".into(), String::new()))
        );
        assert_eq!(path_in_ping("timeout waiting for ping reply"), None);
        // tailscale's own words, pinned: they decide direct or relayed.
        assert_eq!((PONG, VIA, RELAY), ("pong from", " via ", "DERP("));
    }

    #[test]
    fn the_missing_tailscale_step_is_named_with_the_nest_s_own_name() {
        let said = |peer| {
            let pong = Some(("relayed".to_string(), "fra".to_string()));
            verdict("Grandma's house", peer, pong, false, None, None)["message"]
                .as_str()
                .unwrap()
                .to_string()
        };
        let share = said(Peer::Unknown);
        assert!(share.starts_with("Step 1 is missing"), "{share}");
        assert!(share.contains("Grandma's house's server is not shared with your Tailscale"));
        assert!(share.contains("accept the share"));
        let rule = said(Peer::Online);
        assert!(rule.starts_with("Step 2 is missing"), "{rule}");
        assert!(rule.contains("access rule"));
        // No name in the invite: neutral words, never an example name.
        let unnamed = verdict("", Peer::Unknown, None, false, None, None);
        let text = unnamed["message"].as_str().unwrap();
        assert!(text.contains("the nest's owner"), "{text}");
        assert!(!text.contains("Gran") && !text.contains("host"));
    }

    /// The nest answers "no such repository" both for a slot that was removed and for one
    /// whose drive is not connected there: the words never send anyone to make the slot
    /// again, which would delete the only copy.
    #[test]
    fn a_slot_not_found_may_only_be_not_mounted() {
        let said = verdict("Gran", Peer::Online, None, true, Some(404), None);
        let message = said["message"].as_str().unwrap();
        assert!(message.contains("not connected"), "{message}");
        assert!(message.contains("Its drive is not connected"), "{message}");
        assert!(
            message.contains("Don't ask Gran to delete your space"),
            "{message}"
        );
        assert!(!message.contains("new invite"), "{message}");
        assert_eq!(said["result"], "slot_not_found");
    }

    #[test]
    fn each_failure_has_its_own_verdict() {
        let r = |v: Value| v["result"].as_str().unwrap().to_string();
        assert_eq!(
            r(verdict("Gran", Peer::Offline, None, false, None, None)),
            "offline"
        );
        assert_eq!(
            r(verdict("Gran", Peer::Unknown, None, false, None, None)),
            "not_shared"
        );
        let pong = || Some(("relayed".to_string(), "fra".to_string()));
        assert_eq!(
            r(verdict("Gran", Peer::Online, pong(), false, None, None)),
            "no_access"
        );
        // Still listed online, but it answers no ping: it left Tailscale.
        let gone = verdict("Gran", Peer::Online, None, false, None, None);
        assert_eq!(r(gone.clone()), "offline");
        assert_eq!(gone["peer"], "offline");
        assert_eq!(
            r(verdict("Gran", Peer::Online, None, true, Some(401), None)),
            "invalid_credentials"
        );
        assert_eq!(
            r(verdict(
                "Gran",
                Peer::Online,
                None,
                true,
                Some(200),
                Some(restic::Kind::Credentials)
            )),
            "invalid_credentials"
        );
        let fine = verdict(
            "Gran",
            Peer::Online,
            Some(("direct".into(), String::new())),
            true,
            Some(200),
            Some(restic::Kind::Done),
        );
        assert_eq!(r(fine.clone()), "ok");
        assert_eq!(fine["connection"], "direct");
        assert!(
            verdict("Gran", Peer::Offline, None, false, None, None)["message"]
                .as_str()
                .unwrap()
                .contains("Gran")
        );
    }
}
