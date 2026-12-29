//! Who may see the dashboard: the server's owner, and nobody else.
//!
//! The web server (serve.rs) asks here about every request before it looks at anything else
//! in it. The answer is one of three (Standing): the owner, someone else, or a program on
//! this computer that used a wrong address. Only this file can make an `Owner`, and
//! serve.rs answers a route only when it is given one, so no route is without this check.
//!
//! The owner is whoever sits at the server itself, and a Tailscale device signed in with
//! the account this server is signed in with (or with a login the owner named in the
//! settings: "owners" under "dashboard"). A device shared in from another Tailscale
//! network, a tagged device (it belongs to no person) and a device Tailscale does not know
//! are not. Whenever this cannot be found out, the answer is no.
//!
//! Tailscale is only asked, over its own local socket, and nothing in it is ever changed.
//! Its answers are not kept: a device taken off Tailscale is out at its next request.
use crate::serve::{connection_owner, Who};
use serde_json::Value;
use std::{
    io::{Read, Write},
    net::{IpAddr, TcpStream},
    os::unix::net::UnixStream,
    path::{Path, PathBuf},
    time::Duration,
};

/// Where the Tailscale program on this computer answers questions about its network. Any
/// account may ask; only root may change anything there.
pub const TAILSCALE: &str = "/run/tailscale/tailscaled.sock";
/// The questions: who this server is, and whose device an address is.
const THIS_SERVER: &str = "status?peers=false";
const WHOSE: &str = "whois?addr=";
/// The longest wait for each part of an answer (it comes from this computer, in
/// milliseconds), and the longest answer read.
const WAIT: Duration = Duration::from_secs(2);
const ANSWER_LIMIT: u64 = 1_000_000;
/// The account Tailscale's own service runs as: root.
const TAILSCALE_ACCOUNT: u32 = 0;
/// The longest login name taken.
const LOGIN_MOST: usize = 200;

/// The owner, asking. Its fields are private: only this file makes one.
pub struct Owner {
    who: Who,
    login: Option<String>,
}
impl Owner {
    /// Whether they are at the server itself, and which device or account it is.
    pub fn who(&self) -> &Who {
        &self.who
    }
    /// The Tailscale login of the device; None at the server itself.
    pub fn login(&self) -> Option<&str> {
        self.login.as_deref()
    }
}

/// What a request's sender is to this server.
pub enum Standing {
    Owner(Owner),
    /// Not the owner, or it cannot be told.
    Stranger,
    /// A browser or program on this computer, at an address that is not the dashboard's own.
    WrongAddress,
}

/// What the web server read of a request that says where it came from.
pub struct Sender<'a> {
    /// It was passed on by a proxy, as everything from another device is.
    pub forwarded: bool,
    pub host: Option<&'a [u8]>,
    /// The values of X-Forwarded-For.
    pub forwarded_for: &'a [&'a [u8]],
}

/// What is needed to tell the owner from everyone else.
pub struct Door {
    /// The kernel's connection tables (serve::CONNECTION_TABLES).
    tables: Vec<PathBuf>,
    /// Tailscale's socket (TAILSCALE).
    tailscale: PathBuf,
    /// The logins that count as the owner beside the server's own account.
    logins: Vec<String>,
}

impl Door {
    pub fn new(tables: Vec<PathBuf>, tailscale: PathBuf, logins: Vec<String>) -> Self {
        Door {
            tables,
            tailscale,
            logins,
        }
    }

    /// Who sent this request. Everything that comes from another device was passed on by
    /// Tailscale, which always says so; what was not is from this computer.
    pub fn standing(&self, stream: &TcpStream, sender: &Sender) -> Standing {
        if sender.forwarded {
            return self
                .device(stream, sender.forwarded_for)
                .map_or(Standing::Stranger, Standing::Owner);
        }
        if sender.host.is_some_and(own_name) {
            Standing::Owner(self.at_the_server(stream))
        } else {
            Standing::WrongAddress
        }
    }

    /// The server itself. The account of the program that connected is told too: each
    /// one's wrong PINs count on their own.
    fn at_the_server(&self, stream: &TcpStream) -> Owner {
        let source = connection_owner(&self.tables, stream).map(|uid| format!("account:{uid}"));
        Owner {
            who: Who {
                local: true,
                source,
            },
            login: None,
        }
    }

