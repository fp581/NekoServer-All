//! What makes a line of text safe for the report a person sends to a helper (report.rs).
//!
//! NekoServer's own messages can name private things: a folder, a film, a person, an
//! address. Every free text in the report goes through `Filter::line`, in this order:
//!
//! 1. A line that names a file of the kinds people keep (photos, films, music, documents,
//!    keys) is left out whole.
//! 2. Every secret and every private word this server knows is replaced (`Known`).
//! 3. What looks private is replaced by its shape: logins, addresses, keys, long numbers,
//!    quoted text, folders and names with dots. It removes too much rather than too little.
//! 4. The line is looked at once more: one that still holds something known is left out.
//!
//! What it can't know is a private word in an ordinary sentence. That is why the person
//! reads the whole report before it is saved.

use crate::{assist, common, nest};
use regex::Regex;
use serde_json::Value;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

const SECRET: &str = "<secret>";
const NAME: &str = "<name>";
const REMOVED: &str = "<removed>";
const ADDRESS: &str = "<address>";
const FOLDER: &str = "<folder>";
/// Shown where a folder's or a line's rest was left out.
const CUT: &str = "…";
/// The most characters of one line.
const LINE_CHARS: usize = 300;
/// The shortest secret looked for, and the fewest letters of a private word: a shorter one
/// is in every sentence.
const SECRET_CHARS: usize = 6;
const NAME_LETTERS: usize = 2;
/// A private word at least this long is also looked for inside other words and across
/// spaces, dots and dashes ("Holiday_Photos").
const SQUASHED_CHARS: usize = 5;
/// The accounts of people, by their numbers (login.defs: below are the system's own).
const PEOPLE: std::ops::RangeInclusive<u32> = 1000..=60000;
const SETTINGS_BYTES: usize = 2_000_000;

