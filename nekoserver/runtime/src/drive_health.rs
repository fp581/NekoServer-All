//! What a drive's own health check (SMART) says: smartctl's answer, judged.
//!
//! An attribute counts only when both its number and its name are known here. Makers give the
//! same number to different things: 198 is "Offline_Uncorrectable" on most drives, and how
//! much was ever read ("Host_Reads_GiB") on some OCZ SSDs. smartctl names each attribute
//! from its list of drive models.
//!
//! A reading (`reading`) holds the drive's own counters. What they mean over days is
//! drive_history.rs's to say; `smart_summary` judges one answer alone, for a drive with no
//! history.
use crate::common::{self, num};
use serde_json::{json, Value};
use std::collections::BTreeMap;

/// Said of a SATA SSD whose rated writes are nearly used up.
const SSD_WORN: &str = "This SSD has used 90% or more of the writes it is made for. Plan to replace it, and keep the backups going";
/// What a drive's own health check (SMART) said, as the dashboard shows it.
const SMART_PASSED: &str = "Its own health check (SMART) passed";
pub const SMART_FAILED: &str = "Its own health check (SMART) says it is failing";
const NVME_CRITICAL: &str = "Its own health check (SMART) gives a critical warning";
const NVME_WORN: &str = "It has used 90% or more of the writes it is made for";
pub const BAD_SECTORS: &str =
    "Its own health check (SMART) found places on it that can no longer be read";
pub const SPARE_SECTORS: &str =
    "Its own health check (SMART) found worn places on it, which it has replaced with spare ones";
const READ_ERRORS: &str =
    "Its own health check (SMART) says that it could not read some of its data, now or in the past";
const SMART_ERRORS: &str =
    "Its own health check (SMART) reports errors, now or in the past. Check the drive";
const FEW_UNREADABLE: &str = "Some places on it could not be read";
const LOST_DATA: &str = "It could not give back some of its data";
const LOST_DATA_AGAIN: &str = "It keeps failing to give back some of its data";
const REPLACED_SOME: &str = "It replaced more worn places with spare ones";
const REPLACED_MANY: &str = "It keeps replacing worn places with spare ones";
const REPLACED_BEFORE: &str =
    "It had already replaced many worn places with spare ones when NekoServer first looked";
const TEST_FAILED: &str = "It did not pass its self-test";
const TEST_FAILED_AGAIN: &str = "It did not pass its self-test, twice";
const TWO_SIGNS: &str = "It shows two different signs of damage";
const SMART_ASLEEP: &str =
    "Its health is not known yet. The drive is asleep, and NekoServer does not wake it to ask";
