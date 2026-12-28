//! Scheduled, GET-only local API audit. Never persists credentials or raw responses.
//! Its one HTTP client (`call`) also serves the family library (nest/library.rs), which
//! makes and removes family members' logins in the same apps.
use crate::{
    backup,
    common::{self, Error, ErrorKind, Result, MEDIA_APPS},
    serve,
    words::{counted, filled},
    Args,
};
use serde_json::{json, Value};
use std::{
    io::{Read, Write},
    net::{SocketAddr, TcpStream},
    path::Path,
    time::{Duration, Instant},
};

const LIMIT: usize = 1_900_000;
fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn port(app: &str) -> Result<u16> {
    let value = Some(app)
        .filter(|app| MEDIA_APPS.contains(app))
        .and_then(common::app_port)
        .ok_or_else(|| Error::new("NekoServer doesn't know this app"))?;
    #[cfg(feature = "test-fixtures")]
    if let Ok(raw) = std::env::var(format!("NEKO_TEST_PORT_{}", app.to_ascii_uppercase())) {
        return raw.parse().map_err(|_| Error::new("Invalid fixture port"));
    }
    Ok(value)
}
/// An answer that is cut short, too long or not the kind the app gives.
const BAD_ANSWER: &str = "The app gave an answer NekoServer couldn't read";
/// The settings' list of media apps, damaged.
const APPS_DAMAGED: &str =
    "The list of media apps in the settings is damaged. Run setup again: sudo bash install.sh";
fn decoded_chunks(mut bytes: &[u8]) -> Result<Vec<u8>> {
    let mut out = Vec::new();
    loop {
        let n = bytes
            .windows(2)
            .position(|w| w == b"\r\n")
            .ok_or_else(|| Error::new(BAD_ANSWER))?;
        let line = std::str::from_utf8(&bytes[..n]).map_err(|_| Error::new(BAD_ANSWER))?;
        let count = usize::from_str_radix(line.split(';').next().unwrap_or(""), 16)
            .map_err(|_| Error::new(BAD_ANSWER))?;
        bytes = &bytes[n + 2..];
        if count == 0 {
            return Ok(out);
        }
        if count > LIMIT
            || bytes.len() < count + 2
            || &bytes[count..count + 2] != b"\r\n"
            || out.len() + count > LIMIT
        {
            return Err(Error::new(BAD_ANSWER));
        }
        out.extend_from_slice(&bytes[..count]);
        bytes = &bytes[count + 2..];
    }
}
/// A key the app does not (or no longer) accept: setup renews it, checks only report it.
const REJECTED: &str =
    "The app did not accept NekoServer's key. Run setup again: sudo bash install.sh";
