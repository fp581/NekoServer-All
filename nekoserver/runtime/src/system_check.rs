//! What the Updates page's System tab shows: the Linux package updates waiting, whether
//! the computer needs a restart, and the system's release. It never installs or removes
//! a package (installing them is the update nights' job, system_update.rs; see
//! MONTHLY-MAINTENANCE.md, "System updates"); it only refreshes the package lists first
//! where the query reads the lists kept (Debian, Ubuntu and openSUSE).
//!
//! `system-check --config /etc/nekoserver-backups/maintenance.json` is what
//! nekoserver-system-check.timer runs daily. The answer is written to
//! backups/updates/system.json on the SSD, which the dashboard's collector reads
//! (collect.rs system_updates).
use crate::{
    backup,
    common::{self, Result},
    system_update,
    words::{counted, filled, sentences, Forms, Technical},
    Args,
};
use regex::Regex;
use serde_json::{json, Value};
use std::{
    collections::{BTreeSet, HashMap, HashSet},
    os::unix::fs::MetadataExt,
    path::Path,
    sync::LazyLock,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const FORMAT: &str = "neko-system-check-v1";
/// Packages listed at most (the count is always exact).
const SHOWN: usize = 300;
/// How long a package manager's query may take, and a restart check.
const QUERY_TIMEOUT: u64 = 600;
const RESTART_TIMEOUT: u64 = 120;
/// The exit codes `call` gives a program that is not installed and one that did not end in time.
const MISSING: i32 = 127;
const TIMED_OUT: i32 = 124;

/// Packages whose update needs a restart of the computer to take effect.
static REBOOT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(linux(-(lts|zen|hardened|rt|rt-lts))?|linux-cachyos(-(lts|bore|eevdf|bmq|rc|rt-bore|server|hardened|deckify))?|linux-image-\S+|kernel(-core|-default)?|systemd|glibc|libc6|intel-ucode|amd-ucode|linux-firmware)$")
        .expect("the restart pattern is valid")
});
/// Packages whose update restarts a service NekoServer's apps depend on: Docker stops and
/// starts every app, Samba the shared folders, Tailscale the remote access.
static RESTARTS: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    [
        (
            r"^(docker|docker-ce|docker\.io|moby|containerd)",
            "Docker (every app restarts)",
        ),
        (r"^(samba|smbd)", "Samba (the shared folders)"),
        (r"^tailscale", "Tailscale (remote access)"),
        (r"^(openssh|ssh)", "SSH"),
    ]
    .into_iter()
    .map(|(pattern, what)| {
        (
            Regex::new(pattern).expect("a service pattern is valid"),
            what,
        )
    })
    .collect()
});
static APT_LINE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^Inst (\S+) (?:\[([^\]]+)\] )?\((\S+) ([^)]*)\)")
        .expect("the apt pattern is valid")
});
static PACMAN_LINE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(\S+) (\S+) -> (\S+)$").expect("the pacman pattern is valid"));
/// A package's name from its full RPM name in an advisory list:
/// "openssl-libs-1:3.2.4-1.fc42.x86_64" -> "openssl-libs".
static RPM_NAME: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(.+)-(?:\d+:)?[^-:]+-[^-]+\.(?:x86_64|aarch64|noarch|i686|ppc64le|s390x|armv7hl|riscv64)$")
        .expect("the RPM pattern is valid")
});
static AUDIT_LINE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^Package (\S+) is affected by").expect("the arch-audit pattern is valid")
});

/// One waiting update: its name, the version installed ("" for a new package) and the
/// one waiting, and whether it fixes a security issue (None: not known).
fn update(name: &str, from: &str, to: &str, security: Option<bool>) -> Value {
    json!({"name": name, "from": from, "to": to, "security": security})
}

/// `apt-get -s dist-upgrade`: "Inst libc6 [2.36-9] (2.36-9+deb12u4 Debian-Security:12/...)".
fn apt_updates(text: &str) -> Vec<Value> {
    text.lines()
        .filter_map(|line| APT_LINE.captures(line))
        .map(|m| {
            let source = m[4].to_lowercase();
            update(
                &m[1],
                m.get(2).map_or("", |v| v.as_str()),
                &m[3],
                Some(source.contains("security")),
            )
        })
        .collect()
}

/// `dnf -q check-update`: "kernel.x86_64   6.11.4-301.fc41   updates" (no current version).
/// dnf4 puts a long name on a line of its own and its version and source on the next,
/// indented one: such updates must be counted too. The "Obsoleting Packages" section at
/// the end repeats updates already listed above it, so the list ends there.
fn dnf_updates(text: &str) -> Vec<Value> {
    let mut found = Vec::new();
    let mut wrapped: Option<String> = None; // a name alone on its line, waiting for its version
    for line in text.lines() {
        if line.starts_with("Obsoleting") {
            break;
        }
        let mut parts: Vec<String> = line.split_whitespace().map(str::to_string).collect();
        let indented = line.starts_with(' ');
        if wrapped.is_some() && indented && parts.len() == 2 {
            parts.insert(0, wrapped.take().unwrap_or_default());
        } else if parts.len() == 1 && parts[0].contains('.') && !indented {
            wrapped = Some(parts.remove(0));
            continue;
        } else {
            wrapped = None;
            if indented {
                continue;
            }
        }
        if parts.len() == 3 && parts[0].contains('.') {
            let (name, arch) = parts[0].rsplit_once('.').unwrap_or((&parts[0], ""));
            let mut package = update(name, "", &parts[1], None);
            package["arch"] = json!(arch); // for `dnf_installed`, which takes it away
            found.push(package);
        }
    }
    found
}

/// The installed versions of the packages dnf lists (`dnf check-update` names only the
/// new ones), asked of rpm in one call, so that each update shows what it replaces. A
/// package that is not installed (a new dependency) keeps "" as its "from". The version is
/// written as dnf writes the new one: "epoch:version-release" when either has an epoch,
/// "version-release" when neither has.
fn dnf_installed(found: &mut [Value], call: Call) {
    let names: BTreeSet<String> = found
        .iter()
        .filter_map(|package| package["name"].as_str().map(str::to_string))
        .collect();
    let mut argv = vec!["rpm", "-q", "--qf", RPM_FORMAT];
    argv.extend(names.iter().map(String::as_str));
    // rpm exits with the number of names it did not find, and still lists the others.
    let installed = if names.is_empty() {
        HashMap::new()
    } else {
        match call(&argv, QUERY_TIMEOUT) {
            (MISSING | TIMED_OUT, _) => HashMap::new(),
            (_, text) => rpm_versions(&text),
        }
    };
    for package in found.iter_mut() {
        let arch = package
            .as_object_mut()
            .and_then(|fields| fields.remove("arch"));
        let key = (
            package["name"].as_str().unwrap_or("").to_string(),
            arch.as_ref()
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
        );
        if let Some(from) = installed.get(&key) {
            let epoch_shown = package["to"].as_str().is_some_and(|to| to.contains(':'));
            let from = match from.strip_prefix("0:") {
                Some(plain) if !epoch_shown => plain,
                _ => from,
            };
            package["from"] = json!(from);
        }
    }
}

/// rpm's query format: "openssl-libs 1:3.2.2-3.fc42.x86_64", with "(none)" for no epoch.
const RPM_FORMAT: &str = "%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\\n";

/// rpm's answer, read: (name, arch) -> "epoch:version-release", with epoch 0 where rpm
/// says "(none)". The lines "package x is not installed" are left out. Of a package
/// installed in more than one version (the kernel), the last one rpm lists, the most
/// recently installed, is kept.
fn rpm_versions(text: &str) -> HashMap<(String, String), String> {
    text.lines()
        .filter_map(|line| {
            let (name, full) = line.trim().split_once(' ')?;
            let (version, arch) = full.rsplit_once('.')?;
            let (epoch, version) = version.split_once(':')?;
            let epoch = if epoch == "(none)" { "0" } else { epoch };
            (!full.contains(' ')).then(|| {
                (
                    (name.to_string(), arch.to_string()),
                    format!("{epoch}:{version}"),
                )
            })
        })
        .collect()
}

