//! Stopping apps so that their files can be copied. An app Docker had to end by force may
//! have been in the middle of a write, so a copy is taken only after a clean stop.
//!
//! An app ended by force at the limit gets one second try: it is started, waited for until
//! it answers, and stopped again. Most media apps' images check the app's port once a
//! second as they start, about 300 times. When a slow server took longer, that start-up
//! never finishes and holds what a stop needs: the app runs and answers, but every stop
//! hangs until Docker ends it. A new start, answered in time, stops in a few seconds.
//!
//! After a slow start of the whole server, most media apps can be like that at once. So
//! they are stopped together and get their second try together, which keeps them away for
//! about ten minutes at most.
use crate::{
    app_snapshot::named,
    common::{self, Error, Result},
    drive_return, media,
};
use serde_json::Value;
use std::{
    thread,
    time::{Duration, Instant},
};

/// Seconds an app gets to stop, as `docker stop --time` takes them: on a slow server a big
/// Jellyfin or Arr database takes longer than half a minute to close.
pub(crate) const STOP_LIMIT: &str = "120";
/// Seconds the started apps get to answer. With `SETTLE_SECS` it stays below the 300 checks
/// of their images: an app that takes longer cannot stop cleanly again.
const COME_UP_SECS: u64 = 270;
/// Seconds between the last app's first answer and the second stop. The image looks at the
/// port once a second and only then finishes its start-up; a stop before that hangs too.
const SETTLE_SECS: u64 = 15;
/// Seconds between two looks at an app that is starting.
const LOOK_SECS: u64 = 3;
/// The exit code of a container ended by force (SIGKILL).
const ENDED_BY_FORCE: i64 = 137;

/// How an app is after it was stopped. Only after `Clean` may its files be copied.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Ending {
    Clean,
    StillRunning,
    /// Docker saw it run out of memory. It gets no second try: it would run into the same
    /// limit, on a server that is short of memory already.
    OutOfMemory,
    Killed,
    /// Ended by force again, after the second try.
    KilledTwice,
    /// Ended by force, then started for the second try, and it did not answer in time.
    NeverCameUp,
}

/// An app's name and its container's ID.
pub(crate) type App<'a> = (&'a str, &'a str);

/// What stopping needs from Docker (the tests give a stand-in).
pub(crate) trait Control {
    /// Stops all of `ids` at the same time.
    fn stop(&self, ids: &[&str]) -> Result<()>;
    fn start(&self, id: &str) -> Result<()>;
    /// The container's "State", as `docker inspect` gives it.
    fn state(&self, id: &str) -> Result<Value>;
    /// Waits until every started app answers: the first that stopped instead or did not
    /// answer in time, or None when all do.
    fn not_up<'a>(&self, apps: &[App<'a>]) -> Option<App<'a>>;
    /// Called when the apps started for their second try are about to be stopped again.
    fn before_second_stop(&self) -> Result<()>;
}

/// The real Docker, asked with the job's own `docker` command.
pub(crate) struct Docker<'a> {
    pub docker: fn(&[&str]) -> Result<String>,
    pub before_second_stop: &'a dyn Fn() -> Result<()>,
}
impl Control for Docker<'_> {
    fn stop(&self, ids: &[&str]) -> Result<()> {
        // Docker waits for all the containers of one command at the same time.
        let mut command = vec!["stop", "--time", STOP_LIMIT];
        command.extend_from_slice(ids);
        (self.docker)(&command).map(drop)
    }
    fn start(&self, id: &str) -> Result<()> {
        // A drive move or Drives change left unfinished keeps the apps stopped on purpose.
        if let Some(job) = drive_return::drives_job() {
            return Err(Error::new(&job));
        }
        (self.docker)(&["start", id]).map(drop)
    }
    fn state(&self, id: &str) -> Result<Value> {
        let found: Value = serde_json::from_str(&(self.docker)(&["inspect", id])?)?;
        let state = found[0]["State"].clone();
        if state.is_null() {
            return Err(Error::new("Docker doesn't know this container any more"));
        }
        Ok(state)
    }
    fn not_up<'a>(&self, apps: &[App<'a>]) -> Option<App<'a>> {
        let deadline = Instant::now() + Duration::from_secs(COME_UP_SECS);
        let late = apps.iter().find(|app| !self.comes_up(app, deadline));
        if late.is_none() {
            thread::sleep(Duration::from_secs(SETTLE_SECS));
        }
        late.copied()
    }
    fn before_second_stop(&self) -> Result<()> {
        (self.before_second_stop)()
    }
}

