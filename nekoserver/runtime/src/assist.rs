//! Ask Neko (ASSISTANT.md): the dashboard's assistant page asks the AI assistant, a
//! language model that Ollama runs on this PC (modules/assistant.py installs it).
//!
//! How it stays out of the way: Ollama is asked on 127.0.0.1 only, one question at a
//! time, with a time limit; anything wrong with it ("not available right now", and why)
//! is said on the page and nowhere else. Nothing here is called by setup, the backups,
//! the updates or the recovery menu.
//!
//! What the model is given: the question, a short summary of the dashboard's readings,
//! and for an attention item its own text and the last lines of its service's log, with
//! passwords, keys, tokens, cookies, e-mail addresses and NekoServer's own secrets taken
//! out first (redact). It can change nothing: it may name one repair from a fixed list
//! (REPAIRS), which the runtime checks again, the page shows, and the person approves
//! with the PIN; for a NekoServer bug it writes a report for the person to read.

use crate::{
    apps, collect, common,
    words::{counted, filled, listed, sentences, How, Technical},
};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

/// Ollama, on this PC only (compose/assistant.yaml publishes it on 127.0.0.1).
pub const OLLAMA: &str = "127.0.0.1:11434";
/// What setup wrote about the assistant (modules/assistant.py report), on the app SSD.
const REPORT: &str = "reports/assistant.json";
/// The markers the model is told to write (the system prompt): the line naming a repair
/// (`suggested`) and the start of a bug report, which the dashboard looks for too
/// (app.js ASK_ACTION, ASK_BUG_REPORT). A protocol, never reworded or translated, also
/// when the prompt around them is.
const ACTION_MARKER: &str = "ACTION:";
const BUG_REPORT_MARKER: &str = "BUG REPORT:";
/// The collector's readings, which the summary is made from.
pub const STATUS: &str = "/run/nekoserver-dashboard/status.json";
/// The longest question taken, and the longest answer asked for.
pub(crate) const QUESTION_CHARS: usize = 500;
const ANSWER_TOKENS: u64 = 700;
/// How many log lines of an attention item's service are read, and how much of them is kept.
const LOG_LINES: &str = "40";
const LOG_CHARS: usize = 6000;
const SUMMARY_CHARS: usize = 5000;
/// How many attention items are given with their own words (the rest by title), and how
/// much of those words: the longest the collector writes say what to do in about 500.
const DETAILED_ALERTS: usize = 5;
const DETAIL_CHARS: usize = 500;
/// How long an answer may take: the first words may take a while (the model is loaded
/// into memory first); after that a pause of `next`, or the whole answer taking longer
/// than `total`, ends it. When the page has not asked for it for `abandon` (it was
/// closed), it is given up too, so the model stops working.
pub struct Limits {
    pub first: Duration,
    pub next: Duration,
    pub total: Duration,
    pub abandon: Duration,
}
pub const LIMITS: Limits = Limits {
    first: Duration::from_secs(150),
    next: Duration::from_secs(60),
    total: Duration::from_secs(180),
    abandon: Duration::from_secs(15),
};
/// Said when Ollama cannot answer, before the reason.
pub const NOT_AVAILABLE: &str = "Ask Neko is not available right now";
/// Said instead, before the reason, when Neko answered but the answer is not whole: it
/// did answer, so "not available" would be wrong.
pub const ANSWER_CUT: &str = "Neko's answer was cut off";

/// The repairs Neko may suggest: each one an operation the
/// dashboard already has, run only after the person approves it with the PIN.
pub const REPAIRS: [&str; 4] = ["restart_app", "update_check", "update_app", "run_job"];
/// The backups "run_job" may start: (the dashboard's id, its service, a warning to show).
pub const JOBS: [(&str, &str, &str); 4] = [
    (
        "applications",
        "nekoserver-app-backup.service",
        "The media apps pause for a few minutes while they are copied.",
    ),
    ("host", "nekoserver-host-backup.service", ""),
    ("database", "nekoserver-immich-db-backup.service", ""),
    ("external", "nekoserver-photo-backup.service", ""),
];

/* ---------- secrets out ---------- */

/// `text` with every secret taken out: values of settings named like a password, key,
/// token, secret or cookie; a password written out in a sentence ("my password is X");
/// "Bearer ..." credentials; Tailscale keys; a password in an address; e-mail
/// addresses; long random strings (keys, tokens, IDs); and each of
/// `known` (NekoServer's own secrets, see known_secrets) wherever it appears.
pub fn redact(text: &str, known: &[String]) -> String {
    let mut out = text.to_string();
    // The longest first: a secret that holds a shorter one (an app's login inside another
    // app's password) would otherwise be cut where the shorter one was, its rest left in.
    let mut known: Vec<&String> = known.iter().filter(|v| v.chars().count() >= 6).collect();
    known.sort_by_key(|v| std::cmp::Reverse(v.len()));
    for value in known {
        out = out.replace(value.as_str(), "<removed>");
    }
    for (pattern, with) in PATTERNS.iter() {
        out = pattern.replace_all(&out, *with).into_owned();
    }
    let out = said_in_words(&out);
    LONG.replace_all(&out, |m: &regex::Captures| {
        let found = &m[0];
        // Keys, tokens and IDs are random: many digits among the letters. Long words
        // with dashes (a service's name) have few or none, and stay.
        if found.bytes().filter(u8::is_ascii_digit).count() >= 6 {
            "<removed>".to_string()
        } else {
            found.to_string()
        }
    })
    .into_owned()
}
/// A word that names a secret a person may write out in a sentence.
static SECRET_WORD: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(r"(?i)\b(?:pass(?:word|wd|phrase|code)s?|pin)\b").unwrap()
});
static WORDS: std::sync::LazyLock<regex::Regex> =
    std::sync::LazyLock::new(|| regex::Regex::new(r"\S+").unwrap());
/// Words that follow "the password is" (or "to") in ordinary sentences and log lines,
/// and so are not the secret itself, as in "is wrong", "is required", "to Jellyfin", "to log in".
/// Anything else there is taken out: a word too many removed costs little, a password
/// left in a report that is shared costs much.
#[rustfmt::skip]
const ORDINARY: &[&str] = &[
    "a", "an", "the", "my", "your", "our", "his", "her", "their", "its", "this", "that", "it",
    "not", "no", "never", "wrong", "incorrect", "invalid", "correct", "right", "valid",
    "required", "needed", "missing", "empty", "blank", "set", "unset", "saved", "stored", "kept",
    "shown", "hidden", "changed", "reset", "expired", "old", "new", "different", "same", "too",
    "very", "also", "still", "now", "there", "here", "in", "on", "at", "for", "to", "from", "by",
    "with", "of", "and", "or", "but", "if", "when", "what", "where", "which", "who", "why", "how",
    "refused", "rejected", "accepted", "denied", "working", "broken", "fine", "ok", "okay",
    "good", "bad", "weak", "strong", "short", "long", "unknown", "known", "lost", "forgotten",
    "gone", "being", "been", "asked", "used", "safe", "secure", "secret", "something", "nothing",
    "anything", "protected", "encrypted", "hashed", "written", "printed", "given", "sent",
    "removed", "log", "sign", "get", "access", "open", "enter", "continue", "login", "use",
    "jellyfin", "immich", "nextcloud", "navidrome", "sonarr", "radarr", "bazarr", "prowlarr", "seerr",
    "qbittorrent", "tailscale", "nekoserver", "neko", "dashboard", "server", "nas", "app",
    "apps", "account", "admin", "user", "root", "wifi", "router",
];

/// `text` without a password (passphrase, passcode, PIN) written out in a sentence:
/// "my password is X", "I changed the password to X", "the password to Jellyfin is X",
/// "the PIN was 1234". The settings form ("password: X", "password=X") is one of
/// PATTERNS. Ordinary sentences stay as they are ("the password is wrong").
fn said_in_words(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut done = 0;
    for name in SECRET_WORD.find_iter(text) {
        if name.start() < done {
            continue; // inside a value already taken out
        }
        // "pin" in small letters is also a verb ("pin to core 3"): only "PIN is ...".
        let noun_only = name.as_str() == "pin";
        let line = text[name.end()..]
            .find('\n')
            .unwrap_or(text.len() - name.end());
        let tail = &text[name.end()..name.end() + line];
        if let Some((from, to)) = value_in_words(tail, noun_only) {
            out.push_str(&text[done..name.end() + from]);
            out.push_str("<removed>");
            done = name.end() + to;
        }
    }
    out.push_str(&text[done..]);
    out
}

/// Where the secret's value is in the words after its name (`tail`, to the end of the
/// line), or None when what follows is an ordinary sentence.
fn value_in_words(tail: &str, noun_only: bool) -> Option<(usize, usize)> {
    let words: Vec<regex::Match> = WORDS.find_iter(tail).take(8).collect();
    // A word without its quotes and punctuation, in small letters.
    let plain = |i: usize| {
        words.get(i).map(|w| {
            w.as_str()
                .trim_matches(|c: char| !c.is_alphanumeric())
                .to_lowercase()
        })
    };
    // A word in quotation marks is a value, whatever it says.
    let quoted = |i: usize| {
        words
            .get(i)
            .is_some_and(|w| w.as_str().starts_with(['"', '\'', '\u{201c}']))
    };
    let ordinary = |i: usize| {
        !quoted(i) && plain(i).is_none_or(|w| w.is_empty() || ORDINARY.contains(&w.as_str()))
    };
    let is = |i: usize| plain(i).is_some_and(|w| matches!(w.as_str(), "is" | "was" | "are" | "as"));
    let first = plain(0)?;
    let mut at = if is(0) {
        1
    } else if !noun_only && matches!(first.as_str(), "for" | "to" | "of" | "on" | "in" | "at") {
        if first == "to" && !ordinary(1) {
            // "I changed the password to X". With a name nobody knows here ("the password
            // to plex is X") either word may be the password: both go.
            let (from, to) = whole_value(tail, &words, 1)?;
            let after = (is(2) && !ordinary(3))
                .then(|| whole_value(tail, &words, 3))
                .flatten();
            return Some((from, after.map_or(to, |(_, end)| end)));
        }
        // "the password to Jellyfin is X", "the password for the NAS was X"
        (1..=4).find(|i| is(*i))? + 1
    } else {
        return None;
    };
    while plain(at).is_some_and(|w| {
        matches!(
            w.as_str(),
            "now" | "still" | "currently" | "just" | "set" | "to"
        )
    }) {
        at += 1;
    }
    if ordinary(at) {
        return None;
    }
    whole_value(tail, &words, at)
}

/// The value that starts at word `at`: that word, or, when it opens a quotation that
/// closes later on the line, everything up to the closing mark (a passphrase of several
/// words).
fn whole_value(tail: &str, words: &[regex::Match], at: usize) -> Option<(usize, usize)> {
    let word = words.get(at)?;
    let mut end = word.end();
    let opens = word
        .as_str()
        .chars()
        .next()
        .filter(|c| matches!(c, '"' | '\'' | '\u{201c}'));
    if let Some(open) = opens {
        let close = if open == '\u{201c}' { '\u{201d}' } else { open };
        let closed_here = word.as_str()[open.len_utf8()..].contains(close);
        if let (false, Some(n)) = (closed_here, tail[word.end()..].find(close)) {
            end = word.end() + n + close.len_utf8();
        }
    }
    Some((word.start(), end))
}

/// Long strings that may be keys or tokens (never with "/", so a folder path stays).
static LONG: std::sync::LazyLock<regex::Regex> =
    std::sync::LazyLock::new(|| regex::Regex::new(r"\b[A-Za-z0-9+=_-]{32,}").unwrap());
static PATTERNS: std::sync::LazyLock<Vec<(regex::Regex, &str)>> = std::sync::LazyLock::new(|| {
    [
            // A password in an address: https://user:password@host
            (
                r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@",
                "${1}<removed>@",
            ),
            // Authorization: Bearer ..., Basic ...
            (
                r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}",
                "$1 <removed>",
            ),
            // Cookie and Set-Cookie headers, whole.
            (r"(?im)\b((?:set-)?cookie)\s*[:=][^\n]*", "$1: <removed>"),
            // Tailscale auth keys and API keys.
            (r"\btskey-[A-Za-z0-9-]+", "<removed>"),
            // name=value, name: value and "name": "value" for names that say secret. Not
            // "Auth" or "Session" (log lines say "Auth: Auth-Success", "SessionManager:
            // Sending..."): their secret values are caught by Bearer, cookies, the
            // random-string rule and NekoServer's own saved secrets. A value in quotes is
            // taken out up to its closing quote (or the line's end), so a passphrase of
            // several words ("password: \"correct horse battery\"") goes whole.
            (
                r#"(?i)\b([a-z0-9_.-]*(?:pass(?:word|wd|phrase)?|secret|token|api[_-]?key|private[_-]?key|access[_-]?key)[a-z0-9_.-]*)("?\s*[=:]\s*)(?:"[^"\n]*"?|'[^'\n]*'?|\x{201c}[^\x{201d}\n]*\x{201d}?|[^\s",;&]+)"#,
                "$1$2<removed>",
            ),
            // A password named in another language (German, Spanish, French, Dutch,
            // Portuguese, Hebrew with its joined "the"/"and" prefixes, Russian). After ":" or
            // "=" any value goes; after the language's "is" only one with a digit or a symbol
            // in it: an ordinary word there ("Mein Passwort ist falsch?") is a sentence.
            (
                r#"(?i)\b((?:pass|kenn)wort|contrase(?:ñ|n)a|mot de passe|wachtwoord|senha|[הוש]?סיסמ[הא]|пароль)(\s*[:=]\s*(?:"[^"\n]*"?|'[^'\n]*'?|[^\s",;&]+)|\s+(?:ist|es|est|is|é|היא|הוא|זה|это)\s+[^\s",;&]*[\p{N}\p{S}@#%*_\-][^\s",;&]*)"#,
                "$1 <removed>",
            ),
            // E-mail addresses.
            (
                r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                "<e-mail removed>",
            ),
            // Login tokens made of three dotted parts (JWT).
            (
                r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
                "<removed>",
            ),
        ]
        .into_iter()
        .map(|(p, with)| (regex::Regex::new(p).unwrap(), with))
        .collect()
});

/// A setting's name that says its value is a secret.
static SECRET_NAME: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(r"(?i)(pass|secret|key|token|salt|api)").unwrap()
});

/// NekoServer's own secrets, to take out of anything the model sees: everything kept in
/// its secrets folders (the app logins, the dashboard PIN, the shared folders' password,
/// the download VPN's login, the keys it keeps, a Family Nest's pairing), every secret
/// value in an app's private Compose .env, and the addresses with a key in them (the
/// phone alerts' topic and token, the outage monitor).
pub fn known_secrets(cfg: &Value, data: &Path) -> Vec<String> {
    let private = ["notifications", "heartbeat"].map(|k| common::shared("private_settings", k));
    known_secrets_with(cfg, data, &private.map(Path::new))
}

fn known_secrets_with(cfg: &Value, data: &Path, private: &[&Path]) -> Vec<String> {
    let mut found = vec![];
    // Every file in the folders where secrets are kept, not a list of the secrets: one
    // kept there later is taken out too, without anyone having to name it here.
    for folder in common::shared_list(&["secrets", "folders"]) {
        saved_secrets(&data.join(folder), SECRETS_DEPTH, &mut found);
    }
    // The logins' stores name their secrets by what they are for, not by a name that says
    // secret: each app's login, and every one of the server's own secrets beside them
    // (the dashboard PIN, the shared folders' password, and any added there later).
    for store in ["accounts", "newer_accounts"] {
        let logins = common::json(&data.join(common::shared("secrets", store)), 128_000);
        for entry in logins["apps"].as_object().into_iter().flatten() {
            for key in ["password", "username"] {
                if let Some(v) = entry.1[key].as_str() {
                    found.push(v.to_string());
                }
            }
        }
        let others = logins["others"].as_object().into_iter().flatten();
        found.extend(others.filter_map(|(_, v)| v.as_str()).map(str::to_string));
    }
    for env in std::fs::read_dir(data.join("compose"))
        .into_iter()
        .flatten()
        .flatten()
    {
        let text = std::fs::read_to_string(env.path().join(".env")).unwrap_or_default();
        found.extend(secret_lines(&text));
    }
    for (section, key) in [
        ("notifications", "endpoint"),
        ("heartbeat", "url"),
        ("heartbeat", "endpoint"),
    ] {
        if let Some(v) = cfg[section][key].as_str() {
            found.push(v.to_string());
        }
    }
    // Setup keeps the addresses it was given in root-only files of their own, not in the
    // settings (which name one only while it is being switched). Read only; a file not
    // there (alerts or the monitor never set up) has nothing to add.
    for file in private {
        let saved = common::json(file, 64000);
        for key in ["endpoint", "token"] {
            if let Some(v) = saved[key].as_str() {
                found.push(v.to_string());
            }
        }
    }
    found.retain(|v| v.chars().count() >= 6);
    found
}

/// How many folders down the secrets folders are read (the logins' store is one down),
/// and the largest file read there: a secret is short, a bigger file is something else.
const SECRETS_DEPTH: usize = 3;
const SECRET_FILE_BYTES: usize = 64_000;

/// The secrets in the files of `folder` and of the folders in it, `depth` levels down: in
/// a JSON file the text values whose name says secret, in a file of one line the line (a
/// key, the VPN's login), in any other file each line name=value whose name says secret
/// (a WireGuard file's keys). Links are not followed.
fn saved_secrets(folder: &Path, depth: usize, found: &mut Vec<String>) {
    for entry in std::fs::read_dir(folder).into_iter().flatten().flatten() {
        let (path, Ok(kind)) = (entry.path(), entry.file_type()) else {
            continue;
        };
        if kind.is_dir() && depth > 0 {
            saved_secrets(&path, depth - 1, found);
        }
        if !kind.is_file() {
            continue;
        }
        let Ok(bytes) = common::bytes(&path, SECRET_FILE_BYTES) else {
            continue;
        };
        let text = String::from_utf8_lossy(&bytes);
        let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
        match serde_json::from_str::<Value>(&text) {
            // Only an object or a list: a key of digits alone reads as a JSON number.
            Ok(value) if value.is_object() || value.is_array() => named_secrets(&value, found),
            _ if lines.len() == 1 => found.push(lines[0].trim().to_string()),
            _ => found.extend(secret_lines(&text)),
        }
    }
}