fn rule(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a fixed pattern of the report's filter")
}
macro_rules! rules {
    ($($name:ident = $pattern:expr;)*) => {
        $(static $name: LazyLock<Regex> = LazyLock::new(|| rule($pattern));)*
    };
}
rules! {
    COLOURS = r"\x1b\[[0-9;?]*[A-Za-z]";
    // Line ends and other characters written out, as JSON and common::printable do: a name
    // right after one would read as part of a word.
    WRITTEN_OUT = r"\\(?:[ntr]|x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4})";
    OWN_FILE = r"(?i)\.(?:jpe?g|png|hei[cf]|gif|webp|tiff?|bmp|raw|dng|cr[23]|nef|arw|svg|mp4|m4v|mkv|avi|mov|webm|wmv|mpe?g|m2ts|ts|srt|ass|sub|vtt|mp3|flac|m4a|aac|ogg|opus|wav|wma|aiff?|cue|m3u8?|pdf|docx?|xlsx?|pptx?|od[tsp]|rtf|txt|csv|epub|mobi|azw3|cb[zr]|ics|vcf|eml|zip|rar|7z|iso|torrent|nfo|key|pem|p12|pfx|ovpn|gpx)\b";
    // name=value and name: value, for names that say secret: the rest of the line goes.
    SECRET_VALUE = r"(?i)((?:[\w.-]*(?:pass(?:word|wd|phrase|code)|passwort|kennwort|contraseña|wachtwoord|senha|пароль|סיסמה|secret|token|cookie|credential|api[_-]?key|private[_-]?key|access[_-]?key|authorization)[\w.-]*|\bpin|\bkey|\bpsk)[\x22']?\s*[=:]|\bpass\s*=).*";
    // The same said in a sentence: "the password for Anna is ...".
    SECRET_SAID = r"(?i)\b((?:pass(?:word|phrase|code|wd)s?|pin|passwort|kennwort|contraseña|mot de passe|wachtwoord|senha|пароль|סיסמה)\s+(?:is|was|to|for|of|ist|es|est|é|היא)\b).*";
    LOGIN_SCHEME = r"(?i)\b(bearer|basic)\s+\S{1,}";
    KEY_BY_PREFIX = r"(?i)\b(?:tskey-|NEST1-)\S*";
    SOMEONE = r"(?i)\b((?:user(?:_?name)?|login|account|member|owner|host(?:_?name)?|label|name)[\x22']?\s*[=:]\s*)[^,;]{1,}";
    MAIL_OR_LOGIN = r"[\w.%+-]+@[\w.-]{1,}";
    WEB_ADDRESS = r"(?i)\b[a-z][a-z0-9+.-]*://[^\s\x22']{1,}";
    THIS_COMPUTER = r"(?i)^https?://(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?";
    IPV4 = r"\b[0-9]{1,3}(?:\.[0-9]{1,3}){3}\b(?:/[0-9]{1,2})?";
    IPV6 = r"[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}";
    TIME = r"^[0-9]{1,2}:[0-9]{2}:[0-9]{2}:?$";
    PHONE = r"\+[0-9][0-9 ()-]{6,}[0-9]";
    UUID = r"[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}";
    RUN = r"[A-Za-z0-9+=_-]{8,}";
    DIGITS = r"[0-9]{6,}";
    // The PIN beside its name: one from an older release can have four digits.
    PIN = r"(?i)\b(pin\s+)[0-9]{4,}";
    // A Windows folder or a shared one.
    BACKSLASHED = r"\S*\\\S*";
    // A word with a slash in it: a folder, or something else that names one.
    SLASHED = r"\S*/\S*";
    SLASHED_KEPT = r"(?i)^[\x22'(\[]*(?:(?:status=)?[0-9]+/[A-Z0-9_]+|n/a|i/o|input/output|read/write|and/or|[0-9.]*[kmgt]?i?b/s|https?://(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?|(?:ghcr|docker|lscr|quay)\.io/(?:immich-app|linuxserver|seerr-team|library)/[a-z0-9._:-]+)[\x22')\],.;:]*$";
    // A folder on_a_drive or off_the_drives already took the names out of.
    ROLE_FOLDER = r"^[^/]*(?:drive>|<folder>)(?:/[a-z0-9_…-]+)*[\x22')\],.;:]*$";
    // Words joined by dots: a version, a service or a file of NekoServer's own, or a name.
    DOTTED = r"[\w@-]+(?:\.[\w@-]+){1,}";
    NUMBER = r"^v?[0-9]+(?:\.[0-9]+)+(?:-?(?:alpha|beta|rc|ls|r)?[0-9.-]*)?(?:s|ms|min|h|Z|[KMGT]i?B|kB|B)?$";
    UNIT = r"^(?:nekoserver-[a-z0-9_-]+(?:@[A-Za-z0-9_.-]+)?|docker|containerd|tailscaled|smbd?|nmbd?|sshd?|network-online|systemd-[a-z-]+)\.(?:service|timer|socket|target|path)$";
    OWN_PROGRAM = r"^(?:install|uninstall)\.sh$|^(?:installer|wizard|upgrade|migrate|host|setup_gui|native_runtime|storage_jobs|add_apps|media-connect|account-setup)\.py$|^(?:my-config|config|state|status|upgrade|result|manifest)\.json$|^install\.log$";
}

/// The drives by where they are mounted, the longest path first: (the folder, its role).
type Drives = Vec<(String, String)>;

