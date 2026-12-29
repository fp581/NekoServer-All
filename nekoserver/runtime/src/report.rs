//! The report a person sends to whoever helps them:
//! plain text about the versions, drives, apps, jobs and NekoServer's own logs.
//!
//! It is deny-first. shared.json's "diagnostic_report" lists every field that may appear
//! and the one form each may have; `Report::put` is the only way into the report, and it
//! drops what is not on that list. Free text (a job's reason, a log line) goes through
//! report_filter.rs. Nothing is written or sent: the text is made in memory and returned,
//! so what the page shows is what the person saves.

use crate::{
    assist, collect, common, control,
    report_filter::{self, Computer, Filter},
    Args, VERSION,
};
use common::Result;
use regex::Regex;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::LazyLock;
use std::time::{Duration, Instant};

/// How long the report may take: what could not be read by then is named as not read.
const TIME: Duration = Duration::from_secs(30);
/// The most seconds one command gets of it.
const ONE_COMMAND: u64 = 8;
/// The most the whole report holds, and what is said where it is cut.
const REPORT_BYTES: usize = 1_000_000;
const CUT_SHORT: &str = "The report was too long, so it ends here.\n";
/// How many lines of a log are read, from its end.
const SETUP_LINES: usize = 300;
const JOB_LINES: &str = "80";
/// The most of a log file's end that is read for them, and of a JSON file.
const LOG_BYTES: u64 = 400_000;
const JSON_BYTES: usize = 2_000_000;
/// The most services that failed whose logs go in.
const FAILED_UNITS: usize = 10;
/// The alerts of this many days go in.
const ALERT_SECONDS: f64 = 30.0 * 86_400.0;
/// The jobs whose last run's log goes in also when it went well.
const LOGGED_JOBS: [&str; 3] = [
    "nekoserver-updates.service",
    "nekoserver-maintenance.service",
    "nekoserver-app-backup.service",
];
const SETUP_STATE: &str = "/root/.local/state/nekoserver";
const ALERTS_SENT: &str = "/var/lib/private/nekoserver-notifications/state.json";
const NOTHING: &str = "Nothing to say here.\n";
const HEADING: &str = "NekoServer report";
const INTRODUCTION: &str = "This report leaves out passwords, keys, addresses, names and the names of files. Where something was taken out, it says so in <angle brackets>. NekoServer does not send it anywhere.\nThe apps' own logs are not in it: they are full of names and titles. If you need one, ask the owner for that app's log.";

fn facts() -> &'static Value {
    &common::SHARED["diagnostic_report"]
}
fn text(value: &Value) -> &str {
    value.as_str().unwrap_or("")
}
fn rows(value: &Value) -> impl Iterator<Item = &Value> {
    value.as_array().into_iter().flatten()
}
fn listed(list: &str, word: &str) -> bool {
    rows(&facts()[list]).any(|known| known == word)
}

macro_rules! rules {
    ($($name:ident = $pattern:expr;)*) => {
        $(static $name: LazyLock<Regex> =
            LazyLock::new(|| Regex::new($pattern).expect("a fixed pattern of the report"));)*
    };
}
rules! {
    VERSION_FORM = r"^v?[0-9]+(?:\.[0-9]+){0,3}(?:[-+~.](?:alpha|beta|rc|ls|r|ce|dev|apache|ubuntu|git)?[0-9.]*){0,3}$";
    // What a processor or a Linux calls itself.
    MODEL_FORM = r"^[A-Za-z0-9 ()/.,:+_@-]{1,120}$";
    ZONE_FORM = r"^[A-Za-z_]{1,20}(?:/[A-Za-z0-9_+-]{1,20}){0,2}$";
    ID_FORM = r"^[a-z0-9][a-z0-9_-]{0,60}$";
    // A drive, a nest or an array by the short name setup or Linux gave it ("d3", "n2", "md0").
    SHORT_NAME = r"^(?:md-)?(?:[dn]|md)[0-9]{1,3}$";
    UNIT_FORM = r"^nekoserver-[a-z0-9-]{1,60}(?:@[A-Za-z0-9_.:-]{1,60})?\.(?:service|timer|socket)$";
}

/* ---------- what each kind of field may look like ---------- */

const NOT_SAID: &str = "unknown";

