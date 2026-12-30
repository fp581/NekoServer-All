//! The weekly USB copy's copy of the app settings. The apps' own settings (Jellyfin's
//! users and what was watched, Sonarr, Radarr, Seerr...) are backed up nightly to the HDD
//! only, so with the SSD and the HDD both lost they would be gone, though the USB drive
//! brings back the photos, Nextcloud and the password list. So the newest finished nightly
//! app backup goes onto the USB drive too, after everything else.
//!
//! App settings hold the apps' API keys and password hashes, and the USB drive is the
//! backup that leaves the house. So the copy is sealed for the backup key, as the password
//! list on the drive is: only the backup password chosen during setup opens it (the
//! recovery menu's "App settings, from a nightly backup" asks for it).
//!
//! On the drive, `app-settings/<snapshot>/`:
//! - `settings.tar.enc`: the nightly snapshot (its manifest and its files) as one tar
//!   archive, encrypted (AES-256, `openssl enc`) with a random password made for this copy;
//! - `archive-key.cms`: that password, sealed for the backup certificate (`openssl cms`);
//! - the backup key and its certificate (the key locked by the backup password), so a new
//!   server opens the copy with the old backup password;
//! - `manifest.json`: which snapshot it is, when it was made, each file's checksum.
//!
//! A copy is made in `.<snapshot>.partial` and checked: the archive is read back from the
//! drive and decrypted, and must give the very bytes that were archived. Only then is it
//! put in place, and only then is the copy before it removed.
use crate::common::{self, Error, Result};
use crate::words::{counted, filled, listed, Forms, How, Technical};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::fs;
use std::io::{Read, Write};
use std::path::Path;
use std::process::{Command, Stdio};

/// The folder on the USB drive.
pub(crate) const FOLDER: &str = "app-settings";
pub(crate) const FORMAT: &str = "neko-usb-app-settings-v1";
const ARCHIVE: &str = "settings.tar.enc";
const ARCHIVE_KEY: &str = "archive-key.cms";
/// The nightly app backups on the HDD.
const NIGHTLY: &str = "backups/media-applications";
/// The snapshot set aside for a copy at work, in `NIGHTLY` (see set_aside).
const ASIDE: &str = ".usb-copy";
/// The nightly app backup's settings, with the media apps it backs up (app_backup.py).
const APP_GUARD: &str = "/etc/nekoserver-backups/applications.json";
/// Room kept free on the drive beyond the archive (its size is the snapshot's files and
/// tar's headers; encryption adds a few bytes).
const SPARE: u128 = 64 << 20;
/// How the archive's password makes its key (`openssl enc`): the same on both sides.
pub(crate) const ENC_ARGS: [&str; 5] = ["-aes-256-ctr", "-pbkdf2", "-iter", "100000", "-salt"];

/// Copy the newest finished nightly app backup on `media` onto the mounted USB drive
/// `usb`, sealed for the backup key in `key_dir`; the archive's password is kept in a
/// private folder on the SSD (`data`) while it is used. Some(words) when the copy is
/// incomplete for it: no backup password yet, no room, a damaged nightly backup, or a
/// newest one so old that the nightly app backup has stopped working.
pub(crate) fn copy_newest(
    media: &Path,
    usb: &Path,
    key_dir: &Path,
    data: &Path,
) -> Result<Option<String>> {
    let scratch = data.join("backups/maintenance-work");
    let problem = copy_newest_with(media, usb, key_dir, &scratch, &common::free_bytes)?;
    Ok(problem.or(stale(
        &media.join(NIGHTLY),
        Path::new(APP_GUARD),
        &data.join("reports/jobs/applications.json"),
        common::now(),
    )?))
}

/// Some(words) when the newest nightly app backup in `nightly` is older than
/// `backup::DUMP_STALE_DAYS`, so the drive holds app settings that old. Never once the
/// nightly app backup's settings (`guard`) list no media apps: the apps were switched
/// off, so no new backups come and the old ones stay by design. Nor until the nightly app
/// backup has run (its `report` written) since those settings last changed: with the apps
/// just added back, it has had no chance to make a new one yet.
fn stale(nightly: &Path, guard: &Path, report: &Path, now: f64) -> Result<Option<String>> {
    let apps = common::json(guard, 64000)["media"]["services"]
        .as_array()
        .is_some_and(|apps| !apps.is_empty());
    let Some(name) = newest(nightly)?.filter(|_| apps) else {
        return Ok(None);
    };
    let days = (now - micros(&name).unwrap_or(0) as f64 / 1e6) / 86400.0;
    let modified = |path| crate::collect::modified_at(path).unwrap_or(0.0);
    let tried = modified(report) > modified(guard);
    Ok((days > crate::backup::DUMP_STALE_DAYS && tried).then(|| {
        counted(
            days as u64,
            &Forms::new(
                "The newest nightly app backup is from {day} ({count} day ago), so the app settings on the USB backup drive are that old too. The nightly app backup hasn't completed since then",
                "The newest nightly app backup is from {day} ({count} days ago), so the app settings on the USB backup drive are that old too. The nightly app backup hasn't completed since then",
            ),
            &[("day", &day(&name))],
        )
    }))
}

