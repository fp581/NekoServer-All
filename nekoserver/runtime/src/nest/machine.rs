//! The nest's own Tailscale machine (2.1, docs/AFTER-2.0.md idea 1). The backup service
//! lives in the network of a Tailscale container of its own (compose/family-nest.yaml),
//! which the owner signs in once from the dashboard. Shared with a family member, it lets
//! them reach the backup service and nothing else of this server, with no access rule.
//!
//! Learned on the VMs: the container's sign-in link must hold until someone uses it, so
//! the container runs tailscaled itself and the link is read from `tailscale status`
//! whenever the page asks; and a name a thrown-away sign-in took stays taken, so the page
//! shows the name Tailscale gave, not the one asked for.

use crate::common;
use serde_json::{json, Value};

/// The container (compose/family-nest.yaml).
pub const CONTAINER: &str = "nekoserver-nest-tailscale";

/// The nest machine's state, for the page: "on" (signed in: its name and address),
/// "sign_in" (waiting for the owner, with the link once there is one), "starting", or
/// "off" (no container: Family Nest's backup service is not running).
pub fn status() -> Value {
    let (code, said) = common::probe(
        &["docker", "exec", CONTAINER, "tailscale", "status", "--json"],
        20,
    );
    if code != 0 {
        return json!({"state": "off"});
    }
    serde_json::from_str(&said)
        .map(|found: Value| state_of(&found))
        .unwrap_or_else(|_| json!({"state": "starting"}))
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

/// The name asked for the nest machine: this server's own Tailscale name and "-nest"
/// ("gran-pc" gives "gran-pc-nest"), or "nekoserver-nest" when it has none.
pub fn wanted_name(server: &str) -> String {
    let short = server.split('.').next().unwrap_or("").trim();
    let plain: String = short
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-')
        .collect();
    match plain.trim_matches('-') {
        "" => "nekoserver-nest".to_string(),
        name => format!("{}-nest", &name[..name.len().min(57)]),
    }
}

/// Ask the container for a sign-in link: `tailscale up` with the wanted name, cut short
/// after 5 seconds, since it would wait for the owner. The link is then in its status.
pub fn ask_sign_in(server: &str) -> crate::common::Result<()> {
    let name = format!("--hostname={}", wanted_name(server));
    let (code, said) = common::probe(
        &[
            "docker",
            "exec",
            CONTAINER,
            "tailscale",
            "up",
            &name,
            "--timeout=5s",
        ],
        30,
    );
    // Cut short while it waits for the owner: that is the point.
    if code == 0 || said.contains("timeout") || said.contains("deadline") {
        return Ok(());
    }
    Err(crate::common::Error::new(&format!(
        "The nest's Tailscale did not answer ({})",
        said.trim().lines().last().unwrap_or("no reason given")
    )))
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

    #[test]
    fn the_nest_is_named_after_its_server() {
        assert_eq!(wanted_name("gran-pc.tail4772a4.ts.net"), "gran-pc-nest");
        assert_eq!(wanted_name("nekotest"), "nekotest-nest");
        assert_eq!(wanted_name(""), "nekoserver-nest");
        assert_eq!(wanted_name("we$ird name"), "weirdname-nest");
        assert!(wanted_name(&"a".repeat(80)).len() <= 63);
    }
}
