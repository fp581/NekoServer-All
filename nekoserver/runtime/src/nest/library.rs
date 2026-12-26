//! The family library: films, shows and music shared with
//! family by streaming, never by copying.
//!
//! A second Tailscale machine of the server's own, `<server>-library` (machine::LIBRARY,
//! compose/family-library.yaml), passes through only the ports setup listed for it
//! (Jellyfin, Navidrome, and Seerr for requests). The owner shares that machine with a
//! family member in Tailscale; this file makes the family member their own logins in
//! those apps, limited to the libraries the owner chose, and with limits.
//!
//! Only what the owner chooses is shared, never everything by default. In Jellyfin each
//! family member is given one of three ways (`WAYS`): everything in the chosen libraries;
//! everything except the titles the owner unticks (a tag of theirs on each, which their
//! policy blocks); or only the titles the owner picks (a tag of theirs on each, which
//! their policy requires: a new member sees nothing until something is picked). A tag on
//! a series reaches its seasons and episodes (Jellyfin passes it down, and reads tags
//! inherited from parents). Navidrome shares whole libraries only.
//!
//! Jellyfin applies a family member's quality cap only to someone outside the home, and
//! every private address counts as home by default, the library machine's too. So
//! Jellyfin's home networks are written out (the private ones) with the
//! library machine's own address taken out, and remote connections allowed: then the
//! library machine, and nothing else, is outside (`network_with`).
//!
//! It runs in the control service (behind the PIN), which reaches the apps on this
//! server's own address (127.0.0.1) only, as the dashboard's other app controls do.
//! A family member's password is made here and shown once on the page: it is kept only
//! as the apps keep it (hashed by Jellyfin, encrypted by Navidrome), never in our files.
//! What NekoServer keeps of each member (members.json) always says what is really in
//! the apps: it is written on every way out of a change, also when one step failed.

use super::machine::{Pass, LIBRARY};
use super::{read, write, Place};
use crate::common::{self, Error, ErrorKind, Result};
use crate::media::{call, JELLYFIN_SIGN_IN};
use crate::words::{filled, sentences, Given};
use serde_json::{json, Value};
use std::cell::OnceCell;
use std::path::{Path, PathBuf};
use std::time::Duration;

/// The most family members one library has: each one's streams use the owner's upload.
const MOST_MEMBERS: usize = 20;
/// The most devices the page lets one family member have signed in at once.
const MOST_STREAMS: u64 = 5;
/// The highest quality cap the page takes, in Mbps (0: no cap).
const MOST_MBPS: u64 = 200;
/// The most films, or seasons, one family member may ask for in a week.
const MOST_REQUESTS: u64 = 50;
/// The Jellyfin playlist every family member may add to.
const PICKS: &str = "Family picks";
/// Seerr's permission to ask for films and shows (its REQUEST), and nothing else: above
/// all not AUTO_APPROVE, so the owner approves every request.
const SEERR_REQUEST: u64 = 32;
/// How many days Seerr counts a request limit over.
const WEEK: u64 = 7;
/// The most titles one list shows, and one "Select all shown" changes.
const MOST_SHOWN: usize = 200;
/// The most titles one family member has marked (picked, or hidden).
const MOST_MARKED: usize = 3000;
/// How long a question to an app may take: a large library's list is slow.
const ASKING: Duration = Duration::from_secs(30);
/// How long a change in an app may take: a tag put on a long series is put on each of
/// its episodes.
const CHANGING: Duration = Duration::from_secs(120);
/// How long a page's change waits for another one to the family members to finish.
const LOCK_WAIT: Duration = Duration::from_secs(60);
/// The apps' Docker network (compose/*.yaml), where Jellyfin sees the library machine.
const MEDIA_NETWORK: &str = "nekoserver-media";
/// The networks Jellyfin counts as home when it is told none: every private one and the
/// server itself. Written out, so the library machine's address can be taken out.
const HOME: [&str; 4] = [
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "127.0.0.0/8",
];
/// The films and shows a family member sees, in Jellyfin: "picked" (only the titles the
/// owner picks), "except" (everything in the chosen libraries but the titles unticked),
/// "all" (everything in the chosen libraries, also what is added later).
pub const WAYS: [&str; 3] = ["picked", "except", "all"];

/// The tag that marks a title for family member `member` in their way: shared with them
/// ("picked") or hidden from them ("except"). None for "all".
pub fn tag_of(way: &str, member: &str) -> Option<String> {
    match way {
        "picked" => Some(format!("nekoserver-share-{member}")),
        "except" => Some(format!("nekoserver-hide-{member}")),
        _ => None,
    }
}

/// The library's own folder on the app SSD (root only).
fn folder(place: &Place) -> PathBuf {
    place.folder.join("library")
}

/// The family members: who they are, their ids in each app, and the titles marked for
/// them. Never their password.
fn members_file(place: &Place) -> PathBuf {
    folder(place).join("members.json")
}

/// The family members as kept, and the whole file (it also holds the playlist's id).
fn members_of(place: &Place) -> (Value, Vec<Value>) {
    let all = read(&members_file(place));
    let members = all["members"].as_array().cloned().unwrap_or_default();
    (all, members)
}

/// Keep `members` in the file, then give `done`: a change that failed half-way is kept as
/// far as it went, so the list matches the apps.
fn kept<T>(place: &Place, mut all: Value, members: Vec<Value>, done: Result<T>) -> Result<T> {
    all["members"] = json!(members);
    write(&members_file(place), &all)?;
    done
}

/// One change to the family members at a time: the control service answers each page in
/// a thread of its own, and two changes at once would each write the list they read.
fn one_at_a_time(place: &Place) -> Result<std::fs::File> {
    common::lock_wait(&folder(place).join("members.lock"), LOCK_WAIT)
}

/// The apps of this library and how to reach them, for one request of the page. Each
/// sign-in is made once per request: Navidrome refuses a sixth one within 20 seconds.
struct Apps {
    /// The app SSD (NekoServer's keys and logins for the apps are on it).
    data: PathBuf,
    passes: Vec<Pass>,
    navidrome: OnceCell<String>,
    /// The Jellyfin administrator setup made: (their id, a session of theirs).
    admin: OnceCell<(String, String)>,
}

impl Apps {
    /// The library's apps. `set_up`: the request needs the library set up here (adding,
    /// changing, picking). Listing and removing work without it, so family members stay
    /// listed, and can be removed, after the library was switched off.
    fn open(place: &Place, library: &Value, set_up: bool) -> Result<Apps> {
        let passes = Pass::list(&library["passes"]);
        if set_up && (!place.host_enabled() || passes.is_empty()) {
            return Err(Error::new("The family library is not set up. It needs Family Nest to store family backups, and Jellyfin or Navidrome. When you have those, run setup again: sudo bash install.sh"));
        }
        let data = place
            .folder
            .parent()
            .unwrap_or(Path::new("/"))
            .to_path_buf();
        common::directory(&folder(place), 0o700)?;
        Ok(Apps {
            data,
            passes,
            navidrome: OnceCell::new(),
            admin: OnceCell::new(),
        })
    }

    fn has(&self, app: &str) -> bool {
        self.passes.iter().any(|p| p.app == app)
    }

    /// The logins setup keeps (shared.json "secrets"/"accounts", account_store.py), for
    /// the administrators' sign-ins.
    fn saved_login(&self, app: &str) -> Value {
        let saved = common::json(
            &self.data.join(common::shared("secrets", "accounts")),
            128_000,
        );
        json!({"username": saved["apps"][app]["username"], "password": saved["apps"][app]["password"]})
    }

    /// One request to `app`: a question within ASKING, a change within CHANGING.
    fn ask(
        &self,
        app: &str,
        method: &str,
        path: &str,
        auth: Option<(&str, &str)>,
        body: Option<&Value>,
    ) -> Result<Value> {
        let wait = if method == "GET" { ASKING } else { CHANGING };
        let word = match app {
            "jellyfin" => "Jellyfin",
            "navidrome" => "Navidrome",
            _ => "Seerr",
        };
        call(app, method, path, auth, body, wait).map_err(|e| plain(word, e))
    }

    /// Jellyfin with setup's own key for it (secrets/jellyfin-readiness.key): an API key,
    /// which may do everything an administrator may, except act as one of the users.
    fn jellyfin(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        let key = crate::media::jellyfin_key(&self.data, &Value::Null, "").ok_or_else(|| {
            Error::new(
                "NekoServer has no key for Jellyfin yet. Run setup again: sudo bash install.sh",
            )
        })?;
        self.ask("jellyfin", method, path, Some(("X-Emby-Token", &key)), body)
    }

    /// The Jellyfin administrator's id and a session of theirs: a playlist is shared by its
    /// owner, so Family picks is made and shared as them.
    fn admin(&self) -> Result<&(String, String)> {
        if let Some(admin) = self.admin.get() {
            return Ok(admin);
        }
        let login = self.saved_login("jellyfin");
        let answer = self.ask(
            "jellyfin",
            "POST",
            "/Users/AuthenticateByName",
            Some((JELLYFIN_SIGN_IN, "-")),
            Some(&json!({"Username": login["username"], "Pw": login["password"]})),
        )?;
        let (Some(id), Some(token), true) = (
            answer["User"]["Id"].as_str(),
            answer["AccessToken"].as_str(),
            answer["User"]["Policy"]["IsAdministrator"] == true,
        ) else {
            return Err(Error::new(
                "Jellyfin did not let NekoServer sign in as its administrator",
            ));
        };
        Ok(self
            .admin
            .get_or_init(|| (id.to_string(), token.to_string())))
    }

