//! Fan control: find every fan output the motherboard (or graphics card) lets Linux
//! drive, and the fans of an Intel Mac (mac_fan.rs), follow temperature curves, and find
//! out which fan each output drives.
//!
//! Safety first, always:
//! - an output is only taken over when its curve or fixed speed is saved; "Automatic"
//!   hands it back to the firmware;
//! - never below MIN_FLOOR %, whatever the curve says (0 % of a Mac's fan is the lowest
//!   speed the Mac itself gives for it, so that is its floor);
//! - full speed when the curve's sensor can't be read, or any sensor nears its
//!   critical temperature, reaches 105 °C, or stays above 95 °C for five minutes;
//! - every output goes back to the firmware when control stops (and, after a crash,
//!   through `control --restore`, which systemd runs whenever the service ends). For
//!   that, the firmware's own setting is written to a journal file *before* an output
//!   is taken over, and removed only after it has been put back.
use crate::{
    mac_fan::{self, MacFan},
    words::{filled, Given},
};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};

pub const MIN_FLOOR: f64 = 20.0;
/// Above this for HOT_FOR, or at EMERGENCY_NOW_C at once, everything goes to full speed.
/// Current processors run at 95 °C (AMD) or 100 °C (Intel) under full load by design and
/// many report no critical limit, so one reading at 95 °C is not an emergency.
const EMERGENCY_C: f64 = 95.0;
const EMERGENCY_NOW_C: f64 = 105.0;
const HOT_FOR: std::time::Duration = std::time::Duration::from_secs(300);
/// What a probe input with nothing connected reads on many boards (nct67xx AUXTIN): no
/// working part of a PC reaches it, so it is never taken for a temperature.
const UNCONNECTED_C: f64 = 127.0;
/// How fast a fan may slow down per control step (speeding up is immediate).
const STEP_DOWN: f64 = 5.0;
/// SATA drive temperatures are never read here (it can keep a hard drive awake).
const SKIPPED_CHIPS: [&str; 1] = ["drivetemp"];

pub(crate) fn read(path: &Path) -> String {
    read_ok(path).unwrap_or_default()
}
/// A reading that worked (None when the file couldn't be read at all).
fn read_ok(path: &Path) -> Option<String> {
    fs::read_to_string(path).ok().map(|s| s.trim().to_string())
}
pub(crate) fn number(path: &Path) -> Option<f64> {
    read(path).parse::<f64>().ok().filter(|v| v.is_finite())
}
fn write(path: &Path, value: &str) -> std::io::Result<()> {
    fs::write(path, value)
}

/// A fan output (pwmN with a pwmN_enable switch), a fan speed sensor or a temperature.
#[derive(Clone, Debug, PartialEq)]
pub struct Channel {
    /// Stable across boots: "<chip>@<device path>/<file>", e.g. "nct6798@/sys/devices/platform/nct6775.656/pwm2".
    pub id: String,
    /// The chip's own folder (resolved, never the reusable /sys/class/hwmon/hwmonN).
    pub dir: PathBuf,
    /// The device the chip belongs to, checked before every change.
    pub device: PathBuf,
    pub file: String,
    pub label: String,
    pub chip: String,
}
impl Channel {
    fn path(&self, suffix: &str) -> PathBuf {
        self.dir.join(format!("{}{suffix}", self.file))
    }
    /// Still the same chip on the same device. Linux reuses hwmon numbers when chips
    /// come and go, so a folder found earlier may now belong to another chip.
    pub fn intact(&self) -> bool {
        read_ok(&self.dir.join("name")).as_deref() == Some(self.chip.as_str())
            && device_of(&self.dir) == self.device
    }
}
fn device_of(dir: &Path) -> PathBuf {
    fs::canonicalize(dir.join("device")).unwrap_or_else(|_| dir.to_path_buf())
}
/// How an output's speed is set.
#[derive(Clone, Debug, PartialEq)]
pub enum Drive {
    /// pwmN takes 0–255 while pwmN_enable is 1.
    Percent,
    /// An Intel Mac's fan: a target in RPM, between the fan's own lowest and highest.
    Rpm(MacFan),
}
/// A fan output: its channel, and how its speed is set.
#[derive(Clone, Debug, PartialEq)]
pub struct Output {
    pub channel: Channel,
    pub drive: Drive,
}
impl std::ops::Deref for Output {
    type Target = Channel;
    fn deref(&self) -> &Channel {
        &self.channel
    }
}
/// The value of an output's switch that lets a program set the speed (every driver's).
const MANUAL: &str = "1";
impl Output {
    fn switch(&self) -> PathBuf {
        match &self.drive {
            Drive::Percent => self.path("_enable"),
            Drive::Rpm(fan) => self.dir.join(&fan.switch),
        }
    }
    fn speed_file(&self) -> PathBuf {
        match &self.drive {
            Drive::Percent => self.path(""),
            Drive::Rpm(fan) => self.dir.join(&fan.target),
        }
    }
    /// A speed in percent as this output's file takes it.
    fn speed_value(&self, percent: f64) -> String {
        match &self.drive {
            Drive::Percent => pwm_value(percent),
            Drive::Rpm(fan) => fan.rpm_at(percent),
        }
    }
    fn set_percent(&self, percent: f64) -> std::io::Result<()> {
        write(&self.speed_file(), &self.speed_value(percent))
    }
    /// Full speed, and it took.
    fn set_full_speed(&self) -> bool {
        self.set_percent(100.0).is_ok() && read(&self.speed_file()) == self.speed_value(100.0)
    }
    /// The output's own setting before NekoServer takes it over; an error when it can't be
    /// read. A Mac's fan always goes back to automatic: "manual" found on one was left by
    /// a program that no longer sets it.
    fn original(&self) -> std::io::Result<Original> {
        let enable = read_ok(&self.switch())
            .filter(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()))
            .ok_or_else(|| std::io::Error::other("Its setting can't be read"))?;
        if let Drive::Rpm(fan) = &self.drive {
            return Ok(Original {
                enable: fan.automatic.to_string(),
                pwm: None,
            });
        }
        let pwm = read_ok(&self.speed_file())
            .filter(|v| v.parse::<u32>().is_ok_and(|n| n <= 255))
            .ok_or_else(|| std::io::Error::other("Its speed can't be read"))?;
        Ok(Original {
            enable,
            pwm: Some(pwm),
        })
    }
    /// Let NekoServer set the speed. A Mac's fan is checked to have taken it: its target
    /// does nothing while the Mac is in control.
    fn take_manual(&self) -> std::io::Result<()> {
        if read(&self.switch()) == MANUAL {
            return Ok(());
        }
        write(&self.switch(), MANUAL)?;
        match &self.drive {
            Drive::Rpm(_) if read(&self.switch()) != MANUAL => {
                Err(std::io::Error::other("The Mac kept control"))
            }
            _ => Ok(()),
        }
    }
    /// The Mac itself controls this fan now.
    fn mac_in_control(&self) -> bool {
        matches!(&self.drive, Drive::Rpm(fan) if read(&self.switch()) == fan.automatic)
    }
    /// Its speed now in percent; None when what Linux gives is no speed.
    fn percent(&self) -> Option<f64> {
        let value = number(&self.speed_file())?;
        match &self.drive {
            // A speed outside 0–255 is not one Linux can give (a chip answering 300 would
            // show as "Now 118%"), so it is left out, as the live readings leave it out.
            Drive::Percent => (0.0..=255.0)
                .contains(&value)
                .then(|| (value * 100.0 / 255.0).round()),
            Drive::Rpm(fan) => fan.percent_of(value),
        }
    }
    /// The fan this output is known to drive without Detect fans.
    fn own_fan(&self) -> Option<&str> {
        match &self.drive {
            Drive::Percent => None,
            Drive::Rpm(fan) => Some(&fan.fan_id),
        }
    }
    /// Whether the fan must turn at `duty` % (a pwm output may stop its fan at 0 %).
    fn turns_at(&self, duty: f64) -> bool {
        duty > 0.0 || matches!(self.drive, Drive::Rpm(_))
    }
    fn words(&self) -> &'static OwnerWords {
        match self.drive {
            Drive::Percent => &BOARD_WORDS,
            Drive::Rpm(_) => &MAC_WORDS,
        }
    }
}
#[derive(Clone, Debug, Default)]
pub struct Inventory {
    pub outputs: Vec<Output>,
    pub fans: Vec<Channel>,
    pub temps: Vec<Channel>,
    /// A Mac's fans whose range can't be read (now): only ever given back, never set.
    pub unranged: Vec<Output>,
}
impl Inventory {
    /// An output that is still where it was found, to give it back.
    fn to_give_back(&self, id: &str) -> Option<&Output> {
        self.outputs
            .iter()
            .chain(&self.unranged)
            .find(|o| o.id == id && o.intact())
    }
    /// The outputs Detect fans tests: those whose fan isn't known already.
    pub fn detectable(&self) -> Vec<Output> {
        self.outputs
            .iter()
            .filter(|o| o.own_fan().is_none())
            .cloned()
            .collect()
    }
    /// The fans Detect fans may find: a Mac's fan is known, and turns as the Mac wants
    /// meanwhile, which could look like the slowdown of another output.
    fn detectable_fans(&self) -> Vec<Channel> {
        let known = |id: &str| self.outputs.iter().any(|o| o.own_fan() == Some(id));
        self.fans
            .iter()
            .filter(|f| !known(&f.id))
            .cloned()
            .collect()
    }
    /// A Mac's fan is here (its programs are looked after, fan_programs.rs).
    pub fn has_mac_fan(&self) -> bool {
        self.outputs.iter().any(|o| o.own_fan().is_some())
    }
}

