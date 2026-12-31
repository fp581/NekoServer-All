//! The keeper's promises about files, tried without restic: key files are random bytes with
//! the names restic would give them. The power can be cut before any single change.
use super::folder::KeyFolder;
use super::keeper::{Condition, Keeper, Settled};
use super::locks::Workshop;
use super::record::{Entry, Kind, Lock, Record};
use super::{Drive, Place};
use crate::common::{self, Error, Result};
use std::cell::Cell;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

thread_local! {
    /// How many more changes there is power for; None: no cut is coming.
    static POWER: Cell<Option<u32>> = const { Cell::new(None) };
}

/// Called before every change to a file of the keys or the record (folder.rs).
pub fn power() -> Result<()> {
    match POWER.get() {
        None => Ok(()),
        Some(0) => Err(Error::new("The power was cut")),
        Some(left) => {
            POWER.set(Some(left - 1));
            Ok(())
        }
    }
}
/// Runs `work` with power for `changes` changes. True when that was enough.
pub fn with_power_for<T>(changes: u32, work: impl FnOnce() -> T) -> bool {
    POWER.set(Some(changes));
    work();
    let left = POWER.replace(None);
    left != Some(0)
}

/// Small random numbers, the same for the same seed, so a failure can be tried again.
pub struct Dice(u64);
impl Dice {
    pub fn new(seed: u64) -> Dice {
        Dice(seed.wrapping_mul(0x9e37_79b9_7f4a_7c15) | 1)
    }
    pub fn below(&mut self, sides: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 % sides as u64) as usize
    }
}

static SERIAL: AtomicU64 = AtomicU64::new(0);

/// A server with a media drive and a USB drive, each with one repository.
struct Home {
    base: PathBuf,
    keeper: Keeper,
}
impl Drop for Home {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.base);
    }
}

const CONFIG: &[u8] = b"the config of a repository";

fn file_of(what: &str) -> (String, Vec<u8>) {
    let bytes = format!("key file of {what}").into_bytes();
    (common::sha(&bytes), bytes)
}
fn lock(kind: Kind, what: &str) -> Lock {
    Lock {
        file: file_of(what).0,
        ..Lock::new(kind, 1, "")
    }
}

impl Home {
    fn new() -> Home {
        let serial = SERIAL.fetch_add(1, Ordering::Relaxed);
        let base =
            crate::testkit::temp_dir().join(format!("neko-keys-{}-{serial}", std::process::id()));
        let drive = |place: Place| Drive {
            place,
            identity: format!("drive-{}", place.word()),
            encrypted: base.join(place.word()),
        };
        let keeper = Keeper {
            home: base.join("etc"),
            logins: base.join("shadow"),
            workshop: Workshop {
                restic: "/nonexistent".into(),
                scratch: base.join("run"),
            },
            drives: vec![drive(Place::Media), drive(Place::Usb)],
        };
        Home { base, keeper }
    }

    /// The media drive's repository as it is in the middle of a change of password: the record
    /// has the new lock and this server's spare copy too; everything else has the old ones.
    fn half_changed(&self) -> (String, Entry, Vec<KeyFolder>) {
        let drive = &self.keeper.drives[0];
        let entry = Entry {
            place: drive.place.word().into(),
            drive: drive.identity.clone(),
            name: "photos".into(),
            config: common::sha(CONFIG),
            locks: vec![
                lock(Kind::Server, "server"),
                lock(Kind::Password, "new"),
                lock(Kind::Sheet, "sheet"),
            ],
            gone: [file_of("old").0].into(),
        };
        let id = drive.repository_id("photos");
        std::fs::create_dir_all(drive.encrypted.join("photos/data")).unwrap();
        let mut places = self.keeper.spares(&id, &entry);
        places.push(self.keeper.repository(&entry).unwrap());
        for place in &places {
            place.put_config(CONFIG).unwrap();
            for what in ["server", "old", "sheet"] {
                put(place, what);
            }
        }
        put(&places[0], "new");
        (id, entry, places)
    }
}
fn put(place: &KeyFolder, what: &str) {
    let (name, bytes) = file_of(what);
    place.put_key(&name, &bytes).unwrap();
}
fn names(what: &[&str]) -> BTreeSet<String> {
    what.iter().map(|what| file_of(what).0).collect()
}
fn whole_names(place: &KeyFolder) -> BTreeSet<String> {
    let names = place.names().unwrap();
    names
        .into_iter()
        .filter(|name| place.key(name).is_some())
        .collect()
}
fn overwrite(path: &Path, with: &[u8]) {
    std::fs::remove_file(path).unwrap();
    std::fs::write(path, with).unwrap();
}

