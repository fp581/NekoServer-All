//! The Linux system's own updates, installed by NekoServer: the packages the apps
//! need outside their containers (Docker, Tailscale, Samba, OpenRGB, Caddy, ...) and the
//! rest of the system. Started by the update nights once their own work went well, while
//! the night lasts (maintenance.rs):
//!
//! - `--kind security` (the weekly update night): only the updates that fix a security
//!   issue, so a hole in OpenSSL or Samba does not wait a month.
//! - `--kind all` (the monthly night, after the monthly snapshot of the apps): every
//!   update within this Linux version. Never a jump to a new version (Debian 12 to 13,
//!   Fedora 42 to 43): the dashboard says when one is out, and a person does it.
//!
//! On a system that updates as a whole only (Arch, openSUSE Tumbleweed and Slowroll)
//! security updates alone do not exist, and the monthly update runs only after a snapshot
//! of the system disk that can be started from the boot menu (snapper with grub-btrfs and
//! its grub-btrfsd service, limine-snapper-sync and its service, or openSUSE's own):
//! without one, the updates are left for a person. A restart follows only when an update
//! needs one (a new kernel), within the night. Afterwards every app that ran before must
//! run again; one that does not is said.
use crate::{
    backup,
    common::{self, Error, ErrorKind, Result},
    words::{filled, listed, sentences, How, Technical},
    Args,
};
use serde_json::{json, Value};
use std::path::Path;

/// What kind of update the night asked for.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Kind {
    Security,
    All,
}

impl Kind {
    pub fn from(word: &str) -> Result<Kind> {
        match word {
            "security" => Ok(Kind::Security),
            "all" => Ok(Kind::All),
            _ => Err(Error::new("Use --kind security or --kind all")),
        }
    }
    /// When updates of this kind are tried again: a week or a month away (only a monthly
    /// check that went well starts the monthly kind).
    fn next(self) -> &'static str {
        match self {
            Kind::Security => "the next update night",
            Kind::All => "next month's check",
        }
    }
    /// The job each kind reports as: the monthly kind has its own, so a weekly night never
    /// clears a monthly failure or warning (its non-security updates still wait).
    pub fn job(self) -> &'static str {
        match self {
            Kind::Security => "system_updates",
            Kind::All => "system_updates_monthly",
        }
    }
    /// The service each kind runs as (collect.rs JOBS names it too).
    fn unit(self) -> String {
        format!(
            "nekoserver-system-update@{}.service",
            match self {
                Kind::Security => "security",
                Kind::All => "all",
            }
        )
    }
}

/// The Linux family, from /etc/os-release, as host.py names it; and whether the system
/// updates only as a whole (rolling).
pub fn family(os_release: &str) -> Option<(&'static str, bool)> {
    let field = |key: &str| {
        os_release
            .lines()
            .find_map(|line| line.strip_prefix(&format!("{key}=")))
            .map(|v| v.trim_matches('"').to_ascii_lowercase())
            .unwrap_or_default()
    };
    let (id, like) = (field("ID"), field("ID_LIKE"));
    let words: Vec<&str> = id
        .split_whitespace()
        .chain(like.split_whitespace())
        .collect();
    let is = |name: &str| words.contains(&name);
    if is("arch") {
        Some(("arch", true))
    } else if is("debian") || is("ubuntu") {
        Some(("debian", false))
    } else if is("fedora") && !is("rhel") && id != "rhel" && !is("centos") {
        Some(("fedora", false))
    } else if id == "centos" {
        // CentOS Stream: as RHEL, but it publishes no security notices.
        Some(("centos", false))
    } else if is("rhel") || is("centos") || is("rocky") || is("almalinux") {
        Some(("rhel", false))
    } else if is("suse") || is("opensuse") || id.starts_with("opensuse") {
        Some(("suse", id.contains("tumbleweed") || id.contains("slowroll")))
    } else {
        None
    }
}

/// What to run, in order, or why nothing is run.
#[derive(Debug, PartialEq)]
pub enum Plan {
    Run(Vec<Vec<String>>),
    Skip(String),
}

fn words(list: &[&str]) -> Vec<String> {
    list.iter().map(ToString::to_string).collect()
}

/// apt, without a question (the service sets DEBIAN_FRONTEND=noninteractive), keeping a
/// settings file a person changed, and waiting up to 10 minutes for dpkg's lock (Ubuntu's
/// own automatic updates may hold it at night) instead of failing at once.
fn apt(rest: &[&str]) -> Vec<String> {
    let mut all = words(&[
        "apt-get",
        "-y",
        "-o",
        "DPkg::Lock::Timeout=600",
        "-o",
        "Dpkg::Options::=--force-confdef",
        "-o",
        "Dpkg::Options::=--force-confold",
    ]);
    all.extend(words(rest));
    all
}

/// zypper, without a question: a package whose licence must be agreed to (NVIDIA's
/// repository, say) would otherwise stop the whole install.
fn zypper(rest: &[&str]) -> Vec<String> {
    let mut all = words(&[
        "zypper",
        "--non-interactive",
        rest[0],
        "--auto-agree-with-licenses",
    ]);
    all.extend(words(&rest[1..]));
    all
}

/// Why the weekly night installs nothing on a Linux that updates only as a whole: the monthly
/// night does it, or, where no snapshot can be started, neither night does.
const ROLLING_WAITS_FOR_THE_MONTH: &str = "This Linux installs all its updates together, so security updates are not installed separately. The monthly night installs them all, unless you switched that off in setup";
const ROLLING_WITHOUT_SNAPSHOT: &str = "This Linux installs all its updates together, so security updates are not installed separately. The monthly night does not install them on this server either, because there is no snapshot of the system drive to go back to if an update goes wrong. The Updates page lists the updates. Install them yourself when you are at the server";
/// The commands for `kind` on `family`; `security_packages`: for Debian, the packages
/// with a security update (security_packages). `snapshot`: the system drive can take a
/// snapshot the boot menu can start (startable_snapshots).
pub fn plan(family: &str, rolling: bool, kind: Kind, security: &[String], snapshot: bool) -> Plan {
    if rolling && kind == Kind::Security {
        let why = if snapshot {
            ROLLING_WAITS_FOR_THE_MONTH
        } else {
            ROLLING_WITHOUT_SNAPSHOT
        };
        return Plan::Skip(why.into());
    }
    if rolling && !snapshot {
        return Plan::Skip("The Linux updates were not installed. This Linux installs all its updates together, and there is no snapshot of the system drive to go back to if an update goes wrong. The Updates page lists the updates. Install them yourself when you are at the server. NekoServer installs them automatically when one of these makes snapshots: snapper with grub-btrfs and its grub-btrfsd service, limine-snapper-sync and its service, or openSUSE's own".into());
    }
    let run = match (family, kind) {
        ("debian", Kind::Security) if security.is_empty() => {
            return Plan::Skip("No security updates are waiting".into())
        }
        ("debian", Kind::Security) => {
            let mut install = apt(&["install", "--only-upgrade"]);
            install.extend(security.iter().cloned());
            vec![install]
        }
        // New packages an update needs come in. Each kernel update is a new package, so
        // the ones nothing needs any more are removed after (apt keeps the running kernel
        // and the newest), or /boot fills up and later kernel updates fail. autoremove
        // also removes any other package apt brought in for one that no longer needs it:
        // the night's log names those (run).
        ("debian", Kind::All) => vec![
            apt(&["upgrade", "--with-new-pkgs"]),
            apt(&["autoremove", "--purge"]),
        ],
        ("fedora" | "rhel", Kind::Security) => {
            vec![words(&["dnf", "-y", "upgrade", "--security"])]
        }
        ("centos", Kind::Security) => return Plan::Skip("CentOS Stream publishes no security notices, so NekoServer can't tell its security updates apart from the others. The monthly night installs all updates".into()),
        ("fedora" | "rhel" | "centos", Kind::All) => vec![words(&["dnf", "-y", "upgrade"])],
        ("suse", Kind::Security) => vec![zypper(&["patch", "--category", "security"])],
        ("suse", Kind::All) if rolling => vec![zypper(&["dist-upgrade"])],
        ("suse", Kind::All) => vec![zypper(&["update"])],
        ("arch", Kind::All) => vec![words(&["pacman", "-Syu", "--noconfirm"])],
        _ => return Plan::Skip("NekoServer can't install Linux updates on this kind of Linux".into()),
    };
    Plan::Run(run)
}

/// The dry run the weekly night reads its security updates from, with the rule the monthly
/// night installs with (`upgrade --with-new-pkgs`): plain `upgrade` holds back an update
/// that needs a new package, so a security fix that needs one would never be listed.
fn security_simulation() -> Vec<String> {
    apt(&["-s", "upgrade", "--with-new-pkgs"])
}

/// The security updates waiting, from the dry run's answer (`security_simulation`) and its
/// error output (`err`): a dry run that failed or did not end is a failure, never "none
/// waiting".
fn security_listed(answer: Result<(i32, String)>, err: &str) -> Result<Vec<String>> {
    match answer {
        Ok((0, said)) => Ok(security_packages(&said)),
        Ok((code, said)) => Err(Error::new(&filled(
            "NekoServer couldn't list the waiting security updates (apt-get ended with exit code {code}): {error}",
            &[("code", &code), ("error", &reason(&said, err))],
        ))),
        Err(e) => Err(Error::new(&filled(
            "NekoServer couldn't list the waiting security updates: {error}",
            &[("error", &e)],
        ))),
    }
}

/// The installed packages the dry run would update from a security archive: its lines
/// "Inst openssl [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])".
/// A new package one of them needs ("Inst libnew (1.0 ...)", no version before) is not
/// named: `install --only-upgrade` brings it in as the update's dependency.
pub fn security_packages(simulated: &str) -> Vec<String> {
    let mut found: Vec<String> = simulated
        .lines()
        .filter_map(|line| line.strip_prefix("Inst "))
        .filter(|rest| rest.contains("-security"))
        .filter(|rest| {
            rest.split_whitespace()
                .nth(1)
                .is_some_and(|installed| installed.starts_with('['))
        })
        .filter_map(|rest| rest.split_whitespace().next())
        .filter(|name| {
            name.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"+-.:".contains(&b))
        })
        .map(str::to_string)
        .collect();
    found.sort();
    found.dedup();
    found
}

/// Whether the system disk can take a snapshot that the boot menu offers: snapper's root
/// configuration and a boot loader that lists its snapshots.
pub(crate) fn startable_snapshots() -> bool {
    let snapper = common::probe(
        &["snapper", "-c", "root", "list", "--columns", "number"],
        60,
    )
    .0 == 0;
    // grub-btrfs and limine-snapper-sync put a new snapshot in the boot menu only through
    // their own service (not on by default on Arch): pacman never rebuilds that menu.
    let served = |tool: &str, unit: &str| {
        Path::new(tool).exists()
            && common::probe(&["systemctl", "is-active", "--quiet", unit], 30).0 == 0
    };
    let menu_service = served("/etc/grub.d/41_snapshots-btrfs", "grub-btrfsd.service")
        || served(
            "/usr/bin/limine-snapper-sync",
            "limine-snapper-sync.service",
        );
    let boot_menu = [
        "/usr/lib/snapper/plugins/grub", // openSUSE's own (grub2-snapper-plugin)
        "/usr/lib/snapper/plugins/10-sdbootutil.snapper", // openSUSE's systemd-boot, GRUB2-BLS
    ];
    snapper && (menu_service || boot_menu.iter().any(|p| Path::new(p).exists()))
}

/// The description of NekoServer's own snapshots of the system disk. A format, never
/// reworded or translated: snapper keeps it for good, and NekoServer knows its own older
/// snapshots by it (`own_snapshots`), to remove them before they fill the system disk.
const SNAPSHOT_NAME: &str = "NekoServer: before the monthly system update";