fn time(value: &Value) -> Option<String> {
    use chrono::TimeZone;
    let seconds = value.as_f64().or_else(|| {
        let at = chrono::DateTime::parse_from_rfc3339(value.as_str()?).ok()?;
        Some(at.timestamp() as f64)
    })?;
    let at = chrono::Local.timestamp_opt(seconds as i64, 0).single()?;
    Some(at.format("%Y-%m-%d %H:%M").to_string())
}
fn word(value: &Value) -> Option<String> {
    let said = value.as_str()?;
    Some(if listed("words", said) {
        said.replace('_', " ")
    } else {
        NOT_SAID.to_string()
    })
}
fn formed(value: &Value, form: &Regex) -> Option<String> {
    let said = value.as_str()?.trim();
    (!said.is_empty()).then(|| {
        if form.is_match(said) {
            said.to_string()
        } else {
            NOT_SAID.to_string()
        }
    })
}
fn number(value: &Value, unit: &str) -> Option<String> {
    let n = value.as_f64().filter(|n| n.is_finite())?;
    Some(format!("{n:.0}{unit}"))
}
fn yes_or_no(value: bool) -> &'static str {
    if value {
        "yes"
    } else {
        "no"
    }
}
fn size(value: &Value) -> Option<String> {
    let bytes = value.as_f64().filter(|n| n.is_finite() && *n >= 0.0)?;
    Some(format!("{:.1} GB", bytes / 1e9))
}
/// One of the parts of an alert's or a check's id ("mount:d3"), when it is NekoServer's own
/// word. Any other may be a name (a shared folder's, a NAS disk's).
fn part_of_id(part: &str) -> &str {
    let own = common::APPS.iter().any(|app| app.0 == part)
        || !common::job_name(part).is_empty()
        || listed("steps", part)
        || listed("words", part)
        || SHORT_NAME.is_match(part)
        || UNIT_FORM.is_match(part);
    if own {
        part
    } else {
        "…"
    }
}
/// The id of an alert or a check: its first part is a kind, from NekoServer's own code.
fn id(said: &str) -> Option<String> {
    let mut parts = said.split(':');
    let kind = parts.next().filter(|kind| ID_FORM.is_match(kind))?;
    let mut shown = kind.to_string();
    for part in parts {
        shown.push(':');
        shown.push_str(part_of_id(part));
    }
    Some(shown)
}
/// [an id, a word]: "backup:host: warning".
fn finding(value: &Value) -> Option<String> {
    Some(format!("{}: {}", id(text(&value[0]))?, word(&value[1])?))
}
/// [an alert's id, first seen, last sent].
fn alert(value: &Value) -> Option<String> {
    let sent = time(&value[2]).unwrap_or_else(|| "not sent".to_string());
    let first = time(&value[1]).unwrap_or_else(|| NOT_SAID.to_string());
    Some(format!(
        "{}: first seen {first}, last sent {sent}",
        id(text(&value[0]))?
    ))
}
/// [a setup step's id, how it ended].
fn step(value: &Value) -> Option<String> {
    let name = text(&value[0]);
    listed("steps", name).then(|| format!("{name}: {}", word(&value[1]).unwrap_or_default()))
}

/// `value` as a field of this `kind` may show it; None: there is nothing to show.
fn shown(kind: &str, value: &Value, filter: &Filter) -> Option<String> {
    match kind {
        "time" => time(value),
        "word" => word(value),
        "version" => formed(value, &VERSION_FORM),
        "model" => formed(value, &MODEL_FORM),
        "zone" => formed(value, &ZONE_FORM),
        "unit" => formed(value, &UNIT_FORM),
        "count" => number(value, ""),
        "percent" => number(value, " %"),
        "celsius" => number(value, " °C"),
        "size" => size(value),
        "duration" => Some(common::duration_words(value.as_f64()?.max(0.0) as u64)),
        "yes_no" => Some(yes_or_no(value.as_bool()?).to_string()),
        "finding" => finding(value),
        "alert" => alert(value),
        "step" => step(value),
        "job" => common::SHARED["recovery"][value.as_str()?]
            .is_object()
            .then(|| text(value).replace('_', " ")),
        "note" => facts()["notes"][value.as_str()?]
            .as_str()
            .map(str::to_string),
        "text" => {
            let said = value.as_str().filter(|said| !said.trim().is_empty())?;
            Some(
                filter
                    .line(&said.replace('\n', " "))
                    .unwrap_or_else(|| "left out, it may hold something private".to_string()),
            )
        }
        _ => None,
    }
}

/* ---------- the report ---------- */

/// A field of the list: its section, its name in the report and its kind.
fn allowed(section: &str, field: &str) -> Option<(&'static str, &'static str)> {
    let section = rows(&facts()["sections"]).find(|s| s["id"] == section)?;
    let found = rows(&section["fields"]).find(|f| f["id"] == field)?;
    Some((found["label"].as_str()?, found["kind"].as_str()?))
}
/// What a group of lines may be headed with: an app, a job, a copy, or a drive by its role
/// (with a number, when there can be more).
fn heading_allowed(of: &str) -> bool {
    let role = of.trim_end_matches(|c: char| c.is_ascii_digit() || c == ' ');
    of.is_empty()
        || common::APPS.iter().any(|app| app.1 == of)
        || common::SHARED["job_names"]
            .as_object()
            .is_some_and(|names| names.values().any(|name| name == of))
        || collect::CHECKS.iter().any(|check| check.1 == of)
        || listed("drives", role)
        || NUMBERED.contains(&role)
        || UNIT_FORM.is_match(of)
}
/// Things there can be more of, told apart by a number: their own names are private.
const MIRROR: &str = "Mirror";
const NAS_DISK: &str = "NAS disk";
const NEST: &str = "Family Nest";
const NUMBERED: [&str; 3] = [MIRROR, NAS_DISK, NEST];

