//! The Drives page, on the control service's side (control.rs; the PIN is already
//! checked when these are called, and re-typed for the ops that erase or delete). The
//! names, paths and words are shared.json's "storage_jobs", which storage_jobs.py reads
//! too.
//!
//! As the Media folders page (media_folders.rs): the page never changes anything itself
//! and never reads a disk. A request is checked field by field, written as request.json
//! in this service's own folder, and nekoserver-storage.service started, which runs
//! storage_jobs.py as root. One job at a time; a job cut off by a power cut (its journal
//! still there) is finished or put back at the next start before anything else is taken.
use crate::common::{self, SHARED};
use crate::control::refuse;
use crate::media_folders::Runner;
use crate::words::{filled, Technical};
use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::Duration,
};

fn facts() -> &'static Value {
    &SHARED["storage_jobs"]
}
fn fact(key: &str) -> &'static str {
    facts()[key].as_str().unwrap_or("")
}
fn listed(key: &str) -> Vec<&'static str> {
    facts()[key]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect()
}

/// The Drives page's record of a job that is not finished: until it is, nothing else may
/// start or stop the apps (apps::journals).
pub(crate) static JOURNAL: std::sync::LazyLock<PathBuf> =
    std::sync::LazyLock::new(|| Path::new(fact("state")).join(fact("journal")));
/// A request younger than this whose service has not started yet is still on its way.
const ON_ITS_WAY: Duration = Duration::from_secs(60);
const NOT_STARTED: &str = "The change couldn't start, so nothing was changed. Try again. If it keeps failing, restart your server.";
const STOPPED: &str = "The change stopped half way, perhaps because your server restarted. Nothing more will change. Press Scan for drives to see your drives as they are now.";
const UNFINISHED: &str = "A change to your drives stopped half way, because your server stopped during it or a drive it needs is not connected. Connect the drive, then press Retry on this page or restart your server. If you have lost that drive for good, press Finish without that drive. Your server finishes the change, or puts it back as it was, before it starts another one.";
const NOTHING_WAITS: &str = "No change is waiting to finish.";
const ASK_DISK: &str = "Press Scan for drives, then choose the drive again from the list.";

/// The page's ops (serve.rs names them) and the job each one starts.
fn job_of(op: &str) -> Option<&'static str> {
    Some(match op {
        "app_storage_look" => "look",
        "app_drive_use" => "use",
        "app_drive_release" => "release",
        "app_data_move" => "move",
        "app_data_move_back" => "back",
        "app_data_delete_old" => "delete_old",
        "app_mirror_add" => "mirror_add",
        // A change that could not be finished: tried again, or given up.
        "app_data_retry" => "retry",
        "app_data_give_up" => "give_up",
        // One app's files on one drive (part_jobs.py).
        "app_part_move" => "move_part",
        "app_part_delete" => "delete_part",
        "app_deleted_back" => "bring_back",
        "app_deleted_now" => "delete_now",
        _ => return None,
    })
}
/// The ops that erase a drive or delete a copy: the PIN is typed again for them.
pub fn needs_pin(op: &str, request: &Value) -> bool {
    match op {
        "app_drive_use" => request["how"] != "take_over",
        "app_data_delete_old"
        | "app_mirror_add"
        | "app_data_retry"
        | "app_data_give_up"
        | "app_part_delete"
        | "app_deleted_now" => true,
        _ => false,
    }
}

/// A disk's stable name as look.json gives it: never /dev/sdX, never a path.
fn by_id(value: &Value) -> Option<&str> {
    value.as_str().filter(|v| {
        (1..=200).contains(&v.len())
            && v.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._:-".contains(&b))
            && crate::drives::BY_ID_KINDS
                .iter()
                .any(|kind| v.len() > kind.len() && v.starts_with(kind))
    })
}
/// Printable words of 1 to `most` characters (a serial, a typed confirm).
fn words(value: &Value, most: usize) -> Option<&str> {
    value.as_str().filter(|v| {
        !v.trim().is_empty() && v.chars().count() <= most && !v.chars().any(char::is_control)
    })
}
/// A place for data: the two role drives or an extra drive.
fn place(value: &Value) -> Option<&str> {
    value
        .as_str()
        .filter(|v| ["ssd", "media"].contains(v) || crate::drives::extra(v))
}
fn hex16(value: &Value) -> Option<&str> {
    value.as_str().filter(|v| {
        v.len() == 16
            && v.bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    })
}

/// One app's files on one drive, as drive_parts.py names them: "library", or the slot of a
/// folder of the Media folders page ("movies-2").
fn part(value: &Value) -> Option<&str> {
    value.as_str().filter(|v| {
        (1..=40).contains(&v.len())
            && v.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    })
}
const ASK_PART: &str = "Press Scan for drives, then choose the files again.";

