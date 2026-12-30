//! What a person is told of a mirror that lost a drive: which drive, what still works, and
//! which drives to leave in. Made from the mirror's row (known_drives.rs name_row), for the
//! alert, its title, and the phone.
use crate::{
    known_drives::text,
    nest::size_words,
    words::{counted, filled, listed, sentences, Forms, Given, How, Technical},
};
use serde_json::Value;

/// Ways to spread files over several drives that keep no second copy of them.
const WITHOUT_COPIES: [&str; 4] = ["raid0", "linear", "single", "dup"];
/// Ways that survive the loss of a drive by calculating, and of how many drives.
const PARITY: [(&str, u64); 3] = [("raid4", 1), ("raid5", 1), ("raid6", 2)];
/// The most characters of a drive's value in a phone alert.
const PHONE_VALUE: usize = 60;

const STOPPED: Forms = Forms::new(
    "{place} is a mirror, and this drive in it stopped working: {drives}.",
    "{place} is a mirror, and these drives in it stopped working: {drives}.",
);
/// The same for a mirror that holds none of NekoServer's drives, or more than one.
const STOPPED_IN: Forms = Forms::new(
    "This drive in {array} stopped working: {drives}.",
    "These drives in {array} stopped working: {drives}.",
);
/// The same without copies: no mirror, so the word is not used.
const STOPPED_ALONE: Forms = Forms::new(
    "Your server spreads the files of {array} over several drives without a second copy, and this drive stopped working: {drives}.",
    "Your server spreads the files of {array} over several drives without a second copy, and these drives stopped working: {drives}.",
);
const ONE_STOPPED: &str =
    "{place} is a mirror, and one of its drives is missing or stopped working.";
const ONE_STOPPED_IN: &str = "One of the drives in {array} is missing or stopped working.";
const ON_THE_LABEL: Forms = Forms::new(
    "The serial number is printed on the drive's label.",
    "The serial numbers are printed on the drives' labels.",
);
const CASE: &str =
    "The serial number NekoServer sees may belong to the USB case, not to the drive inside it.";
const FEWER: Forms = Forms::new(
    "Your apps keep running on the other drive, but your files there have one copy fewer.",
    "Your apps keep running on the other drives, but your files there have one copy fewer.",
);
const COMPLETE: &str = "Your files are still complete on the other drives.";
const LAST_CHANCE: &str =
    "Until the failed drive is replaced, losing one more drive loses everything there.";
const FILLING: &str =
    "A new drive is being filled. Until that finishes, your files there are less protected.";
const SPARE_IN: &str =
    "Another drive has already taken its place, so your files there have all their copies again.";
const NO_COPY: &str = "Connect the drive again, then restart your server. If it has failed for good, the files on these drives are lost, and only your backups have them.";
const STILL_SEEN: &str = "Your server still sees this drive, but the mirror stopped using it after errors. A loose cable can cause that too.";
const ALSO_FAILING: Forms = Forms::new(
    "The other drive also shows signs of failing. Copy what you cannot lose to another drive first.",
    "Another drive in the mirror also shows signs of failing. Copy what you cannot lose to another drive first.",
);
const LEAVE: Forms = Forms::new("Leave this one in: {drives}.", "Leave these in: {drives}.");
const OPEN_DRIVES: &str = "To replace the failed drive, open the Drives page.";
/// Why no drive is named, by its code (known_drives.rs Unsure).
const NOT_NAMED: [(&str, &str); 3] = [
    ("no_note", "NekoServer did not note this mirror's drives before one failed, so it cannot name the failed one."),
    ("changed", "This mirror's drives changed after NekoServer noted them, so it cannot name the failed one."),
    ("serials", "NekoServer cannot tell these drives apart by their serial numbers."),
];
const STILL_WORK: Forms = Forms::new(
    "This drive still works, so leave it in: {drives}. The failed drive is another one.",
    "These drives still work, so leave them in: {drives}. The failed drive is the one that is not in this list.",
);
const STILL_WORK_BY_PORT: Forms = Forms::new(
    "This one still works, by where it is connected: {drives}.",
    "These still work, by where they are connected: {drives}.",
);