/// `zypper list-updates`: "v | repo | name | current | available | arch".
fn zypper_updates(text: &str) -> Vec<Value> {
    text.lines()
        .filter_map(|line| {
            let cells: Vec<&str> = line.split('|').map(str::trim).collect();
            (cells.len() >= 6 && cells[0] == "v")
                .then(|| update(cells[2], cells[3], cells[4], None))
        })
        .collect()
}

/// `checkupdates` (pacman-contrib, which reads a copy of the package lists): "pkg 1.0-1 -> 1.1-1".
fn pacman_updates(text: &str) -> Vec<Value> {
    text.lines()
        .filter_map(|line| PACMAN_LINE.captures(line.trim()))
        .map(|m| update(&m[1], &m[2], &m[3], None))
        .collect()
}

/// `dnf updateinfo list --security --updates` (dnf4, and dnf5's alias of `advisory list`):
/// one advisory and package per line; the names of the packages.
fn dnf_security(text: &str) -> HashSet<String> {
    text.split_whitespace()
        .filter_map(|word| RPM_NAME.captures(word).map(|m| m[1].to_string()))
        .collect()
}

/// `arch-audit -u` (Arch's security tracker): "Package openssl is affected by CVE-...
/// Update to 3.4.1-1!"; the names of the packages a fixed version is out for.
fn arch_security(text: &str) -> HashSet<String> {
    text.lines()
        .filter_map(|line| AUDIT_LINE.captures(line).map(|m| m[1].to_string()))
        .collect()
}

/// A read-only query: the command, the exit codes that mean "it answered", how to read
/// it, and what to say when its program is missing.
struct Query<T> {
    argv: &'static [&'static str],
    good: &'static [i32],
    read: fn(&str) -> T,
    missing: Option<&'static str>,
}

/// Per family: the refresh of the package lists the update query reads. dnf and
/// checkupdates download fresh lists themselves; apt and zypper read the lists kept,
/// which nothing else refreshes when the update nights' system updates are off.
fn lists_refresh(family: &str) -> Option<&'static [&'static str]> {
    match family {
        "debian" => Some(&["apt-get", "-q", "update"]),
        "suse" => Some(&["zypper", "--non-interactive", "refresh"]),
        _ => None,
    }
}

/// Why the package lists could not be refreshed, or None when they were (or need not be).
fn not_refreshed(family: &str, call: Call) -> Option<String> {
    let argv = lists_refresh(family)?;
    let (code, said) = call(argv, QUERY_TIMEOUT);
    // apt names the list it could not download on its "Err:" line, also when it then ends
    // with an error (a repository that has no Release file any more, say).
    let list = system_update::fetch_failure(&said);
    let ended = filled(
        "{command} ended with exit code {code}",
        &[
            (
                "command",
                &Technical(format!("{} {}", argv[0], argv[argv.len() - 1])),
            ),
            ("code", &code),
        ],
    );
    let failed = match (code, list) {
        (0, list) => list?,
        (_, Some(list)) => format!("{ended}: {list}"),
        (_, None) => ended,
    };
    Some(filled(
        "NekoServer couldn't refresh the package lists ({failed})",
        &[("failed", &failed)],
    ))
}

/// Per family: the query of the updates waiting. Never an install, a removal or a refresh.
fn update_query(family: &str) -> Option<Query<Vec<Value>>> {
    let query = |argv, good, read| Query {
        argv,
        good,
        read,
        missing: None,
    };
    match family {
        "debian" => Some(query(
            &[
                "apt-get",
                "-s",
                "-o",
                "Debug::NoLocking=true",
                "dist-upgrade",
            ],
            &[0],
            apt_updates,
        )),
        "fedora" | "rhel" | "centos" => Some(query(
            &["dnf", "-q", "check-update"],
            &[0, 100],
            dnf_updates,
        )),
        "suse" => Some(query(
            &[
                "zypper",
                "--non-interactive",
                "--no-refresh",
                "list-updates",
            ],
            &[0],
            zypper_updates,
        )),
        "arch" => Some(Query {
            missing: Some(
                "install pacman-contrib to see the waiting updates (sudo pacman -S pacman-contrib)",
            ),
            ..query(&["checkupdates"], &[0, 2], pacman_updates)
        }),
        _ => None,
    }
}

/// Per family: the query of which waiting updates fix a security issue. Debian and Ubuntu
/// say so in the update list itself (the repository's name), so they have none.
fn security_query(family: &str) -> Option<Query<HashSet<String>>> {
    match family {
        "fedora" | "rhel" => Some(Query {
            argv: &["dnf", "-q", "updateinfo", "list", "--security", "--updates"],
            good: &[0],
            read: dnf_security,
            missing: None,
        }),
        "arch" => Some(Query {
            argv: &["arch-audit", "-u"],
            good: &[0, 1],
            read: arch_security,
            missing: Some("install arch-audit to see which updates fix a security issue (sudo pacman -S arch-audit)"),
        }),
        _ => None,
    }
}

/// Why it is not known on a family without a security query: openSUSE's list of security
/// patches names patches, not the packages in them, and CentOS Stream publishes none.
fn security_unknown(family: &str) -> Option<&'static str> {
    match family {
        "suse" => Some("openSUSE lists security patches, not the packages in them"),
        "centos" => Some("CentOS Stream publishes no security notices"),
        _ => None,
    }
}

/// Runs a read-only query: (exit code, output).
type Call<'a> = &'a dyn Fn(&[&str], u64) -> (i32, String);

/// What a query answered, read; or why it is not known (`words` of its command named).
fn asked<T>(query: &Query<T>, call: Call, words: usize) -> std::result::Result<T, String> {
    let (code, text) = call(query.argv, QUERY_TIMEOUT);
    if code == MISSING {
        return Err(query.missing.map_or_else(
            || {
                filled(
                    "{program} is not installed",
                    &[("program", &Technical(query.argv[0]))],
                )
            },
            str::to_string,
        ));
    }
    if !query.good.contains(&code) {
        let command = query.argv[..words.min(query.argv.len())].join(" ");
        return Err(filled(
            "{command} did not answer (exit code {code})",
            &[("command", &Technical(command)), ("code", &code)],
        ));
    }
    Ok((query.read)(text.as_str()))
}

/// The package updates waiting, each with what it means; or why they are not known.
fn pending(query: &Query<Vec<Value>>, call: Call) -> std::result::Result<Vec<Value>, String> {
    let mut found = asked(query, call, 2)?;
    for package in &mut found {
        let name = package["name"].as_str().unwrap_or("").to_string();
        package["reboot"] = json!(REBOOT.is_match(&name));
        package["restarts"] = json!(RESTARTS
            .iter()
            .filter(|(pattern, _)| pattern.is_match(&name))
            .map(|(_, what)| *what)
            .collect::<Vec<_>>());
    }
    Ok(found)
}

/// Mark which of the updates `found` fix a security issue: true or false as the system
/// says, null where it can't say (shown as "not known", never as "no"). Returns why it is
/// not known, or None. Debian and Ubuntu say it in the list itself.
fn mark_security(family: &str, found: &mut [Value], call: Call) -> Option<String> {
    let query = security_query(family);
    if found.is_empty() || (query.is_none() && security_unknown(family).is_none()) {
        return None;
    }
    let fixes = match query {
        Some(query) => asked(&query, call, 3),
        None => Err(security_unknown(family).unwrap_or_default().to_string()),
    };
    for package in found.iter_mut() {
        let name = package["name"].as_str().unwrap_or("").to_string();
        package["security"] = match &fixes {
            Ok(fixes) => json!(fixes.contains(&name)),
            Err(_) => Value::Null,
        };
    }
    fixes.err().map(|why| {
        filled(
            "NekoServer can't tell which updates fix a security issue: {why}",
            &[("why", &why)],
        )
    })
}

