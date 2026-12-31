//! Which password and which sheet opens which repository, by key file name, date and person:
//! `/etc/nekoserver-keys/record.json`. It holds no password, no key and nothing that opens a
//! backup.
//!
//! The record decides. A lock in it is put back wherever its file is damaged or missing, and a
//! lock among `gone` is taken away wherever it turns up. So a change of the locks is one write
//! of this file: before it nothing has changed, and after it any run can finish the work.
use super::folder::before_a_change;
use crate::common::{self, Error, Result};
use crate::nest::local_now;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

const FORMAT: &str = "neko-backup-keys-v1";
const MOST_BYTES: usize = 4_000_000;

/// Whose or what a lock is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// The random key this server opens its backups with at night.
    Server,
    /// A person's login password, or the password they chose for the backups.
    Password,
    /// A printed recovery sheet.
    Sheet,
}

impl Kind {
    pub const ALL: [Kind; 3] = [Kind::Server, Kind::Password, Kind::Sheet];

    pub fn word(self) -> &'static str {
        match self {
            Kind::Server => "server",
            Kind::Password => "password",
            Kind::Sheet => "sheet",
        }
    }
    pub fn from_word(word: &str) -> Option<Kind> {
        Kind::ALL.into_iter().find(|kind| kind.word() == word)
    }
}

/// How hard a lock's password is to try: scrypt's settings, as its key file says them.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Stretching {
    pub n: u64,
    pub r: u64,
    pub p: u64,
}

impl Stretching {
    /// The least work one try at a password should cost: OWASP's scrypt setting for the
    /// memory restic uses (N=32768, r=8, p=3).
    const ENOUGH: u64 = 32_768 * 8 * 3;

    pub fn of_key_file(bytes: &[u8]) -> Stretching {
        let file: Value = serde_json::from_slice(bytes).unwrap_or_default();
        let number = |key: &str| file[key].as_u64().unwrap_or(0);
        Stretching {
            n: number("N"),
            r: number("r"),
            p: number("p"),
        }
    }
    pub fn work(self) -> u64 {
        self.n.saturating_mul(self.r).saturating_mul(self.p)
    }
    pub fn enough(self) -> bool {
        self.work() >= Self::ENOUGH
    }
}

/// One lock of one repository.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lock {
    /// Its key file's name in `keys/`.
    pub file: String,
    pub kind: Kind,
    /// "password 2", "recovery sheet 1".
    pub number: u64,
    /// Whose password it is; empty for a sheet, the server, or when nobody knows.
    pub person: String,
    pub added: String,
    /// The day it last opened the repository, seen by NekoServer.
    pub proven: String,
    pub stretching: Stretching,
}

impl Lock {
    /// A lock added today. Its key file is filled in when that is made.
    pub fn new(kind: Kind, number: u64, person: &str) -> Lock {
        Lock {
            file: String::new(),
            kind,
            number,
            person: person.into(),
            added: today(),
            proven: today(),
            stretching: Stretching::default(),
        }
    }
    /// What the drive shows about a lock, to anyone who holds it: never a person's name.
    pub fn label(&self) -> String {
        format!("{} {}", self.kind.word(), self.number)
    }
    /// The kind and number in a key file NekoServer made, here or on another server.
    pub fn read_label(label: &str) -> Option<(Kind, u64)> {
        let (kind, number) = label.split_once(' ')?;
        Some((Kind::from_word(kind)?, number.parse().ok()?))
    }
    /// A password or a sheet: what opens the backups when this server is gone.
    pub fn is_for_people(&self) -> bool {
        self.kind != Kind::Server
    }
    fn to_json(&self) -> Value {
        json!({"file": self.file, "kind": self.kind.word(), "number": self.number, "person": self.person,
            "added": self.added, "proven": self.proven,
            "scrypt": [self.stretching.n, self.stretching.r, self.stretching.p]})
    }
    fn from_json(v: &Value) -> Option<Lock> {
        let number = |n: usize| v["scrypt"][n].as_u64().unwrap_or(0);
        Some(Lock {
            file: text(v, "file")?,
            kind: Kind::from_word(v["kind"].as_str()?)?,
            number: v["number"].as_u64()?,
            person: text(v, "person")?,
            added: text(v, "added")?,
            proven: text(v, "proven")?,
            stretching: Stretching {
                n: number(0),
                r: number(1),
                p: number(2),
            },
        })
    }
}