struct Line {
    section: String,
    of: String,
    shown: String,
}
struct Report {
    filter: Filter,
    lines: Vec<Line>,
    /// How many lines were left out whole.
    left_out: usize,
    /// What was given but is not on the list (nothing, in a finished program).
    refused: Vec<String>,
}
impl Report {
    fn new(filter: Filter) -> Self {
        Report {
            filter,
            lines: vec![],
            left_out: 0,
            refused: vec![],
        }
    }
    /// One field of the report, under the heading `of` ("" for the section itself). Only
    /// what is on the list goes in; no value (null) leaves the field out.
    fn put(&mut self, section: &str, of: &str, field: &str, value: &Value) {
        let Some((label, kind)) = allowed(section, field).filter(|_| heading_allowed(of)) else {
            self.refused.push(format!("{section} {of} {field}"));
            return;
        };
        if let Some(shown) = shown(kind, value, &self.filter) {
            self.add(section, of, format!("{label}: {shown}"));
        }
    }
    /// A log: its lines, each through the filter, under the heading `of`.
    fn put_log(&mut self, of: &str, field: &str, log: &str) {
        let Some((label, "log")) = allowed("logs", field).filter(|_| heading_allowed(of)) else {
            self.refused.push(format!("logs {of} {field}"));
            return;
        };
        self.add("logs", of, format!("{label}:"));
        for line in log.lines().filter(|line| !line.trim().is_empty()) {
            match self.filter.line(line) {
                Some(shown) => self.add("logs", of, format!("  {shown}")),
                None => self.left_out += 1,
            }
        }
    }
    /// Every line is looked at once more: one with something known to be private is left out.
    fn add(&mut self, section: &str, of: &str, shown: String) {
        if self.filter.still_private(&shown) {
            self.left_out += 1;
            return;
        }
        self.lines.push(Line {
            section: section.to_string(),
            of: of.to_string(),
            shown,
        });
    }
    fn section(&self, out: &mut String, section: &Value) {
        out.push_str(&format!("\n== {} ==\n", text(&section["title"])));
        let mut of = "";
        let mut empty = true;
        for line in self
            .lines
            .iter()
            .filter(|line| section["id"] == line.section)
        {
            empty = false;
            if line.of != of {
                of = &line.of;
                out.push_str(&format!("{of}\n"));
            }
            let indent = if of.is_empty() { "" } else { "  " };
            out.push_str(&format!("{indent}{}\n", line.shown));
        }
        if empty {
            out.push_str(NOTHING);
        }
    }
    /// The whole report as plain text, at most REPORT_BYTES.
    fn render(&self) -> String {
        let mut out = format!(
            "{HEADING}\nFormat: {}\n{INTRODUCTION}\nLines left out because they might hold something private: {}\n",
            text(&facts()["format"]),
            self.left_out
        );
        for section in rows(&facts()["sections"]) {
            self.section(&mut out, section);
        }
        cut_to(out, REPORT_BYTES)
    }
}
/// `text` in at most `most` bytes, cut after a whole line, with a line that says so.
fn cut_to(mut text: String, most: usize) -> String {
    if text.len() <= most {
        return text;
    }
    let room = &text.as_bytes()[..most.saturating_sub(CUT_SHORT.len())];
    let end = room
        .iter()
        .rposition(|b| *b == b'\n')
        .map_or(0, |at| at + 1);
    text.truncate(end);
    text.push_str(CUT_SHORT);
    text
}

/* ---------- where it is read ---------- */

/// A command with a time limit in seconds: (its exit code, what it printed).
type Probe<'a> = &'a dyn Fn(&[&str], u64) -> (i32, String);

/// Everything the report is made from.
struct Sources<'a> {
    cfg: Value,
    status: Value,
    /// The apps drive, while it is mounted.
    data: Option<PathBuf>,
    os_release: PathBuf,
    setup_state: PathBuf,
    alerts_sent: PathBuf,
    computer: Computer,
    probe: Probe<'a>,
    until: Instant,
    now: f64,
}
impl Sources<'_> {
    /// What `args` print, or None when it fails or the report's time is over.
    fn ask(&self, args: &[&str]) -> Option<String> {
        let left = self.until.saturating_duration_since(Instant::now());
        if left.as_secs() == 0 {
            return None;
        }
        let (code, said) = (self.probe)(args, left.as_secs().min(ONE_COMMAND));
        (code == 0).then_some(said)
    }
    fn json(&self, rel: &str) -> Value {
        match &self.data {
            Some(data) => common::json(&data.join(rel), JSON_BYTES),
            None => json!({}),
        }
    }
    /// Setup's own folder: on the apps drive, or where setup keeps it before there is one.
    fn setup_file(&self, name: &str) -> PathBuf {
        self.data
            .iter()
            .map(|data| data.join("installer/state").join(name))
            .find(|path| path.is_file())
            .unwrap_or_else(|| self.setup_state.join(name))
    }
}

/// The report's text, made from `from`.
fn made(from: &Sources) -> Report {
    let tailscale = from.ask(&["tailscale", "status", "--json"]);
    let tailscale: Value = tailscale
        .and_then(|said| serde_json::from_str(&said).ok())
        .unwrap_or_default();
    let known = report_filter::known(
        &from.cfg,
        from.data.as_deref(),
        &from.status,
        &tailscale,
        &from.computer,
    );
    let mut out = Report::new(Filter::new(known, report_filter::drives(&from.cfg)));
    about(&mut out, from);
    nekoserver(&mut out, from);
    computer(&mut out, from, &tailscale);
    drives(&mut out, from);
    apps(&mut out, from);
    checks(&mut out, from);
    system(&mut out, from);
    backups(&mut out, from);
    alerts(&mut out, from);
    logs(&mut out, from);
    out
}

fn about(out: &mut Report, from: &Sources) {
    out.put("about", "", "made_at", &json!(from.now));
    out.put("about", "", "time_zone", &from.cfg["timezone"]);
    out.put("about", "", "readings_at", &from.status["generated_at"]);
    let missing = [
        (from.cfg["data_mount"].is_null(), "settings"),
        (from.status["generated_at"].is_null(), "readings"),
        (from.data.is_none(), "apps_drive"),
    ];
    for (_, what) in missing.iter().filter(|(gone, _)| *gone) {
        not_read(out, what);
    }
}
fn not_read(out: &mut Report, what: &str) {
    out.put("about", "", "not_read", &json!(what));
}

