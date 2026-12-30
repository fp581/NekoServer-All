//! How long the space on a drive will last, from one reading a day (space_history.rs). Pure
//! arithmetic and its words: nothing here reads a file or a clock.
//!
//! - The household's files are what is used without NekoServer's own snapshots, which grow
//!   for a few months and then stop.
//! - A week's value is the middle of its readings, and a week's growth its value less that of
//!   the week before. A week without enough readings has no value, so no growth is made up.
//! - The rate is the middle one of the last growths, not the average: one big copy does not
//!   change it. The second smallest and the second largest say how sure it is.
//! - "Full" means that the room backups and updates need would be used up.
//! - What is said is rounded, or a range, or that NekoServer can't say.
use crate::{
    space_report::FULL_PERCENT,
    words::{filled, sentences},
};
use serde_json::Value;

const DAYS_A_WEEK: i64 = 7;
/// 1970-01-01 was a Thursday: the days from the Monday before it.
const FIRST_MONDAY: i64 = 3;
/// Readings a week needs to have a value.
const READINGS_A_WEEK: usize = 4;
/// Growths the rate is taken from: at least, and at most.
const GROWTHS_NEEDED: usize = 4;
const GROWTHS_USED: usize = 8;
/// Weeks back a growth still speaks of the household's present habits.
const RECENT_WEEKS: i64 = 16;
/// Whole weeks until the first forecast: one more than the growths, which lie between them.
const WEEKS_NEEDED: i64 = GROWTHS_NEEDED as i64 + 1;
/// A drive whose size changed by more than this share is another drive, or was made bigger.
const SAME_SIZE: f64 = 0.05;

const YEAR: f64 = 365.25 / 7.0;
const MONTH: f64 = YEAR / 12.0;
/// Growth a week, as a share of the drive, below which it is hardly growing: the rate, and
/// the fast weeks.
const HARDLY_RATE: f64 = 0.0005;
const HARDLY_FAST: f64 = 0.005;
/// How many times later than the early end the late end may be, for one value and for a range.
const ONE_VALUE: f64 = 2.0;
const A_RANGE: f64 = 4.0;
/// A week is a big copy when it is this many times the rate, and this share of the drive.
const BIG_TIMES: f64 = 5.0;
const BIG_SHARE: f64 = 0.02;

/// The warning ahead of time starts below so many weeks and ends above so many, each in
/// so many weekly calculations in a row, and only starts on a drive filled this far.
const SOON_BELOW: f64 = 6.0;
const SOON_OVER_ABOVE: f64 = 10.0;
const SOON_IN_A_ROW: u32 = 2;
const SOON_FILLED: f64 = 0.7;
/// Weeks replayed to know whether that warning stands: no state of its own is kept.
const REPLAYED_WEEKS: i64 = 12;