#[test]
fn a_cut_at_any_point_leaves_a_password_and_the_next_run_finishes() {
    let mut changes = 0;
    loop {
        let home = Home::new();
        let (id, entry, places) = home.half_changed();
        let finished = with_power_for(changes, || home.keeper.settle(&id, &entry));
        let repository = places.last().unwrap();
        let there = whole_names(repository);
        assert_eq!(
            there.len(),
            repository.names().unwrap().len(),
            "a damaged key file after {changes} changes"
        );
        assert!(repository.config(&entry.config).is_some());
        let password = [file_of("old").0, file_of("new").0]
            .iter()
            .any(|name| there.contains(name));
        assert!(
            password && there.is_superset(&names(&["server", "sheet"])),
            "after {changes} changes"
        );

        let found = home.keeper.settle(&id, &entry).unwrap();
        assert!(found.whole() && found.unknown == 0);
        for place in &places {
            assert_eq!(
                whole_names(place),
                names(&["server", "new", "sheet"]),
                "{:?}",
                place.root()
            );
        }
        if finished {
            break;
        }
        changes += 1;
    }
    assert!(changes > 5, "only {changes} changes were cut");
}

#[test]
fn every_damaged_or_missing_file_is_repaired_while_one_good_copy_is_left() {
    for seed in 0..60 {
        let home = Home::new();
        let (id, entry, places) = home.half_changed();
        home.keeper.settle(&id, &entry).unwrap();
        let mut dice = Dice::new(seed);
        let mut damaged = 0;
        let mut files: Vec<PathBuf> = names(&["server", "new", "sheet"])
            .iter()
            .map(|n| Path::new("keys").join(n))
            .collect();
        files.push("config".into());
        for file in files {
            let spared = dice.below(places.len());
            for (n, place) in places.iter().enumerate().filter(|(n, _)| *n != spared) {
                let path = place.root().join(&file);
                match dice.below(4) {
                    0 => std::fs::remove_file(path).unwrap(),
                    1 => overwrite(&path, b""),
                    2 => overwrite(&path, format!("other bytes {n}").as_bytes()),
                    _ => continue,
                }
                damaged += 1;
            }
        }
        let found = home.keeper.settle(&id, &entry).unwrap();
        assert_eq!(
            found,
            Settled {
                repaired: damaged,
                ..Settled::default()
            },
            "seed {seed}"
        );
        for place in &places {
            assert_eq!(
                whole_names(place),
                names(&["server", "new", "sheet"]),
                "seed {seed}"
            );
            assert!(place.config(&entry.config).is_some(), "seed {seed}");
        }
        assert_eq!(
            home.keeper.settle(&id, &entry).unwrap(),
            Settled::default(),
            "seed {seed}"
        );
    }
}

/// A lock with no good copy left is said to be lost, never keeps the others out, and no old
/// lock goes while one is lost: the old one may be all the family has.
#[test]
fn a_lost_lock_is_moved_out_of_the_way_and_nothing_else_is_taken_away() {
    let home = Home::new();
    let (id, entry, places) = home.half_changed();
    let lost = file_of("new").0;
    overwrite(&places[0].root().join("keys").join(&lost), b"damaged");
    let repository = places.last().unwrap();
    std::fs::write(repository.root().join("keys").join(&lost), b"damaged too").unwrap();
    let found = home.keeper.settle(&id, &entry).unwrap();
    assert_eq!(found.lost, ["password 1"]);
    assert_eq!(whole_names(repository), names(&["server", "old", "sheet"]));
    assert_eq!(
        repository.names().unwrap().len(),
        3,
        "the damaged one is out of restic's way"
    );
    let aside = home.keeper.drives[0]
        .encrypted
        .join("spare-keys/damaged")
        .join(&id)
        .join(&lost);
    assert_eq!(std::fs::read(aside).unwrap(), b"damaged too");
}