/// The request as storage_jobs.py takes it: only the fields the job needs, each one
/// checked; Err(why) in the person's words. The PIN is never written.
pub fn checked(op: &str, request: &Value) -> std::result::Result<Value, &'static str> {
    let job = job_of(op).ok_or("This request is not supported. Reload the page and try again.")?;
    let mut asked = json!({"job": job});
    let disk = |asked: &mut Value| -> std::result::Result<(), &'static str> {
        let id = by_id(&request["disk"]).ok_or(ASK_DISK)?;
        let serial = words(&request["serial"], 100).ok_or(ASK_DISK)?;
        let size = request["size_bytes"]
            .as_u64()
            .filter(|s| *s > 0)
            .ok_or(ASK_DISK)?;
        asked["disk"] = json!({"by_id": id, "serial": serial, "size_bytes": size});
        Ok(())
    };
    let confirm = |asked: &mut Value| -> std::result::Result<(), &'static str> {
        asked["confirm"] =
            json!(words(&request["confirm"], 100).ok_or("To confirm, type the words shown.")?);
        Ok(())
    };
    let kind = |asked: &mut Value| -> std::result::Result<(), &'static str> {
        let kind = request["kind"]
            .as_str()
            .filter(|k| listed("kinds").contains(k))
            .ok_or("Choose which of your files this is for, then try again.")?;
        asked["kind"] = json!(kind);
        Ok(())
    };
    // A tick the page sends with its window's words, passed on only when it is true:
    // "beside_ok" for a move, or a move back, that backs a kind up on its own drive
    // (storage_jobs.py beside_ticked); "old_copy_ok" for releasing a drive that is away
    // and holds an old copy (release); "extra_ok" for erasing a disk a mirror could take
    // (use); "saved_ok" for deleting an old copy or set-aside files that may hold the only
    // copy of a file (delete_old).
    let tick = |asked: &mut Value, name: &str| {
        if request[name] == true {
            asked[name] = json!(true);
        }
    };
    let copy = |asked: &mut Value| -> std::result::Result<(), &'static str> {
        asked["copy"] =
            json!(hex16(&request["copy"])
                .ok_or("Choose which old copy this is for, then try again.")?);
        Ok(())
    };
    match job {
        "look" | "retry" | "give_up" => {}
        "use" => {
            disk(&mut asked)?;
            let how = request["how"]
                .as_str()
                .filter(|h| ["take_over", "erase"].contains(h))
                .ok_or("Choose whether to use the drive as it is or to erase it.")?;
            asked["how"] = json!(how);
            if how == "erase" {
                confirm(&mut asked)?;
                tick(&mut asked, "extra_ok");
                // "Erase it and move Photos there": the move that follows once the drive is
                // ready (storage_jobs.py run_request).
                if !request["part"].is_null() {
                    let part = part(&request["part"]).ok_or(ASK_PART)?;
                    let mut then = json!({"part": part});
                    kind(&mut then)?;
                    asked["then"] = then;
                }
            }
        }
        "release" => {
            let drive = request["drive"]
                .as_str()
                .filter(|d| crate::drives::extra(d))
                .ok_or("Choose which Extra drive this is for, then try again.")?;
            asked["drive"] = json!(drive);
            tick(&mut asked, "old_copy_ok");
        }
        "move" => {
            kind(&mut asked)?;
            asked["to"] = json!(place(&request["to"]).ok_or("Choose the drive to move it to.")?);
            tick(&mut asked, "beside_ok");
        }
        "back" => {
            kind(&mut asked)?;
            copy(&mut asked)?;
            tick(&mut asked, "beside_ok");
        }
        "delete_old" => {
            kind(&mut asked)?;
            copy(&mut asked)?;
            confirm(&mut asked)?;
            // The window's tick that what may be the only copy of a file was saved: the job
            // checks it itself (storage_jobs.py delete_old, delete_kept).
            tick(&mut asked, "saved_ok");
        }
        "move_part" => {
            kind(&mut asked)?;
            asked["part"] = json!(part(&request["part"]).ok_or(ASK_PART)?);
            asked["to"] = json!(place(&request["to"]).ok_or("Choose the drive to move it to.")?);
        }
        "delete_part" => {
            kind(&mut asked)?;
            asked["part"] = json!(part(&request["part"]).ok_or(ASK_PART)?);
            // The drive the page showed ("" for one the settings name no filesystem for): the
            // job refuses another one in its place.
            let uuid = &request["uuid"];
            asked["uuid"] = match uuid.as_str() {
                Some("") => json!(""),
                _ => json!(words(uuid, 100).ok_or(ASK_PART)?),
            };
            confirm(&mut asked)?;
            // The window's tick that these files are gone for good after the wait: the job
            // checks it itself (part_jobs.py asked_delete).
            tick(&mut asked, "sure");
        }
        "bring_back" | "delete_now" => {
            kind(&mut asked)?;
            asked["copy"] = json!(hex16(&request["copy"]).ok_or(ASK_PART)?);
            if job == "delete_now" {
                confirm(&mut asked)?;
            }
        }
        _ => {
            let array = request["array"]
                .as_str()
                .filter(|a| {
                    let name = a.strip_prefix("md-").or_else(|| a.strip_prefix("btrfs-"));
                    name.is_some_and(|n| {
                        (1..=64).contains(&n.len())
                            && n.bytes()
                                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
                    })
                })
                .ok_or("Choose which mirror this is for, then try again.")?;
            asked["array"] = json!(array);
            disk(&mut asked)?;
            confirm(&mut asked)?;
        }
    }
    Ok(asked)
}

/// The page's job folder and the state folder, and how it starts the service. One lock:
/// two presses at once never both start a job.
pub struct Storage {
    folder: PathBuf,
    state: PathBuf,
    run: Runner,
    one: Mutex<()>,
}
impl Default for Storage {
    fn default() -> Self {
        Storage::new(
            PathBuf::from(fact("folder")),
            PathBuf::from(fact("state")),
            Arc::new(|a| common::probe(a, 30)),
        )
    }
}
impl Storage {
    pub fn new(folder: PathBuf, state: PathBuf, run: Runner) -> Self {
        Storage {
            folder,
            state,
            run,
            one: Mutex::new(()),
        }
    }
    /// No answer in time (a busy server) is not "stopped".
    fn running(&self) -> bool {
        let (code, said) = (self.run)(&["systemctl", "is-active", fact("unit")]);
        code < 0
            || matches!(
                said.trim(),
                "active" | "activating" | "reloading" | "deactivating"
            )
    }
    fn waiting(&self) -> bool {
        fs::symlink_metadata(self.folder.join(fact("request")))
            .ok()
            .and_then(|m| m.modified().ok())
            .is_some_and(|t| t.elapsed().unwrap_or_default() < ON_ITS_WAY)
    }
    fn unfinished(&self) -> bool {
        fs::symlink_metadata(self.state.join(fact("journal"))).is_ok()
    }
    fn read(&self, name: &str, limit: usize) -> Value {
        let found = common::json(&self.state.join(fact(name)), limit);
        if found["format"] == fact("format") {
            found
        } else {
            Value::Null
        }
    }
    /// The last look at the disks (look.json), without its format; null before the first.
    pub fn look(&self) -> Value {
        let mut look = self.read("look", 4_000_000);
        if let Some(o) = look.as_object_mut() {
            o.remove("format");
        }
        look
    }

    /// How much the files deleted on the page take until they are gone for good, by drive
    /// ("media_hdd": bytes; part_jobs.py deleted.json).
    pub fn deleted_waiting(&self) -> Value {
        let mut found = serde_json::Map::new();
        for entry in self.read("deleted", 4_000_000)["entries"]
            .as_array()
            .into_iter()
            .flatten()
        {
            let place = entry["items"][0]["place"].as_str().unwrap_or("");
            let id = match place {
                "" => continue,
                "ssd" => "data_ssd",
                "media" => "media_hdd",
                extra => extra,
            };
            let before = found.get(id).and_then(Value::as_u64).unwrap_or(0);
            let bytes = entry["bytes"].as_u64().unwrap_or(0);
            found.insert(id.to_string(), json!(before.saturating_add(bytes)));
        }
        Value::Object(found)
    }

