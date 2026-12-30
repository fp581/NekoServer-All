//! The test program against a made-up drive that answers as smartctl does.
use super::*;
use chrono::TimeZone;
use std::cell::{Cell, RefCell};

const ID: &str = "0123456789abcdef";
const BLOCKS: u64 = 7_814_037_168;

/// How the made-up drive ends a test.
#[derive(Clone, Copy, PartialEq)]
enum Way {
    /// It takes the time it says, and finds this block damaged when it reads it.
    Finishes(Option<u64>),
    CutsOff,
    NeverEnds,
    Disappears,
}
/// A test at work in the drive: when it began, how long it takes, and its blocks.
struct AtWork {
    began: i64,
    seconds: i64,
    blocks: (u64, u64),
    kind: u64,
}
struct Computer {
    now: Cell<DateTime<Local>>,
    way: Cell<Way>,
    asleep: Cell<bool>,
    /// The time in which another task is at work.
    busy: Cell<Option<(DateTime<Local>, DateTime<Local>)>>,
    free: Cell<f64>,
    in_use: Cell<bool>,
    own_schedule: Cell<bool>,
    boot: RefCell<String>,
    /// The drive's answer apart from its tests.
    answer: RefCell<Value>,
    at_work: RefCell<Option<AtWork>>,
    status: Cell<u64>,
    log: RefCell<Vec<Value>>,
    asked: RefCell<Vec<String>>,
}
impl Computer {
    /// A hard drive of 4 TB that reads its surface in 480 minutes, on the 5th at 00:10.
    fn new() -> Computer {
        Computer {
            now: Cell::new(at(5, 0, 10)),
            way: Cell::new(Way::Finishes(None)),
            asleep: Cell::new(false),
            busy: Cell::new(None),
            free: Cell::new(f64::INFINITY),
            in_use: Cell::new(false),
            own_schedule: Cell::new(false),
            boot: RefCell::new("boot-1".into()),
            answer: RefCell::new(json!({
                "smartctl": {"version": [7, 4]}, "device": {"protocol": "ATA"},
                "rotation_rate": 5400, "temperature": {"current": 31},
                "user_capacity": {"blocks": BLOCKS}, "smart_status": {"passed": true},
                "ata_smart_data": {"self_test": {"polling_minutes": {"short": 2, "extended": 480}},
                    "capabilities": {"self_tests_supported": true, "selective_self_test_supported": true}},
            })),
            at_work: RefCell::new(None),
            status: Cell::new(0),
            log: RefCell::default(),
            asked: RefCell::default(),
        }
    }
    fn ssd() -> Computer {
        let computer = Computer::new();
        computer.answer.borrow_mut()["rotation_rate"] = json!(0);
        computer
    }
    fn end(&self, status: u64, block: Option<u64>) {
        let Some(test) = self.at_work.borrow_mut().take() else {
            return;
        };
        self.status.set(status);
        let mut entry = json!({"type": {"value": test.kind}, "status": {"value": status},
            "lifetime_hours": self.now.get().timestamp() / 3600});
        if let Some(block) = block {
            entry["lba"] = json!(block);
        }
        self.log.borrow_mut().insert(0, entry);
    }
    /// The drive goes on with its test up to now.
    fn go_on(&self) {
        let gone = match &*self.at_work.borrow() {
            Some(test) => (
                self.now.get().timestamp() - test.began,
                test.seconds,
                test.blocks,
            ),
            None => return,
        };
        let (gone, seconds, (from, to)) = gone;
        match self.way.get() {
            Way::CutsOff if gone >= 60 => self.end(0x25, None),
            Way::Finishes(Some(bad)) if gone >= 60 && (from..=to).contains(&bad) => {
                self.end(0x74, Some(bad));
            }
            Way::Finishes(_) if gone >= seconds => self.end(0, None),
            _ => {}
        }
    }
    fn begin(&self, wanted: &str) {
        let (seconds, blocks, kind) = match wanted.strip_prefix("select,") {
            Some(part) => {
                let (from, to) = part.split_once('-').unwrap();
                let (from, to): (u64, u64) = (from.parse().unwrap(), to.parse().unwrap());
                let seconds = u128::from(to - from) * 480 * 60 / u128::from(BLOCKS);
                (seconds as i64, (from, to), 4)
            }
            None if wanted == "long" => (480 * 60, (0, BLOCKS), 2),
            None => (120, (0, 0), 1),
        };
        *self.at_work.borrow_mut() = Some(AtWork {
            began: self.now.get().timestamp(),
            seconds,
            blocks,
            kind,
        });
    }
    /// The tests started, and how often one was stopped.
    fn tests(&self) -> Vec<String> {
        let asked = self.asked.borrow();
        let of = |command: &String| {
            let mut words = command.split(' ');
            words.find_map(|word| word.strip_prefix("--test=").map(str::to_string))
        };
        asked.iter().filter_map(of).collect()
    }
    fn stops(&self) -> usize {
        let asked = self.asked.borrow();
        asked
            .iter()
            .filter(|command| command.contains("--abort"))
            .count()
    }
}
impl World for Computer {
    fn ask(&self, command: &[String]) -> (i32, Value) {
        self.asked.borrow_mut().push(command.join(" "));
        self.go_on();
        if self.way.get() == Way::Disappears && self.at_work.borrow().is_some() {
            return (2, json!({"smartctl": {"exit_status": 2}}));
        }
        if self.asleep.get() {
            if command.iter().any(|word| word.starts_with("--nocheck")) {
                return (3, json!({"smartctl": {"exit_status": 3}}));
            }
            self.asleep.set(false);
        }
        if let Some(wanted) = command.iter().find_map(|word| word.strip_prefix("--test=")) {
            self.begin(wanted);
            return (0, Value::Null);
        }
        if command.iter().any(|word| word == "--abort") {
            self.end(0x15, None);
            return (0, Value::Null);
        }
        let mut answer = self.answer.borrow().clone();
        let status = match &*self.at_work.borrow() {
            Some(test) => {
                let gone = self.now.get().timestamp() - test.began;
                let left = (10 - gone * 10 / test.seconds.max(1)).clamp(1, 9);
                0xf0 + left as u64
            }
            None => self.status.get(),
        };
        answer["ata_smart_data"]["self_test"]["status"] = json!({"value": status});
        answer["ata_smart_self_test_log"]["standard"]["table"] = json!(*self.log.borrow());
        (0, answer)
    }
    fn quiet(&self) -> bool {
        let now = self.now.get();
        let at_work = self.busy.get();
        at_work.is_none_or(|(from, until)| now < from || now >= until)
    }
    fn now(&self) -> DateTime<Local> {
        self.now.get()
    }
    fn wait(&self, seconds: u64) {
        self.now.set(self.now.get() + Duration::from_secs(seconds));
    }
    fn free(&self) -> f64 {
        self.free.get()
    }
    fn in_use(&self, devs: &[String]) -> BTreeSet<String> {
        self.wait(WATCH_SECONDS);
        let used = devs.iter().filter(|_| self.in_use.get());
        used.cloned().collect()
    }
    fn boot(&self) -> String {
        self.boot.borrow().clone()
    }
    fn own_schedule(&self) -> bool {
        self.own_schedule.get()
    }
}
fn at(day: u32, hour: u32, minute: u32) -> DateTime<Local> {
    Local
        .with_ymd_and_hms(2027, 3, day, hour, minute, 0)
        .unwrap()
}