/// The snapshot taken before the update, by its number. Of NekoServer's own snapshots,
/// only this one and the one before it stay: snapper removes old ones only through its
/// clean-up timer, which Arch leaves off, and each one keeps every file deleted since on
/// the system disk.
fn take_snapshot() -> Result<String> {
    let (code, said) = common::command(
        &[
            "snapper",
            "-c",
            "root",
            "create",
            "--type",
            "single",
            "--cleanup-algorithm",
            "number",
            "--print-number",
            "--description",
            SNAPSHOT_NAME,
        ],
        600,
    )?;
    if code != 0 {
        return Err(Error::new(&filled(
            "NekoServer couldn't take a snapshot of the system drive: {error}",
            &[("error", &said.trim())],
        )));
    }
    let (_, listed) = common::probe(
        &[
            "snapper",
            "-c",
            "root",
            "list",
            "--columns",
            "number,description",
        ],
        60,
    );
    let own = own_snapshots(&listed);
    if own.len() > 2 {
        let mut delete = vec!["snapper", "-c", "root", "delete"];
        delete.extend(own[..own.len() - 2].iter().map(String::as_str));
        if common::probe(&delete, 600).0 != 0 {
            println!("Linux updates: NekoServer couldn't delete its older snapshots of the system drive. To see them: sudo snapper list");
        }
    }
    Ok(said.trim().to_string())
}

/// The numbers of NekoServer's own snapshots in snapper's list ("number | description"
/// rows, split by "│" instead under a UTF-8 language setting), oldest first.
fn own_snapshots(listed: &str) -> Vec<String> {
    listed
        .lines()
        .filter_map(|line| line.split_once(['|', '│']))
        .filter(|(_, description)| description.trim() == SNAPSHOT_NAME)
        .map(|(number, _)| number.trim().to_string())
        .collect()
}

/// The containers running now, by name; or why Docker did not say (never "none"). One
/// Docker keeps restarting (an app that crashes since the update) is not running.
fn running_containers() -> std::result::Result<Vec<String>, String> {
    containers(common::command(
        &[
            "docker",
            "ps",
            "--filter",
            "status=running",
            "--format",
            "{{.Names}}",
        ],
        60,
    ))
}

/// The names in `docker ps`'s answer. One that failed or did not end in time is not known,
/// which is not the same as no app running.
fn containers(answer: Result<(i32, String)>) -> std::result::Result<Vec<String>, String> {
    let said = match answer {
        Ok((0, said)) => said,
        Ok((code, said)) => {
            return Err(filled(
                "docker ps ended with exit code {code}: {error}",
                &[("code", &code), ("error", &last_line(&said))],
            ))
        }
        Err(e) => return Err(filled("docker ps: {error}", &[("error", &e)])),
    };
    let mut names: Vec<String> = said
        .lines()
        .map(str::trim)
        .filter(|n| !n.is_empty())
        .map(str::to_string)
        .collect();
    names.sort();
    Ok(names)
}

/// Why the update is not started when the apps running before it are not known: without
/// them nothing could tell an app that did not come back.
fn no_baseline(why: &str, next: &str) -> Error {
    Error::new(&filled(
        "The Linux updates were not installed. Docker did not say which apps are running ({why}), so NekoServer couldn't check afterwards that every app runs again. They wait for {next}",
        &[("why", &why), ("next", &next)],
    ))
}

/// Those of `before` not running in `after`.
pub fn not_back(before: &[String], after: &[String]) -> Vec<String> {
    before
        .iter()
        .filter(|n| !after.contains(n))
        .cloned()
        .collect()
}

// The time limits of the job's parts. Together they stay within the 7 hours its
// service may run (modules/maintenance.py), so systemd never stops a package tool
// part-way through an install, which would leave half-installed packages behind.
/// The longest wait for another job's lock: long enough for the night's backups that
/// queued behind the monthly check (and are let in first) to finish.
const LOCK_WAIT: std::time::Duration = std::time::Duration::from_secs(90 * 60);
/// The least night left for the install to start, when the update time leaves that much.
const NIGHT_LEFT: libc::time_t = 60 * 60;
/// The longest wait for another refresh of the package lists to finish.
pub(crate) const LISTS_WAIT: std::time::Duration = std::time::Duration::from_secs(5 * 60);
/// The longest wait for another apt or dpkg install to finish (Debian only, so it shares
/// the snapshot's place in the time budget: snapshots are for rolling Linux only).
const DPKG_WAIT: std::time::Duration = std::time::Duration::from_secs(10 * 60);
/// Seconds the package lists may take to refresh.
const REFRESH_LIMIT: u64 = 30 * 60;
/// Seconds one install command may take, its stop when it runs out of time included.
const INSTALL_LIMIT: u64 = 4 * 3600 - common::STOP_GRACE;
/// How many times, 30 seconds apart, the apps are looked at after the install.
const APPS_BACK_LOOKS: u64 = 6;
/// The longest wait for a Family Nest job or a weekly USB copy to finish before the restart.
const NEST_WAIT: std::time::Duration = std::time::Duration::from_secs(20 * 60);
/// Seconds the job waits, holding its lock, for the restart it started to stop it.
const RESTART_WAIT: u64 = 10 * 60;

/// Whether the update time chosen (maintenance "time") leaves an hour of the night after
/// an hour for the night's own work (the app updates, the wait for their lock). An update
/// time later in the night (setup allows one up to its end) does not: such a night only
/// needs to last, or the install could never start. It is the time chosen that counts,
/// not when the job starts, so a long night's work never lets an install begin at the
/// very end.
fn hour_left(cfg: &Value) -> bool {
    let time = cfg["maintenance"]["time"].as_str().unwrap_or("02:30");
    let end = cfg["maintenance"]["night_end_hour"].as_i64().unwrap_or(6);
    time.split_once(':')
        .and_then(|(h, m)| Some(h.parse::<i64>().ok()? * 3600 + m.parse::<i64>().ok()? * 60))
        .is_some_and(|at| at + 2 * NIGHT_LEFT <= end * 3600)
}

pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::json(&cfgpath, 2_000_000);
    let kind = Kind::from(&a.value("kind", ""))?;
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let media = common::mount_path(cfg["media_mount"].as_str().unwrap_or(""))?;
    // The drives first: with the apps drive away its folder is a plain one on the system
    // disk, and the report (and the lock) would be written there. An extra drive away,
    // failing or read-only (films or the backups on a USB drive) does not hold them back:
    // they never use it. The media HDD away does, as Docker's start guard would keep every
    // app down after the updates restart Docker or the computer; the report says why.
    backup::reads_only(&[]);
    backup::recorded(a, kind.job(), backup::guard(&cfgpath, &data, &media))?;
    let os = std::fs::read_to_string("/etc/os-release").unwrap_or_default();
    // Never beside a backup, an app update or the monthly check (their lock, waited for),
    // nor while a NekoServer upgrade is at work.
    common::stage("waiting for a backup or another task to finish");
    let next = kind.next();
    let lock = match crate::maintenance::job_lock_within(&data, LOCK_WAIT) {
        // Setup lets go of this lock while it waits at a question, and keeps running: the
        // updates give way to it then too (Docker's own update restarts every app, a new
        // kernel restarts the computer).
        Ok(lock) if !common::setup_running() => lock,
        // Recorded, so the Backups page never keeps showing the last result for a night
        // whose updates were not installed.
        held => {
            let e = held
                .err()
                .unwrap_or_else(|| Error::of(ErrorKind::Postponed, common::POSTPONED));
            return recorded(&data, kind, &cfgpath, || {
                let given_up = lock_given_up(e, next)?;
                Ok(backup::Outcome {
                    partial: restart_still(given_up.partial, family(&os).map(|f| f.0)),
                })
            });
        }
    };
    let mut lock = Some(lock);
    common::stage("");
    let restarting = std::cell::Cell::new(false);
    let result = recorded(&data, kind, &cfgpath, || {
        // An upgrade at work, or its record left open for you, is no failure of these
        // updates: they are not installed, and the reason says where to look.
        if let Err(e) = crate::maintenance::no_upgrade() {
            return Ok(backup::Outcome {
                partial: restart_still(
                    Some(json!([filled(
                        "The Linux updates were not installed. {error}",
                        &[("error", &e)]
                    )])),
                    family(&os).map(|f| f.0),
                ),
            });
        }
        let Some((family, rolling)) = family(&os) else {
            println!("NekoServer can't install Linux updates on this kind of Linux, so nothing was installed.");
            return Ok(backup::Outcome { partial: None });
        };
        // Only Debian's plan depends on the lists: a night that installs nothing whatever
        // they say (a rolling Linux's security night, CentOS Stream's) never refreshes them,
        // so a mirror that is down for a moment does not fail it.
        let snapshot_ok = rolling && startable_snapshots();
        let skips = family != "debian"
            && matches!(plan(family, rolling, kind, &[], snapshot_ok), Plan::Skip(_));
        // The night that started this may have ended, or nearly, while another job held
        // the lock: recorded, so the Backups page never keeps showing the last result. An
        // install begun at the very end would restart Docker and the apps in the morning.
        let late = !crate::maintenance::night(&cfg)
            || (hour_left(&cfg) && !crate::maintenance::night_in(&cfg, NIGHT_LEFT));
        if late && !skips {
            return Ok(backup::Outcome {
                partial: restart_still(
                    Some(json!([filled(
                        "The Linux updates were not installed, because too little of the night was left. They wait for {next}",
                        &[("next", &next)],
                    )])),
                    Some(family),
                ),
            });
        }
        let not_fetched = refreshed_lists(family, skips)?;
        finish_cut_off_install(family)?;
        let security = security_updates(family, kind)?;
        let commands = match plan(family, rolling, kind, &security, snapshot_ok) {
            Plan::Skip(why) => {
                let why = known_skip(why, not_fetched)?;
                println!("{}", filled("Linux updates: {why}.", &[("why", &why)]));
                // A rolling Linux's monthly night with no snapshot to start from installs
                // nothing, month after month: said, never a plain pass.
                let left = (rolling && kind == Kind::All && !snapshot_ok).then(|| json!([why]));
                return Ok(backup::Outcome {
                    partial: restart_still(left, Some(family)),
                });
            }
            Plan::Run(commands) => commands,
        };
        // The apps running now, to check each one runs again after: not known, nothing is
        // installed (a check against no list would pass whatever stayed down).
        let before = running_containers().map_err(|why| no_baseline(&why, next))?;
        before_install(family, snapshot_ok)?;
        // A package tool that stops part-way (apt's exit 100) leaves what it installed
        // before: the restart it needs and the apps are still looked at below.
        let (tool_asks_restart, printed, stopped) = install_all(&commands);
        let installed: Vec<&str> = crate::system_check::upgraded(&printed).collect();
        if !installed.is_empty() {
            println!(
                "{}",
                filled(
                    "Linux updates: these packages were installed or updated: {packages}",
                    &[("packages", &Technical(listed(installed.iter(), How::And)))]
                )
            );
        }
        // As the System tab checks it: Fedora, RHEL and openSUSE keep the old kernels and
        // write no flag file, so a new kernel there is found by comparing kernels or by
        // asking dnf or zypper.
        // On Debian and Arch also a new glibc or systemd, which no check there sees.
        let restart = tool_asks_restart
            || crate::system_check::restart_required(family)
            || crate::system_check::restart_package(&printed).is_some();
        // The System tab looks again when no restart follows, so it no longer lists the
        // updates just installed, and says when the restart is needed today. After a
        // restart its timer looks once the computer is up.
        let look_again = || {
            let _ = common::probe(
                &[
                    "systemctl",
                    "start",
                    "--no-block",
                    "nekoserver-system-check.service",
                ],
                30,
            );
        };
        let failed_step = step_failed(&printed);
        if let Some(line) = failed_step.as_ref().filter(|_| restart) {
            look_again();
            return Err(Error::new(&filled(
                "The Linux updates were installed, but a step after them failed ({error}). Your server was not restarted, because it might not start again: the boot files of a new kernel may be missing. Read what the package tool said and fix it, then restart. A full /boot is the usual cause",
                &[("error", &line)],
            )));
        }
        common::stage("checking every app runs again");
        let missing = apps_back(&before);
        // A Family Nest backup or restore, or a weekly USB copy, does not hold the jobs' lock
        // for its whole run and can take hours: the restart waits a while for it, and is
        // left for later rather than cut it off.
        let nest = common::json(Path::new(crate::nest::fact("settings")), 64_000);
        // An install that stopped part-way is never finished by a restart: what stopped it
        // is put right first.
        let restart_now = restart && stopped.is_none();
        if restart_now && backup_elsewhere(&nest) {
            wait_for_backups(&nest, &mut lock, &data);
        }
        // The night is looked at again now: waiting for the lock and installing can take
        // hours, and a restart is never started once people may be using the server.
        let after = after_updates(
            restart,
            restart_now
                && lock.is_some()
                && crate::maintenance::night(&cfg)
                && !backup_elsewhere(&nest)
                && !common::setup_running(),
        );
        let scheduled = match after {
            After::Restart => {
                // Started a minute from now, so this report is written first.
                let (code, said) = common::probe(
                    &[
                        "shutdown",
                        "-r",
                        "+1",
                        "NekoServer restarts your server to finish the Linux updates",
                    ],
                    30,
                );
                let scheduled = restart_scheduled(code, &said);
                restarting.set(scheduled.is_ok());
                say_restart(&scheduled);
                scheduled
            }
            After::Later => {
                println!(
                    "{}",
                    filled(
                        "Linux updates: installed. {restart}.",
                        &[("restart", &RESTART_LATER)]
                    )
                );
                Ok(())
            }
            After::Nothing => {
                println!("Linux updates: installed.");
                Ok(())
            }
        };
        if after != After::Restart {
            look_again();
        }
        stopped_part_way(stopped, restart, &missing)?;
        let mut left = left_over(&after, &scheduled, &missing);
        left.extend(crate::system_check::unsupported(&os, common::now()));
        // Without a restart now it is still said: the next restart (a power cut) needs the
        // boot files too.
        left.extend(failed_step.map(|line| filled(
            "A step after the Linux updates failed ({error}). If that step writes the boot files, your server might not start again after a restart. Read what the package tool said and fix it. A full /boot is the usual cause",
            &[("error", &line)],
        )));
        // apt-get update still ends with 0 then, and the updates from there wait.
        left.extend(not_fetched.map(|line| filled(
            "Some package lists couldn't be downloaded ({error}), so the newest updates from there were not installed. They wait for {next}",
            &[("error", &line), ("next", &next)],
        )));
        left.extend(left_by_package_tools(&printed));
        Ok(backup::Outcome {
            partial: (!left.is_empty()).then(|| json!(left)),
        })
    });
    if restarting.get() {
        // The restart is a minute away. This job keeps the backups' lock until the restart
        // stops it, so a backup waiting behind the updates starts after the restart, never
        // in the minute before it.
        std::thread::sleep(std::time::Duration::from_secs(RESTART_WAIT));
    }
    result
}