/// The folders NekoServer makes on its drives (and the photo library, shared.json). Below any other folder the person's own
/// names begin, so nothing of it is shown.
const OWN_FOLDERS: &[&str] = &[
    "appdata",
    "archive",
    "backups",
    "cards",
    "cloud",
    "compose",
    "dashboard-state",
    "database",
    "docker-engine",
    "downloads",
    "files",
    "gateway",
    "inbox",
    "installer",
    "jobs",
    "library",
    "media",
    "monthly",
    "movies",
    "music",
    "nest",
    "photos",
    "releases",
    "reports",
    "runtime",
    "state",
    "tv",
    "updates",
    "upgrades",
];
/// Linux's own folders: their first two parts are the same on every computer.
const SYSTEM_FOLDERS: &[&str] = &[
    "bin", "boot", "dev", "etc", "lib", "proc", "run", "sbin", "sys", "usr", "var",
];
/// Two of them that hold people's folders or drives.
const PEOPLES_FOLDERS: &[&str] = &["/run/media", "/run/user", "/var/home", "/var/mnt"];
/// Why Linux refused something, kept from the part of a line that is left out.
const SYSTEM_ERRORS: &[&str] = &[
    "No space left on device",
    "Permission denied",
    "Operation not permitted",
    "Input/output error",
    "No such file or directory",
    "Read-only file system",
    "Device or resource busy",
    "Structure needs cleaning",
    "Stale file handle",
    "Transport endpoint is not connected",
    "Too many open files",
    "Disk quota exceeded",
    "File name too long",
    "Connection refused",
    "Connection timed out",
    "Not a directory",
    "File exists",
];
/// Words that say nothing about anyone, though a server, a drive or a folder may be called
/// by one: replacing them everywhere would only make the report unreadable.
#[rustfmt::skip]
const ORDINARY: &[&str] = &[
    "a", "admin", "administrator", "all", "an", "and", "app", "appdata", "apps", "arch", "archive",
    "address", "are", "as", "at", "auto", "backup", "backups", "be", "by", "cachyos", "cards", "centos",
    "check", "cloud", "com", "compose", "computer", "config", "dashboard", "data", "database",
    "debian", "desktop", "disk", "docker", "documents", "download", "downloads", "drive", "drives",
    "error", "etc", "failed", "fedora", "file", "files", "films", "folder", "folders", "for", "from",
    "had", "has", "home", "host", "id", "if", "in", "internet", "is", "it", "laptop", "library", "linux",
    "local", "localhost", "media", "mnt", "movies", "music", "my", "name", "nas", "neko",
    "nekoserver", "nest", "net", "network", "new", "no", "not", "of", "off", "old", "on", "one",
    "opensuse", "or", "pc", "photo", "photos", "pictures", "removed", "root", "run", "secret",
    "server", "service", "services", "settings", "setup", "shared", "shows", "so", "srv", "ssd",
    "start", "started", "status", "storage", "system", "tailscale", "the", "to", "ts",
    "tv", "ubuntu", "up", "update", "updates", "usb", "user", "users", "var", "videos", "was",
    "with",
];
/// The fields of the settings, the readings and Tailscale's answer whose value names a
/// person, a computer, a drive or a home.
const NAMING_FIELDS: &[&str] = &[
    "DNSName",
    "DisplayName",
    "HostName",
    "LoginName",
    "MagicDNSSuffix",
    "Name",
    "email",
    "from",
    "label",
    "login",
    "member",
    "name",
    "samba_user",
    "serial",
    "target",
    "user",
    "username",
];
/// The parts of the readings those fields are looked for in: elsewhere "name" is an app's.
const NAMING_READINGS: &[&str] = &["nest", "disks", "shared_folders", "network_storage"];

fn ordinary(word: &str) -> bool {
    let word = word.to_lowercase();
    [ORDINARY, OWN_FOLDERS, SYSTEM_FOLDERS]
        .iter()
        .any(|words| words.contains(&word.as_str()))
        || common::APPS
            .iter()
            .any(|app| app.0 == word || app.1.to_lowercase() == word)
}

/// The secrets and private words of this server, kept in memory only.
#[derive(Default)]
pub struct Known {
    secrets: BTreeSet<String>,
    names: BTreeSet<String>,
}
impl Known {
    pub fn secret(&mut self, value: &str) {
        let value = value.trim();
        if value.chars().count() >= SECRET_CHARS && !ordinary(value) {
            self.secrets.insert(value.to_string());
        }
    }
    /// `text` names someone or something: it is private as a whole, and so is each word of it.
    pub fn name(&mut self, text: &str) {
        self.word(text.trim());
        for word in text.split(|c: char| !c.is_alphanumeric()) {
            self.word(word);
        }
    }
    /// Not for a word of ordinary ones alone ("nekoserver-media"), nor for a letter with a
    /// number ("v2", "d3").
    fn word(&mut self, word: &str) {
        let letters = word.chars().filter(|c| c.is_alphabetic()).count();
        let says_nothing = word
            .split(|c: char| !c.is_alphanumeric())
            .all(|part| part.is_empty() || ordinary(part));
        if letters >= NAME_LETTERS && !says_nothing {
            self.names.insert(word.to_string());
        }
    }
    /// The names of a folder's path, below what NekoServer calls the folder itself.
    fn path(&mut self, path: &str) {
        for part in path.split('/') {
            if !OWN_FOLDERS.contains(&part) {
                self.name(part);
            }
        }
    }
    /// Every folder and every naming field in `value`, at any depth.
    fn fields(&mut self, value: &Value) {
        match value {
            Value::Object(fields) => {
                for (key, inner) in fields {
                    match inner.as_str() {
                        Some(text) if NAMING_FIELDS.contains(&key.as_str()) => self.name(text),
                        _ => self.fields(inner),
                    }
                }
            }
            Value::Array(items) => items.iter().for_each(|item| self.fields(item)),
            Value::String(text) if text.starts_with('/') => self.path(text),
            _ => {}
        }
    }
    /// What the settings name: the shared folders by their names, and all of the above.
    pub fn settings(&mut self, cfg: &Value) {
        self.fields(cfg);
        for (share, folder) in cfg["networking"]["shares"]
            .as_object()
            .into_iter()
            .flatten()
        {
            self.name(share);
            self.path(folder.as_str().unwrap_or(""));
        }
        // The people the owner lets see the dashboard, by their Tailscale logins.
        let owners = cfg["dashboard"]["owners"].as_array().into_iter().flatten();
        for login in owners.filter_map(Value::as_str) {
            self.name(login);
        }
    }
    pub fn readings(&mut self, status: &Value) {
        for part in NAMING_READINGS {
            self.fields(&status[*part]);
        }
    }
    /// Who has a login in the apps: the names, where an e-mail address's first part is one too.
    fn logins(&mut self, data: &Path) {
        for store in ["accounts", "newer_accounts"] {
            let saved = common::json(&data.join(common::shared("secrets", store)), SETTINGS_BYTES);
            for (_, login) in saved["apps"].as_object().into_iter().flatten() {
                self.name(login["username"].as_str().unwrap_or(""));
            }
        }
    }
    /// The people with an account on this computer (`passwd`: /etc/passwd's lines).
    fn people(&mut self, passwd: &str) {
        for line in passwd.lines() {
            let fields: Vec<&str> = line.split(':').collect();
            let [login, _, number, _, full_name, home, ..] = fields[..] else {
                continue;
            };
            if number.parse::<u32>().is_ok_and(|n| PEOPLE.contains(&n)) {
                self.name(login);
                self.name(full_name);
                self.path(home);
            }
        }
    }
}

