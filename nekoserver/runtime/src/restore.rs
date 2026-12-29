//! The Restore page, on the control service's side (control.rs; the PIN is already checked
//! when these are called). Names, paths and words are shared.json's "restore_page", which
//! restore_page.py reads too.
//!
//! As the Drives page (storage.rs): the page never reads a backup itself. A request is
//! checked field by field, written as request.json in this service's own folder, and
//! nekoserver-restore.service started, which runs restore_page.py as root: the recovery
//! menu's own code. One job at a time; each answers in a file of its own, which `state`
//! hands to the page. The answers and a request can hold the names of the person's files,
//! and a request the backup password: nothing of them is ever printed or put in /api/status.
use crate::common::{self, SHARED};
use crate::control::refuse;
use crate::media_folders::Runner;
use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    thread,
    time::Duration,
};

fn facts() -> &'static Value {
    &SHARED["restore_page"]
}
fn fact(key: &str) -> &'static str {
    facts()[key].as_str().unwrap_or("")
}
fn listed(key: &str, value: &str) -> bool {
    facts()[key]
        .as_array()
        .is_some_and(|all| all.iter().any(|v| v == value))
}

/// The page's two requests: what is there now, and one job.
pub const STATE: &str = "app_restore_state";
pub const START: &str = "app_restore_start";
/// The fields a job takes (the web server passes them on); each is checked below.
pub const FIELDS: [&str; 9] = [
    "job", "what", "who", "backup", "path", "folder", "find", "plan", "password",
];
/// The job that writes on the drives; the others only look.
const RESTORE: &str = "restore";
/// The answers of the jobs that look, in the service's folder under /run.
const ANSWERS: [&str; 3] = ["found", "names", "plan"];

/// A request younger than this whose service has not started yet is still on its way; an
/// older one was never taken, and is deleted.
const ON_ITS_WAY: Duration = Duration::from_secs(60);
const ANSWER_LIMIT: usize = 2_000_000;
/// Linux's longest path, and its longest name.
const LONGEST_PATH: usize = 4096;
const LONGEST_NAME: usize = 255;
const LONGEST_PASSWORD: usize = 1024;

const NOT_STARTED: &str = "The Restore page couldn't start this, so nothing was restored. Try again. If it keeps failing, restart your server.";
const NOT_SUPPORTED: &str = "This request is not supported. Reload the page and try again.";
const ASK_BACKUP: &str = "Choose a backup, then try again.";

/// A text field of at most `most` bytes; left out, it is empty.
fn text(value: &Value, most: usize) -> Option<&str> {
    if value.is_null() {
        return Some("");
    }
    value
        .as_str()
        .filter(|v| v.len() <= most && !v.contains('\0'))
}
/// A backup's id as the look gave it: where it is, ":" and its name; never a path.
fn backup_id(value: &Value) -> Option<&str> {
    value.as_str().filter(|v| {
        (1..=LONGEST_NAME).contains(&v.len())
            && v.contains(':')
            && v.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._:-".contains(&b))
    })
}
fn job_id(value: &Value) -> Option<&str> {
    value
        .as_str()
        .filter(|v| v.len() == 16 && v.bytes().all(|b| b.is_ascii_hexdigit()))
}

/// The request as restore_page.py takes it: only the fields its job needs, each one checked;
/// Err(why) in the person's words. What it names is then looked up in the backups.
pub fn checked(request: &Value) -> std::result::Result<Value, &'static str> {
    let job = request["job"]
        .as_str()
        .filter(|job| listed("jobs", job))
        .ok_or(NOT_SUPPORTED)?;
    let mut asked = json!({"job": job});
    match job {
        "look" => {}
        RESTORE => {
            asked["plan"] = json!(job_id(&request["plan"]).ok_or(NOT_SUPPORTED)?);
            asked["password"] =
                json!(text(&request["password"], LONGEST_PASSWORD).ok_or(NOT_SUPPORTED)?);
        }
        _ => {
            let what = request["what"]
                .as_str()
                .filter(|what| listed("kinds", what))
                .ok_or("Choose what to restore, then try again.")?;
            asked["what"] = json!(what);
            asked["backup"] = json!(backup_id(&request["backup"]).ok_or(ASK_BACKUP)?);
            for (key, most) in [
                ("who", LONGEST_NAME),
                ("path", LONGEST_PATH),
                ("folder", LONGEST_PATH),
                ("find", LONGEST_NAME),
            ] {
                asked[key] = json!(text(&request[key], most).ok_or(NOT_SUPPORTED)?);
            }
        }
    }
    Ok(asked)
}
/// Whether this request would write on the drives, and so waits for every other task.
pub fn writes(request: &Value) -> bool {
    request["job"] == RESTORE
}

