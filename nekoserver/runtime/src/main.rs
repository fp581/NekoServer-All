mod app_snapshot;
mod apps;
mod array_health;
mod assist;
mod backup;
mod cards;
mod cardset;
mod collect;
mod common;
mod control;
mod download_vpn;
mod drive_return;
mod drives;
mod fans;
mod heartbeat;
mod host_snapshot;
mod inventory;
mod ledger;
mod live;
#[cfg(test)]
mod lying_drive;
mod maintenance;
mod media;
mod media_folders;
mod music_backup;
mod nas_watch;
mod nest;
mod nextcloud_nightly;
mod notify;
mod openrgb;
mod os_policy;
mod preferences;
mod serve;
mod shared_folders;
mod startup;
mod storage;
mod system_update;
mod updates;
mod usb_app_settings;
use common::{Error, Result};
use nest::kit;
use std::{collections::BTreeMap, env, path::PathBuf};
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
#[derive(Default)]
pub struct Args(pub BTreeMap<String, String>);
impl Args {
    pub fn get(&self, key: &str) -> Result<&str> {
        self.0
            .get(key)
            .map(String::as_str)
            .ok_or_else(|| Error::new("Missing required option"))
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
            Some(v) => v.parse().map_err(|_| Error::new("Invalid numeric option")),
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
        let stage = common::current_stage();
        let reason = common::sanitize(&e.to_string());
        // A reason that already ends a sentence (or was cut with "…") gets no second full stop.
        let stop = if reason.ends_with(['.', '…', '!', '?']) {
            ""
        } else {
            "."
        };
        eprintln!(
            "NekoServer runtime failed{}: {reason}{stop} No success recorded.",
            if stage.is_empty() {
                String::new()
            } else {
                format!(" while {stage}")
            },
        );
        std::process::exit(1)
    }
}
/// What runtime/build.py looks for in the binary it copies: the mark it gave this build
/// (NEKOSERVER_BUILD_MARK), so a binary another build put in a shared build folder is
/// never copied as this one. `--build-mark` shows it.
const BUILD_MARK: Option<&str> = option_env!("NEKOSERVER_BUILD_MARK");
fn entry() -> Result<()> {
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
        println!("nekoserver-runtime {VERSION}\nCommands: serve, control, hardware, collect, archive, copy, preservation, weekly, database, media-health, music-backup, cards, app-snapshot, app-resume, notify, hdd-policy, host-snapshot, host-resume, immich-resume, cloud-resume, seal-passwords, heartbeat, storage-guard, gateway-guard, drive-return, nas-watch, maintenance, maintenance-resume, update-check, update-apps, system-update, check-compose, check-drives, download-vpn, job-states, nest, nest-kit\nUse COMMAND --help for options.");
        return Ok(());
    }
    let allowed = match mode.as_str() {
        "storage-guard" | "gateway-guard" | "drive-return" | "nas-watch" | "heartbeat"
        | "hdd-policy" | "host-snapshot" | "host-resume" | "immich-resume" | "cloud-resume"
        | "seal-passwords" => {
            vec!["config"]
        }
        "music-backup" | "app-snapshot" | "app-resume" | "maintenance" | "maintenance-resume"
        | "update-check" | "cards" => vec!["config"],
        "update-apps" => vec!["config", "app"],
        "system-update" => vec!["config", "kind"],
        "check-compose" => vec!["config", "app", "model", "upload", "database"],
        "check-drives" => vec!["config", "drives", "writable"],
        "download-vpn" => vec!["config", "file", "login"],
        "job-states" => vec!["config"],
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
        "control" => vec!["restore", "set-pin", "no-lights", "no-fans", "config"],
        "collect" => vec!["config", "output", "state"],
        "archive" => vec!["source", "archive", "min-age", "apply"],
        "copy" => vec!["source", "dest", "uuid", "apply"],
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
        "database" => vec!["compose", "env", "dest", "apply"],
        _ => return Err(Error::new("Unknown command")),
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
            .ok_or_else(|| Error::new("Invalid option"))?;
        if !allowed.contains(&key) || a.0.contains_key(key) {
            return Err(Error::new("Unknown or repeated option"));
        }
        let value = if key == "apply"
            || key == "db-backup"
            || key == "test"
            || key == "restore"
            || key == "set-pin"
            || key == "no-lights"
            || key == "no-fans"
            || key == "checking"
            || key == "writable"
        {
            "true".into()
        } else {
            let v = argv
                .next()
                .ok_or_else(|| Error::new("Missing option value"))?;
            if v.starts_with("--") {
                return Err(Error::new("Missing option value"));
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
        "update-apps" => maintenance::update_apps(&a),
        "check-compose" => maintenance::check_compose(&a),
        "check-drives" => backup::check_drives(&a),
        "download-vpn" => download_vpn::keep_command(&a),
        "job-states" => collect::job_states(&a),
        "nest" => nest::run(&a),
        "nest-kit" => kit::read_command(&a),
        "hdd-policy" => os_policy::run(&a),
        "music-backup" => music_backup::run(&a),
        "cards" => cards::job::run(&a),
        "notify" => notify::run(&a),
        "storage-guard" => startup::run(&a, false),
        "gateway-guard" => startup::run(&a, true),
        "drive-return" => drive_return::run(&a),
        "nas-watch" => nas_watch::run(&a),
        "heartbeat" => heartbeat::run(&a),
        "host-snapshot" => host_snapshot::run(&a),
        "host-resume" => host_snapshot::resume_command(&a),
        "app-snapshot" => app_snapshot::run(&a),
        "app-resume" => app_snapshot::resume_command(&a),
        "media-health" => media::run(&a),
        "serve" => serve::run(&a),
        "control" => control::run(&a),
        "collect" => collect::run(&a),
        "archive" => {
            backup::archive(
                &a.path("source")?,
                &a.path("archive")?,
                a.flag("apply"),
                a.number("min-age", 600)?,
                // Manual runs are rare: compare every existing copy by checksum.
                backup::Check::Full,
            )?;
            Ok(())
        }
        "copy" => {
            if a.flag("apply") {
                backup::validate_external(&a.path("dest")?, a.get("uuid")?)?;
            }
            backup::copy_tree(
                &a.path("source")?,
                &a.path("dest")?,
                a.flag("apply"),
                backup::Check::Full,
            )?;
            Ok(())
        }
        "preservation" => backup::preservation(&a),
        "immich-resume" => backup::immich_resume(&a),
        "cloud-resume" => backup::cloud_resume(&a),
        "seal-passwords" => backup::seal_passwords(&a),
        "weekly" => backup::weekly(&a),
        "database" => {
            backup::database(
                &a.path("compose")?,
                &a.path("env")?,
                &a.path("dest")?,
                a.flag("apply"),
            )?;
            Ok(())
        }
        _ => unreachable!(),
    }
}