/// What was asked for is not there (404): a family member's login removed by hand in the
/// app is gone already, which is what removing it wanted.
pub(crate) const NOT_THERE: &str = "The app doesn't have what NekoServer asked for";
fn success(code: Option<u16>) -> Result<()> {
    match code {
        // 204: a change Jellyfin made, with nothing to say.
        Some(200 | 201 | 204) => Ok(()),
        Some(401 | 403) => Err(Error::of(ErrorKind::Rejected, REJECTED)),
        Some(404) => Err(Error::of(ErrorKind::NotThere, NOT_THERE)),
        _ => Err(Error::new("The app answered with an error")),
    }
}
/// Not a real header: Jellyfin's sign-in with a password (/Users/AuthenticateByName)
/// takes the client's MediaBrowser header without a token. The family library signs in as
/// the administrator so that Jellyfin knows who shares its playlist (an API key is no user).
pub(crate) const JELLYFIN_SIGN_IN: &str = "Jellyfin-Sign-In";
/// Jellyfin's MediaBrowser header, with the session's token once there is one.
fn media_browser(token: Option<&str>) -> String {
    let token = token
        .map(|t| format!(", Token=\"{t}\""))
        .unwrap_or_default();
    format!(
        "Authorization: MediaBrowser Client=\"NekoServer\", Device=\"Runtime\", DeviceId=\"nekoserver-runtime\", Version=\"{}\"{token}\r\n",
        crate::VERSION
    )
}
/// The request's credential headers: the API key as the app wants it, checked first.
fn auth_headers(auth: Option<(&str, &str)>) -> Result<String> {
    let Some((header, key)) = auth else {
        return Ok(String::new());
    };
    if header == JELLYFIN_SIGN_IN {
        return Ok(media_browser(None));
    }
    if !["X-Api-Key", "X-Emby-Token", "X-ND-Authorization"].contains(&header)
        || key.is_empty()
        || !key.bytes().all(|b| b.is_ascii_graphic())
    {
        return Err(Error::new(
            "NekoServer's saved key for this app is damaged. Run setup again: sudo bash install.sh",
        ));
    }
    // Navidrome's session token goes in its own header, as a bearer token.
    let bearer = if header == "X-ND-Authorization" {
        "Bearer "
    } else {
        ""
    };
    let mut headers = format!("{header}: {bearer}{key}\r\n");
    if header == "X-Emby-Token" {
        // Jellyfin 12 no longer reads a key from X-Emby-Token alone (401); it wants
        // it in the MediaBrowser Authorization header. Older Jellyfin takes either.
        headers.push_str(&media_browser(Some(key)));
    }
    Ok(headers)
}
/// How long a request may take, whole answer read: the checks ask small questions.
pub(crate) const QUICK: Duration = Duration::from_secs(5);
/// How an error ends when the app's port is there but the app does not answer yet, as
/// while it starts (streaming_sync.rs then waits for its next run).
pub(crate) const STARTING: &str = "It may still be starting.";
/// The whole answer, read within `wait` of `start`: (its bytes, where its headers end).
fn read_answer(
    stream: &mut TcpStream,
    start: Instant,
    wait: Duration,
) -> Result<(Vec<u8>, Option<usize>)> {
    let mut bytes = Vec::new();
    let mut buf = [0u8; 8192];
    let mut header_end = None;
    loop {
        let left = wait
            .checked_sub(start.elapsed())
            .ok_or_else(|| Error::new("The app did not answer in time"))?;
        stream.set_read_timeout(Some(left))?;
        // A read that ran out of time is said as that, not as the system's "Resource
        // temporarily unavailable (os error 11)".
        let count = stream.read(&mut buf).map_err(|e| match e.kind() {
            std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut => Error::of(
                ErrorKind::NotReady,
                &filled(
                    "The app did not answer within {seconds} seconds. {starting}",
                    &[("seconds", &wait.as_secs()), ("starting", &STARTING)],
                ),
            ),
            _ => e.into(),
        })?;
        if count == 0 {
            return Ok((bytes, header_end));
        }
        bytes.extend_from_slice(&buf[..count]);
        if bytes.len() > LIMIT {
            return Err(Error::new(BAD_ANSWER));
        }
        if header_end.is_none() {
            header_end = bytes
                .windows(4)
                .position(|b| b == b"\r\n\r\n")
                .map(|n| n + 4);
        }
        if header_end.is_none() && bytes.len() > 32768 {
            return Err(Error::new(BAD_ANSWER));
        }
    }
}
fn get(app: &str, endpoint: &str, auth: Option<(&str, &str)>) -> Result<Value> {
    call(app, "GET", endpoint, auth, None, QUICK)
}
/// Whether this local connection reaches the app: Docker's port keeper (root), or the
/// app's container, whose end is not in this computer's tables. An app's key and a
/// family member's login go nowhere else, not to another account's program on the port
/// while the app is stopped. Docker's port keeper closes the connection at once while
/// the app in its container does not listen yet (it is starting): that end is closing,
/// so it is refused too, and said as what it nearly always is.
fn app_end(tables: &[impl AsRef<Path>], stream: &TcpStream) -> Result<()> {
    let own = common::euid();
    match serve::connection_owner(tables, stream) {
        Some(serve::UNTRUSTED) => Err(Error::of(
            ErrorKind::NotReady,
            &filled(
                "The app closed the connection at once. {starting}",
                &[("starting", &STARTING)],
            ),
        )),
        Some(uid) if uid != 0 && uid != own => Err(Error::new(
            "A program of another account on your server is using the app's port",
        )),
        _ => Ok(()),
    }
}
/// One request to a media app on this server (127.0.0.1, its own port), with a JSON body
/// when one is given, answered within `wait`; its JSON answer, or null for an answer with
/// nothing in it.
pub(crate) fn call(
    app: &str,
    method: &str,
    endpoint: &str,
    auth: Option<(&str, &str)>,
    body: Option<&Value>,
    wait: Duration,
) -> Result<Value> {
    if !endpoint.starts_with('/') || endpoint.starts_with("//") || endpoint.contains(['\r', '\n']) {
        return Err(Error::new(
            "NekoServer made a request this app can't answer",
        ));
    }
    if !["GET", "POST", "PUT", "DELETE"].contains(&method) {
        return Err(Error::new(
            "NekoServer made a request this app can't answer",
        ));
    }
    let port = port(app)?;
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let start = Instant::now();
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_secs(3))?;
    app_end(&serve::CONNECTION_TABLES, &stream)?;
    stream.set_write_timeout(Some(Duration::from_secs(3)))?;
    let mut request=format!("{method} {endpoint} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\nAccept: application/json\r\nUser-Agent: NekoServer\r\n");
    request.push_str(&auth_headers(auth)?);
    let sent = body.map(Value::to_string).unwrap_or_default();
    if body.is_some() {
        request.push_str(&format!(
            "Content-Type: application/json\r\nContent-Length: {}\r\n",
            sent.len()
        ));
    } else if method != "GET" {
        // A request that asks for something without saying more (Jellyfin's "scan this
        // library") says it has no body.
        request.push_str("Content-Length: 0\r\n");
    }
    request.push_str("\r\n");
    request.push_str(&sent);
    stream.write_all(request.as_bytes())?;
    let (bytes, header_end) = read_answer(&mut stream, start, wait)?;
    let end = header_end.ok_or_else(|| Error::new(BAD_ANSWER))?;
    let mut headers = [httparse::EMPTY_HEADER; 64];
    let mut response = httparse::Response::new(&mut headers);
    if !response
        .parse(&bytes[..end])
        .map_err(|_| Error::new(BAD_ANSWER))?
        .is_complete()
    {
        return Err(Error::new(BAD_ANSWER));
    }
    success(response.code)?;
    let lengths = response
        .headers
        .iter()
        .filter(|h| h.name.eq_ignore_ascii_case("content-length"))
        .collect::<Vec<_>>();
    let encodings = response
        .headers
        .iter()
        .filter(|h| h.name.eq_ignore_ascii_case("transfer-encoding"))
        .collect::<Vec<_>>();
    if lengths.len() > 1 || encodings.len() > 1 || (!lengths.is_empty() && !encodings.is_empty()) {
        return Err(Error::new(BAD_ANSWER));
    }
    let raw = &bytes[end..];
    let body = if let Some(h) = encodings.first() {
        if !h.value.eq_ignore_ascii_case(b"chunked") {
            return Err(Error::new(BAD_ANSWER));
        }
        decoded_chunks(raw)?
    } else {
        if let Some(h) = lengths.first() {
            let expected = std::str::from_utf8(h.value)
                .ok()
                .and_then(|n| n.trim().parse::<usize>().ok())
                .ok_or_else(|| Error::new(BAD_ANSWER))?;
            if expected != raw.len() {
                return Err(Error::new(BAD_ANSWER));
            }
        }
        raw.to_vec()
    };
    if body.iter().all(u8::is_ascii_whitespace) {
        return Ok(Value::Null);
    }
    serde_json::from_slice(&body).map_err(Into::into)
}
fn arr_key(data: &Path, app: &str) -> Option<String> {
    let raw = common::bytes(&data.join(format!("appdata/{app}/config.xml")), 64000).ok()?;
    let raw = std::str::from_utf8(&raw).ok()?;
    let re = regex::Regex::new(r"<ApiKey>\s*([A-Za-z0-9_-]{16,128})\s*</ApiKey>").ok()?;
    let found = re.captures_iter(raw).collect::<Vec<_>>();
    if found.len() != 1 {
        return None;
    }
    Some(found[0][1].to_string())
}
fn arr(app: &str, key: &str, endpoint: &str) -> Result<Value> {
    let version = if ["lidarr", "prowlarr"].contains(&app) {
        "v1"
    } else {
        "v3"
    };
    get(
        app,
        &format!("/api/{version}/{endpoint}"),
        Some(("X-Api-Key", key)),
    )
}
fn seerr(key: &str, endpoint: &str) -> Result<Value> {
    get(
        "seerr",
        &format!("/api/v1{endpoint}"),
        Some(("X-Api-Key", key)),
    )
}
fn array(v: &Value) -> Result<&Vec<Value>> {
    let rows = v.as_array().ok_or_else(|| Error::new(BAD_ANSWER))?;
    if rows.iter().any(|r| !r.is_object()) {
        return Err(Error::new(BAD_ANSWER));
    }
    Ok(rows)
}
fn field<'a>(record: &'a Value, key: &str) -> &'a Value {
    record["fields"]
        .as_array()
        .and_then(|rows| rows.iter().find(|r| r["name"] == key))
        .map(|r| &r["value"])
        .unwrap_or(&Value::Null)
}
fn directory(app: &str) -> &str {
    match app {
        "sonarr" => "/data/tv",
        "radarr" => "/data/movies",
        _ => "/data/music",
    }
}
/// A person's own folder for new films or shows, as the apps see it ("save new ones
/// here too": existing_media.container_path): /data/existing/movies, /data/existing/tv-new,
/// /data/existing/movies-2 ...
fn own_folder(path: &str) -> bool {
    path.strip_prefix("/data/existing/")
        .is_some_and(crate::media_folders::is_any_slot)
}
/// Where Seerr's provider may save a request: the library's own folder, or the
/// person's own. Setup chooses between them (seerr_providers.request_folders).
fn request_folder<'a>(app: &str, saved: &'a str) -> Option<&'a str> {
    let saved = saved.trim_end_matches('/');
    (saved == directory(app) || own_folder(saved)).then_some(saved)
}
fn configured(app: &str, endpoint: &str, rows: &[Value], selected: &[&str], data: &Path) -> bool {
    match endpoint {
        "rootfolder" => rows
            .iter()
            .any(|r| r["path"] == directory(app) && r["accessible"] == true),
        // Each app names its qBittorrent category field after its own media.
        "downloadclient" => rows.iter().any(|r| {
            let (category_field, category) = match app {
                "sonarr" => ("tvCategory", "tv"),
                "radarr" => ("movieCategory", "movies"),
                _ => ("musicCategory", "music"),
            };
            r["enable"] == true
                && text(&r["implementation"]).eq_ignore_ascii_case("qbittorrent")
                && field(r, "host") == "qbittorrent"
                && (field(r, "port") == 8080 || field(r, "port") == "8080")
                && field(r, category_field) == category
        }),
        // Prowlarr masks the stored key ("********") in its answers, so a link is judged
        // by its addresses; the key was checked when the connector made the link.
        "applications" => ["sonarr", "radarr", "lidarr"]
            .iter()
            .filter(|a| selected.contains(a))
            .all(|a| {
                if arr_key(data, a).is_none() {
                    return false;
                }
                rows.iter().any(|r| {
                    ["addOnly", "fullSync"].contains(&text(&r["syncLevel"]))
                        && text(field(r, "baseUrl")).trim_end_matches('/')
                            == format!("http://{a}:{}", common::app_port(a).unwrap_or(0))
                        && text(field(r, "prowlarrUrl")).trim_end_matches('/')
                            == "http://prowlarr:9696"
                })
            }),
        "indexer" => rows.iter().any(|r| {
            if app == "prowlarr" {
                r["enable"] == true
            } else {
                r["enableRss"] == true
                    || r["enableAutomaticSearch"] == true
                    || r["enableInteractiveSearch"] == true
            }
        }),
        _ => false,
    }
}
fn readiness_row(rows: &mut Value, id: &str, state: &str, reason: &str) {
    rows[id] = json!({"result":state,"reason":reason});
}
/// The folder the settings save new films or shows in, as the apps see it: the person's
/// own folder chosen for them under "placement" ("save new ones here too"), else the
/// library's own. The rule of existing_media.new_files_folder, which setup gives Seerr's
/// provider (tests/fixtures/request_folder_cases.json has the cases both run). None when
/// the list is not one setup accepts: then the provider's own folder is judged alone.
fn chosen_folder(cfg: &Value, app: &str) -> Option<String> {
    let kind = match app {
        "sonarr" => "tv",
        "radarr" => "movies",
        _ => return None,
    };
    // Films' and shows' folders are listed in the "movies" row.
    let entries = match &cfg["placement"]["movies"]["extra"] {
        Value::Null => vec![],
        Value::Array(rows) => rows.iter().collect(),
        _ => return None,
    };
    // The (kind, slot) and (kind, path) pairs listed, and the kinds given a place for
    // new ones: setup refuses settings that list one twice, name two places for new
    // ones, or give a kind more folders than it may have (existing_media.checked_extra).
    let mut slots: Vec<(&str, String)> = vec![];
    let mut paths: Vec<(&str, &str)> = vec![];
    let mut writable = vec![];
    let mut found = None;
    for entry in entries {
        let holds = entry["holds"].as_str()?;
        let used = entry["use"]
            .as_str()
            .filter(|u| ["in_place", "new_files"].contains(u))?;
        let new_files = match &entry["new_files"] {
            Value::Null => used == "new_files",
            Value::Bool(new_files) => *new_files,
            _ => return None,
        };
        // Older settings have no slot: use the slot they imply (existing_media.slot).
        let slot = match &entry["slot"] {
            Value::Null if used == "in_place" => holds.to_string(),
            Value::Null => format!("{holds}-new"),
            Value::String(slot) => slot.clone(),
            _ => return None,
        };
        let complete = ["path", "mount", "share", "fstype"]
            .iter()
            .all(|key| entry[*key].is_string());
        let path = entry["path"].as_str().unwrap_or("");
        let had = slots.iter().filter(|(k, _)| *k == holds).count();
        if !["movies", "tv"].contains(&holds)
            || !crate::media_folders::is_slot(holds, &slot)
            || slots.contains(&(holds, slot.clone()))
            || paths.contains(&(holds, path))
            || had >= crate::media_folders::folders_per_kind()
            || !complete
            || (used == "new_files" && !new_files)
            || (new_files && writable.contains(&holds))
        {
            return None;
        }
        if new_files {
            writable.push(holds);
        }
        if holds == kind && new_files {
            found = Some(format!("/data/existing/{slot}"));
        }
        slots.push((holds, slot));
        paths.push((holds, path));
    }
    Some(found.unwrap_or_else(|| directory(app).to_string()))
}
/// `chosen`: the folder the settings save new ones in (chosen_folder), when known.
fn provider(data: &Path, key: &str, app: &str, chosen: Option<&str>) -> Result<bool> {
    let values = seerr(key, &format!("/settings/{app}"))?;
    let values = array(&values)?;
    if values.iter().any(|v| !v["is4k"].is_boolean()) {
        return Err(Error::new(BAD_ANSWER));
    }
    let standard = values
        .iter()
        .filter(|v| v["is4k"] == false)
        .collect::<Vec<_>>();
    if standard.len() != 1 {
        return Ok(false);
    }
    let p = standard[0];
    let Some(manager_key) = arr_key(data, app) else {
        return Ok(false);
    };
    let status = arr(app, &manager_key, "system/status")?;
    let major = text(&status["version"])
        .split('.')
        .next()
        .unwrap_or("")
        .parse::<u32>()
        .unwrap_or(0);
    let base = text(&status["urlBase"]);
    if major < 3
        || (app == "sonarr" && major > 4)
        || base.contains(['?', '#', ':', '\\'])
        || base.starts_with("//")
        || base.split('/').any(|s| s == "..")
        || (!base.is_empty() && !base.starts_with('/'))
    {
        return Ok(false);
    }
    let normal_port = common::app_port(app).unwrap_or(0);
    let Some(folder) = request_folder(app, text(&p["activeDirectory"])) else {
        return Ok(false);
    };
    // A folder chosen for new ones before, and taken back since (setup names it, and
    // the folder to choose in Seerr instead), no longer takes new files: a request
    // saved there is downloaded and never arrives, so a matching path alone is not
    // enough.
    if chosen.is_some_and(|chosen| chosen != folder) {
        return Ok(false);
    }
    if p["isDefault"] != true
        || p["hostname"] != app
        || p["port"] != normal_port
        || p["apiKey"] != manager_key
        || p["useSsl"] != false
        || text(&p["baseUrl"]) != base
        || p["preventSearch"] != false
    {
        return Ok(false);
    }
    let roots = arr(app, &manager_key, "rootfolder")?;
    let roots = array(&roots)?
        .iter()
        .filter(|r| text(&r["path"]).trim_end_matches('/') == folder)
        .collect::<Vec<_>>();
    if roots.len() != 1 || roots[0]["accessible"] != true {
        return Ok(false);
    }
    let local = arr(app, &manager_key, "qualityprofile")?;
    let local = array(&local)?;
    if local.is_empty() || !local.iter().any(|v| v["id"] == p["activeProfileId"]) {
        return Ok(false);
    }
    let id = p["id"].as_u64().ok_or_else(|| Error::new(BAD_ANSWER))?;
    let live = seerr(key, &format!("/service/{app}/{id}"))?;
    let remote = array(&live["profiles"])?;
    if remote.len() != local.len()
        || !local.iter().all(|v| {
            remote
                .iter()
                .any(|r| r["id"] == v["id"] && r["name"] == v["name"])
        })
        || text(&live["urlBase"]) != base
        || !array(&live["rootFolders"])?
            .iter()
            .any(|r| text(&r["path"]).trim_end_matches('/') == folder)
    {
        return Ok(false);
    }
    if app == "sonarr"
        && major == 3
        && !array(&live["languageProfiles"])?
            .iter()
            .any(|r| r["id"] == p["activeLanguageProfileId"])
    {
        return Ok(false);
    }
    Ok(true)
}
pub(crate) fn encoded(value: &str) -> String {
    value
        .bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
                (b as char).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}
