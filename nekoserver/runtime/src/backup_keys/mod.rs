//! The keys of the encrypted backups (what they rest on was tried first:
//! plans/v2.2/encrypted-backups-ground.md).
//!
//! Every repository has its own random master key, made by restic. Several locks each hold a
//! copy of it: one for this server's own random key, so backups run at night with nobody
//! there; one for a password; one for the printed recovery key. NekoServer writes no
//! encryption of its own: it only looks after restic's key files.
//!
//! What is kept where:
//! - on the backup drive, in each repository: `config` and `keys/`; and a spare copy of both
//!   in `spare-keys/` beside it, there also for the repositories of the other backup drive;
//! - in `/etc/nekoserver-keys`, root only and in no backup: this server's keys, a spare copy
//!   of every lock, and the record of what opens what (record.rs);
//! - nowhere: a password or a recovery key. They are held in memory for one task.
//!
//! All of it is behind the setting "wanted" under "encrypted_backups", which is off. While it
//! is off, `backup-keys` changes nothing.
use crate::common::{self, Error, Result};
use std::path::PathBuf;

mod command;
mod folder;
mod keeper;
mod locks;
mod login_watch;
mod record;
mod recovery_key;
mod repository;
mod secret;
#[cfg(test)]
mod tests_cut;
#[cfg(test)]
mod tests_real;

pub use command::run;

/// The two drives that have encrypted backups.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Place {
    Media,
    Usb,
}

impl Place {
    pub const ALL: [Place; 2] = [Place::Media, Place::Usb];

    pub fn word(self) -> &'static str {
        match self {
            Place::Media => "media",
            Place::Usb => "usb",
        }
    }
    /// The setting that says where the drive is mounted.
    fn mount_setting(self) -> &'static str {
        match self {
            Place::Media => "media_mount",
            Place::Usb => "external_backup_mount",
        }
    }
    /// The folder of the repositories on the drive.
    fn folder(self) -> &'static str {
        match self {
            Place::Media => "backups/encrypted",
            Place::Usb => "nekoserver-encrypted",
        }
    }
    /// The repositories the drive has (the design's 3.2).
    fn repositories(self) -> &'static [&'static str] {
        match self {
            Place::Media => &["settings", "photos", "monthly"],
            Place::Usb => &["settings", "files"],
        }
    }
}

/// A backup drive that is connected.
pub struct Drive {
    pub place: Place,
    /// The filesystem's UUID, or a shared folder's stand-in for one.
    pub identity: String,
    /// The folder of its repositories.
    pub encrypted: PathBuf,
}

/// How much of the checksum of a drive's identity tells two drives of one place apart.
const DRIVE_DIGITS: usize = 16;

impl Drive {
    /// The name this server has for a repository on this drive ("usb-files-0123456789abcdef").
    /// The drive is in it, so a second USB backup drive has keys of its own.
    pub fn repository_id(&self, name: &str) -> String {
        let drive = &common::sha(self.identity.as_bytes())[..DRIVE_DIGITS];
        format!("{}-{name}-{drive}", self.place.word())
    }

    /// `name`, when a drive of this place has such a repository.
    pub fn repository_name(&self, name: &str) -> Result<&'static str> {
        let known = self
            .place
            .repositories()
            .iter()
            .find(|known| **known == name);
        known
            .copied()
            .ok_or_else(|| Error::new("NekoServer doesn't know this kind of encrypted backup"))
    }
}
