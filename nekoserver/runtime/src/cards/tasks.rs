//! The Backup cards page's two longer tasks, run by the card job's own service so
//! that they hold the backups' lock and go on when the page is closed:
//!
//! - "Use these cards again": the server's own set has no card (the app SSD was replaced,
//!   or NekoServer set up again) and cards of an older set are plugged in. The catalogue
//!   is rebuilt from them (cardset::rebuild) and takes their set; the run then writes on.
//!   A card is never used again without the person's click.
//! - "Check this card": every copy on a card of the set read again (cardset::recheck). A
//!   damaged copy is marked, and the next run copies that file again.
//!
//! The page writes the request (`cards/request.json`) and starts the service; the job does
//! the task and keeps `cards/task.json` up to date, which the page shows while it runs.
use super::drives::{self, Drive};
use super::status::{self, Place, Seen};
use crate::backup;
use crate::cardset::error::{CardError, Kind};
use crate::cardset::format::Identity;
use crate::cardset::lock::SetLock;
use crate::cardset::store::Store;
use crate::cardset::volume::{Expect, Volume};
use crate::cardset::{rebuild, recheck};
use crate::common::{self, Result};
use crate::words::{counted, filled, listed, listed_first, sentences, Forms, How, Technical};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

pub const TAKE_BACK: &str = "take_back";
pub const CHECK: &str = "check";

fn request_path(place: &Place) -> PathBuf {
    place.folder.join("request.json")
}
fn task_path(place: &Place) -> PathBuf {
    place.folder.join("task.json")
}

/// The card job's service is running (the nightly run, Write to the card now, or a task).
/// The service is a oneshot: while it runs, systemd says "activating", not "active".
pub fn service_running() -> bool {
    let (_, state) = common::probe(
        &[
            "systemctl",
            "show",
            "-p",
            "ActiveState",
            "--value",
            super::fact("service"),
        ],
        10,
    );
    running_state(&state)
}

/// Whether systemd's ActiveState of the card service means it runs (or is about to).
fn running_state(state: &str) -> bool {
    !matches!(state.trim(), "inactive" | "failed" | "")
}

/// A card of an older set, plugged in: what taking it back attaches.
#[derive(Debug, Clone)]
pub struct Older {
    pub mount: PathBuf,
    pub identity: Identity,
    pub expect: Expect,
}

/// Why the older cards plugged in now are not the ones the page showed when "Use these
/// cards again" was pressed: the set (`set`) and the card numbers (`numbers`) it sends. A
/// card of the same set put in meanwhile, or another set, is never taken in unseen. None
/// when they are the same.
pub fn not_as_shown(olders: &[Older], request: &Value) -> Option<&'static str> {
    let mut numbers: Vec<u64> = olders.iter().map(|o| o.identity.sequence_number).collect();
    numbers.sort_unstable();
    let mut shown: Vec<u64> = request["numbers"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_u64)
        .collect();
    shown.sort_unstable();
    let set = olders.first().map(|o| o.identity.backup_set_id.as_str());
    (set.is_none() || request["set"].as_str() != set || shown != numbers).then_some(
        "The cards plugged in now are not the ones this page showed. Press Refresh card list, then press Use these cards again.",
    )
}

/// The server's own set has a card (or its catalogue can't be read: then nothing is taken).
fn own_set_has_cards(place: &Place) -> bool {
    match place.existing() {
        Ok(None) => false,
        Ok(Some(store)) => store.volumes().map(|v| !v.is_empty()).unwrap_or(true),
        Err(_) => true,
    }
}