/// `copy_newest`, with `free` giving the bytes free on the drive that holds a folder.
fn copy_newest_with(
    media: &Path,
    usb: &Path,
    key_dir: &Path,
    scratch: &Path,
    free: &dyn Fn(&Path) -> Result<u128>,
) -> Result<Option<String>> {
    let nightly = media.join(NIGHTLY);
    let Some(name) = newest(&nightly)? else {
        println!("USB copy: there is no nightly backup of the app settings on the media drive yet, so none was copied. A later weekly copy takes it.");
        return Ok(None);
    };
    let folder = usb.join(FOLDER);
    if copied(&folder.join(&name), &name) {
        println!(
            "{}",
            filled(
                "USB copy: the app settings of {day} are already on the USB backup drive.",
                &[("day", &day(&name))]
            )
        );
        return Ok(None);
    }
    if !crate::maintenance::secrets_key_ready(key_dir) {
        return Ok(Some(NO_KEY.to_string()));
    }
    let snapshot = nightly.join(&name);
    let manifest = common::json(&snapshot.join("manifest.json"), 128_000_000);
    let size: u128 = manifest["files"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|r| r["size"].as_u64().unwrap_or(0) as u128 + 1024)
        .sum();
    common::directory(&folder, 0o700)?;
    clear_partials(&folder)?;
    let mut free = free(&folder)?;
    // The copy before is removed once the new one is checked; when only removing it first
    // makes room, it goes first, and the drive holds no app settings for the copy's time.
    let before = may_go(&folder, previous(&folder, &name, key_dir)?);
    let old: u128 = before
        .iter()
        .map(|copy| crate::backup::tree_bytes(copy))
        .sum();
    let removed_first = free < size + SPARE && free + old >= size + SPARE;
    if removed_first {
        println!("USB copy: the earlier copy of the app settings is deleted first, to make room for the new one.");
        remove(&before)?;
        free += old;
    }
    if free < size + SPARE {
        return Ok(Some(filled(
            "The app settings did not fit on the USB backup drive. They need {needed}, and {free} is free. Your photos and other backups were copied first. Use a bigger USB drive, or make room on this one, and the next weekly copy takes the app settings too",
            &[
                ("needed", &size_said(size + SPARE)),
                ("free", &size_said(free)),
            ],
        )));
    }
    let partial = folder.join(format!(".{name}.partial"));
    common::directory(&partial, 0o700)?;
    let made = set_aside(&nightly, &name)
        .and_then(|aside| {
            let sealed = seal(&aside, &name, &partial, key_dir, scratch);
            let _ = fs::remove_dir_all(&aside);
            sealed
        })
        .and_then(|()| Ok(fs::rename(&partial, folder.join(&name))?));
    if let Err(e) = made {
        let _ = fs::remove_dir_all(&partial);
        if removed_first {
            let said = filled(
                "{error}. The earlier copy was deleted to make room, so the USB backup drive holds no app settings now",
                &[("error", &e)],
            );
            return Err(Error::new(&said));
        }
        return Err(e);
    }
    fs::File::open(&folder)?.sync_all()?;
    // Only now that the new copy is in place and checked: the one before it goes.
    remove(&may_go(&folder, previous(&folder, &name, key_dir)?))?;
    println!("{}", filled(
        "USB copy: the encrypted app settings of {day} are on the USB backup drive. To open them, choose \"App settings, from a nightly backup\" in the recovery menu and type the backup password.",
        &[("day", &day(&name))],
    ));
    Ok(None)
}

/// A hard-linked copy of the nightly snapshot `name`, `<nightly>/.usb-copy`, that the
/// USB copy reads: the nightly app backup can remove the snapshot meanwhile (keeping one,
/// it does so each night) and every file stays, with no lock held while a slow or hung
/// USB drive or NAS is written. Its files are the snapshot's own, so it takes no room.
fn set_aside(nightly: &Path, name: &str) -> Result<std::path::PathBuf> {
    let (from, aside) = (nightly.join(name), nightly.join(ASIDE));
    if fs::symlink_metadata(&aside).is_ok() {
        fs::remove_dir_all(common::safe(&aside)?)?;
    }
    let (from_said, aside_said) = (from.to_string_lossy(), aside.to_string_lossy());
    let args = ["cp", "--archive", "--link", "--", &from_said, &aside_said];
    let (code, _) = common::command(&args, 3600)?;
    // The nightly pruning renames a snapshot away before it removes any of its files:
    // still in place once every file is linked, the copy holds them all.
    if code != 0 || !from.is_dir() {
        let _ = fs::remove_dir_all(&aside);
        return Err(common::failed(
            &args,
            code,
            "NekoServer couldn't set the newest nightly app backup aside to copy it. The nightly app backup may have deleted it in the meantime. The next weekly copy takes the newer one",
        ));
    }
    Ok(aside)
}