/// The program's folder and its drive.
struct Bench {
    folder: Folder,
    drive: Drive,
}
impl Bench {
    fn new(name: &str) -> Bench {
        let root = crate::testkit::temp_dir()
            .join(format!("neko-drive-test-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        Bench {
            folder: Folder(root),
            drive: Drive {
                id: ID.into(),
                dev: "sda".into(),
                by_id: "ata-X".into(),
                usb: false,
                failing: false,
            },
        }
    }
    fn program<'a>(&'a self, computer: &'a Computer) -> Program<'a> {
        Program::new(computer, &self.folder, vec![self.drive.clone()])
    }
    /// One run of the timer, as the service does it.
    fn night(&self, computer: &Computer) -> Value {
        let mut program = self.program(computer);
        program.stop_left_over().unwrap();
        program.night().unwrap();
        self.record()
    }
    fn night_at(&self, computer: &Computer, time: DateTime<Local>) -> Value {
        computer.now.set(time);
        self.night(computer)
    }
    fn record(&self) -> Value {
        read_note(&self.folder)["drives"][ID].clone()
    }
    fn results(&self) -> Results {
        Results(read_note(&self.folder))
    }
}
impl Drop for Bench {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.folder.0);
    }
}

#[test]
fn a_hard_drive_is_read_in_parts_until_its_whole_surface_is_done() {
    let (bench, computer) = (Bench::new("parts"), Computer::new());
    let first = bench.night(&computer);
    let size = BLOCKS / 480 * PART_MINUTES;
    assert_eq!(computer.tests(), [format!("select,0-{}", size - 1)]);
    assert_eq!(first["next"], size);
    let shown = bench.results().shown(ID, computer.now());
    assert_eq!(
        (&shown["percent"], &shown["running"]),
        (&json!(9), &json!(false))
    );
    // Night after night, each part follows the one before it, and the last takes the rest.
    let mut runs = 1;
    while bench.record()["done"].is_null() && runs < 20 {
        bench.night_at(&computer, at(6 + runs, 0, 10));
        runs += 1;
    }
    assert_eq!(runs, 11);
    assert!(computer.tests()[10].ends_with(&format!("-{}", BLOCKS - 1)));
    let done = bench.record();
    assert_eq!(
        (&done["done"], &done["last"]["passed"]),
        (&json!("2027-03"), &json!(true))
    );
    assert_eq!(
        bench.results().tests(ID).passed_at,
        computer.now().timestamp() as f64
    );
    // Nothing more this month. The next round begins on the 2nd, not on the 1st.
    bench.night_at(&computer, at(28, 0, 10));
    let april = |day: u32| Local.with_ymd_and_hms(2027, 4, day, 0, 10, 0).unwrap();
    bench.night_at(&computer, april(1));
    assert_eq!(computer.tests().len(), 11);
    bench.night_at(&computer, april(2));
    assert_eq!(computer.tests().len(), 12);
    assert_eq!(computer.stops(), 0);
}
#[test]
fn an_ssd_never_gets_a_long_test() {
    let (bench, computer) = (Bench::new("ssd"), Computer::ssd());
    let done = bench.night(&computer);
    assert_eq!(computer.tests(), ["short"]);
    assert_eq!(
        (&done["done"], &done["whole"]),
        (&json!("2027-03"), &json!(false))
    );
    bench.night_at(&computer, at(6, 0, 10));
    assert_eq!(computer.tests().len(), 1);
}
#[test]
fn a_part_ends_when_another_task_begins_and_is_done_again() {
    let (bench, computer) = (Bench::new("gives-way"), Computer::new());
    computer.busy.set(Some((at(5, 0, 30), at(5, 2, 0))));
    let record = bench.night(&computer);
    // Stopped within one look of the other task's start, and nothing counted.
    assert_eq!(computer.stops(), 1);
    assert!(computer.now() <= at(5, 0, 30) + Duration::from_secs(STEP_SECONDS));
    assert!(record["next"].is_null() && record["at_work"].is_null());
    assert_eq!(bench.results().tests(ID), Tests::default());
    // The next try is a smaller part of the same place.
    bench.night_at(&computer, at(6, 0, 10));
    let small = BLOCKS / 480 * SMALL_PART_MINUTES;
    assert_eq!(computer.tests()[1], format!("select,0-{}", small - 1));
}
#[test]
fn no_part_starts_when_a_backup_is_due_before_it_would_end() {
    let (bench, computer) = (Bench::new("due"), Computer::new());
    computer.free.set(30.0 * 60.0);
    bench.night(&computer);
    assert!(computer.tests().is_empty());
    // Room for a small part only.
    computer.free.set(45.0 * 60.0);
    let record = bench.night(&computer);
    assert_eq!(record["next"], BLOCKS / 480 * SMALL_PART_MINUTES);
    // The night is nearly over, or is over.
    computer.free.set(f64::INFINITY);
    for time in [at(6, 6, 45), at(6, 7, 0), at(6, 14, 10)] {
        bench.night_at(&computer, time);
    }
    assert_eq!(computer.tests().len(), 1);
}
#[test]
fn nothing_starts_on_a_drive_that_must_be_left_alone() {
    let left_alone = |name: &str, change: &dyn Fn(&mut Bench, &Computer)| {
        let (mut bench, computer) = (Bench::new(name), Computer::new());
        change(&mut bench, &computer);
        bench.night(&computer);
        assert!(computer.tests().is_empty(), "{name}");
        assert_eq!(computer.stops(), 0, "{name}");
    };
    left_alone("busy", &|_, c| c.busy.set(Some((at(5, 0, 0), at(5, 1, 0)))));
    left_alone("in-use", &|_, c| c.in_use.set(true));
    left_alone("failing", &|b, _| b.drive.failing = true);
    left_alone("asleep", &|_, c| c.asleep.set(true));
    left_alone("warm", &|_, c| {
        c.answer.borrow_mut()["temperature"]["current"] = json!(50)
    });
    left_alone("own-schedule", &|_, c| c.own_schedule.set(true));
    // A test somebody else started.
    left_alone("other-test", &|_, c| {
        c.way.set(Way::NeverEnds);
        c.begin("long");
    });
}
#[test]
fn a_part_cut_by_a_restart_is_done_again() {
    let (bench, computer) = (Bench::new("restart"), Computer::new());
    let mut program = bench.program(&computer);
    program.note["drives"][ID] = json!({"by_id": "ata-X", "next": 1000, "begun": "2027-03", "since": 1,
        "at_work": {"boot": "boot-0", "part": [1000, 2000], "percent": 50}});
    program.save().unwrap();
    bench.night(&computer);
    assert_eq!(computer.stops(), 0);
    assert!(computer.tests()[0].starts_with("select,1000-"));
    assert!(!bench.results().tests(ID).failed);
}
#[test]
fn a_run_that_was_killed_leaves_no_test_behind() {
    let (bench, computer) = (Bench::new("killed"), Computer::new());
    computer.begin("select,0-1000000000");
    let mut program = bench.program(&computer);
    program.note["drives"][ID] = json!({"at_work": {"boot": "boot-1"}, "asked": true});
    program.stop_left_over().unwrap();
    assert_eq!(computer.stops(), 1);
    let record = bench.record();
    assert!(record["at_work"].is_null() && record["asked"].is_null());
    // The end of a run that ended well stops nothing.
    bench.program(&computer).stop_left_over().unwrap();
    assert_eq!(computer.stops(), 1);
}
#[test]
fn damage_is_a_failure_and_the_same_part_is_read_again_on_another_night() {
    let (bench, computer) = (Bench::new("damage"), Computer::new());
    computer.way.set(Way::Finishes(Some(5_000_000)));
    let record = bench.night(&computer);
    assert_eq!(record["failures"][0]["block"], 5_000_000);
    assert_eq!(record["last"]["passed"], false);
    let tests = bench.results().tests(ID);
    assert!(tests.failed && !tests.failed_again);
    // Not again in the same night.
    bench.night_at(&computer, at(5, 5, 40));
    assert_eq!(computer.tests().len(), 1);
    bench.night_at(&computer, at(6, 0, 10));
    assert!(bench.results().tests(ID).failed_again);
    // A whole round without a failure clears it.
    computer.way.set(Way::Finishes(None));
    for day in 7..20 {
        bench.night_at(&computer, at(day, 0, 10));
    }
    assert!(!bench.results().tests(ID).failed);
}
#[test]
fn a_test_the_drive_cuts_off_is_no_failure() {
    let (mut bench, computer) = (Bench::new("cut"), Computer::new());
    bench.drive.usb = true;
    // Two short tests first, to see that the case lets them end.
    bench.night(&computer);
    bench.night_at(&computer, at(6, 0, 10));
    assert_eq!(computer.tests(), ["short", "short"]);
    computer.way.set(Way::CutsOff);
    for day in 7..10 {
        bench.night_at(&computer, at(day, 0, 10));
    }
    let record = bench.record();
    assert_eq!(record["short_only"], true);
    assert!(!bench.results().tests(ID).failed);
    assert_eq!(
        bench.results().shown(ID, computer.now())["remark"],
        "usb_short"
    );
    computer.way.set(Way::Finishes(None));
    let record = bench.night_at(&computer, at(10, 0, 10));
    assert_eq!(computer.tests().last().unwrap(), "short");
    assert_eq!(record["done"], "2027-03");
}
#[test]
fn a_test_that_never_ends_is_stopped_and_left_after_three_nights() {
    let (bench, computer) = (Bench::new("stuck"), Computer::ssd());
    computer.way.set(Way::NeverEnds);
    for day in 5..8 {
        bench.night_at(&computer, at(day, 0, 10));
    }
    let record = bench.record();
    assert_eq!(
        (&record["remark"], &record["done"]),
        (&json!("no_end"), &json!("2027-03"))
    );
    assert_eq!(computer.stops(), 3);
    assert!(!bench.results().tests(ID).failed);
}
#[test]
fn a_drive_that_is_pulled_out_is_no_failure() {
    let (bench, computer) = (Bench::new("pulled"), Computer::new());
    computer.way.set(Way::Disappears);
    let record = bench.night(&computer);
    assert!(record["at_work"].is_null() && record["next"].is_null());
    assert_eq!(bench.results().tests(ID), Tests::default());
}
#[test]
fn a_drive_that_always_sleeps_is_woken_after_ten_nights_once_a_night() {
    let (bench, computer) = (Bench::new("sleeper"), Computer::new());
    for day in 5..15 {
        computer.asleep.set(true);
        bench.night_at(&computer, at(day, 0, 10));
    }
    assert!(computer.tests().is_empty() && computer.asleep.get());
    computer.way.set(Way::CutsOff);
    bench.night_at(&computer, at(15, 0, 10));
    assert_eq!(computer.tests().len(), 1);
    // Asleep again an hour later: it is left alone until it had no chance for ten more nights.
    computer.asleep.set(true);
    bench.night_at(&computer, at(15, 5, 40));
    bench.night_at(&computer, at(16, 0, 10));
    assert!(computer.asleep.get());
}
#[test]
fn a_drive_that_takes_no_test_is_said_so_and_left() {
    for (name, change, why) in [
        ("none", json!({"device": {"protocol": "ATA"}}), "no_tests"),
        (
            "old-tool",
            json!({"device": {"protocol": "NVMe"}, "nvme_optional_admin_commands": {"self_test": true}}),
            "old_tool",
        ),
    ] {
        let (bench, computer) = (Bench::new(name), Computer::new());
        let mut answer = change;
        answer["smartctl"] = json!({"version": [7, 3]});
        *computer.answer.borrow_mut() = answer;
        let record = bench.night(&computer);
        assert_eq!(
            (&record["cannot"], &record["done"]),
            (&json!(why), &json!("2027-03"))
        );
        assert!(bench.results().tests(ID).none && computer.tests().is_empty());
    }
}
#[test]
fn a_test_asked_for_runs_in_the_day_waits_and_goes_on() {
    let (bench, computer) = (Bench::new("asked"), Computer::new());
    computer.now.set(at(20, 14, 0));
    computer.free.set(60.0);
    // A task that takes an hour begins during the second part.
    computer.busy.set(Some((at(20, 15, 0), at(20, 16, 0))));
    let mut program = bench.program(&computer);
    program.asked("fedcba9876543210").unwrap();
    assert!(computer.tests().is_empty());
    program.asked(ID).unwrap();
    assert_eq!(computer.stops(), 1);
    let last = computer.tests().pop().unwrap();
    assert!(last.ends_with(&format!("-{}", BLOCKS - 1)), "{last}");
    let record = bench.record();
    assert_eq!(
        (&record["done"], &record["asked"]),
        (&json!("2027-03"), &Value::Null)
    );
    // A failing drive is not worked harder.
    let mut failing = Bench::new("asked-failing");
    failing.drive.failing = true;
    let computer = Computer::new();
    failing.program(&computer).asked(ID).unwrap();
    assert!(computer.tests().is_empty());
}
#[test]
fn the_tests_linux_starts_itself_are_read() {
    let (bench, computer) = (Bench::new("smartd"), Computer::new());
    computer.own_schedule.set(true);
    // A failure from before NekoServer looked is no news.
    computer.begin("short");
    computer.end(0x74, Some(7));
    bench.night(&computer);
    assert!(!bench.results().tests(ID).failed);
    computer.now.set(at(6, 0, 10));
    computer.begin("long");
    computer.end(0x74, Some(9));
    bench.night(&computer);
    bench.night(&computer);
    let tests = bench.results().tests(ID);
    assert!(tests.failed && !tests.failed_again);
    assert_eq!(
        bench.results().shown(ID, computer.now())["own_schedule"],
        true
    );
    assert!(computer.tests().is_empty());
}