/// The cards of another set among `drives` that the server could take back: only while
/// its own set has no card. Each is removable, mounted on its own folder, not one of
/// NekoServer's drives, and its NekoBackup names the filesystem it is on.
pub fn older_cards(place: &Place, drives: &[Drive], cfg: &Value) -> Vec<Older> {
    if own_set_has_cards(place) {
        return vec![];
    }
    let mut found = vec![];
    for d in drives {
        let Some(mount) = &d.mount else { continue };
        if drives::refused(d, cfg).is_some()
            || drives::mounted_device(mount).as_deref() != Some(&d.device)
        {
            continue;
        }
        let Ok(Some(identity)) = drives::identity_at(mount) else {
            continue;
        };
        if identity.filesystem_uuid != d.uuid {
            continue;
        }
        let set = &identity.backup_set_id;
        if let Ok(expect) = drives::expect(mount, set, &identity.volume_id, &d.uuid) {
            found.push(Older {
                mount: mount.clone(),
                identity,
                expect,
            });
        }
    }
    found.sort_by_key(|o| o.identity.sequence_number);
    found
}

/// When the set of `identity` was made, in seconds since 1970 (for the page).
pub fn made_at(identity: &Identity) -> Option<i64> {
    chrono::NaiveDateTime::parse_from_str(&identity.created_at, "%Y-%m-%dT%H:%M:%SZ")
        .ok()
        .map(|t| t.and_utc().timestamp())
}

/// What a take-back says of the copies it found damaged.
fn damaged_words(n: u64) -> String {
    counted(
        n,
        &Forms::new(
            "{count} file on the cards is damaged. The next copy writes it onto a card again.",
            "{count} files on the cards are damaged. The next copy writes them onto a card again.",
        ),
        &[],
    )
}

/// What a take-back says of the cards in use again and the files on them.
fn in_use_again(numbers: &[u64], files: usize) -> String {
    let forms = if numbers.len() == 1 {
        Forms::new(
            "Card {cards} is in use again, and your server knows the {count} file on it. The next copy is tonight, or you can write to the card now on the Backup cards page.",
            "Card {cards} is in use again, and your server knows the {count} files on it. The next copy is tonight, or you can write to the card now on the Backup cards page.",
        )
    } else {
        Forms::new(
            "Cards {cards} are in use again, and your server knows the {count} file on them. The next copy is tonight, or you can write to a card now on the Backup cards page.",
            "Cards {cards} are in use again, and your server knows the {count} files on them. The next copy is tonight, or you can write to a card now on the Backup cards page.",
        )
    };
    counted(files, &forms, &[("cards", &listed(numbers, How::And))])
}

/// The task as the page shows it: what runs or ran last, how far it got and how it ended.
struct Task<'a> {
    place: &'a Place,
    kind: &'static str,
    card: Option<u64>,
}

impl Task<'_> {
    fn save(&self, running: bool, done: u64, total: u64, ok: bool, message: &str) {
        let v = json!({"kind": self.kind, "card": self.card, "running": running,
            "done": done, "total": total, "ok": ok, "message": message});
        // The page's view only: the task itself never depends on it.
        let _ = common::atomic_json(&task_path(self.place), &v);
    }
    fn progress(&self, done: u64, total: u64, message: &str) {
        self.save(true, done, total, true, message);
    }
    fn end(&self, result: std::result::Result<String, String>) -> Result<()> {
        match result {
            Ok(words) => {
                println!("{words}");
                self.save(false, 0, 0, true, &words);
                Ok(())
            }
            Err(words) => {
                self.save(false, 0, 0, false, &words);
                Err(common::Error::new(&words))
            }
        }
    }
}

/// What the page shows of the last task: None before any; "running" only while the
/// service runs (a task that died says so).
pub fn shown(place: &Place) -> Value {
    let mut v = common::json(&task_path(place), 100_000);
    if !v["kind"].is_string() {
        return Value::Null;
    }
    if v["running"] == true && !service_running() {
        v["running"] = json!(false);
        v["ok"] = json!(false);
        v["message"] = json!("This stopped half way, perhaps because your server restarted. The files already on the cards are not affected. Press the button again.");
    }
    v
}