/// The week (Monday to Sunday) a day is in, and the day a week starts on; days are counted
/// since 1970-01-01.
fn week_of(day: i64) -> i64 {
    (day + FIRST_MONDAY).div_euclid(DAYS_A_WEEK)
}
fn monday(week: i64) -> i64 {
    week * DAYS_A_WEEK - FIRST_MONDAY
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Reading {
    day: i64,
    total: f64,
    used: f64,
    /// Used, without NekoServer's own snapshots.
    household: f64,
}
/// A drive's readings, oldest first, and the days files were moved on the Drives page.
#[derive(Clone, Debug, Default)]
pub struct History {
    readings: Vec<Reading>,
    moves: Vec<i64>,
    /// Why the readings start when they do.
    start: Start,
}
#[derive(Clone, Copy, Debug, Default, PartialEq)]
enum Start {
    #[default]
    Ordinary,
    /// Another drive had this one's place before.
    NewDrive,
    /// The drive had another size before: those readings no longer speak of it.
    NewSize,
}
/// A drive as it is now, in bytes. `reserved`: what the next backups and updates need there,
/// with the reserve they keep free.
#[derive(Clone, Copy, Debug)]
pub struct Space {
    pub total: f64,
    pub used: f64,
    pub reserved: f64,
}

fn read(row: &Value) -> Option<Reading> {
    let number = |at: usize| row[at].as_u64().map(|n| n as f64);
    let (total, used) = (number(1)?, number(2)?);
    Some(Reading {
        day: row[0].as_i64()?,
        total,
        used,
        household: (used - number(3)?).max(0.0),
    })
    .filter(|_| total > 0.0)
}
fn same_size(a: f64, b: f64) -> bool {
    (a - b).abs() <= SAME_SIZE * a.max(b)
}
impl History {
    /// The readings of the drive `uuid` in space.json (space_history::kept), up to `today`.
    /// Those from before its size changed are left out.
    pub fn of(kept: &Value, uuid: &str, total: f64, today: i64) -> History {
        let drive = &kept["drives"][uuid];
        let rows = drive["days"].as_array();
        let mut readings: Vec<Reading> = rows.into_iter().flatten().filter_map(read).collect();
        readings.retain(|r| r.day <= today);
        readings.sort_by_key(|r| r.day);
        readings.dedup_by_key(|r| r.day);
        let had = readings.len();
        let sizes: Vec<f64> = readings.iter().map(|r| r.total).chain([total]).collect();
        let changed = sizes.windows(2).rposition(|two| !same_size(two[0], two[1]));
        readings.drain(..changed.map_or(0, |at| at + 1));
        let start = if readings.len() < had {
            Start::NewSize
        } else if replaced(kept, uuid, &drive["name"], readings.first()) {
            Start::NewDrive
        } else {
            Start::Ordinary
        };
        let events = kept["events"].as_array();
        let moves = events.into_iter().flatten().filter_map(|e| e[0].as_i64());
        History {
            readings,
            moves: moves.collect(),
            start,
        }
    }
}
/// Whether another drive with the same role has readings from before `first`.
fn replaced(kept: &Value, uuid: &str, role: &Value, first: Option<&Reading>) -> bool {
    let Some(first) = first else {
        return false;
    };
    let mut others = kept["drives"]
        .as_object()
        .into_iter()
        .flatten()
        .filter(|(other, drive)| *other != uuid && drive["name"] == *role);
    others.any(|(_, drive)| {
        drive["days"][0][0]
            .as_i64()
            .is_some_and(|day| day < first.day)
    })
}

/* ---------- weeks and their growth ---------- */

fn middle(values: &[f64]) -> Option<f64> {
    let mut sorted = values.to_vec();
    sorted.sort_by(f64::total_cmp);
    let half = sorted.len() / 2;
    match sorted.len() {
        0 => None,
        n if n % 2 == 1 => Some(sorted[half]),
        _ => Some((sorted[half - 1] + sorted[half]) / 2.0),
    }
}
/// The weeks that ended before `this_week` and have enough readings: (week, its value).
fn weeks(readings: &[Reading], this_week: i64) -> Vec<(i64, f64)> {
    readings
        .chunk_by(|a, b| week_of(a.day) == week_of(b.day))
        .filter(|week| week.len() >= READINGS_A_WEEK && week_of(week[0].day) < this_week)
        .filter_map(|week| {
            let values: Vec<f64> = week.iter().map(|r| r.household).collect();
            Some((week_of(week[0].day), middle(&values)?))
        })
        .collect()
}
#[derive(Clone, Copy, Debug, PartialEq)]
struct Growth {
    week: i64,
    bytes: f64,
}
/// The growth of each week whose week before has a value too. Files moved on the Drives page
/// change the growth of the week they moved in, and that of the week after.
fn growths(weeks: &[(i64, f64)], moves: &[i64]) -> Vec<Growth> {
    let moved = |week: i64| {
        moves
            .iter()
            .any(|day| [week - 1, week].contains(&week_of(*day)))
    };
    weeks
        .windows(2)
        .filter(|two| two[1].0 == two[0].0 + 1 && !moved(two[1].0))
        .map(|two| Growth {
            week: two[1].0,
            bytes: two[1].1 - two[0].1,
        })
        .collect()
}
/// How fast the household fills a drive, in bytes a week.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Pace {
    low: f64,
    middle: f64,
    high: f64,
    /// The week of a big copy, which the rate leaves out.
    big: Option<Growth>,
}
/// The pace the readings show at the start of `this_week`; None with too few usable weeks.
fn pace(history: &History, this_week: i64) -> Option<Pace> {
    let weeks = weeks(&history.readings, this_week);
    let mut found = growths(&weeks, &history.moves);
    found.retain(|g| g.week >= this_week - RECENT_WEEKS);
    found.drain(..found.len().saturating_sub(GROWTHS_USED));
    if found.len() < GROWTHS_NEEDED {
        return None;
    }
    found.sort_by(|a, b| a.bytes.total_cmp(&b.bytes));
    // With the fewest weeks every one counts; with more, the most extreme on each side does not.
    let edge = usize::from(found.len() > GROWTHS_NEEDED);
    let last = found.len() - 1;
    let bytes: Vec<f64> = found.iter().map(|g| g.bytes).collect();
    let rate = middle(&bytes)?;
    let total = history.readings.last()?.total;
    let is_big = |g: &Growth| g.bytes > BIG_TIMES * rate.max(0.0) && g.bytes > BIG_SHARE * total;
    Some(Pace {
        low: bytes[edge],
        middle: rate,
        high: bytes[last - edge],
        big: Some(found[last]).filter(is_big),
    })
}

/* ---------- the verdict ---------- */