/// The apps of `before` not running again after the install. Some come back later than
/// others (qBittorrent waits for its VPN, Immich for its database): looked at every 30
/// seconds until all run, APPS_BACK_LOOKS times.
fn apps_back(before: &[String]) -> std::result::Result<Vec<String>, String> {
    let mut missing = Ok(vec![]);
    for _ in 0..APPS_BACK_LOOKS {
        std::thread::sleep(std::time::Duration::from_secs(30));
        missing = running_containers().map(|after| not_back(before, &after));
        if missing.as_ref().is_ok_and(Vec::is_empty) {
            break;
        }
    }
    missing
}

/// What the job's log says once the restart was asked for (`scheduled`) or could not be.
fn say_restart(scheduled: &std::result::Result<(), String>) {
    match scheduled {
        Ok(()) => {
            println!("Linux updates: installed. Your server restarts in a minute to finish them.")
        }
        Err(why) => println!(
            "{}",
            filled("Linux updates: installed. {why}.", &[("why", &why)])
        ),
    }
}

/// The updates the package tools left out (in `printed`, what they said) that a person
/// must choose to install, in the night's report: apt's kept-back ones that a full
/// upgrade installs (it takes another package away) and the ones dnf skipped (a
/// conflict, or a package they need is missing). Updates kept back as set (Ubuntu's
/// phased ones, a held or locked package, another vendor's) and what autoremove took
/// away are only noted in the log.
fn left_by_package_tools(printed: &str) -> Vec<String> {
    let kept = apt_listed(
        printed,
        "The following packages have been kept back:",
        "Not upgrading:",
    );
    let full_upgrade = if kept.is_empty() {
        String::new()
    } else {
        common::probe(&["apt-get", "-s", "full-upgrade"], 300).1
    };
    let choose = installed_by(&full_upgrade, &kept);
    let skipped = dnf_skipped(printed);
    let mut noted: Vec<String> = kept.into_iter().filter(|n| !choose.contains(n)).collect();
    noted.extend(listed_after(printed, "will NOT be installed:"));
    if !noted.is_empty() {
        println!("{}", filled(
            "Linux updates: these packages were left as they are, because of a setting or their maker. You don't need to do anything: {packages}",
            &[("packages", &Technical(listed(noted.iter(), How::And)))],
        ));
    }
    let removed = apt_listed(
        printed,
        "The following packages will be REMOVED:",
        "REMOVING:",
    );
    if !removed.is_empty() {
        println!("{}", filled(
            "Linux updates: these packages were removed, because nothing needs them any more: {packages}",
            &[("packages", &Technical(listed(removed.iter(), How::And)))],
        ));
    }
    let mut left = vec![];
    left.extend((!choose.is_empty()).then(|| filled(
        "These updates were not installed, because installing them would remove another package: {packages}. Install them yourself when you are at the server. This command first shows what it would remove: sudo apt full-upgrade",
        &[("packages", &Technical(listed(choose.iter(), How::And)))],
    )));
    left.extend((!skipped.is_empty()).then(|| filled(
        "These updates were not installed: {packages}. A version lock keeps them back, they conflict with another package, or a package they need is missing. If you did not lock them, install them yourself when you are at the server. This command first shows what it would remove: sudo dnf upgrade --allowerasing",
        &[("packages", &Technical(listed(skipped.iter(), How::And)))],
    )));
    left
}

/// Refreshes the package lists, unless the night installs nothing whatever they say
/// (`skips`). Returns the first list that could not be downloaded, if one could not.
fn refreshed_lists(family: &str, skips: bool) -> Result<Option<String>> {
    let refresh: &[&str] = match family {
        "debian" => &["apt-get", "-o", "DPkg::Lock::Timeout=600", "update"],
        "fedora" | "rhel" | "centos" => &["dnf", "-q", "makecache"],
        "suse" => &["zypper", "--non-interactive", "refresh"],
        _ => &[],
    };
    if !refresh.is_empty() && !skips {
        wait_for_lock(Path::new(APT_LISTS_LOCK), LISTS_WAIT);
        common::stage("refreshing the package lists");
        let (code, said) = common::command(refresh, REFRESH_LIMIT)?;
        if code != 0 {
            return Err(Error::new(&filled(
                "NekoServer couldn't refresh the package lists: {error}",
                &[("error", &reason(&said, &common::last_stderr()))],
            )));
        }
        return Ok(fetch_failure(&format!("{said}\n{}", common::last_stderr())));
    }
    Ok(None)
}

/// On Debian, has dpkg set up the packages an install that was cut off left half set up.
fn finish_cut_off_install(family: &str) -> Result<()> {
    // An install that was cut off left packages half set up, and apt refuses to run
    // ("dpkg was interrupted"), its dry run too, until dpkg sets them up. An install
    // still at work leaves the same files, so it is waited for first.
    if family == "debian" {
        wait_for_lock(Path::new(DPKG_LOCK), DPKG_WAIT);
    }
    if family == "debian"
        && dpkg_interrupted(Path::new("/var/lib/dpkg/updates"), Path::new(DPKG_LOCK))
    {
        common::stage("finishing an installation that was cut off");
        let (code, said) = common::command(&DPKG_REPAIR, INSTALL_LIMIT)?;
        if code != 0 {
            return Err(Error::new(&filled(
                "dpkg couldn't finish an installation that had been cut off: {error}",
                &[("error", &reason(&said, &common::last_stderr()))],
            )));
        }
    }
    Ok(())
}

/// The security updates waiting, as apt's dry run lists them: only on Debian's weekly
/// night, the one that installs security updates alone.
fn security_updates(family: &str, kind: Kind) -> Result<Vec<String>> {
    if family == "debian" && kind == Kind::Security {
        let simulation = security_simulation();
        let argv: Vec<&str> = simulation.iter().map(String::as_str).collect();
        security_listed(common::command(&argv, 600), &common::last_stderr())
    } else {
        Ok(vec![])
    }
}

/// What comes just before the install: a snapshot of the system disk when the boot menu
/// can start it (`snapshot_ok`), and on Arch, pacman's lock left by a run that was cut off.
fn before_install(family: &str, snapshot_ok: bool) -> Result<()> {
    if snapshot_ok {
        common::stage("taking a snapshot of the system drive");
        println!("{}", filled(
            "Linux updates: a snapshot of the system drive was taken first (number {number}). You can choose it in the boot menu.",
            &[("number", &take_snapshot()?)],
        ));
    }
    if family == "arch" {
        clear_stale_lock(Path::new("/var/lib/pacman/db.lck"));
    }
    Ok(())
}

/// Runs one install command, and once more when the package tool asks for that, adding
/// what it said to `printed`. True when the tool says the computer needs a restart.
fn install_command(argv: &[&str], printed: &mut String) -> Result<bool> {
    let started = std::time::Instant::now();
    let mut again = true;
    loop {
        // A second run shares the first one's time limit.
        let left = INSTALL_LIMIT
            .saturating_sub(started.elapsed().as_secs())
            .max(60);
        let (code, said) = common::command(argv, left)?;
        let told = format!("{said}\n{}\n", common::last_errors());
        printed.push_str(&told);
        match ended(argv[0], code) {
            Ended::Done => return Ok(false),
            Ended::NeedsRestart => return Ok(true),
            Ended::RunAgain if again => again = false,
            Ended::RunAgain | Ended::Failed => {
                // apt's last line ("Sub-process /usr/bin/dpkg returned an error code")
                // names no package; dpkg lists the ones it could not set up before it.
                let failed = listed_after(&told, "Errors were encountered while processing:");
                let sentence = if failed.is_empty() {
                    "{program} stopped before every update was installed: {error}"
                } else {
                    "{program} stopped before every update was installed: {error}. These packages couldn't be set up: {packages}"
                };
                return Err(Error::new(&filled(
                    sentence,
                    &[
                        ("program", &Technical(argv[0])),
                        ("error", &reason(&said, &common::last_stderr())),
                        ("packages", &Technical(listed(&failed, How::And))),
                    ],
                )));
            }
        }
    }
}

/// Runs the install commands in turn. Returns whether a package tool asks for a restart,
/// what the tools said, and the error of the one that stopped part-way, if one did: the
/// commands after it are not run.
fn install_all(commands: &[Vec<String>]) -> (bool, String, Option<Error>) {
    let mut tool_asks_restart = false;
    let mut printed = String::new();
    let mut stopped = None;
    for command in commands {
        common::stage("installing the Linux updates");
        let argv: Vec<&str> = command.iter().map(String::as_str).collect();
        match install_command(&argv, &mut printed) {
            Ok(asks) => tool_asks_restart |= asks,
            Err(e) => {
                stopped = Some(e);
                break;
            }
        }
    }
    (tool_asks_restart, printed, stopped)
}

