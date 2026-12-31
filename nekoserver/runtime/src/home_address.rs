//! The server's address on the home network changed: NekoServer moves to the new one itself.
//!
//! The home addresses of the apps (https://192.168.1.20:8443/), the dashboard's own and the
//! shared folders are bound to the address this server had when setup ran. A new router, or
//! one that hands out another address after a restart, leaves them answering nowhere until
//! setup runs again for the new address.
//!
//! This job looks every few minutes (modules/gateway_lan.py installs its timer). When the
//! saved address is no longer this server's and the home network gives it another one, and
//! that other one is still there a minute later (an address on its way in or out is not
//! followed), it has setup run again without questions (home_address.py move), as a drive
//! change from the dashboard does: setup finds the new address and moves the gateway, the
//! certificates and the shared folders to it. Nothing is done while the server has no
//! home-network address at all (a cable out, the router off): the saved one is kept, and
//! the gateway comes back by itself.
use crate::{
    common::{self, Error, Result},
    startup,
    words::{counted, filled, Forms, Technical},
    Args,
};
use serde_json::{json, Map, Value};
use std::{
    fs,
    net::Ipv4Addr,
    path::{Path, PathBuf},
    process::Command,
    time::Duration,
};

/// What the last look found, until the PC restarts: the address seen and what was done.
const SEEN: &str = "/run/nekoserver-home-address.json";
const FORMAT: &str = "neko-home-address-v1";
/// After a setup run that did not work for an address, that address is tried again after
/// this long, then after twice as long each time, and at most MOST_BETWEEN: a run takes
/// minutes of a slow server's time.
const TRY_AGAIN: f64 = 3600.0;
const MOST_BETWEEN: f64 = 4.0 * TRY_AGAIN;
/// The home gateway's settings as setup wrote them (gateway_tools.py LAN_CONFIG), and the
/// link systemd keeps while the gateway is switched on.
const GATEWAY_SETTINGS: &str = "/etc/nekoserver-gateway/lan.json";
const GATEWAY_ON: &str =
    "/etc/systemd/system/multi-user.target.wants/nekoserver-gateway-lan.service";
/// Between the look that finds a new address and the one that follows it.
const SECOND_LOOK: Duration = Duration::from_secs(60);
const GATEWAY: &str = "nekoserver-gateway-lan.service";
/// What home_address.py move answers when an upgrade or a drive move holds the operation
/// lock: nothing was done, and the next look tries again.
const BUSY: i32 = 2;

/// What one look decides.
#[derive(Debug, PartialEq)]
enum Due {
    /// The saved address is this server's.
    Same,
    /// No home address chosen in the settings.
    None,
    /// No home-network address at all.
    Offline,
    /// A new address, seen for the first time, or tried not long ago.
    Wait(String),
    /// A new address seen before: setup runs again for it.
    Move(String),
}

/// A connection that may be the home network, with its address and network.
#[derive(Debug, Clone, PartialEq)]
struct Candidate {
    interface: String,
    ip: String,
}

/// What the job reads and does outside itself, so the tests can stand in for it.
struct World<'a> {
    /// This PC's connections (`ip -j address show up`).
    rows: &'a dyn Fn() -> Result<Value>,
    /// The connection is Wi-Fi.
    wireless: &'a dyn Fn(&str) -> bool,
    /// The connection the default route uses.
    route: &'a dyn Fn() -> Option<String>,
    now: &'a dyn Fn() -> f64,
    sleep: &'a dyn Fn(Duration),
    /// The home gateway started again when it had given up (`gateway_started`).
    gateway_started: &'a dyn Fn(bool) -> Option<bool>,
    /// Setup run again for the new address (home_address.py move): its exit code.
    follow: &'a dyn Fn(&str) -> i32,
    /// The address the home gateway serves (`served`).
    served: &'a dyn Fn() -> Option<String>,
    /// Setup is running: it sets the addresses up itself.
    setup_running: &'a dyn Fn() -> bool,
    seen: &'a Path,
}