fn music_catalogue(data: &Path) -> Result<&'static str> {
    use std::os::unix::fs::MetadataExt;
    let path = common::safe(&data.join("appdata/navidrome/nekoserver-client.json"))?;
    if !path.exists() {
        return Ok("needs_setup");
    }
    let m = std::fs::metadata(&path)?;
    if m.uid() != 0 || m.mode() & 0o077 != 0 {
        return Err(Error::new("Other accounts on this server can read the saved music login, so NekoServer does not use it. Run setup again: sudo bash install.sh"));
    }
    let value = common::json_from(&path, 64000)?;
    let user = text(&value["user"]);
    let salt = text(&value["salt"]);
    let token = text(&value["token"]);
    if value["format"] != "neko-music-client-v1"
        || user.trim().is_empty()
        || user.chars().count() > 128
        || user.chars().any(char::is_control)
        || [salt, token].iter().any(|s| {
            s.len() != 32
                || !s
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        })
    {
        return Err(Error::new(
            "The saved music login is damaged. Run setup again: sudo bash install.sh",
        ));
    }
    let call = |endpoint: &str, extra: &str| -> Result<Value> {
        let query = format!(
            "/rest/{endpoint}.view?u={}&t={token}&s={salt}&v=1.16.1&c=NekoServer&f=json{extra}",
            encoded(user)
        );
        let response = get("navidrome", &query, None)?;
        if response["subsonic-response"]["status"] != "ok" {
            return Err(Error::new(
                "Navidrome did not accept the listening account's saved login",
            ));
        }
        Ok(response["subsonic-response"].clone())
    };
    call("ping", "")?;
    let info = call("getUser", &format!("&username={}", encoded(user)))?;
    if info["user"]["username"] != user || info["user"]["adminRole"] != false {
        return Err(Error::new("The listening account of Navidrome is an administrator, and it must be an ordinary account"));
    }
    let folders = call("getMusicFolders", "")?;
    if folders["musicFolders"]["musicFolder"]
        .as_array()
        .is_none_or(|a| a.is_empty())
    {
        return Err(Error::new("Navidrome shows no music folder"));
    }
    let albums = call("getAlbumList2", "&type=newest&size=1")?;
    if !albums["albumList2"].is_object()
        || albums["albumList2"]
            .get("album")
            .is_some_and(|a| !a.is_array())
    {
        return Err(Error::new(BAD_ANSWER));
    }
    Ok("pass")
}

/// Jellyfin's own NekoServer key (`secrets/jellyfin-readiness.key`, written by setup);
/// Seerr's saved link to this server only as a fallback. Jellyfin alone never needs
/// Seerr. Same rules as `media_readiness.jellyfin_key` in Python.
pub(crate) fn jellyfin_key(data: &Path, saved: &Value, server_id: &str) -> Option<String> {
    let own = common::safe(&data.join("secrets/jellyfin-readiness.key"))
        .ok()
        .filter(|p| p.is_file())
        .and_then(|p| common::bytes(&p, 4096).ok())
        .and_then(|b| String::from_utf8(b).ok())
        .map(|s| s.trim().to_string())
        .unwrap_or_default();
    if !own.is_empty() {
        return Some(own);
    }
    let linked = text(
        saved
            .get("serverId")
            .or_else(|| saved.get("serverID"))
            .unwrap_or(&Value::Null),
    );
    let key = text(&saved["apiKey"]);
    (!server_id.is_empty() && linked == server_id && !key.is_empty()).then(|| key.to_string())
}

