//! App controls on the dashboard: restart a server app, close a desktop app.
//!
//! Runs inside the root control service (control.rs), which checks the PIN first.
//! Only these two actions exist, and each checks for itself what it may touch:
//!
//! - **Restart a server app**: only the NekoServer apps chosen in setup, as a whole.
//!   Its database and cache (`database`, `redis`) keep running; the rest of the app
//!   is stopped together and started again in order (Immich's server and machine
//!   learning; Nextcloud and its cron). It waits for the shared lock that backups
//!   and the monthly update hold, so it is refused while one of them runs, and while
//!   an interrupted job still waits to be finished. It counts as done only once Docker
//!   reports the app running (healthy, where the app has a health check) and the app
//!   answers on its web address.
//! - **Close a desktop app**: only an app someone started in a desktop session
//!   (systemd's app.slice, see live::desktop_of), never the desktop itself, a system
//!   service, a backup or an app container. Close asks every process of the app to
//!   quit (SIGTERM, as logging out does); Force close stops them at once (SIGKILL).
//!
//! Actions run in the background; the page follows them through the control status.
use crate::{
    app_snapshot, backup,
    collect::{self, APPS},
    common::{self, Error, Result},
    control::refuse,
    host_snapshot,
    live::{self, PROTECTED_SERVICES},
    maintenance, media,
    words::{filled, listed, Given, How},
};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs,
    os::fd::{FromRawFd, OwnedFd},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    thread,
    time::{Duration, Instant},
};

/// Written by `recover.py snapshot` while Immich is stopped (recovery_tools.py).
static IMMICH_SNAPSHOT_RESUME: std::sync::LazyLock<&str> =
    std::sync::LazyLock::new(|| crate::common::journal("immich_snapshot"));
/// Finished actions are shown for this long, then forgotten.
const KEEP_FINISHED: f64 = 600.0;
/// How long a restarted app may take to run and answer again.
const START_LIMIT: Duration = Duration::from_secs(240);
/// Each Docker call of a restart may take this long (stopping gives the app 60 s to quit).
const STOP_SECS: u64 = 120;
const START_SECS: u64 = 120;
/// The most parts any app restarts (Immich and Nextcloud have two; see restart_plan).
const MOST_PARTS: u64 = 2;
/// The longest an app restart can take until all its parts run again: finding them
/// (30 s), then stopping and starting each. The control service waits this long for one
/// to finish before it stops; its unit allows more (CONTROL_STOP_SECONDS in
/// modules/dashboard.py, checked by tests/test_dashboard.py).
pub const LONGEST_CHANGE_SECS: u64 = 30 + MOST_PARTS * (STOP_SECS + START_SECS);
/// What an unfinished restart had stopped (`restarting-<app>.json` in the control
/// service's settings folder, which outlives the service and a restart of the computer):
/// started again once nothing else may be starting or stopping apps (see
/// finish_restarts_when_free), should a restart ever be cut off part-way.
pub const RESTART_RECORDS: &str = "/etc/nekoserver-control";
/// How long Close waits for an app to quit, and Force close for Linux to end it.
const CLOSE_WAIT: Duration = Duration::from_secs(10);
const FORCE_WAIT: Duration = Duration::from_secs(5);

/// The running and recently finished actions, by target ("app:immich",
/// "desktop:<cgroup path>"). One action per target at a time.
#[derive(Default)]
pub struct Actions(Mutex<BTreeMap<String, Value>>);
impl Actions {
    fn entries(&self) -> std::sync::MutexGuard<'_, BTreeMap<String, Value>> {
        self.0
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    /// Record a new action; false while one for the same target still runs (or, with
    /// `alone`, while any action of the same kind does: one app restarts at a time).
    fn begin(&self, key: &str, value: Value, alone: bool) -> bool {
        let mut map = self.entries();
        let kind = value["kind"].clone();
        if map
            .iter()
            .any(|(k, v)| v["state"] == "running" && (k == key || (alone && v["kind"] == kind)))
        {
            return false;
        }
        map.insert(key.to_string(), value);
        true
    }
    fn forget(&self, key: &str) {
        self.entries().remove(key);
    }
    fn update(&self, key: &str, fields: Value) {
        if let (Some(entry), Some(fields)) = (self.entries().get_mut(key), fields.as_object()) {
            for (k, v) in fields {
                entry[k] = v.clone();
            }
            entry["at"] = json!(common::now());
        }
    }
    /// Whether a restart is still stopping or starting parts (not just waiting for the
    /// app to answer): stopping the service then would leave the app half stopped.
    pub fn changing_apps(&self) -> bool {
        self.entries()
            .values()
            .any(|v| v["kind"] == "app" && v["state"] == "running" && v["phase"] != "checking")
    }
    /// What the page shows: running actions, and finished ones for 10 minutes.
    pub fn list(&self) -> Value {
        let now = common::now();
        let mut map = self.entries();
        map.retain(|_, v| {
            v["state"] == "running" || now - v["at"].as_f64().unwrap_or(0.0) < KEEP_FINISHED
        });
        json!(map.values().cloned().collect::<Vec<_>>())
    }
}
fn started(key: &str) -> Value {
    json!({"ok": true, "key": key})
}

/* ---------- server apps ---------- */

/// The parts of an app that are restarted, in the order they start (they stop in
/// the reverse order). The first is the app itself and must exist; the others are
/// optional (Immich's machine learning can be left out; Nextcloud's cron too). The
/// database and cache are never among them.
pub fn restart_plan(app: &str) -> Vec<&'static str> {
    match app {
        "immich" => vec!["immich-server", "immich-machine-learning"],
        "nextcloud" => vec!["nextcloud", "cron"],
        _ => APPS
            .iter()
            .find(|a| a.0 == app)
            .map(|a| vec![a.0])
            .unwrap_or_default(),
    }
}
/// The apps chosen in setup, from the dashboard's settings.
pub fn installed(cfg: &Value) -> Vec<&'static str> {
    APPS.iter()
        .map(|a| a.0)
        .filter(|app| match *app {
            "immich" => common::immich_wanted(cfg),
            "nextcloud" => cfg["nextcloud"]["enabled"] == true,
            _ => common::media_services(cfg).contains(app),
        })
        .collect()
}
pub(crate) fn app_name(app: &str) -> &'static str {
    APPS.iter().find(|a| a.0 == app).map_or("The app", |a| a.1)
}

