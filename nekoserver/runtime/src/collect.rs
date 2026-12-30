/// Every monitored app (shared.json); notify.rs names an alert for each (checked by a test).
pub(crate) use crate::common::APPS;
use crate::{
    backup_here::{self, Earlier},
    common::{self, num, probe, round, turned_read_only, Error, ErrorKind, Result},
    name_lookup,
    origin::RESTORED_BY_HAND,
    switch_off::after::{self, Pause},
    words::{counted, filled, listed, sentences, Forms, Given, How, Technical},
    Args, VERSION,
};
use regex::Regex;
use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
};
/// Backup trees whose checksum checks the dashboard shows (reports/integrity.json).
pub(crate) const CHECKS: [(&str, &str); 3] = [
    ("archive", "Photo copy on the media drive"),
    ("usb_photos", "USB photo copy"),
    ("usb_nextcloud", "USB Nextcloud copy"),
];
/// What the last checksum checks of each backup tree found. `away` names the drive that
/// is missing (None while both are there): the HDD archive can't be checked or kept up to
/// date without the HDD, so its row says so instead of an old "matches". A copy's results
/// are shown only when they were made on the copy the drive in use now holds
/// (made_on_this_drive): a new drive's row says that its copy was not checked yet.
fn integrity(data: &Path, ok: bool, away: Option<&str>, cfg: &Value) -> Value {
    let all = if ok {
        common::json(&data.join("reports/integrity.json"), 20_000_000)
    } else {
        empty()
    };
    let mut rows = vec![];
    for (id, name) in CHECKS {
        let mut s = &all["sections"][id];
        if !s.is_object() {
            continue;
        }
        let elsewhere = !made_on_this_drive(id, s, cfg, away.is_none());
        if elsewhere {
            if id != "archive" && text(&cfg["photos"]["external_backup_uuid"]).is_empty() {
                continue; // no USB drive is set up: there is no copy to speak of
            }
            s = &Value::Null;
        }
        let count = |key: &str| s["counts"][key].as_u64().unwrap_or(0);
        // Counts only: the status file can be read by every account on the server, so the
        // names of the person's own files stay in the root-only integrity report (the
        // repair menu lists them).
        // When every copy was last compared with its checksum: a quick run (size and
        // dates) proves nothing about copies already there. None when no full check is recorded.
        let full_at = s["full_at"]
            .as_f64()
            .filter(|t| t.is_finite() && *t > 0.0)
            .filter(|t| {
                id != crate::backup::ARCHIVE_SECTION
                    || backup_here::archive_checked_here(cfg, s, *t, away.is_none())
            });
        rows.push(json!({"id": id, "name": name, "at": s["at"], "full_at": full_at,
            "check": if s["check"] == "quick" { "quick" } else if s["check"] == "full" { "full" } else { "unknown" },
            "unverified": s["unverified"].as_u64().unwrap_or(0),
            "repaired": s["repaired"].as_u64().unwrap_or(0),
            "damaged": count("damaged"), "both_damaged": count("both_damaged"), "disagree": count("disagree"),
            "missing": count("missing"), "elsewhere": elsewhere}));
        if id == "archive" {
            if let (Some(row), Some(drive)) = (rows.last_mut(), away) {
                row["blocked"] = json!(format!(
                    "The {drive} is not connected, so this copy can't be checked or kept up to date until it is connected again."
                ));
            }
        }
    }
    json!(rows)
}
/// A tree's check result belongs to the drive the settings name now. A USB copy's
/// result counts only when it names that drive: one without a drive id was written
/// before ids were kept and may be any drive's (save_integrity_on keeps the same rule),
/// so a replaced drive never shows the old one's full check. With no USB drive set, only a
/// result that names another drive is left out. The photo archive's counts while that
/// archive is there (`look`: its drive is connected).
fn made_on_this_drive(id: &str, s: &Value, cfg: &Value, look: bool) -> bool {
    if id == "archive" {
        return backup_here::archive_is_the_checked_one(cfg, s, look);
    }
    let drive = s["drive"].as_str();
    match text(&cfg["photos"]["external_backup_uuid"]) {
        "" => drive.is_none(),
        usb => drive == Some(usb),
    }
}
/// A monitored job: its report's id, its name (shared.json), its service, and after how many
/// seconds without a success it is overdue.
pub(crate) type Job = (&'static str, &'static str, &'static str, f64);
fn monitored(id: &'static str, service: &'static str, overdue: f64) -> Job {
    (id, common::job_name(id), service, overdue)
}
/// Every monitored job; notify.rs sends an alert for each (checked by a test).
pub(crate) static JOBS: std::sync::LazyLock<Vec<Job>> = std::sync::LazyLock::new(|| {
    JOB_SERVICES
        .iter()
        .map(|&(id, service, overdue)| monitored(id, service, overdue))
        .collect()
});
const JOB_SERVICES: [(&str, &str, f64); 12] = [
    ("music", "nekoserver-music-backup", 172800.0),
    ("archive", "nekoserver-photo-preservation", 10800.0),
    ("database", "nekoserver-immich-db-backup", 172800.0),
    ("external", "nekoserver-photo-backup", 864000.0),
    ("applications", "nekoserver-app-backup", 172800.0),
    ("host", "nekoserver-host-backup", 172800.0),
    ("maintenance", "nekoserver-maintenance", 3024000.0),
    ("updates", "nekoserver-updates", 777600.0),
    ("update_check", "nekoserver-update-check", 216000.0),
    // Started by you only: never overdue.
    ("upgrade", "nekoserver-upgrade", f64::MAX),
    // Started by the update nights (system_update.rs), with no schedule of its own, and
    // only when updates are waiting: never overdue. The weekly security kind and the
    // monthly kind each run as their own service and keep their own report.
    (
        "system_updates",
        "nekoserver-system-update@security",
        f64::MAX,
    ),
    (
        "system_updates_monthly",
        "nekoserver-system-update@all",
        f64::MAX,
    ),
];
fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn empty() -> Value {
    json!({})
}
fn chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}
fn metrics(previous: &Value) -> (Value, Value) {
    let mut host = json!({"cpu_percent":null,"memory_percent":null,"memory_used":null,"memory_total":null,"temperature":null,"uptime_seconds":null,"cpu_model":null});
    let current = cpu_usage(previous, &mut host);
    memory_usage(&mut host);
    if let Ok(s) = fs::read_to_string("/proc/uptime") {
        host["uptime_seconds"] = num(
            &json!(s
                .split_whitespace()
                .next()
                .unwrap_or("")
                .parse::<f64>()
                .ok()),
            0.0,
            1e18,
        );
    }
    if let Ok(s) = fs::read_to_string("/proc/cpuinfo") {
        if let Some(line) = s.lines().find(|s| s.starts_with("model name")) {
            host["cpu_model"] = json!(chars(
                line.split_once(':').map(|p| p.1.trim()).unwrap_or(""),
                100
            ));
        }
    }
    let temps = cpu_temperatures();
    if let Some((v, crit)) = temps.into_iter().max_by(|a, b| a.0.total_cmp(&b.0)) {
        host["temperature"] = json!(round(v));
        host["temperature_crit"] = json!(crit);
    }
    (host, current)
}
/// The CPU counters now (the sample the next call compares with), and the CPU use
/// since the `previous` sample of the same boot in `host`.
fn cpu_usage(previous: &Value, host: &mut Value) -> Value {
    let Ok(s) = fs::read_to_string("/proc/stat") else {
        return empty();
    };
    let values = s
        .lines()
        .next()
        .unwrap_or("")
        .split_whitespace()
        .skip(1)
        .take(8)
        .map(str::parse::<u64>)
        .collect::<std::result::Result<Vec<_>, _>>();
    let Ok(v) = values else {
        return empty();
    };
    if v.len() != 8 {
        return empty();
    }
    let boot = fs::read_to_string("/proc/sys/kernel/random/boot_id")
        .unwrap_or_default()
        .trim()
        .to_owned();
    let total: u64 = v.iter().sum();
    let idle = v[3] + v[4];
    let current = json!({"total":total,"idle":idle,"boot":boot});
    if previous["boot"] != current["boot"] {
        return current;
    }
    if let (Some(pt), Some(pi)) = (previous["total"].as_u64(), previous["idle"].as_u64()) {
        if total > pt && idle >= pi && idle - pi <= total - pt {
            host["cpu_percent"] = json!(round(
                100.0 * ((total - pt) - (idle - pi)) as f64 / (total - pt) as f64
            ));
        }
    }
    current
}
/// The memory in use, from /proc/meminfo, in `host`.
fn memory_usage(host: &mut Value) {
    let Ok(s) = fs::read_to_string("/proc/meminfo") else {
        return;
    };
    let mut total = 0;
    let mut available = 0;
    for line in s.lines() {
        let mut f = line.split_whitespace();
        match f.next() {
            Some("MemTotal:") => {
                total = f.next().and_then(|n| n.parse::<u64>().ok()).unwrap_or(0) * 1024
            }
            Some("MemAvailable:") => {
                available = f.next().and_then(|n| n.parse::<u64>().ok()).unwrap_or(0) * 1024
            }
            _ => {}
        }
    }
    if total > 0 && available <= total {
        host["memory_total"] = json!(total);
        host["memory_used"] = json!(total - available);
        host["memory_percent"] = json!(round(100.0 * (total - available) as f64 / total as f64));
    }
}
/// Every CPU temperature sensor's reading (°C), with the chip's critical limit.
fn cpu_temperatures() -> Vec<(f64, Option<f64>)> {
    let mut temps = vec![];
    let Ok(rows) = fs::read_dir("/sys/class/hwmon") else {
        return temps;
    };
    for hw in rows.flatten() {
        let Ok(name) = fs::read_to_string(hw.path().join("name")) else {
            continue;
        };
        if !["coretemp", "k10temp", "zenpower"].contains(&name.trim()) {
            continue;
        }
        if let Ok(sensors) = fs::read_dir(hw.path()) {
            temps.extend(
                sensors
                    .flatten()
                    .filter_map(|sensor| sensor_temperature(&hw.path(), &sensor)),
            );
        }
    }
    temps
}
/// One hwmon sensor file's temperature (°C) and the chip's critical limit, when it is
/// a plausible temperature input.
fn sensor_temperature(chip: &Path, sensor: &fs::DirEntry) -> Option<(f64, Option<f64>)> {
    let name = sensor.file_name();
    let name = name.to_string_lossy();
    if !(name.starts_with("temp") && name.ends_with("_input")) {
        return None;
    }
    let value = fs::read_to_string(sensor.path()).ok()?;
    let v = value.trim().parse::<f64>().ok()? / 1000.0;
    // The chip's own critical limit, when it reports one.
    let crit = fs::read_to_string(chip.join(name.replace("_input", "_crit")))
        .ok()
        .and_then(|c| c.trim().parse::<f64>().ok())
        .map(|c| c / 1000.0)
        .filter(|c| (40.0..=150.0).contains(c));
    (-10.0..=150.0).contains(&v).then_some((v, crit))
}
/// mount_info for drive `key`; the app SSD and the media HDD also pass the check every job
/// makes (UUID, filesystem, Btrfs subvolume, the NAS disk's WWN), or they count as the
/// wrong drive: nothing is read from them or written to them. UUID and filesystem alone
/// are not enough: the page would show the reports of a drive every backup refuses.
fn app_drive(cfg: &Value, key: &str, path: &Path, expected: Option<&str>, fstype: &str) -> Value {
    let info = mount_info(path, expected, fstype);
    let checked = key == "os" || crate::backup::checked_drive(cfg, key, path).is_ok();
    if info["status"] == "mounted" && !checked {
        json!({"status": "wrong_drive"})
    } else {
        info
    }
}
fn mount_info(path: &Path, expected: Option<&str>, fstype: &str) -> Value {
    if expected == Some("") {
        return json!({"status":"not_configured"});
    }
    let s = match common::drive_at(path, 8) {
        Ok(found) => found.unwrap_or_default(),
        // findmnt is killed after 8 s: it reads the filesystem's label block, which a drive
        // saturated by a backup can hold back. The kernel's mount table says the same without
        // touching the drive, so a busy drive is not called missing.
        Err(_) => common::mount_table_entry(path).unwrap_or_default(),
    };
    if dead_mount(&s, &Path::exists) {
        return json!({"status":"missing"});
    }
    mount_status(&s, expected, fstype)
}
/// A drive pulled while the server runs leaves its mount behind, on a device that is
/// gone. findmnt then has no UUID for it, which would read as another drive mounted in
/// its place; it is away instead. `found`: findmnt's "UUID FSTYPE SOURCE" line.
pub(crate) fn dead_mount(found: &str, exists: &dyn Fn(&Path) -> bool) -> bool {
    mount_fields(found).is_some_and(|(_, _, source)| {
        let device = source.split('[').next().unwrap_or("");
        device.starts_with("/dev/") && !exists(Path::new(device))
    })
}
/// The apps with files or settings on the drive of storage row `key` (the media drive or
/// a drive of its own): the kinds of data placed there (photos, films and shows, music,
/// Nextcloud's files) and the apps installed there. Named while the drive is away.
fn apps_on_drive(cfg: &Value, key: &str) -> Vec<String> {
    let place = match key {
        "data_ssd" => "ssd",
        "media_hdd" => "media",
        other => other,
    };
    let Some(folder) = common::drive_folder(cfg, place) else {
        return vec![];
    };
    let made = common::made_on(cfg, place);
    let here = |kind: &str| {
        common::files_root(cfg, kind).is_ok_and(|root| root == folder)
            || made.iter().any(|m| m == kind)
    };
    common::SHARED["apps"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|app| {
            let id = app["id"].as_str()?;
            let groups = app["groups"].as_array().into_iter().flatten();
            let kinds: Vec<&str> = if id == "nextcloud" {
                vec!["cloud"]
            } else {
                groups
                    .filter_map(Value::as_str)
                    .filter(|g| ["photos", "movies", "music"].contains(g))
                    .collect()
            };
            (kinds.into_iter().any(here) || cfg["installed"][id] == place).then(|| id.to_string())
        })
        .collect()
}
/// A drive's status from findmnt's "UUID FSTYPE SOURCE" line for its folder (`found`,
/// empty when nothing is mounted there).
fn mount_status(found: &str, expected: Option<&str>, fstype: &str) -> Value {
    let Some((uuid, found_fstype, source)) = mount_fields(found) else {
        return json!({"status":"missing"});
    };
    if expected.is_some_and(|u| u != uuid || fstype != found_fstype) {
        return json!({"status":"wrong_drive"});
    }
    json!({"status":"mounted","source":source.split('[').next().unwrap_or("")})
}
/// findmnt's "UUID FSTYPE SOURCE" line as (uuid, fstype, source). A filesystem without a
/// UUID (a ZFS root, an overlay or tmpfs root, a disk no udev link names) leaves the first
/// column blank, so the line has two words: its UUID is "" then, and such a root still
/// counts as mounted.
fn mount_fields(found: &str) -> Option<(&str, &str, &str)> {
    match found.split_whitespace().collect::<Vec<_>>()[..] {
        [fstype, source] => Some(("", fstype, source)),
        [uuid, fstype, source, ..] => Some((uuid, fstype, source)),
        _ => None,
    }
}
fn device(source: &str) -> Option<String> {
    let partition =
        Regex::new(r"^/dev/(sd[a-z]+[0-9]*|nvme[0-9]+n[0-9]+(?:p[0-9]+)?|vd[a-z]+[0-9]*)$").ok()?;
    if mapped(source) {
        return disk_under(&probe(&["lsblk", "-s", "-n", "-r", "-o", "NAME,TYPE", source], 8).1);
    }
    if !partition.is_match(source) {
        return None;
    }
    let (code, s) = probe(&["lsblk", "-n", "-o", "PKNAME", source], 8);
    let parent = s.trim().lines().next().unwrap_or("");
    let value = if code == 0 && !parent.is_empty() {
        format!("/dev/{parent}")
    } else {
        source.into()
    };
    Regex::new(r"^/dev/(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+)$")
        .ok()?
        .is_match(&value)
        .then_some(value)
}
/// A device-mapper device: an encrypted (LUKS) or LVM volume.
fn mapped(source: &str) -> bool {
    Regex::new(r"^/dev/(mapper/[A-Za-z0-9_.+-]+|dm-[0-9]+)$")
        .is_ok_and(|plain| plain.is_match(source))
}
/// The one disk under an encrypted or LVM volume, from lsblk's list of what it lies on
/// (-s: the volume, then its partition, then its disk), so its SMART health can be read.
/// A volume over several disks has no one disk: None.
fn disk_under(lsblk: &str) -> Option<String> {
    let disks = crate::backup::parse_disks(lsblk);
    let [disk] = disks.iter().collect::<Vec<_>>()[..] else {
        return None;
    };
    let disk = format!("/dev/{disk}");
    Regex::new(r"^/dev/(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+)$")
        .ok()?
        .is_match(&disk)
        .then_some(disk)
}
/// Why a drive's health can't be read, when no one disk is found under it.
const NO_ONE_DISK: &str = "Its health (SMART) can't be read, because it is not on one single disk. It may span several disks, or sit on a device your server does not see as a disk";
/// Said of a SATA SSD whose rated writes are nearly used up.
const SSD_WORN: &str = "This SSD has used 90% or more of the writes it is made for. Plan to replace it, and keep the backups going";
/// What a drive's own health check (SMART) said, as the dashboard shows it.
const SMART_PASSED: &str = "Its own health check (SMART) passed";
const SMART_FAILED: &str = "Its own health check (SMART) says it is failing";
const NVME_CRITICAL: &str = "Its own health check (SMART) gives a critical warning";
const NVME_WORN: &str = "It has used 90% or more of the writes it is made for";
const BAD_SECTORS: &str =
    "Its own health check (SMART) found places on it that can no longer be read";
const SPARE_SECTORS: &str =
    "Its own health check (SMART) found worn places on it, which it has replaced with spare ones";
const SMART_ERRORS: &str =
    "Its own health check (SMART) reports errors, now or in the past. Check the drive";
const SMART_ASLEEP: &str =
    "Its health is not known yet. The drive is asleep or does not report it, and NekoServer does not wake it to ask";
/// Each SMART finding: its id (saved beside the words as "reason_code", a format) and its
/// words.
const SMART_REASONS: [(&str, &str); 9] = [
    ("passed", SMART_PASSED),
    ("failed", SMART_FAILED),
    ("nvme_critical", NVME_CRITICAL),
    ("nvme_worn", NVME_WORN),
    ("ssd_worn", SSD_WORN),
    ("bad_sectors", BAD_SECTORS),
    ("spare_sectors", SPARE_SECTORS),
    ("smart_errors", SMART_ERRORS),
    ("asleep", SMART_ASLEEP),
];
/// `r` says the SMART finding `code` (SMART_REASONS): its id and its words.
fn smart_said(r: &mut Value, code: &str) {
    let words = SMART_REASONS
        .iter()
        .find(|(id, _)| *id == code)
        .map_or("", |(_, words)| words);
    r["reason_code"] = json!(code);
    r["reason"] = json!(words);
}
/// The SMART finding a reading names: its "reason_code"; for one saved by 2.0.0-rc.13 or
/// earlier, which has none, its words as those releases wrote them (the same words then).
fn smart_code(reading: &Value) -> Option<&'static str> {
    let found = |hit: &dyn Fn(&(&str, &str)) -> bool| {
        SMART_REASONS.iter().find(|row| hit(row)).map(|row| row.0)
    };
    match reading["reason_code"].as_str() {
        Some(code) => found(&|row| row.0 == code),
        None => found(&|row| reading["reason"] == row.1),
    }
}
/// How much of a SATA SSD's rated writes are used, in percent (the standard "Percentage
/// Used Endurance Indicator" of its device statistics, page 7), or Null. NVMe drives
/// report wear in their own health log; this covers SATA SSDs (a common app SSD).
fn sata_wear(v: &Value) -> Value {
    let pages = v["ata_device_statistics"]["pages"].as_array();
    let row = pages
        .into_iter()
        .flatten()
        .filter(|page| page["number"] == 7)
        .filter_map(|page| page["table"].as_array())
        .flatten()
        .find(|row| row["offset"] == 8 && row["flags"]["valid"] != false);
    let used = row.map_or(&v["endurance_used"]["current_percent"], |row| &row["value"]);
    num(used, 0.0, 255.0)
}
fn smart_summary(v: &Value, code: i32) -> Value {
    let mut r = json!({"status":"unknown","temperature":null,"wear_percent":null});
    smart_said(&mut r, "asleep");
    if let Some(pass) = v["smart_status"]["passed"].as_bool() {
        r["status"] = json!(if pass { "pass" } else { "fail" });
        smart_said(&mut r, if pass { "passed" } else { "failed" });
    } else {
        return r;
    }
    // A drive with no sensor (a virtual disk, some USB and SAS drives) says 0: that is no
    // reading, not "0 °C".
    r["temperature"] = num(&v["temperature"]["current"], 1.0, 150.0);
    r["wear_percent"] = num(
        &v["nvme_smart_health_information_log"]["percentage_used"],
        0.0,
        1000.0,
    );
    if r["wear_percent"].is_null() {
        r["wear_percent"] = sata_wear(v);
    }
    let critical = num(
        &v["nvme_smart_health_information_log"]["critical_warning"],
        0.0,
        255.0,
    );
    if critical.as_f64().map(|n| n != 0.0).unwrap_or(false) {
        r["status"] = json!("fail");
        smart_said(&mut r, "nvme_critical");
    } else if r["status"] == "pass" && r["wear_percent"].as_f64().unwrap_or(0.0) >= 90.0 {
        r["status"] = json!("warning");
        let worn = if v["nvme_smart_health_information_log"]["percentage_used"].is_null() {
            "ssd_worn"
        } else {
            "nvme_worn"
        };
        smart_said(&mut r, worn);
    }
    if let Some(table) = v["ata_smart_attributes"]["table"].as_array() {
        for row in table {
            if num(&row["raw"]["value"], 0.0, 1e18).as_f64().unwrap_or(0.0) > 0.0 {
                if row["id"] == 197 || row["id"] == 198 {
                    r["status"] = json!("fail");
                    smart_said(&mut r, "bad_sectors");
                } else if row["id"] == 5 && r["status"] == "pass" {
                    r["status"] = json!("warning");
                    smart_said(&mut r, "spare_sectors");
                }
            }
        }
    }
    if code >= 0 && code & 0b11111000 != 0 && r["status"] == "pass" {
        r["status"] = json!("warning");
        smart_said(&mut r, "smart_errors");
    }
    r
}
/// SMART readings kept from the last collection, one per drive.
const SMART_KEPT: usize = 20;
/// The `keep` newest SMART readings (by when each drive was checked). Keeping by name
/// instead would keep a drive long gone and drop one in use, which would then be asked
/// again on every collection.
fn smart_kept(saved: &Value, keep: usize) -> Value {
    let mut rows: Vec<(&String, &Value)> = saved.as_object().into_iter().flatten().collect();
    let checked = |row: &Value| row["checked_at"].as_f64().unwrap_or(0.0);
    rows.sort_by(|a, b| checked(b.1).total_cmp(&checked(a.1)));
    json!(rows
        .into_iter()
        .take(keep)
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect::<serde_json::Map<_, _>>())
}
/// The smartctl command for disk `dev`. A SATA disk (/dev/sdX) is also asked for its
/// device statistics, where a SATA SSD says how worn it is (sata_wear); an NVMe disk says
/// so in its own health log, and is not asked for an ATA log.
fn smart_command(dev: &str) -> Vec<&str> {
    let mut args = vec!["smartctl", "--json", "--health", "--attributes"];
    if dev.starts_with("/dev/sd") {
        args.push("--log=devstat");
    }
    args.extend(["--nocheck=standby", dev]);
    args
}
fn smart(source: &str, identity: &str, cache: &mut Value, now: f64, interval: f64) -> Value {
    let Some(dev) = device(source) else {
        return json!({"status":"unknown","reason":NO_ONE_DISK,"checked_at":null});
    };
    let key = format!("{identity}|{dev}");
    let old = &cache[&key];
    let stamp = num(&old["checked_at"], 0.0, now).as_f64();
    // A reading with a finding this release does not know is asked again; a known one is
    // said in this release's words.
    let known = smart_code(old);
    if let (Some(code), true, true) = (
        known,
        ["pass", "warning", "fail", "unknown"].contains(&text(&old["status"])),
        stamp.is_some_and(|s| now - s < interval),
    ) {
        let mut kept = json!({"status":old["status"],"temperature":num(&old["temperature"],1.0,150.0),"wear_percent":num(&old["wear_percent"],0.0,1000.0),"checked_at":old["checked_at"]});
        smart_said(&mut kept, code);
        return kept;
    }
    let (code, s) = probe(&smart_command(&dev), 15);
    let v: Value = serde_json::from_str(&s).unwrap_or_else(|_| empty());
    let mut r = smart_summary(&v, code);
    r["checked_at"] = json!(now);
    cache[&key] = r.clone();
    r
}
/// Drives whose space check has not answered yet (a hung drive): not asked again until
/// that one answers, so a stuck drive never piles up waiting threads.
static ASKING: std::sync::Mutex<Vec<PathBuf>> = std::sync::Mutex::new(Vec::new());
/// `ask()` about `key`, on a thread of its own: None when it gives no answer within
/// `max` (it is left to finish alone) or is still busy with an earlier question.
fn answered_within<T: Send + 'static>(
    key: &Path,
    max: std::time::Duration,
    ask: impl FnOnce() -> Option<T> + Send + 'static,
) -> Option<T> {
    {
        let mut asking = ASKING.lock().ok()?;
        if asking.iter().any(|p| p == key) {
            return None;
        }
        asking.push(key.to_path_buf());
    }
    let owned = key.to_path_buf();
    let handle = std::thread::spawn(move || {
        let answer = ask();
        if let Ok(mut asking) = ASKING.lock() {
            asking.retain(|p| *p != owned);
        }
        answer
    });
    common::joined(handle, max).flatten()
}
/// A drive's space. Asking a hung drive blocks until it answers, so the question is
/// asked aside: no answer within 5 seconds shows the drive as unavailable, and the
/// rest of the dashboard carries on.
fn usage(path: &Path) -> Option<(u64, u64, bool)> {
    let owned = path.to_path_buf();
    answered_within(path, std::time::Duration::from_secs(5), move || {
        statvfs_usage(&owned)
    })
}
/// (space, used, mounted read-only): a drive that met write errors (a NAS disk that lost
/// its connection for long, say) is turned read-only by Linux, and the apps' writes fail.
fn statvfs_usage(path: &Path) -> Option<(u64, u64, bool)> {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let s = CString::new(path.as_os_str().as_bytes()).ok()?;
    let mut stat = std::mem::MaybeUninit::<libc::statvfs>::uninit();
    // SAFETY: a NUL-terminated path and a buffer of the type statvfs fills on success.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    if unsafe { libc::statvfs(s.as_ptr(), stat.as_mut_ptr()) } != 0 {
        return None;
    }
    // SAFETY: statvfs returned 0, so it filled the buffer.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let stat = unsafe { stat.assume_init() };
    let (total, used) = space(stat.f_blocks, stat.f_bfree, stat.f_bavail, stat.f_frsize)?;
    let mounts = fs::read_to_string("/proc/self/mountinfo").unwrap_or_default();
    let look = fs::symlink_metadata(path);
    Some((total, used, turned_read_only(&mounts, path, &look)))
}
/// (space the apps can use, used), as `df` counts them: the part of the drive kept for
/// the system (5% on ext4 unless changed) is not free for the apps, so a drive they
/// have filled reads 100%, not 95%.
fn space(blocks: u64, free: u64, available: u64, block: u64) -> Option<(u64, u64)> {
    let used = blocks.checked_sub(free)?.checked_mul(block)?;
    Some((
        used.checked_add(available.min(free).checked_mul(block)?)?,
        used,
    ))
}
/// Said of a drive on a NAS in place of its SMART health.
const NAS_HEALTH: &str =
    "Your network storage box (NAS) watches the health and RAID of its disks. Keep the NAS's own alerts switched on";
/// The drive `key` was chosen on a network storage box (storage.<key>.network, setup).
fn on_nas(cfg: &Value, key: &str) -> bool {
    key != "os" && cfg["storage"][key]["network"].is_object()
}
/// A drive on a NAS: marked so, and what the NAS check (nas_watch.rs) found when it last
/// ran: it runs as its own service (this collector sees the drives read-only), and one
/// older than three minutes says nothing. Linux still shows an aborted ext4 as mounted
/// "rw" (statvfs says so too): only a write tells.
fn nas_drive(r: &mut Value, key: &str, now: f64) {
    let seen = common::json(Path::new(*crate::nas_watch::STATE), 64000);
    nas_drive_as_seen(r, &seen, nas_verdict(&seen, key, now, nas_check_busy));
}
/// `nas_drive` with the NAS check's record (`seen`) and its verdict for this drive. A
/// drive mounted where it should be whose space got no answer (UNANSWERED) is, on a NAS,
/// what a NAS that stopped answering looks like (a shared folder's space is asked of the
/// NAS itself): with the check's "waits" it is the drive waiting, not a drive gone, so it
/// is not said as disconnected with its apps stopped.
fn nas_drive_as_seen(r: &mut Value, seen: &Value, verdict: Option<&str>) {
    r["network"] = json!(true);
    let unanswered = r["status"] == UNANSWERED;
    if r["status"] != "mounted" && !unanswered {
        return;
    }
    match verdict {
        Some("fails") => r["read_only"] = json!(true),
        Some("waits") => {
            r["waiting"] = json!(true);
            r["status"] = json!("mounted");
        }
        _ => {}
    }
    if seen["held"] == true {
        r["held_by_nas_watch"] = json!(true);
    }
}
/// Seconds after which readings taken every `interval` seconds count as late: two
/// intervals and 30 s for a slow run, never under 3 minutes (so a slow minute never
/// alerts). Readers also allow readings up to LATE_AHEAD s ahead, for a clock a little off.
pub(crate) fn late_after(interval: u64) -> u64 {
    (2 * interval + 30).max(180)
}
pub(crate) const LATE_AHEAD: f64 = 60.0;
/// What the NAS check found for drive `key`: its record when recent; with an old record and
/// a check still at work (`busy`), "waits": its test write hangs, as on a NAS that does not
/// answer. An old record alone must not read as the drive being back.
fn nas_verdict<'a>(
    seen: &'a Value,
    key: &str,
    now: f64,
    busy: impl Fn() -> bool,
) -> Option<&'a str> {
    let fresh = seen["at"]
        .as_f64()
        .is_some_and(|t| (now - 180.0..=now + 60.0).contains(&t));
    if fresh {
        seen["drives"][key].as_str()
    } else {
        busy().then_some("waits")
    }
}
/// The NAS check is at work right now (its service starting: a check runs as a oneshot).
fn nas_check_busy() -> bool {
    common::command(
        &[
            "systemctl",
            "is-active",
            common::shared("nas_watch", "service"),
        ],
        5,
    )
    .is_ok_and(|(_, state)| state.trim() == "activating")
}
/// The NAS connections this PC keeps (network_storage.targets in the settings) and how
/// each is, from Linux's iSCSI sessions (/sys/class/iscsi_session/session<n>): null when
/// no drive is on a NAS.
fn network_storage(cfg: &Value, sessions: &Path) -> Value {
    let wanted: Vec<&str> = cfg["network_storage"]["targets"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|t| t.len() <= 223 && t.bytes().all(|b| b.is_ascii_graphic()))
        .collect();
    if cfg["network_storage"]["wanted"] != true || wanted.is_empty() {
        return Value::Null;
    }
    let mut seen = std::collections::BTreeMap::new();
    for entry in fs::read_dir(sessions).into_iter().flatten().flatten() {
        let read = |name: &str| {
            common::bytes(&entry.path().join(name), 4096)
                .map(|b| String::from_utf8_lossy(&b).trim().to_string())
                .unwrap_or_default()
        };
        seen.insert(read("targetname"), read("state"));
    }
    let targets: Vec<Value> = wanted
        .iter()
        .map(|t| {
            let state = seen.get(*t).map(String::as_str).unwrap_or("");
            json!({"target": t, "state": match state {
                "LOGGED_IN" => "connected",
                "FAILED" | "FREE" => "lost",
                "" => "not_connected",
                _ => "reconnecting",
            }})
        })
        .collect();
    json!({"portal": chars(text(&cfg["network_storage"]["portal"]), 80), "targets": targets})
}
/// The status of a drive mounted where it should be whose space got no answer in time.
const UNANSWERED: &str = "unavailable";
/// A mounted drive's row filled in: its size and use, read-only, filesystem errors and
/// health. `drive`: (id, folder, device, filesystem type, expected UUID).
fn mounted_details(
    r: &mut Value,
    cfg: &Value,
    cache: &mut Value,
    now: f64,
    drive: (&str, &Path, &str, &str, Option<&str>),
) {
    let (key, path, source, fs, expected) = drive;
    match usage(path) {
        Some((total, used, read_only)) if total > 0 => {
            r["total"] = json!(total);
            r["used"] = json!(used);
            r["used_percent"] = json!(round(100.0 * used as f64 / total as f64));
            if read_only && key != "os" {
                r["read_only"] = json!(true);
            }
        }
        _ => r["status"] = json!(UNANSWERED),
    }
    // Errors Linux met on the filesystem (a cable, a NAS away for long): it may have
    // turned read-only, or may still hold half-written changes.
    if fs == "ext4" || key == "os" {
        if let Some(n) = common::ext4_errors(source, Path::new("/sys/fs/ext4")).filter(|n| *n > 0) {
            r["fs_errors"] = json!(n);
        }
    }
    r["smart"] = if on_nas(cfg, key) {
        // This PC sees no SMART or RAID state through iSCSI: the NAS does.
        json!({"status":"nas","reason":NAS_HEALTH,"checked_at":null})
    } else {
        smart(
            source,
            expected.unwrap_or(source),
            cache,
            now,
            cfg["dashboard"]["smart_interval_seconds"]
                .as_f64()
                .unwrap_or(1800.0),
        )
    };
}
/// What a drive beyond the two holds, for its card's name: the kinds of files placed
/// on it ("locations") and the apps installed on it ("installed"), as the settings say.
fn extra_drive_name(cfg: &Value, drive: &str) -> String {
    let on_it = |section: &str| -> Vec<String> {
        cfg[section]
            .as_object()
            .into_iter()
            .flatten()
            .filter(|(_, placed)| placed.as_str() == Some(drive))
            .map(|(what, _)| chars(what, 20))
            .collect()
    };
    let mut holds: Vec<String> = on_it("locations")
        .iter()
        .map(|kind| crate::storage::kind_name(kind))
        .collect();
    // A drive that holds only a folder the Media folders page made is named by that folder.
    holds.extend(
        common::made_on(cfg, drive)
            .iter()
            .map(|kind| match kind.as_str() {
                "movies" => "Films".to_string(),
                "tv" => "Shows".to_string(),
                other => crate::storage::kind_name(other),
            }),
    );
    holds.dedup();
    holds.extend(
        on_it("installed")
            .iter()
            .map(|app| shown_app(app).to_string()),
    );
    let sentence = if holds.is_empty() {
        "Extra drive {drive}"
    } else {
        "Extra drive {drive} ({holds})"
    };
    filled(
        sentence,
        &[
            ("drive", &Technical(drive)),
            ("holds", &listed(&holds, How::Plain)),
        ],
    )
}
/// The drives the cards show: the disk Linux runs from, the two every server has, and
/// every other drive something is placed on, each as (id, name, where it is mounted, the
/// UUID it must have, its filesystem).
type DriveCard = (String, String, PathBuf, Option<String>, String);
fn storage_rows(cfg: &Value) -> Result<Vec<DriveCard>> {
    let saved = |key: &str, field: &str| text(&cfg["storage"][key][field]).to_string();
    let mut rows = vec![
        (
            "os".to_string(),
            "System drive".to_string(),
            PathBuf::from("/"),
            None,
            String::new(),
        ),
        (
            "data_ssd".to_string(),
            "Apps drive".to_string(),
            common::unlooked_mount_path(text(&cfg["data_mount"]))?,
            Some(saved("data_ssd", "uuid")),
            saved("data_ssd", "fstype"),
        ),
        (
            "media_hdd".to_string(),
            "Media drive".to_string(),
            common::unlooked_mount_path(text(&cfg["media_mount"]))?,
            Some(saved("media_hdd", "uuid")),
            saved("media_hdd", "fstype"),
        ),
    ];
    for drive in common::drives_watched(cfg) {
        if let Some(folder) = common::drive_folder(cfg, &drive) {
            let name = extra_drive_name(cfg, &drive);
            let (uuid, fs) = (saved(&drive, "uuid"), saved(&drive, "fstype"));
            rows.push((drive, name, folder, Some(uuid), fs));
        }
    }
    Ok(rows)
}
fn storage(cfg: &Value, cache: &mut Value, now: f64) -> Result<(Value, Vec<Value>, bool, bool)> {
    let mut disks = vec![];
    let mut mounted = vec![];
    let mut data_ok = false;
    let mut media_ok = false;
    for (key, name, path, expected, fs) in storage_rows(cfg)? {
        let (key, name, expected, fs) = (
            key.as_str(),
            name.as_str(),
            expected.as_deref(),
            fs.as_str(),
        );
        let info = app_drive(cfg, key, &path, expected, fs);
        let mut r = drive_row(key, name, &path, &info["status"]);
        if holds_photos(cfg, &path) {
            r["photos"] = json!(true);
        }
        if info["status"] == "mounted" {
            let source = text(&info["source"]);
            mounted_details(&mut r, cfg, cache, now, (key, &path, source, fs, expected));
            mounted.push(json!({"id":key,"name":name,"source":source,"mount":path,"fstype":fs,"uuid":expected.unwrap_or("")}));
        }
        // Only a drive that answered is read any further: a NAS drive waiting for its NAS
        // holds every read.
        let answered = r["status"] == "mounted";
        if on_nas(cfg, key) {
            nas_drive(&mut r, key, now);
        }
        if key == "data_ssd" {
            data_ok = answered;
        }
        if key == "media_hdd" {
            media_ok = answered;
        }
        if r["status"] != "mounted" && !["os", "data_ssd"].contains(&key) {
            r["apps"] = json!(apps_on_drive(cfg, key));
        }
        disks.push(r)
    }
    Ok((json!(disks), mounted, data_ok, media_ok))
}
/// One drive's row in the readings before its details are known: its space ("total"
/// and "used", in bytes) is filled in once it is mounted (mounted_details). Whatever
/// reads a drive's row (the page, the alerts, Ask Neko's summary) reads this shape.
pub(crate) fn drive_row(key: &str, name: &str, path: &Path, status: &Value) -> Value {
    json!({"id":key,"name":name,"mount":path,"status":status,"total":null,"used":null,"used_percent":null,"smart":{"status":"unknown","checked_at":null}})
}
/// The NekoServer drives (by their ids and names) an array holds: the SSD mounted from
/// /dev/md0 belongs to the RAID1 row md0, so its alerts can say which drive is at risk.
fn locate_arrays(rows: &mut [Value], mounted: &[Value]) {
    for row in rows.iter_mut() {
        let Some(name) = row["id"].as_str().and_then(|id| id.strip_prefix("md-")) else {
            continue;
        };
        let pattern = Regex::new(&format!("^/dev/{}(p[0-9]+)?$", regex::escape(name))).unwrap();
        let holders: Vec<&Value> = mounted
            .iter()
            .filter(|m| pattern.is_match(text(&m["source"])))
            .collect();
        row["holds"] = json!(holders.iter().map(|m| m["id"].clone()).collect::<Vec<_>>());
        row["holds_names"] = json!(holders
            .iter()
            .map(|m| m["name"].clone())
            .collect::<Vec<_>>());
    }
}
/// A member drive's SMART health, folded into its array row: a member whose SMART fails
/// marks the whole array as failing, so the drive is replaced before it takes the array
/// down with it.
fn member_smart(row: &mut Value, cache: &mut Value, now: f64, interval: f64) {
    let mut failing: Option<String> = None;
    for member in row["members"].as_array_mut().into_iter().flatten() {
        let device = text(&member["device"]).to_string();
        if device.is_empty() {
            continue;
        }
        let health = smart(
            &format!("/dev/{device}"),
            &format!("array-member:{device}"),
            cache,
            now,
            interval,
        );
        if health["status"] == "fail" && failing.is_none() {
            failing = Some(format!(
                "The drive {device} may fail soon. {}. Replace it before the whole array fails.",
                text(&health["reason"])
            ));
        }
        member["smart"] = json!({"status": health["status"], "reason": health["reason"]});
    }
    if let Some(reason) = failing {
        if ["healthy", "warning", "rebuilding"].contains(&text(&row["status"])) {
            row["status"] = json!("failing");
            row["reason"] = json!(reason);
        }
    }
}
/// The health of every RAID array and Btrfs pool: the snapshot's "arrays" rows.
fn arrays_section(mounted: &[Value], cache: &mut Value, now: f64, interval: f64) -> Value {
    let mut rows = crate::array_health::md_arrays(Path::new("/sys/block"));
    locate_arrays(&mut rows, mounted);
    for m in mounted {
        if m["fstype"] != "btrfs" || text(&m["uuid"]).is_empty() {
            continue;
        }
        let uuid = text(&m["uuid"]).to_string();
        let sys = Path::new("/sys/fs/btrfs").join(&uuid);
        let mut missing = vec![];
        let mut devices = 0;
        for entry in std::fs::read_dir(sys.join("devinfo"))
            .into_iter()
            .flatten()
            .flatten()
        {
            devices += 1;
            let flag = std::fs::read_to_string(entry.path().join("missing")).unwrap_or_default();
            if flag.trim() == "1" {
                missing.push(format!("device {}", entry.file_name().to_string_lossy()));
            }
        }
        let (code, stats) = common::probe(&["btrfs", "device", "stats", text(&m["mount"])], 15);
        let mut row =
            crate::array_health::btrfs_pool(&uuid, (code == 0).then_some(stats.as_str()), &missing);
        // Only a pool, or a drive with something to say, earns a row of its own: a
        // healthy single Btrfs drive's health is already on its drive card. A pool whose
        // counters can't be read stays listed as unknown (the kernel still lists its
        // drives): dropped, its open alert would be taken as stopped on purpose.
        let members = row["members"].as_array().map(|m| m.len()).unwrap_or(0);
        if !shown_as_pool(members, devices, text(&row["status"])) {
            continue;
        }
        row["holds"] = json!([m["id"]]);
        row["holds_names"] = json!([m["name"]]);
        row["name"] = json!(format!("Btrfs drives of the {}", text(&m["name"])));
        rows.push(row);
    }
    for row in rows.iter_mut() {
        if row["id"].as_str().is_some_and(|id| id.starts_with("md-")) {
            member_smart(row, cache, now, interval);
        }
    }
    json!(rows)
}
/// Whether a Btrfs filesystem gets a row of its own: a pool (two drives or more, by its
/// counters or by the kernel's list), or one with something to say.
fn shown_as_pool(members: usize, devices: usize, status: &str) -> bool {
    members.max(devices) >= 2 || !["healthy", "unknown"].contains(&status)
}
/// Bytes from a size Docker prints ("512MiB", "1.2GiB", "800kB").
fn docker_size(text: &str) -> Option<f64> {
    let text = text.trim();
    let split = text.find(|c: char| c.is_ascii_alphabetic())?;
    let value = text[..split].trim().parse::<f64>().ok()?;
    let unit = match &text[split..] {
        "B" => 1.0,
        "kB" | "KB" => 1e3,
        "KiB" => 1024.0,
        "MB" => 1e6,
        "MiB" => 1024.0 * 1024.0,
        "GB" => 1e9,
        "GiB" => 1024.0 * 1024.0 * 1024.0,
        "TB" => 1e12,
        "TiB" => 1024f64.powi(4),
        _ => return None,
    };
    Some((value * unit).round())
}
/// CPU (% of one core) and memory of each running container, keyed by short ID.
fn docker_stats(output: &str) -> std::collections::HashMap<String, (f64, f64)> {
    let mut out = std::collections::HashMap::new();
    for line in output.lines() {
        let Ok(v) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        let id = text(&v["ID"]);
        let cpu = text(&v["CPUPerc"])
            .trim_end_matches('%')
            .parse::<f64>()
            .ok();
        let memory = text(&v["MemUsage"]).split('/').next().and_then(docker_size);
        if let (12.., Some(cpu), Some(memory)) = (id.len(), cpu, memory) {
            out.insert(id[..12].to_string(), (cpu, memory));
        }
    }
    out
}
/// The NekoServer app a container belongs to (its Compose project is neko-<app>).
fn app_of(labels: &std::collections::BTreeMap<String, String>) -> Option<&str> {
    let app = labels
        .get("com.docker.compose.project")?
        .strip_prefix("neko-")?;
    APPS.iter().find(|a| a.0 == app).map(|a| a.0)
}
/// The apps with their state and health, and each container's app and Compose service
/// (the dashboard names processes by them, and keeps databases out of reach).
/// `data` is the app SSD while it is mounted: an app setup never got to (no Compose file
/// there, and no container) is "not_set_up", not an app that stopped working.
fn applications(
    cfg: &Value,
    report: Option<&MediaReport>,
    data: Option<&Path>,
) -> (Value, Value, Value) {
    let (code, records) = docker_records();
    // Which app each container belongs to (the dashboard names processes by it),
    // and how much CPU and memory each app's containers use together.
    let (containers, services) = container_owners(&records);
    let usage = container_usage(&records);
    let starts = container_starts(&records);
    let now = common::now();
    let selected = common::media_services(cfg);
    let mut out = vec![];
    for &(app, name, description, port) in APPS.iter() {
        if !chosen_app(cfg, &selected, app) {
            continue;
        }
        let (state, health, up_for) = app_state(&records, app, (code, data), (&starts, now));
        let (cpu, memory) = app_load(&containers, &usage, app);
        // Its name, description and ports from the shared list, so the page and the
        // collector word them the same way.
        out.push(json!({"id":app,"name":name,"description":description,"state":state,"health":health,"responding":responding(report,app,up_for),"url":format!("http://127.0.0.1:{port}/"),"port":port,"tailnet":common::tailnet_port(app),"cpu_percent":cpu,"memory_used":memory}));
    }
    (
        json!(out),
        Value::Object(containers),
        Value::Object(services),
    )
}
/// Whether `app` was chosen at setup (`selected`: the media apps chosen).
fn chosen_app(cfg: &Value, selected: &[&str], app: &str) -> bool {
    selected.contains(&app)
        || (app == "immich" && common::immich_wanted(cfg))
        || (app == "nextcloud" && cfg["nextcloud"]["enabled"] == true)
}
/// The Compose service that is `app` itself (Immich's server, beside its database).
fn compose_service(app: &str) -> &str {
    if app == "immich" {
        "immich-server"
    } else {
        app
    }
}
/// An app's state, health and time up, from its one container. `code`: the exit code of
/// `docker ps` (not 0: Docker did not answer); `data`: the app SSD while it is mounted.
fn app_state<'a>(
    records: &'a [Container],
    app: &str,
    (code, data): (i32, Option<&Path>),
    (starts, now): (&[(String, f64)], f64),
) -> (&'a str, &'static str, Option<f64>) {
    let project = format!("neko-{app}");
    let service = compose_service(app);
    let found = records
        .iter()
        .filter(|(l, _)| {
            l.get("com.docker.compose.project") == Some(&project)
                && l.get("com.docker.compose.service").map(String::as_str) == Some(service)
        })
        .collect::<Vec<_>>();
    match found.as_slice() {
        [(_, v)] => container_state(v, starts, now),
        [] if data.is_some_and(|d| !set_up(d, app)) => ("not_set_up", "unknown", None),
        [] if code != 0 => ("unknown", "unknown", None),
        [] => ("missing", "unknown", None),
        _ => ("ambiguous", "unknown", None),
    }
}
/// A Docker container's Compose labels and its `docker ps` record.
type Container = (std::collections::BTreeMap<String, String>, Value);
/// How long the list of containers may take, in seconds: less than DOCKER_ANSWERS, so that
/// the readings still come within the collector's own limit (modules/dashboard.py, 180 s).
const DOCKER_LIST: u64 = 45;
/// Every container Docker knows, with the exit code of `docker ps` (not 0: Docker did
/// not answer, and no container is known).
fn docker_records() -> (i32, Vec<Container>) {
    let (code, s) = probe(
        &[
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "ps",
            "-a",
            // The format prints every field, so without this Docker adds up each container's files.
            "--size=false",
            "--format",
            "{{json .}}",
        ],
        DOCKER_LIST,
    );
    let mut records = vec![];
    if code != 0 {
        return (code, records);
    }
    for line in s.lines() {
        if let Ok(v) = serde_json::from_str::<Value>(line) {
            let labels = text(&v["Labels"])
                .split(',')
                .filter_map(|s| s.split_once('='))
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect::<std::collections::BTreeMap<_, _>>();
            records.push((labels, v));
        }
    }
    (code, records)
}
/// Each app container's app and Compose service, by its short ID.
fn container_owners(
    records: &[Container],
) -> (
    serde_json::Map<String, Value>,
    serde_json::Map<String, Value>,
) {
    let mut containers = serde_json::Map::new();
    let mut services = serde_json::Map::new();
    for (labels, v) in records {
        if let (Some(app), id) = (app_of(labels), text(&v["ID"])) {
            if id.len() >= 12 {
                containers.insert(id[..12].to_string(), json!(app));
                let service = labels
                    .get("com.docker.compose.service")
                    .map_or("", String::as_str);
                services.insert(id[..12].to_string(), json!(chars(service, 64)));
            }
        }
    }
    (containers, services)
}
/// The CPU and memory each running container uses, asked only while one runs.
fn container_usage(records: &[Container]) -> std::collections::HashMap<String, (f64, f64)> {
    if !records.iter().any(|(_, v)| v["State"] == "running") {
        return Default::default();
    }
    let (code, out) = probe(
        &[
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "stats",
            "--no-stream",
            "--format",
            "{{json .}}",
        ],
        30,
    );
    if code == 0 {
        docker_stats(&out)
    } else {
        Default::default()
    }
}
/// When each running app container last started, exactly (Docker's own "Up 5
/// minutes" is rounded down, which could make a newer check look older than it).
fn container_starts(records: &[Container]) -> Vec<(String, f64)> {
    let running: Vec<&str> = records
        .iter()
        .filter(|(labels, v)| v["State"] == "running" && app_of(labels).is_some())
        .map(|(_, v)| text(&v["ID"]))
        .filter(|id| !id.is_empty() && id.bytes().all(|b| b.is_ascii_hexdigit()))
        .collect();
    if running.is_empty() {
        return Default::default();
    }
    let mut args = vec![
        "docker",
        "--host",
        "unix:///var/run/docker.sock",
        "inspect",
        "--format",
        "{{.Id}} {{.State.StartedAt}}",
    ];
    args.extend(&running);
    let (code, out) = probe(&args, 15);
    if code == 0 {
        started_at(&out)
    } else {
        Default::default()
    }
}
/// An app's one container: its state, its health and how long it has been up.
fn container_state<'a>(
    v: &'a Value,
    starts: &[(String, f64)],
    now: f64,
) -> (&'a str, &'static str, Option<f64>) {
    let state = if [
        "running",
        "exited",
        "restarting",
        "paused",
        "created",
        "dead",
    ]
    .contains(&text(&v["State"]))
    {
        text(&v["State"])
    } else {
        "unknown"
    };
    let status = text(&v["Status"]);
    let id = text(&v["ID"]);
    let up_for = starts
        .iter()
        .find(|(full, _)| !id.is_empty() && full.starts_with(id))
        .map(|(_, at)| (now - at).max(0.0));
    let health = if status.contains("(unhealthy)") {
        "unhealthy"
    } else if status.contains("(health: starting)") {
        "starting"
    } else if status.contains("(healthy)") {
        "healthy"
    } else {
        "not_defined"
    };
    (state, health, up_for)
}
/// The CPU (percent) and memory an app's containers use together; null while none
/// was measured.
fn app_load(
    containers: &serde_json::Map<String, Value>,
    usage: &std::collections::HashMap<String, (f64, f64)>,
    app: &str,
) -> (Value, Value) {
    let mine = containers
        .iter()
        .filter(|(_, owner)| *owner == app)
        .filter_map(|(id, _)| usage.get(id))
        .collect::<Vec<_>>();
    if mine.is_empty() {
        return (Value::Null, Value::Null);
    }
    (
        json!(round(mine.iter().map(|u| u.0).sum::<f64>())),
        json!(mine.iter().map(|u| u.1).sum::<f64>()),
    )
}
/// Whether the TV step (Steam Big Picture) is set up: its report is on the app SSD
/// (modules/tv.py writes it once the TV shortcuts are in place) and the TV was not
/// switched off since ("wanted": false under "tv", which the collector's settings carry,
/// modules/dashboard.py collector_settings). Not said while the SSD is missing, so the
/// page keeps what it showed.
fn tv(cfg: &Value, data: Option<&Path>) -> Value {
    let on = cfg["tv"]["wanted"] != false;
    match data {
        Some(d) => json!({"set_up": on && d.join("reports/tv-setup.json").is_file()}),
        None if !on => json!({"set_up": false}),
        None => json!({"set_up": null}),
    }
}
/// The AI assistant, for the dashboard's Ask Neko page (shown only when it is set up):
/// chosen in setup ("wanted" under "assistant", which the collector's settings carry)
/// and its model named in setup's report on the app SSD, with the memory and processor
/// share it may use. Not said while the SSD is missing, so the page keeps what it showed.
fn assistant(cfg: &Value, data: Option<&Path>) -> Value {
    let chosen = cfg["assistant"]["wanted"] == true;
    let Some(d) = data else {
        return json!({"set_up": if chosen { Value::Null } else { json!(false) }});
    };
    let report = common::json(&d.join("reports/assistant.json"), 64000);
    match report["model"].as_str() {
        // question_chars: how much of a question Neko reads, so the page can say so.
        Some(model) if chosen => json!({"set_up": true, "model": chars(model, 64),
            "memory": chars(report["memory"].as_str().unwrap_or(""), 16),
            "cpus": chars(report["cpus"].as_str().unwrap_or(""), 8),
            "question_chars": crate::assist::QUESTION_CHARS}),
        _ => json!({"set_up": false}),
    }
}
/// Setup writes an app's Compose file last, once its settings are in place (media.py,
/// photos.py, nextcloud.py): without one, setup has not set the app up yet.
fn set_up(data: &Path, app: &str) -> bool {
    data.join("compose").join(app).join("compose.yaml").exists()
}
/// NVIDIA cards: only root can ask the driver, so the collector does it for the
/// dashboard (which matches each row to its card by PCI address).
fn gpu_telemetry() -> Value {
    let (code, out) = probe(
        &[
            "nvidia-smi",
            "--query-gpu=pci.bus_id,name,utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ],
        5,
    );
    if code != 0 {
        return json!([]);
    }
    json!(parse_nvidia(&out))
}
fn parse_nvidia(out: &str) -> Vec<Value> {
    out.lines()
        .take(16)
        .filter_map(|line| {
            let f = line.split(',').map(str::trim).collect::<Vec<_>>();
            if f.len() != 5 || !f[0].contains(':') {
                return None;
            }
            let n = |s: &str| s.parse::<f64>().ok().filter(|v| v.is_finite() && *v >= 0.0);
            Some(json!({"bus": chars(f[0], 20), "name": chars(f[1], 100),
                "percent": n(f[2]).filter(|v| *v <= 100.0),
                "memory_used": n(f[3]).map(|m| m * 1024.0 * 1024.0),
                "memory_total": n(f[4]).map(|m| m * 1024.0 * 1024.0)}))
        })
        .collect()
}
/// What starts by itself when the computer boots, in people's words. Only units
/// that are installed are listed.
pub(crate) static STARTUP: std::sync::LazyLock<Vec<(&str, &str)>> =
    std::sync::LazyLock::new(|| {
        vec![
            ("docker.service", "Apps (Docker)"),
            ("tailscaled.service", "Phone access (Tailscale)"),
            ("nekoserver-dashboard.service", "This dashboard"),
            ("nekoserver-dashboard-collect.timer", "Dashboard readings"),
            ("nekoserver-control.service", "Fan & light control"),
            ("nekoserver-openrgb.service", "RGB lighting (OpenRGB)"),
            // Arch's name and Debian/Ubuntu's; only the installed one is listed.
            ("smb.service", "Shared folders (Samba)"),
            ("smbd.service", "Shared folders (Samba)"),
            ("nekoserver-hdd-policy.service", "Drive power settings"),
            (
                "nekoserver-gateway-lan.service",
                "Home network gateway (HTTPS)",
            ),
            (
                "nekoserver-app-resume.service",
                "Restart apps after a backup stopped half way",
            ),
            (
                "nekoserver-host-resume.service",
                "Finish a server settings backup that stopped half way",
            ),
            (
                "nekoserver-switch-off-resume.service",
                "Start your apps and check your drives after Prepare to switch off",
            ),
            (
                "nekoserver-maintenance-resume.service",
                "Finish an app update or monthly check that stopped half way",
            ),
            (
                "nekoserver-app-backup.timer",
                common::job_name("applications"),
            ),
            ("nekoserver-host-backup.timer", common::job_name("host")),
            ("nekoserver-music-backup.timer", common::job_name("music")),
            (
                "nekoserver-photo-backup.timer",
                common::job_name("external"),
            ),
            (
                "nekoserver-maintenance.timer",
                common::job_name("maintenance"),
            ),
            ("nekoserver-updates.timer", common::job_name("updates")),
            (
                "nekoserver-update-check.timer",
                common::job_name("update_check"),
            ),
            ("nekoserver-media-health.timer", "App health checks"),
            ("nekoserver-favourite-shows.timer", "Favourite shows"),
            ("nekoserver-heartbeat.timer", "Outage warnings"),
            ("nekoserver-notifications.timer", "Phone alerts"),
        ]
    });
/// Services that run all the time once started (not one-shot resume services or
/// timers): "inactive" means they are down, not finished.
pub(crate) fn stays_running(unit: &str) -> bool {
    unit.ends_with(".service")
        && !unit.ends_with("-resume.service")
        && unit != "nekoserver-hdd-policy.service"
}
/// The sockets that start a listed service when it is asked for (the dashboard's): asked
/// about too, so a service resting until then is not taken for stopped.
const STARTUP_SOCKETS: &[&str] = &["nekoserver-dashboard.socket"];
fn startup() -> Value {
    let mut args = vec![
        "systemctl",
        "show",
        "--property=Id,LoadState,UnitFileState,ActiveState,TriggeredBy,Job",
    ];
    args.extend(STARTUP.iter().map(|u| u.0));
    args.extend(STARTUP_SOCKETS);
    let (code, out) = probe(&args, 15);
    if code != 0 {
        return json!([]);
    }
    json!(parse_startup(&out))
}
fn parse_startup(out: &str) -> Vec<Value> {
    // A name that is an alias of another listed unit (Debian's smb.service is a link to
    // smbd.service) is answered with that unit's Id: each unit is listed once.
    let mut seen = std::collections::HashSet::new();
    let blocks: Vec<std::collections::HashMap<&str, &str>> = out
        .split("\n\n")
        .map(|block| block.lines().filter_map(|l| l.split_once('=')).collect())
        .collect();
    // A service that rests until its socket starts it (the dashboard does) reads as
    // "inactive" while nobody has it open; a listening socket stands for it, so the page
    // never says the very dashboard showing it is not running.
    let listening = |name: &str| {
        blocks
            .iter()
            .any(|b| b.get("Id") == Some(&name) && b.get("ActiveState") == Some(&"active"))
    };
    blocks
        .iter()
        .filter_map(|fields| {
            let id = *fields.get("Id")?;
            let label = STARTUP.iter().find(|u| u.0 == id)?.1;
            if fields.get("LoadState") != Some(&"loaded") || !seen.insert(id) {
                return None;
            }
            let file = fields.get("UnitFileState").copied().unwrap_or("");
            // "static" units start because something else needs them.
            let enabled = ["enabled", "enabled-runtime", "static", "alias"].contains(&file);
            let mut active = fields.get("ActiveState").copied().unwrap_or("unknown");
            let socket = fields.get("TriggeredBy").copied().unwrap_or("");
            if active == "inactive"
                && !socket.is_empty()
                && socket.split_whitespace().any(&listening)
            {
                active = "active";
            }
            // A start still queued (at boot, the control service waits for Docker, slow
            // on a slow disk) reads "inactive" with a job: it is starting, not stopped.
            if active == "inactive" && fields.get("Job").is_some_and(|j| !j.is_empty()) {
                active = "activating";
            }
            Some(json!({"unit": id, "name": label, "enabled": enabled, "active": active}))
        })
        .collect()
}
/// What to do about a service that failed. The home gateway gives up after six tries
/// (gateway_tools.unit: StartLimitBurst) and then stays stopped until a drive comes
/// back, the NAS check or setup starts it: said, with the command that starts it now.
fn failed_advice(unit: &str) -> &'static str {
    match unit {
        "nekoserver-gateway-lan.service" => "It stopped trying after several failed starts. It stays stopped until a drive is connected again, the NAS check runs, or setup runs. Until then the apps' home addresses don't answer. The Tailscale addresses keep working. Once the drives are connected, you can start it now with two commands. The first is needed because a plain start is refused for up to 30 minutes after it stops trying: sudo systemctl reset-failed nekoserver-gateway-lan.service && sudo systemctl start nekoserver-gateway-lan.service. If it stops again, this command shows why: sudo journalctl -u nekoserver-gateway-lan.service",
        _ => "Its last start or run failed. The guide shows how to read its log, and setup can start it again.",
    }
}
/// The backup cards' job, listed only while they are switched on: a server without them
/// shows the jobs it always had. Never overdue: it writes only when a card is plugged in,
/// and a set left unwritten has its own reminder (alerts).
pub(crate) static CARDS_JOB: std::sync::LazyLock<Job> =
    std::sync::LazyLock::new(|| monitored("cards", "nekoserver-cards", f64::MAX));
/// Every monitored job of this server: JOBS, and the cards' job when it is on.
pub(crate) fn jobs_of(cfg: &Value) -> Vec<Job> {
    let mut all = JOBS.to_vec();
    if crate::cards::enabled(cfg) {
        all.push(*CARDS_JOB);
    }
    all
}
/// Why a job is intentionally not part of this server now (its app or backup switched
/// off), or None when its schedule is expected.
fn retired(cfg: &Value, key: &str) -> Option<&'static str> {
    use crate::system_update::{wanted, Kind};
    let immich = common::immich_wanted(cfg);
    match key {
        "music" if !common::media_group(cfg, "music") => {
            Some("Off, because Music (Navidrome) is not set up")
        }
        // Setup's answer to whether the job runs at all, by the rule its schedule is made
        // by (neko_common.music_backed_up): never worked out a second time here.
        "music" if cfg["music"]["backup_enabled"] == false => {
            Some("Off, because the music backup is turned off in your settings")
        }
        // The nightly app backup covers the media apps and Nextcloud: off when none of the
        // media apps is set up (their groups off, or a list of apps that is empty) and
        // Nextcloud is switched off (on unless "enabled" is false, as
        // neko_common.nextcloud_enabled reads it).
        "applications"
            if (cfg["media"]["services"].is_array() && common::media_services(cfg).is_empty()
                || !(common::media_group(cfg, "movies") || common::media_group(cfg, "music")))
                && cfg["nextcloud"]["enabled"] == false =>
        {
            Some("Off, because neither the media apps nor Nextcloud is set up")
        }
        "archive" | "database" if !immich => Some("Off, because Immich is not set up"),
        // "None for now" on setup's storage page (modules/storage.py OFFLINE_WANTED).
        "external"
            if cfg["photos"]["external_backup_wanted"] == false
                && cfg["photos"]["external_backup_uuid"]
                    .as_str()
                    .unwrap_or("")
                    .is_empty() =>
        {
            Some("Off, as you chose: no USB backup drive is set up")
        }
        "system_updates" if !wanted(cfg, Kind::Security) => {
            Some("Off, because the weekly security updates are turned off in setup. The setting is \"security_updates\": false")
        }
        "system_updates_monthly" if !wanted(cfg, Kind::All) => {
            Some("Off, because the monthly Linux updates are turned off in setup. The setting is \"system_updates_monthly\": false")
        }
        _ => None,
    }
}
/// The witnessed restore tests (acceptance.py manual tests) that show this backup can
/// be restored: one per kind of data it holds.
fn restore_tests(cfg: &Value, key: &str) -> Value {
    let immich = common::immich_wanted(cfg);
    let cloud = cfg["nextcloud"]["enabled"] == true;
    let tests: Vec<&str> = match key {
        "archive" | "database" => vec!["independent_restore"],
        "external" => [(immich, "independent_restore"), (cloud, "cloud_restore")]
            .into_iter()
            .filter_map(|(on, test)| on.then_some(test))
            .collect(),
        "music" => vec!["music_restore"],
        "applications" => vec!["app_restore"],
        "host" => vec!["host_restore"],
        _ => vec![],
    };
    json!(tests)
}
/// The acceptance checklist as last saved (acceptance.py), and what the person said about
/// the finishing page's tests (finish_states.py), on the apps drive.
const CHECKLIST: &str = "reports/acceptance/latest.json";
const PERSON_TESTS: &str = "reports/setup/person-tests.json";
/// The restore tests a person can try (finish_states.RESTORES).
const RESTORE_TESTS: [&str; 5] = [
    "app_restore",
    "host_restore",
    "music_restore",
    "independent_restore",
    "cloud_restore",
];
/// Each restore test's answer as setup's finishing page judges it (finish_states.said, with
/// the checklist's test of the same name): "seen", "not_working", "later", or null. The
/// answer given on that page (`person`, reports/setup/person-tests.json) and the one
/// recorded in the acceptance checklist (`checklist`, reports/acceptance/latest.json) are
/// both looked at: the newer of the two counts, and a failure when it is not known which
/// came first, so a restore that worked once and failed since never shows as tried. Pinned
/// to the Python rule by tests/fixtures/restore_said_cases.json, which both suites read.
fn restore_said(checklist: &Value, person: &Value) -> Value {
    let rows: Vec<&Value> = checklist["manual"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|r| {
            r["id"].is_string()
                && matches!(r["status"].as_str(), Some("pass" | "fail"))
                && r["evidence"] == "user_reported"
        })
        .collect();
    let mut said = json!({});
    for test in RESTORE_TESTS {
        let entry = &person["tests"][test];
        let own = entry["said"]
            .as_str()
            .filter(|word| ["seen", "not_working", "later"].contains(word));
        // The checklist's last row of the test, and the last of its rows with a time.
        let of_test = || rows.iter().rev().filter(|r| r["id"] == test);
        let recorded = of_test().next().map(|r| match r["status"] == "pass" {
            true => "seen",
            false => "not_working",
        });
        let recorded_at = of_test().find_map(|r| r["confirmed_at"].as_f64());
        let word = match (own, recorded) {
            (Some(own @ ("seen" | "not_working")), Some(recorded)) if own != recorded => {
                match (entry["at"].as_f64(), recorded_at) {
                    (Some(own_at), Some(at)) if own_at > at => Some(own),
                    (Some(own_at), Some(at)) if own_at < at => Some(recorded),
                    _ => Some("not_working"),
                }
            }
            (Some(own @ ("seen" | "not_working")), _) => Some(own),
            (_, Some(recorded)) => Some(recorded),
            (own, None) => own,
        };
        said[test] = json!(word);
    }
    said
}
/// When restore test `test` was last answered, on the finishing page or in the checklist.
fn tested_at(checklist: &Value, person: &Value, test: &str) -> Option<f64> {
    let recorded = checklist["manual"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["id"] == test)
        .filter_map(|row| row["confirmed_at"].as_f64());
    recorded
        .chain(person["tests"][test]["at"].as_f64())
        .reduce(f64::max)
}
/// The restore tests that opened a backup which is not on the drive in use now: answered
/// before the drive held a backup of each job the test stands for (`job_row`'s "tests_from").
/// That it worked says nothing of the backups made since; an answer that it failed stays,
/// until one works. `at`: when a test was answered.
fn untested_here(jobs: &[Value], at: &dyn Fn(&str) -> Option<f64>) -> Vec<&'static str> {
    let gone = |job: &Value, test: &str| {
        let from = job["tests_from"].as_f64();
        from.is_some_and(|from| at(test).unwrap_or(0.0) < from)
    };
    let holds = |job: &Value, test: &str| {
        let tests = job["restore"].as_array();
        tests.is_some_and(|tests| tests.iter().any(|t| t == test))
    };
    RESTORE_TESTS
        .into_iter()
        .filter(|test| jobs.iter().any(|job| holds(job, test) && gone(job, test)))
        .collect()
}
/// systemd's answers about the jobs, a few questions for each of them: one that it is too
/// busy to answer must not keep every other reading from the page.
static SYSTEMD: common::Patience = common::Patience::new(20);
/// A timer as the dashboard shows it, with whether systemd could be asked (`known`): a
/// slow systemd says nothing about the schedule, and its timer file then tells whether it
/// is set up.
pub(crate) fn timer_of(unit: &str) -> Value {
    let (code, s) = SYSTEMD.probe(&[
        "systemctl",
        "show",
        &format!("{unit}.timer"),
        "--property=LoadState,ActiveState,NextElapseUSecRealtime",
    ]);
    let fields = s
        .lines()
        .filter_map(|s| s.split_once('='))
        .collect::<std::collections::BTreeMap<_, _>>();
    let next = fields
        .get("NextElapseUSecRealtime")
        .filter(|s| !s.is_empty())
        .map(|s| chars(s, 80));
    let at = next.as_deref().and_then(utc_seconds);
    let known = code == 0 && fields.contains_key("LoadState");
    let installed = if known {
        fields.get("LoadState") == Some(&"loaded")
    } else {
        timer_installed_at(unit).is_some()
    };
    json!({"installed":installed,"active":fields.get("ActiveState")==Some(&"active"),"next_run":next,"next_run_at":at,
        "known":known})
}
/// `timer`'s next run made `other`'s when that one comes sooner.
fn sooner_run(timer: &mut Value, other: &Value) {
    let at = |t: &Value| t["next_run_at"].as_f64();
    if at(other).is_some_and(|o| at(timer).is_none_or(|t| o < t)) {
        timer["next_run"] = other["next_run"].clone();
        timer["next_run_at"] = other["next_run_at"].clone();
    }
}
/// Whether a check-in's timer runs: on, or not known to be off (timer_of).
fn timer_on(timer: &Value) -> bool {
    timer["active"] != false || timer["known"] == false
}
/// The time systemd prints ("Sun 2026-11-01 03:00:00 UTC"; programs run with TZ=UTC, see
/// common::command) as seconds since 1970, so the page can show it in the household's own
/// time. None for anything else.
fn utc_seconds(shown: &str) -> Option<f64> {
    let mut parts = shown.split_whitespace();
    let (_day, date, time, zone) = (parts.next()?, parts.next()?, parts.next()?, parts.next()?);
    if zone != "UTC" || parts.next().is_some() {
        return None;
    }
    chrono::NaiveDateTime::parse_from_str(&format!("{date} {time}"), "%Y-%m-%d %H:%M:%S")
        .ok()
        .map(|t| t.and_utc().timestamp() as f64)
}
/// Whether this job runs on a schedule of its own. The upgrade is started by you only,
/// so a missing schedule is no fault for it.
fn scheduled(key: &str) -> bool {
    !matches!(key, "upgrade" | "system_updates" | "system_updates_monthly")
}
/// A schedule that does not run now, switched off or gone, as systemd says (timer_of).
fn schedule_off(timer: &Value) -> bool {
    timer["known"] == true && timer["active"] != true
}
/// `schedule_off`, but not gone.
fn set_up_but_off(timer: &Value) -> bool {
    schedule_off(timer) && timer["installed"] == true
}
/// What a backup that worked says while its schedule is paused (JobSeen::paused).
const PAUSED_BY_A_CHANGE: &str =
    "Its schedule is paused until the change to your drives is finished. Then it runs at its usual times again.";
const PAUSED_FOR_SWITCH_OFF: &str =
    "Its schedule is paused while your server is ready to be switched off. It runs at its usual times once your apps run again.";
/// Why NekoServer itself stopped the schedules, if it did.
fn paused_by(pause: &Pause) -> Option<&'static str> {
    if crate::storage::JOURNAL.exists() {
        Some(PAUSED_BY_A_CHANGE)
    } else {
        pause.paused().then_some(PAUSED_FOR_SWITCH_OFF)
    }
}
/// A schedule that stopped while its job is still wanted: switched off, or gone after it
/// had run. None while it is in place (or systemd could not be asked).
fn schedule_stopped(timer: &Value, known: bool, ever_ran: bool) -> Option<String> {
    if !known {
        None
    } else if timer["installed"] == true && timer["active"] != true {
        Some(
            "Its schedule is off. Run setup again to switch it back on: sudo bash install.sh"
                .to_string(),
        )
    } else if timer["installed"] != true && ever_ran {
        Some(
            "Its schedule was removed, so it no longer runs. Run setup again to put it back: sudo bash install.sh"
                .to_string(),
        )
    } else {
        None
    }
}
/// Every backup job works with both the app SSD and the media HDD (backup::guard), so
/// while one of them is missing (`away`, its name) none can run: each job says so rather
/// than "Passed", and gets no alert of its own (the drive's alert is the one to act on).
fn backups(cfg: &Value, now: f64, ok: bool, away: Option<&str>) -> Value {
    let pause = Pause::now();
    let out: Vec<Value> = jobs_of(cfg)
        .into_iter()
        .map(|job| job_row(cfg, (now, ok, &pause), away, job))
        .collect();
    json!(out)
}
/// The backups kept from before the apps drive was replaced or Linux installed again
/// (origin.rs), as the backup jobs last found them (their reports' "old_backups"), but
/// those the owner has since let go. For the Backups page, its alert, and the "Old
/// backups may go" button, which sends back each kind's `origins`: exactly those shown.
/// `look`: the backups' drive is there, so those of a drive that was replaced since are
/// known not to be on it.
fn old_backups(cfg: &Value, ok: bool, look: bool) -> Value {
    let data = Path::new(text(&cfg["data_mount"]));
    let mut kinds = serde_json::Map::new();
    let (mut count, mut bytes) = (0u64, 0u64);
    let reports = fs::read_dir(data.join("reports/jobs"))
        .into_iter()
        .flatten()
        .flatten();
    for report in reports.filter(|_| ok) {
        let saved = common::json(&report.path(), common::REPORT_LIMIT);
        let job = report.path().with_extension("");
        let job = job.file_name().unwrap_or_default().to_string_lossy();
        if backup_here::earlier(cfg, &job, &saved, look).is_some() {
            continue;
        }
        for (kind, folders) in saved["old_backups"].as_object().into_iter().flatten() {
            let released =
                common::json(&crate::origin::record(data, kind), 1_000_000)["released"].clone();
            let let_go =
                |origin: &Value| released.as_array().is_some_and(|all| all.contains(origin));
            for (folder, row) in folders.as_object().into_iter().flatten() {
                let held: Vec<&Value> = row["origins"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter(|o| !let_go(o))
                    .collect();
                let n = row["count"].as_u64().unwrap_or(0);
                if held.is_empty() || n == 0 {
                    continue;
                }
                let size = row["bytes"].as_u64().unwrap_or(0);
                let entry = kinds.entry(kind.clone()).or_insert_with(
                    || json!({"count": 0, "bytes": 0, "folders": {}, "origins": []}),
                );
                entry["count"] = json!(entry["count"].as_u64().unwrap_or(0) + n);
                entry["bytes"] = json!(entry["bytes"].as_u64().unwrap_or(0) + size);
                entry["folders"][folder.as_str()] = json!(n);
                (count, bytes) = (count + n, bytes + size);
                let of_kind = entry["origins"].as_array_mut().expect("made a list above");
                for origin in held {
                    if !of_kind.contains(origin) {
                        of_kind.push(origin.clone());
                    }
                }
            }
        }
    }
    if count == 0 {
        return json!({"count": 0});
    }
    let host = kinds.contains_key("host");
    let apps = kinds.keys().any(|kind| kind != "host");
    let forms = match (apps, host) {
        (true, true) => Forms::new(
            "{count} backup from before the apps drive was replaced or Linux was installed again ({size}) is still stored next to the new ones.",
            "{count} backups from before the apps drive was replaced or Linux was installed again ({size}) are still stored next to the new ones.",
        ),
        (false, true) => Forms::new(
            "{count} backup from before Linux was installed again ({size}) is still stored next to the new ones.",
            "{count} backups from before Linux was installed again ({size}) are still stored next to the new ones.",
        ),
        _ => Forms::new(
            "{count} backup from before the apps drive was replaced ({size}) is still stored next to the new ones.",
            "{count} backups from before the apps drive was replaced ({size}) are still stored next to the new ones.",
        ),
    };
    let words = counted(
        count,
        &forms,
        &[(
            "size",
            &crate::usb_app_settings::size_said(u128::from(bytes)),
        )],
    );
    let words = sentences([words.as_str(), &old_backups_stay(count, &kinds)]);
    json!({"count": count, "bytes": bytes, "kinds": kinds, "words": words})
}
/// Whether a restore can end the hold of any of these kinds of old backups
/// (origin.rs RESTORED_BY_HAND).
fn restore_lets_go(kinds: &serde_json::Map<String, Value>) -> bool {
    kinds.keys().any(|kind| kind != RESTORED_BY_HAND)
}
/// How long the old backups of these `kinds` stay.
fn old_backups_stay(count: u64, kinds: &serde_json::Map<String, Value>) -> String {
    if !restore_lets_go(kinds) {
        return counted(
            count,
            &Forms::new(
                "It stays until you choose to delete it. It takes space on the backup drives, and nothing deletes it before then.",
                "They stay until you choose to delete them. They take space on the backup drives, and nothing deletes them before then.",
            ),
            &[],
        );
    }
    let stay = counted(
        count,
        &Forms::new(
            "It stays until you restore from it or choose to delete it. It takes space on the backup drives, and nothing deletes it before then.",
            "They stay until you restore from them or choose to delete them. They take space on the backup drives, and nothing deletes them before then.",
        ),
        &[],
    );
    if kinds.contains_key(RESTORED_BY_HAND) {
        sentences([stay.as_str(), "Immich's database copies stay until you delete them, also after you restore one, because NekoServer can't tell that you did."])
    } else {
        stay
    }
}
/// The dashboard's row for one job of `jobs_of`.
fn job_row(
    cfg: &Value,
    (now, ok, pause): (f64, bool, &Pause),
    away: Option<&str>,
    (key, name, unit, base_max): (&'static str, &'static str, &'static str, f64),
) -> Value {
    let job = JobSeen::read(cfg, (now, ok, away.is_none()), (key, unit, base_max), pause);
    if let Some(why) = retired(cfg, key) {
        return json!({"id":key,"name":name,"status":"disabled","last_success":job.success,"last_attempt":job.start,"timer":job.timer,"reason":why,"restore":[]});
    }
    let (state, reason) = job.verdict(now);
    // The service that does the work, for the page's log commands (the weekly photo
    // schedule's, an upgrade's own instance).
    let mut row = json!({"id":key,"name":name,"status":state,"last_success":job.success,"last_attempt":job.start,"timer":job.timer,"reason":reason,"restore":restore_tests(cfg,key),"unit":format!("{}.service", job.unit)});
    job.mark(&mut row, state, away);
    let journal = Path::new(common::journal("maintenance"));
    if let Some(stuck) = unfinished_night(journal, key, now, state == "running") {
        row["status"] = json!("fail");
        row["reason"] = json!(stuck);
        row["unit"] = json!(common::SHARED["recovery"]["maintenance"]["service"]);
    }
    row
}
/// How long the monthly check's or the update night's record may stand before the page
/// calls it stuck: a night that goes well closes it within a few hours.
const NIGHT_RECORD_STUCK: f64 = 4.0 * 3600.0;
/// Why the row of `key` ("maintenance" or "updates") fails when that night's record has
/// stood for hours. A monthly check stuck this way (a health check that never passes)
/// is retried every hour while every nightly backup and setup waits for it, so the
/// dashboard must say so. While its job is `running`, it is at work: one step (the
/// snapshot, the restore test) can take longer than that.
fn unfinished_night(journal: &Path, key: &str, now: f64, running: bool) -> Option<String> {
    let since = modified_at(journal)?;
    if running || now - since < NIGHT_RECORD_STUCK {
        return None;
    }
    let record = common::json(journal, 2_000_000);
    let audit = record["kind"] == "audit";
    if key != if audit { "maintenance" } else { "updates" } {
        return None;
    }
    let what = if audit {
        "The monthly check"
    } else {
        "The update night"
    };
    let hours = ((now - since) / 3600.0).floor() as u64;
    let forms = match record["phase"].as_str() {
        Some(_) => Forms::new(
            "{what} stopped half way, at the step \"{phase}\", {count} hour ago. NekoServer tries to finish it every hour. Until it finishes, the nightly backups and setup wait for it. To see its log: {command}",
            "{what} stopped half way, at the step \"{phase}\", {count} hours ago. NekoServer tries to finish it every hour. Until it finishes, the nightly backups and setup wait for it. To see its log: {command}",
        ),
        None => Forms::new(
            "{what} stopped half way, {count} hour ago. NekoServer tries to finish it every hour. Until it finishes, the nightly backups and setup wait for it. To see its log: {command}",
            "{what} stopped half way, {count} hours ago. NekoServer tries to finish it every hour. Until it finishes, the nightly backups and setup wait for it. To see its log: {command}",
        ),
    };
    let service = common::SHARED["recovery"]["maintenance"]["service"]
        .as_str()
        .unwrap_or("nekoserver-maintenance-resume.service");
    Some(counted(
        hours,
        &forms,
        &[
            ("what", &what),
            ("phase", &Technical(record["phase"].as_str().unwrap_or(""))),
            (
                "command",
                &Technical(format!("sudo journalctl -u {service}")),
            ),
        ],
    ))
}
/// What the dashboard knows of one job: its report, its schedule and whether it is
/// overdue.
struct JobSeen {
    key: &'static str,
    /// The service that does the work.
    unit: String,
    /// Its report (empty while the app SSD is away).
    saved: Value,
    /// An update undone after the apps did not start well.
    undone: bool,
    success: Value,
    start: Value,
    timer: Value,
    /// Its schedule is stopped by NekoServer itself, and what is said then: a change to the
    /// drives is at work or waits to be finished, or the server is getting ready to be
    /// switched off, which stops every schedule until its end.
    paused: Option<&'static str>,
    stale: bool,
    /// From when on a restore test of it counts (backup_here::tests_count_from).
    tests_from: Option<f64>,
    /// Its last completed backup, when it is not on the drive in use now, and that drive's
    /// name in a sentence ("media drive").
    earlier: Option<(Earlier, String)>,
}
impl JobSeen {
    /// Job `key` with its own unit and limit (`base_max`, seconds), its report read when
    /// the app SSD is mounted (`ok`), and its copy looked for when the backups' drive is
    /// there (`look`).
    fn read(
        cfg: &Value,
        (now, ok, look): (f64, bool, bool),
        (key, unit, base_max): (&'static str, &'static str, f64),
        pause: &Pause,
    ) -> JobSeen {
        let weekly =
            cfg["photos"]["backup_schedule"] == "weekly" && ["archive", "database"].contains(&key);
        let report_key = if weekly { "database" } else { key };
        let unit = if weekly {
            "nekoserver-immich-db-backup"
        } else {
            unit
        };
        let max = job_max(cfg, key, weekly, base_max);
        let mut saved = if ok {
            common::json(
                &Path::new(text(&cfg["data_mount"]))
                    .join(format!("reports/jobs/{report_key}.json")),
                common::REPORT_LIMIT,
            )
        } else {
            empty()
        };
        if let Some(up) = uptime().filter(|_| key.starts_with("system_updates")) {
            restart_done(&mut saved, now - up);
        }
        // The upgrade runs as nekoserver-upgrade@<release> (or, after a restart, as the
        // resume service): its report says which, so a run at work is asked about.
        let unit = if key == "upgrade" {
            upgrade_unit(&saved)
        } else {
            unit.to_string()
        };
        let earlier = backup_here::earlier(cfg, key, &saved, look);
        let tests_from = backup_here::tests_count_from(&saved, earlier.is_some(), now);
        if let Some(earlier) = &earlier {
            not_on_this_drive(&mut saved, earlier);
        }
        // An update undone after the apps did not start well: the backup was made and the
        // apps are back as they were, so only the update is still to come (done in part).
        let undone = undone(key, &saved);
        let status = job_status(&saved, undone);
        // A success saved while the clock was ahead still counts (shown as now): hiding
        // it would read as "never succeeded" after the clock was put back.
        let success = common::shown_time(&saved["last_success"], now);
        let start = num(&saved["started_at"], 0.0, now + 60.0);
        // Never succeeded: due one interval (plus a day) after its schedule was set up.
        let installed = timer_installed_at(&unit);
        let mut timer = timer_of(&unit);
        // A failed monthly check's next night comes before next month's run.
        if key == "maintenance" {
            let retry = crate::maintenance::RETRY_NIGHT_TIMER.trim_end_matches(".timer");
            sooner_run(&mut timer, &timer_of(retry));
        }
        let stale = if status == "running" {
            // A run with no start time can't be judged as fresh.
            start.as_f64().is_none_or(|t| now - t > max)
        } else {
            let weekly = weekly || ["updates", "external"].contains(&key);
            // A run done in part ran too (the settings backup with Steam open, say): the
            // job is not overdue, and its own reason stays on the card.
            let partial = common::shown_time(&saved["last_partial"], now).as_f64();
            let before = earlier.as_ref().and_then(|earlier| earlier.at);
            let ran = [success.as_f64(), partial, before]
                .into_iter()
                .flatten()
                .reduce(f64::max);
            // The hours the server was switched off on purpose make no backup late.
            let ran = pause.excused(ran, max);
            // The drive's one alert speaks for these until their first run on it.
            !(earlier.is_some() && SAID_BY_THE_DRIVE.contains(&key))
                && job_overdue(weekly, ran, installed, &timer, now, max)
        };
        let paused = paused_by(pause).filter(|_| scheduled(key) && set_up_but_off(&timer));
        JobSeen {
            key,
            unit,
            saved,
            undone,
            success,
            start,
            timer,
            paused,
            stale: stale && paused.is_none(),
            tests_from,
            earlier: earlier.map(|earlier| {
                let drive = match key {
                    backup_here::USB => "usb",
                    _ => backup_here::backups_key(cfg),
                };
                (earlier, crate::backup::drive_called(drive))
            }),
        }
    }
    /// Its status on the page and why, if anything is wrong.
    fn verdict(&self, now: f64) -> (&str, Option<String>) {
        let status = job_status(&self.saved, self.undone);
        let state = overdue_state(status, self.stale);
        let finished = num(&self.saved["finished_at"], 0.0, now + 60.0).as_f64();
        let unrun = never_ran(
            &self.unit,
            status,
            self.undone,
            (self.start.as_f64(), finished),
            now,
        );
        let state = if unrun.is_some() { "fail" } else { state };
        let stopped = if self.paused.is_some() || ["fail", "running"].contains(&state) {
            None
        } else {
            schedule_stopped(
                &self.timer,
                self.timer["known"] == true && scheduled(self.key),
                !self.success.is_null() || self.earlier.is_some(),
            )
        };
        let state = if stopped.is_some() { "stale" } else { state };
        let waits = self.paused.filter(|_| status == "pass");
        let waits = waits.map(str::to_string);
        let reason = unrun.or(stopped).or(waits).or_else(|| {
            if let (Some((_, drive)), "unknown" | "running") = (&self.earlier, status) {
                return Some(no_backup_here(self.key, drive, self.stale));
            }
            let reason = job_reason(
                self.key,
                &self.saved,
                (status, self.undone),
                self.success.is_null(),
                self.stale,
            );
            reason.map(|said| match self.after_a_failed_stop(status) {
                Some(next) => format!("{said} {next}"),
                None => said,
            })
        });
        (state, reason)
    }
    /// What follows a backup not made because an app did not stop cleanly, by what is known:
    /// the report says when every app runs again, the timer when it runs next.
    fn after_a_failed_stop(&self, status: &str) -> Option<&'static str> {
        if status != "fail" || self.saved["reason_id"] != crate::backup::APP_NOT_STOPPED {
            return None;
        }
        let started = self.saved[crate::app_snapshot::APPS_STARTED] == true;
        match (started, self.timer["next_run_at"].is_number()) {
            (true, true) => {
                Some("The apps are running again, and the next backup is tried at its usual time.")
            }
            (true, false) => Some("The apps are running again."),
            (false, true) => Some("The next backup is tried at its usual time."),
            (false, false) => None,
        }
    }
    /// What the page is told besides: an undone update, a USB drive left unplugged, a
    /// schedule off, a drive the job waits for.
    fn mark(&self, row: &mut Value, state: &str, away: Option<&str>) {
        let key = self.key;
        if self.undone {
            row["rolled_back"] = json!(true);
        }
        if key == "external" && state == "fail" && usb_was_away(&self.saved) {
            row["usb_away"] = json!(true);
        }
        // Said to the page too, so the page needs no rule of its own (it would list the
        // upgrade's schedule as off after every upgrade that worked).
        if !scheduled(key) {
            row["scheduled"] = json!(false);
        }
        if self.paused.is_some() {
            row["paused"] = json!(true);
        }
        if let Some(drive) = away {
            row["blocked"] = json!(blocked_words(key, drive));
        }
        if let Some((earlier, _)) = &self.earlier {
            row["earlier"] = json!({"at": earlier.at, "replaced": earlier.replaced});
        }
        if let Some(from) = self.tests_from {
            row["tests_from"] = json!(from);
        }
    }
}
/// The backups whose missing copies the alert of a replaced drive names
/// (replaced_drive_alert), until each has run on it. The monthly snapshot is not waited
/// for (it would keep that alert for up to a month), nor is the USB copy, on a drive of its
/// own: both are overdue at their usual time.
const SAID_BY_THE_DRIVE: [&str; 5] = ["archive", "database", "applications", "host", "music"];
/// A report whose last completed backup is not on the drive in use now (`earlier`): it says
/// nothing of a copy here. How its last run failed or stopped still stands.
fn not_on_this_drive(saved: &mut Value, earlier: &Earlier) {
    saved["last_success"] = Value::Null;
    if saved["status"] == "pass" || (saved["status"] == "partial" && earlier.replaced) {
        saved["status"] = json!("unknown");
        saved["last_partial"] = Value::Null;
    }
}
/// What a job says while the drive its copies go to (`drive`, its name) holds none from it.
fn no_backup_here(key: &str, drive: &str, stale: bool) -> String {
    let sentence = if stale {
        "The {drive} holds no backup from this task yet, and its next one is overdue."
    } else {
        "The {drive} holds no backup from this task yet. Its next run makes one."
    };
    let said = filled(sentence, &[("drive", &drive)]);
    if stale {
        overdue_reason(key, &said)
    } else {
        said
    }
}
/// A system updates report written before the computer last started (at `booted`): the
/// restart it asked for is done, so those lines go, and one with no other line passed.
/// The monthly report is written once a month, so it would ask for weeks.
fn restart_done(saved: &mut Value, booted: f64) {
    let Some(lines) = saved["missing"].as_array().filter(|_| {
        saved["status"] == "partial" && saved["finished_at"].as_f64().is_some_and(|t| t < booted)
    }) else {
        return;
    };
    // The lines that ask for the restart: as the report names them, or for a report of
    // 2.0.0-rc.13 or earlier, which does not, by their words.
    let asked = saved["restart_lines"].as_array();
    let asks = |line: &Value| match asked {
        Some(asked) => asked.contains(line),
        None => crate::system_update::old_asks_restart(line.as_str().unwrap_or("")),
    };
    let left: Vec<Value> = lines.iter().filter(|l| !asks(l)).cloned().collect();
    if left.is_empty() {
        saved["status"] = json!("pass");
        saved["last_success"] = saved["last_partial"].clone();
    }
    saved["missing"] = json!(left);
}
/// How long (seconds) job `key` may go without a success before it is overdue.
fn job_max(cfg: &Value, key: &str, weekly: bool, base_max: f64) -> f64 {
    if weekly {
        864000.0
    } else if key == "archive" {
        cfg["photos"]["archive_interval_minutes"]
            .as_u64()
            .filter(|v| (15..=10080).contains(v))
            .map(|v| base_max.max(v as f64 * 120.0))
            .unwrap_or(base_max)
    } else {
        base_max
    }
}
/// The status a job's report gives ("unknown" for any other word).
fn job_status(saved: &Value, undone: bool) -> &str {
    let raw = text(&saved["status"]);
    if undone {
        "partial"
    } else if ["running", "pass", "fail", "partial"].contains(&raw) {
        raw
    } else {
        "unknown"
    }
}
/// Why a job that wrote no report of it failed: a worker that systemd could not even
/// start writes no report, and its service says so. `started` and `finished`: when the
/// run its report shows began and ended.
fn never_ran(
    unit: &str,
    status: &str,
    undone: bool,
    (started, finished): (Option<f64>, Option<f64>),
    now: f64,
) -> Option<String> {
    let (_, service) = SYSTEMD.probe(&[
        "systemctl",
        "show",
        &format!("{unit}.service"),
        "--property=LoadState,ActiveState,Result,ExecMainStatus",
    ]);
    let elsewhere = || {
        let patterns = runs_also_as(unit);
        if patterns.is_empty() {
            return String::new();
        }
        let mut argv = vec![
            "systemctl",
            "list-units",
            "--plain",
            "--no-legend",
            "--state=active,activating,deactivating,reloading",
        ];
        argv.extend_from_slice(patterns);
        SYSTEMD.probe(&argv).1
    };
    if status == "fail" || undone {
        None
    } else if status == "running"
        && cut_off(&service, started, now)
        && elsewhere().trim().is_empty()
    {
        Some("Stopped half way, because the server restarted or it was stopped. The next run starts it again.".to_string())
    } else {
        service_failure(unit, &service).or_else(|| failed_elsewhere(unit, finished, now))
    }
}
/// Why another service the job runs as (runs_also_as) failed since its report was
/// written (`finished`), when one did: "Update now" that fails before it can write the
/// report leaves only its own service saying so.
fn failed_elsewhere(unit: &str, finished: Option<f64>, now: f64) -> Option<String> {
    let patterns = runs_also_as(unit);
    if patterns.is_empty() {
        return None;
    }
    let mut argv = vec![
        "systemctl",
        "list-units",
        "--plain",
        "--no-legend",
        "--all",
        "--state=failed",
    ];
    argv.extend_from_slice(patterns);
    let (_, failed) = SYSTEMD.probe(&argv);
    let uptime = uptime();
    failed
        .lines()
        .filter_map(|line| line.split_whitespace().next())
        .find_map(|service| {
            let (_, show) = SYSTEMD.probe(&[
                    "systemctl",
                    "show",
                    service,
                    "--property=LoadState,ActiveState,Result,ExecMainStatus,ExecMainExitTimestampMonotonic",
            ]);
            let name = service.strip_suffix(".service").unwrap_or(service);
            failed_since(name, &show, finished.map(|t| now - t), uptime)
        })
}
/// What the job's own report says is wrong, if anything.
fn job_reason(
    key: &str,
    saved: &Value,
    (status, undone): (&str, bool),
    never_succeeded: bool,
    stale: bool,
) -> Option<String> {
    if status == "fail" {
        Some(with_full_usb_advice(key, failure_reason(saved)))
    } else if undone {
        Some(undone_reason(saved))
    } else if status == "partial" {
        Some(partial_reason(&saved["missing"]))
    } else if never_succeeded && stale {
        Some(overdue_reason(
            key,
            "It hasn't completed once since it was set up.",
        ))
    } else if never_succeeded {
        Some("It hasn't completed yet.".to_string())
    } else if stale {
        Some(overdue_reason(
            key,
            "It is overdue: its last completed run was too long ago.",
        ))
    } else {
        None
    }
}
/// What job `key` says while a drive it needs (`drive`, its name) is missing. Not every
/// job in the list is a backup, so only the backup jobs say "so this backup can't run".
fn blocked_words(key: &str, drive: &str) -> String {
    let sentence = match key {
        "upgrade" => "The {drive} is not connected, so NekoServer can't be upgraded until it is connected again.",
        "maintenance" => "The {drive} is not connected, so the monthly check and snapshot can't run until it is connected again.",
        "updates" => "The {drive} is not connected, so the apps can't be updated until it is connected again.",
        "update_check" => "The {drive} is not connected, so NekoServer can't check for app updates until it is connected again.",
        _ => "The {drive} is not connected, so this backup can't run until it is connected again.",
    };
    filled(sentence, &[("drive", &drive)])
}
/// Why job `key` is overdue (`said`), with what to do for the night-only ones. The monthly
/// check and the update nights run only at night and never make up a missed night in the
/// daytime (maintenance.py), so on a server switched off at night (at the wall, to save
/// power) they never run, and "overdue" alone would not say why. The nightly backups do
/// catch up when the PC is switched on.
fn overdue_reason(key: &str, said: &str) -> String {
    if ["maintenance", "updates"].contains(&key) {
        filled(
            "{said} It runs only at night and never catches up on a missed night during the day, so it doesn't run while your server is switched off at night. Leave your server on overnight, at least on the 1st of the month and on the update night.",
            &[("said", &said)],
        )
    } else {
        said.to_string()
    }
}
/// A job's state once it is overdue (`stale`): a backup that keeps failing stays a
/// failure (urgent), anything else is overdue.
fn overdue_state(status: &str, stale: bool) -> &str {
    if stale && status != "fail" {
        "stale"
    } else {
        status
    }
}
/// The service the upgrade's report names, when it is one of the upgrade's own: the
/// release's (nekoserver-upgrade@v0.45.8Beta) or the resume after a restart.
fn upgrade_unit(saved: &Value) -> String {
    let unit = text(&saved["unit"]);
    // A release however its tag is written (updates.rs release_version).
    let release = unit
        .strip_prefix("nekoserver-upgrade@")
        .is_some_and(|tag| crate::updates::release_version(tag).is_some());
    if release || unit == "nekoserver-upgrade-resume" {
        unit.to_string()
    } else {
        "nekoserver-upgrade".to_string()
    }
}
/// When this schedule was set up (its timer file was written), if it was.
fn timer_installed_at(unit: &str) -> Option<f64> {
    let modified = fs::metadata(format!("/etc/systemd/system/{unit}.timer"))
        .ok()?
        .modified()
        .ok()?;
    Some(
        modified
            .duration_since(std::time::UNIX_EPOCH)
            .ok()?
            .as_secs_f64(),
    )
}
/// Overdue: the last success is older than the interval, or there never was one and a
/// day's grace after the first run was due (one interval after set-up) has passed.
const WEEK: f64 = 7.0 * 86400.0;
/// A weekly job (`max` its usual allowance) whose one week left out was its schedule's own
/// doing: the app updates never run on the 1st (that night is the monthly check's), and a
/// weekly job that gave way to a long monthly run is skipped, with no alert. Two weeks
/// between successes are then normal, and it is overdue only once its next run is more
/// than a week later than usual.
fn week_left_out(success: Option<f64>, next_run: Option<f64>, now: f64, max: f64) -> bool {
    match (success, next_run) {
        (Some(last), Some(next)) => next > now && next - last <= max + WEEK,
        _ => false,
    }
}
/// Whether a job that is not running now is overdue: its last success (or, never
/// successful, its schedule's setting up) too long ago, unless it is a weekly job whose
/// schedule left one week out since then.
fn job_overdue(
    weekly: bool,
    success: Option<f64>,
    installed: Option<f64>,
    timer: &Value,
    now: f64,
    max: f64,
) -> bool {
    // Never successful yet, the schedule's setting up stands for the last success: a
    // first week the schedule leaves out (set up just before a monthly night) is normal too.
    let since = success.or(installed);
    first_overdue(success, installed, now, max)
        && !(weekly && week_left_out(since, timer["next_run_at"].as_f64(), now, max))
}
fn first_overdue(success: Option<f64>, installed: Option<f64>, now: f64, max: f64) -> bool {
    match success {
        Some(t) => now - t > max,
        None => installed.is_some_and(|t| now - t > max + 86400.0),
    }
}
/// The other services a job's run is at work as, which write its report: "Update now"
/// writes the weekly updates' report from its own service
/// (nekoserver-update-now@<app>:<sig>). A run of theirs at work is not cut off.
fn runs_also_as(unit: &str) -> &'static [&'static str] {
    match unit {
        "nekoserver-updates" => &["nekoserver-update-now@*.service"],
        _ => &[],
    }
}
/// The report still says "running" but its service is not: the run was cut off (a power
/// cut or restart) before it could record how it ended. Runs started in the last two
/// minutes are left alone, so one that is just finishing isn't misread.
fn cut_off(show: &str, started: Option<f64>, now: f64) -> bool {
    let state = show
        .lines()
        .find_map(|l| l.strip_prefix("ActiveState="))
        .unwrap_or("");
    !state.is_empty()
        && !["active", "activating", "deactivating", "reloading"].contains(&state)
        && started.is_none_or(|t| now - t > 120.0)
}
/// Why the backup service's latest run failed in systemd's own words, when it did. That
/// covers a worker that never started (missing or unrunnable program: exit 203), which
/// writes no report of its own and would otherwise look "unknown" for ever.
fn service_failure(unit: &str, show: &str) -> Option<String> {
    let fields = show
        .lines()
        .filter_map(|s| s.split_once('='))
        .collect::<std::collections::BTreeMap<_, _>>();
    let result = fields.get("Result").copied().unwrap_or("");
    if fields.get("LoadState") != Some(&"loaded")
        || ["", "success"].contains(&result)
        || ["activating", "active", "reloading"]
            .contains(&fields.get("ActiveState").copied().unwrap_or(""))
    {
        return None;
    }
    let status = fields.get("ExecMainStatus").copied().unwrap_or("");
    Some(format!(
        "It couldn't run ({}{}). To see why, run: systemctl status {unit}.service",
        chars(result, 40),
        if status.is_empty() || status == "0" {
            String::new()
        } else {
            format!(", exit {}", chars(status, 10))
        }
    ))
}
/// A weekly app update (or Update now) that was undone: its run says so itself
/// ("rolled_back": true in its report). The monthly check installs nothing, so it never
/// undoes an update.
fn undone(key: &str, saved: &Value) -> bool {
    key == "updates" && saved["status"] == "fail" && saved["rolled_back"] == true
}
/// "The update was undone: …", in plain words, with why in short (the first sentence of
/// the reason; the advice for engineers after it is left to the guide).
fn undone_reason(saved: &Value) -> String {
    let said = text(&saved["reason"]);
    let why = said.split(". ").next().unwrap_or("").trim_end_matches('.');
    if why.trim().is_empty() {
        return UNDONE.to_string();
    }
    // Whole: the report keeps each of the night's failures whole within its 300.
    filled(
        "{undone} Reason: {why}.",
        &[("undone", &UNDONE), ("why", &whole(why, 300))],
    )
}
/// An app update that was undone, with every app working again (the report's "rolled_back").
const UNDONE: &str = "The update was undone. What it changed is back on its previous version and works as before. NekoServer tries the update again next week.";
/// A reason the report cut at its length limit (common::sanitize keeps 300 characters)
/// ends at its last whole sentence, or else its last whole word and "…", never mid-word.
fn whole(said: &str, limit: usize) -> String {
    if said.chars().count() < limit {
        return said.to_string();
    }
    let cut: String = said.chars().take(limit - 1).collect();
    if let Some(at) = cut.rfind(". ").filter(|at| *at >= cut.len() / 2) {
        return cut[..=at].to_string();
    }
    match cut.rfind(' ') {
        Some(at) => format!("{}…", cut[..at].trim_end_matches([',', ';', ':'])),
        None => format!("{cut}…"),
    }
}
/// A reason that ends a whole sentence ends with its full stop: common::sanitize takes
/// one off (so "{reason}." never reads ".."), and a cut after a whole sentence reads
/// "sentence.…". A reason cut mid-sentence keeps its "…"; a command or file name at the
/// end gets nothing added, so it can be copied as it is.
pub(crate) fn full_stop(said: &str) -> String {
    let said = said.trim_end();
    if let Some(sentence) = said.strip_suffix(".…") {
        return format!("{sentence}.");
    }
    let last_word = said.rsplit(' ').next().unwrap_or("");
    let ends_plainly = said
        .chars()
        .last()
        .is_some_and(|c| c.is_alphanumeric() || c == ')');
    if ends_plainly && !last_word.contains(['/', '.', '_', '=']) {
        format!("{said}.")
    } else {
        said.to_string()
    }
}
/// The recovery menu's check of a drive, as the menu names it (shared.json
/// "recovery_menu"), so the alerts name a choice the menu really has.
pub(crate) fn check_drive_choice() -> String {
    format!(
        "\"{}\", then \"{}\"",
        common::shared("recovery_menu", "drive_section"),
        common::shared("recovery_menu", "check_drive")
    )
}
/// The part of the repair advice (backup::settle_advice) to keep whole when the reason it
/// ends was cut: what to run, and that the monthly run waits until then.
fn settle_short() -> String {
    format!(
        "{}. Until then the monthly snapshot and updates wait.",
        crate::backup::settle_advice()
    )
}
/// A saved reason as the page shows it: cut only at a whole sentence or word, with the
/// repair advice kept (in short) however long the rest is.
fn readable(said: &str) -> String {
    match said.find(crate::backup::SETTLE_START) {
        Some(at) => {
            let before = full_stop(&whole(said[..at].trim_end(), 300));
            format!("{before} {}", settle_short())
                .trim_start()
                .to_string()
        }
        None => full_stop(&whole(said, 300)),
    }
}
/// "Failed while copying photos to the USB drive: cp exited with 1 (No space left on device)".
fn failure_reason(saved: &Value) -> String {
    let stage = chars(text(&saved["stage"]), 120);
    let reason = readable(&chars(text(&saved["reason"]), 300));
    let sentence = match (stage.is_empty(), reason.is_empty()) {
        (true, true) => "The last run failed. Its log shows why.",
        (false, true) => "It failed at this step: {stage}.",
        (true, false) => "It failed: {reason}",
        (false, false) => "It failed at this step: {stage}. Reason: {reason}",
    };
    filled(sentence, &[("stage", &stage), ("reason", &reason)])
}
/// Said after a USB copy that stopped because the drive is full. Making room by deleting
/// copies on it does not help (the next run copies them again, and a Nextcloud file whose
/// only copy it was is then lost): a bigger drive does.
pub(crate) const USB_FULL: &str = "The USB backup drive is full. Don't delete anything on it to make room. The next copy would put it back, and the USB drive holds the only copy of older Nextcloud files. Use a bigger USB drive instead, and keep this one as an older copy. STORAGE.md says how, under \"Another USB drive\".";
/// The weekly USB copy found its drive not plugged in. The USB drive is the one meant to
/// be taken away, so this asks the person to plug it in: a warning, not an urgent failure
/// that would wake the phone every night while the drive stays away.
fn usb_was_away(saved: &Value) -> bool {
    match saved["reason_id"].as_str() {
        Some(id) => id == "usb_missing",
        None => text(&saved["reason"]) == common::sanitize(OLD_USB_MISSING),
    }
}
/// The weekly copy's reason for a USB drive not plugged in, as releases up to
/// 2.0.0-rc.13 saved it in its report with no "reason_id": such a report is still read
/// as the drive away until the next weekly run writes its own. Never shown, never
/// reworded.
const OLD_USB_MISSING: &str = "External drive missing: the USB backup drive you chose at setup is not plugged in. Plug it in. If you replaced it with a new one, remove \"external_backup_uuid\" under \"photos\" in my-config.json, then run setup again to choose it: sudo bash install.sh";
fn with_full_usb_advice(key: &str, said: String) -> String {
    if key == "external" && said.contains("No space left on device") {
        format!("{said} {USB_FULL}")
    } else {
        said
    }
}
/// "3 files were not copied (2 in use, 1 with a name the USB drive cannot store; …)".
fn partial_reason(missing: &Value) -> String {
    // The monthly run says what it left for later as a list of whole sentences: each is
    // shown, the first five in full.
    if let Some(list) = missing.as_array() {
        let said: Vec<String> = list
            .iter()
            .filter_map(|v| v.as_str())
            .filter(|s| !s.trim().is_empty())
            .map(|s| whole(s, 300))
            .collect();
        if !said.is_empty() {
            let shown = full_stop(&sentences(said.iter().take(5)));
            return match said.len().saturating_sub(5) {
                0 => shown,
                more => filled(
                    "{first} The report of this run lists {more} more.",
                    &[("first", &shown), ("more", &more)],
                ),
            };
        }
    }
    let in_use = missing["in_use"].as_u64().unwrap_or(0);
    let names = missing["unsupported_names"].as_u64().unwrap_or(0);
    // Counts only: the status file can be read by every account on the server, so the
    // names of the files stay in the job's root-only report (reports/jobs on the SSD).
    let listed = missing["files"].as_array().is_some_and(|a| !a.is_empty());
    // Files the USB drive has no room for (said only when there are some).
    let no_room = missing["no_room"].as_u64().unwrap_or(0);
    // Each cause that has files, one sentence each.
    let causes = [
        (in_use, Forms::new("{count} was in use.", "{count} were in use.")),
        (
            names,
            Forms::new(
                "{count} has a name the USB backup drive can't store.",
                "{count} have names the USB backup drive can't store.",
            ),
        ),
        (
            no_room,
            Forms::new(
                "{count} is too big for the space left on the USB backup drive. Use a bigger USB drive, and keep this one as an older copy (deleting files on it doesn't help).",
                "{count} are too big for the space left on the USB backup drive. Use a bigger USB drive, and keep this one as an older copy (deleting files on it doesn't help).",
            ),
        ),
    ];
    let mut parts = vec![];
    if in_use + names + no_room > 0 || listed {
        let mut said = vec![counted(
            in_use + names + no_room,
            &Forms::new(
                "{count} file was not copied.",
                "{count} files were not copied.",
            ),
            &[],
        )];
        said.extend(
            causes
                .iter()
                .filter(|(n, _)| *n > 0)
                .map(|(n, forms)| counted(*n, forms, &[])),
        );
        said.push(
            "Their names are in the backup's report, in reports/jobs on the apps drive".to_string(),
        );
        parts.push(sentences(said));
    }
    // The USB copy of the Immich database (missing, stale or without its version note),
    // a source that could not be copied at all (the Nextcloud folder missing), and the
    // password list (none on the HDD yet, or a damaged one).
    for key in crate::backup::INCOMPLETE_PARTS {
        let problem = whole(text(&missing[key]), 300);
        if !problem.is_empty() {
            parts.push(problem);
        }
    }
    if parts.is_empty() {
        return "Not everything was copied. The backup's report says what.".to_string();
    }
    full_stop(&sentences(parts))
}
/// Seconds since the computer started (None when /proc can't say).
pub(crate) fn uptime() -> Option<f64> {
    fs::read_to_string("/proc/uptime")
        .ok()?
        .split_whitespace()
        .next()?
        .parse()
        .ok()
}
/// The last check-in is overdue. Right after a start there is none yet: the first runs
/// 90 s after boot (nekoserver-heartbeat.timer OnBootSec) and may take up to 40 s, so
/// for the first 3 minutes "none yet" is not a missed check-in.
fn heartbeat_late(attempt: Option<f64>, now: f64, interval: u64, uptime: Option<f64>) -> bool {
    match attempt {
        Some(t) => now - t > interval as f64 + 90.0,
        None => uptime.is_none_or(|up| up > 180.0),
    }
}
/// The last check-in's time as the collector counts it: one dated ahead of the clock (made
/// while the clock was ahead, then put right) counts as now, like its last success.
/// Otherwise a working heartbeat would read as "stale" (a phone alert) until the next one.
fn heartbeat_attempt(row: &Value, now: f64) -> Value {
    common::shown_time(&row["last_attempt"], now)
}
fn heartbeat(cfg: &Value, now: f64) -> Value {
    let row = common::json(
        &common::unit_folder(Path::new(crate::heartbeat::RUNTIME)).join("status.json"),
        64000,
    );
    let attempt = heartbeat_attempt(&row, now);
    let timer = timer_of("nekoserver-heartbeat");
    // A timer switched off by choice ("wanted": false) is not a missed check-in.
    let running = timer["installed"] == true && timer_on(&timer);
    let interval = cfg["heartbeat"]["interval_seconds"]
        .as_u64()
        .filter(|v| (60..=3600).contains(v))
        .unwrap_or(300);
    let state = if running && heartbeat_late(attempt.as_f64(), now, interval, uptime()) {
        "stale"
    } else if row["format"] == "neko-heartbeat-v1"
        && ["pass", "fail"].contains(&row["status"].as_str().unwrap_or(""))
    {
        row["status"].as_str().unwrap()
    } else {
        "unknown"
    };
    json!({"status":state,"timer":timer,"last_attempt":attempt,"last_success":common::shown_time(&row["last_success"],now),"provider_notifications_verified":false})
}

/// The latest app checks (media-health), with how current they are: "current",
/// "stale" (older than two check intervals, at least 2 hours) or "unknown". None when
/// monitoring is switched off.
struct MediaReport {
    saved: Value,
    age: Option<f64>,
    status: &'static str,
    /// Why the report is stale when its check could not run since it was written.
    reason: Option<String>,
}
fn media_report(cfg: &Value, now: f64, ok: bool) -> Option<MediaReport> {
    if cfg["monitoring"]["enabled"] == false {
        return None;
    }
    let saved = if ok {
        common::json(
            &Path::new(text(&cfg["data_mount"])).join("reports/media/latest.json"),
            2_000_000,
        )
    } else {
        empty()
    };
    let age = chrono::DateTime::parse_from_rfc3339(text(&saved["generated_at"]))
        .ok()
        .map(|t| now - t.timestamp_millis() as f64 / 1000.0)
        // Dated in the future (the clock was wrong when it was written): can't be judged.
        .filter(|age| *age >= -60.0)
        .map(|age| age.max(0.0));
    let limit = 7200.0_f64.max(
        cfg["monitoring"]["interval_minutes"]
            .as_f64()
            .unwrap_or(60.0)
            * 120.0,
    );
    let mut status = match age {
        Some(age) if age > limit => "stale",
        Some(_) => "current",
        None => "unknown",
    };
    // A check that could not run (a drive refused, its lock, broken settings) writes no
    // report, so the last PASS would stay "current" for up to two intervals while the
    // check fails every hour: a failed run since the report makes it stale, and says why.
    let (_, show) = SYSTEMD.probe(&[
        "systemctl",
        "show",
        "nekoserver-media-health.service",
        "--property=LoadState,ActiveState,Result,ExecMainStatus,ExecMainExitTimestampMonotonic",
    ]);
    let reason = check_failed_since(&show, age, uptime());
    if reason.is_some() {
        status = "stale";
    }
    Some(MediaReport {
        saved,
        age,
        status,
        reason,
    })
}
/// The app check's failure to run, when its service's last run ended after the report
/// (`report_age`: seconds since the report; None: no report) and wrote none. Exit codes 2
/// and 3 are the check's own findings after a written report, not a failure to run.
/// `uptime`: seconds since boot, to read the exit time systemd gives in those.
fn check_failed_since(show: &str, report_age: Option<f64>, uptime: Option<f64>) -> Option<String> {
    let fields = show
        .lines()
        .filter_map(|s| s.split_once('='))
        .collect::<std::collections::BTreeMap<_, _>>();
    if ["2", "3"].contains(fields.get("ExecMainStatus").unwrap_or(&"")) {
        return None;
    }
    failed_since("nekoserver-media-health", show, report_age, uptime)
}
/// The failure of service `unit` (`show`: what systemd says of it), when its last run
/// ended after the report (`report_age`: seconds since the report; None: no report).
/// `uptime`: seconds since boot, to read the exit time systemd gives in those.
fn failed_since(
    unit: &str,
    show: &str,
    report_age: Option<f64>,
    uptime: Option<f64>,
) -> Option<String> {
    let fields = show
        .lines()
        .filter_map(|s| s.split_once('='))
        .collect::<std::collections::BTreeMap<_, _>>();
    let why = service_failure(unit, show)?;
    let ended = fields
        .get("ExecMainExitTimestampMonotonic")?
        .parse::<f64>()
        .ok()?
        / 1_000_000.0;
    let since_end = uptime? - ended;
    if since_end < 0.0 || report_age.is_some_and(|age| age < since_end) {
        return None; // the report is newer than the failure
    }
    Some(why)
}
/// Whether an app answered its last check over HTTP (true/false), or null when that
/// isn't known: no current check, or the app wasn't running. Processor use never
/// counts: video conversion can rightly keep every core busy.
fn responding(report: Option<&MediaReport>, app: &str, up_for: Option<f64>) -> Value {
    let Some(report) = report.filter(|r| r.status == "current") else {
        return Value::Null;
    };
    // A check made before the app last started says nothing about this start (the app
    // was restarted since, from the dashboard, say): not known until the next check.
    if let (Some(age), Some(up)) = (report.age, up_for) {
        if age > up {
            return Value::Null;
        }
    }
    let check = &report.saved["services"][app];
    match (check["container"].as_str(), &check["http_status"]) {
        (Some("running"), Value::Number(_)) => json!(true),
        (Some("running"), Value::Null) => json!(false),
        _ => Value::Null,
    }
}
/// {full container ID: when it last started (Unix seconds)} from `docker inspect
/// --format "{{.Id}} {{.State.StartedAt}}"`. A time Docker can't give is left out.
fn started_at(out: &str) -> Vec<(String, f64)> {
    out.lines()
        .filter_map(|line| {
            let (id, at) = line.trim().split_once(' ')?;
            let at = chrono::DateTime::parse_from_rfc3339(at).ok()?;
            let seconds = at.timestamp_millis() as f64 / 1000.0;
            // Docker writes year 1 for a container that never started.
            (seconds > 0.0).then(|| (id.to_string(), seconds))
        })
        .collect()
}
/// The app check's row of Bazarr's link (media.rs subtitles_link), by its key.
const SUBTITLES_LINK: &str = "bazarr";
/// The apps Bazarr's link row says it does not reach ("<app>_reached": false).
fn unreached(row: &Value) -> Vec<&'static str> {
    ["sonarr", "radarr"]
        .into_iter()
        .filter(|app| row[format!("{app}_reached")] == false)
        .collect()
}
fn media(report: Option<&MediaReport>) -> Value {
    let Some(MediaReport {
        saved,
        age,
        status,
        reason,
    }) = report
    else {
        return json!({"status":"disabled","counts":{},"checks":[],"age_seconds":null});
    };
    let mut r = json!({"status":status,"age_seconds":age,"counts":{},"checks":[],"reason":reason});
    let re = Regex::new(r"^[a-z0-9_:]+$").unwrap();
    for group in ["services", "integrations", "readiness"] {
        if let Some(rows) = saved[group].as_object() {
            for (key, v) in rows.iter().take(50) {
                let state = text(&v["result"]);
                if re.is_match(key) && ["pass", "warning", "fail", "needs_setup"].contains(&state) {
                    let mut check = json!({"key":key,"name":key.replace('_'," ").replace(':'," · "),"status":state});
                    if group == "integrations" && key == SUBTITLES_LINK {
                        check["unreached"] = json!(unreached(v));
                    }
                    r["checks"].as_array_mut().unwrap().push(check);
                    let count = r["counts"][state].as_u64().unwrap_or(0) + 1;
                    r["counts"][state] = json!(count);
                }
            }
        }
    }
    r
}
/// When a file was last changed, in seconds since 1970; None when that can't be read.
pub(crate) fn modified_at(path: &Path) -> Option<f64> {
    let time = fs::metadata(path).ok()?.modified().ok()?;
    Some(
        time.duration_since(std::time::UNIX_EPOCH)
            .ok()?
            .as_secs_f64(),
    )
}
/// The restore rehearsals' reports in `folder` (at most 100), each with when it was written.
fn rehearsal_reports(folder: &Path) -> Vec<(f64, PathBuf)> {
    if common::safe(folder).is_err() {
        return vec![];
    }
    let Ok(items) = fs::read_dir(folder) else {
        return vec![];
    };
    items
        .flatten()
        .take(100)
        .map(|item| item.path().join("restore-report.json"))
        .filter(|p| common::safe(p).is_ok())
        .filter_map(|p| modified_at(&p).map(|at| (at, p)))
        .collect()
}
/// The last restore test (only its time is shown, on the Backups page).
fn recovery(cfg: &Value, data_ok: bool, media_ok: bool) -> Value {
    let mut r = json!({"latest_rehearsal":null});
    let mut candidates = vec![];
    for (root, ok) in [
        (Path::new(text(&cfg["data_mount"])), data_ok),
        (Path::new(text(&cfg["media_mount"])), media_ok),
    ] {
        if ok {
            candidates.extend(rehearsal_reports(&root.join("recovery-tests")));
        }
    }
    if let Some((at, p)) = candidates.into_iter().max_by(|a, b| a.0.total_cmp(&b.0)) {
        if common::json(&p, 64000)["status"] == "needs_setup" {
            r["latest_rehearsal"] = json!({"at":at});
        }
    }
    r
}
/// The fingerprint of the settings an acceptance run must match: setup works it out
/// (acceptance_summary.scope_digest) and writes it into these settings; "" when they have
/// none, which no run matches. Read from setup, never worked out a second time here.
fn scope(cfg: &Value) -> &str {
    cfg["acceptance_scope"]
        .as_str()
        .filter(|v| {
            v.len() == 64
                && v.bytes()
                    .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
        })
        .unwrap_or("")
}
fn manual(key: &str) -> Option<&'static str> {
    match key {
        "host_restore" => Some("Restore test of the server settings backup"),
        "outage_delivery" => Some("Outage warnings"),
        "server_idle" => Some("Server idle and drive policy"),
        "notification_delivery" => Some("Phone alert delivery"),
        "app_restore" => Some("Restore test of the app settings"),
        "missing_drive" => Some("Missing-drive protection"),
        "media_workflow" => Some("Media workflow"),
        "music_playback" => Some("Music streaming"),
        "photo_preservation" => Some("Photo deletion safety"),
        "independent_restore" => Some("Independent full restore"),
        "cloud_restore" => Some("Nextcloud files restore"),
        "music_restore" => Some("Music library restore"),
        "external_backup" => Some("External copy/reconnect"),
        "remote_permissions" => Some("Remote permissions"),
        "tv_session" => Some("TV and controller"),
        "os_recovery" => Some("OS recovery"),
        "gateway_clients" => Some("Application gateway clients"),
        "cloud_client" => Some("Personal cloud clients"),
        _ => None,
    }
}
fn acceptance(saved: &Value, cfg: &Value, now: f64) -> Value {
    let mut r = json!({"status":"unknown","profile":null,"generated_at":null,"automatic":{},"manual":{},"manual_checks":[]});
    let profile = text(&saved["profile"]);
    // The profiles are setup's (config.json), written into these settings: read from
    // there, never kept as a second list here.
    let known = cfg["acceptance_profiles"]
        .as_array()
        .is_some_and(|names| names.iter().any(|n| n.as_str() == Some(profile)));
    if saved["format"] != "neko-acceptance-v1"
        || !known
        || num(&saved["generated_at"], 0.0, now + 60.0).is_null()
    {
        return r;
    }
    r["profile"] = json!(profile);
    r["generated_at"] = saved["generated_at"].clone();
    if saved["version"] != VERSION
        || scope(cfg).is_empty()
        || text(&saved["dashboard_scope"]) != scope(cfg)
    {
        r["status"] = json!("outdated");
        return r;
    }
    let mut valid = true;
    for group in ["automatic", "manual"] {
        let Some(rows) = saved[group].as_array() else {
            valid = false;
            continue;
        };
        if rows.is_empty() || rows.len() > 200 {
            valid = false;
            continue;
        }
        let mut counts = json!({"pass":0,"fail":0,"needs_setup":0,"warning":0,"blocked":0});
        for row in rows {
            let state = text(&row["status"]);
            if !row.is_object()
                || !["pass", "fail", "needs_setup", "warning", "blocked"].contains(&state)
            {
                valid = false;
                continue;
            }
            counts[state] = json!(counts[state].as_u64().unwrap_or(0) + 1);
            if group == "manual" {
                let Some(label) = manual(text(&row["id"])) else {
                    valid = false;
                    continue;
                };
                if state == "pass"
                    && (row["evidence"] != "user_reported"
                        || num(&row["confirmed_at"], 0.0, now + 60.0).is_null())
                {
                    valid = false;
                }
                r["manual_checks"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"id":text(&row["id"]),"name":label,"status":state}));
            }
        }
        r[group] = counts;
    }
    // "stale" means complete but over a day old: the result still holds as far as anyone
    // knows, it is just not today's. A failed or unfinished check stays what it is.
    let old = now - saved["generated_at"].as_f64().unwrap() > 86400.0;
    r["status"] = json!(if !valid {
        "unknown"
    } else if ["automatic", "manual"]
        .iter()
        .any(|g| r[g]["fail"].as_u64().unwrap_or(0) > 0)
    {
        "failed"
    } else if saved["acceptance_complete"] == true
        && ["automatic", "manual"].iter().all(|g| r[g]
            .as_object()
            .unwrap()
            .values()
            .filter_map(Value::as_u64)
            .sum::<u64>()
            == r[g]["pass"].as_u64().unwrap_or(0))
    {
        if old {
            "stale"
        } else {
            "complete"
        }
    } else {
        "pending"
    });
    r
}
/// The apps the Tailscale gateway set up routes for (gateway_tools.py writes its report).
fn remote_apps(report: &Path) -> Value {
    let saved = common::json(report, 64_000);
    if saved["format"] != "neko-gateway-v1" || saved["status"] != "configured" {
        return json!([]);
    }
    json!(saved["services"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|a| a.len() <= 40 && a.bytes().all(|b| b.is_ascii_lowercase() || b == b'_'))
        .take(20)
        .collect::<Vec<_>>())
}
/// What the System tab shows (system_check.rs writes it daily, as root): names,
/// versions, counts and reasons only, each shortened.
fn system_updates(path: &Path) -> Value {
    let saved = common::json(path, 4_000_000);
    if saved["format"] != "neko-system-check-v1" {
        return json!({});
    }
    let word = |v: &Value| json!(chars(&common::sanitize(text(v)), 120));
    let updates: Vec<Value> = saved["updates"]
        .as_array()
        .into_iter()
        .flatten()
        .take(300)
        .map(|u| {
            json!({"name": word(&u["name"]), "from": word(&u["from"]), "to": word(&u["to"]),
                "security": u["security"].as_bool(), "reboot": u["reboot"] == true,
                "restarts": u["restarts"].as_array().into_iter().flatten().take(4).map(&word).collect::<Vec<_>>()})
        })
        .collect();
    json!({
        "checked_at": saved["checked_at"].as_f64(),
        "system": word(&saved["system"]),
        "count": saved["count"].as_u64(),
        "updates": if saved["updates"].is_array() { json!(updates) } else { Value::Null },
        "note": saved["note"].as_str().map(|n| chars(&common::sanitize(n), 300)),
        // That this Linux version gets no more updates (null while it does).
        "unsupported": saved["unsupported"].as_str().map(|n| chars(&common::sanitize(n), 300)),
        // Why it is not known which updates fix a security issue (null when it is).
        "security_note": saved["security_note"].as_str().map(|n| chars(&common::sanitize(n), 300)),
        // "required", "not_required" or "unknown" (the check could not tell).
        "restart": saved["restart"]
            .as_str()
            .filter(|state| ["required", "not_required"].contains(state))
            .unwrap_or("unknown"),
        "restart_reasons": saved["restart_reasons"].as_array().into_iter().flatten().take(5).map(&word).collect::<Vec<_>>(),
        // A Linux that updates only as a whole: whether the boot menu can start the
        // snapshot taken before the monthly system update.
        "boot_snapshots": saved["boot_snapshots"] == true,
    })
}
/// Which of the system's own updates NekoServer installs by itself, for the System tab:
/// the security ones on the weekly update night and all of them on the monthly night,
/// each unless switched off in setup; and whether this Linux updates only as a whole
/// (Arch, openSUSE Tumbleweed), where security updates alone do not exist and the monthly
/// night installs only after a snapshot of the system disk the boot menu can start; and
/// whether it is CentOS Stream, whose security updates cannot be told apart.
fn system_installs(cfg: &Value, os_release: &str) -> Value {
    use crate::system_update::{family, wanted, Kind};
    let family = family(os_release);
    json!({
        "security_weekly": wanted(cfg, Kind::Security),
        "all_monthly": wanted(cfg, Kind::All),
        "rolling": family.is_some_and(|(_, rolling)| rolling),
        "centos": family.is_some_and(|(name, _)| name == "centos"),
    })
}
/// Major app updates the daily update check found but leaves for you to approve (its
/// notes on the SSD, written again at every check).
fn updates(cfg: &Value, data_ok: bool) -> Value {
    let run = Path::new(text(&cfg["data_mount"]))
        .join(crate::updates::FOLDER)
        .join("notes");
    if !data_ok {
        return json!([]);
    }
    let mut out = vec![];
    let pending = common::json(&run.join("nextcloud-major-pending.json"), 64000);
    if pending["status"] == "manual_major_upgrade_required" {
        out.push(json!({"app":"nextcloud","name":"Nextcloud","current":chars(text(&pending["current"]),40),"available":chars(text(&pending["available"]),40)}));
    }
    json!(out)
}
/// A new major version of another app or part (updates.rs `major_jump`) waits until you
/// choose it on the Updates page: shown and alerted like Immich's and Nextcloud's, so
/// it never waits unseen. None for an app with a version chosen already.
fn held_majors(waiting: &Value) -> Vec<Value> {
    let apps = waiting["apps"].as_array().into_iter().flatten();
    apps.filter_map(|app| {
        let rows = app["waiting"].as_array()?;
        if rows.iter().any(|w| w["approved"] == true) {
            return None;
        }
        let newest = rows.iter().filter(|w| w["major"] == true).max_by(|a, b| {
            a["first_seen"]
                .as_f64()
                .partial_cmp(&b["first_seen"].as_f64())
                .unwrap_or(std::cmp::Ordering::Equal)
        })?;
        let id = text(&app["app"]);
        Some(
            json!({"app": id, "name": shown_app(id), "current": chars(text(&app["installed"]), 40),
            "available": chars(text(&newest["version"]), 40), "chosen_on_updates_page": true}),
        )
    })
    .collect()
}
/// Whether Immich's photos and videos live on the drive mounted at `folder` (where setup
/// put them, "locations").
fn holds_photos(cfg: &Value, folder: &Path) -> bool {
    common::immich_wanted(cfg)
        && common::files_root(cfg, "photos").is_ok_and(|root| root.as_path() == folder)
}
/// Added to a nearly full drive's advice when Immich's photos are on it. Photos grow on
/// it every week, and deleting photos in Immich frees nothing for 30 days: Immich keeps
/// them in its Trash (trash.days, 30 by default).
const PHOTOS_HERE: &str = " Immich's photos and videos are stored here too. Photos you delete in Immich free their space only once they leave Immich's Trash. That happens after 30 days, or at once with Empty trash in Immich's Trash. For a bigger drive, see STORAGE.md, \"Moving to a bigger drive\".";
/// A nearly full drive's advice, with what to know when Immich's photos are on it.
fn drive_space_advice(id: &str, full: bool, photos: bool) -> String {
    let advice = space_advice(id, full);
    if photos {
        format!("{advice}{PHOTOS_HERE}")
    } else {
        advice.to_string()
    }
}
/// What a nearly full drive stops, and how to free it.
fn space_advice(id: &str, full: bool) -> &'static str {
    match (id, full) {
        ("media_hdd", true) => "Downloads, the nightly backups and the monthly snapshot stop when it is full. Delete what you no longer watch, or old downloads, or add a bigger drive.",
        ("data_ssd", true) => "The apps keep their data, the music and their images here, and can stop working when it is full. Free up space there, or move to a bigger drive.",
        (_, true) => "Backups and uploads stop when it is full. Free up space there.",
        ("media_hdd", false) => "It is 90% or more full. Downloads, the nightly backups and the monthly snapshot stop once it is full. Before then, delete what you no longer watch, or old downloads.",
        ("data_ssd", false) => "It is 90% or more full. The apps keep their data, the music and their images here, and can stop working once it is full. Free up space there before then.",
        _ => "It is 90% or more full. Backups and uploads stop once it is full. Free up space there before then.",
    }
}
/// What a drive's health alert says: what its own health check (SMART) found, in plain
/// words, and what to do: the drive may fail and should be replaced while it still works.
fn health_advice(id: &str, code: Option<&str>, failing: bool) -> String {
    let found = match code {
        Some("bad_sectors") => BAD_SECTORS,
        Some("spare_sectors") => SPARE_SECTORS,
        Some("failed" | "nvme_critical") => SMART_FAILED,
        Some("nvme_worn" | "ssd_worn") => NVME_WORN,
        _ => "Its own health check (SMART) reports errors",
    };
    let what = match (id, failing) {
        ("os", true) => "It may stop working at any time. Your apps and files are on the other drives. Check that the Backups page shows recent completed backups, and move Linux to a new drive soon. RECOVERY.md explains how, under \"Replace the OS and reattach the existing store\".",
        (_, true) => "It may stop working at any time, and what is on it with it. Check that the Backups page shows recent completed backups. Then move its files to a new drive while it still works: connect the new drive and, in the NekoServer folder, run sudo python3 migrate.py list. STORAGE.md explains how, under \"Moving to a bigger drive\".",
        ("os", false) => "It still works, but plan to replace it, and keep the backups running.",
        (_, false) => "It still works, but plan to replace it, and keep the backups running. To move its files to a new drive, run this command in the NekoServer folder: sudo python3 migrate.py. STORAGE.md explains how, under \"Moving to a bigger drive\".",
    };
    filled("{found}. {what}", &[("found", &found), ("what", &what)])
}
/// backup_secrets.py's key: without it every monthly snapshot holds the app password
/// files in plain text (the monthly job says so in its log each run; the dashboard
/// says so all the time, so it can't go unnoticed).
const BACKUP_KEY_FILES: [&str; 2] = [
    "/etc/nekoserver-backups/secrets-key.p8",
    "/etc/nekoserver-backups/secrets-recipient.pem",
];
fn backup_key_ready() -> bool {
    BACKUP_KEY_FILES.iter().all(|p| Path::new(p).is_file())
}
/// Whether this server is still signed in to Tailscale, and when its sign-in runs out
/// (`days_left`; none when key expiry is switched off). Null without Tailscale.
fn tailscale_login(cfg: &Value, now: f64) -> Value {
    let (code, out) = probe(&["tailscale", "status", "--json"], 10);
    if code != 0 && out.trim().is_empty() {
        return Value::Null;
    }
    let status = serde_json::from_str(&out).unwrap_or(Value::Null);
    let mut login = login_state(&status, now);
    login["owner_choice"] = json!(owner_choice(cfg, &status));
    login
}
/// Why the owner still has to say who may see the dashboard (owner.rs choice_due); None too
/// while the dashboard has no Tailscale address.
fn owner_choice(cfg: &Value, status: &Value) -> Option<&'static str> {
    let dashboard = &cfg["dashboard"];
    if dashboard["remote"] == false {
        return None;
    }
    crate::owner::choice_due(status, dashboard["owners"].is_array())
}
/// How many days before Tailscale's sign-in runs out the dashboard starts to warn.
const EXPIRY_WARNING_DAYS: f64 = 14.0;
/// Tailscale's sign-in time is already over while it still says "Running" (it can lag
/// behind its key's expiry): the server is signed out, not "running out soon".
fn signed_in_until_past(tailscale: &Value) -> bool {
    tailscale["days_left"].as_f64().is_some_and(|d| d < 0.0)
}
fn login_state(status: &Value, now: f64) -> Value {
    let state = chars(status["BackendState"].as_str().unwrap_or("unknown"), 40);
    // Go writes a time that was never set as its zero time, "0001-01-01T00:00:00Z": that
    // is no expiry (key expiry switched off), not a sign-in that ran out 2000 years ago.
    let days_left = status["Self"]["KeyExpiry"]
        .as_str()
        .and_then(|s| chrono::DateTime::parse_from_rfc3339(s).ok())
        .filter(|t| t.timestamp() > 0)
        .map(|t| ((t.timestamp() as f64 - now) / 86400.0).floor());
    // A server signed in before keeps its Tailscale name and addresses when the sign-in
    // runs out; one never signed in has neither.
    let known = status["Self"]["DNSName"]
        .as_str()
        .is_some_and(|n| !n.is_empty())
        || status["Self"]["TailscaleIPs"]
            .as_array()
            .is_some_and(|a| !a.is_empty());
    json!({"state": state, "days_left": days_left, "signed_in_before": known})
}
/// How hot the processor is, as an alert level. Current processors run at 95 °C (AMD)
/// or 100 °C (Intel) under full load by design, so one such reading is no alarm: urgent
/// at the chip's own critical limit or 105 °C at once, otherwise only after
/// five minutes above 95 °C; a warning after five minutes at 80 °C or more.
fn cpu_heat(s: &Value) -> Option<&'static str> {
    let temp = s["metrics"]["temperature"].as_f64()?;
    let crit = s["metrics"]["temperature_crit"].as_f64();
    if crit.is_some_and(|c| temp >= c) || temp >= 105.0 {
        return Some("critical");
    }
    let now = s["generated_at"].as_f64()?;
    if temp > 95.0 && held(&s["history"], now, |v| v > 95.0) {
        Some("critical")
    } else if temp >= 80.0 && held(&s["history"], now, |v| v >= 80.0) {
        Some("warning")
    } else {
        None
    }
}
/// Every reading of the last five minutes (and there is one from five minutes ago) is hot.
fn held(history: &Value, now: f64, hot: impl Fn(f64) -> bool) -> bool {
    let recent: Vec<(f64, Option<f64>)> = history
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|r| Some((now - r["at"].as_f64()?, r["temperature"].as_f64())))
        .filter(|(age, _)| (0.0..=330.0).contains(age))
        .collect();
    recent.iter().any(|(age, _)| *age >= 290.0) && recent.iter().all(|(_, t)| t.is_some_and(&hot))
}
/// A drive on the NAS stopped taking writes and the NAS check holds the apps.
fn nas_held(s: &Value) -> bool {
    s["storage"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|d| d["held_by_nas_watch"] == true)
}
/// The apps that are stopped (exited, never started or dead) while the app SSD or the
/// media HDD is missing, while the NAS check holds them, or while the server is ready to be
/// switched off: they are stopped on purpose, and start again by themselves once the drive is
/// back (or takes writes again), or the pause is over.
fn held_apps(s: &Value) -> Vec<&Value> {
    let away = s["storage"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|d| d["id"] != "os" && d["status"] != "mounted");
    // The apps stopped while a shared folder of yours does not answer (shared_folders.rs).
    let for_shares: Vec<&str> = s["shared_folders"]["held"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect();
    let any_stopped = away || nas_held(s) || s["switch_off"]["paused"] == true;
    s["applications"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| {
            a["state"] == DOCKER_DOWN
                || (["exited", "created", "dead"].contains(&text(&a["state"]))
                    && (any_stopped || for_shares.contains(&text(&a["id"]))))
        })
        .filter(|a| !text(&a["name"]).is_empty())
        .collect()
}
/// The names of the apps `held` (held_apps), for the words of an alert.
fn names_of<'a>(held: &[&'a Value]) -> Vec<&'a str> {
    held.iter().map(|a| text(&a["name"])).collect()
}
/// What the check of your shared folders found (shared_folders.rs), from its report on
/// the app SSD: each folder, the share it is on, whether it answers, and the apps it
/// stopped. Null without one.
fn shared_folders(data: &Path, ok: bool) -> Value {
    if !ok {
        return Value::Null;
    }
    let found = common::json(&data.join("reports/shared-folders.json"), 64000);
    if found["shares"].is_array() {
        found
    } else {
        Value::Null
    }
}
/// The name the page uses for an app id ("jellyfin" is "Jellyfin").
fn shown_app(id: &str) -> &str {
    APPS.iter().find(|a| a.0 == id).map_or(id, |a| a.1)
}
/// The share answers, and only its place in the library is missing, because that place
/// is on one of the drives that is away: that drive's alert says it.
fn only_its_drive_away(s: &Value, row: &Value) -> bool {
    let point = text(&row["point"]);
    row["answers"] == true
        && !point.is_empty()
        && s["storage"].as_array().into_iter().flatten().any(|d| {
            let mount = text(&d["mount"]).trim_end_matches('/');
            d["status"] != "mounted" && !mount.is_empty() && point.starts_with(&format!("{mount}/"))
        })
}
/// One alert for each shared folder of yours that does not answer, naming the share,
/// the folder and the apps stopped for it.
fn share_alerts(s: &Value) -> Vec<(String, String, String)> {
    s["shared_folders"]["shares"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["ready"] == false && !only_its_drive_away(s, row))
        .map(|row| {
            let apps: Vec<&str> = row["apps"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(shown_app)
                .collect();
            let stopped = if apps.is_empty() {
                "Nothing is saved in its place.".to_string()
            } else {
                counted(
                    apps.len(),
                    &Forms::new(
                        "{apps} is stopped until the folder is connected again, so nothing is saved in its place.",
                        "{apps} are stopped until the folder is connected again, so nothing is saved in its place.",
                    ),
                    &[("apps", &listed(&apps, How::And))],
                )
            };
            // A share that answers but is not where the apps see it (a folder chosen before
            // still connected there, or a mount that failed) needs a restart, not the NAS.
            let (title, help) = if row["answers"] == true {
                ("Shared folder {share} is not connected to the apps", "The network storage box responds, but the folder is not connected where the apps can see it. Restart your server: it connects the folder when it starts.")
            } else {
                ("Shared folder {share} is not responding", "Switch on the network storage box, or check its network connection. The folder then connects again, and the apps start automatically within a minute.")
            };
            let share = chars(text(&row["share"]), 80);
            let path = chars(text(&row["path"]), 120);
            let named: &crate::words::Named = &[
                ("share", &crate::words::Given(&share)),
                ("path", &Technical(&path)),
                ("stopped", &stopped),
                ("help", &help),
            ];
            (
                format!("share:{}", chars(text(&row["holds"]), 20)),
                filled(title, named),
                filled("{path} on {share} is not connected. {stopped} {help}", named),
            )
        })
        .collect()
}
/// An app's state while Docker, which runs every app, is stopped, failed or not answering.
const DOCKER_DOWN: &str = "docker_down";
/// Seconds Docker may not answer before the apps count as down with it: a reading it
/// misses now and then says nothing, a Docker that hangs (a full or failing disk) does.
const DOCKER_SILENT: f64 = 300.0;
/// Docker is stopped or failed (its row of the startup list), or has not answered for
/// DOCKER_SILENT (`docker_silent_since`), and could not say how the apps are ("unknown"):
/// none of them runs without it, so each is marked `docker_down` and held, and Docker's
/// one alert names them instead of one "not checked yet" item per app.
fn apps_without_docker(s: &mut Value) {
    let stopped = s["startup"].as_array().into_iter().flatten().any(|u| {
        u["unit"] == "docker.service" && ["failed", "inactive"].contains(&text(&u["active"]))
    });
    let silent = s["generated_at"].as_f64().unwrap_or(0.0)
        - s["docker_silent_since"].as_f64().unwrap_or(f64::MAX)
        >= DOCKER_SILENT;
    if !stopped && !silent {
        return;
    }
    for a in s["applications"].as_array_mut().into_iter().flatten() {
        if a["state"] == "unknown" {
            a["state"] = json!(DOCKER_DOWN);
        }
    }
}
/// Since when Docker has not answered (its apps "unknown"), kept across the readings of
/// one boot (`cpu`: this reading's, with the boot id). After a restart the time before it
/// never counts: Docker still starting is not a Docker that hangs.
fn docker_silent_since(silent: bool, previous: &Value, cpu: &Value, now: f64) -> Option<f64> {
    let same_boot = previous["cpu"]["boot"] == cpu["boot"];
    silent.then(|| {
        previous["docker_silent_since"]
            .as_f64()
            .filter(|_| same_boot)
            .unwrap_or(now)
    })
}
/// What Docker's alert says when it is down: the apps it stopped and how to start it.
/// `command`: how Docker is started again ("start", or "restart" when it runs but does
/// not answer).
fn docker_down_advice(apps: &[&str], command: &str) -> String {
    filled(
        "Your apps can't run without it: {apps}. Restart your server, or start Docker with this command: {command}. The apps start with it. If a drive is not connected, connect it first. If Docker stops again, this command shows why: sudo journalctl -u docker.service -n 60",
        &[
            ("apps", &listed(apps, How::And)),
            ("command", &Technical(format!("sudo systemctl {command} docker"))),
        ],
    )
}
/// Marks the apps stopped on purpose (`held`), so the page says the drive's one alert
/// instead of one "stopped" per app: decided here, once.
fn mark_held(s: &mut Value) {
    apps_without_docker(s);
    let held: Vec<Value> = held_apps(s).iter().map(|a| a["id"].clone()).collect();
    if let Some(apps) = s["applications"].as_array_mut() {
        for a in apps {
            let on_hold = held.contains(&a["id"]);
            a["held"] = json!(on_hold);
        }
    }
}
/// The names in setup's list of recommended download sources waiting for an answer, cut
/// to a sensible length; anything else in the file is dropped.
fn recommended_sources(report: &Value) -> Value {
    let names: Vec<String> = report["sources"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|name| !name.trim().is_empty())
        .take(20)
        .map(|name| chars(name, 60))
        .collect();
    json!(names)
}
/// Whether streaming in Jellyfin asks for its TMDB key, and why the key pasted last was not
/// taken (empty when nothing is said), as a short safe reason (common::sanitize).
fn streaming_key(report: &Value) -> (bool, String) {
    let needed = report["needed"] == true;
    let why = if needed {
        common::sanitize(report["why"].as_str().unwrap_or(""))
    } else {
        String::new()
    };
    (needed, why)
}
/// The steps of setup that failed in its last run, as setup wrote them down
/// (installer.py, reports/setup-unfinished.json): each with its reason and, when the
/// reason is a kind setup knows a fix for (known_fixes.py), the fix. Only what the page
/// shows is kept, cut to a sensible length; anything else in the file is dropped.
fn setup_unfinished(report: &Value) -> Value {
    let steps: Vec<Value> = report["steps"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|step| !text(&step["id"]).is_empty() && !text(&step["title"]).is_empty())
        .take(40)
        .map(|step| {
            let fix_steps: Vec<String> = step["fix"]["steps"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .take(6)
                .map(|line| chars(line, 600))
                .collect();
            // Which step is setup's "press Retry", as setup says (known_fixes.py retry_step).
            let mut row = json!({"id": chars(text(&step["id"]), 60), "title": chars(text(&step["title"]), 120),
                "reason": chars(text(&step["reason"]), 1000),
                "fix": chars(text(&step["fix"]["title"]), 200), "fix_steps": fix_steps});
            // Which step is setup's "press Retry", when setup says (known_fixes.py
            // retry_step; null: none of them).
            if let Some(retry) = step["fix"].get("retry_step") {
                row["retry_step"] = json!(retry.as_u64().filter(|n| *n < 6));
            }
            row
        })
        .collect();
    json!({ "unfinished": steps })
}
/// A fix's steps the page can say: all but setup's "press Retry" (the page has no Retry
/// button), known by its number (`retry_step`); in a report an older setup wrote, without
/// one, by its frozen first words (OLD_RETRY_STEP).
fn page_steps<'a>(step: &Value, lines: &[&'a str]) -> Vec<&'a str> {
    let retry = step["retry_step"].as_u64();
    lines
        .iter()
        .enumerate()
        .filter(|(at, line)| match retry {
            Some(retry) => *at as u64 != retry,
            None if step["retry_step"].is_null() && step.get("retry_step").is_some() => true,
            None => !line.starts_with(OLD_RETRY_STEP),
        })
        .map(|(_, line)| *line)
        .collect()
}
/// How setup's "press Retry" step began in the reports of 2.0.0-rc.13 and earlier, which
/// do not number it. Never shown, never reworded.
const OLD_RETRY_STEP: &str = "Then press Retry";
/// What Needs attention says of a setup step that failed: its reason, the fix when
/// there is one, and the command to run. Setup itself is never started from the page:
/// that would be root's setup run from a web page.
fn setup_step_detail(step: &Value) -> String {
    // Setup's own reason (Python wrote it whole), then whole sentences of ours.
    let mut sentences = vec![];
    let reason = text(&step["reason"]).trim();
    if !reason.is_empty() {
        // A reason from an older setup may end without its full stop.
        let stop = if reason.ends_with(['.', '!', '?']) {
            ""
        } else {
            "."
        };
        sentences.push(format!("{reason}{stop}"));
    }
    let fix = text(&step["fix"]);
    if !fix.is_empty() {
        sentences.push(filled("What usually fixes it: {fix}.", &[("fix", &fix)]));
        let lines: Vec<&str> = step["fix_steps"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .collect();
        for (number, line) in page_steps(step, &lines).into_iter().enumerate() {
            sentences.push(filled(
                "{number}. {step}",
                &[("number", &(number + 1)), ("step", &line)],
            ));
        }
    }
    sentences.push(SETUP_AGAIN_FOR_STEP.to_string());
    sentences.join(" ")
}
/// The end of a failed setup step's alert: the page never starts setup itself (that would
/// be root's setup run from a web page).
const SETUP_AGAIN_FOR_STEP: &str = "Then run setup again in a terminal on your server. It continues with this step and keeps what is already done. The dashboard can't start setup for you. Command: sudo bash install.sh";
/// Where the backups are kept, for the page: on the same filesystem as what they copy
/// (one drive for the apps, the media and the backups, or the disk Linux runs from), and
/// whether a weekly copy goes to a USB drive of its own.
fn backup_place(cfg: &Value) -> Value {
    json!({
        "same_drive": common::roles_share_one_filesystem(cfg),
        "offline": !text(&cfg["photos"]["external_backup_uuid"]).is_empty(),
        "drive": backup_here::backups_key(cfg),
    })
}
/// This PC's time zone changed since setup wrote the schedules in its zone (the settings'
/// "timezone": "auto"): (the zone they still run in, this PC's now). Their night is then
/// the old zone's, so the backups and the monthly update could stop the apps in the day.
/// None while they agree, or can't be told.
fn zone_moved(cfg: &Value, localtime: &Path, etc_timezone: &Path) -> Option<(String, String)> {
    let saved = &cfg["timezone"];
    let zone = saved["zone"]
        .as_str()
        .filter(|_| saved["follows_this_pc"] == true)?;
    let now = this_pc_zone(localtime, etc_timezone)?;
    // Two names of one zone ("UTC", "Etc/UTC") have the same rules file: not a change.
    let rules = |name: &str| fs::read(Path::new("/usr/share/zoneinfo").join(name)).ok();
    let same = now == zone || rules(&now).is_some_and(|r| Some(r) == rules(zone));
    (!same).then(|| (zone.to_string(), now))
}
/// This PC's time zone, read as setup reads it (neko_common.local_timezone): the
/// /etc/localtime link, else /etc/timezone.
fn this_pc_zone(localtime: &Path, etc_timezone: &Path) -> Option<String> {
    let linked = fs::read_link(localtime).ok().and_then(|link| {
        let link = link.to_string_lossy().into_owned();
        link.split_once("zoneinfo/")
            .map(|(_, name)| name.to_string())
    });
    let name =
        linked.or_else(|| Some(fs::read_to_string(etc_timezone).ok()?.trim().to_string()))?;
    let plain = !name.is_empty()
        && name.len() <= 64
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"/_+-".contains(&b));
    plain.then_some(name)
}
/// Said for as long as the backups are on the drive they copy and no copy goes anywhere
/// else (setup says it once, before the choice is made).
const SAME_DRIVE: &str = "One drive holds the apps, your files and their backups. The backups protect you from a mistake, like a deleted or changed file, but not from losing that drive. Add a second drive for the backups, or a USB drive for the weekly copy, and run setup again.";
/// What a drive's "unavailable" alert says, by its status. `stopped`: the apps it
/// stopped, named first so the page shows them before "Show more" ("" for none).
/// A drive whose status is "wrong_drive" is connected and mounted, but is not the one
/// setup chose: a reformat gives a drive a new identity, a replaced drive has another,
/// or another part of the drive is mounted there. "Reconnect it" could not help there;
/// running setup (after a reformat or replacement on purpose) does.
fn unavailable_detail(status: &str, stopped: &[&str]) -> String {
    const WRONG_DRIVE_STEPS: &str = "If you reformatted or replaced this drive on purpose, run setup again so NekoServer uses the new one: sudo bash install.sh. Otherwise, connect the drive you chose during setup and restart your server.";
    let apps = listed(stopped, How::And);
    let named: &crate::words::Named = &[("apps", &apps), ("steps", &WRONG_DRIVE_STEPS)];
    let sentence = match (status == "wrong_drive", stopped.is_empty()) {
        (true, true) => "A different drive is connected in its place, or this drive was reformatted or replaced. The apps that use it are stopped so nothing is saved on the wrong drive. {steps}",
        (true, false) => "A different drive is connected in its place, or this drive was reformatted or replaced. Stopped so nothing is saved on the wrong drive: {apps}. {steps}",
        (false, true) => "The drive is not plugged in, or your server can't open it. The apps that use it are stopped so nothing is saved in its place. Connect it again. The apps then start automatically within a minute. If they don't, restart your server.",
        (false, false) => "The drive is not plugged in, or your server can't open it. Stopped until it is connected again, so nothing is saved in its place: {apps}. Connect it again. The apps then start automatically within a minute. If they don't, restart your server.",
    };
    filled(sentence, named)
}
/// The quiet reminder of the backup cards: no card of the set written for
/// `reminder_days` (shared.json) while they are switched on. The phone gets it without a
/// sound (notify.rs QUIET); a card plugged in overnight ends it.
pub(crate) const CARDS_QUIET: &str = "cards:quiet";
fn cards_reminder(s: &Value) -> Option<(&'static str, String, String)> {
    let set = &s["cards"]["set"];
    if s["cards"]["enabled"] != true || set["cards"].as_array().is_none_or(|c| c.is_empty()) {
        return None;
    }
    let days = common::SHARED["cards"]["reminder_days"]
        .as_f64()
        .unwrap_or(30.0);
    let since = set["last_write_at"]
        .as_f64()
        .or_else(|| set["started_at"].as_f64())?;
    let now = s["generated_at"].as_f64()?;
    if now - since < days * 86400.0 {
        return None;
    }
    Some((
        CARDS_QUIET,
        counted(
            days as u64,
            &Forms::new(
                "No backup card written for {count} day",
                "No backup card written for {count} days",
            ),
            &[],
        ),
        "Photos and documents added since then are not on a backup card yet. Plug one of your backup cards into the server and leave it in overnight, or write to it now from the Backup cards page. Then store the card somewhere else again.".to_string(),
    ))
}
pub(crate) fn alerts(s: &Value) -> Value {
    let mut out = Alerts::default();
    // The drives first: a drive that is away is the cause of much that follows, and the
    // page keeps this order among alerts that are as urgent.
    // Apps stopped on purpose while a drive is missing are named in that drive's alert,
    // not raised one by one (each with advice that can't help): one alert to act on.
    let held_rows = held_apps(s);
    let held = names_of(&held_rows);
    let named = drive_alerts(&mut out, s, &held);
    replaced_drive_alert(&mut out, s);
    setup_alerts(&mut out, s);
    internet_alerts(&mut out, s);
    delivery_alerts(&mut out, s);
    tailscale_alerts(&mut out, s);
    owner_alert(&mut out, s);
    startup_alerts(&mut out, s);
    nas_target_alerts(&mut out, s);
    for a in s["arrays"].as_array().into_iter().flatten() {
        array_alert(&mut out, a);
    }
    load_alerts(&mut out, s);
    nas_hold_alert(&mut out, s, &held, named);
    for a in s["applications"].as_array().into_iter().flatten() {
        if !held_rows.iter().any(|h| h["id"] == a["id"]) {
            app_alert(&mut out, a);
        }
    }
    let stopped = way_back_stopped(s);
    for j in s["backups"].as_array().into_iter().flatten() {
        // Waiting for a missing drive: its alert says what to do. An upgrade that could not
        // be put back has an alert of its own.
        if !j["blocked"].is_string() && !(stopped && j["id"] == "upgrade") {
            job_alert(&mut out, s, j);
        }
    }
    if stopped {
        way_back_alert(&mut out, s);
    }
    key_alerts(&mut out, s);
    integrity_alerts(&mut out, s);
    update_alerts(&mut out, s);
    media_alerts(&mut out, s);
    vpn_alerts(&mut out, s);
    old_backup_alerts(&mut out, s);
    streaming_key_alerts(&mut out, s);
    finishing_alert(&mut out, s);
    change_alerts(&mut out, s);
    nest_alerts(&mut out, s);
    nest_backup_alerts(&mut out, s);
    switch_off_alerts(&mut out, s);
    json!(out.0)
}
/// What "Prepare to switch off" has to say (switch_off/after.rs), and the alerts it explains
/// left out: apps that are closed on purpose, or are still starting, are no problem yet.
fn switch_off_alerts(out: &mut Alerts, s: &Value) {
    let pause = &s["switch_off"];
    out.0
        .retain(|alert| !after::explains(pause, text(&alert["id"])));
    for (id, level, title, detail) in after::alerts(pause) {
        out.add(id.into(), level, title, &detail);
    }
}
/// This home's backups to each nest it is paired with, one row each (nest_backup); a nest
/// that was removed, or the first one when it is not paired, has none.
fn nest_backups(place: &crate::nest::Place) -> Value {
    json!(place
        .nests()
        .into_iter()
        .filter_map(|id| nest_backup(&place.for_nest(&id), id))
        .collect::<Vec<_>>())
}
/// One nest's row: how its backups and its last restore went, as the Family Nest page,
/// Needs attention and "Restore tried" read them. None when it is not paired.
fn nest_backup(one: &crate::nest::Place, id: String) -> Option<Value> {
    let invite = crate::nest::client::paired(one)?;
    let status = crate::nest::read(&one.client_file("status.json"));
    let settings = crate::nest::read(&one.client_file("settings.json"));
    let points = crate::nest::read(&one.client_file("snapshots.json"));
    let tested = crate::nest::read(&one.client_file("restore-tested.json"));
    Some(
        json!({"id": id, "from": invite.from, "state": status["state"],
        "message": status["message"], "hold": status["hold"], "last_success": status["last_success"]["at"],
        "paired_at": modified_at(&one.pairing_file()),
        "no_folders": crate::nest::client::folders(&settings).is_empty(),
        "missing_folders": status["missing_folders"],
        "future": future_points(&points),
        "old_points": crate::nest::client::pairing(one),
        "kit": crate::nest::read(&one.client_file("kit.json")),
        "schedule_off": settings["time"] == "off",
        "restore": nest_restore_word(&tested)}),
    )
}
/// One nest's answer for "Restore tried", from its own last restore that reached restic
/// (restore-tested.json, nest::client::restore): "seen" when it completed, "not_working"
/// when it stopped; null with none, or with a record that has no time.
fn nest_restore_word(record: &Value) -> Value {
    if !record["at"].is_u64() {
        return Value::Null;
    }
    match record["state"].as_str() {
        Some("completed") => json!("seen"),
        Some("failed") => json!("not_working"),
        _ => Value::Null,
    }
}
/// The Family Nest's answer for "Restore tried" (restore_said "nest_restore"), from each
/// paired nest's own answer (`restore`, nest_restore_word): "not_working" when any nest's
/// last restore stopped, "seen" only when every nest's last restore worked, else null.
/// A restore that worked from one nest never hides one that failed from another.
fn nest_restore_said(nests: &[Value]) -> Value {
    let words: Vec<Option<&str>> = nests.iter().map(|n| n["restore"].as_str()).collect();
    if words.contains(&Some("not_working")) {
        json!("not_working")
    } else if !words.is_empty() && words.iter().all(|w| *w == Some("seen")) {
        json!("seen")
    } else {
        Value::Null
    }
}
/// The restore points of this home's last listing (snapshots.json) dated in the future
/// (nest::client::restore_points): how many and the newest one's date, or null.
fn future_points(listed: &Value) -> Value {
    let future: Vec<&str> = listed["snapshots"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|p| p["future"] == true)
        .filter_map(|p| p["time"].as_str())
        .collect();
    match future.iter().max() {
        Some(newest) => {
            json!({"count": future.len(), "newest": newest.chars().take(10).collect::<String>()})
        }
        None => Value::Null,
    }
}
/// The id part of a nest's alerts: "first" for the first nest, else its own ("n2").
fn nest_alert_id(nest: &Value) -> &str {
    match text(&nest["id"]) {
        "" => "first",
        id => id,
    }
}
/// A nest with no Recovery Kit kept for it (kit.json, nest/page.rs): none saved on a USB
/// key nor said to be kept on paper or in a password manager, or only one from before
/// this server paired again with another slot, which opens only that old slot. Said a
/// day after pairing, so pairing and saving the kit at one sitting raises nothing.
fn kit_alert(out: &mut Alerts, nest: &Value, who: &str, now: u64) {
    let kit = &nest["kit"];
    if kit["saved_at"].is_u64() || kit["kept_elsewhere_at"].is_u64() {
        return;
    }
    let paired = nest["paired_at"].as_f64().unwrap_or(now as f64);
    if (now as f64) - paired < 86_400.0 {
        return;
    }
    let (title, detail) = if kit["outdated_at"].is_u64() {
        (
            filled("Your Recovery Kit for {who} is out of date", &[("who", &who)]),
            filled(
                "You saved it before your server was paired with {who} again. It opens only the space your server backed up to before, not the one your backups go to now. If your server is lost, a new server needs the new kit to get your backups back from {who}. Save the kit again on the Family Nest page. You can save it on a USB key, or keep it on paper or in a password manager and say so there.",
                &[("who", &who)],
            ),
        )
    } else {
        (
            filled("No Recovery Kit is saved for {who}", &[("who", &who)]),
            filled(
                "If your server is lost, a new server needs the Recovery Kit to get your backups back from {who}. Without it, nobody can. Save it on a USB key on the Family Nest page, or keep it on paper or in a password manager and say so there.",
                &[("who", &who)],
            ),
        )
    };
    out.add(
        format!("nest:kit:{}", nest_alert_id(nest)),
        "warning",
        title,
        &detail,
    );
}
/// This home's backups to a nest that failed, or have not worked for the nest's limit
/// (3 days): said on Needs attention and to the phone, not only on the Family Nest page.
fn nest_backup_alerts(out: &mut Alerts, s: &Value) {
    let now = s["generated_at"].as_f64().unwrap_or(0.0) as u64;
    for nest in s["nest"]["backups"].as_array().into_iter().flatten() {
        let who = match text(&nest["from"]) {
            "" => NEST_UNNAMED,
            named => named,
        };
        // Said to the nest's owner too (nest_alerts), in the same words: the nest's tidy-up
        // stops for them (nest::host::preview_from).
        if let Some(count) = nest["future"]["count"].as_u64() {
            out.add(
                format!("nest:dated:{}", nest_alert_id(nest)),
                "warning",
                filled("Backups dated in the future at {who}", &[("who", &who)]),
                &counted(
                    count,
                    &Forms::new(
                        "{count} backup is dated after today. The newest is dated {newest}. Until it is gone, the clean-up of old backups at the nest deletes none of your old backups, so no real backup is deleted in its place. If your server's clock is right, someone may have used your server's key to add it. Check your server, and tell {who}. FAMILY-NEST.md explains how the nest's owner deletes it.",
                        "{count} backups are dated after today. The newest is dated {newest}. Until they are gone, the clean-up of old backups at the nest deletes none of your old backups, so no real backup is deleted in their place. If your server's clock is right, someone may have used your server's key to add them. Check your server, and tell {who}. FAMILY-NEST.md explains how the nest's owner deletes them.",
                    ),
                    &[("newest", &text(&nest["future"]["newest"])), ("who", &who)],
                ),
            );
        }
        kit_alert(out, nest, who, now);
        // The nest holds restore points from before this server was paired with it, and the
        // backups wait (nest::client::pairing): said alone, never as "no folders chosen",
        // which would lead the owner to start the backups that push them out.
        if nest["old_points"]["old_points"] == "held" {
            let newest = text(&nest["old_points"]["found"]["newest"]);
            out.add(
                format!("nest:backup:{}", nest_alert_id(nest)),
                "warning",
                filled(
                    "Backups to {who} are waiting: it has older backups of your home",
                    &[("who", &who)],
                ),
                &filled(
                    "The nest at {who} has backups of your home from before your server was paired with it. The newest is from {newest}. New backups would push them out during the clean-up of old backups, so none are made. Restore what you need first. Run setup again on your server (sudo bash install.sh). If it asks about a restore, choose Restore from Family Nest. If it doesn't ask, restore the folders on the Family Nest page. If you don't need these backups, press Start new backups on the Family Nest page.",
                    &[("who", &who), ("newest", &newest.chars().take(10).collect::<String>())],
                ),
            );
            continue;
        }
        let last = nest["last_success"].as_u64();
        let failed = nest["state"] == "failed";
        // Set to "Off" (only when Back up now is pressed): no backup is ever late, and the
        // page shows when the last one was.
        let stale =
            nest["schedule_off"] != true && last.is_some_and(|at| crate::nest::host::late(at, now));
        // Nothing is backed up now: no folders are chosen, or none worked in the day after
        // pairing. A first backup still uploading can take longer than a day, and is no fault.
        let no_folders = nest["no_folders"] == true;
        let nothing = !crate::nest::client::RUNNING.contains(&text(&nest["state"]))
            && match last {
                Some(_) => no_folders,
                None => nest["paired_at"]
                    .as_f64()
                    .is_some_and(|at| now as f64 - at > 86_400.0),
            };
        // A folder whose drive is not connected is left out of every backup, which still
        // ends "Backed up": said here, or the folder could go unbacked for months.
        let missing: Vec<&str> = nest["missing_folders"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .collect();
        let message = text(&nest["message"]).to_string();
        // A hold (nest::client::backup_held) is no fault of the connection: it says itself
        // what ends it.
        use crate::nest::client::{hold_of, Hold};
        let held = matches!(
            hold_of(nest),
            Some(Hold::RestoreAtWork | Hold::SetupRestore)
        );
        let (title, detail) = match (failed, stale, last) {
            (true, _, _) if held => (
                filled(
                    "Backups to {who} are waiting for setup's restore to finish",
                    &[("who", &who)],
                ),
                message,
            ),
            (true, _, _) => (filled("Backups to {who} failed", &[("who", &who)]), message),
            // Backups run, but with no folder chosen they carry only what the apps need to
            // come back (nest::client::ALWAYS), never the photos and files.
            (false, _, Some(_)) if nothing => {
                (filled("No folders are backed up to {who}", &[("who", &who)]), message)
            }
            (false, _, _) if nothing => (filled(
                "Nothing is being backed up to {who}",
                &[("who", &who)],
            ), message),
            (false, true, Some(at)) => (
                counted(
                    now.saturating_sub(at) / 86_400,
                    &Forms::new("No backup to {who} for {count} day", "No backup to {who} for {count} days"),
                    &[("who", &who)],
                ),
                message,
            ),
            _ if !missing.is_empty() => (
                filled("Some folders are left out of backups to {who}", &[("who", &who)]),
                counted(
                    missing.len(),
                    &Forms::new(
                        "This folder was not found or is empty, so it is left out: {folders}. Its drive may not be connected.",
                        "These folders were not found or are empty, so they are left out: {folders}. Their drive may not be connected.",
                    ),
                    &[("folders", &listed(&missing, How::And))],
                ),
            ),
            _ => continue,
        };
        out.add(
            format!("nest:backup:{}", nest_alert_id(nest)),
            "warning",
            title,
            &match detail.as_str() {
                _ if nothing && no_folders => {
                    "No folders are chosen for these backups. Only what your apps need to come back goes there, when your server has it, not your photos and files. Choose the folders on the Family Nest page.".to_string()
                }
                "" => "Open the Family Nest page for details. You can also press Test the connection there.".to_string(),
                said if held => said.to_string(),
                said => filled(
                    "{said} You can press Test the connection on the Family Nest page.",
                    &[("said", &said)],
                ),
            },
        );
    }
}
/// The nest's name in an alert when its invite named no one (never in practice).
const NEST_UNNAMED: &str = "your Family Nest";
/// A family member's name in an alert when theirs is unknown.
const MEMBER_UNNAMED: &str = "a family member";
/// A family member whose backups to this nest have stopped (nest::host::late_slots):
/// the person keeping them hears it too, not only the person backing up.
fn nest_alerts(out: &mut Alerts, s: &Value) {
    let now = s["generated_at"].as_f64().unwrap_or(0.0) as u64;
    for slot in s["nest"]["slots"].as_array().into_iter().flatten() {
        slot_alerts(out, slot);
    }
    for slot in s["nest"]["late"].as_array().into_iter().flatten() {
        late_alert(out, slot, now);
    }
    for machine in s["nest"]["machines"].as_array().into_iter().flatten() {
        machine_alert(out, machine);
    }
}
/// A slot kept here whose weekly check found damage, or that holds backups dated in the
/// future.
fn slot_alerts(out: &mut Alerts, slot: &Value) {
    let name = match text(&slot["name"]) {
        "" => MEMBER_UNNAMED,
        named => named,
    };
    // The family's server cannot read the nest's check (nest::check), so the words ask
    // the nest's owner to tell them.
    if slot["check"]["result"] == "damaged" {
        out.add(
            format!("nest:check:{}", text(&slot["id"])),
            "critical",
            filled("The weekly check of {name}'s backups found damage", &[("name", &name)]),
            &filled(
                "Some of the backups stored here for {name} couldn't be read back as they were saved, so a restore from their space may fail. Tell {name} today: their server should make a fresh backup of its important folders to another place, such as a USB drive or another nest. Then check your server's media drive: the Drives page shows its health. The same backups are checked again next week.",
                &[("name", &name)],
            ),
        );
    }
    // Said to the family too (nest_backup_alerts), in the same words.
    if let Some(count) = slot["future"]["count"].as_u64() {
        out.add(
            format!("nest:future:{}", text(&slot["id"])),
            "warning",
            filled("{name}'s space has backups dated in the future", &[("name", &name)]),
            &counted(
                count,
                &Forms::new(
                    "{count} backup is dated after today. The newest is dated {newest}. Until it is gone, the clean-up of old backups deletes nothing from this space, so none of {name}'s real backups is deleted in its place. Tell {name}. Their server's clock may be wrong, or someone may have used their server's key to add it. FAMILY-NEST.md explains how to delete it once you both know which one it is.",
                    "{count} backups are dated after today. The newest is dated {newest}. Until they are gone, the clean-up of old backups deletes nothing from this space, so none of {name}'s real backups is deleted in their place. Tell {name}. Their server's clock may be wrong, or someone may have used their server's key to add them. FAMILY-NEST.md explains how to delete them once you both know which they are.",
                ),
                &[("newest", &text(&slot["future"]["newest"])), ("name", &name)],
            ),
        );
    }
}
/// A family member whose backups to this nest have stopped, with the cause the nest knows.
fn late_alert(out: &mut Alerts, slot: &Value, now: u64) {
    let name = match text(&slot["name"]) {
        "" => MEMBER_UNNAMED,
        named => named,
    };
    if slot["not_mounted"] == true {
        out.add(
            format!("nest:late:{}", text(&slot["id"])),
            "warning",
            filled("{name}'s space is not connected", &[("name", &name)]),
            "Their backups can't reach it. Restart your server. If the Family Nest page still says its drive is not connected, the space's file system may need a check.",
        );
        return;
    }
    let days = now.saturating_sub(slot["since"].as_u64().unwrap_or(now)) / 86_400;
    let forms = if slot["never"] == true {
        Forms::new(
            "No backup from {name} yet, {count} day after their space was made",
            "No backup from {name} yet, {count} days after their space was made",
        )
    } else {
        Forms::new(
            "No backup from {name} for {count} day",
            "No backup from {name} for {count} days",
        )
    };
    let title = counted(days, &forms, &[("name", &name)]);
    let when = |key: &str| {
        slot["nest_off"][key]
            .as_i64()
            .and_then(|t| chrono::DateTime::from_timestamp(t, 0))
            .map(|t| {
                t.with_timezone(&chrono::Local)
                    .format("%Y-%m-%d %H:%M")
                    .to_string()
            })
            .unwrap_or_default()
    };
    // The cause the nest knows itself comes first (nest::host::late_slots).
    let detail = if let Some(percent) = slot["full"].as_f64() {
        filled(
            "Their space here is {percent}% full, so their backups may no longer fit. Make the space bigger on the Family Nest page, or ask {name} to back up fewer folders. The backups already stored here are not affected.",
            &[("percent", &percent), ("name", &name)],
        )
    } else if slot["nest_off"].is_object() {
        filled(
            "Your server was off, or its Family Nest timer was stopped, from {from} to {until}, after their last backup arrived, so their backups couldn't reach it. Their next backup should arrive automatically. If none arrives within a day, ask {name}: the Family Nest page on their dashboard shows why. The backups already stored here are not affected.",
            &[
                ("from", &when("from")),
                ("until", &when("until")),
                ("name", &name),
            ],
        )
    } else {
        filled(
            "Their server may be switched off, or its backups stopped. Ask {name}: the Family Nest page on their dashboard shows why. The backups already stored here are not affected.",
            &[("name", &name)],
        )
    };
    out.add(
        format!("nest:late:{}", text(&slot["id"])),
        "warning",
        title,
        &detail,
    );
}
/// A Tailscale machine of the nest that is signed out, or whose sign-in runs out soon.
fn machine_alert(out: &mut Alerts, machine: &Value) {
    let (what, login) = (text(&machine["what"]), &machine["login"]);
    let signed_out = (login["state"] == "NeedsLogin" && login["signed_in_before"] == true)
        || signed_in_until_past(login);
    let soon = login["days_left"]
        .as_f64()
        .is_some_and(|d| d <= EXPIRY_WARNING_DAYS);
    if signed_out || soon {
        out.add(
            format!("nest:machine:{}", text(&machine["suffix"])),
            if signed_out { "critical" } else { "warning" },
            filled(
                if signed_out {
                    "{what} is signed out"
                } else {
                    "{what} must be signed in again soon"
                },
                &[("what", &what)],
            ),
            "Family members reach it through Tailscale, so their backups or streaming stop when its sign-in expires. If the Family Nest page asks you to, sign it in again there. Then, in the Tailscale admin console under Machines, choose Disable key expiry for it.",
        );
    }
}
/// The alerts the dashboard shows, in the order they are raised.
#[derive(Default)]
struct Alerts(Vec<Value>);
impl Alerts {
    fn add(&mut self, id: String, level: &str, title: String, detail: &str) {
        self.0
            .push(json!({"id":id,"level":level,"title":title,"detail":detail}))
    }
}
/// The shares, the time zone, where the backups are and the steps of setup.
fn setup_alerts(out: &mut Alerts, s: &Value) {
    for (id, title, detail) in share_alerts(s) {
        out.add(id, "critical", title, &detail);
    }
    if let (Some(zone), Some(now)) = (
        s["time_zone"]["schedules"].as_str(),
        s["time_zone"]["this_pc"].as_str(),
    ) {
        out.add(
            "timezone:changed".into(),
            "warning",
            "Your server's time zone changed since setup".into(),
            &filled(
                "Your server now uses {now} time, but the backups and app updates still run at night in {zone} time, as setup scheduled them. They may now run during your day and stop the apps while they run. To move them to {now} time, run setup again: sudo bash install.sh",
                &[("now", &Technical(now)), ("zone", &Technical(zone))],
            ),
        );
    }
    if s["backup_place"]["same_drive"] == true && s["backup_place"]["offline"] != true {
        out.add(
            "backup:same-drive".into(),
            "warning",
            "Your backups are on the same drive as your files".into(),
            SAME_DRIVE,
        );
    }
    // A step of setup that failed in its last run: said until a later run finishes it.
    for step in s["setup"]["unfinished"].as_array().into_iter().flatten() {
        if said_with_the_address(s, text(&step["id"])) {
            continue;
        }
        out.add(
            format!("setup:{}", text(&step["id"])),
            "warning",
            filled(
                "Setup couldn't finish {step}",
                &[("step", &text(&step["title"]))],
            ),
            &setup_step_detail(step),
        );
    }
}
/// Steps the one alert about the server's new address speaks for (delivery_alerts): the home
/// addresses, and the Tailscale ones while they work all the same.
fn said_with_the_address(s: &Value, step: &str) -> bool {
    let home = &s["home_network"];
    home["status"] == NOT_FOLLOWED
        && (step == "gateway_lan" || step == "gateway_tailnet" && home["tailnet_ready"] == true)
}
/// What that alert says: when setup is tried again when that is known, and that the
/// Tailscale addresses work when they do.
fn not_followed_words(home: &Value) -> String {
    let address = Technical(text(&home["address"]));
    let at = home["retry_at"].as_f64().and_then(|at| {
        let at = chrono::DateTime::from_timestamp(at as i64, 0)?;
        Some(at.with_timezone(&chrono::Local).format("%H:%M").to_string())
    });
    let said = match &at {
        Some(at) => filled(
            "The apps' home addresses don't work until NekoServer has set them up for {address}. The last try did not finish. NekoServer tries again at {time}. To do it now, run setup again on your server: sudo bash install.sh",
            &[("address", &address), ("time", at)],
        ),
        None => filled(
            "The apps' home addresses don't work until NekoServer has set them up for {address}. It does that automatically. If this alert is still here after 30 minutes, run setup again on your server: sudo bash install.sh",
            &[("address", &address)],
        ),
    };
    if home["tailnet_ready"] == true {
        format!("{said} {TAILNET_WORKS}")
    } else {
        said
    }
}
const TAILNET_WORKS: &str = "The Tailscale addresses keep working.";
/// The alert for a battery that runs down while its charger is connected.
pub(crate) const WEAK_CHARGER: &str = "battery:charger";
/// An alert about the battery that runs down: its id and its words.
struct BatteryWords {
    id: &'static str,
    title: &'static str,
    title_left: &'static str,
    detail: &'static str,
}
/// The words for whether the charger is connected, as `battery` found it (null: unknown).
fn battery_words(charger: &Value) -> BatteryWords {
    let on_battery = |detail| BatteryWords {
        id: "battery",
        title: "Your server is running on battery power",
        title_left: "Your server is running on battery power ({left}% left)",
        detail,
    };
    match charger.as_bool() {
        Some(true) => BatteryWords {
            id: WEAK_CHARGER,
            title: "Your server's battery is running down while its charger is connected",
            title_left: "Your server's battery is running down while its charger is connected ({left}% left)",
            detail: "The charger is connected, but it gives less power than your server uses now. When the battery runs out, your server switches off at once, even in the middle of a backup. Use the charger that came with the computer, or one with at least as many watts. If it is that charger, check its cable and plug.",
        },
        Some(false) => on_battery("Its charger is unplugged, or the power is off. When the battery runs out, your server switches off at once, even in the middle of a backup. Plug in the charger. During a power cut, shut down your server before the battery runs out: sudo poweroff"),
        None => on_battery("Your server can't tell whether its charger is connected. When the battery runs out, your server switches off at once, even in the middle of a backup. Check that the charger is plugged in and that the power is on. During a power cut, shut down your server before the battery runs out: sudo poweroff"),
    }
}
/// Whether the phone alerts or the check-ins (`section`) ended in one of `states`. One
/// switched off by choice keeps its last result in /run until a restart (its timer stopped,
/// _schedules.switched_off): that result raises nothing now.
fn ended(s: &Value, section: &str, states: &[&str]) -> bool {
    timer_on(&s[section]["timer"]) && states.contains(&text(&s[section]["status"]))
}
fn phone_alerts_failed(s: &Value) -> bool {
    ended(s, "notifications", &["fail"])
}
fn alert_server_unreached(s: &Value) -> bool {
    phone_alerts_failed(s) && s["notifications"]["reason"] == "unreachable"
}
fn check_ins_failed(s: &Value) -> bool {
    ended(s, "heartbeat", &["fail", "stale"])
}
/// Name lookup or the whole internet not working (name_lookup.rs). Raised before the alerts of
/// what fails because of it: "run setup again" can't help while no name is found.
fn internet_alerts(out: &mut Alerts, s: &Value) {
    let status = &s["name_lookup"]["status"];
    if *status == name_lookup::LOOKUP_DOWN {
        out.add(
            "name-lookup".into(),
            "warning",
            "Your server can't look up names on the internet".into(),
            "Your apps still work at home. Updates, new downloads and setup can't reach the internet. Restart your server. If this alert is still here 30 minutes after the restart, RECOVERY.md shows the repair by hand, under \"No name lookup after a power cut\".",
        );
    }
    // The phone alerts or the check-ins not getting out say the same already.
    let said = alert_server_unreached(s) || check_ins_failed(s);
    if *status == name_lookup::INTERNET_DOWN && !said {
        out.add(
            "internet".into(),
            "warning",
            "Your server can't reach the internet".into(),
            "Updates and new downloads don't work until the connection is back. Check that your router is on, that your server is connected to it, and that other devices at home can reach the internet. If they can, restart your server.",
        );
    }
}
/// Phone alerts, the battery, the home network and the outside monitor.
fn delivery_alerts(out: &mut Alerts, s: &Value) {
    // Alerts that fail to reach anyone are still said on the page.
    // The alert server not reached at all (the internet down for a day, say) is told
    // apart: running setup then could only fail its downloads too.
    if alert_server_unreached(s) {
        out.add(
            "notifications:delivery".into(),
            "warning",
            "Phone alerts are not being delivered".into(),
            "Your server couldn't reach your alert server. Check that your router and internet connection work, and that the server's clock is right (this command shows it: timedatectl). Waiting alerts are sent automatically once the alert server can be reached. If the internet works, run setup again: it sends a test message. Command: sudo bash install.sh",
        );
    } else if phone_alerts_failed(s) {
        out.add(
            "notifications:delivery".into(),
            "warning",
            "Phone alerts are not being delivered".into(),
            "The latest alerts couldn't be sent to your ntfy topic. Run setup again: it sends a test message, and asks for the topic's address or access token again if the alert server refuses them. Command: sudo bash install.sh",
        );
    }
    if s["battery"]["discharging"] == true {
        let said = battery_words(&s["battery"]["charger"]);
        let title = match s["battery"]["percent"].as_f64() {
            Some(left) => filled(said.title_left, &[("left", &format!("{left:.0}"))]),
            None => said.title.to_string(),
        };
        out.add(said.id.into(), "warning", title, said.detail);
    }
    if s["home_network"]["status"] == NOT_FOLLOWED {
        out.add(
            "home-network".into(),
            "warning",
            filled(
                "Your server's address on your home network changed to {address}",
                &[("address", &Technical(text(&s["home_network"]["address"])))],
            ),
            &not_followed_words(&s["home_network"]),
        );
    }
    if s["home_network"]["status"] == "moved" {
        out.add(
            "home-network".into(),
            "warning",
            "Your server's address on your home network changed".into(),
            &filled(
                "Your server no longer has the address {address} on your home network, so the apps' home addresses and the shared folders don't work for now. The Tailscale addresses keep working. NekoServer moves them to the new address automatically within about 10 minutes: it checks every 5 minutes, then runs setup again without questions. This page then shows the new addresses. To stop the address changing, reserve it for your server in your router (a \"DHCP reservation\"). If this alert is still here after 30 minutes, run setup again on your server: sudo bash install.sh",
                &[("address", &Technical(text(&s["home_network"]["address"])))],
            ),
        );
    }
    if check_ins_failed(s) {
        out.add(
            "heartbeat:delivery".into(),
            "warning",
            "Your server can't reach the outside service".into(),
            "Its check-ins with the outside service for outage warnings fail or have stopped, so that service can't warn you if your server goes down. Check the network connection and the check-in address.",
        );
    }
}
/// Phone access through Tailscale.
fn tailscale_alerts(out: &mut Alerts, s: &Value) {
    if s["tailscale"]["state"] == "NeedsLogin" && s["tailscale"]["signed_in_before"] == false {
        // Never signed in yet is a setup step still to do, not an urgent "sign-in ran
        // out".
        out.add(
            "tailscale:login".into(),
            "warning",
            "Phone access is not set up".into(),
            "Your server is not signed in to Tailscale yet, so your phone can't reach the apps when you're away from home. Run setup again, which guides you through it: sudo bash install.sh. Or run this command and open the link it shows: sudo tailscale up",
        );
    } else if s["tailscale"]["state"] == "NeedsLogin" || signed_in_until_past(&s["tailscale"]) {
        out.add(
            "tailscale:login".into(),
            "critical",
            "Phone access stopped: Tailscale is signed out".into(),
            "Your server is no longer signed in to Tailscale, so the app addresses on your phone don't work. Sign in again with this command: sudo tailscale up. Then, in the Tailscale admin console, choose Disable key expiry for your server so this doesn't happen again.",
        );
    } else if s["tailscale"]["state"] == "NeedsMachineAuth" {
        out.add(
            "tailscale:off".into(),
            "warning",
            "Phone access needs your approval in Tailscale".into(),
            "Your server is signed in to Tailscale, but your Tailscale account must approve it before your phone can reach the apps. In the Tailscale admin console, under Machines, find your server and choose Approve.",
        );
    } else if s["tailscale"]["state"] == "Stopped" {
        out.add(
            "tailscale:off".into(),
            "warning",
            "Phone access is off: Tailscale is switched off".into(),
            "Tailscale is switched off on your server, so your phone can't reach the apps when you're away from home. Switch it on with this command: sudo tailscale up",
        );
    } else if let Some(days) = s["tailscale"]["days_left"]
        .as_f64()
        .filter(|d| *d <= EXPIRY_WARNING_DAYS)
    {
        out.add(
            "tailscale:expiry".into(),
            "warning",
            "Your server's Tailscale sign-in expires soon".into(),
            &counted(
                days.max(0.0) as u64,
                &Forms::new(
                    "It expires in {count} day. Then the app addresses on your phone stop working. To keep your server signed in, open the Tailscale admin console, find your server under Machines, open its menu and choose Disable key expiry.",
                    "It expires in {count} days. Then the app addresses on your phone stop working. To keep your server signed in, open the Tailscale admin console, find your server under Machines, open its menu and choose Disable key expiry.",
                ),
                &[],
            ),
        );
    }
}
/// The dashboard opens for its owner only, and the owner has not said yet whether anyone
/// else may see it. It goes once they add someone or choose "Keep it only for me".
pub const OWNER_CHOICE: &str = "dashboard:owner";
fn owner_alert(out: &mut Alerts, s: &Value) {
    let (title, detail) = match s["tailscale"]["owner_choice"].as_str() {
        Some("others") => (
            "The dashboard now opens only for you",
            "Other people in your Tailscale network can't open it any more, even if they used it before. Your own devices work as they did. To let someone in, press Choose who can see it and add them. To leave it as it is, press Keep it only for me there. This message then goes away.",
        ),
        Some("tagged") => (
            "The dashboard opens only on the server itself",
            "Your server has a tag in Tailscale, so it can't tell which account is yours. That is why your phone can't open the dashboard. On the server itself, press Choose who can see it and add yourself.",
        ),
        _ => return,
    };
    out.add(OWNER_CHOICE.into(), "warning", title.into(), detail);
}
/// The services that are down because a drive they need is away (shared.json "writers":
/// each stops with its drives and starts again with them): said in that drive's alert, not
/// each on its own. Samba also needs the drives its shares are on; the others only the apps
/// drive and the media drive.
fn stopped_with_a_drive(s: &Value) -> Vec<&Value> {
    let away: Vec<&str> = s["storage"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|d| ["missing", "wrong_drive"].contains(&text(&d["status"])))
        .map(|d| text(&d["id"]))
        .collect();
    let main = away.iter().any(|id| ["data_ssd", "media_hdd"].contains(id));
    let writers = common::shared_list(&["writers"]);
    let needs_it = |unit: &str| {
        writers.contains(&unit)
            && (main || !away.is_empty() && crate::host_snapshot::SAMBA_UNITS.contains(&unit))
    };
    s["startup"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|u| ["inactive", "failed"].contains(&text(&u["active"])))
        .filter(|u| needs_it(text(&u["unit"])))
        .collect()
}
/// The services that must start with the computer.
fn startup_alerts(out: &mut Alerts, s: &Value) {
    // The apps that are down with Docker (apps_without_docker): its alert names them.
    let without_docker: Vec<&str> = s["applications"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| a["state"] == DOCKER_DOWN)
        .map(|a| text(&a["name"]))
        .collect();
    // The settings backup stops Samba while it copies Samba's settings, on purpose.
    let settings_backup = s["backups"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|j| j["id"] == "host" && j["status"] == "running");
    let with_drive = stopped_with_a_drive(s);
    for unit in s["startup"].as_array().into_iter().flatten() {
        // Schedules can be off on purpose (the backup cards show those); the
        // services everything else depends on must start with the computer.
        let name = text(&unit["unit"]);
        let core = !name.ends_with(".timer") || name == "nekoserver-dashboard-collect.timer";
        let docker_down = name == "docker.service" && !without_docker.is_empty();
        let docker_apps = docker_down.then(|| docker_down_advice(&without_docker, "start"));
        // Enabled is not the same as healthy: a failed service is reported either way
        // (a finished one-shot, such as a resume service, is "inactive", not failed).
        if with_drive.contains(&unit) {
            // Its drive's alert says so (drive_alerts).
        } else if unit["active"] == "failed" {
            out.add(
                format!("startup:{name}:failed"),
                if core { "critical" } else { "warning" },
                filled(
                    "{name} stopped with an error",
                    &[("name", &text(&unit["name"]))],
                ),
                docker_apps.as_deref().unwrap_or(failed_advice(name)),
            );
        } else if stays_running(name)
            && unit["active"] == "inactive"
            && !(settings_backup && crate::host_snapshot::SAMBA_UNITS.contains(&name))
        {
            // Not failed, yet not running: Docker waiting for a drive that never
            // appeared, or a service someone stopped.
            out.add(
                format!("startup:{name}:failed"),
                "critical",
                filled("{name} is not running", &[("name", &text(&unit["name"]))]),
                docker_apps.as_deref().unwrap_or("It is installed but not running. If a drive is not connected, connect it, then restart your server. Otherwise, the Help page shows how to start it."),
            );
        } else if docker_down {
            // Running, yet it has not answered for DOCKER_SILENT (apps_without_docker).
            out.add(
                format!("startup:{name}:silent"),
                "critical",
                "Docker is not responding".into(),
                &docker_down_advice(&without_docker, "restart"),
            );
        }
        if core && unit["enabled"] == false {
            out.add(
                format!("startup:{}", text(&unit["unit"])),
                "warning",
                filled("{name} won't start after a restart", &[("name", &text(&unit["name"]))]),
                "It is installed, but not set to start when your server starts. To fix this, run setup again: sudo bash install.sh",
            );
        }
    }
}
/// Each drive's alerts; true once a drive's alert named the apps that are `held`.
fn drive_alerts(out: &mut Alerts, s: &Value, held: &[&str]) -> bool {
    let mut named = false;
    let mut services: Vec<&str> = stopped_with_a_drive(s)
        .iter()
        .map(|unit| text(&unit["name"]))
        .collect();
    for d in s["storage"].as_array().into_iter().flatten() {
        let away = d["status"] != "mounted" && text(&d["id"]) != "os";
        let stopped = if away && !named && !held.is_empty() {
            named = true;
            held
        } else {
            &[]
        };
        // Said once, by the first drive that is away.
        let down = if away && d["status"] != UNANSWERED {
            std::mem::take(&mut services)
        } else {
            vec![]
        };
        drive_state_alert(out, d, (stopped, &down), &running_on(s, d));
        drive_health_alert(out, d);
    }
    named
}
/// The apps still running with files on the away drive `d` (its "apps"), by name: a drive
/// pulled while the server runs leaves the apps on it running on what it left behind.
fn running_on<'a>(s: &'a Value, d: &Value) -> Vec<&'a str> {
    let on_it = |id: &Value| d["apps"].as_array().is_some_and(|apps| apps.contains(id));
    s["applications"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| a["state"] == "running" && on_it(&a["id"]))
        .map(|a| text(&a["name"]))
        .collect()
}
/// Said of a drive that is connected but did not answer when asked how much space it has.
const NOT_ANSWERING: &str = "The drive is connected, but it didn't respond when NekoServer checked its free space. Files on it may be out of reach until it responds. Wait a minute. If this continues, check the drive's cable and power or, for a drive on a network storage box, that the box is on.";
const GONE_FOR_GOOD: &str = "If you no longer have this drive, first press Disconnect folder for each of its folders on the Media folders page. Then press Stop using this drive on the Drives page.";
/// A drive that is away, has errors, waits, turned read-only or is filling up.
/// `stopped`: the apps held while it is away, when its alert names them, and `services` that
/// are down with it; `running`: the apps with files there that still run, "" for none.
fn drive_state_alert(
    out: &mut Alerts,
    d: &Value,
    (stopped, services): (&[&str], &[&str]),
    running: &[&str],
) {
    let id = text(&d["id"]);
    let name = text(&d["name"]);
    let named: &crate::words::Named = &[
        ("name", &name),
        ("apps", &listed(running, How::And)),
        ("choice", &check_drive_choice()),
        ("services", &listed(services, How::And)),
    ];
    if d["status"] == UNANSWERED {
        // Connected, but its space check got no answer: never said as not connected.
        let mut detail = vec![NOT_ANSWERING.to_string()];
        if !running.is_empty() {
            detail.push(filled(
                "These apps may not reach their files until it responds: {apps}.",
                named,
            ));
        }
        out.add(
            format!("mount:{id}"),
            "critical",
            filled("{name} is not responding", named),
            &detail.join(" "),
        );
    } else if d["status"] != "mounted" {
        let mut detail = vec![unavailable_detail(text(&d["status"]), stopped)];
        if !running.is_empty() {
            detail.push(filled(
                "These apps can't reach their files until it is connected again, and restart once it is: {apps}.",
                named,
            ));
        }
        if !services.is_empty() {
            detail.push(filled(
                "These parts of your server are also stopped until then: {services}.",
                named,
            ));
        }
        // An Extra drive that is gone for good can be let go: the alert says how, or it
        // would stay for ever.
        if crate::drives::extra(id) && d["status"] != "wrong_drive" {
            detail.push(GONE_FOR_GOOD.to_string());
        }
        let title = if d["status"] == "wrong_drive" {
            "{name}: different drive detected"
        } else {
            "{name} is not connected"
        };
        out.add(
            format!("mount:{id}"),
            "critical",
            filled(title, named),
            &detail.join(" "),
        );
    } else if d["fs_errors"].as_u64().is_some_and(|n| n > 0) && id != "os" {
        out.add(
            format!("mount:{id}"),
            "critical",
            filled("{name} has file system errors", named),
            &filled(
                "Linux found errors while writing to it. A loose cable, a long break in the connection to the network storage box or a failing drive can cause this. Some changes may be missing, and the drive may have stopped taking new files. Check it in the recovery menu: run sudo bash install.sh --recover and choose {choice}. Checking changes nothing. Repairing is a separate choice there, and asks you first.",
                named,
            ),
        );
    } else if d["waiting"] == true {
        out.add(
            format!("mount:{id}"),
            "warning",
            filled("{name} is waiting for the network storage box", named),
            "The network storage box isn't responding, so the apps wait up to 10 minutes to read from and save to this drive. Check that the box is on and connected to the network.",
        );
    } else if d["read_only"] == true {
        let detail = if d["network"] == true {
            "Linux stopped writing to it after errors, so the apps can't save their changes. On a drive on a network storage box, this usually follows a break in the connection to the box. Don't restart the apps yet. Check the network storage box and the network. Then, in a terminal, run sudo bash install.sh --recover and choose {choice}."
        } else {
            "Linux stopped writing to it after errors, so the apps can't save their changes. Check its cable and health. Then, in a terminal, run sudo bash install.sh --recover and choose {choice}."
        };
        out.add(
            format!("mount:{id}"),
            "critical",
            filled("{name} stopped taking new files", named),
            &filled(detail, named),
        );
    } else if d["used_percent"].as_f64().unwrap_or(0.0) >= 90.0 {
        let full = d["used_percent"].as_f64().unwrap_or(0.0) >= 97.0;
        let title = if full {
            "{name} is almost full"
        } else {
            "{name} is filling up"
        };
        out.add(
            format!("space:{id}"),
            if full { "critical" } else { "warning" },
            filled(title, named),
            &drive_space_advice(id, full, d["photos"] == true),
        );
    }
}
/// A drive whose health (SMART) fails or warns.
fn drive_health_alert(out: &mut Alerts, d: &Value) {
    let id = text(&d["id"]);
    let name = text(&d["name"]);
    let state = text(&d["smart"]["status"]);
    if state == "fail" || state == "warning" {
        let failing = state == "fail";
        out.add(
            format!("smart:{id}"),
            if failing { "critical" } else { "warning" },
            filled(
                if failing {
                    "{name} is failing"
                } else {
                    "{name} may fail"
                },
                &[("name", &name)],
            ),
            &health_advice(id, smart_code(&d["smart"]), failing),
        );
    }
}
/// The connections to the network storage box.
fn nas_target_alerts(out: &mut Alerts, s: &Value) {
    for t in s["network_storage"]["targets"]
        .as_array()
        .into_iter()
        .flatten()
    {
        if t["state"] != "connected" {
            out.add(
                format!("nas:{}", text(&t["target"])),
                "critical",
                "The network storage box is not connected".into(),
                &filled(
                    "Your server has no working connection to {target} on the network storage box ({portal}), so the drives on it can't be read or written. Check that the box is on and connected to the network. The connection comes back automatically once it responds. If a drive then stops taking new files, follow that drive's alert.",
                    &[("target", &Technical(text(&t["target"]))), ("portal", &Technical(text(&s["network_storage"]["portal"])))],
                ),
            );
        }
    }
}
/// A drive array that lost a drive, rebuilds or has errors.
fn array_alert(out: &mut Alerts, a: &Value) {
    let id = text(&a["id"]);
    let names: Vec<&str> = a["holds_names"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect();
    let shown = if names.is_empty() {
        text(&a["name"]).to_string()
    } else {
        filled(
            "{array} ({holds})",
            &[
                ("array", &text(&a["name"])),
                ("holds", &listed(&names, How::And)),
            ],
        )
    };
    let worst_errors = a["members"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|m| m["errors"].as_u64())
        .max()
        .unwrap_or(0);
    match text(&a["status"]) {
        "degraded" => out.add(
            format!("array-lost:{id}"),
            "critical",
            filled("{array} has lost a drive", &[("array", &shown)]),
            text(&a["reason"]),
        ),
        "rebuilding" => {
            out.add(
                format!("array-lost:{id}"),
                "critical",
                filled("{array} has one copy fewer", &[("array", &shown)]),
                text(&a["reason"]),
            );
            let title = match a["progress"].as_f64() {
                Some(done) => filled(
                    "{array} is rebuilding ({done}% done)",
                    &[("array", &shown), ("done", &done)],
                ),
                None => filled("{array} is rebuilding", &[("array", &shown)]),
            };
            out.add(
                format!("array-rebuild:{id}"),
                "warning",
                title,
                "Keep your server on and every drive connected until it finishes. Server health → Drive space and health shows the progress.",
            );
        }
        "failing" => out.add(
            format!("array-errors:{id}"),
            "critical",
            filled("A drive in {array} is failing", &[("array", &shown)]),
            text(&a["reason"]),
        ),
        "warning"
            if a["mismatches"].as_u64().unwrap_or(0) > 0
                || worst_errors >= crate::array_health::ERRORS_ALERTED =>
        {
            out.add(
                format!("array-errors:{id}"),
                "warning",
                filled("{array} reports errors", &[("array", &shown)]),
                text(&a["reason"]),
            )
        }
        _ => {}
    }
}
/// Memory and CPU heat.
fn load_alerts(out: &mut Alerts, s: &Value) {
    let used = s["metrics"]["memory_percent"].as_f64().unwrap_or(0.0);
    if used >= 90.0 {
        out.add(
            "memory-pressure".into(),
            if used >= 97.0 { "critical" } else { "warning" },
            "Your server is low on memory".into(),
            "Almost all memory is in use, so apps may slow down or be stopped. The Processes page shows what uses the most. Restart that app on the Apps page, or restart your server. If this keeps happening, your server needs more memory or fewer apps.",
        );
    }
    if let Some(level) = cpu_heat(s) {
        out.add(
            "temperature".into(),
            level,
            "Your server's processor is too hot".into(),
            "Check that the fans are turning and the air vents aren't blocked or dusty. The Fans & lights page shows the fans. A long video conversion can also heat it up for a while.",
        );
    }
}
/// The apps held for a drive on the NAS; `named`: a drive's alert named them already.
fn nas_hold_alert(out: &mut Alerts, s: &Value, held: &[&str], named: bool) {
    if nas_held(s) {
        let mut detail =
            vec!["They are paused so nothing is saved to a drive that can't store it.".to_string()];
        if !named && !held.is_empty() {
            detail.push(filled(
                "Paused apps: {apps}.",
                &[("apps", &listed(held, How::And))],
            ));
        }
        detail.push(filled(
            "They start again automatically once every drive on the network storage box saves files again. Until then, you can't restart them by hand. If the drive was repaired and they stay paused, this command shows why: {command}",
            &[
                ("command", &Technical(format!("journalctl -u {}", common::shared("nas_watch", "service")))),
            ],
        ));
        out.add(
            "nas:hold".into(),
            "critical",
            "Your apps are paused: a drive on the network storage box stopped saving files".into(),
            &detail.join(" "),
        );
    }
}
/// An app that stopped, is unhealthy or does not answer.
fn app_alert(out: &mut Alerts, a: &Value) {
    if [
        "exited",
        "restarting",
        "dead",
        "missing",
        "ambiguous",
        "paused",
        "created",
    ]
    .contains(&text(&a["state"]))
        || a["health"] == "unhealthy"
        // Running but not answering its own page (no Docker health check to say
        // so): the dashboard shows it as not responding, the alert agrees.
        || (a["state"] == "running" && a["responding"] == false)
    {
        out.add(
            format!("app:{}", text(&a["id"])),
            if a["health"] == "unhealthy" || a["responding"] == false {
                "critical"
            } else {
                "warning"
            },
            filled(app_state_title(a), &[("name", &text(&a["name"]))]),
            "On the Apps page, choose Restart app from its menu (on a phone, tap ⋯ on the app first). If this keeps happening, the Help page shows what else to try.",
        );
    }
}
/// What an app's alert says happened to it, by what Docker and its check report.
fn app_state_title(a: &Value) -> &'static str {
    if a["health"] == "unhealthy" {
        return "{name} failed its health check";
    }
    match text(&a["state"]) {
        "exited" | "dead" => "{name} stopped",
        "restarting" => "{name} keeps restarting",
        "created" => "{name} didn't start",
        "paused" => "{name} is paused",
        "missing" => "{name} is not found in Docker",
        "ambiguous" => "{name}: status unknown",
        _ => "{name} is not responding",
    }
}
/// A job that failed, is overdue or did part of its work.
fn job_alert(out: &mut Alerts, s: &Value, j: &Value) {
    if ["fail", "stale", "partial"].contains(&text(&j["status"])) {
        let away = j["usb_away"] == true;
        // The backup cards are a copy kept elsewhere, besides the backups: nothing
        // they hold is lost when a run stops (a card taken out, a card full), so
        // their alert is a warning; a full card says which one to put in.
        let cards = j["id"] == "cards";
        let full = s["cards"]["set"]["full_card"].as_u64().filter(|_| cards);
        out.add(
            format!("backup:{}", text(&j["id"])),
            if j["status"] == "fail" && !away && !cards {
                "critical"
            } else {
                "warning"
            },
            if let Some(n) = full {
                crate::cards::job::full_words(n)
            } else {
                filled(job_state_title(j, away), &[("job", &text(&j["name"]))])
            },
            j["reason"]
                .as_str()
                .unwrap_or("Open the Backups page for details."),
        );
    }
}
/// The alert of an upgrade whose way back stopped, on the phone (notify.rs); the dashboard
/// shows it as the upgrade's own (WAY_BACK_ALERT).
pub(crate) const WAY_BACK_STOPPED: &str = "upgrade:stopped";
pub(crate) const WAY_BACK_ALERT: &str = "backup:upgrade";
/// The upgrade failed, the release before could not be put back, and NekoServer tries no
/// more: upgrade.py wrote "back_failed" into the upgrade's record (gave_up there).
pub(crate) fn way_back_stopped(s: &Value) -> bool {
    s["nekoserver_release"]["upgrade_progress"]["phase"] == "back_failed"
}
/// What failed, what still works (the apps that run now, by this reading), and the one
/// thing to do.
fn way_back_alert(out: &mut Alerts, s: &Value) {
    let upgrade = &s["nekoserver_release"]["upgrade_progress"];
    let previous = text(&upgrade["previous"]);
    let release = Path::new(previous)
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    let title = if release.is_empty() {
        "The NekoServer upgrade failed, and so did going back".to_string()
    } else {
        filled(
            "The NekoServer upgrade failed, and so did going back to {release}",
            &[("release", &Technical(&release))],
        )
    };
    let running: Vec<&str> = s["applications"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| a["state"] == "running")
        .map(|a| text(&a["name"]))
        .filter(|name| !name.is_empty())
        .collect();
    let apps = if running.is_empty() {
        "The Apps page shows how your apps are.".to_string()
    } else {
        filled(
            "Running now: {apps}.",
            &[("apps", &listed(&running, How::And))],
        )
    };
    let command = if previous.is_empty() {
        "sudo bash install.sh".to_string()
    } else {
        format!("sudo bash {previous}/install.sh")
    };
    out.add(
        WAY_BACK_ALERT.into(),
        "critical",
        title,
        &filled(
            "NekoServer has stopped trying. {apps} App updates and the monthly check are paused. To fix it, run this in a terminal on your server: {command}",
            &[("apps", &apps), ("command", &Technical(&command))],
        ),
    );
}
/// What a job's alert says happened: failed, overdue, done in part, or (the USB copy) its
/// drive not plugged in, or (an app update) undone.
fn job_state_title(j: &Value, away: bool) -> &'static str {
    if away {
        return "{job}: the USB backup drive was not connected";
    }
    if j["rolled_back"] == true {
        return "{job}: an update was undone, and the app runs as before";
    }
    match text(&j["status"]) {
        "fail" => "{job} failed",
        // It may have run today: only its next runs are missing.
        "stale" if schedule_off(&j["timer"]) => "{job}: its schedule is off",
        "stale" => "{job} is overdue",
        _ => "{job} finished only in part",
    }
}
/// The backup cards' reminder and the backup password.
fn key_alerts(out: &mut Alerts, s: &Value) {
    if let Some((id, title, detail)) = cards_reminder(s) {
        out.add(id.into(), "warning", title, &detail);
    }
    // The monthly schedule exists, but no backup password was chosen: each snapshot
    // holds the app password files unencrypted until one is.
    let monthly_installed = s["backups"].as_array().is_some_and(|jobs| {
        jobs.iter()
            .any(|j| j["id"] == "maintenance" && j["timer"]["installed"] == true)
    });
    if monthly_installed && s["backup_key"] == false {
        out.add(
            "backup-key".into(),
            "warning",
            "Monthly backups store the app passwords unencrypted".into(),
            "No backup password was chosen during setup, so each monthly snapshot on the media drive holds the app password files as plain text. On your server only root can read them, but anyone who takes the drive can too. To choose a password, run this in a terminal on your server, in the NekoServer folder: sudo python3 backup_secrets.py --setup. Snapshots made after that store them encrypted.",
        );
    }
}
/// Backup copies with damaged or missing files.
fn integrity_alerts(out: &mut Alerts, s: &Value) {
    if let Some(rows) = s["integrity"].as_array() {
        for c in rows {
            let count = |k: &str| c[k].as_u64().unwrap_or(0);
            let bad =
                count("damaged") + count("both_damaged") + count("disagree") + count("missing");
            if bad > 0 {
                out.add(
                    format!("integrity:{}", text(&c["id"])),
                    if count("both_damaged") + count("damaged") + count("missing") > 0 { "critical" } else { "warning" },
                    counted(
                        bad,
                        &Forms::new(
                            "{copy}: {count} file failed the file check or is missing",
                            "{copy}: {count} files failed the file check or are missing",
                        ),
                        &[("copy", &text(&c["name"]))],
                    ),
                    &filled(
                        "Fix them in the recovery menu, which lists the files. Run sudo bash install.sh --recover and choose \"{section}\", then \"{choice}\".",
                        &[
                            ("section", &common::shared("recovery_menu", "drive_section")),
                            ("choice", &common::shared("recovery_menu", "fix_copies")),
                        ],
                    ),
                );
            }
        }
    }
}
/// Major versions of the apps waiting to be installed.
fn update_alerts(out: &mut Alerts, s: &Value) {
    if let Some(rows) = s["updates"].as_array() {
        for u in rows {
            out.add(
                format!("major-update:{}", text(&u["app"])),
                "warning",
                filled(
                    "{app} {available} is available (you have {current})",
                    &[
                        ("app", &text(&u["name"])),
                        ("available", &Technical(text(&u["available"]))),
                        ("current", &Technical(text(&u["current"]))),
                    ],
                ),
                if u["chosen_on_updates_page"] == true {
                    "A new major version can change how the app works, so it is installed only when you choose it. Read what changed on the Updates page, then choose to install it at the next update night."
                } else {
                    "A major version is not installed automatically, because it can need extra steps. MONTHLY-MAINTENANCE.md explains them, under \"Major version updates\"."
                },
            );
        }
    }
}
/// The media checks.
fn media_alerts(out: &mut Alerts, s: &Value) {
    if s["media"]["status"] == "stale" {
        out.add(
            "media-stale".into(),
            "warning",
            "App health checks are out of date".into(),
            "They haven't run for a while, so the dashboard can't tell whether the apps work. Server health → Health checks shows why. If this continues, run setup again in the NekoServer folder, which also sets up the checks again: sudo bash install.sh",
        );
    }
    // Failed checks only of apps that are stopped on purpose (held: a drive away, Docker
    // down) are said by that one alert; "restart it on Your apps" can't help them.
    let held_ids: Vec<&str> = s["applications"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| a["held"] == true)
        .map(|a| text(&a["id"]))
        .collect();
    let failed: Vec<&str> = s["media"]["checks"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|c| c["status"] == "fail")
        .map(|c| text(&c["key"]))
        .collect();
    let only_held = !failed.is_empty() && failed.iter().all(|key| held_ids.contains(key));
    subtitle_alerts(out, s);
    if s["media"]["counts"]["fail"].as_u64().unwrap_or(0) > 0 && !only_held {
        out.add(
            "media-failure".into(),
            "warning",
            "An app failed its check".into(),
            "Server health → Health checks names the app. Open that app. If it doesn't work, choose Restart app from its menu on the Apps page (on a phone, tap ⋯ on it first).",
        );
    }
}
/// Bazarr cannot reach Sonarr, Radarr or both (the app check's link row, `unreached`):
/// one whole message for each case, chosen by the apps the row names, never by its words.
/// A subtitle not found is never an alert.
fn subtitle_alerts(out: &mut Alerts, s: &Value) {
    let Some(row) = s["media"]["checks"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|c| c["key"] == SUBTITLES_LINK && c["unreached"].is_array())
    else {
        return;
    };
    let apps: Vec<&str> = row["unreached"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect();
    let (title, detail) = match apps.as_slice() {
        ["sonarr"] => SUBTITLES_NO_SONARR,
        ["radarr"] => SUBTITLES_NO_RADARR,
        ["sonarr", "radarr"] => SUBTITLES_NO_BOTH,
        _ => return,
    };
    out.add(
        "subtitles:unreached".into(),
        "warning",
        title.into(),
        detail,
    );
}
const SUBTITLES_NO_SONARR: (&str, &str) = (
    "Bazarr can't reach Sonarr",
    "New subtitles for your shows aren't found until it can. On the Apps page, choose Restart app on Sonarr. If it keeps happening, run setup again in the NekoServer folder: sudo bash install.sh",
);
const SUBTITLES_NO_RADARR: (&str, &str) = (
    "Bazarr can't reach Radarr",
    "New subtitles for your films aren't found until it can. On the Apps page, choose Restart app on Radarr. If it keeps happening, run setup again in the NekoServer folder: sudo bash install.sh",
);
const SUBTITLES_NO_BOTH: (&str, &str) = (
    "Bazarr can't reach Sonarr and Radarr",
    "New subtitles for your films and shows aren't found until it can. On the Apps page, choose Restart app on Sonarr and on Radarr. If it keeps happening, run setup again in the NekoServer folder: sudo bash install.sh",
);
/// Downloads through a VPN is on but the VPN is not connected: gluetun's firewall lets
/// none of qBittorrent's traffic out (the kill switch), so downloads wait. Only while
/// qBittorrent runs or waits for its VPN (running, restarting, created): with its whole
/// project stopped or taken down (a monthly check's snapshot, an update, a switch whose
/// start Docker refused), the VPN is gone with it, and qBittorrent's own alert says so.
/// Backups kept from before a drive change (`old_backups`): told once, calmly, with what
/// ends it, so the room they take is never a surprise.
fn old_backup_alerts(out: &mut Alerts, s: &Value) {
    let held = &s["old_backups"];
    if held["count"].as_u64().unwrap_or(0) == 0 {
        return;
    }
    let by_menu = held["kinds"].as_object().is_none_or(restore_lets_go);
    out.add(
        "backups:old-kept".into(),
        "warning",
        "Your backups from before the drive change are still stored".into(),
        &filled(
            if by_menu {
                "{kept} When you no longer need them, press Delete old backups on the Backups page, or run this in the NekoServer folder: sudo python3 backup_origin.py --release. To restore from them first, use the recovery menu: sudo bash install.sh --recover. Its lists mark them as from before the drive change."
            } else {
                "{kept} When you no longer need them, press Delete old backups on the Backups page, or run this in the NekoServer folder: sudo python3 backup_origin.py --release. RECOVERY.md shows how to restore an Immich database copy, under \"Rebuild Immich from the USB drive\"."
            },
            &[("kept", &text(&held["words"]))],
        ),
    );
}
/// The alert of a backups' drive that no longer holds the backups made before.
pub(crate) const REPLACED_DRIVE: &str = "backups:not-on-drive";
/// The drive the backups are on was replaced, or lost them: told once, with what is not on
/// it, what is known to be held elsewhere, and what to do. It goes once each backup of
/// SAID_BY_THE_DRIVE has run on the drive. Nothing is called lost: the old drive may still
/// be there, and only what is not on this one is known.
fn replaced_drive_alert(out: &mut Alerts, s: &Value) {
    let rows = || s["backups"].as_array().into_iter().flatten();
    let missing: Vec<&Value> = rows()
        .filter(|j| j["earlier"].is_object() && j["id"] != backup_here::USB)
        .collect();
    if !missing
        .iter()
        .any(|j| SAID_BY_THE_DRIVE.contains(&text(&j["id"])))
    {
        return;
    }
    let on = s["backup_place"]["drive"].as_str().unwrap_or("media_hdd");
    let drive = s["storage"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|d| d["id"] == on);
    let replaced = missing.iter().any(|j| j["earlier"]["replaced"] == true);
    let names = listed(missing.iter().map(|j| text(&j["name"])), How::And);
    let named: &crate::words::Named = &[
        ("drive", &drive.map_or("Media drive", |d| text(&d["name"]))),
        ("backups", &names),
        ("command", &Technical("sudo bash install.sh --recover")),
    ];
    let mut detail = vec![if replaced {
        "The new drive holds no copy from these backups yet: {backups}. Films, photos and other files from the old drive are on it only if they were copied there."
    } else {
        "These backups completed before, but the drive holds no copy from them now: {backups}."
    }];
    if drive.is_some_and(|d| d["photos"] == true) {
        detail.push("Immich keeps its photos on this drive too. If Immich doesn't start, restore its photos first.");
    }
    let mut said: Vec<String> = detail.iter().map(|part| filled(part, named)).collect();
    said.extend(held_elsewhere(s));
    said.push(filled(
        "If you still have the old drive, keep it as it is. To bring files back, open the recovery menu on your server: {command}. New backups start by themselves at their next scheduled time.",
        named,
    ));
    out.add(
        REPLACED_DRIVE.into(),
        "critical",
        filled(
            if replaced {
                "{drive} was replaced, and the earlier backups are not on it"
            } else {
                "{drive} no longer holds the earlier backups"
            },
            named,
        ),
        &said.join(" "),
    );
}
/// The backups of this home known to be on another drive or server, a sentence each: the
/// weekly USB copy and each Family Nest, by their last completed one.
fn held_elsewhere(s: &Value) -> Vec<String> {
    let day = |at: f64| {
        chrono::DateTime::from_timestamp(at as i64, 0)
            .map(|t| {
                t.with_timezone(&chrono::Local)
                    .format("%Y-%m-%d")
                    .to_string()
            })
            .unwrap_or_default()
    };
    let rows = |list: &Value| list.as_array().cloned().unwrap_or_default();
    let usb = rows(&s["backups"])
        .into_iter()
        .filter(|j| j["id"] == backup_here::USB)
        .filter_map(|j| j["last_success"].as_f64())
        .map(|at| {
            filled(
                "The weekly USB copy from {day} is on the USB backup drive.",
                &[("day", &day(at))],
            )
        });
    let nests = rows(&s["nest"]["backups"]);
    let nests = nests.iter().filter_map(|nest| {
        let at = nest["last_success"].as_f64()?;
        let from = nest["from"].as_str().filter(|from| !from.is_empty());
        Some(match from {
            Some(from) => filled(
                "The family nest of {from} has this home's backup from {day}.",
                &[("from", &Given(from)), ("day", &day(at))],
            ),
            None => filled(
                "Family Nest has this home's backup from {day}.",
                &[("day", &day(at))],
            ),
        })
    });
    let found: Vec<String> = usb.chain(nests).collect();
    if found.is_empty() {
        return vec![
            "NekoServer knows of no completed weekly USB copy or Family Nest backup.".to_string(),
        ];
    }
    found
}
fn vpn_alerts(out: &mut Alerts, s: &Value) {
    let stopped = s["applications"].as_array().into_iter().flatten().any(|a| {
        a["id"] == "qbittorrent"
            && !["running", "restarting", "created"].contains(&text(&a["state"]))
    });
    if s["download_vpn"]["state"] == "down" && !stopped {
        out.add(
            VPN_DOWN.into(),
            "warning",
            "Downloads stopped: the download VPN is not connected".into(),
            "qBittorrent sends nothing while its VPN is down, so nothing is downloaded from your home address. The Downloads through a VPN card on the Apps page shows more. The VPN provider may be down, or the VPN file or its login may be out of date: if so, add a new file from your provider on that card. If the card says qBittorrent couldn't be set up, the VPN never started: fix what the card names, then switch the VPN off and on again. Free VPN plans often refuse downloads like these. To download without the VPN, switch it off on that card.",
        );
    }
    // Switched one way and set up the other once the change was done (download_vpn.rs
    // reading): switched on, qBittorrent is stopped or downloads from the home address.
    if s["download_vpn"]["not_applied"] == true {
        let on = s["download_vpn"]["wanted"] == true;
        out.add(
            VPN_NOT_APPLIED.into(),
            "warning",
            if on {
                "The download VPN is switched on, but not in use yet"
            } else {
                "The download VPN was switched off, but is still in use"
            }
            .into(),
            if on {
                "qBittorrent is not behind the VPN: it is stopped, or still downloads from your home address, or still uses the previous VPN file, or Prowlarr's searches don't use the VPN yet. The Downloads through a VPN card on the Apps page shows why the change didn't take effect, for example a backup or setup that ran too long. Once that is fixed, press Retry on that card."
            } else {
                "qBittorrent still runs behind the VPN, or Prowlarr still sends its searches through it. The Downloads through a VPN card on the Apps page shows why the change didn't take effect. Once that is fixed, press Retry on that card."
            },
        );
    }
}
/// The alert of a download VPN that is down (notify.rs gives it its phone label).
pub(crate) const VPN_DOWN: &str = "download-vpn:down";
/// The alert of a download VPN switch that did not take effect (notify.rs gives it its
/// phone label).
pub(crate) const VPN_NOT_APPLIED: &str = "download-vpn:not-applied";
/// Streaming in Jellyfin is set up but has no TMDB key (p2p_stream.py says so): what the
/// server does not have cannot be looked up, so it never plays. The Apps page's card takes
/// the key; this says so where problems are looked for, and to the phone.
fn streaming_key_alerts(out: &mut Alerts, s: &Value) {
    if s["streaming_key_needed"] == true {
        out.add(
            STREAMING_KEY_NEEDED.into(),
            "warning",
            "Streaming in Jellyfin needs a free TMDB key".into(),
            "Films and shows that your server doesn't have keep loading in Jellyfin and never play until it has the key. To get one, create a free account on themoviedb.org, open Settings, API, and copy the API Key. Paste it on the Apps page, in the card \"Streaming in Jellyfin needs a TMDB key\".",
        );
    }
}
/// What to do about a change that stopped half way.
const STOPPED_CHANGE: &str = "Open the Drives page and choose Retry. For a drive you have lost for good, choose Finish without that drive. Until then, app updates, the NekoServer upgrade and adding apps wait for it.";
/// STOPPED_CHANGE, after a sentence for each drive the change needs that is away (`stuck`,
/// as storage.rs gives it).
fn stopped_change_detail(stuck: &Value) -> String {
    let mut detail: Vec<String> = stuck["needs"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(needed_drive_away)
        .collect();
    detail.push(STOPPED_CHANGE.to_string());
    detail.join(" ")
}
/// Why a drive a stopped change needs can't be used now, None when it is there.
fn needed_drive_away(need: &Value) -> Option<String> {
    let said = match need["away"].as_str()? {
        crate::storage::AWAY_RESTART => {
            "{drive} is connected again, but your server can't use it until you restart it."
        }
        crate::storage::AWAY_OTHER => "A different drive is connected in place of {drive}.",
        _ => "{drive} is not connected.",
    };
    Some(filled(said, &[("drive", &text(&need["words"]))]))
}
/// A Drives page or Media folders change that did not end well in the last three days,
/// a Drives page change left unfinished, or an add whose card still shows it did not end
/// well: their pages may well be closed (they say so), so it is said where problems are
/// looked for, and to the phone.
fn change_alerts(out: &mut Alerts, s: &Value) {
    let now = s["generated_at"].as_f64().unwrap_or(0.0);
    let recent = |at: &Value| at.as_f64().is_some_and(|at| now - at < 3.0 * 86400.0);
    // Nobody has to act on a change at work, and Retry is refused meanwhile.
    let job = Some(&s["storage_job"])
        .filter(|job| job["working"] != true && !finishing_change(job))
        .unwrap_or(&Value::Null);
    let r = &job["result"];
    if job["unfinished"] == true {
        out.add(
            STORAGE_CHANGE.into(),
            "warning",
            "A change on the Drives page stopped half way".into(),
            &stopped_change_detail(&job["stuck"]),
        );
    } else if matches!(text(&r["state"]), "failed" | "problem" | "undone")
        && recent(&r["finished_at"])
    {
        out.add(
            STORAGE_CHANGE.into(),
            "warning",
            "A change on the Drives page did not go as planned".into(),
            &filled(
                "{said} Open the Drives page to see what to do.",
                &[("said", &text(&r["message"]))],
            ),
        );
    }
    let m = &s["media_change"];
    if matches!(text(&m["state"]), "failed" | "partial") && recent(&m["at"]) {
        out.add(
            MEDIA_CHANGE.into(),
            "warning",
            "A change on the Media folders page did not go as planned".into(),
            &filled(
                "{said} Open the Media folders page to see what to do.",
                &[("said", &text(&m["message"]))],
            ),
        );
    }
    // The card of the last add that did not end well (last_add), which a refused Try
    // again or a refused add of another part leaves as it was.
    let add = &s["add_apps"];
    let card = add["items"].as_array().into_iter().flatten().find(|i| {
        i["id"] == add["last"]
            && matches!(
                text(&i["state"]),
                "unfinished" | "needs_you" | REMOVE_UNFINISHED
            )
    });
    if let Some(card) = card {
        let title = text(&card["title"]);
        out.add(
            ADD_CHANGE.into(),
            "warning",
            filled(
                match text(&card["state"]) {
                    "needs_you" => "{title} was added and needs action from you",
                    REMOVE_UNFINISHED => "Couldn't finish removing {title}",
                    _ => "Couldn't finish adding {title}",
                },
                &[("title", &title)],
            ),
            &match card["reason"].as_str().unwrap_or("") {
                "" => "Open the Add apps page to see what to do.".to_string(),
                said => filled(
                    "{said} Open the Add apps page to see what to do.",
                    &[("said", &said)],
                ),
            },
        );
    }
}
/// Whether the server finishes a Drives page change that stopped half way by itself, after a
/// start: the change's result then says so (storage_jobs.py FINISHING; app.js
/// finishingChange is the page's same rule).
fn finishing_change(job: &Value) -> bool {
    job["unfinished"] == true
        && job["working"] != true
        && job["result"]["state"] == "working"
        && !text(&job["result"]["message"]).is_empty()
}
/// Said on the page while the server finishes a change by itself, as apps may be off for it.
/// It has no phone label (notify.rs): there is nothing to do.
fn finishing_alert(out: &mut Alerts, s: &Value) {
    if finishing_change(&s["storage_job"]) {
        out.add(
            STORAGE_FINISHING.into(),
            "warning",
            "A change on the Drives page is being finished now".into(),
            "The change stopped half way, and NekoServer is finishing or undoing it now. You do not need to do anything. If it has stopped any apps for this, it starts them again at the end. The Drives page then says how it went.",
        );
    }
}
/// The alert of a Drives page change the server is finishing by itself.
const STORAGE_FINISHING: &str = "drives:finishing";
/// The alerts of a Drives page and a Media folders change that did not end well (notify.rs
/// gives them their phone labels).
pub(crate) const STORAGE_CHANGE: &str = "drives:change";
pub(crate) const MEDIA_CHANGE: &str = "media-folders:change";
/// The alert of an add from the Add apps page that did not end well.
pub(crate) const ADD_CHANGE: &str = "add-apps:add";
/// The alert of streaming in Jellyfin without its TMDB key (notify.rs gives it its phone
/// label).
pub(crate) const STREAMING_KEY_NEEDED: &str = "jellyfin:streaming-key";
/// The phone alerts' last delivery check is overdue (over 3 minutes old, or dated ahead):
/// only while their timer runs. A timer switched off by choice ("wanted": false) is not
/// an overdue delivery check.
fn delivery_late(timer_active: bool, checked_at: Option<f64>, now: f64) -> bool {
    timer_active && checked_at.is_none_or(|t| t > now + 30.0 || now - t > 180.0)
}
fn notification_status(now: f64) -> Value {
    let saved = common::json(
        &common::unit_folder(Path::new("/run/nekoserver-notifications")).join("delivery.json"),
        64000,
    );
    let timer = timer_of("nekoserver-notifications");
    let mut status = if saved["format"] == "neko-delivery-v1"
        && ["pass", "fail", "unknown"].contains(&text(&saved["status"]))
    {
        text(&saved["status"])
    } else {
        "unknown"
    };
    if delivery_late(
        timer["installed"] == true && timer_on(&timer),
        saved["generated_at"].as_f64(),
        now,
    ) {
        status = "stale";
    }
    // Why the last alerts were not sent (notify.rs why_not_sent), when they were not.
    let reason = Some(text(&saved["reason"]))
        .filter(|r| status == "fail" && ["unreachable", "refused"].contains(r));
    json!({"status":status,"reason":reason,"timer":timer,"last_success":common::shown_time(&saved["last_success"],now),"last_attempt":num(&saved["last_attempt"],0.0,now+30.0),"pending":num(&saved["pending"],0.0,100.0)})
}
/// A laptop running on its battery (the charger unplugged, a power cut, or a charger too
/// weak for what the server does): when it runs out the PC goes off at once, in the middle
/// of a backup if it comes to that. `charger`: what Linux says of the power supplies
/// beside it, whether one is connected ("online"), or null when none says so.
/// Batteries of a mouse or a keyboard (scope "Device") don't count.
fn battery(root: &Path) -> Value {
    let mut found = json!({"discharging": false});
    let mut charger = None;
    for entry in fs::read_dir(root).into_iter().flatten().flatten().take(32) {
        let path = entry.path();
        let read = |name: &str| {
            fs::read_to_string(path.join(name))
                .map(|s| s.trim().to_string())
                .unwrap_or_default()
        };
        if read("scope") == "Device" {
            continue;
        }
        if read("type") != "Battery" {
            // 1, or 2 for one that sets its own voltage (USB-C).
            if let Ok(online) = read("online").parse::<u8>() {
                charger = Some(online > 0 || charger == Some(true));
            }
        } else if read("status") == "Discharging" {
            let percent = read("capacity")
                .parse::<f64>()
                .ok()
                .filter(|v| (0.0..=100.0).contains(v));
            found = json!({"discharging": true, "percent": percent});
        }
    }
    if found["discharging"] == true {
        found["charger"] = json!(charger);
    }
    found
}
/// Whether this PC still has the home-network address that the apps' home addresses and
/// the shared folders use ("lan_ip" under "gateway"). With a new router, or one that gave
/// the PC another address, both stop answering while every service still runs, so
/// nothing else on the page would say so.
fn home_network(cfg: &Value) -> Value {
    use crate::home_address::{failed_run, served};
    let address = text(&cfg["gateway"]["lan_ip"]);
    if address.is_empty() || address == "auto" {
        return json!({"status": "none"});
    }
    let (code, out) = probe(&["ip", "-j", "address", "show", "up"], 8);
    let rows = (code == 0)
        .then(|| serde_json::from_str::<Value>(&out).ok())
        .flatten();
    let status = home_network_status(cfg, rows.as_ref());
    not_followed(status, address, served(), failed_run())
        .unwrap_or_else(|| json!({"status": status, "address": chars(address, 40)}))
}
/// The reading while the server has a new address and the home gateway does not serve it:
/// setup for it did not work (`failed`: for which address, and when it is tried again), or
/// the gateway still serves another one (`served`) than the saved one. None otherwise.
fn not_followed(
    status: &str,
    saved: &str,
    served: Option<String>,
    failed: Option<(String, f64)>,
) -> Option<Value> {
    let served = served?;
    let new = match (status, &failed) {
        ("ok", _) => saved,
        // Setup failed before it saved the new address.
        ("moved", Some((address, _))) => address,
        _ => return None,
    };
    if served == new {
        return None;
    }
    let again = failed.as_ref().filter(|(address, _)| address == new);
    Some(
        json!({"status": NOT_FOLLOWED, "address": chars(new, 40), "retry_at": again.map(|(_, at)| *at)}),
    )
}
/// The home network's state while the home addresses do not work at the server's new address.
const NOT_FOLLOWED: &str = "not_followed";
/// The Tailscale side works: this server is signed in, and setup's last change of the apps'
/// Tailscale addresses went through (gateway_tools.py keeps the record).
fn tailnet_ready(login: &Value, record: &Value) -> bool {
    login["state"] == "Running" && record["status"] == "configured"
}
/// "ok", "moved" (the address is on none of the connections) or "unknown" (the
/// connections could not be listed, or the settings name no usable address).
fn home_network_status(cfg: &Value, rows: Option<&Value>) -> &'static str {
    match rows.map(|rows| crate::startup::lan(cfg, rows)) {
        Some(Ok(())) => "ok",
        Some(Err(e)) if e.is(ErrorKind::LanGone) => "moved",
        _ => "unknown",
    }
}
/// The drive the backups wait for, when one is missing.
fn away_drive(data_ok: bool, media_ok: bool) -> Option<&'static str> {
    if !data_ok {
        Some("apps drive")
    } else if !media_ok {
        Some("media drive")
    } else {
        None
    }
}
/// The backups', the outage monitor's and the phone alerts' states, worked out as the
/// dashboard shows them (the same functions), printed as one line of JSON. The acceptance
/// check asks this instead of judging them itself, so there is one copy of these rules.
pub fn job_states(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfg = common::json(&a.path("config")?, 2_000_000);
    let now = common::now();
    // A drive counts only when it passes the check every job makes (UUID, filesystem,
    // Btrfs subvolume, the NAS disk's WWN), and the two are two filesystems: no report is
    // read from a drive that is not the one setup chose.
    let checked = |key: &str, mount: &str| -> Result<Option<String>> {
        let path = common::mount_path(text(&cfg[mount]))?;
        Ok(crate::backup::checked_drive(&cfg, key, &path).ok())
    };
    let (data, media) = (
        checked("data_ssd", "data_mount")?,
        checked("media_hdd", "media_mount")?,
    );
    let apart = common::roles_share_one_filesystem(&cfg)
        || !matches!((&data, &media), (Some(a), Some(b)) if a == b);
    let ok = data.is_some() && apart;
    let media_ok = media.is_some() && apart;
    let backups = backups(&cfg, now, ok, away_drive(ok, media_ok));
    let saved = |report: &str| match ok {
        true => common::json(&Path::new(text(&cfg["data_mount"])).join(report), 2_000_000),
        false => empty(),
    };
    let (checklist, person) = (saved(CHECKLIST), saved(PERSON_TESTS));
    let rows = backups.as_array().map_or(&[][..], Vec::as_slice);
    // The finishing page's restore tests go by the same rule as the dashboard's.
    let untested = untested_here(rows, &|test| tested_at(&checklist, &person, test));
    let states = json!({
        "backups": backups,
        "untested_here": untested,
        "heartbeat": heartbeat(&cfg, now),
        "notifications": notification_status(now),
    });
    println!("{states}");
    Ok(())
}
/// The dashboard's graphs show the last two hours: older readings are dropped (seconds).
const HISTORY_SECONDS: f64 = 7200.0;
/// The most earlier readings kept: with the one just taken 120, two hours at one a minute.
const EARLIER_READINGS: usize = 119;
/// The earlier readings the graphs still show, oldest first; a value that can't be right
/// is null.
fn recent_history(earlier: &Value, now: f64) -> Vec<Value> {
    let mut history: Vec<Value> = earlier
        .as_array()
        .into_iter()
        .flatten()
        .rev()
        .take(EARLIER_READINGS)
        .filter(|v| {
            num(&v["at"], 0.0, now)
                .as_f64()
                .is_some_and(|at| now - at <= HISTORY_SECONDS)
        })
        .map(|v| {
            json!({
                "at": v["at"],
                "cpu": num(&v["cpu"], 0.0, 100.0),
                "memory": num(&v["memory"], 0.0, 100.0),
                "temperature": num(&v["temperature"], -10.0, 150.0),
            })
        })
        .collect();
    history.reverse();
    history
}
pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfg = common::json(&a.path("config")?, 2_000_000);
    let public = common::safe(Path::new(
        &a.value("output", "/run/nekoserver-dashboard/status.json"),
    ))?;
    let internal = common::safe(&a.path("state")?)?;
    // Checked without a look at the folders themselves: a drive on a NAS that stopped
    // answering holds every look at its folder, which would stop the whole page. Each
    // drive's own reading below has a time limit.
    for key in ["data_mount", "media_mount", "external_backup_mount"] {
        common::unlooked_mount_path(text(&cfg[key]))?;
    }
    if internal != Path::new(text(&cfg["data_mount"])).join("dashboard-state") {
        return Err(Error::new("NekoServer saves the server's status only on the apps drive, and the folder given is not on it"));
    }
    let parent = public
        .parent()
        .ok_or_else(|| Error::new("Missing output parent"))?;
    let _lock = common::lock(&parent.join("collector.lock"))?;
    let now = common::now();
    let data = Path::new(text(&cfg["data_mount"]));
    let ssd = || {
        let drive = &cfg["storage"]["data_ssd"];
        app_drive(
            &cfg,
            "data_ssd",
            data,
            Some(text(&drive["uuid"])),
            text(&drive["fstype"]),
        )
    };
    let previous = if ssd()["status"] == "mounted" {
        common::json(&internal.join("collector.json"), 2_000_000)
    } else {
        empty()
    };
    let mut cache = smart_kept(&previous["smart"], SMART_KEPT);
    let (disks, mounted, ok, media_ok) = storage(&cfg, &mut cache, now)?;
    // A report on the app SSD, read only when the SSD is there (empty when not).
    let ssd_report = |rel: &str, limit| {
        if ok {
            common::json(&data.join(rel), limit)
        } else {
            empty()
        }
    };
    let arrays = arrays_section(
        &mounted,
        &mut cache,
        now,
        cfg["dashboard"]["smart_interval_seconds"]
            .as_f64()
            .unwrap_or(1800.0),
    );
    let (host, cpu) = metrics(&previous["cpu"]);
    let mut history = recent_history(&previous["history"], now);
    history.push(json!({"at":now,"cpu":host["cpu_percent"],"memory":host["memory_percent"],"temperature":host["temperature"]}));
    let report = media_report(&cfg, now, ok);
    let away = away_drive(ok, media_ok);
    let (apps, containers, services) = applications(&cfg, report.as_ref(), ok.then_some(data));
    let silent = apps
        .as_array()
        .into_iter()
        .flatten()
        .any(|a| a["state"] == "unknown");
    let silent_since = docker_silent_since(silent, &previous, &cpu, now);
    let checklist = ssd_report(CHECKLIST, 2_000_000);
    let person = ssd_report(PERSON_TESTS, 200_000);
    let backups = backups(&cfg, now, ok, away);
    let mut result = json!({"format":"neko-dashboard-v1","version":VERSION,"generated_at":now,"metrics":host,"history":history,"storage":disks,"applications":apps,"backups":backups,"old_backups":old_backups(&cfg,ok,media_ok),"media":media(report.as_ref()),"recovery":recovery(&cfg,ok,media_ok),"heartbeat":heartbeat(&cfg,now),"acceptance":acceptance(&checklist,&cfg,now)});
    result["restore_said"] = restore_said(&checklist, &person);
    let rows = result["backups"].as_array().map_or(&[][..], Vec::as_slice);
    for test in untested_here(rows, &|test| tested_at(&checklist, &person, test)) {
        if result["restore_said"][test] == "seen" {
            result["restore_said"][test] = Value::Null;
        }
    }
    result["docker_silent_since"] = json!(silent_since);
    result["notifications"] = notification_status(now);
    result["name_lookup"] = name_lookup::reading(now);
    result["setup"] = setup_unfinished(&ssd_report("reports/setup-unfinished.json", 200_000));
    result["containers"] = containers;
    result["container_services"] = services;
    result["gpu_telemetry"] = gpu_telemetry();
    result["startup"] = startup();
    // How often readings are taken, and when they count as late: decided here once and
    // written into the readings, so the page, the acceptance check and the phone alerts
    // read the same answer.
    let interval = cfg["dashboard"]["interval_seconds"]
        .as_u64()
        .filter(|s| (30..=300).contains(s))
        .unwrap_or(60);
    result["collect_interval"] = json!(interval);
    result["late_after"] = json!(late_after(interval));
    result["updates"] = updates(&cfg, ok);
    // The system's own updates waiting, as the daily system check found them.
    result["system_updates"] = if ok {
        system_updates(&data.join(crate::updates::FOLDER).join("system.json"))
    } else {
        json!({})
    };
    let os_release = fs::read_to_string("/etc/os-release").unwrap_or_default();
    if let Value::Object(installs) = system_installs(&cfg, &os_release) {
        for (key, value) in installs {
            result["system_updates"][key.as_str()] = value;
        }
    }
    // NekoServer's own release: this one, the newest offered, an upgrade at work.
    result["nekoserver_release"] = if ok {
        let mut shown = crate::updates::release_for_dashboard(data);
        shown["upgrading"] = json!(Path::new(*crate::maintenance::UPGRADE_JOURNAL).exists());
        // How far it is, for the bar on the NekoServer tab (1.2.8).
        shown["upgrade_progress"] = upgrade_progress(
            Path::new(*crate::maintenance::UPGRADE_JOURNAL),
            Path::new(common::shared_text("upgrade_progress")),
        );
        // The update night upgrades to it by itself once it has waited this long.
        shown["auto_upgrade"] = json!(crate::updates::auto_upgrade(&cfg));
        shown["settle_days"] = json!(crate::updates::settle_days(&cfg));
        let offered = shown["available"]["tag"].as_str().map(str::to_string);
        shown["put_back"] = json!(offered.is_some_and(|tag| crate::updates::put_back(data, &tag)));
        shown
    } else {
        json!({})
    };
    // New app versions waiting to be installed, and when each installs by itself.
    result["waiting_updates"] = if ok {
        let settle = crate::updates::settle_days(&cfg);
        let chosen = crate::maintenance::immich_upgrade::choices(&cfg, data, now);
        let mut shown = crate::updates::for_dashboard(data, settle, now, &chosen);
        shown["immich_upgrade"] = crate::maintenance::immich_upgrade::for_dashboard(data);
        without_removed(&mut shown, &cfg);
        if media_ok {
            let media = Path::new(text(&cfg["media_mount"]));
            for app in shown["apps"].as_array_mut().into_iter().flatten() {
                app["history"] = crate::maintenance::app_history(media, text(&app["app"]));
            }
        }
        shown
    } else {
        json!({"apps": []})
    };
    let held = held_majors(&result["waiting_updates"]);
    if let Some(rows) = result["updates"].as_array_mut() {
        rows.extend(held);
    }
    // New recommended download sources an update found Prowlarr lacking, waiting for
    // "Add them" or "No thanks" (media-connect.py writes the list).
    result["recommended_sources"] =
        recommended_sources(&ssd_report("reports/recommended-sources.json", 64000));
    // Streaming in Jellyfin has no TMDB key yet (p2p_stream.py writes it): the Apps page
    // asks for it, and says why the key pasted last was not taken.
    let (needed, why) = streaming_key(&ssd_report("reports/streaming-needs-key.json", 8000));
    result["streaming_key_needed"] = json!(needed);
    result["streaming_key_why"] = json!(why);
    // Downloads through a VPN: whether it is on and up, and the address it shows outside
    // (the Apps page's card; Needs attention when it is on but down).
    if let Some(vpn) = crate::download_vpn::reading(&cfg, ok.then_some(data)) {
        result["download_vpn"] = vpn;
    }
    result["tv"] = tv(&cfg, ok.then_some(data));
    // The Add apps page: each part of setup's first page, whether it is here, and the add
    // at work or the last one.
    result["add_apps"] = add_apps(&cfg, ok.then_some(data), &add_running);
    result["assistant"] = assistant(&cfg, ok.then_some(data));
    // The apps the Tailscale gateway really publishes (its own report): only those get an
    // "Open" link on a phone; the others' addresses lead nowhere.
    result["remote_apps"] = if ok {
        remote_apps(&data.join("reports/gateway-tailnet.json"))
    } else {
        json!([])
    };
    result["integrity"] = integrity(data, ok, away, &cfg);
    if let Some(cards) = crate::cards::status::reading(&cfg, data, ok) {
        result["cards"] = cards; // backup cards switched on
    }
    if cfg["nest"]["enabled"] == true {
        result["nest"] = json!({"enabled": true}); // Family Nest switched on
                                                   // The slots kept here whose backups have stopped, for Needs attention and the phone.
        let settings = common::json(Path::new(crate::nest::fact("settings")), 64_000);
        if let Ok(place) = crate::nest::Place::from_settings(&settings) {
            if place.host_enabled() {
                result["nest"]["late"] = json!(crate::nest::host::late_slots(&place, now as u64));
                result["nest"]["slots"] = json!(crate::nest::host::slot_readings(&place));
                // The nest's and the library's own Tailscale machines: their sign-in runs
                // out like the server's, and family members then reach neither.
                result["nest"]["machines"] =
                    json!([crate::nest::machine::NEST, crate::nest::machine::LIBRARY]
                        .iter()
                        .filter_map(|m| {
                            let said = m.tailscale(&["status", "--json"], 10)?;
                            let login = login_state(
                                &serde_json::from_str(&said).unwrap_or(Value::Null),
                                now,
                            );
                            Some(json!({"suffix": m.suffix, "what": m.what, "login": login}))
                        })
                        .collect::<Vec<_>>());
            }
            if place.client_enabled() {
                // This home's backups to each nest, so Needs attention and the phone say when
                // they failed or stopped, not only the Family Nest page.
                result["nest"]["backups"] = nest_backups(&place);
                // "Restore tried" counts a restore from each paired nest as a test of its
                // own, so it never says yes while a nest was never restored from.
                let said = nest_restore_said(
                    result["nest"]["backups"]
                        .as_array()
                        .map_or(&[][..], Vec::as_slice),
                );
                result["restore_said"]["nest_restore"] = said;
            }
        }
    }
    result["backup_key"] = json!(backup_key_ready());
    result["backup_place"] = backup_place(&cfg);
    let (localtime, etc_timezone) = (Path::new("/etc/localtime"), Path::new("/etc/timezone"));
    if let Some((zone, now)) = zone_moved(&cfg, localtime, etc_timezone) {
        result["time_zone"] = json!({"schedules": zone, "this_pc": now});
    }
    result["shared_folders"] = shared_folders(data, ok);
    result["tailscale"] = tailscale_login(&cfg, now);
    result["home_network"] = home_network(&cfg);
    result["home_network"]["tailnet_ready"] = json!(tailnet_ready(
        &result["tailscale"],
        &ssd_report("gateway/tailnet-owned.json", 200_000)
    ));
    result["battery"] = battery(Path::new("/sys/class/power_supply"));
    result["network_storage"] = network_storage(&cfg, Path::new("/sys/class/iscsi_session"));
    result["arrays"] = arrays;
    // The Drives page: every disk and what it is to NekoServer.
    result["disks"] = json!(crate::drives::disks(&cfg));
    // Where each kind of data is, and the Drives page's job (storage.rs).
    let storage = crate::storage::Storage::default();
    result["data_kinds"] = json!(crate::storage::data_kinds(&cfg, &storage.look()));
    result["storage_job"] = storage.job_with(&cfg);
    // The Media folders page's last change (media_locations.py).
    let media = crate::media_folders::Folders::default().last_change();
    result["media_change"] =
        json!({"state": media["state"], "message": media["message"], "at": media["at"]});
    result["switch_off"] = Pause::now().value().clone();
    mark_held(&mut result);
    result["alerts"] = alerts(&result);
    // The readings are published even when the SSD can't keep the collector's own state
    // (unplugged since the readings began, or remounted read-only after errors): a
    // failed private write must never freeze the page on an older, healthier reading.
    let mut kept = Ok(());
    if ok && ssd()["status"] == "mounted" {
        kept = save_state(
            &internal,
            &json!({"cpu":cpu,"history":result["history"],"smart":cache,"docker_silent_since":silent_since}),
        );
        if let Err(e) = &kept {
            unwritable(&mut result, &e.to_string());
        }
    }
    let mut b = serde_json::to_vec(&result)?;
    b.push(b'\n');
    common::atomic(&public, &b, 0o644)?;
    kept
}
fn save_state(internal: &Path, state: &Value) -> Result<()> {
    fs::create_dir_all(internal)?;
    fs::set_permissions(internal, fs::Permissions::from_mode(0o700))?;
    common::atomic_json(&internal.join("collector.json"), state)
}
/// The app SSD's own alerts that already say why it can't be written: turned read-only
/// (mount:), full (space:), failing (smart:).
const SSD_CAUSES: [&str; 3] = ["mount:data_ssd", "space:data_ssd", "smart:data_ssd"];
/// The app SSD is mounted but can't be written: raised as its drive alert, unless the
/// drive already has an urgent one of SSD_CAUSES, which names the cause and how to fix
/// it better than the failed write does.
fn unwritable(result: &mut Value, why: &str) {
    let alert = json!({"id":"mount:data_ssd","level":"critical","title":"Nothing can be saved on the apps drive",
        "detail":filled("The dashboard couldn't save its readings on it, so the apps may not be able to save anything there either. It may be full or failing. Check its free space and health, then restart your server. What Linux said: {said}", &[("said", &chars(why, 160))])});
    if let Some(list) = result["alerts"].as_array_mut() {
        let urgent_already = list
            .iter()
            .any(|a| SSD_CAUSES.contains(&text(&a["id"])) && a["level"] == "critical");
        if urgent_already {
            return;
        }
        list.retain(|a| a["id"] != "mount:data_ssd");
        list.insert(0, alert);
    }
}

/// How far an upgrade at work is, for the bar on the Updates page's NekoServer tab: the
/// stage upgrade.py's record is at, its release, the folder of the release it puts back
/// when it fails, and while the runtime is got ready, what
/// runtime/build.py (or the download of the release's own build) last said: the crates
/// compiled of those to compile. Null when no upgrade is at work. What the runtime said
/// before this upgrade started (an earlier build) is left out.
fn upgrade_progress(journal: &Path, progress: &Path) -> Value {
    let saved = common::json(journal, 64_000);
    let Some(phase) = saved["phase"].as_str() else {
        return Value::Null;
    };
    let started = saved["started_at"].as_f64().unwrap_or(f64::MAX);
    let runtime = common::json(progress, 4_000);
    let fresh = runtime["at"].as_f64().is_some_and(|at| at >= started);
    json!({
        "phase": phase,
        "to": saved["to"],
        "previous": saved["previous"],
        // How often putting the previous release back was tried, the try at work included.
        "tries": saved["attempts"].as_array().map_or(0, Vec::len),
        "runtime": if fresh { json!({
            "state": runtime["runtime"],
            "source": runtime["source"],
            "crates_done": runtime["crates_done"],
            "crates_total": runtime["crates_total"],
        }) } else { Value::Null },
    })
}
/// The list of app versions without the apps that were removed: the daily check takes them
/// off its own list only when it looks next. A part beside the apps (no app of the shared
/// list) stays.
fn without_removed(shown: &mut Value, cfg: &Value) {
    let here = crate::apps::installed(cfg);
    let Some(rows) = shown["apps"].as_array_mut() else {
        return;
    };
    rows.retain(|row| {
        let is_app = common::SHARED["apps"]
            .as_array()
            .is_some_and(|apps| apps.iter().any(|app| app["id"] == row["app"]));
        !is_app || here.iter().any(|app| row["app"] == *app)
    });
}
/// The Add apps page: the list setup wrote into the collector's settings (add_apps.py
/// catalogue), each part with its state now, from its setup step's record (an app is here
/// once setup wrote its Compose file and its step did not fail since) and from how the last
/// add of it ended; and the add at work or the last one. Not said while the SSD is missing.
///
/// What an add did is told by one rule: its own setup run lasts from its start to its end,
/// which is its `finished_at`, none yet while its service is at work, and for an add a
/// restart or power cut stopped, a minute past the last line its setup wrote in the add's
/// log (a power cut loses the log's last seconds; setup syncs its state file, not its log).
/// The steps that run left failing are booked to the add (`failed_by`, add_apps.py reads it
/// the same) only while no setup has run since that end; after one (at the server, a Drives
/// job, the update night) a failure is no one's, and every card that shares the step shows
/// it. A cut-off add stays "stopped part-way" while a step of its plan that its own run
/// started is still running or was stopped (step_cut_off).
fn add_apps(cfg: &Value, data: Option<&Path>, active: &dyn Fn(&str) -> bool) -> Value {
    let Some(data) = data else {
        return Value::Null;
    };
    let state_file = data.join("installer/state/state.json");
    let states = common::json(&state_file, 2_000_000);
    let setup_ran = modified_at(&state_file);
    let mut report = common::json(
        &data.join(text(&common::SHARED["add_apps"]["report"])),
        200_000,
    );
    // Where the add's own setup run ends (see above).
    let ran_until = modified_at(&data.join(text(&common::SHARED["add_apps"]["log"])))
        .map_or(f64::INFINITY, |at| at + 60.0);
    let finished = match report["finished_at"].as_f64() {
        Some(at) => at,
        None if add_at_work(&report, active) => f64::INFINITY,
        None => ran_until,
    };
    let setup_since = setup_ran.is_some_and(|ran| ran > finished);
    let failed_by = if setup_since {
        Value::Null
    } else {
        report["failed_by"].take()
    };
    let last = last_add(report, setup_ran, ran_until, &states, active);
    let items = cfg["add_apps"]["items"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|item| {
            let mut shown = item.clone();
            if not_here_now(item, &packages_installed).is_none() {
                shown["not_here"] = Value::Null;
            }
            // Setup's answer for the download VPN is older than the dashboard's switch,
            // which the Apps page's card turns on and off: the switch counts.
            if item["id"] == "download_vpn" {
                if let Some(on) = crate::download_vpn::wanted(data) {
                    shown["on"] = json!(on);
                }
            }
            // Only what the control service adds is "add" (shared.json add_apps.items):
            // anything else shows its own way, never an Add or Try again button.
            let listed = common::SHARED["add_apps"]["items"]
                .as_array()
                .is_some_and(|ids| ids.contains(&item["id"]));
            if item["way"] == "add" && !listed {
                shown["way"] = json!("terminal");
            }
            let (state, reason) = add_state(&shown, &states, data, last.as_ref(), &failed_by);
            shown["state"] = json!(state);
            shown["reason"] = json!(reason);
            // An app that was set up and is switched off: its settings and files are still
            // here (remove_apps.py), and an Add finds them.
            shown["kept"] = json!(item["on"] != true && kept_here(item, data));
            shown
        })
        .collect::<Vec<_>>();
    let mut job = add_job(data, setup_ran, ran_until, &states, active);
    // The box tells how the add ended only while its card still shows that end. A setup run
    // since then (at the server, the update night) decides the card: an add that ended well
    // or was refused has no box after it, and a failed one none once that run put it right
    // (last_add finds none of its steps open).
    let ended_shown = match job["status"].as_str() {
        Some("pass" | "refused") => !setup_since,
        Some("fail" | "needs_you") => last.is_some(),
        _ => true,
    };
    if !ended_shown {
        job = Value::Null;
    }
    json!({"items": items, "remove": cfg["add_apps"]["remove"], "last": last.map(|(id, ..)| id),
        "job": job})
}
/// Why this PC can't have a part of the Add apps list (`not_here`, written when setup runs), or
/// None. When the reason is only that packages are missing (`missing_packages`, add_apps.py
/// NotHere), it is over once `installed` finds them all: the person installed them since.
pub(crate) fn not_here_now<'a>(
    item: &'a Value,
    installed: &dyn Fn(&[&str]) -> bool,
) -> Option<&'a str> {
    let why = item["not_here"].as_str()?;
    let missing = item["missing_packages"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect::<Vec<_>>();
    (missing.is_empty() || !installed(&missing)).then_some(why)
}
/// Whether every one of these packages is installed. Only Arch's packages are asked for (add_apps.py
/// tv_not_here): elsewhere an add installs what is missing itself.
pub(crate) fn packages_installed(names: &[&str]) -> bool {
    let mut question = vec!["pacman", "-Q"];
    question.extend(names);
    probe(&question, 30).0 == 0
}
/// The most characters of the reason a part can't be on this PC: on Arch it says how to get the
/// packages that are missing, step by step (add_apps.py tv_not_here).
const LONGEST_NOT_HERE: usize = 1000;
/// Whether an app of the part was set up here once: its Compose file is on the apps drive.
fn kept_here(item: &Value, data: &Path) -> bool {
    item["apps"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|app| set_up(data, text(app)))
}
/// The state of a part whose removal did not end well (last_add).
const REMOVE_UNFINISHED: &str = "remove_unfinished";
/// One part's state: "installed", "needs_you" (set up, with something left that only a
/// person can do: `reason`), "unfinished" (switched on, its setup did not finish),
/// "remove_unfinished" (its removal did not finish),
/// "not_here" (this PC can't have it), "needs_first" (what it needs is off), or how it is
/// added: "addable", "terminal" (setup asks something at the server) or "card" (another
/// card of the dashboard takes what it needs). `last`: how the last add ended, when that
/// was not well (last_add); for its item, that is the state. `failed_by`: the items whose
/// adds left each step failing (add_apps.py keeps them from add to add while it fails).
fn add_state(
    item: &Value,
    states: &Value,
    data: &Path,
    last: Option<&LastAdd>,
    failed_by: &Value,
) -> (&'static str, Option<String>) {
    if let Some(why) = item["not_here"].as_str() {
        return ("not_here", Some(chars(why, LONGEST_NOT_HERE)));
    }
    if let Some((_, state, reason)) = last.filter(|(id, ..)| item["id"] == id.as_str()) {
        return (state, reason.clone());
    }
    // An add of another item left this item's step failing (Movies and Music's "Also find
    // and download" are all the media step): that failure is the other item's.
    let others_failure = failed_by[text(&item["step"])]
        .as_array()
        .is_some_and(|who| !who.contains(&item["id"]));
    let record = &states[text(&item["step"])];
    let status = text(&record["status"]);
    let reason = record["reason"].as_str().map(|r| chars(r, 400));
    if status == "unavailable" {
        return ("not_here", reason);
    }
    if item["on"] == true {
        let apps = item["apps"].as_array().map(Vec::as_slice).unwrap_or(&[]);
        // An app's Compose file is written before Docker starts it, so a step that failed
        // after that, was cut off (still "running"), or never ran, waiting on one that
        // failed, leaves the app not finished.
        let here = if apps.is_empty() {
            matches!(status, "success" | "needs_setup")
        } else {
            (others_failure || !matches!(status, "failed" | "blocked" | "running"))
                && apps.iter().all(|app| set_up(data, text(app)))
        };
        return match (here, status) {
            // What is left for later (the TV's tests) is for the person, not for Try again.
            (true, "needs_setup") if record["later"] != true => ("needs_you", reason),
            (true, _) => ("installed", None),
            (false, _) => ("unfinished", reason),
        };
    }
    if let Some(needs) = item["needs"].as_str() {
        return ("needs_first", Some(chars(needs, 200)));
    }
    match text(&item["way"]) {
        "add" => ("addable", None),
        "card" => ("card", None),
        _ => ("terminal", None),
    }
}
type LastAdd = (String, &'static str, Option<String>);
/// How the last add ended (its `report`), when it did not end well: (its item, the state
/// its card shows, the first thing it said). A failed add shows "unfinished" and one that waits for you
/// "needs_you", whatever the files say (an app's Compose file is there before Docker starts
/// it). It holds until a later add replaces the report, or setup runs again (its state file,
/// `setup_ran`, is newer than the add's end) and leaves every one of the item's own steps
/// (the report's "steps") done. A refused add leaves the
/// card to the add before it (add_apps.py keeps that one as "earlier"). An add a restart cut
/// off shows "unfinished" while a step of it is cut off in `states` (step_cut_off): its own
/// step may be done while its address, backup or tile is not.
/// Whether two of setup's step records (state.json) failed or wait for the same reason:
/// by their `reason_id` when both have one (setup saves it beside the words), else by
/// the words, as a record an older setup wrote holds only those.
fn same_reason(now: &Value, then: &Value) -> bool {
    match (now["reason_id"].as_str(), then["reason_id"].as_str()) {
        (Some(id), Some(was)) => id == was,
        _ => now["reason"] == then["reason"],
    }
}
fn last_add(
    mut report: Value,
    setup_ran: Option<f64>,
    ran_until: f64,
    states: &Value,
    active: &dyn Fn(&str) -> bool,
) -> Option<LastAdd> {
    let facts = &common::SHARED["add_apps"];
    if report["status"] == "refused" {
        report = report["earlier"].take();
    }
    if report["format"] != facts["format"] {
        return None;
    }
    let removing = report["action"] == "remove";
    let cut_off = report["status"] == "running"
        && !add_at_work(&report, active)
        && step_cut_off(&report, states, ran_until);
    let mut state = match text(&report["status"]) {
        "fail" => "unfinished",
        "needs_you" => "needs_you",
        _ if cut_off => "unfinished",
        _ => return None,
    };
    let mut said = report["said"]
        .as_array()
        .and_then(|s| s.first())
        .and_then(Value::as_str);
    if !cut_off && setup_ran.is_some_and(|ran| ran > report["finished_at"].as_f64().unwrap_or(0.0))
    {
        // Setup ran again since: the card keeps its state while one of the item's own
        // steps still waits, failed or was cut off, and says that step's reason. A step
        // that waits as it did before the add (another app's login, say) is not the add's:
        // the report's "before" holds only the steps the add forgives (add_apps.py).
        let before = &report["before"];
        let open = report["steps"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|step| (&states[text(step)], &before[text(step)]))
            .filter(|(now, then)| now["status"] != then["status"] || !same_reason(now, then))
            .map(|(now, _)| now)
            .find(|r| {
                matches!(
                    text(&r["status"]),
                    "needs_setup" | "failed" | "blocked" | "running"
                ) && r["later"] != true
                    // A step that waits for the person holds no removal up.
                    && !(removing && r["status"] == "needs_setup")
            })?;
        state = if open["status"] == "needs_setup" {
            "needs_you"
        } else {
            "unfinished"
        };
        said = open["reason"].as_str();
    }
    if removing {
        state = REMOVE_UNFINISHED;
    }
    Some((
        text(&report["item"]).to_string(),
        state,
        said.map(|s| chars(s, 400)),
    ))
}
/// Whether setup was cut off in a step of the add's plan: one still left "running" in
/// `states` (a power cut), or one stopped since the add began (a restart or shutdown stops
/// setup as Ctrl+C does: the step is recorded "failed" and keeps its start). A step started
/// after `ran_until`, where the add's setup run ends (add_apps says how), is a later run's.
fn step_cut_off(report: &Value, states: &Value, ran_until: f64) -> bool {
    let began = report["started_at"].as_f64().unwrap_or(f64::MAX);
    report["plan"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|row| &states[text(&row[0])])
        .filter(|r| !started_since(r, ran_until))
        .any(|r| r["status"] == "running" || (r["status"] == "failed" && started_since(r, began)))
}
/// Whether the step of `record` was started at `began` or later.
fn started_since(record: &Value, began: f64) -> bool {
    chrono::DateTime::parse_from_rfc3339(text(&record["started_at"]))
        .is_ok_and(|t| t.timestamp_millis() as f64 / 1000.0 >= began)
}
/// The add at work, or the last one, from its report (add_apps.py): what is added and how
/// it ended, what to do next, and while it runs the step setup is on (of the steps it
/// runs) with the last lines setup said. `active`: whether its service is still at work;
/// an add a restart cut off left its report saying "running", and is "stopped". Once
/// setup has run since (`setup_ran`) and left none of its steps cut off, that stop is
/// over and no add is shown.
fn add_job(
    data: &Path,
    setup_ran: Option<f64>,
    ran_until: f64,
    states: &Value,
    active: &dyn Fn(&str) -> bool,
) -> Value {
    let facts = &common::SHARED["add_apps"];
    let report = common::json(&data.join(text(&facts["report"])), 200_000);
    if report["format"] != facts["format"] {
        return Value::Null;
    }
    let mut status = text(&report["status"]);
    if status == "running" && !add_at_work(&report, active) {
        let began = report["started_at"].as_f64().unwrap_or(f64::MAX);
        if setup_ran.is_some_and(|ran| ran > began) && !step_cut_off(&report, states, ran_until) {
            return Value::Null;
        }
        status = "stopped";
    }
    let plan = report["plan"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|row| Some((row[0].as_str()?, row[1].as_str()?)))
        .collect::<Vec<_>>();
    // A step a cut-off run left "running" is not this add's until this add starts it again.
    let began = report["started_at"].as_f64().unwrap_or(f64::MAX);
    let step = (status == "running")
        .then(|| {
            plan.iter().position(|(id, _)| {
                states[*id]["status"] == "running" && started_since(&states[*id], began)
            })
        })
        .flatten()
        .map(|at| json!({"index": at + 1, "count": plan.len(), "title": chars(plan[at].1, 120)}));
    let said = report["said"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .take(12)
        .map(|line| chars(line, 700))
        .collect::<Vec<_>>();
    let links = report["links"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|l| text(&l["url"]).starts_with("https://"))
        .take(4)
        .map(|l| json!({"label": chars(text(&l["label"]), 80), "url": chars(text(&l["url"]), 300)}))
        .collect::<Vec<_>>();
    let guide = report["guide"]
        .as_str()
        .filter(|g| g.starts_with("https://github.com/fp581/NekoServer-All/"));
    // The tick it was started with (finding and downloading, Big Picture), so a Try again
    // after a reload sends the same one.
    let choice = report["choice"].as_bool();
    // A refused add ran no setup: the log is an earlier add's.
    let log = if status == "refused" {
        vec![]
    } else {
        log_tail(&data.join(text(&facts["log"])), 12)
    };
    json!({"item": report["item"], "action": report["action"], "choice": choice, "title": chars(text(&report["title"]), 120), "status": status,
        "started_at": report["started_at"], "finished_at": report["finished_at"], "step": step,
        "said": said, "links": links, "guide": guide, "log": log})
}
/// Whether the add of `report` is still at work: its service, one of the add services, is.
fn add_at_work(report: &Value, active: &dyn Fn(&str) -> bool) -> bool {
    let unit = text(&report["unit"]);
    unit.starts_with(text(&common::SHARED["add_apps"]["unit"]))
        && unit.ends_with(".service")
        && unit
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_@:.".contains(&b))
        && active(unit)
}
/// The last `lines` lines of a log, each cut short, with what looks like a secret taken
/// out (common::sanitize); empty when it can't be read.
fn log_tail(path: &Path, lines: usize) -> Vec<String> {
    use std::io::{Read, Seek, SeekFrom};
    let Ok(mut file) = fs::File::open(path) else {
        return vec![];
    };
    let size = file.metadata().map(|m| m.len()).unwrap_or(0);
    let mut buf = vec![];
    if file
        .seek(SeekFrom::Start(size.saturating_sub(16_384)))
        .is_err()
        || file.read_to_end(&mut buf).is_err()
    {
        return vec![];
    }
    let text = String::from_utf8_lossy(&buf);
    let all = text
        .lines()
        .map(common::sanitize)
        .filter(|l| !l.is_empty())
        .collect::<Vec<_>>();
    all[all.len().saturating_sub(lines)..]
        .iter()
        .map(|l| chars(l, 200))
        .collect()
}
/// Whether the add's service is still at work, by its ActiveState (`systemctl is-active`
/// says a one-shot at work is not active).
fn add_running(unit: &str) -> bool {
    unit_at_work(
        &probe(
            &["systemctl", "show", "-p", "ActiveState", "--value", unit],
            10,
        )
        .1,
    )
}
/// Whether systemd's ActiveState leaves the service at work. The add service is a
/// one-shot: while setup runs, systemd says "activating", never "active". Only a clear
/// "inactive" or "failed" ends it: no answer in time (a busy server) is not "stopped".
fn unit_at_work(state: &str) -> bool {
    !["inactive", "failed"].contains(&state.trim())
}
#[cfg(test)]
mod add_apps_tests {
    use super::*;

    fn item(id: &str, step: &str, apps: &[&str], on: bool, way: &str) -> Value {
        json!({"id": id, "title": id, "step": step, "apps": apps, "on": on, "way": way,
            "needs": null, "not_here": null})
    }

    #[test]
    fn an_add_service_still_running_setup_counts_as_at_work() {
        // systemd says "activating" for the whole time a one-shot service runs.
        assert!(unit_at_work("activating\n"));
        assert!(unit_at_work("active"));
        assert!(unit_at_work("deactivating"));
        assert!(unit_at_work("reloading"));
        assert!(!unit_at_work("inactive\n"));
        assert!(!unit_at_work("failed"));
        assert!(unit_at_work(""), "no answer in time");
    }

    /// A removal (remove_apps.py): its card says it did not finish until a setup run leaves
    /// its steps done, and an app switched off says that its data is still here.
    #[test]
    fn a_removed_app_says_its_data_is_here_and_an_unfinished_removal_stays_said() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-remove-apps-{}", std::process::id()));
        for folder in ["compose/nextcloud", "installer/state", "reports/jobs"] {
            fs::create_dir_all(data.join(folder)).unwrap();
        }
        fs::write(
            data.join("compose/nextcloud/compose.yaml"),
            "services: {}\n",
        )
        .unwrap();
        let state_file = data.join("installer/state/state.json");
        let states = |status: &str| {
            let steps = json!({"nextcloud": {"status": status, "reason": "It did not stop"}});
            fs::write(&state_file, steps.to_string()).unwrap();
            modified_at(&state_file).unwrap()
        };
        let cfg = json!({"add_apps": {"items": [
            item("nextcloud", "nextcloud", &["nextcloud"], false, "add"),
            item("media_photos", "photos", &["immich"], false, "add")]}});
        let shown = || add_apps(&cfg, Some(&data), &|_| false);
        let ran = states("success");
        assert_eq!(shown()["items"][0]["state"], "addable");
        assert_eq!(shown()["items"][0]["kept"], true);
        assert_eq!(shown()["items"][1]["kept"], false, "never set up");
        let report = |status: &str, finished: Value| {
            let row = json!({"format": "neko-add-v1", "action": "remove", "item": "nextcloud",
                "title": "Nextcloud", "unit": "nekoserver-add@nextcloud:remove.service",
                "status": status, "started_at": 1.0, "finished_at": finished, "steps": ["nextcloud"],
                "plan": [["nextcloud", "Nextcloud (files)"]], "said": ["Nextcloud is not removed yet."]});
            fs::write(data.join("reports/jobs/add.json"), row.to_string()).unwrap();
        };
        // It failed: the card says so, with what it said first.
        report("fail", json!(ran + 5.0));
        let failed = shown();
        assert_eq!(failed["items"][0]["state"], REMOVE_UNFINISHED);
        assert_eq!(
            failed["items"][0]["reason"],
            "Nextcloud is not removed yet."
        );
        assert_eq!(failed["last"], "nextcloud");
        assert_eq!(failed["job"]["action"], "remove");
        // A setup run since then left the step failing, waiting for the person, or done.
        report("fail", json!(ran - 60.0));
        states("failed");
        assert_eq!(shown()["items"][0]["state"], REMOVE_UNFINISHED);
        assert_eq!(shown()["items"][0]["reason"], "It did not stop");
        for over in ["needs_setup", "success"] {
            states(over);
            assert_eq!(shown()["items"][0]["state"], "addable", "{over}");
            assert!(shown()["job"].is_null(), "{over}");
        }
        // A power cut stopped it in its step.
        report("running", Value::Null);
        states("running");
        assert_eq!(shown()["items"][0]["state"], REMOVE_UNFINISHED);
        assert_eq!(shown()["job"]["status"], "stopped");
        fs::remove_dir_all(&data).unwrap();
    }

    #[test]
    fn a_removed_app_leaves_the_list_of_versions_waiting() {
        let mut shown =
            json!({"apps": [{"app": "jellyfin"}, {"app": "nextcloud"}, {"app": "caddy"}]});
        let cfg = json!({"media": {"services": ["jellyfin"]}, "nextcloud": {"enabled": false}});
        without_removed(&mut shown, &cfg);
        assert_eq!(
            shown["apps"],
            json!([{"app": "jellyfin"}, {"app": "caddy"}])
        );
    }

    #[test]
    fn each_part_says_whether_it_is_here_and_how_it_is_added() {
        let data = crate::testkit::temp_dir().join(format!("neko-add-apps-{}", std::process::id()));
        fs::create_dir_all(data.join("compose/navidrome")).unwrap();
        fs::write(
            data.join("compose/navidrome/compose.yaml"),
            "services: {}\n",
        )
        .unwrap();
        let states = json!({"media": {"status": "success"}, "tv": {"status": "needs_setup",
            "reason": "Sign in to Steam on the TV"}, "family_nest": {"status": "failed",
            "reason": "restic did not install"}, "backup_cards": {"status": "unavailable",
            "reason": "Not on this Linux"}});
        let state = |i: &Value| add_state(i, &states, &data, None, &Value::Null);
        // An app is here once setup wrote its Compose file, as on Your apps.
        assert_eq!(
            state(&item("media_music", "media", &["navidrome"], true, "add")).0,
            "installed"
        );
        assert_eq!(
            state(&item("media_photos", "photos", &["immich"], true, "add")).0,
            "unfinished"
        );
        assert_eq!(
            state(&item("media_photos", "photos", &["immich"], false, "add")).0,
            "addable"
        );
        // An extra by its step's record: set up with something left for you, or not finished.
        let tv = state(&item("tv", "tv", &[], true, "add"));
        assert_eq!(tv, ("needs_you", Some("Sign in to Steam on the TV".into())));
        // Its tests left for later (an add without a terminal) are no Try again's to do.
        let later = json!({"tv": {"status": "needs_setup", "later": true}});
        let tv = add_state(
            &item("tv", "tv", &[], true, "add"),
            &later,
            &data,
            None,
            &Value::Null,
        );
        assert_eq!(tv.0, "installed");
        let nest = state(&item("family_nest", "family_nest", &[], true, "add"));
        assert_eq!(nest.0, "unfinished");
        assert_eq!(
            state(&item("backup_cards", "backup_cards", &[], false, "add")).0,
            "not_here"
        );
        // What this PC can't have says why, before anything else.
        let mut steam = item("tv", "tv", &[], false, "add");
        steam["not_here"] = json!("No desktop on this PC");
        assert_eq!(
            state(&steam),
            ("not_here", Some("No desktop on this PC".into()))
        );
        // Added another way, or only once what it needs is on.
        assert_eq!(
            state(&item(
                "notifications",
                "notifications",
                &[],
                false,
                "terminal"
            ))
            .0,
            "terminal"
        );
        assert_eq!(
            state(&item("download_vpn", "media", &[], false, "card")).0,
            "card"
        );
        let mut vpn = item("download_vpn", "media", &[], false, "card");
        vpn["needs"] = json!("Also find and download new ones");
        assert_eq!(state(&vpn).0, "needs_first");
        // The page's list comes from the settings setup wrote, and nothing without the SSD.
        let cfg = json!({"add_apps": {"items": [item("media_music", "media", &["navidrome"], true, "add")],
            "remove": "To remove an app, run setup again"}});
        let shown = add_apps(&cfg, Some(&data), &|_| false);
        assert_eq!(shown["items"][0]["state"], "installed");
        assert_eq!(shown["remove"], "To remove an app, run setup again");
        assert_eq!(shown["job"], Value::Null);
        assert_eq!(add_apps(&cfg, None, &|_| false), Value::Null);
        // A part the control service does not add is never "add", even when the list says so.
        let cfg = json!({"add_apps": {"items": [item("assistant", "assistant", &[], false, "add"),
            item("notifications", "notifications", &[], true, "terminal")]}});
        let shown = add_apps(&cfg, Some(&data), &|_| false);
        assert_eq!(
            (&shown["items"][0]["way"], &shown["items"][0]["state"]),
            (&json!("terminal"), &json!("terminal"))
        );
        assert_eq!(
            (&shown["items"][1]["way"], &shown["items"][1]["state"]),
            (&json!("terminal"), &json!("unfinished"))
        );
        fs::remove_dir_all(&data).unwrap();
    }

    #[test]
    fn an_add_that_failed_shows_not_finished_until_an_add_or_setup_ends_well() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-add-failed-{}", std::process::id()));
        fs::create_dir_all(data.join("compose/navidrome")).unwrap();
        fs::create_dir_all(data.join("installer/state")).unwrap();
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        fs::write(
            data.join("compose/navidrome/compose.yaml"),
            "services: {}\n",
        )
        .unwrap();
        let state_file = data.join("installer/state/state.json");
        fs::write(&state_file, r#"{"media": {"status": "success"}}"#).unwrap();
        let setup_ran = modified_at(&state_file).unwrap();
        let cfg = json!({"add_apps": {"items": [item("media_music", "media", &["navidrome"], true, "add"),
            item("nextcloud", "nextcloud", &[], false, "add")]}});
        let report = |item: &str, status: &str, ended: f64| {
            let row = json!({"format": "neko-add-v1", "item": item, "status": status,
                "unit": "nekoserver-add@x.service", "finished_at": ended, "plan": [],
                "said": ["Movie, TV and music apps: Docker could not start navidrome"]});
            fs::write(data.join("reports/jobs/add.json"), row.to_string()).unwrap();
        };
        let shown = |n: usize| add_apps(&cfg, Some(&data), &|_| false)["items"][n].clone();
        // The Compose file is there, but the add failed when Docker started the app.
        report("media_music", "fail", setup_ran + 5.0);
        assert_eq!(shown(0)["state"], "unfinished");
        assert_eq!(
            shown(0)["reason"],
            "Movie, TV and music apps: Docker could not start navidrome"
        );
        assert_eq!(shown(1)["state"], "addable", "another item is not touched");
        report("media_music", "needs_you", setup_ran + 5.0);
        assert_eq!(shown(0)["state"], "needs_you");
        // A later add that ended well, or setup run again since, clears it.
        report("media_music", "pass", setup_ran + 9.0);
        assert_eq!(shown(0)["state"], "installed");
        report("media_music", "fail", setup_ran - 60.0);
        assert_eq!(shown(0)["state"], "installed");
        // Its box at the top goes too, as the card shows no failure.
        assert!(add_apps(&cfg, Some(&data), &|_| false)["job"].is_null());
        // Setup run again since leaves the add's waiting login: the card still needs you.
        let waiting = json!({"format": "neko-add-v1", "item": "media_music", "status": "needs_you",
            "finished_at": setup_ran - 60.0, "steps": ["media", "accounts"], "said": ["Logins: pending"]});
        fs::write(data.join("reports/jobs/add.json"), waiting.to_string()).unwrap();
        fs::write(&state_file, r#"{"media": {"status": "success"},
            "accounts": {"status": "needs_setup", "reason": "Account setup pending for: navidrome"}}"#).unwrap();
        assert_eq!(shown(0)["state"], "needs_you");
        assert_eq!(shown(0)["reason"], "Account setup pending for: navidrome");
        assert_eq!(
            add_apps(&cfg, Some(&data), &|_| false)["job"]["status"],
            "needs_you"
        );
        // A login that waited for another app before the add is not the add's doing.
        fs::write(
            &state_file,
            r#"{"media": {"status": "success"},
            "accounts": {"status": "needs_setup", "reason": "Account setup pending for: seerr"}}"#,
        )
        .unwrap();
        let mut earlier = waiting.clone();
        earlier["before"] = json!({"accounts": {"status": "needs_setup", "reason": "Account setup pending for: seerr"}});
        fs::write(data.join("reports/jobs/add.json"), earlier.to_string()).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        // The same wait reworded by a later setup (its id kept beside the words) is still
        // the one from before; another id is another wait.
        let reworded = |id: &str| {
            json!({"media": {"status": "success"}, "accounts": {"status": "needs_setup",
                "reason": "Reworded", "reason_id": id}})
        };
        earlier["before"]["accounts"]["reason_id"] = json!("login_waits");
        fs::write(data.join("reports/jobs/add.json"), earlier.to_string()).unwrap();
        fs::write(&state_file, reworded("login_waits").to_string()).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        fs::write(&state_file, reworded("another_wait").to_string()).unwrap();
        assert_eq!(shown(0)["state"], "needs_you");
        fs::write(&state_file, r#"{"media": {"status": "success"}}"#).unwrap();
        // A Try again refused (a backup was running) leaves the failed add's state.
        let refused = json!({"format": "neko-add-v1", "item": "media_music", "status": "refused",
            "finished_at": setup_ran + 20.0, "said": ["A backup is running."],
            "earlier": {"format": "neko-add-v1", "item": "media_music", "status": "fail",
                "finished_at": setup_ran + 5.0, "said": ["Home addresses: it failed"]}});
        fs::write(data.join("reports/jobs/add.json"), refused.to_string()).unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        assert_eq!(shown(0)["reason"], "Home addresses: it failed");
        let job = || add_apps(&cfg, Some(&data), &|_| false)["job"].clone();
        assert_eq!(job()["status"], "refused");
        // A setup run since a refused add, or since one that ended well, decides the card:
        // the box that said how the add ended is gone.
        let mut since = refused.clone();
        since["finished_at"] = json!(setup_ran - 60.0);
        fs::write(data.join("reports/jobs/add.json"), since.to_string()).unwrap();
        assert!(job().is_null());
        report("media_music", "pass", setup_ran + 9.0);
        assert_eq!(job()["status"], "pass");
        report("media_music", "pass", setup_ran - 60.0);
        assert!(job().is_null());
        // Without an add: an app whose step failed after its Compose file was written.
        fs::remove_file(data.join("reports/jobs/add.json")).unwrap();
        fs::write(
            &state_file,
            r#"{"media": {"status": "failed", "reason": "Docker did not start it"}}"#,
        )
        .unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        assert_eq!(shown(0)["reason"], "Docker did not start it");
        // The same failure left by an add of another item of the media step (Music's
        // "Also find and download") is that item's: this one, set up long ago, stays, also
        // after a later add of something else ended well.
        let other = json!({"format": "neko-add-v1", "item": "music_downloads", "status": "fail",
            "finished_at": setup_ran + 5.0, "steps": ["media"], "said": ["Lidarr did not download"],
            "failed_by": {"media": ["music_downloads"]}});
        fs::write(data.join("reports/jobs/add.json"), other.to_string()).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        let mut later = json!({"format": "neko-add-v1", "item": "nextcloud", "status": "pass",
            "finished_at": setup_ran + 9.0, "failed_by": {"media": ["music_downloads"]}});
        fs::write(data.join("reports/jobs/add.json"), later.to_string()).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        // Setup ran since that add (at the server, say): the failure is no one's own now.
        later["finished_at"] = json!(setup_ran - 60.0);
        fs::write(data.join("reports/jobs/add.json"), later.to_string()).unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        // Cut off by a restart: the setup run that wrote the add's log last is its own,
        // a setup run after it is not.
        later["finished_at"] = Value::Null;
        later["status"] = json!("running");
        fs::write(data.join("reports/jobs/add.json"), later.to_string()).unwrap();
        fs::create_dir_all(data.join("installer/adds")).unwrap();
        let log = fs::File::create(data.join("installer/adds/add.log")).unwrap();
        let at = |secs: f64| std::time::UNIX_EPOCH + std::time::Duration::from_secs_f64(secs);
        log.set_modified(at(setup_ran + 1.0)).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        // A power cut may have lost the log's last seconds: a setup run within a minute
        // of its last line is still the add's own.
        log.set_modified(at(setup_ran - 30.0)).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        log.set_modified(at(setup_ran - 120.0)).unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        // Still at work: the setup run since is that add's own.
        later["unit"] = json!("nekoserver-add@nextcloud.service");
        fs::write(data.join("reports/jobs/add.json"), later.to_string()).unwrap();
        let at_work = add_apps(&cfg, Some(&data), &|unit| {
            unit == "nekoserver-add@nextcloud.service"
        });
        assert_eq!(at_work["items"][0]["state"], "installed");
        fs::remove_file(data.join("installer/adds/add.log")).unwrap();
        // A step this item's own add left failing stays its own, also when another item's
        // add failed there after it.
        let own = json!({"format": "neko-add-v1", "item": "music_downloads", "status": "fail",
            "finished_at": setup_ran + 5.0, "steps": ["media"], "said": ["Lidarr did not download"],
            "failed_by": {"media": ["media_music", "music_downloads"]}});
        fs::write(data.join("reports/jobs/add.json"), own.to_string()).unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        fs::remove_file(data.join("reports/jobs/add.json")).unwrap();
        // A step a power cut stopped part-way stays "running": not finished either.
        fs::write(&state_file, r#"{"media": {"status": "running"}}"#).unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        // An add a power cut stopped in its gateway step, after its own step was done: not
        // finished, until setup finishes that step.
        let cut_off = json!({"format": "neko-add-v1", "item": "media_music", "status": "running",
            "unit": "nekoserver-add@media_music.service", "started_at": 1.0, "plan": [["media", "Apps"],
            ["gateway_lan", "Home addresses"]], "said": []});
        fs::write(data.join("reports/jobs/add.json"), cut_off.to_string()).unwrap();
        fs::write(
            &state_file,
            r#"{"media": {"status": "success"}, "gateway_lan": {"status": "running"}}"#,
        )
        .unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        fs::write(
            &state_file,
            r#"{"media": {"status": "success"}, "gateway_lan": {"status": "success"}}"#,
        )
        .unwrap();
        assert_eq!(shown(0)["state"], "installed");
        // Its box at the top goes too: no "press Try again" for a card that has none.
        assert!(add_apps(&cfg, Some(&data), &|_| false)["job"].is_null());
        // A restart or shutdown stops setup as Ctrl+C does: the gateway step is recorded
        // failed, with its start, since the add began. Not finished, and stopped part-way.
        fs::write(
            &state_file,
            r#"{"media": {"status": "success"}, "gateway_lan": {"status": "failed",
            "reason": "Stopped with Ctrl+C", "started_at": "2026-12-07T10:00:00+00:00"}}"#,
        )
        .unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        assert_eq!(
            add_apps(&cfg, Some(&data), &|_| false)["job"]["status"],
            "stopped"
        );
        // A step a setup run after the add's own (which wrote the add's log last, the day
        // before) stopped, or a power cut left running, is that later run's.
        let log = fs::File::create(data.join("installer/adds/add.log")).unwrap();
        log.set_modified(at(1_796_550_000.0)).unwrap();
        assert_eq!(shown(0)["state"], "installed");
        assert!(add_apps(&cfg, Some(&data), &|_| false)["job"].is_null());
        fs::write(
            &state_file,
            r#"{"media": {"status": "success"}, "gateway_lan": {"status": "running",
            "started_at": "2026-12-07T10:00:00+00:00"}}"#,
        )
        .unwrap();
        assert_eq!(shown(0)["state"], "installed");
        // A power cut seconds after that step began lost the log's line for it: the step
        // is still the add's own, cut off.
        log.set_modified(at(1_796_637_590.0)).unwrap();
        assert_eq!(shown(0)["state"], "unfinished");
        fs::remove_dir_all(&data).unwrap();
    }

    #[test]
    fn a_part_that_waited_for_packages_is_offered_once_they_are_installed() {
        let mut steam = item("tv", "tv", &[], false, "add");
        assert_eq!(not_here_now(&steam, &|_| true), None);
        steam["not_here"] = json!("Steam needs packages");
        steam["missing_packages"] = json!(["steam", "bluez"]);
        let only_steam = |names: &[&str]| names.iter().all(|name| *name == "steam");
        assert_eq!(
            not_here_now(&steam, &only_steam),
            Some("Steam needs packages")
        );
        assert_eq!(not_here_now(&steam, &|_| true), None);
        // A reason no package ends (no desktop) stands, as does a list from an older setup.
        steam["missing_packages"] = json!([]);
        assert!(not_here_now(&steam, &|_| true).is_some());
        steam["missing_packages"] = Value::Null;
        assert!(not_here_now(&steam, &|_| true).is_some());
    }

    #[test]
    fn the_download_vpn_follows_the_dashboards_switch() {
        let data = crate::testkit::temp_dir().join(format!("neko-add-vpn-{}", std::process::id()));
        fs::create_dir_all(crate::download_vpn::folder(&data)).unwrap();
        fs::create_dir_all(data.join("installer/state")).unwrap();
        fs::write(
            data.join("installer/state/state.json"),
            r#"{"media": {"status": "success"}}"#,
        )
        .unwrap();
        let cfg =
            json!({"add_apps": {"items": [item("download_vpn", "media", &[], true, "card")]}});
        let shown =
            |cfg: &Value| add_apps(cfg, Some(&data), &|_| false)["items"][0]["state"].clone();
        // Setup's answer alone: on, and set up.
        assert_eq!(shown(&cfg), "installed");
        // Switched off on the dashboard: offered by its card again, not "Installed".
        let choice = crate::download_vpn::folder(&data)
            .join(common::SHARED["download_vpn"]["choice"].as_str().unwrap());
        fs::write(&choice, r#"{"on": false, "chosen_at": 5}"#).unwrap();
        assert_eq!(shown(&cfg), "card");
        // Switched on there while setup's answer was no: on.
        let off =
            json!({"add_apps": {"items": [item("download_vpn", "media", &[], false, "card")]}});
        fs::write(&choice, r#"{"on": true, "chosen_at": 6}"#).unwrap();
        assert_eq!(shown(&off), "installed");
        fs::remove_dir_all(&data).unwrap();
    }

    #[test]
    fn an_add_at_work_shows_its_step_and_the_last_lines_of_its_log() {
        let data = crate::testkit::temp_dir().join(format!("neko-add-job-{}", std::process::id()));
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        fs::create_dir_all(data.join("installer/adds")).unwrap();
        let report = json!({"format": "neko-add-v1", "item": "media_music", "title": "Music - Navidrome",
            "unit": "nekoserver-add@media_music:downloads.service", "status": "running",
            "started_at": 100.0, "plan": [["system", "System check"], ["media", "Movie, TV and music apps"],
            ["music", "Music"]], "said": [], "links": [{"label": "x", "url": "javascript:alert(1)"}],
            "guide": "https://github.com/fp581/NekoServer-All/blob/main/nekoserver/MUSIC.md"});
        fs::write(data.join("reports/jobs/add.json"), report.to_string()).unwrap();
        let log = (1..=30)
            .map(|n| format!("line {n}"))
            .collect::<Vec<_>>()
            .join("\n")
            + "\npassword=hunter2\n";
        fs::write(data.join("installer/adds/add.log"), log).unwrap();
        let at_work = |unit: &str| unit == "nekoserver-add@media_music:downloads.service";
        // A step left "running" by a run before this add (started at 100) is not its step.
        let left =
            json!({"media": {"status": "running", "started_at": "1970-01-01T00:01:39+00:00"}});
        assert_eq!(
            add_job(&data, None, f64::INFINITY, &left, &at_work)["step"],
            Value::Null
        );
        let states = json!({"system": {"status": "success"},
            "media": {"status": "running", "started_at": "1970-01-01T00:01:40.5+00:00"}});
        let job = add_job(&data, None, f64::INFINITY, &states, &at_work);
        assert_eq!(job["status"], "running");
        assert_eq!(
            job["step"],
            json!({"index": 2, "count": 3, "title": "Movie, TV and music apps"})
        );
        let tail = job["log"].as_array().unwrap();
        assert_eq!(tail.len(), 12);
        assert_eq!(tail[0], "line 20");
        assert_eq!(tail[11], "password=<removed>");
        assert_eq!(job["links"], json!([]), "only https links");
        assert!(job["guide"].as_str().unwrap().ends_with("MUSIC.md"));
        // Its service gone (a restart cut it off): stopped, with no step to show.
        let cut = add_job(&data, None, f64::INFINITY, &states, &|_| false);
        assert_eq!(cut["status"], "stopped");
        assert_eq!(cut["step"], Value::Null);
        assert_eq!(cut["choice"], Value::Null, "this add had no tick");
        // Ended: how it ended and what to do next, as the report says.
        let done = json!({"format": "neko-add-v1", "item": "tv", "choice": false, "title": "Steam on your TV",
            "unit": "nekoserver-add@tv.service", "status": "needs_you", "plan": [],
            "said": ["Steam on your TV: Sign in to Steam on the TV"],
            "links": [{"label": "Tailscale machines", "url": "https://login.tailscale.com/admin/machines"}]});
        fs::write(data.join("reports/jobs/add.json"), done.to_string()).unwrap();
        let ended = add_job(&data, None, f64::INFINITY, &states, &|_| false);
        assert_eq!(ended["status"], "needs_you");
        assert_eq!(ended["choice"], false);
        assert_eq!(
            ended["said"][0],
            "Steam on your TV: Sign in to Steam on the TV"
        );
        assert_eq!(ended["links"][0]["label"], "Tailscale machines");
        // A refused add shows no log: the one there is an earlier add's.
        let refused = json!({"format": "neko-add-v1", "item": "tv", "status": "refused",
            "said": ["A backup or an app update is running. Nothing was changed."]});
        fs::write(data.join("reports/jobs/add.json"), refused.to_string()).unwrap();
        assert_eq!(
            add_job(&data, None, f64::INFINITY, &states, &|_| false)["log"],
            json!([])
        );
        // Another file's format is no add of this page's.
        fs::write(
            data.join("reports/jobs/add.json"),
            r#"{"format":"x","status":"running"}"#,
        )
        .unwrap();
        assert_eq!(
            add_job(&data, None, f64::INFINITY, &states, &|_| true),
            Value::Null
        );
        fs::remove_dir_all(&data).unwrap();
    }
}
#[cfg(test)]
mod system_installs_tests {
    use super::*;

    /// The System tab is told what the nights install, and whether this Linux updates
    /// only as a whole, where the weekly night installs no security updates alone.
    #[test]
    fn the_system_tab_knows_what_the_nights_install_on_this_linux() {
        let debian = "ID=debian\nVERSION_ID=\"12\"\n";
        let cachyos = "NAME=\"CachyOS Linux\"\nID=cachyos\nID_LIKE=arch\n";
        assert_eq!(
            system_installs(&json!({}), debian),
            json!({"security_weekly": true, "all_monthly": true, "rolling": false, "centos": false})
        );
        assert_eq!(system_installs(&json!({}), cachyos)["rolling"], true);
        let centos = "ID=\"centos\"\nID_LIKE=\"rhel fedora\"\n";
        assert_eq!(system_installs(&json!({}), centos)["centos"], true);
        let off =
            json!({"maintenance": {"security_updates": false, "system_updates_monthly": false}});
        assert_eq!(
            system_installs(&off, debian),
            json!({"security_weekly": false, "all_monthly": false, "rolling": false, "centos": false})
        );
    }
}
#[cfg(test)]
mod upgrade_progress_tests {
    use super::*;

    #[test]
    fn the_stage_and_the_crates_compiled_of_this_upgrade_are_shown() {
        let dir = crate::testkit::temp_dir()
            .join(format!("neko-upgrade-progress-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let (journal, progress) = (dir.join("upgrade.json"), dir.join("progress.json"));
        // No upgrade at work: nothing to show, whatever an earlier build left.
        fs::write(
            &progress,
            r#"{"runtime":"building","crates_done":3,"crates_total":9,"at":50}"#,
        )
        .unwrap();
        assert_eq!(upgrade_progress(&journal, &progress), Value::Null);
        fs::write(
            &journal,
            r#"{"phase":"installing","to":"v1.2.9","previous":"/srv/v1.2.8","started_at":100}"#,
        )
        .unwrap();
        // An earlier build's word is not this upgrade's.
        assert_eq!(
            upgrade_progress(&journal, &progress)["runtime"],
            Value::Null
        );
        fs::write(
            &progress,
            r#"{"runtime":"building","crates_done":40,"crates_total":160,"at":200}"#,
        )
        .unwrap();
        let shown = upgrade_progress(&journal, &progress);
        assert_eq!(shown["phase"], "installing");
        assert_eq!(shown["to"], "v1.2.9");
        assert_eq!(shown["previous"], "/srv/v1.2.8");
        assert_eq!(shown["runtime"]["state"], "building");
        assert_eq!(shown["runtime"]["crates_done"], 40);
        assert_eq!(shown["runtime"]["crates_total"], 160);
        assert_eq!(shown["tries"], 0);
        fs::write(
            &journal,
            r#"{"phase":"going_back","started_at":100,"attempts":[{"number":1},{"number":2}]}"#,
        )
        .unwrap();
        assert_eq!(upgrade_progress(&journal, &progress)["tries"], 2);
        // The file build.py and upgrade.py write is the one shared.json names.
        assert!(common::shared_text("upgrade_progress").starts_with("/run/"));
        fs::remove_dir_all(&dir).unwrap();
    }
}
#[cfg(test)]
mod change_alert_tests {
    use super::*;
    /// A Drives page or Media folders change that ended badly while its page was closed
    /// is said on Needs attention and to the phone; an old or good end is not.
    #[test]
    fn a_drives_or_media_change_that_ended_badly_needs_attention() {
        let raised = |s: Value| {
            alerts(&s)
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| [STORAGE_CHANGE, MEDIA_CHANGE].contains(&text(&a["id"])))
                .map(|a| text(&a["title"]).to_string())
                .collect::<Vec<_>>()
        };
        let job = |state: &str, at: f64| {
            json!({"generated_at": 1e6, "storage_job": {"result":
            {"state": state, "message": "The copy failed.", "finished_at": at}}})
        };
        assert_eq!(
            raised(job("failed", 1e6 - 3600.0)),
            ["A change on the Drives page did not go as planned"]
        );
        assert!(raised(job("done", 1e6 - 3600.0)).is_empty());
        assert!(raised(job("failed", 1e6 - 5.0 * 86400.0)).is_empty());
        let stuck = json!({"generated_at": 1e6, "storage_job": {"unfinished": true, "result": {}}});
        assert_eq!(
            raised(stuck),
            ["A change on the Drives page stopped half way"]
        );
        // The drive that is away is named first: its folder has no alert of its own while
        // nothing is stored on it yet.
        let needing = |away: Value| {
            stopped_change_detail(&json!({"needs": [
                {"place": "media", "words": "Media drive", "away": null},
                {"place": "d3", "words": "Extra drive d3", "away": away}]}))
        };
        assert_eq!(needing(Value::Null), STOPPED_CHANGE);
        for (away, said) in [
            ("missing", "Extra drive d3 is not connected. Open"),
            ("other", "A different drive is connected in place of Extra drive d3. Open"),
            ("restart", "Extra drive d3 is connected again, but your server can't use it until you restart it. Open"),
        ] {
            assert!(needing(json!(away)).starts_with(said), "{away}");
        }
        let media = json!({"generated_at": 1e6, "media_change": {"state": "partial", "message": "x", "at": 1e6}});
        assert_eq!(
            raised(media),
            ["A change on the Media folders page did not go as planned"]
        );
        assert!(crate::notify::label_of(STORAGE_CHANGE).is_some());
        assert!(crate::notify::label_of(MEDIA_CHANGE).is_some());
    }
    /// A change at work keeps its journal ("unfinished") and needs nobody; one the server
    /// finishes by itself after a start is said so, without the Retry it would refuse.
    #[test]
    fn a_change_the_server_is_finishing_itself_offers_no_retry() {
        let raised = |working: bool, message: &str| {
            let s = json!({"generated_at": 1e6, "storage_job": {"working": working, "unfinished": true,
                "result": {"state": "working", "message": message}}});
            alerts(&s)
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| [STORAGE_CHANGE, STORAGE_FINISHING].contains(&text(&a["id"])))
                .map(|a| (text(&a["id"]).to_string(), text(&a["detail"]).to_string()))
                .collect::<Vec<_>>()
        };
        assert!(raised(true, "").is_empty());
        let finishing = raised(false, "NekoServer is finishing it now.");
        assert_eq!(finishing.len(), 1);
        assert_eq!(finishing[0].0, STORAGE_FINISHING);
        assert!(!finishing[0].1.contains("Retry"), "{finishing:?}");
        assert!(crate::notify::label_of(STORAGE_FINISHING).is_none());
        // Cut off with nothing at work: Retry is the way on.
        assert_eq!(raised(false, "")[0].0, STORAGE_CHANGE);
    }
    /// The last add that did not end well (last_add) is said too while its card shows it,
    /// whatever add was refused since; once the card is installed, the alert goes.
    #[test]
    fn an_add_or_a_removal_that_did_not_end_well_needs_attention() {
        let raised = |last: &str, state: &str| {
            let s = json!({"add_apps": {"last": last, "job": {"item": "media_photos", "status": "refused"},
                "items": [{"id": "media_photos", "title": "Photos", "state": state, "reason": "Docker could not pull Immich."}]}});
            alerts(&s)
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| a["id"] == ADD_CHANGE)
                .map(|a| text(&a["title"]).to_string())
                .collect::<Vec<_>>()
        };
        assert_eq!(
            raised("media_photos", "unfinished"),
            ["Couldn't finish adding Photos"]
        );
        assert_eq!(
            raised("media_photos", "needs_you"),
            ["Photos was added and needs action from you"]
        );
        assert_eq!(
            raised("media_photos", REMOVE_UNFINISHED),
            ["Couldn't finish removing Photos"]
        );
        assert!(raised("media_photos", "installed").is_empty());
        assert!(raised("", "unfinished").is_empty());
        assert!(crate::notify::label_of(ADD_CHANGE).is_some());
    }
}
#[cfg(test)]
mod streaming_key_tests {
    use super::*;
    /// Streaming in Jellyfin without its TMDB key: Needs attention (and the phone) says
    /// what goes wrong, how to get the key and where to paste it. With a key: nothing.
    #[test]
    fn streaming_in_jellyfin_without_its_key_needs_attention() {
        let raised = |needed: Value| {
            alerts(&json!({"streaming_key_needed": needed}))
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| a["id"] == STREAMING_KEY_NEEDED)
                .cloned()
                .collect::<Vec<_>>()
        };
        let needed = raised(json!(true));
        assert_eq!(needed.len(), 1);
        assert_eq!(needed[0]["id"], "jellyfin:streaming-key");
        assert_eq!(needed[0]["level"], "warning");
        assert_eq!(
            needed[0]["title"],
            "Streaming in Jellyfin needs a free TMDB key"
        );
        let detail = needed[0]["detail"].as_str().unwrap();
        for said in [
            "keep loading",
            "themoviedb.org",
            "create a free account",
            "Settings, API",
            "Apps page",
            "\"Streaming in Jellyfin needs a TMDB key\"",
        ] {
            assert!(detail.contains(said), "{said}: {detail}");
        }
        assert!(raised(json!(false)).is_empty());
        assert!(alerts(&json!({}))
            .as_array()
            .unwrap()
            .iter()
            .all(|a| a["id"] != STREAMING_KEY_NEEDED));
        // Its phone label: an alert without one is never sent.
        assert_eq!(
            crate::notify::label_of(STREAMING_KEY_NEEDED).as_deref(),
            Some("Streaming in Jellyfin needs a free TMDB key.")
        );
    }
    /// Why the key pasted last was not taken reaches the Apps page's card.
    #[test]
    fn why_the_pasted_key_was_not_taken_is_shown() {
        let why =
            "Streaming in Jellyfin could not take the key yet (Jellyfin is restarting). It is kept";
        assert_eq!(
            streaming_key(&json!({"needed": true, "why": format!("{why}.")})),
            (true, why.to_string())
        );
        assert_eq!(
            streaming_key(&json!({"needed": true})),
            (true, String::new())
        );
        assert_eq!(
            streaming_key(&json!({"needed": false, "why": why})),
            (false, String::new())
        );
        assert_eq!(streaming_key(&json!({})), (false, String::new()));
    }
}
#[cfg(test)]
mod old_backups_tests {
    use super::*;
    /// The backups kept from before a drive change, as the jobs reported them, are one
    /// reading and one alert with their number and size; once let go, neither.
    #[test]
    fn backups_kept_from_before_a_drive_change_are_told_until_let_go() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-old-backups-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        let cfg = json!({"data_mount": data});
        assert_eq!(old_backups(&cfg, true, true)["count"], 0);
        let old = "a".repeat(32);
        let report = json!({"status": "pass", "old_backups": {
            "apps": {"/mnt/hdd/backups/media-applications": {"count": 3, "bytes": 3_000_000_000u64, "origins": [old]}},
            "nextcloud": {"/mnt/hdd/backups/nextcloud-nightly": {"count": 1, "bytes": 1_000_000_000u64, "origins": [old]}}}});
        fs::write(
            data.join("reports/jobs/applications.json"),
            report.to_string(),
        )
        .unwrap();
        let seen = old_backups(&cfg, true, true);
        assert_eq!(
            (seen["count"].as_u64(), seen["bytes"].as_u64()),
            (Some(4), Some(4_000_000_000))
        );
        assert_eq!(seen["kinds"]["apps"]["origins"], json!([old]));
        assert_eq!(seen["kinds"]["nextcloud"]["count"], 1);
        let words = text(&seen["words"]);
        assert!(
            words.starts_with(
                "4 backups from before the apps drive was replaced (4.0 GB) are still stored"
            ),
            "{words}"
        );
        let mut out = Alerts::default();
        old_backup_alerts(&mut out, &json!({"old_backups": seen}));
        assert_eq!(out.0.len(), 1);
        assert!(text(&out.0[0]["detail"]).contains("Delete old backups"));
        // While the SSD is away nothing is read.
        assert_eq!(old_backups(&cfg, false, false)["count"], 0);
        crate::origin::release(&data, "apps", std::slice::from_ref(&old)).unwrap();
        assert_eq!(old_backups(&cfg, true, true)["count"], 1);
        crate::origin::release(&data, "nextcloud", &[old]).unwrap();
        assert_eq!(old_backups(&cfg, true, true)["count"], 0);
        let _ = fs::remove_dir_all(data);
    }
    /// Immich's database copies are restored by hand, which NekoServer cannot see: the page
    /// never says that restoring one ends their stay, nor that the recovery menu does it.
    #[test]
    fn immichs_database_copies_stay_until_they_are_deleted() {
        let kinds = |names: &[&str]| -> serde_json::Map<String, Value> {
            names.iter().map(|k| (k.to_string(), json!({}))).collect()
        };
        let alone = old_backups_stay(4, &kinds(&[RESTORED_BY_HAND]));
        assert!(
            alone.starts_with("They stay until you choose to delete them."),
            "{alone}"
        );
        let both = old_backups_stay(4, &kinds(&["apps", RESTORED_BY_HAND]));
        assert!(both.contains("until you restore from them"), "{both}");
        assert!(
            both.contains("Immich's database copies stay until you delete them"),
            "{both}"
        );
        let apps = old_backups_stay(1, &kinds(&["apps"]));
        assert!(!apps.contains("Immich"), "{apps}");
        let mut out = Alerts::default();
        let held = json!({"count": 4, "words": alone, "kinds": kinds(&[RESTORED_BY_HAND])});
        old_backup_alerts(&mut out, &json!({"old_backups": held}));
        let detail = text(&out.0[0]["detail"]);
        assert!(!detail.contains("--recover"), "{detail}");
    }
}
#[cfg(test)]
mod vpn_tests {
    use super::*;
    /// The download VPN on but down: downloads are stopped by its kill switch, which
    /// Needs attention (and the phone) says. Up, starting, off or not known: nothing.
    #[test]
    fn a_download_vpn_that_is_on_but_down_needs_attention() {
        let raised = |state: &str| {
            alerts(&json!({"download_vpn": {"state": state}}))
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| a["id"] == VPN_DOWN)
                .cloned()
                .collect::<Vec<_>>()
        };
        let down = raised("down");
        assert_eq!(down.len(), 1);
        assert_eq!(down[0]["level"], "warning");
        let detail = down[0]["detail"].as_str().unwrap();
        assert!(detail.contains("Downloads through a VPN card"), "{detail}");
        assert!(detail.contains("switch it off"), "{detail}");
        for quiet in ["up", "starting", "off", "unknown"] {
            assert!(raised(quiet).is_empty(), "{quiet}");
        }
        // qBittorrent's project stopped on purpose stops its VPN too: nothing to replace.
        // qBittorrent still waiting for its VPN to start (created) is blocked by it.
        let with_app = |state: &str| {
            alerts(&json!({"download_vpn": {"state": "down"},
                "applications": [{"id": "qbittorrent", "name": "qBittorrent", "state": state}]}))
            .as_array()
            .unwrap()
            .iter()
            .any(|a| a["id"] == VPN_DOWN)
        };
        for gone in ["exited", "missing", "dead", "not_set_up"] {
            assert!(!with_app(gone), "{gone}");
        }
        assert!(with_app("created"));
        assert!(with_app("running"));
        assert!(alerts(&json!({}))
            .as_array()
            .unwrap()
            .iter()
            .all(|a| a["id"] != VPN_DOWN));
        // Its phone label: an alert without one is never sent.
        assert_eq!(
            crate::notify::label_of(VPN_DOWN).as_deref(),
            Some("Downloads stopped: the download VPN is not connected.")
        );
    }
    /// A switch that did not take effect once the change was done needs attention, said
    /// for the way it was switched; a change that took effect says nothing.
    #[test]
    fn a_download_vpn_switch_that_did_not_take_effect_needs_attention() {
        let raised = |vpn: Value| {
            alerts(&json!({ "download_vpn": vpn }))
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| a["id"] == VPN_NOT_APPLIED)
                .cloned()
                .collect::<Vec<_>>()
        };
        let on = raised(json!({"state": "off", "wanted": true, "not_applied": true}));
        assert_eq!(on.len(), 1);
        assert_eq!(on[0]["level"], "warning");
        assert_eq!(
            on[0]["title"],
            "The download VPN is switched on, but not in use yet"
        );
        let detail = on[0]["detail"].as_str().unwrap();
        assert!(
            detail.contains("is stopped, or still downloads"),
            "{detail}"
        );
        assert!(detail.contains("Retry"), "{detail}");
        let off = raised(json!({"state": "up", "wanted": false, "not_applied": true}));
        assert_eq!(
            off[0]["title"],
            "The download VPN was switched off, but is still in use"
        );
        assert!(raised(json!({"state": "up", "wanted": true, "not_applied": false})).is_empty());
        assert!(crate::notify::label_of(VPN_NOT_APPLIED).is_some());
    }
}
#[cfg(test)]
mod os_tests {
    use super::*;
    /// The time zone changed with timedatectl after setup. The schedules keep the zone
    /// setup wrote in them, so the nights move into the day: this must be said.
    #[test]
    fn a_time_zone_changed_since_setup_is_said_with_what_to_do() {
        let dir = crate::testkit::temp_dir().join(format!("neko-zone-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let (link, file) = (dir.join("localtime"), dir.join("timezone"));
        std::os::unix::fs::symlink("/usr/share/zoneinfo/Asia/Tokyo", &link).unwrap();
        let saved =
            |zone: &str, own: bool| json!({"timezone": {"zone": zone, "follows_this_pc": own}});
        let moved = zone_moved(&saved("Europe/London", true), &link, &file);
        assert_eq!(moved, Some(("Europe/London".into(), "Asia/Tokyo".into())));
        // The same zone, one chosen in the settings, or settings from before: nothing.
        assert_eq!(zone_moved(&saved("Asia/Tokyo", true), &link, &file), None);
        if Path::new("/usr/share/zoneinfo/UTC").is_file() {
            // Another name of the same zone: setup's fallback "UTC", the PC's "Etc/UTC".
            let utc = dir.join("utc");
            std::os::unix::fs::symlink("/usr/share/zoneinfo/Etc/UTC", &utc).unwrap();
            assert_eq!(zone_moved(&saved("UTC", true), &utc, &file), None);
        }
        assert_eq!(
            zone_moved(&saved("Europe/London", false), &link, &file),
            None
        );
        assert_eq!(zone_moved(&json!({}), &link, &file), None);
        // /etc/localtime copied, not linked: /etc/timezone says it.
        fs::remove_file(&link).unwrap();
        fs::write(&file, "America/New_York\n").unwrap();
        let moved = zone_moved(&saved("Europe/London", true), &link, &file);
        assert_eq!(
            moved,
            Some(("Europe/London".into(), "America/New_York".into()))
        );
        let said =
            alerts(&json!({"time_zone": {"schedules": "Europe/London", "this_pc": "Asia/Tokyo"}}));
        let alert = said
            .as_array()
            .unwrap()
            .iter()
            .find(|a| a["id"] == "timezone:changed")
            .unwrap();
        let detail = alert["detail"].as_str().unwrap();
        assert!(detail.contains("now uses Asia/Tokyo time"), "{detail}");
        assert!(detail.contains("in Europe/London time"), "{detail}");
        assert!(detail.contains("sudo bash install.sh"), "{detail}");
        assert!(alerts(&json!({}))
            .as_array()
            .unwrap()
            .iter()
            .all(|a| a["id"] != "timezone:changed"));
        let _ = fs::remove_dir_all(&dir);
    }
    /// A drive filling up: the warning says, like the urgent one, what stops when the drive
    /// is full and what to do before then, not only "review free space".
    #[test]
    fn a_drive_filling_up_says_what_stops_and_what_to_do() {
        for (id, stops) in [
            ("media_hdd", "the nightly backups"),
            ("data_ssd", "can stop working"),
            ("d3", "Backups and uploads stop"),
        ] {
            let warning = space_advice(id, false);
            assert!(warning.contains(stops), "{id}: {warning}");
            assert!(
                warning.to_lowercase().contains("before then"),
                "{id}: {warning}"
            );
        }
    }
    /// The collector's own state could not be saved on an SSD that turned read-only or is
    /// full to the last byte. The drive's own urgent alert names the cause and the fix, so
    /// it is kept, and no generic "can't be written, restart the PC" alert replaces it or
    /// stands beside it.
    #[test]
    fn a_failed_state_write_keeps_the_ssds_own_urgent_alert() {
        // The titles of the SSD's alerts after the failed write.
        let titles_after = |extra: Value| -> Vec<String> {
            let mut ssd = json!({"id": "data_ssd", "name": "Apps drive", "status": "mounted"});
            ssd.as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            let mut result = json!({"storage": [ssd]});
            result["alerts"] = alerts(&result);
            unwritable(
                &mut result,
                "Your server couldn't read or save a file, or start a program",
            );
            result["alerts"]
                .as_array()
                .unwrap()
                .iter()
                .filter(|a| text(&a["id"]).ends_with(":data_ssd"))
                .map(|a| text(&a["title"]).to_string())
                .collect()
        };
        let cant = "Nothing can be saved on the apps drive";
        assert_eq!(
            titles_after(json!({"read_only": true})),
            ["Apps drive stopped taking new files"]
        );
        assert_eq!(
            titles_after(json!({"used_percent": 100.0})),
            ["Apps drive is almost full"]
        );
        assert_eq!(
            titles_after(json!({"smart": {"status": "fail", "reason": "reallocated sectors"}}))
                .len(),
            1,
            "the failing drive's own alert alone"
        );
        // Nothing more specific to say: the write failure itself is the alert.
        assert_eq!(titles_after(json!({})), [cant]);
        // A warning (filling up) is not enough for a drive the apps can't write to.
        assert_eq!(
            titles_after(json!({"used_percent": 91.0})),
            [cant, "Apps drive is filling up"]
        );
    }
    /// The share of your films does not answer: the page names it, the folder and the apps
    /// stopped for it, and counts those as stopped on purpose.
    #[test]
    fn a_shared_folder_that_does_not_answer_is_named_with_its_apps() {
        let s = json!({
            "storage": [{"id": "data_ssd", "status": "mounted"}, {"id": "media_hdd", "status": "mounted"}],
            "applications": [
                {"id": "jellyfin", "name": "Jellyfin", "state": "exited"},
                {"id": "radarr", "name": "Radarr", "state": "exited"},
                {"id": "prowlarr", "name": "Prowlarr", "state": "running"},
                {"id": "navidrome", "name": "Navidrome", "state": "exited"},
            ],
            "shared_folders": {"held": ["jellyfin", "radarr"], "shares": [
                {"holds": "movies", "path": "/mnt/tank/films", "share": "nas:/tank", "ready": false, "apps": ["jellyfin", "radarr"]},
                {"holds": "music", "path": "/mnt/tank/music", "share": "nas:/music", "ready": true, "apps": ["navidrome"]},
            ]},
        });
        let shown = alerts(&s);
        let found: Vec<&Value> = shown
            .as_array()
            .unwrap()
            .iter()
            .filter(|a| text(&a["id"]).starts_with("share:"))
            .collect();
        assert_eq!(found.len(), 1, "{shown}");
        assert_eq!(found[0]["id"], "share:movies");
        assert_eq!(
            found[0]["title"],
            "Shared folder nas:/tank is not responding"
        );
        let detail = text(&found[0]["detail"]);
        assert!(detail.starts_with("/mnt/tank/films on nas:/tank is not connected. Jellyfin and Radarr are stopped until the folder is connected again"), "{detail}");
        // Held on purpose: those two; Navidrome, stopped for another reason, is not.
        assert_eq!(names_of(&held_apps(&s)), ["Jellyfin", "Radarr"]);
        // No report: nothing said, nothing held.
        let plain = json!({"storage": s["storage"], "applications": s["applications"]});
        assert!(held_apps(&plain).is_empty());
        assert!(!alerts(&plain).to_string().contains("share:"));
    }
    /// A drive that is connected but did not answer the space check is said so, never as
    /// not connected; another drive in its place is "different drive detected", as the
    /// page says.
    #[test]
    fn a_drive_that_does_not_answer_is_not_said_as_not_connected() {
        let s = json!({"storage": [
            {"id": "media_hdd", "name": "Media drive", "status": UNANSWERED},
            {"id": "data_ssd", "name": "Apps drive", "status": "wrong_drive"}]});
        let shown = alerts(&s);
        let said: Vec<(&str, &str)> = shown
            .as_array()
            .unwrap()
            .iter()
            .filter(|a| text(&a["id"]).starts_with("mount:"))
            .map(|a| (text(&a["title"]), text(&a["detail"])))
            .collect();
        let quiet = said
            .iter()
            .find(|(t, _)| t.starts_with("Media drive"))
            .unwrap();
        assert_eq!(quiet.0, "Media drive is not responding");
        assert!(
            quiet
                .1
                .starts_with("The drive is connected, but it didn't respond"),
            "{}",
            quiet.1
        );
        assert!(!quiet.1.contains("not connected"), "{}", quiet.1);
        let other = said
            .iter()
            .find(|(t, _)| t.starts_with("Apps drive"))
            .unwrap();
        assert_eq!(other.0, "Apps drive: different drive detected");
        assert!(other.1.contains("run setup again"), "{}", other.1);
    }
    /// Apps are held by their ids: two with the same name (two services NekoServer does
    /// not know, both "The app", or names in another language) never hold each other.
    #[test]
    fn an_app_is_held_by_its_id_not_its_name() {
        let mut s = json!({"storage": [{"id": "media_hdd", "name": "Media drive", "status": "missing"}],
            "applications": [{"id": "a", "name": "The app", "state": "exited"},
                {"id": "b", "name": "The app", "state": "running"}]});
        mark_held(&mut s);
        let held: Vec<&Value> = s["applications"]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| &a["held"])
            .collect();
        assert_eq!(held, [&json!(true), &json!(false)]);
    }
    /// The music's own drive away and its share up says the drive's alert only; the share
    /// away and the drive up says the share's alert only.
    #[test]
    fn a_share_shown_on_a_drive_that_is_away_is_the_drives_alert_not_the_shares() {
        let point = "/mnt/nekoserver-drives/d3/library/existing/music";
        let with = |answers: bool, drive: &str| {
            json!({
                "storage": [
                    {"id": "data_ssd", "name": "Apps drive", "mount": "/srv/nekoserver", "status": "mounted"},
                    {"id": "media_hdd", "name": "Media drive", "mount": "/mnt/nekoserver-media", "status": "mounted"},
                    {"id": "d3", "name": "Drive d3", "mount": "/mnt/nekoserver-drives/d3", "status": drive},
                ],
                "applications": [{"id": "navidrome", "name": "Navidrome", "state": "exited"}],
                "shared_folders": {"held": ["navidrome"], "shares": [
                    {"holds": "music", "path": "/mnt/tank/music", "share": "nas:/music", "ready": false,
                     "answers": answers, "point": point, "apps": ["navidrome"]},
                ]},
            })
        };
        let ids = |s: &Value| -> Vec<String> {
            alerts(s)
                .as_array()
                .unwrap()
                .iter()
                .map(|a| text(&a["id"]).to_string())
                .filter(|id| id.starts_with("share:") || id.starts_with("mount:"))
                .collect()
        };
        assert_eq!(ids(&with(true, "missing")), ["mount:d3"]);
        assert_eq!(ids(&with(false, "mounted")), ["share:music"]);
        // The share answers and its drive is there, yet it is not in the library (a folder
        // chosen before is still connected there): a restart, not the NAS, puts it right.
        let shown = alerts(&with(true, "mounted")).to_string();
        assert!(
            shown.contains("nas:/music is not connected to the apps")
                && shown.contains("Restart your server"),
            "{shown}"
        );
        // An older report, with no "answers": as before, the share's alert.
        let mut older = with(true, "missing");
        older["shared_folders"]["shares"][0]
            .as_object_mut()
            .unwrap()
            .remove("answers");
        assert!(ids(&older).contains(&"share:music".to_string()));
    }
    /// With one drive for everything, the dashboard keeps saying that the backups are on it,
    /// until a USB drive takes a weekly copy (or setup moves them).
    #[test]
    fn a_backup_on_the_drive_it_copies_is_a_standing_item() {
        let role = |folder: &str, kept: &str| json!({"uuid": "one-1", "fstype": "ext4", "folder": folder, "subvolume": kept});
        let one = json!({"storage": {
            "data_ssd": role("/mnt/nekoserver-drives/one/nekoserver/apps", "/nekoserver/apps"),
            "media_hdd": role("/mnt/nekoserver-drives/one/nekoserver/media", "/nekoserver/media")}});
        let ids = |cfg: &Value| -> Vec<String> {
            let shown = alerts(&json!({"backup_place": backup_place(cfg)}));
            shown
                .as_array()
                .unwrap()
                .iter()
                .map(|a| text(&a["id"]).to_string())
                .collect()
        };
        assert!(ids(&one).contains(&"backup:same-drive".to_string()));
        let mut with_usb = one.clone();
        with_usb["photos"] = json!({"external_backup_uuid": "usb-1"});
        assert!(!ids(&with_usb).contains(&"backup:same-drive".to_string()));
        let two = json!({"storage": {"data_ssd": {"uuid": "a"}, "media_hdd": {"uuid": "b"}}});
        assert!(!ids(&two).contains(&"backup:same-drive".to_string()));
    }
    #[test]
    fn readings_count_as_late_by_one_rule_written_into_them() {
        assert_eq!(late_after(60), 180);
        assert_eq!(late_after(30), 180); // never under 3 minutes
        assert_eq!(late_after(300), 630);
    }
    #[test]
    fn a_nas_check_stuck_on_its_test_write_still_counts_as_waiting() {
        let seen = json!({"at": 1000.0, "drives": {"media_hdd": "ok"}});
        assert_eq!(
            nas_verdict(&seen, "media_hdd", 1100.0, || false),
            Some("ok")
        );
        // Ten minutes on, the check still at work: its write hangs.
        assert_eq!(
            nas_verdict(&seen, "media_hdd", 1600.0, || true),
            Some("waits")
        );
        assert_eq!(nas_verdict(&seen, "media_hdd", 1600.0, || false), None);
    }
    /// A share whose server stops answering: the drive's space gets no answer, but while the
    /// NAS check says it waits, it is waiting (its apps not said as stopped), not gone.
    #[test]
    fn a_nas_drive_that_does_not_answer_is_waiting_not_gone() {
        let row = |status: &str| {
            drive_row(
                "media_hdd",
                "Media drive",
                Path::new("/mnt/nekoserver-media"),
                &json!(status),
            )
        };
        let seen = json!({"drives": {"media_hdd": "waits"}});
        let mut r = row(UNANSWERED);
        nas_drive_as_seen(&mut r, &seen, Some("waits"));
        assert_eq!(
            (r["status"].as_str(), r["waiting"].as_bool()),
            (Some("mounted"), Some(true))
        );
        let raised = alerts(&json!({"storage": [r]}));
        let titles: Vec<&str> = raised
            .as_array()
            .unwrap()
            .iter()
            .map(|a| text(&a["title"]))
            .collect();
        assert_eq!(
            titles,
            ["Media drive is waiting for the network storage box"]
        );
        // Not mounted, or no word from the NAS check: as before.
        for (status, verdict) in [("missing", Some("waits")), (UNANSWERED, None)] {
            let mut r = row(status);
            nas_drive_as_seen(&mut r, &seen, verdict);
            assert_eq!(r["status"], status);
            assert!(r["waiting"].is_null());
        }
    }
    #[test]
    fn only_the_apps_the_gateway_publishes_get_a_phone_link() {
        // Only the apps the gateway publishes get an "Open" link on a phone: a link for an
        // app with a Tailscale port that the gateway does not publish leads nowhere.
        let dir =
            crate::testkit::temp_dir().join(format!("neko-remote-apps-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let report = dir.join("gateway-tailnet.json");
        assert_eq!(remote_apps(&report), json!([]));
        fs::write(&report, r#"{"format":"neko-gateway-v1","status":"configured","services":["jellyfin","immich","../x"]}"#).unwrap();
        assert_eq!(remote_apps(&report), json!(["jellyfin", "immich"]));
        fs::write(
            &report,
            r#"{"format":"neko-gateway-v1","status":"pending","services":["jellyfin"]}"#,
        )
        .unwrap();
        assert_eq!(remote_apps(&report), json!([]));
        assert!(include_str!("../../dashboard/app.js")
            .contains("words(state.status?.remote_apps).includes(id)"));
        let _ = fs::remove_dir_all(dir);
    }
    #[test]
    fn a_hung_drive_never_holds_up_the_dashboard() {
        use std::time::{Duration, Instant};
        let key = crate::testkit::temp_dir().join(format!("neko-hung-{}", std::process::id()));
        // A question that never comes back in time (statvfs on a hung drive).
        let start = Instant::now();
        let hung = answered_within(&key, Duration::from_millis(200), || {
            std::thread::sleep(Duration::from_secs(3));
            Some(1)
        });
        assert_eq!(hung, None);
        assert!(start.elapsed() < Duration::from_secs(2));
        // Still busy: not asked again (no pile of stuck threads), answered at once.
        let start = Instant::now();
        assert_eq!(
            answered_within(&key, Duration::from_secs(5), || Some(2)),
            None
        );
        assert!(start.elapsed() < Duration::from_secs(1));
        // A drive that answers is shown as usual.
        assert!(usage(Path::new("/")).is_some());
    }
    #[test]
    fn the_recommended_sources_waiting_are_names_only() {
        let report = json!({"sources": ["Torrentio", "", 7, "x".repeat(200), "YTS"], "other": 1});
        let shown = recommended_sources(&report);
        assert_eq!(shown.as_array().unwrap().len(), 3);
        assert_eq!(shown[0], "Torrentio");
        assert_eq!(shown[1].as_str().unwrap().chars().count(), 60);
        assert_eq!(recommended_sources(&json!({})), json!([]));
    }
    #[test]
    fn a_setup_step_that_failed_is_said_with_its_fix_and_the_command() {
        // The dashboard gives the fix and the command; it never runs setup itself.
        let report = json!({"format": "neko-setup-unfinished-v1", "steps": [
            {"id": "docker", "title": "Docker", "reason": "Cannot connect to the Docker daemon",
             "fix": {"id": "docker_down", "title": "Docker, which runs the apps, is not running",
                     "steps": ["Start it:  sudo systemctl start docker", "Then press Retry this step (or answer yes)."]}},
            {"id": "media", "title": "Movie, TV and music apps", "reason": "something else", "fix": null},
            {"id": "", "title": "no id"}, {"title": 7}]});
        let setup = setup_unfinished(&report);
        assert_eq!(setup["unfinished"].as_array().unwrap().len(), 2);
        let shown = alerts(&json!({"setup": setup}));
        assert_eq!(shown[0]["id"], "setup:docker");
        assert_eq!(shown[0]["level"], "warning");
        assert_eq!(shown[0]["title"], "Setup couldn't finish Docker");
        let detail = shown[0]["detail"].as_str().unwrap();
        assert!(detail.starts_with("Cannot connect to the Docker daemon. What usually fixes it: Docker, which runs the apps, is not running. 1. Start it:  sudo systemctl start docker Then run setup again in a terminal"), "{detail}");
        assert!(detail.contains("sudo bash install.sh"));
        assert!(detail.contains("The dashboard can't start setup for you"));
        assert!(
            !detail.contains("Retry this step"),
            "the page has no Retry: {detail}"
        );
        // A report that numbers the Retry step: that one is left out, whatever its words.
        let numbered = json!({"steps": [{"id": "docker", "title": "Docker", "reason": "r",
            "fix": {"title": "t", "steps": ["Reworded start", "Reworded retry"], "retry_step": 1}}]});
        let said =
            text(&alerts(&json!({"setup": setup_unfinished(&numbered)}))[0]["detail"]).to_string();
        assert!(
            said.contains("1. Reworded start") && !said.contains("Reworded retry"),
            "{said}"
        );
        // One that says none is the Retry step keeps every step, whatever their words.
        let none = json!({"steps": [{"id": "docker", "title": "Docker", "reason": "r",
            "fix": {"title": "t", "steps": ["Then press Retry, or wait"], "retry_step": null}}]});
        let said =
            text(&alerts(&json!({"setup": setup_unfinished(&none)}))[0]["detail"]).to_string();
        assert!(said.contains("1. Then press Retry, or wait"), "{said}");
        // No fix known: the reason and the command.
        let plain = shown[1]["detail"].as_str().unwrap();
        assert!(
            plain.starts_with("something else. Then run setup again in a terminal on your server"),
            "{plain}"
        );
        // No report, an empty one or a broken one: nothing is said.
        for none in [
            json!({}),
            json!({"steps": []}),
            json!({"steps": "x"}),
            json!(null),
        ] {
            assert_eq!(
                alerts(&json!({"setup": setup_unfinished(&none)})),
                json!([])
            );
        }
    }
    /// The advice of the memory, heat, app check and rebuild alerts must be one a beginner
    /// can follow: each page named is one of the dashboard's menu, each "→" part one of its
    /// headings (no internal command names, no pages the dashboard does not have).
    #[test]
    fn alert_advice_names_only_what_the_dashboard_has() {
        let page = include_str!("../../dashboard/index.html").replace("&amp;", "&");
        let now = 1_800_000_000.0;
        let shown = alerts(&json!({
            "generated_at": now,
            "metrics": {"memory_percent": 98.0, "temperature": 106.0},
            "media": {"status": "stale", "counts": {"fail": 1}},
            "arrays": [{"id": "md-md0", "name": "RAID md0", "status": "rebuilding", "reason": "r"}],
        }));
        let details: Vec<&str> = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a["detail"].as_str().unwrap())
            .collect();
        assert_eq!(details.len(), 6, "{details:?}");
        for detail in details {
            for jargon in [
                "media_monitor",
                "below",
                "Drives page",
                "Inspect",
                "workload",
            ] {
                assert!(!detail.contains(jargon), "{detail}");
            }
            for menu in ["Server health", "Apps", "Processes", "Fans & lights"] {
                if detail.contains(menu) {
                    assert!(page.contains(&format!("nav-text\">{menu}<")), "{menu}");
                }
            }
            let headings: Vec<&str> = page
                .split("<h2>")
                .skip(1)
                .filter_map(|rest| rest.split_once("</h2>").map(|(h, _)| h))
                .collect();
            for (at, arrow) in detail.match_indices("→ ") {
                let after = &detail[at + arrow.len()..];
                assert!(headings.iter().any(|h| after.starts_with(h)), "{after}");
            }
        }
    }
    #[test]
    fn failing_alert_delivery_is_said_on_the_page() {
        let shown =
            alerts(&json!({"notifications":{"status":"fail"},"heartbeat":{"status":"stale"}}));
        let ids: Vec<&str> = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a["id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, ["notifications:delivery", "heartbeat:delivery"]);
        assert_eq!(
            alerts(&json!({"notifications":{"status":"pass"},"heartbeat":{"status":"unknown"}})),
            json!([])
        );
        // Switched off in setup (the timer stopped), with a failed result left from before.
        let off = json!({"active": false, "installed": true});
        assert_eq!(
            alerts(
                &json!({"notifications":{"status":"fail","timer":off},"heartbeat":{"status":"fail","timer":off}})
            ),
            json!([])
        );
        // systemd too busy to answer (timer_of): not known to be off, the warnings stay.
        let busy = json!({"active": false, "installed": true, "known": false});
        assert_eq!(
            alerts(
                &json!({"notifications":{"status":"fail","timer":busy},"heartbeat":{"status":"fail","timer":busy}})
            )
            .as_array()
            .unwrap()
            .len(),
            2
        );
    }
    #[test]
    fn a_broken_name_lookup_is_said_before_the_alerts_it_causes() {
        let ids = |s: Value| -> Vec<String> {
            let shown = alerts(&s);
            let rows = shown.as_array().unwrap();
            rows.iter().map(|a| text(&a["id"]).to_string()).collect()
        };
        let unreached = json!({"status": "fail", "reason": "unreachable"});
        let lookup = json!({"status": name_lookup::LOOKUP_DOWN});
        let internet = json!({"status": name_lookup::INTERNET_DOWN});
        assert_eq!(
            ids(json!({"name_lookup": lookup, "notifications": unreached})),
            ["name-lookup", "notifications:delivery"]
        );
        assert_eq!(ids(json!({"name_lookup": internet})), ["internet"]);
        // Said by another alert already: not twice.
        assert_eq!(
            ids(json!({"name_lookup": internet, "notifications": unreached})),
            ["notifications:delivery"]
        );
        assert_eq!(
            ids(json!({"name_lookup": internet, "heartbeat": {"status": "stale"}})),
            ["heartbeat:delivery"]
        );
        // A topic that refused the alerts, or phone alerts switched off, say nothing of the
        // internet.
        assert_eq!(
            ids(
                json!({"name_lookup": internet, "notifications": {"status": "fail", "reason": "refused"}})
            ),
            ["internet", "notifications:delivery"]
        );
        let off = json!({"status": "fail", "reason": "unreachable", "timer": {"active": false}});
        assert_eq!(
            ids(json!({"name_lookup": internet, "notifications": off})),
            ["internet"]
        );
        for fine in [name_lookup::WORKS, name_lookup::NOT_KNOWN] {
            assert!(ids(json!({"name_lookup": {"status": fine}})).is_empty());
        }
    }
    /// An expiry already past while Tailscale still says "Running" is a server signed out,
    /// not "runs out soon"; Go's zero time is no expiry at all; a Tailscale switched off or
    /// waiting for your approval is said too, since the phone can't reach the apps.
    #[test]
    fn a_tailscale_that_cannot_be_reached_says_what_to_do() {
        let now = 1_792_900_000.0;
        let shown = |status: Value| alerts(&json!({"tailscale": login_state(&status, now)}));
        let past = shown(json!({"BackendState":"Running",
            "Self":{"KeyExpiry":"2026-10-01T00:00:00Z","DNSName":"neko.tail1.ts.net."}}));
        assert_eq!(
            (past[0]["id"].as_str(), past[0]["level"].as_str()),
            (Some("tailscale:login"), Some("critical"))
        );
        let zero = json!({"BackendState":"Running","Self":{"KeyExpiry":"0001-01-01T00:00:00Z"}});
        assert_eq!(login_state(&zero, now)["days_left"], Value::Null);
        assert_eq!(shown(zero), json!([]));
        for (state, says) in [
            ("Stopped", "sudo tailscale up"),
            ("NeedsMachineAuth", "Approve"),
        ] {
            let off = shown(json!({"BackendState":state,"Self":{"DNSName":"neko.tail1.ts.net."}}));
            assert_eq!(off[0]["id"], "tailscale:off", "{state}");
            assert!(text(&off[0]["detail"]).contains(says), "{state}: {off}");
        }
    }
    /// Said while the owner has not chosen, and gone once they have: never with nobody else
    /// in the network, nor for a dashboard without a Tailscale address.
    #[test]
    fn the_owner_is_told_that_others_can_no_longer_see_the_dashboard() {
        let status = crate::owner::tests::server();
        let shown = |cfg: Value, status: &Value| {
            alerts(
                &json!({"tailscale": {"state": "Running", "owner_choice": owner_choice(&cfg, status)}}),
            )
        };
        let told = shown(json!({}), &status);
        assert_eq!(told[0]["id"], OWNER_CHOICE);
        assert_eq!(told[0]["title"], "The dashboard now opens only for you");
        for chosen in [json!([]), json!(["sam@example.com"])] {
            let cfg = json!({"dashboard": {"owners": chosen}});
            assert_eq!(shown(cfg, &status), json!([]));
        }
        let local = json!({"dashboard": {"remote": false}});
        assert_eq!(shown(local, &status), json!([]));
        assert_eq!(
            shown(json!({}), &json!({"BackendState": "Running"})),
            json!([])
        );
        let mut tagged = status;
        tagged["Self"]["Tags"] = json!(["tag:server"]);
        let told = shown(json!({}), &tagged);
        assert_eq!(
            told[0]["title"],
            "The dashboard opens only on the server itself"
        );
    }
    #[test]
    fn a_tailscale_sign_in_that_runs_out_is_told() {
        let now = 1_792_900_000.0;
        let signed_out = login_state(
            &json!({"BackendState":"NeedsLogin","Self":{"DNSName":"neko.tail1.ts.net."}}),
            now,
        );
        let shown = alerts(&json!({"tailscale": signed_out}));
        assert_eq!(shown[0]["id"], "tailscale:login");
        assert_eq!(shown[0]["level"], "critical");
        // A server signed in before, whose sign-in ran out, is told so; one never signed in
        // is told it is a setup step still to do.
        let expired = login_state(
            &json!({"BackendState":"NeedsLogin","Self":{"DNSName":"neko.tail1.ts.net.","TailscaleIPs":["100.64.0.1"]}}),
            now,
        );
        let shown = alerts(&json!({"tailscale": expired}));
        assert_eq!(
            (shown[0]["level"].as_str(), shown[0]["title"].as_str()),
            (
                Some("critical"),
                Some("Phone access stopped: Tailscale is signed out")
            )
        );
        let never = login_state(
            &json!({"BackendState":"NeedsLogin","Self":{"UserID":0,"DNSName":"","TailscaleIPs":null}}),
            now,
        );
        let shown = alerts(&json!({"tailscale": never}));
        assert_eq!(
            (shown[0]["level"].as_str(), shown[0]["title"].as_str()),
            (Some("warning"), Some("Phone access is not set up"))
        );
        // The phone's words for both are true for both: never "signed out" to a server
        // that was never signed in.
        let phone = crate::notify::label_of("tailscale:login").unwrap();
        assert!(
            !phone.contains("signed out") && phone.contains("sign-in"),
            "{phone}"
        );
        let soon = login_state(
            &json!({"BackendState":"Running","Self":{"KeyExpiry":"2026-10-30T00:00:00Z"}}),
            now,
        );
        assert_eq!(
            alerts(&json!({"tailscale": soon}))[0]["id"],
            "tailscale:expiry"
        );
        // Expiry switched off (no KeyExpiry), or far away: nothing to say.
        for status in [
            json!({"BackendState":"Running","Self":{}}),
            json!({"BackendState":"Running","Self":{"KeyExpiry":"2027-06-01T00:00:00Z"}}),
        ] {
            assert_eq!(
                alerts(&json!({"tailscale": login_state(&status, now)})),
                json!([])
            );
        }
        assert_eq!(alerts(&json!({"tailscale": null})), json!([]));
    }
    #[test]
    fn the_restore_answers_follow_setups_rule() {
        let cases: Value =
            serde_json::from_str(include_str!("../../tests/fixtures/restore_said_cases.json"))
                .unwrap();
        for case in cases.as_array().unwrap() {
            let checklist = match &case["checklist"] {
                Value::Null => json!({}),
                rows => json!({"manual": rows}),
            };
            let person = match &case["person"] {
                Value::Null => json!({}),
                tests => json!({"tests": tests}),
            };
            let said = restore_said(&checklist, &person);
            let test = case["test"].as_str().unwrap();
            assert_eq!(said[test], case["expected"], "{}", case["name"]);
        }
    }

    #[test]
    fn each_backup_names_the_restore_tests_of_what_it_holds() {
        let cloud_only = json!({"photos":{"deploy_immich":false},"nextcloud":{"enabled":true}});
        assert_eq!(
            restore_tests(&cloud_only, "external"),
            json!(["cloud_restore"])
        );
        let both = json!({"photos":{"deploy_immich":true},"nextcloud":{"enabled":true}});
        assert_eq!(
            restore_tests(&both, "external"),
            json!(["independent_restore", "cloud_restore"])
        );
        assert_eq!(restore_tests(&both, "music"), json!(["music_restore"]));
        assert_eq!(restore_tests(&both, "maintenance"), json!([]));
        for key in [
            "independent_restore",
            "cloud_restore",
            "music_restore",
            "app_restore",
            "host_restore",
        ] {
            assert!(manual(key).is_some(), "{key}");
        }
    }
    #[test]
    fn the_music_backup_is_off_only_when_setup_says_it_does_not_run() {
        let off = json!({"music": {"backup_enabled": false}});
        assert_eq!(
            retired(&off, "music"),
            Some("Off, because the music backup is turned off in your settings")
        );
        // Setup answers for all of it: the switch, a drive of its own, the person's folders
        // (tests/test_music_coverage.py).
        let runs = json!({"music": {"backup_enabled": true}, "locations": {"music": "media"}});
        assert_eq!(retired(&runs, "music"), None);
        let no_music = json!({"music": {"backup_enabled": false}, "media_apps": {"music": false}});
        assert_eq!(
            retired(&no_music, "music"),
            Some("Off, because Music (Navidrome) is not set up")
        );
    }
    #[test]
    fn a_monthly_record_left_for_hours_is_said_on_its_row() {
        let dir =
            crate::testkit::temp_dir().join(format!("neko-stuck-night-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let record = dir.join("maintenance-resume.json");
        fs::write(&record, r#"{"kind": "audit", "phase": "restoring"}"#).unwrap();
        let written = modified_at(&record).unwrap();
        // Fresh: a night at work, not stuck.
        assert_eq!(
            unfinished_night(&record, "maintenance", written + 60.0, false),
            None
        );
        let later = written + 5.0 * 3600.0;
        // A check still at work (its job running) is not stuck, however long its step takes.
        assert_eq!(unfinished_night(&record, "maintenance", later, true), None);
        let said = unfinished_night(&record, "maintenance", later, false).unwrap();
        assert!(
            said.starts_with("The monthly check stopped half way"),
            "{said}"
        );
        assert!(said.contains("\"restoring\", 5 hours ago"), "{said}");
        assert!(said.contains("nightly backups and setup wait"), "{said}");
        // Said on the monthly check's row only; an update night's on the updates row.
        assert_eq!(unfinished_night(&record, "updates", later, false), None);
        fs::write(&record, r#"{"kind": "update", "phase": "updating"}"#).unwrap();
        let said = unfinished_night(
            &record,
            "updates",
            modified_at(&record).unwrap() + 5.0 * 3600.0,
            false,
        );
        assert!(said
            .unwrap()
            .starts_with("The update night stopped half way"));
        // No record: nothing to say.
        assert_eq!(
            unfinished_night(&dir.join("none.json"), "maintenance", later, false),
            None
        );
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_restart_done_since_the_system_updates_is_asked_for_no_more() {
        let report = |missing: Value| {
            json!({"status": "partial", "finished_at": 100.0, "last_partial": 100.0,
                "last_success": 10.0, "missing": missing})
        };
        let later = "the computer needs a restart to finish them, but it was not restarted";
        // Started again since: the restart lines go, and nothing else left reads as passed.
        let mut saved = report(json!([later]));
        restart_done(&mut saved, 200.0);
        assert_eq!(
            (&saved["status"], &saved["last_success"]),
            (&json!("pass"), &json!(100.0))
        );
        let down = "Not running again after the system updates: jellyfin";
        let mut saved = report(json!([later, down]));
        restart_done(&mut saved, 200.0);
        assert_eq!(
            (&saved["status"], &saved["missing"]),
            (&json!("partial"), &json!([down]))
        );
        // Not started again since: the report stands.
        let mut saved = report(json!([later]));
        restart_done(&mut saved, 50.0);
        assert_eq!(saved, report(json!([later])));
        // A report that names its restart lines is read by that, whatever their words.
        let mut saved = report(json!(["Reworded", down]));
        saved["restart_lines"] = json!(["Reworded"]);
        restart_done(&mut saved, 200.0);
        assert_eq!(saved["missing"], json!([down]));
        let mut saved = report(json!([later]));
        saved["restart_lines"] = json!([]);
        restart_done(&mut saved, 200.0);
        assert_eq!(saved["missing"], json!([later]));
    }
    #[test]
    fn jobs_of_a_switched_off_app_are_retired_not_overdue() {
        let both = json!({"photos":{"deploy_immich":true},"nextcloud":{"enabled":true}});
        for key in ["music", "archive", "database", "external", "host"] {
            assert_eq!(retired(&both, key), None, "{key}");
        }
        let cloud_only = json!({"photos":{"deploy_immich":false},"nextcloud":{"enabled":true}});
        assert!(retired(&cloud_only, "archive").is_some());
        assert!(retired(&cloud_only, "database").is_some());
        assert_eq!(retired(&cloud_only, "external"), None);
        // "None for now" for the offline backup (setup's storage page): off by choice,
        // until a drive is chosen after all.
        let no_usb = json!({"photos":{"deploy_immich":true,"external_backup_wanted":false},
            "nextcloud":{"enabled":true}});
        assert!(retired(&no_usb, "external").is_some());
        let usb_after_all = json!({"photos":{"deploy_immich":true,"external_backup_wanted":false,
            "external_backup_uuid":"cccc-3333"},"nextcloud":{"enabled":true}});
        assert_eq!(retired(&usb_after_all, "external"), None);
        // Each kind of system update is switched off on its own.
        let weekly_off = json!({"maintenance":{"security_updates":false}});
        assert!(retired(&weekly_off, "system_updates").is_some());
        assert_eq!(retired(&weekly_off, "system_updates_monthly"), None);
        let monthly_off = json!({"maintenance":{"system_updates_monthly":false}});
        assert!(retired(&monthly_off, "system_updates_monthly").is_some());
        assert_eq!(retired(&monthly_off, "system_updates"), None);
        // The password list and the app settings are copied without either.
        let neither = json!({"photos":{"deploy_immich":false},"music":{"backup_enabled":false}});
        assert_eq!(retired(&neither, "external"), None);
        // The system updates expected by default: their last failure is an alert.
        for key in ["system_updates", "system_updates_monthly"] {
            assert_eq!(retired(&both, key), None, "{key}");
        }
        assert!(retired(&neither, "music").is_some());
        assert_eq!(retired(&neither, "applications"), None);
        // The media apps left out: their backups are off, the others expected.
        let no_media = json!({"media_apps":{"wanted":false},"photos":{"deploy_immich":true},
            "nextcloud":{"enabled":true}});
        for key in ["music", "archive", "database"] {
            assert!(retired(&no_media, key).is_some(), "{key}");
        }
        // The nightly app backup goes on for Nextcloud; off with it off too.
        for key in ["applications", "external", "host"] {
            assert_eq!(retired(&no_media, key), None, "{key}");
        }
        let mut no_cloud = no_media.clone();
        no_cloud["nextcloud"]["enabled"] = json!(false);
        assert_eq!(
            retired(&no_cloud, "applications"),
            Some("Off, because neither the media apps nor Nextcloud is set up")
        );
        // One group off: only that group's backups are off.
        let apps = json!(["jellyfin", "navidrome"]);
        let no_music = json!({"media_apps":{"music":false},"media":{"services":apps},
            "photos":{"deploy_immich":true}});
        assert!(retired(&no_music, "music").is_some());
        for key in ["applications", "archive", "database"] {
            assert_eq!(retired(&no_music, key), None, "{key}");
        }
        let photos_only = json!({"media_apps":{"movies":false,"music":false},
            "media":{"services":apps},"photos":{"deploy_immich":true}});
        assert!(retired(&photos_only, "music").is_some());
        for key in ["applications", "archive", "database", "external"] {
            assert_eq!(retired(&photos_only, key), None, "{key}");
        }
    }
    #[test]
    fn a_wanted_schedule_that_stopped_is_flagged() {
        let on = json!({"installed":true,"active":true});
        let off = json!({"installed":true,"active":false});
        let gone = json!({"installed":false,"active":false});
        assert_eq!(schedule_stopped(&on, true, true), None);
        assert!(schedule_stopped(&off, true, false).is_some());
        assert!(schedule_stopped(&gone, true, true).is_some());
        // Never set up yet, or systemd could not be asked: no evidence.
        assert_eq!(schedule_stopped(&gone, true, false), None);
        assert_eq!(schedule_stopped(&off, false, true), None);
        // The upgrade has no schedule to lose.
        assert!(scheduled("applications") && !scheduled("upgrade"));
        assert_eq!(schedule_stopped(&gone, scheduled("upgrade"), true), None);
    }
    #[test]
    fn a_run_cut_off_by_a_restart_is_not_running() {
        let now = 10_000.0;
        assert!(cut_off(
            "LoadState=loaded\nActiveState=inactive\n",
            Some(now - 600.0),
            now
        ));
        assert!(cut_off("ActiveState=failed\n", None, now));
        assert!(!cut_off("ActiveState=active\n", Some(now - 600.0), now));
        assert!(!cut_off("ActiveState=activating\n", Some(now - 600.0), now));
        // Just finished: its report is about to be rewritten.
        assert!(!cut_off("ActiveState=inactive\n", Some(now - 30.0), now));
        // systemctl could not be asked: no evidence either way.
        assert!(!cut_off("", Some(now - 600.0), now));
    }
    #[test]
    fn the_system_updates_and_update_now_are_asked_about_the_services_they_run_as() {
        // Each job in the list names a unit; "Update now" runs as another service, which
        // is asked about before a run is said to be cut off. Each kind of system updates
        // is its own service.
        let named = |key: &str| JOBS.iter().find(|j| j.0 == key).unwrap().2;
        assert_eq!(named("system_updates"), "nekoserver-system-update@security");
        assert_eq!(
            named("system_updates_monthly"),
            "nekoserver-system-update@all"
        );
        assert!(runs_also_as(named("system_updates_monthly")).is_empty());
        assert_eq!(
            runs_also_as(named("updates")),
            ["nekoserver-update-now@*.service"]
        );
        assert!(runs_also_as(named("applications")).is_empty());
        // The names the jobs really start under.
        let system = include_str!("system_update.rs");
        assert!(system.contains(r#""nekoserver-system-update@{}.service""#));
        assert!(system.contains(r#"Kind::All => "system_updates_monthly""#));
        let control = include_str!("control.rs");
        assert!(control.contains("nekoserver-update-now@"));
    }
    #[test]
    fn update_now_that_failed_before_its_report_is_seen() {
        // Update now ended 100 s ago (1000 s after boot, uptime 1100 s) and wrote no
        // report: the weekly updates' report is an hour old.
        let failed = "LoadState=loaded\nActiveState=failed\nResult=exit-code\nExecMainStatus=1\nExecMainExitTimestampMonotonic=1000000000\n";
        let unit = "nekoserver-update-now@jellyfin:0123abcd";
        let why = failed_since(unit, failed, Some(3600.0), Some(1100.0)).unwrap();
        assert!(
            why.contains("systemctl status nekoserver-update-now@jellyfin:0123abcd.service"),
            "{why}"
        );
        // A report written since (a later run): that report counts.
        assert!(failed_since(unit, failed, Some(50.0), Some(1100.0)).is_none());
        // The weekly updates' row asks those services when its own did not fail.
        let source = include_str!("collect.rs");
        assert!(source.contains(
            "service_failure(unit, &service).or_else(|| failed_elsewhere(unit, finished, now))"
        ));
    }
    #[test]
    fn a_drive_full_for_the_apps_reads_full() {
        // 1000 blocks, 50 free but all of them kept for the system (ext4's reserve).
        let (total, used) = space(1000, 50, 0, 4096).unwrap();
        assert_eq!((total, used), (950 * 4096, 950 * 4096));
        // Half used, the reserve not counted as free space.
        assert_eq!(space(1000, 550, 500, 1).unwrap(), (950, 450));
        assert!(space(10, 20, 0, 1).is_none());
    }
    #[test]
    fn a_backup_worker_that_never_started_is_a_failure() {
        let unit = "nekoserver-app-backup";
        // systemd could not run the program at all: no report, but the service says so.
        let why = service_failure(
            unit,
            "LoadState=loaded\nActiveState=failed\nResult=exit-code\nExecMainStatus=203\n",
        )
        .unwrap();
        assert!(why.contains("exit-code, exit 203"), "{why}");
        assert!(why.contains("systemctl status nekoserver-app-backup.service"));
        assert!(service_failure(
            unit,
            "LoadState=loaded\nActiveState=inactive\nResult=start-limit-hit\nExecMainStatus=0\n"
        )
        .unwrap()
        .contains("start-limit-hit)"));
        // A clean or running service, or one that isn't installed, says nothing.
        for show in [
            "LoadState=loaded\nActiveState=inactive\nResult=success\nExecMainStatus=0\n",
            "LoadState=loaded\nActiveState=activating\nResult=exit-code\n",
            "LoadState=not-found\nActiveState=inactive\nResult=success\n",
            "",
        ] {
            assert!(service_failure(unit, show).is_none(), "{show}");
        }
    }
    #[test]
    fn a_backup_that_never_succeeded_becomes_overdue_after_a_grace_day() {
        let day = 86400.0;
        let now = 100.0 * day;
        // Set up yesterday with a daily schedule: not overdue yet.
        assert!(!first_overdue(None, Some(now - day), now, day));
        // Set up three days ago and never successful: overdue.
        assert!(first_overdue(None, Some(now - 3.0 * day), now, day));
        // No schedule on this server: nothing is due.
        assert!(!first_overdue(None, None, now, day));
        // With a success, only its age counts.
        assert!(!first_overdue(
            Some(now - 0.5 * day),
            Some(now - 30.0 * day),
            now,
            day
        ));
        assert!(first_overdue(Some(now - 2.0 * day), None, now, day));
    }
    /// Weekly updates on Wednesdays: the night of Wed 1 July is the monthly check's, so the
    /// updates run on 24 June and 8 July. On 3 July the job is not overdue, though more than
    /// its 9 days have passed.
    #[test]
    fn a_week_the_schedule_leaves_out_is_not_overdue() {
        let day = 86400.0;
        let june_24 = 1_782_268_200.0; // Wed 24 June 2026, 02:30 UTC
        let (july_3, july_8) = (june_24 + 9.5 * day, june_24 + 14.0 * day);
        let max = 777600.0; // the weekly updates' allowance (JOBS)
        let next = |at: f64| json!({"next_run_at": at});
        let ran = Some(june_24);
        assert!(!job_overdue(true, ran, None, &next(july_8), july_3, max));
        // Two weeks left out (8 July missed too) is overdue, as is a schedule not known.
        let (july_10, july_15) = (june_24 + 16.0 * day, june_24 + 21.0 * day);
        assert!(job_overdue(true, ran, None, &next(july_15), july_10, max));
        assert!(job_overdue(true, ran, None, &json!({}), july_3, max));
        // A next run that is already past (the timer did not move on) proves nothing.
        assert!(job_overdue(
            true,
            ran,
            None,
            &next(july_3 - 60.0),
            july_3,
            max
        ));
        // A job that is not weekly keeps its own allowance.
        assert!(job_overdue(false, ran, None, &next(july_8), july_3, max));
    }
    /// Set up on Thu 25 June 2026, the weekly updates' first night (Wed 1 July) is the
    /// monthly check's, so their first run is on 8 July. Before then the job is not "needs
    /// attention: no successful run since it was set up".
    #[test]
    fn a_first_week_the_schedule_leaves_out_is_not_overdue() {
        let day = 86400.0;
        let june_24 = 1_782_268_200.0; // Wed 24 June 2026, 02:30 UTC
        let installed = Some(june_24 + 1.5 * day); // Thu 25 June, in the afternoon
        let (july_6, july_8) = (june_24 + 12.0 * day, june_24 + 14.0 * day);
        let max = 777600.0; // the weekly updates' allowance (JOBS)
        let next = |at: f64| json!({"next_run_at": at});
        assert!(!job_overdue(
            true,
            None,
            installed,
            &next(july_8),
            july_6,
            max
        ));
        // Its first run on 8 July did not succeed either (next one 15 July): overdue.
        let july_10 = june_24 + 16.0 * day;
        assert!(job_overdue(
            true,
            None,
            installed,
            &next(july_8 + 7.0 * day),
            july_10,
            max
        ));
        // A job that is not weekly keeps its own allowance.
        assert!(job_overdue(
            false,
            None,
            installed,
            &next(july_8),
            july_6,
            max
        ));
    }
    #[test]
    fn a_check_that_could_not_run_since_the_last_report_makes_it_stale() {
        // The hourly check's early errors (a drive refused, its lock, broken settings) write
        // no report, so the last PASS must not stay "current".
        let failed = "LoadState=loaded\nActiveState=failed\nResult=exit-code\nExecMainStatus=1\nExecMainExitTimestampMonotonic=1000000000\n";
        // The service ended 100 s ago (1000 s after boot, uptime 1100 s); the report is an hour old.
        let why = check_failed_since(failed, Some(3600.0), Some(1100.0)).unwrap();
        assert!(why.contains("It couldn't run (exit-code, exit 1)"), "{why}");
        // No report at all: the failure still counts.
        assert!(check_failed_since(failed, None, Some(1100.0)).is_some());
        // A report written after the failure (50 s old): current.
        assert!(check_failed_since(failed, Some(50.0), Some(1100.0)).is_none());
        // Exit 2 and 3 come after a written report (fail / needs_setup): not a failure to run.
        let found = failed.replace("ExecMainStatus=1", "ExecMainStatus=2");
        assert!(check_failed_since(&found, Some(3600.0), Some(1100.0)).is_none());
        let found = failed.replace("ExecMainStatus=1", "ExecMainStatus=3");
        assert!(check_failed_since(&found, Some(3600.0), Some(1100.0)).is_none());
        // A run that worked, or one still at work: nothing.
        let fine = "LoadState=loaded\nActiveState=inactive\nResult=success\nExecMainStatus=0\nExecMainExitTimestampMonotonic=1000000000\n";
        assert!(check_failed_since(fine, Some(3600.0), Some(1100.0)).is_none());
        let busy = failed.replace("ActiveState=failed", "ActiveState=activating");
        assert!(check_failed_since(&busy, Some(3600.0), Some(1100.0)).is_none());
        // Without the uptime the exit time can't be placed: nothing is claimed.
        assert!(check_failed_since(failed, Some(3600.0), None).is_none());
        // The dashboard's media block carries the reason.
        let shown = media(Some(&MediaReport {
            saved: json!({}),
            age: Some(3600.0),
            status: "stale",
            reason: Some(why.clone()),
        }));
        assert_eq!(shown["status"], "stale");
        assert_eq!(shown["reason"], why);
    }
    #[test]
    fn an_app_check_older_than_the_apps_last_start_says_nothing() {
        let report = |age: f64, http: Value| MediaReport {
            saved: json!({"services": {"jellyfin": {"container": "running", "http_status": http}}}),
            age: Some(age),
            status: "current",
            reason: None,
        };
        // Checked 30 minutes ago and failed; the app has been up for 2 hours: that's it.
        assert_eq!(
            responding(Some(&report(1800.0, Value::Null)), "jellyfin", Some(7200.0)),
            json!(false)
        );
        assert_eq!(
            responding(Some(&report(1800.0, json!(200))), "jellyfin", Some(7200.0)),
            json!(true)
        );
        // Restarted 2 minutes ago (from the dashboard, say): the old failure no longer applies.
        assert_eq!(
            responding(Some(&report(1800.0, Value::Null)), "jellyfin", Some(120.0)),
            Value::Null
        );
        // Not running at the check, or no current check: unknown.
        assert_eq!(
            responding(Some(&report(60.0, Value::Null)), "immich", Some(7200.0)),
            Value::Null
        );
        assert_eq!(responding(None, "jellyfin", Some(7200.0)), Value::Null);
        // Up 5 min 59 s (Docker says "Up 5 minutes"); the failed check was 5 min 30 s ago,
        // after the start: it counts.
        assert_eq!(
            responding(Some(&report(330.0, Value::Null)), "jellyfin", Some(359.0)),
            json!(false)
        );
        let starts = started_at(
            "abc123 2026-10-22T12:00:01.123456789Z\nnever 0001-01-01T00:00:00Z\nbad not-a-time\n",
        );
        assert_eq!(starts, [("abc123".to_string(), 1792670401.123)]);
    }
    #[test]
    fn docker_stats_become_per_app_usage() {
        assert_eq!(docker_size("512MiB"), Some(536870912.0));
        assert_eq!(docker_size("1.5GiB"), Some(1610612736.0));
        assert_eq!(docker_size("800kB"), Some(800000.0));
        assert_eq!(docker_size("lots"), None);
        let rows = docker_stats("{\"ID\":\"0123456789abcdef\",\"CPUPerc\":\"12.50%\",\"MemUsage\":\"256MiB / 7.6GiB\"}\nnot json\n{\"ID\":\"short\",\"CPUPerc\":\"1%\",\"MemUsage\":\"1MiB / 1GiB\"}");
        assert_eq!(rows.len(), 1);
        assert_eq!(rows["0123456789ab"], (12.5, 268435456.0));
        let labels = [(
            "com.docker.compose.project".to_string(),
            "neko-immich".to_string(),
        )]
        .into_iter()
        .collect();
        assert_eq!(app_of(&labels), Some("immich"));
        let other = [(
            "com.docker.compose.project".to_string(),
            "someone-else".to_string(),
        )]
        .into_iter()
        .collect();
        assert_eq!(app_of(&other), None);
    }
    #[test]
    fn an_aliased_unit_is_listed_once() {
        // Debian: smb.service is a link to smbd.service, so both names answer as smbd.
        let block =
            "Id=smbd.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=inactive";
        let units = parse_startup(&format!("{block}\n\n{block}"));
        assert_eq!(units.len(), 1);
        assert_eq!(units[0]["unit"], "smbd.service");
    }
    #[test]
    fn nvidia_rows_and_startup_units_are_read() {
        let gpus = parse_nvidia(
            "00000000:01:00.0, NVIDIA GeForce RTX 4060, 23, 1024, 8188\nbroken line\n",
        );
        assert_eq!(gpus.len(), 1);
        assert_eq!(gpus[0]["percent"], 23.0);
        assert_eq!(gpus[0]["memory_used"], 1073741824.0);
        let units = parse_startup("Id=docker.service\nLoadState=loaded\nUnitFileState=disabled\nActiveState=active\n\nId=tailscaled.service\nLoadState=not-found\nUnitFileState=\nActiveState=inactive\n\nId=nekoserver-dashboard.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=active");
        assert_eq!(
            units.len(),
            2,
            "uninstalled units are not listed: {units:?}"
        );
        assert_eq!(units[0]["enabled"], false);
        assert_eq!(units[1]["name"], "This dashboard");
        let shown = alerts(&json!({ "startup": units }));
        let row = shown
            .as_array()
            .unwrap()
            .iter()
            .find(|a| a["id"] == "startup:docker.service")
            .unwrap();
        assert_eq!(row["title"], "Apps (Docker) won't start after a restart");
        // The dashboard resting until its listening socket starts it is running; with its
        // socket stopped too, it is not.
        let resting = |socket: &str| {
            parse_startup(&format!("Id=nekoserver-dashboard.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=inactive\nTriggeredBy=nekoserver-dashboard.socket\n\nId=nekoserver-dashboard.socket\nLoadState=loaded\nUnitFileState=enabled\nActiveState={socket}"))
        };
        assert_eq!(resting("active")[0]["active"], "active");
        assert_eq!(
            resting("active").len(),
            1,
            "the socket itself is not listed"
        );
        let shown = alerts(&json!({ "startup": resting("inactive") }));
        assert!(shown
            .as_array()
            .unwrap()
            .iter()
            .any(|a| a["id"] == "startup:nekoserver-dashboard.service:failed"));
        // The control service whose start is still queued behind Docker at boot is
        // starting, not "not running"; with no start queued, it is not running.
        let control = |job: &str| {
            let units = parse_startup(&format!("Id=nekoserver-control.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=inactive\nJob={job}"));
            alerts(&json!({ "startup": units }))[0]["title"].clone()
        };
        assert_eq!(control("2041"), Value::Null);
        assert_eq!(control(""), "Fan & light control is not running");
        // Enabled but failed is not healthy; a finished one-shot is.
        let units = parse_startup("Id=smb.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=failed\n\nId=nekoserver-app-resume.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=inactive");
        let shown = alerts(&json!({ "startup": units }));
        let ids = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a["id"].as_str().unwrap().to_string())
            .collect::<Vec<_>>();
        assert_eq!(ids, ["startup:smb.service:failed"]);
        assert_eq!(shown[0]["level"], "critical");
        assert_eq!(
            shown[0]["title"],
            "Shared folders (Samba) stopped with an error"
        );
    }
    /// The home network gateway starts by itself (drive return starts it with Docker and
    /// Samba), so it is in Starts by itself: one that gave up after a refused start check
    /// shows on the dashboard.
    #[test]
    fn every_service_kept_on_the_drives_is_in_starts_by_itself() {
        for unit in crate::drive_return::SERVICES {
            assert!(STARTUP.iter().any(|(u, _)| *u == unit), "{unit}");
        }
        let failed = parse_startup("Id=nekoserver-gateway-lan.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState=failed");
        let shown = alerts(&json!({ "startup": failed }));
        assert_eq!(
            shown[0]["id"],
            "startup:nekoserver-gateway-lan.service:failed"
        );
        assert_eq!(
            shown[0]["title"],
            "Home network gateway (HTTPS) stopped with an error"
        );
        // It stays stopped after giving up; the alert says so and how to start it.
        let said = shown[0]["detail"].as_str().unwrap_or_default().to_string()
            + shown[0]["action"].as_str().unwrap_or_default();
        assert!(
            said.contains("stays stopped until a drive is connected again"),
            "{said}"
        );
        assert!(
            said.contains(
                "sudo systemctl reset-failed nekoserver-gateway-lan.service && sudo systemctl start nekoserver-gateway-lan.service"
            ),
            "{said}"
        );
    }
    #[test]
    fn a_missing_backup_key_is_an_alert_once_the_monthly_schedule_exists() {
        let monthly = |installed: bool| json!([{"id":"maintenance","name":"Monthly maintenance","status":"pass","timer":{"installed":installed}}]);
        let shown = alerts(&json!({"backups": monthly(true), "backup_key": false}));
        let ids: Vec<&str> = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a["id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, ["backup-key"]);
        assert!(shown[0]["detail"]
            .as_str()
            .unwrap()
            .contains("backup_secrets.py --setup"));
        assert!(
            alerts(&json!({"backups": monthly(true), "backup_key": true}))
                .as_array()
                .unwrap()
                .is_empty()
        );
        // No monthly schedule yet, or the key's state not reported: nothing.
        assert!(
            alerts(&json!({"backups": monthly(false), "backup_key": false}))
                .as_array()
                .unwrap()
                .is_empty()
        );
        assert!(alerts(&json!({"backups": monthly(true)}))
            .as_array()
            .unwrap()
            .is_empty());
    }
    #[test]
    fn damaged_backup_copies_reach_the_dashboard_and_raise_an_alert() {
        let data = crate::testkit::temp_dir()
            .join(format!("neko-collect-integrity-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&data);
        let report = crate::backup::Integrity {
            unverified: 7,
            damaged: vec!["upload/u/b.jpg".into()],
            ..Default::default()
        };
        crate::backup::save_integrity(&data, "usb_photos", &report, crate::backup::Check::Full)
            .unwrap();
        crate::backup::save_integrity(
            &data,
            "archive",
            &Default::default(),
            crate::backup::Check::Full,
        )
        .unwrap();
        let rows = integrity(&data, true, None, &json!({}));
        assert_eq!(rows.as_array().unwrap().len(), 2);
        let usb = rows
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["id"] == "usb_photos")
            .unwrap();
        assert_eq!(
            (usb["damaged"].as_u64(), usb["unverified"].as_u64()),
            (Some(1), Some(7))
        );
        let shown = alerts(&json!({"integrity": rows}));
        let shown = shown.as_array().unwrap();
        assert_eq!(shown.len(), 1);
        assert_eq!(shown[0]["level"], "critical");
        assert!(!shown[0].to_string().contains("b.jpg"), "{}", shown[0]);
        assert!(text(&shown[0]["detail"])
            .contains("choose \"Check or repair a drive\", then \"Fix damaged backup copies\""));
        let _ = std::fs::remove_dir_all(data);
    }
    #[test]
    fn major_updates_found_by_the_daily_check_are_alerted() {
        let root = crate::testkit::temp_dir().join(format!("neko-updates-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let notes = root.join(crate::updates::FOLDER).join("notes");
        fs::create_dir_all(&notes).unwrap();
        fs::write(
            notes.join("nextcloud-major-pending.json"),
            r#"{"status":"manual_major_upgrade_required","current":"31","available":"32"}"#,
        )
        .unwrap();
        // The check writes its notes again each time: a notice it no longer finds is gone.
        let cfg = json!({"data_mount": root.to_string_lossy()});
        let found = updates(&cfg, true);
        assert_eq!(found.as_array().unwrap().len(), 1);
        assert_eq!(found[0]["app"], "nextcloud");
        let shown = alerts(&json!({ "updates": found }));
        assert!(text(&shown[0]["title"]).contains("Nextcloud 32 is available"));
        assert_eq!(updates(&cfg, false), json!([]));
        let _ = fs::remove_dir_all(root);
    }
    /// A new major version of any other app waits for you, so it is said, as Immich's and
    /// Nextcloud's are, until you choose a version for that app.
    #[test]
    fn a_new_major_version_waiting_for_you_is_alerted() {
        let row = |version: &str, major: bool, approved: bool, seen: f64| json!({"version": version, "major": major, "approved": approved, "first_seen": seen});
        let waiting = json!({"apps": [
            {"app": "sonarr", "installed": "4.0.20.3014-ls9",
                "waiting": [row("4.0.21.1-ls10", false, false, 1.0), row("5.0.1.1-ls1", true, false, 2.0)]},
            {"app": "radarr", "installed": "7.0.3", "waiting": [row("8.0.0", true, true, 1.0)]},
            {"app": "lidarr", "installed": "3.1.6", "waiting": [row("3.1.7", false, false, 1.0)]},
        ]});
        let held = held_majors(&waiting);
        assert_eq!(held.len(), 1, "{held:?}");
        let shown = alerts(&json!({ "updates": held }));
        assert_eq!(
            text(&shown[0]["title"]),
            "Sonarr 5.0.1.1-ls1 is available (you have 4.0.20.3014-ls9)"
        );
        assert!(text(&shown[0]["detail"]).contains("only when you choose it"));
    }
    /// The weekly copy's missing USB drive, said whole on the dashboard: what to do if
    /// the drive was replaced is its last sentence.
    #[test]
    fn a_missing_usb_drive_is_shown_whole() {
        let saved =
            json!({"stage": "checking the USB backup drive", "reason": crate::backup::USB_MISSING});
        assert_eq!(
            failure_reason(&saved),
            format!(
                "It failed at this step: checking the USB backup drive. Reason: {}",
                crate::backup::USB_MISSING
            )
        );
    }
    /// A server switched off at the wall every night: the nightly backups catch up in the
    /// morning, but the monthly check and the update nights never make up a missed night,
    /// so their overdue alert says the server must be on at night.
    #[test]
    fn a_night_only_job_overdue_says_the_server_must_be_on_at_night() {
        // The reason itself: backups() also asks systemd about each timer, and on a PC
        // with systemd but without NekoServer's timers (the CI runner) every row says
        // "Its schedule is gone" first.
        for key in ["maintenance", "updates"] {
            for said in [
                "Its last successful run is too long ago",
                "It has not worked once since it was set up",
            ] {
                let reason = overdue_reason(key, said);
                assert!(reason.starts_with(said), "{reason}");
                assert!(reason.contains("switched off at night"), "{reason}");
            }
        }
        // A nightly backup catches up when the PC is on: no such advice.
        for key in ["applications", "archive", "external"] {
            assert_eq!(
                overdue_reason(key, "Its last successful run is too long ago"),
                "Its last successful run is too long ago"
            );
        }
    }
    /// A night without an app backup, because an app did not stop, says the step that failed
    /// and what follows, each only when it is known.
    #[test]
    fn an_app_that_did_not_stop_is_said_with_what_follows() {
        let data = crate::testkit::temp_dir().join(format!("neko-stop-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        let cfg = json!({"data_mount": data.to_string_lossy()});
        let now = 1_000_000.0;
        let said = |more: Value, timer: Value| {
            let mut saved = json!({"status": "fail", "started_at": now - 900.0,
                "finished_at": now - 100.0, "stage": "backing up the media apps",
                "reason": "Bazarr did not shut down cleanly: it ran out of memory"});
            for (key, value) in more.as_object().unwrap() {
                saved[key] = value.clone();
            }
            let report = data.join("reports/jobs/applications.json");
            fs::write(report, saved.to_string()).unwrap();
            let of = ("applications", "nekoserver-app-backup", 172800.0);
            let mut job = JobSeen::read(&cfg, (now, true, true), of, &Pause::none());
            job.timer = timer;
            job.verdict(now).1.unwrap()
        };
        let next = json!({"installed": true, "active": true, "next_run_at": now + 60_000.0});
        let off = json!({"installed": true, "active": false, "next_run_at": null});
        let failed = "It failed at this step: backing up the media apps. Reason: Bazarr did not shut down cleanly: it ran out of memory.";
        let id = json!({"reason_id": "app_not_stopped"});
        let started = json!({"reason_id": "app_not_stopped", "apps_started": true});
        assert_eq!(
            said(started.clone(), next.clone()),
            format!("{failed} The apps are running again, and the next backup is tried at its usual time.")
        );
        assert_eq!(
            said(started, off),
            format!("{failed} The apps are running again.")
        );
        assert_eq!(
            said(id, next.clone()),
            format!("{failed} The next backup is tried at its usual time.")
        );
        // A report of an earlier release has no id: it reads as it did.
        assert_eq!(said(json!({}), next), failed);
        let _ = fs::remove_dir_all(&data);
    }
    /// A job done in part every night (the settings backup with Steam open) is not
    /// overdue: the card keeps saying what was left out.
    #[test]
    fn a_job_done_in_part_each_night_is_not_overdue() {
        let data = crate::testkit::temp_dir().join(format!("neko-partial-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        let cfg = json!({"data_mount": data.to_string_lossy()});
        let now = 1_000_000.0;
        let saved = json!({"status": "partial", "last_success": 1.0, "last_partial": now - 100.0});
        fs::write(data.join("reports/jobs/host.json"), saved.to_string()).unwrap();
        let mut job = JobSeen::read(
            &cfg,
            (now, true, true),
            ("host", "nekoserver-host-backup", 172800.0),
            &Pause::none(),
        );
        assert!(!job.stale);
        // Its schedule on, whatever this computer's systemd has (none on CI: "gone").
        job.timer = json!({"installed": true, "active": true});
        assert_eq!(job.verdict(now).0, "partial");
        let _ = fs::remove_dir_all(&data);
    }
    /// The schedules a change to the drives stopped are paused, not off: a backup that worked
    /// is neither called overdue nor sent to setup, which the change would refuse. A schedule
    /// off for another reason still is, but the job is not called overdue for it.
    #[test]
    fn a_schedule_paused_by_a_change_to_the_drives_is_no_overdue_backup() {
        let data = crate::testkit::temp_dir().join(format!("neko-paused-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        let cfg = json!({"data_mount": data.to_string_lossy()});
        let now = 1_000_000.0;
        let saved = json!({"status": "pass", "last_success": now - 100.0});
        fs::write(
            data.join("reports/jobs/applications.json"),
            saved.to_string(),
        )
        .unwrap();
        let of = ("applications", "nekoserver-app-backup", 172800.0);
        let mut job = JobSeen::read(&cfg, (now, true, true), of, &Pause::none());
        job.timer = json!({"known": true, "installed": true, "active": false});
        job.paused = Some(PAUSED_BY_A_CHANGE);
        assert_eq!(
            job.verdict(now),
            ("pass", Some(PAUSED_BY_A_CHANGE.to_string()))
        );
        let mut row = json!({});
        job.mark(&mut row, "pass", None);
        assert_eq!(row["paused"], true);
        job.paused = None;
        let (state, reason) = job.verdict(now);
        assert_eq!(state, "stale");
        assert!(reason.unwrap().starts_with("Its schedule is off."));
        let off = json!({"status": "stale", "timer": job.timer});
        assert_eq!(job_state_title(&off, false), "{job}: its schedule is off");
        let late = json!({"status": "stale", "timer": {"known": true, "active": true}});
        assert_eq!(job_state_title(&late, false), "{job} is overdue");
        let _ = fs::remove_dir_all(&data);
    }
    /// The USB drive taken away: the weekly copy finds it missing. That is a warning that
    /// says what happened, not an urgent alert at 3 am repeated while it stays away; any
    /// other failure of the copy stays urgent.
    #[test]
    fn a_usb_drive_left_unplugged_is_a_warning_that_says_so() {
        let data = crate::testkit::temp_dir().join(format!("neko-usb-away-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        let cfg = json!({"data_mount": data.to_string_lossy(), "photos": {"external_backup_uuid": "0000dead-0000-4000-8000-00000000beef"}, "nextcloud": {"enabled": true}});
        let usb_said = |reason: &str, id: Option<&str>| {
            // As the weekly copy records a failure (backup.rs settled_report); releases up
            // to rc.13 saved no reason_id.
            let mut saved = json!({"status": "fail", "stage": "checking the USB backup drive", "reason": common::sanitize(reason), "started_at": 900.0});
            if let Some(id) = id {
                saved["reason_id"] = json!(id);
            }
            fs::write(data.join("reports/jobs/external.json"), saved.to_string()).unwrap();
            let rows = backups(&cfg, 1000.0, true, None);
            let row = rows
                .as_array()
                .unwrap()
                .iter()
                .find(|r| r["id"] == "external")
                .unwrap()
                .clone();
            let shown = alerts(&json!({ "backups": [row] }));
            shown[0].clone()
        };
        let usb = |reason: &str| usb_said(reason, None);
        // A report with the id is known by it, whatever its words.
        let away = usb_said("Reworded", Some("usb_missing"));
        assert_eq!(away["level"], "warning");
        let elsewhere = usb_said(crate::backup::USB_MISSING, Some("drive_missing"));
        assert_eq!(elsewhere["level"], "critical");
        // A report an older release saved: known by its frozen words.
        let away = usb(OLD_USB_MISSING);
        assert_eq!(away["level"], "warning");
        assert_eq!(
            away["title"],
            "Weekly USB copy: the USB backup drive was not connected"
        );
        assert!(text(&away["detail"]).contains("Plug it in"), "{away}");
        let other = usb("External filesystem mismatch");
        assert_eq!(other["level"], "critical");
        assert_eq!(other["title"], "Weekly USB copy failed");
        let _ = fs::remove_dir_all(&data);
    }
    #[test]
    fn failed_job_says_why_and_where() {
        assert_eq!(
            failure_reason(&json!({"stage":"copying photos and videos to the USB backup drive","reason":"Storage operation failed: mount exited with 32 (wrong fs type)"})),
            "It failed at this step: copying photos and videos to the USB backup drive. Reason: Storage operation failed: mount exited with 32 (wrong fs type)."
        );
        assert_eq!(
            failure_reason(&json!({})),
            "The last run failed. Its log shows why."
        );
    }
    #[test]
    fn partial_backup_is_a_warning_without_its_file_names() {
        let reason = partial_reason(
            &json!({"in_use":1,"unsupported_names":1,"files":["alice/open.docx","bob/a:b.txt"]}),
        );
        assert!(reason.starts_with("2 files were not copied"));
        // The names stay in the root-only job report: the status file is readable by all.
        assert!(
            !reason.contains("alice") && !reason.contains("bob"),
            "{reason}"
        );
        assert!(reason.contains("reports/jobs"), "{reason}");
        let db = partial_reason(
            &json!({"in_use":0,"unsupported_names":0,"files":[],"database":"The newest Immich database copy is 10 days old"}),
        );
        assert_eq!(db, "The newest Immich database copy is 10 days old.");
        let cloud = partial_reason(
            &json!({"in_use":0,"unsupported_names":0,"files":[],"source":"The Nextcloud files folder is missing, so Nextcloud was not copied"}),
        );
        assert_eq!(
            cloud,
            "The Nextcloud files folder is missing, so Nextcloud was not copied."
        );
        let shown = alerts(
            &json!({"backups":[{"id":"external","name":"USB backup","status":"partial","reason":reason}]}),
        );
        assert_eq!(shown[0]["level"], "warning");
        assert!(!text(&shown[0]["detail"]).contains("bob/a:b.txt"));
    }
    /// The internet down for a day: "run setup again" for alerts that did not reach the
    /// alert server could only fail too, so the page says to check the internet.
    #[test]
    fn phone_alerts_not_reaching_the_alert_server_point_at_the_internet() {
        let said = |reason: Value| {
            let shown = alerts(&json!({"notifications": {"status": "fail", "reason": reason}}));
            assert_eq!(shown[0]["id"], "notifications:delivery");
            text(&shown[0]["detail"]).to_string()
        };
        let offline = said(json!("unreachable"));
        assert!(
            offline.contains("Check that your router and internet connection work"),
            "{offline}"
        );
        assert!(offline.contains("sent automatically"), "{offline}");
        for refused in [json!("refused"), Value::Null] {
            let detail = said(refused);
            assert!(
                detail.contains("asks for the topic's address or access token again"),
                "{detail}"
            );
        }
    }
    /// A new router gave the PC another address at home: the home gateway and the shared
    /// folders stop answering while every service runs, so the page must say so.
    #[test]
    fn a_home_network_address_the_pc_no_longer_has_is_said() {
        let cfg = json!({"gateway": {"lan_ip": "192.168.1.20", "lan_cidr": "192.168.1.0/24"}});
        let on = |ip: &str| {
            json!([{"ifname": "enp3s0", "addr_info": [
                {"family": "inet", "scope": "global", "local": ip, "prefixlen": 24}
            ]}])
        };
        assert_eq!(home_network_status(&cfg, Some(&on("192.168.1.20"))), "ok");
        assert_eq!(
            home_network_status(&cfg, Some(&on("192.168.0.57"))),
            "moved"
        );
        assert_eq!(home_network_status(&cfg, None), "unknown");
        assert_eq!(home_network(&json!({})), json!({"status": "none"}));
        let shown =
            alerts(&json!({"home_network": {"status": "moved", "address": "192.168.1.20"}}));
        assert_eq!(shown[0]["id"], "home-network");
        let detail = text(&shown[0]["detail"]);
        assert!(detail.contains("192.168.1.20"), "{detail}");
        assert!(detail.contains("sudo bash install.sh"), "{detail}");
        for fine in ["ok", "unknown", "none"] {
            assert_eq!(
                alerts(&json!({"home_network": {"status": fine}})),
                json!([])
            );
        }
    }
    /// Setup for a new address did not work: one alert says so, with when it is tried again,
    /// instead of one for each of setup's two address steps.
    #[test]
    fn home_addresses_that_did_not_follow_are_one_alert() {
        let (old, new) = ("192.168.1.35", "192.168.31.11");
        let failed = Some((new.to_string(), 7200.0));
        let behind = not_followed("ok", new, Some(old.into()), failed.clone()).unwrap();
        assert_eq!(
            behind,
            json!({"status": NOT_FOLLOWED, "address": new, "retry_at": 7200.0})
        );
        // Failed before the new address was saved; and no note at all.
        assert_eq!(
            not_followed("moved", old, Some(old.into()), failed.clone()),
            Some(behind.clone())
        );
        let unnoted = not_followed("ok", new, Some(old.into()), None).unwrap();
        assert_eq!(unnoted["retry_at"], Value::Null);
        // The gateway serves the address, or is off; a move just seen; no answer.
        for (status, served) in [("ok", Some(new)), ("ok", None), ("unknown", Some(old))] {
            let served = served.map(String::from);
            assert_eq!(not_followed(status, new, served, failed.clone()), None);
        }
        assert_eq!(not_followed("moved", old, Some(old.into()), None), None);

        let steps = json!([{"id": "gateway_lan", "title": "a"}, {"id": "gateway_tailnet", "title": "b"}, {"id": "samba", "title": "c"}]);
        let ids = |home: &Value| -> Vec<String> {
            let shown = alerts(&json!({"home_network": home, "setup": {"unfinished": steps}}));
            let ids = shown.as_array().unwrap().iter();
            ids.map(|a| text(&a["id"]).to_string()).collect()
        };
        let mut home = behind;
        home["tailnet_ready"] = json!(true);
        assert_eq!(ids(&home), ["setup:samba", "home-network"]);
        home["tailnet_ready"] = json!(false);
        assert_eq!(
            ids(&home),
            ["setup:gateway_tailnet", "setup:samba", "home-network"]
        );
        assert_eq!(
            ids(&json!({"status": "ok", "tailnet_ready": true})).len(),
            3
        );

        let shown = alerts(&json!({"home_network": home}));
        assert!(text(&shown[0]["title"]).ends_with(new), "{shown}");
        let detail = text(&shown[0]["detail"]);
        assert!(detail.contains("NekoServer tries again at "), "{detail}");
        assert!(detail.contains("sudo bash install.sh"), "{detail}");
        assert!(!detail.contains(TAILNET_WORKS));
        let detail = not_followed_words(&unnoted);
        assert!(!detail.contains("tries again at"), "{detail}");
        let signed_in = json!({"state": "Running"});
        assert!(tailnet_ready(&signed_in, &json!({"status": "configured"})));
        assert!(!tailnet_ready(&signed_in, &json!({"status": "pending"})));
        assert!(!tailnet_ready(&json!({}), &json!({"status": "configured"})));
    }
    /// A laptop as the server, unplugged: it runs on its battery until it goes off, so this
    /// is said.
    #[test]
    fn a_laptop_on_its_battery_is_said() {
        let dir = crate::testkit::temp_dir().join(format!("neko-battery-{}", std::process::id()));
        let supply = |name: &str, fields: &[(&str, &str)]| {
            let folder = dir.join(name);
            fs::create_dir_all(&folder).unwrap();
            for (field, value) in fields {
                fs::write(folder.join(field), format!("{value}\n")).unwrap();
            }
        };
        supply("AC", &[("type", "Mains"), ("online", "1")]);
        supply(
            "BAT0",
            &[
                ("type", "Battery"),
                ("status", "Charging"),
                ("capacity", "80"),
            ],
        );
        supply(
            "hid-mouse",
            &[
                ("type", "Battery"),
                ("scope", "Device"),
                ("status", "Discharging"),
            ],
        );
        assert_eq!(battery(&dir), json!({"discharging": false}));
        supply("BAT0", &[("status", "Discharging"), ("capacity", "41")]);
        let found = battery(&dir);
        // The charger is connected and too weak: never said as unplugged.
        assert_eq!(
            found,
            json!({"discharging": true, "percent": 41.0, "charger": true})
        );
        let shown = alerts(&json!({ "battery": found }));
        assert_eq!(shown[0]["id"], WEAK_CHARGER);
        assert_eq!(
            shown[0]["title"],
            "Your server's battery is running down while its charger is connected (41% left)"
        );
        assert!(!text(&shown[0]["detail"]).contains("unplugged"));
        // Unplugged, beside a USB-C port that gives nothing either.
        supply("AC", &[("online", "0")]);
        supply("ucsi", &[("type", "USB"), ("online", "0")]);
        let found = battery(&dir);
        assert_eq!(found["charger"], false);
        let shown = alerts(&json!({ "battery": found }));
        assert_eq!(shown[0]["id"], "battery");
        assert_eq!(
            shown[0]["title"],
            "Your server is running on battery power (41% left)"
        );
        assert!(text(&shown[0]["detail"]).contains("Plug in the charger"));
        // One of two is enough to be connected.
        supply("ucsi", &[("online", "1")]);
        assert_eq!(battery(&dir)["charger"], true);
        // Nothing says whether a charger is there: neither is claimed.
        fs::remove_dir_all(dir.join("AC")).unwrap();
        fs::remove_dir_all(dir.join("ucsi")).unwrap();
        let found = battery(&dir);
        assert_eq!(found["charger"], Value::Null);
        let shown = alerts(&json!({ "battery": found }));
        let detail = text(&shown[0]["detail"]);
        assert!(!detail.contains("unplugged") && !detail.contains("less power"));
        assert_eq!(battery(&dir.join("none")), json!({"discharging": false}));
        fs::remove_dir_all(&dir).unwrap();
    }
    /// A full USB drive: the page says more than "No space left on device", and never
    /// invites deleting copies on the backup to free space.
    #[test]
    fn a_full_usb_drive_says_to_use_a_bigger_one() {
        let full = failure_reason(
            &json!({"stage": "copying photos and videos to the USB backup drive",
            "reason": "cp exited with 1 (No space left on device)"}),
        );
        let said = with_full_usb_advice("external", full.clone());
        assert!(said.starts_with(&full), "{said}");
        assert!(said.ends_with(USB_FULL), "{said}");
        // Another job, or another reason, is left as it was.
        assert_eq!(with_full_usb_advice("applications", full.clone()), full);
        assert_eq!(
            with_full_usb_advice("external", "Failed: External drive missing".into()),
            "Failed: External drive missing"
        );
    }
    /// Alerts that are not delivered: setup tests the delivery and asks, so the page says
    /// to run it.
    #[test]
    fn alerts_that_are_not_delivered_say_to_run_setup() {
        let shown = alerts(&json!({"notifications": {"status": "fail"}}));
        let detail = text(&shown[0]["detail"]);
        assert!(detail.contains("sudo bash install.sh"), "{detail}");
    }
    /// A USB copy whose only gap is the password list says what to do on the page, not
    /// "Not everything was copied. The backup's report says what.", a file only root can read.
    #[test]
    fn a_usb_copy_without_the_password_list_says_so_on_the_page() {
        let said = crate::backup::NO_PASSWORD_LIST.to_string();
        let alone = crate::backup::incomplete(None, None, None, Some(said.clone()), None).unwrap();
        assert_eq!(partial_reason(&alone), said);
        let with_database = crate::backup::incomplete(
            None,
            Some("No Immich database copy was found".into()),
            None,
            Some(said),
            None,
        )
        .unwrap();
        let shown = partial_reason(&with_database);
        assert!(shown.starts_with("No Immich database copy"), "{shown}");
        assert!(shown.contains("sudo bash install.sh"), "{shown}");
    }
    /// App settings that did not fit on the USB drive, or could not be protected, make the
    /// copy incomplete, and the page says so in plain words.
    #[test]
    fn app_settings_left_off_the_usb_drive_are_said_on_the_page() {
        let said = crate::usb_app_settings::NO_KEY.to_string();
        let report = crate::backup::incomplete(None, None, None, None, Some(said.clone())).unwrap();
        assert_eq!(report["reason"], "The weekly USB copy is incomplete");
        assert_eq!(partial_reason(&report), said);
    }
    /// What a backup left out is never cut mid-word at 300 characters (the Nextcloud
    /// encryption advice would end "or keep your own backup of the whole Nextcl").
    #[test]
    fn what_a_backup_left_out_is_never_cut_mid_word() {
        let said = crate::backup::CLOUD_ENCRYPTED.to_string();
        let cloud = crate::backup::incomplete(None, None, Some(said.clone()), None, None).unwrap();
        assert_eq!(partial_reason(&cloud), format!("{said}."));
        let long = format!("USB check: {}", "the drive would not mount ".repeat(20));
        let shown = partial_reason(&json!([long]));
        assert!(shown.ends_with("mount…"), "{shown}");
    }
    #[test]
    fn a_monthly_run_done_in_part_says_why() {
        // The monthly run lists what it left for later as sentences; each is shown, not only
        // "Not everything was copied. The backup's report says what.".
        let reason = partial_reason(&json!([
            "The copies on the USB backup drive were not checked. The drive is full",
            "Immich's new release couldn't be checked"
        ]));
        assert_eq!(
            reason,
            "The copies on the USB backup drive were not checked. The drive is full. Immich's new release couldn't be checked."
        );
        let many: Vec<String> = (1..=7).map(|n| format!("Part {n}")).collect();
        assert!(
            partial_reason(&json!(many)).ends_with("Part 5. The report of this run lists 2 more.")
        );
        assert_eq!(
            partial_reason(&json!([])),
            "Not everything was copied. The backup's report says what."
        );
    }
    #[test]
    fn a_full_hdd_says_what_stops_and_how_to_free_it() {
        let drive = |percent: f64| json!({"storage":[{"id":"media_hdd","name":"Media drive","status":"mounted","used_percent":percent}]});
        let full = alerts(&drive(100.0));
        let row = &full.as_array().unwrap()[0];
        assert_eq!(row["id"], "space:media_hdd");
        assert_eq!(row["level"], "critical");
        assert_eq!(row["title"], "Media drive is almost full");
        assert!(text(&row["detail"]).contains("Downloads, the nightly backups"));
        let filling = alerts(&drive(92.0));
        let row = &filling.as_array().unwrap()[0];
        assert_eq!(
            (text(&row["level"]), text(&row["title"])),
            ("warning", "Media drive is filling up")
        );
        assert!(alerts(&drive(50.0)).as_array().unwrap().is_empty());
    }
    #[test]
    fn low_available_memory_is_alerted() {
        let rows = alerts(&json!({"metrics":{"memory_percent":95}}));
        assert!(rows
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v["id"] == "memory-pressure" && v["level"] == "warning"));
    }
    #[test]
    fn normal_or_unknown_memory_does_not_alert() {
        for percent in [json!(20), Value::Null] {
            let rows = alerts(&json!({"metrics":{"memory_percent":percent}}));
            assert!(!rows
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v["id"] == "memory-pressure"));
        }
    }
}

#[cfg(test)]
mod integrity_tests {
    use super::*;
    use crate::backup::{archive_checked, save_integrity, Check};
    fn write_old(path: &Path, bytes: &[u8]) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, bytes).unwrap();
        crate::testkit::set_times(path, 1_000_000_000);
    }
    /// The monthly full check finds a damaged copy of a photo Immich no longer has; the
    /// next weekly (quick) run must not make it look repaired.
    #[test]
    fn a_quick_run_keeps_the_damage_a_full_check_found() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-integrity-keep-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let (library, hdd, data) = (root.join("library"), root.join("hdd"), root.join("data"));
        write_old(&library.join("upload/u/b.jpg"), b"photo b");
        let (_, quick) = archive_checked(&library, &hdd, true, 60, Check::Quick).unwrap();
        save_integrity(&data, "archive", &quick, Check::Quick).unwrap();
        let row = &integrity(&data, true, None, &json!({}))[0];
        assert!(
            row["full_at"].is_null(),
            "a quick run is not a full check: {row}"
        );
        assert_eq!(row["check"], "quick");
        fs::remove_file(library.join("upload/u/b.jpg")).unwrap();
        fs::write(hdd.join("upload/u/b.jpg"), b"photo ?").unwrap();
        let (_, full) = archive_checked(&library, &hdd, true, 60, Check::Full).unwrap();
        save_integrity(&data, "archive", &full, Check::Full).unwrap();
        let found = integrity(&data, true, None, &json!({}))[0].clone();
        assert_eq!(found["damaged"], 1, "{found}");
        let full_at = found["full_at"].as_f64().unwrap();
        let (_, quick) = archive_checked(&library, &hdd, true, 60, Check::Quick).unwrap();
        save_integrity(&data, "archive", &quick, Check::Quick).unwrap();
        let after = integrity(&data, true, None, &json!({}))[0].clone();
        assert_eq!(after["damaged"], 1, "{after}");
        // The status file is readable by every account: counts, never the file names.
        assert!(after.get("files").is_none(), "{after}");
        assert!(!after.to_string().contains("b.jpg"), "{after}");
        assert_eq!(
            after["full_at"].as_f64(),
            Some(full_at),
            "the full check's date stays"
        );
        // The recovery menu reads the same list.
        let saved = common::json(&data.join("reports/integrity.json"), 1_000_000);
        assert_eq!(
            saved["sections"]["archive"]["damaged"],
            json!(["upload/u/b.jpg"])
        );
        // A later full check that finds nothing wrong replaces the list.
        fs::write(hdd.join("upload/u/b.jpg"), b"photo b").unwrap();
        let (_, full) = archive_checked(&library, &hdd, true, 60, Check::Full).unwrap();
        save_integrity(&data, "archive", &full, Check::Full).unwrap();
        assert_eq!(integrity(&data, true, None, &json!({}))[0]["damaged"], 0);
        let _ = fs::remove_dir_all(root);
    }
}

#[cfg(test)]
mod smart_cache_tests {
    use serde_json::json;
    #[test]
    fn the_newest_readings_are_kept_not_the_last_by_name() {
        // A drive checked long ago ("z-old") goes, a recent one ("a-new") stays.
        let mut saved = serde_json::Map::new();
        for n in 0..25 {
            saved.insert(
                format!("z-old-{n:02}|/dev/sdz"),
                json!({"checked_at": 1000.0 + n as f64}),
            );
        }
        saved.insert("a-new|/dev/sda".into(), json!({"checked_at": 9000.0}));
        let kept = super::smart_kept(&json!(saved), super::SMART_KEPT);
        let kept = kept.as_object().unwrap();
        assert_eq!(kept.len(), 20);
        assert!(kept.contains_key("a-new|/dev/sda"));
        assert!(!kept.contains_key("z-old-00|/dev/sdz"));
        assert!(kept.contains_key("z-old-24|/dev/sdz"));
        assert_eq!(super::smart_kept(&json!(null), 20), json!({}));
    }
}
#[cfg(test)]
mod heat_tests {
    use super::*;
    fn level(
        temp: f64,
        crit: Option<f64>,
        minutes_hot: u32,
        history_temp: f64,
    ) -> Option<&'static str> {
        let now = 10_000.0;
        let history: Vec<Value> = (0..=minutes_hot)
            .map(|m| json!({"at": now - 60.0 * m as f64, "temperature": history_temp}))
            .collect();
        cpu_heat(&json!({"generated_at": now, "history": history,
            "metrics": {"temperature": temp, "temperature_crit": crit}}))
    }
    /// A Ryzen at its designed 95 °C, or one hot reading, is no alarm; five minutes above
    /// 95 °C, the chip's own limit or 105 °C are.
    #[test]
    fn processor_heat_is_judged_over_five_minutes_or_by_the_chips_own_limit() {
        assert_eq!(
            level(95.0, None, 10, 95.0),
            Some("warning"),
            "95 °C is not above 95 °C"
        );
        assert_eq!(level(99.0, None, 1, 99.0), None, "one minute is not five");
        assert_eq!(level(99.0, None, 5, 99.0), Some("critical"));
        assert_eq!(
            level(99.0, None, 5, 70.0),
            None,
            "it was cool a few minutes ago"
        );
        assert_eq!(
            level(100.0, Some(100.0), 0, 100.0),
            Some("critical"),
            "at the chip's limit"
        );
        assert_eq!(level(106.0, None, 0, 106.0), Some("critical"));
        assert_eq!(level(85.0, None, 5, 85.0), Some("warning"));
        assert_eq!(level(85.0, None, 2, 85.0), None);
        let raised = alerts(&json!({"generated_at": 10_000.0, "metrics": {"temperature": 99.0}}));
        assert!(raised.as_array().unwrap().is_empty(), "{raised}");
    }
}

#[cfg(test)]
mod heartbeat_tests {
    use super::*;
    #[test]
    fn no_check_in_yet_right_after_boot_is_not_a_missed_one() {
        assert!(
            !heartbeat_late(None, 1000.0, 300, Some(60.0)),
            "first check-in still to come"
        );
        assert!(heartbeat_late(None, 1000.0, 300, Some(600.0)));
        assert!(heartbeat_late(None, 1000.0, 300, None));
        assert!(!heartbeat_late(Some(900.0), 1000.0, 300, Some(60.0)));
        assert!(heartbeat_late(Some(500.0), 1000.0, 300, Some(6000.0)));
    }
    /// A check-in made while the clock was a day ahead, read once the clock is right, is a
    /// recent one, not a missed one.
    #[test]
    fn a_check_in_from_a_clock_that_was_ahead_is_not_a_missed_one() {
        let now = 1_800_000_000.0;
        let attempt = heartbeat_attempt(&json!({"last_attempt": now + 86400.0}), now);
        assert_eq!(attempt, json!(now));
        assert!(!heartbeat_late(attempt.as_f64(), now, 300, Some(6000.0)));
        assert_eq!(
            heartbeat_attempt(&json!({"last_attempt": now - 60.0}), now),
            json!(now - 60.0)
        );
        assert!(heartbeat_attempt(&json!({"last_attempt": "x"}), now).is_null());
    }
}

#[cfg(test)]
mod acceptance_tests {
    use super::*;
    /// "stale" is a complete check over a day old; a failed or unfinished one stays so.
    #[test]
    fn only_a_complete_check_turns_stale() {
        let cfg = json!({"acceptance_scope": "ab".repeat(32), "acceptance_profiles": ["full", "accounts"]});
        let report = |automatic: &str, complete: bool| {
            json!({"format": "neko-acceptance-v1", "profile": "full", "version": VERSION,
                "generated_at": 1000.0, "dashboard_scope": scope(&cfg), "acceptance_complete": complete,
                "automatic": [{"status": automatic}],
                "manual": [{"id": "host_restore", "status": "pass", "evidence": "user_reported", "confirmed_at": 900.0}]})
        };
        let later = 1000.0 + 2.0 * 86400.0;
        assert_eq!(
            acceptance(&report("pass", true), &cfg, 1100.0)["status"],
            "complete"
        );
        assert_eq!(
            acceptance(&report("pass", true), &cfg, later)["status"],
            "stale"
        );
        assert_eq!(
            acceptance(&report("fail", false), &cfg, later)["status"],
            "failed"
        );
        assert_eq!(
            acceptance(&report("needs_setup", false), &cfg, later)["status"],
            "pending"
        );
    }
    /// The profiles and the scope are setup's, read from the settings: no list or scope is
    /// worked out a second time here.
    #[test]
    fn the_profiles_and_the_scope_are_the_ones_setup_wrote() {
        let cfg = json!({"acceptance_scope": "cd".repeat(32), "acceptance_profiles": ["full", "accounts"]});
        let run = |profile: &str, scope: &str| {
            json!({"format": "neko-acceptance-v1", "profile": profile, "version": VERSION,
                "generated_at": 1000.0, "dashboard_scope": scope, "acceptance_complete": true,
                "automatic": [{"status": "pass"}],
                "manual": [{"id": "host_restore", "status": "pass", "evidence": "user_reported", "confirmed_at": 900.0}]})
        };
        let ours = "cd".repeat(32);
        assert_eq!(
            acceptance(&run("accounts", &ours), &cfg, 1100.0)["status"],
            "complete"
        );
        assert_eq!(
            acceptance(&run("tv", &ours), &cfg, 1100.0)["status"],
            "unknown"
        );
        assert_eq!(
            acceptance(&run("full", &"ef".repeat(32)), &cfg, 1100.0)["status"],
            "outdated"
        );
        // Settings without a fingerprint match no run.
        let none = json!({"acceptance_profiles": ["full"]});
        assert_eq!(
            acceptance(&run("full", ""), &none, 1100.0)["status"],
            "outdated"
        );
    }
}

#[cfg(test)]
mod user_panel_tests {
    use super::*;
    /// Ask Neko's page is shown only when the assistant was chosen and its model is set up.
    #[test]
    fn the_assistant_is_shown_only_when_set_up() {
        let root = crate::testkit::temp_dir()
            .join(format!("neko-collect-assistant-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("reports")).unwrap();
        let yes = json!({"assistant": {"wanted": true}});
        assert_eq!(assistant(&yes, Some(&root)), json!({"set_up": false}));
        fs::write(
            root.join("reports/assistant.json"),
            r#"{"format":"neko-assistant-v1","model":"qwen3.5:4b","memory":"5g","cpus":"2"}"#,
        )
        .unwrap();
        assert_eq!(
            assistant(&yes, Some(&root)),
            // How much of a question Neko reads: the page says when one is longer.
            json!({"set_up": true, "model": "qwen3.5:4b", "memory": "5g", "cpus": "2", "question_chars": 500})
        );
        assert_eq!(
            assistant(&json!({"assistant": {"wanted": false}}), Some(&root)),
            json!({"set_up": false})
        );
        assert_eq!(assistant(&json!({}), Some(&root)), json!({"set_up": false}));
        fs::write(
            root.join("reports/assistant.json"),
            r#"{"model":null,"stopped":true}"#,
        )
        .unwrap();
        assert_eq!(assistant(&yes, Some(&root)), json!({"set_up": false}));
        // The SSD missing: not said, so the page keeps what it showed.
        assert_eq!(assistant(&yes, None), json!({"set_up": null}));
        assert_eq!(assistant(&json!({}), None), json!({"set_up": false}));
        let _ = fs::remove_dir_all(&root);
    }
    /// With a drive missing, only the jobs that make a backup say "so this backup can't run";
    /// the upgrade's row and the update jobs' do not.
    #[test]
    fn only_a_backup_says_this_backup_while_a_drive_is_missing() {
        for &(key, ..) in JOBS.iter() {
            let said = blocked_words(key, "media drive");
            assert!(
                said.starts_with("The media drive is not connected, so "),
                "{said}"
            );
            assert!(said.ends_with(" until it is connected again."), "{said}");
            let backup = !["upgrade", "maintenance", "updates", "update_check"].contains(&key);
            assert_eq!(said.contains("this backup"), backup, "{key}: {said}");
        }
        assert_eq!(
            blocked_words("upgrade", "apps drive"),
            "The apps drive is not connected, so NekoServer can't be upgraded until it is connected again."
        );
        // The list itself says it (the rows the page shows).
        let rows = backups(&json!({}), 1000.0, false, Some("media drive"));
        let row = |id: &str| {
            rows.as_array()
                .unwrap()
                .iter()
                .find(|r| r["id"] == id)
                .unwrap()["blocked"]
                .clone()
        };
        assert!(text(&row("upgrade")).contains("can't be upgraded"));
        assert!(text(&row("host")).contains("this backup can't run"));
    }
    /// The HDD missing: one drive alert naming the apps it stopped, no "check its container
    /// logs" for each, and no backup alerts of their own.
    #[test]
    fn a_missing_drive_is_one_alert_naming_the_apps_it_stopped() {
        let apps: Vec<Value> = ["Jellyfin", "Immich", "Nextcloud"]
            .iter()
            .map(|n| json!({"id": n.to_lowercase(), "name": n, "state": "exited"}))
            .chain([
                json!({"id": "seerr", "name": "Seerr", "state": "running", "health": "unhealthy"}),
            ])
            .collect();
        let s = json!({
            "storage": [{"id": "os", "name": "System drive", "status": "mounted"},
                        {"id": "media_hdd", "name": "Media drive", "status": "missing"}],
            "applications": apps,
            "backups": [{"id": "archive", "name": "Photo archive", "status": "stale",
                         "blocked": "The media drive is not connected, so this backup can't run until it is connected again."}]});
        let shown = alerts(&s);
        let ids: Vec<&str> = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| text(&a["id"]))
            .collect();
        assert_eq!(ids, ["mount:media_hdd", "app:seerr"], "{shown}");
        assert!(text(&shown[0]["detail"]).starts_with("The drive is not plugged in, or your server can't open it. Stopped until it is connected again, so nothing is saved in its place: Jellyfin, Immich and Nextcloud. Connect it again"));
        // An app that is not stopped by the drive still has its own alert, with advice
        // a household can follow.
        assert!(text(&shown[1]["detail"]).contains("Restart app"));
        assert!(!shown.to_string().contains("container"));
        // With the drive back, stopped apps are alerts again.
        let mut back = s.clone();
        back["storage"][1]["status"] = json!("mounted");
        back["backups"][0]
            .as_object_mut()
            .unwrap()
            .remove("blocked");
        let ids: Vec<String> = alerts(&back)
            .as_array()
            .unwrap()
            .iter()
            .map(|a| text(&a["id"]).to_string())
            .collect();
        assert!(ids.contains(&"app:jellyfin".to_string()), "{ids:?}");
        assert!(ids.contains(&"backup:archive".to_string()), "{ids:?}");
    }
    /// A reformatted drive (its UUID changed) is connected and mounted, so "Reconnect it"
    /// can't help. A drive that is not the one chosen is told the step that helps: setup,
    /// after a reformat or replacement on purpose, else the right drive back.
    #[test]
    fn a_reformatted_or_replaced_drive_is_told_to_run_setup_not_to_reconnect() {
        let storage = |status: &str| {
            json!([{"id": "os", "name": "System drive", "status": "mounted"},
                   {"id": "media_hdd", "name": "Media drive", "status": status}])
        };
        let detail = |s: &Value| text(&alerts(s)[0]["detail"]).to_string();
        let wrong = detail(&json!({"storage": storage("wrong_drive")}));
        assert!(wrong.contains("reformatted or replaced"), "{wrong}");
        assert!(wrong.contains("sudo bash install.sh"), "{wrong}");
        assert!(!wrong.contains("Reconnect"), "{wrong}");
        // With apps it stopped, those are still named first.
        let apps = json!([{"id": "jellyfin", "name": "Jellyfin", "state": "exited"}]);
        let held = detail(&json!({"storage": storage("wrong_drive"), "applications": apps}));
        assert!(
            held.contains("Stopped so nothing is saved on the wrong drive: Jellyfin."),
            "{held}"
        );
        assert!(
            held.contains("sudo bash install.sh") && !held.contains("Reconnect"),
            "{held}"
        );
        // A drive that is away is still told to reconnect it.
        let away = detail(&json!({"storage": storage("missing")}));
        assert!(away.contains("Connect it again"), "{away}");
    }
    #[test]
    fn a_new_usb_drive_inherits_no_checksum_result_from_the_old_one() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-usb-integrity-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(&data).unwrap();
        let clean = crate::backup::Integrity::default();
        use crate::backup::{save_integrity_on, Check};
        save_integrity_on(&data, "usb_photos", &clean, Check::Full, "old-uuid").unwrap();
        let shown = |usb: &str| {
            integrity(
                &data,
                true,
                None,
                &json!({"photos": {"external_backup_uuid": usb}}),
            )
        };
        assert_eq!(shown("old-uuid")[0]["id"], "usb_photos");
        assert!(shown("old-uuid")[0]["full_at"].is_number());
        // A new drive in the settings: the old drive's check is not shown as its own.
        let row = shown("new-uuid")[0].clone();
        assert_eq!(row["elsewhere"], true, "{row}");
        assert!(row["full_at"].is_null() && row["at"].is_null(), "{row}");
        // Its first (quick) copy carries no full check over from the old drive.
        save_integrity_on(&data, "usb_photos", &clean, Check::Quick, "new-uuid").unwrap();
        let row = shown("new-uuid")[0].clone();
        assert_eq!(row["check"], "quick");
        assert!(row["full_at"].is_null(), "{row}");
        // A report from before drive ids were recorded (no "drive" at all) may be any
        // drive's: a new drive's quick copy carries nothing over from it either.
        let path = data.join("reports/integrity.json");
        let mut all = common::json(&path, 1 << 20);
        let mut legacy = all["sections"]["usb_photos"].clone();
        legacy.as_object_mut().unwrap().remove("drive");
        legacy["full_at"] = json!(1_700_000_000.0);
        legacy["damaged"] = json!(["old/photo.jpg"]);
        legacy["counts"]["damaged"] = json!(1);
        all["sections"]["usb_photos"] = legacy;
        common::atomic_json(&path, &all).unwrap();
        // The read side: until the new drive's own copy rewrites the entry, the legacy one
        // is not shown for it; with no USB drive set it still is.
        common::atomic_json(&path, &all).unwrap();
        assert_eq!(shown("third-uuid")[0]["elsewhere"], true);
        assert_eq!(shown("third-uuid")[0]["damaged"], 0);
        assert_eq!(shown("")[0]["full_at"], json!(1_700_000_000.0));
        save_integrity_on(&data, "usb_photos", &clean, Check::Quick, "third-uuid").unwrap();
        let row = shown("third-uuid")[0].clone();
        assert!(row["full_at"].is_null(), "{row}");
        assert_eq!(row["damaged"], 0, "{row}");
        let _ = fs::remove_dir_all(&data);
    }
    #[test]
    fn the_app_drives_are_the_ones_every_job_checks_before_anything_is_read() {
        // The page reads no report from a drive every backup refuses (the right UUID and
        // filesystem, but another Btrfs subvolume or NAS disk).
        let source = include_str!("collect.rs");
        let body = |start: &str| {
            let at = source.find(start).unwrap();
            &source[at..at + source[at..].find("\n}\n").unwrap()]
        };
        assert!(body("fn app_drive(").contains("crate::backup::checked_drive(cfg, key, path)"));
        assert!(body("fn storage(").contains("app_drive(cfg, key, &path, expected, fs)"));
        let run = body("pub fn run(a: &Args)");
        assert_eq!(run.matches("app_drive(").count(), 1);
        assert_eq!(
            run.matches("ssd()[\"status\"] == \"mounted\"").count(),
            2,
            "reading and saving the state"
        );
        assert!(!run.contains("mount_info("));
        // The OS drive has no identity to check.
        assert_eq!(
            app_drive(&json!({}), "os", Path::new("/nonexistent-neko"), None, "")["status"],
            "missing"
        );
    }
    /// The disk Linux runs from has no identity to check, and some have no UUID at all
    /// (a ZFS root, an overlay root): findmnt then leaves its UUID column blank, and the
    /// row is still a mounted drive. A drive that must have a UUID is not the chosen one
    /// when something without one is mounted in its place.
    #[test]
    fn a_root_without_a_uuid_is_mounted_not_missing() {
        let root = |found: &str| mount_status(found, None, "")["status"].clone();
        assert_eq!(root("     ext4   /dev/vda"), "mounted");
        assert_eq!(root("  zfs rpool/ROOT/ubuntu"), "mounted");
        assert_eq!(root("1234-ab ext4 /dev/sda2"), "mounted");
        assert_eq!(root(""), "missing");
        assert_eq!(
            mount_status("  zfs rpool/ROOT/ubuntu", None, "")["source"],
            "rpool/ROOT/ubuntu"
        );
        let chosen = |found: &str| mount_status(found, Some("u1"), "ext4")["status"].clone();
        assert_eq!(chosen("u1 ext4 /dev/sdb1[/@]"), "mounted");
        assert_eq!(chosen("   ext4 /dev/sdb1"), "wrong_drive");
        assert_eq!(chosen("u2 ext4 /dev/sdb1"), "wrong_drive");
        assert_eq!(chosen(""), "missing");
    }
    /// A drive beyond the two (a group's files, or its apps, on a drive of their own) has a
    /// card like the two, named by what it holds; a server with nothing placed there has the
    /// three cards it always had.
    #[test]
    fn a_drive_something_is_placed_on_has_its_own_card() {
        let plain = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"data_ssd": {"uuid": "u1", "fstype": "ext4"}, "media_hdd": {"uuid": "u2", "fstype": "xfs"}}});
        let ids = |cfg: &Value| -> Vec<String> {
            storage_rows(cfg)
                .unwrap()
                .into_iter()
                .map(|row| row.0)
                .collect()
        };
        assert_eq!(ids(&plain), ["os", "data_ssd", "media_hdd"]);
        let mut placed = plain.clone();
        placed["storage"]["d3"] = json!({"uuid": "u3", "fstype": "ext4"});
        placed["storage"]["d4"] = json!({"uuid": "u4", "fstype": "ext4"});
        placed["locations"] = json!({"photos": "d3", "music": "ssd"});
        placed["installed"] = json!({"immich": "d3"});
        let rows = storage_rows(&placed).unwrap();
        assert_eq!(rows.len(), 4, "a drive nothing is placed on has no card");
        let (id, name, folder, uuid, fs) = rows[3].clone();
        assert_eq!(
            (id.as_str(), name.as_str()),
            ("d3", "Extra drive d3 (Photos, Immich)")
        );
        assert_eq!(folder, Path::new("/mnt/nekoserver-drives/d3"));
        assert_eq!((uuid.as_deref(), fs.as_str()), (Some("u3"), "ext4"));
    }
    #[test]
    fn a_failing_job_stays_a_failure_and_a_switched_off_timer_is_never_late() {
        // The rules the acceptance check reads through the collector.
        assert_eq!(overdue_state("fail", true), "fail");
        assert_eq!(overdue_state("pass", true), "stale");
        assert_eq!(overdue_state("pass", false), "pass");
        assert_eq!(overdue_state("running", true), "stale");
        assert!(!delivery_late(false, None, 1000.0));
        assert!(delivery_late(true, None, 1000.0));
        assert!(delivery_late(true, Some(700.0), 1000.0));
        assert!(!delivery_late(true, Some(900.0), 1000.0));
        assert!(delivery_late(true, Some(1100.0), 1000.0)); // dated ahead
    }
    #[test]
    fn apps_held_by_the_nas_check_are_one_alert_and_marked_held() {
        // Apps the NAS hold stopped are one alert for the hold, not one "choose Restart app"
        // each (the start guard would refuse that).
        let mut s = json!({
        "storage": [{"id": "media_hdd", "name": "Media drive", "status": "mounted",
                     "network": true, "held_by_nas_watch": true}],
        "applications": [
            {"id": "jellyfin", "name": "Jellyfin", "state": "exited"},
            {"id": "immich", "name": "Immich", "state": "exited"},
            {"id": "seerr", "name": "Seerr", "state": "running", "health": "unhealthy"}
        ]});
        mark_held(&mut s);
        let held: Vec<bool> = s["applications"]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a["held"] == true)
            .collect();
        assert_eq!(held, [true, true, false]);
        let shown = alerts(&s);
        let ids: Vec<&str> = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| text(&a["id"]))
            .collect();
        assert_eq!(ids, ["nas:hold", "app:seerr"], "{shown}");
        assert_eq!(shown[0]["level"], "critical");
        let detail = text(&shown[0]["detail"]);
        assert!(
            detail.contains("Paused apps: Jellyfin and Immich."),
            "{detail}"
        );
        assert!(detail.contains("nekoserver-nas-watch.service"), "{detail}");
        assert!(crate::notify::label_of("nas:hold").is_some_and(|l| l.contains("paused")));
        // The hold lifted: stopped apps are alerts of their own again.
        s["storage"][0]["held_by_nas_watch"] = json!(false);
        mark_held(&mut s);
        assert_eq!(s["applications"][0]["held"], false);
        assert!(alerts(&s).to_string().contains("app:jellyfin"));
    }
    #[test]
    fn a_failing_drive_says_so_and_to_move_it_while_it_works() {
        // smartctl reporting unreadable sectors on the HDD: the alert says what that means and
        // what to do, not only "Pending or uncorrectable sectors".
        let drive = |id: &str, smart: Value| json!({"storage": [{"id": id, "name": "Media drive", "status": "mounted", "smart": smart}]});
        let failing = alerts(&drive(
            "media_hdd",
            json!({"status": "fail", "reason": BAD_SECTORS}),
        ));
        assert_eq!(failing[0]["level"], "critical");
        assert_eq!(failing[0]["title"], "Media drive is failing");
        let said = text(&failing[0]["detail"]);
        for words in [
            "can no longer be read",
            "may stop working at any time",
            "Backups",
            "migrate.py list",
        ] {
            assert!(said.contains(words), "{said}");
        }
        let worn = alerts(&drive(
            "media_hdd",
            json!({"status": "warning", "reason": SPARE_SECTORS}),
        ));
        assert_eq!(worn[0]["level"], "warning");
        assert!(
            text(&worn[0]["detail"]).contains("plan to replace it"),
            "{worn}"
        );
        // The system disk is not moved with migrate.py: it is put on a new disk.
        let os = alerts(&drive(
            "os",
            json!({"status": "fail", "reason": SMART_FAILED}),
        ));
        let said = text(&os[0]["detail"]);
        assert!(
            said.contains("Replace the OS") && !said.contains("migrate.py"),
            "{said}"
        );
    }
    /// Samba stopped by the settings backup at work is that backup's plan, not an alert;
    /// stopped while it is not at work, or failed, it is.
    #[test]
    fn samba_stopped_by_the_settings_backup_is_no_alert() {
        let seen = |active: &str, host: &str| {
            alerts(&json!({
                "startup": [{"unit": "smbd.service", "name": "Shared folders (Samba)", "enabled": true, "active": active}],
                "backups": [{"id": "host", "status": host}]}))
        };
        assert_eq!(seen("inactive", "running"), json!([]));
        assert_eq!(
            seen("inactive", "pass")[0]["id"],
            "startup:smbd.service:failed"
        );
        assert_eq!(
            seen("failed", "running")[0]["id"],
            "startup:smbd.service:failed"
        );
    }
    #[test]
    fn apps_down_with_docker_are_its_one_alert_not_ten_unchecked_apps() {
        // Docker stopped: one alert from Docker naming the apps down with it, not "Not
        // checked yet" with "try opening it" for each app.
        for docker in ["failed", "inactive"] {
            let mut s = json!({
            "storage": [{"id": "media_hdd", "name": "Media drive", "status": "mounted"}],
            "startup": [{"unit": "docker.service", "name": "Apps (Docker)", "enabled": true, "active": docker}],
            // The app checks fail too: said by Docker's alert, not as one of their own.
            // Each check row keeps its key: its name is for showing (and may be any words).
            "media": {"counts": {"fail": 2}, "checks": [{"key": "jellyfin", "name": "Reworded", "status": "fail"},
                                                        {"key": "immich", "name": "Immich · app", "status": "fail"}]},
            "applications": [
                {"id": "jellyfin", "name": "Jellyfin", "state": "unknown", "health": "unknown"},
                {"id": "immich", "name": "Immich", "state": "unknown", "health": "unknown"}
            ]});
            mark_held(&mut s);
            for app in s["applications"].as_array().unwrap() {
                assert_eq!(
                    (&app["state"], &app["held"]),
                    (&json!("docker_down"), &json!(true))
                );
            }
            let shown = alerts(&s);
            let ids: Vec<&str> = shown
                .as_array()
                .unwrap()
                .iter()
                .map(|a| text(&a["id"]))
                .collect();
            assert_eq!(ids, ["startup:docker.service:failed"], "{shown}");
            let detail = text(&shown[0]["detail"]);
            assert!(
                detail.contains("can't run without it: Jellyfin and Immich."),
                "{detail}"
            );
            assert!(detail.contains("sudo systemctl start docker"), "{detail}");
        }
        // Docker running but not answering for a moment: the apps stay "unknown", and
        // nothing is said for Docker.
        let silent = |since: f64| {
            let mut s = json!({"generated_at": 1000.0, "docker_silent_since": since,
            "startup": [{"unit": "docker.service", "name": "Apps (Docker)", "enabled": true, "active": "active"}],
            "applications": [{"id": "jellyfin", "name": "Jellyfin", "state": "unknown"}]});
            mark_held(&mut s);
            s
        };
        let s = silent(900.0);
        assert_eq!(s["applications"][0]["state"], "unknown");
        assert_eq!(s["applications"][0]["held"], false);
        assert_eq!(alerts(&s), json!([]));
        // Not answering for five minutes (a hung Docker): Docker's one alert says so.
        let s = silent(700.0);
        assert_eq!(s["applications"][0]["state"], "docker_down");
        let shown = alerts(&s);
        assert_eq!(shown[0]["title"], "Docker is not responding");
        assert_eq!(shown[0]["id"], "startup:docker.service:silent");
        assert!(text(&shown[0]["detail"]).contains("sudo systemctl restart docker"));
    }
    #[test]
    fn docker_not_answering_counts_from_this_boot_only() {
        let previous = json!({"cpu": {"boot": "a"}, "docker_silent_since": 100.0});
        let now = 1000.0;
        let same = json!({"boot": "a"});
        assert_eq!(
            docker_silent_since(true, &previous, &same, now),
            Some(100.0)
        );
        assert_eq!(docker_silent_since(false, &previous, &same, now), None);
        // The first reading after a restart, Docker still starting: counted from now.
        let restarted = json!({"boot": "b"});
        assert_eq!(
            docker_silent_since(true, &previous, &restarted, now),
            Some(now)
        );
    }
    /// With the HDD missing its archive's old "matches" is not shown as current.
    #[test]
    fn the_hdd_archive_check_waits_for_the_hdd() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-collect-away-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        for section in ["archive", "usb_photos"] {
            crate::backup::save_integrity(
                &data,
                section,
                &Default::default(),
                crate::backup::Check::Full,
            )
            .unwrap();
        }
        let rows = integrity(&data, true, Some("media drive"), &json!({}));
        let blocked = |id: &str| {
            rows.as_array()
                .unwrap()
                .iter()
                .find(|r| r["id"] == id)
                .unwrap()["blocked"]
                .clone()
        };
        assert_eq!(
            blocked("archive"),
            "The media drive is not connected, so this copy can't be checked or kept up to date until it is connected again."
        );
        assert!(
            blocked("usb_photos").is_null(),
            "the USB copy is on its own drive"
        );
        assert!(integrity(&data, true, None, &json!({}))[0]["blocked"].is_null());
        let _ = fs::remove_dir_all(data);
    }
    /// A weekly app update (or Update now) whose app did not start is undone, and the page
    /// says so in plain words, not as a failure: the apps work, the update is tried again
    /// next week, and a reason the report cut at 300 characters still reads well.
    #[test]
    fn a_rolled_back_weekly_update_says_the_apps_are_back_and_working() {
        let said = common::sanitize(concat!(
            "Failed while starting the updated apps: prowlarr 3.1.0.5799-ls170: prowlarr was not ",
            "ready after 5 minutes (Missing healthy services). If it was still updating its database, ",
            "raise \"health_wait_seconds\" under \"maintenance\" (up to 1800) and run  sudo bash ",
            "install.sh  again; the next monthly update then waits longer; undone, prowlarr runs its ",
            "previous version and the update is tried again next week"
        ));
        let saved = json!({"status": "fail", "rolled_back": true, "reason": said});
        assert!(undone("updates", &saved));
        // The monthly check installs nothing, so it never undid an update.
        assert!(!undone("maintenance", &saved));
        assert!(!undone("applications", &saved), "only an update is undone");
        assert!(!undone(
            "updates",
            &json!({"status": "fail", "reason": said})
        ));
        assert!(!undone(
            "updates",
            &json!({"status": "pass", "rolled_back": true})
        ));
        assert_eq!(
            undone_reason(&saved),
            "The update was undone. What it changed is back on its previous version and works as before. NekoServer tries the update again next week. Reason: Failed while starting the updated apps: prowlarr 3.1.0.5799-ls170: prowlarr was not ready after 5 minutes (Missing healthy services)."
        );
        assert_eq!(job_status(&saved, undone("updates", &saved)), "partial");
        let shown = alerts(
            &json!({"backups": [{"id": "updates", "name": "Weekly app updates",
            "status": "partial", "rolled_back": true, "reason": undone_reason(&saved)}]}),
        );
        assert_eq!(shown[0]["level"], "warning");
        assert_eq!(
            shown[0]["title"],
            "Weekly app updates: an update was undone, and the app runs as before"
        );
    }
    /// A reason the report cut at 300 characters ends at a whole sentence or word, and the
    /// repair advice that was cut off is kept, in short.
    #[test]
    fn long_reasons_are_cut_at_a_sentence_and_keep_the_repair_advice() {
        let full = format!("Backup copies failed their checksum check: 1 Nextcloud file no longer matches its recorded checksum (kept as it is): rivka/files/Clients/2024/Contract-Levi.pdf. {}", crate::backup::settle_advice());
        let saved = json!({"stage": "checking every copy on the USB backup drive by checksum",
            "reason": common::sanitize(&full)});
        // The report keeps at most 300 characters, cut at a sentence or word.
        assert!(text(&saved["reason"]).chars().count() <= 300);
        let shown = failure_reason(&saved);
        assert_eq!(shown, format!("It failed at this step: checking every copy on the USB backup drive by checksum. Reason: Backup copies failed their checksum check: 1 Nextcloud file no longer matches its recorded checksum (kept as it is): rivka/files/Clients/2024/Contract-Levi.pdf. {}", settle_short()));
        assert!(crate::backup::settle_advice().starts_with(crate::backup::SETTLE_START));
        // Without the advice: the last whole sentence, or the last whole word and "…".
        let words = "word ".repeat(70);
        assert_eq!(whole(&words, 300).chars().last(), Some('…'));
        assert!(whole(&words, 300).ends_with("word…"));
        let sentences = format!("{}. {}", "a".repeat(200), "b ".repeat(60));
        assert_eq!(whole(&sentences, 300), format!("{}.", "a".repeat(200)));
        assert_eq!(whole("short.", 300), "short.");
    }
    /// The next run is also sent as a time the page shows in local time.
    #[test]
    fn next_runs_are_sent_as_seconds() {
        assert_eq!(
            utc_seconds("Sun 2026-11-01 03:00:00 UTC"),
            Some(1_793_502_000.0)
        );
        assert_eq!(utc_seconds("Sun 2026-11-01 05:00:00 IST"), None);
        assert_eq!(utc_seconds(""), None);
        assert_eq!(utc_seconds("n/a"), None);
    }
    /// A failed monthly check's retry night shows as its next run, ahead of next month's;
    /// a retry night already past (no next run) changes nothing.
    #[test]
    fn the_retry_night_shows_as_the_monthly_checks_next_run() {
        let month = json!({"installed": true, "next_run": "Fri 2027-01-01 02:30:00 UTC", "next_run_at": 1_798_770_600.0});
        let night =
            json!({"next_run": "Wed 2026-12-16 02:30:00 UTC", "next_run_at": 1_797_388_200.0});
        let mut timer = month.clone();
        sooner_run(&mut timer, &night);
        assert_eq!(timer["next_run"], night["next_run"]);
        assert_eq!(timer["next_run_at"], night["next_run_at"]);
        assert_eq!(timer["installed"], true);
        let mut timer = month.clone();
        sooner_run(&mut timer, &json!({"next_run": null, "next_run_at": null}));
        assert_eq!(timer, month);
    }
    /// An app setup never got to (no Compose file on the app SSD) is "not set up".
    #[test]
    fn apps_setup_never_reached_are_not_set_up() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-collect-setup-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("compose/jellyfin")).unwrap();
        assert!(!set_up(&data, "jellyfin"));
        fs::write(data.join("compose/jellyfin/compose.yaml"), "services: {}\n").unwrap();
        assert!(set_up(&data, "jellyfin"));
        assert!(!set_up(&data, "immich"));
        let _ = fs::remove_dir_all(data);
    }
}

#[cfg(test)]
mod round_two_tests {
    use super::*;
    use crate::common::filesystem_read_only;
    /// A whole sentence keeps its full stop (common::sanitize takes the last one off, and a
    /// cut after a sentence reads "sentence.…"); a reason cut mid-sentence keeps "…", and a
    /// command or file name at the end gets nothing added.
    #[test]
    fn whole_sentences_keep_their_full_stop() {
        let said = |reason: &str| failure_reason(&json!({ "reason": reason }));
        assert_eq!(
            said("Free up space there"),
            "It failed: Free up space there."
        );
        assert_eq!(
            said("Free up space there."),
            "It failed: Free up space there."
        );
        assert_eq!(
            said("One thing went wrong.…"),
            "It failed: One thing went wrong."
        );
        assert_eq!(
            said("It stopped while copying…"),
            "It failed: It stopped while copying…"
        );
        assert_eq!(
            said("check  systemctl status nekoserver-app-backup.service"),
            "It failed: check  systemctl status nekoserver-app-backup.service"
        );
        assert_eq!(
            said("missing /mnt/nekoserver-media/photos"),
            "It failed: missing /mnt/nekoserver-media/photos"
        );
        // What the runtime's own sanitize leaves of a long reason.
        let long = format!("{}. {}", "First part".repeat(20), "more words ".repeat(30));
        let shown = said(&common::sanitize(&long));
        assert!(!shown.contains(".…") && !shown.ends_with(".."), "{shown}");
        assert!(shown.ends_with('.') || shown.ends_with('…'), "{shown}");
    }
    /// Virtual disks have no temperature sensor and say 0, which is no reading, not "0 °C".
    #[test]
    fn a_drive_with_no_temperature_sensor_shows_no_temperature() {
        let read = |current: i64| {
            smart_summary(
                &json!({"smart_status": {"passed": true}, "temperature": {"current": current, "drive_trip": 0}}),
                0,
            )
        };
        assert!(read(0)["temperature"].is_null());
        assert_eq!(read(0)["status"], "pass");
        assert_eq!(read(34)["temperature"], 34);
    }
    /// A SATA SSD at 95% of its rated writes is said to be worn. smartctl gives a SATA SSD's
    /// wear in its device statistics (page 7, "Percentage Used Endurance Indicator"), asked
    /// for SATA disks only; an NVMe SSD says it in its own health log.
    #[test]
    fn a_worn_sata_ssd_is_said_worn() {
        let sata = |used: i64, valid: bool| {
            json!({"smart_status": {"passed": true}, "ata_device_statistics": {"pages": [
                {"number": 1, "name": "General Statistics", "table": [{"offset": 8, "name": "Lifetime Power-On Resets", "value": 95}]},
                {"number": 7, "name": "Solid State Device Statistics", "table": [{"offset": 8,
                    "name": "Percentage Used Endurance Indicator", "size": 1, "value": used,
                    "flags": {"value": 192, "string": "N--- ", "valid": valid, "normalized": true}}]}]}})
        };
        let worn = smart_summary(&sata(95, true), 0);
        assert_eq!(worn["status"], "warning");
        assert_eq!(worn["wear_percent"], 95);
        assert!(worn["reason"]
            .as_str()
            .unwrap()
            .starts_with("This SSD has used 90% or more"));
        assert_eq!(smart_summary(&sata(12, true), 0)["status"], "pass");
        assert_eq!(smart_summary(&sata(12, true), 0)["wear_percent"], 12);
        // A figure the drive marks as not valid is no reading.
        assert!(smart_summary(&sata(95, false), 0)["wear_percent"].is_null());
        // smartctl 7.4's own summary of it, when the table is not there.
        let summary =
            json!({"smart_status": {"passed": true}, "endurance_used": {"current_percent": 91}});
        assert_eq!(smart_summary(&summary, 0)["status"], "warning");
        // An NVMe SSD keeps its own words; a disk without the figure has none.
        let nvme = json!({"smart_status": {"passed": true}, "nvme_smart_health_information_log": {"percentage_used": 96, "critical_warning": 0}});
        assert_eq!(smart_summary(&nvme, 0)["reason"], NVME_WORN);
        assert!(
            smart_summary(&json!({"smart_status": {"passed": true}}), 0)["wear_percent"].is_null()
        );
        assert_eq!(smart_summary(&nvme, 0)["reason_code"], "nvme_worn");
        // Asked of SATA disks only.
        assert!(smart_command("/dev/sda").contains(&"--log=devstat"));
        assert!(!smart_command("/dev/nvme0n1").contains(&"--log=devstat"));
        assert_eq!(smart_command("/dev/sda").last(), Some(&"/dev/sda"));
    }
    /// A SMART reading kept from the last collection is known by its finding's id, and
    /// said in this release's words; one an earlier release kept, with no id, by its words.
    /// The advice follows the id too.
    #[test]
    fn a_kept_smart_reading_is_known_by_its_finding_not_its_words() {
        let key = "id-1|/dev/sdzz";
        let kept = |reading: Value| {
            let mut cache = json!({ key: reading });
            smart("/dev/sdzz", "id-1", &mut cache, 1000.0, 3600.0)
        };
        let reworded = kept(json!({"status": "warning", "checked_at": 900.0,
            "reason_code": "spare_sectors", "reason": "Reworded"}));
        assert_eq!(
            (&reworded["reason"], &reworded["reason_code"]),
            (&json!(SPARE_SECTORS), &json!("spare_sectors"))
        );
        let old = kept(json!({"status": "fail", "checked_at": 900.0, "reason": BAD_SECTORS}));
        assert_eq!(old["reason_code"], "bad_sectors");
        let advice = health_advice("media_hdd", smart_code(&reworded), false);
        assert!(advice.starts_with(SPARE_SECTORS), "{advice}");
        assert!(health_advice("os", None, true)
            .starts_with("Its own health check (SMART) reports errors"));
    }
    /// The upgrade runs as nekoserver-upgrade@<release>; asking the plain unit
    /// "nekoserver-upgrade", which does not exist, would read a run at work as cut off.
    #[test]
    fn the_upgrade_is_asked_about_by_its_own_service() {
        let unit = |u: &str| upgrade_unit(&json!({"unit": u}));
        assert_eq!(
            unit("nekoserver-upgrade@v0.45.8Beta"),
            "nekoserver-upgrade@v0.45.8Beta"
        );
        assert_eq!(
            unit("nekoserver-upgrade@v1.0.0"),
            "nekoserver-upgrade@v1.0.0"
        );
        // A beta tag ("-beta") is asked about as its own instance, not as the plain unit.
        assert_eq!(
            unit("nekoserver-upgrade@v0.46.3-beta"),
            "nekoserver-upgrade@v0.46.3-beta"
        );
        assert_eq!(
            unit("nekoserver-upgrade@0.47.4-beta"),
            "nekoserver-upgrade@0.47.4-beta"
        );
        assert_eq!(
            unit("nekoserver-upgrade-resume"),
            "nekoserver-upgrade-resume"
        );
        for odd in [
            "nekoserver-upgrade@v1.0",
            "ssh",
            "nekoserver-upgrade@v1.0.0;x",
            "nekoserver-upgrade@v..1",
        ] {
            assert_eq!(unit(odd), "nekoserver-upgrade", "{odd}");
        }
        assert_eq!(upgrade_unit(&json!({})), "nekoserver-upgrade");
    }
    /// A two-drive Btrfs pool whose counters could not be read stays listed: left out, its
    /// open alert would be dropped as if the pool had been taken out on purpose.
    #[test]
    fn a_pool_whose_counters_cannot_be_read_stays_listed() {
        assert!(shown_as_pool(0, 2, "unknown"));
        assert!(shown_as_pool(2, 0, "healthy"));
        assert!(!shown_as_pool(0, 1, "unknown"));
        assert!(!shown_as_pool(1, 1, "healthy"));
        assert!(shown_as_pool(1, 1, "warning"));
    }
    /// The collector's own sandbox (ProtectSystem=strict) shows every drive as a read-only
    /// mount, which is no fault of the drive. Only the filesystem's own "ro" counts (what
    /// Linux sets after write errors).
    #[test]
    fn a_drive_is_read_only_by_its_filesystem_not_by_this_services_view_of_it() {
        // As /proc/self/mountinfo reads inside the collector's service.
        let sandboxed = "\
803 771 8:64 / /srv/nekoserver ro,relatime shared:1 - ext4 /dev/sde rw\n\
804 771 8:80 / /mnt/nekoserver-media ro,relatime shared:2 - ext4 /dev/sdf rw,errors=remount-ro\n\
805 803 8:64 /dashboard-state /srv/nekoserver/dashboard-state rw,relatime shared:1 - ext4 /dev/sde rw\n";
        let ssd = Path::new("/srv/nekoserver");
        let hdd = Path::new("/mnt/nekoserver-media");
        assert!(!filesystem_read_only(sandboxed, ssd));
        assert!(!filesystem_read_only(sandboxed, hdd));
        // After write errors Linux turns the filesystem itself read-only.
        let failed = "36 25 8:80 / /mnt/nekoserver-media rw,relatime shared:2 - ext4 /dev/sdf ro,errors=remount-ro\n";
        assert!(filesystem_read_only(failed, hdd));
        // Linux 6.12 and later: still "rw", with "emergency_ro".
        let emergency = "126 85 7:7 / /mnt/nekoserver-media rw,relatime - ext4 /dev/loop7 rw,errors=remount-ro,emergency_ro\n";
        assert!(filesystem_read_only(emergency, hdd));
        // A later mount on the same folder covers the earlier one; a folder that is not
        // a mount point, or a list that could not be read, says nothing.
        let covered = format!("{failed}90 25 8:96 / /mnt/nekoserver-media rw - ext4 /dev/sdg rw\n");
        assert!(!filesystem_read_only(&covered, hdd));
        assert!(!filesystem_read_only(
            failed,
            Path::new("/mnt/nekoserver-media/library")
        ));
        assert!(!filesystem_read_only("", hdd));
        // "ro" only as a whole option.
        let named = "36 25 8:80 / /mnt/x rw - ext4 /dev/sdf rw,rootcontext=robot\n";
        assert!(!filesystem_read_only(named, Path::new("/mnt/x")));
    }
    /// An XFS HDD that Linux shut down after errors stays "rw" in the mount table and
    /// answers statvfs, but a look at its top folder fails with EIO: it counts as read-only,
    /// not healthy.
    #[test]
    fn an_xfs_drive_shut_down_after_errors_counts_as_read_only() {
        let xfs =
            "170 98 7:8 / /mnt/nekoserver-media rw,relatime - xfs /dev/loop8 rw,inode64,noquota\n";
        let hdd = Path::new("/mnt/nekoserver-media");
        let shut_down = Err(std::io::Error::from_raw_os_error(libc::EIO));
        assert!(turned_read_only(xfs, hdd, &shut_down));
        // A drive that answers is read-only only by its mount table.
        let fine = fs::symlink_metadata("/");
        assert!(!turned_read_only(xfs, hdd, &fine));
        let marked = xfs.replace("rw,inode64", "ro,inode64");
        assert!(turned_read_only(&marked, hdd, &fine));
        // Another failure of the look (a folder taken away) is not a shut-down drive.
        let gone = Err(std::io::Error::from_raw_os_error(libc::ENOENT));
        assert!(!turned_read_only(xfs, hdd, &gone));
    }
    /// Drives on a network storage box. The NAS connection is shown from Linux's iSCSI
    /// sessions; a drive that turned read-only or waits for the NAS gets an alert; the SMART
    /// health of a NAS drive is the NAS's to watch.
    #[test]
    fn the_network_storage_box_is_shown_and_its_troubles_alerted() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nas-sessions-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        for (n, target, state) in [
            (1, "iqn.2026-11.lab.nas:media", "LOGGED_IN"),
            (2, "iqn.2026-11.lab.nas:backup", "FAILED"),
        ] {
            let session = root.join(format!("session{n}"));
            fs::create_dir_all(&session).unwrap();
            fs::write(session.join("targetname"), format!("{target}\n")).unwrap();
            fs::write(session.join("state"), format!("{state}\n")).unwrap();
        }
        let cfg = json!({"network_storage": {"wanted": true, "portal": "10.0.2.2:3260",
            "targets": ["iqn.2026-11.lab.nas:media", "iqn.2026-11.lab.nas:backup", "iqn.2026-11.lab.nas:gone"]}});
        let shown = network_storage(&cfg, &root);
        let states: Vec<&str> = shown["targets"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| text(&t["state"]))
            .collect();
        assert_eq!(states, ["connected", "lost", "not_connected"]);
        assert_eq!(network_storage(&json!({}), &root), Value::Null);
        let raised = alerts(&json!({"network_storage": shown,
        "storage": [
            {"id": "media_hdd", "name": "Media drive", "status": "mounted", "read_only": true, "network": true},
            {"id": "data_ssd", "name": "Apps drive", "status": "mounted", "waiting": true},
        ]}));
        let ids: Vec<&str> = raised
            .as_array()
            .unwrap()
            .iter()
            .map(|a| text(&a["id"]))
            .collect();
        assert!(
            ids.contains(&"nas:iqn.2026-11.lab.nas:backup")
                && ids.contains(&"nas:iqn.2026-11.lab.nas:gone"),
            "{ids:?}"
        );
        assert!(!ids.contains(&"nas:iqn.2026-11.lab.nas:media"));
        let read_only = raised
            .as_array()
            .unwrap()
            .iter()
            .find(|a| a["title"] == "Media drive stopped taking new files")
            .unwrap();
        assert!(text(&read_only["detail"]).contains("choose \"Check or repair a drive\", then \"Check a drive that stopped taking new files\""));
        assert!(raised
            .as_array()
            .unwrap()
            .iter()
            .any(|a| a["title"] == "Apps drive is waiting for the network storage box"));
        // A NAS drive's health is the NAS's: never a SMART alert from here.
        assert!(on_nas(
            &json!({"storage": {"media_hdd": {"network": {"transport": "iscsi"}}}}),
            "media_hdd"
        ));
        assert!(!on_nas(&json!({"storage": {"media_hdd": {}}}), "media_hdd"));
        let _ = fs::remove_dir_all(root);
    }
    /// A drive whose filesystem had errors (counted by Linux in /sys, read without waking
    /// the drive) is said, and not "back" until the count is reset by a repair.
    #[test]
    fn a_drive_with_filesystem_errors_is_said() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-ext4-errors-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("sys/sdb1")).unwrap();
        fs::write(root.join("sys/sdb1/errors_count"), "3\n").unwrap();
        fs::write(root.join("sdb1"), "").unwrap();
        let source = root.join("sdb1");
        assert_eq!(
            common::ext4_errors(source.to_str().unwrap(), &root.join("sys")),
            Some(3)
        );
        assert_eq!(common::ext4_errors("/dev/none", &root.join("sys")), None);
        let shown = alerts(
            &json!({"storage": [{"id": "media_hdd", "name": "Media drive", "status": "mounted", "fs_errors": 3}]}),
        );
        let alert = &shown.as_array().unwrap()[0];
        assert_eq!(alert["title"], "Media drive has file system errors");
        assert!(text(&alert["detail"]).contains("choose \"Check or repair a drive\", then \"Check a drive that stopped taking new files\""));
        let _ = fs::remove_dir_all(root);
    }
    /// "1 file", never "1 files".
    #[test]
    fn counts_agree_with_their_noun() {
        let row = |bad: u64| json!({"integrity": [{"id": "usb_photos", "name": "USB photo copy", "damaged": bad, "files": ["a.jpg"]}]});
        assert_eq!(
            alerts(&row(1))[0]["title"],
            "USB photo copy: 1 file failed the file check or is missing"
        );
        assert_eq!(
            alerts(&row(2))[0]["title"],
            "USB photo copy: 2 files failed the file check or are missing"
        );
        assert!(!alerts(&row(2))[0].to_string().contains("a.jpg"));
        // Files the USB drive has no room for are said as that, with what to do.
        let said = partial_reason(
            &json!({"in_use": 0, "unsupported_names": 0, "no_room": 2, "files": ["a/film.mkv"]}),
        );
        assert!(said.starts_with("2 files were not copied"), "{said}");
        assert!(
            said.contains(
                "not copied. 2 are too big for the space left on the USB backup drive. Use a bigger USB drive"
            ),
            "{said}"
        );
        assert!(partial_reason(&json!({"in_use": 1, "files": ["a.docx"]}))
            .starts_with("1 file was not copied"));
    }
    /// The Steam Big Picture card only where the TV step set it up.
    #[test]
    fn the_tv_is_set_up_only_with_its_report() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-collect-tv-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports")).unwrap();
        // As the collector's settings carry it (modules/dashboard.py collector_settings):
        // "tv": {"wanted": ...}; null when setup never asked (the report then decides).
        let on = json!({"tv": {"wanted": true}});
        let off = json!({"tv": {"wanted": false}});
        let never_asked = json!({"tv": {"wanted": null}});
        assert_eq!(tv(&never_asked, Some(&data)), json!({"set_up": false}));
        assert_eq!(
            tv(&on, Some(&data)),
            json!({"set_up": false}),
            "setup stopped before it"
        );
        fs::write(data.join("reports/tv-setup.json"), "{}").unwrap();
        assert_eq!(tv(&on, Some(&data)), json!({"set_up": true}));
        assert_eq!(tv(&never_asked, Some(&data)), json!({"set_up": true}));
        assert_eq!(
            tv(&off, Some(&data)),
            json!({"set_up": false}),
            "switched off later"
        );
        assert_eq!(
            tv(&on, None),
            json!({"set_up": null}),
            "SSD missing: not known"
        );
        assert_eq!(tv(&off, None), json!({"set_up": false}));
        let _ = fs::remove_dir_all(data);
    }
    /// A HDD under LVM or LUKS has its one disk found, so its SMART health is read instead
    /// of "Physical disk mapping unavailable".
    #[test]
    fn the_disk_under_an_encrypted_or_lvm_volume_is_found() {
        // lsblk -s -n -r -o NAME,TYPE /dev/mapper/media (LVM on LUKS on a partition).
        let one = "vg-media lvm\nluks-1234 crypt\nsdb1 part\nsdb disk\n";
        assert_eq!(disk_under(one).as_deref(), Some("/dev/sdb"));
        // The same disk listed twice (two partitions of it under one volume) is one.
        let twice = "vg-media lvm\nsdb1 part\nsdb disk\nsdb2 part\nsdb disk\n";
        assert_eq!(disk_under(twice).as_deref(), Some("/dev/sdb"));
        assert_eq!(
            disk_under("vg-media lvm\nsdb1 part\nsdb disk\nsdc1 part\nsdc disk\n"),
            None
        );
        assert_eq!(disk_under(""), None);
        assert_eq!(disk_under("loop0 disk\n"), None);
        for source in ["/dev/mapper/vg-media", "/dev/mapper/luks-1234", "/dev/dm-3"] {
            assert!(mapped(source), "{source}");
        }
        for source in ["/dev/sdb1", "/dev/mapper/../sda", "/dev/mapper/a b"] {
            assert!(!mapped(source), "{source}");
        }
        assert!(!NO_ONE_DISK.contains("mapping"));
    }
    /// A drive at exactly 90.0% gets the alert (>= 90) without saying "Over 90% used".
    #[test]
    fn a_drive_at_ninety_percent_is_not_said_to_be_over_it() {
        for id in ["media_hdd", "data_ssd", "d3"] {
            let said = space_advice(id, false);
            assert!(said.starts_with("It is 90% or more full."), "{said}");
        }
    }
    /// Photos fill the drive they are on. Its alert names the photos too, and says that
    /// photos deleted in Immich free room only once they leave Immich's Trash (30 days).
    #[test]
    fn a_full_drive_with_the_photos_says_how_immichs_trash_frees_room() {
        let cfg = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "photos": {"deploy_immich": true}});
        assert!(
            holds_photos(&cfg, Path::new("/srv/nekoserver")),
            "the SSD by default"
        );
        assert!(!holds_photos(&cfg, Path::new("/mnt/nekoserver-media")));
        let mut on_media = cfg.clone();
        on_media["locations"] = json!({"photos": "media"});
        assert!(holds_photos(&on_media, Path::new("/mnt/nekoserver-media")));
        assert!(!holds_photos(&on_media, Path::new("/srv/nekoserver")));
        let mut off = cfg.clone();
        off["photos"]["deploy_immich"] = json!(false);
        assert!(!holds_photos(&off, Path::new("/srv/nekoserver")));
        let detail = |photos: bool, used: f64| {
            let mut row = json!({"id": "data_ssd", "name": "Apps drive", "status": "mounted",
                "used_percent": used});
            if photos {
                row["photos"] = json!(true);
            }
            let all = alerts(&json!({"storage": [row]}));
            let found = all
                .as_array()
                .unwrap()
                .iter()
                .find(|a| a["id"] == "space:data_ssd")
                .cloned();
            text(&found.expect("a space alert")["detail"]).to_string()
        };
        for used in [92.0, 98.0] {
            assert!(
                detail(true, used).contains("once they leave Immich's Trash"),
                "{used}"
            );
            assert!(detail(true, used).contains("Empty trash"), "{used}");
            assert!(!detail(false, used).contains("Immich"), "{used}");
        }
    }

    /// The backup cards' job is a row of the Backups page like the others, with what it
    /// left out, and the set comes with the readings; neither is there while the switch is
    /// off, so a server without them reads the same as one that never had them.
    #[test]
    fn the_backup_cards_are_listed_like_the_other_jobs_only_while_switched_on() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-cards-row-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        fs::create_dir_all(data.join("cards")).unwrap();
        let off = json!({"data_mount": data.to_string_lossy()});
        let on = json!({"data_mount": data.to_string_lossy(), "cards": {"enabled": true}});
        let ids = |cfg: &Value| -> Vec<String> {
            backups(cfg, 1000.0, true, None)
                .as_array()
                .unwrap()
                .iter()
                .map(|r| text(&r["id"]).to_string())
                .collect()
        };
        assert!(!ids(&off).contains(&"cards".to_string()));
        assert_eq!(ids(&on).last().map(String::as_str), Some("cards"));
        assert_eq!(crate::cards::status::reading(&off, &data, true), None);
        // As the job records a run that filled the newest card (backup::execute_with).
        let saved = json!({"job": "cards", "status": "partial", "started_at": 900.0, "last_partial": 950.0,
            "missing": ["Card 2 is full. Plug in a new card. It becomes card 3"]});
        fs::write(data.join("reports/jobs/cards.json"), saved.to_string()).unwrap();
        let rows = backups(&on, 1000.0, true, None);
        let row = rows
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["id"] == "cards")
            .unwrap();
        assert_eq!(row["status"], "partial");
        assert_eq!(
            row["reason"],
            "Card 2 is full. Plug in a new card. It becomes card 3."
        );
        assert_eq!(row["unit"], "nekoserver-cards.service");
        let status = json!({"format": "neko-cards-v1", "set_name": "NekoServer cards", "full_card": 2, "cards": []});
        fs::write(data.join("cards/status.json"), status.to_string()).unwrap();
        let reading = crate::cards::status::reading(&on, &data, true).unwrap();
        assert_eq!(reading["set"]["full_card"], 2);
        // The app SSD away: the set is not read, and not said to be empty either.
        assert_eq!(
            crate::cards::status::reading(&on, &data, false).unwrap()["set"],
            json!({})
        );
        let _ = fs::remove_dir_all(&data);
    }

    /// A full card is one warning that names the card to put in, a run that stopped is a
    /// warning too (nothing on the cards is lost), and a set left unwritten for 30 days gets
    /// a quiet reminder, only while the switch is on.
    #[test]
    fn a_full_card_and_a_set_left_unwritten_are_warnings_that_say_what_to_do() {
        let day = 86400.0;
        let row = |status: &str| {
            json!({"id": "cards", "name": "Backup cards", "status": status,
            "reason": "Card 2 is full. Plug in a new card. It becomes card 3"})
        };
        let set = |full: Value, last: f64| {
            json!({"enabled": true, "set": {"cards": [{"number": 2}],
            "full_card": full, "last_write_at": last, "started_at": 0.0}})
        };
        let now = 100.0 * day;
        let shown = alerts(
            &json!({"generated_at": now, "backups": [row("partial")], "cards": set(json!(2), now - day)}),
        );
        let shown = shown.as_array().unwrap();
        assert_eq!(shown.len(), 1, "{shown:?}");
        assert_eq!(shown[0]["id"], "backup:cards");
        assert_eq!(shown[0]["level"], "warning");
        assert_eq!(
            shown[0]["title"],
            "Card 2 is full. Plug in a new card. It becomes card 3"
        );
        let pulled = alerts(
            &json!({"generated_at": now, "backups": [row("fail")], "cards": set(Value::Null, now - day)}),
        );
        assert_eq!(
            (pulled[0]["level"].as_str(), pulled[0]["title"].as_str()),
            (Some("warning"), Some("Backup cards failed"))
        );
        // The reminder: after 30 days without a card written, not before, not when off.
        let quiet = |s: Value| -> Vec<String> {
            alerts(&s)
                .as_array()
                .unwrap()
                .iter()
                .map(|a| text(&a["id"]).to_string())
                .collect()
        };
        assert_eq!(
            quiet(json!({"generated_at": now, "cards": set(Value::Null, now - 31.0 * day)})),
            ["cards:quiet"]
        );
        assert!(
            quiet(json!({"generated_at": now, "cards": set(Value::Null, now - 29.0 * day)}))
                .is_empty()
        );
        let never = json!({"enabled": true, "set": {"cards": [{"number": 1}], "started_at": now - 40.0 * day}});
        assert_eq!(
            quiet(json!({"generated_at": now, "cards": never})),
            ["cards:quiet"]
        );
        assert!(quiet(json!({"generated_at": now})).is_empty());
        let none_yet = json!({"enabled": true, "set": {"cards": [], "started_at": 0.0}});
        assert!(
            quiet(json!({"generated_at": now, "cards": none_yet})).is_empty(),
            "no card enrolled yet"
        );
        let said =
            alerts(&json!({"generated_at": now, "cards": set(Value::Null, now - 31.0 * day)}));
        assert!(text(&said[0]["detail"]).contains("leave it in overnight"));
    }
}
/// Pins what `metrics`, `applications` and `alerts` do, so splitting them into short
/// functions cannot change their behaviour.
#[cfg(test)]
mod behaviour_pins {
    use super::*;

    #[test]
    fn the_host_readings_are_plausible_and_the_cpu_use_needs_an_earlier_sample() {
        // No earlier sample: no CPU use yet, and this reading is the next one's sample.
        let (host, sample) = metrics(&json!({}));
        assert!(host["cpu_percent"].is_null());
        if Path::new("/proc/stat").exists() {
            assert!(sample["total"].as_u64().is_some() && sample["idle"].as_u64().is_some());
            assert!(sample["idle"].as_u64() <= sample["total"].as_u64());
            assert!(sample["boot"].is_string());
            // An earlier sample of the same boot: a share of 0 to 100.
            let earlier = json!({"total": 0, "idle": 0, "boot": sample["boot"]});
            let (host, _) = metrics(&earlier);
            let cpu = host["cpu_percent"].as_f64().unwrap();
            assert!((0.0..=100.0).contains(&cpu), "{cpu}");
            // Another boot's sample says nothing about this one.
            let other = json!({"total": 0, "idle": 0, "boot": "another boot"});
            assert!(metrics(&other).0["cpu_percent"].is_null());
            // A sample from later than now (counters went back): not a share.
            let ahead = json!({"total": u64::MAX, "idle": 0, "boot": sample["boot"]});
            assert!(metrics(&ahead).0["cpu_percent"].is_null());
        } else {
            assert_eq!(sample, json!({}));
        }
        // Every field is there, read or null.
        for key in [
            "cpu_percent",
            "memory_percent",
            "memory_used",
            "memory_total",
            "temperature",
            "uptime_seconds",
            "cpu_model",
        ] {
            assert!(host.get(key).is_some(), "{key}");
        }
        if let (Some(used), Some(total)) =
            (host["memory_used"].as_u64(), host["memory_total"].as_u64())
        {
            assert!(used <= total);
            let percent = host["memory_percent"].as_f64().unwrap();
            assert!((0.0..=100.0).contains(&percent));
        }
        if let Some(t) = host["temperature"].as_f64() {
            assert!((-10.0..=150.0).contains(&t));
        }
    }

    #[test]
    fn an_app_without_its_container_is_not_set_up_or_not_known() {
        let root = crate::testkit::temp_dir().join(format!("neko-apps-pin-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let cfg = json!({"nextcloud": {"enabled": true}});
        let state = |data: Option<&Path>| {
            let (rows, _, _) = applications(&cfg, None, data);
            let rows = rows.as_array().unwrap().clone();
            // Only the apps chosen at setup are listed.
            assert_eq!(rows.len(), 1, "{rows:?}");
            let row = rows[0].clone();
            assert_eq!(row["id"], "nextcloud");
            // No container: nothing to say of its health or what it uses.
            assert_eq!(row["health"], "unknown");
            assert!(row["cpu_percent"].is_null() && row["memory_used"].is_null());
            row["state"].as_str().unwrap().to_string()
        };
        // Setup never got to it (no Compose file on the app SSD): that, whether or not
        // Docker answers.
        assert_eq!(state(Some(&root)), "not_set_up");
        // Set up: Docker's answer decides (no container, or none known while Docker does
        // not answer). An SSD not mounted (None) takes the same way; each call waits for
        // Docker, so it is not asked a third time.
        fs::create_dir_all(root.join("compose/nextcloud")).unwrap();
        fs::write(
            root.join("compose/nextcloud/compose.yaml"),
            "services: {}\n",
        )
        .unwrap();
        let said = state(Some(&root));
        assert!(said == "missing" || said == "unknown", "{said}");
        fs::remove_dir_all(root).unwrap();
    }

    /// A server with something wrong in every part the alerts look at.
    fn everything_wrong() -> Value {
        json!({
            "time_zone": {"schedules": "Europe/London", "this_pc": "Asia/Tokyo"},
            "backup_place": {"same_drive": true},
            "setup": {"unfinished": [{"id": "apps", "title": "the apps"}]},
            "notifications": {"status": "fail", "reason": "unreachable"},
            "battery": {"discharging": true, "percent": 40, "charger": false},
            "home_network": {"status": "moved", "address": "192.168.1.5"},
            "heartbeat": {"status": "stale"},
            "tailscale": {"state": "Stopped"},
            "startup": [
                {"unit": "docker.service", "name": "Docker", "active": "failed", "enabled": false},
                {"unit": "nekoserver-archive.timer", "name": "Photo archive", "active": "failed", "enabled": false}
            ],
            "storage": [
                {"id": "media", "name": "Media drive", "status": "missing"},
                {"id": "data", "name": "Apps drive", "status": "mounted", "used_percent": 98, "smart": {"status": "warning", "reason": "worn"}},
                {"id": "nas", "name": "NAS drive", "status": "mounted", "read_only": true, "network": true, "held_by_nas_watch": true},
                {"id": "os", "name": "System disk", "status": "mounted", "fs_errors": 2}
            ],
            "network_storage": {"targets": [{"target": "iqn.2026-01.nas:media", "state": "down"}], "portal": "10.0.0.2"},
            "arrays": [
                {"id": "md0", "name": "Pool", "status": "rebuilding", "reason": "one drive was replaced", "progress": 50, "holds_names": ["Apps drive"]},
                {"id": "md1", "name": "Mirror", "status": "warning", "reason": "mismatches", "mismatches": 3},
                {"id": "md2", "name": "Spare", "status": "failing", "reason": "errors"}
            ],
            "metrics": {"memory_percent": 95, "temperature": 101, "temperature_crit": 100},
            "applications": [
                {"id": "jellyfin", "name": "Jellyfin", "state": "exited", "health": "unknown"},
                {"id": "navidrome", "name": "Navidrome", "state": "running", "health": "healthy", "responding": false},
                {"id": "immich", "name": "Immich", "state": "running", "health": "healthy"}
            ],
            "backups": [
                {"id": "archive", "name": "Photo archive", "status": "fail", "reason": "it failed"},
                {"id": "external", "name": "USB backup", "status": "fail", "usb_away": true},
                {"id": "maintenance", "name": "Monthly", "status": "partial", "rolled_back": true, "timer": {"installed": true}},
                {"id": "music", "name": "Music", "status": "fail", "blocked": "waits for the drive"}
            ],
            "backup_key": false,
            "integrity": [{"id": "usb", "name": "USB drive", "damaged": 1, "disagree": 2}],
            "updates": [{"app": "immich", "name": "Immich", "available": "v3", "current": "v2"}],
            "media": {"status": "stale", "counts": {"fail": 1}, "checks": [{"key": "jellyfin", "name": "Jellyfin", "status": "fail"}]}
        })
    }

    #[test]
    fn every_alert_is_raised_in_the_same_order_with_the_same_words() {
        let shown = alerts(&everything_wrong());
        let rows = shown.as_array().unwrap();
        let ids: Vec<&str> = rows.iter().map(|a| a["id"].as_str().unwrap()).collect();
        assert_eq!(ids, PINNED_IDS, "{ids:#?}");
        let levels: Vec<&str> = rows.iter().map(|a| a["level"].as_str().unwrap()).collect();
        assert_eq!(levels, PINNED_LEVELS, "{levels:#?}");
        // The words too: a digest of every title and detail, in order.
        let words: String = rows
            .iter()
            .map(|a| format!("{}\n{}\n", text(&a["title"]), text(&a["detail"])))
            .collect();
        use sha2::Digest;
        let digest = format!("{:x}", sha2::Sha256::digest(words.as_bytes()));
        assert_eq!(digest, PINNED_WORDS, "{words}");
    }
    const PINNED_IDS: &[&str] = &[
        "mount:media",
        "space:data",
        "smart:data",
        "mount:nas",
        "timezone:changed",
        "backup:same-drive",
        "setup:apps",
        "notifications:delivery",
        "battery",
        "home-network",
        "heartbeat:delivery",
        "tailscale:off",
        "startup:docker.service:failed",
        "startup:docker.service",
        "startup:nekoserver-archive.timer:failed",
        "nas:iqn.2026-01.nas:media",
        "array-lost:md0",
        "array-rebuild:md0",
        "array-errors:md1",
        "array-errors:md2",
        "memory-pressure",
        "temperature",
        "nas:hold",
        "app:navidrome",
        "backup:archive",
        "backup:external",
        "backup:maintenance",
        "backup-key",
        "integrity:usb",
        "major-update:immich",
        "media-stale",
        "media-failure",
    ];
    const PINNED_LEVELS: &[&str] = &[
        "critical", "critical", "warning", "critical", "warning", "warning", "warning", "warning",
        "warning", "warning", "warning", "warning", "critical", "warning", "warning", "critical",
        "critical", "warning", "warning", "critical", "warning", "critical", "critical",
        "critical", "critical", "warning", "warning", "warning", "critical", "warning", "warning",
        "warning",
    ];
    const PINNED_WORDS: &str = "16a392c38146b422133dcfe2f5aa6de211831646c6e55afe76ae1f89191cbb3a";
}
/// Tests of the short functions split out of `applications` and `backups`.
#[cfg(test)]
mod split_helpers {
    use super::*;

    #[test]
    fn one_container_says_its_state_health_and_time_up() {
        let starts = vec![("abc123full".to_string(), 1000.0)];
        let up = json!({"State": "running", "Status": "Up 5 minutes (healthy)", "ID": "abc123"});
        assert_eq!(
            container_state(&up, &starts, 1060.0),
            ("running", "healthy", Some(60.0))
        );
        // A start dated after now counts as just started.
        assert_eq!(container_state(&up, &starts, 900.0).2, Some(0.0));
        // A state Docker never says, and a container without an ID: not matched to a start.
        let odd = json!({"State": "weird", "Status": "Up (unhealthy)", "ID": ""});
        assert_eq!(
            container_state(&odd, &starts, 1060.0),
            ("unknown", "unhealthy", None)
        );
        for (status, health) in [
            ("Up (health: starting)", "starting"),
            ("Exited (0) 2 hours ago", "not_defined"),
        ] {
            let v = json!({"State": "exited", "Status": status, "ID": "zzz"});
            assert_eq!(container_state(&v, &starts, 0.0), ("exited", health, None));
        }
    }

    #[test]
    fn an_apps_load_is_its_containers_together() {
        let mut containers = serde_json::Map::new();
        for (id, app) in [
            ("aaa", "jellyfin"),
            ("bbb", "jellyfin"),
            ("ccc", "immich"),
            ("ddd", "jellyfin"),
        ] {
            containers.insert(id.into(), json!(app));
        }
        // ddd was not measured: it adds nothing.
        let usage = std::collections::HashMap::from([
            ("aaa".to_string(), (1.25, 100.0)),
            ("bbb".to_string(), (2.5, 50.0)),
            ("ccc".to_string(), (9.0, 9.0)),
        ]);
        assert_eq!(
            app_load(&containers, &usage, "jellyfin"),
            (json!(round(3.75)), json!(150.0))
        );
        assert_eq!(
            app_load(&containers, &usage, "navidrome"),
            (Value::Null, Value::Null)
        );
    }

    #[test]
    fn a_jobs_report_gives_its_status_its_limit_and_its_reason() {
        assert_eq!(job_status(&json!({"status": "pass"}), false), "pass");
        assert_eq!(job_status(&json!({"status": "odd"}), false), "unknown");
        assert_eq!(job_status(&json!({}), false), "unknown");
        // An update undone: done in part, whatever the report says.
        assert_eq!(job_status(&json!({"status": "pass"}), true), "partial");

        let every = |minutes: u64| json!({"photos": {"archive_interval_minutes": minutes}});
        assert_eq!(job_max(&every(60), "archive", true, 100.0), 864000.0);
        assert_eq!(job_max(&every(60), "archive", false, 100.0), 7200.0);
        assert_eq!(job_max(&every(60), "archive", false, 1e6), 1e6);
        // Out of the setting's range (15 minutes to a week): the job's own limit.
        assert_eq!(job_max(&every(10), "archive", false, 100.0), 100.0);
        assert_eq!(job_max(&every(10081), "archive", false, 100.0), 100.0);
        assert_eq!(job_max(&every(15), "archive", false, 100.0), 1800.0);
        assert_eq!(job_max(&every(60), "music", false, 100.0), 100.0);

        let none = json!({});
        assert_eq!(
            job_reason("music", &none, ("pass", false), false, false),
            None
        );
        assert_eq!(
            job_reason("music", &none, ("pass", false), true, false).as_deref(),
            Some("It hasn't completed yet.")
        );
        assert_eq!(
            job_reason("music", &none, ("pass", false), true, true),
            Some(overdue_reason(
                "music",
                "It hasn't completed once since it was set up."
            ))
        );
        assert_eq!(
            job_reason("music", &none, ("pass", false), false, true),
            Some(overdue_reason(
                "music",
                "It is overdue: its last completed run was too long ago."
            ))
        );
        // The report's own word comes first: a failure, an undone update, a part done.
        let saved = json!({"missing": ["a"], "error": "x"});
        assert_eq!(
            job_reason("music", &saved, ("partial", false), true, true),
            Some(partial_reason(&saved["missing"]))
        );
        assert_eq!(
            job_reason("updates", &saved, ("partial", true), true, true),
            Some(undone_reason(&saved))
        );
        assert_eq!(
            job_reason("external", &saved, ("fail", true), true, true),
            Some(with_full_usb_advice("external", failure_reason(&saved)))
        );
    }
}
/// An upgrade that failed and could not be put back: one alert, with its three parts.
#[cfg(test)]
mod way_back_tests {
    use super::*;

    fn reading(phase: &str, previous: &str) -> Value {
        json!({
            "nekoserver_release": {"upgrade_progress": {"phase": phase, "previous": previous}},
            "backups": [{"id": "upgrade", "name": "NekoServer upgrade", "status": "fail", "reason": "It failed: x"}],
            "applications": [
                {"id": "jellyfin", "name": "Jellyfin", "state": "running"},
                {"id": "immich", "name": "Immich", "state": "running"},
                {"id": "sonarr", "name": "Sonarr", "state": "exited"},
            ],
        })
    }
    fn upgrades(s: &Value) -> Vec<Value> {
        alerts(s)
            .as_array()
            .unwrap()
            .iter()
            .filter(|a| a["id"] == WAY_BACK_ALERT)
            .cloned()
            .collect()
    }

    #[test]
    fn a_way_back_that_stopped_says_what_failed_what_runs_and_what_to_do() {
        let found = upgrades(&reading("back_failed", "/srv/x/releases/v2.0.0"));
        assert_eq!(found.len(), 1, "{found:?}");
        assert_eq!(found[0]["level"], "critical");
        assert_eq!(
            found[0]["title"],
            "The NekoServer upgrade failed, and so did going back to v2.0.0"
        );
        assert_eq!(
            found[0]["detail"],
            "NekoServer has stopped trying. Running now: Jellyfin and Immich. App updates and the monthly check are paused. To fix it, run this in a terminal on your server: sudo bash /srv/x/releases/v2.0.0/install.sh"
        );
        // Still trying: the upgrade's own row speaks for it.
        let trying = upgrades(&reading("going_back", "/srv/x/releases/v2.0.0"));
        assert_eq!(trying[0]["title"], "NekoServer upgrade failed");
    }
    #[test]
    fn a_damaged_record_and_no_running_app_still_give_the_command() {
        let mut s = reading("back_failed", "");
        s["applications"] = json!([]);
        let found = upgrades(&s);
        assert_eq!(
            found[0]["title"],
            "The NekoServer upgrade failed, and so did going back"
        );
        let detail = text(&found[0]["detail"]);
        assert!(
            detail.contains("The Apps page shows how your apps are."),
            "{detail}"
        );
        assert!(detail.ends_with("sudo bash install.sh"), "{detail}");
    }
}
/// What each row of `backups` takes from its job's report and setting, pinned so the
/// split of `job_row` cannot change it. Only what systemd's answers can't change is
/// asked (the test PC has none of the timers).
#[cfg(test)]
mod job_pins {
    use super::*;

    #[test]
    fn each_job_row_reads_its_own_report_unit_and_setting() {
        let root = crate::testkit::temp_dir().join(format!("neko-jobs-pin-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let jobs = root.join("reports/jobs");
        fs::create_dir_all(&jobs).unwrap();
        let report = |key: &str, saved: Value| {
            fs::write(jobs.join(format!("{key}.json")), saved.to_string()).unwrap()
        };
        // The weekly photo schedule: the archive's row reads the database job's report,
        // and names its unit.
        report(
            "database",
            json!({"status": "fail", "reason": "the database copy failed", "started_at": 900.0}),
        );
        report(
            "archive",
            json!({"status": "pass", "last_success": 990.0, "started_at": 980.0}),
        );
        // An update undone after the apps did not start well.
        report(
            "updates",
            json!({"status": "fail", "rolled_back": true, "reason": "Jellyfin did not start", "started_at": 900.0}),
        );
        // The upgrade's own instance, from its report.
        report(
            "upgrade",
            json!({"status": "running", "unit": "nekoserver-upgrade@v0.52.2", "started_at": 990.0}),
        );
        let cfg = json!({
            "data_mount": root.to_str().unwrap(),
            "photos": {"deploy_immich": true, "backup_schedule": "weekly"},
            "music": {"backup_enabled": false}
        });
        let rows = backups(&cfg, 1000.0, true, None);
        let row = |key: &str| {
            rows.as_array()
                .unwrap()
                .iter()
                .find(|r| r["id"] == key)
                .unwrap()
                .clone()
        };
        let archive = row("archive");
        assert_eq!(archive["unit"], "nekoserver-immich-db-backup.service");
        assert_eq!(archive["status"], "fail");
        assert_eq!(archive["last_attempt"], 900.0);
        let saved =
            json!({"status": "fail", "reason": "the database copy failed", "started_at": 900.0});
        assert_eq!(
            archive["reason"],
            json!(with_full_usb_advice("archive", failure_reason(&saved)))
        );
        let updates = row("updates");
        assert_eq!(updates["rolled_back"], true);
        assert!(updates.get("usb_away").is_none() && updates.get("blocked").is_none());
        let upgrade = row("upgrade");
        assert_eq!(upgrade["unit"], "nekoserver-upgrade@v0.52.2.service");
        // The upgrade has no schedule of its own; the page is told so.
        assert_eq!(upgrade["scheduled"], false);
        assert!(archive.get("scheduled").is_none());
        // Switched off: disabled, with why, and no restore tests.
        let music = row("music");
        assert_eq!(music["status"], "disabled");
        assert_eq!(
            music["reason"],
            "Off, because the music backup is turned off in your settings"
        );
        assert_eq!(music["restore"], json!([]));
        assert!(music.get("unit").is_none());
        // The app SSD away: no report is read, whatever is on it.
        let blind = backups(&cfg, 1000.0, false, Some("apps drive"));
        let archive = blind
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["id"] == "archive")
            .unwrap();
        assert!(archive["last_attempt"].is_null() && archive["last_success"].is_null());
        assert!(text(&archive["blocked"]).starts_with("The apps drive is not connected"));
        fs::remove_dir_all(root).unwrap();
    }
}

/// Tests of the split-out readers and alerts, each pinning one decision.
#[cfg(test)]
mod split_tests {
    use super::*;

    /// Bazarr's link row names the apps it does not reach, and the alert is chosen by
    /// them: one whole message per case. A row that reaches both, or no row, says nothing.
    #[test]
    fn bazarr_not_reaching_sonarr_or_radarr_is_one_whole_alert() {
        let row = json!({"result": "needs_setup", "sonarr_reached": false, "radarr_reached": true});
        assert_eq!(unreached(&row), ["sonarr"]);
        assert!(unreached(&json!({"result": "pass"})).is_empty());
        let said = |apps: Value| {
            let mut out = Alerts(vec![]);
            let s = json!({"media": {"checks": [
                {"key": "bazarr", "status": "pass"},
                {"key": "bazarr", "status": "needs_setup", "unreached": apps}]}});
            subtitle_alerts(&mut out, &s);
            out.0
                .iter()
                .map(|a| text(&a["title"]).to_string())
                .collect::<Vec<_>>()
        };
        assert_eq!(said(json!(["sonarr"])), [SUBTITLES_NO_SONARR.0]);
        assert_eq!(said(json!(["radarr"])), [SUBTITLES_NO_RADARR.0]);
        assert_eq!(said(json!(["sonarr", "radarr"])), [SUBTITLES_NO_BOTH.0]);
        assert!(said(json!([])).is_empty());
        assert!(crate::notify::label_of("subtitles:unreached").is_some());
    }

    fn folder(name: &str) -> PathBuf {
        let dir = crate::testkit::temp_dir()
            .join(format!("neko-collect-split-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    /// What sensor_temperature makes of the chip file `file` holding `value`.
    fn reading(chip: &Path, file: &str, value: &str) -> Option<(f64, Option<f64>)> {
        fs::write(chip.join(file), value).unwrap();
        let entry = fs::read_dir(chip)
            .unwrap()
            .flatten()
            .find(|e| e.file_name() == file)
            .unwrap();
        let read = sensor_temperature(chip, &entry);
        fs::remove_file(chip.join(file)).unwrap();
        read
    }

    /// Only a temp*_input file is a temperature, from -10 °C to 150 °C, with the chip's
    /// critical limit only when it is from 40 °C to 150 °C.
    #[test]
    fn a_sensor_counts_only_as_a_real_temperature_input() {
        let chip = folder("sensor");
        fs::write(chip.join("temp1_crit"), "100000").unwrap();
        assert_eq!(
            reading(&chip, "temp1_input", "45000"),
            Some((45.0, Some(100.0)))
        );
        assert_eq!(
            reading(&chip, "temp1_input", "-5000"),
            Some((-5.0, Some(100.0)))
        );
        assert_eq!(reading(&chip, "temp1_input", "151000"), None);
        assert_eq!(reading(&chip, "temp1_input", "-11000"), None);
        assert_eq!(reading(&chip, "temp1_max", "45000"), None);
        assert_eq!(reading(&chip, "fan1_input", "45000"), None);
        fs::write(chip.join("temp1_crit"), "200000").unwrap();
        assert_eq!(reading(&chip, "temp1_input", "45000"), Some((45.0, None)));
        let _ = fs::remove_dir_all(&chip);
    }

    fn record(project: &str, service: &str) -> Container {
        let labels = [
            (
                "com.docker.compose.project".to_string(),
                project.to_string(),
            ),
            (
                "com.docker.compose.service".to_string(),
                service.to_string(),
            ),
        ];
        (labels.into_iter().collect(), json!({}))
    }

    /// An app is its own one container (Immich's is its server); none is set up, unknown
    /// or missing; two are ambiguous.
    #[test]
    fn an_app_is_found_only_as_its_own_one_container() {
        assert_eq!(compose_service("immich"), "immich-server");
        assert_eq!(compose_service("jellyfin"), "jellyfin");
        let state = |records: &[Container], app: &str, code: i32, data: Option<&Path>| {
            app_state(records, app, (code, data), (&[], 0.0))
                .0
                .to_string()
        };
        let immich = [record("neko-immich", "immich-server")];
        let one = state(&immich, "immich", 0, None);
        assert!(one != "missing" && one != "ambiguous", "{one}");
        let elsewhere = [record("neko-jellyfin", "immich-server")];
        assert_eq!(state(&elsewhere, "immich", 0, None), "missing");
        let database = [record("neko-immich", "database")];
        assert_eq!(state(&database, "immich", 0, None), "missing");
        assert_eq!(state(&[], "immich", 1, None), "unknown");
        let data = folder("apps");
        assert_eq!(state(&[], "jellyfin", 0, Some(&data)), "not_set_up");
        fs::create_dir_all(data.join("compose/jellyfin")).unwrap();
        fs::write(data.join("compose/jellyfin/compose.yaml"), "").unwrap();
        assert_eq!(state(&[], "jellyfin", 0, Some(&data)), "missing");
        assert_eq!(state(&[], "jellyfin", 1, Some(&data)), "unknown");
        let twice = [
            record("neko-jellyfin", "jellyfin"),
            record("neko-jellyfin", "jellyfin"),
        ];
        assert_eq!(state(&twice, "jellyfin", 0, None), "ambiguous");
        let _ = fs::remove_dir_all(&data);
    }

    /// A media app chosen at setup counts whatever the rest of the settings say.
    #[test]
    fn a_chosen_media_app_counts_on_its_own() {
        assert!(chosen_app(&json!({}), &["jellyfin"], "jellyfin"));
        assert!(!chosen_app(&json!({}), &[], "jellyfin"));
        assert!(chosen_app(
            &json!({"nextcloud":{"enabled":true}}),
            &[],
            "nextcloud"
        ));
        assert!(!chosen_app(
            &json!({"nextcloud":{"enabled":true}}),
            &[],
            "jellyfin"
        ));
        let photos = json!({"photos":{"deploy_immich":true}});
        assert!(chosen_app(&photos, &[], "immich"));
        assert!(!chosen_app(&photos, &[], "jellyfin"));
    }

    fn alerts(add: impl Fn(&mut Alerts)) -> Vec<(String, String)> {
        let mut out = Alerts(Vec::new());
        add(&mut out);
        out.0
            .iter()
            .map(|a| (text(&a["id"]).to_string(), text(&a["title"]).to_string()))
            .collect()
    }

    /// A lost drive is said; a warning only with a mismatch or from ERRORS_ALERTED
    /// errors on.
    #[test]
    fn an_array_warns_only_on_real_trouble() {
        let array = |status: &str, mismatches: u64, errors: u64| {
            json!({"id":"hdd","name":"Media drives","status":status,"reason":"r",
                   "mismatches":mismatches,"members":[{"errors":errors},{"errors":0}]})
        };
        let said = |a: Value| alerts(|out| array_alert(out, &a));
        assert_eq!(
            said(array("degraded", 0, 0)),
            vec![(
                "array-lost:hdd".to_string(),
                "Media drives has lost a drive".to_string()
            )]
        );
        let limit = crate::array_health::ERRORS_ALERTED;
        assert_eq!(said(array("warning", 0, limit)).len(), 1);
        assert_eq!(said(array("warning", 1, 0)).len(), 1);
        assert!(said(array("warning", 0, limit - 1)).is_empty());
        assert!(said(array("warning", 0, 0)).is_empty());
    }

    /// Filesystem errors are said for a data drive from one error on, never for the
    /// system drive.
    #[test]
    fn filesystem_errors_are_said_from_the_first_one() {
        let said = |id: &str, errors: u64| {
            let d = json!({"id":id,"name":"Apps drive","status":"mounted","fs_errors":errors});
            alerts(|out| drive_state_alert(out, &d, (&[], &[]), &[]))
                .into_iter()
                .any(|(_, title)| title.ends_with("has file system errors"))
        };
        assert!(said("data", 1));
        assert!(!said("data", 0));
        assert!(!said("os", 1));
    }
    /// A drive d3 pulled while the server runs keeps its mount, on a device that is gone:
    /// it reads as away (not "another drive in its place"), and the apps still running with
    /// files there are named in its alert, not shown as fine.
    #[test]
    fn a_drive_pulled_while_the_server_runs_is_away_with_its_running_apps_named() {
        let gone = |p: &Path| p != Path::new("/dev/sdc1");
        assert!(dead_mount("     xfs /dev/sdc1", &gone));
        assert!(dead_mount("abcd btrfs /dev/sdc1[/@]", &gone));
        assert!(!dead_mount("abcd xfs /dev/sdd1", &gone));
        assert!(!dead_mount("", &gone));
        assert!(!dead_mount("nfs-1 nfs4 nas:/media", &gone));
        let source = include_str!("collect.rs");
        let info =
            &source[source.find("fn mount_info(").unwrap()..source.find("fn dead_mount(").unwrap()];
        assert!(info.contains("if dead_mount(&s, &Path::exists)"));
        // An away drive's row names its apps (the page and its alert read them there).
        let rows = &source[source.find("fn storage(cfg").unwrap()
            ..source.find("pub(crate) fn drive_row(").unwrap()];
        assert!(rows.contains("r[\"apps\"] = json!(apps_on_drive(cfg, key));"));
        let cfg = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"data_ssd": {"uuid": "a"}, "media_hdd": {"uuid": "b"}, "d3": {"uuid": "c"}},
            "locations": {"movies": "d3"}, "installed": {"immich": "d3"}});
        assert_eq!(
            apps_on_drive(&cfg, "d3"),
            ["jellyfin", "immich", "seerr", "sonarr", "radarr", "bazarr"]
        );
        // Music on the SSD and Nextcloud's files on the media drive, by default.
        assert_eq!(apps_on_drive(&cfg, "media_hdd"), ["nextcloud"]);
        // A folder the Media folders page made there counts as its kind does.
        let made = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"data_ssd": {"uuid": "a"}, "media_hdd": {"uuid": "b"}, "d4": {"uuid": "d"}},
            "placement": {"music": {"extra": [{"path": "/mnt/nekoserver-drives/d4/media/music", "made": "d4"}]}}});
        assert_eq!(apps_on_drive(&made, "d4"), ["navidrome", "lidarr"]);
        assert_eq!(extra_drive_name(&made, "d4"), "Extra drive d4 (Music)");
        assert_eq!(extra_drive_name(&made, "d9"), "Extra drive d9");
        let rows = &source
            [source.find("fn storage_rows(").unwrap()..source.find("fn storage(cfg").unwrap()];
        assert!(rows.contains("common::drives_watched(cfg)"));
        assert!(apps_on_drive(&cfg, "d4").is_empty());
        let d = json!({"id": "d3", "name": "Extra drive d3", "status": "missing",
            "apps": ["jellyfin", "immich", "radarr"]});
        let s = json!({"storage": [d.clone()], "applications": [
            {"id": "jellyfin", "name": "Jellyfin", "state": "running"},
            {"id": "immich", "name": "Immich", "state": "running"},
            {"id": "radarr", "name": "Radarr", "state": "exited"},
            {"id": "navidrome", "name": "Navidrome", "state": "running"}]});
        assert_eq!(running_on(&s, &d), ["Jellyfin", "Immich"]);
        let mut out = Alerts(Vec::new());
        drive_state_alert(&mut out, &d, (&[], &[]), &["Jellyfin", "Immich"]);
        // An Extra drive that is away says how to let it go for good; the media drive,
        // and a drive that is the wrong one, do not (there is nothing to stop using).
        assert!(text(&out.0[0]["detail"]).ends_with(GONE_FOR_GOOD));
        for other in [
            json!({"id": "media", "name": "Media drive", "status": "missing"}),
            json!({"id": "d3", "name": "Extra drive d3", "status": "wrong_drive"}),
        ] {
            let mut said = Alerts(vec![]);
            drive_state_alert(&mut said, &other, (&[], &[]), &[]);
            assert!(!text(&said.0[0]["detail"]).contains("no longer have this drive"));
        }
        let said = text(&out.0[0]["detail"]).to_string();
        assert!(
            said.contains("can't reach their files until it is connected again, and restart once it is: Jellyfin and Immich."),
            "{said}"
        );
        assert!(!said.contains("Another drive is connected"), "{said}");
    }

    #[test]
    fn a_slot_whose_backups_stopped_is_an_alert_naming_the_person() {
        let day = 86_400;
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"enabled": true, "late": [
            {"id": "ab12", "name": "Amy", "since": 6 * day, "never": false},
            {"id": "cd34", "name": "", "since": 5 * day, "never": true},
            {"id": "ef56", "name": "Ben", "not_mounted": true},
        ]}});
        let mut out = Alerts::default();
        nest_alerts(&mut out, &s);
        assert_eq!(out.0[0]["id"], "nest:late:ab12");
        assert_eq!(out.0[0]["title"], "No backup from Amy for 4 days");
        assert_eq!(out.0[0]["level"], "warning");
        assert_eq!(
            out.0[1]["title"],
            "No backup from a family member yet, 5 days after their space was made"
        );
        assert_eq!(out.0[2]["id"], "nest:late:ef56");
        assert_eq!(out.0[2]["title"], "Ben's space is not connected");
        // The phone says it without the name.
        assert_eq!(
            crate::notify::label_of("nest:late:ab12").unwrap(),
            "A family member's backups to your Family Nest have stopped."
        );
    }

    /// The nest says the real cause of a late backup when it knows it: the slot full, or
    /// this server off since the last backup came; else it asks the family member.
    #[test]
    fn a_late_backup_says_the_cause_the_nest_knows() {
        let day = 86_400;
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"late": [
            {"id": "a", "name": "Amy", "since": 6 * day, "full": 97.5},
            {"id": "b", "name": "Ben", "since": 6 * day, "nest_off": {"from": 6 * day + 3600, "until": 9 * day}},
            {"id": "c", "name": "Cy", "since": 6 * day},
        ]}});
        let mut out = Alerts::default();
        nest_alerts(&mut out, &s);
        let detail = |i: usize| text(&out.0[i]["detail"]).to_string();
        assert!(detail(0).contains("97.5% full"), "{}", detail(0));
        assert!(!detail(0).contains("switched off"), "{}", detail(0));
        assert!(detail(1).contains("Your server was off"), "{}", detail(1));
        assert!(
            detail(2).contains("Their server may be switched off"),
            "{}",
            detail(2)
        );
    }

    /// "Restore tried" learns of Family Nest restores from what they did: each nest's own
    /// last restore that wrote files, or that stopped while restic was at work.
    #[test]
    fn a_family_nest_restore_is_a_restore_test_of_its_own() {
        assert_eq!(
            nest_restore_word(&json!({"state": "completed", "at": 5})),
            "seen"
        );
        assert_eq!(
            nest_restore_word(&json!({"state": "failed", "at": 9})),
            "not_working"
        );
        assert_eq!(nest_restore_word(&json!({"state": "failed"})), Value::Null);
        assert_eq!(
            nest_restore_word(&json!({"state": "odd", "at": 9})),
            Value::Null
        );
        assert_eq!(nest_restore_word(&Value::Null), Value::Null);
    }

    /// Only a paired nest's restore counts: the first nest's old record, once it is no
    /// longer paired, and a removed nest's, say nothing.
    #[test]
    fn a_nest_no_longer_paired_says_nothing_about_restores() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-nest-restores-{}", std::process::id()));
        let place =
            crate::nest::Place::from_settings(&json!({"data_mount": root.display().to_string()}))
                .unwrap();
        let invite = crate::nest::invite::Invite {
            address: "100.101.102.103".into(),
            host_name: String::new(),
            port: 8765,
            user: "nest-k3x9q2".into(),
            password: "a".repeat(32),
            key: "b".repeat(40),
            quota_gb: 500,
            from: "Brother's server".into(),
        };
        let first = place.for_nest("");
        let second = place.for_nest("n2");
        for (one, state) in [(&first, "failed"), (&second, "completed")] {
            let record = json!({"state": state, "at": 9});
            common::atomic_json(&one.client_file("restore-tested.json"), &record).unwrap();
        }
        // Only the second nest is paired: the first nest's failure is from before.
        common::atomic_json(&second.pairing_file(), &invite.to_value()).unwrap();
        let rows = nest_backups(&place);
        assert_eq!(rows.as_array().map(Vec::len), Some(1), "{rows}");
        assert_eq!(rows[0]["from"], "Brother's server");
        assert_eq!(rows[0]["restore"], "seen");
        assert_eq!(nest_restore_said(rows.as_array().unwrap()), "seen");
        // The second nest removed: nothing is paired, so nothing is said.
        std::fs::remove_file(second.pairing_file()).unwrap();
        assert_eq!(nest_backups(&place), json!([]));
        let _ = std::fs::remove_dir_all(&root);
    }

    /// Each paired nest is judged by its own last restore: one nest that worked never hides
    /// another that failed, or one never restored from.
    #[test]
    fn each_nest_counts_by_its_own_last_restore() {
        let nest = |word: Value| json!({"restore": word});
        let (seen, failed, none) = (json!("seen"), json!("not_working"), Value::Null);
        let said = |words: &[&Value]| {
            nest_restore_said(&words.iter().map(|w| nest((*w).clone())).collect::<Vec<_>>())
        };
        assert_eq!(said(&[]), Value::Null);
        assert_eq!(said(&[&seen]), "seen");
        assert_eq!(said(&[&failed]), "not_working");
        assert_eq!(said(&[&none]), Value::Null);
        assert_eq!(said(&[&failed, &seen]), "not_working");
        assert_eq!(said(&[&seen, &failed]), "not_working");
        assert_eq!(said(&[&seen, &none]), Value::Null);
        assert_eq!(said(&[&failed, &none]), "not_working");
        assert_eq!(said(&[&seen, &seen]), "seen");
    }

    /// Backups to a nest set to "Off" (only when Back up now is pressed) are never late:
    /// no alert says "No backup for N days" for ever.
    #[test]
    fn a_nest_set_to_off_is_never_said_to_be_late() {
        let day = 86_400;
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"backups": [
            {"id": "", "from": "Gran", "state": "completed", "last_success": 2 * day, "schedule_off": true, "kit": {"saved_at": 1}}]}});
        let mut out = Alerts::default();
        nest_backup_alerts(&mut out, &s);
        assert!(out.0.is_empty(), "{:?}", out.0);
    }

    #[test]
    fn the_nest_s_own_tailscale_machines_are_said_when_their_sign_in_runs_out() {
        let machine = |suffix: &str, what: &str, status: Value| json!({"suffix": suffix, "what": what, "login": login_state(&status, 0.0)});
        let gone = json!({"BackendState": "NeedsLogin", "Self": {"DNSName": "home-nest.ts.net."}});
        let soon =
            json!({"BackendState": "Running", "Self": {"KeyExpiry": "1970-01-05T00:00:00Z"}});
        let never = json!({"BackendState": "NeedsLogin", "Self": {}});
        let s = json!({"nest": {"machines": [machine("nest", "Family Nest's Tailscale machine", gone),
            machine("library", "The family library's Tailscale machine", soon), machine("nest", "Family Nest's Tailscale machine", never)]}});
        let mut out = Alerts::default();
        nest_alerts(&mut out, &s);
        let said: Vec<_> = out
            .0
            .iter()
            .map(|a| (text(&a["level"]), text(&a["title"])))
            .collect();
        assert_eq!(
            said,
            [
                ("critical", "Family Nest's Tailscale machine is signed out"),
                (
                    "warning",
                    "The family library's Tailscale machine must be signed in again soon"
                )
            ]
        );
        assert!(crate::notify::label_of("nest:machine:library").is_some());
    }

    #[test]
    fn this_home_s_backups_to_a_nest_that_failed_or_stopped_are_said() {
        let day = 86_400;
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"backups": [
            {"id": "", "from": "Gran", "state": "completed", "last_success": 9 * day},
            {"id": "n2", "from": "Dana", "state": "failed", "message": "The nest refused this home's login.", "last_success": 9 * day},
            {"id": "n3", "from": "", "state": "waiting_retry", "last_success": 5 * day,
                "hold": "restore_at_work", "message": crate::nest::client::RESTORE_AT_WORK},
            {"id": "n4", "from": "Ari", "state": "idle", "paired_at": (8 * day) as f64, "no_folders": true, "kit": {"saved_at": 1}},
            {"id": "n5", "from": "Bo", "state": "idle", "paired_at": (10 * day - 60) as f64},
            {"id": "n6", "from": "Cy", "state": "uploading", "paired_at": (8 * day) as f64, "kit": {"kept_elsewhere_at": 1}},
            {"id": "n7", "from": "Ana", "state": "completed", "last_success": 9 * day,
                "missing_folders": ["/srv/usb/Photos"]},
            {"id": "n8", "from": "Eve", "state": "failed", "last_success": 9 * day, "hold": "setup_restore",
                "message": crate::nest::client::SETUP_RESTORE_UNFINISHED},
            {"id": "n9", "from": "Flo", "state": "completed", "last_success": 10 * day - 60,
                "paired_at": (10 * day - 120) as f64, "no_folders": true},
        ]}});
        let mut out = Alerts::default();
        nest_backup_alerts(&mut out, &s);
        let titles: Vec<_> = out.0.iter().map(|a| a["title"].as_str().unwrap()).collect();
        assert_eq!(
            titles,
            [
                "Backups to Dana failed",
                "No backup to your Family Nest for 5 days",
                "Nothing is being backed up to Ari",
                "Some folders are left out of backups to Ana",
                "Backups to Eve are waiting for setup's restore to finish",
                "No folders are backed up to Flo"
            ]
        );
        assert!(out.0[5]["detail"]
            .as_str()
            .unwrap()
            .starts_with("No folders are chosen"));
        assert_eq!(
            out.0[4]["detail"],
            crate::nest::client::SETUP_RESTORE_UNFINISHED
        );
        assert_eq!(out.0[1]["detail"], crate::nest::client::RESTORE_AT_WORK);
        assert!(out.0[2]["detail"]
            .as_str()
            .unwrap()
            .starts_with("No folders are chosen"));
        assert!(out.0[3]["detail"]
            .as_str()
            .unwrap()
            .contains("/srv/usb/Photos"));
        assert_eq!(out.0[0]["id"], "nest:backup:n2");
        assert!(out.0[0]["detail"]
            .as_str()
            .unwrap()
            .starts_with("The nest refused"));
        assert_eq!(
            crate::notify::label_of("nest:backup:first").unwrap(),
            "Your backups to a Family Nest need attention."
        );
    }

    /// A hold is known by its id whatever its words, and one an earlier release wrote in
    /// its own words (rc.12's, no id) is still a wait for setup's restore, not a failure.
    #[test]
    fn a_nest_hold_in_other_words_is_still_said_as_a_wait() {
        let day = 86_400;
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"backups": [
            {"id": "", "from": "Gran", "state": "failed", "last_success": 9 * day,
                "hold": "setup_restore", "message": "Reworded"},
            {"id": "n2", "from": "Eve", "state": "failed", "last_success": 9 * day,
                "message": "Backups wait: setup's restore into the folders' own places did not finish, and a backup now would save half-restored folders as the newest restore point. Run  sudo bash install.sh  on this server to finish that restore, or answer No to it there."},
        ]}});
        let mut out = Alerts::default();
        nest_backup_alerts(&mut out, &s);
        let titles: Vec<_> = out.0.iter().map(|a| a["title"].as_str().unwrap()).collect();
        assert_eq!(
            titles,
            [
                "Backups to Gran are waiting for setup's restore to finish",
                "Backups to Eve are waiting for setup's restore to finish"
            ]
        );
    }

    /// A nest with no Recovery Kit saved for it, or only one from before a new pairing, is
    /// said a day after pairing; a kit on a USB key, or one the owner says they keep on
    /// paper or in a password manager, is not.
    #[test]
    fn a_nest_without_a_recovery_kit_is_said() {
        let day = 86_400;
        let nest = |id: &str, kit: Value, paired: u64| {
            json!({"id": id, "from": "Gran", "state": "completed",
            "last_success": 10 * day, "paired_at": paired as f64, "kit": kit})
        };
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"backups": [
            nest("", json!({}), 8 * day),
            nest("n2", json!({"outdated_at": 3 * day}), 8 * day),
            nest("n3", json!({"saved_at": 9 * day}), 8 * day),
            nest("n4", json!({"kept_elsewhere_at": 9 * day, "how": "paper"}), 8 * day),
            nest("n5", json!({}), 10 * day - 60)]}});
        let mut out = Alerts::default();
        nest_backup_alerts(&mut out, &s);
        let said: Vec<_> = out
            .0
            .iter()
            .map(|a| (text(&a["id"]), text(&a["title"])))
            .collect();
        assert_eq!(
            said,
            [
                ("nest:kit:first", "No Recovery Kit is saved for Gran"),
                ("nest:kit:n2", "Your Recovery Kit for Gran is out of date"),
            ]
        );
        assert!(text(&out.0[0]["detail"]).contains("paper or in a password manager"));
        assert!(crate::notify::label_of("nest:kit:first").is_some());
    }

    /// A rebuilt server whose nest holds restore points from before its pairing: one alert
    /// that says to restore or to choose Start new backups, never "choose your folders".
    #[test]
    fn a_nest_holding_older_restore_points_is_said_without_no_folders_chosen() {
        let day = 86_400;
        let s = json!({"generated_at": (10 * day) as f64, "nest": {"backups": [
            {"id": "", "from": "Grandma", "state": "failed", "message": crate::nest::client::OLD_POINTS_HELD,
                "paired_at": (8 * day) as f64, "no_folders": true, "kit": {"saved_at": 1},
                "old_points": {"old_points": "held", "found": {"count": 14, "newest": "2026-11-30T02:00:00Z"}}}]}});
        let mut out = Alerts::default();
        nest_backup_alerts(&mut out, &s);
        assert_eq!(out.0.len(), 1);
        assert_eq!(
            out.0[0]["title"],
            "Backups to Grandma are waiting: it has older backups of your home"
        );
        let detail = text(&out.0[0]["detail"]);
        assert!(
            detail.contains("The newest is from 2026-11-30."),
            "{detail}"
        );
        assert!(detail.contains("Start new backups"), "{detail}");
        assert!(!detail.contains("No folders"), "{detail}");
    }

    /// Restore points dated in the future: the nest's owner is told by its tidy-up, the
    /// family by its own list of restore points, and both hear that the nest removes
    /// nothing until they are gone.
    #[test]
    fn restore_points_dated_in_the_future_are_said_on_both_servers() {
        let listed = json!({"snapshots": [{"time": "2026-12-01T02:00:00Z"},
            {"time": "2027-08-01T02:00:00Z", "future": true}, {"time": "2027-09-01T02:00:00Z", "future": true}]});
        let future = future_points(&listed);
        assert_eq!(future, json!({"count": 2, "newest": "2027-09-01"}));
        assert_eq!(
            future_points(&json!({"snapshots": [{"time": "x"}]})),
            Value::Null
        );
        let s = json!({"generated_at": 1.0, "nest": {"backups": [{"id": "n2", "from": "Gran", "state": "completed", "last_success": 1, "future": future}],
            "slots": [{"id": "nest-ab12", "name": "Amy", "future": {"count": 2, "newest": "2027-09-01"}}, {"id": "nest-cd34", "name": "Ben", "future": null}]}});
        let mut out = Alerts::default();
        nest_backup_alerts(&mut out, &s);
        nest_alerts(&mut out, &s);
        let ids: Vec<_> = out.0.iter().map(|a| text(&a["id"])).collect();
        assert_eq!(ids, ["nest:dated:n2", "nest:future:nest-ab12"]);
        // A check that found damage asks the nest's owner to tell the family.
        let damaged = json!({"nest": {"slots": [{"id": "nest-ab12", "name": "Amy", "check": {"result": "damaged"}}]}});
        let mut checked = Alerts::default();
        nest_alerts(&mut checked, &damaged);
        assert_eq!(checked.0[0]["id"], "nest:check:nest-ab12");
        assert!(text(&checked.0[0]["detail"]).contains("Tell Amy today"));
        assert!(crate::notify::label_of("nest:check:nest-ab12").is_some());
        for alert in &out.0 {
            let detail = text(&alert["detail"]);
            assert!(
                detail.starts_with(
                    "2 backups are dated after today. The newest is dated 2027-09-01."
                ),
                "{detail}"
            );
            assert!(
                detail.contains("Until they are gone") && detail.contains("in their place"),
                "{detail}"
            );
        }
        for id in ids {
            assert!(crate::notify::label_of(id).is_some(), "{id}");
        }
    }
}

#[cfg(test)]
mod replaced_drive_tests {
    use super::*;
    const NIGHTLY: [&str; 5] = ["archive", "database", "applications", "host", "maintenance"];
    /// An apps drive with reports of last night's runs, and a media drive of UUID `drive`.
    fn server(name: &str, drive: &str) -> (PathBuf, Value) {
        let root = crate::testkit::temp_dir().join(format!("neko-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("data/reports/jobs")).unwrap();
        fs::create_dir_all(root.join("media/photos/archive")).unwrap();
        let cfg = json!({"data_mount": root.join("data"), "media_mount": root.join("media"),
            "storage": {"data_ssd": {"uuid": "ssd-1"}, "media_hdd": {"uuid": drive}},
            "photos": {"deploy_immich": true, "external_backup_uuid": "usb-1"},
            "media_apps": {"photos": true, "movies": true}, "media": {"services": ["jellyfin"]}});
        (root, cfg)
    }
    fn report(root: &Path, job: &str, row: Value) {
        let path = root.join(format!("data/reports/jobs/{job}.json"));
        fs::write(path, row.to_string()).unwrap();
    }
    fn passed(root: &Path, job: &str, at: f64) {
        let row = json!({"job": job, "status": "pass", "started_at": at - 60.0, "finished_at": at,
            "last_success": at});
        report(root, job, row);
    }
    fn row(cfg: &Value, now: f64, job: &str) -> Value {
        let all = backups(cfg, now, true, None);
        let found = all.as_array().unwrap().iter().find(|r| r["id"] == job);
        found.unwrap().clone()
    }
    /// The disaster drill: the media drive was replaced by an empty one, and the reports of
    /// the old drive's backups (rc.13 writes no drive in them) still said "pass".
    #[test]
    fn a_backup_that_is_not_on_the_drive_is_never_shown_as_completed() {
        let (root, cfg) = server("replaced-old-reports", "new-uuid");
        let now = common::now();
        for job in NIGHTLY {
            passed(&root, job, now - 50_400.0);
            let row = row(&cfg, now, job);
            assert_ne!(row["status"], "pass", "{row}");
            assert!(row["last_success"].is_null(), "{row}");
        }
        let _ = fs::remove_dir_all(root);
    }
    /// A job's row while its schedule runs (a test's server has no timers).
    fn scheduled_row(cfg: &Value, now: f64, job: &str) -> (String, String) {
        let of = JOBS.iter().find(|(id, ..)| *id == job).unwrap();
        let mut seen = JobSeen::read(cfg, (now, true, true), (of.0, of.2, of.3), &Pause::none());
        seen.timer = json!({"known": true, "installed": true, "active": true});
        let (state, reason) = seen.verdict(now);
        (state.to_string(), reason.unwrap_or_default())
    }
    #[test]
    fn a_job_says_that_the_drive_holds_no_backup_from_it_yet() {
        let (root, cfg) = server("replaced-words", "new-uuid");
        let now = common::now();
        passed(&root, "host", now - 50_400.0);
        let (state, reason) = scheduled_row(&cfg, now, "host");
        assert_eq!(state, "unknown");
        assert_eq!(
            reason,
            "The media drive holds no backup from this task yet. Its next run makes one."
        );
        assert_eq!(
            row(&cfg, now, "host")["earlier"],
            json!({"at": now - 50_400.0, "replaced": false})
        );
        // While the drive's own alert speaks, a job is not called overdue as well.
        passed(&root, "host", now - 20.0 * 86_400.0);
        assert_eq!(scheduled_row(&cfg, now, "host").0, "unknown");
        // The monthly check has no part in that alert: it is overdue at its usual time.
        passed(&root, "maintenance", now - 60.0 * 86_400.0);
        let (state, reason) = scheduled_row(&cfg, now, "maintenance");
        assert_eq!(state, "stale");
        assert!(reason.contains("its next one is overdue"), "{reason}");
        // The media drive away: nothing is known of it, and the row waits for it.
        let away = backups(&cfg, now, true, Some("media drive"));
        let host = away.as_array().unwrap().iter().find(|r| r["id"] == "host");
        assert!(host.unwrap()["earlier"].is_null() && host.unwrap()["blocked"].is_string());
        let _ = fs::remove_dir_all(root);
    }
    /// A copy that is there keeps its result: made by an older release, or brought along to
    /// a bigger drive (another UUID than the report names).
    #[test]
    fn a_backup_that_is_on_the_drive_keeps_its_result() {
        let (root, cfg) = server("replaced-copied", "new-uuid");
        let now = common::now();
        let micros = ((now - 50_500.0) * 1e6) as u64;
        let stamp = chrono::DateTime::from_timestamp(now as i64 - 50_500, 0).unwrap();
        let stamp = stamp.format("%Y%m%dT%H%M%SZ").to_string();
        for copy in [
            format!("backups/immich-database/immich-{stamp}.sql"),
            format!("backups/media-applications/snapshot-{micros}-7"),
            format!("backups/host-user/snapshot-{micros}-7"),
            format!("backups/monthly/{micros}-7"),
        ] {
            fs::create_dir_all(root.join("media").join(copy)).unwrap();
        }
        let lists = root
            .join("media/photos/archive")
            .join(crate::inventory::FOLDER);
        fs::create_dir_all(&lists).unwrap();
        let note = json!({"at": stamp});
        fs::write(lists.join(crate::inventory::LAST_RUN), note.to_string()).unwrap();
        for job in NIGHTLY {
            passed(&root, job, now - 50_400.0);
            let kept = row(&cfg, now, job);
            assert!(kept["earlier"].is_null(), "{kept}");
            assert_eq!(kept["last_success"], json!(now - 50_400.0), "{kept}");
        }
        // Another server's old copies on the drive are not last night's.
        passed(&root, "host", now + 0.0);
        fs::rename(
            root.join(format!("media/backups/host-user/snapshot-{micros}-7")),
            root.join("media/backups/host-user/snapshot-1500000000000000-7"),
        )
        .unwrap();
        assert!(row(&cfg, now, "host")["earlier"].is_object());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_weekly_copy_belongs_to_the_usb_drive_it_was_made_on() {
        let (root, mut cfg) = server("replaced-usb", "hdd");
        let now = common::now();
        let copied = |drive: Value| {
            let row = json!({"status": "pass", "started_at": now - 90.0, "finished_at": now - 60.0,
                "last_success": now - 60.0, "drive": drive});
            report(&root, "external", row);
        };
        copied(json!("usb-1"));
        assert_eq!(
            row(&cfg, now, "external")["last_success"],
            json!(now - 60.0)
        );
        cfg["photos"]["external_backup_uuid"] = json!("usb-2");
        let other = row(&cfg, now, "external");
        assert_eq!(
            other["earlier"],
            json!({"at": now - 60.0, "replaced": true})
        );
        assert!(other["last_success"].is_null());
        // A report of 2.0.0-rc.13 or earlier names no drive: its file checks do.
        copied(Value::Null);
        assert!(row(&cfg, now, "external")["earlier"].is_null(), "not known");
        let checks = json!({"format": "neko-integrity-v1",
            "sections": {"usb_photos": {"at": now, "drive": "usb-1"}}});
        fs::write(root.join("data/reports/integrity.json"), checks.to_string()).unwrap();
        assert!(row(&cfg, now, "external")["earlier"].is_object());
        cfg["photos"]["external_backup_uuid"] = json!("usb-1");
        assert!(row(&cfg, now, "external")["earlier"].is_null());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_file_check_belongs_to_the_archive_it_was_made_on() {
        let (root, cfg) = server("replaced-archive", "new-uuid");
        let data = root.join("data");
        let old = crate::backup::Integrity {
            damaged: vec!["upload/a.jpg".into()],
            ..Default::default()
        };
        use crate::backup::{archive_checked, save_integrity, Check};
        save_integrity(&data, "archive", &old, Check::Full).unwrap();
        let shown = integrity(&data, true, None, &cfg)[0].clone();
        assert_eq!(shown["elsewhere"], true, "{shown}");
        assert_eq!(shown["damaged"], 0);
        assert!(shown["full_at"].is_null() && shown["at"].is_null());
        // The new archive's first run takes nothing over from the old drive's result.
        std::thread::sleep(std::time::Duration::from_millis(20));
        fs::remove_dir(root.join("media/photos/archive")).unwrap();
        let photo = root.join("library/upload/a.jpg");
        fs::create_dir_all(photo.parent().unwrap()).unwrap();
        fs::write(&photo, b"photo").unwrap();
        crate::testkit::set_times(&photo, 1_000_000_000);
        let archive = root.join("media/photos/archive");
        let (_, quick) =
            archive_checked(&root.join("library"), &archive, true, 60, Check::Quick).unwrap();
        save_integrity(&data, "archive", &quick, Check::Quick).unwrap();
        let shown = integrity(&data, true, None, &cfg)[0].clone();
        assert_eq!(shown["elsewhere"], false, "{shown}");
        assert_eq!(shown["damaged"], 0, "{shown}");
        assert!(shown["full_at"].is_null(), "{shown}");
        let _ = fs::remove_dir_all(root);
    }
    /// The drill, later that day: four new backups had passed on the new drive, and the photo
    /// copy still showed the old drive's full check, which rc.13's quick runs had kept.
    #[test]
    fn a_full_check_of_the_old_drive_is_never_shown_after_new_backups() {
        let (root, cfg) = server("replaced-full-check", "new-uuid");
        let now = common::now();
        let lists = root
            .join("media/photos/archive")
            .join(crate::inventory::FOLDER);
        fs::create_dir_all(&lists).unwrap();
        let stamp = chrono::Utc::now().format("%Y%m%dT%H%M%SZ").to_string();
        let note = json!({"at": stamp});
        fs::write(lists.join(crate::inventory::LAST_RUN), note.to_string()).unwrap();
        let shown = |full_at: f64| {
            let section = json!({"at": now, "check": "quick", "full_at": full_at, "counts": {}});
            let all = json!({"format": "neko-integrity-v1", "sections": {"archive": section}});
            fs::write(root.join("data/reports/integrity.json"), all.to_string()).unwrap();
            integrity(&root.join("data"), true, None, &cfg)[0].clone()
        };
        let old = shown(now - 50_400.0);
        assert!(old["full_at"].is_null(), "{old}");
        assert_eq!(
            (&old["elsewhere"], &old["at"]),
            (&json!(false), &json!(now))
        );
        // A check made since the new archive began counts.
        assert_eq!(shown(now + 5.0)["full_at"], json!(now + 5.0));
        let _ = fs::remove_dir_all(root);
    }
    /// A full check names its drive and counts for that one alone, however old the archive's
    /// folder is; the quick runs after it keep that name, also those on another drive.
    #[test]
    fn a_full_check_counts_only_for_the_drive_it_names() {
        use crate::backup::{archive_checked, save_integrity_on, Check, ARCHIVE_SECTION};
        let (root, cfg) = server("named-full-check", "hdd-1");
        let (data, archive) = (root.join("data"), root.join("media/photos/archive"));
        fs::create_dir_all(root.join("library")).unwrap();
        let run = |check: Check, drive: &str| {
            let (_, found) =
                archive_checked(&root.join("library"), &archive, true, 60, check).unwrap();
            save_integrity_on(&data, ARCHIVE_SECTION, &found, check, drive).unwrap();
        };
        let full_at = |drive: &str, away: Option<&str>| {
            let mut cfg = cfg.clone();
            cfg["storage"]["media_hdd"]["uuid"] = json!(drive);
            integrity(&data, true, away, &cfg)[0]["full_at"].clone()
        };
        run(Check::Full, "hdd-1");
        assert!(full_at("hdd-1", None).is_number());
        for quick_on in ["hdd-1", "hdd-2"] {
            run(Check::Quick, quick_on);
            assert!(full_at("hdd-1", None).is_number(), "{quick_on}");
            assert!(full_at("hdd-2", None).is_null(), "{quick_on}");
            assert!(full_at("hdd-2", Some("media drive")).is_null());
        }
        run(Check::Full, "hdd-2");
        assert!(full_at("hdd-2", None).is_number());
        assert!(full_at("hdd-1", None).is_null());
        let _ = fs::remove_dir_all(root);
    }
    fn status(replaced: bool, earlier: &[&str]) -> Value {
        let jobs: Vec<Value> = JOBS
            .iter()
            .map(|(id, name, ..)| {
                if earlier.contains(id) {
                    json!({"id": id, "name": name, "status": "unknown", "last_success": null,
                        "earlier": {"at": 1_797_000_000.0, "replaced": replaced}})
                } else {
                    json!({"id": id, "name": name, "status": "pass", "last_success": 1_797_000_000.0})
                }
            })
            .collect();
        json!({"backups": jobs, "backup_place": {"drive": "media_hdd", "offline": true},
            "storage": [{"id": "media_hdd", "name": "Media drive", "status": "mounted", "photos": true}]})
    }
    fn alert(s: &Value) -> Option<Value> {
        let all = alerts(s);
        let mut found = all.as_array().unwrap().iter();
        found.find(|a| a["id"] == REPLACED_DRIVE).cloned()
    }
    #[test]
    fn a_replaced_media_drive_is_told_once_with_what_is_held_elsewhere() {
        let mut s = status(true, &["archive", "database", "maintenance"]);
        assert_eq!(alerts(&s).as_array().unwrap().len(), 1, "{}", alerts(&s));
        let told = alert(&s).unwrap();
        assert_eq!(told["level"], "critical");
        assert_eq!(
            told["title"],
            "Media drive was replaced, and the earlier backups are not on it"
        );
        let detail = text(&told["detail"]);
        for part in [
            "yet: Photo copy to the media drive, Immich database backup and Monthly check. ",
            "The weekly USB copy from 2026-12-1",
            "sudo bash install.sh --recover",
            "If Immich doesn't start, restore its photos first.",
        ] {
            assert!(detail.contains(part), "{part}: {detail}");
        }
        assert!(!detail.contains("lost"), "{detail}");
        // Nothing known elsewhere is said as that; a nest is named.
        s["backups"][3]["last_success"] = Value::Null;
        let detail = alert(&s).unwrap()["detail"].clone();
        assert!(text(&detail).contains("knows of no completed weekly USB copy"));
        s["nest"] = json!({"backups": [{"id": "a", "from": "Gran", "state": "completed",
            "last_success": 1_797_000_000}]});
        let detail = alert(&s).unwrap()["detail"].clone();
        assert!(
            text(&detail).contains("The family nest of Gran has this home's backup from 2026-12-")
        );
        // The same drive without its backups: not called replaced.
        let told = alert(&status(false, &["host"])).unwrap();
        assert_eq!(
            told["title"],
            "Media drive no longer holds the earlier backups"
        );
        // Only the monthly snapshot or the USB copy is still to come: no alert of the drive.
        assert_eq!(alert(&status(true, &["maintenance", "external"])), None);
    }
    /// The drill: the test was made after the last backup and before the drive was lost, as
    /// most are, and "1 of 5 tests passed" stood until setup's first checkup.
    #[test]
    fn a_restore_test_made_on_the_lost_drive_counts_for_nothing_on_the_new_one() {
        let (root, cfg) = server("tested-on-the-old", "new-uuid");
        let now = common::now();
        passed(&root, "host", now - 5.0 * 86_400.0);
        let untested = |answered: f64| {
            let all = backups(&cfg, now, true, None);
            untested_here(all.as_array().unwrap(), &|_| Some(answered))
        };
        assert_eq!(untested(now - 6.0 * 86_400.0), ["host_restore"]);
        assert_eq!(untested(now - 4.0 * 86_400.0), ["host_restore"]);
        // The first backup on the new drive, two hours ago: a test counts from then on.
        let first = now - 7200.0;
        let micros = (first * 1e6) as u64;
        let copy = format!("media/backups/host-user/snapshot-{micros}-7");
        fs::create_dir_all(root.join(copy)).unwrap();
        let before = json!({"at": now - 5.0 * 86_400.0, "drive": null, "here_since": first});
        let done = json!({"status": "pass", "started_at": first - 60.0, "finished_at": first,
            "last_success": first, "drive": "new-uuid", "earlier": before});
        report(&root, "host", done);
        assert_eq!(untested(first - 60.0), ["host_restore"]);
        assert!(untested(first + 60.0).is_empty());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_restore_test_counts_only_for_a_backup_that_is_still_there() {
        let jobs = |archive: Value| {
            let mut row = archive;
            row["restore"] = json!(["independent_restore"]);
            vec![row, json!({"id": "host", "restore": ["host_restore"]})]
        };
        let gone = |jobs: &[Value]| untested_here(jobs, &|_| Some(100.0));
        assert!(gone(&jobs(json!({}))).is_empty());
        assert_eq!(
            gone(&jobs(json!({"tests_from": 200.0}))),
            ["independent_restore"]
        );
        // Tried since the drive holds a backup: it counts.
        assert!(gone(&jobs(json!({"tests_from": 50.0}))).is_empty());
        let checklist = json!({"manual": [{"id": "app_restore", "confirmed_at": 7.0}]});
        let person = json!({"tests": {"app_restore": {"at": 9.0}}});
        assert_eq!(tested_at(&checklist, &person, "app_restore"), Some(9.0));
        assert_eq!(tested_at(&checklist, &person, "host_restore"), None);
    }
}

#[cfg(test)]
mod missing_drive_tests {
    use super::*;
    fn drill(media: &str) -> Value {
        json!({
            "storage": [{"id": "os", "name": "System drive", "status": "mounted"},
                {"id": "data_ssd", "name": "Apps drive", "status": "mounted"},
                {"id": "media_hdd", "name": "Media drive", "status": media}],
            "startup": [
                {"unit": "docker.service", "name": "Apps (Docker)", "enabled": true, "active": "inactive"},
                {"unit": "tailscaled.service", "name": "Phone access (Tailscale)", "enabled": true, "active": "failed"},
                {"unit": "smbd.service", "name": "Shared folders (Samba)", "enabled": true, "active": "inactive"},
                {"unit": "nekoserver-gateway-lan.service", "name": "Home network gateway (HTTPS)",
                 "enabled": true, "active": "failed"}],
            "applications": [{"id": "jellyfin", "name": "Jellyfin", "state": DOCKER_DOWN}]})
    }
    /// The drill: with the media drive out, Home led with "Shared folders (Samba) is not
    /// running", and the drive, its cause, came after it and the gateway.
    #[test]
    fn a_missing_drive_is_told_first_and_what_stopped_with_it_in_its_alert() {
        let shown = alerts(&drill("missing"));
        let ids: Vec<&str> = shown
            .as_array()
            .unwrap()
            .iter()
            .map(|a| text(&a["id"]))
            .collect();
        assert_eq!(
            ids,
            ["mount:media_hdd", "startup:tailscaled.service:failed"]
        );
        let detail = text(&shown[0]["detail"]);
        assert!(
            detail.contains("so nothing is saved in its place: Jellyfin."),
            "{detail}"
        );
        assert!(
            detail.ends_with("These parts of your server are also stopped until then: Apps (Docker), Shared folders (Samba) and Home network gateway (HTTPS)."),
            "{detail}"
        );
    }
    #[test]
    fn with_every_drive_there_a_stopped_service_has_its_own_alert() {
        let shown = alerts(&drill("mounted"));
        let has = |id: &str| shown.as_array().unwrap().iter().any(|a| a["id"] == id);
        for unit in ["docker", "smbd", "nekoserver-gateway-lan"] {
            assert!(has(&format!("startup:{unit}.service:failed")), "{shown}");
        }
        // An Extra drive away stops the shares on it, not Docker nor the gateway.
        let mut s = drill("mounted");
        let rows = s["storage"].as_array_mut().unwrap();
        rows.push(json!({"id": "d3", "name": "Extra drive d3", "status": "missing"}));
        let folded: Vec<&str> = stopped_with_a_drive(&s)
            .iter()
            .map(|u| text(&u["unit"]))
            .collect();
        assert_eq!(folded, ["smbd.service"]);
    }
}
