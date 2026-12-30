//! The drives this server knows by name: the make, size and serial number of each, noted
//! while they work, so that a mirror that loses one can say which.
//!
//! The note (NOTE) is on the system drive, because it must be there when the apps drive is
//! the one that is gone. `arrays` holds each mirror's drives, by the mirror's own identity
//! (never "md0", which can change), and `drives` the disks under each drive of the
//! settings. A mirror's entry only changes while the mirror is whole, so neither a lost
//! drive nor a rebuild can write over the name of the one that failed.
use crate::{
    array_health::{line, FINE},
    bays::{self, Bay},
    common::{self, Result},
    mirror_words,
};
use regex::Regex;
use serde_json::{json, Map, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
};

/// The note. Its folder is the collector's own (systemd's StateDirectory).
pub const NOTE: &str = "/var/lib/nekoserver-drives/known.json";
const FORMAT: &str = "neko-known-drives-v1";
/// Far more than KEPT_ARRAYS mirrors and every drive of a server take.
const READ_LIMIT: usize = 1_000_000;
/// The most mirrors kept, those seen whole last first.
const KEPT_ARRAYS: usize = 20;
/// How old an entry's date may get before the note is written again for the date alone.
const DATE_EVERY: f64 = 86_400.0;
/// The most devices one on top of another that are followed down to the disk (a partition,
/// an array, an encrypted volume, LVM ...).
const DEEPEST: usize = 10;
/// Btrfs's number for the new drive while `btrfs replace` fills it.
const REPLACE_TARGET: u64 = 0;
/// A mirror that runs without all of its drives, and one that is being filled again.
const LOST: [&str; 2] = ["degraded", "rebuilding"];

/// How a command is run: its exit code and what it said.
pub type Ask<'a> = &'a dyn Fn(&[&str]) -> (i32, String);

pub(crate) fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("").trim()
}
/// The names in a folder, sorted; none when it cannot be read.
pub(crate) fn names_in(folder: &Path) -> Vec<String> {
    let mut names: Vec<String> = fs::read_dir(folder)
        .into_iter()
        .flatten()
        .flatten()
        .map(|entry| entry.file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    names
}
fn last_part(path: &Path) -> Option<String> {
    Some(path.file_name()?.to_string_lossy().into_owned())
}

/// One disk, as it is known.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Drive {
    pub model: String,
    pub serial: String,
    pub size_bytes: u64,
    pub wwn: String,
    pub by_id: String,
    pub transport: String,
    /// The serial number may be the USB case's: the drive in it did not answer itself.
    pub case: bool,
    pub bay: Option<Bay>,
    /// The drive itself said who it is (smartctl), not only Linux. Not noted.
    pub told: bool,
    /// Its kernel name now, empty when it is not connected. Not noted: it changes.
    pub dev: String,
}
impl Drive {
    pub fn noted(v: &Value) -> Drive {
        Drive {
            model: text(&v["model"]).into(),
            serial: text(&v["serial"]).into(),
            size_bytes: v["size_bytes"].as_u64().unwrap_or(0),
            wwn: text(&v["wwn"]).into(),
            by_id: text(&v["by_id"]).into(),
            transport: text(&v["transport"]).into(),
            case: v["serial_from"] == "case",
            bay: Bay::noted(&v["bay"]),
            ..Drive::default()
        }
    }
    fn to_note(&self) -> Value {
        json!({"model": self.model, "serial": self.serial, "size_bytes": self.size_bytes,
            "wwn": self.wwn, "by_id": self.by_id, "transport": self.transport,
            "serial_from": if self.case { "case" } else { "drive" },
            "bay": self.bay.as_ref().map(Bay::to_note)})
    }
    /// The same drive: by the serial number it gives, or by its stable name, which holds the
    /// serial number as Linux reads it. Never by its kernel name.
    pub fn same(&self, other: &Drive) -> bool {
        let equal = |a: &str, b: &str| !a.is_empty() && a == b;
        equal(&self.serial, &other.serial) || equal(&self.by_id, &other.by_id)
    }
}

/// A drive noted as part of a mirror, and its place in it: Btrfs's device number, or the
/// slot of an mdadm array.
#[derive(Clone, Debug, PartialEq)]
pub struct Known {
    pub place: Option<u64>,
    pub drive: Drive,
}

/// The drives connected now, by their kernel names.
#[derive(Default)]
pub struct Connected(BTreeMap<String, Drive>);
impl Connected {
    /// From the disks as lsblk lists them (drives.rs) and what each said of itself with its
    /// health (`smart`: collect.rs's readings). `bay_of` knows the bay of a kernel name.
    pub fn of(disks: &[Value], smart: &Value, bay_of: &dyn Fn(&str) -> Option<Bay>) -> Connected {
        let named = |disk: &Value| {
            let mut drive = named_by(disk, smart);
            drive.bay = bay_of(&drive.dev);
            (drive.dev.clone(), drive)
        };
        Connected(disks.iter().map(named).collect())
    }
    /// The connected drive that is `drive`.
    fn find(&self, drive: &Drive) -> Option<&Drive> {
        self.0.values().find(|here| here.same(drive))
    }
}
/// The health reading of the disk with this stable name.
fn reading<'a>(smart: &'a Value, by_id: &str) -> Option<&'a Value> {
    let mut readings = smart.as_object()?.values();
    readings.find(|r| !by_id.is_empty() && r["drive"]["by_id"] == by_id)
}
/// Who a connected disk is: what it says itself, else what Linux read of it.
fn named_by(disk: &Value, smart: &Value) -> Drive {
    let by_id = text(&disk["by_id"]);
    let own = reading(smart, by_id).map(|r| &r["drive"]);
    let first = |key: &str| {
        let said = own.map_or("", |own| text(&own[key]));
        if said.is_empty() {
            text(&disk[key])
        } else {
            said
        }
        .to_string()
    };
    let transport = text(&disk["transport"]);
    Drive {
        model: first("model"),
        serial: first("serial"),
        size_bytes: own
            .and_then(|own| own["size_bytes"].as_u64())
            .or_else(|| disk["size_bytes"].as_u64())
            .unwrap_or(0),
        wwn: text(&disk["wwn"]).into(),
        by_id: by_id.into(),
        transport: transport.into(),
        case: transport == "usb" && own.is_none(),
        bay: None,
        told: own.is_some(),
        dev: text(&disk["dev"]).into(),
    }
}