/// "pwm2" of the file "pwm2", "fan1" of "fan1_input": a chip's file name less `suffix`,
/// when it is `prefix`, a number and `suffix`.
fn numbered(file: &str, prefix: &str, suffix: &str) -> Option<String> {
    file.strip_prefix(prefix)?
        .strip_suffix(suffix)
        .filter(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
        .map(|n| format!("{prefix}{n}"))
}
/// The name the chip gives a channel (60 characters at most), or `default_label`.
fn label_of(dir: &Path, base: &str, default_label: String) -> String {
    let label = read(&dir.join(format!("{base}_label")));
    if label.is_empty() {
        default_label
    } else {
        label.chars().take(60).collect()
    }
}
/// Every controllable output, fan sensor and temperature under `hwmon` (/sys/class/hwmon).
pub fn discover(hwmon: &Path) -> Inventory {
    let mut inv = Inventory::default();
    let mut chips = fs::read_dir(hwmon)
        .map(|r| r.flatten().map(|e| e.path()).collect::<Vec<_>>())
        .unwrap_or_default();
    chips.sort();
    for dir in chips {
        let dir = mac_fan::chip_folder(dir);
        let chip = read(&dir.join("name"));
        if chip.is_empty() || SKIPPED_CHIPS.contains(&chip.as_str()) {
            continue;
        }
        let dir = fs::canonicalize(&dir).unwrap_or(dir);
        let device = device_of(&dir);
        let mut files = fs::read_dir(&dir)
            .map(|r| {
                r.flatten()
                    .filter_map(|e| e.file_name().into_string().ok())
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        files.sort_by_key(|f| (f.len(), f.clone()));
        let mut pwms = vec![];
        for file in files {
            let (list, base, default_label) = if let Some(base) = numbered(&file, "pwm", "") {
                if !dir.join(format!("{base}_enable")).exists() {
                    continue; // no automatic/manual switch: not safely controllable
                }
                let n = base.trim_start_matches("pwm").to_string();
                (&mut pwms, base, format!("Fan output {n}"))
            } else if let Some(base) = numbered(&file, "fan", "_input") {
                let n = base.trim_start_matches("fan").to_string();
                (&mut inv.fans, base, format!("Fan {n}"))
            } else if let Some(base) = numbered(&file, "temp", "_input") {
                let n = base.trim_start_matches("temp").to_string();
                (&mut inv.temps, base, format!("Sensor {n}"))
            } else {
                continue;
            };
            list.push(Channel {
                id: format!("{chip}@{}/{base}", device.display()),
                dir: dir.clone(),
                device: device.clone(),
                file: base.clone(),
                label: label_of(&dir, &base, default_label),
                chip: chip.clone(),
            });
        }
        inv.outputs.extend(pwms.into_iter().map(|channel| Output {
            channel,
            drive: Drive::Percent,
        }));
        if chip == mac_fan::CHIP {
            let own = |f: &&Channel| f.dir == dir;
            for (output, ranged) in inv.fans.iter().filter(own).filter_map(mac_fan::output) {
                if ranged {
                    inv.outputs.push(output);
                } else {
                    inv.unranged.push(output);
                }
            }
        }
    }
    inv
}
/// The lowest speed (%) an output may be set to. 0 % of a Mac's fan is the lowest speed
/// the Mac gives for it, which is safe; a fan on a motherboard could stop.
pub fn floor_of(id: &str) -> f64 {
    if mac_fan::is_mac_fan(id) {
        0.0
    } else {
        MIN_FLOOR
    }
}

/// A speed in percent as the 0–255 value fan outputs take.
fn pwm_value(percent: f64) -> String {
    ((percent.clamp(0.0, 100.0) * 255.0 / 100.0).round() as u32).to_string()
}
/// Speed (%) for a temperature from curve points (temperature °C, speed %): straight
/// lines between points, flat before the first and after the last.
pub fn curve_duty(points: &[(f64, f64)], temp: f64) -> f64 {
    let Some(first) = points.first() else {
        return 100.0;
    };
    if temp <= first.0 {
        return first.1;
    }
    for pair in points.windows(2) {
        let ((t0, d0), (t1, d1)) = (pair[0], pair[1]);
        if temp <= t1 {
            return if t1 > t0 {
                d0 + (d1 - d0) * (temp - t0) / (t1 - t0)
            } else {
                d1
            };
        }
    }
    points.last().unwrap().1
}

/// What the user chose for one output.
#[derive(Clone, Debug, PartialEq)]
pub enum Mode {
    Automatic,
    Fixed(f64),
    /// Follows the hottest of `sensors` (1 to MAX_SENSORS). `hysteresis` (°C): the fan
    /// only slows down once that temperature has fallen this far below the one it last
    /// followed, so a reading that jumps up and down doesn't make the fan jump with it.
    Curve {
        sensors: Vec<String>,
        points: Vec<(f64, f64)>,
        hysteresis: f64,
    },
}
/// How many temperatures one curve can follow (it follows the hottest).
pub const MAX_SENSORS: usize = 4;
/// The most a curve may wait for a temperature to fall before slowing down.
pub const MAX_HYSTERESIS: f64 = 10.0;
#[derive(Clone, Debug, PartialEq)]
pub struct Setting {
    pub mode: Mode,
    pub min: f64,
    pub name: String,
    pub fans: Vec<String>,
}

/// A saved or requested setting, checked: 2–8 points rising in temperature, 0–110 °C,
/// 0–100 %, a minimum of at least MIN_FLOOR %.
#[cfg(test)]
pub fn setting_from(value: &Value) -> Result<Setting, &'static str> {
    setting_for::<&str>(&[], value)
}
/// `setting_from` for these outputs: the minimum is at least each one's floor.
pub fn setting_for<S: AsRef<str>>(outputs: &[S], value: &Value) -> Result<Setting, &'static str> {
    let floor = outputs
        .iter()
        .map(|id| floor_of(id.as_ref()))
        .reduce(f64::max)
        .unwrap_or(MIN_FLOOR);
    let min = value["min"].as_f64().unwrap_or(floor);
    if !(floor..=100.0).contains(&min) {
        return Err(if floor < MIN_FLOOR {
            "The lowest speed must be between 0% and 100%"
        } else {
            "The lowest speed must be between 20% and 100%"
        });
    }
    let mode = match value["mode"].as_str().unwrap_or("auto") {
        "auto" => Mode::Automatic,
        "fixed" => {
            let pct = value["fixed"].as_f64().ok_or("Choose a fixed speed")?;
            if !(0.0..=100.0).contains(&pct) {
                return Err("Choose a speed from 0% to 100%");
            }
            Mode::Fixed(pct)
        }
        "curve" => {
            // The list "sensors", or the single "sensor" that older settings files hold.
            let given: Vec<&Value> = match value["sensors"].as_array() {
                Some(list) => list.iter().collect(),
                None => vec![&value["sensor"]],
            };
            let mut sensors: Vec<String> = Vec::new();
            for s in given {
                let s = s
                    .as_str()
                    .filter(|s| !s.is_empty() && s.len() < 400)
                    .ok_or("Choose the temperature the curve follows")?;
                if !sensors.iter().any(|known| known == s) {
                    sensors.push(s.to_string());
                }
            }
            if sensors.is_empty() {
                return Err("Choose the temperature the curve follows");
            }
            if sensors.len() > MAX_SENSORS {
                return Err("A curve follows at most 4 temperatures");
            }
            let hysteresis = value["hysteresis"].as_f64().unwrap_or(0.0);
            if !(0.0..=MAX_HYSTERESIS).contains(&hysteresis) {
                return Err("\"Slow down only after it cools by\" goes from 0 to 10 °C");
            }
            let points = value["points"]
                .as_array()
                .filter(|p| (2..=8).contains(&p.len()))
                .ok_or("A curve needs 2 to 8 points")?
                .iter()
                .map(|p| Some((p[0].as_f64()?, p[1].as_f64()?)))
                .collect::<Option<Vec<_>>>()
                .ok_or("Each point of the curve needs a temperature and a speed")?;
            if points
                .iter()
                .any(|(t, d)| !(0.0..=110.0).contains(t) || !(0.0..=100.0).contains(d))
                || points.windows(2).any(|w| w[1].0 <= w[0].0)
            {
                return Err(
                    "Each point of the curve needs a higher temperature than the one before (0–110 °C) and a speed of 0–100%",
                );
            }
            Mode::Curve {
                sensors,
                points,
                hysteresis,
            }
        }
        _ => return Err("NekoServer doesn't know this fan mode"),
    };
    let name = value["name"]
        .as_str()
        .unwrap_or("")
        .chars()
        .filter(|c| !c.is_control())
        .take(40)
        .collect();
    let fans = value["fans"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|f| f.as_str().map(str::to_string))
                .take(8)
                .collect()
        })
        .unwrap_or_default();
    Ok(Setting {
        mode,
        min,
        name,
        fans,
    })
}
pub fn setting_json(s: &Setting) -> Value {
    let mut v = json!({"min": s.min, "name": s.name, "fans": s.fans});
    match &s.mode {
        Mode::Automatic => v["mode"] = json!("auto"),
        Mode::Fixed(pct) => {
            v["mode"] = json!("fixed");
            v["fixed"] = json!(pct);
        }
        Mode::Curve {
            sensors,
            points,
            hysteresis,
        } => {
            v["mode"] = json!("curve");
            v["sensors"] = json!(sensors);
            v["hysteresis"] = json!(hysteresis);
            v["points"] = json!(points.iter().map(|(t, d)| [t, d]).collect::<Vec<_>>());
        }
    }
    v
}

