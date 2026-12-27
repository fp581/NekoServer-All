//! Words for people, written so that each sentence can be translated later as one whole
//! (WRITING.md, "Writing for translation"). The same helpers as `nekoserver/translatable.py`
//! and the pages' "words for people" block, giving the same text for the same inputs (the
//! tests below carry tests/test_translatable.py's vectors).
//!
//! - `filled` puts named values into a whole sentence: `filled("Back up {folder}", &[("folder", &f)])`.
//! - `counted` chooses a whole sentence per plural form: `counted(n, &BACKUPS_FAILED, &[])`.
//! - `listed` says a list as the language does: "A, B and C".
//! - `Technical` and `Given` mark a value that is never translated (a command, a path, a code)
//!   or a name someone gave (a drive's label, an app, a family member).
//!
//! `LANGUAGE` is the one place the language is set; English is the only one today.

use std::fmt::{self, Display};

pub const LANGUAGE: &str = "en";

/// Each language's writing direction. A marked value is set apart by Unicode's invisible
/// isolates, only in a sentence that reads right to left.
const DIRECTIONS: [(&str, Direction); 1] = [("en", Direction::LeftToRight)];
/// Each language's plural rule: a number in, the CLDR name of its form out.
/// A language's plural rule: a number in, the CLDR name of its form out.
type Rule = fn(u128) -> &'static str;
const PLURAL_RULES: [(&str, Rule); 1] = [("en", english_plural)];
/// How each language says a list: the words between the items, and before the last.
const LIST_WORDS: [(&str, [(&str, &str); 3]); 1] =
    [("en", [(", ", " and "), (", ", " or "), (", ", ", ")])];

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Direction {
    LeftToRight,
    #[cfg_attr(not(test), allow(dead_code))] // the first right-to-left language (Hebrew) adds it
    RightToLeft,
}

#[cfg(test)]
thread_local! {
    /// A test's stand-in for a right-to-left language and its plural rule.
    static TRIED: std::cell::Cell<Option<(Direction, Rule)>> =
        const { std::cell::Cell::new(None) };
}

fn direction() -> Direction {
    #[cfg(test)]
    if let Some((direction, _)) = TRIED.with(std::cell::Cell::get) {
        return direction;
    }
    of_language(&DIRECTIONS)
}

fn plural_rule() -> Rule {
    #[cfg(test)]
    if let Some((_, rule)) = TRIED.with(std::cell::Cell::get) {
        return rule;
    }
    of_language(&PLURAL_RULES)
}

fn of_language<T: Copy>(table: &[(&str, T)]) -> T {
    table
        .iter()
        .find(|(language, _)| *language == LANGUAGE)
        .map_or(table[0].1, |(_, value)| *value)
}

/// English's plural forms (CLDR): "one" for exactly 1, "other" for anything else.
fn english_plural(n: u128) -> &'static str {
    if n == 1 {
        "one"
    } else {
        "other"
    }
}

/// The CLDR name of `n`'s plural form in this language ("one", "two", "few", "many", "other").
pub fn plural_form(n: u128) -> &'static str {
    plural_rule()(n)
}

/// A sentence for each plural form, `{count}` standing for the number. English gives `one`
/// and `other`; a language with more forms adds `two`, `few`, `many`; `other` stands in for
/// any form missing.
#[derive(Clone, Copy, Debug)]
pub struct Forms {
    pub one: &'static str,
    pub other: &'static str,
    pub two: Option<&'static str>,
    pub few: Option<&'static str>,
    pub many: Option<&'static str>,
}

impl Forms {
    /// English's two forms.
    pub const fn new(one: &'static str, other: &'static str) -> Self {
        Forms {
            one,
            other,
            two: None,
            few: None,
            many: None,
        }
    }

    fn of(&self, form: &str) -> &'static str {
        match form {
            "one" => Some(self.one),
            "two" => self.two,
            "few" => self.few,
            "many" => self.many,
            _ => None,
        }
        .unwrap_or(self.other)
    }
}

