//! The family library (2.1, docs/AFTER-2.0.md idea 6): films, shows and music shared with
//! family by streaming, never by copying.
//!
//! A second Tailscale machine of the server's own, `<server>-library` (machine::LIBRARY,
//! compose/family-library.yaml), passes through only the ports setup listed for it
//! (Jellyfin, Navidrome, and Seerr for requests). The owner shares that machine with a
//! family member in Tailscale; this file makes the family member their own logins in
//! those apps, limited to the libraries the owner chose, and with a limit on streams.
//!
//! Only what the owner chooses is shared, never everything by default. In Jellyfin each
//! family member is given one of three ways (`WAYS`): everything in the chosen libraries;
//! everything except the titles the owner unticks (a tag of theirs on each, which their
//! policy blocks); or only the titles the owner picks (a tag of theirs on each, which
//! their policy requires: a new member sees nothing until something is picked). A tag on
//! a series reaches its seasons and episodes (Jellyfin passes it down, and reads tags
//! inherited from parents). Navidrome shares whole libraries only.
//!
//! It runs in the control service (behind the PIN), which reaches the apps on this
//! server's own address (127.0.0.1) only, as the dashboard's other app controls do.
//! A family member's password is made here and shown once on the page: it is kept only
//! as the apps keep it (hashed by Jellyfin, encrypted by Navidrome), never in our files.

use super::machine::{Pass, LIBRARY};
use super::{read, write, Place};
use crate::common::{self, Error, Result};
use crate::media::{call, NOT_THERE};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

/// The most family members one library has: each one's streams use the owner's upload.
const MOST_MEMBERS: usize = 20;
/// The most streams the page lets one family member run at once.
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

/// The family members, as kept on the app SSD (root only): who they are and what their
/// logins are allowed. Never their password.
fn members_file(place: &Place) -> PathBuf {
    place.folder.join("library").join("members.json")
}

/// The apps of this library and how to reach them, for one request of the page.
struct Apps {
    /// The app SSD (NekoServer's keys for the apps are on it).
    data: PathBuf,
    passes: Vec<Pass>,
}

impl Apps {
    fn open(place: &Place, library: &Value) -> Result<Apps> {
        if !place.host_enabled() {
            return Err(Error::new(
                "This server does not keep family backups, so it has no family library",
            ));
        }
        let passes = Pass::list(&library["passes"]);
        if passes.is_empty() {
            return Err(Error::new("The family library is not set up: it needs Jellyfin or Navidrome. Run setup again (sudo bash install.sh) once one of them is set up"));
        }
        let data = place
            .folder
            .parent()
            .unwrap_or(Path::new("/"))
            .to_path_buf();
        common::directory(&place.folder.join("library"), 0o700)?;
        Ok(Apps { data, passes })
    }

    fn has(&self, app: &str) -> bool {
        self.passes.iter().any(|p| p.app == app)
    }

    fn jellyfin(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        // Setup's own key for Jellyfin (secrets/jellyfin-readiness.key): an API key, so no
        // administrator password is used or kept here.
        let key = crate::media::jellyfin_key(&self.data, &Value::Null, "").ok_or_else(|| {
            Error::new(
                "NekoServer has no key for Jellyfin yet: run setup again (sudo bash install.sh)",
            )
        })?;
        call("jellyfin", method, path, Some(("X-Emby-Token", &key)), body)
            .map_err(|e| plain("Jellyfin", e))
    }

    /// A Navidrome session as its administrator, whose login setup keeps.
    fn navidrome_token(&self) -> Result<String> {
        let saved = common::json(
            &self.data.join("secrets/accounts/credentials.json"),
            128_000,
        );
        let admin = &saved["apps"]["navidrome"];
        let asked = json!({"username": admin["username"], "password": admin["password"]});
        let answer = call("navidrome", "POST", "/auth/login", None, Some(&asked))
            .map_err(|e| plain("Navidrome", e))?;
        answer["token"]
            .as_str()
            .map(str::to_string)
            .ok_or_else(|| Error::new("Navidrome did not let NekoServer sign in"))
    }

