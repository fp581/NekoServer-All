//! The key keeper: it changes the locks of the encrypted backups, and looks after their files.
//!
//! The order is always add, prove, copy, remove. A new lock is made and proven away from the
//! drive (locks.rs) and saved in this server's own spare copy; then the record says what now
//! holds, in one write; then `settle` brings every drive that is here to what the record says.
//! It copies the locks to the repository and its spare copies first, and only when all of them
//! are whole in the repository does it take the old ones away. A cut at any point leaves a
//! password that works, and the next `settle` finishes the work, without any password.
use super::folder::KeyFolder;
use super::locks::{Made, Opening, Tried, Workshop};
use super::record::{today, Entry, Kind, Lock, Record};
use super::secret::Secret;
use super::{login_watch, Drive};
use crate::common::{self, Error, Result};
use crate::words::{filled, listed, How};
use std::collections::BTreeSet;
use std::path::PathBuf;

/// The most passwords one repository has: restic tries the locks one after another, about half
/// a second each.
const MOST_PASSWORDS: usize = 4;
const SERVER_KEY_MODE: u32 = 0o600;
/// On each drive, beside its repositories.
const SPARE_KEYS: &str = "spare-keys";
/// In a drive's spare copies: those of the repositories on the other drive.
const OTHER_DRIVE: &str = "other-drive";
/// In a drive's spare copies: key files no longer whole, out of restic's way.
const DAMAGED: &str = "damaged";

pub struct Keeper {
    /// `/etc/nekoserver-keys`
    pub home: PathBuf,
    /// The list of logins (`/etc/shadow`).
    pub logins: PathBuf,
    pub workshop: Workshop,
    /// The backup drives that are connected now.
    pub drives: Vec<Drive>,
}

/// A lock a person asks for.
pub struct NewLock {
    pub kind: Kind,
    pub number: u64,
    pub person: String,
    pub secret: Secret,
}

/// How a repository came out of a change of its locks.
#[derive(Debug, PartialEq, Eq)]
pub enum Changed {
    /// The new locks open it, and the old ones do not.
    Done,
    /// Its drive is not connected. It keeps the old locks until it is, and then takes the new
    /// ones by itself.
    Waits,
    /// The new locks are recorded, but the drive did not take them all. The next run goes on.
    Unfinished(String),
    /// Nothing was changed for this one.
    Refused(String),
}

/// What `settle` found and did.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Settled {
    /// How many damaged or missing files got a good copy.
    pub repaired: usize,
    /// Locks of which no good copy is left anywhere.
    pub lost: Vec<String>,
    /// No good copy of `config` is left anywhere: nothing opens the repository.
    pub config_lost: bool,
    /// Whole key files in the repository that NekoServer did not put there.
    pub unknown: usize,
}

impl Settled {
    pub fn whole(&self) -> bool {
        self.lost.is_empty() && !self.config_lost
    }
}

/// How the nightly check found a repository.
#[derive(Debug, PartialEq, Eq)]
pub enum Condition {
    /// The server key opens it, and every lock is byte for byte what it was when proven.
    Good(Settled),
    /// Its drive is connected, and does not open as it should.
    Bad(Settled, String),
    Away,
    /// Its drive is connected, but the repository is not on it any more.
    Missing,
}

impl Keeper {
    pub fn record_file(&self) -> PathBuf {
        self.home.join("record.json")
    }
    fn server_key_file(&self, id: &str) -> PathBuf {
        self.home.join(format!("{id}.key"))
    }
    pub fn save_server_key(&self, id: &str, key: &Secret) -> Result<()> {
        super::folder::before_a_change()?;
        common::directory(&self.home, 0o700)?;
        common::atomic(
            &self.server_key_file(id),
            key.expose().as_bytes(),
            SERVER_KEY_MODE,
        )
    }
    /// The key this server opens the repository with; None when it is missing or damaged.
    pub fn server_key(&self, id: &str) -> Option<Secret> {
        let bytes = common::bytes(&self.server_key_file(id), 1024).ok()?;
        Secret::saved_server_key(&bytes)
    }

