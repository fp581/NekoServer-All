//! The apps a NekoServer job stopped for its own work (the nightly app backup, Immich's and
//! Nextcloud's backup, the monthly check, an app update): the dashboard and the phone call
//! none of them stopped while the job is at work, nor in the moment after it.
//!
//! Two facts the jobs keep anyway say so. Before it stops an app, a job names it in its
//! journal, which goes once the app runs again; and it holds the backups' shared lock for
//! as long as it works. A journal a failed job left behind, with the lock free, excuses
//! nothing. Nor does the lock alone: the monthly check holds it for long while it checks the
//! copies with the apps running, and an app that crashes meanwhile is a real alert.
use crate::{
    assist,
    collect::compose_service,
    common::{self, APPS},
};
use serde_json::{json, Map, Value};
use std::path::Path;

/// The jobs whose journals name the apps they stopped (shared.json "recovery").
const JOBS: [&str; 5] = [
    "maintenance",
    "app",
    "immich",
    "nextcloud",
    "immich_snapshot",
];
/// The most a journal may hold, in bytes: the monthly check's has every app's whole model.
const JOURNAL_LIMIT: usize = 2_000_000;
/// The states of an app that a job stopped, or is setting up again (for a moment the app
/// then has no container, or two).
const DOWN: [&str; 5] = ["exited", "created", "dead", "missing", "ambiguous"];
/// How long after the job an app may still be down before it counts as stopped, in seconds:
/// two readings of the collector.
const SETTLE: f64 = 120.0;
/// The field of an app's row that says a job stopped it.
pub(crate) const PAUSED: &str = "paused_by_job";