/// The firmware's own setting of an output, put back when NekoServer lets go.
#[derive(Clone, Debug, PartialEq)]
pub struct Original {
    pub enable: String,
    /// Its speed of 0–255; None for a Mac's fan, which always goes back to automatic.
    pub pwm: Option<String>,
}
impl Original {
    /// A mode number and a speed of 0–255, as Linux reports them.
    pub fn valid(&self) -> bool {
        (1..=2).contains(&self.enable.len())
            && self.enable.bytes().all(|b| b.is_ascii_digit())
            && self
                .pwm
                .as_ref()
                .is_none_or(|p| p.parse::<u32>().is_ok_and(|n| n <= 255))
    }
}
/// Every entry of a journal is a valid record (a damaged one is kept, not used).
pub fn originals_valid(saved: &Value) -> bool {
    saved.as_object().is_some_and(|m| {
        m.iter().all(|(id, o)| {
            o.as_object().is_some_and(|f| {
                f.get("enable").is_some_and(Value::is_string)
                    && (mac_fan::is_mac_fan(id) || f.get("pwm").is_some_and(Value::is_string))
            })
        })
    }) && originals_from(saved).values().all(Original::valid)
}

/// Follows the saved settings, one step every couple of seconds.
pub struct Controller {
    pub inventory: Inventory,
    pub settings: BTreeMap<String, Setting>,
    /// Outputs NekoServer has taken over, with the firmware setting to restore.
    pub originals: BTreeMap<String, Original>,
    last: BTreeMap<String, f64>,
    pub status: BTreeMap<String, Value>,
    /// Where `originals` is kept for `control --restore` (None only in tests).
    journal: Option<PathBuf>,
    /// An output moved or vanished: look for the outputs again soon.
    pub rediscover: bool,
    /// Outputs whose linked fans stopped while being driven: (steps seen stopped, the
    /// setting full speed was latched for). See `watch_stall`.
    stalls: BTreeMap<String, (u32, Option<Setting>)>,
    /// When each sensor went above EMERGENCY_C (kept by every step), for HOT_FOR.
    pub hot_since: BTreeMap<String, std::time::Instant>,
    /// The temperature each curve last followed (for its hysteresis).
    followed: BTreeMap<String, f64>,
    /// Whether another program controls the Mac's fans (told by fan_programs.rs).
    pub other_program: OtherProgram,
}
/// What is known of the programs that may control a Mac's fans instead of NekoServer.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub enum OtherProgram {
    /// Nobody has looked yet: until then a Mac's fan is not set.
    #[default]
    Unknown,
    NotRunning,
    /// One runs. `needs_manual`: it can only set a fan that is switched to manual.
    Running {
        needs_manual: bool,
    },
}
/// The journal's form: {output id: {"enable": …, "pwm": …}}, without "pwm" for a Mac's fan.
pub fn originals_json(originals: &BTreeMap<String, Original>) -> Value {
    json!(originals
        .iter()
        .map(|(k, o)| {
            let mut record = json!({"enable": o.enable});
            if let Some(pwm) = &o.pwm {
                record["pwm"] = json!(pwm);
            }
            (k.clone(), record)
        })
        .collect::<serde_json::Map<_, _>>())
}
pub fn originals_from(saved: &Value) -> BTreeMap<String, Original> {
    saved
        .as_object()
        .into_iter()
        .flatten()
        .map(|(id, o)| {
            let field = |k: &str| o[k].as_str().unwrap_or("").to_string();
            (
                id.clone(),
                Original {
                    enable: field("enable"),
                    pwm: (!mac_fan::is_mac_fan(id)).then(|| field("pwm")),
                },
            )
        })
        .collect()
}
impl Controller {
    pub fn new(inventory: Inventory, settings: BTreeMap<String, Setting>) -> Self {
        Controller {
            inventory,
            settings,
            originals: BTreeMap::new(),
            last: BTreeMap::new(),
            status: BTreeMap::new(),
            journal: None,
            rediscover: false,
            stalls: BTreeMap::new(),
            hot_since: BTreeMap::new(),
            followed: BTreeMap::new(),
            other_program: OtherProgram::default(),
        }
    }
    pub fn with_journal(mut self, path: PathBuf) -> Self {
        self.journal = Some(path);
        self
    }
    fn save_journal(&self) -> std::io::Result<()> {
        match &self.journal {
            Some(path) => crate::common::atomic_json(path, &originals_json(&self.originals))
                .map_err(|_| std::io::Error::other("journal")),
            None => Ok(()),
        }
    }
    /// A sensor's reading in °C, or None when it can't be read or is not a reading at all:
    /// a probe input with nothing connected reads 127 °C (or -128 °C) on many boards, or
    /// says so in its `_fault` file. No working part of a PC gets that hot.
    pub fn temperature(&self, id: &str) -> Option<f64> {
        reading(self.inventory.temps.iter().find(|t| t.id == id)?)
    }
    /// Any sensor near its own critical limit (less 3 °C) or at 105 °C, or above 95 °C for
    /// five minutes: everything to full speed.
    pub fn emergency(&self) -> Option<String> {
        // Without a single temperature, overheating can't be noticed: full speed.
        if !self
            .inventory
            .temps
            .iter()
            .any(|t| self.temperature(&t.id).is_some())
        {
            return Some("no temperature can be read".to_string());
        }
        self.inventory.temps.iter().find_map(|t| {
            let v = self.temperature(&t.id)?;
            let crit = number(&t.path("_crit"))
                .map(|c| c / 1000.0)
                .filter(|c| *c > 40.0);
            let held = v > EMERGENCY_C
                && self
                    .hot_since
                    .get(&t.id)
                    .is_some_and(|since| since.elapsed() >= HOT_FOR);
            let hot = crit.is_some_and(|c| v >= c - 3.0) || v >= EMERGENCY_NOW_C || held;
            hot.then(|| format!("{} {} at {v:.0} °C", t.chip, t.label))
        })
    }
    /// The temperature a curve follows: the hottest of its sensors, held while it falls
    /// by less than `hysteresis`. None (full speed) when any of them can't be read: the
    /// one that can't may be the hot one.
    fn curve_temperature(&mut self, id: &str, sensors: &[String], hysteresis: f64) -> Option<f64> {
        let mut hottest: Option<f64> = None;
        for s in sensors {
            let t = self.temperature(s)?;
            hottest = Some(hottest.map_or(t, |h| h.max(t)));
        }
        let Some(now) = hottest else {
            self.followed.remove(id);
            return None;
        };
        let followed = match self.followed.get(id) {
            Some(&before) if now < before && before - now < hysteresis => before,
            _ => now,
        };
        self.followed.insert(id.to_string(), followed);
        Some(followed)
    }
    /// Note which sensors are above EMERGENCY_C now, and since when.
    fn track_heat(&mut self) {
        let hot: Vec<String> = self
            .inventory
            .temps
            .iter()
            .filter(|t| self.temperature(&t.id).is_some_and(|v| v > EMERGENCY_C))
            .map(|t| t.id.clone())
            .collect();
        self.hot_since.retain(|id, _| hot.contains(id));
        for id in hot {
            self.hot_since
                .entry(id)
                .or_insert_with(std::time::Instant::now);
        }
    }
    fn take_over(&mut self, out: &Output) -> std::io::Result<()> {
        if !out.intact() {
            self.rediscover = true;
            return Err(std::io::Error::other("The output moved"));
        }
        if !self.originals.contains_key(&out.id) {
            // Only taken over when its own setting is known, so it can be put back.
            self.originals.insert(out.id.clone(), out.original()?);
            // Recorded first: if the journal can't be written, the fan isn't touched.
            if let Err(e) = self.save_journal() {
                self.originals.remove(&out.id);
                return Err(e);
            }
        }
        out.take_manual()
    }
    /// Hand one output back to the firmware. True once it is back (or was never taken).
    /// When the output refuses, its firmware setting stays recorded (in memory and in the
    /// journal) so it is tried again, and the fan is set to full speed meanwhile.
    pub fn release(&mut self, id: &str) -> bool {
        self.hand_back(id) == HandBack::Back
    }
    fn hand_back(&mut self, id: &str) -> HandBack {
        let Some(original) = self.originals.get(id).cloned() else {
            return HandBack::Back;
        };
        let Some(out) = self.inventory.to_give_back(id).cloned() else {
            self.rediscover = true; // moved or gone: found again by the next look
            return HandBack::Unknown;
        };
        if !restore_output(&out, &original) {
            return if out.set_full_speed() {
                HandBack::FullSpeed
            } else {
                HandBack::Unknown
            };
        }
        self.originals.remove(id);
        self.last.remove(id);
        let _ = self.save_journal(); // a stale entry only restores the same setting again
        HandBack::Back
    }
    /// True when every output is back with the firmware.
    pub fn release_all(&mut self) -> bool {
        let mut all = true;
        for id in self.originals.keys().cloned().collect::<Vec<_>>() {
            all &= self.release(&id);
        }
        all
    }
    /// The page's view of an output that should be with the motherboard (or the Mac).
    fn released_state(&mut self, out: &Output, note: Option<&str>) -> Value {
        let words = out.words();
        match self.hand_back(&out.id) {
            HandBack::Back => json!({"mode": "auto", "note": note}),
            HandBack::FullSpeed => {
                json!({"mode": "stuck", "percent": 100.0, "note": words.not_back})
            }
            HandBack::Unknown => json!({"mode": "stuck", "note": words.not_back_unknown}),
        }
    }
    /// The state of a Mac's fan that NekoServer must not set now, because another program
    /// controls it or may: given back to the Mac if NekoServer had it. None when it may.
    /// The page words these by "mode" and "why".
    fn left_alone(&mut self, out: &Output) -> Option<Value> {
        if out.own_fan().is_none() || self.other_program == OtherProgram::NotRunning {
            return None;
        }
        let mut state = self.released_state(out, None);
        if state["mode"] == "auto" {
            match self.other_program {
                OtherProgram::Running { needs_manual } if needs_manual && out.mac_in_control() => {
                    state["why"] = json!("program_waits");
                }
                OtherProgram::Running { .. } => state["mode"] = json!("program"),
                _ => state["why"] = json!("checking"),
            }
        }
        Some(state)
    }
    /// Firmware settings not yet put back (after a crash, or by detection), kept so
    /// this controller keeps trying.
    pub fn adopt_originals(
        &mut self,
        originals: BTreeMap<String, Original>,
    ) -> std::io::Result<()> {
        for (id, o) in originals {
            self.originals.entry(id).or_insert(o);
        }
        self.save_journal()
    }
    /// One control step: every output to its target speed (or back to the firmware).
    pub fn step(&mut self) {
        self.track_heat();
        let emergency = self.emergency();
        // A Mac's fan whose range can't be read (any more) stays with the Mac.
        for out in self.inventory.unranged.clone() {
            self.released_state(&out, None);
        }
        for out in self.inventory.outputs.clone() {
            if let Some(state) = self.left_alone(&out) {
                self.followed.remove(&out.id);
                self.last.remove(&out.id);
                self.status.insert(out.id.clone(), state);
                continue;
            }
            let setting = self.settings.get(&out.id).cloned();
            let target = match setting.as_ref().map(|s| &s.mode) {
                None | Some(Mode::Automatic) => {
                    self.followed.remove(&out.id);
                    let state = self.released_state(&out, None);
                    self.status.insert(out.id.clone(), state);
                    continue;
                }
                Some(Mode::Fixed(pct)) => Ok(*pct),
                Some(Mode::Curve {
                    sensors,
                    points,
                    hysteresis,
                }) => self
                    .curve_temperature(&out.id, sensors, *hysteresis)
                    .map(|t| curve_duty(points, t))
                    .ok_or("NekoServer can't read the temperature this curve follows"),
            };
            let floor = floor_of(&out.id);
            let min = setting.as_ref().map_or(floor, |s| s.min.max(floor));
            let (wanted, why) = match (&emergency, target) {
                (Some(hot), _) => (100.0, Some(format!("Full speed: {hot}"))),
                (None, Err(e)) => (100.0, Some(format!("Full speed: {e}"))),
                (None, Ok(_)) if self.stall_latched(&out.id, setting.as_ref()) => {
                    (100.0, Some(STALLED.to_string()))
                }
                (None, Ok(pct)) => (pct.clamp(min, 100.0), None),
            };
            // Speed up at once; slow down gently so fans don't hunt up and down.
            let previous = self.last.get(&out.id).copied().unwrap_or(wanted);
            let duty = if wanted < previous {
                (previous - STEP_DOWN).max(wanted)
            } else {
                wanted
            };
            let result = self.take_over(&out).and_then(|_| out.set_percent(duty));
            match result {
                Ok(()) => {
                    self.watch_stall(&out, setting.as_ref(), duty);
                    self.last.insert(out.id.clone(), duty);
                    self.status.insert(out.id.clone(), json!({"mode": "controlled", "percent": (duty * 10.0).round() / 10.0, "note": why}));
                }
                Err(_) => {
                    // Can't drive it: give it back to the firmware rather than leave it stuck.
                    let state = self.released_state(&out, Some(out.words().refused));
                    self.status.insert(out.id.clone(), state);
                }
            }
        }
    }
}
/// Below this a fan counts as stopped (a spinning fan reads several hundred RPM).
const STALL_RPM: f64 = 150.0;
/// Control steps (2 s each) a linked fan must read stopped before full speed is set.
const STALL_STEPS: u32 = 3;
const STALLED: &str = "Full speed: a fan on this output stopped at the speed it was set to. Raise \"Never slower than\" for it, then press Save setting";
impl Controller {
    /// Full speed latched for this output after its fans stopped, until its setting is
    /// changed (a higher minimum, say) or the service starts again.
    fn stall_latched(&mut self, id: &str, setting: Option<&Setting>) -> bool {
        match self.stalls.get(id) {
            Some((_, Some(latched))) if Some(latched) == setting => true,
            Some((_, Some(_))) => {
                self.stalls.remove(id); // the setting changed: try it
                false
            }
            _ => false,
        }
    }
    /// Count the steps in which every fan linked to this output (by Detect fans, or known) reads
    /// stopped while it is driven; after STALL_STEPS, full speed until the setting
    /// changes. Only ever raises a speed. A speed that can't be read never counts.
    fn watch_stall(&mut self, out: &Output, setting: Option<&Setting>, duty: f64) {
        let linked = setting.map(|s| s.fans.as_slice()).unwrap_or_default();
        let speeds: Vec<Option<f64>> = linked
            .iter()
            .map(String::as_str)
            .chain(out.own_fan())
            .filter_map(|f| self.inventory.fans.iter().find(|c| c.id == f))
            .map(|f| number(&f.path("_input")))
            .collect();
        let stopped = out.turns_at(duty)
            && duty < 100.0
            && !speeds.is_empty()
            && speeds.iter().all(|v| v.is_some_and(|rpm| rpm < STALL_RPM));
        let entry = self.stalls.entry(out.id.clone()).or_insert((0, None));
        if entry.1.is_some() {
            return;
        }
        entry.0 = if stopped { entry.0 + 1 } else { 0 };
        if entry.0 >= STALL_STEPS {
            entry.1 = setting.cloned();
        }
    }
}
/// What the page says about an output that did not do as asked, by what controls it when
/// NekoServer doesn't.
struct OwnerWords {
    refused: &'static str,
    not_back: &'static str,
    not_back_unknown: &'static str,
}
const BOARD_WORDS: OwnerWords = OwnerWords {
    refused: "NekoServer couldn't control this output, so the motherboard controls it again",
    not_back: "The motherboard didn't take back this fan. It runs at full speed while NekoServer keeps trying",
    not_back_unknown: "The motherboard didn't take back this fan, and NekoServer couldn't set its speed. NekoServer keeps trying. Check the fans",
};
const MAC_WORDS: OwnerWords = OwnerWords {
    refused: "NekoServer couldn't control this fan, so the Mac controls it again",
    not_back: "The Mac didn't take back this fan. It runs at full speed while NekoServer keeps trying",
    not_back_unknown: "The Mac didn't take back this fan, and NekoServer couldn't set its speed. NekoServer keeps trying. Check the fan",
};
#[derive(Clone, Copy, Debug, PartialEq)]
enum HandBack {
    Back,
    /// Not back, but set to full speed meanwhile.
    FullSpeed,
    /// Not back, and full speed couldn't be set either.
    Unknown,
}
/// Put the firmware's setting back, and check that it took. False when it didn't.
pub fn restore_output(out: &Output, original: &Original) -> bool {
    // A record that isn't a real setting is never "put back" (that could switch the
    // fan to a mode it never had): it stays, to be checked.
    if !original.valid() || !out.intact() {
        return false;
    }
    let enable = match (&out.drive, &original.pwm) {
        (Drive::Rpm(fan), _) => fan.automatic,
        (Drive::Percent, None) => return false,
        (Drive::Percent, Some(pwm)) => {
            // Manual with a fixed value before: put that value back too.
            if original.enable == MANUAL && write(&out.speed_file(), pwm).is_err() {
                return false;
            }
            original.enable.as_str()
        }
    };
    write(&out.switch(), enable).is_ok() && read(&out.switch()) == enable
}
/// Give `id` back as `original` says (`control --restore`, and the service's start).
pub fn restore_in(inventory: &Inventory, id: &str, original: &Original) -> bool {
    inventory
        .to_give_back(id)
        .is_some_and(|out| restore_output(out, original))
}