    fn drive_of(&self, entry: &Entry) -> Option<&Drive> {
        self.drives
            .iter()
            .find(|drive| drive.place.word() == entry.place && drive.identity == entry.drive)
    }
    /// The repository's folder, when its drive is connected and the repository is on it.
    pub fn repository(&self, entry: &Entry) -> Option<KeyFolder> {
        let folder = self.drive_of(entry)?.encrypted.join(&entry.name);
        folder.join("data").is_dir().then(|| KeyFolder::at(folder))
    }
    /// This server's own spare copy of a repository's locks.
    pub fn own_spare(&self, id: &str) -> KeyFolder {
        KeyFolder::at(self.home.join("spare").join(id))
    }
    /// The spare copy on the repository's own drive, where the guide says it is.
    pub fn drive_spare(drive: &Drive, name: &str) -> KeyFolder {
        KeyFolder::at(drive.encrypted.join(SPARE_KEYS).join(name))
    }
    /// The spare copies of repository `id` that can be reached now, but for the one beside it:
    /// this server's own first, then those on the other drives.
    pub fn spares_elsewhere(&self, id: &str, place: &str, identity: &str) -> Vec<KeyFolder> {
        let others = self
            .drives
            .iter()
            .filter(|drive| !(drive.place.word() == place && drive.identity == identity))
            .map(|drive| {
                let spares = drive.encrypted.join(SPARE_KEYS);
                KeyFolder::at(spares.join(OTHER_DRIVE).join(id))
            });
        std::iter::once(self.own_spare(id)).chain(others).collect()
    }
    /// Every spare copy that can be reached now: this server's first.
    pub fn spares(&self, id: &str, entry: &Entry) -> Vec<KeyFolder> {
        let mut spares = self.spares_elsewhere(id, &entry.place, &entry.drive);
        spares.extend(
            self.drive_of(entry)
                .map(|drive| Self::drive_spare(drive, &entry.name)),
        );
        spares
    }
    /// Every place that can be reached now: the spare copies, then the repository itself.
    fn places(&self, id: &str, entry: &Entry) -> Vec<KeyFolder> {
        let mut places = self.spares(id, entry);
        places.extend(self.repository(entry));
        places
    }

    /// Brings the repository's drive, and every spare copy that is here, to what the record says.
    pub fn settle(&self, id: &str, entry: &Entry) -> Result<Settled> {
        let places = self.places(id, entry);
        let mut found = Settled::default();
        match places.iter().find_map(|place| place.config(&entry.config)) {
            Some(good) => {
                for place in places.iter().filter(|p| p.config(&entry.config).is_none()) {
                    place.put_config(&good)?;
                    found.repaired += 1;
                }
            }
            None => found.config_lost = true,
        }
        for lock in &entry.locks {
            match places.iter().find_map(|place| place.key(&lock.file)) {
                Some(good) => {
                    for place in places.iter().filter(|p| p.key(&lock.file).is_none()) {
                        place.put_key(&lock.file, &good)?;
                        found.repaired += 1;
                    }
                }
                None => found.lost.push(lock.label()),
            }
        }
        if let Some(repository) = self.repository(entry) {
            found.unknown = self.clear_the_way(id, entry, &repository)?;
            if found.whole() {
                self.take_away(id, entry, &repository)?;
            }
        }
        Ok(found)
    }

    /// Moves damaged key files that have no good copy out of the repository: one of them keeps
    /// every password out. Returns how many whole ones NekoServer does not know.
    fn clear_the_way(&self, id: &str, entry: &Entry, repository: &KeyFolder) -> Result<usize> {
        let mut unknown = 0;
        for name in repository.names()? {
            if repository.key(&name).is_none() {
                let beside = repository.root().parent().unwrap_or(repository.root());
                repository.set_aside(&name, &beside.join(SPARE_KEYS).join(DAMAGED).join(id))?;
            } else if entry.lock(&name).is_none() && !entry.gone.contains(&name) {
                unknown += 1;
            }
        }
        Ok(unknown)
    }

    /// Takes the locks away that are gone: from the spare copies, and from the repository last.
    /// So a lock that is in a drive's spare copy but not in its repository was lost, and never
    /// taken away; a new server can trust that (repository.rs `open`).
    fn take_away(&self, id: &str, entry: &Entry, repository: &KeyFolder) -> Result<()> {
        for spare in self.spares(id, entry) {
            // A spare copy holds the record's locks and nothing else: also not the lock of a
            // change that was cut off before it was recorded.
            for name in spare
                .names()?
                .iter()
                .filter(|name| entry.lock(name).is_none())
            {
                spare.remove_key(name)?;
            }
        }
        for name in repository
            .names()?
            .iter()
            .filter(|name| entry.gone.contains(*name))
        {
            repository.remove_key(name)?;
        }
        Ok(())
    }

    /// Adds `new` to every repository `wanted` names, in place of the locks `replaces` names.
    pub fn change(
        &self,
        new: &[NewLock],
        wanted: impl Fn(&Entry) -> bool,
        replaces: impl Fn(&Lock) -> bool,
    ) -> Result<Vec<(String, Changed)>> {
        let mut record = Record::load(&self.record_file())?;
        let mut outcome = vec![];
        for (id, entry) in record
            .repositories
            .iter_mut()
            .filter(|(_, entry)| wanted(entry))
        {
            let changed = match self.with_new_locks(id, entry, new, &replaces) {
                Ok(changed) => {
                    *entry = changed;
                    Changed::Waits
                }
                Err(e) => Changed::Refused(e.to_string()),
            };
            outcome.push((id.clone(), changed));
        }
        // The new locks hold from here on, and the old ones are on their way out.
        record.save(&self.record_file())?;
        for (id, changed) in outcome
            .iter_mut()
            .filter(|(_, changed)| *changed == Changed::Waits)
        {
            *changed = self.finish(id, &record.repositories[id.as_str()]);
        }
        Ok(outcome)
    }

