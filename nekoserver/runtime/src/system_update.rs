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
//! On a system that updates as a whole only (Arch, openSUSE Tumbleweed) security updates
//! alone do not exist, and the monthly update runs only after a snapshot of the system
//! disk that can be started from the boot menu (snapper with grub-btrfs or
//! limine-snapper-sync, or openSUSE's own): without one, the updates are left for a
//! person. A restart follows only when an update needs one (a new kernel), within the
//! night. Afterwards every app that ran before must run again; one that does not is said.
use crate::{
    backup,
    common::{self, Error, Result},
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
    } else if is("rhel") || is("centos") || is("rocky") || is("almalinux") {
        Some(("rhel", false))
    } else if is("suse") || is("opensuse") || id.starts_with("opensuse") {
        Some(("suse", id.contains("tumbleweed")))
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
/// settings file a person changed.
fn apt(rest: &[&str]) -> Vec<String> {
    let mut all = words(&[
        "apt-get",
        "-y",
        "-o",
        "Dpkg::Options::=--force-confdef",
        "-o",
        "Dpkg::Options::=--force-confold",
    ]);
    all.extend(words(rest));
    all
}

/// The commands for `kind` on `family`; `security_packages`: for Debian, the packages
/// with a security update (security_packages). `snapshot`: a startable snapshot was taken.
pub fn plan(family: &str, rolling: bool, kind: Kind, security: &[String], snapshot: bool) -> Plan {
    if rolling && kind == Kind::Security {
        return Plan::Skip(
            "This Linux updates as a whole, so security updates alone are not installed: the monthly night installs everything".into(),
        );
    }
    if rolling && !snapshot {
        return Plan::Skip("Not installed: this Linux updates as a whole, and there is no snapshot of the system disk to start from if an update goes wrong (snapper with grub-btrfs or limine-snapper-sync). The Updates page lists them; install them yourself when you are there".into());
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
        // Never removes a package; new ones an update needs come in.
        ("debian", Kind::All) => vec![apt(&["upgrade", "--with-new-pkgs"])],
        ("fedora" | "rhel", Kind::Security) => {
            vec![words(&["dnf", "-y", "upgrade", "--security"])]
        }
        ("fedora" | "rhel", Kind::All) => vec![words(&["dnf", "-y", "upgrade"])],
        ("suse", Kind::Security) => vec![words(&[
            "zypper",
            "--non-interactive",
            "patch",
            "--category",
            "security",
        ])],
        ("suse", Kind::All) if rolling => {
            vec![words(&["zypper", "--non-interactive", "dist-upgrade"])]
        }
        ("suse", Kind::All) => vec![words(&["zypper", "--non-interactive", "update"])],
        ("arch", Kind::All) => vec![words(&["pacman", "-Syu", "--noconfirm"])],
        _ => return Plan::Skip("This Linux has no NekoServer package support".into()),
    };
    Plan::Run(run)
}

/// The upgrade simulated to find the security updates: with the new packages an update
/// needs, as the monthly night installs. A plain upgrade keeps back every update that
/// needs a new package, which is how each kernel update comes (linux-image-amd64 needs
/// the new linux-image-6.x package), so the kernel's fixes would wait a month.
const SECURITY_SIMULATION: &[&str] = &["apt-get", "-s", "upgrade", "--with-new-pkgs"];

/// The packages `apt-get -s upgrade` would update from a security archive: its lines
/// "Inst openssl [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])".
pub fn security_packages(simulated: &str) -> Vec<String> {
    let mut found: Vec<String> = simulated
        .lines()
        .filter_map(|line| line.strip_prefix("Inst "))
        .filter(|rest| rest.contains("-security"))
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
fn startable_snapshots() -> bool {
    let snapper = common::probe(
        &["snapper", "-c", "root", "list", "--columns", "number"],
        60,
    )
    .0 == 0;
    let boot_menu = [
        "/etc/grub.d/41_snapshots-btrfs", // grub-btrfs (Arch, CachyOS)
        "/usr/bin/limine-snapper-sync",   // Limine
        "/usr/lib/snapper/plugins/grub",  // openSUSE's own (grub2-snapper-plugin)
    ];
    snapper && boot_menu.iter().any(|p| Path::new(p).exists())
}

/// The snapshot taken before the update, by its number.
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
            "NekoServer: before the monthly system update",
        ],
        600,
    )?;
    if code != 0 {
        return Err(Error::new(&format!(
            "The snapshot of the system disk failed: {}",
            said.trim()
        )));
    }
    Ok(said.trim().to_string())
}