/// Detection's first wait, in seconds: every fan gets up to full speed before its speed
/// there is measured.
const FULL_SPEED_WAIT: u64 = 6;
/// The wait after one output is slowed, in seconds: its fans slow down before they are
/// measured.
const SLOWED_WAIT: u64 = 7;
/// The wait after that output is back at full speed, in seconds, before the next is slowed.
const RECOVERY_WAIT: u64 = 3;
/// The speed, in %, the output being tested is slowed to.
const SLOWED_PERCENT: f64 = 35.0;
/// A fan slower than this at full speed, in RPM, is never paired with an output.
const MIN_BASELINE_RPM: f64 = 100.0;
/// A fan at or below this share of its full speed has slowed down (by 30 % or more).
const SLOWED_SHARE: f64 = 0.7;
/// A fan's speed in RPM; None when it can't be read (unknown, never 0 RPM, which would
/// look like a slowdown).
fn rpm(f: &Channel) -> Option<f64> {
    number(&f.path("_input")).filter(|v| v.is_finite() && *v >= 0.0)
}
/// Every fan's speed. All fans are read together; the ones that failed are read again
/// after a short wait that still watches temperatures, Stop and shutdown (at most twice,
/// so one measurement never takes more than about two seconds, however many fans fail).
/// A fan that stays unreadable is left out of that measurement.
fn fan_speeds<F: FnMut(&Controller, u64) -> bool>(
    c: &Controller,
    fans: &[Channel],
    wait: &mut F,
) -> Result<BTreeMap<String, Option<f64>>, DetectError> {
    let mut speeds = fans
        .iter()
        .map(|f| (f.id.clone(), rpm(f)))
        .collect::<BTreeMap<_, _>>();
    for _ in 0..2 {
        if speeds.values().all(Option::is_some) {
            break;
        }
        if !wait(c, 1) {
            return Err(DetectError::Stopped);
        }
        for f in fans {
            if speeds[&f.id].is_none() {
                speeds.insert(f.id.clone(), rpm(f));
            }
        }
    }
    Ok(speeds)
}
/// One output to `pct` % (taken from the firmware first).
fn set_speed(c: &mut Controller, out: &Output, pct: f64) -> Result<(), String> {
    c.take_over(out)
        .and_then(|_| out.set_percent(pct))
        .map_err(|_| {
            filled(
                "{output} did not accept a new speed",
                &[("output", &Given(&out.label))],
            )
        })
}
/// The fans that slowed down (SLOWED_SHARE) from at least MIN_BASELINE_RPM.
fn slowed_fans(
    fans: &[Channel],
    baseline: &BTreeMap<String, Option<f64>>,
    now: &BTreeMap<String, Option<f64>>,
) -> Vec<String> {
    fans.iter()
        .filter(|f| match (baseline[&f.id], now[&f.id]) {
            (Some(before), Some(now)) => before >= MIN_BASELINE_RPM && now <= before * SLOWED_SHARE,
            _ => false,
        })
        .map(|f| f.id.clone())
        .collect()
}
/// The detection itself, with every output at full speed at the start.
fn detect_outputs<F: FnMut(&Controller, u64) -> bool>(
    control: &mut Controller,
    outputs: &[Output],
    fans: &[Channel],
    wait: &mut F,
) -> Result<BTreeMap<String, Vec<String>>, DetectError> {
    for out in outputs {
        set_speed(control, out, 100.0)?;
    }
    if !wait(control, FULL_SPEED_WAIT) {
        return Err(DetectError::Stopped);
    }
    let baseline = fan_speeds(control, fans, wait)?;
    let mut found = BTreeMap::new();
    for out in outputs {
        set_speed(control, out, SLOWED_PERCENT)?;
        if !wait(control, SLOWED_WAIT) {
            return Err(DetectError::Stopped);
        }
        let now = fan_speeds(control, fans, wait)?;
        found.insert(out.id.clone(), slowed_fans(fans, &baseline, &now));
        set_speed(control, out, 100.0)?;
        if !wait(control, RECOVERY_WAIT) {
            return Err(DetectError::Stopped);
        }
    }
    Ok(found)
}
/// Why fan detection ended without a result.
#[derive(Debug, PartialEq)]
pub enum DetectError {
    /// `wait` said to stop (Stop pressed, too warm, shutting down): its caller knows why.
    Stopped,
    /// Anything else, in words.
    Failed(String),
}
impl std::fmt::Display for DetectError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            DetectError::Stopped => f.write_str("Stopped"),
            DetectError::Failed(why) => f.write_str(why),
        }
    }
}
impl From<String> for DetectError {
    fn from(why: String) -> Self {
        DetectError::Failed(why)
    }
}
/// Which fans each output drives: all outputs to full speed, then one at a time to
/// 35 % for a few seconds; the fans that slow down by 30 % or more belong to it.
/// `wait(seconds)` sleeps (and lets tests move the fans); it returns false to stop
/// (cancelled, or a temperature too high), and every output goes back to the
/// firmware either way.
pub fn detect<F: FnMut(&Controller, u64) -> bool>(
    control: &mut Controller,
    mut wait: F,
) -> Result<BTreeMap<String, Vec<String>>, DetectError> {
    if !control.release_all() {
        return Err(DetectError::Failed(
            "A fan didn't go back to the motherboard, so detection can't start".into(),
        ));
    }
    let outputs = control.inventory.detectable();
    let fans = control.inventory.detectable_fans();
    let result = detect_outputs(control, &outputs, &fans, &mut wait);
    control.release_all();
    result
}