/// The names in a folder of Linux's, one for each entry (the drives' labels, /home).
fn entries(folder: &Path) -> Vec<String> {
    std::fs::read_dir(folder)
        .into_iter()
        .flatten()
        .flatten()
        .map(|entry| entry.file_name().to_string_lossy().replace("\\x20", " "))
        .collect()
}

/// Where the names of this computer are read, apart from NekoServer's own files.
pub struct Computer {
    pub host_name: PathBuf,
    pub passwd: PathBuf,
    pub homes: PathBuf,
    pub labels: PathBuf,
}
impl Default for Computer {
    fn default() -> Self {
        Computer {
            host_name: "/proc/sys/kernel/hostname".into(),
            passwd: "/etc/passwd".into(),
            homes: "/home".into(),
            labels: "/dev/disk/by-label".into(),
        }
    }
}

/// Everything private this server knows of: its secrets, and the names of its people,
/// computers, drives and folders. `tailscale` is what `tailscale status --json` said.
pub fn known(
    cfg: &Value,
    data: Option<&Path>,
    status: &Value,
    tailscale: &Value,
    computer: &Computer,
) -> Known {
    let mut found = Known::default();
    let data = data.unwrap_or(Path::new("/nonexistent"));
    for secret in assist::known_secrets(cfg, data) {
        found.secret(&secret);
    }
    found.logins(data);
    found.settings(cfg);
    found.readings(status);
    found.fields(tailscale);
    let nest_folder = data.join(nest::fact("folder"));
    for file in [
        PathBuf::from(nest::fact("settings")),
        PathBuf::from(nest::fact("library_settings")),
        nest_folder.join("library/members.json"),
    ] {
        found.fields(&common::json(&file, SETTINGS_BYTES));
    }
    let read = |path: &Path| std::fs::read_to_string(path).unwrap_or_default();
    found.name(&read(&computer.host_name));
    found.people(&read(&computer.passwd));
    for name in entries(&computer.homes)
        .iter()
        .chain(&entries(&computer.labels))
    {
        found.name(name);
    }
    found
}

/// The drives of the settings, each by its role.
pub fn drives(cfg: &Value) -> Drives {
    let mut found: Drives = [
        ("data_mount", "<apps drive>"),
        ("media_mount", "<media drive>"),
        ("external_backup_mount", "<USB backup drive>"),
    ]
    .iter()
    .filter_map(|(key, role)| Some((cfg[*key].as_str()?, *role)))
    .filter(|(path, _)| path.len() > 1 && path.starts_with('/'))
    .map(|(path, role)| (path.trim_end_matches('/').to_string(), role.to_string()))
    .collect();
    for name in cfg["storage"].as_object().into_iter().flatten() {
        if common::extra_drive(cfg, name.0) {
            let path = format!("{}/{}", common::EXTRA_MOUNTS, name.0);
            found.push((path, "<extra drive>".to_string()));
        }
    }
    found.sort_by_key(|(path, _)| std::cmp::Reverse(path.len()));
    found
}