/// The night's failure when an install stopped part-way (`stopped`): what stopped it, the
/// restart the updates installed before it need, and the apps not running again.
fn stopped_part_way(
    stopped: Option<Error>,
    restart: bool,
    missing: &std::result::Result<Vec<String>, String>,
) -> Result<()> {
    let Some(e) = stopped else {
        return Ok(());
    };
    let mut said = vec![e.to_string()];
    if restart {
        said.push(
            "The updates that were installed before it need a restart when that is fixed".into(),
        );
    }
    said.extend(left_over(&After::Nothing, &Ok(()), missing));
    Err(Error::new(&sentences(said)))
}

/// Waits up to NEST_WAIT for a Family Nest backup or restore, or a weekly USB copy, at
/// work to finish. The weekly USB copy needs the jobs' `lock` for its Nextcloud and
/// settings steps: it is let go as soon as the copy is seen at work, also when the copy
/// starts during the wait, and taken again after it (at once, on the apps drive `data`,
/// or no restart). A Family Nest job never takes it: kept then, so the backups waiting
/// behind these updates do not take it meanwhile.
fn wait_for_backups(nest: &Value, lock: &mut Option<std::fs::File>, data: &Path) {
    let waited = std::time::Instant::now();
    while backup_elsewhere(nest) && waited.elapsed() < NEST_WAIT {
        if common::operation_elsewhere(Path::new(crate::backup::USB_LOCK)) {
            drop(lock.take());
        }
        common::stage(
            "waiting for a Family Nest task or the weekly USB copy to finish before the restart",
        );
        std::thread::sleep(std::time::Duration::from_secs(60));
    }
    if lock.is_none() {
        *lock = crate::maintenance::job_lock_within(data, std::time::Duration::ZERO).ok();
    }
}

/// The first package list `apt-get update` could not download, from what it said: it
/// still ends with 0 then ("W: Failed to fetch ...", and an "Err:" line for the list),
/// keeping the old list.
pub(crate) fn fetch_failure(said: &str) -> Option<String> {
    let lines = || said.lines().map(str::trim);
    lines()
        .find(|line| {
            line.starts_with("W: Failed to fetch") || line.starts_with("E: Failed to fetch")
        })
        .or_else(|| lines().find(|line| line.starts_with("Err:")))
        .map(str::to_string)
}

/// Why nothing is installed, said only when it is known: "No security updates are
/// waiting" read from package lists that could not be downloaded (`not_fetched`) is not.
fn known_skip(why: String, not_fetched: Option<String>) -> Result<String> {
    match not_fetched {
        Some(failed) => Err(Error::new(&filled(
            "NekoServer couldn't refresh the package lists, so it can't tell which updates are waiting: {error}",
            &[("error", &failed)],
        ))),
        None => Ok(why),
    }
}

/// apt's lock on its package lists, held while it refreshes them.
pub(crate) const APT_LISTS_LOCK: &str = "/var/lib/apt/lists/lock";
/// dpkg's lock, held by apt or dpkg while it installs.
const DPKG_LOCK: &str = "/var/lib/dpkg/lock-frontend";

/// Waits, up to `max`, while another apt or dpkg (Ubuntu's own apt-daily and automatic
/// updates, at random times, also at night, or a person) holds `lock`: apt-get waits for
/// dpkg's lock only (DPkg::Lock::Timeout) and fails at once on the lists' one, and dpkg
/// itself never waits. Without apt there is no such lock.
pub(crate) fn wait_for_lock(lock: &Path, max: std::time::Duration) {
    let started = std::time::Instant::now();
    while started.elapsed() < max && common::operation_elsewhere(lock) {
        common::stage("waiting for the system's own apt or dpkg run to finish");
        std::thread::sleep(std::time::Duration::from_secs(1));
    }
}

/// Whether the weekly USB copy is at work, or a Family Nest job by its `settings`: this
/// home's own backup or restore, or a relative's backup into one of this server's slots
/// (none when Family Nest is off).
pub(crate) fn backup_elsewhere(settings: &Value) -> bool {
    use crate::nest::{client, host};
    common::operation_elsewhere(Path::new(crate::backup::USB_LOCK))
        || crate::nest::Place::from_settings(settings).is_ok_and(|place| {
            client::any_restore_at_work(&place)
                || (place.client_enabled() && client::backup_at_work(&place))
                || (place.host_enabled()
                    && host::slots(&place).iter().any(|slot| {
                        host::backup_at_work(&host::mount_of(
                            &place,
                            slot["id"].as_str().unwrap_or(""),
                        ))
                    }))
        })
}

/// A step after the install that failed while the package tool still ended with 0 (zypper
/// with 107): a pacman hook ("error: command failed to execute correctly") or an rpm
/// scriptlet ("scriptlet failed", "Non-fatal POSTTRANS scriptlet failure"). A new kernel's boot
/// files are written in such a step.
fn step_failed(said: &str) -> Option<String> {
    said.lines()
        .map(str::trim)
        .find(|line| {
            line.contains("command failed to execute correctly") || line.contains("scriptlet fail")
        })
        .map(str::to_string)
}

/// dpkg setting up the packages an install that was cut off left half set up, keeping a
/// settings file a person changed as apt does: without an answer to its question about
/// such a file, dpkg fails, and so would every later night.
const DPKG_REPAIR: [&str; 5] = [
    "dpkg",
    "--force-confdef",
    "--force-confold",
    "--configure",
    "-a",
];

/// Whether dpkg was cut off part-way: it left files in its `updates` folder, which apt
/// refuses to run beside, and no apt or dpkg holds its `lock` (one at work has them too).
fn dpkg_interrupted(updates: &Path, lock: &Path) -> bool {
    !common::operation_elsewhere(lock)
        && std::fs::read_dir(updates).is_ok_and(|mut files| files.next().is_some())
}

/// pacman's lock, removed when a pacman that was cut off left it behind (no program has
/// it open, as setup checks it: host.py PACMAN_LOCK); otherwise every later run would fail
/// with "unable to lock database". One in use is left alone.
fn clear_stale_lock(lock: &Path) {
    let open = std::fs::read_dir("/proc")
        .into_iter()
        .flatten()
        .flatten()
        .any(|process| {
            std::fs::read_dir(process.path().join("fd"))
                .into_iter()
                .flatten()
                .flatten()
                .any(|fd| std::fs::read_link(fd.path()).is_ok_and(|to| to == lock))
        });
    if !open && std::fs::remove_file(lock).is_ok() {
        println!("{}", filled(
            "Linux updates: a cut-off pacman had left its lock ({file}), and no program was using it. NekoServer deleted it.",
            &[("file", &Technical(lock.display()))],
        ));
    }
}

/// How a package tool's run ended, by its exit code.
#[derive(Debug, PartialEq)]
enum Ended {
    Done,
    /// Installed, and the computer needs a restart (zypper's 102).
    NeedsRestart,
    /// zypper updated itself first and asks for the same command once more (103).
    RunAgain,
    Failed,
}
fn ended(tool: &str, code: i32) -> Ended {
    match (tool, code) {
        (_, 0) => Ended::Done,
        ("zypper", 102) => Ended::NeedsRestart,
        ("zypper", 103) => Ended::RunAgain,
        // Everything installed, but a package's script failed: found by step_failed.
        ("zypper", 107) => Ended::Done,
        _ => Ended::Failed,
    }
}

/// Whether `shutdown -r +1` scheduled the restart: Ok, or why not, in words.
fn restart_scheduled(code: i32, said: &str) -> std::result::Result<(), String> {
    if code == 0 {
        return Ok(());
    }
    let why = if said.trim().is_empty() {
        filled("shutdown ended with exit code {code}", &[("code", &code)])
    } else {
        last_line(said)
    };
    Err(format!(
        "{RESTART_REFUSED} {why}. Restart your server yourself to finish the updates"
    ))
}
/// How restart_scheduled begins what it says when the restart could not be scheduled.
const RESTART_REFUSED: &str = "The restart could not be scheduled:";

/// `backup::execute_with` for the Linux updates of `kind`: its report also names the
/// lines of it that ask for the restart ("restart_lines"), so the dashboard takes them
/// away once the computer has started again, whatever their words (collect.rs
/// restart_done).
fn recorded(
    data: &Path,
    kind: Kind,
    cfgpath: &Path,
    run: impl FnOnce() -> Result<backup::Outcome>,
) -> Result<()> {
    let asked = std::cell::RefCell::new(vec![]);
    let result = backup::execute_with(Some(data), kind.job(), cfgpath, || {
        let outcome = run()?;
        let lines = outcome.partial.as_ref().and_then(Value::as_array);
        asked.replace(
            lines
                .into_iter()
                .flatten()
                .filter(|line| asks_restart(line.as_str().unwrap_or("")))
                .cloned()
                .collect(),
        );
        Ok(outcome)
    });
    let asked = asked.take();
    if !asked.is_empty() {
        let noted = ("restart_lines", json!(asked));
        let _ = backup::note_report(cfgpath, data, kind.job(), &["partial"], noted);
    }
    result
}

/// What the job's report says is left (its partial lines, shown on Backups and in Needs
/// attention): a restart left for later or not scheduled, and the apps not running again,
/// or that it is not known whether they do (`missing`: Docker did not say). Only a restart
/// that was scheduled leaves those out: they start again with the computer.
fn left_over(
    after: &After,
    scheduled: &std::result::Result<(), String>,
    missing: &std::result::Result<Vec<String>, String>,
) -> Vec<String> {
    let mut left = Vec::new();
    if *after == After::Later {
        left.push(RESTART_LATER.to_string());
    }
    if let Err(why) = scheduled {
        left.push(why.clone());
    }
    if *after == After::Restart && scheduled.is_ok() {
        return left;
    }
    match missing {
        Ok(down) if !down.is_empty() => left.push(filled(
            "These apps did not start again after the Linux updates: {apps}",
            &[("apps", &listed(down.iter(), How::And))],
        )),
        Ok(_) => {}
        Err(why) => left.push(filled(
            "NekoServer couldn't tell whether every app started again after the Linux updates: {why}",
            &[("why", &why)],
        )),
    }
    left
}

/// What follows the updates.
#[derive(Debug, PartialEq)]
enum After {
    /// A restart, a minute from now: one is needed, and the night still lasts.
    Restart,
    /// One is needed, but the night is over, or setup, a Family Nest job or the USB copy is
    /// at work: left for a person, and said (RESTART_LATER).
    Later,
    Nothing,
}
fn after_updates(restart: bool, in_night: bool) -> After {
    match (restart, in_night) {
        (true, true) => After::Restart,
        (true, false) => After::Later,
        (false, _) => After::Nothing,
    }
}
/// Said first of a night (of app updates or Linux updates) that installed none of them,
/// before why.
const NOT_INSTALLED: &str = "The updates were not installed";
/// The result of a night whose wait for the jobs' lock gave up. A wait that gave way to
/// setup or a page's job is a partial result: as an error it would leave the last report
/// shown (`backup::gave_way`).
pub(crate) fn lock_given_up(e: Error, next: &str) -> Result<backup::Outcome> {
    let why = filled(
        "{error}. The updates wait for {next}",
        &[("error", &e), ("next", &next)],
    );
    if !common::postponed(&e) {
        return Err(e.reworded(&why));
    }
    Ok(backup::Outcome {
        partial: Some(json!([sentences([NOT_INSTALLED, &why])])),
    })
}

/// Said when the restart an update needs is left for a person.
const RESTART_LATER: &str = "Your server needs a restart to finish these Linux updates, but it was not restarted. The night was over when they were installed, or setup, a Family Nest backup or restore, or the weekly USB copy was still running. Restart your server when nobody is using it. The Linux updates section of the Updates page shows that a restart is needed";