/// A system's own restart check: the command, its exit codes for "a restart is needed"
/// and "it is not", whether a "needed" must come with its verdict printed, and, when it
/// is not the package manager's own, the exit code the package manager gives without it
/// and the package it comes with. Any other answer (the tool missing, an error) is no
/// answer, never "not needed".
struct RestartCheck {
    argv: &'static [&'static str],
    yes: i32,
    no: i32,
    printed: bool,
    package: Option<(i32, &'static str)>,
}

impl RestartCheck {
    /// The command without its options: "dnf needs-restarting".
    fn named(&self) -> String {
        self.argv
            .iter()
            .filter(|word| !word.starts_with('-'))
            .copied()
            .collect::<Vec<_>>()
            .join(" ")
    }
}

/// The restart check by family. `dnf needs-restarting` comes with dnf5-plugins on Fedora
/// 41 and newer (dnf5) and with dnf-plugins-core on RHEL (dnf4). Without it dnf5 exits
/// with 2 and dnf4 with 1, each saying so on its error output only: so a 1 means "needed"
/// only with the verdict printed. dnf5 also exits with 1 when it cannot answer (no
/// network yet, a broken repository), which says nothing of the plugin.
fn restart_check(family: &str) -> Option<RestartCheck> {
    match family {
        "fedora" | "rhel" | "centos" => Some(RestartCheck {
            argv: &["dnf", "needs-restarting", "-r"],
            yes: 1,
            no: 0,
            printed: true,
            package: Some(if family == "fedora" {
                (2, "dnf5-plugins")
            } else {
                (1, "dnf-plugins-core")
            }),
        }),
        "suse" => Some(RestartCheck {
            argv: &["zypper", "--non-interactive", "needs-rebooting"],
            yes: 102,
            no: 0,
            printed: false,
            package: None,
        }),
        _ => None,
    }
}

/// What the system's own check answers: Ok(true) needed, Ok(false) not, or why it gave no
/// answer.
fn asked_restart(check: &RestartCheck, call: Call) -> std::result::Result<bool, String> {
    let (code, verdict) = call(check.argv, RESTART_TIMEOUT);
    if code == check.yes && !(check.printed && verdict.trim().is_empty()) {
        Ok(true)
    } else if code == check.no {
        Ok(false)
    } else if code == MISSING {
        Err(filled(
            "{program} is not installed, so NekoServer couldn't ask the system's own check",
            &[("program", &Technical(check.argv[0]))],
        ))
    } else {
        let package = check
            .package
            .filter(|(without, _)| *without == code)
            .map(|(_, package)| package);
        let sentence = if package.is_some() {
            "{command} did not answer (exit code {code}): it comes with the package {package}"
        } else {
            "{command} did not answer (exit code {code})"
        };
        Err(filled(
            sentence,
            &[
                ("command", &Technical(check.named())),
                ("code", &code),
                ("package", &Technical(package.unwrap_or_default())),
            ],
        ))
    }
}

const REQUIRED: &str = "required";
const NOT_REQUIRED: &str = "not_required";
const UNKNOWN: &str = "unknown";

/// Where the restart check looks: the running kernel, the installed kernels' module
/// folders, Debian's own flag and when the computer started.
struct Kernels<'a> {
    running: &'a str,
    modules: &'a Path,
    flag: &'a Path,
    booted: SystemTime,
}

/// Whether the computer needs a restart now (an update installed earlier waits for one):
/// REQUIRED, NOT_REQUIRED or UNKNOWN, with the reasons (why it is needed, why it could
/// not be told, or how far "not needed" was checked).
///
/// The installed kernels are compared with the running one on Debian, which has no
/// check of its own, and on Fedora and RHEL when dnf's check gives no answer: both keep
/// the running kernel's modules when a newer kernel is installed. A newer kernel set up
/// before the computer last started is one the boot loader does not start (an older
/// kernel is kept as the default, say), so a restart would not start it either. When it
/// was set up is the status-change time of its modules.order: the package tool writes
/// that file once, and neither depmod nor a DKMS rebuild (NVIDIA, ZFS) touches it, as
/// they do the folder.
fn restart_needed(family: &str, call: Call, kernels: &Kernels) -> (&'static str, Vec<String>) {
    let (mut needed, mut unknown, mut partly) = (Vec::new(), Vec::new(), Vec::new());
    let check = restart_check(family);
    let own = check.as_ref().map(|check| asked_restart(check, call));
    let compared = family == "debian"
        || (matches!(family, "fedora" | "rhel" | "centos") && matches!(own, Some(Err(_))));
    let running = kernels.running;
    let mut kernels_answer = false;
    if !kernels.modules.is_dir() {
        unknown.push(filled(
            "the folder {folder} is missing, so NekoServer can't compare the installed Linux kernels with the running one",
            &[("folder", &Technical(kernels.modules.display()))],
        ));
    } else if !kernels.modules.join(running).is_dir() {
        needed.push(format!(
            "the running Linux kernel ({running}) was replaced by an update"
        ));
    } else if compared && kernel_parts(running).is_some() {
        let installed: Vec<String> = std::fs::read_dir(kernels.modules)
            .into_iter()
            .flatten()
            .flatten()
            .filter(|entry| entry.path().is_dir())
            .map(|entry| entry.file_name().to_string_lossy().into_owned())
            .collect();
        kernels_answer = true;
        let waiting = |newer: &String| {
            std::fs::metadata(kernels.modules.join(newer).join("modules.order")).map_or(
                true,
                |order| {
                    let set_up = Duration::new(order.ctime() as u64, order.ctime_nsec() as u32);
                    UNIX_EPOCH + set_up > kernels.booted
                },
            )
        };
        if let Some(newer) = newer_kernel(running, &installed).filter(waiting) {
            needed.push(format!(
                "a newer Linux kernel ({newer}) is installed and starts at the next restart"
            ));
        }
    }
    if family == "debian" && kernels.flag.exists() {
        needed.push("Linux says so (/run/reboot-required)".to_string());
    }
    if let (Some(check), Some(own)) = (check, own) {
        match own {
            Ok(true) => needed.push(filled(
                "Linux says so ({command})",
                &[("command", &Technical(check.named()))],
            )),
            Ok(false) => {}
            Err(why) if kernels_answer => {
                partly.push(
                    "no newer Linux kernel waits for the next restart (only the kernels were compared)"
                        .to_string(),
                );
                partly.push(why);
            }
            Err(why) => unknown.push(why),
        }
    }
    if !needed.is_empty() {
        (REQUIRED, needed)
    } else if !unknown.is_empty() {
        (UNKNOWN, unknown)
    } else {
        (NOT_REQUIRED, partly)
    }
}

/// A kernel version as /usr/lib/modules names it, as numbers and kind: ((6, 1, 0, 26),
/// "amd64") from "6.1.0-26-amd64" (Debian 12, Ubuntu), and ((6, 12, 48, 0), "amd64") from
/// "6.12.48+deb13-amd64" (Debian 13: its release tag after a +), and ((6, 17, 8, 300),
/// "x86_64") from "6.17.8-300.fc45.x86_64" (Fedora, RHEL); None for another form.
fn kernel_parts(name: &str) -> Option<(Vec<u64>, &str)> {
    let decimal = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    let (version, rest) = name.split_once('-').unwrap_or((name, ""));
    let version = version.split_once('+').map_or(version, |(v, _)| v);
    let mut numbers = Vec::new();
    for n in version.split('.') {
        if !decimal(n) {
            return None;
        }
        numbers.push(n.parse().ok()?);
    }
    // Fedora and RHEL: the release's leading numbers count ("503.11.1" of
    // "5.14.0-503.11.1.el9_5.x86_64"), the distribution's tag does not, and the kind is
    // the architecture with its variant ("x86_64+debug").
    if let (false, Some((release, kind))) = (rest.contains('-'), rest.rsplit_once('.')) {
        for n in release.split('.').take_while(|n| decimal(n)) {
            numbers.push(n.parse().ok()?);
        }
        return Some((numbers, kind));
    }
    let (build, kind) = rest.split_once('-').unwrap_or((rest, ""));
    let (build, kind) = if decimal(build) {
        (build, kind)
    } else {
        ("0", rest)
    };
    numbers.push(build.parse().ok()?);
    Some((numbers, kind))
}

