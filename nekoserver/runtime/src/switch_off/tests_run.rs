//! The preparation from its start to its end, and ended by force at every step.
use super::{
    note::{Ask, Note, Phase, Power, Saved},
    testkit::Fake,
    *,
};

const HOUR: f64 = 3600.0;
/// Longer than any preparation of these tests is.
const LATER: f64 = 130.0;

/// A server that is ready, switched off a moment later.
fn switched_off(name: &str) -> Fake {
    let server = Fake::new(name);
    server.press(LATER, Ask::Power(Power::Off));
    assert!(!server.run(), "the power is gone");
    server
}

#[test]
fn everything_closes_in_order_and_is_written_out_before_it_is_safe() {
    let server = switched_off("order");
    assert_eq!(server.note().phase(), Phase::Going);
    let order = [
        "stop nekoserver-app-backup.timer",
        "close qbittorrent-qbittorrent",
        "close immich-immich-server",
        "close immich-database",
        "stop smb.service",
        "stop nekoserver-gateway-lan.service",
        "stop docker.service",
        "write out /ssd",
        "write out /hdd",
        "write out /",
        "poweroff",
    ];
    let at = order.map(|step| server.position(step));
    assert!(at.is_sorted(), "{:?}", server.done.borrow());
    // The page, the readings and the check-ins go on.
    for unit in [
        "nekoserver-control.service",
        "nekoserver-heartbeat.timer",
        "nekoserver-dashboard-collect.timer",
    ] {
        assert!(!server.did(&format!("stop {unit}")), "{unit}");
    }
}
#[test]
fn a_restart_is_a_restart() {
    let server = Fake::new("restart");
    server.press(LATER, Ask::Power(Power::Restart));
    assert!(!server.run());
    assert!(server.did("reboot") && !server.did("poweroff"));
}
/// Nobody switches the server off: the apps are back after two hours, and what their owner
/// had stopped stays stopped.
#[test]
fn after_two_hours_everything_starts_again() {
    let server = Fake::new("time-up");
    assert!(server.run());
    server.everything_runs().unwrap();
    let hours = (server.up.get() - 100.0) / HOUR;
    assert!((2.0..2.1).contains(&hours), "{hours}");
    let last = server.last();
    assert_eq!(
        (&last["why"], &last["state"]),
        (&json!("time_up"), &json!("running"))
    );
    assert!(server.position("run immich-database") < server.position("run immich-immich-server"));
    // No backup may find an app closed.
    let timer = server.position("start nekoserver-app-backup.timer");
    assert!(server.position("run immich-immich-server") < timer);
}
#[test]
fn two_more_hours_are_two_more_hours_as_often_as_wanted() {
    let server = Fake::new("longer");
    for hours in [1.0, 3.0, 5.0] {
        server.press(hours * HOUR, Ask::Longer);
    }
    assert!(server.run());
    let hours = (server.up.get() - 100.0) / HOUR;
    assert!((8.0..8.1).contains(&hours), "{hours}");
    server.everything_runs().unwrap();
}
/// The end is a time, not a countdown of the program: ended and started again, it does not
/// make the pause any longer.
#[test]
fn a_restarted_program_keeps_the_same_end() {
    let server = Fake::new("same-end");
    server.dies_after.set(Some(3000));
    assert!(!server.run());
    assert_eq!(server.note().phase(), Phase::Ready);
    let ends = server.note().number("ends");
    server.dies_after.set(Some(100));
    assert!(!server.run());
    assert_eq!(server.note().number("ends"), ends);
    server.dies_after.set(None);
    assert!(server.run());
    assert!((server.up.get() - ends.unwrap()).abs() < 60.0);
    server.everything_runs().unwrap();
}
/// SIGKILL at every question the program puts to the server, then systemd starts it again.
#[test]
fn ended_by_force_at_any_step_it_still_ends_with_everything_running() {
    let whole = Fake::new("kill-count");
    whole.press(LATER, Ask::Start);
    whole.dies_after.set(Some(usize::MAX));
    assert!(whole.run());
    let steps = usize::MAX - whole.dies_after.get().unwrap();
    assert!(steps > 60, "{steps}");
    for step in 0..steps {
        let server = Fake::new("kill");
        server.press(LATER, Ask::Start);
        server.dies_after.set(Some(step));
        assert!(!server.run(), "step {step}");
        server.dies_after.set(None);
        assert!(server.run(), "step {step}");
        let end = server.everything_runs();
        assert_eq!(end, Ok(()), "step {step}: {:?}", server.done.borrow());
    }
}
/// The same, with the power gone at that moment: the next start of the server finishes it.
#[test]
fn no_phase_survives_a_restart() {
    for step in 0..140 {
        let server = Fake::new("power-cut");
        server.press(LATER, Ask::Power(Power::Off));
        server.dies_after.set(Some(step));
        server.run();
        server.starts_again(600.0);
        assert!(server.lives(|| after::finish(&server, &server.files, &|| false)));
        let end = server.everything_runs();
        assert_eq!(end, Ok(()), "step {step}: {:?}", server.done.borrow());
    }
}
#[test]
fn ended_by_force_again_and_again_it_only_starts_everything() {
    let server = Fake::new("tries");
    server
        .tasks
        .borrow_mut()
        .push(("nekoserver-photo-backup.service".into(), 1e9));
    for _ in 0..3 {
        server.dies_after.set(Some(40));
        assert!(!server.run());
    }
    server.dies_after.set(None);
    assert!(server.run());
    assert_eq!(server.last()["why"], "failed");
    server.everything_runs().unwrap();
}

