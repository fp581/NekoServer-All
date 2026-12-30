//! The dashboard's web server: unprivileged and loopback only.
//!
//! It serves the page, the collector's latest snapshot (`/api/status`), live
//! hardware readings (`/api/live`) and the process list (`/api/processes`). Fan and
//! lighting changes and app controls (`/api/control`) are passed to the root control
//! service over its private socket; this server never writes to hardware, stops a
//! program or talks to Docker itself. Ask Neko (`/api/control/ask`, then `/api/ask/<id>`)
//! asks the AI assistant on 127.0.0.1 in the background (assist.rs), once the control
//! service has checked the PIN and made the question ready. Every request is first
//! shown to the door (owner.rs), and only the owner's get further. Anything
//! that goes wrong is answered with a short code and a plain sentence (see ERRORS),
//! which the page shows as is.
use crate::{
    assist,
    common::{self, Error, Result},
    live::Live,
    owner::{self, Door, Owner, Sender, Standing},
    words::{filled, sentences},
    Args,
};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, VecDeque},
    fs,
    io::{BufRead, BufReader, Read, Write},
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, TcpListener, TcpStream},
    os::unix::{io::AsRawFd, net::UnixStream},
    path::{Path, PathBuf},
    sync::{mpsc, Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
const CSP:&str="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; object-src 'none'";

/// Every error the dashboard server answers with. Short, stable codes: the page and
/// DASHBOARD.md explain each one (E01/E02/E12 are detected by the page itself).
pub const ERRORS: &[(&str, u16, &str)] = &[
    ("E10", 503, "Waiting for your server’s status"),
    ("E11", 503, "Couldn’t load the latest server status"),
    ("E20", 503, "Live hardware data is unavailable"),
    // Not "fan and light control" (its first job): the control service also unlocks the
    // PIN for app restarts, updates and Ask Neko, where that title made no sense.
    ("E21", 503, "Server controls are unavailable"),
    ("E40", 404, "Page not found"),
    ("E41", 403, "Use your dashboard address"),
    ("E42", 400, "This request is not supported"),
    ("E43", 403, "Enter your dashboard PIN"),
    ("E44", 403, "Incorrect PIN"),
    ("E45", 429, "Too many PIN attempts"),
    ("E46", 503, "Couldn’t save your change"),
    ("E47", 409, "Can’t complete this action right now"),
    ("E48", 403, "Can’t stop this process here"),
    ("E49", 403, "Only the owner can see this"),
];
/// The HTTP status for a coded answer from the control service.
fn status_of(code: &str) -> u16 {
    ERRORS
        .iter()
        .find(|e| e.0 == code)
        .map(|e| e.1)
        .unwrap_or(503)
}
fn error_entry(code: &str) -> (&'static str, u16, &'static str) {
    ERRORS
        .iter()
        .find(|e| e.0 == code)
        .copied()
        .unwrap_or(ERRORS[0])
}
/// The short sentence for a code (the same one the page and DASHBOARD.md show).
pub fn error_message(code: &str) -> &'static str {
    error_entry(code).2
}
fn error_body(code: &str) -> (u16, Vec<u8>) {
    let (code, status, message) = error_entry(code);
    (
        status,
        serde_json::to_vec(&json!({"error": code, "message": message})).unwrap(),
    )
}

/// Files the page is made of: (path, file, type).
const ASSETS: &[(&str, &str, &str)] = &[
    ("/", "index.html", "text/html; charset=utf-8"),
    ("/index.html", "index.html", "text/html; charset=utf-8"),
    ("/theme.css", "theme.css", "text/css; charset=utf-8"),
    ("/style.css", "style.css", "text/css; charset=utf-8"),
    // The Professional theme (DASHBOARD.md, "Themes"): its look, and its font (Atkinson
    // Hyperlegible Next, SIL Open Font License: ATKINSON-LICENSE.txt beside it).
    (
        "/professional.css",
        "professional.css",
        "text/css; charset=utf-8",
    ),
    (
        "/atkinson-latin.woff2",
        "atkinson-latin.woff2",
        "font/woff2",
    ),
    (
        "/atkinson-latin-ext.woff2",
        "atkinson-latin-ext.woff2",
        "font/woff2",
    ),
    ("/app.js", "app.js", "text/javascript; charset=utf-8"),
    ("/sw.js", "sw.js", "text/javascript; charset=utf-8"),
    ("/logo.svg", "logo.svg", "image/svg+xml"),
    (
        "/manifest.webmanifest",
        "manifest.webmanifest",
        "application/manifest+json",
    ),
    ("/icon-192.png", "icon-192.png", "image/png"),
    ("/icon-512.png", "icon-512.png", "image/png"),
    ("/apple-touch-icon.png", "apple-touch-icon.png", "image/png"),
];
/// The cat's pictures (DASHBOARD.md, "The cat"), named from shared.json's lists: a big
/// animation for each of Home's moods, a small one and a still for each page's. Only names
/// built from those lists are ever served: (file, type).
fn cat_file(path: &str) -> Option<(String, &'static str)> {
    let moods = |key: &str| {
        common::SHARED["cats"][key]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|mood| mood.as_str().map(str::to_string))
            .collect::<Vec<_>>()
    };
    let home = moods("home")
        .into_iter()
        .map(|m| (format!("cat-{m}.webp"), "image/webp"));
    let pages = moods("pages").into_iter().flat_map(|m| {
        [
            (format!("cat-{m}-small.webp"), "image/webp"),
            (format!("cat-{m}.png"), "image/png"),
        ]
    });
    let name = path.strip_prefix('/')?;
    home.chain(pages).find(|(file, _)| file == name)
}
#[cfg(test)]
fn asset_files() -> Vec<String> {
    let mut files = ASSETS.iter().map(|a| a.1.to_string()).collect::<Vec<_>>();
    files.dedup();
    for key in ["home", "pages"] {
        for mood in common::SHARED["cats"][key].as_array().unwrap() {
            let mood = mood.as_str().unwrap();
            for name in [
                format!("/cat-{mood}.webp"),
                format!("/cat-{mood}-small.webp"),
                format!("/cat-{mood}.png"),
            ] {
                if let Some((file, _)) = cat_file(&name) {
                    if !files.contains(&file) {
                        files.push(file);
                    }
                }
            }
        }
    }
    files
}

/// The standard reason phrase for each status the server answers with.
fn reason(code: u16) -> &'static str {
    match code {
        200 => "OK",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        413 => "Payload Too Large",
        429 => "Too Many Requests",
        409 => "Conflict",
        431 => "Request Header Fields Too Large",
        _ => "Service Unavailable",
    }
}
fn reply(stream: &mut TcpStream, code: u16, body: &[u8], mime: &str, head: bool) {
    let reason = reason(code);
    // Pages are checked with the server each time (no-cache); readings never stored.
    let cache = if mime.starts_with("application/json") {
        "no-store"
    } else {
        "no-cache"
    };
    // The server's own clock, so the page judges how old readings are by it rather than
    // by a phone whose clock may be off.
    let time = common::now();
    let header=format!("HTTP/1.1 {code} {reason}\r\nContent-Type: {mime}\r\nContent-Length: {}\r\nCache-Control: {cache}\r\nContent-Security-Policy: {CSP}\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nX-Server-Time: {time:.3}\r\nConnection: close\r\n\r\n",body.len());
    let _ = stream.write_all(header.as_bytes());
    if !head {
        let _ = stream.write_all(body);
    }
}
/// One of the page's files, with its fingerprint (ETag): the browser keeps a copy and asks
/// again only whether it changed, so the cats and the rest are not downloaded anew at every
/// visit. A copy it already has is answered "304 Not Modified".
fn reply_asset(stream: &mut TcpStream, body: &[u8], mime: &str, asked: &[&[u8]], head: bool) {
    let tag = format!("\"{}\"", &common::sha(body)[..32]);
    let fresh = asked.iter().any(|value| {
        value
            .split(|b| *b == b',')
            .any(|one| one.trim_ascii() == tag.as_bytes() || one.trim_ascii() == b"*")
    });
    let (code, reason) = if fresh {
        (304, "Not Modified")
    } else {
        (200, "OK")
    };
    let length = if fresh { 0 } else { body.len() };
    let header = format!(
        "HTTP/1.1 {code} {reason}\r\nContent-Type: {mime}\r\nContent-Length: {length}\r\nCache-Control: no-cache\r\nETag: {tag}\r\nContent-Security-Policy: {CSP}\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n\r\n"
    );
    let _ = stream.write_all(header.as_bytes());
    if !head && !fresh {
        let _ = stream.write_all(body);
    }
}
fn reply_error(stream: &mut TcpStream, code: &str, head: bool) {
    let (status, body) = error_body(code);
    reply(stream, status, &body, "application/json", head);
}
/// What anyone but the owner sees, whatever they open: who the page is for and what to do,
/// and nothing about this server (not even which program it runs).
/// NEIGHBOUR_LINE takes the place of its {more} for someone in the owner's own network.
const STRANGERS_PAGE: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>For the owner only</title>
</head>
<body>
<h1>Only the owner can see this page</h1>
<p>This device is not signed in to Tailscale as the owner, or that could not be checked just now.</p>
<p>Did someone share an app with you? Open the address they gave you for that app.</p>{more}
<p>Is this your own page? Sign this device in to Tailscale with the account you set the page up with. Then reload it.</p>
</body>
</html>
"#;
/// One more line for a person in the same Tailscale network as the owner: they know that
/// already, and the owner can add them.
const NEIGHBOUR_LINE: &str =
    "\n<p>Should you be able to see it? Ask the owner to add you under Settings.</p>";