/// Remove the snapshot a weekly copy cut off part-way left set aside in `nightly`: the
/// nightly pruning neither counts nor removes it, so it would hold a whole snapshot's
/// room on the HDD for good. Left alone while a copy holds the USB drive's `lock`.
pub(crate) fn clear_aside(nightly: &Path, lock: &Path) -> Result<()> {
    let aside = nightly.join(ASIDE);
    if fs::symlink_metadata(&aside).is_err() {
        return Ok(());
    }
    let Ok(_no_copy) = common::lock(lock) else {
        return Ok(());
    };
    fs::remove_dir_all(common::safe(&aside)?)?;
    println!("Deleted the app backup that a cut-off weekly USB copy had set aside.");
    Ok(())
}

/// This server's earlier copies in `folder`, other than the one of snapshot `name`: only
/// these are ever removed. A copy is this server's when its folder is named as a nightly
/// snapshot, its manifest is of this copy's format and names that snapshot, and it is
/// sealed for this server's own backup certificate (`key_dir`). Anything else there (a
/// folder the owner keeps, a copy another NekoServer made on this drive or share) stays,
/// and is said once each run.
fn previous(folder: &Path, name: &str, key_dir: &Path) -> Result<Vec<std::path::PathBuf>> {
    let pattern = regex::Regex::new(r"^snapshot-[0-9]+-[0-9]+$").unwrap();
    let own_cert = common::digest(&key_dir.join(crate::maintenance::SECRETS_CERT)).ok();
    let (mut copies, mut others) = (vec![], vec![]);
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let found = entry.file_name().to_string_lossy().to_string();
        // Half-made copies are clear_partials' to judge; the new copy is kept.
        if found == name || (found.starts_with('.') && found.ends_with(".partial")) {
            continue;
        }
        let manifest = common::json(&entry.path().join("manifest.json"), 64000);
        let ours = entry.file_type()?.is_dir()
            && pattern.is_match(&found)
            && manifest["format"] == FORMAT
            && manifest["snapshot"] == found.as_str()
            && own_cert.is_some()
            && manifest["sha256"]["secrets_cert"].as_str() == own_cert.as_deref();
        match ours {
            true => copies.push(entry.path()),
            false => others.push(found),
        }
    }
    if !others.is_empty() {
        others.sort();
        println!("{}", filled(
            "USB copy: these files in {folder} are not this server's app settings, so they were left as they are: {files}",
            &[
                ("folder", &Technical(folder.display())),
                ("files", &Technical(listed(others.iter(), How::And))),
            ],
        ));
    }
    Ok(copies)
}
/// Of the earlier copies in `folder`, those that may go: never one of app settings from
/// before the apps drive was replaced (origin.rs). A new drive's first weekly copy holds
/// fresh, empty apps; the copy before it may be the only good app settings left.
fn may_go(folder: &Path, copies: Vec<std::path::PathBuf>) -> Vec<std::path::PathBuf> {
    let Some(held) = crate::origin::job("apps") else {
        return copies;
    };
    let found = copies
        .iter()
        .map(|copy| {
            let name = copy
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_string();
            let made = micros(&name).unwrap_or(0) as f64 / 1e6;
            (name, common::json(&copy.join("manifest.json"), 64000), made)
        })
        .collect();
    let free = held.sort_out(folder, found);
    copies
        .into_iter()
        .filter(|copy| free.iter().any(|name| copy.ends_with(name)))
        .collect()
}

fn remove(copies: &[std::path::PathBuf]) -> Result<()> {
    for copy in copies {
        fs::remove_dir_all(common::safe(copy)?)?;
    }
    Ok(())
}

pub(crate) const NO_KEY: &str = "The app settings were not copied to the USB backup drive, because there is no backup password yet to protect them. They hold the apps' keys. Run setup again to choose a password: sudo bash install.sh";

/// A size in plain words.
pub(crate) fn size_said(bytes: u128) -> String {
    crate::nest::size_words(u64::try_from(bytes).unwrap_or(u64::MAX))
}

/// The newest complete nightly snapshot's name (never one still being written: those
/// are `.snapshot-….partial` until they are finished).
fn newest(nightly: &Path) -> Result<Option<String>> {
    // Sorted oldest first; one made while the clock was ahead sorts as the oldest.
    Ok(common::complete_snapshots(nightly)?
        .into_iter()
        .map(|(_, name)| name)
        .next_back())
}

/// The day a snapshot `snapshot-<microseconds>-<pid>` was made, for the report.
fn day(name: &str) -> String {
    micros(name)
        .and_then(chrono::DateTime::from_timestamp_micros)
        .map(|d| d.format("%Y-%m-%d").to_string())
        .unwrap_or_else(|| name.to_string())
}

/// When a snapshot `snapshot-<microseconds>-<pid>` was made, in microseconds since 1970.
fn micros(name: &str) -> Option<i64> {
    name.split('-').nth(1)?.parse().ok()
}

/// `copy` is a finished copy of snapshot `name` whose files match their checksums.
fn copied(copy: &Path, name: &str) -> bool {
    let manifest = common::json(&copy.join("manifest.json"), 64000);
    manifest["format"] == FORMAT
        && manifest["snapshot"] == name
        && files().iter().all(|(key, file)| {
            manifest["sha256"][key]
                .as_str()
                .is_some_and(|sum| common::digest(&copy.join(file)).is_ok_and(|d| d == sum))
        })
}