/// One repository.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    /// Which drive it is on ("media", "usb"), and that drive's identity.
    pub place: String,
    pub drive: String,
    /// Its folder there ("photos").
    pub name: String,
    /// The checksum of its `config`.
    pub config: String,
    pub locks: Vec<Lock>,
    /// The key files that were taken away for good. Kept here for as long as the repository
    /// is, so that a copy of one that comes back on a drive never opens it again.
    pub gone: BTreeSet<String>,
}

impl Entry {
    pub fn lock(&self, file: &str) -> Option<&Lock> {
        self.locks.iter().find(|lock| lock.file == file)
    }
    /// This server's own lock: the newest one, when another server has one here too.
    pub fn server_lock(&self) -> Option<&Lock> {
        self.locks.iter().rfind(|lock| lock.kind == Kind::Server)
    }
    /// Takes away the locks that `which` names, in the record.
    pub fn retire(&mut self, which: impl Fn(&Lock) -> bool) {
        let (leaving, staying): (Vec<Lock>, Vec<Lock>) = self.locks.drain(..).partition(which);
        self.locks = staying;
        self.gone.extend(leaving.into_iter().map(|lock| lock.file));
    }
    fn to_json(&self) -> Value {
        json!({"place": self.place, "drive": self.drive, "name": self.name, "config": self.config,
            "locks": self.locks.iter().map(Lock::to_json).collect::<Vec<_>>(), "gone": self.gone})
    }
    fn from_json(v: &Value) -> Option<Entry> {
        let locks = v["locks"].as_array()?.iter().map(Lock::from_json);
        let gone = v["gone"].as_array()?.iter().map(|file| file.as_str());
        Some(Entry {
            place: text(v, "place")?,
            drive: text(v, "drive")?,
            name: text(v, "name")?,
            config: text(v, "config")?,
            locks: locks.collect::<Option<_>>()?,
            gone: gone
                .map(|file| file.map(String::from))
                .collect::<Option<_>>()?,
        })
    }
}

/// The day, as the record keeps it ("2026-12-31").
pub fn today() -> String {
    local_now().0
}