/// Where Linux shows its devices (a test gives its own folders).
pub struct Places {
    block: PathBuf,
    btrfs: PathBuf,
    by_id: PathBuf,
    by_path: PathBuf,
}
impl Default for Places {
    fn default() -> Self {
        Places {
            block: "/sys/class/block".into(),
            btrfs: "/sys/fs/btrfs".into(),
            by_id: "/dev/disk/by-id".into(),
            by_path: "/dev/disk/by-path".into(),
        }
    }
}
impl Places {
    /// What a device lies on: a partition's disk, or the devices an array or a volume is
    /// made of. None for a disk.
    fn below(&self, name: &str) -> Vec<String> {
        let here = self.block.join(name);
        if here.join("partition").exists() {
            let whole = fs::canonicalize(&here).ok();
            let disk = whole.as_deref().and_then(Path::parent).and_then(last_part);
            return disk.into_iter().collect();
        }
        names_in(&here.join("slaves"))
    }
    /// The device `name` and all it lies on.
    fn all_under(&self, name: &str) -> BTreeSet<String> {
        let mut found = BTreeSet::new();
        let mut next = vec![name.to_string()];
        for _ in 0..DEEPEST {
            next.retain(|name| self.block.join(name).exists() && found.insert(name.clone()));
            next = next.iter().flat_map(|name| self.below(name)).collect();
        }
        found
    }
    fn disks_under(&self, name: &str) -> BTreeSet<String> {
        let mut found = self.all_under(name);
        found.retain(|name| self.below(name).is_empty());
        found
    }
    /// The one connected drive under a device. None when it lies on several, or is gone.
    pub fn drive_under(&self, connected: &Connected, name: &str) -> Option<Drive> {
        let disks = self.disks_under(name);
        let [disk] = disks.iter().collect::<Vec<_>>()[..] else {
            return None;
        };
        connected.0.get(disk).cloned()
    }
    fn encrypted(&self, name: &str) -> bool {
        let crypt = |name: &String| {
            line(&self.block.join(name).join("dm/uuid")).is_some_and(|id| id.starts_with("CRYPT-"))
        };
        self.all_under(name).iter().any(crypt)
    }
    /// The kernel name a device file leads to ("/dev/mapper/x" is "dm-3").
    fn kernel_name(&self, device: &str) -> Option<String> {
        last_part(&fs::canonicalize(device).unwrap_or_else(|_| device.into()))
    }
    /// Where a disk is connected, as Linux names the port.
    fn port(&self, dev: &str) -> Option<String> {
        names_in(&self.by_path)
            .into_iter()
            .filter(|name| !name.contains("-part"))
            .find(|name| leads_to(&self.by_path.join(name), dev))
    }
    /// An mdadm array's own identity: 32 digits, however the kernel or udev writes them.
    fn md_uuid(&self, name: &str) -> Option<String> {
        const LINK: &str = "md-uuid-";
        let linked = || {
            let names = names_in(&self.by_id).into_iter();
            names
                .filter(|link| link.starts_with(LINK))
                .find(|link| leads_to(&self.by_id.join(link), name))
                .map(|link| link[LINK.len()..].to_string())
        };
        let plain = |said: String| {
            let digits = said.chars().filter(char::is_ascii_hexdigit);
            let id: String = digits.map(|c| c.to_ascii_lowercase()).collect();
            (id.len() == 32 && id.chars().any(|c| c != '0')).then_some(id)
        };
        line(&self.block.join(name).join("md/uuid"))
            .and_then(plain)
            .or_else(|| linked().and_then(plain))
    }
    /// The devices of an open Btrfs filesystem: the ones that are there, and how many were
    /// taken out while it was open. Btrfs itself calls a drive missing only once the
    /// filesystem is opened without it.
    fn btrfs_devices(&self, uuid: &str) -> (Vec<String>, Vec<String>) {
        let folder = self.btrfs.join(uuid).join("devices");
        names_in(&folder)
            .into_iter()
            .partition(|name| folder.join(name).exists())
    }
}
fn leads_to(link: &Path, name: &str) -> bool {
    fs::read_link(link).is_ok_and(|to| last_part(&to).as_deref() == Some(name))
}
/// The drives of an open Btrfs filesystem that were taken out while it was open.
pub fn pulled_from_btrfs(uuid: &str) -> Vec<String> {
    Places::default().btrfs_devices(uuid).1
}

/// A mirror as Linux shows it now. A drive is None when it lies on several disks.
#[derive(Debug, Default)]
pub struct Array {
    /// The mirror's own identity: "md:<uuid>" or "btrfs:<uuid>".
    key: String,
    level: String,
    working: Vec<(Option<u64>, Option<Drive>)>,
    /// Listed by the array, but not used any more.
    faulty: Vec<Option<Drive>>,
    /// In the array and still being filled.
    filling: Vec<Drive>,
    /// How many drives the array says it lacks.
    lacks: usize,
    /// The Btrfs device numbers it calls missing.
    missing: Vec<u64>,
    /// Every Btrfs device number.
    ids: BTreeSet<u64>,
    /// A `btrfs replace` is at work: one working drive is new.
    replacing: bool,
    /// The array runs, if only on some of its drives.
    running: bool,
    /// Nothing missing, failed or being filled.
    whole: bool,
}

fn md_now(places: &Places, connected: &Connected, name: &str) -> Option<Array> {
    let md = places.block.join(name).join("md");
    let state = line(&md.join("array_state")).unwrap_or_default();
    let mut found = Array {
        key: format!("md:{}", places.md_uuid(name)?),
        level: line(&md.join("level")).unwrap_or_default(),
        running: !["inactive", "clear"].contains(&state.as_str()),
        ..Array::default()
    };
    for entry in names_in(&md) {
        if let Some(device) = entry.strip_prefix("dev-") {
            md_member(places, connected, &md.join(&entry), device, &mut found);
        }
    }
    let number = |file: &str| line(&md.join(file)).and_then(|n| n.parse::<usize>().ok());
    let drives = number("raid_disks").unwrap_or(0);
    let gone = drives.saturating_sub(found.working.len());
    // An array without copies counts no lost drive itself (no "degraded" file).
    found.lacks = number("degraded").unwrap_or(gone);
    let action = line(&md.join("sync_action")).unwrap_or_else(|| "idle".into());
    found.whole = FINE.contains(&state.as_str())
        && ["idle", "check"].contains(&action.as_str())
        && drives > 0
        && gone == 0
        && found.lacks == 0
        && found.faulty.is_empty();
    Some(found)
}
/// One member of an mdadm array (its folder `at` in /sys), put where it belongs in `found`.
/// A spare that waits has no slot, and counts for nothing.
fn md_member(places: &Places, connected: &Connected, at: &Path, device: &str, found: &mut Array) {
    let states = line(&at.join("state")).unwrap_or_default();
    let is = |word: &str| states.split(',').any(|state| state.trim() == word);
    let slot = line(&at.join("slot")).and_then(|slot| slot.parse().ok());
    let drive = places.drive_under(connected, device);
    if is("faulty") {
        found.faulty.push(drive);
    } else if is("in_sync") {
        if places.block.join(device).exists() {
            found.working.push((slot, drive));
        }
    } else if slot.is_some() {
        found.filling.extend(drive);
    }
}
fn btrfs_now(places: &Places, connected: &Connected, uuid: &str) -> Array {
    let (here, pulled) = places.btrfs_devices(uuid);
    let working = |name: &String| (None, places.drive_under(connected, name));
    let mut found = Array {
        key: format!("btrfs:{uuid}"),
        working: here.iter().map(working).collect(),
        running: true,
        ..Array::default()
    };
    let info = places.btrfs.join(uuid).join("devinfo");
    for id in names_in(&info).iter().filter_map(|id| id.parse().ok()) {
        if id == REPLACE_TARGET {
            found.replacing = true;
            continue;
        }
        found.ids.insert(id);
        if line(&info.join(id.to_string()).join("missing")).as_deref() == Some("1") {
            found.missing.push(id);
        }
    }
    found.lacks = found.missing.len() + pulled.len();
    found.whole = !found.replacing
        && found.lacks == 0
        && found.ids.len() > 1
        && found.working.len() == found.ids.len();
    found
}

