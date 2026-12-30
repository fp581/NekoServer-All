//! The start after it: the drives, the apps, and what the alerts leave out meanwhile.
use super::{
    after::{alerts, explains, finish, Pause, APPS_LEFT, NOT_READY},
    note::{Ask, Note, Phase, Power, Saved},
    testkit::{disk, Fake},
};
use serde_json::{json, Value};

/// Switched off on purpose, and off now.
fn off(name: &str) -> Fake {
    let server = Fake::new(name);
    server.press(130.0, Ask::Power(Power::Off));
    assert!(!server.run());
    server
}
fn starts(server: &Fake) {
    assert!(server.lives(|| finish(server, &server.files, &|| false)));
}

#[test]
fn after_a_switch_off_everything_runs_and_the_time_off_is_said() {
    let server = off("fine");
    server.starts_again(47.0 * 60.0);
    starts(&server);
    server.everything_runs().unwrap();
    let last = server.last();
    assert_eq!(
        (&last["state"], &last["planned"]),
        (&json!("running"), &json!(true))
    );
    assert_eq!(last["apps"], json!({"total": 3, "running": 3}));
    let minutes = last["off_seconds"].as_f64().unwrap() / 60.0;
    assert!((46.0..49.0).contains(&minutes), "{minutes}");
    // Run once more (a drive that comes back does): there is nothing left to do.
    let before = server.done.borrow().len();
    starts(&server);
    assert_eq!(server.done.borrow().len(), before);
}
/// Switched off with its power button, or by a power cut: nobody knows when.
#[test]
fn the_time_off_is_not_guessed() {
    let server = Fake::new("no-guess");
    server.dies_after.set(Some(100));
    assert!(!server.run());
    server.starts_again(600.0);
    starts(&server);
    assert!(server.last()["off_seconds"].is_null());
    server.everything_runs().unwrap();
}
/// The likeliest accident with the case open: said from the first look, and the apps wait
/// for the drive. Once it is there, the same service starts them.
#[test]
fn a_missing_drive_is_said_at_once_after_a_planned_start() {
    let server = off("missing");
    server.starts_again(600.0);
    server.away.borrow_mut().push("/hdd".into());
    server
        .disks
        .borrow_mut()
        .retain(|disk| disk["serial"] != "h1");
    server.dies_after.set(Some(0)); // at the first wait
    assert!(!server.lives(|| finish(&server, &server.files, &|| false)));
    let seen = |last: &Value| {
        let media = &last["drives"][1];
        assert_eq!(media["words"], "Media drive");
        assert_eq!(
            (&media["there"], &media["connected"]),
            (&json!(false), &json!(false))
        );
        assert_eq!(media["disk"]["serial"], "h1");
    };
    seen(&server.last());
    assert_eq!(server.last()["state"], "checking");
    server.dies_after.set(None);
    starts(&server);
    seen(&server.last());
    assert_eq!(server.last()["state"], "drive_missing");
    assert!(!server.did("run jellyfin-jellyfin"));
    assert!(server.note().number("asked_at").is_none());
    // Its cable pushed in again: drive_return.rs runs the service once more.
    server.away.borrow_mut().clear();
    server.disks.borrow_mut().push(disk("HDD", "h1"));
    starts(&server);
    server.everything_runs().unwrap();
}
#[test]
fn a_missing_extra_drive_does_not_keep_the_other_apps() {
    let server = off("extra");
    server.starts_again(600.0);
    server.away.borrow_mut().push("/d3".into());
    starts(&server);
    assert_eq!(server.last()["state"], "running");
    assert_eq!(server.last()["drives"][2]["there"], false);
    server.everything_runs().unwrap();
}
#[test]
fn a_new_disk_a_lost_mirror_disk_and_a_bad_cable_are_told() {
    let server = Fake::new("disks");
    let mut mirror = disk("Mirror", "m1");
    mirror["role"] = json!("mirror_member");
    server.disks.borrow_mut().push(mirror);
    server.press(130.0, Ask::Power(Power::Off));
    assert!(!server.run());
    server.starts_again(600.0);
    let mut hdd = disk("HDD", "h1");
    hdd["errors"] = json!(7);
    *server.disks.borrow_mut() = vec![disk("SSD", "s1"), hdd, disk("IronWolf", "n1")];
    starts(&server);
    let last = server.last();
    let serials = |key: &str| -> Vec<String> {
        let rows = last[key].as_array().unwrap().iter();
        rows.map(|one| one["serial"].as_str().unwrap().to_string())
            .collect()
    };
    assert_eq!(serials("new_disks"), ["n1"]);
    assert_eq!(serials("lost_disks"), ["m1"]);
    assert_eq!(serials("cables"), ["h1"]);
}
#[test]
fn an_app_that_needs_long_is_waited_for_and_then_left_to_its_own_alert() {
    let server = off("slow");
    server.starts_again(600.0);
    server.silent_until.set(1e9);
    starts(&server);
    let last = server.last();
    assert_eq!(last["state"], "running");
    assert_eq!(
        last["starting"],
        json!(["qBittorrent", "Immich", "Jellyfin"])
    );
    assert!((900.0..1000.0).contains(&server.up.get()));
}
/// Its database did not start, so the app does not answer either: counted once.
#[test]
fn an_app_with_two_troubles_is_counted_once() {
    let server = off("two-troubles");
    server.starts_again(600.0);
    server.silent_until.set(1e9);
    server.broken.borrow_mut().push("immich-database".into());
    starts(&server);
    let last = server.last();
    assert_eq!(last["apps"], json!({"total": 3, "running": 0}));
    assert_eq!(last["left"], json!(["Immich"]));
}
/// A change to the drives that stopped half way keeps the apps where they are.
#[test]
fn an_unfinished_change_to_the_drives_keeps_the_apps_stopped() {
    let server = off("change");
    server.starts_again(600.0);
    *server.drives_change.borrow_mut() = Some("A change on the Drives page.".into());
    starts(&server);
    assert!(!server.did("run jellyfin-jellyfin"));
    assert_eq!(server.last()["state"], "left");
    assert_eq!(server.note().phase(), Phase::Left);
    server.drives_change.borrow_mut().take();
    // The button (the preparing service), or the next start.
    assert!(server.run());
    server.everything_runs().unwrap();
}
#[test]
fn the_resume_leaves_a_program_at_work_alone() {
    let server = Fake::new("at-work");
    server.dies_after.set(Some(100));
    assert!(!server.run());
    server.dies_after.set(None);
    let before = server.note();
    finish(&server, &server.files, &|| true).unwrap();
    assert_eq!(server.note(), before);
    // Its program stopped by hand: everything starts.
    starts(&server);
    server.everything_runs().unwrap();
    assert_eq!(Note::read(&server.files.note), Saved::Nothing);
}

