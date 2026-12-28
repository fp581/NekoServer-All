//! Other programs that control a Mac's fans (mbpfan, macfanctld; shared.json
//! "fan_programs").
//!
//! Two programs must never set one fan. While one of these runs, NekoServer leaves the
//! Mac's fans alone. When a person lets NekoServer control a fan instead, it stops the
//! program and keeps it from starting, through systemd, and first writes down how the
//! program was; once NekoServer sets none of the Mac's fans any more, it is put back
//! exactly like that (the uninstaller does the same, uninstaller.py).
use crate::{
    common::{self, Result},
    fans::OtherProgram,
    media_folders::Runner,
};
use serde_json::{json, Value};
use std::{collections::BTreeMap, fs, path::PathBuf, sync::LazyLock};

const FORMAT: &str = "neko-fan-programs-v1";

/// A program that sets the fans of a Mac.
#[derive(Debug, PartialEq)]
pub struct Program {
    pub name: &'static str,
    pub unit: &'static str,
    /// It switches the fan to manual when it starts, and can set it only then.
    needs_manual: bool,
}
static PROGRAMS: LazyLock<Vec<Program>> = LazyLock::new(|| {
    common::SHARED["fan_programs"]["programs"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|p| Program {
            name: p["name"].as_str().unwrap_or(""),
            unit: p["unit"].as_str().unwrap_or(""),
            needs_manual: p["needs_manual"] == true,
        })
        .collect()
});
/// The record's file name, in the control service's settings folder.
fn record_name() -> &'static str {
    common::SHARED["fan_programs"]["record"]
        .as_str()
        .unwrap_or("")
}

/// How systemd has a program now.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Seen {
    program: &'static Program,
    installed: bool,
    active: bool,
    at_start: bool,
    /// Switching it on or off is a plain enable or disable, which can be undone exactly.
    /// (Not so for a unit made from an old start script, a static or a masked one.)
    can_stop: bool,
}
impl Seen {
    fn on(&self) -> bool {
        self.active || self.at_start
    }
    /// From its block of `systemctl show`.
    fn from(program: &'static Program, block: &str) -> Self {
        let field = |name: &str| {
            block
                .lines()
                .find_map(|l| l.strip_prefix(name)?.strip_prefix('='))
                .unwrap_or("")
        };
        let file = field("UnitFileState");
        Seen {
            program,
            installed: field("LoadState") == "loaded",
            active: matches!(
                field("ActiveState"),
                "active" | "activating" | "reloading" | "deactivating"
            ),
            at_start: file == "enabled",
            can_stop: matches!(file, "enabled" | "disabled"),
        }
    }
}
/// How a program was before NekoServer switched it off.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
struct Before {
    enabled: bool,
    active: bool,
}

