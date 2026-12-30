//! A drive's test of itself, as smartctl shows it: what a drive can do, how far its test is
//! and how it ended.
//!
//! SATA and NVMe drives say this in different places. Only an ending that names damage counts
//! as failed: a test that was stopped, cut off by a restart or ended for a reason the drive
//! does not know says nothing about the drive. An answer that cannot be read is `Unread`,
//! never one of the endings.
use serde_json::Value;

/// The first smartctl that can have an NVMe drive test itself.
const NVME_TESTS_SINCE: (u64, u64) = (7, 4);

/// Where the drive's last test of itself stands.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum State {
    /// This much of it is done, in percent.
    Running(u64),
    Passed,
    /// It found damage, at this address when the drive names one.
    Failed(Option<u64>),
    /// It ended before it was done: stopped, cut off, or for a reason the drive does not know.
    Cut,
    /// The drive never tested itself.
    Never,
    /// No answer that can be read.
    Unread,
}
/// The state in smartctl's answer to `look`.
pub fn state(v: &Value) -> State {
    if v["nvme_self_test_log"].is_object() {
        nvme_state(&v["nvme_self_test_log"])
    } else {
        ata_state(v)
    }
}
/// A SATA drive's status byte: the ending in its upper half, how much is left in the lower.
fn ata_state(v: &Value) -> State {
    let Some(status) = v["ata_smart_data"]["self_test"]["status"]["value"].as_u64() else {
        return State::Unread;
    };
    match status >> 4 {
        0 if newest(v).is_none() => State::Never,
        0 => State::Passed,
        1..=4 => State::Cut,
        5..=8 => State::Failed(newest(v).and_then(|entry| entry["lba"].as_u64())),
        15 => State::Running(100 - 10 * (status & 15).min(10)),
        _ => State::Unread,
    }
}
fn nvme_state(log: &Value) -> State {
    match log["current_self_test_operation"]["value"].as_u64() {
        None => return State::Unread,
        Some(0) => {}
        Some(_) => {
            let done = log["current_self_test_completion_percent"].as_u64();
            return State::Running(done.unwrap_or(0).min(100));
        }
    }
    let Some(last) = log["table"].get(0).filter(|entry| entry.is_object()) else {
        return State::Never;
    };
    match last["self_test_result"]["value"].as_u64() {
        Some(0) => State::Passed,
        Some(6 | 7) => State::Failed(last["lba"].as_u64()),
        Some(_) => State::Cut,
        None => State::Unread,
    }
}
/// The newest entry of a SATA drive's own list of tests.
fn newest(v: &Value) -> Option<&Value> {
    let entry = v["ata_smart_self_test_log"]["standard"]["table"].get(0);
    entry.filter(|entry| entry.is_object())
}
/// The drive's own list of tests, to tell whether a new one was added.
pub fn log(v: &Value) -> Value {
    let ata = &v["ata_smart_self_test_log"]["standard"]["table"];
    if ata.is_null() {
        v["nvme_self_test_log"]["table"].clone()
    } else {
        ata.clone()
    }
}

/// What a drive can test of itself.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Able {
    pub nvme: bool,
    /// It has turning disks, whose whole surface is worth reading.
    pub turning: bool,
    /// It tests itself at all.
    pub tests: bool,
    /// It could, but this smartctl can't ask it to.
    pub old_tool: bool,
    /// It can test a part of its surface.
    pub in_parts: bool,
    /// Its size in blocks.
    pub blocks: u64,
    /// How long it says its short and its long test take.
    pub short_minutes: u64,
    pub long_minutes: u64,
}
impl Able {
    pub fn of(v: &Value) -> Able {
        let nvme = v["device"]["protocol"] == "NVMe";
        let test = &v["ata_smart_data"]["self_test"]["polling_minutes"];
        let can = &v["ata_smart_data"]["capabilities"];
        let number = |v: &Value| v.as_u64().unwrap_or(0);
        Able {
            nvme,
            turning: number(&v["rotation_rate"]) > 0,
            tests: can["self_tests_supported"] == true
                || v["nvme_optional_admin_commands"]["self_test"] == true,
            old_tool: nvme && tool_version(v) < NVME_TESTS_SINCE,
            in_parts: can["selective_self_test_supported"] == true,
            blocks: number(&v["user_capacity"]["blocks"]),
            short_minutes: number(&test["short"]).max(2),
            long_minutes: number(&test["extended"]),
        }
    }
}
fn tool_version(v: &Value) -> (u64, u64) {
    let part = |n: usize| v["smartctl"]["version"][n].as_u64().unwrap_or(0);
    (part(0), part(1))
}