fn strangers_page(neighbour: bool) -> String {
    let more = if neighbour { NEIGHBOUR_LINE } else { "" };
    filled(STRANGERS_PAGE, &[("more", &more)])
}
/// The one answer for everyone but the owner: STRANGERS_PAGE, or the coded refusal (E49) for
/// anything under /api/. It is the same whether what was asked for exists or not, and
/// nothing in its head comes from this server. No browser keeps a copy.
fn refuse_stranger(stream: &mut TcpStream, path: &str, head: bool, neighbour: bool) {
    let (mime, body) = if path.starts_with("/api/") {
        ("application/json", error_body("E49").1)
    } else {
        (
            "text/html; charset=utf-8",
            strangers_page(neighbour).into_bytes(),
        )
    };
    let header = format!(
        "HTTP/1.1 403 Forbidden\r\nContent-Type: {mime}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nContent-Security-Policy: {CSP}\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n\r\n",
        body.len()
    );
    let _ = stream.write_all(header.as_bytes());
    if !head {
        let _ = stream.write_all(&body);
    }
    end_unread(stream);
}
/// At most this much of a refused request is read and dropped after the answer, for at
/// most this long, by at most DRAINERS threads at once.
const UNREAD_BYTES: usize = 256 * 1024;
const UNREAD_TIME: Duration = Duration::from_secs(2);
const DRAINERS: usize = 8;
static DRAINING: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
/// A refusal answered before the request was read whole (a body over MAX_BODY: a long
/// log pasted into Ask Neko). Closed with part of the request unread, the connection would
/// be reset, and the reset throws away the part of the answer not sent yet: the page would
/// say "Can't reach the server" instead of the refusal. So the answer is ended first (all
/// of it is sent, then the end), and what the client still sends is read and dropped before
/// the connection is closed. That is done off the workers, by a thread of its own (at most
/// DRAINERS of them; with all busy it is closed at once): a client that sends a head and
/// then nothing must never keep a worker.
fn refuse_unread(stream: &mut TcpStream, code: &str, head: bool) {
    reply_error(stream, code, head);
    end_unread(stream);
}
/// The answer is out: its end is sent, and what is still coming in is dropped.
fn end_unread(stream: &TcpStream) {
    use std::sync::atomic::Ordering;
    let _ = stream.shutdown(std::net::Shutdown::Write);
    if DRAINING.fetch_add(1, Ordering::SeqCst) >= DRAINERS {
        DRAINING.fetch_sub(1, Ordering::SeqCst);
        return;
    }
    let started = stream.try_clone().ok().and_then(|copy| {
        thread::Builder::new()
            .spawn(move || {
                drain(copy);
                DRAINING.fetch_sub(1, Ordering::SeqCst);
            })
            .ok()
    });
    if started.is_none() {
        DRAINING.fetch_sub(1, Ordering::SeqCst);
    }
}
/// What the client still sends, read and dropped within UNREAD_BYTES and UNREAD_TIME.
fn drain(mut stream: TcpStream) {
    let until = Instant::now() + UNREAD_TIME;
    let mut left = UNREAD_BYTES;
    let mut chunk = [0u8; 4096];
    while left > 0 {
        let Some(wait) = until
            .checked_duration_since(Instant::now())
            .filter(|w| !w.is_zero())
        else {
            break;
        };
        let _ = stream.set_read_timeout(Some(wait));
        match stream.read(&mut chunk[..left.min(4096)]) {
            Ok(0) | Err(_) => break,
            Ok(n) => left -= n,
        }
    }
}
/// The dashboard's private Tailscale address (Tailscale Serve, never Funnel), as
/// `https://<public>:PUBLIC_PORT`. Tailscale proxies it to this loopback server.
pub const PUBLIC_PORT: u16 = 8448;
/// A machine name on Tailscale's own domain; anything else is refused.
fn valid_public(name: &str) -> bool {
    name.len() < 254
        && name.ends_with(".ts.net")
        && name.split('.').count() >= 3
        && name.split('.').all(|l| {
            !l.is_empty()
                && l.len() <= 63
                && l.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
}
/// Host and Origin values a request may carry: the loopback names, plus the private
/// Tailscale address when one is configured.
fn allowed(port: u16, public: Option<&str>) -> (Vec<String>, Vec<String>) {
    let mut hosts = vec![format!("127.0.0.1:{port}"), format!("localhost:{port}")];
    let mut origins: Vec<String> = hosts.iter().map(|h| format!("http://{h}")).collect();
    if let Some(name) = public {
        // Tailscale passes the browser's Host, with or without the port.
        hosts.push(format!("{name}:{PUBLIC_PORT}"));
        hosts.push(name.to_string());
        origins.push(format!("https://{name}:{PUBLIC_PORT}"));
    }
    (hosts, origins)
}

/// How long the web server waits for the control service's answer.
pub(crate) const CONTROL_WAIT: Duration = Duration::from_secs(15);
/// The wait for the family library, a Tailscale sign-in and the page's own state on the
/// Family Nest page: they ask Jellyfin, Navidrome, Seerr or the nest machine's Tailscale
/// one call after another (nest/library.rs lets a change take 120 s and waits up to 60 s
/// for the one before it; the machine's status may take 20 s while Docker is slow). A
/// shorter wait would say the control service is not running while the change goes on,
/// and the new member's one-time password would be lost. "Let NekoServer control this
/// fan" waits for another program to stop, and to start again when that didn't work.
pub(crate) const NEST_WAIT: Duration = Duration::from_secs(190);
/// The wait for the report for a helper: it takes up to report.rs TIME, and a drive that is
/// slow to answer a little more.
const REPORT_WAIT: Duration = Duration::from_secs(50);
fn wait_for(op: &str) -> Duration {
    if op == crate::control::REPORT {
        REPORT_WAIT
    } else if op.starts_with("nest_library")
        || matches!(
            op,
            "nest_machine_sign_in"
                | "nest_state"
                | "app_owners_change"
                | crate::control::TAKE_FAN_OVER
        )
    {
        NEST_WAIT
    } else {
        CONTROL_WAIT
    }
}
/// Largest request body accepted (fan curves and colours are small).
const MAX_BODY: usize = 4096;
/// The one request that carries a file: a VPN file given on the Downloads through a VPN
/// card. A provider's OpenVPN file holds its certificates and is often bigger than
/// MAX_BODY; the file itself may be at most shared.json's "max_file_bytes" (32 KB), sent
/// as JSON (its line ends written out) with the PIN and the login.
const VPN_FILE_PATH: &str = "/api/control/download-vpn";
const VPN_FILE_BODY: usize = 72 * 1024;
/// The largest body accepted for a request to `path`.
fn body_limit(path: &[u8]) -> usize {
    if path == VPN_FILE_PATH.as_bytes() {
        VPN_FILE_BODY
    } else {
        MAX_BODY
    }
}

/// Ask the control service (one JSON line each way).
pub(crate) fn ask_control(
    socket: &Path,
    request: &Value,
) -> std::result::Result<Value, &'static str> {
    let mut stream = UnixStream::connect(socket).map_err(|_| "E21")?;
    // Longer than the control service may take itself: a lighting change waits for the
    // lighting lock (up to about 6 s while OpenRGB does not answer) and then up to 3 s
    // more; a shorter wait would say "unavailable" though the change was saved.
    let _ = stream.set_read_timeout(Some(wait_for(request["op"].as_str().unwrap_or(""))));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    writeln!(stream, "{request}").map_err(|_| "E21")?;
    let mut line = String::new();
    BufReader::new(stream.take(4_000_000))
        .read_line(&mut line)
        .map_err(|_| "E21")?;
    serde_json::from_str::<Value>(&line)
        .ok()
        .filter(Value::is_object)
        .ok_or("E21")
}

/// The Drives page's fields (storage.rs checks each one).
const STORAGE_FIELDS: [&str; 19] = [
    "disk",
    "serial",
    "size_bytes",
    "how",
    "confirm",
    "drive",
    "kind",
    "to",
    "copy",
    "array",
    // The move window's tick for a move that backs a kind up on its own drive.
    "beside_ok",
    // "Stop using this drive" for a drive that is away and holds an old copy: the tick
    // that NekoServer then forgets that copy.
    "old_copy_ok",
    // "Erase and prepare" for a disk a mirror could take: the tick for an Extra drive.
    "extra_ok",
    // The page "Broken or missing drive": which drive is lost, the backups its files come back
    // from, and the ticks that it is lost for good, that the new one will not be encrypted, and
    // that a drive replaced earlier may be erased.
    "place",
    "uuid",
    "copies",
    "gone_ok",
    "plain_ok",
    "replaced_ok",
];
// The Media folders page's fields. "slot": the folder a remove names. "backup": the music
// backup's answer. "drive": the Extra drive a folder is made on. "when_full": a folder made
// as extra room, which takes new downloads once the drive they go to is full. A field left
// out here never reaches the control service, so the page's request fails or is misread.
// Never "full": that is the server's own switch, not the page's.
const MEDIA_FIELDS: [&str; 11] = [
    "change",
    "kind",
    "path",
    "how",
    "downloads",
    "target",
    "use",
    "slot",
    "backup",
    "drive",
    "when_full",
];
/// The Downloads through a VPN card's fields: "switch" (on or off), "file" (the VPN file's
/// text) and, for an OpenVPN file that asks for a login, "user" and "password".
const VPN_FIELDS: [&str; 4] = ["switch", "file", "user", "password"];
/// The Add apps page's fields: the item to add, and its tick ("option": finding and
/// downloading for Movies and shows or Music, Big Picture for Steam on your TV).
const ADD_FIELDS: [&str; 2] = ["item", "option"];
/// The Family Nest page's fields (nest/page.rs checks each one): the slot it makes or
/// changes, the invite it pairs with, what is backed up and when, a restore, the Recovery
/// Kit's USB key and passphrase, and the nest's tidy-up. A field left out here never
/// reaches the page from a real browser, even though the page's own tests (which call it
/// directly) pass; the test every_field_the_nest_page_reads_is_passed_on guards this.
const NEST_FIELDS: [&str; 39] = [
    "name",
    "quota_gb",
    "login",
    "household",
    "slot",
    "change",
    "confirm",
    "daily",
    "weekly",
    "monthly",
    "maintenance_time",
    "invite",
    "folders",
    "time",
    "limit_mbps",
    "snapshot",
    "target",
    "paths",
    // A restore of the whole restore point, which naming no folder never means.
    "everything",
    "drive",
    "passphrase",
    // "Bring back one file": the folder to look in (nest/page.rs browse).
    "path",
    // Which nest this home's request is for, or "new".
    "nest",
    // Where the owner keeps the Recovery Kit when not on a USB key (nest/page.rs kit_kept).
    "how",
    // The family library (nest/library.rs): a family member, their Tailscale login,
    // what they may see and how much they may stream and ask for; the owner's filter of
    // the titles, and the titles marked.
    "member",
    "email",
    "libraries",
    "way",
    "streams",
    "quality_mbps",
    "movies_week",
    "seasons_week",
    "search",
    "genre",
    "rating",
    "year_from",
    "year_to",
    "items",
    "mark",
];
/// Copies each of these fields that the page sent into the request.
fn copy_fields(request: &mut Value, body: &Value, keys: &[&str]) {
    for key in keys {
        if let Some(v) = body.get(key) {
            request[key] = v.clone();
        }
    }
}

/// The request the control service gets: only the fields it knows, plus who is asking.
/// `local` is decided here, never taken from the page.
pub fn control_request(op: &str, body: &Value, who: &Who, token: Option<&str>) -> Value {
    let mut request = json!({"op": op, "local": who.local});
    copy_fields(
        &mut request,
        body,
        &[
            "pin",
            "output",
            "setting",
            "device",
            "color",
            "brightness",
            "effect",
            "off",
            "app",
            "pid",
            "start",
            "sig",
            "tag",
            "question",
            "item",
            // Ask Neko's question before a follow-up, and its answer (assist::earlier).
            "before",
            "action",
            // The Backup cards page: the card's folder, its number, and the privacy tick.
            "mount",
            "number",
            "acknowledged",
        ],
    );
    // The answer to "Add them" for the recommended download sources, and the TMDB key
    // pasted on the Apps page, each for its own request only (control.rs checks them).
    // Left out here, both buttons would be refused ("Add them, or not?", "Which key?").
    for (wanted, key) in [
        ("app_recommended_sources", "answer"),
        ("app_streaming_key", "key"),
        ("app_release_channel", "channel"),
    ] {
        if op == wanted {
            copy_fields(&mut request, body, &[key]);
        }
    }
    // The Media folders page's fields, for its own requests only (media_folders.rs
    // checks each one).
    // The Downloads through a VPN card: the switch, a VPN file and its login, for its own
    // request only (control.rs checks each one).
    if op == "app_download_vpn" {
        copy_fields(&mut request, body, &VPN_FIELDS);
    }
    // "Old backups may go": the old backups' origins the Backups page showed.
    if op == "app_old_backups_go" {
        copy_fields(&mut request, body, &["origins"]);
    }
    if op == "app_add" || op == "app_remove" {
        copy_fields(&mut request, body, &ADD_FIELDS);
    }
    // "Who can see this dashboard": add, remove or only me, and whom.
    if op == "app_owners_change" {
        copy_fields(&mut request, body, &["change", "login"]);
    }
    // "Take these cards back": the set and the card numbers the page showed, which the
    // control service and the card job check against the cards plugged in (cards/tasks.rs).
    if op == "cards_take_back" {
        copy_fields(&mut request, body, &["set", "numbers"]);
    }
    // The fan cards: a group's id, name, outputs and removal, and the name given to an
    // output or a fan, each for its own request only (control.rs checks each one).
    if op == "fan_group" || op == crate::control::TAKE_FAN_OVER {
        copy_fields(&mut request, body, &["group", "name", "outputs", "delete"]);
    }
    if op == "fan_name" {
        copy_fields(&mut request, body, &["kind", "id", "name"]);
    }
    if op.starts_with("app_media_") {
        copy_fields(&mut request, body, &MEDIA_FIELDS);
    }
    if op.starts_with("nest_") {
        copy_fields(&mut request, body, &NEST_FIELDS);
    }
    if crate::storage::is_op(op) {
        copy_fields(&mut request, body, &STORAGE_FIELDS);
    }
    if crate::bays::is_op(op) {
        copy_fields(&mut request, body, &crate::bays::FIELDS);
    }
    if op == crate::restore::START {
        copy_fields(&mut request, body, &crate::restore::FIELDS);
    }
    if let Some(t) = token {
        request["token"] = json!(t);
    }
    if let Some(source) = &who.source {
        request["source"] = json!(source);
    }
    request
}

/// Who is asking, as owner.rs found it from the connection and from Tailscale, never from
/// the page.
#[derive(Default)]
pub struct Who {
    /// The server itself.
    pub local: bool,
    /// Another device: `ip:<its Tailscale address>`. The server itself: `account:<number>`,
    /// the account of the program that connected. Wrong PINs are counted per source, so
    /// one device can't lock out the others.
    pub source: Option<String>,
}

/// The kernel's lists of TCP connections; each line names the account that owns it.
pub const CONNECTION_TABLES: [&str; 2] = ["/proc/net/tcp", "/proc/net/tcp6"];
/// An address as the connection tables write it: "0100007F:1F90" (IPv4) or 32 hex
/// digits and a port (IPv6). Each group of 8 digits is 4 bytes in this computer's order.
fn table_address(field: &str) -> Option<SocketAddr> {
    let (host, port) = field.split_once(':')?;
    let port = u16::from_str_radix(port, 16).ok()?;
    let word = |i: usize| -> Option<[u8; 4]> {
        let digits = host.get(i * 8..i * 8 + 8)?;
        Some(u32::from_str_radix(digits, 16).ok()?.to_ne_bytes())
    };
    let ip = match host.len() {
        8 => IpAddr::V4(Ipv4Addr::from(word(0)?)),
        32 => {
            let mut bytes = [0u8; 16];
            for i in 0..4 {
                bytes[i * 4..i * 4 + 4].copy_from_slice(&word(i)?);
            }
            IpAddr::V6(Ipv6Addr::from(bytes))
        }
        _ => return None,
    };
    Some(SocketAddr::new(plain(ip), port))
}
/// An IPv4 address written the IPv6 way (::ffff:127.0.0.1) as plain IPv4.
fn plain(ip: IpAddr) -> IpAddr {
    match ip {
        IpAddr::V6(v6) => v6.to_ipv4_mapped().map_or(ip, IpAddr::V4),
        v4 => v4,
    }
}
/// The account that owns the other end of a connection made on this computer: the
/// `uid` column of the client's own socket (its address is `client`, connected to
/// `server`) in the connection tables. None when it is not listed. Only a connection that
/// is still open (state 01) has a true owner: one its program closed at once is listed
/// as root's while it closes, which would make a program of any account look like
/// Tailscale. A closing one answers UNTRUSTED.
pub fn peer_uid(tables: &[String], client: SocketAddr, server: SocketAddr) -> Option<u32> {
    let (client, server) = (
        SocketAddr::new(plain(client.ip()), client.port()),
        SocketAddr::new(plain(server.ip()), server.port()),
    );
    tables
        .iter()
        .flat_map(|t| t.lines().skip(1))
        .find_map(|line| {
            let fields = line.split_whitespace().collect::<Vec<_>>();
            let (local, remote) = (
                table_address(fields.get(1)?)?,
                table_address(fields.get(2)?)?,
            );
            if local != client || remote != server {
                return None;
            }
            match *fields.get(3)? {
                "01" => fields.get(7)?.parse().ok(),
                _ => Some(UNTRUSTED),
            }
        })
}
/// The owner said of a connection that is closing: never root, never anyone.
pub const UNTRUSTED: u32 = u32::MAX;
/// The account of the program at the other end of a connection made on this computer
/// (its connection table's owner column), or None when it can't be told.
pub(crate) fn connection_owner(tables: &[impl AsRef<Path>], stream: &TcpStream) -> Option<u32> {
    let tables = tables
        .iter()
        .filter_map(|t| fs::read_to_string(t).ok())
        .collect::<Vec<_>>();
    match (stream.peer_addr(), stream.local_addr()) {
        (Ok(client), Ok(here)) => peer_uid(&tables, client, here),
        _ => None,
    }
}
/// Requests answered at once, and connections that may wait for a worker.
const WORKERS: usize = 16;
const QUEUE: usize = 128;
struct Server {
    assets: PathBuf,
    status: PathBuf,
    control: PathBuf,
    port: u16,
    public: Option<String>,
    live: Mutex<Live>,
    /// Tells the owner from everyone else.
    door: Door,
    /// Where each person's choice of theme is kept (preferences.rs); None: nowhere.
    prefs: Option<PathBuf>,
}

impl Server {
    /// The collector's snapshot, checked to be one.
    fn snapshot(&self) -> std::result::Result<(Vec<u8>, Value), &'static str> {
        let bytes = match common::bytes(&self.status, 2_000_000) {
            Ok(b) => b,
            Err(_) if !self.status.exists() => return Err("E10"),
            Err(_) => return Err("E11"),
        };
        match serde_json::from_slice::<Value>(&bytes) {
            Ok(v) if v.is_object() && v["format"] == "neko-dashboard-v1" => Ok((bytes, v)),
            _ => Err("E11"),
        }
    }

    /// Live readings, with NVIDIA figures from the collector (only root can ask the
    /// NVIDIA driver) matched to their card.
    fn live(&self) -> std::result::Result<Vec<u8>, &'static str> {
        let mut value = self.live.lock().map_err(|_| "E20")?.sample();
        if let Ok((_, status)) = self.snapshot() {
            merge_nvidia(&mut value, &status, common::now());
        }
        serde_json::to_vec(&value).map_err(|_| "E20")
    }

    fn processes(&self) -> std::result::Result<Vec<u8>, &'static str> {
        let apps = self
            .snapshot()
            .map(|(_, v)| containers(&v))
            .unwrap_or_default();
        let value = self.live.lock().map_err(|_| "E20")?.processes(&apps);
        serde_json::to_vec(&value).map_err(|_| "E20")
    }
}

/// Each container (first 12 characters of its ID) with its app and Compose service,
/// from the collector's snapshot.
fn containers(status: &Value) -> HashMap<String, (String, String)> {
    let services = &status["container_services"];
    status["containers"]
        .as_object()
        .map(|m| {
            m.iter()
                .filter_map(|(id, app)| {
                    let service = services[id].as_str().unwrap_or("");
                    Some((id.clone(), (app.as_str()?.to_string(), service.to_string())))
                })
                .collect()
        })
        .unwrap_or_default()
}