    fn navidrome(
        &self,
        token: &str,
        method: &str,
        path: &str,
        body: Option<&Value>,
    ) -> Result<Value> {
        call(
            "navidrome",
            method,
            path,
            Some(("X-ND-Authorization", token)),
            body,
        )
        .map_err(|e| plain("Navidrome", e))
    }

    /// Seerr's API key, when Seerr is one of the library's apps and set up.
    fn seerr_key(&self) -> Option<String> {
        if !self.has("seerr") {
            return None;
        }
        let saved = common::json(&self.data.join("appdata/seerr/settings.json"), 2_000_000);
        saved["main"]["apiKey"]
            .as_str()
            .filter(|k| !k.is_empty())
            .map(str::to_string)
    }

    fn seerr(&self, key: &str, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        call(
            "seerr",
            method,
            &format!("/api/v1{path}"),
            Some(("X-Api-Key", key)),
            body,
        )
        .map_err(|e| plain("Seerr", e))
    }

    /// The libraries the owner may choose from: {"jellyfin": [{id, name}], "navidrome": [...]}.
    fn choices(&self) -> Result<Value> {
        let mut found = json!({});
        if self.has("jellyfin") {
            let folders = self.jellyfin("GET", "/Library/MediaFolders", None)?;
            found["jellyfin"] = folders["Items"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|f| json!({"id": f["Id"], "name": f["Name"]}))
                .collect();
        }
        if self.has("navidrome") {
            let token = self.navidrome_token()?;
            let libraries = self.navidrome(&token, "GET", "/api/library", None)?;
            found["navidrome"] = libraries
                .as_array()
                .into_iter()
                .flatten()
                .map(|l| json!({"id": id_text(&l["id"]), "name": l["name"]}))
                .collect();
        }
        Ok(found)
    }

    /// The Jellyfin administrator who owns the Family picks playlist: the login setup
    /// made, or else the first administrator.
    fn jellyfin_admin(&self) -> Result<String> {
        let saved = common::json(
            &self.data.join("secrets/accounts/credentials.json"),
            128_000,
        );
        let name = saved["apps"]["jellyfin"]["username"].as_str().unwrap_or("");
        let users = self.jellyfin("GET", "/Users", None)?;
        let admins: Vec<&Value> = users
            .as_array()
            .into_iter()
            .flatten()
            .filter(|u| u["Policy"]["IsAdministrator"] == true)
            .collect();
        admins
            .iter()
            .find(|u| u["Name"] == name)
            .or(admins.first())
            .and_then(|u| u["Id"].as_str())
            .map(str::to_string)
            .ok_or_else(|| Error::new("Jellyfin has no administrator"))
    }