fn nekoserver(out: &mut Report, from: &Sources) {
    let part = "nekoserver";
    let release = &from.status["nekoserver_release"];
    out.put(part, "", "version", &json!(VERSION));
    out.put(part, "", "channel", &release["channel"]);
    out.put(part, "", "newest_release", &release["available"]["tag"]);
    out.put(part, "", "release_checked_at", &release["checked_at"]);
    for (job, _) in common::SHARED["recovery"].as_object().into_iter().flatten() {
        let journal = Path::new(common::journal(job));
        if journal.is_file() {
            out.put(part, "", "unfinished_job", &json!(job));
            let phase = &common::json(journal, JSON_BYTES)["phase"];
            out.put(part, "", "unfinished_at", phase);
        }
    }
    setup_steps(
        out,
        &common::json(&from.setup_file("state.json"), JSON_BYTES),
    );
}
/// How many of setup's steps are done, and how each other one ended.
fn setup_steps(out: &mut Report, states: &Value) {
    let steps = states.as_object().into_iter().flatten();
    let (done, open): (Vec<_>, Vec<_>) = steps
        .filter(|(_, state)| state["status"].is_string())
        .partition(|(_, state)| state["status"] == "success");
    out.put("nekoserver", "", "steps_done", &json!(done.len()));
    for (name, state) in open {
        out.put("nekoserver", "", "step", &json!([name, state["status"]]));
        out.put("nekoserver", "", "step_reason", &state["reason"]);
    }
}

fn computer(out: &mut Report, from: &Sources, tailscale: &Value) {
    let part = "computer";
    let metrics = &from.status["metrics"];
    let release = std::fs::read_to_string(&from.os_release).unwrap_or_default();
    let linux = release
        .lines()
        .find_map(|line| line.strip_prefix("PRETTY_NAME="))
        .map(|name| name.trim_matches('"'));
    let first_line = |said: Option<String>| said.and_then(|s| s.lines().next().map(str::to_string));
    out.put(part, "", "linux", &json!(linux));
    let kernel = first_line(from.ask(&["uname", "-r"]));
    out.put(part, "", "kernel", &json!(kernel));
    out.put(part, "", "processor", &metrics["cpu_model"]);
    out.put(part, "", "memory", &metrics["memory_total"]);
    out.put(part, "", "memory_used", &metrics["memory_percent"]);
    out.put(part, "", "temperature", &metrics["temperature"]);
    out.put(part, "", "uptime", &metrics["uptime_seconds"]);
    docker(out, from);
    // "1.90.6-t1234abcd-g5678": the version, without the marks of the build.
    let version = text(&tailscale["Version"]).split('-').next();
    out.put(part, "", "tailscale", &json!(version));
    out.put(part, "", "tailscale_state", &tailscale["BackendState"]);
}
/// Docker's version and storage, and how many containers are NekoServer's. Others are
/// counted, never named.
fn docker(out: &mut Report, from: &Sources) {
    let part = "computer";
    let info = from.ask(&[
        "docker",
        "info",
        "--format",
        "{{.ServerVersion}} {{.Driver}}",
    ]);
    let Some(info) = info else {
        not_read(out, "docker");
        return;
    };
    let mut said = info.split_whitespace();
    out.put(part, "", "docker", &json!(said.next()));
    out.put(part, "", "docker_storage", &json!(said.next()));
    let project = "{{.Label \"com.docker.compose.project\"}}|";
    if let Some(projects) = from.ask(&["docker", "ps", "-a", "--format", project]) {
        let ours = projects.lines().filter(|p| p.starts_with("neko-")).count();
        out.put(part, "", "containers_ours", &json!(ours));
        let others = projects.lines().count() - ours;
        out.put(part, "", "containers_other", &json!(others));
    }
}

/// A drive of the readings by its role. `extra` counts the drives beyond the first ones.
fn role(id: &str, extra: &mut usize) -> String {
    match id {
        "os" => "System drive".into(),
        "data_ssd" | "ssd" => "Apps drive".into(),
        "media_hdd" | "media" => "Media drive".into(),
        "usb" => "USB backup drive".into(),
        _ => {
            *extra += 1;
            format!("Extra drive {extra}")
        }
    }
}
fn drives(out: &mut Report, from: &Sources) {
    let part = "drives";
    let mut extra = 0;
    for drive in rows(&from.status["storage"]) {
        let of = role(text(&drive["id"]), &mut extra);
        out.put(part, &of, "drive_state", &drive["status"]);
        out.put(part, &of, "size", &drive["total"]);
        out.put(part, &of, "used", &drive["used_percent"]);
        out.put(part, &of, "read_only", &drive["read_only"]);
        out.put(part, &of, "fs_errors", &drive["fs_errors"]);
        out.put(part, &of, "health", &drive["smart"]["status"]);
        out.put(
            part,
            &of,
            "drive_temperature",
            &drive["smart"]["temperature"],
        );
        for kind in rows(&from.status["data_kinds"]) {
            if on_it(text(&kind["place"]), text(&drive["id"])) {
                out.put(part, &of, "holds", &kind["kind"]);
            }
        }
    }
    for (n, array) in rows(&from.status["arrays"]).enumerate() {
        out.put(
            part,
            &format!("{MIRROR} {}", n + 1),
            "mirror",
            &array["status"],
        );
    }
    for (n, target) in rows(&from.status["network_storage"]["targets"]).enumerate() {
        out.put(
            part,
            &format!("{NAS_DISK} {}", n + 1),
            "nas",
            &target["state"],
        );
    }
    let job = &from.status["storage_job"];
    out.put(part, "", "drive_job", &job["result"]["state"]);
    out.put(part, "", "drive_job_unfinished", &job["unfinished"]);
}
/// The settings say "ssd" and "media" for the drives the readings call data_ssd and media_hdd.
fn on_it(place: &str, drive: &str) -> bool {
    match place {
        "ssd" => drive == "data_ssd",
        "media" => drive == "media_hdd",
        _ => !place.is_empty() && place == drive,
    }
}

