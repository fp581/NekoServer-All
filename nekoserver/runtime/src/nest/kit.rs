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
use crate::words::filled;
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
/// The first line of every Recovery Kit file. A format, never reworded or translated:
/// kits stay on USB keys for years and are opened by whatever release a household runs
/// then (`open`, and by hand as FAMILY-NEST.md says).
const FIRST_LINE: &str = "NekoServer Recovery Kit 1";
/// How the kit's second line begins, before the day it was saved and its nest. A format
/// like FIRST_LINE: `open` skips this line, and `find_command` reads the rest of it.
const SAVED_LABEL: &str = "Saved:";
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
        return Err(Error::new(&filled(
            "Choose a passphrase of at least {least} characters. A few words you will remember work well",
            &[("least", &SHORTEST)],
        )));
    }
    if passphrase.chars().all(|c| c.is_ascii_digit()) {
        return Err(Error::new(
            "A passphrase of only digits is too easy to guess. Use a few words instead",
        ));
    }
    Ok(())
}

/// Run OpenSSL on `input` with the passphrase as the first line of its standard input
/// (`-pass stdin`): never on its command line, which every account can read, and never in a
/// file, where a crash would leave it behind.
fn openssl(extra: &[&str], input: &[u8], passphrase: &str) -> Result<Vec<u8>> {
    run_openssl("openssl", extra, input, passphrase)
}

/// `openssl`, with `program` as the OpenSSL to run (a test gives a stand-in).
fn run_openssl(program: &str, extra: &[&str], input: &[u8], passphrase: &str) -> Result<Vec<u8>> {
    // OpenSSL takes the first line as the passphrase; the rest would be read as the kit.
    if passphrase.contains(['\n', '\r']) {
        return Err(Error::new("A passphrase can't have a line break in it"));
    }
    let mut child = Command::new(program)
        .args(OPENSSL)
        .args(extra)
        .args(["-pass", "stdin"])
        .env("LC_ALL", "C")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|_| Error::new("OpenSSL is not installed on your server"))?;
    let mut to = child
        .stdin
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't start OpenSSL"))?;
    let written = to
        .write_all(passphrase.as_bytes())
        .and_then(|()| to.write_all(b"\n"))
        .and_then(|()| to.write_all(input));
    drop(to);
    let out = child.wait_with_output()?;
    if !out.status.success() {
        return Err(Error::new(
            "The passphrase is wrong, or the Recovery Kit is damaged",
        ));
    }
    written?;
    Ok(out.stdout)
}

/// The kit's text for `invite`, encrypted with `passphrase`.
pub fn seal(invite: &Invite, passphrase: &str) -> Result<String> {
    check_passphrase(passphrase)?;
    let sealed = openssl(
        &["-e", "-salt", "-a"],
        invite.to_text().as_bytes(),
        passphrase,
    )?;
    let who = if invite.from.is_empty() {
        invite.host_name.as_str()
    } else {
        invite.from.as_str()
    };
    Ok(format!(
        "{FIRST_LINE}\n{SAVED_LABEL} {} (nest: {who})\n{}",
        chrono::Local::now().format("%Y-%m-%d"),
        String::from_utf8_lossy(&sealed)
    ))
}

/// The invite in a kit's text, opened with `passphrase`.
pub fn open(text: &str, passphrase: &str) -> Result<Invite> {
    let mut lines = text.lines();
    if lines.next().map(str::trim) != Some(FIRST_LINE) {
        return Err(Error::new("This is not a NekoServer Recovery Kit"));
    }
    let body: String = lines
        .filter(|l| !l.starts_with(SAVED_LABEL))
        .map(|l| format!("{}\n", l.trim()))
        .collect();
    let plain = openssl(&["-d", "-a"], body.as_bytes(), passphrase)?;
    Invite::from_text(&String::from_utf8_lossy(&plain))
}

/// A kit saved on a USB key: its file, and where the different kit that had that name
/// before is kept now (keep_other_kit).
#[derive(Debug)]
pub struct Saved {
    pub path: PathBuf,
    pub kept: Option<PathBuf>,
}

