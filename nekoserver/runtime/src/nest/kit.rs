//! The Recovery Kit on a USB key: what a new server needs to restore this home's backups
//! from its nest, kept away from the server.
//!
//! The kit is the invite this home was paired with (invite.rs). On a USB key it is the
//! file `nekoserver-recovery.kit` at the top of the stick (`nekoserver-recovery-n2.kit`
//! and so on for the nests added after the first, so one key holds them all), encrypted
//! with a passphrase
//! the family member chooses (12 characters or more; never the dashboard's PIN, which is
//! short enough to guess). OpenSSL does the encrypting, AES-256 with a key made from the
//! passphrase by PBKDF2 (600,000 rounds), so a kit can also be opened by hand on any
//! computer with OpenSSL (FAMILY-NEST.md says how).
//!
//! The file:
//!
//! ```text
//! NekoServer Recovery Kit 1
//! Saved: 2026-11-30 (nest: Grandma's house)
//! <the encrypted invite, base64, as `openssl enc -a` writes it>
//! ```
use super::invite::Invite;
use crate::common::{self, Error, Result};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

/// The kit's file name on a USB key, for nest `nest` ("" the first).
pub fn file_name(nest: &str) -> String {
    match nest {
        "" => "nekoserver-recovery.kit".to_string(),
        id => format!("nekoserver-recovery-{id}.kit"),
    }
}

/// The kits at the top of the USB key mounted at `mount`.
pub fn kits_on(mount: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = std::fs::read_dir(mount)
        .into_iter()
        .flatten()
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| {
            path.is_file()
                && path.file_name().is_some_and(|name| {
                    let name = name.to_string_lossy();
                    name.starts_with("nekoserver-recovery") && name.ends_with(".kit")
                })
        })
        .collect();
    found.sort();
    found
}
const FIRST_LINE: &str = "NekoServer Recovery Kit 1";
/// The shortest passphrase a kit takes.
pub const SHORTEST: usize = 12;
const OPENSSL: [&str; 7] = [
    "enc",
    "-aes-256-cbc",
    "-pbkdf2",
    "-iter",
    "600000",
    "-md",
    "sha256",
];

/// A passphrase a kit may be saved with, or why not.
pub fn check_passphrase(passphrase: &str) -> Result<()> {
    if passphrase.chars().count() < SHORTEST {
        return Err(Error::new(&format!(
            "Choose a passphrase of at least {SHORTEST} characters. A few words you will remember work well"
        )));
    }
    if passphrase.chars().all(|c| c.is_ascii_digit()) {
        return Err(Error::new(
            "A passphrase of digits only is too easy to guess. Use words",
        ));
    }
    Ok(())
}

/// Run OpenSSL on `input` with the passphrase in a root-only file of `scratch` (never on
/// its command line, which every account can read).
fn openssl(extra: &[&str], input: &[u8], passphrase: &str, scratch: &Path) -> Result<Vec<u8>> {
    let pass_file = scratch.join(format!(".kit-pass-{}", std::process::id()));
    common::atomic(&pass_file, passphrase.as_bytes(), 0o600)?;
    let pass = format!("file:{}", pass_file.display());
    let run = (|| -> Result<std::process::Output> {
        let mut child = Command::new("openssl")
            .args(OPENSSL)
            .args(extra)
            .args(["-pass", &pass])
            .env("LC_ALL", "C")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|_| Error::new("OpenSSL is not installed on this server"))?;
        child
            .stdin
            .take()
            .ok_or_else(|| Error::new("OpenSSL could not be started"))?
            .write_all(input)?;
        Ok(child.wait_with_output()?)
    })();
    let _ = std::fs::remove_file(&pass_file);
    let out = run?;
    if !out.status.success() {
        return Err(Error::new("The passphrase is wrong, or the kit is damaged"));
    }
    Ok(out.stdout)
}