const MINUTE: f64 = 60.0;
fn pause(last: &Value, paused: bool, uptime: f64) -> Pause {
    Pause::of(last, paused, ("boot", uptime, 10_000.0))
}
/// Fifteen minutes for the apps, ten for the internet, and never a drive.
#[test]
fn starting_apps_raise_no_alert_for_fifteen_minutes_and_then_do() {
    let last = json!({"boot": "boot", "planned": true, "state": "checking", "to": 9_000.0});
    let early = pause(&last, false, 5.0 * MINUTE);
    let later = pause(&last, false, 12.0 * MINUTE);
    let late = pause(&last, false, 16.0 * MINUTE);
    for (id, held) in [
        ("app:jellyfin", [true, true, false]),
        ("media-failure", [true, true, false]),
        ("startup:docker.service:failed", [true, true, false]),
        ("heartbeat:delivery", [true, false, false]),
        ("tailscale:off", [true, false, false]),
        ("mount:media_hdd", [false; 3]),
        ("array-lost:md-md0", [false; 3]),
        ("smart:data_ssd", [false; 3]),
        ("space:os", [false; 3]),
        ("nas:hold", [false; 3]),
        ("backup:external", [false; 3]),
    ] {
        let seen = [&early, &later, &late].map(|one| explains(one.value(), id));
        assert_eq!(seen, held, "{id}");
    }
    // Every app answers: its alerts count again at once.
    let done = json!({"boot": "boot", "planned": true, "state": "running", "to": 9_000.0});
    assert!(!explains(
        pause(&done, false, MINUTE).value(),
        "app:jellyfin"
    ));
    // An ordinary start, or one from before this start, holds nothing.
    for other in [
        json!({"boot": "old", "planned": true, "state": "checking"}),
        Value::Null,
    ] {
        assert!(!explains(
            pause(&other, false, MINUTE).value(),
            "app:jellyfin"
        ));
    }
}
#[test]
fn while_it_is_paused_a_closed_app_is_no_alert_and_a_missing_drive_is() {
    let now = pause(&Value::Null, true, 1e6);
    assert!(explains(now.value(), "app:immich") && now.paused());
    assert!(explains(now.value(), "startup:smbd.service:failed"));
    assert!(!explains(now.value(), "mount:media_hdd"));
    assert!(!explains(now.value(), "tailscale:off"));
}
/// Off over a night: the backup of that night is not late, and one that was late already is.
#[test]
fn time_switched_off_makes_no_backup_late() {
    let (day, most) = (86_400.0, 2.0 * 86_400.0);
    let last = json!({"boot": "old", "from": 10.0 * day, "to": 13.0 * day});
    let away = pause(&last, false, 1.0);
    assert_eq!(away.excused(Some(9.5 * day), most), Some(13.0 * day));
    assert_eq!(
        away.excused(Some(7.0 * day), most),
        Some(7.0 * day),
        "late before"
    );
    assert_eq!(
        away.excused(Some(14.0 * day), most),
        Some(14.0 * day),
        "made since"
    );
    assert_eq!(away.excused(None, most), None);
    assert_eq!(Pause::none().excused(Some(1.0), most), Some(1.0));
}
#[test]
fn a_preparation_that_failed_and_apps_left_behind_are_alerts() {
    let failed = json!({"boot": "boot", "planned": false, "state": "running", "why": "failed",
        "reason": "Docker couldn't close Jellyfin", "to": 9_000.0});
    let told = alerts(pause(&failed, false, 1e6).value());
    assert_eq!((told[0].0, told.len()), (NOT_READY, 1));
    assert!(
        told[0].3.contains("Docker couldn't close Jellyfin."),
        "{}",
        told[0].3
    );
    // While the next one is at work, or when it only ran out of time: nothing to do.
    assert!(alerts(pause(&failed, true, 1e6).value()).is_empty());
    let time_up = json!({"boot": "boot", "state": "running", "why": "time_up", "to": 9_000.0});
    assert!(alerts(pause(&time_up, false, 1e6).value()).is_empty());
    let left = json!({"boot": "boot", "state": "left", "why": "failed", "to": 9_000.0,
        "left": ["Immich"], "left_ids": ["immich"]});
    let now = pause(&left, false, 1e6);
    let told = alerts(now.value());
    assert_eq!((told[0].0, told.len()), (APPS_LEFT, 1));
    assert!(told[0].3.contains("Immich"));
    // One alert for them, not one more for each.
    assert!(explains(now.value(), "app:immich") && !explains(now.value(), "app:jellyfin"));
}
#[test]
fn both_alerts_have_a_line_for_the_phone() {
    for id in [NOT_READY, APPS_LEFT] {
        assert!(crate::notify::label_of(id).is_some(), "{id}");
    }
}