fn apps(out: &mut Report, from: &Sources) {
    let part = "apps";
    let restarts = restarts(from);
    for app in rows(&from.status["applications"]) {
        let id = text(&app["id"]);
        let Some(of) = common::APPS.iter().find(|known| known.0 == id).map(|a| a.1) else {
            continue;
        };
        out.put(part, of, "app_state", &app["state"]);
        out.put(part, of, "app_health", &app["health"]);
        out.put(part, of, "answers", &app["responding"]);
        let project = format!("neko-{id}");
        let mine = restarts.iter().filter(|(p, _)| *p == project);
        let count: Vec<u64> = mine.map(|(_, count)| *count).collect();
        if !count.is_empty() {
            out.put(part, of, "restarts", &json!(count.iter().sum::<u64>()));
        }
        let updates = rows(&from.status["waiting_updates"]["apps"]).find(|u| u["app"] == id);
        if let Some(updates) = updates {
            app_updates(out, of, updates);
        }
    }
}
fn app_updates(out: &mut Report, of: &str, updates: &Value) {
    out.put("apps", of, "app_version", &updates["installed"]);
    for waiting in rows(&updates["waiting"]) {
        out.put("apps", of, "waiting_version", &waiting["version"]);
        out.put("apps", of, "waiting_since", &waiting["first_seen"]);
    }
    let last = &updates["history"]["last_update"];
    out.put("apps", of, "last_update_at", &last["at"]);
    out.put("apps", of, "last_update", &last["result"]);
}
/// How often Docker restarted each container: (its Compose project, the count). Only these
/// two facts are asked for: the rest of what Docker knows holds passwords.
fn restarts(from: &Sources) -> Vec<(String, u64)> {
    let Some(ids) = from.ask(&["docker", "ps", "-aq"]) else {
        return vec![];
    };
    let ids: Vec<&str> = ids.split_whitespace().collect();
    if ids.is_empty() {
        return vec![];
    }
    let facts = "{{.RestartCount}} {{index .Config.Labels \"com.docker.compose.project\"}}";
    let mut asked = vec!["docker", "inspect", "--format", facts];
    asked.extend(ids);
    let said = from.ask(&asked).unwrap_or_default();
    said.lines()
        .filter_map(|line| line.split_once(' '))
        .filter_map(|(count, project)| Some((project.to_string(), count.parse().ok()?)))
        .collect()
}

fn checks(out: &mut Report, from: &Sources) {
    let part = "checks";
    for alert in rows(&from.status["alerts"]) {
        out.put(part, "", "alert_now", &json!([alert["id"], alert["level"]]));
    }
    for check in rows(&from.status["media"]["checks"]).filter(|c| c["status"] != "pass") {
        out.put(
            part,
            "",
            "app_check",
            &json!([check["key"], check["status"]]),
        );
    }
    let server = from.json("reports/acceptance/latest.json");
    for check in rows(&server["automatic"]).filter(|c| c["status"] != "pass") {
        out.put(
            part,
            "",
            "server_check",
            &json!([check["id"], check["status"]]),
        );
        out.put(part, "", "server_check_detail", &check["detail"]);
    }
    for unit in failed_units(from) {
        out.put(part, "", "failed_unit", &json!(unit));
    }
}
/// NekoServer's services that failed, as systemd lists them.
fn failed_units(from: &Sources) -> Vec<String> {
    let said = from.ask(&[
        "systemctl",
        "list-units",
        "nekoserver-*",
        "--state=failed",
        "--plain",
        "--no-legend",
        "--no-pager",
    ]);
    said.unwrap_or_default()
        .lines()
        .filter_map(|line| line.split_whitespace().next())
        .filter(|unit| UNIT_FORM.is_match(unit))
        .take(FAILED_UNITS)
        .map(str::to_string)
        .collect()
}

fn system(out: &mut Report, from: &Sources) {
    let part = "system";
    let updates = &from.status["system_updates"];
    out.put(part, "", "system_checked_at", &updates["checked_at"]);
    out.put(part, "", "system_waiting", &updates["count"]);
    out.put(part, "", "restart", &updates["restart"]);
}

fn backups(out: &mut Report, from: &Sources) {
    let part = "backups";
    for job in rows(&from.status["backups"]) {
        let id = text(&job["id"]);
        let of = common::job_name(id);
        if of.is_empty() {
            continue;
        }
        out.put(part, of, "job_state", &job["status"]);
        out.put(part, of, "job_started", &job["last_attempt"]);
        let saved = from.json(&format!("reports/jobs/{id}.json"));
        out.put(part, of, "job_finished", &saved["finished_at"]);
        out.put(part, of, "job_success", &job["last_success"]);
        out.put(part, of, "job_stage", &saved["stage"]);
        out.put(part, of, "job_reason", &job["reason"]);
        // How many, never which: the list holds the names of the person's files.
        let missing = saved["missing"].as_array().map(Vec::len).filter(|n| *n > 0);
        out.put(part, of, "job_missing", &json!(missing));
    }
    for copy in rows(&from.status["integrity"]) {
        let check = collect::CHECKS.iter().find(|check| copy["id"] == check.0);
        let of = check.map_or("", |check| check.1);
        out.put(part, of, "copy_checked", &copy["full_at"]);
        out.put(part, of, "copy_damaged", &copy["damaged"]);
        out.put(part, of, "copy_missing", &copy["missing"]);
        out.put(part, of, "copy_unchecked", &copy["unverified"]);
    }
    for (n, nest) in rows(&from.status["nest"]["backups"]).enumerate() {
        let of = format!("{NEST} {}", n + 1);
        out.put(part, &of, "nest_state", &nest["state"]);
        out.put(part, &of, "nest_success", &nest["last_success"]);
    }
    out.put(part, "", "backup_password", &from.status["backup_key"]);
}