const SMART_SILENT: &str = "This drive doesn't say how healthy it is. NekoServer still notices when the drive disconnects, stops taking new files or fills up";
const SMART_SILENT_USB: &str = "The USB case it is in passes no health information on. NekoServer still notices when the drive disconnects, stops taking new files or fills up";
const SMART_UNREAD: &str = "NekoServer could not check its health just now. It tries again later";
/// Each SMART finding: its id (saved beside the words as "reason_code", a format) and its
/// words.
const SMART_REASONS: [(&str, &str); 22] = [
    ("passed", SMART_PASSED),
    ("failed", SMART_FAILED),
    ("nvme_critical", NVME_CRITICAL),
    ("nvme_worn", NVME_WORN),
    ("ssd_worn", SSD_WORN),
    ("bad_sectors", BAD_SECTORS),
    ("spare_sectors", SPARE_SECTORS),
    ("read_errors", READ_ERRORS),
    ("smart_errors", SMART_ERRORS),
    ("few_unreadable", FEW_UNREADABLE),
    ("lost_data", LOST_DATA),
    ("lost_data_again", LOST_DATA_AGAIN),
    ("replaced_some", REPLACED_SOME),
    ("replaced_many", REPLACED_MANY),
    ("replaced_before", REPLACED_BEFORE),
    ("test_failed", TEST_FAILED),
    ("test_failed_again", TEST_FAILED_AGAIN),
    ("two_signs", TWO_SIGNS),
    ("asleep", SMART_ASLEEP),
    ("silent", SMART_SILENT),
    ("silent_usb", SMART_SILENT_USB),
    ("unread", SMART_UNREAD),
];
/// The words of a finding.
pub fn finding_words(code: &str) -> &'static str {
    let mut rows = SMART_REASONS.iter();
    rows.find(|(id, _)| *id == code)
        .map_or("", |(_, words)| words)
}
/// `r` says the SMART finding `code` (SMART_REASONS): its id and its words.
pub fn smart_said(r: &mut Value, code: &str) {
    r["reason_code"] = json!(code);
    r["reason"] = json!(finding_words(code));
}
/// The SMART finding a reading names: its "reason_code"; for one saved by 2.0.0-rc.13 or
/// earlier, which has none, its words as those releases wrote them (the same words then).
pub fn smart_code(reading: &Value) -> Option<&'static str> {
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
/// An attribute as smartctl names it: its number and its name.
type Attribute = (u64, &'static str);
/// Places the drive cannot read now. "Current_Pending_ECC_Cnt" (197 on Crucial's MX500 and
/// its relatives) is left out on purpose: it goes from 0 to 1 and back on healthy drives.
const UNREADABLE_NOW: [Attribute; 5] = [
    (197, "Current_Pending_Sector"),
    (197, "Pending_Sector_Count"),
    (198, "Offline_Uncorrectable"),
    (198, "Offline_Scan_UNC_SectCt"),
    (198, "Offline_UErr_Media_Scan"),
];
/// How often the drive could not read its data, counted since it was new.
const UNREADABLE_EVER: [Attribute; 9] = [
    (187, "Reported_Uncorrect"),
    (187, "Reported_Uncorr_Errors"),
    (187, "Reported_UE_Counts"),
    (187, "Uncorrectable_Error_Cnt"),
    (187, "Uncorrectable_ECC_Ct"),
    (197, "Total_Pending_Sectors"),
    (197, "Total_Unc_Read_Failures"),
    (198, "Total_Offl_Uncorrectabl"),
    (198, "Uncor_Read_Error_Ct"),
];
/// Worn places the drive has replaced with spare ones.
const REPLACED_PLACES: [Attribute; 9] = [
    (5, "Reallocated_Sector_Ct"),
    (5, "Reallocated_Block_Count"),
    (5, "Reallocate_NAND_Blk_Cnt"),
    (5, "Realloc_Flash_Blocks_Ct"),
    (5, "Retired_Block_Count"),
    (5, "Retried_Blk_Ct"),
    (5, "New_Bad_Blk_Cnt"),
    (5, "Later_Bad_Block"),
    (5, "Runtime_Bad_Block"),
];
/// Errors on the way between the drive and the server.
const CABLE_ERRORS: [Attribute; 4] = [
    (199, "UDMA_CRC_Error_Count"),
    (199, "CRC_Error_Count"),
    (199, "SATA_CRC_Error_Count"),
    (199, "SATA_CRC_Error"),
];
/// More than any drive counts: some makers pack several numbers into one value, and that is
/// no count.
const HIGHEST_COUNT: u64 = u32::MAX as u64;
/// The highest count among the attributes `wanted`; None when the drive has none of them.
fn attribute(v: &Value, wanted: &[Attribute]) -> Option<u64> {
    let table = v["ata_smart_attributes"]["table"].as_array()?.iter();
    let is_wanted = |row: &&Value| {
        let mut names = wanted.iter();
        names.any(|(id, name)| row["id"] == *id && row["name"] == *name)
    };
    table
        .filter(is_wanted)
        .filter_map(|row| row["raw"]["value"].as_u64())
        .filter(|count| *count <= HIGHEST_COUNT)
        .max()
}
/// Whether the drive counts any of `wanted`.
fn counts_any(v: &Value, wanted: &[Attribute]) -> bool {
    attribute(v, wanted).is_some_and(|count| count > 0)
}
/// A value of the standard's device statistics, whose places (page and offset) are the same
/// for every maker; only when the drive marks it as valid.
fn statistic(v: &Value, (page, offset): (u64, u64)) -> Option<u64> {
    let mut pages = v["ata_device_statistics"]["pages"].as_array()?.iter();
    let table = pages.find(|p| p["number"] == page)?["table"].as_array()?;
    let row = table.iter().find(|row| row["offset"] == offset)?;
    row["value"]
        .as_u64()
        .filter(|count| row["flags"]["valid"] == true && *count <= HIGHEST_COUNT)
}

/// What a drive counts, by what it is.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Counter {
    /// Places it cannot read now.
    Unreadable,
    /// How often it could not give its data back.
    Uncorrectable,
    /// Worn places it replaced with spare ones.
    Replaced,
    /// Errors between the drive and the server.
    Cable,
}
impl Counter {
    pub const ALL: [Counter; 4] = [
        Counter::Unreadable,
        Counter::Uncorrectable,
        Counter::Replaced,
        Counter::Cable,
    ];
    /// The names it is saved under: from the standard's statistics (counted first when the
    /// drive has them), and from the drive's attributes. The two are kept apart, because a
    /// drive may count them differently.
    pub fn keys(self) -> [&'static str; 2] {
        match self {
            Counter::Unreadable => ["unreadable_stat", "unreadable"],
            Counter::Uncorrectable => ["uncorrectable_stat", "uncorrectable"],
            Counter::Replaced => ["replaced_stat", "replaced"],
            Counter::Cable => ["cable_stat", "cable"],
        }
    }
    fn counted(self, v: &Value) -> [Option<u64>; 2] {
        match self {
            Counter::Unreadable => [statistic(v, (3, 56)), attribute(v, &UNREADABLE_NOW)],
            Counter::Uncorrectable => [
                statistic(v, (4, 8)),
                attribute(v, &UNREADABLE_EVER).or_else(|| v[NVME_LOG]["media_errors"].as_u64()),
            ],
            Counter::Replaced => [statistic(v, (3, 32)), attribute(v, &REPLACED_PLACES)],
            Counter::Cable => [statistic(v, (6, 24)), attribute(v, &CABLE_ERRORS)],
        }
    }
}
/// One answer of a drive about itself.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Reading {
    /// Its counters, by their saved names (Counter::keys).
    pub counts: BTreeMap<&'static str, u64>,
    /// The finding when the drive itself says that it is failing.
    pub own: Option<&'static str>,
    /// How long it has run in all.
    pub hours: Option<u64>,
}
/// The drive's counters and its own verdict; None when it did not answer.
pub fn reading(v: &Value) -> Option<Reading> {
    let passed = v["smart_status"]["passed"].as_bool()?;
    let mut counts = BTreeMap::new();
    for counter in Counter::ALL {
        let values = counter.keys().into_iter().zip(counter.counted(v));
        counts.extend(values.filter_map(|(key, count)| Some((key, count?))));
    }
    Some(Reading {
        counts,
        own: own_verdict(v, passed),
        hours: v["power_on_time"]["hours"].as_u64(),
    })
}
/// An NVMe drive's own health log in smartctl's answer.
const NVME_LOG: &str = "nvme_smart_health_information_log";
/// The bit of an NVMe drive's critical warning that only speaks of its temperature. Every
/// other bit is damage: too few spare places, no longer reliable, read-only.
const NVME_TEMPERATURE: u64 = 1 << 1;
/// The bits of smartctl's exit code that say a value is or was below the maker's limit. The
/// one below them is the drive's own verdict, which the answer holds too. The ones above only
/// say that an old error is in the drive's log, and stay for ever.
const EXIT_BELOW_LIMIT: i32 = (1 << 4) | (1 << 5);
/// smartctl could not open the drive, or got no whole answer from it.
const EXIT_NOT_OPENED: i32 = 1 << 1;
/// smartctl's exit code for a drive that sleeps, as `smart_command` asks for it.
pub const EXIT_ASLEEP: i32 = 3;
/// Wear (percent of the writes an SSD is made for) from which it is said to be worn.
const WORN_PERCENT: f64 = 90.0;