/// Write nest `nest`'s kit onto the USB key mounted at `mount`, and read it back to be
/// sure. A different kit already there under its name is kept beside it.
pub fn save(invite: &Invite, nest: &str, passphrase: &str, mount: &Path) -> Result<Saved> {
    let text = seal(invite, passphrase)?;
    let path = mount.join(file_name(nest));
    let kept = keep_other_kit(&path, invite, passphrase)?;
    if let Err(e) = write_on_stick(&path, text.as_bytes()) {
        // The new kit is not there: the one set aside goes back under its own name.
        if let Some(kept) = &kept {
            let _ = common::rename_noreplace(kept, &path);
        }
        return Err(e);
    }
    let back = String::from_utf8(common::bytes(&path, 65536)?).map_err(|_| {
        Error::new("The Recovery Kit was written, but it couldn't be read back from the USB key. Try another USB key")
    })?;
    if open(&back, passphrase)? != *invite {
        return Err(Error::new(
            "The Recovery Kit on the USB key doesn't match what was written. Try another USB key",
        ));
    }
    Ok(Saved { path, kept })
}

/// A file at `path` that is not this very kit (another home's kit, this home's kit of an
/// earlier pairing, or one with another passphrase) moved aside to a name of its own,
/// `<name>-kept-<day>[-<n>].kit`: a family finds out a kit is gone only in a disaster, so
/// none is ever written over. Its name still starts "nekoserver-recovery" and ends ".kit",
/// so a restore lists it (kits_on) with the "Saved:" line that names its nest. Only the same
/// invite under the same passphrase is replaced: that is the kit being saved again.
fn keep_other_kit(path: &Path, invite: &Invite, passphrase: &str) -> Result<Option<PathBuf>> {
    if std::fs::symlink_metadata(path).is_err() {
        return Ok(None);
    }
    let same = common::bytes(path, 65536)
        .ok()
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .is_some_and(|text| open(&text, passphrase).is_ok_and(|found| found == *invite));
    if same {
        return Ok(None);
    }
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let stem = name.strip_suffix(".kit").unwrap_or(&name);
    let day = chrono::Local::now().format("%Y-%m-%d");
    let aside = (1..1000)
        .map(|n| match n {
            1 => path.with_file_name(format!("{stem}-kept-{day}.kit")),
            n => path.with_file_name(format!("{stem}-kept-{day}-{n}.kit")),
        })
        .find(|aside| std::fs::symlink_metadata(aside).is_err())
        .ok_or_else(|| {
            Error::new(
                "The USB key already holds too many older Recovery Kits. Use another USB key",
            )
        })?;
    moved_aside(path, &aside).map_err(|e| {
        Error::new(&filled(
            "Nothing was written. The USB key already holds a different Recovery Kit, and NekoServer couldn't rename it to keep both. Use another USB key. The error: {error}",
            &[("error", &e)],
        ))
    })?;
    Ok(Some(aside))
}

/// `from` renamed to `aside`, never over a file there. A filesystem that does not take
/// the "never replace" flag (some FUSE ones answer EINVAL) gets a plain rename: `aside`
/// was just found free, and nothing else writes kits on the key meanwhile.
fn moved_aside(from: &Path, aside: &Path) -> std::io::Result<()> {
    match common::rename_noreplace(from, aside) {
        Ok(()) => Ok(()),
        Err(_)
            if std::fs::symlink_metadata(aside).is_err()
                && std::fs::symlink_metadata(from).is_ok() =>
        {
            std::fs::rename(from, aside)
        }
        Err(e) => Err(std::io::Error::other(e.to_string())),
    }
}