/// Why NekoServer could not take the Mac's fans from a program.
#[derive(Debug, PartialEq)]
pub enum Refused {
    /// systemd gave no answer.
    NoAnswer,
    /// Not a unit NekoServer can switch off and on again exactly.
    CannotStop(&'static Program),
    /// It is still on after it was asked to stop; it was put back as it was.
    KeptRunning(&'static Program),
    /// How it was could not be written down, so it was not touched.
    NotSaved,
}

pub struct FanPrograms {
    record: PathBuf,
    run: Runner,
    /// The last answer; None before the first one.
    seen: Option<Vec<Seen>>,
}
impl FanPrograms {
    pub fn new(config: &std::path::Path, run: Runner) -> Self {
        FanPrograms {
            record: config.join(record_name()),
            run,
            seen: None,
        }
    }
    /// Ask systemd how the programs are. Without an answer, what was known stays.
    pub fn look(&mut self) -> bool {
        let mut args = vec![
            "systemctl",
            "show",
            "--property=LoadState,ActiveState,UnitFileState",
        ];
        args.extend(PROGRAMS.iter().map(|p| p.unit));
        let (code, said) = (self.run)(&args);
        let blocks: Vec<&str> = said.trim().split("\n\n").collect();
        let answered = code == 0 && blocks.len() == PROGRAMS.len();
        if answered {
            self.seen = Some(
                PROGRAMS
                    .iter()
                    .zip(blocks)
                    .map(|(program, block)| Seen::from(program, block))
                    .collect(),
            );
        }
        answered
    }
    fn seen(&self) -> impl Iterator<Item = &Seen> {
        self.seen.iter().flatten()
    }
    /// The program the page names: the one that runs, or else one that starts with the
    /// server.
    fn shown(&self) -> Option<&Seen> {
        self.seen()
            .find(|s| s.active)
            .or_else(|| self.seen().find(|s| s.at_start))
    }
    /// What fan control must know.
    pub fn verdict(&self) -> OtherProgram {
        match self.shown() {
            _ if self.seen.is_none() => OtherProgram::Unknown,
            Some(s) if s.active => OtherProgram::Running {
                needs_manual: s.program.needs_manual,
            },
            _ => OtherProgram::NotRunning,
        }
    }
    /// What the page must know: the program's name and unit, and whether it runs
    /// ("active"), starts with the server ("at_start"), or could not be put back yet
    /// ("returning"). `wanted`: NekoServer sets a Mac's fan.
    pub fn view(&self, wanted: bool) -> Value {
        if let Some(s) = self.shown() {
            let state = if s.active { "active" } else { "at_start" };
            return json!({"name": s.program.name, "unit": s.program.unit, "state": state,
                "can_stop": s.can_stop});
        }
        let held = self.held();
        PROGRAMS
            .iter()
            .find(|p| !wanted && held.contains_key(p.unit))
            .map_or(Value::Null, |p| {
                json!({"name": p.name, "unit": p.unit, "state": "returning", "can_stop": false})
            })
    }
    /// The programs NekoServer switched off, by unit, as they were before.
    fn held(&self) -> BTreeMap<&'static str, Before> {
        let saved = common::json(&self.record, 64_000);
        if saved["format"] != FORMAT {
            return BTreeMap::new();
        }
        PROGRAMS
            .iter()
            .filter_map(|p| {
                let was = saved["programs"][p.unit].as_object()?;
                let on = |key: &str| was.get(key).and_then(Value::as_bool).unwrap_or(false);
                Some((
                    p.unit,
                    Before {
                        enabled: on("enabled"),
                        active: on("active"),
                    },
                ))
            })
            .collect()
    }
    pub fn holds_any(&self) -> bool {
        !self.held().is_empty()
    }
    fn save(&self, held: &BTreeMap<&'static str, Before>) -> Result<()> {
        if held.is_empty() {
            return match fs::remove_file(&self.record) {
                Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e.into()),
                _ => Ok(()),
            };
        }
        let programs: serde_json::Map<String, Value> = held
            .iter()
            .map(|(unit, was)| {
                let was = json!({"enabled": was.enabled, "active": was.active});
                (unit.to_string(), was)
            })
            .collect();
        common::atomic_json(
            &self.record,
            &json!({"format": FORMAT, "programs": programs}),
        )
    }
    /// Stop every program that is on and keep it from starting. How each one was is on
    /// disk first; when one stays on, every one is put back.
    pub fn stop(&mut self) -> std::result::Result<(), Refused> {
        if !self.look() {
            return Err(Refused::NoAnswer);
        }
        let on: Vec<Seen> = self.seen().filter(|s| s.on()).copied().collect();
        if let Some(s) = on.iter().find(|s| !s.can_stop) {
            return Err(Refused::CannotStop(s.program));
        }
        let mut held = self.held();
        for s in &on {
            // Started again by someone since NekoServer stopped it: how it was then counts too.
            let was = held.entry(s.program.unit).or_default();
            was.enabled |= s.at_start;
            was.active |= s.active;
        }
        self.save(&held).map_err(|_| Refused::NotSaved)?;
        for s in &on {
            (self.run)(&["systemctl", "disable", "--now", s.program.unit]);
        }
        let answered = self.look();
        let still_on = self.seen().find(|s| s.on()).map(|s| s.program);
        match still_on {
            None if answered => Ok(()),
            stays => {
                self.give_back();
                Err(stays.map_or(Refused::NoAnswer, Refused::KeptRunning))
            }
        }
    }
    /// Put every program NekoServer switched off back as it was. False when one isn't
    /// yet: it stays written down, to be tried again.
    pub fn give_back(&mut self) -> bool {
        let held = self.held();
        for (unit, was) in &held {
            if was.enabled {
                (self.run)(&["systemctl", "enable", unit]);
            }
            if was.active {
                (self.run)(&["systemctl", "start", unit]);
            }
        }
        if !self.look() {
            return false;
        }
        let back = |unit: &str, was: &Before| {
            self.seen().any(|s| {
                let as_before = (s.at_start || !was.enabled) && (s.active || !was.active);
                s.program.unit == unit && (as_before || !s.installed)
            })
        };
        let left: BTreeMap<_, _> = held
            .into_iter()
            .filter(|(unit, was)| !back(unit, was))
            .collect();
        self.save(&left).is_ok() && left.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        control::{
            answer, pin_record, restore, watch_programs, Fans, Gate, Lighting, Options, Service,
        },
        fans::{discover, tests::Board, Controller},
        mac_fan::tests::{Linux, Mac, BOTH},
        openrgb,
    };
    use std::{
        path::Path,
        sync::{Arc, Mutex, MutexGuard},
        time::{Duration, Instant},
    };