/// The page's folder under /run and its folder on the system drive, and how it starts the
/// service. One lock: two presses at once never both start a job.
pub struct Restores {
    folder: PathBuf,
    state: PathBuf,
    run: Runner,
    one: Mutex<()>,
}
impl Default for Restores {
    fn default() -> Self {
        Restores::new(
            PathBuf::from(fact("folder")),
            PathBuf::from(fact("state")),
            Arc::new(|a| common::probe(a, 30)),
        )
    }
}
impl Restores {
    pub fn new(folder: PathBuf, state: PathBuf, run: Runner) -> Self {
        Restores {
            folder,
            state,
            run,
            one: Mutex::new(()),
        }
    }
    fn request(&self) -> PathBuf {
        self.folder.join(fact("request"))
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
        fs::symlink_metadata(self.request())
            .ok()
            .and_then(|m| m.modified().ok())
            .is_some_and(|t| t.elapsed().unwrap_or_default() < ON_ITS_WAY)
    }
    fn answer(&self, folder: &Path, name: &str) -> Value {
        let mut found = common::json(&folder.join(fact(name)), ANSWER_LIMIT);
        if found["format"] != fact("format") {
            return Value::Null;
        }
        if let Some(o) = found.as_object_mut() {
            o.remove("format");
        }
        found
    }
    /// What the page shows: whether a job is at work, the last answers, and how the last
    /// restore ended. One left "working" by a run that ended (a restart, a power cut) is
    /// said in the words that run wrote for this before it began.
    pub fn state(&self) -> Value {
        let _one = self
            .one
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        let working = self.running() || self.waiting();
        let mut result = self.answer(&self.state, "result");
        let restoring = working && result["state"] == "working";
        if !working && result["state"] == "working" {
            result["state"] = json!("failed");
            result["message"] = result["cut_off"].take();
        }
        let progress = if restoring {
            self.answer(&self.folder, "progress")
        } else {
            Value::Null
        };
        let mut said = json!({"ok": true, "working": working, "restoring": restoring,
            "progress": progress, "result": result});
        for name in ANSWERS {
            said[name] = self.answer(&self.folder, name);
        }
        said
    }