/// Letters and digits only, in small letters: how a name reads with its spaces, dots and
/// dashes gone.
fn squashed(text: &str) -> String {
    text.chars()
        .filter(|c| c.is_alphanumeric())
        .flat_map(char::to_lowercase)
        .collect()
}

/// A run of letters and digits that is a key, a token or an id, not a word: they are long,
/// or mix digits with capitals and small letters, or are hexadecimal.
fn looks_random(run: &str) -> bool {
    let count = |of: fn(&char) -> bool| run.chars().filter(of).count();
    let digits = count(char::is_ascii_digit);
    let mixed = count(char::is_ascii_uppercase) > 0 && count(char::is_ascii_lowercase) > 0;
    let hexadecimal = run.chars().all(|c| c.is_ascii_hexdigit());
    let unbroken = run.chars().all(|c| c.is_ascii_alphanumeric());
    (unbroken && run.len() >= 24)
        || (digits >= 4 && run.len() >= 20)
        || (digits >= 2 && (mixed || (hexadecimal && run.len() >= 12)))
}

/// Every match of `pattern` in `text` as `shown` says it: kept as it is on None.
fn each(pattern: &Regex, text: &str, shown: impl Fn(&str) -> Option<String>) -> String {
    pattern
        .replace_all(text, |found: &regex::Captures| {
            shown(&found[0]).unwrap_or_else(|| found[0].to_string())
        })
        .into_owned()
}

/// Logins, addresses, keys and long numbers in `text`, by their shape.
fn without_shapes(text: &str) -> String {
    let removed = |_: &str| Some(REMOVED.to_string());
    let mut out = SECRET_VALUE
        .replace_all(text, "${1} <removed>")
        .into_owned();
    out = SECRET_SAID.replace_all(&out, "${1} <removed>").into_owned();
    out = LOGIN_SCHEME
        .replace_all(&out, "${1} <removed>")
        .into_owned();
    out = PIN.replace_all(&out, "${1}<removed>").into_owned();
    out = each(&KEY_BY_PREFIX, &out, removed);
    out = SOMEONE.replace_all(&out, "${1}<name>").into_owned();
    out = each(&WEB_ADDRESS, &out, |found| {
        let here = THIS_COMPUTER.find(found).map(|m| m.as_str().to_string());
        Some(here.unwrap_or_else(|| ADDRESS.to_string()))
    });
    out = each(&MAIL_OR_LOGIN, &out, |found| {
        (!UNIT.is_match(found.trim_end_matches('.'))).then(|| REMOVED.to_string())
    });
    out = each(&IPV4, &out, |found| {
        (found != "127.0.0.1").then(|| ADDRESS.to_string())
    });
    out = each(&IPV6, &out, |found| {
        (found != "::1" && !TIME.is_match(found)).then(|| ADDRESS.to_string())
    });
    out = each(&PHONE, &out, removed);
    out = each(&UUID, &out, removed);
    out = each(&RUN, &out, |run| {
        looks_random(run).then(|| REMOVED.to_string())
    });
    out = each(&BACKSLASHED, &out, removed);
    each(&DIGITS, &out, removed)
}

/// The quotation marks: how one opens and closes, and whether it is an apostrophe too,
/// which quotes only at the edge of a word.
const QUOTES: [(char, char, bool); 6] = [
    ('"', '"', false),
    ('\u{201c}', '\u{201d}', false),
    ('\u{ab}', '\u{bb}', false),
    ('`', '`', false),
    ('\'', '\'', true),
    ('\u{2018}', '\u{2019}', true),
];

/// Where the first quotation opens, and where the last one on the line closes: a file's
/// name may hold the mark itself. One that never closes goes on to the end of the line.
fn quotation(line: &str, (open, close, apostrophe): (char, char, bool)) -> Option<(usize, usize)> {
    let in_word = |c: Option<char>| apostrophe && c.is_some_and(char::is_alphanumeric);
    let opens = line
        .match_indices(open)
        .map(|(at, _)| at)
        .find(|at| !in_word(line[..*at].chars().next_back()))?;
    let start = opens + open.len_utf8();
    let closes = line[start..]
        .rmatch_indices(close)
        .map(|(at, _)| start + at)
        .find(|at| !in_word(line[at + close.len_utf8()..].chars().next()));
    Some((start, closes.unwrap_or(line.len())))
}