/// The newest of `installed` that is of the running kernel's kind (amd64, rt-amd64,
/// generic, x86_64...) and newer than it, or None.
fn newer_kernel(running: &str, installed: &[String]) -> Option<String> {
    let (mine, kind) = kernel_parts(running)?;
    installed
        .iter()
        .filter_map(|name| {
            let (numbers, their_kind) = kernel_parts(name)?;
            (their_kind == kind && numbers > mine).then(|| (numbers, name.clone()))
        })
        .max()
        .map(|(_, name)| name)
}

/// The KEY=value pairs of /etc/os-release, unquoted.
fn release_field(os_release: &str, key: &str) -> String {
    os_release
        .lines()
        .filter(|line| !line.trim_start().starts_with('#'))
        .filter_map(|line| line.split_once('='))
        .find(|(k, _)| k.trim() == key)
        .map(|(_, v)| v.trim().trim_matches('"').trim_matches('\'').to_string())
        .unwrap_or_default()
}

/// Said once the end of support this Linux version names (os-release's SUPPORT_END, as
/// Fedora sets it) is past: its updates then simply stop, which looks like nothing waiting.
pub(crate) fn unsupported(os_release: &str, now: f64) -> Option<String> {
    let end =
        chrono::NaiveDate::parse_from_str(&release_field(os_release, "SUPPORT_END"), "%Y-%m-%d")
            .ok()?;
    let today = chrono::DateTime::from_timestamp(now as i64, 0)?.date_naive();
    (end < today).then(|| filled(
        "This version of Linux has had no support since {end}, so it gets no more security fixes. Upgrade it to a newer version",
        &[("end", &end)],
    ))
}

/// Everything the System tab shows.
fn status(os_release: &str, call: Call, kernels: &Kernels, now: f64) -> Value {
    let family = system_update::family(os_release).map(|(name, _)| name);
    let system = [
        release_field(os_release, "PRETTY_NAME"),
        release_field(os_release, "ID"),
    ]
    .into_iter()
    .find(|v| !v.is_empty())
    .unwrap_or_else(|| "unknown".to_string());
    let mut result = json!({"format": FORMAT, "checked_at": now, "system": system, "family": family,
        "unsupported": unsupported(os_release, now)});
    let Some(query) = family.and_then(update_query) else {
        result["note"] = json!("NekoServer can't list the updates of this kind of Linux");
        return result;
    };
    let family = family.unwrap_or_default();
    let refreshed = match not_refreshed(family, call) {
        Some(why) => Err(why),
        None => pending(&query, call),
    };
    let (found, why) = match refreshed {
        Ok(mut found) => {
            if matches!(family, "fedora" | "rhel" | "centos") {
                dnf_installed(&mut found, call);
            }
            if let Some(note) = mark_security(family, &mut found, call) {
                result["security_note"] = json!(note);
            }
            (Some(found), None)
        }
        Err(why) => (None, Some(why)),
    };
    result["count"] = json!(found.as_ref().map(Vec::len));
    result["updates"] = json!(found.map(|all| all.into_iter().take(SHOWN).collect::<Vec<_>>()));
    result["note"] = json!(why);
    let (restart, reasons) = restart_needed(family, call, kernels);
    result["restart"] = json!(restart);
    result["restart_reasons"] = json!(reasons);
    result["restart_needed"] = json!(restart == REQUIRED);
    result
}

/// A program on the services' PATH.
fn installed(program: &str) -> bool {
    std::env::var("PATH")
        .unwrap_or_else(|_| "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin".to_string())
        .split(':')
        .any(|folder| Path::new(folder).join(program).is_file())
}

/// A read-only query: (exit code, output). A program that is not there is MISSING, one
/// that did not end in time (or could not be run) TIMED_OUT.
fn call(argv: &[&str], timeout: u64) -> (i32, String) {
    if !installed(argv[0]) {
        return (MISSING, String::new());
    }
    common::command(argv, timeout).unwrap_or((TIMED_OUT, String::new()))
}

/// The line the timer's log gets.
fn said(result: &Value) -> String {
    let count = match result["count"].as_u64() {
        Some(count) => counted(
            count,
            &Forms::new(
                "Linux updates: {count} package update is waiting",
                "Linux updates: {count} package updates are waiting",
            ),
            &[],
        ),
        None => filled(
            "Linux updates: NekoServer can't tell which are waiting ({why})",
            &[("why", &result["note"].as_str().unwrap_or("no reason given"))],
        ),
    };
    let restart = match result["restart"].as_str() {
        Some(REQUIRED) => "Your server needs a restart.",
        Some(UNKNOWN) => "NekoServer can't tell whether your server needs a restart.",
        _ => "No restart is needed.",
    };
    sentences([count.as_str(), restart])
}

/// This computer's kernels, with `running` the one it runs now (uname -r).
fn this_pc(running: &str) -> Kernels<'_> {
    Kernels {
        running,
        modules: Path::new("/usr/lib/modules"),
        flag: Path::new("/run/reboot-required"),
        booted: crate::collect::uptime().map_or(UNIX_EPOCH, |up| {
            SystemTime::now() - Duration::from_secs_f64(up)
        }),
    }
}

/// Whether this computer needs a restart now, by the System tab's own checks: the night's
/// system updates restart it when they do.
pub(crate) fn restart_required(family: &str) -> bool {
    let running = common::probe(&["uname", "-r"], 10).1.trim().to_string();
    restart_needed(family, &call, &this_pc(&running)).0 == REQUIRED
}

/// The packages an install set up or upgraded, as apt ("Setting up libc6:amd64 (...)") or
/// pacman ("upgrading glibc...") says them.
pub(crate) fn upgraded(said: &str) -> impl Iterator<Item = &str> {
    said.lines()
        .filter_map(|line| {
            let (_, rest) = line
                .split_once("Setting up ")
                .or_else(|| line.split_once("upgrading "))?;
            rest.split([' ', ':']).next()
        })
        .map(|name| name.trim_end_matches('.'))
}
/// One of them whose update needs a restart (REBOOT): Debian and Arch have no check of
/// their own that sees a new glibc or systemd.
pub(crate) fn restart_package(said: &str) -> Option<&str> {
    upgraded(said).find(|name| REBOOT.is_match(name))
}

/// `system-check --config <maintenance settings>`: the System tab's daily look.
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::settings_json(&cfgpath, "the monthly check", 2_000_000)?;
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    // The SSD must be the one the settings name, mounted: with it missing, its folder is
    // a plain one on the system disk, and the answer would be written there.
    backup::guard_data(&cfgpath, &data)?;
    let held = common::expect_drive(&data)?;
    let os_release = std::fs::read_to_string("/etc/os-release").unwrap_or_default();
    let running = common::probe(&["uname", "-r"], 10).1.trim().to_string();
    system_update::wait_for_lock(
        Path::new(system_update::APT_LISTS_LOCK),
        system_update::LISTS_WAIT,
    );
    let mut result = status(&os_release, &call, &this_pc(&running), common::now());
    // A Linux that updates only as a whole: whether the monthly night can take a snapshot
    // the boot menu starts (the System tab names it only then).
    if system_update::family(&os_release).is_some_and(|(_, rolling)| rolling) {
        result["boot_snapshots"] = json!(system_update::startable_snapshots());
    }
    let folder = data.join(crate::updates::FOLDER);
    held.unless_gone(common::directory(&folder, 0o700))?;
    held.unless_gone(common::atomic_json(&folder.join("system.json"), &result))?;
    println!("{}", said(&result));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The shape a real Ubuntu 24.04 gives.
    const APT: &str = "NOTE: This is only a simulation!