/// What can be said of a drive; times are weeks.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Verdict {
    /// Not enough readings; the day there may be, unless readings are missing.
    TooEarly(Option<i64>),
    /// What is left is needed for the next backups and updates.
    NoRoom,
    HardlyGrowing,
    Shrinking,
    Uneven,
    About(f64),
    Between(f64, f64),
    AtLeast(f64),
}
impl Space {
    /// What the household can still fill.
    fn room(&self) -> f64 {
        self.total - self.used - self.reserved
    }
    /// The weeks until that is full at `rate` bytes a week: never, when nothing is added.
    fn lasts(&self, rate: f64) -> f64 {
        if rate > 0.0 {
            self.room() / rate
        } else {
            f64::INFINITY
        }
    }
}
fn verdict(pace: &Pace, space: &Space) -> Verdict {
    if space.room() <= 0.0 {
        return Verdict::NoRoom;
    }
    let lasts = |rate: f64| space.lasts(rate);
    let (early, usual, late) = (lasts(pace.high), lasts(pace.middle), lasts(pace.low));
    let hardly = pace.middle.abs() < HARDLY_RATE * space.total
        && pace.high < HARDLY_FAST * space.total
        && usual > YEAR;
    if hardly {
        Verdict::HardlyGrowing
    } else if pace.low <= 0.0 && early < YEAR {
        Verdict::Uneven
    } else if pace.middle < 0.0 {
        Verdict::Shrinking
    } else if late <= ONE_VALUE * early {
        Verdict::About(usual)
    } else if early >= 2.0 * YEAR {
        Verdict::AtLeast(early)
    } else if late <= A_RANGE * early {
        Verdict::Between(early, late)
    } else if early >= YEAR {
        Verdict::AtLeast(early)
    } else {
        Verdict::Uneven
    }
}
/// The day the first forecast can be made, when no reading is missed from now on; None when
/// readings are missing already, or files were moved.
fn first_forecast(history: &History, today: i64) -> Option<i64> {
    let first = history.readings.first().map_or(today, |r| r.day);
    let left_of_week = monday(week_of(first) + 1) - first;
    let whole = left_of_week >= READINGS_A_WEEK as i64;
    let start = week_of(first) + i64::from(!whole);
    let this_week = week_of(today);
    let weeks = weeks(&history.readings, this_week);
    let missing = (start..this_week).any(|week| !weeks.iter().any(|(there, _)| *there == week));
    let moved = growths(&weeks, &history.moves).len() + 1 < weeks.len();
    (!missing && !moved).then(|| monday(start + WEEKS_NEEDED))
}

/// What the dashboard says of one drive.
#[derive(Clone, Debug, PartialEq)]
pub struct Forecast {
    /// The verdict, for the code that asks: "early", "no_room", "hardly", "shrinking",
    /// "uneven" or "lasts".
    pub state: &'static str,
    /// The whole line under the drive's bar; empty when an alert says it already.
    pub said: String,
    /// Its sentence about the time left, for the drive's alert.
    pub left: Option<String>,
    /// The usual growth, in bytes a week.
    pub a_week: Option<f64>,
    /// The title of the warning that the drive may be full soon.
    pub soon: Option<String>,
}

/// How a day ("26 January") and a number of bytes are said.
pub type Words<'a> = (&'a dyn Fn(i64) -> String, &'a dyn Fn(f64) -> String);
/// The forecast for the drive called `name`.
pub fn forecast(
    history: &History,
    space: &Space,
    today: i64,
    name: &str,
    (day_words, size_words): Words,
) -> Forecast {
    let this_week = week_of(today);
    let pace = pace(history, this_week);
    let found = pace.as_ref().map_or_else(
        || Verdict::TooEarly(first_forecast(history, today)),
        |pace| verdict(pace, space),
    );
    let percent = whole_percent(space);
    let left = time_left(found);
    let mut said = match found {
        Verdict::TooEarly(from) => too_early(history.start, from.map(day_words)),
        Verdict::NoRoom if percent >= FULL_PERCENT as u64 => String::new(),
        _ => sentences(
            [
                filled(line(found), &[("drive", &name), ("percent", &percent)]),
                left.clone().unwrap_or_default(),
            ]
            .iter()
            .filter(|sentence| !sentence.is_empty()),
        ),
    };
    let big = pace.and_then(|pace| pace.big);
    let usual = !matches!(found, Verdict::NoRoom | Verdict::Uneven);
    if let Some(big) = big.filter(|_| usual) {
        let copy = filled(
            BIG_COPY,
            &[
                ("size", &size_words(big.bytes)),
                ("date", &day_words(monday(big.week))),
            ],
        );
        said = sentences([said, copy]);
    }
    let soon = pace
        .as_ref()
        .and_then(|pace| weeks_left(pace, space))
        .filter(|weeks| *weeks < SOON_OVER_ABOVE && warned(history, space, this_week))
        .map(|weeks| soon_title(name, weeks));
    Forecast {
        state: state(found),
        said,
        left,
        a_week: pace.map(|pace| pace.middle),
        soon,
    }
}
/// The percentage as the page's own numbers round it.
fn whole_percent(space: &Space) -> u64 {
    (100.0 * space.used / space.total + 0.5).floor() as u64
}
fn state(found: Verdict) -> &'static str {
    match found {
        Verdict::TooEarly(_) => "early",
        Verdict::NoRoom => "no_room",
        Verdict::HardlyGrowing => "hardly",
        Verdict::Shrinking => "shrinking",
        Verdict::Uneven => "uneven",
        Verdict::About(_) | Verdict::Between(..) | Verdict::AtLeast(_) => "lasts",
    }
}

/* ---------- the warning ahead of time ---------- */