    /// The owner's own device, or None for any other and whenever it cannot be told. The
    /// address counts only when Tailscale itself passed the request on.
    fn device(&self, stream: &TcpStream, forwarded_for: &[&[u8]]) -> Option<Owner> {
        if connection_owner(&self.tables, stream) != Some(TAILSCALE_ACCOUNT) {
            return None;
        }
        let address = last_address(forwarded_for)?;
        let server = ask(&self.tailscale, THIS_SERVER)?;
        let caller = ask(&self.tailscale, &format!("{WHOSE}{address}"))?;
        if !owned(&server, &caller, &self.logins) {
            return None;
        }
        Some(Owner {
            who: Who {
                local: false,
                source: Some(format!("ip:{address}")),
            },
            login: login_of(&caller).map(str::to_string),
        })
    }
}

/// The logins of `--owners`, separated by commas ("" for none); None when one is not a login.
pub fn logins(given: &str) -> Option<Vec<String>> {
    if given.is_empty() {
        return Some(vec![]);
    }
    given
        .split(',')
        .map(|login| plain_login(login).then(|| login.to_string()))
        .collect()
}

/// A Host that names this computer to itself.
fn own_name(host: &[u8]) -> bool {
    host.starts_with(b"127.0.0.1:") || host.starts_with(b"localhost:")
}

/// The device's Tailscale address: the last one in X-Forwarded-For, which Tailscale Serve
/// itself wrote.
fn last_address(forwarded_for: &[&[u8]]) -> Option<IpAddr> {
    let last = std::str::from_utf8(forwarded_for.last()?).ok()?;
    last.rsplit(',').next()?.trim().parse().ok()
}

/// Tailscale's answer to one question, or None when it gives none.
fn ask(socket: &Path, question: &str) -> Option<Value> {
    let mut tailscale = UnixStream::connect(socket).ok()?;
    tailscale.set_read_timeout(Some(WAIT)).ok()?;
    tailscale.set_write_timeout(Some(WAIT)).ok()?;
    // HTTP/1.0: the answer then comes in one piece and ends with the connection.
    let request =
        format!("GET /localapi/v0/{question} HTTP/1.0\r\nHost: local-tailscaled.sock\r\n\r\n");
    tailscale.write_all(request.as_bytes()).ok()?;
    let mut answer = String::new();
    tailscale
        .take(ANSWER_LIMIT)
        .read_to_string(&mut answer)
        .ok()?;
    let (head, body) = answer.split_once("\r\n\r\n")?;
    if head.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    serde_json::from_str(body.trim()).ok()
}

/// Whether the device in Tailscale's answer (`caller`) is the owner's: a person's device in
/// this server's own Tailscale network, signed in with the server's account or with one of
/// `logins`.
fn owned(server: &Value, caller: &Value, logins: &[String]) -> bool {
    let (own, node) = (&server["Self"], &caller["Node"]);
    if server["BackendState"] != "Running" || tagged(node) || shared_in(node) {
        return false;
    }
    same_account(own, node) || (same_network(own, node) && named(caller, logins))
}

/// A tagged device belongs to no person, whoever set it up.
fn tagged(device: &Value) -> bool {
    match &device["Tags"] {
        Value::Null => false,
        Value::Array(tags) => !tags.is_empty(),
        _ => true,
    }
}

/// A device of another Tailscale network, here because something was shared with its owner.
fn shared_in(node: &Value) -> bool {
    !matches!(
        node["Hostinfo"]["ShareeNode"],
        Value::Null | Value::Bool(false)
    )
}

/// Signed in with the account this server is signed in with. A tagged server has none.
fn same_account(own: &Value, node: &Value) -> bool {
    let account = own["UserID"].as_u64().filter(|id| *id != 0);
    !tagged(own) && account.is_some() && account == node["User"].as_u64()
}

/// Both names end in the same Tailscale network's name.
fn same_network(own: &Value, node: &Value) -> bool {
    match (network(&own["DNSName"]), network(&node["Name"])) {
        (Some(ours), Some(theirs)) => ours.eq_ignore_ascii_case(theirs),
        _ => false,
    }
}
/// "tail1234.ts.net" of "phone.tail1234.ts.net."
fn network(name: &Value) -> Option<&str> {
    let (_, network) = name.as_str()?.trim_end_matches('.').split_once('.')?;
    Some(network).filter(|n| !n.is_empty())
}