    /// Jellyfin as its administrator (admin).
    fn as_admin(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        let (_, token) = self.admin()?;
        self.ask(
            "jellyfin",
            method,
            path,
            Some(("X-Emby-Token", token)),
            body,
        )
    }

    /// Navidrome as its administrator, whose login setup keeps.
    fn navidrome(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        let token = match self.navidrome.get() {
            Some(token) => token,
            None => {
                let login = self.saved_login("navidrome");
                let answer = self.ask("navidrome", "POST", "/auth/login", None, Some(&login))?;
                let token = answer["token"]
                    .as_str()
                    .ok_or_else(|| Error::new("Navidrome did not let NekoServer sign in"))?;
                self.navidrome.get_or_init(|| token.to_string())
            }
        };
        self.ask(
            "navidrome",
            method,
            path,
            Some(("X-ND-Authorization", token)),
            body,
        )
    }

    /// Seerr's API key, when Seerr is set up here (its own settings file).
    fn seerr_key(&self) -> Option<String> {
        let saved = common::json(&self.data.join("appdata/seerr/settings.json"), 2_000_000);
        saved["main"]["apiKey"]
            .as_str()
            .filter(|k| !k.is_empty())
            .map(str::to_string)
    }

    fn seerr(&self, key: &str, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        self.ask(
            "seerr",
            method,
            &format!("/api/v1{path}"),
            Some(("X-Api-Key", key)),
            body,
        )
    }

    /// The libraries the owner may choose from: {"jellyfin": [{id, name}], "navidrome": [...]},
    /// and under "unanswered" why an app could not list its own, so a slow Navidrome does
    /// not hold up a change to a member who only uses Jellyfin.
    fn choices(&self) -> Value {
        let mut found = json!({});
        if self.has("jellyfin") {
            match self.jellyfin("GET", "/Library/MediaFolders", None) {
                Ok(folders) => {
                    found["jellyfin"] = folders["Items"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .map(|f| json!({"id": f["Id"], "name": f["Name"]}))
                        .collect()
                }
                Err(e) => found["unanswered"]["jellyfin"] = json!(e.to_string()),
            }
        }
        if self.has("navidrome") {
            match self.navidrome("GET", "/api/library", None) {
                Ok(libraries) => {
                    found["navidrome"] = libraries
                        .as_array()
                        .into_iter()
                        .flatten()
                        .map(|l| json!({"id": id_text(&l["id"]), "name": l["name"]}))
                        .collect()
                }
                Err(e) => found["unanswered"]["navidrome"] = json!(e.to_string()),
            }
        }
        found
    }

    /// Put `tag` on Jellyfin's item `id`, or take it off, and read it back: only a change
    /// Jellyfin kept counts. Jellyfin changes an item only as a whole, so it is read as it
    /// is and sent back with only its tags changed (a series passes the change on to its
    /// seasons and episodes). Its tags are locked too, so a metadata refresh never drops
    /// the share.
    fn tag_item(&self, id: &str, tag: &str, on: bool) -> Result<()> {
        let (admin, _) = self.admin()?;
        let path = format!("/Items/{id}?userId={admin}");
        let mut item = self.jellyfin("GET", &path, None)?;
        if has_tag(&item, tag) == on {
            return Ok(());
        }
        item["Tags"] = json!(with_tag(&item["Tags"], tag, on));
        item["LockedFields"] = json!(with_tag(&item["LockedFields"], "Tags", true));
        self.jellyfin("POST", &format!("/Items/{id}"), Some(&item))?;
        if has_tag(&self.jellyfin("GET", &path, None)?, tag) != on {
            return Err(Error::new(&filled(
                "Jellyfin did not save the change to {title}",
                &[("title", &Given(item["Name"].as_str().unwrap_or("a title")))],
            )));
        }
        Ok(())
    }

    /// The library machine counted as outside the home by Jellyfin, so the family's
    /// quality caps hold (see the top of this file). Changed only when it differs; the
    /// address it took out last is kept, to put it back when the machine's changes.
    fn jellyfin_network(&self, place: &Place) -> Result<()> {
        let address = machine_address()
            .ok_or_else(|| Error::new("The family library's Tailscale machine is not running"))?;
        let file = folder(place).join("jellyfin-network.json");
        let before = read(&file)["outside"].as_str().map(str::to_string);
        let current = self.jellyfin("GET", "/System/Configuration/network", None)?;
        if let Some(changed) = network_with(&current, &address, before.as_deref()) {
            self.jellyfin("POST", "/System/Configuration/network", Some(&changed))?;
        }
        write(&file, &json!({"outside": address}))
    }
}

/// Whether Jellyfin's `item` carries `tag`.
fn has_tag(item: &Value, tag: &str) -> bool {
    item["Tags"]
        .as_array()
        .is_some_and(|tags| tags.iter().any(|t| t == tag))
}

/// A list of words (`list`, as Jellyfin gave it) with `word` in it, or not.
fn with_tag(list: &Value, word: &str, on: bool) -> Vec<String> {
    let mut words: Vec<String> = list
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|w| *w != word)
        .map(str::to_string)
        .collect();
    if on {
        words.push(word.to_string());
    }
    words
}

/// The library machine's address on the apps' network: what Jellyfin sees it come from.
/// It may change when the machine starts again, so it is looked at each time.
fn machine_address() -> Option<String> {
    let (code, said) = common::probe(
        &[
            "docker",
            "inspect",
            "--format",
            "{{json .NetworkSettings.Networks}}",
            LIBRARY.container,
        ],
        20,
    );
    let networks: Value = serde_json::from_str(said.trim())
        .ok()
        .filter(|_| code == 0)?;
    networks[MEDIA_NETWORK]["IPAddress"]
        .as_str()
        .filter(|a| a.parse::<std::net::Ipv4Addr>().is_ok())
        .map(str::to_string)
}

/// Jellyfin's network settings (`current`) with the library machine at `address` counted
/// as outside the home, or None when they say so already. The home networks are the owner's
/// own when they wrote some, else every private one (Jellyfin's own choice when none is
/// written); the address taken out `before` is put back. Remote connections are allowed:
/// with the library machine taken out, it is the only thing outside (the apps are reached
/// only through this server), and Jellyfin refuses everything outside otherwise.
pub fn network_with(current: &Value, address: &str, before: Option<&str>) -> Option<Value> {
    let outside = format!("!{address}/32");
    let earlier = before.map(|b| format!("!{b}/32"));
    let mut subnets: Vec<String> = current["LocalNetworkSubnets"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|s| Some(s.to_string()) != earlier && *s != outside)
        .map(str::to_string)
        .collect();
    if subnets.iter().all(|s| s.starts_with('!')) {
        subnets.extend(HOME.iter().map(ToString::to_string));
    }
    subnets.push(outside);
    let mut changed = current.clone();
    changed["LocalNetworkSubnets"] = json!(subnets);
    changed["EnableRemoteAccess"] = json!(true);
    (changed != *current).then_some(changed)
}

/// Every 10 minutes, in the nest's host job: the library machine kept passing through its
/// apps, and counted as outside the home by Jellyfin. After a restart the machine may
/// come back with another address, and the family's quality caps must not wait for the
/// owner to open the page. What fails is said on the page when it is opened.
pub fn keep(place: &Place) {
    let library = common::json(Path::new(super::fact("library_settings")), 64_000);
    let Ok(apps) = Apps::open(place, &library, true) else {
        return;
    };
    if LIBRARY.status()["state"] != "on" {
        return;
    }
    let _ = LIBRARY.serve(&apps.passes);
    if apps.has("jellyfin") {
        let _ = apps.jellyfin_network(place);
    }
}
/// An app's error in words for the page; "not there" is kept as it is, since removing a
/// login that is gone already is no error. An app that refuses the connection is stopped,
/// most often by a job that stops the apps for a while (a backup, the monthly check).
fn plain(app: &str, e: Error) -> Error {
    if e.is(ErrorKind::NotThere) {
        return e;
    }
    match e.to_string() {
        said if said.contains("Connection refused") => Error::new(&filled(
            "{app} is not running right now. If a backup or an update is running, {app} starts again on its own when that is done. Otherwise, restart it from its menu on the Apps page",
            &[("app", &app)],
        )),
        said => Error::new(&filled(
            "{app} did not make the change. The error: {error}",
            &[("app", &app), ("error", &said)],
        )),
    }
}

/// An app's id as text: Jellyfin's are text, Navidrome's library ids are numbers.
fn id_text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        other => other.to_string(),
    }
}

/// A family member's login name in the apps, from the name the owner typed: "Amy Levi"
/// gives "amy-levi". None when nothing of it can be used.
pub fn login_name(name: &str) -> Option<String> {
    let words: Vec<String> = name
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_ascii_lowercase)
        .collect();
    let login: String = words.join("-").chars().take(30).collect();
    let login = login.trim_end_matches('-').to_string();
    (!login.is_empty()).then_some(login)
}

/// A new password from 16 random hex digits, in groups of four so it can be typed on a
/// TV remote: "3f9a-0c41-77be-d2e8".
pub fn password_from(hex: &str) -> String {
    hex.as_bytes()
        .chunks(4)
        .map(|c| String::from_utf8_lossy(c).to_string())
        .collect::<Vec<_>>()
        .join("-")
}

/// What the owner chose for a family member.
#[derive(Debug, PartialEq)]
pub struct Chosen {
    pub name: String,
    pub email: String,
    /// (app, library id, library name)
    pub libraries: Vec<(String, String, String)>,
    /// One of WAYS.
    pub way: String,
    pub streams: u64,
    pub quality_mbps: u64,
    pub movies_week: u64,
    pub seasons_week: u64,
}

