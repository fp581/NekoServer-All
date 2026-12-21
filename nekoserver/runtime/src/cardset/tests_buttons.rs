//! The Backup cards page's two buttons, on the engine: "Take these cards back"
//! (a lost catalogue rebuilt from the set's own cards and given their set) and "Check this
//! card" (every copy read again; a damaged one marked, and copied again by the next run).
use super::catalogue::{Catalogue, CopyState};
use super::commit;
use super::format;
use super::inventory;
use super::rebuild;
use super::recheck;
use super::run::RunState;
use super::store::{SourceRow, Store};
use super::testkit::{
    bytes, cands, card, payload, put, records, run, source, volume_id, Scratch, MIB, RESERVE_FLOOR,
    SET,
};
use super::volume::Volume;
use std::fs;
use std::path::Path;

const USABLE: u64 = 4 * MIB;

fn add_source(store: &mut Store, src: &super::source::Source) {
    store
        .add_source(&SourceRow {
            source_id: src.source_id.clone(),
            display_name: src.display_name.clone(),
            kind: "immich-originals".to_string(),
            created_at: "2001-02-03T04:00:00Z".to_string(),
            retired_at: None,
        })
        .unwrap();
}

fn run_on(
    store: &mut Store,
    vol: &Volume,
    card: &Path,
    src: &super::source::Source,
) -> super::run::RunResult {
    store
        .saw_volume(&vol.identity, RESERVE_FLOOR + USABLE, &format::now())
        .unwrap();
    run(vol, store, card, USABLE, &cands(src), &mut commit::no_hook)
}

/// One card of the set with four photos on it and its inventory.
fn one_card(s: &Scratch) -> (super::source::Source, std::path::PathBuf, Volume, Store) {
    let src = source(s, "photos", 1);
    for i in 0..4u8 {
        put(&src, &format!("2001/{i}.jpg"), &bytes(i, 200 * 1024));
    }
    let mut store = Store::in_memory().unwrap();
    store.take_set(SET, "Example set").unwrap();
    add_source(&mut store, &src);
    let (p, v) = card(s, 1);
    assert_eq!(run_on(&mut store, &v, &p, &src).state, RunState::Complete);
    inventory::write(&v, &mut store, &format::now()).unwrap();
    (src, p, v, store)
}

#[test]
fn cards_taken_back_give_the_server_their_set_and_every_file_again() {
    let s = Scratch::new("bt-take");
    let (src, p, v, _lost) = one_card(&s);
    // The SSD was replaced: a new, empty catalogue.
    let mut fresh = Store::in_memory().unwrap();
    assert_eq!(fresh.backup_set().unwrap(), None);
    fresh.take_set(SET, "Example set").unwrap();
    let report = rebuild::rebuild(&mut fresh, &[&v]).unwrap();
    assert_eq!(report.imported.values().sum::<usize>(), 4);
    assert_eq!(fresh.backup_set().unwrap().unwrap().0, SET);
    assert_eq!(fresh.copies_on(&volume_id(1)).unwrap().len(), 4);
    // The next run writes on: nothing is copied again, a new photo is.
    put(&src, "2001/new.jpg", &bytes(9, 1000));
    let r = run_on(&mut fresh, &v, &p, &src);
    assert_eq!(r.state, RunState::Complete);
    assert_eq!(r.committed.len(), 1, "only the new photo: {r:?}");
    // A server that has cards of its own set never takes another set.
    assert!(fresh.take_set(super::testkit::OTHER_SET, "Mine").is_err());
}