/// A check's outcome as the readiness report says it.
fn state_word(outcome: &Result<bool>) -> &'static str {
    match outcome {
        Ok(true) => "pass",
        Ok(false) => "needs_setup",
        Err(_) => "fail",
    }
}
/// The one library of `kind` at `dir` (movies at /data/movies, shows at /data/tv): its
/// item ID, or None when there is not exactly one such library.
fn library_id(libraries: &[Value], dir: &str, kind: &str) -> Option<String> {
    let found = libraries
        .iter()
        .filter(|v| {
            v["Locations"].as_array().is_some_and(|locations| {
                locations
                    .iter()
                    .any(|p| text(p).trim_end_matches('/') == dir)
            })
        })
        .collect::<Vec<_>>();
    if found.len() != 1
        || found[0]["CollectionType"] != kind
        || text(&found[0]["ItemId"]).is_empty()
    {
        return None;
    }
    Some(text(&found[0]["ItemId"]).to_string())
}
/// Jellyfin's first-run account, NekoServer's key and its two libraries. `server_id` and
/// `ids` get what Seerr's check compares with.
fn jellyfin_ready(
    data: &Path,
    saved: &Value,
    server_id: &mut String,
    ids: &mut Vec<String>,
) -> Result<bool> {
    let info = get("jellyfin", "/System/Info/Public", None)?;
    *server_id = text(&info["Id"]).to_string();
    if server_id.is_empty() {
        return Err(Error::new(BAD_ANSWER));
    }
    if info["StartupWizardCompleted"] != true {
        return Ok(false);
    }
    let Some(key) = jellyfin_key(data, saved, server_id) else {
        return Ok(false);
    };
    let values = match get(
        "jellyfin",
        "/Library/VirtualFolders",
        Some(("X-Emby-Token", &key)),
    ) {
        // Revoked or replaced: needs setup (which renews it), not a failure.
        Err(e) if e.is(ErrorKind::Rejected) => return Ok(false),
        other => other?,
    };
    let libraries = array(&values)?;
    for (dir, kind) in [("/data/movies", "movies"), ("/data/tv", "tvshows")] {
        let Some(id) = library_id(libraries, dir, kind) else {
            return Ok(false);
        };
        ids.push(id);
    }
    Ok(true)
}
/// Seerr's login, its link to this Jellyfin and both libraries enabled in it.
fn seerr_ready(key: &str, server_id: &str, ids: &[String]) -> Result<bool> {
    if key.is_empty() {
        return Ok(false);
    }
    if seerr(key, "/settings/public")?["initialized"] != true {
        return Ok(false);
    }
    let link = seerr(key, "/settings/jellyfin")?;
    let linked = text(
        link.get("serverId")
            .or_else(|| link.get("serverID"))
            .unwrap_or(&Value::Null),
    );
    if server_id.is_empty() || linked != server_id {
        return Ok(false);
    }
    let libraries = seerr(key, "/settings/jellyfin/library")?;
    Ok(ids.len() == 2
        && ids.iter().all(|id| {
            array(&libraries).is_ok_and(|rows| {
                rows.iter()
                    .any(|r| text(&r["id"]) == id && r["enabled"] == true)
            })
        }))
}
fn readiness(cfg: &Value, data: &Path, selected: &[&str]) -> Value {
    let mut rows = json!({});
    let settings = if selected.contains(&"seerr") {
        common::json(&data.join("appdata/seerr/settings.json"), 2_000_000)
    } else {
        json!({})
    };
    let saved = &settings["jellyfin"];
    let mut server_id = String::new();
    let mut ids = Vec::new();
    if selected.contains(&"jellyfin") {
        let outcome = jellyfin_ready(data, saved, &mut server_id, &mut ids);
        readiness_row(
            &mut rows,
            "jellyfin:current_libraries",
            state_word(&outcome),
            "Check that Jellyfin has its first account and its film and show libraries, and that it accepts NekoServer's key. If the key was deleted, run setup again.",
        );
    }
    if selected.contains(&"seerr") {
        let key = text(&settings["main"]["apiKey"]);
        readiness_row(
            &mut rows,
            "seerr:current_libraries",
            state_word(&seerr_ready(key, &server_id, &ids)),
            "Check that Seerr is signed in, uses this Jellyfin and has its film and show libraries switched on.",
        );
        for app in ["sonarr", "radarr"].iter().filter(|a| selected.contains(a)) {
            let outcome = if key.is_empty() {
                Ok(false)
            } else {
                provider(data, key, app, chosen_folder(cfg, app).as_deref())
            };
            readiness_row(
                &mut rows,
                &format!("seerr:provider:{app}"),
                state_word(&outcome),
                "Check in Seerr that this app is the default one, and that its quality profile and folder still exist.",
            );
        }
    }
    if selected.contains(&"navidrome") {
        let state = music_catalogue(data).unwrap_or("fail");
        readiness_row(
            &mut rows,
            "navidrome:catalogue",
            state,
            "Checks that the listening account can sign in and see the music. Whether music plays is for you to test.",
        );
    }
    for app in ["qbittorrent", "navidrome"]
        .iter()
        .filter(|a| selected.contains(a))
    {
        readiness_row(
            &mut rows,
            &format!("{app}:authenticated_playback_or_transfer"),
            "needs_setup",
            "Whether downloads and playback work is not checked here. Test it on your server.",
        );
    }
    readiness_row(
        &mut rows,
        "end_to_end_media",
        "needs_setup",
        "Test it yourself: request a film, wait until it is downloaded, and play it.",
    );
    rows
}
/// Apps that import, move, rename or delete files in the media library. Jellyfin is one
/// of them: you delete films and shows from its apps. Bazarr writes each subtitle next
/// to its film or episode.
pub(crate) const LIBRARY_WRITERS: [&str; 5] = ["sonarr", "radarr", "lidarr", "jellyfin", "bazarr"];
/// The mount's writability is what the app needs; while a monthly update checks the
/// apps, a library writer's writable library may be read-only instead.
fn writable_as_expected(app: &str, expected: bool, actual: &Value, checking: bool) -> bool {
    *actual == expected
        || (checking && expected && LIBRARY_WRITERS.contains(&app) && *actual == false)
}
/// The app's own data folder (`expected`) is mounted where the app keeps it, writable:
/// its settings and database are written there. Mounted read-only, the folder is the
/// right one and the app still cannot work, so the path alone is not enough. A monthly
/// update never makes it read-only (maintenance.rs quarantined leaves /config as it is).
fn own_data_mounted(app: &str, mounts: &[Value], expected: &Path) -> bool {
    let target = match app {
        "seerr" => "/app/config",
        "navidrome" => "/data",
        _ => "/config",
    };
    mounts.iter().any(|m| {
        Path::new(text(&m["Source"])) == expected && m["Destination"] == target && m["RW"] == true
    })
}
/// `checking`: a maintenance run is checking the apps; before it commits, the library
/// mounts of the apps that import, move or delete media may be read-only.
/// `music`: the drive that holds the music library and its downloads (setup's choice).
fn inspect(
    docker: &common::Patience,
    app: &str,
    data: &Path,
    media: &Path,
    music: &Path,
    checking: bool,
) -> Result<Value> {
    let filter = format!("label=com.docker.compose.project=neko-{app}");
    let service = format!("label=com.docker.compose.service={app}");
    let (code, ids) = docker.probe(&[
        "docker", "ps", "-aq", "--filter", &filter, "--filter", &service,
    ]);
    let ids = ids.lines().collect::<Vec<_>>();
    if code != 0 || ids.len() != 1 {
        return Err(Error::new(
            "Docker doesn't show exactly one container for this app",
        ));
    }
    let (code, raw) = docker.probe(&["docker", "inspect", ids[0]]);
    if code != 0 {
        return Err(Error::new("Docker couldn't describe the app's container"));
    }
    let values: Value = serde_json::from_str(&raw)?;
    let item = array(&values)?
        .first()
        .ok_or_else(|| Error::new("Docker doesn't know the app's container any more"))?;
    let running = item["State"]["Status"] == "running";
    let health = item["State"]["Health"]["Status"]
        .as_str()
        .unwrap_or("not_defined");
    let network = on_apps_network(item, &|id| {
        let (code, raw) = docker.probe(&["docker", "inspect", id]);
        (code == 0)
            .then(|| serde_json::from_str::<Value>(&raw).ok())
            .flatten()
            .and_then(|v| v.get(0).cloned())
    });
    let mounts = array(&item["Mounts"])?;
    let appdata = own_data_mounted(app, mounts, &data.join(format!("appdata/{app}")));
    let expected_media = match app {
        "jellyfin" => vec![("movies", "/data/movies", true), ("tv", "/data/tv", true)],
        "navidrome" => vec![("music", "/music", false)],
        // Lidarr only handles music: one SSD mount keeps downloads and library on the same mount.
        "lidarr" => vec![("", "/data", true)],
        "sonarr" | "radarr" | "bazarr" => vec![("", "/data", true)],
        // qBittorrent sees only the downloads (the music's checked below).
        "qbittorrent" => vec![("downloads", "/data/downloads", true)],
        _ => vec![],
    };
    let media_ok = expected_media.iter().all(|(folder, dest, rw)| {
        mounts.iter().any(|m| {
            Path::new(text(&m["Source"]))
                == (if app == "navidrome" || app == "lidarr" {
                    music
                } else {
                    media
                })
                .join("library")
                .join(folder)
                && m["Destination"] == *dest
                && writable_as_expected(app, *rw, &m["RW"], checking)
        })
    });
    let ssd_music_ok = app != "qbittorrent"
        || mounts.iter().any(|m| {
            m["Source"]
                == music
                    .join(common::shared_folder("music", 1))
                    .to_string_lossy()
                    .as_ref()
                && m["Destination"] == "/data/downloads/music"
                && m["RW"] == true
        });
    let media_ok = media_ok && ssd_music_ok;
    // Reachability needs a valid HTTP response; authenticated JSON checks below prove APIs.
    let http_status = if running { reachability(app) } else { None };
    let reachable = http_status.is_some();
    Ok(
        json!({"result":if running&&health!="unhealthy"&&network&&appdata&&media_ok&&reachable {"pass"}else{"fail"},"container":item["State"]["Status"],"docker_health":health,"network":network,"appdata_mount":appdata,"media_mount":media_ok,"http_status":http_status,"started_at":item["State"]["StartedAt"]}),
    )
}
/// The container is on the apps' network (nekoserver-media), itself or, for qBittorrent
/// behind the download VPN, through the VPN container whose network it runs in
/// (`network_mode: service:gluetun`; Docker shows it as "container:<id>"). `inspect`
/// gives what `docker inspect` says of a container.
fn on_apps_network(item: &Value, inspect: &dyn Fn(&str) -> Option<Value>) -> bool {
    let on = |v: &Value| {
        v["NetworkSettings"]["Networks"]
            .get("nekoserver-media")
            .is_some()
    };
    if on(item) {
        return true;
    }
    item["HostConfig"]["NetworkMode"]
        .as_str()
        .and_then(|mode| mode.strip_prefix("container:"))
        .filter(|id| !id.is_empty() && id.len() <= 64 && id.bytes().all(|b| b.is_ascii_hexdigit()))
        .and_then(inspect)
        .is_some_and(|vpn| on(&vpn))
}
fn reachability(app: &str) -> Option<u16> {
    port(app)
        .ok()
        .and_then(|port| answers_within(port, PAGE_WAIT))
}
/// How long the hourly check waits for an app's page: its answer is shown for an hour, so
/// a page that is only slow on a busy server is not taken for an app that does not respond.
const PAGE_WAIT: Duration = Duration::from_secs(20);
/// The status of an HTTP response from its first line alone. The rest of what was read
/// may end inside a character (a page's text cut at 4096 bytes), so it is never decoded.
fn status_code(response: &[u8]) -> u16 {
    let line = response.split(|b| *b == b'\n').next().unwrap_or_default();
    String::from_utf8_lossy(line)
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(0)
}
/// Whether the app on this local port answers a web request: the HTTP status for a
/// page, a login redirect or a login challenge, None otherwise. API JSON is not
/// required at the HTML root, and redirects are not followed.
pub(crate) fn answers(port: u16) -> Option<u16> {
    answers_within(port, Duration::from_secs(3))
}
fn answers_within(port: u16, wait: Duration) -> Option<u16> {
    let result = (|| -> Result<Option<u16>> {
        let mut stream = TcpStream::connect_timeout(
            &SocketAddr::from(([127, 0, 0, 1], port)),
            Duration::from_secs(2),
        )?;
        stream.set_read_timeout(Some(wait))?;
        stream.set_write_timeout(Some(Duration::from_secs(3)))?;
        stream.write_all(
            format!("GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n")
                .as_bytes(),
        )?;
        let mut buf = [0u8; 4096];
        let n = stream.read(&mut buf)?;
        let status = status_code(&buf[..n]);
        Ok(
            if (200..400).contains(&status) || [401, 403].contains(&status) {
                Some(status)
            } else {
                None
            },
        )
    })();
    result.unwrap_or(None)
}
/// The apps to check: those of media.services whose groups are on (common::media_services).
/// A group switched off at a later setup run (Music, say) stays in the list, its apps
/// stopped and their data kept, so it is skipped: checked, its stopped apps would fail
/// every hour, and the monthly update, which needs this check to pass, would never run.
fn checked_apps(cfg: &Value) -> Result<Vec<&str>> {
    let listed = cfg["media"]["services"]
        .as_array()
        .ok_or_else(|| Error::new(APPS_DAMAGED))?;
    if listed.iter().any(|a| !MEDIA_APPS.contains(&text(a))) {
        return Err(Error::new(APPS_DAMAGED));
    }
    let selected = common::media_services(cfg);
    if selected.is_empty() {
        return Err(Error::new(APPS_DAMAGED));
    }
    Ok(selected)
}
/// One *arr app's connections (download client, indexer, root folder; for Prowlarr its
/// apps and indexer), checked through its API with its key.
fn integration(app: &str, data: &Path, selected: &[&str]) -> Value {
    let Some(key) = arr_key(data, app) else {
        return json!({"result":"needs_setup","reason":"NekoServer has no key for this app yet"});
    };
    let mut row = json!({"result":"pass","note":"Only the settings were checked. Whether downloads and playback work is for you to test"});
    if arr(app, &key, "system/status").is_err() {
        row["result"] = json!("fail");
        return row;
    }
    let endpoints = if app == "prowlarr" {
        vec!["applications", "indexer"]
    } else {
        vec!["downloadclient", "indexer", "rootfolder"]
    };
    for endpoint in endpoints {
        match arr(app, &key, endpoint)
            .and_then(|v| array(&v).map(|rows| configured(app, endpoint, rows, selected, data)))
        {
            Ok(valid) => {
                row[format!("{endpoint}_configured")] = json!(valid);
                // An indexer needs an account with a provider and is optional:
                // without one, requests cannot be found, but the apps, their
                // backups and the monthly update work. It is reported, not held
                // against the app.
                if !valid && endpoint == "indexer" {
                    row["note"] = json!("No source (indexer) is chosen yet, so nothing can be found until you add one in Prowlarr");
                } else if !valid && row["result"] == "pass" {
                    row["result"] = json!("needs_setup");
                }
            }
            Err(_) => {
                row[format!("{endpoint}_configured")] = Value::Null;
                row["result"] = json!("fail");
            }
        }
    }
    row
}
/// Bazarr's API key, under "auth" in its settings file (bazarr_setup.auth_key): the
/// "sonarr" and "radarr" sections hold one too.
fn bazarr_key(data: &Path) -> Option<String> {
    let raw = common::bytes(&data.join("appdata/bazarr/config/config.yaml"), 256_000).ok()?;
    auth_key(std::str::from_utf8(&raw).ok()?)
}
fn auth_key(text: &str) -> Option<String> {
    let key = regex::Regex::new(r#"^\s+apikey:\s*['"]?([0-9a-f]{32})['"]?\s*$"#).ok()?;
    let mut inside = false;
    for line in text.lines() {
        if line.starts_with(|c: char| !c.is_whitespace()) {
            inside = line.trim_end() == "auth:";
        } else if let Some(found) = key.captures(line).filter(|_| inside) {
            return Some(found[1].to_string());
        }
    }
    None
}
/// Bazarr's link to Sonarr and Radarr (bazarr_setup.py), through its API with its key:
/// "fail" when Bazarr does not answer, "needs_setup" when it does not reach one of them.
/// Bazarr asks each one for its version: Bazarr 1.6.3's /api/system/status gives
/// {"data": {"sonarr_version": "<a version>"}} when it reaches Sonarr (seen in the
/// real-apps run); anything but a version number counts as not reached. Its key goes in X-Api-Key, which Bazarr reads as it reads
/// X-API-KEY (header names are not case-sensitive). A subtitle not found is never a row
/// here: only the link is checked.
fn subtitles_link(data: &Path, selected: &[&str]) -> Value {
    let Some(key) = bazarr_key(data) else {
        return json!({"result":"needs_setup","reason":"NekoServer has no key for this app yet"});
    };
    let status = match get("bazarr", "/api/system/status", Some(("X-Api-Key", &key))) {
        Ok(status) => status,
        Err(e) => return json!({"result":"fail","reason":e.to_string()}),
    };
    let version = regex::Regex::new(r"^[0-9]+(\.[0-9]+)+").unwrap();
    let mut row = json!({"result":"pass"});
    for (app, unreached) in [
        ("sonarr", "Bazarr can't reach Sonarr"),
        ("radarr", "Bazarr can't reach Radarr"),
    ] {
        if !selected.contains(&app) {
            continue;
        }
        let reached = version.is_match(text(&status["data"][format!("{app}_version")]));
        row[format!("{app}_reached")] = json!(reached);
        if !reached {
            row["result"] = json!("needs_setup");
            row["reason"] = json!(unreached);
        }
    }
    row
}
/// The media check's report (`check`) judged by `judge`, checked again every 5 seconds for
/// up to `wait` seconds while the judgement fails and an app started less than `wait`
/// seconds ago. An app started moments ago can answer its page while its accounts, keys,
/// libraries and the links to it still fail, so only the last judgement counts. Apps up
/// for longer are judged at once. The caller's own judgement decides, so a row a person
/// never finished, or another app's trouble an update is not held to, is no reason to wait.
pub(crate) fn once_started<T>(
    wait: u64,
    check: impl Fn() -> Result<Value>,
    judge: impl Fn(&Value) -> Result<T>,
) -> Result<T> {
    let start = Instant::now();
    let mut said = false;
    loop {
        let report = check()?;
        let judged = judge(&report);
        let waited = start.elapsed().as_secs();
        let Err(e) = &judged else { return judged };
        if waited >= wait || !started_within(&report, wait) {
            return judged;
        }
        if !said {
            println!(
                "{}",
                filled(
                    "App health checks: an app was started moments ago and is not ready yet ({error}). NekoServer checks again every 5 seconds, for up to {wait}.",
                    &[("error", &e), ("wait", &counted(wait.div_ceil(60), &common::MINUTES, &[]))],
                )
            );
            said = true;
        }
        std::thread::sleep(Duration::from_secs(5));
    }
}
/// Whether an app's container started (Docker's StartedAt) less than `wait` seconds ago.
fn started_within(report: &Value, wait: u64) -> bool {
    let now = chrono::Utc::now();
    let rows = report["services"].as_object().into_iter().flatten();
    rows.filter_map(|(_, row)| chrono::DateTime::parse_from_rfc3339(text(&row["started_at"])).ok())
        .any(|at| (now - at.with_timezone(&chrono::Utc)).num_seconds() < wait as i64)
}
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let config = a.path("config")?;
    let cfg = common::json(&config, 2_000_000);
    let data = common::mount_path(text(&cfg["data_mount"]))?;
    let media = common::mount_path(text(&cfg["media_mount"]))?;
    let music = common::files_root(&cfg, "music")?;
    // The drive the films and shows are on (the media drive unless placed elsewhere).
    let films = common::files_root(&cfg, "movies")?;
    backup::guard(&config, &data, &media)?;
    let output = common::safe(&a.path("output")?)?;
    if output != data.join("reports/media/latest.json") {
        return Err(Error::new(
            "The report of the app health checks can be saved only in its own place",
        ));
    }
    // A maintenance run's check (before its snapshot and before it commits) waits for
    // an hourly check at work to end: failing at once would refuse or undo a good
    // update. The hourly check itself simply skips its hour.
    let lock = Path::new("/run/nekoserver-media-health.lock");
    let _lock = if a.flag("checking") {
        common::lock_wait(lock, std::time::Duration::from_secs(10 * 60))?
    } else {
        common::lock(lock)?
    };
    let selected = checked_apps(&cfg)?;
    let checking = a.flag("checking");
    let mut services = json!({});
    let docker = common::Patience::new(common::DOCKER_ANSWERS);
    for app in &selected {
        services[app] = inspect(&docker, app, &data, &films, &music, checking).unwrap_or_else(|_| json!({"result":"fail","reason":"NekoServer couldn't check the app's container, its folders or its answer"}));
    }
    let mut integrations = json!({});
    for app in ["sonarr", "radarr", "lidarr", "prowlarr"]
        .iter()
        .filter(|a| selected.contains(a))
    {
        integrations[app] = integration(app, &data, &selected);
    }
    if selected.contains(&"bazarr") {
        integrations["bazarr"] = subtitles_link(&data, &selected);
    }
    let mut report = json!({"services":services,"integrations":integrations,"readiness":readiness(&cfg, &data, &selected)});
    let mut counts = json!({"pass":0,"warning":0,"fail":0,"needs_setup":0});
    for group in ["services", "integrations", "readiness"] {
        for row in report[group].as_object().unwrap().values() {
            let key = text(&row["result"]);
            counts[key] = json!(counts[key].as_u64().unwrap_or(0) + 1);
        }
    }
    backup::guard(&config, &data, &media)?;
    report["generated_at"] = json!(chrono::Utc::now().to_rfc3339());
    report["summary"] = counts.clone();
    common::atomic_json(&output, &report)?;
    if counts["fail"].as_u64().unwrap_or(0) > 0 {
        std::process::exit(2);
    }
    if counts["needs_setup"].as_u64().unwrap_or(0) > 0 {
        std::process::exit(3);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    /// An app that takes the connection but does not answer in time (while it starts) is
    /// said so, never as the system's "Resource temporarily unavailable (os error 11)".
    #[test]
    fn an_app_that_takes_the_connection_but_does_not_answer_yet_is_said_so() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let mut stream = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        let _held = listener.accept().unwrap();
        let silent =
            read_answer(&mut stream, Instant::now(), Duration::from_millis(50)).unwrap_err();
        assert!(silent.is(ErrorKind::NotReady), "{silent}");
        let silent = silent.to_string();
        assert!(silent.ends_with(STARTING), "{silent}");
        assert!(!silent.contains("os error"), "{silent}");
    }
    /// A key goes to Docker's port keeper (root) or into a container, never to another
    /// account's program that holds the app's port.
    #[test]
    fn an_apps_key_goes_only_to_the_apps_own_end() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let stream = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        let _held = listener.accept().unwrap();
        let table = crate::testkit::temp_dir().join(format!("neko-app-end-{}", std::process::id()));
        let owned_by = |uid: u32| {
            let (app, here) = (stream.peer_addr().unwrap(), stream.local_addr().unwrap());
            let line = serve::tests::table_line(app, here, uid);
            std::fs::write(&table, format!("{}\n{line}\n", serve::tests::TABLE_HEAD)).unwrap();
            app_end(std::slice::from_ref(&table), &stream).map_err(|e| e.to_string())
        };
        assert!(owned_by(0).is_ok(), "Docker's port keeper runs as root");
        let other = owned_by(common::euid() + 1).unwrap_err();
        assert!(other.contains("another account"), "{other}");
        // Docker's port keeper closing at once while the app starts is refused as well,
        // and not said as another account's program.
        let closing = owned_by(serve::UNTRUSTED).unwrap_err();
        assert!(closing.contains("may still be starting"), "{closing}");
        std::fs::write(&table, "").unwrap();
        assert!(
            app_end(std::slice::from_ref(&table), &stream).is_ok(),
            "inside a container"
        );
        let _ = std::fs::remove_file(&table);
    }
    fn fields(pairs: &[(&str, Value)]) -> Value {
        json!(pairs
            .iter()
            .map(|(n, v)| json!({"name": n, "value": v}))
            .collect::<Vec<_>>())
    }
    /// Music switched off at a later setup run: Navidrome and Lidarr are stopped but still
    /// listed, and must not be checked, or they fail every hour and hold every monthly
    /// update back (maintenance needs this check to pass).
    #[test]
    fn apps_of_a_group_switched_off_are_not_checked() {
        let all = json!([
            "jellyfin",
            "navidrome",
            "sonarr",
            "radarr",
            "lidarr",
            "prowlarr",
            "seerr",
            "qbittorrent"
        ]);
        let cfg =
            json!({"media": {"services": all}, "media_apps": {"movies": true, "music": false}});
        assert_eq!(
            checked_apps(&cfg).unwrap(),
            [
                "jellyfin",
                "sonarr",
                "radarr",
                "prowlarr",
                "seerr",
                "qbittorrent",
                "bazarr"
            ]
        );
        // Settings without groups check the whole list, and Bazarr with Sonarr and Radarr.
        let before = json!({"media": {"services": all}});
        assert_eq!(checked_apps(&before).unwrap().len(), 9);
        // A name it does not know is still refused, even in a group that is off.
        let wrong = json!({"media": {"services": ["jellyfin", "plex"]}});
        assert!(checked_apps(&wrong).is_err());
        let none = json!({"media": {"services": ["navidrome"]}, "media_apps": {"music": false}});
        assert!(checked_apps(&none).is_err());
    }
    /// Bazarr's key is read from the "auth" section of its settings file only.
    #[test]
    fn bazarrs_key_is_its_own_not_sonarrs() {
        let key = "ab".repeat(16); // a made-up key in the form Bazarr writes
        let text = format!(
            "sonarr:\n  apikey: {}\nauth:\n  type: form\n  apikey: '{key}'\nradarr:\n  apikey: {}\n",
            "a".repeat(32),
            "b".repeat(32)
        );
        assert_eq!(auth_key(&text).as_deref(), Some(key.as_str()));
        assert_eq!(auth_key(&format!("sonarr:\n  apikey: {key}\n")), None);
        assert_eq!(auth_key("auth:\n  apikey: not-a-key\n"), None);
        assert!(LIBRARY_WRITERS.contains(&"bazarr"));
    }
    /// "Save new ones here too": Seerr's provider may save into the person's own folder,
    /// and the readiness check does not call that a changed provider. Anything else is.
    #[test]
    fn a_request_may_be_saved_in_the_librarys_folder_or_the_persons_own() {
        assert_eq!(
            request_folder("radarr", "/data/movies/"),
            Some("/data/movies")
        );
        assert_eq!(
            request_folder("radarr", "/data/existing/movies"),
            Some("/data/existing/movies")
        );
        assert_eq!(
            request_folder("sonarr", "/data/existing/tv-new"),
            Some("/data/existing/tv-new")
        );
        // A second or third folder of films may take the new ones.
        assert_eq!(
            request_folder("radarr", "/data/existing/movies-2"),
            Some("/data/existing/movies-2")
        );
        for elsewhere in [
            "/data/tv",
            "/data/existing",
            "/data/existing/",
            "/data/existing/-new",
            "/data/existing/movies-0",
            "/data/existing/movies-x",
            "/data/existing/photos",
            "/data/existing/movies/more",
            "/data/existing/../movies",
            "/mnt/films",
            "",
        ] {
            assert_eq!(request_folder("radarr", elsewhere), None, "{elsewhere}");
        }
    }
    /// The download client is judged by each app's own category field, as the apps
    /// name it (tvCategory, movieCategory, musicCategory), not a field "category".
    #[test]
    fn a_download_client_with_the_apps_own_category_field_counts() {
        let data = crate::testkit::temp_dir();
        for (app, field_name, category) in [
            ("sonarr", "tvCategory", "tv"),
            ("radarr", "movieCategory", "movies"),
            ("lidarr", "musicCategory", "music"),
        ] {
            let row = json!({"enable": true, "implementation": "QBittorrent", "fields": fields(&[
                ("host", json!("qbittorrent")), ("port", json!(8080)), (field_name, json!(category))])});
            assert!(
                configured(
                    app,
                    "downloadclient",
                    std::slice::from_ref(&row),
                    &[],
                    &data
                ),
                "{app}"
            );
            let wrong = json!({"enable": true, "implementation": "QBittorrent", "fields": fields(&[
                ("host", json!("qbittorrent")), ("port", json!(8080)), ("category", json!(category))])});
            assert!(
                !configured(app, "downloadclient", &[wrong], &[], &data),
                "{app} old field name"
            );
        }
    }
    /// Prowlarr masks the stored key: a link is judged by its addresses and sync level.
    #[test]
    fn a_prowlarr_link_with_a_masked_key_counts() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-prowlarr-link-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join("appdata/sonarr")).unwrap();
        std::fs::write(
            root.join("appdata/sonarr/config.xml"),
            "<Config><ApiKey>abcdefghijklmnopqrstuvwxyz123456</ApiKey></Config>",
        )
        .unwrap();
        let link = |base: &str| {
            json!({"name": "neko-sonarr", "syncLevel": "addOnly", "fields": fields(&[
                ("prowlarrUrl", json!("http://prowlarr:9696")), ("baseUrl", json!(base)), ("apiKey", json!("********"))])})
        };
        assert!(configured(
            "prowlarr",
            "applications",
            &[link("http://sonarr:8989")],
            &["sonarr"],
            &root
        ));
        assert!(!configured(
            "prowlarr",
            "applications",
            &[link("http://elsewhere:8989")],
            &["sonarr"],
            &root
        ));
        let _ = std::fs::remove_dir_all(&root);
    }
    #[test]
    fn a_rejected_key_is_told_apart_from_other_errors() {
        assert!(success(Some(200)).is_ok());
        assert!(success(Some(204)).is_ok());
        assert_eq!(success(Some(404)).unwrap_err().to_string(), NOT_THERE);
        assert!(success(Some(404)).unwrap_err().is(ErrorKind::NotThere));
        for code in [401, 403] {
            assert_eq!(success(Some(code)).unwrap_err().to_string(), REJECTED);
            assert!(success(Some(code)).unwrap_err().is(ErrorKind::Rejected));
        }
        for code in [Some(500), Some(404), None] {
            assert_ne!(success(code).unwrap_err().to_string(), REJECTED);
            assert!(!success(code).unwrap_err().is(ErrorKind::Rejected));
        }
    }
    /// The same cases `tests/test_review_fixes.py` runs against Python.
    #[test]
    fn jellyfin_key_matches_the_shared_fixture() {
        let cases: Value =
            serde_json::from_str(include_str!("../../tests/fixtures/jellyfin_key_cases.json"))
                .unwrap();
        for case in cases.as_array().unwrap() {
            let name = text(&case["name"]);
            let root = crate::testkit::temp_dir().join(format!(
                "neko-jfkey-{}-{}",
                name.replace(' ', "-"),
                std::process::id()
            ));
            let _ = std::fs::remove_dir_all(&root);
            std::fs::create_dir_all(root.join("secrets")).unwrap();
            if let Some(own) = case["own_key"].as_str() {
                std::fs::write(root.join("secrets/jellyfin-readiness.key"), own).unwrap();
            }
            let got = jellyfin_key(
                &root,
                &case["settings"]["jellyfin"],
                text(&case["server_id"]),
            );
            assert_eq!(got.as_deref(), case["expected"].as_str(), "case {name}");
            let _ = std::fs::remove_dir_all(&root);
        }
    }
    /// The folder the settings save new ones in, as setup reads them
    /// (`tests/test_seerr_folders.py` runs the same cases against Python).
    #[test]
    fn the_chosen_folder_matches_the_shared_fixture() {
        let cases: Value = serde_json::from_str(include_str!(
            "../../tests/fixtures/request_folder_cases.json"
        ))
        .unwrap();
        for case in cases.as_array().unwrap() {
            let cfg = json!({"placement": case["placement"]});
            for app in ["radarr", "sonarr"] {
                assert_eq!(
                    chosen_folder(&cfg, app).as_deref(),
                    case["expected"][app].as_str(),
                    "{} ({app})",
                    case["name"]
                );
            }
        }
        assert_eq!(chosen_folder(&json!({}), "lidarr"), None);
    }
    /// An app's own data mounted read-only does not count as its data mounted, even at
    /// the right path.
    #[test]
    fn app_data_the_app_cannot_write_to_is_not_its_data_mounted() {
        let data = Path::new("/srv/nekoserver/appdata");
        for (app, target) in [
            ("radarr", "/config"),
            ("seerr", "/app/config"),
            ("navidrome", "/data"),
        ] {
            let folder = data.join(app);
            let mount = |rw: bool| json!([{"Type": "bind", "Source": folder.to_str().unwrap(), "Destination": target, "RW": rw}]);
            let writable = mount(true);
            assert!(
                own_data_mounted(app, writable.as_array().unwrap(), &folder),
                "{app}"
            );
            let read_only = mount(false);
            assert!(
                !own_data_mounted(app, read_only.as_array().unwrap(), &folder),
                "{app}"
            );
        }
    }
    #[test]
    fn a_read_only_library_passes_only_while_an_update_checks_a_library_writer() {
        assert!(writable_as_expected("sonarr", true, &json!(true), false));
        assert!(!writable_as_expected("sonarr", true, &json!(false), false));
        assert!(writable_as_expected("sonarr", true, &json!(false), true));
        assert!(writable_as_expected("lidarr", true, &json!(false), true));
        // qBittorrent keeps downloading, and a read-only mount where one is expected stays wrong.
        assert!(!writable_as_expected(
            "qbittorrent",
            true,
            &json!(false),
            true
        ));
        assert!(writable_as_expected("jellyfin", true, &json!(false), true));
        // Navidrome only reads the music: a writable mount there stays wrong.
        assert!(!writable_as_expected(
            "navidrome",
            false,
            &json!(true),
            true
        ));
    }
    #[test]
    fn chunked_json_is_decoded() {
        assert_eq!(
            decoded_chunks(b"7\r\n{\"a\":1}\r\n0\r\n\r\n").unwrap(),
            b"{\"a\":1}"
        );
    }
    #[test]
    fn chunk_extensions_and_multiple_chunks_are_supported() {
        assert_eq!(
            decoded_chunks(b"2;fixture=yes\r\n{}\r\n1\r\n\n\r\n0\r\n\r\n").unwrap(),
            b"{}\n"
        );
    }
    #[test]
    fn truncated_chunks_are_rejected() {
        assert!(decoded_chunks(b"7\r\n{}").is_err());
    }
    #[test]
    fn invalid_chunk_length_is_rejected() {
        assert!(decoded_chunks(b"no\r\n{}\r\n").is_err());
    }
    #[test]
    fn oversized_chunk_is_rejected_without_allocation() {
        assert!(decoded_chunks(b"ffffff\r\n").is_err());
    }
    #[test]
    fn unterminated_chunked_response_is_rejected() {
        assert!(decoded_chunks(b"2\r\n{}\r\n").is_err());
    }
    #[test]
    fn api_records_must_be_objects() {
        assert!(array(&json!([1, 2])).is_err());
        assert!(array(&json!({"unexpected":true})).is_err());
    }
}