/// NVIDIA figures come from the collector's snapshot, so they are as old as it is.
/// Each card gets the time they were measured; once the snapshot is late (two
/// collection intervals plus 30 s, the page's and acceptance's rule) the load and
/// memory figures are left out instead of being shown under a "Live" badge.
fn merge_nvidia(value: &mut Value, status: &Value, now: f64) {
    let at = status["generated_at"].as_f64().filter(|t| t.is_finite());
    let interval = status["collect_interval"]
        .as_u64()
        .filter(|s| (30..=300).contains(s))
        .unwrap_or(60) as f64;
    let current = at.is_some_and(|t| now - t <= 2.0 * interval + 30.0 && t <= now + 60.0);
    for extra in status["gpu_telemetry"].as_array().into_iter().flatten() {
        let bus = extra["bus"].as_str().unwrap_or("").to_lowercase();
        for gpu in value["gpus"].as_array_mut().into_iter().flatten() {
            let id = gpu["id"].as_str().unwrap_or("").to_lowercase();
            if bus.len() < 12 || id.len() < 12 || bus[bus.len() - 12..] != id[id.len() - 12..] {
                continue;
            }
            if !extra["name"].is_null() {
                gpu["name"] = extra["name"].clone();
            }
            if current {
                for key in ["percent", "memory_used", "memory_total"] {
                    if !extra[key].is_null() {
                        gpu[key] = extra[key].clone();
                    }
                }
                gpu["sampled_at"] = json!(at);
                gpu["source"] = json!("NVIDIA driver (every minute)");
            } else {
                gpu["source"] =
                    json!("NVIDIA readings are out of date: the program that reads them stopped");
            }
        }
    }
}
/// How long a request may take, counted from when it was accepted: one that waited in the
/// queue is given only what is left, so a few hundred slow queued connections cannot each
/// get a full 3 s once a worker takes them and keep every worker busy.
const REQUEST_TIME: Duration = Duration::from_secs(3);
/// The longest request head taken (answered 431 above it).
const HEAD_LIMIT: usize = 16384;
/// The request's head (up to its blank line), going on from `buf` (what came in already),
/// read until `start` + REQUEST_TIME; None when it didn't come in time, the connection
/// closed, or it was too long (answered 431).
fn read_head(stream: &mut TcpStream, start: Instant, mut buf: Vec<u8>) -> Option<Vec<u8>> {
    loop {
        if buf.windows(4).any(|b| b == b"\r\n\r\n") {
            return Some(buf);
        }
        if buf.len() >= HEAD_LIMIT {
            reply(stream, 431, b"", "application/json", false);
            return None;
        }
        if start.elapsed() > REQUEST_TIME {
            return None;
        }
        let mut chunk = [0u8; 2048];
        let capacity = chunk.len().min(HEAD_LIMIT - buf.len());
        match stream.read(&mut chunk[..capacity]) {
            Ok(0) | Err(_) => return None,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
        }
    }
}
/// The body's length from Content-Length: none or 0, or for a POST up to `limit`
/// (body_limit: MAX_BODY, more only for the VPN file).
fn body_length(given: &[&[u8]], post: bool, limit: usize) -> Option<usize> {
    let length = match given {
        [] => Some(0),
        [v] => std::str::from_utf8(v)
            .ok()
            .and_then(|v| v.parse::<usize>().ok()),
        _ => None,
    };
    length.filter(|n| *n == 0 || (post && *n <= limit))
}
/// The rest of a body of `length` bytes after what came with the head, read until
/// `start` + REQUEST_TIME.
fn read_body(stream: &mut TcpStream, mut body: Vec<u8>, length: usize, start: Instant) -> Vec<u8> {
    while body.len() < length && start.elapsed() < REQUEST_TIME {
        let mut chunk = [0u8; 2048];
        match stream.read(&mut chunk[..(length - body.len()).min(2048)]) {
            Ok(0) | Err(_) => break,
            Ok(n) => body.extend_from_slice(&chunk[..n]),
        }
    }
    body
}
/// The request names the dashboard's own address and comes from its page: one Host the
/// dashboard answers to, an Origin (at most one) of its own, never cross-site, and for a
/// change (POST) the page itself (browsers always send Origin with POST), so another site
/// cannot press the buttons. `known`: the hosts and origins it answers to. `navigation`:
/// opening the page itself (a GET of a page, not of /api/), which may come from a link
/// anywhere: the QR code on the phone setup page, a link in a chat (Chrome opened from
/// another app says "cross-site", which must not make the dashboard refuse its own
/// address). Its readings and buttons stay refused from another site.
fn from_the_page(
    hosts: &[&[u8]],
    origin: &[&[u8]],
    fetch: &[&[u8]],
    post: bool,
    navigation: bool,
    known: (&[String], &[String]),
) -> bool {
    let (allowed_hosts, origins) = known;
    hosts.len() == 1
        && allowed_hosts.iter().any(|h| h.as_bytes() == hosts[0])
        && origin.len() <= 1
        && origin
            .first()
            .is_none_or(|v| origins.iter().any(|o| o.as_bytes() == *v))
        && (navigation || !fetch.iter().any(|v| *v == b"cross-site"))
        && !(post && (origin.len() != 1 || fetch.iter().any(|v| *v != b"same-origin")))
}
/// A page load (Sec-Fetch-Mode: navigate) of a page, never of the readings or buttons
/// under /api/, and never a change (POST). Its Sec-Fetch-Dest is not asked: once the
/// dashboard's service worker (sw.js) is installed, it passes the page load on itself and
/// the browser says "empty" instead of "document" (asking for "document" would refuse a
/// second visit from a link with E41). A page's script can't send "navigate" (fetch()
/// refuses it), and frame-ancestors 'none' keeps another site from showing the page in a
/// frame.
fn page_navigation(method: &str, path: &str, mode: &[&[u8]]) -> bool {
    method == "GET" && !path.starts_with("/api/") && mode == [b"navigate"]
}
/// A header a proxy adds to what it passes on. No browser on this computer sends one.
fn from_a_proxy(name: &str) -> bool {
    let name = name.to_ascii_lowercase();
    name == "forwarded" || name.starts_with("x-forwarded-") || name.starts_with("tailscale-")
}
/// The values of each header called `key`.
fn header_values<'a>(req: &httparse::Request<'_, 'a>, key: &str) -> Vec<&'a [u8]> {
    req.headers
        .iter()
        .filter(|h| h.name.eq_ignore_ascii_case(key))
        .map(|h| h.value)
        .collect()
}
/// One request, on a worker. `first`: what of it the gatherer read already (all of it,
/// normally).
fn handle(mut stream: TcpStream, server: &Server, accepted: Instant, first: Vec<u8>) {
    if accepted.elapsed() >= REQUEST_TIME {
        return; // waited out its time in the queue: closed unanswered
    }
    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(4)));
    if !stream
        .peer_addr()
        .map(|p| p.ip().is_loopback())
        .unwrap_or(false)
    {
        return;
    }
    let start = accepted;
    let Some(buf) = read_head(&mut stream, start, first) else {
        return;
    };
    let mut headers = [httparse::EMPTY_HEADER; 64];
    let mut req = httparse::Request::new(&mut headers);
    let body_start = match req.parse(&buf) {
        Ok(httparse::Status::Complete(n)) => n,
        _ => {
            // Who sent a request that cannot be read is not known either.
            refuse_stranger(&mut stream, "", false, false);
            return;
        }
    };
    let head = req.method == Some("HEAD");
    let sender = Sender {
        forwarded: req.headers.iter().any(|h| from_a_proxy(h.name)),
        host: header_values(&req, "host").first().copied(),
        forwarded_for: &header_values(&req, "x-forwarded-for"),
    };
    // Before anything else about the request: what is asked for never shows in the refusal.
    let asked = req.path.unwrap_or("");
    match server.door.standing(&stream, &sender) {
        Standing::Owner(owner) => {
            answer_owner(&mut stream, server, &req, &buf[body_start..], start, &owner);
        }
        Standing::Stranger => refuse_stranger(&mut stream, asked, head, false),
        Standing::Neighbour => refuse_stranger(&mut stream, asked, head, true),
        Standing::WrongAddress => refuse_unread(&mut stream, "E41", head),
    }
}

/// The owner's request, answered. `body`: what of its body came in already. It takes the
/// `Owner` that only owner.rs can make, so nothing is answered without that check.
fn answer_owner(
    stream: &mut TcpStream,
    server: &Server,
    req: &httparse::Request,
    body: &[u8],
    start: Instant,
    owner: &Owner,
) {
    let method = req.method.unwrap_or("");
    let head = method == "HEAD";
    let post = method == "POST";
    if method != "GET" && !head && !post {
        reply_error(stream, "E42", false);
        return;
    }
    let (allowed_hosts, origins) = allowed(server.port, server.public.as_deref());
    let values = |key: &str| header_values(req, key);
    let hosts = values("host");
    let origin = values("origin");
    let fetch = values("sec-fetch-site");
    let cl = values("content-length");
    let wanted = req.path.unwrap_or("").split('?').next().unwrap_or("");
    let navigation = page_navigation(method, wanted, &values("sec-fetch-mode"));
    if !from_the_page(
        &hosts,
        &origin,
        &fetch,
        post,
        navigation,
        (&allowed_hosts, &origins),
    ) {
        reply_error(stream, "E41", head);
        return;
    }
    let Some(length) = body_length(&cl, post, body_limit(wanted.as_bytes())) else {
        refuse_unread(stream, "E42", head);
        return;
    };
    if !values("transfer-encoding").is_empty() {
        refuse_unread(stream, "E42", head);
        return;
    }
    let path = req.path.unwrap_or("").split('?').next().unwrap_or("");
    if let Err(code) = listed(post, path) {
        reply_error(stream, code, head);
        return;
    }
    let who = owner.who();
    let token = values("x-neko-token")
        .first()
        .and_then(|v| std::str::from_utf8(v).ok())
        .map(str::to_string);
    if let (Some(id), false) = (path.strip_prefix("/api/ask/"), post) {
        let owner = ask_owner(who.local, token.as_deref());
        return answer_so_far(stream, id, &owner, head);
    }
    if path == "/api/control" || path.starts_with("/api/control/") {
        let body = read_body(stream, body.to_vec(), length, start);
        if path == "/api/control/ask" && post {
            let body = &body[..body.len().min(length)];
            ask(server, stream, body, length, who, token.as_deref());
            return;
        }
        let result = control(
            server,
            path,
            post,
            &body[..body.len().min(length)],
            who,
            token.as_deref(),
            length,
        );
        return answered(stream, result, head);
    }
    if path == "/api/preferences" {
        // Each person's theme (the Themes page), kept for who Tailscale says is asking, or
        // for the server's own browser.
        let body = read_body(stream, body.to_vec(), length, start);
        let result = crate::preferences::answer(
            server.prefs.as_deref(),
            owner.login(),
            who.local,
            post,
            &body[..body.len().min(length)],
        );
        return answered(stream, result, head);
    }
    #[cfg(feature = "test-fixtures")]
    if path == "/__fixture_metrics" {
        let mut metrics = json!({"fixture":true});
        if let Ok(status) = fs::read_to_string("/proc/self/status") {
            for (key, label) in [("VmRSS:", "rss_kib"), ("Threads:", "threads")] {
                metrics[label] = json!(status
                    .lines()
                    .find(|line| line.starts_with(key))
                    .and_then(|line| line.split_whitespace().nth(1))
                    .and_then(|v| v.parse::<u64>().ok()));
            }
        }
        reply(
            stream,
            200,
            &serde_json::to_vec(&metrics).unwrap(),
            "application/json",
            head,
        );
        return;
    }
    let result = match path {
        "/api/status" => server.snapshot().map(|(b, _)| b),
        "/api/live" => server.live(),
        "/api/processes" => server.processes(),
        _ => match ASSETS
            .iter()
            .find(|a| a.0 == path)
            .map(|a| (a.1.to_string(), a.2))
            .or_else(|| cat_file(path))
        {
            Some((file, mime)) => match common::bytes(&server.assets.join(&file), 2_000_000) {
                Ok(b) => {
                    reply_asset(stream, &b, mime, &values("if-none-match"), head);
                    return;
                }
                Err(_) => Err("E40"),
            },
            None => Err("E40"),
        },
    };
    answered(stream, result.map(|b| (200, b)), head)
}

/// Every operation the page may ask the control service for: POST `/api/control/<name>`,
/// and the operation's name there. Whether it needs the PIN is decided by the control
/// service; the test every_route_needs_the_pin_unless_it_is_listed_as_open calls each one.
const CONTROL_OPS: &[(&str, &str)] = &[
    ("unlock", "unlock"),
    ("fan", "fan"),
    ("light", "light"),
    ("detect", "detect"),
    ("detect-cancel", "detect_cancel"),
    ("fan-group", "fan_group"),
    ("fan-name", "fan_name"),
    ("fan-take-over", crate::control::TAKE_FAN_OVER),
    ("app-restart", "app_restart"),
    ("update-now", "app_update_now"),
    ("update-run", "app_update_run"),
    ("update-not-now", "app_update_not_now"),
    ("update-check", "app_update_check"),
    ("upgrade-nekoserver", "app_upgrade_nekoserver"),
    ("update-sources", "app_recommended_sources"),
    ("release-channel", "app_release_channel"),
    ("app-streaming-key", "app_streaming_key"),
    ("download-vpn", "app_download_vpn"),
    ("old-backups-go", "app_old_backups_go"),
    ("app-add", "app_add"),
    ("app-remove", "app_remove"),
    // "Who can see this dashboard" in Settings (owners.rs).
    ("owners-state", "app_owners_state"),
    ("owners-change", "app_owners_change"),
    ("desktop-close", "desktop_close"),
    ("desktop-force", "desktop_force"),
    ("ask", "app_ask"),
    ("assist-check", "app_assist_check"),
    ("assist-run", "app_assist_run"),
    ("diagnostic-report", crate::control::REPORT),
    ("media-state", "app_media_state"),
    ("media-change", "app_media_change"),
    ("media-browse", "app_media_browse"),
    ("storage-state", "app_storage_state"),
    ("storage-look", "app_storage_look"),
    ("drive-use", "app_drive_use"),
    ("drive-release", "app_drive_release"),
    ("data-move", "app_data_move"),
    ("data-move-back", "app_data_move_back"),
    ("data-delete-old", "app_data_delete_old"),
    ("mirror-add", "app_mirror_add"),
    ("drive-replace-lost", "app_drive_replace_lost"),
    ("lost-files-restore", "app_lost_files_restore"),
    ("cloud-without-files", "app_cloud_without_files"),
    ("data-retry", "app_data_retry"),
    ("data-give-up", "app_data_give_up"),
    // The light of a drive bay (bays.rs).
    ("drive-blink", "app_drive_blink"),
    ("drive-blink-stop", "app_drive_blink_stop"),
    ("drive-blink-seen", "app_drive_blink_seen"),
    // The Restore page (restore.rs): what is there now, and one job.
    ("restore-state", crate::restore::STATE),
    ("restore-start", crate::restore::START),
    ("cards-list", "cards_list"),
    ("cards-enrol", "cards_enrol"),
    ("cards-write", "cards_write"),
    ("cards-take-back", "cards_take_back"),
    ("cards-check", "cards_check"),
    // The Family Nest page (nest/page.rs).
    ("nest-state", "nest_state"),
    ("nest-slot-create", "nest_slot_create"),
    ("nest-slot-change", "nest_slot_change"),
    ("nest-invite", "nest_invite"),
    ("nest-retention", "nest_retention"),
    ("nest-host-settings", "nest_host_settings"),
    ("nest-preview", "nest_preview"),
    ("nest-maintain", "nest_maintain"),
    ("nest-pair", "nest_pair"),
    ("nest-settings", "nest_settings"),
    ("nest-backup", "nest_backup"),
    ("nest-check", "nest_check"),
    ("nest-snapshots", "nest_snapshots"),
    ("nest-restore", "nest_restore"),
    ("nest-kit-drives", "nest_kit_drives"),
    ("nest-kit-save", "nest_kit_save"),
    ("nest-kit-text", "nest_kit_text"),
    ("nest-machine-sign-in", "nest_machine_sign_in"),
    ("nest-browse", "nest_browse"),
    ("nest-forget", "nest_forget"),
    ("nest-start-new-backups", "nest_start_new_backups"),
    ("nest-kit-kept", "nest_kit_kept"),
    // The family library (nest/library.rs).
    ("nest-library", "nest_library"),
    ("nest-library-sign-in", "nest_library_sign_in"),
    ("nest-library-add", "nest_library_add"),
    ("nest-library-change", "nest_library_change"),
    ("nest-library-remove", "nest_library_remove"),
    ("nest-library-find", "nest_library_find"),
    ("nest-library-mark", "nest_library_mark"),
];
/// Every other route besides the page's files and the cats (ASSETS, cat_file):
/// (method, path); a path ending in "/" is followed by an id. HEAD is answered as GET.
const ROUTES: &[(&str, &str)] = &[
    ("GET", "/api/status"),
    ("GET", "/api/live"),
    ("GET", "/api/processes"),
    ("GET", "/api/control"),
    ("GET", "/api/preferences"),
    ("POST", "/api/preferences"),
    ("GET", "/api/ask/"),
];
/// The development fixture's measurements (test-fixtures builds only, never installed).
#[cfg(feature = "test-fixtures")]
const FIXTURE_ROUTES: &[(&str, &str)] = &[("GET", "/__fixture_metrics")];
#[cfg(not(feature = "test-fixtures"))]
const FIXTURE_ROUTES: &[(&str, &str)] = &[];
/// A request for a route in one of the lists above, or else its refusal: nothing outside
/// them is ever handled, so a new route must be listed, and the route test then calls it
/// without the PIN.
fn listed(post: bool, path: &str) -> std::result::Result<(), &'static str> {
    let method = if post { "POST" } else { "GET" };
    let route = ROUTES.iter().chain(FIXTURE_ROUTES).any(|&(m, p)| {
        m == method
            && (p == path || (p.ends_with('/') && path.len() > p.len() && path.starts_with(p)))
    });
    let page = !post && (ASSETS.iter().any(|a| a.0 == path) || cat_file(path).is_some());
    let op = post
        && path
            .strip_prefix("/api/control/")
            .is_some_and(|name| CONTROL_OPS.iter().any(|o| o.0 == name));
    let control = path == "/api/control" || path.starts_with("/api/control/");
    match (route || page || op, post) {
        (true, _) => Ok(()),
        (false, true) if control => Err("E40"),
        (false, false) if control => Err("E42"),
        (false, true) => Err("E42"),
        (false, false) => Err("E40"),
    }
}