/// The kit's text for `invite`, encrypted with `passphrase`.
pub fn seal(invite: &Invite, passphrase: &str, scratch: &Path) -> Result<String> {
    check_passphrase(passphrase)?;
    let sealed = openssl(
        &["-e", "-salt", "-a"],
        invite.to_text().as_bytes(),
        passphrase,
        scratch,
    )?;
    let who = if invite.from.is_empty() {
        invite.host_name.as_str()
    } else {
        invite.from.as_str()
    };
    Ok(format!(
        "{FIRST_LINE}\nSaved: {} (nest: {who})\n{}",
        chrono::Local::now().format("%Y-%m-%d"),
        String::from_utf8_lossy(&sealed)
    ))
}

/// The invite in a kit's text, opened with `passphrase`.
pub fn open(text: &str, passphrase: &str, scratch: &Path) -> Result<Invite> {
    let mut lines = text.lines();
    if lines.next().map(str::trim) != Some(FIRST_LINE) {
        return Err(Error::new("This is not a NekoServer Recovery Kit"));
    }
    let body: String = lines
        .filter(|l| !l.starts_with("Saved:"))
        .map(|l| format!("{}\n", l.trim()))
        .collect();
    let plain = openssl(&["-d", "-a"], body.as_bytes(), passphrase, scratch)?;
    Invite::from_text(&String::from_utf8_lossy(&plain))
}

/// Write nest `nest`'s kit onto the USB key mounted at `mount`, and read it back to be
/// sure.
pub fn save(
    invite: &Invite,
    nest: &str,
    passphrase: &str,
    mount: &Path,
    scratch: &Path,
) -> Result<PathBuf> {
    let text = seal(invite, passphrase, scratch)?;
    let path = mount.join(file_name(nest));
    write_on_stick(&path, text.as_bytes())?;
    let back = String::from_utf8(common::bytes(&path, 65536)?)
        .map_err(|_| Error::new("The kit could not be read back from the USB key"))?;
    if open(&back, passphrase, scratch)? != *invite {
        return Err(Error::new(
            "The kit read back from the USB key is not the one written. Try another USB key",
        ));
    }
    Ok(path)
}

/// Write `data` to `path` on a USB key, whole or not at all (a new file renamed into
/// place). Not with common::atomic: most sticks are FAT or exFAT, where Linux refuses to
/// change a file's permissions (EPERM) unless they match how the stick was mounted, so
/// that write would fail there. The kit is encrypted, so the permissions the stick gives it
/// are fine; 0600 is asked for where the filesystem keeps it.
fn write_on_stick(path: &Path, data: &[u8]) -> Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    common::safe(path)?;
    let parent = path.parent().ok_or_else(|| Error::new("Missing parent"))?;
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let temp = parent.join(format!(".{name}.{}.new", std::process::id()));
    let written = (|| -> Result<()> {
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
            .open(&temp)?;
        file.write_all(data)?;
        file.sync_all()?;
        std::fs::rename(&temp, path)?;
        let _ = std::fs::File::open(parent).and_then(|dir| dir.sync_all());
        Ok(())
    })();
    if written.is_err() {
        let _ = std::fs::remove_file(&temp);
    }
    written.map_err(|e| {
        Error::new(&format!(
            "The kit could not be written on the USB key ({e}). Is it full, or read-only?"
        ))
    })
}

/// `nekoserver-runtime nest-kit --kit <file>`, with the passphrase on standard input:
/// prints the invite inside. Setup calls it when a server is restored from a USB key.
pub fn read_command(args: &crate::Args) -> Result<()> {
    if args.0.contains_key("find") {
        return find_command(&args.path("find")?);
    }
    let mut passphrase = String::new();
    std::io::stdin().read_line(&mut passphrase)?;
    let text = String::from_utf8(common::bytes(&args.path("kit")?, 65536)?)
        .map_err(|_| Error::new("This is not a NekoServer Recovery Kit"))?;
    let scratch = std::env::temp_dir();
    let invite = open(&text, passphrase.trim_end_matches(['\n', '\r']), &scratch)?;
    println!("{}", invite.to_text());
    Ok(())
}

