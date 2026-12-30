//! The lights of drive bays: finding the ones this server can really switch, and letting
//! the bay of a mirror's failed drive blink.
//!
//! Only lights Linux shows as a file for one exact bay count: `locate` of an enclosure
//! (/sys/class/enclosure), and the locate light of a PCI Express port (/sys/class/leds,
//! Linux 6.12 or newer). A light must first answer once: switched on, it reads back as on.
//! That a lamp is really there only a person can say, so the first use asks.
//!
//! The control service switches the lights (Blinker) and keeps two files in its folder:
//! RECORD, which bays answered, and BLINKING, the light that is on. The collector reads
//! both, and shows the button only while every check of `light_for` holds.
use crate::{
    array_health::line,
    assist,
    common::{self, Result},
    control::refuse,
    known_drives::{self, names_in, text, Drive},
    words::filled,
};
use serde_json::{json, Value};
use std::{
    collections::BTreeSet,
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::{Mutex, MutexGuard, PoisonError},
    thread,
    time::Duration,
};

/// The page's requests, each with the mirror's id only: the server finds the bay itself.
const BLINK: &str = "app_drive_blink";
const BLINK_STOP: &str = "app_drive_blink_stop";
/// The answer to "Do you see it blinking?".
const BLINK_SEEN: &str = "app_drive_blink_seen";
/// Those requests' fields.
pub const FIELDS: [&str; 2] = ["array", "seen"];
pub fn is_op(op: &str) -> bool {
    [BLINK, BLINK_STOP, BLINK_SEEN].contains(&op)
}

const RECORD: &str = "bays.json";
const BLINKING: &str = "blinking.json";
const FORMAT: &str = "neko-bays-v1";
const RECORD_LIMIT: usize = 1_000_000;
const STATUS_LIMIT: usize = 4_000_000;
/// How long a light blinks before it stops by itself.
const BLINK_SECONDS: f64 = 1800.0;
/// How long a bay's light is on when it is tried for the first time.
const TRY: Duration = Duration::from_secs(1);
/// The two kinds of bay light: an enclosure's (SES), and a PCI Express port's (NPEM).
const SES: &str = "ses";
const NPEM: &str = "npem";
const NPEM_LIGHT: &str = ":enclosure:locate";

const BLINKS: &str = "The light of bay {number} is blinking. It stops by itself after 30 minutes.";
const BLINKS_UNNUMBERED: &str =
    "The light of this drive's bay is blinking. It stops by itself after 30 minutes.";
const NOT_SURE: &str = "NekoServer is not sure which bay the failed drive is in, so it switched no light on. Find the drive by the serial number on its label.";
const NOT_ON: &str =
    "The light of the bay did not switch on. Find the drive by the serial number on its label.";
const NOT_OFF: &str = "The light did not switch off. NekoServer keeps trying.";
const OFF: &str = "The light is off.";
const NEVER_AGAIN: &str = "The light is off, and NekoServer does not offer it again. Find the drive by the serial number on its label.";
const THANKS: &str = "Good. NekoServer does not ask this again.";

/// A drive bay, by names that stay the same after a restart.
#[derive(Clone, Debug, PartialEq)]
pub struct Bay {
    kind: String,
    /// The enclosure's own id ("pci" for a port's light).
    enclosure: String,
    /// The slot's name in it, or the port's address.
    slot: String,
    /// The number a person can look for, when the hardware gives one.
    pub number: Option<u64>,
}
impl Bay {
    pub fn noted(v: &Value) -> Option<Bay> {
        let bay = Bay {
            kind: text(&v["kind"]).into(),
            enclosure: text(&v["enclosure"]).into(),
            slot: text(&v["slot"]).into(),
            number: v["number"].as_u64(),
        };
        [SES, NPEM].contains(&bay.kind.as_str()).then_some(bay)
    }
    pub fn to_note(&self) -> Value {
        json!({"kind": self.kind, "enclosure": self.enclosure, "slot": self.slot,
            "number": self.number})
    }
    /// The same bay. The number is only for people: an empty port may not give it.
    fn same(&self, other: &Bay) -> bool {
        (&self.kind, &self.enclosure, &self.slot) == (&other.kind, &other.enclosure, &other.slot)
    }
}
/// A bay with a light, and the disk in it now (its kernel name).
#[derive(Clone, Debug)]
pub struct Light {
    bay: Bay,
    file: PathBuf,
    disk: Option<String>,
}
impl Light {
    /// Whether it is on; None when it cannot be read.
    fn is_on(&self) -> Option<bool> {
        Some(line(&self.file)?.parse::<u64>().ok()? > 0)
    }
    fn switch(&self, on: bool) -> std::io::Result<()> {
        let mut file = fs::OpenOptions::new().write(true).open(&self.file)?;
        file.write_all(if on { b"1" } else { b"0" })
    }
}