Inst libc6 [2.39-0ubuntu8] (2.39-0ubuntu8.9 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])
Inst base-files [13ubuntu10] (13ubuntu10.5 Ubuntu:24.04/noble-updates [amd64])
Inst docker.io [26.1.3-0ubuntu1] (27.5.1-0ubuntu3 Ubuntu:24.04/noble-updates [amd64])
Inst linux-image-6.8.0-49-generic (6.8.0-49.49 Ubuntu:24.04/noble-security [amd64])
Conf libc6 (2.39-0ubuntu8.9 Ubuntu:24.04/noble-updates [amd64])
";

    fn scratch(name: &str) -> std::path::PathBuf {
        let dir =
            crate::testkit::temp_dir().join(format!("neko-syscheck-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }
    fn no_kernels() -> Kernels<'static> {
        Kernels {
            running: "x",
            modules: Path::new("/nonexistent"),
            flag: Path::new("/nonexistent"),
            booted: UNIX_EPOCH,
        }
    }
    fn os(id: &str) -> String {
        match id {
            "fedora" => "ID=fedora\n".into(),
            "arch" => "ID=arch\n".into(),
            "suse" => "ID=\"opensuse-leap\"\nID_LIKE=\"suse opensuse\"\n".into(),
            _ => "ID=ubuntu\nID_LIKE=debian\nPRETTY_NAME=\"Ubuntu 24.04 LTS\"\n".into(),
        }
    }

    #[test]
    fn a_linux_version_past_its_end_of_support_is_said() {
        let fedora = "ID=fedora\nSUPPORT_END=2026-05-13\n";
        let may_14 = 1_778_716_800.0;
        assert!(unsupported(fedora, may_14)
            .unwrap()
            .contains("since 2026-05-13"));
        assert_eq!(unsupported(fedora, may_14 - 2.0 * 86400.0), None);
        assert_eq!(unsupported(&os("debian"), may_14), None);
        let found = status(
            fedora,
            &|_: &[&str], _| (MISSING, String::new()),
            &no_kernels(),
            may_14,
        );
        assert!(found["unsupported"].is_string());
    }
    #[test]
    fn each_family_is_read_without_changing_anything() {
        let found = apt_updates(APT);
        let names: Vec<_> = found.iter().map(|u| u["name"].as_str().unwrap()).collect();
        assert_eq!(
            names,
            [
                "libc6",
                "base-files",
                "docker.io",
                "linux-image-6.8.0-49-generic"
            ]
        );
        assert_eq!(
            (&found[0]["from"], &found[0]["to"], &found[0]["security"]),
            (
                &json!("2.39-0ubuntu8"),
                &json!("2.39-0ubuntu8.9"),
                &json!(true)
            )
        );
        assert_eq!(
            found[3]["from"], "",
            "a new kernel package: nothing installed before"
        );
        assert_eq!(
            dnf_updates("\nkernel.x86_64   6.11.4-301.fc41   updates\nObsoleting Packages\n")[0]
                ["name"],
            "kernel"
        );
        // dnf4 wraps a long name onto a line of its own; the obsoleting section repeats an
        // update listed above it, and its obsoleted package is not an update.
        let wrapped = dnf_updates(
            "kernel.x86_64                     6.11.4-301.fc41          updates\n\
             python3-a-very-long-package-name-indeed.noarch\n\
             \x20                                 1.2.3-1.fc40             updates\n\
             grub2.x86_64                      2.12-1.fc41              updates\n\
             Obsoleting Packages\n\
             grub2.x86_64                      2.12-1.fc41              updates\n\
             \x20   grub2-old.x86_64              2.06-1.fc40              @updates\n",
        );
        let names: Vec<_> = wrapped
            .iter()
            .map(|u| u["name"].as_str().unwrap())
            .collect();
        assert_eq!(
            names,
            ["kernel", "python3-a-very-long-package-name-indeed", "grub2"]
        );
        assert_eq!(
            zypper_updates(
                "S | Repository | Name | Current | Available | Arch\nv | Main | samba | 4.19 | 4.20 | x86_64\n"
            ),
            [json!({"name": "samba", "from": "4.19", "to": "4.20", "security": null})],
            "not known"
        );
        assert_eq!(
            pacman_updates("linux 6.11.1-1 -> 6.11.2-1\n")[0]["to"],
            "6.11.2-1"
        );
        // Only queries: no install, remove or refresh of the package lists.
        for family in ["debian", "fedora", "rhel", "suse", "arch"] {
            let argv = update_query(family).unwrap().argv;
            for word in ["install", "upgrade", "update", "-Sy", "-Syu", "refresh"] {
                assert!(!argv.contains(&word), "{argv:?}");
            }
        }
        assert!(
            update_query("debian").unwrap().argv.contains(&"-s"),
            "apt-get only simulates"
        );
    }

    #[test]
    fn security_fixes_are_told_where_the_system_says_and_not_known_elsewhere() {
        let dnf = |argv: &[&str], _: u64| {
            match argv {
            ["dnf", "-q", "updateinfo", ..] => {
                (0, "FEDORA-2026-1a2b3c  Important/Sec.  openssl-libs-1:3.2.4-1.fc42.x86_64\n".into())
            }
            ["dnf", "needs-restarting", ..] => (0, String::new()),
            ["dnf", ..] => (
                100,
                "openssl-libs.x86_64  1:3.2.4-1.fc42  updates\nbash.x86_64  5.2.37-1.fc42  updates\n".into(),
            ),
            _ => (MISSING, String::new()),
        }
        };
        let found = status(&os("fedora"), &dnf, &no_kernels(), 0.0);
        let security: Vec<_> = found["updates"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| (u["name"].as_str().unwrap(), u["security"].clone()))
            .collect();
        assert_eq!(
            security,
            [("openssl-libs", json!(true)), ("bash", json!(false))]
        );
        assert!(found.get("security_note").is_none());
        // CentOS Stream publishes no security notices: "not known", never "no".
        let found = status(
            "ID=\"centos\"\nID_LIKE=\"rhel fedora\"\n",
            &dnf,
            &no_kernels(),
            0.0,
        );
        assert!(found["updates"][0]["security"].is_null());
        assert!(found["security_note"]
            .as_str()
            .unwrap()
            .contains("CentOS Stream"));
        // Arch without arch-audit, and openSUSE: "not known", never "no".
        let arch = |argv: &[&str], _: u64| match argv[0] {
            "checkupdates" => (0, "openssl 3.4.0-1 -> 3.4.1-1\n".into()),
            _ => (MISSING, String::new()),
        };
        let found = status(&os("arch"), &arch, &no_kernels(), 0.0);
        assert!(found["updates"][0]["security"].is_null());
        assert!(found["security_note"]
            .as_str()
            .unwrap()
            .contains("install arch-audit"));
        let audited = |argv: &[&str], _: u64| match argv[0] {
            "checkupdates" => (
                0,
                "openssl 3.4.0-1 -> 3.4.1-1\nbash 5.2-1 -> 5.3-1\n".into(),
            ),
            "arch-audit" => (
                1,
                "Package openssl is affected by CVE-2026-0001. High risk! Update to 3.4.1-1!\n"
                    .into(),
            ),
            _ => (MISSING, String::new()),
        };
        let found = status(&os("arch"), &audited, &no_kernels(), 0.0);
        let marks: Vec<_> = found["updates"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| u["security"].clone())
            .collect();
        assert_eq!(marks, [json!(true), json!(false)]);
        let zypper = |argv: &[&str], _: u64| {
            match argv[0] {
            "zypper" => (
                0,
                "S | Repository | Name | Current | Available | Arch\nv | Main | samba | 4.19 | 4.20 | x86_64\n".into(),
            ),
            _ => (MISSING, String::new()),
        }
        };
        let found = status(&os("suse"), &zypper, &no_kernels(), 0.0);
        assert!(found["updates"][0]["security"].is_null());
        assert!(found["security_note"]
            .as_str()
            .unwrap()
            .contains("security patches, not the packages"));
        // Debian says it in the list itself: no extra query, no note.
        assert!(security_query("debian").is_none());
    }

    #[test]
    fn updates_are_never_read_from_lists_that_were_not_refreshed() {
        // Debian: the lists are refreshed before the simulation reads them.
        let asked = std::cell::RefCell::new(vec![]);
        let apt = |argv: &[&str], _: u64| {
            asked.borrow_mut().push(argv.join(" "));
            match argv {
                ["apt-get", "-q", "update"] => (
                    0,
                    "Hit:1 http://deb.debian.org/debian bookworm InRelease\n".to_string(),
                ),
                ["apt-get", "-s", ..] => (0, String::new()),
                _ => (MISSING, String::new()),
            }
        };
        let found = status(&os("debian"), &apt, &no_kernels(), 0.0);
        assert_eq!(found["count"], 0);
        assert!(
            asked.borrow()[0] == "apt-get -q update",
            "{:?}",
            asked.borrow()
        );
        // A list that did not download (apt-get still ends with 0): not "none waiting".
        let offline = |argv: &[&str], _: u64| {
            match argv {
            ["apt-get", "-q", "update"] => (
                0,
                "Err:1 http://deb.debian.org/debian bookworm InRelease\n  Temporary failure resolving 'deb.debian.org'\n".to_string(),
            ),
            ["apt-get", "-s", ..] => (0, String::new()),
            _ => (MISSING, String::new()),
        }
        };
        let found = status(&os("debian"), &offline, &no_kernels(), 0.0);
        assert!(found["count"].is_null(), "{found}");
        assert!(found["note"]
            .as_str()
            .unwrap()
            .contains("couldn't refresh the package lists"));
        // openSUSE: a refresh that failed.
        let zypper = |argv: &[&str], _: u64| match argv {
            ["zypper", "--non-interactive", "refresh"] => (4, String::new()),
            ["zypper", ..] => (0, String::new()),
            _ => (MISSING, String::new()),
        };
        let found = status(&os("suse"), &zypper, &no_kernels(), 0.0);
        assert!(found["count"].is_null(), "{found}");
        assert!(found["note"]
            .as_str()
            .unwrap()
            .contains("zypper refresh ended with exit code 4"));
        // A repository apt could not read at all (it ends with 100): the note names it.
        let gone = |argv: &[&str], _: u64| {
            match argv {
            ["apt-get", "-q", "update"] => (
                100,
                "Hit:1 http://deb.debian.org/debian bookworm InRelease\nErr:2 https://ppa.example.org/x noble Release\n  404  Not Found\n".to_string(),
            ),
            _ => (MISSING, String::new()),
        }
        };
        let found = status(&os("debian"), &gone, &no_kernels(), 0.0);
        assert!(found["note"].as_str().unwrap().contains(
            "apt-get update ended with exit code 100: Err:2 https://ppa.example.org/x noble Release"
        ), "{found}");
        // dnf and checkupdates download fresh lists themselves.
        assert!(lists_refresh("fedora").is_none() && lists_refresh("arch").is_none());
    }

    #[test]
    fn what_an_update_means_is_said() {
        let query = update_query("debian").unwrap();
        let found = pending(&query, &|_: &[&str], _: u64| (0, APT.to_string())).unwrap();
        let by_name = |name: &str| found.iter().find(|u| u["name"] == name).unwrap().clone();
        assert!(
            by_name("libc6")["reboot"] == true
                && by_name("linux-image-6.8.0-49-generic")["reboot"] == true
        );
        assert_eq!(by_name("base-files")["reboot"], false);
        assert_eq!(
            by_name("docker.io")["restarts"],
            json!(["Docker (every app restarts)"])
        );
        // systemd-dev is not systemd, and needs no restart.
        assert!(!REBOOT.is_match("systemd-dev") && REBOOT.is_match("systemd"));
        // The CachyOS kernels need a restart too, their headers do not.
        assert!(REBOOT.is_match("linux-cachyos") && REBOOT.is_match("linux-cachyos-lts"));
        assert!(!REBOOT.is_match("linux-cachyos-headers") && !REBOOT.is_match("linux-api-headers"));
        // An install that upgraded one, as apt and pacman say it.
        let apt =
            "Setting up docker.io (26.1.5) ...\nSetting up libc6:amd64 (2.36-9+deb12u9) ...\n";
        assert_eq!(restart_package(apt), Some("libc6"));
        assert_eq!(upgraded(apt).collect::<Vec<_>>(), ["docker.io", "libc6"]);
        assert_eq!(restart_package("(2/3) upgrading glibc...\n"), Some("glibc"));
        assert_eq!(
            restart_package("Setting up systemd-dev (252.33-1) ...\n"),
            None
        );
        // Arch without pacman-contrib: said how to see them.
        let why = pending(&update_query("arch").unwrap(), &|_: &[&str], _: u64| {
            (MISSING, String::new())
        })
        .unwrap_err();
        assert!(why.contains("pacman-contrib"), "{why}");
        let why = pending(&query, &|_: &[&str], _: u64| (100, String::new())).unwrap_err();
        assert_eq!(why, "apt-get -s did not answer (exit code 100)");
    }

    #[test]
    fn a_replaced_kernel_or_the_systems_own_flag_means_a_restart() {
        let dir = scratch("restart");
        let modules = dir.join("modules");
        std::fs::create_dir_all(modules.join("6.8.0-49-generic")).unwrap();
        let flag = dir.join("reboot-required");
        let quiet = |_: &[&str], _: u64| (0, String::new());
        let at = |running| Kernels {
            running,
            modules: &modules,
            flag: &flag,
            booted: UNIX_EPOCH,
        };
        assert_eq!(
            restart_needed("debian", &quiet, &at("6.8.0-49-generic")),
            (NOT_REQUIRED, vec![])
        );
        let (state, why) = restart_needed("debian", &quiet, &at("6.8.0-45-generic"));
        assert_eq!(state, REQUIRED);
        assert!(why[0].contains("replaced by an update"));
        std::fs::write(&flag, "").unwrap();
        assert_eq!(
            restart_needed("debian", &quiet, &at("6.8.0-49-generic")).0,
            REQUIRED
        );
        let suse = |_: &[&str], _: u64| (102, String::new());
        let (state, why) = restart_needed("suse", &suse, &at("6.8.0-49-generic"));
        assert_eq!(state, REQUIRED);
        assert_eq!(why, ["Linux says so (zypper needs-rebooting)"]);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_newer_debian_kernel_waiting_means_a_restart() {
        // Debian keeps the running kernel's modules when a newer kernel is installed, and
        // with no update-notifier there is no flag either.
        let dir = scratch("debian");
        let modules = dir.join("modules");
        for name in ["6.1.0-25-amd64", "6.1.0-26-amd64", "6.1.0-27-rt-amd64"] {
            std::fs::create_dir_all(modules.join(name)).unwrap();
        }
        let flag = dir.join("reboot-required");
        let quiet = |_: &[&str], _: u64| (0, String::new());
        let at = |running| Kernels {
            running,
            modules: &modules,
            flag: &flag,
            booted: UNIX_EPOCH,
        };
        let (state, why) = restart_needed("debian", &quiet, &at("6.1.0-25-amd64"));
        assert_eq!(state, REQUIRED);
        assert!(why[0].contains("6.1.0-26-amd64"), "{why:?}");
        // The newest of its kind already runs (another kind's newer one doesn't count).
        assert_eq!(
            restart_needed("debian", &quiet, &at("6.1.0-26-amd64")),
            (NOT_REQUIRED, vec![])
        );
        // A newer kernel set up before the computer last started is one the boot loader
        // does not start (an older kernel kept as the default), so a restart would not
        // start it either.
        let set_up = modules.join("6.1.0-26-amd64");
        std::fs::write(set_up.join("modules.order"), "").unwrap();
        std::thread::sleep(Duration::from_millis(20));
        let started_since = Kernels {
            booted: SystemTime::now(),
            ..at("6.1.0-25-amd64")
        };
        // A DKMS rebuild after that start runs depmod there, which changes the folder.
        std::thread::sleep(Duration::from_millis(20));
        std::fs::write(set_up.join("modules.dep"), "").unwrap();
        assert_eq!(
            restart_needed("debian", &quiet, &started_since),
            (NOT_REQUIRED, vec![])
        );
        let names = |list: &[&str]| list.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            newer_kernel(
                "6.10.2-1-amd64",
                &names(&["6.9.12-1-amd64", "6.10.11-1-amd64"])
            )
            .as_deref(),
            Some("6.10.11-1-amd64")
        );
        assert_eq!(newer_kernel("weird", &names(&["6.1.0-1-amd64"])), None);
        // Debian 13 names its kernels 6.12.48+deb13-amd64.
        assert_eq!(
            newer_kernel(
                "6.12.43+deb13-amd64",
                &names(&["6.12.43+deb13-amd64", "6.12.48+deb13-amd64"])
            )
            .as_deref(),
            Some("6.12.48+deb13-amd64")
        );
        assert_eq!(
            newer_kernel(
                "6.12.48+deb13-amd64",
                &names(&["6.12.43+deb13-amd64", "6.12.48+deb13-cloud-amd64"])
            ),
            None
        );
        // Upgraded from Debian 12, the new release's kernel waiting.
        assert_eq!(
            newer_kernel(
                "6.1.0-26-amd64",
                &names(&["6.1.0-26-amd64", "6.12.48+deb13-amd64"])
            )
            .as_deref(),
            Some("6.12.48+deb13-amd64")
        );
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_restart_check_that_cannot_answer_is_not_known_never_not_needed() {
        let dir = scratch("unknown");
        let modules = dir.join("modules");
        // A running kernel whose name has no version to compare: Fedora and RHEL then
        // have no way left to tell.
        for name in ["6.8.0-49-generic", "custom"] {
            std::fs::create_dir_all(modules.join(name)).unwrap();
        }
        let flag = dir.join("flag");
        let at = |running| Kernels {
            running,
            modules: &modules,
            flag: &flag,
            booted: UNIX_EPOCH,
        };
        for (family, code, running) in [
            ("fedora", MISSING, "custom"),
            ("rhel", 2, "custom"),
            ("suse", MISSING, "6.8.0-49-generic"),
            ("suse", 4, "6.8.0-49-generic"),
        ] {
            let answer = move |_: &[&str], _: u64| (code, String::new());
            let (state, why) = restart_needed(family, &answer, &at(running));
            assert_eq!(state, UNKNOWN, "{family} {code}");
            assert!(
                why[0].contains("not installed") || why[0].contains("did not answer"),
                "{why:?}"
            );
        }
        // Nor with no kernel folders to compare.
        let missing = |_: &[&str], _: u64| (MISSING, String::new());
        assert_eq!(restart_needed("fedora", &missing, &no_kernels()).0, UNKNOWN);
        // Their own "not needed": not needed.
        let quiet = |_: &[&str], _: u64| (0, String::new());
        assert_eq!(
            restart_needed("fedora", &quiet, &at("6.8.0-49-generic")).0,
            NOT_REQUIRED
        );
        // A needed restart wins over a check that could not answer.
        assert_eq!(
            restart_needed("fedora", &missing, &at("6.8.0-1-generic")).0,
            REQUIRED
        );
        // No kernel folders to compare: not known either.
        assert_eq!(restart_needed("arch", &quiet, &no_kernels()).0, UNKNOWN);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn fedora_and_rhel_ask_dnf_and_else_compare_the_kernels() {
        let dir = scratch("fedora");
        let modules = dir.join("modules");
        for name in [
            "6.17.7-300.fc45.x86_64",
            "6.17.8-300.fc45.x86_64",
            "6.17.9-300.fc45.x86_64+debug",
        ] {
            std::fs::create_dir_all(modules.join(name)).unwrap();
        }
        let flag = dir.join("flag");
        let at = |running| Kernels {
            running,
            modules: &modules,
            flag: &flag,
            booted: UNIX_EPOCH,
        };
        let answer = |code: i32, said: &'static str| {
            move |argv: &[&str], _: u64| {
                assert_eq!(argv, ["dnf", "needs-restarting", "-r"]);
                (code, said.to_string())
            }
        };
        // dnf5's needs-restarting (dnf5-plugins) and dnf4's say it in the same words.
        let needed = answer(
            1,
            "Core libraries or services have been updated since boot-up:\n  * kernel\n\n\
             Reboot is required to fully utilize these updates.\n",
        );
        assert_eq!(
            restart_needed("fedora", &needed, &at("6.17.8-300.fc45.x86_64")),
            (
                REQUIRED,
                vec!["Linux says so (dnf needs-restarting)".to_string()]
            )
        );
        // The system update asks the same: DNF keeps the running kernel installed beside
        // the new one, so "its modules are gone" alone would never restart.
        assert_eq!(
            restart_needed("fedora", &needed, &at("6.17.8-300.fc45.x86_64")).0,
            REQUIRED
        );
        let not_needed = answer(
            0,
            "No core libraries or services have been updated since boot-up.\n\
             Reboot should not be necessary.\n",
        );
        assert_eq!(
            restart_needed("rhel", &not_needed, &at("6.17.7-300.fc45.x86_64")),
            (NOT_REQUIRED, vec![]),
            "dnf's answer is taken over the kernels'"
        );
        // dnf5 without dnf5-plugins exits with 2: the kernels are compared instead.
        let no_plugin = answer(2, "");
        let (state, why) = restart_needed("fedora", &no_plugin, &at("6.17.7-300.fc45.x86_64"));
        assert_eq!(state, REQUIRED);
        assert!(why[0].contains("(6.17.8-300.fc45.x86_64)"), "{why:?}");
        assert_eq!(
            restart_needed("fedora", &no_plugin, &at("6.17.8-300.fc45.x86_64")),
            (
                NOT_REQUIRED,
                vec![
                    "no newer Linux kernel waits for the next restart (only the kernels were compared)"
                        .to_string(),
                    "dnf needs-restarting did not answer (exit code 2): it comes with the package dnf5-plugins"
                        .to_string()
                ]
            ),
            "the debug kernel is another kind"
        );
        // dnf4 without the plugin exits with 1, saying nothing on its output: no answer.
        let (state, why) = restart_needed("rhel", &answer(1, ""), &at("6.17.8-300.fc45.x86_64"));
        assert_eq!(state, NOT_REQUIRED);
        assert!(
            why[1].ends_with("it comes with the package dnf-plugins-core"),
            "{why:?}"
        );
        // dnf5 that cannot answer yet (no network after a start) has its plugin: no hint.
        let (_, why) = restart_needed("fedora", &answer(1, ""), &at("6.17.8-300.fc45.x86_64"));
        assert_eq!(
            why[1], "dnf needs-restarting did not answer (exit code 1)",
            "{why:?}"
        );
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn fedora_and_rhel_kernel_names_are_compared() {
        assert_eq!(
            kernel_parts("6.17.8-300.fc45.x86_64"),
            Some((vec![6, 17, 8, 300], "x86_64"))
        );
        assert_eq!(
            kernel_parts("5.14.0-503.11.1.el9_5.x86_64+debug"),
            Some((vec![5, 14, 0, 503, 11, 1], "x86_64+debug"))
        );
        let names = |list: &[&str]| list.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            newer_kernel(
                "6.17.8-300.fc45.x86_64",
                &names(&[
                    "6.17.8-300.fc45.x86_64",
                    "6.17.10-200.fc45.x86_64",
                    "6.17.12-300.fc45.x86_64+debug"
                ])
            )
            .as_deref(),
            Some("6.17.10-200.fc45.x86_64")
        );
        // After an upgrade to the next Fedora release, its kernel waiting.
        assert_eq!(
            newer_kernel(
                "6.17.8-200.fc44.x86_64",
                &names(&["6.17.8-200.fc44.x86_64", "6.17.8-300.fc45.x86_64"])
            )
            .as_deref(),
            Some("6.17.8-300.fc45.x86_64")
        );
        // RHEL counts the numbers of the release; another architecture does not count.
        assert_eq!(
            newer_kernel(
                "5.14.0-503.11.1.el9_5.x86_64",
                &names(&[
                    "5.14.0-503.9.1.el9_5.x86_64",
                    "5.14.0-503.15.1.el9_5.x86_64",
                    "5.14.0-503.16.1.el9_5.aarch64"
                ])
            )
            .as_deref(),
            Some("5.14.0-503.15.1.el9_5.x86_64")
        );
        // A release candidate is older than its release.
        assert_eq!(
            newer_kernel(
                "6.18.0-0.rc3.31.fc45.x86_64",
                &names(&["6.18.0-1.fc45.x86_64"])
            )
            .as_deref(),
            Some("6.18.0-1.fc45.x86_64")
        );
    }

    #[test]
    fn dnf_updates_show_the_installed_version_from_rpm() {
        let installed = "bash (none):5.2.37-1.fc45.x86_64\n\
                         openssl-libs 1:3.5.1-2.fc45.x86_64\n\
                         glibc (none):2.42-4.fc45.i686\n\
                         glibc (none):2.42-5.fc45.x86_64\n\
                         tzdata (none):2025a-1.fc45.noarch\n\
                         package python3-newdep is not installed\n";
        let versions = rpm_versions(installed);
        let key = |name: &str, arch: &str| (name.to_string(), arch.to_string());
        assert_eq!(versions[&key("bash", "x86_64")], "0:5.2.37-1.fc45");
        assert_eq!(versions[&key("openssl-libs", "x86_64")], "1:3.5.1-2.fc45");
        assert_eq!(versions.len(), 5, "{versions:?}");
        let asked = std::cell::RefCell::new(Vec::new());
        let dnf = |argv: &[&str], _: u64| match argv {
            ["rpm", ..] => {
                asked.borrow_mut().push(argv.join(" "));
                (1, installed.to_string())
            }
            ["dnf", "-q", "check-update"] => (
                100,
                "bash.x86_64          5.2.37-2.fc45   updates\n\
                 openssl-libs.x86_64  1:3.5.1-3.fc45  updates\n\
                 glibc.i686           2.42-5.fc45     updates\n\
                 tzdata.noarch        1:2025b-1.fc45  updates\n\
                 python3-newdep.noarch 1.0-1.fc45     updates\n"
                    .to_string(),
            ),
            _ => (0, String::new()),
        };
        let found = status(&os("fedora"), &dnf, &no_kernels(), 0.0);
        let shown: Vec<_> = found["updates"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| {
                (
                    u["name"].as_str().unwrap(),
                    u["from"].as_str().unwrap(),
                    u["to"].as_str().unwrap(),
                )
            })
            .collect();
        assert_eq!(
            shown,
            [
                ("bash", "5.2.37-1.fc45", "5.2.37-2.fc45"),
                ("openssl-libs", "1:3.5.1-2.fc45", "1:3.5.1-3.fc45"),
                ("glibc", "2.42-4.fc45", "2.42-5.fc45"),
                ("tzdata", "0:2025a-1.fc45", "1:2025b-1.fc45"),
                ("python3-newdep", "", "1.0-1.fc45"),
            ]
        );
        assert!(found["updates"][0].get("arch").is_none());
        // One rpm call, each name once.
        assert_eq!(
            *asked.borrow(),
            ["rpm -q --qf %{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\\n bash glibc openssl-libs python3-newdep tzdata"]
        );
        // Without rpm's answer every update is still listed, its "from" empty.
        let no_rpm = |argv: &[&str], _: u64| match argv[0] {
            "rpm" => (TIMED_OUT, String::new()),
            _ => dnf(argv, 0),
        };
        let found = status(&os("fedora"), &no_rpm, &no_kernels(), 0.0);
        assert_eq!(found["count"], 5);
        assert_eq!(found["updates"][1]["from"], "");
    }

    #[test]
    fn the_status_counts_every_update_and_lists_the_first_ones() {
        let many: String = (0..400)
            .map(|n| format!("Inst p{n} [1] (2 Ubuntu:24.04/noble-updates [amd64])\n"))
            .collect();
        let result = status(
            &os("debian"),
            &|_: &[&str], _: u64| (0, many.clone()),
            &no_kernels(),
            5.0,
        );
        assert_eq!(result["count"], 400);
        assert_eq!(result["updates"].as_array().unwrap().len(), SHOWN);
        assert_eq!(result["system"], "Ubuntu 24.04 LTS");
        assert_eq!(
            (result["format"].as_str(), result["family"].as_str()),
            (Some(FORMAT), Some("debian"))
        );
        assert!(
            result["note"].is_null()
                && result["restart"] == UNKNOWN
                && result["restart_needed"] == false
        );
        assert_eq!(
            said(&result),
            "Linux updates: 400 package updates are waiting. NekoServer can't tell whether your server needs a restart."
        );
        // A system NekoServer has no package support for: said, nothing listed.
        let other = status(
            "ID=gentoo\n",
            &|_: &[&str], _: u64| (0, String::new()),
            &no_kernels(),
            5.0,
        );
        assert!(other["note"]
            .as_str()
            .unwrap()
            .contains("can't list the updates of this kind of Linux"));
        assert!(other.get("updates").is_none() && other["family"].is_null());
    }

    #[test]
    fn the_answer_is_never_written_where_the_ssd_is_missing() {
        // An SSD that is not mounted leaves a plain folder on the system disk: the drive
        // check refuses it before anything is written there.
        let dir = scratch("no-ssd");
        let ssd = dir.join("ssd");
        std::fs::create_dir_all(&ssd).unwrap();
        let settings = dir.join("maintenance.json");
        std::fs::write(
            &settings,
            json!({"data_mount": ssd, "storage": {"data_ssd": {"uuid": "ssd-0001", "fstype": "ext4"}}}).to_string(),
        )
        .unwrap();
        assert!(backup::guard_data(&settings, &ssd).is_err());
        let source = include_str!("system_check.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        assert!(run.find("guard_data(").unwrap() < run.find("common::directory(").unwrap());
        assert!(!ssd.join("backups").exists());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn the_answer_is_written_where_the_dashboard_reads_it() {
        // collect.rs reads backups/updates/system.json in this format.
        assert_eq!(crate::updates::FOLDER, "backups/updates");
        assert!(
            include_str!("collect.rs").contains("saved[\"format\"] != \"neko-system-check-v1\"")
        );
        // Whether the boot menu can start the monthly snapshot (the System tab's note).
        assert!(include_str!("collect.rs")
            .contains("\"boot_snapshots\": saved[\"boot_snapshots\"] == true,"));
        assert!(include_str!("system_check.rs")
            .contains("result[\"boot_snapshots\"] = json!(system_update::startable_snapshots());"));
    }
}
