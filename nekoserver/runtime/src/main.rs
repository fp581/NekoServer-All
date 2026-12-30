mod app_snapshot;
mod apps;
mod array_health;
mod assist;
mod backup;
mod backup_here;
mod bays;
mod cards;
mod cardset;
mod clean_stop;
mod collect;
mod common;
mod control;
mod download_vpn;
mod drive_buttons;
mod drive_care;
mod drive_health;
mod drive_history;
mod drive_return;
mod drive_test;
mod drive_words;
mod drives;
mod fan_programs;
mod fans;
mod heartbeat;
mod home_address;
mod host_snapshot;
mod inventory;
mod known_drives;
mod ledger;
mod live;
#[cfg(test)]
mod lying_drive;
mod mac_fan;
mod maintenance;
mod media;
mod media_folders;
mod mirror_words;
mod music_backup;
mod name_lookup;
mod nas_watch;
mod nest;
mod nextcloud_nightly;
mod notify;
mod openrgb;
mod origin;
mod os_policy;
mod owner;
mod owners;
mod preferences;
mod quiet;
mod report;
mod report_filter;
mod restore;
mod self_test;
mod serve;
mod shared_folders;
mod space_history;
mod startup;
mod storage;
mod streaming_sync;
mod system_check;
mod system_update;
#[cfg(test)]
mod testkit;
mod updates;
mod usb_app_settings;
mod words;
use common::{Error, Result};
use nest::kit;
use std::{collections::BTreeMap, env, path::PathBuf};
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
#[derive(Default)]
pub struct Args(pub BTreeMap<String, String>);
impl Args {
    pub fn get(&self, key: &str) -> Result<&str> {
        self.0.get(key).map(String::as_str).ok_or_else(|| {
            Error::new("An option this command needs is missing. Run it with --help")
        })
    }
    pub fn path(&self, key: &str) -> Result<PathBuf> {
        Ok(PathBuf::from(self.get(key)?))
    }
    pub fn value(&self, key: &str, default: &str) -> String {
        self.0
            .get(key)
            .cloned()
            .unwrap_or_else(|| default.to_string())
    }
    pub fn flag(&self, key: &str) -> bool {
        self.0.contains_key(key)
    }
    pub fn number(&self, key: &str, default: u64) -> Result<u64> {
        match self.0.get(key) {
            Some(v) => v
                .parse()
                .map_err(|_| Error::new("An option of this command must be a whole number")),
            None => Ok(default),
        }
    }
}
fn main() {
    if let Err(e) = entry() {
        if common::postponed(&e) || backup::yielded(&e) {
            // Gave way to setup, or to the monthly run (the weekly USB copy, or a nightly
            // job that waited 3 hours for it): said, but not a failure (systemd and the
            // alerts see a job that ended well, and it runs again at its next time).
            println!("{}", common::sanitize(&e.to_string()));
            return;
        }
        for line in failure_lines(&common::current_stage(), &e) {
            eprintln!("{line}");
        }
        std::process::exit(1)
    }
}
/// How the line that names a failure's id begins (backup::reason_id). A format setup reads,
/// never reworded.
const REASON_ID_LINE: &str = "NekoServer runtime reason id: ";
/// What a failed run says on its error output. Its last line is the reason, framed as
/// setup reads it (native_runtime.py reason_of): the step it was at, when there is one,
/// goes on a line of its own before it, so it never ends up inside setup's reason.
fn failure_lines(stage: &str, e: &Error) -> Vec<String> {
    let reason = common::sanitize(&e.to_string());
    // A reason that already ends a sentence (or was cut with "…") gets no second full stop.
    let stop = if reason.ends_with(['.', '…', '!', '?']) {
        ""
    } else {
        "."
    };
    let mut lines = vec![];
    if !stage.is_empty() {
        lines.push(format!("NekoServer runtime failed at this step: {stage}."));
    }
    // The reason's id for setup (native_runtime.py reason_id_of), never on the last line,
    // which an older setup reads as the reason.
    if let Some(id) = backup::reason_id(e) {
        lines.push(format!("{REASON_ID_LINE}{id}"));
    }
    lines.push(format!(
        "NekoServer runtime failed: {reason}{stop} No success recorded."
    ));
    lines
}
/// What runtime/build.py looks for in the binary it copies: the mark it gave this build
/// (NEKOSERVER_BUILD_MARK), so a binary another build put in a shared build folder is
/// never copied as this one. `--build-mark` shows it.
const BUILD_MARK: Option<&str> = option_env!("NEKOSERVER_BUILD_MARK");
fn entry() -> Result<()> {
    // nosemgrep: rust.lang.security.args.args - set by setup or systemd (root); not set-user-ID, so a caller gains no rights
    let mut argv = env::args().skip(1);
    let mode = argv.next().unwrap_or_default();
    if mode == "--build-mark" {
        println!("{}", BUILD_MARK.unwrap_or("none"));
        return Ok(());
    }
    if mode == "--version" {
        println!(
            "nekoserver-runtime {VERSION}{}",
            if cfg!(feature = "test-fixtures") {
                " test-fixtures"
            } else {
                ""
            }
        );
        return Ok(());
    }
    if mode == "hardware" {
        // What the dashboard can read on this computer (no options, read-only).
        return serve::hardware();
    }
    if mode == "--help" || mode.is_empty() {
        println!("nekoserver-runtime {VERSION}\nCommands: serve, control, hardware, collect, preservation, weekly, home-address, media-health, music-backup, cards, app-snapshot, app-resume, notify, hdd-policy, host-snapshot, host-resume, immich-resume, cloud-resume, seal-passwords, heartbeat, storage-guard, gateway-guard, drive-return, nas-watch, name-lookup, name-lookup-check, maintenance, maintenance-resume, update-check, update-apps, system-check, system-update, check-compose, check-drives, download-vpn, job-states, diagnostic-report, nest, nest-kit, jellyfin-streaming-sync, drive-test\nUse COMMAND --help for options.");
        return Ok(());
    }
    let allowed = match mode.as_str() {
        "storage-guard" | "gateway-guard" | "drive-return" | "nas-watch" | "heartbeat"
        | "home-address" | "hdd-policy" | "host-snapshot" | "host-resume" | "immich-resume"
        | "cloud-resume" | "seal-passwords" | "system-check" | "job-states"
        | "diagnostic-report" => vec!["config"],
        "music-backup"
        | "app-snapshot"
        | "app-resume"
        | "maintenance"
        | "maintenance-resume"
        | "update-check"
        | "cards"
        | "jellyfin-streaming-sync" => vec!["config"],
        "update-apps" => vec!["config", "app"],
        "drive-test" => vec!["config", "request", "abort"],
        "system-update" => vec!["config", "kind"],
        "check-compose" => vec!["config", "app", "model", "upload", "database"],
        "check-drives" => vec!["config", "drives", "writable"],
        "download-vpn" => vec!["config", "file", "login"],
        "name-lookup" | "name-lookup-check" => vec![],
        "nest" => vec!["config", "job"],
        "nest-kit" => vec!["kit", "find"],
        "notify" => vec!["config", "snapshot", "state", "runtime", "test"],
        "media-health" => vec!["config", "output", "checking"],
        "serve" => vec![
            "assets",
            "status",
            "port",
            "public-host",
            "control",
            "prefs",
        ],
        "control" => vec![
            "restore",
            "await-drives",
            "set-pin",
            "no-lights",
            "lights-missing",
            "no-fans",
            "config",
        ],
        "collect" => vec!["config", "output", "state"],
        "preservation" => vec![
            "config",
            "data",
            "media",
            "min-age",
            "db-backup",
            "archive-dir",
            "db-keep",
        ],
        "weekly" => vec![
            "config",
            "uuid",
            "fstype",
            "source",
            "dest",
            "media-root",
            "data",
            "cloud",
        ],
        _ => {
            return Err(Error::new(
                "NekoServer doesn't know this command. Run nekoserver-runtime --help",
            ))
        }
    };
    let mut a = Args::default();
    while let Some(arg) = argv.next() {
        if arg == "--help" {
            println!(
                "{mode}: {}",
                allowed
                    .iter()
                    .map(|k| format!("--{k}"))
                    .collect::<Vec<_>>()
                    .join(" ")
            );
            return Ok(());
        }
        let key = arg
            .strip_prefix("--")
            .ok_or_else(|| Error::new("Each option of this command starts with --"))?;
        if !allowed.contains(&key) || a.0.contains_key(key) {
            return Err(Error::new(
                "This command doesn't know an option you gave, or you gave it twice",
            ));
        }
        let value = if key == "db-backup"
            || key == "test"
            || key == "restore"
            || key == "await-drives"
            || key == "set-pin"
            || key == "no-lights"
            || key == "no-fans"
            || key == "checking"
            || key == "writable"
            || key == "abort"
        {
            "true".into()
        } else {
            let v = argv
                .next()
                .ok_or_else(|| Error::new("An option of this command has no value after it"))?;
            if v.starts_with("--") {
                return Err(Error::new(
                    "An option of this command has no value after it",
                ));
            }
            v
        };
        a.0.insert(key.into(), value);
    }
    match mode.as_str() {
        "maintenance" => maintenance::run(&a, false),
        "maintenance-resume" => maintenance::run(&a, true),
        "update-check" => maintenance::check_updates(&a),
        "system-update" => system_update::run(&a),
        "system-check" => system_check::run(&a),
        "update-apps" => maintenance::update_apps(&a),
        "check-compose" => maintenance::check_compose(&a),
        "check-drives" => backup::check_drives(&a),
        "download-vpn" => download_vpn::keep_command(&a),
        "job-states" => collect::job_states(&a),
        "diagnostic-report" => report::run(&a),
        "nest" => nest::run(&a),
        "nest-kit" => kit::read_command(&a),
        "hdd-policy" => os_policy::run(&a),
        "music-backup" => music_backup::run(&a),
        "cards" => cards::job::run(&a),
        "notify" => notify::run(&a),
        "storage-guard" => startup::run(&a, false),
        "gateway-guard" => startup::run(&a, true),
        "drive-return" => drive_return::run(&a),
        "drive-test" => drive_test::run(&a),
        "nas-watch" => nas_watch::run(&a),
        "name-lookup" => name_lookup::run(),
        "name-lookup-check" => name_lookup::check(),
        "heartbeat" => heartbeat::run(&a),
        "home-address" => home_address::run(&a),
        "host-snapshot" => host_snapshot::run(&a),
        "host-resume" => host_snapshot::resume_command(&a),
        "app-snapshot" => app_snapshot::run(&a),
        "app-resume" => app_snapshot::resume_command(&a),
        "media-health" => media::run(&a),
        "jellyfin-streaming-sync" => streaming_sync::run(&a),
        "serve" => serve::run(&a),
        "control" => control::run(&a),
        "collect" => collect::run(&a),
        "preservation" => backup::preservation(&a),
        "immich-resume" => backup::immich_resume(&a),
        "cloud-resume" => backup::cloud_resume(&a),
        "seal-passwords" => backup::seal_passwords(&a),
        "weekly" => backup::weekly(&a),
        _ => unreachable!(),
    }
}

#[cfg(test)]
mod failure_tests {
    use super::*;

    /// The step a run was at goes on its own line: setup reads the last line's reason
    /// between "NekoServer runtime failed: " and " No success recorded." (it got the
    /// whole frame when a step was named: "NekoServer runtime failed at this step: …").
    #[test]
    fn the_step_a_run_failed_at_stays_out_of_setups_reason() {
        let e = Error::new("Drive check failed: the media drive is not connected");
        assert_eq!(
            failure_lines("checking the drives", &e),
            [
                "NekoServer runtime failed at this step: checking the drives.",
                "NekoServer runtime failed: Drive check failed: the media drive is not connected. No success recorded."
            ]
        );
        assert_eq!(
            failure_lines("", &Error::new("Run it as root.")),
            ["NekoServer runtime failed: Run it as root. No success recorded."]
        );
        // A failure setup knows a fix for names its id, before the reason's own line.
        let gone = common::Error::of(common::ErrorKind::DriveMissing, "Reworded");
        assert_eq!(
            failure_lines("", &gone),
            [
                "NekoServer runtime reason id: drive_missing",
                "NekoServer runtime failed: Reworded. No success recorded."
            ]
        );
    }
}