    /// How the last job ended (result.json): null before the first. One that is there but
    /// cannot be read (damaged, of another format, or bigger than is read back) is said as
    /// "unreadable" with its path: shown as no result, it would hide how a change ended.
    fn result(&self) -> Value {
        let path = self.state.join(fact("result"));
        match common::json_from(&path, 200_000) {
            Ok(found) if found["format"] == fact("format") => found,
            Err(_) if fs::symlink_metadata(&path).is_err() => Value::Null,
            _ => json!({
                "state": "unreadable",
                "path": path,
                "message": filled(
                    "Your server can't tell how the last change to your drives ended, because its record ({file}) is damaged or too big. Press Scan for drives to see where your files are now.",
                    &[("file", &Technical(path.display()))],
                ),
            }),
        }
    }

    /// /api/status "storage_job": whether a job is at work, how far, and how the last one
    /// ended.
    pub fn job(&self) -> Value {
        let working = self.running() || self.waiting();
        let unfinished = self.unfinished();
        let mut result = self.result();
        if !working && !unfinished && result["state"] == "working" {
            result["state"] = json!("failed");
            result["message"] = json!(STOPPED);
            result["advice"] = Value::Null;
        }
        if let Some(o) = result.as_object_mut() {
            o.remove("format");
        }
        let found = common::json(&self.folder.join(fact("progress")), 100_000);
        let ours = working && found["format"] == fact("format") && found["id"] == result["id"];
        let count = |key: &str| found[key].as_u64();
        let progress = ours.then(|| {
            json!({"bytes_done": count("bytes_done"), "bytes_total": count("bytes_total"),
                "files_done": count("files_done"), "files_total": count("files_total"),
                "percent": found["percent"].as_f64().filter(|p| (0.0..=100.0).contains(p))})
        });
        let said = |key: &str| {
            if ours {
                found[key].clone()
            } else {
                Value::Null
            }
        };
        json!({
            "working": working,
            "job": if working { result["job"].clone() } else { Value::Null },
            "id": if working { result["id"].clone() } else { Value::Null },
            "step": said("step"),
            "step_words": said("step_words"),
            "progress": progress,
            "result": result,
            "unfinished": unfinished,
        })
    }
    /// `storage-state`: the last look and the job.
    pub fn state(&self, cfg: &Value) -> Value {
        let _one = self
            .one
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        let look = self.look();
        json!({"ok": true, "looked_at": look["at"], "look": look, "storage_job": self.job_with(cfg)})
    }
    /// The job as /api/status gives it, with `stuck`.
    pub fn job_with(&self, cfg: &Value) -> Value {
        let mut job = self.job();
        job["stuck"] = self.stuck(cfg);
        job
    }
    /// `stuck`: the job a journal waits with, and the drives it needs (null without one).
    pub fn stuck(&self, cfg: &Value) -> Value {
        if !self.unfinished() {
            return Value::Null;
        }
        let journal = self.read("journal", 1_000_000);
        let table = fs::read_to_string("/proc/self/mountinfo").unwrap_or_default();
        stuck_in(cfg, &journal, &table, Path::new("/dev/disk/by-uuid"))
    }

    /// A job from the page: checked, written for storage_jobs.py, and its service started.
    pub fn start(&self, op: &str, request: &Value) -> Value {
        let asked = match checked(op, request) {
            Ok(asked) => asked,
            Err(why) => return refuse("E42", why),
        };
        let _one = self
            .one
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        // A job at work first: it keeps a journal while it works, which is not a change
        // that did not finish.
        if self.running() || self.waiting() {
            return refuse("E47", fact("busy"));
        }
        // "Try again" and "Finish without that drive" are for the unfinished change only; every other job
        // waits for it, so the unfinished change never locks the page for good.
        let way_on = matches!(asked["job"].as_str(), Some("retry" | "give_up"));
        if self.unfinished() != way_on {
            return refuse("E47", if way_on { NOTHING_WAITS } else { UNFINISHED });
        }
        let Ok(id) = crate::control::random_hex(8) else {
            return refuse("E46", NOT_STARTED);
        };
        let mut asked = asked;
        asked["format"] = json!(fact("format"));
        asked["id"] = json!(id);
        asked["asked_at"] = json!(common::now());
        let written = fs::create_dir_all(&self.folder)
            .and_then(|()| fs::set_permissions(&self.folder, fs::Permissions::from_mode(0o700)))
            .map_err(common::Error::from)
            .and_then(|()| common::atomic_json(&self.folder.join(fact("request")), &asked));
        if written.is_err() {
            return refuse("E46", NOT_STARTED);
        }
        match (self.run)(&["systemctl", "start", "--no-block", fact("unit")]) {
            (0, _) => {
                json!({"ok": true, "id": id, "message": "Working on it. This page shows how it ends."})
            }
            _ => {
                let _ = fs::remove_file(self.folder.join(fact("request")));
                refuse("E46", NOT_STARTED)
            }
        }
    }
}

