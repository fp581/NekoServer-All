//! The fans of an Intel Mac, which Linux's applesmc driver shows.
//!
//! The Mac's own controller (the SMC) runs each fan until it is switched to manual; then
//! it runs at a target in RPM. The driver has had two interfaces for the same two values
//! (read in drivers/hwmon/applesmc.c, 2026-12-27):
//!
//! | Linux            | switch (manual / automatic) | target       | the files are in         |
//! | up to 7.2        | fanN_manual (1 / 0)         | fanN_output  | the applesmc device      |
//! | 7.3 and later    | pwmN_enable (1 / 2)         | fanN_target  | its hwmon folder         |
//!
//! fanN_min and fanN_max are the lowest and highest speed the Mac gives for the fan.
//! fanN_safe is not on every Mac (reading it then fails), and is not used.
use crate::fans::{number, read, Channel, Drive, Output};
use std::path::PathBuf;

/// The driver's name for its chip.
pub const CHIP: &str = "applesmc";
/// The SMC keeps a speed in 14 bits, so nothing from this value up is a speed.
const RPM_LIMIT: f64 = 16_384.0;

/// The files that set one fan, and the range it is set in.
#[derive(Clone, Debug, PartialEq)]
pub struct MacFan {
    /// The file that switches between manual (1) and `automatic`.
    pub switch: String,
    pub automatic: &'static str,
    /// The file that takes the speed wanted, in RPM.
    pub target: String,
    pub min: f64,
    pub max: f64,
    /// The speed sensor of the same fan.
    pub fan_id: String,
}
impl MacFan {
    /// 0–100 % of the fan's own range, in whole RPM.
    pub fn rpm_at(&self, percent: f64) -> String {
        let share = percent.clamp(0.0, 100.0) / 100.0;
        let rpm = self.min + (self.max - self.min) * share;
        (rpm.round() as u32).to_string()
    }
    /// A target in RPM as a percentage of the range; None when it is no speed.
    pub fn percent_of(&self, rpm: f64) -> Option<f64> {
        let share = (rpm - self.min) / (self.max - self.min);
        (0.0..RPM_LIMIT)
            .contains(&rpm)
            .then(|| (share.clamp(0.0, 1.0) * 100.0).round())
    }
}
/// Whether an output's id is that of a Mac's fan ("applesmc@…").
pub fn is_mac_fan(id: &str) -> bool {
    id.strip_prefix(CHIP)
        .is_some_and(|rest| rest.starts_with('@'))
}
/// Where a chip's files are: its own folder, or for a Mac before Linux 7.3 the device the
/// folder belongs to (the folder then has no name and no files of its own).
pub fn chip_folder(dir: PathBuf) -> PathBuf {
    let device = dir.join("device");
    if !dir.join("name").exists() && read(&device.join("name")) == CHIP {
        device
    } else {
        dir
    }
}
/// The output that sets a Mac's fan, and whether its range can be read. None when the
/// driver has no way to set it.
///
/// Its id ends in "pwmN" with either interface, so a setting outlives the kernel upgrade
/// from one to the other.
pub fn output(fan: &Channel) -> Option<(Output, bool)> {
    let n = fan.file.strip_prefix("fan")?;
    let interfaces = [
        (format!("pwm{n}_enable"), "2", format!("fan{n}_target")),
        (format!("fan{n}_manual"), "0", format!("fan{n}_output")),
    ];
    let (switch, automatic, target) = interfaces.into_iter().find(|(switch, _, target)| {
        fan.dir.join(switch).exists() && fan.dir.join(target).exists()
    })?;
    let limit = |name: &str| number(&fan.dir.join(format!("fan{n}_{name}"))).unwrap_or(0.0);
    let (min, max) = (limit("min"), limit("max"));
    let output = Output {
        channel: Channel {
            id: format!("{}@{}/pwm{n}", fan.chip, fan.device.display()),
            ..fan.clone()
        },
        drive: Drive::Rpm(MacFan {
            switch,
            automatic,
            target,
            min,
            max,
            fan_id: fan.id.clone(),
        }),
    };
    Some((output, min >= 1.0 && min < max && max < RPM_LIMIT))
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use crate::fans::{
        detect, discover, inventory_json, originals_from, originals_json, originals_valid,
        restore_in, setting_for, tests::Board, Controller, OtherProgram,
    };
    use serde_json::{json, Value};
    use std::{collections::BTreeMap, fs, os::unix::fs::symlink, path::Path};

    /// Which of the driver's two interfaces a stand-in Mac has.
    #[derive(Clone, Copy, Debug, PartialEq)]
    pub enum Linux {
        UpTo72,
        From73,
    }
    pub const BOTH: [Linux; 2] = [Linux::UpTo72, Linux::From73];

    /// A stand-in /sys of an Intel Mac (as read on a MacBookPro8,1 with Linux 7.3.11): the
    /// SMC with `fans` fans of 2000-6200 RPM under the Mac's control, whose "safe" speed
    /// can't be read, and the processor's own sensor.
    pub struct Mac {
        pub root: PathBuf,
        linux: Linux,
    }
    impl Mac {
        pub fn new(name: &str, linux: Linux, fans: usize) -> Self {
            let id = format!("neko-mac-{name}-{linux:?}-{}", std::process::id());
            let root = crate::testkit::temp_dir().join(id);
            let _ = fs::remove_dir_all(&root);
            let mac = Mac { root, linux };
            let device = mac.root.join("devices/applesmc.768");
            let class = mac.root.join("hwmon");
            fs::create_dir_all(class.join("hwmon0")).unwrap();
            fs::create_dir_all(&device).unwrap();
            fs::write(class.join("hwmon0/name"), "coretemp\n").unwrap();
            fs::write(class.join("hwmon0/temp1_input"), "45000\n").unwrap();
            fs::write(device.join("name"), "applesmc\n").unwrap();
            let own = device.join("hwmon/hwmon3");
            fs::create_dir_all(&own).unwrap();
            symlink(&device, own.join("device")).unwrap();
            symlink(&own, class.join("hwmon3")).unwrap();
            if linux == Linux::From73 {
                fs::remove_file(device.join("name")).unwrap();
                fs::write(own.join("name"), "applesmc\n").unwrap();
            }
            for n in 1..=fans {
                mac.set(&format!("fan{n}_label"), "Exhaust  \n");
                mac.set(&format!("fan{n}_input"), "2100\n");
                mac.set(&format!("fan{n}_min"), "2000\n");
                mac.set(&format!("fan{n}_max"), "6200\n");
                fs::create_dir(mac.files().join(format!("fan{n}_safe"))).unwrap();
                mac.set(&mac.switch(n), mac.automatic());
                mac.set(&mac.target(n), "2100");
            }
            mac
        }
        pub fn hwmon(&self) -> PathBuf {
            self.root.join("hwmon")
        }
        pub fn files(&self) -> PathBuf {
            let device = self.root.join("devices/applesmc.768");
            match self.linux {
                Linux::UpTo72 => device,
                Linux::From73 => device.join("hwmon/hwmon3"),
            }
        }
        pub fn switch(&self, n: usize) -> String {
            match self.linux {
                Linux::UpTo72 => format!("fan{n}_manual"),
                Linux::From73 => format!("pwm{n}_enable"),
            }
        }
        pub fn target(&self, n: usize) -> String {
            match self.linux {
                Linux::UpTo72 => format!("fan{n}_output"),
                Linux::From73 => format!("fan{n}_target"),
            }
        }
        pub fn automatic(&self) -> &'static str {
            match self.linux {
                Linux::UpTo72 => "0",
                Linux::From73 => "2",
            }
        }
        pub fn set(&self, file: &str, value: &str) {
            fs::write(self.files().join(file), value).unwrap();
        }
        pub fn get(&self, file: &str) -> String {
            read(&self.files().join(file))
        }
        /// The switch and the target of fan `n`.
        pub fn fan(&self, n: usize) -> (String, String) {
            (self.get(&self.switch(n)), self.get(&self.target(n)))
        }
        pub fn heat(&self, celsius: u32) {
            let input = self.hwmon().join("hwmon0/temp1_input");
            fs::write(input, format!("{celsius}000")).unwrap();
        }
        pub fn output(&self, n: usize) -> String {
            discover(&self.hwmon()).outputs[n - 1].id.clone()
        }
    }
    impl Drop for Mac {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }
    fn setting(id: &str, value: Value) -> crate::fans::Setting {
        setting_for(&[id], &value).unwrap()
    }
    /// A controller of `hwmon` with these settings, and no other program about.
    fn controller(hwmon: &Path, settings: &[(&str, Value)]) -> Controller {
        let settings = settings
            .iter()
            .map(|(id, v)| (id.to_string(), setting(id, v.clone())))
            .collect();
        let mut c = Controller::new(discover(hwmon), settings);
        c.other_program = OtherProgram::NotRunning;
        c
    }
    fn is(switch: &str, target: &str) -> (String, String) {
        (switch.to_string(), target.to_string())
    }

    #[test]
    fn a_macs_fan_is_found_with_either_interface_under_one_id() {
        for linux in BOTH {
            let mac = Mac::new("found", linux, 2);
            let inv = discover(&mac.hwmon());
            assert_eq!(inv.outputs.len(), 2, "{linux:?}");
            assert_eq!(inv.fans.len(), 2, "{linux:?}");
            let id = &inv.outputs[0].id;
            // The same whatever the driver's interface or the hwmon number, and no label.
            assert!(id.starts_with("applesmc@"), "{id}");
            assert!(id.ends_with("/devices/applesmc.768/pwm1"), "{id}");
            assert!(inv.fans[0].id.ends_with("/devices/applesmc.768/fan1"));
            assert_eq!(inv.outputs[0].label, "Exhaust", "trimmed for people");
            let shown = &inventory_json(&inv)["outputs"][0];
            assert_eq!(shown["rpm"], json!({"min": 2000.0, "max": 6200.0}));
            assert_eq!(shown["fan"], json!(inv.fans[0].id));
            assert_eq!(shown["floor"], 0.0);
            assert_eq!(shown["value"], 2.0, "2100 RPM of 2000-6200");
        }
    }

    #[test]
    fn percent_is_the_fans_own_range() {
        for linux in BOTH {
            let mac = Mac::new("range", linux, 1);
            let id = mac.output(1);
            for (percent, rpm) in [(0, "2000"), (50, "4100"), (100, "6200")] {
                let fixed = json!({"mode": "fixed", "fixed": percent});
                let mut c = controller(&mac.hwmon(), &[(&id, fixed)]);
                c.step();
                assert_eq!(mac.fan(1), is("1", rpm), "{linux:?} {percent}%");
                assert_eq!(c.status[&id]["mode"], "controlled");
                assert_eq!(c.status[&id]["percent"], f64::from(percent));
                assert!(c.release_all());
                assert_eq!(mac.fan(1).0, mac.automatic());
            }
        }
    }

    #[test]
    fn a_curve_never_slower_than_and_heat_work_as_for_any_fan() {
        for linux in BOTH {
            let mac = Mac::new("curve", linux, 1);
            let id = mac.output(1);
            let temp = discover(&mac.hwmon()).temps[0].id.clone();
            let curve = json!({"mode": "curve", "sensors": [temp], "min": 10,
                "points": [[40, 0], [80, 100]]});
            let mut c = controller(&mac.hwmon(), &[(&id, curve)]);
            mac.heat(60);
            c.step();
            assert_eq!(mac.fan(1), is("1", "4100"));
            mac.heat(30);
            c.step();
            assert_eq!(mac.fan(1).1, "3890", "slows down 5% a step");
            for _ in 0..20 {
                c.step();
            }
            assert_eq!(mac.fan(1).1, "2420", "never slower than 10%");
            mac.heat(106);
            c.step();
            assert_eq!(mac.fan(1).1, "6200", "full speed at once when too hot");
            fs::remove_file(mac.hwmon().join("hwmon0/temp1_input")).unwrap();
            c.step();
            assert_eq!(mac.fan(1).1, "6200", "and when no temperature can be read");
        }
    }

    /// Only a readable range (numbers, lowest below highest, speeds the SMC can hold)
    /// makes a fan one that can be set; without it the fan is still read.
    #[test]
    fn a_fan_without_a_plausible_range_is_only_read() {
        for linux in BOTH {
            for (min, max) in [
                ("0", "6200"),
                ("6200", "2000"),
                ("2000", "2000"),
                ("2000", "16384"),
                ("-5", "6200"),
                ("text", "6200"),
                ("2000", ""),
                ("inf", "6200"),
            ] {
                let mac = Mac::new("no-range", linux, 1);
                mac.set("fan1_min", min);
                mac.set("fan1_max", max);
                let inv = discover(&mac.hwmon());
                assert!(inv.outputs.is_empty(), "{min}-{max}");
                assert_eq!(inv.fans.len(), 1);
                assert_eq!(mac.fan(1), is(mac.automatic(), "2100"));
            }
            let mac = Mac::new("no-switch", linux, 1);
            fs::remove_file(mac.files().join(mac.switch(1))).unwrap();
            assert!(discover(&mac.hwmon()).outputs.is_empty());
        }
    }

    /// The range is lost while NekoServer has the fan: it goes back to the Mac.
    #[test]
    fn a_fan_that_loses_its_range_goes_back_to_the_mac() {
        for linux in BOTH {
            let mac = Mac::new("lost-range", linux, 1);
            let id = mac.output(1);
            let fixed = json!({"mode": "fixed", "fixed": 0});
            let mut c = controller(&mac.hwmon(), &[(&id, fixed)]);
            c.step();
            assert_eq!(mac.fan(1).0, "1");
            mac.set("fan1_max", "read error");
            let saved = originals_json(&c.originals);
            // `control --restore` can do it too.
            assert!(restore_in(
                &discover(&mac.hwmon()),
                &id,
                &originals_from(&saved)[&id]
            ));
            assert_eq!(mac.fan(1).0, mac.automatic());
            mac.set(&mac.switch(1), "1");
            c.inventory = discover(&mac.hwmon());
            c.step();
            assert_eq!(mac.fan(1).0, mac.automatic());
            assert!(c.originals.is_empty());
        }
    }

    /// A program that was killed leaves the fan in manual: that is never what NekoServer
    /// puts back.
    #[test]
    fn a_macs_fan_always_goes_back_to_automatic() {
        for linux in BOTH {
            let mac = Mac::new("was-manual", linux, 1);
            let id = mac.output(1);
            mac.set(&mac.switch(1), "1");
            let mut c = controller(
                &mac.hwmon(),
                &[(&id, json!({"mode": "fixed", "fixed": 30}))],
            );
            c.step();
            let saved = originals_json(&c.originals);
            assert_eq!(saved, json!({&id: {"enable": mac.automatic()}}));
            assert!(originals_valid(&saved));
            c.release_all();
            assert_eq!(mac.fan(1).0, mac.automatic());
        }
    }

    /// After sleep the Mac is in control again and has forgotten the target: the next step
    /// sets both.
    #[test]
    fn the_setting_is_applied_again_after_sleep() {
        for linux in BOTH {
            let mac = Mac::new("sleep", linux, 1);
            let id = mac.output(1);
            let mut c = controller(
                &mac.hwmon(),
                &[(&id, json!({"mode": "fixed", "fixed": 50}))],
            );
            c.step();
            mac.set(&mac.switch(1), mac.automatic());
            mac.set(&mac.target(1), "2000");
            c.step();
            assert_eq!(mac.fan(1), is("1", "4100"));
            c.release_all();
            assert_eq!(
                mac.fan(1).0,
                mac.automatic(),
                "still known how to give it back"
            );
        }
    }

    #[test]
    fn each_fan_of_a_mac_has_its_own_setting() {
        for linux in BOTH {
            let mac = Mac::new("two", linux, 2);
            mac.set("fan2_min", "1000");
            mac.set("fan2_max", "3000");
            let second = mac.output(2);
            let fixed = json!({"mode": "fixed", "fixed": 50});
            let mut c = controller(&mac.hwmon(), &[(&second, fixed)]);
            c.step();
            assert_eq!(mac.fan(1), is(mac.automatic(), "2100"), "left alone");
            assert_eq!(mac.fan(2), is("1", "2000"));
        }
    }

    /// A fan that refuses NekoServer's control stays with the Mac, and the page says so.
    #[test]
    fn a_fan_that_refuses_stays_with_the_mac() {
        for linux in BOTH {
            let mac = Mac::new("refuses", linux, 1);
            let id = mac.output(1);
            let mut c = controller(
                &mac.hwmon(),
                &[(&id, json!({"mode": "fixed", "fixed": 50}))],
            );
            let target = mac.files().join(mac.target(1));
            fs::remove_file(&target).unwrap();
            fs::create_dir(&target).unwrap();
            c.step();
            assert_eq!(mac.get(&mac.switch(1)), mac.automatic());
            assert_eq!(c.status[&id]["mode"], "auto");
            let note = c.status[&id]["note"].as_str().unwrap();
            assert!(note.contains("the Mac controls it again"), "{note}");
        }
    }

    /// A stopped fan is noticed without Detect fans: which fan it is is known.
    #[test]
    fn a_macs_fan_that_stops_gets_full_speed() {
        let mac = Mac::new("stall", Linux::From73, 1);
        let id = mac.output(1);
        let mut c = controller(&mac.hwmon(), &[(&id, json!({"mode": "fixed", "fixed": 0}))]);
        mac.set("fan1_input", "0");
        for _ in 0..4 {
            c.step();
        }
        assert_eq!(mac.fan(1).1, "6200");
    }

    /// Until it is known that no other program controls the fan, and while one does, it
    /// isn't set; one NekoServer had is given back.
    #[test]
    fn a_fan_another_program_controls_is_left_alone() {
        for linux in BOTH {
            let mac = Mac::new("program", linux, 1);
            let id = mac.output(1);
            let mut c = controller(
                &mac.hwmon(),
                &[(&id, json!({"mode": "fixed", "fixed": 50}))],
            );
            c.other_program = OtherProgram::Unknown;
            c.step();
            assert_eq!(mac.fan(1), is(mac.automatic(), "2100"));
            assert_eq!(c.status[&id]["why"], "checking");
            // mbpfan has it.
            mac.set(&mac.switch(1), "1");
            mac.set(&mac.target(1), "5975");
            c.other_program = OtherProgram::Running { needs_manual: true };
            c.step();
            assert_eq!(mac.fan(1), is("1", "5975"), "untouched");
            assert_eq!(c.status[&id]["mode"], "program");
            // It goes away: NekoServer sets the fan. It comes back: the Mac gets the fan,
            // and mbpfan sets it once it starts again.
            c.other_program = OtherProgram::NotRunning;
            c.step();
            assert_eq!(mac.fan(1), is("1", "4100"));
            c.other_program = OtherProgram::Running { needs_manual: true };
            c.step();
            assert_eq!(mac.fan(1).0, mac.automatic());
            assert_eq!(c.status[&id]["mode"], "auto");
            assert_eq!(c.status[&id]["why"], "program_waits");
            // macfanctld sets the fan's lowest speed instead, with the Mac in control.
            c.other_program = OtherProgram::Running {
                needs_manual: false,
            };
            c.step();
            assert_eq!(c.status[&id]["mode"], "program");
        }
    }

    /// A motherboard chip beside the Mac's (never seen, but nothing forbids it): each is
    /// set in its own way, and Detect fans tests only the motherboard's outputs.
    #[test]
    fn a_motherboard_chip_and_a_mac_keep_their_own_ways() {
        for linux in BOTH {
            let mac = Mac::new("mixed", linux, 1);
            let board = Board::new(&format!("mixed-{linux:?}"));
            symlink(board.hwmon().join("hwmon1"), mac.hwmon().join("hwmon1")).unwrap();
            let inv = discover(&mac.hwmon());
            let ids: Vec<String> = inv.outputs.iter().map(|o| o.id.clone()).collect();
            assert_eq!(ids.len(), 3);
            let fixed = json!({"mode": "fixed", "fixed": 60});
            let all: Vec<(&str, Value)> =
                ids.iter().map(|id| (id.as_str(), fixed.clone())).collect();
            let mut c = controller(&mac.hwmon(), &all);
            c.step();
            assert_eq!(
                (board.get("pwm1"), board.get("pwm1_enable")),
                is("153", "1")
            );
            assert_eq!(mac.fan(1), is("1", "4520"));
            // A group of both keeps the motherboard's floor.
            assert!(setting_for(&ids, &json!({"mode": "auto", "min": 5})).is_err());
            assert!(c.release_all());
            assert_eq!(board.get("pwm1_enable"), "5");
            let mut probe = Controller::new(discover(&mac.hwmon()), BTreeMap::new());
            let found = detect(&mut probe, |_, _| {
                board.spin();
                assert_eq!(mac.fan(1).0, mac.automatic());
                true
            })
            .unwrap();
            assert_eq!(found.len(), 2);
            assert!(found.keys().all(|id| !is_mac_fan(id)));
        }
    }

    #[test]
    fn only_a_macs_own_chip_is_a_mac() {
        assert!(is_mac_fan(
            "applesmc@/sys/devices/platform/applesmc.768/pwm1"
        ));
        assert!(!is_mac_fan("applesmc2@/x/pwm1"));
        assert!(!is_mac_fan("nct6798@/sys/devices/applesmc@/pwm1"));
        // Another chip without a name in its own folder is skipped, as before.
        let mac = Mac::new("other-device", Linux::UpTo72, 1);
        mac.set("name", "it87");
        assert!(discover(&mac.hwmon()).fans.is_empty());
    }
}