    /// Carries out what was just recorded, on every drive that is here.
    fn finish(&self, id: &str, entry: &Entry) -> Changed {
        match self.settle(id, entry) {
            Err(e) => Changed::Unfinished(e.to_string()),
            Ok(found) if !found.whole() => Changed::Unfinished(lost_words(&found)),
            Ok(_) if self.repository(entry).is_none() => Changed::Waits,
            Ok(_) => Changed::Done,
        }
    }

    /// `entry` with the new locks, each made, proven and saved in this server's spare copy, and
    /// without the ones they replace. Nothing on a drive has changed yet.
    fn with_new_locks(
        &self,
        id: &str,
        entry: &Entry,
        new: &[NewLock],
        replaces: &impl Fn(&Lock) -> bool,
    ) -> Result<Entry> {
        let mut changed = entry.clone();
        changed.retire(|lock| lock.is_for_people() && replaces(lock));
        let passwords = changed
            .locks
            .iter()
            .filter(|lock| lock.kind == Kind::Password)
            .count()
            + new
                .iter()
                .filter(|lock| lock.kind == Kind::Password)
                .count();
        if passwords > MOST_PASSWORDS {
            return Err(Error::new(&filled(
                "The backups can have at most {most} passwords. Remove one first",
                &[("most", &MOST_PASSWORDS)],
            )));
        }
        for wanted in new {
            changed.locks.push(self.new_lock(id, entry, wanted)?);
        }
        if !changed.locks.iter().any(Lock::is_for_people) {
            return Err(Error::new("This is the only password or recovery sheet that opens these backups, so NekoServer keeps it. Add another one first"));
        }
        Ok(changed)
    }

    fn new_lock(&self, id: &str, entry: &Entry, wanted: &NewLock) -> Result<Lock> {
        let server_key = self
            .server_key(id)
            .ok_or_else(|| Error::new(NO_SERVER_KEY))?;
        let mut lock = Lock::new(wanted.kind, wanted.number, &wanted.person);
        let made = self.with_server_lock(id, entry, |server| {
            self.made_and_proven(
                server,
                &server_key,
                &wanted.secret,
                &lock.label(),
                wanted.kind,
                entry,
            )
        })?;
        self.own_spare(id).put_key(&made.file, &made.bytes)?;
        lock.stretching = made.stretching();
        lock.file = made.file;
        Ok(lock)
    }

    /// Makes a lock and opens the backups through it, and through nothing else.
    pub fn made_and_proven(
        &self,
        with: Opening,
        secret: &Secret,
        new: &Secret,
        label: &str,
        kind: Kind,
        entry: &Entry,
    ) -> Result<Made> {
        let made = match kind {
            Kind::Password => self.workshop.make_strong(with, secret, new, label)?,
            Kind::Server | Kind::Sheet => self.workshop.make(with, secret, new, label)?,
        };
        let lock = Opening {
            file: &made.file,
            bytes: &made.bytes,
            ..with
        };
        let repository = self.repository(entry);
        let root = repository.as_ref().map(KeyFolder::root);
        match self.workshop.try_lock(lock, new, root)? {
            Tried::Opens => Ok(made),
            Tried::WrongPassword => Err(Error::new(
                "The new password did not open the backups when NekoServer tried it, so nothing was changed",
            )),
        }
    }

    /// Hands `work` the server's own lock, from the first place that has a good copy of it.
    fn with_server_lock<T>(
        &self,
        id: &str,
        entry: &Entry,
        work: impl FnOnce(Opening) -> Result<T>,
    ) -> Result<T> {
        let places = self.places(id, entry);
        let config = places.iter().find_map(|place| place.config(&entry.config));
        let lock = entry.server_lock().and_then(|lock| {
            let bytes = places.iter().find_map(|place| place.key(&lock.file))?;
            Some((&lock.file, bytes))
        });
        match (config, lock) {
            (Some(config), Some((file, bytes))) => work(Opening {
                config: &config,
                file,
                bytes: &bytes,
            }),
            _ => Err(Error::new(KEYS_LOST)),
        }
    }