impl Chosen {
    /// The page's request, checked against the libraries there are (`choices`). The name
    /// and email only for a new family member (`new`).
    pub fn from_request(request: &Value, choices: &Value, new: bool) -> Result<Chosen> {
        let text = |key: &str| request[key].as_str().unwrap_or("").trim().to_string();
        let (name, email) = (text("name"), text("email"));
        if new && (name.is_empty() || name.chars().count() > 40) {
            return Err(Error::new(
                "Type the family member's name (up to 40 letters)",
            ));
        }
        if new && !email.is_empty() && (!email.contains('@') || email.len() > 100) {
            return Err(Error::new(
                "Enter their Tailscale login: the email address they sign in to Tailscale with",
            ));
        }
        let mut libraries = vec![];
        for word in request["libraries"].as_array().into_iter().flatten() {
            let (app, id) = word
                .as_str()
                .unwrap_or("")
                .split_once(':')
                .unwrap_or(("", ""));
            let found = choices[app]
                .as_array()
                .into_iter()
                .flatten()
                .find(|l| l["id"].as_str() == Some(id))
                .ok_or_else(|| match choices["unanswered"][app].as_str() {
                    Some(e) => Error::new(e),
                    None => Error::new(
                        "One of the libraries you chose no longer exists. Press Refresh library and choose again",
                    ),
                })?;
            libraries.push((
                app.to_string(),
                id.to_string(),
                found["name"].as_str().unwrap_or(id).to_string(),
            ));
        }
        if libraries.is_empty() {
            return Err(Error::new("Choose at least one library to share"));
        }
        let number = |key: &str, least: u64, most: u64, sentence: &str| {
            request[key]
                .as_u64()
                .filter(|n| (least..=most).contains(n))
                .ok_or_else(|| Error::new(&filled(sentence, &[("least", &least), ("most", &most)])))
        };
        let way = request["way"].as_str().unwrap_or("");
        if !WAYS.contains(&way) {
            return Err(Error::new(
                "Choose which films and shows they see: only the ones you choose, all except the ones you hide, or everything",
            ));
        }
        Ok(Chosen {
            name,
            email,
            libraries,
            way: way.to_string(),
            streams: number(
                "streams",
                1,
                MOST_STREAMS,
                "Choose from {least} to {most} devices signed in at the same time",
            )?,
            quality_mbps: number(
                "quality_mbps",
                0,
                MOST_MBPS,
                "Choose a quality limit from {least} to {most} Mbps",
            )?,
            // Seerr reads 0 as "no limit", so the least is one a week.
            movies_week: number(
                "movies_week",
                1,
                MOST_REQUESTS,
                "Choose from {least} to {most} films a week",
            )?,
            seasons_week: number(
                "seasons_week",
                1,
                MOST_REQUESTS,
                "Choose from {least} to {most} seasons a week",
            )?,
        })
    }

    /// The ids of the libraries chosen in `app`.
    fn ids(&self, app: &str) -> Vec<String> {
        self.libraries
            .iter()
            .filter(|l| l.0 == app)
            .map(|l| l.1.clone())
            .collect()
    }

    /// What is kept of the choice in the member's record.
    fn record(&self, member: &mut Value) {
        member["libraries"] = self
            .libraries
            .iter()
            .map(|(app, id, name)| json!({"app": app, "id": id, "name": name}))
            .collect();
        member["way"] = json!(self.way);
        member["streams"] = json!(self.streams);
        member["quality_mbps"] = json!(self.quality_mbps);
        member["movies_week"] = json!(self.movies_week);
        member["seasons_week"] = json!(self.seasons_week);
    }
}

/// A family member's Jellyfin policy: the user's own (`current`, as Jellyfin gave it,
/// so the fields Jellyfin needs back are kept) with only the chosen libraries, seen in
/// the chosen way (their tag required, or blocked, or neither), at most `streams` devices
/// signed in at once, the quality cap (`mbps`, 0 none), and nothing that changes the
/// owner's server or copies films away.
pub fn family_policy(current: &Value, member: &str, chosen: &Chosen) -> Value {
    let (folders, streams, mbps) = (chosen.ids("jellyfin"), chosen.streams, chosen.quality_mbps);
    let tag = tag_of(&chosen.way, member);
    let (allowed, blocked) = match chosen.way.as_str() {
        "picked" => (tag.into_iter().collect::<Vec<_>>(), vec![]),
        "except" => (vec![], tag.into_iter().collect()),
        _ => (vec![], vec![]),
    };
    let mut policy = match current {
        Value::Object(_) => current.clone(),
        _ => json!({}),
    };
    let set = [
        ("IsAdministrator", json!(false)),
        // Not listed on the sign-in screens of the owner's own TVs.
        ("IsHidden", json!(true)),
        ("IsDisabled", json!(false)),
        ("EnableAllFolders", json!(false)),
        ("EnabledFolders", json!(folders)),
        ("AllowedTags", json!(allowed)),
        ("BlockedTags", json!(blocked)),
        // Channels (plugins' online videos) are not the owner's library: none.
        ("EnableAllChannels", json!(false)),
        ("EnabledChannels", json!([])),
        ("EnableRemoteAccess", json!(true)),
        // Jellyfin counts devices signed in, not films playing.
        ("MaxActiveSessions", json!(streams)),
        ("RemoteClientBitrateLimit", json!(mbps * 1_000_000)),
        // Streaming, not copying: no downloads, and nothing deleted or changed.
        ("EnableContentDownloading", json!(false)),
        ("EnableContentDeletion", json!(false)),
        ("EnableContentDeletionFromFolders", json!([])),
        ("EnableCollectionManagement", json!(false)),
        ("EnableSubtitleManagement", json!(false)),
        ("EnableLiveTvManagement", json!(false)),
        ("EnableLiveTvAccess", json!(false)),
        ("EnablePublicSharing", json!(false)),
        ("EnableRemoteControlOfOtherUsers", json!(false)),
        ("EnableSharedDeviceControl", json!(false)),
        // A lower quality needs the server to convert the film as it plays.
        ("EnableVideoPlaybackTranscoding", json!(true)),
        ("EnableAudioPlaybackTranscoding", json!(true)),
        ("EnablePlaybackRemuxing", json!(true)),
    ];
    for (key, value) in set {
        policy[key] = value;
    }
    policy
}

/// A family member's Seerr settings (`current`, as Seerr gave them, so their own choices
/// are kept) with the request limits: so many films and seasons a week.
pub fn seerr_limits(current: &Value, name: &str, movies: u64, seasons: u64) -> Value {
    let mut settings = match current {
        Value::Object(_) => current.clone(),
        _ => json!({}),
    };
    if settings["username"].as_str().unwrap_or("").is_empty() {
        settings["username"] = json!(name);
    }
    settings["movieQuotaLimit"] = json!(movies);
    settings["movieQuotaDays"] = json!(WEEK);
    settings["tvQuotaLimit"] = json!(seasons);
    settings["tvQuotaDays"] = json!(WEEK);
    settings
}

/// Save a member's Seerr request limits, keeping the rest of their Seerr settings.
fn save_seerr_limits(apps: &Apps, key: &str, id: u64, name: &str, chosen: &Chosen) -> Result<()> {
    let path = format!("/user/{id}/settings/main");
    let current = apps.seerr(key, "GET", &path, None)?;
    let settings = seerr_limits(&current, name, chosen.movies_week, chosen.seasons_week);
    apps.seerr(key, "POST", &path, Some(&settings)).map(|_| ())
}

/// Everything the "Share your library" cards show. The library machine is also kept
/// passing through exactly its apps' ports here, and counted as outside the home by
/// Jellyfin (only what differs is changed).
pub fn state(place: &Place, library: &Value) -> Result<Value> {
    let apps = Apps::open(place, library, false)?;
    let (_, members) = members_of(place);
    let mut problems = vec![];
    let (mut machine, mut capped, mut choices) = (json!({"state": "off"}), false, json!({}));
    if apps.passes.is_empty() || !place.host_enabled() {
        if members.is_empty() {
            return Ok(json!({"ok": true, "library": null}));
        }
        problems.push("The family library is switched off on your server. It needs Family Nest to store family backups, and Jellyfin or Navidrome. The family members below keep their logins in the apps until you remove them.".to_string());
    } else {
        machine = LIBRARY.status();
        if machine["state"] == "on" {
            if let Err(e) = LIBRARY.serve(&apps.passes) {
                problems.push(e.to_string());
            }
            if apps.has("jellyfin") {
                match apps.jellyfin_network(place) {
                    Ok(()) => capped = true,
                    Err(e) => problems.push(filled(
                        "The quality limits are not working. {error}",
                        &[("error", &e)],
                    )),
                }
            }
        }
        choices = apps.choices();
        let unanswered = choices["unanswered"].as_object().into_iter().flatten();
        problems.extend(unanswered.filter_map(|(_, e)| e.as_str().map(str::to_string)));
    }
    Ok(json!({"ok": true, "library": {
        "machine": machine,
        "apps": apps.passes.iter().map(|p| json!({"app": p.app, "port": p.port})).collect::<Vec<_>>(),
        "seerr": apps.has("seerr") && apps.has("jellyfin") && apps.seerr_key().is_some(),
        "quality_cap": capped,
        "choices": choices,
        "members": members,
        "problems": problems,
    }}))
}