/// A number `counted` can take: any whole number, said as it is.
pub trait Count: Copy + Display {
    fn magnitude(self) -> u128;
}

macro_rules! counts {
    ($($kind:ty),*) => {$(
        impl Count for $kind {
            fn magnitude(self) -> u128 {
                // A negative number takes the "other" form (English: never "one").
                u128::try_from(self).unwrap_or(u128::MAX)
            }
        }
    )*};
}
counts!(u8, u16, u32, u64, usize, i32, i64);

/// A named value put into a sentence.
pub type Named<'a> = [(&'a str, &'a dyn Display)];

/// `sentence` with its named values put in: `filled("Back up {folder}", &[("folder", &"Photos")])`.
/// A mark (`{name}`, the name made of letters, digits and `_`) that `named` does not name
/// stays as it is; braces that are not a mark are text.
pub fn filled(sentence: &str, named: &Named) -> String {
    let mut said = String::with_capacity(sentence.len());
    let mut rest = sentence;
    while let Some(open) = rest.find('{') {
        said.push_str(&rest[..open]);
        let after = &rest[open + 1..];
        let name_end = after
            .find(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
            .unwrap_or(after.len());
        let name = &after[..name_end];
        let value = named
            .iter()
            .find(|(key, _)| *key == name)
            .map(|(_, value)| value);
        match value {
            Some(value) if !name.is_empty() && after[name_end..].starts_with('}') => {
                said.push_str(&value.to_string());
                rest = &after[name_end + 1..];
            }
            _ => {
                said.push('{');
                rest = after;
            }
        }
    }
    said.push_str(rest);
    said
}

/// A sentence about a number, in the form the language's plural rules choose for it:
/// `counted(2, &Forms::new("{count} backup failed", "{count} backups failed"), &[])`.
/// `{count}` is `n` as it is, unless `named` gives `count` (to show it as `number(n)`, say).
pub fn counted<N: Count>(n: N, forms: &Forms, named: &Named) -> String {
    let form = forms.of(plural_form(n.magnitude()));
    if named.iter().any(|(key, _)| *key == "count") {
        return filled(form, named);
    }
    let mut all: Vec<(&str, &dyn Display)> = vec![("count", &n)];
    all.extend_from_slice(named);
    filled(form, &all)
}

/// How a list is said.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum How {
    /// "A, B and C"
    And,
    /// "A, B or C"
    Or,
    /// "A, B, C": a list that is not part of a sentence.
    Plain,
}

/// A list as the language says it: "A", "A and B", "A, B and C".
pub fn listed<I>(items: I, how: How) -> String
where
    I: IntoIterator,
    I::Item: Display,
{
    let words = of_language(&LIST_WORDS);
    let (between, last) = words[how as usize];
    let shown = items
        .into_iter()
        .map(|item| item.to_string())
        .collect::<Vec<_>>();
    match shown.split_last() {
        None => String::new(),
        Some((only, [])) => only.clone(),
        Some((end, rest)) => format!("{}{last}{end}", rest.join(between)),
    }
}

/// Whole sentences said one after the other, each but the last ended with its full stop
/// ("First. Second"): the last is left as it was given, as a report's reason is (its reader
/// ends it, common::sanitize).
pub fn sentences<I>(items: I) -> String
where
    I: IntoIterator,
    I::Item: Display,
{
    let mut said = String::new();
    for item in items {
        if !said.is_empty() {
            let ended = said.ends_with(['.', '!', '?', '…']);
            said.push_str(if ended { " " } else { ". " });
        }
        said.push_str(&item.to_string());
    }
    said
}