/// The page's request: written for the card job, which is started now.
pub fn start(place: &Place, request: Value, started: &str) -> Result<Value> {
    if service_running() {
        return Ok(refuse(
            "Your server is writing to the backup cards or checking them right now. Wait until it is done, then press the button again. The Backups page shows when it ends.",
        ));
    }
    common::directory(&place.folder, 0o700)?;
    common::atomic_json(&request_path(place), &request)?;
    // The page shows the task at once, before the job has read the request.
    let task = Task {
        place,
        kind: if request["kind"] == CHECK {
            CHECK
        } else {
            TAKE_BACK
        },
        card: request["number"].as_u64(),
    };
    task.progress(0, 0, started);
    match common::probe(
        &["systemctl", "start", "--no-block", super::fact("service")],
        30,
    ) {
        (0, _) => Ok(json!({"ok": true, "message": started})),
        _ => {
            let _ = std::fs::remove_file(request_path(place));
            task.save(false, 0, 0, false, "This couldn't start.");
            Ok(refuse("This couldn't start. A backup or an update may be running. The Backups page shows which one."))
        }
    }
}

fn refuse(message: &str) -> Value {
    json!({"ok": false, "error": "E42", "message": message})
}

/// The job's part: the page's request, done before the nightly run. Ok(true) when the job
/// has nothing more to do (a check, or a task that failed); Ok(false) when the run goes
/// on (no request, or cards in use again).
pub fn from_page(
    place: &Place,
    cfg: &Value,
    cfgpath: &Path,
    data: &Path,
    media: &Path,
) -> Result<bool> {
    let path = request_path(place);
    if !path.exists() {
        return Ok(false);
    }
    let request = common::json(&path, 10_000);
    std::fs::remove_file(&path).map_err(|e| common::at(e, &path))?;
    let lock = backup::coordinate(cfgpath, data, media);
    match request["kind"].as_str() {
        Some(TAKE_BACK) => {
            let task = Task {
                place,
                kind: TAKE_BACK,
                card: None,
            };
            let words = lock
                .map_err(|e| e.to_string())
                .and_then(|_lock| take_back(place, cfg, &request, &task));
            let ok = words.is_ok();
            task.end(words)?;
            Ok(!ok)
        }
        Some(CHECK) => {
            let number = request["number"].as_u64().unwrap_or(0);
            let task = Task {
                place,
                kind: CHECK,
                card: Some(number),
            };
            let words = lock
                .map_err(|e| e.to_string())
                .and_then(|_lock| check(place, cfg, data, number, &task));
            task.end(words)?;
            Ok(true)
        }
        _ => Ok(false),
    }
}

/// Why a card could not be read to the end, in words for the person.
fn read_failed(n: u64, e: &CardError) -> String {
    let gone = matches!(e.kind, Kind::NotMounted | Kind::MountChanged)
        || matches!(e.errno, Some(libc::EIO | libc::ENODEV | libc::ENXIO));
    let sentence = if gone {
        "Card {n} was unplugged or stopped responding while your server was reading it. Nothing on it was changed. Plug it in again, then press the button again."
    } else {
        "Your server couldn't read all of card {n}. Nothing on it was changed. Check the card on another computer (with fsck for ext4, chkdsk for exFAT), then try again. The error: {error}."
    };
    filled(sentence, &[("n", &n), ("error", &Technical(&e.what))])
}