impl Docker<'_> {
    /// Waits until the app answers: false when it stopped or `deadline` passed.
    fn comes_up(&self, (app, id): &App<'_>, deadline: Instant) -> bool {
        let answers = || common::app_port(app).and_then(media::answers).is_some();
        loop {
            // Docker too busy to say (just after a start) is asked again.
            let seen = self
                .state(id)
                .map_or(Look::Waiting, |state| look(&state, answers));
            match seen {
                Look::Up => return true,
                Look::Stopped => return false,
                Look::Waiting if Instant::now() >= deadline => return false,
                Look::Waiting => thread::sleep(Duration::from_secs(LOOK_SECS)),
            }
        }
    }
}

/// One look at an app that was started.
#[derive(Debug, PartialEq)]
enum Look {
    Up,
    Waiting,
    Stopped,
}
/// From the container's `state` and whether the app answers on its web address. A failed
/// health check is waited on: on a slow server the first ones come before the app is ready.
fn look(state: &Value, answers: impl FnOnce() -> bool) -> Look {
    if state["Restarting"] == true {
        return Look::Waiting;
    }
    if state["Running"] != true {
        return Look::Stopped;
    }
    let healthy = state["Health"]["Status"]
        .as_str()
        .is_none_or(|status| status == "healthy");
    if healthy && answers() {
        Look::Up
    } else {
        Look::Waiting
    }
}

/// How the container of `state` ended.
pub(crate) fn ending(state: &Value) -> Ending {
    if state["Running"] == true {
        Ending::StillRunning
    } else if state["OOMKilled"] == true {
        Ending::OutOfMemory
    } else if state["ExitCode"] == ENDED_BY_FORCE {
        Ending::Killed
    } else {
        Ending::Clean
    }
}

/// Stops all of `apps`, then gives those that were ended by force their second try, with
/// the others stopped. Returns the first app that did not stop cleanly in the end, and how;
/// None when all did.
pub(crate) fn stop_all<'a>(
    ctl: &dyn Control,
    apps: &[App<'a>],
) -> Result<Option<(&'a str, Ending)>> {
    if apps.is_empty() {
        return Ok(None);
    }
    stop_together(ctl, apps)?;
    let mut killed = vec![];
    for (app, id) in apps {
        match ending(&named(app, ctl.state(id))?) {
            Ending::Clean => {}
            Ending::Killed => killed.push((*app, *id)),
            // Nothing a second try would change, so no other app gets one either.
            hopeless => return Ok(Some((*app, hopeless))),
        }
    }
    if killed.is_empty() {
        return Ok(None);
    }
    second_try(ctl, &killed)
}
/// Starts `apps`, which were ended by force, and stops them once more when all answer.
fn second_try<'a>(ctl: &dyn Control, apps: &[App<'a>]) -> Result<Option<(&'a str, Ending)>> {
    for (app, id) in apps {
        named(app, ctl.start(id))?;
    }
    if let Some((app, _)) = ctl.not_up(apps) {
        return Ok(Some((app, Ending::NeverCameUp)));
    }
    ctl.before_second_stop()?;
    stop_together(ctl, apps)?;
    for (app, id) in apps {
        match ending(&named(app, ctl.state(id))?) {
            Ending::Clean => {}
            Ending::Killed => return Ok(Some((*app, Ending::KilledTwice))),
            other => return Ok(Some((*app, other))),
        }
    }
    Ok(None)
}
/// Stops all of `apps` at the same time: no media app needs another one to stop cleanly.
/// Docker's refusal is said of the app it could not stop.
fn stop_together(ctl: &dyn Control, apps: &[App<'_>]) -> Result<()> {
    let Err(refused) = ctl.stop(&ids(apps)) else {
        return Ok(());
    };
    let stopped = |id: &str| {
        ctl.state(id)
            .is_ok_and(|state| ending(&state) != Ending::StillRunning)
    };
    match apps.iter().find(|(_, id)| !stopped(id)) {
        Some((app, _)) => named(app, Err(refused)),
        None => Err(refused),
    }
}
fn ids<'a>(apps: &[App<'a>]) -> Vec<&'a str> {
    apps.iter().map(|(_, id)| *id).collect()
}

/// A Docker for the tests: each stop of a container ends as the test says.
#[cfg(test)]
pub(crate) mod fake {
    use super::*;
    use serde_json::json;
    use std::{cell::RefCell, collections::BTreeMap};