/// The first `shown` of `items` as a list, and how many more there are: "A, B and C", or
/// "A, B, C and 7 more" (a long list of files, say, cut to the first ten).
pub fn listed_first<T: Display>(items: &[T], shown: usize) -> String {
    if items.len() <= shown {
        return listed(items, How::And);
    }
    counted(
        items.len() - shown,
        &MORE,
        &[("first", &listed(&items[..shown], How::Plain))],
    )
}
/// The end of a list cut short (`listed_first`).
const MORE: Forms = Forms::new("{first} and {count} more", "{first} and {count} more");

/// A whole number with the language's thousands separator: 12,345.
pub fn number<N: Count>(n: N) -> String {
    let digits = n.to_string();
    let (sign, digits) = digits
        .strip_prefix('-')
        .map_or(("", digits.as_str()), |rest| ("-", rest));
    let mut grouped = String::with_capacity(digits.len() + digits.len() / 3);
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at) % 3 == 0 {
            grouped.push(',');
        }
        grouped.push(digit);
    }
    format!("{sign}{grouped}")
}

/// A value never translated and always read left to right: a command, a path, an address, a
/// serial number, a setting's name, an error code.
#[derive(Clone, Copy, Debug)]
pub struct Technical<T: Display>(pub T);

/// A name a person or another app gave (a drive's label, a folder, an app's own name, a family
/// member): shown as it was given, in the direction it is written in.
#[derive(Clone, Copy, Debug)]
pub struct Given<T: Display>(pub T);

fn isolated(f: &mut fmt::Formatter, start: char, value: &dyn Display) -> fmt::Result {
    match direction() {
        Direction::LeftToRight => write!(f, "{value}"),
        Direction::RightToLeft => write!(f, "{start}{value}\u{2069}"),
    }
}

impl<T: Display> Display for Technical<T> {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        isolated(f, '\u{2066}', &self.0) // left to right, whatever is around it
    }
}

impl<T: Display> Display for Given<T> {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        isolated(f, '\u{2068}', &self.0) // in the direction of its own first letters
    }
}

#[cfg(test)]
mod tests {
    //! tests/test_translatable.py's vectors: the same English as translatable.py.
    use super::*;

    const BACKUPS: Forms = Forms::new("{count} backup failed", "{count} backups failed");
    const LRI: &str = "\u{2066}";
    const FSI: &str = "\u{2068}";
    const PDI: &str = "\u{2069}";