/// Write `data` to `path` on a USB key, whole or not at all (a new file renamed into
/// place). Not with common::atomic: most sticks are FAT or exFAT, where Linux refuses to
/// change a file's permissions (EPERM) unless they match how the stick was mounted, so
/// that write would fail there. The kit is encrypted, so the permissions the stick gives it
/// are fine; 0600 is asked for where the filesystem keeps it.
fn write_on_stick(path: &Path, data: &[u8]) -> Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    common::safe(path)?;
    let parent = path
        .parent()
        .ok_or_else(|| Error::new("The Recovery Kit has no folder to be saved in"))?;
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
        Error::new(&filled(
            "The Recovery Kit couldn't be saved on the USB key. The key may be full or read-only. The error: {error}",
            &[("error", &e)],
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
    let invite = open(&text, passphrase.trim_end_matches(['\n', '\r']))?;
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
                .find_map(|l| l.strip_prefix(SAVED_LABEL).map(str::trim_start))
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

    /// A kit as releases since 2.0.0-rc.1 save it, with the test invite `sample()`
    /// sealed with the passphrase "correct horse battery".
    const SAVED_KIT: &str = "NekoServer Recovery Kit 1
Saved: 2026-11-30 (nest: Gran)
U2FsdGVkX1+nnWHYUMsRVTh4r0RrAzj6QufaVLNdFw8cUhY0j/OCGUXEQeA8JuRd
+1WkeYuRY2Eu+/+wp9dMUk4mjEn0xfKJOaJbtcaFol4s3l8UffDcB48in907aq6t
NtRl5b9jOWVQIAzmlCAXGnnpr8hU2CBWFymsbE4yeRmvKdD0tV29gtS01I4ujfit
E1p8BLa90C+UJJF/dKGcNogwPmvmglI1zJtrra2rdLSMWsWkJ0pxU70vfHERYbVR
dwh5watdTg9nZIapJ+aYheKQP2dydVxq85Ju4p+m3oPC7zToo5VvozJL2Wog7olm
QHEhYMIjDLx5hK1PrxPoluyhK9gryD2hH+v3BSLQsi+O6lr6a55S01LTWi5mPl27
0LZ5MAuwCnm7/DfpWGq3veXNvfwbD+2ZZk9MUslS2eO36TY57lmgx3Q33dn8URRC
";

    /// The kit's first line and its "Saved:" label are a file format: their bytes never
    /// change, and a kit saved by an earlier release still opens.
    #[test]
    fn the_kit_format_is_pinned_and_an_earlier_kit_opens() {
        assert_eq!(FIRST_LINE.as_bytes(), b"NekoServer Recovery Kit 1");
        assert_eq!(SAVED_LABEL.as_bytes(), b"Saved:");
        if !openssl_here() {
            return;
        }
        assert_eq!(open(SAVED_KIT, "correct horse battery").unwrap(), sample());
        let text = seal(&sample(), "correct horse battery").unwrap();
        let mut lines = text.lines();
        assert_eq!(lines.next(), Some(FIRST_LINE));
        let saved = lines.next().unwrap();
        assert!(
            saved.starts_with("Saved: ") && saved.ends_with(" (nest: Gran)"),
            "{saved}"
        );
    }

    #[test]
    fn a_kit_opens_with_its_passphrase_only() {
        if !openssl_here() {
            return;
        }
        let text = seal(&sample(), "correct horse battery").unwrap();
        assert!(text.starts_with(FIRST_LINE));
        assert!(!text.contains(&"k".repeat(40)) && !text.contains("NEST1-"));
        assert_eq!(open(&text, "correct horse battery").unwrap(), sample());
        assert!(open(&text, "wrong horse battery").is_err());
        assert!(open("hello", "correct horse battery").is_err());
        assert!(open(&text, "correct horse battery\nmore").is_err());
    }

    /// The passphrase reaches OpenSSL as the first line of its standard input: not on its
    /// command line, and not in a file (a crash would leave one behind in /tmp).
    #[test]
    fn the_passphrase_goes_to_openssl_through_a_pipe() {
        use std::os::unix::fs::PermissionsExt;
        let dir = crate::testkit::temp_dir().join(format!("nest-kit-pipe-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        // A stand-in OpenSSL that keeps what it was given and answers "opened".
        let fake = dir.join("openssl");
        let script = format!(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > '{0}/args'\ncat > '{0}/stdin'\nls -A '{1}' > '{0}/temp-listing'\nprintf opened\n",
            dir.display(),
            crate::testkit::temp_dir().display()
        );
        std::fs::write(&fake, script).unwrap();
        std::fs::set_permissions(&fake, std::fs::Permissions::from_mode(0o700)).unwrap();
        // Made up at run time: a test value, not a credential.
        let passphrase = format!("kit test {} {}", std::process::id(), "z".repeat(12));
        let out = run_openssl(&fake.to_string_lossy(), &["-d"], b"the kit", &passphrase).unwrap();
        assert_eq!(out, b"opened");
        let args = std::fs::read_to_string(dir.join("args")).unwrap();
        assert!(args.ends_with("-d\n-pass\nstdin\n"), "{args}");
        assert!(
            !args.contains(&passphrase) && !args.contains("file:"),
            "{args}"
        );
        let given = std::fs::read(dir.join("stdin")).unwrap();
        assert_eq!(given, format!("{passphrase}\nthe kit").into_bytes());
        // While OpenSSL ran, no passphrase file was in the temporary folder.
        let listing = std::fs::read_to_string(dir.join("temp-listing")).unwrap();
        assert!(
            !listing.lines().any(|name| name.starts_with(".kit-pass")),
            "{listing}"
        );
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_kit_is_written_and_read_back() {
        if !openssl_here() {
            return;
        }
        let stick = crate::testkit::temp_dir().join(format!("nest-kit-{}", std::process::id()));
        std::fs::create_dir_all(&stick).unwrap();
        let path = save(&sample(), "", "correct horse battery", &stick)
            .unwrap()
            .path;
        assert_eq!(path, stick.join("nekoserver-recovery.kit"));
        let leftovers: Vec<_> = std::fs::read_dir(&stick).unwrap().flatten().collect();
        assert_eq!(leftovers.len(), 1, "only the kit is left on the stick");
        // The second nest's kit goes beside the first one's, not over it ("-" sorts before ".").
        let second = save(&sample(), "n2", "correct horse battery", &stick)
            .unwrap()
            .path;
        assert_eq!(kits_on(&stick), [second, path]);
        std::fs::remove_dir_all(&stick).unwrap();
    }

    /// A kit already on the key under the same name (another home's, or this home's for an
    /// earlier pairing) is never written over: it is kept beside the new one, where a
    /// restore still finds it. This home's very kit saved again replaces itself.
    #[test]
    fn a_different_kit_already_on_the_key_is_kept() {
        if !openssl_here() {
            return;
        }
        let stick =
            crate::testkit::temp_dir().join(format!("nest-kit-kept-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&stick);
        std::fs::create_dir_all(&stick).unwrap();
        let mut other = sample();
        other.user = "nest-aunt7may".into();
        other.from = "Aunt May".into();
        let theirs = save(&other, "", "their very own passphrase", &stick)
            .unwrap()
            .path;
        let before = std::fs::read(&theirs).unwrap();
        let saved = save(&sample(), "", "correct horse battery", &stick).unwrap();
        let day = chrono::Local::now().format("%Y-%m-%d");
        let kept = stick.join(format!("nekoserver-recovery-kept-{day}.kit"));
        assert_eq!(saved.kept.as_deref(), Some(kept.as_path()));
        let kits = kits_on(&stick);
        assert_eq!(kits.len(), 2, "{kits:?}");
        assert!(kits.iter().any(|k| std::fs::read(k).unwrap() == before));
        assert_eq!(
            open(
                &std::fs::read_to_string(stick.join(file_name(""))).unwrap(),
                "correct horse battery"
            )
            .unwrap(),
            sample()
        );
        // The same kit with the same passphrase again: nothing more is kept.
        let again = save(&sample(), "", "correct horse battery", &stick).unwrap();
        assert!(again.kept.is_none());
        assert_eq!(kits_on(&stick).len(), 2);
        // With another passphrase it can't be told from another kit: that one is kept too.
        let other_words = save(&sample(), "", "another long passphrase", &stick).unwrap();
        let second = stick.join(format!("nekoserver-recovery-kept-{day}-2.kit"));
        assert_eq!(other_words.kept.as_deref(), Some(second.as_path()));
        assert_eq!(kits_on(&stick).len(), 3);
        std::fs::remove_dir_all(&stick).unwrap();
    }
}
