//! Making a repository with its first lock, and opening one that this server has no key for:
//! after a new system drive, or on a drive that another server made.
use super::folder::{before_a_change, KeyFolder};
use super::keeper::Keeper;
use super::locks::{succeeded, Opening, Tried};
use super::record::{today, Entry, Kind, Lock, Record, Stretching};
use super::recovery_key::{self, Typed};
use super::secret::Secret;
use super::Drive;
use crate::common::{self, Error, Result};
use crate::nest::restic::args;
use std::collections::BTreeSet;
use std::fs;
use std::path::Path;
use std::time::Duration;

/// restic writes a new repository's 256 folders; on a slow USB drive that takes a while.
const INIT_LIMIT: Duration = Duration::from_secs(10 * 60);
/// restic's repository format: the first one with compression, read by restic 0.14 and newer.
const FORMAT: &str = "2";

const NOT_OPENED: &str = "That does not open this drive. It is the login password of the server that made the backups, at the time it made them. It may differ from today's password. You can also type the key from the recovery sheet";
const MISTYPED: &str = "One of the groups is mistyped. Compare it with your sheet again";
const NO_SECOND_COPY: &str = "The keys on this drive are damaged, and there is no second copy on it. If the old server or its other backup drive still exists, connect it: it has a copy too";

/// The lock that opened a repository, whole.
struct Opener {
    config: Vec<u8>,
    file: String,
    secret: Secret,
}

/// The locks found for a repository: each whole one, from it or from a spare copy.
struct FoundKeys {
    configs: Vec<Vec<u8>>,
    locks: Vec<(String, Vec<u8>)>,
    /// A key file is damaged, and no spare copy has a good one.
    some_damaged: bool,
}

impl Keeper {
    /// Makes an empty repository that only this server's key opens. A person's password and
    /// sheet are added with `change`; nothing may be backed up into it before that.
    pub fn create(&self, drive: &Drive, name: &str) -> Result<String> {
        let id = drive.repository_id(name);
        let mut record = Record::load(&self.record_file())?;
        let folder = drive.encrypted.join(name);
        let used = record
            .repositories
            .get(&id)
            .is_some_and(|entry| entry.locks.iter().any(Lock::is_for_people));
        if folder.exists() || used {
            return Err(Error::new(
                "There are encrypted backups of this kind on this drive already, so NekoServer does not start new ones",
            ));
        }
        let key = Secret::new_server_key()?;
        self.save_server_key(&id, &key)?;
        // Made beside its place and moved there when it is whole, so a cut leaves no half one.
        let making = drive.encrypted.join(format!(".{name}.making"));
        remove_folder(&making)?;
        common::directory(&drive.encrypted, 0o700)?;
        let entry = self.empty_repository(&making, drive, name, &key)?;
        let made = KeyFolder::at(&making);
        self.copy_locks(&made, &self.own_spare(&id), &entry)?;
        record.repositories.insert(id.clone(), entry);
        record.save(&self.record_file())?;
        before_a_change()?;
        fs::rename(&making, &folder)?;
        fs::File::open(&drive.encrypted)?.sync_all()?;
        self.settle(&id, &record.repositories[&id])?;
        Ok(id)
    }

    fn empty_repository(
        &self,
        at: &Path,
        drive: &Drive,
        name: &str,
        key: &Secret,
    ) -> Result<Entry> {
        let restic = self.workshop.restic(at, key);
        let done = restic.run(&args(&["init", "--repository-version", FORMAT]), INIT_LIMIT)?;
        succeeded(&done, &[key])?;
        let keys = KeyFolder::at(at);
        let first = keys.names()?.pop().unwrap_or_default();
        let (Some(config), Some(bytes)) = (keys.any_config(), keys.key(&first)) else {
            return Err(Error::new(
                "restic said that it made the repository, but its keys are not there",
            ));
        };
        let mut entry = Entry {
            place: drive.place.word().into(),
            drive: drive.identity.clone(),
            name: name.into(),
            config: common::sha(&config),
            locks: vec![],
            gone: BTreeSet::new(),
        };
        // restic writes this server's name into the first lock, readable to anyone who holds
        // the drive. One that names nobody takes its place.
        let mut lock = Lock::new(Kind::Server, 1, "");
        let opening = Opening {
            config: &config,
            file: &first,
            bytes: &bytes,
        };
        let made = self.workshop.make(opening, key, key, &lock.label())?;
        keys.put_key(&made.file, &made.bytes)?;
        keys.remove_key(&first)?;
        lock.stretching = made.stretching();
        lock.file = made.file;
        entry.locks.push(lock);
        Ok(entry)
    }