/// "Sign the library in to Tailscale": as the nest's (page::machine_sign_in).
pub fn sign_in(place: &Place, library: &Value) -> Result<Value> {
    Apps::open(place, library, true)?;
    if LIBRARY.status()["state"] != "on" {
        LIBRARY.ask_sign_in(place.settings["host"]["host_name"].as_str().unwrap_or(""))?;
    }
    state(place, library)
}

/// The logins made so far for a new family member, removed again when a later step
/// fails, so a half-made member is never left in the apps.
#[derive(Default)]
struct Made {
    login: String,
    jellyfin: Option<String>,
    navidrome: Option<String>,
}

/// "Add a family member": their logins made, the libraries and limits set, and their
/// password returned to be shown once.
pub fn add(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library, true)?;
    let chosen = Chosen::from_request(request, &apps.choices(), true)?;
    let _one = one_at_a_time(place)?;
    let (mut all, mut members) = members_of(place);
    if members.len() >= MOST_MEMBERS {
        return Err(Error::new(&filled(
            "The library already has {most} family members, which is the most it can have",
            &[("most", &MOST_MEMBERS)],
        )));
    }
    let login = login_name(&chosen.name)
        .ok_or_else(|| Error::new("Use letters or digits in the name: it becomes their login"))?;
    if members.iter().any(|m| m["login"] == login) {
        return Err(Error::new(&filled(
            "A family member with the login {login} already exists. Choose another name",
            &[("login", &login)],
        )));
    }
    let id = format!("m-{}", crate::control::random_hex(4)?);
    let password = password_from(&crate::control::random_hex(8)?);
    let mut made = Made {
        login: login.clone(),
        ..Made::default()
    };
    if let Err(e) = make_logins(&apps, &chosen, &id, &password, &mut made) {
        let left = undo(&apps, &made);
        return Err(Error::new(&sentences(
            std::iter::once(e.to_string()).chain(left),
        )));
    }
    let mut member = json!({"id": id, "name": chosen.name, "email": chosen.email, "login": login,
        "jellyfin": made.jellyfin, "navidrome": made.navidrome, "seerr": null,
        "marked": [], "stale": [], "added": super::now()});
    chosen.record(&mut member);
    // Requests and Family picks are extras: when one does not work, the member still
    // streams, and the page says what is missing.
    let mut notes = vec![];
    if let Some(jellyfin) = made.jellyfin.as_deref() {
        if let (true, Some(key)) = (apps.has("seerr"), apps.seerr_key()) {
            match seerr_member(&apps, &key, jellyfin, &chosen) {
                Ok(seerr) => member["seerr"] = json!(seerr),
                Err(e) => notes.push(filled(
                    "They can't request films or shows in Seerr yet. {error}",
                    &[("error", &e)],
                )),
            }
        }
        match share_picks(&apps, &mut all, &members, &member) {
            Ok(()) => member["picks"] = json!(true),
            Err(e) => notes.push(filled(
                "The {playlist} playlist is not shared with them. {error}",
                &[("playlist", &PICKS), ("error", &e)],
            )),
        }
    }
    members.push(member);
    kept(place, all, members, Ok(()))?;
    let message = match chosen.way.as_str() {
        "picked" => filled(
            "{name} was added. They see no films or shows until you choose some on their card.",
            &[("name", &Given(&chosen.name))],
        ),
        _ => filled("{name} was added.", &[("name", &Given(&chosen.name))]),
    };
    Ok(json!({"ok": true, "message": message,
        "added": {"id": id, "name": chosen.name, "login": login, "password": password},
        "notes": notes}))
}

/// The family member's own logins: in Jellyfin when a Jellyfin library is chosen, in
/// Navidrome when music is. Both the same login and password.
fn make_logins(
    apps: &Apps,
    chosen: &Chosen,
    member: &str,
    password: &str,
    made: &mut Made,
) -> Result<()> {
    let login = made.login.clone();
    if !chosen.ids("jellyfin").is_empty() {
        let users = apps.jellyfin("GET", "/Users", None)?;
        let taken = users.as_array().into_iter().flatten().any(|u| {
            u["Name"]
                .as_str()
                .is_some_and(|n| n.eq_ignore_ascii_case(&login))
        });
        if taken {
            return Err(Error::new(&format!(
                "Jellyfin already has a login named {login}. Choose another name"
            )));
        }
        // Jellyfin makes a new login able to see every library; its policy follows at
        // once, and if it can't be set the login is removed (undo).
        let user = apps.jellyfin(
            "POST",
            "/Users/New",
            Some(&json!({"Name": login, "Password": password})),
        )?;
        let id = user["Id"]
            .as_str()
            .ok_or_else(|| Error::new("Jellyfin did not make the login"))?;
        made.jellyfin = Some(id.to_string());
        let policy = family_policy(&user["Policy"], member, chosen);
        apps.jellyfin("POST", &format!("/Users/{id}/Policy"), Some(&policy))?;
    }
    let music = chosen.ids("navidrome");
    if !music.is_empty() {
        let users = apps.navidrome("GET", "/api/user", None)?;
        if users
            .as_array()
            .into_iter()
            .flatten()
            .any(|u| u["userName"] == login.as_str())
        {
            return Err(Error::new(&format!(
                "Navidrome already has a login named {login}. Choose another name"
            )));
        }
        let asked =
            json!({"userName": login, "name": chosen.name, "password": password, "isAdmin": false});
        let user = apps.navidrome("POST", "/api/user", Some(&asked))?;
        let id = id_text(&user["id"]);
        if id.is_empty() || id == "null" {
            return Err(Error::new("Navidrome did not make the login"));
        }
        made.navidrome = Some(id.clone());
        navidrome_libraries(apps, &id, &music)?;
    }
    Ok(())
}

/// The music libraries a Navidrome login may play (it sees only those).
fn navidrome_libraries(apps: &Apps, id: &str, music: &[String]) -> Result<()> {
    let ids: Vec<Value> = music
        .iter()
        .map(|m| m.parse::<u64>().map(Value::from).unwrap_or(json!(m)))
        .collect();
    apps.navidrome(
        "PUT",
        &format!("/api/user/{id}/library"),
        Some(&json!({"libraryIds": ids})),
    )
    .map(|_| ())
}

/// Remove what `made` lists. What could not be removed is said plainly, with the login's
/// name: a Jellyfin login left with Jellyfin's own policy could see every library, so it
/// is at least switched off then.
fn undo(apps: &Apps, made: &Made) -> Vec<String> {
    let mut left = vec![];
    let login = &made.login;
    if let Some(id) = &made.navidrome {
        if let Err(e) = gone(apps.navidrome("DELETE", &format!("/api/user/{id}"), None)) {
            left.push(filled(
                "NekoServer couldn't remove the Navidrome login {login}, which it had just made. Remove it in Navidrome, under Settings, Users. {error}",
                &[("login", &login), ("error", &e)],
            ));
        }
    }
    if let Some(id) = &made.jellyfin {
        if let Err(e) = gone(apps.jellyfin("DELETE", &format!("/Users/{id}"), None)) {
            let off = apps
                .jellyfin("GET", &format!("/Users/{id}"), None)
                .and_then(|user| {
                    let mut policy = user["Policy"].clone();
                    policy["IsDisabled"] = json!(true);
                    apps.jellyfin("POST", &format!("/Users/{id}/Policy"), Some(&policy))
                });
            let sentence = if off.is_ok() {
                "NekoServer couldn't remove the Jellyfin login {login}, which it had just made. The login is switched off for now. Remove it in Jellyfin, under Dashboard, Users. {error}"
            } else {
                "NekoServer couldn't remove the Jellyfin login {login}, which it had just made, and it may see all your libraries. Remove it in Jellyfin, under Dashboard, Users. {error}"
            };
            left.push(filled(sentence, &[("login", &login), ("error", &e)]));
        }
    }
    left
}

/// A removal's answer, with "it was not there" counted as done.
fn gone(done: Result<Value>) -> Result<()> {
    match done {
        Err(e) if !e.is(ErrorKind::NotThere) => Err(e),
        _ => Ok(()),
    }
}

/// The family member in Seerr, signing in with their Jellyfin login: allowed to ask for
/// films and shows only, so the owner approves each request, within the week's limits.
/// Their Seerr id. When a step fails, the Seerr user made for them is removed again.
fn seerr_member(apps: &Apps, key: &str, jellyfin: &str, chosen: &Chosen) -> Result<u64> {
    let imported = apps.seerr(
        key,
        "POST",
        "/user/import-from-jellyfin",
        Some(&json!({"jellyfinUserIds": [jellyfin]})),
    );
    let ours = |users: &Value| {
        users
            .as_array()
            .into_iter()
            .flatten()
            .find(|u| u["jellyfinUserId"] == jellyfin)
            .and_then(|u| u["id"].as_u64())
    };
    // Not in Seerr's answer (it may list only what it changed): looked for among its users.
    let id = match imported.as_ref().ok().and_then(ours) {
        Some(id) => id,
        None => match apps
            .seerr(key, "GET", "/user?take=1000", None)
            .ok()
            .and_then(|all| ours(&all["results"]))
        {
            Some(id) => id,
            None => {
                imported?;
                return Err(Error::new("Seerr did not accept their Jellyfin login"));
            }
        },
    };
    let set = apps
        .seerr(
            key,
            "POST",
            &format!("/user/{id}/settings/permissions"),
            Some(&json!({"permissions": SEERR_REQUEST})),
        )
        .and_then(|_| save_seerr_limits(apps, key, id, &chosen.name, chosen));
    if let Err(e) = set {
        // With Seerr's default rights it is not what the owner chose: taken out again.
        return Err(match gone(apps.seerr(key, "DELETE", &format!("/user/{id}"), None)) {
            Ok(()) => e,
            Err(left) => Error::new(&filled(
                "{error}. NekoServer couldn't remove their Seerr user either. Remove it in Seerr, under Users. {left}",
                &[("error", &e), ("left", &left)],
            )),
        });
    }
    Ok(id)
}

