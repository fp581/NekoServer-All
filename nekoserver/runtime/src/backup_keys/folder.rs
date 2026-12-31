//! The small files that every password needs: a repository's `config` and its `keys/`.
//!
//! restic names a key file after the SHA-256 of its content, so a damaged one is recognised
//! without any password. `config` has no such name; the record keeps its checksum. A spare
//! copy is a folder of the same form, so the guide's repair without NekoServer only copies it.
//!
//! One damaged file in `keys/` keeps every password out, also those whose own files are fine:
//! restic stops at it. So nothing but whole files may ever lie there.
use crate::common::{self, Result};
use std::fs;
use std::io::ErrorKind::NotFound;
use std::path::{Path, PathBuf};

const KEYS: &str = "keys";
const CONFIG: &str = "config";
/// A key file is under 1 KB and `config` under 200 bytes; anything far bigger is neither.
const MOST_BYTES: usize = 64 * 1024;
/// Root alone reads them: a login on this server must not take one away and guess at it.
const FILE_MODE: u32 = 0o400;
const FOLDER_MODE: u32 = 0o700;

#[derive(Clone, Debug)]
pub struct KeyFolder {
    root: PathBuf,
}

impl KeyFolder {
    pub fn at(root: impl Into<PathBuf>) -> KeyFolder {
        KeyFolder { root: root.into() }
    }
    pub fn root(&self) -> &Path {
        &self.root
    }

    /// The names of the key files here, whole or damaged; none when there is no such folder.
    pub fn names(&self) -> Result<Vec<String>> {
        let entries = match fs::read_dir(self.root.join(KEYS)) {
            Err(e) if e.kind() == NotFound => return Ok(vec![]),
            entries => entries?,
        };
        let mut names = vec![];
        for entry in entries {
            let name = entry?.file_name().to_string_lossy().into_owned();
            if is_key_name(&name) {
                names.push(name);
            }
        }
        names.sort();
        Ok(names)
    }

    /// Key file `name`, when it is here and whole.
    pub fn key(&self, name: &str) -> Option<Vec<u8>> {
        whole(&self.root.join(KEYS).join(name), name)
    }
    /// `config`, when it is here and has this checksum.
    pub fn config(&self, sum: &str) -> Option<Vec<u8>> {
        whole(&self.root.join(CONFIG), sum)
    }
    /// `config` as it is, for a repository NekoServer has no record of yet.
    pub fn any_config(&self) -> Option<Vec<u8>> {
        common::bytes(&self.root.join(CONFIG), MOST_BYTES).ok()
    }

    pub fn put_key(&self, name: &str, bytes: &[u8]) -> Result<()> {
        self.put(&self.root.join(KEYS).join(name), bytes)
    }
    pub fn put_config(&self, bytes: &[u8]) -> Result<()> {
        self.put(&self.root.join(CONFIG), bytes)
    }
    fn put(&self, path: &Path, bytes: &[u8]) -> Result<()> {
        before_a_change()?;
        common::directory(&self.root.join(KEYS), FOLDER_MODE)?;
        common::atomic(path, bytes, FILE_MODE)
    }

    pub fn remove_key(&self, name: &str) -> Result<()> {
        before_a_change()?;
        let keys = self.root.join(KEYS);
        match fs::remove_file(keys.join(name)) {
            Err(e) if e.kind() == NotFound => return Ok(()),
            removed => removed?,
        }
        Ok(fs::File::open(keys)?.sync_all()?)
    }

    /// Moves key file `name` out of the way, into `aside` on the same drive: renamed, not
    /// copied, because a failing drive may not give its bytes any more.
    pub fn set_aside(&self, name: &str, aside: &Path) -> Result<()> {
        before_a_change()?;
        common::directory(aside, FOLDER_MODE)?;
        let keys = self.root.join(KEYS);
        fs::rename(keys.join(name), aside.join(name))?;
        Ok(fs::File::open(keys)?.sync_all()?)
    }
}

/// A key file's name: 64 small hex digits. restic passes over any other name.
fn is_key_name(name: &str) -> bool {
    name.len() == 64 && name.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

fn whole(path: &Path, sum: &str) -> Option<Vec<u8>> {
    common::bytes(path, MOST_BYTES)
        .ok()
        .filter(|bytes| common::sha(bytes) == sum)
}

/// Comes before every change to a file of the keys or of the record. In the tests the power
/// is cut here; in the program it does nothing.
pub fn before_a_change() -> Result<()> {
    #[cfg(test)]
    super::tests_cut::power()?;
    Ok(())
}