/// A cut-off job, as the page shows it: the job, its kind, whether it is past its commit
/// point, and the drives it needs, each with why it is away (null when it is there), as
/// storage_jobs.py cut_places and neko_common.drive_away say it.
pub(crate) fn stuck_in(cfg: &Value, journal: &Value, table: &str, by_uuid: &Path) -> Value {
    let undo = &journal["undo"];
    let named = |key: &str| undo[key].as_str().map(str::to_string);
    let needs: Vec<String> = match journal["job"].as_str() {
        Some("delete_old") => named("deleting")
            .and_then(|d| place_holding(cfg, Path::new(&d).parent()?))
            .into_iter()
            .collect(),
        Some("move" | "back") if undo["here_away"] == true => named("to").into_iter().collect(),
        Some("move" | "back" | "move_part") => {
            [named("here"), named("to")].into_iter().flatten().collect()
        }
        // A delete past its commit point needs no drive: its files are set aside.
        Some("delete_part") if journal["committed"] == true => Vec::new(),
        Some("delete_part" | "bring_back" | "delete_now") => entry_places(&undo["entry"]),
        _ => Vec::new(),
    };
    let needs: Vec<Value> = needs
        .iter()
        .map(|place| {
            json!({"place": place, "words": crate::drives::drive_words(place),
                "away": away_in(cfg, place, table, by_uuid)})
        })
        .collect();
    // tried_again: a Try again did not finish it, so Cancel this change is offered even
    // with every drive there (storage_jobs.py give_up, stuck_advice).
    json!({"job": journal["job"], "kind": journal["request"]["kind"],
        "committed": journal["committed"] == true, "needs": needs,
        "tried_again": journal["tried_again"] == true})
}
/// The drives deleted files are on, each once (part_jobs.py places_of).
fn entry_places(entry: &Value) -> Vec<String> {
    let mut found: Vec<String> = Vec::new();
    for item in entry["items"].as_array().into_iter().flatten() {
        if let Some(place) = item["place"].as_str() {
            if !found.iter().any(|known| known == place) {
                found.push(place.to_string());
            }
        }
    }
    found
}
/// Why a drive is away: nothing at its folder, or its device is gone.
const AWAY_MISSING: &str = "missing";
/// Another filesystem is at its folder.
pub(crate) const AWAY_OTHER: &str = "other";
/// Pulled and connected again: Linux still holds the old connection until a restart.
pub(crate) const AWAY_RESTART: &str = "restart";
/// Why the drive `place` is away (one of the AWAY_ words above), None when it is there. A
/// drive pulled while the server runs stays in the mount table, so its device is looked at
/// too (collect.rs dead_mount).
fn away_in(cfg: &Value, place: &str, table: &str, by_uuid: &Path) -> Option<&'static str> {
    let Some(root) = common::drive_folder(cfg, place) else {
        return Some(AWAY_MISSING);
    };
    let key = match place {
        "ssd" => "data_ssd",
        "media" => "media_hdd",
        name => name,
    };
    let Some(uuid) = cfg["storage"][key]["uuid"]
        .as_str()
        .filter(|u| !u.is_empty())
    else {
        // A layout that names no filesystem for it needs its folder.
        return (!root.is_dir()).then_some(AWAY_MISSING);
    };
    let Some(entry) = common::mount_table_entry_in(table, &root, by_uuid) else {
        return Some(AWAY_MISSING);
    };
    if crate::collect::dead_mount(&entry, &Path::exists) {
        let connected_again = by_uuid.join(uuid).exists();
        return Some(if connected_again {
            AWAY_RESTART
        } else {
            AWAY_MISSING
        });
    }
    let now = entry.split(' ').next().unwrap_or("");
    (!now.is_empty() && now != uuid).then_some(AWAY_OTHER)
}
/// The drive whose folder holds `path`, the deepest one.
fn place_holding(cfg: &Value, path: &Path) -> Option<String> {
    let extras = cfg["storage"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(k, _)| k.as_str());
    ["ssd", "media"]
        .into_iter()
        .chain(extras.filter(|k| common::extra_drive(cfg, k)))
        .filter_map(|place| Some((place, common::drive_folder(cfg, place)?)))
        .filter(|(_, root)| path.starts_with(root))
        .max_by_key(|(_, root)| root.components().count())
        .map(|(place, _)| place.to_string())
}

/// One of this page's ops (the web server passes their fields on).
pub fn is_op(op: &str) -> bool {
    op == "app_storage_state" || job_of(op).is_some()
}
/// The ops of this page, as the control service answers them.
pub fn answer(storage: &Storage, op: &str, request: &Value, cfg: &Value) -> Option<Value> {
    if op == "app_storage_state" {
        return Some(storage.state(cfg));
    }
    job_of(op)?;
    Some(storage.start(op, request))
}

/// A kind's name on the page (storage_jobs.py KIND_NAMES says the same).
pub(crate) fn kind_name(kind: &str) -> String {
    match kind {
        "backups" => "Backups",
        "photos" => "Photos",
        "movies" => "Films and shows",
        "music" => "Music",
        "cloud" => "Nextcloud files",
        other => other,
    }
    .to_string()
}