    /// The password or sheet of a repository that `secret` is, by key file name.
    pub fn opened_by(&self, id: &str, entry: &Entry, secret: &Secret) -> Result<Option<String>> {
        let places = self.places(id, entry);
        let Some(config) = places.iter().find_map(|place| place.config(&entry.config)) else {
            return Ok(None); // nothing opens it, this neither
        };
        for lock in entry.locks.iter().filter(|lock| lock.is_for_people()) {
            let Some(bytes) = places.iter().find_map(|place| place.key(&lock.file)) else {
                continue;
            };
            let opening = Opening {
                config: &config,
                file: &lock.file,
                bytes: &bytes,
            };
            if self.workshop.try_lock(opening, secret, None)? == Tried::Opens {
                return Ok(Some(lock.file.clone()));
            }
        }
        Ok(None)
    }

    /// The nightly check of one repository: repair what can be repaired, then open it.
    pub fn check(&self, id: &str, entry: &Entry) -> Condition {
        let connected = self.drive_of(entry).is_some();
        if connected && self.repository(entry).is_none() {
            return Condition::Missing;
        }
        let found = match self.settle(id, entry) {
            Ok(found) => found,
            Err(e) => return Condition::Bad(Settled::default(), e.to_string()),
        };
        if !connected {
            return Condition::Away;
        }
        match self.server_opens(id, entry) {
            Ok(()) if found.whole() => Condition::Good(found),
            Ok(()) => {
                let words = lost_words(&found);
                Condition::Bad(found, words)
            }
            Err(e) => Condition::Bad(found, e.to_string()),
        }
    }

    pub fn server_opens(&self, id: &str, entry: &Entry) -> Result<()> {
        let key = self
            .server_key(id)
            .ok_or_else(|| Error::new(NO_SERVER_KEY))?;
        let repository = self.repository(entry);
        let root = repository.as_ref().map(KeyFolder::root);
        match self.with_server_lock(id, entry, |lock| self.workshop.try_lock(lock, &key, root))? {
            Tried::Opens => Ok(()),
            Tried::WrongPassword => Err(Error::new(
                "This server's own key does not open these backups",
            )),
        }
    }

    /// The people whose login password changed since it became a lock.
    pub fn changed_logins(&self, record: &Record) -> Result<BTreeSet<String>> {
        if record.logins.is_empty() {
            return Ok(BTreeSet::new());
        }
        let key = common::bytes(&self.watch_key_file(), 1024)?;
        let mut changed = BTreeSet::new();
        for (person, saved) in &record.logins {
            if login_watch::fingerprint(&key, &self.logins, person)?.as_ref() != Some(saved) {
                changed.insert(person.clone());
            }
        }
        Ok(changed)
    }

    /// Remembers what `person`'s login looks like now that its password is a lock, or forgets
    /// it when `watched` is false: their password is not the login password.
    pub fn watch_login(&self, person: &str, watched: bool) -> Result<()> {
        let mut record = Record::load(&self.record_file())?;
        record.logins.remove(person);
        if watched {
            let print = login_watch::fingerprint(&self.watch_key()?, &self.logins, person)?
                .ok_or_else(|| Error::new("This is not the name of a login on this server"))?;
            record.logins.insert(person.to_string(), print);
        }
        record.save(&self.record_file())
    }
    fn watch_key_file(&self) -> PathBuf {
        self.home.join("login-watch.key")
    }
    fn watch_key(&self) -> Result<Vec<u8>> {
        let file = self.watch_key_file();
        if !file.exists() {
            let key = Secret::new_server_key()?;
            common::directory(&self.home, 0o700)?;
            common::atomic(&file, key.expose().as_bytes(), SERVER_KEY_MODE)?;
        }
        common::bytes(&file, 1024)
    }

    /// The day `files` were last seen to open their repositories: today.
    pub fn mark_proven(&self, files: &BTreeSet<String>) -> Result<()> {
        let mut record = Record::load(&self.record_file())?;
        let locks = record
            .repositories
            .values_mut()
            .flat_map(|entry| &mut entry.locks);
        for lock in locks.filter(|lock| files.contains(&lock.file)) {
            lock.proven = today();
        }
        record.save(&self.record_file())
    }
}

pub const KEYS_LOST: &str = "The keys of these backups are damaged, and NekoServer has no good copy of them. Your files on the server are not affected. Do not erase the backup drive";

const NO_SERVER_KEY: &str = "This server's own key for these backups is missing or damaged. Open the backups with your password or your recovery sheet first";

/// Which locks have no good copy left.
fn lost_words(found: &Settled) -> String {
    if found.config_lost {
        return KEYS_LOST.to_string();
    }
    filled(
        "Some of the keys on the backup drive are damaged, and NekoServer has no good copy of them: {locks}. The other passwords still open the backups",
        &[("locks", &listed(&found.lost, How::And))],
    )
}