fn alerts(out: &mut Report, from: &Sources) {
    let part = "alerts";
    let sent = common::json(&from.alerts_sent, JSON_BYTES);
    for (id, entry) in sent["entries"].as_object().into_iter().flatten() {
        let last = entry["last_sent"].as_f64().or(entry["first_seen"].as_f64());
        if last.is_some_and(|at| from.now - at <= ALERT_SECONDS) {
            let seen = json!([id, entry["first_seen"], entry["last_sent"]]);
            out.put(part, "", "alert_seen", &seen);
        }
    }
    let phone = &from.status["notifications"];
    out.put(part, "", "phone", &phone["status"]);
    out.put(part, "", "phone_reason", &phone["reason"]);
    out.put(part, "", "phone_success", &phone["last_success"]);
}

/// The end of a file: its last LOG_BYTES, without the line they begin in the middle of.
fn end_of(path: &Path) -> Option<String> {
    use std::io::{Read, Seek, SeekFrom};
    let mut file = common::file(path).ok()?;
    let length = file.metadata().ok()?.len();
    let from = length.saturating_sub(LOG_BYTES);
    file.seek(SeekFrom::Start(from)).ok()?;
    let mut bytes = vec![];
    file.take(LOG_BYTES).read_to_end(&mut bytes).ok()?;
    let said = String::from_utf8_lossy(&bytes).into_owned();
    if from > 0 {
        if let Some((_, whole)) = said.split_once('\n') {
            return Some(whole.to_string());
        }
    }
    Some(said)
}
/// A service's last lines, without the computer's name (the times are UTC, common::command).
fn unit_log(from: &Sources, unit: &str) -> Option<String> {
    from.ask(&[
        "journalctl",
        "-u",
        unit,
        "--since=-7d",
        "-n",
        JOB_LINES,
        "-o",
        "short-iso",
        "--no-hostname",
        "--no-pager",
        "-q",
    ])
}
fn logs(out: &mut Report, from: &Sources) {
    if let Some(log) = end_of(&from.setup_file("install.log")) {
        let lines: Vec<&str> = log.lines().collect();
        let last = &lines[lines.len().saturating_sub(SETUP_LINES)..];
        out.put_log("", "log_setup", &last.join("\n"));
    }
    let failed = failed_units(from);
    let failed = failed
        .iter()
        .map(String::as_str)
        .filter(|unit| !LOGGED_JOBS.contains(unit))
        .map(|unit| (unit, "log_failed"));
    let mut all_read = true;
    for (unit, field) in LOGGED_JOBS
        .into_iter()
        .map(|unit| (unit, "log_job"))
        .chain(failed)
    {
        match unit_log(from, unit) {
            Some(log) if !log.trim().is_empty() => out.put_log(unit, field, &log),
            Some(_) => {}
            None => all_read = false,
        }
    }
    if !all_read {
        not_read(out, "logs");
    }
}

/* ---------- the two ways to ask for it ---------- */

/// The report of this server, from the settings in `config`.
fn of_this_server(config: &Path) -> String {
    let cfg = common::json(config, JSON_BYTES);
    let status = common::json(Path::new(assist::STATUS), 20_000_000);
    let data = cfg["data_mount"]
        .as_str()
        .and_then(|path| common::unlooked_mount_path(path).ok())
        .filter(|path| common::mount_table_entry(path).is_some());
    let from = Sources {
        cfg,
        status,
        data,
        os_release: "/etc/os-release".into(),
        setup_state: SETUP_STATE.into(),
        alerts_sent: ALERTS_SENT.into(),
        computer: Computer::default(),
        probe: &common::probe,
        until: Instant::now() + TIME,
        now: common::now(),
    };
    made(&from).render()
}

/// The dashboard's request, once its PIN is checked: the text, and the name to save it by.
pub fn answer(config: Option<&Path>) -> Value {
    let Some(config) = config else {
        return control::refuse("E42", "The report is switched off on this server.");
    };
    let name = chrono::Local::now().format("nekoserver-report-%Y-%m-%d-%H%M.txt");
    json!({"ok": true, "text": of_this_server(config), "name": name.to_string()})
}