/// The Family picks playlist shared with `member` (able to add to it), as its owner, the
/// Jellyfin administrator. Made the first time, and made again for everyone (`others`)
/// only when Jellyfin says it is not there any more: any other failure changes nothing.
/// A member who sees only picked titles needs their tag on the playlist too, or it is
/// hidden from them.
fn share_picks(apps: &Apps, all: &mut Value, others: &[Value], member: &Value) -> Result<()> {
    let jellyfin = member["jellyfin"].as_str().unwrap_or("");
    let admin = apps.admin()?.0.clone();
    let there = match all["picks"].as_str() {
        Some(playlist) => {
            match apps.jellyfin("GET", &format!("/Items/{playlist}?userId={admin}"), None) {
                Ok(_) => Some(playlist.to_string()),
                Err(e) if e.is(ErrorKind::NotThere) => None,
                Err(e) => return Err(e),
            }
        }
        None => None,
    };
    match there {
        Some(playlist) => {
            apps.as_admin(
                "POST",
                &format!("/Playlists/{playlist}/Users/{jellyfin}"),
                Some(&json!({"CanEdit": true})),
            )?;
        }
        None => {
            let users: Vec<Value> = others
                .iter()
                .chain([member])
                .filter_map(|m| m["jellyfin"].as_str())
                .map(|id| json!({"UserId": id, "CanEdit": true}))
                .collect();
            let made = apps.as_admin(
                "POST",
                "/Playlists",
                Some(
                    &json!({"Name": PICKS, "UserId": admin, "MediaType": "Video",
                    "IsPublic": false, "Users": users}),
                ),
            )?;
            let id = made["Id"]
                .as_str()
                .ok_or_else(|| Error::new("Jellyfin did not make the playlist"))?;
            all["picks"] = json!(id);
            for other in others.iter().filter(|m| m["way"] == "picked") {
                picks_tagged(apps, all, other, true)?;
            }
        }
    }
    if member["way"] == "picked" {
        picks_tagged(apps, all, member, true)?;
    }
    Ok(())
}

/// The Family picks playlist with `member`'s "picked" tag on it, or off it.
fn picks_tagged(apps: &Apps, all: &Value, member: &Value, on: bool) -> Result<()> {
    let (Some(playlist), Some(tag)) = (
        all["picks"].as_str(),
        tag_of("picked", member["id"].as_str().unwrap_or("")),
    ) else {
        return Ok(());
    };
    apps.tag_item(playlist, &tag, on)
}

/// The member the request names, and where it is in the list.
fn member_of(members: &[Value], request: &Value) -> Result<usize> {
    let wanted = request["member"].as_str().unwrap_or("");
    members
        .iter()
        .position(|m| !wanted.is_empty() && m["id"] == wanted)
        .ok_or_else(|| {
            Error::new("This family member is no longer in the library. Press Refresh library")
        })
}

/// Take `tag` off each of `items`; the ones that could not be changed are given back.
fn untagged(apps: &Apps, tag: &str, items: Vec<String>) -> (Vec<String>, Option<Error>) {
    let mut left = items;
    while let Some(item) = left.last() {
        match apps.tag_item(item, tag, false) {
            Err(e) if !e.is(ErrorKind::NotThere) => return (left, Some(e)),
            _ => {
                left.pop();
            }
        }
    }
    (left, None)
}

fn words_of(v: &Value) -> Vec<String> {
    v.as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_string)
        .collect()
}

/// The tags of a member's earlier ways still on some titles ({tag, items}): taken off
/// when they can be, and kept in the record until then, so switching back to an earlier
/// way never brings back titles hidden (or shared) long ago without the card saying so.
fn clean_stale(apps: &Apps, member: &mut Value) -> Option<Error> {
    let mut kept = vec![];
    let mut failed = None;
    for entry in member["stale"].as_array().cloned().unwrap_or_default() {
        let tag = entry["tag"].as_str().unwrap_or("").to_string();
        let items = words_of(&entry["items"]);
        let (left, error) = match failed {
            None => untagged(apps, &tag, items),
            Some(_) => (items, None),
        };
        failed = failed.or(error);
        if !left.is_empty() {
            kept.push(json!({"tag": tag, "items": left}));
        }
    }
    member["stale"] = json!(kept);
    failed
}

/// A family member's libraries, way and limits changed, in each app they have a login in.
/// Their new Jellyfin policy is set first, then the old way's tags are taken off: the
/// other way round, a member who had titles hidden would see them while the tags go.
pub fn change(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library, true)?;
    let choices = apps.choices();
    let chosen = Chosen::from_request(request, &choices, false)?;
    let _one = one_at_a_time(place)?;
    let (all, mut members) = members_of(place);
    let at = member_of(&members, request)?;
    let done = change_member(
        &apps,
        &chosen,
        &all,
        &mut members[at],
        &choices["unanswered"],
    );
    kept(place, all, members, done)?;
    Ok(json!({"ok": true, "message": "Saved."}))
}

/// `unanswered` names the apps that could not list their libraries (Apps::choices).
fn change_member(
    apps: &Apps,
    chosen: &Chosen,
    all: &Value,
    member: &mut Value,
    unanswered: &Value,
) -> Result<()> {
    let name = member["name"].as_str().unwrap_or("").to_string();
    let id = member["id"].as_str().unwrap_or("").to_string();
    for (app, word) in [("jellyfin", "Jellyfin"), ("navidrome", "Navidrome")] {
        if !chosen.ids(app).is_empty() && member[app].is_null() {
            return Err(Error::new(&filled(
                "{name} has no {app} login. To share this library, remove them and add them again",
                &[("name", &Given(&name)), ("app", &word)],
            )));
        }
        // Their libraries there are missing from the request, not taken away.
        if let Some(e) = unanswered[app].as_str().filter(|_| member[app].is_string()) {
            return Err(Error::new(&filled(
                "{error}. The {app} libraries of {name} couldn't be listed, so nothing was changed. Try again in a moment",
                &[("error", &e), ("app", &word), ("name", &Given(&name))],
            )));
        }
    }
    let before = member["libraries"].clone();
    // An app taken out of this server keeps the member's old login in the record: it is
    // left alone, as Seerr is below.
    let login = |app: &str| {
        member[app]
            .as_str()
            .map(str::to_string)
            .filter(|_| apps.has(app))
    };
    let (jellyfin, navidrome) = (login("jellyfin"), login("navidrome"));
    if let Some(jellyfin) = jellyfin {
        let user = apps.jellyfin("GET", &format!("/Users/{jellyfin}"), None)?;
        let policy = family_policy(&user["Policy"], &id, chosen);
        apps.jellyfin("POST", &format!("/Users/{jellyfin}/Policy"), Some(&policy))?;
        let was = member["way"].as_str().unwrap_or("").to_string();
        chosen.record(member);
        if was != chosen.way {
            new_way(apps, all, member, &was)?;
        }
    } else {
        chosen.record(member);
    }
    if let Some(navidrome) = navidrome {
        if let Err(e) = navidrome_libraries(apps, &navidrome, &chosen.ids("navidrome")) {
            // Jellyfin's part is changed, Navidrome's is as it was: the record says so.
            let mut libraries: Vec<Value> = words_or_rows(&member["libraries"])
                .into_iter()
                .filter(|l| l["app"] != "navidrome")
                .collect();
            libraries.extend(
                words_or_rows(&before)
                    .into_iter()
                    .filter(|l| l["app"] == "navidrome"),
            );
            member["libraries"] = json!(libraries);
            return Err(Error::new(&filled(
                "The Jellyfin libraries were changed, but the music libraries of {name} were not. {error}",
                &[("name", &Given(&name)), ("error", &e)],
            )));
        }
    }
    let key = apps.seerr_key().filter(|_| apps.has("seerr"));
    if let (Some(seerr), Some(key)) = (member["seerr"].as_u64(), key) {
        save_seerr_limits(apps, &key, seerr, &name, chosen)?;
    }
    match clean_stale(apps, member) {
        Some(e) => Err(Error::new(&filled(
            "Saved. Some titles still have the earlier mark of {name} in Jellyfin. NekoServer removes it at the next change. {error}",
            &[("name", &Given(&name)), ("error", &e)],
        ))),
        None => Ok(()),
    }
}

fn words_or_rows(v: &Value) -> Vec<Value> {
    v.as_array().cloned().unwrap_or_default()
}

/// A member's way of seeing films and shows has changed (from `was`), their new policy in
/// place already: the old way's marks become stale (taken off by clean_stale), and the
/// new way starts with the titles that still carry its tag from long ago. Family picks
/// carries the "picked" tag of each member who sees only picked titles.
fn new_way(apps: &Apps, all: &Value, member: &mut Value, was: &str) -> Result<()> {
    let id = member["id"].as_str().unwrap_or("").to_string();
    let playlist = all["picks"].as_str().map(str::to_string);
    let mut stale = member["stale"].as_array().cloned().unwrap_or_default();
    if let Some(old) = tag_of(was, &id) {
        let mut items = words_of(&member["marked"]);
        if was == "picked" {
            items.extend(playlist.clone());
        }
        stale.push(json!({"tag": old, "items": items}));
    }
    let way = member["way"].as_str().unwrap_or("").to_string();
    let new = tag_of(&way, &id).unwrap_or_default();
    let (again, stale): (Vec<Value>, Vec<Value>) =
        stale.into_iter().partition(|s| s["tag"] == new.as_str());
    let marked: Vec<String> = again
        .iter()
        .flat_map(|s| words_of(&s["items"]))
        .filter(|item| Some(item) != playlist.as_ref())
        .collect();
    member["marked"] = json!(marked);
    member["stale"] = json!(stale);
    if way == "picked" {
        picks_tagged(apps, all, member, true)?;
    }
    Ok(())
}