/// The address the home gateway is set up to listen on, read from its own settings; None
/// while it is switched off or was never set up.
fn served_by(settings: &Path, on: &Path) -> Option<String> {
    fs::symlink_metadata(on).ok()?;
    let servers = common::json(settings, 1_000_000)["apps"]["http"]["servers"].clone();
    let listen = servers["portal"]["listen"][0].as_str()?.to_string();
    Some(listen.rsplit_once(':')?.0.to_string())
}
/// `served_by` on this server.
pub(crate) fn served() -> Option<String> {
    served_by(Path::new(GATEWAY_SETTINGS), Path::new(GATEWAY_ON))
}
/// The note of the last run that did not work: (the address it was for, when it is tried
/// again); None when none is kept.
pub(crate) fn failed_run() -> Option<(String, f64)> {
    failed_run_of(&read_seen(Path::new(SEEN)))
}
fn failed_run_of(seen: &Map<String, Value>) -> Option<(String, f64)> {
    let failed = seen.get("failed_at")?.as_f64()?;
    let again = seen.get("retry_at").and_then(Value::as_f64);
    let address = seen.get("address")?.as_str()?.to_string();
    Some((address, again.unwrap_or(failed + TRY_AGAIN)))
}
/// How long after the `tries`th run that did not work the next one comes.
fn pause(tries: u32) -> f64 {
    (TRY_AGAIN * 2f64.powi(tries.clamp(1, 8) as i32 - 1)).min(MOST_BETWEEN)
}

/// The home-network addresses this PC has: an RFC 1918 address on a connection that is not
/// Docker's, a VPN's or the loopback (startup.rs decides which), in a network of /16 to
/// /30 it is neither the first nor the last address of.
fn candidates(rows: &Value) -> Vec<Candidate> {
    let mut out = Vec::new();
    for row in rows.as_array().into_iter().flatten() {
        let name = row["ifname"].as_str().unwrap_or("");
        if !startup::home_interface(name) {
            continue;
        }
        for info in row["addr_info"].as_array().into_iter().flatten() {
            if info["family"] != "inet" || info["scope"] != "global" {
                continue;
            }
            let Some(ip) = info["local"]
                .as_str()
                .and_then(|s| s.parse::<Ipv4Addr>().ok())
            else {
                continue;
            };
            let prefix = info["prefixlen"].as_u64().unwrap_or(0) as u32;
            if !ip.is_private() || !(16..=30).contains(&prefix) {
                continue;
            }
            let mask = u32::MAX << (32 - prefix);
            let host = u32::from(ip) & !mask;
            if host == 0 || host == !mask {
                continue;
            }
            out.push(Candidate {
                interface: name.to_string(),
                ip: ip.to_string(),
            });
        }
    }
    out
}

/// The home network among several connections, without asking (a home PC is on its home
/// network): a cable before Wi-Fi, and among equals the one this PC reaches the internet
/// through; else the first Linux lists.
fn chosen<'c>(rows: &'c [Candidate], world: &World) -> &'c Candidate {
    let route = (world.route)();
    rows.iter()
        .min_by_key(|row| {
            (
                (world.wireless)(&row.interface),
                Some(&row.interface) != route.as_ref(),
            )
        })
        .expect("chosen is asked only with a connection")
}

fn due(cfg: &Value, seen: &Map<String, Value>, world: &World) -> Due {
    let unset = |key: &str| matches!(cfg["gateway"][key].as_str(), None | Some("" | "auto"));
    if unset("lan_ip") || unset("lan_cidr") {
        return Due::None;
    }
    let rows = (world.rows)().unwrap_or_else(|_| json!([]));
    if startup::lan(cfg, &rows).is_ok() {
        let saved = cfg["gateway"]["lan_ip"].as_str().unwrap_or("");
        return if !owed(saved, seen) && !behind(saved, world) {
            Due::Same
        } else if seen.get("address").and_then(Value::as_str) == Some(saved) {
            wait_or_move(saved, seen, world)
        } else {
            Due::Wait(saved.to_string())
        };
    }
    let found = candidates(&rows);
    if found.is_empty() {
        return Due::Offline;
    }
    let new = chosen(&found, world).ip.clone();
    if seen.get("address").and_then(Value::as_str) != Some(new.as_str()) {
        return Due::Wait(new);
    }
    wait_or_move(&new, seen, world)
}

/// Setup saves the new address before it moves the gateway to it, so after a run that did
/// not work the saved address is this server's again while the apps have none: that run is
/// still to be tried again.
fn owed(saved: &str, seen: &Map<String, Value>) -> bool {
    failed_run_of(seen).is_some_and(|(address, _)| address == saved)
}

/// The home gateway still serves another address than the saved one, whatever the notes
/// say: they are gone after a restart, and an earlier release kept none.
fn behind(saved: &str, world: &World) -> bool {
    (world.served)().is_some_and(|served| served != saved)
}

/// An address seen before: setup runs for it, after a run that did not work once its
/// pause is over.
fn wait_or_move(new: &str, seen: &Map<String, Value>, world: &World) -> Due {
    match failed_run_of(seen) {
        Some((_, again)) if (world.now)() < again => Due::Wait(new.to_string()),
        _ => Due::Move(new.to_string()),
    }
}