/// Why no failed drive is named.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Unsure {
    /// The mirror's drives were never noted while it was whole.
    NoNote,
    /// Two of its drives give the same serial number, or one gives none.
    Serials,
    /// The mirror is not the one that was noted.
    Changed,
    /// The mirror does not run.
    NotRunning,
    /// The drive that was gone is back in the mirror, and is being filled.
    Returning,
}
impl Unsure {
    /// The code the page and the sentences go by. A drive that is back needs neither.
    fn code(self) -> Option<&'static str> {
        match self {
            Unsure::NoNote => Some("no_note"),
            Unsure::Serials => Some("serials"),
            Unsure::Changed => Some("changed"),
            Unsure::NotRunning => Some("not_running"),
            Unsure::Returning => None,
        }
    }
}
/// Whether two of these drives cannot be told apart, or one says nothing of who it is.
fn alike(drives: &[&Drive]) -> bool {
    drives.iter().enumerate().any(|(n, drive)| {
        (drive.serial.is_empty() && drive.by_id.is_empty())
            || drives[..n].iter().any(|other| other.same(drive))
    })
}
/// Whether `drive` is one of these.
fn among(drive: &Drive, drives: &[&Drive]) -> bool {
    drives.iter().any(|other| other.same(drive))
}
/// The drives of a mirror that failed: the ones noted while it was whole that do not work
/// in it now. A person takes out what is named here, so every doubt ends in Unsure.
pub fn failed_members(
    remembered: &[Known],
    live: &Array,
) -> std::result::Result<Vec<Drive>, Unsure> {
    if !live.running {
        return Err(Unsure::NotRunning);
    }
    if remembered.is_empty() {
        return Err(Unsure::NoNote);
    }
    let working: Option<Vec<&Drive>> = live.working.iter().map(|(_, d)| d.as_ref()).collect();
    let working = working.ok_or(Unsure::Serials)?;
    let known: Vec<&Drive> = remembered.iter().map(|k| &k.drive).collect();
    if alike(&known) || alike(&working) {
        return Err(Unsure::Serials);
    }
    if live.lacks == 0 {
        return replaced_by_a_spare(&live.faulty, &known, &working);
    }
    let strangers = working.iter().filter(|w| !among(w, &known)).count();
    let failed: Vec<&Known> = remembered
        .iter()
        .filter(|k| !among(&k.drive, &working))
        .collect();
    let called_missing = |id: &u64| failed.iter().any(|k| k.place == Some(*id));
    if strangers > usize::from(live.replacing)
        || failed.len() != live.lacks
        || !live.missing.iter().all(called_missing)
    {
        return Err(Unsure::Changed);
    }
    let filling: Vec<&Drive> = live.filling.iter().collect();
    if failed.iter().any(|k| among(&k.drive, &filling)) {
        return Err(Unsure::Returning);
    }
    Ok(failed.into_iter().map(|k| k.drive.clone()).collect())
}
/// The failed drives of an array whose spare drive has taken over: nothing is missing any
/// more, but the array still lists the ones that failed.
fn replaced_by_a_spare(
    faulty: &[Option<Drive>],
    known: &[&Drive],
    working: &[&Drive],
) -> std::result::Result<Vec<Drive>, Unsure> {
    let failed: Option<Vec<Drive>> = faulty.iter().cloned().collect();
    let failed = failed.ok_or(Unsure::Changed)?;
    let sure = |drive: &Drive| among(drive, known) && !among(drive, working);
    if failed.is_empty() || !failed.iter().all(sure) {
        return Err(Unsure::Changed);
    }
    Ok(failed)
}

/// What this server knew of its drives before this reading, or an empty note when there is
/// none that can be read: a damaged one is as good as none, and is written anew.
pub fn read_note(path: &Path) -> Value {
    let found = common::json(path, READ_LIMIT);
    if found["format"] == FORMAT && found["arrays"].is_object() && found["drives"].is_object() {
        found
    } else {
        json!({"format": FORMAT, "arrays": {}, "drives": {}})
    }
}
/// The drives noted in a list of the note (a mirror's members, the disks under a drive).
fn known_in(rows: &Value) -> Vec<Known> {
    let place = |row: &Value| row["slot"].as_u64().or_else(|| row["devid"].as_u64());
    rows.as_array()
        .into_iter()
        .flatten()
        .map(|row| Known {
            place: place(row),
            drive: Drive::noted(row),
        })
        .collect()
}
/// The drives noted of the mirror `key`.
pub fn members_of(note: &Value, key: &str) -> Vec<Known> {
    known_in(&note["arrays"][key]["members"])
}
/// A connected drive as it is noted. One that did not answer itself now (it sleeps) keeps
/// what it said before.
fn settled(now: &Drive, before: &[Known]) -> Drive {
    let same = before.iter().map(|k| &k.drive).find(|d| d.same(now));
    match same.filter(|_| !now.told) {
        Some(before) => Drive {
            model: before.model.clone(),
            serial: before.serial.clone(),
            size_bytes: before.size_bytes,
            case: before.case,
            ..now.clone()
        },
        None => now.clone(),
    }
}
/// `new` with its date `key`: the old one while nothing else changed and it is not a day
/// old, so the note is not written each minute.
fn dated(old: &Value, mut new: Value, key: &str, now: f64) -> Value {
    new[key] = old[key].clone();
    let fresh = old[key]
        .as_f64()
        .is_some_and(|at| at <= now && now - at < DATE_EVERY);
    if new != *old || !fresh {
        new[key] = json!(now as u64);
    }
    new
}