/// The apps the jobs at work now have stopped. `data`: the apps drive, where the lock is.
pub(crate) fn stopped_by_jobs(data: &Path) -> Vec<&'static str> {
    let journals = JOBS.map(|job| Path::new(common::journal(job)));
    stopped_by(&journals, &data.join("installer/recovery.lock"))
}
fn stopped_by(journals: &[&Path], lock: &Path) -> Vec<&'static str> {
    let named: Vec<&str> = journals
        .iter()
        .flat_map(|path| named_in(&common::json(path, JOURNAL_LIMIT)))
        .collect();
    // The lock is looked at only when a journal is there: looking takes it for an instant.
    if named.is_empty() || !assist::held(lock) {
        return vec![];
    }
    named
}
/// The apps a journal names: an update and the monthly check by the app ("models"), the
/// backups by the Compose services they stopped. Only the service that is the app itself
/// counts (Immich's server, not its machine learning).
fn named_in(journal: &Value) -> Vec<&'static str> {
    let listed = |key: &str| journal[key].as_array().into_iter().flatten();
    let services: Vec<&str> = listed("containers")
        .filter_map(|row| row["service"].as_str())
        .chain(listed("services").filter_map(Value::as_str))
        .collect();
    APPS.iter()
        .map(|app| app.0)
        .filter(|app| {
            journal["models"][*app].is_object() || services.contains(&compose_service(app))
        })
        .collect()
}
/// Marks the apps that are down because a job stopped them (PAUSED), and returns every app
/// that is down, for the next reading (`previous`): when a job was last seen to have it
/// stopped, or null for one reported as stopped.
pub(crate) fn mark(apps: &mut Value, previous: &Value, by_jobs: &[&str], now: f64) -> Value {
    let mut down = Map::new();
    for app in apps.as_array_mut().into_iter().flatten() {
        if !DOWN.contains(&app["state"].as_str().unwrap_or("")) {
            continue;
        }
        let id = app["id"].as_str().unwrap_or("").to_string();
        let paused = paused_at(previous.get(&id), by_jobs.contains(&id.as_str()), now);
        app[PAUSED] = json!(paused.is_some());
        down.insert(id, json!(paused));
    }
    Value::Object(down)
}
/// When a job was last seen to have an app stopped, while that excuses it. `before`: what
/// the last reading kept of it (none: the app was not down then).
fn paused_at(before: Option<&Value>, by_job: bool, now: f64) -> Option<f64> {
    // Reported before this job began: it stays reported until it runs again.
    if before.is_some_and(Value::is_null) {
        return None;
    }
    if by_job {
        return Some(now);
    }
    before?
        .as_f64()
        .filter(|at| (0.0..=SETTLE).contains(&(now - at)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit;
    use std::fs;

    #[test]
    fn a_job_is_at_work_while_its_journal_names_the_app_and_the_lock_is_held() {
        let root = testkit::temp_dir().join(format!("neko-job-pause-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let (journal, lock) = (root.join("journal.json"), root.join("recovery.lock"));
        let none = root.join("none.json");
        let stopped = || stopped_by(&[&none, &journal], &lock);

        // The lock alone (a job at work with the apps running) excuses no app.
        let held = testkit::lock_now(&lock);
        assert!(stopped().is_empty());
        for (written, apps) in [
            (
                json!({"containers": [{"service": "sonarr"}, {"service": "jellyfin"}]}),
                vec!["jellyfin", "sonarr"],
            ),
            (
                json!({"models": {"immich": {"services": {}}}}),
                vec!["immich"],
            ),
            (
                json!({"containers": [{"service": "immich-server"}]}),
                vec!["immich"],
            ),
            // Immich's server was down before the backup: only the other part was stopped.
            (
                json!({"containers": [{"service": "immich-machine-learning"}]}),
                vec![],
            ),
            (json!({"services": ["immich-server"]}), vec!["immich"]),
        ] {
            fs::write(&journal, written.to_string()).unwrap();
            let mut found = stopped();
            found.sort_unstable();
            assert_eq!(found, apps, "{written}");
        }
        // The job ended and left its journal: an app it could not start is a real alert.
        drop(held);
        testkit::until_free(&lock);
        assert!(stopped().is_empty());
        fs::remove_dir_all(&root).unwrap();
    }
    #[test]
    fn every_job_named_here_keeps_a_journal() {
        for job in JOBS {
            assert!(common::journal(job).ends_with(".json"), "{job}");
        }
    }
    /// The alerts of one reading with Sonarr in `state`; `down` is kept between readings.
    fn read(state: &str, down: &mut Value, by_jobs: &[&str], now: f64) -> usize {
        let mut apps = json!([{"id": "sonarr", "name": "Sonarr", "state": state}]);
        *down = mark(&mut apps, down, by_jobs, now);
        let shown = crate::collect::alerts(&json!({ "applications": apps }));
        shown.as_array().unwrap().len()
    }
    #[test]
    fn an_app_a_job_stopped_is_an_alert_only_when_it_stays_down_after_the_job() {
        let mut down = Value::Null;
        for state in DOWN {
            assert_eq!(read(state, &mut down, &["sonarr"], 1000.0), 0, "{state}");
        }
        // The job ended: a moment to settle, then an alert as before.
        assert_eq!(read("exited", &mut down, &[], 1000.0 + SETTLE), 0);
        assert_eq!(read("exited", &mut down, &[], 1001.0 + SETTLE), 1);
        // A later job does not take back what was reported.
        assert_eq!(read("exited", &mut down, &["sonarr"], 1200.0), 1);
        // Once it has run again, the next job that stops it is no alert.
        assert_eq!(read("running", &mut down, &[], 1260.0), 0);
        assert_eq!(read("exited", &mut down, &["sonarr"], 1320.0), 0);
    }
    #[test]
    fn an_app_no_job_stopped_is_an_alert_at_once() {
        let mut down = Value::Null;
        assert_eq!(read("exited", &mut down, &[], 1000.0), 1);
        // Another app's job excuses only that app, and a crash loop is always real.
        let mut down = Value::Null;
        assert_eq!(read("exited", &mut down, &["radarr"], 1000.0), 1);
        let mut down = Value::Null;
        assert_eq!(read("restarting", &mut down, &["sonarr"], 1000.0), 1);
    }
}