/// The weeks left at the usual rate (not at the fastest: a guess made of the worst week would
/// warn for nothing). None when NekoServer can't say how long the space lasts.
fn weeks_left(pace: &Pace, space: &Space) -> Option<f64> {
    matches!(
        verdict(pace, space),
        Verdict::About(_) | Verdict::Between(..) | Verdict::AtLeast(_)
    )
    .then(|| space.lasts(pace.middle))
}
/// Whether the warning stands: raised after two weekly calculations in a row below its
/// limit, and over after two above the higher one, or once NekoServer can't say.
fn warned(history: &History, now: &Space, this_week: i64) -> bool {
    let (mut on, mut below, mut above) = (false, 0, 0);
    for week in this_week - REPLAYED_WEEKS..=this_week {
        let Some((weeks, filled)) = at_the_start_of(history, now, week) else {
            (on, below, above) = (false, 0, 0);
            continue;
        };
        below = if weeks < SOON_BELOW && filled > SOON_FILLED {
            below + 1
        } else {
            0
        };
        above = if weeks > SOON_OVER_ABOVE {
            above + 1
        } else {
            0
        };
        on = (on || below >= SOON_IN_A_ROW) && above < SOON_IN_A_ROW;
    }
    on
}
/// The weekly calculation as it was at the start of `week`: the weeks left and how far the
/// drive was filled then.
fn at_the_start_of(history: &History, now: &Space, week: i64) -> Option<(f64, f64)> {
    let last = history.readings.iter().rfind(|r| week_of(r.day) < week)?;
    let space = Space {
        total: last.total,
        used: last.used,
        reserved: now.reserved,
    };
    let weeks = weeks_left(&pace(history, week)?, &space)?;
    Some((weeks, last.used / last.total))
}

/* ---------- the words ---------- */

const BIG_COPY: &str = "The {size} added around {date} are not counted as the usual pace.";

fn line(found: Verdict) -> &'static str {
    match found {
        Verdict::HardlyGrowing => "{drive} is {percent}% full, and it is hardly growing.",
        Verdict::Shrinking => "{drive} is {percent}% full, and it has been getting emptier.",
        Verdict::Uneven => "{drive} is {percent}% full. It fills unevenly, so NekoServer can't say how long the space lasts.",
        Verdict::NoRoom => "{drive} is {percent}% full. The next backups and updates need the room that is left.",
        _ => "{drive} is {percent}% full.",
    }
}
/// Said while there are too few readings; `from`: the day there will be enough.
fn too_early(start: Start, from: Option<String>) -> String {
    let Some(from) = from else {
        return "Not enough history yet. Some of the last weeks don't count, because readings are missing or files were moved between your drives.".into();
    };
    let sentence = match start {
        Start::Ordinary => "Not enough history yet. NekoServer can say how long the space lasts from {date} on.",
        Start::NewDrive => "Not enough history yet, because this drive is new. NekoServer can say how long the space lasts from {date} on.",
        Start::NewSize => "Not enough history yet, because the size of this drive changed. NekoServer can say how long the space lasts from {date} on.",
    };
    filled(sentence, &[("date", &from)])
}