/// One reading of the collector, as this module needs it.
pub struct Found<'a> {
    pub cfg: &'a Value,
    /// The settings' drives that are open now (collect.rs storage).
    pub mounted: &'a [Value],
    /// The disks (drives.rs), and the health readings with what each drive said it is.
    pub disks: &'a [Value],
    pub smart: &'a Value,
    pub now: f64,
}
/// The mirrors' rows with their drives by name, and the note brought up to date. A note that
/// cannot be written never holds up the page.
pub fn name_and_note(rows: &mut Value, found: &Found) {
    let lights = bays::Lights::here(&bays::Places::default());
    let connected = Connected::of(found.disks, found.smart, &|dev| lights.bay_of(dev));
    let places = Places::default();
    let path = Path::new(NOTE);
    let mut note = read_note(path);
    let before = note.clone();
    let ask = |command: &[&str]| common::probe(command, 15);
    for row in rows.as_array_mut().into_iter().flatten() {
        read_mirror(row, &mut note, (&places, &connected), found, &ask);
        lights.offer(row, &note, found.now);
    }
    note_drives(&mut note, (&places, &connected), found);
    if note != before {
        if let Err(why) = save(path, &mut note) {
            eprintln!("The drives' names could not be noted: {why}");
        }
    }
}
fn save(path: &Path, note: &mut Value) -> Result<()> {
    if let Some(arrays) = note["arrays"].as_object_mut() {
        let mut dates: Vec<(u64, String)> = arrays
            .iter()
            .map(|(key, entry)| (entry["healthy_at"].as_u64().unwrap_or(0), key.clone()))
            .collect();
        dates.sort_by(|a, b| b.cmp(a));
        for (_, key) in dates.iter().skip(KEPT_ARRAYS) {
            arrays.remove(key);
        }
    }
    common::atomic_json(path, note)
}
/// One mirror: noted while it is whole, its drives named in its row.
fn read_mirror(
    row: &mut Value,
    note: &mut Value,
    (places, connected): (&Places, &Connected),
    found: &Found,
    ask: Ask,
) {
    let id = text(&row["id"]).to_string();
    let array = if let Some(name) = id.strip_prefix("md-") {
        md_now(places, connected, name)
    } else {
        id.strip_prefix("btrfs-")
            .map(|uuid| btrfs_now(places, connected, uuid))
    };
    // An array without an identity of its own cannot be noted, only shown as it is now.
    let Some(array) = array else {
        if LOST.contains(&text(&row["status"])) {
            row["unsure"] = json!(Unsure::NoNote.code());
        }
        return;
    };
    if array.whole {
        learn(note, &array, row, (places, connected), found, ask);
    }
    name_row(row, &array, note, (places, connected), found.smart);
}

/// The whole mirror `array` noted, when each of its drives is one connected disk.
fn learn(
    note: &mut Value,
    array: &Array,
    row: &Value,
    (places, connected): (&Places, &Connected),
    found: &Found,
    ask: Ask,
) {
    let old = note["arrays"][&array.key].clone();
    let before = known_in(&old["members"]);
    let learned = match array.key.strip_prefix("btrfs:") {
        None => md_members(array).map(|members| (array.level.clone(), members, "slot")),
        Some(uuid) => btrfs_noted(array, &old, &before, found.now)
            .or_else(|| {
                let mount = found.mounted.iter().find(|m| m["uuid"] == uuid)?;
                btrfs_asked(uuid, text(&mount["mount"]), (places, connected), ask)
            })
            .filter(|(_, members)| members.len() == array.ids.len())
            .map(|(level, members)| (level, members, "devid")),
    };
    let Some((level, members, place)) = learned else {
        return;
    };
    let members: Vec<Value> = members
        .iter()
        .map(|known| {
            let mut entry = settled(&known.drive, &before).to_note();
            entry[place] = json!(known.place);
            entry
        })
        .collect();
    let entry = json!({"level": level, "holds": row["holds"], "members": members});
    note["arrays"][&array.key] = dated(&old, entry, "healthy_at", found.now);
}
/// The members of a whole mdadm array, by slot. None when one is not one connected disk.
fn md_members(array: &Array) -> Option<Vec<Known>> {
    let known = |(place, drive): &(Option<u64>, Option<Drive>)| {
        Some(Known {
            place: *place,
            drive: drive.clone()?,
        })
    };
    let mut members: Vec<Known> = array.working.iter().map(known).collect::<Option<_>>()?;
    members.sort_by_key(|k| k.place);
    Some(members)
}
/// A Btrfs mirror's level and members taken from the note, as long as its drives are the
/// noted ones: which number each has is asked of Btrfs only when they changed, or once a day.
fn btrfs_noted(
    array: &Array,
    old: &Value,
    before: &[Known],
    now: f64,
) -> Option<(String, Vec<Known>)> {
    let at = old["healthy_at"].as_f64()?;
    let here: Vec<&Drive> = array
        .working
        .iter()
        .map(|(_, d)| d.as_ref())
        .collect::<Option<_>>()?;
    if !(at <= now && now - at < DATE_EVERY) || alike(&here) || here.len() != before.len() {
        return None;
    }
    let ids: BTreeSet<u64> = before.iter().filter_map(|k| k.place).collect();
    let still = |known: &Known| {
        let drive = here.iter().find(|d| d.same(&known.drive))?;
        Some(Known {
            place: known.place,
            drive: (*drive).clone(),
        })
    };
    let members: Vec<Known> = before.iter().map(still).collect::<Option<_>>()?;
    (ids == array.ids).then(|| (text(&old["level"]).to_string(), members))
}
/// The same as Btrfs says it: `btrfs filesystem show` gives each number its device, and
/// `btrfs filesystem df` how the files are kept.
fn btrfs_asked(
    uuid: &str,
    mount: &str,
    (places, connected): (&Places, &Connected),
    ask: Ask,
) -> Option<(String, Vec<Known>)> {
    let device = Regex::new(r"devid\s+(\d+)\s+size\s+\d+\s+used\s+\d+\s+path\s+(/\S+)").ok()?;
    let (code, said) = ask(&["btrfs", "filesystem", "show", "--raw", uuid]);
    if code != 0 {
        return None;
    }
    let member = |found: regex::Captures| {
        let name = places.kernel_name(&found[2])?;
        Some(Known {
            place: found[1].parse().ok(),
            drive: places.drive_under(connected, &name)?,
        })
    };
    let mut members: Vec<Known> = device
        .captures_iter(&said)
        .map(member)
        .collect::<Option<_>>()?;
    members.sort_by_key(|k| k.place);
    let (_, said) = ask(&["btrfs", "filesystem", "df", mount]);
    Some((btrfs_level(&said), members))
}
/// How a Btrfs filesystem keeps its files ("raid1"), as `btrfs filesystem df` says it. While
/// it is being changed there are two answers: the one without copies counts.
fn btrfs_level(said: &str) -> String {
    let levels: Vec<String> = said
        .lines()
        .filter_map(|row| row.trim().strip_prefix("Data, ")?.split_once(':'))
        .map(|(level, _)| level.trim().to_ascii_lowercase())
        .collect();
    let alone = levels.iter().find(|l| mirror_words::without_copies(l));
    alone.or(levels.first()).cloned().unwrap_or_default()
}

