//! What "Prepare to switch off" waits for, each named in the words the page shows. Nothing
//! here stops a task: a backup, a copy or an update always runs to its own end.
use super::fact;
use crate::{
    assist::{self, Operation},
    backup, collect, common,
    nest::{self, client, host, Place},
    words::{filled, Given, Technical},
};
use serde_json::Value;
use std::path::Path;

/// systemd's words for a service that is doing something: a oneshot (a backup) at work is
/// "activating", never "active".
pub(super) const AT_WORK: &str = "activating,deactivating,reloading";
const SERVICE: &str = ".service";

fn listed(section: &str, key: &str) -> Vec<&'static str> {
    common::shared_list(&[section, key])
}
/// Whether the service holds nothing up: it is this one's own, or it writes no data and does
/// not ask the apps anything either (`asks_the_apps`, a minute or two at most).
fn quiet(unit: &str) -> bool {
    let own = [fact("unit"), fact("resume")].contains(&unit);
    let asks = listed("switch_off", "asks_the_apps").contains(&unit);
    own || (listed("quiet_services", "units").contains(&unit) && !asks)
}
/// The services among `units` that are waited for.
fn tasks(units: &[String]) -> impl Iterator<Item = &str> {
    units
        .iter()
        .map(String::as_str)
        .filter(|unit| unit.ends_with(SERVICE) && !quiet(unit))
}

/// The task at work among `units` (systemd's list), in words.
pub(super) fn task_among(units: &[String]) -> Option<String> {
    tasks(units).next().map(task_words)
}
/// The same once the apps are closed: the service of a drive that came back meanwhile waits
/// for this one to end (switch_off::apps_closed), so it is not in its way.
pub(super) fn task_in_the_way(units: &[String]) -> Option<String> {
    const WAITS_FOR_THIS: &str = "nekoserver-drive-return.service";
    let mut others = tasks(units).filter(|unit| *unit != WAITS_FOR_THIS);
    others.next().map(task_words)
}
fn task_words(unit: &str) -> String {
    let name = unit.trim_end_matches(SERVICE);
    let running = |job: &str| filled("{job} is running now.", &[("job", &job)]);
    let monitored = collect::JOBS.iter().find(|job| job.2 == name);
    if let Some(job) = monitored {
        return running(job.1);
    }
    if name.starts_with("nekoserver-update-now@") {
        return "An app update is running now.".into();
    }
    if name == "nekoserver-maintenance-retry" {
        return running(common::job_name("maintenance"));
    }
    if name == collect::CARDS_JOB.2 {
        return running(collect::CARDS_JOB.1);
    }
    if name.starts_with(nest::fact("unit")) {
        return FAMILY_NEST.into();
    }
    if let Some(operation) = Operation::named(unit) {
        return operation.said().into();
    }
    if name.ends_with("-resume") {
        return "NekoServer is finishing a task that stopped half way.".into();
    }
    filled(
        "Another NekoServer task is running now ({unit}).",
        &[("unit", &Technical(unit))],
    )
}
const FAMILY_NEST: &str = "A Family Nest backup, restore or check is running now.";
const USB_COPY: &str = "The weekly USB copy is still writing to its drive.";
/// Said when a lock is held and no service explains it: an app restarted on the Apps page,
/// or a task started in a terminal.
const HELD: &str = "An app restart, or a task started in a terminal, is still running.";

/// Whether qBittorrent may be closed while `units` are at work: none of them starts, stops
/// or checks apps of its own. A monthly check that found its app stopped would undo a good
/// update.
pub(super) fn downloads_may_close(units: &[String]) -> bool {
    let harmless = listed("switch_off", "leaves_downloads");
    tasks(units).all(|unit| harmless.contains(&unit) || unit.starts_with(nest::fact("unit")))
}

/// Work that no service of its own shows: setup, and the copy onto the USB drive.
pub(super) fn beside_services() -> Option<String> {
    if common::setup_running() {
        return Some(assist::SETUP_RUNNING.into());
    }
    assist::held(Path::new(backup::USB_LOCK)).then(|| USB_COPY.into())
}
/// A task that holds the lock every change takes, or the backups' own (`jobs_lock`).
pub(super) fn holder(jobs_lock: &Path) -> Option<String> {
    if assist::held(Path::new(*common::OPERATION_LOCK)) {
        let units = assist::operation_units();
        let known = units
            .split_whitespace()
            .filter(|word| !quiet(word))
            .find_map(Operation::named);
        return Some(known.map_or(HELD, Operation::said).into());
    }
    assist::held(jobs_lock).then(|| HELD.into())
}
/// A family member's backup into this server's nest: it is waited for, for a while only.
pub(super) fn family_backup() -> Option<String> {
    let settings = common::json(Path::new(nest::fact("settings")), 64_000);
    let place = Place::from_settings(&settings).ok()?;
    if place.client_enabled()
        && (client::any_restore_at_work(&place) || client::backup_at_work(&place))
    {
        return Some(FAMILY_NEST.into());
    }
    if !place.host_enabled() {
        return None;
    }
    let slots = host::slots(&place);
    let busy = slots.iter().find(|slot| {
        let id = slot["id"].as_str().unwrap_or("");
        host::backup_at_work(&host::mount_of(&place, id))
    });
    busy.map(incoming)
}
fn incoming(slot: &Value) -> String {
    let name = slot["name"].as_str().unwrap_or("");
    filled(
        "A backup from {name} to your server is still running.",
        &[("name", &Given(name))],
    )
}