/// A test NekoServer starts.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Test {
    Short,
    Long,
    /// The surface from one block to another.
    Part {
        from: u64,
        to: u64,
    },
}
impl Test {
    /// The part a failure is about, the same on another night.
    pub fn part(&self) -> String {
        match self {
            Test::Short => "short".into(),
            Test::Long => "long".into(),
            Test::Part { from, .. } => format!("from {from}"),
        }
    }
    fn wanted(&self) -> String {
        match self {
            Test::Short => "--test=short".into(),
            Test::Long => "--test=long".into(),
            Test::Part { from, to } => format!("--test=select,{from}-{to}"),
        }
    }
}

/// The only commands the test program gives a drive: ask it, start its own test, look how far
/// it is, and stop it. None of them writes to a file or a partition.
pub fn ask(dev: &str, wake: bool) -> Vec<String> {
    let mut command = words(&[
        "--info",
        "--health",
        "--attributes",
        "--capabilities",
        "--log=selftest",
    ]);
    if !wake {
        command.push("--nocheck=standby,3".into());
    }
    command.push(dev.into());
    command
}
pub fn start(dev: &str, test: &Test) -> Vec<String> {
    let mut command = words(&[]);
    command.extend([test.wanted(), dev.into()]);
    command
}
pub fn look(dev: &str) -> Vec<String> {
    words(&["--capabilities", "--log=selftest", dev])
}
pub fn stop(dev: &str) -> Vec<String> {
    words(&["--abort", dev])
}
fn words(more: &[&str]) -> Vec<String> {
    let all = ["smartctl", "--json"].iter().chain(more);
    all.map(|word| word.to_string()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::path::Path;

    /// An answer written by hand after smartctl's own code (tests/fixtures/smart).
    fn answer(name: &str) -> Value {
        let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/smart");
        let text = std::fs::read_to_string(folder.join(format!("{name}.json"))).unwrap();
        serde_json::from_str(&text).unwrap()
    }

    #[test]
    fn each_ending_is_told_apart() {
        for (name, expected) in [
            ("test-passed", State::Passed),
            ("test-short-failed", State::Failed(None)),
            ("test-long-failed", State::Failed(Some(2_905_178_640))),
            ("test-running", State::Running(40)),
            ("test-cut-by-restart", State::Cut),
            ("test-stopped-by-host", State::Cut),
            ("test-never-run", State::Never),
            ("nvme-test-running", State::Running(37)),
            ("nvme-test-passed", State::Passed),
            ("nvme-test-failed", State::Failed(Some(81_920))),
            ("nvme-test-cut-by-restart", State::Cut),
            ("usb-case-says-nothing", State::Unread),
        ] {
            assert_eq!(state(&answer(name)), expected, "{name}");
        }
        // An ending the drive does not know, and values no drive should give.
        let ata = |status: Value| {
            state(&json!({"ata_smart_data": {"self_test": {"status": {"value": status}}}}))
        };
        assert_eq!(ata(json!(0x30)), State::Cut);
        assert_eq!(ata(json!(0x40)), State::Cut);
        assert_eq!(ata(json!(0x90)), State::Unread);
        assert_eq!(ata(json!("0")), State::Unread);
        assert_eq!(state(&Value::Null), State::Unread);
        assert_eq!(state(&json!({"nvme_self_test_log": {}})), State::Unread);
    }
    #[test]
    fn what_a_drive_can_do_is_read_from_its_answer() {
        let hdd = Able::of(&answer("test-passed"));
        assert!(hdd.turning && hdd.tests && hdd.in_parts && !hdd.nvme && !hdd.old_tool);
        assert_eq!((hdd.blocks, hdd.long_minutes), (7_814_037_168, 480));
        let mut nvme = answer("nvme-test-passed");
        assert!(Able::of(&nvme).tests && !Able::of(&nvme).old_tool);
        nvme["smartctl"]["version"] = json!([7, 3]);
        assert!(Able::of(&nvme).old_tool);
        assert!(!Able::of(&answer("usb-case-says-nothing")).tests);
        assert_eq!(Able::of(&Value::Null).blocks, 0);
    }
    #[test]
    fn the_test_program_gives_smartctl_only_these_arguments() {
        let part = Test::Part { from: 0, to: 99 };
        let said: Vec<String> = [
            ask("/dev/sda", false),
            ask("/dev/sda", true),
            start("/dev/sda", &Test::Short),
            start("/dev/sda", &Test::Long),
            start("/dev/sda", &part),
            look("/dev/sda"),
            stop("/dev/sda"),
        ]
        .iter()
        .map(|command| command.join(" "))
        .collect();
        assert_eq!(
            said,
            [
                "smartctl --json --info --health --attributes --capabilities --log=selftest --nocheck=standby,3 /dev/sda",
                "smartctl --json --info --health --attributes --capabilities --log=selftest /dev/sda",
                "smartctl --json --test=short /dev/sda",
                "smartctl --json --test=long /dev/sda",
                "smartctl --json --test=select,0-99 /dev/sda",
                "smartctl --json --capabilities --log=selftest /dev/sda",
                "smartctl --json --abort /dev/sda",
            ]
        );
    }
}