fn read_seen(path: &Path) -> Map<String, Value> {
    match common::json(path, 64_000) {
        Value::Object(mut found) if found.get("format") == Some(&json!(FORMAT)) => {
            found.remove("format");
            found
        }
        _ => Map::new(),
    }
}

fn write_seen(path: &Path, found: Value) {
    let mut value = json!({"format": FORMAT});
    if let (Some(all), Value::Object(found)) = (value.as_object_mut(), found) {
        all.extend(found);
    }
    // Only this job's own note: one that can't be written makes the next look start afresh.
    let _ = common::atomic_json(path, &value);
}

/// The note with more in it: that of a run that did not work is kept until one does.
fn with(seen: &Map<String, Value>, more: Value) -> Value {
    let mut all = seen.clone();
    all.extend(more.as_object().cloned().unwrap_or_default());
    Value::Object(all)
}

/// A look that found no move: the server is offline, at its address or has none to
/// compare. It only notes what it saw; once the network is back after it was seen away,
/// the home gateway is started again if it had given up waiting.
fn nothing_to_move(
    to_do: &Due,
    seen: &Map<String, Value>,
    world: &World,
    out: &mut dyn FnMut(String),
) {
    let was_offline = seen.get("offline") == Some(&json!(true));
    if *to_do == Due::Offline {
        if !was_offline {
            write_seen(world.seen, with(seen, json!({"offline": true})));
            out("Home address: your server has no address on your home network now. NekoServer waits for the network.".into());
        }
        return;
    }
    let started = if *to_do == Due::Same && was_offline {
        (world.gateway_started)(seen.get("refused") == Some(&json!(true)))
    } else {
        Some(false)
    };
    // The note that the network was away is kept until the start went through, so a
    // start systemd refused is tried again at the next look.
    let Some(started) = started else {
        write_seen(
            world.seen,
            with(seen, json!({"offline": true, "refused": true})),
        );
        out("Home address: the home addresses couldn't be started again. NekoServer tries again at the next check.".into());
        return;
    };
    if !seen.is_empty() {
        write_seen(world.seen, json!({}));
    }
    if started {
        out(
            "Home address: the home addresses had stopped while waiting for the network. They are started again."
                .into(),
        );
    }
}

/// Said after a run that did not work, with when the next one comes (`pause`).
const NEXT_TRY: Forms = Forms::new(
    "Home address: setup did not finish for the new address. NekoServer tries again in {count} hour",
    "Home address: setup did not finish for the new address. NekoServer tries again in {count} hours",
);

/// One look. Returns the exit code (0 unless setup was run and did not work).
fn look(cfg: &Value, world: &World, out: &mut dyn FnMut(String)) -> i32 {
    let seen = read_seen(world.seen);
    let saved = cfg["gateway"]["lan_ip"].as_str().unwrap_or("");
    let first = due(cfg, &seen, world);
    if matches!(first, Due::Wait(_) | Due::Move(_)) && (world.setup_running)() {
        return 0; // looked at again once it has ended
    }
    let new = match first {
        Due::Move(new) => new,
        Due::Wait(new) => {
            if seen.get("address").and_then(Value::as_str) == Some(new.as_str()) {
                return 0; // tried not long ago for this address
            }
            write_seen(world.seen, json!({"address": new, "at": (world.now)()}));
            out(if new == saved {
                filled(
                    "Home address: the apps' home addresses don't work at {new} yet. NekoServer checks again in a minute.",
                    &[("new", &Technical(&new))],
                )
            } else {
                filled(
                    "Home address: {old} is no longer your server's address. It has {new} now. NekoServer checks again in a minute.",
                    &[("old", &Technical(saved)), ("new", &Technical(&new))],
                )
            });
            // The second look, a minute later, in this same run: the home addresses are
            // back some minutes sooner than with the next run of the timer.
            (world.sleep)(SECOND_LOOK);
            match due(cfg, &read_seen(world.seen), world) {
                Due::Move(new) => new,
                Due::Wait(_) => return 0,
                _ => {
                    write_seen(world.seen, json!({}));
                    return 0;
                }
            }
        }
        quiet => {
            nothing_to_move(&quiet, &seen, world, out);
            return 0;
        }
    };
    out(if new == saved {
        filled(
            "Home address: setup runs again now, so that the apps' home addresses work at {new}.",
            &[("new", &Technical(&new))],
        )
    } else {
        filled(
            "Home address: your server's address changed from {old} to {new}. Setup runs again now, so that the apps use the new one.",
            &[("old", &Technical(saved)), ("new", &Technical(&new))],
        )
    });
    match (world.follow)(&new) {
        0 => {
            write_seen(world.seen, json!({}));
            0
        }
        BUSY => 0, // the next look tries again, without another minute's wait
        _ => {
            let now = (world.now)();
            let earlier = failed_run_of(&seen).filter(|(address, _)| *address == new);
            let tries = earlier.map_or(1, |_| seen["tries"].as_u64().unwrap_or(1) as u32 + 1);
            let wait = pause(tries);
            write_seen(
                world.seen,
                json!({"address": new, "at": now, "failed_at": now, "tries": tries, "retry_at": now + wait}),
            );
            out(counted((wait / 3600.0) as u64, &NEXT_TRY, &[]));
            1
        }
    }
}