    const MBPFAN: &str = "mbpfan.service";
    const MACFANCTLD: &str = "macfanctld.service";

    /// A stand-in systemd that knows the two programs.
    #[derive(Default)]
    struct Systemd {
        /// (LoadState, ActiveState, UnitFileState) by unit; not there: not installed.
        units: BTreeMap<String, (String, String, String)>,
        asked: Vec<String>,
        /// Every question, those that change nothing included.
        questions: usize,
        silent: bool,
        wont_stop: bool,
        wont_start: bool,
    }
    impl Systemd {
        fn has(&mut self, unit: &str, active: &str, file: &str) {
            let state = ("loaded".into(), active.into(), file.into());
            self.units.insert(unit.into(), state);
        }
        fn state(&self, unit: &str) -> (&str, &str) {
            let u = &self.units[unit];
            (&u.1, &u.2)
        }
        fn run(&mut self, args: &[&str]) -> (i32, String) {
            assert_eq!(args[0], "systemctl");
            self.questions += 1;
            if self.silent {
                return (-1, String::new());
            }
            if args[1] == "show" {
                let blocks: Vec<String> = args[3..].iter().map(|u| self.block(u)).collect();
                return (0, blocks.join("\n"));
            }
            self.asked.push(args[1..].join(" "));
            let Some(unit) = self.units.get_mut(*args.last().unwrap()) else {
                return (1, String::new());
            };
            match args[1] {
                "disable" => {
                    assert_eq!(args[2], "--now");
                    unit.2 = "disabled".into();
                    if !self.wont_stop {
                        unit.1 = "inactive".into();
                    }
                }
                "enable" => unit.2 = "enabled".into(),
                "start" if !self.wont_start => unit.1 = "active".into(),
                "start" => return (1, String::new()),
                other => panic!("systemctl {other}"),
            }
            (0, String::new())
        }
        fn block(&self, unit: &str) -> String {
            let none = ("not-found".into(), "inactive".into(), String::new());
            let (load, active, file) = self.units.get(unit).unwrap_or(&none);
            format!("LoadState={load}\nActiveState={active}\nUnitFileState={file}\n")
        }
    }