/// The files of a copy, by the key their checksum has in its manifest.
fn files() -> [(&'static str, &'static str); 4] {
    [
        ("archive", ARCHIVE),
        ("archive_key", ARCHIVE_KEY),
        ("secrets_key", crate::maintenance::SECRETS_KEY),
        ("secrets_cert", crate::maintenance::SECRETS_CERT),
    ]
}

/// Half-made copies of runs that were cut off: `.<snapshot>.partial`, as a copy names
/// the folder it makes, and nothing else.
fn clear_partials(folder: &Path) -> Result<()> {
    let pattern = regex::Regex::new(r"^\.snapshot-[0-9]+-[0-9]+\.partial$").unwrap();
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        if pattern.is_match(&name) && entry.file_type()?.is_dir() {
            fs::remove_dir_all(common::safe(&entry.path())?)?;
        }
    }
    Ok(())
}

/// The sealed copy of `snapshot` in `into`, checked.
fn seal(snapshot: &Path, name: &str, into: &Path, key_dir: &Path, scratch: &Path) -> Result<()> {
    let (key, cert) = crate::maintenance::key_pair(
        &key_dir.join(crate::maintenance::SECRETS_KEY),
        &key_dir.join(crate::maintenance::SECRETS_CERT),
    )?;
    common::atomic(&into.join(crate::maintenance::SECRETS_KEY), &key, 0o600)?;
    common::atomic(&into.join(crate::maintenance::SECRETS_CERT), &cert, 0o600)?;
    // The archive's password: 32 random bytes, written as hex for openssl, kept on the SSD
    // only while it is used.
    let password = crate::control::random_hex(32)?;
    common::directory(scratch, 0o700)?;
    let pass_file = scratch.join(format!("usb-app-settings-{}.pass", std::process::id()));
    common::atomic(&pass_file, password.as_bytes(), 0o600)?;
    let result = (|| {
        sealed_for(
            &password,
            &into.join(crate::maintenance::SECRETS_CERT),
            &into.join(ARCHIVE_KEY),
        )?;
        let archived = encrypt(snapshot, &into.join(ARCHIVE), &pass_file)?;
        let mut sums = json!({});
        for (key, file) in files() {
            sums[key] = json!(common::digest_landed(&into.join(file))?);
        }
        // Read back from the drive and decrypted: the bytes that were archived.
        if decrypted_digest(&into.join(ARCHIVE), &pass_file)? != archived {
            return Err(Error::new(
                "The copy of the app settings on the USB backup drive didn't match when it was read back, so it was deleted. The drive or its cable may be failing",
            ));
        }
        let nightly = common::json(&snapshot.join("manifest.json"), 128_000_000);
        // Which apps drive the settings came from travels with them (origin.rs), and the
        // server's release channel, for a rebuilt server (release_channel.py).
        common::atomic_json(
            &into.join("manifest.json"),
            &json!({"format": FORMAT, "snapshot": name, "created_at": nightly["created_at"],
                "sha256": sums, "origin": nightly["origin"],
                "release_channel": nightly["release_channel"]}),
        )?;
        fs::File::open(into)?.sync_all()?;
        Ok(())
    })();
    let _ = fs::remove_file(&pass_file);
    result
}

/// `password` sealed for the certificate `cert` into `output` (openssl cms).
fn sealed_for(password: &str, cert: &Path, output: &Path) -> Result<()> {
    let mut child = Command::new("openssl")
        .args([
            "cms", "-encrypt", "-binary", "-aes256", "-outform", "DER", "-out",
        ])
        .arg(output)
        .arg(cert)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| common::not_started(e, "openssl"))?;
    child
        .stdin
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't use OpenSSL to encrypt the app settings"))?
        .write_all(password.as_bytes())?;
    if !child.wait()?.success() {
        return Err(Error::new(
            "NekoServer couldn't encrypt the copy of the app settings with the backup password",
        ));
    }
    Ok(())
}

/// The tar archive of `snapshot` (its manifest and payload), encrypted into `output`;
/// returns the archive's checksum before encryption.
fn encrypt(snapshot: &Path, output: &Path, pass_file: &Path) -> Result<String> {
    let mut tar = Command::new("tar")
        .args(["--create", "--file", "-", "--numeric-owner", "-C"])
        .arg(snapshot)
        .args(["--", "manifest.json", "payload"])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| common::not_started(e, "tar"))?;
    let mut enc = Command::new("openssl")
        .arg("enc")
        .args(ENC_ARGS)
        .arg("-pass")
        .arg(format!("file:{}", pass_file.display()))
        .arg("-out")
        .arg(output)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| common::not_started(e, "openssl"))?;
    let mut from = tar
        .stdout
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't pack the app settings"))?;
    let mut to = enc
        .stdin
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't use OpenSSL to encrypt the app settings"))?;
    let mut hash = Sha256::new();
    let mut buffer = vec![0u8; 1 << 20];
    let streamed = (|| -> Result<()> {
        loop {
            let n = from.read(&mut buffer)?;
            if n == 0 {
                return Ok(());
            }
            hash.update(&buffer[..n]);
            to.write_all(&buffer[..n])?;
        }
    })();
    // Both pipe ends close first: when openssl stopped early, tar then ends instead of
    // blocking for ever on a pipe that nothing reads.
    drop((from, to));
    let (archived, encrypted) = (tar.wait()?, enc.wait()?);
    streamed?;
    if !archived.success() || !encrypted.success() {
        return Err(Error::new(
            "NekoServer couldn't write the copy of the app settings to the USB backup drive",
        ));
    }
    fs::File::open(output)?.sync_all()?;
    Ok(format!("{:x}", hash.finalize()))
}

