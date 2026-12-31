//! Making a lock and proving one, with restic, away from the repository.
//!
//! restic adds a key to a folder that holds nothing but `config` and one key file, and the new
//! key file then opens the real repository (tried: plans/v2.2/encrypted-backups-ground.md).
//! So every lock is made and proven in a scratch folder in memory. The repository gets it as
//! one whole file, written at once. A power cut leaves nothing half made on a drive, and a
//! drive that is not plugged in can be given a lock all the same.
use super::folder::KeyFolder;
use super::record::Stretching;
use super::secret::Secret;
use crate::common::{self, Error, Result};
use crate::nest::restic::{args, kind, reason, Finished, Kind, Restic};
use crate::words::{filled, Technical};
use std::os::unix::fs::{symlink, DirBuilderExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

/// The most one run of restic takes here; on a slow server one try at a lock takes seconds.
const LIMIT: Duration = Duration::from_secs(10 * 60);
/// restic measures how much stretching this server can do in half a second, and a server that
/// is busy at that moment measures too little. A person's lock below the least is made again
/// this often, and the strongest one is used. It cannot be made again later: NekoServer does
/// not have the password any more.
const TRIES: usize = 3;
/// What stands in a key file for the computer that made it, readable to anyone with the drive:
/// the same on every server, so it names no family's server.
const MADE_BY: &str = "nekoserver";

/// restic, and the folder in memory where locks are made (/run).
pub struct Workshop {
    pub restic: PathBuf,
    pub scratch: PathBuf,
}

/// A new lock: its key file, whole.
pub struct Made {
    pub file: String,
    pub bytes: Vec<u8>,
}

impl Made {
    pub fn stretching(&self) -> Stretching {
        Stretching::of_key_file(&self.bytes)
    }
}

/// One lock file with the `config` it belongs to: all that is needed to try a password.
#[derive(Clone, Copy)]
pub struct Opening<'a> {
    pub config: &'a [u8],
    pub file: &'a str,
    pub bytes: &'a [u8],
}

/// How one try at a lock ended.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tried {
    Opens,
    WrongPassword,
}

/// A folder of its own for one task, taken away when the task ends.
struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

static SERIAL: AtomicU64 = AtomicU64::new(0);

impl Workshop {
    fn folder(&self) -> Result<Scratch> {
        common::directory(&self.scratch, 0o700)?;
        let serial = SERIAL.fetch_add(1, Ordering::Relaxed);
        let path = self
            .scratch
            .join(format!("{}-{serial}", std::process::id()));
        std::fs::DirBuilder::new().mode(0o700).create(&path)?;
        Ok(Scratch(path))
    }

    /// A folder with only `with` in it, opened with `secret`.
    fn opened(&self, with: Opening, secret: &Secret) -> Result<(Scratch, Restic)> {
        let folder = self.folder()?;
        let keys = folder.0.join("keys");
        std::fs::create_dir(&keys)?;
        std::fs::write(folder.0.join("config"), with.config)?;
        std::fs::write(keys.join(with.file), with.bytes)?;
        let restic = self.restic(&folder.0, secret);
        Ok((folder, restic))
    }

    pub fn restic(&self, repository: &Path, secret: &Secret) -> Restic {
        Restic {
            program: self.restic.clone(),
            repository: repository.display().to_string(),
            password: secret.expose().to_string(),
            cache: self.scratch.clone(),
        }
    }

    /// Makes a lock that `new` opens. `with` and `secret` open the repository now; `label` is
    /// what the key file says about itself ("password 2").
    pub fn make(&self, with: Opening, secret: &Secret, new: &Secret, label: &str) -> Result<Made> {
        let (folder, restic) = self.opened(with, secret)?;
        let words = args(&["key", "add", "--user", label, "--host", MADE_BY]);
        succeeded(
            &restic.run_answering(&words, new.expose(), LIMIT)?,
            &[secret, new],
        )?;
        let keys = KeyFolder::at(&folder.0);
        let added = keys.names()?.into_iter().find(|name| name != with.file);
        added
            .and_then(|file| {
                Some(Made {
                    bytes: keys.key(&file)?,
                    file,
                })
            })
            .ok_or_else(|| {
                Error::new("restic said that it added a password, but there is no new key file")
            })
    }

    /// `make`, tried again while the lock is too easy to guess at, for a password a person
    /// chose. (The server key and the recovery key are random: nobody guesses those.)
    pub fn make_strong(
        &self,
        with: Opening,
        secret: &Secret,
        new: &Secret,
        label: &str,
    ) -> Result<Made> {
        let mut best = self.make(with, secret, new, label)?;
        for _ in 1..TRIES {
            if best.stretching().enough() {
                break;
            }
            let next = self.make(with, secret, new, label)?;
            if next.stretching().work() > best.stretching().work() {
                best = next;
            }
        }
        Ok(best)
    }

    /// Whether `secret` opens this one lock. With the repository there, its list of backups is
    /// read through the lock too; without it, its `config`, which the same key locks.
    pub fn try_lock(
        &self,
        lock: Opening,
        secret: &Secret,
        repository: Option<&Path>,
    ) -> Result<Tried> {
        let (folder, restic) = self.opened(lock, secret)?;
        let words = match repository {
            Some(repository) => {
                for part in ["data", "index", "snapshots"] {
                    symlink(repository.join(part), folder.0.join(part))?;
                }
                args(&["snapshots", "--no-lock", "--json"])
            }
            None => args(&["cat", "config", "--no-lock"]),
        };
        let done = restic.run(&words, LIMIT)?;
        if kind(done.code, &done.stderr) == Kind::Credentials {
            return Ok(Tried::WrongPassword);
        }
        succeeded(&done, &[secret])?;
        Ok(Tried::Opens)
    }
}

/// An error with restic's own last words, the secrets taken out, when it did not succeed.
pub fn succeeded(done: &Finished, secrets: &[&Secret]) -> Result<()> {
    if kind(done.code, &done.stderr) == Kind::Done {
        return Ok(());
    }
    let hidden: Vec<&str> = secrets.iter().map(|secret| secret.expose()).collect();
    let said = reason(&done.stderr, &hidden);
    Err(Error::by_program(
        &filled(
            "restic, the program that makes the encrypted backups, stopped with an error: {error}",
            &[("error", &Technical(&said))],
        ),
        &said,
    ))
}