    /// The control service of a stand-in Mac, with a stand-in systemd.
    struct Server {
        mac: Mac,
        systemd: Arc<Mutex<Systemd>>,
        service: Arc<Service>,
        token: String,
    }
    impl Server {
        fn new(name: &str, linux: Linux, fans: usize, set: impl Fn(&mut Systemd)) -> Self {
            let mac = Mac::new(name, linux, fans);
            let mut systemd = Systemd::default();
            set(&mut systemd);
            let systemd = Arc::new(Mutex::new(systemd));
            let service = start(&mac, &systemd, true);
            let token = unlock(&service);
            Server {
                mac,
                systemd,
                service,
                token,
            }
        }
        fn systemd(&self) -> MutexGuard<'_, Systemd> {
            self.systemd.lock().unwrap()
        }
        /// The service ends without any clean-up of its own, and starts again.
        fn restart(&mut self, fans_on: bool) {
            self.service = start(&self.mac, &self.systemd, fans_on);
            self.token = unlock(&self.service);
        }
        fn step(&self) {
            self.service.fans().controller.step();
        }
        fn ask(&self, op: &str, setting: Value) -> Value {
            let output = self.mac.output(1);
            answer(
                &self.service,
                &json!({"op": op, "local": true, "token": self.token, "output": output,
                    "setting": setting}),
            )
        }
        fn take(&self) -> Value {
            self.ask("fan_take_over", fixed(50))
        }
        fn fans(&self) -> Value {
            answer(&self.service, &json!({"op": "status"}))["fans"].clone()
        }
        fn mode(&self) -> Value {
            self.fans()["state"][self.mac.output(1)]["mode"].clone()
        }
        fn record(&self) -> PathBuf {
            self.mac.root.join("config").join(record_name())
        }
    }
    fn fixed(percent: u32) -> Value {
        json!({"mode": "fixed", "fixed": percent})
    }
    fn start(mac: &Mac, systemd: &Arc<Mutex<Systemd>>, fans_on: bool) -> Arc<Service> {
        start_at(&mac.root, systemd, fans_on)
    }
    /// The control service of the computer whose stand-in /sys is in `root`.
    fn start_at(root: &Path, systemd: &Arc<Mutex<Systemd>>, fans_on: bool) -> Arc<Service> {
        let (config, run_dir) = (root.join("config"), root.join("run"));
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let systemd = systemd.clone();
        let settings = if fans_on {
            crate::control::load_settings(&config)
        } else {
            BTreeMap::new()
        };
        let service = Service::with(
            Fans::new(
                Controller::new(discover(&root.join("hwmon")), settings),
                config.clone(),
                run_dir,
            ),
            Lighting::new(json!({}), openrgb::tests::nowhere(), config.clone()),
            Gate::new(Some(pin_record("2468", "salt"))),
            false,
            Options {
                fans: fans_on,
                programs: FanPrograms::new(
                    &config,
                    Arc::new(move |a| systemd.lock().unwrap().run(a)),
                ),
                ..Options::default()
            },
        );
        service.look_after_programs();
        service.fans().controller.step();
        service
    }
    fn unlock(service: &Arc<Service>) -> String {
        answer(
            service,
            &json!({"op": "unlock", "pin": "2468", "local": true}),
        )["token"]
            .as_str()
            .unwrap()
            .to_string()
    }

    /// Every file in `folder` gets an old date, so that any write shows, also of the same value.
    fn age(folder: &Path) {
        for file in fs::read_dir(folder).unwrap().flatten() {
            if file.file_type().unwrap().is_file() {
                let file = fs::File::options().write(true).open(file.path()).unwrap();
                file.set_modified(std::time::UNIX_EPOCH).unwrap();
            }
        }
    }
    fn written(folder: &Path) -> Vec<String> {
        fs::read_dir(folder)
            .unwrap()
            .flatten()
            .filter(|f| f.file_type().unwrap().is_file())
            .filter(|f| f.metadata().unwrap().modified().unwrap() != std::time::UNIX_EPOCH)
            .map(|f| f.file_name().to_string_lossy().into_owned())
            .collect()
    }

    /// The first start of a release that can set a Mac's fan (an upgrade, fan control on in
    /// setup): nobody has chosen anything for the fan, so not one of its files is written,
    /// however hot it gets, and no other program is stopped or disabled. Asking without the
    /// PIN changes nothing either.
    #[test]
    fn a_fan_nobody_has_chosen_a_setting_for_is_never_touched() {
        let programs: [(&str, &str); 3] =
            [("", ""), ("active", "enabled"), ("inactive", "enabled")];
        for linux in BOTH {
            for (active, file) in programs {
                let mac = Mac::new("untouched", linux, 2);
                let mut systemd = Systemd::default();
                if !active.is_empty() {
                    systemd.has(MBPFAN, active, file);
                    mac.set(&mac.switch(1), "1"); // as mbpfan leaves it while it runs
                }
                let systemd = Arc::new(Mutex::new(systemd));
                // The settings an earlier release kept: none for a Mac's fan.
                fs::create_dir_all(mac.root.join("config")).unwrap();
                let kept =
                    json!({"format": "neko-fans-v1", "outputs": {}, "groups": {}, "fan_names": {}});
                common::atomic_json(&mac.root.join("config/fans.json"), &kept).unwrap();
                age(&mac.files());

                let service = start(&mac, &systemd, true);
                for celsius in [45, 80, 106, 45] {
                    mac.heat(celsius);
                    service.look_after_programs();
                    service.fans().controller.step();
                }
                let output = mac.output(1);
                for op in ["fan_take_over", "detect"] {
                    let request =
                        json!({"op": op, "local": true, "output": output, "setting": fixed(50)});
                    assert_eq!(answer(&service, &request)["ok"], false, "{op}");
                }
                service.fans().controller.release_all();

                let case = format!("{linux:?}, mbpfan {active} {file}");
                assert_eq!(written(&mac.files()), [""; 0], "{case}");
                assert!(systemd.lock().unwrap().asked.is_empty(), "{case}");
                assert!(
                    !mac.root.join("config").join(record_name()).exists(),
                    "{case}"
                );
            }
        }
    }

    /// A computer that is not a Mac: the watching thread never starts, systemd is asked
    /// nothing, no record is written, and a newly seen output is not touched.
    #[test]
    fn on_a_computer_that_is_not_a_mac_nothing_of_this_runs() {
        let board = Board::new("not-a-mac");
        let systemd = Arc::new(Mutex::new(Systemd::default()));
        let chip = board.hwmon().join("hwmon1");
        age(&chip);
        let service = start_at(&board.0, &systemd, true);
        let mac = service.fans().controller.inventory.has_mac_fan();
        assert!(!mac && !watch_programs(&service, false, mac));
        assert_eq!(systemd.lock().unwrap().questions, 0);
        service.fans().controller.step();
        assert_eq!(written(&chip), [""; 0]);
        let output = service.fans().controller.inventory.outputs[0].id.clone();
        let set = |mode: Value| {
            let request = json!({"op": "fan", "local": true, "output": output, "setting": mode});
            assert_eq!(answer(&service, &request)["ok"], true);
        };
        set(fixed(60));
        set(json!({"mode": "auto"}));
        assert_eq!(systemd.lock().unwrap().questions, 0);
        assert!(!board.0.join("config").join(record_name()).exists());
    }

    /// The whole way: mbpfan has the fan, the person lets NekoServer have it, and gives it
    /// back.
    #[test]
    fn a_fan_goes_from_mbpfan_to_nekoserver_and_back() {
        for linux in BOTH {
            let s = Server::new("there-and-back", linux, 1, |d| {
                d.has(MBPFAN, "active", "enabled")
            });
            s.mac.set(&s.mac.switch(1), "1");
            s.step();
            assert_eq!(s.mode(), "program");
            assert_eq!(
                s.fans()["program"],
                json!({"name": "mbpfan", "unit": MBPFAN, "state": "active", "can_stop": true})
            );
            // An ordinary save never stops it.
            let refused = s.ask("fan", fixed(50));
            assert_eq!(refused["error"], "E42");
            assert!(refused["message"].as_str().unwrap().contains("mbpfan"));
            assert!(s.systemd().asked.is_empty());

            assert_eq!(s.take()["ok"], true);
            assert_eq!(s.systemd().asked, [format!("disable --now {MBPFAN}")]);
            assert_eq!(s.mac.fan(1), ("1".into(), "4100".into()));
            assert_eq!(s.mode(), "controlled");
            assert_eq!(s.fans()["program"], Value::Null);
            let held = common::json(&s.record(), 1000);
            assert_eq!(
                held["programs"][MBPFAN],
                json!({"enabled": true, "active": true})
            );
            // Now it is an ordinary fan.
            assert_eq!(s.ask("fan", fixed(0))["ok"], true);

            assert_eq!(s.ask("fan", json!({"mode": "auto"}))["ok"], true);
            assert_eq!(s.mac.fan(1).0, s.mac.automatic());
            assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));
            assert!(!s.record().exists());
        }
    }

    /// Each program comes back exactly as it was.
    #[test]
    fn a_program_is_put_back_as_it_was() {
        for (active, file) in [
            ("active", "enabled"),
            ("active", "disabled"),
            ("inactive", "enabled"),
        ] {
            let s = Server::new("as-it-was", Linux::From73, 1, |d| {
                d.has(MBPFAN, active, file)
            });
            assert_eq!(s.take()["ok"], true, "{active} {file}");
            assert_eq!(s.systemd().state(MBPFAN), ("inactive", "disabled"));
            s.ask("fan", json!({"mode": "auto"}));
            assert_eq!(s.systemd().state(MBPFAN), (active, file));
        }
    }

    /// Not installed, or installed and off: an ordinary fan, and systemd is asked nothing.
    #[test]
    fn a_program_that_is_off_is_not_in_the_way() {
        for installed in [false, true] {
            let s = Server::new("off", Linux::From73, 1, |d| {
                if installed {
                    d.has(MBPFAN, "inactive", "disabled");
                }
            });
            assert_eq!(s.mode(), "auto");
            assert_eq!(s.fans()["program"], Value::Null);
            assert_eq!(s.ask("fan", fixed(50))["ok"], true);
            assert_eq!(s.mode(), "controlled");
            s.ask("fan", json!({"mode": "auto"}));
            assert!(s.systemd().asked.is_empty());
        }
    }

    /// Enabled but stopped: the Mac controls the fan now, and the program would at the
    /// next start, so it is asked about first.
    #[test]
    fn a_program_that_starts_with_the_server_is_asked_about() {
        let s = Server::new("at-start", Linux::From73, 1, |d| {
            d.has(MBPFAN, "inactive", "enabled")
        });
        assert_eq!(s.mode(), "auto");
        assert_eq!(s.fans()["program"]["state"], "at_start");
        assert_eq!(s.ask("fan", fixed(50))["error"], "E42");
        assert_eq!(s.take()["ok"], true);
        assert_eq!(s.mode(), "controlled");
    }

    #[test]
    fn a_take_over_that_fails_puts_everything_back() {
        // It won't stop.
        let on = |d: &mut Systemd| d.has(MBPFAN, "active", "enabled");
        let s = Server::new("wont-stop", Linux::From73, 1, on);
        s.systemd().wont_stop = true;
        let said = s.take();
        assert!(
            said["message"].as_str().unwrap().contains("didn't stop"),
            "{said}"
        );
        assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));
        assert!(!s.record().exists());
        assert_eq!(s.mac.fan(1).1, "2100", "never set");

        // The fan doesn't take the speed.
        let s = Server::new("fan-refuses", Linux::From73, 1, on);
        let target = s.mac.files().join(s.mac.target(1));
        fs::remove_file(&target).unwrap();
        fs::create_dir(&target).unwrap();
        let said = s.take();
        let words = said["message"].as_str().unwrap();
        assert!(words.contains("so mbpfan controls it again"), "{said}");
        assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));
        assert_eq!(s.mac.get(&s.mac.switch(1)), s.mac.automatic());
        assert_eq!(s.fans()["settings"], json!({}), "no setting is kept");

        // The setting itself is no good: nothing is stopped at all.
        let s = Server::new("bad-setting", Linux::From73, 1, on);
        for bad in [fixed(140), json!({"mode": "auto"}), Value::Null] {
            assert_eq!(s.ask("fan_take_over", bad)["error"], "E42");
        }
        assert!(s.systemd().asked.is_empty());
    }

    /// A program that is not a plain unit can't be put back exactly: the person is told
    /// what to run instead.
    #[test]
    fn a_program_that_cant_be_undone_is_never_stopped() {
        for file in ["generated", "static", "enabled-runtime"] {
            let s = Server::new("generated", Linux::UpTo72, 1, |d| {
                d.has(MACFANCTLD, "active", file)
            });
            assert_eq!(s.fans()["program"]["can_stop"], false);
            let said = s.take();
            let words = said["message"].as_str().unwrap();
            let command = format!("sudo systemctl disable --now {MACFANCTLD}");
            assert!(words.contains(&command), "{said}");
            assert_eq!(
                s.ask("fan", fixed(50)),
                said,
                "an ordinary save says the same"
            );
            assert!(s.systemd().asked.is_empty());
            assert!(!s.record().exists());
        }
    }

    #[test]
    fn without_an_answer_from_systemd_the_fan_stays_with_the_mac() {
        let s = Server::new("silent", Linux::From73, 1, |d| d.silent = true);
        s.ask("fan", fixed(50));
        assert_eq!(s.mac.fan(1).0, s.mac.automatic());
        let output = s.mac.output(1);
        assert_eq!(s.fans()["state"][&output]["why"], "checking");
        assert!(s.take()["message"]
            .as_str()
            .unwrap()
            .contains("couldn't check"));
        s.systemd().silent = false;
        s.service.look_after_programs();
        s.step();
        assert_eq!(s.mode(), "controlled");
        // An answer that fails later changes nothing: what was known stays.
        s.systemd().silent = true;
        s.service.look_after_programs();
        s.step();
        assert_eq!(s.mode(), "controlled");
    }

    /// Someone starts mbpfan again: NekoServer stops setting the fan and says so.
    #[test]
    fn a_program_started_again_by_someone_gets_the_fan() {
        let s = Server::new("again", Linux::From73, 1, |d| {
            d.has(MBPFAN, "active", "enabled")
        });
        s.take();
        s.systemd().has(MBPFAN, "active", "disabled");
        s.service.look_after_programs();
        s.step();
        assert_eq!(s.mac.fan(1).0, "2");
        let output = s.mac.output(1);
        assert_eq!(s.fans()["state"][&output]["why"], "program_waits");
        assert_eq!(s.fans()["program"]["state"], "active");
        // Taken over again, and given back: as it was before the first time.
        assert_eq!(s.take()["ok"], true);
        s.ask("fan", json!({"mode": "auto"}));
        assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));
    }

    /// A program that won't start again stays written down, and is tried again.
    #[test]
    fn a_program_that_wont_start_again_is_tried_again() {
        let s = Server::new("wont-start", Linux::From73, 1, |d| {
            d.has(MBPFAN, "active", "disabled")
        });
        s.take();
        s.systemd().wont_start = true;
        s.ask("fan", json!({"mode": "auto"}));
        assert_eq!(s.fans()["program"]["state"], "returning");
        assert!(s.record().exists());
        s.systemd().wont_start = false;
        s.service.look_after_programs();
        assert_eq!(s.systemd().state(MBPFAN), ("active", "disabled"));
        assert!(!s.record().exists());
        // One that was removed meanwhile is forgotten.
        let s = Server::new("gone", Linux::From73, 1, |d| {
            d.has(MBPFAN, "active", "enabled")
        });
        s.take();
        s.systemd().units.clear();
        s.ask("fan", json!({"mode": "auto"}));
        assert!(!s.record().exists());
    }

    /// With two fans, mbpfan comes back only when NekoServer sets neither.
    #[test]
    fn the_program_comes_back_after_the_last_fan() {
        let s = Server::new("two-fans", Linux::From73, 2, |d| {
            d.has(MBPFAN, "active", "enabled")
        });
        s.take();
        let second = |mode: Value| {
            answer(
                &s.service,
                &json!({"op": "fan", "local": true, "output": s.mac.output(2), "setting": mode}),
            )
        };
        assert_eq!(second(fixed(20))["ok"], true);
        s.ask("fan", json!({"mode": "auto"}));
        assert_eq!(s.systemd().state(MBPFAN), ("inactive", "disabled"));
        second(json!({"mode": "auto"}));
        assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));
    }

    /// The service starts again: the fan is NekoServer's as before, or with fan control
    /// switched off in setup, or after a crash before the setting was saved, mbpfan's.
    #[test]
    fn a_restart_goes_on_where_it_was() {
        let on = |d: &mut Systemd| d.has(MBPFAN, "active", "enabled");
        let mut s = Server::new("restart", Linux::From73, 1, on);
        s.take();
        s.mac.set(&s.mac.switch(1), "2"); // ExecStopPost gave it back
        s.restart(true);
        // From the settings on the computer alone: no page asked for it.
        assert_eq!(s.mac.fan(1), ("1".into(), "4100".into()));
        assert_eq!(s.mode(), "controlled");
        assert_eq!(s.systemd().state(MBPFAN), ("inactive", "disabled"));
        s.mac.set(&s.mac.switch(1), "2");
        s.restart(false);
        assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));

        let mut s = Server::new("cut-off", Linux::From73, 1, on);
        s.take();
        fs::remove_file(s.mac.root.join("config/fans.json")).unwrap();
        s.mac.set(&s.mac.switch(1), "2");
        s.restart(true);
        assert_eq!(s.systemd().state(MBPFAN), ("active", "enabled"));
        assert!(!s.record().exists());
    }

    /// Stopping another program needs the PIN, on the server itself too.
    #[test]
    fn a_take_over_needs_the_pin_on_the_server_too() {
        let s = Server::new("pin", Linux::From73, 1, |d| {
            d.has(MBPFAN, "active", "enabled")
        });
        let request = json!({"op": "fan_take_over", "local": true, "output": s.mac.output(1),
            "setting": fixed(50)});
        assert_eq!(answer(&s.service, &request)["error"], "E43");
        assert!(s.systemd().asked.is_empty());
    }

    #[test]
    fn a_mac_has_nothing_to_detect() {
        let s = Server::new("detect", Linux::From73, 1, |_| {});
        let said = s.ask("detect", Value::Null);
        assert!(
            said["message"].as_str().unwrap().contains("no fan output"),
            "{said}"
        );
    }

    /// Set in the process that KILLED_TEST starts: the folder of its stand-in /sys.
    const KILLED_FOLDER: &str = "NEKO_TEST_KILLED_SERVICE";
    const KILLED_TEST: &str = "fan_programs::tests::a_killed_service_leaves_no_fan_slow";

    /// Drive every output under `root` slowly, as the service does, until killed.
    fn drive_until_killed(root: &Path) -> ! {
        let inventory = discover(&root.join("hwmon"));
        let settings = inventory.outputs.iter().map(|o| {
            let id = o.id.clone();
            (id, crate::fans::setting_for(&[&o.id], &fixed(20)).unwrap())
        });
        let mut c = Controller::new(inventory.clone(), settings.collect())
            .with_journal(root.join("originals.json"));
        c.other_program = OtherProgram::NotRunning;
        loop {
            c.step();
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    /// The control service is killed outright (SIGKILL, or the kernel when memory runs out)
    /// with a fan at a low speed. None of its own code runs then; systemd runs
    /// `control --restore` (ExecStopPost), which needs nothing but the record on disk. A
    /// real process is killed here, for a motherboard's fan and a Mac's.
    #[test]
    fn a_killed_service_leaves_no_fan_slow() {
        if let Some(root) = std::env::var_os(KILLED_FOLDER) {
            drive_until_killed(Path::new(&root));
        }
        for linux in BOTH {
            let mac = Mac::new("killed", linux, 1);
            let board = Board::new(&format!("killed-{linux:?}"));
            let chip = board.hwmon().join("hwmon1");
            std::os::unix::fs::symlink(chip, mac.hwmon().join("hwmon1")).unwrap();
            let mut service = std::process::Command::new(crate::testkit::this_test_program())
                .args(["--exact", KILLED_TEST])
                .env(KILLED_FOLDER, &mac.root)
                .stdout(std::process::Stdio::null())
                .spawn()
                .unwrap();
            let slow = || mac.fan(1) == ("1".into(), "2840".into()) && board.get("pwm2") == "51";
            let began = Instant::now();
            while !slow() && began.elapsed() < Duration::from_secs(30) {
                std::thread::sleep(Duration::from_millis(10));
            }
            service.kill().unwrap(); // SIGKILL
            service.wait().unwrap();
            assert!(slow(), "left at its low speed by the kill");
            let saved = common::json(&mac.root.join("originals.json"), 10_000);
            let (restored, left) = restore(&mac.hwmon(), &saved);
            assert_eq!((restored, left.len()), (3, 0));
            assert_eq!(mac.fan(1).0, mac.automatic());
            assert_eq!(board.get("pwm1_enable"), "5");
            assert_eq!(board.get("pwm2_enable"), "5");
        }
    }
}
