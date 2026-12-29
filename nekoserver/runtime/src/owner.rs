//! Who may see the dashboard: the server's owner, and nobody else.
//!
//! The web server (serve.rs) asks here about every request before it looks at anything else
//! in it. The answer is a Standing: the owner, someone else in the owner's own Tailscale
//! network, anyone else, or a program on this computer that used a wrong address. Only this file can make an `Owner`, and
//! serve.rs answers a route only when it is given one, so no route is without this check.
//!
//! The owner is whoever sits at the server itself, and a Tailscale device signed in with
//! the account this server is signed in with, or with a login the owner added (owners.rs:
//! "owners" under "dashboard" in the settings). A device shared in from another Tailscale
//! network, a tagged device (it belongs to no person) and a device Tailscale does not know
//! are not. Whenever this cannot be found out, the answer is no.
//!
//! Tailscale is only asked, over its own local socket, and nothing in it is ever changed.
//! Its answers are not kept: a device taken off Tailscale is out at its next request.
use crate::serve::{ask_control, connection_owner, Who};
use serde_json::{json, Value};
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
/// This server and every device its network has.
const EVERYONE: &str = "status";
const WHOSE: &str = "whois?addr=";
/// The longest wait for each part of an answer (it comes from this computer, in
/// milliseconds), and the longest answer read.
const WAIT: Duration = Duration::from_secs(2);
const ANSWER_LIMIT: u64 = 8_000_000;
/// The account Tailscale's own service runs as: root.
const TAILSCALE_ACCOUNT: u32 = 0;
/// The control service's answer to "who did the owner add?" (owners.rs). Only this web
/// server asks it: no page can.
pub const ADDED: &str = "owners_added";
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
    /// Someone else in the owner's own Tailscale network, whom the owner could add.
    Neighbour,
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
    /// The control service's socket: it reads the settings, with the people the owner added.
    control: PathBuf,
}

impl Door {
    pub fn new(tables: Vec<PathBuf>, tailscale: PathBuf, control: PathBuf) -> Self {
        Door {
            tables,
            tailscale,
            control,
        }
    }