    fn copy_locks(&self, from: &KeyFolder, to: &KeyFolder, entry: &Entry) -> Result<()> {
        if let Some(config) = from.config(&entry.config) {
            to.put_config(&config)?;
        }
        for lock in &entry.locks {
            if let Some(bytes) = from.key(&lock.file) {
                to.put_key(&lock.file, &bytes)?;
            }
        }
        Ok(())
    }

    /// Opens a repository with what a person typed (a password, or the key from the sheet),
    /// and gives this server a key of its own for it, so nobody is asked again. `person` is
    /// whose password it is, when that is known. `takes_over` says that this server stands in
    /// for the one that made the backups: that one's key is then taken away.
    pub fn open(
        &self,
        drive: &Drive,
        name: &str,
        typed: &str,
        person: &str,
        takes_over: bool,
    ) -> Result<String> {
        let id = drive.repository_id(name);
        let mut record = Record::load(&self.record_file())?;
        let known = record.repositories.get(&id).cloned();
        if known
            .as_ref()
            .is_some_and(|entry| self.server_opens(&id, entry).is_ok())
        {
            return Ok(id); // it has a key that works
        }
        let gone = known
            .as_ref()
            .map(|entry| entry.gone.clone())
            .unwrap_or_default();
        let repository = KeyFolder::at(drive.encrypted.join(name));
        let found = FoundKeys::gather(
            &repository,
            &Self::drive_spare(drive, name),
            &self.spares_elsewhere(&id, drive.place.word(), &drive.identity),
            &gone,
        )?;
        let opener = self.opener(&found, typed)?;
        let mut entry = Entry {
            place: drive.place.word().into(),
            drive: drive.identity.clone(),
            name: name.into(),
            config: common::sha(&opener.config),
            locks: found.as_locks(known.as_ref(), &opener.file, person),
            gone,
        };
        if takes_over || known.is_some() {
            entry.retire(|lock| lock.kind == Kind::Server);
        }
        record.repositories.insert(id.clone(), entry);
        let number = record.next_number(Kind::Server);
        let entry = record.repositories.get_mut(&id).expect("just put there");
        let key = Secret::new_server_key()?;
        let mut lock = Lock::new(Kind::Server, number, "");
        let made = self.made_and_proven(
            found.opening(&opener),
            &opener.secret,
            &key,
            &lock.label(),
            Kind::Server,
            entry,
        )?;
        let spare = self.own_spare(&id);
        for (file, bytes) in found
            .locks
            .iter()
            .filter(|(file, _)| entry.lock(file).is_some())
        {
            spare.put_key(file, bytes)?;
        }
        spare.put_config(&opener.config)?;
        spare.put_key(&made.file, &made.bytes)?;
        lock.stretching = made.stretching();
        lock.file = made.file;
        entry.locks.push(lock);
        self.save_server_key(&id, &key)?;
        record.save(&self.record_file())?;
        self.settle(&id, &record.repositories[&id])?;
        Ok(id)
    }

    /// Finds the lock that opens with what was typed. "Wrong password" is said only when every
    /// lock was whole and was tried.
    fn opener(&self, found: &FoundKeys, typed: &str) -> Result<Opener> {
        let (secret, wrong) = match recovery_key::read(typed) {
            Typed::Key(key) => (key, NOT_OPENED),
            // It may still be a password that only looks like a recovery key.
            Typed::Mistyped => (Secret::typed(typed)?, MISTYPED),
            Typed::Other => (Secret::typed(typed)?, NOT_OPENED),
        };
        let mut damaged_config = None;
        for config in &found.configs {
            for (file, bytes) in &found.locks {
                let opening = Opening {
                    config,
                    file,
                    bytes,
                };
                match self.workshop.try_lock(opening, &secret, None) {
                    Ok(Tried::Opens) => {
                        return Ok(Opener {
                            config: config.clone(),
                            file: file.clone(),
                            secret,
                        })
                    }
                    Ok(Tried::WrongPassword) => {}
                    // The password opened the lock, but not this `config`: the next one may do.
                    Err(e) => {
                        damaged_config = Some(e);
                        break;
                    }
                }
            }
        }
        if let Some(e) = damaged_config {
            return Err(e.reworded(NO_SECOND_COPY));
        }
        let nothing_to_try = found.configs.is_empty() || found.locks.is_empty();
        Err(Error::new(match found.some_damaged || nothing_to_try {
            true => NO_SECOND_COPY,
            false => wrong,
        }))
    }
}