/// The containers running now, by name.
fn running_containers() -> Vec<String> {
    let (_, said) = common::probe(&["docker", "ps", "--format", "{{.Names}}"], 60);
    let mut names: Vec<String> = said
        .lines()
        .map(str::trim)
        .filter(|n| !n.is_empty())
        .map(str::to_string)
        .collect();
    names.sort();
    names
}

/// Those of `before` not running in `after`.
pub fn not_back(before: &[String], after: &[String]) -> Vec<String> {
    before
        .iter()
        .filter(|n| !after.contains(n))
        .cloned()
        .collect()
}

// The time limits of the job's parts. Together they stay well within the 6 hours its
// service may run (modules/maintenance.py), so systemd never stops a package tool
// part-way through an install, which would leave half-installed packages behind.
/// The longest wait for another job's lock; after it the updates wait for the next night.
const LOCK_WAIT: std::time::Duration = std::time::Duration::from_secs(30 * 60);
/// Seconds the package lists may take to refresh.
const REFRESH_LIMIT: u64 = 30 * 60;
/// Seconds one install command may take.
const INSTALL_LIMIT: u64 = 4 * 3600;
/// Seconds the job waits, holding its lock, for the restart it started to stop it.
const RESTART_WAIT: u64 = 10 * 60;

pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::json(&cfgpath, 2_000_000);
    let kind = Kind::from(&a.value("kind", ""))?;
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let media = common::mount_path(cfg["media_mount"].as_str().unwrap_or(""))?;
    // The drives first: with the apps drive away its folder is a plain one on the system
    // disk, and the report (and the lock) would be written there.
    backup::guard(&cfgpath, &data, &media)?;
    let os = std::fs::read_to_string("/etc/os-release").unwrap_or_default();
    // Never beside a backup, an app update or the monthly check (their lock, waited for),
    // nor while a NekoServer upgrade is at work.
    common::stage("waiting for a backup or another job at work to finish");
    let _lock = crate::maintenance::job_lock_within(&data, LOCK_WAIT)?;
    common::stage("");
    // The night that started this may have ended while another job held the lock.
    if !crate::maintenance::night(&cfg) {
        println!("System updates: the night ended while another job was at work, so they wait for the next night");
        return Ok(());
    }
    let restarting = std::cell::Cell::new(false);
    let result = backup::execute_with(Some(&data), "system_updates", &cfgpath, || {
        crate::maintenance::no_upgrade()?;
        let Some((family, rolling)) = family(&os) else {
            println!(
                "System updates: this Linux has no NekoServer package support; nothing installed"
            );
            return Ok(backup::Outcome { partial: None });
        };
        let refresh: &[&str] = match family {
            "debian" => &["apt-get", "update"],
            "fedora" | "rhel" => &["dnf", "-q", "makecache"],
            "suse" => &["zypper", "--non-interactive", "refresh"],
            _ => &[],
        };
        let mut not_fetched = None;
        if !refresh.is_empty() {
            common::stage("refreshing the package lists");
            let (code, said) = common::command(refresh, REFRESH_LIMIT)?;
            if code != 0 {
                return Err(Error::new(&format!(
                    "The package lists could not be refreshed: {}",
                    last_line(&said)
                )));
            }
            not_fetched = fetch_failure(&format!("{said}\n{}", common::last_stderr()));
        }
        let security = if family == "debian" && kind == Kind::Security {
            security_packages(&common::probe(SECURITY_SIMULATION, 600).1)
        } else {
            vec![]
        };
        let snapshot_ok = rolling && kind == Kind::All && startable_snapshots();
        let commands = match plan(family, rolling, kind, &security, snapshot_ok) {
            Plan::Skip(why) => {
                println!("System updates: {}", known_skip(why, not_fetched)?);
                return Ok(backup::Outcome { partial: None });
            }
            Plan::Run(commands) => commands,
        };
        if snapshot_ok {
            common::stage("taking a snapshot of the system disk");
            println!("System updates: snapshot {} of the system disk taken first (it is in the boot menu)", take_snapshot()?);
        }
        let before = running_containers();
        let mut tool_asks_restart = false;
        for command in &commands {
            common::stage("installing the system updates");
            let argv: Vec<&str> = command.iter().map(String::as_str).collect();
            let started = std::time::Instant::now();
            let mut again = true;
            loop {
                // A second run shares the first one's time limit.
                let left = INSTALL_LIMIT
                    .saturating_sub(started.elapsed().as_secs())
                    .max(60);
                let (code, said) = common::command(&argv, left)?;
                match ended(argv[0], code) {
                    Ended::Done => break,
                    Ended::NeedsRestart => {
                        tool_asks_restart = true;
                        break;
                    }
                    Ended::RunAgain if again => again = false,
                    Ended::RunAgain | Ended::Failed => {
                        return Err(Error::new(&format!(
                            "{} stopped: {}",
                            argv[0],
                            last_line(&said)
                        )))
                    }
                }
            }
        }
        // As the System tab checks it: Fedora, RHEL and openSUSE keep the old kernels and
        // write no flag file, so a new kernel there is found by comparing kernels or by
        // asking dnf or zypper.
        let restart = tool_asks_restart || crate::system_check::restart_required(family);
        common::stage("checking every app runs again");
        std::thread::sleep(std::time::Duration::from_secs(60));
        let missing = not_back(&before, &running_containers());
        // The install can take hours: the restart happens only while it is still night.
        let restart_now = restart && crate::maintenance::night(&cfg);
        if restart && !restart_now {
            println!("System updates: installed; the computer needs a restart to finish them (a new kernel or system library), and the night is over, so it is not restarted now. Restart it when nobody is using it; the System tab says restart required until then");
        } else if restart_now {
            // Restarted once this report is written (below).
            restarting.set(true);
            println!("System updates: installed; the computer restarts now to finish them (a new kernel or system library)");
        } else {
            println!("System updates: installed");
        }
        Ok(backup::Outcome {
            partial: (!missing.is_empty() && !restart_now).then(|| {
                json!([format!(
                    "Not running again after the system updates: {}",
                    missing.join(", ")
                )])
            }),
        })
    });
    if restarting.get() {
        // Restarted while this job still holds the backups' lock, which it keeps until the
        // restart stops it: a backup waiting behind the updates starts after the restart,
        // never in the minute before it.
        match common::probe(
            &[
                "shutdown",
                "-r",
                "now",
                "NekoServer: restarting for the system updates",
            ],
            30,
        ) {
            (0, _) => std::thread::sleep(std::time::Duration::from_secs(RESTART_WAIT)),
            _ => println!("System updates: the restart could not be started; restart the computer when nobody is using it (the System tab says restart required until then)"),
        }
    }
    result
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
        Some(failed) => Err(Error::new(&format!(
            "The package lists could not be refreshed, so the updates waiting are not known: {failed}"
        ))),
        None => Ok(why),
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
        _ => Ended::Failed,
    }
}