/// Take the older set's cards plugged in back: the catalogue rebuilt from them, in place
/// of the empty one, and given their set.
fn take_back(
    place: &Place,
    cfg: &Value,
    request: &Value,
    task: &Task,
) -> std::result::Result<String, String> {
    let plugged = drives::plugged_in().map_err(|e| e.to_string())?;
    if own_set_has_cards(place) {
        return Err("Your server already has backup cards of its own, so it can't use other cards together with them.".into());
    }
    let olders = older_cards(place, &plugged, cfg);
    let Some(first) = olders.first() else {
        return Err("No earlier backup card is plugged in, or your server can't open it. Plug the cards in, then press Use these cards again.".into());
    };
    let set_id = first.identity.backup_set_id.clone();
    if olders.iter().any(|o| o.identity.backup_set_id != set_id) {
        return Err("Two different groups of backup cards are plugged in. Leave in only the cards of one group, then press Use these cards again.".into());
    }
    // Checked again here: cards may have been put in or taken out since the page asked.
    if let Some(why) = not_as_shown(&olders, request) {
        return Err(why.into());
    }
    let numbers: Vec<u64> = olders.iter().map(|o| o.identity.sequence_number).collect();
    let _set =
        SetLock::take(&place.folder, &set_id).map_err(|e| super::card_error(e).to_string())?;
    let mut vols = vec![];
    for o in &olders {
        let n = o.identity.sequence_number;
        vols.push(Volume::attach(&o.mount, &o.expect).map_err(|e| read_failed(n, &e))?);
    }
    task.progress(
        0,
        olders.len() as u64,
        "Reading the cards so that your server can use them again…",
    );
    // Rebuilt apart, and put in place only once every card was read: a card taken out
    // half-way leaves the server as it was.
    let mut store = Store::in_memory().map_err(|e| super::card_error(e).to_string())?;
    store
        .take_set(&set_id, &first.identity.set_display_name)
        .map_err(|e| super::card_error(e).to_string())?;
    let refs: Vec<&Volume> = vols.iter().collect();
    let report = rebuild::rebuild(&mut store, &refs).map_err(|e| read_failed(numbers[0], &e))?;
    for v in &vols {
        v.confirm()
            .map_err(|e| read_failed(v.identity.sequence_number, &e))?;
    }
    put_in_place(place, &store).map_err(|e| e.to_string())?;
    let store = place.open().map_err(|e| e.to_string())?;
    let _ = status::save(
        place,
        &store,
        &Seen {
            plugged: numbers.clone(),
            ..Seen::default()
        },
    );
    let files: usize = report.imported.values().sum();
    let mut words = vec![in_use_again(&numbers, files)];
    if !report.damaged.is_empty() {
        words.push(damaged_words(report.damaged.len() as u64));
    }
    if !report.unobserved_volumes.is_empty() {
        words.push("Some of your other backup cards are not plugged in. Plug each one in once, so that your server counts its files again.".to_string());
    }
    Ok(sentences(words))
}

/// The rebuilt catalogue in place of the empty one (and its journal files). Under the lock
/// of the catalogue's own set, which a card set up on the page holds while it is enrolled
/// (made now when the catalogue has none, so the page waits for the same lock), the
/// catalogue is looked at again just before it is replaced: the cards took long to read,
/// and one enrolled meanwhile must never be forgotten.
fn put_in_place(place: &Place, store: &Store) -> Result<()> {
    let (own, _) = place
        .open()?
        .start_set(super::fact("set_name"))
        .map_err(super::card_error)?;
    let _own = SetLock::take(&place.folder, &own).map_err(super::card_error)?;
    if own_set_has_cards(place) {
        return Err(common::Error::new(
            "A new backup card was set up on the page while these cards were read, so your server doesn't use these cards. Nothing on them was changed",
        ));
    }
    let target = place.catalogue();
    let fresh = place.folder.join("catalogue-taken-back.tmp");
    let _ = std::fs::remove_file(&fresh);
    store.export(&fresh).map_err(super::card_error)?;
    for end in ["-wal", "-shm", "-journal"] {
        let mut old = target.clone().into_os_string();
        old.push(end);
        let _ = std::fs::remove_file(PathBuf::from(old));
    }
    std::fs::rename(&fresh, &target).map_err(|e| common::at(e, &target))?;
    Ok(())
}