pub fn without_copies(layout: &str) -> bool {
    WITHOUT_COPIES.contains(&layout)
}
fn rows(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
fn size(drive: &Value) -> String {
    size_words(drive["size_bytes"].as_u64().unwrap_or(0))
}
/// "WDC WD40EFRX, 4.0 TB".
fn drive_short(drive: &Value) -> String {
    let (model, size) = (text(&drive["model"]), size(drive));
    if model.is_empty() {
        filled("a drive of {size}", &[("size", &size)])
    } else {
        filled(
            "{model}, {size}",
            &[("model", &Given(model)), ("size", &size)],
        )
    }
}
/// "WDC WD40EFRX, 4.0 TB, serial number WD-WCC7K1234567", and without a serial number where
/// the drive is connected, when that is known.
pub fn drive_said(drive: &Value) -> String {
    let short = drive_short(drive);
    let (serial, port) = (text(&drive["serial"]), text(&drive["port"]));
    if !port.is_empty() {
        filled(
            "{drive}, connected at {port}",
            &[("drive", &short), ("port", &Technical(port))],
        )
    } else if serial.is_empty() {
        short
    } else {
        filled(
            "{drive}, serial number {serial}",
            &[("drive", &short), ("serial", &Technical(serial))],
        )
    }
}
fn drives_said(drives: &[Value]) -> String {
    listed(drives.iter().map(drive_said), How::And)
}
/// The one drive of NekoServer's this mirror holds ("Media drive").
fn place(row: &Value) -> Option<&str> {
    match rows(&row["holds_names"]) {
        [one] => Some(text(one)).filter(|name| !name.is_empty()),
        _ => None,
    }
}
/// How a mirror is called in a sentence: its one drive's name, else its own.
fn called(row: &Value) -> &str {
    place(row).unwrap_or_else(|| text(&row["name"]))
}

/// The title of the alert about a mirror whose failed drives are known.
pub fn title(row: &Value) -> Option<String> {
    const TITLE: Forms = Forms::new(
        "A mirror has lost a drive: {drives}",
        "A mirror has lost {count} drives: {drives}",
    );
    let failed = rows(&row["failed"]);
    if failed.is_empty() || without_copies(text(&row["layout"])) {
        return None;
    }
    let drives = listed(failed.iter().map(drive_short), How::And);
    Some(counted(failed.len(), &TITLE, &[("drives", &drives)]))
}
/// What the alert says of a mirror that lost a drive; None where nothing more is known than
/// the array's own state (array_health.rs), which is then said.
pub fn reason(row: &Value) -> Option<String> {
    let failed = rows(&row["failed"]);
    if !failed.is_empty() {
        return Some(named(row, failed));
    }
    if without_copies(text(&row["layout"])) {
        return None;
    }
    let code = text(&row["unsure"]);
    let (_, why) = NOT_NAMED.iter().find(|(id, _)| *id == code)?;
    Some(not_named(row, code, why))
}
fn named(row: &Value, failed: &[Value]) -> String {
    let working = rows(&row["working"]);
    let mut said = vec![stopped(row, failed)];
    if failed.iter().any(|d| d["case"] == true) {
        said.push(CASE.into());
    } else if failed.iter().all(|d| !text(&d["serial"]).is_empty()) {
        said.push(counted(failed.len(), &ON_THE_LABEL, &[]));
    }
    if without_copies(text(&row["layout"])) {
        said.push(NO_COPY.into());
        return sentences(said);
    }
    said.extend(effect(row, working.len()));
    if failed.iter().any(|d| d["answers"] == true) {
        said.push(STILL_SEEN.into());
    }
    if !working.is_empty() {
        said.push(leave(&LEAVE, working));
    }
    said.extend(also_failing(working));
    said.push(OPEN_DRIVES.into());
    sentences(said)
}
fn not_named(row: &Value, code: &str, why: &str) -> String {
    let working = rows(&row["working"]);
    let mut said = vec![match place(row) {
        Some(place) => filled(ONE_STOPPED, &[("place", &place)]),
        None => filled(ONE_STOPPED_IN, &[("array", &called(row))]),
    }];
    said.extend(effect(row, working.len()));
    said.push(why.into());
    if working.iter().any(|d| d["case"] == true) {
        said.push(CASE.into());
    }
    if !working.is_empty() {
        let forms = if code == "serials" {
            &STILL_WORK_BY_PORT
        } else {
            &STILL_WORK
        };
        said.push(leave(forms, working));
    }
    said.extend(also_failing(working));
    said.push(OPEN_DRIVES.into());
    sentences(said)
}
fn stopped(row: &Value, failed: &[Value]) -> String {
    let forms = match place(row) {
        _ if without_copies(text(&row["layout"])) => &STOPPED_ALONE,
        Some(_) => &STOPPED,
        None => &STOPPED_IN,
    };
    let (called, drives) = (called(row), drives_said(failed));
    counted(
        failed.len(),
        forms,
        &[("place", &called), ("array", &called), ("drives", &drives)],
    )
}
/// What the loss means for the files there.
fn effect(row: &Value, working: usize) -> Vec<String> {
    let layout = text(&row["layout"]);
    let lacks = row["lacks"].as_u64().unwrap_or(0);
    if lacks == 0 {
        return vec![SPARE_IN.into()];
    }
    if row["status"] == "rebuilding" {
        return vec![FILLING.into()];
    }
    match PARITY.iter().find(|(name, _)| *name == layout) {
        Some((_, spare)) if lacks >= *spare => vec![COMPLETE.into(), LAST_CHANCE.into()],
        Some(_) => vec![COMPLETE.into()],
        None => vec![counted(working, &FEWER, &[])],
    }
}
fn leave(forms: &Forms, working: &[Value]) -> String {
    counted(working.len(), forms, &[("drives", &drives_said(working))])
}
fn also_failing(working: &[Value]) -> Option<String> {
    let failing = working.iter().any(|d| d["failing"] == true);
    failing.then(|| counted(working.len(), &ALSO_FAILING, &[]))
}

/// The phone line of a mirror whose failed drives are known. It is read on a lock screen and
/// goes through a server outside, so each value is cut short and holds plain characters only.
pub fn phone_line(row: &Value) -> Option<String> {
    const MIRROR: Forms = Forms::new(
        "{place}: a mirror lost a drive. {drives}.",
        "{place}: a mirror lost {count} drives. {drives}.",
    );
    const ALONE: Forms = Forms::new(
        "{place}: a drive stopped working. {drives}.",
        "{place}: {count} drives stopped working. {drives}.",
    );
    let failed = rows(&row["failed"]);
    if failed.is_empty() {
        return None;
    }
    let forms = if without_copies(text(&row["layout"])) {
        &ALONE
    } else {
        &MIRROR
    };
    let plain_drive = |drive: &Value| {
        let mut plain_values = drive.clone();
        for key in ["model", "serial", "port"] {
            plain_values[key] = plain(text(&drive[key])).into();
        }
        drive_said(&plain_values)
    };
    let drives = listed(failed.iter().map(plain_drive), How::And);
    let place = plain(called(row));
    Some(counted(
        failed.len(),
        forms,
        &[("place", &place), ("drives", &drives)],
    ))
}
fn plain(value: &str) -> String {
    let allowed = |c: &char| c.is_alphanumeric() || " ._-".contains(*c);
    let kept: String = value.chars().filter(allowed).take(PHONE_VALUE).collect();
    kept.trim().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn red() -> Value {
        json!({"model": "WDC WD40EFRX", "serial": "WD-WCC7K1234567", "size_bytes": 4_000_787_030_016u64})
    }
    fn wolf() -> Value {
        json!({"model": "ST4000VN008", "serial": "ZDH0ABCD", "size_bytes": 4_000_787_030_016u64})
    }
    fn mirror(layout: &str) -> Value {
        json!({"id": "md-md0", "name": "RAID1 array md0", "status": "degraded", "layout": layout,
            "holds_names": ["Media drive"], "lacks": 1, "failed": [red()], "working": [wolf()]})
    }
    fn with(mut row: Value, key: &str, value: Value) -> Value {
        row[key] = value;
        row
    }

    #[test]
    fn the_failed_drive_and_the_one_to_leave_in_are_named() {
        let row = mirror("raid1");
        assert_eq!(
            title(&row).unwrap(),
            "A mirror has lost a drive: WDC WD40EFRX, 4.0 TB"
        );
        assert_eq!(
            reason(&row).unwrap(),
            "Media drive is a mirror, and this drive in it stopped working: WDC WD40EFRX, 4.0 TB, \
             serial number WD-WCC7K1234567. The serial number is printed on the drive's label. \
             Your apps keep running on the other drive, but your files there have one copy fewer. \
             Leave this one in: ST4000VN008, 4.0 TB, serial number ZDH0ABCD. \
             To replace the failed drive, open the Drives page."
        );
    }
    #[test]
    fn what_makes_the_name_less_sure_is_said() {
        let mut row = mirror("raid1");
        row["failed"][0]["case"] = json!(true);
        row["failed"][0]["answers"] = json!(true);
        row["working"][0]["failing"] = json!(true);
        let said = reason(&row).unwrap();
        assert!(said.contains(CASE) && said.contains(STILL_SEEN), "{said}");
        assert!(
            said.contains("The other drive also shows signs of failing."),
            "{said}"
        );
        assert!(!said.contains("printed on the drive's label"), "{said}");
    }
    #[test]
    fn the_loss_is_said_for_each_way_files_are_kept() {
        let said = |layout: &str, lacks: u64| {
            reason(&with(mirror(layout), "lacks", json!(lacks))).unwrap()
        };
        assert!(said("raid5", 1).contains(LAST_CHANCE));
        assert!(said("raid6", 1).contains(COMPLETE) && !said("raid6", 1).contains(LAST_CHANCE));
        assert!(said("raid6", 2).contains(LAST_CHANCE));
        assert!(said("raid1", 0).contains(SPARE_IN));
        // No mirror: never "one copy fewer", nor a mirror's title.
        let alone = said("raid0", 1);
        assert!(
            alone.contains(NO_COPY) && !alone.contains("copy fewer"),
            "{alone}"
        );
        assert_eq!(title(&mirror("raid0")), None);
        let rebuilding = with(mirror("raid1"), "status", json!("rebuilding"));
        assert!(reason(&rebuilding).unwrap().contains(FILLING));
    }
    #[test]
    fn a_mirror_of_no_or_several_of_the_settings_drives_goes_by_its_own_name() {
        let row = with(mirror("raid1"), "holds_names", json!([]));
        assert!(reason(&row)
            .unwrap()
            .starts_with("This drive in RAID1 array md0 stopped working: WDC"));
        let two = with(mirror("raid6"), "failed", json!([red(), wolf()]));
        assert!(title(&two)
            .unwrap()
            .starts_with("A mirror has lost 2 drives: WDC"));
    }
    #[test]
    fn an_unsure_mirror_lists_what_still_works() {
        let unsure = |code: &str| {
            with(
                with(mirror("raid1"), "failed", json!(null)),
                "unsure",
                json!(code),
            )
        };
        let said = reason(&unsure("no_note")).unwrap();
        assert!(said.contains("did not note this mirror's drives"), "{said}");
        assert!(
            said.contains("so leave it in: ST4000VN008, 4.0 TB, serial number ZDH0ABCD."),
            "{said}"
        );
        assert!(reason(&unsure("changed"))
            .unwrap()
            .contains("drives changed"));
        let mut twins = unsure("serials");
        twins["working"][0]["port"] = json!("pci-0000:00:17.0-ata-2");
        let said = reason(&twins).unwrap();
        assert!(
            said.contains("by where it is connected: ST4000VN008, 4.0 TB, connected at pci-0000:00:17.0-ata-2."),
            "{said}"
        );
        // Nothing is added to the words of an array that does not run.
        assert_eq!(reason(&unsure("not_running")), None);
        assert_eq!(title(&unsure("no_note")), None);
    }
    #[test]
    fn a_phone_line_holds_plain_short_values() {
        let mut row = mirror("raid1");
        row["failed"][0]["model"] = json!("Evil\n\"Drive\"; https://x/y");
        row["failed"][0]["serial"] = json!("S".repeat(200));
        let said = phone_line(&row).unwrap();
        assert_eq!(
            said,
            format!(
                "Media drive: a mirror lost a drive. EvilDrive httpsxy, 4.0 TB, serial number {}.",
                "S".repeat(PHONE_VALUE)
            )
        );
        assert_eq!(phone_line(&json!({"id": "md-md0"})), None);
    }
}