/// A backup, snapshot or update at work, or cut off and still to be finished: until it is
/// over, it may start or stop these same apps. Each job writes its journal as it runs, so
/// the words never call it interrupted; they say what finishes it.
pub fn unfinished_job(journals: &[&Path]) -> Option<String> {
    const ON_ITS_OWN: &str = "NekoServer finishes it on its own.";
    const WHAT: [(&str, &str); 7] = [
        (APP_UPDATE, "NekoServer finishes it, or undoes it if it failed, on its own, and tries again every hour until that is done. The Updates page shows how it went."),
        ("An app backup is still running, or stopped half way.", ON_ITS_OWN),
        ("The server settings backup is still running, or stopped half way.", ON_ITS_OWN),
        ("The weekly USB copy is still running, or stopped half way.", ON_ITS_OWN),
        ("A NekoServer upgrade is still running, or stopped half way.", "The NekoServer upgrade section of the Updates page shows its progress, and what to do if it couldn't finish."),
        ("A move of the apps drive or the media drive to a new drive (started in a terminal) is still running, or stopped half way.", "If it stopped half way, finish it with this command in the NekoServer folder: sudo python3 migrate.py resume"),
        ("A change on the Drives page is still running, or stopped half way.", "The Drives page shows its progress. If it stopped half way, press Retry there. For a drive that is lost for good, press Finish without that drive."),
    ];
    // A shorter list holds the last of these journals, so each keeps its own words.
    let first = WHAT.len() - journals.len();
    // A drive move with a note of the Drives page beside its own was started there
    // (mirror_copy.py), and is finished there, not in a terminal.
    let from_the_page = journals.last().is_some_and(|drives| drives.exists());
    let move_at = journals.len().wrapping_sub(2);
    let (at, (path, (job, how))) = journals
        .iter()
        .zip(&WHAT[first..])
        .enumerate()
        .find(|(at, (p, _))| p.exists() && !(from_the_page && *at == move_at))?;
    // An app update (the first journal) names the apps it stopped and snapshotted
    // ("models"); the monthly check (its journal's kind "audit") changes no version, so it
    // is said as itself.
    let job = if first + at == 0 {
        let journal = common::json(path, 2_000_000);
        let apps: Vec<&str> = journal["models"]
            .as_object()
            .into_iter()
            .flat_map(|m| m.keys())
            .map(|app| app_name(app))
            .collect();
        let audit = journal["kind"] == "audit";
        let sentence = match (audit, apps.is_empty()) {
            (true, true) => MONTHLY_CHECK,
            (true, false) => MONTHLY_CHECK_OF,
            (false, true) => APP_UPDATE,
            (false, false) => APP_UPDATE_OF,
        };
        let job = filled(sentence, &[("apps", &listed(&apps, How::And))]);
        if audit {
            return Some(filled(
                "{job} {how}",
                &[("job", &job), ("how", &ON_ITS_OWN)],
            ));
        }
        job
    } else {
        job.to_string()
    };
    Some(filled("{job} {how}", &[("job", &job), ("how", how)]))
}
/// An app update at work or left unfinished, as `unfinished_job` says it: with the apps it
/// names, or without.
const APP_UPDATE: &str = "An app update (the update night, Update now or the monthly check) is still running, or stopped half way.";
const APP_UPDATE_OF: &str = "An app update of {apps} (the update night, Update now or the monthly check) is still running, or stopped half way.";
const MONTHLY_CHECK: &str = "The monthly check is still running, or stopped half way.";
const MONTHLY_CHECK_OF: &str = "The monthly check of {apps} is still running, or stopped half way.";
/// A kind of change that may have to wait for another job (see `waits_for`).
#[derive(Clone, Copy)]
pub enum Change<'a> {
    /// Stops and starts apps: Restart (of the app it names), Update now, Add, Upgrade,
    /// Check for updates, Run now.
    Apps(Option<&'a str>),
    /// Writes into the apps' own settings while they run: the TMDB key, the download
    /// sources, the VPN switch, a Media folders change, the family library.
    Settings,
    /// Writes where a drive job copies, or holds a drive it lets go of: the Family Nest's jobs.
    Drives,
    /// Starts apps that are stopped: a drive's return, the NAS check, and the nightly app
    /// backup, which stops the apps only when it may start them again.
    Start,
}

/// The job that `change` waits for, in its words, or None when it may go ahead. Each job
/// keeps its journal while it is at work or left unfinished. "No": a button is refused
/// with the job's words; a nightly job or a drive's return leaves the change for later
/// and says them in its report or log.
///
/// | change   | app update | app, host or Immich backup | upgrade      | drive move, Drives page |
/// |----------|------------|----------------------------|--------------|-------------------------|
/// | Apps     | no         | no (1)                     | no           | no                      |
/// | Settings | no (2)     | go ahead                   | no           | no                      |
/// | Drives   | go ahead   | go ahead                   | no           | no                      |
/// | Start    | go ahead   | go ahead                   | go ahead (3) | no (4)                  |
///
/// An upgrade, drive move or Drives change comes first in the words: it is the one to finish.
/// (1) An app backup that could not start every app it stopped again keeps its record
/// until the next boot or night, so when neither the backup nor its resume is at work, its
/// resume starts now. One that already failed starts again only for Restart of an app it
/// names: the owner's way to try once more after putting the cause right.
/// (2) A failed app update puts the app's settings back from its snapshot. Any app update
/// waits, whichever app it names: the dashboard's jobs that do the change take the
/// backups' shared lock, which waits for every one (recovery_tools.lock).
/// (3) An upgrade at work holds the operation lock, which these wait for.
/// (4) One stopped part-way keeps the apps stopped on purpose: started at the new place,
/// what they wrote there would be deleted by the copy its Try again makes. A mirror's
/// replacement drive is not held: once its Btrfs copy has started, it runs with the pool
/// open and the apps running (mirror_add.py), however long it takes. Nor is the media drive's
/// second drive (mirror_make.py); while its files still move to that drive, the move's own
/// journal holds the apps (mirror_copy.py).
pub fn waits_for(change: Change, journals: &[&Path; 7]) -> Option<String> {
    let skipped: &[usize] = match change {
        Change::Apps(restarting) => {
            return blocking_job_with(
                journals,
                restarting,
                |unit| common::probe(&["systemctl", "is-active", unit], 10).1,
                |unit| common::probe(&["systemctl", "start", "--no-block", unit], 30).0 == 0,
            )
        }
        Change::Settings => &[1, 2, 3],
        Change::Drives => &[0, 1, 2, 3],
        Change::Start => &[0, 1, 2, 3, 4],
    };
    let mut asked = *journals;
    for i in skipped {
        asked[*i] = Path::new("");
    }
    if matches!(change, Change::Start) && mirror_copy_started(journals[6]) {
        asked[6] = Path::new("");
    }
    unfinished_job(&asked[4..]).or_else(|| unfinished_job(&asked))
}
/// Whether the Drives page's journal is one of the jobs whose copy goes on by itself once it has
/// started (committed), which never holds the apps' start (4).
fn mirror_copy_started(journal: &Path) -> bool {
    let drives = common::json(journal, 64000);
    let job = drives["job"].as_str().unwrap_or("");
    crate::storage::FILL_BY_THEMSELVES.contains(&job) && drives["committed"] == true
}
/// `state` is systemd's answer to `systemctl is-active` (empty when it gave none in time).
fn blocking_job_with(
    journals: &[&Path; 7],
    restarting: Option<&str>,
    state: impl Fn(&str) -> String,
    start: impl Fn(&str) -> bool,
) -> Option<String> {
    let job = unfinished_job(journals)?;
    // An upgrade, drive move or Drives change left unfinished comes first: the resume would
    // start Docker and the apps in the middle of it.
    if let Some(later) = unfinished_job(&journals[4..]) {
        return Some(later);
    }
    let resume = "nekoserver-app-resume.service";
    // Only a clear "inactive" or "failed" means stopped: no answer in time (a busy server)
    // or "deactivating" (the backup's own resume at work) is not.
    let stopped = |unit| matches!(state(unit).trim(), "inactive" | "failed");
    if journals[0].exists()
        || !journals[1].exists()
        || !stopped("nekoserver-app-backup.service")
        || !stopped(resume)
    {
        return Some(job);
    }
    // A resume that already failed on this record (the app backup clears an older
    // failure when it writes a new one) fails the same way again (a missing drive, an app
    // switched off): it is not started again on every press, only by Restart of an app
    // the record names, once the owner has put the cause right.
    let record = common::json(journals[1], 64000);
    let services: Vec<&str> = record["containers"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|row| row["service"].as_str())
        .collect();
    // Known by their ids; their names are only for the words.
    let named: Vec<&str> = services.iter().map(|service| app_name(service)).collect();
    let again = restarting.is_some_and(|app| services.contains(&app));
    let how = if state(resume).trim() == "failed" && !again {
        filled(
            "Starting them again failed too. Once the cause is fixed, go to the Apps page and press Restart app on {apps} to try again. To see why it failed: sudo journalctl -u nekoserver-app-resume.service",
            &[("apps", &listed(&named, How::Or))],
        )
    } else if start(resume) {
        // The resume waits for any backup or monthly check at work, for up to 3 hours.
        "NekoServer starts them again as soon as no other backup or check is running.".into()
    } else {
        "Restart your server to start them.".into()
    };
    Some(filled(
        "The nightly app backup stopped some apps and couldn't start all of them again. {how}",
        &[("how", &how)],
    ))
}
pub fn journals() -> [&'static Path; 7] {
    // Unit tests never read this PC's own journals: on a PC running NekoServer, a real
    // unfinished job would answer before the check a test is about.
    if cfg!(test) {
        return [Path::new("/nonexistent/neko-tests/journal.json"); 7];
    }
    [
        Path::new(*maintenance::JOURNAL),
        Path::new(*app_snapshot::JOURNAL),
        Path::new(*host_snapshot::JOURNAL),
        Path::new(*IMMICH_SNAPSHOT_RESUME),
        Path::new(*maintenance::UPGRADE_JOURNAL),
        Path::new(maintenance::MIGRATE_JOURNAL),
        &crate::storage::JOURNAL,
    ]
}