/// A mirror's row with the drives that work, and, when it lost one, the one that failed or
/// why that is not known. The page and the alerts read these; the sentence comes from them.
fn name_row(
    row: &mut Value,
    array: &Array,
    note: &Value,
    (places, connected): (&Places, &Connected),
    smart: &Value,
) {
    let known = members_of(note, &array.key);
    let level = match text(&note["arrays"][&array.key]["level"]) {
        "" => array.level.clone(),
        noted => noted.to_string(),
    };
    row["known_as"] = json!(array.key);
    row["layout"] = json!(level);
    row["no_copies"] = json!(mirror_words::without_copies(&level));
    let working = array.working.iter().filter_map(|(_, d)| d.as_ref());
    let working: Vec<Drive> = working.map(|d| settled(d, &known)).collect();
    // An array that only makes its copies match again ("rebuilding") has lost nothing.
    let lost = array.lacks > 0 || !array.faulty.is_empty() || !array.running;
    if !lost || !LOST.contains(&text(&row["status"])) {
        row["working"] = json!(working.iter().map(shown).collect::<Vec<_>>());
        return;
    }
    let named = failed_members(&known, array);
    let by_port = named == Err(Unsure::Serials);
    let worked = |drive: &Drive| {
        let mut drive_shown = shown(drive);
        drive_shown["failing"] = json!(is_failing(smart, &drive.by_id));
        if by_port {
            drive_shown["port"] = json!(places.port(&drive.dev));
        }
        drive_shown
    };
    if named != Err(Unsure::NotRunning) {
        row["working"] = json!(working.iter().map(worked).collect::<Vec<_>>());
    }
    match named {
        Ok(failed) => {
            let answered = |drive: &Drive| {
                let mut drive_shown = shown(drive);
                drive_shown["answers"] = json!(connected.find(drive).is_some());
                drive_shown
            };
            row["failed"] = json!(failed.iter().map(answered).collect::<Vec<_>>());
        }
        Err(why) => row["unsure"] = json!(why.code()),
    }
    row["lacks"] = json!(array.lacks);
    if let Some(reason) = mirror_words::reason(row) {
        row["reason"] = json!(reason);
    }
}
/// The disks of `noted`, one of the note's `drives`, as the page about a lost drive names
/// them, each with whether it is connected now.
pub fn disks_under(noted: &Value, disks: &[Value], smart: &Value) -> Vec<Value> {
    let connected = Connected::of(disks, smart, &|_| None);
    known_in(&noted["disks"])
        .iter()
        .map(|known| {
            let mut disk = shown(&known.drive);
            disk["answers"] = json!(connected.find(&known.drive).is_some());
            disk
        })
        .collect()
}
fn shown(drive: &Drive) -> Value {
    json!({"model": drive.model, "serial": drive.serial, "size_bytes": drive.size_bytes,
        "by_id": drive.by_id, "case": drive.case})
}
/// A drive whose own health check fails or warns.
fn is_failing(smart: &Value, by_id: &str) -> bool {
    reading(smart, by_id).is_some_and(|r| ["fail", "warning"].contains(&text(&r["status"])))
}
/// The drive under the device `name`, as a sentence names it.
pub fn said_of(name: &str, disks: &[Value], smart: &Value) -> Option<String> {
    let connected = Connected::of(disks, smart, &|_| None);
    let drive = Places::default().drive_under(&connected, name)?;
    Some(mirror_words::drive_said(&shown(&drive)))
}