#[cfg(test)]
mod vpn_network_tests {
    use super::*;
    /// qBittorrent behind the download VPN has no network of its own: it is on the apps'
    /// network through the VPN container's, which is asked; any other is not.
    #[test]
    fn qbittorrent_behind_the_vpn_is_on_the_apps_network_through_it() {
        let on = json!({"NetworkSettings": {"Networks": {"nekoserver-media": {}}}});
        let none = |_: &str| -> Option<Value> { panic!("nothing else is asked") };
        assert!(on_apps_network(&on, &none));
        let behind = json!({"HostConfig": {"NetworkMode": "container:4f1c2a9b"},
            "NetworkSettings": {"Networks": {}}});
        let asked = std::cell::RefCell::new(vec![]);
        let vpn = |id: &str| {
            asked.borrow_mut().push(id.to_string());
            Some(on.clone())
        };
        assert!(on_apps_network(&behind, &vpn));
        assert_eq!(*asked.borrow(), ["4f1c2a9b"]);
        // The VPN container off the apps' network, or not found: not on it.
        let elsewhere = |_: &str| Some(json!({"NetworkSettings": {"Networks": {"bridge": {}}}}));
        assert!(!on_apps_network(&behind, &elsewhere));
        assert!(!on_apps_network(&behind, &|_| None));
        // Another network mode, or a name that is not a container's ID, is never followed.
        for mode in [
            "host",
            "bridge",
            "container:../x",
            "container:",
            "service:gluetun",
        ] {
            let item =
                json!({"HostConfig": {"NetworkMode": mode}, "NetworkSettings": {"Networks": {}}});
            assert!(!on_apps_network(&item, &none), "{mode}");
        }
    }
}
#[cfg(test)]
mod status_line_tests {
    use super::*;
    /// A page whose text is cut inside a character by the 4096-byte read still answers.
    /// A page that takes longer than a moment is a slow server, not an app that is gone.
    #[test]
    fn a_slow_page_still_answers_the_hourly_check() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let served = std::thread::spawn(move || {
            let mut stream = listener.accept().unwrap().0;
            let mut asked = [0u8; 512];
            let _ = stream.read(&mut asked);
            std::thread::sleep(Duration::from_millis(400));
            let _ = stream.write_all(b"HTTP/1.1 200 OK\r\n\r\n");
        });
        assert_eq!(answers_within(port, PAGE_WAIT), Some(200));
        served.join().unwrap();
        assert!(PAGE_WAIT > Duration::from_secs(15));
    }

    #[test]
    fn a_page_cut_inside_a_character_still_answers() {
        let mut page = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n".to_vec();
        page.extend("é".repeat(3000).as_bytes());
        let cut = &page[..4095.min(page.len())];
        assert!(
            std::str::from_utf8(cut).is_err(),
            "the read ends inside a character"
        );
        assert_eq!(status_code(cut), 200);
        assert_eq!(status_code(b"HTTP/1.1 302 Found\r\n"), 302);
        assert_eq!(status_code(b"garbage"), 0);
    }
    /// An app on this port that gives each answer in `said` in turn, then the last again.
    fn app_answering(said: &'static [&'static str]) -> u16 {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for (n, stream) in listener.incoming().enumerate() {
                let mut stream = stream.unwrap();
                let _ = stream.read(&mut [0u8; 1024]);
                let status = said[n.min(said.len() - 1)];
                let _ = stream.write_all(format!("HTTP/1.1 {status}\r\n\r\n").as_bytes());
            }
        });
        port
    }
    /// Jellyfin's report: its page on `page`, its libraries through its API on `api` (an
    /// answer of 401 is a key it does not take yet), its container started `up` seconds ago.
    fn report(page: u16, api: u16, up: i64) -> Value {
        let started = chrono::Utc::now() - chrono::Duration::seconds(up);
        let http_status = answers(page);
        let libraries = match answers(api) {
            Some(200) => "pass",
            Some(401) => "needs_setup",
            _ => "fail",
        };
        json!({"services": {"jellyfin": {"container": "running", "http_status": http_status,
            "started_at": started.to_rfc3339(),
            "result": if http_status.is_some() { "pass" } else { "fail" }}},
            "integrations": {}, "readiness": {"jellyfin:current_libraries": {"result": libraries}}})
    }
    /// Jellyfin started seconds ago answers its page at once but its API with 503, then
    /// 401, before it answers right: after an update (nothing waited for a person before),
    /// every row gets its waiting time and the check passes. An API that never comes right
    /// fails, named; an app up for long is judged at once.
    #[test]
    fn an_app_still_starting_is_waited_for_and_one_that_never_starts_fails() {
        let after_update = |r: &Value| crate::maintenance::media_ready(r, Some(&[]), None);
        let page = app_answering(&["302 Found"]);
        let api = app_answering(&["503 Service Unavailable", "401 Unauthorized", "200 OK"]);
        let ready = once_started(60, || Ok(report(page, api, 0)), after_update);
        assert!(ready.is_ok_and(|w| w.is_empty()));

        let api = app_answering(&["503 Service Unavailable"]);
        let said = once_started(6, || Ok(report(page, api, 0)), after_update);
        assert!(said
            .unwrap_err()
            .to_string()
            .contains("jellyfin:current_libraries: fail"));

        let api = app_answering(&["503 Service Unavailable", "200 OK"]);
        let at_once = once_started(60, || Ok(report(page, api, 3600)), after_update);
        assert!(at_once
            .unwrap_err()
            .to_string()
            .contains("jellyfin:current_libraries: fail"));
    }
    /// A row a person left unfinished before the update (the first check found it waiting
    /// for them) is judged as the caller judges it, at once: it would wait in vain, the
    /// whole waiting time, on every update and every monthly check.
    #[test]
    fn a_row_left_to_a_person_is_no_reason_to_wait() {
        let page = app_answering(&["302 Found"]);
        let api = app_answering(&["401 Unauthorized"]);
        let waiting = ["jellyfin:current_libraries: needs_setup".to_string()];
        let start = Instant::now();
        let judged = once_started(
            60,
            || Ok(report(page, api, 0)),
            |r| crate::maintenance::media_ready(r, Some(&waiting), None),
        );
        assert_eq!(judged.unwrap(), waiting);
        assert!(start.elapsed() < Duration::from_secs(5));
    }
}