/// Where the shared lock lives, once the drives in the settings are checked.
fn shared_lock(config: &Path) -> Result<PathBuf> {
    let cfg = common::json(config, 64000);
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let media = common::mount_path(cfg["media_mount"].as_str().unwrap_or(""))?;
    backup::guard(config, &data, &media)?;
    Ok(data.join("installer/recovery.lock"))
}

/// Said when a restart is refused for a drive. It names no particular drive, because
/// any drive of the settings can be the missing one, an Extra drive too.
const DRIVE_NOT_THERE: &str = "A drive in your settings isn't connected, or another drive is in its place, so nothing was restarted. Server health shows which one.";

pub struct Restart<'a> {
    pub config: &'a Path,
    pub app: &'a str,
    pub actions: &'a Arc<Actions>,
}
impl Restart<'_> {
    /// Check, take the lock and start restarting in the background.
    pub fn start(self) -> Value {
        let cfg = common::json(self.config, 64000);
        let Some(app) = installed(&cfg).into_iter().find(|a| *a == self.app) else {
            return refuse("E42", "This app is not installed on your server.");
        };
        let name = app_name(app);
        let key = format!("app:{app}");
        if let Some(job) = waits_for(Change::Apps(Some(app)), &journals()) {
            return refuse(
                "E47",
                &filled("{job} Try again when it is done.", &[("job", &job)]),
            );
        }
        let lock = match shared_lock(self.config) {
            Ok(path) => path,
            Err(_) => return refuse("E47", DRIVE_NOT_THERE),
        };
        // Recorded first, so two requests at once can't both take the lock.
        if !self.actions.begin(
            &key,
            json!({"key": key, "kind": "app", "target": app, "label": name,
            "verb": "restart", "state": "running", "phase": "stopping",
            "message": filled(
                "Restarting {app}…",
                &[("app", &name)],
            ), "began": common::now(), "at": common::now()}),
            true,
        ) {
            return refuse(
                "E47",
                "An app is already restarting. Wait for it to finish, then try again.",
            );
        }
        let Ok(held) = common::lock(&lock) else {
            self.actions.forget(&key);
            // Setup in a terminal holds the same lock, also while it waits at a question.
            let sentence = if common::setup_running() {
                "Setup is running in a terminal on your server, and may be waiting for an answer. Restarting {app} could disturb it, so nothing was changed. Try again when setup is done."
            } else {
                "A backup or the monthly check is running right now. Restarting {app} could disturb it, so nothing was changed. Try again when it is done. The Backups page shows which one is running."
            };
            return refuse("E47", &filled(sentence, &[("app", &name)]));
        };
        let (actions, key2, app) = (self.actions.clone(), key.clone(), app.to_string());
        thread::spawn(move || {
            let record = restart_record(Path::new(RESTART_RECORDS), &app);
            let result = restart_app(&app, &record, |step| {
                let sentence = match step {
                    "stopping" => "Restarting {app}… It is stopping.",
                    "starting" => "Restarting {app}… It is starting.",
                    _ => "Restarting {app}… NekoServer is checking that it responds.",
                };
                actions.update(
                    &key2,
                    json!({"phase": step, "message": filled(
                        sentence,
                        &[("app", &app_name(&app))],
                    )}),
                )
            });
            drop(held);
            let name = app_name(&app);
            actions.update(&key2, match result {
                Ok(Restarted::Whole) => json!({"state": "done", "message": filled(
                    "{app} was restarted.",
                    &[("app", &name)],
                )}),
                Ok(Restarted::InPart) => json!({"state": "done", "message": filled(
                    "{app} runs, but Docker couldn't stop all of its containers, so some kept running instead of restarting.",
                    &[("app", &name)],
                )}),
                Err(e) => json!({"state": "failed", "message": collect::full_stop(&filled(
                    "{app} didn't restart properly. {error}",
                    &[("app", &name), ("error", &e)],
                ))}),
            });
        });
        started(&key)
    }
}