/// The error of Linux's in the part of a line that is left out, said after it.
fn system_error(rest: &str) -> String {
    let rest = rest.to_lowercase();
    SYSTEM_ERRORS
        .iter()
        .find(|error| rest.contains(&error.to_lowercase()))
        .map_or(String::new(), |error| format!(": {error}"))
}

/// The word around a folder, taken apart: what stands before its first slash, the folder,
/// and the marks after it.
fn apart(word: &str) -> (&str, &str, &str) {
    let (before, path) = word.split_at(word.find('/').unwrap_or(0));
    let kept = path.trim_end_matches([',', '.', ';', ':', ')', ']', '"', '\'']);
    (before, kept, &path[kept.len()..])
}

/// The filter of one report, and how many lines it left out.
pub struct Filter {
    known: Known,
    drives: Drives,
    /// Every name as one pattern, the longest first (None: none is known).
    names: Option<Regex>,
}
impl Filter {
    pub fn new(known: Known, drives: Drives) -> Self {
        let mut names: Vec<&String> = known.names.iter().collect();
        names.sort_by_key(|name| std::cmp::Reverse(name.len()));
        let any: Vec<String> = names.iter().map(|name| regex::escape(name)).collect();
        let names = (!any.is_empty()).then(|| rule(&format!("(?i)(?:{})", any.join("|"))));
        Filter {
            known,
            drives,
            names,
        }
    }

    /// `text` with nothing private in it, or None when the whole line is left out.
    pub fn line(&self, text: &str) -> Option<String> {
        let plain = COLOURS.replace_all(text, "");
        let plain = WRITTEN_OUT.replace_all(&plain, " ").into_owned();
        let plain = plain.replace(char::is_control, " ");
        if OWN_FILE.is_match(&plain) {
            return None;
        }
        let mut out = without_shapes(&self.without_known(&plain));
        for marks in QUOTES {
            out = self.without_quoted(&out, marks);
        }
        out = self.without_folders(&out);
        out = without_dotted_names(&out);
        if self.still_private(&out) {
            return None;
        }
        Some(shortened(out.trim_end()))
    }

    /// Something this server knows to be private is still in `line`.
    pub fn still_private(&self, line: &str) -> bool {
        let unspaced: String = line.chars().filter(|c| !c.is_whitespace()).collect();
        let squashed_line = squashed(line);
        let secret = |secret: &String| line.contains(secret) || unspaced.contains(secret);
        let name = |name: &String| {
            let name = squashed(name);
            name.chars().count() >= SQUASHED_CHARS && squashed_line.contains(&name)
        };
        self.known.secrets.iter().any(secret)
            || self.known.names.iter().any(name)
            || self.replaced_names(line) != line
    }

    fn without_known(&self, line: &str) -> String {
        let mut secrets: Vec<&String> = self.known.secrets.iter().collect();
        secrets.sort_by_key(|secret| std::cmp::Reverse(secret.len()));
        let mut out = line.to_string();
        for secret in secrets {
            out = out.replace(secret.as_str(), SECRET);
        }
        self.replaced_names(&out)
    }

    /// Every known name that stands on its own, not as a part of a longer word.
    fn replaced_names(&self, line: &str) -> String {
        let Some(names) = &self.names else {
            return line.to_string();
        };
        let letter = |c: Option<char>| c.is_some_and(char::is_alphabetic);
        let mut out = String::with_capacity(line.len());
        let mut done = 0;
        for found in names.find_iter(line) {
            let inside = letter(line[..found.start()].chars().next_back())
                || letter(line[found.end()..].chars().next());
            if !inside {
                out.push_str(&line[done..found.start()]);
                out.push_str(NAME);
                done = found.end();
            }
        }
        out.push_str(&line[done..]);
        out
    }

    fn without_quoted(&self, line: &str, marks: (char, char, bool)) -> String {
        let Some((start, end)) = quotation(line, marks) else {
            return line.to_string();
        };
        let inside = &line[start..end];
        let shown = if ordinary(inside) || UNIT.is_match(inside) || OWN_PROGRAM.is_match(inside) {
            inside.to_string()
        } else if inside.starts_with('/') {
            self.folder(inside).0
        } else {
            NAME.to_string()
        };
        let rest = line.get(end + marks.1.len_utf8()..).unwrap_or("");
        format!("{}{shown}{}{rest}", &line[..start], marks.1)
    }