/// Where Linux shows the bays, and where the control service keeps its two files.
#[derive(Clone)]
pub struct Places {
    enclosures: PathBuf,
    leds: PathBuf,
    pci_slots: PathBuf,
    block: PathBuf,
    by_id: PathBuf,
    state: PathBuf,
}
impl Default for Places {
    fn default() -> Self {
        Places {
            enclosures: "/sys/class/enclosure".into(),
            leds: "/sys/class/leds".into(),
            pci_slots: "/sys/bus/pci/slots".into(),
            block: "/sys/block".into(),
            by_id: "/dev/disk/by-id".into(),
            state: "/etc/nekoserver-control".into(),
        }
    }
}
impl Places {
    fn read(&self, name: &str) -> Value {
        let found = common::json(&self.state.join(name), RECORD_LIMIT);
        if found["format"] == FORMAT {
            found
        } else {
            Value::Null
        }
    }
    fn write(&self, name: &str, mut value: Value) -> Result<()> {
        value["format"] = json!(FORMAT);
        common::atomic_json(&self.state.join(name), &value)
    }
}

/// The lights of every bay here, and what is known of them.
pub struct Lights {
    found: Vec<Light>,
    record: Value,
    blinking: Value,
    /// The stable name of each connected disk, by its kernel name.
    names: std::collections::BTreeMap<String, String>,
}
impl Lights {
    pub fn here(places: &Places) -> Lights {
        let mut found = enclosure_lights(places);
        found.extend(port_lights(places));
        Lights {
            found,
            record: places.read(RECORD),
            blinking: places.read(BLINKING),
            names: crate::drives::by_id(&places.by_id),
        }
    }
    /// The one light of this bay. Two that look the same are no answer.
    fn of(&self, bay: &Bay) -> Option<&Light> {
        let mut same = self.found.iter().filter(|light| light.bay.same(bay));
        same.next().filter(|_| same.next().is_none())
    }
    fn listed(&self, list: &str, bay: &Bay) -> bool {
        let bays = self.record[list].as_array().into_iter().flatten();
        bays.filter_map(Bay::noted).any(|known| known.same(bay))
    }
    /// The bay the disk `dev` is in, when its light answered.
    pub fn bay_of(&self, dev: &str) -> Option<Bay> {
        let mut with_it = self
            .found
            .iter()
            .filter(|light| light.disk.as_deref() == Some(dev));
        let light = with_it.next().filter(|_| with_it.next().is_none())?;
        self.listed("answered", &light.bay)
            .then(|| light.bay.clone())
    }
    /// Somebody looked, and saw no light: it is never offered again on this server.
    fn unseen(&self) -> bool {
        self.record["seen"] == false
    }
    /// The disk in this bay is `drive`.
    fn holds(&self, light: &Light, drive: &Drive) -> bool {
        let name = light.disk.as_ref().and_then(|disk| self.names.get(disk));
        name.is_some_and(|name| !drive.by_id.is_empty() && *name == drive.by_id)
    }
    /// The light to find `failed` by, while it is sure that it points at that drive: its bay
    /// is there, no other drive is in it, and each of the mirror's `others` is still in the
    /// bay it was noted in. If one moved, somebody changed the drives.
    fn light_for(&self, failed: &Drive, others: &[&Drive]) -> Option<&Light> {
        if self.unseen() {
            return None;
        }
        let light = self.of(failed.bay.as_ref()?)?;
        let free = light.disk.is_none() || self.holds(light, failed);
        let in_place = |drive: &&Drive| match &drive.bay {
            Some(bay) => self.of(bay).is_some_and(|there| self.holds(there, drive)),
            None => true,
        };
        (free && others.iter().all(in_place)).then_some(light)
    }
    /// The light of the one failed drive in a mirror's row (known_drives.rs name_row).
    fn light_of(&self, row: &Value, note: &Value) -> Option<&Light> {
        let [failed] = row["failed"].as_array()?.as_slice() else {
            return None;
        };
        let failed = Drive::noted(failed);
        let members = known_drives::members_of(note, text(&row["known_as"]));
        let known = members.iter().map(|m| &m.drive).find(|d| d.same(&failed))?;
        let others: Vec<&Drive> = members
            .iter()
            .map(|m| &m.drive)
            .filter(|d| !d.same(&failed))
            .collect();
        self.light_for(known, &others)
    }
    /// The mirror's row with the bay of its failed drive, when its light may be offered:
    /// whether it is on now, and whether to ask if somebody sees it.
    pub fn offer(&self, row: &mut Value, note: &Value, now: f64) {
        let Some(light) = self.light_of(row, note) else {
            return;
        };
        let on = self.blinking["array"] == row["id"]
            && self.blinking["until"].as_f64().is_some_and(|at| now < at);
        row["blink"] = json!({"number": light.bay.number, "on": on,
            "ask": self.record["seen"] != true});
    }
}