fn restart_record(dir: &Path, app: &str) -> PathBuf {
    dir.join(format!("restarting-{app}.json"))
}
/// Start again what a restart cut off part-way had stopped (see RESTART_RECORDS). A
/// record whose containers all start is removed; the others are tried next time: how
/// many are left.
pub fn finish_restarts(dir: &Path, start: impl Fn(&str) -> bool) -> usize {
    let mut left = 0;
    for &(app, ..) in APPS.iter() {
        let record = restart_record(dir, app);
        if !record.is_file() {
            continue;
        }
        let saved = common::json(&record, 64000);
        let ids: Vec<&str> = saved["ids"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .filter(|id| {
                !id.is_empty() && id.len() <= 64 && id.bytes().all(|b| b.is_ascii_hexdigit())
            })
            .collect();
        // Every one is tried, also after one that fails.
        let refused = ids.iter().filter(|id| !start(id)).count();
        if refused == 0 {
            let _ = fs::remove_file(&record);
        } else {
            left += 1;
        }
    }
    left
}
/// Finish cut-off restarts the way a restart from the dashboard is allowed to run: no
/// backup or monthly update left unfinished, the drives the settings name, and the
/// shared lock held (`take_lock` checks all three). None when that isn't so yet.
pub fn finish_if_free<L>(
    dir: &Path,
    take_lock: impl FnOnce() -> Option<L>,
    start: impl Fn(&str) -> bool,
) -> Option<usize> {
    let pending = APPS
        .iter()
        .any(|(app, ..)| restart_record(dir, app).is_file());
    if !pending {
        return Some(0);
    }
    let _held = take_lock()?;
    Some(finish_restarts(dir, start))
}
/// At start: finish cut-off restarts in the background, trying every 30 s until a
/// backup or update that is running (or unfinished) is over, and while containers do
/// not start yet (Docker still starting them at boot), for up to an hour of tries once
/// Docker runs.
pub fn finish_restarts_when_free(config: PathBuf, dir: PathBuf) {
    thread::spawn(move || {
        let mut tries = 0;
        while tries < 120 {
            let take = || {
                // Docker may start long after this service, or not at all while a drive it
                // needs is away: such a time is no try.
                if !crate::assist::unit_active("docker.service") {
                    return None;
                }
                if unfinished_job(&journals()).is_some() {
                    return None;
                }
                common::lock(&shared_lock(&config).ok()?).ok()
            };
            match finish_if_free(&dir, take, start_container) {
                Some(0) => return,
                Some(_) => tries += 1,
                None => {}
            }
            thread::sleep(Duration::from_secs(30));
        }
        println!("A restart of an app that was cut off earlier couldn't be finished. Restart the app on the dashboard's Apps page.");
    });
}
pub fn start_container(id: &str) -> bool {
    docker(&["start", id], START_SECS).is_ok()
}
/// One container of the app: its Compose service and ID.
fn containers(app: &str) -> Result<BTreeMap<String, String>> {
    let (code, out) = docker_run(
        &[
            "ps",
            "-a",
            "--filter",
            &format!("label=com.docker.compose.project=neko-{app}"),
            "--format",
            "{{.ID}} {{.Label \"com.docker.compose.service\"}}",
        ],
        30,
    )?;
    if code != 0 {
        return Err(Error::new(
            "Docker didn't answer. Open Server health and check Startup services",
        ));
    }
    let mut found = BTreeMap::new();
    for line in out.lines() {
        if let Some((id, service)) = line.trim().split_once(' ') {
            if found.insert(service.to_string(), id.to_string()).is_some() {
                return Err(Error::new(
                    "It has more than one container of the same kind. Run setup again to correct this: sudo bash install.sh",
                ));
            }
        }
    }
    Ok(found)
}
/// Said when the docker program could not be run at all (not installed, not executable)
/// or hung past its time, in plain words instead of a raw operating-system error.
const NO_DOCKER: &str = "Docker is not running on your server, or did not answer in time. Open Server health and check Startup services, or run setup again, which installs Docker: sudo bash install.sh";
/// The docker program with `args`: its exit code and output.
fn docker_run(args: &[&str], timeout: u64) -> Result<(i32, String)> {
    docker_with("docker", args, timeout)
}
fn docker_with(program: &str, args: &[&str], timeout: u64) -> Result<(i32, String)> {
    let mut all = vec![program, "--host", "unix:///var/run/docker.sock"];
    all.extend_from_slice(args);
    common::command(&all, timeout).map_err(|_| Error::new(NO_DOCKER))
}
fn docker(args: &[&str], timeout: u64) -> Result<String> {
    match docker_run(args, timeout)? {
        (0, out) => Ok(out),
        _ => Err(Error::new("Docker refused the request. Open Server health and check Startup services, or run setup again: sudo bash install.sh")),
    }
}
/// Stop the app's parts (never its database or cache), start them again in order, then
/// wait until Docker reports them running (and healthy, where they have a health
/// check) and the app answers on its web address.
fn restart_app(app: &str, record: &Path, progress: impl Fn(&str)) -> Result<Restarted> {
    let plan = restart_plan(app);
    if plan.is_empty() || plan.iter().any(|s| PROTECTED_SERVICES.contains(s)) {
        return Err(Error::new("NekoServer has nothing to restart for this app"));
    }
    let found = containers(app)?;
    let ids = plan
        .iter()
        .filter_map(|s| found.get(*s).cloned())
        .collect::<Vec<_>>();
    if !found.contains_key(plan[0]) {
        return Err(Error::new(
            "Its container is missing. Run setup again to make it again: sudo bash install.sh",
        ));
    }
    // Written down before anything stops, so a restart cut off part-way is finished
    // when the control service starts again.
    if common::atomic_json(record, &json!({"app": app, "ids": ids})).is_err() {
        return Err(Error::new(
            "NekoServer couldn't save its record of the restart, so nothing was stopped",
        ));
    }
    progress("stopping");
    // Whatever happens while stopping, every part is started again afterwards: a part
    // left stopped would stay stopped (Docker doesn't restart what was stopped on purpose).
    let stopped = ids
        .iter()
        .rev()
        .map(|id| docker(&["stop", "--time", "60", id], STOP_SECS))
        .collect::<Vec<_>>();
    progress("starting");
    // Every part is started, whatever happened to the others: a part left stopped
    // would stay stopped until the next restart of the computer.
    let started = ids
        .iter()
        .map(|id| docker(&["start", id], START_SECS))
        .collect::<Vec<_>>();
    if started.iter().all(Result::is_ok) {
        let _ = fs::remove_file(record);
    }
    if started.iter().any(Result::is_err) {
        return Err(Error::new("Docker couldn't start all of its containers again. Open Server health and check Startup services, or run setup again, which starts what should be running: sudo bash install.sh"));
    }
    let done = if stopped.iter().any(Result::is_err) {
        Restarted::InPart
    } else {
        Restarted::Whole
    };
    progress("checking");
    let deadline = Instant::now() + START_LIMIT;
    let port = common::app_port(app);
    loop {
        let states = ids
            .iter()
            .map(|id| {
                docker(
                    &[
                        "inspect",
                        "--format",
                        "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}",
                        id,
                    ],
                    30,
                )
            })
            .collect::<Result<Vec<_>>>();
        let verdict = judged(states, || port.and_then(media::answers).is_some());
        match verdict {
            Verdict::Ready => return Ok(done),
            Verdict::Failed(why) => return Err(Error::new(why)),
            Verdict::Waiting if Instant::now() >= deadline => {
                return Err(Error::new("It is running, but it still didn't respond after 4 minutes. It may need more time after an update. If it stays like this, open Help, then An app is stopped or not responding"))
            }
            Verdict::Waiting => thread::sleep(Duration::from_secs(3)),
        }
    }
}
/// How a restart that worked went: every container, or some that Docker could not stop.
#[derive(Debug, Clone, Copy)]
enum Restarted {
    Whole,
    InPart,
}
#[derive(Debug, PartialEq)]
enum Verdict {
    Ready,
    Waiting,
    Failed(&'static str),
}
/// The restarted app's parts as Docker says they are. Docker too busy to say (just after a
/// start) is no failed restart: it is looked at again until the time is up.
fn judged(states: Result<Vec<String>>, answers: impl FnOnce() -> bool) -> Verdict {
    states.map_or(Verdict::Waiting, |states| verdict(&states, answers()))
}
/// From each part's "status health" (from docker inspect) and whether the app answers.
fn verdict(states: &[String], answers: bool) -> Verdict {
    let mut waiting = !answers;
    for s in states {
        let mut words = s.split_whitespace();
        let (status, health) = (words.next().unwrap_or(""), words.next().unwrap_or(""));
        match (status, health) {
            ("exited" | "dead", _) => return Verdict::Failed("It stopped again right after starting. Run setup again (sudo bash install.sh), or read its log to see why, with sudo docker logs on the server"),
            (_, "unhealthy") => return Verdict::Failed("It started, but its own health check reports a problem. Open Help, then An app is stopped or not responding"),
            ("running", "healthy" | "") => {}
            _ => waiting = true,
        }
    }
    if waiting {
        Verdict::Waiting
    } else {
        Verdict::Ready
    }
}

/* ---------- desktop apps ---------- */

/// Where Linux describes processes and their groups (fixed; tests use a copy).
pub struct Host {
    pub proc: PathBuf,
    pub cgroup: PathBuf,
}
impl Default for Host {
    fn default() -> Self {
        Host {
            proc: PathBuf::from("/proc"),
            cgroup: PathBuf::from("/sys/fs/cgroup"),
        }
    }
}
impl Host {
    /// When the process started (clock ticks after boot), to tell it from a later one
    /// that got the same number.
    fn start_of(&self, pid: u32) -> Option<u64> {
        let stat = fs::read_to_string(self.proc.join(format!("{pid}/stat"))).ok()?;
        let after = &stat[stat.rfind(')')? + 1..];
        after.split_whitespace().nth(19)?.parse().ok()
    }
    fn desktop(&self, pid: u32) -> Option<live::Desktop> {
        live::desktop_of(&fs::read_to_string(self.proc.join(format!("{pid}/cgroup"))).ok()?)
    }
    /// The desktop app the process belongs to, when it also runs as that desktop's own
    /// user: a program started with sudo from the app (setup from a terminal, a system
    /// update) stays in its group but runs as root, and is never closed from here, so
    /// Force close cannot kill it halfway.
    fn own_desktop(&self, pid: u32) -> Option<live::Desktop> {
        let desktop = self.desktop(pid)?;
        let status = fs::read_to_string(self.proc.join(format!("{pid}/status"))).ok()?;
        let uids = status.lines().find_map(|l| l.strip_prefix("Uid:"))?;
        let all: Vec<u32> = uids
            .split_whitespace()
            .filter_map(|n| n.parse().ok())
            .collect();
        (all.len() == 4 && all.iter().all(|u| *u == desktop.uid)).then_some(desktop)
    }
    /// Every process of the desktop app, from its cgroup and any groups below it.
    fn members(&self, path: &str) -> Vec<u32> {
        let mut pids = vec![];
        let mut folders = vec![self.cgroup.join(path.trim_start_matches('/'))];
        while let Some(folder) = folders.pop() {
            if let Ok(listed) = fs::read_to_string(folder.join("cgroup.procs")) {
                pids.extend(listed.lines().filter_map(|l| l.trim().parse::<u32>().ok()));
            }
            for entry in fs::read_dir(&folder).into_iter().flatten().flatten() {
                if entry.file_type().is_ok_and(|t| t.is_dir()) && folders.len() < 200 {
                    folders.push(entry.path());
                }
            }
        }
        pids.sort_unstable();
        pids.dedup();
        pids
    }
    /// Signal each process still in the app. Each is checked again right before (through
    /// a pidfd, so a number Linux has just given to another process is never signalled).
    fn signal(&self, path: &str, signal: libc::c_int) -> usize {
        let mut sent = 0;
        for pid in self.members(path) {
            // SAFETY: pidfd_open takes a pid and flags and returns a new descriptor or -1.
            // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
            let fd = unsafe { libc::syscall(libc::SYS_pidfd_open, pid as libc::pid_t, 0) };
            if fd < 0 {
                continue;
            }
            // SAFETY: the descriptor was just returned to us and is owned from here on.
            // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
            let fd = unsafe { OwnedFd::from_raw_fd(fd as i32) };
            if self.own_desktop(pid).map(|d| d.path).as_deref() != Some(path) {
                continue;
            }
            use std::os::fd::AsRawFd;
            // SAFETY: a valid pidfd, a signal number, no siginfo, no flags.
            // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
            let ok = unsafe {
                libc::syscall(
                    libc::SYS_pidfd_send_signal,
                    fd.as_raw_fd(),
                    signal,
                    std::ptr::null::<libc::siginfo_t>(),
                    0,
                )
            } == 0;
            sent += usize::from(ok);
        }
        sent
    }
    /// Every process of the app it may close is gone (one running as another user, which
    /// it never closes, doesn't count).
    fn gone(&self, path: &str) -> bool {
        self.members(path)
            .into_iter()
            .all(|pid| self.own_desktop(pid).map(|d| d.path).as_deref() != Some(path))
    }
}

pub struct Close<'a> {
    pub host: Arc<Host>,
    pub pid: u32,
    pub start: u64,
    pub force: bool,
    pub actions: &'a Arc<Actions>,
}
impl Close<'_> {
    pub fn start(self) -> Value {
        if self.host.start_of(self.pid) != Some(self.start) {
            return refuse(
                "E42",
                "This program has already ended. The list updates in a moment.",
            );
        }
        let Some(app) = self.host.desktop(self.pid) else {
            return refuse("E48", "This is part of the server or the desktop itself, so it can't be closed from here. Only apps you opened on the desktop can.");
        };
        let key = format!("desktop:{}", app.path);
        let (verb, sentence) = if self.force {
            ("force", "Force closing {label}…")
        } else {
            ("close", "Closing {label}…")
        };
        let label = app.label.clone();
        if !self.actions.begin(
            &key,
            json!({"key": key, "kind": "desktop", "target": app.path, "pid": self.pid,
            "label": label, "verb": verb, "state": "running", "message": filled(
                sentence,
                &[("label", &Given(&label))],
            ),
            "began": common::now(), "at": common::now()}),
            false,
        ) {
            return refuse(
                "E47",
                &filled(
                    "{label} is already being closed.",
                    &[("label", &Given(&label))],
                ),
            );
        }
        let signal = if self.force {
            libc::SIGKILL
        } else {
            libc::SIGTERM
        };
        if self.host.signal(&app.path, signal) == 0 {
            let message = if self.host.gone(&app.path) {
                json!({"state": "done", "message": filled(
                    "{label} has already closed.",
                    &[("label", &Given(&label))],
                )})
            } else {
                json!({"state": "failed", "message": filled(
                    "{label} couldn't be asked to close: Linux refused the request.",
                    &[("label", &Given(&label))],
                )})
            };
            self.actions.update(&key, message);
            return started(&key);
        }
        let (host, actions, key2, force) = (
            self.host.clone(),
            self.actions.clone(),
            key.clone(),
            self.force,
        );
        thread::spawn(move || {
            let deadline = Instant::now() + if force { FORCE_WAIT } else { CLOSE_WAIT };
            while !host.gone(&app.path) && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(250));
            }
            actions.update(&key2, match (host.gone(&app.path), force) {
                (true, false) => json!({"state": "done", "message": filled(
                    "{label} was closed.",
                    &[("label", &Given(&label))],
                )}),
                (true, true) => json!({"state": "done", "message": filled(
                    "{label} was force closed.",
                    &[("label", &Given(&label))],
                )}),
                (false, false) => json!({"state": "failed", "can_force": true, "message": filled(
                    "{label} is still running. It may be asking something in its window, such as whether to save a file, or it isn't responding. Check its window, or use Force close.",
                    &[("label", &Given(&label))],
                )}),
                (false, true) => json!({"state": "failed", "message": filled(
                    "{label} is still there. It may be waiting for a drive or the network, and then it ends when that responds. If it never ends, restart your server.",
                    &[("label", &Given(&label))],
                )}),
            });
        });
        started(&key)
    }
}