/// `nest-kit --find <folder>`, for setup's "Restore from a Family Nest": one JSON line
/// for each Recovery Kit on a USB key or SD card (`{"kit", "label", "size", "saved"}`,
/// "saved" its "Saved:" line, which names the nest).
/// A stick that is not mounted is mounted read-only under <folder> to look; it stays
/// mounted when it has a kit (setup unmounts it when done) and is unmounted otherwise.
fn find_command(folder: &Path) -> Result<()> {
    for drive in crate::cards::drives::plugged_in()? {
        if !drive.removable || drive.system || drive.fstype.is_empty() {
            continue;
        }
        let mount = match &drive.mount {
            Some(mount) => mount.clone(),
            None => match look_inside(&drive, folder) {
                Some(mount) => mount,
                None => continue,
            },
        };
        let kits = kits_on(&mount);
        for kit in &kits {
            let text = String::from_utf8(common::bytes(kit, 65536).unwrap_or_default())
                .unwrap_or_default();
            let saved = text
                .lines()
                .find_map(|l| l.strip_prefix("Saved: "))
                .unwrap_or("");
            let found = serde_json::json!({"kit": kit, "label": drive.label, "size": drive.size, "saved": saved});
            println!("{found}");
        }
        if kits.is_empty() && drive.mount.is_none() {
            let _ = common::command(&["umount", &mount.to_string_lossy()], 30);
        }
    }
    Ok(())
}

/// Mounts an unmounted stick read-only under `folder` (named by its device), or None.
fn look_inside(drive: &crate::cards::drives::Drive, folder: &Path) -> Option<PathBuf> {
    let name = Path::new(&drive.path)
        .file_name()?
        .to_string_lossy()
        .to_string();
    let mount = folder.join(name);
    std::fs::create_dir_all(&mount).ok()?;
    let target = mount.to_string_lossy().to_string();
    let options = "ro,nosuid,nodev,noexec";
    match common::command(&["mount", "-o", options, &drive.path, &target], 60) {
        Ok((0, _)) => Some(mount),
        _ => {
            let _ = std::fs::remove_dir(&mount);
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Invite {
        Invite {
            address: "100.101.102.103".into(),
            host_name: "gran.tail1.ts.net".into(),
            port: 8765,
            user: "nest-k3x9q2ab".into(),
            password: "p".repeat(32),
            key: "k".repeat(40),
            quota_gb: 200,
            from: "Gran".into(),
        }
    }

    fn openssl_here() -> bool {
        Command::new("openssl").arg("version").output().is_ok()
    }

    #[test]
    fn passphrases_must_be_long_and_not_a_pin() {
        assert!(check_passphrase("short").is_err());
        assert!(check_passphrase("123456789012").is_err());
        assert!(check_passphrase("correct horse battery").is_ok());
    }

    #[test]
    fn a_kit_opens_with_its_passphrase_only() {
        if !openssl_here() {
            return;
        }
        let scratch = std::env::temp_dir();
        let text = seal(&sample(), "correct horse battery", &scratch).unwrap();
        assert!(text.starts_with(FIRST_LINE));
        assert!(!text.contains(&"k".repeat(40)) && !text.contains("NEST1-"));
        assert_eq!(
            open(&text, "correct horse battery", &scratch).unwrap(),
            sample()
        );
        assert!(open(&text, "wrong horse battery", &scratch).is_err());
        assert!(open("hello", "correct horse battery", &scratch).is_err());
    }

    #[test]
    fn a_kit_is_written_and_read_back() {
        if !openssl_here() {
            return;
        }
        let stick = std::env::temp_dir().join(format!("nest-kit-{}", std::process::id()));
        std::fs::create_dir_all(&stick).unwrap();
        let path = save(&sample(), "", "correct horse battery", &stick, &stick).unwrap();
        assert_eq!(path, stick.join("nekoserver-recovery.kit"));
        let leftovers: Vec<_> = std::fs::read_dir(&stick).unwrap().flatten().collect();
        assert_eq!(leftovers.len(), 1, "only the kit is left on the stick");
        // The second nest's kit goes beside the first one's, not over it ("-" sorts before ".").
        let second = save(&sample(), "n2", "correct horse battery", &stick, &stick).unwrap();
        assert_eq!(kits_on(&stick), [second, path]);
        std::fs::remove_dir_all(&stick).unwrap();
    }
}