fn last_line(said: &str) -> String {
    said.trim()
        .lines()
        .last()
        .unwrap_or("no reason given")
        .to_string()
}

/// Whether the night should start the system updates of `kind` (maintenance.json
/// "maintenance": "security_updates" and "system_updates_monthly", on unless false).
pub fn wanted(cfg: &Value, kind: Kind) -> bool {
    let key = match kind {
        Kind::Security => "security_updates",
        Kind::All => "system_updates_monthly",
    };
    cfg["maintenance"][key] != false
}

/// Start them (their own job, after the night's locks are let go).
pub fn start(kind: Kind) {
    let unit = format!(
        "nekoserver-system-update@{}.service",
        if kind == Kind::Security {
            "security"
        } else {
            "all"
        }
    );
    match common::probe(&["systemctl", "start", "--no-block", &unit], 30) {
        (0, _) => println!("System updates: started ({unit})"),
        _ => println!("System updates: could not be started; the next night tries again"),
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
            family("ID=\"opensuse-tumbleweed\"\nID_LIKE=\"opensuse suse\"\n"),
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
    }

    #[test]
    fn the_monthly_night_stays_within_this_linux_version() {
        match plan("debian", false, Kind::All, &[], false) {
            // upgrade (with new packages), never dist-upgrade or full-upgrade: nothing removed.
            Plan::Run(c) => {
                assert!(c[0].ends_with(&["upgrade".to_string(), "--with-new-pkgs".to_string()]))
            }
            other => panic!("{other:?}"),
        }
        assert_eq!(
            plan("suse", false, Kind::All, &[], false),
            Plan::Run(vec![words(&["zypper", "--non-interactive", "update"])])
        );
    }

    #[test]
    fn a_rolling_linux_updates_only_monthly_and_only_with_a_snapshot_to_start_from() {
        assert!(matches!(
            plan("arch", true, Kind::Security, &[], true),
            Plan::Skip(_)
        ));
        match plan("arch", true, Kind::All, &[], false) {
            Plan::Skip(why) => assert!(why.contains("no snapshot of the system disk"), "{why}"),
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
                "dist-upgrade"
            ])])
        );
    }

    #[test]
    fn the_night_is_checked_again_after_the_wait_and_before_the_restart() {
        // The night that started the job was checked hours before: the wait for another
        // job's lock and the install can run into the morning.
        let source = include_str!("system_update.rs");
        let body = &source[source.find("pub fn run(").unwrap()..];
        let lock = body.find("job_lock_within(&data, LOCK_WAIT)?").unwrap();
        let first = body.find("if !crate::maintenance::night(&cfg)").unwrap();
        let install = body.find("installing the system updates").unwrap();
        assert!(lock < first && first < install);
        let restart = body.find("\"shutdown\",").unwrap();
        let guard = body
            .find("let restart_now = restart && crate::maintenance::night(&cfg);")
            .unwrap();
        assert!(install < guard && guard < restart);
        assert!(body[guard..restart].contains("} else if restart_now {"));
    }
    #[test]
    fn the_restart_comes_while_the_backups_lock_is_still_held() {
        // A backup waiting behind the updates must not start in the minute before the
        // restart: the restart is started after the report, before the lock is let go.
        let source = include_str!("system_update.rs");
        let body = &source[source.find("pub fn run(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        let lock = body.find("let _lock = ").unwrap();
        let report = body.find("let result = backup::execute_with(").unwrap();
        let reported = body.find("\n    });\n").unwrap();
        let restart = body.find("\"shutdown\",").unwrap();
        assert!(
            lock < report && reported < restart,
            "restarted inside the job"
        );
        assert!(
            !body.contains("\"+1\""),
            "a delayed restart lets the lock go first"
        );
        assert!(body[restart..]
            .contains("std::thread::sleep(std::time::Duration::from_secs(RESTART_WAIT))"));
        assert!(body.trim_end().ends_with("result"));
    }
    #[test]
    fn the_job_fits_within_its_service_time_limit() {
        // The lock wait, the refresh, the simulated upgrade (10 minutes), the snapshot
        // (10 minutes), one install, the minute of checks and the wait for the restart,
        // against the unit's limit.
        let unit = include_str!("../../modules/maintenance.py");
        let at = unit.find("'nekoserver-system-update@.service'").unwrap();
        assert!(unit[at..at + 600].contains("'TimeoutStartSec=6h\\n'"));
        let longest =
            LOCK_WAIT.as_secs() + REFRESH_LIMIT + 600 + 600 + INSTALL_LIMIT + 60 + RESTART_WAIT;
        assert!(longest < 6 * 3600, "{longest} seconds");
    }
    #[test]
    fn a_kernel_security_update_is_found_on_the_weekly_night() {
        assert!(SECURITY_SIMULATION.contains(&"--with-new-pkgs"));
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
        assert!(said.contains("could not be refreshed"), "{said}");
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
    fn zyppers_restart_and_run_again_answers_are_not_failures() {
        assert_eq!(ended("zypper", 102), Ended::NeedsRestart);
        assert_eq!(ended("zypper", 103), Ended::RunAgain);
        assert_eq!(ended("zypper", 0), Ended::Done);
        assert_eq!(ended("zypper", 104), Ended::Failed);
        // Other tools have no such codes.
        assert_eq!(ended("apt-get", 102), Ended::Failed);
        assert_eq!(ended("dnf", 0), Ended::Done);
    }
    #[test]
    fn a_new_kernel_is_found_as_the_system_tab_finds_it() {
        // Fedora, RHEL and openSUSE keep the running kernel's modules and write no flag
        // file: the System tab's checks (dnf or zypper, or the kernels compared) are used.
        let source = include_str!("system_update.rs");
        let body = &source[source.find("pub fn run(").unwrap()..];
        assert!(body.contains(
            "let restart = tool_asks_restart || crate::system_check::restart_required(family);"
        ));
    }
    #[test]
    fn apps_not_running_again_are_named() {
        let before = words(&["jellyfin", "immich_server", "neko-navidrome"]);
        let after = words(&["immich_server", "neko-navidrome"]);
        assert_eq!(not_back(&before, &after), ["jellyfin"]);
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
}