    fn hebrew_shape(n: u128) -> &'static str {
        match n {
            1 => "one",
            2 => "two",
            _ => "other",
        }
    }

    fn as_if(direction: Direction, rule: Rule, check: impl FnOnce()) {
        TRIED.with(|tried| tried.set(Some((direction, rule))));
        check();
        TRIED.with(|tried| tried.set(None));
    }

    #[test]
    fn filled_puts_named_values_in_and_leaves_unknown_marks() {
        let named: &Named = &[("folder", &"Photos"), ("drive", &"USB")];
        assert_eq!(
            filled("Back up {folder} to {drive}", named),
            "Back up Photos to USB"
        );
        assert_eq!(
            filled("Keep {kept}, {unknown}", &[("kept", &3)]),
            "Keep 3, {unknown}"
        );
        // Braces that are not a mark are text, not a format.
        assert_eq!(filled("{\"a\": 1} {x}", &[("x", &"y")]), "{\"a\": 1} y");
        assert_eq!(filled("{} {", &[]), "{} {");
    }

    #[test]
    fn counted_chooses_a_whole_sentence_per_form() {
        assert_eq!(counted(1, &BACKUPS, &[]), "1 backup failed");
        let said = [0, 2, 1000].map(|n| counted(n, &BACKUPS, &[]));
        assert_eq!(
            said,
            [
                "0 backups failed",
                "2 backups failed",
                "1000 backups failed"
            ]
        );
        // The number shown another way, and the sentence's other values.
        let files = Forms::new("{count} file", "{count} files");
        assert_eq!(
            counted(12345, &files, &[("count", &number(12345))]),
            "12,345 files"
        );
        let on = Forms::new("{count} on {drive}", "{count} on {drive}");
        assert_eq!(counted(2, &on, &[("drive", &"USB")]), "2 on USB");
    }

    #[test]
    fn a_language_with_more_forms_fits_and_other_stands_in() {
        let forms = Forms {
            one: "one:{count}",
            other: "other:{count}",
            two: Some("two:{count}"),
            few: None,
            many: None,
        };
        as_if(Direction::RightToLeft, hebrew_shape, || {
            let said = [1, 2, 3, 20].map(|n| counted(n, &forms, &[]));
            assert_eq!(said, ["one:1", "two:2", "other:3", "other:20"]);
            // English's two forms only: the language's "two" falls back on "other".
            assert_eq!(counted(2, &BACKUPS, &[]), "2 backups failed");
        });
    }

    #[test]
    fn listed_says_a_list_as_english_does() {
        let lists: [&[&str]; 4] = [&[], &["A"], &["A", "B"], &["A", "B", "C"]];
        assert_eq!(
            lists.map(|items| listed(items, How::And)),
            ["", "A", "A and B", "A, B and C"]
        );
        assert_eq!(listed(["A", "B", "C"], How::Or), "A, B or C");
        assert_eq!(listed(["A", "B", "C"], How::Plain), "A, B, C");
        assert_eq!(listed(vec!["A", "B"].into_iter(), How::And), "A and B"); // any iterable
        assert_eq!(listed([1, 2], How::And), "1 and 2");
    }

    #[test]
    fn marked_values_are_unchanged_left_to_right() {
        let command = Technical("sudo bash install.sh");
        assert_eq!(command.to_string(), "sudo bash install.sh");
        assert_eq!(
            filled("Run {command}.", &[("command", &command)]),
            "Run sudo bash install.sh."
        );
        let both: [&dyn Display; 2] = [&Given("Photos"), &Technical("/mnt/a")];
        assert_eq!(listed(both, How::And), "Photos and /mnt/a");
    }

    #[test]
    fn marked_values_are_isolated_in_a_sentence_that_reads_right_to_left() {
        as_if(Direction::RightToLeft, english_plural, || {
            let named: &Named = &[
                ("command", &Technical("ls -l")),
                ("drive", &Given("Fotos")),
                ("plain", &"x"),
            ];
            assert_eq!(
                filled("{command} {drive} {plain}", named),
                format!("{LRI}ls -l{PDI} {FSI}Fotos{PDI} x")
            );
            let items: [&dyn Display; 2] = [&Technical("a"), &"b"];
            assert_eq!(listed(items, How::Plain), format!("{LRI}a{PDI}, b"));
        });
    }

    #[test]
    fn a_long_list_is_cut_to_its_first_items() {
        let items = ["a", "b", "c", "d"];
        assert_eq!(listed_first(&items, 4), "a, b, c and d");
        assert_eq!(listed_first(&items, 2), "a, b and 2 more");
        assert_eq!(listed_first(&items, 3), "a, b, c and 1 more");
        assert_eq!(listed_first::<&str>(&[], 3), "");
    }

    #[test]
    fn sentences_are_said_one_after_the_other() {
        assert_eq!(
            sentences(["One", "Two. ", "Three?"].map(str::trim)),
            "One. Two. Three?"
        );
        assert_eq!(sentences(["Cut…", "Last."]), "Cut… Last.");
        assert_eq!(sentences::<[&str; 0]>([]), "");
    }

    #[test]
    fn number_groups_thousands() {
        assert_eq!(
            [0, 999, 1000, 12345, 1234567].map(number),
            ["0", "999", "1,000", "12,345", "1,234,567"]
        );
        assert_eq!(number(-12345i64), "-12,345");
        assert_eq!(plural_form(1), "one");
        assert_eq!(plural_form(0), "other");
        assert_eq!(LANGUAGE, "en");
    }
}