/// The text values in `value`, at any depth, whose name says secret.
fn named_secrets(value: &Value, found: &mut Vec<String>) {
    match value {
        Value::Object(fields) => {
            for (name, v) in fields {
                match v.as_str() {
                    Some(text) if SECRET_NAME.is_match(name) => found.push(text.to_string()),
                    _ => named_secrets(v, found),
                }
            }
        }
        Value::Array(items) => items.iter().for_each(|v| named_secrets(v, found)),
        _ => {}
    }
}

/// The values of the lines name=value in `text` whose name says secret. Only those: the
/// rest (DB_USERNAME=postgres, the folders, the timezone, the image version, a WireGuard
/// file's address) are what a log line names and a person needs to read.
fn secret_lines(text: &str) -> Vec<String> {
    text.lines()
        .filter_map(|line| line.split_once('='))
        .filter(|(name, _)| SECRET_NAME.is_match(name))
        .map(|(_, value)| value.trim().trim_matches('"').to_string())
        .collect()
}

/* ---------- what the model is given ---------- */

/// The assistant is set up here: chosen in setup, and its model named in its report.
pub fn model(cfg: &Value, data: &Path) -> Option<String> {
    if cfg["assistant"]["wanted"] != true {
        return None;
    }
    let report = common::json(&data.join(REPORT), 64000);
    report["model"].as_str().map(str::to_string)
}

/// How many threads the model may answer with: the processor share setup gave it ("cpus"
/// in its report, half the cores). Ollama would otherwise start one per core, and with
/// only half of them allowed its threads wait for each other at every step, which makes
/// answers many times slower.
pub fn threads(data: &Path) -> u64 {
    let report = common::json(&data.join(REPORT), 64000);
    let cpus = &report["cpus"];
    cpus.as_u64()
        .or_else(|| cpus.as_str().and_then(|c| c.trim().parse().ok()))
        .unwrap_or(1)
        .clamp(1, 256)
}

/// Ollama's own store on the app SSD: compose/assistant.yaml mounts
/// appdata/assistant/models as /root/.ollama, and Ollama keeps its models in "models"
/// there.
const STORE: &str = "appdata/assistant/models/models";
/// A download that has written nothing for this long is not running any more (cut off:
/// no network, a restart, the download stopped).
const DOWNLOAD_QUIET: Duration = Duration::from_secs(120);

/// The models Ollama has, by name ("qwen3.5:4b"), from Ollama itself (its /api/tags on
/// 127.0.0.1): its own files' layout changes between its versions. None when it does not
/// answer.
pub fn ollama_models(address: &str) -> Option<Vec<String>> {
    let at = address.parse::<SocketAddr>().ok()?;
    // Short waits (MODELS_WAIT in all): this is part of making a question ready, which
    // must end well inside the web service's wait for it (PREPARE).
    let step = MODELS_WAIT / 3; // to connect, to send the request, to read the answer
    let mut ollama = TcpStream::connect_timeout(&at, step).ok()?;
    let _ = ollama.set_read_timeout(Some(step));
    let _ = ollama.set_write_timeout(Some(step));
    // The whole request at once: write! would send it in pieces.
    let request = format!("GET /api/tags HTTP/1.0\r\nHost: {address}\r\n\r\n");
    ollama.write_all(request.as_bytes()).ok()?;
    let mut answer = String::new();
    ollama.take(2_000_000).read_to_string(&mut answer).ok()?;
    let (head, body) = answer.split_once("\r\n\r\n")?;
    if head.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    let listed: Value = serde_json::from_str(body.trim()).ok()?;
    Some(
        listed["models"]
            .as_array()?
            .iter()
            .filter_map(|m| m["name"].as_str().map(str::to_string))
            .collect(),
    )
}

/// A model download is running: one of Ollama's unfinished download files was written
/// within DOWNLOAD_QUIET.
pub fn downloading(store: &Path) -> bool {
    std::fs::read_dir(store.join("blobs"))
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().ends_with("-partial"))
        .filter_map(|e| e.metadata().ok()?.modified().ok())
        .any(|at| at.elapsed().is_ok_and(|age| age < DOWNLOAD_QUIET))
}

/// Why the model cannot answer yet, or None: not downloaded yet (setup downloads it from
/// the Ollama library, so it needs the internet), or still downloading. `have` is what
/// Ollama says it has; None (Ollama not answering) is left to the answer to say.
pub fn model_missing(data: &Path, model: &str, have: Option<&[String]>) -> Option<String> {
    let have = have?;
    let full = if model.contains(':') {
        model.to_string()
    } else {
        format!("{model}:latest")
    };
    if have.contains(&full) {
        return None;
    }
    Some(if downloading(&data.join(STORE)) {
        filled(
            "Its AI model {model} is still downloading. Ask again when the download is done",
            &[("model", &Technical(&model))],
        )
    } else {
        filled(
            "Its AI model {model} is not downloaded yet. Run setup again while your server is online: sudo bash install.sh",
            &[("model", &Technical(&model))],
        )
    })
}

/// A question as the page sent it: plain text, at most QUESTION_CHARS characters.
pub fn question(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    if text.is_empty() {
        return None;
    }
    Some(
        text.chars()
            .filter(|c| !c.is_control() || *c == '\n')
            .take(QUESTION_CHARS)
            .collect(),
    )
}

/// An attention item's id as the page sent it ("app:jellyfin", "backup:host").
pub fn item_id(value: &Value) -> Option<&str> {
    value.as_str().filter(|id| {
        !id.is_empty()
            && id.len() <= 80
            && id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b":_.-".contains(&b))
    })
}

/// Said to the model in place of the readings when there are none (the collector has
/// not run, or its file cannot be read): never "nothing needs attention", which nobody
/// looked for.
pub const NO_READINGS: &str =
    "The dashboard's readings could not be read, so how the server is now is not known. \
Say that you cannot see the readings; do not say that there are no alerts.";
/// Readings older than this are not "now" (the collector writes them every minute).
const FRESH_SECONDS: f64 = 300.0;
/// Readings stamped further ahead of the clock than this have no known age (the
/// collector's own rule for a saved time: collect.rs trusts none more than a minute ahead).
const AHEAD_SECONDS: f64 = 60.0;
/// The heading over readings whose time cannot be trusted.
pub const TIME_NOT_KNOWN: &str =
    "The dashboard's last readings (the time of the readings is not known, so the server may be different now; \
say that you do not know how old they are):";
/// Said in place of the attention list when the readings have none (a file from another
/// writer, or half a one): nobody looked, so it is not "nothing needs attention".
pub const NO_ATTENTION_LIST: &str =
    "The alerts are not in these readings: do not say that there are no alerts.";

/// How long ago, in the largest unit that fits: "12 minutes", "3 hours", "2 days".
fn ago(seconds: f64) -> String {
    let (n, unit) = match seconds {
        s if s < 7200.0 => ((s / 60.0).round(), &common::MINUTES),
        s if s < 172_800.0 => ((s / 3600.0).round(), &common::HOURS),
        s => ((s / 86_400.0).round(), &common::DAYS),
    };
    counted(n.max(0.0) as u64, unit, &[])
}
/// A state as the dashboard words it, for the model to say the same (the id itself for
/// one the dashboard has no word for).
fn state_word(state: &str) -> &str {
    match state {
        "critical" => "urgent",
        "pass" => "completed",
        "fail" => "failed",
        "stale" => "overdue",
        "partial" => "finished only in part",
        "running" => "running",
        "disabled" => "off",
        "mounted" => "connected",
        "missing" => "not connected",
        "wrong_drive" => "different drive detected",
        "unavailable" => "not responding",
        "exited" | "dead" => "stopped",
        "created" => "not started",
        "unhealthy" => "failed its health check",
        other => other,
    }
}

/// The readings for the model, under a line that says when they were taken: "now" only
/// while they are fresh; older ones say how old (the collector stopped, or the app SSD
/// was away), and missing ones say so (NO_READINGS). `now`: the time, in seconds.
pub fn summary(status: &Value, now: f64) -> String {
    let Some(taken) = status["generated_at"].as_f64() else {
        return NO_READINGS.into();
    };
    let age = now - taken;
    let heading = if age < -AHEAD_SECONDS {
        // Stamped later than now: a clock was wrong when they were taken, or is wrong
        // now. Either way their age cannot be worked out, so they are not "now".
        TIME_NOT_KNOWN.to_string()
    } else if age < FRESH_SECONDS {
        "The dashboard now:".to_string()
    } else {
        format!(
            "The dashboard as it was {} ago (its readings have not been updated since, so the server may be \
             different now; say how old they are):",
            ago(age)
        )
    };
    format!("{heading}\n{}", readings(status, now))
}

/// When a backup last worked and when it runs next, as the model is told them: "last
/// success 3 days ago, next run in 4 days". Without them the model cannot answer "When
/// were my photos last backed up?", the first thing a household asks, though the dashboard
/// shows both. A time further ahead than the clock allows is left out: its age is not
/// known.
fn backup_times(row: &Value, now: f64) -> String {
    let mut said = vec![];
    match row["last_success"].as_f64() {
        Some(t) if t <= now + AHEAD_SECONDS => said.push(format!(
            "last success {}",
            if now - t < 60.0 {
                "just now".to_string()
            } else {
                format!("{} ago", ago(now - t))
            }
        )),
        Some(_) => {}
        None => said.push(match row["earlier"]["at"].as_f64() {
            Some(t) if t <= now + AHEAD_SECONDS => format!(
                "the last one, {} ago, is not on the drive in use now",
                ago(now - t)
            ),
            _ => "no success yet".to_string(),
        }),
    }
    if let Some(t) = row["timer"]["next_run_at"].as_f64().filter(|t| *t > now) {
        said.push(format!("next run in {}", ago(t - now)));
    }
    if said.is_empty() {
        String::new()
    } else {
        format!("; {}", listed(said, How::Plain))
    }
}

/// The jobs in the readings' "backups" list that copy nothing (dashboard/app.js
/// COPIES_NOTHING): the app updates, the daily check for them, the upgrade.
const COPIES_NOTHING: [&str; 3] = ["updates", "update_check", "upgrade"];

/// A short summary of the readings: what needs attention, the backups, the drives, the
/// apps. Plain lines, at most SUMMARY_CHARS characters.
fn readings(status: &Value, now: f64) -> String {
    let rows = |key: &str| status[key].as_array().cloned().unwrap_or_default();
    let text = |v: &Value| v.as_str().unwrap_or("").to_string();
    let mut lines = vec![format!(
        "NekoServer {}",
        status["version"].as_str().unwrap_or("?")
    )];
    let mut attention = rows("alerts");
    if !status["alerts"].is_array() {
        lines.push(NO_ATTENTION_LIST.into());
    } else if attention.is_empty() {
        lines.push("No active alerts.".into());
    }
    // The urgent ones first: a small model answers in the order it reads, so with many
    // things wrong it would otherwise start with whatever comes first (the phone alerts).
    attention.sort_by_key(|a| a["level"] != "critical");
    for (n, a) in attention.iter().enumerate() {
        // With the alert's own words of what happened and what to do: with its title
        // alone, the model can only make up an answer to "What should I do?". The first
        // few only, so the backups, drives and apps still fit.
        let detail = Some(text(&a["detail"]))
            .filter(|d| n < DETAILED_ALERTS && !d.trim().is_empty())
            .map(|d| format!(": {}", common::shortened(d.trim(), DETAIL_CHARS)))
            .unwrap_or_default();
        lines.push(format!(
            "Alert: {} ({}){detail}",
            text(&a["title"]),
            state_word(&text(&a["level"]))
        ));
    }
    for b in rows("backups") {
        let id = text(&b["id"]);
        // The upgrade runs only when the person starts it: one never started is not a
        // backup that "never succeeded" (it would spoil "Is everything backed up?").
        if id == "upgrade" && b["last_success"].is_null() && b["last_attempt"].is_null() {
            continue;
        }
        // The jobs that copy nothing are not called backups (the page's COPIES_NOTHING).
        let kind = if COPIES_NOTHING.contains(&id.as_str()) {
            "Job"
        } else {
            "Backup"
        };
        // Waiting for a drive that is away: its time to run comes, and it does not run,
        // so the model must be told that, not only "next run in 6 hours".
        let blocked = b["blocked"]
            .as_str()
            .map(|why| format!("; {why}"))
            .unwrap_or_default();
        lines.push(format!(
            "{kind} {}{}: {}{}{}{blocked}",
            text(&b["name"]),
            if kind == "Job" { " (not a backup)" } else { "" },
            state_word(&text(&b["status"])),
            b["reason"]
                .as_str()
                .map(|r| format!(" ({r})"))
                .unwrap_or_default(),
            backup_times(&b, now),
        ));
    }
    for s in rows("storage") {
        // The collector gives a drive's size and what is used (collect::drive_row);
        // what is free is the difference. "?" only when either is not known.
        let free = match (s["total"].as_f64(), s["used"].as_f64()) {
            (Some(total), Some(used)) => format!("{:.1} GB", (total - used).max(0.0) / 1e9),
            _ => "?".into(),
        };
        lines.push(format!(
            "Drive {}: {}, {free} free",
            text(&s["name"]),
            state_word(&text(&s["status"])),
        ));
    }
    if let Some(pc) = this_pc(&status["metrics"]) {
        lines.push(pc);
    }
    for a in rows("applications") {
        lines.push(format!(
            "App {}: {}{}{}",
            text(&a["name"]),
            state_word(&text(&a["state"])),
            match a["health"].as_str() {
                Some(h @ ("unhealthy" | "starting")) => format!(", {}", state_word(h)),
                _ => String::new(),
            },
            app_use(&a),
        ));
    }
    common::shortened(&lines.join("\n"), SUMMARY_CHARS)
}

/// How busy the PC is, as Home shows it, so the model can answer "What's using the
/// processor?" and "Why is it so slow?".
fn this_pc(m: &Value) -> Option<String> {
    let mut said = vec![];
    if let Some(cpu) = m["cpu_percent"].as_f64() {
        said.push(format!("processor {cpu:.0}% busy"));
    }
    if let Some(memory) = m["memory_percent"].as_f64() {
        let of = match (m["memory_used"].as_f64(), m["memory_total"].as_f64()) {
            (Some(used), Some(total)) => format!(" ({:.1} of {:.1} GB)", used / 1e9, total / 1e9),
            _ => String::new(),
        };
        said.push(format!("memory {memory:.0}% used{of}"));
    }
    if let Some(t) = m["temperature"].as_f64() {
        said.push(format!("processor temperature {t:.0} °C"));
    }
    (!said.is_empty()).then(|| format!("This server: {}", listed(said, How::Plain)))
}

/// What an app's containers use together, as Your apps shows it. Docker counts the
/// processor per core, so a busy app passes 100%: said, so the model does not read
/// 250% as a mistake.
fn app_use(a: &Value) -> String {
    match (a["cpu_percent"].as_f64(), a["memory_used"].as_f64()) {
        (Some(cpu), Some(memory)) => format!(
            ", using {cpu:.0}% processor (100% is one core) and {:.1} GB memory",
            memory / 1e9
        ),
        _ => String::new(),
    }
}

/// The attention item `id` from the readings: (its title and detail, the service or app
/// whose log explains it).
pub fn item(status: &Value, id: &str) -> Option<(String, Source)> {
    let a = status["alerts"]
        .as_array()?
        .iter()
        .find(|a| a["id"] == id)?;
    let words = format!(
        "{}: {}",
        a["title"].as_str().unwrap_or(""),
        a["detail"].as_str().unwrap_or("")
    );
    let source = match id.split_once(':') {
        Some(("backup", job)) => collect::JOBS
            .iter()
            .find(|j| j.0 == job)
            .map_or(Source::None, |j| Source::Unit(format!("{}.service", j.2))),
        Some(("app", app)) if collect::APPS.iter().any(|a| a.0 == app) => {
            Source::App(app.to_string())
        }
        _ => Source::None,
    };
    Some((words, source))
}

/// The terminal's colour codes ("\x1b[32m").
static COLOURS: std::sync::LazyLock<regex::Regex> =
    std::sync::LazyLock::new(|| regex::Regex::new(r"\x1b\[[0-9;]*[A-Za-z]").unwrap());

/// Where an attention item's log lines come from.
#[derive(Debug, PartialEq)]
pub enum Source {
    Unit(String),
    App(String),
    None,
}

/// Making a question ready (is the model there, the log lines of what is asked about)
/// takes at most this long in all. The web service waits 15 seconds for it
/// (serve::CONTROL_WAIT): three commands of 15 seconds each could pass that, and the
/// page would say "unavailable" for a question ready a second later. What is not in by
/// then is left out, and the model is told so (LOG_LATE).
pub const PREPARE: Duration = Duration::from_secs(8);
/// The longest ollama_models may take (its connection, its request, its answer).
pub const MODELS_WAIT: Duration = Duration::from_secs(5);
/// Said to the model in place of a log that was not read in time.
pub const LOG_LATE: &str = "(Its log could not be read in time, so it is not shown here.)";

/// The last LOG_LINES lines of that log, as the system has them (journalctl for a
/// service, docker logs for an app's main container): "" when there is none, None when
/// it could not be read by `until`. Each command gets only the time that is left.
pub fn log_lines(source: &Source, until: Instant) -> Option<String> {
    log_lines_with(source, until, &common::probe)
}

/// A command run with a time limit in seconds: (its exit code, what it printed).
type Probe<'a> = &'a dyn Fn(&[&str], u64) -> (i32, String);