/// The lights of drive enclosures. Two enclosures with one id cannot be told apart, so
/// neither counts.
fn enclosure_lights(places: &Places) -> Vec<Light> {
    let folders: Vec<(PathBuf, String)> = names_in(&places.enclosures)
        .iter()
        .map(|name| places.enclosures.join(name))
        .filter_map(|folder| Some((folder.clone(), line(&folder.join("id"))?)))
        .collect();
    let alone = |id: &str| folders.iter().filter(|(_, other)| other == id).count() == 1;
    let nothing = |id: &str| id.trim_start_matches("0x").trim_matches('0').is_empty();
    folders
        .iter()
        .filter(|(_, id)| !nothing(id) && alone(id))
        .flat_map(|(folder, id)| {
            names_in(folder)
                .into_iter()
                .filter_map(move |slot| enclosure_light(&folder.join(&slot), id, &slot))
        })
        .collect()
}
fn enclosure_light(at: &Path, enclosure: &str, slot: &str) -> Option<Light> {
    let kind = line(&at.join("type"))?;
    let file = at.join("locate");
    // "device" or "array device": the enclosure's fans and power supplies are no bays.
    let a_bay = kind.split_whitespace().last() == Some("device");
    if !a_bay || !file.exists() {
        return None;
    }
    let number = line(&at.join("slot")).and_then(|n| n.parse().ok());
    Some(Light {
        bay: Bay {
            kind: SES.into(),
            enclosure: enclosure.into(),
            slot: slot.into(),
            number: number.or_else(|| last_number(slot)),
        },
        file,
        disk: names_in(&at.join("device/block")).into_iter().next(),
    })
}
/// The number a slot's name ends with: 3 for "Slot 03".
fn last_number(name: &str) -> Option<u64> {
    let start = name.trim_end_matches(|c: char| c.is_ascii_digit()).len();
    name[start..].parse().ok()
}
/// The lights of PCI Express ports that have an NVMe drive below them, or had one: the
/// light belongs to the port, so it stays when the drive is gone.
fn port_lights(places: &Places) -> Vec<Light> {
    let drives: Vec<(String, String, String)> = names_in(&places.block)
        .into_iter()
        .filter_map(|disk| {
            let (port, drive) = port_of(&places.block.join(&disk))?;
            Some((port, drive, disk))
        })
        .collect();
    names_in(&places.leds)
        .iter()
        .filter_map(|led| {
            let port = led.strip_suffix(NPEM_LIGHT)?;
            let below = drives.iter().find(|(above, ..)| above == port);
            Some(Light {
                bay: Bay {
                    kind: NPEM.into(),
                    enclosure: "pci".into(),
                    slot: port.into(),
                    number: below.and_then(|(_, drive, _)| slot_number(places, drive)),
                },
                file: places.leds.join(led).join("brightness"),
                disk: below.map(|(.., disk)| disk.clone()),
            })
        })
        .collect()
}
/// The PCI addresses of the port a disk is on and of the drive itself, for an NVMe disk.
fn port_of(block: &Path) -> Option<(String, String)> {
    let name = block.file_name()?.to_string_lossy().into_owned();
    let real = fs::canonicalize(block).ok()?;
    let parts: Vec<String> = real
        .iter()
        .map(|part| part.to_string_lossy().into_owned())
        .collect();
    let drive = parts.iter().rposition(|part| is_pci_address(part))?;
    let port = parts.get(drive.checked_sub(1)?)?;
    (name.starts_with("nvme") && is_pci_address(port)).then(|| (port.clone(), parts[drive].clone()))
}
/// "0000:65:00.0": domain, bus, device and function.
fn is_pci_address(part: &str) -> bool {
    let hex = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit());
    let Some((address, function)) = part.rsplit_once('.') else {
        return false;
    };
    let fields: Vec<&str> = address.split(':').collect();
    fields.len() == 3 && hex(function) && fields.iter().all(|field| hex(field))
}
/// The number of the slot the drive at this address is in, as the hardware gives it.
fn slot_number(places: &Places, drive: &str) -> Option<u64> {
    let (device, _) = drive.rsplit_once('.')?;
    let slots = names_in(&places.pci_slots);
    let slot = slots.iter().find(|slot| {
        line(&places.pci_slots.join(slot).join("address")).as_deref() == Some(device)
    })?;
    slot.parse().ok()
}