/// Tests of the media checks' helpers, each told apart from what a changed condition
/// would do.
#[cfg(test)]
mod split_tests {
    use super::*;
    use std::io::Write;
    use std::net::TcpListener;

    /// A key goes out only in a header the app reads, and only when it is plain printable
    /// text: one bad part alone is enough to refuse it.
    #[test]
    fn a_key_is_sent_only_in_its_own_header_and_only_as_plain_text() {
        assert_eq!(auth_headers(None).unwrap(), "");
        assert_eq!(
            auth_headers(Some(("X-Api-Key", "abc123"))).unwrap(),
            "X-Api-Key: abc123\r\n"
        );
        let jellyfin = auth_headers(Some(("X-Emby-Token", "abc123"))).unwrap();
        assert!(
            jellyfin.starts_with("X-Emby-Token: abc123\r\nAuthorization: MediaBrowser "),
            "{jellyfin}"
        );
        assert!(jellyfin.ends_with("Token=\"abc123\"\r\n"), "{jellyfin}");
        // Jellyfin's sign-in: the client's header, without a token.
        let sign_in = auth_headers(Some((JELLYFIN_SIGN_IN, "x"))).unwrap();
        assert!(
            sign_in.starts_with("Authorization: MediaBrowser Client="),
            "{sign_in}"
        );
        assert!(!sign_in.contains("Token"), "{sign_in}");
        assert_eq!(
            auth_headers(Some(("X-ND-Authorization", "abc123"))).unwrap(),
            "X-ND-Authorization: Bearer abc123\r\n"
        );
        for (header, key) in [
            ("Cookie", "abc123"),
            ("X-Api-Key", ""),
            ("X-Api-Key", "a b"),
            ("X-Api-Key", "a\r\nHost: x"),
        ] {
            let refused = auth_headers(Some((header, key))).unwrap_err().to_string();
            assert!(
                refused.starts_with("NekoServer's saved key for this app is damaged"),
                "{header} {key:?}: {refused}"
            );
        }
    }