/// A backup is waited for, however long it takes, and named; nothing stops it.
#[test]
fn a_running_job_is_waited_for_and_never_stopped() {
    let server = Fake::new("waits");
    let task = "nekoserver-photo-backup.service";
    server.tasks.borrow_mut().push((task.into(), 5.0 * HOUR));
    server.dies_after.set(Some(500));
    assert!(!server.run());
    let note = server.note();
    assert_eq!(note.phase(), Phase::Waiting);
    let said = note.value("waits")["said"].as_str().unwrap();
    assert!(said.contains(common::job_name("external")), "{said}");
    // The USB copy never touches qBittorrent, so the downloads are closed already.
    assert!(server.did("close qbittorrent-qbittorrent") && !server.did("close jellyfin-jellyfin"));
    server.dies_after.set(None);
    assert!(server.run());
    assert!(server.up.get() > 7.0 * HOUR);
    assert!(!server.did(&format!("stop {task}")));
    server.everything_runs().unwrap();
}
#[test]
fn the_monthly_check_keeps_every_app_it_looks_at() {
    let server = Fake::new("monthly");
    let task = "nekoserver-maintenance.service";
    server.tasks.borrow_mut().push((task.into(), HOUR));
    server.dies_after.set(Some(500));
    assert!(!server.run());
    assert!(!server.did("close qbittorrent-qbittorrent"));
}
#[test]
fn a_task_that_never_ends_is_not_waited_for_for_ever() {
    let server = Fake::new("too-long");
    server
        .tasks
        .borrow_mut()
        .push(("nekoserver-photo-backup.service".into(), 1e9));
    assert!(server.run());
    let last = server.last();
    assert_eq!(last["why"], "too_long");
    assert!(last["reason"]
        .as_str()
        .unwrap()
        .contains(common::job_name("external")));
    assert!(!server.did("close jellyfin-jellyfin"));
    server.everything_runs().unwrap();
}
#[test]
fn a_family_members_backup_is_waited_for_and_then_only_said() {
    let server = Fake::new("family");
    server.family_until.set(1e9);
    server.press(LATER + FAMILY_WAIT, Ask::Power(Power::Off));
    assert!(!server.run());
    assert_eq!(server.note().text("family"), "Amy's backup.");
    assert!(server.up.get() > FAMILY_WAIT);
}
#[test]
fn a_lock_held_by_someone_else_is_waited_for() {
    let server = Fake::new("locked");
    server.locked.set(true);
    server.dies_after.set(Some(200));
    assert!(!server.run());
    assert_eq!(server.note().phase(), Phase::Waiting);
    assert!(!server.did("close jellyfin-jellyfin"));
    // Its locks went with the program that was ended: another task has one now.
    let closed = Fake::new("lock-lost");
    closed.dies_after.set(Some(3000));
    assert!(!closed.run());
    assert_eq!(closed.note().phase(), Phase::Ready);
    closed.dies_after.set(None);
    closed.locked.set(true);
    assert!(closed.run());
    assert_eq!(closed.last()["why"], "failed");
    closed.everything_runs().unwrap();
}