fn log_lines_with(source: &Source, until: Instant, probe: Probe) -> Option<String> {
    // One command, given the whole seconds left (a command's time limit is in seconds).
    // None when it is not in time: none left, so it is not run; or it ran until its time
    // limit ended it. That is told apart from a command that failed or printed nothing,
    // because a limit of whole seconds ends a moment before `until`, where a look at the
    // clock alone would call it "no log".
    let timed = |args: &[&str]| -> Option<(i32, String)> {
        let limit = until.saturating_duration_since(Instant::now()).as_secs();
        if limit == 0 {
            return None;
        }
        let started = Instant::now();
        let (code, text) = probe(args, limit);
        let ran_out = code != 0 && started.elapsed() >= Duration::from_secs(limit);
        (!ran_out).then_some((code, text))
    };
    let (code, text) = match source {
        Source::Unit(unit) => timed(&[
            "journalctl",
            "-u",
            unit,
            "-n",
            LOG_LINES,
            "-o",
            "cat",
            "--no-pager",
        ])?,
        Source::App(app) => {
            let service = apps::restart_plan(app).first().copied().unwrap_or("");
            let (_, id) = timed(&[
                "docker",
                "ps",
                "-aq",
                "--filter",
                &format!("label=com.docker.compose.project=neko-{app}"),
                "--filter",
                &format!("label=com.docker.compose.service={service}"),
            ])?;
            match id.split_whitespace().next() {
                Some(id) => timed(&["docker", "logs", "--tail", LOG_LINES, id])?,
                None => (1, String::new()),
            }
        }
        Source::None => (1, String::new()),
    };
    if code != 0 {
        // It failed in time, or there is no such container: no log.
        return Some(String::new());
    }
    Some(plain_log(&text))
}

/// A log's last LOG_CHARS characters, without the terminal's colour codes.
fn plain_log(text: &str) -> String {
    let plain = COLOURS.replace_all(text, "");
    let kept: String = plain.chars().rev().take(LOG_CHARS).collect();
    kept.chars().rev().collect()
}

/// The repairs open to this question, as the model is told them: one per installed app,
/// app with a version waiting, and backup that runs here.
pub fn offered(cfg: &Value, status: &Value, data: &Path) -> Vec<(String, String)> {
    let mut out = vec![];
    for app in apps::installed(cfg) {
        out.push((
            format!("restart_app:{app}"),
            format!("restart {}", app_name(app)),
        ));
    }
    out.push(("update_check".into(), "check for app updates now".into()));
    for app in apps::installed(cfg) {
        if waiting_update(data, app).is_some() {
            out.push((
                format!("update_app:{app}"),
                format!(
                    "update {} now (a snapshot first, undone if it fails)",
                    app_name(app)
                ),
            ));
        }
    }
    for (job, _, _) in JOBS {
        if job_runs_here(status, job) {
            out.push((
                format!("run_job:{job}"),
                format!("run the backup \"{}\" now", job_name(job)),
            ));
        }
    }
    out
}

/// What the guides say about the things a household asks most that no reading answers,
/// in their words: with nothing to go on, the model can only say it does not know, or
/// make steps up. Each line is checked against its guide
/// (the_guides_say_what_neko_is_told).
pub const GUIDES: &[&str] = &[
    "A photo or video deleted by mistake: first look in Immich's Trash (in the menu of the app or the website), which keeps it for 30 days; Restore puts it back. Older than that, or emptied from the Trash: in a terminal on the server, sudo bash install.sh --recover, then 1. Restore something from a backup, then Photos and videos (Immich) (RECOVERY.md).",
    "A Nextcloud file deleted by mistake: first look in Nextcloud's Deleted files (in Files, at the bottom left); older: plug in the USB backup drive, then the recovery menu as above, Nextcloud files (RECOVERY.md).",
    "Films, shows and music are not backed up: one deleted is found again in Radarr (films), Sonarr (shows) or Lidarr (music), or copied again from where it came from.",
    "Someone else in the family gets a login of their own in each app, never yours: in Immich, Administration, Users, Create user; in Nextcloud, your picture at the top right, then Accounts; in Jellyfin, Dashboard, Users, + with administrator off (for a child, Parental control) (README.md, \"Someone else in the family\").",
    "The apps update automatically one night a week; the dashboard's Updates page, App updates, has Update now. NekoServer itself: the Updates page, NekoServer upgrade, has Upgrade NekoServer (with the PIN); or in a terminal in the NekoServer-All/nekoserver folder: git pull, then sudo bash install.sh (README.md, \"Updating to a newer release\"). Linux itself: the Updates page, Linux updates, shows what is waiting.",
    "A film on a TV: LG, Samsung and Roku TVs cannot reach the server (they have no Tailscale app): plug in a box or stick that has one, or connect the server to the TV with an HDMI cable. Casting from the phone does not work: use the Jellyfin app on the TV or stick, with the Jellyfin address ending in :8443 (GATEWAY.md, \"On a TV\").",
    "A new hard drive or a NAS folder for films, shows or music: connect it (for a NAS, mount its shared folder on the server), then on the dashboard's Media folders page (with the PIN): Add a folder, choose what is in it, type its path or press Pick a folder, choose Use it where it is, and tick New downloads go there to save new ones on it. The page says in plain words why a folder can't be used (DASHBOARD.md, \"Media folders\").",
    "The dashboard's Help page has step-by-step guides. For someone who helps with a problem, it also makes a report about the server: Make a report (with the PIN). It leaves out passwords, addresses, names and file names; read it before sending it. When the dashboard does not open, in a terminal in the NekoServer folder: sudo bash install.sh --report (DASHBOARD.md, \"A report for a helper\").",
];

/// The messages for Ollama: what Neko is and may do, then the question with the readings
/// and the item. Every part that comes from the server has had its secrets taken out.
pub fn messages(
    question: &str,
    summary: &str,
    about: Option<(&str, &str)>,
    repairs: &[(String, String)],
    known: &[String],
) -> Value {
    let list = repairs
        .iter()
        .map(|(id, what)| format!("- {id}: {what}"))
        .collect::<Vec<_>>()
        .join("\n");
    let guides = GUIDES
        .iter()
        .map(|line| format!("- {line}"))
        .collect::<Vec<_>>()
        .join("\n");
    let system = format!(
        "You are Neko, the helper in the dashboard of a NekoServer home server. Answer in plain, short words for a \
         person who is not a computer expert, in the language the question is written in (the readings below are \
         in English; keep the names of apps, pages and buttons as they are written there). Use only the readings, \
         the log lines and the guides given; when they do not say, say you do not know, and never make steps up. \
         For a question that is not about this server or its apps, say in one sentence that you can only help with \
         the server. You cannot run commands or change anything yourself.\n\
         What the guides say:\n{guides}\n\
         If one of these fixes would help, end your answer with exactly one line \"{ACTION_MARKER} <id>\" naming it, and \
         nothing else on that line; otherwise write no ACTION line:\n{list}\n\
         If the problem looks like a bug in NekoServer itself, end with a part that starts \"{BUG_REPORT_MARKER}\": what \
         failed, what the log shows, and a fix you suggest in words."
    );
    let mut user = format!("{}\n\n{}", redact(question, known), redact(summary, known));
    if let Some((words, log)) = about {
        user.push_str(&format!(
            "\n\nThe problem asked about:\n{}",
            redact(words, known)
        ));
        if !log.trim().is_empty() {
            user.push_str(&format!("\n\nIts last log lines:\n{}", redact(log, known)));
        }
    }
    json!([{"role": "system", "content": system}, {"role": "user", "content": user}])
}

/// The longest earlier answer taken back with a follow-up question.
const EARLIER_ANSWER_CHARS: usize = 2500;

/// The question before this one and Neko's answer to it, as the page sends them with a
/// follow-up ("before": {"question", "answer"}): plain text, each cut to its length.
/// The page sends only the last whole answer of its own chat.
pub fn earlier(value: &Value) -> Option<(String, String)> {
    let question = question(&value["question"])?;
    let answer: String = value["answer"]
        .as_str()?
        .trim()
        .chars()
        .filter(|c| !c.is_control() || *c == '\n')
        .take(EARLIER_ANSWER_CHARS)
        .collect();
    (!answer.is_empty()).then_some((question, answer))
}

/// `messages` with the question before and its answer in front of the new question, so
/// a follow-up ("And how do I do that?", "What does that mean?") is understood: sent
/// alone, the model would not know what "that" is. Their secrets are taken out as
/// everything else's.
pub fn follow_up(mut messages: Value, earlier: (&str, &str), known: &[String]) -> Value {
    if let Some(list) = messages.as_array_mut() {
        let at = list.len().saturating_sub(1);
        list.splice(
            at..at,
            [
                json!({"role": "user", "content": redact(earlier.0, known)}),
                json!({"role": "assistant", "content": redact(earlier.1, known)}),
            ],
        );
    }
    messages
}

/* ---------- repairs ---------- */

/// A repair the person may approve: its id, exactly what it does, and a warning when
/// there is one.
#[derive(Debug, PartialEq)]
pub struct Repair {
    pub id: String,
    pub does: String,
    pub warning: String,
    /// For "update_app": the signature of the version the card names ("" otherwise).
    /// Approve sends it back, and only that version is installed (approved_update).
    pub sig: String,
}

/// The repair `id` names, checked: one of REPAIRS, for an app installed here (and, to
/// update, with a version waiting) or a backup that runs here. Anything else is refused
/// with the reason.
pub fn repair(
    cfg: &Value,
    status: &Value,
    data: &Path,
    id: &str,
) -> std::result::Result<Repair, String> {
    let (kind, name) = id.split_once(':').unwrap_or((id, ""));
    if !REPAIRS.contains(&kind) {
        return Err(format!("\"{}\" is not one of Neko's repairs", chars(id)));
    }
    let installed = || apps::installed(cfg).into_iter().find(|a| *a == name);
    let made = |does: String, warning: &str| Repair {
        id: id.to_string(),
        does,
        warning: warning.to_string(),
        sig: String::new(),
    };
    match kind {
        "update_check" if name.is_empty() => Ok(made(
            "Checks for app updates now, as the daily check does. It installs nothing. The Updates page shows what it finds.".into(),
            "",
        )),
        "restart_app" => installed()
            .map(|app| {
                made(
                    filled(
                        "Restarts {app}. Its containers stop and start again, as restarting it on the Apps page does. Its data stays as it is.",
                        &[("app", &app_name(app))],
                    ),
                    "",
                )
            })
            .ok_or_else(|| "This app is not installed on your server".to_string()),
        "update_app" => {
            let app = installed().ok_or("This app is not installed on your server")?;
            let (version, sig) = waiting_update(data, app)
                .ok_or("No new version of this app is waiting. Press Check for updates on the Updates page to check again")?;
            Ok(Repair {
                sig,
                ..made(
                    filled(
                        "Updates {app} to {version} now. NekoServer saves a snapshot first, then updates the app and checks it. If the check fails, NekoServer puts the previous version back.",
                        &[
                            ("app", &app_name(app)),
                            ("version", &Technical(&version)),
                        ],
                    ),
                    "The app is unavailable for a few minutes while it updates.",
                )
            })
        }
        "run_job" => {
            let (job, _, warning) = JOBS
                .iter()
                .find(|j| j.0 == name && job_runs_here(status, name))
                .ok_or("This backup does not run on your server")?;
            Ok(made(
                filled(
                    "Runs the backup \"{backup}\" now, as it runs at its usual time. The Backups page shows the result.",
                    &[("backup", &job_name(job))],
                ),
                warning,
            ))
        }
        _ => Err(format!("\"{}\" is not one of Neko's repairs", chars(id))),
    }
}

/// The jobs that hold the operation lock. Whatever waits for one names it from here, so all
/// say the same.
#[derive(Clone, Copy)]
pub(crate) enum Operation {
    Remove,
    Add,
    MediaFolders,
    Upgrade,
    /// A Drives job, or one that has no unit (a drive move in a terminal).
    Drives,
    Owners,
    Restore,
    /// "Prepare to switch off" (switch_off.rs).
    SwitchOff,
    /// The check after the start that follows it (switch_off/after.rs).
    AfterStart,
}
impl Operation {
    /// The one at work, from the units systemd lists (operation_units).
    pub(crate) fn of(units: &str) -> Operation {
        Operation::named(units).unwrap_or(Operation::Drives)
    }
    /// The same, or None when none of the units is known. The switch-off waits for the others
    /// while it is at work, so it is asked first. The Restore page's looks run in the unit of
    /// its restores, also during another job, so it is asked last.
    pub(crate) fn named(units: &str) -> Option<Operation> {
        let known = [
            ("nekoserver-switch-off.", Operation::SwitchOff),
            ("nekoserver-switch-off-resume", Operation::AfterStart),
            (":remove", Operation::Remove),
            ("nekoserver-add@", Operation::Add),
            ("nekoserver-media-", Operation::MediaFolders),
            ("nekoserver-upgrade", Operation::Upgrade),
            ("nekoserver-storage", Operation::Drives),
            ("nekoserver-dashboard-owners", Operation::Owners),
            ("nekoserver-restore", Operation::Restore),
        ];
        known
            .iter()
            .find(|(unit, _)| units.contains(unit))
            .map(|(_, job)| *job)
    }
    /// What is said while it runs.
    pub(crate) fn said(self) -> &'static str {
        match self {
            Operation::Remove => "An app is being removed right now.",
            Operation::Add => "An app is being added right now.",
            Operation::MediaFolders => "A change from the Media folders page is still running. Copying files into the library can take hours.",
            Operation::Upgrade => "NekoServer is upgrading right now.",
            Operation::Drives => "A change to your drives, or another NekoServer task, is running right now.",
            Operation::Owners => "A change of who can see the dashboard is being saved right now.",
            Operation::Restore => "A restore from a backup is running right now.",
            Operation::SwitchOff => "Your server is getting ready to be switched off.",
            Operation::AfterStart => {
                "Your server has just started and is still checking everything."
            }
        }
    }
    /// The page that shows how far it is, for a job that has one and takes a while.
    pub(crate) fn shown(self) -> Option<&'static str> {
        match self {
            Operation::Remove | Operation::Add => Some("The Add apps page shows its progress."),
            Operation::MediaFolders => Some("The Media folders page shows its progress."),
            Operation::Upgrade => {
                Some("The NekoServer upgrade section of the Updates page shows its progress.")
            }
            Operation::Restore => Some("The Restore page shows its progress."),
            Operation::SwitchOff => Some("To use your apps again, press Start everything again."),
            Operation::Drives | Operation::Owners | Operation::AfterStart => None,
        }
    }
}
/// The units those jobs run in, as systemd lists the ones at work; "" when it doesn't say.
pub(crate) fn operation_units() -> String {
    let (code, units) = common::probe(
        &[
            "systemctl",
            "list-units",
            "--no-legend",
            "--state=active,activating",
            "nekoserver-add@*",
            "nekoserver-media-folders.service",
            "nekoserver-media-overflow.service",
            "nekoserver-upgrade@*",
            "nekoserver-upgrade-resume.service",
            "nekoserver-storage.service",
            "nekoserver-dashboard-owners.service",
            "nekoserver-restore.service",
            "nekoserver-switch-off.service",
            "nekoserver-switch-off-resume.service",
        ],
        10,
    );
    if code == 0 {
        units
    } else {
        String::new()
    }
}
/// Why a backup cannot start while setup runs (`job_blocked`); the page's refusal adds
/// when to try again (control.rs).
pub(crate) const SETUP_RUNNING: &str = "Setup is running.";
/// Why a backup cannot be started now, or None: the server is getting ready to be switched
/// off, a job that holds the operation lock
/// (Operation) or setup is running, a job is at work or waits to be finished, or another
/// NekoServer job is running (each job holds its own lock while it runs).
pub fn job_blocked(operation_lock: &Path, active: &dyn Fn(&str) -> bool) -> Option<String> {
    // Before setup: an add, a removal and an upgrade run setup themselves. A server getting
    // ready to be switched off starts nothing, also while it still waits for other tasks.
    if crate::switch_off::pausing() || held(operation_lock) {
        return Some(Operation::of(&operation_units()).said().into());
    }
    if common::setup_running() {
        return Some(SETUP_RUNNING.into());
    }
    if let Some(job) = apps::waits_for(apps::Change::Apps(None), &apps::journals()) {
        return Some(job);
    }
    collect::JOBS
        .iter()
        .find(|j| active(&format!("{}.service", j.2)))
        .map(|j| filled("{job} is running now.", &[("job", &j.1)]))
}

/// Another program holds this lock file now (tried without waiting, let go at once).
pub(crate) fn held(path: &Path) -> bool {
    let Ok(file) = std::fs::File::open(path) else {
        return false;
    };
    // The standard library's lock is flock(2) on Linux, as the other programs take it.
    let got = file.try_lock().is_ok();
    if got {
        let _ = file.unlock();
    }
    !got
}

/// A backup's service is starting or running.
pub fn unit_active(unit: &str) -> bool {
    matches!(
        common::probe(&["systemctl", "is-active", unit], 10)
            .1
            .trim(),
        "active" | "activating" | "reloading"
    )
}

/// The backup `job` is set up here: the dashboard lists it and it is not switched off.
fn job_runs_here(status: &Value, job: &str) -> bool {
    status["backups"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|b| b["id"] == job && b["status"] != "disabled")
}

/// (version, signature) of the newest version of `app` the daily check found waiting. Not
/// Immich's next major (it has `needs`): the Updates page explains it before it is chosen.
fn waiting_update(data: &Path, app: &str) -> Option<(String, String)> {
    let pending = crate::updates::pending(data);
    let mut found = pending["apps"][app].as_array()?.iter();
    let newest = found.rfind(|version| version["needs"].is_null())?;
    Some((
        newest["version"].as_str()?.to_string(),
        newest["sig"].as_str()?.to_string(),
    ))
}

/// Said when the version waiting is no longer the one the card described.
pub const NEWER_ARRIVED: &str =
    "A newer version arrived in the meantime, so nothing was installed. Ask again";