/// A time, rounded to what the readings can carry.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Span {
    UnderTwoWeeks,
    Weeks(usize),
    Months(usize),
    Year,
    YearAndHalf,
    OverTwoYears,
}
/// Up to so many weeks a time is said in weeks.
const IN_WEEKS: f64 = 8.0;
/// Up to so many months it is said in months, and up to so many it is "about a year".
const IN_MONTHS: f64 = 11.5;
const ABOUT_A_YEAR: f64 = 15.0;
fn span(weeks: f64) -> Span {
    let months = weeks / MONTH;
    if weeks < 2.0 {
        Span::UnderTwoWeeks
    } else if weeks <= IN_WEEKS {
        Span::Weeks(weeks.round() as usize)
    } else if months < IN_MONTHS {
        Span::Months(months.round() as usize)
    } else if months < ABOUT_A_YEAR {
        Span::Year
    } else if weeks <= 2.0 * YEAR {
        Span::YearAndHalf
    } else {
        Span::OverTwoYears
    }
}
/// The numbers a `Span` can hold, in words.
const NUMBERS: [&str; 12] = [
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve",
];
fn number(n: usize) -> &'static str {
    NUMBERS[n.clamp(1, NUMBERS.len()) - 1]
}
/// A time as a noun: "five months".
fn said(span: Span) -> String {
    match span {
        Span::UnderTwoWeeks => "two weeks".into(),
        Span::Weeks(n) => filled("{number} weeks", &[("number", &number(n))]),
        Span::Months(n) => filled("{number} months", &[("number", &number(n))]),
        Span::Year => "a year".into(),
        Span::YearAndHalf => "a year and a half".into(),
        Span::OverTwoYears => "two years".into(),
    }
}
/// The sentence about the time left, when there is one to say.
fn time_left(found: Verdict) -> Option<String> {
    match found {
        Verdict::About(weeks) => Some(about(span(weeks))),
        Verdict::Between(early, late) => Some(between(span(early), span(late))),
        Verdict::AtLeast(weeks) => Some(at_least(span(weeks))),
        _ => None,
    }
}
fn about(time: Span) -> String {
    let sentence = match time {
        Span::UnderTwoWeeks => "At this rate less than {time} are left.",
        Span::Weeks(_) | Span::Months(_) => "At this rate about {time} are left.",
        Span::Year | Span::YearAndHalf => "At this rate about {time} is left.",
        Span::OverTwoYears => "At this rate the space lasts more than {time}.",
    };
    filled(sentence, &[("time", &said(time))])
}
fn at_least(time: Span) -> String {
    if time == Span::OverTwoYears {
        return about(time);
    }
    filled(
        "At this rate the space lasts at least {time}.",
        &[("time", &said(time))],
    )
}
fn between(early: Span, late: Span) -> String {
    let same_unit = |a: usize, b: usize, sentence: &str| {
        filled(sentence, &[("early", &number(a)), ("late", &number(b))])
    };
    match (early, late) {
        _ if early == late => about(early),
        (Span::UnderTwoWeeks, _) => filled(
            "At this rate less than {late} are left.",
            &[("late", &said(late))],
        ),
        (Span::Weeks(a), Span::Weeks(b)) => same_unit(
            a,
            b,
            "At this rate between {early} and {late} weeks are left.",
        ),
        (Span::Months(a), Span::Months(b)) => same_unit(
            a,
            b,
            "At this rate between {early} and {late} months are left.",
        ),
        (Span::Year | Span::YearAndHalf, _) | (_, Span::OverTwoYears) => at_least(early),
        _ => filled(
            "At this rate between {early} and {late} are left.",
            &[("early", &said(early)), ("late", &said(late))],
        ),
    }
}
fn soon_title(name: &str, weeks: f64) -> String {
    let time = span(weeks);
    let sentence = if time == Span::UnderTwoWeeks {
        "{drive} may be full in less than {time}"
    } else {
        "{drive} may be full in about {time}"
    };
    filled(sentence, &[("drive", &name), ("time", &said(time))])
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const GB: f64 = 1e9;
    const TB: f64 = 1e12;
    /// A Monday, and the first day of every series below.
    const START: i64 = 20_822 - 7 * 11;

    fn series(total: f64, weekly: &[f64], used: f64) -> Vec<Value> {
        let mut rows = vec![];
        let mut full = used;
        for (week, grown) in weekly.iter().enumerate() {
            full += grown * GB;
            for day in 0..DAYS_A_WEEK {
                let at = START + week as i64 * DAYS_A_WEEK + day;
                rows.push(json!([at, total as u64, full as u64, 0]));
            }
        }
        rows
    }
    fn kept(rows: Vec<Value>) -> Value {
        json!({"drives": {"disk": {"name": "media_hdd", "days": rows}}, "events": []})
    }
    /// The first day after so many weeks from START.
    fn after(weeks: usize) -> i64 {
        START + weeks as i64 * DAYS_A_WEEK
    }
    fn say(kept: &Value, space: Space, today: i64) -> Forecast {
        let history = History::of(kept, "disk", space.total, today);
        let day = |day: i64| format!("day {}", day - START);
        let size = |bytes: f64| format!("{:.0} GB", bytes / GB);
        forecast(&history, &space, today, "Media drive", (&day, &size))
    }
    fn drive(total: f64, used: f64) -> Space {
        Space {
            total,
            used,
            reserved: 0.0,
        }
    }
    /// The forecast for a 4 TB drive after `weekly` growths (the first is where it starts
    /// from), with `room` GB left.
    fn after_weeks(weekly: &[f64], room: f64) -> Forecast {
        let grown: f64 = weekly.iter().sum::<f64>() * GB;
        let used = 4.0 * TB - room * GB;
        let rows = series(4.0 * TB, weekly, used - grown);
        say(&kept(rows), drive(4.0 * TB, used), after(weekly.len()))
    }

    #[test]
    fn days_and_weeks_agree() {
        assert_eq!(monday(week_of(START)), START);
        assert_eq!(week_of(START + 6), week_of(START));
        assert_eq!(week_of(START + 7), week_of(START) + 1);
        assert_eq!((week_of(3), week_of(4), week_of(-3)), (0, 1, 0));
    }
    #[test]
    fn steady_growth_says_about_how_long() {
        let found = after_weeks(&[0.0, 40.0, 41.0, 39.0, 40.0, 42.0, 38.0], 880.0);
        assert_eq!(
            found.said,
            "Media drive is 78% full. At this rate about five months are left."
        );
        assert_eq!(found.state, "lasts");
        assert_eq!(found.a_week, Some(40.0 * GB));
    }
    #[test]
    fn a_drive_that_does_not_grow_has_no_time_left() {
        let found = after_weeks(&[0.0; 6], 880.0);
        assert_eq!(
            found.said,
            "Media drive is 78% full, and it is hardly growing."
        );
        assert_eq!((found.state, found.left), ("hardly", None));
    }
    #[test]
    fn little_growth_still_counts_where_little_room_is_left() {
        // 1 GB a week is nothing for 4 TB, unless 20 GB are left.
        let found = after_weeks(&[0.0, 1.0, 1.0, 1.0, 1.0, 1.0], 20.0);
        assert_eq!(
            found.left.unwrap(),
            "At this rate about five months are left."
        );
    }
    #[test]
    fn a_shrinking_drive_has_no_time_left_sentence() {
        let found = after_weeks(&[0.0, -30.0, -20.0, -25.0, -10.0, 2.0, -40.0], 880.0);
        assert_eq!(
            found.said,
            "Media drive is 78% full, and it has been getting emptier."
        );
        assert_eq!((found.state, found.left), ("shrinking", None));
    }
    #[test]
    fn no_forecast_before_four_full_weeks() {
        let rows = series(4.0 * TB, &[0.0, 40.0, 40.0, 40.0], TB);
        // Monday of the fifth week: four weeks of readings hold only three growths.
        let found = say(&kept(rows), drive(4.0 * TB, TB), after(4));
        assert_eq!(found.state, "early");
        assert_eq!(
            found.said,
            "Not enough history yet. NekoServer can say how long the space lasts from day 35 on."
        );
        let rows = series(4.0 * TB, &[0.0, 40.0, 40.0, 40.0, 40.0], TB);
        assert_eq!(
            say(&kept(rows.clone()), drive(4.0 * TB, TB), after(5) - 1).state,
            "early"
        );
        assert_eq!(
            say(&kept(rows), drive(4.0 * TB, TB), after(5)).state,
            "lasts"
        );
        // No reading at all, on a Monday and on a Friday, which is too late for its week.
        let none = json!({"drives": {}, "events": []});
        for (today, first) in [(START, "day 35"), (START + 4, "day 42")] {
            let said = say(&none, drive(TB, 0.0), today).said;
            assert!(said.contains(first), "{said}");
        }
    }
    #[test]
    fn three_weeks_and_a_gap_say_not_enough_history() {
        let mut rows = series(4.0 * TB, &[0.0, 40.0, 40.0, 40.0, 40.0, 40.0], TB);
        // The server was off in the third week, but for three days.
        rows.retain(|row| !(START + 14..START + 18).contains(&row[0].as_i64().unwrap()));
        let found = say(&kept(rows), drive(4.0 * TB, TB), after(6));
        assert_eq!(found.state, "early");
        assert!(
            found.said.contains("readings are missing"),
            "{}",
            found.said
        );
    }
    #[test]
    fn a_gap_in_a_long_history_makes_no_growth() {
        let mut rows = series(4.0 * TB, &[40.0; 9], TB);
        rows.retain(|row| !(START + 14..START + 28).contains(&row[0].as_i64().unwrap()));
        let found = say(&kept(rows), drive(4.0 * TB, 3.2 * TB), after(9));
        // The 120 GB between the weeks around the gap are nobody's week.
        assert_eq!(found.a_week, Some(40.0 * GB));
    }
    #[test]
    fn readings_dated_ahead_of_today_do_not_count() {
        let mut rows = series(4.0 * TB, &[40.0; 7], TB);
        let right = say(&kept(rows.clone()), drive(4.0 * TB, 3.2 * TB), after(7));
        // Taken while the clock was a month ahead, then it was put back.
        rows.push(json!([after(11), 4_000_000_000_000_u64, 9, 0]));
        let found = say(&kept(rows), drive(4.0 * TB, 3.2 * TB), after(7));
        assert_eq!(found, right);
        assert_eq!(found.state, "lasts");
    }
    #[test]
    fn a_single_big_copy_does_not_change_the_rate_and_is_named() {
        let quiet = after_weeks(&[0.0, 25.0, 26.0, 25.0, 24.0, 27.0, 25.0], 880.0);
        let copied = after_weeks(&[0.0, 25.0, 26.0, 400.0, 24.0, 27.0, 25.0], 880.0);
        assert_eq!(copied.left, quiet.left);
        assert_eq!(
            copied.said,
            quiet.said + " The 400 GB added around day 21 are not counted as the usual pace."
        );
    }
    #[test]
    fn big_copies_every_week_are_the_rate() {
        let found = after_weeks(&[0.0, 90.0, 110.0, 100.0, 95.0, 105.0], 880.0);
        assert_eq!(found.a_week, Some(100.0 * GB));
        assert_eq!(
            found.left.unwrap(),
            "At this rate about two months are left."
        );
        assert!(!found.said.contains("usual pace"));
    }
    #[test]
    fn uneven_weeks_say_they_are_uneven() {
        for weekly in [
            [0.0, 1.0, 200.0, 3.0, 150.0, 90.0, 2.0],
            [0.0, 50.0, -60.0, 70.0, -20.0, 80.0, 40.0],
        ] {
            let found = after_weeks(&weekly, 880.0);
            assert_eq!(found.state, "uneven", "{weekly:?}");
            assert_eq!(found.left, None);
        }
    }
    #[test]
    fn weeks_that_differ_say_a_range() {
        let found = after_weeks(&[0.0, 25.0, 70.0, 60.0, 25.0, 40.0, 80.0], 880.0);
        assert_eq!(
            found.left.unwrap(),
            "At this rate between three and eight months are left."
        );
    }
    #[test]
    fn the_first_three_monthly_snapshots_are_not_growth() {
        let mut rows = series(4.0 * TB, &[0.0; 12], TB);
        for (at, row) in rows.iter_mut().enumerate() {
            let own = (at as u64 / 28 + 1) * 100_000_000_000;
            row[2] = json!(row[2].as_u64().unwrap() + own);
            row[3] = json!(own);
        }
        let found = say(&kept(rows), drive(4.0 * TB, 1.3 * TB), after(12));
        assert_eq!(found.state, "hardly", "{}", found.said);
    }
    #[test]
    fn a_moved_kind_is_left_out_of_the_week_it_moved_in() {
        // 900 GB moved here on the Friday of the fourth week: the middle of that week does
        // not see them, the next one does.
        let weekly = [0.0, 40.0, 40.0, 40.0, 940.0, 40.0, 40.0, 40.0];
        let mut history = kept(series(4.0 * TB, &weekly, TB));
        let space = drive(4.0 * TB, 2.5 * TB);
        assert!(say(&history, space, after(8)).said.contains("usual pace"));
        history["events"] = json!([[START + 25, "move"]]);
        let found = say(&history, space, after(8));
        assert!(!found.said.contains("usual pace"), "{}", found.said);
        assert_eq!(found.a_week, Some(40.0 * GB));
        // With no other weeks yet, NekoServer waits for them.
        let early = say(&history, space, after(5));
        assert!(early.said.contains("files were moved"), "{}", early.said);
    }
    #[test]
    fn a_replaced_drive_starts_again() {
        let old = series(4.0 * TB, &[40.0; 10], TB);
        // The same filesystem made bigger: from its first reading on.
        let mut rows = old.clone();
        for row in rows.iter_mut().skip(63) {
            row[1] = json!(8_000_000_000_000_u64);
        }
        let found = say(&kept(rows), drive(8.0 * TB, 2.0 * TB), after(10));
        assert_eq!(found.state, "early");
        assert!(
            found.said.contains("size of this drive changed"),
            "{}",
            found.said
        );
        assert!(found.said.contains("day 98"), "{}", found.said);
        // Today's size alone tells it too, before the day's reading.
        let grown = say(&kept(old.clone()), drive(8.0 * TB, 2.0 * TB), after(10));
        assert_eq!(grown.state, "early");
        // Another filesystem in its place.
        let mut both = kept(vec![json!([after(9), 8_000_000_000_000_u64, 5, 0])]);
        both["drives"]["older"] = json!({"name": "media_hdd", "days": old});
        let found = say(&both, drive(8.0 * TB, 5.0), after(9));
        assert!(found.said.contains("this drive is new"), "{}", found.said);
    }
    #[test]
    fn a_nearly_full_drive_has_little_time_or_none() {
        let weekly = [0.0, 40.0, 41.0, 39.0, 40.0, 42.0];
        assert_eq!(
            after_weeks(&weekly, 70.0).said,
            "Media drive is 98% full. At this rate less than two weeks are left."
        );
        // The room backups need is gone: the drive's own alert speaks.
        let used = 3.97 * TB;
        let rows = series(4.0 * TB, &weekly, used - 202.0 * GB);
        let mut space = drive(4.0 * TB, used);
        space.reserved = 30.0 * GB;
        let found = say(&kept(rows.clone()), space, after(6));
        assert_eq!((found.state, found.said.as_str()), ("no_room", ""));
        // Below 90% there is no such alert.
        space.used = 3.0 * TB;
        space.reserved = TB;
        let found = say(&kept(rows), space, after(6));
        assert!(
            found.said.ends_with("need the room that is left."),
            "{}",
            found.said
        );
    }
    #[test]
    fn the_words_round_as_written_here() {
        let months = |n: f64| n * MONTH;
        for (weeks, words) in [
            (0.1, "At this rate less than two weeks are left."),
            (1.9, "At this rate less than two weeks are left."),
            (2.0, "At this rate about two weeks are left."),
            (5.6, "At this rate about six weeks are left."),
            (8.0, "At this rate about eight weeks are left."),
            (8.1, "At this rate about two months are left."),
            (months(5.4), "At this rate about five months are left."),
            (months(11.4), "At this rate about eleven months are left."),
            (months(11.6), "At this rate about a year is left."),
            (
                months(16.0),
                "At this rate about a year and a half is left.",
            ),
            (
                months(23.0),
                "At this rate about a year and a half is left.",
            ),
            (
                months(25.0),
                "At this rate the space lasts more than two years.",
            ),
        ] {
            assert_eq!(time_left(Verdict::About(weeks)).unwrap(), words, "{weeks}");
        }
        for (early, late, words) in [
            (1.0, 4.0, "At this rate less than four weeks are left."),
            (
                3.0,
                7.0,
                "At this rate between three and seven weeks are left.",
            ),
            (
                6.0,
                months(5.0),
                "At this rate between six weeks and five months are left.",
            ),
            (
                months(3.0),
                months(9.0),
                "At this rate between three and nine months are left.",
            ),
            (
                months(5.0),
                months(13.0),
                "At this rate between five months and a year are left.",
            ),
            (
                months(8.0),
                months(30.0),
                "At this rate the space lasts at least eight months.",
            ),
            (
                months(12.0),
                months(20.0),
                "At this rate the space lasts at least a year.",
            ),
        ] {
            let said = time_left(Verdict::Between(early, late)).unwrap();
            assert_eq!(said, words, "{early} {late}");
        }
        assert_eq!(
            time_left(Verdict::AtLeast(200.0)).unwrap(),
            "At this rate the space lasts more than two years."
        );
    }
    #[test]
    fn space_soon_needs_two_weeks_in_a_row() {
        let weekly = [0.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0];
        let soon = |weeks: usize, room: f64| {
            let found = after_weeks(&weekly[..weeks], room);
            (found.left.is_some(), found.soon)
        };
        // The first calculation there is: below the limit, but only once.
        assert_eq!(soon(5, 400.0), (true, None));
        let title = "Media drive may be full in about four weeks";
        assert_eq!(soon(6, 400.0), (true, Some(title.into())));
        // Seven weeks left now, eight a week ago.
        assert_eq!(soon(6, 700.0), (true, None));
    }
    #[test]
    fn the_warning_ends_when_there_is_room_again() {
        let weekly = [0.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0];
        let rows = series(4.0 * TB, &weekly, 3.0 * TB);
        let warned = |used: f64| say(&kept(rows.clone()), drive(4.0 * TB, used), after(7)).soon;
        assert!(warned(3.6 * TB).is_some());
        // Files deleted since the last weekly calculation: the page would contradict itself.
        assert_eq!(warned(2.0 * TB), None);
        // A drive that is not filled far yet is no reason to warn.
        let half = series(4.0 * TB, &[0.0, 500.0, 500.0, 500.0, 500.0, 500.0], 0.0);
        assert_eq!(
            say(&kept(half), drive(4.0 * TB, 2.5 * TB), after(6)).soon,
            None
        );
    }
    #[test]
    fn readings_in_any_order_and_clocks_that_jump_never_give_a_wrong_time() {
        // A small generator with a fixed seed: the same series in every run.
        let mut seed: u64 = 2027;
        let mut next = |below: u64| {
            seed = seed.wrapping_mul(6_364_136_223_846_793_005).wrapping_add(1);
            (seed >> 33) % below
        };
        for _ in 0..500 {
            let total = 1 + next(4_000);
            let rows = (0..next(120)).map(|_| {
                let day = START - 200 + next(400) as i64;
                json!([
                    day,
                    total * 1_000_000_000,
                    next(4_000) * 1_000_000_000,
                    next(500)
                ])
            });
            let mut history = kept(rows.collect());
            history["events"] = json!([[START - 50 + next(100) as i64, "move"]]);
            let space = Space {
                total: total as f64 * GB,
                used: next(total + 1) as f64 * GB,
                reserved: next(100) as f64 * GB,
            };
            let today = START - 100 + next(300) as i64;
            let found = say(&history, space, today);
            let read = History::of(&history, "disk", space.total, today);
            if let Some(pace) = pace(&read, week_of(today)) {
                for time in [pace.low, pace.middle, pace.high].map(|rate| space.lasts(rate)) {
                    assert!(space.room() <= 0.0 || time > 0.0, "{time}");
                }
            }
            assert!(!found.said.contains('{'), "{}", found.said);
        }
        // Rows that are no readings are passed over.
        let odd = kept(vec![
            json!([]),
            json!(["x", 1, 2, 3]),
            json!([START, 0, 0, 0]),
            json!(null),
        ]);
        assert_eq!(say(&odd, drive(TB, 0.0), START).state, "early");
    }
    /// One year of made-up households, printed for a person to read before a release:
    /// `cargo test replay -- --ignored --nocapture`.
    #[test]
    #[ignore = "prints a table to read"]
    fn replay() {
        let holiday = |week: usize| if (26..30).contains(&week) { 80.0 } else { 8.0 };
        let films = |week: usize| [5.0, 60.0, 12.0, 0.0, 45.0][week % 5];
        let import = |week: usize| if week == 1 { 1500.0 } else { 12.0 };
        let households: [(&str, &dyn Fn(usize) -> f64); 4] = [
            ("steady photos", &|_| 10.0),
            ("film weekends", &films),
            ("a holiday", &holiday),
            ("an import", &import),
        ];
        for (name, grown) in households {
            println!("\n{name}");
            let weekly: Vec<f64> = (0..52).map(grown).collect();
            for weeks in 1..=weekly.len() {
                let used: f64 = TB + weekly[..weeks].iter().sum::<f64>() * GB;
                let rows = series(4.0 * TB, &weekly[..weeks], TB);
                let found = say(&kept(rows), drive(4.0 * TB, used), after(weeks));
                println!("{weeks:>3} {} {:?}", found.said, found.soon);
            }
        }
    }
}