#[test]
fn only_known_drives_in_whole_mirrors_are_tested() {
    let root = crate::testkit::temp_dir().join(format!("neko-drive-list-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let folder = Folder(root.clone());
    for (n, by_id, level) in [
        (1, "ata-A", "fine"),
        (2, "ata-B", "replace"),
        (3, "ata-C", "fine"),
    ] {
        let h =
            json!({"format": "neko-drive-health-v1", "days": [], "by_id": by_id, "level": level});
        folder.write(&format!("{n:016}"), &h, 0.0).unwrap();
    }
    let disk = |dev: &str, by_id: &str, array: Value| json!({"dev": dev, "by_id": by_id, "array": array, "transport": "sata"});
    let disks = [
        disk("sda", "ata-A", Value::Null),
        disk("sdb", "ata-B", json!("md-md0")),
        disk("sdc", "ata-C", json!("md-md1")),
        disk("sdd", "ata-new", Value::Null),
        disk("sde", "", Value::Null),
    ];
    let weak = BTreeSet::from(["md-md1".to_string()]);
    let found: Vec<(String, bool)> = drives(&disks, &folder, &weak)
        .into_iter()
        .map(|drive| (drive.dev, drive.failing))
        .collect();
    assert_eq!(
        found,
        [("sda".to_string(), false), ("sdb".to_string(), true)]
    );
    fs::remove_dir_all(&root).unwrap();
}
#[test]
fn a_mirror_that_lost_a_drive_is_weak() {
    let root = crate::testkit::temp_dir().join(format!("neko-weak-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let write = |file: &str, text: &str| {
        let file = root.join(file);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, text).unwrap();
    };
    for (name, degraded) in [("md0", "0"), ("md1", "1")] {
        write(&format!("block/{name}/md/array_state"), "clean");
        write(&format!("block/{name}/md/level"), "raid1");
        write(&format!("block/{name}/md/degraded"), degraded);
    }
    write("btrfs/aa/devinfo/1/missing", "0");
    write("btrfs/bb/devinfo/2/missing", "1");
    let weak = weak_mirrors(&root.join("block"), &root.join("btrfs"));
    assert_eq!(weak.into_iter().collect::<Vec<_>>(), ["btrfs-bb", "md-md1"]);
    fs::remove_dir_all(&root).unwrap();
}
#[test]
fn a_drive_in_use_is_told_from_an_idle_one() {
    let stats = |sda: u64, sdb: u64| {
        format!("   8  0 sda 10 0 {sda} 5 10 0 0 5 0\n   8  16 sdb 10 0 100 5 10 0 {sdb} 5 0\n")
    };
    let devs = ["sda", "sdb", "sdz"].map(String::from);
    let sectors = IN_USE * WATCH_SECONDS / 512 + 1;
    let busy = busy_disks(&stats(0, 0), &stats(1000, sectors), &devs);
    assert_eq!(busy, BTreeSet::from(["sdb".to_string()]));
}
#[test]
fn an_open_film_is_seen() {
    let root = crate::testkit::temp_dir().join(format!("neko-film-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let process = |pid: &str, name: &str, file: &str| {
        let folder = root.join(pid);
        fs::create_dir_all(folder.join("fd")).unwrap();
        fs::write(folder.join("comm"), format!("{name}\n")).unwrap();
        std::os::unix::fs::symlink(file, folder.join("fd/7")).unwrap();
    };
    process("10", "jellyfin", "/config/data/library.db");
    process("11", "rsync", "/data/movies/a.mkv");
    assert!(!film_open(&root));
    process("12", "ffmpeg", "/data/movies/A Film (2020).MKV");
    assert!(film_open(&root));
    fs::remove_dir_all(&root).unwrap();
}
#[test]
fn a_schedule_of_linuxs_own_is_read_from_its_settings() {
    assert!(schedules("DEVICESCAN -a -s (S/../.././02|L/../../6/03)"));
    assert!(!schedules(
        "# DEVICESCAN -a -s S/../.././02\nDEVICESCAN -a -m root"
    ));
}