/// The signature "update_app" passes to "Update now": the one the card showed (`shown`,
/// sent back with Approve), and only while that is still the version waiting (`now`,
/// checked again at Approve). The daily check can find a newer version between the card
/// and the press; that one was never described to the person, so it is not installed.
pub fn approved_update(now: &Repair, shown: &str) -> std::result::Result<String, &'static str> {
    if crate::updates::valid_signature(shown) && now.sig == shown {
        Ok(now.sig.clone())
    } else {
        Err(NEWER_ARRIVED)
    }
}

fn app_name(app: &str) -> &'static str {
    collect::APPS
        .iter()
        .find(|a| a.0 == app)
        .map_or("the app", |a| a.1)
}
fn job_name(job: &str) -> &'static str {
    collect::JOBS
        .iter()
        .find(|j| j.0 == job)
        .map_or("backup", |j| j.1)
}
fn chars(text: &str) -> String {
    text.chars().take(60).collect()
}

/* ---------- the answer, asked for in the background ---------- */
// The dashboard's web service has a few workers, each held for at most a few seconds,
// so none is tied up by a slow request. An answer takes minutes on a processor, so it is
// never waited for on a connection: one thread outside the workers asks Ollama and keeps
// the answer so far here, and the page asks for it about once a second (progress).

/// One question at a time (Ollama answers one at a time too, OLLAMA_NUM_PARALLEL=1).
static ASKING: AtomicBool = AtomicBool::new(false);

/// Holds the "one question at a time" slot until its answer has ended.
pub struct Turn;
impl Turn {
    pub fn take() -> Option<Turn> {
        ASKING
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .ok()
            .map(|_| Turn)
    }
}
impl Drop for Turn {
    fn drop(&mut self) {
        ASKING.store(false, Ordering::SeqCst);
    }
}

/// Said when a second question comes while Neko answers one. The one under way is often
/// the person's own, asked on a page they closed or reloaded (the only way to stop an
/// answer), so "ask again once it has answered" would point to an answer nobody sees.
pub fn busy() -> String {
    filled(
        "Neko is still answering another question. Ask again in a moment. A question from a page that was closed or reloaded stops within {seconds} seconds",
        &[("seconds", &LIMITS.abandon.as_secs())],
    )
}
/// How long an answer is kept for the page after it has ended.
const KEEP_AFTER: Duration = Duration::from_secs(300);

/// An answer being written, or just written.
struct Ask {
    /// Who asked (their PIN session, or the server itself): only they may read it.
    owner: String,
    text: String,
    failed: Option<String>,
    done: bool,
    /// The repair its last ACTION line names, when it is one from the list offered.
    repair: Option<String>,
    started: Instant,
    ended: Option<Instant>,
    total: Duration,
    /// When the page last asked for it.
    polled: Instant,
}
static ASKS: std::sync::LazyLock<std::sync::Mutex<std::collections::HashMap<String, Ask>>> =
    std::sync::LazyLock::new(Default::default);

fn asks() -> std::sync::MutexGuard<'static, std::collections::HashMap<String, Ask>> {
    ASKS.lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

/// Start answering in the background (the turn is held until the answer has ended) and
/// return the ask's id. `owner` is who may read it.
#[allow(clippy::too_many_arguments)]
pub fn begin(
    turn: Turn,
    owner: String,
    address: String,
    model: String,
    threads: u64,
    messages: Value,
    repairs: Vec<(String, String)>,
    limits: Limits,
) -> std::result::Result<String, String> {
    // A random id: 32 hex characters from the kernel's random numbers.
    let id = crate::control::random_hex(16).map_err(|e| {
        filled(
            "NekoServer couldn't make a random number: {error}",
            &[("error", &e)],
        )
    })?;
    {
        let mut all = asks();
        all.retain(|_, a| a.ended.is_none_or(|t| t.elapsed() < KEEP_AFTER));
        all.insert(
            id.clone(),
            Ask {
                owner,
                text: String::new(),
                failed: None,
                done: false,
                repair: None,
                started: Instant::now(),
                ended: None,
                total: limits.total,
                polled: Instant::now(),
            },
        );
    }
    let key = id.clone();
    std::thread::Builder::new()
        .name("ask-neko".into())
        .spawn(move || {
            let _turn = turn;
            let keep = || wanted(&key, limits.abandon);
            let result = stream(
                &address,
                &model,
                threads,
                &messages,
                &limits,
                &keep,
                &mut |piece| {
                    if let Some(a) = asks().get_mut(&key) {
                        a.text.push_str(piece);
                    }
                },
            );
            let mut all = asks();
            if let Some(a) = all.get_mut(&key) {
                match result {
                    Ok(answer) => {
                        a.done = true;
                        a.repair = suggested(&answer, &repairs);
                    }
                    Err(why) => a.failed = a.failed.take().or(Some(why)),
                }
                a.ended = a.ended.or(Some(Instant::now()));
            }
        })
        .map_err(|e| filled("It couldn't start: {error}", &[("error", &e)]))?;
    Ok(id)
}

/// The answer so far, for its owner only: {"text", "done", "failed", "repair"}. None for
/// an unknown or expired id, or someone else's. An answer past its time limit is ended
/// here even while Ollama is still silent.
pub fn progress(id: &str, owner: &str) -> Option<Value> {
    let mut all = asks();
    let a = all.get_mut(id).filter(|a| a.owner == owner)?;
    a.polled = Instant::now();
    if a.ended.is_some_and(|t| t.elapsed() >= KEEP_AFTER) {
        all.remove(id);
        return None;
    }
    if a.ended.is_none() && a.started.elapsed() > a.total {
        a.failed = Some(TOO_LONG.into());
        a.ended = Some(Instant::now());
    }
    Some(json!({
        "text": a.text,
        "done": a.done,
        "failed": a.failed.as_deref().map(failed_words),
        "repair": a.repair,
    }))
}

/// What the page shows when there is no whole answer: why, after the words that say
/// whether Neko answered in part (cut off) or not at all (not available).
fn failed_words(why: &str) -> String {
    let start = if why == CUT_OFF || why == LENGTH_LIMIT {
        ANSWER_CUT
    } else {
        NOT_AVAILABLE
    };
    sentences([start, why])
}

/// The answer is still wanted: not ended (its time limit ends it in progress), and its
/// page asked for it within `abandon`.
fn wanted(id: &str, abandon: Duration) -> bool {
    asks()
        .get(id)
        .is_some_and(|a| a.ended.is_none() && a.polled.elapsed() < abandon)
}

/// Why a line from Ollama did not come.
enum Waited {
    TooLong,
    NotWanted,
    Broken,
}

/// One line from Ollama (as bytes: a line cut by a wake-up is kept whole), waiting at
/// most `limit`, and giving up as soon as `keep` says the answer is not wanted any more.
/// The connection's read time limit is short, so `keep` is asked about once a second.
/// Read piece by piece, so the limit holds while bytes come without a line's end too:
/// with read_until, an answer sent a byte at a time never lets a read time out, and it
/// would keep "one question at a time" taken long after the page stopped it, so every
/// later question would be "busy".
fn next_line(
    reader: &mut BufReader<std::io::Take<TcpStream>>,
    line: &mut Vec<u8>,
    limit: Duration,
    keep: &dyn Fn() -> bool,
) -> std::result::Result<usize, Waited> {
    let start = Instant::now();
    let mut asked = Instant::now();
    let mut added = 0;
    // After a read timed out, or about once a second while bytes keep coming.
    let mut ask_now = false;
    loop {
        if ask_now || asked.elapsed() >= KEEP_ASKED {
            asked = Instant::now();
            if !keep() {
                return Err(Waited::NotWanted);
            }
        }
        if start.elapsed() >= limit {
            return Err(Waited::TooLong);
        }
        let piece = match reader.fill_buf() {
            Ok(piece) => piece,
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) =>
            {
                ask_now = true;
                continue;
            }
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return Err(Waited::Broken),
        };
        ask_now = false;
        if piece.is_empty() {
            return Ok(added); // the end: 0 when nothing more came
        }
        let (taken, ended) = match piece.iter().position(|b| *b == b'\n') {
            Some(at) => (at + 1, true),
            None => (piece.len(), false),
        };
        line.extend_from_slice(&piece[..taken]);
        reader.consume(taken);
        added += taken;
        if ended {
            return Ok(added);
        }
    }
}
/// How often `keep` is asked while a line is being read.
const KEEP_ASKED: Duration = Duration::from_secs(1);

/// Ask Ollama at `address` (OLLAMA, or a test's own) and hand each piece of the answer
/// to `piece` as it comes. Returns the whole answer, or why there is none. When `keep`
/// says it is not wanted any more, the connection is closed, and Ollama stops.
pub fn stream(
    address: &str,
    model: &str,
    threads: u64,
    messages: &Value,
    limits: &Limits,
    keep: &dyn Fn() -> bool,
    piece: &mut dyn FnMut(&str),
) -> std::result::Result<String, String> {
    // No thinking aloud first: Qwen3.5 thinks before it answers unless told not to, and
    // on a small processor that can take the whole time limit before the first word.
    // Its thinking would not be shown either.
    let body = json!({"model": model, "messages": messages, "stream": true, "think": false,
        "options": {"num_predict": ANSWER_TOKENS, "num_thread": threads}})
    .to_string();
    let tick = Duration::from_secs(1).min(limits.next).min(limits.first);
    let mut reader = asked_ollama(address, &body, limits, tick, keep)?;
    let mut line = vec![];
    let started = Instant::now();
    let mut asked = Instant::now();
    let mut answer = String::new();
    loop {
        if started.elapsed() > limits.total {
            return Err(TOO_LONG.into());
        }
        // A model that keeps printing never lets a read time out, which is where
        // next_line asks `keep`: so it is asked here too, about once a second, and an
        // answer nobody waits for is stopped while it streams.
        if asked.elapsed() >= tick {
            asked = Instant::now();
            if !keep() {
                return Err(why_none(Waited::NotWanted, TOO_LONG));
            }
        }
        line.clear();
        // The first words may take a while (the model is loaded first), the next ones less.
        let limit = if answer.is_empty() {
            limits.first
        } else {
            limits.next
        };
        match next_line(&mut reader, &mut line, limit, keep) {
            // Closed before Ollama said "done": the answer is not whole (its runner was
            // ended, or the connection dropped). What came so far is not passed off as it.
            Ok(0) => return Err(CUT_OFF.into()),
            Ok(_) => {}
            Err(why) => return Err(why_none(why, TOO_LONG)),
        }
        if answer_line(&line, &mut answer, piece)? {
            return Ok(answer);
        }
    }
}

/// Said when an answer passes its time limit (Limits.total, or a pause too long).
const TOO_LONG: &str = "The answer took too long, so it was stopped";
/// Said when the assistant closes the connection without a word (it was restarting, or
/// its runner ended).
const HUNG_UP: &str =
    "The AI model ended the connection without answering. It may be restarting. Ask again in a minute";

/// Why no line came, in words; `slow` is what to say when the wait was too long.
fn why_none(why: Waited, slow: &str) -> String {
    match why {
        Waited::TooLong => slow.to_string(),
        Waited::NotWanted => "The page stopped waiting for the answer, so it was stopped".into(),
        Waited::Broken => "The AI model stopped answering. It may have run out of memory".into(),
    }
}

/// The question sent to Ollama and its answer's head read: what is left to read is the
/// answer itself, line by line. An answer other than "200 OK" is why there is none.
fn asked_ollama(
    address: &str,
    body: &str,
    limits: &Limits,
    tick: Duration,
    keep: &dyn Fn() -> bool,
) -> std::result::Result<BufReader<std::io::Take<TcpStream>>, String> {
    let at = address
        .parse::<SocketAddr>()
        .map_err(|_| "The address of the AI model's program is not valid".to_string())?;
    let mut ollama = TcpStream::connect_timeout(&at, Duration::from_secs(3)).map_err(|_| {
        "The AI model's program (Ollama) is not responding. It may be stopped, or still starting".to_string()
    })?;
    let _ = ollama.set_write_timeout(Some(Duration::from_secs(5)));
    let _ = ollama.set_read_timeout(Some(tick));
    // HTTP/1.0: Ollama then sends the answer as it comes and closes, without chunks.
    let request = format!("POST /api/chat HTTP/1.0\r\nHost: {address}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}", body.len());
    ollama
        .write_all(request.as_bytes())
        .map_err(|_| "The AI model's program (Ollama) did not accept the question".to_string())?;
    let mut reader = BufReader::new(ollama.take(4_000_000));
    let mut line = vec![];
    let slow_start = "The AI model took too long to start answering";
    match next_line(&mut reader, &mut line, limits.first, keep) {
        // Hung up at once: that is not "too slow", so it is not said to be.
        Ok(0) => return Err(HUNG_UP.into()),
        Ok(_) => {}
        Err(why) => return Err(why_none(why, slow_start)),
    }
    let status = String::from_utf8_lossy(&line).to_string();
    let code = status.split_whitespace().nth(1).unwrap_or("");
    let stopped = "The AI model stopped answering";
    loop {
        line.clear();
        match next_line(&mut reader, &mut line, limits.next, keep) {
            Ok(0) => return Err(stopped.into()),
            Ok(_) if line.iter().all(u8::is_ascii_whitespace) => break,
            Ok(_) => {}
            Err(why) => return Err(why_none(why, stopped)),
        }
    }
    if code != "200" {
        let mut text = String::new();
        let _ = reader.read_to_string(&mut text);
        let said = serde_json::from_str::<Value>(text.trim())
            .ok()
            .and_then(|v| v["error"].as_str().map(str::to_string))
            .unwrap_or_else(|| format!("it answered {code}"));
        return Err(plain_error(&said));
    }
    Ok(reader)
}

/// One line of the answer taken in: its words are added to `answer` and handed to
/// `piece`. True when it is the last line of a whole answer; an error line, or an
/// answer ended by its length limit, is why there is no whole answer.
fn answer_line(
    line: &[u8],
    answer: &mut String,
    piece: &mut dyn FnMut(&str),
) -> std::result::Result<bool, String> {
    let Ok(part) = serde_json::from_slice::<Value>(line.trim_ascii()) else {
        return Ok(false);
    };
    if let Some(why) = part["error"].as_str() {
        return Err(plain_error(why));
    }
    if let Some(text) = part["message"]["content"].as_str() {
        answer.push_str(text);
        piece(text);
    }
    // Ollama ends an answer that reached its token limit (num_predict) with "done": true
    // and "done_reason": "length": that answer stops in the middle of a sentence, so it
    // is not whole either.
    if part["done"] == true && part["done_reason"] == "length" {
        return Err(LENGTH_LIMIT.into());
    }
    Ok(part["done"] == true)
}

/// Said when the answer stopped before Ollama marked it as finished.
pub const CUT_OFF: &str = "It stopped before the end. Ask again";

/// Said when the answer reached the length an answer may have (ANSWER_TOKENS) before the
/// model had finished it.
pub const LENGTH_LIMIT: &str =
    "It reached its length limit before the end. Ask about one thing at a time";

/// Said when the model could not have the memory it needs: free memory comes back when
/// the apps need less, and a smaller model needs less (ASSISTANT.md, "Changing your mind").
pub const MEMORY: &str = "The AI model needs more memory than is free right now, so it was stopped. Ask again later, when your apps use less. If it keeps happening, choose a smaller model (see ASSISTANT.md, \"Changing your mind\")";

/// Ollama's error in words a person can act on.
fn plain_error(said: &str) -> String {
    let lower = said.to_lowercase();
    if lower.contains("not found") {
        "Its AI model is not there yet. It may still be downloading. Running setup again also downloads it"
            .into()
    } else if lower.contains("memory") || lower.contains("killed") {
        // Say what a person can do about it, not only that it was stopped.
        MEMORY.into()
    } else if lower.contains("while running the model") || lower.contains("unexpectedly stopped") {
        // Its runner was ended under it: most often the kernel takes the memory back for
        // the apps (the model goes first), and Ollama then says only "unexpected".
        "The AI model was stopped while it answered, probably because your apps needed the memory. Ask again later".into()
    } else {
        filled(
            "The error: {error}",
            &[("error", &chars(&redact(said, &[])))],
        )
    }
}