/// Check card `number` of the set, plugged in: every copy read again.
fn check(
    place: &Place,
    cfg: &Value,
    data: &Path,
    number: u64,
    task: &Task,
) -> std::result::Result<String, String> {
    let not_in = || {
        filled(
            "Card {number} is not plugged in, or your server can't open it. Plug it in, then press Check this card again.",
            &[("number", &number)],
        )
    };
    let Some(mut store) = place.existing().map_err(|e| e.to_string())? else {
        return Err(not_in());
    };
    let Some((set_id, _)) = store
        .backup_set()
        .map_err(|e| super::card_error(e).to_string())?
    else {
        return Err(not_in());
    };
    let plugged = drives::plugged_in().map_err(|e| e.to_string())?;
    let cards = drives::cards_of_set(&store, &set_id, &plugged, cfg);
    let Some(card) = cards.iter().find(|c| c.row.sequence_number == number) else {
        return Err(not_in());
    };
    let _set =
        SetLock::take(&place.folder, &set_id).map_err(|e| super::card_error(e).to_string())?;
    let vol = Volume::attach(&card.mount, &card.expect).map_err(|e| read_failed(number, &e))?;
    let mut last = 0u64;
    let checked = recheck::check(&mut store, &vol, &mut |done, total| {
        // About once a second's worth of files: the page polls every two seconds.
        if done == 0 || done == total || done >= last + 20 {
            last = done;
            task.progress(
                done,
                total,
                &filled("Checking card {number}…", &[("number", &number)]),
            );
        }
    })
    .map_err(|e| read_failed(number, &e))?;
    // The dashboard's counts at once: a damaged file now waits for a card.
    let counts = super::wanted(cfg, data)
        .and_then(|w| super::sources(&mut store, &w))
        .and_then(|s| super::candidates(&s))
        .and_then(|(cands, _)| status::count(&store, &cands))
        .ok();
    let _ = status::save(
        place,
        &store,
        &Seen {
            plugged: cards.iter().map(|c| c.row.sequence_number).collect(),
            counts,
            ..Seen::default()
        },
    );
    Ok(checked_said(number, &checked))
}