    pub(crate) fn clean() -> Value {
        json!({"Running": false, "ExitCode": 0, "OOMKilled": false})
    }
    pub(crate) fn killed() -> Value {
        json!({"Running": false, "ExitCode": 137, "OOMKilled": false})
    }
    pub(crate) fn out_of_memory() -> Value {
        json!({"Running": false, "ExitCode": 137, "OOMKilled": true})
    }
    #[derive(Default)]
    pub(crate) struct FakeDocker {
        /// The state after each stop of a container, by its ID; clean when none is left.
        pub endings: RefCell<BTreeMap<String, Vec<Value>>>,
        pub states: RefCell<BTreeMap<String, Value>>,
        /// Containers Docker refuses to stop.
        pub stuck: Vec<String>,
        /// Containers that never answer after a start.
        pub silent: Vec<String>,
        /// Everything asked of it, in order.
        pub asked: RefCell<Vec<String>>,
    }
    impl FakeDocker {
        /// `endings`: a container's ID and how each of its stops ends.
        pub(crate) fn ending(endings: &[(&str, &[Value])]) -> Self {
            let rows = endings
                .iter()
                .map(|(id, all)| (id.to_string(), all.to_vec()));
            FakeDocker {
                endings: RefCell::new(rows.collect()),
                ..Default::default()
            }
        }
        pub(crate) fn asked(&self) -> Vec<String> {
            self.asked.borrow().clone()
        }
        fn note(&self, what: &str, ids: &[&str]) {
            let asked = format!("{what} {}", ids.join(" "));
            self.asked.borrow_mut().push(asked);
        }
    }
    impl Control for FakeDocker {
        fn stop(&self, ids: &[&str]) -> Result<()> {
            self.note("stop", ids);
            for id in ids {
                if self.stuck.iter().any(|stuck| stuck == id) {
                    let running = json!({"Running": true});
                    self.states.borrow_mut().insert(id.to_string(), running);
                    continue;
                }
                let mut endings = self.endings.borrow_mut();
                let state = match endings.get_mut(*id) {
                    Some(left) if !left.is_empty() => left.remove(0),
                    _ => clean(),
                };
                self.states.borrow_mut().insert(id.to_string(), state);
            }
            match self.stuck.is_empty() {
                true => Ok(()),
                false => Err(Error::new("Docker refused")),
            }
        }
        fn start(&self, id: &str) -> Result<()> {
            self.note("start", &[id]);
            let running = json!({"Running": true});
            self.states.borrow_mut().insert(id.to_string(), running);
            Ok(())
        }
        fn state(&self, id: &str) -> Result<Value> {
            let states = self.states.borrow();
            let known = states.get(id).cloned();
            known.ok_or_else(|| Error::new("Docker doesn't know this container any more"))
        }
        fn not_up<'a>(&self, apps: &[App<'a>]) -> Option<App<'a>> {
            self.note("wait for", &ids(apps));
            let silent = |id: &str| self.silent.iter().any(|silent| silent == id);
            apps.iter().find(|(_, id)| silent(id)).copied()
        }
        fn before_second_stop(&self) -> Result<()> {
            self.asked.borrow_mut().push("note".to_string());
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{fake::*, *};
    use serde_json::json;

    const APPS: [(&str, &str); 3] = [("sonarr", "s"), ("bazarr", "b"), ("radarr", "r")];

    fn stopped(docker: &FakeDocker) -> Option<(&'static str, Ending)> {
        stop_all(docker, &APPS).unwrap()
    }

    #[test]
    fn apps_that_stop_cleanly_are_stopped_once_and_never_started() {
        let docker = FakeDocker::default();
        assert_eq!(stopped(&docker), None);
        assert_eq!(docker.asked(), ["stop s b r"]);
        // No app at all: Docker is not asked to stop nothing, which it refuses.
        let docker = FakeDocker::default();
        assert_eq!(stop_all(&docker, &[]).unwrap(), None);
        assert!(docker.asked().is_empty());
    }
    #[test]
    fn an_app_ended_by_force_gets_one_second_try_while_the_others_stay_stopped() {
        let docker = FakeDocker::ending(&[("b", &[killed(), clean()])]);
        assert_eq!(stopped(&docker), None);
        let asked = ["stop s b r", "start b", "wait for b", "note", "stop b"];
        assert_eq!(docker.asked(), asked);
    }
    #[test]
    fn apps_ended_by_force_get_their_second_try_together() {
        let docker = FakeDocker::ending(&[("s", &[killed()]), ("r", &[killed()])]);
        assert_eq!(stopped(&docker), None);
        let asked = ["start s", "start r", "wait for s r", "note", "stop s r"];
        assert_eq!(docker.asked()[1..], asked);
    }
    #[test]
    fn an_app_ended_by_force_twice_is_given_up() {
        let docker = FakeDocker::ending(&[
            ("s", &[killed(), clean()]),
            ("b", &[killed(), killed(), clean()]),
        ]);
        assert_eq!(stopped(&docker), Some(("bazarr", Ending::KilledTwice)));
        assert_eq!(docker.asked().last().unwrap(), "stop s b");
        assert_eq!(docker.asked().len(), 6);
    }
    #[test]
    fn an_app_that_does_not_come_up_is_given_up() {
        let mut docker = FakeDocker::ending(&[("s", &[killed()]), ("b", &[killed()])]);
        docker.silent.push("b".to_string());
        assert_eq!(stopped(&docker), Some(("bazarr", Ending::NeverCameUp)));
        assert_eq!(docker.asked().last().unwrap(), "wait for s b");
    }
    #[test]
    fn an_app_docker_could_not_stop_is_named() {
        let docker = FakeDocker {
            stuck: vec!["b".to_string()],
            ..Default::default()
        };
        let error = stop_all(&docker, &APPS).unwrap_err();
        assert_eq!(error.to_string(), "Bazarr: Docker refused");
    }
    /// The app would only run into the same limit again, and no other app is started for a
    /// copy that is not made anyway.
    #[test]
    fn an_app_out_of_memory_gets_no_second_try_and_neither_do_the_others() {
        let docker = FakeDocker::ending(&[("s", &[killed()]), ("r", &[out_of_memory()])]);
        assert_eq!(stopped(&docker), Some(("radarr", Ending::OutOfMemory)));
        assert_eq!(docker.asked(), ["stop s b r"]);
    }
    #[test]
    fn dockers_state_tells_how_an_app_ended() {
        assert_eq!(ending(&clean()), Ending::Clean);
        assert_eq!(ending(&killed()), Ending::Killed);
        assert_eq!(ending(&out_of_memory()), Ending::OutOfMemory);
        assert_eq!(ending(&json!({"Running": true})), Ending::StillRunning);
        // An app that ends with an error of its own after a stop closed its files itself.
        assert_eq!(ending(&json!({"ExitCode": 143})), Ending::Clean);
    }
    #[test]
    fn an_app_is_up_once_it_runs_is_healthy_and_answers() {
        let state = |health: Value| json!({"Running": true, "Health": health});
        let healthy = state(json!({"Status": "healthy"}));
        assert_eq!(look(&healthy, || true), Look::Up);
        assert_eq!(look(&state(Value::Null), || true), Look::Up);
        assert_eq!(look(&state(Value::Null), || false), Look::Waiting);
        for status in ["starting", "unhealthy"] {
            let not_yet = state(json!({ "Status": status }));
            assert_eq!(look(&not_yet, || true), Look::Waiting);
        }
        let restarting = json!({"Running": true, "Restarting": true});
        assert_eq!(look(&restarting, || true), Look::Waiting);
        assert_eq!(look(&json!({"Running": false}), || true), Look::Stopped);
    }
    /// Every media app ended by force once, each step at its limit: they are away for about
    /// ten minutes, and the nightly app backup's own limit (6 hours, of which it may wait 3
    /// for another task) hardly notices.
    #[test]
    fn a_second_try_for_every_app_is_over_in_ten_minutes() {
        const MINUTE: u64 = 60;
        let stop: u64 = STOP_LIMIT.parse().unwrap();
        assert!(2 * stop + COME_UP_SECS + SETTLE_SECS < 10 * MINUTE);
        let unit = include_str!("../../modules/app_backup.py");
        assert!(unit.contains("TimeoutStartSec=6h"));
    }
    /// The images check the port 300 times, a second apart; a start that took longer hangs
    /// at its stop again.
    #[test]
    fn the_wait_for_an_app_ends_before_its_image_gives_up() {
        const IMAGE_GIVES_UP_SECS: u64 = 300;
        const { assert!(COME_UP_SECS + SETTLE_SECS < IMAGE_GIVES_UP_SECS) };
    }
    #[test]
    fn a_second_try_never_starts_an_app_a_drives_job_keeps_stopped() {
        let source = include_str!("clean_stop.rs");
        let real = &source[source.find("impl Control for Docker<'_>").unwrap()..];
        let start = &real[real.find("fn start(").unwrap()..];
        assert!(start.find("drives_job()").unwrap() < start.find("\"start\"").unwrap());
    }
}