/// The control service's part: it switches the lights, and nothing else does.
pub struct Blinker {
    places: Places,
    status: PathBuf,
    note: PathBuf,
    /// One change of a light at a time.
    one: Mutex<()>,
}
impl Default for Blinker {
    fn default() -> Self {
        Blinker::new(
            Places::default(),
            assist::STATUS.into(),
            known_drives::NOTE.into(),
        )
    }
}
impl Blinker {
    pub fn new(places: Places, status: PathBuf, note: PathBuf) -> Self {
        Blinker {
            places,
            status,
            note,
            one: Mutex::new(()),
        }
    }
    /// One that finds no bay and no file, for tests of the rest of the control service.
    #[cfg(test)]
    pub fn nowhere() -> Self {
        let nothing = PathBuf::from("/nonexistent");
        let places = Places {
            enclosures: nothing.clone(),
            leds: nothing.clone(),
            pci_slots: nothing.clone(),
            block: nothing.clone(),
            by_id: nothing.clone(),
            state: nothing.clone(),
        };
        Blinker::new(places, nothing.clone(), nothing)
    }
    fn alone(&self) -> MutexGuard<'_, ()> {
        self.one.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// A request of the page (the PIN is already checked).
    pub fn answer(&self, op: &str, request: &Value) -> Value {
        let _one = self.alone();
        match op {
            BLINK => self.start(text(&request["array"]), common::now()),
            BLINK_STOP => self.stopped(OFF),
            BLINK_SEEN => match request["seen"].as_bool() {
                Some(seen) => self.seen(seen),
                None => refuse(
                    "E42",
                    "Did you see the light? Reload the page and try again.",
                ),
            },
            _ => refuse(
                "E42",
                "This request is not supported. Reload the page and try again.",
            ),
        }
    }
    /// The mirror's row in the collector's last reading, when that is recent.
    fn row(&self, array: &str, now: f64) -> Option<Value> {
        let status = common::json(&self.status, STATUS_LIMIT);
        let late = status["late_after"].as_f64()?;
        let recent = now - status["generated_at"].as_f64()? <= late;
        let mut rows = status["arrays"].as_array()?.iter();
        rows.find(|row| recent && !array.is_empty() && row["id"] == array)
            .cloned()
    }
    fn start(&self, array: &str, now: f64) -> Value {
        // One light at a time: another one that is on goes off first.
        if self.put_out().is_err() {
            return refuse("E46", NOT_OFF);
        }
        let lights = Lights::here(&self.places);
        let note = known_drives::read_note(&self.note);
        let row = self.row(array, now).unwrap_or(Value::Null);
        let Some(light) = lights.light_of(&row, &note) else {
            return refuse("E47", NOT_SURE);
        };
        let failed = &row["failed"][0]["by_id"];
        let on = self
            .remember(
                &light.bay,
                json!({"array": array, "failed": failed, "until": now + BLINK_SECONDS}),
            )
            .and_then(|()| light.switch(true).map_err(Into::into));
        if on.is_err() || light.is_on() != Some(true) {
            let _ = self.put_out();
            return refuse("E46", NOT_ON);
        }
        let said = match light.bay.number {
            Some(number) => filled(BLINKS, &[("number", &number)]),
            None => BLINKS_UNNUMBERED.into(),
        };
        json!({"ok": true, "message": said})
    }
    /// Noted before a light is switched on, so one that a power cut leaves on is switched
    /// off at the next start: later it could point at the wrong drive.
    fn remember(&self, bay: &Bay, mut what: Value) -> Result<()> {
        what["bay"] = bay.to_note();
        self.places.write(BLINKING, what)
    }
    /// The light that is on switched off, and its note removed. A bay that is gone needs
    /// nothing; a light that refuses keeps its note, and is tried again.
    fn put_out(&self) -> Result<()> {
        let lights = Lights::here(&self.places);
        if let Some(light) = Bay::noted(&lights.blinking["bay"]).and_then(|bay| lights.of(&bay)) {
            light.switch(false)?;
        }
        match fs::remove_file(self.places.state.join(BLINKING)) {
            Err(why) if why.kind() != std::io::ErrorKind::NotFound => Err(why.into()),
            _ => Ok(()),
        }
    }
    fn stopped(&self, said: &str) -> Value {
        match self.put_out() {
            Ok(()) => json!({"ok": true, "message": said}),
            Err(_) => refuse("E46", NOT_OFF),
        }
    }
    fn seen(&self, seen: bool) -> Value {
        let mut record = self.places.read(RECORD);
        record["seen"] = json!(seen);
        if self.places.write(RECORD, record).is_err() {
            return refuse("E46", crate::serve::error_message("E46"));
        }
        if seen {
            json!({"ok": true, "message": THANKS})
        } else {
            self.stopped(NEVER_AGAIN)
        }
    }
    /// The service starts or ends: no light stays on.
    pub fn end(&self) {
        let _one = self.alone();
        if let Err(why) = self.put_out() {
            eprintln!("The light of a drive bay could not be switched off: {why}");
        }
    }