/// A temperature channel's reading in °C (see Controller::temperature), None when it is not one.
fn reading(t: &Channel) -> Option<f64> {
    if read(&t.path("_fault")) == "1" {
        return None;
    }
    number(&t.path("_input"))
        .map(|v| v / 1000.0)
        .filter(|v| (-40.0..UNCONNECTED_C).contains(v))
}
pub fn inventory_json(inv: &Inventory) -> Value {
    let one = |c: &Channel, value: Value| json!({"id": c.id, "label": c.label, "chip": c.chip, "value": value});
    let output = |o: &Output| {
        let mut shown = one(o, json!(o.percent()));
        if let Drive::Rpm(fan) = &o.drive {
            // The page shows the speed in RPM too, and knows the fan and its floor.
            shown["rpm"] = json!({"min": fan.min, "max": fan.max});
            shown["fan"] = json!(fan.fan_id);
            shown["floor"] = json!(floor_of(&o.id));
        }
        shown
    };
    json!({
        "outputs": inv.outputs.iter().map(output).collect::<Vec<_>>(),
        "fans": inv.fans.iter().map(|f| one(f, json!(number(&f.path("_input"))))).collect::<Vec<_>>(),
        // As fan control reads them: a probe with nothing connected (999,999 °C, 127 °C)
        // has no reading on the Fans page either.
        "temps": inv.temps.iter().map(|t| one(t, json!(reading(t).map(|v| (v * 10.0).round() / 10.0)))).collect::<Vec<_>>(),
    })
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub struct Board(pub PathBuf);
    impl Board {
        /// A motherboard chip with two fan outputs and two fans (fan1 on pwm1, fan2 on
        /// pwm2), a processor sensor, and a drive sensor that must never be read.
        pub fn new(name: &str) -> Self {
            let root =
                crate::testkit::temp_dir().join(format!("neko-fans-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            let put = |rel: &str, v: &str| {
                let p = root.join(rel);
                fs::create_dir_all(p.parent().unwrap()).unwrap();
                fs::write(p, v).unwrap();
            };
            put("devices/nct/x", "");
            put("hwmon/hwmon1/name", "nct6798");
            for n in [1, 2] {
                put(&format!("hwmon/hwmon1/pwm{n}"), "128");
                put(&format!("hwmon/hwmon1/pwm{n}_enable"), "5");
                put(&format!("hwmon/hwmon1/fan{n}_input"), "1000");
            }
            put("hwmon/hwmon1/fan2_label", "CPU fan");
            put("hwmon/hwmon1/temp1_input", "45000");
            put("hwmon/hwmon1/temp1_label", "CPUTIN");
            put("hwmon/hwmon1/pwm3", "128"); // no _enable: not controllable
            put("hwmon/hwmon2/name", "drivetemp");
            put("hwmon/hwmon2/temp1_input", "40000");
            std::os::unix::fs::symlink(root.join("devices/nct"), root.join("hwmon/hwmon1/device"))
                .unwrap();
            Board(root)
        }
        pub fn hwmon(&self) -> PathBuf {
            self.0.join("hwmon")
        }
        pub fn get(&self, rel: &str) -> String {
            read(&self.0.join("hwmon/hwmon1").join(rel))
        }
        pub fn set(&self, rel: &str, v: &str) {
            fs::write(self.0.join("hwmon/hwmon1").join(rel), v).unwrap();
        }
        /// Fans follow their outputs (fanN on pwmN): 2000 RPM at full speed.
        pub fn spin(&self) {
            for n in [1, 2] {
                let pwm: f64 = self.get(&format!("pwm{n}")).parse().unwrap();
                self.set(
                    &format!("fan{n}_input"),
                    &((pwm / 255.0 * 2000.0) as u32).to_string(),
                );
            }
        }
    }
    impl Drop for Board {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    fn curve(sensor: &str) -> Setting {
        Setting {
            mode: Mode::Curve {
                sensors: vec![sensor.into()],
                points: vec![(30.0, 20.0), (60.0, 60.0), (80.0, 100.0)],
                hysteresis: 0.0,
            },
            min: 25.0,
            name: String::new(),
            fans: vec![],
        }
    }

    /// An output speed Linux cannot give (300, or -5) is shown as no value, never as
    /// "Now 118%".
    #[test]
    fn an_output_speed_outside_what_linux_gives_is_not_shown() {
        let b = Board::new("odd-speed");
        let inv = discover(&b.hwmon());
        b.set("pwm1", "300");
        b.set("pwm2", "-5");
        let shown = inventory_json(&inv);
        assert_eq!(shown["outputs"][0]["value"], Value::Null, "{shown}");
        assert_eq!(shown["outputs"][1]["value"], Value::Null, "{shown}");
        b.set("pwm1", "255");
        assert_eq!(inventory_json(&inv)["outputs"][0]["value"], json!(100.0));
    }

    /// A probe reading 999,999 °C is not a temperature: the Fans page's sensor list (and
    /// its curve marker) leaves it out, as fan control itself does.
    #[test]
    fn a_temperature_that_is_not_a_reading_is_not_shown() {
        let b = Board::new("odd-temperature");
        let inv = discover(&b.hwmon());
        b.set("temp1_input", "999999000");
        assert_eq!(inventory_json(&inv)["temps"][0]["value"], Value::Null);
        b.set("temp1_input", "127000");
        assert_eq!(inventory_json(&inv)["temps"][0]["value"], Value::Null);
        b.set("temp1_input", "45250");
        assert_eq!(inventory_json(&inv)["temps"][0]["value"], json!(45.3));
    }

    #[test]
    fn outputs_fans_and_temperatures_are_found_with_stable_names() {
        let b = Board::new("find");
        let inv = discover(&b.hwmon());
        assert_eq!(
            inv.outputs
                .iter()
                .map(|o| o.file.as_str())
                .collect::<Vec<_>>(),
            ["pwm1", "pwm2"]
        );
        assert_eq!(inv.fans[1].label, "CPU fan");
        assert_eq!(inv.temps.len(), 1, "drive temperatures are never read");
        let id = &inv.outputs[0].id;
        assert!(
            id.starts_with("nct6798@") && id.ends_with("/devices/nct/pwm1"),
            "{id}"
        );
    }

    #[test]
    fn curves_are_straight_lines_between_points() {
        let p = [(30.0, 20.0), (60.0, 60.0), (80.0, 100.0)];
        assert_eq!(curve_duty(&p, 10.0), 20.0);
        assert_eq!(curve_duty(&p, 45.0), 40.0);
        assert_eq!(curve_duty(&p, 70.0), 80.0);
        assert_eq!(curve_duty(&p, 99.0), 100.0);
        assert_eq!(curve_duty(&[], 50.0), 100.0);
    }

    #[test]
    fn settings_are_checked() {
        let ok = setting_from(
            &json!({"mode":"curve","sensor":"x","points":[[30,20],[70,100]],"min":30}),
        )
        .unwrap();
        assert_eq!(setting_from(&setting_json(&ok)).unwrap(), ok);
        for bad in [
            json!({"mode":"curve","sensor":"x","points":[[30,20]]}),
            json!({"mode":"curve","sensor":"x","points":[[70,20],[30,100]]}),
            json!({"mode":"curve","sensor":"x","points":[[30,20],[70,140]]}),
            json!({"mode":"fixed","fixed":50,"min":5}),
            json!({"mode":"turbo"}),
        ] {
            assert!(setting_from(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn curves_drive_the_fans_with_a_floor_and_gentle_slowdown() {
        let b = Board::new("drive");
        let inv = discover(&b.hwmon());
        let (out, temp) = (inv.outputs[1].id.clone(), inv.temps[0].id.clone());
        let mut c = Controller::new(inv, BTreeMap::from([(out.clone(), curve(&temp))]));
        c.step();
        assert_eq!(b.get("pwm2_enable"), "1");
        assert_eq!(b.get("pwm2"), "102"); // 45 °C → 40 %
        assert_eq!(
            b.get("pwm1_enable"),
            "5",
            "outputs without a setting stay with the firmware"
        );
        b.set("temp1_input", "20000");
        c.step();
        assert_eq!(b.get("pwm2"), "89"); // heading for the 25 % floor, 5 % per step: 35 %
        b.set("temp1_input", "75000");
        c.step();
        assert_eq!(b.get("pwm2"), "230"); // 90 % at once
        c.release_all();
        assert_eq!(
            (b.get("pwm2_enable").as_str(), b.get("pwm2").as_str()),
            ("5", "230")
        );
    }

    #[test]
    fn heat_or_a_lost_sensor_means_full_speed() {
        let b = Board::new("safe");
        let inv = discover(&b.hwmon());
        let out = inv.outputs[0].id.clone();
        let mut c = Controller::new(
            inv,
            BTreeMap::from([(out.clone(), curve("chip@/gone/temp9"))]),
        );
        c.step();
        assert_eq!(b.get("pwm1"), "255");
        assert!(c.status[&out]["note"]
            .as_str()
            .unwrap()
            .contains("can't read the temperature"));
        let inv = discover(&b.hwmon());
        let mut c = Controller::new(
            inv,
            BTreeMap::from([(
                out.clone(),
                Setting {
                    mode: Mode::Fixed(30.0),
                    min: 20.0,
                    name: String::new(),
                    fans: vec![],
                },
            )]),
        );
        // 96 °C once is how current processors run under load: not yet an emergency...
        b.set("temp1_input", "96000");
        c.step();
        assert_eq!(b.get("pwm1"), "77");
        // ...but five minutes above 95 °C is.
        for since in c.hot_since.values_mut() {
            *since = std::time::Instant::now() - HOT_FOR;
        }
        c.step();
        assert_eq!(b.get("pwm1"), "255");
        // Cooling below 95 °C starts the five minutes over; 105 °C is full speed at once.
        b.set("temp1_input", "90000");
        c.step();
        assert!(c.hot_since.is_empty());
        b.set("temp1_input", "106000");
        c.step();
        assert_eq!(b.get("pwm1"), "255");
        b.set("temp1_crit", "80000");
        b.set("temp1_input", "78000");
        c.step();
        assert_eq!(b.get("pwm1"), "255", "within 3 °C of critical");
    }

    /// What a motherboard's outputs and the record of them hold after each step, exactly as
    /// before the fans of Macs came (the answers were made by that code).
    #[test]
    fn a_motherboards_files_are_written_as_they_always_were() {
        let b = Board::new("as-always");
        let journal = b.0.join("originals.json");
        let inv = discover(&b.hwmon());
        let (one, two) = (inv.outputs[0].id.clone(), inv.outputs[1].id.clone());
        let fixed = setting_from(&json!({"mode": "fixed", "fixed": 33})).unwrap();
        let settings = BTreeMap::from([(one, fixed), (two, curve(&inv.temps[0].id))]);
        let mut c = Controller::new(inv, settings).with_journal(journal.clone());
        let mut seen = vec![];
        let mut see = |b: &Board| {
            let files = ["pwm1_enable", "pwm1", "pwm2_enable", "pwm2"].map(|f| b.get(f));
            seen.push(files.join(" "));
        };
        for celsius in ["45000", "20000", "71300", "106000", "50000", "-128000"] {
            b.set("temp1_input", celsius);
            c.step();
            see(&b);
        }
        b.set("pwm1_enable", "5"); // as after sleep
        b.set("temp1_input", "45000");
        c.step();
        see(&b);
        let root = b.0.display().to_string();
        let record = fs::read_to_string(&journal).unwrap().replace(&root, "");
        assert!(c.release_all());
        see(&b);
        detect(&mut c, |_, _| {
            see(&b);
            true
        })
        .unwrap();
        see(&b);
        assert_eq!(seen, AS_ALWAYS);
        assert_eq!(record, RECORD_AS_ALWAYS);
    }
    const AS_ALWAYS: [&str; 14] = [
        "1 84 1 102",
        "1 84 1 89",
        "1 84 1 211",
        "1 255 1 255",
        "1 242 1 242",
        "1 255 1 255",
        "1 242 1 242",
        "5 242 5 242",
        "1 255 1 255",
        "1 89 1 255",
        "1 255 1 255",
        "1 255 1 89",
        "1 255 1 255",
        "5 255 5 255",
    ];
    const RECORD_AS_ALWAYS: &str = concat!(
        r#"{"nct6798@/devices/nct/pwm1":{"enable":"5","pwm":"128"},"#,
        r#""nct6798@/devices/nct/pwm2":{"enable":"5","pwm":"128"}}"#,
        "\n"
    );

    /// A curve can follow the hottest of several temperatures; if any of them
    /// can't be read, the fan runs at full speed (the unreadable one may be the hot one).
    #[test]
    fn a_curve_follows_the_hottest_of_its_temperatures() {
        let b = Board::new("hottest");
        b.set("temp2_input", "40000");
        let inv = discover(&b.hwmon());
        let (out, t1, t2) = (
            inv.outputs[0].id.clone(),
            inv.temps[0].id.clone(),
            inv.temps[1].id.clone(),
        );
        let mut setting = curve(&t1);
        if let Mode::Curve { sensors, .. } = &mut setting.mode {
            sensors.push(t2);
        }
        let mut c = Controller::new(inv, BTreeMap::from([(out.clone(), setting)]));
        b.set("temp1_input", "45000");
        b.set("temp2_input", "60000");
        c.step();
        assert_eq!(b.get("pwm1"), "153", "60 °C, the hotter one: 60 %");
        b.set("temp2_input", "999999000"); // no reading
        c.step();
        assert_eq!(b.get("pwm1"), "255");
        assert!(c.status[&out]["note"]
            .as_str()
            .unwrap()
            .contains("can't read the temperature"));
    }

    /// With hysteresis, a fan slows down only once its temperature has fallen that
    /// far below the one it followed; it still speeds up at once.
    #[test]
    fn hysteresis_waits_for_real_cooling_before_slowing_down() {
        let b = Board::new("hysteresis");
        let inv = discover(&b.hwmon());
        let (out, temp) = (inv.outputs[0].id.clone(), inv.temps[0].id.clone());
        let mut setting = curve(&temp);
        if let Mode::Curve { hysteresis, .. } = &mut setting.mode {
            *hysteresis = 3.0;
        }
        let mut c = Controller::new(inv, BTreeMap::from([(out, setting)]));
        b.set("temp1_input", "60000");
        c.step();
        assert_eq!(b.get("pwm1"), "153"); // 60 %
        b.set("temp1_input", "58000");
        c.step();
        assert_eq!(b.get("pwm1"), "153", "2 °C cooler is within the 3 °C: held");
        b.set("temp1_input", "62000");
        c.step();
        assert_eq!(b.get("pwm1"), "163", "warmer: at once (64 %)");
        b.set("temp1_input", "58000");
        c.step();
        assert_eq!(b.get("pwm1"), "150", "4 °C cooler: slows down, 5 % a step");
    }

    #[test]
    fn curve_settings_read_one_sensor_from_before_and_several_now() {
        let old = setting_from(&json!({"mode":"curve","sensor":"a","points":[[30,20],[70,100]]}))
            .unwrap();
        assert_eq!(
            old.mode,
            Mode::Curve {
                sensors: vec!["a".into()],
                points: vec![(30.0, 20.0), (70.0, 100.0)],
                hysteresis: 0.0
            }
        );
        let new = setting_from(
            &json!({"mode":"curve","sensors":["a","b","a"],"hysteresis":2,
            "points":[[30,20],[70,100]]}),
        )
        .unwrap();
        let saved = setting_json(&new);
        assert_eq!(saved["sensors"], json!(["a", "b"]));
        assert!(saved.get("sensor").is_none());
        assert_eq!(setting_from(&saved).unwrap(), new);
        for bad in [
            json!({"mode":"curve","sensors":[],"points":[[30,20],[70,100]]}),
            json!({"mode":"curve","sensors":["a","b","c","d","e"],"points":[[30,20],[70,100]]}),
            json!({"mode":"curve","sensors":["a"],"hysteresis":11,"points":[[30,20],[70,100]]}),
            json!({"mode":"curve","sensors":["a"],"hysteresis":-1,"points":[[30,20],[70,100]]}),
        ] {
            assert!(setting_from(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn detect_pairs_each_output_with_its_fan_and_restores_the_firmware() {
        let b = Board::new("detect");
        let mut c = Controller::new(discover(&b.hwmon()), BTreeMap::new());
        let found = detect(&mut c, |_, _| {
            b.spin();
            true
        })
        .unwrap();
        let ids = |i: usize| c.inventory.fans[i].id.clone();
        assert_eq!(found[&c.inventory.outputs[0].id], vec![ids(0)]);
        assert_eq!(found[&c.inventory.outputs[1].id], vec![ids(1)]);
        assert_eq!(
            (b.get("pwm1_enable").as_str(), b.get("pwm2_enable").as_str()),
            ("5", "5")
        );
        // Cancelled half-way: still back with the firmware.
        let mut steps = 0;
        assert!(detect(&mut c, |_, _| {
            steps += 1;
            steps < 2
        })
        .is_err());
        assert_eq!(b.get("pwm1_enable"), "5");
    }

    /// Unreadable fan speeds never pause the safety checks: every wait between reads
    /// goes through `wait` (which watches temperatures and Stop), and a measurement
    /// gives up on them after two short retries.
    #[test]
    fn failed_fan_speeds_never_hold_up_the_safety_checks() {
        let b = Board::new("detect-many-bad");
        for n in 1..=10 {
            b.set(&format!("fan{n}_input"), "read error");
        }
        let mut c = Controller::new(discover(&b.hwmon()), BTreeMap::new());
        assert_eq!(c.inventory.fans.len(), 10);
        let mut last = std::time::Instant::now();
        let mut longest = std::time::Duration::ZERO;
        let mut retries = 0;
        let found = detect(&mut c, |_, seconds| {
            longest = longest.max(last.elapsed());
            retries += usize::from(seconds == 1);
            last = std::time::Instant::now();
            true
        })
        .unwrap();
        assert!(
            longest < std::time::Duration::from_millis(100),
            "{longest:?}"
        );
        assert_eq!(
            retries,
            2 * (1 + c.inventory.outputs.len()),
            "two short retries per measurement"
        );
        assert!(
            found.values().all(Vec::is_empty),
            "unreadable fans are left out"
        );
        // Stop (or heat) during a retry ends detection, fans back with the firmware.
        let mut calls = 0;
        let stopped = detect(&mut c, |_, seconds| {
            calls += 1;
            seconds != 1
        });
        assert!(stopped == Err(DetectError::Stopped) && calls == 2);
        assert_eq!(b.get("pwm1_enable"), "5");
    }

    /// A speed that stops reading is unknown, not a slowdown: it never pairs a fan
    /// with the wrong output.
    #[test]
    fn an_unreadable_fan_speed_is_never_taken_for_a_slowdown() {
        let b = Board::new("detect-rpm");
        let mut c = Controller::new(discover(&b.hwmon()), BTreeMap::new());
        let mut calls = 0;
        let found = detect(&mut c, |_, seconds| {
            b.spin();
            calls += 1;
            if seconds == SLOWED_WAIT && calls == 2 {
                b.set("fan2_input", "read error"); // while output 1 is tested
            }
            true
        })
        .unwrap();
        let first = &found[&c.inventory.outputs[0].id];
        assert_eq!(
            first,
            &vec![c.inventory.fans[0].id.clone()],
            "fan 2 not taken for output 1"
        );
    }
}

#[cfg(test)]
mod review_extra_tests {
    use super::*;
    #[test]
    fn review_fixed_speed_fails_safe_when_all_temperature_readings_disappear() {
        let b = tests::Board::new("review-fixed-blind");
        let inv = discover(&b.hwmon());
        let out = inv.outputs[0].id.clone();
        let setting = setting_from(&json!({"mode":"fixed","fixed":25})).unwrap();
        let mut c = Controller::new(inv, BTreeMap::from([(out, setting)]));
        c.step();
        fs::remove_file(b.hwmon().join("hwmon1/temp1_input")).unwrap();
        c.step();
        assert_eq!(
            b.get("pwm1"),
            "255",
            "loss of all temperature monitoring must trigger full speed"
        );
    }
}

#[cfg(test)]
mod review_hotplug_tests {
    use super::*;
    #[test]
    fn review_reused_hwmon_number_must_not_control_an_unrelated_chip() {
        let b = tests::Board::new("review-hwmon-reuse");
        let inv = discover(&b.hwmon());
        let id = inv.outputs[0].id.clone();
        let setting = setting_from(&json!({"mode":"fixed","fixed":25})).unwrap();
        let mut c = Controller::new(inv, BTreeMap::from([(id, setting)]));
        fs::rename(b.hwmon().join("hwmon1"), b.hwmon().join("hwmon9")).unwrap();
        let other = b.hwmon().join("hwmon1");
        fs::create_dir_all(&other).unwrap();
        for (k, v) in [
            ("name", "unrelated_chip"),
            ("pwm1", "180"),
            ("pwm1_enable", "5"),
            ("temp1_input", "45000"),
        ] {
            fs::write(other.join(k), v).unwrap();
        }
        c.step();
        assert_eq!(
            fs::read_to_string(other.join("pwm1")).unwrap(),
            "180",
            "old channel path now controls another chip"
        );
    }
}

#[cfg(test)]
mod review_fault_tests {
    use super::*;
    #[test]
    fn review_takeover_requires_a_readable_original_mode() {
        let b = tests::Board::new("review-unreadable-original");
        let inv = discover(&b.hwmon());
        let output = inv.outputs[0].id.clone();
        fs::write(b.hwmon().join("hwmon1/pwm1_enable"), [0xff]).unwrap();
        let mut c = Controller::new(
            inv,
            BTreeMap::from([(
                output,
                setting_from(&json!({"mode":"fixed","fixed":25})).unwrap(),
            )]),
        );
        c.step();
        assert_eq!(
            b.get("pwm1"),
            "128",
            "controller took over even though its original mode could not be read"
        );
    }
    #[test]
    fn an_unconnected_probe_is_not_an_overheating_one() {
        let b = tests::Board::new("unconnected-probe");
        // AUXTIN with nothing connected reads 127 °C on many nct67xx boards.
        b.set("temp2_input", "127000");
        b.set("temp2_label", "AUXTIN3");
        let inv = discover(&b.hwmon());
        let c = Controller::new(inv, BTreeMap::new());
        assert_eq!(c.emergency(), None);
        let probe = c
            .inventory
            .temps
            .iter()
            .find(|t| t.label == "AUXTIN3")
            .map(|t| t.id.clone());
        if let Some(id) = probe {
            assert_eq!(c.temperature(&id), None);
        }
        // A real one that overheats still sends everything to full speed.
        b.set("temp1_input", "106000");
        assert!(c.emergency().is_some());
        // A sensor that says it has a fault is not read either; with no other reading
        // left, that is "no temperature can be read": full speed, as before.
        b.set("temp1_input", "45000");
        b.set("temp1_fault", "1");
        let cpu = c
            .inventory
            .temps
            .iter()
            .find(|t| t.label == "CPUTIN")
            .unwrap()
            .id
            .clone();
        assert_eq!(c.temperature(&cpu), None);
        b.set("temp1_fault", "0");
        assert_eq!(c.temperature(&cpu), Some(45.0));
        assert_eq!(c.emergency(), None);
    }
    #[test]
    fn review_full_speed_is_not_claimed_when_the_emergency_write_fails() {
        let b = tests::Board::new("review-refused-full-speed");
        let inv = discover(&b.hwmon());
        let output = inv.outputs[0].id.clone();
        let mut c = Controller::new(
            inv,
            BTreeMap::from([(
                output.clone(),
                setting_from(&json!({"mode":"fixed","fixed":40})).unwrap(),
            )]),
        );
        c.step();
        for f in ["pwm1", "pwm1_enable"] {
            let p = b.hwmon().join("hwmon1").join(f);
            fs::remove_file(&p).unwrap();
            fs::create_dir(&p).unwrap();
        }
        c.settings.insert(
            output.clone(),
            setting_from(&json!({"mode":"auto"})).unwrap(),
        );
        c.step();
        assert_ne!(
            c.status[&output]["percent"],
            json!(100.0),
            "full speed claimed despite refused PWM write: {}",
            c.status[&output]
        );
    }
}

#[cfg(test)]
mod stall_tests {
    use super::*;
    fn setting(fixed: f64, fans: &[String]) -> Setting {
        let mut s = setting_from(&json!({"mode":"fixed","fixed":fixed})).unwrap();
        s.fans = fans.to_vec();
        s
    }
    /// A fan that stops at the speed it was given (common for 3-pin fans at 20 %) is
    /// noticed after a few steps: full speed, with a note, until the setting changes.
    #[test]
    fn a_fan_that_stops_at_its_speed_gets_full_speed() {
        let b = tests::Board::new("stall");
        let inv = discover(&b.hwmon());
        let (out, fan) = (inv.outputs[0].id.clone(), inv.fans[0].id.clone());
        let mut c = Controller::new(
            inv,
            BTreeMap::from([(out.clone(), setting(20.0, std::slice::from_ref(&fan)))]),
        );
        b.set("fan1_input", "0");
        for _ in 0..STALL_STEPS {
            c.step();
        }
        assert_eq!(
            b.get("pwm1"),
            "51",
            "not before {STALL_STEPS} stopped readings"
        );
        c.step();
        assert_eq!(b.get("pwm1"), "255");
        assert!(c.status[&out]["note"].as_str().unwrap().contains("stopped"));
        // Spinning again at full speed: it stays at full speed (no hunting).
        b.set("fan1_input", "2000");
        c.step();
        assert_eq!(b.get("pwm1"), "255");
        // A new setting (a higher minimum) is tried again, slowing down gently.
        c.settings.insert(out.clone(), setting(40.0, &[fan]));
        c.step();
        assert_eq!(b.get("pwm1"), "242");
        assert!(c.status[&out]["note"].is_null());
    }
    /// Never for a fan that spins, can't be read, or isn't linked to the output.
    #[test]
    fn spinning_unreadable_or_unlinked_fans_change_nothing() {
        let b = tests::Board::new("no-stall");
        let inv = discover(&b.hwmon());
        let (out, fan) = (inv.outputs[0].id.clone(), inv.fans[0].id.clone());
        drop(inv);
        for (reading, linked) in [("900", true), ("read error", true), ("0", false)] {
            b.set("fan1_input", reading);
            let fans = if linked { vec![fan.clone()] } else { vec![] };
            let mut c = Controller::new(
                discover(&b.hwmon()),
                BTreeMap::from([(out.clone(), setting(20.0, &fans))]),
            );
            for _ in 0..6 {
                c.step();
            }
            assert_eq!(b.get("pwm1"), "51", "{reading} linked={linked}");
            assert!(c.status[&out]["note"].is_null());
        }
    }
}

/// Tests for small edge cases that mutation testing showed were not covered.
#[cfg(test)]
mod split_tests {
    use super::*;

    /// A fan speed below zero is no speed at all (unknown, never a slowdown).
    #[test]
    fn a_speed_below_zero_is_unknown() {
        let dir = crate::testkit::temp_dir().join(format!("neko-fans-rpm-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let fan = Channel {
            id: "nct6798@/x/fan1".into(),
            dir: dir.clone(),
            device: dir.clone(),
            file: "fan1".into(),
            label: String::new(),
            chip: "nct6798".into(),
        };
        fs::write(dir.join("fan1_input"), "1200").unwrap();
        assert_eq!(rpm(&fan), Some(1200.0));
        fs::write(dir.join("fan1_input"), "-5").unwrap();
        assert_eq!(rpm(&fan), None);
        let _ = fs::remove_dir_all(&dir);
    }
}