/// The home gateway started again when it is switched on and failed: after a start with
/// the router off for long it gives up (six tries), and nothing started it again when the
/// network came back with the same address. Called once, and only after this job itself
/// saw the server without a home-network address since the PC started: a gateway that
/// fails for another reason (its port taken, a NAS held back) is left to what stopped
/// it, not started every five minutes. Some(true) when it was started here, Some(false)
/// when it was left alone, None when systemd refused the start.
fn gateway_started(
    systemctl: &dyn Fn(&[&str]) -> (i32, String),
    refused_before: bool,
) -> Option<bool> {
    // Only one that failed: a gateway stopped on purpose (a NAS away, a drive under
    // repair, setup's own stop) is "inactive", and is never started from here. After a
    // start systemd refused, it is "inactive" too (reset-failed cleared its failure), and
    // is tried again.
    let enabled = systemctl(&["is-enabled", GATEWAY]).1 == "enabled";
    let active = systemctl(&["is-active", GATEWAY]).1;
    if !enabled || !(active == "failed" || refused_before && active == "inactive") {
        return Some(false);
    }
    systemctl(&["reset-failed", GATEWAY]);
    (systemctl(&["start", "--no-block", GATEWAY]).0 == 0).then_some(true)
}

/// systemctl's exit code and what it prints when asked this (-1 and '' when it could not
/// be asked).
fn systemctl(argv: &[&str]) -> (i32, String) {
    let mut all = vec!["systemctl"];
    all.extend_from_slice(argv);
    let (code, out) = common::probe(&all, 30);
    (code, out.trim().to_string())
}

/// The connection the default route uses (`ip -j route show default`), or None.
fn default_route() -> Option<String> {
    let (code, text) = common::command(&["ip", "-j", "route", "show", "default"], 10).ok()?;
    let routes: Value = serde_json::from_str(&text).ok().filter(|_| code == 0)?;
    routes
        .as_array()?
        .iter()
        .find_map(|r| r["dev"].as_str().map(str::to_string))
}

/// This PC's connections and their addresses (`ip -j address show up`); the start check
/// (startup.rs) reads them too.
pub(crate) fn interfaces() -> Result<Value> {
    let (code, text) = common::command(&["ip", "-j", "address", "show", "up"], 10)?;
    if code != 0 {
        return Err(Error::new(
            "NekoServer couldn't read your server's network addresses",
        ));
    }
    Ok(serde_json::from_str(&text)?)
}

/// Setup run again for `new` by the release's own home_address.py (beside the settings
/// file kept with the release), with its output in this job's log. Its exit code.
fn follow(settings: &Path, new: &str) -> i32 {
    let script = settings
        .parent()
        .map(|folder| folder.join("home_address.py"))
        .unwrap_or_else(|| PathBuf::from("home_address.py"));
    let status = Command::new("/usr/bin/python3")
        .arg("-Es")
        .arg(&script)
        .args(["move", "--to", new, "--config"])
        .arg(settings)
        .status();
    match status {
        Ok(done) => done.code().unwrap_or(1),
        Err(e) => {
            println!(
                "{}",
                filled(
                    "Home address: setup couldn't be started: {error}.",
                    &[("error", &common::not_started(e, "python3"))],
                )
            );
            1
        }
    }
}