/// The films and shows of a member's libraries that match the owner's filter, each with
/// whether it is marked for them (picked, or hidden), and the genres and ratings there are
/// to filter by.
pub fn find(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library, true)?;
    let filter = Filter::from_request(request)?;
    let (_, members) = members_of(place);
    let member = &members[member_of(&members, request)?];
    let tag = tag_of(
        member["way"].as_str().unwrap_or(""),
        member["id"].as_str().unwrap_or(""),
    )
    .ok_or_else(|| {
        Error::new("They see everything in their libraries, so there is nothing to choose")
    })?;
    let admin = apps.admin()?.0.clone();
    let (mut items, mut genres, mut ratings) = (vec![], vec![], vec![]);
    for library in member["libraries"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|l| l["app"] == "jellyfin")
    {
        let parent = library["id"].as_str().unwrap_or("");
        let found = apps.jellyfin("GET", &filter.query(parent), None)?;
        for item in found["Items"].as_array().into_iter().flatten() {
            items.push(
                json!({"id": item["Id"], "name": item["Name"], "year": item["ProductionYear"],
                "kind": item["Type"], "library": library["name"], "marked": has_tag(item, &tag)}),
            );
        }
        let filters = apps.jellyfin(
            "GET",
            &format!(
                "/Items/Filters?userId={admin}&ParentId={}&IncludeItemTypes=Movie,Series",
                crate::media::encoded(parent)
            ),
            None,
        )?;
        genres.extend(filters["Genres"].as_array().cloned().unwrap_or_default());
        ratings.extend(
            filters["OfficialRatings"]
                .as_array()
                .cloned()
                .unwrap_or_default(),
        );
    }
    items.truncate(MOST_SHOWN);
    for list in [&mut genres, &mut ratings] {
        list.sort_by_key(|v| v.as_str().unwrap_or("").to_string());
        list.dedup();
    }
    Ok(json!({"ok": true, "member": member["id"], "items": items,
        "genres": genres, "ratings": ratings, "most": MOST_SHOWN}))
}

/// Titles marked for a family member, or unmarked: picked for them (their tag shares
/// it), or unticked (their tag hides it), as their way is. One title, or all shown. Each
/// counts as marked only once Jellyfin has kept the change.
pub fn mark(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library, true)?;
    let on = request["mark"].as_bool().ok_or_else(|| {
        Error::new("This request is not supported. Reload the page and try again")
    })?;
    let items: Vec<String> = request["items"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|id| {
            !id.is_empty()
                && id.len() <= 64
                && id.bytes().all(|c| c.is_ascii_hexdigit() || c == b'-')
        })
        .map(str::to_string)
        .collect();
    if items.is_empty() || items.len() > MOST_SHOWN {
        return Err(Error::new(&filled(
            "Choose from 1 to {most} titles",
            &[("most", &MOST_SHOWN)],
        )));
    }
    let _one = one_at_a_time(place)?;
    let (all, mut members) = members_of(place);
    let at = member_of(&members, request)?;
    let member = &mut members[at];
    let tag = tag_of(
        member["way"].as_str().unwrap_or(""),
        member["id"].as_str().unwrap_or(""),
    )
    .ok_or_else(|| {
        Error::new("They see everything in their libraries, so there is nothing to choose")
    })?;
    let mut marked = words_of(&member["marked"]);
    if on && marked.len() + items.len() > MOST_MARKED {
        return Err(Error::new(&filled(
            "You can choose at most {most} titles for one family member. For more, share the whole library with them",
            &[("most", &MOST_MARKED)],
        )));
    }
    let mut failed = None;
    for item in &items {
        match apps.tag_item(item, &tag, on) {
            Err(e) if !e.is(ErrorKind::NotThere) => {
                failed = Some(e);
                break;
            }
            _ => {
                marked.retain(|m| m != item);
                if on {
                    marked.push(item.clone());
                }
            }
        }
    }
    member["marked"] = json!(marked);
    let done = failed.map_or(Ok(()), Err);
    kept(place, all, members, done)?;
    Ok(json!({"ok": true, "message": "Saved."}))
}

/// A family member removed. Their Jellyfin login goes first, so they lose access at
/// once; then the marks on the owner's titles and their share of Family picks, Seerr and
/// Navidrome. Each step is tried even when one before failed, and the member stays
/// listed, with what is left, until everything is gone: pressing Remove again finishes it.
/// `cfg`: the dashboard's settings, which name the media apps set up on this server.
pub fn remove(place: &Place, library: &Value, cfg: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library, false)?;
    let _one = one_at_a_time(place)?;
    let (all, mut members) = members_of(place);
    let at = member_of(&members, request)?;
    let left = remove_member(&apps, &all, cfg, &mut members[at]);
    let name = members[at]["name"].as_str().unwrap_or("").to_string();
    if left.is_empty() {
        members.remove(at);
    }
    let done = match left.is_empty() {
        true => Ok(()),
        false => Err(Error::new(&filled(
            "{name} is not fully removed yet. {left} Press Remove again when the app responds",
            &[("name", &Given(&name)), ("left", &sentences(&left))],
        ))),
    };
    kept(place, all, members, done)?;
    Ok(json!({"ok": true, "message": filled(
        "The logins of {name} were removed. Also stop sharing the library machine with them in Tailscale.",
        &[("name", &Given(&name))],
    )}))
}

/// Whether `app` is not set up on this server any more (left out of the media apps, or
/// its group switched off in setup): it will never answer again, and its users and the
/// marks on its titles went with it. Settings that name no media apps say nothing.
fn gone_from(cfg: &Value, app: &str) -> bool {
    cfg["media"]["services"].is_array() && !common::media_services(cfg).contains(&app)
}

/// Remove what `member` has, as far as it goes; what is left, in words.
fn remove_member(apps: &Apps, all: &Value, cfg: &Value, member: &mut Value) -> Vec<String> {
    let mut left = vec![];
    let jellyfin_gone = gone_from(cfg, "jellyfin");
    if jellyfin_gone {
        member["jellyfin"] = Value::Null;
        member["marked"] = json!([]);
        member["stale"] = json!([]);
    }
    if let Some(id) = member["jellyfin"].as_str().map(str::to_string) {
        if let Some(playlist) = all["picks"].as_str() {
            // Before the login goes: Jellyfin may keep a share of a user it no longer has.
            let _ = apps.as_admin("DELETE", &format!("/Playlists/{playlist}/Users/{id}"), None);
        }
        match gone(apps.jellyfin("DELETE", &format!("/Users/{id}"), None)) {
            Ok(()) => member["jellyfin"] = Value::Null,
            Err(e) => left.push(filled(
                "Their Jellyfin login is still there: {error}.",
                &[("error", &e)],
            )),
        }
    }
    if member["jellyfin"].is_null() && !jellyfin_gone {
        // Their login is gone, so the marks no longer show anything: taken off now.
        let mut stale = member["stale"].as_array().cloned().unwrap_or_default();
        if let Some(tag) = tag_of(
            member["way"].as_str().unwrap_or(""),
            member["id"].as_str().unwrap_or(""),
        ) {
            let mut items = words_of(&member["marked"]);
            if member["way"] == "picked" {
                items.extend(all["picks"].as_str().map(str::to_string));
            }
            stale.push(json!({"tag": tag, "items": items}));
        }
        member["marked"] = json!([]);
        member["stale"] = json!(stale);
        if let Some(e) = clean_stale(apps, member) {
            left.push(filled(
                "Some of your titles still have their mark in Jellyfin: {error}.",
                &[("error", &e)],
            ));
        }
    }
    if let Some(id) = member["seerr"].as_u64() {
        match apps.seerr_key().filter(|_| !gone_from(cfg, "seerr")) {
            // Seerr is not set up here any more: its users went with it.
            None => member["seerr"] = Value::Null,
            Some(key) => match gone(apps.seerr(&key, "DELETE", &format!("/user/{id}"), None)) {
                Ok(()) => member["seerr"] = Value::Null,
                Err(e) => left.push(filled(
                    "Their Seerr user is still there: {error}.",
                    &[("error", &e)],
                )),
            },
        }
    }
    if gone_from(cfg, "navidrome") {
        member["navidrome"] = Value::Null;
    }
    if let Some(id) = member["navidrome"].as_str().map(str::to_string) {
        match gone(apps.navidrome("DELETE", &format!("/api/user/{id}"), None)) {
            Ok(()) => member["navidrome"] = Value::Null,
            Err(e) => left.push(filled(
                "Their Navidrome login is still there: {error}.",
                &[("error", &e)],
            )),
        }
    }
    left
}

/// What the owner filters the films and shows by, before picking or unticking them.
#[derive(Debug, Default, PartialEq)]
pub struct Filter {
    pub search: String,
    pub genre: String,
    pub rating: String,
    pub years: Option<(u64, u64)>,
}