/// /api/status "data_kinds": where each kind of data is (the settings), and from the last
/// look its size, its old copy and the drives it may move to.
pub fn data_kinds(cfg: &Value, look: &Value) -> Vec<Value> {
    listed("kinds")
        .into_iter()
        .map(|kind| {
            let fallback = if kind == "backups" {
                "media"
            } else {
                SHARED["locations"][kind]["default"]
                    .as_str()
                    .unwrap_or("media")
            };
            let place = cfg["locations"][kind]
                .as_str()
                .filter(|p| place(&json!(p)).is_some())
                .unwrap_or(fallback);
            // Every old copy of the kind, the newest first: each has its own row and Delete.
            let mut old: Vec<Value> = look["old_copies"]
                .as_array()
                .into_iter()
                .flatten()
                .filter(|c| c["kind"] == kind)
                .cloned()
                .collect();
            old.sort_by(|a, b| {
                b["at"]
                    .as_f64()
                    .unwrap_or(0.0)
                    .total_cmp(&a["at"].as_f64().unwrap_or(0.0))
            });
            let size = &look["sizes"][kind];
            json!({
                "kind": kind,
                "words": kind_name(kind),
                "place": place,
                "place_words": crate::drives::drive_words(place),
                "bytes": size["bytes"].as_u64(),
                "measured_at": size["at"].as_f64(),
                "old_copies": old,
                "targets": look["targets"][kind].as_array().cloned().unwrap_or_default(),
                // Backed up on the drive it is on (the last look; the backups page's "same drive").
                "same_drive": look["same_drive"].as_array().is_some_and(|k| k.iter().any(|v| v.as_str() == Some(kind))),
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, Ordering};

    /// The collector's settings as setup writes them for a server with photos, music and
    /// Nextcloud's files on the media drive and no third drive (tests/golden, made by
    /// dashboard.collector_settings): each kind is shown where it is.
    #[test]
    fn each_kind_is_where_the_settings_setup_writes_say() {
        let cfg: Value = serde_json::from_str(include_str!(
            "../../tests/golden/media-drive/dashboard-config.json"
        ))
        .unwrap();
        let kinds = data_kinds(&cfg, &json!({}));
        let place = |kind: &str| kinds.iter().find(|k| k["kind"] == kind).unwrap()["place"].clone();
        for kind in ["photos", "music", "cloud"] {
            assert_eq!(place(kind), "media", "{kind}");
        }
        assert_eq!(place("movies"), "media");
    }

    struct Systemd {
        active: AtomicBool,
        asked: Mutex<Vec<String>>,
    }
    fn storage(name: &str) -> (Storage, Arc<Systemd>, PathBuf) {
        let root =
            crate::testkit::temp_dir().join(format!("neko-storage-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("state")).unwrap();
        let systemd = Arc::new(Systemd {
            active: AtomicBool::new(false),
            asked: Mutex::new(Vec::new()),
        });
        let seen = systemd.clone();
        let run: Runner = Arc::new(move |args: &[&str]| {
            seen.asked.lock().unwrap().push(args.join(" "));
            match args.get(1) {
                Some(&"is-active") if seen.active.load(Ordering::SeqCst) => (0, "active\n".into()),
                Some(&"is-active") => (3, "inactive\n".into()),
                _ => (0, String::new()),
            }
        });
        (
            Storage::new(root.join("run"), root.join("state"), run),
            systemd,
            root,
        )
    }
    fn erase() -> Value {
        json!({"disk": "ata-WDC_WD40EFRX_WD-WCC4E1234567", "serial": "WD-WCC4E1234567",
            "size_bytes": 4_000_787_030_016u64, "how": "erase", "confirm": "4 TB 4567", "pin": "123456"})
    }

    /// Each field checked, only the ones the job needs passed on, the PIN never.
    #[test]
    fn every_field_is_checked_and_only_the_needed_ones_go_on() {
        assert_eq!(
            checked("app_drive_use", &erase()).unwrap(),
            json!({"job": "use", "disk": {"by_id": "ata-WDC_WD40EFRX_WD-WCC4E1234567",
                "serial": "WD-WCC4E1234567", "size_bytes": 4_000_787_030_016u64},
                "how": "erase", "confirm": "4 TB 4567"})
        );
        let mut take = erase();
        take["how"] = json!("take_over");
        take.as_object_mut().unwrap().remove("confirm");
        assert!(
            checked("app_drive_use", &take).is_ok(),
            "taking over needs no confirm"
        );
        assert!(!needs_pin("app_drive_use", &take));
        assert!(needs_pin("app_drive_use", &erase()));
        assert!(needs_pin("app_data_delete_old", &json!({})));
        assert!(needs_pin("app_mirror_add", &json!({})));
        // Try again and Finish without that drive: the PIN again, nothing else asked.
        for op in ["app_data_retry", "app_data_give_up"] {
            assert!(needs_pin(op, &json!({})), "{op}");
            let asked = checked(op, &json!({"kind": "photos", "to": "d3", "pin": "1"})).unwrap();
            assert_eq!(
                asked["job"],
                if op.ends_with("retry") {
                    "retry"
                } else {
                    "give_up"
                }
            );
            assert_eq!(asked.as_object().unwrap().len(), 1, "{asked}");
        }
        assert!(!needs_pin("app_data_move", &json!({})));
        for (key, bad) in [
            ("disk", json!("sdc")),
            ("disk", json!("/dev/sdc")),
            ("disk", json!("../sda")),
            ("disk", json!("ata-x/../../sda")),
            ("disk", json!(null)),
            ("serial", json!("")),
            ("serial", json!("a\nb")),
            ("size_bytes", json!(0)),
            ("size_bytes", json!("4000")),
            ("how", json!("format")),
            ("confirm", json!(null)),
        ] {
            let mut wrong = erase();
            wrong[key] = bad.clone();
            assert!(checked("app_drive_use", &wrong).is_err(), "{key}: {bad}");
        }
        // Never /dev/sdX: a request naming only a device is refused.
        assert!(checked("app_drive_use", &json!({"dev": "sdc", "how": "take_over"})).is_err());
        assert_eq!(
            checked(
                "app_data_move",
                &json!({"kind": "photos", "to": "d3", "x": 1})
            )
            .unwrap(),
            json!({"job": "move", "kind": "photos", "to": "d3"})
        );
        // The tick for a move that backs a kind up on its own drive goes on; only true.
        assert_eq!(
            checked(
                "app_data_move",
                &json!({"kind": "photos", "to": "d3", "beside_ok": true})
            )
            .unwrap(),
            json!({"job": "move", "kind": "photos", "to": "d3", "beside_ok": true})
        );
        assert_eq!(
            checked(
                "app_data_move",
                &json!({"kind": "photos", "to": "d3", "beside_ok": "yes"})
            )
            .unwrap(),
            json!({"job": "move", "kind": "photos", "to": "d3"})
        );
        // A move back takes the same tick (it may put a kind beside its backups too).
        let old = "0123456789abcdef";
        assert_eq!(
            checked(
                "app_data_move_back",
                &json!({"kind": "photos", "copy": old, "beside_ok": true})
            )
            .unwrap(),
            json!({"job": "back", "kind": "photos", "copy": old, "beside_ok": true})
        );
        assert_eq!(
            checked(
                "app_data_move_back",
                &json!({"kind": "photos", "copy": old, "beside_ok": 1})
            )
            .unwrap(),
            json!({"job": "back", "kind": "photos", "copy": old})
        );
        for to in ["d2", "d100", "d03", "/mnt/x", "hdd"] {
            assert!(
                checked("app_data_move", &json!({"kind": "photos", "to": to})).is_err(),
                "{to}"
            );
        }
        assert!(checked("app_data_move", &json!({"kind": "tv", "to": "d3"})).is_err());
        assert!(checked("app_drive_release", &json!({"drive": "media"})).is_err());
        assert_eq!(
            checked(
                "app_drive_release",
                &json!({"drive": "d3", "kind": "photos"})
            )
            .unwrap(),
            json!({"job": "release", "drive": "d3"})
        );
        // The tick that an away drive's old copy is then forgotten goes on; only true.
        for (tick, passed) in [(json!(true), true), (json!("yes"), false)] {
            let asked = checked(
                "app_drive_release",
                &json!({"drive": "d3", "old_copy_ok": tick}),
            )
            .unwrap();
            assert_eq!(asked.get("old_copy_ok").is_some(), passed, "{asked}");
        }
        // The tick for erasing a disk a mirror could take goes on with an erase; only true.
        let mut extra = erase();
        extra["extra_ok"] = json!(true);
        assert_eq!(checked("app_drive_use", &extra).unwrap()["extra_ok"], true);
        extra["extra_ok"] = json!(1);
        assert!(checked("app_drive_use", &extra)
            .unwrap()
            .get("extra_ok")
            .is_none());
        // A kernel name of any length is no stable name, nor one of a known kind only.
        for disk in ["sdcdefghijk", "md127abcdef", "ata-"] {
            let mut wrong = erase();
            wrong["disk"] = json!(disk);
            assert!(checked("app_drive_use", &wrong).is_err(), "{disk}");
        }
        let copy = json!({"kind": "music", "copy": "0123456789abcdef", "confirm": "delete music"});
        assert!(checked("app_data_delete_old", &copy).is_ok());
        // The tick that what may be the only copy of a file was saved goes on; only true.
        for (tick, passed) in [(json!(true), true), (json!(1), false)] {
            let mut ticked = copy.clone();
            ticked["saved_ok"] = tick;
            let asked = checked("app_data_delete_old", &ticked).unwrap();
            assert_eq!(asked.get("saved_ok").is_some(), passed, "{asked}");
        }
        assert_eq!(
            checked("app_data_move_back", &copy).unwrap(),
            json!({"job": "back", "kind": "music", "copy": "0123456789abcdef"})
        );
        // An old copy's id is 16 lower-case hex digits, as storage_jobs.py writes it.
        for id in ["0123456789ABCDEF", "0123456789abcdeg", "0123456789abcde/"] {
            let mut wrong = copy.clone();
            wrong["copy"] = json!(id);
            assert!(checked("app_data_move_back", &wrong).is_err(), "{id}");
        }
        let mut short = copy.clone();
        short["copy"] = json!("0123");
        assert!(checked("app_data_move_back", &short).is_err());
        let mirror = |array: &str| {
            let mut m = erase();
            m["array"] = json!(array);
            checked("app_mirror_add", &m)
        };
        assert_eq!(mirror("md-md0").unwrap()["array"], "md-md0");
        assert!(mirror("btrfs-1b2c3d4e-aaaa").is_ok());
        assert!(mirror("md0").is_err() && mirror("md-../x").is_err());
        assert!(checked("app_format", &json!({})).is_err());
    }

    /// Deleted files that wait, added up for each drive; none without the record.
    #[test]
    fn deleted_files_that_wait_are_added_up_by_drive() {
        let (s, _, root) = storage("deleted");
        assert_eq!(s.deleted_waiting(), json!({}));
        let entry = |place: &str, bytes: u64| json!({"bytes": bytes, "items": [{"place": place}, {"place": "ssd"}]});
        common::atomic_json(
            &root.join("state/deleted.json"),
            &json!({"format": "neko-storage-v1",
                "entries": [entry("media", 5), entry("media", 7), entry("d3", 1), {"items": []}]}),
        )
        .unwrap();
        assert_eq!(s.deleted_waiting(), json!({"media_hdd": 12, "d3": 1}));
        let _ = fs::remove_dir_all(&root);
    }

    /// The jobs on one app's files: the files named by the page's own names, never by a path,
    /// and each job given only what it needs.
    #[test]
    fn the_jobs_on_one_apps_files_are_checked_field_by_field() {
        let delete = json!({"kind": "movies", "part": "library", "uuid": "1b2c-3d",
            "confirm": "delete all films and shows", "sure": true, "to": "d3", "pin": "123456"});
        assert_eq!(
            checked("app_part_delete", &delete).unwrap(),
            json!({"job": "delete_part", "kind": "movies", "part": "library", "uuid": "1b2c-3d",
                "confirm": "delete all films and shows", "sure": true})
        );
        for (key, bad) in [
            ("part", json!("../photos")),
            ("part", json!("/mnt/x")),
            ("part", json!("")),
            ("part", json!(null)),
            ("uuid", json!(null)),
            ("uuid", json!("a\nb")),
            ("confirm", json!("")),
            ("kind", json!("tv")),
        ] {
            let mut wrong = delete.clone();
            wrong[key] = bad.clone();
            assert!(checked("app_part_delete", &wrong).is_err(), "{key}: {bad}");
        }
        // A drive without a filesystem in the settings is said so; a tick counts only when true.
        let mut plain = delete.clone();
        plain["uuid"] = json!("");
        plain["sure"] = json!("yes");
        let asked = checked("app_part_delete", &plain).unwrap();
        assert_eq!(asked["uuid"], "");
        assert!(asked.get("sure").is_none(), "{asked}");
        assert_eq!(
            checked(
                "app_part_move",
                &json!({"kind": "movies", "part": "movies-2", "to": "d4", "x": 1})
            )
            .unwrap(),
            json!({"job": "move_part", "kind": "movies", "part": "movies-2", "to": "d4"})
        );
        let copy = "0123456789abcdef";
        assert_eq!(
            checked(
                "app_deleted_back",
                &json!({"kind": "photos", "copy": copy, "confirm": "x"})
            )
            .unwrap(),
            json!({"job": "bring_back", "kind": "photos", "copy": copy})
        );
        assert!(checked("app_deleted_now", &json!({"kind": "photos", "copy": copy})).is_err());
        assert!(checked(
            "app_deleted_back",
            &json!({"kind": "photos", "copy": "../x"})
        )
        .is_err());
        // The PIN is typed again for what deletes; bringing back and moving delete nothing.
        for (op, again) in [
            ("app_part_delete", true),
            ("app_deleted_now", true),
            ("app_deleted_back", false),
            ("app_part_move", false),
        ] {
            assert_eq!(needs_pin(op, &json!({})), again, "{op}");
        }
        // "Erase it and move Photos there": only with an erase, and only a whole answer.
        let mut then = erase();
        then["kind"] = json!("photos");
        assert!(checked("app_drive_use", &then)
            .unwrap()
            .get("then")
            .is_none());
        then["part"] = json!("library");
        assert_eq!(
            checked("app_drive_use", &then).unwrap()["then"],
            json!({"kind": "photos", "part": "library"})
        );
        then["kind"] = json!("everything");
        assert!(checked("app_drive_use", &then).is_err());
    }

    /// The drives a cut-off job on deleted files needs: each once, and none past the commit
    /// point of a delete.
    #[test]
    fn a_cut_off_delete_names_its_drives_until_its_files_are_set_aside() {
        let entry = json!({"items": [{"place": "media"}, {"place": "ssd"}, {"place": "ssd"}]});
        let places = |job: &str, committed: bool| -> Vec<String> {
            let journal = json!({"job": job, "committed": committed, "undo": {"entry": entry}});
            let stuck = stuck_in(&json!({}), &journal, "", Path::new("/nowhere"));
            stuck["needs"]
                .as_array()
                .unwrap()
                .iter()
                .map(|need| need["place"].as_str().unwrap().to_string())
                .collect()
        };
        assert_eq!(places("delete_part", false), ["media", "ssd"]);
        assert!(places("delete_part", true).is_empty());
        assert_eq!(places("delete_now", true), ["media", "ssd"]);
        let journal = json!({"job": "move_part", "undo": {"here": "d3", "to": "d4"}});
        let stuck = stuck_in(&json!({}), &journal, "", Path::new("/nowhere"));
        assert_eq!(stuck["needs"].as_array().unwrap().len(), 2);
    }

    /// A job is written for the root tool and its unit started; one at a time, and none
    /// while a cut-off job's journal waits for the next start.
    #[test]
    fn one_job_at_a_time_and_never_past_an_unfinished_one() {
        let (s, systemd, root) = storage("one");
        let said = s.start("app_data_move", &json!({"kind": "photos", "to": "d3"}));
        assert_eq!(said["ok"], true, "{said}");
        let request = common::json(&root.join("run/request.json"), 10_000);
        assert_eq!(request["format"], "neko-storage-v1");
        assert_eq!(request["job"], "move");
        assert_eq!(request["id"], said["id"]);
        assert!(systemd
            .asked
            .lock()
            .unwrap()
            .contains(&"systemctl start --no-block nekoserver-storage.service".to_string()));
        // The request still waits to be taken: busy.
        let again = s.start("app_storage_look", &json!({}));
        assert_eq!(again["error"], "E47");
        fs::remove_file(root.join("run/request.json")).unwrap();
        systemd.active.store(true, Ordering::SeqCst);
        assert_eq!(s.start("app_storage_look", &json!({}))["error"], "E47");
        systemd.active.store(false, Ordering::SeqCst);
        fs::write(root.join("state/journal.json"), "{}").unwrap();
        let cut = s.start("app_storage_look", &json!({}));
        assert_eq!(cut["error"], "E47");
        let said = cut["message"].as_str().unwrap();
        assert!(
            said.contains("Retry") && said.contains("Finish without that drive"),
            "{said}"
        );
        assert!(s.job()["unfinished"] == true);
        // "Try again" and "Finish without that drive" are the way on past it, never a lock for good.
        assert_eq!(
            checked("app_data_retry", &json!({"x": 1})).unwrap(),
            json!({"job": "retry"})
        );
        assert_eq!(
            checked("app_data_give_up", &json!({})).unwrap(),
            json!({"job": "give_up"})
        );
        assert_eq!(s.start("app_data_retry", &json!({}))["ok"], true);
        fs::remove_file(root.join("run/request.json")).unwrap();
        assert_eq!(s.start("app_data_give_up", &json!({}))["ok"], true);
        fs::remove_file(root.join("run/request.json")).unwrap();
        fs::remove_file(root.join("state/journal.json")).unwrap();
        assert_eq!(
            s.start("app_data_retry", &json!({}))["error"],
            "E47",
            "nothing to try again"
        );
        assert_eq!(s.start("app_storage_look", &json!({}))["ok"], true);
        let _ = fs::remove_dir_all(&root);
    }

    /// A request while a move runs (its journal is written while it works) is told the
    /// page is busy, never that a change did not finish and the server needs a restart.
    #[test]
    fn a_request_during_a_running_move_is_told_busy() {
        let (s, systemd, root) = storage("busy");
        systemd.active.store(true, Ordering::SeqCst);
        fs::write(root.join("state/journal.json"), "{}").unwrap();
        for op in ["app_storage_look", "app_data_retry"] {
            let said = s.start(op, &json!({}));
            assert_eq!(said["error"], "E47", "{op}");
            assert_eq!(said["message"], fact("busy"), "{op}");
        }
        let _ = fs::remove_dir_all(&root);
    }

    /// The stuck job as /api/status gives it: the drives it needs, and which is
    /// away and why (nothing mounted there, another filesystem there, or there).
    #[test]
    fn a_stuck_job_names_the_drives_it_needs_and_the_one_that_is_away() {
        let root = crate::testkit::temp_dir().join(format!("neko-stuck-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let by_uuid = root.join("by-uuid");
        fs::create_dir_all(&by_uuid).unwrap();
        let (one, two) = (root.join("sdx1"), root.join("sdy1"));
        fs::write(&one, b"").unwrap();
        fs::write(&two, b"").unwrap();
        std::os::unix::fs::symlink(&one, by_uuid.join("aaaa")).unwrap();
        std::os::unix::fs::symlink(&two, by_uuid.join("bbbb")).unwrap();
        let cfg = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"media_hdd": {"uuid": "aaaa"}, "d3": {"uuid": "cccc"}, "d4": {"uuid": "dddd"}}});
        let (one, two) = (one.display(), two.display());
        // The media drive there; d3 holds another disk; d4 is not mounted.
        let table = format!(
            "36 30 8:1 / /mnt/nekoserver-media rw - ext4 {one} rw\n\
             37 30 8:2 / /mnt/nekoserver-drives/d3 rw - ext4 {two} rw\n"
        );
        let journal = json!({"job": "move", "committed": true, "request": {"kind": "photos"},
            "undo": {"here": "media", "to": "d3"}});
        let stuck = stuck_in(&cfg, &journal, &table, &by_uuid);
        assert_eq!(
            stuck,
            json!({"job": "move", "kind": "photos", "committed": true, "needs": [
                {"place": "media", "words": "Media drive", "away": null},
                {"place": "d3", "words": "Extra drive d3", "away": "other"}], "tried_again": false})
        );
        let tried = json!({"job": "move", "tried_again": true, "undo": {}});
        assert_eq!(
            stuck_in(&cfg, &tried, &table, &by_uuid)["tried_again"],
            true
        );
        // Leaving a lost drive: only the one it went to.
        let left = json!({"job": "back", "undo": {"here": "d4", "to": "media", "here_away": true}});
        assert_eq!(
            stuck_in(&cfg, &left, &table, &by_uuid)["needs"]
                .as_array()
                .unwrap()
                .len(),
            1
        );
        // A delete: the drive that holds the old copy, the deepest.
        let delete = json!({"job": "delete_old", "committed": true,
            "undo": {"deleting": "/mnt/nekoserver-drives/d4/nekoserver-deleting-x"}});
        let needs = &stuck_in(&cfg, &delete, &table, &by_uuid)["needs"];
        assert_eq!(
            needs,
            &json!([{"place": "d4", "words": "Extra drive d4", "away": "missing"}])
        );
        // Another job, or a journal that can't be read: nothing named.
        assert_eq!(
            stuck_in(&cfg, &Value::Null, "", &by_uuid)["needs"],
            json!([])
        );
        let (s, _, state) = storage("stuck");
        assert_eq!(s.stuck(&cfg), Value::Null, "no journal, nothing stuck");
        fs::write(state.join("state/journal.json"), "{}").unwrap();
        assert_eq!(s.job_with(&cfg)["stuck"]["needs"], json!([]));
        let _ = fs::remove_dir_all(&state);
        let _ = fs::remove_dir_all(&root);
    }

    /// A drive pulled while the server runs stays in the mount table, on a device that is
    /// gone: it is not connected. Plugged in again, it gets a new device name, and the old
    /// mount stays dead until a restart.
    #[test]
    fn a_drive_pulled_during_a_move_is_not_called_connected() {
        let root = crate::testkit::temp_dir().join(format!("neko-pulled-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let by_uuid = root.join("by-uuid");
        fs::create_dir_all(&by_uuid).unwrap();
        let cfg = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"d3": {"uuid": "cccc"}}});
        let on = |device: &str| {
            format!("37 30 253:49 / /mnt/nekoserver-drives/d3 rw - ext4 {device} rw\n")
        };
        let pulled = on("/dev/neko-test-pulled1");
        assert_eq!(
            away_in(&cfg, "d3", &pulled, &by_uuid),
            Some(AWAY_MISSING),
            "pulled"
        );
        let device = root.join("vde1");
        fs::write(&device, b"").unwrap();
        std::os::unix::fs::symlink(&device, by_uuid.join("cccc")).unwrap();
        assert_eq!(
            away_in(&cfg, "d3", &pulled, &by_uuid),
            Some(AWAY_RESTART),
            "connected again, the old mount still there"
        );
        let mounted = on(&device.to_string_lossy());
        assert_eq!(
            away_in(&cfg, "d3", &mounted, &by_uuid),
            None,
            "after the restart"
        );
        let _ = fs::remove_dir_all(&root);
    }

    /// storage-state: null before the first look; a result left "working" by a run that
    /// ended is said as stopped; progress only for the job at work.
    #[test]
    fn the_state_says_how_the_last_job_ended() {
        let (s, systemd, root) = storage("state");
        let state = s.state(&json!({}));
        assert_eq!(state["looked_at"], Value::Null);
        assert_eq!(state["storage_job"]["working"], false);
        assert_eq!(state["storage_job"]["result"], Value::Null);
        common::atomic_json(
            &root.join("state/look.json"),
            &json!({"format": "neko-storage-v1", "at": 5.0, "disks": []}),
        )
        .unwrap();
        common::atomic_json(&root.join("state/result.json"),
            &json!({"format": "neko-storage-v1", "id": "aa", "job": "move", "state": "working", "message": "m"})).unwrap();
        fs::create_dir_all(root.join("run")).unwrap();
        common::atomic_json(&root.join("run/progress.json"),
            &json!({"format": "neko-storage-v1", "id": "aa", "step": "copy", "step_words": "Copying your photos",
                "bytes_done": 5, "bytes_total": 10, "files_done": 1, "files_total": 2, "percent": 50.0})).unwrap();
        let state = s.state(&json!({}));
        assert_eq!(state["looked_at"], 5.0);
        assert!(state["look"].get("format").is_none());
        let job = &state["storage_job"];
        assert_eq!(job["result"]["state"], "failed");
        assert_eq!(job["progress"], Value::Null, "nothing at work");
        systemd.active.store(true, Ordering::SeqCst);
        let job = s.job();
        assert_eq!(job["working"], true);
        assert_eq!(job["job"], "move");
        assert_eq!(job["result"]["state"], "working");
        assert_eq!(job["step_words"], "Copying your photos");
        assert_eq!(job["progress"]["bytes_done"], 5);
        assert_eq!(job["progress"]["percent"], 50.0);
        // common::probe's answer when systemctl did not answer in time.
        let late = Storage::new(
            root.join("run"),
            root.join("state"),
            Arc::new(|_: &[&str]| (-1, String::new())),
        );
        assert_eq!(late.job()["result"]["state"], "working");
        let _ = fs::remove_dir_all(&root);
    }

    /// A result too big to read, or damaged, is said as such, with where it is: never as
    /// no result at all, which would hide how the last change ended.
    #[test]
    fn a_result_that_cannot_be_read_is_said() {
        let (s, _, root) = storage("unreadable");
        let path = root.join("state/result.json");
        let left = vec!["/mnt/nekoserver-drives/d3/a-long-path-left-behind"; 8000];
        common::atomic_json(
            &path,
            &json!({"format": "neko-storage-v1", "id": "aa", "job": "move", "state": "problem", "left": left}),
        )
        .unwrap();
        for _ in 0..2 {
            let result = &s.job()["result"];
            assert_eq!(result["state"], "unreadable", "{result}");
            let message = result["message"].as_str().unwrap();
            assert!(message.contains(&*path.to_string_lossy()), "{message}");
            fs::write(&path, b"{\"format\": \"neko-storage-v1\", \"state\": ").unwrap();
        }
        fs::remove_file(&path).unwrap();
        assert_eq!(s.job()["result"], Value::Null, "no result yet");
        let _ = fs::remove_dir_all(&root);
    }

    /// data_kinds: the place from the settings (backups on the media drive unless moved),
    /// the rest from the last look.
    #[test]
    fn each_kind_says_where_it_is() {
        let cfg = json!({"locations": {"photos": "d3", "music": "nowhere"}});
        let look = json!({"sizes": {"photos": {"bytes": 7, "at": 2.0}},
            "old_copies": [{"kind": "photos", "copy": "a", "at": 1.0}, {"kind": "photos", "copy": "b", "at": 3.0}],
            "targets": {"photos": [{"to": "media", "ok": true}]}});
        let rows = data_kinds(&cfg, &look);
        let row = |k: &str| rows.iter().find(|r| r["kind"] == k).unwrap().clone();
        assert_eq!(rows.len(), 5);
        assert_eq!(row("photos")["place"], "d3");
        assert_eq!(row("photos")["place_words"], "Extra drive d3");
        assert_eq!(row("photos")["bytes"], 7);
        let photos = row("photos");
        let copies: Vec<&Value> = photos["old_copies"].as_array().unwrap().iter().collect();
        assert_eq!(
            copies
                .iter()
                .map(|c| c["copy"].as_str().unwrap())
                .collect::<Vec<_>>(),
            ["b", "a"],
            "every old copy of a kind is listed, the newest first"
        );
        assert_eq!(row("movies")["old_copies"], json!([]));
        assert_eq!(row("photos")["targets"][0]["to"], "media");
        assert_eq!(
            row("music")["place"],
            "ssd",
            "a wrong setting reads as the default"
        );
        assert_eq!(row("movies")["words"], "Films and shows");
        assert_eq!(row("backups")["place"], "media");
        assert_eq!(row("backups")["place_words"], "Media drive");
        assert_eq!(row("cloud")["bytes"], Value::Null);
        assert_eq!(row("cloud")["targets"], json!([]));
        assert_eq!(row("photos")["same_drive"], false);
        let look = json!({"same_drive": ["photos"]});
        let rows = data_kinds(&cfg, &look);
        let same = |k: &str| rows.iter().find(|r| r["kind"] == k).unwrap()["same_drive"].clone();
        assert_eq!(
            same("photos"),
            true,
            "the look says the photos are backed up on their own drive"
        );
        assert_eq!(same("music"), false);
    }
}