/// Said when nothing is installed but the restart an earlier run left for later is still
/// needed.
const RESTART_STILL: &str = "Your server still needs a restart to finish earlier Linux updates. Restart it when nobody is using it. The Linux updates section of the Updates page shows that a restart is needed";

/// Whether a line this release put in a system updates report asks for the restart
/// (RESTART_LATER, RESTART_STILL, or one restart_scheduled could not schedule).
fn asks_restart(line: &str) -> bool {
    line == RESTART_LATER || line == RESTART_STILL || line.starts_with(RESTART_REFUSED)
}

/// Whether a line of a system updates report written by 2.0.0-rc.13 or earlier, which
/// names no "restart_lines", asks for the restart: by its first words, as those releases
/// wrote them (OLD_RESTART_LINES).
pub(crate) fn old_asks_restart(line: &str) -> bool {
    OLD_RESTART_LINES
        .iter()
        .any(|start| line.starts_with(start))
}
/// How the lines that ask for the restart began in the reports of 2.0.0-rc.13,
/// and of the releases before rc.13. Never shown, never reworded.
const OLD_RESTART_LINES: [&str; 6] = [
    "Your server needs a restart",
    "Your server still needs a restart",
    "The restart could not be scheduled:",
    "the computer needs a restart",
    "the computer still needs a restart",
    "the restart could not be scheduled:",
];

/// The `partial` lines of a night that installs nothing, with RESTART_STILL while the
/// restart an earlier run left for later is still needed: said until it happens.
fn restart_still(partial: Option<Value>, family: Option<&str>) -> Option<Value> {
    let mut lines = partial
        .and_then(|p| p.as_array().cloned())
        .unwrap_or_default();
    if family.is_some_and(crate::system_check::restart_required) {
        lines.push(json!(RESTART_STILL));
    }
    (!lines.is_empty()).then(|| json!(lines))
}

fn last_line(said: &str) -> String {
    said.trim()
        .lines()
        .last()
        .unwrap_or("no reason given")
        .to_string()
}

/// The package names apt, dpkg or zypper lists on the indented lines after the line that
/// ends with `heading` ("The following packages have been kept back:", say).
fn listed_after(said: &str, heading: &str) -> Vec<String> {
    said.lines()
        .skip_while(|line| !line.trim().ends_with(heading))
        .skip(1)
        .take_while(|line| line.starts_with(' '))
        .flat_map(str::split_whitespace)
        .map(str::to_string)
        .collect()
}

/// What apt listed under a heading, in apt 2's words or in apt 3's (Debian 13, Ubuntu
/// 25.04 and newer).
fn apt_listed(said: &str, apt2: &str, apt3: &str) -> Vec<String> {
    let mut listed = listed_after(said, apt2);
    listed.extend(listed_after(said, apt3));
    listed
}

/// Those of `kept` that apt's dry run of a full upgrade (`dry_run`) installs ("Inst <name>").
fn installed_by(dry_run: &str, kept: &[String]) -> Vec<String> {
    let installs: Vec<&str> = dry_run
        .lines()
        .filter_map(|line| line.strip_prefix("Inst "))
        .filter_map(|rest| rest.split_whitespace().next())
        .collect();
    kept.iter()
        .filter(|name| installs.contains(&name.as_str()))
        .cloned()
        .collect()
}

/// The packages dnf skipped: the first column of its "Skipping packages with conflicts:"
/// and "Skipping packages with broken dependencies:" tables.
fn dnf_skipped(said: &str) -> Vec<String> {
    ["with conflicts:", "with broken dependencies:"]
        .iter()
        .flat_map(|heading| {
            said.lines()
                .skip_while(move |line| line.trim() != format!("Skipping packages {heading}"))
                .skip(1)
                .skip_while(|line| line.starts_with('('))
                .take_while(|line| line.starts_with(' '))
                .filter_map(|line| line.split_whitespace().next())
                .map(str::to_string)
        })
        .collect()
}

/// Why a package tool stopped: its last error line (`err`, where apt, dnf, zypper and
/// pacman write their errors), or its last output line when it wrote no error. apt's
/// closing notes ("N: See apt-secure(8) manpage…") name nothing, so they are passed over.
fn reason(said: &str, err: &str) -> String {
    let said = if err.trim().is_empty() { said } else { err };
    let lines: Vec<&str> = said.lines().filter(|l| !l.starts_with("N: ")).collect();
    last_line(&lines.join("\n"))
}

/// Whether the night should start the Linux updates of `kind` (maintenance.json
/// "maintenance": "security_updates" and "system_updates_monthly", on unless false).
pub fn wanted(cfg: &Value, kind: Kind) -> bool {
    let key = match kind {
        Kind::Security => "security_updates",
        Kind::All => "system_updates_monthly",
    };
    cfg["maintenance"][key] != false
}

/// Records the Linux updates of `kind` as not installed tonight (`said` says why), so the
/// Backups page never keeps showing the last result for a night that installed nothing.
pub fn not_started(kind: Kind, cfgpath: &Path, data: &Path, said: &str) {
    println!("{said}.");
    let os = std::fs::read_to_string("/etc/os-release").unwrap_or_default();
    let partial = restart_still(Some(json!([said])), family(&os).map(|f| f.0));
    // Its service's failure from an earlier night belongs to that night's report: cleared,
    // so the Backups page shows this report, not "Its service could not run".
    common::probe(&["systemctl", "reset-failed", &kind.unit()], 15);
    if let Err(e) = recorded(data, kind, cfgpath, || Ok(backup::Outcome { partial })) {
        println!("NekoServer couldn't save the report of the Linux updates: {e}");
    }
}

