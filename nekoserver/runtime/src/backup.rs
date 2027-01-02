use crate::ledger::{self, Ledger, Recorded, LEDGER};
use crate::{
    backup_here,
    common::{self, Error, ErrorKind, Result},
    inventory::{self, Inventory},
    origin, waiting_apps,
    words::{counted, filled, listed, listed_first, sentences, Forms, Given, How, Technical},
    Args,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, Metadata, OpenOptions},
    io::{Read, Write},
    os::unix::{
        fs::{MetadataExt, OpenOptionsExt, PermissionsExt},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant, SystemTime},
};
/// A file as it was when its checksum was read: identity, size and both times.
type Stamp = (u64, u64, u64, i64, i64, i64, i64);
fn stamp(m: &Metadata) -> Stamp {
    (
        m.dev(),
        m.ino(),
        m.len(),
        m.mtime(),
        m.mtime_nsec(),
        m.ctime(),
        m.ctime_nsec(),
    )
}
/// Each file (device, inode) with how it was and its checksum.
type Digests = std::collections::HashMap<(u64, u64), (Stamp, String)>;
/// Checksums of HDD archive files already read in this monthly check. The check reads
/// every copy: the archive step reads each one against the Immich original, its audit
/// read them all again and the USB check a third time, which on a big library took the
/// whole night. Within one check each file is read once; a file changed since (its
/// identity, size or times differ) is read again. Off outside the monthly check.
static READ_ONCE: std::sync::Mutex<Option<Digests>> = std::sync::Mutex::new(None);
/// Keeps each file's checksum for the rest of the monthly check while it is held.
pub(crate) struct ReadOnce;
pub(crate) fn read_once() -> ReadOnce {
    if let Ok(mut held) = READ_ONCE.lock() {
        *held = Some(std::collections::HashMap::new());
    }
    ReadOnce
}
impl Drop for ReadOnce {
    fn drop(&mut self) {
        if let Ok(mut held) = READ_ONCE.lock() {
            *held = None;
        }
    }
}
/// `path`'s checksum was just read as `sha256` (kept only during the monthly check).
fn remember_digest(path: &Path, sha256: &str) {
    let Ok(meta) = fs::metadata(path) else {
        return;
    };
    if let Ok(mut held) = READ_ONCE.lock() {
        if let Some(map) = held.as_mut() {
            map.insert((meta.dev(), meta.ino()), (stamp(&meta), sha256.to_string()));
        }
    }
}
/// `path`'s checksum, read from the file unless this monthly check already read it as
/// it is now.
fn digest_once(path: &Path) -> Result<String> {
    let meta = fs::metadata(path)?;
    let known = READ_ONCE.lock().ok().and_then(|held| {
        held.as_ref()?
            .get(&(meta.dev(), meta.ino()))
            .filter(|(seen, _)| *seen == stamp(&meta))
            .map(|(_, sha)| sha.clone())
    });
    if let Some(sha) = known {
        return Ok(sha);
    }
    let sha = common::digest(path)?;
    remember_digest(path, &sha);
    Ok(sha)
}
/// The same file, unchanged: identity, size, modification and status-change times.
/// ctime also moves on edits that keep the size and set mtime back.
fn same(a: &Metadata, b: &Metadata) -> bool {
    a.dev() == b.dev()
        && a.ino() == b.ino()
        && a.len() == b.len()
        && a.mtime() == b.mtime()
        && a.mtime_nsec() == b.mtime_nsec()
        && a.ctime() == b.ctime()
        && a.ctime_nsec() == b.ctime_nsec()
}
/// How existing backup copies are checked.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Check {
    /// Skip a copy whose size matches and that was written after the source last changed.
    Quick,
    /// Compare every existing copy byte for byte (checksums).
    Full,
}
/// A backup copy already holds this source's content, decided without reading either
/// file: same size, and the copy was written after the source's last *status change*.
/// The status-change time (ctime) cannot be set back by tools that preserve
/// timestamps; any rewrite, replacement or metadata change moves it forward, so such a
/// source is compared by content. Full checks (the monthly run's first step) compare everything.
/// A copy dated after now was written while the clock was ahead: its date says nothing
/// about when it was made, so it is compared by content too.
fn copied_since_change(source: &Metadata, copy: &Metadata) -> bool {
    let written = copy.mtime() as f64 + copy.mtime_nsec() as f64 / 1e9;
    source.len() == copy.len()
        && written <= common::now()
        && (copy.mtime(), copy.mtime_nsec()) >= (source.ctime(), source.ctime_nsec())
}
fn separate(source: &Path, dest: &Path) -> Result<(PathBuf, PathBuf)> {
    common::safe(source)?;
    common::safe(dest)?;
    if !source.is_dir() {
        return Err(Error::new("The folder to back up is missing"));
    }
    let s = fs::canonicalize(source)?;
    let d = if dest.exists() {
        fs::canonicalize(dest)?
    } else {
        dest.to_path_buf()
    };
    if !d.is_absolute() || s == d || s.starts_with(&d) || d.starts_with(&s) {
        return Err(Error::new(
            "The folder to back up and the backup folder are one inside the other",
        ));
    }
    if dest.exists() && !dest.is_dir() {
        return Err(Error::new(
            "The place where the backup should go is a file, not a folder",
        ));
    }
    Ok((s, d))
}
fn list(root: &Path) -> Result<Vec<PathBuf>> {
    Ok(entries_of(root)?)
}
fn entries_of(root: &Path) -> std::io::Result<Vec<PathBuf>> {
    let mut rows = fs::read_dir(root)?
        .map(|p| p.map(|p| p.path()))
        .collect::<std::io::Result<Vec<_>>>()?;
    rows.sort();
    Ok(rows)
}
/// `copy_verified` for callers that only need to know whether a copy was (or, on a
/// dry run, would be) made.
pub(crate) fn verified_copy(source: &Path, target: &Path, apply: bool, mode: u32) -> Result<bool> {
    let new = !target.exists();
    let landed = copy_verified(source, target, apply, mode)?;
    Ok(landed.is_some() || (new && !apply))
}
/// Copy `source` to a new `target` and return the checksum that landed (None when the
/// target already held the same content, or on a dry run). The data is streamed into a
/// short partial file next to it (see `partial_name`) while being hashed, fsync'd, then read back from disk and hashed
/// again, and the source is hashed once more: only when all three checksums match and
/// the source did not change (identity, size, mtime, ctime) is the file published
/// (no-replace link or rename, then the folder is fsync'd). Nothing is overwritten.
pub(crate) fn copy_verified(
    source: &Path,
    target: &Path,
    apply: bool,
    mode: u32,
) -> Result<Option<String>> {
    copy_verified_with(source, target, apply, mode, &|| {})
}
/// `copy_verified`; `streamed` runs right after the data was written (tests use it to
/// change the source mid-copy).
fn copy_verified_with(
    source: &Path,
    target: &Path,
    apply: bool,
    mode: u32,
    streamed_hook: &dyn Fn(),
) -> Result<Option<String>> {
    common::safe(source)?;
    common::safe(target)?;
    let before = common::file(source)?.metadata()?;
    if target.exists() {
        if !target.is_file() || common::digest(target)? != common::digest(source)? {
            // Kept as "in use" (`in_use_now`): the two cannot be told apart here, as the
            // original may have changed since it was compared.
            return Err(Error::of(ErrorKind::SourceChanged, "A different file is already saved under this name, or the original changed. Nothing was overwritten"));
        }
        return Ok(None);
    }
    if !apply {
        return Ok(None);
    }
    let parent = target.parent().ok_or_else(|| {
        Error::new("NekoServer couldn't tell which folder the backup copy goes in")
    })?;
    common::directory(parent, if mode == 0o600 { 0o700 } else { 0o755 })?;
    common::safe(parent)?;
    let temp = parent.join(partial_name(
        &target
            .file_name()
            .ok_or_else(|| Error::new("NekoServer couldn't tell the name of the backup copy"))?
            .to_string_lossy(),
    ));
    common::safe(&temp)?;
    if temp.exists() {
        if !fs::symlink_metadata(&temp)?.is_file() {
            return Err(Error::new(
                "An unfinished copy is in the way and is not a normal file, so NekoServer left it as it is",
            ));
        }
        fs::remove_file(&temp)?;
    }
    let result = (|| {
        let mut input = common::file(source)?;
        if !same(&before, &input.metadata()?) {
            return Err(Error::of(
                ErrorKind::SourceChanged,
                "The file changed before it could be copied",
            ));
        }
        let mut out = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(mode)
            .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
            .open(&temp)?;
        out.set_permissions(fs::Permissions::from_mode(mode))?;
        let mut stream = Sha256::new();
        let mut buf = [0u8; 65536];
        loop {
            let n = input.read(&mut buf)?;
            if n == 0 {
                break;
            }
            stream.update(&buf[..n]);
            out.write_all(&buf[..n])?;
        }
        out.flush()?;
        out.sync_all()?;
        drop(out);
        streamed_hook();
        let streamed = format!("{:x}", stream.finalize());
        if !same(&before, &input.metadata()?) || !same(&before, &fs::metadata(source)?) {
            return Err(Error::of(
                ErrorKind::SourceChanged,
                "The file changed while it was being copied, so this copy was not saved",
            ));
        }
        // Re-open the copy from disk: what actually landed, not what was sent.
        let landed = common::digest_landed(&temp)?;
        let original = common::digest(source)?;
        if !same(&before, &fs::metadata(source)?) {
            return Err(Error::of(
                ErrorKind::SourceChanged,
                "The file changed while it was being copied, so this copy was not saved",
            ));
        }
        if streamed != landed || landed != original {
            return Err(Error::new(
                "The copy didn't match the original when it was checked, so it was not saved",
            ));
        }
        common::publish(&temp, target)?;
        Ok(Some(landed))
    })();
    let _ = fs::remove_file(temp);
    result
}
/// What happened to one file in an add-only copy.
#[derive(Debug, PartialEq)]
pub(crate) enum Added {
    Same,
    New,
    Version,
    /// The existing copy differs from its recorded checksum: it is damaged, not edited.
    Damaged,
}
/// What `kept_copy` did, with what the checksum ledger needs: the saved file it
/// verified (`file`, `sha256`) and how (`how`), and the source's checksum if read.
#[derive(Debug)]
pub(crate) struct Kept {
    pub added: Added,
    pub file: Option<PathBuf>,
    pub sha256: Option<String>,
    pub how: &'static str,
    pub source_sha256: Option<String>,
    /// The first saved copy no longer matches its recorded checksum, while the source
    /// was edited since (so it cannot repair it): the edit is still saved as a dated
    /// version (`added`), and the damage is reported.
    pub first_damaged: bool,
}
impl Kept {
    fn only(added: Added) -> Kept {
        Kept {
            added,
            file: None,
            sha256: None,
            how: "",
            source_sha256: None,
            first_damaged: false,
        }
    }
}
/// Longest file name ext4 and exFAT accept, in bytes (exFAT counts UTF-16 units, never
/// more than the UTF-8 bytes).
const NAME_MAX: usize = 255;
/// Room kept for a version's date: `.neko-20261022T104800Z-9999`.
const VERSION_TAG: usize = 27;
/// Next to dated versions: the full name behind a shortened version stem ("names"), and
/// which file each dated version belongs to ("versions"), so a restore never takes a file
/// that only looks like a version (`report.neko-20261022T120000Z.txt` saved in its own
/// right) for one.
pub(crate) const NAMES: &str = ".neko-names.json";
/// The ledger's files at a tree's root: the ledger, its lock, its temporary copies and
/// one set aside as unreadable (neko_common.not_backup_data says the same).
fn ledger_file(key: &str) -> bool {
    ledger::own_file(key) || key.starts_with(&format!("{}.", ledger::LEDGER))
}
/// Backup metadata kept in any folder of a tree, by exact name or pattern only: the
/// version names, current-version notes, partial copies and atomic-write temporaries.
/// Any other name, a user's own `.neko-notes.txt` among them, is data.
pub(crate) fn metadata_name(name: &str) -> bool {
    let atomic_temp = name.strip_prefix(".neko-").is_some_and(|rest| {
        let parts: Vec<&str> = rest.split('-').collect();
        parts.len() == 3
            && parts
                .iter()
                .all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
    });
    name == NAMES || name.ends_with(".neko-latest") || name.ends_with(".neko-part") || atomic_temp
}
/// The first 8 hex digits of a name's SHA-256: two long names cut to the same start
/// still get different short names.
fn name_tag(whole: &str) -> String {
    format!(
        "~{}",
        &format!("{:x}", Sha256::digest(whole.as_bytes()))[..8]
    )
}
/// `text` when it fits in `room` bytes; otherwise its start (cut between characters)
/// and the tag of `whole`. The same rule as neko_common.fitted.
fn fitted(text: &str, room: usize, whole: &str) -> String {
    if text.len() <= room {
        return text.to_string();
    }
    let tag = name_tag(whole);
    let mut cut = room.saturating_sub(tag.len());
    while !text.is_char_boundary(cut) {
        cut -= 1;
    }
    format!("{}{tag}", &text[..cut])
}
/// Where a copy is written before it is checked and published: a short name of its own
/// (`.neko-<16 hex>.neko-part`), so a file whose name is already 255 bytes long can be
/// copied too. Always the same for one file, so a part left by a cut-off run is replaced.
fn partial_name(name: &str) -> String {
    format!(
        ".neko-{}.neko-part",
        &format!("{:x}", Sha256::digest(name.as_bytes()))[..16]
    )
}
/// The stem and extension of a file's dated versions: `name.ext` -> `name` and `.ext`.
/// A name too long for the date is shortened (see `fitted`); NAMES keeps its full name.
fn version_parts(name: &str) -> (String, String) {
    let (stem, ext) = match name.rsplit_once('.') {
        Some((stem, ext)) if !stem.is_empty() => (stem, format!(".{ext}")),
        _ => (name, String::new()),
    };
    if stem.len() + VERSION_TAG + ext.len() <= NAME_MAX {
        return (stem.to_string(), ext);
    }
    // An extension so long that little of the name would be left goes into the stem.
    let (stem, ext) = if ext.len() + VERSION_TAG + 24 > NAME_MAX {
        (name, String::new())
    } else {
        (stem, ext)
    };
    (fitted(stem, NAME_MAX - VERSION_TAG - ext.len(), name), ext)
}
/// `name.ext` -> `name.neko-<stamp>.ext`, keeping the extension so the copy still opens.
fn version_name(target: &Path, stamp: &str) -> PathBuf {
    let name = target.file_name().unwrap_or_default().to_string_lossy();
    let (stem, ext) = version_parts(&name);
    target.with_file_name(format!("{stem}.neko-{stamp}{ext}"))
}
/// Longest path Linux opens, in bytes (PATH_MAX counts the closing zero).
const PATH_MAX: usize = libc::PATH_MAX as usize - 1;
/// Whether a backup can keep `target`: its path, the partial copy written beside it first
/// and a later dated version all stay within PATH_MAX. A file deep in folders with long
/// names (synced from Windows, say) can fit where it is but not in the backup's folder,
/// or not with the partial copy's longer name beside it. Such a file is left out and
/// named; copying it would fail with "File name too long" and stop the whole run.
fn path_fits(target: &Path) -> bool {
    let folder = target.parent().map_or(0, |p| p.as_os_str().len());
    let name = target.file_name().map_or(0, std::ffi::OsStr::len);
    let longest = (name + VERSION_TAG)
        .min(NAME_MAX)
        .max(partial_name("").len());
    folder + 1 + longest <= PATH_MAX
}
/// What the job says about files left out by `path_fits` (PHOTOS or FILES: whole
/// sentences for one file and for several).
fn too_long_said(forms: &Forms, files: &[String]) -> String {
    counted(
        files.len(),
        forms,
        &[
            ("limit", &(PATH_MAX + 1)),
            ("files", &listed_first(files, 10)),
        ],
    )
}
const PHOTOS: Forms = Forms::new(
    "{count} photo or video was not backed up: the folder it is in has such long names that its full path in the backup would be longer than Linux allows ({limit} bytes). Move it into a folder with a shorter path, or shorten the folder names. The next backup then copies it: {files}",
    "{count} photos and videos were not backed up: the folders they are in have such long names that their full paths in the backup would be longer than Linux allows ({limit} bytes). Move them into a folder with a shorter path, or shorten the folder names. The next backup then copies them: {files}",
);
const FILES: Forms = Forms::new(
    "{count} file was not backed up: the folder it is in has such long names that its full path in the backup would be longer than Linux allows ({limit} bytes). Move it into a folder with a shorter path, or shorten the folder names. The next backup then copies it: {files}",
    "{count} files were not backed up: the folders they are in have such long names that their full paths in the backup would be longer than Linux allows ({limit} bytes). Move them into a folder with a shorter path, or shorten the folder names. The next backup then copies them: {files}",
);
/// Write down the full name behind a shortened version stem (in the folder's NAMES), so
/// a restore puts the file back under its own name.
fn remember_name(folder: &Path, stem: &str, name: &str, apply: bool) -> Result<()> {
    let path = folder.join(NAMES);
    let mut saved = common::json(&path, 4_000_000);
    if saved["format"] != "neko-names-v1" || !saved["names"].is_object() {
        saved = json!({"format": "neko-names-v1", "names": {}});
    }
    if !apply || saved["names"][stem] == name {
        return Ok(());
    }
    saved["names"][stem] = json!(name);
    common::atomic_json(&path, &saved)
}
/// Write down that `version` (a dated copy in `folder`) is a later state of `name`.
fn remember_version(folder: &Path, version: &str, name: &str, apply: bool) -> Result<()> {
    let path = folder.join(NAMES);
    let mut saved = common::json(&path, 4_000_000);
    if saved["format"] != "neko-names-v1" || !saved["names"].is_object() {
        saved = json!({"format": "neko-names-v1", "names": {}});
    }
    if !saved["versions"].is_object() {
        saved["versions"] = json!({});
    }
    if !apply || saved["versions"][version] == name {
        return Ok(());
    }
    saved["versions"][version] = json!(name);
    common::atomic_json(&path, &saved)
}
/// Copy `source` to `target` without ever overwriting or deleting anything. If
/// `target` already holds different content (an edited document, an updated photo
/// sidecar), the new content is kept next to it as a dated version instead of
/// failing the whole backup. A version identical to the source is not copied again.
#[cfg(test)]
pub(crate) fn add_only_copy(
    source: &Path,
    target: &Path,
    apply: bool,
    mode: u32,
    check: Check,
) -> Result<Added> {
    Ok(kept_copy(source, target, apply, mode, check, None)?.added)
}
/// `add_only_copy`, told the target's recorded checksum (`expected`, from the ledger):
/// a target that differs from it is reported as `Damaged` instead of being taken for an
/// edit, and the verified files are returned for the ledger.
pub(crate) fn kept_copy(
    source: &Path,
    target: &Path,
    apply: bool,
    mode: u32,
    check: Check,
    expected: Option<&str>,
) -> Result<Kept> {
    if !target.exists() {
        let landed = copy_verified(source, target, apply, mode)?;
        let made = landed.is_some() || !apply;
        return Ok(Kept {
            added: if made { Added::New } else { Added::Same },
            file: Some(target.to_path_buf()),
            source_sha256: landed.clone(),
            sha256: landed,
            how: "copied",
            first_damaged: false,
        });
    }
    if !target.is_file() {
        return Err(Error::new(
            "Something that is not a normal file is in the place where the backup keeps this file's copy",
        ));
    }
    let source_meta = fs::metadata(source)?;
    if check == Check::Quick && copied_since_change(&source_meta, &fs::metadata(target)?) {
        return Ok(Kept::only(Added::Same));
    }
    let wanted = common::digest(source)?;
    let have = common::digest(target)?;
    if have == wanted {
        // Back to the first saved content: say so if later versions exist.
        if latest_marker(target).exists() {
            let name = target.file_name().unwrap_or_default().to_string_lossy();
            mark_latest(target, &name, apply)?;
        }
        return Ok(Kept {
            added: Added::Same,
            file: Some(target.to_path_buf()),
            sha256: Some(have),
            how: "agreed",
            source_sha256: Some(wanted),
            first_damaged: false,
        });
    }
    let first_damaged = expected.is_some_and(|e| e != have);
    if first_damaged && expected == Some(wanted.as_str()) {
        // The source still holds what was recorded: the caller repairs the copy from it.
        return Ok(Kept {
            added: Added::Damaged,
            file: Some(target.to_path_buf()),
            sha256: None,
            how: "",
            source_sha256: Some(wanted),
            first_damaged: false,
        });
    }
    // A damaged first copy whose source was edited since can't be repaired from it, but
    // the new content is still saved below as a dated version: otherwise no later
    // version of the file would ever be backed up while the damage stays.
    let name = target
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let (stem, ext) = version_parts(&name);
    let parent = target.parent().ok_or_else(|| {
        Error::new("NekoServer couldn't tell which folder the backup copy goes in")
    })?;
    for (other, path) in &saved_versions(target)? {
        let quick =
            check == Check::Quick && copied_since_change(&source_meta, &fs::metadata(path)?);
        if quick || common::digest(path)? == wanted {
            // An edit that was undone: no new copy, but this saved version is current again.
            mark_latest(target, other, apply)?;
            return Ok(Kept {
                added: Added::Same,
                file: (!quick).then(|| path.clone()),
                sha256: (!quick).then(|| wanted.clone()),
                how: "agreed",
                source_sha256: Some(wanted),
                first_damaged,
            });
        }
    }
    // Dated by when the backup saw the change; a file's own timestamp can be set back.
    let stamp = chrono::DateTime::from_timestamp(common::now() as i64, 0)
        .map(|d| d.format("%Y%m%dT%H%M%SZ").to_string())
        .unwrap_or_else(|| (common::now() as i64).to_string());
    let mut versioned = version_name(target, &stamp);
    let mut n = 1;
    while versioned.exists() {
        versioned = version_name(target, &format!("{stamp}-{n}"));
        n += 1;
    }
    if format!("{stem}{ext}") != name {
        remember_name(parent, &stem, &name, apply)?;
    }
    let landed = copy_verified(source, &versioned, apply, mode)?;
    remember_version(
        parent,
        &versioned.file_name().unwrap_or_default().to_string_lossy(),
        &name,
        apply,
    )?;
    mark_latest(
        target,
        &versioned.file_name().unwrap_or_default().to_string_lossy(),
        apply,
    )?;
    Ok(Kept {
        added: Added::Version,
        file: Some(versioned),
        sha256: landed,
        how: "copied",
        source_sha256: Some(wanted),
        first_damaged,
    })
}
/// The dated versions saved beside `target` (name, path), oldest first.
fn saved_versions(target: &Path) -> Result<Vec<(String, PathBuf)>> {
    let name = target
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let (stem, ext) = version_parts(&name);
    // Older backups saved versions under the whole name, even a very long one.
    let plain = match name.rsplit_once('.') {
        Some((s, _)) if !s.is_empty() => s.to_string(),
        _ => name.clone(),
    };
    let parent = target.parent().ok_or_else(|| {
        Error::new("NekoServer couldn't tell which folder the backup copy goes in")
    })?;
    // Exactly `<stem>.neko-<date>[-n]<ext>`: a file without an extension never takes
    // another file's versions (README.neko-<date>.md belongs to README.md, not README).
    let dated = regex::Regex::new(&format!(
        r"^(?:{}|{})\.neko-[0-9]{{8}}T[0-9]{{6}}Z(?:-[0-9]+)?{}$",
        regex::escape(&stem),
        regex::escape(&plain),
        regex::escape(&ext)
    ))
    .map_err(|_| Error::new("Invalid version pattern"))?;
    let mut versions = vec![];
    for entry in fs::read_dir(parent)? {
        let path = entry?.path();
        let other = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        if dated.is_match(&other) && path.is_file() {
            versions.push((other, path));
        }
    }
    versions.sort();
    Ok(versions)
}
/// Where a user's Nextcloud copy keeps what a later change of shape replaced (a file
/// that became a folder, or a folder that became a file), beside `files`:
/// `<user>/REPLACED/<when>/<its path in files>`. Restores offer it with the files.
pub(crate) const REPLACED: &str = "neko-replaced";
/// What stands in the way of copying `relative` into `files`: a file where one of its
/// folders must go, or a folder where the file must go (the shape changed since the
/// last copy). The additive copy never deletes, so these are moved aside first.
fn in_the_way(files: &Path, relative: &Path) -> Vec<PathBuf> {
    let mut found = vec![];
    let mut here = files.to_path_buf();
    let parts: Vec<_> = relative.components().collect();
    for (i, part) in parts.iter().enumerate() {
        here.push(part);
        let Ok(meta) = fs::symlink_metadata(&here) else {
            break;
        };
        let last = i + 1 == parts.len();
        if (!last && !meta.is_dir()) || (last && meta.is_dir()) {
            found.push(here.clone());
            break;
        }
    }
    found
}
/// Move `object` (a file with its dated versions and note, or a whole folder) from
/// `files` to the same place under `history`, its checksums moving with it in the
/// ledger. Returns how many saved files moved.
fn move_aside(
    object: &Path,
    files: &Path,
    history: &Path,
    ledger: &mut Ledger,
    root: &Path,
) -> Result<usize> {
    let rel = object
        .strip_prefix(files)
        .map_err(|_| Error::new("NekoServer couldn't tell where a file belongs in the backup"))?;
    let to = history.join(rel);
    let parent = to.parent().ok_or_else(|| {
        Error::new("NekoServer couldn't tell which folder the backup copy goes in")
    })?;
    common::directory(parent, 0o700)?;
    let mut moving = vec![object.to_path_buf()];
    if !fs::symlink_metadata(object)?.is_dir() {
        moving.extend(saved_versions(object)?.into_iter().map(|(_, p)| p));
        let note = latest_marker(object);
        if note.exists() {
            moving.push(note);
        }
        // The folder's record of which version belongs to which file goes too.
        let names = object.with_file_name(NAMES);
        if names.is_file() && !parent.join(NAMES).exists() {
            // Read without following a link and within a size, as every note on the USB
            // drive is (a drive someone else prepared could link it anywhere).
            common::atomic(
                &parent.join(NAMES),
                &common::bytes(&names, NOTE_LIMIT)?,
                0o600,
            )?;
        }
    }
    let mut moved = 0;
    for from in moving {
        let target = parent.join(from.file_name().unwrap_or_default());
        if target.exists() {
            return Err(Error::new(&filled(
                "NekoServer couldn't set aside the replaced file {file}, because {target} already exists",
                &[
                    ("file", &Technical(common::sanitize(&from.to_string_lossy()))),
                    ("target", &Technical(common::sanitize(&target.to_string_lossy()))),
                ],
            )));
        }
        let (old, new) = (ledger_key(&from, root)?, ledger_key(&target, root)?);
        moved += if from.is_dir() {
            tree_files(&from)?.len()
        } else {
            1
        };
        common::on_drive(&target)?;
        fs::rename(&from, &target)?;
        ledger.moved(&old, &new)?;
        // Saved at once: if the run stopped later, the saved list would still expect the
        // file at its old place and report it missing for good.
        ledger.save()?;
    }
    Ok(moved)
}
/// `.name.ext.neko-latest` next to a file that has saved versions: names the saved copy
/// (`name.ext` or one of its dated versions) that matches the file as the backup last
/// saw it, so "restore the newest" restores that one, also after an edit was undone.
/// A name too long for the note's own name is shortened (as neko_common.latest_note).
/// The most a note on a backup drive (a current-version note, a folder's names record)
/// is read: they hold a name or a short list of names.
pub(crate) const NOTE_LIMIT: usize = 1_000_000;
pub(crate) fn latest_marker(target: &Path) -> PathBuf {
    let name = target.file_name().unwrap_or_default().to_string_lossy();
    let room = NAME_MAX - ".".len() - ".neko-latest".len();
    target.with_file_name(format!(".{}.neko-latest", fitted(&name, room, &name)))
}
fn mark_latest(target: &Path, current: &str, apply: bool) -> Result<()> {
    let marker = latest_marker(target);
    if !apply || common::bytes(&marker, NOTE_LIMIT).is_ok_and(|b| b == current.as_bytes()) {
        return Ok(());
    }
    common::atomic(&marker, current.as_bytes(), 0o600)
}
/// Every regular file under `root`. A file or folder deleted or renamed while it is
/// walked (a user tidying up during the backup) is passed over: it is gone, so there is
/// nothing to copy, and the next run sees it under its new name.
fn walk<F: FnMut(&Path) -> Result<()>>(root: &Path, f: &mut F) -> Result<()> {
    common::safe(root)?;
    walk_listed(list(root)?, f)
}
fn walk_listed<F: FnMut(&Path) -> Result<()>>(paths: Vec<PathBuf>, f: &mut F) -> Result<()> {
    for path in paths {
        let meta = match fs::symlink_metadata(&path) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            found => found?,
        };
        if meta.file_type().is_symlink() {
            return Err(Error::new("The backup stopped because it found a link (symlink) among the files to back up. It copies only real files and folders"));
        }
        if meta.is_dir() {
            common::safe(&path)?;
            match entries_of(&path) {
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
                found => walk_listed(found?, f)?,
            }
        } else if meta.is_file() {
            f(&path)?
        } else {
            return Err(Error::new("The backup stopped because it found a special file among the files to back up. It copies only normal files and folders"));
        }
    }
    Ok(())
}
/// Folder (at the root of a backup tree) that keeps damaged copies aside; never data.
const QUARANTINE: &str = "neko-damaged";
/// How damage or a missing copy is settled, said with every such problem: until then
/// the monthly check finds it again and the monthly snapshot and updates wait. The
/// action comes first, before the list of files, because the reason is cut at 300
/// characters where it is shown (the job report, the dashboard, the alerts, the
/// journal). The choice is named exactly as the recovery menu shows it (shared.json
/// "recovery_menu"): keep the two in step.
pub(crate) fn settle_advice() -> String {
    format!(
        "{SETTLE_START} sudo bash install.sh --recover  and choose \"{}\"",
        common::shared("recovery_menu", "fix_copies")
    )
}
/// How the repair advice begins: a saved reason that holds it is found by these words.
pub(crate) const SETTLE_START: &str = "To fix it, run ";
/// The rest of the advice, after the files.
const SETTLE_MORE: &str = "The repair takes each file from a copy that still matches. When no good copy is left, it offers \"accept that this saved copy is lost\". The copy is then moved to the folder neko-damaged, not deleted. Until this is fixed, the monthly snapshot and updates wait";
/// What was found, with how to settle it first.
fn settle(found: &str) -> String {
    sentences([settle_advice().as_str(), found, SETTLE_MORE])
}
/// What the checksum checks of one backup tree found.
#[derive(Debug, Default, PartialEq)]
pub struct Integrity {
    /// Checksums recorded for the first time this run.
    pub newly_verified: u64,
    /// Files with no recorded checksum and no second copy that agrees yet.
    pub unverified: u64,
    /// Damaged copies replaced from a copy that matches the recorded checksum.
    pub repaired: u64,
    /// Files the USB drive alone holds: recorded before this HDD archive was begun (a
    /// new HDD after the old one broke, say). Not damage: a restore from the USB drive
    /// still has them.
    pub usb_only: u64,
    /// The primary copy (HDD archive, or the USB copy of a Nextcloud file) no longer
    /// matches its recorded checksum. It is kept as it is; for Nextcloud files the USB
    /// copy is the only one, so there may be no good copy left.
    pub damaged: Vec<String>,
    /// Neither copy matches the recorded checksum; both are kept untouched.
    pub both_damaged: Vec<String>,
    /// The two copies differ and no checksum says which is right (none recorded yet, or
    /// the HDD's and the USB's ledgers record different ones); both are kept untouched.
    pub disagree: Vec<String>,
    /// Recorded in the ledger (so backed up and verified once) but no longer there.
    pub missing: Vec<String>,
    /// The list of the files you had at this run could not be written: the run is
    /// incomplete ("as of the last backup" would miss its files), not a success.
    pub list_problem: Option<String>,
    /// Left out of a copy onto an exFAT drive: a name exFAT refuses, or one that differs
    /// from another only in upper/lower case (see `exfat_refuses`).
    pub unstorable: Vec<String>,
    /// Left out because their path in the backup would be too long (`path_fits`).
    pub too_long: Vec<String>,
    /// Left out because the USB drive has too little room left for them.
    pub no_room: Vec<String>,
    /// When this photo archive began (its folder made, or its oldest record, whichever is
    /// older): what a check found before then was found on another drive's archive.
    pub began: Option<f64>,
}
impl Integrity {
    /// Text for a failed job when a copy is damaged, with how to settle it; None when
    /// everything checks out.
    pub fn problem(&self, what: &str) -> Option<String> {
        self.findings(what).map(|found| settle(&found))
    }
    /// What was found, without the advice (several trees' findings share one).
    fn findings(&self, what: &str) -> Option<String> {
        let said = |rows: &Vec<String>, forms: &Forms| {
            counted(
                rows.len(),
                forms,
                &[("copy", &what), ("files", &listed_first(rows, 10))],
            )
        };
        let parts: Vec<String> = [
            (&self.damaged, &DAMAGED),
            (&self.both_damaged, &BOTH_DAMAGED),
            (&self.missing, &GONE),
            (&self.disagree, &DISAGREE),
        ]
        .into_iter()
        .filter(|(rows, _)| !rows.is_empty())
        .map(|(rows, forms)| said(rows, forms))
        .collect();
        // Each ends with its list of files, which takes no full stop of its own.
        (!parts.is_empty()).then(|| sentences(parts))
    }
    fn print(&self, what: &str) {
        for line in self.counts(what) {
            println!("{line}");
        }
    }
    /// The log lines with this run's counts (none for a count of 0).
    fn counts(&self, what: &str) -> Vec<String> {
        let mut lines = vec![];
        let counts = [
            (self.newly_verified, Forms::new("{what}: noted the checksum of {count} file", "{what}: noted the checksums of {count} files")),
            (self.repaired, Forms::new(
                "{what}: {count} damaged copy was replaced from a copy that matches its checksum. The damaged one is kept in {aside}/",
                "{what}: {count} damaged copies were replaced from copies that match their checksums. The damaged ones are kept in {aside}/",
            )),
            (self.unverified, Forms::new(
                "{what}: {count} file couldn't be checked yet. NekoServer notes its checksum once a second copy matches it",
                "{what}: {count} files couldn't be checked yet. NekoServer notes their checksums once a second copy matches them",
            )),
            (self.usb_only, Forms::new(
                "{what}: {count} file is only on the USB backup drive, because it was saved before the photo backup on the media drive began. A restore from the USB drive includes it",
                "{what}: {count} files are only on the USB backup drive, because they were saved before the photo backup on the media drive began. A restore from the USB drive includes them",
            )),
        ];
        let named: &crate::words::Named = &[("what", &what), ("aside", &Technical(QUARANTINE))];
        lines.extend(
            counts
                .iter()
                .filter(|(n, _)| *n > 0)
                .map(|(n, forms)| counted(*n, forms, named)),
        );
        lines
    }
}
/// The backup copies a file check names.
const ARCHIVE_COPY: &str = "Photo backup on the media drive";
const CLOUD_COPY: &str = "Nextcloud backup on the USB backup drive";
/// What a file check found, one whole sentence per finding (`{copy}`: which backup copy,
/// ARCHIVE_COPY or CLOUD_COPY; `{files}`: the first files, by name).
const DAMAGED: Forms = Forms::new(
    "{copy}: {count} file is damaged, because it no longer matches its checksum. NekoServer left it as it is: {files}",
    "{copy}: {count} files are damaged, because they no longer match their checksums. NekoServer left them as they are: {files}",
);
const BOTH_DAMAGED: Forms = Forms::new(
    "{copy}: {count} file has no good copy left, because no copy of it matches its checksum. NekoServer left every copy as it is: {files}",
    "{copy}: {count} files have no good copy left, because no copy of them matches its checksum. NekoServer left every copy as it is: {files}",
);
const GONE: Forms = Forms::new(
    "{copy}: {count} file that was backed up and checked before is now missing: {files}",
    "{copy}: {count} files that were backed up and checked before are now missing: {files}",
);
const DISAGREE: Forms = Forms::new(
    "{copy}: {count} file is different on the media drive and the USB backup drive, and no saved checksum shows which copy is right. NekoServer left both as they are: {files}",
    "{copy}: {count} files are different on the media drive and the USB backup drive, and no saved checksum shows which copies are right. NekoServer left them all as they are: {files}",
);
/// The photo archive's part of `reports/integrity.json`.
pub(crate) const ARCHIVE_SECTION: &str = "archive";
/// Save one tree's check results in `reports/integrity.json` (read by the dashboard and
/// by the recovery menu's repair option). Lists are capped; counts are exact.
///
/// Only a full check reads every copy, so only a full check replaces what an earlier one
/// found. A quick run (size and dates) never re-reads a damaged copy, so it keeps the
/// files already listed and adds its own: otherwise the next weekly run would make damage
/// found by the monthly check look repaired. The repair tool clears the files it fixed.
/// `full_at` says when every copy was last compared; the dashboard trusts only that.
///
/// `drive`: the UUID of the drive the copy is on ("" when the settings name none). For a USB
/// drive's copy, what an earlier check found on another drive is never carried over to this
/// one, so a new USB drive does not inherit the old drive's full check or its date. The photo
/// archive (ARCHIVE_SECTION) keeps what was found, as an archive moved to another drive keeps
/// its damaged files, and "drive" stays the one its last full check read, so that check is
/// not taken for this drive's (backup_here::archive_checked_here).
pub fn save_integrity_on(
    data: &Path,
    section: &str,
    report: &Integrity,
    check: Check,
    drive: &str,
) -> Result<()> {
    let path = data.join("reports/integrity.json");
    let mut all = common::json(&path, 20_000_000);
    if all["format"] != "neko-integrity-v1" {
        all = json!({"format": "neko-integrity-v1", "sections": {}});
    }
    let mut previous = all["sections"][section].clone();
    // A previous entry counts only when it is this drive's own: one from another drive, or
    // one written before drive ids were recorded (so it may be any drive's), is left out,
    // or a replaced USB drive would show a full check it never had.
    // The photo archive goes by when it began: a new drive's archive began later.
    let began_later = |began: f64| previous["at"].as_f64().is_some_and(|at| began > at);
    let archive = section == ARCHIVE_SECTION;
    let another = if archive || drive.is_empty() {
        report.began.is_some_and(began_later)
    } else {
        previous["drive"].as_str() != Some(drive)
    };
    if another {
        previous = Value::Null;
    }
    let full = check == Check::Full;
    let mut lists = serde_json::Map::new();
    let mut counts = serde_json::Map::new();
    for (key, found) in [
        ("damaged", &report.damaged),
        ("both_damaged", &report.both_damaged),
        ("disagree", &report.disagree),
        ("missing", &report.missing),
    ] {
        let (rows, count) = if full {
            (found.clone(), found.len() as u64)
        } else {
            kept_findings(&previous, key, found)
        };
        lists.insert(
            key.into(),
            json!(rows.into_iter().take(1000).collect::<Vec<_>>()),
        );
        counts.insert(key.into(), json!(count));
    }
    let now = common::now();
    let mut entry = json!({
        "at": now,
        "check": if full { "full" } else { "quick" },
        "full_at": if full { json!(now) } else { previous["full_at"].clone() },
        "newly_verified": report.newly_verified,
        "unverified": report.unverified,
        "repaired": report.repaired,
        "counts": counts,
    });
    if archive && !full {
        entry["drive"] = previous["drive"].clone();
    } else if !drive.is_empty() {
        entry["drive"] = json!(drive);
    }
    for (key, rows) in lists {
        entry[key] = rows;
    }
    all["sections"][section] = entry;
    common::atomic_json(&path, &all)
}
/// `save_integrity_on` with no drive named, as before drive ids were recorded.
#[cfg(test)]
pub fn save_integrity(data: &Path, section: &str, report: &Integrity, check: Check) -> Result<()> {
    save_integrity_on(data, section, report, check, "")
}
/// What a quick run keeps of `key`: the files an earlier check listed, then the ones it
/// found itself, with their count (an earlier count can exceed its capped list).
fn kept_findings(previous: &Value, key: &str, found: &[String]) -> (Vec<String>, u64) {
    let mut rows: Vec<String> = previous[key]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|v| v.as_str().map(str::to_string))
        .collect();
    let listed = rows.len() as u64;
    let earlier = previous["counts"][key].as_u64().unwrap_or(0).max(listed);
    let mut added = 0;
    for file in found {
        if !rows.contains(file) {
            rows.push(file.clone());
            added += 1;
        }
    }
    (rows, earlier + added)
}
/// `path` relative to `root`, as a ledger key ("upload/u/a.jpg").
fn ledger_key(path: &Path, root: &Path) -> Result<String> {
    path.strip_prefix(root)
        .ok()
        .and_then(Path::to_str)
        .filter(|p| ledger::valid_path(p))
        .map(str::to_string)
        .ok_or_else(|| Error::new("NekoServer can't note the checksum of a file with this name"))
}
/// Record what `kept_copy` verified; a conflicting existing entry means damage.
fn record_kept(
    ledger: &mut Ledger,
    root: &Path,
    kept: &Kept,
    report: &mut Integrity,
) -> Result<()> {
    let (Some(file), Some(sha)) = (&kept.file, &kept.sha256) else {
        return Ok(());
    };
    let key = ledger_key(file, root)?;
    match ledger.record(&key, sha, fs::metadata(file)?.len(), kept.how)? {
        Recorded::New => report.newly_verified += 1,
        Recorded::Same => {}
        Recorded::Conflict => report.damaged.push(key),
    }
    Ok(())
}
/// Note in the checksum list when the original `source` was last changed, for the copy
/// `kept_copy` just made or compared (its file), or, for a first copy (`target`) the
/// quick check passed, only where no date is noted yet (copies from before dates were noted).
/// The saved copy's own date stays the time it was written, which the quick checks go
/// by; a restore gives the file this date back.
fn date_kept(ledger: &mut Ledger, root: &Path, kept: &Kept, target: &Path, source: &Path) {
    let (file, only_missing) = match (&kept.file, &kept.sha256) {
        (Some(file), Some(_)) => (file.as_path(), false),
        (None, _) if kept.added == Added::Same && kept.source_sha256.is_none() => (target, true),
        _ => return,
    };
    let (Ok(key), Ok(meta)) = (ledger_key(file, root), fs::metadata(source)) else {
        return;
    };
    let ns = meta
        .mtime()
        .saturating_mul(1_000_000_000)
        .saturating_add(meta.mtime_nsec());
    ledger.date(&key, ns, only_missing);
}
/// Files of a backup tree that are data (not its ledger, notes, partial files or the
/// folder of damaged copies), with their ledger keys.
fn tree_files(root: &Path) -> Result<Vec<(String, PathBuf)>> {
    let mut out = vec![];
    if !root.is_dir() {
        return Ok(out);
    }
    walk(root, &mut |path| {
        let key = ledger_key(path, root)?;
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        if !(key == QUARANTINE
            || key.starts_with(&format!("{QUARANTINE}/"))
            || key.starts_with(&format!("{}/", inventory::FOLDER))
            || ledger_file(&key)
            || metadata_name(&name))
        {
            out.push((key, path.to_path_buf()));
        }
        Ok(())
    })?;
    Ok(out)
}
/// The monthly deep audit: read every file again and compare it with its recorded
/// checksum, whatever its size and dates say (silent bit rot keeps both).
/// Ledger entries whose file is gone from `root` (an add-only backup never removes one).
/// Partial files a cut-off run left are removed on the way (see `clear_partials`).
fn missing_from(root: &Path, ledger: &Ledger, report: &mut Integrity) -> Result<()> {
    clear_partials(root)?;
    let present: std::collections::BTreeSet<String> =
        tree_files(root)?.into_iter().map(|(key, _)| key).collect();
    // Whatever its date: an archive moved to another drive is a new folder with older records,
    // so a record from before the folder was made does not make a lost file the USB drive's.
    for key in ledger.keys() {
        if !present.contains(key) && !report.missing.contains(key) {
            report.missing.push(key.clone());
        }
    }
    Ok(())
}
/// Remove the partial copies (`.neko-<16 hex>.neko-part`, see `partial_name`) in a
/// backup tree. Called by the tree's one writer (it holds the tree's lock), so every one
/// found was left by a run that was cut off. One whose file is copied again would be
/// replaced then, but one whose source was deleted or renamed meanwhile would stay for
/// good, as big as the file. Returns how many went.
fn clear_partials(root: &Path) -> Result<usize> {
    let partial = regex::Regex::new(r"^\.neko-[0-9a-f]{16}\.neko-part$")
        .map_err(|_| Error::new("Invalid partial-file pattern"))?;
    let mut found = vec![];
    if root.is_dir() {
        walk(root, &mut |path| {
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            if partial.is_match(&name) {
                found.push(path.to_path_buf());
            }
            Ok(())
        })?;
    }
    for path in &found {
        fs::remove_file(common::safe(path)?)?;
    }
    if !found.is_empty() {
        let said = counted(
            found.len(),
            &Forms::new(
                "Deleted {count} unfinished copy that a cut-off backup left in {folder}.",
                "Deleted {count} unfinished copies that a cut-off backup left in {folder}.",
            ),
            &[("folder", &Technical(root.display()))],
        );
        println!("{said}");
    }
    Ok(found.len())
}
fn audit(root: &Path, ledger: &Ledger, report: &mut Integrity) -> Result<()> {
    missing_from(root, ledger, report)?;
    for (key, path) in tree_files(root)? {
        match ledger.get(&key) {
            Some(entry) => {
                if digest_once(&path)? != entry.sha256 && !report.damaged.contains(&key) {
                    report.damaged.push(key);
                }
            }
            None => report.unverified += 1,
        }
    }
    Ok(())
}
/// Write the run's inventory of live files. A failure stops nothing else (the copies
/// are made), but it is returned: the run is then incomplete, as the restore's newest
/// list no longer covers it (the restore says so, see inventory::LAST_RUN).
fn save_inventory(root: &Path, live: &Inventory, ledger: &Ledger, what: &str) -> Option<String> {
    let result = inventory::write(root, live, ledger);
    let problem = result.as_ref().err().map(|e| {
        filled(
            "{what}: the list of the files you have now couldn't be saved ({error}). Until a later backup saves one, a restore \"as of the last backup\" can't include this backup's new files",
            &[("what", &what), ("error", &e)],
        )
    });
    match result {
        Ok((path, true)) => println!(
            "{}",
            counted(
                live.len(),
                &Forms::new(
                    "{what}: saved the list of the {count} file you have now ({list}).",
                    "{what}: saved the list of the {count} files you have now ({list}).",
                ),
                &[("what", &what), ("list", &Technical(path.display()))],
            )
        ),
        Ok((path, false)) => println!("{}", unchanged_list_said(what, live.len(), &path)),
        Err(_) => println!("{}.", problem.as_deref().unwrap_or_default()),
    }
    problem
}
/// What a run says when its files are the same as in the last list.
fn unchanged_list_said(what: &str, count: usize, list: &Path) -> String {
    counted(
        count,
        &Forms::new(
            "{what}: the {count} file you have now is the same as in the last list ({list}), so no new list was written.",
            "{what}: the {count} files you have now are the same as in the last list ({list}), so no new list was written.",
        ),
        &[("what", &what), ("list", &Technical(list.display()))],
    )
}
/// Note that a run starts copying into the tree at `root` (inventory::begin). When the
/// note can't be written, the run goes on and is reported incomplete.
fn begin_run(root: &Path) -> Option<String> {
    inventory::begin(root).err().map(|e| {
        let said = filled(
            "The backup couldn't note that it started ({error}), so a restore can't tell whether the newest list of files covers this backup",
            &[("error", &e)],
        );
        println!("{said}.");
        said
    })
}
fn quarantine_folder(root: &Path) -> PathBuf {
    root.join(QUARANTINE).join(
        chrono::DateTime::from_timestamp(common::now() as i64, 0)
            .map(|d| d.format("%Y%m%dT%H%M%SZ").to_string())
            .unwrap_or_default(),
    )
}
/// The archive copy and what its checksum checks found.
pub fn archive_checked(
    source: &Path,
    archive: &Path,
    apply: bool,
    age: u64,
    check: Check,
) -> Result<(u64, Integrity)> {
    archive_with(source, archive, apply, Some(age), check, true)
}
/// The quiesced-copy mode of `archive_with`: with Immich's writers verified stopped,
/// no file can be half-written, so every original is copied whatever its age (the
/// 60-second minimum applies only to the settling mode, `Some(age)`).
const QUIESCED: Option<u64> = None;
/// The archive copy. `settle`: files changed this recently (seconds) wait for the next
/// run, as they may still be being written; None while Immich is stopped (nothing can
/// be writing them then), so every original is copied. `list`: write the inventory of
/// live files (the nightly run's first pass, with Immich still running, leaves it to the
/// second).
fn archive_with(
    source: &Path,
    archive: &Path,
    apply: bool,
    settle: Option<u64>,
    check: Check,
    list: bool,
) -> Result<(u64, Integrity)> {
    if settle.is_some_and(|age| age < 60) {
        return Err(Error::new(
            "The photo backup must wait at least 60 seconds after a file's last change",
        ));
    }
    let (source, archive) = separate(source, archive)?;
    common::directory(&archive, 0o755)?;
    let ledger = if apply {
        Ledger::open_waiting(&archive, LEDGER_WAIT)?
    } else {
        Ledger::read(&archive)?
    };
    // The run is pending until its files, checksums and list of files are all written.
    let begun = apply.then(|| begin_run(&archive)).flatten();
    let report = Integrity {
        list_problem: begun,
        began: archive_began(&archive, &ledger),
        ..Default::default()
    };
    let quarantine = quarantine_folder(&archive);
    // What a change of shape replaced (a file that became a folder, or back) is kept in
    // REPLACED/<when>/ at the archive's root, as the Nextcloud copy does.
    let when = chrono::Utc::now().format("%Y%m%dT%H%M%SZ").to_string();
    let mut run = ArchiveRun {
        source,
        archive,
        apply,
        settle,
        check,
        ledger,
        report,
        live: Inventory::default(),
        quarantine,
        when,
        copied: 0,
        versions: 0,
        waiting: 0,
        in_use: 0,
        replaced: 0,
    };
    for section in ["upload", "library"] {
        let root = run.source.join(section);
        common::safe(&root)?;
        if !root.exists() {
            continue;
        }
        if !root.is_dir() {
            return Err(Error::new(
                "One of Immich's photo folders is a file, not a folder",
            ));
        }
        // Every regular file in Immich's upload and library folders is kept, whatever
        // its name or format, so formats Immich adds later are backed up too. Symlinks
        // and special files still stop the run (walk), and every copy is checked.
        walk(&root, &mut |path| run.one_file(path))?;
    }
    run.finish(list)?;
    run.say();
    Ok((run.copied, run.report))
}
/// One archive copy in progress: where it copies, and what it has counted so far.
struct ArchiveRun {
    source: PathBuf,
    archive: PathBuf,
    apply: bool,
    settle: Option<u64>,
    check: Check,
    ledger: Ledger,
    report: Integrity,
    /// The live originals, each with the archive copy that holds it (see inventory.rs).
    live: Inventory,
    quarantine: PathBuf,
    when: String,
    copied: u64,
    /// Changed files kept as dated versions.
    versions: u64,
    /// Files changed in the last `settle` seconds (still being written) wait for the
    /// next run; files that changed or went away while being copied are left for it too.
    waiting: u64,
    in_use: u64,
    /// Saved files moved aside by a change of shape.
    replaced: usize,
}
impl ArchiveRun {
    /// One original found in Immich's folders.
    fn one_file(&mut self, path: &Path) -> Result<()> {
        let meta = match fs::metadata(path) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                self.in_use += 1;
                return Ok(());
            }
            found => found?,
        };
        // A photo dated ahead of the clock (a camera set wrong) is archived now: the
        // copy is verified anyway, and its date may not come for years.
        let modified = meta.mtime() as f64 + meta.mtime_nsec() as f64 / 1e9;
        let relative = path.strip_prefix(&self.source).map_err(|_| {
            Error::new("NekoServer couldn't tell where a file belongs in the backup")
        })?;
        let target = self.archive.join(relative);
        if self
            .settle
            .is_some_and(|age| common::settling(modified, age as f64))
        {
            self.waiting += 1;
            // Still live: its earlier copy (if any) stays in the inventory.
            self.live.add(&target, &self.archive);
            return Ok(());
        }
        if !path_fits(&target) {
            // Left out and named; its earlier copy (if any) stays in the inventory.
            self.report
                .too_long
                .push(relative.to_string_lossy().to_string());
            self.live.add(&target, &self.archive);
            return Ok(());
        }
        if !self.clear_the_way(relative)? {
            self.copied += 1;
            return Ok(());
        }
        self.keep(path, &target)
    }
    /// A saved file where one of the original's folders must go, or a saved folder
    /// where it must go: moved aside (kept, never deleted), or the archive could never
    /// copy this file again. False on a dry run that found something in the way.
    fn clear_the_way(&mut self, relative: &Path) -> Result<bool> {
        let in_way = in_the_way(&self.archive, relative);
        if in_way.is_empty() {
            return Ok(true);
        }
        if !self.apply {
            return Ok(false);
        }
        let history = self.archive.join(REPLACED).join(&self.when);
        for object in &in_way {
            self.replaced += move_aside(
                object,
                &self.archive,
                &history,
                &mut self.ledger,
                &self.archive,
            )?;
        }
        Ok(true)
    }
    /// Copies (or checks) one original into the archive and records it.
    fn keep(&mut self, path: &Path, target: &Path) -> Result<()> {
        let key = ledger_key(target, &self.archive)?;
        let expected = self.ledger.get(&key).map(|e| e.sha256.clone());
        // Deleted, renamed or changed while it was copied (Immich at work, someone
        // tidying up): left for the next run, as the Nextcloud copy does.
        let copy = kept_copy(
            path,
            target,
            self.apply,
            0o644,
            self.check,
            expected.as_deref(),
        );
        let kept = match copy {
            Ok(kept) => kept,
            Err(e) if in_use_now(&e, path) => {
                self.in_use += 1;
                if path.exists() {
                    self.live.add(target, &self.archive);
                }
                return Ok(());
            }
            Err(e) => return Err(e),
        };
        self.live.add(target, &self.archive);
        self.count(&kept, &key, expected.as_deref(), (path, target))?;
        if kept.first_damaged {
            self.report.damaged.push(key);
        }
        // Read once: the audit and the USB check below need not read it again.
        if let (Some(file), Some(sha)) = (&kept.file, &kept.sha256) {
            remember_digest(file, sha);
        }
        if self.apply {
            record_kept(&mut self.ledger, &self.archive, &kept, &mut self.report)?;
            date_kept(&mut self.ledger, &self.archive, &kept, target, path);
        }
        Ok(())
    }
    /// Counts what the copy found, repairing a damaged archive file from its original.
    fn count(
        &mut self,
        kept: &Kept,
        key: &str,
        expected: Option<&str>,
        (path, target): (&Path, &Path),
    ) -> Result<()> {
        match kept.added {
            Added::New => self.copied += 1,
            Added::Version => self.versions += 1,
            Added::Same => {}
            // The Immich original still matches what was recorded: it is the
            // trusted copy, so the damaged archive file is replaced from it.
            Added::Damaged if self.apply && kept.source_sha256.as_deref() == expected => {
                match replace_damaged(path, target, &self.quarantine.join(key)) {
                    Ok(()) => self.report.repaired += 1,
                    // Changed (or gone) while it was copied: like any file in use,
                    // copied next time; the damaged copy is kept aside.
                    Err(e) if in_use_now(&e, path) => self.in_use += 1,
                    Err(e) => return Err(e),
                }
            }
            Added::Damaged => self.report.damaged.push(key.to_string()),
        }
        Ok(())
    }
    /// Checks the archive against its ledger and publishes the ledger and the list.
    fn finish(&mut self, list: bool) -> Result<()> {
        if !self.apply {
            return Ok(());
        }
        if self.check == Check::Full {
            audit(&self.archive, &self.ledger, &mut self.report)?;
        } else {
            missing_from(&self.archive, &self.ledger, &mut self.report)?;
        }
        // Published after every file it lists.
        self.ledger.save()?;
        if list {
            self.report.list_problem =
                save_inventory(&self.archive, &self.live, &self.ledger, "Photo backup")
                    .or(self.report.list_problem.take());
        }
        Ok(())
    }
    /// The run's summary lines.
    fn say(&self) {
        self.report.print("Photo backup");
        if self.versions > 0 {
            println!(
                "{}",
                counted(
                    self.versions,
                    &Forms::new(
                        "Photo backup: {count} changed file was saved as a new dated version. The earlier copy is kept.",
                        "Photo backup: {count} changed files were saved as new dated versions. The earlier copies are kept.",
                    ),
                    &[],
                )
            );
        }
        if !self.report.too_long.is_empty() {
            println!(
                "Photo backup: {}",
                too_long_said(&PHOTOS, &self.report.too_long)
            );
        }
        if self.replaced > 0 {
            println!(
                "{}",
                counted(
                    self.replaced,
                    &REPLACED_SAID,
                    &[(
                        "aside",
                        &Technical(self.archive.join(REPLACED).join(&self.when).display())
                    )]
                )
            );
        }
        if self.waiting > 0 {
            let seconds = counted(self.settle.unwrap_or(0), &common::SECONDS, &[]);
            println!(
                "{}",
                counted(
                    self.waiting,
                    &Forms::new(
                        "Photo backup: {count} file changed in the last {seconds} and may still be being written. The next backup copies it.",
                        "Photo backup: {count} files changed in the last {seconds} and may still be being written. The next backup copies them.",
                    ),
                    &[("seconds", &seconds)],
                )
            );
        }
        if self.in_use > 0 {
            println!(
                "{}",
                counted(
                    self.in_use,
                    &Forms::new(
                        "Photo backup: {count} file was changed, moved or deleted while it was being copied. The next backup copies it if it is still there.",
                        "Photo backup: {count} files were changed, moved or deleted while they were being copied. The next backup copies them if they are still there.",
                    ),
                    &[],
                )
            );
        }
        println!(
            "Archive: {} new verified originals{}",
            self.copied,
            if self.apply {
                ""
            } else {
                " identified (dry run)"
            }
        );
    }
}
/// When the photo archive at `archive` began: its folder made, or its oldest record. An
/// archive moved to another drive is a new folder that keeps its records.
fn archive_began(archive: &Path, ledger: &Ledger) -> Option<f64> {
    common::born(archive)
        .into_iter()
        .chain(oldest_record(ledger))
        .reduce(f64::min)
}
/// When the oldest record of a checksum list was made; None for an empty list.
fn oldest_record(ledger: &Ledger) -> Option<f64> {
    ledger
        .entries()
        .map(|(_, entry)| entry.verified_at)
        .reduce(f64::min)
}
/// How a ledger entry says its file is the USB drive's alone (a dated version added there
/// by `histories_apart`): never taken back into the HDD archive's ledger, which would
/// then expect the file on the HDD.
const USB_ONLY: &str = "usb";
/// The weekly copy's USB drive (found by its UUID) is not there. The message says how to
/// choose another drive (STORAGE.md, "Another USB drive"), as a failed USB drive is often
/// replaced by a new one. A report saves it with its id ("usb_missing", `reason_id`);
/// known_fixes.py still matches its first words in a reason saved without one.
pub(crate) const USB_MISSING: &str = "The USB backup drive you chose at setup is not connected. Connect it. If you replaced it with a new one, remove \"external_backup_uuid\" under \"photos\" in my-config.json, then run setup again to choose it: sudo bash install.sh";
/// Whether the USB ledger records a dated version of `key` (`name.neko-<stamp>.ext` in
/// the same folder) with this checksum.
fn holds_version(theirs: &Ledger, key: &str, sha256: &str) -> bool {
    let (folder, name) = match key.rsplit_once('/') {
        Some((folder, name)) => (format!("{folder}/"), name),
        None => (String::new(), key),
    };
    let (stem, ext) = version_parts(name);
    let prefix = format!("{stem}.neko-");
    theirs.entries().any(|(other, entry)| {
        entry.sha256 == sha256
            && other
                .strip_prefix(&folder)
                .is_some_and(|n| !n.contains('/') && n.starts_with(&prefix) && n.ends_with(&ext))
    })
}
/// Two intact histories of one file, told apart from damage: this HDD archive was made
/// anew (after a new HDD, say) and holds the file's current content under its plain
/// name, while the USB drive keeps the first version it ever saw under that name, the
/// later ones dated beside it. When each copy matches its own record and the USB's
/// record is from before this archive began, the archive's content is added to the USB
/// drive as a dated version (unless it holds it already) and noted as the newest, so
/// nothing is lost and neither copy is called damaged. True when so.
#[allow(clippy::too_many_arguments)]
fn histories_apart(
    key: &str,
    hdd: &Path,
    usb: &Path,
    ledger: &Ledger,
    theirs: &mut Ledger,
    archive_since: f64,
    dest: &Path,
    apply: bool,
) -> Result<bool> {
    let (Some(ours), Some(record)) = (ledger.get(key).cloned(), theirs.get(key).cloned()) else {
        return Ok(false);
    };
    if record.verified_at >= archive_since || !usb.is_file() {
        return Ok(false);
    }
    if digest_once(hdd)? != ours.sha256 || common::digest(usb)? != record.sha256 {
        return Ok(false);
    }
    if holds_version(theirs, key, &ours.sha256) {
        return Ok(true);
    }
    let stamp = chrono::DateTime::from_timestamp(common::now() as i64, 0)
        .map(|d| d.format("%Y%m%dT%H%M%SZ").to_string())
        .unwrap_or_else(|| (common::now() as i64).to_string());
    let mut versioned = version_name(usb, &stamp);
    let mut n = 1;
    while versioned.exists() {
        versioned = version_name(usb, &format!("{stamp}-{n}"));
        n += 1;
    }
    let parent = usb.parent().unwrap_or(dest);
    let name = usb
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let (stem, ext) = version_parts(&name);
    if format!("{stem}{ext}") != name {
        remember_name(parent, &stem, &name, apply)?;
    }
    verified_copy(hdd, &versioned, apply, 0o644)?;
    let version = versioned
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    remember_version(parent, &version, &name, apply)?;
    mark_latest(usb, &version, apply)?;
    if apply {
        let entry = ledger::Entry {
            sha256: ours.sha256.clone(),
            size: fs::metadata(hdd)?.len(),
            verified_at: common::now(),
            how: USB_ONLY.to_string(),
            mtime_ns: ours.mtime_ns,
        };
        theirs.adopt(&ledger_key(&versioned, dest)?, &entry)?;
    }
    Ok(true)
}
/// How long the archive and the weekly USB copy wait for each other's hold on the HDD
/// archive's checksum ledger (a first big archive run can take hours).
const LEDGER_WAIT: std::time::Duration = std::time::Duration::from_secs(6 * 3600);
/// The names already on `dest` (an exFAT drive), so a new name that differs from one of
/// them only in case is left out too (`case_clash`, `remember_kept`).
fn names_on(dest: &Path) -> Result<std::collections::HashMap<String, String>> {
    let mut seen = std::collections::HashMap::new();
    walk(dest, &mut |path| {
        if let Some(rest) = path.strip_prefix(dest).ok().and_then(Path::to_str) {
            remember_kept(rest, &mut seen);
        }
        Ok(())
    })?;
    Ok(seen)
}
/// exFAT can't store `key` beside the names in `seen`: a name it refuses (`fat_safe`) or
/// one that differs from another only in case. Without this check the weekly photo copy
/// to an exFAT drive would stop at the first such name, and two photos named alike
/// (`IMG_1.JPG`, `img_1.jpg`) would share one file there: the second never copied, or
/// each week one "repaired" over the other.
fn exfat_refuses(key: &str, seen: &mut std::collections::HashMap<String, String>) -> bool {
    !fat_safe(Path::new(key)) || case_clash(key, seen).is_some()
}
/// The photos an exFAT USB drive can't hold, listed on it (shared.json "left_out"): its
/// checksum list and lists of files still name them, as the HDD's do, so without this
/// list a restore from the drive would call them missing copies and offer to repair
/// them, though they are safe on the HDD. On any other drive there is such a list only
/// for photos whose path would be too long there (`path_fits`), or that it has no room for.
fn note_left_out(dest: &Path, exfat: bool, left: &[String]) -> Result<()> {
    let path = dest.join(common::shared("left_out", "file"));
    if !exfat {
        if fs::symlink_metadata(&path).is_ok() {
            fs::remove_file(&path)?;
        }
        return Ok(());
    }
    let note = json!({"format": common::shared("left_out", "format"), "files": left});
    common::atomic(&path, &serde_json::to_vec(&note)?, 0o600)
}
/// Mirror the HDD photo archive to the USB drive, checking both copies against the
/// archive's checksum ledger (recorded when each file was first verified):
///
/// | HDD copy | USB copy | what happens                                              |
/// |----------|----------|-----------------------------------------------------------|
/// | matches  | matches  | nothing                                                   |
/// | matches  | differs  | USB copy moved to `neko-damaged/<time>/`, copied again    |
/// | differs  | matches  | USB copy kept; the HDD file is reported as damaged         |
/// | differs  | differs  | both kept untouched; reported as a critical failure       |
///
/// A file without a recorded checksum is unverified: when both copies agree, their
/// checksum is recorded; when they differ, both are kept and it is reported.
/// Size and dates only let unchanged files be skipped; files named by a
/// current-version note are read every week and everything in the monthly check (`Full`).
/// The archive's notes and ledger are mirrored after the files they describe.
///
/// On an exFAT drive (`exfat`), files whose names it can't store are left out and listed
/// (`Integrity::unstorable`).
fn mirror_on(
    source: &Path,
    dest: &Path,
    apply: bool,
    check: Check,
    exfat: bool,
    free: fn(&Path) -> Result<u128>,
) -> Result<(u64, Integrity)> {
    let (source, dest) = separate(source, dest)?;
    let mut ledger = if apply {
        Ledger::open_waiting(&source, LEDGER_WAIT)?
    } else {
        Ledger::read(&source)?
    };
    // The run is pending until its files, checksums and list of files are all written
    // (only where the HDD archive keeps lists: then this copy gets them too).
    let begun = (apply && source.join(inventory::FOLDER).is_dir())
        .then(|| begin_run(&dest))
        .flatten();
    let mut report = Integrity {
        list_problem: begun,
        ..Default::default()
    };
    let quarantine = quarantine_folder(&dest);
    let files = tree_files(&source)?;
    // Saved files the HDD archive moved aside since the last copy: moved the same way
    // here first, so they never stand in the way of what took their place.
    let followed = follow_moves(&source, &dest, &files, &ledger, apply)?;
    if followed > 0 {
        println!(
            "{}",
            counted(
                followed,
                &Forms::new(
                    "USB copy: {count} saved file that the photo backup set aside (in {aside}/) was moved the same way on the USB backup drive.",
                    "USB copy: {count} saved files that the photo backup set aside (in {aside}/) were moved the same way on the USB backup drive.",
                ),
                &[("aside", &Technical(REPLACED))],
            )
        );
    }
    // The USB copy's own ledger: its records stay, also when the HDD's ledger was lost
    // or is incomplete (they say which copy is good), and the HDD's ledger takes back
    // the ones it lacks. Two ledgers recording different checksums decide nothing.
    // When this HDD archive's own records begin: a USB record from before that is the
    // USB drive's own history (the archive was made anew, after a new HDD, say), never
    // something this archive lost. Its folder's age does not say: an archive moved to
    // another drive is a new folder, and a file it lost since would pass for USB history.
    let archive_since = oldest_record(&ledger).unwrap_or(f64::INFINITY);
    let usb_ledger = open_usb_ledger(&dest, apply)?;
    let conflicting = adopt_usb_records(
        &mut ledger,
        usb_ledger.as_ref(),
        &files,
        archive_since,
        &mut report,
    )?;
    let (noted, notes) = version_notes(&source)?;
    let mut seen = if exfat && dest.is_dir() {
        names_on(&dest)?
    } else {
        Default::default()
    };
    let mut run = UsbMirror {
        source,
        dest,
        apply,
        check,
        quarantine,
        archive_since,
        ledger,
        usb_ledger,
        report,
        conflicting,
        noted,
        copied: 0,
        free,
    };
    for (key, path) in &files {
        if exfat && exfat_refuses(key, &mut seen) {
            run.report.unstorable.push(key.clone());
            continue;
        }
        run.one_file(key, path)?;
    }
    run.gone_from_hdd(&files)?;
    if apply {
        run.finish(&notes, exfat)?;
    }
    run.say();
    Ok((run.copied, run.report))
}
/// The USB drive's own checksum list, None when it has none it can read: an unreadable
/// one is never written over but moved aside (kept), and a new one is started from the
/// HDD's.
fn open_usb_ledger(dest: &Path, apply: bool) -> Result<Option<Ledger>> {
    let error = match Ledger::read(dest) {
        Ok(found) => return Ok(Some(found)),
        Err(e) => e,
    };
    println!("{}", filled(
        "USB copy: the USB backup drive's list of checksums couldn't be read ({error}). It is kept as {name}, and a new one is started.",
        &[
            ("error", &error),
            ("name", &Technical(format!("{LEDGER}.unreadable-*"))),
        ],
    ));
    if apply && dest.join(LEDGER).exists() {
        let aside = quarantine_folder(dest);
        let stamp = aside
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        fs::rename(
            dest.join(LEDGER),
            dest.join(format!("{LEDGER}.unreadable-{stamp}")),
        )?;
    }
    Ok(None)
}
/// Takes the USB drive's records back into the HDD's ledger, and returns the files whose
/// two records disagree.
fn adopt_usb_records(
    ledger: &mut Ledger,
    usb_ledger: Option<&Ledger>,
    files: &[(String, PathBuf)],
    archive_since: f64,
    report: &mut Integrity,
) -> Result<std::collections::BTreeSet<String>> {
    // A USB record for a file this archive holds without a record of its own: the
    // archive's ledger was lost (or is short), so the USB's records are taken back, every
    // one. Without such a file the archive is complete, and a record older than it is
    // the USB drive's own history.
    let on_hdd: std::collections::BTreeSet<&String> = files.iter().map(|(k, _)| k).collect();
    let ledger_lost = usb_ledger
        .into_iter()
        .flat_map(Ledger::entries)
        .any(|(key, _)| on_hdd.contains(key) && ledger.get(key).is_none());
    let mut conflicting = std::collections::BTreeSet::new();
    for (key, entry) in usb_ledger.into_iter().flat_map(Ledger::entries) {
        // Given up as lost in the recovery menu: the USB's record brings nothing back.
        if ledger.retired_as(key, &entry.sha256) {
            continue;
        }
        let usb_only = entry.how == USB_ONLY || (!ledger_lost && entry.verified_at < archive_since);
        if ledger.get(key).is_none() && usb_only {
            report.usb_only += 1;
            continue;
        }
        if ledger.adopt(key, entry)? == Recorded::Conflict {
            conflicting.insert(key.clone());
        }
    }
    Ok(conflicting)
}
/// The files a current-version note names (what "restore newest" will take), and the
/// notes themselves with the lists of shortened versions' full names.
fn version_notes(source: &Path) -> Result<(std::collections::BTreeSet<String>, Vec<PathBuf>)> {
    let mut noted = std::collections::BTreeSet::new();
    let mut notes = vec![];
    walk(source, &mut |path| {
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        if name == NAMES {
            notes.push(path.to_path_buf()); // full names of shortened versions
        } else if name.starts_with('.') && name.ends_with(".neko-latest") {
            let named = String::from_utf8(common::bytes(path, 4096)?).map_err(|_| {
                Error::new("NekoServer couldn't read its note of a file's newest version")
            })?;
            let folder = path.parent().unwrap_or(source);
            // The name exactly as mark_latest wrote it, not trimmed: a name with a leading space
            // (" song.mp3") must still have its current copy checked by checksum.
            noted.insert(ledger_key(&folder.join(&named), source)?);
            notes.push(path.to_path_buf());
        }
        Ok(())
    })?;
    Ok((noted, notes))
}
/// Copies the version notes onto the USB drive where they differ.
fn copy_notes(source: &Path, dest: &Path, notes: &[PathBuf]) -> Result<()> {
    for note in notes {
        let target = dest.join(ledger_key(note, source)?);
        let text = common::bytes(note, 4_000_000)?;
        if common::bytes(&target, 4_000_000).ok().as_deref() != Some(text.as_slice()) {
            if let Some(parent) = target.parent() {
                common::directory(parent, 0o755)?;
            }
            common::atomic(&target, &text, 0o644)?;
        }
    }
    Ok(())
}
/// One copy of the HDD archive onto a USB drive in progress.
struct UsbMirror {
    source: PathBuf,
    dest: PathBuf,
    apply: bool,
    check: Check,
    quarantine: PathBuf,
    archive_since: f64,
    ledger: Ledger,
    usb_ledger: Option<Ledger>,
    report: Integrity,
    /// Files whose HDD and USB records disagree.
    conflicting: std::collections::BTreeSet<String>,
    /// Files a current-version note names: always checked by checksum.
    noted: std::collections::BTreeSet<String>,
    copied: u64,
    /// The room left on a drive (common::free_bytes; tests give a full one).
    free: fn(&Path) -> Result<u128>,
}
impl UsbMirror {
    /// One file of the HDD archive.
    fn one_file(&mut self, key: &str, path: &Path) -> Result<()> {
        let target = self.dest.join(key);
        if !path_fits(&target) {
            self.report.too_long.push(key.to_string());
            return Ok(());
        }
        if self.conflicting.contains(key) {
            return self.records_disagree(key, path, &target);
        }
        let recorded = self.ledger.get(key).map(|e| e.sha256.clone());
        if !target.exists() {
            return self.copy_new(key, path, &target, recorded.as_deref());
        }
        if !target.is_file() {
            return Err(Error::new(
                "Something that is not a normal file is in the place where the backup keeps this file's copy",
            ));
        }
        let verify = self.check == Check::Full || self.noted.contains(key);
        if !verify && copied_since_change(&fs::metadata(path)?, &fs::metadata(&target)?) {
            if recorded.is_none() {
                self.report.unverified += 1;
            }
            return Ok(());
        }
        self.compare(key, (path, &target), recorded)
    }
    /// A file whose two records disagree: settled when the two copies' histories went
    /// apart, else named.
    fn records_disagree(&mut self, key: &str, path: &Path, target: &Path) -> Result<()> {
        let apart = match self.usb_ledger.as_mut() {
            Some(theirs) => histories_apart(
                key,
                path,
                target,
                &self.ledger,
                theirs,
                self.archive_since,
                &self.dest,
                self.apply,
            )?,
            None => false,
        };
        if !apart {
            self.report.disagree.push(key.to_string());
        }
        Ok(())
    }
    /// A file not on the USB drive yet. Never copies a damaged archive file onto it.
    fn copy_new(
        &mut self,
        key: &str,
        path: &Path,
        target: &Path,
        recorded: Option<&str>,
    ) -> Result<()> {
        if let Some(expected) = recorded {
            if digest_once(path)? != expected {
                self.report.damaged.push(key.to_string());
                return Ok(());
            }
        } else {
            self.report.unverified += 1;
        }
        // A new file bigger than the room left is not begun; one that runs out of room
        // part-way is left out the same way, and the smaller backups after it go on.
        let full = (self.free)(&self.dest)
            .is_ok_and(|free| no_room_for(fs::metadata(path).map_or(0, |m| m.len()), free));
        let copied = if full {
            Err(std::io::Error::from_raw_os_error(libc::ENOSPC).into())
        } else {
            verified_copy(path, target, self.apply, 0o644)
        };
        match copied {
            Ok(_) => self.copied += 1,
            Err(e) if common::drive_full(&e) => self.report.no_room.push(key.to_string()),
            Err(e) => return Err(e),
        }
        Ok(())
    }
    /// Checks both copies of a file against its record: repairs a damaged USB copy, and
    /// records the checksum both copies agree on when there was none.
    fn compare(
        &mut self,
        key: &str,
        (path, target): (&Path, &Path),
        recorded: Option<String>,
    ) -> Result<()> {
        let (hdd, usb) = (digest_once(path)?, common::digest(target)?);
        match recorded {
            Some(expected) => match (hdd == expected, usb == expected) {
                (true, true) => {}
                (true, false) => {
                    if self.apply {
                        replace_damaged(path, target, &self.quarantine.join(key))?;
                    }
                    self.report.repaired += 1;
                }
                (false, true) => self.report.damaged.push(key.to_string()),
                (false, false) => self.report.both_damaged.push(key.to_string()),
            },
            None if hdd == usb => {
                if self.apply
                    && self
                        .ledger
                        .record(key, &hdd, fs::metadata(path)?.len(), "agreed")?
                        == Recorded::New
                {
                    self.report.newly_verified += 1;
                } else if !self.apply {
                    self.report.unverified += 1;
                }
            }
            None => self.report.disagree.push(key.to_string()),
        }
        Ok(())
    }
    /// Files the ledger expects that are gone from the HDD archive: the USB copy, if it
    /// still matches, is kept (repair from it in the recovery menu); if it is gone or
    /// damaged too, no good copy is left.
    fn gone_from_hdd(&mut self, files: &[(String, PathBuf)]) -> Result<()> {
        let present: std::collections::BTreeSet<&String> = files.iter().map(|(k, _)| k).collect();
        let gone: Vec<(String, String, f64)> = self
            .ledger
            .keys()
            .filter(|k| !present.contains(k) && !self.conflicting.contains(*k))
            .map(|k| {
                let entry = self.ledger.get(k);
                (
                    k.clone(),
                    entry.map(|e| e.sha256.clone()).unwrap_or_default(),
                    entry.map(|e| e.verified_at).unwrap_or(f64::INFINITY),
                )
            })
            .collect();
        for (key, expected, verified_at) in gone {
            let usb = self.dest.join(&key);
            let intact = usb.is_file() && common::digest(&usb)? == expected;
            if intact && verified_at < self.archive_since {
                // Recorded before this archive was made: the USB drive's own history, never
                // something this archive lost.
                self.report.usb_only += 1;
            } else if intact {
                self.report.missing.push(key);
            } else {
                self.report.both_damaged.push(key);
            }
        }
        Ok(())
    }
    /// Writes the notes, the lists of files and the ledgers, after the files they name.
    fn finish(&mut self, notes: &[PathBuf], exfat: bool) -> Result<()> {
        clear_partials(&self.dest)?;
        copy_notes(&self.source, &self.dest, notes)?;
        // The inventories of live files, after the files they name.
        if let Err(e) = inventory::mirror(&self.source, &self.dest) {
            let said = filled(
                "The lists of your files couldn't be copied to the USB backup drive ({error}), so a restore from it can't use the newest list",
                &[("error", &e)],
            );
            println!("{said}.");
            self.report.list_problem = Some(said);
        }
        // Ledgers last: the HDD one with this run's agreements, then its USB copy, which
        // keeps every record it already had.
        self.ledger.save()?;
        self.ledger
            .publish_copy(&self.dest, self.usb_ledger.as_ref())?;
        // Photos too deep for this drive, or without room on it, are left out the same
        // way: a restore from it must not take them for lost copies.
        let left: Vec<String> = self
            .report
            .unstorable
            .iter()
            .chain(&self.report.too_long)
            .chain(&self.report.no_room)
            .cloned()
            .collect();
        note_left_out(&self.dest, exfat || !left.is_empty(), &left)?;
        // Only now is this copy's run complete (see inventory::begin).
        if self.report.list_problem.is_none() {
            inventory::finish_mirror(&self.source, &self.dest)?;
        }
        Ok(())
    }
    /// The run's summary lines.
    fn say(&self) {
        let report = &self.report;
        report.print("USB copy");
        if !report.too_long.is_empty() {
            println!("USB copy: {}", too_long_said(&PHOTOS, &report.too_long));
        }
        if !report.unstorable.is_empty() {
            println!(
                "{}",
                counted(
                    report.unstorable.len(),
                    &Forms::new(
                        "USB copy: {count} photo or video was not copied, because the USB backup drive (exFAT) can't store its name: it has a character exFAT refuses, or differs from another name only in upper and lower case. It is still in the photo backup on the media drive. A USB drive formatted as ext4 can store it: {files}",
                        "USB copy: {count} photos and videos were not copied, because the USB backup drive (exFAT) can't store their names: they have a character exFAT refuses, or differ from another name only in upper and lower case. They are still in the photo backup on the media drive. A USB drive formatted as ext4 can store them: {files}",
                    ),
                    &[("files", &listed_first(&report.unstorable, 20))],
                )
            );
        }
        println!(
            "{}",
            counted(
                self.copied,
                if self.apply {
                    &NEW_VERIFIED
                } else {
                    &NEW_VERIFIED_DRY
                },
                &[],
            )
        );
    }
}
/// For each saved file the HDD archive keeps in `REPLACED/<when>/<old place>` (see
/// archive_with) while the USB copy still has it at `<old place>`: move it there too, its
/// checksum moving with it in the USB drive's ledger. Only a USB file that holds what
/// was recorded for it moves; anything else stays and is reported by the copy as usual.
/// Folders it leaves empty go, so a file can take a folder's old name. Returns how many.
fn follow_moves(
    source: &Path,
    dest: &Path,
    files: &[(String, PathBuf)],
    ledger: &Ledger,
    apply: bool,
) -> Result<usize> {
    let prefix = format!("{REPLACED}/");
    let mut usb: Option<Option<Ledger>> = None;
    let mut moved = 0;
    for (key, _) in files {
        let Some((_, old)) = key.strip_prefix(&prefix).and_then(|r| r.split_once('/')) else {
            continue;
        };
        let (from, to) = (dest.join(old), dest.join(key));
        let Some(expected) = ledger.get(key) else {
            continue;
        };
        if fs::symlink_metadata(&to).is_ok()
            || !fs::symlink_metadata(&from).is_ok_and(|m| m.is_file())
            || common::digest(&from)? != expected.sha256
        {
            continue;
        }
        moved += 1;
        if !apply {
            continue;
        }
        // An unreadable USB ledger is set aside by the copy itself; the files still move.
        let usb_ledger = usb.get_or_insert_with(|| Ledger::open(dest).ok());
        let parent = to.parent().ok_or_else(|| {
            Error::new("NekoServer couldn't tell which folder the backup copy goes in")
        })?;
        common::directory(parent, 0o755)?;
        common::on_drive(&to)?;
        fs::rename(common::safe(&from)?, common::safe(&to)?)?;
        if let Some(l) = usb_ledger.as_mut().filter(|l| l.get(old).is_some()) {
            l.moved(old, key)?;
            l.save()?;
        }
        // Its current-version note, unless the HDD still has one there.
        let note = latest_marker(&from);
        if note.is_file() && !latest_marker(&source.join(old)).exists() {
            fs::remove_file(&note)?;
        }
        remove_emptied(source, dest, &from)?;
    }
    Ok(moved)
}
/// The folders above `from` (a file just moved away on the USB copy) that are no folder
/// on the HDD any more and that hold nothing now but backup notes: removed, notes too (they are
/// copied from the HDD, which keeps its own wherever it moved them).
fn remove_emptied(source: &Path, dest: &Path, from: &Path) -> Result<()> {
    let mut folder = from.parent();
    while let Some(dir) = folder.filter(|d| *d != dest && d.starts_with(dest)) {
        let rel = dir.strip_prefix(dest).map_err(|_| {
            Error::new("NekoServer couldn't tell where a file belongs in the backup")
        })?;
        if fs::symlink_metadata(source.join(rel)).is_ok_and(|m| m.is_dir()) {
            break;
        }
        for entry in fs::read_dir(dir)? {
            let path = entry?.path();
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            if metadata_name(&name) && fs::symlink_metadata(&path)?.is_file() {
                fs::remove_file(&path)?;
            }
        }
        if fs::remove_dir(dir).is_err() {
            break;
        }
        folder = dir.parent();
    }
    Ok(())
}
/// Keep the damaged copy aside (never delete) and put the verified file back.
/// A copy that failed because its source changed (or went) meanwhile: an app still at
/// work on it, as a live copy allows; anything else is a real failure.
fn in_use_now(e: &Error, source: &Path) -> bool {
    e.is(ErrorKind::SourceChanged) || !source.exists()
}
fn replace_damaged(source: &Path, target: &Path, quarantine: &Path) -> Result<()> {
    if let Some(parent) = quarantine.parent() {
        common::directory(parent, 0o700)?;
    }
    fs::rename(common::safe(target)?, common::safe(quarantine)?)?;
    verified_copy(source, target, true, 0o644)?;
    Ok(())
}
/// Nextcloud's own folder in its data folder, `appdata_<instance id>` (previews, caches):
/// named by `instanceid` in its config.php on the SSD, or, when that cannot be read, a
/// name of the form Nextcloud gives it (`appdata_oc` and 10 lowercase letters and
/// digits). Only that folder is Nextcloud's: a user named `appdata_alice` is a user.
pub(crate) fn nextcloud_internal(data: &Path) -> Option<String> {
    let config = common::bytes(
        &data.join("appdata/nextcloud/html/config/config.php"),
        1_000_000,
    )
    .ok()?;
    regex::Regex::new(r"'instanceid'\s*=>\s*'([a-z0-9]{2,40})'")
        .unwrap()
        .captures(&String::from_utf8_lossy(&config))
        .map(|c| format!("appdata_{}", &c[1]))
}
/// A file Nextcloud is still receiving: `<name>.ocTransferId<digits>.part`. Any other
/// name ending in .part is a user's own file and is backed up (capacity.py agrees).
pub(crate) fn nextcloud_upload_in_progress(name: &str) -> bool {
    regex::Regex::new(r"\.ocTransferId[0-9]+\.part$")
        .unwrap()
        .is_match(name)
}
pub(crate) fn is_nextcloud_internal(name: &str, known: Option<&str>) -> bool {
    match known {
        Some(own) => name == own,
        None => regex::Regex::new(r"^appdata_oc[a-z0-9]{10}$")
            .unwrap()
            .is_match(name),
    }
}
/// exFAT (and FAT) refuse some names Linux allows: `"*:<>?\|`, control characters,
/// and a trailing dot or space. Such files cannot be stored on that USB drive.
fn fat_safe(relative: &Path) -> bool {
    relative.components().all(|c| {
        let name = c.as_os_str().to_string_lossy();
        !name.chars().any(|ch| ch < ' ' || "\"*:<>?\\|".contains(ch))
            && !name.ends_with('.')
            && !name.ends_with(' ')
    })
}
/// exFAT also takes upper and lower case for the same letter: `Documents/report.pdf` and
/// `documents/report.pdf` would land in one folder, as two versions of one file, and a
/// restore could not tell them apart again. Every folder and file name of a path is
/// compared with the ones already copied this run (`seen`: lower case -> as written);
/// the first one keeps its place and a later one that differs only in case is left out.
/// Returns the earlier path it clashes with.
fn case_clash(path: &str, seen: &mut std::collections::HashMap<String, String>) -> Option<String> {
    let mut prefixes = vec![];
    let mut prefix = String::new();
    for part in path.split('/') {
        if !prefix.is_empty() {
            prefix.push('/');
        }
        prefix.push_str(part);
        prefixes.push(prefix.clone());
    }
    for p in &prefixes {
        if let Some(earlier) = seen.get(&p.to_lowercase()) {
            if earlier != p {
                return Some(earlier.clone());
            }
        }
    }
    for p in prefixes {
        seen.insert(p.to_lowercase(), p);
    }
    None
}
/// `shown` (`<user>/<path>`) as the drive spells it: each folder and file name as the
/// first one kept there wrote it (`seen`), for a name that differs from it only in case.
fn stored_spelling(shown: &str, seen: &std::collections::HashMap<String, String>) -> String {
    let mut stored = String::new();
    for part in shown.split('/') {
        let here = if stored.is_empty() {
            part.to_string()
        } else {
            format!("{stored}/{part}")
        };
        stored = seen.get(&here.to_lowercase()).cloned().unwrap_or(here);
    }
    stored
}
/// A live file `shown` that clashes on exFAT with the kept name `earlier` may be that
/// file renamed only in upper/lower case: when `earlier` is no longer among the live
/// files (`files`, the user's folder), its path as the drive spells it (below
/// `<user>/`), where its copy is kept. None when both names are live (two files exFAT
/// would merge). The caller takes it for the same file only while the drive still
/// holds its content. Without this, such a file would be left out every week, and a
/// restore "as of the last backup" would bring back neither name though its content is
/// on the drive.
fn renamed_in_case(
    files: &Path,
    shown: &str,
    earlier: &str,
    seen: &std::collections::HashMap<String, String>,
) -> Option<PathBuf> {
    let below_user = |path: &str| path.split_once('/').map(|(_, rest)| rest.to_string());
    if fs::symlink_metadata(files.join(below_user(earlier)?)).is_ok() {
        return None;
    }
    below_user(&stored_spelling(shown, seen)).map(PathBuf::from)
}
/// Names already kept on the USB drive (its files, and those its ledger lists) take
/// their place in the exFAT check before this week's files: an old `Documents/report.pdf`
/// that stays on the backup still clashes with a new `documents/report.pdf`.
fn remember_kept(path: &str, seen: &mut std::collections::HashMap<String, String>) {
    let mut prefix = String::new();
    for part in path.split('/') {
        if !prefix.is_empty() {
            prefix.push('/');
        }
        prefix.push_str(part);
        seen.entry(prefix.to_lowercase())
            .or_insert_with(|| prefix.clone());
    }
}
fn kept_names(
    root: &Path,
    user: &str,
    ledger: &Ledger,
    seen: &mut std::collections::HashMap<String, String>,
) -> Result<()> {
    let prefix = format!("{user}/files/");
    for key in ledger.keys() {
        if let Some(rest) = key.strip_prefix(&prefix) {
            remember_kept(&format!("{user}/{rest}"), seen);
        }
    }
    let files = root.join(user).join("files");
    if fs::symlink_metadata(&files).is_ok_and(|m| m.is_dir()) {
        walk(&files, &mut |path| {
            if let Some(rest) = path.strip_prefix(&files).ok().and_then(Path::to_str) {
                remember_kept(&format!("{user}/{rest}"), seen);
            }
            Ok(())
        })?;
    }
    Ok(())
}
/// What one Nextcloud copy did. `complete()` is false if any file was left out.
#[derive(Debug, Default, PartialEq)]
pub struct CloudCopy {
    pub copied: u64,
    pub versions: u64,
    pub skipped: u64,
    pub refused: Vec<String>,
    /// Files skipped because they changed or vanished while being copied (in use).
    pub skipped_files: Vec<String>,
    /// Files left out because the USB drive has too little room left for them.
    pub no_room: Vec<String>,
    /// What the checksum checks of the USB copy found.
    pub integrity: Integrity,
}
impl CloudCopy {
    /// This pass, after the `first` one of the same run: the files left out and the list
    /// of files are this pass's (it saw every file), the counts of both.
    fn after(mut self, first: CloudCopy) -> CloudCopy {
        self.copied += first.copied;
        self.versions += first.versions;
        self.integrity.repaired += first.integrity.repaired;
        self
    }
    pub fn complete(&self) -> bool {
        self.skipped == 0 && self.refused.is_empty() && self.no_room.is_empty()
    }
    /// What was left out, for the job report: counts and (up to 50) file names.
    pub fn missing(&self) -> Option<Value> {
        if self.complete() {
            return None;
        }
        // The files with no room first: they are the ones to act on.
        let files: Vec<&String> = self
            .no_room
            .iter()
            .chain(&self.skipped_files)
            .chain(&self.refused)
            .take(50)
            .collect();
        let mut out = json!({
            "in_use": self.skipped,
            "unsupported_names": self.refused.len(),
            "files": files,
            "reason": "Some Nextcloud files were not copied to the USB backup drive this week",
        });
        if !self.no_room.is_empty() {
            out["no_room"] = json!(self.no_room.len());
        }
        Some(out)
    }
}
/// Add-only copy of each Nextcloud user's own files (`<user>/files`) to
/// `dest/nextcloud/<user>/files`. Nextcloud's own folder (`internal`, see
/// nextcloud_internal), trash, versions, caches and logs are skipped. A file that changes
/// or disappears mid-copy (a live upload or delete) is skipped this week rather than
/// failing the backup.
pub fn copy_cloud(
    cloud: &Path,
    dest: &Path,
    apply: bool,
    fat_names: bool,
    check: Check,
    internal: Option<&str>,
) -> Result<CloudCopy> {
    copy_cloud_with(
        cloud,
        dest,
        apply,
        fat_names,
        check,
        internal,
        &common::free_bytes,
    )
}
/// Whether a new file of `size` bytes can't go onto a drive with `free` bytes left. The
/// reserve keeps room for the checksum lists, database copies and password list written
/// after the photos and Nextcloud files; without it a full drive fails the weekly copy.
fn no_room_for(size: u64, free: u128) -> bool {
    u128::from(size) + common::RESERVE > free
}
/// What the job says about the files in `files` that the USB drive has no room for.
fn no_room_said(files: &[String], free: Option<u128>) -> String {
    let shown = listed_first(files, 10);
    let Some(bytes) = free else {
        return counted(files.len(), &NO_ROOM, &[("files", &shown)]);
    };
    let amount = crate::usb_app_settings::size_said(bytes);
    counted(
        files.len(),
        &NO_ROOM_FREE,
        &[("files", &shown), ("free", &amount)],
    )
}
/// Files the USB drive has no room for. Deleting files on it does not help (the next copy
/// puts them back): a bigger drive does (collect::USB_FULL).
const NO_ROOM: Forms = Forms::new(
    "{count} file was not copied, because the USB backup drive has too little space left. Every other file was copied. Use a bigger USB drive, and keep this one as an older copy. The next backup then copies it: {files}",
    "{count} files were not copied, because the USB backup drive has too little space left. Every other file was copied. Use a bigger USB drive, and keep this one as an older copy. The next backup then copies them: {files}",
);
const NO_ROOM_FREE: Forms = Forms::new(
    "{count} file was not copied, because the USB backup drive has too little space left: {free} is free, and 2 GB of it is kept for the database copies and lists. Every other file was copied. Use a bigger USB drive, and keep this one as an older copy. The next backup then copies it: {files}",
    "{count} files were not copied, because the USB backup drive has too little space left: {free} is free, and 2 GB of it is kept for the database copies and lists. Every other file was copied. Use a bigger USB drive, and keep this one as an older copy. The next backup then copies them: {files}",
);
/// The USB copy's last line: the new files it copied and checked.
const NEW_VERIFIED: Forms = Forms::new(
    "USB copy: {count} new file was copied, and its copy matches the original.",
    "USB copy: {count} new files were copied, and each copy matches its original.",
);
const NEW_VERIFIED_DRY: Forms = Forms::new(
    "USB copy: {count} new file would be copied (dry run).",
    "USB copy: {count} new files would be copied (dry run).",
);
/// Saved files moved aside because a file became a folder or a folder a file.
const REPLACED_SAID: Forms = Forms::new(
    "{count} saved file was in the way: a file became a folder, or a folder became a file. It is kept in {aside}",
    "{count} saved files were in the way: a file became a folder, or a folder became a file. They are kept in {aside}",
);
/// `copy_cloud`; `free` gives the bytes free on the drive that holds a folder (tests
/// stand in for a drive that is nearly full).
fn copy_cloud_with(
    cloud: &Path,
    dest: &Path,
    apply: bool,
    fat_names: bool,
    check: Check,
    internal: Option<&str>,
    free: &dyn Fn(&Path) -> Result<u128>,
) -> Result<CloudCopy> {
    let (cloud, dest) = separate(cloud, dest)?;
    // The USB copy keeps its own ledger: the Nextcloud files are not on the HDD.
    let root = dest.join("nextcloud");
    common::directory(&root, 0o700)?;
    let ledger = if apply {
        Ledger::open(&root)?
    } else {
        Ledger::read(&root)?
    };
    // The run is pending until its files, checksums and list of files are all written.
    let begun = apply.then(|| begin_run(&root)).flatten();
    let report = Integrity {
        list_problem: begun,
        ..Default::default()
    };
    let quarantine = quarantine_folder(&root);
    let when = chrono::Utc::now().format("%Y%m%dT%H%M%SZ").to_string();
    let mut run = CloudRun {
        root,
        apply,
        fat_names,
        check,
        free,
        ledger,
        report,
        quarantine,
        when,
        live: Inventory::default(),
        copied: 0,
        versions: 0,
        skipped: 0,
        renamed: 0,
        replaced: 0,
        refused: vec![],
        clashes: vec![],
        unreadable: vec![],
        too_long: vec![],
        no_room: vec![],
        skipped_files: vec![],
        taken: std::collections::HashMap::new(),
        seen: std::collections::HashMap::new(),
    };
    for user_dir in list(&cloud)? {
        run.one_user(&user_dir, internal)?;
    }
    run.finish()?;
    run.say();
    Ok(CloudCopy {
        copied: run.copied,
        versions: run.versions,
        skipped: run.skipped,
        refused: run.refused,
        skipped_files: run.skipped_files,
        no_room: run.no_room,
        integrity: run.report,
    })
}
/// One copy of the Nextcloud files onto the USB drive in progress.
struct CloudRun<'a> {
    /// The copy's folder on the USB drive, with its own ledger.
    root: PathBuf,
    apply: bool,
    /// The drive is exFAT: names it can't store are left out and named.
    fat_names: bool,
    check: Check,
    /// The bytes free on the drive that holds a folder.
    free: &'a dyn Fn(&Path) -> Result<u128>,
    ledger: Ledger,
    report: Integrity,
    quarantine: PathBuf,
    when: String,
    /// Each user's live files, with the saved copy that holds each (see inventory.rs).
    live: Inventory,
    copied: u64,
    versions: u64,
    skipped: u64,
    /// Files renamed only in upper/lower case, kept under their earlier spelling.
    renamed: usize,
    /// Saved files moved aside by a change of shape.
    replaced: usize,
    refused: Vec<String>,
    clashes: Vec<String>,
    unreadable: Vec<String>,
    too_long: Vec<String>,
    /// Files the drive has no room for: left out and named, like the too-long paths, so one
    /// such file never stops the copy of every file after it.
    no_room: Vec<String>,
    skipped_files: Vec<String>,
    /// Which live file each kept spelling stands for.
    taken: std::collections::HashMap<String, String>,
    seen: std::collections::HashMap<String, String>,
}
impl CloudRun<'_> {
    /// One folder of Nextcloud's data folder.
    fn one_user(&mut self, user_dir: &Path, internal: Option<&str>) -> Result<()> {
        let user = user_dir
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        let files = user_dir.join("files");
        // A user is a folder with a "files" folder in it. Nextcloud allows names that
        // start with a dot (".alice"), so those are users too; only the names the copy's
        // own records use (".neko-...") cannot be one there, and are named, never skipped
        // without a word.
        if is_nextcloud_internal(&user, internal)
            || !fs::symlink_metadata(user_dir)?.is_dir()
            || !fs::symlink_metadata(&files).is_ok_and(|m| m.is_dir())
        {
            return Ok(());
        }
        if user.starts_with(".neko-") || user == QUARANTINE {
            self.refused.push(filled(
                "{user} (no file of this Nextcloud user was copied, because the backup uses this name for its own records)",
                &[("user", &user)],
            ));
            return Ok(());
        }
        if self.fat_names {
            kept_names(&self.root, &user, &self.ledger, &mut self.seen)?;
        }
        walk(&files, &mut |path| self.one_file(&user, &files, path))
    }
    /// One file of a user's `files` folder.
    fn one_file(&mut self, user: &str, files: &Path, path: &Path) -> Result<()> {
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        if nextcloud_upload_in_progress(&name) {
            return Ok(());
        }
        let relative = path.strip_prefix(files).map_err(|_| {
            Error::new("NekoServer couldn't tell where a file belongs in the backup")
        })?;
        if !self.name_allowed(user, relative, &name) {
            return Ok(());
        }
        let shown = format!("{user}/{}", relative.display());
        let user_files = self.root.join(user).join("files");
        // What the file is called now, and where the drive keeps it: the same,
        // but for a file renamed only in upper/lower case (renamed_in_case).
        let named = user_files.join(relative);
        let Some(kept_as) = self.kept_as(files, path, relative, &user_files, &shown) else {
            return Ok(());
        };
        let relative = kept_as.as_path();
        let target = user_files.join(relative);
        if !path_fits(&target) {
            // Left out and named; its earlier copy (if any) stays in the inventory.
            self.too_long.push(shown.clone());
            self.refused.push(shown);
            self.live.add_as(&named, &target, &self.root);
            return Ok(());
        }
        if !self.clear_the_way(user, &user_files, relative)? {
            self.copied += 1; // a dry run moves nothing; the copy would go ahead
            return Ok(());
        }
        let kept_shown = format!("{user}/{}", relative.display());
        self.keep(path, (&named, &target), shown, &kept_shown)
    }
    /// Whether the backup can copy a file of this name; if not, it is named.
    fn name_allowed(&mut self, user: &str, relative: &Path, name: &str) -> bool {
        // A name the copy uses for its own records (notes.neko-latest, .neko-names.json,
        // an unfinished copy's .neko-part): its own reading leaves those out, so a user's
        // file of that name would be reported missing every week. Named, not copied.
        if metadata_name(name) {
            self.refused.push(filled(
                "{file} (the backup uses this name for its own records, so rename the file)",
                &[("file", &Given(format!("{user}/{}", relative.display())))],
            ));
            return false;
        }
        // A name that is not valid text (made on another system with an old character
        // set) cannot go in the checksum list: that file is left out and named, not
        // the whole copy stopped.
        if !relative
            .to_str()
            .is_some_and(|r| ledger::valid_path(&format!("{user}/files/{r}")))
        {
            let shown = format!("{user}/{}", relative.display());
            self.unreadable.push(shown.clone());
            self.refused.push(shown);
            return false;
        }
        if self.fat_names && !fat_safe(relative) {
            self.refused.push(format!("{user}/{}", relative.display()));
            return false;
        }
        true
    }
    /// Where the drive keeps the file: its own name, or on exFAT the earlier spelling
    /// of a file renamed only in upper/lower case. None for a name that clashes with
    /// another file's on exFAT (named).
    fn kept_as(
        &mut self,
        files: &Path,
        path: &Path,
        relative: &Path,
        user_files: &Path,
        shown: &str,
    ) -> Option<PathBuf> {
        if !self.fat_names {
            return Some(relative.to_path_buf());
        }
        let Some(earlier) = case_clash(shown, &mut self.seen) else {
            return Some(relative.to_path_buf());
        };
        // The same file under its new spelling only while the drive holds
        // exactly its content (asked without copying anything): a file
        // with other content there stays a clash, never a merged version.
        let check = self.check;
        let taken = &mut self.taken;
        let same_file = renamed_in_case(files, shown, &earlier, &self.seen)
            .filter(|stored| {
                kept_copy(path, &user_files.join(stored), false, 0o600, check, None)
                    .is_ok_and(|kept| kept.added == Added::Same)
            })
            // ... and one kept file stands for one live file only.
            .filter(|stored| {
                let spelling = stored.to_string_lossy().to_lowercase();
                *taken.entry(spelling).or_insert_with(|| shown.to_string()) == shown
            });
        if same_file.is_some() {
            self.renamed += 1;
        } else {
            self.clashes.push(filled(
                "{file} (same name as {earlier} on exFAT)",
                &[("file", &Given(shown)), ("earlier", &earlier)],
            ));
            self.refused.push(shown.to_string());
        }
        same_file
    }
    /// A saved file or folder where this file must go is moved aside (kept, never
    /// deleted). False on a dry run that found something in the way.
    fn clear_the_way(&mut self, user: &str, user_files: &Path, relative: &Path) -> Result<bool> {
        let in_way = in_the_way(user_files, relative);
        if in_way.is_empty() {
            return Ok(true);
        }
        if !self.apply {
            return Ok(false);
        }
        let history = self.root.join(user).join(REPLACED).join(&self.when);
        // Each move is saved in the checksum list as it happens (see move_aside).
        for object in &in_way {
            self.replaced +=
                move_aside(object, user_files, &history, &mut self.ledger, &self.root)?;
        }
        Ok(true)
    }
    /// Copies (or checks) one file onto the drive. `shown` names it as it is called
    /// now, `kept_shown` as the drive keeps it.
    fn keep(
        &mut self,
        path: &Path,
        (named, target): (&Path, &Path),
        shown: String,
        kept_shown: &str,
    ) -> Result<()> {
        let key = ledger_key(target, &self.root)?;
        let expected = self.ledger.get(&key).map(|e| e.sha256.clone());
        // A new file bigger than the room left is not even begun (it would be
        // written for an hour, then fail); one that runs out of room part-way (a
        // new version, or other files landing meanwhile) is left out the same way.
        let fits = target.exists()
            || !no_room_for(
                fs::metadata(path).map_or(0, |m| m.len()),
                (self.free)(&self.root)?,
            );
        let result = if fits {
            kept_copy(
                path,
                target,
                self.apply,
                0o600,
                self.check,
                expected.as_deref(),
            )
        } else {
            Err(std::io::Error::from_raw_os_error(libc::ENOSPC).into())
        };
        if result.is_ok() || path.exists() {
            self.live.add_as(named, target, &self.root);
        }
        match result {
            Ok(kept) => self.count(&kept, key, expected.as_deref(), (path, target), kept_shown)?,
            Err(e) if common::drive_full(&e) => self.no_room.push(shown),
            Err(e) if in_use_now(&e, path) => {
                self.skipped += 1;
                self.skipped_files.push(kept_shown.to_string());
            }
            Err(e) => return Err(e),
        }
        Ok(())
    }
    /// Counts what the copy found and records it.
    fn count(
        &mut self,
        kept: &Kept,
        key: String,
        expected: Option<&str>,
        (path, target): (&Path, &Path),
        kept_shown: &str,
    ) -> Result<()> {
        match kept.added {
            Added::New => self.copied += 1,
            Added::Version => self.versions += 1,
            Added::Same => {}
            // The live file still matches the recorded checksum: repair the USB copy.
            Added::Damaged if self.apply && kept.source_sha256.as_deref() == expected => {
                match replace_damaged(path, target, &self.quarantine.join(&key)) {
                    Ok(()) => self.report.repaired += 1,
                    Err(e) if in_use_now(&e, path) => {
                        self.skipped += 1;
                        self.skipped_files.push(kept_shown.to_string());
                    }
                    Err(e) => return Err(e),
                }
            }
            Added::Damaged => self.report.damaged.push(key.clone()),
        }
        if kept.first_damaged {
            self.report.damaged.push(key);
        }
        if self.apply {
            record_kept(&mut self.ledger, &self.root, kept, &mut self.report)?;
            date_kept(&mut self.ledger, &self.root, kept, target, path);
        }
        Ok(())
    }
    /// Checks the copy against its ledger and publishes the ledger and the list.
    fn finish(&mut self) -> Result<()> {
        if !self.apply {
            return Ok(());
        }
        if self.check == Check::Full {
            audit(&self.root, &self.ledger, &mut self.report)?;
        } else {
            missing_from(&self.root, &self.ledger, &mut self.report)?;
        }
        self.ledger.save()?;
        self.report.list_problem =
            save_inventory(&self.root, &self.live, &self.ledger, "Nextcloud")
                .or(self.report.list_problem.take());
        Ok(())
    }
    /// The run's summary lines.
    fn say(&self) {
        self.report.print("Nextcloud");
        println!(
            "{}",
            filled(
                "Nextcloud: {copied} new, {versions} changed and saved as a new dated version, {skipped} left out because they were in use.",
                &[("copied", &self.copied), ("versions", &self.versions), ("skipped", &self.skipped)],
            )
        );
        if self.replaced > 0 {
            println!(
                "Nextcloud: {}",
                counted(
                    self.replaced,
                    &REPLACED_SAID,
                    &[(
                        "aside",
                        &Technical(format!("<user>/{REPLACED}/{}", self.when))
                    )]
                )
            );
        }
        if !self.unreadable.is_empty() {
            println!(
                "{}",
                counted(
                    self.unreadable.len(),
                    &Forms::new(
                        "Nextcloud: {count} file was not copied, because its name is not valid text (UTF-8) and the backup can't record it. Rename it: {files}",
                        "Nextcloud: {count} files were not copied, because their names are not valid text (UTF-8) and the backup can't record them. Rename them: {files}",
                    ),
                    &[("files", &listed_first(&self.unreadable, 20))],
                )
            );
        }
        if !self.too_long.is_empty() {
            println!("Nextcloud: {}", too_long_said(&FILES, &self.too_long));
        }
        if !self.no_room.is_empty() {
            println!(
                "Nextcloud: {}",
                no_room_said(&self.no_room, (self.free)(&self.root).ok())
            );
        }
        if self.renamed > 0 {
            println!(
                "{}",
                counted(
                    self.renamed,
                    &Forms::new(
                        "Nextcloud: {count} file changed only between upper and lower case in its name since the USB backup drive (exFAT) saved it. The drive keeps the earlier spelling, and a restore gives the file its current name.",
                        "Nextcloud: {count} files changed only between upper and lower case in their names since the USB backup drive (exFAT) saved them. The drive keeps the earlier spelling, and a restore gives the files their current names.",
                    ),
                    &[],
                )
            );
        }
        self.say_refused();
    }
    /// The files left out for their names on exFAT.
    fn say_refused(&self) {
        let exfat: Vec<&String> = self
            .refused
            .iter()
            .filter(|r| !self.unreadable.contains(r) && !self.too_long.contains(r))
            .collect();
        if !exfat.is_empty() {
            println!(
                "{}",
                counted(
                    exfat.len(),
                    &Forms::new(
                        "Nextcloud: {count} file was not copied, because the USB backup drive (exFAT) can't store its name. Rename it, or use a USB drive formatted as ext4: {files}",
                        "Nextcloud: {count} files were not copied, because the USB backup drive (exFAT) can't store their names. Rename them, or use a USB drive formatted as ext4: {files}",
                    ),
                    &[("files", &listed_first(&exfat, 20))],
                )
            );
        }
        if !self.clashes.is_empty() {
            println!(
                "{}",
                counted(
                    self.clashes.len(),
                    &Forms::new(
                        "Nextcloud: {count} of these differs from another file or folder only in upper and lower case, which exFAT treats as the same name: {files}",
                        "Nextcloud: {count} of these differ from another file or folder only in upper and lower case, which exFAT treats as the same name: {files}",
                    ),
                    &[("files", &listed_first(&self.clashes, 20))],
                )
            );
        }
    }
}
/// How many of `what` the USB drive keeps, the newest ones (shared.json "usb_keeps":
/// setup's backups page says the same numbers).
fn usb_keeps(what: &str) -> u64 {
    common::SHARED["usb_keeps"][what]
        .as_u64()
        .expect("shared.json names how many the USB backup drive keeps")
}
/// Weekly database copies of an app kept on the USB drive (newest first; older ones go).
static USB_DUMPS: std::sync::LazyLock<u64> =
    std::sync::LazyLock::new(|| usb_keeps("database_copies"));
/// Weekly Nextcloud database copies kept on the HDD and on the USB drive.
const CLOUD_DUMPS: u64 = 4;
/// An app whose database the jobs copy: Immich (its own nightly job) and
/// Nextcloud (the weekly USB job, before it copies).
struct DumpKind {
    /// The file name prefix, the Compose project (neko-<app>) and the note's version key.
    app: &'static str,
    label: &'static str,
    /// Said when there is no copy: what a restore can't bring back.
    none_found: &'static str,
    /// The folder on the HDD (under backups/) and on the USB drive.
    folder: &'static str,
    /// Said of a copy (`{name}`) without a note: what is not known about it.
    no_note: &'static str,
    /// The RECOVERY.md section that says how to use it.
    guide: &'static str,
}
const IMMICH_DUMPS: DumpKind = DumpKind {
    app: "immich",
    label: "Immich",
    none_found: "No Immich database copy was found, so a restore from the USB backup drive can't bring back your albums, faces and users",
    folder: "immich-database",
    no_note: "The newest Immich database copy ({name}) doesn't say which Immich version made it, because it was made before NekoServer v0.24.3",
    guide: "To rebuild Immich from this USB drive, see RECOVERY.md, \"Rebuild Immich from the USB drive\".",
};
const NEXTCLOUD_DUMPS: DumpKind = DumpKind {
    app: "nextcloud",
    label: "Nextcloud",
    none_found: "No Nextcloud database copy was found, so a restore from the USB backup drive can't bring back your users, shares, calendars and contacts",
    folder: "nextcloud-database",
    no_note: "The newest Nextcloud database copy ({name}) has no saved checksum, so it couldn't be checked",
    guide: "To bring back Nextcloud's database, see RECOVERY.md, \"Nextcloud's database\".",
};
/// A database copy or nightly app backup older than this is reported as stale (they are
/// made daily or weekly).
pub(crate) const DUMP_STALE_DAYS: f64 = 8.0;
/// `immich-<stamp>.sql.json` beside each database copy: the Immich version that made it,
/// when, and its checksum. Written when the copy is made; travels with it.
fn dump_note(dump: &Path) -> PathBuf {
    let name = dump.file_name().unwrap_or_default().to_string_lossy();
    dump.with_file_name(format!("{name}.json"))
}
fn env_version(env: &Path) -> Option<String> {
    fs::read_to_string(env)
        .ok()?
        .lines()
        .find_map(|l| l.strip_prefix("IMMICH_VERSION="))
        .map(str::to_string)
        .filter(|v| regex::Regex::new(r"^v\d+\.\d+\.\d+$").unwrap().is_match(v))
}
/// Record version, time and checksum of a database copy that was just made.
pub(crate) fn describe_dump(dump: &Path, immich_env: &Path) -> Result<()> {
    common::atomic_json(
        &dump_note(dump),
        &json!({"format":"neko-immich-dump-v1","immich_version":env_version(immich_env),"created_at":common::now(),"sha256":common::digest(dump)?,"origin":origin::job_stamp("immich")}),
    )?;
    fs::set_permissions(
        dump_note(dump),
        <fs::Permissions as std::os::unix::fs::PermissionsExt>::from_mode(0o600),
    )?;
    Ok(())
}
/// The Immich database goes to the USB drive only with the photos it belongs to: a
/// Nextcloud-only run never asks for a database Immich no longer backs up (its Compose
/// file stays when Immich is switched off, so it is no sign Immich is in use).
fn wants_database(photos_selected: bool, data: &Path) -> bool {
    photos_selected && data.join("compose/immich/compose.yaml").is_file()
}
/// Nextcloud's database is copied only with its files (the weekly job is given them
/// only while Nextcloud is switched on) and only once Nextcloud is installed.
fn wants_cloud_database(cloud_selected: bool, data: &Path) -> bool {
    cloud_selected && data.join("compose/nextcloud/compose.yaml").is_file()
}
/// The Nextcloud version installed, from its own version.php ("31.0.5"), if readable.
pub(crate) fn nextcloud_version(data: &Path) -> Option<String> {
    let text = common::bytes(&data.join("appdata/nextcloud/html/version.php"), 64000).ok()?;
    let found = regex::Regex::new(r"\$OC_VersionString\s*=\s*'([0-9]+\.[0-9]+\.[0-9]+)'")
        .unwrap()
        .captures(&String::from_utf8_lossy(&text))?
        .get(1)?
        .as_str()
        .to_string();
    Some(found)
}
/// The weekly copy of Nextcloud's database (users, shares, calendars, contacts), on the
/// HDD in backups/nextcloud-database with a note of the version that made it and its
/// checksum; the newest CLOUD_DUMPS stay.
fn nextcloud_dump(cfg: &Path, data: &Path, media: &Path) -> Result<String> {
    guard(cfg, data, media)?;
    let _drives = (common::expect_drive(media)?, common::expect_drive(data)?);
    common::stage("making the Nextcloud database copy");
    let folder = data.join("compose/nextcloud");
    let dest = media.join("backups").join(NEXTCLOUD_DUMPS.folder);
    let created = database_of(
        NEXTCLOUD_DUMPS.app,
        &folder.join("compose.yaml"),
        &folder.join(".env"),
        &dest,
        true,
    )?
    .ok_or_else(|| Error::new("The database copy is missing"))?;
    common::atomic_json(
        &dump_note(&created),
        &json!({"format":"neko-nextcloud-dump-v1","nextcloud_version":nextcloud_version(data),"created_at":common::now(),"sha256":common::digest(&created)?,"origin":origin::job_stamp("nextcloud")}),
    )?;
    let name = created
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    prune_dumps_of(NEXTCLOUD_DUMPS.app, &dest, CLOUD_DUMPS, Some(&name))?;
    println!(
        "{}",
        filled(
            "Nextcloud: the database copy {name} was made on the media drive.",
            &[("name", &Technical(&name))]
        )
    );
    Ok(name)
}
/// Put the newest Immich database copy on the USB drive with its note, so the USB alone
/// can rebuild albums, faces and users as well as the photos. Returns what makes the
/// USB copy incomplete (no copy, a stale one, one without a note), or None. A copy
/// whose checksum does not match its note is never copied: the newest one that still
/// matches goes instead, and the damaged one is named. Only the version is recorded,
/// never the database password.
pub fn copy_newest_dump(hdd_dumps: &Path, usb: &Path) -> Result<Option<String>> {
    copy_newest_of(&IMMICH_DUMPS, hdd_dumps, usb)
}
fn copy_newest_of(kind: &DumpKind, hdd_dumps: &Path, usb: &Path) -> Result<Option<String>> {
    let now = common::now();
    let label = kind.label;
    let dumps: Vec<String> = fs::read_dir(hdd_dumps)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.file_name().to_string_lossy().to_string())
        .filter(|n| is_dump(kind.app, n))
        .collect();
    let (believable, future) = believable_dumps(dumps, now);
    if believable.is_empty() {
        return Ok(Some(kind.none_found.to_string()));
    }
    let mut problems = vec![];
    if !future.is_empty() {
        // Kept on the HDD (and never pruned): made while the clock was wrong, so their
        // names cannot say when. The newest copy with a believable date goes to the USB.
        problems.push(counted(
            future.len(),
            &Forms::new(
                "{count} {app} database copy is dated in the future ({copies}): your server's clock was wrong when it was made. It is still stored, but the newest copy with a believable date was used. Check the clock with: timedatectl",
                "{count} {app} database copies are dated in the future ({copies}): your server's clock was wrong when they were made. They are still stored, but the newest copy with a believable date was used. Check the clock with: timedatectl",
            ),
            &[("app", &label), ("copies", &listed(&future, How::And))],
        ));
    }
    // The newest copy that still matches the checksum in its note goes to the USB drive.
    // A damaged newer one is passed over and named, so a person can look at it; with no
    // sound copy left, nothing is copied and the damage is reported.
    let mut damaged = vec![];
    let mut sound = None;
    for name in believable {
        let source = hdd_dumps.join(&name);
        let note = common::json(&dump_note(&source), 64000);
        let expected = note["sha256"].as_str().map(str::to_string);
        match &expected {
            Some(sum) if common::digest(&source)? != *sum => damaged.push(name),
            _ => {
                sound = Some((name, source, note, expected));
                break;
            }
        }
    }
    let Some((name, source, note, expected)) = sound else {
        let sentence = if damaged.len() == 1 {
            "The newest {app} database copy ({newest}) is damaged, because it doesn't match its checksum, so it was not copied"
        } else {
            "The newest {app} database copy ({newest}) is damaged, because it doesn't match its checksum, so it was not copied. The older copies are damaged too ({older})"
        };
        return Ok(Some(filled(
            sentence,
            &[
                ("app", &label),
                ("newest", &damaged[0]),
                ("older", &listed(&damaged[1..], How::And)),
            ],
        )));
    };
    if !damaged.is_empty() {
        problems.push(counted(
            damaged.len(),
            &Forms::new(
                "The newest {app} database copy ({copies}) failed its file check and was left out. The older copy {name} was copied instead",
                "The newest {app} database copies ({copies}) failed their file check and were left out. The older copy {name} was copied instead",
            ),
            &[("app", &label), ("copies", &listed(&damaged, How::And)), ("name", &name)],
        ));
    }
    if expected.is_none() {
        problems.push(filled(kind.no_note, &[("name", &name)]));
    }
    let age_days = (now - dump_time(&name)) / 86400.0;
    if age_days < -1.0 {
        problems.push(filled(
            "The newest {label} database copy ({name}) is dated in the future. Check your server's clock with: timedatectl",
            &[("label", &label), ("name", &name)],
        ));
    } else if age_days > DUMP_STALE_DAYS {
        problems.push(counted(
            age_days as u64,
            &Forms::new(
                "The newest {label} database copy is {count} day old: no newer one was made since",
                "The newest {label} database copy is {count} days old: no newer one was made since",
            ),
            &[("label", &label)],
        ));
    }
    let folder = usb.join(kind.folder);
    common::directory(&folder, 0o700)?;
    let target = folder.join(&name);
    let damaged = |path: &Path| match &expected {
        Some(sum) => common::digest(path).map(|d| d != *sum).unwrap_or(true),
        None => false,
    };
    if target.exists() && damaged(&target) {
        fs::remove_file(common::safe(&target)?)?; // a damaged copy is replaced
    }
    // On a full drive the older copies go but one good one; a new copy that still does
    // not fit is left out, and the password list and app settings after it are copied.
    let fits = target.exists()
        || copied_making_room(
            || verified_copy(&source, &target, true, 0o600),
            || prune_dumps_of(kind.app, &folder, 1, Some(&name)),
        )?;
    if !fits {
        problems.push(filled(
            "The newest {label} database copy ({name}) did not fit on the USB backup drive. Use a bigger USB drive, and keep this one as an older copy (deleting files on it doesn't help)",
            &[("label", &label), ("name", &name)],
        ));
        return Ok(Some(sentences(&problems)));
    }
    if expected.is_some() {
        common::atomic(
            &dump_note(&target),
            &common::bytes(&dump_note(&source), 64000)?,
            0o600,
        )?;
    }
    let version = note[format!("{}_version", kind.app)]
        .as_str()
        .unwrap_or("unknown");
    common::atomic(
        &folder.join(format!("{}-VERSION.txt", kind.app.to_uppercase())),
        format!("{label} version that made the newest database copy ({name}): {version}\nEach copy's own version and checksum are in the .json file next to it.\n{}\n", kind.guide).as_bytes(),
        0o600,
    )?;
    prune_dumps_of(kind.app, &folder, *USB_DUMPS, Some(&name))?;
    println!("{}", filled(
        "USB copy: the {label} database copy {name} (made by {label} {version}) is on the USB backup drive.",
        &[("label", &label), ("name", &name), ("version", &version)],
    ));
    Ok((!problems.is_empty()).then(|| sentences(&problems)))
}
/// Runs `copy`; when the drive is full, runs `free_up` and tries once more. False when
/// the copy still does not fit.
fn copied_making_room(
    copy: impl Fn() -> Result<bool>,
    free_up: impl FnOnce() -> Result<Vec<String>>,
) -> Result<bool> {
    match copy() {
        Err(e) if common::drive_full(&e) => free_up()?,
        other => return other.map(|_| true),
    };
    match copy() {
        Err(e) if common::drive_full(&e) => Ok(false),
        other => other.map(|_| true),
    }
}
/// When a database copy was made, from its name (0 when the name cannot say).
pub(crate) fn dump_time(name: &str) -> f64 {
    let stamp = name.split_once('-').map_or("", |(_, rest)| rest);
    chrono::NaiveDateTime::parse_from_str(stamp.get(..15).unwrap_or(""), "%Y%m%dT%H%M%S")
        .map(|t| t.and_utc().timestamp() as f64)
        .unwrap_or(0.0)
}
/// A copy dated more than a day ahead of the clock was made while the clock was wrong.
fn dated_in_future(name: &str, now: f64) -> bool {
    dump_time(name) > now + 86400.0
}
/// (the copies with a believable date, newest first; the ones dated in the future). With
/// only future-dated copies, the newest of them alone, flagged by its date.
fn believable_dumps(mut dumps: Vec<String>, now: f64) -> (Vec<String>, Vec<String>) {
    dumps.sort();
    let (future, mut fine): (Vec<String>, Vec<String>) =
        dumps.into_iter().partition(|n| dated_in_future(n, now));
    if fine.is_empty() {
        return (future.last().cloned().into_iter().collect(), vec![]);
    }
    fine.reverse();
    (fine, future)
}
/// `<app>-<UTC stamp>.sql`: a database copy of that app (Immich, Nextcloud; the
/// stamp sorts by time).
pub(crate) fn is_dump(app: &str, name: &str) -> bool {
    name.strip_prefix(app)
        .and_then(|rest| rest.strip_prefix('-'))
        .is_some_and(|rest| {
            regex::Regex::new(r"^[0-9]{8}T[0-9]{6}Z\.sql$")
                .unwrap()
                .is_match(rest)
        })
}
/// Where the weekly copy keeps the password list on the USB drive: a monthly snapshot's
/// encrypted password archive with the key copy, certificate and manifest that open it
/// (the recovery menu and `backup_secrets.py --restore` take such a folder as it is).
/// With it, a server whose SSD and HDD both break still has its password list.
const USB_PASSWORDS: &str = "passwords";
/// How many snapshots' password lists the USB drive keeps (the newest ones).
static USB_PASSWORD_LISTS: std::sync::LazyLock<usize> =
    std::sync::LazyLock::new(|| usb_keeps("password_lists") as usize);
/// A snapshot's password list: each file with the manifest key that records its checksum.
const SECRETS_FILES: [(&str, &str); 3] = [
    ("secrets", crate::maintenance::SECRETS_ARCHIVE),
    ("secrets_key", crate::maintenance::SECRETS_KEY),
    ("secrets_cert", crate::maintenance::SECRETS_CERT),
];
/// A monthly snapshot folder's name: the run's time and number. The time is in
/// microseconds, as in monthly snapshots and setup's password lists; an older name in
/// seconds is read as its microseconds, so the newest list is the newest whatever made
/// it, and the USB drive's retention never removes a newer list in favour of older ones.
fn snapshot_stamp(name: &str) -> Option<u64> {
    let (stamp, number) = name.split_once('-')?;
    if number.is_empty() || !number.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let stamp: u64 = stamp.parse().ok()?;
    Some(if stamp < SECONDS_BEFORE {
        stamp.saturating_mul(1_000_000)
    } else {
        stamp
    })
}
/// Below this a stamp is in seconds (the year 33658 in seconds; 1970-01-12 in µs).
const SECONDS_BEFORE: u64 = 1_000_000_000_000;
/// How old a "<time>-<number>" folder is, as the other backups count it
/// (`common::age_key`): one dated more than a day ahead was made while the clock was
/// wrong, so it counts as older than anything made since, never as the newest for good.
fn list_age(name: &str) -> Option<common::AgeKey> {
    let number = name.split_once('-')?.1.parse::<u128>().ok()?;
    Some(common::age_key(u128::from(snapshot_stamp(name)?), number))
}
/// The monthly snapshots in `folder` ("<time>-<number>" folders), oldest first.
fn snapshot_folders(folder: &Path) -> Vec<(common::AgeKey, PathBuf)> {
    let mut runs: Vec<(common::AgeKey, PathBuf)> = fs::read_dir(folder)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| fs::symlink_metadata(e.path()).is_ok_and(|m| m.is_dir()))
        .filter_map(|e| Some((list_age(&e.file_name().to_string_lossy())?, e.path())))
        .collect();
    runs.sort();
    runs
}
/// The newest `keep` password lists in `folder` kept, the older ones removed. A folder
/// without its manifest (a copy or a list cut off part-way; the manifest is written last)
/// is removed first, so it never takes the place of a good one. Lists from before the
/// apps drive was replaced are kept, and not counted (origin.rs).
fn keep_newest_lists(folder: &Path, keep: usize) -> Result<()> {
    let (mut complete, cut_off): (Vec<_>, Vec<_>) = snapshot_folders(folder)
        .into_iter()
        .partition(|(_, path)| path.join("manifest.json").is_file());
    if let Some(held) = origin::job("passwords") {
        let found = complete
            .iter()
            .map(|((_, micros, _), path)| {
                let name = path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .to_string();
                (
                    name,
                    common::json(&path.join("manifest.json"), 2_000_000),
                    *micros as f64 / 1e6,
                )
            })
            .collect();
        let free = held.sort_out(folder, found);
        complete.retain(|(_, path)| free.iter().any(|name| path.ends_with(name)));
    }
    for (_, old) in cut_off
        .iter()
        .chain(complete.iter().take(complete.len().saturating_sub(keep)))
    {
        fs::remove_dir_all(common::safe(old)?)?;
    }
    Ok(())
}
/// The monthly snapshots on the HDD with an encrypted password list (the three files
/// there, their checksums in its manifest), each with its age and manifest, oldest first.
fn sealed_snapshots(monthly: &Path) -> Vec<(common::AgeKey, PathBuf, Value)> {
    snapshot_folders(monthly)
        .into_iter()
        .filter_map(|(age, path)| {
            let manifest = common::json(&path.join("manifest.json"), 2_000_000);
            let sealed = manifest["format"] == "neko-maintenance-v1"
                && SECRETS_FILES.iter().all(|(key, file)| {
                    manifest["sha256"][key].is_string() && path.join(file).is_file()
                });
            sealed.then_some((age, path, manifest))
        })
        .collect()
}
/// The newest snapshot in `monthly` with an encrypted password list, with its manifest.
fn newest_sealed_snapshot(monthly: &Path) -> Option<(PathBuf, Value)> {
    sealed_snapshots(monthly)
        .pop()
        .map(|(_, path, manifest)| (path, manifest))
}
/// Each file of the password list in `folder` matches its checksum in `manifest`.
fn intact(folder: &Path, manifest: &Value) -> bool {
    SECRETS_FILES.iter().all(|(key, file)| {
        common::digest(&folder.join(file))
            .is_ok_and(|d| manifest["sha256"][key].as_str() == Some(d.as_str()))
    })
}
/// Where the HDD keeps password lists: the monthly snapshots, and the lists setup makes
/// (seal_passwords) so there is one before the first monthly snapshot.
const MONTHLY_SNAPSHOTS: &str = "backups/monthly";
const PASSWORD_LISTS: &str = "backups/password-lists";
/// Said when the HDD has no password list yet: the week's USB copy is then incomplete.
pub(crate) const NO_PASSWORD_LIST: &str ="There is no password list on the media drive yet, so the USB backup drive has no copy of your app passwords. Setup makes one when the backup password is set. Run setup again: sudo bash install.sh";
/// The password list to the USB drive: the newest list in `sources` (the monthly
/// snapshots, the lists setup made) whose files each match the manifest's checksum on the
/// HDD, checked again once copied, into `passwords/<run>/` with the manifest; the newest
/// USB_PASSWORD_LISTS runs are kept there. No list yet, or a damaged one on the HDD (a
/// newer one passed over, or none sound), is said, in words, for the report (the copy is
/// incomplete).
fn copy_newest_secrets(sources: &[PathBuf], usb: &Path) -> Result<Option<String>> {
    let mut lists: Vec<(common::AgeKey, PathBuf, Value)> = sources
        .iter()
        .flat_map(|folder| sealed_snapshots(folder))
        .collect();
    lists.sort_by_key(|list| std::cmp::Reverse(list.0)); // newest first
    if lists.is_empty() {
        println!("USB: {NO_PASSWORD_LIST}");
        return Ok(Some(NO_PASSWORD_LIST.to_string()));
    }
    let run_of = |path: &Path| {
        path.file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string()
    };
    // The newest list whose files still match their checksums is copied. A damaged newer
    // one is passed over and named, so a person can look at it; with no sound list left,
    // nothing is copied and the damage is reported.
    let mut damaged = vec![];
    let mut sound = None;
    for (_, path, manifest) in lists {
        if intact(&path, &manifest) {
            sound = Some((path, manifest));
            break;
        }
        damaged.push(run_of(&path));
    }
    let Some((source, manifest)) = sound else {
        let sentence = if damaged.len() == 1 {
            "The newest password list on the media drive ({newest}) is damaged, because a file in it doesn't match its checksum, so it was not copied to the USB backup drive. Run setup again to make a new one: sudo bash install.sh"
        } else {
            "The newest password list on the media drive ({newest}) is damaged, because a file in it doesn't match its checksum, so it was not copied to the USB backup drive. The older lists are damaged too ({older}). Run setup again to make a new one: sudo bash install.sh"
        };
        return Ok(Some(filled(
            sentence,
            &[
                ("newest", &damaged[0]),
                ("older", &listed(&damaged[1..], How::And)),
            ],
        )));
    };
    let run = run_of(&source);
    let expected = |key: &str| manifest["sha256"][key].as_str().unwrap_or("").to_string();
    let skipped = (!damaged.is_empty()).then(|| {
        counted(
            damaged.len(),
            &Forms::new(
                "The newest password list on the media drive ({lists}) failed its file check and was left out. The older list {run} was copied to the USB backup drive instead. Run setup again to make a new one: sudo bash install.sh",
                "The newest password lists on the media drive ({lists}) failed their file check and were left out. The older list {run} was copied to the USB backup drive instead. Run setup again to make a new one: sudo bash install.sh",
            ),
            &[("lists", &listed(&damaged, How::And)), ("run", &run)],
        )
    });
    let folder = usb.join(USB_PASSWORDS);
    common::directory(&folder, 0o700)?;
    let target = folder.join(&run);
    common::directory(&target, 0o700)?;
    for (key, file) in SECRETS_FILES {
        let copy = target.join(file);
        if copy.exists() {
            if common::digest(&copy).is_ok_and(|d| d == expected(key)) {
                continue;
            }
            fs::remove_file(common::safe(&copy)?)?; // a damaged copy is replaced
        }
        verified_copy(&source.join(file), &copy, true, 0o600)?;
    }
    common::atomic(
        &target.join("manifest.json"),
        &common::bytes(&source.join("manifest.json"), 2_000_000)?,
        0o600,
    )?;
    keep_newest_lists(&folder, *USB_PASSWORD_LISTS)?;
    let date = chrono::DateTime::from_timestamp_micros(snapshot_stamp(&run).unwrap_or(0) as i64)
        .map(|d| d.format("%Y-%m-%d").to_string())
        .unwrap_or_else(|| run.clone());
    println!("{}", filled(
        "USB copy: the encrypted password list of {date} is on the USB backup drive. To open it, choose \"{choice}\" in the recovery menu and type the backup password.",
        &[
            ("date", &date),
            ("choice", &common::shared("recovery_menu", "password_list")),
        ],
    ));
    Ok(skipped)
}
/// Setup's own password list on the HDD (refresh_password_list), made after each setup run,
/// where passwords are made and changed.
pub fn seal_passwords(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::json(&cfgpath, 64000);
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let media = common::mount_path(cfg["media_mount"].as_str().unwrap_or(""))?;
    // Of the Extra drives, only the one the backups are on (where the list goes) stops it.
    reads_only(&["backups"]);
    guard(&cfgpath, &data, &media)?;
    refresh_password_list(&data, &media)
}
/// The password list on the HDD, sealed for the backup key like the monthly snapshot's:
/// brought up to date after each setup run and every night (host_snapshot.rs), so the
/// weekly USB copy and Family Nest (nest::client::ALWAYS) have a list to take from the first
/// day on, not only after the first monthly snapshot. The caller has checked the drives.
/// Nothing is made without a backup key yet, or when the password
/// files are as they were for the newest list (the SSD keeps a checksum of them; it never
/// goes to a backup drive). The newest USB_PASSWORD_LISTS lists are kept.
pub(crate) fn refresh_password_list(data: &Path, media: &Path) -> Result<()> {
    let _drives = (common::expect_drive(media)?, common::expect_drive(data)?);
    origin::working_for_apps(data)?;
    let key_dir = Path::new(crate::maintenance::SECRETS_KEY_DIR);
    match seal_passwords_at(data, &media.join(PASSWORD_LISTS), key_dir, common::now())? {
        Sealed::Made(run) => println!("{}", filled(
            "A new encrypted password list ({run}) was saved on the media drive. The weekly USB copy and Family Nest, if you use them, take it from there.",
            &[("run", &run)],
        )),
        Sealed::Current => println!("The password list on the media drive is up to date."),
        Sealed::NoKey => println!("No password list was made, because no backup password is set yet. Setup asks for it."),
        Sealed::NoPasswords => println!("No password list was made, because no app has a password yet."),
    }
    Ok(())
}
#[derive(Debug, PartialEq)]
enum Sealed {
    Made(String),
    Current,
    NoKey,
    NoPasswords,
}
/// The SSD's record of the newest list setup made: its run and a checksum of what it holds.
const PASSWORD_LIST_STATE: &str = "backups/password-list.json";
fn seal_passwords_at(data: &Path, lists: &Path, key_dir: &Path, now: f64) -> Result<Sealed> {
    if !crate::maintenance::secrets_key_ready(key_dir) {
        return Ok(Sealed::NoKey);
    }
    if crate::maintenance::sealed_members(data).is_empty() {
        return Ok(Sealed::NoPasswords);
    }
    let contents = sealed_contents(data, key_dir)?;
    let state = data.join(PASSWORD_LIST_STATE);
    let saved = common::json(&state, 64000);
    // Current: the passwords are as they were, and that list is the newest on the HDD and
    // undamaged (each file still matches its manifest's checksum). A damaged list is never
    // current, or every weekly USB copy would stay incomplete.
    let current = saved["contents"].as_str() == Some(contents.as_str())
        && saved["run"]
            .as_str()
            .filter(|run| snapshot_stamp(run).is_some())
            .is_some_and(|run| {
                newest_sealed_snapshot(lists)
                    .is_some_and(|(p, manifest)| p == lists.join(run) && intact(&p, &manifest))
            });
    if current {
        // Also on a day without a new list: the night's report names the lists from before a
        // new apps drive each time, and those the owner let go are deleted.
        keep_newest_lists(lists, *USB_PASSWORD_LISTS)?;
        return Ok(Sealed::Current);
    }
    // "-0": made by setup (a monthly snapshot's number is 1 or more).
    let run = format!("{}-0", (now.max(0.0) * 1e6) as u64);
    common::directory(lists, 0o700)?;
    let folder = lists.join(&run);
    common::directory(&folder, 0o700)?;
    let made = (|| {
        if crate::maintenance::encrypt_secrets_with(data, &folder, key_dir)? != "encrypted" {
            return Err(Error::new("There are no app password files to encrypt yet"));
        }
        let mut sums = json!({});
        for (key, file) in SECRETS_FILES {
            sums[key] = json!(common::digest(&folder.join(file))?);
        }
        // The monthly snapshot's manifest format, with only the password list in it: the
        // recovery menu and backup_secrets.py open it like a snapshot's.
        common::atomic_json(
            &folder.join("manifest.json"),
            &json!({"format": "neko-maintenance-v1", "kind": "password-list", "created_at": now, "sha256": sums, "origin": origin::job_stamp("passwords")}),
        )
    })();
    if let Err(e) = made {
        let _ = fs::remove_dir_all(common::safe(&folder)?);
        return Err(e);
    }
    keep_newest_lists(lists, *USB_PASSWORD_LISTS)?;
    common::atomic_json(&state, &json!({"run": run, "contents": contents}))?;
    Ok(Sealed::Made(run))
}
/// A checksum of the password files' contents now (each file's name and checksum) and of
/// the backup certificate they are sealed for: changes when a password or the key does.
fn sealed_contents(data: &Path, key_dir: &Path) -> Result<String> {
    let mut listed = vec![format!(
        "cert {}",
        common::digest(&key_dir.join(crate::maintenance::SECRETS_CERT))?
    )];
    for member in crate::maintenance::sealed_members(data) {
        let path = data.join(&member);
        if fs::symlink_metadata(&path)?.is_dir() {
            walk(&path, &mut |file| {
                let name = file
                    .strip_prefix(data)
                    .unwrap_or(file)
                    .display()
                    .to_string();
                listed.push(format!("{name} {}", common::digest(file)?));
                Ok(())
            })?;
        } else {
            listed.push(format!("{member} {}", common::digest(&path)?));
        }
    }
    listed.sort();
    Ok(common::sha(listed.join("\n").as_bytes()))
}
/// Physical disks a block device lives on (through partitions, encryption, LVM).
fn disks_of(device: &str) -> Option<std::collections::BTreeSet<String>> {
    let (code, out) =
        common::command(&["lsblk", "-s", "-n", "-r", "-o", "NAME,TYPE", device], 10).ok()?;
    (code == 0).then(|| parse_disks(&out))
}
pub(crate) fn parse_disks(lsblk: &str) -> std::collections::BTreeSet<String> {
    lsblk
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            let name = fields.next()?;
            (fields.next()? == "disk").then(|| name.to_string())
        })
        .collect()
}
/// Every disk holding a device of the filesystem at `path`. A Btrfs pool over several
/// disks (the system's, say) names one member as the mounted source; the others carry
/// the same UUID and count too.
fn disks_under(path: &Path) -> Option<std::collections::BTreeSet<String>> {
    let out = common::findmnt("UUID,SOURCE", "--target", path, 10).ok()??;
    let (uuid, source) = match out.split_whitespace().collect::<Vec<_>>()[..] {
        [uuid, source] => (uuid.to_string(), source.to_string()),
        [source] => (String::new(), source.to_string()),
        _ => return None,
    };
    // btrfs shows "/dev/sdb1[/subvolume]".
    let source = source.split('[').next()?.trim().to_string();
    if !source.starts_with("/dev/") {
        return None;
    }
    let mut disks = disks_of(&source)?;
    if !uuid.is_empty() {
        let (code, listed) =
            common::command(&["lsblk", "-r", "-n", "-p", "-o", "NAME,UUID"], 10).ok()?;
        if code == 0 {
            for device in members(&listed, &uuid) {
                disks.extend(disks_of(&device).unwrap_or_default());
            }
        }
    }
    Some(disks)
}
/// The devices lsblk ("NAME UUID" lines) lists with the filesystem UUID `uuid`.
fn members(lsblk: &str, uuid: &str) -> Vec<String> {
    lsblk
        .lines()
        .filter_map(
            |line| match line.split_whitespace().collect::<Vec<_>>()[..] {
                [name, id] if id == uuid => Some(name.to_string()),
                _ => None,
            },
        )
        .collect()
}
/// The USB drive must be a disk of its own: a partition of the system disk, the SSD or
/// the media HDD fails together with what it protects. Checked every week, also for a
/// drive chosen in saved settings rather than in the picker.
fn own_disk(device: &Path, data: &Path, media: &Path) -> Result<()> {
    let usb = disks_of(&device.to_string_lossy())
        .filter(|d| !d.is_empty())
        .ok_or_else(|| {
            Error::new("NekoServer couldn't tell which disk the USB backup drive is on")
        })?;
    for (what, path) in [
        ("the apps drive", data),
        ("the media drive", media),
        ("the system drive", Path::new("/")),
    ] {
        if let Some(other) = disks_under(path) {
            if !usb.is_disjoint(&other) {
                return Err(Error::new(&format!(
                    "The USB backup drive is on the same disk as {what}. It must be a separate drive"
                )));
            }
        }
    }
    Ok(())
}
/// exFAT has no owners or permissions: `chmod` is silently ignored there and the mount
/// options alone decide who can read the files. The backup holds private copies
/// (Nextcloud files, database dumps), so an exFAT drive is mounted for root only.
const PRIVATE_EXFAT: &str = "uid=0,gid=0,fmask=0177,dmask=0077";
/// How the mount program is told to use Linux's own exFAT driver (shared.json).
fn exfat_mount_arguments() -> Vec<&'static str> {
    common::SHARED["exfat_mount"]["arguments"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect()
}
fn usb_mount_options(fstype: &str) -> String {
    if fstype == "exfat" {
        format!("rw,nosuid,nodev,noexec,{PRIVATE_EXFAT}")
    } else {
        "rw,nosuid,nodev".to_string()
    }
}
/// Mounted read-only (findmnt's OPTIONS), as the recovery menu mounts the USB drive
/// while it reads a backup from it.
fn read_only(options: &str) -> bool {
    options.split(',').any(|option| option == "ro")
}
/// Are these mount options private (root only)? Filesystems with real permissions are,
/// since the backup sets them itself; exFAT needs uid/gid 0 and masks that hide
/// everything from group and others.
fn private_options(options: &str, fstype: &str) -> bool {
    if fstype != "exfat" {
        return true;
    }
    let get = |key: &str| {
        options
            .split(',')
            .find_map(|o| o.strip_prefix(key)?.strip_prefix('='))
    };
    let hidden = |key: &str| {
        get(key)
            .and_then(|v| u32::from_str_radix(v, 8).ok())
            .is_some_and(|m| m & 0o077 == 0o077)
    };
    get("uid").unwrap_or("0") == "0"
        && get("gid").unwrap_or("0") == "0"
        && hidden("fmask")
        && hidden("dmask")
}
fn require_private_mount(dest: &Path, fstype: &str) -> Result<()> {
    let found = common::findmnt("FSTYPE", "--mountpoint", dest, 10)?.unwrap_or_default();
    if fstype == "exfat" && found.trim() == "fuseblk" {
        return Err(Error::new(&filled(
            "The USB backup drive is open through another program (exfat-fuse), so the backup can't check which accounts can read it. {advice}",
            &[("advice", &fuse_advice(dest))],
        )));
    }
    let options = common::findmnt("OPTIONS", "--mountpoint", dest, 10)?.unwrap_or_default();
    if !private_options(&options, fstype) {
        return Err(Error::new(
            "The USB backup drive is open in a way that lets other accounts on your server read it. Close it, and the backup opens it again so that only the administrator can read it",
        ));
    }
    Ok(())
}
pub fn validate_external(dest: &Path, uuid: &str) -> Result<()> {
    common::safe(dest)?;
    if uuid.trim().is_empty() || !dest.is_dir() {
        return Err(Error::new(
            "The USB backup drive is not set up: your settings don't name it, or its folder is missing",
        ));
    }
    // A backup drive that is a folder a NAS shares (NFS) has no UUID: its identity.
    let found = match common::drive_at(dest, 10) {
        Ok(found) => found.unwrap_or_default(),
        // findmnt killed on a drive the copy's own writes keep busy: the kernel's mount
        // table knows without reading the drive.
        Err(_) => common::mount_table_entry(dest).unwrap_or_default(),
    };
    let fields = found.split_whitespace().collect::<Vec<_>>();
    if fields.len() < 3 || !fields[0].eq_ignore_ascii_case(uuid) {
        return Err(Error::new(
            "The USB backup drive is not connected, your server can't open it, or a different drive is in its place",
        ));
    }
    Ok(())
}
fn success(args: &[&str], timeout: u64) -> Result<()> {
    let (code, _) = common::command(args, timeout)?;
    if code != 0 {
        return Err(common::failed(args, code, "A drive command failed"));
    }
    Ok(())
}
/// How a job finished: completely, or with named files left out (`partial`).
#[derive(Debug, Default)]
pub struct Outcome {
    pub partial: Option<Value>,
}
pub fn execute<F: FnOnce() -> Result<()>>(
    data: Option<&Path>,
    name: &str,
    cfg: &Path,
    operation: F,
) -> Result<()> {
    execute_with(data, name, cfg, || operation().map(|_| Outcome::default()))
}
/// Run a job and record its report. A partial result is recorded as "partial" with
/// what was left out, and does not count as a full success (`last_success` stays).
pub fn execute_with<F: FnOnce() -> Result<Outcome>>(
    data: Option<&Path>,
    name: &str,
    cfg: &Path,
    operation: F,
) -> Result<()> {
    execute_keeping(data, name, cfg, &gave_way, operation)
}
/// A job refused before its run (`open_job` or `coordinate`: a drive away or failing its
/// check) has the refusal in its report `name` too, as `execute` records one during the
/// run: otherwise the dashboard says only that its service could not run.
pub fn recorded<T>(a: &Args, name: &str, ready: Result<T>) -> Result<T> {
    let Err(refusal) = ready else {
        return ready;
    };
    // With no SSD to write the report on, the refusal is returned as it was.
    let cfg = a.path("config")?;
    let data = drive_mount(&common::json(&cfg, 64000), "data_ssd", "data_mount").ok();
    Err(execute(data.as_deref(), name, &cfg, || Err(refusal)).expect_err("a refusal"))
}
/// `execute_with`, where an error `keeps` accepts leaves the report as it was before the
/// run instead of recording a failure (every job keeps it for one that gave way).
fn execute_keeping<F: FnOnce() -> Result<Outcome>>(
    data: Option<&Path>,
    name: &str,
    cfg: &Path,
    keeps: &dyn Fn(&Error) -> bool,
    operation: F,
) -> Result<()> {
    let Some(data) = data else {
        return operation().map(|_| ());
    };
    common::safe(data)?;
    ssd_takes_writes(data)?;
    guard_data(cfg, data)?;
    if !common::mounted(data) {
        return Err(Error::new("The apps drive is not connected"));
    }
    let path = data.join(format!("reports/jobs/{name}.json"));
    let old = common::json(&path, common::REPORT_LIMIT);
    let now = common::now();
    let settings = common::json(cfg, 64000);
    let look = backup_here::connected(&settings);
    let row = running_row(name, now, &old);
    let mut row = backup_here::starts_on_this_drive(row, &settings, name, &old, look);
    common::atomic_json(&path, &row)?;
    // After the report says "running", so a drive that takes no writes is the job's reason.
    let result =
        backup_drives_take_writes(cfg, READS_ONLY.get().copied()).and_then(|()| operation());
    row["finished_at"] = json!(common::now());
    let row = settled_report(row, &old, &result, keeps);
    let look = backup_here::connected(&settings);
    let mut row = backup_here::ended_on_this_drive(row, &settings, name, look);
    // The backups from before the drive was replaced that this run kept, for the
    // dashboard (origin.rs); a run that gave way keeps the report before it whole.
    if let (Some(held), false) = (origin::taken(), row.is_null()) {
        row["old_backups"] = held;
    }
    let row = report_that_fits(row);
    // The report lives on the SSD: with the SSD gone it cannot be written, and the job's
    // own error still comes first.
    let reported = (|| {
        if !common::mounted(data) {
            return Err(Error::new(
                "The apps drive was disconnected before the task could save its report",
            ));
        }
        guard_data(cfg, data)?;
        if row.is_null() {
            // The job gave way and had no report before: the "running" row goes again.
            return match fs::remove_file(&path) {
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
                other => other.map_err(Error::from),
            };
        }
        common::atomic_json(&path, &row)
    })();
    common::first_error(result, reported).map(|_| ())
}
/// The report to save once the job ended: `row` (the running report) settled by how the
/// job went. An error `keeps` accepts (a job that gave way did not run and did not
/// fail) saves the report as it was before the run (`old`) again, so the last real
/// result stays on the dashboard (Null when there was none).
fn settled_report(
    mut row: Value,
    old: &Value,
    result: &Result<Outcome>,
    keeps: &dyn Fn(&Error) -> bool,
) -> Value {
    match result {
        Ok(Outcome {
            partial: Some(missing),
        }) => {
            row["status"] = json!("partial");
            row["missing"] = missing.clone();
            row["last_partial"] = json!(common::now());
        }
        Ok(_) => {
            row["status"] = json!("pass");
            row["last_success"] = json!(common::now());
        }
        Err(e) if keeps(e) => return old.clone(),
        Err(e) => {
            row["status"] = json!("fail");
            // Private report: why and at which step, so "inspect logs" is not the only clue.
            row["reason"] = json!(common::sanitize(&e.to_string()));
            if let Some(id) = reason_id(e) {
                row["reason_id"] = json!(id);
            }
            // Putting things back failed too (the monthly update, an app's update): said
            // by a flag, so a later run that puts them back can say the update was undone.
            if e.is(ErrorKind::WayBackFailed) {
                row["way_back_failed"] = json!(true);
            }
            row["stage"] = json!(common::current_stage());
        }
    }
    row
}
/// The id of an app backup not made because an app did not stop cleanly (`reason_id`).
pub(crate) const APP_NOT_STOPPED: &str = "app_not_stopped";
/// The id a failed job's report saves beside its reason ("reason_id") for a failure
/// other programs act on: the dashboard's alerts (collect.rs) and setup's known fixes
/// (known_fixes.py), whatever the reason's words. A format, never reworded.
pub(crate) fn reason_id(e: &Error) -> Option<&'static str> {
    match e.kind() {
        ErrorKind::UsbMissing => Some("usb_missing"),
        ErrorKind::DriveMissing => Some("drive_missing"),
        ErrorKind::AppNotStopped => Some(APP_NOT_STOPPED),
        _ => None,
    }
}
/// A report that fits in what is read back (common::REPORT_LIMIT): a partial run's list
/// of what was left out (50 long Nextcloud paths, say) could pass it, and the next run
/// would then read the report as empty and lose `last_success`. The list is shortened,
/// its texts first, then its length; its count words stay.
fn report_that_fits(mut row: Value) -> Value {
    let size = |v: &Value| serde_json::to_vec(v).map_or(usize::MAX, |b| b.len());
    if size(&row) <= common::REPORT_LIMIT {
        return row;
    }
    shorten_texts(&mut row["missing"], 300);
    while size(&row) > common::REPORT_LIMIT && halve_lists(&mut row["missing"]) {}
    if size(&row) > common::REPORT_LIMIT {
        row["missing"] = json!([
            "The list of what was left out is too long to store here. It is in the backup's log"
        ]);
    }
    row
}
fn shorten_texts(v: &mut Value, most: usize) {
    match v {
        Value::String(s) if s.chars().count() > most => {
            *s = s.chars().take(most).collect::<String>() + "…";
        }
        Value::Array(rows) => rows.iter_mut().for_each(|r| shorten_texts(r, most)),
        Value::Object(map) => map.values_mut().for_each(|r| shorten_texts(r, most)),
        _ => {}
    }
}
/// Every list in `v` cut to half its length; false when none had anything left to cut.
fn halve_lists(v: &mut Value) -> bool {
    match v {
        Value::Array(rows) if rows.len() > 1 => {
            rows.truncate(rows.len() / 2);
            true
        }
        Value::Array(rows) => halve_each(rows.iter_mut()),
        Value::Object(map) => halve_each(map.values_mut()),
        _ => false,
    }
}
/// halve_lists on every one of `rows` (each, not up to the first that had a list).
fn halve_each<'a>(rows: impl Iterator<Item = &'a mut Value>) -> bool {
    let mut cut = false;
    for row in rows {
        cut |= halve_lists(row);
    }
    cut
}
/// A job that gave way did not fail: to setup (`common::postponed`), or the weekly USB
/// copy to the monthly run (`yielded`). Nothing is recorded against it, and it runs
/// again at its next time.
fn gave_way(e: &Error) -> bool {
    common::postponed(e) || yielded(e)
}
/// The monthly check of the USB drive records only a result of the copies themselves
/// over the weekly job's report: damage (INTEGRITY) is one, a drive that could not be
/// copied to this month is not.
fn monthly_check_keeps(e: &Error) -> bool {
    gave_way(e) || !e.is(ErrorKind::BackupDamaged)
}
/// A job gave way to the monthly run: the weekly USB copy (the monthly run copies the
/// drive itself), or a nightly job that waited its 3 hours for it (MONTHLY_SKIP).
pub fn yielded(e: &Error) -> bool {
    e.is(ErrorKind::GaveWayToMonthly)
}
/// Said by a nightly or weekly job that waited its 3 hours while the monthly update
/// still held the jobs' lock. On the 1st the monthly run keeps that lock for its whole
/// run (up to 18 hours), so the night's jobs cannot run though nothing is wrong. Not a
/// failure: no alert, the report stays as it was.
const MONTHLY_SKIP: &str = "Skipped because of the monthly check";
fn monthly_skip() -> Error {
    Error::of(ErrorKind::GaveWayToMonthly, &filled(
        "{skip}. It was still running after this task waited 3 hours, and only one of them can run at a time. Nothing failed, and you don't need to do anything. This task runs again at its usual time",
        &[("skip", &MONTHLY_SKIP)],
    ))
}
/// Said when the weekly USB copy finds the monthly run at work: no failure, the drive
/// gets its copy from the monthly run and the weekly copy runs again next week.
const MONTHLY_YIELD: &str = "The monthly check is running, so this week's USB copy did not start. The monthly check makes its own copy to the USB backup drive";
/// Add `key` to the report of job `name` after it failed (the monthly update says that
/// it was undone). The next run starts a new report, without it.
pub(crate) fn note_failed_report(
    cfg: &Path,
    data: &Path,
    name: &str,
    key: &str,
    value: Value,
) -> Result<()> {
    note_report(cfg, data, name, &["fail"], (key, value))
}
/// Add `key` to the report of job `name` when it ended as one of `ended` ("fail",
/// "partial"): what the job knows of its result that the report's own fields do not say.
pub(crate) fn note_report(
    cfg: &Path,
    data: &Path,
    name: &str,
    ended: &[&str],
    (key, value): (&str, Value),
) -> Result<()> {
    guard_data(cfg, data)?;
    let path = data.join(format!("reports/jobs/{name}.json"));
    let mut row = common::json(&path, common::REPORT_LIMIT);
    if !ended.iter().any(|status| row["status"] == *status) {
        return Ok(());
    }
    row[key] = value;
    common::atomic_json(&path, &report_that_fits(row))
}
/// The flag a failed monthly run's report carries while it is set to try again the next
/// night (maintenance.rs retry_next_night).
pub(crate) const RETRYING: &str = "retrying";
/// Whether a failed run's report says it was set to try again: its flag (RETRYING); for
/// a report written by 2.0.0-rc.13 or earlier, which has none, the sentence it noted then
/// ("retry_at") being there.
pub(crate) fn set_to_retry(report: &Value) -> bool {
    match report[RETRYING].as_bool() {
        Some(retrying) => retrying,
        None => report["retry_at"].is_string(),
    }
}
/// A job's report as it starts. The last success is kept as saved: one saved while the
/// clock was ahead is still the last success after the clock is put back (the dashboard
/// shows it as now). So are the nights a failed run was tried again, while it is set to
/// try again, for a run that is cut off.
fn running_row(name: &str, now: f64, old: &Value) -> Value {
    let mut row = json!({"job":name,"status":"running","started_at":now,"finished_at":null,"last_success":common::kept_time(&old["last_success"])});
    if set_to_retry(old) {
        row["retries"] = old["retries"].clone();
    }
    row
}
pub(crate) fn guard_data(cfgpath: &Path, data: &Path) -> Result<()> {
    let c = common::json(cfgpath, 64000);
    let uuid = c["storage"]["data_ssd"]["uuid"].as_str().unwrap_or("");
    let fstype = c["storage"]["data_ssd"]["fstype"].as_str().unwrap_or("");
    if c["data_mount"].as_str() != data.to_str() || uuid.is_empty() || fstype.is_empty() {
        return Err(Error::new(
            "Your settings don't say which drive is the apps drive",
        ));
    }
    // The same check as the full one (UUID, filesystem type and Btrfs subvolume), for the
    // SSD only: Immich's resume uses only this one, and must never start Immich (nor take
    // the jobs' lock) on another tree of the same drive.
    checked_drive(&c, "data_ssd", data).map(drop)
}
/// A snapshot job's settings and both drives, checked: root only, both drives
/// mounted where the settings say, with the identities they name.
pub struct Job {
    pub cfgpath: PathBuf,
    pub cfg: Value,
    pub data: PathBuf,
    pub media: PathBuf,
}
pub fn open_job(a: &crate::Args, limit: usize) -> Result<Job> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::json(&cfgpath, limit);
    let data = drive_mount(&cfg, "data_ssd", "data_mount")?;
    let media = drive_mount(&cfg, "media_hdd", "media_mount")?;
    wait_for_late_drives(&cfgpath)?;
    guard(&cfgpath, &data, &media)?;
    Ok(Job {
        cfgpath,
        cfg,
        data,
        media,
    })
}
/// Where the settings say the drive `key` is mounted (`mount_key`). A drive Linux shut
/// down after errors is said so; otherwise the look at its folder fails with only
/// "Input/output error (os error 5)", for every job and Docker's start guard.
fn drive_mount(cfg: &Value, key: &str, mount_key: &str) -> Result<PathBuf> {
    let folder = cfg[mount_key].as_str().unwrap_or("");
    common::mount_path(folder).map_err(|e| {
        no_writes(key, Path::new(folder), true)
            .map(|why| Error::new(&why))
            .unwrap_or(e)
    })
}
/// Why the drive `key` mounted at `path` takes no new files, in words for the person, or
/// None. `shut_down_only`: only a drive Linux shut down (nothing on it can be read either),
/// for the checks that must still reach a read-only drive (the recovery menu checks it).
fn no_writes(key: &str, path: &Path, shut_down_only: bool) -> Option<String> {
    let shut_down = common::shut_down(&fs::symlink_metadata(path));
    let read_only = !shut_down_only
        && common::filesystem_read_only(
            &fs::read_to_string("/proc/self/mountinfo").unwrap_or_default(),
            path,
        );
    no_writes_said(key, path, shut_down, read_only)
}
fn no_writes_said(key: &str, path: &Path, shut_down: bool, read_only: bool) -> Option<String> {
    let what = if shut_down {
        "stopped answering. Linux shut it down after errors, so nothing on it can be read or saved until your server restarts"
    } else if read_only {
        "takes no new files. Linux made it read-only after write errors (a loose cable or a failing drive)"
    } else {
        return None;
    };
    Some(format!(
        "The {} ({}) {what}. To check it, run  sudo bash install.sh --recover  and choose {}",
        drive_called(key),
        path.display(),
        crate::collect::check_drive_choice()
    ))
}
/// Before a job writes anything: the drives the backups write into take new files, like
/// the SSD before them (a drive that only holds films or music is never written by the
/// backups). Otherwise a drive Linux turned read-only makes the job fail part-way with
/// only "Read-only file system (os error 30)", naming no drive. A job that names what it
/// uses (`needs`, from reads_only) without the backups, as the system updates, writes no
/// backup and is not held back.
fn backup_drives_take_writes(cfgpath: &Path, needs: Option<&[&str]>) -> Result<()> {
    if needs.is_some_and(|needs| !needs.contains(&"backups")) {
        return Ok(());
    }
    let c = common::json(cfgpath, 64000);
    let why = backup_drives(&c)?
        .iter()
        .find_map(|(key, path)| no_writes(key, path, false));
    why.map_or(Ok(()), |why| Err(Error::new(&why)))
}
/// The drives every backup writes into, as (key, mount folder): the HDD, and the Extra
/// drive the backups were moved to on the Drives page.
fn backup_drives(c: &Value) -> Result<Vec<(String, PathBuf)>> {
    let mut written = vec![(
        "media_hdd".to_string(),
        drive_mount(c, "media_hdd", "media_mount")?,
    )];
    let moved = c["locations"]["backups"].as_str().unwrap_or("");
    if common::extra_drive(c, moved) {
        written.push((moved.to_string(), placed_folder(c, moved)?));
    }
    Ok(written)
}
/// The drive the backups are on, as the messages that ask to free space there name it:
/// "HDD (<its folder>)", or "drive d4 (<its folder>)" once they were moved to d4.
pub(crate) fn backups_drive(c: &Value) -> String {
    match backup_drives(c).unwrap_or_default().pop() {
        Some((key, folder)) => format!("{} ({})", drive_called(&key), folder.display()),
        None => "media drive".to_string(),
    }
}
/// A job interrupted while running is recorded as failed.
/// A cut-off snapshot left something to finish: its resume journal, or a report still
/// saying "running" (cut off before it wrote a journal).
pub fn needs_resume(journal: &Path, report: &Path) -> bool {
    journal.exists() || common::json(report, 64000)["status"] == "running"
}
pub fn mark_interrupted(report: &Path, why: &str) -> Result<()> {
    let mut row = common::json(report, 64000);
    if row["status"] == "running" {
        row["status"] = json!("fail");
        row["finished_at"] = json!(common::now());
        // Said on the dashboard: without it a cut-off run read as a failure with no cause.
        row["reason"] = json!(why);
        common::atomic_json(report, &row)?;
    }
    Ok(())
}
pub const INTERRUPTED: &str = "This backup stopped half way, because your server stopped or restarted while it was running. The apps it had paused were started again, and your earlier backups are not affected. The next scheduled backup makes a new one";
/// A resume journal whose work is done: removed, and the removal made durable.
pub fn finish_journal(path: &Path) -> Result<()> {
    fs::remove_file(path)?;
    fs::File::open(
        path.parent()
            .ok_or_else(|| Error::new("NekoServer couldn't find the folder of its own record"))?,
    )?
    .sync_all()?;
    Ok(())
}
/// A snapshot being built: `<root>/.snapshot-<time>-<pid>.partial`, private, with its
/// copied files under `payload`.
pub struct Stage {
    pub name: String,
    pub dir: PathBuf,
    pub payload: PathBuf,
}
/// A snapshot that failed is removed as the run ends: it is as big as a whole snapshot,
/// and would otherwise stay on the drive until the next night's run. A published one was
/// renamed away; one cut off by a power cut is cleared by the next run.
impl Drop for Stage {
    fn drop(&mut self) {
        if fs::symlink_metadata(&self.dir).is_ok_and(|m| m.is_dir()) {
            let _ = fs::remove_dir_all(&self.dir);
        }
    }
}
/// Called with the job's lock held: what an earlier run that failed or was cut off left
/// half-made (each as big as a whole snapshot) is removed first, or a full drive would
/// stay full and every later run fail too.
pub fn stage_snapshot(root: &Path) -> Result<Stage> {
    common::clear_leftovers(root, true)?;
    common::on_drive(root)?;
    let name = format!(
        "snapshot-{}-{}",
        (common::now() * 1000000.0) as u128,
        std::process::id()
    );
    let dir = root.join(format!(".{name}.partial"));
    fs::create_dir(&dir)?;
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o700))?;
    let payload = dir.join("payload");
    common::directory(&payload, 0o700)?;
    Ok(Stage { name, dir, payload })
}
/// Make the copied files durable, check (`check`, normally the drives again), write the
/// manifest, publish the snapshot under its final name (never over another one), and
/// keep the newest `keep`, with `protected` on top (common::prune_snapshots).
pub fn publish_snapshot(
    root: &Path,
    stage: &Stage,
    files: &[Value],
    check: impl FnOnce() -> Result<()>,
    manifest: &Value,
    keep: u64,
    protected: &[String],
) -> Result<()> {
    for row in files.iter().rev().filter(|r| r["kind"] == "directory") {
        fs::File::open(stage.payload.join(row["path"].as_str().unwrap_or("")))?.sync_all()?;
    }
    fs::File::open(&stage.payload)?.sync_all()?;
    check()?;
    common::atomic_json(&stage.dir.join("manifest.json"), manifest)?;
    fs::File::open(&stage.dir)?.sync_all()?;
    let target = root.join(&stage.name);
    common::rename_noreplace(&stage.dir, &target)?;
    fs::File::open(root)?.sync_all()?;
    common::prune_snapshots(root, keep, Some(&stage.name), protected)?;
    Ok(())
}
/// How many snapshots a nightly job keeps: a whole number from 1 to 7 (`keep`, from the
/// job's settings, where setup wrote it). An older setting outside that range (up to
/// 3650; 0 kept every snapshot) is still honoured, but only when setup marked it as the
/// earlier setting (`earlier` is true). Anything else is refused: the count comes back
/// as 0, which removes nothing, with the reason to report. The backup itself still runs:
/// a wrong number must never cost a night's backup, nor a backup.
pub fn keep_count(keep: &Value, earlier: &Value, setting: &str) -> (u64, Option<String>) {
    match keep.as_u64() {
        Some(count) if (1..=7).contains(&count) => (count, None),
        Some(count) if earlier.as_bool() == Some(true) && count <= 3650 => (count, None),
        _ => (
            0,
            Some(filled(
                "The number of backups to keep (\"keep_snapshots\" under \"{setting}\") is {keep}, but it must be a whole number from 1 to 7. No older backup was deleted. Run setup again to set it: sudo bash install.sh",
                &[("setting", &setting), ("keep", &keep)],
            )),
        ),
    }
}
/// Room in `root` for a new snapshot: `needed` bytes free (its files plus a reserve).
/// While the drive is short, the oldest snapshots are removed first, but the newest
/// complete one always stays, as the one good backup. Still short: the error `short`
/// gives (told what is free). Without this a full drive would fail every night.
/// Nothing is removed when removing every older snapshot would still not make the room
/// (a drive filled by something else: the films, say): that would cost all backups but
/// one for a backup that cannot be made anyway.
/// The `held` snapshots (from before the drive was replaced, origin.rs) are never removed
/// and give no room.
/// Returns the names removed, for the report (`short_history`).
pub fn make_room(
    root: &Path,
    needed: u128,
    held: &[String],
    short: &dyn Fn(u128) -> String,
) -> Result<Vec<String>> {
    make_room_with(
        root,
        needed,
        held,
        &|| {
            // Btrfs gives freed space back only once its transaction is written.
            if let Ok(dir) = fs::File::open(root) {
                // SAFETY: syncfs only takes a descriptor, and `dir` stays open for the whole call.
                // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
                unsafe { libc::syncfs(std::os::fd::AsRawFd::as_raw_fd(&dir)) };
            }
            common::free_bytes(root)
        },
        &|name| tree_bytes(&root.join(name)),
        short,
    )
}
/// The room removing `folder` gives back: what its files take on the drive. A part that
/// can't be read counts as nothing, so the room is never overestimated.
pub(crate) fn tree_bytes(folder: &Path) -> u128 {
    let Ok(entries) = fs::read_dir(folder) else {
        return 0;
    };
    entries
        .flatten()
        .map(|entry| match fs::symlink_metadata(entry.path()) {
            Ok(meta) if meta.is_dir() => tree_bytes(&entry.path()),
            Ok(meta) => meta.blocks() as u128 * 512,
            Err(_) => 0,
        })
        .sum()
}
fn make_room_with(
    root: &Path,
    needed: u128,
    held: &[String],
    free: &dyn Fn() -> Result<u128>,
    size: &dyn Fn(&str) -> u128,
    short: &dyn Fn(u128) -> String,
) -> Result<Vec<String>> {
    let mut have = free()?;
    if have >= needed {
        return Ok(vec![]);
    }
    let removable = || -> Result<Vec<(common::AgeKey, String)>> {
        let mut found = common::complete_snapshots(root)?;
        found.retain(|(_, name)| !held.contains(name));
        Ok(found)
    };
    // Every snapshot but the newest could go: is that enough?
    let found = removable()?;
    let older = &found[..found.len().saturating_sub(1)];
    let gain: u128 = older.iter().map(|(_, name)| size(name)).sum();
    if have.saturating_add(gain) < needed {
        let sentence = if older.is_empty() {
            "{short}. There is no older backup that could be deleted to make room: the newest one is always kept. Free up space on that drive"
        } else {
            "{short}. No older backup was deleted: even deleting all of them except the newest, which is always kept, would not free enough space. Free up space on that drive"
        };
        return Err(Error::new(&filled(sentence, &[("short", &short(have))])));
    }
    let mut removed = vec![];
    loop {
        let found = removable()?;
        let [(_, oldest), _, ..] = found.as_slice() else {
            // Less came free than the snapshots took (something else is filling the drive).
            return Err(failed_after_room(root, &removed, Error::new(&short(have))));
        };
        common::remove_snapshot(root, oldest)?;
        println!("{}", filled(
            "The drive was short of space, so the oldest backup ({oldest}) was deleted early. The newest ones are kept.",
            &[("oldest", &Technical(oldest))],
        ));
        removed.push(oldest.clone());
        let after = free()?;
        if after >= needed {
            return Ok(removed);
        }
        if after <= have {
            // Removing it gave nothing back (a Btrfs snapshot tool such as snapper keeps
            // its blocks): removing more would cost backups for nothing.
            return Err(failed_after_room(root, &removed, Error::new(&short(after))));
        }
        have = after;
    }
}
/// The error of a backup that failed after `make_room` had removed snapshots (`removed`)
/// for it: the reason, and that older backups went for a backup that was not made, so
/// the dashboard does not show the history as whole. Unchanged when nothing was removed.
pub fn failed_after_room(root: &Path, removed: &[String], error: Error) -> Error {
    if removed.is_empty() {
        return error;
    }
    let left = common::complete_snapshots(root)
        .map(|found| found.len())
        .unwrap_or(0);
    Error::new(&counted(
        removed.len(),
        &Forms::new(
            "{error}. Before it failed, {count} older backup was deleted to make room on the drive your backups are on. Backups that are left: {left}. Free up space there",
            "{error}. Before it failed, {count} older backups were deleted to make room on the drive your backups are on. Backups that are left: {left}. Free up space there",
        ),
        &[("error", &error), ("left", &left)],
    ))
}
/// What the report says when `make_room` removed snapshots (`removed`) and, with the new
/// one published, `root` holds fewer than the `keep` snapshots the settings ask for: the
/// run is done in part, so the dashboard shows the history is shorter than believed.
/// Nothing when the kept number is still there (the removed ones were beyond it). With
/// `keep` 0 (every snapshot is kept, or the count was refused) any snapshot removed for
/// room is one the settings kept: it is said too, so such a run never reads as a plain
/// "pass" or as "no older backup was removed".
pub fn short_history(root: &Path, removed: &[String], keep: u64) -> Result<Option<Value>> {
    let left = common::complete_snapshots(root)?.len();
    if removed.is_empty() || (keep > 0 && left as u64 >= keep) {
        return Ok(None);
    }
    let remain = if keep == 0 {
        counted(
            left,
            &Forms::new("{count} backup is left now", "{count} backups are left now"),
            &[],
        )
    } else {
        counted(
            keep,
            &Forms::new(
                "Your settings keep {count} backup (\"keep_snapshots\" under \"app_backup\"). Backups that are left now: {left}",
                "Your settings keep {count} backups (\"keep_snapshots\" under \"app_backup\"). Backups that are left now: {left}",
            ),
            &[("left", &left)],
        )
    };
    Ok(Some(json!([counted(
        removed.len(),
        &Forms::new(
            "The drive your backups are on was short of space, so {count} older app backup was deleted to make room for tonight's backup. {remain}",
            "The drive your backups are on was short of space, so {count} older app backups were deleted to make room for tonight's backup. {remain}",
        ),
        &[("remain", &remain)],
    )])))
}
/// Check the drives, take the lock monthly maintenance and the other jobs hold, then
/// check the drives again. Anything that starts or stops services (including resuming
/// after an interrupted backup) runs only after this, so it never acts on the wrong
/// drives or in the middle of a monthly update or its rollback.
/// Refused while a monthly update was cut off half-way (its journal says "updating" or
/// "restoring"): after a power cut its half-updated apps would otherwise be saved as the
/// newest backup, just before its way back replaces them. In the other phases the apps'
/// data is as it should be: before the update ("snapshot", "backed_up") nothing was
/// changed, and once "committed" the update stands and the apps are in use (only their
/// reopening is left), so the nightly backups go on. A journal that cannot be read
/// could be any phase, so it is refused. Checked with the shared lock held, after which
/// the monthly run cannot start or finish. The resume steps don't call this: they must
/// still be able to start the apps; nor does the settings backup, whose files the
/// monthly update never rolls back.
pub(crate) fn no_unfinished_update() -> Result<()> {
    no_unfinished_update_at(Path::new(*crate::maintenance::JOURNAL))
}
const UNFINISHED: &str = "An app update or the monthly check stopped half way, so this backup waits: it would save apps that are only half updated. To finish it, run: sudo systemctl start nekoserver-maintenance-resume.service";
fn no_unfinished_update_at(journal: &Path) -> Result<()> {
    if !journal.exists() {
        return Ok(());
    }
    let saved = common::bytes(journal, 4_000_000)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok());
    match saved.as_ref().and_then(|j| j["phase"].as_str()) {
        Some("snapshot" | "backed_up" | "committed") => Ok(()),
        Some(_) => Err(Error::new(UNFINISHED)),
        None => Err(Error::new(&filled(
            "NekoServer couldn't read its record of an app update or monthly check ({file}), so this backup waits: it could save apps that are only half updated. To finish it, run: sudo systemctl start nekoserver-maintenance-resume.service",
            &[("file", &Technical(journal.display()))],
        ))),
    }
}
/// Setup holds the same lock while it changes apps (also while it waits at a question):
/// a job that is still waiting for setup after the 3 hours is postponed, not failed.
pub fn coordinate(cfgpath: &Path, data: &Path, media: &Path) -> Result<fs::File> {
    wait_for_late_drives(cfgpath)?;
    guard(cfgpath, data, media)?;
    ssd_takes_writes(data)?;
    let held = recovery_lock(data)?;
    guard(cfgpath, data, media)?;
    Ok(held)
}
/// The jobs' lock is a file on the SSD: on an SSD turned read-only it can't be made, so
/// this says why at once instead of every job waiting 3 hours "for another NekoServer job".
fn ssd_takes_writes(data: &Path) -> Result<()> {
    match no_writes("data_ssd", data, false) {
        Some(why) => Err(Error::new(&why)),
        None => Ok(()),
    }
}
fn recovery_lock(data: &Path) -> Result<fs::File> {
    let wait = std::time::Duration::from_secs(3 * 3600);
    recovery_lock_within(&data.join("installer/recovery.lock"), wait, &unit_state)
}
/// The jobs' lock, waited for at most `wait`. A wait that ran out while the monthly
/// update was at work (`state` gives a unit's systemd state) is a skipped night, said
/// as that (monthly_skip), not a failure.
fn recovery_lock_within(
    lock: &Path,
    wait: std::time::Duration,
    state: &dyn Fn(&str) -> String,
) -> Result<fs::File> {
    // Gives way to a Drives job, an upgrade or a drive move too.
    common::nightly_lock_wait(lock, wait, wait).map_err(|e| {
        if common::waited_out(&e) && monthly_run_at_work(state) {
            monthly_skip()
        } else {
            e
        }
    })
}
/// `coordinate` for what needs only the SSD: starting Immich again after its nightly
/// pause. Immich and the lock live on the SSD, so a HDD that dropped out (the likeliest
/// reason a run failed part-way) must not keep Immich stopped until the next one.
fn coordinate_data(cfgpath: &Path, data: &Path) -> Result<fs::File> {
    guard_data(cfgpath, data)?;
    ssd_takes_writes(data)?;
    let held = recovery_lock(data)?;
    guard_data(cfgpath, data)?;
    Ok(held)
}
/// The subvolume in findmnt's source ("/dev/sdb1[/@data]" -> "/@data"; "" for the
/// filesystem's top level or another filesystem type).
pub(crate) fn subvolume_of(source: &str) -> &str {
    source
        .split_once('[')
        .map(|(_, rest)| rest.trim_end_matches(']').trim_end_matches('/'))
        .filter(|s| *s != "/")
        .unwrap_or("")
}
/// What the drive under `key` in the settings is called in a message: the SSD, the HDD,
/// the USB backup drive, or an extra drive named as the dashboard names it ("Extra drive d3").
pub(crate) fn drive_called(key: &str) -> String {
    match key {
        "data_ssd" => "apps drive".to_string(),
        "media_hdd" => "media drive".to_string(),
        "usb" => "USB backup drive".to_string(),
        name => filled("Extra drive {name}", &[("name", &Technical(name))]),
    }
}
/// What the drive check expected at `path` and what findmnt found there ("UUID FSTYPE
/// SOURCE", empty when nothing is mounted), so a wrong or missing drive is named. Worded
/// for every caller: the backups, Docker's start check and drive-return share it.
/// `other`: the drive of the settings (its key) whose filesystem was found instead.
fn identity_mismatch(
    key: &str,
    path: &Path,
    (uuid, fstype): (&str, &str),
    found: &str,
    other: Option<&str>,
) -> String {
    let drive = drive_called(key);
    let seen: Vec<&str> = found.split_whitespace().collect();
    let found = match found.trim() {
        // Saved with its id ("drive_missing", `reason_id`); known_fixes.py also knows
        // this one by "(UUID ...) is not connected" in a reason saved without one.
        "" => {
            return filled(
                "Drive check failed: the {drive} (UUID {uuid}, {fstype}) is not connected. Linux shows no drive at {folder}",
                &[
                    ("drive", &drive),
                    ("uuid", &uuid),
                    ("fstype", &fstype),
                    ("folder", &Technical(path.display())),
                ],
            )
        }
        // Another drive of these settings, out of its place (the SSD mounted at the HDD's
        // folder): named as such, never as a replaced drive, so the person is not sent to
        // set up a drive that was never replaced.
        shown if other.is_some() => filled(
            "Linux shows the {other} there instead ({shown}). Restart your server: it puts each drive in its own place. Or take the drive off that folder with: sudo umount {folder}",
            &[
                ("other", &drive_called(other.unwrap_or_default())),
                ("shown", &Technical(shown)),
                ("folder", &Technical(path.display())),
            ],
        ),
        // The right exFAT drive, mounted through FUSE (Arch's fuse-exfat): who may read it
        // can't be told there.
        _ if fstype == "exfat" && seen.first() == Some(&uuid) && seen.get(1) == Some(&"fuseblk") => {
            filled(
                "It is open through another program (exfat-fuse), so the backup can't check which accounts can read it. {advice}",
                &[("advice", &fuse_advice(path))],
            )
        }
        // A folder the NAS shares (NFS) that is not mounted: only systemd's automount
        // holds its place, and mounts it at the next use once the NAS answers.
        waiting if common::waits_for_first_use(waiting) => {
            "The shared folder is not connected: the NAS did not answer when it was last asked for it. Check that the NAS is on. The folder connects again on its own once the NAS answers".to_string()
        }
        // Another drive there: replaced, and this service's record still names the old one.
        seen => filled(
            "Linux shows another drive there ({seen}). If you replaced the drive, run setup again so that NekoServer uses the new one: sudo bash install.sh",
            &[("seen", &Technical(seen))],
        ),
    };
    filled(
        "Drive check failed: {folder} should be the {drive} (UUID {uuid}, {fstype}). {found}",
        &[
            ("folder", &Technical(path.display())),
            ("drive", &drive),
            ("uuid", &uuid),
            ("fstype", &fstype),
            ("found", &found),
        ],
    )
}
/// `check-drives`: setup's own check of the drives (neko_common.verify_storage asks it), the
/// one every job and Docker's start guard make, kept once, here: each drive named in
/// --drives (both when not given) is the one mounted (UUID, filesystem, Btrfs subvolume, the
/// NAS disk's WWN), no copy of it is connected, and the SSD and the HDD are two filesystems.
/// Setup asks this rather than keeping its own copy of the rules, so the two never disagree.
pub fn check_drives(a: &crate::Args) -> Result<()> {
    let cfg = common::json(&a.path("config")?, 2_000_000);
    let keys = a.get("drives").unwrap_or("data_ssd,media_hdd");
    let keys: Vec<&str> = keys.split(',').collect();
    let mut seen: Vec<(&str, String)> = vec![];
    for key in &keys {
        let mount = match *key {
            "data_ssd" => "data_mount",
            "media_hdd" => "media_mount",
            "usb" => "external_backup_mount",
            // A drive beyond the two that something is placed on.
            name if common::extra_drive(&cfg, name) => "",
            _ => return Err(Error::new("NekoServer doesn't know this drive")),
        };
        let path = match common::drive_folder(&cfg, key).filter(|_| mount.is_empty()) {
            Some(extra) => extra,
            None => drive_mount(&cfg, key, mount)?,
        };
        let uuid = if *key == "usb" {
            checked_drive(&usb_spec(&cfg), "usb", &path)?
        } else {
            checked_drive(&cfg, key, &path)?
        };
        // --writable (the acceptance check): the drive also takes new files. Otherwise the
        // right drive that Linux turned read-only after write errors passes as "mounted",
        // while every backup and app write on it fails. Without the flag a read-only drive
        // still passes: the recovery menu must reach one to check it.
        if a.flag("writable") {
            if let Some(why) = no_writes(key, &path, false) {
                return Err(Error::new(&why));
            }
        }
        let shared = seen
            .iter()
            .find(|(other, id)| *id == uuid && !may_share(&cfg, other, key));
        if let Some((other, _)) = shared {
            return Err(Error::new(&one_filesystem(other, key, &uuid)));
        }
        seen.push((key, uuid));
    }
    crate::startup::copies_of(&cfg, &keys)?;
    println!("ok");
    Ok(())
}
/// Two drives of the settings found to be one filesystem, named (any pair: the SSD, the
/// HDD, the USB drive or a drive something is placed on).
fn one_filesystem(a: &str, b: &str, uuid: &str) -> String {
    filled(
        "The {one} and the {other} are the same filesystem (UUID {uuid}). Each must be a separate drive. Run setup again to choose them: sudo bash install.sh",
        &[
            ("one", &drive_called(a)),
            ("other", &drive_called(b)),
            ("uuid", &uuid),
        ],
    )
}
/// Two drives of the settings may be one filesystem: the apps' and the media's, when
/// the settings keep each as a folder of it on purpose (common::roles_share_one_filesystem:
/// one drive for everything, or the disk Linux runs from). Every other pair, the USB
/// drive and any drive something else is placed on, must be a drive of its own.
fn may_share(cfg: &Value, a: &str, b: &str) -> bool {
    let roles = ["data_ssd", "media_hdd"];
    a != b && roles.contains(&a) && roles.contains(&b) && common::roles_share_one_filesystem(cfg)
}
/// The USB backup drive as a drive to check: its UUID and filesystem from the photo
/// settings, and its NAS disk (WWN) when it is one: the check the weekly copy makes.
fn usb_spec(cfg: &Value) -> Value {
    let photos = &cfg["photos"];
    let fstype = photos["external_backup_fstype"].as_str().unwrap_or("ext4");
    json!({"storage": {"usb": {"uuid": photos["external_backup_uuid"], "fstype": fstype,
        "network": photos["external_backup_network"]}}})
}
/// Seconds findmnt may take to read a drive's identity before the kernel's mount table
/// answers instead: short, as the dashboard's buttons wait for this check.
pub(crate) const FINDMNT_WAIT: u64 = 3;
/// The drive the settings (`c`) name under `key` is the one mounted at `path`: its UUID,
/// filesystem type and Btrfs subvolume. Returns its UUID.
pub(crate) fn checked_drive(c: &Value, key: &str, path: &Path) -> Result<String> {
    if let Some(why) = no_writes(key, path, true) {
        return Err(Error::new(&why));
    }
    let found = match common::drive_at(path, FINDMNT_WAIT) {
        Ok(found) => found.unwrap_or_default(),
        // findmnt killed after FINDMNT_WAIT on a drive a copy keeps busy (it reads the
        // filesystem's label block): the kernel's mount table knows without the read.
        Err(_) => common::mount_table_entry(path).unwrap_or_default(),
    };
    let uuid = drive_check(c, key, path, &found)?;
    // A drive on a NAS is also the same NAS disk (its WWN) setup chose: a restored or
    // cloned LUN carries the same filesystem UUID.
    let wwn = c["storage"][key]["network"]["wwn"].as_str().unwrap_or("");
    if !wwn.is_empty() {
        let source = found.split_whitespace().nth(2).unwrap_or("");
        let device = source.split('[').next().unwrap_or("");
        let (_, shown) = common::command(&["lsblk", "-n", "-s", "-o", "TYPE,WWN", device], 10)?;
        if let Some(problem) = other_nas_disk(path, wwn, &shown) {
            return Err(Error::new(&problem));
        }
    }
    Ok(uuid)
}
/// Why the drive at `path` is not on the NAS disk with `wwn`, or None. `shown`: lsblk's
/// "TYPE WWN" from the mounted device down to its disk (-s).
fn other_nas_disk(path: &Path, wwn: &str, shown: &str) -> Option<String> {
    let found = shown.lines().find_map(|line| {
        let mut fields = line.split_whitespace();
        (fields.next() == Some("disk")).then(|| fields.next().unwrap_or("").to_string())
    });
    match found.as_deref() {
        Some(seen) if seen == wwn => None,
        Some(seen) if !seen.is_empty() => Some(filled(
            "Drive check failed: {folder} has the right UUID but is on another NAS disk ({seen}, not {wwn}). It may be a restored or copied LUN. Run setup again to choose which one to use: sudo bash install.sh",
            &[
                ("folder", &Technical(path.display())),
                ("seen", &seen),
                ("wwn", &wwn),
            ],
        )),
        _ => Some(filled(
            "Drive check failed: NekoServer can't tell the NAS disk at {folder} apart from others (Linux shows no WWN for it), so it is not used",
            &[("folder", &Technical(path.display()))],
        )),
    }
}
/// `checked_drive` for what findmnt said at `path` ("UUID FSTYPE SOURCE", empty when
/// nothing is mounted there).
fn drive_check(c: &Value, key: &str, path: &Path, found: &str) -> Result<String> {
    let uuid = c["storage"][key]["uuid"].as_str().unwrap_or("");
    let fstype = c["storage"][key]["fstype"].as_str().unwrap_or("");
    if uuid.is_empty() || fstype.is_empty() {
        return Err(Error::new(
            "Your settings don't say which drive this is (its UUID or filesystem type is missing)",
        ));
    }
    let fields = found.split_whitespace().collect::<Vec<_>>();
    if fields.len() < 3 || fields[..2] != [uuid, fstype] {
        let other = fields.first().and_then(|seen| drive_with_uuid(c, seen));
        let said = identity_mismatch(
            key,
            path,
            (uuid, fstype),
            found,
            other.as_deref().filter(|other| *other != key),
        );
        let kind = match found.trim() {
            "" => ErrorKind::DriveMissing,
            _ => ErrorKind::Other,
        };
        return Err(Error::of(kind, &said));
    }
    // A Btrfs drive used with a subvolume must be mounted with that one: the same
    // filesystem mounted with another holds a different tree.
    let wanted = c["storage"][key]["subvolume"].as_str().unwrap_or("");
    let found_part = subvolume_of(fields[2]);
    if found_part != wanted.trim_end_matches('/') {
        return Err(Error::new(&other_part(path, fstype, found_part, wanted)));
    }
    Ok(uuid.to_string())
}
/// The drive of the settings `c` (its key: data_ssd, media_hdd, usb or a drive of its
/// own) whose filesystem has UUID `uuid`, if any.
fn drive_with_uuid(c: &Value, uuid: &str) -> Option<String> {
    let storage = c["storage"].as_object()?;
    storage
        .iter()
        .find(|(_, record)| record["uuid"].as_str() == Some(uuid))
        .map(|(key, _)| key.clone())
        .or_else(|| {
            (c["photos"]["external_backup_uuid"].as_str() == Some(uuid)).then(|| "usb".into())
        })
}
/// What to do about an exFAT backup drive mounted through FUSE.
fn fuse_advice(dest: &Path) -> String {
    filled(
        "Close it, and the backup opens it again with Linux's own driver, so that only the administrator can read it: sudo umount {folder}",
        &[("folder", &Technical(dest.display()))],
    )
}
/// What Btrfs shows (findmnt's source "/dev/sdb1[/@media//deleted]") for a subvolume
/// that was deleted while it stayed mounted.
const DELETED_SUBVOLUME: &str = "//deleted";
/// Why the right drive mounted at `path` is refused: another part of it than the settings
/// name (`wanted`; `found` is the part mounted, "" for the top level). On Btrfs a part is
/// a subvolume; on any other filesystem a folder of the drive (a bind mount, or a role
/// kept in a folder of one drive, which the settings name the same way). The words fit
/// each case: a bind-mounted folder of an ext4 drive is not "another Btrfs subvolume",
/// and a deleted subvolume has lost its data, which a restart does not bring back.
fn other_part(path: &Path, fstype: &str, found: &str, wanted: &str) -> String {
    const RESTART: &str =
        "Restart your server: it then opens the right one. If that doesn't help, run setup again: sudo bash install.sh";
    let top_or = |part: &str| {
        if part.is_empty() {
            "the top level".to_string()
        } else {
            part.to_string()
        }
    };
    let shown = path.display();
    if fstype != "btrfs" {
        return filled(
            "Drive check failed: {folder} shows another folder of the drive ({found}) than your settings name ({wanted}). {advice}",
            &[
                ("folder", &Technical(shown)),
                ("found", &Technical(top_or(found))),
                ("wanted", &Technical(top_or(wanted))),
                ("advice", &RESTART),
            ],
        );
    }
    if let Some(deleted) = found.strip_suffix(DELETED_SUBVOLUME) {
        return filled(
            "Drive check failed: the Btrfs subvolume at {folder} ({subvolume}) was deleted, together with the files in it, so NekoServer reads nothing from it and saves nothing to it. To bring your files back from a backup, run: sudo bash install.sh --recover. To set this drive up again, run: sudo bash install.sh",
            &[
                ("folder", &Technical(shown)),
                ("subvolume", &Technical(deleted)),
            ],
        );
    }
    filled(
        "Drive check failed: {folder} has another Btrfs subvolume open than your settings name ({wanted}). {advice}",
        &[
            ("folder", &Technical(shown)),
            ("wanted", &Technical(top_or(wanted))),
            ("advice", &RESTART),
        ],
    )
}
/// The keys of "locations" and "installed" ("photos", "immich", "backups"...) whose extra
/// drives this job uses, set at its start by a job that uses only those (`reads_only`):
/// another extra drive that is away or failing (films on d3, unplugged) then does not stop
/// it. Unset, as for every other job, each drive in use must be there.
static READS_ONLY: std::sync::OnceLock<&[&str]> = std::sync::OnceLock::new();
pub(crate) fn reads_only(needs: &'static [&'static str]) {
    let _ = READS_ONLY.set(needs);
}
pub fn guard(cfgpath: &Path, data: &Path, media: &Path) -> Result<()> {
    let c = common::json(cfgpath, 64000);
    if let Some(needs) = READS_ONLY.get() {
        return guard_using(&c, data, media, needs);
    }
    let mut ids = main_drives(&c, data, media)?;
    // Every other drive something is placed on (or that holds a folder the Media folders
    // page made) is the one setup chose, too: a job never reads or writes a folder of a
    // drive that is away (the empty folder left on the system disk) or of another drive
    // mounted in its place.
    for name in common::drives_watched(&c) {
        let folder = placed_folder(&c, &name)?;
        distinct(&mut ids, checked_drive(&c, &name, &folder)?)?;
    }
    installed_in_place(&c, data, &[])
}
/// Seconds after the start of the computer a drive mounted with nofail may still come up:
/// setup's x-systemd.device-timeout (90 s) and the start before it.
const LATE_DRIVE_SECONDS: f64 = 150.0;
/// Nothing is mounted at `folder` yet while the computer has run less than
/// LATE_DRIVE_SECONDS (`uptime`): a job the start catches up (a night missed while the PC
/// was off) waits for a USB disk still spinning up instead of refusing it as away.
fn may_come_up(folder: &Path, uptime: Option<f64>) -> bool {
    uptime.is_some_and(|up| up < LATE_DRIVE_SECONDS)
        && matches!(common::drive_at(folder, 10), Ok(None))
}
/// Waits for each placed drive this job reads that `may_come_up`. Only the scheduled
/// jobs wait (open_job, coordinate, the photo copy and the maintenance jobs' `mounts`),
/// before their first drive check: a dashboard button's check never does, so it answers
/// at once.
pub(crate) fn wait_for_late_drives(cfgpath: &Path) -> Result<()> {
    let c = common::json(cfgpath, 64000);
    for name in common::drives_watched(&c) {
        if READS_ONLY
            .get()
            .is_some_and(|needs| !reads(&c, needs, &name))
        {
            continue;
        }
        while may_come_up(&placed_folder(&c, &name)?, crate::collect::uptime()) {
            std::thread::sleep(Duration::from_secs(5));
        }
    }
    Ok(())
}
/// The guard for bringing the apps back (drive_return.rs): the SSD and the HDD as
/// `guard` checks them, and each other drive something is placed on either away (nothing
/// mounted at its folder: its apps stay stopped, the others start) or the one setup
/// chose. Another drive mounted in a placed drive's folder is still refused. Returns the
/// names of the placed drives that are away.
pub(crate) fn guard_present(cfgpath: &Path, data: &Path, media: &Path) -> Result<Vec<String>> {
    let c = common::json(cfgpath, 64000);
    let mut ids = main_drives(&c, data, media)?;
    let mut away = vec![];
    for name in common::drives_watched(&c) {
        let folder = placed_folder(&c, &name)?;
        if matches!(common::drive_at(&folder, 10), Ok(None)) {
            away.push(name);
            continue;
        }
        distinct(&mut ids, checked_drive(&c, &name, &folder)?)?;
    }
    installed_in_place(&c, data, &away)?;
    Ok(away)
}
/// `guard` for a job that reads only the extra drives named for `needs`: one of these
/// failing its check stops it. Another drive failing its check (away, shut down after
/// errors, another disk in its place) does not: it is left out, with a line saying why.
fn guard_using(c: &Value, data: &Path, media: &Path, needs: &[&str]) -> Result<()> {
    let mut ids = main_drives(c, data, media)?;
    let mut unused = vec![];
    for name in common::drives_watched(c) {
        match checked_drive(c, &name, &placed_folder(c, &name)?) {
            Ok(id) => distinct(&mut ids, id)?,
            Err(e) if !reads(c, needs, &name) => {
                println!(
                    "{}",
                    filled(
                        "This task doesn't use this drive, so it continues without it: {error}",
                        &[("error", &e)]
                    )
                );
                unused.push(name);
            }
            Err(e) => return Err(e),
        }
    }
    installed_in_place(c, data, &unused)
}
/// A job that uses what `needs` names ("backups" for the backups folder) uses drive
/// `name`: it must be there (`guard`).
fn reads(c: &Value, needs: &[&str], name: &str) -> bool {
    needs
        .iter()
        .any(|key| c["locations"][key] == name || c["installed"][key] == name)
}
/// The SSD and the HDD the settings name, mounted where they say: their identities.
fn main_drives(c: &Value, data: &Path, media: &Path) -> Result<Vec<String>> {
    main_drives_with(c, data, media, &checked_drive)
}
/// `main_drives` with the drive check given (tests give one that needs no mounted drive).
fn main_drives_with(
    c: &Value,
    data: &Path,
    media: &Path,
    checked_drive: &dyn Fn(&Value, &str, &Path) -> Result<String>,
) -> Result<Vec<String>> {
    if c["data_mount"].as_str() != data.to_str() || c["media_mount"].as_str() != media.to_str() {
        return Err(Error::new("The backup folders don't match your settings"));
    }
    let mut ids = vec![];
    for (key, path) in [("data_ssd", data), ("media_hdd", media)] {
        ids.push(checked_drive(c, key, path)?);
    }
    if ids[0] == ids[1] && !common::roles_share_one_filesystem(c) {
        return Err(Error::new(
            "The apps drive and the media drive must be two different drives",
        ));
    }
    Ok(ids)
}
fn placed_folder(c: &Value, name: &str) -> Result<PathBuf> {
    common::drive_folder(c, name)
        .ok_or_else(|| Error::new("Your settings name a drive that is not set up"))
}
/// `id` is a drive not among `ids` yet: added.
fn distinct(ids: &mut Vec<String>, id: String) -> Result<()> {
    if ids.contains(&id) {
        return Err(Error::new(
            "Two of the drives in your settings are the same drive. Each must be a separate drive",
        ));
    }
    ids.push(id);
    Ok(())
}
/// Every app installed on another drive has its settings folder there mounted
/// at its usual place. With the mount missing, that place is the empty, closed folder of
/// the app drive: no job may read it as the app's settings, or write into it. The apps of
/// the drives in `away` are left out (they stay stopped until their drive is back).
fn installed_in_place(c: &Value, data: &Path, away: &[String]) -> Result<()> {
    for (app, drive) in c["installed"].as_object().into_iter().flatten() {
        if drive.as_str().is_some_and(|d| away.iter().any(|a| a == d)) {
            continue;
        }
        let base = common::installed_base(c, app)?
            .ok_or_else(|| Error::new("Your settings name a drive that is not set up"))?;
        let place = data.join("appdata").join(app);
        if !common::same_folder(&place, &base.join("appdata").join(app)) {
            return Err(Error::new(&filled(
                "{app} is installed on another drive, but its settings folder ({folder}) is not connected to that drive. Nothing was changed. Restart your server, or run this command and try again: sudo mount {folder}",
                &[
                    ("app", &crate::apps::app_name(app)),
                    ("folder", &Technical(place.display())),
                ],
            )));
        }
    }
    Ok(())
}
/// Run inside the database container. Stopping `docker compose exec` when the dump
/// takes too long leaves pg_dump itself running there, so it gets its own time limit
/// inside, a little shorter than the 30 minutes waited for here (images without
/// `timeout` run it without one).
const DUMP_SCRIPT: &str = "if command -v timeout >/dev/null 2>&1; then exec timeout 1780 pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" --no-owner --no-acl; else exec pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" --no-owner --no-acl; fi";
pub fn database(compose: &Path, env: &Path, dest: &Path, apply: bool) -> Result<Option<PathBuf>> {
    database_of("immich", compose, env, dest, apply)
}
/// The last line a program wrote to `stream` (read on a thread of its own, so a full pipe
/// never holds the program up).
fn last_line_of(mut stream: impl Read + Send + 'static) -> thread::JoinHandle<String> {
    thread::spawn(move || {
        let mut text = Vec::new();
        let _ = stream.read_to_end(&mut text);
        let text = String::from_utf8_lossy(&text);
        let last = text.lines().map(str::trim).rfind(|l| !l.is_empty());
        last.unwrap_or("").to_string()
    })
}
/// How much of what Docker or pg_dump said goes into the failed copy's message.
const DUMP_WHY_ROOM: usize = 80;
/// Said when `app`'s database copy failed, with what Docker or pg_dump said (`why`), so
/// an Immich that is only stopped (Docker: service "database" is not running) is told
/// apart from a dump that really failed.
fn dump_failed(app: &str, why: &str) -> String {
    // Short enough that the advice after it survives the reports' 300-character cut.
    let why: String = why.chars().take(DUMP_WHY_ROOM).collect();
    let name = [&IMMICH_DUMPS, &NEXTCLOUD_DUMPS]
        .iter()
        .find(|kind| kind.app == app)
        .map_or(app, |kind| kind.label);
    let sentence = if why.is_empty() {
        "The {name} database copy failed or came out too small. It needs {name} running. If {name} is stopped, restart your server or run setup again (sudo bash install.sh). The next backup makes the copy"
    } else {
        "The {name} database copy failed or came out too small ({why}). It needs {name} running. If {name} is stopped, restart your server or run setup again (sudo bash install.sh). The next backup makes the copy"
    };
    filled(sentence, &[("name", &name), ("why", &why)])
}
/// A logical copy (pg_dump) of `app`'s database, from the `database` service of its
/// Compose project neko-<app>, as `<dest>/<app>-<UTC stamp>.sql`.
pub(crate) fn database_of(
    app: &str,
    compose: &Path,
    env: &Path,
    dest: &Path,
    apply: bool,
) -> Result<Option<PathBuf>> {
    common::file(compose)?;
    common::file(env)?;
    common::safe(dest)?;
    if !apply {
        println!("Dry run: a new dated database copy would be made.");
        return Ok(None);
    }
    common::directory(dest, 0o700)?;
    clear_stale_dumps(app, dest, common::now())?;
    let stamp = chrono::Utc::now().format("%Y%m%dT%H%M%SZ");
    let target = dest.join(format!("{app}-{stamp}.sql"));
    let temp = target.with_extension("sql.part");
    if target.exists() || temp.exists() {
        return Err(Error::new(
            "A file with the name of this backup already exists",
        ));
    }
    let result = (|| {
        let output = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
            .open(&temp)?;
        output.set_permissions(fs::Permissions::from_mode(0o600))?;
        let mut cmd = Command::new("docker");
        cmd.args([
            "compose",
            "-p",
            &format!("neko-{app}"),
            "-f",
            &compose.to_string_lossy(),
            "--env-file",
            &env.to_string_lossy(),
            "exec",
            "-T",
            "database",
            "sh",
            "-ec",
            DUMP_SCRIPT,
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::from(output.try_clone()?))
        .stderr(Stdio::piped());
        // SAFETY: the closure runs in the child between fork and exec and only calls setsid and
        // reads errno, both async-signal-safe; it takes no lock and allocates nothing.
        // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
        unsafe {
            cmd.pre_exec(|| {
                if libc::setsid() < 0 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }
        let mut child = cmd.spawn()?;
        let pid = child.id() as i32;
        let errors = child.stderr.take().map(last_line_of);
        let start = Instant::now();
        let status = loop {
            if let Some(status) = child.try_wait()? {
                break status;
            }
            if start.elapsed() > Duration::from_secs(1800) {
                // SAFETY: kill takes no pointers. -pid is the process group this child made with
                // setsid; a child's pid is above 1, so it is never 0 or -1 (which would reach other
                // processes).
                // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
                unsafe {
                    libc::kill(-pid, libc::SIGKILL);
                }
                let _ = child.wait();
                return Err(Error::new(
                    "The database copy took too long and was stopped",
                ));
            }
            thread::sleep(Duration::from_millis(20));
        };
        // SAFETY: kill takes no pointers. -pid is the process group this child made with setsid; a
        // child's pid is above 1, so it is never 0 or -1 (which would reach other processes).
        // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
        unsafe {
            libc::kill(-pid, libc::SIGKILL);
        }
        output.sync_all()?;
        if !status.success() || output.metadata()?.len() < 100 {
            let why = errors.and_then(|e| e.join().ok()).unwrap_or_default();
            return Err(Error::new(&dump_failed(app, &why)));
        }
        // A disk that fills up mid-dump can leave a cut-off file even when every
        // program reports success. pg_dump ends a finished dump with this line.
        if !dump_complete(&temp)? {
            return Err(Error::new(
                "The database copy is incomplete: its end is missing. The disk may be full",
            ));
        }
        common::publish(&temp, &target)?;
        Ok(Some(target.clone()))
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}
/// Remove `immich-<stamp>.sql.part` files a cut-off dump left (a power cut, or the job
/// stopped): each can be as big as the database. One written to in the last hour may be
/// a dump still running (they stop after 30 minutes), so it stays.
fn clear_stale_dumps(app: &str, dest: &Path, now: f64) -> Result<()> {
    for entry in fs::read_dir(common::safe(dest)?)? {
        let entry = entry?;
        let meta = fs::symlink_metadata(entry.path())?;
        let name = entry.file_name().to_string_lossy().to_string();
        if name
            .strip_suffix(".part")
            .is_some_and(|whole| is_dump(app, whole))
            && meta.is_file()
            && now - meta.mtime() as f64 > 3600.0
        {
            fs::remove_file(entry.path())?;
            println!(
                "{}",
                filled(
                    "Deleted {file}, left by a database copy that stopped half way.",
                    &[("file", &Technical(entry.file_name().to_string_lossy()))]
                )
            );
        }
    }
    Ok(())
}
/// Does a plain-format pg_dump file end with pg_dump's own completion line?
pub(crate) fn dump_complete(path: &Path) -> Result<bool> {
    use std::io::{Seek, SeekFrom};
    let mut file = common::file(path)?;
    let len = file.metadata()?.len();
    file.seek(SeekFrom::Start(len.saturating_sub(4096)))?;
    let mut tail = vec![];
    file.read_to_end(&mut tail)?;
    Ok(String::from_utf8_lossy(&tail).contains("-- PostgreSQL database dump complete"))
}
/// Keep the newest `keep` `immich-<UTC stamp>.sql` dumps in `folder` (0 keeps all).
/// The stamp sorts by time; other files are never touched.
/// `newest` (the copy just made) is never removed, even if a clock jump made its name
/// sort before older copies; copies dated in the future are kept aside (never removed,
/// not counted), so they cannot push out the real ones.
pub fn prune_dumps(folder: &Path, keep: u64, newest: Option<&str>) -> Result<Vec<String>> {
    prune_dumps_of("immich", folder, keep, newest)
}
fn prune_dumps_of(
    app: &str,
    folder: &Path,
    keep: u64,
    newest: Option<&str>,
) -> Result<Vec<String>> {
    if keep == 0 || !folder.is_dir() {
        return Ok(vec![]);
    }
    let now = common::now();
    let mut dumps = vec![];
    for entry in fs::read_dir(common::safe(folder)?)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        // A copy dated in the future (made while the clock was wrong) would sort as the
        // newest and push out the real ones: it is kept aside, never removed here.
        if is_dump(app, &name)
            && !dated_in_future(&name, now)
            && Some(name.as_str()) != newest
            && fs::symlink_metadata(entry.path())?.is_file()
        {
            dumps.push(name);
        }
    }
    // Those from before the apps drive was replaced are kept aside too (origin.rs).
    if let Some(held) = origin::job(app) {
        let found = dumps
            .into_iter()
            .map(|name| {
                let note = common::json(&dump_note(&folder.join(&name)), 64000);
                let made = dump_time(&name);
                (name, note, made)
            })
            .collect();
        dumps = held.sort_out(folder, found);
    }
    dumps.sort();
    let made = newest.filter(|n| folder.join(n).is_file());
    let removed = retired_dumps(dumps, made, keep as usize, |n| {
        dump_verified(&folder.join(n))
    });
    for name in &removed {
        fs::remove_file(common::safe(&folder.join(name))?)?;
        let note = dump_note(&folder.join(name));
        if note.is_file() {
            fs::remove_file(common::safe(&note)?)?;
        }
    }
    if !removed.is_empty() {
        println!(
            "{}",
            counted(
                removed.len(),
                &Forms::new(
                    "Deleted {count} old database copy from {folder}.",
                    "Deleted {count} old database copies from {folder}."
                ),
                &[("folder", &Technical(folder.display()))]
            )
        );
    }
    Ok(removed)
}
/// A database copy that matches the checksum in its note: one that can be trusted.
fn dump_verified(dump: &Path) -> bool {
    let note = common::json(&dump_note(dump), 64000);
    note["sha256"]
        .as_str()
        .is_some_and(|sum| common::digest(dump).is_ok_and(|d| d == sum))
}
/// Which of the older copies `dumps` (sorted, oldest first) go, so that `keep` remain
/// with `made`, the copy just made (always kept). Only copies that match their note's
/// checksum count: the newest `keep` of those stay, so a damaged or unchecked newer copy
/// never pushes out good history. A copy that can't be checked (damaged, or without
/// its note) stays only while it is newer than every good one (up to `keep` of them);
/// with no good copy at all, the newest stay, by date alone.
fn retired_dumps(
    dumps: Vec<String>,
    made: Option<&str>,
    keep: usize,
    verified: impl Fn(&str) -> bool,
) -> Vec<String> {
    let made_good = made.is_some_and(&verified);
    let (good, unchecked): (Vec<String>, Vec<String>) =
        dumps.into_iter().partition(|n| verified(n));
    let mut removed = vec![];
    let good_room = keep.saturating_sub(usize::from(made_good));
    let good_excess = good.len().saturating_sub(good_room);
    removed.extend(good.iter().take(good_excess).cloned());
    let newest_good = good
        .last()
        .map(String::as_str)
        .into_iter()
        .chain(made.filter(|_| made_good))
        .max();
    let room = match newest_good {
        // Newer than every good copy: kept (at most `keep`); older ones are replaced.
        Some(best) => {
            let newer: Vec<&String> = unchecked.iter().filter(|n| n.as_str() > best).collect();
            let kept: Vec<&String> = newer.iter().rev().take(keep).copied().collect();
            removed.extend(unchecked.iter().filter(|n| !kept.contains(n)).cloned());
            removed.sort();
            return removed;
        }
        None => keep.saturating_sub(usize::from(made.is_some())),
    };
    let excess = unchecked.len().saturating_sub(room);
    removed.extend(unchecked.into_iter().take(excess));
    removed.sort();
    removed
}
/// New Immich originals copied to the HDD archive, the copies checked as `check` says.
/// Ok(Some(why)) when the run's list of files could not be written (incomplete).
/// `library`: Immich's photos, where setup put them (common::photo_library). `drive`: the
/// UUID of the drive the archive is on, for a full check ("" when the settings name none).
fn archive_step(
    data: &Path,
    library: &Path,
    archive: &Path,
    min_age: u64,
    check: Check,
    drive: &str,
) -> Result<Option<String>> {
    common::stage("copying new photos and videos to the media drive");
    let (_, checks) = archive_checked(library, archive, true, min_age, check)?;
    archive_result(data, &checks, check, drive)
}
/// `archive_step` as the weekly runs do it: size and dates compared, no copy read again.
fn quick_archive_step(
    data: &Path,
    library: &Path,
    archive: &Path,
    min_age: u64,
) -> Result<Option<String>> {
    archive_step(data, library, archive, min_age, Check::Quick, "")
}
/// Save what the archive's checks found; damage fails the step (after it was saved).
/// Ok(Some(why)) when its list of files could not be written. `drive`: as for `archive_step`.
fn archive_result(
    data: &Path,
    checks: &Integrity,
    check: Check,
    drive: &str,
) -> Result<Option<String>> {
    save_integrity_on(data, ARCHIVE_SECTION, checks, check, drive)?;
    if let Some(problem) = checks.problem(ARCHIVE_COPY) {
        return Err(Error::new(&problem));
    }
    // Files left out make the run incomplete, as a list of files that could not be written does.
    let too_long = (!checks.too_long.is_empty()).then(|| too_long_said(&PHOTOS, &checks.too_long));
    Ok(joined(
        [checks.list_problem.clone(), too_long]
            .into_iter()
            .flatten(),
    ))
}
impl Integrity {
    /// Add what a later pass over the same tree found (each file listed once).
    fn merge(&mut self, later: Integrity) {
        self.newly_verified += later.newly_verified;
        self.repaired += later.repaired;
        // The later pass looked at every file again: its count is the one that stands.
        self.unverified = later.unverified;
        self.list_problem = later.list_problem.or(self.list_problem.take());
        self.too_long = later.too_long;
        for (mine, theirs) in [
            (&mut self.damaged, later.damaged),
            (&mut self.both_damaged, later.both_damaged),
            (&mut self.disagree, later.disagree),
            (&mut self.missing, later.missing),
        ] {
            for key in theirs {
                if !mine.contains(&key) {
                    mine.push(key);
                }
            }
        }
    }
}
/// An app a backup pauses for a moment: its Compose project, the services that
/// write its files (the database and Redis keep running: the dump needs the database),
/// the journal that names what was stopped, and the service that starts it again.
///
/// The nightly Immich backup stops Immich's writers, so its photo copy and its database
/// copy are of one point in time (a restore from them never lists a photo it has no file
/// for, nor leaves out one it has); the weekly USB copy of Nextcloud's files does the
/// same (see paused_cloud). The journal is written before anything is stopped, so a
/// power cut or a stopped job at any point still gets the app running again (the job's
/// ExecStopPost, the boot-time resume service, and the next run all finish it).
pub(crate) struct Paused {
    name: &'static str,
    project: &'static str,
    writers: &'static [&'static str],
    /// Its recovery record and resume service (shared.json "recovery").
    job: &'static str,
    format: &'static str,
    /// Said when it is paused: what the pause keeps at one point in time, and what waits.
    paused_said: &'static str,
}
impl Paused {
    pub(crate) fn journal(&self) -> &'static str {
        common::journal(self.job)
    }
    fn resume(&self) -> &'static str {
        common::SHARED["recovery"][self.job]["service"]
            .as_str()
            .unwrap_or("")
    }
}
pub(crate) const IMMICH: Paused = Paused {
    name: "Immich",
    project: "label=com.docker.compose.project=neko-immich",
    writers: &[
        "immich-server",
        "immich-microservices",
        "immich-machine-learning",
    ],
    job: "immich",
    format: "neko-immich-resume-v1",
    paused_said:
        "Immich is paused for its backup ({containers}), so that its photos and its database are copied as they are at the same moment. Uploads wait until Immich runs again.",
};
/// Nextcloud's web app (where files are uploaded, renamed and deleted) and its cron job.
pub(crate) const NEXTCLOUD: Paused = Paused {
    name: "Nextcloud",
    project: "label=com.docker.compose.project=neko-nextcloud",
    writers: &["nextcloud", "cron"],
    job: "nextcloud",
    format: "neko-nextcloud-resume-v1",
    paused_said:
        "Nextcloud is paused for its backup ({containers}), so that its files and its database are copied as they are at the same moment. It is offline until the copy is made.",
};
/// What the pause needs from Docker (the tests give a stand-in).
pub(crate) trait Containers {
    /// The running containers of the app's writers: (service, full container ID).
    fn running_writers(&self) -> Result<Vec<(String, String)>>;
    fn stop(&self, id: &str) -> Result<()>;
    /// Start the container `id`, or, when the app was set up again since (a new
    /// container), the one container of `service` there now. One already started again
    /// since the pause (`stopped_at`) is left running.
    fn start(&self, service: &str, id: &str, stopped_at: SystemTime) -> Result<()>;
    /// Whether the app, started again, answers on its page.
    fn answers(&self) -> bool {
        true
    }
}
/// The app's containers in Docker.
pub(crate) struct AppDocker(pub(crate) &'static Paused);
pub(crate) const IMMICH_DOCKER: AppDocker = AppDocker(&IMMICH);
fn immich_docker(args: &[&str]) -> Result<String> {
    let mut all = vec!["docker", "--host", "unix:///var/run/docker.sock"];
    all.extend_from_slice(args);
    let (code, output) = common::command(&all, 120)?;
    if code != 0 {
        return Err(Error::new(&format!(
            "docker {} failed",
            args.first().unwrap_or(&"")
        )));
    }
    Ok(output)
}
fn container_id(id: &str) -> bool {
    id.len() == 64 && id.bytes().all(|c| c.is_ascii_hexdigit())
}
impl Containers for AppDocker {
    fn answers(&self) -> bool {
        common::app_port(self.0.job)
            .and_then(crate::media::answers)
            .is_some()
    }
    fn running_writers(&self) -> Result<Vec<(String, String)>> {
        let listed = immich_docker(&[
            "ps",
            "--no-trunc",
            "--filter",
            self.0.project,
            "--format",
            "{{.ID}} {{.Label \"com.docker.compose.service\"}}",
        ])?;
        Ok(listed
            .lines()
            .filter_map(|l| l.trim().split_once(' '))
            .filter(|(id, service)| container_id(id) && self.0.writers.contains(service))
            .map(|(id, service)| (service.to_string(), id.to_string()))
            .collect())
    }
    fn stop(&self, id: &str) -> Result<()> {
        immich_docker(&["stop", "--time", "60", id]).map(|_| ())
    }
    fn start(&self, service: &str, id: &str, stopped_at: SystemTime) -> Result<()> {
        let app = self.0;
        if !app.writers.contains(&service) || !container_id(id) {
            return Err(Error::new(&filled(
                "NekoServer's record of {app}'s pause names a container that is not part of {app}",
                &[("app", &app.name)],
            )));
        }
        let label = format!("label=com.docker.compose.service={service}");
        let listed = immich_docker(&[
            "ps",
            "-aq",
            "--no-trunc",
            "--filter",
            app.project,
            "--filter",
            &label,
        ])?;
        let found: Vec<&str> = listed.split_whitespace().collect();
        let which = match found.as_slice() {
            _ if found.contains(&id) => id,
            [only] => only,
            _ => {
                return Err(Error::new(&filled(
                    "{service}: its container from before the backup is gone, and {count} others are there now. Start {app} again by running setup (sudo bash install.sh), then delete {file}",
                    &[
                        ("service", &Technical(service)),
                        ("count", &found.len()),
                        ("app", &app.name),
                        ("file", &Technical(app.journal())),
                    ],
                )))
            }
        };
        // A stop Docker is still finishing (the job cut off while stopping) ends first,
        // then the app starts. One already started again since the pause is left running.
        let state = crate::app_snapshot::inspect(which)?;
        if !crate::app_snapshot::running_since(&state, stopped_at) {
            immich_docker(&["stop", "--time", "60", which])?;
            immich_docker(&["start", which])?;
        }
        let running = immich_docker(&["inspect", "--format", "{{.State.Running}}", which])?;
        if running.trim() != "true" {
            return Err(Error::new(&format!("{service} did not start again")));
        }
        Ok(())
    }
}
fn pause_immich(ctl: &dyn Containers, journal: &Path) -> Result<Vec<(String, String)>> {
    pause_app(&IMMICH, ctl, journal)
}
pub(crate) fn resume_immich(ctl: &dyn Containers, journal: &Path) -> Result<()> {
    resume_app(&IMMICH, ctl, journal)
}
/// Stop the app's running writers, each written down in `journal` first. Returns the
/// containers stopped (none when the app was not running: it is not started later either).
pub(crate) fn pause_app(
    app: &Paused,
    ctl: &dyn Containers,
    journal: &Path,
) -> Result<Vec<(String, String)>> {
    let writers = ctl.running_writers()?;
    if writers.is_empty() {
        return Ok(writers);
    }
    let rows: Vec<Value> = writers
        .iter()
        .map(|(service, id)| json!({"service": service, "id": id}))
        .collect();
    if let Some(parent) = journal.parent() {
        common::directory(parent, 0o700)?;
    }
    common::atomic_json(
        journal,
        &json!({"format": app.format, "stopped_at": common::now(), "containers": rows}),
    )?;
    for (_, id) in &writers {
        ctl.stop(id)?;
    }
    // Copied only once Docker says none of them runs any more (the caller starts them
    // again from the journal either way).
    let still = ctl.running_writers()?;
    if !still.is_empty() {
        let names: Vec<&str> = still.iter().map(|(s, _)| s.as_str()).collect();
        return Err(Error::new(&filled(
            "{app} did not stop for its backup. These containers are still running: {containers}",
            &[
                ("app", &app.name),
                ("containers", &Technical(listed(names.iter(), How::And))),
            ],
        )));
    }
    Ok(writers)
}
/// The most containers one paused app's record names: more than Immich or Nextcloud has.
const MOST_PAUSED: usize = 8;
/// Start what `journal` names again, then remove it. Nothing to do without one. A
/// container that would not start keeps the journal (the next try starts it).
pub(crate) fn resume_app(app: &Paused, ctl: &dyn Containers, journal: &Path) -> Result<()> {
    if !journal.exists() {
        return Ok(());
    }
    let saved: Value = serde_json::from_slice(&common::bytes(journal, 64000)?).map_err(|_| {
        Error::new(&filled(
            "NekoServer couldn't read its record of {app}'s pause",
            &[("app", &app.name)],
        ))
    })?;
    let rows = saved["containers"]
        .as_array()
        .filter(|r| saved["format"] == app.format && r.len() <= MOST_PAUSED)
        .ok_or_else(|| {
            Error::new(&filled(
                "NekoServer's record of {app}'s pause is damaged",
                &[("app", &app.name)],
            ))
        })?;
    // Written once, just before the pause stopped the app.
    let stopped_at = fs::metadata(journal)?.modified()?;
    let problems: Vec<String> = rows
        .iter()
        .filter_map(|row| {
            let (service, id) = (
                row["service"].as_str().unwrap_or(""),
                row["id"].as_str().unwrap_or(""),
            );
            ctl.start(service, id, stopped_at).err().map(|e| {
                filled(
                    "{service}: {error}",
                    &[("service", &Technical(service)), ("error", &e)],
                )
            })
        })
        .collect();
    if !problems.is_empty() {
        return Err(Error::new(&filled(
            "{app} couldn't be started again after its backup. {problems}. To try again, run: sudo systemctl start {service}",
            &[
                ("app", &app.name),
                ("problems", &sentences(&problems)),
                ("service", &Technical(app.resume())),
            ],
        )));
    }
    // Before the wait below: the app runs, and nothing is left to do for the next try.
    finish_journal(journal)?;
    if let Some(at) = saved["stopped_at"].as_f64() {
        let paused = common::now() - at;
        let answered = answers_within(ctl, READY_LIMIT, &|| thread::sleep(READY_EVERY));
        println!(
            "{}",
            runs_again(app, paused, answered.then(|| common::now() - at))
        );
    }
    Ok(())
}
/// How long an app started again may take to answer before the log goes on without it, and how
/// often it is asked.
const READY_LIMIT: Duration = Duration::from_secs(120);
const READY_EVERY: Duration = Duration::from_secs(1);
/// Whether the app answers within `limit`. `pause`: the wait between two looks.
fn answers_within(ctl: &dyn Containers, limit: Duration, pause: &dyn Fn()) -> bool {
    let started = Instant::now();
    loop {
        if ctl.answers() {
            return true;
        }
        if started.elapsed() >= limit {
            return false;
        }
        pause();
    }
}
/// What the log says of the pause: how long the app was stopped (`paused`, seconds), and how long
/// it was away for the people who use it (`away`; None when it does not answer yet).
fn runs_again(app: &Paused, paused: f64, away: Option<f64>) -> String {
    let said = |seconds: f64| counted(seconds.max(0.0).round() as u64, &common::SECONDS, &[]);
    let named: &crate::words::Named = &[
        ("app", &app.name),
        ("paused", &said(paused)),
        ("away", &said(away.unwrap_or(0.0))),
    ];
    filled(
        if away.is_some() {
            "{app} runs again. It was paused for {paused} for its backup, and ready to use again after {away} in all."
        } else {
            "{app} runs again. It was paused for {paused} for its backup. It is still starting."
        },
        named,
    )
}
/// What the pause says it stopped.
pub(crate) fn say_paused(app: &Paused, stopped: &[(String, String)]) {
    if stopped.is_empty() {
        println!(
            "{}",
            filled(
                "{app} was not running, so it was not paused, and it is not started now.",
                &[("app", &app.name)]
            )
        );
        return;
    }
    let names: Vec<&str> = stopped.iter().map(|(s, _)| s.as_str()).collect();
    println!(
        "{}",
        filled(
            app.paused_said,
            &[("containers", &Technical(listed(&names, How::And)))]
        )
    );
}
/// The nightly Immich backup: photos copied to the HDD, then Immich paused for the last
/// photos and the database copy, then started again: always, also when stopping it, the
/// copy or the dump failed. The first pass, with Immich still running, copies nearly
/// everything new (files still changing wait), so the pause only copies what came in
/// meanwhile. While Immich is stopped nothing can be half-written, so the second pass
/// copies every original, also those changed in the last minutes: the database copy that
/// follows names no photo the archive lacks. Damage found in the archive is reported,
/// but never keeps the database copy from being made. Returns the archive's result (with
/// any problem starting Immich again) and the dump's.
fn paused_backup(
    ctl: &dyn Containers,
    journal: &Path,
    data: &Path,
    library: &Path,
    archive: &Path,
    min_age: u64,
    dump: impl FnOnce() -> Result<Option<PathBuf>>,
) -> (Result<Option<String>>, Result<Option<PathBuf>>) {
    let library = library.to_path_buf();
    common::stage("copying new photos and videos to the media drive");
    let first = archive_with(&library, archive, true, Some(min_age), Check::Quick, false);
    if let Err(e) = &first {
        println!("{}", filled(
            "Photo backup: the first pass stopped ({error}). The pass with Immich paused tries again.",
            &[("error", &e)],
        ));
    }
    let (second, dumped) = match pause_immich(ctl, journal) {
        Ok(stopped) => {
            say_paused(&IMMICH, &stopped);
            common::stage("copying the last photos and videos with Immich paused");
            let second = archive_with(&library, archive, true, QUIESCED, Check::Quick, true);
            common::stage("making the Immich database copy");
            (second, dump())
        }
        Err(e) => {
            let said = filled(
                "Immich couldn't be paused for its backup: {error}",
                &[("error", &e)],
            );
            (Err(Error::new(&said)), Err(Error::new(&said)))
        }
    };
    let resumed = resume_immich(ctl, journal);
    let archived = second.and_then(|(_, mut checks)| {
        if let Ok((_, earlier)) = first {
            let mut all = earlier;
            all.merge(checks);
            checks = all;
        }
        archive_result(data, &checks, Check::Quick, "")
    });
    (common::first_error(archived, resumed), dumped)
}
/// The monthly run's first step for the HDD photo archive: every copy compared with its
/// checksum, before anything is backed up or updated. Damage stops the monthly run.
/// The caller holds the recovery lock already.
pub fn monthly_archive_check(
    cfg: &Path,
    data: &Path,
    media: &Path,
    archive_dir: &str,
    min_age: u64,
) -> Result<Option<String>> {
    guard(cfg, data, media)?;
    let _lock = common::lock_wait(
        Path::new("/run/nekoserver-photo-preservation.lock"),
        std::time::Duration::from_secs(3600),
    )?;
    guard(cfg, data, media)?;
    let _drives = (common::expect_drive(media)?, common::expect_drive(data)?);
    // Said in the month's result, which goes on without this check.
    if let Some(wait) = waiting_apps::photos_wait(data) {
        return Ok(Some(wait));
    }
    let settings = common::json(cfg, 64000);
    let library = common::photo_library(&settings)?;
    let listed = archive_step(
        data,
        &library,
        &media.join(common::relative(archive_dir)?),
        min_age,
        Check::Full,
        backup_here::archive_drive(&settings).unwrap_or(""),
    )?;
    println!("Photo backup: every copy on the media drive was compared with its checksum.");
    Ok(listed)
}
/// After the Immich pause, which also ran ExecStopPost: start what a cut-off run
/// left stopped. Nothing to do (no lock waited for) without a journal.
/// Only the SSD is checked (Immich needs nothing else): this also runs when the HDD
/// dropped out mid-run, and drive-return runs it again once the HDD is back.
pub fn immich_resume(a: &Args) -> Result<()> {
    resume_paused(&IMMICH, a)
}
/// The same for Nextcloud after the weekly USB copy's pause (paused_cloud). Nextcloud's
/// apps live on the SSD too (its files on the HDD wait for the HDD's own checks).
pub fn cloud_resume(a: &Args) -> Result<()> {
    resume_paused(&NEXTCLOUD, a)
}
/// Starts `app` again as its journal says, with the real Docker.
fn resume_in_docker(app: &'static Paused) -> Result<()> {
    resume_app(app, &AppDocker(app), Path::new(app.journal()))
}
/// Nextcloud started again from its journal, by a caller that already holds the jobs'
/// lock (the nightly app backup's resume). Nothing to do without a journal.
pub(crate) fn resume_cloud_held(cfg: &Value) -> Result<()> {
    if !Path::new(NEXTCLOUD.journal()).exists() {
        return Ok(());
    }
    live_files_drive_present(&NEXTCLOUD, cfg)?;
    resume_in_docker(&NEXTCLOUD)
}
fn resume_paused(app: &'static Paused, a: &Args) -> Result<()> {
    if !Path::new(app.journal()).exists() {
        return Ok(());
    }
    common::require_root()?;
    let cfgpath = a.path("config")?;
    let cfg = common::json(&cfgpath, 64000);
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let _recovery = coordinate_data(&cfgpath, &data)?;
    live_files_drive_present(app, &cfg)?;
    resume_in_docker(app)
}
/// The app's live files (Immich's photos, Nextcloud's files) may be on the media drive.
/// Started with that drive gone, or another one mounted there, the app would run against
/// an empty folder on the system disk and its record would be cleared: it waits instead,
/// record kept, until drive-return runs this again with the drive back. Files on the SSD
/// need nothing beyond the SSD check.
fn live_files_drive_present(app: &Paused, cfg: &Value) -> Result<()> {
    let what = if app.job == "immich" {
        "photos"
    } else {
        "cloud"
    };
    let root = common::files_root(cfg, what)?;
    let media = common::mount_path(cfg["media_mount"].as_str().unwrap_or(""))?;
    if root != media {
        return Ok(());
    }
    checked_drive(cfg, "media_hdd", &media)
        .map(drop)
        .map_err(|e| {
            let sentence = if app.job == "immich" {
                "{app} stays stopped for now, because its photos are on the media drive. {error}"
            } else {
                "{app} stays stopped for now, because its files are on the media drive. {error}"
            };
            Error::new(&filled(sentence, &[("app", &app.name), ("error", &e)]))
        })
}
/// The nightly database copy, made while Immich is paused: kept on the SSD and the HDD,
/// the newest `keep` in each.
fn keep_dump(data: &Path, media: &Path, created: &Path, keep: u64) -> Result<()> {
    let target = media.join("backups/immich-database").join(
        created
            .file_name()
            .ok_or_else(|| Error::new("NekoServer couldn't tell the name of the database copy"))?,
    );
    describe_dump(created, &data.join("compose/immich/.env"))?;
    // Without the pruning, the dumps would pile up forever on both drives. The SSD is
    // pruned first, so a full or missing HDD never leaves its copies to fill the SSD.
    let newest = created.file_name().and_then(std::ffi::OsStr::to_str);
    prune_dumps(&data.join("backups/immich-database"), keep, newest)?;
    common::stage("copying the Immich database copy to the media drive");
    verified_copy(created, &target, true, 0o600)?;
    verified_copy(&dump_note(created), &dump_note(&target), true, 0o600)?;
    prune_dumps(&media.join("backups/immich-database"), keep, newest)?;
    Ok(())
}
/// Both steps' problems: the archive's (damage, say) and the database copy's.
fn both_steps(archived: Result<Option<String>>, saved: Result<()>) -> Result<Option<String>> {
    match (archived, saved) {
        (Err(a), Err(d)) => Err(Error::new(&filled(
            "{photos}. The database copy failed too: {database}",
            &[("photos", &a), ("database", &d)],
        ))),
        (Err(e), Ok(())) | (Ok(_), Err(e)) => Err(e),
        (Ok(listed), Ok(())) => Ok(listed),
    }
}
/// A run whose list of files could not be written is done in part, said as such.
fn listed_outcome(listed: Option<String>) -> Outcome {
    Outcome {
        partial: listed.map(|why| json!([why])),
    }
}
pub fn preservation(a: &Args) -> Result<()> {
    common::require_root()?;
    // Immich's photos and its database (and the backups drive they are copied to): another
    // Extra drive away or failing stops neither copy.
    reads_only(&["photos", "immich", "backups"]);
    let data = common::mount_path(a.get("data")?)?;
    let media = common::mount_path(a.get("media")?)?;
    let cfg = a.path("config")?;
    wait_for_late_drives(&cfg)?;
    guard_data(&cfg, &data)?;
    // The recovery lock first: the monthly run holds it while it checks the archive
    // (and then waits for this lock), so taking them the other way round could deadlock.
    let name = if a.flag("db-backup") {
        "database"
    } else {
        "archive"
    };
    let _recovery = recorded(a, name, coordinate_data(&cfg, &data))?;
    let _lock = common::lock(Path::new("/run/nekoserver-photo-preservation.lock"))?;
    // Immich left stopped by a run that was cut off is started again first; it
    // needs only the SSD, so a HDD still missing fails the run after that, not before.
    // One that does not start is the report's reason.
    let resumed = resume_immich(&IMMICH_DOCKER, Path::new(IMMICH.journal()));
    recorded(a, name, resumed)?;
    execute_with(Some(&data), name, &cfg, || {
        guard(&cfg, &data, &media)?;
        // A drive that drops out mid-run stops the run (see common::expect_drive).
        let _drives = (common::expect_drive(&media)?, common::expect_drive(&data)?);
        // Immich does not run meanwhile either, so there is no database to copy.
        if let Some(wait) = waiting_apps::photos_wait(&data) {
            return Ok(listed_outcome(Some(wait)));
        }
        let archive_dir = common::relative(&a.value("archive-dir", "photos/archive"))?;
        let archive = media.join(archive_dir);
        let min_age = a.number("min-age", 600)?;
        let keep = a.number("db-keep", 7)?;
        // Where setup put Immich's photos (the SSD or the media drive, "locations").
        let library = common::photo_library(&common::json(&cfg, 64000))?;
        // Every copy is compared by checksum only in the monthly run (monthly_archive_check).
        if !a.flag("db-backup") {
            return quick_archive_step(&data, &library, &archive, min_age).map(listed_outcome);
        }
        // An update cut off while it installed (or rolled back) may have left
        // Immich's database half-migrated: not saved as the newest copy, and Immich
        // not paused (its way back starts it). The photos are copied anyway: they
        // are never rolled back.
        if let Err(e) = no_unfinished_update() {
            quick_archive_step(&data, &library, &archive, min_age)?;
            return Err(e);
        }
        let (archived, dumped) = paused_backup(
            &IMMICH_DOCKER,
            Path::new(IMMICH.journal()),
            &data,
            &library,
            &archive,
            min_age,
            || {
                guard(&cfg, &data, &media)?;
                database(
                    &data.join("compose/immich/compose.yaml"),
                    &data.join("compose/immich/.env"),
                    &data.join("backups/immich-database"),
                    true,
                )
            },
        );
        let saved = dumped.and_then(|created| {
            let created = created.ok_or_else(|| Error::new("The database copy is missing"))?;
            guard(&cfg, &data, &media)?;
            origin::working_for_apps(&data)?;
            keep_dump(&data, &media, &created, keep)
        });
        both_steps(archived, saved).map(listed_outcome)
    })
}
/// The problems said one after the other, or None when there are none.
fn joined(problems: impl Iterator<Item = String>) -> Option<String> {
    let all: Vec<String> = problems.collect();
    (!all.is_empty()).then(|| sentences(all))
}
/// The keys of an incomplete weekly USB copy's report that say a problem in words: a
/// database copy, a source that could not be copied, the password list. The dashboard
/// shows each one (collect::partial_reason) rather than only "Incomplete; see the job's
/// report".
pub(crate) const INCOMPLETE_PARTS: [&str; 4] = ["database", "source", "passwords", "app_settings"];
/// The files part of an incomplete report when no file was left out.
fn none_left_out() -> Value {
    json!({"in_use":0,"unsupported_names":0,"files":[]})
}
/// What the weekly copy left out (`files`: the Nextcloud files', as CloudCopy::missing
/// says them) with the photos the exFAT drive could not store added, counted as names
/// the USB drive cannot store (the dashboard says how many; the report lists up to 50).
fn with_unstorable_photos(files: Option<Value>, unstorable: &[String]) -> Option<Value> {
    if unstorable.is_empty() {
        return files;
    }
    let cloud = files.is_some();
    let mut out = files.unwrap_or_else(none_left_out);
    let count = out["unsupported_names"].as_u64().unwrap_or(0) + unstorable.len() as u64;
    out["unsupported_names"] = json!(count);
    if let Some(list) = out["files"].as_array_mut() {
        let room = 50usize.saturating_sub(list.len());
        list.extend(unstorable.iter().take(room).map(|key| json!(key)));
    }
    out["reason"] = json!(if cloud {
        "Some photos and Nextcloud files were not copied to the USB backup drive this week"
    } else {
        "Some photos were not copied to the USB backup drive this week"
    });
    Some(out)
}
/// One "incomplete" report for the weekly USB copy: Nextcloud files left out and/or a
/// database copy, source list or password list problem.
pub(crate) fn incomplete(
    files: Option<Value>,
    database: Option<String>,
    source: Option<String>,
    passwords: Option<String>,
    app_settings: Option<String>,
) -> Option<Value> {
    if files.is_none()
        && database.is_none()
        && source.is_none()
        && passwords.is_none()
        && app_settings.is_none()
    {
        return None;
    }
    let mut out = files.unwrap_or_else(none_left_out);
    for (key, problem) in
        INCOMPLETE_PARTS
            .into_iter()
            .zip([database, source, passwords, app_settings])
    {
        if let Some(problem) = problem {
            out[key] = json!(problem);
            out["reason"] = json!("The weekly USB copy is incomplete");
        }
    }
    Some(out)
}
/// The Nextcloud files folder is made when Nextcloud is installed, so a configured one
/// that is missing means a problem (a drive or folder gone), never "nothing to copy".
const CLOUD_MISSING: &str = "The Nextcloud files folder is missing, so Nextcloud was not copied";
/// Nextcloud's server-side encryption keeps each file encrypted in the files folder and
/// its keys in `files_encryption` folders (the server's at the top, each user's in their
/// own folder). The weekly copy takes only the files, so it couldn't be decrypted after
/// losing the server: the backup is reported as incomplete, never as a good one. Under
/// 300 characters, so the dashboard shows the advice whole.
pub(crate) const CLOUD_ENCRYPTED: &str = "Nextcloud's server-side encryption is on, so this backup copies encrypted files without the keys to read them, and can't restore them. Turn encryption off and decrypt the files (in Nextcloud: Administration → Security), or make your own backup of the whole Nextcloud data folder";
/// Whether Nextcloud's server-side encryption is (or was) in use in this files folder.
fn cloud_encrypted(cloud: &Path) -> bool {
    let keys =
        |dir: &Path| fs::symlink_metadata(dir.join("files_encryption")).is_ok_and(|m| m.is_dir());
    keys(cloud)
        || list(cloud).is_ok_and(|users| {
            users
                .iter()
                .any(|u| fs::symlink_metadata(u).is_ok_and(|m| m.is_dir()) && keys(u))
        })
}
/// The weekly copy's last pass over Nextcloud's files: Nextcloud paused (its web app and
/// its cron job; the database keeps running), its database copy made, the files that
/// changed since the first pass copied, then Nextcloud started again: always, also when
/// the dump or the copy failed. So the database copy names no file the USB copy lacks:
/// with Nextcloud running, a file renamed or deleted between the dump and the copy would
/// leave a database naming a file that backup does not have, and the checksums could
/// not tell. The first pass, with Nextcloud running, copies nearly everything, so the
/// pause is short. `lock`: the backups' shared lock (pause_lock), held for the pause.
/// Returns the second pass (None when Nextcloud was not paused: the first pass stands)
/// and why this week has no database copy, if so; that makes the week's backup
/// "incomplete".
fn paused_cloud(
    ctl: &dyn Containers,
    journal: &Path,
    lock: impl FnOnce() -> Result<fs::File>,
    dump: impl FnOnce() -> Result<()>,
    second: impl FnOnce() -> Result<CloudCopy>,
) -> (Result<Option<CloudCopy>>, Option<String>) {
    let said = |problem: String| {
        println!("Nextcloud: {problem}");
        Some(problem)
    };
    let _held = match lock() {
        Ok(held) => held,
        Err(e) => {
            return (
                Ok(None),
                said(filled(
                    "No Nextcloud database copy was made this week: {error}",
                    &[("error", &e)],
                )),
            )
        }
    };
    // An earlier pause's note that still cannot be settled: its containers are not
    // paused over it (that would lose what it names), and the week says why.
    if let Err(e) = resume_app(&NEXTCLOUD, ctl, journal) {
        return (
            Ok(None),
            said(filled(
                "Nextcloud did not start again after an earlier pause, so no database copy was made this week: {error}",
                &[("error", &e)],
            )),
        );
    }
    let stopped = match pause_app(&NEXTCLOUD, ctl, journal) {
        Ok(stopped) => stopped,
        Err(e) => {
            let resumed = resume_app(&NEXTCLOUD, ctl, journal);
            return (
                resumed.map(|()| None),
                said(filled(
                    "Nextcloud couldn't be paused for its backup, so no database copy was made: {error}",
                    &[("error", &e)],
                )),
            );
        }
    };
    say_paused(&NEXTCLOUD, &stopped);
    let problem = dump().err().and_then(|e| {
        said(filled(
            "The Nextcloud database copy couldn't be made: {error}",
            &[("error", &e)],
        ))
    });
    common::stage("copying the last Nextcloud files with Nextcloud paused");
    let copied = second();
    let resumed = resume_app(&NEXTCLOUD, ctl, journal);
    (common::first_error(copied, resumed).map(Some), problem)
}
/// The backups' shared lock for the Nextcloud pause, taken while the USB drive's lock is
/// held. The monthly run takes the two the other way round (the shared lock, then the
/// USB drive's), so this never waits for it: a monthly run under way (it makes its own
/// copy of Nextcloud) ends the wait at once, any other job (a nightly backup, setup)
/// after 30 minutes. Either way the week's copy goes on without a database copy.
fn pause_lock(cfg: &Path, data: &Path, media: &Path) -> Result<fs::File> {
    let start = std::time::Instant::now();
    loop {
        guard(cfg, data, media)?;
        if let Ok(held) = common::lock(&data.join("installer/recovery.lock")) {
            guard(cfg, data, media)?;
            return Ok(held);
        }
        monthly_admission(&unit_state, Path::new(*crate::maintenance::JOURNAL))?;
        if start.elapsed() >= std::time::Duration::from_secs(30 * 60) {
            return Err(Error::new(
                "Another NekoServer task, such as a nightly backup or setup, kept the backups busy for 30 minutes",
            ));
        }
        std::thread::sleep(std::time::Duration::from_secs(5));
    }
}
/// The weekly USB copy. It never starts during the monthly snapshot and update, which
/// read the same HDD (the monthly run makes its own copy of the drive): it waits for
/// the shared lock, checks no monthly run is under way, and lets the lock go again.
/// Holding the lock for the whole copy (hours, for a first or big one) would make the
/// nightly backups wait and fail, and setup report itself busy. A monthly run that starts
/// during the copy waits for the USB drive's own lock before it copies to the drive.
/// A failure here is recorded in the job's report like any other; giving way to the
/// monthly run is not one (the drive gets that night's copy from the monthly run), and
/// leaves the report as it was.
pub fn weekly(a: &Args) -> Result<()> {
    // Of the Extra drives, the copy reads only Nextcloud's and the one the backups are on
    // (the photo archive, the password list and the app settings are in the backups).
    reads_only(&["cloud", "nextcloud", "backups"]);
    let cfg = a.path("config")?;
    let data = common::mount_path(a.get("data")?)?;
    let media = common::mount_path(a.get("media-root")?)?;
    // Nextcloud left paused by a weekly copy that was cut off is started again first.
    // One that does not start stops only its paused pass (paused_cloud says why), not
    // the copy of the photos, the password list and the app settings.
    let resumed = no_monthly_run(&cfg, &data, &media, || {
        if let Err(e) = resume_in_docker(&NEXTCLOUD) {
            println!("Nextcloud: {e}");
        }
        Ok(())
    });
    match resumed {
        Ok(()) => usb_copy(a, Check::Quick, true),
        // Setup or the monthly run was working: no failure recorded, the copy runs next
        // week (the monthly run makes its own copy of the drive).
        Err(e) if gave_way(&e) => Err(e),
        Err(e) => execute(Some(&data), "external", &cfg, move || Err(e)),
    }
}
/// A one-shot service at work is "activating" (never "active": that is only after it
/// stays up); stopping, its clean-up steps still run.
fn service_busy(state: &str) -> bool {
    ["active", "activating", "deactivating", "reloading"].contains(&state.trim())
}
/// Wait for the shared lock, then check (holding it) that no monthly run is under way:
/// none cut off half-way and its service not running, and do `then` (start Nextcloud
/// again after a cut-off pause). The lock is let go on return.
fn no_monthly_run<F: FnOnce() -> Result<()>>(
    cfg: &Path,
    data: &Path,
    media: &Path,
    then: F,
) -> Result<()> {
    let _recovery = coordinate(cfg, data, media)?;
    monthly_admission(&unit_state, Path::new(*crate::maintenance::JOURNAL))?;
    then()
}
fn unit_state(unit: &str) -> String {
    common::probe(
        &[
            "systemctl",
            "show",
            "--property=ActiveState",
            "--value",
            unit,
        ],
        15,
    )
    .1
}
/// The weekly copy may go ahead: no monthly update cut off half-way (`journal`) and
/// neither of its services at work (`state` gives a unit's systemd state).
fn monthly_admission(state: &dyn Fn(&str) -> String, journal: &Path) -> Result<()> {
    no_unfinished_update_at(journal)?;
    if monthly_run_at_work(state) {
        return Err(Error::of(ErrorKind::GaveWayToMonthly, MONTHLY_YIELD));
    }
    Ok(())
}
/// The monthly run, or the service that finishes one, is at work (`state` gives a
/// unit's systemd state).
fn monthly_run_at_work(state: &dyn Fn(&str) -> String) -> bool {
    [
        "nekoserver-maintenance.service",
        "nekoserver-maintenance-resume.service",
    ]
    .iter()
    .any(|unit| service_busy(&state(unit)))
}
/// The weekly copy and the monthly run never overlap. The weekly copy checks, holding
/// the USB drive's lock, that no monthly run has started (also one that started while
/// it waited for that lock); the monthly run, already running (so that check sees it),
/// takes and lets go of the same lock before it stops any app: a copy already at work
/// is waited for, and any later one sees the monthly run and does not start.
pub(crate) const USB_LOCK: &str = "/run/nekoserver-photo-backup.lock";
/// How long the USB drive's folder may take to list before it counts as not answering
/// (as the music backup waits for a share of the person's own music).
const ANSWER_WAIT: u64 = 30;
pub fn no_weekly_copy() -> Result<()> {
    no_weekly_copy_at(
        Path::new(USB_LOCK),
        std::time::Duration::from_secs(8 * 3600),
    )
}
/// The USB drive's lock, held: an app update takes it before the backups' shared lock
/// and keeps it to the end. A weekly copy that starts meanwhile waits for it at its
/// start, holding nothing, instead of waiting at its Nextcloud database copy for the
/// shared lock the update holds (half an hour, then that copy is left out).
pub fn hold_usb() -> Result<fs::File> {
    common::lock_wait(
        Path::new(USB_LOCK),
        std::time::Duration::from_secs(8 * 3600),
    )
}
fn no_weekly_copy_at(lock: &Path, max: std::time::Duration) -> Result<()> {
    common::lock_wait(lock, max).map(drop)
}
/// How a USB copy failure that is damage (a copy no longer matching its checksum, a
/// verified file gone) begins, unlike a drive that is full or would not mount: the
/// monthly run stops only for damage.
pub(crate) const INTEGRITY: &str = "Some backup copies are damaged: they failed their file check";
/// The failure of a copy that found `damage` (what each check found): BackupDamaged,
/// which stops the monthly run whatever its words.
pub(crate) fn damaged(damage: &[String]) -> Error {
    Error::of(
        ErrorKind::BackupDamaged,
        &sentences([INTEGRITY.to_string(), settle(&sentences(damage))]),
    )
}
/// The monthly run's first step for the USB drive: the weekly copy, with every copy on
/// the drive compared with its checksum (the weekly runs compare size and date only).
pub fn monthly_usb_check(a: &Args) -> Result<()> {
    usb_copy(a, Check::Full, false)
}
/// One weekly (or monthly) copy to the USB drive: where everything is, and how the
/// drive is checked.
struct UsbRun {
    cfg: PathBuf,
    data: PathBuf,
    media: PathBuf,
    dest: PathBuf,
    uuid: String,
    fstype: String,
    check: Check,
    /// The photo archive (Immich) and the Nextcloud files are each optional: a server
    /// with only Nextcloud still gets its weekly USB copy.
    source: Option<PathBuf>,
    cloud: Option<PathBuf>,
    /// The weekly copy, which makes Nextcloud's database copy with Nextcloud paused (the
    /// monthly run's check of the drive does not: its snapshot has its own).
    weekly: bool,
    /// The backup drive is a folder a NAS shares over NFS: its address, from the
    /// settings setup wrote ("backup_drive": {"export": ...}). None for a drive.
    export: Option<String>,
}
impl UsbRun {
    fn from_args(a: &Args, check: Check, weekly: bool) -> Result<UsbRun> {
        let uuid = a.get("uuid")?.to_string();
        let fstype = a.get("fstype")?.to_string();
        let export = common::json(&a.path("config")?, 64000)["backup_drive"]["export"]
            .as_str()
            .map(str::to_string);
        if !external_identity_ok(&uuid, &fstype, export.as_deref()) {
            return Err(Error::new(
                "The settings of the USB backup drive are not valid",
            ));
        }
        backup_here::usb_is(&uuid);
        let media = common::mount_path(a.get("media-root")?)?;
        let inside_media = |key: &str, refused: &str| -> Result<Option<PathBuf>> {
            match a.value(key, "").as_str() {
                "" => Ok(None),
                value => {
                    let path = common::safe(Path::new(value))?;
                    if !path.starts_with(&media) || path == media {
                        return Err(Error::new(refused));
                    }
                    Ok(Some(path))
                }
            }
        };
        let source = inside_media(
            "source",
            "The photo backup folder is not on the media drive",
        )?;
        let cfg = a.path("config")?;
        // Nextcloud's files are where setup put them (on the media drive or the SSD): the
        // folder given must be that one, read from the settings setup wrote. Insisting on the
        // media drive would refuse the SSD choice and stop the whole copy, photos included.
        let cloud = match a.value("cloud", "").as_str() {
            "" => None,
            value => {
                let given = common::safe(Path::new(value))?;
                if given != common::saved_path(&common::json(&cfg, 64000), "cloud")? {
                    return Err(Error::new(
                        "The Nextcloud folder is not the one in your settings",
                    ));
                }
                Some(given)
            }
        };
        Ok(UsbRun {
            cfg,
            data: common::mount_path(a.get("data")?)?,
            // Not looked at yet: a drive mounted there that stopped answering would hold
            // this look for good (`answering` asks it first, then looks).
            dest: common::unlooked_mount_path(a.get("dest")?)?,
            media,
            uuid,
            fstype,
            check,
            source,
            cloud,
            weekly,
            export,
        })
    }
    /// The SSD and HDD are still the right drives.
    fn drives(&self) -> Result<()> {
        guard(&self.cfg, &self.data, &self.media)
    }
    /// The USB drive is still the one mounted, and the SSD and HDD the right drives.
    fn still(&self) -> Result<()> {
        validate_external(&self.dest, &self.uuid)?;
        self.drives()
    }
    /// What must hold before the USB drive is even looked at.
    /// What is mounted at the drive's folder, if anything, answers a listing in time. A
    /// frozen mount (an exFAT FUSE mount, or a NAS folder whose NAS went away) would
    /// otherwise hang the weekly copy before its report said it was running.
    fn answering(&self) -> Result<()> {
        self.answering_with(common::mount_table_entry(&self.dest).is_some(), &|path| {
            common::answers(path, ANSWER_WAIT)
        })
    }
    /// `answering`, told whether something is mounted there and how to ask it (tests).
    fn answering_with(&self, mounted: bool, answers: &dyn Fn(&Path) -> bool) -> Result<()> {
        if !mounted || answers(&self.dest) {
            // Now it can be looked at: no link anywhere on the way (`mount_path`).
            return common::safe(&self.dest).map(drop);
        }
        Err(Error::new(&filled(
            "The USB backup drive at {folder} is not responding, so nothing was copied. If it is a NAS, check that it is on. If it is a USB drive, unplug it and plug it back in. The copy runs again next week",
            &[("folder", &Technical(self.dest.display()))],
        )))
    }
    fn admissible(&self) -> Result<()> {
        self.drives()?;
        let identity = common::json(&self.cfg, 64000);
        if ["data_ssd", "media_hdd"]
            .iter()
            .any(|k| identity["storage"][k]["uuid"].as_str() == Some(self.uuid.as_str()))
        {
            return Err(Error::new(
                "The USB backup drive must be a different drive from the apps drive and the media drive",
            ));
        }
        if let Some(source) = &self.source {
            separate(source, &self.dest)?;
        }
        Ok(())
    }
    /// The USB drive is plugged in, a disk of its own, of the filesystem saved, and its
    /// folder ready. Returns whether it is mounted there already.
    fn usb_ready(&self) -> Result<bool> {
        common::stage("checking the USB backup drive");
        self.drives()?;
        // A folder the NAS shares has no disk of its own to look at: mounting it, and
        // the identity check after, say whether it is there and the one setup chose.
        if self.export.is_none() {
            self.own_disk_of_the_saved_type()?;
        }
        let dest = &self.dest;
        fs::create_dir_all(dest)?;
        let already = common::mounted(dest);
        if already {
            // Mounted already: the device mounted there is the one checked (with two LUNs of
            // one UUID, the UUID's link names only one of them).
            let source = common::findmnt("SOURCE", "--mountpoint", dest, 10)?.unwrap_or_default();
            self.same_nas_disk(source.split('[').next().unwrap_or(""))?;
            let options = common::findmnt("OPTIONS", "--mountpoint", dest, 10)?.unwrap_or_default();
            if read_only(&options) {
                return Err(Error::new(&filled(
                    "The USB backup drive at {folder} is open read-only, so nothing can be copied to it. A restore from the recovery menu that stopped half way leaves it like that. Close it, and the copy can run again: sudo umount {folder}",
                    &[("folder", &Technical(dest.display()))],
                )));
            }
        } else if fs::read_dir(dest)?.next().is_some() {
            return Err(Error::new(
                "The folder where the USB backup drive should appear is not empty, so the backup doesn't use it",
            ));
        }
        Ok(already)
    }
    /// The backup folder the NAS shares, mounted by its address with the options setup
    /// tried it out with (nfs_exports.py): the NFS version saved, and writes that wait
    /// for a NAS that stops answering instead of leaving a cut-off file.
    fn mount_shared_folder(&self, export: &str) -> Result<()> {
        let version = if self.fstype == "nfs" { "3" } else { "4" };
        let options = format!("nfsvers={version},hard,nodev,nosuid");
        let dest = self.dest.to_string_lossy();
        success(&["mount", "-t", "nfs", "-o", &options, export, &dest], 120).map_err(|_| {
            Error::new(&filled(
                "NekoServer couldn't reach the backup folder on the NAS ({export}). Check that the NAS is on and still shares it with your server",
                &[("export", &Technical(export))],
            ))
        })
    }
    /// The drive is plugged in, on a disk of its own (never the SSD's, the HDD's or the
    /// system's) and of the filesystem saved.
    fn own_disk_of_the_saved_type(&self) -> Result<()> {
        let device = Path::new("/dev/disk/by-uuid").join(&self.uuid);
        // A week caught up at the start of the computer waits for a drive still spinning up.
        while !device.exists() && may_come_up(&self.dest, crate::collect::uptime()) {
            std::thread::sleep(Duration::from_secs(5));
        }
        if !device.exists() {
            return Err(Error::of(ErrorKind::UsbMissing, USB_MISSING));
        }
        own_disk(&device, &self.data, &self.media)?;
        let (code, s) = common::command(
            &[
                "blkid",
                "-s",
                "TYPE",
                "-o",
                "value",
                &device.to_string_lossy(),
            ],
            10,
        )?;
        if code != 0 || s.trim() != self.fstype {
            return Err(Error::new(
                "The filesystem of the USB backup drive is not the one setup chose",
            ));
        }
        Ok(())
    }
    /// On a NAS: `device` is on the NAS disk setup chose, as for the SSD and the HDD. Not
    /// on a NAS (no WWN saved): nothing to check.
    fn same_nas_disk(&self, device: &str) -> Result<()> {
        let wwn = common::json(&self.cfg, 64000)["backup_drive"]["wwn"]
            .as_str()
            .unwrap_or("")
            .to_string();
        if wwn.is_empty() {
            return Ok(());
        }
        let (_, shown) = common::command(&["lsblk", "-n", "-s", "-o", "TYPE,WWN", device], 10)?;
        match other_nas_disk(&self.dest, &wwn, &shown) {
            Some(problem) => Err(Error::new(&problem)),
            None => Ok(()),
        }
    }
    /// Mounts the very device it checked (the UUID's link, followed once), never "UUID=",
    /// which may pick another LUN of the same UUID.
    fn mount(&self) -> Result<()> {
        if let Some(export) = &self.export {
            return self.mount_shared_folder(export);
        }
        let device = fs::canonicalize(Path::new("/dev/disk/by-uuid").join(&self.uuid))
            .map_err(|_| Error::of(ErrorKind::UsbMissing, USB_MISSING))?;
        let device = device.to_string_lossy().to_string();
        self.same_nas_disk(&device)?;
        let options = usb_mount_options(&self.fstype);
        let dest = self.dest.to_string_lossy();
        let mut argv = vec!["mount"];
        if self.fstype == "exfat" {
            // A desktop that mounted the drive itself (under /run/media) makes Linux reuse
            // that mount, with the desktop user's rights, instead of a private one.
            let (_, mounted) =
                common::command(&["findmnt", "-n", "-o", "TARGET", "--source", &device], 10)?;
            for target in mounted.lines().map(str::trim).filter(|t| !t.is_empty()) {
                success(&["umount", target], 30).map_err(|e| {
                    Error::new(&filled(
                        "Your server's desktop has the USB backup drive open at {folder}, and the backup couldn't close it there: {error}. Close what uses it, or switch off auto-mount for that drive",
                        &[("folder", &Technical(target)), ("error", &e)],
                    ))
                })?;
            }
            argv.extend(exfat_mount_arguments());
        }
        argv.extend(["-o", &options, &device, &dest]);
        success(&argv, 30)
    }
}
/// The backup drive named on the job's command line can be one: a filesystem UUID with
/// one of the types a backup drive may have, or, for a folder a NAS shares over NFS, the
/// identity made from the address in the settings (`export`) with the type NFS mounts as.
fn external_identity_ok(uuid: &str, fstype: &str, export: Option<&str>) -> bool {
    if !(8..=80).contains(&uuid.len())
        || !uuid.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
    {
        return false;
    }
    match export {
        Some(export) => common::is_nfs(fstype) && uuid == common::nfs_identity(export),
        None => ["ext4", "xfs", "btrfs", "exfat"].contains(&fstype),
    }
}
fn usb_copy(a: &Args, check: Check, weekly: bool) -> Result<()> {
    common::require_root()?;
    let run = UsbRun::from_args(a, check, weekly)?;
    // The monthly check is a copy of the drive like the weekly one, so what it finds is
    // the weekly job's result too: a pass, files left out, or damage. A problem the
    // monthly run tolerates (a full drive, one that would not mount) is said in the
    // monthly run's own report and leaves the weekly job's last result as it was.
    let keeps: &dyn Fn(&Error) -> bool = if weekly {
        &gave_way
    } else {
        &monthly_check_keeps
    };
    // Before anything looks at the drive's folder: one mounted there that stopped
    // answering holds every look, and the job would hang for good without a word.
    if let Err(e) = run.answering() {
        return execute_keeping(Some(&run.data), "external", &run.cfg, keeps, || Err(e));
    }
    if let Err(e) = run.admissible() {
        return execute_keeping(Some(&run.data), "external", &run.cfg, keeps, || Err(e));
    }
    // A weekly copy, the monthly check of the same drive and a restore from it (the
    // recovery menu holds this lock while it reads the drive) wait for each other.
    let _lock = common::lock_wait(
        Path::new(USB_LOCK),
        std::time::Duration::from_secs(8 * 3600),
    )?;
    execute_keeping(Some(&run.data), "external", &run.cfg, keeps, || {
        // A monthly run may have started while this waited for the drive (the shared
        // lock was let go after the first check): checked again, now that it is held.
        // Giving way here is no failure either: the report stays as it was.
        if check == Check::Quick {
            monthly_admission(&unit_state, Path::new(*crate::maintenance::JOURNAL))?;
        }
        // What it copies and keeps on the drive follows the apps drive's origin.
        origin::working_for_apps(&run.data)?;
        let already = run.usb_ready()?;
        let mut mounted_here = false;
        let result = (|| {
            if !already {
                run.mount()?;
                mounted_here = true;
            }
            copy_to_usb(&run)
        })();
        // A drive that would not unmount is reported after the copy's own error, which
        // is the one that says what went wrong (and damage still reads as damage: the
        // monthly run stops only for an error that starts with INTEGRITY).
        // A drive that dropped out (unplugged, or a USB hub that lost it) is unmounted
        // already and is not unmounted again: "umount ... not mounted" in the reason would
        // push what happened out of the 300 characters the dashboard shows.
        let unmounted = if mounted_here && common::mounted(&run.dest) {
            success(&["umount", &run.dest.to_string_lossy()], 45)
        } else {
            Ok(())
        };
        if let Err(e) = &unmounted {
            println!("{}", filled(
                "The USB backup drive couldn't be closed after the copy: {error}. It may still be in use, so don't unplug it yet.",
                &[("error", &e)],
            ));
        }
        let partial = common::first_error(result, unmounted)?;
        if check == Check::Full {
            println!(
                "USB copy: every copy on the USB backup drive was compared with its checksum."
            );
        }
        Ok(Outcome { partial })
    })
}
/// The copy itself, onto the mounted USB drive: the photos and Immich's database copy,
/// Nextcloud's files and database copy, the password list. Returns what makes the copy
/// incomplete; damage found by the checksum checks fails it, after everything was copied.
fn copy_to_usb(run: &UsbRun) -> Result<Option<Value>> {
    let dest = &run.dest;
    // From here every folder and file made on the USB drive first checks it is still
    // mounted: unplugged mid-copy, the copy stops instead of filling the system disk
    // through the empty folder it was mounted on. A failure once it is gone says so.
    // Held before the checks that it is the USB drive, not after: a drive that dropped
    // out between those checks and the hold would leave the hold on the system disk's
    // empty folder, and every photo would be copied onto the system disk.
    let usb = common::expect_drive(dest)?;
    usb.unless_gone((|| {
        run.still()?;
        // Also when someone else mounted it: no private copy onto a readable drive.
        require_private_mount(dest, &run.fstype)?;
        run.drives()?;
        copy_onto_usb(run)
    })())
}
/// `copy_to_usb` once the drive is checked and held.
fn copy_onto_usb(run: &UsbRun) -> Result<Option<Value>> {
    let dest = &run.dest;
    let mut photos = None;
    // A part that setup still brings back is left out, and said: the rest is copied.
    let photos_wait = run
        .source
        .as_ref()
        .and_then(|_| waiting_apps::photos_wait(&run.data));
    let source = run.source.as_ref().filter(|_| photos_wait.is_none());
    if let Some(source) = source {
        common::stage("copying photos and videos to the USB backup drive");
        photos = Some(
            mirror_on(
                source,
                dest,
                true,
                run.check,
                run.fstype == "exfat",
                common::free_bytes,
            )?
            .1,
        );
        run.still()?;
    }
    let mut database_problem: Option<String> = None;
    if wants_database(source.is_some(), &run.data) {
        common::stage("copying the Immich database to the USB backup drive");
        database_problem = copy_newest_dump(&run.media.join("backups/immich-database"), dest)?;
    }
    run.still()?;
    let cloud = match (&run.cloud, waiting_apps::cloud_waits(&run.data)) {
        (Some(_), Some(wait)) => CloudPart {
            problem: Some(wait),
            ..CloudPart::default()
        },
        (Some(cloud), None) => cloud_to_usb(run, cloud)?,
        (None, _) => CloudPart::default(),
    };
    let database_problem = joined([database_problem, cloud.database].into_iter().flatten());
    common::stage("copying the password list to the USB backup drive");
    let passwords_problem = copy_newest_secrets(
        &[
            run.media.join(MONTHLY_SNAPSHOTS),
            run.media.join(PASSWORD_LISTS),
        ],
        dest,
    )?;
    run.still()?;
    // The apps' own settings last: the photos and the other backups come first when the
    // drive is short of room. A copy that fails makes the backup incomplete, it does not
    // stop the checks below.
    common::stage("copying the app settings to the USB backup drive");
    let app_settings_problem = match crate::usb_app_settings::copy_newest(
        &run.media,
        dest,
        Path::new(crate::maintenance::SECRETS_KEY_DIR),
        &run.data,
    ) {
        Ok(problem) => problem,
        Err(e) => Some(filled(
            "The app settings were not copied to the USB backup drive: {error}",
            &[("error", &e)],
        )),
    };
    run.still()?;
    validate_external(dest, &run.uuid)?;
    let cloud_copy = cloud.copy;
    if let Some(photos) = &photos {
        save_integrity_on(&run.data, "usb_photos", photos, run.check, &run.uuid)?;
    }
    if let Some(cloud) = &cloud_copy {
        save_integrity_on(
            &run.data,
            "usb_nextcloud",
            &cloud.integrity,
            run.check,
            &run.uuid,
        )?;
    }
    // Damage found by the checksum checks fails the job, after everything else was
    // copied: nothing is lost by finishing the run first.
    let damage: Vec<String> = [
        photos.as_ref().and_then(|p| p.findings(ARCHIVE_COPY)),
        cloud_copy
            .as_ref()
            .and_then(|c| c.integrity.findings(CLOUD_COPY)),
    ]
    .into_iter()
    .flatten()
    .collect();
    if !damage.is_empty() {
        return Err(damaged(&damage));
    }
    let unstorable = photos
        .as_ref()
        .map(|p| p.unstorable.clone())
        .unwrap_or_default();
    let too_long = photos
        .as_ref()
        .filter(|p| !p.too_long.is_empty())
        .map(|p| too_long_said(&PHOTOS, &p.too_long));
    let no_room = photos
        .as_ref()
        .filter(|p| !p.no_room.is_empty())
        .map(|p| no_room_said(&p.no_room, common::free_bytes(dest).ok()));
    // A list of files that could not be written makes the backup incomplete too.
    let source_problem = joined(
        [
            photos_wait,
            cloud.problem,
            too_long,
            no_room,
            photos.and_then(|p| p.list_problem),
            cloud_copy
                .as_ref()
                .and_then(|c| c.integrity.list_problem.clone()),
        ]
        .into_iter()
        .flatten(),
    );
    Ok(incomplete(
        with_unstorable_photos(cloud_copy.and_then(|c| c.missing()), &unstorable),
        database_problem,
        source_problem,
        passwords_problem,
        app_settings_problem,
    ))
}
/// What the Nextcloud part of the USB copy did: its files' copy, and what makes the
/// backup incomplete (the files folder missing or encrypted; no database copy).
#[derive(Default)]
struct CloudPart {
    copy: Option<CloudCopy>,
    problem: Option<String>,
    database: Option<String>,
}
/// The longest the last pass over Nextcloud's files may take with Nextcloud paused. A
/// drive or a NAS folder (mounted "hard") that stops answering would otherwise keep
/// Nextcloud stopped and the backups' shared lock held until the PC restarts.
const PAUSED_PASS_LIMIT: Duration = Duration::from_secs(3600);
const PASS_HUNG: &str = "The last pass over Nextcloud's files, with Nextcloud paused, did not end within an hour, because the USB backup drive or the NAS folder stopped responding. Nextcloud was started again, and this week's copy stopped there. Check the drive or the NAS. The copy runs again next week";
/// Runs `overrun` on a thread of its own if the returned guard is still held after
/// `limit`, for a step that may wait for ever.
fn unless_done_within(
    limit: Duration,
    overrun: impl FnOnce() + Send + 'static,
) -> std::sync::mpsc::Sender<()> {
    let (done, wait) = std::sync::mpsc::channel();
    thread::spawn(move || {
        if wait.recv_timeout(limit) == Err(std::sync::mpsc::RecvTimeoutError::Timeout) {
            overrun();
        }
    });
    done
}
/// Nextcloud's files and database copy to the USB drive: the files first, with
/// Nextcloud running, then (weekly) the last pass and the database copy with Nextcloud
/// paused (paused_cloud), then the newest database copy onto the drive.
fn cloud_to_usb(run: &UsbRun, cloud: &Path) -> Result<CloudPart> {
    if !cloud.is_dir() {
        println!(
            "{}",
            filled(
                "{why}. This backup is incomplete.",
                &[("why", &CLOUD_MISSING)]
            )
        );
        return Ok(CloudPart {
            problem: Some(CLOUD_MISSING.to_string()),
            ..CloudPart::default()
        });
    }
    let (cfg, data, media, dest) = (&run.cfg, &run.data, &run.media, &run.dest);
    common::stage("copying Nextcloud files to the USB backup drive");
    let internal = nextcloud_internal(data);
    let exfat = run.fstype == "exfat";
    let copy = || copy_cloud(cloud, dest, true, exfat, run.check, internal.as_deref());
    let mut copied = copy()?;
    run.still()?;
    let with_database = wants_cloud_database(true, data);
    let mut dump_problem = None;
    if run.weekly && with_database {
        let (second, problem) = paused_cloud(
            &AppDocker(&NEXTCLOUD),
            Path::new(NEXTCLOUD.journal()),
            || pause_lock(cfg, data, media),
            || nextcloud_dump(cfg, data, media).map(drop),
            || {
                let (report, hung) = (run.data.join("reports/jobs/external.json"), PASS_HUNG);
                let _watch = unless_done_within(PAUSED_PASS_LIMIT, move || {
                    println!("Nextcloud: {hung}");
                    let _ = mark_interrupted(&report, hung);
                    let _ = resume_in_docker(&NEXTCLOUD);
                    // Ending the run ends its wait on the drive, and its locks go with it.
                    std::process::exit(1);
                });
                run.still()?;
                copy()
            },
        );
        if let Some(second) = second? {
            copied = second.after(copied);
        }
        dump_problem = problem;
        run.still()?;
    }
    let mut part = CloudPart {
        copy: Some(copied),
        ..CloudPart::default()
    };
    if cloud_encrypted(cloud) {
        println!(
            "{}",
            filled(
                "{why}. This backup is incomplete.",
                &[("why", &CLOUD_ENCRYPTED)]
            )
        );
        part.problem = Some(CLOUD_ENCRYPTED.to_string());
    }
    if with_database {
        common::stage("copying the Nextcloud database to the USB backup drive");
        let newest = copy_newest_of(
            &NEXTCLOUD_DUMPS,
            &media.join("backups").join(NEXTCLOUD_DUMPS.folder),
            dest,
        )?;
        part.database = joined([dump_problem, newest].into_iter().flatten());
        validate_external(dest, &run.uuid)?;
    }
    Ok(part)
}
#[cfg(test)]
mod tests {
    #[test]
    fn one_file_is_counted_as_one_file() {
        // One file is said as one: "1 file", never "1 files".
        let one = |rows: &[&str]| rows.iter().map(|r| r.to_string()).collect::<Vec<_>>();
        let report = super::Integrity {
            unverified: 1,
            repaired: 1,
            usb_only: 1,
            newly_verified: 1,
            disagree: one(&["a.jpg"]),
            missing: one(&["b.jpg"]),
            both_damaged: one(&["c.jpg"]),
            ..Default::default()
        };
        let said = report.counts("Archive").join("\n") + &report.findings("photo").unwrap();
        for words in [
            "Archive: noted the checksum of 1 file",
            "Archive: 1 damaged copy was replaced",
            "Archive: 1 file couldn't be checked yet",
            "Archive: 1 file is only on the USB backup drive",
            "photo: 1 file is different on the media drive and the USB backup drive",
            "photo: 1 file that was backed up and checked before is now missing",
            "photo: 1 file has no good copy left, because no copy of it matches its checksum",
        ] {
            assert!(said.contains(words), "{words} not in {said}");
        }
        assert!(!said.contains("1 files"), "{said}");
        let many = super::Integrity {
            unverified: 3,
            disagree: one(&["a", "b"]),
            ..Default::default()
        };
        let said = many.counts("Archive").join("\n") + &many.findings("photo").unwrap();
        assert!(said.contains("3 files couldn't be checked yet"), "{said}");
        assert!(said.contains("2 files are different"), "{said}");
    }
    /// The USB drive failed and a new one is plugged in. The weekly copy, which looks for
    /// the old drive's UUID, says how to choose the new one, not only that it is missing.
    #[test]
    fn a_missing_usb_drive_says_how_to_choose_a_new_one() {
        let run = UsbRun {
            cfg: PathBuf::from("/nonexistent/storage.json"),
            data: PathBuf::from("/srv/nekoserver"),
            media: PathBuf::from("/mnt/nekoserver-media"),
            dest: PathBuf::from("/mnt/nekoserver-photos"),
            uuid: "0000dead-0000-4000-8000-00000000beef".into(),
            fstype: "ext4".into(),
            check: Check::Quick,
            source: None,
            cloud: None,
            weekly: true,
            export: None,
        };
        let said = run.own_disk_of_the_saved_type().unwrap_err().to_string();
        assert_eq!(said, USB_MISSING);
        assert!(said.starts_with("The USB backup drive you chose at setup is not connected")); // known_fixes.py
        assert!(said.contains("If you replaced it with a new one, remove \"external_backup_uuid\""));
        assert!(said.contains("sudo bash install.sh"));
    }
    #[test]
    fn the_subvolume_is_checked_the_same_with_or_without_findmnt() {
        // When findmnt times out, the kernel's table gives the source without its subvolume:
        // a drive on /@data must still be accepted, and one on another subvolume, where the
        // settings name none, refused.
        let root =
            crate::testkit::temp_dir().join(format!("neko-subvolume-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let device = root.join("sdb1");
        let by_uuid = root.join("by-uuid");
        fs::create_dir_all(&by_uuid).unwrap();
        fs::write(&device, b"").unwrap();
        std::os::unix::fs::symlink(&device, by_uuid.join("ab-cd")).unwrap();
        let dev = device.display();
        let table = format!(
            "42 30 0:40 /@data /mnt/data rw - btrfs {dev} rw,subvol=/@data\n\
             43 30 0:40 /@other /mnt/other rw - btrfs {dev} rw,subvol=/@other\n"
        );
        let entry = |at: &str| {
            crate::common::mount_table_entry_in(&table, Path::new(at), &by_uuid).unwrap()
        };
        let settings = |subvolume: &str| json!({"storage": {"data_ssd": {"uuid": "ab-cd", "fstype": "btrfs", "subvolume": subvolume}}});
        let at = Path::new("/mnt/data");
        // The answer reads as findmnt's, and the check agrees with it.
        assert_eq!(entry("/mnt/data"), format!("ab-cd btrfs {dev}[/@data]"));
        assert_eq!(
            subvolume_of(entry("/mnt/data").split_whitespace().nth(2).unwrap()),
            "/@data"
        );
        drive_check(&settings("/@data"), "data_ssd", at, &entry("/mnt/data")).unwrap();
        let err = drive_check(&settings(""), "data_ssd", at, &entry("/mnt/other")).unwrap_err();
        assert!(err.to_string().contains("another Btrfs subvolume"), "{err}");
        let _ = fs::remove_dir_all(root);
    }
    /// findmnt's answer without a source (a filesystem with no UUID shifts its columns) is
    /// refused instead of crashing on the missing column; a subvolume written with a closing
    /// slash ("/@data/") is the one mounted ("/@data").
    #[test]
    fn a_drive_check_takes_only_a_whole_answer_and_a_subvolume_as_written() {
        let at = Path::new("/mnt/data");
        let c = json!({"storage": {"data_ssd": {"uuid": "ab-cd", "fstype": "btrfs", "subvolume": "/@data/"}}});
        assert_eq!(
            drive_check(&c, "data_ssd", at, "ab-cd btrfs /dev/sdb1[/@data]").unwrap(),
            "ab-cd"
        );
        let plain = json!({"storage": {"data_ssd": {"uuid": "ab-cd", "fstype": "ext4"}}});
        assert!(drive_check(&plain, "data_ssd", at, "ab-cd ext4").is_err());
    }
    /// The SSD and the HDD must be two drives (unless the settings keep both as folders of
    /// one on purpose), at the settings' own paths, and every other drive is one of its own:
    /// each of these rules is tested so it cannot be taken out unnoticed.
    #[test]
    fn the_guard_wants_two_drives_at_the_settings_paths() {
        let (data, media) = (
            Path::new("/srv/nekoserver"),
            Path::new("/mnt/nekoserver-media"),
        );
        let mut c = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"data_ssd": {"uuid": "one"}, "media_hdd": {"uuid": "two"}}});
        let by_settings = |c: &Value, key: &str, _: &Path| -> Result<String> {
            Ok(c["storage"][key]["uuid"].as_str().unwrap().to_string())
        };
        assert_eq!(
            main_drives_with(&c, data, media, &by_settings).unwrap(),
            ["one", "two"]
        );
        assert!(main_drives_with(&c, data, Path::new("/mnt/other"), &by_settings).is_err());
        c["storage"]["media_hdd"]["uuid"] = json!("one");
        let same = main_drives_with(&c, data, media, &by_settings).unwrap_err();
        assert!(same.to_string().contains("two different drives"), "{same}");
        let mut ids = vec!["one".to_string(), "two".to_string()];
        assert!(distinct(&mut ids, "two".into()).is_err());
        distinct(&mut ids, "three".into()).unwrap();
        assert_eq!(ids, ["one", "two", "three"]);
    }
    /// With Nextcloud's files on the SSD, the USB copy accepts its own folder instead of
    /// refusing it ("outside media mount") and copying nothing, photos included. The folder
    /// must be the one setup decided, on whichever drive.
    #[test]
    fn the_usb_copy_takes_nextclouds_folder_where_setup_put_it() {
        let root = scratch("usb-cloud-place");
        let args = |cfg: &Value, cloud: &str| {
            let file = root.join("settings.json");
            fs::write(&file, cfg.to_string()).unwrap();
            Args(std::collections::BTreeMap::from([
                ("uuid".to_string(), "usb-00000001".to_string()),
                ("fstype".to_string(), "ext4".to_string()),
                ("config".to_string(), file.to_string_lossy().into_owned()),
                ("media-root".to_string(), "/mnt/neko".to_string()),
                ("data".to_string(), "/srv/neko".to_string()),
                ("dest".to_string(), "/mnt/usb".to_string()),
                ("source".to_string(), "/mnt/neko/photos/archive".to_string()),
                ("cloud".to_string(), cloud.to_string()),
            ]))
        };
        let on_ssd = json!({"data_mount": "/srv/neko", "media_mount": "/mnt/neko",
            "paths": {"cloud": "/srv/neko/cloud/files"}});
        assert!(
            UsbRun::from_args(&args(&on_ssd, "/srv/neko/cloud/files"), Check::Quick, true).is_ok()
        );
        assert!(
            UsbRun::from_args(&args(&on_ssd, "/srv/neko/cloud/files"), Check::Full, false).is_ok()
        );
        // Not the decided folder: refused, on either drive.
        assert!(
            UsbRun::from_args(&args(&on_ssd, "/mnt/neko/cloud/files"), Check::Quick, true).is_err()
        );
        assert!(
            UsbRun::from_args(&args(&on_ssd, "/srv/neko/elsewhere"), Check::Quick, true).is_err()
        );
        // Older settings without "paths": the same rule, on the media drive.
        let older = json!({"data_mount": "/srv/neko", "media_mount": "/mnt/neko"});
        assert!(
            UsbRun::from_args(&args(&older, "/mnt/neko/cloud/files"), Check::Quick, true).is_ok()
        );
        let with_choice = json!({"data_mount": "/srv/neko", "media_mount": "/mnt/neko", "locations": {"cloud": "ssd"}});
        assert!(UsbRun::from_args(
            &args(&with_choice, "/srv/neko/cloud/files"),
            Check::Quick,
            true
        )
        .is_ok());
        // A saved folder off both drives is refused.
        let odd = json!({"data_mount": "/srv/neko", "media_mount": "/mnt/neko", "paths": {"cloud": "/etc/cloud"}});
        assert!(UsbRun::from_args(&args(&odd, "/etc/cloud"), Check::Quick, true).is_err());
        let _ = fs::remove_dir_all(root);
    }
    use super::*;
    /// The archive copy, failing on any problem its checks found.
    fn archive(source: &Path, archive: &Path, apply: bool, age: u64, check: Check) -> Result<u64> {
        let (copied, report) = archive_checked(source, archive, apply, age, check)?;
        match report.problem("HDD archive") {
            Some(problem) => Err(Error::new(&problem)),
            None => Ok(copied),
        }
    }
    /// The USB mirror of the archive onto a drive that is not exFAT.
    fn mirror(source: &Path, dest: &Path, apply: bool, check: Check) -> Result<(u64, Integrity)> {
        mirror_on(source, dest, apply, check, false, common::free_bytes)
    }
    /// The USB mirror of the archive, failing on any problem its checks found.
    fn copy_tree(source: &Path, dest: &Path, apply: bool, check: Check) -> Result<u64> {
        let (copied, report) = mirror(source, dest, apply, check)?;
        match report.problem("HDD archive") {
            Some(problem) => Err(Error::new(&problem)),
            None => Ok(copied),
        }
    }
    #[test]
    fn the_usb_drive_is_checked_as_the_weekly_copy_checks_it() {
        // Acceptance checks the USB drive as the weekly copy does, not on its UUID alone.
        let cfg = json!({"photos": {"external_backup_uuid": "u1", "external_backup_fstype": "exfat",
            "external_backup_network": {"wwn": "0x1"}}});
        let spec = usb_spec(&cfg);
        assert_eq!(spec["storage"]["usb"]["network"]["wwn"], "0x1");
        let at = Path::new("/mnt/usb");
        assert_eq!(
            drive_check(&spec, "usb", at, "u1 exfat /dev/sdb1").unwrap(),
            "u1"
        );
        assert!(drive_check(&spec, "usb", at, "u1 ext4 /dev/sdb1").is_err());
        assert!(drive_check(&spec, "usb", at, "u2 exfat /dev/sdb1").is_err());
        // Without a filesystem named, the weekly copy's default (ext4).
        let plain = usb_spec(&json!({"photos": {"external_backup_uuid": "u1"}}));
        assert_eq!(plain["storage"]["usb"]["fstype"], "ext4");
    }
    #[test]
    fn a_folder_the_nas_shares_is_checked_by_its_address() {
        // A drive that is a folder shared over NFS has no UUID; the identity made
        // from its address stands in for it, in the settings and in what is mounted.
        let export = "192.168.1.20:/volume1/media";
        let id = common::nfs_identity(export);
        let c = json!({"storage": {"media_hdd": {"uuid": id, "fstype": "nfs4",
            "network": {"transport": "nfs", "export": export}}}});
        let at = Path::new("/mnt/media");
        let mounted = common::with_nfs_identity(&format!("nfs4 {export}"));
        assert_eq!(drive_check(&c, "media_hdd", at, &mounted).unwrap(), id);
        // Another folder of the same NAS, or the other NFS version, is another drive.
        let other = common::with_nfs_identity("nfs4 192.168.1.20:/volume1/films");
        assert!(drive_check(&c, "media_hdd", at, &other).is_err());
        let v3 = common::with_nfs_identity(&format!("nfs {export}"));
        assert!(drive_check(&c, "media_hdd", at, &v3).is_err());
        // Not mounted since the start (only systemd's automount there): said as it is.
        let said = drive_check(&c, "media_hdd", at, "autofs systemd-1")
            .unwrap_err()
            .to_string();
        assert!(
            said.contains("The shared folder is not connected"),
            "{said}"
        );
        assert!(said.contains("Check that the NAS is on"), "{said}");
        // The weekly copy's own drive: the identity must be the one of the address in the
        // settings, with a type NFS mounts as; a disk keeps its own types.
        let backup = "192.168.1.20:/volume1/backup";
        let backup_id = common::nfs_identity(backup);
        assert!(external_identity_ok(&backup_id, "nfs4", Some(backup)));
        assert!(external_identity_ok(&backup_id, "nfs", Some(backup)));
        assert!(!external_identity_ok(&backup_id, "nfs4", Some(export)));
        assert!(!external_identity_ok(&backup_id, "ext4", Some(backup)));
        assert!(!external_identity_ok(&backup_id, "nfs4", None));
        assert!(external_identity_ok("usb-00000001", "exfat", None));
        assert!(!external_identity_ok("short", "ext4", None));
        assert!(!external_identity_ok("usb-0000 0001", "ext4", None));
    }
    #[test]
    fn a_nas_drive_is_the_nas_disk_setup_chose() {
        // A restored or cloned LUN with the same filesystem UUID is refused.
        let path = Path::new("/mnt/nekoserver-media");
        let ours = "part \ndisk 0x6001405abc\n";
        assert_eq!(other_nas_disk(path, "0x6001405abc", ours), None);
        let other = other_nas_disk(path, "0x6001405abc", "part\ndisk 0x6001405def\n").unwrap();
        assert!(
            other.contains("another NAS disk (0x6001405def, not 0x6001405abc)"),
            "{other}"
        );
        assert!(other_nas_disk(path, "0x6001405abc", "part\ndisk\n").is_some());
        assert!(other_nas_disk(path, "0x6001405abc", "").is_some());
    }
    #[test]
    fn every_member_of_a_btrfs_pool_counts_as_its_disk() {
        let listed = "/dev/sda\n/dev/sda2 pool\n/dev/sdb\n/dev/sdb1 pool\n/dev/sdc1 usb\n";
        assert_eq!(members(listed, "pool"), ["/dev/sda2", "/dev/sdb1"]);
        assert!(members(listed, "other").is_empty());
        let source = include_str!("backup.rs");
        let body = &source[source.find(&["fn disks", "_under("].concat()).unwrap()..];
        assert!(body[..body.find("\n}\n").unwrap()].contains("members(&listed, &uuid)"));
    }
    #[test]
    fn only_named_metadata_is_left_out_not_every_neko_name() {
        for name in [
            NAMES,
            ".IMG_1.jpg.neko-latest",
            "a.jpg.neko-part",
            ".neko-123-456-7",
        ] {
            assert!(metadata_name(name), "{name}");
        }
        for name in [
            ".neko-notes.txt",
            ".neko-ledger.json",
            "notes.neko-20261022T120000Z.txt",
            ".neko-1-2",
        ] {
            assert!(!metadata_name(name), "{name}");
        }
        for key in [
            ledger::LEDGER,
            ".neko-ledger.lock",
            ".neko-ledger.json.1.tmp",
            ".neko-ledger.json.unreadable-1",
        ] {
            assert!(ledger_file(key), "{key}");
        }
        assert!(!ledger_file("alice/.neko-ledger.json"));
        assert!(!ledger_file(".neko-notes.txt"));
        let root = scratch("neko-named-data");
        fs::create_dir_all(root.join("alice")).unwrap();
        for name in [
            ".neko-notes.txt",
            "alice/.neko-notes.txt",
            ".neko-ledger.lock",
            "alice/.neko-names.json",
        ] {
            fs::write(root.join(name), b"x").unwrap();
        }
        let keys: Vec<String> = tree_files(&root)
            .unwrap()
            .into_iter()
            .map(|(k, _)| k)
            .collect();
        assert_eq!(keys, vec![".neko-notes.txt", "alice/.neko-notes.txt"]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_resume_has_work_only_with_a_journal_or_a_cut_off_report() {
        let root = scratch("needs-resume");
        let (journal, report) = (root.join("resume.json"), root.join("report.json"));
        assert!(!needs_resume(&journal, &report));
        fs::write(&report, br#"{"status":"pass"}"#).unwrap();
        assert!(!needs_resume(&journal, &report));
        fs::write(&report, br#"{"status":"running"}"#).unwrap();
        assert!(needs_resume(&journal, &report));
        fs::write(&report, br#"{"status":"pass"}"#).unwrap();
        fs::write(&journal, b"{}").unwrap();
        assert!(needs_resume(&journal, &report));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_file_without_an_extension_never_takes_another_files_versions() {
        let root = scratch("ext-less-versions");
        fs::create_dir_all(&root).unwrap();
        for name in [
            "README",
            "README.md",
            "README.neko-20261020T010000Z.md",
            "README.neko-20261021T010000Z",
            "README.neko-20261022T010000Z-1",
            "notes.",
            "notes.neko-20261020T010000Z.",
        ] {
            fs::write(root.join(name), b"x").unwrap();
        }
        let names = |target: &str| {
            saved_versions(&root.join(target))
                .unwrap()
                .into_iter()
                .map(|(n, _)| n)
                .collect::<Vec<_>>()
        };
        assert_eq!(
            names("README"),
            [
                "README.neko-20261021T010000Z",
                "README.neko-20261022T010000Z-1"
            ]
        );
        assert_eq!(names("README.md"), ["README.neko-20261020T010000Z.md"]);
        assert_eq!(names("notes."), ["notes.neko-20261020T010000Z."]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_dump_dated_in_the_future_never_hides_the_fresh_one() {
        let now = 1_792_900_000.0; // 2026-10-25
        let names = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        let (believable, future) = believable_dumps(
            names(&[
                "immich-20261018T021500Z.sql",
                "immich-20300101T021500Z.sql",
                "immich-20261025T021500Z.sql",
            ]),
            now,
        );
        assert_eq!(
            believable,
            ["immich-20261025T021500Z.sql", "immich-20261018T021500Z.sql"]
        );
        assert_eq!(future, ["immich-20300101T021500Z.sql"]);
        // Only a future-dated one: it is used, and flagged by its date.
        let (believable, future) = believable_dumps(names(&["immich-20300101T021500Z.sql"]), now);
        assert_eq!(believable, ["immich-20300101T021500Z.sql"]);
        assert!(future.is_empty());
        // Copied end to end: the fresh dump reaches the USB drive, the 2030 one is named.
        let root = scratch("future-dump");
        let (hdd, usb) = (root.join("hdd"), root.join("usb"));
        fs::create_dir_all(&hdd).unwrap();
        fs::create_dir_all(&usb).unwrap();
        let today = chrono::Utc::now()
            .format("immich-%Y%m%dT%H%M%SZ.sql")
            .to_string();
        for name in [today.as_str(), "immich-20990101T021500Z.sql"] {
            let dump = hdd.join(name);
            fs::write(&dump, b"-- PostgreSQL database dump complete\n").unwrap();
            fs::write(
                dump_note(&dump),
                serde_json::to_vec(
                    &json!({"sha256": common::digest(&dump).unwrap(), "immich_version": "v2.1.0"}),
                )
                .unwrap(),
            )
            .unwrap();
        }
        let said = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(usb.join("immich-database").join(&today).is_file());
        assert!(!usb
            .join("immich-database/immich-20990101T021500Z.sql")
            .exists());
        assert!(
            said.contains("immich-20990101T021500Z.sql") && said.contains("dated in the future")
        );
        // Retention keeps it aside and never counts it against the real ones.
        let removed = prune_dumps(&hdd, 1, Some(&today)).unwrap();
        assert!(removed.is_empty());
        assert!(hdd.join("immich-20990101T021500Z.sql").is_file());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_nextcloud_only_run_never_needs_the_immich_database() {
        let data = crate::testkit::temp_dir().join(format!("neko-wants-db-{}", std::process::id()));
        fs::create_dir_all(data.join("compose/immich")).unwrap();
        // Immich switched off keeps its Compose file: no photos selected, no database.
        fs::write(data.join("compose/immich/compose.yaml"), "services: {}\n").unwrap();
        assert!(!wants_database(false, &data));
        assert!(wants_database(true, &data));
        fs::remove_file(data.join("compose/immich/compose.yaml")).unwrap();
        assert!(!wants_database(true, &data));
        fs::remove_dir_all(&data).unwrap();
    }
    #[test]
    fn a_drive_mismatch_names_what_was_expected_and_found() {
        let data = Path::new("/srv/nekoserver");
        let wrong = identity_mismatch(
            "data_ssd",
            data,
            ("aaaa-1111", "ext4"),
            "bbbb-2222 ext4 /dev/sdc1\n",
            None,
        );
        assert_eq!(
            wrong,
            "Drive check failed: /srv/nekoserver should be the apps drive (UUID aaaa-1111, ext4). \
             Linux shows another drive there (bbbb-2222 ext4 /dev/sdc1). If you replaced the \
             drive, run setup again so that NekoServer uses the new one: sudo bash install.sh"
        );
        let media = Path::new("/mnt/nekoserver-media");
        assert!(
            identity_mismatch("media_hdd", media, ("cccc", "xfs"), "", None)
                == "Drive check failed: the media drive (UUID cccc, xfs) is not connected. Linux shows no drive at /mnt/nekoserver-media"
        );
        // Not every other drive is the HDD: the USB backup and a drive of its own.
        let extra = Path::new("/mnt/nekoserver-drives/d3");
        assert!(
            identity_mismatch("d3", extra, ("dddd", "ext4"), "", None).starts_with(
                "Drive check failed: the Extra drive d3 (UUID dddd, ext4) is not connected"
            )
        );
        let usb = Path::new("/mnt/nekoserver-photos");
        assert!(identity_mismatch("usb", usb, ("eeee", "ext4"), "", None)
            .contains("the USB backup drive (UUID eeee"));
    }
    /// Each wrong drive gets advice that fits: the SSD mounted at the HDD's folder is not told
    /// "If the drive was replaced, run install.sh"; the USB drive given the HDD's filesystem
    /// is not told "The SSD and the HDD must be two different filesystems"; the exFAT USB
    /// drive mounted through FUSE (fuseblk) is not told to run install.sh either.
    #[test]
    fn a_drive_out_of_its_place_or_mounted_through_fuse_is_said_so() {
        let cfg = json!({"storage": {
            "data_ssd": {"uuid": "aaaa-1111", "fstype": "ext4"},
            "media_hdd": {"uuid": "bbbb-2222", "fstype": "xfs"}},
            "photos": {"external_backup_uuid": "CCCC-3333"}});
        let media = Path::new("/mnt/nekoserver-media");
        let said = drive_check(&cfg, "media_hdd", media, "aaaa-1111 ext4 /dev/sdb1")
            .unwrap_err()
            .to_string();
        assert!(
            said.contains("Linux shows the apps drive there instead (aaaa-1111 ext4 /dev/sdb1)"),
            "{said}"
        );
        assert!(said.contains("sudo umount /mnt/nekoserver-media"), "{said}");
        assert!(!said.contains("replaced"), "{said}");
        assert_eq!(drive_with_uuid(&cfg, "CCCC-3333").as_deref(), Some("usb"));
        assert_eq!(drive_with_uuid(&cfg, "dddd"), None);
        // The USB drive's filesystem through FUSE.
        let usb = json!({"storage": {"usb": {"uuid": "CCCC-3333", "fstype": "exfat"}}});
        let at = Path::new("/mnt/nekoserver-photos");
        let said = drive_check(&usb, "usb", at, "CCCC-3333 fuseblk /dev/loop2")
            .unwrap_err()
            .to_string();
        assert!(said.contains("exfat-fuse"), "{said}");
        assert!(
            said.contains("sudo umount /mnt/nekoserver-photos"),
            "{said}"
        );
        assert!(!said.contains("install.sh"), "{said}");
        // Two drives that are one filesystem are named.
        let said = one_filesystem("media_hdd", "usb", "bbbb-2222");
        assert!(
            said.starts_with("The media drive and the USB backup drive are the same filesystem"),
            "{said}"
        );
        // The weekly copy mounts an exFAT drive with Linux's own driver, never a FUSE helper.
        assert_eq!(exfat_mount_arguments(), ["-i", "-t", "exfat"]);
    }
    #[test]
    fn a_read_only_usb_mount_is_told_apart() {
        // The recovery menu's mount while it reads a backup, and the weekly copy's own.
        assert!(read_only("ro,nosuid,nodev,noexec,relatime"));
        assert!(!read_only("rw,nosuid,nodev,relatime"));
        assert!(!read_only("rw,errors=remount-ro"));
    }
    #[test]
    fn a_cut_off_backup_says_why() {
        let dir =
            crate::testkit::temp_dir().join(format!("neko-interrupted-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let report = dir.join("applications.json");
        fs::write(
            &report,
            r#"{"job":"applications","status":"running","started_at":1}"#,
        )
        .unwrap();
        mark_interrupted(&report, INTERRUPTED).unwrap();
        let row: Value = serde_json::from_str(&fs::read_to_string(&report).unwrap()).unwrap();
        assert_eq!(row["status"], "fail");
        assert_eq!(row["reason"], INTERRUPTED);
        // A finished report is left as it is.
        fs::write(&report, r#"{"job":"applications","status":"pass"}"#).unwrap();
        mark_interrupted(&report, INTERRUPTED).unwrap();
        assert!(fs::read_to_string(&report).unwrap().contains("\"pass\""));
        let _ = fs::remove_dir_all(dir);
    }
    #[test]
    fn a_btrfs_subvolume_is_part_of_the_drive_identity() {
        assert_eq!(subvolume_of("/dev/sdb1[/@data]"), "/@data");
        assert_eq!(subvolume_of("/dev/sdb1[/]"), "");
        assert_eq!(subvolume_of("/dev/sdb1"), "");
        assert_eq!(subvolume_of("/dev/sdb1[/@data/]"), "/@data");
    }
    #[test]
    fn a_missing_nextcloud_folder_makes_the_backup_incomplete() {
        assert!(incomplete(None, None, None, None, None).is_none());
        let partial = incomplete(None, None, Some(CLOUD_MISSING.into()), None, None).unwrap();
        assert_eq!(partial["source"], CLOUD_MISSING);
        assert_eq!(partial["reason"], "The weekly USB copy is incomplete");
    }
    #[test]
    fn exfat_usb_drives_are_mounted_for_root_only() {
        assert_eq!(usb_mount_options("ext4"), "rw,nosuid,nodev");
        let exfat = usb_mount_options("exfat");
        assert!(
            exfat.contains("fmask=0177") && exfat.contains("dmask=0077") && exfat.contains("uid=0")
        );
        assert!(private_options(&exfat, "exfat"));
        // What the kernel shows for an exFAT drive mounted with default (readable) masks.
        assert!(!private_options(
            "rw,nosuid,nodev,relatime,uid=0,gid=0,fmask=0022,dmask=0022,iocharset=utf8",
            "exfat"
        ));
        assert!(!private_options(
            "rw,relatime,uid=1000,gid=1000,fmask=0177,dmask=0077",
            "exfat"
        ));
        assert!(!private_options("rw,relatime", "exfat"));
        assert!(private_options("rw,relatime", "ext4"));
    }
    /// With the Music group's own drive away, the apps of the other groups
    /// are brought back all the same; its own apps' settings are never read from the
    /// empty folder left in its place, and with the drive here they must be on it.
    #[test]
    fn an_app_installed_on_a_drive_that_is_away_does_not_hold_the_others() {
        let data = scratch("installed-away");
        fs::create_dir_all(data.join("appdata/lidarr")).unwrap(); // the empty folder left behind
        let c = json!({
            "storage": {"d3": {"uuid": "d3-uuid", "fstype": "ext4"}},
            "installed": {"lidarr": "d3"},
        });
        let said = installed_in_place(&c, &data, &[]).unwrap_err().to_string();
        assert!(
            said.contains("Lidarr is installed on another drive"),
            "{said}"
        );
        assert!(installed_in_place(&c, &data, &["d3".to_string()]).is_ok());
        // Another drive away is no reason to pass: lidarr's own drive is checked.
        assert!(installed_in_place(&c, &data, &["d4".to_string()]).is_err());
    }
    /// One drive for the apps, the media and the backups, chosen on
    /// purpose, passes the drive check; any other pair of drives with one UUID does not.
    #[test]
    fn two_roles_may_be_one_filesystem_only_on_purpose() {
        let role = |folder: &str, kept: &str| json!({"uuid": "one-1", "fstype": "ext4", "folder": folder, "subvolume": kept});
        let one = json!({"storage": {
            "data_ssd": role("/mnt/nekoserver-drives/one/nekoserver/apps", "/nekoserver/apps"),
            "media_hdd": role("/mnt/nekoserver-drives/one/nekoserver/media", "/nekoserver/media")}});
        let system = json!({"storage": {
            "data_ssd": role("/var/lib/nekoserver/apps", "/var/lib/nekoserver/apps"),
            "media_hdd": role("/var/lib/nekoserver/media", "/var/lib/nekoserver/media")}});
        // Two drives (a copy of one carries its UUID): no folders kept, so never one filesystem.
        let two = json!({"storage": {"data_ssd": {"uuid": "one-1", "fstype": "ext4"},
            "media_hdd": {"uuid": "one-1", "fstype": "ext4"}}});
        for cfg in [&one, &system] {
            assert!(may_share(cfg, "data_ssd", "media_hdd"));
            assert!(may_share(cfg, "media_hdd", "data_ssd"));
            // The USB drive, or a drive something else is placed on, is a drive of its own.
            assert!(!may_share(cfg, "data_ssd", "usb"));
            assert!(!may_share(cfg, "media_hdd", "d3"));
            assert!(!may_share(cfg, "data_ssd", "data_ssd"));
        }
        assert!(!may_share(&two, "data_ssd", "media_hdd"));
        // Each role is still told apart by its folder: the apps' folder mounted at the
        // media's place is refused by the drive check itself.
        let wrong = drive_check(
            &one,
            "media_hdd",
            Path::new("/mnt/nekoserver-media"),
            "one-1 ext4 /dev/sdc[/nekoserver/apps]",
        );
        assert!(wrong.is_err());
        let right = drive_check(
            &one,
            "media_hdd",
            Path::new("/mnt/nekoserver-media"),
            "one-1 ext4 /dev/sdc[/nekoserver/media]",
        );
        assert_eq!(right.unwrap(), "one-1");
    }
    fn scratch(name: &str) -> PathBuf {
        let root =
            crate::testkit::temp_dir().join(format!("neko-backup-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        root
    }
    fn write(path: &Path, body: &[u8]) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, body).unwrap();
    }
    /// Save `src` into the backup tree `root` under `key` the way the archive job does:
    /// verified copy, checksum recorded in the tree's ledger.
    fn keep(src: &Path, root: &Path, key: &str) {
        let mut ledger = Ledger::open(root).unwrap();
        let kept = kept_copy(src, &root.join(key), true, 0o600, Check::Quick, None).unwrap();
        record_kept(&mut ledger, root, &kept, &mut Integrity::default()).unwrap();
        ledger.save().unwrap();
    }
    fn names(dir: &Path) -> Vec<String> {
        let mut v: Vec<String> = fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .collect();
        v.sort();
        v
    }
    #[test]
    fn existing_copies_are_skipped_without_reading_them() {
        let root = scratch("skip");
        let (src, dst) = (root.join("src/a.jpg"), root.join("dst/a.jpg"));
        write(&src, b"photo");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::New
        );
        // Unreadable copy: a re-read would fail, so Same proves it was not read.
        fs::set_permissions(&dst, fs::Permissions::from_mode(0o000)).unwrap();
        if fs::File::open(&dst).is_err() {
            assert_eq!(
                add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
                Added::Same
            );
        }
        fs::set_permissions(&dst, fs::Permissions::from_mode(0o644)).unwrap();
        // Same size but changed after the copy: checked by content, kept as a version.
        thread::sleep(Duration::from_millis(20));
        write(&src, b"PHOTO");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::Version
        );
        assert_eq!(fs::read(&dst).unwrap(), b"photo");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::Same
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn replaced_file_with_preserved_timestamp_is_still_backed_up() {
        // The guarded case: AAAA backed up, then replaced by BBBB with the old timestamp.
        let root = scratch("same-time");
        let (src, dst) = (root.join("src/a.jpg"), root.join("dst/a.jpg"));
        write(&src, b"AAAA");
        let old_time = fs::metadata(&src).unwrap().modified().unwrap();
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::New
        );
        thread::sleep(Duration::from_millis(20));
        write(&src, b"BBBB");
        fs::File::options()
            .write(true)
            .open(&src)
            .unwrap()
            .set_modified(old_time)
            .unwrap();
        assert_eq!(fs::metadata(&src).unwrap().modified().unwrap(), old_time);
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::Version
        );
        let kept: Vec<Vec<u8>> = fs::read_dir(root.join("dst"))
            .unwrap()
            .map(|e| fs::read(e.unwrap().path()).unwrap())
            .collect();
        assert!(kept.contains(&b"AAAA".to_vec()) && kept.contains(&b"BBBB".to_vec()));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn full_check_compares_copies_the_quick_check_trusts() {
        let root = scratch("full");
        let (src, dst) = (root.join("src/a.jpg"), root.join("dst/a.jpg"));
        write(&src, b"good");
        add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap();
        // The copy itself went bad later (same size, written after the source).
        write(&dst, b"bad!");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::Same
        );
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Full).unwrap(),
            Added::Version
        );
        let _ = fs::remove_dir_all(root);
    }
    /// A monthly snapshot `run` on the HDD with a sealed password list whose archive
    /// holds `archive`; `recorded` stands in for the archive's checksum in the manifest
    /// (a damaged list).
    fn sealed_list(monthly: &Path, run: &str, archive: &[u8], recorded: Option<&str>) {
        let folder = monthly.join(run);
        write(&folder.join(SECRETS_FILES[0].1), archive);
        write(&folder.join(SECRETS_FILES[1].1), b"key");
        write(&folder.join(SECRETS_FILES[2].1), b"cert");
        let sum = |file: &str| common::digest(&folder.join(file)).unwrap();
        let manifest = json!({"format":"neko-maintenance-v1","sha256":{
            "secrets": recorded.map(str::to_string).unwrap_or_else(|| sum(SECRETS_FILES[0].1)),
            "secrets_key": sum(SECRETS_FILES[1].1), "secrets_cert": sum(SECRETS_FILES[2].1)}});
        write(
            &folder.join("manifest.json"),
            manifest.to_string().as_bytes(),
        );
    }
    #[test]
    fn the_password_list_goes_to_the_usb_drive_from_the_newest_sealed_snapshot() {
        let root = scratch("usb-passwords");
        let (monthly, usb) = (root.join("backups/monthly"), root.join("usb"));
        // A snapshot made without a backup key (no list), one damaged, and the newest.
        let sealed = |run: &str, archive: &[u8], recorded: Option<&str>| {
            sealed_list(&monthly, run, archive, recorded)
        };
        write(
            &monthly.join("100-1/manifest.json"),
            br#"{"format":"neko-maintenance-v1","sha256":{}}"#,
        );
        // Before any list (the first weeks): said, so the copy is incomplete.
        let none = copy_newest_secrets(std::slice::from_ref(&monthly), &usb).unwrap();
        assert_eq!(none.as_deref(), Some(NO_PASSWORD_LIST));
        sealed("200-1", b"older archive", None);
        sealed("300-1", b"newest archive", None);
        assert!(copy_newest_secrets(std::slice::from_ref(&monthly), &usb)
            .unwrap()
            .is_none());
        let copied = usb.join(USB_PASSWORDS).join("300-1");
        assert_eq!(
            fs::read(copied.join(SECRETS_FILES[0].1)).unwrap(),
            b"newest archive"
        );
        assert!(copied.join("manifest.json").is_file());
        assert!(
            !usb.join(USB_PASSWORDS).join("200-1").exists(),
            "only the newest list is copied"
        );
        // A damaged newest list is passed over and named; the newest sound one (300-1,
        // already there) is the USB drive's copy.
        sealed("400-1", b"changed", Some("0".repeat(64).as_str()));
        let said = copy_newest_secrets(std::slice::from_ref(&monthly), &usb)
            .unwrap()
            .unwrap();
        assert!(said.contains("(400-1) failed its file check"), "{said}");
        assert!(said.contains("The older list 300-1 was copied"), "{said}");
        assert!(copied.join(SECRETS_FILES[0].1).is_file());
        assert!(!usb.join(USB_PASSWORDS).join("400-1").exists());
        // Only the newest USB_PASSWORD_LISTS lists are kept on the drive.
        for run in ["500-1", "600-1", "700-1"] {
            sealed(run, run.as_bytes(), None);
            copy_newest_secrets(std::slice::from_ref(&monthly), &usb).unwrap();
        }
        let kept: Vec<String> = snapshot_folders(&usb.join(USB_PASSWORDS))
            .into_iter()
            .map(|(_, p)| p.file_name().unwrap().to_string_lossy().to_string())
            .collect();
        assert_eq!(kept, ["500-1", "600-1", "700-1"]);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_damaged_newest_password_list_is_passed_over_for_the_newest_sound_one() {
        let root = scratch("usb-passwords-fallback");
        let (monthly, usb) = (root.join("backups/monthly"), root.join("usb"));
        let copied = usb.join(USB_PASSWORDS);
        sealed_list(&monthly, "200-1", b"older list", None);
        sealed_list(
            &monthly,
            "300-1",
            b"newest list",
            Some("0".repeat(64).as_str()),
        );
        // The newest list is damaged: the older sound one goes to the USB drive, and the
        // report names the damaged one and the one that went in its place.
        let said = copy_newest_secrets(std::slice::from_ref(&monthly), &usb)
            .unwrap()
            .unwrap();
        assert_eq!(
            fs::read(copied.join("200-1").join(SECRETS_FILES[0].1)).unwrap(),
            b"older list"
        );
        assert!(!copied.join("300-1").exists());
        assert!(
            said.starts_with(
                "The newest password list on the media drive (300-1) failed its file check and was left out"
            ),
            "{said}"
        );
        assert!(
            said.contains("The older list 200-1 was copied to the USB backup drive instead"),
            "{said}"
        );
        // Every list damaged: nothing is copied, and each one is named.
        fs::remove_dir_all(&usb).unwrap();
        sealed_list(
            &monthly,
            "200-1",
            b"older list",
            Some("1".repeat(64).as_str()),
        );
        let said = copy_newest_secrets(std::slice::from_ref(&monthly), &usb)
            .unwrap()
            .unwrap();
        assert!(
            said.starts_with("The newest password list on the media drive (300-1) is damaged"),
            "{said}"
        );
        assert!(
            said.contains("(200-1)") && said.contains("sudo bash install.sh"),
            "{said}"
        );
        assert!(!usb.exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_damaged_copy_already_on_the_usb_drive_is_copied_over() {
        // Every other test starts from a USB drive with no copy of the run yet; this one
        // checks a copy that went bad on the drive.
        let root = scratch("usb-passwords-damaged-copy");
        let (monthly, usb) = (root.join("backups/monthly"), root.join("usb"));
        sealed_list(&monthly, "300-1", b"newest archive", None);
        assert!(copy_newest_secrets(std::slice::from_ref(&monthly), &usb)
            .unwrap()
            .is_none());
        let copied = usb.join(USB_PASSWORDS).join("300-1");
        let manifest = common::json(&copied.join("manifest.json"), 2_000_000);
        let (key, file) = SECRETS_FILES[0];
        // The copy on the USB drive goes bad (the HDD's list is still sound).
        write(&copied.join(file), b"damaged on the drive");
        assert!(copy_newest_secrets(std::slice::from_ref(&monthly), &usb)
            .unwrap()
            .is_none());
        assert_eq!(
            common::digest(&copied.join(file)).unwrap(),
            manifest["sha256"][key].as_str().unwrap(),
            "the damaged copy on the USB backup drive is copied over"
        );
        assert_eq!(fs::read(copied.join(file)).unwrap(), b"newest archive");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_list_named_in_seconds_and_one_in_microseconds_are_compared_as_times() {
        // Setup's lists named in seconds and the monthly snapshots' in microseconds compare by
        // real time, so an old monthly list never outranks setup's newer one (and the USB
        // drive's retention never removes the new copy).
        assert_eq!(snapshot_stamp("1750000000-0"), Some(1_750_000_000_000_000));
        assert_eq!(
            snapshot_stamp("1700000000000000-4242"),
            Some(1_700_000_000_000_000)
        );
        assert!(snapshot_stamp("1750000000-0") > snapshot_stamp("1700000000000000-4242"));
        let root = scratch("usb-units");
        let usb = root.join("usb").join(USB_PASSWORDS);
        for run in [
            "1690000000000000-7",
            "1700000000000000-8",
            "1710000000000000-9",
            "1750000000-0",
        ] {
            fs::create_dir_all(usb.join(run)).unwrap();
        }
        let order: Vec<String> = snapshot_folders(&usb)
            .into_iter()
            .map(|(_, p)| p.file_name().unwrap().to_string_lossy().to_string())
            .collect();
        assert_eq!(order.last().unwrap(), "1750000000-0", "{order:?}");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_list_from_a_wrong_clock_or_cut_off_never_takes_a_good_ones_place() {
        // A list dated in the future (the clock was wrong) is not "the newest" for good, and a
        // list cut off before its manifest never takes one of the kept places.
        let ahead = ((common::now() + 30.0 * 86400.0) * 1e6) as u64;
        let now = (common::now() * 1e6) as u64;
        assert!(list_age(&format!("{ahead}-1")) < list_age(&format!("{now}-0")));
        let root = scratch("lists-kept");
        let lists = root.join("lists");
        for (run, complete) in [
            (format!("{}-0", now - 3_000_000), true),
            (format!("{}-0", now - 2_000_000), true),
            (format!("{}-0", now - 1_000_000), true),
            (format!("{now}-0"), false),
        ] {
            fs::create_dir_all(lists.join(&run)).unwrap();
            if complete {
                fs::write(lists.join(&run).join("manifest.json"), b"{}").unwrap();
            }
        }
        keep_newest_lists(&lists, 3).unwrap();
        let kept: Vec<String> = snapshot_folders(&lists)
            .into_iter()
            .map(|(_, p)| p.file_name().unwrap().to_string_lossy().to_string())
            .collect();
        assert_eq!(kept.len(), 3, "{kept:?}");
        assert!(
            !kept.contains(&format!("{now}-0")),
            "the cut-off one goes, not a good one"
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_full_drive_makes_room_for_a_database_copy_or_leaves_it_out() {
        let full = || Err(std::io::Error::from_raw_os_error(libc::ENOSPC).into());
        // Room made by removing older copies: the copy is tried again and lands.
        let made = std::cell::Cell::new(false);
        let copy = || if made.get() { Ok(true) } else { full() };
        assert!(copied_making_room(copy, || Ok(vec![made.replace(true).to_string()])).unwrap());
        // Still no room: the copy is left out, and the job goes on.
        assert!(!copied_making_room(full, || Ok(vec![])).unwrap());
        // Any other failure still stops the job.
        let broken = || Err(Error::new("Copy verification failed"));
        assert!(copied_making_room(broken, || Ok(vec![])).is_err());
    }
    fn dump_name(days_ago: f64) -> String {
        let t = chrono::DateTime::from_timestamp((common::now() - days_ago * 86400.0) as i64, 0)
            .unwrap();
        format!("immich-{}.sql", t.format("%Y%m%dT%H%M%SZ"))
    }
    #[test]
    fn usb_gets_the_newest_database_copy_with_the_version_that_made_it() {
        let root = scratch("usb-db");
        let (hdd, usb, env) = (root.join("hdd"), root.join("usb"), root.join(".env"));
        let problem = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(problem.contains("No Immich database copy"), "{problem}");
        write(&env, b"IMMICH_VERSION=v2.1.0\nDB_PASSWORD=secret123\n");
        let mut made = vec![];
        for days_ago in (0..6).rev() {
            let name = dump_name(days_ago as f64 + 0.5);
            write(&hdd.join(&name), format!("dump {days_ago}").as_bytes());
            describe_dump(&hdd.join(&name), &env).unwrap();
            assert_eq!(copy_newest_dump(&hdd, &usb).unwrap(), None);
            made.push(name);
        }
        let folder = usb.join("immich-database");
        let mut expected: Vec<String> = made[2..]
            .iter()
            .flat_map(|n| [n.clone(), format!("{n}.json")])
            .collect();
        expected.insert(0, "IMMICH-VERSION.txt".into());
        assert_eq!(names(&folder), expected);
        // Immich was upgraded but the newest copy was made by v2.1.0: the note says so.
        write(&env, b"IMMICH_VERSION=v2.2.0\nDB_PASSWORD=secret123\n");
        copy_newest_dump(&hdd, &usb).unwrap();
        let note = fs::read_to_string(folder.join("IMMICH-VERSION.txt")).unwrap();
        assert!(note.contains("v2.1.0") && !note.contains("v2.2.0") && !note.contains("secret123"));
        // A damaged USB copy is replaced from the checked HDD copy.
        let newest = made.last().unwrap();
        fs::write(folder.join(newest), b"bit rot").unwrap();
        assert_eq!(copy_newest_dump(&hdd, &usb).unwrap(), None);
        assert_eq!(fs::read(folder.join(newest)).unwrap(), b"dump 0");
        // A damaged HDD copy is never copied: the newest sound one goes instead, the
        // damaged one is named, and the run is incomplete.
        fs::write(hdd.join(newest), b"bit rot").unwrap();
        let problem = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(
            problem.contains(&format!("({newest}) failed its file check")),
            "{problem}"
        );
        assert!(problem.contains(&made[4]), "{problem}");
        assert_eq!(fs::read(folder.join(newest)).unwrap(), b"dump 0");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_damaged_newest_database_copy_is_passed_over_for_the_newest_sound_one() {
        let root = scratch("usb-db-fallback");
        let (hdd, usb, env) = (root.join("hdd"), root.join("usb"), root.join(".env"));
        write(&env, b"IMMICH_VERSION=v2.1.0\n");
        let (older, newest) = (dump_name(1.5), dump_name(0.5));
        for (name, body) in [(&older, "older dump"), (&newest, "newest dump")] {
            write(&hdd.join(name), body.as_bytes());
            describe_dump(&hdd.join(name), &env).unwrap();
        }
        let folder = usb.join("immich-database");
        // The newest copy is sound: it goes to the USB drive.
        assert_eq!(copy_newest_dump(&hdd, &usb).unwrap(), None);
        assert_eq!(fs::read(folder.join(&newest)).unwrap(), b"newest dump");
        assert!(!folder.join(&older).exists());
        // Bit rot on the HDD's newest copy: the older sound one is copied instead, and
        // the report names the damaged one and the one that went in its place.
        fs::write(hdd.join(&newest), b"bit rot").unwrap();
        let said = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert_eq!(fs::read(folder.join(&older)).unwrap(), b"older dump");
        assert!(
            said.contains(&format!(
                "The newest Immich database copy ({newest}) failed its file check and was left out"
            )),
            "{said}"
        );
        assert!(
            said.contains(&format!("The older copy {older} was copied instead")),
            "{said}"
        );
        let version = fs::read_to_string(folder.join("IMMICH-VERSION.txt")).unwrap();
        assert!(version.contains(&older), "{version}");
        // Every copy damaged: nothing is copied, and each one is named.
        fs::write(hdd.join(&older), b"bit rot too").unwrap();
        fs::remove_file(folder.join(&older)).unwrap();
        let said = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(
            said.starts_with(&format!(
                "The newest Immich database copy ({newest}) is damaged, because it doesn't match its checksum, so it was not copied"
            )),
            "{said}"
        );
        assert!(said.contains(&older), "{said}");
        assert!(!folder.join(&older).exists());
        assert_eq!(fs::read(folder.join(&newest)).unwrap(), b"newest dump");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_stale_or_unrecorded_database_copy_makes_the_usb_backup_incomplete() {
        let root = scratch("usb-db-stale");
        let (hdd, usb, env) = (root.join("hdd"), root.join("usb"), root.join(".env"));
        write(&env, b"IMMICH_VERSION=v2.1.0\n");
        let old = dump_name(10.0);
        write(&hdd.join(&old), b"old dump");
        describe_dump(&hdd.join(&old), &env).unwrap();
        let problem = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(problem.contains("10 days old"), "{problem}");
        let legacy = dump_name(1.0);
        write(&hdd.join(&legacy), b"made by an older release");
        let problem = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(
            problem.contains("doesn't say which Immich version"),
            "{problem}"
        );
        let report = incomplete(None, Some(problem), None, None, None).unwrap();
        assert!(report["database"]
            .as_str()
            .unwrap()
            .contains("doesn't say which Immich version"));
        assert_eq!(incomplete(None, None, None, None, None), None);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn disks_are_found_through_partitions_and_encryption() {
        // lsblk -s lists a device and what it sits on, down to the physical disk.
        let usb = parse_disks("sdc1 part\nsdc disk\n");
        let media = parse_disks("luks-1 crypt\nsdb2 part\nsdb disk\n");
        let same = parse_disks("sdb3 part\nsdb disk\n");
        assert_eq!(usb.iter().collect::<Vec<_>>(), ["sdc"]);
        assert!(usb.is_disjoint(&media));
        assert!(!same.is_disjoint(&media));
    }
    #[test]
    fn nothing_is_locked_or_resumed_on_the_wrong_drives() {
        // app-resume, host-resume and the backups call coordinate() before they restart
        // anything; drives that do not match the settings stop them right there.
        let root = scratch("coordinate");
        let (data, media) = (root.join("ssd"), root.join("hdd"));
        fs::create_dir_all(&data).unwrap();
        fs::create_dir_all(&media).unwrap();
        let cfg = root.join("guard.json");
        write(
            &cfg,
            serde_json::to_string(&json!({"data_mount": data, "media_mount": media,
                "storage": {"data_ssd": {"uuid": "aaaa-1111", "fstype": "ext4"},
                            "media_hdd": {"uuid": "bbbb-2222", "fstype": "ext4"}}}))
            .unwrap()
            .as_bytes(),
        );
        let error = coordinate(&cfg, &data, &media).unwrap_err().to_string();
        assert!(error.starts_with("Drive check failed"), "{error}");
        // Immich's resume checks only the SSD, but that one just as strictly.
        let error = coordinate_data(&cfg, &data).unwrap_err().to_string();
        assert!(
            error.contains("the apps drive (UUID aaaa-1111, ext4) is not connected"),
            "{error}"
        );
        assert!(!data.join("installer/recovery.lock").exists());
        let _ = fs::remove_dir_all(root);
    }
    /// With two LUNs of one filesystem UUID, the UUID's link names only one of them: the
    /// weekly copy mounts the device it checked, never by "UUID=" (or one mounted by hand),
    /// which could be the copy.
    /// A frozen mount at the drive's folder (an exFAT FUSE mount standing in for a NAS folder
    /// whose NAS went away) must not hang the weekly copy before its report says anything.
    /// With Immich stopped (a stand-in Docker), the database copy's failure says why, not
    /// only "Database dump failed or too small".
    #[test]
    fn a_failed_database_copy_says_what_docker_said_and_what_to_do() {
        let mut child = Command::new("sh")
            .args([
                "-c",
                "echo progress >&2; echo 'service \"database\" is not running' >&2; exit 1",
            ])
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let errors = last_line_of(child.stderr.take().unwrap());
        assert!(!child.wait().unwrap().success());
        let said = dump_failed("immich", &errors.join().unwrap());
        assert!(
            said.starts_with(
                "The Immich database copy failed or came out too small (service \"database\" is not running). It needs Immich running"
            ),
            "{said}"
        );
        // However long what Docker said, the advice survives the reports' cut.
        let long = dump_failed("nextcloud", &"x".repeat(500));
        assert!(common::sanitize(&long).ends_with("The next backup makes the copy"));
        assert!(dump_failed("immich", "")
            .starts_with("The Immich database copy failed or came out too small. It"));
    }
    #[test]
    fn a_usb_folder_that_does_not_answer_is_said_before_anything_looks_at_it() {
        let run = UsbRun {
            cfg: PathBuf::from("/etc/neko.json"),
            data: PathBuf::from("/srv/nekoserver"),
            media: PathBuf::from("/mnt/media"),
            dest: PathBuf::from("/mnt/nekoserver-usb"),
            uuid: "u1".into(),
            fstype: "nfs4".into(),
            check: Check::Quick,
            source: Some(PathBuf::from("/mnt/media/photos/archive")),
            cloud: None,
            weekly: true,
            export: Some("nas:/backup".into()),
        };
        let said = run
            .answering_with(true, &|_| false)
            .unwrap_err()
            .to_string();
        assert!(said.contains("/mnt/nekoserver-usb is not responding"));
        assert!(said.ends_with("The copy runs again next week"), "{said}");
        assert!(common::sanitize(&said).len() < 300, "{said}");
        assert!(run.answering_with(true, &|_| true).is_ok());
        // Nothing mounted there: nothing to ask (mounting comes later).
        assert!(run.answering_with(false, &|_| panic!("not asked")).is_ok());
        // Asked before the first look at the folder (admissible's overlap check), and its
        // failure is reported as the job's.
        let source = include_str!("backup.rs");
        let start = source.find("fn usb_copy(a: &Args").unwrap();
        let body = &source[start..start + source[start..].find("\n}\n").unwrap()];
        let asked = body.find("run.answering()").expect("asked");
        assert!(asked < body.find("run.admissible()").unwrap());
        assert!(body[asked..].starts_with(
            "run.answering() {\n        return execute_keeping(Some(&run.data), \"external\""
        ));
    }
    /// The weekly copy with the USB drive unplugged part-way: a step that fails once the
    /// drive is gone says so in words, and the unmount of a drive no longer mounted adds no
    /// "umount ... not mounted" to the reason.
    #[test]
    fn a_usb_drive_unplugged_mid_copy_is_said_as_gone_without_an_unmount_error() {
        let source = include_str!("backup.rs");
        let part = |entry: &str| {
            let start = source.find(entry).unwrap();
            &source[start..start + source[start..].find("\n}\n").unwrap()]
        };
        let copy = part("fn copy_to_usb(run: &UsbRun)");
        let held = copy.find("let usb = common::expect_drive(dest)?;").unwrap();
        assert!(copy[held..]
            .starts_with("let usb = common::expect_drive(dest)?;\n    usb.unless_gone((|| {"));
        assert!(copy.ends_with("copy_onto_usb(run)\n    })())"), "{copy}");
        assert!(part("fn usb_copy(a: &Args")
            .contains("if mounted_here && common::mounted(&run.dest) {"));
    }
    /// The USB drive drops out just after the copy checked it was mounted and before it held
    /// the drive: the hold must not take the system disk's empty folder for the drive, or
    /// every photo would be copied onto the system disk.
    #[test]
    fn the_usb_drive_is_held_before_it_is_checked() {
        let source = include_str!("backup.rs");
        let start = source.find("fn copy_to_usb(run: &UsbRun)").unwrap();
        let copy = &source[start..start + source[start..].find("\n}\n").unwrap()];
        let held = copy.find("common::expect_drive(dest)?").unwrap();
        for check in [
            "run.still()?",
            "require_private_mount(dest",
            "run.drives()?",
        ] {
            assert!(held < copy.find(check).unwrap(), "{check}");
        }
    }
    #[test]
    fn the_usb_drive_checked_on_a_nas_is_the_device_mounted() {
        let source = include_str!("backup.rs");
        let body = |entry: &str| {
            let body = &source[source.find(entry).unwrap()..];
            body[..body.find("\n    }\n").unwrap()].to_string()
        };
        let mount = body("    fn mount(&self) -> Result<()> {");
        assert!(!mount.contains("UUID={}"), "{mount}");
        assert!(
            mount.find("self.same_nas_disk(&device)").unwrap()
                < mount.find("vec![\"mount\"]").unwrap()
        );
        // An exFAT drive the desktop mounted is unmounted there first: Linux would
        // otherwise reuse that mount, which other accounts can read.
        assert!(
            mount.find("\"--source\", &device").unwrap()
                < mount.find("exfat_mount_arguments()").unwrap()
        );
        let ready = body("    fn usb_ready(&self) -> Result<bool> {");
        let mounted = ready
            .find("findmnt(\"SOURCE\"")
            .expect("the mounted device is looked at");
        assert!(mounted < ready.find("self.same_nas_disk(").unwrap());
    }
    #[test]
    fn services_are_resumed_only_after_the_drives_and_the_lock_are_checked() {
        for (file, source) in [
            ("app_snapshot.rs", include_str!("app_snapshot.rs")),
            ("host_snapshot.rs", include_str!("host_snapshot.rs")),
        ] {
            for entry in ["pub fn resume_command(", "pub fn run("] {
                let body = &source[source.find(entry).unwrap()..];
                let body = &body[..body.find("\n}\n").unwrap()];
                let checked = body.find("backup::coordinate(").expect(file);
                let resumed = body.find("resume()").expect(file);
                assert!(checked < resumed, "{file} {entry}");
            }
        }
        // Nextcloud, paused by the nightly backup, is started again under the
        // same lock, and an app the resume could not start still fails the resume.
        let source = include_str!("app_snapshot.rs");
        let body = &source[source.find("pub fn resume_command(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        let checked = body.find("backup::coordinate(").unwrap();
        assert!(checked < body.find("backup::resume_cloud_held(").unwrap());
        assert!(body.contains("common::first_error(apps, cloud)?;"));
    }
    #[test]
    fn a_clock_jump_never_deletes_the_copy_just_made_or_hides_a_stale_one() {
        let root = scratch("clock-jump");
        // After the clock jumped back, today's copy sorts before last week's.
        for name in [
            "immich-20261001T000000Z.sql",
            "immich-20261008T000000Z.sql",
            "immich-20261015T000000Z.sql",
            "immich-20250101T000000Z.sql",
        ] {
            write(&root.join(name), b"dump");
        }
        let removed = prune_dumps(&root, 2, Some("immich-20250101T000000Z.sql")).unwrap();
        assert_eq!(
            removed,
            ["immich-20261001T000000Z.sql", "immich-20261008T000000Z.sql"]
        );
        assert!(root.join("immich-20250101T000000Z.sql").is_file());
        // A copy dated in the future is not taken as fresh.
        let (hdd, usb, env) = (root.join("hdd"), root.join("usb"), root.join(".env"));
        write(&env, b"IMMICH_VERSION=v2.1.0\n");
        let future = dump_name(-3.0);
        write(&hdd.join(&future), b"dump");
        describe_dump(&hdd.join(&future), &env).unwrap();
        let problem = copy_newest_dump(&hdd, &usb).unwrap().unwrap();
        assert!(problem.contains("dated in the future"), "{problem}");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_cut_off_database_dump_is_recognised() {
        let root = scratch("dump-end");
        write(
            &root.join("whole.sql"),
            b"CREATE TABLE a();\n--\n-- PostgreSQL database dump complete\n--\n",
        );
        write(
            &root.join("cut.sql"),
            b"CREATE TABLE a();\nINSERT INTO a VALUES",
        );
        assert!(dump_complete(&root.join("whole.sql")).unwrap());
        assert!(!dump_complete(&root.join("cut.sql")).unwrap());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_copy_is_published_only_when_stream_disk_and_source_checksums_agree() {
        let root = scratch("three-hash");
        let (src, dst) = (root.join("a.mov"), root.join("out/a.mov"));
        write(&src, b"original video");
        let landed = copy_verified(&src, &dst, true, 0o600).unwrap().unwrap();
        assert_eq!(landed, common::digest(&src).unwrap());
        assert_eq!(fs::read(&dst).unwrap(), b"original video");
        // The source is rewritten while it is being copied: nothing is published.
        let (src2, dst2) = (root.join("b.mov"), root.join("out/b.mov"));
        write(&src2, b"first take");
        let error = copy_verified_with(&src2, &dst2, true, 0o600, &|| {
            fs::write(&src2, b"second take, longer").unwrap()
        })
        .unwrap_err()
        .to_string();
        assert!(
            error.contains("changed while it was being copied"),
            "{error}"
        );
        assert!(!dst2.exists());
        assert!(!root.join("out/b.mov.neko-part").exists());
        // Same size and mtime put back: ctime still shows the edit.
        let (src3, dst3) = (root.join("c.mov"), root.join("out/c.mov"));
        write(&src3, b"AAAA");
        let error = copy_verified_with(&src3, &dst3, true, 0o600, &|| {
            let m = fs::metadata(&src3).unwrap();
            fs::write(&src3, b"BBBB").unwrap();
            let times = [
                libc::timespec {
                    tv_sec: m.atime(),
                    tv_nsec: m.atime_nsec(),
                },
                libc::timespec {
                    tv_sec: m.mtime(),
                    tv_nsec: m.mtime_nsec(),
                },
            ];
            let path = std::ffi::CString::new(src3.as_os_str().as_encoded_bytes()).unwrap();
            assert_eq!(
                unsafe { libc::utimensat(libc::AT_FDCWD, path.as_ptr(), times.as_ptr(), 0) },
                0
            );
        })
        .unwrap_err()
        .to_string();
        assert!(
            error.contains("changed while it was being copied"),
            "{error}"
        );
        assert!(!dst3.exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn hdd_usb_and_the_ledger_decide_which_copy_is_good() {
        let root = scratch("three-way");
        let (src, hdd, usb) = (root.join("src"), root.join("hdd"), root.join("usb"));
        for name in ["a", "b", "c", "d"] {
            write(&src.join(name), format!("good {name}").as_bytes());
            keep(&src.join(name), &hdd, &format!("upload/{name}.jpg"));
        }
        let (copied, report) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!((copied, report.problem("HDD archive")), (4, None));
        let recorded = |key: &str| Ledger::read(&hdd).unwrap().get(key).unwrap().sha256.clone();
        let before = recorded("upload/b.jpg");
        // Same-size damage, so only reading the files can find it.
        fs::write(usb.join("upload/a.jpg"), b"ROT? a").unwrap(); // USB wrong, HDD right
        fs::write(hdd.join("upload/b.jpg"), b"ROT? b").unwrap(); // HDD wrong, USB right
        fs::write(hdd.join("upload/c.jpg"), b"ROT1 c").unwrap(); // both wrong
        fs::write(usb.join("upload/c.jpg"), b"ROT2 c").unwrap();
        let (_, report) = mirror(&hdd, &usb, true, Check::Full).unwrap();
        // HDD matches, USB fails: the USB copy is repaired from the HDD.
        assert_eq!(report.repaired, 1);
        assert_eq!(fs::read(usb.join("upload/a.jpg")).unwrap(), b"good a");
        let kept: Vec<_> = fs::read_dir(usb.join(QUARANTINE))
            .unwrap()
            .flatten()
            .collect();
        assert_eq!(
            fs::read(kept[0].path().join("upload/a.jpg")).unwrap(),
            b"ROT? a"
        );
        // USB matches, HDD fails: the USB copy is kept, the HDD file is reported.
        assert_eq!(report.damaged, ["upload/b.jpg"]);
        assert_eq!(fs::read(usb.join("upload/b.jpg")).unwrap(), b"good b");
        // Neither matches: both kept untouched, critical.
        assert_eq!(report.both_damaged, ["upload/c.jpg"]);
        assert_eq!(fs::read(hdd.join("upload/c.jpg")).unwrap(), b"ROT1 c");
        assert_eq!(fs::read(usb.join("upload/c.jpg")).unwrap(), b"ROT2 c");
        assert!(report
            .problem("HDD archive")
            .unwrap()
            .contains("has no good copy left"));
        assert!(copy_tree(&hdd, &usb, true, Check::Full).is_err());
        // The recorded checksum never follows the damage.
        assert_eq!(recorded("upload/b.jpg"), before);
        // The USB drive carries the same ledger, published after the files.
        assert_eq!(
            Ledger::read(&usb)
                .unwrap()
                .get("upload/d.jpg")
                .unwrap()
                .sha256,
            recorded("upload/d.jpg")
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn files_without_a_checksum_stay_unverified_until_two_copies_agree() {
        let root = scratch("unverified");
        let (hdd, usb) = (root.join("hdd"), root.join("usb"));
        // Archive files from before the ledger existed.
        write(&hdd.join("upload/old.jpg"), b"old photo");
        write(&hdd.join("upload/odd.jpg"), b"hdd version");
        write(&usb.join("upload/old.jpg"), b"old photo");
        write(&usb.join("upload/odd.jpg"), b"usb version");
        let (_, report) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert!(report.unverified >= 1);
        let (_, report) = mirror(&hdd, &usb, true, Check::Full).unwrap();
        assert_eq!(report.newly_verified, 1);
        let ledger = Ledger::read(&hdd).unwrap();
        assert_eq!(ledger.get("upload/old.jpg").unwrap().how, "agreed");
        // Copies that differ with nothing recorded: neither is trusted or changed.
        assert!(ledger.get("upload/odd.jpg").is_none());
        assert_eq!(report.disagree, ["upload/odd.jpg"]);
        assert_eq!(
            fs::read(usb.join("upload/odd.jpg")).unwrap(),
            b"usb version"
        );
        assert_eq!(
            fs::read(hdd.join("upload/odd.jpg")).unwrap(),
            b"hdd version"
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_damaged_hdd_file_is_never_copied_to_the_usb_drive() {
        let root = scratch("no-spread");
        let (src, hdd, usb) = (root.join("a.jpg"), root.join("hdd"), root.join("usb"));
        write(&src, b"good");
        keep(&src, &hdd, "upload/a.jpg");
        fs::write(hdd.join("upload/a.jpg"), b"bad!").unwrap();
        let (copied, report) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(
            (copied, report.damaged.clone()),
            (0, vec!["upload/a.jpg".to_string()])
        );
        assert!(!usb.join("upload/a.jpg").exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn every_original_is_archived_whatever_its_format() {
        let root = scratch("archive-formats");
        let (library, hdd) = (root.join("library"), root.join("hdd"));
        let old = |path: &Path| {
            crate::testkit::set_times(path, 1_000_000_000);
        };
        let names = [
            "normal.jpg",
            "camera.jfif",
            "camera.jpe",
            "drawing.svg",
            "scan.jp2",
            "art.psd",
            "clip.mxf",
            "raw.cap",
            "raw.dcr",
            "photo.JPG",
            "no-extension",
        ];
        for name in names {
            let path = library.join("upload/u").join(name);
            write(&path, name.as_bytes());
            old(&path);
        }
        // Immich's folder markers too: a restore needs them, and Immich checks for them.
        for marker in ["upload/.immich", "library/.immich"] {
            write(&library.join(marker), b"");
            old(&library.join(marker));
        }
        let copied = archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        assert_eq!(copied, names.len() as u64 + 2);
        for name in names {
            assert_eq!(
                fs::read(hdd.join("upload/u").join(name)).unwrap(),
                name.as_bytes(),
                "{name}"
            );
        }
        assert!(hdd.join("upload/.immich").is_file() && hdd.join("library/.immich").is_file());
        // A symlink in Immich's folders still stops the run instead of being followed.
        std::os::unix::fs::symlink("/etc/passwd", library.join("upload/u/link.jpg")).unwrap();
        assert!(archive(&library, &hdd, true, 60, Check::Quick).is_err());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_archive_repairs_itself_from_the_immich_original_and_audits_every_file() {
        let root = scratch("archive-ledger");
        let (library, hdd) = (root.join("library"), root.join("hdd"));
        let old = |path: &Path| {
            crate::testkit::set_times(path, 1_000_000_000);
        };
        write(&library.join("upload/u/a.jpg"), b"photo a");
        write(&library.join("upload/u/b.jpg"), b"photo b");
        old(&library.join("upload/u/a.jpg"));
        old(&library.join("upload/u/b.jpg"));
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        let ledger = Ledger::read(&hdd).unwrap();
        assert_eq!(ledger.get("upload/u/a.jpg").unwrap().how, "copied");
        // Bit rot on the HDD; the Immich original still matches: repaired from it.
        fs::write(hdd.join("upload/u/a.jpg"), b"photo ?").unwrap();
        archive(&library, &hdd, true, 60, Check::Full).unwrap();
        assert_eq!(fs::read(hdd.join("upload/u/a.jpg")).unwrap(), b"photo a");
        // A file Immich no longer has: only the audit can see it, and it is reported.
        fs::remove_file(library.join("upload/u/b.jpg")).unwrap();
        fs::write(hdd.join("upload/u/b.jpg"), b"photo ?").unwrap();
        let error = archive(&library, &hdd, true, 60, Check::Full)
            .unwrap_err()
            .to_string();
        assert!(error.contains("upload/u/b.jpg"), "{error}");
        // The damaged file was never taken for an edit: no dated version was made.
        assert!(!names(&hdd.join("upload/u"))
            .iter()
            .any(|n| n.contains(".neko-2")));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_new_hdd_archive_keeps_the_usb_drives_history() {
        // After a new HDD the archive, made anew, holds Immich's marker files under their plain
        // names with their current content, while the USB drive holds their first content and
        // dated later versions. The weekly copy takes these as two histories: it must not call
        // both "disagree" and the USB's older versions "missing", and refuse week after week.
        let root = scratch("new-hdd");
        let (library, hdd, hdd2, usb) = (
            root.join("library"),
            root.join("hdd"),
            root.join("hdd2"),
            root.join("usb"),
        );
        // Written in the past, so the archive takes the files at once (it waits for files
        // changed in the last minute); each edit a little later than the one before.
        let written = |name: &str, body: &[u8], when: u64| {
            let path = library.join("upload/u").join(name);
            write(&path, body);
            crate::testkit::set_times(&path, when);
        };
        written("a.jpg", b"photo a", 1_000_000_000);
        written("note.txt", b"A", 1_000_000_000);
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        // Edited in place: the archive keeps A and adds a dated B, mirrored to the USB drive.
        written("note.txt", b"BB", 1_000_000_100);
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        let versions = |dir: &Path| {
            names(dir)
                .into_iter()
                .filter(|n| n.starts_with("note.neko-"))
                .collect::<Vec<_>>()
        };
        assert_eq!(versions(&usb.join("upload/u")).len(), 1);
        // The HDD broke. The archive on the new one begins with C under the plain name.
        written("note.txt", b"CCC", 1_000_000_200);
        archive(&library, &hdd2, true, 60, Check::Quick).unwrap();
        let (_, report) = mirror(&hdd2, &usb, true, Check::Quick).unwrap();
        assert!(
            report.disagree.is_empty()
                && report.missing.is_empty()
                && report.both_damaged.is_empty(),
            "{report:?}"
        );
        assert_eq!(
            report.usb_only, 1,
            "B's dated version is the USB backup drive's alone"
        );
        assert_eq!(fs::read(usb.join("upload/u/note.txt")).unwrap(), b"A");
        let now = versions(&usb.join("upload/u"));
        assert_eq!(now.len(), 2, "{now:?}");
        let newest = now
            .iter()
            .find(|v| fs::read(usb.join("upload/u").join(v)).unwrap() == b"CCC")
            .expect("C added as a dated version");
        assert_eq!(
            fs::read(latest_marker(&usb.join("upload/u/note.txt"))).unwrap(),
            newest.as_bytes()
        );
        // A week later: nothing to add, still nothing called damaged, and the copy runs through.
        let (_, report) = mirror(&hdd2, &usb, true, Check::Quick).unwrap();
        assert!(
            report.disagree.is_empty() && report.missing.is_empty(),
            "{report:?}"
        );
        assert_eq!(versions(&usb.join("upload/u")).len(), 2);
        copy_tree(&hdd2, &usb, true, Check::Full).unwrap();
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_verified_file_that_disappears_is_reported_not_ignored() {
        let root = scratch("missing");
        let (library, hdd, usb) = (root.join("library"), root.join("hdd"), root.join("usb"));
        write(&library.join("upload/u/a.jpg"), b"photo a");
        write(&library.join("upload/u/b.jpg"), b"photo b");
        for f in ["upload/u/a.jpg", "upload/u/b.jpg"] {
            crate::testkit::set_times(&library.join(f), 1_000_000_000);
        }
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        // The Immich original and the archive copy are both gone.
        fs::remove_file(library.join("upload/u/a.jpg")).unwrap();
        fs::remove_file(hdd.join("upload/u/a.jpg")).unwrap();
        let error = archive(&library, &hdd, true, 60, Check::Full)
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("missing") && error.contains("upload/u/a.jpg"),
            "{error}"
        );
        // Even the nightly quick run notices.
        assert!(archive(&library, &hdd, true, 60, Check::Quick).is_err());
        // The USB copy still has it: reported as missing on the HDD, USB copy kept.
        let (_, report) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(report.missing, ["upload/u/a.jpg"]);
        assert_eq!(fs::read(usb.join("upload/u/a.jpg")).unwrap(), b"photo a");
        // Gone from the USB drive too: no good copy left anywhere.
        fs::remove_file(usb.join("upload/u/a.jpg")).unwrap();
        let (_, report) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(report.both_damaged, ["upload/u/a.jpg"]);
        assert!(copy_tree(&hdd, &usb, true, Check::Quick).is_err());
        let _ = fs::remove_dir_all(root);
    }
    /// The archive moved to a bigger drive with its records: a new folder, younger than
    /// all of them. A file it loses there is still missing, never taken for the USB drive's own.
    #[test]
    fn a_file_a_moved_archive_loses_is_reported_missing() {
        let root = scratch("moved-missing");
        let (library, hdd, usb) = (root.join("library"), root.join("hdd"), root.join("usb"));
        for name in ["upload/u/a.jpg", "upload/u/b.jpg"] {
            write(&library.join(name), name.as_bytes());
            crate::testkit::set_times(&library.join(name), 1_000_000_000);
        }
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        let bigger = root.join("bigger");
        let (from, to) = (hdd.to_string_lossy(), bigger.to_string_lossy());
        assert_eq!(common::command(&["cp", "-a", &from, &to], 60).unwrap().0, 0);
        fs::remove_file(library.join("upload/u/a.jpg")).unwrap();
        fs::remove_file(bigger.join("upload/u/a.jpg")).unwrap();
        let (_, report) = archive_checked(&library, &bigger, true, 60, Check::Quick).unwrap();
        assert_eq!(report.missing, ["upload/u/a.jpg"], "{report:?}");
        let (_, report) = mirror(&bigger, &usb, true, Check::Quick).unwrap();
        assert_eq!(report.missing, ["upload/u/a.jpg"], "{report:?}");
        assert_eq!(report.usb_only, 0);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_symlink_in_a_backup_tree_is_reported_not_skipped() {
        let root = scratch("enumerate");
        write(&root.join("hdd/upload/a.jpg"), b"a");
        std::os::unix::fs::symlink("/etc", root.join("hdd/upload/escape")).unwrap();
        let error = tree_files(&root.join("hdd")).unwrap_err().to_string();
        assert!(error.contains("symlink"), "{error}");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn incomplete_cloud_copy_is_reported_with_its_files() {
        assert_eq!(CloudCopy::default().missing(), None);
        let partial = CloudCopy {
            skipped: 1,
            skipped_files: vec!["alice/open.docx".into()],
            refused: vec!["bob/a:b.txt".into()],
            ..Default::default()
        };
        let missing = partial.missing().unwrap();
        assert_eq!(missing["in_use"], 1);
        assert_eq!(missing["unsupported_names"], 1);
        assert_eq!(missing["files"], json!(["alice/open.docx", "bob/a:b.txt"]));
    }
    /// Copies and their restores keep file dates, so a restored photo without EXIF data
    /// does not land in Immich on the day of the restore. A saved copy's own date
    /// stays the time it was written (the quick checks go by it); the original's date
    /// is noted in the checksum list, on the HDD and on the USB drive, for the restore.
    #[test]
    fn the_checksum_list_notes_when_each_original_was_last_changed() {
        let root = scratch("original-dates");
        // On a real drive when NEKO_DATES_USB names one (mounted, empty).
        let usb = std::env::var_os("NEKO_DATES_USB").map_or(root.join("usb"), PathBuf::from);
        let (library, hdd, cloud) = (root.join("immich"), root.join("hdd"), root.join("cloud"));
        let dated = |path: &Path, body: &[u8], seconds: u64| {
            write(path, body);
            let when = std::time::UNIX_EPOCH + Duration::new(seconds, 123_456_789);
            let file = fs::File::options().write(true).open(path).unwrap();
            file.set_modified(when).unwrap();
            (seconds * 1_000_000_000 + 123_456_789) as i64
        };
        let noted = |tree: &Path, key: &str| Ledger::read(tree).unwrap().get(key).unwrap().mtime_ns;
        let photo = library.join("upload/u/scan.jpg");
        let taken = dated(&photo, b"a scan without EXIF", 1_000_000_000); // 2001
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        assert_eq!(noted(&hdd, "upload/u/scan.jpg"), Some(taken));
        // The copy itself is dated when it was written, as the quick check needs.
        let copy = fs::metadata(hdd.join("upload/u/scan.jpg")).unwrap();
        assert!(copy.mtime() > 1_700_000_000, "{}", copy.mtime());
        // The USB mirror of the archive carries the date in its own list.
        mirror(&hdd, &usb.join("photos"), true, Check::Quick).unwrap();
        assert_eq!(noted(&usb.join("photos"), "upload/u/scan.jpg"), Some(taken));
        // Older records without a date: the next quick run notes it, on the HDD
        // and, through the mirror, in the USB drive's list, which keeps its own records.
        for tree in [hdd.clone(), usb.join("photos")] {
            let text = fs::read_to_string(tree.join(LEDGER)).unwrap();
            let old = text.replace(&format!(",\"mtime_ns\":{taken}"), "");
            assert_ne!(old, text);
            fs::write(tree.join(LEDGER), old).unwrap();
            assert_eq!(noted(&tree, "upload/u/scan.jpg"), None);
        }
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        mirror(&hdd, &usb.join("photos"), true, Check::Quick).unwrap();
        assert_eq!(noted(&hdd, "upload/u/scan.jpg"), Some(taken));
        assert_eq!(noted(&usb.join("photos"), "upload/u/scan.jpg"), Some(taken));
        // Nextcloud files, and each later version of one with its own date.
        let letter = cloud.join("alice/files/letter.txt");
        let first = dated(&letter, b"first", 1_100_000_000);
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        let tree = usb.join("nextcloud");
        assert_eq!(noted(&tree, "alice/files/letter.txt"), Some(first));
        let second = dated(&letter, b"second, longer", 1_200_000_000);
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        let ledger = Ledger::read(&tree).unwrap();
        let version = ledger
            .entries()
            .find(|(key, _)| key.contains("letter.neko-"))
            .unwrap();
        assert_eq!(version.1.mtime_ns, Some(second));
        assert_eq!(noted(&tree, "alice/files/letter.txt"), Some(first));
        let _ = fs::remove_dir_all(root);
    }
    /// Photo.jpg renamed to photo.jpg in Nextcloud. exFAT takes both for one name; the
    /// renamed file must not be left out every week as a clash with its own saved copy, or
    /// "as of the last backup" would restore nothing for it though its content is on the drive.
    #[test]
    fn a_file_renamed_only_in_case_stays_backed_up_on_exfat() {
        let root = scratch("cloud-case-rename");
        // On a real exFAT drive when NEKO_EXFAT_USB names one (mounted, empty).
        let usb = std::env::var_os("NEKO_EXFAT_USB").map_or(root.join("usb"), PathBuf::from);
        let cloud = root.join("cloud");
        let files = cloud.join("alice/files");
        write(&files.join("Photo.jpg"), b"photo");
        write(&files.join("Trips/Rome.txt"), b"rome");
        let run = || copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        assert_eq!(run().copied, 2);
        fs::rename(files.join("Photo.jpg"), files.join("photo.jpg")).unwrap();
        fs::rename(files.join("Trips"), files.join("trips")).unwrap();
        let copy = run();
        assert!(copy.refused.is_empty(), "{:?}", copy.refused);
        assert!(copy.complete());
        assert_eq!(copy.copied, 0, "its content is on the drive already");
        // The drive keeps the earlier spelling, once; the list names the files as
        // they are called now, each with the checksum of its saved copy.
        let saved = usb.join("nextcloud/alice/files");
        assert_eq!(fs::read(saved.join("Photo.jpg")).unwrap(), b"photo");
        let mut kept: Vec<String> = fs::read_dir(&saved)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        kept.sort();
        assert_eq!(kept, ["Photo.jpg", "Trips"]);
        let listed = newest_inventory(&usb.join("nextcloud"));
        let names: Vec<&String> = listed["files"].as_object().unwrap().keys().collect();
        assert_eq!(
            names,
            ["alice/files/photo.jpg", "alice/files/trips/Rome.txt"]
        );
        let row = &listed["files"]["alice/files/photo.jpg"];
        assert_eq!(row["copy"], "Photo.jpg");
        assert_eq!(row["sha256"], common::sha(b"photo"));
        assert_eq!(
            listed["files"]["alice/files/trips/Rome.txt"]["sha256"],
            common::sha(b"rome")
        );
        // Two live files that differ only in case are still two files exFAT would merge.
        write(&files.join("PHOTO.jpg"), b"another");
        let copy = run();
        assert_eq!(copy.refused, ["alice/PHOTO.jpg"]);
        assert_eq!((copy.copied, copy.versions), (0, 0));
        fs::remove_file(files.join("PHOTO.jpg")).unwrap();
        // Other content under the new spelling is not taken for the same file (it is still
        // named as a clash), so two files never merge into one's versions.
        write(&files.join("photo.jpg"), b"photo, edited");
        let copy = copy_cloud(&cloud, &usb, true, true, Check::Full, None).unwrap();
        assert_eq!(copy.refused, ["alice/photo.jpg"]);
        assert_eq!(copy.versions, 0);
        let _ = fs::remove_dir_all(root);
    }
    /// A file bigger than the room left on the USB drive does not stop the weekly Nextcloud
    /// copy with "the drive is full" (every file sorting after it would never be copied).
    /// That one file is left out and named; the rest is copied.
    #[test]
    fn a_file_too_big_for_the_usb_drive_is_left_out_and_the_rest_is_copied() {
        let root = scratch("cloud-no-room");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        write(&cloud.join("alice/files/a-notes.txt"), b"notes");
        write(&cloud.join("alice/files/film.mkv"), &[7u8; 5000]);
        write(&cloud.join("alice/files/z-letter.txt"), b"letter");
        // A drive with 1000 bytes left beside the reserve: the film can't go there, the
        // two texts can.
        let nearly_full = |_: &Path| -> Result<u128> { Ok(common::RESERVE + 1000) };
        let run = || {
            copy_cloud_with(&cloud, &usb, true, false, Check::Quick, None, &nearly_full).unwrap()
        };
        let copy = run();
        assert_eq!(copy.copied, 2);
        assert_eq!(copy.no_room, ["alice/film.mkv"]);
        assert!(!copy.complete(), "a file left out is not a complete copy");
        let saved = usb.join("nextcloud/alice/files");
        assert_eq!(fs::read(saved.join("z-letter.txt")).unwrap(), b"letter");
        assert!(!saved.join("film.mkv").exists());
        let missing = copy.missing().unwrap();
        assert_eq!(missing["no_room"], 1);
        assert_eq!(missing["files"], json!(["alice/film.mkv"]));
        // Said every week until there is room, never as a failure of the whole copy.
        assert_eq!(run().no_room, ["alice/film.mkv"]);
        let said = no_room_said(&copy.no_room, Some(1_500_000_000));
        assert!(said.starts_with("1 file was not copied, because the USB backup drive has too little space left: 1.5 GB is free, and 2 GB of it is kept"), "{said}");
        assert!(
            said.contains("Every other file was copied") && said.ends_with("alice/film.mkv"),
            "{said}"
        );
        // Room again: it is copied like any new file.
        let copy = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!((copy.copied, copy.no_room.len()), (1, 0));
        assert_eq!(fs::read(saved.join("film.mkv")).unwrap().len(), 5000);
        // On a real drive when NEKO_SMALL_USB names one (mounted, a few MB free): the
        // drive's own free room decides, and a file that does not fit is left out.
        if let Some(drive) = std::env::var_os("NEKO_SMALL_USB").map(PathBuf::from) {
            let free = common::free_bytes(&drive).unwrap() as usize;
            write(&cloud.join("alice/files/huge.bin"), &vec![1u8; free + 4096]);
            let copy = copy_cloud(&cloud, &drive, true, false, Check::Quick, None).unwrap();
            assert!(copy.no_room.contains(&"alice/huge.bin".to_string()));
            assert!(!drive.join("nextcloud/alice/files/huge.bin").exists());
        }
        // The drive filling up while a file is written (the system's own error) leaves
        // that file out too.
        let full = Error::from(std::io::Error::from_raw_os_error(libc::ENOSPC));
        assert!(common::drive_full(&full), "{full}");
        assert!(no_room_said(&copy.no_room, Some(3_000_000)).contains(": 3.0 MB is free,"));
        assert!(!common::drive_full(&Error::new(
            "Source changed during the copy"
        )));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn changed_files_become_dated_versions_never_overwrites() {
        let root = scratch("versions");
        let (src, dst) = (root.join("src/report.docx"), root.join("dst/report.docx"));
        write(&src, b"v1");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap(),
            Added::New
        );
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap(),
            Added::Same
        );
        // Edited document: the original backup stays, the edit is added beside it.
        write(&src, b"v2 edited");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap(),
            Added::Version
        );
        assert_eq!(fs::read(&dst).unwrap(), b"v1");
        let files = names(&root.join("dst"));
        // Original, dated version, note of the current one, record of whose version it is.
        assert_eq!(files.len(), 4);
        let version = files
            .iter()
            .find(|n| n.contains(".neko-") && !n.ends_with(".neko-latest") && *n != NAMES)
            .unwrap();
        assert_eq!(fs::read_to_string(latest_marker(&dst)).unwrap(), *version);
        let record = common::json(&root.join("dst").join(NAMES), 64000);
        assert_eq!(record["versions"][version.as_str()], "report.docx");
        assert!(
            version.starts_with("report.neko-") && version.ends_with(".docx"),
            "{version}"
        );
        // Next week, unchanged since that version: nothing new.
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap(),
            Added::Same
        );
        assert_eq!(names(&root.join("dst")).len(), 4);
        // A dry run never writes.
        write(&src, b"v3");
        assert_eq!(
            add_only_copy(&src, &dst, false, 0o600, Check::Quick).unwrap(),
            Added::Version
        );
        assert_eq!(names(&root.join("dst")).len(), 4);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_usb_copy_of_the_archive_keeps_the_archive_notes() {
        let root = scratch("mirror-notes");
        let (src, hdd, usb) = (root.join("src/a.jpg"), root.join("hdd"), root.join("usb"));
        write(&src, b"AAAA");
        add_only_copy(&src, &hdd.join("a.jpg"), true, 0o600, Check::Quick).unwrap();
        write(&src, b"BBBB");
        add_only_copy(&src, &hdd.join("a.jpg"), true, 0o600, Check::Quick).unwrap();
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(names(&usb), names(&hdd)); // the ledger and its lock included
        write(&src, b"AAAA"); // undone on the server
        add_only_copy(&src, &hdd.join("a.jpg"), true, 0o600, Check::Quick).unwrap();
        // A monthly full check of the USB copy must not rewrite the mirrored note.
        copy_tree(&hdd, &usb, true, Check::Full).unwrap();
        let note = latest_marker(&usb.join("a.jpg"));
        assert_eq!(fs::read_to_string(note).unwrap(), "a.jpg");
        assert_eq!(names(&usb), names(&hdd));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_weekly_mirror_checks_the_current_copy_of_a_name_with_spaces_at_its_ends() {
        // The note is read as written, not trimmed, so " a.jpg"'s current copy is checked by
        // checksum and same-size damage on the USB drive is found.
        let root = scratch("mirror-space");
        let (src, hdd, usb) = (root.join("src/a"), root.join("hdd"), root.join("usb"));
        write(&src, b"AAAA");
        keep(&src, &hdd, "upload/ a.jpg");
        write(&src, b"BBBB");
        keep(&src, &hdd, "upload/ a.jpg");
        mirror(&hdd, &usb, true, Check::Quick).unwrap();
        let current = fs::read_to_string(latest_marker(&hdd.join("upload/ a.jpg"))).unwrap();
        assert!(current.starts_with(' '), "{current}");
        fs::write(usb.join("upload").join(&current), b"ZZZZ").unwrap(); // same size, later
        let (_, report) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(report.repaired, 1);
        assert_eq!(
            fs::read(usb.join("upload").join(&current)).unwrap(),
            b"BBBB"
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_damaged_usb_copy_is_replaced_not_kept_as_current() {
        // AAAA -> BBBB on the server; the USB copy of the current version is damaged.
        let root = scratch("damaged-usb");
        let (src, hdd, usb) = (root.join("src/a.jpg"), root.join("hdd"), root.join("usb"));
        write(&src, b"AAAA");
        keep(&src, &hdd, "a.jpg");
        write(&src, b"BBBB");
        keep(&src, &hdd, "a.jpg");
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        let current = fs::read_to_string(latest_marker(&usb.join("a.jpg"))).unwrap();
        fs::write(usb.join(&current), b"ZZZZ").unwrap(); // same size, written later
        copy_tree(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(fs::read(usb.join(&current)).unwrap(), b"BBBB");
        assert_eq!(
            fs::read_to_string(latest_marker(&usb.join("a.jpg"))).unwrap(),
            current
        );
        // No extra dated copy; the damaged one is kept aside, outside the photo folders.
        let mut usb_names = names(&usb);
        usb_names.retain(|n| n != "neko-damaged");
        let mut hdd_names = names(&hdd);
        hdd_names.retain(|n| n != ".neko-ledger.lock");
        usb_names.retain(|n| n != ".neko-ledger.lock");
        assert_eq!(usb_names, hdd_names);
        let kept: Vec<_> = fs::read_dir(usb.join("neko-damaged"))
            .unwrap()
            .flatten()
            .collect();
        assert_eq!(fs::read(kept[0].path().join(&current)).unwrap(), b"ZZZZ");
        // A damaged file no note names is found by the monthly full check.
        fs::write(usb.join("a.jpg"), b"XXXX").unwrap();
        copy_tree(&hdd, &usb, true, Check::Full).unwrap();
        assert_eq!(fs::read(usb.join("a.jpg")).unwrap(), b"AAAA");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn an_undone_edit_makes_the_original_current_again() {
        // AAAA -> BBBB -> AAAA: no new copy, but the note says the original is current.
        let root = scratch("undo");
        let (src, dst) = (root.join("src/a.txt"), root.join("dst/a.txt"));
        write(&src, b"AAAA");
        add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap();
        assert!(!latest_marker(&dst).exists()); // one copy only: no note needed
        write(&src, b"BBBB");
        add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap();
        let edited = fs::read_to_string(latest_marker(&dst)).unwrap();
        assert!(edited.starts_with("a.neko-"));
        write(&src, b"AAAA");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o600, Check::Quick).unwrap(),
            Added::Same
        );
        assert_eq!(fs::read_to_string(latest_marker(&dst)).unwrap(), "a.txt");
        // Redo the edit: that saved version is current again, still without a new copy.
        write(&src, b"BBBB");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o600, Check::Full).unwrap(),
            Added::Same
        );
        assert_eq!(fs::read_to_string(latest_marker(&dst)).unwrap(), edited);
        assert_eq!(names(&root.join("dst")).len(), 4); // with the record of its versions
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn version_names_keep_the_extension() {
        assert_eq!(
            version_name(Path::new("/b/IMG_1.HEIC.xmp"), "S"),
            Path::new("/b/IMG_1.HEIC.neko-S.xmp")
        );
        assert_eq!(
            version_name(Path::new("/b/notes"), "S"),
            Path::new("/b/notes.neko-S")
        );
        assert_eq!(
            version_name(Path::new("/b/.profile"), "S"),
            Path::new("/b/.profile.neko-S")
        );
    }
    #[test]
    fn the_nextcloud_database_copy_goes_to_the_usb_drive_with_its_note() {
        let root = scratch("cloud-dump");
        let (hdd, usb, data) = (root.join("hdd"), root.join("usb"), root.join("ssd"));
        fs::create_dir_all(&usb).unwrap();
        assert!(is_dump("nextcloud", "nextcloud-20261025T030000Z.sql"));
        assert!(!is_dump("nextcloud", "immich-20261025T030000Z.sql"));
        assert!(!is_dump("immich", "nextcloud-20261025T030000Z.sql"));
        assert_eq!(
            dump_time("nextcloud-20261025T030000Z.sql"),
            dump_time("immich-20261025T030000Z.sql")
        );
        assert!(dump_time("nextcloud-20261025T030000Z.sql") > 0.0);
        // None made yet: said, with what is missing.
        let said = copy_newest_of(&NEXTCLOUD_DUMPS, &hdd, &usb)
            .unwrap()
            .unwrap();
        assert!(said.contains("No Nextcloud database copy"), "{said}");
        assert!(said.contains("calendars and contacts"), "{said}");
        let name = chrono::Utc::now()
            .format("nextcloud-%Y%m%dT%H%M%SZ.sql")
            .to_string();
        write(&hdd.join(&name), b"-- PostgreSQL database dump complete\n");
        write(
            &data.join("appdata/nextcloud/html/version.php"),
            b"<?php\n$OC_Version = array(31,0,5,1);\n$OC_VersionString = '31.0.5';\n",
        );
        assert_eq!(nextcloud_version(&data).as_deref(), Some("31.0.5"));
        common::atomic_json(
            &dump_note(&hdd.join(&name)),
            &json!({"format":"neko-nextcloud-dump-v1","nextcloud_version":"31.0.5","sha256":common::digest(&hdd.join(&name)).unwrap()}),
        )
        .unwrap();
        assert_eq!(copy_newest_of(&NEXTCLOUD_DUMPS, &hdd, &usb).unwrap(), None);
        let folder = usb.join("nextcloud-database");
        assert!(folder.join(&name).is_file());
        assert!(dump_note(&folder.join(&name)).is_file());
        let version = fs::read_to_string(folder.join("NEXTCLOUD-VERSION.txt")).unwrap();
        assert!(version.contains("31.0.5") && version.contains("Nextcloud's database"));
        // Only with Nextcloud on and installed.
        assert!(!wants_cloud_database(true, &data));
        write(&data.join("compose/nextcloud/compose.yaml"), b"{}");
        assert!(wants_cloud_database(true, &data));
        assert!(!wants_cloud_database(false, &data));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_weekly_job_copies_nextcloud_s_database_while_it_holds_the_shared_lock() {
        let source = include_str!("backup.rs");
        let weekly = &source[source.find("pub fn weekly(").unwrap()..];
        let weekly = &weekly[..weekly.find("\n}\n").unwrap()];
        // Inside the closure no_monthly_run runs while it holds the lock and after it
        // checked that no monthly update is unfinished or running: Nextcloud left paused
        // by a cut-off copy is started again there.
        let gate = weekly
            .find("no_monthly_run(&cfg, &data, &media, ||")
            .unwrap();
        assert!(gate < weekly.find("resume_in_docker(&NEXTCLOUD)").unwrap());
        let check = &source[source.find("fn no_monthly_run<").unwrap()..];
        let at = |s: &str| check.find(s).unwrap();
        assert!(at("coordinate(cfg, data, media)?") < at("monthly_admission("));
        assert!(at("monthly_admission(") < at("then()"));
        // The dump itself: with the shared lock held (pause_lock) and Nextcloud paused.
        let paused = &source[source.find("fn paused_cloud(").unwrap()..];
        let at = |s: &str| paused.find(s).unwrap();
        assert!(
            at("lock()") < at("pause_app(&NEXTCLOUD") && at("pause_app(&NEXTCLOUD") < at("dump()")
        );
        let copy = &source[source.find("fn cloud_to_usb(").unwrap()..];
        let copy = &copy[..copy.find("\n}\n").unwrap()];
        assert!(copy.contains("|| pause_lock(cfg, data, media)"));
        assert!(copy.contains("copy_newest_of(\n            &NEXTCLOUD_DUMPS"));
    }
    /// The newest inventory of a tree, unpacked.
    fn newest_inventory(root: &Path) -> Value {
        all_inventories(root).pop().unwrap()
    }
    #[test]
    fn the_nextcloud_inventory_lists_only_the_files_you_have_now() {
        let root = scratch("cloud-inventory");
        let cloud = root.join("cloud");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        for name in ["keep.txt", "gone.txt", "old-name.txt"] {
            write(&cloud.join("alice/files").join(name), name.as_bytes());
        }
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        let first = newest_inventory(&usb.join("nextcloud"));
        assert_eq!(first["format"], "neko-inventory-v2");
        assert_eq!(first["files"].as_object().unwrap().len(), 3);
        // Next week: one deleted, one renamed, one edited.
        fs::remove_file(cloud.join("alice/files/gone.txt")).unwrap();
        fs::rename(
            cloud.join("alice/files/old-name.txt"),
            cloud.join("alice/files/new-name.txt"),
        )
        .unwrap();
        write(&cloud.join("alice/files/keep.txt"), b"edited");
        std::thread::sleep(std::time::Duration::from_millis(1100));
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(made.complete());
        let files = newest_inventory(&usb.join("nextcloud"))["files"].clone();
        let keys: Vec<&String> = files.as_object().unwrap().keys().collect();
        assert_eq!(keys, ["alice/files/keep.txt", "alice/files/new-name.txt"]);
        // The edit's saved copy holds the content you have now.
        let copy = files["alice/files/keep.txt"]["copy"].as_str().unwrap();
        assert_eq!(
            files["alice/files/keep.txt"]["sha256"],
            common::sha(b"edited")
        );
        assert!(copy.starts_with("keep.neko-"), "{copy}");
        assert_eq!(
            fs::read(usb.join("nextcloud/alice/files").join(copy)).unwrap(),
            b"edited"
        );
        assert_eq!(
            files["alice/files/new-name.txt"],
            json!({"copy": "new-name.txt", "sha256": common::sha(b"old-name.txt")})
        );
        // Everything is still kept, and the inventories are not counted as data.
        assert!(usb.join("nextcloud/alice/files/gone.txt").is_file());
        let keys: Vec<String> = tree_files(&usb.join("nextcloud"))
            .unwrap()
            .into_iter()
            .map(|(k, _)| k)
            .collect();
        assert!(keys.iter().all(|k| !k.starts_with(".neko-inventory")));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_photo_inventory_travels_to_the_usb_drive_and_old_ones_go() {
        let root = scratch("photo-inventory");
        let (library, hdd, usb) = (root.join("lib"), root.join("hdd"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        let old = |path: &Path| {
            let then = std::time::SystemTime::now() - std::time::Duration::from_secs(3600);
            fs::File::options()
                .write(true)
                .open(path)
                .unwrap()
                .set_modified(then)
                .unwrap();
        };
        for name in ["a.jpg", "b.jpg"] {
            write(&library.join("upload/u").join(name), name.as_bytes());
            old(&library.join("upload/u").join(name));
        }
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        fs::remove_file(library.join("upload/u/b.jpg")).unwrap();
        // A photo still being written is not backed up yet: not listed.
        write(&library.join("upload/u/new.jpg"), b"new");
        std::thread::sleep(std::time::Duration::from_millis(1100));
        archive(&library, &hdd, true, 60, Check::Quick).unwrap();
        let files = newest_inventory(&hdd)["files"].clone();
        assert_eq!(
            files,
            json!({"upload/u/a.jpg": {"copy": "a.jpg", "sha256": common::sha(b"a.jpg")}})
        );
        mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert_eq!(newest_inventory(&usb)["files"], files);
        // Only the newest KEPT stay.
        let folder = hdd.join(inventory::FOLDER);
        for day in 10..40 {
            fs::write(folder.join(format!("200001{day:02}T000000Z.json.gz")), b"x").unwrap();
        }
        inventory::prune(&folder, inventory::KEPT, "none").unwrap();
        // The lists, and the note of which one stands for the newest run (kept).
        assert_eq!(lists(&hdd).len(), inventory::KEPT);
        assert!(folder.join(inventory::LAST_RUN).is_file());
        assert!(!folder.join("20000110T000000Z.json.gz").exists());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_file_that_became_a_folder_and_back_never_blocks_the_copy() {
        let root = scratch("cloud-shape");
        let cloud = root.join("cloud");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/Projects"), b"a file");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        write(&cloud.join("alice/files/Projects"), b"a file, edited");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap(); // a dated version too
                                                                            // The file is deleted and a folder of the same name made.
        fs::remove_file(cloud.join("alice/files/Projects")).unwrap();
        write(&cloud.join("alice/files/Projects/notes.txt"), b"notes");
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(made.complete());
        let user = usb.join("nextcloud/alice");
        assert_eq!(
            fs::read(user.join("files/Projects/notes.txt")).unwrap(),
            b"notes"
        );
        let history = fs::read_dir(user.join(REPLACED))
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path();
        let kept = names(&history);
        assert!(kept.contains(&"Projects".to_string()), "{kept:?}");
        assert!(
            kept.iter().any(|n| n.starts_with("Projects.neko-2")),
            "the version went too"
        );
        assert_eq!(fs::read(history.join("Projects")).unwrap(), b"a file");
        // The checksums moved with the files: nothing is reported missing or damaged.
        let full = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert!(full.integrity.problem("USB Nextcloud").is_none());
        let ledger = Ledger::read(&usb.join("nextcloud")).unwrap();
        assert!(ledger.get("alice/files/Projects").is_none());
        assert!(ledger
            .keys()
            .any(|k| k.starts_with(&format!("alice/{REPLACED}/")) && k.ends_with("/Projects")));
        // And back: the folder becomes a file again.
        fs::remove_dir_all(cloud.join("alice/files/Projects")).unwrap();
        write(&cloud.join("alice/files/Projects"), b"a file again");
        std::thread::sleep(std::time::Duration::from_millis(1100)); // a new run's time
        let back = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(back.complete());
        assert_eq!(
            fs::read(user.join("files/Projects")).unwrap(),
            b"a file again"
        );
        let kept: Vec<String> = fs::read_dir(user.join(REPLACED))
            .unwrap()
            .flatten()
            .filter(|e| e.path().join("Projects/notes.txt").is_file())
            .map(|e| e.file_name().to_string_lossy().to_string())
            .collect();
        assert_eq!(kept.len(), 1, "the folder is kept aside with its file");
        let full = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert!(full.integrity.problem("USB Nextcloud").is_none());
        fs::remove_dir_all(root).unwrap();
    }
    /// Every inventory of a tree, oldest first, unpacked.
    fn all_inventories(root: &Path) -> Vec<Value> {
        let mut names: Vec<String> = fs::read_dir(root.join(inventory::FOLDER))
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .filter(|n| inventory::inventory_name(n))
            .collect();
        inventory::oldest_first(&mut names);
        names
            .iter()
            .map(|n| {
                let out = Command::new("gzip")
                    .args(["-dc"])
                    .arg(root.join(inventory::FOLDER).join(n))
                    .output()
                    .unwrap();
                serde_json::from_slice(&out.stdout).unwrap()
            })
            .collect()
    }
    #[test]
    fn each_inventory_keeps_the_checksum_of_what_you_had_then() {
        // File, then folder, then file again under the same name, across three weekly
        // copies. The first file's copy is moved into neko-replaced and a new copy takes
        // its place, so only the checksum still says which content the first list meant.
        let root = scratch("cloud-inventory-history");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        let projects = cloud.join("alice/files/Projects");
        let weeks: [&dyn Fn(); 3] = [
            &|| write(&projects, b"OLD CONTENT"),
            &|| {
                fs::remove_file(&projects).unwrap();
                write(&projects.join("notes.txt"), b"notes");
            },
            &|| {
                fs::remove_dir_all(&projects).unwrap();
                write(&projects, b"NEW CONTENT");
            },
        ];
        for change in weeks {
            change();
            copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
            std::thread::sleep(std::time::Duration::from_millis(1100)); // the next run's time
        }
        let tree = usb.join("nextcloud");
        let lists = all_inventories(&tree);
        assert_eq!(lists.len(), 3);
        let entry = |n: usize, key: &str| lists[n]["files"][key].clone();
        assert_eq!(lists[0]["format"], "neko-inventory-v2");
        assert_eq!(
            entry(0, "alice/files/Projects")["sha256"],
            common::sha(b"OLD CONTENT")
        );
        assert_eq!(
            entry(1, "alice/files/Projects/notes.txt")["sha256"],
            common::sha(b"notes")
        );
        assert!(entry(1, "alice/files/Projects").is_null());
        assert_eq!(
            entry(2, "alice/files/Projects")["sha256"],
            common::sha(b"NEW CONTENT")
        );
        // The same copy name points at the new content now; the old content is still
        // saved (in neko-replaced), and the checksum list knows where.
        assert_eq!(
            fs::read(tree.join("alice/files/Projects")).unwrap(),
            b"NEW CONTENT"
        );
        let ledger = Ledger::read(&tree).unwrap();
        let old: Vec<&String> = ledger
            .entries()
            .filter(|(_, e)| e.sha256 == common::sha(b"OLD CONTENT"))
            .map(|(k, _)| k)
            .collect();
        assert_eq!(old.len(), 1);
        assert!(old[0].starts_with(&format!("alice/{REPLACED}/")), "{old:?}");
        assert_eq!(fs::read(tree.join(old[0])).unwrap(), b"OLD CONTENT");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_archive_and_the_usb_copy_wait_for_each_others_ledger() {
        let root = scratch("ledger-wait");
        fs::create_dir_all(&root).unwrap();
        let held = Ledger::open(&root).unwrap();
        let waiter = {
            let root = root.clone();
            std::thread::spawn(move || {
                Ledger::open_waiting(&root, std::time::Duration::from_secs(30)).is_ok()
            })
        };
        std::thread::sleep(std::time::Duration::from_secs(3)); // longer than open's 2 s
        drop(held);
        assert!(
            waiter.join().unwrap(),
            "the second job got the ledger once the first let go"
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn only_nextclouds_own_unfinished_uploads_are_left_out() {
        assert!(nextcloud_upload_in_progress(
            "video.mp4.ocTransferId123456.part"
        ));
        assert!(!nextcloud_upload_in_progress("Chapter 1.part"));
        let root = scratch("cloud-part");
        let cloud = root.join("cloud");
        write(&cloud.join("alice/files/Chapter 1.part"), b"mine");
        write(
            &cloud.join("alice/files/v.mp4.ocTransferId42.part"),
            b"upload",
        );
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!(made.copied, 1);
        assert!(usb.join("nextcloud/alice/files/Chapter 1.part").is_file());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_user_named_appdata_something_is_backed_up() {
        let root = scratch("cloud-appdata-user");
        let cloud = root.join("cloud");
        write(&cloud.join("appdata_alice/files/notes.txt"), b"notes");
        write(&cloud.join("appdata_ocq1w2e3r4t5/files/x.css"), b"internal");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        // Known from config.php: only that folder is Nextcloud's.
        let made = copy_cloud(
            &cloud,
            &usb,
            true,
            false,
            Check::Quick,
            Some("appdata_ocq1w2e3r4t5"),
        )
        .unwrap();
        assert_eq!(made.copied, 1);
        assert!(usb
            .join("nextcloud/appdata_alice/files/notes.txt")
            .is_file());
        assert!(!usb.join("nextcloud/appdata_ocq1w2e3r4t5").exists());
        // Unknown: Nextcloud's own name form only.
        assert!(is_nextcloud_internal("appdata_ocq1w2e3r4t5", None));
        assert!(!is_nextcloud_internal("appdata_alice", None));
        assert!(!is_nextcloud_internal(
            "appdata_ocq1w2e3r4t5",
            Some("appdata_oczzzzzzzzzz")
        ));
        // The instance id is read from config.php.
        let data = root.join("ssd");
        fs::create_dir_all(data.join("appdata/nextcloud/html/config")).unwrap();
        fs::write(
            data.join("appdata/nextcloud/html/config/config.php"),
            "<?php\n$CONFIG = array (\n  'instanceid' => 'ocq1w2e3r4t5',\n);\n",
        )
        .unwrap();
        assert_eq!(
            nextcloud_internal(&data).as_deref(),
            Some("appdata_ocq1w2e3r4t5")
        );
        assert_eq!(nextcloud_internal(&root.join("none")), None);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn nextcloud_copy_takes_only_users_own_files() {
        let root = scratch("cloud");
        let cloud = root.join("cloud");
        write(&cloud.join("alice/files/Documents/plan.odt"), b"plan");
        write(&cloud.join("alice/files/Photos/a.jpg"), b"jpg");
        write(&cloud.join("alice/files_trashbin/files/old.txt"), b"trash");
        write(&cloud.join("alice/files_versions/plan.odt.v1"), b"old");
        write(&cloud.join("alice/uploads/chunk.part"), b"partial");
        write(
            &cloud.join("appdata_oc1a2b3c4d5e/preview/1/big.png"),
            b"preview",
        );
        write(&cloud.join("bob/files/todo.txt"), b"todo");
        write(&cloud.join("nextcloud.log"), b"log");
        write(&cloud.join(".ocdata"), b"");
        write(
            &cloud.join(".alice/files/dot.txt"),
            b"a user whose name starts with a dot",
        );
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        let first = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!((first.copied, first.versions, first.skipped), (4, 0, 0));
        assert!(first.complete());
        assert_eq!(
            names(&usb.join("nextcloud")),
            [
                ".alice", // Nextcloud allows a name that starts with a dot
                ".neko-inventory",
                ".neko-ledger.json",
                ".neko-ledger.lock",
                "alice",
                "bob"
            ]
        );
        // A user named like the copy's own records is named, and the copy not complete.
        write(&cloud.join(".neko-inventory/files/x"), b"x");
        let named = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(!named.complete());
        assert!(named.refused[0].starts_with(".neko-inventory (no file of this Nextcloud user"));
        fs::remove_dir_all(cloud.join(".neko-inventory")).unwrap();
        // A user's files named like the copy's own records, and a user named like its
        // quarantine folder, are named and not copied: copied, they would be reported missing
        // every week (the copy's own reading leaves those names out) and fail the monthly run.
        for name in [
            "notes.neko-latest",
            ".neko-names.json",
            ".neko-1-2-3",
            "film.neko-part",
        ] {
            write(&cloud.join("alice/files").join(name), b"user file");
        }
        write(&cloud.join("neko-damaged/files/x.txt"), b"x");
        for _ in 0..2 {
            let run = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
            assert!(
                run.integrity.missing.is_empty(),
                "{:?}",
                run.integrity.missing
            );
            assert_eq!(run.refused.len(), 5, "{:?}", run.refused);
            assert!(!run.complete());
        }
        assert!(!usb.join("nextcloud/alice/files/notes.neko-latest").exists());
        for name in [
            "notes.neko-latest",
            ".neko-names.json",
            ".neko-1-2-3",
            "film.neko-part",
        ] {
            fs::remove_file(cloud.join("alice/files").join(name)).unwrap();
        }
        fs::remove_dir_all(cloud.join("neko-damaged")).unwrap();
        assert_eq!(names(&usb.join("nextcloud/alice")), ["files"]);
        assert_eq!(
            fs::read(usb.join("nextcloud/alice/files/Documents/plan.odt")).unwrap(),
            b"plan"
        );
        assert_eq!(
            fs::metadata(usb.join("nextcloud/bob/files/todo.txt"))
                .unwrap()
                .mode()
                & 0o777,
            0o600
        );
        // Second week, one edit and one new file.
        write(&cloud.join("alice/files/Documents/plan.odt"), b"plan v2");
        write(&cloud.join("bob/files/new.txt"), b"new");
        let second = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!((second.copied, second.versions, second.skipped), (1, 1, 0));
        // Deleted on the server: kept on the USB.
        fs::remove_file(cloud.join("bob/files/todo.txt")).unwrap();
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(usb.join("nextcloud/bob/files/todo.txt").exists());
        fs::remove_dir_all(root).unwrap();
    }
    /// A USB drive with no room left for a new photo must not stop the weekly copy: the
    /// photo is left out and listed, and room stays free for the smaller backups after it.
    #[test]
    fn a_photo_the_usb_drive_has_no_room_for_is_left_out_and_listed() {
        let root = scratch("usb-full-photos");
        let (src, hdd, usb) = (root.join("src"), root.join("hdd"), root.join("usb"));
        write(&src.join("photo"), b"jpg");
        keep(&src.join("photo"), &hdd, "library/u1/a.jpg");
        fs::create_dir_all(&usb).unwrap();
        let (copied, report) = mirror_on(&hdd, &usb, true, Check::Quick, false, |_| {
            Ok(common::RESERVE)
        })
        .unwrap();
        assert_eq!(
            (copied, report.no_room.as_slice()),
            (0, ["library/u1/a.jpg".to_string()].as_slice())
        );
        assert!(!usb.join("library/u1/a.jpg").exists());
        let note: Value =
            serde_json::from_slice(&fs::read(usb.join(".neko-left-out.json")).unwrap()).unwrap();
        assert_eq!(note["files"], json!(["library/u1/a.jpg"]));
        fs::remove_dir_all(root).unwrap();
    }
    /// On an exFAT drive a photo named `colon:a.jpg` must not stop the whole copy ("No such
    /// file or directory"), and of `IMG_0001.JPG` and `img_0001.jpg` neither may be lost
    /// silently (same size: reported as fine) or "repaired" over the other into
    /// neko-damaged/ each week.
    #[test]
    fn photos_exfat_cannot_name_are_left_out_and_listed() {
        let root = scratch("exfat-photos");
        let (src, hdd, usb) = (root.join("src"), root.join("hdd"), root.join("usb"));
        for (n, name) in ["IMG_0001.JPG", "img_0001.jpg", "colon:a.jpg", "café.jpg"]
            .iter()
            .enumerate()
        {
            write(&src.join(n.to_string()), name.as_bytes());
            keep(
                &src.join(n.to_string()),
                &hdd,
                &format!("library/u1/{name}"),
            );
        }
        // On the drive from an earlier week, under another case than the HDD's file now.
        write(&src.join("old"), b"old");
        keep(&src.join("old"), &hdd, "library/u1/Old.jpg");
        write(&usb.join("library/u1/old.jpg"), b"old");
        let (copied, report) =
            mirror_on(&hdd, &usb, true, Check::Quick, true, common::free_bytes).unwrap();
        assert_eq!(copied, 2);
        assert_eq!(
            report.unstorable,
            [
                "library/u1/Old.jpg",
                "library/u1/colon:a.jpg",
                "library/u1/img_0001.jpg"
            ]
        );
        assert!(!usb.join("library/u1/img_0001.jpg").exists());
        // Listed on the drive for a restore from it.
        let note: Value =
            serde_json::from_slice(&fs::read(usb.join(".neko-left-out.json")).unwrap()).unwrap();
        assert_eq!(note["format"], "neko-left-out-v1");
        assert_eq!(note["files"], json!(report.unstorable));
        assert_eq!(report.problem("HDD archive"), None);
        assert_eq!(report.repaired, 0);
        // The weekly report counts them as names the drive cannot store.
        let left = with_unstorable_photos(None, &report.unstorable).unwrap();
        assert_eq!(left["unsupported_names"], 3);
        assert_eq!(left["files"][2], "library/u1/img_0001.jpg");
        // Not exFAT: every name is copied.
        let ext4 = root.join("ext4");
        let (copied, report) = mirror(&hdd, &ext4, true, Check::Quick).unwrap();
        assert_eq!((copied, report.unstorable.len()), (5, 0));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn exfat_unsafe_names_are_skipped_not_fatal() {
        assert!(fat_safe(Path::new("Docs/Report 2026.docx")));
        for bad in [
            "Meeting 10:30.docx",
            "what?.txt",
            "a\"b",
            "dir./x",
            "x/trailing ",
            "tab\there",
        ] {
            assert!(!fat_safe(Path::new(bad)), "{bad}");
        }
        let root = scratch("fat");
        let cloud = root.join("cloud");
        write(&cloud.join("alice/files/ok.txt"), b"ok");
        write(&cloud.join("alice/files/Meeting 10:30.docx"), b"colon");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        let fat = copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        assert_eq!((fat.copied, fat.refused.len()), (1, 1));
        assert!(!fat.complete());
        assert_eq!(names(&usb.join("nextcloud/alice/files")), ["ok.txt"]);
        // On a Linux filesystem the same file is copied normally.
        let linux = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!(linux.copied, 1);
        assert!(linux.complete());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_name_kept_from_an_earlier_week_still_counts_on_exfat() {
        let root = scratch("case-kept");
        let cloud = root.join("cloud");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/Documents/report.pdf"), b"old");
        copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        // The folder is removed from Nextcloud and made again in lower case: the old
        // backup stays (add-only), so the new file would merge into its folder.
        fs::remove_dir_all(cloud.join("alice/files/Documents")).unwrap();
        write(&cloud.join("alice/files/documents/report.pdf"), b"new");
        write(
            &cloud.join("alice/files/Documents/plan.pdf"),
            b"same folder, same case",
        );
        let fat = copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        assert_eq!(fat.refused, ["alice/documents/report.pdf"]);
        assert_eq!(fat.copied, 1);
        assert_eq!(
            fs::read(usb.join("nextcloud/alice/files/Documents/report.pdf")).unwrap(),
            b"old"
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn names_differing_only_in_case_are_not_merged_on_exfat() {
        let root = scratch("case");
        let cloud = root.join("cloud");
        write(&cloud.join("alice/files/Documents/report.pdf"), b"one");
        write(&cloud.join("alice/files/documents/report.pdf"), b"two");
        write(&cloud.join("alice/files/documents/other.pdf"), b"three"); // its folder clashes
        write(&cloud.join("alice/files/Photo.JPG"), b"four");
        write(&cloud.join("alice/files/photo.jpg"), b"five");
        write(&cloud.join("alice/files/Notes/a.txt"), b"six"); // no clash
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        let fat = copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        // The first of each clash keeps its place; the others are left out and reported.
        assert_eq!(fat.copied, 3);
        assert_eq!(
            fat.refused,
            [
                "alice/documents/other.pdf",
                "alice/documents/report.pdf",
                "alice/photo.jpg"
            ]
        );
        assert!(!fat.complete());
        assert_eq!(fat.versions, 0, "never turned into versions of one another");
        assert_eq!(
            fs::read(usb.join("nextcloud/alice/files/Documents/report.pdf")).unwrap(),
            b"one"
        );
        // Two users whose names differ only in case clash as well.
        write(&cloud.join("Bob/files/x.txt"), b"bob");
        write(&cloud.join("bob/files/y.txt"), b"other bob");
        let fat = copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        assert!(
            fat.refused.contains(&"bob/y.txt".to_string()),
            "{:?}",
            fat.refused
        );
        // A Linux filesystem keeps them apart, so everything is copied there.
        let linux_usb = root.join("ext4");
        fs::create_dir_all(&linux_usb).unwrap();
        let linux = copy_cloud(&cloud, &linux_usb, true, false, Check::Quick, None).unwrap();
        assert!(linux.complete());
        assert_eq!(linux.copied, 8);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_longest_names_can_be_backed_up_and_versioned() {
        let root = scratch("long-names");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        let cloud = root.join("cloud");
        // 255 bytes is the most ext4 and exFAT allow; "é" checks cutting between characters.
        let mut names = vec![];
        for len in [224, 245, 246, 255] {
            let ext = ".docx";
            let stem = "é".repeat(20) + &"n".repeat(len - ext.len() - 40);
            let name = format!("{stem}{ext}");
            assert_eq!(name.len(), len);
            write(&cloud.join("alice/files").join(&name), b"first");
            names.push(name);
        }
        let first = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!((first.copied, first.complete()), (4, true));
        let folder = usb.join("nextcloud/alice/files");
        for name in &names {
            assert_eq!(
                fs::read(folder.join(name)).unwrap(),
                b"first",
                "{}",
                name.len()
            );
        }
        // An edit becomes a dated version whose name fits, and its full name is kept.
        for name in &names {
            write(&cloud.join("alice/files").join(name), b"edited");
        }
        let edit = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert_eq!((edit.versions, edit.complete()), (4, true), "{edit:?}");
        let saved = names_in(&folder);
        assert!(saved.iter().all(|n| n.len() <= NAME_MAX), "{saved:?}");
        let full = common::json(&folder.join(NAMES), 4_000_000);
        for name in &names {
            let marker = latest_marker(&folder.join(name));
            assert!(marker.file_name().unwrap().len() <= NAME_MAX);
            let current = fs::read_to_string(&marker).unwrap();
            assert_eq!(fs::read(folder.join(&current)).unwrap(), b"edited");
            let (stem, ext) = version_parts(name);
            assert!(current.starts_with(&format!("{stem}.neko-")) && current.ends_with(&ext));
            if format!("{stem}{ext}") != *name {
                assert_eq!(full["names"][&stem], json!(name));
            }
        }
        // The two longest names start alike but keep apart.
        assert_ne!(version_parts(&names[2]).0, version_parts(&names[3]).0);
        // An edit undone is still found among the shortened versions (no new copy).
        for name in &names {
            write(&cloud.join("alice/files").join(name), b"first");
        }
        let undone = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert_eq!((undone.versions, undone.copied), (0, 0));
        // No partial file is left behind, whatever the name's length.
        assert!(!names_in(&folder).iter().any(|n| n.ends_with(".neko-part")));
        fs::remove_dir_all(root).unwrap();
    }
    /// The same names as neko_common.py gives (tests/test_long_names.py checks these too),
    /// so the restore finds what the backup wrote.
    #[test]
    fn long_names_are_shortened_the_same_way_as_the_restore_expects() {
        let name = "n".repeat(250) + ".pdf";
        let (stem, ext) = version_parts(&name);
        assert_eq!(
            (stem.len(), &stem[stem.len() - 12..], ext.as_str()),
            (224, "nnn~b93fc58d", ".pdf")
        );
        let marker = latest_marker(Path::new(&name));
        let marker = marker.to_string_lossy();
        assert!(marker.ends_with("nnn~b93fc58d.neko-latest") && marker.len() == 255);
        assert_eq!(partial_name(&name), ".neko-b93fc58dc2275fe3.neko-part");
        let (stem, ext) = version_parts(&("é".repeat(120) + ".txt"));
        assert_eq!((stem.len(), ext.as_str()), (223, ".txt"));
        assert!(stem.ends_with("ééé~ead92854"), "{stem}");
        // Short names are untouched.
        assert_eq!(
            version_parts("photo.jpg"),
            ("photo".to_string(), ".jpg".to_string())
        );
        assert_eq!(
            latest_marker(Path::new("photo.jpg")),
            Path::new(".photo.jpg.neko-latest")
        );
    }
    fn names_in(dir: &Path) -> Vec<String> {
        names(dir)
    }
    #[test]
    fn a_lost_hdd_ledger_never_erases_the_usb_drives_records() {
        let root = scratch("ledger-lost");
        let (src, hdd, usb) = (root.join("src"), root.join("hdd"), root.join("usb"));
        for name in ["a", "b"] {
            write(&src.join(name), format!("good {name}").as_bytes());
            keep(&src.join(name), &hdd, &format!("upload/{name}.jpg"));
        }
        mirror(&hdd, &usb, true, Check::Quick).unwrap();
        let good = Ledger::read(&usb)
            .unwrap()
            .get("upload/a.jpg")
            .unwrap()
            .clone();
        // The HDD's ledger is lost, then its copy of a.jpg is damaged.
        fs::remove_file(hdd.join(LEDGER)).unwrap();
        fs::write(hdd.join("upload/a.jpg"), b"ROT! a").unwrap();
        let (_, report) = mirror(&hdd, &usb, true, Check::Full).unwrap();
        // The USB's record still says which copy is good: the HDD one is the damaged one.
        assert_eq!(report.damaged, ["upload/a.jpg"]);
        assert!(report.disagree.is_empty());
        assert_eq!(fs::read(usb.join("upload/a.jpg")).unwrap(), b"good a");
        // Both ledgers keep the record, as it was first made.
        assert_eq!(Ledger::read(&usb).unwrap().get("upload/a.jpg"), Some(&good));
        assert_eq!(Ledger::read(&hdd).unwrap().get("upload/a.jpg"), Some(&good));
        // A run that fails part way leaves the USB ledger as it was too.
        fs::remove_file(hdd.join(LEDGER)).unwrap();
        fs::write(hdd.join("upload/z.jpg"), b"new").unwrap();
        fs::create_dir_all(usb.join("upload/z.jpg")).unwrap(); // something in the way
        assert!(mirror(&hdd, &usb, true, Check::Full).is_err());
        assert_eq!(Ledger::read(&usb).unwrap().get("upload/a.jpg"), Some(&good));
        fs::remove_dir_all(usb.join("upload/z.jpg")).unwrap();
        // Two ledgers that record different checksums decide nothing: both copies stay.
        let mut changed = Ledger::open(&hdd).unwrap();
        changed
            .adopt(
                "upload/b.jpg",
                &ledger::Entry {
                    sha256: "0".repeat(64),
                    ..good.clone()
                },
            )
            .unwrap();
        changed.save().unwrap();
        drop(changed);
        let (_, report) = mirror(&hdd, &usb, true, Check::Full).unwrap();
        assert!(
            report.disagree.contains(&"upload/b.jpg".to_string()),
            "{report:?}"
        );
        assert_ne!(
            Ledger::read(&usb)
                .unwrap()
                .get("upload/b.jpg")
                .unwrap()
                .sha256,
            "0".repeat(64)
        );
        // An unreadable USB ledger is moved aside, never written over.
        fs::write(usb.join(LEDGER), b"{broken").unwrap();
        mirror(&hdd, &usb, true, Check::Quick).unwrap();
        assert!(names(&usb)
            .iter()
            .any(|n| n.starts_with(".neko-ledger.json.unreadable-")));
        assert!(Ledger::read(&usb).is_ok());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn nextcloud_encryption_is_noticed_and_makes_the_backup_incomplete() {
        let root = scratch("nc-encryption");
        let cloud = root.join("cloud");
        write(
            &cloud.join("alice/files/report.pdf"),
            b"HBEGIN:oc_encryption_module:OC_DEFAULT_MODULE",
        );
        write(&cloud.join("appdata_x/preview/1.png"), b"png");
        assert!(!cloud_encrypted(&cloud));
        // A user's own keys (per-user keys), or the server's (master key).
        fs::create_dir_all(cloud.join("alice/files_encryption/keys")).unwrap();
        assert!(cloud_encrypted(&cloud));
        fs::remove_dir_all(cloud.join("alice/files_encryption")).unwrap();
        fs::create_dir_all(cloud.join("files_encryption/OC_DEFAULT_MODULE")).unwrap();
        assert!(cloud_encrypted(&cloud));
        // The job's report says so, in the words the dashboard shows.
        let report = incomplete(None, None, Some(CLOUD_ENCRYPTED.to_string()), None, None).unwrap();
        assert_eq!(report["reason"], "The weekly USB copy is incomplete");
        assert!(report["source"]
            .as_str()
            .unwrap()
            .contains("without the keys"));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_failed_hdd_copy_still_prunes_the_ssd_copies() {
        let root = scratch("dump-hdd-full");
        let ssd = root.join("data/backups/immich-database");
        for stamp in ["20261001T001500Z", "20261008T001500Z", "20261015T001500Z"] {
            let dump = ssd.join(format!("immich-{stamp}.sql"));
            write(&dump, format!("dump {stamp}").as_bytes());
            let note = json!({"sha256": common::digest(&dump).unwrap()});
            write(&dump_note(&dump), note.to_string().as_bytes());
        }
        let created = ssd.join("immich-20261022T001500Z.sql");
        write(&created, b"dump new");
        // A file where the HDD folder belongs makes the copy there fail.
        write(&root.join("media/backups/immich-database"), b"");
        assert!(keep_dump(&root.join("data"), &root.join("media"), &created, 2).is_err());
        assert!(!ssd.join("immich-20261008T001500Z.sql").exists());
        assert!(ssd.join("immich-20261015T001500Z.sql").is_file());
        assert!(created.is_file());
        fs::remove_dir_all(root).unwrap();
    }
    /// Dumps are not kept by date alone: three damaged newer copies must not push out an
    /// older good one, leaving one good copy of four.
    /// After a new apps drive, Immich and Nextcloud start with empty databases, whose
    /// weekly copies are good copies too: on the HDD (keeping 4) and on the USB drive
    /// (keeping 4, and only 1 when the drive is full) they never push out a copy from
    /// before the new drive (rc.12 lost every real one after four Sundays). Once the
    /// owner restored from them or said they may go, they go as usual.
    #[test]
    fn database_copies_from_before_a_new_drive_are_never_pushed_out() {
        for app in ["immich", "nextcloud"] {
            let root = scratch(&format!("held-dumps-{app}"));
            let (data, folder) = (root.join("ssd"), root.join("hdd"));
            fs::create_dir_all(data.join("installer")).unwrap();
            let dump = |day: u32| {
                let name = format!("{app}-202601{day:02}T000000Z.sql");
                let path = folder.join(&name);
                write(&path, format!("dump {day}").as_bytes());
                let note = json!({"sha256": common::digest(&path).unwrap(),
                    "origin": origin::job_stamp(app)});
                write(&dump_note(&path), note.to_string().as_bytes());
                name
            };
            let old = origin::tests::as_drive(&data, 'a');
            let good: Vec<String> = (1..=4).map(dump).collect();
            origin::tests::as_drive(&data, 'b');
            for day in 5..=20 {
                let name = dump(day);
                prune_dumps_of(app, &folder, 4, Some(&name)).unwrap();
            }
            prune_dumps_of(app, &folder, 1, Some(&dump(21))).unwrap();
            let left: Vec<String> = fs::read_dir(&folder)
                .unwrap()
                .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
                .filter(|name| is_dump(app, name))
                .collect();
            assert!(
                good.iter().all(|name| left.contains(name)),
                "{app}: {left:?}"
            );
            assert_eq!(left.len(), 5, "{app}: {left:?}");
            let said = origin::taken().unwrap();
            assert_eq!(
                said[app][folder.to_string_lossy().as_ref()]["count"],
                4,
                "{said}"
            );
            origin::release(&data, app, &[old]).unwrap();
            origin::tests::as_drive(&data, 'b');
            prune_dumps_of(app, &folder, 1, Some(&dump(22))).unwrap();
            assert!(good.iter().all(|name| !folder.join(name).exists()));
            let _ = origin::taken();
            let _ = fs::remove_dir_all(root);
        }
    }
    /// The password lists from before a new apps drive hold the old apps' logins, which
    /// a restore of their settings needs: the new drive's lists never push them out, on
    /// the HDD or the USB drive, until the owner restored them or said they may go.
    #[test]
    fn password_lists_from_before_a_new_drive_are_kept() {
        let root = scratch("held-lists");
        let (data, lists) = (root.join("ssd"), root.join("lists"));
        fs::create_dir_all(data.join("installer")).unwrap();
        let list = |micros: u64| {
            let run = format!("{micros}-0");
            let manifest = json!({"format": "neko-maintenance-v1", "kind": "password-list",
                "origin": origin::job_stamp("passwords")});
            write(
                &lists.join(&run).join("manifest.json"),
                manifest.to_string().as_bytes(),
            );
            run
        };
        let old = origin::tests::as_drive(&data, 'a');
        let good = [list(1_700_000_000_000_000), list(1_700_000_001_000_000)];
        origin::tests::as_drive(&data, 'b');
        for n in 2..10 {
            list(1_700_000_000_000_000 + n * 1_000_000);
            keep_newest_lists(&lists, 3).unwrap();
        }
        let left = names_in(&lists);
        assert!(good.iter().all(|run| left.contains(run)), "{left:?}");
        assert_eq!(left.len(), 5, "{left:?}");
        origin::release(&data, "passwords", &[old]).unwrap();
        origin::tests::as_drive(&data, 'b');
        keep_newest_lists(&lists, 3).unwrap();
        assert_eq!(names_in(&lists).len(), 3);
        let _ = origin::taken();
        let _ = fs::remove_dir_all(root);
    }
    /// After a disaster, setup's Family Nest restore puts back what the apps need
    /// (nest::client::ALWAYS) on a new server: copies made on the old apps drive, with
    /// files written today. The new server's nights then make backups of their own beside
    /// them, and of each kind the retention keeps every copy from before (those of rc.13
    /// record the old drive; those of rc.12 none, and are dated before the new drive),
    /// and the job's report names them for the dashboard's "old_backups".
    #[test]
    fn copies_brought_back_from_a_nest_are_backups_from_before_a_drive_change() {
        let root = scratch("nest-restored");
        let (data, media) = (root.join("ssd"), root.join("hdd"));
        fs::create_dir_all(data.join("installer")).unwrap();
        let folder = |of: &str| {
            let (path, _) = crate::nest::client::ALWAYS
                .iter()
                .find(|(path, _)| path.ends_with(of))
                .unwrap();
            media.join(path)
        };
        let (apps, nextcloud) = (folder("media-applications"), folder("nextcloud-nightly"));
        let (dumps, lists) = (folder("immich-database"), folder("password-lists"));
        let old = json!("a".repeat(32));
        // What the restore wrote: two nights of each snapshot kind, two database copies
        // and two password lists, one of each made by rc.12 (no origin).
        let mut brought = vec![];
        for (place, night, origin) in [
            (&apps, "snapshot-1767225600000000-11", &Value::Null),
            (&apps, "snapshot-1767312000000000-12", &old),
            (&nextcloud, "snapshot-1767225600000000-13", &Value::Null),
            (&nextcloud, "snapshot-1767312000000000-14", &old),
        ] {
            common::directory(place, 0o700).unwrap();
            common::directory(&place.join(night), 0o700).unwrap();
            let manifest = json!({"format": "neko-media-snapshot-v1", "origin": origin});
            write(
                &place.join(night).join("manifest.json"),
                manifest.to_string().as_bytes(),
            );
            brought.push(place.join(night));
        }
        for (name, origin) in [
            ("immich-20260101T000000Z.sql", &Value::Null),
            ("immich-20260102T000000Z.sql", &old),
        ] {
            let dump = dumps.join(name);
            write(&dump, name.as_bytes());
            let note = json!({"sha256": common::digest(&dump).unwrap(), "origin": origin});
            write(&dump_note(&dump), note.to_string().as_bytes());
            brought.push(dump);
        }
        for (run, origin) in [
            ("1767225600000000-1", &Value::Null),
            ("1767312000000000-0", &old),
        ] {
            let manifest = json!({"format": "neko-maintenance-v1", "kind": "password-list",
                "origin": origin});
            write(
                &lists.join(run).join("manifest.json"),
                manifest.to_string().as_bytes(),
            );
            brought.push(lists.join(run));
        }
        // The new server's apps drive, which came into being after all of them.
        let record = json!({"format": "neko-origin-v1", "id": "b".repeat(32),
            "since": common::now() - 60.0});
        common::atomic_json(&data.join(origin::APPS_RECORD), &record).unwrap();
        let mut said = json!({});
        for night in 0..10i64 {
            origin::working_for_apps(&data).unwrap();
            for (kind, place) in [("apps", &apps), ("nextcloud", &nextcloud)] {
                let held = origin::Held::new(kind, origin::apps(&data).unwrap(), &data);
                let kept = held.snapshots_reported(place).unwrap();
                let stage = stage_snapshot(place).unwrap();
                let manifest = json!({"format": "neko-media-snapshot-v1", "origin": held.stamp()});
                publish_snapshot(place, &stage, &[], || Ok(()), &manifest, 1, &kept).unwrap();
            }
            let day = common::now() as i64 - 86400 * (10 - night);
            let day = chrono::DateTime::from_timestamp(day, 0).unwrap();
            let name = format!("immich-{}.sql", day.format("%Y%m%dT%H%M%SZ"));
            write(&dumps.join(&name), b"the new, empty database");
            let note = json!({"sha256": common::digest(&dumps.join(&name)).unwrap(),
                "origin": origin::job_stamp("immich")});
            write(&dump_note(&dumps.join(&name)), note.to_string().as_bytes());
            prune_dumps_of("immich", &dumps, 1, Some(&name)).unwrap();
            let manifest = json!({"format": "neko-maintenance-v1", "kind": "password-list",
                "origin": origin::job_stamp("passwords")});
            let run = format!("{}-0", (common::now() * 1e6) as i64 + night);
            write(
                &lists.join(run).join("manifest.json"),
                manifest.to_string().as_bytes(),
            );
            keep_newest_lists(&lists, 1).unwrap();
            said = origin::taken().unwrap();
        }
        let gone: Vec<_> = brought.iter().filter(|path| !path.exists()).collect();
        assert!(gone.is_empty(), "removed: {gone:?}");
        for (kind, place) in [
            ("apps", &apps),
            ("nextcloud", &nextcloud),
            ("immich", &dumps),
            ("passwords", &lists),
        ] {
            let row = &said[kind][place.to_string_lossy().as_ref()];
            assert_eq!(row["count"], 2, "{kind}: {said}");
            assert_eq!(row["origins"], json!([old, origin::EARLIER]), "{kind}");
        }
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn damaged_or_unchecked_copies_never_push_out_good_ones() {
        let root = scratch("dump-verified");
        let good = |stamp: &str| {
            let dump = root.join(format!("immich-{stamp}.sql"));
            write(&dump, format!("dump {stamp}").as_bytes());
            let note = json!({"sha256": common::digest(&dump).unwrap()});
            write(&dump_note(&dump), note.to_string().as_bytes());
        };
        good("20261001T001500Z");
        for stamp in ["20261008T001500Z", "20261015T001500Z", "20261022T001500Z"] {
            good(stamp);
            write(&root.join(format!("immich-{stamp}.sql")), b"damaged since");
        }
        good("20261029T001500Z");
        let removed = prune_dumps(&root, 4, Some("immich-20261029T001500Z.sql")).unwrap();
        // The damaged ones go; both good ones stay.
        assert_eq!(
            removed,
            [
                "immich-20261008T001500Z.sql",
                "immich-20261015T001500Z.sql",
                "immich-20261022T001500Z.sql"
            ]
        );
        assert!(root.join("immich-20261001T001500Z.sql").is_file());
        assert!(root.join("immich-20261029T001500Z.sql").is_file());
        // A copy without a note newer than every good one stays; older ones go.
        let v = |n: &str| ["a1", "a3"].contains(&n);
        let names = |l: &[&str]| l.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            retired_dumps(names(&["a1", "a2", "a3", "a4"]), None, 4, v),
            ["a2"]
        );
        // The newest four good ones stay; unchecked ones never count against them.
        let all = |_: &str| true;
        assert_eq!(
            retired_dumps(names(&["a1", "a2", "a3", "a4", "a5"]), Some("a6"), 4, all),
            ["a1", "a2"]
        );
        // A damaged copy just made keeps its place, and pushes out no good copy.
        let old_good = |n: &str| n != "a6";
        assert!(retired_dumps(names(&["a1", "a2", "a3"]), Some("a6"), 4, old_good).is_empty());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn old_database_dumps_are_pruned_newest_kept() {
        let root = scratch("dumps");
        for stamp in [
            "20260104T001500Z",
            "20260111T001500Z",
            "20260118T001500Z",
            "20251228T001500Z",
        ] {
            write(&root.join(format!("immich-{stamp}.sql")), b"dump");
        }
        write(&root.join("immich-20250101T000000Z.sql.part"), b"partial");
        write(&root.join("notes.txt"), b"mine");
        let removed = prune_dumps(&root, 2, None).unwrap();
        assert_eq!(
            removed,
            ["immich-20251228T001500Z.sql", "immich-20260104T001500Z.sql"]
        );
        assert_eq!(
            names(&root),
            [
                "immich-20250101T000000Z.sql.part",
                "immich-20260111T001500Z.sql",
                "immich-20260118T001500Z.sql",
                "notes.txt"
            ]
        );
        assert!(prune_dumps(&root, 0, None).unwrap().is_empty());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_backup_never_copies_into_itself_or_a_parent() {
        let root = scratch("separate");
        let source = root.join("hdd/archive");
        fs::create_dir_all(source.join("inner")).unwrap();
        fs::create_dir_all(root.join("usb")).unwrap();
        let (s, d) = separate(&source, &root.join("usb/archive")).unwrap();
        assert!(s.is_absolute() && d.ends_with("usb/archive"));
        for dest in [
            source.clone(),
            source.join("inner"),
            root.join("hdd"),
            root.clone(),
        ] {
            let error = separate(&source, &dest).unwrap_err().to_string();
            assert!(
                error.contains("one inside the other"),
                "{}: {error}",
                dest.display()
            );
        }
        write(&root.join("usb/file"), b"not a folder");
        let error = separate(&source, &root.join("usb/file"))
            .unwrap_err()
            .to_string();
        assert!(error.contains("is a file, not a folder"), "{error}");
        let error = separate(&root.join("missing"), &root.join("usb"))
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("The folder to back up is missing"),
            "{error}"
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_dry_run_says_which_copies_it_would_make() {
        let root = scratch("dry-run");
        let (src, dst) = (root.join("a.txt"), root.join("out/a.txt"));
        write(&src, b"content");
        assert!(
            verified_copy(&src, &dst, false, 0o644).unwrap(),
            "would be made"
        );
        assert!(!root.join("out").exists(), "a dry run writes nothing");
        assert!(verified_copy(&src, &dst, true, 0o644).unwrap());
        assert!(
            !verified_copy(&src, &dst, false, 0o644).unwrap(),
            "already there"
        );
        assert!(!verified_copy(&src, &dst, true, 0o644).unwrap());
        // Another file in the way, or a folder, is a collision: nothing is overwritten.
        write(&root.join("out/b.txt"), b"theirs");
        write(&root.join("b.txt"), b"ours");
        let error = copy_verified(&root.join("b.txt"), &root.join("out/b.txt"), true, 0o644)
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("A different file is already saved under this name"),
            "{error}"
        );
        assert_eq!(fs::read(root.join("out/b.txt")).unwrap(), b"theirs");
        fs::create_dir_all(root.join("out/c.txt")).unwrap();
        write(&root.join("c.txt"), b"ours");
        let error = copy_verified(&root.join("c.txt"), &root.join("out/c.txt"), true, 0o644)
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("A different file is already saved under this name"),
            "{error}"
        );
        // A dry run of a file not backed up yet says it would be new, and writes nothing.
        write(&root.join("d.txt"), b"new");
        let kept = kept_copy(
            &root.join("d.txt"),
            &root.join("out/d.txt"),
            false,
            0o644,
            Check::Quick,
            None,
        )
        .unwrap();
        assert_eq!(kept.added, Added::New);
        assert!(!root.join("out/d.txt").exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn private_copies_get_a_private_folder() {
        let root = scratch("private-folder");
        write(&root.join("key"), b"secret");
        write(&root.join("photo.jpg"), b"public");
        copy_verified(&root.join("key"), &root.join("secrets/key"), true, 0o600).unwrap();
        copy_verified(
            &root.join("photo.jpg"),
            &root.join("shared/photo.jpg"),
            true,
            0o644,
        )
        .unwrap();
        let mode = |p: &str| fs::metadata(root.join(p)).unwrap().mode() & 0o777;
        assert_eq!((mode("secrets"), mode("secrets/key")), (0o700, 0o600));
        assert_eq!((mode("shared"), mode("shared/photo.jpg")), (0o755, 0o644));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    #[ignore = "needs root and a loop drive: run cardset-loop-tests.sh (NEKO_LOOP_USB, NEKO_LOOP_IMAGE)"]
    fn loop_a_usb_drive_that_does_not_keep_the_bytes_is_caught() {
        // Reading the copy back from Linux's page cache ("from disk: what actually landed")
        // would let a drive that kept other bytes pass. Here the drive's bytes are changed
        // under its mounted ext4 between the write and the readback: nothing may be published.
        let usb = std::path::PathBuf::from(std::env::var("NEKO_LOOP_USB").unwrap());
        let image = std::env::var("NEKO_LOOP_IMAGE").unwrap();
        let root = scratch("lying-usb");
        let src = root.join("IMG_0001.jpg");
        write(&src, &vec![7u8; 300_000]);
        let target = usb.join("photos/IMG_0001.jpg");
        let partial = usb.join("photos").join(partial_name("IMG_0001.jpg"));
        let error = copy_verified_with(&src, &target, true, 0o644, &|| {
            crate::lying_drive::change_on_disk(&image, &partial);
        })
        .expect_err("a copy the drive does not hold was published");
        assert!(
            error.to_string().contains("Copy verification failed"),
            "{error}"
        );
        assert!(!target.exists(), "nothing published");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_partial_file_that_is_not_a_file_is_refused() {
        let root = scratch("partial");
        write(&root.join("a.mov"), b"video");
        let partial = root.join("out").join(partial_name("a.mov"));
        fs::create_dir_all(&partial).unwrap();
        let error = copy_verified(&root.join("a.mov"), &root.join("out/a.mov"), true, 0o644)
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("An unfinished copy is in the way and is not a normal file"),
            "{error}"
        );
        assert!(partial.is_dir(), "left for checking");
        assert!(!root.join("out/a.mov").exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn dry_runs_write_no_names_and_versions_accumulate() {
        let root = scratch("names");
        let name = "a very long name.txt";
        remember_name(&root, "short", name, false).unwrap();
        remember_version(&root, "short.neko-1", name, false).unwrap();
        assert!(!root.join(NAMES).exists(), "a dry run writes nothing");
        remember_name(&root, "short", name, true).unwrap();
        remember_version(&root, "short.neko-1", name, true).unwrap();
        remember_version(&root, "short.neko-2", name, true).unwrap();
        let saved = common::json(&root.join(NAMES), 1_000_000);
        assert_eq!(saved["names"]["short"], name);
        assert_eq!(saved["versions"]["short.neko-1"], name);
        assert_eq!(
            saved["versions"]["short.neko-2"], name,
            "the first version is kept"
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn changes_within_one_second_get_numbered_versions() {
        let root = scratch("same-second");
        let (src, dst) = (root.join("notes.txt"), root.join("out/notes.txt"));
        for body in [b"one".as_slice(), b"two", b"three", b"four"] {
            write(&src, body);
            kept_copy(&src, &dst, true, 0o644, Check::Full, None).unwrap();
        }
        let versions: Vec<String> = names(&root.join("out"))
            .into_iter()
            .filter(|n| n.contains(".neko-") && !n.starts_with('.'))
            .collect();
        assert_eq!(versions.len(), 3, "{versions:?}");
        let dated = regex::Regex::new(r"^notes\.neko-\d{8}T\d{6}Z(-[1-9]\d*)?\.txt$").unwrap();
        for name in &versions {
            assert!(dated.is_match(name), "{name}");
        }
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_problem_text_lists_ten_files_and_counts_the_rest() {
        let mut report = Integrity::default();
        assert!(report.problem("archive").is_none());
        report.damaged = (1..=10).map(|n| format!("photo{n}.jpg")).collect();
        let text = report.findings("archive").unwrap();
        assert!(text.starts_with("archive: 10 files are damaged"), "{text}");
        assert!(
            text.ends_with("photo10.jpg") && !text.contains("more"),
            "{text}"
        );
        report.damaged.push("photo11.jpg".into());
        let text = report.findings("archive").unwrap();
        assert!(text.ends_with("photo10.jpg and 1 more"), "{text}");
        assert!(!text.contains("photo11"));
    }
    #[test]
    fn damage_says_how_to_settle_it_and_never_claims_another_copy() {
        let mut report = Integrity {
            damaged: vec!["alice/files/report.txt".into()],
            ..Default::default()
        };
        let text = report.problem("USB Nextcloud").unwrap();
        assert!(!text.contains("other copy"), "{text}");
        // The choice exactly as the recovery menu shows it.
        assert!(
            text.contains("choose \"Fix damaged backup copies\""),
            "{text}"
        );
        assert!(
            text.contains("accept that this saved copy is lost"),
            "{text}"
        );
        report.damaged.clear();
        report.missing = vec!["alice/files/gone.txt".into()];
        let text = report.problem("USB Nextcloud").unwrap();
        assert!(
            text.contains(
                "USB Nextcloud: 1 file that was backed up and checked before is now missing"
            ) && text.starts_with(&settle_advice())
                && text.ends_with(SETTLE_MORE),
            "{text}"
        );
    }
    /// The reason is cut at 300 characters wherever it is shown; the action
    /// (the command and the menu choice) survives the cut, however long the file list.
    #[test]
    fn the_way_to_settle_damage_survives_the_300_character_cut() {
        let report = Integrity {
            damaged: (1..=3)
                .map(|n| {
                    format!("library/admin/2024/Family-Holiday-Album-{n}/IMG_2024010{n}_120000.JPG")
                })
                .collect(),
            ..Default::default()
        };
        let archive = common::sanitize(&report.problem("HDD archive").unwrap());
        let usb = common::sanitize(&sentences([
            INTEGRITY.to_string(),
            settle(&report.findings("USB photo").unwrap()),
        ]));
        for shown in [archive, usb] {
            assert!(shown.chars().count() <= 300, "{shown}");
            assert!(
                shown.contains(
                    "sudo bash install.sh --recover  and choose \"Fix damaged backup copies\""
                ),
                "{shown}"
            );
        }
        // The dashboard prefixes the stage ("Failed while …: "); still well inside.
        assert!(INTEGRITY.len() + settle_advice().len() < 160);
    }
    #[test]
    fn backup_bookkeeping_is_not_part_of_the_tree() {
        let root = scratch("tree-files");
        write(&root.join("upload/photo.jpg"), b"photo");
        write(&root.join(LEDGER), b"{}");
        write(&root.join(".neko-ledger.lock"), b"");
        write(&root.join(".neko-ledger.json.123.tmp"), b"");
        write(&root.join(NAMES), b"{}");
        write(&latest_marker(&root.join("upload/photo.jpg")), b"");
        write(
            &root.join("upload").join(partial_name("photo.jpg")),
            b"half",
        );
        write(
            &root
                .join(QUARANTINE)
                .join("20260101T000000Z/upload/photo.jpg"),
            b"damaged",
        );
        let keys: Vec<String> = tree_files(&root)
            .unwrap()
            .into_iter()
            .map(|(k, _)| k)
            .collect();
        assert_eq!(keys, ["upload/photo.jpg"]);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn an_audit_counts_every_file_without_a_checksum() {
        let root = scratch("audit-count");
        write(&root.join("upload/a.jpg"), b"a");
        write(&root.join("upload/b.jpg"), b"b");
        let ledger = Ledger::open(&root).unwrap();
        let mut report = Integrity::default();
        audit(&root, &ledger, &mut report).unwrap();
        assert_eq!(report.unverified, 2);
        assert!(report.damaged.is_empty() && report.missing.is_empty());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_name_kept_only_on_the_usb_drive_still_counts_on_exfat() {
        let root = scratch("case-kept-only");
        let cloud = root.join("cloud");
        let usb = root.join("usb");
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/Documents/report.pdf"), b"old");
        copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        // The folder is renamed to lower case in Nextcloud and nothing of the old
        // spelling is left there: only the USB drive (add-only) still has it, and that
        // alone must keep the new file out of a merged folder.
        fs::remove_dir_all(cloud.join("alice/files/Documents")).unwrap();
        write(&cloud.join("alice/files/documents/report.pdf"), b"new");
        let fat = copy_cloud(&cloud, &usb, true, true, Check::Quick, None).unwrap();
        assert_eq!(fat.refused, ["alice/documents/report.pdf"]);
        assert_eq!(fat.copied, 0);
        assert_eq!(
            fs::read(usb.join("nextcloud/alice/files/Documents/report.pdf")).unwrap(),
            b"old"
        );
        assert!(!usb.join("nextcloud/alice/files/documents").exists());
        fs::remove_dir_all(root).unwrap();
    }
    fn dated(path: &Path, when: std::time::SystemTime) {
        fs::File::options()
            .write(true)
            .open(path)
            .unwrap()
            .set_modified(when)
            .unwrap();
    }
    const DAY: Duration = Duration::from_secs(86400);
    #[test]
    fn a_copy_dated_in_the_future_is_compared_not_trusted() {
        let root = scratch("future-copy");
        let (src, dst) = (root.join("src/a.jpg"), root.join("dst/a.jpg"));
        write(&src, b"photo");
        add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap();
        // The copy was written while the clock was a day ahead; then the photo changes
        // (same size). Its date would say it was copied after the change.
        dated(&dst, std::time::SystemTime::now() + DAY);
        thread::sleep(Duration::from_millis(20));
        write(&src, b"PHOTO");
        assert_eq!(
            add_only_copy(&src, &dst, true, 0o644, Check::Quick).unwrap(),
            Added::Version
        );
        let _ = fs::remove_dir_all(root);
    }
    /// `base`/eee.../fff (folders of 200 bytes, then one to make up the rest): a folder
    /// whose path is `len` bytes long, as a deep folder tree synced from Windows can be.
    fn deep_folder(base: &Path, len: usize) -> PathBuf {
        let mut folder = base.to_path_buf();
        while folder.as_os_str().len() + 201 + 1 < len {
            folder.push("e".repeat(200));
        }
        let rest = len - folder.as_os_str().len() - 1;
        folder.push("f".repeat(rest));
        fs::create_dir_all(&folder).unwrap();
        folder
    }
    #[test]
    fn files_too_deep_are_counted_in_words_that_fit_the_count() {
        let two = too_long_said(&PHOTOS, &["a/1.jpg".into(), "a/2.jpg".into()]);
        assert!(
            two.starts_with("2 photos and videos were not backed up: the folders they are in have"),
            "{two}"
        );
        assert!(two.contains("Move them into"), "{two}");
        let one = too_long_said(&FILES, &["a/1.txt".into()]);
        assert!(
            one.starts_with("1 file was not backed up: the folder it is in has"),
            "{one}"
        );
    }
    /// A file that fits where it is but whose copy (or the partial copy beside it) would be
    /// longer than Linux allows is left out and named, instead of stopping the whole run
    /// with "File name too long" so that nothing after it is backed up.
    #[test]
    fn a_file_too_deep_for_the_backup_is_named_and_the_rest_is_copied() {
        let root = scratch("too-deep");
        // Nextcloud: the USB drive's folder is longer than the files' own.
        let (cloud, usb) = (root.join("c"), root.join("usb-drive"));
        fs::create_dir_all(&usb).unwrap();
        let files = cloud.join("alice/files");
        let deep = deep_folder(&files.join("Deep"), 4070);
        write(&deep.join("a.txt"), b"deep");
        write(&files.join("later.txt"), b"later");
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(usb.join("nextcloud/alice/files/later.txt").is_file());
        assert_eq!(made.refused.len(), 1);
        assert!(made.refused[0].ends_with("/a.txt"));
        assert!(!made.complete());
        // The photo archive: its folder is longer than Immich's.
        let (immich, archive) = (root.join("i"), root.join("photo-archive"));
        let deep = deep_folder(&immich.join("library/admin"), 4070);
        write(&deep.join("a.jpg"), b"deep");
        write(&immich.join("upload/u/later.jpg"), b"later");
        dated(&deep.join("a.jpg"), std::time::SystemTime::now() - DAY);
        dated(
            &immich.join("upload/u/later.jpg"),
            std::time::SystemTime::now() - DAY,
        );
        let (copied, report) = archive_checked(&immich, &archive, true, 600, Check::Quick).unwrap();
        assert_eq!(copied, 1);
        assert_eq!(report.too_long.len(), 1);
        assert!(report.too_long[0].ends_with("/a.jpg"));
        let data = root.join("ssd");
        fs::create_dir_all(&data).unwrap();
        let said = archive_result(&data, &report, Check::Quick, "")
            .unwrap()
            .unwrap();
        assert!(
            said.contains("1 photo or video was not backed up: the folder it is in has")
                && said.contains("Move it into"),
            "{said}"
        );
        // The USB copy of the archive, onto a drive whose folder is longer still.
        let deep = deep_folder(&archive.join("library/admin"), 4070);
        write(&deep.join("b.jpg"), b"deep");
        let usb = root.join("usb-drive-with-a-longer-name");
        fs::create_dir_all(&usb).unwrap();
        let (_, report) = mirror(&archive, &usb, true, Check::Quick).unwrap();
        assert!(usb.join("upload/u/later.jpg").is_file());
        assert_eq!(report.too_long.len(), 1);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_photo_dated_ahead_is_archived_and_a_fresh_one_waits() {
        let root = scratch("future-photo");
        let (immich, archive) = (root.join("immich"), root.join("archive"));
        let now = std::time::SystemTime::now();
        for (name, when) in [
            ("ahead.jpg", now + DAY * 30),
            ("old.jpg", now - DAY),
            ("fresh.jpg", now),
        ] {
            write(&immich.join("upload/u").join(name), name.as_bytes());
            dated(&immich.join("upload/u").join(name), when);
        }
        let (copied, report) = archive_checked(&immich, &archive, true, 600, Check::Quick).unwrap();
        assert_eq!(copied, 2);
        assert!(report.problem("HDD archive").is_none());
        assert!(archive.join("upload/u/ahead.jpg").is_file());
        assert!(archive.join("upload/u/old.jpg").is_file());
        assert!(!archive.join("upload/u/fresh.jpg").exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_file_or_folder_removed_during_the_walk_is_passed_over() {
        let root = scratch("vanished");
        write(&root.join("here.jpg"), b"x");
        let mut seen = vec![];
        walk_listed(
            vec![
                root.join("deleted.jpg"),
                root.join("renamed-folder"),
                root.join("here.jpg"),
            ],
            &mut |p| {
                seen.push(p.to_path_buf());
                Ok(())
            },
        )
        .unwrap();
        assert_eq!(seen, [root.join("here.jpg")]);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_file_moved_aside_is_saved_in_the_checksum_list_at_once() {
        let root = scratch("aside-saved");
        let nc = root.join("nextcloud");
        write(&root.join("src/Projects"), b"a file");
        keep(&root.join("src/Projects"), &nc, "alice/files/Projects");
        let mut ledger = Ledger::open(&nc).unwrap();
        let history = nc.join("alice").join(REPLACED).join("T");
        move_aside(
            &nc.join("alice/files/Projects"),
            &nc.join("alice/files"),
            &history,
            &mut ledger,
            &nc,
        )
        .unwrap();
        // The run stops before its end (the list is not saved there): the move is kept.
        drop(ledger);
        let saved = Ledger::read(&nc).unwrap();
        assert!(saved.get("alice/files/Projects").is_none());
        assert!(saved.get(&format!("alice/{REPLACED}/T/Projects")).is_some());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_name_that_is_not_text_is_left_out_not_fatal() {
        use std::os::unix::ffi::OsStrExt;
        let root = scratch("not-utf8");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/ok.txt"), b"fine");
        let odd = std::ffi::OsStr::from_bytes(b"caf\xe9.txt");
        write(&cloud.join("alice/files").join(odd), b"latin-1 name");
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!(made.copied, 1);
        assert_eq!(made.refused, ["alice/caf\u{fffd}.txt"]);
        assert!(!made.complete());
        assert!(usb.join("nextcloud/alice/files/ok.txt").is_file());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_full_drive_removes_the_oldest_snapshots_but_keeps_the_newest() {
        let root = scratch("make-room");
        for name in ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"] {
            fs::create_dir_all(root.join(name)).unwrap();
            fs::set_permissions(root.join(name), fs::Permissions::from_mode(0o700)).unwrap();
            fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
        }
        // Each snapshot takes 40 of the drive's 130.
        let count = || common::complete_snapshots(&root).unwrap().len() as u128;
        let free = || Ok(130 - 40 * count());
        let size = |_: &str| 40;
        let short = |have: u128| format!("short: {have} free");
        assert!(make_room_with(&root, 10, &[], &free, &size, &short)
            .unwrap()
            .is_empty());
        let removed = make_room_with(&root, 50, &[], &free, &size, &short).unwrap();
        assert_eq!(removed, ["snapshot-100-1"]);
        assert_eq!(names(&root), ["snapshot-200-1", "snapshot-300-1"]);
        // Two of the seven snapshots the settings keep are left: the run says so, rather than
        // ending "pass" with a week of history believed to be there.
        let said = short_history(&root, &removed, 7).unwrap().unwrap();
        let said = said[0].as_str().unwrap();
        assert!(said.contains("1 older app backup was deleted"), "{said}");
        assert!(said.contains("keep 7 backups"), "{said}");
        assert!(said.ends_with("left now: 2"), "{said}");
        // Nothing removed, or as many left as the settings keep: nothing to say.
        assert_eq!(short_history(&root, &[], 7).unwrap(), None);
        assert_eq!(short_history(&root, &removed, 2).unwrap(), None);
        // Every snapshot is kept (0), or the count was refused (0 too): the one removed
        // for room was one the settings kept, so it is said.
        let said = short_history(&root, &removed, 0).unwrap().unwrap();
        assert_eq!(
            said[0],
            "The drive your backups are on was short of space, so 1 older app backup was deleted to make room for tonight's backup. 2 backups are left now"
        );
        assert_eq!(short_history(&root, &[], 0).unwrap(), None);
        // The backup then fails: its reason says the older one went for nothing, and is
        // left alone when nothing was removed.
        let failed = failed_after_room(&root, &removed, Error::new("Source changed"));
        assert_eq!(
            failed.to_string(),
            "Source changed. Before it failed, 1 older backup was deleted to make room on the drive your backups are on. Backups that are left: 2. Free up space there"
        );
        let plain = failed_after_room(&root, &[], Error::new("Source changed"));
        assert_eq!(plain.to_string(), "Source changed");
        let _ = fs::remove_dir_all(root);
    }
    /// A drive too full even without the older backups (the films fill it) keeps them all:
    /// removing every backup but the newest would not let the run succeed anyway.
    #[test]
    fn a_drive_too_full_even_without_the_older_backups_keeps_them() {
        let root = scratch("make-no-room");
        for name in ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"] {
            finished(&root, name);
        }
        let count = || common::complete_snapshots(&root).unwrap().len() as u128;
        let free = || Ok(130 - 40 * count());
        let size = |_: &str| 40;
        let short = |have: u128| format!("short: {have} free");
        // 10 free, 80 more with the two older ones gone: 100 can never be had.
        let error = make_room_with(&root, 100, &[], &free, &size, &short).unwrap_err();
        assert_eq!(
            error.to_string(),
            "short: 10 free. No older backup was deleted: even deleting all of them except the newest, which is always kept, would not free enough space. Free up space on that drive"
        );
        assert_eq!(names(&root).len(), 3);
        // 90 can: both older ones go, the newest stays.
        let removed = make_room_with(&root, 90, &[], &free, &size, &short).unwrap();
        assert_eq!(removed, ["snapshot-100-1", "snapshot-200-1"]);
        // Only the newest is left and the drive is short again: nothing more to remove.
        let error = make_room_with(&root, 100, &[], &free, &size, &short).unwrap_err();
        assert!(
            error
                .to_string()
                .starts_with("short: 90 free. There is no older backup that could be deleted"),
            "{error}"
        );
        assert_eq!(names(&root), ["snapshot-300-1"]);
        // A removal that gives nothing back (Btrfs under snapper) stops the removing: one
        // backup goes, not all but the newest, and the run says what went for it.
        for name in ["snapshot-100-1", "snapshot-200-1"] {
            finished(&root, name);
        }
        let stuck = || Ok(10u128);
        let error = make_room_with(&root, 50, &[], &stuck, &size, &short).unwrap_err();
        assert_eq!(
            error.to_string(),
            "short: 10 free. Before it failed, 1 older backup was deleted to make room on the drive your backups are on. Backups that are left: 2. Free up space there"
        );
        // What a snapshot takes on the drive is measured from its files.
        fs::write(root.join("snapshot-300-1/big.db"), vec![7u8; 1 << 20]).unwrap();
        assert!(tree_bytes(&root.join("snapshot-300-1")) >= 1 << 20);
        assert_eq!(tree_bytes(&root.join("missing")), 0);
        let _ = fs::remove_dir_all(root);
    }
    /// A finished snapshot in `root`, as a job publishes it.
    fn finished(root: &Path, name: &str) {
        fs::create_dir_all(root.join(name)).unwrap();
        fs::set_permissions(root.join(name), fs::Permissions::from_mode(0o700)).unwrap();
        fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
    }
    /// Older backups are removed only once a new one is finished and published, and the
    /// last usable one never goes.
    #[test]
    fn a_snapshot_that_failed_leaves_nothing_behind() {
        let root = scratch("failed-stage");
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        let stage = stage_snapshot(&root).unwrap();
        fs::write(stage.payload.join("big.db"), vec![0u8; 4096]).unwrap();
        let half_made = stage.dir.clone();
        let failed = publish_snapshot(
            &root,
            &stage,
            &[],
            || Err(Error::new("no")),
            &json!({}),
            1,
            &[],
        );
        assert!(failed.is_err());
        drop(stage); // the run ends
        assert!(!half_made.exists());
        // A published one stays.
        let stage = stage_snapshot(&root).unwrap();
        publish_snapshot(&root, &stage, &[], || Ok(()), &json!({}), 1, &[]).unwrap();
        let name = stage.name.clone();
        drop(stage);
        assert!(root.join(&name).join("manifest.json").is_file());
        fs::remove_dir_all(&root).unwrap();
    }
    #[test]
    fn older_snapshots_go_only_after_a_new_one_is_published_and_never_the_last_one() {
        let root = scratch("prune-after");
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        for name in ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"] {
            finished(&root, name);
        }
        let old = ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"];
        // A run that fails before it is published (here: its last check of the drives)
        // removes nothing, though the settings keep only one.
        let stage = stage_snapshot(&root).unwrap();
        let failed = publish_snapshot(
            &root,
            &stage,
            &[],
            || Err(Error::new("the drive went away")),
            &json!({}),
            1,
            &[],
        );
        assert!(failed.is_err());
        assert_eq!(
            common::complete_snapshots(&root)
                .unwrap()
                .iter()
                .map(|(_, name)| name.as_str())
                .collect::<Vec<_>>(),
            old
        );
        // Starting the next run clears the half-made one, and still none of the finished ones.
        let stage = stage_snapshot(&root).unwrap();
        assert_eq!(common::complete_snapshots(&root).unwrap().len(), 3);
        // The run that succeeds: only now the older ones go, and the new one is the one kept.
        publish_snapshot(&root, &stage, &[], || Ok(()), &json!({}), 1, &[]).unwrap();
        assert_eq!(names(&root), std::slice::from_ref(&stage.name));
        // With one backup left and a run that fails, that one stays: the count never
        // takes the last usable backup.
        let next = stage_snapshot(&root).unwrap();
        assert!(publish_snapshot(
            &root,
            &next,
            &[],
            || Err(Error::new("no")),
            &json!({}),
            1,
            &[]
        )
        .is_err());
        assert_eq!(common::complete_snapshots(&root).unwrap().len(), 1);
        assert!(root.join(&stage.name).join("manifest.json").is_file());
        // Nor does pruning by itself, with nothing new published, go below what is kept,
        // or ever remove the newest (a count of 1 with the newest named or not).
        assert!(common::prune_snapshots(&root, 1, None, &[])
            .unwrap()
            .is_empty());
        assert!(common::prune_snapshots(&root, 1, Some(&stage.name), &[])
            .unwrap()
            .is_empty());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_count_is_one_to_seven_and_an_earlier_count_only_when_setup_marked_it() {
        let (yes, no) = (json!(true), Value::Null);
        for count in 1..=7u64 {
            assert_eq!(keep_count(&json!(count), &no, "app_backup"), (count, None));
        }
        // An older setting, marked by setup: kept to as it was (0: every snapshot).
        for count in [0u64, 8, 14, 3650] {
            assert_eq!(keep_count(&json!(count), &yes, "app_backup"), (count, None));
        }
        // Not marked, or no count at all: refused, and nothing is removed (0).
        for wrong in [
            json!(0),
            json!(8),
            json!(3650),
            json!(-1),
            json!(3.5),
            json!("3"),
            Value::Null,
        ] {
            let (keep, why) = keep_count(&wrong, &no, "host_backup");
            assert_eq!(keep, 0, "{wrong}");
            let why = why.unwrap();
            assert!(
                why.contains(&format!(
                    "is {wrong}, but it must be a whole number from 1 to 7"
                )),
                "{why}"
            );
            assert!(
                why.contains("No older backup was deleted")
                    && why.contains("(\"keep_snapshots\" under \"host_backup\")"),
                "{why}"
            );
        }
        assert_eq!(keep_count(&json!(3651), &yes, "app_backup").0, 0);
        // A refused count removes nothing even from a folder full of snapshots.
        let root = scratch("refused-count");
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        for name in ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"] {
            finished(&root, name);
        }
        let (keep, _) = keep_count(&json!(30), &no, "app_backup");
        assert!(common::prune_snapshots(&root, keep, None, &[])
            .unwrap()
            .is_empty());
        assert_eq!(common::complete_snapshots(&root).unwrap().len(), 3);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_failed_runs_half_made_snapshot_is_removed_at_the_next_start() {
        let root = scratch("stale-stage");
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        let stale = root.join(".snapshot-10-1.partial");
        fs::create_dir_all(stale.join("payload")).unwrap();
        fs::set_permissions(&stale, fs::Permissions::from_mode(0o700)).unwrap();
        fs::write(stale.join("payload/big.db"), b"a whole snapshot").unwrap();
        let stage = stage_snapshot(&root).unwrap();
        assert!(!stale.exists());
        assert_eq!(names(&root), [format!(".{}.partial", stage.name)]);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_cut_off_database_dump_is_cleared_but_a_running_one_is_not() {
        let root = scratch("stale-dump");
        let old = root.join("immich-20260101T000000Z.sql.part");
        let running = root.join("immich-20260102T000000Z.sql.part");
        for path in [&old, &running] {
            write(path, b"partial");
        }
        write(&root.join("immich-20260101T000000Z.sql"), b"kept");
        write(&root.join("mine.sql.part"), b"kept");
        dated(
            &old,
            std::time::SystemTime::now() - Duration::from_secs(7200),
        );
        clear_stale_dumps("immich", &root, common::now()).unwrap();
        assert_eq!(
            names(&root),
            [
                "immich-20260101T000000Z.sql",
                "immich-20260102T000000Z.sql.part",
                "mine.sql.part"
            ]
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_database_dump_has_its_own_time_limit_inside_the_container() {
        let root = scratch("dump-script");
        let fake = |name: &str, body: &str| {
            write(&root.join(name), format!("#!/bin/sh\n{body}\n").as_bytes());
            fs::set_permissions(root.join(name), fs::Permissions::from_mode(0o755)).unwrap();
        };
        fake("pg_dump", "echo pg_dump \"$@\"");
        let path = format!("{}", root.display());
        let run = || {
            let out = Command::new("/bin/sh")
                .args(["-ec", DUMP_SCRIPT])
                .env("PATH", &path)
                .env("POSTGRES_USER", "u")
                .env("POSTGRES_DB", "d")
                .output()
                .unwrap();
            String::from_utf8_lossy(&out.stdout).trim().to_string()
        };
        // Without `timeout` in the image the dump runs with no time limit inside.
        assert_eq!(run(), "pg_dump -U u -d d --no-owner --no-acl");
        fake("timeout", "echo timeout \"$@\"");
        assert_eq!(run(), "timeout 1780 pg_dump -U u -d d --no-owner --no-acl");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn only_an_update_cut_off_half_way_holds_the_nightly_backups() {
        let root = scratch("unfinished-update");
        let journal = root.join("maintenance-resume.json");
        assert!(no_unfinished_update_at(&journal).is_ok());
        for (phase, waits) in [
            ("snapshot", false),
            ("backed_up", false),
            ("committed", false),
            ("updating", true),
            ("restoring", true),
        ] {
            fs::write(&journal, json!({"phase": phase}).to_string()).unwrap();
            assert_eq!(no_unfinished_update_at(&journal).is_err(), waits, "{phase}");
        }
        fs::write(&journal, b"{not json").unwrap();
        let error = no_unfinished_update_at(&journal).unwrap_err().to_string();
        assert!(error.contains("couldn't read its record"), "{error}");
        // The settings backup is never held back by it.
        let host = include_str!("host_snapshot.rs");
        assert!(!host.contains(&["backup::no_unfinished", "_update()"].concat()));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn damage_found_on_the_usb_drive_still_reads_as_damage_if_unmounting_fails() {
        let copy: Result<()> = Err(Error::new(&sentences([INTEGRITY, "2 HDD archive files"])));
        let failed = common::first_error(copy, Err(Error::new("umount failed")));
        let said = failed.unwrap_err().to_string();
        assert!(said.starts_with(INTEGRITY), "{said}");
        assert!(said.contains("umount failed"), "{said}");
        let source = include_str!("backup.rs");
        let body = &source[source.find(&["fn usb", "_copy("].concat()).unwrap()..];
        assert!(body.contains("common::first_error(result, unmounted)"));
    }
    #[test]
    fn the_weekly_copy_lets_the_shared_lock_go_before_copying() {
        let source = include_str!("backup.rs");
        let weekly = &source[source.find(&["pub fn ", "weekly("].concat()).unwrap()..];
        let weekly = &weekly[..weekly.find("\n}\n").unwrap()];
        // The lock is held only inside no_monthly_run, and a failure there is reported.
        assert!(!weekly.contains("let _recovery"));
        assert!(weekly.contains("execute(Some(&data), \"external\""));
        let check = &source[source.find(&["fn usb", "_copy("].concat()).unwrap()..];
        assert!(!check[..check.find("\n}\n").unwrap()].contains("coordinate("));
        for (state, busy) in [
            ("activating\n", true),
            ("active", true),
            ("deactivating", true),
            ("inactive\n", false),
            ("failed", false),
            ("", false),
        ] {
            assert_eq!(service_busy(state), busy, "{state}");
        }
    }
    #[test]
    fn a_long_list_of_what_was_left_out_never_loses_the_last_success() {
        // 50 long Nextcloud paths make a report over the read limit; it is shortened so the
        // next run does not read it as {} and lose its last success.
        let root = scratch("long-report");
        let data = root.join("ssd");
        let path = data.join("reports/jobs/external.json");
        let long = |n: usize| format!("alice/files/{}/{n}.jpg", "Holiday photos 2024 ".repeat(80));
        let missing = CloudCopy {
            skipped: 50,
            skipped_files: (0..50).map(long).collect(),
            ..Default::default()
        }
        .missing()
        .unwrap();
        let old = json!({"job":"external","status":"pass","last_success":160.0});
        let row = running_row("external", 200.0, &old);
        let result: Result<Outcome> = Ok(Outcome {
            partial: Some(missing.clone()),
        });
        let unfitted = settled_report(row.clone(), &old, &result, &gave_way);
        assert!(serde_json::to_vec(&unfitted).unwrap().len() > common::REPORT_LIMIT);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(
            &path,
            serde_json::to_vec(&report_that_fits(unfitted)).unwrap(),
        )
        .unwrap();
        let read = common::json(&path, common::REPORT_LIMIT);
        assert_eq!(read["last_success"], 160.0);
        assert_eq!(read["status"], "partial");
        assert_eq!(read["missing"]["in_use"], 50);
        assert!(!read["missing"]["files"].as_array().unwrap().is_empty());
        // A short one is kept as it is.
        let short = settled_report(row, &old, &result, &gave_way);
        let mut small = short.clone();
        small["missing"]["files"] = json!(["a.jpg"]);
        assert_eq!(report_that_fits(small.clone()), small);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_clock_put_back_keeps_the_last_success() {
        let now = 1_800_000_000.0;
        let row = running_row("archive", now, &json!({"last_success": now + 86400.0}));
        assert_eq!(row["last_success"], now + 86400.0);
        assert!(running_row("archive", now, &json!({}))["last_success"].is_null());
        // The nights a failed monthly run was tried again, only while it is set to retry.
        let failed = json!({"status": "fail", "retries": 2, "retry_at": "the monthly update tries again on x"});
        assert_eq!(running_row("maintenance", now, &failed)["retries"], 2);
        let passed = json!({"status": "pass", "retries": 2});
        assert!(running_row("maintenance", now, &passed)
            .get("retries")
            .is_none());
    }

    fn bytes_read() -> u64 {
        let io = fs::read_to_string("/proc/thread-self/io").unwrap();
        io.lines()
            .find_map(|l| l.strip_prefix("rchar: "))
            .unwrap()
            .trim()
            .parse()
            .unwrap()
    }
    #[test]
    fn the_monthly_check_reads_each_hdd_copy_once_and_still_sees_a_change() {
        // Without this, the monthly check would read the HDD archive three times (archive
        // step, its audit, the USB check), which on a big library takes the whole night.
        let root = scratch("read-once");
        let (ssd, hdd, usb) = (root.join("ssd"), root.join("hdd/archive"), root.join("usb"));
        let size = 4usize << 20;
        let old = std::time::SystemTime::now() - Duration::from_secs(3600);
        for i in 0..6 {
            let p = ssd.join(format!("upload/u/{i}.jpg"));
            write(&p, &vec![i as u8; size]);
            fs::File::options()
                .write(true)
                .open(&p)
                .unwrap()
                .set_modified(old)
                .unwrap();
        }
        fs::create_dir_all(&usb).unwrap();
        archive_checked(&ssd, &hdd, true, 600, Check::Quick).unwrap();
        mirror(&hdd, &usb, true, Check::Quick).unwrap();
        let payload = (6 * size) as u64;
        let once = read_once();
        let before = bytes_read();
        archive_checked(&ssd, &hdd, true, 600, Check::Full).unwrap();
        let archived = bytes_read();
        // A copy on the HDD that changes after the archive step is read again (its times
        // differ), so the USB check still finds it damaged.
        let changed = hdd.join("upload/u/3.jpg");
        let at = fs::metadata(&changed).unwrap().modified().unwrap();
        fs::write(&changed, vec![9u8; size]).unwrap();
        fs::File::options()
            .write(true)
            .open(&changed)
            .unwrap()
            .set_modified(at)
            .unwrap();
        let (_, report) = mirror(&hdd, &usb, true, Check::Full).unwrap();
        let mirrored = bytes_read();
        drop(once);
        // Archive step: the SSD original and the HDD copy once each (the audit reads
        // nothing more). USB check: the USB copies, plus the one HDD copy that changed.
        let slack = payload / 4;
        assert!(
            archived - before <= 2 * payload + slack,
            "archive read {}",
            archived - before
        );
        assert!(
            mirrored - archived <= payload + size as u64 + slack,
            "mirror read {}",
            mirrored - archived
        );
        assert_eq!(report.damaged, vec!["upload/u/3.jpg".to_string()]);
        // Outside the monthly check nothing is kept: every read is a real one.
        assert!(READ_ONCE.lock().unwrap().is_none());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_immich_database_copy_waits_for_an_unfinished_update() {
        let source = include_str!("backup.rs");
        let body = &source[source.find(&["pub fn ", "preservation("].concat()).unwrap()..];
        let at = |s: &str| body.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(at("no_unfinished_update()") < at("database(\n"));
        // Immich is not paused then (its way back starts it), and the photos are still
        // copied before the job says why the database copy waits.
        assert!(at("no_unfinished_update()") < at("paused_backup("));
        let refused = &body[at("no_unfinished_update()")..at("paused_backup(")];
        assert!(refused.find("archive_step(").unwrap() < refused.find("return Err(e)").unwrap());
    }
    fn tick() {
        std::thread::sleep(Duration::from_millis(1100));
    }
    fn lists(root: &Path) -> Vec<String> {
        let folder = root.join(inventory::FOLDER);
        if folder.is_dir() {
            names(&folder)
                .into_iter()
                .filter(|n| inventory::inventory_name(n))
                .collect()
        } else {
            vec![]
        }
    }
    fn hour_ago(path: &Path) {
        dated(
            path,
            std::time::SystemTime::now() - Duration::from_secs(3600),
        );
    }
    #[test]
    fn a_damaged_first_copy_still_gets_the_edit_saved_and_the_damage_reported() {
        let root = scratch("damaged-then-edited");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        let doc = cloud.join("alice/files/report.txt");
        write(&doc, b"version one");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        // Bit rot on the USB copy, then the user edits the file.
        fs::write(usb.join("nextcloud/alice/files/report.txt"), b"versiXn one").unwrap();
        tick();
        write(&doc, b"version two, edited");
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!(made.versions, 1);
        assert_eq!(made.integrity.damaged, ["alice/files/report.txt"]);
        let folder = usb.join("nextcloud/alice/files");
        let version = names(&folder)
            .into_iter()
            .find(|n| n.starts_with("report.neko-2"))
            .expect("the edit is saved as a dated version");
        assert_eq!(
            fs::read(folder.join(&version)).unwrap(),
            b"version two, edited"
        );
        let ledger = Ledger::read(&usb.join("nextcloud")).unwrap();
        assert!(ledger.get(&format!("alice/files/{version}")).is_some());
        // Next week (no change): nothing new, the damage still reported.
        tick();
        let again = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert_eq!(again.versions, 0);
        assert!(again
            .integrity
            .damaged
            .contains(&"alice/files/report.txt".to_string()));
        // The photo archive does the same for an edited sidecar.
        let (lib, hdd) = (root.join("lib"), root.join("hdd"));
        let side = lib.join("library/admin/IMG_1.jpg.xmp");
        write(&side, b"rating 1");
        hour_ago(&side);
        archive_checked(&lib, &hdd, true, 600, Check::Quick).unwrap();
        // Bit rot changes no date.
        let rotted = hdd.join("library/admin/IMG_1.jpg.xmp");
        fs::write(&rotted, b"ratXng 1").unwrap();
        dated(
            &rotted,
            std::time::SystemTime::now() - Duration::from_secs(7200),
        );
        write(&side, b"rating 5");
        hour_ago(&side);
        let (_, checks) = archive_checked(&lib, &hdd, true, 600, Check::Quick).unwrap();
        assert_eq!(checks.damaged, ["library/admin/IMG_1.jpg.xmp"]);
        assert!(names(&hdd.join("library/admin"))
            .iter()
            .any(|n| n.starts_with("IMG_1.jpg.neko-2")));
        let _ = fs::remove_dir_all(root);
    }
    /// As the recovery menu's "accept that this saved copy is lost" leaves a tree (see
    /// recovery_wizard.accept_lost): the copy in neko-damaged, its entry retired.
    fn accept_lost(tree: &Path, key: &str) {
        let path = tree.join(LEDGER);
        let mut saved: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        let entry = saved["entries"][key].take();
        saved["entries"].as_object_mut().unwrap().remove(key);
        saved["retired"] = json!({ key: {"sha256": entry["sha256"], "size": 1, "retired_at": 1.0, "why": "lost"} });
        fs::write(&path, saved.to_string()).unwrap();
        let copy = tree.join(key);
        if copy.exists() {
            let aside = tree.join(QUARANTINE).join("20261026T000000Z").join(key);
            fs::create_dir_all(aside.parent().unwrap()).unwrap();
            fs::rename(copy, aside).unwrap();
        }
    }
    #[test]
    fn a_copy_accepted_as_lost_lets_the_monthly_check_pass_again() {
        let root = scratch("accepted-lost");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/report.txt"), b"version one");
        write(&cloud.join("alice/files/gone.txt"), b"deleted later");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        let tree = usb.join("nextcloud");
        // The only copy rots and the live file is edited; another saved copy disappears.
        fs::write(tree.join("alice/files/report.txt"), b"versiXn one").unwrap();
        fs::remove_file(tree.join("alice/files/gone.txt")).unwrap();
        fs::remove_file(cloud.join("alice/files/gone.txt")).unwrap();
        tick();
        write(&cloud.join("alice/files/report.txt"), b"version two");
        let found = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        let problem = found.integrity.problem("USB Nextcloud").unwrap();
        assert!(
            problem.contains("accept that this saved copy is lost"),
            "{problem}"
        );
        accept_lost(&tree, "alice/files/report.txt");
        accept_lost(&tree, "alice/files/gone.txt");
        tick();
        let full = copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert_eq!(
            full.integrity.problem("USB Nextcloud"),
            None,
            "{:?}",
            full.integrity
        );
        // The lost copy is kept aside; the current file is saved again; the record stays.
        assert!(tree
            .join(QUARANTINE)
            .join("20261026T000000Z/alice/files/report.txt")
            .is_file());
        assert_eq!(
            fs::read(tree.join("alice/files/report.txt")).unwrap(),
            b"version two"
        );
        let saved: Value = serde_json::from_slice(&fs::read(tree.join(LEDGER)).unwrap()).unwrap();
        assert_eq!(saved["retired"]["alice/files/gone.txt"]["why"], "lost");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_photo_archive_keeps_aside_a_file_that_became_a_folder_and_back() {
        let root = scratch("photo-shape");
        let (lib, hdd, usb) = (root.join("lib"), root.join("hdd"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        let trip = lib.join("library/admin/Trip");
        let run = |lib: &Path| {
            let (_, checks) = archive_checked(lib, &hdd, true, 600, Check::Quick).unwrap();
            assert_eq!(checks.problem("HDD archive"), None);
            let (_, mirrored) = mirror(&hdd, &usb, true, Check::Quick).unwrap();
            assert_eq!(mirrored.problem("HDD archive"), None, "{mirrored:?}");
            tick();
        };
        write(&trip, b"a file");
        hour_ago(&trip);
        run(&lib);
        fs::remove_file(&trip).unwrap();
        write(&trip.join("IMG_1.jpg"), b"photo");
        hour_ago(&trip.join("IMG_1.jpg"));
        run(&lib);
        fs::remove_dir_all(&trip).unwrap();
        write(&trip, b"a file again");
        hour_ago(&trip);
        run(&lib);
        for tree in [&hdd, &usb] {
            assert_eq!(
                fs::read(tree.join("library/admin/Trip")).unwrap(),
                b"a file again"
            );
            let kept: Vec<_> = tree_files(&tree.join(REPLACED))
                .unwrap()
                .into_iter()
                .map(|(k, _)| k.split_once('/').unwrap().1.to_string())
                .collect();
            assert_eq!(kept.len(), 2, "{kept:?}");
            assert!(kept.contains(&"library/admin/Trip".to_string()));
            assert!(kept.contains(&"library/admin/Trip/IMG_1.jpg".to_string()));
        }
        let (_, full) = archive_checked(&lib, &hdd, true, 600, Check::Full).unwrap();
        assert_eq!(full.problem("HDD archive"), None);
        let (_, full) = mirror(&hdd, &usb, true, Check::Full).unwrap();
        assert_eq!(full.problem("HDD archive"), None, "{full:?}");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_run_that_finds_nothing_changed_writes_no_new_list() {
        let root = scratch("same-list");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/a.txt"), b"a");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        tick();
        // The monthly check right after the weekly copy: the same files.
        copy_cloud(&cloud, &usb, true, false, Check::Full, None).unwrap();
        assert_eq!(lists(&usb.join("nextcloud")).len(), 1);
        tick();
        write(&cloud.join("alice/files/b.txt"), b"b");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert_eq!(lists(&usb.join("nextcloud")).len(), 2);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_partial_copy_left_by_a_cut_off_run_is_removed() {
        let root = scratch("stale-part");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/a.txt"), b"a");
        // Cut off while copying big.iso, which was deleted before the next run.
        let part = usb
            .join("nextcloud/alice/files")
            .join(partial_name("big.iso"));
        write(&part, b"half a file");
        let mine = usb.join("nextcloud/alice/files/notes.neko-part");
        write(&mine, b"not one of ours");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        assert!(!part.exists());
        assert!(mine.exists());
        // In the photo archive and its USB copy too.
        let (lib, hdd, copy) = (root.join("lib"), root.join("hdd"), root.join("usb2"));
        fs::create_dir_all(&copy).unwrap();
        write(&lib.join("upload/u/a.jpg"), b"a");
        hour_ago(&lib.join("upload/u/a.jpg"));
        for tree in [&hdd, &copy] {
            write(&tree.join("upload/u").join(partial_name("b.jpg")), b"half");
        }
        archive_checked(&lib, &hdd, true, 600, Check::Quick).unwrap();
        mirror(&hdd, &copy, true, Check::Quick).unwrap();
        for tree in [&hdd, &copy] {
            assert_eq!(names(&tree.join("upload/u")), ["a.jpg"]);
        }
        let _ = fs::remove_dir_all(root);
    }
    /// Nextcloud's writers running, as the weekly copy finds them.
    fn nextcloud_up() -> FakeImmich {
        let fake = FakeImmich::default();
        fake.running.borrow_mut().extend([
            ("nextcloud".to_string(), "c".repeat(64)),
            ("cron".to_string(), "d".repeat(64)),
        ]);
        fake
    }
    #[test]
    fn a_file_renamed_during_the_weekly_copy_is_on_the_usb_drive_as_its_database_names_it() {
        let root = scratch("cloud-pause");
        let (cloud, usb, journal) = (
            root.join("cloud"),
            root.join("usb"),
            root.join("nextcloud-resume.json"),
        );
        write(&cloud.join("alice/files/plan.odt"), b"plan");
        fs::create_dir_all(&usb).unwrap();
        let copy = || copy_cloud(&cloud, &usb, true, false, Check::Quick, None);
        let first = copy().unwrap();
        // Renamed after the first pass, while Nextcloud still runs: its database names the
        // new name only. Made apart with Nextcloud running, the dump and the copy could
        // disagree, and the USB drive could lack the file the dump names.
        fs::rename(
            cloud.join("alice/files/plan.odt"),
            cloud.join("alice/files/final.odt"),
        )
        .unwrap();
        let fake = nextcloud_up();
        let dump = root.join("nextcloud.sql");
        let (second, problem) = paused_cloud(
            &fake,
            &journal,
            || Ok(fs::File::create(root.join("lock"))?),
            || {
                assert!(
                    fake.paused() && journal.is_file(),
                    "the dump waits for the pause"
                );
                let mut names = names(&cloud.join("alice/files"));
                names.sort();
                fs::write(&dump, names.join("\n"))?;
                Ok(())
            },
            || {
                assert!(fake.paused(), "the last pass runs with Nextcloud paused");
                copy()
            },
        );
        let copied = second.unwrap().unwrap().after(first);
        assert_eq!(problem, None);
        assert_eq!(copied.copied, 2);
        for name in fs::read_to_string(&dump).unwrap().lines() {
            assert!(
                usb.join("nextcloud/alice/files").join(name).is_file(),
                "{name}"
            );
        }
        // Started again, and the journal that would have done it after a power cut is gone.
        assert_eq!(
            *fake.done.borrow(),
            ["stop c", "stop d", "start c", "start d"]
        );
        assert!(!journal.exists());
        let _ = fs::remove_dir_all(root);
    }
    /// The paused pass's watch acts only on a pass still going at its limit, and the
    /// weekly copy watches that pass (a NAS folder that stops answering).
    #[test]
    fn a_paused_pass_that_never_ends_is_ended_at_its_limit() {
        let watch = |held: bool| {
            let (said, heard) = std::sync::mpsc::channel();
            let guard = unless_done_within(Duration::from_millis(50), move || {
                said.send(()).unwrap();
            });
            if !held {
                drop(guard);
                return heard.recv_timeout(Duration::from_millis(300)).is_ok();
            }
            heard.recv_timeout(Duration::from_secs(20)).is_ok()
        };
        assert!(watch(true));
        assert!(!watch(false));
        let source = include_str!("backup.rs");
        let copy = &source[source.find("fn cloud_to_usb(").unwrap()..];
        let watched = copy.find("unless_done_within(PAUSED_PASS_LIMIT").unwrap();
        assert!(copy.find("paused_cloud(").unwrap() < watched);
        assert!(watched < copy.find("run.still()?;\n                copy()").unwrap());
        assert!(PASS_HUNG.len() <= 300);
    }
    #[test]
    fn nextcloud_is_started_again_whatever_the_paused_pass_meets() {
        let root = scratch("cloud-pause-fails");
        let journal = root.join("nextcloud-resume.json");
        // The dump fails: said (the week is incomplete), the files still copied, Nextcloud back.
        let fake = nextcloud_up();
        let (second, problem) = paused_cloud(
            &fake,
            &journal,
            || Ok(fs::File::create(root.join("lock"))?),
            || Err(Error::new("Database dump failed")),
            || Ok(CloudCopy::default()),
        );
        assert!(second.unwrap().is_some());
        assert!(problem.unwrap().contains("Database dump failed"));
        assert!(!fake.paused() && !journal.exists());
        // The copy itself fails: the error comes back, Nextcloud is started again first.
        let fake = nextcloud_up();
        let (second, _) = paused_cloud(
            &fake,
            &journal,
            || Ok(fs::File::create(root.join("lock"))?),
            || Ok(()),
            || Err(Error::new("External drive missing")),
        );
        assert!(second
            .unwrap_err()
            .to_string()
            .contains("External drive missing"));
        assert!(!fake.paused() && !journal.exists());
        // No lock (a monthly run under way, say): nothing paused, no dump, said.
        let fake = nextcloud_up();
        let (second, problem) = paused_cloud(
            &fake,
            &journal,
            || Err(Error::new("The monthly check is running")),
            || panic!("no dump without the lock"),
            || panic!("no paused pass without the lock"),
        );
        assert!(second.unwrap().is_none());
        assert!(problem
            .unwrap()
            .contains("No Nextcloud database copy was made this week"));
        assert!(fake.done.borrow().is_empty());
        // A Nextcloud that would not stop: nothing dumped, what did stop started again.
        let fake = FakeImmich {
            stubborn: true,
            ..nextcloud_up()
        };
        let (second, problem) = paused_cloud(
            &fake,
            &journal,
            || Ok(fs::File::create(root.join("lock"))?),
            || panic!("no dump while Nextcloud still runs"),
            || panic!("no paused pass while Nextcloud still runs"),
        );
        assert!(second.unwrap().is_none());
        assert!(problem.unwrap().contains("did not stop"));
        assert!(!journal.exists());
        // An earlier pause's note that cannot be settled: nothing paused over it, no
        // dump, said, and the note kept for the next try.
        fs::write(&journal, b"{}").unwrap();
        let fake = nextcloud_up();
        let (second, problem) = paused_cloud(
            &fake,
            &journal,
            || Ok(fs::File::create(root.join("lock"))?),
            || panic!("no dump over an earlier pause"),
            || panic!("no paused pass over an earlier pause"),
        );
        assert!(second.unwrap().is_none());
        assert!(problem.unwrap().contains("after an earlier pause"));
        assert!(fake.done.borrow().is_empty() && journal.exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_weekly_copy_dumps_nextcloud_only_inside_its_pause() {
        let source = include_str!("backup.rs");
        let weekly = &source[source.find("pub fn weekly(").unwrap()..];
        let weekly = &weekly[..weekly.find("\n}\n").unwrap()];
        assert!(!weekly.contains("nextcloud_dump("), "{weekly}");
        let copy = &source[source.find("fn cloud_to_usb(").unwrap()..];
        let copy = &copy[..copy.find("\n}\n").unwrap()];
        let paused = copy.find("paused_cloud(").unwrap();
        assert!(
            copy[paused..].find("nextcloud_dump(").unwrap() < 600,
            "dumped inside the pause"
        );
        // Its resume runs whenever the weekly job ends, and at boot (photo_backup.py).
        let units = include_str!("../../modules/photo_backup.py");
        assert!(units.contains("\"cloud-resume\")}\\nTimeoutStopSec"));
        assert!(units.contains("CLOUD_RESUME = 'nekoserver-nextcloud-resume'"));
        // A failed restart names the nightly job's resume service, which every server
        // with Nextcloud has (the weekly one only comes with a USB drive), and which
        // starts Nextcloud from its note even after a run that ended.
        assert_eq!(NEXTCLOUD.resume(), "nekoserver-app-resume.service");
        let resume = include_str!("app_snapshot.rs");
        let resume = &resume[resume.find("pub fn resume_command(").unwrap()..];
        let skipped = resume.find("return Ok(());").unwrap();
        assert!(resume[..skipped].contains("!cloud_note && !backup::needs_resume("));
        assert!(resume.contains("backup::resume_cloud_held(&job.cfg)"));
    }
    #[test]
    fn setup_seals_a_password_list_before_the_first_monthly_snapshot() {
        let root = scratch("seal-passwords");
        let (data, lists, keys) = (
            root.join("ssd"),
            root.join("hdd/backups/password-lists"),
            root.join("keys"),
        );
        write(
            &data.join("secrets/accounts/APP-CREDENTIALS.txt"),
            b"immich: pw1",
        );
        write(&data.join("compose/immich/.env"), b"DB_PASSWORD=secret");
        fs::create_dir_all(data.join("backups")).unwrap();
        // No backup key yet: nothing made, not even the folder.
        assert_eq!(
            seal_passwords_at(&data, &lists, &keys, 100.0).unwrap(),
            Sealed::NoKey
        );
        assert!(!lists.exists());
        fs::create_dir_all(&keys).unwrap();
        let made = std::process::Command::new("openssl")
            .args([
                "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=test", "-days", "1",
                "-keyout",
            ])
            .arg(keys.join(crate::maintenance::SECRETS_KEY))
            .arg("-out")
            .arg(keys.join(crate::maintenance::SECRETS_CERT))
            .output()
            .unwrap();
        assert!(made.status.success());
        for name in [
            crate::maintenance::SECRETS_KEY,
            crate::maintenance::SECRETS_CERT,
        ] {
            fs::set_permissions(keys.join(name), fs::Permissions::from_mode(0o600)).unwrap();
        }
        assert_eq!(
            seal_passwords_at(&data, &lists, &keys, 100.0).unwrap(),
            Sealed::Made("100000000-0".into())
        );
        // A server none of whose apps has a password yet has nothing to put in a list.
        assert_eq!(
            seal_passwords_at(&root.join("empty-ssd"), &root.join("none"), &keys, 100.0).unwrap(),
            Sealed::NoPasswords
        );
        assert!(!root.join("none").exists());
        // Unchanged passwords: no new list. A changed one: a new list.
        assert_eq!(
            seal_passwords_at(&data, &lists, &keys, 200.0).unwrap(),
            Sealed::Current
        );
        // A damaged list is never "current": it is made again.
        let archive = lists
            .join("100000000-0")
            .join(crate::maintenance::SECRETS_ARCHIVE);
        fs::write(&archive, b"damaged").unwrap();
        assert_eq!(
            seal_passwords_at(&data, &lists, &keys, 250.0).unwrap(),
            Sealed::Made("250000000-0".into())
        );
        write(
            &data.join("secrets/accounts/APP-CREDENTIALS.txt"),
            b"immich: pw2",
        );
        assert_eq!(
            seal_passwords_at(&data, &lists, &keys, 300.0).unwrap(),
            Sealed::Made("300000000-0".into())
        );
        // The SSD's record holds no password, nor does the HDD's list (it is encrypted).
        let state = fs::read_to_string(data.join(PASSWORD_LIST_STATE)).unwrap();
        assert!(!state.contains("pw2") && !state.contains("secret"));
        let sealed = fs::read(
            lists
                .join("300000000-0")
                .join(crate::maintenance::SECRETS_ARCHIVE),
        )
        .unwrap();
        assert!(!sealed.windows(3).any(|w| w == b"pw2"));
        // The weekly copy takes the newest list, setup's or a monthly snapshot's.
        let usb = root.join("usb");
        let monthly = root.join("hdd/backups/monthly");
        fs::create_dir_all(&monthly).unwrap();
        assert!(copy_newest_secrets(&[monthly, lists.clone()], &usb)
            .unwrap()
            .is_none());
        assert!(usb
            .join(USB_PASSWORDS)
            .join("300000000-0/manifest.json")
            .is_file());
        // Only the newest lists are kept on the HDD.
        for (n, at) in [400.0, 500.0, 600.0].into_iter().enumerate() {
            write(
                &data.join("compose/immich/.env"),
                format!("DB_PASSWORD={n}").as_bytes(),
            );
            seal_passwords_at(&data, &lists, &keys, at).unwrap();
        }
        let kept: Vec<String> = snapshot_folders(&lists)
            .into_iter()
            .map(|(_, p)| p.file_name().unwrap().to_string_lossy().to_string())
            .collect();
        assert_eq!(kept, ["400000000-0", "500000000-0", "600000000-0"]);
        let _ = fs::remove_dir_all(root);
    }
    /// Docker as the nightly Immich backup sees it, recording what was done.
    #[derive(Default)]
    struct FakeImmich {
        running: std::cell::RefCell<Vec<(String, String)>>,
        done: std::cell::RefCell<Vec<String>>,
        /// A container that ignores the stop.
        stubborn: bool,
        /// The pause's time the resume gave the last start.
        stopped_at: std::cell::RefCell<Option<SystemTime>>,
        /// How often it is asked before it answers.
        silent: std::cell::Cell<u32>,
    }
    impl FakeImmich {
        fn up() -> FakeImmich {
            let fake = FakeImmich::default();
            fake.running.borrow_mut().extend([
                ("immich-server".to_string(), "a".repeat(64)),
                ("immich-machine-learning".to_string(), "b".repeat(64)),
            ]);
            fake
        }
        fn paused(&self) -> bool {
            self.running.borrow().is_empty()
        }
    }
    impl Containers for FakeImmich {
        fn answers(&self) -> bool {
            self.silent.replace(self.silent.get().saturating_sub(1)) == 0
        }
        fn running_writers(&self) -> Result<Vec<(String, String)>> {
            Ok(self.running.borrow().clone())
        }
        fn stop(&self, id: &str) -> Result<()> {
            self.done.borrow_mut().push(format!("stop {}", &id[..1]));
            if !self.stubborn {
                self.running.borrow_mut().retain(|(_, i)| i != id);
            }
            Ok(())
        }
        fn start(&self, service: &str, id: &str, stopped_at: SystemTime) -> Result<()> {
            *self.stopped_at.borrow_mut() = Some(stopped_at);
            self.done.borrow_mut().push(format!("start {}", &id[..1]));
            self.running
                .borrow_mut()
                .push((service.to_string(), id.to_string()));
            Ok(())
        }
    }
    #[test]
    fn the_log_counts_the_pause_until_the_app_answers_again() {
        let fake = FakeImmich::up();
        fake.silent.set(20);
        let waited = std::cell::Cell::new(0);
        let pause = || waited.set(waited.get() + 1);
        assert!(answers_within(&fake, Duration::from_secs(600), &pause));
        assert_eq!(waited.get(), 20);
        fake.silent.set(u32::MAX);
        assert!(!answers_within(&fake, Duration::ZERO, &pause));
        assert_eq!(
            runs_again(&IMMICH, 4.2, Some(24.4)),
            "Immich runs again. It was paused for 4 seconds for its backup, and ready to use again after 24 seconds in all."
        );
        assert!(runs_again(&IMMICH, 4.0, None).ends_with("It is still starting."));
    }
    #[test]
    fn an_upload_just_before_the_nightly_run_is_in_the_archive_and_the_dump() {
        let root = scratch("immich-pause");
        let (data, archive, journal) = (
            root.join("ssd"),
            root.join("hdd/archive"),
            root.join("immich-resume.json"),
        );
        let library = data.join("photos/immich-library");
        write(&library.join("upload/u/old.jpg"), b"old");
        hour_ago(&library.join("upload/u/old.jpg"));
        // Uploaded a moment ago: the first pass leaves it (it may still be being written).
        write(&library.join("upload/u/new.jpg"), b"new");
        let fake = FakeImmich::up();
        let dump = data.join("backups/immich-database/immich-test.sql");
        let (archived, dumped) = paused_backup(
            &fake,
            &journal,
            &data,
            &data.join("photos/immich-library"),
            &archive,
            600,
            || {
                // The dump is made with Immich stopped, after every photo was copied: it
                // names (as Immich's database would) every asset in the library now.
                assert!(fake.paused());
                assert!(journal.is_file());
                let mut assets: Vec<String> = names(&library.join("upload/u"));
                assets.sort();
                write(&dump, assets.join("\n").as_bytes());
                Ok(Some(dump.clone()))
            },
        );
        archived.unwrap();
        // Every asset the dump names, the one uploaded just before the run too, is in
        // the archive, as it was.
        let named = fs::read_to_string(dumped.unwrap().unwrap()).unwrap();
        assert_eq!(named, "new.jpg\nold.jpg");
        for asset in named.lines() {
            assert_eq!(
                fs::read(archive.join("upload/u").join(asset)).unwrap(),
                fs::read(library.join("upload/u").join(asset)).unwrap()
            );
        }
        assert_eq!(
            *fake.done.borrow(),
            ["stop a", "stop b", "start a", "start b"]
        );
        assert!(!journal.exists());
        // Immich not running when the job starts: nothing paused, nothing started.
        let off = FakeImmich::default();
        let (archived, dumped) = paused_backup(
            &off,
            &journal,
            &data,
            &data.join("photos/immich-library"),
            &archive,
            600,
            || Ok(None),
        );
        assert!(archived.is_ok() && dumped.is_ok());
        assert!(off.done.borrow().is_empty() && !journal.exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn nothing_is_copied_while_an_immich_writer_still_runs() {
        let root = scratch("immich-stubborn");
        let (data, archive, journal) = (
            root.join("ssd"),
            root.join("hdd/archive"),
            root.join("immich-resume.json"),
        );
        write(&data.join("photos/immich-library/upload/u/new.jpg"), b"new");
        let fake = FakeImmich {
            stubborn: true,
            ..FakeImmich::up()
        };
        let (archived, dumped) = paused_backup(
            &fake,
            &journal,
            &data,
            &data.join("photos/immich-library"),
            &archive,
            600,
            || panic!("no dump while Immich still runs"),
        );
        let said = archived.unwrap_err().to_string();
        assert!(said.contains("did not stop"), "{said}");
        assert!(dumped.is_err());
        // The quiesced pass did not run (the new upload waits), and the journal was used.
        assert!(!archive.join("upload/u/new.jpg").exists());
        assert!(!journal.exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_failing_dump_or_a_cut_off_run_still_gets_immich_started_again() {
        let root = scratch("immich-resume");
        let (data, archive, journal) = (
            root.join("ssd"),
            root.join("hdd/archive"),
            root.join("immich-resume.json"),
        );
        write(&data.join("photos/immich-library/upload/u/a.jpg"), b"a");
        let fake = FakeImmich::up();
        let (archived, dumped) = paused_backup(
            &fake,
            &journal,
            &data,
            &data.join("photos/immich-library"),
            &archive,
            600,
            || Err(Error::new("Database dump failed or too small")),
        );
        assert!(archived.is_ok());
        assert!(dumped.unwrap_err().to_string().contains("dump failed"));
        assert!(!fake.paused() && !journal.exists());
        // Cut off right after stopping Immich (a power cut): the journal stays, and the
        // resume (ExecStopPost, boot, or the next run) starts what it names.
        let cut = FakeImmich::up();
        assert_eq!(pause_immich(&cut, &journal).unwrap().len(), 2);
        assert!(cut.paused() && journal.is_file());
        let after_boot = FakeImmich::default();
        let paused_at = fs::metadata(&journal).unwrap().modified().unwrap();
        resume_immich(&after_boot, &journal).unwrap();
        assert_eq!(*after_boot.done.borrow(), ["start a", "start b"]);
        // Each start is told when the pause began, so a container started again since
        // then is left running instead of being stopped and started once more.
        assert_eq!(*after_boot.stopped_at.borrow(), Some(paused_at));
        let start = include_str!("backup.rs");
        let start = &start[start
            .find("stopped_at: SystemTime) -> Result<()> {\n        let app")
            .unwrap()..];
        assert!(
            start.find("running_since(").unwrap() < start.find("\"stop\", \"--time\"").unwrap()
        );
        assert!(!journal.exists());
        // Nothing to do without a journal.
        resume_immich(&after_boot, &journal).unwrap();
        assert_eq!(after_boot.done.borrow().len(), 2);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_run_whose_list_of_files_could_not_be_written_is_partial() {
        let root = scratch("list-failed");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        write(&cloud.join("alice/files/new.txt"), b"new");
        // The list's folder can't be made (as on a full drive, the write fails).
        write(
            &usb.join("nextcloud").join(inventory::FOLDER),
            b"in the way",
        );
        let made = copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        let why = made.integrity.list_problem.clone().expect("said");
        assert!(why.contains("as of the last backup"), "{why}");
        assert!(usb.join("nextcloud/alice/files/new.txt").is_file());
        // Reported as done in part (dashboard and alerts), never as a success.
        let outcome = listed_outcome(Some(why.clone()));
        assert_eq!(outcome.partial, Some(json!([why])));
        assert!(listed_outcome(None).partial.is_none());
        let data = root.join("ssd");
        assert_eq!(
            archive_result(&data, &made.integrity, Check::Quick, "")
                .unwrap()
                .as_deref(),
            Some(why.as_str())
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_weekly_copy_and_the_monthly_run_never_overlap() {
        let root = scratch("weekly-vs-monthly");
        let journal = root.join("maintenance-resume.json");
        let idle = |_: &str| "inactive".to_string();
        let monthly = |unit: &str| {
            if unit == "nekoserver-maintenance.service" {
                "activating".to_string()
            } else {
                "inactive".to_string()
            }
        };
        assert!(monthly_admission(&idle, &journal).is_ok());
        let said = monthly_admission(&monthly, &journal)
            .unwrap_err()
            .to_string();
        assert!(said.contains("monthly check is running"), "{said}");
        fs::write(&journal, br#"{"phase":"updating"}"#).unwrap();
        assert!(monthly_admission(&idle, &journal).is_err());
        // The weekly copy checks again once it holds the USB drive's lock (a monthly run
        // may have started while it waited for it).
        let source = include_str!("backup.rs");
        let copy = &source[source.find(&["fn usb", "_copy("].concat()).unwrap()..];
        let copy = &copy[..copy.find("\n}\n").unwrap()];
        let at = |s: &str| copy.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(at("Path::new(USB_LOCK)") < at("monthly_admission("));
        assert!(at("execute_keeping(") < at("monthly_admission("));
        // The monthly run waits for a copy at work before it stops anything.
        let lock = root.join("usb.lock");
        let held = common::lock(&lock).unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        let waiter = {
            let lock = lock.clone();
            std::thread::spawn(move || {
                no_weekly_copy_at(&lock, Duration::from_secs(60)).unwrap();
                tx.send(()).unwrap();
            })
        };
        assert!(rx.recv_timeout(Duration::from_millis(300)).is_err());
        drop(held);
        rx.recv_timeout(Duration::from_secs(20)).unwrap();
        waiter.join().unwrap();
        let monthly_source = include_str!("maintenance.rs");
        let run = &monthly_source[monthly_source
            .find(&["fn trans", "action("].concat())
            .unwrap()..];
        let wait = run.find("backup::no_weekly_copy()?").unwrap();
        assert!(
            run.find("checks_first(cfgpath, cfg, audit, data_root)?")
                .unwrap()
                < wait
        );
        assert!(wait < run.find("secrets_key_ready(").unwrap());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_run_cut_off_part_way_leaves_its_note_pending() {
        use std::os::unix::fs::FileTypeExt;
        let root = scratch("run-cut-off");
        let (cloud, usb) = (root.join("cloud"), root.join("usb"));
        fs::create_dir_all(&usb).unwrap();
        write(&cloud.join("alice/files/a.txt"), b"a");
        copy_cloud(&cloud, &usb, true, false, Check::Quick, None).unwrap();
        let note = || -> Value {
            serde_json::from_slice(
                &fs::read(
                    usb.join("nextcloud")
                        .join(inventory::FOLDER)
                        .join(inventory::LAST_RUN),
                )
                .unwrap(),
            )
            .unwrap()
        };
        assert_eq!(note()["state"], "complete");
        // The next run copies b.txt, then stops (here at a special file) before any list.
        tick();
        write(&cloud.join("alice/files/b.txt"), b"b");
        let fifo = cloud.join("alice/files/zz-pipe");
        let made = Command::new("mkfifo").arg(&fifo).status().unwrap();
        assert!(made.success() && fs::symlink_metadata(&fifo).unwrap().file_type().is_fifo());
        assert!(copy_cloud(&cloud, &usb, true, false, Check::Quick, None).is_err());
        assert!(usb.join("nextcloud/alice/files/b.txt").is_file());
        assert_eq!(note()["state"], "pending");
        assert!(note()["list"].is_null());
        // The archive and its USB copy note the run before copying anything too.
        for (function, first) in [
            ("fn archive_with(", "walk(&root"),
            ("fn copy_cloud(", "walk(&files"),
            ("fn mirror_on(", "for (key, path) in &files"),
        ] {
            let body =
                &include_str!("backup.rs")[include_str!("backup.rs").find(function).unwrap()..];
            assert!(
                body.find("begin_run(").unwrap() < body.find(first).unwrap(),
                "{function}"
            );
        }
        let _ = fs::remove_dir_all(root);
    }
    /// A mounted filesystem with a UUID on this machine (TARGET, UUID, FSTYPE, its Btrfs
    /// subvolume or ""): the one at NEKO_SSD when that is set (a test machine's
    /// Btrfs subvolume, say), else any (none in some containers: the test is then skipped).
    fn some_mounted_drive() -> Option<(PathBuf, String, String, String)> {
        let (_, out) =
            common::command(&["findmnt", "-rn", "-o", "TARGET,UUID,FSTYPE,SOURCE"], 10).ok()?;
        let wanted = std::env::var("NEKO_SSD").ok();
        out.lines().find_map(|l| {
            let f: Vec<&str> = l.split(' ').collect();
            (f.len() == 4 && !f[1].is_empty() && wanted.as_deref().is_none_or(|w| w == f[0])).then(
                || {
                    (
                        PathBuf::from(f[0]),
                        f[1].to_string(),
                        f[2].to_string(),
                        subvolume_of(f[3]).to_string(),
                    )
                },
            )
        })
    }
    /// Immich lives on the SSD only. Its resume after the nightly pause (the job's
    /// ExecStopPost, the boot service, drive-return) checks only the SSD, so a HDD that
    /// dropped out mid-run does not keep Immich stopped for days. That SSD check is as
    /// strict as the full one, Btrfs subvolume included.
    #[test]
    fn an_app_whose_files_live_on_the_media_drive_waits_for_that_drive() {
        // The SSD alone is not enough when the app's files are on the media drive: with it
        // gone (an empty folder left at its path) Immich or Nextcloud would start against the
        // system disk and its record would be cleared.
        let root = scratch("resume-media-drive");
        let hdd = root.join("hdd");
        fs::create_dir_all(&hdd).unwrap();
        let settings = |photos: &str| {
            json!({"data_mount": "/srv/nekoserver", "media_mount": hdd, "locations": {"photos": photos},
                "storage": {"data_ssd": {"uuid": "1111-0000", "fstype": "ext4"},
                            "media_hdd": {"uuid": "5fa5-0000", "fstype": "ext4"}}})
        };
        // Photos on the media drive, nothing mounted there: Immich waits, and the reason names it.
        let err = live_files_drive_present(&IMMICH, &settings("media")).unwrap_err();
        assert!(
            err.to_string().contains("Immich stays stopped for now"),
            "{err}"
        );
        assert!(
            err.to_string().contains("photos are on the media drive"),
            "{err}"
        );
        assert!(err.to_string().contains("Drive check failed"), "{err}");
        // Photos on the SSD: the media drive is not needed.
        live_files_drive_present(&IMMICH, &settings("ssd")).unwrap();
        // Nextcloud's files are on the media drive unless the settings say otherwise.
        let err = live_files_drive_present(&NEXTCLOUD, &settings("ssd")).unwrap_err();
        assert!(
            err.to_string().contains("Nextcloud stays stopped for now"),
            "{err}"
        );
        let mut cloud_on_ssd = settings("ssd");
        cloud_on_ssd["locations"]["cloud"] = json!("ssd");
        live_files_drive_present(&NEXTCLOUD, &cloud_on_ssd).unwrap();
        // The resume runs this check after the SSD's, before anything is started.
        let source = include_str!("backup.rs");
        let body = &source[source.find("fn resume_paused(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        let check = body.find("live_files_drive_present(app, &cfg)?").unwrap();
        assert!(body.find("coordinate_data(&cfgpath, &data)").unwrap() < check);
        assert!(check < body.find("resume_in_docker(app)").unwrap());
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn immich_is_started_again_while_the_hdd_is_missing() {
        let source = include_str!("backup.rs");
        let body = &source[source.find("fn resume_paused(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        assert!(body.contains("coordinate_data(&cfgpath, &data)"), "{body}");
        assert!(
            !body.contains("open_job(") && !body.contains("coordinate(&"),
            "{body}"
        );
        // The next run starts Immich again before it checks the HDD.
        let run = &source[source.find("pub fn preservation(").unwrap()..];
        let resumed = run.find("resume_immich(").unwrap();
        assert!(run.find("coordinate_data(").unwrap() < resumed);
        assert!(resumed < run.find("guard(&cfg, &data, &media)").unwrap());
        // For real, where this machine has a mounted drive: the SSD check passes with
        // nothing at the HDD's folder, where the check of both drives refuses; and it
        // refuses the same drive named with another subvolume.
        let Some((ssd, uuid, fstype, subvolume)) = some_mounted_drive() else {
            println!("skipped: no mounted filesystem with a UUID here");
            return;
        };
        let root = scratch("resume-hdd-missing");
        let hdd = root.join("hdd");
        fs::create_dir_all(&hdd).unwrap();
        let cfg = root.join("guard.json");
        let settings = |subvolume: &str| {
            json!({"data_mount": ssd, "media_mount": hdd,
                "storage": {"data_ssd": {"uuid": uuid, "fstype": fstype, "subvolume": subvolume},
                            "media_hdd": {"uuid": "5fa5-0000", "fstype": "btrfs"}}})
            .to_string()
        };
        fs::write(&cfg, settings(&subvolume)).unwrap();
        guard_data(&cfg, &ssd).unwrap();
        let both = guard(&cfg, &ssd, &hdd).unwrap_err().to_string();
        assert!(both.contains("is not connected"), "{both}");
        let other = if subvolume.is_empty() { "/@data" } else { "" };
        fs::write(&cfg, settings(other)).unwrap();
        let wrong = guard_data(&cfg, &ssd).unwrap_err().to_string();
        // Named as the drive's filesystem has it (other_part).
        let part = if fstype == "btrfs" {
            "another Btrfs subvolume"
        } else {
            "another folder of the drive"
        };
        assert!(wrong.contains(part), "{wrong}");
        let _ = fs::remove_dir_all(root);
    }
    /// A folder of an ext4 HDD bind-mounted at the HDD's folder is not called "another
    /// Btrfs subvolume", and a Btrfs subvolume deleted while mounted ("[/@media//deleted]")
    /// is not answered with "restart the PC".
    #[test]
    fn the_wrong_part_of_a_drive_is_named_as_that_filesystem_has_it() {
        let hdd = Path::new("/mnt/nekoserver-media");
        let refused = |fstype: &str, subvolume: &str, found: &str| {
            let c = json!({"storage": {"media_hdd": {"uuid": "aaaa", "fstype": fstype, "subvolume": subvolume}}});
            drive_check(&c, "media_hdd", hdd, found)
                .unwrap_err()
                .to_string()
        };
        let folder = refused("ext4", "", "aaaa ext4 /dev/sdb1[/media]");
        assert!(!folder.contains("Btrfs"), "{folder}");
        assert!(
            folder.contains(
                "another folder of the drive (/media) than your settings name (the top level)"
            ),
            "{folder}"
        );
        assert!(folder.contains("Restart your server"), "{folder}");
        let deleted = refused("btrfs", "/@media", "aaaa btrfs /dev/sdb1[/@media//deleted]");
        assert!(deleted.contains("(/@media) was deleted"), "{deleted}");
        assert!(!deleted.contains("Restart your server"), "{deleted}");
        // Another Btrfs subvolume is still said that way.
        let other = refused("btrfs", "/@media", "aaaa btrfs /dev/sdb1[/@home]");
        assert!(
            other.contains("another Btrfs subvolume open than your settings name (/@media)"),
            "{other}"
        );
    }
    /// The SSD-only check (Immich's resume, the job reports) checks the Btrfs
    /// subvolume as the full check does: the drive's top level, or another subvolume,
    /// mounted in place of the one the settings name is refused.
    #[test]
    fn the_ssd_check_refuses_the_right_drive_with_the_wrong_subvolume() {
        let c = json!({"storage": {"data_ssd": {"uuid": "aaaa", "fstype": "btrfs", "subvolume": "/@data"}}});
        let ssd = Path::new("/srv/nekoserver");
        // Right subvolume: passes.
        assert_eq!(
            drive_check(&c, "data_ssd", ssd, "aaaa btrfs /dev/sdb1[/@data]\n").unwrap(),
            "aaaa"
        );
        // Its top level, or another subvolume: refused (Immich is not started, no lock).
        for found in ["aaaa btrfs /dev/sdb1", "aaaa btrfs /dev/sdb1[/@home]"] {
            let said = drive_check(&c, "data_ssd", ssd, found)
                .unwrap_err()
                .to_string();
            assert!(
                said.contains("another Btrfs subvolume open than your settings name (/@data)"),
                "{said}"
            );
            // Said with what to do, as the other drive checks are.
            assert!(said.contains("Restart your server"), "{said}");
        }
        // Another drive, or nothing mounted: refused too.
        assert!(drive_check(&c, "data_ssd", ssd, "bbbb btrfs /dev/sdc1[/@data]").is_err());
        assert!(drive_check(&c, "data_ssd", ssd, "").is_err());
        // Both checks are this one function; the SSD-only one never looks at the HDD.
        let source = include_str!("backup.rs");
        let only = &source[source.find("fn guard_data(").unwrap()..];
        let only = &only[..only.find("\n}\n").unwrap()];
        assert!(
            only.contains("checked_drive(&c, \"data_ssd\", data)") && !only.contains("media"),
            "{only}"
        );
        // The full guard and the one for bringing the apps back share the SSD and HDD check.
        let body = |start: &str| {
            let from = &source[source.find(start).unwrap()..];
            from[..from.find("\n}\n").unwrap()].to_string()
        };
        assert!(
            body("fn main_drives(").contains("main_drives_with(c, data, media, &checked_drive)")
        );
        assert!(body("fn main_drives_with(").contains("checked_drive(c, key, path)"));
        assert!(body("pub fn guard(").contains("main_drives(&c, data, media)?"));
        assert!(body("pub(crate) fn guard_present(").contains("main_drives(&c, data, media)?"));
        // A drive holding only a folder the Media folders page made is checked as a placed
        // one: with another disk in its place the apps would write new files onto it.
        for start in ["pub fn guard(", "pub(crate) fn guard_present("] {
            assert!(
                body(start).contains("for name in common::drives_watched(&c) {"),
                "{start}"
            );
            assert!(!body(start).contains("drives_in_use"), "{start}");
        }
    }
    /// A placed drive with nothing mounted yet is waited for only just after the start of
    /// the computer (a USB disk spinning up while a missed night is caught up), never later,
    /// and only by a scheduled job: a dashboard button's drive check answers at once.
    #[test]
    fn a_drive_missing_just_after_the_start_is_waited_for() {
        let folder = scratch("late-drive");
        if crate::common::drive_at(&folder, 10).is_err() {
            println!("skipped: findmnt is not here");
            return;
        }
        assert!(may_come_up(&folder, Some(30.0)));
        assert!(!may_come_up(&folder, Some(LATE_DRIVE_SECONDS)));
        assert!(!may_come_up(&folder, None));
        assert!(!may_come_up(Path::new("/"), Some(30.0)));
        let source = include_str!("backup.rs");
        let body = |start: &str| {
            let from = &source[source.find(start).unwrap()..];
            from[..from.find("\n}\n").unwrap()].to_string()
        };
        let guard = body("pub fn guard(");
        assert!(!guard.contains("sleep(") && !guard.contains("wait_for_late_drives("));
        // The weekly USB drive is not a placed drive: its own check waits the same way.
        let usb = &source[source.find("fn own_disk_of_the_saved_type(").unwrap()..];
        let waits = usb
            .find("may_come_up(&self.dest, crate::collect::uptime())")
            .unwrap();
        assert!(waits < usb.find("USB_MISSING").unwrap());
        for (job, check) in [
            ("pub fn open_job(", "guard("),
            ("pub fn coordinate(", "guard("),
            ("pub fn preservation(", "guard_data("),
        ] {
            let job = body(job);
            assert!(job.find("wait_for_late_drives(").unwrap() < job.find(check).unwrap());
        }
        // The update check and the resume after a power cut, caught up at the start.
        let mounts = include_str!("maintenance.rs");
        let mounts = &mounts[mounts.find("fn mounts(").unwrap()..];
        let mounts = &mounts[..mounts.find("\n}\n").unwrap()];
        assert!(mounts.find("wait_for_late_drives(").unwrap() < mounts.find("guard(").unwrap());
    }
    /// A nightly or weekly job refused before its run (a drive away or failing its check)
    /// says why in its own report, not only that its service could not run.
    #[test]
    fn a_job_refused_before_its_run_says_why_in_its_report() {
        let root = scratch("refused-before-run");
        let cfg = root.join("settings.json");
        fs::write(&cfg, "{}").unwrap();
        let a = Args([("config".to_string(), cfg.display().to_string())].into());
        assert_eq!(recorded(&a, "host", Ok(7)).unwrap(), 7);
        // With no SSD to write the report on, the refusal is returned as it was.
        let refused = recorded::<()>(&a, "host", Err(Error::new("The drive d4 is away")));
        assert_eq!(refused.unwrap_err().to_string(), "The drive d4 is away");
        let body = |source: &str, start: &str| {
            let from = &source[source.find(start).unwrap()..];
            from[..from.find("\n}\n").unwrap()].to_string()
        };
        for (source, name) in [
            (include_str!("host_snapshot.rs"), "\"host\""),
            (include_str!("app_snapshot.rs"), "\"applications\""),
            (include_str!("music_backup.rs"), "\"music\""),
        ] {
            let run = body(source, "pub fn run(");
            assert_eq!(
                run.matches(&format!("backup::recorded(a, {name}")).count(),
                2
            );
            let steps = run.lines().filter(|line| {
                line.contains("backup::open_job(") || line.contains("backup::coordinate(")
            });
            for line in steps {
                assert!(
                    line.contains("recorded(") || !line.ends_with(")?;"),
                    "{line}"
                );
            }
        }
        let run = body(include_str!("system_update.rs"), "pub fn run(");
        assert!(run.contains("backup::recorded(a, kind.job(), backup::guard("));
        // The photo copy's first drive check is the one inside its run, so it is recorded.
        let run = body(include_str!("backup.rs"), "pub fn preservation(");
        let start = run.find("execute_with(").unwrap();
        assert!(!run[..start].contains("guard(&cfg"), "{run}");
        // The shared lock and the start of an Immich a cut-off run left stopped are
        // recorded too.
        assert_eq!(run[..start].matches("recorded(a, name, ").count(), 2);
        assert!(!run.contains("resume_immich(&IMMICH_DOCKER, Path::new(IMMICH.journal()))?"));
    }
    /// An Extra drive that is away (films on d3, unplugged) stops only the jobs that read
    /// it: the photo copies, the settings backup and the weekly USB copy go on.
    #[test]
    fn a_drive_away_stops_only_the_jobs_that_read_it() {
        let c = json!({"storage": {"d3": {"uuid": "d3"}, "d4": {"uuid": "d4"}},
            "locations": {"movies": "d3", "cloud": "d4"}, "installed": {"immich": "d4"}});
        assert!(!reads(&c, &["photos", "immich"], "d3"));
        assert!(reads(&c, &["photos", "immich"], "d4"));
        assert!(reads(&c, &["cloud", "nextcloud"], "d4"));
        assert!(!reads(&c, &[], "d4"));
        // The backups moved to d5: d5 away stops the jobs that use the backups, never the
        // system updates, which use none.
        let mut c = c;
        c["locations"]["backups"] = json!("d5");
        assert!(!reads(&c, &[], "d5"));
        assert!(reads(&c, &["photos", "immich", "backups"], "d5"));
        assert!(!reads(&c, &["photos", "immich"], "d5"));
        assert!(!reads(&c, &[], "d3"));
        let source = include_str!("backup.rs");
        let body = |start: &str| {
            let from = &source[source.find(start).unwrap()..];
            from[..from.find("\n}\n").unwrap()].to_string()
        };
        assert!(body("pub fn guard(").contains("guard_using(&c, data, media, needs)"));
        // A drive it does not read that is mounted but fails its check (shut down after
        // errors, another disk in its place) is left out too, not only one that is away.
        let using = body("fn guard_using(");
        assert!(!using.contains("guard_present"), "{using}");
        assert!(
            using.contains("Err(e) if !reads(c, needs, &name) =>"),
            "{using}"
        );
        for (job, needs) in [
            (
                body("pub fn preservation("),
                r#"reads_only(&["photos", "immich", "backups"]);"#,
            ),
            (
                body("pub fn weekly("),
                r#"reads_only(&["cloud", "nextcloud", "backups"]);"#,
            ),
            (
                body("pub fn seal_passwords("),
                "reads_only(&[\"backups\"]);\n    guard(&cfgpath, &data, &media)?;",
            ),
            (
                include_str!("host_snapshot.rs").to_string(),
                "backup::reads_only(&[\"backups\"]);",
            ),
            (
                include_str!("system_update.rs").to_string(),
                "backup::reads_only(&[]);\n    backup::recorded(a, kind.job(), backup::guard(",
            ),
        ] {
            assert!(job.contains(needs), "{needs}");
        }
        // A refusal is written in the weekly job's report.
        let usb = body(&["fn usb", "_copy("].concat());
        let at = |s: &str| usb.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(at("if let Err(e) = run.admissible()") < at("Path::new(USB_LOCK)"));
    }
    /// When the 1st falls on the weekly day and the monthly run has copied the drive, the
    /// weekly copy's giving way to it is not recorded over that pass as a failure (it would
    /// show a week of "failed" on the dashboard).
    #[test]
    fn a_weekly_copy_that_gives_way_to_the_monthly_run_keeps_the_last_report() {
        let root = scratch("weekly-gives-way");
        let journal = root.join("maintenance-resume.json");
        let monthly = |unit: &str| {
            if unit == "nekoserver-maintenance-resume.service" {
                "active".to_string()
            } else {
                "inactive".to_string()
            }
        };
        let yielded = || monthly_admission(&monthly, &journal).unwrap_err();
        assert!(gave_way(&yielded()), "{}", yielded());
        assert!(gave_way(&Error::of(
            ErrorKind::Postponed,
            common::POSTPONED
        )));
        // Told by its kind: reworded it still gave way, and the words alone are no proof.
        assert!(gave_way(&yielded().reworded("Reworded")));
        assert!(!gave_way(&Error::new(MONTHLY_YIELD)));
        assert!(!gave_way(&Error::new(common::POSTPONED)));
        // A monthly update cut off half-way is a problem to act on, so it is recorded.
        assert!(!gave_way(&Error::new(UNFINISHED)));
        let old = json!({"job":"external","status":"pass","started_at":100.0,"finished_at":160.0,"last_success":160.0});
        let row = running_row("external", 200.0, &old);
        // Gave way: the report says what it said before the run, the pass included.
        assert_eq!(
            settled_report(row.clone(), &old, &Err(yielded()), &gave_way),
            old
        );
        // Never ran before: nothing is kept, and no "running" row stays behind.
        assert!(settled_report(row.clone(), &Value::Null, &Err(yielded()), &gave_way).is_null());
        // Any other error is still a failure.
        let failed = settled_report(row, &old, &Err(Error::new("Drive full")), &gave_way);
        assert_eq!(failed["status"], "fail");
        assert_eq!(failed["reason"], "Drive full");
        assert_eq!(failed["last_success"], 160.0);
        // weekly() does not even open the report for it, and its service ends well.
        let source = include_str!("backup.rs");
        let weekly = &source[source.find("pub fn weekly(").unwrap()..];
        let weekly = &weekly[..weekly.find("\n}\n").unwrap()];
        assert!(weekly.contains("Err(e) if gave_way(&e) => Err(e)"));
        assert!(include_str!("main.rs").contains("if common::postponed(&e) || backup::yielded(&e)"));
        let _ = fs::remove_dir_all(root);
    }
    /// On the 1st the monthly run holds the jobs' lock for its whole run (up to 18 hours).
    /// A nightly backup that waited out the monthly run is skipped for that night and says
    /// so: no failure, no alert, its report as it was. Waiting out any other job is still a
    /// failure.
    #[test]
    fn a_nightly_job_that_waited_out_the_monthly_run_is_skipped_not_failed() {
        let root = scratch("monthly-holds-the-lock");
        let lock = root.join("recovery.lock");
        let held = common::lock(&lock).unwrap(); // the monthly run, at work
        let short = std::time::Duration::from_millis(30);
        let monthly = |unit: &str| {
            if unit == "nekoserver-maintenance.service" {
                "activating".to_string()
            } else {
                "inactive".to_string()
            }
        };
        let skipped = recovery_lock_within(&lock, short, &monthly).unwrap_err();
        let said = skipped.to_string();
        assert!(
            said.starts_with("Skipped because of the monthly check"),
            "{said}"
        );
        assert!(
            said.contains("Nothing failed") && said.contains("usual time"),
            "{said}"
        );
        assert!(yielded(&skipped) && gave_way(&skipped), "{said}");
        assert!(yielded(&skipped.reworded("Reworded")));
        // Its report says what it said before the run.
        let old = json!({"job":"music","status":"pass","last_success":160.0});
        let row = running_row("music", 200.0, &old);
        assert_eq!(settled_report(row, &old, &Err(skipped), &gave_way), old);
        // Another job (no monthly run at work) held it all that time: still a failure.
        let idle = |_: &str| "inactive".to_string();
        let failed = recovery_lock_within(&lock, short, &idle).unwrap_err();
        assert!(
            common::waited_out(&failed) && !gave_way(&failed),
            "{failed}"
        );
        // The lock free again: taken, whatever the monthly service's state.
        drop(held);
        assert!(recovery_lock_within(&lock, short, &monthly).is_ok());
        let _ = fs::remove_dir_all(root);
    }
    /// A drive that is not there is saved with its id beside the reason, which the
    /// dashboard and setup's known fixes read whatever the words: the USB drive not
    /// plugged in ("usb_missing"), a drive of the settings not connected ("drive_missing").
    #[test]
    fn a_missing_drive_is_saved_with_its_id() {
        let old = json!({"job":"external","status":"pass","last_success":160.0});
        let row = running_row("external", 200.0, &old);
        let usb = Error::of(ErrorKind::UsbMissing, USB_MISSING);
        let saved = settled_report(row.clone(), &old, &Err(usb), &gave_way);
        assert_eq!(saved["reason_id"], "usb_missing");
        assert!(saved["reason"]
            .as_str()
            .unwrap()
            .starts_with("The USB backup drive you chose at setup"));
        let c = json!({"storage": {"media_hdd": {"uuid": "cccc", "fstype": "xfs"}}});
        let media = Path::new("/mnt/nekoserver-media");
        let gone = drive_check(&c, "media_hdd", media, "").unwrap_err();
        let saved = settled_report(row.clone(), &old, &Err(gone), &gave_way);
        assert_eq!(saved["reason_id"], "drive_missing");
        // Another drive in its place is no missing drive.
        let other = drive_check(&c, "media_hdd", media, "dddd ext4 /dev/sdb1").unwrap_err();
        let saved = settled_report(row.clone(), &old, &Err(other), &gave_way);
        assert!(saved.get("reason_id").is_none(), "{saved}");
        let plain = settled_report(row.clone(), &old, &Err(Error::new(USB_MISSING)), &gave_way);
        assert!(plain.get("reason_id").is_none(), "{plain}");
        // An update whose way back failed too says so by a flag (maintenance.rs).
        let broken = Error::of(ErrorKind::WayBackFailed, "Reworded");
        let saved = settled_report(row, &old, &Err(broken), &gave_way);
        assert_eq!(saved["way_back_failed"], true);
        assert!(plain.get("way_back_failed").is_none(), "{plain}");
    }
    /// The monthly run tolerates a USB drive it could not check (full, or not mounting),
    /// and must not write that over the weekly job's report as "fail".
    #[test]
    fn the_monthly_usb_check_leaves_the_weekly_report_alone_unless_it_finds_damage() {
        let old = json!({"job":"external","status":"pass","started_at":100.0,"finished_at":160.0,"last_success":160.0});
        let row = running_row("external", 200.0, &old);
        let full = || Error::new("Nonempty mount destination refused");
        // Tolerated by the monthly run: the weekly pass stays.
        assert_eq!(
            settled_report(row.clone(), &old, &Err(full()), &monthly_check_keeps),
            old
        );
        // The weekly copy itself still fails on it.
        assert_eq!(
            settled_report(row.clone(), &old, &Err(full()), &gave_way)["status"],
            "fail"
        );
        // Damage is the copies' failure, found by either run.
        let damage = || damaged(&["HDD archive: 2 files".to_string()]);
        let failed = settled_report(row.clone(), &old, &Err(damage()), &monthly_check_keeps);
        assert_eq!(failed["status"], "fail");
        assert!(failed["reason"].as_str().unwrap().starts_with(INTEGRITY));
        // Damage whatever its words, and a sentence that only starts like it is not.
        let reworded = damage().reworded("Reworded damage");
        let failed = settled_report(row.clone(), &old, &Err(reworded), &monthly_check_keeps);
        assert_eq!(failed["status"], "fail");
        let lookalike = Error::new(&format!("{INTEGRITY}HDD archive: 2 files"));
        assert!(monthly_check_keeps(&lookalike));
        // A copy that went through is the weekly job's result too.
        let passed = settled_report(row, &old, &Ok(Outcome::default()), &monthly_check_keeps);
        assert_eq!(passed["status"], "pass");
        let source = include_str!("backup.rs");
        let copy = &source[source.find("fn usb_copy(").unwrap()..];
        let copy = &copy[..copy.find("\n}\n").unwrap()];
        let at = |s: &str| copy.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(
            at("if weekly {") < at("&gave_way") && at("&gave_way") < at("&monthly_check_keeps")
        );
        assert!(at("&monthly_check_keeps") < at("execute_keeping("));
    }
    /// The nightly music backup on a HDD remounted read-only (ext4), or on one Linux shut
    /// down (XFS), says so in words, not only "Read-only file system (os error 30)" or
    /// "Input/output error (os error 5)"; so do check-drives and Docker's start guard.
    #[test]
    fn a_drive_that_takes_no_writes_is_said_so_before_a_job_writes() {
        let hdd = Path::new("/mnt/nekoserver-media");
        let shut = no_writes_said("media_hdd", hdd, true, false).unwrap();
        assert!(
            shut.starts_with("The media drive (/mnt/nekoserver-media) stopped answering"),
            "{shut}"
        );
        for said in [
            shut,
            no_writes_said("data_ssd", Path::new("/srv/nekoserver"), false, true).unwrap(),
        ] {
            assert!(said.contains("sudo bash install.sh --recover"), "{said}");
            assert!(said.contains(common::shared("recovery_menu", "check_drive")));
        }
        let ro = no_writes_said("d3", Path::new("/mnt/nekoserver-drives/d3"), false, true).unwrap();
        assert!(ro.starts_with("The Extra drive d3 (/mnt/nekoserver-drives/d3) takes no new files"));
        assert_eq!(no_writes_said("media_hdd", hdd, false, false), None);
        assert_eq!(
            no_writes("media_hdd", &crate::testkit::temp_dir(), false),
            None
        );
        // The SSD before a job writes its report; the HDD after, so its reason is in the
        // report; and in the drive check every job, setup and Docker's start guard make
        // (that one only for a drive shut down: the recovery menu must still reach a
        // read-only drive to check it). A drive with only films or music stops no backup.
        let source = include_str!("backup.rs");
        let body = &source[source.find("fn execute_keeping<").unwrap()..];
        let running = body.find("running_row(").unwrap();
        assert!(body.find("ssd_takes_writes(data)?").unwrap() < running);
        assert!(running < body.find("backup_drives_take_writes(cfg").unwrap());
        // The backup drives, only for a job that uses the backups: the HDD named by settings
        // that cannot be read stops every other job, and never the system updates.
        let unread = scratch("takes-writes").join("settings.json");
        assert!(backup_drives_take_writes(&unread, None).is_err());
        assert!(backup_drives_take_writes(&unread, Some(&["backups"])).is_err());
        assert!(backup_drives_take_writes(&unread, Some(&[])).is_ok());
        // The backups moved to Extra drive d4: d4 is checked too, by its own name.
        let mut c =
            json!({"media_mount": "/mnt/nekoserver-media", "storage": {"d4": {"uuid": "d4"}}});
        let keys = |c: &Value| {
            backup_drives(c)
                .unwrap()
                .into_iter()
                .map(|(k, _)| k)
                .collect::<Vec<_>>()
        };
        assert_eq!(keys(&c), ["media_hdd"]);
        c["locations"]["backups"] = json!("d4");
        assert_eq!(keys(&c), ["media_hdd", "d4"]);
        assert_eq!(
            backup_drives(&c).unwrap()[1].1,
            common::drive_folder(&c, "d4").unwrap()
        );
        let checked = &source[source.find("pub(crate) fn checked_drive(").unwrap()..];
        assert!(
            checked.find("no_writes(key, path, true)").unwrap()
                < checked.find("drive_at(").unwrap()
        );
    }
    /// A findmnt killed on a drive a copy keeps busy is answered by the kernel's mount
    /// table, in the USB drive's check between the weekly copy's parts as in the others.
    #[test]
    fn a_busy_usb_drive_is_checked_without_reading_it() {
        let source = include_str!("backup.rs");
        let check = &source[source.find("pub fn validate_external(").unwrap()..];
        let check = &check[..check.find("\n}\n").unwrap()];
        assert!(
            check.contains("Err(_) => common::mount_table_entry(dest)"),
            "{check}"
        );
    }
    /// The weekly run with no change since its last list says "the 100000 files you have
    /// now are the same as in the last list", with the verb in its place.
    #[test]
    fn an_unchanged_list_is_said_in_plain_words() {
        let list = Path::new("/hdd/archive/.neko-inventory/x.json.gz");
        assert_eq!(
            unchanged_list_said("Nextcloud", 100000, list),
            "Nextcloud: the 100000 files you have now are the same as in the last list (/hdd/archive/.neko-inventory/x.json.gz), so no new list was written."
        );
        assert!(unchanged_list_said("Nextcloud", 1, list)
            .starts_with("Nextcloud: the 1 file you have now is the same"));
    }
}

/// Tests of the USB drive's checksum list.
#[cfg(test)]
mod split_tests {
    use super::*;

    /// An unreadable checksum list on the USB drive is never written over: a real run moves
    /// it aside (kept), a dry run leaves it exactly where it is.
    #[test]
    fn an_unreadable_usb_list_is_moved_aside_only_by_a_real_run() {
        let dest =
            crate::testkit::temp_dir().join(format!("neko-usb-ledger-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dest);
        fs::create_dir_all(&dest).unwrap();
        fs::write(dest.join(LEDGER), b"not a checksum list").unwrap();
        let aside = |dest: &Path| -> Vec<String> {
            fs::read_dir(dest)
                .unwrap()
                .flatten()
                .map(|e| e.file_name().to_string_lossy().to_string())
                .filter(|n| n.starts_with(&format!("{LEDGER}.unreadable-")))
                .collect()
        };
        assert!(open_usb_ledger(&dest, false).unwrap().is_none());
        assert_eq!(fs::read(dest.join(LEDGER)).unwrap(), b"not a checksum list");
        assert!(aside(&dest).is_empty());
        assert!(open_usb_ledger(&dest, true).unwrap().is_none());
        assert!(!dest.join(LEDGER).exists());
        assert_eq!(aside(&dest).len(), 1);
        let _ = fs::remove_dir_all(&dest);
    }
}