#[test]
fn a_check_marks_a_damaged_copy_and_the_next_run_copies_it_again() {
    let s = Scratch::new("bt-check");
    let (src, p, v, mut store) = one_card(&s);
    let all = records(&p);
    // One byte of one copy changes on the card (an SD card that went bad).
    let bad = &all[1];
    let path = p.join(format::ROOT).join(&bad.txn().archive_relative_path);
    let mut b = payload(&p, bad);
    b[10] ^= 0xff;
    fs::write(&path, b).unwrap();
    let mut seen = vec![];
    let checked =
        recheck::check(&mut store, &v, &mut |done, total| seen.push((done, total))).unwrap();
    assert_eq!(checked.fine, 3);
    assert_eq!(
        checked.damaged,
        vec![bad.txn().original_relative_path.clone()]
    );
    assert_eq!(checked.waiting, checked.damaged, "no other card holds it");
    assert_eq!(seen.last(), Some(&(4, 4)));
    let state = |store: &Store, id: &str| {
        store
            .copies_on(&volume_id(1))
            .unwrap()
            .into_iter()
            .find(|c| c.record_id == id)
            .unwrap()
            .state
    };
    assert_eq!(state(&store, &bad.txn().record_id), CopyState::Damaged);
    let card = store.volume(&volume_id(1)).unwrap().unwrap();
    assert_eq!(card.last_recheck_result.as_deref(), Some("damaged"));
    assert_eq!(card.last_recheck_damaged, Some(1));
    // The next run copies that file again, and only that one.
    let r = run_on(&mut store, &v, &p, &src);
    assert_eq!(r.state, RunState::Complete);
    assert_eq!(r.committed.len(), 1, "{r:?}");
    let version = store
        .newest_version(&src.source_id, &bad.txn().original_relative_path)
        .unwrap()
        .unwrap();
    assert!(store
        .copies_of(&version.version_id)
        .unwrap()
        .iter()
        .any(|c| c.state == CopyState::Committed));
    // Checked again: the old copy is still damaged, but the file waits for nothing.
    let again = recheck::check(&mut store, &v, &mut |_, _| {}).unwrap();
    assert_eq!(again.damaged, checked.damaged);
    assert!(again.waiting.is_empty(), "{again:?}");
}

/// One copy on the card made bad, then the card checked: the check finds it damaged.
fn checked_with_damage(p: &Path, v: &Volume, store: &mut Store) {
    let bad = &records(p)[1];
    let path = p.join(format::ROOT).join(&bad.txn().archive_relative_path);
    let mut b = payload(p, bad);
    b[10] ^= 0xff;
    fs::write(&path, b).unwrap();
    let checked = recheck::check(store, v, &mut |_, _| {}).unwrap();
    assert_eq!(checked.damaged.len(), 1);
}

/// The card's entry in the newest snapshot `found` holds.
fn card_entry(found: &inventory::Found, id: &str) -> inventory::VolumeEntry {
    let header = found.valid.iter().find(|h| h.snapshot_id == id).unwrap();
    header.volumes[0].clone()
}

/// After a check that found damage, the card's inventory snapshots are still ones every
/// reader takes (once a check found damage, every later snapshot used to be refused, so a
/// new one was written on every run and none was ever pruned).
#[test]
fn an_inventory_written_after_a_check_found_damage_is_read() {
    let s = Scratch::new("bt-check-inventory");
    let (_src, p, v, mut store) = one_card(&s);
    checked_with_damage(&p, &v, &mut store);
    let first = match inventory::checkpoint(&v, &mut store, &format::now(), 3).unwrap() {
        inventory::Checkpoint::Written(id) => id,
        other => panic!("{other:?}"),
    };
    let found = inventory::read(&v).unwrap();
    assert!(found.invalid.is_empty(), "{:?}", found.invalid);
    let card = card_entry(&found, &first);
    assert_eq!(card.last_recheck_result.as_deref(), Some("damaged"));
    assert_eq!(card.last_recheck_damaged, Some(1));
    // Nothing changed since: the next run writes no new snapshot.
    let again = inventory::checkpoint(&v, &mut store, &format::now(), 3).unwrap();
    assert_eq!(again, inventory::Checkpoint::Unchanged(first));
}