/// The device's login is one of those the owner named.
fn named(caller: &Value, logins: &[String]) -> bool {
    login_of(caller).is_some_and(|login| logins.iter().any(|l| l.eq_ignore_ascii_case(login)))
}

/// The login Tailscale gives for a device, when it is plain text.
fn login_of(caller: &Value) -> Option<&str> {
    caller["UserProfile"]["LoginName"]
        .as_str()
        .filter(|login| plain_login(login))
}
fn plain_login(login: &str) -> bool {
    (1..=LOGIN_MOST).contains(&login.len()) && login.bytes().all(|b| b.is_ascii_graphic())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use serde_json::json;
    use std::{
        io::{BufRead, BufReader},
        os::unix::net::UnixListener,
        thread,
    };

    /// The owner's own devices in the stand-in network, and one device of each other kind.
    pub(crate) const PHONE: &str = "100.64.0.7";
    pub(crate) const TABLET: &str = "100.64.0.9";
    pub(crate) const RELATIVE: &str = "100.64.0.20";
    pub(crate) const SHARED_IN: &str = "100.64.0.30";
    pub(crate) const TAGGED: &str = "100.64.0.40";
    pub(crate) const UNKNOWN: &str = "100.64.0.99";
    pub(crate) const OWNER_LOGIN: &str = "amy@example.com";
    pub(crate) const RELATIVE_LOGIN: &str = "sam@example.com";

    const OWNER_ID: u64 = 7_000_000_000_000_001;
    const RELATIVE_ID: u64 = 7_000_000_000_000_002;
    const FRIEND_ID: u64 = 7_000_000_000_000_003;

    fn server() -> Value {
        json!({"BackendState": "Running", "Self": {"UserID": OWNER_ID, "DNSName": "neko.tail1234.ts.net."}})
    }
    fn device(user: u64, name: &str, login: &str) -> Value {
        json!({
            "Node": {"User": user, "Name": name, "Hostinfo": {"OS": "android"}},
            "UserProfile": {"ID": user, "LoginName": login},
        })
    }
    fn whose(address: &str) -> Option<Value> {
        match address {
            PHONE | TABLET => Some(device(OWNER_ID, "phone.tail1234.ts.net.", OWNER_LOGIN)),
            RELATIVE => Some(device(RELATIVE_ID, "sam.tail1234.ts.net.", RELATIVE_LOGIN)),
            SHARED_IN => {
                let mut friend = device(FRIEND_ID, "pc.tail9999.ts.net.", "kim@example.com");
                friend["Node"]["Hostinfo"]["ShareeNode"] = json!(true);
                Some(friend)
            }
            TAGGED => {
                let mut tv = device(OWNER_ID, "tv.tail1234.ts.net.", "tagged-devices");
                tv["Node"]["Tags"] = json!(["tag:tv"]);
                Some(tv)
            }
            _ => None,
        }
    }

    /// A stand-in for Tailscale on `socket`, which knows the devices above.
    pub(crate) fn stand_in_tailscale(socket: &Path) {
        let listener = UnixListener::bind(socket).unwrap();
        thread::spawn(move || {
            for mut s in listener.incoming().flatten() {
                let mut line = String::new();
                let mut asked = BufReader::new(s.try_clone().unwrap());
                asked.read_line(&mut line).unwrap();
                // The rest of the head is read too: closing with it unread could cut the
                // answer off.
                let mut rest = String::new();
                while asked.read_line(&mut rest).unwrap_or(0) > 2 {
                    rest.clear();
                }
                let question = line
                    .split_whitespace()
                    .nth(1)
                    .and_then(|path| path.strip_prefix("/localapi/v0/"))
                    .unwrap_or("");
                let answer = match question.strip_prefix(WHOSE) {
                    Some(address) => whose(address),
                    None => (question == THIS_SERVER).then(server),
                };
                let _ = match answer {
                    Some(v) => write!(s, "HTTP/1.0 200 OK\r\n\r\n{v:#}\n"),
                    None => write!(s, "HTTP/1.0 404 Not Found\r\n\r\nno match for IP:port\n"),
                };
            }
        });
    }

    #[test]
    fn a_device_of_the_servers_own_account_is_the_owners() {
        assert!(owned(&server(), &whose(PHONE).unwrap(), &[]));
        for address in [RELATIVE, SHARED_IN, TAGGED] {
            assert!(
                !owned(&server(), &whose(address).unwrap(), &[]),
                "{address}"
            );
        }
    }

    #[test]
    fn a_named_login_counts_only_inside_the_servers_own_network() {
        let logins = [RELATIVE_LOGIN.to_uppercase()];
        let sam = whose(RELATIVE).unwrap();
        assert!(owned(&server(), &sam, &logins));
        // The same login on a device of another network, however it is told apart.
        let mut elsewhere = sam.clone();
        elsewhere["Node"]["Name"] = json!("sam.tail9999.ts.net.");
        assert!(!owned(&server(), &elsewhere, &logins));
        let mut shared = sam.clone();
        shared["Node"]["Hostinfo"]["ShareeNode"] = json!(true);
        assert!(!owned(&server(), &shared, &logins));
        // A tag wins over a login.
        let mut tagged = sam;
        tagged["Node"]["Tags"] = json!(["tag:tv"]);
        assert!(!owned(&server(), &tagged, &logins));
    }

    #[test]
    fn the_named_logins_are_read_whole_or_not_at_all() {
        assert_eq!(logins(""), Some(vec![]));
        assert_eq!(
            logins("sam@example.com,kim@github"),
            Some(vec![
                "sam@example.com".to_string(),
                "kim@github".to_string()
            ])
        );
        for wrong in ["sam@example.com,", ",", "sam @example.com"] {
            assert_eq!(logins(wrong), None, "{wrong}");
        }
    }

    #[test]
    fn a_tagged_server_has_only_the_named_owners() {
        let mut server = server();
        server["Self"]["Tags"] = json!(["tag:server"]);
        let phone = whose(PHONE).unwrap();
        assert!(!owned(&server, &phone, &[]));
        assert!(owned(&server, &phone, &[OWNER_LOGIN.to_string()]));
    }

    #[test]
    fn an_answer_that_says_too_little_is_a_no() {
        let phone = whose(PHONE).unwrap();
        let logins = [String::new()];
        assert!(!owned(&json!({}), &json!({}), &logins));
        assert!(!owned(&server(), &json!({}), &logins));
        assert!(!owned(&json!({}), &phone, &logins));
        // No account on either side is not the same account.
        let nobody = json!({"BackendState": "Running", "Self": {"UserID": 0}});
        assert!(!owned(&nobody, &json!({"Node": {"User": 0}}), &logins));
        // Signed out, or still starting.
        let mut stopped = server();
        stopped["BackendState"] = json!("NeedsLogin");
        assert!(!owned(&stopped, &phone, &logins));
        // Marks it does not understand count against the device.
        for (mark, value) in [
            ("Tags", json!("tag:tv")),
            ("Hostinfo", json!({"ShareeNode": 1})),
        ] {
            let mut odd = phone.clone();
            odd["Node"][mark] = value;
            assert!(!owned(&server(), &odd, &logins), "{mark}");
        }
    }

    #[test]
    fn the_address_is_the_one_tailscale_wrote() {
        let last = |values: &[&[u8]]| last_address(values).map(|ip| ip.to_string());
        assert_eq!(last(&[b"100.64.0.7"]).as_deref(), Some("100.64.0.7"));
        assert_eq!(
            last(&[b"9.9.9.9, 100.64.0.7"]).as_deref(),
            Some("100.64.0.7")
        );
        assert_eq!(
            last(&[b"fd7a:115c:a1e0::7"]).as_deref(),
            Some("fd7a:115c:a1e0::7")
        );
        assert_eq!(last(&[b"not an address"]), None);
        assert_eq!(last(&[b"100.64.0.7&x=1"]), None);
        assert_eq!(last(&[]), None);
    }

    #[test]
    fn tailscale_away_or_refusing_gives_no_answer() {
        let root = crate::testkit::temp_dir().join(format!("neko-owner-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let socket = root.join("tailscaled.sock");
        assert!(ask(&socket, THIS_SERVER).is_none());
        stand_in_tailscale(&socket);
        assert_eq!(ask(&socket, THIS_SERVER), Some(server()));
        assert_eq!(ask(&socket, &format!("{WHOSE}{PHONE}")), whose(PHONE));
        assert!(ask(&socket, &format!("{WHOSE}{UNKNOWN}")).is_none());
        let _ = std::fs::remove_dir_all(&root);
    }
}