/// `/api/control` (GET: what can be controlled) and `/api/control/<op>` (POST).
fn control(
    server: &Server,
    path: &str,
    post: bool,
    body: &[u8],
    who: &Who,
    token: Option<&str>,
    length: usize,
) -> std::result::Result<(u16, Vec<u8>), &'static str> {
    let op = match (path, post) {
        ("/api/control", false) => "status",
        (p, true) => CONTROL_OPS
            .iter()
            .find(|o| p.strip_prefix("/api/control/") == Some(o.0))
            .map(|o| o.1)
            .ok_or("E40")?,
        _ => return Err("E42"),
    };
    let body = match body.len() {
        0 if length == 0 => json!({}),
        n if n == length => serde_json::from_slice::<Value>(body)
            .ok()
            .filter(Value::is_object)
            .ok_or("E42")?,
        _ => return Err("E42"),
    };
    let answer = ask_control(&server.control, &control_request(op, &body, who, token))?;
    let status = match answer["error"].as_str() {
        Some(code) => status_of(code),
        None => 200,
    };
    serde_json::to_vec(&answer)
        .map(|b| (status, b))
        .map_err(|_| "E21")
}

/// A JSON answer (its status and body), or an error by its code.
fn answered(
    stream: &mut TcpStream,
    result: std::result::Result<(u16, Vec<u8>), &'static str>,
    head: bool,
) {
    match result {
        Ok((status, b)) => reply(stream, status, &b, "application/json", head),
        Err(code) => reply_error(stream, code, head),
    }
}

/// Ask Neko's answer so far (GET /api/ask/<id>), for the one who asked: a short request,
/// whatever the model is doing.
fn answer_so_far(stream: &mut TcpStream, id: &str, owner: &str, head: bool) {
    match assist::progress(id, owner) {
        Some(v) => reply(
            stream,
            200,
            v.to_string().as_bytes(),
            "application/json",
            head,
        ),
        None => reply_error(stream, "E40", head),
    }
}

/// Who may read an ask's answer: the PIN session that asked, or the server itself; ""
/// (no one) for another device without a session.
fn ask_owner(local: bool, token: Option<&str>) -> String {
    match token {
        Some(t) => format!("token:{t}"),
        None if local => "local".into(),
        None => String::new(),
    }
}

/// Ask Neko: the control service checks the PIN and makes the question ready (the
/// readings and logs with their secrets taken out); the answer is then asked for in the
/// background (assist::begin) and the page gets only an id to poll (/api/ask/<id>).
/// One question at a time.
fn ask(
    server: &Server,
    stream: &mut TcpStream,
    body: &[u8],
    length: usize,
    who: &Who,
    token: Option<&str>,
) {
    // A device that has not unlocked does not take the one turn: if the turn were taken
    // before the PIN is checked, one posting without the PIN again and again would hold it
    // while each check runs, and real questions would get "Neko is still answering".
    let unlocked = matches!(token, Some(t) if !t.is_empty());
    if !who.local && !unlocked {
        let locked =
            json!({"ok": false, "error": "E43", "message": "Enter your dashboard PIN to ask Neko"});
        return reply(
            stream,
            status_of("E43"),
            locked.to_string().as_bytes(),
            "application/json",
            false,
        );
    }
    let Some(turn) = assist::Turn::take() else {
        let busy = json!({"ok": false, "error": "E47", "message": assist::busy()});
        return reply(
            stream,
            status_of("E47"),
            busy.to_string().as_bytes(),
            "application/json",
            false,
        );
    };
    let ready = match control(server, "/api/control/ask", true, body, who, token, length) {
        Ok((200, b)) => serde_json::from_slice::<Value>(&b).unwrap_or_default(),
        Ok((status, b)) => return reply(stream, status, &b, "application/json", false),
        Err(code) => return reply_error(stream, code, false),
    };
    let owner = ask_owner(who.local, token);
    let model = ready["model"].as_str().unwrap_or("").to_string();
    let repairs: Vec<(String, String)> = ready["repairs"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|id| id.as_str().map(|id| (id.to_string(), String::new())))
        .collect();
    if owner.is_empty() {
        return reply_error(stream, "E43", false);
    }
    let answer = match assist::begin(
        turn,
        owner,
        assist::OLLAMA.into(),
        model.clone(),
        ready["threads"].as_u64().unwrap_or(1),
        ready["messages"].clone(),
        repairs,
        assist::LIMITS,
    ) {
        Ok(id) => {
            json!({"ok": true, "id": id, "model": model, "excerpt": ready["excerpt"], "question": ready["question"]})
        }
        Err(why) => {
            json!({"ok": false, "error": "E21", "message": sentences([assist::NOT_AVAILABLE, &why])})
        }
    };
    reply(
        stream,
        200,
        answer.to_string().as_bytes(),
        "application/json",
        false,
    );
}

/// The dashboard's socket: the one systemd opened for it at the start of the computer
/// (nekoserver-dashboard.socket, handed over as fd 3), so no other program can take the
/// port first and collect the PIN the phones type in. Started by hand (no socket handed
/// over), it binds the port itself.
fn listener(port: u16) -> Result<TcpListener> {
    use std::os::unix::io::FromRawFd;
    let ours = std::env::var("LISTEN_PID")
        .ok()
        .and_then(|p| p.parse::<u32>().ok())
        == Some(std::process::id());
    let count = std::env::var("LISTEN_FDS")
        .ok()
        .and_then(|n| n.parse::<u32>().ok())
        .unwrap_or(0);
    if !ours || count == 0 {
        return Ok(TcpListener::bind(("127.0.0.1", port))?);
    }
    // SAFETY: systemd hands the listening socket over as fd 3 (SD_LISTEN_FDS_START).
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let handed = unsafe { TcpListener::from_raw_fd(3) };
    let address = handed.local_addr()?;
    if address.port() != port || !address.ip().is_loopback() {
        return Err(Error::new(&format!(
            "The dashboard's socket is {address}, not 127.0.0.1:{port}: run setup again"
        )));
    }
    Ok(handed)
}
pub fn run(a: &Args) -> Result<()> {
    if common::root() && !cfg!(feature = "test-fixtures") {
        return Err(Error::new("The dashboard's web server doesn't run as the administrator. Run setup again: sudo bash install.sh"));
    }
    let assets = common::safe(&a.path("assets")?)?;
    if !fs::metadata(&assets)?.is_dir() {
        return Err(Error::new("The folder with the dashboard's pages is missing. Run setup again: sudo bash install.sh"));
    }
    let status = common::safe(Path::new(
        &a.value("status", "/run/nekoserver-dashboard/status.json"),
    ))?;
    let n = a.number("port", 8787)?;
    if !(1024..=65535).contains(&n) {
        return Err(Error::new("The dashboard's port must be 1024 or higher"));
    }
    let port = n as u16;
    let public = match a.value("public-host", "").as_str() {
        "" => None,
        name if valid_public(name) => Some(name.to_string()),
        _ => return Err(Error::new(
            "The dashboard's Tailscale name is not valid. Run setup again: sudo bash install.sh",
        )),
    };
    let listener = listener(port)?;
    let control = PathBuf::from(a.value("control", crate::control::SOCKET));
    let server = Arc::new(Server {
        assets,
        status,
        control: control.clone(),
        port,
        public,
        live: Mutex::new(Live::default()),
        door: Door::new(
            CONNECTION_TABLES.iter().map(PathBuf::from).collect(),
            PathBuf::from(owner::TAILSCALE),
            control,
        ),
        prefs: match a.value("prefs", "").as_str() {
            "" => None,
            folder => Some(common::safe(Path::new(folder))?),
        },
    });
    serve_on(listener, server)
}

/// Connections whose request is still coming in, at most: past it the one waiting longest
/// is closed. Each costs a file descriptor of the gatherer's, never a worker.
const PENDING: usize = 512;
/// A connection whose request is still coming in, read by the gatherer.
struct Pending {
    stream: TcpStream,
    buf: Vec<u8>,
    accepted: Instant,
}
/// The request is in, as far as the gatherer is concerned: its head and the body its
/// Content-Length names (up to its path's body_limit; any other is for the worker to
/// refuse), or a head too long to be one (the worker answers 431).
fn gathered(buf: &[u8]) -> bool {
    let Some(end) = buf.windows(4).position(|b| b == b"\r\n\r\n") else {
        return buf.len() >= HEAD_LIMIT;
    };
    let mut headers = [httparse::EMPTY_HEADER; 64];
    let mut req = httparse::Request::new(&mut headers);
    if !matches!(req.parse(buf), Ok(httparse::Status::Complete(_))) {
        return true;
    }
    let length = req
        .headers
        .iter()
        .find(|h| h.name.eq_ignore_ascii_case("content-length"))
        .and_then(|h| std::str::from_utf8(h.value).ok()?.parse::<usize>().ok())
        .unwrap_or(0);
    let path = req.path.unwrap_or("").split('?').next().unwrap_or("");
    length > body_limit(path.as_bytes()) || buf.len() >= end + 4 + length
}

/// A connection whose request has come in whole: when it was accepted, and the request.
type Gathered = (TcpStream, Instant, Vec<u8>);

/// The workers that answer gathered requests, each in a thread of its own.
fn start_workers(rx: mpsc::Receiver<Gathered>, server: &Arc<Server>) {
    let rx = Arc::new(Mutex::new(rx));
    for _ in 0..WORKERS {
        let rx = rx.clone();
        let server = server.clone();
        thread::spawn(move || loop {
            let Ok((stream, accepted, first)) = rx.lock().unwrap().recv() else {
                break;
            };
            // A request that panics must not leave one worker fewer each time, until
            // the server takes connections it never answers: exit, and systemd starts
            // a fresh one (Restart=always) within seconds.
            let served = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                handle(stream, &server, accepted, first)
            }));
            if served.is_err() {
                std::process::exit(70);
            }
        });
    }
}

/// One connection after poll: what came in read; Some(it) while its request is still
/// coming, None once it was handed to a worker, ran out of time or was closed.
fn read_more(mut p: Pending, readable: bool, tx: &mpsc::SyncSender<Gathered>) -> Option<Pending> {
    if p.accepted.elapsed() >= REQUEST_TIME {
        return None; // out of time: closed unanswered
    }
    if readable {
        let mut chunk = [0u8; 4096];
        match p.stream.read(&mut chunk) {
            Ok(0) => return None,
            Ok(n) => p.buf.extend_from_slice(&chunk[..n]),
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {}
            Err(_) => return None,
        }
    }
    if !gathered(&p.buf) {
        return Some(p);
    }
    let _ = p.stream.set_nonblocking(false);
    let _ = tx.try_send((p.stream, p.accepted, p.buf));
    None
}

/// Every new connection from this PC, kept waiting for its request (the oldest dropped
/// when too many wait).
fn accept_new(listener: &TcpListener, pending: &mut VecDeque<Pending>) {
    loop {
        match listener.accept() {
            Ok((stream, peer)) if peer.ip().is_loopback() => {
                if stream.set_nonblocking(true).is_err() {
                    continue;
                }
                if pending.len() >= PENDING {
                    pending.pop_front();
                }
                pending.push_back(Pending {
                    stream,
                    buf: Vec::new(),
                    accepted: Instant::now(),
                });
            }
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => return,
            Err(_) => {
                thread::sleep(Duration::from_millis(50)); // out of file descriptors, say
                return;
            }
        }
    }
}

/// The server's loop. One thread (the gatherer) watches every connection whose request is
/// still coming in and hands a request to a worker only once it is in whole. If each
/// connection took a worker straight away, a few hundred connections that each send half a
/// request would keep all 16 workers and the queue full, and the page would get no answer.
fn serve_on(listener: TcpListener, server: Arc<Server>) -> Result<()> {
    let (tx, rx) = mpsc::sync_channel::<Gathered>(QUEUE);
    start_workers(rx, &server);
    listener.set_nonblocking(true)?;
    let mut pending: VecDeque<Pending> = VecDeque::new();
    loop {
        let mut watched: Vec<libc::pollfd> = std::iter::once(listener.as_raw_fd())
            .chain(pending.iter().map(|p| p.stream.as_raw_fd()))
            .map(|fd| libc::pollfd {
                fd,
                events: libc::POLLIN,
                revents: 0,
            })
            .collect();
        // SAFETY: `watched` is a live array of pollfd of the length given.
        // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
        unsafe { libc::poll(watched.as_mut_ptr(), watched.len() as libc::nfds_t, 100) };
        // What came in on each (pending has not changed since `watched` was made).
        let still: VecDeque<Pending> = pending
            .drain(..)
            .zip(watched.iter().skip(1))
            .filter_map(|(p, seen)| read_more(p, seen.revents != 0, &tx))
            .collect();
        pending = still;
        accept_new(&listener, &mut pending);
    }
}