#[test]
fn a_lost_config_is_said_and_takes_nothing_away() {
    let home = Home::new();
    let (id, entry, places) = home.half_changed();
    for place in &places {
        overwrite(&place.root().join("config"), b"damaged");
    }
    let found = home.keeper.settle(&id, &entry).unwrap();
    assert!(found.config_lost && !found.whole());
    assert!(whole_names(places.last().unwrap()).contains(&file_of("old").0));
}

/// Someone copied the old key file back, or another server put a lock of its own there.
#[test]
fn an_old_lock_that_comes_back_goes_again_and_an_unknown_one_is_only_counted() {
    let home = Home::new();
    let (id, entry, places) = home.half_changed();
    home.keeper.settle(&id, &entry).unwrap();
    for place in &places {
        put(place, "old");
    }
    let repository = places.last().unwrap();
    put(repository, "another server's");
    assert_eq!(home.keeper.settle(&id, &entry).unwrap().unknown, 1);
    assert_eq!(
        whole_names(repository),
        names(&["server", "new", "sheet", "another server's"])
    );
    for spare in &places[..places.len() - 1] {
        assert_eq!(whole_names(spare), names(&["server", "new", "sheet"]));
    }
}

/// With its drive away, a repository keeps its old lock everywhere: it still needs it.
#[test]
fn nothing_is_taken_away_while_the_drive_is_not_connected() {
    let mut home = Home::new();
    let (id, entry, places) = home.half_changed();
    let media = home.keeper.drives.remove(0);
    home.keeper.settle(&id, &entry).unwrap();
    assert_eq!(home.keeper.check(&id, &entry), Condition::Away);
    assert_eq!(
        whole_names(&places[0]),
        names(&["server", "old", "new", "sheet"])
    );
    assert_eq!(
        whole_names(places.last().unwrap()),
        names(&["server", "old", "sheet"])
    );
    home.keeper.drives.push(media);
    home.keeper.settle(&id, &entry).unwrap();
    assert_eq!(
        whole_names(places.last().unwrap()),
        names(&["server", "new", "sheet"])
    );
}

/// The drive is connected, and the repository was deleted: its folder is not made again.
#[test]
fn a_repository_that_is_gone_is_said_and_not_made_up() {
    let home = Home::new();
    let (id, entry, _) = home.half_changed();
    let folder = home.keeper.drives[0].encrypted.join("photos");
    std::fs::remove_dir_all(&folder).unwrap();
    assert_eq!(home.keeper.check(&id, &entry), Condition::Missing);
    assert!(!folder.exists());
}

#[test]
fn a_changed_login_is_noticed_and_an_unchanged_one_is_not() {
    let home = Home::new();
    std::fs::create_dir_all(&home.base).unwrap();
    std::fs::write(
        &home.keeper.logins,
        "lidor:first:1::::::\namy:hers:1::::::\n",
    )
    .unwrap();
    let changed = || {
        let record = Record::load(&home.keeper.record_file()).unwrap();
        home.keeper.changed_logins(&record).unwrap()
    };
    assert!(changed().is_empty());
    home.keeper.watch_login("lidor", true).unwrap();
    home.keeper.watch_login("amy", true).unwrap();
    assert!(changed().is_empty());
    std::fs::write(
        &home.keeper.logins,
        "lidor:second:2::::::\namy:hers:1::::::\n",
    )
    .unwrap();
    assert_eq!(changed(), ["lidor".to_string()].into());
    home.keeper.watch_login("lidor", false).unwrap();
    assert!(changed().is_empty());
    assert!(home.keeper.watch_login("nobody-here", true).is_err());
}
