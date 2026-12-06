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

/// The dry run the weekly night reads its security updates from, with the rule the monthly
/// night installs with (`upgrade --with-new-pkgs`): plain `upgrade` holds back an update
/// that needs a new package, so a security fix that needs one would never be listed.
fn security_simulation() -> Vec<String> {
    apt(&["-s", "upgrade", "--with-new-pkgs"])
}

/// The security updates waiting, from the dry run's answer (`security_simulation`): a
/// dry run that failed or did not end is a failure, never "none waiting".
fn security_listed(answer: Result<(i32, String)>) -> Result<Vec<String>> {
    match answer {
        Ok((0, said)) => Ok(security_packages(&said)),
        Ok((code, said)) => Err(Error::new(&format!(
            "The security updates waiting could not be listed (apt-get exit code {code}): {}",
            last_line(&said)
        ))),
        Err(e) => Err(Error::new(&format!(
            "The security updates waiting could not be listed: {e}"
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

/// The containers running now, by name; or why Docker did not say (never "none").
fn running_containers() -> std::result::Result<Vec<String>, String> {
    containers(common::command(
        &["docker", "ps", "--format", "{{.Names}}"],
        60,
    ))
}

/// The names in `docker ps`'s answer. One that failed or did not end in time is not known,
/// which is not the same as no app running.
fn containers(answer: Result<(i32, String)>) -> std::result::Result<Vec<String>, String> {
    let said = match answer {
        Ok((0, said)) => said,
        Ok((code, said)) => {
            return Err(format!("docker ps exit code {code}: {}", last_line(&said)))
        }
        Err(e) => return Err(format!("docker ps: {e}")),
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
fn no_baseline(why: &str) -> Error {
    Error::new(&format!("Docker did not say which apps are running ({why}), so the system updates were not installed: afterwards nothing could check that every app runs again. The next night tries again"))
}

/// Those of `before` not running in `after`.
pub fn not_back(before: &[String], after: &[String]) -> Vec<String> {
    before
        .iter()
        .filter(|n| !after.contains(n))
        .cloned()
        .collect()
}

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
    let _lock = crate::maintenance::job_lock(&data)?;
    common::stage("");
    backup::execute_with(Some(&data), "system_updates", &cfgpath, || {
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
        if !refresh.is_empty() {
            common::stage("refreshing the package lists");
            let (code, said) = common::command(refresh, 1800)?;
            if code != 0 {
                return Err(Error::new(&format!(
                    "The package lists could not be refreshed: {}",
                    last_line(&said)
                )));
            }
        }
        let security = if family == "debian" && kind == Kind::Security {
            let simulation = security_simulation();
            let argv: Vec<&str> = simulation.iter().map(String::as_str).collect();
            security_listed(common::command(&argv, 600))?
        } else {
            vec![]
        };
        let snapshot_ok = rolling && kind == Kind::All && startable_snapshots();
        let commands = match plan(family, rolling, kind, &security, snapshot_ok) {
            Plan::Skip(why) => {
                println!("System updates: {why}");
                return Ok(backup::Outcome { partial: None });
            }
            Plan::Run(commands) => commands,
        };
        // The apps running now, to check each one runs again after: not known, nothing is
        // installed (a check against no list would pass whatever stayed down).
        let before = running_containers().map_err(|why| no_baseline(&why))?;
        if snapshot_ok {
            common::stage("taking a snapshot of the system disk");
            println!("System updates: snapshot {} of the system disk taken first (it is in the boot menu)", take_snapshot()?);
        }
        for command in &commands {
            common::stage("installing the system updates");
            let argv: Vec<&str> = command.iter().map(String::as_str).collect();
            let (code, said) = common::command(&argv, 4 * 3600)?;
            if code != 0 {
                return Err(Error::new(&format!(
                    "{} stopped: {}",
                    argv[0],
                    last_line(&said)
                )));
            }
        }
        // The System tab's own rules: on Fedora and RHEL dnf keeps the running kernel
        // installed beside the new one, so its check (or a newer kernel) says it.
        let restart = crate::system_check::restart_required(&os);
        common::stage("checking every app runs again");
        std::thread::sleep(std::time::Duration::from_secs(60));
        let missing = running_containers().map(|after| not_back(&before, &after));
        // The night is looked at again now: waiting for the lock and installing can take
        // hours, and a restart is never started once people may be using the server.
        let after = after_updates(restart, crate::maintenance::night(&cfg));
        let scheduled = match after {
            After::Restart => {
                // Started a minute from now, so this report is written first.
                let (code, said) = common::probe(
                    &[
                        "shutdown",
                        "-r",
                        "+1",
                        "NekoServer: restarting for the system updates",
                    ],
                    30,
                );
                let scheduled = restart_scheduled(code, &said);
                match &scheduled {
                    Ok(()) => println!("System updates: installed; the computer restarts in a minute to finish them (a new kernel or system library)"),
                    Err(why) => println!("System updates: installed; {why}"),
                }
                scheduled
            }
            After::Later => {
                // The System tab looks again now, so it says the restart is needed today.
                let _ = common::probe(
                    &[
                        "systemctl",
                        "start",
                        "--no-block",
                        "nekoserver-system-check.service",
                    ],
                    30,
                );
                println!("System updates: installed; {RESTART_LATER}");
                Ok(())
            }
            After::Nothing => {
                println!("System updates: installed");
                Ok(())
            }
        };
        let left = left_over(&after, &scheduled, &missing);
        Ok(backup::Outcome {
            partial: (!left.is_empty()).then(|| json!(left)),
        })
    })
}

/// Whether `shutdown -r +1` scheduled the restart: Ok, or why not, in words.
fn restart_scheduled(code: i32, said: &str) -> std::result::Result<(), String> {
    if code == 0 {
        return Ok(());
    }
    let why = if said.trim().is_empty() {
        format!("shutdown exit code {code}")
    } else {
        last_line(said)
    };
    Err(format!("the restart could not be scheduled: {why}. Restart the computer yourself to finish the updates"))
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
        Ok(down) if !down.is_empty() => left.push(format!(
            "Not running again after the system updates: {}",
            down.join(", ")
        )),
        Ok(_) => {}
        Err(why) => left.push(format!(
            "Whether every app runs again after the system updates is not known: {why}"
        )),
    }
    left
}

/// What follows the updates.
#[derive(Debug, PartialEq)]
enum After {
    /// A restart, a minute from now: one is needed, and the night still lasts.
    Restart,
    /// One is needed, but the night is over: left for a person, and said (RESTART_LATER).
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
/// Said when the restart an update needs is left for a person.
const RESTART_LATER: &str = "the computer needs a restart to finish them, but the night was over when they were installed, so it was not restarted. Restart it when nobody is using the server (the System tab on the Updates page says it is needed)";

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
    fn a_security_fix_that_needs_a_new_package_is_listed_and_installed() {
        // Listed with the monthly night's rule, so an update needing a new package is not
        // held back out of the list.
        let simulation = security_simulation();
        assert_eq!(simulation[0], "apt-get");
        assert!(simulation.ends_with(&words(&["-s", "upgrade", "--with-new-pkgs"])));
        let simulated = "Inst libssl3 [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n\
            Inst libnew1 (1.0-1 Debian-Security:12/stable-security [amd64])\n\
            Inst openssl [3.0.15-1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [amd64])\n";
        let security = security_listed(Ok((0, simulated.into()))).unwrap();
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
        let failed = security_listed(Ok((100, "E: Could not get lock /var/lib/dpkg/lock".into())));
        let said = failed.unwrap_err().to_string();
        assert!(
            said.contains("could not be listed (apt-get exit code 100)"),
            "{said}"
        );
        assert!(said.contains("Could not get lock"), "{said}");
        let cut = security_listed(Err(Error::new("Command timeout or oversized output")));
        assert!(cut.unwrap_err().to_string().contains("could not be listed"));
        assert_eq!(
            security_listed(Ok((0, String::new()))).unwrap(),
            Vec::<String>::new()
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
    fn apps_not_running_again_are_named() {
        let before = words(&["jellyfin", "immich_server", "neko-navidrome"]);
        let after = words(&["immich_server", "neko-navidrome"]);
        assert_eq!(not_back(&before, &after), ["jellyfin"]);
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
        let looked = run.find("crate::maintenance::night(&cfg)").unwrap();
        assert!(looked > run.find("installing the system updates").unwrap());
        assert!(looked < run.find("\"shutdown\"").unwrap());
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
                "the restart could not be scheduled: Failed to schedule shutdown: Access denied"
            ),
            "{left:?}"
        );
        assert_eq!(
            left[1],
            "Not running again after the system updates: jellyfin"
        );
        assert!(restart_scheduled(-1, "")
            .unwrap_err()
            .contains("shutdown exit code -1"));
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
        let timed_out = containers(Err(Error::new("Command timeout or oversized output")));
        assert!(timed_out.unwrap_err().contains("timeout"));
        let refused = containers(Ok((1, "Cannot connect to the Docker daemon".into())));
        assert!(refused.clone().unwrap_err().contains("Cannot connect"));
        // Before the update: nothing is installed without the list.
        let why = no_baseline(&refused.unwrap_err()).to_string();
        assert!(
            why.contains("the system updates were not installed"),
            "{why}"
        );
        // After it: not known is said, never a pass.
        let left = left_over(&After::Nothing, &Ok(()), &Err("docker ps: timeout".into()));
        assert_eq!(
            left,
            ["Whether every app runs again after the system updates is not known: docker ps: timeout"]
        );
        // The list is taken before anything is installed.
        let source = include_str!("system_update.rs");
        let run = &source
            [source.find("pub fn run(").unwrap()..source.find("fn restart_scheduled").unwrap()];
        let baseline = run
            .find("running_containers().map_err(|why| no_baseline(&why))?")
            .unwrap();
        assert!(baseline < run.find("take_snapshot()").unwrap());
        assert!(baseline < run.find("installing the system updates").unwrap());
    }

    #[test]
    fn the_restart_is_decided_by_the_system_tabs_rules() {
        let source = include_str!("system_update.rs");
        let run =
            &source[source.find("pub fn run(").unwrap()..source.find("fn last_line").unwrap()];
        assert!(run.contains("crate::system_check::restart_required(&os)"));
        assert!(!run.contains("/usr/lib/modules"), "no rules of its own");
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