/// `nekoserver-runtime hardware`: what the dashboard can read on this computer.
pub fn hardware() -> Result<()> {
    let mut live = Live::default();
    let mut value = live.sample();
    value["processes"] = json!(live.processes(&HashMap::new())["count"]);
    println!("{}", serde_json::to_string_pretty(&value)?);
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::owner::tests::{
        stand_in_tailscale, ADDED_DEVICE, OWNER_LOGIN, PHONE, RELATIVE, SHARED_IN, TABLET, TAGGED,
        UNKNOWN,
    };
    #[test]
    fn tailscale_name_is_the_only_extra_host() {
        assert!(valid_public("neko.tail1234.ts.net"));
        for bad in [
            "evil.example.com",
            "ts.net",
            "a..ts.net",
            "neko.tail1234.ts.net.evil.com",
            "x_y.tail.ts.net",
        ] {
            assert!(!valid_public(bad), "{bad}");
        }
        let (hosts, origins) = allowed(8787, None);
        assert_eq!(hosts, ["127.0.0.1:8787", "localhost:8787"]);
        assert_eq!(origins.len(), 2);
        let (hosts, origins) = allowed(8787, Some("neko.tail1234.ts.net"));
        assert!(hosts.contains(&"neko.tail1234.ts.net:8448".to_string()));
        assert!(origins.contains(&"https://neko.tail1234.ts.net:8448".to_string()));
        assert!(!hosts.iter().any(|h| h == "other.tail1234.ts.net:8448"));
    }

    #[test]
    fn nvidia_figures_carry_their_age_and_expire() {
        let gpus =
            || json!({"gpus":[{"id":"0000:01:00.0","name":"NVIDIA graphics","percent":null}]});
        let telemetry = json!([{"bus":"00000000:01:00.0","name":"NVIDIA GeForce RTX 4060","percent":23.0,"memory_used":1.0e9}]);
        let mut fresh = gpus();
        merge_nvidia(
            &mut fresh,
            &json!({"generated_at":1000.0,"gpu_telemetry":telemetry}),
            1030.0,
        );
        assert_eq!(fresh["gpus"][0]["percent"], 23.0);
        assert_eq!(fresh["gpus"][0]["sampled_at"], 1000.0);
        let mut old = gpus();
        merge_nvidia(
            &mut old,
            &json!({"generated_at":1000.0,"gpu_telemetry":telemetry}),
            1200.0,
        );
        assert!(
            old["gpus"][0]["percent"].is_null(),
            "a frozen load is not shown as live"
        );
        assert_eq!(old["gpus"][0]["name"], "NVIDIA GeForce RTX 4060");
        assert!(old["gpus"][0]["source"]
            .as_str()
            .unwrap()
            .contains("out of date"));
        // A five-minute collection interval keeps a 200-second-old reading current.
        let mut slow = gpus();
        merge_nvidia(
            &mut slow,
            &json!({"generated_at":1000.0,"collect_interval":300,"gpu_telemetry":telemetry}),
            1200.0,
        );
        assert_eq!(slow["gpus"][0]["percent"], 23.0);
    }
    #[test]
    fn app_controls_pass_on_only_what_they_need() {
        let body = json!({"app": "immich", "pid": 5, "start": 6, "local": true, "signal": 9, "path": "/system.slice"});
        let request = control_request("app_restart", &body, &Who::default(), Some("t"));
        assert_eq!(
            request,
            json!({"op": "app_restart", "local": false, "app": "immich", "pid": 5, "start": 6, "token": "t"})
        );
        // The Media folders page's fields reach its own requests, and no others.
        let body = json!({"change": "add", "kind": "tv", "path": "/mnt/nas/tv", "how": "in_place",
            "downloads": false, "target": "library", "use": "in_place", "local": true, "run": "x"});
        let request = control_request("app_media_change", &body, &Who::default(), Some("t"));
        assert_eq!(
            request,
            json!({"op": "app_media_change", "local": false, "change": "add", "kind": "tv",
                "path": "/mnt/nas/tv", "how": "in_place", "downloads": false, "target": "library",
                "use": "in_place", "token": "t"})
        );
        // A folder taken away (its slot), the music backup's answer, and a folder made on an
        // Extra drive: each reaches the control service, which checks it.
        for (body, key, value) in [
            (
                json!({"change": "remove", "kind": "tv", "slot": "tv-2", "path": "/mnt/nas/tv"}),
                "slot",
                json!("tv-2"),
            ),
            (
                json!({"change": "add", "kind": "music", "path": "/mnt/nas/m", "how": "in_place",
                "downloads": false, "backup": false}),
                "backup",
                json!(false),
            ),
            (
                json!({"change": "make", "kind": "movies", "drive": "d4", "downloads": true}),
                "drive",
                json!("d4"),
            ),
            (
                json!({"change": "make", "kind": "movies", "drive": "d4", "downloads": false,
                "when_full": true}),
                "when_full",
                json!(true),
            ),
            // The server's own mark of a switch made because a drive is full is never the page's.
            (
                json!({"change": "target", "kind": "movies", "target": "movies", "full": true}),
                "full",
                Value::Null,
            ),
        ] {
            let request = control_request("app_media_change", &body, &Who::default(), None);
            assert_eq!(request[key], value, "{request}");
        }
        // The Drives page's fields, for its own requests only; the PIN goes on as for unlock.
        let drive = json!({"disk": "ata-X_1", "serial": "1", "size_bytes": 9, "how": "erase",
            "confirm": "9 B 1", "pin": "123456", "kind": "photos", "to": "d3", "copy": "c",
            "array": "md-md0", "drive": "d3", "path": "/etc", "change": "add"});
        let request = control_request("app_drive_use", &drive, &Who::default(), Some("t"));
        assert_eq!(
            request,
            json!({"op": "app_drive_use", "local": false, "disk": "ata-X_1", "serial": "1",
                "size_bytes": 9, "how": "erase", "confirm": "9 B 1", "pin": "123456", "kind": "photos",
                "to": "d3", "copy": "c", "array": "md-md0", "drive": "d3", "token": "t"})
        );
        // The move window's tick for a move that backs a kind up on its own drive goes on
        // (storage.rs passes it to the job only when it is true).
        let tick = json!({"kind": "photos", "to": "d3", "beside_ok": true});
        let request = control_request("app_data_move", &tick, &Who::default(), None);
        assert_eq!(request["beside_ok"], true, "{request}");
        // So do the ticks for an away drive's old copy and for a disk a mirror could take.
        let tick = json!({"drive": "d3", "old_copy_ok": true});
        let request = control_request("app_drive_release", &tick, &Who::default(), None);
        assert_eq!(request["old_copy_ok"], true, "{request}");
        let tick = json!({"disk": "ata-X_1", "how": "erase", "extra_ok": true});
        let request = control_request("app_drive_use", &tick, &Who::default(), None);
        assert_eq!(request["extra_ok"], true, "{request}");
        // And what the replacement of a lost drive needs.
        let lost = json!({"place": "media", "uuid": "u", "copies": {"photos": {"on": "backup"}},
            "gone_ok": true, "plain_ok": true, "replaced_ok": true});
        let request = control_request("app_drive_replace_lost", &lost, &Who::default(), None);
        for (key, value) in lost.as_object().unwrap() {
            assert_eq!(&request[key.as_str()], value, "{request}");
        }
        let request = control_request("app_media_change", &drive, &Who::default(), None);
        assert!(request.get("disk").is_none() && request.get("confirm").is_none());
        let request = control_request("app_restart", &body, &Who::default(), None);
        assert_eq!(request, json!({"op": "app_restart", "local": false}));
    }
    /// A fan group's and a fan's name, the group's outputs and its removal reach the
    /// control service, so the fan cards can save them.
    #[test]
    fn fan_groups_and_names_reach_the_control_service() {
        let group = json!({"group": "g1", "name": "Case fans", "outputs": ["a", "b"],
            "setting": {"mode": "automatic"}, "delete": true});
        let request = control_request("fan_group", &group, &Who::default(), None);
        assert_eq!(
            request,
            json!({"op": "fan_group", "local": false, "group": "g1", "name": "Case fans",
                "outputs": ["a", "b"], "setting": {"mode": "automatic"}, "delete": true})
        );
        let name = json!({"kind": "output", "id": "hwmon1/pwm1", "name": "Front"});
        let request = control_request("fan_name", &name, &Who::default(), None);
        assert_eq!(
            request,
            json!({"op": "fan_name", "local": false, "kind": "output", "id": "hwmon1/pwm1",
                "name": "Front"})
        );
        // Other requests do not get them.
        let request = control_request("fan", &group, &Who::default(), None);
        assert!(request.get("outputs").is_none() && request.get("delete").is_none());
    }
    /// The question before a follow-up, and its answer, reach the control service, so the
    /// model does not get the follow-up alone.
    #[test]
    fn a_follow_up_reaches_the_control_service_with_the_question_before() {
        let before = json!({"question": "Why did it fail?", "answer": "The HDD is full."});
        let body = json!({"question": "How do I fix that?", "before": before.clone()});
        let request = control_request("app_ask", &body, &Who::default(), Some("t"));
        assert_eq!(request["before"], before, "{request}");
        assert_eq!(request["question"], "How do I fix that?");
    }
    #[test]
    fn every_status_has_its_own_reason_phrase() {
        for (_, status, _) in ERRORS {
            let phrase = reason(*status);
            assert!(
                *status == 503 || phrase != "Service Unavailable",
                "{status}"
            );
        }
        assert_eq!(reason(409), "Conflict");
    }
    #[test]
    fn the_control_service_away_is_not_said_as_fans_and_lights() {
        // With the control service stopped, Ask Neko's PIN dialog must not say "E21 · Fan
        // and light control unavailable" while asking a question.
        let (_, _, said) = error_entry("E21");
        assert_eq!(said, "Server controls are unavailable");
        assert!(!said.to_lowercase().contains("fan"));
    }
    #[test]
    fn errors_are_short_coded_sentences() {
        for (code, status, message) in ERRORS {
            assert!(code.len() == 3 && code.starts_with('E'), "{code}");
            assert!(message.split_whitespace().count() <= 7, "{message}");
            let (s, body) = error_body(code);
            assert_eq!(s, *status);
            let v: Value = serde_json::from_slice(&body).unwrap();
            assert_eq!(
                (v["error"].as_str(), v["message"].as_str()),
                (Some(*code), Some(*message))
            );
        }
        let mut codes = ERRORS.iter().map(|e| e.0).collect::<Vec<_>>();
        codes.dedup();
        assert_eq!(codes.len(), ERRORS.len());
    }

    /// A door that finds neither the connection tables nor Tailscale: only the server
    /// itself is let in.
    fn closed_door() -> Door {
        Door::new(vec![], PathBuf::from("/nonexistent"), PathBuf::new())
    }
    /// A server on a free port, answering on its own thread. Returns the port. It reads the
    /// connection table from root/tcp (`passed_on` writes it) and asks the Tailscale at
    /// root/tailscaled.sock (owner::tests::stand_in_tailscale), when a test makes them.
    fn test_server(assets: PathBuf, root: &Path, control: PathBuf, public: Option<&str>) -> u16 {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = Server {
            assets,
            status: root.join("status.json"),
            control: control.clone(),
            port,
            public: public.map(str::to_string),
            live: Mutex::new(Live::default()),
            door: Door::new(
                vec![root.join("tcp")],
                root.join("tailscaled.sock"),
                control,
            ),
            prefs: Some(root.join("prefs")),
        };
        thread::spawn(move || {
            for s in listener.incoming().flatten() {
                handle(s, &server, Instant::now(), Vec::new());
            }
        });
        port
    }
    #[test]
    fn a_connection_that_waited_out_its_time_in_the_queue_is_closed() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let mut client = TcpStream::connect(("127.0.0.1", port)).unwrap();
        let (accepted, _) = listener.accept().unwrap();
        let root = crate::testkit::temp_dir().join(format!("neko-queue-{}", std::process::id()));
        let server = Server {
            assets: root.join("assets"),
            status: root.join("status.json"),
            control: root.join("control.sock"),
            port,
            public: None,
            live: Mutex::new(Live::default()),
            door: closed_door(),
            prefs: None,
        };
        let started = Instant::now();
        handle(accepted, &server, Instant::now() - REQUEST_TIME, Vec::new());
        assert!(
            started.elapsed() < Duration::from_millis(500),
            "no worker time spent on it"
        );
        let mut answer = vec![];
        let _ = client.set_read_timeout(Some(Duration::from_secs(1)));
        assert_eq!(client.read_to_end(&mut answer).unwrap_or(0), 0);
    }
    /// 200 connections that each send half a request, opened again as soon as they are
    /// closed, cost a worker nothing: the gatherer holds them, and a real request is
    /// answered meanwhile.
    #[test]
    fn refused_heads_whose_body_never_comes_keep_no_worker() {
        // 64 heads that name a body too big and then send nothing. What is left of them is
        // read off the workers, so the page is answered.
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let root = crate::testkit::temp_dir().join(format!("neko-unread-{}", std::process::id()));
        let server = Arc::new(Server {
            assets: root.join("assets"),
            status: root.join("status.json"),
            control: root.join("control.sock"),
            port,
            public: None,
            live: Mutex::new(Live::default()),
            door: closed_door(),
            prefs: None,
        });
        thread::spawn(move || serve_on(listener, server));
        let head =
            format!("GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 100000\r\n\r\n");
        let mut held = vec![];
        for _ in 0..64 {
            let mut each = TcpStream::connect(("127.0.0.1", port)).unwrap();
            each.write_all(head.as_bytes()).unwrap();
            held.push(each);
        }
        thread::sleep(Duration::from_millis(200));
        let started = Instant::now();
        let mut asked = TcpStream::connect(("127.0.0.1", port)).unwrap();
        let _ = asked.set_read_timeout(Some(Duration::from_secs(10)));
        asked
            .write_all(
                format!("GET /api/none HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n").as_bytes(),
            )
            .unwrap();
        let mut answer = String::new();
        let _ = asked.read_to_string(&mut answer);
        assert!(answer.starts_with("HTTP/1.1 404"), "answered: {answer:?}");
        assert!(
            started.elapsed() < Duration::from_secs(2),
            "{:?}",
            started.elapsed()
        );
        // Each held one got its refusal.
        let mut first = String::new();
        let _ = held[0].set_read_timeout(Some(Duration::from_secs(5)));
        let _ = held[0].read_to_string(&mut first);
        assert!(first.contains("\"E42\""), "{first:?}");
    }
    #[test]
    fn slow_connections_do_not_keep_a_request_waiting() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let root = crate::testkit::temp_dir().join(format!("neko-slow-{}", std::process::id()));
        let server = Arc::new(Server {
            assets: root.join("assets"),
            status: root.join("status.json"),
            control: root.join("control.sock"),
            port,
            public: None,
            live: Mutex::new(Live::default()),
            door: closed_door(),
            prefs: None,
        });
        thread::spawn(move || serve_on(listener, server));
        let half = format!("GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-a: ");
        let mut slow = vec![];
        for _ in 0..200 {
            let mut each = TcpStream::connect(("127.0.0.1", port)).unwrap();
            each.write_all(half.as_bytes()).unwrap();
            slow.push(each);
        }
        thread::sleep(Duration::from_millis(500));
        for _ in 0..3 {
            let started = Instant::now();
            let mut asked = TcpStream::connect(("127.0.0.1", port)).unwrap();
            let _ = asked.set_read_timeout(Some(Duration::from_secs(5)));
            asked
                .write_all(
                    format!("GET /api/none HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n").as_bytes(),
                )
                .unwrap();
            let mut answer = String::new();
            let _ = asked.read_to_string(&mut answer);
            assert!(answer.starts_with("HTTP/1.1 404"), "answered: {answer:?}");
            assert!(
                started.elapsed() < Duration::from_secs(2),
                "{:?}",
                started.elapsed()
            );
        }
        // Each slow one is closed at its time limit.
        thread::sleep(REQUEST_TIME + Duration::from_millis(500));
        let mut byte = [0u8; 1];
        let _ = slow[0].set_read_timeout(Some(Duration::from_secs(2)));
        assert_eq!(slow[0].read(&mut byte).unwrap_or(0), 0);
    }
    #[test]
    fn a_request_is_gathered_with_its_body_and_no_more() {
        assert!(!gathered(b"GET / HTTP/1.1\r\nHost: x"));
        assert!(gathered(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"));
        assert!(!gathered(
            b"POST /a HTTP/1.1\r\nContent-Length: 4\r\n\r\nab"
        ));
        assert!(gathered(
            b"POST /a HTTP/1.1\r\nContent-Length: 4\r\n\r\nabcd"
        ));
        // A length it refuses anyway, a broken head, a head too long: the worker says so.
        assert!(gathered(
            b"POST /a HTTP/1.1\r\nContent-Length: 999999\r\n\r\n"
        ));
        assert!(gathered(b"\x01\x02 nonsense\r\n\r\n"));
        assert!(gathered(&vec![b'a'; HEAD_LIMIT]));
    }
    /// Requests against a real server on a free port, with a temporary snapshot.
    #[test]
    fn the_server_answers_with_pages_readings_and_coded_errors() {
        let root = crate::testkit::temp_dir().join(format!("neko-serve-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("assets")).unwrap();
        for file in asset_files() {
            fs::write(root.join("assets").join(&file), format!("asset {file}")).unwrap();
        }
        let port = test_server(root.join("assets"), &root, root.join("control.sock"), None);
        let ask = |path: &str, host: &str, more: &str| {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            write!(s, "GET {path} HTTP/1.1\r\nHost: {host}\r\n{more}\r\n").unwrap();
            let mut out = String::new();
            s.read_to_string(&mut out).unwrap();
            out
        };
        let get = |path: &str, host: &str| ask(path, host, "");
        let host = format!("127.0.0.1:{port}");
        assert!(get("/", &host).ends_with("asset index.html"));
        assert!(get("/manifest.webmanifest", &host).contains("application/manifest+json"));
        // A file the browser already has is not sent again.
        let first = get("/style.css", &host);
        let tag = first
            .lines()
            .find_map(|line| line.strip_prefix("ETag: "))
            .expect("a fingerprint")
            .to_string();
        let again = ask("/style.css", &host, &format!("If-None-Match: {tag}\r\n"));
        assert!(again.starts_with("HTTP/1.1 304 Not Modified"), "{again}");
        // The cats are served from shared.json's lists, and nothing else that looks like one.
        assert!(get("/cat-breezy-small.webp", &host).contains("image/webp"));
        // Every cat has its big animation (the stand-in for a small one).
        assert!(get("/cat-breezy.webp", &host).contains("image/webp"));
        assert!(get("/cat-tiger.webp", &host).contains("E40")); // not one of the cats
        assert!(get("/cat-../index.html", &host).contains("E40"));
        assert!(again.ends_with("\r\n\r\n"), "{again}");
        let missing = get("/api/status", &host);
        assert!(
            missing.starts_with("HTTP/1.1 503") && missing.contains("\"E10\""),
            "{missing}"
        );
        fs::write(root.join("status.json"), "{not json").unwrap();
        assert!(get("/api/status", &host).contains("\"E11\""));
        fs::write(
            root.join("status.json"),
            r#"{"format":"neko-dashboard-v1","containers":{}}"#,
        )
        .unwrap();
        let ok = get("/api/status", &host);
        assert!(ok.starts_with("HTTP/1.1 200"));
        let clock: f64 = ok
            .lines()
            .find_map(|l| l.strip_prefix("X-Server-Time: "))
            .unwrap()
            .parse()
            .unwrap();
        assert!((clock - common::now()).abs() < 60.0);
        assert!(get("/nope", &host).contains("\"E40\""));
        assert!(get("/", "evil.example:80").contains("\"E41\""));
        // Opened from a link in another app (the phone setup page's QR code, a chat): the
        // page loads; the readings stay refused from another site, and a wrong Host still is.
        let link = "Sec-Fetch-Site: cross-site\r\nSec-Fetch-Mode: navigate\r\nSec-Fetch-Dest: document\r\n";
        assert!(ask("/", &host, link).ends_with("asset index.html"));
        assert!(ask("/api/status", &host, link).contains("\"E41\""));
        assert!(ask("/", "evil.example:80", link).contains("\"E41\""));
        // The same page load once the service worker passes it on (Dest: empty).
        let again =
            "Sec-Fetch-Site: cross-site\r\nSec-Fetch-Mode: navigate\r\nSec-Fetch-Dest: empty\r\n";
        assert!(ask("/", &host, again).ends_with("asset index.html"));
        assert!(ask("/api/status", &host, again).contains("\"E41\""));
        let fetched =
            "Sec-Fetch-Site: cross-site\r\nSec-Fetch-Mode: cors\r\nSec-Fetch-Dest: empty\r\n";
        assert!(ask("/", &host, fetched).contains("\"E41\""));
        assert!(ask("/api/status", &host, fetched).contains("\"E41\""));
        let live = get("/api/live", &host);
        assert!(live.contains("neko-live-v1"), "{live}");
        assert!(get("/api/processes", &host).contains("neko-processes-v1"));
        let _ = fs::remove_dir_all(&root);
    }

    /// The one person the owner added, as the stand-in control service says.
    const ADDED_LOGIN: &str = "kid@example.com";
    /// A stand-in control service that answers with the request it was given.
    fn stand_in_control(socket: &Path) {
        let service = std::os::unix::net::UnixListener::bind(socket).unwrap();
        thread::spawn(move || {
            for mut s in service.incoming().flatten() {
                let mut line = String::new();
                BufReader::new(s.try_clone().unwrap())
                    .read_line(&mut line)
                    .unwrap();
                let request: Value = serde_json::from_str(&line).unwrap();
                let answer = if request["op"] == owner::ADDED {
                    json!({"ok": true, "owners": [ADDED_LOGIN]})
                } else if request["pin"] == "0000" {
                    json!({"ok": false, "error": "E44", "message": "Wrong PIN"})
                } else {
                    json!({"ok": true, "seen": request})
                };
                writeln!(s, "{answer}").unwrap();
            }
        });
    }
    /// The request the stand-in control service was given, from the server's reply.
    fn seen(reply: &str) -> Value {
        serde_json::from_str::<Value>(reply.split("\r\n\r\n").nth(1).unwrap()).unwrap()["seen"]
            .clone()
    }
    /// A connection table line as the kernel writes it (IPv4, this computer's order).
    pub(crate) fn table_line(client: SocketAddr, server: SocketAddr, uid: u32) -> String {
        let hex = |a: SocketAddr| match a.ip() {
            IpAddr::V4(v4) => format!("{:08X}:{:04X}", u32::from_ne_bytes(v4.octets()), a.port()),
            IpAddr::V6(_) => unreachable!(),
        };
        format!(
            "   1: {} {} 01 00000000:00000000 00:00000000 00000000  {uid:>4}        0 4242 1 0 20 4 30 10 -1",
            hex(client),
            hex(server)
        )
    }
    pub(crate) const TABLE_HEAD: &str = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode";
    #[test]
    fn the_owner_of_a_connection_is_read_from_the_kernels_tables() {
        let client: SocketAddr = "127.0.0.1:53412".parse().unwrap();
        let server: SocketAddr = "127.0.0.1:8787".parse().unwrap();
        let v4 = format!(
            "{TABLE_HEAD}\n{}\n{}\n",
            table_line(server, client, 61234), // the server's own end: not the client's
            table_line(client, server, 1000)
        );
        if cfg!(target_endian = "little") {
            // As the kernel writes 127.0.0.1:53412 on a PC (x86 and ARM are little-endian).
            let line = table_line(client, server, 7);
            assert_eq!(line.split_whitespace().nth(1), Some("0100007F:D0A4"));
        }
        assert_eq!(
            peer_uid(std::slice::from_ref(&v4), client, server),
            Some(1000)
        );
        assert_eq!(
            peer_uid(std::slice::from_ref(&v4), server, client),
            Some(61234)
        );
        assert_eq!(
            peer_uid(&[v4], "127.0.0.1:1".parse().unwrap(), server),
            None
        );
        // IPv6 tables, with 127.0.0.1 written the IPv6 way (::ffff:127.0.0.1).
        let mapped = |port: u16| {
            let mut bytes = [0u8; 16];
            bytes[10..12].copy_from_slice(&[0xff, 0xff]);
            bytes[12..].copy_from_slice(&[127, 0, 0, 1]);
            use std::fmt::Write as _;
            let words = (0..4).fold(String::new(), |mut out, i| {
                let word = u32::from_ne_bytes(bytes[i * 4..i * 4 + 4].try_into().unwrap());
                let _ = write!(out, "{word:08X}");
                out
            });
            format!("{words}:{port:04X}")
        };
        let v6 = format!(
            "{TABLE_HEAD}\n   0: {} {} 01 00000000:00000000 00:00000000 00000000     0        0 77 1\n",
            mapped(53412),
            mapped(8787)
        );
        assert_eq!(
            peer_uid(&[String::new(), v6.clone()], client, server),
            Some(0)
        );
        // The same connection closing (TIME_WAIT, 06): the kernel lists root as its owner,
        // which is not Tailscale's proxy.
        let closing = v6.replace(" 01 00000000", " 06 00000000");
        assert_eq!(peer_uid(&[closing], client, server), Some(UNTRUSTED));
        assert_eq!(
            peer_uid(&[format!("{TABLE_HEAD}\n garbage\n")], client, server),
            None
        );
    }
    /// The connection is written down in root/tcp as one that the account `uid` made:
    /// Tailscale's is root (0).
    fn passed_on(root: &Path, s: &TcpStream, uid: u32) {
        let line = table_line(s.local_addr().unwrap(), s.peer_addr().unwrap(), uid);
        fs::write(root.join("tcp"), format!("{TABLE_HEAD}\n{line}\n")).unwrap();
    }
    /// The Themes page: a person's theme is kept for who Tailscale names, and for
    /// the server's own browser; Tailscale's header from any other program is refused.
    #[test]
    fn a_theme_is_kept_for_the_person_tailscale_names_and_for_the_server_itself() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-prefs-http-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("prefs")).unwrap();
        stand_in_tailscale(&root.join("tailscaled.sock"));
        let port = test_server(root.clone(), &root, root.join("control.sock"), None);
        let local = format!("127.0.0.1:{port}");
        let ask = |uid: Option<u32>, extra: &str, body: Option<&str>| -> Value {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            if let Some(uid) = uid {
                passed_on(&root, &s, uid);
            }
            let (method, sent) = match body {
                Some(b) => ("POST", format!("Content-Length: {}\r\n\r\n{b}", b.len())),
                None => ("GET", "\r\n".to_string()),
            };
            write!(s, "{method} /api/preferences HTTP/1.1\r\nHost: {local}\r\nOrigin: http://{local}\r\nSec-Fetch-Site: same-origin\r\n{extra}{sent}").unwrap();
            let mut out = String::new();
            let _ = s.read_to_string(&mut out);
            serde_json::from_str(out.split("\r\n\r\n").nth(1).unwrap_or("")).unwrap_or(Value::Null)
        };
        // The server's own browser.
        assert_eq!(ask(None, "", None)["who"], "this server");
        assert_eq!(ask(None, "", None)["local"], true);
        let saved = ask(None, "", Some(r#"{"look":"neko","theme":"light"}"#));
        assert_eq!(
            saved["preferences"],
            json!({"look": "neko", "theme": "light"})
        );
        // Amy, through Tailscale (root): her own, on every device. Her name is what Tailscale
        // answers when asked, not what a header says.
        let amy = "X-Forwarded-For: 100.64.0.7\r\nTailscale-User-Login: someone@else\r\n";
        assert_eq!(
            ask(Some(0), amy, None),
            json!({"ok": true, "who": OWNER_LOGIN, "local": false, "kept": true, "preferences": null})
        );
        ask(Some(0), amy, Some(r#"{"look":"professional"}"#));
        assert_eq!(
            ask(Some(0), amy, None)["preferences"],
            json!({"look": "professional"})
        );
        assert_eq!(ask(None, "", None)["preferences"]["look"], "neko");
        // The same header from another program (the home gateway passing on what a device
        // at home sent): refused, and nothing of Amy's is shown or changed.
        let posed = ask(Some(968), amy, Some(r#"{"look":"neko"}"#));
        assert_eq!(posed["error"], "E49");
        assert_eq!(
            ask(Some(0), amy, None)["preferences"],
            json!({"look": "professional"})
        );
        // Not a choice: refused.
        assert_eq!(
            ask(Some(0), amy, Some(r#"{"look":"../x"}"#))["error"],
            "E42"
        );
        let _ = fs::remove_dir_all(&root);
    }
    /// A program on the server itself that sends Tailscale's headers never gets as far as
    /// the PIN; the same request from Tailscale (root) is the owner's phone.
    #[test]
    fn a_local_program_posing_as_tailscale_is_refused() {
        let root = crate::testkit::temp_dir().join(format!("neko-program-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let socket = root.join("control.sock");
        stand_in_tailscale(&root.join("tailscaled.sock"));
        let port = test_server(root.clone(), &root, socket.clone(), None);
        stand_in_control(&socket);
        let local = format!("127.0.0.1:{port}");
        let unlock = |uid: u32| {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            passed_on(&root, &s, uid);
            let body = r#"{"pin":"1234"}"#;
            let request = format!("POST /api/control/unlock HTTP/1.1\r\nHost: {local}\r\nOrigin: http://{local}\r\nSec-Fetch-Site: same-origin\r\nX-Forwarded-For: {PHONE}\r\nTailscale-User-Login: {OWNER_LOGIN}\r\nContent-Length: {}\r\n\r\n{body}", body.len());
            s.write_all(request.as_bytes()).unwrap();
            let mut out = String::new();
            let _ = s.read_to_string(&mut out);
            out
        };
        let posed = unlock(1000);
        assert!(posed.contains("\"E49\""), "{posed}");
        let phone = unlock(0);
        assert_eq!(seen(&phone)["source"], format!("ip:{PHONE}"), "{phone}");
        assert_eq!(seen(&phone)["local"], false);
        let _ = fs::remove_dir_all(&root);
    }
    /// Fan and light requests reach the control service only from the page itself,
    /// with `local` decided by the server and never by the page.
    #[test]
    fn the_family_nest_fields_reach_the_control_service_for_its_own_requests_only() {
        let who = Who {
            local: true,
            source: None,
        };
        let body = json!({"name": "Dana", "quota_gb": 2, "household": "Gran", "invite": "NEST1-x",
            "folders": ["/srv/share"], "passphrase": "a long passphrase"});
        let slot = control_request("nest_slot_create", &body, &who, None);
        assert_eq!(slot["name"], "Dana");
        assert_eq!(slot["quota_gb"], 2);
        assert_eq!(slot["household"], "Gran");
        let pair = control_request("nest_pair", &body, &who, None);
        assert_eq!(pair["invite"], "NEST1-x");
        assert_eq!(pair["folders"][0], "/srv/share");
        // Another page's request never carries them: a passphrase stays with Family Nest.
        let other = control_request("app_recommended_sources", &body, &who, None);
        assert!(other.get("passphrase").is_none() && other.get("invite").is_none());
    }

    #[test]
    fn the_vpn_cards_fields_reach_the_control_service_for_its_own_request_only() {
        let who = Who {
            local: false,
            source: Some("ip:100.64.0.2".into()),
        };
        let body = json!({"pin": "1234", "switch": "on", "file": "[Interface]\n", "user": "me",
            "password": "secret", "other": 1});
        let sent = control_request("app_download_vpn", &body, &who, None);
        for key in ["pin", "switch", "file", "user", "password"] {
            assert_eq!(sent[key], body[key], "{key}");
        }
        assert!(sent.get("other").is_none());
        // The page's name for it, and no other request carries the file or the login.
        assert!(CONTROL_OPS.contains(&("download-vpn", "app_download_vpn")));
        for op in [
            "app_restart",
            "app_streaming_key",
            "nest_settings",
            "app_media_change",
        ] {
            let other = control_request(op, &body, &who, None);
            for key in ["switch", "file", "user", "password"] {
                assert!(other.get(key).is_none(), "{op} {key}");
            }
        }
        // Every field the control service reads is passed on.
        let control = include_str!("control.rs");
        let start = control.find("fn download_vpn(config").unwrap();
        let body = &control[start..start + control[start..].find("\n}\n").unwrap()];
        for field in body.split("request[\"").skip(1) {
            let field = &field[..field.find('"').unwrap()];
            assert!(VPN_FIELDS.contains(&field), "{field}");
        }
    }

    #[test]
    fn whom_to_add_reaches_the_control_service_for_its_own_request_only() {
        let who = Who::default();
        let body = json!({"change": "add", "login": "sam@example.com", "owners": ["x"]});
        let request = control_request("app_owners_change", &body, &who, None);
        assert_eq!(
            (&request["change"], &request["login"], &request["owners"]),
            (&json!("add"), &json!("sam@example.com"), &Value::Null)
        );
        let other = control_request("app_owners_state", &body, &who, None);
        assert_eq!(other["login"], Value::Null);
        // It is made before the answer comes, so it is waited for longer.
        assert_eq!(wait_for("app_owners_change"), NEST_WAIT);
        // No page can ask the web server's own question.
        assert!(!CONTROL_OPS.iter().any(|o| o.1 == owner::ADDED));
    }
    #[test]
    fn the_add_apps_fields_reach_the_control_service_for_its_own_request_only() {
        let who = Who {
            local: false,
            source: Some("ip:100.64.0.2".into()),
        };
        let body =
            json!({"item": "media_music", "option": true, "unit": "x.service", "switch": "on"});
        let sent = control_request("app_add", &body, &who, None);
        assert_eq!(sent["op"], "app_add");
        assert_eq!(sent["item"], "media_music");
        assert_eq!(sent["option"], true);
        // Only the item and its tick: never a unit name, nor another page's field.
        assert!(sent.get("unit").is_none() && sent.get("switch").is_none());
        // The tick reaches no other request ("item" is Ask Neko's field too).
        for op in ["app_restart", "app_download_vpn", "nest_settings"] {
            let other = control_request(op, &body, &who, None);
            assert!(other.get("option").is_none(), "{op}");
        }
        assert!(CONTROL_OPS.contains(&("app-add", "app_add")));
        // Its Remove sends the same two.
        let sent = control_request("app_remove", &body, &who, None);
        assert_eq!(
            (&sent["item"], &sent["option"]),
            (&json!("media_music"), &json!(true))
        );
        assert!(CONTROL_OPS.contains(&("app-remove", "app_remove")));
        // Every field the control service reads for it is passed on.
        let control = include_str!("control.rs");
        for handler in ["fn start_add(config", "fn start_remove(config"] {
            let start = control.find(handler).unwrap();
            let body = &control[start..start + control[start..].find("\n}\n").unwrap()];
            for field in body.split("request[\"").skip(1) {
                let field = &field[..field.find('"').unwrap()];
                assert!(ADD_FIELDS.contains(&field), "{field}");
            }
        }
    }

    #[test]
    fn the_family_library_and_its_sign_ins_are_waited_for_longer() {
        // Adding a family member asks three apps in turn and may wait for the change before
        // it: cut off at 15 s, its one-time password would never be shown.
        for op in [
            "nest_library_add",
            "nest_library_mark",
            "nest_library_sign_in",
            "nest_machine_sign_in",
            // The page's state asks the nest machine's Tailscale (up to 20 s) when Docker is slow.
            "nest_state",
        ] {
            assert_eq!(wait_for(op), NEST_WAIT, "{op}");
        }
        assert_eq!(wait_for("fan"), CONTROL_WAIT);
        assert!(NEST_WAIT > Duration::from_secs(60 + 120));
    }

    #[test]
    fn only_the_vpn_file_may_be_bigger_than_the_other_requests() {
        assert_eq!(body_limit(b"/api/control/download-vpn"), VPN_FILE_BODY);
        for path in [
            "/api/control/fan",
            "/api/control/download-vpn/x",
            "/api/control/ask",
            "/",
        ] {
            assert_eq!(body_limit(path.as_bytes()), MAX_BODY, "{path}");
        }
        // A provider's OpenVPN file at the largest NekoServer keeps (32 KB), sent as JSON
        // with the PIN and a login, fits; and the control service reads all of it.
        let file = "a".repeat(32 * 1024 - 64) + &"\n".repeat(64);
        let sent = json!({"pin": "123456", "switch": "on", "file": file, "user": "u".repeat(256),
            "password": "p".repeat(256)})
        .to_string();
        assert!(sent.len() <= VPN_FILE_BODY);
        assert!(sent.len() + 4096 <= crate::control::REQUEST_LINE as usize);
        let length = sent.len().to_string();
        let path = VPN_FILE_PATH;
        assert_eq!(
            body_length(&[length.as_bytes()], true, body_limit(path.as_bytes())),
            Some(sent.len())
        );
        assert_eq!(
            body_length(&[length.as_bytes()], true, body_limit(b"/api/control/fan")),
            None
        );
        let head = format!("POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {length}\r\n\r\n");
        assert!(!gathered(head.as_bytes()));
        assert!(gathered(format!("{head}{sent}").as_bytes()));
        let fan = head.replace(path, "/api/control/fan");
        assert!(gathered(fan.as_bytes()), "refused at once, by the worker");
    }

    #[test]
    fn the_sources_answer_and_the_tmdb_key_reach_the_control_service_for_their_own_request_only() {
        let who = Who {
            local: true,
            source: None,
        };
        let answer = json!({"answer": "yes", "key": "abc123"});
        let sent = control_request("app_recommended_sources", &answer, &who, None);
        assert_eq!(sent["answer"], "yes");
        assert!(sent.get("key").is_none());
        let sent = control_request("app_streaming_key", &answer, &who, None);
        assert_eq!(sent["key"], "abc123");
        assert!(sent.get("answer").is_none());
        let sent = control_request("app_restart", &answer, &who, None);
        assert!(sent.get("answer").is_none() && sent.get("key").is_none());
        let joined = control_request(
            "app_release_channel",
            &json!({"channel": "beta"}),
            &who,
            None,
        );
        assert_eq!(joined["channel"], "beta");
    }

    #[test]
    fn control_requests_are_checked_and_forwarded() {
        let root = crate::testkit::temp_dir().join(format!("neko-control-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let socket = root.join("control.sock");
        stand_in_tailscale(&root.join("tailscaled.sock"));
        let port = test_server(
            root.clone(),
            &root,
            socket.clone(),
            Some("neko.tail1234.ts.net"),
        );
        let send = |request: String| {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            if request.contains("X-Forwarded-For") {
                passed_on(&root, &s, 0);
            }
            // The server may answer and close before an oversized body is sent.
            let _ = s.write_all(request.as_bytes());
            let mut out = Vec::new();
            let _ = s.read_to_end(&mut out);
            String::from_utf8_lossy(&out).into_owned()
        };
        let local = format!("127.0.0.1:{port}");
        let post = |path: &str, host: &str, origin: &str, extra: &str, body: &str| {
            send(format!(
                "POST {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: {origin}\r\nSec-Fetch-Site: same-origin\r\nContent-Type: application/json\r\n{extra}Content-Length: {}\r\n\r\n{body}",
                body.len()
            ))
        };
        let here = format!("http://{local}");
        // The service is not running yet.
        assert!(post("/api/control/fan", &local, &here, "", "{}").contains("\"E21\""));
        stand_in_control(&socket);
        let reply = post(
            "/api/control/fan",
            &local,
            &here,
            "",
            r#"{"output":"a","setting":{"mode":"auto"},"local":false,"op":"x"}"#,
        );
        let request = seen(&reply);
        assert_eq!(
            (request["op"].as_str(), request["local"].as_bool()),
            (Some("fan"), Some(true)),
            "{reply}"
        );
        assert_eq!(request["setting"]["mode"], "auto");
        // Through Tailscale: not local, even if the page claims otherwise.
        let remote = "https://neko.tail1234.ts.net:8448";
        let reply = post(
            "/api/control/light",
            "neko.tail1234.ts.net:8448",
            remote,
            "X-Forwarded-For: 100.64.0.7\r\nX-Neko-Token: abc\r\n",
            r#"{"device":"d","local":true,"source":"local"}"#,
        );
        let request = seen(&reply);
        assert_eq!(
            (request["local"].as_bool(), request["token"].as_str()),
            (Some(false), Some("abc")),
            "{reply}"
        );
        // Wrong PINs are counted per device: the server names it, never the page.
        assert_eq!(request["source"], "ip:100.64.0.7", "{reply}");
        let reply = post(
            "/api/control/unlock",
            "neko.tail1234.ts.net:8448",
            remote,
            "X-Forwarded-For: 1.2.3.4, 100.64.0.9\r\nTailscale-User-Login: amy@example.com\r\n",
            r#"{"pin":"1234","source":"local"}"#,
        );
        assert_eq!(seen(&reply)["source"], "ip:100.64.0.9", "{reply}");
        let reply = post(
            "/api/control/unlock",
            &local,
            &here,
            "",
            r#"{"pin":"1234","source":"phone"}"#,
        );
        assert_eq!(
            (seen(&reply)["local"].as_bool(), seen(&reply).get("source")),
            (Some(true), None),
            "{reply}"
        );
        // A loopback Host forwarded by Tailscale is still not the server itself.
        let reply = post(
            "/api/control/light",
            &local,
            &here,
            "X-Forwarded-For: 100.64.0.7\r\n",
            r#"{"device":"d"}"#,
        );
        assert_eq!(seen(&reply)["local"], false);
        // The Media folders page's three requests reach the control service by their names.
        for (path, op) in [
            ("media-state", "app_media_state"),
            ("media-change", "app_media_change"),
            ("media-browse", "app_media_browse"),
        ] {
            let reply = post(
                &format!("/api/control/{path}"),
                &local,
                &here,
                "X-Neko-Token: t\r\n",
                r#"{"change":"look","path":"/mnt"}"#,
            );
            let request = seen(&reply);
            assert_eq!(request["op"], op, "{reply}");
            assert_eq!(
                (request["change"].as_str(), request["path"].as_str()),
                (Some("look"), Some("/mnt"))
            );
        }
        // The Drives page's requests reach it by their names.
        for (path, op) in [
            ("storage-state", "app_storage_state"),
            ("storage-look", "app_storage_look"),
            ("drive-use", "app_drive_use"),
            ("drive-release", "app_drive_release"),
            ("data-move", "app_data_move"),
            ("data-move-back", "app_data_move_back"),
            ("data-delete-old", "app_data_delete_old"),
            ("mirror-add", "app_mirror_add"),
            ("drive-replace-lost", "app_drive_replace_lost"),
            ("lost-files-restore", "app_lost_files_restore"),
            ("cloud-without-files", "app_cloud_without_files"),
            ("data-retry", "app_data_retry"),
            ("data-give-up", "app_data_give_up"),
        ] {
            let reply = post(
                &format!("/api/control/{path}"),
                &local,
                &here,
                "X-Neko-Token: t
",
                r#"{"kind":"photos","to":"d3"}"#,
            );
            let request = seen(&reply);
            assert_eq!(request["op"], op, "{reply}");
            assert_eq!(request["to"], "d3", "{reply}");
        }
        // The light of a drive bay: the mirror and the answer, and nothing that names a bay.
        for (path, op) in [
            ("drive-blink", "app_drive_blink"),
            ("drive-blink-stop", "app_drive_blink_stop"),
            ("drive-blink-seen", "app_drive_blink_seen"),
        ] {
            let reply = post(
                &format!("/api/control/{path}"),
                &local,
                &here,
                "X-Neko-Token: t\r\n",
                r#"{"array":"md-md0","seen":false,"slot":"/sys/x"}"#,
            );
            let request = seen(&reply);
            assert_eq!(request["op"], op, "{reply}");
            assert_eq!(request["array"], "md-md0", "{reply}");
            assert_eq!(request["seen"], false, "{reply}");
            assert!(request["slot"].is_null(), "{reply}");
        }
        // The Restore page's job reaches it with its fields; its look at the state has none.
        for (path, op, job) in [
            ("restore-start", "app_restore_start", Some("look")),
            ("restore-state", "app_restore_state", None),
        ] {
            let reply = post(
                &format!("/api/control/{path}"),
                &local,
                &here,
                "X-Neko-Token: t\r\n",
                r#"{"job":"look"}"#,
            );
            let request = seen(&reply);
            assert_eq!(request["op"], op, "{reply}");
            assert_eq!(request["job"].as_str(), job, "{reply}");
        }
        assert!(post("/api/control/media-delete", &local, &here, "", "{}").contains("\"E40\""));
        // Coded refusals keep their HTTP status.
        assert!(post(
            "/api/control/unlock",
            &local,
            &here,
            "",
            r#"{"pin":"0000"}"#
        )
        .starts_with("HTTP/1.1 403"));
        // Other sites, missing Origin, bad bodies and unknown actions are refused.
        assert!(
            post("/api/control/fan", &local, "https://evil.example", "", "{}").contains("\"E41\"")
        );
        // A form on another site sent as a page load (navigate) is a change all the same.
        let navigated = "Sec-Fetch-Site: cross-site
Sec-Fetch-Mode: navigate
Sec-Fetch-Dest: document
";
        assert!(post("/api/control/fan", &local, &here, navigated, "{}").contains("\"E41\""));
        let no_origin = send(format!(
            "POST /api/control/fan HTTP/1.1\r\nHost: {local}\r\nContent-Length: 2\r\n\r\n{{}}"
        ));
        assert!(no_origin.contains("\"E41\""), "{no_origin}");
        assert!(post("/api/control/fan", &local, &here, "", "[1]").contains("\"E42\""));
        // A body over MAX_BODY is refused from its Content-Length alone, before any of it is
        // read. The head is sent and the answer read before the body is: had the body been
        // sent with the head, the server would close with it unread, and that close can
        // reset the connection before the answer is read, making the test flaky.
        let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
        write!(
            s,
            "POST /api/control/fan HTTP/1.1\r\nHost: {local}\r\nOrigin: {here}\r\nSec-Fetch-Site: same-origin\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n",
            MAX_BODY + 1
        )
        .unwrap();
        let mut oversized = String::new();
        let _ = s.read_to_string(&mut oversized);
        assert!(
            oversized.starts_with("HTTP/1.1 400") && oversized.contains("\"E42\""),
            "got {oversized:?}"
        );
        // The body sent after the answer is not read: the connection is closed.
        let _ = s.write_all("x".repeat(MAX_BODY + 1).as_bytes());
        assert!(post("/api/control/format-disk", &local, &here, "", "{}").contains("\"E40\""));
        assert!(post("/api/status", &local, &here, "", "{}").contains("\"E42\""));
        // Reading what can be controlled is a plain GET.
        let status = send(format!(
            "GET /api/control HTTP/1.1\r\nHost: {local}\r\n\r\n"
        ));
        assert_eq!(seen(&status)["op"], "status");
        let _ = fs::remove_dir_all(&root);
    }

    /// The routes the owner may use without the PIN, each with the reason: (method, path,
    /// why). A path ending in "/" is followed by an id. The page's own files and the cats
    /// are open too (the same for everyone, and no readings in them).
    const OPEN: &[(&str, &str, &str)] = &[
        (
            "GET",
            "/api/status",
            "the readings the owner's devices are shown; no secret in them",
        ),
        ("GET", "/api/live", "live temperatures, load and fan speeds"),
        (
            "GET",
            "/api/processes",
            "the running programs' names, for the Processes page",
        ),
        (
            "GET",
            "/api/control",
            "fan and light state, the actions, and whether this browser is unlocked",
        ),
        ("GET", "/api/preferences", "the asker's own theme"),
        ("POST", "/api/preferences", "the asker's own theme"),
        ("POST", "/api/control/unlock", "the PIN check itself"),
        (
            "GET",
            "/api/ask/",
            "an Ask Neko answer, only to the session that asked (checked below)",
        ),
        (
            "GET",
            "/__fixture_metrics",
            "development fixture builds only, never installed",
        ),
    ];
    /// Open without the PIN on the server itself only, never to another device: the fans
    /// and the lights (the fans keep their floor and go to full speed when hot whatever is
    /// chosen). POST /api/control/<name>.
    const SERVER_ONLY: &[&str] = &[
        "fan",
        "fan-group",
        "fan-name",
        "detect",
        "detect-cancel",
        "light",
    ];
    /// The real control service on `socket`, with a PIN chosen.
    fn real_control(root: &Path, socket: &Path) {
        use crate::control::{answer_on, pin_record, Fans, Gate, Lighting, Service};
        let board = crate::fans::tests::Board::new("routes");
        let controller =
            crate::fans::Controller::new(crate::fans::discover(&board.hwmon()), Default::default());
        let config = root.join("control-config");
        let run_dir = root.join("control-run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let service = Service::new(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), crate::openrgb::tests::nowhere(), config),
            Gate::new(Some(pin_record("13572468", "salt"))),
            true,
        );
        let listener = std::os::unix::net::UnixListener::bind(socket).unwrap();
        answer_on(listener, service);
    }
    /// Every route the server answers: its lists (nothing outside them is handled).
    fn all_routes() -> Vec<(&'static str, String)> {
        let mut routes: Vec<(&'static str, String)> = ROUTES
            .iter()
            .chain(FIXTURE_ROUTES)
            .map(|&(method, path)| (method, path.to_string()))
            .chain(
                CONTROL_OPS
                    .iter()
                    .map(|o| ("POST", format!("/api/control/{}", o.0))),
            )
            .collect();
        routes.extend(ASSETS.iter().map(|a| ("GET", a.0.to_string())));
        routes.extend(asset_files().into_iter().filter_map(|file| {
            let path = format!("/{file}");
            cat_file(&path).map(|_| ("GET", path))
        }));
        routes
    }
    /// Every route the server answers (its lists: ROUTES, CONTROL_OPS and the page's files;
    /// nothing outside them is handled) is asked without an unlock, with a wrong one, from
    /// the server itself and from the owner's phone as Tailscale Serve passes it on. Each must
    /// be refused for the PIN (E43), unless OPEN or SERVER_ONLY above says why it is not: a
    /// new route fails here until someone decides.
    #[test]
    fn every_route_needs_the_pin_unless_it_is_listed_as_open() {
        let _one_ask = crate::assist::tests::SERIAL
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let root = crate::testkit::temp_dir().join(format!("neko-routes-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let socket = root.join("control.sock");
        real_control(&root, &socket);
        stand_in_tailscale(&root.join("tailscaled.sock"));
        let public = "neko.tail1234.ts.net";
        let port = test_server(root.clone(), &root, socket, Some(public));
        let routes = all_routes();
        let open = |method: &str, path: &str| {
            OPEN.iter().any(|&(m, p, _)| m == method && p == path)
                || ASSETS.iter().any(|a| a.0 == path)
                || cat_file(path).is_some()
        };
        let server_only = |path: &str| {
            path.strip_prefix("/api/control/")
                .is_some_and(|name| SERVER_ONLY.contains(&name))
        };
        // No reason is kept for a route that is gone.
        for (method, path, _) in OPEN {
            let fixture = *path == "/__fixture_metrics" && !cfg!(feature = "test-fixtures");
            assert!(
                fixture || routes.iter().any(|(m, p)| m == method && p == path),
                "{method} {path}"
            );
        }
        for name in SERVER_ONLY {
            assert!(CONTROL_OPS.iter().any(|o| o.0 == *name), "{name}");
        }
        let local = format!("127.0.0.1:{port}");
        let tailnet = format!("{public}:{PUBLIC_PORT}");
        // A token of the right length that no unlock ever gave out.
        let wrong = format!("X-Neko-Token: {}\r\n", "0".repeat(48));
        let forwarded = format!("X-Forwarded-For: 100.64.0.7\r\nX-Forwarded-Host: {tailnet}\r\nTailscale-User-Login: amy@example.com\r\n");
        let callers = [
            ("the server itself, no unlock", &local, String::new(), false),
            (
                "the server itself, a wrong unlock",
                &local,
                wrong.to_string(),
                false,
            ),
            (
                "the owner's phone, no unlock",
                &tailnet,
                forwarded.clone(),
                true,
            ),
            (
                "the owner's phone, a wrong unlock",
                &tailnet,
                format!("{forwarded}{wrong}"),
                true,
            ),
        ];
        let mut opened = vec![];
        for (method, route) in &routes {
            let path = match route.strip_suffix('/') {
                Some(prefix) => format!("{prefix}/an-id"),
                None => route.clone(),
            };
            for (who, host, headers, remote) in &callers {
                if open(method, route) || (!remote && server_only(route)) {
                    continue;
                }
                let origin = if *remote { "https" } else { "http" };
                let body = if *method == "POST" { "{}" } else { "" };
                let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
                if *remote {
                    passed_on(&root, &s, 0);
                }
                write!(
                    s,
                    "{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: {origin}://{host}\r\nSec-Fetch-Site: same-origin\r\nContent-Type: application/json\r\n{headers}Content-Length: {}\r\n\r\n{body}",
                    body.len()
                )
                .unwrap();
                let mut answer = String::new();
                let _ = s.read_to_string(&mut answer);
                if !(answer.starts_with("HTTP/1.1 403") && answer.contains("\"E43\"")) {
                    let first = answer.lines().next().unwrap_or("no answer");
                    opened.push(format!("{method} {path} ({who}): {first}"));
                }
            }
        }
        assert!(
            opened.is_empty(),
            "answered without the PIN, and not listed as open:\n{}",
            opened.join("\n")
        );
        // The open Ask Neko answers go to the session that asked alone.
        let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
        passed_on(&root, &s, 0);
        write!(
            s,
            "GET /api/ask/an-id HTTP/1.1\r\nHost: {tailnet}\r\n{forwarded}{wrong}\r\n"
        )
        .unwrap();
        let mut answer = String::new();
        let _ = s.read_to_string(&mut answer);
        assert!(answer.contains("\"E40\""), "{answer}");
        let _ = fs::remove_dir_all(&root);
    }
    /// Who is asking, as the request and the connection tell it: what the case is, the
    /// device's address, and the account that made the connection.
    const STRANGERS: &[(&str, &str, u32)] = &[
        ("another person in the same network", RELATIVE, 0),
        ("a device shared in", SHARED_IN, 0),
        ("a tagged device", TAGGED, 0),
        ("a device Tailscale does not know", UNKNOWN, 0),
        ("no address at all", "", 0),
        (
            "a program on the server with the phone's address",
            PHONE,
            1000,
        ),
    ];
    /// Every route, and some that do not exist, asked by everyone who is not the owner: all get the same refusal, so nothing about the server
    /// or its routes shows.
    #[test]
    fn everyone_but_the_owner_gets_the_same_refusal_on_every_route() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-strangers-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        fs::write(root.join("index.html"), "the page").unwrap();
        fs::write(
            root.join("status.json"),
            r#"{"format":"neko-dashboard-v1","containers":{}}"#,
        )
        .unwrap();
        let socket = root.join("control.sock");
        stand_in_control(&socket);
        let public = "neko.tail1234.ts.net";
        let port = test_server(root.clone(), &root, socket, Some(public));
        let host = format!("{public}:{PUBLIC_PORT}");
        let ask = |method: &str, path: &str, address: &str, uid: u32| {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            passed_on(&root, &s, uid);
            let body = if method == "POST" {
                r#"{"pin":"1234"}"#
            } else {
                ""
            };
            // Sent at once: the server may answer and close before a body sent apart.
            let request = format!(
                "{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: https://{host}\r\nSec-Fetch-Site: same-origin\r\nX-Forwarded-For: {address}\r\nX-Forwarded-Host: {host}\r\nTailscale-User-Login: {OWNER_LOGIN}\r\nX-Neko-Token: {}\r\nContent-Length: {}\r\n\r\n{body}",
                "0".repeat(48),
                body.len()
            );
            s.write_all(request.as_bytes()).unwrap();
            let mut answer = String::new();
            let _ = s.read_to_string(&mut answer);
            answer
        };
        // Tailscale does not answer yet: nobody but the server itself is let in.
        for path in ["/", "/api/status"] {
            assert!(refused(path, false, &ask("GET", path, PHONE, 0)), "{path}");
        }
        stand_in_tailscale(&root.join("tailscaled.sock"));
        let mut routes = all_routes();
        for path in ["/nope", "/api/nope", "/api/control/nope"] {
            routes.extend([("GET", path.to_string()), ("POST", path.to_string())]);
        }
        routes.push(("DELETE", "/api/status".to_string()));
        for (who, address, uid) in STRANGERS {
            for (method, path) in &routes {
                let answer = ask(method, path, address, *uid);
                assert!(
                    refused(path, *address == RELATIVE, &answer),
                    "{method} {path} ({who}): {answer}"
                );
            }
        }
        // The owner's own devices go on as before, with no extra step.
        // So do those of a person the owner added.
        for device in [PHONE, TABLET, ADDED_DEVICE] {
            assert!(ask("GET", "/", device, 0).ends_with("the page"));
            assert!(ask("GET", "/api/status", device, 0).starts_with("HTTP/1.1 200"));
        }
        let _ = fs::remove_dir_all(&root);
    }
    /// Whether `answer` is the refusal everyone but the owner gets for `path`, to the letter:
    /// one for the pages and one for /api/, whatever was asked for. `neighbour`: the page has
    /// its one line more.
    fn refused(path: &str, neighbour: bool, answer: &str) -> bool {
        let page = strangers_page(neighbour);
        let (mime, body) = if path.starts_with("/api/") {
            (
                "application/json",
                r#"{"error":"E49","message":"Only the owner can see this"}"#,
            )
        } else {
            ("text/html; charset=utf-8", page.as_str())
        };
        let head = format!(
            "HTTP/1.1 403 Forbidden\r\nContent-Type: {mime}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nContent-Security-Policy: {CSP}\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nConnection: close",
            body.len()
        );
        answer == format!("{head}\r\n\r\n{body}")
    }
    /// The page for everyone else names neither the program nor anything on the server, and
    /// a request that cannot be read gets it too.
    #[test]
    fn the_page_for_everyone_else_says_nothing_about_the_server() {
        let said = strangers_page(true).to_lowercase();
        assert!(said.contains("ask the owner to add you under settings"));
        assert!(!strangers_page(false).contains("Settings"));
        assert!(!said.contains("{more}"));
        for word in [
            "neko",
            "version",
            "drive",
            "backup",
            "jellyfin",
            "immich",
            "src=",
            "href=",
            "dashboard",
        ] {
            assert!(!said.contains(word), "{word}");
        }
        assert!(!said.contains(env!("CARGO_PKG_VERSION")));
        let root =
            crate::testkit::temp_dir().join(format!("neko-unread-head-{}", std::process::id()));
        let port = test_server(root.clone(), &root, root.join("control.sock"), None);
        let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
        s.write_all(b"GET / nonsense\r\n\r\n").unwrap();
        let mut answer = String::new();
        let _ = s.read_to_string(&mut answer);
        assert!(refused("/", false, &answer), "{answer}");
    }
    /// The dashboard's Tailscale name without Tailscale, and a name that is not the
    /// dashboard's: not the server's own address, so not the server itself.
    #[test]
    fn a_request_from_this_computer_uses_the_servers_own_address() {
        let root = crate::testkit::temp_dir().join(format!("neko-address-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let public = "neko.tail1234.ts.net";
        let port = test_server(root.clone(), &root, root.join("control.sock"), Some(public));
        for host in [
            format!("{public}:{PUBLIC_PORT}"),
            "evil.example".to_string(),
        ] {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            write!(s, "GET /api/live HTTP/1.1\r\nHost: {host}\r\n\r\n").unwrap();
            let mut answer = String::new();
            let _ = s.read_to_string(&mut answer);
            assert!(answer.contains("\"E41\""), "{host}: {answer}");
        }
        let _ = fs::remove_dir_all(&root);
    }
    /// A request over MAX_BODY sent the way a browser sends it, head and body together (a
    /// long log pasted into Ask Neko): the refusal (400, E42) reaches the client, not a
    /// reset connection that the page would show as "Can't reach the server".
    #[test]
    fn an_oversized_body_sent_whole_still_gets_its_refusal() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-oversized-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let port = test_server(root.clone(), &root, root.join("control.sock"), None);
        let local = format!("127.0.0.1:{port}");
        // Over MAX_BODY by a byte and by far, and a body sent in chunks (refused too).
        let x = |n: usize| "x".repeat(n);
        for (what, length, body) in [
            (
                "one byte over",
                format!("Content-Length: {}", MAX_BODY + 1),
                x(MAX_BODY + 1),
            ),
            (
                "64 KiB",
                format!("Content-Length: {}", 64 * 1024),
                x(64 * 1024),
            ),
            (
                "chunked",
                "Transfer-Encoding: chunked".to_string(),
                format!("10000\r\n{}\r\n0\r\n\r\n", x(0x10000)),
            ),
        ] {
            let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
            s.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
            // The client acknowledges what it gets a little later, as one over Wi-Fi or
            // Tailscale does: the answer's body then waits in the server to be sent (its
            // head is not acknowledged yet), and a reset at the close would throw it away.
            crate::testkit::slow_acks(&s);
            let _ = write!(
                s,
                "POST /api/control/ask HTTP/1.1\r\nHost: {local}\r\nOrigin: http://{local}\r\nSec-Fetch-Site: same-origin\r\nContent-Type: application/json\r\n{length}\r\n\r\n{body}"
            );
            // The client reads only after the server has answered and closed.
            thread::sleep(Duration::from_millis(300));
            let mut out = Vec::new();
            let read = s.read_to_end(&mut out);
            let out = String::from_utf8_lossy(&out);
            assert!(
                out.starts_with("HTTP/1.1 400") && out.contains("\"E42\""),
                "{what}: {read:?}, got {out:?}"
            );
        }
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn the_snapshot_is_checked_to_be_the_collectors() {
        let root = crate::testkit::temp_dir().join(format!("neko-snapshot-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let server = Server {
            assets: root.clone(),
            status: root.join("status.json"),
            control: root.join("control.sock"),
            port: 1,
            public: None,
            live: Mutex::new(Live::default()),
            door: closed_door(),
            prefs: None,
        };
        assert_eq!(server.snapshot().unwrap_err(), "E10", "no snapshot yet");
        for wrong in [
            "not json",
            "[1, 2]",
            r#"{"format": "neko-dashboard-v0"}"#,
            r#"{"cpu": 1}"#,
        ] {
            fs::write(&server.status, wrong).unwrap();
            assert_eq!(server.snapshot().unwrap_err(), "E11", "{wrong}");
        }
        fs::write(
            &server.status,
            r#"{"format": "neko-dashboard-v1", "cpu": 1}"#,
        )
        .unwrap();
        let (bytes, value) = server.snapshot().unwrap();
        assert_eq!(value["cpu"], 1);
        assert_eq!(bytes, fs::read(&server.status).unwrap());
        fs::remove_file(&server.status).unwrap();
        fs::create_dir(&server.status).unwrap();
        assert_eq!(
            server.snapshot().unwrap_err(),
            "E11",
            "there, but unreadable"
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn containers_come_from_the_snapshot_with_their_services() {
        let status = json!({
            "containers": {"abc123def456": "jellyfin", "0123456789ab": "immich", "bad": 7},
            "container_services": {"abc123def456": "jellyfin", "0123456789ab": "immich-server"}
        });
        let found = containers(&status);
        assert_eq!(found.len(), 2, "{found:?}");
        assert_eq!(
            found["abc123def456"],
            ("jellyfin".to_string(), "jellyfin".to_string())
        );
        assert_eq!(
            found["0123456789ab"],
            ("immich".to_string(), "immich-server".to_string())
        );
        let unnamed = containers(&json!({"containers": {"abc123def456": "jellyfin"}}));
        assert_eq!(
            unnamed["abc123def456"],
            ("jellyfin".to_string(), String::new())
        );
        assert!(containers(&json!({})).is_empty());
    }
    #[test]
    fn nvidia_figures_expire_at_two_intervals_plus_thirty_seconds() {
        let telemetry = json!([{"bus":"00000000:01:00.0","percent":23.0}]);
        let percent = |interval: Option<u64>, now: f64| {
            let mut value = json!({"gpus":[{"id":"0000:01:00.0","percent":null}]});
            let mut status = json!({"generated_at":1000.0,"gpu_telemetry":telemetry});
            if let Some(seconds) = interval {
                status["collect_interval"] = json!(seconds);
            }
            merge_nvidia(&mut value, &status, now);
            value["gpus"][0]["percent"].clone()
        };
        assert_eq!(
            percent(None, 1149.0),
            23.0,
            "within two minutes and thirty seconds"
        );
        assert!(percent(None, 1151.0).is_null(), "a second too late");
        assert_eq!(percent(Some(30), 1089.0), 23.0);
        assert!(percent(Some(30), 1091.0).is_null());
        assert_eq!(
            percent(None, 941.0),
            23.0,
            "a clock a minute behind the collector"
        );
        assert!(
            percent(None, 939.0).is_null(),
            "a snapshot from the future is not live"
        );
        // Cards are matched by the last twelve characters of their bus address.
        let mut value =
            json!({"gpus":[{"id":"0000:02:00.0","percent":null},{"id":"short","percent":null}]});
        merge_nvidia(
            &mut value,
            &json!({"generated_at":1000.0,"gpu_telemetry":[{"bus":"00000000:01:00.0","percent":23.0},{"bus":"short","percent":9.0}]}),
            1000.0,
        );
        assert!(value["gpus"][0]["percent"].is_null());
        assert!(value["gpus"][1]["percent"].is_null());
    }
    #[test]
    fn tailscale_names_and_error_sentences_have_limits() {
        let name = |n: usize| {
            format!(
                "{}.{}.{}.{}.ts.net",
                "a".repeat(63),
                "b".repeat(63),
                "c".repeat(63),
                "d".repeat(n)
            )
        };
        assert_eq!(name(54).len(), 253);
        assert!(valid_public(&name(54)));
        assert!(!valid_public(&name(55)), "longer than a host name may be");
        assert_eq!(error_message("E10"), error_entry("E10").2);
        assert!(error_message("E10").len() > 10);
        assert_eq!(error_message("no such code"), ERRORS[0].2);
    }
}

/// Tests of the gatherer's two steps.
#[cfg(test)]
mod split_tests {
    use super::*;

    /// A connection with nothing to read yet (the read would block) keeps waiting for its
    /// request; it is not closed.
    #[test]
    fn a_connection_with_nothing_yet_keeps_waiting() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let _client = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        let (stream, _) = listener.accept().unwrap();
        stream.set_nonblocking(true).unwrap();
        let (tx, rx) = mpsc::sync_channel(1);
        let p = Pending {
            stream,
            buf: Vec::new(),
            accepted: Instant::now(),
        };
        let p = read_more(p, true, &tx).expect("still waiting");
        assert!(p.buf.is_empty());
        assert!(rx.try_recv().is_err());
    }

    /// Every new connection from this PC is kept, each waiting for its request.
    #[test]
    fn every_new_connection_is_kept() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        listener.set_nonblocking(true).unwrap();
        let address = listener.local_addr().unwrap();
        let _clients: Vec<_> = (0..3)
            .map(|_| TcpStream::connect(address).unwrap())
            .collect();
        let mut pending = VecDeque::new();
        let start = Instant::now();
        while pending.len() < 3 && start.elapsed() < Duration::from_secs(2) {
            accept_new(&listener, &mut pending);
        }
        assert_eq!(pending.len(), 3);
    }

    #[test]
    fn take_back_is_given_the_cards_the_page_showed() {
        let body = json!({"set": "s", "numbers": [1, 2], "pin": "1"});
        let request = control_request("cards_take_back", &body, &Who::default(), None);
        assert_eq!(
            (&request["set"], &request["numbers"]),
            (&json!("s"), &json!([1, 2]))
        );
        let other = control_request("cards_list", &body, &Who::default(), None);
        assert!(other.get("numbers").is_none());
    }

    #[test]
    fn every_field_the_nest_page_reads_is_passed_on() {
        // The page code (nest/page.rs) reads request["..."]; a field not in NEST_FIELDS
        // never reaches it from a real browser, though its own tests (which call it
        // directly) pass.
        // The family library's requests are read in nest/library.rs.
        let page = [
            include_str!("nest/page.rs"),
            include_str!("nest/library.rs"),
        ]
        .concat();
        let read: std::collections::BTreeSet<&str> = page
            .split("request[\"")
            .skip(1)
            .filter_map(|rest| rest.split('"').next())
            .collect();
        for field in read {
            assert!(
                NEST_FIELDS.contains(&field),
                "the page reads {field}, which is not passed on"
            );
        }
    }
}