impl Filter {
    pub fn from_request(request: &Value) -> Result<Filter> {
        let text = |key: &str| {
            request[key]
                .as_str()
                .unwrap_or("")
                .trim()
                .chars()
                .take(100)
                .collect::<String>()
        };
        let year = |key: &str| request[key].as_u64().filter(|y| (1870..=2200).contains(y));
        let years = match (year("year_from"), year("year_to")) {
            (None, None) => None,
            (from, to) => {
                let (from, to) = (from.unwrap_or(1870), to.unwrap_or(2200));
                if from > to {
                    return Err(Error::new("The first year is later than the last year"));
                }
                Some((from, to))
            }
        };
        Ok(Filter {
            search: text("search"),
            genre: text("genre"),
            rating: text("rating"),
            years,
        })
    }

    /// Jellyfin's list of the films and series in library `parent` that match.
    pub fn query(&self, parent: &str) -> String {
        let mut query = format!(
            "/Items?ParentId={}&Recursive=true&IncludeItemTypes=Movie,Series&Fields=Tags&SortBy=SortName&Limit={MOST_SHOWN}",
            crate::media::encoded(parent)
        );
        for (key, value) in [
            ("searchTerm", &self.search),
            ("Genres", &self.genre),
            ("OfficialRatings", &self.rating),
        ] {
            if !value.is_empty() {
                query.push_str(&format!("&{key}={}", crate::media::encoded(value)));
            }
        }
        if let Some((from, to)) = self.years {
            // Jellyfin takes a list of years; a span longer than a century is no filter.
            if to - from < 100 {
                let years: Vec<String> = (from..=to).map(|y| y.to_string()).collect();
                query.push_str(&format!("&Years={}", years.join(",")));
            }
        }
        query
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Seen on the test VM during the monthly check: "Navidrome did not do it (Filesystem
    /// or process operation failed: Connection refused (os error 111))".
    #[test]
    fn a_stopped_app_is_said_in_plain_words() {
        let refused = Error::from(std::io::Error::from_raw_os_error(libc::ECONNREFUSED));
        let said = plain("Navidrome", refused).to_string();
        assert!(
            said.starts_with("Navidrome is not running right now."),
            "{said}"
        );
        assert!(!said.contains("os error"), "{said}");
        let other = plain("Navidrome", Error::new("HTTP 500")).to_string();
        assert_eq!(
            other,
            "Navidrome did not make the change. The error: HTTP 500"
        );
    }

    #[test]
    fn the_administrators_login_is_read_where_setup_keeps_it() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-library-login-{}", std::process::id()));
        let store = data.join(common::shared("secrets", "accounts"));
        std::fs::create_dir_all(store.parent().unwrap()).unwrap();
        let login = json!({"username": "neko-admin", "password": "p"});
        std::fs::write(&store, json!({"apps": {"jellyfin": login}}).to_string()).unwrap();
        let apps = Apps {
            data: data.clone(),
            passes: vec![],
            navidrome: OnceCell::new(),
            admin: OnceCell::new(),
        };
        assert_eq!(apps.saved_login("jellyfin"), login);
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn a_login_is_made_from_the_name() {
        assert_eq!(login_name("Amy Levi").as_deref(), Some("amy-levi"));
        assert_eq!(login_name("  Gran!! ").as_deref(), Some("gran"));
        assert_eq!(login_name("Dana2").as_deref(), Some("dana2"));
        assert_eq!(login_name("ミナ"), None);
        assert_eq!(login_name(&"a b ".repeat(30)).unwrap().len(), 29);
    }

    #[test]
    fn a_password_is_in_groups_of_four() {
        assert_eq!(password_from("3f9a0c4177bed2e8"), "3f9a-0c41-77be-d2e8");
    }

    fn choices() -> Value {
        json!({"jellyfin": [{"id": "f1", "name": "Films"}, {"id": "h1", "name": "Home videos"}],
            "navidrome": [{"id": "1", "name": "Music"}]})
    }

    fn asked() -> Value {
        json!({"name": "Amy", "email": "amy@example.org", "libraries": ["jellyfin:f1", "navidrome:1"],
            "way": "picked", "streams": 2, "quality_mbps": 8, "movies_week": 5, "seasons_week": 5})
    }

    #[test]
    fn the_choice_is_checked_against_the_libraries_there_are() {
        let chosen = Chosen::from_request(&asked(), &choices(), true).unwrap();
        assert_eq!(chosen.ids("jellyfin"), ["f1"]);
        assert_eq!(chosen.ids("navidrome"), ["1"]);
        assert_eq!(chosen.libraries[0].2, "Films");
        let refused = |change: Value| {
            let mut request = asked();
            for (k, v) in change.as_object().unwrap() {
                request[k] = v.clone();
            }
            Chosen::from_request(&request, &choices(), true)
                .unwrap_err()
                .to_string()
        };
        assert!(refused(json!({"libraries": []})).contains("at least one library"));
        assert!(refused(json!({"libraries": ["jellyfin:zz"]})).contains("no longer exists"));
        assert!(refused(json!({"libraries": ["photos:f1"]})).contains("no longer exists"));
        assert!(refused(json!({"streams": 0})).contains("devices signed in"));
        assert!(refused(json!({"streams": 9})).contains("devices signed in"));
        // Seerr reads 0 as "no limit": never sent.
        assert!(refused(json!({"movies_week": 0})).contains("films a week"));
        assert!(refused(json!({"name": " "})).contains("name"));
        assert!(refused(json!({"email": "amy"})).contains("Tailscale login"));
        // Changing a member needs no name.
        let mut change = asked();
        change["name"] = json!("");
        assert!(Chosen::from_request(&change, &choices(), false).is_ok());
    }

    #[test]
    fn an_app_that_did_not_answer_refuses_only_its_own_libraries() {
        let down = json!({"jellyfin": choices()["jellyfin"], "unanswered": {"navidrome": "Navidrome did not answer"}});
        let mut request = asked();
        request["libraries"] = json!(["jellyfin:f1"]);
        assert!(Chosen::from_request(&request, &down, true).is_ok());
        let refused = Chosen::from_request(&asked(), &down, true).unwrap_err();
        assert_eq!(refused.to_string(), "Navidrome did not answer");
    }

    #[test]
    fn the_policy_keeps_jellyfin_s_own_fields_and_sets_only_the_choice() {
        let current = json!({"AuthenticationProviderId": "Default", "IsAdministrator": true,
            "EnableAllFolders": true, "EnableContentDownloading": true, "BlockedTags": ["x"]});
        let chosen = Chosen::from_request(&asked(), &choices(), true).unwrap();
        let policy = family_policy(&current, "m-1", &chosen);
        assert_eq!(policy["AuthenticationProviderId"], "Default");
        assert_eq!(policy["IsAdministrator"], false);
        assert_eq!(policy["EnableAllFolders"], false);
        assert_eq!(policy["EnabledFolders"], json!(["f1"]));
        assert_eq!(policy["MaxActiveSessions"], 2);
        assert_eq!(policy["RemoteClientBitrateLimit"], 8_000_000);
        assert_eq!(policy["EnableContentDownloading"], false);
        assert_eq!(policy["EnableContentDeletion"], false);
    }

    #[test]
    fn each_way_of_choosing_titles_has_its_own_policy() {
        let policy = |way: &str| {
            let mut request = asked();
            request["way"] = json!(way);
            request["quality_mbps"] = json!(0);
            let chosen = Chosen::from_request(&request, &choices(), true).unwrap();
            let p = family_policy(&json!(null), "m-1", &chosen);
            (
                p["AllowedTags"].clone(),
                p["BlockedTags"].clone(),
                p["EnabledFolders"].clone(),
            )
        };
        // Only what is picked: their tag required, so a new member sees nothing yet.
        assert_eq!(
            policy("picked"),
            (json!(["nekoserver-share-m-1"]), json!([]), json!(["f1"]))
        );
        // Everything but what is unticked: their other tag hidden.
        assert_eq!(
            policy("except"),
            (json!([]), json!(["nekoserver-hide-m-1"]), json!(["f1"]))
        );
        // The whole library, also what is added later.
        assert_eq!(policy("all"), (json!([]), json!([]), json!(["f1"])));
        let mut request = asked();
        request["way"] = json!("most");
        assert!(Chosen::from_request(&request, &choices(), true).is_err());
        let chosen = Chosen::from_request(&asked(), &choices(), true).unwrap();
        assert_eq!(
            family_policy(
                &json!(null),
                "m-1",
                &Chosen {
                    quality_mbps: 0,
                    ..chosen
                }
            )["RemoteClientBitrateLimit"],
            0
        );
    }

    #[test]
    fn a_filter_becomes_jellyfin_s_list_of_matching_titles() {
        let filter = Filter::from_request(&json!({"search": "star wars", "genre": "Sci-Fi",
            "rating": "PG-13", "year_from": 1977, "year_to": 1980}))
        .unwrap();
        let query = filter.query("f1");
        assert!(query.starts_with(
            "/Items?ParentId=f1&Recursive=true&IncludeItemTypes=Movie,Series&Fields=Tags"
        ));
        assert!(query.contains("&searchTerm=star%20wars"));
        assert!(query.contains("&Genres=Sci-Fi"));
        assert!(query.contains("&OfficialRatings=PG-13"));
        assert!(query.ends_with("&Years=1977,1978,1979,1980"));
        assert_eq!(
            Filter::from_request(&json!({})).unwrap().query("f1"),
            format!("/Items?ParentId=f1&Recursive=true&IncludeItemTypes=Movie,Series&Fields=Tags&SortBy=SortName&Limit={MOST_SHOWN}")
        );
        assert!(Filter::from_request(&json!({"year_from": 2000, "year_to": 1990})).is_err());
        // Only one end given: from it on, or up to it.
        assert_eq!(
            Filter::from_request(&json!({"year_from": 2020}))
                .unwrap()
                .years,
            Some((2020, 2200))
        );
    }

    #[test]
    fn tags_name_the_member_and_the_way() {
        assert_eq!(
            tag_of("picked", "m-1").as_deref(),
            Some("nekoserver-share-m-1")
        );
        assert_eq!(
            tag_of("except", "m-1").as_deref(),
            Some("nekoserver-hide-m-1")
        );
        assert_eq!(tag_of("all", "m-1"), None);
    }

    #[test]
    fn seerr_limits_are_counted_over_a_week_and_keep_their_own_settings() {
        let theirs = json!({"username": "Amy L", "locale": "he", "movieQuotaLimit": null});
        assert_eq!(
            seerr_limits(&theirs, "Amy", 5, 3),
            json!({"username": "Amy L", "locale": "he", "movieQuotaLimit": 5, "movieQuotaDays": 7,
                "tvQuotaLimit": 3, "tvQuotaDays": 7})
        );
        assert_eq!(seerr_limits(&json!(null), "Amy", 1, 1)["username"], "Amy");
    }

    #[test]
    fn no_channels_are_shared() {
        let chosen = Chosen::from_request(&asked(), &choices(), true).unwrap();
        let policy = family_policy(&json!({"EnableAllChannels": true}), "m-1", &chosen);
        assert_eq!(policy["EnableAllChannels"], false);
        assert_eq!(policy["EnabledChannels"], json!([]));
    }

    #[test]
    fn the_library_machine_alone_is_outside_the_home_for_jellyfin() {
        // Nothing written: Jellyfin's own home networks (every private one) are written
        // out, the library machine taken out, and remote connections allowed.
        let changed = network_with(
            &json!({"EnableRemoteAccess": false, "LocalNetworkSubnets": [],
            "KnownProxies": []}),
            "172.18.0.9",
            None,
        )
        .unwrap();
        assert_eq!(
            changed["LocalNetworkSubnets"],
            json!([
                "10.0.0.0/8",
                "172.16.0.0/12",
                "192.168.0.0/16",
                "127.0.0.0/8",
                "!172.18.0.9/32"
            ])
        );
        assert_eq!(changed["EnableRemoteAccess"], true);
        assert_eq!(changed["KnownProxies"], json!([]));
        // Already so: nothing to change.
        assert_eq!(
            network_with(&changed, "172.18.0.9", Some("172.18.0.9")),
            None
        );
        // The machine came back with another address: the old one is put back.
        let moved = network_with(&changed, "172.18.0.4", Some("172.18.0.9")).unwrap();
        assert_eq!(
            moved["LocalNetworkSubnets"],
            json!([
                "10.0.0.0/8",
                "172.16.0.0/12",
                "192.168.0.0/16",
                "127.0.0.0/8",
                "!172.18.0.4/32"
            ])
        );
        // The owner's own home networks are kept as they wrote them.
        let own = network_with(
            &json!({"LocalNetworkSubnets": ["192.168.1.0/24"]}),
            "172.18.0.9",
            None,
        )
        .unwrap();
        assert_eq!(
            own["LocalNetworkSubnets"],
            json!(["192.168.1.0/24", "!172.18.0.9/32"])
        );
    }

    #[test]
    fn a_tag_is_added_once_and_taken_off_alone() {
        let tags = json!(["Kids", "nekoserver-share-m-1"]);
        assert_eq!(
            with_tag(&tags, "nekoserver-share-m-1", true),
            ["Kids", "nekoserver-share-m-1"]
        );
        assert_eq!(with_tag(&tags, "nekoserver-share-m-1", false), ["Kids"]);
        assert_eq!(with_tag(&json!(null), "Tags", true), ["Tags"]);
        assert!(has_tag(&json!({"Tags": tags}), "Kids"));
    }

    /// Apps that do not answer: no app runs during the tests, and NekoServer has no key.
    fn silent() -> Apps {
        Apps {
            data: PathBuf::from("/nonexistent/nekoserver-test"),
            passes: vec![],
            navidrome: OnceCell::new(),
            admin: OnceCell::new(),
        }
    }

    fn hiding() -> Value {
        json!({"id": "m-1", "name": "Amy", "way": "except", "jellyfin": "u1", "navidrome": "7",
            "seerr": 4, "marked": ["aa", "bb"], "stale": [],
            "libraries": [{"app": "jellyfin", "id": "f1", "name": "Films"}]})
    }

    #[test]
    fn a_removal_cut_short_never_shows_hidden_titles_and_keeps_what_is_left() {
        let mut member = hiding();
        let left = remove_member(&silent(), &json!({}), &Value::Null, &mut member);
        // Jellyfin did not answer: their login stays, so the titles stay hidden (marked),
        // and the record says what is left to remove.
        assert_eq!(member["jellyfin"], "u1");
        assert_eq!(member["marked"], json!(["aa", "bb"]));
        assert_eq!(member["navidrome"], "7");
        assert!(
            left.iter().any(|l| l.starts_with("Their Jellyfin login")),
            "{left:?}"
        );
        assert!(
            left.iter().any(|l| l.starts_with("Their Navidrome login")),
            "{left:?}"
        );
        // Seerr is not set up here (no key): its users went with it.
        assert_eq!(member["seerr"], Value::Null);
    }

    #[test]
    fn a_member_is_removed_once_jellyfin_and_navidrome_are_not_set_up_any_more() {
        let mut member = hiding();
        // Jellyfin taken out of the media apps, and music (Navidrome) switched off.
        let cfg =
            json!({"media": {"services": ["sonarr", "navidrome"]}, "media_apps": {"music": false}});
        let left = remove_member(&silent(), &json!({}), &cfg, &mut member);
        assert!(left.is_empty(), "{left:?}");
        assert_eq!(member["jellyfin"], Value::Null);
        assert_eq!(member["navidrome"], Value::Null);
        assert_eq!(member["marked"], json!([]));
    }

    #[test]
    fn a_member_with_requests_is_removed_and_changed_once_seerr_is_not_set_up_any_more() {
        // Seerr's settings stay on the SSD after it is taken out of the media apps.
        let data =
            crate::testkit::temp_dir().join(format!("neko-library-seerr-{}", std::process::id()));
        std::fs::create_dir_all(data.join("appdata/seerr")).unwrap();
        std::fs::write(
            data.join("appdata/seerr/settings.json"),
            r#"{"main": {"apiKey": "k"}}"#,
        )
        .unwrap();
        let apps = Apps { data, ..silent() };
        let mut member = hiding();
        member["jellyfin"] = Value::Null;
        member["navidrome"] = Value::Null;
        let mut chosen = Chosen::from_request(&asked(), &choices(), false).unwrap();
        chosen.libraries.clear();
        assert!(change_member(&apps, &chosen, &json!({}), &mut member, &json!({})).is_ok());
        let cfg = json!({"media": {"services": ["sonarr"]}});
        let left = remove_member(&apps, &json!({}), &cfg, &mut member);
        let _ = std::fs::remove_dir_all(&apps.data);
        assert!(left.is_empty(), "{left:?}");
        assert_eq!(member["seerr"], Value::Null);
    }

    #[test]
    fn a_member_whose_app_did_not_list_its_libraries_is_not_changed() {
        let mut member = hiding();
        let mut request = asked();
        request["libraries"] = json!(["jellyfin:f1"]);
        let chosen = Chosen::from_request(&request, &choices(), false).unwrap();
        let down = json!({"navidrome": "Navidrome did not answer"});
        let refused = change_member(&silent(), &chosen, &json!({}), &mut member, &down);
        assert!(refused
            .unwrap_err()
            .to_string()
            .starts_with("Navidrome did not answer. The Navidrome libraries of Amy"));
        assert_eq!(member, hiding());
    }

    #[test]
    fn a_change_that_could_not_set_the_policy_changes_nothing() {
        let mut member = hiding();
        let mut request = asked();
        request["way"] = json!("all");
        let chosen = Chosen::from_request(&request, &choices(), false).unwrap();
        let apps = Apps {
            passes: Pass::list(
                &json!([{"app": "jellyfin", "port": 8096, "target": "jellyfin:8096"}]),
            ),
            ..silent()
        };
        assert!(change_member(&apps, &chosen, &json!({}), &mut member, &json!({})).is_err());
        assert_eq!(member, hiding());
        // Jellyfin and Navidrome taken out of this server: the change is saved all the same.
        let mut chosen = Chosen::from_request(&request, &choices(), false).unwrap();
        chosen.libraries.clear();
        assert!(change_member(&silent(), &chosen, &json!({}), &mut member, &json!({})).is_ok());
        assert_eq!(member["way"], "all");
    }

    #[test]
    fn a_new_way_keeps_the_old_marks_until_they_are_off_and_takes_back_its_own() {
        // except -> picked: the hide marks become stale; an earlier "picked" time's share
        // marks come back as picked.
        let mut member = hiding();
        member["stale"] = json!([{"tag": "nekoserver-share-m-1", "items": ["cc", "pl"]}]);
        member["way"] = json!("picked");
        // The playlist is tagged as picked, which needs Jellyfin: it fails here, after
        // the record is already right.
        let all = json!({"picks": "pl"});
        assert!(new_way(&silent(), &all, &mut member, "except").is_err());
        assert_eq!(member["marked"], json!(["cc"]));
        assert_eq!(
            member["stale"],
            json!([{"tag": "nekoserver-hide-m-1", "items": ["aa", "bb"]}])
        );
    }
}