/// `home-address --config <the settings kept with the release>`: one look.
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let settings = a.path("config")?;
    let cfg = common::settings_json(&settings, "NekoServer", 2_000_000)?;
    let world = World {
        rows: &interfaces,
        wireless: &|name| {
            Path::new("/sys/class/net")
                .join(name)
                .join("wireless")
                .is_dir()
        },
        route: &default_route,
        now: &common::now,
        sleep: &std::thread::sleep,
        gateway_started: &|refused| gateway_started(&systemctl, refused),
        follow: &|new| follow(&settings, new),
        served: &served,
        setup_running: &common::setup_running,
        seen: Path::new(SEEN),
    };
    match look(&cfg, &world, &mut |line| println!("{line}")) {
        0 => Ok(()),
        _ => Err(Error::new(
            "Setup did not finish for the new home address. The line above says when NekoServer tries again",
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::{Cell, RefCell};

    const SAVED: &str = "192.168.1.35";

    fn saved() -> Value {
        json!({"data_mount": "/srv/x", "gateway": {"lan_ip": SAVED, "lan_cidr": "192.168.1.0/24"}})
    }
    /// `ip -j address show up` with these connections: (name, address/prefix).
    fn rows(list: &[(&str, &str)]) -> Value {
        Value::Array(
            list.iter()
                .map(|(name, at)| {
                    let (ip, prefix) = at.split_once('/').unwrap();
                    json!({"ifname": name, "addr_info": [
                        {"family": "inet", "scope": "global", "local": ip, "prefixlen": prefix.parse::<u64>().unwrap()}]})
                })
                .collect(),
        )
    }

    /// A stand-in for the PC: its connections can change between the two looks.
    struct Pc {
        rows: RefCell<Value>,
        /// The connections after the minute between the two looks, if they change then.
        meanwhile: RefCell<Option<Value>>,
        now: Cell<f64>,
        slept: RefCell<Vec<Duration>>,
        gateway_down: Cell<bool>,
        /// systemd refuses to start the gateway.
        refuse: Cell<bool>,
        started: Cell<u32>,
        follows: RefCell<Vec<String>>,
        answer: Cell<i32>,
        seen: PathBuf,
        /// The settings kept with the release.
        saved: RefCell<Value>,
        /// The address the home gateway serves.
        served: RefCell<Option<String>>,
        setup: Cell<bool>,
    }
    impl Pc {
        fn new(name: &str) -> (Pc, PathBuf) {
            let dir =
                crate::testkit::temp_dir().join(format!("neko-home-{name}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).unwrap();
            let pc = Pc {
                rows: RefCell::new(rows(&[("wlan0", "192.168.31.11/24")])),
                meanwhile: RefCell::new(None),
                now: Cell::new(1000.0),
                slept: RefCell::new(Vec::new()),
                gateway_down: Cell::new(false),
                refuse: Cell::new(false),
                started: Cell::new(0),
                follows: RefCell::new(Vec::new()),
                answer: Cell::new(0),
                seen: dir.join("seen.json"),
                saved: RefCell::new(saved()),
                served: RefCell::new(None),
                setup: Cell::new(false),
            };
            (pc, dir)
        }
        fn look(&self) -> (i32, Vec<String>) {
            let mut said = Vec::new();
            let rows = || Ok(self.rows.borrow().clone());
            let sleep = |d| {
                self.slept.borrow_mut().push(d);
                if let Some(next) = self.meanwhile.borrow_mut().take() {
                    *self.rows.borrow_mut() = next;
                }
            };
            let started = |_| {
                let down = self.gateway_down.get();
                if down && self.refuse.get() {
                    return None;
                }
                if down {
                    self.started.set(self.started.get() + 1);
                    self.gateway_down.set(false);
                }
                Some(down)
            };
            let follow = |new: &str| {
                self.follows.borrow_mut().push(new.to_string());
                self.answer.get()
            };
            let world = World {
                rows: &rows,
                wireless: &|name| name.starts_with("wl"),
                route: &|| None,
                now: &|| self.now.get(),
                sleep: &sleep,
                gateway_started: &started,
                follow: &follow,
                served: &|| self.served.borrow().clone(),
                setup_running: &|| self.setup.get(),
                seen: &self.seen,
            };
            let code = look(&self.saved.borrow(), &world, &mut |line| said.push(line));
            (code, said)
        }
        fn here(&self) {
            *self.rows.borrow_mut() = rows(&[("enp3s0", "192.168.1.35/24")]);
        }
    }

    #[test]
    fn nothing_is_moved_while_the_saved_address_is_this_servers() {
        let (pc, dir) = Pc::new("same");
        pc.here();
        assert_eq!(pc.look(), (0, vec![]));
        assert!(pc.follows.borrow().is_empty());
        // Docker's bridges and a VPN never count as the home network.
        *pc.rows.borrow_mut() = rows(&[
            ("docker0", "172.17.0.1/16"),
            ("tailscale0", "100.64.0.2/10"),
        ]);
        let (_, said) = pc.look();
        assert!(
            said[0].contains("no address on your home network now"),
            "{said:?}"
        );
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn no_address_chosen_is_left_alone() {
        let (pc, dir) = Pc::new("none");
        let seen = Map::new();
        let rows = || Ok(json!([]));
        let world = World {
            rows: &rows,
            wireless: &|_| false,
            route: &|| None,
            now: &|| 0.0,
            sleep: &|_| {},
            gateway_started: &|_| Some(false),
            follow: &|_| 0,
            served: &|| None,
            setup_running: &|| false,
            seen: &pc.seen,
        };
        for cfg in [
            json!({"gateway": {}}),
            json!({"gateway": {"lan_ip": "auto", "lan_cidr": "auto"}}),
        ] {
            assert_eq!(due(&cfg, &seen, &world), Due::None);
        }
        // A cable out, the router off: the saved address is kept, the gateway waits.
        assert_eq!(due(&saved(), &seen, &world), Due::Offline);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn the_cable_comes_before_wifi_and_the_default_route_among_equals() {
        let found = candidates(&rows(&[
            ("wlan0", "192.168.31.11/24"),
            ("enp3s0", "192.168.31.12/24"),
            ("enp4s0", "192.168.31.13/24"),
            ("eth9", "8.8.8.8/24"),
            ("eth8", "192.168.31.0/24"),
        ]));
        assert_eq!(
            found.len(),
            3,
            "a public address and a network's own address are not"
        );
        let route = || Some("enp4s0".to_string());
        let rows = || Ok(json!([]));
        let w = World {
            rows: &rows,
            wireless: &|name| name.starts_with("wl"),
            route: &route,
            now: &|| 0.0,
            sleep: &|_| {},
            gateway_started: &|_| Some(false),
            follow: &|_| 0,
            served: &|| None,
            setup_running: &|| false,
            seen: Path::new("/nonexistent"),
        };
        assert_eq!(chosen(&found, &w).ip, "192.168.31.13");
        let none = || None;
        let w = World { route: &none, ..w };
        assert_eq!(chosen(&found, &w).ip, "192.168.31.12");
    }

    #[test]
    fn a_new_address_still_there_a_minute_later_runs_setup_again() {
        let (pc, dir) = Pc::new("move");
        let (code, said) = pc.look();
        assert_eq!(code, 0);
        assert_eq!(*pc.slept.borrow(), [SECOND_LOOK]);
        assert_eq!(*pc.follows.borrow(), ["192.168.31.11"]);
        assert!(said[0].contains("It has 192.168.31.11 now"), "{said:?}");
        assert!(
            said[1].contains("changed from 192.168.1.35 to 192.168.31.11"),
            "{said:?}"
        );
        assert!(read_seen(&pc.seen).is_empty());
        // Setup wrote the new address: the next look finds it this server's (here the
        // saved one comes back, as setup would have saved the new one), and does nothing.
        pc.here();
        assert_eq!(pc.look(), (0, vec![]));
        assert_eq!(pc.follows.borrow().len(), 1);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn an_address_on_its_way_in_or_out_is_not_followed() {
        let (pc, dir) = Pc::new("passing");
        // Another address a minute later: looked at anew by the next run, nothing moved now.
        *pc.meanwhile.borrow_mut() = Some(rows(&[("wlan0", "192.168.31.99/24")]));
        pc.look();
        assert!(pc.follows.borrow().is_empty());
        assert_eq!(read_seen(&pc.seen)["address"], "192.168.31.11");
        // The saved address back within the minute (the router had been slow): forgotten.
        std::fs::remove_file(&pc.seen).unwrap();
        *pc.rows.borrow_mut() = rows(&[("wlan0", "192.168.31.11/24")]);
        *pc.meanwhile.borrow_mut() = Some(rows(&[("enp3s0", "192.168.1.35/24")]));
        pc.look();
        assert!(pc.follows.borrow().is_empty());
        assert!(read_seen(&pc.seen).is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn setup_that_does_not_finish_is_tried_again_an_hour_later() {
        let (pc, dir) = Pc::new("failed");
        pc.answer.set(1);
        assert_eq!(pc.look().0, 1);
        assert_eq!(read_seen(&pc.seen)["failed_at"], 1000.0);
        pc.now.set(1000.0 + 600.0);
        assert_eq!(pc.look().0, 0);
        assert_eq!(pc.follows.borrow().len(), 1);
        pc.now.set(1000.0 + TRY_AGAIN);
        pc.look();
        assert_eq!(pc.follows.borrow().len(), 2);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_run_that_saved_the_address_and_then_failed_is_tried_again_too() {
        // Setup saves the new address before it moves the gateway: the address then looks
        // like this server's own, while the apps still have none.
        let (pc, dir) = Pc::new("saved-then-failed");
        pc.answer.set(1);
        pc.look();
        *pc.saved.borrow_mut() = json!({"data_mount": "/srv/x",
            "gateway": {"lan_ip": "192.168.31.11", "lan_cidr": "192.168.31.0/24"}});
        pc.now.set(1000.0 + 600.0);
        assert_eq!(pc.look(), (0, vec![]));
        assert_eq!(read_seen(&pc.seen)["failed_at"], 1000.0);
        pc.now.set(1000.0 + TRY_AGAIN);
        pc.answer.set(0);
        let (code, said) = pc.look();
        assert_eq!((code, pc.follows.borrow().len()), (0, 2));
        assert!(said[0].contains("setup runs again now"), "{said:?}");
        // It worked: nothing is owed any more.
        assert_eq!(pc.look(), (0, vec![]));
        assert_eq!(pc.follows.borrow().len(), 2);
        let _ = std::fs::remove_dir_all(dir);
    }

    /// The new address saved, as setup saves it before it moves the gateway.
    fn moved_settings(pc: &Pc) {
        *pc.saved.borrow_mut() = json!({"data_mount": "/srv/x",
            "gateway": {"lan_ip": "192.168.31.11", "lan_cidr": "192.168.31.0/24"}});
    }

    /// As seen on a slow PC: setup failed at 09:59 with the new address saved and the
    /// gateway left at the old one, and the promised try an hour later never came.
    #[test]
    fn the_promised_tries_come_with_longer_pauses_until_one_works() {
        let (pc, dir) = Pc::new("promised");
        *pc.served.borrow_mut() = Some(SAVED.into());
        pc.answer.set(1);
        let (_, said) = pc.look();
        assert!(said.last().unwrap().ends_with("in 1 hour"), "{said:?}");
        moved_settings(&pc);
        let mut at = 1000.0;
        for (hours, tries) in [(1.0, 2), (2.0, 3), (4.0, 4), (4.0, 5)] {
            // The looks every five minutes in between do nothing and keep the note.
            pc.now.set(at + hours * 3600.0 - 1.0);
            assert_eq!(pc.look(), (0, vec![]));
            // Nor does the router being off for a moment.
            let there = pc.rows.replace(json!([]));
            pc.look();
            pc.rows.replace(there);
            assert_eq!(pc.look(), (0, vec![]));
            at += hours * 3600.0;
            pc.now.set(at);
            assert_eq!(pc.look().0, 1);
            assert_eq!(pc.follows.borrow().len(), tries);
        }
        pc.now.set(at + 4.0 * 3600.0);
        pc.answer.set(0);
        *pc.served.borrow_mut() = Some("192.168.31.11".into());
        assert_eq!(pc.look().0, 0);
        assert_eq!(pc.look(), (0, vec![]));
        assert!(read_seen(&pc.seen).is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    /// No note at all (the server restarted, or an earlier release lost it): what the
    /// gateway serves tells, and the first look repairs it.
    #[test]
    fn a_gateway_left_at_the_old_address_is_repaired_at_the_first_look() {
        let (pc, dir) = Pc::new("left-behind");
        moved_settings(&pc);
        *pc.served.borrow_mut() = Some(SAVED.into());
        // Not while setup itself is at work on it.
        pc.setup.set(true);
        assert_eq!(pc.look(), (0, vec![]));
        assert!(pc.follows.borrow().is_empty());
        pc.setup.set(false);
        let (code, said) = pc.look();
        assert_eq!(code, 0);
        assert_eq!(*pc.follows.borrow(), ["192.168.31.11"]);
        assert!(
            said[0].contains("don't work at 192.168.31.11 yet"),
            "{said:?}"
        );
        // A gateway that is off, or serves the right address, is left alone.
        for fine in [None, Some("192.168.31.11".to_string())] {
            *pc.served.borrow_mut() = fine;
            assert_eq!(pc.look(), (0, vec![]));
        }
        assert_eq!(pc.follows.borrow().len(), 1);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn what_the_gateway_serves_is_read_from_its_own_settings() {
        let (_, dir) = Pc::new("served");
        let (settings, on) = (dir.join("lan.json"), dir.join("on"));
        // As gateway_tools.py lan_model writes it.
        std::fs::write(
            &settings,
            r#"{"apps": {"http": {"servers": {"portal": {"listen": ["192.168.1.35:8442"]}}}}}"#,
        )
        .unwrap();
        assert_eq!(served_by(&settings, &on), None, "switched off");
        std::os::unix::fs::symlink("/nowhere", &on).unwrap();
        assert_eq!(served_by(&settings, &on).as_deref(), Some("192.168.1.35"));
        assert_eq!(served_by(&dir.join("none"), &on), None);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn an_upgrade_or_a_drive_move_at_work_is_waited_out() {
        let (pc, dir) = Pc::new("busy");
        pc.answer.set(BUSY);
        assert_eq!(pc.look().0, 0);
        // The next run of the timer moves it, without another minute's wait for an
        // address seen before.
        pc.answer.set(0);
        pc.slept.borrow_mut().clear();
        pc.look();
        assert_eq!(pc.follows.borrow().len(), 2);
        assert!(pc.slept.borrow().is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_network_that_is_away_is_waited_for_and_the_gateway_started_once_it_is_back() {
        let (pc, dir) = Pc::new("away");
        pc.here();
        pc.gateway_down.set(true);
        // Not after a look that never saw the network away: a gateway that fails for
        // another reason, or was stopped on purpose, is not started every five minutes.
        assert_eq!(pc.look(), (0, vec![]));
        *pc.rows.borrow_mut() = json!([]);
        let (_, said) = pc.look();
        assert!(said[0].contains("no address on your home network now"));
        assert_eq!(
            read_seen(&pc.seen),
            json!({"offline": true}).as_object().unwrap().clone()
        );
        assert_eq!(
            pc.look(),
            (0, vec![]),
            "said once while the network is away"
        );
        pc.here();
        let (_, said) = pc.look();
        assert!(said[0].contains("started again"), "{said:?}");
        assert_eq!(pc.started.get(), 1);
        pc.gateway_down.set(true);
        assert_eq!(
            pc.look(),
            (0, vec![]),
            "once: the next look leaves it alone"
        );
        assert!(pc.follows.borrow().is_empty() && pc.slept.borrow().is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    /// A start systemd refused keeps the note that the network was away, so the next
    /// look tries again instead of saying the gateway started.
    #[test]
    fn a_refused_start_of_the_gateway_is_tried_again() {
        let (pc, dir) = Pc::new("refused");
        write_seen(&pc.seen, json!({"offline": true}));
        pc.here();
        pc.gateway_down.set(true);
        pc.refuse.set(true);
        let (_, said) = pc.look();
        assert!(said[0].contains("couldn't be started again"), "{said:?}");
        assert_eq!(read_seen(&pc.seen)["refused"], true);
        pc.refuse.set(false);
        let (_, said) = pc.look();
        assert!(said[0].contains("started again"), "{said:?}");
        assert!(read_seen(&pc.seen).is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn only_a_gateway_that_failed_is_started_again() {
        let answers = RefCell::new((String::new(), String::new()));
        let ran = RefCell::new(Vec::new());
        let refusing = RefCell::new(false);
        let systemctl = |argv: &[&str]| {
            ran.borrow_mut().push(argv[0].to_string());
            let (enabled, active) = answers.borrow().clone();
            match argv[0] {
                "is-enabled" => (0, enabled),
                "is-active" => (0, active),
                "start" => (i32::from(*refusing.borrow()), String::new()),
                _ => (0, String::new()),
            }
        };
        *answers.borrow_mut() = ("enabled".into(), "failed".into());
        assert_eq!(gateway_started(&systemctl, false), Some(true));
        assert_eq!(
            *ran.borrow(),
            ["is-enabled", "is-active", "reset-failed", "start"]
        );
        // A refused start is said, and the gateway it left "inactive" is tried again.
        *refusing.borrow_mut() = true;
        assert_eq!(gateway_started(&systemctl, false), None);
        *answers.borrow_mut() = ("enabled".into(), "inactive".into());
        *refusing.borrow_mut() = false;
        assert_eq!(gateway_started(&systemctl, true), Some(true));
        for (enabled, active) in [
            ("enabled", "active"),
            ("enabled", "activating"),
            ("enabled", "inactive"),
            ("enabled", "deactivating"),
            ("disabled", "failed"),
            ("", ""),
        ] {
            *answers.borrow_mut() = (enabled.into(), active.into());
            ran.borrow_mut().clear();
            assert_eq!(
                gateway_started(&systemctl, false),
                Some(false),
                "{enabled} {active}"
            );
            assert!(!ran.borrow().contains(&"start".to_string()));
        }
    }
}