/// What a check of card `number` found, in words.
fn checked_said(number: u64, checked: &recheck::Checked) -> String {
    let card: &crate::words::Named = &[("card", &number)];
    if checked.damaged.is_empty() && checked.fine == 0 {
        return filled("Card {card} was checked. There is no copy on it yet.", card);
    }
    if checked.damaged.is_empty() {
        let forms = Forms::new(
            "Card {card} was checked. The {count} copy on it passed the file check.",
            "Card {card} was checked. All {count} copies on it passed the file check.",
        );
        return counted(checked.fine, &forms, card);
    }
    let found = filled(
        "Card {card} was checked. Passed: {fine}. Damaged: {damaged} ({files}).",
        &[
            ("card", &number),
            ("fine", &checked.fine),
            ("damaged", &checked.damaged.len()),
            ("files", &listed_first(&checked.damaged, 3)),
        ],
    );
    let next = if checked.waiting.is_empty() {
        "Each damaged file already has a good copy on the cards.".to_string()
    } else {
        counted(
            checked.waiting.len(),
            &Forms::new(
                "The next copy writes that file again, onto the card that is plugged in then. That is tonight, or now if you write to the card from the Backup cards page. Keep this card: its other copies passed.",
                "The next copy writes those {count} files again, onto the card that is plugged in then. That is tonight, or now if you write to the card from the Backup cards page. Keep this card: its other copies passed.",
            ),
            &[],
        )
    };
    filled("{found} {next}", &[("found", &found), ("next", &next)])
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A card with one copy, all fine, is said with "is" (it said "All 1 copy are fine").
    #[test]
    fn a_check_of_one_fine_copy_is_said_in_good_english() {
        let fine = |n: u64| recheck::Checked {
            fine: n,
            ..Default::default()
        };
        assert_eq!(
            checked_said(2, &fine(1)),
            "Card 2 was checked. The 1 copy on it passed the file check."
        );
        assert_eq!(
            checked_said(2, &fine(3)),
            "Card 2 was checked. All 3 copies on it passed the file check."
        );
    }

    #[test]
    fn a_oneshot_that_is_activating_is_running() {
        for s in ["activating\n", "active", "deactivating", "reloading"] {
            assert!(running_state(s), "{s}");
        }
        for s in ["inactive\n", "failed", ""] {
            assert!(!running_state(s), "{s}");
        }
    }

    #[test]
    fn cards_are_named_in_plain_words() {
        assert!(in_use_again(&[2], 1)
            .starts_with("Card 2 is in use again, and your server knows the 1 file on it."));
        assert!(in_use_again(&[1, 2], 5).starts_with(
            "Cards 1 and 2 are in use again, and your server knows the 5 files on them."
        ));
        assert!(in_use_again(&[1, 2, 3], 0).starts_with("Cards 1, 2 and 3 are in use again,"));
    }

    #[test]
    fn damaged_copies_found_by_a_take_back_are_said_in_plain_words() {
        // One copy takes the singular ("1 copy ... matches its checksum"), not the plural.
        assert_eq!(
            damaged_words(1),
            "1 file on the cards is damaged. The next copy writes it onto a card again."
        );
        assert_eq!(
            damaged_words(3),
            "3 files on the cards are damaged. The next copy writes them onto a card again."
        );
    }

    #[test]
    fn a_card_taken_out_is_said_so_and_nothing_is_changed() {
        let e = CardError::new(Kind::MountChanged, "The card's folder is gone");
        let w = read_failed(2, &e);
        assert!(w.starts_with("Card 2 was unplugged"), "{w}");
        assert!(w.contains("Nothing on it was changed"), "{w}");
        let io = CardError {
            errno: Some(libc::EIO),
            ..CardError::new(Kind::Io, "read")
        };
        assert!(read_failed(1, &io).contains("unplugged"));
    }

    /// A card set up on the page while the older cards were read: the catalogue that
    /// knows it is never replaced by the rebuilt one.
    #[test]
    fn a_card_enrolled_meanwhile_keeps_the_catalogue() {
        let s = crate::cardset::testkit::Scratch::new("tasks-enrolled-meanwhile");
        let place = Place {
            folder: s.dir("cards"),
        };
        let rebuilt = Store::in_memory().unwrap();
        let (card, _) = crate::cardset::testkit::card(&s, 1);
        let identity = drives::identity_at(&card).unwrap().unwrap();
        let mut own = place.open().unwrap();
        own.start_set("Our set").unwrap();
        own.saw_volume(&identity, 1 << 30, "2026-12-20T10:00:00Z")
            .unwrap();
        drop(own);
        let refused = put_in_place(&place, &rebuilt).unwrap_err().to_string();
        assert!(refused.contains("while these cards were read"), "{refused}");
        assert_eq!(place.open().unwrap().volumes().unwrap().len(), 1);
        // With no card of its own, the rebuilt catalogue takes its place.
        let empty = Place {
            folder: s.dir("empty"),
        };
        empty.open().unwrap();
        put_in_place(&empty, &rebuilt).unwrap();
    }

    /// Only the set and the cards the page showed are used again.
    #[test]
    fn only_the_cards_the_page_showed_are_taken_back() {
        let s = crate::cardset::testkit::Scratch::new("tasks-as-shown");
        let older = |seq| {
            let (card, _) = crate::cardset::testkit::card(&s, seq);
            Older {
                identity: drives::identity_at(&card).unwrap().unwrap(),
                expect: crate::cardset::testkit::expect(&card, seq),
                mount: card,
            }
        };
        let olders = [older(1), older(2)];
        let set = crate::cardset::testkit::SET;
        assert_eq!(
            not_as_shown(&olders, &json!({"set": set, "numbers": [2, 1]})),
            None
        );
        for request in [
            json!({}),
            json!({"set": set, "numbers": [1]}),
            json!({"set": set, "numbers": [1, 2, 3]}),
            json!({"set": crate::cardset::testkit::OTHER_SET, "numbers": [1, 2]}),
        ] {
            assert!(not_as_shown(&olders, &request).is_some(), "{request}");
        }
        assert!(not_as_shown(&[], &json!({"set": set, "numbers": []})).is_some());
    }

    #[test]
    fn the_day_a_set_was_made_is_read_from_its_identity() {
        let s = crate::cardset::testkit::Scratch::new("tasks-made");
        let (card, _) = crate::cardset::testkit::card(&s, 1);
        let id = drives::identity_at(&card).unwrap().unwrap();
        let t = made_at(&id).unwrap();
        assert!((t - chrono::Utc::now().timestamp()).abs() < 600, "{t}");
    }
}