/// How much of an SSD's rated writes are used, in percent, or Null.
fn wear(v: &Value) -> Value {
    let nvme = num(&v[NVME_LOG]["percentage_used"], 0.0, 1000.0);
    if nvme.is_null() {
        sata_wear(v)
    } else {
        nvme
    }
}
/// An NVMe drive's critical warning, without the bit that only speaks of its temperature.
fn nvme_damage(v: &Value) -> bool {
    let warning = v[NVME_LOG]["critical_warning"].as_u64().unwrap_or(0);
    warning & !NVME_TEMPERATURE != 0
}
/// What the drive itself says is wrong. For an NVMe drive its verdict is "failed" on any
/// critical warning, so on one that is only too hot it does not count.
fn own_verdict(v: &Value, passed: bool) -> Option<&'static str> {
    if nvme_damage(v) {
        return Some("nvme_critical");
    }
    (!passed && !only_hot(v)).then_some("failed")
}
fn only_hot(v: &Value) -> bool {
    v[NVME_LOG]["critical_warning"] == NVME_TEMPERATURE
}
/// The finding about the drive's wear or its maker's limits, which need no history.
/// `code` is smartctl's exit code.
pub fn plain_finding(v: &Value, code: i32) -> (&'static str, &'static str) {
    if wear(v).as_f64().is_some_and(|used| used >= WORN_PERCENT) {
        let nvme = v[NVME_LOG]["percentage_used"].is_number();
        ("warning", if nvme { "nvme_worn" } else { "ssd_worn" })
    } else if code >= 0 && code & EXIT_BELOW_LIMIT != 0 {
        ("warning", "smart_errors")
    } else {
        ("pass", "passed")
    }
}
/// Unreadable places from which a drive is said to be failing.
pub const MANY_UNREADABLE: u64 = 10;
/// The status and the finding (SMART_REASONS) of a drive that answered, from this answer
/// alone; the gravest one when there are several.
fn verdict(v: &Value, passed: bool, code: i32) -> (&'static str, &'static str) {
    let unreadable = attribute(v, &UNREADABLE_NOW).unwrap_or(0);
    if unreadable >= MANY_UNREADABLE {
        return ("fail", "bad_sectors");
    }
    if let Some(finding) = own_verdict(v, passed) {
        return ("fail", finding);
    }
    if unreadable > 0 {
        ("warning", "few_unreadable")
    } else if counts_any(v, &UNREADABLE_EVER) {
        ("warning", "read_errors")
    } else {
        match plain_finding(v, code) {
            (_, "passed" | "smart_errors") if counts_any(v, &REPLACED_PLACES) => {
                ("warning", "spare_sectors")
            }
            found => found,
        }
    }
}
/// Why there is no answer about the drive's health: it sleeps, it says nothing about itself
/// (`usb`: its case may be why), or it could not be asked now.
fn no_answer(v: &Value, code: i32, usb: bool) -> &'static str {
    let answered = v["smartctl"].is_object();
    if code == EXIT_ASLEEP {
        "asleep"
    } else if answered && usb {
        "silent_usb"
    } else if answered && code >= 0 && code & EXIT_NOT_OPENED == 0 {
        "silent"
    } else {
        "unread"
    }
}
/// A drive's health before anything is known of it.
fn no_reading() -> Value {
    json!({"status":"unknown","temperature":null,"wear_percent":null,"too_hot":false})
}
/// An NVMe drive that says it is too hot.
pub fn too_hot(v: &Value) -> bool {
    let warning = v[NVME_LOG]["critical_warning"].as_u64().unwrap_or(0);
    warning & NVME_TEMPERATURE != 0
}
/// smartctl's answer `v` (its exit code `code`) as the dashboard shows it. "too_hot" stands
/// beside the status: a hot drive slows down to protect itself, and is not failing.
pub fn smart_summary(v: &Value, code: i32, usb: bool) -> Value {
    let mut r = no_reading();
    let Some(passed) = v["smart_status"]["passed"].as_bool() else {
        smart_said(&mut r, no_answer(v, code, usb));
        return r;
    };
    // A drive with no sensor (a virtual disk, some USB and SAS drives) says 0: that is no
    // reading, not "0 °C".
    r["temperature"] = num(&v["temperature"]["current"], 1.0, 150.0);
    r["wear_percent"] = wear(v);
    r["too_hot"] = json!(too_hot(v));
    let (status, finding) = verdict(v, passed, code);
    r["status"] = json!(status);
    smart_said(&mut r, finding);
    r
}
/// Who the drive says it is: its make, serial number and size, as its label has them. In a
/// USB case this is the drive's own answer, where Linux may only see the case's. Null when
/// it gave no serial number.
pub fn identity(v: &Value) -> Value {
    let said = |key: &str| {
        let words = v[key].as_str().map(str::trim);
        words.filter(|words| !words.is_empty())
    };
    let Some(serial) = said("serial_number") else {
        return Value::Null;
    };
    let size = v["user_capacity"]["bytes"]
        .as_u64()
        .or_else(|| v["nvme_total_capacity"].as_u64());
    json!({"model": said("model_name").or_else(|| said("scsi_model_name")),
        "serial": serial, "size_bytes": size})
}
/// The most letters of a drive's id.
const ID_LENGTH: usize = 16;
/// The drive's own identity, for the name of its history: from its world-wide number, else
/// its make and serial number. It is the same in every socket and after every start. None
/// for a drive that gives neither.
pub fn drive_id(v: &Value) -> Option<String> {
    let wwn = &v["wwn"];
    let part = |key: &str| wwn[key].as_u64();
    let own = match (part("naa"), part("oui"), part("id")) {
        (Some(naa), Some(oui), Some(id)) => format!("wwn {naa} {oui} {id}"),
        _ => {
            let who = identity(v);
            format!(
                "serial {} {}",
                who["model"].as_str()?,
                who["serial"].as_str()?
            )
        }
    };
    Some(common::sha(own.as_bytes())[..ID_LENGTH].to_string())
}
/// A drive's id as `drive_id` writes it.
pub fn is_drive_id(id: &str) -> bool {
    id.len() == ID_LENGTH && id.bytes().all(|b| b.is_ascii_hexdigit())
}
/// The smartctl command for disk `dev`. A SATA disk (/dev/sdX) is also asked for its
/// device statistics, which the standard numbers alike for every maker; an NVMe disk says
/// the same in its own health log, and is not asked for an ATA log. A sleeping disk is not
/// woken, and answers with EXIT_ASLEEP.
pub fn smart_command(dev: &str) -> Vec<&str> {
    let mut args = vec![
        "smartctl",
        "--json",
        "--info",
        "--health",
        "--attributes",
        "--capabilities",
    ];
    if dev.starts_with("/dev/sd") {
        args.push("--log=devstat");
    }
    args.extend(["--nocheck=standby,3", dev]);
    args
}
/// How worn a memory card soldered to the board (eMMC) says it is, in percent, from its two
/// estimates in steps of ten ("0x02 0x01"); None when it says nothing.
fn card_wear(life_time: &str) -> Option<u64> {
    let step = |word: &str| u64::from_str_radix(word.trim_start_matches("0x"), 16).ok();
    let worst = life_time.split_whitespace().filter_map(step).max()?;
    (1..=11).contains(&worst).then_some((worst - 1) * 10)
}
/// The same row as `smart_summary` for such a card, which has no SMART: only its wear.
pub fn card_summary(life_time: &str) -> Value {
    let mut r = no_reading();
    let Some(used) = card_wear(life_time) else {
        smart_said(&mut r, "silent");
        return r;
    };
    r["wear_percent"] = json!(used);
    let worn = used as f64 >= WORN_PERCENT;
    r["status"] = json!(if worn { "warning" } else { "pass" });
    smart_said(&mut r, if worn { "nvme_worn" } else { "passed" });
    r
}
/// What the alert about a drive that is too hot says.
pub const HOT_ADVICE: &str = "The drive slows itself down to protect itself. Heat alone does not mean that it is failing. Check that your server's fans turn and that air can reach the drive.";
#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    /// A drive's answer as smartctl writes it (tests/fixtures/smart), judged.
    fn sample(name: &str) -> Value {
        let file = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../tests/fixtures/smart")
            .join(format!("{name}.json"));
        let answer: Value = serde_json::from_str(&std::fs::read_to_string(file).unwrap()).unwrap();
        let code = answer["smartctl"]["exit_status"].as_i64().unwrap();
        smart_summary(&answer, i32::try_from(code).unwrap(), false)
    }
    fn assert_judged(name: &str, status: &str, finding: &str, too_hot: bool) {
        let r = sample(name);
        assert_eq!(
            (&r["status"], &r["reason_code"], &r["too_hot"]),
            (&json!(status), &json!(finding), &json!(too_hot)),
            "{name}"
        );
    }
    #[test]
    fn an_attribute_is_read_by_its_name_and_not_its_number_alone() {
        // 198 is how much was ever read on this SSD, and 197 flips on the other.
        assert_judged("ssd-198-is-host-reads", "pass", "passed", false);
        assert_judged("ssd-197-flips", "pass", "passed", false);
        // The same numbers with their usual names still are damage.
        assert_judged("hdd-unreadable-places", "warning", "few_unreadable", false);
        assert_judged("hdd-healthy", "pass", "passed", false);
    }
    #[test]
    fn a_hot_nvme_is_too_hot_and_not_failing() {
        // smartctl calls it failed, in its verdict and in its exit code (8).
        assert_judged("nvme-only-too-hot", "pass", "passed", true);
        assert_eq!(sample("nvme-only-too-hot")["temperature"], 84);
        // Heat hides no damage.
        assert_judged("nvme-hot-and-damaged", "fail", "nvme_critical", true);
        assert_judged("nvme-healthy", "pass", "passed", false);
    }
    #[test]
    fn data_the_drive_could_not_read_is_a_warning() {
        // 187 stands before the wear: this SSD has both.
        assert_judged("ssd-worn-with-read-errors", "warning", "read_errors", false);
    }
    #[test]
    fn a_drive_says_who_it_is() {
        let ata = json!({"model_name": "WDC WD40EFRX-68N32N0", "serial_number": " WD-WCC7K1234567 ",
            "user_capacity": {"blocks": 7_814_037_168u64, "bytes": 4_000_787_030_016u64}});
        assert_eq!(
            identity(&ata),
            json!({"model": "WDC WD40EFRX-68N32N0", "serial": "WD-WCC7K1234567",
                "size_bytes": 4_000_787_030_016u64})
        );
        // SAS and NVMe drives name the same things otherwise.
        let sas =
            json!({"scsi_model_name": "SEAGATE ST4000NM0023", "serial_number": "Z1Z0INVENTED"});
        assert_eq!(identity(&sas)["model"], "SEAGATE ST4000NM0023");
        let nvme = json!({"serial_number": "S4", "nvme_total_capacity": 1_000u64});
        assert_eq!(identity(&nvme)["size_bytes"], 1_000);
        // A USB case that lets no question through.
        assert!(identity(&json!({"smartctl": {"exit_status": 2}})).is_null());
        assert!(identity(&json!({"serial_number": " "})).is_null());
        assert!(smart_command("/dev/sda").contains(&"--info"));
    }
    /// The drive's own verdict and smartctl's exit code still count where no attribute says
    /// more.
    #[test]
    fn a_drive_that_calls_itself_failing_is_failing() {
        let own = |passed: bool, code: i32| {
            let answer = json!({"smart_status": {"passed": passed}});
            smart_summary(&answer, code, false)["reason_code"].clone()
        };
        assert_eq!(own(false, 8), "failed");
        assert_eq!(own(true, 32), "smart_errors");
        // An old error in the drive's log is no warning of its own.
        assert_eq!(own(true, 64), "passed");
        assert_eq!(own(true, 4), "passed");
    }
    /// Virtual disks have no temperature sensor and say 0, which is no reading, not "0 °C".
    #[test]
    fn a_drive_with_no_temperature_sensor_shows_no_temperature() {
        let read = |current: i64| {
            smart_summary(
                &json!({"smart_status": {"passed": true}, "temperature": {"current": current, "drive_trip": 0}}),
                0,
                false,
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
        let worn = smart_summary(&sata(95, true), 0, false);
        assert_eq!(worn["status"], "warning");
        assert_eq!(worn["wear_percent"], 95);
        assert!(worn["reason"]
            .as_str()
            .unwrap()
            .starts_with("This SSD has used 90% or more"));
        assert_eq!(smart_summary(&sata(12, true), 0, false)["status"], "pass");
        assert_eq!(smart_summary(&sata(12, true), 0, false)["wear_percent"], 12);
        // A figure the drive marks as not valid is no reading.
        assert!(smart_summary(&sata(95, false), 0, false)["wear_percent"].is_null());
        // smartctl 7.4's own summary of it, when the table is not there.
        let summary =
            json!({"smart_status": {"passed": true}, "endurance_used": {"current_percent": 91}});
        assert_eq!(smart_summary(&summary, 0, false)["status"], "warning");
        // An NVMe SSD keeps its own words; a disk without the figure has none.
        let nvme = json!({"smart_status": {"passed": true}, "nvme_smart_health_information_log": {"percentage_used": 96, "critical_warning": 0}});
        assert_eq!(smart_summary(&nvme, 0, false)["reason"], NVME_WORN);
        assert!(
            smart_summary(&json!({"smart_status": {"passed": true}}), 0, false)["wear_percent"]
                .is_null()
        );
        assert_eq!(smart_summary(&nvme, 0, false)["reason_code"], "nvme_worn");
        // Asked of SATA disks only.
        assert!(smart_command("/dev/sda").contains(&"--log=devstat"));
        assert!(!smart_command("/dev/nvme0n1").contains(&"--log=devstat"));
        assert_eq!(smart_command("/dev/sda").last(), Some(&"/dev/sda"));
    }
    /// Why a drive's health is not known: each case is said as what it is, and none is ever
    /// "passed" or "failing".
    #[test]
    fn a_drive_that_gives_no_answer_is_neither_healthy_nor_failing() {
        let answered = json!({"smartctl": {"exit_status": 4}});
        for (answer, code, usb, finding) in [
            (&answered, EXIT_ASLEEP, false, "asleep"),
            (&answered, EXIT_ASLEEP, true, "asleep"),
            (&answered, 4, false, "silent"),
            (&answered, 1, true, "silent_usb"),
            (&answered, 2, true, "silent_usb"),
            (&answered, 2, false, "unread"),
            // No JSON at all: smartctl is missing, or did not answer in time.
            (&Value::Null, -1, false, "unread"),
            (&Value::Null, 0, true, "unread"),
        ] {
            let r = smart_summary(answer, code, usb);
            assert_eq!(
                (&r["status"], &r["reason_code"]),
                (&json!("unknown"), &json!(finding))
            );
            assert!(reading(answer).is_none());
        }
        assert!(smart_command("/dev/sda").contains(&"--nocheck=standby,3"));
    }
    #[test]
    fn the_counters_come_from_the_standards_statistics_and_the_named_attributes() {
        let answer = |name: &str| -> Value {
            let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/smart");
            let text = std::fs::read_to_string(folder.join(format!("{name}.json"))).unwrap();
            serde_json::from_str(&text).unwrap()
        };
        let counted = |name: &str| reading(&answer(name)).unwrap().counts;
        let places = counted("hdd-unreadable-places");
        assert_eq!((places["unreadable"], places["cable"]), (3, 12));
        // 198 is something else on this drive, so it is not counted at all.
        assert!(!counted("ssd-198-is-host-reads").contains_key("unreadable"));
        assert_eq!(counted("nvme-healthy")["uncorrectable"], 0);
        let row = |offset: u64, value: u64, valid: bool| json!({"offset": offset, "value": value, "flags": {"valid": valid}});
        let standard = json!({"smart_status": {"passed": true}, "power_on_time": {"hours": 20_000},
            "ata_device_statistics": {"pages": [
                {"number": 3, "table": [row(32, 8, true), row(56, 2, true)]},
                {"number": 4, "table": [row(8, 5, false)]},
                {"number": 6, "table": [row(24, 7, true)]}]}});
        let read = reading(&standard).unwrap();
        let expected = [
            ("cable_stat", 7),
            ("replaced_stat", 8),
            ("unreadable_stat", 2),
        ];
        assert_eq!(read.counts, expected.into_iter().collect());
        assert_eq!((read.own, read.hours), (None, Some(20_000)));
        // Several numbers packed into one value are no count.
        let packed = json!({"smart_status": {"passed": true}, "ata_smart_attributes": {"table": [
            {"id": 5, "name": "Reallocated_Sector_Ct", "raw": {"value": 0x0010_0000_0001u64}}]}});
        assert!(reading(&packed).unwrap().counts.is_empty());
    }
    #[test]
    fn the_drives_own_verdict_leaves_heat_out() {
        let own = |warning: u64, passed: bool| {
            let answer = json!({"smart_status": {"passed": passed},
                "nvme_smart_health_information_log": {"critical_warning": warning}});
            reading(&answer).unwrap().own
        };
        assert_eq!(own(0, true), None);
        assert_eq!(own(2, false), None);
        assert_eq!(own(1, false), Some("nvme_critical"));
        assert_eq!(own(6, false), Some("nvme_critical"));
        assert_eq!(own(0, false), Some("failed"));
    }
    /// The history follows the drive: the same id in another socket, and another id for
    /// another drive.
    #[test]
    fn a_drives_id_is_made_from_who_it_is() {
        let by_number = json!({"wwn": {"naa": 5, "oui": 3152, "id": 8_675_309}, "serial_number": "A",
            "model_name": "M", "device": {"name": "/dev/sda"}});
        let id = drive_id(&by_number).unwrap();
        assert!(is_drive_id(&id), "{id}");
        let mut moved = by_number.clone();
        moved["device"]["name"] = json!("/dev/sdq");
        assert_eq!(drive_id(&moved), Some(id.clone()));
        let by_serial = json!({"serial_number": "A", "model_name": "M"});
        assert!(drive_id(&by_serial).is_some_and(|other| other != id));
        assert_eq!(drive_id(&json!({"model_name": "M"})), None);
        assert!(!is_drive_id("../../etc/passwd"));
    }
    #[test]
    fn a_soldered_card_says_only_how_worn_it_is() {
        for (said, status, used) in [
            ("0x02 0x01", "pass", json!(10)),
            ("0x01 0x0a", "warning", json!(90)),
            ("0x0b 0x03", "warning", json!(100)),
            ("0x00 0x00", "unknown", Value::Null),
            ("", "unknown", Value::Null),
        ] {
            let r = card_summary(said);
            assert_eq!((&r["status"], &r["wear_percent"]), (&json!(status), &used));
        }
    }
}