    /// Every folder by its drive's role and the folders NekoServer made. A name may hold
    /// spaces, so after the first one of the person's own the rest of the line goes too.
    fn without_folders(&self, line: &str) -> String {
        let mut out = String::with_capacity(line.len());
        let mut done = 0;
        for word in SLASHED.find_iter(line) {
            out.push_str(&line[done..word.start()]);
            done = word.end();
            let (shown, own) = self.slashed(word.as_str());
            out.push_str(&shown);
            if own {
                out.push_str(&system_error(&line[done..]));
                return out;
            }
        }
        out.push_str(&line[done..]);
        out
    }

    /// One word with a slash in it, and whether it names something of the person's own.
    fn slashed(&self, word: &str) -> (String, bool) {
        if ROLE_FOLDER.is_match(word) || SLASHED_KEPT.is_match(word) {
            return (word.to_string(), false);
        }
        let (before, path, after) = apart(word);
        let absolute = before.is_empty() || before.ends_with(['"', '\'', '=', '(', '[', ',', ':']);
        if !absolute {
            return (REMOVED.to_string(), true);
        }
        let (shown, own) = self.folder(path);
        (format!("{before}{shown}{after}"), own)
    }

    fn folder(&self, path: &str) -> (String, bool) {
        for (mount, role) in &self.drives {
            match path.strip_prefix(mount.as_str()) {
                Some("") => return (role.clone(), false),
                Some(below) if below.starts_with('/') => return on_a_drive(role, below),
                _ => {}
            }
        }
        off_the_drives(path)
    }
}

/// A folder on a drive of NekoServer's: its first folders, as far as NekoServer made them.
fn on_a_drive(role: &str, below: &str) -> (String, bool) {
    let parts: Vec<&str> = below.split('/').filter(|part| !part.is_empty()).collect();
    let photos = common::shared_folder("photos", 0);
    let made = |part: &&str| {
        OWN_FOLDERS.contains(part)
            || common::app_port(part).is_some()
            || photos.split('/').any(|own| own == *part)
    };
    let kept: Vec<&str> = parts.iter().copied().take_while(made).collect();
    let mut shown = role.to_string();
    for part in &kept {
        shown.push('/');
        shown.push_str(part);
    }
    let own = kept.len() < parts.len();
    if own {
        shown.push('/');
        shown.push_str(CUT);
    }
    (shown, own)
}

/// Any other folder: Linux's own by its first two parts, a person's home without the name,
/// nothing of the rest.
fn off_the_drives(path: &str) -> (String, bool) {
    if path == "/" {
        return (path.to_string(), false);
    }
    let parts: Vec<&str> = path.split('/').filter(|part| !part.is_empty()).collect();
    let peoples = PEOPLES_FOLDERS.iter().any(|folder| {
        path.strip_prefix(folder)
            .is_some_and(|rest| rest.is_empty() || rest.starts_with('/'))
    });
    match parts.as_slice() {
        ["home", _] => (format!("/home/{NAME}"), false),
        ["home", _, ..] => (format!("/home/{NAME}/{CUT}"), true),
        [first, ..] if SYSTEM_FOLDERS.contains(first) && !peoples => {
            let shown = format!("/{}", parts[..parts.len().min(2)].join("/"));
            let cut = if parts.len() > 2 { "/…" } else { "" };
            (format!("{shown}{cut}"), false)
        }
        _ => (format!("{FOLDER}/{CUT}"), true),
    }
}

/// Words joined by dots: versions, NekoServer's own services and programs, and files of
/// Linux's own folders stay. Anything else may be a computer's, a site's or a file's name.
fn without_dotted_names(line: &str) -> String {
    let mut out = String::with_capacity(line.len());
    let mut done = 0;
    for found in DOTTED.find_iter(line) {
        let word = found.as_str();
        let kept = line[..found.start()].ends_with('/')
            || word == "127.0.0.1"
            || [&*NUMBER, &*UNIT, &*OWN_PROGRAM]
                .iter()
                .any(|own| own.is_match(word));
        out.push_str(&line[done..found.start()]);
        out.push_str(if kept { word } else { NAME });
        done = found.end();
    }
    out.push_str(&line[done..]);
    out
}