/// `diagnostic-report --config <settings>`: the same text, printed (install.sh --report).
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    print!("{}", of_this_server(&a.path("config")?));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit;

    const NOW: f64 = 1_800_000_000.0;
    /// What every made-up source below holds somewhere, and the report never may.
    const PRIVATE: [&str; 12] = [
        "surprise",
        "Marigold",
        "Paddington",
        "482913",
        "Orchard-Gate-9",
        "tail9f3c",
        "203.0.113.7",
        "rosa@",
        "ATTIC",
        "bluebell",
        "iqn.2004",
        "Hilltop",
    ];

    /// `value` with a field nobody put on the list in each of its objects.
    fn with_more_fields(mut value: Value) -> Value {
        match &mut value {
            Value::Object(fields) => {
                for inner in fields.values_mut() {
                    *inner = with_more_fields(inner.take());
                }
                fields.insert("surprise".into(), json!("a surprise for Marigold"));
            }
            Value::Array(items) => {
                for item in items.iter_mut() {
                    *item = with_more_fields(item.take());
                }
            }
            _ => {}
        }
        value
    }
    fn status() -> Value {
        let mut status = json!({"generated_at": NOW, "version": VERSION});
        let parts = [drive_readings(), app_readings(), job_readings()];
        for (name, reading) in parts.iter().filter_map(Value::as_object).flatten() {
            status[name] = reading.clone();
        }
        status
    }
    fn drive_readings() -> Value {
        json!({
            "metrics": {"cpu_model": "AMD Ryzen 5 5600G with Radeon Graphics", "memory_total": 16e9,
                "memory_percent": 41.2, "temperature": 55.0, "uptime_seconds": 90000.0},
            "storage": [
                {"id": "data_ssd", "name": "Apps drive", "mount": "/srv/nekoserver", "status": "mounted",
                    "total": 5e11, "used_percent": 99.6, "smart": {"status": "pass", "temperature": 38.0}},
                {"id": "d3", "name": "Marigold's films", "status": "missing", "smart": {"status": "unknown"}}],
            "data_kinds": [{"kind": "photos", "place": "ssd"}, {"kind": "movies", "place": "d3"}],
            "disks": [{"label": "ATTIC", "serial": "ZX81Q"}],
            "arrays": [{"id": "md-md0", "status": "healthy"}],
            "network_storage": {"portal": "203.0.113.7", "targets": [
                {"target": "iqn.2004-04.com.example:attic", "state": "lost"}]},
            "storage_job": {"result": {"state": "done", "message": "Moved Marigold"}, "unfinished": false},
        })
    }
    fn app_readings() -> Value {
        json!({
            "nekoserver_release": {"channel": "beta", "checked_at": NOW,
                "available": {"tag": "v2.1.0", "name": "Marigold"}},
            "applications": [{"id": "jellyfin", "name": "Jellyfin", "state": "restarting",
                "health": "unhealthy", "responding": false}],
            "waiting_updates": {"apps": [{"app": "jellyfin", "installed": "10.11.4", "waiting": [
                {"version": "10.11.5", "first_seen": NOW}],
                "history": {"last_update": {"at": NOW, "result": "installed"}}}]},
            "alerts": [{"id": "share:Marigold", "level": "critical", "title": "Marigold", "detail": "Marigold"},
                {"id": "backup:applications", "level": "warning"}],
            "media": {"checks": [{"key": "jellyfin", "status": "fail"}, {"key": "sonarr", "status": "pass"}]},
            "system_updates": {"checked_at": NOW, "count": 12, "restart": "required"},
        })
    }
    fn job_readings() -> Value {
        json!({
            "backups": [{"id": "applications", "status": "fail", "last_attempt": NOW, "last_success": NOW,
                "reason": "Not enough space for 'Marigold': 12 GB free"}],
            "integrity": [{"id": "archive", "full_at": NOW, "damaged": 1, "missing": 0, "unverified": 4}],
            "nest": {"backups": [{"id": "n1", "from": "Hilltop", "state": "failed", "last_success": NOW,
                "message": "Marigold"}]},
            "notifications": {"status": "fail", "reason": "unreachable", "last_success": NOW},
            "backup_key": true,
        })
    }
    /// What the commands print, with private things in it.
    fn said(args: &[&str], _: u64) -> (i32, String) {
        let answer = match args {
            ["uname", ..] => "6.12.1-arch1-1\n",
            ["tailscale", ..] => {
                r#"{"Version": "1.90.6-t1234abcd-g5678", "BackendState": "Running", "Self": {"HostName": "bluebell", "DNSName": "bluebell.tail9f3c.ts.net."}}"#
            }
            ["docker", "info", ..] => "28.5.1 overlay2\n",
            ["docker", "ps", "-aq"] => "aaa bbb\n",
            ["docker", "ps", ..] => "neko-jellyfin|\nMarigold-blog|\n|\n",
            ["docker", "inspect", ..] => "37 neko-jellyfin\n2 Marigold-blog\n",
            ["systemctl", ..] => "nekoserver-host-backup.service loaded failed failed Marigold\nMarigold.service loaded\n",
            ["journalctl", ..] => "2026-12-20T02:41:09+00:00 nekoserver-updates[81]: asked bluebell.tail9f3c.ts.net at 203.0.113.7\n2026-12-20T02:42:09+00:00 nekoserver-updates[81]: could not copy Marigold.jpg\n",
            _ => return (1, String::new()),
        };
        (0, answer.to_string())
    }
    fn no_answer(_: &[&str], _: u64) -> (i32, String) {
        (1, String::new())
    }
    fn write(path: &Path, value: &Value) {
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        common::atomic_json(path, value).unwrap();
    }
    /// A made-up server in a scratch folder: every file the report reads, each with more
    /// fields than the report knows, and the places where secrets are kept.
    fn server(name: &str) -> (PathBuf, Sources<'static>) {
        let root = testkit::temp_dir().join(format!("neko-report-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let data = root.join("data");
        write(
            &data.join("secrets/accounts/credentials.json"),
            &json!({"apps": {"jellyfin": {"username": "rosa", "password": "Orchard-Gate-9"}},
                "others": {"dashboard_pin": "482913"}}),
        );
        let states = json!({"docker": {"status": "success"}, "photos": {"status": "failed",
            "reason": "tried Orchard-Gate-9 for rosa@example.org"}, "Marigold": {"status": "failed"}});
        write(
            &data.join("installer/state/state.json"),
            &with_more_fields(states),
        );
        let job = json!({"finished_at": NOW, "stage": "copying the apps",
            "missing": ["Paddington (2014)", "Marigold.jpg"]});
        write(
            &data.join("reports/jobs/applications.json"),
            &with_more_fields(job),
        );
        let checks = json!({"automatic": [{"id": "containers", "name": "Marigold", "status": "fail",
            "detail": "Jellyfin is unhealthy"}], "manual": []});
        write(
            &data.join("reports/acceptance/latest.json"),
            &with_more_fields(checks),
        );
        let sent = json!({"destination": "https://ntfy.sh/Marigold", "entries": {
            "share:Marigold": {"first_seen": NOW, "last_sent": NOW},
            "space:data_ssd": {"first_seen": NOW, "last_sent": null},
            "mount:d3": {"first_seen": 1.0, "last_sent": 1.0}}});
        write(&root.join("sent.json"), &with_more_fields(sent));
        let log = "[3/33] Docker\nreading /srv/nekoserver/appdata/jellyfin/Paddington now\nPIN 482913 typed\n";
        std::fs::write(data.join("installer/state/install.log"), log).unwrap();
        std::fs::write(
            root.join("os"),
            "NAME=x\nPRETTY_NAME=\"Debian GNU/Linux 12 (bookworm)\"\n",
        )
        .unwrap();
        std::fs::write(root.join("name"), "bluebell\n").unwrap();
        let cfg = json!({"timezone": "Europe/Berlin", "data_mount": "/srv/nekoserver",
            "media_mount": "/mnt/nekoserver-media", "storage": {"d3": {"uuid": "u"}},
            "networking": {"shares": {"Marigold": "library/movies"}}});
        let from = Sources {
            cfg: with_more_fields(cfg),
            status: with_more_fields(status()),
            data: Some(data),
            os_release: root.join("os"),
            setup_state: root.join("no-setup"),
            alerts_sent: root.join("sent.json"),
            computer: Computer {
                host_name: root.join("name"),
                passwd: root.join("passwd"),
                homes: root.join("home"),
                labels: root.join("labels"),
            },
            probe: &said,
            until: Instant::now() + TIME,
            now: NOW,
        };
        (root, from)
    }

    #[test]
    fn the_report_holds_the_listed_fields_and_nothing_private() {
        let (root, from) = server("whole");
        let report = made(&from);
        assert_eq!(report.refused, Vec::<String>::new());
        let shown = report.render();
        for private in PRIVATE {
            let found = shown.to_lowercase().contains(&private.to_lowercase());
            assert!(!found, "{private} is in the report:\n{shown}");
        }
        for line in [
            "Format: neko-diagnostic-v1",
            "Time zone: Europe/Berlin",
            "Release channel: beta",
            "Newer release offered: v2.1.0",
            "Setup steps done: 1",
            "Setup step: photos: failed",
            "Linux: Debian GNU/Linux 12 (bookworm)",
            "Processor: AMD Ryzen 5 5600G with Radeon Graphics",
            "Docker: 28.5.1",
            "NekoServer containers: 1",
            "Other containers: 2",
            "Tailscale: 1.90.6\n",
            "Tailscale state: Running",
            "Apps drive\n  State: mounted\n  Size: 500.0 GB\n  In use: 100 %",
            "Extra drive 1\n  State: missing",
            "NAS disk 1\n  NAS disk: lost",
            "Jellyfin\n  State: restarting\n  Health check: unhealthy\n  Answers: no\n  Restarts by Docker: 37",
            "Version waiting: 10.11.5",
            "Alert: share:…: critical",
            "Alert: backup:applications: warning",
            "App check: jellyfin: fail",
            "Server check: containers: fail",
            "Failed service: nekoserver-host-backup.service",
            "Nightly app backup\n  State: fail",
            "Stage: copying the apps",
            "Files it could not copy: 2",
            "Family Nest 1\n  State: failed",
            "Alert: space:data_ssd: first seen",
            "Alerts to the phone: fail",
            "Setup, last lines:\n  [3/33] Docker\n  reading <apps drive>/appdata/jellyfin/…",
        ] {
            assert!(shown.contains(line), "{line} is not in the report:\n{shown}");
        }
        // The alert that is long over is not in it, and the lines left out are counted.
        assert!(!shown.contains("mount:d3"));
        assert!(!shown.contains("might hold something private: 0"));
        let _ = std::fs::remove_dir_all(root);
    }

    /// A field the program knows and the list doesn't never reaches the report.
    #[test]
    fn a_field_that_is_not_on_the_list_stays_out() {
        let mut report = Report::new(Filter::new(Default::default(), vec![]));
        report.put("apps", "Jellyfin", "surprise", &json!("Marigold"));
        report.put("apps", "Marigold", "app_state", &json!("running"));
        report.put("apps", "Jellyfin", "app_state", &json!("Marigold"));
        report.put("apps", "Jellyfin", "app_version", &json!("Marigold"));
        report.put_log("", "surprise", "Marigold");
        assert_eq!(report.refused.len(), 3);
        let shown = report.render();
        assert!(!shown.contains("Marigold"));
        assert!(shown.contains("  State: unknown\n  Version: unknown\n"));
    }

    /// Every field of the list has a kind the report knows, so none is dropped in silence.
    #[test]
    fn every_kind_of_the_list_is_known() {
        let filter = Filter::new(Default::default(), vec![]);
        let some = |kind: &str| match kind {
            "yes_no" => json!(true),
            "finding" => json!(["docker", "fail"]),
            "alert" => json!(["docker", 1.0, 2.0]),
            "step" => json!(["docker", "failed"]),
            "job" => json!("host"),
            "note" => json!("docker"),
            "count" | "percent" | "celsius" | "size" | "duration" | "time" => json!(1.0),
            _ => json!("nekoserver-updates.service"),
        };
        for section in rows(&facts()["sections"]) {
            for field in rows(&section["fields"]) {
                let kind = text(&field["kind"]);
                if kind != "log" {
                    assert!(shown(kind, &some(kind), &filter).is_some(), "{kind}");
                }
            }
        }
    }

    #[test]
    fn what_could_not_be_read_is_said() {
        let (root, mut from) = server("away");
        from.data = None;
        from.status = json!({});
        from.probe = &no_answer;
        let shown = made(&from).render();
        for what in ["readings", "apps_drive", "docker", "logs"] {
            assert!(shown.contains(text(&facts()["notes"][what])), "{shown}");
        }
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_report_that_is_too_long_is_cut_after_a_line_and_says_so() {
        let long = "a line of the log\n".repeat(100);
        let cut = cut_to(long.clone(), 1000);
        assert!(cut.len() <= 1000 && cut.ends_with(CUT_SHORT));
        assert!(long.starts_with(cut.strip_suffix(CUT_SHORT).unwrap()));
        assert_eq!(cut_to("short\n".into(), 1000), "short\n");
    }
}