/// The repair the answer's last ACTION line names, or None: only an exact id from the
/// list given (anything else in the answer is ignored).
pub fn suggested(answer: &str, offered: &[(String, String)]) -> Option<String> {
    // Small models dress the line up: "**ACTION: restart_app:jellyfin:**".
    let dressing = |c: char| c.is_whitespace() || matches!(c, '*' | '_' | '`' | '"' | '.' | ':');
    let named = answer
        .lines()
        .rev()
        .find_map(|l| l.trim_start_matches(dressing).strip_prefix(ACTION_MARKER))?
        .trim_matches(dressing);
    offered
        .iter()
        .find(|(id, _)| id == named)
        .map(|(id, _)| id.clone())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::net::TcpListener;

    #[test]
    fn busy_says_when_to_ask_again() {
        // An answer stopped by reloading the page: the next question must not be told to
        // wait "once it has answered", for an answer nobody will see.
        let said = busy();
        assert!(!said.contains("once it has answered"), "{said}");
        assert!(said.contains("Ask again in a moment"), "{said}");
        assert!(
            said.contains(&format!("within {} seconds", LIMITS.abandon.as_secs())),
            "{said}"
        );
    }

    /// The made-up secrets the tests plant. The ones shaped like a real key or token are
    /// put together here from pieces, so nothing in this file looks like one to a
    /// scanner; what is planted is the same as ever (checked in the test below).
    fn planted() -> [String; 9] {
        [
            "S3cret-Passw0rd!".to_string(),
            ["tskey", "-auth-", "kAbCdEf1CNTRL", "-0123456789abcdef"].concat(),
            "me@example.org".to_string(),
            [
                "eyJhbGciOi",
                "JIUzI1NiJ9",
                ".eyJzdWIiOiIx",
                "MjM0NTY3ODkwIn0",
                ".c2lnbmF0dXJl",
            ]
            .concat(),
            ["AKIA", "0123456789", "ABCDEFGHIJKLMNOPQRSTUV"].concat(),
            "hunter2hunter2".to_string(),
            "cookie-value-123".to_string(),
            "bearer-value-987654".to_string(),
            "envsecret-555".to_string(),
        ]
    }

    #[test]
    fn the_planted_values_are_shaped_like_the_real_things() {
        let p = planted();
        assert!(
            p[1].starts_with("tskey-auth-") && p[1].len() == 41,
            "{}",
            p[1]
        );
        assert!(p[3].starts_with("eyJ") && p[3].split('.').count() == 3 && p[3].len() == 61);
        assert!(p[4].starts_with("AKIA") && p[4].len() == 36, "{}", p[4]);
    }

    fn log_with_secrets() -> String {
        // Put together here, so no line of this file is shaped like a real token.
        let p = planted();
        let authorization = format!("Authorization: {} {}", "Bearer", p[7]);
        let tailscale = format!("tailscale up --auth-key={}", p[1]);
        let token = format!("token {}", p[3]);
        let aws = format!("AWS key {} refused", p[4]);
        [
            "Connecting to https://admin:S3cret-Passw0rd!@nas.local/share",
            tailscale.as_str(),
            "Mail sent to me@example.org",
            token.as_str(),
            aws.as_str(),
            "db login failed for neko with PASSWORD=hunter2hunter2",
            "Set-Cookie: session=cookie-value-123; Path=/",
            authorization.as_str(),
            "the saved app password envsecret-555 did not work",
            "No space left on device while writing /mnt/nekoserver-media/backups",
        ]
        .join("\n")
    }

    #[test]
    fn no_planted_secret_reaches_the_model() {
        let known = vec!["envsecret-555".to_string()];
        let m = messages(
            "Why did my backup fail? My mail is me@example.org",
            "Alert: Server settings backup (urgent)",
            Some(("Server settings backup: failed", &log_with_secrets())),
            &[("update_check".into(), "check for app updates now".into())],
            &known,
        );
        let sent = m.to_string();
        for secret in planted() {
            assert!(
                !sent.contains(&secret),
                "{secret} reached the model: {sent}"
            );
        }
        // What explains the problem is still there.
        assert!(sent.contains("No space left on device"), "{sent}");
        assert!(sent.contains("<removed>"));
    }

    /// The partner of the planted-secret test: real lines from the apps' logs keep the
    /// words a person needs to understand them.
    #[test]
    fn the_words_that_explain_a_problem_stay() {
        let lines = [
            "2026-11-09 17:17:17.202 UTC [55] LOG:  database system is ready to accept connections",
            "[Info] Auth: Auth-Success ip 172.18.0.1 username 'neko_a0e91dadffeb'",
            "[16:37:17.505] [INF] [19] Emby.Server.Implementations.Session.SessionManager: Sending shutdown notifications",
            "Authentication: failed",
            "session: started",
            "[Fatal] ConsoleApp: EPIC FAIL!",
            "2026-11-09T17:19:46.297Z [error][Auth]: Failed to delete Jellyfin device {\"error\":\"Request failed with status code 400\",\"userId\":1}",
            "FATAL:  password authentication failed for user \"postgres\"",
            "Installing with PostgreSQL database",
            "No space left on device while writing /srv/nekoserver/photos/immich-library/upload",
        ];
        for line in lines {
            assert_eq!(redact(line, &[]), line, "{line}");
        }
        // The secrets in such lines still go: an e-mail address and a long random id.
        let seerr = "[warn][API]: Failed sign-in attempt using invalid Seerr password {\"ip\":\"::ffff:172.18.0.1\",\"email\":\"neko_1a3d5940d158@server.invalid\"} jellyfinUserId 59cb2ea705e94733ab0ee31809a1a24c";
        let said = redact(seerr, &[]);
        assert!(
            !said.contains("neko_1a3d5940d158@server.invalid")
                && !said.contains("59cb2ea705e94733ab0ee31809a1a24c"),
            "{said}"
        );
        assert!(
            said.contains("Failed sign-in attempt using invalid Seerr password"),
            "{said}"
        );
    }

    /// The bug report says "passwords and keys removed", so a password written out in a
    /// sentence must go too, in any of the languages the redaction knows: "Passwort: X"
    /// and "הסיסמה היא X" (Hebrew, "the password is X") never reach the model.
    #[test]
    fn a_password_named_in_another_language_is_taken_out() {
        // Made up here from pieces: not a saved login, not shaped like a key.
        let word = ["Gelb", "-Katze-", "42"].concat();
        for typed in [
            format!("Passwort: {word}"),
            format!("das Kennwort ist {word}"),
            format!("la contraseña es {word}"),
            format!("mot de passe = {word}"),
            format!("het wachtwoord is {word}"),
            format!("a senha é {word}"),
            format!("הסיסמה היא {word}"),
            format!("סיסמה: {word}"),
            format!("пароль: {word}"),
        ] {
            let said = redact(&typed, &[]);
            assert!(!said.contains(&word), "{typed} -> {said}");
            assert!(said.contains("<removed>"), "{typed} -> {said}");
        }
        // The words alone, with nothing after them, stay.
        assert_eq!(
            redact("Mein Passwort ist falsch?", &[]),
            "Mein Passwort ist falsch?"
        );
    }
    #[test]
    fn a_password_written_in_a_sentence_is_taken_out() {
        // Made up here from pieces: not a saved login, not shaped like a key.
        let word = ["Blue", "-Horse-", "77"].concat();
        let digits = ["48", "15"].concat();
        let phrase = ["correct", "pony", "staple"].join(" ");
        let cases = [
            (
                format!("I changed the Jellyfin password to {word} and now it fails"),
                "I changed the Jellyfin password to <removed> and now it fails".to_string(),
            ),
            (
                format!("my password is {word}"),
                "my password is <removed>".into(),
            ),
            (
                format!("My password: {word}"),
                "My password: <removed>".into(),
            ),
            (
                format!("the password to Jellyfin is {word}, why is it refused?"),
                "the password to Jellyfin is <removed> why is it refused?".into(),
            ),
            (
                format!("The password for the admin account was {word}"),
                "The password for the admin account was <removed>".into(),
            ),
            (
                format!("the passphrase is now set to {word}"),
                "the passphrase is now set to <removed>".into(),
            ),
            (
                format!("the dashboard PIN is {digits} but it says wrong"),
                "the dashboard PIN is <removed> but it says wrong".into(),
            ),
            (
                format!("my passphrase is \"{phrase}\" and Immich refuses it"),
                "my passphrase is <removed> and Immich refuses it".into(),
            ),
            // The settings form with a passphrase in quotes: all of it goes, not only its
            // first word (never "<removed> pony staple").
            (
                format!("the admin password: \"{phrase}\" fails"),
                "the admin password: <removed> fails".into(),
            ),
            (
                format!("{{\"db_password\": \"{phrase}\", \"user\": \"neko\"}}"),
                "{\"db_password\": <removed>, \"user\": \"neko\"}".into(),
            ),
            (format!("SMB_PASS='{phrase}'"), "SMB_PASS=<removed>".into()),
            (
                format!("the password to plex is {word}"),
                "the password to <removed>".into(),
            ),
            (
                format!("first line\nPasswords are {word}\nlast line"),
                "first line\nPasswords are <removed>\nlast line".into(),
            ),
        ];
        for (typed, wanted) in cases {
            let said = redact(&typed, &[]);
            assert_eq!(said, wanted, "{typed}");
            for secret in [&word, &digits, &phrase] {
                assert!(!said.contains(secret.as_str()), "{said}");
            }
        }
        // Ordinary sentences and log lines keep every word.
        for line in [
            "The password is wrong",
            "Why is my password not accepted?",
            "Jellyfin says the password is incorrect.",
            "the password to log in is refused",
            "Enter your password to continue",
            "the password for Jellyfin is not saved",
            "the password was changed yesterday",
            "Is the PIN needed on this PC too?",
            "taskset: pin to core 3",
            "password is required",
            "FATAL:  password authentication failed for user \"postgres\"",
        ] {
            assert_eq!(redact(line, &[]), line);
        }
    }

    #[test]
    fn an_apps_env_gives_up_its_secrets_and_keeps_the_rest() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-assist-env-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join("compose/immich")).unwrap();
        std::fs::write(
            root.join("compose/immich/.env"),
            "UPLOAD_LOCATION=/srv/nekoserver/photos/immich-library\nDB_DATA_LOCATION=/srv/nekoserver/appdata/immich/postgres\n\
             TZ=Europe/London\nIMMICH_VERSION=v2.7.4\nDB_USERNAME=postgres\nDB_DATABASE_NAME=immich\nDB_PASSWORD=Pw-from-immich-env-77\n",
        )
        .unwrap();
        let known = known_secrets(&json!({}), &root);
        assert_eq!(known, ["Pw-from-immich-env-77"]);
        let line = "connection to postgres at /srv/nekoserver/appdata/immich/postgres refused (password Pw-from-immich-env-77)";
        let said = redact(line, &known);
        assert!(!said.contains("Pw-from-immich-env-77"), "{said}");
        assert!(
            said.contains("postgres at /srv/nekoserver/appdata/immich/postgres refused"),
            "{said}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn no_text_makes_the_redaction_panic() {
        // Whatever a person types or a log holds (Hebrew, emoji, quotes left open, the
        // words that start a value at the very end): the redaction never panics, and the
        // value after "password is" never stays in.
        let parts = [
            "password",
            "PIN",
            "pin",
            "is",
            "was",
            "to",
            "for",
            " ",
            "\n",
            "\"",
            "'",
            "\u{201c}",
            "\u{201d}",
            "שלום",
            "🐈",
            "é",
            "x",
            "Jellyfin",
            "=",
            ":",
            "passphrase",
            "now",
            "set",
            "the",
            "סיסמה",
        ];
        let mut seed: u64 = 0x5eed;
        for _ in 0..20_000 {
            let mut text = String::new();
            for _ in 0..(seed % 12) {
                seed = seed
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                text.push_str(parts[(seed >> 33) as usize % parts.len()]);
                if seed & 1 == 0 {
                    text.push(' ');
                }
            }
            let _ = redact(&text, &[]);
        }
        let said = redact("my password is קטן🐈סוד and more", &[]);
        assert!(!said.contains("קטן🐈סוד"), "{said}");
    }

    #[test]
    fn a_secret_that_holds_another_is_taken_out_whole() {
        // Replacing the shorter first would leave the rest of the longer one in.
        let known = ["Moss-Lark".to_string(), "Moss-Lark-Fern-Oak".to_string()];
        for order in [known.clone(), [known[1].clone(), known[0].clone()]] {
            let said = redact("signed in with Moss-Lark-Fern-Oak, then Moss-Lark", &order);
            assert_eq!(said, "signed in with <removed>, then <removed>");
        }
    }

    #[test]
    fn colour_codes_are_taken_out_of_a_log() {
        let shown =
            plain_log("\x1b[32m[Nest] 24  - \x1b[39m11/10/2026 \x1b[31mERROR\x1b[39m no space");
        assert_eq!(shown, "[Nest] 24  - 11/10/2026 ERROR no space");
    }

    /// The ntfy address and the outage monitor's address are not in the settings (setup
    /// never keeps them there), so they are read from setup's root-only files to keep them
    /// away from the model; a file not there adds nothing.
    #[test]
    fn the_alert_and_heartbeat_addresses_are_read_from_their_own_files() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-assist-private-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let alerts = root.join("notifications.json");
        let monitor = root.join("heartbeat.json");
        let token = ["tk_", "alerts0123456789"].concat();
        std::fs::write(
            &alerts,
            json!({"endpoint": "https://ntfy.sh/kept-topic-42", "token": token, "debounce_seconds": 180})
                .to_string(),
        )
        .unwrap();
        std::fs::write(
            &monitor,
            json!({"endpoint": "https://hc-ping.com/abcdef-uuid"}).to_string(),
        )
        .unwrap();
        // The settings as setup leaves them: no address in them.
        let cfg =
            json!({"notifications": {"endpoint": ""}, "heartbeat": {"interval_seconds": 300}});
        let known = known_secrets_with(&cfg, &root, &[&alerts, &monitor]);
        for want in [
            "https://ntfy.sh/kept-topic-42",
            token.as_str(),
            "https://hc-ping.com/abcdef-uuid",
        ] {
            assert!(known.iter().any(|k| k == want), "{want}: {known:?}");
        }
        // Alerts and the monitor never set up: nothing, and no failure.
        let none = known_secrets_with(&cfg, &root, &[&root.join("gone.json"), &root.join("x/y")]);
        assert!(none.is_empty(), "{none:?}");
        // The real ones are the files setup writes.
        assert_eq!(
            common::shared("private_settings", "notifications"),
            "/etc/nekoserver-notifications/config.json"
        );
        assert_eq!(
            common::shared("private_settings", "heartbeat"),
            "/etc/nekoserver-heartbeat/config.json"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn known_secrets_come_from_the_logins_the_env_files_and_the_settings() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-assist-known-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join("secrets/accounts")).unwrap();
        std::fs::create_dir_all(root.join("compose/immich")).unwrap();
        // The stored login, put together here (nothing in this file is shaped like one).
        let stored = ["Pw-from", "-the-store-1"].concat();
        let mut login = json!({"username": "neko_ab12cd"});
        login[["pass", "word"].concat()] = json!(stored);
        std::fs::write(
            root.join("secrets/accounts/credentials.json"),
            json!({"format": 1, "apps": {"jellyfin": login}}).to_string(),
        )
        .unwrap();
        std::fs::write(
            root.join("compose/immich/.env"),
            "DB_PASSWORD=\"db-pass-from-env\"\nX=1\n",
        )
        .unwrap();
        let cfg = json!({"notifications": {"endpoint": "https://ntfy.sh/my-secret-topic"}});
        let known = known_secrets(&cfg, &root);
        assert_eq!(stored, "Pw-from-the-store-1");
        for want in [
            stored.as_str(),
            "neko_ab12cd",
            "db-pass-from-env",
            "https://ntfy.sh/my-secret-topic",
        ] {
            assert!(known.iter().any(|k| k == want), "{want}: {known:?}");
        }
        assert!(
            !known.iter().any(|k| k == "1"),
            "short values are not secrets"
        );
        let said = redact(
            "alert sent to https://ntfy.sh/my-secret-topic for neko_ab12cd",
            &known,
        );
        assert!(
            !said.contains("my-secret-topic") && !said.contains("neko_ab12cd"),
            "{said}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    /// Every secret NekoServer saves as text is taken out by its value wherever it shows
    /// up (a question, a log line), also where no rule would know it for one: the app
    /// logins, the server's own secrets kept beside them (the dashboard PIN, the shared
    /// folders' password, and one added there later), the download VPN's login and file,
    /// the keys NekoServer keeps for Jellyfin and TMDB, a file put in the secrets folder
    /// later, and a Family Nest's pairing. Each file is where the code that keeps it puts
    /// it (shared.json). The values have no shape a rule would catch on its own.
    #[test]
    fn every_saved_secret_is_taken_out_by_its_value() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-assist-saved-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let write = |place: &str, text: &str| {
            let path = root.join(place);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, text).unwrap();
        };
        let in_folder = |section: &str, key: &str| {
            format!(
                "{}/{}",
                common::shared(section, "folder"),
                common::shared(section, key)
            )
        };
        let pass = ["pass", "word"].concat();
        let mut login =
            json!({"username": "neko_ab12cd", "state": "verified", "allow_create": true});
        login[&pass] = json!("Pw-from-the-store");
        write(
            "secrets/accounts/credentials.json",
            &json!({"format": 1, "mode": "per-app", "apps": {"jellyfin": login},
                "others": {"dashboard_pin": "48151623", "shared_folders": "LemonTreeHarbour",
                           "added_later": "QuietMeadowLane"}})
            .to_string(),
        );
        let newer = json!({"username": "neko_ef34gh", "state": "verified", "allow_create": false});
        write(
            common::shared("secrets", "newer_accounts"),
            &json!({"format": 1, "mode": "per-app", "apps": {"bazarr": newer}}).to_string(),
        );
        write(&in_folder("download_vpn", "user"), "vpnuser-kestrel\n");
        write(&in_folder("download_vpn", "password"), "OrchidValley-pw\n");
        write(
            &in_folder("download_vpn", "wireguard"),
            "[Interface]\nPrivateKey = WgPrivateKeyWithoutDigits+abc=\nAddress = 10.2.0.2/32\n",
        );
        write(
            "secrets/jellyfin-readiness.key",
            "abcdefabcdefabcdefabcdefabcdef12\n",
        );
        write(
            &in_folder("streaming_key", "file"),
            "fedcbafedcbafedcbafedcbafedcba34\n",
        );
        write("secrets/added-later/token", "SilverBirchRoad\n");
        let mut pairing = json!({"address": "100.64.0.7", "host_name": "grandma", "port": 8765,
            "user": "slot-ab12", "key": "NestRepositoryKey-xyz", "quota_gb": 100, "from": "Grandma's house"});
        pairing[&pass] = json!("NestSlotPassword-xyz");
        write(
            &format!("{}/private/client.json", common::shared("nest", "folder")),
            &pairing.to_string(),
        );
        let known = known_secrets_with(&json!({}), &root, &[]);
        let missed: Vec<&str> = [
            ("an app's password", "Pw-from-the-store"),
            ("an app's login", "neko_ab12cd"),
            ("a newer app's login", "neko_ef34gh"),
            ("the dashboard PIN", "48151623"),
            ("the shared folders' password", "LemonTreeHarbour"),
            ("a server secret added later", "QuietMeadowLane"),
            ("the download VPN's user", "vpnuser-kestrel"),
            ("the download VPN's password", "OrchidValley-pw"),
            ("the WireGuard file's key", "WgPrivateKeyWithoutDigits+abc="),
            (
                "Jellyfin's key for NekoServer",
                "abcdefabcdefabcdefabcdefabcdef12",
            ),
            ("the TMDB key", "fedcbafedcbafedcbafedcbafedcba34"),
            ("a secret file added later", "SilverBirchRoad"),
            ("a Family Nest's password", "NestSlotPassword-xyz"),
            ("a Family Nest's repository key", "NestRepositoryKey-xyz"),
        ]
        .into_iter()
        .filter(|(_, value)| redact(&format!("it said {value} here"), &known).contains(value))
        .map(|(what, _)| what)
        .collect();
        assert!(missed.is_empty(), "reached the model: {missed:?}");
        assert!(known.iter().all(|k| !k.contains("10.2.0.2")), "{known:?}");
        // What is beside them and is no secret stays readable.
        let line = "verified per-app slot for Grandma's house at 100.64.0.7, Address = 10.2.0.2/32";
        assert_eq!(redact(line, &known), line);
        let _ = std::fs::remove_dir_all(&root);
    }

    /// Ask Neko takes out what is in the secrets folders (known_secrets reads them whole),
    /// so every place shared.json keeps a secret on the app SSD must lie in one of them:
    /// the logins' store, the download VPN's folder, the TMDB key's (now and before) and
    /// Family Nest's private folder, and any other place it names in a folder called
    /// secrets or private. A secret kept somewhere else would reach the model: it fails here.
    #[test]
    fn secrets_are_kept_where_neko_reads() {
        fn texts(v: &Value, out: &mut Vec<String>) {
            match v {
                Value::String(s) => out.push(s.clone()),
                Value::Object(m) => m.values().for_each(|v| texts(v, out)),
                Value::Array(a) => a.iter().for_each(|v| texts(v, out)),
                _ => {}
            }
        }
        let mut places: Vec<String> = [
            common::shared("secrets", "accounts"),
            common::shared("download_vpn", "folder"),
            common::shared("streaming_key", "folder"),
            common::shared("streaming_key", "old"),
        ]
        .map(str::to_string)
        .into();
        places.push(format!("{}/private", common::shared("nest", "folder")));
        let mut all = vec![];
        texts(&common::SHARED, &mut all);
        places.extend(all.into_iter().filter(|t| {
            !t.starts_with('/')
                && !t.contains(' ')
                && t.split('/')
                    .any(|part| part == "secrets" || part == "private")
        }));
        let folders = common::shared_list(&["secrets", "folders"]);
        for place in &places {
            assert!(
                folders
                    .iter()
                    .any(|f| place == f || place.starts_with(&format!("{f}/"))),
                "{place} keeps a secret where Ask Neko does not read: add its folder to \"folders\" under \"secrets\" in shared.json"
            );
        }
        assert!(places.len() > 5, "{places:?}");
    }

    #[test]
    fn the_summary_names_what_needs_attention_the_backups_drives_and_apps() {
        let status = json!({"version": "0.49.0",
            "alerts": [{"id": "backup:host", "title": "Server settings backup failed", "level": "critical"}],
            "backups": [{"id": "host", "name": "Server settings backup", "status": "fail", "reason": "No space left"}],
            "storage": [{"name": "Media drive", "status": "mounted", "total": 20_000_000_000u64, "used": 8_000_000_000u64}],
            "applications": [{"name": "Jellyfin", "state": "running", "health": "unhealthy"}]});
        let s = readings(&status, 1_800_000_000.0);
        assert!(s.contains("NekoServer 0.49.0"));
        assert!(s.contains("Alert: Server settings backup failed (urgent)"));
        assert!(s.contains("Backup Server settings backup: failed (No space left)"));
        assert!(s.contains("Drive Media drive: connected, 12.0 GB free"));
        assert!(s.contains("App Jellyfin: running, failed its health check"));
    }

    /// "When were my photos last backed up?": the model is told when each backup last
    /// worked and runs next, not only its state, so it need not say it does not know or
    /// make a time up.
    #[test]
    fn the_summary_says_when_each_backup_last_worked_and_runs_next() {
        let now = 1_800_000_000.0;
        let status = json!({"backups": [
            {"name": "Photo archive", "status": "pass", "last_success": now - 3.0 * 86_400.0,
             "timer": {"next_run_at": now + 4.0 * 86_400.0}},
            {"name": "Weekly USB copy", "status": "fail", "reason": "Plug it in", "last_success": null,
             "timer": {"next_run_at": now + 5.0 * 3600.0}},
            {"name": "Server settings backup", "status": "pass", "last_success": now + 7200.0}]});
        let s = readings(&status, now);
        assert!(
            s.contains(
                "Backup Photo archive: completed; last success 3 days ago, next run in 4 days"
            ),
            "{s}"
        );
        assert!(
            s.contains(
                "Backup Weekly USB copy: failed (Plug it in); no success yet, next run in 5 hours"
            ),
            "{s}"
        );
        // Stamped by a clock that was ahead: no age is made up for it.
        assert!(
            s.contains("Backup Server settings backup: completed\n")
                || s.ends_with("Backup Server settings backup: completed"),
            "{s}"
        );
    }

    /// With the HDD away, a backup says it can't run until the HDD is back, not just
    /// "pass; next run in 6 hours". The app updates and an upgrade never started are not
    /// called backups, so they cannot spoil "Is everything backed up?".
    #[test]
    fn the_summary_says_which_backups_wait_and_which_jobs_are_no_backups() {
        let now = 1_800_000_000.0;
        let waiting = "The media drive is not connected, so this backup can't run until it is connected again.";
        let status = json!({"backups": [
            {"id": "host", "name": "Server settings backup", "status": "pass", "last_success": now - 3600.0,
             "timer": {"next_run_at": now + 6.0 * 3600.0}, "blocked": waiting},
            {"id": "updates", "name": "Weekly app updates", "status": "pass", "last_success": now - 3600.0},
            {"id": "maintenance", "name": "Monthly check and snapshot", "status": "pass", "last_success": now - 3600.0},
            {"id": "upgrade", "name": "NekoServer upgrade", "status": "unknown", "reason": "No recorded successful run",
             "last_success": null, "last_attempt": null}]});
        let s = readings(&status, now);
        assert!(
            s.contains(&format!("Backup Server settings backup: completed; last success 60 minutes ago, next run in 6 hours; {waiting}")),
            "{s}"
        );
        assert!(
            s.contains("Job Weekly app updates (not a backup): completed"),
            "{s}"
        );
        assert!(!s.contains("Backup Weekly app updates"), "{s}");
        // The monthly run makes a snapshot: a backup.
        assert!(
            s.contains("Backup Monthly check and snapshot: completed"),
            "{s}"
        );
        assert!(!s.contains("NekoServer upgrade"), "{s}");
        // An upgrade that ran is said, as a job.
        let ran = json!({"backups": [{"id": "upgrade", "name": "NekoServer upgrade", "status": "fail",
            "reason": "Failed: download", "last_success": null, "last_attempt": now - 60.0}]});
        assert!(readings(&ran, now)
            .contains("Job NekoServer upgrade (not a backup): failed (Failed: download)"));
    }

    /// The model gets each alert's own words of what to do, not only its title ("Media drive
    /// is almost full"), and with many things wrong the urgent ones come first.
    #[test]
    fn the_summary_says_what_to_do_about_the_urgent_things_first() {
        let now = 1_800_000_000.0;
        let fail = |id: &str, name: &str| {
            json!({"id": id, "name": name, "status": "fail",
            "reason": "Failed while writing the snapshot: No space left on device.", "last_success": now - 3.0 * 86_400.0})
        };
        // Readings with many things wrong, with the collector's own alerts for them.
        let mut status = json!({"generated_at": now,
            "notifications": {"status": "fail"},
            "battery": {"discharging": true, "percent": 23.0},
            "tailscale": {"state": "NeedsLogin", "signed_in_before": true},
            "metrics": {"memory_percent": 98.0},
            "storage": [{"id": "media_hdd", "name": "Media drive", "status": "mounted", "used_percent": 98.0,
                "total": 4e12, "used": 3.92e12}],
            "applications": [{"id": "jellyfin", "name": "Jellyfin", "state": "exited", "health": "unknown"},
                {"id": "immich", "name": "Immich", "state": "running", "health": "unhealthy"},
                {"id": "seerr", "name": "Seerr", "state": "restarting", "health": "unknown"}],
            "backups": [fail("host", "Server settings backup"), fail("applications", "Media application snapshot"),
                fail("database", "Immich database"), fail("archive", "Photo archive")]});
        status["alerts"] = collect::alerts(&status);
        assert!(status["alerts"].as_array().unwrap().len() >= 10);
        let levels: Vec<&Value> = status["alerts"]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| &a["level"])
            .collect();
        assert!(
            levels
                .windows(2)
                .any(|w| w[0] == "warning" && w[1] == "critical"),
            "the collector's own order is not by urgency"
        );
        let s = summary(&status, now);
        let attention: Vec<&str> = s.lines().filter(|l| l.starts_with("Alert:")).collect();
        let urgent = attention
            .iter()
            .take_while(|l| l.contains("(urgent)"))
            .count();
        assert!(
            attention[urgent..].iter().all(|l| !l.contains("(urgent)")),
            "{s}"
        );
        assert!(urgent >= 5, "{s}");
        // What to do, in the alert's own words.
        assert!(
            s.contains("Alert: Media drive is almost full (urgent): "),
            "{s}"
        );
        assert!(s.contains("sudo tailscale up"), "{s}");
        // And the rest still fits.
        assert!(
            s.contains("Drive Media drive: connected, 80.0 GB free"),
            "{s}"
        );
        assert!(s.contains("App Seerr: restarting"), "{s}");
        assert!(s.contains("Backup Photo archive: failed"), "{s}");
    }

    /// "What's using the CPU?": the model is given the PC's processor, memory and
    /// temperature and each app's use, as Home and Your apps show them.
    #[test]
    fn the_summary_says_how_busy_the_pc_and_each_app_is() {
        let status = json!({
            "metrics": {"cpu_percent": 87.4, "memory_percent": 61.0, "memory_used": 9.5e9,
                "memory_total": 15.6e9, "temperature": 78.6, "uptime_seconds": 3600},
            "applications": [
                {"name": "Jellyfin", "state": "running", "health": "healthy", "cpu_percent": 312.5, "memory_used": 1.2e9},
                {"name": "Immich", "state": "running", "health": "healthy", "cpu_percent": 0.4, "memory_used": 8.0e8},
                {"name": "Seerr", "state": "exited", "health": "unknown", "cpu_percent": null, "memory_used": null}]});
        let s = readings(&status, 0.0);
        assert!(
            s.contains("This server: processor 87% busy, memory 61% used (9.5 of 15.6 GB), processor temperature 79 °C"),
            "{s}"
        );
        assert!(
            s.contains(
                "App Jellyfin: running, using 312% processor (100% is one core) and 1.2 GB memory"
            ),
            "{s}"
        );
        assert!(s.contains("App Immich: running, using 0% processor"), "{s}");
        assert!(
            s.contains("App Seerr: stopped\n") || s.ends_with("App Seerr: stopped"),
            "{s}"
        );
        // Nothing read: no line made up.
        assert!(!readings(&json!({"metrics": {"cpu_percent": null}}), 0.0).contains("This server:"));
    }

    /// An unreadable status file (read as {}) never tells the model "Nothing needs
    /// attention", and old readings are never handed over as "The dashboard now".
    #[test]
    fn missing_or_old_readings_are_never_passed_off_as_current() {
        let now = 1_800_000_000.0;
        // No readings (the file is missing, empty or not JSON: common::json gives {}).
        for none in [json!({}), json!(null), json!({"version": "0.50.0"})] {
            let s = summary(&none, now);
            assert_eq!(s, NO_READINGS, "{none}");
            assert!(!s.contains("No active alerts.\n"));
        }
        let taken =
            |age: f64| json!({"version": "0.50.0", "generated_at": now - age, "alerts": []});
        // Fresh: "now", and with nothing in the list, nothing needs attention.
        let fresh = summary(&taken(40.0), now);
        assert!(
            fresh.starts_with("The dashboard now:\nNekoServer 0.50.0\nNo active alerts."),
            "{fresh}"
        );
        // Old: how old, never "now".
        for (age, said) in [
            (20.0 * 60.0, "20 minutes"),
            (3.0 * 3600.0, "3 hours"),
            (2.0 * 86_400.0, "2 days"),
            (3600.0, "60 minutes"),
        ] {
            let old = summary(&taken(age), now);
            assert!(
                old.starts_with(&format!("The dashboard as it was {said} ago")),
                "{old}"
            );
            assert!(!old.contains("The dashboard now"), "{old}");
        }
        // A few seconds ahead of the clock (two clocks read a moment apart) is still now.
        assert!(summary(&taken(-30.0), now).starts_with("The dashboard now:"));
        // The model is handed the summary's own heading, not a fixed "now".
        let m = messages("why", &summary(&taken(7200.0), now), None, &[], &[]);
        let user = m[1]["content"].as_str().unwrap();
        assert!(
            user.contains("as it was 2 hours ago") && !user.contains("The dashboard now"),
            "{user}"
        );
    }

    /// Readings stamped in the future are never "now", and readings without an "alerts"
    /// list never say "Nothing needs attention".
    #[test]
    fn readings_from_the_future_or_without_a_list_are_not_passed_off_as_sound() {
        let now = 1_800_000_000.0;
        let taken =
            |ahead: f64| json!({"version": "0.50.0", "generated_at": now + ahead, "alerts": []});
        // A day ahead (the clock was wrong when the collector last ran, and it has not
        // run since): the time is not known, never "now" and never an age.
        for ahead in [61.0, 3600.0, 86_400.0] {
            let s = summary(&taken(ahead), now);
            assert!(s.starts_with(TIME_NOT_KNOWN), "{ahead}: {s}");
            assert!(s.contains("the time of the readings is not known"), "{s}");
            assert!(
                !s.contains("The dashboard now") && !s.contains(" ago"),
                "{s}"
            );
            // The readings themselves are still handed over.
            assert!(s.contains("NekoServer 0.50.0\nNo active alerts."), "{s}");
        }
        assert!(summary(&taken(59.0), now).starts_with("The dashboard now:"));
        // No "alerts" list at all (not the collector's own file, or half of one): what
        // needs attention is not known, which is not "nothing".
        for odd in [
            json!({"generated_at": now}),
            json!({"generated_at": now, "alerts": null}),
            json!({"generated_at": now, "alerts": "none"}),
        ] {
            let s = summary(&odd, now);
            assert!(s.contains(NO_ATTENTION_LIST), "{odd}: {s}");
            assert!(!s.contains("No active alerts."), "{odd}: {s}");
        }
        // An empty list is the collector saying that nothing does.
        let none = summary(&json!({"generated_at": now, "alerts": []}), now);
        assert!(none.contains("No active alerts.") && !none.contains(NO_ATTENTION_LIST));
    }

    /// The collector gives a drive's "total" and "used", never "free": the summary works
    /// out what is free from those two.
    #[test]
    fn a_drives_free_space_is_worked_out_from_the_collectors_own_row() {
        // The row as the collector makes it, filled in as it fills a mounted drive.
        let mut row = collect::drive_row(
            "media_hdd",
            "Media drive",
            Path::new("/mnt/nekoserver-media"),
            &json!("mounted"),
        );
        assert!(row.get("total").is_some() && row.get("used").is_some());
        assert!(row.get("free").is_none(), "the collector gives no \"free\"");
        let not_mounted = readings(&json!({"storage": [row.clone()]}), 0.0);
        assert!(
            not_mounted.contains("Drive Media drive: connected, ? free"),
            "{not_mounted}"
        );
        row["total"] = json!(2_000_000_000_000u64);
        row["used"] = json!(1_487_500_000_000u64);
        let s = readings(&json!({"storage": [row]}), 0.0);
        assert!(
            s.contains("Drive Media drive: connected, 512.5 GB free"),
            "{s}"
        );
        // A reading that makes no sense (more used than there is) is never a negative.
        let odd =
            json!({"storage": [{"name": "SSD", "status": "mounted", "total": 10, "used": 20}]});
        assert!(readings(&odd, 0.0).contains("Drive SSD: connected, 0.0 GB free"));
    }

    #[test]
    fn an_item_names_the_log_that_explains_it() {
        let status = json!({"alerts": [
            {"id": "backup:host", "title": "Server settings backup", "detail": "failed"},
            {"id": "app:jellyfin", "title": "Jellyfin needs attention", "detail": "exited"},
            {"id": "mount:media_hdd", "title": "Media drive", "detail": "missing"}]});
        assert_eq!(
            item(&status, "backup:host").unwrap().1,
            Source::Unit("nekoserver-host-backup.service".into())
        );
        assert_eq!(
            item(&status, "app:jellyfin").unwrap().1,
            Source::App("jellyfin".into())
        );
        assert_eq!(item(&status, "mount:media_hdd").unwrap().1, Source::None);
        assert!(item(&status, "app:unknown").is_none());
        assert_eq!(
            item(&status, "backup:host").unwrap().0,
            "Server settings backup: failed"
        );
    }

    #[test]
    fn a_question_and_an_item_id_are_checked() {
        assert_eq!(question(&json!("  why?  ")).as_deref(), Some("why?"));
        assert!(question(&json!("")).is_none());
        assert!(question(&json!(42)).is_none());
        assert_eq!(
            question(&json!("x".repeat(900))).unwrap().len(),
            QUESTION_CHARS
        );
        assert_eq!(question(&json!("a\u{7}b")).as_deref(), Some("ab"));
        assert_eq!(item_id(&json!("backup:host")), Some("backup:host"));
        for bad in [json!("../etc"), json!("a b"), json!(""), json!(1)] {
            assert!(item_id(&bad).is_none(), "{bad}");
        }
    }

    fn installed() -> (Value, Value) {
        let cfg = json!({"media": {"services": ["jellyfin", "sonarr"]}, "photos": {"deploy_immich": true},
            "nextcloud": {"enabled": false}, "assistant": {"wanted": true}});
        let status = json!({"backups": [
            {"id": "applications", "status": "pass"}, {"id": "host", "status": "fail"},
            {"id": "external", "status": "disabled"}, {"id": "maintenance", "status": "pass"}]});
        (cfg, status)
    }

    #[test]
    fn only_repairs_from_the_list_for_what_is_installed_are_offered() {
        let (cfg, status) = installed();
        let data = Path::new("/nonexistent/neko-assist");
        let ids: Vec<String> = offered(&cfg, &status, data)
            .into_iter()
            .map(|r| r.0)
            .collect();
        assert_eq!(
            ids,
            [
                "restart_app:jellyfin",
                "restart_app:immich",
                "restart_app:sonarr",
                "restart_app:bazarr",
                "update_check",
                "run_job:applications",
                "run_job:host"
            ]
        );
    }

    #[test]
    fn a_repair_is_checked_against_the_list_and_what_is_installed() {
        let (cfg, status) = installed();
        let data = Path::new("/nonexistent/neko-assist");
        let ok = |id: &str| repair(&cfg, &status, data, id);
        assert!(ok("restart_app:jellyfin")
            .unwrap()
            .does
            .starts_with("Restarts Jellyfin"));
        assert!(ok("update_check").is_ok());
        let backup = ok("run_job:applications").unwrap();
        assert!(backup.warning.contains("pause"), "{backup:?}");
        assert!(ok("run_job:host").unwrap().warning.is_empty());
        for refused in [
            "restart_app:radarr",    // not installed
            "restart_app:../../etc", // not an app
            "run_job:external",      // switched off
            "run_job:maintenance",   // not one run_job may start
            "update_app:jellyfin",   // no version waiting
            "update_check:now",      // update_check takes nothing
            "format_disk:sda",       // not a repair at all
            "rm -rf /",
            "",
        ] {
            assert!(ok(refused).is_err(), "{refused}");
        }
    }

    /// Approve installs the version the card named, never a newer one found meanwhile.
    #[test]
    fn approve_installs_only_the_version_the_card_showed() {
        let (cfg, status) = installed();
        let data =
            crate::testkit::temp_dir().join(format!("neko-assist-update-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&data);
        let waiting = |versions: &[(&str, &str)]| {
            let list: Vec<Value> = versions
                .iter()
                .map(|(version, sig)| json!({"version": version, "sig": sig}))
                .collect();
            crate::updates::save_pending(
                &data,
                &json!({"format": "neko-pending-updates-v1", "apps": {"jellyfin": list}}),
            )
            .unwrap();
        };
        let (first, second) = ("a".repeat(16), "b".repeat(16));
        waiting(&[("10.9.1", &first)]);
        let card = repair(&cfg, &status, &data, "update_app:jellyfin").unwrap();
        assert!(card.does.contains("to 10.9.1 now"), "{card:?}");
        assert_eq!(card.sig, first);
        // Unchanged between the card and Approve: that version is installed.
        let now = repair(&cfg, &status, &data, "update_app:jellyfin").unwrap();
        assert_eq!(approved_update(&now, &card.sig), Ok(first.clone()));
        // The daily check found a newer one meanwhile: refused, nothing is installed.
        waiting(&[("10.9.1", &first), ("10.9.2", &second)]);
        let now = repair(&cfg, &status, &data, "update_app:jellyfin").unwrap();
        assert_eq!(now.sig, second);
        assert_eq!(approved_update(&now, &card.sig), Err(NEWER_ARRIVED));
        // A press that names no version (an older page) installs nothing either.
        assert_eq!(approved_update(&now, ""), Err(NEWER_ARRIVED));
        // The other repairs have no target that can change, and carry no signature.
        assert_eq!(
            repair(&cfg, &status, &data, "restart_app:jellyfin")
                .unwrap()
                .sig,
            ""
        );
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn a_backup_is_refused_while_another_job_runs_or_a_lock_is_held() {
        let lock =
            crate::testkit::temp_dir().join(format!("neko-assist-lock-{}", std::process::id()));
        std::fs::write(&lock, "").unwrap();
        assert_eq!(job_blocked(&lock, &|_| false), None);
        let busy = job_blocked(&lock, &|unit| unit == "nekoserver-photo-backup.service");
        assert_eq!(busy.as_deref(), Some("Weekly USB copy is running now."));
        let held_open = std::fs::File::open(&lock).unwrap();
        use std::os::unix::io::AsRawFd;
        assert_eq!(
            unsafe { libc::flock(held_open.as_raw_fd(), libc::LOCK_EX) },
            0
        );
        // flock locks belong to the open file: this function's own open is another one.
        let said = job_blocked(&lock, &|_| false);
        assert_eq!(said.as_deref(), Some(Operation::Drives.said()));
        drop(held_open);
        assert_eq!(job_blocked(&lock, &|_| false), None);
        let _ = std::fs::remove_file(&lock);
    }

    #[test]
    fn only_an_exact_action_line_from_the_list_counts() {
        let offered = vec![
            ("restart_app:jellyfin".to_string(), String::new()),
            ("update_check".to_string(), String::new()),
        ];
        assert_eq!(
            suggested("It stopped.\nACTION: restart_app:jellyfin", &offered).as_deref(),
            Some("restart_app:jellyfin")
        );
        assert_eq!(
            suggested("ACTION: `update_check`.", &offered).as_deref(),
            Some("update_check")
        );
        // Dressed up in Markdown, as small models write it.
        assert_eq!(
            suggested(
                "**ACTION: restart_app:jellyfin:**  \nJellyfin stopped.",
                &offered
            )
            .as_deref(),
            Some("restart_app:jellyfin")
        );
        assert_eq!(
            suggested("_ACTION:_ `update_check`", &offered).as_deref(),
            Some("update_check")
        );
        assert_eq!(suggested("**ACTION: restart_app:radarr**", &offered), None);
        assert_eq!(suggested("ACTION: restart_app:radarr", &offered), None);
        assert_eq!(suggested("ACTION: sudo rm -rf /", &offered), None);
        assert_eq!(suggested("restart_app:jellyfin would help", &offered), None);
        assert_eq!(suggested("", &offered), None);
    }

    #[test]
    fn the_prompt_lists_only_the_repairs_offered() {
        let m = messages(
            "why",
            "",
            None,
            &[("update_check".into(), "look now".into())],
            &[],
        );
        let system = m[0]["content"].as_str().unwrap();
        assert!(system.contains("- update_check: look now"));
        assert!(system.contains("exactly one line \"ACTION: <id>\""));
        assert!(system.contains("starts \"BUG REPORT:\""));
        // The markers are a protocol the dashboard reads too: their bytes are pinned.
        assert_eq!(
            (ACTION_MARKER, BUG_REPORT_MARKER),
            ("ACTION:", "BUG REPORT:")
        );
        assert!(system.contains("cannot run commands"));
        assert!(!system.contains("restart_app"));
    }

    /// "How do I get a deleted photo back?", "How do I add a family member?", "How do I
    /// update NekoServer?", "Why is the TV not playing this film?": no reading answers
    /// these, so the guides' own steps are given to the model, and each one is checked
    /// against its guide here, so the two cannot drift apart.
    #[test]
    fn the_guides_say_what_neko_is_told() {
        let guide = |name: &str| {
            std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join(name))
                .unwrap()
        };
        let checks: [(&str, &[&str]); 7] = [
            (
                "RECOVERY.md",
                &[
                    "Trash",
                    "30 days",
                    "1. Restore something from a backup",
                    "Photos and videos (Immich)",
                ],
            ),
            (
                "RECOVERY.md",
                &["Deleted files", "at the bottom left", "Nextcloud files"],
            ),
            (
                "RECOVERY.md",
                &["not backed up", "Radarr", "Sonarr", "Lidarr"],
            ),
            (
                "README.md",
                &[
                    "Someone else in the family",
                    "Administration",
                    "Create user",
                    "Accounts",
                    "Parental control",
                ],
            ),
            (
                "README.md",
                &[
                    "Updating to a newer release",
                    "git pull",
                    "sudo bash install.sh",
                ],
            ),
            (
                "GATEWAY.md",
                &[
                    "On a TV",
                    "LG",
                    "Samsung",
                    "Roku",
                    "HDMI cable",
                    "Casting from the phone",
                    ":8443",
                ],
            ),
            // "How do I add a drive?"
            (
                "DASHBOARD.md",
                &[
                    "Media folders",
                    "Add a folder",
                    "Pick a folder",
                    "Use it where it is",
                    "New downloads go there",
                ],
            ),
        ];
        for (n, (file, words)) in checks.iter().enumerate() {
            let text = guide(file);
            for word in *words {
                assert!(GUIDES[n].contains(word), "{n}: {word} not in {}", GUIDES[n]);
                assert!(text.contains(word), "{file} no longer says {word}");
            }
        }
        assert!(guide("RECOVERY.md").contains("sudo bash install.sh --recover"));
        let dashboard = guide("DASHBOARD.md");
        for word in [
            "**App updates**",
            "**NekoServer upgrade**",
            "**Linux updates**",
            "**Upgrade NekoServer** (with the PIN)",
            "**Update now**",
            "Step-by-step guides",
            "## A report for a helper",
            "**Make a report**",
            "sudo bash install.sh --report",
        ] {
            assert!(
                dashboard.contains(word),
                "DASHBOARD.md no longer says {word}"
            );
        }
        // Every line is in the prompt, with the rule to keep to them.
        let m = messages("How do I add my son?", "", None, &[], &[]);
        let system = m[0]["content"].as_str().unwrap();
        for line in GUIDES {
            assert!(system.contains(line), "{line}");
        }
        assert!(system.contains("never make steps up"), "{system}");
        assert!(system.contains("not about this server"), "{system}");
    }

    /// A question in Hebrew, Spanish or German comes with English instructions and English
    /// readings, so the model must be told to answer in the question's language, or a small
    /// model answers in English.
    #[test]
    fn the_model_is_told_to_answer_in_the_questions_language() {
        let m = messages("¿Está bien mi servidor?", "", None, &[], &[]);
        let system = m[0]["content"].as_str().unwrap();
        assert!(
            system.contains("in the language the question is written in"),
            "{system}"
        );
        assert!(m[1]["content"]
            .as_str()
            .unwrap()
            .starts_with("¿Está bien mi servidor?"));
    }

    /// A stand-in for Ollama: answers one request with `reply` (status line, headers and
    /// body), or holds the connection without a word when `reply` is None.
    fn fake_ollama(reply: Option<String>) -> (String, std::thread::JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap().to_string();
        let handle = std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            let mut got = vec![0u8; 65536];
            let _ = s.set_read_timeout(Some(Duration::from_secs(2)));
            let n = s.read(&mut got).unwrap_or(0);
            if let Some(r) = reply {
                let _ = s.write_all(r.as_bytes());
            } else {
                std::thread::sleep(Duration::from_secs(3));
            }
            String::from_utf8_lossy(&got[..n]).to_string()
        });
        (address, handle)
    }

    fn collect(
        address: &str,
        limits: &Limits,
    ) -> (std::result::Result<String, String>, Vec<String>) {
        let mut pieces = vec![];
        let result = stream(
            address,
            "qwen3.5:4b",
            2,
            &json!([{"role": "user", "content": "why"}]),
            limits,
            &|| true,
            &mut |p| pieces.push(p.to_string()),
        );
        (result, pieces)
    }

    #[test]
    fn the_answer_is_passed_on_as_it_comes() {
        let body = [
            r#"{"message":{"content":"The disk "},"done":false}"#,
            r#"{"message":{"content":"is full.\nACTION: update_check"},"done":false}"#,
            r#"{"message":{"content":""},"done":true}"#,
        ]
        .join("\n");
        let (address, server) = fake_ollama(Some(format!(
            "HTTP/1.0 200 OK\r\nContent-Type: application/x-ndjson\r\n\r\n{body}\n"
        )));
        let (answer, pieces) = collect(&address, &LIMITS);
        assert_eq!(answer.unwrap(), "The disk is full.\nACTION: update_check");
        assert_eq!(pieces[0], "The disk ");
        let asked = server.join().unwrap();
        assert!(asked.starts_with("POST /api/chat HTTP/1.0"), "{asked}");
        assert!(asked.contains(r#""model":"qwen3.5:4b""#) && asked.contains(r#""stream":true"#));
        // Asked to answer at once, without thinking aloud first.
        assert!(asked.contains(r#""think":false"#), "{asked}");
        // With the threads of its processor share, never one per core.
        assert!(asked.contains(r#""num_thread":2"#), "{asked}");
    }

    /// Making a question ready runs up to three commands; together they must end inside
    /// the web service's 15-second wait, or the page says "unavailable" a moment before
    /// the question is ready.
    #[test]
    fn making_a_question_ready_ends_inside_the_web_services_wait() {
        // Everything it may take, with room to spare under the web service's wait.
        assert!(PREPARE + MODELS_WAIT + Duration::from_secs(1) < crate::serve::CONTROL_WAIT);
        // The app SSD's check and the look at the models come first, inside PREPARE.
        let ssd_check = Duration::from_secs(crate::backup::FINDMNT_WAIT);
        assert!(ssd_check + MODELS_WAIT <= PREPARE);
        let source = include_str!("control.rs");
        let asking = &source[source.find("fn assistant(").unwrap()..];
        assert!(asking.find("+ assist::PREPARE").unwrap() < asking.find("guarded_ssd").unwrap());
        let app = Source::App("jellyfin".into());
        let given = std::cell::RefCell::new(vec![]);
        // docker answers after `slow`; each call notes the time limit it was given.
        let docker = |slow: Duration| {
            let given = &given;
            move |args: &[&str], limit: u64| {
                given.borrow_mut().push(limit);
                std::thread::sleep(slow);
                match args[1] {
                    "ps" => (0, "abc123\n".to_string()),
                    _ => (0, "line one\nline two\n".to_string()),
                }
            }
        };
        // In time: both commands run, each with no more than what is left.
        let until = Instant::now() + PREPARE;
        let read = log_lines_with(&app, until, &docker(Duration::ZERO));
        assert_eq!(
            read.as_deref().map(str::trim_end),
            Some("line one\nline two")
        );
        assert!(
            given
                .borrow()
                .iter()
                .all(|limit| *limit <= PREPARE.as_secs()),
            "{given:?}"
        );
        assert_eq!(given.borrow().len(), 2);
        // A slow first command uses the time up: the second is not started at all, and
        // the log is "not in time" (None), never an empty log passed off as one.
        given.borrow_mut().clear();
        let until = Instant::now() + Duration::from_millis(2500);
        let started = Instant::now();
        let read = log_lines_with(&app, until, &docker(Duration::from_millis(1700)));
        assert_eq!(read, None);
        assert_eq!(
            *given.borrow(),
            [2],
            "one command, given the 2 whole seconds left"
        );
        assert!(started.elapsed() < Duration::from_millis(2500));
        // No time left: nothing is run.
        given.borrow_mut().clear();
        assert_eq!(
            log_lines_with(&app, Instant::now(), &docker(Duration::ZERO)),
            None
        );
        assert_eq!(
            log_lines_with(
                &Source::Unit("x.service".into()),
                Instant::now(),
                &docker(Duration::ZERO)
            ),
            None
        );
        assert!(given.borrow().is_empty());
        // A command that failed in time is "no log".
        let failed = |_: &[&str], _: u64| (1, String::new());
        let later = Instant::now() + PREPARE;
        assert_eq!(
            log_lines_with(&Source::Unit("x.service".into()), later, &failed).as_deref(),
            Some("")
        );
        // No such container (docker ps prints nothing) is "no log" too.
        let none = |_: &[&str], _: u64| (0, String::new());
        assert_eq!(log_lines_with(&app, later, &none).as_deref(), Some(""));
        // The control service starts the clock before it asks Ollama for its models (what
        // it tells the model about a late log is run in control.rs's own test).
        let control = include_str!("control.rs");
        let asks = &control[control.find("fn assistant(").unwrap()..];
        assert!(
            asks.find("Instant::now() + assist::PREPARE").unwrap()
                < asks.find("assist::ollama_models").unwrap()
        );
    }

    /// A command ended by its time limit (whole seconds, so a moment before the deadline)
    /// is "not in time", never "no log", and the model is told that the log is missing.
    #[test]
    fn a_log_command_that_runs_out_of_time_is_late_not_empty() {
        // As common::probe ends a command: after its limit, with a failure and no output.
        let hangs = |_: &[&str], limit: u64| {
            std::thread::sleep(Duration::from_secs(limit));
            (-1, String::new())
        };
        // 1.6 s left: the command gets 1 s and is ended 0.6 s before the deadline.
        let soon = || Instant::now() + Duration::from_millis(1600);
        let until = soon();
        assert_eq!(
            log_lines_with(&Source::Unit("x.service".into()), until, &hangs),
            None
        );
        assert!(Instant::now() < until, "ended before the deadline");
        // docker ps hanging is the same: not "no such container".
        assert_eq!(
            log_lines_with(&Source::App("jellyfin".into()), soon(), &hangs),
            None
        );
        // docker ps answers, docker logs hangs: late as well.
        let logs_hang = |args: &[&str], limit: u64| match args[1] {
            "ps" => (0, "abc123\n".to_string()),
            _ => hangs(args, limit),
        };
        assert_eq!(
            log_lines_with(&Source::App("jellyfin".into()), soon(), &logs_hang),
            None
        );
    }

    /// A connection closed before "done": true is not a whole answer: it is not shown as
    /// one, and no repair is read from it.
    #[test]
    fn an_answer_that_closes_before_done_is_cut_off_not_complete() {
        let body = [
            r#"{"message":{"content":"Restart Jellyfin.\nACTION: restart_app:jellyfin"},"done":false}"#,
            r#"{"message":{"content":" It has"},"done":false}"#,
        ]
        .join("\n");
        let (address, _) = fake_ollama(Some(format!(
            "HTTP/1.0 200 OK\r\nContent-Type: application/x-ndjson\r\n\r\n{body}\n"
        )));
        let (answer, pieces) = collect(&address, &LIMITS);
        assert_eq!(answer.unwrap_err(), CUT_OFF);
        // The page still gets what came, to show it marked as cut off.
        assert_eq!(
            pieces.concat(),
            "Restart Jellyfin.\nACTION: restart_app:jellyfin It has"
        );
    }

    /// The same answer as its page gets it: failed, not done, and no repair, though its
    /// text names one that is on offer.
    #[test]
    fn a_cut_off_answer_offers_no_repair() {
        let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let said = "Restart Jellyfin.\nACTION: restart_app:jellyfin";
        let body = json!({"message": {"content": said}, "done": false});
        let (address, _) = fake_ollama(Some(format!("HTTP/1.0 200 OK\r\n\r\n{body}\n")));
        let offered = vec![("restart_app:jellyfin".to_string(), String::new())];
        // The text does name a repair on offer: a whole answer would have set it.
        assert_eq!(
            suggested(said, &offered).as_deref(),
            Some("restart_app:jellyfin")
        );
        let id = begin(
            Turn::take().unwrap(),
            "local".into(),
            address,
            "m".into(),
            2,
            json!([]),
            offered,
            LIMITS,
        )
        .unwrap();
        wait_until(|| asks().get(&id).is_some_and(|a| a.ended.is_some()));
        wait_until(|| Turn::take().is_some());
        let cut = progress(&id, "local").unwrap();
        assert_eq!(cut["failed"], format!("{ANSWER_CUT}. {CUT_OFF}"), "{cut}");
        assert_eq!(cut["done"], false, "{cut}");
        assert_eq!(cut["repair"], Value::Null, "{cut}");
        assert_eq!(cut["text"], said);
    }

    /// `keep` is asked while an answer streams steadily too, not only when a read times
    /// out, so the page leaving stops it.
    #[test]
    fn a_steadily_streaming_answer_stops_when_the_page_leaves() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap().to_string();
        let server = std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            let mut got = vec![0u8; 65536];
            let _ = s.read(&mut got);
            let _ = s.write_all(b"HTTP/1.0 200 OK\r\n\r\n");
            // A word every 20 ms for 6 seconds, unless the other side hangs up first.
            for sent in 0..300 {
                let line = "{\"message\":{\"content\":\"word \"},\"done\":false}\n";
                if s.write_all(line.as_bytes()).is_err() {
                    return sent;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            300
        });
        let limits = Limits {
            first: Duration::from_secs(5),
            next: Duration::from_secs(5),
            total: Duration::from_secs(30),
            abandon: Duration::from_secs(1),
        };
        let start = Instant::now();
        let leaves = Duration::from_millis(400);
        let mut pieces = 0;
        let result = stream(
            &address,
            "qwen3.5:4b",
            2,
            &json!([{"role": "user", "content": "why"}]),
            &limits,
            &|| start.elapsed() < leaves,
            &mut |_| pieces += 1,
        );
        let took = start.elapsed();
        assert!(
            result.unwrap_err().contains("stopped waiting"),
            "took {took:?}"
        );
        assert!(pieces > 5, "it was streaming: {pieces}");
        // Within about a second of the page leaving, not after the whole answer.
        assert!(took < leaves + Duration::from_millis(1800), "{took:?}");
        assert!(server.join().unwrap() < 300, "Ollama's side was hung up on");
    }

    #[test]
    fn the_threads_are_its_processor_share() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-assist-threads-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&data);
        std::fs::create_dir_all(data.join("reports")).unwrap();
        assert_eq!(threads(&data), 1); // no report: one, never all of them
        for (cpus, want) in [
            (r#""4""#, 4),
            ("2", 2),
            (r#""0""#, 1),
            (r#""lots""#, 1),
            ("99999", 256),
        ] {
            std::fs::write(
                data.join(REPORT),
                format!(r#"{{"model":"m","cpus":{cpus}}}"#),
            )
            .unwrap();
            assert_eq!(threads(&data), want, "{cpus}");
        }
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn ollama_stopped_is_not_available_right_now() {
        // Nothing listens there: a port just taken and let go.
        let free = TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .to_string();
        let why = collect(&free, &LIMITS).0.unwrap_err();
        assert!(why.contains("is not responding"), "{why}");
    }

    #[test]
    fn a_missing_model_says_it_is_not_there_yet() {
        let (address, _) = fake_ollama(Some(
            "HTTP/1.0 404 Not Found\r\n\r\n{\"error\":\"model 'qwen3.5:4b' not found\"}".into(),
        ));
        assert!(collect(&address, &LIMITS)
            .0
            .unwrap_err()
            .contains("not there yet"));
    }

    #[test]
    fn an_out_of_memory_model_is_said_as_such() {
        // The model's container was killed for its memory: Ollama says so, or the answer stops.
        let (address, _) = fake_ollama(Some("HTTP/1.0 500 Internal Server Error\r\n\r\n{\"error\":\"model runner has unexpectedly stopped, this may be due to resource limitations (out of memory)\"}".into()));
        assert!(collect(&address, &LIMITS)
            .0
            .unwrap_err()
            .contains("more memory"));
        let body = r#"{"message":{"content":"The "},"done":false}"#;
        let (address, _) = fake_ollama(Some(format!(
            "HTTP/1.0 200 OK\r\n\r\n{body}\n{{\"error\":\"signal: killed\"}}\n"
        )));
        assert!(collect(&address, &LIMITS)
            .0
            .unwrap_err()
            .contains("more memory"));
        // As Ollama says it when the model does not fit at all: what to do is said too.
        let (address, _) = fake_ollama(Some("HTTP/1.0 500 Internal Server Error\r\n\r\n{\"error\":\"model requires more system memory (5.5 GiB) than is available (3.1 GiB)\"}".into()));
        let why = collect(&address, &LIMITS).0.unwrap_err();
        assert!(why.contains("Ask again later"), "{why}");
        assert!(why.contains("choose a smaller model"), "{why}");
        assert!(include_str!("../../ASSISTANT.md").contains("## Changing your mind"));
        // Killed by the kernel for the apps' sake.
        let (address, _) = fake_ollama(Some(format!(
            "HTTP/1.0 200 OK\r\n\r\n{body}\n{{\"error\":\"an error was encountered while running the model: unexpected EOF\"}}\n"
        )));
        let why = collect(&address, &LIMITS).0.unwrap_err();
        assert!(why.contains("your apps needed the memory"), "{why}");
    }

    #[test]
    fn a_garbage_answer_is_only_text() {
        let body =
            "not json at all\n{\"message\":{\"content\":\"ACTION: rm -rf /\"},\"done\":true}\n";
        let (address, _) = fake_ollama(Some(format!("HTTP/1.0 200 OK\r\n\r\n{body}")));
        let answer = collect(&address, &LIMITS).0.unwrap();
        assert_eq!(
            suggested(&answer, &[("update_check".into(), String::new())]),
            None
        );
    }

    fn quick() -> Limits {
        Limits {
            first: Duration::from_millis(300),
            next: Duration::from_millis(300),
            total: Duration::from_secs(1),
            abandon: Duration::from_secs(10),
        }
    }

    #[test]
    fn a_model_too_slow_to_start_is_stopped() {
        let (address, _) = fake_ollama(None);
        let why = collect(&address, &quick()).0.unwrap_err();
        assert!(why.contains("too long"), "{why}");
    }

    /// An answer sent a byte at a time with no line's end never lets a read time out: its
    /// time limit must still end it, or it holds "one question at a time" for good.
    #[test]
    fn an_answer_that_never_ends_its_line_is_stopped_in_time() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap().to_string();
        std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            let _ = s.read(&mut [0u8; 65536]);
            let _ = s.write_all(b"HTTP/1.0 200 OK\r\n\r\n");
            // A byte every 50 ms for 10 s: faster than any read's time limit.
            for _ in 0..200 {
                if s.write_all(b"x").is_err() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
        });
        let limits = Limits {
            first: Duration::from_secs(1),
            next: Duration::from_secs(1),
            total: Duration::from_secs(2),
            abandon: Duration::from_secs(60),
        };
        let start = Instant::now();
        let result = stream(&address, "m", 1, &json!([]), &limits, &|| true, &mut |_| {});
        let took = start.elapsed();
        assert!(result.unwrap_err().contains("too long"), "took {took:?}");
        assert!(took < Duration::from_secs(4), "{took:?}");
    }

    /// An assistant that closes the connection at once did not "take too long to start
    /// answering": it is said to have hung up.
    #[test]
    fn an_assistant_that_hangs_up_at_once_is_not_called_slow() {
        let (address, _) = fake_ollama(Some(String::new()));
        let why = collect(&address, &LIMITS).0.unwrap_err();
        assert!(
            why.contains("ended the connection without answering"),
            "{why}"
        );
    }

    /// The asks share one slot: these tests take it in turn (and serve.rs's route test).
    pub(crate) static SERIAL: std::sync::Mutex<()> = std::sync::Mutex::new(());

    fn wait_until(mut ended: impl FnMut() -> bool) {
        let start = Instant::now();
        while !ended() {
            assert!(start.elapsed() < Duration::from_secs(10), "it never ended");
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    #[test]
    fn an_answer_is_read_back_by_its_owner_while_it_is_written() {
        let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let body = "{\"message\":{\"content\":\"Free some space.\\nACTION: update_check\"},\"done\":true}\n";
        let (address, _) = fake_ollama(Some(format!("HTTP/1.0 200 OK\r\n\r\n{body}")));
        let repairs = vec![("update_check".to_string(), String::new())];
        let id = begin(
            Turn::take().unwrap(),
            "token:abc".into(),
            address,
            "m".into(),
            2,
            json!([]),
            repairs,
            LIMITS,
        )
        .unwrap();
        assert_eq!(id.len(), 32);
        wait_until(|| progress(&id, "token:abc").unwrap()["done"] == true);
        let answer = progress(&id, "token:abc").unwrap();
        assert_eq!(answer["text"], "Free some space.\nACTION: update_check");
        assert_eq!(answer["repair"], "update_check");
        assert_eq!(answer["failed"], Value::Null);
        // Someone else's session, or an id never given, gets nothing.
        assert!(progress(&id, "token:other").is_none());
        assert!(progress(&id, "local").is_none());
        assert!(progress("0123456789abcdef0123456789abcdef", "token:abc").is_none());
        // The slot is free again once the answer has ended.
        wait_until(|| Turn::take().is_some());
    }

    /// An answer cut off part-way does not begin "Ask Neko is not available right now", since
    /// Neko did answer. Only a reason with no answer says that.
    #[test]
    fn a_cut_off_answer_says_it_was_cut_off() {
        assert_eq!(
            failed_words(LENGTH_LIMIT),
            "Neko's answer was cut off. It reached its length limit before the end. Ask about one thing at a time"
        );
        assert_eq!(
            failed_words(CUT_OFF),
            "Neko's answer was cut off. It stopped before the end. Ask again"
        );
        assert_eq!(
            failed_words(TOO_LONG),
            format!("Ask Neko is not available right now. {TOO_LONG}")
        );
    }

    /// An answer that Ollama ended at its token limit ("done": true, "done_reason":
    /// "length") is not whole: no repair is read from it, and no bug report made from it.
    #[test]
    fn an_answer_ended_by_the_length_limit_is_not_whole() {
        let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let ended = |reason: &str| {
            let body = [
                r#"{"message":{"content":"Look for updates.\nACTION: update_check\nBUG REPORT: the retention st"},"done":false}"#.to_string(),
                format!(r#"{{"message":{{"content":""}},"done":true,"done_reason":"{reason}"}}"#),
            ]
            .join("\n");
            let (address, _) = fake_ollama(Some(format!("HTTP/1.0 200 OK\r\n\r\n{body}\n")));
            let id = begin(
                Turn::take().unwrap(),
                "local".into(),
                address,
                "m".into(),
                2,
                json!([]),
                vec![("update_check".to_string(), String::new())],
                LIMITS,
            )
            .unwrap();
            wait_until(|| asks().get(&id).is_some_and(|a| a.ended.is_some()));
            wait_until(|| Turn::take().is_some());
            progress(&id, "local").unwrap()
        };
        // Ended by the limit: failed, said why, not done, and no repair read from it.
        let cut = ended("length");
        assert_eq!(cut["done"], false, "{cut}");
        assert_eq!(cut["repair"], Value::Null, "{cut}");
        assert_eq!(
            cut["failed"],
            format!("{ANSWER_CUT}. {LENGTH_LIMIT}"),
            "{cut}"
        );
        // The page still gets what came, to show it marked as cut off.
        assert!(
            cut["text"].as_str().unwrap().ends_with("the retention st"),
            "{cut}"
        );
        // The model's own end is a whole answer, and its repair is offered.
        let whole = ended("stop");
        assert_eq!(whole["done"], true, "{whole}");
        assert_eq!(whole["repair"], "update_check", "{whole}");
        assert_eq!(whole["failed"], Value::Null, "{whole}");
    }

    #[test]
    fn a_poll_answers_at_once_while_the_model_is_slow() {
        // The web service's workers are held for at most a few seconds: a poll must never
        // wait for the model, even while it has not said a word.
        let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let (address, _) = fake_ollama(None);
        let id = begin(
            Turn::take().unwrap(),
            "local".into(),
            address,
            "m".into(),
            2,
            json!([]),
            vec![],
            quick(),
        )
        .unwrap();
        let asked = Instant::now();
        let first = progress(&id, "local").unwrap();
        assert!(asked.elapsed() < Duration::from_millis(200));
        assert_eq!(
            (first["done"].clone(), first["failed"].clone()),
            (json!(false), Value::Null)
        );
        // A second question while this one runs: refused.
        assert!(Turn::take().is_none());
        // The time limit ends it, said as "not available right now".
        wait_until(|| progress(&id, "local").unwrap()["failed"].is_string());
        let ended = progress(&id, "local").unwrap();
        assert!(
            ended["failed"].as_str().unwrap().starts_with(NOT_AVAILABLE),
            "{ended}"
        );
        wait_until(|| Turn::take().is_some());
    }

    #[test]
    fn a_closed_page_ends_the_answer_and_lets_the_model_go() {
        let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let (address, server) = fake_ollama(None);
        let limits = Limits {
            first: Duration::from_secs(5),
            next: Duration::from_secs(5),
            total: Duration::from_secs(5),
            abandon: Duration::from_millis(400),
        };
        let id = begin(
            Turn::take().unwrap(),
            "local".into(),
            address,
            "m".into(),
            2,
            json!([]),
            vec![],
            limits,
        )
        .unwrap();
        // Nobody polls: the ask ends long before its five seconds.
        let asked = Instant::now();
        wait_until(|| asks().get(&id).is_some_and(|a| a.ended.is_some()));
        assert!(
            asked.elapsed() < Duration::from_secs(3),
            "{:?}",
            asked.elapsed()
        );
        let why = asks().get(&id).and_then(|a| a.failed.clone()).unwrap();
        assert!(why.contains("stopped waiting"), "{why}");
        // The connection to Ollama is closed: its stand-in reads the end at once.
        let _ = server.join();
        wait_until(|| Turn::take().is_some());
    }

    #[test]
    fn a_model_not_downloaded_says_so_and_never_downloading_for_ever() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-assist-models-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&data);
        let store = data.join(STORE);
        std::fs::create_dir_all(store.join("blobs")).unwrap();
        let none: Vec<String> = vec![];
        // Ollama has nothing and nothing is being written: not downloaded (cut off).
        let said = model_missing(&data, "qwen3.5:4b", Some(&none)).unwrap();
        assert!(
            said.contains("not downloaded yet") && said.contains("while your server is online"),
            "{said}"
        );
        // An unfinished download file written a moment ago: still downloading.
        std::fs::write(store.join("blobs/sha256-0123-partial"), b"x").unwrap();
        assert!(model_missing(&data, "qwen3.5:4b", Some(&none))
            .unwrap()
            .contains("still downloading"));
        // One left from a download that stopped long ago: not downloaded, never "downloading".
        let old = std::time::SystemTime::now() - Duration::from_secs(3600);
        std::fs::File::options()
            .write(true)
            .open(store.join("blobs/sha256-0123-partial"))
            .unwrap()
            .set_modified(old)
            .unwrap();
        assert!(model_missing(&data, "qwen3.5:4b", Some(&none))
            .unwrap()
            .contains("not downloaded yet"));
        // Ollama has it: nothing missing; Ollama not answering: the answer will say so.
        let have = vec!["qwen3.5:2b-q4_K_M".to_string(), "gemma4:latest".to_string()];
        assert_eq!(model_missing(&data, "qwen3.5:2b-q4_K_M", Some(&have)), None);
        assert_eq!(model_missing(&data, "gemma4", Some(&have)), None);
        assert!(model_missing(&data, "qwen3.5:4b", Some(&have)).is_some());
        assert_eq!(model_missing(&data, "qwen3.5:4b", None), None);
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn the_models_come_from_ollama_itself() {
        let body = r#"{"models":[{"name":"qwen3.5:2b-q4_K_M","model":"qwen3.5:2b-q4_K_M","size":1900000000}]}"#;
        let (address, _) = fake_ollama(Some(format!(
            "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{body}"
        )));
        assert_eq!(
            ollama_models(&address),
            Some(vec!["qwen3.5:2b-q4_K_M".to_string()])
        );
        let free = TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .to_string();
        assert_eq!(ollama_models(&free), None);
    }

    #[test]
    fn one_question_at_a_time() {
        let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let first = Turn::take().expect("free at first");
        assert!(Turn::take().is_none());
        drop(first);
        assert!(Turn::take().is_some());
    }

    #[test]
    fn ollama_is_asked_on_this_pc_only() {
        assert!(OLLAMA.starts_with("127.0.0.1:"));
        let template = include_str!("../../compose/assistant.yaml");
        assert!(template.contains("\"127.0.0.1:11434:11434\""));
        assert_eq!(
            template.matches("11434:").count(),
            1,
            "published once, on 127.0.0.1 only"
        );
    }
}