/// Why nothing may be prepared now: setup, an upgrade or a drive move at work changes the
/// very things this would stop. Everything else is waited for. `units`: the services at work.
pub(super) fn refused(units: &str) -> Option<String> {
    let upgrading = units
        .split_whitespace()
        .find_map(Operation::named)
        .filter(|operation| matches!(operation, Operation::Upgrade));
    let why = if let Some(upgrade) = upgrading {
        upgrade.said()
    } else if common::setup_running() {
        assist::SETUP_RUNNING
    } else if Path::new(crate::maintenance::MIGRATE_JOURNAL).exists()
        && assist::held(Path::new(*common::OPERATION_LOCK))
    {
        "Your files are being moved to a new drive right now."
    } else {
        return None;
    };
    Some(filled("{why} Try again when it is done.", &[("why", &why)]))
}
/// Whether a timer goes on while the server is getting ready.
pub(super) fn keeps_going(unit: &str) -> bool {
    listed("switch_off", "keeps_going").contains(&unit)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn units(names: &[&str]) -> Vec<String> {
        names.iter().map(|name| name.to_string()).collect()
    }

    #[test]
    fn a_task_at_work_is_named_and_the_quiet_services_are_not() {
        for (unit, words) in [
            (
                "nekoserver-photo-backup.service",
                common::job_name("external"),
            ),
            (
                "nekoserver-maintenance-retry.service",
                common::job_name("maintenance"),
            ),
            ("nekoserver-update-now@immich:ab.service", "An app update"),
            ("nekoserver-nest@backup.service", "Family Nest"),
            ("nekoserver-add@immich.service", "being added"),
            ("nekoserver-restore.service", "restore"),
            ("nekoserver-app-resume.service", "stopped half way"),
            (
                "nekoserver-something-new.service",
                "nekoserver-something-new.service",
            ),
            // It writes nothing, but it asks Docker about every app.
            (
                "nekoserver-update-check.service",
                common::job_name("update_check"),
            ),
        ] {
            let said = task_among(&units(&["nekoserver-control.service", unit]));
            assert!(
                said.as_deref().unwrap_or("").contains(words),
                "{unit}: {said:?}"
            );
        }
        let quiet = units(&[
            "nekoserver-dashboard-collect.service",
            "nekoserver-gateway-lan.service",
            "nekoserver-notifications.service",
            fact("unit"),
            fact("resume"),
            "nekoserver-app-backup.timer",
        ]);
        assert_eq!(task_among(&quiet), None);
    }
    /// A drive that comes back while the apps are closed waits for the pause to end: it must
    /// not keep the server from being switched off.
    #[test]
    fn a_drive_that_came_back_is_waited_for_only_while_the_apps_run() {
        let back = units(&["nekoserver-drive-return.service"]);
        assert!(task_among(&back).is_some());
        assert_eq!(task_in_the_way(&back), None);
        let backup = units(&[
            "nekoserver-drive-return.service",
            "nekoserver-app-backup.service",
        ]);
        assert!(task_in_the_way(&backup).is_some());
    }
    /// The monthly check starts an app and judges it: qBittorrent closed under it would
    /// look like an update that failed.
    #[test]
    fn downloads_close_only_beside_tasks_that_leave_the_apps_alone() {
        assert!(downloads_may_close(&[]));
        assert!(downloads_may_close(&units(&[
            "nekoserver-photo-backup.service",
            "nekoserver-nest@backup.service",
            "nekoserver-dashboard-collect.service",
        ])));
        for unit in [
            "nekoserver-maintenance.service",
            "nekoserver-updates.service",
            "nekoserver-app-backup.service",
            "nekoserver-add@tv.service",
            "nekoserver-something-new.service",
        ] {
            assert!(!downloads_may_close(&units(&[unit])), "{unit}");
        }
    }
    #[test]
    fn an_upgrade_is_never_prepared_over_and_a_backup_is_waited_for() {
        let upgrade = "nekoserver-upgrade@v2.2.0.service loaded activating";
        assert!(refused(upgrade).unwrap().contains("upgrading"));
        assert_eq!(
            refused("nekoserver-app-backup.service loaded activating"),
            None
        );
        assert_eq!(refused(""), None);
    }
    #[test]
    fn the_readings_the_alerts_and_the_check_ins_go_on() {
        assert!(keeps_going("nekoserver-heartbeat.timer"));
        assert!(keeps_going("nekoserver-dashboard-collect.timer"));
        assert!(keeps_going("nekoserver-notifications.timer"));
        assert!(!keeps_going("nekoserver-app-backup.timer"));
    }
}