/// The disks under each of the settings' drives that is open now. One that is away keeps
/// what was noted of it: the page about a lost drive reads it here.
fn note_drives(note: &mut Value, (places, connected): (&Places, &Connected), found: &Found) {
    let wanted = |key: &str| found.cfg["storage"].get(key).is_some();
    let mut drives = Map::new();
    for (key, entry) in note["drives"].as_object().into_iter().flatten() {
        if wanted(key) {
            drives.insert(key.clone(), entry.clone());
        }
    }
    for open in found.mounted.iter().filter(|m| wanted(text(&m["id"]))) {
        let key = text(&open["id"]);
        let old = drives.get(key).cloned().unwrap_or(Value::Null);
        if let Some(entry) = drive_entry(open, &old, (places, connected)) {
            drives.insert(key.into(), dated(&old, entry, "seen_at", found.now));
        }
    }
    note["drives"] = Value::Object(drives);
}
fn drive_entry(
    open: &Value,
    old: &Value,
    (places, connected): (&Places, &Connected),
) -> Option<Value> {
    let name = places.kernel_name(text(&open["source"]))?;
    let (pool, _) = places.btrfs_devices(text(&open["uuid"]));
    let mut disks = places.disks_under(&name);
    if open["fstype"] == "btrfs" {
        disks.extend(pool.iter().flat_map(|name| places.disks_under(name)));
    }
    let before = known_in(&old["disks"]);
    let noted: Vec<Value> = disks
        .iter()
        .filter_map(|disk| connected.0.get(disk))
        .map(|drive| settled(drive, &before).to_note())
        .collect();
    (!noted.is_empty()).then(|| {
        json!({"uuid": open["uuid"], "fstype": open["fstype"],
            "encrypted": places.encrypted(&name), "disks": noted})
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    const NOW: f64 = 1_798_500_000.0;
    const MD_UUID: &str = "0a1b2c3d:11112222:33334444:55556666";
    const MD_KEY: &str = "md:0a1b2c3d111122223333444455556666";
    const POOL: &str = "aabbccdd-1111-2222-3333-444455556666";

    fn write(path: &Path, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    fn drive(serial: &str) -> Drive {
        Drive {
            model: "WDC WD40EFRX".into(),
            serial: serial.into(),
            size_bytes: 4_000_787_030_016,
            by_id: format!("ata-WDC_{serial}"),
            ..Drive::default()
        }
    }
    fn known(serials: &[&str]) -> Vec<Known> {
        let numbered = serials.iter().zip(1..);
        numbered
            .map(|(serial, place)| Known {
                place: Some(place),
                drive: drive(serial),
            })
            .collect()
    }
    /// An array that lost `lacks` drives, with these still working.
    fn left(working: &[&str], lacks: usize) -> Array {
        Array {
            working: working.iter().map(|s| (None, Some(drive(s)))).collect(),
            lacks,
            running: true,
            ..Array::default()
        }
    }
    fn serials(named: std::result::Result<Vec<Drive>, Unsure>) -> Vec<String> {
        named.unwrap().into_iter().map(|d| d.serial).collect()
    }

    #[test]
    fn the_drive_that_is_gone_is_named_by_its_serial_number() {
        assert_eq!(
            serials(failed_members(&known(&["A", "B"]), &left(&["B"], 1))),
            ["A"]
        );
        // Two of a RAID6.
        let four = known(&["A", "B", "C", "D"]);
        assert_eq!(
            serials(failed_members(&four, &left(&["B", "C"], 2))),
            ["A", "D"]
        );
        // Kernel names say nothing: the drive left has the one the lost drive had.
        let mut swapped = left(&["B"], 1);
        swapped.working[0].1.as_mut().unwrap().dev = "sda".into();
        assert_eq!(
            serials(failed_members(&known(&["A", "B"]), &swapped)),
            ["A"]
        );
    }
    #[test]
    fn every_doubt_names_no_drive() {
        let two = known(&["A", "B"]);
        let unsure =
            |remembered: &[Known], live: &Array| failed_members(remembered, live).unwrap_err();
        assert_eq!(unsure(&[], &left(&["B"], 1)), Unsure::NoNote);
        // One of the working drives was never noted: a drive was replaced since.
        assert_eq!(unsure(&two, &left(&["C"], 1)), Unsure::Changed);
        // The array lacks more, or fewer, than the note explains.
        assert_eq!(unsure(&two, &left(&["B"], 2)), Unsure::Changed);
        assert_eq!(unsure(&two, &left(&["A", "B"], 1)), Unsure::Changed);
        // Two drives with one serial number, a drive that gives none, and one that lies on
        // several disks.
        let mut twins = known(&["A", "A"]);
        twins[1].drive.by_id = "ata-other".into();
        assert_eq!(unsure(&twins, &left(&["A"], 1)), Unsure::Serials);
        let mut silent = left(&["B"], 1);
        silent.working[0].1 = Some(Drive::default());
        assert_eq!(unsure(&two, &silent), Unsure::Serials);
        silent.working[0].1 = None;
        assert_eq!(unsure(&two, &silent), Unsure::Serials);
        let mut stopped = left(&["B"], 1);
        stopped.running = false;
        assert_eq!(unsure(&two, &stopped), Unsure::NotRunning);
        // The same drive connected again: it is being filled, and is not to be taken out.
        let mut back = left(&["B"], 1);
        back.filling = vec![drive("A")];
        assert_eq!(unsure(&two, &back), Unsure::Returning);
    }
    #[test]
    fn a_rebuild_onto_a_new_drive_still_names_the_old_one() {
        let mut filled = left(&["B"], 1);
        filled.filling = vec![drive("C")];
        assert_eq!(serials(failed_members(&known(&["A", "B"]), &filled)), ["A"]);
        // Btrfs lists the new drive among the working ones.
        let mut replacing = left(&["B", "C"], 1);
        replacing.replacing = true;
        assert_eq!(
            serials(failed_members(&known(&["A", "B"]), &replacing)),
            ["A"]
        );
        // A spare drive took over: nothing is missing, and the array lists the failed one.
        let mut spare = left(&["B", "C"], 0);
        spare.faulty = vec![Some(drive("A"))];
        assert_eq!(serials(failed_members(&known(&["A", "B"]), &spare)), ["A"]);
        spare.faulty = vec![Some(drive("X"))];
        assert_eq!(
            failed_members(&known(&["A", "B"]), &spare),
            Err(Unsure::Changed)
        );
    }
    #[test]
    fn btrfs_must_call_the_same_drive_missing() {
        let mut pool = left(&["B"], 1);
        pool.missing = vec![1];
        assert_eq!(serials(failed_members(&known(&["A", "B"]), &pool)), ["A"]);
        pool.missing = vec![2];
        assert_eq!(
            failed_members(&known(&["A", "B"]), &pool),
            Err(Unsure::Changed)
        );
    }

    /// A made-up /sys and /dev/disk with two disks of one partition each.
    struct Machine {
        root: PathBuf,
        places: Places,
    }
    impl Machine {
        fn new(name: &str) -> Machine {
            let root = crate::testkit::temp_dir()
                .join(format!("neko-known-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            let places = Places {
                block: root.join("block"),
                btrfs: root.join("btrfs"),
                by_id: root.join("by-id"),
                by_path: root.join("by-path"),
            };
            for folder in [&places.block, &places.btrfs, &places.by_id, &places.by_path] {
                fs::create_dir_all(folder).unwrap();
            }
            Machine { root, places }
        }
        fn plug(&self, dev: &str) {
            let disk = self.root.join("devices").join(dev);
            let part = format!("{dev}1");
            write(&disk.join(&part).join("partition"), "1");
            symlink(&disk, self.places.block.join(dev)).unwrap();
            symlink(disk.join(&part), self.places.block.join(part)).unwrap();
        }
        /// The disk pulled out: its folders go, and links to them lead nowhere.
        fn pull(&self, dev: &str) {
            fs::remove_dir_all(self.root.join("devices").join(dev)).unwrap();
        }
        fn md(&self, file: &str, value: &str) {
            write(&self.places.block.join("md0/md").join(file), value);
        }
        /// A whole RAID1 of sda1 and sdb1.
        fn mirror(&self) {
            for (file, value) in [
                ("array_state", "clean"),
                ("level", "raid1"),
                ("raid_disks", "2"),
                ("degraded", "0"),
                ("sync_action", "idle"),
                ("dev-sda1/state", "in_sync"),
                ("dev-sda1/slot", "0"),
                ("dev-sdb1/state", "in_sync"),
                ("dev-sdb1/slot", "1"),
            ] {
                self.md(file, value);
            }
            let link = self.places.by_id.join(format!("md-uuid-{MD_UUID}"));
            let _ = symlink("../../md0", link);
        }
        fn pool(&self) {
            let pool = self.places.btrfs.join(POOL);
            for (id, part) in [(1, "sda1"), (2, "sdb1")] {
                write(&pool.join(format!("devinfo/{id}/missing")), "0");
                fs::create_dir_all(pool.join("devices")).unwrap();
                symlink(
                    self.places.block.join(part),
                    pool.join("devices").join(part),
                )
                .unwrap();
            }
        }
        fn read(&self, row: &mut Value, note: &mut Value, disks: &[Value], now: f64, ask: Ask) {
            let connected = Connected::of(disks, &Value::Null, &|_| None);
            let mounted = [json!({"id": "media_hdd", "uuid": POOL, "mount": "/m"})];
            let found = Found {
                cfg: &Value::Null,
                mounted: &mounted,
                disks,
                smart: &Value::Null,
                now,
            };
            read_mirror(row, note, (&self.places, &connected), &found, ask);
        }
    }
    impl Drop for Machine {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }
    fn disk(dev: &str, serial: &str) -> Value {
        json!({"dev": dev, "model": "WDC WD40EFRX", "serial": serial, "by_id": format!("ata-WDC_{serial}"),
            "size_bytes": 4_000_787_030_016u64, "transport": "sata"})
    }
    fn row(id: &str, status: &str) -> Value {
        json!({"id": id, "status": status, "name": "RAID1 array md0", "holds": ["media_hdd"],
            "holds_names": ["Media drive"], "reason": "as before"})
    }
    fn empty_note() -> Value {
        read_note(Path::new("/nonexistent"))
    }
    const NOTHING_ASKED: Ask = &|command| panic!("{command:?} was asked");

    #[test]
    fn a_mirror_is_noted_while_it_is_whole_and_only_then() {
        let machine = Machine::new("learn");
        machine.plug("sda");
        machine.plug("sdb");
        machine.mirror();
        let disks = [disk("sda", "A"), disk("sdb", "B")];
        let mut note = empty_note();
        let mut healthy = row("md-md0", "healthy");
        machine.read(&mut healthy, &mut note, &disks, NOW, NOTHING_ASKED);
        let entry = &note["arrays"][MD_KEY];
        assert_eq!(entry["level"], "raid1");
        assert_eq!(entry["holds"], json!(["media_hdd"]));
        assert_eq!(entry["members"][0]["serial"], "A");
        assert_eq!(entry["members"][1]["slot"], 1);
        assert_eq!(entry["members"][1]["serial_from"], "drive");
        assert_eq!(healthy["working"][1]["serial"], "B");
        assert_eq!(healthy["reason"], "as before");
        // A minute later nothing changed, so the note is not written; a day later its date is.
        let noted = note.clone();
        machine.read(&mut healthy, &mut note, &disks, NOW + 60.0, NOTHING_ASKED);
        assert_eq!(note, noted);
        machine.read(
            &mut healthy,
            &mut note,
            &disks,
            NOW + DATE_EVERY,
            NOTHING_ASKED,
        );
        assert_eq!(note["arrays"][MD_KEY]["healthy_at"], 1_798_586_400u64);
        let noted = note.clone();

        // sda fails and is taken out; a new drive then takes its place and its kernel name.
        machine.md("degraded", "1");
        machine.md("dev-sda1/state", "faulty");
        let mut lost = row("md-md0", "degraded");
        machine.read(&mut lost, &mut note, &disks, NOW, NOTHING_ASKED);
        assert_eq!(lost["failed"][0]["serial"], "A");
        assert_eq!(lost["failed"][0]["answers"], true);
        assert_eq!(lost["working"].as_array().unwrap().len(), 1);
        machine.md("dev-sda1/state", "spare");
        machine.md("sync_action", "recover");
        let filled = [disk("sda", "C"), disk("sdb", "B")];
        let mut rebuilding = row("md-md0", "rebuilding");
        machine.read(&mut rebuilding, &mut note, &filled, NOW, NOTHING_ASKED);
        assert_eq!(rebuilding["failed"][0]["serial"], "A");
        assert_eq!(rebuilding["failed"][0]["answers"], false);
        assert_eq!(note, noted, "a mirror that is not whole changes nothing");

        // Whole again: the new drive is learned, and the next loss is told from it.
        machine.md("degraded", "0");
        machine.md("sync_action", "idle");
        machine.md("dev-sda1/state", "in_sync");
        machine.read(
            &mut row("md-md0", "healthy"),
            &mut note,
            &filled,
            NOW,
            NOTHING_ASKED,
        );
        assert_eq!(note["arrays"][MD_KEY]["members"][0]["serial"], "C");
        machine.md("degraded", "1");
        fs::remove_dir_all(machine.places.block.join("md0/md/dev-sdb1")).unwrap();
        machine.pull("sdb");
        let mut lost = row("md-md0", "degraded");
        machine.read(&mut lost, &mut note, &filled[..1], NOW, NOTHING_ASKED);
        assert_eq!(lost["failed"][0]["serial"], "B");
    }
    #[test]
    fn a_mirror_that_lost_a_drive_before_it_was_noted_names_the_one_that_works() {
        let machine = Machine::new("late");
        machine.plug("sdb");
        machine.mirror();
        machine.md("degraded", "1");
        fs::remove_dir_all(machine.places.block.join("md0/md/dev-sda1")).unwrap();
        let mut note = empty_note();
        let mut lost = row("md-md0", "degraded");
        machine.read(
            &mut lost,
            &mut note,
            &[disk("sdb", "B")],
            NOW,
            NOTHING_ASKED,
        );
        assert!(lost["failed"].is_null());
        assert_eq!(lost["unsure"], "no_note");
        assert_eq!(lost["working"][0]["serial"], "B");
        assert_eq!(note, empty_note());
        // One that does not run at all says today's words, and names nothing.
        machine.md("array_state", "inactive");
        let mut stopped = row("md-md0", "degraded");
        machine.read(
            &mut stopped,
            &mut note,
            &[disk("sdb", "B")],
            NOW,
            NOTHING_ASKED,
        );
        assert_eq!(stopped["unsure"], "not_running");
        assert_eq!(stopped["reason"], "as before");
        assert!(stopped["working"].is_null());
    }
    /// After a power cut a whole mirror makes its copies match again: nothing is lost.
    #[test]
    fn a_mirror_that_only_checks_its_copies_lost_no_drive() {
        let machine = Machine::new("resync");
        machine.plug("sda");
        machine.plug("sdb");
        machine.mirror();
        machine.md("sync_action", "resync");
        let mut note = empty_note();
        let mut busy = row("md-md0", "rebuilding");
        let disks = [disk("sda", "A"), disk("sdb", "B")];
        machine.read(&mut busy, &mut note, &disks, NOW, NOTHING_ASKED);
        assert!(busy["unsure"].is_null() && busy["failed"].is_null());
        assert_eq!(busy["working"].as_array().unwrap().len(), 2);
        assert_eq!(note, empty_note());
    }
    #[test]
    fn btrfs_is_asked_which_drive_is_which_once() {
        let machine = Machine::new("btrfs");
        machine.plug("sda");
        machine.plug("sdb");
        machine.pool();
        let asked = std::cell::Cell::new(0);
        // Hand-written after `btrfs filesystem show --raw` and `btrfs filesystem df`.
        let answers = |command: &[&str]| {
            asked.set(asked.get() + 1);
            let said = if command[2] == "show" {
                assert_eq!(command.last(), Some(&POOL));
                "Label: none  uuid: x\n\tTotal devices 2 FS bytes used 1\n\
                 \tdevid    1 size 4000785964544 used 2155872256 path /dev/sda1\n\
                 \tdevid    2 size 4000785964544 used 2155872256 path /dev/sdb1\n"
            } else {
                "Data, RAID1: total=1.00GiB, used=512.00KiB\nMetadata, RAID1: total=1.00GiB, used=112.00KiB\n"
            };
            (0, said.to_string())
        };
        let id = format!("btrfs-{POOL}");
        let key = format!("btrfs:{POOL}");
        let disks = [disk("sda", "A"), disk("sdb", "B")];
        let mut note = empty_note();
        machine.read(&mut row(&id, "healthy"), &mut note, &disks, NOW, &answers);
        assert_eq!(note["arrays"][&key]["level"], "raid1");
        assert_eq!(note["arrays"][&key]["members"][1]["devid"], 2);
        assert_eq!(note["arrays"][&key]["members"][1]["serial"], "B");
        machine.read(
            &mut row(&id, "healthy"),
            &mut note,
            &disks,
            NOW + 60.0,
            &answers,
        );
        assert_eq!(asked.get(), 2, "the drives are the same: not asked again");

        // Pulled out while it runs: Btrfs calls nothing missing yet, but the drive is gone.
        machine.pull("sdb");
        assert_eq!(machine.places.btrfs_devices(POOL).1, ["sdb1"]);
        let mut lost = row(&id, "degraded");
        machine.read(&mut lost, &mut note, &disks[..1], NOW, NOTHING_ASKED);
        assert_eq!(lost["failed"][0]["serial"], "B");
        // After a restart it does.
        let pool = machine.places.btrfs.join(POOL);
        fs::remove_file(pool.join("devices/sdb1")).unwrap();
        write(&pool.join("devinfo/2/missing"), "1");
        let mut lost = row(&id, "degraded");
        machine.read(&mut lost, &mut note, &disks[..1], NOW, NOTHING_ASKED);
        assert_eq!(lost["failed"][0]["serial"], "B");
        assert_eq!(lost["layout"], "raid1");
    }
    #[test]
    fn a_level_without_copies_counts_while_btrfs_changes_it() {
        let both = "Data, RAID1: total=1.00GiB, used=0\nData, single: total=8.00MiB, used=0\n";
        assert_eq!(btrfs_level(both), "single");
        assert_eq!(btrfs_level("Metadata, RAID1: total=1"), "");
    }

    #[test]
    fn a_usb_drive_is_known_by_its_own_answer_and_keeps_it_while_it_sleeps() {
        let mut usb = disk("sdc", "CASE-1");
        usb["transport"] = json!("usb");
        usb["by_id"] = json!("usb-Case_CASE-1");
        let smart = json!({"x|/dev/sdc": {"status": "pass", "drive": {"by_id": "usb-Case_CASE-1",
            "model": "ST4000VN008", "serial": "ZDH0ABCD", "size_bytes": 4_000_787_030_016u64}}});
        let named = |smart: &Value| {
            let connected = Connected::of(std::slice::from_ref(&usb), smart, &|_| None);
            connected.0["sdc"].clone()
        };
        let own = named(&smart);
        assert_eq!((own.serial.as_str(), own.case), ("ZDH0ABCD", false));
        let asleep = named(&Value::Null);
        assert_eq!((asleep.serial.as_str(), asleep.case), ("CASE-1", true));
        let before = [Known {
            place: None,
            drive: Drive::noted(&own.to_note()),
        }];
        let kept = settled(&asleep, &before);
        assert_eq!((kept.serial.as_str(), kept.case), ("ZDH0ABCD", false));
        // The case alone: said to be the case's.
        assert_eq!(asleep.to_note()["serial_from"], "case");
    }
    #[test]
    fn the_disks_under_an_encrypted_volume_on_an_array_are_found() {
        let machine = Machine::new("layers");
        machine.plug("sda");
        machine.plug("sdb");
        for (device, below) in [("dm-0", vec!["md0"]), ("md0", vec!["sda1", "sdb1"])] {
            for name in below {
                write(
                    &machine.places.block.join(device).join("slaves").join(name),
                    "",
                );
            }
        }
        write(
            &machine.places.block.join("dm-0/dm/uuid"),
            "CRYPT-LUKS2-0-x\n",
        );
        let disks = machine.places.disks_under("dm-0");
        assert_eq!(disks.into_iter().collect::<Vec<_>>(), ["sda", "sdb"]);
        assert!(machine.places.encrypted("dm-0") && !machine.places.encrypted("md0"));
        let connected = Connected::of(&[disk("sda", "A"), disk("sdb", "B")], &Value::Null, &|_| {
            None
        });
        let under = |name| {
            machine
                .places
                .drive_under(&connected, name)
                .map(|d| d.serial)
        };
        assert_eq!(under("sdb1").as_deref(), Some("B"));
        assert_eq!(under("md0"), None, "several disks are no one drive");
        assert_eq!(under("sdz"), None);
    }
    #[test]
    fn the_settings_drives_are_noted_and_one_that_is_away_keeps_its_entry() {
        let machine = Machine::new("drives");
        machine.plug("sda");
        machine.plug("sdb");
        let cfg = json!({"storage": {"data_ssd": {}, "d3": {}}});
        let disks = [disk("sda", "A"), disk("sdb", "B")];
        let connected = Connected::of(&disks, &Value::Null, &|_| None);
        let open = |id: &str, dev: &str| json!({"id": id, "uuid": format!("u-{id}"), "fstype": "ext4", "source": format!("/dev/{dev}")});
        let mut note = empty_note();
        let mut look = |mounted: &[Value], cfg: &Value| {
            let found = Found {
                cfg,
                mounted,
                disks: &disks,
                smart: &Value::Null,
                now: NOW,
            };
            note_drives(&mut note, (&machine.places, &connected), &found);
            note["drives"].clone()
        };
        let all = [
            open("os", "sda1"),
            open("data_ssd", "sda1"),
            open("d3", "sdb1"),
        ];
        let noted = look(&all, &cfg);
        assert_eq!(noted.as_object().unwrap().len(), 2);
        assert_eq!(noted["d3"]["disks"][0]["serial"], "B");
        assert_eq!(noted["d3"]["encrypted"], false);
        assert_eq!(noted["d3"]["seen_at"], 1_798_500_000u64);
        assert_eq!(look(&all[..2], &cfg)["d3"], noted["d3"], "d3 is away");
        let fewer = look(&all[..2], &json!({"storage": {"data_ssd": {}}}));
        assert!(fewer["d3"].is_null(), "d3 is not NekoServer's any more");
    }
    #[test]
    fn a_lost_drives_disks_are_named_with_whether_they_are_connected() {
        let noted = json!({"disks": [drive("A").to_note(), drive("B").to_note()]});
        let named = disks_under(&noted, &[disk("sdb", "B")], &Value::Null);
        assert_eq!(named[0]["serial"], "A");
        assert_eq!(named[0]["answers"], false);
        assert_eq!(named[1]["answers"], true);
        assert!(disks_under(&Value::Null, &[], &Value::Null).is_empty());
    }
    #[test]
    fn a_damaged_note_is_no_note_and_only_the_newest_mirrors_are_kept() {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-known-file-{}", std::process::id()));
        fs::create_dir_all(&folder).unwrap();
        let path = folder.join("known.json");
        fs::write(&path, "{\"format\": ").unwrap();
        assert_eq!(read_note(&path), empty_note());
        let mut note = empty_note();
        for n in 0..KEPT_ARRAYS + 5 {
            note["arrays"][format!("md:{n}")] = json!({"healthy_at": n, "members": []});
        }
        save(&path, &mut note).unwrap();
        let kept = read_note(&path);
        assert_eq!(kept["arrays"].as_object().unwrap().len(), KEPT_ARRAYS);
        assert!(kept["arrays"]["md:4"].is_null() && kept["arrays"]["md:5"].is_object());
        fs::remove_dir_all(&folder).unwrap();
    }
}