    /// Put `tag` on Jellyfin's item `id`, or take it off. Jellyfin changes an item only
    /// as a whole, so the item is read as it is and sent back with only its tags changed
    /// (a series passes the change on to its seasons and episodes).
    fn tag_item(&self, admin: &str, id: &str, tag: &str, on: bool) -> Result<()> {
        let mut item = self.jellyfin("GET", &format!("/Items/{id}?userId={admin}"), None)?;
        let mut tags: Vec<String> = item["Tags"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect();
        if tags.iter().any(|t| t == tag) == on {
            return Ok(());
        }
        tags.retain(|t| t != tag);
        if on {
            tags.push(tag.to_string());
        }
        item["Tags"] = json!(tags);
        self.jellyfin("POST", &format!("/Items/{id}"), Some(&item))
            .map(|_| ())
    }
}

/// An app's error in words for the page; "not there" is kept as it is, since removing a
/// login that is gone already is no error.
fn plain(app: &str, e: Error) -> Error {
    match e.to_string() {
        said if said == NOT_THERE => e,
        said => Error::new(&format!("{app} did not do it ({said})")),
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
                "Their Tailscale login is the email they sign in to Tailscale with",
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
                .ok_or_else(|| {
                    Error::new("One of the libraries chosen is not there any more. Look again")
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
        let number = |key: &str, least: u64, most: u64, words: &str| {
            request[key]
                .as_u64()
                .filter(|n| (least..=most).contains(n))
                .ok_or_else(|| Error::new(&format!("Choose {words} from {least} to {most}")))
        };
        let way = request["way"].as_str().unwrap_or("");
        if !WAYS.contains(&way) {
            return Err(Error::new(
                "Choose which films and shows they see: the ones you pick, all but the ones you untick, or everything",
            ));
        }
        Ok(Chosen {
            name,
            email,
            libraries,
            way: way.to_string(),
            streams: number("streams", 1, MOST_STREAMS, "how many streams at once")?,
            quality_mbps: number("quality_mbps", 0, MOST_MBPS, "a quality cap")?,
            // Seerr reads 0 as "no limit", so the least is one a week.
            movies_week: number("movies_week", 1, MOST_REQUESTS, "films a week")?,
            seasons_week: number("seasons_week", 1, MOST_REQUESTS, "seasons a week")?,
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
/// playing at once, the quality cap (`mbps`, 0 none), and nothing that changes the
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
        ("EnableRemoteAccess", json!(true)),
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

/// The request limits a family member has in Seerr: so many films and seasons a week.
pub fn seerr_limits(name: &str, movies: u64, seasons: u64) -> Value {
    json!({"username": name, "movieQuotaLimit": movies, "movieQuotaDays": WEEK,
        "tvQuotaLimit": seasons, "tvQuotaDays": WEEK})
}

/// Everything the "Share your library" card shows. The library machine is also kept
/// passing through exactly its apps' ports here (only what differs is changed).
pub fn state(place: &Place, library: &Value) -> Result<Value> {
    let apps = match Apps::open(place, library) {
        Ok(apps) => apps,
        // Not set up (no Jellyfin nor Navidrome): the page shows no card.
        Err(_) if place.host_enabled() => return Ok(json!({"ok": true, "library": null})),
        Err(e) => return Err(e),
    };
    let machine = LIBRARY.status();
    let mut problems = vec![];
    if machine["state"] == "on" {
        if let Err(e) = LIBRARY.serve(&apps.passes) {
            problems.push(e.to_string());
        }
    }
    let choices = apps.choices().unwrap_or_else(|e| {
        problems.push(e.to_string());
        json!({})
    });
    let all = read(&members_file(place));
    Ok(json!({"ok": true, "library": {
        "machine": machine,
        "apps": apps.passes.iter().map(|p| json!({"app": p.app, "port": p.port})).collect::<Vec<_>>(),
        "seerr": apps.seerr_key().is_some() && apps.has("jellyfin"),
        "choices": choices,
        "members": all["members"].as_array().cloned().unwrap_or_default(),
        "problems": problems,
    }}))
}

/// "Sign the library in to Tailscale": as the nest's (page::machine_sign_in).
pub fn sign_in(place: &Place, library: &Value) -> Result<Value> {
    Apps::open(place, library)?;
    if LIBRARY.status()["state"] != "on" {
        LIBRARY.ask_sign_in(place.settings["host"]["host_name"].as_str().unwrap_or(""))?;
    }
    state(place, library)
}

/// The logins made so far for a new family member, removed again when a later step
/// fails, so a half-made member is never left in the apps.
#[derive(Default)]
struct Made {
    jellyfin: Option<String>,
    navidrome: Option<String>,
}

/// "Add a family member": their logins made, the libraries and limits set, and their
/// password returned to be shown once.
pub fn add(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library)?;
    let chosen = Chosen::from_request(request, &apps.choices()?, true)?;
    let file = members_file(place);
    let mut all = read(&file);
    let members = all["members"].as_array().cloned().unwrap_or_default();
    if members.len() >= MOST_MEMBERS {
        return Err(Error::new(&format!(
            "The library has {MOST_MEMBERS} family members already, the most it can"
        )));
    }
    let login = login_name(&chosen.name)
        .ok_or_else(|| Error::new("Use letters or digits in the name: it becomes their login"))?;
    if members.iter().any(|m| m["login"] == login) {
        return Err(Error::new(&format!(
            "A family member with the login {login} is here already: choose another name"
        )));
    }
    let id = format!("m-{}", crate::control::random_hex(4)?);
    let password = password_from(&crate::control::random_hex(8)?);
    let mut made = Made::default();
    if let Err(e) = make_logins(&apps, &chosen, &id, &login, &password, &mut made) {
        undo(&apps, &made);
        return Err(e);
    }
    let mut member = json!({"id": id, "name": chosen.name, "email": chosen.email, "login": login,
        "jellyfin": made.jellyfin, "navidrome": made.navidrome, "seerr": null,
        "marked": [], "added": super::now()});
    chosen.record(&mut member);
    // Requests and Family picks are extras: when one does not work, the member still
    // streams, and the page says what is missing.
    let mut notes = vec![];
    if let Some(jellyfin) = made.jellyfin.as_deref() {
        if let Some(key) = apps.seerr_key() {
            match seerr_member(&apps, &key, jellyfin, &chosen) {
                Ok(seerr) => member["seerr"] = json!(seerr),
                Err(e) => notes.push(format!("Requests in Seerr are not set up for them: {e}")),
            }
        }
        match share_picks(&apps, &mut all, &members, &member) {
            Ok(()) => member["picks"] = json!(true),
            Err(e) => notes.push(format!("The {PICKS} playlist is not shared with them: {e}")),
        }
    }
    let mut members = members;
    members.push(member);
    all["members"] = json!(members);
    write(&file, &all)?;
    let message = match chosen.way.as_str() {
        "picked" => format!(
            "{} is added. They see no films or shows until you pick some on their card.",
            chosen.name
        ),
        _ => format!("{} is added.", chosen.name),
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
    login: &str,
    password: &str,
    made: &mut Made,
) -> Result<()> {
    if !chosen.ids("jellyfin").is_empty() {
        let users = apps.jellyfin("GET", "/Users", None)?;
        let taken = users.as_array().into_iter().flatten().any(|u| {
            u["Name"]
                .as_str()
                .is_some_and(|n| n.eq_ignore_ascii_case(login))
        });
        if taken {
            return Err(Error::new(&format!(
                "Jellyfin has a login named {login} already: choose another name"
            )));
        }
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
        let token = apps.navidrome_token()?;
        let users = apps.navidrome(&token, "GET", "/api/user", None)?;
        if users
            .as_array()
            .into_iter()
            .flatten()
            .any(|u| u["userName"] == login)
        {
            return Err(Error::new(&format!(
                "Navidrome has a login named {login} already: choose another name"
            )));
        }
        let asked =
            json!({"userName": login, "name": chosen.name, "password": password, "isAdmin": false});
        let user = apps.navidrome(&token, "POST", "/api/user", Some(&asked))?;
        let id = id_text(&user["id"]);
        if id.is_empty() || id == "null" {
            return Err(Error::new("Navidrome did not make the login"));
        }
        made.navidrome = Some(id.clone());
        navidrome_libraries(apps, &token, &id, &music)?;
    }
    Ok(())
}

/// The music libraries a Navidrome login may play (it sees only those).
fn navidrome_libraries(apps: &Apps, token: &str, id: &str, music: &[String]) -> Result<()> {
    let ids: Vec<Value> = music
        .iter()
        .map(|m| m.parse::<u64>().map(Value::from).unwrap_or(json!(m)))
        .collect();
    apps.navidrome(
        token,
        "PUT",
        &format!("/api/user/{id}/library"),
        Some(&json!({"libraryIds": ids})),
    )
    .map(|_| ())
}

/// Remove what `made` lists; what is gone already is fine.
fn undo(apps: &Apps, made: &Made) {
    if let Some(id) = &made.navidrome {
        if let Ok(token) = apps.navidrome_token() {
            let _ = apps.navidrome(&token, "DELETE", &format!("/api/user/{id}"), None);
        }
    }
    if let Some(id) = &made.jellyfin {
        let _ = apps.jellyfin("DELETE", &format!("/Users/{id}"), None);
    }
}

/// The family member in Seerr, signing in with their Jellyfin login: allowed to ask for
/// films and shows only, so the owner approves each request, within the week's limits.
/// Their Seerr id.
fn seerr_member(apps: &Apps, key: &str, jellyfin: &str, chosen: &Chosen) -> Result<u64> {
    let imported = apps.seerr(
        key,
        "POST",
        "/user/import-from-jellyfin",
        Some(&json!({"jellyfinUserIds": [jellyfin]})),
    )?;
    let id = imported
        .as_array()
        .into_iter()
        .flatten()
        .find(|u| u["jellyfinUserId"] == jellyfin)
        .and_then(|u| u["id"].as_u64())
        .ok_or_else(|| Error::new("Seerr did not take their Jellyfin login"))?;
    let made = apps
        .seerr(
            key,
            "POST",
            &format!("/user/{id}/settings/permissions"),
            Some(&json!({"permissions": SEERR_REQUEST})),
        )
        .and_then(|_| {
            apps.seerr(
                key,
                "POST",
                &format!("/user/{id}/settings/main"),
                Some(&seerr_limits(
                    &chosen.name,
                    chosen.movies_week,
                    chosen.seasons_week,
                )),
            )
        });
    if let Err(e) = made {
        // Imported with Seerr's default rights is not what the owner chose: taken out.
        let _ = apps.seerr(key, "DELETE", &format!("/user/{id}"), None);
        return Err(e);
    }
    Ok(id)
}

/// The Family picks playlist shared with `member` (able to add to it): made the first
/// time, owned by the server's administrator, and made again for everyone (`others`)
/// when the owner deleted it. A member who sees only picked titles needs their tag on the
/// playlist too, or it is hidden from them.
fn share_picks(apps: &Apps, all: &mut Value, others: &[Value], member: &Value) -> Result<()> {
    let jellyfin = member["jellyfin"].as_str().unwrap_or("");
    let admin = apps.jellyfin_admin()?;
    let mut shared = false;
    if let Some(playlist) = all["picks"].as_str() {
        match apps.jellyfin(
            "POST",
            &format!("/Playlists/{playlist}/Users/{jellyfin}"),
            Some(&json!({"CanEdit": true})),
        ) {
            Err(e) if e.to_string() == NOT_THERE => {}
            other => {
                other?;
                shared = true;
            }
        }
    }
    if !shared {
        let users: Vec<Value> = others
            .iter()
            .chain([member])
            .filter_map(|m| m["jellyfin"].as_str())
            .map(|id| json!({"UserId": id, "CanEdit": true}))
            .collect();
        let made = apps.jellyfin(
            "POST",
            "/Playlists",
            Some(
                &json!({"Name": PICKS, "UserId": admin, "MediaType": "Video",
                "IsPublic": false, "Users": users}),
            ),
        )?;
        all["picks"] = made["Id"].clone();
        for other in others.iter().filter(|m| m["way"] == "picked") {
            picks_tagged(apps, all, &admin, other, true)?;
        }
    }
    if member["way"] == "picked" {
        picks_tagged(apps, all, &admin, member, true)?;
    }
    Ok(())
}

/// The Family picks playlist with `member`'s "picked" tag on it, or off it.
fn picks_tagged(apps: &Apps, all: &Value, admin: &str, member: &Value, on: bool) -> Result<()> {
    let (Some(playlist), Some(tag)) = (
        all["picks"].as_str(),
        tag_of("picked", member["id"].as_str().unwrap_or("")),
    ) else {
        return Ok(());
    };
    apps.tag_item(admin, playlist, &tag, on)
}

/// The member the request names, and where it is in the list.
fn member_of(members: &[Value], request: &Value) -> Result<usize> {
    let wanted = request["member"].as_str().unwrap_or("");
    members
        .iter()
        .position(|m| !wanted.is_empty() && m["id"] == wanted)
        .ok_or_else(|| Error::new("No such family member"))
}

/// The titles marked for `member` in their way, taken off again (their tag removed), so
/// nothing of theirs is left on the owner's films.
fn unmark_all(apps: &Apps, admin: &str, member: &mut Value) -> Result<()> {
    let tag = tag_of(
        member["way"].as_str().unwrap_or(""),
        member["id"].as_str().unwrap_or(""),
    );
    let mut left: Vec<Value> = member["marked"].as_array().cloned().unwrap_or_default();
    if let Some(tag) = tag {
        while let Some(item) = left.last() {
            match apps.tag_item(admin, item.as_str().unwrap_or(""), &tag, false) {
                Err(e) if e.to_string() != NOT_THERE => {
                    member["marked"] = json!(left);
                    return Err(e);
                }
                _ => {
                    left.pop();
                }
            }
        }
    }
    member["marked"] = json!([]);
    Ok(())
}

/// A family member's libraries, way and limits changed, in each app they have a login in.
/// A new way starts with nothing marked: the old way's marks meant something else.
pub fn change(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library)?;
    let chosen = Chosen::from_request(request, &apps.choices()?, false)?;
    let file = members_file(place);
    let mut all = read(&file);
    let mut members = all["members"].as_array().cloned().unwrap_or_default();
    let at = member_of(&members, request)?;
    let member = &mut members[at];
    let name = member["name"].as_str().unwrap_or("").to_string();
    for (app, word) in [("jellyfin", "Jellyfin"), ("navidrome", "Navidrome")] {
        if !chosen.ids(app).is_empty() && member[app].is_null() {
            return Err(Error::new(&format!(
                "{name} has no {word} login: remove them and add them again to share it"
            )));
        }
    }
    if let Some(id) = member["jellyfin"].as_str().map(str::to_string) {
        if member["way"] != chosen.way.as_str() {
            let admin = apps.jellyfin_admin()?;
            let done = unmark_all(&apps, &admin, member).and_then(|_| {
                // Family picks carries the tag of each member who sees only picked titles.
                let was_picked = member["way"] == "picked";
                member["way"] = json!(chosen.way);
                match (was_picked, chosen.way == "picked") {
                    (false, true) => picks_tagged(&apps, &all, &admin, member, true),
                    (true, false) => picks_tagged(&apps, &all, &admin, member, false),
                    _ => Ok(()),
                }
            });
            if let Err(e) = done {
                all["members"] = json!(members);
                write(&file, &all)?;
                return Err(e);
            }
        }
        let user = apps.jellyfin("GET", &format!("/Users/{id}"), None)?;
        let policy = family_policy(
            &user["Policy"],
            member["id"].as_str().unwrap_or(""),
            &chosen,
        );
        apps.jellyfin("POST", &format!("/Users/{id}/Policy"), Some(&policy))?;
    }
    if let Some(id) = member["navidrome"].as_str() {
        let token = apps.navidrome_token()?;
        navidrome_libraries(&apps, &token, id, &chosen.ids("navidrome"))?;
    }
    if let (Some(id), Some(key)) = (member["seerr"].as_u64(), apps.seerr_key()) {
        apps.seerr(
            &key,
            "POST",
            &format!("/user/{id}/settings/main"),
            Some(&seerr_limits(
                &name,
                chosen.movies_week,
                chosen.seasons_week,
            )),
        )?;
    }
    chosen.record(member);
    all["members"] = json!(members);
    write(&file, &all)?;
    Ok(json!({"ok": true, "message": "Saved."}))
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
                    return Err(Error::new("The first year comes after the last"));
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

/// The films and shows of a member's libraries that match the owner's filter, each with
/// whether it is marked for them (picked, or hidden), and the genres and ratings there are
/// to filter by.
pub fn find(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library)?;
    let filter = Filter::from_request(request)?;
    let all = read(&members_file(place));
    let members = all["members"].as_array().cloned().unwrap_or_default();
    let member = &members[member_of(&members, request)?];
    let tag = tag_of(
        member["way"].as_str().unwrap_or(""),
        member["id"].as_str().unwrap_or(""),
    )
    .ok_or_else(|| {
        Error::new("They see everything in their libraries: there is nothing to pick")
    })?;
    let admin = apps.jellyfin_admin()?;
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
            let marked = item["Tags"]
                .as_array()
                .is_some_and(|tags| tags.iter().any(|t| t == tag.as_str()));
            items.push(
                json!({"id": item["Id"], "name": item["Name"], "year": item["ProductionYear"],
                "kind": item["Type"], "library": library["name"], "marked": marked}),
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
/// it), or unticked (their tag hides it), as their way is. One title, or all shown.
pub fn mark(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library)?;
    let on = request["mark"]
        .as_bool()
        .ok_or_else(|| Error::new("Mark or unmark?"))?;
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
        return Err(Error::new(&format!("Choose from 1 to {MOST_SHOWN} titles")));
    }
    let file = members_file(place);
    let mut all = read(&file);
    let mut members = all["members"].as_array().cloned().unwrap_or_default();
    let at = member_of(&members, request)?;
    let member = &mut members[at];
    let tag = tag_of(
        member["way"].as_str().unwrap_or(""),
        member["id"].as_str().unwrap_or(""),
    )
    .ok_or_else(|| {
        Error::new("They see everything in their libraries: there is nothing to pick")
    })?;
    let mut marked: Vec<String> = member["marked"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_string)
        .collect();
    if on && marked.len() + items.len() > MOST_MARKED {
        return Err(Error::new(&format!("At most {MOST_MARKED} titles can be marked for one family member. For more, give them the whole library")));
    }
    let admin = apps.jellyfin_admin()?;
    let mut failed = None;
    for item in &items {
        match apps.tag_item(&admin, item, &tag, on) {
            Ok(()) => {}
            Err(e) if e.to_string() == NOT_THERE => {}
            Err(e) => {
                failed = Some(e);
                break;
            }
        }
        marked.retain(|m| m != item);
        if on {
            marked.push(item.clone());
        }
    }
    // What was changed before a failure is kept, so the list stays true.
    member["marked"] = json!(marked);
    all["members"] = json!(members);
    write(&file, &all)?;
    match failed {
        Some(e) => Err(e),
        None => Ok(json!({"ok": true, "message": "Saved."})),
    }
}

/// A family member removed: their marks on the owner's titles, their share of Family
/// picks, and their logins in every app. What was removed before a failure stays removed,
/// and is noted, so pressing Remove again finishes it.
pub fn remove(place: &Place, library: &Value, request: &Value) -> Result<Value> {
    let apps = Apps::open(place, library)?;
    let file = members_file(place);
    let mut all = read(&file);
    let mut members = all["members"].as_array().cloned().unwrap_or_default();
    let at = member_of(&members, request)?;
    let gone = |done: Result<Value>| match done {
        Err(e) if e.to_string() != NOT_THERE => Err(e),
        _ => Ok(()),
    };
    let member = &mut members[at];
    let removed = (|| -> Result<()> {
        if let Some(id) = member["jellyfin"].as_str().map(str::to_string) {
            let admin = apps.jellyfin_admin()?;
            unmark_all(&apps, &admin, member)?;
            if let Some(playlist) = all["picks"].as_str() {
                // Gone with the login too; asked first, so it never lingers in the list.
                let _ = picks_tagged(&apps, &all, &admin, member, false);
                let _ = apps.jellyfin("DELETE", &format!("/Playlists/{playlist}/Users/{id}"), None);
            }
        }
        if let Some(id) = member["seerr"].as_u64() {
            if let Some(key) = apps.seerr_key() {
                gone(apps.seerr(&key, "DELETE", &format!("/user/{id}"), None))?;
            }
            member["seerr"] = Value::Null;
        }
        if let Some(id) = member["navidrome"].as_str().map(str::to_string) {
            let token = apps.navidrome_token()?;
            gone(apps.navidrome(&token, "DELETE", &format!("/api/user/{id}"), None))?;
            member["navidrome"] = Value::Null;
        }
        if let Some(id) = member["jellyfin"].as_str().map(str::to_string) {
            gone(apps.jellyfin("DELETE", &format!("/Users/{id}"), None))?;
            member["jellyfin"] = Value::Null;
        }
        Ok(())
    })();
    let name = member["name"].as_str().unwrap_or("").to_string();
    if removed.is_ok() {
        members.remove(at);
    }
    all["members"] = json!(members);
    write(&file, &all)?;
    removed?;
    Ok(
        json!({"ok": true, "message": format!("{name}'s logins are removed. Stop sharing the library machine with them in Tailscale too.")}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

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
        assert!(refused(json!({"libraries": ["jellyfin:zz"]})).contains("not there"));
        assert!(refused(json!({"libraries": ["photos:f1"]})).contains("not there"));
        assert!(refused(json!({"streams": 0})).contains("streams"));
        assert!(refused(json!({"streams": 9})).contains("streams"));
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
    fn seerr_limits_are_counted_over_a_week() {
        assert_eq!(
            seerr_limits("Amy", 5, 3),
            json!({"username": "Amy", "movieQuotaLimit": 5, "movieQuotaDays": 7,
                "tvQuotaLimit": 3, "tvQuotaDays": 7})
        );
    }
}