/// Cancel, while it waits, while it closes the apps, and once it is ready.
#[test]
fn start_everything_again_works_in_every_phase() {
    for (name, at) in [("cancel-waiting", 200.0), ("cancel-ready", 900.0)] {
        let server = Fake::new(name);
        let task = ("nekoserver-photo-backup.service".to_string(), 600.0);
        server.tasks.borrow_mut().push(task);
        server.press(at, Ask::Start);
        assert!(server.run());
        assert_eq!(server.last()["why"], "asked", "{name}");
        assert!(server.up.get() < at + 60.0, "{name}: {}", server.up.get());
        server.everything_runs().unwrap();
    }
    let server = Fake::new("cancel-closing");
    let mut note = Note::new("ab", "boot-1", 0.0, 0.0);
    note.turn(Phase::Closing);
    note.save(&server.files.note).unwrap();
    note::write_ask(&server.files.ask, "ab", Ask::Start).unwrap();
    assert!(server.run());
    assert!(!server.did("stop docker.service"));
    server.everything_runs().unwrap();
}
/// "Safe" needs every one of these; with one missing the apps run again and the page says
/// why.
#[test]
fn safe_is_said_only_when_every_condition_holds() {
    type Breaks = fn(&Fake);
    let cases: [(&str, Breaks); 5] = [
        ("an app that does not close", |s| {
            s.stuck.borrow_mut().push("jellyfin-jellyfin".into())
        }),
        ("a database that does not close", |s| {
            s.stuck.borrow_mut().push("immich-database".into())
        }),
        ("Docker that does not stop", |s| {
            s.stubborn.borrow_mut().push(DOCKER.into())
        }),
        ("a timer that does not stop", |s| {
            s.stubborn
                .borrow_mut()
                .push("nekoserver-app-backup.timer".into())
        }),
        ("a drive that can't save", |s| {
            s.full.borrow_mut().push("/hdd".into())
        }),
    ];
    for (case, breaks) in cases {
        let server = Fake::new("unsafe");
        breaks(&server);
        server.press(LATER, Ask::Power(Power::Off));
        assert!(server.run(), "{case}");
        assert!(!server.did("poweroff"), "{case}");
        assert!(server.up.get() < LATER, "{case}: never ready");
        assert_eq!(server.last()["why"], "failed", "{case}");
        assert_ne!(server.last()["reason"], "", "{case}");
        assert_eq!(server.everything_runs(), Ok(()), "{case}");
    }
}
#[test]
fn an_app_ended_by_force_is_said_and_holds_nothing_up() {
    let server = Fake::new("forced");
    server.killed.borrow_mut().push("jellyfin-jellyfin".into());
    server.press(LATER, Ask::Power(Power::Off));
    assert!(!server.run());
    assert_eq!(server.note().names("forced"), ["Jellyfin"]);
}
#[test]
fn a_drive_pulled_out_too_early_is_said() {
    let server = Fake::new("pulled");
    server.away.borrow_mut().push("/hdd".into());
    server.press(LATER, Ask::Power(Power::Off));
    assert!(!server.run());
    assert_eq!(server.note().names("unplugged"), ["Media drive"]);
}
/// Its program is gone while the server should go off, and a person wants the apps back: the
/// server is not told to switch off once more.
#[test]
fn the_apps_wanted_back_are_never_answered_with_a_switch_off() {
    let server = Fake::new("going-back");
    let mut note = Note::new("ab", "boot-1", 0.0, 0.0);
    note.turn(Phase::Going);
    note.set("asked", Power::Off.word());
    note.set("going_since", 100.0);
    note.save(&server.files.note).unwrap();
    note::write_ask(&server.files.ask, "ab", Ask::Start).unwrap();
    assert!(server.run());
    assert!(!server.did("poweroff"));
}
#[test]
fn a_server_that_does_not_switch_off_gets_its_apps_back() {
    let server = Fake::new("still-on");
    server.obeys.set(false);
    server.press(LATER, Ask::Power(Power::Off));
    assert!(server.run());
    assert_eq!(server.last()["why"], "still_on");
    server.everything_runs().unwrap();
}
/// One app does not start: every other one runs, nothing is held any more, and the button
/// (or the next start) tries that one again.
#[test]
fn an_app_that_does_not_start_is_left_with_a_button() {
    let server = Fake::new("left");
    server
        .broken
        .borrow_mut()
        .push("immich-immich-server".into());
    server.press(LATER, Ask::Start);
    assert!(server.run());
    assert_eq!(server.last()["left"], json!(["Immich"]));
    assert_eq!(server.last()["left_ids"], json!(["immich"]));
    assert_eq!(server.note().phase(), Phase::Left);
    assert!(!at_work(&server.files, &|| true), "nothing is held");
    assert!(server.did("start nekoserver-app-backup.timer"));
    server.broken.borrow_mut().clear();
    assert!(server.run());
    server.everything_runs().unwrap();
}
/// A note nobody can read, in the middle of a pause: every app that is meant to run runs.
#[test]
fn a_damaged_note_still_starts_every_app() {
    let server = Fake::new("damaged");
    server.dies_after.set(Some(3000));
    assert!(!server.run());
    server.dies_after.set(None);
    std::fs::write(&server.files.note, "{").unwrap();
    server.systemctl("start", DOCKER);
    assert!(server.run());
    let docker = server.docker.borrow();
    assert!(docker.values().all(|one| one["State"]["Running"] == true));
    assert_eq!(Note::read(&server.files.note), Saved::Nothing);
    assert!(server.did("start multi-user.target") && server.did("start timers.target"));
}
/// A note alone never holds the server: without its program, nothing waits for it.
#[test]
fn the_server_is_held_only_while_the_program_is_there() {
    let server = Fake::new("held");
    assert!(!at_work(&server.files, &|| true));
    let mut note = Note::new("ab", "boot-1", 0.0, 0.0);
    for (phase, held) in [
        (Phase::Waiting, true),
        (Phase::Ready, true),
        (Phase::Starting, true),
        (Phase::Left, false),
    ] {
        note.turn(phase);
        note.save(&server.files.note).unwrap();
        assert_eq!(at_work(&server.files, &|| true), held, "{phase:?}");
        assert!(!at_work(&server.files, &|| false), "{phase:?}");
        // The return of a drive is itself waited for at first, so it does not wait then.
        let drive_waits = held && phase != Phase::Waiting;
        assert_eq!(closed(&server.files, &|| true), drive_waits, "{phase:?}");
    }
}
/// The operation lock is not held while tasks are waited for: a backup in line for its own
/// lock gives way to that one for hours, and this would wait for that backup.
#[test]
fn a_backup_in_line_is_not_made_to_wait() {
    let source = include_str!("../switch_off.rs");
    let body = &source[source.find("fn wait_for_tasks(").unwrap()..];
    let body = &body[..body.find("\n    }\n").unwrap()];
    let looked = body.find("self.task_at_work()?").unwrap();
    let held = body.find("self.machine.hold()?").unwrap();
    let again = body.find("self.services_at_work()?.is_none()").unwrap();
    assert!(looked < held && held < again);
}