    /// Every few seconds: a light that is done switched off, and bays tried that are new.
    pub fn look_after(&self) {
        let _one = self.alone();
        let blinking = self.places.read(BLINKING);
        if !blinking.is_object() {
            self.try_new_bays(TRY);
        } else if self.over(&blinking, common::now()) {
            if let Err(why) = self.put_out() {
                eprintln!("The light of a drive bay could not be switched off: {why}");
            }
        }
    }
    /// Its time is over (or the clock was changed), or the mirror is not waiting for a new
    /// drive in place of this one any more.
    fn over(&self, blinking: &Value, now: f64) -> bool {
        let left = blinking["until"].as_f64().unwrap_or(0.0) - now;
        if left <= 0.0 || left > BLINK_SECONDS {
            return true;
        }
        self.row(text(&blinking["array"]), now).is_some_and(|row| {
            row["status"] != "degraded" || row["failed"][0]["by_id"] != blinking["failed"]
        })
    }
    /// The bays of the noted mirrors' drives, each tried once: it blinks for a moment, and
    /// counts when its light reads back as on.
    fn try_new_bays(&self, wait: Duration) {
        let lights = Lights::here(&self.places);
        if lights.found.is_empty() || lights.unseen() {
            return;
        }
        let note = known_drives::read_note(&self.note);
        let in_mirrors: BTreeSet<String> = note["arrays"]
            .as_object()
            .into_iter()
            .flat_map(|arrays| arrays.keys())
            .flat_map(|key| known_drives::members_of(&note, key))
            .map(|member| member.drive.by_id)
            .collect();
        for light in &lights.found {
            let name = light.disk.as_ref().and_then(|disk| lights.names.get(disk));
            let tried = ["answered", "silent"]
                .iter()
                .any(|list| lights.listed(list, &light.bay));
            if tried || !name.is_some_and(|name| in_mirrors.contains(name)) {
                continue;
            }
            if let Err(why) = self.try_bay(light, wait) {
                eprintln!("The light of a drive bay could not be tried: {why}");
            }
        }
    }
    fn try_bay(&self, light: &Light, wait: Duration) -> Result<()> {
        // Somebody else let it blink: it is theirs, and is tried another time.
        if light.is_on() == Some(true) {
            return Ok(());
        }
        self.remember(&light.bay, json!({}))?;
        let switched = light.switch(true).is_ok();
        thread::sleep(wait);
        let answered = switched && light.is_on() == Some(true);
        self.put_out()?;
        let mut record = self.places.read(RECORD);
        let list = if answered { "answered" } else { "silent" };
        let mut bays = record[list].as_array().cloned().unwrap_or_default();
        bays.push(light.bay.to_note());
        record[list] = json!(bays);
        self.places.write(RECORD, record)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    const PORT: &str = "0000:64:00.0";

    fn write(path: &Path, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    /// A made-up /sys with an enclosure of two bays (sda and sdb), and the control service's
    /// folder. The files are plain ones, so a light that is switched reads back.
    struct Machine {
        root: PathBuf,
        blinker: Blinker,
    }
    impl Machine {
        fn new(name: &str) -> Machine {
            let root =
                crate::testkit::temp_dir().join(format!("neko-bays-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            let places = Places {
                enclosures: root.join("enclosure"),
                leds: root.join("leds"),
                pci_slots: root.join("slots"),
                block: root.join("block"),
                by_id: root.join("by-id"),
                state: root.join("state"),
            };
            for folder in [&places.block, &places.by_id, &places.state] {
                fs::create_dir_all(folder).unwrap();
            }
            write(&root.join("enclosure/2:0:0:0/id"), "0x500304801e6a7c3f\n");
            let machine = Machine {
                blinker: Blinker::new(places, root.join("status.json"), root.join("known.json")),
                root,
            };
            for (n, (slot, dev)) in [("Slot 03", "sda"), ("Slot 04", "sdb")].iter().enumerate() {
                write(&machine.bay(slot).join("type"), "device\n");
                write(&machine.bay(slot).join("locate"), "0\n");
                machine.put(slot, dev);
                machine.name(dev, &format!("ata-{n}"));
            }
            machine
        }
        fn bay(&self, slot: &str) -> PathBuf {
            self.root.join("enclosure/2:0:0:0").join(slot)
        }
        fn put(&self, slot: &str, dev: &str) {
            fs::create_dir_all(self.bay(slot).join("device/block").join(dev)).unwrap();
        }
        fn take(&self, slot: &str) {
            fs::remove_dir_all(self.bay(slot).join("device")).unwrap();
        }
        fn name(&self, dev: &str, by_id: &str) {
            symlink(format!("../../{dev}"), self.root.join("by-id").join(by_id)).unwrap();
        }
        fn is_on(&self, slot: &str) -> bool {
            fs::read_to_string(self.bay(slot).join("locate"))
                .unwrap()
                .trim()
                == "1"
        }
        fn lights(&self) -> Lights {
            Lights::here(&self.blinker.places)
        }
        /// The mirror of both drives noted, with the bays that answered.
        fn note(&self) {
            let lights = self.lights();
            let member = |dev: &str, by_id: &str| json!({"by_id": by_id, "serial": by_id, "bay": lights.bay_of(dev).map(|b| b.to_note())});
            let members = [member("sda", "ata-0"), member("sdb", "ata-1")];
            write(
                &self.root.join("known.json"),
                &json!({"format": "neko-known-drives-v1", "drives": {},
                    "arrays": {"md:1": {"members": members}}})
                .to_string(),
            );
        }
        /// The collector's reading of the mirror, with sda failed.
        fn status(&self, status: &str) {
            write(
                &self.root.join("status.json"),
                &json!({"generated_at": common::now(), "late_after": 180, "arrays": [
                    {"id": "md-md0", "known_as": "md:1", "status": status,
                     "failed": [{"by_id": "ata-0", "serial": "ata-0"}]}]})
                .to_string(),
            );
        }
        fn ask(&self, op: &str, more: Value) -> Value {
            let mut request = json!({"array": "md-md0"});
            for (key, value) in more.as_object().unwrap() {
                request[key] = value.clone();
            }
            self.blinker.answer(op, &request)
        }
        /// Ready to blink: both bays tried, noted, and sda failed.
        fn ready(name: &str) -> Machine {
            let machine = Machine::new(name);
            machine.note();
            machine.blinker.try_new_bays(Duration::ZERO);
            machine.note();
            machine.status("degraded");
            machine
        }
    }
    impl Drop for Machine {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    #[test]
    fn a_light_counts_only_after_it_answered_and_is_tried_once() {
        let machine = Machine::new("answers");
        // The second bay takes the order and never says that it is on.
        fs::remove_file(machine.bay("Slot 04").join("locate")).unwrap();
        symlink("/dev/null", machine.bay("Slot 04").join("locate")).unwrap();
        machine.blinker.try_new_bays(Duration::ZERO);
        assert!(
            machine.lights().bay_of("sda").is_none(),
            "no mirror is noted yet"
        );
        machine.note();
        machine.blinker.try_new_bays(Duration::ZERO);
        let lights = machine.lights();
        assert_eq!(lights.bay_of("sda").unwrap().number, Some(3));
        assert!(lights.bay_of("sdb").is_none());
        assert!(!machine.is_on("Slot 03"));
        let record = machine.blinker.places.read(RECORD);
        assert_eq!(record["silent"][0]["slot"], "Slot 04");
        machine.blinker.try_new_bays(Duration::ZERO);
        assert_eq!(machine.blinker.places.read(RECORD), record);
        assert!(!machine.root.join("state").join(BLINKING).exists());
    }
    #[test]
    fn the_failed_drives_bay_blinks_until_it_is_stopped() {
        let machine = Machine::ready("blink");
        let said = machine.ask(BLINK, json!({}));
        assert_eq!(said["ok"], true, "{said}");
        assert_eq!(
            said["message"],
            "The light of bay 3 is blinking. It stops by itself after 30 minutes."
        );
        assert!(machine.is_on("Slot 03") && !machine.is_on("Slot 04"));
        let mut row = common::json(&machine.root.join("status.json"), 9_000)["arrays"][0].clone();
        let note = known_drives::read_note(&machine.root.join("known.json"));
        machine.lights().offer(&mut row, &note, common::now());
        assert_eq!(row["blink"], json!({"number": 3, "on": true, "ask": true}));
        assert_eq!(machine.ask(BLINK_STOP, json!({}))["ok"], true);
        assert!(!machine.is_on("Slot 03"));
        // Seen: never asked again. Not seen: off, and never offered again.
        assert_eq!(machine.ask(BLINK_SEEN, json!({"seen": true}))["ok"], true);
        machine.ask(BLINK, json!({}));
        assert_eq!(machine.ask(BLINK_SEEN, json!({"seen": false}))["ok"], true);
        assert!(!machine.is_on("Slot 03"));
        assert_eq!(machine.ask(BLINK, json!({}))["error"], "E47");
        assert_eq!(
            machine.ask(BLINK_SEEN, json!({"seen": "no"}))["error"],
            "E42"
        );
    }
    #[test]
    fn no_light_is_switched_on_while_it_could_point_at_another_drive() {
        // Another drive is in the failed one's bay.
        let machine = Machine::ready("other");
        machine.take("Slot 03");
        machine.put("Slot 03", "sdc");
        machine.name("sdc", "ata-9");
        assert_eq!(machine.ask(BLINK, json!({}))["error"], "E47");
        // The bay is empty: the drive was taken out, and the bay is still its own.
        machine.take("Slot 03");
        assert_eq!(machine.ask(BLINK, json!({}))["ok"], true);
        // The drive that works is not in its bay any more: somebody changed the drives.
        machine.take("Slot 04");
        assert_eq!(machine.ask(BLINK, json!({}))["error"], "E47");
        assert!(
            !machine.is_on("Slot 03"),
            "the light that was on went off first"
        );
        // A mirror the collector does not list, and one with an old reading.
        let machine = Machine::ready("unlisted");
        assert_eq!(
            machine.ask(BLINK, json!({"array": "md-md9"}))["error"],
            "E47"
        );
        write(&machine.root.join("status.json"), "{}");
        assert_eq!(machine.ask(BLINK, json!({}))["error"], "E47");
        // Two enclosures with one id.
        let machine = Machine::ready("twins");
        write(
            &machine.root.join("enclosure/3:0:0:0/id"),
            "0x500304801e6a7c3f\n",
        );
        assert_eq!(machine.ask(BLINK, json!({}))["error"], "E47");
    }
    #[test]
    fn a_light_goes_off_by_itself() {
        let machine = Machine::ready("off");
        machine.ask(BLINK, json!({}));
        machine.blinker.look_after();
        assert!(machine.is_on("Slot 03"), "it still waits for a new drive");
        // A rebuild has started.
        machine.status("rebuilding");
        machine.blinker.look_after();
        assert!(!machine.is_on("Slot 03"));
        // Its time is over, or the clock was put back.
        let blinking = |until: f64| json!({"array": "md-md0", "failed": "ata-0", "until": until});
        machine.status("degraded");
        assert!(!machine
            .blinker
            .over(&blinking(common::now() + 60.0), common::now()));
        assert!(machine.blinker.over(&blinking(1000.0), 1000.0));
        assert!(machine.blinker.over(&blinking(9000.0), 1000.0));
        // The server lost its power meanwhile: off at the next start.
        machine.ask(BLINK, json!({}));
        machine.blinker.end();
        assert!(!machine.is_on("Slot 03"));
        assert!(!machine.root.join("state").join(BLINKING).exists());
    }
    #[test]
    fn a_ports_light_is_found_by_the_drive_below_it() {
        let machine = Machine::new("port");
        let drive = machine
            .root
            .join("devices/pci0000:60")
            .join(PORT)
            .join("0000:65:00.0/nvme/nvme0/nvme0n1");
        fs::create_dir_all(&drive).unwrap();
        symlink(&drive, machine.root.join("block/nvme0n1")).unwrap();
        write(&machine.root.join("slots/7/address"), "0000:65:00\n");
        write(
            &machine
                .root
                .join(format!("leds/{PORT}{NPEM_LIGHT}/brightness")),
            "0\n",
        );
        let lights = port_lights(&machine.blinker.places);
        assert_eq!(lights.len(), 1);
        assert_eq!(lights[0].disk.as_deref(), Some("nvme0n1"));
        assert_eq!(
            (lights[0].bay.slot.as_str(), lights[0].bay.number),
            (PORT, Some(7))
        );
        // The light stays when the drive is gone, and is still the same bay.
        fs::remove_dir_all(machine.root.join("devices")).unwrap();
        let empty = port_lights(&machine.blinker.places);
        assert_eq!(empty[0].disk, None);
        assert!(empty[0].bay.same(&lights[0].bay));
    }
    #[test]
    fn addresses_and_numbers_are_read_strictly() {
        assert!(is_pci_address("0000:65:00.0") && is_pci_address("10000:01:00.0"));
        for part in ["nvme0", "pci0000:60", "0000:65:00", "a.b", ""] {
            assert!(!is_pci_address(part), "{part}");
        }
        assert_eq!(last_number("Slot 03"), Some(3));
        assert_eq!(last_number("ArrayDevice"), None);
    }
}