#[cfg(test)]
mod tests {
    /// When Docker's program cannot be run, a restart says so in plain words, not as a raw
    /// "Permission denied (os error 13)".
    #[test]
    fn docker_that_cant_be_run_is_said_in_plain_words() {
        let dir = crate::testkit::temp_dir().join(format!("neko-no-docker-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let unusable = dir.join("docker");
        std::fs::write(&unusable, "").unwrap(); // there, but not a program
        for program in [unusable.to_str().unwrap(), "/nonexistent/docker"] {
            let said = docker_with(program, &["ps"], 5).unwrap_err().to_string();
            assert!(
                said.starts_with("Docker is not running on your server"),
                "{said}"
            );
            assert!(!said.contains("os error"), "{said}");
        }
        let _ = std::fs::remove_dir_all(&dir);
    }
    #[test]
    fn the_media_apps_left_out_are_not_among_the_apps() {
        let mut cfg = serde_json::json!({"media": {"services": ["jellyfin", "sonarr"]},
            "photos": {"deploy_immich": true}, "nextcloud": {"enabled": true}});
        let mut all = installed(&cfg);
        all.sort_unstable();
        // Bazarr comes with Sonarr (common::media_services).
        assert_eq!(all, ["bazarr", "immich", "jellyfin", "nextcloud", "sonarr"]);
        cfg["media_apps"] = serde_json::json!({"wanted": false});
        assert_eq!(installed(&cfg), ["nextcloud"]);
    }
    #[test]
    fn no_app_restarts_more_parts_than_the_shutdown_wait_covers() {
        for &(app, ..) in APPS.iter() {
            assert!(restart_plan(app).len() as u64 <= MOST_PARTS, "{app}");
        }
        assert_eq!(LONGEST_CHANGE_SECS, 510);
    }
    #[test]
    fn a_cut_off_restart_waits_for_backups_and_updates() {
        let dir =
            crate::testkit::temp_dir().join(format!("neko-restarts-wait-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let started = std::sync::Mutex::new(0);
        let start = |_: &str| {
            *started.lock().unwrap() += 1;
            true
        };
        // Nothing recorded: nothing to wait for.
        assert_eq!(finish_if_free(&dir, || None::<()>, start), Some(0));
        common::atomic_json(
            &restart_record(&dir, "jellyfin"),
            &json!({"ids": ["abc123"]}),
        )
        .unwrap();
        // A backup holds the lock (or one is unfinished): nothing is started.
        assert_eq!(finish_if_free(&dir, || None::<()>, start), None);
        assert_eq!(*started.lock().unwrap(), 0);
        assert!(restart_record(&dir, "jellyfin").exists());
        // Free, but Docker does not start it yet: left for the next try.
        assert_eq!(finish_if_free(&dir, || Some(()), |_| false), Some(1));
        assert!(restart_record(&dir, "jellyfin").exists());
        // Started: finished.
        assert_eq!(finish_if_free(&dir, || Some(()), start), Some(0));
        assert_eq!(*started.lock().unwrap(), 1);
        fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn a_restart_cut_off_part_way_is_finished_at_the_next_start() {
        let dir = crate::testkit::temp_dir().join(format!("neko-restarts-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let record = restart_record(&dir, "immich");
        common::atomic_json(
            &record,
            &json!({"app": "immich", "ids": ["abc123", "not an id!"]}),
        )
        .unwrap();
        // Docker isn't answering yet: the record stays for the next try.
        assert_eq!(finish_restarts(&dir, |_| false), 1);
        assert!(record.exists());
        let started = std::sync::Mutex::new(vec![]);
        assert_eq!(
            finish_restarts(&dir, |id| {
                started.lock().unwrap().push(id.to_string());
                true
            }),
            0
        );
        assert_eq!(*started.lock().unwrap(), ["abc123"]);
        assert!(!record.exists());
        fs::remove_dir_all(dir).unwrap();
    }

    use super::*;

    #[test]
    fn a_restart_never_touches_a_database_or_cache() {
        for &(app, ..) in APPS.iter() {
            let plan = restart_plan(app);
            assert!(!plan.is_empty(), "{app}");
            assert!(
                plan.iter().all(|s| !PROTECTED_SERVICES.contains(s)),
                "{app}"
            );
        }
        assert_eq!(
            restart_plan("immich"),
            ["immich-server", "immich-machine-learning"]
        );
        assert_eq!(restart_plan("nextcloud"), ["nextcloud", "cron"]);
        assert!(restart_plan("postgres").is_empty());
    }

    #[test]
    fn only_apps_chosen_in_setup_can_be_restarted() {
        let cfg = json!({"media": {"services": ["jellyfin", "sonarr"]}, "photos": {"deploy_immich": true}, "nextcloud": {"enabled": false}});
        assert_eq!(installed(&cfg), ["jellyfin", "immich", "sonarr", "bazarr"]);
        let actions = Arc::new(Actions::default());
        let root = crate::testkit::temp_dir().join(format!("neko-apps-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let config = root.join("config.json");
        fs::write(&config, cfg.to_string()).unwrap();
        for app in ["nextcloud", "radarr", "docker", "../etc"] {
            let answer = Restart {
                config: &config,
                app,
                actions: &actions,
            }
            .start();
            assert_eq!(answer["error"], "E42", "{app}");
        }
        // The drives in these settings aren't mounted here, so nothing is restarted.
        let answer = Restart {
            config: &config,
            app: "jellyfin",
            actions: &actions,
        }
        .start();
        assert_eq!(answer["error"], "E47");
        assert!(answer["message"].as_str().unwrap().contains("drive"));
        assert_eq!(actions.list(), json!([]));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn an_unfinished_job_blocks_restarts_and_says_which() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-apps-journal-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let files = [
            "m.json", "a.json", "h.json", "i.json", "u.json", "g.json", "d.json",
        ]
        .map(|n| root.join(n));
        let paths = files.iter().map(PathBuf::as_path).collect::<Vec<_>>();
        let said = || unfinished_job(&paths).unwrap();
        assert_eq!(unfinished_job(&paths), None);
        // Each says what finishes it: only the owner finishes a Drives job, a cut-off
        // drive move or an upgrade whose way back failed.
        fs::write(&files[6], "{}").unwrap();
        assert!(said().starts_with("A change on the Drives page"));
        assert!(said().contains(
            "press Retry there. For a drive that is lost for good, press Finish without that drive"
        ));
        // A drive move the Drives page runs has both notes, and is finished on the page.
        fs::write(&files[5], "{}").unwrap();
        assert!(said().starts_with("A change on the Drives page"));
        fs::remove_file(&files[6]).unwrap();
        assert!(said().contains("sudo python3 migrate.py resume"));
        fs::write(&files[4], "{}").unwrap();
        assert!(said().contains("Updates page"));
        fs::write(&files[3], "{}").unwrap();
        assert!(said().starts_with("The weekly USB copy"));
        assert!(said().contains("on its own"));
        fs::write(&files[0], "{}").unwrap();
        assert!(said().starts_with("An app update (the update night"));
        // An app update names the apps it updates, and says where to see how it went.
        fs::write(&files[0], r#"{"models": {"immich": {}, "jellyfin": {}}}"#).unwrap();
        assert!(said().starts_with("An app update of Immich and Jellyfin (the update night"));
        assert!(said().contains("undoes it if it failed, on its own, and tries again every hour"));
        assert!(said().contains("Updates page"));
        // The monthly check is said as itself: it updates nothing, so nothing is undone.
        fs::write(&files[0], r#"{"kind":"audit","models":{"jellyfin":{}}}"#).unwrap();
        assert_eq!(
            said(),
            "The monthly check of Jellyfin is still running, or stopped half way. NekoServer finishes it on its own."
        );
        let _ = fs::remove_dir_all(root);
        // The same records the jobs themselves write.
        assert_eq!(
            *crate::storage::JOURNAL,
            Path::new("/etc/nekoserver-backups/storage/journal.json")
        );
        assert!(include_str!("../../recovery_tools.py")
            .contains("SNAPSHOT_RESUME = neko_common.RECOVERY['immich_snapshot'][0]"));
    }

    /// The table of `waits_for`, walked: each kind of change against each job's journal.
    #[test]
    fn each_change_waits_for_the_jobs_its_row_names() {
        let journal = crate::testkit::temp_dir().join(format!("neko-table-{}", std::process::id()));
        let none = Path::new("/nonexistent/neko-tests/journal.json");
        let media = Change::Settings;
        let mirror = |committed: bool| json!({"job": "mirror_add", "committed": committed});
        // Each row: a change, the record every job's journal holds, and whether the
        // change waits for the job. Columns: app update, app backup, host backup, Immich,
        // upgrade, move, Drives.
        let table = [
            (
                media,
                "{}".to_string(),
                [true, false, false, false, true, true, true],
            ),
            // (2) A Settings change waits for an update of any app, also one it does not
            // write into.
            (
                media,
                r#"{"models": {"immich": {}}}"#.to_string(),
                [true, false, false, false, true, true, true],
            ),
            (
                Change::Drives,
                "{}".to_string(),
                [false, false, false, false, true, true, true],
            ),
            (
                Change::Start,
                "{}".to_string(),
                [false, false, false, false, false, true, true],
            ),
            // (4) A mirror's Btrfs copy, once started, never holds the apps' start; before
            // that, and for every other change, its record holds as any Drives job's.
            (
                Change::Start,
                mirror(true).to_string(),
                [false, false, false, false, false, true, false],
            ),
            (
                Change::Start,
                r#"{"job": "protect", "committed": true}"#.to_string(),
                [false, false, false, false, false, true, false],
            ),
            (
                Change::Start,
                r#"{"job": "protect_join", "committed": true}"#.to_string(),
                [false, false, false, false, false, true, false],
            ),
            (
                Change::Start,
                r#"{"job": "protect", "committed": false}"#.to_string(),
                [false, false, false, false, false, true, true],
            ),
            (
                Change::Start,
                mirror(false).to_string(),
                [false, false, false, false, false, true, true],
            ),
            (
                Change::Drives,
                mirror(true).to_string(),
                [false, false, false, false, true, true, true],
            ),
            (
                media,
                mirror(true).to_string(),
                [true, false, false, false, true, true, true],
            ),
        ];
        for (row, (change, record, waits)) in table.into_iter().enumerate() {
            fs::write(&journal, record).unwrap();
            for (at, waits) in waits.into_iter().enumerate() {
                let mut journals = [none; 7];
                journals[at] = &journal;
                assert_eq!(
                    waits_for(change, &journals).is_some(),
                    waits,
                    "row {row}, job {at}"
                );
            }
        }
        fs::write(&journal, "{}").unwrap();
        // The Apps row waits for every one of them (the app backup's record starts its
        // resume, tested below).
        for at in 0..7 {
            let mut journals = [none; 7];
            journals[at] = &journal;
            let quiet = |_: &str| "active".to_string();
            assert!(
                blocking_job_with(&journals, None, quiet, |_| false).is_some(),
                "job {at}"
            );
        }
        // A drive move or Drives change left unfinished is named before an app update.
        let journals = [&*journal, none, none, none, none, none, &*journal];
        let said = waits_for(Change::Settings, &journals).unwrap();
        assert!(said.starts_with("A change on the Drives page"), "{said}");
        assert_eq!(waits_for(Change::Settings, &[none; 7]), None);
        fs::remove_file(&journal).unwrap();
    }

    #[test]
    fn an_app_backup_that_left_apps_stopped_is_resumed_by_a_button() {
        let journal =
            crate::testkit::temp_dir().join(format!("neko-app-left-{}", std::process::id()));
        fs::write(&journal, r#"{"containers": [{"service": "jellyfin"}]}"#).unwrap();
        let none = Path::new("/nonexistent/neko-tests/journal.json");
        let mut journals = [none; 7];
        journals[1] = &journal;
        let started = std::cell::Cell::new(None);
        let start = |unit: &str| {
            started.set(Some(unit.to_string()));
            true
        };
        // While the backup or its resume is at work, it finishes on its own.
        let quiet = |_: &str| "inactive".to_string();
        for busy in ["active", "deactivating", ""] {
            let state = |u: &str| {
                (if u == "nekoserver-app-backup.service" {
                    busy
                } else {
                    "inactive"
                })
                .to_string()
            };
            let said = blocking_job_with(&journals, None, state, start);
            assert!(said.unwrap().contains("on its own"));
            assert_eq!(started.take(), None);
        }
        // Left over with nothing at work: its resume is started now.
        let said = blocking_job_with(&journals, None, quiet, start).unwrap();
        assert!(
            said.contains("starts them again as soon as no other backup"),
            "{said}"
        );
        let resume = "nekoserver-app-resume.service";
        assert_eq!(started.take().as_deref(), Some(resume));
        // A resume that failed is not started again; its log is named instead.
        let failed = |u: &str| (if u == resume { "failed" } else { "inactive" }).to_string();
        let said = blocking_job_with(&journals, None, failed, start).unwrap();
        assert!(
            said.contains("journalctl -u nekoserver-app-resume"),
            "{said}"
        );
        assert_eq!(started.take(), None);
        // Restart of another app does not try it again either; the words name the one
        // whose Restart does.
        let said = blocking_job_with(&journals, Some("sonarr"), failed, start).unwrap();
        assert!(
            said.contains("press Restart app on Jellyfin to try again"),
            "{said}"
        );
        assert_eq!(started.take(), None);
        // Restart of an app the record names is the owner's way to try again, without a
        // restart of the computer: the resume starts once more.
        let said = blocking_job_with(&journals, Some("jellyfin"), failed, start).unwrap();
        assert!(
            said.contains("starts them again as soon as no other backup"),
            "{said}"
        );
        assert_eq!(started.take().as_deref(), Some(resume));
        // An app update waiting to be undone comes first and is left to its own retry.
        journals[0] = &journal;
        assert!(blocking_job_with(&journals, None, quiet, start)
            .unwrap()
            .starts_with("An app update"));
        assert_eq!(started.take(), None);
        // A Drives change that stopped part-way is named, and the apps stay stopped.
        journals[0] = none;
        journals[6] = &journal;
        assert!(blocking_job_with(&journals, None, quiet, start)
            .unwrap()
            .starts_with("A change on the Drives page"));
        assert_eq!(started.take(), None);
        assert_eq!(blocking_job_with(&[none; 7], None, quiet, start), None);
        fs::remove_file(&journal).unwrap();
    }

    #[test]
    fn a_restart_waits_for_health_checks_and_an_answer() {
        let s = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            verdict(&s(&["running healthy", "running "]), true),
            Verdict::Ready
        );
        assert_eq!(verdict(&s(&["running"]), true), Verdict::Ready);
        assert_eq!(verdict(&s(&["running starting"]), true), Verdict::Waiting);
        assert_eq!(verdict(&s(&["running healthy"]), false), Verdict::Waiting);
        // Docker gave no answer: looked at again, never called a failed restart.
        assert_eq!(
            judged(Err(Error::new(NO_DOCKER)), || true),
            Verdict::Waiting
        );
        assert_eq!(judged(Ok(s(&["running healthy"])), || true), Verdict::Ready);
        assert_eq!(verdict(&s(&["restarting"]), true), Verdict::Waiting);
        assert!(matches!(
            verdict(&s(&["running unhealthy"]), true),
            Verdict::Failed(_)
        ));
        assert!(matches!(
            verdict(&s(&["running healthy", "exited"]), true),
            Verdict::Failed(_)
        ));
        // Being busy is never a failure: a fully used processor is not part of it at all.
    }

    #[test]
    fn actions_run_one_at_a_time_and_finished_ones_expire() {
        let actions = Actions::default();
        let running = |key: &str, kind: &str| json!({"key": key, "kind": kind, "state": "running", "phase": "stopping", "at": common::now()});
        assert!(actions.begin("app:jellyfin", running("app:jellyfin", "app"), true));
        assert!(!actions.begin("app:jellyfin", running("app:jellyfin", "app"), true));
        // One app at a time; a desktop app may close meanwhile.
        assert!(!actions.begin("app:immich", running("app:immich", "app"), true));
        assert!(actions.begin("desktop:/x", running("desktop:/x", "desktop"), false));
        assert!(actions.changing_apps());
        actions.update("app:jellyfin", json!({"phase": "checking"}));
        assert!(
            !actions.changing_apps(),
            "waiting for an answer is safe to interrupt"
        );
        actions.update("app:jellyfin", json!({"state": "done"}));
        assert!(actions.begin("app:immich", running("app:immich", "app"), true));
        actions.forget("app:immich");
        actions.forget("desktop:/x");
        assert_eq!(actions.list().as_array().unwrap().len(), 1);
        actions.entries().get_mut("app:jellyfin").unwrap()["at"] =
            json!(common::now() - KEEP_FINISHED - 1.0);
        assert_eq!(actions.list(), json!([]));
    }

    /// A fake /proc and cgroup tree describing real child processes, so the signals
    /// are real but only ever reach the processes this test started.
    struct Desk {
        root: PathBuf,
        host: Arc<Host>,
        path: String,
    }
    impl Desk {
        fn new(name: &str, unit: &str) -> Self {
            let root =
                crate::testkit::temp_dir().join(format!("neko-desk-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            let path = format!("/user.slice/user-1000.slice/user@1000.service/app.slice/{unit}");
            fs::create_dir_all(root.join("cgroup").join(path.trim_start_matches('/'))).unwrap();
            let host = Arc::new(Host {
                proc: root.join("proc"),
                cgroup: root.join("cgroup"),
            });
            Desk { root, host, path }
        }
        fn describe(&self, pid: u32, start: u64, cgroup: &str) {
            self.describe_as(pid, start, cgroup, 1000);
        }
        /// A process of the app running as `uid` (0: started with sudo from it).
        fn describe_as(&self, pid: u32, start: u64, cgroup: &str, uid: u32) {
            let dir = self.root.join(format!("proc/{pid}"));
            fs::create_dir_all(&dir).unwrap();
            fs::write(
                dir.join("stat"),
                format!("{pid} (app) S 1 1 1 0 -1 0 0 0 0 0 1 0 0 0 20 0 1 0 {start} 0 25 0 0"),
            )
            .unwrap();
            fs::write(dir.join("cgroup"), format!("0::{cgroup}\n")).unwrap();
            fs::write(
                dir.join("status"),
                format!("Name:\tapp\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n"),
            )
            .unwrap();
        }
        fn members(&self, pids: &[u32]) {
            use std::fmt::Write as _;
            let list = pids.iter().fold(String::new(), |mut out, p| {
                let _ = writeln!(out, "{p}");
                out
            });
            fs::write(
                self.root
                    .join("cgroup")
                    .join(self.path.trim_start_matches('/'))
                    .join("cgroup.procs"),
                list,
            )
            .unwrap();
        }
    }
    impl Drop for Desk {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }
    fn wait_done(actions: &Actions, key: &str) -> Value {
        for _ in 0..200 {
            let found = actions.entries().get(key).cloned().unwrap();
            if found["state"] != "running" {
                return found;
            }
            thread::sleep(Duration::from_millis(100));
        }
        panic!("action never finished");
    }

    #[test]
    fn close_asks_every_process_of_the_app_to_quit() {
        let desk = Desk::new("close", "app-org.kde.kate-77aa.scope");
        let mut children = (0..2)
            .map(|_| {
                std::process::Command::new("sleep")
                    .arg("30")
                    .spawn()
                    .unwrap()
            })
            .collect::<Vec<_>>();
        let pids = children.iter().map(|c| c.id()).collect::<Vec<_>>();
        for pid in &pids {
            desk.describe(*pid, 4242, &desk.path);
        }
        desk.members(&pids);
        let actions = Arc::new(Actions::default());
        // A number from an older process (another start time) is refused.
        let stale = Close {
            host: desk.host.clone(),
            pid: pids[0],
            start: 1,
            force: false,
            actions: &actions,
        }
        .start();
        assert_eq!(stale["error"], "E42");
        let answer = Close {
            host: desk.host.clone(),
            pid: pids[0],
            start: 4242,
            force: false,
            actions: &actions,
        }
        .start();
        assert_eq!(answer["ok"], true, "{answer}");
        for child in &mut children {
            let status = child.wait().unwrap();
            assert_eq!(
                std::os::unix::process::ExitStatusExt::signal(&status),
                Some(libc::SIGTERM)
            );
        }
        desk.members(&[]);
        let done = wait_done(&actions, answer["key"].as_str().unwrap());
        assert_eq!(done["state"], "done");
        assert_eq!(done["label"], "Kate");
    }

    #[test]
    fn a_program_started_with_sudo_from_the_app_is_never_closed() {
        // Setup or a system update started with sudo in Konsole sits in Konsole's group,
        // but runs as root: Force close must leave it running.
        let desk = Desk::new("sudo", "app-org.kde.konsole-88bb.scope");
        let mut mine = std::process::Command::new("sleep")
            .arg("30")
            .spawn()
            .unwrap();
        let mut root = std::process::Command::new("sleep")
            .arg("30")
            .spawn()
            .unwrap();
        desk.describe(mine.id(), 4242, &desk.path);
        desk.describe_as(root.id(), 4242, &desk.path, 0);
        desk.members(&[mine.id(), root.id()]);
        assert_eq!(desk.host.signal(&desk.path, libc::SIGTERM), 1);
        mine.wait().unwrap();
        assert!(
            root.try_wait().unwrap().is_none(),
            "the root one still runs"
        );
        desk.members(&[root.id()]);
        assert!(
            desk.host.gone(&desk.path),
            "only the app's own processes count"
        );
        root.kill().unwrap();
        root.wait().unwrap();
    }
    #[test]
    fn an_app_that_ignores_close_can_be_force_closed() {
        let desk = Desk::new("force", "app-stubborn-1234.scope");
        // Ignores the polite request, like an app waiting on a "save changes?" question.
        let mut child = std::process::Command::new("sh")
            .args(["-c", "trap '' TERM; while :; do sleep 0.1; done"])
            .spawn()
            .unwrap();
        thread::sleep(Duration::from_millis(200));
        let pid = child.id();
        desk.describe(pid, 9, &desk.path);
        desk.members(&[pid]);
        let actions = Arc::new(Actions::default());
        let answer = Close {
            host: desk.host.clone(),
            pid,
            start: 9,
            force: false,
            actions: &actions,
        }
        .start();
        let key = answer["key"].as_str().unwrap().to_string();
        let first = wait_done(&actions, &key);
        assert_eq!(
            (first["state"].as_str(), first["can_force"].as_bool()),
            (Some("failed"), Some(true)),
            "{first}"
        );
        assert!(first["message"].as_str().unwrap().contains("Force close"));
        let forced = Close {
            host: desk.host.clone(),
            pid,
            start: 9,
            force: true,
            actions: &actions,
        }
        .start();
        assert_eq!(forced["ok"], true);
        let status = child.wait().unwrap();
        assert_eq!(
            std::os::unix::process::ExitStatusExt::signal(&status),
            Some(libc::SIGKILL)
        );
        desk.members(&[]);
        assert_eq!(wait_done(&actions, &key)["state"], "done");
    }

    #[test]
    fn the_desktop_itself_and_the_server_are_protected() {
        let desk = Desk::new("protected", "app-x-1.scope");
        let mut child = std::process::Command::new("sleep")
            .arg("30")
            .spawn()
            .unwrap();
        let pid = child.id();
        let actions = Arc::new(Actions::default());
        for cgroup in [
            "/user.slice/user-1000.slice/user@1000.service/session.slice/plasma-kwin_wayland.service",
            "/system.slice/nekoserver-photo-backup.service",
            "/system.slice/docker-0123.scope",
        ] {
            desk.describe(pid, 5, cgroup);
            let answer = Close { host: desk.host.clone(), pid, start: 5, force: true, actions: &actions }.start();
            assert_eq!(answer["error"], "E48", "{cgroup}");
        }
        // A process that moved out of the app after it was chosen is left alone.
        desk.describe(pid, 5, &desk.path);
        desk.members(&[pid]);
        let other = Desk::new("protected-moved", "app-y-1.scope");
        fs::write(
            desk.root.join(format!("proc/{pid}/cgroup")),
            format!("0::{}\n", other.path),
        )
        .unwrap();
        assert_eq!(desk.host.signal(&desk.path, libc::SIGKILL), 0);
        assert!(child.try_wait().unwrap().is_none());
        let _ = child.kill();
        let _ = child.wait();
    }
    #[test]
    fn a_restart_refused_for_a_drive_names_any_drive() {
        let source = include_str!("apps.rs");
        let start = &source[source.find("pub fn start(self) -> Value {").unwrap()..];
        assert!(start.contains("Err(_) => return refuse(\"E47\", DRIVE_NOT_THERE),"));
        assert!(!DRIVE_NOT_THERE.contains("media drive"));
        // A setup in a terminal holding the lock is named, not a backup.
        let busy = &start[start.find("common::lock(&lock) else").unwrap()..];
        assert!(busy.find("setup_running()").unwrap() < busy.find("A backup").unwrap());
    }
}