    /// Who sent this request. Everything that comes from another device was passed on by
    /// Tailscale, which always says so; what was not is from this computer.
    pub fn standing(&self, stream: &TcpStream, sender: &Sender) -> Standing {
        if sender.forwarded {
            return self
                .device(stream, sender.forwarded_for)
                .unwrap_or(Standing::Stranger);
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

    /// Whose device this is, or None whenever it cannot be told. The address counts only
    /// when Tailscale itself passed the request on.
    fn device(&self, stream: &TcpStream, forwarded_for: &[&[u8]]) -> Option<Standing> {
        if connection_owner(&self.tables, stream) != Some(TAILSCALE_ACCOUNT) {
            return None;
        }
        let address = last_address(forwarded_for)?;
        let server = ask(&self.tailscale, THIS_SERVER)?;
        let caller = ask(&self.tailscale, &format!("{WHOSE}{address}"))?;
        Some(match relation(&server, &caller) {
            Relation::Outsider => Standing::Stranger,
            Relation::Neighbour if !self.added(&caller) => Standing::Neighbour,
            Relation::Neighbour | Relation::Account => Standing::Owner(Owner {
                who: Who {
                    local: false,
                    source: Some(format!("ip:{address}")),
                },
                login: login_of(&caller).map(str::to_string),
            }),
        })
    }

    /// The owner added this device's login. Nobody is added while the control service does
    /// not answer.
    fn added(&self, caller: &Value) -> bool {
        let answer = ask_control(&self.control, &json!({"op": ADDED})).unwrap_or(Value::Null);
        login_of(caller).is_some_and(|login| listed(&answer["owners"], login))
    }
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

/// What the device in Tailscale's answer is to this server.
#[derive(Debug, PartialEq)]
enum Relation {
    /// Signed in with the account this server is signed in with.
    Account,
    /// Another person's device in the same Tailscale network.
    Neighbour,
    /// Shared in from another network, tagged, or not told well enough.
    Outsider,
}
fn relation(server: &Value, caller: &Value) -> Relation {
    let (own, node) = (&server["Self"], &caller["Node"]);
    let shared_in = said_yes(&node["Hostinfo"]["ShareeNode"]);
    if server["BackendState"] != RUNNING || tagged(node) || shared_in {
        Relation::Outsider
    } else if same_account(own, &node["User"]) {
        Relation::Account
    } else if same_network(&own["DNSName"], &node["Name"]) {
        Relation::Neighbour
    } else {
        Relation::Outsider
    }
}
/// Tailscale is signed in and connected.
const RUNNING: &str = "Running";

/// `login` is one of the logins in this list.
pub fn listed(logins: &Value, login: &str) -> bool {
    let logins = logins.as_array().into_iter().flatten();
    logins
        .filter_map(Value::as_str)
        .any(|one| one.eq_ignore_ascii_case(login))
}

/// A person in this server's Tailscale network, as Tailscale names them.
#[derive(Debug, PartialEq)]
pub struct Person {
    pub login: String,
    pub name: String,
}
/// The people Tailscale knows of here. Names and logins only.
#[derive(Debug, Default, PartialEq)]
pub struct Network {
    /// The account this server is signed in with; None for a tagged server.
    pub account: Option<Person>,
    /// The other people with a device of their own in the same network.
    pub people: Vec<Person>,
    /// The logins of devices that are here only because something was shared.
    pub outsiders: Vec<String>,
}

/// The people in this server's network now, or None when Tailscale does not say.
pub fn network(tailscale: &Path) -> Option<Network> {
    let status = ask(tailscale, EVERYONE)?;
    (status["BackendState"] == RUNNING).then(|| network_of(&status))
}
fn network_of(status: &Value) -> Network {
    let own = &status["Self"];
    let person = |id: &Value| person_of(&status["User"][id.to_string()]);
    let mut found = Network::default();
    if !tagged(own) {
        found.account = person(&own["UserID"]);
    }
    for device in status["Peer"]
        .as_object()
        .into_iter()
        .flat_map(|m| m.values())
    {
        if tagged(device) || same_account(own, &device["UserID"]) {
            continue;
        }
        let Some(who) = person(&device["UserID"]) else {
            continue;
        };
        let shared =
            said_yes(&device["ShareeNode"]) || !same_network(&own["DNSName"], &device["DNSName"]);
        if shared {
            found.outsiders.push(who.login);
        } else if !found.people.contains(&who) {
            found.people.push(who);
        }
    }
    found.people.sort_by(|a, b| a.login.cmp(&b.login));
    found
}
fn person_of(profile: &Value) -> Option<Person> {
    let login = profile["LoginName"].as_str().filter(|l| plain_login(l))?;
    let name = profile["DisplayName"].as_str().unwrap_or("").trim();
    let name = name.chars().filter(|c| !c.is_control()).take(NAME_MOST);
    Some(Person {
        login: login.to_string(),
        name: name.collect(),
    })
}
/// The longest name shown for a person.
const NAME_MOST: usize = 80;

/// Why the owner still has to say who may see the dashboard (the collector's alert): other
/// people are in the network ("others"), or this server has a tag and so no account to go
/// by ("tagged"). None otherwise, and once the owner has said (`chosen`).
pub fn choice_due(status: &Value, chosen: bool) -> Option<&'static str> {
    if chosen || status["BackendState"] != RUNNING {
        None
    } else if tagged(&status["Self"]) {
        Some("tagged")
    } else {
        (!network_of(status).people.is_empty()).then_some("others")
    }
}

/// A tagged device belongs to no person, whoever set it up.
fn tagged(device: &Value) -> bool {
    match &device["Tags"] {
        Value::Null => false,
        Value::Array(tags) => !tags.is_empty(),
        _ => true,
    }
}

/// A mark Tailscale leaves out when it does not hold. Anything it may mean counts as yes.
fn said_yes(mark: &Value) -> bool {
    !matches!(mark, Value::Null | Value::Bool(false))
}

/// `user` is the account this server is signed in with. A tagged server has none.
fn same_account(own: &Value, user: &Value) -> bool {
    let account = own["UserID"].as_u64().filter(|id| *id != 0);
    !tagged(own) && account.is_some() && account == user.as_u64()
}

/// Both names end in the same Tailscale network's name.
fn same_network(own: &Value, other: &Value) -> bool {
    match (network_name(own), network_name(other)) {
        (Some(ours), Some(theirs)) => ours.eq_ignore_ascii_case(theirs),
        _ => false,
    }
}
/// "tail1234.ts.net" of "phone.tail1234.ts.net."
fn network_name(name: &Value) -> Option<&str> {
    let (_, network) = name.as_str()?.trim_end_matches('.').split_once('.')?;
    Some(network).filter(|n| !n.is_empty())
}

/// The login Tailscale gives for a device, when it is plain text.
fn login_of(caller: &Value) -> Option<&str> {
    caller["UserProfile"]["LoginName"]
        .as_str()
        .filter(|login| plain_login(login))
}
pub fn plain_login(login: &str) -> bool {
    (1..=LOGIN_MOST).contains(&login.len()) && login.bytes().all(|b| b.is_ascii_graphic())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::{
        io::{BufRead, BufReader},
        os::unix::net::UnixListener,
        thread,
    };

    /// The owner's own devices in the stand-in network, and one device of each other kind.
    pub(crate) const PHONE: &str = "100.64.0.7";
    pub(crate) const TABLET: &str = "100.64.0.9";
    pub(crate) const RELATIVE: &str = "100.64.0.20";
    /// Another person in the same network, whom the tests' owner added (serve.rs).
    pub(crate) const ADDED_DEVICE: &str = "100.64.0.21";
    pub(crate) const SHARED_IN: &str = "100.64.0.30";
    pub(crate) const TAGGED: &str = "100.64.0.40";
    pub(crate) const UNKNOWN: &str = "100.64.0.99";
    pub(crate) const OWNER_LOGIN: &str = "amy@example.com";
    pub(crate) const RELATIVE_LOGIN: &str = "sam@example.com";
    pub(crate) const FRIEND_LOGIN: &str = "kim@example.com";

    const OWNER_ID: u64 = 7_000_000_000_000_001;
    const RELATIVE_ID: u64 = 7_000_000_000_000_002;
    const FRIEND_ID: u64 = 7_000_000_000_000_003;
    const ADDED_ID: u64 = 7_000_000_000_000_004;

    /// This server and the devices of its network, as Tailscale tells them.
    pub(crate) fn server() -> Value {
        json!({
            "BackendState": "Running",
            "Self": {"UserID": OWNER_ID, "DNSName": "neko.tail1234.ts.net."},
            "User": {
                (OWNER_ID.to_string()): {"LoginName": OWNER_LOGIN, "DisplayName": "Amy"},
                (RELATIVE_ID.to_string()): {"LoginName": RELATIVE_LOGIN, "DisplayName": "Sam"},
                (FRIEND_ID.to_string()): {"LoginName": FRIEND_LOGIN, "DisplayName": "Kim"},
            },
            "Peer": {
                "a": {"UserID": OWNER_ID, "DNSName": "phone.tail1234.ts.net."},
                "b": {"UserID": RELATIVE_ID, "DNSName": "sam.tail1234.ts.net."},
                "c": {"UserID": RELATIVE_ID, "DNSName": "sams-tablet.tail1234.ts.net."},
                "d": {"UserID": FRIEND_ID, "DNSName": "pc.tail9999.ts.net.", "ShareeNode": true},
                "e": {"UserID": OWNER_ID, "DNSName": "tv.tail1234.ts.net.", "Tags": ["tag:tv"]},
            },
        })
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
            ADDED_DEVICE => Some(device(ADDED_ID, "kid.tail1234.ts.net.", "kid@example.com")),
            SHARED_IN => {
                let mut friend = device(FRIEND_ID, "pc.tail9999.ts.net.", FRIEND_LOGIN);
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
                    None => [THIS_SERVER, EVERYONE].contains(&question).then(server),
                };
                let _ = match answer {
                    Some(v) => write!(s, "HTTP/1.0 200 OK\r\n\r\n{v:#}\n"),
                    None => write!(s, "HTTP/1.0 404 Not Found\r\n\r\nno match for IP:port\n"),
                };
            }
        });
    }

    #[test]
    fn each_kind_of_device_is_told_apart() {
        let seen = |address: &str| relation(&server(), &whose(address).unwrap());
        assert_eq!(seen(PHONE), Relation::Account);
        assert_eq!(seen(RELATIVE), Relation::Neighbour);
        assert_eq!(seen(SHARED_IN), Relation::Outsider);
        assert_eq!(seen(TAGGED), Relation::Outsider);
    }

    #[test]
    fn someone_from_another_network_or_a_tagged_device_is_never_a_neighbour() {
        let sam = whose(RELATIVE).unwrap();
        let mut elsewhere = sam.clone();
        elsewhere["Node"]["Name"] = json!("sam.tail9999.ts.net.");
        let mut shared = sam.clone();
        shared["Node"]["Hostinfo"]["ShareeNode"] = json!(true);
        let mut tagged = sam;
        tagged["Node"]["Tags"] = json!(["tag:tv"]);
        for device in [elsewhere, shared, tagged] {
            assert_eq!(relation(&server(), &device), Relation::Outsider, "{device}");
        }
    }

    #[test]
    fn a_tagged_server_has_no_account_of_its_own() {
        let mut server = server();
        server["Self"]["Tags"] = json!(["tag:server"]);
        assert_eq!(
            relation(&server, &whose(PHONE).unwrap()),
            Relation::Neighbour
        );
        assert_eq!(network_of(&server).account, None);
        assert_eq!(choice_due(&server, false), Some("tagged"));
        assert_eq!(choice_due(&server, true), None);
    }

    #[test]
    fn an_answer_that_says_too_little_is_an_outsider() {
        let phone = whose(PHONE).unwrap();
        let mut stopped = server();
        stopped["BackendState"] = json!("NeedsLogin");
        let nobody = json!({"BackendState": "Running", "Self": {"UserID": 0}});
        for (own, device) in [
            (json!({}), json!({})),
            (server(), json!({})),
            (json!({}), phone.clone()),
            (nobody, json!({"Node": {"User": 0}})),
            (stopped, phone.clone()),
        ] {
            assert_eq!(
                relation(&own, &device),
                Relation::Outsider,
                "{own} {device}"
            );
        }
        // Marks it does not understand count against the device.
        for (mark, value) in [
            ("Tags", json!("tag:tv")),
            ("Hostinfo", json!({"ShareeNode": 1})),
        ] {
            let mut odd = phone.clone();
            odd["Node"][mark] = value;
            assert_eq!(relation(&server(), &odd), Relation::Outsider, "{mark}");
        }
    }

    #[test]
    fn the_network_names_each_person_once_and_outsiders_apart() {
        let person = |login: &str, name: &str| Person {
            login: login.into(),
            name: name.into(),
        };
        assert_eq!(
            network_of(&server()),
            Network {
                account: Some(person(OWNER_LOGIN, "Amy")),
                people: vec![person(RELATIVE_LOGIN, "Sam")],
                outsiders: vec![FRIEND_LOGIN.to_string()],
            }
        );
        assert_eq!(network_of(&json!({})), Network::default());
    }

    #[test]
    fn the_owner_is_asked_only_while_there_is_something_to_choose() {
        assert_eq!(choice_due(&server(), false), Some("others"));
        assert_eq!(choice_due(&server(), true), None);
        // Nobody else in the network: a friend's shared-in device is no reason to ask.
        let mut alone = server();
        for theirs in ["b", "c"] {
            alone["Peer"].as_object_mut().unwrap().remove(theirs);
        }
        assert_eq!(choice_due(&alone, false), None);
        assert_eq!(choice_due(&json!({"BackendState": "Stopped"}), false), None);
        assert_eq!(choice_due(&Value::Null, false), None);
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