fn shortened(line: &str) -> String {
    if line.chars().count() <= LINE_CHARS {
        return line.to_string();
    }
    let kept: String = line.chars().take(LINE_CHARS).collect();
    format!("{kept}{CUT}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// Made-up lines, what is private in them, and what the filter shows of each.
    fn cases() -> Value {
        serde_json::from_str(include_str!(
            "../../tests/fixtures/report_filter_cases.json"
        ))
        .unwrap()
    }
    fn texts(list: &Value) -> impl Iterator<Item = &str> {
        list.as_array().unwrap().iter().filter_map(Value::as_str)
    }
    fn told(private: &Value) -> Filter {
        let mut known = Known::default();
        texts(&private["secrets"]).for_each(|secret| known.secret(secret));
        texts(&private["names"]).for_each(|name| known.name(name));
        Filter::new(known, drives(&private["settings"]))
    }

    #[test]
    fn nothing_private_is_left_in_a_line() {
        let all = cases();
        let filter = told(&all["private"]);
        for case in all["cases"].as_array().unwrap() {
            let line: String = texts(&case["line"]).collect();
            let shown = filter.line(&line);
            assert_eq!(json!(shown), case["shown"], "{}", case["what"]);
            let shown = shown.unwrap_or_default().to_lowercase();
            for private in texts(&all["never"]) {
                assert!(!shown.contains(&private.to_lowercase()), "{private}");
            }
        }
    }

    #[test]
    fn a_long_line_is_cut() {
        let filter = Filter::new(Known::default(), vec![]);
        let shown = filter.line(&"word ".repeat(100)).unwrap();
        assert_eq!(shown.chars().count(), LINE_CHARS + 1);
        assert!(shown.ends_with(CUT));
    }

    /// The names come from the settings' folders and shares, the readings, Tailscale and
    /// the computer's own accounts.
    #[test]
    fn the_private_words_of_a_server_are_found() {
        let root = crate::testkit::temp_dir().join(format!("neko-known-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        for folder in [
            "home/olivia",
            "labels/ATTIC\\x20DISK",
            "data/secrets/accounts",
        ] {
            std::fs::create_dir_all(root.join(folder)).unwrap();
        }
        std::fs::write(root.join("name"), "bluebell\n").unwrap();
        let passwd = "root:x:0:0:root:/root:/bin/sh\nmarten:x:1000:1000:Marten Quill,,,:/home/marten:/bin/sh\n";
        std::fs::write(root.join("passwd"), passwd).unwrap();
        let logins = json!({"apps": {"jellyfin": {"username": "rosa", "password": "Orchard-Gate-9"}},
            "others": {"dashboard_pin": "482913", "shared_folders": "Lantern-Path-4"}});
        common::atomic_json(
            &root.join("data/secrets/accounts/credentials.json"),
            &logins,
        )
        .unwrap();
        let cfg = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "networking": {"shares": {"Quilts": "library/patchwork"}},
            "media": {"folders": ["/mnt/bigdisk/Seaside"]},
            "dashboard": {"owners": ["wilhelmina@github"]}});
        let status = json!({"applications": [{"name": "Jellyfin"}],
            "nest": {"slots": [{"name": "Grandpa Joe"}], "backups": [{"from": "Hilltop"}]},
            "disks": [{"label": "PANTRY", "serial": "WX71A"}]});
        let tailscale = json!({"Self": {"HostName": "bluebell", "DNSName": "bluebell.tail9f3c.ts.net."},
            "Peer": {"k1": {"HostName": "Olivias-Phone"}}});
        let known = known(
            &cfg,
            Some(&root.join("data")),
            &status,
            &tailscale,
            &Computer {
                host_name: root.join("name"),
                passwd: root.join("passwd"),
                homes: root.join("home"),
                labels: root.join("labels"),
            },
        );
        for name in [
            "bluebell",
            "Marten",
            "Quill",
            "rosa",
            "olivia",
            "ATTIC DISK",
            "Quilts",
            "patchwork",
            "bigdisk",
            "Seaside",
            "Joe",
            "Hilltop",
            "PANTRY",
            "tail9f3c",
            "Olivias",
            "wilhelmina",
        ] {
            assert!(
                known.names.iter().any(|n| n.eq_ignore_ascii_case(name)),
                "{name} is not known"
            );
        }
        for secret in ["Orchard-Gate-9", "482913", "Lantern-Path-4"] {
            assert!(known.secrets.contains(secret));
        }
        // NekoServer's own words stay readable.
        for own in [
            "nekoserver",
            "nekoserver-media",
            "Jellyfin",
            "root",
            "media",
        ] {
            assert!(!known.names.contains(own), "{own}");
        }
        let _ = std::fs::remove_dir_all(root);
    }
}
