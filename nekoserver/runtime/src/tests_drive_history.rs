//! The rules about a drive's counters, day by day.
use super::*;
use crate::drive_health;

const START: f64 = 1_800_000_000.0;
const HALF_HOUR: f64 = 1800.0;

/// A drive read twice a day apart from its first readings, as the collector does.
struct Seen {
    h: Value,
    now: f64,
    tests: Tests,
}
impl Seen {
    fn first(counts: &[(&'static str, u64)]) -> Seen {
        let mut seen = Seen {
            h: json!({"format": FORMAT, "days": [], "level": FINE}),
            now: START,
            tests: Tests::default(),
        };
        seen.read(counts);
        seen.now += HALF_HOUR;
        seen.read(counts);
        seen
    }
    fn read(&mut self, counts: &[(&'static str, u64)]) {
        self.read_own(counts, None);
    }
    fn read_own(&mut self, counts: &[(&'static str, u64)], own: Option<&'static str>) {
        let reading = Reading {
            counts: counts.iter().copied().collect(),
            own,
            hours: Some(1000),
        };
        note(&mut self.h, &reading, self.now);
        judge(&mut self.h, &self.tests, self.now);
    }
    /// `days` later, two readings that agree.
    fn later(&mut self, days: f64, counts: &[(&'static str, u64)]) -> &str {
        self.now += days * DAY;
        self.read(counts);
        self.now += HALF_HOUR;
        self.read(counts);
        self.level()
    }
    fn level(&self) -> &str {
        self.h["level"].as_str().unwrap()
    }
    fn code(&self) -> &str {
        self.h["code"].as_str().unwrap_or("")
    }
}

#[test]
fn an_upgrade_turns_no_old_count_into_an_alert() {
    let old = [("replaced", 8), ("uncorrectable", 2172), ("cable", 5000)];
    let mut seen = Seen::first(&old);
    assert_eq!(seen.level(), FINE);
    assert_eq!(seen.later(40.0, &old), FINE);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    assert_eq!(count(&seen.h, Counter::Replaced), Some(8));
    assert_eq!(since_start(&seen.h, Counter::Replaced), Some(0));
    assert_eq!(details(&seen.h)["cable"], json!({"count": 5000, "new": 0}));
}
#[test]
fn one_odd_reading_never_raises_an_alert() {
    let well = [("unreadable", 0), ("uncorrectable", 0), ("cable", 0)];
    let odd = [("unreadable", 60), ("uncorrectable", 900), ("cable", 900)];
    let mut seen = Seen::first(&well);
    seen.now += HALF_HOUR;
    seen.read(&odd);
    seen.now += HALF_HOUR;
    seen.read(&well);
    assert_eq!(seen.level(), FINE);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    assert_eq!(seen.later(2.0, &well), FINE);
    // Two readings of one moment are one reading.
    seen.now += HALF_HOUR;
    seen.read(&odd);
    seen.now += 10.0;
    seen.read(&odd);
    assert_eq!(seen.level(), FINE);
    // An odd first reading is no starting point that everything grows from.
    let mut first = Seen::first(&[("uncorrectable", 0)]);
    first.h = json!({"format": FORMAT, "days": [], "level": FINE});
    first.read(&[("uncorrectable", 0)]);
    assert_eq!(first.later(0.1, &[("uncorrectable", 2172)]), FINE);
}
#[test]
fn data_lost_again_and_again_asks_for_a_new_drive() {
    let mut seen = Seen::first(&[("uncorrectable", 2172)]);
    assert_eq!(seen.later(1.0, &[("uncorrectable", 2174)]), WATCH);
    assert_eq!((seen.code(), &seen.h["found"]), ("lost_data", &json!(2)));
    let limit = 2172 + FAILING_LOST;
    assert_eq!(seen.later(1.0, &[("uncorrectable", limit - 1)]), WATCH);
    assert_eq!(seen.later(1.0, &[("uncorrectable", limit)]), REPLACE);
    assert_eq!(seen.code(), "lost_data_again");
    // It never ends by itself.
    seen.tests.passed_at = seen.now + 90.0 * DAY;
    assert_eq!(seen.later(100.0, &[("uncorrectable", limit)]), REPLACE);
    // What is older than a month does not add up.
    let mut slow = Seen::first(&[("uncorrectable", 0)]);
    assert_eq!(
        slow.later(1.0, &[("uncorrectable", FAILING_LOST - 1)]),
        WATCH
    );
    assert_eq!(slow.later(40.0, &[("uncorrectable", FAILING_LOST)]), WATCH);
}
#[test]
fn lost_data_beside_new_unreadable_places_is_worse() {
    let level = |unreadable: u64, lost: u64| {
        let mut seen = Seen::first(&[("unreadable", 3), ("uncorrectable", 9)]);
        let counts = [("unreadable", 3 + unreadable), ("uncorrectable", 9 + lost)];
        seen.later(0.5, &counts).to_string()
    };
    assert_eq!(level(1, FAILING_LOST_AND_UNREADABLE), REPLACE);
    assert_eq!(level(1, FAILING_LOST_AND_UNREADABLE - 1), WATCH);
    // The unreadable places were there before.
    assert_eq!(level(0, FAILING_LOST_AND_UNREADABLE), WATCH);
}
#[test]
fn unreadable_places_are_watched_and_never_mean_a_new_drive_alone() {
    let mut seen = Seen::first(&[("unreadable", 0)]);
    assert_eq!(seen.later(1.0, &[("unreadable", 9)]), FINE);
    assert_eq!(seen.later(1.1, &[("unreadable", 9)]), WATCH);
    assert_eq!(seen.code(), "few_unreadable");
    for places in [20, 200, 5000] {
        assert_eq!(seen.later(1.0, &[("unreadable", places)]), WATCH);
    }
    // Many are said at once.
    let mut many = Seen::first(&[("unreadable", 0)]);
    assert_eq!(many.later(1.0, &[("unreadable", MANY_UNREADABLE)]), WATCH);
}
#[test]
fn a_drive_that_slept_has_not_said_it_again() {
    let mut seen = Seen::first(&[("unreadable", 3)]);
    seen.now += 5.0 * DAY;
    judge(&mut seen.h, &seen.tests, seen.now);
    assert_eq!(seen.level(), FINE);
}
#[test]
fn a_repaired_drive_is_well_again_after_a_whole_test() {
    let mut seen = Seen::first(&[("unreadable", 3)]);
    assert_eq!(seen.later(1.1, &[("unreadable", 3)]), WATCH);
    assert_eq!(seen.later(1.0, &[("unreadable", 0)]), WATCH);
    // Clean for two weeks, but no whole test passed since the warning.
    assert_eq!(seen.later(15.0, &[("unreadable", 0)]), WATCH);
    seen.tests.passed_at = seen.now;
    assert_eq!(seen.later(1.0, &[("unreadable", 0)]), FINE);
    assert_eq!(seen.h["well_again"]["places"], true);
    // A drive that takes no test needs none.
    let mut untested = Seen::first(&[("unreadable", 3)]);
    untested.tests.none = true;
    untested.later(1.1, &[("unreadable", 3)]);
    untested.later(1.0, &[("unreadable", 0)]);
    assert_eq!(untested.later(15.0, &[("unreadable", 0)]), FINE);
}
#[test]
fn replaced_places_alone_are_a_reason_to_watch() {
    let mut seen = Seen::first(&[("replaced", 8)]);
    for places in [9, 10, 11, 5000] {
        assert_eq!(seen.later(1.0, &[("replaced", places)]), WATCH);
        assert_eq!(seen.code(), "replaced_some");
    }
    // Many from before are said once, and end like any other sign.
    let mut old = Seen::first(&[("replaced", 100)]);
    assert_eq!((old.level(), old.code()), (WATCH, "replaced_before"));
    assert_eq!(old.later(1.0, &[("replaced", 100)]), WATCH);
    old.tests.passed_at = old.now;
    assert_eq!(old.later(1.0, &[("replaced", 100)]), FINE);
    assert_eq!(old.later(1.0, &[("replaced", 100)]), FINE);
    assert_eq!(Seen::first(&[("replaced", 99)]).level(), FINE);
}
#[test]
fn damage_that_spreads_in_two_ways_asks_for_a_new_drive() {
    let grown = |unreadable: u64, replaced: u64| {
        let mut seen = Seen::first(&[("unreadable", 3), ("replaced", 7)]);
        let counts = [("unreadable", 3 + unreadable), ("replaced", 7 + replaced)];
        seen.later(0.5, &counts);
        (seen.level().to_string(), seen.code().to_string())
    };
    let failing = grown(FAILING_UNREADABLE, FAILING_REPLACED);
    assert_eq!(failing, (REPLACE.into(), "two_signs".into()));
    assert_eq!(grown(FAILING_UNREADABLE - 1, FAILING_REPLACED).0, WATCH);
    assert_eq!(grown(FAILING_UNREADABLE, FAILING_REPLACED - 1).0, WATCH);
    // Two small signs are watched.
    assert_eq!(grown(20, 1).0, WATCH);
}
#[test]
fn a_failed_self_test_is_watched_until_the_same_part_fails_again() {
    let mut seen = Seen::first(&[]);
    seen.tests.failed = true;
    assert_eq!(seen.later(1.0, &[]), WATCH);
    assert_eq!(seen.code(), "test_failed");
    seen.tests.failed_again = true;
    assert_eq!(seen.later(1.0, &[]), REPLACE);
    assert_eq!(seen.code(), "test_failed_again");
}
#[test]
fn the_drives_own_verdict_needs_a_second_reading() {
    let mut seen = Seen::first(&[]);
    seen.now += HALF_HOUR;
    seen.read_own(&[], Some("failed"));
    assert_eq!(seen.level(), FINE);
    assert!(to_ask_again(&seen.h));
    let mut odd = Seen {
        h: seen.h.clone(),
        now: seen.now + ASK_AGAIN,
        tests: seen.tests,
    };
    odd.read_own(&[], None);
    assert_eq!(odd.level(), FINE);
    assert!(!to_ask_again(&odd.h));
    seen.now += ASK_AGAIN;
    seen.read_own(&[], Some("failed"));
    assert_eq!((seen.level(), seen.code()), (REPLACE, "failed"));
}

#[test]
fn cable_errors_that_grow_ask_for_the_cable_and_old_ones_say_nothing() {
    let mut seen = Seen::first(&[("cable", 12)]);
    // A few on one day are nothing.
    seen.later(1.0, &[("cable", 20)]);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    seen.later(1.0, &[("cable", 30)]);
    assert_eq!(cable_errors(&seen.h, seen.now), Some(18));
    assert_eq!(seen.level(), FINE);
    // It ends by itself once no more come.
    seen.later(8.0, &[("cable", 30)]);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    // Many in one day.
    seen.later(1.0, &[("cable", 130)]);
    assert_eq!(cable_errors(&seen.h, seen.now), Some(100));
}
#[test]
fn a_checked_cable_counts_only_new_errors() {
    let mut seen = Seen::first(&[("cable", 0)]);
    seen.later(1.0, &[("cable", 214)]);
    assert_eq!(cable_errors(&seen.h, seen.now), Some(214));
    let checked = seen.now;
    cable_checked(&mut seen.h, checked);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    // Told again of the same press, nothing changes.
    seen.later(0.1, &[("cable", 220)]);
    cable_checked(&mut seen.h, checked);
    seen.later(1.0, &[("cable", 226)]);
    assert_eq!(cable_errors(&seen.h, seen.now), Some(12));
}
#[test]
fn cable_errors_with_unreadable_places_speak_of_the_drive() {
    let mut seen = Seen::first(&[("cable", 0), ("unreadable", 0)]);
    seen.later(1.0, &[("cable", 200), ("unreadable", 2)]);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    seen.later(1.0, &[("cable", 400), ("unreadable", 4)]);
    assert_eq!(cable_errors(&seen.h, seen.now), None);
    assert_eq!(seen.level(), WATCH);
}
/// The standard's statistics and the maker's attribute count differently: one that comes or
/// goes never looks like growth of the other.
#[test]
fn a_counter_is_compared_only_with_itself() {
    let mut seen = Seen::first(&[("replaced", 3)]);
    assert_eq!(
        seen.later(1.0, &[("replaced", 3), ("replaced_stat", 80)]),
        FINE
    );
    assert_eq!(count(&seen.h, Counter::Replaced), Some(80));
    assert_eq!(seen.later(1.0, &[("replaced", 3)]), FINE);
    assert_eq!(count(&seen.h, Counter::Replaced), Some(3));
}
#[test]
fn a_clock_that_jumped_is_forgotten() {
    let mut seen = Seen::first(&[("replaced", 0)]);
    let before = seen.now;
    seen.later(400.0, &[("replaced", 0)]);
    // Put back: the reading from the future goes, and new ones count again.
    seen.now = before + DAY;
    seen.read(&[("replaced", 0)]);
    assert_eq!(seen.h["at"], seen.now);
    let days = seen.h["days"].as_array().unwrap();
    assert!(days
        .iter()
        .all(|day| day_number_of(day) <= day_of(seen.now)));
    // A reading dated a little before the newest one does not count.
    let at = seen.h["at"].clone();
    seen.now -= 0.5 * DAY;
    seen.read(&[("replaced", 90)]);
    assert_eq!(seen.h["at"], at);
}
#[test]
fn old_days_are_thinned_to_one_a_month() {
    let mut h =
        json!({"days": (0..1000).map(|day| json!({"day": day, "cable": day})).collect::<Vec<_>>()});
    note_day(&mut h, json!({"day": 1000, "cable": 5}), 1000);
    let days = h["days"].as_array().unwrap();
    let kept: Vec<i64> = days.iter().map(day_number_of).collect();
    assert_eq!(kept[..3], [0, 30, 60]);
    assert_eq!(kept.iter().filter(|day| **day > 600).count(), 400);
    // The same day again keeps the higher count.
    note_day(&mut h, json!({"day": 1000, "cable": 3}), 1000);
    let last = h["days"].as_array().unwrap().last().unwrap();
    assert_eq!(*last, json!({"day": 1000, "cable": 5}));
}

/// The file is named by the drive's own identity, so another socket changes nothing, and a
/// damaged one is set aside.
#[test]
fn the_history_follows_the_drive_not_its_kernel_name() {
    let root = crate::testkit::temp_dir().join(format!("neko-history-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let folder = Folder(root.clone());
    let answer = |dev: &str| {
        json!({"device": {"name": dev}, "smart_status": {"passed": true},
            "model_name": "WDC WD40EFRX", "serial_number": "INVENTED"})
    };
    let mut ids = vec![];
    for (dev, at) in [("/dev/sda", START), ("/dev/sdc", START + DAY)] {
        let said = answer(dev);
        let id = drive_health::drive_id(&said).unwrap();
        let mut h = folder.read(&id);
        note(&mut h, &drive_health::reading(&said).unwrap(), at);
        folder.write(&id, &h, at).unwrap();
        ids.push(id);
    }
    assert_eq!(ids[0], ids[1]);
    let known = folder.known();
    assert_eq!(known.len(), 1);
    assert_eq!(known[0].1["readings"], 2);
    let file = root.join(format!("{}.json", ids[0]));
    fs::write(&file, "{cut off").unwrap();
    let h = folder.read(&ids[0]);
    assert_eq!(h["level"], FINE);
    folder.write(&ids[0], &h, START).unwrap();
    let names = crate::known_drives::names_in(&root);
    assert!(
        names.iter().any(|name| name.contains(".json.damaged-")),
        "{names:?}"
    );
    assert_eq!(folder.known().len(), 1);
    fs::remove_dir_all(&root).unwrap();
}