    /// An address that is not one path on the app itself is refused before anything is
    /// sent.
    #[test]
    fn only_a_plain_path_on_the_app_is_asked_for() {
        for endpoint in [
            "System/Info",
            "//elsewhere/x",
            "/a\r\nHost: elsewhere",
            "/a\n",
        ] {
            let refused = get("jellyfin", endpoint, None).unwrap_err().to_string();
            assert_eq!(
                refused, "NekoServer made a request this app can't answer",
                "{endpoint:?}"
            );
        }
    }

    /// The whole answer is read until the app closes, and where its headers end is found.
    #[test]
    fn the_whole_answer_is_read_with_the_end_of_its_headers() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let address = listener.local_addr().unwrap();
        let answer: &[u8] =
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{\"Id\":\"x\"}";
        let app = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            stream.write_all(&answer[..20]).unwrap();
            std::thread::sleep(Duration::from_millis(50));
            stream.write_all(&answer[20..]).unwrap();
        });
        let mut stream = TcpStream::connect(address).unwrap();
        let (bytes, header_end) = read_answer(&mut stream, Instant::now(), QUICK).unwrap();
        app.join().unwrap();
        assert_eq!(bytes, answer.to_vec());
        assert_eq!(header_end, Some(answer.len() - "{\"Id\":\"x\"}".len()));
    }

    /// What read_answer makes of an app that sends `answer` and closes.
    fn answered(answer: Vec<u8>) -> Result<(Vec<u8>, Option<usize>)> {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let address = listener.local_addr().unwrap();
        let app = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let _ = stream.write_all(&answer);
        });
        let mut stream = TcpStream::connect(address).unwrap();
        let read = read_answer(&mut stream, Instant::now(), QUICK);
        drop(stream);
        app.join().unwrap();
        read
    }

    /// An answer may be as large as LIMIT, and its headers as long as 32 KB; one byte
    /// more is refused.
    #[test]
    fn an_answer_up_to_its_limits_is_read_and_one_byte_more_is_refused() {
        let head = b"HTTP/1.1 200 OK\r\n\r\n".to_vec();
        let whole = |size: usize| [head.clone(), vec![b'x'; size - head.len()]].concat();
        assert_eq!(answered(whole(LIMIT)).unwrap().0.len(), LIMIT);
        let refused = answered(whole(LIMIT + 1)).unwrap_err().to_string();
        assert_eq!(refused, BAD_ANSWER);
        let (bytes, header_end) = answered(vec![b'h'; 32768]).unwrap();
        assert_eq!((bytes.len(), header_end), (32768, None));
        let refused = answered(vec![b'h'; 32769]).unwrap_err().to_string();
        assert_eq!(refused, BAD_ANSWER);
    }

    /// The library is the one of its kind at its folder (a trailing / is the same folder),
    /// with an ID; two at that folder, another kind or no ID is none.
    #[test]
    fn a_library_counts_only_when_it_is_the_one_of_its_kind_at_its_folder() {
        let library = |dir: &str, kind: &str, id: &str| json!({"Locations":[dir],"CollectionType":kind,"ItemId":id});
        let movies = library("/data/movies/", "movies", "m1");
        let shows = library("/data/tv", "tvshows", "t1");
        let both = [movies.clone(), shows.clone()];
        assert_eq!(
            library_id(&both, "/data/movies", "movies").as_deref(),
            Some("m1")
        );
        assert_eq!(
            library_id(&both, "/data/tv", "tvshows").as_deref(),
            Some("t1")
        );
        assert_eq!(library_id(&both, "/data/tv", "movies"), None);
        let twice = [movies.clone(), movies];
        assert_eq!(library_id(&twice, "/data/movies", "movies"), None);
        assert_eq!(library_id(&[shows], "/data/movies", "movies"), None);
        let no_id = [library("/data/movies", "movies", "")];
        assert_eq!(library_id(&no_id, "/data/movies", "movies"), None);
        let nowhere = [json!({"CollectionType":"movies","ItemId":"m1"})];
        assert_eq!(library_id(&nowhere, "/data/movies", "movies"), None);
    }

    /// A check's outcome in the readiness report's words.
    #[test]
    fn each_outcome_has_its_own_word() {
        assert_eq!(state_word(&Ok(true)), "pass");
        assert_eq!(state_word(&Ok(false)), "needs_setup");
        assert_eq!(state_word(&Err(Error::new("down"))), "fail");
    }
}
