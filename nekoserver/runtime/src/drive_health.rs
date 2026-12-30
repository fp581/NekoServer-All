//! What a drive's own health check (SMART) says: smartctl's answer, judged.
//!
//! An attribute counts only when both its number and its name are known here. Makers give the
//! same number to different things: 198 is "Offline_Uncorrectable" on most drives, and how
//! much was ever read ("Host_Reads_GiB") on some OCZ SSDs. smartctl names each attribute
//! from its list of drive models.
use crate::{common::num, words::filled};
use serde_json::{json, Value};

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
const SMART_ASLEEP: &str =
    "Its health is not known yet. The drive is asleep or does not report it, and NekoServer does not wake it to ask";
/// Each SMART finding: its id (saved beside the words as "reason_code", a format) and its
/// words.
const SMART_REASONS: [(&str, &str); 10] = [
    ("passed", SMART_PASSED),
    ("failed", SMART_FAILED),
    ("nvme_critical", NVME_CRITICAL),
    ("nvme_worn", NVME_WORN),
    ("ssd_worn", SSD_WORN),
    ("bad_sectors", BAD_SECTORS),
    ("spare_sectors", SPARE_SECTORS),
    ("read_errors", READ_ERRORS),
    ("smart_errors", SMART_ERRORS),
    ("asleep", SMART_ASLEEP),
];
/// `r` says the SMART finding `code` (SMART_REASONS): its id and its words.
pub fn smart_said(r: &mut Value, code: &str) {
    let words = SMART_REASONS
        .iter()
        .find(|(id, _)| *id == code)
        .map_or("", |(_, words)| words);
    r["reason_code"] = json!(code);
    r["reason"] = json!(words);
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
/// Whether the drive counts any of `wanted`.
fn counts_any(v: &Value, wanted: &[Attribute]) -> bool {
    let table = v["ata_smart_attributes"]["table"].as_array();
    table.into_iter().flatten().any(|row| {
        row["raw"]["value"].as_u64().is_some_and(|n| n > 0)
            && wanted
                .iter()
                .any(|(id, name)| row["id"] == *id && row["name"] == *name)
    })
}
/// An NVMe drive's own health log in smartctl's answer.
const NVME_LOG: &str = "nvme_smart_health_information_log";
/// The bit of an NVMe drive's critical warning that only speaks of its temperature. Every
/// other bit is damage: too few spare places, no longer reliable, read-only.
const NVME_TEMPERATURE: u64 = 1 << 1;
/// The bits of smartctl's exit code: the drive says it is failing, and all that speak of the
/// drive (the three below them are about smartctl itself).
const EXIT_DRIVE_FAILING: i32 = 1 << 3;
const EXIT_ABOUT_DRIVE: i32 = 0b1111_1000;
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
/// The status and the finding (SMART_REASONS) of a drive that answered; the gravest one when
/// there are several. `passed` is the drive's own verdict and `code` smartctl's exit code.
/// For an NVMe drive both say "failed" on any critical warning, so on one that is only too
/// hot neither of them counts.
fn verdict(v: &Value, passed: bool, code: i32, wear: &Value) -> (&'static str, &'static str) {
    let warning = v[NVME_LOG]["critical_warning"].as_u64().unwrap_or(0);
    let only_hot = warning == NVME_TEMPERATURE;
    let own_errors = if only_hot {
        EXIT_ABOUT_DRIVE & !EXIT_DRIVE_FAILING
    } else {
        EXIT_ABOUT_DRIVE
    };
    if counts_any(v, &UNREADABLE_NOW) {
        ("fail", "bad_sectors")
    } else if warning & !NVME_TEMPERATURE != 0 {
        ("fail", "nvme_critical")
    } else if !passed && !only_hot {
        ("fail", "failed")
    } else if counts_any(v, &UNREADABLE_EVER) {
        ("warning", "read_errors")
    } else if wear.as_f64().is_some_and(|used| used >= WORN_PERCENT) {
        let nvme = v[NVME_LOG]["percentage_used"].is_number();
        ("warning", if nvme { "nvme_worn" } else { "ssd_worn" })
    } else if counts_any(v, &REPLACED_PLACES) {
        ("warning", "spare_sectors")
    } else if code >= 0 && code & own_errors != 0 {
        ("warning", "smart_errors")
    } else {
        ("pass", "passed")
    }
}
/// smartctl's answer `v` (its exit code `code`) as the dashboard shows it. "too_hot" stands
/// beside the status: a hot drive slows down to protect itself, and is not failing.
pub fn smart_summary(v: &Value, code: i32) -> Value {
    let mut r = json!({"status":"unknown","temperature":null,"wear_percent":null,"too_hot":false});
    let Some(passed) = v["smart_status"]["passed"].as_bool() else {
        smart_said(&mut r, "asleep");
        return r;
    };
    // A drive with no sensor (a virtual disk, some USB and SAS drives) says 0: that is no
    // reading, not "0 °C".
    r["temperature"] = num(&v["temperature"]["current"], 1.0, 150.0);
    r["wear_percent"] = wear(v);
    r["too_hot"] = json!(v[NVME_LOG]["critical_warning"]
        .as_u64()
        .is_some_and(|warning| warning & NVME_TEMPERATURE != 0));
    let (status, finding) = verdict(v, passed, code, &r["wear_percent"]);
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
/// The smartctl command for disk `dev`. A SATA disk (/dev/sdX) is also asked for its
/// device statistics, where a SATA SSD says how worn it is (sata_wear); an NVMe disk says
/// so in its own health log, and is not asked for an ATA log.
pub fn smart_command(dev: &str) -> Vec<&str> {
    let mut args = vec!["smartctl", "--json", "--info", "--health", "--attributes"];
    if dev.starts_with("/dev/sd") {
        args.push("--log=devstat");
    }
    args.extend(["--nocheck=standby", dev]);
    args
}
/// What the alert about a drive that is too hot says.
pub const HOT_ADVICE: &str = "The drive slows itself down to protect itself. Heat alone does not mean that it is failing. Check that your server's fans turn and that air can reach the drive.";
/// What a drive's health alert says: what its own health check (SMART) found, in plain
/// words, and what to do: the drive may fail and should be replaced while it still works.
pub fn health_advice(id: &str, code: Option<&str>, failing: bool) -> String {
    let found = match code {
        Some("bad_sectors") => BAD_SECTORS,
        Some("read_errors") => READ_ERRORS,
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
        smart_summary(&answer, i32::try_from(code).unwrap())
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
        assert_judged("hdd-unreadable-places", "fail", "bad_sectors", false);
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
        let advice = health_advice("data_ssd", Some("read_errors"), false);
        assert!(advice.starts_with(READ_ERRORS), "{advice}");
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
            smart_summary(&json!({"smart_status": {"passed": passed}}), code)["reason_code"].clone()
        };
        assert_eq!(own(false, 8), "failed");
        assert_eq!(own(true, 64), "smart_errors");
        assert_eq!(own(true, 4), "passed");
        assert_eq!(smart_summary(&json!({}), 2)["reason_code"], "asleep");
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
}