/// A snapshot as releases up to 2.0.0-rc.14 wrote it after a check found damage
/// ("1 damaged" as the result) is read again: damaged, with its count.
#[test]
fn a_snapshot_with_the_old_damage_count_in_words_is_read() {
    let s = Scratch::new("bt-check-old-words");
    let (_src, p, v, mut store) = one_card(&s);
    checked_with_damage(&p, &v, &mut store);
    let id = inventory::write(&v, &mut store, &format::now()).unwrap();
    let header = p
        .join(format::ROOT)
        .join(format::INVENTORY)
        .join(format!("{id}.json"));
    let mut saved: serde_json::Value = serde_json::from_slice(&fs::read(&header).unwrap()).unwrap();
    let card = saved["volumes"][0].as_object_mut().unwrap();
    card.remove("last_recheck_damaged");
    card.insert("last_recheck_result".into(), "1 damaged".into());
    fs::write(&header, format::to_line(&saved)).unwrap();
    let found = inventory::read(&v).unwrap();
    assert!(found.invalid.is_empty(), "{:?}", found.invalid);
    let card = card_entry(&found, &id);
    assert_eq!(card.last_recheck_result.as_deref(), Some("damaged"));
    assert_eq!(card.last_recheck_damaged, Some(1));
    // Anything else in its place is still refused.
    saved["volumes"][0]["last_recheck_result"] = "1 damaged, 2 fine".into();
    fs::write(&header, format::to_line(&saved)).unwrap();
    assert_eq!(inventory::read(&v).unwrap().invalid.len(), 1);
}

/// Photos gone from the server (a dead HDD) are still counted as on the cards: the
/// dashboard must not say "0 files on the cards" while the cards hold every one.
#[test]
fn files_gone_from_the_server_are_still_counted_on_the_cards() {
    use crate::cards::status::count;
    let s = Scratch::new("bt-gone");
    let (src, _p, _v, store) = one_card(&s);
    assert_eq!(count(&store, &cands(&src)).unwrap(), (4, 0));
    fs::remove_dir_all(&src.root).unwrap();
    fs::create_dir_all(&src.root).unwrap();
    assert_eq!(count(&store, &cands(&src)).unwrap(), (4, 0));
    // One of them back, changed: its new version waits, the other three are on the card.
    put(&src, "2001/0.jpg", &bytes(7, 1000));
    assert_eq!(count(&store, &cands(&src)).unwrap(), (3, 1));
}

#[test]
fn a_check_of_a_card_taken_out_marks_nothing() {
    let s = Scratch::new("bt-pulled");
    let (_src, p, v, mut store) = one_card(&s);
    let bad = &records(&p)[0];
    let path = p.join(format::ROOT).join(&bad.txn().archive_relative_path);
    fs::write(&path, b"changed").unwrap();
    // The card's folder goes away under the check.
    fs::rename(&p, s.path.join("elsewhere")).unwrap();
    assert!(recheck::check(&mut store, &v, &mut |_, _| {}).is_err());
    assert!(store
        .copies_on(&volume_id(1))
        .unwrap()
        .iter()
        .all(|c| c.state == CopyState::Committed));
}

#[test]
fn a_copy_that_cannot_be_read_is_damaged_and_the_check_goes_on() {
    let s = Scratch::new("bt-unreadable");
    let (_src, p, v, mut store) = one_card(&s);
    let bad = &records(&p)[3];
    let path = p.join(format::ROOT).join(&bad.txn().archive_relative_path);
    // A payload that can't be read as a file stands for a bad sector.
    fs::remove_file(&path).unwrap();
    fs::create_dir(&path).unwrap();
    let checked = recheck::check(&mut store, &v, &mut |_, _| {}).unwrap();
    assert_eq!(checked.fine, 3);
    assert_eq!(
        checked.damaged,
        vec![bad.txn().original_relative_path.clone()]
    );
}

#[test]
fn a_copy_whose_record_is_gone_is_marked_damaged() {
    let s = Scratch::new("bt-record");
    let (_src, p, v, mut store) = one_card(&s);
    let gone = &records(&p)[2];
    fs::remove_file(
        p.join(format::ROOT)
            .join(format::RECORDS)
            .join(gone.txn().hh())
            .join(gone.txn().record_name()),
    )
    .unwrap();
    let checked = recheck::check(&mut store, &v, &mut |_, _| {}).unwrap();
    assert_eq!(checked.fine, 3);
    assert_eq!(
        checked.damaged,
        vec![gone.txn().original_relative_path.clone()]
    );
}