/// The checksum of what `archive` decrypts to.
fn decrypted_digest(archive: &Path, pass_file: &Path) -> Result<String> {
    let mut dec = Command::new("openssl")
        .args(["enc", "-d"])
        .args(ENC_ARGS)
        .arg("-pass")
        .arg(format!("file:{}", pass_file.display()))
        .arg("-in")
        .arg(archive)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| common::not_started(e, "openssl"))?;
    let mut from = dec.stdout.take().ok_or_else(|| {
        Error::new("NekoServer couldn't read back the copy of the app settings with OpenSSL")
    })?;
    let mut hash = Sha256::new();
    let mut buffer = vec![0u8; 1 << 20];
    loop {
        let n = from.read(&mut buffer)?;
        if n == 0 {
            break;
        }
        hash.update(&buffer[..n]);
    }
    if !dec.wait()?.success() {
        return Ok(String::new());
    }
    Ok(format!("{:x}", hash.finalize()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt};

    const PASSWORD: &str = "the backup password";

    #[test]
    fn encrypt_ends_when_the_drive_fails_mid_copy() {
        let root = scratch("enc-fails");
        let snap = root.join("snap");
        write(&snap.join("manifest.json"), b"{}");
        write(&snap.join("payload/big"), &vec![7u8; 8 << 20]);
        write(&root.join("pass"), PASSWORD.as_bytes());
        // openssl cannot open its output, so it stops while tar still has data.
        let output = root.join("missing/settings.tar.enc");
        let (done, ended) = std::sync::mpsc::channel();
        let (s, p) = (snap.clone(), root.join("pass"));
        std::thread::spawn(move || done.send(encrypt(&s, &output, &p).is_err()));
        let failed = ended.recv_timeout(std::time::Duration::from_secs(30));
        assert_eq!(failed, Ok(true));
    }

    fn scratch(name: &str) -> std::path::PathBuf {
        let root =
            crate::testkit::temp_dir().join(format!("neko-usb-apps-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        root
    }
    fn private(dir: &Path) {
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(dir)
            .unwrap();
        fs::set_permissions(dir, fs::Permissions::from_mode(0o700)).unwrap();
    }
    fn write(path: &Path, body: &[u8]) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, body).unwrap();
    }
    fn names(folder: &Path) -> Vec<String> {
        let mut names: Vec<String> = fs::read_dir(folder)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .collect();
        names.sort();
        names
    }
    /// A finished nightly snapshot `name` on the HDD under `media`, whose Jellyfin
    /// settings hold `secret`.
    fn nightly(media: &Path, name: &str, secret: &str) -> std::path::PathBuf {
        let snap = media.join(NIGHTLY).join(name);
        private(&snap);
        let config = format!("<ApiKey>{secret}</ApiKey>");
        write(
            &snap.join("payload/appdata/jellyfin/config/system.xml"),
            config.as_bytes(),
        );
        write(
            &snap.join("payload/compose/docker-compose.yml"),
            b"services: {}\n",
        );
        let manifest = json!({"format": "neko-media-snapshot-v1", "created_at": 1_700_000_000.0,
            "files": [{"path": "appdata/jellyfin/config/system.xml", "kind": "file", "size": config.len()}]});
        write(&snap.join("manifest.json"), manifest.to_string().as_bytes());
        snap
    }
    fn keys(root: &Path) -> std::path::PathBuf {
        let keys = root.join("keys");
        private(&keys);
        crate::maintenance::tests::backup_key(&keys, PASSWORD);
        keys
    }
    fn plenty(_: &Path) -> Result<u128> {
        Ok(1 << 40)
    }
    fn run(cmd: &mut Command) -> Vec<u8> {
        let out = cmd.output().unwrap();
        assert!(
            out.status.success(),
            "{cmd:?}: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        out.stdout
    }
    /// What the copy `copy` opens to with the backup password, unpacked in `into`, as a
    /// new server would: only the files on the USB drive and the password are used.
    fn opened(copy: &Path, into: &Path) {
        let password = run(Command::new("openssl")
            .args(["cms", "-decrypt", "-binary", "-inform", "DER", "-in"])
            .arg(copy.join(ARCHIVE_KEY))
            .arg("-inkey")
            .arg(copy.join(crate::maintenance::SECRETS_KEY))
            .args(["-passin", &format!("pass:{PASSWORD}")]));
        let pass_file = into.with_extension("pass");
        fs::write(&pass_file, &password).unwrap();
        fs::create_dir_all(into).unwrap();
        let tar = into.with_extension("tar");
        run(Command::new("openssl")
            .args(["enc", "-d"])
            .args(ENC_ARGS)
            .arg("-pass")
            .arg(format!("file:{}", pass_file.display()))
            .arg("-in")
            .arg(copy.join(ARCHIVE))
            .arg("-out")
            .arg(&tar));
        run(Command::new("tar").arg("-xf").arg(&tar).arg("-C").arg(into));
    }

    /// The newest finished nightly backup goes onto the drive, sealed: the apps' keys are
    /// not readable on it, and the backup password opens the very files of the snapshot.
    /// One still being written is never taken.
    #[test]
    fn the_newest_app_backup_goes_onto_the_usb_drive_sealed_for_the_backup_key() {
        let root = scratch("sealed");
        let (media, usb, work) = (root.join("hdd"), root.join("usb"), root.join("work"));
        let keys = keys(&root);
        nightly(&media, "snapshot-1700000000000000-1", "old-key");
        let newest = nightly(
            &media,
            "snapshot-1700086400000000-2",
            "jellyfin-api-key-123",
        );
        // Newer, but still being written.
        write(
            &media
                .join(NIGHTLY)
                .join(".snapshot-1700172800000000-3.partial/payload/x"),
            b"half",
        );
        assert_eq!(
            copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap(),
            None
        );
        let copy = usb.join(FOLDER).join("snapshot-1700086400000000-2");
        assert_eq!(names(&usb.join(FOLDER)), ["snapshot-1700086400000000-2"]);
        assert!(!media.join(NIGHTLY).join(ASIDE).exists());
        for entry in fs::read_dir(&copy).unwrap() {
            let body = fs::read(entry.unwrap().path()).unwrap();
            assert!(!String::from_utf8_lossy(&body).contains("jellyfin-api-key-123"));
        }
        let manifest = common::json(&copy.join("manifest.json"), 64000);
        assert_eq!(manifest["format"], FORMAT);
        assert_eq!(manifest["snapshot"], "snapshot-1700086400000000-2");
        assert!(copied(&copy, "snapshot-1700086400000000-2"));
        let back = root.join("opened");
        opened(&copy, &back);
        for file in [
            "manifest.json",
            "payload/appdata/jellyfin/config/system.xml",
            "payload/compose/docker-compose.yml",
        ] {
            assert_eq!(
                fs::read(back.join(file)).unwrap(),
                fs::read(newest.join(file)).unwrap(),
                "{file}"
            );
        }
        // Nothing of the archive's password is left behind on the SSD.
        assert_eq!(names(&work), Vec::<String>::new());
        // The next week, the same backup: nothing is written again.
        let before = fs::metadata(copy.join(ARCHIVE))
            .unwrap()
            .modified()
            .unwrap();
        assert_eq!(
            copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap(),
            None
        );
        assert_eq!(
            fs::metadata(copy.join(ARCHIVE))
                .unwrap()
                .modified()
                .unwrap(),
            before
        );
        let _ = fs::remove_dir_all(root);
    }

    /// The copy before is removed only once the new one is in place and checked: a copy
    /// that fails leaves the old one whole, and no half-made folder.
    #[test]
    fn the_previous_copy_stays_until_the_new_one_is_checked() {
        let root = scratch("replace");
        let (media, usb, work) = (root.join("hdd"), root.join("usb"), root.join("work"));
        let keys = keys(&root);
        nightly(&media, "snapshot-1700000000000000-1", "first");
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        let first = usb.join(FOLDER).join("snapshot-1700000000000000-1");
        assert!(copied(&first, "snapshot-1700000000000000-1"));
        nightly(&media, "snapshot-1700086400000000-2", "second");
        // A certificate that can't seal anything: the new copy fails.
        let cert = keys.join(crate::maintenance::SECRETS_CERT);
        let good = fs::read(&cert).unwrap();
        fs::write(&cert, b"not a certificate").unwrap();
        assert!(copy_newest_with(&media, &usb, &keys, &work, &plenty).is_err());
        assert_eq!(names(&usb.join(FOLDER)), ["snapshot-1700000000000000-1"]);
        assert!(copied(&first, "snapshot-1700000000000000-1"));
        fs::write(&cert, good).unwrap();
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        assert_eq!(names(&usb.join(FOLDER)), ["snapshot-1700086400000000-2"]);
        let _ = fs::remove_dir_all(root);
    }

    /// After a new apps drive, the weekly copy takes the new drive's fresh, empty app
    /// settings, but never removes the copy of the settings from before (rc.12 replaced
    /// it on the first Sunday), not even to make room. Once the owner restored from it or
    /// said it may go, the copy before goes as usual.
    #[test]
    fn the_copy_from_before_a_new_apps_drive_stays() {
        let root = scratch("new-drive");
        let (media, usb, work) = (root.join("hdd"), root.join("usb"), root.join("work"));
        let data = root.join("ssd");
        fs::create_dir_all(data.join("installer")).unwrap();
        let keys = keys(&root);
        let stamped = |name: &str, secret: &str, origin: &str| {
            let snap = nightly(&media, name, secret);
            let mut manifest = common::json(&snap.join("manifest.json"), 64000);
            manifest["origin"] = json!(origin);
            write(&snap.join("manifest.json"), manifest.to_string().as_bytes());
        };
        let good = "snapshot-1700000000000000-1";
        let old = crate::origin::tests::as_drive(&data, 'a');
        stamped(good, "the family's settings", &old);
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        let new = crate::origin::tests::as_drive(&data, 'b');
        for (name, _) in [
            ("snapshot-1700604800000000-2", 0),
            ("snapshot-1701209600000000-3", 1),
        ] {
            stamped(name, "empty", &new);
            copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        }
        assert_eq!(
            names(&usb.join(FOLDER)),
            [good, "snapshot-1701209600000000-3"]
        );
        // A full drive: the one from before is not removed for room.
        stamped("snapshot-1701814400000000-4", "empty", &new);
        let full = |_: &Path| Ok(0);
        let said = copy_newest_with(&media, &usb, &keys, &work, &full)
            .unwrap()
            .unwrap();
        assert!(said.contains("did not fit"), "{said}");
        assert!(copied(&usb.join(FOLDER).join(good), good));
        crate::origin::release(&data, "apps", &[old]).unwrap();
        crate::origin::tests::as_drive(&data, 'b');
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        assert_eq!(names(&usb.join(FOLDER)), ["snapshot-1701814400000000-4"]);
        let _ = crate::origin::taken();
        let _ = fs::remove_dir_all(root);
    }

    /// Only this server's own earlier copies are removed: a folder the owner keeps in
    /// app-settings, one named like a copy but without a copy's manifest, and a copy that
    /// another server sealed for its own backup key all stay.
    #[test]
    fn only_this_servers_own_earlier_copies_are_removed() {
        let root = scratch("foreign");
        let (media, usb, work) = (root.join("hdd"), root.join("usb"), root.join("work"));
        let keys = keys(&root);
        let folder = usb.join(FOLDER);
        write(&folder.join("my-old-settings/notes.txt"), b"mine");
        write(
            &folder.join("snapshot-1600000000000000-9/notes.txt"),
            b"no manifest",
        );
        // Another server's copy: the right format, sealed for another backup key.
        nightly(&media, "snapshot-1650000000000000-4", "theirs");
        let other_keys = root.join("other-keys");
        private(&other_keys);
        crate::maintenance::tests::backup_key(&other_keys, "another password");
        copy_newest_with(&media, &usb, &other_keys, &work, &plenty).unwrap();
        fs::remove_dir_all(media.join(NIGHTLY).join("snapshot-1650000000000000-4")).unwrap();
        // This server's copies: the first one goes once the second is in place.
        nightly(&media, "snapshot-1700000000000000-1", "first");
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        nightly(&media, "snapshot-1700086400000000-2", "second");
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        assert_eq!(
            names(&folder),
            [
                "my-old-settings",
                "snapshot-1600000000000000-9",
                "snapshot-1650000000000000-4",
                "snapshot-1700086400000000-2"
            ]
        );
        // A half-made copy of another name than the copy's own is not taken for one.
        write(&folder.join(".keep-me.partial/x"), b"mine too");
        nightly(&media, "snapshot-1700172800000000-3", "third");
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        assert!(folder.join(".keep-me.partial/x").exists());
        let _ = fs::remove_dir_all(root);
    }

    /// A drive with room for one copy only: the copy before is removed first, and the new
    /// one takes its place. Without the old one's room too, it is not removed.
    #[test]
    fn a_full_drive_trades_the_old_app_settings_for_the_new_ones() {
        let root = scratch("trade");
        let (media, usb, work) = (root.join("hdd"), root.join("usb"), root.join("work"));
        let keys = keys(&root);
        nightly(&media, "snapshot-1700000000000000-1", "first");
        copy_newest_with(&media, &usb, &keys, &work, &plenty).unwrap();
        nightly(&media, "snapshot-1700086400000000-2", "second");
        let none = |_: &Path| -> Result<u128> { Ok(0) };
        let said = copy_newest_with(&media, &usb, &keys, &work, &none).unwrap();
        assert!(said.is_some_and(|said| said.contains("did not fit")));
        assert_eq!(names(&usb.join(FOLDER)), ["snapshot-1700000000000000-1"]);
        let spare = |_: &Path| -> Result<u128> { Ok(SPARE) };
        assert_eq!(
            copy_newest_with(&media, &usb, &keys, &work, &spare).unwrap(),
            None
        );
        assert_eq!(names(&usb.join(FOLDER)), ["snapshot-1700086400000000-2"]);
        nightly(&media, "snapshot-1700172800000000-3", "third");
        // The old copy goes first; when the new one then fails (no scratch folder for the
        // archive's password), the drive holds none, and the words say so.
        let blocked = root.join("blocked");
        fs::write(&blocked, b"a file where the scratch folder goes").unwrap();
        let said = copy_newest_with(&media, &usb, &keys, &blocked, &spare).unwrap_err();
        assert!(
            said.to_string().contains("holds no app settings now"),
            "{said}"
        );
        assert_eq!(names(&usb.join(FOLDER)), Vec::<String>::new());
        let _ = fs::remove_dir_all(root);
    }

    /// Without a backup password the settings are not put on the drive unprotected, and
    /// without room they are left off: each is said in plain words, and nothing is written.
    #[test]
    fn app_settings_without_a_key_or_room_are_said_and_not_written() {
        let root = scratch("refused");
        let (media, usb, work) = (root.join("hdd"), root.join("usb"), root.join("work"));
        let no_keys = root.join("no-keys");
        private(&no_keys);
        nightly(&media, "snapshot-1700000000000000-1", "secret");
        let said = copy_newest_with(&media, &usb, &no_keys, &work, &plenty)
            .unwrap()
            .unwrap();
        assert_eq!(said, NO_KEY);
        assert!(!usb.join(FOLDER).exists());
        let keys = keys(&root);
        let small = |_: &Path| -> Result<u128> { Ok(3_000_000) };
        let said = copy_newest_with(&media, &usb, &keys, &work, &small)
            .unwrap()
            .unwrap();
        assert!(
            said.starts_with("The app settings did not fit on the USB backup drive. They need "),
            "{said}"
        );
        assert!(said.contains("3.0 MB is free"), "{said}");
        assert!(
            said.contains("Your photos and other backups were copied first"),
            "{said}"
        );
        assert_eq!(names(&usb.join(FOLDER)), Vec::<String>::new());
        // Before the first nightly backup: nothing to copy, and that is not a problem.
        let empty = root.join("empty-hdd");
        assert_eq!(
            copy_newest_with(&empty, &usb, &keys, &work, &plenty).unwrap(),
            None
        );
        let _ = fs::remove_dir_all(root);
    }

    /// The copy reads a hard-linked copy of the snapshot set aside, never the snapshot
    /// itself: the nightly pruning can remove it meanwhile without the copy losing a
    /// file. A snapshot removed while it is set aside is refused, and nothing is left.
    #[test]
    fn the_snapshot_is_set_aside_so_the_nightly_pruning_can_remove_it() {
        let root = scratch("aside");
        let media = root.join("hdd");
        let name = "snapshot-1700000000000000-1";
        nightly(&media, name, "secret");
        let night = media.join(NIGHTLY);
        let aside = set_aside(&night, name).unwrap();
        common::remove_snapshot(&night, name).unwrap();
        let config = aside.join("payload/appdata/jellyfin/config/system.xml");
        assert_eq!(fs::read(config).unwrap(), b"<ApiKey>secret</ApiKey>");
        assert!(set_aside(&night, name).is_err());
        assert!(!aside.exists());
        let _ = fs::remove_dir_all(root);
    }

    /// What a cut-off copy set aside is removed by the nightly app backup, but never
    /// while a copy holds the USB drive's lock.
    #[test]
    fn a_cut_off_copys_set_aside_snapshot_is_removed_when_no_copy_runs() {
        let root = scratch("aside-left");
        let media = root.join("hdd");
        let name = "snapshot-1700000000000000-1";
        nightly(&media, name, "secret");
        let night = media.join(NIGHTLY);
        let aside = set_aside(&night, name).unwrap();
        let lock = root.join("usb.lock");
        let copy_at_work = common::lock(&lock).unwrap();
        clear_aside(&night, &lock).unwrap();
        assert!(aside.exists());
        drop(copy_at_work);
        clear_aside(&night, &lock).unwrap();
        assert!(!aside.exists());
        assert!(night.join(name).exists());
        let _ = fs::remove_dir_all(root);
    }

    /// A newest nightly backup more than eight days old is said: the nightly app backup
    /// has stopped working, and the drive holds settings that old.
    #[test]
    fn an_old_newest_app_backup_is_said() {
        let root = scratch("stale");
        let media = root.join("hdd");
        nightly(&media, "snapshot-1700000000000000-1", "secret");
        let made = 1_700_000_000.0;
        let guard = root.join("applications.json");
        let report = root.join("report.json");
        let written = |path: &Path, text: &str, at: f64| {
            fs::write(path, text).unwrap();
            let at = std::time::UNIX_EPOCH + std::time::Duration::from_secs_f64(at);
            let file = fs::File::options().write(true).open(path).unwrap();
            file.set_modified(at).unwrap();
        };
        let apps = r#"{"media": {"services": ["sonarr"]}}"#;
        written(&guard, apps, made);
        written(&report, "{}", made + 9.0 * 86400.0);
        let at = |days: f64| stale(&media.join(NIGHTLY), &guard, &report, made + days * 86400.0);
        assert_eq!(at(1.0).unwrap(), None);
        let said = at(9.5).unwrap().unwrap();
        assert!(said.contains("from 2023-11-14 (9 days ago)"), "{said}");
        let empty = stale(&root.join("empty"), &guard, &report, made).unwrap();
        assert_eq!(empty, None);
        // Settings changed after the nightly backup's last run (the apps added back after a
        // while switched off): the old backup is no fault until it has run since.
        written(&guard, apps, made + 9.2 * 86400.0);
        assert_eq!(at(9.5).unwrap(), None);
        // It ran since and made no new backup: said at once, not days later.
        written(&report, "{}", made + 9.4 * 86400.0);
        assert!(at(9.5).unwrap().is_some());
        // The media apps switched off (Nextcloud alone left): an old one is no fault.
        let off = r#"{"media": {"services": []}, "nextcloud": true}"#;
        written(&guard, off, made);
        assert_eq!(at(30.0).unwrap(), None);
        let _ = fs::remove_dir_all(root);
    }
}