impl FoundKeys {
    /// `beside` is the spare copy on the repository's own drive, `elsewhere` the ones on this
    /// server and on the other drives. Those may be older than the last change of the locks,
    /// so they give good copies of the locks that belong here, and give others only when no
    /// lock is left here: a password that was taken away may then open the backups again,
    /// which is better than nothing opening them. A lock that this server's own record says
    /// is `gone` is never taken, wherever a copy of it is left.
    fn gather(
        repository: &KeyFolder,
        beside: &KeyFolder,
        elsewhere: &[KeyFolder],
        gone: &BTreeSet<String>,
    ) -> Result<FoundKeys> {
        let places: Vec<&KeyFolder> = [repository, beside].into_iter().chain(elsewhere).collect();
        let mut configs = vec![];
        for config in places.iter().filter_map(|place| place.any_config()) {
            if !configs.contains(&config) {
                configs.push(config);
            }
        }
        let whole = |names: &BTreeSet<String>| -> Vec<(String, Vec<u8>)> {
            let copy_of = |name: &String| places.iter().find_map(|place| place.key(name));
            let found = |name: &String| Some((name.clone(), copy_of(name)?));
            names.iter().filter_map(found).collect()
        };
        let here = names_in(&places[..2], gone)?;
        let mut locks = whole(&here);
        let some_damaged = locks.len() < here.len();
        if locks.is_empty() {
            locks = whole(&names_in(&places[2..], gone)?);
        }
        Ok(FoundKeys {
            configs,
            locks,
            some_damaged,
        })
    }

    fn opening<'a>(&'a self, opener: &'a Opener) -> Opening<'a> {
        let bytes = self.locks.iter().find(|(file, _)| *file == opener.file);
        Opening {
            config: &opener.config,
            file: &opener.file,
            bytes: bytes.map_or(&[], |(_, bytes)| bytes.as_slice()),
        }
    }

    /// The locks as the record keeps them: as this server knew them, or as their own labels
    /// say. One without a label of NekoServer's stays out of the record, but for the one that
    /// was just opened.
    fn as_locks(&self, known: Option<&Entry>, opened: &str, person: &str) -> Vec<Lock> {
        let mut locks = vec![];
        for (file, bytes) in &self.locks {
            let label = label_of(bytes);
            let mut lock = match known.and_then(|entry| entry.lock(file)) {
                Some(lock) => lock.clone(),
                None => match label.or((file == opened).then_some((Kind::Password, 1))) {
                    Some((kind, number)) => Lock::new(kind, number, ""),
                    None => continue,
                },
            };
            lock.file = file.clone();
            lock.stretching = Stretching::of_key_file(bytes);
            if file == opened {
                lock.proven = today();
                if lock.kind == Kind::Password && !person.is_empty() {
                    lock.person = person.to_string();
                }
            }
            locks.push(lock);
        }
        locks
    }
}

/// The key files in `places`, without those that are `gone`.
fn names_in(places: &[&KeyFolder], gone: &BTreeSet<String>) -> Result<BTreeSet<String>> {
    let mut names = BTreeSet::new();
    for place in places {
        names.extend(place.names()?);
    }
    Ok(&names - gone)
}

fn label_of(key_file: &[u8]) -> Option<(Kind, u64)> {
    let file: serde_json::Value = serde_json::from_slice(key_file).ok()?;
    Lock::read_label(file["username"].as_str()?)
}

/// Removes a folder that may not be there.
fn remove_folder(path: &Path) -> Result<()> {
    match fs::remove_dir_all(path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        removed => Ok(removed?),
    }
}