/// Start them (their own job, after the night's locks are let go), while the night lasts
/// (`in_night`). Not started, they are recorded as not installed (not_started).
pub fn start(kind: Kind, cfgpath: &Path, data: &Path, in_night: bool) {
    // An app's update left broken (or the monthly check's apps left closed) keeps the
    // maintenance journal, and its way back runs now or at the hourly retry: these
    // updates would take the jobs' lock first and keep those apps down for hours.
    let journal = Path::new(*crate::maintenance::JOURNAL);
    let held_back = if !in_night {
        Some("The Linux updates were not installed, because the night was over before they could start. They wait for {next}")
    } else if !journal.exists() {
        None
    } else if common::json(journal, 2_000_000)["kind"] == "audit" {
        Some("The Linux updates were not installed, because the apps that the monthly check stopped are being started again first. They wait for {next}")
    } else {
        Some("The Linux updates were not installed, because an app is being put back to its previous version first. They wait for {next}")
    };
    if let Some(sentence) = held_back {
        let said = filled(sentence, &[("next", &kind.next())]);
        return not_started(kind, cfgpath, data, &said);
    }
    let unit = kind.unit();
    match common::probe(&["systemctl", "start", "--no-block", &unit], 30) {
        (0, _) => println!("The Linux updates were started ({unit})."),
        _ => println!(
            "{}",
            filled(
                "NekoServer couldn't start the Linux updates. They wait for {next}.",
                &[("next", &kind.next())],
            )
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_family_comes_from_os_release() {
        assert_eq!(
            family("ID=debian\nVERSION_ID=\"12\"\n"),
            Some(("debian", false))
        );
        assert_eq!(
            family("ID=ubuntu\nID_LIKE=debian\n"),
            Some(("debian", false))
        );
        assert_eq!(family("ID=cachyos\nID_LIKE=arch\n"), Some(("arch", true)));
        assert_eq!(family("ID=fedora\n"), Some(("fedora", false)));
        assert_eq!(
            family("ID=\"rocky\"\nID_LIKE=\"rhel centos fedora\"\n"),
            Some(("rhel", false))
        );
        assert_eq!(
            family("ID=\"centos\"\nID_LIKE=\"rhel fedora\"\n"),
            Some(("centos", false))
        );
        assert_eq!(
            family("ID=\"opensuse-tumbleweed\"\nID_LIKE=\"opensuse suse\"\n"),
            Some(("suse", true))
        );
        assert_eq!(
            family("ID=\"opensuse-slowroll\"\nID_LIKE=\"opensuse suse\"\n"),
            Some(("suse", true))
        );
        assert_eq!(
            family("ID=\"opensuse-leap\"\nID_LIKE=\"suse opensuse\"\n"),
            Some(("suse", false))
        );
        assert_eq!(family("ID=gentoo\n"), None);
    }

    #[test]
    fn only_security_updates_on_the_weekly_night() {
        let simulated = "Inst openssl [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n\
            Inst libssl3 [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n\
            Inst nano [7.2-1] (7.2-1+deb12u1 Debian:12.9/stable [amd64])\n\
            Conf openssl (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n";
        let security = security_packages(simulated);
        assert_eq!(security, ["libssl3", "openssl"]);
        match plan("debian", false, Kind::Security, &security, false) {
            Plan::Run(commands) => {
                assert_eq!(commands.len(), 1);
                assert!(commands[0].contains(&"--only-upgrade".to_string()));
                assert!(commands[0].ends_with(&["libssl3".to_string(), "openssl".to_string()]));
                // A settings file a person changed is kept.
                assert!(commands[0].contains(&"Dpkg::Options::=--force-confold".to_string()));
            }
            other => panic!("{other:?}"),
        }
        assert!(matches!(
            plan("debian", false, Kind::Security, &[], false),
            Plan::Skip(_)
        ));
        assert_eq!(
            plan("fedora", false, Kind::Security, &[], false),
            Plan::Run(vec![words(&["dnf", "-y", "upgrade", "--security"])])
        );
        // CentOS Stream's dnf finds no security update ever: never said as installed.
        assert!(matches!(
            plan("centos", false, Kind::Security, &[], false),
            Plan::Skip(_)
        ));
    }

    #[test]
    fn a_security_fix_that_needs_a_new_package_is_listed_and_installed() {
        // Listed with the monthly night's rule, so an update needing a new package is not
        // held back out of the list.
        let simulation = security_simulation();
        assert_eq!(simulation[0], "apt-get");
        assert!(simulation.ends_with(&words(&["-s", "upgrade", "--with-new-pkgs"])));
        let simulated = "Inst libssl3 [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n\
            Inst libnew1 (1.0-1 Debian-Security:12/stable-security [amd64])\n\
            Inst openssl [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n";
        let security = security_listed(Ok((0, simulated.into())), "").unwrap();
        // The fix is counted; the new package it needs comes with it.
        assert_eq!(security, ["libssl3", "openssl"]);
        match plan("debian", false, Kind::Security, &security, false) {
            Plan::Run(commands) => assert!(commands[0]
                .windows(2)
                .any(|w| w == ["install", "--only-upgrade"])),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn a_dry_run_that_failed_is_never_nothing_waiting() {
        // apt writes its error to the error output, after "Reading package lists..."
        let failed = security_listed(
            Ok((100, "Reading package lists...\n".into())),
            "E: Could not get lock /var/lib/dpkg/lock\n",
        );
        let said = failed.unwrap_err().to_string();
        assert!(said.contains("apt-get ended with exit code 100"), "{said}");
        assert!(said.contains("Could not get lock"), "{said}");
        let cut = security_listed(
            Err(Error::new(
                "apt-get took longer than 10 minutes, NekoServer's time limit for it, so it was stopped",
            )),
            "",
        );
        assert!(cut.unwrap_err().to_string().contains("couldn't list"));
        assert_eq!(
            security_listed(Ok((0, String::new())), "").unwrap(),
            Vec::<String>::new()
        );
    }

    #[test]
    fn the_monthly_night_stays_within_this_linux_version() {
        match plan("debian", false, Kind::All, &[], false) {
            // upgrade (with new packages), never dist-upgrade or full-upgrade: nothing removed.
            Plan::Run(c) => {
                assert!(c[0].ends_with(&["upgrade".to_string(), "--with-new-pkgs".to_string()]));
                // Old kernels are removed after, so /boot never fills up.
                assert!(c[1].ends_with(&["autoremove".to_string(), "--purge".to_string()]));
            }
            other => panic!("{other:?}"),
        }
        assert_eq!(
            plan("suse", false, Kind::All, &[], false),
            Plan::Run(vec![words(&[
                "zypper",
                "--non-interactive",
                "update",
                "--auto-agree-with-licenses"
            ])])
        );
        // A licence to agree to never stops the security patches either.
        assert_eq!(
            plan("suse", false, Kind::Security, &[], false),
            Plan::Run(vec![words(&[
                "zypper",
                "--non-interactive",
                "patch",
                "--auto-agree-with-licenses",
                "--category",
                "security"
            ])])
        );
    }

    #[test]
    fn a_rolling_linux_updates_only_monthly_and_only_with_a_snapshot_to_start_from() {
        // The weekly night never says that the monthly one installs what it does not.
        let weekly = |snapshot| match plan("arch", true, Kind::Security, &[], snapshot) {
            Plan::Skip(why) => why,
            other => panic!("{other:?}"),
        };
        assert!(weekly(true).contains("The monthly night installs them all"));
        assert!(!weekly(false).contains("installs them all"));
        assert!(weekly(false).contains("Install them yourself"));
        // openSUSE's systemd-boot and GRUB2-BLS list snapper's snapshots too (sdbootutil).
        let source = include_str!("system_update.rs");
        let check = &source[source.find("fn startable_snapshots(").unwrap()..];
        assert!(check[..check.find("\n}\n").unwrap()]
            .contains("\"/usr/lib/snapper/plugins/10-sdbootutil.snapper\","));
        // grub-btrfs and Limine's sync only with their service on, which puts the new
        // snapshot in the menu.
        assert!(
            check.contains(r#"served("/etc/grub.d/41_snapshots-btrfs", "grub-btrfsd.service")"#)
        );
        assert!(check.contains("\"limine-snapper-sync.service\","));
        assert!(check.contains("snapper && (menu_service || boot_menu"));
        match plan("arch", true, Kind::All, &[], false) {
            Plan::Skip(why) => assert!(why.contains("no snapshot of the system drive"), "{why}"),
            other => panic!("{other:?}"),
        }
        assert_eq!(
            plan("arch", true, Kind::All, &[], true),
            Plan::Run(vec![words(&["pacman", "-Syu", "--noconfirm"])])
        );
        assert_eq!(
            plan("suse", true, Kind::All, &[], true),
            Plan::Run(vec![words(&[
                "zypper",
                "--non-interactive",
                "dist-upgrade",
                "--auto-agree-with-licenses"
            ])])
        );
    }

    /// Not started (the night over, or an app's way back first), they are recorded as not
    /// installed with the reason that fits, never only said in the log.
    #[test]
    fn updates_not_started_are_recorded() {
        let source = include_str!("system_update.rs");
        let body = &source[source.find("pub fn start(").unwrap()..];
        let body = &body[..body.find("systemctl").unwrap()];
        assert!(body.contains("return not_started(kind, cfgpath, data, &said);"));
        assert!(body.contains(r#"common::json(journal, 2_000_000)["kind"] == "audit""#));
        let record = &source[source.find("pub fn not_started(").unwrap()..];
        let record = &record[..record.find("\n}\n").unwrap()];
        assert!(record.contains("recorded(data, kind, cfgpath"));
        assert!(record.contains(r#"["systemctl", "reset-failed", &kind.unit()]"#));
        // An upgrade record left open (its way back failed) is not a failure every week.
        assert!(source.contains("if let Err(e) = crate::maintenance::no_upgrade() {"));
        assert!(!source.contains(&["maintenance::no_upgrade()", "?;"].concat()));
    }

    /// A package tool that stops part-way (apt's exit 100) leaves what it installed
    /// before: the night still says the restart it needs and the apps not running again.
    #[test]
    fn an_install_that_stopped_part_way_still_checks_the_restart_and_the_apps() {
        let source = include_str!("system_update.rs");
        assert!(!source.contains(&["install_command(&argv, &mut printed)", "?"].concat()));
        let install = &source[source.find("fn install_all(").unwrap()..];
        assert!(install[..install.find("\n}\n").unwrap()]
            .contains("Err(e) => {\n                stopped = Some(e);\n                break;"));
        let run = &source[source.find("pub fn run(").unwrap()..];
        let after = &run[run
            .find("let (tool_asks_restart, printed, stopped) = install_all(&commands);")
            .unwrap()..];
        let checked = after.find("let missing = apps_back(&before);").unwrap();
        // An app still starting at the first look is looked at again, minutes on.
        let back = &source[source.find("fn apps_back(").unwrap()..];
        assert!(back[..back.find("missing = running_containers()").unwrap()].ends_with(
            "for _ in 0..APPS_BACK_LOOKS {\n        std::thread::sleep(std::time::Duration::from_secs(30));\n        "
        ));
        assert!(
            checked
                < after
                    .find("stopped_part_way(stopped, restart, &missing)?;")
                    .unwrap()
        );
        assert!(after.contains("let restart_now = restart && stopped.is_none();"));
        let part_way = &source[source.find("fn stopped_part_way(").unwrap()..];
        assert!(part_way[..part_way.find("\n}\n").unwrap()]
            .contains("said.extend(left_over(&After::Nothing, &Ok(()), missing));"));
    }

    #[test]
    fn the_night_is_checked_again_after_the_wait_and_before_the_restart() {
        // The night that started the job was checked hours before: the wait for another
        // job's lock and the install can run into the morning.
        let source = include_str!("system_update.rs");
        let body = &source[source.find("pub fn run(").unwrap()..];
        let lock = body.find("job_lock_within(&data, LOCK_WAIT)").unwrap();
        // A wait that gave up is recorded in the job's report.
        assert!(body[lock..]
            .contains("held => {\n            let e = held\n                .err()\n                .unwrap_or_else(|| Error::of(ErrorKind::Postponed, common::POSTPONED));"));
        assert!(body.contains("lock_given_up(e, next)"));
        // A run that did not start says it waits for the next run of its kind, a week or
        // a month away.
        assert!(body.contains("let next = kind.next();"));
        assert_eq!(
            (Kind::Security.next(), Kind::All.next()),
            ("the next update night", "next month's check")
        );
        // The install starts only with an hour of the night left, or with the night still
        // on when the update time leaves less than two hours (one for the night's own work).
        // Counted from the update time chosen, not from when the job starts.
        let at = |time: &str| hour_left(&json!({"maintenance": {"time": time}}));
        assert!(at("02:30") && at("04:00") && !at("04:01") && !at("05:00"));
        assert!(!hour_left(
            &json!({"maintenance": {"time": "04:30", "night_end_hour": 5}})
        ));
        let first = body
            .find("let late = !crate::maintenance::night(&cfg)\n            || (hour_left(&cfg) && !crate::maintenance::night_in(&cfg, NIGHT_LEFT));")
            .unwrap();
        // A night that ended during the wait is recorded in the job's report too, unless
        // it installs nothing anyway (a rolling Linux's security night).
        assert!(
            body[first..].contains("if late && !skips {\n            return Ok(backup::Outcome {")
        );
        assert!(body.find("let skips = ").unwrap() < first);
        let install = body.find("install_all(&commands)").unwrap();
        assert!(lock < first && first < install);
        let restart = body.find("\"shutdown\",").unwrap();
        let guard = body
            .find("&& crate::maintenance::night(&cfg)\n                && !backup_elsewhere(&nest)\n                && !common::setup_running(),")
            .unwrap();
        assert!(install < guard && guard < restart);
        // Nor in the middle of the weekly USB copy, which holds only the USB drive's lock.
        let elsewhere = &source[source.find("fn backup_elsewhere(").unwrap()..];
        assert!(elsewhere[..elsewhere.find("\n}\n").unwrap()]
            .contains("common::operation_elsewhere(Path::new(crate::backup::USB_LOCK))"));
        // Nor while setup runs, though it let go of the lock at a question.
        assert!(body[lock..].contains("Ok(lock) if !common::setup_running() => lock,"));
        assert!(body[guard..restart].contains("After::Restart => {"));
    }
    #[test]
    fn the_restart_comes_while_the_backups_lock_is_still_held() {
        // A backup waiting behind the updates must not start in the minute before the
        // restart: after the report, the job keeps the lock until the restart stops it.
        let source = include_str!("system_update.rs");
        let body = &source[source.find("pub fn run(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        let lock = body.find("let lock = ").unwrap();
        let report = body.find("let result = recorded(").unwrap();
        let scheduled = body.find("restarting.set(scheduled.is_ok());").unwrap();
        let reported = body.find("\n    });\n").unwrap();
        let wait = body
            .find("std::thread::sleep(std::time::Duration::from_secs(RESTART_WAIT))")
            .unwrap();
        assert!(lock < report && report < scheduled && scheduled < reported && reported < wait);
        assert!(body[reported..wait].contains("if restarting.get() {"));
        // The wait outlasts the minute before the restart.
        assert!(body.contains("\"+1\"") && RESTART_WAIT > 60);
        // The weekly USB copy waited for needs the lock itself: let go during that wait, and
        // with it not taken again at once, no restart.
        // A Family Nest job does not need it: kept then.
        let wait = body
            .find("wait_for_backups(&nest, &mut lock, &data);")
            .unwrap();
        let waits = &source[source.find("fn wait_for_backups(").unwrap()..];
        let pass = &waits[waits.find("while backup_elsewhere(nest)").unwrap()..];
        assert!(
            pass.find("drop(lock.take());").unwrap() < pass.find("std::thread::sleep").unwrap()
        );
        assert!(pass.contains("if lock.is_none() {\n        *lock = crate::maintenance::job_lock_within(data, std::time::Duration::ZERO).ok();"));
        assert!(body[wait..].contains("&& lock.is_some()"));
        assert!(body.trim_end().ends_with("result"));
    }
    #[test]
    fn the_job_fits_within_its_service_time_limit() {
        // The lock wait, the wait for another refresh, the refresh, the simulated upgrade (10 minutes), the snapshot
        // (rolling Linux only) or the wait for another dpkg (Debian only), one install, the looks at the apps, the wait for a Family Nest
        // backup and the wait for the restart,
        // against the unit's limit.
        let unit = include_str!("../../modules/maintenance.py");
        let at = unit.find("'nekoserver-system-update@.service'").unwrap();
        assert!(unit[at..at + 600].contains("'TimeoutStartSec=7h\\n'"));
        let longest = LOCK_WAIT.as_secs()
            + LISTS_WAIT.as_secs()
            + REFRESH_LIMIT
            + 600
            + DPKG_WAIT.as_secs().max(600)
            + INSTALL_LIMIT
            + common::STOP_GRACE
            + 30 * APPS_BACK_LOOKS
            + NEST_WAIT.as_secs()
            + RESTART_WAIT;
        assert!(longest < 7 * 3600, "{longest} seconds");
        // Long enough for the night's backups queued behind the monthly check.
        assert!(LOCK_WAIT.as_secs() >= 90 * 60);
    }
    #[test]
    fn a_kernel_security_update_is_found_on_the_weekly_night() {
        assert!(security_simulation().contains(&"--with-new-pkgs".to_string()));
        // What the simulation lists for a kernel security update with its new package.
        let said = "Inst linux-image-6.1.0-31-amd64 (6.1.128-1 Debian-Security:12/stable-security [amd64])\n\
            Inst linux-image-amd64 [6.1.124-1] (6.1.128-1 Debian-Security:12/stable-security [amd64])\n\
            Conf linux-image-amd64 (6.1.128-1 Debian-Security:12/stable-security [amd64])\n";
        let found = security_packages(said);
        assert!(
            found.contains(&"linux-image-amd64".to_string()),
            "{found:?}"
        );
    }
    #[test]
    fn lists_that_could_not_be_downloaded_are_never_nothing_waiting() {
        // apt-get update ends with 0 when a list could not be downloaded.
        let said = "Hit:1 http://deb.debian.org/debian bookworm InRelease\n\
            Err:2 http://security.debian.org/debian-security bookworm-security InRelease\n  \
            Temporary failure resolving 'security.debian.org'\n\
            Reading package lists...\n\
            W: Failed to fetch http://security.debian.org/debian-security/dists/bookworm-security/InRelease  Temporary failure resolving 'security.debian.org'\n\
            W: Some index files failed to download. They have been ignored, or old ones used instead.\n";
        let failed = fetch_failure(said).unwrap();
        assert!(
            failed.starts_with("W: Failed to fetch http://security.debian.org"),
            "{failed}"
        );
        // Only the list on standard output (the warnings are on the error output).
        let out = said.lines().take(3).collect::<Vec<_>>().join("\n");
        assert!(fetch_failure(&out).unwrap().starts_with("Err:2"));
        let why = match plan("debian", false, Kind::Security, &[], false) {
            Plan::Skip(why) => why,
            other => panic!("{other:?}"),
        };
        let said = known_skip(why.clone(), Some(failed))
            .unwrap_err()
            .to_string();
        assert!(said.contains("couldn't refresh"), "{said}");
        // Every list downloaded: nothing waiting is said.
        assert_eq!(
            fetch_failure(
                "Hit:1 http://deb.debian.org/debian bookworm InRelease\nReading package lists...\n"
            ),
            None
        );
        assert_eq!(known_skip(why.clone(), None).unwrap(), why);
    }
    #[test]
    fn lists_that_could_not_be_downloaded_are_said_after_an_install() {
        let source = include_str!("system_update.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        let report = &run[run.find("let mut left = left_over(").unwrap()..];
        assert!(report[..report.find("Ok(backup::Outcome").unwrap()]
            .contains("left.extend(not_fetched.map("));
    }
    #[test]
    fn a_night_that_installs_nothing_does_not_refresh_the_lists() {
        let skips = |family, rolling| {
            matches!(
                plan(family, rolling, Kind::Security, &[], false),
                Plan::Skip(_)
            )
        };
        assert!(skips("suse", true) && skips("centos", false));
        assert!(!skips("fedora", false) && !skips("suse", false));
        let source = include_str!("system_update.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        assert!(
            run.find("let skips = family != \"debian\"").unwrap()
                < run.find("REFRESH_LIMIT").unwrap()
        );
        assert!(run.contains("if !refresh.is_empty() && !skips {"));
    }
    #[test]
    fn a_refresh_of_the_lists_at_work_is_waited_for() {
        let lock = crate::testkit::temp_dir().join(format!("nk-lists-lock-{}", std::process::id()));
        std::fs::write(&lock, "").unwrap();
        let free = std::time::Instant::now();
        wait_for_lock(&lock, std::time::Duration::from_secs(5));
        assert!(free.elapsed().as_secs() < 2);
        let mut holder = std::process::Command::new("flock")
            .arg(&lock)
            .args(["sleep", "30"])
            .spawn()
            .unwrap();
        while !common::operation_elsewhere(&lock) {
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        let held = std::time::Instant::now();
        wait_for_lock(&lock, std::time::Duration::from_secs(2));
        assert!(held.elapsed().as_secs() >= 2);
        holder.kill().unwrap();
        holder.wait().unwrap();
        std::fs::remove_file(&lock).unwrap();
    }
    #[test]
    fn zyppers_restart_and_run_again_answers_are_not_failures() {
        assert_eq!(ended("zypper", 102), Ended::NeedsRestart);
        assert_eq!(ended("zypper", 103), Ended::RunAgain);
        assert_eq!(ended("zypper", 0), Ended::Done);
        assert_eq!(ended("zypper", 104), Ended::Failed);
        // Installed, with a failed package script that rpm names, as for dnf.
        assert_eq!(ended("zypper", 107), Ended::Done);
        let zypper =
            "warning: %post(kernel-default-6.12.0-1.1.x86_64) scriptlet failed, exit status 1\n";
        assert!(step_failed(zypper).is_some());
        // Other tools have no such codes.
        assert_eq!(ended("apt-get", 102), Ended::Failed);
        assert_eq!(ended("dnf", 0), Ended::Done);
    }
    #[test]
    fn a_package_tools_error_is_the_reason_never_its_last_output_line() {
        let err = "E: dpkg was interrupted, you must manually run 'dpkg --configure -a' to correct the problem.\n";
        assert_eq!(
            reason(
                "Reading package lists...\nReading state information...\n",
                err
            ),
            err.trim()
        );
        assert_eq!(reason("", ""), "no reason given");
        assert_eq!(reason("Error: nothing to do\n", ""), "Error: nothing to do");
        // A third-party repository whose key expired: the repository is named.
        let unsigned = "W: GPG error: https://repo.example InRelease: EXPKEYSIG 1234\n\
            E: The repository 'https://repo.example stable InRelease' is not signed.\n\
            N: Updating from such a repository can't be done securely, and is therefore disabled by default.\n\
            N: See apt-secure(8) manpage for repository creation and user configuration details.\n";
        assert_eq!(
            reason("", unsigned),
            "E: The repository 'https://repo.example stable InRelease' is not signed."
        );
    }
    #[test]
    fn a_busy_or_cut_off_package_tool_does_not_fail_the_night() {
        // apt waits for dpkg's lock.
        for kind in [Kind::Security, Kind::All] {
            let Plan::Run(c) = plan("debian", false, kind, &words(&["openssl"]), false) else {
                panic!()
            };
            assert!(
                c[0].contains(&"DPkg::Lock::Timeout=600".to_string()),
                "{c:?}"
            );
        }
        // Before the dry run of the security updates, which apt refuses until then.
        let source = include_str!("system_update.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        assert!(
            run.find("common::command(&DPKG_REPAIR").unwrap()
                < run.find("security_simulation()").unwrap()
        );
        // Without a question about a settings file a person changed.
        assert!(
            DPKG_REPAIR.contains(&"--force-confold")
                && DPKG_REPAIR.ends_with(&["--configure", "-a"])
        );
        // A dpkg that was cut off is found by the files it left behind.
        let dir = crate::testkit::temp_dir().join(format!("nk-pacman-lock-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let absent = dir.join("absent");
        assert!(!dpkg_interrupted(&dir, &absent));
        assert!(!dpkg_interrupted(&absent, &absent));
        // pacman's lock left behind is removed; one a program has open is kept.
        let lock = dir.join("db.lck");
        let held = std::fs::File::create(&lock).unwrap();
        clear_stale_lock(&lock);
        assert!(lock.exists());
        assert!(dpkg_interrupted(&dir, &absent));
        drop(held);
        clear_stale_lock(&lock);
        assert!(!lock.exists());
        // An apt or dpkg still at work has the same files, and holds dpkg's lock.
        let frontend = dir.join("lock-frontend");
        std::fs::write(&frontend, "").unwrap();
        let mut dpkg = std::process::Command::new("flock")
            .arg(&frontend)
            .args(["sleep", "30"])
            .spawn()
            .unwrap();
        while !common::operation_elsewhere(&frontend) {
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        assert!(!dpkg_interrupted(&dir, &frontend));
        dpkg.kill().unwrap();
        dpkg.wait().unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
    }
    #[test]
    fn a_failed_boot_files_step_stops_the_restart() {
        let pacman = "(2/4) Updating linux initcpios...\n==> ERROR: No space left on device\nerror: command failed to execute correctly\n";
        assert_eq!(
            step_failed(pacman).as_deref(),
            Some("error: command failed to execute correctly")
        );
        let dnf = "Non-fatal POSTTRANS scriptlet failure in rpm package kernel-core\n";
        assert!(step_failed(dnf).is_some());
        assert_eq!(step_failed("(2/4) Updating linux initcpios...\n"), None);
        // Found among every line of the error output, not only its last one.
        common::command(&["sh", "-c", "echo 'warning: %posttrans(kernel-core) scriptlet failed' >&2; echo 'warning: another line' >&2"], 10).unwrap();
        assert!(step_failed(&common::last_errors()).is_some());
        // Looked at before the restart, which it stops; without one it is still reported.
        let source = include_str!("system_update.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        let check = run
            .find("failed_step.as_ref().filter(|_| restart)")
            .unwrap();
        assert!(check < run.find("\"shutdown\",").unwrap());
        assert!(run.contains("left.extend(failed_step.map("));
        // The System tab looks again then too, so it stops listing the updates installed.
        assert!(run[check..].starts_with("failed_step.as_ref().filter(|_| restart) {\n            look_again();\n            return Err("));
    }
    #[test]
    fn apps_not_running_again_are_named() {
        let before = words(&["jellyfin", "immich_server", "neko-navidrome"]);
        let after = words(&["immich_server", "neko-navidrome"]);
        assert_eq!(not_back(&before, &after), ["jellyfin"]);
        // An app Docker keeps restarting is not counted as running.
        assert!(include_str!("system_update.rs").contains(&["\"status=", "running\","].concat()));
    }

    #[test]
    fn a_restart_is_started_only_while_the_night_lasts() {
        assert_eq!(after_updates(true, true), After::Restart);
        assert_eq!(after_updates(true, false), After::Later);
        assert_eq!(after_updates(false, true), After::Nothing);
        assert_eq!(after_updates(false, false), After::Nothing);
        // The night is looked at again after the updates, just before the restart.
        let source = include_str!("system_update.rs");
        let run =
            &source[source.find("pub fn run(").unwrap()..source.find("fn last_line").unwrap()];
        let looked = run.rfind("crate::maintenance::night(&cfg)").unwrap();
        assert!(looked > run.find("install_all(&commands)").unwrap());
        assert!(looked < run.find("\"shutdown\"").unwrap());
    }

    #[test]
    fn the_packages_dpkg_could_not_set_up_are_named() {
        let said = "Setting up nvidia-dkms-535 (535.183-0ubuntu1) ...\nError! Bad return status for module build on kernel: 6.8.0-50-generic (x86_64)\ndpkg: error processing package nvidia-dkms-535 (--configure):\nErrors were encountered while processing:\n nvidia-dkms-535\n nvidia-driver-535\nE: Sub-process /usr/bin/dpkg returned an error code (1)\n";
        assert_eq!(
            listed_after(said, "Errors were encountered while processing:"),
            ["nvidia-dkms-535", "nvidia-driver-535"]
        );
        let source = include_str!("system_update.rs");
        let install = &source[source.find("fn install_command(").unwrap()..];
        let install = &install[..install.find("\n}\n").unwrap()];
        assert!(
            install.contains("listed_after(&told, \"Errors were encountered while processing:\")")
        );
        assert!(install.contains("These packages couldn't be set up: {packages}"));
    }

    #[test]
    fn only_the_newest_two_own_snapshots_are_kept() {
        let listed = " # | Description\n---+--------------------------------------------\n 0 | current\n 4 | NekoServer: before the monthly system update\n 5 | pre\n 9 │ NekoServer: before the monthly system update\n12 │ NekoServer: before the monthly system update\n";
        assert_eq!(own_snapshots(listed), ["4", "9", "12"]);
        // The description snapper keeps for good is a format: pinned.
        assert_eq!(
            SNAPSHOT_NAME.as_bytes(),
            b"NekoServer: before the monthly system update"
        );
        let source = include_str!("system_update.rs");
        let take = &source[source.find("fn take_snapshot(").unwrap()..];
        let take = &take[..take.find("\n}\n").unwrap()];
        assert!(take.contains("delete.extend(own[..own.len() - 2]"));
    }

    #[test]
    fn updates_apt_held_back_are_named() {
        let said = "Reading package lists...\nCalculating upgrade...\nThe following packages have been kept back:\n  nvidia-driver-535 libnvidia-gl-535\n  docker-ce\n0 upgraded, 0 newly installed, 0 to remove and 3 not upgraded.\n";
        assert_eq!(
            listed_after(said, "The following packages have been kept back:"),
            ["nvidia-driver-535", "libnvidia-gl-535", "docker-ce"]
        );
        assert!(listed_after(
            "0 upgraded\n",
            "The following packages have been kept back:"
        )
        .is_empty());
        // Only those a full upgrade installs need a person: a phased or held one does not.
        let kept = listed_after(said, "The following packages have been kept back:");
        let dry_run = "Inst libnvidia-gl-535 [535.1] (535.2 Ubuntu:22.04/jammy-updates [amd64])\nRemv nvidia-dkms-525 [525.1]\nConf libnvidia-gl-535 (535.2)\n";
        assert_eq!(installed_by(dry_run, &kept), ["libnvidia-gl-535"]);
        assert!(installed_by("", &kept).is_empty());
        // apt 3 lists them under its own headings, phased ones apart.
        let apt3 = "Calculating upgrade...\nUpgrading:\n  curl\n\nNot upgrading yet due to phasing:\n  systemd\n\nNot upgrading:\n  nvidia-driver-535 docker-ce\n\nREMOVING:\n  linux-image-6.8.0-31-generic\n\nSummary:\n  Upgrading: 1, Installing: 0, Removing: 1, Not Upgrading: 3\n";
        let kept = "The following packages have been kept back:";
        assert_eq!(
            apt_listed(apt3, kept, "Not upgrading:"),
            ["nvidia-driver-535", "docker-ce"]
        );
        assert_eq!(apt_listed(said, kept, "Not upgrading:").len(), 3);
        assert_eq!(
            apt_listed(apt3, "The following packages will be REMOVED:", "REMOVING:"),
            ["linux-image-6.8.0-31-generic"]
        );
        // zypper's list of updates it leaves out (locks, another vendor's).
        let zypper = "The following 2 package updates will NOT be installed:\n  ffmpeg-6 vlc\n\n";
        assert_eq!(
            listed_after(zypper, "will NOT be installed:"),
            ["ffmpeg-6", "vlc"]
        );
        // dnf's skipped packages, below its hint line.
        let dnf = "Upgrading:\n kernel x86_64 6.11 updates 1 M\nSkipping packages with conflicts:\n(add '--best --allowerasing' to command line to force their upgrade):\n ffmpeg-libs  x86_64  7.0-1  rpmfusion-free  9 M\nSkipping packages with broken dependencies:\n akmod-nvidia x86_64 565-1 rpmfusion-nonfree 40 k\n\nTransaction Summary\n";
        assert_eq!(dnf_skipped(dnf), ["ffmpeg-libs", "akmod-nvidia"]);
        // A package the owner locked is skipped too: the advice is for one not locked.
        let left = left_by_package_tools(dnf);
        assert!(
            left[0].contains("A version lock keeps them back"),
            "{left:?}"
        );
        assert!(
            left[0].contains("If you did not lock them, install them"),
            "{left:?}"
        );
        assert!(dnf_skipped("Upgrading:\n kernel x86_64 6.11 updates 1 M\n").is_empty());
    }

    #[test]
    fn a_restart_that_could_not_be_scheduled_is_said_with_the_apps_still_down() {
        let down = Ok(words(&["jellyfin"]));
        // Scheduled: the apps start again with the computer, nothing is left to say.
        assert_eq!(restart_scheduled(0, ""), Ok(()));
        assert!(left_over(&After::Restart, &Ok(()), &down).is_empty());
        // Refused: said plainly, and the app that stayed down is still named.
        let refused = restart_scheduled(1, "Failed to set wall message, ignoring: Access denied\nFailed to schedule shutdown: Access denied\n");
        let left = left_over(&After::Restart, &refused, &down);
        assert_eq!(left.len(), 2, "{left:?}");
        assert!(
            left[0].starts_with(
                "The restart could not be scheduled: Failed to schedule shutdown: Access denied"
            ),
            "{left:?}"
        );
        assert_eq!(
            left[1],
            "These apps did not start again after the Linux updates: jellyfin"
        );
        assert!(restart_scheduled(-1, "")
            .unwrap_err()
            .contains("shutdown ended with exit code -1"));
        // No restart needed, or left for later: the apps down are named as before.
        assert_eq!(left_over(&After::Nothing, &Ok(()), &down).len(), 1);
        assert_eq!(left_over(&After::Later, &Ok(()), &down).len(), 2);
    }

    #[test]
    fn apps_docker_did_not_list_are_not_known_never_none_running() {
        assert_eq!(
            containers(Ok((0, "jellyfin\nimmich_server\n\n".into()))),
            Ok(words(&["immich_server", "jellyfin"]))
        );
        let timed_out = containers(Err(Error::new(
            "docker took longer than 30 seconds, NekoServer's time limit for it, so it was stopped",
        )));
        assert!(timed_out
            .unwrap_err()
            .contains("took longer than 30 seconds"));
        let refused = containers(Ok((1, "Cannot connect to the Docker daemon".into())));
        assert!(refused.clone().unwrap_err().contains("Cannot connect"));
        // Before the update: nothing is installed without the list.
        let why = no_baseline(&refused.unwrap_err(), Kind::All.next()).to_string();
        assert!(
            why.starts_with("The Linux updates were not installed")
                && why.ends_with("They wait for next month's check"),
            "{why}"
        );
        // No message promises the next night when the next try is a week or a month away.
        let source = include_str!("system_update.rs");
        assert!(!source.contains(concat!("the next night ", "tries again")));
        // After it: not known is said, never a pass.
        let left = left_over(&After::Nothing, &Ok(()), &Err("docker ps: timeout".into()));
        assert_eq!(
            left,
            ["NekoServer couldn't tell whether every app started again after the Linux updates: docker ps: timeout"]
        );
        // The list is taken before anything is installed: in run's own body, before the
        // snapshot (before_install) and the install.
        let run = &source[source.find("pub fn run(").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        let baseline = run
            .find("running_containers().map_err(|why| no_baseline(&why, next))?")
            .unwrap();
        assert!(baseline < run.find("before_install(family, snapshot_ok)?;").unwrap());
        assert!(baseline < run.find("install_all(&commands)").unwrap());
    }

    #[test]
    fn every_line_that_asks_for_the_restart_is_known_as_one() {
        let unscheduled = restart_scheduled(1, "Access denied").unwrap_err();
        for line in [RESTART_LATER, RESTART_STILL, &unscheduled] {
            assert!(asks_restart(line), "{line}");
            // ... as a report of rc.13 says it too.
            assert!(old_asks_restart(line), "{line}");
        }
        assert!(!asks_restart(
            "These apps did not start again after the Linux updates: jellyfin"
        ));
        // A report written before rc.13 still asks for it.
        assert!(old_asks_restart(
            "the computer needs a restart to finish them, but it was not restarted"
        ));
        // The job's report names those lines, whatever their words: the dashboard reads
        // that (restart_lines).
        let source = include_str!("system_update.rs");
        assert!(source.contains("let noted = (\"restart_lines\", json!(asked));"));
        assert_eq!(
            source
                .matches(&["backup::execute_with", "("].concat())
                .count(),
            1,
            "recorded() only"
        );
    }
    #[test]
    fn a_restart_still_needed_is_said_when_nothing_is_installed() {
        let source = include_str!("system_update.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        let skip = &run[run.find("Plan::Skip(why) => {").unwrap()..];
        let skip = &skip[..skip.find("Plan::Run(").unwrap()];
        assert!(
            skip.contains("partial: restart_still(left, Some(family)),"),
            "{skip}"
        );
        // A rolling Linux's monthly night with no snapshot is done in part, not a pass.
        assert!(skip.contains(
            "let left = (rolling && kind == Kind::All && !snapshot_ok).then(|| json!([why]));"
        ));
        // Nor when the wait for the lock gave way, or too little night was left.
        assert!(run.contains("partial: restart_still(given_up.partial, family(&os).map(|f| f.0)),"));
        assert!(run.contains(
            "\"The Linux updates were not installed, because too little of the night was left"
        ));
        // Without a family nothing is asked, and nothing is added.
        assert_eq!(restart_still(None, None), None);
        assert_eq!(restart_still(Some(json!(["x"])), None), Some(json!(["x"])));
    }

    #[test]
    fn the_restart_is_decided_by_the_system_tabs_rules() {
        // Fedora, RHEL and openSUSE keep the running kernel's modules and write no flag
        // file: the System tab's checks (dnf or zypper, or the kernels compared) are used.
        let source = include_str!("system_update.rs");
        let run =
            &source[source.find("pub fn run(").unwrap()..source.find("fn last_line").unwrap()];
        assert!(run.contains("|| crate::system_check::restart_required(family)"));
        assert!(!run.contains("/usr/lib/modules"), "no rules of its own");
    }

    #[test]
    fn a_wait_that_gave_way_is_recorded_as_not_installed() {
        let gave = lock_given_up(
            Error::of(ErrorKind::Postponed, common::POSTPONED_FOR_WORK),
            "the next update night",
        );
        // Told by its kind, not its words.
        let reworded = lock_given_up(
            Error::of(ErrorKind::Postponed, "Reworded"),
            "the next update night",
        );
        assert!(reworded.is_ok());
        assert!(lock_given_up(Error::new(common::POSTPONED), "next month's check").is_err());
        let line = gave.unwrap().partial.unwrap()[0].to_string();
        assert!(
            line.contains("The updates were not installed.")
                && line.contains("the next update night")
        );
        let timed_out = lock_given_up(Error::new("Timed out"), "next month's check");
        assert!(timed_out
            .unwrap_err()
            .to_string()
            .ends_with("wait for next month's check"));
    }
    #[test]
    fn both_kinds_are_on_unless_switched_off() {
        assert!(wanted(&json!({}), Kind::Security));
        assert!(wanted(
            &json!({"maintenance": {"security_updates": true}}),
            Kind::Security
        ));
        assert!(!wanted(
            &json!({"maintenance": {"system_updates_monthly": false}}),
            Kind::All
        ));
    }
    #[test]
    fn the_restart_waits_for_a_family_nest_restore() {
        // The home's own restore holds only its own lock and may run for many hours.
        let root =
            crate::testkit::temp_dir().join(format!("nk-nest-restore-{}", std::process::id()));
        let settings = json!({"data_mount": root.display().to_string()});
        let place = crate::nest::Place::from_settings(&settings).unwrap();
        std::fs::create_dir_all(place.client()).unwrap();
        // With no Family Nest job, only a weekly USB copy running on this PC counts.
        let usb = common::operation_elsewhere(Path::new(crate::backup::USB_LOCK));
        assert_eq!(backup_elsewhere(&settings), usb);
        let mark = json!({"state": "running", "started_at": 1});
        std::fs::write(place.client_file("restore.json"), mark.to_string()).unwrap();
        let held = crate::testkit::lock_now(&place.client_file("restore.lock"));
        assert!(backup_elsewhere(&settings));
        drop(held);
        std::fs::remove_file(place.client_file("restore.json")).unwrap();
        // A restore from the second nest counts too.
        let second = place.for_nest("n2");
        std::fs::create_dir_all(second.private()).unwrap();
        std::fs::write(second.pairing_file(), "{}").unwrap();
        std::fs::create_dir_all(second.client()).unwrap();
        std::fs::write(second.client_file("restore.json"), mark.to_string()).unwrap();
        let held = crate::testkit::lock_now(&second.client_file("restore.lock"));
        assert!(backup_elsewhere(&settings));
        drop(held);
        std::fs::remove_dir_all(&root).unwrap();
    }
}