    /// A job from the page: checked, written for restore_page.py, and its service started.
    pub fn start(&self, request: &Value) -> Value {
        let mut asked = match checked(request) {
            Ok(asked) => asked,
            Err(why) => return refuse("E42", why),
        };
        let _one = self
            .one
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if self.running() || self.waiting() {
            return refuse("E47", fact("busy"));
        }
        let Ok(id) = crate::control::random_hex(8) else {
            return refuse("E46", NOT_STARTED);
        };
        asked["id"] = json!(id);
        // The folder is root's and closed (0700); the request is root's file (0600).
        let written = fs::create_dir_all(&self.folder)
            .and_then(|()| fs::set_permissions(&self.folder, fs::Permissions::from_mode(0o700)))
            .map_err(common::Error::from)
            .and_then(|()| common::atomic_json(&self.request(), &asked));
        if written.is_err() {
            return refuse("E46", NOT_STARTED);
        }
        if (self.run)(&["systemctl", "start", "--no-block", fact("unit")]).0 != 0 {
            let _ = fs::remove_file(self.request());
            return refuse("E46", NOT_STARTED);
        }
        let (path, of) = (self.request(), id.clone());
        thread::spawn(move || {
            thread::sleep(ON_ITS_WAY);
            forget(&path, &of);
        });
        json!({"ok": true, "id": id})
    }
}
/// The request `id` deleted, when it is still there: its service never started (a drive it
/// needs is away, say), and the backup password in it must not stay. A newer one is left.
fn forget(path: &Path, id: &str) {
    if common::json(path, ANSWER_LIMIT)["id"] == id {
        let _ = fs::remove_file(path);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, Ordering};

    struct Systemd {
        active: AtomicBool,
        starts: AtomicBool,
        asked: Mutex<Vec<String>>,
    }
    fn restores(name: &str) -> (Restores, Arc<Systemd>, PathBuf) {
        let root =
            crate::testkit::temp_dir().join(format!("neko-restore-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("state")).unwrap();
        let systemd = Arc::new(Systemd {
            active: AtomicBool::new(false),
            starts: AtomicBool::new(true),
            asked: Mutex::new(Vec::new()),
        });
        let seen = systemd.clone();
        let run: Runner = Arc::new(move |args: &[&str]| {
            seen.asked.lock().unwrap().push(args.join(" "));
            match args.get(1) {
                Some(&"is-active") if seen.active.load(Ordering::SeqCst) => {
                    (0, "activating\n".into())
                }
                Some(&"is-active") => (3, "inactive\n".into()),
                _ if seen.starts.load(Ordering::SeqCst) => (0, String::new()),
                _ => (1, "failed".into()),
            }
        });
        let made = Restores::new(root.join("run"), root.join("state"), run);
        (made, systemd, root)
    }

    /// Each field checked, only the ones the job needs passed on.
    #[test]
    fn every_field_is_checked_and_only_the_needed_ones_go_on() {
        assert_eq!(
            checked(&json!({"job": "look", "what": "photos", "pin": "123456"})).unwrap(),
            json!({"job": "look"})
        );
        let check = json!({"job": "check", "what": "cloud", "who": "amy",
            "backup": "usb:20261101T030000Z.json.gz", "path": "files/Taxes 2026.pdf"});
        assert_eq!(
            checked(&check).unwrap(),
            json!({"job": "check", "what": "cloud", "who": "amy",
                "backup": "usb:20261101T030000Z.json.gz", "path": "files/Taxes 2026.pdf",
                "folder": "", "find": ""})
        );
        for (key, bad) in [
            ("job", json!("delete")),
            ("job", json!(null)),
            ("what", json!("films")),
            ("backup", json!("")),
            ("backup", json!(null)),
            ("backup", json!("usb")),
            ("backup", json!("hdd:../../etc")),
            ("backup", json!("hdd:a b")),
            ("who", json!(7)),
            ("path", json!("a\0b")),
            ("path", json!("x".repeat(LONGEST_PATH + 1))),
            ("find", json!(["x"])),
        ] {
            let mut wrong = check.clone();
            wrong[key] = bad.clone();
            assert!(checked(&wrong).is_err(), "{key}: {bad}");
        }
        let restore = json!({"job": "restore", "plan": "0123456789abcdef", "password": "pa ss",
            "what": "photos"});
        assert_eq!(
            checked(&restore).unwrap(),
            json!({"job": "restore", "plan": "0123456789abcdef", "password": "pa ss"})
        );
        for plan in [json!(null), json!("0123"), json!("../../plan.json.x")] {
            let mut wrong = restore.clone();
            wrong["plan"] = plan.clone();
            assert!(checked(&wrong).is_err(), "{plan}");
        }
        assert!(writes(&restore) && !writes(&check));
    }

    /// A job is written for the root tool and its unit started; one at a time.
    #[test]
    fn one_job_at_a_time() {
        let (r, systemd, root) = restores("one");
        let said = r.start(&json!({"job": "look"}));
        assert_eq!(said["ok"], true, "{said}");
        let request = root.join("run/request.json");
        assert_eq!(common::json(&request, 10_000)["id"], said["id"]);
        let mode = fs::metadata(&request).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600);
        assert!(systemd
            .asked
            .lock()
            .unwrap()
            .contains(&"systemctl start --no-block nekoserver-restore.service".to_string()));
        // The request still waits to be taken: busy.
        assert_eq!(r.start(&json!({"job": "look"}))["error"], "E47");
        assert_eq!(r.state()["working"], true);
        fs::remove_file(&request).unwrap();
        systemd.active.store(true, Ordering::SeqCst);
        assert_eq!(r.start(&json!({"job": "look"}))["error"], "E47");
        systemd.active.store(false, Ordering::SeqCst);
        assert_eq!(r.start(&json!({"job": "look"}))["ok"], true);
        let _ = fs::remove_dir_all(&root);
    }

    /// The backup password never stays: not when the service cannot start, and not when it
    /// never took the request.
    #[test]
    fn a_request_that_is_never_taken_is_deleted() {
        let (r, systemd, root) = restores("password");
        let restore = json!({"job": "restore", "plan": "0123456789abcdef", "password": "secret"});
        systemd.starts.store(false, Ordering::SeqCst);
        assert_eq!(r.start(&restore)["error"], "E46");
        let request = root.join("run/request.json");
        assert!(!request.exists());
        systemd.starts.store(true, Ordering::SeqCst);
        let id = r.start(&restore)["id"].as_str().unwrap().to_string();
        forget(&request, "another");
        assert!(request.exists(), "a newer request is left");
        forget(&request, &id);
        assert!(!request.exists());
        assert!(!r.state().to_string().contains("secret"));
        let _ = fs::remove_dir_all(&root);
    }

    /// The answers go to the page as the tool wrote them; a restore cut off by a restart is
    /// said as failed, in the words it wrote before it began.
    #[test]
    fn a_restore_cut_off_is_said() {
        let (r, systemd, root) = restores("cut");
        let empty = r.state();
        assert_eq!(empty["working"], false);
        assert!(
            empty["found"].is_null() && empty["result"].is_null(),
            "{empty}"
        );
        fs::create_dir_all(root.join("run")).unwrap();
        let write = |path: &str, value: Value| {
            fs::write(root.join(path), value.to_string()).unwrap();
        };
        write(
            "state/result.json",
            json!({"format": "neko-restore-page-v1", "state": "working", "message": "",
                "cut_off": "It stopped half way."}),
        );
        write(
            "run/progress.json",
            json!({"format": "neko-restore-page-v1", "files_done": 3}),
        );
        write("run/found.json", json!({"format": "another", "kinds": []}));
        systemd.active.store(true, Ordering::SeqCst);
        let at_work = r.state();
        assert_eq!(at_work["restoring"], true);
        assert_eq!(at_work["progress"]["files_done"], 3);
        assert!(at_work["found"].is_null(), "another format is not shown");
        systemd.active.store(false, Ordering::SeqCst);
        let cut = r.state();
        assert_eq!(cut["restoring"], false);
        assert_eq!(cut["result"]["state"], "failed");
        assert_eq!(cut["result"]["message"], "It stopped half way.");
        assert!(cut["progress"].is_null());
        let _ = fs::remove_dir_all(&root);
    }
}