fn text(v: &Value, key: &str) -> Option<String> {
    v[key].as_str().map(String::from)
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Record {
    pub repositories: BTreeMap<String, Entry>,
    /// Each person whose login password is a lock, with the fingerprint of it (login_watch.rs).
    pub logins: BTreeMap<String, String>,
}

impl Record {
    /// The record as saved; an empty one when there is none yet. A damaged one is an error and
    /// never an empty one: the locks it named would be forgotten.
    pub fn load(path: &Path) -> Result<Record> {
        if !path.exists() {
            return Ok(Record::default());
        }
        let saved = common::json_from(path, MOST_BYTES).ok();
        saved.and_then(|v| Record::from_json(&v)).ok_or_else(|| {
            Error::new("NekoServer's record of what opens your encrypted backups is damaged. The backups themselves are not affected")
        })
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        before_a_change()?;
        if let Some(home) = path.parent() {
            common::directory(home, 0o700)?;
        }
        common::atomic_json(path, &self.to_json())
    }
    /// The number the next lock of `kind` gets: one more than the highest in use.
    pub fn next_number(&self, kind: Kind) -> u64 {
        let locks = self.repositories.values().flat_map(|entry| &entry.locks);
        let highest = locks
            .filter(|lock| lock.kind == kind)
            .map(|lock| lock.number)
            .max();
        highest.unwrap_or(0) + 1
    }
    fn to_json(&self) -> Value {
        let entries = self
            .repositories
            .iter()
            .map(|(id, entry)| (id.clone(), entry.to_json()));
        json!({"format": FORMAT, "repositories": entries.collect::<Map<_, _>>(), "logins": self.logins})
    }
    fn from_json(v: &Value) -> Option<Record> {
        if v["format"] != FORMAT {
            return None;
        }
        let entry = |(id, saved): (&String, &Value)| Some((id.clone(), Entry::from_json(saved)?));
        let login =
            |(who, print): (&String, &Value)| Some((who.clone(), print.as_str()?.to_string()));
        Some(Record {
            repositories: v["repositories"]
                .as_object()?
                .iter()
                .map(entry)
                .collect::<Option<_>>()?,
            logins: v["logins"]
                .as_object()?
                .iter()
                .map(login)
                .collect::<Option<_>>()?,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn lock(kind: Kind, number: u64, person: &str) -> Lock {
        Lock {
            file: common::sha(format!("{kind:?} {number} {person}").as_bytes()),
            kind,
            number,
            person: person.into(),
            added: "2026-12-31".into(),
            proven: "2026-12-31".into(),
            stretching: Stretching {
                n: 32_768,
                r: 8,
                p: 4,
            },
        }
    }
    fn record() -> Record {
        let entry = Entry {
            place: "usb".into(),
            drive: "12AB-34CD".into(),
            name: "files".into(),
            config: common::sha(b"config"),
            locks: vec![
                lock(Kind::Server, 1, ""),
                lock(Kind::Password, 2, "lidor"),
                lock(Kind::Sheet, 1, ""),
            ],
            gone: [common::sha(b"old")].into(),
        };
        Record {
            repositories: [("usb-files-0123".to_string(), entry)].into(),
            logins: [("lidor".to_string(), "ab".repeat(32))].into(),
        }
    }

    #[test]
    fn the_record_comes_back_as_it_was_saved() {
        let record = record();
        assert_eq!(Record::from_json(&record.to_json()), Some(record));
    }

    #[test]
    fn a_damaged_record_is_never_read_as_an_empty_one() {
        let folder = crate::testkit::temp_dir().join(format!("neko-record-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let path = folder.join("record.json");
        assert_eq!(Record::load(&path).unwrap(), Record::default());
        let mut without_a_file_name = record().to_json();
        without_a_file_name["repositories"]["usb-files-0123"]["locks"][0]["file"] = Value::Null;
        for damaged in ["", "{}", "{\"format\":", &without_a_file_name.to_string()] {
            std::fs::write(&path, damaged).unwrap();
            assert!(Record::load(&path).is_err(), "{damaged}");
        }
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn a_retired_lock_is_remembered_as_gone() {
        let mut record = record();
        let entry = record.repositories.get_mut("usb-files-0123").unwrap();
        let sheet = entry.locks[2].file.clone();
        entry.retire(|lock| lock.kind == Kind::Sheet);
        assert_eq!(entry.locks.len(), 2);
        assert!(entry.gone.contains(&sheet) && entry.gone.len() == 2);
        assert_eq!(record.next_number(Kind::Password), 3);
    }

    #[test]
    fn a_label_says_no_name_and_is_read_back() {
        let lock = lock(Kind::Password, 12, "lidor");
        assert_eq!(lock.label(), "password 12");
        assert_eq!(Lock::read_label("password 12"), Some((Kind::Password, 12)));
        for other in ["root", "password", "password x", "key 1", ""] {
            assert_eq!(Lock::read_label(other), None, "{other}");
        }
    }

    #[test]
    fn a_weakly_stretched_lock_is_told_from_a_good_one() {
        let of = |n: u64, p: u64| {
            Stretching::of_key_file(format!(r#"{{"N":{n},"r":8,"p":{p}}}"#).as_bytes())
        };
        assert!(of(32_768, 3).enough() && of(32_768, 9).enough());
        assert!(!of(32_768, 2).enough() && !of(16_384, 5).enough());
        assert!(!Stretching::of_key_file(b"not a key file").enough());
    }
}
