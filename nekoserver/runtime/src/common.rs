use crate::words::{counted, filled, listed, Forms, How, Technical};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    ffi::CString,
    fmt,
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    os::unix::{
        ffi::OsStrExt,
        fs::{OpenOptionsExt, PermissionsExt},
        io::AsRawFd,
        process::CommandExt,
    },
    path::{Component, Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
/// What went wrong, for the code that decides what to do about it: retry, wait, skip
/// quietly or fail. The words of an error are for people only and may be reworded or
/// translated, so no decision is ever taken by reading them.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum ErrorKind {
    /// Any other failure.
    #[default]
    Other,
    /// The job gave way to setup or to a change on the Drives or Media folders page, an
    /// upgrade or a drive move (POSTPONED, POSTPONED_FOR_WORK): no failure.
    Postponed,
    /// The job gave way to the monthly run (backup.rs MONTHLY_YIELD, MONTHLY_SKIP).
    GaveWayToMonthly,
    /// A backup copy failed its checksum check (backup.rs INTEGRITY): damage.
    BackupDamaged,
    /// The monthly run's night ended (maintenance.rs `night_was_over`), and whether before
    /// the apps were stopped (NIGHT_BEFORE_STOP: nothing was changed).
    NightEnded,
    NightEndedBeforeStop,
    /// Nextcloud could not write its test file (maintenance/nextcloud_probe.rs).
    ProbeFailed,
    /// No apps are selected for the monthly check (maintenance.rs NO_APPS).
    NoApps,
    /// The drive written to is full (ENOSPC, EDQUOT).
    DriveFull,
    /// The alert server was not reached at all (UNREACHED).
    Unreached,
    /// Another job holds the lock (LOCK_BUSY).
    LockBusy,
    /// A job waited its whole time for another job's lock (WAITED_OUT).
    WaitedOut,
    /// A program was stopped at NekoServer's time limit for it (TIME_LIMIT_FOR_IT).
    TimedOut,
    /// The configured home network is not active (startup.rs LAN_GONE).
    LanGone,
    /// An app's API did not answer yet: it may still be starting (media.rs STARTING).
    NotReady,
    /// An app's API answered 404 (media.rs NOT_THERE).
    NotThere,
    /// An app's API refused NekoServer's key (media.rs REJECTED).
    Rejected,
    /// A folder holds more files than NekoServer lists (host_snapshot.rs TOO_MANY).
    TooMany,
    /// A file changed or was disconnected while it was copied (backup.rs): in use, next run.
    SourceChanged,
    /// A program NekoServer ran ended with an error (`failed`): its own words are in
    /// `Error::program_said`.
    ProgramFailed,
    /// The USB backup drive is not plugged in (backup.rs USB_MISSING).
    UsbMissing,
    /// A drive of the settings is not connected: nothing is mounted where it belongs
    /// (backup.rs `drive_check`).
    DriveMissing,
    /// An update or check failed, and putting things back as they were failed too
    /// (maintenance.rs): the report says so ("way_back_failed").
    WayBackFailed,
    /// An app did not stop cleanly for its backup, so nothing was copied (app_snapshot.rs).
    AppNotStopped,
}
#[derive(Debug)]
pub struct Error {
    kind: ErrorKind,
    text: String,
    /// What the program that failed said (its error output, `failed`), apart from
    /// NekoServer's words around it: a decision on another program's own words reads
    /// only these. Empty for NekoServer's own failures.
    program_said: String,
    /// The code that program ended with (`failed`), None for any other failure.
    exit_code: Option<i32>,
}
impl Error {
    pub fn new(s: &str) -> Self {
        Self::of(ErrorKind::Other, s)
    }
    /// An error of `kind`, said in `text`.
    pub fn of(kind: ErrorKind, text: &str) -> Self {
        Self {
            kind,
            text: text.into(),
            program_said: String::new(),
            exit_code: None,
        }
    }
    /// A program's failure (ProgramFailed) said in `text`, the program's own words
    /// being `said`.
    pub fn by_program(text: &str, said: &str) -> Self {
        Self {
            program_said: said.into(),
            ..Self::of(ErrorKind::ProgramFailed, text)
        }
    }
    pub fn kind(&self) -> ErrorKind {
        self.kind
    }
    pub fn is(&self, kind: ErrorKind) -> bool {
        self.kind == kind
    }
    /// What the failed program said (see `program_said`), "" when no program said it.
    pub fn program_said(&self) -> &str {
        &self.program_said
    }
    /// The code the failed program ended with (see `exit_code`).
    pub fn exit_code(&self) -> Option<i32> {
        self.exit_code
    }
    /// The same failure said in other words (a wrapper adding what was being done): its
    /// kind and the program's own words stay, so the decision about it does not change.
    pub fn reworded(&self, text: &str) -> Self {
        self.of_kind(self.kind, text)
    }
    /// The same failure as one of `kind`, said in `text`: what the program said and the
    /// code it ended with stay.
    pub fn of_kind(&self, kind: ErrorKind, text: &str) -> Self {
        Self {
            kind,
            text: text.into(),
            program_said: self.program_said.clone(),
            exit_code: self.exit_code,
        }
    }
}
impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.text)
    }
}
impl std::error::Error for Error {}
impl From<std::io::Error> for Error {
    // The system's own reason ("No space left on device") is kept, so a full or failing
    // drive is never reported as an unexplained failure.
    fn from(e: std::io::Error) -> Self {
        // A full drive is said in plain words with what to do (the job's stage says which
        // drive), instead of only "No space left on device (os error 28)".
        if matches!(e.raw_os_error(), Some(libc::ENOSPC) | Some(libc::EDQUOT)) {
            return Self::of(
                ErrorKind::DriveFull,
                &filled(
                    "{full} ({error}). Free up space on it, or move to a bigger drive",
                    &[("full", &DRIVE_FULL), ("error", &e)],
                ),
            );
        }
        Self::new(&filled(
            "Your server couldn't read or save a file, or start a program: {error}",
            &[("error", &e)],
        ))
    }
}
/// How the error of a full drive begins (see From<std::io::Error>).
const DRIVE_FULL: &str = "The drive NekoServer was saving to is full";
/// Whether `e` says that the drive written to is full.
pub fn drive_full(e: &Error) -> bool {
    e.is(ErrorKind::DriveFull)
}
impl From<serde_json::Error> for Error {
    // The parser's own reason is kept ("expected value at line 1 column 1"); what is read
    // from a file goes through json_from or settings_json, which name the file too.
    fn from(e: serde_json::Error) -> Self {
        Self::new(&filled(
            "NekoServer couldn't read a saved file or a program's answer, because it is damaged ({error})",
            &[("error", &e)],
        ))
    }
}
/// An I/O error with the file or folder it was about, so a failure names the file instead
/// of only "No such file or directory (os error 2)".
pub fn at(e: std::io::Error, path: &Path) -> Error {
    if e.kind() == std::io::ErrorKind::NotFound {
        return Error::new(&filled(
            "{file} is missing ({error})",
            &[("file", &Technical(path.display())), ("error", &e)],
        ));
    }
    let error = Error::from(e);
    error.reworded(&filled(
        "{error}, at {file}",
        &[("error", &error), ("file", &Technical(path.display()))],
    ))
}
/// The error of a program that could not be started, with its name: otherwise a program
/// that is not installed gives the same "No such file or directory" as a missing file.
pub fn not_started(e: std::io::Error, program: &str) -> Error {
    if e.kind() == std::io::ErrorKind::NotFound {
        return Error::new(&filled(
            "The program {program} is not installed, so NekoServer couldn't start it ({error}). Run setup again to install what NekoServer needs: sudo bash install.sh",
            &[("program", &Technical(&program)), ("error", &e)],
        ));
    }
    Error::new(&filled(
        "NekoServer couldn't start the program {program}: {error}",
        &[("program", &Technical(&program)), ("error", &e)],
    ))
}
/// What to do about a settings file of NekoServer's own that is missing or damaged.
const WRITE_ANEW: &str = "Run setup again to write a new one: sudo bash install.sh";
/// A settings file setup wrote is there (`what_for`: "the outage warnings"): its details, or
/// that it is missing, by name, with what to do.
pub fn settings_there(path: &Path, what_for: &str) -> Result<fs::Metadata> {
    fs::metadata(path).map_err(|e| match e.kind() {
        std::io::ErrorKind::NotFound => Error::new(&filled(
            "The settings file for {what} is missing: {file}. {advice}",
            &[
                ("what", &what_for),
                ("file", &Technical(path.display())),
                ("advice", &WRITE_ANEW),
            ],
        )),
        _ => at(e, path),
    })
}
/// A settings file setup wrote, read whole; a missing or damaged one is named.
pub fn settings_json(path: &Path, what_for: &str, limit: usize) -> Result<Value> {
    settings_there(path, what_for)?;
    serde_json::from_slice(&bytes(path, limit)?).map_err(|e| {
        Error::new(&filled(
            "NekoServer couldn't read the settings file for {what}, {file} ({error}). It was changed by hand, or it is damaged. {advice}",
            &[
                ("what", &what_for),
                ("file", &Technical(path.display())),
                ("error", &e),
                ("advice", &WRITE_ANEW),
            ],
        ))
    })
}
/// The folder a service keeps at `path` (/run/<name>, /var/lib/<name>). For a service with
/// a user of its own (DynamicUser=), systemd keeps it in `private/<name>` beside it and
/// puts a link at `path`: that folder is the one used then, as no link is ever followed.
pub fn unit_folder(path: &Path) -> PathBuf {
    let (Some(parent), Some(name)) = (path.parent(), path.file_name()) else {
        return path.to_path_buf();
    };
    match fs::read_link(path) {
        Ok(target) if target == Path::new("private").join(name) => parent.join(target),
        _ => path.to_path_buf(),
    }
}
#[cfg(test)]
mod unit_folder_tests {
    use super::*;
    #[test]
    fn systemds_link_to_a_private_folder_is_followed_and_no_other() {
        let top =
            crate::testkit::temp_dir().join(format!("neko-unit-folder-{}", std::process::id()));
        fs::create_dir_all(top.join("private/alerts")).unwrap();
        fs::create_dir_all(top.join("plain")).unwrap();
        std::os::unix::fs::symlink("private/alerts", top.join("alerts")).unwrap();
        std::os::unix::fs::symlink("/etc", top.join("elsewhere")).unwrap();
        assert_eq!(unit_folder(&top.join("alerts")), top.join("private/alerts"));
        assert_eq!(unit_folder(&top.join("plain")), top.join("plain"));
        assert_eq!(unit_folder(&top.join("elsewhere")), top.join("elsewhere"));
        assert_eq!(unit_folder(&top.join("missing")), top.join("missing"));
        let _ = fs::remove_dir_all(top);
    }
}
/// The private settings file a service is given: systemd's copy of it (the unit's
/// `LoadCredential=config:<path>`, in $CREDENTIALS_DIRECTORY, readable by the service's
/// own user alone) when there is one, else `path` itself, read as root (an older unit
/// runs as root): it must then be root's, private. `refused`: said otherwise.
pub fn private_settings(path: &Path, what_for: &str, refused: &str) -> Result<PathBuf> {
    let given = std::env::var_os("CREDENTIALS_DIRECTORY").map(|d| Path::new(&d).join("config"));
    private_settings_from(given.filter(|g| g.exists()), path, what_for, refused)
}
fn private_settings_from(
    credential: Option<PathBuf>,
    path: &Path,
    what_for: &str,
    refused: &str,
) -> Result<PathBuf> {
    use std::os::unix::fs::MetadataExt;
    if let Some(given) = credential {
        let given = safe(&given)?;
        let m = settings_there(&given, what_for)?;
        let euid = euid();
        // systemd hands it to the service's user (or keeps it root's), never to others.
        if !(m.uid() == euid || m.uid() == 0) || m.mode() & 0o007 != 0 {
            return Err(Error::new(refused));
        }
        return Ok(given);
    }
    require_root()?;
    let path = safe(path)?;
    let m = settings_there(&path, what_for)?;
    if m.uid() != 0 || m.mode() & 0o077 != 0 {
        return Err(Error::new(refused));
    }
    Ok(path)
}
#[cfg(test)]
mod private_settings_tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    #[test]
    fn a_service_reads_systemds_copy_and_others_may_not_read_it() {
        let dir =
            crate::testkit::temp_dir().join(format!("neko-credential-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let copy = dir.join("config");
        fs::write(&copy, b"{}").unwrap();
        let old = Path::new("/etc/nekoserver-heartbeat/config.json");
        fs::set_permissions(&copy, fs::Permissions::from_mode(0o400)).unwrap();
        let read = private_settings_from(Some(copy.clone()), old, "The test's", "refused");
        assert_eq!(read.unwrap(), copy);
        fs::set_permissions(&copy, fs::Permissions::from_mode(0o404)).unwrap();
        let read = private_settings_from(Some(copy.clone()), old, "The test's", "refused");
        assert_eq!(read.unwrap_err().to_string(), "refused");
        // A missing copy is named, as a missing settings file is.
        let gone = private_settings_from(Some(dir.join("gone")), old, "The test's", "refused");
        assert!(gone.unwrap_err().to_string().contains("is missing"));
        let _ = fs::remove_dir_all(dir);
    }
    #[test]
    fn without_a_copy_the_file_itself_is_read_by_root_alone() {
        let old = Path::new("/nonexistent/nekoserver-test/config.json");
        let read = private_settings_from(None, old, "The test's", "refused");
        if root() {
            assert!(read.unwrap_err().to_string().contains("is missing"));
        } else {
            assert!(read
                .unwrap_err()
                .to_string()
                .contains("needs administrator rights"));
        }
    }
}
/// The JSON a file holds, for a file that must hold it; one that does not is named
/// (a bare "Invalid JSON" said neither which file nor what was wrong with it).
/// The JSON a file holds, for a file that must hold it; one that does not is named,
/// with the parser's reason (a bare "Invalid JSON" says neither).
pub fn json_from(path: &Path, limit: usize) -> Result<Value> {
    serde_json::from_slice(&bytes(path, limit)?).map_err(|e| {
        Error::new(&filled(
            "NekoServer couldn't read {file}: it is damaged ({error})",
            &[("file", &Technical(path.display())), ("error", &e)],
        ))
    })
}
pub type Result<T> = std::result::Result<T, Error>;
/// The most of a job's report (reports/jobs) that is read back. It is written to fit
/// (backup::report_that_fits): the next run would read a bigger one as empty and lose
/// its last success.
pub const REPORT_LIMIT: usize = 64_000;
/// An amount of time, for words::counted: "1 second", "30 minutes".
pub const SECONDS: Forms = Forms::new("{count} second", "{count} seconds");
pub const MINUTES: Forms = Forms::new("{count} minute", "{count} minutes");
pub const HOURS: Forms = Forms::new("{count} hour", "{count} hours");
pub const DAYS: Forms = Forms::new("{count} day", "{count} days");
/// `result`, with a later failure (unmounting, writing the report) added after its own
/// error instead of replacing it: the first error is the one that explains the run.
pub fn first_error<T>(result: Result<T>, later: Result<()>) -> Result<T> {
    match (result, later) {
        (Err(first), Err(also)) => Err(first.reworded(&format!("{first} (also: {also})"))),
        (result, Ok(())) => result,
        (Ok(_), Err(also)) => Err(also),
    }
}
/// A time (seconds since 1970) as saved, for showing: a value from a clock that was
/// ahead is shown as now instead of being hidden; anything that is not a time is null.
/// Saved values are never changed this way, so a clock put back loses nothing.
pub fn shown_time(v: &Value, now: f64) -> Value {
    v.as_f64()
        .filter(|t| t.is_finite() && *t >= 0.0)
        .map(|t| serde_json::json!(t.min(now)))
        .unwrap_or(Value::Null)
}
/// A time kept as it was saved (any finite, non-negative number), or null.
pub fn kept_time(v: &Value) -> Value {
    num(v, 0.0, f64::MAX)
}
/// Changed so recently (or written a moment ahead of the clock) that it may still be
/// written to: less than `age` seconds from now either way. A file dated further ahead
/// was dated by a wrong clock; it is copied (every copy is verified), never left for a
/// time that may never come.
pub fn settling(modified: f64, age: f64) -> bool {
    (now() - modified).abs() < age
}
/// Drives a running job writes its backups to: (where it is mounted, its device number
/// when the job checked it). See `expect_drive`.
static DRIVES: Mutex<Vec<(PathBuf, u64)>> = Mutex::new(Vec::new());
/// Held while a job writes to the drive mounted at `root`: until it is dropped, every
/// folder, file and publish below `root` first checks the drive is still the one that
/// was mounted there. A drive that drops out mid-job leaves an empty folder on the
/// system disk; without this check the backup would carry on writing into it.
pub struct DriveHold(PathBuf, u64);
impl Drop for DriveHold {
    fn drop(&mut self) {
        if let Ok(mut drives) = DRIVES.lock() {
            if let Some(i) = drives.iter().position(|d| d.0 == self.0 && d.1 == self.1) {
                drives.remove(i);
            }
        }
    }
}
/// Remember the drive now mounted at `root` (checked by the caller) for `on_drive`.
pub fn expect_drive(root: &Path) -> Result<DriveHold> {
    use std::os::unix::fs::MetadataExt;
    expect_device(root, fs::metadata(root)?.dev())
}
fn expect_device(root: &Path, dev: u64) -> Result<DriveHold> {
    DRIVES
        .lock()
        .map_err(|_| Error::new("NekoServer couldn't check the drives"))?
        .push((root.to_path_buf(), dev));
    Ok(DriveHold(root.to_path_buf(), dev))
}
/// Is `path` (to be written) still on the drive the job started with? Only paths below a
/// drive held with `expect_drive` are checked.
pub fn on_drive(path: &Path) -> Result<()> {
    use std::os::unix::fs::MetadataExt;
    let drives = DRIVES
        .lock()
        .map(|d| d.clone())
        .map_err(|_| Error::new("NekoServer couldn't check the drives"))?;
    for (root, dev) in drives {
        if path.starts_with(&root) && !fs::metadata(&root).is_ok_and(|m| m.dev() == dev) {
            return Err(Error::new(&filled(
                "The drive at {folder} was disconnected or failed during the backup, so the backup stopped. Nothing was saved on the system drive instead. Connect the drive again, then run the backup again",
                &[("folder", &Technical(root.display()))],
            )));
        }
    }
    Ok(())
}
impl DriveHold {
    /// A job's result, said as the drive being gone when it failed after the held drive
    /// was disconnected. The check before each write catches most of this, but a drive unplugged
    /// between that check and the write (or while a file is being read) leaves only the raw
    /// error of that step (".neko-part is missing (No such file or directory)"), which
    /// does not say the drive was disconnected.
    pub fn unless_gone<T>(&self, result: Result<T>) -> Result<T> {
        match result {
            Err(e) => Err(on_drive(&self.0).err().unwrap_or(e)),
            done => done,
        }
    }
}
pub fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}
pub fn root() -> bool {
    euid() == 0
}
/// The user this process acts as (its effective user ID).
pub fn euid() -> u32 {
    // SAFETY: geteuid takes no arguments, cannot fail and only reads this process's own
    // credentials (POSIX: "always successful").
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe { libc::geteuid() }
}
pub fn require_root() -> Result<()> {
    if !root() {
        return Err(Error::new(
            "This needs administrator rights. Run it with sudo",
        ));
    }
    Ok(())
}
pub fn safe(path: &Path) -> Result<PathBuf> {
    for p in path.ancestors() {
        match fs::symlink_metadata(p) {
            Ok(m) if m.file_type().is_symlink() => {
                return Err(Error::new(&filled(
                    "{link} is a link to another place, and NekoServer doesn't follow links here ({path})",
                    &[
                        ("link", &Technical(p.display())),
                        ("path", &Technical(path.display())),
                    ],
                )))
            }
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e.into()),
        }
    }
    if path.components().any(|c| matches!(c, Component::ParentDir)) {
        return Err(Error::new(
            "NekoServer doesn't use a path that goes up with \"..\"",
        ));
    }
    Ok(path.to_path_buf())
}
pub fn mount_path(s: &str) -> Result<PathBuf> {
    safe(Path::new(s))?;
    unlooked_mount_path(s)
}
/// `mount_path` without a look at the folder itself, only at the folders above it: on a
/// share that stopped answering (a NAS away), a look at its folder waits for as long as
/// the NAS is away, which would freeze the NAS check before its own 20-second test write.
/// For a folder whose mount is then checked in the mount table (a link can't be a mount
/// point there).
pub fn unlooked_mount_path(s: &str) -> Result<PathBuf> {
    let path = Path::new(s);
    if let Some(above) = path.parent() {
        safe(above)?;
    }
    let p = path.to_path_buf();
    if p.components().any(|c| matches!(c, Component::ParentDir)) {
        return Err(Error::new(
            "NekoServer doesn't use a path that goes up with \"..\"",
        ));
    }
    if !p.is_absolute()
        || ["/", "/mnt", "/srv", "/home", "/var", "/tmp"].contains(&s)
        || !s
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"/._-".contains(&c))
    {
        return Err(Error::new("NekoServer can't use this folder for a drive: it must be a full path of its own, made of plain letters, digits, dots, dashes and underscores"));
    }
    Ok(p)
}
/// The facts setup and the runtime share (src/shared.json, read by setup too): where each
/// app's files live by default, the NAS check's file names, the services that write to
/// the drives. Built in, so one copy decides for both.
pub static SHARED: std::sync::LazyLock<serde_json::Value> = std::sync::LazyLock::new(|| {
    serde_json::from_str(include_str!("shared.json")).expect("shared.json is valid JSON")
});
/// One app of the shared catalogue: its id, name, what it is for and local port.
pub type App = (&'static str, &'static str, &'static str, u16);
/// Every app NekoServer can install, from shared.json (setup reads the same list).
pub static APPS: std::sync::LazyLock<Vec<App>> = std::sync::LazyLock::new(|| {
    SHARED["apps"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|app| {
            let text = |key: &str| app[key].as_str().unwrap_or("");
            let port = app["port"].as_u64().and_then(|p| u16::try_from(p).ok());
            (text("id"), text("name"), text("role"), port.unwrap_or(0))
        })
        .collect()
});
/// The one name of a backup, check or update, by its report's id (shared.json, which setup
/// reads too); "" for an id that has none.
pub fn job_name(id: &str) -> &'static str {
    SHARED["job_names"][id].as_str().unwrap_or("")
}
/// The media apps (one Compose project, their own setup checks).
pub static MEDIA_APPS: std::sync::LazyLock<Vec<&str>> = std::sync::LazyLock::new(|| {
    SHARED["apps"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|app| app["media"] == true)
        .filter_map(|app| app["id"].as_str())
        .collect()
});
/// The media apps come in three groups, each chosen on its own in setup: "photos",
/// "movies" and "music" under "media_apps". The same rules as neko_common
/// (media_group, media_services, immich_wanted).
/// A group is part of this server: its own answer, else on unless "wanted" is false
/// (settings without per-group answers have all of them). "downloads" (the apps that find
/// and download) is a switch beside the three: its own answer counts with films or music
/// on; without one it follows "movies", the group older settings set them up with.
pub fn media_group(cfg: &Value, group: &str) -> bool {
    // Finding and downloading, a small switch inside each of the two groups, on unless
    // switched off; "downloads" (Prowlarr, qBittorrent) is whether either is set up.
    if group == "movies_downloads" || group == "music_downloads" {
        return cfg["media_apps"][group] != false;
    }
    if group == "downloads" {
        return [("movies", "movies_downloads"), ("music", "music_downloads")]
            .iter()
            .any(|(of, switch)| media_group(cfg, of) && media_group(cfg, switch));
    }
    match cfg["media_apps"][group].as_bool() {
        Some(chosen) => chosen,
        None => cfg["media_apps"]["wanted"] != false,
    }
}
/// Every group the app belongs to is on (shared.json "groups").
pub fn app_wanted(cfg: &Value, app: &str) -> bool {
    SHARED["apps"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|a| a["id"] == app)
        .and_then(|a| a["groups"].as_array())
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .all(|group| media_group(cfg, group))
}
/// The media apps set up: those in media.services whose groups are on, and Bazarr with
/// Sonarr or Radarr (subtitles_counted).
pub fn media_services(cfg: &Value) -> Vec<&str> {
    let listed = cfg["media"]["services"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|app| app_wanted(cfg, app))
        .collect();
    subtitles_counted(cfg, listed)
}
/// The app that finds subtitles, the apps whose films and shows it finds them for, and
/// the app they are watched in.
const SUBTITLE_APP: &str = "bazarr";
const SUBTITLE_SOURCES: [&str; 2] = ["sonarr", "radarr"];
const SUBTITLE_PLAYER: &str = "jellyfin";
/// Automatic subtitles come with Sonarr and Radarr, as neko_common.listed_media_apps
/// says: Bazarr counted whenever Jellyfin and either of them are in `listed`, whatever
/// media.services lists (a list saved before Bazarr has none), unless "wanted" is false
/// under "subtitles". Never without Jellyfin: a server without it is not given it.
fn subtitles_counted<'a>(cfg: &Value, listed: Vec<&'a str>) -> Vec<&'a str> {
    let others: Vec<&str> = listed
        .iter()
        .copied()
        .filter(|app| *app != SUBTITLE_APP)
        .collect();
    let wanted = cfg["subtitles"]["wanted"] != false
        && others.contains(&SUBTITLE_PLAYER)
        && others.iter().any(|app| SUBTITLE_SOURCES.contains(app));
    if !wanted {
        others
    } else if listed.contains(&SUBTITLE_APP) {
        listed
    } else {
        [others, vec![SUBTITLE_APP]].concat()
    }
}
/// The app drive and the media drive are one filesystem by choice (setup's storage page:
/// both kept on the disk Linux runs from, or both on one drive of their own, mounted at
/// ONE_DRIVE). Each is then a folder of it ("folder" in its record), mounted
/// at the role's place and told apart by the folder findmnt shows there ("subvolume"),
/// which every drive check compares. Only then may the two carry one UUID: two drives
/// with one UUID (a copy), or a drive mounted at the wrong place, are still refused.
pub fn roles_share_one_filesystem(cfg: &Value) -> bool {
    let storage = &cfg["storage"];
    let folder = |key: &str| {
        storage[key]["folder"]
            .as_str()
            .is_some_and(|f| !f.is_empty())
    };
    let kept = |key: &str| storage[key]["subvolume"].as_str().unwrap_or("");
    folder("data_ssd")
        && folder("media_hdd")
        && !kept("data_ssd").is_empty()
        && !kept("media_hdd").is_empty()
        && kept("data_ssd") != kept("media_hdd")
}
/// Where one drive that holds both the apps and the media is mounted (modules/storage.py
/// ONE_DRIVE); each role is a folder of it, bind-mounted at the role's own place.
pub const ONE_DRIVE: &str = "/mnt/nekoserver-drives/one";
/// Both roles are folders of the one drive mounted at ONE_DRIVE (not the disk Linux runs
/// from): that drive's own mount is then the one to bring back first.
pub fn one_drive(cfg: &Value) -> bool {
    let inside = |key: &str| {
        cfg["storage"][key]["folder"]
            .as_str()
            .is_some_and(|f| Path::new(f).starts_with(ONE_DRIVE) && f != ONE_DRIVE)
    };
    roles_share_one_filesystem(cfg) && inside("data_ssd") && inside("media_hdd")
}
/// Two folders are on one filesystem (the same device): one drive's free space counts
/// once for both.
pub fn same_filesystem(a: &Path, b: &Path) -> bool {
    use std::os::unix::fs::MetadataExt;
    match (fs::metadata(a), fs::metadata(b)) {
        (Ok(a), Ok(b)) => a.dev() == b.dev(),
        _ => false,
    }
}
/// Immich is set up: photos.deploy_immich, and the Photos group not left out.
pub fn immich_wanted(cfg: &Value) -> bool {
    media_group(cfg, "photos") && cfg["photos"]["deploy_immich"] == true
}
/// The private Tailscale port the gateway publishes `app` on (shared.json "tailnet"),
/// for the apps it can publish.
pub fn tailnet_port(app: &str) -> Option<u16> {
    SHARED["apps"].as_array()?.iter().find(|a| a["id"] == app)?["tailnet"]
        .as_u64()
        .and_then(|p| u16::try_from(p).ok())
}
/// The local port of `app`, when it is one of the catalogue's.
pub fn app_port(app: &str) -> Option<u16> {
    APPS.iter().find(|a| a.0 == app).map(|a| a.3)
}
/// The recovery record (journal) of `job` (shared.json "recovery"), which its resume
/// service finishes; setup and the uninstaller look for the same file.
pub fn journal(job: &str) -> &'static str {
    SHARED["recovery"][job]["journal"].as_str().unwrap_or("")
}
/// A text field at the top of SHARED.
pub fn shared_text(key: &str) -> &'static str {
    SHARED[key].as_str().unwrap_or("")
}
/// A text field of SHARED.
pub fn shared(section: &str, key: &str) -> &'static str {
    SHARED[section][key].as_str().unwrap_or("")
}
/// A list of the shared facts: `path` names it, as ["compose", "service_keys"].
pub fn shared_list(path: &[&str]) -> Vec<&'static str> {
    path.iter()
        .fold(&*SHARED, |v, key| &v[*key])
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(serde_json::Value::as_str)
        .collect()
}
/// Where `what` is by default ("ssd" or "media") and its folders on that drive.
/// The `n`th folder shared.json names for `what` ("music": 0 the library, 1 its
/// downloads), under the drive that holds it: the one place the names are written.
pub fn shared_folder(what: &str, n: usize) -> &'static str {
    location_of(what).1.get(n).copied().unwrap_or("")
}
fn location_of(what: &str) -> (&'static str, Vec<&'static str>) {
    let place = &SHARED["locations"][what];
    let folders = place["folders"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(serde_json::Value::as_str)
        .collect();
    (place["default"].as_str().unwrap_or("ssd"), folders)
}
/// The drive's folder that holds `what` ("photos", "music", "cloud"), as setup chose it
/// ("locations": "ssd" or "media", neko_common.LOCATIONS); without that setting the
/// older layout applies: photos and music on the SSD, Nextcloud's files on the media drive.
pub fn files_root(cfg: &serde_json::Value, what: &str) -> Result<PathBuf> {
    let (default, _) = location_of(what);
    let chosen = cfg["locations"][what].as_str().unwrap_or(default);
    drive_folder(cfg, chosen).ok_or_else(|| {
        Error::new(&filled(
            "\"{what}\" under \"locations\" in my-config.json must be \"ssd\", \"media\" or a drive listed under \"storage\"",
            &[("what", &what)],
        ))
    })
}
/// Where drives beyond the SSD and the media drive are mounted, each in a folder of its
/// name (free placement; neko_common.EXTRA_MOUNTS).
pub const EXTRA_MOUNTS: &str = "/mnt/nekoserver-drives";
/// A drive beyond the two is listed under "storage" by a short name ("d3").
pub fn extra_drive(cfg: &serde_json::Value, name: &str) -> bool {
    let plain = !name.is_empty()
        && name.len() <= 16
        && name.starts_with(|c: char| c.is_ascii_lowercase())
        && name
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit());
    plain && !["ssd", "media"].contains(&name) && cfg["storage"][name].is_object()
}
/// Where a drive is mounted: the app folder for "ssd", the media folder for "media",
/// EXTRA_MOUNTS/<name> for another one under "storage"; None for anything else.
pub fn drive_folder(cfg: &serde_json::Value, drive: &str) -> Option<PathBuf> {
    match drive {
        "ssd" => mount_path(cfg["data_mount"].as_str().unwrap_or("")).ok(),
        "media" => mount_path(cfg["media_mount"].as_str().unwrap_or("")).ok(),
        name if extra_drive(cfg, name) => Some(Path::new(EXTRA_MOUNTS).join(name)),
        _ => None,
    }
}
/// Where an app installed on another drive ("installed": {app: drive} in the
/// settings setup writes for the jobs) keeps its settings on that drive: the folder
/// <where the drive is mounted>/nekoserver, which holds appdata/<app>. That folder is
/// mounted at the app's usual place (<app drive>/appdata/<app>). None for an app on the
/// app drive; an error when the settings name something that is no drive.
pub fn installed_base(cfg: &serde_json::Value, app: &str) -> Result<Option<PathBuf>> {
    let named = &cfg["installed"][app];
    if named.is_null() {
        return Ok(None);
    }
    named
        .as_str()
        .filter(|drive| extra_drive(cfg, drive))
        .and_then(|drive| drive_folder(cfg, drive))
        .map(|folder| Some(folder.join("nekoserver")))
        .ok_or_else(|| {
            Error::new(&filled(
                "\"{app}\" under \"installed\" in my-config.json must name a drive listed under \"storage\"",
                &[("app", &app)],
            ))
        })
}
/// Two paths are one folder (the same device and inode): a folder and the place it is
/// mounted at, say.
pub fn same_folder(a: &Path, b: &Path) -> bool {
    use std::os::unix::fs::MetadataExt;
    match (fs::metadata(a), fs::metadata(b)) {
        (Ok(a), Ok(b)) => a.dev() == b.dev() && a.ino() == b.ino(),
        _ => false,
    }
}
/// The kinds ("movies", "music": rows of the placement table) that have a folder the Media
/// folders page made on drive `name` (<name>/media/<kind>, saved with "made").
pub fn made_on(cfg: &serde_json::Value, name: &str) -> Vec<String> {
    cfg["placement"]
        .as_object()
        .into_iter()
        .flatten()
        .filter(|(_, row)| {
            row["extra"]
                .as_array()
                .into_iter()
                .flatten()
                .any(|entry| entry["made"] == name)
        })
        .map(|(kind, _)| kind.clone())
        .collect()
}
/// The extra drives a drive's return and the dashboard watch: those in use (below), then
/// those holding only a folder the Media folders page made, so such a drive pulled and
/// plugged in again is mounted again, its apps restarted, and shown as away meanwhile.
pub fn drives_watched(cfg: &serde_json::Value) -> Vec<String> {
    let mut found = drives_in_use(cfg);
    let made = cfg["placement"]
        .as_object()
        .into_iter()
        .flatten()
        .flat_map(|(_, row)| row["extra"].as_array().into_iter().flatten())
        .filter_map(|entry| entry["made"].as_str())
        .filter(|name| extra_drive(cfg, name));
    for name in made {
        if !found.iter().any(|f| f == name) {
            found.push(name.to_string());
        }
    }
    found
}
/// The extra drives something is placed on: an app's files ("locations"), or its
/// settings and database ("installed"). The ones every job checks.
pub fn drives_in_use(cfg: &serde_json::Value) -> Vec<String> {
    let mut found: Vec<String> = cfg["locations"]
        .as_object()
        .into_iter()
        .flatten()
        .chain(cfg["installed"].as_object().into_iter().flatten())
        .filter_map(|(_, drive)| drive.as_str())
        .filter(|drive| extra_drive(cfg, drive))
        .map(str::to_string)
        .collect();
    found.sort_by(|a, b| drive_order(a).cmp(&drive_order(b)));
    found.dedup();
    found
}
/// A drive name's place in a list: by its letters, then by the number it ends with, so
/// "d3" comes before "d10" (setup names new drives d3, d4 ... and never gives a lost
/// drive's name again, so d10 and up do occur; sorted as plain text, d10 would come first).
fn drive_order(name: &str) -> (&str, u64, &str) {
    let letters = name.trim_end_matches(|c: char| c.is_ascii_digit());
    let number = name[letters.len()..].parse().unwrap_or(0);
    (letters, number, name)
}
/// The folder the films, the shows and their downloads are in: as setup said ("paths":
/// "library", written only when they are off the media drive), else the media drive's.
pub fn movies_library(cfg: &serde_json::Value) -> Result<PathBuf> {
    if cfg["paths"]["library"].is_string() {
        return saved_path(cfg, "library");
    }
    Ok(files_root(cfg, "movies")?.join("library"))
}
/// How many errors Linux has counted on the ext4 filesystem mounted from `source`
/// (/dev/sdb1): kept in the filesystem itself until it is checked and repaired (e2fsck
/// resets it). Read from /sys without touching the drive, so a sleeping
/// HDD stays asleep. None when it isn't ext4 or can't be read.
pub fn ext4_errors(source: &str, sys: &Path) -> Option<u64> {
    let name = fs::canonicalize(source)
        .ok()?
        .file_name()?
        .to_str()?
        .to_string();
    let text = fs::read_to_string(sys.join(name).join("errors_count")).ok()?;
    text.trim().parse().ok()
}
/// The folder setup decided for `what` ("photos", "music", "downloads", "cloud"): read
/// from the settings it wrote for the runtime ("paths", native_runtime.storage_config),
/// never worked out again here, so the two halves can't disagree. It must be on the SSD
/// or the media drive the settings name. Settings without "paths" get the same folder
/// from the same rule (shared.json).
pub fn saved_path(cfg: &serde_json::Value, what: &str) -> Result<PathBuf> {
    if let Some(path) = cfg["paths"][what].as_str() {
        let path = safe(Path::new(path))?;
        // On the SSD, the media drive, or another drive something is placed on.
        let drives = ["ssd", "media"]
            .iter()
            .map(ToString::to_string)
            .chain(drives_in_use(cfg))
            .filter_map(|d| drive_folder(cfg, &d))
            .collect::<Vec<_>>();
        if !drives.iter().any(|d| path.starts_with(d) && path != *d) {
            return Err(Error::new(&filled(
                "\"{what}\" under \"paths\" in my-config.json is not on the apps drive, the media drive or a drive your settings place it on",
                &[("what", &what)],
            )));
        }
        return Ok(path);
    }
    let (place, folder) = match what {
        "downloads" => (
            "music",
            location_of("music").1.get(1).copied().unwrap_or(""),
        ),
        other => (other, location_of(other).1.first().copied().unwrap_or("")),
    };
    Ok(files_root(cfg, place)?.join(folder))
}
/// Immich's photos and videos.
pub fn photo_library(cfg: &serde_json::Value) -> Result<PathBuf> {
    saved_path(cfg, "photos")
}
pub fn music_library(cfg: &serde_json::Value) -> Result<PathBuf> {
    saved_path(cfg, "music")
}
pub fn relative(s: &str) -> Result<PathBuf> {
    let p = PathBuf::from(s);
    if p.is_absolute()
        || s.is_empty()
        || s == "."
        || p.components().any(|c| matches!(c, Component::ParentDir))
        || !s
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"/._-".contains(&c))
    {
        return Err(Error::new("NekoServer can't use this path: it must be a folder inside the drive, made of plain letters, digits, dots, dashes and underscores"));
    }
    Ok(p)
}
/// The age order of a backup named after its time (microseconds, then the process id).
/// One dated more than a day ahead was made while the clock was wrong, before it was put
/// right, so it counts as older than anything made since: it sorts first and is deleted
/// first, instead of looking newest and outliving every backup made with the right time.
pub type AgeKey = (bool, u128, u128);
pub fn age_key(micros: u128, pid: u128) -> AgeKey {
    let ahead = (now() * 1e6) as u128 + 86_400_000_000;
    (micros <= ahead, micros, pid)
}
/// The complete snapshots in `root` (a manifest, owned privately by this user), oldest
/// first by `age_key`, with that key.
pub fn complete_snapshots(root: &Path) -> Result<Vec<(AgeKey, String)>> {
    use std::os::unix::fs::MetadataExt;
    let pattern = regex::Regex::new(r"^snapshot-([0-9]+)-([0-9]+)$").unwrap();
    let owner = euid();
    let mut found = vec![];
    if !root.is_dir() {
        return Ok(found);
    }
    for entry in fs::read_dir(safe(root)?)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        let Some(parts) = pattern.captures(&name) else {
            continue;
        };
        let meta = fs::symlink_metadata(entry.path())?;
        if !meta.is_dir() || meta.uid() != owner || meta.mode() & 0o077 != 0 {
            continue;
        }
        if !entry.path().join("manifest.json").is_file() {
            continue;
        }
        let order = age_key(
            parts[1].parse::<u128>().unwrap_or(0),
            parts[2].parse::<u128>().unwrap_or(0),
        );
        found.push((order, name));
    }
    found.sort();
    Ok(found)
}
/// Delete the oldest complete snapshots in `root`, keeping the newest `keep` (0 keeps
/// all). Hidden `.partial` stages and anything else are left alone. `newest` (the one
/// just published, even if a clock jump made its name sort first) and `protected` (one
/// that still holds files later runs left out; those from before the drive was replaced,
/// origin.rs) are never deleted; `protected` ones are kept on top of `keep`. Returns the
/// removed names.
pub fn prune_snapshots(
    root: &Path,
    keep: u64,
    newest: Option<&str>,
    protected: &[String],
) -> Result<Vec<String>> {
    if keep == 0 || !root.is_dir() {
        return Ok(vec![]);
    }
    let found: Vec<(AgeKey, String)> = complete_snapshots(root)?
        .into_iter()
        .filter(|(_, name)| Some(name.as_str()) != newest && !protected.contains(name))
        .collect();
    let ahead: Vec<&str> = found
        .iter()
        .filter(|(order, _)| !order.0)
        .map(|(_, name)| name.as_str())
        .collect();
    if !ahead.is_empty() {
        println!("{}", filled(
            "These backups are dated in the future, because your server's clock was wrong when they were made: {names}. They count as the oldest. To check the clock: timedatectl",
            &[("names", &Technical(listed(&ahead, How::And)))],
        ));
    }
    let kept_aside = usize::from(newest.is_some_and(|n| root.join(n).is_dir()));
    let excess = (found.len() + kept_aside).saturating_sub(keep as usize);
    let mut removed = vec![];
    clear_leftovers(root, false)?;
    for (_, name) in found.into_iter().take(excess) {
        remove_snapshot(root, &name)?;
        removed.push(name);
    }
    Ok(removed)
}
/// Delete one published snapshot: renamed to `.<name>.deleting` first (never over
/// anything), then removed. A power cut part-way leaves only that hidden name, which
/// nothing counts or restores as a snapshot; removed in place, a half-deleted one would
/// still have its manifest and count as complete.
pub fn remove_snapshot(root: &Path, name: &str) -> Result<()> {
    let doomed = root.join(format!(".{name}.deleting"));
    rename_noreplace(&safe(&root.join(name))?, &safe(&doomed)?)?;
    File::open(root)?.sync_all()?;
    fs::remove_dir_all(&doomed)?;
    File::open(root)?.sync_all()?;
    Ok(())
}
/// Remove what cut-off runs left in a snapshot folder: `.snapshot-*.deleting` (a delete
/// that was cut off) and, with `partial`, `.snapshot-*.partial` (a snapshot never
/// finished; call it only with the job's lock held, when no snapshot is being built).
/// Only this user's private folders are touched. Returns the removed names.
pub fn clear_leftovers(root: &Path, partial: bool) -> Result<Vec<String>> {
    use std::os::unix::fs::MetadataExt;
    let pattern = regex::Regex::new(r"^\.snapshot-[0-9]+-[0-9]+\.(partial|deleting)$").unwrap();
    let owner = euid();
    let mut removed = vec![];
    if !root.is_dir() {
        return Ok(removed);
    }
    for entry in fs::read_dir(safe(root)?)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        let Some(kind) = pattern.captures(&name) else {
            continue;
        };
        let meta = fs::symlink_metadata(entry.path())?;
        if (&kind[1] == "partial" && !partial)
            || !meta.is_dir()
            || meta.uid() != owner
            || meta.mode() & 0o077 != 0
        {
            continue;
        }
        fs::remove_dir_all(safe(&entry.path())?)?;
        removed.push(name);
    }
    if !removed.is_empty() {
        File::open(root)?.sync_all()?;
        println!(
            "{}",
            filled(
                "Deleted what an unfinished earlier run had left behind: {names}.",
                &[("names", &Technical(listed(&removed, How::And)))]
            )
        );
    }
    Ok(removed)
}
/// The filesystem at `path` takes no writes: marked read-only (filesystem_read_only), or
/// shut down by Linux after errors. XFS does not turn read-only: it shuts down, keeps
/// "rw" in the mount table, still answers statvfs, and fails everything else with an
/// input/output error, even a look at its top folder (`look`, which reads nothing from
/// the drive: that folder is always held in memory). Without this, a shut-down XFS drive
/// fails every job with "Input/output error" while the dashboard shows it healthy.
pub(crate) fn turned_read_only(
    mountinfo: &str,
    path: &Path,
    look: &std::io::Result<fs::Metadata>,
) -> bool {
    shut_down(look) || filesystem_read_only(mountinfo, path)
}
/// Whether the filesystem mounted at `path` is itself read-only, from a mountinfo list:
/// the filesystem's own options (after the " - ", its type and its source), never the
/// mount's (the sixth field). This collector runs with ProtectSystem=strict, so in its
/// own view every drive is a read-only mount, and statvfs (ST_RDONLY) says so too:
/// reading those would raise a false "turned read-only" alert for every drive. What
/// Linux does after write errors is turn the filesystem read-only, which shows here. The
/// last line for the folder counts (a later mount covers an earlier one).
/// Newer Linux (6.12 and later) no longer marks an ext4 that met errors "ro": it stays
/// "rw" with "emergency_ro" among its options, and refuses every write.
const READ_ONLY_OPTIONS: [&str; 2] = ["ro", "emergency_ro"];
pub(crate) fn filesystem_read_only(mountinfo: &str, path: &Path) -> bool {
    let wanted = path.to_string_lossy();
    mountinfo
        .lines()
        .filter_map(|line| {
            let (mount, filesystem) = line.split_once(" - ")?;
            (mount.split(' ').nth(4)? == wanted).then_some(filesystem)
        })
        .next_back()
        .and_then(|filesystem| filesystem.split(' ').nth(2))
        .is_some_and(|options| options.split(',').any(|o| READ_ONLY_OPTIONS.contains(&o)))
}
/// The filesystem mounted at `path` was shut down by Linux after errors (`look`, a look
/// at its top folder, failed with an input/output error): see turned_read_only.
pub(crate) fn shut_down(look: &std::io::Result<fs::Metadata>) -> bool {
    look.as_ref()
        .is_err_and(|e| e.raw_os_error() == Some(libc::EIO))
}
// The kernel fills all 256 bytes of its struct statx; libc's must not be smaller.
const _: () = assert!(std::mem::size_of::<libc::statx>() == 256);
/// When the file or folder at `path` (a link's target) was made, its birth time, as seconds
/// since the epoch. None when nothing is there, or its filesystem keeps no birth time.
///
/// Linux is asked directly. `Metadata::created()` answers "not available" in the static musl
/// build servers get, whatever the filesystem keeps, and musl has a statx function of its own
/// only since 1.2.5, which the oldest Rust that builds this does not carry.
pub(crate) fn born(path: &Path) -> Option<f64> {
    let name = CString::new(path.as_os_str().as_bytes()).ok()?;
    let mut answer = std::mem::MaybeUninit::<libc::statx>::uninit();
    // SAFETY: a NUL-terminated path that outlives the call, and a buffer of the size the kernel
    // writes (asserted above), which it fills on success.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let refused = unsafe {
        libc::syscall(
            libc::SYS_statx,
            libc::AT_FDCWD,
            name.as_ptr(),
            libc::AT_STATX_SYNC_AS_STAT,
            libc::STATX_BTIME,
            answer.as_mut_ptr(),
        )
    } != 0;
    if refused {
        return None;
    }
    // SAFETY: statx returned 0, so it filled the buffer.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let answer = unsafe { answer.assume_init() };
    let made = answer.stx_btime.tv_sec as f64 + f64::from(answer.stx_btime.tv_nsec) / 1e9;
    // A time of 0 is a field nobody filled in, not a file made in 1970.
    (answer.stx_mask & libc::STATX_BTIME != 0 && made > 0.0).then_some(made)
}
/// (total, free) bytes of the filesystem holding `path`; free is what this program
/// may use.
pub fn room(path: &Path) -> Result<(u64, u64)> {
    let c = CString::new(path.as_os_str().as_bytes())
        .map_err(|_| Error::new("This path holds a character no path can have"))?;
    let mut stat = std::mem::MaybeUninit::<libc::statvfs>::uninit();
    // SAFETY: a NUL-terminated path and a buffer statvfs fills on success.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    if unsafe { libc::statvfs(c.as_ptr(), stat.as_mut_ptr()) } != 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    // SAFETY: statvfs returned 0, so it filled the buffer.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let stat = unsafe { stat.assume_init() };
    let unit = stat.f_frsize.max(1);
    Ok((
        stat.f_blocks.saturating_mul(unit),
        stat.f_bavail.saturating_mul(unit),
    ))
}
/// Room a backup leaves free on the drive it writes to (2 GB), for what is written there
/// after it: the other backups, the database copies and the checksum lists.
pub const RESERVE: u128 = 2 << 30;
/// Bytes free for this program on the filesystem holding `path`.
pub fn free_bytes(path: &Path) -> Result<u128> {
    Ok(room(path)?.1 as u128)
}
pub fn file(path: &Path) -> Result<File> {
    safe(path)?;
    if !fs::symlink_metadata(path)
        .map_err(|e| at(e, path))?
        .is_file()
    {
        return Err(Error::new("This is not a normal file"));
    }
    let f = open_read_no_links(path)?;
    if !f.metadata()?.is_file() {
        return Err(Error::new("This is not a normal file"));
    }
    Ok(f)
}
/// Open `path` to read, following no link anywhere in it. `safe` checks each folder of
/// the path first, but a folder someone can write to could be swapped for a link right
/// after that check: the kernel's openat2 with RESOLVE_NO_SYMLINKS
/// refuses a link in any part of the path as it opens. On a kernel without it (before
/// 5.6) or where it is blocked, the last part alone is opened without following a link.
fn open_read_no_links(path: &Path) -> Result<File> {
    use std::os::fd::FromRawFd;
    let flags = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC;
    let name = std::ffi::CString::new(path.as_os_str().as_encoded_bytes())
        .map_err(|_| Error::new("This path holds a character no path can have"))?;
    // SAFETY: open_how is plain data; zeroed is its documented starting value.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let mut how: libc::open_how = unsafe { std::mem::zeroed() };
    how.flags = flags as u64;
    how.resolve = libc::RESOLVE_NO_SYMLINKS;
    // SAFETY: a NUL-terminated path, a valid open_how and its size, as openat2 takes them.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let fd = unsafe {
        libc::syscall(
            libc::SYS_openat2,
            libc::AT_FDCWD,
            name.as_ptr(),
            &how as *const libc::open_how,
            std::mem::size_of::<libc::open_how>(),
        )
    };
    if fd >= 0 {
        // SAFETY: openat2 returned a new descriptor that nothing else owns.
        // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
        return Ok(unsafe { File::from_raw_fd(fd as i32) });
    }
    let err = std::io::Error::last_os_error();
    match err.raw_os_error() {
        Some(libc::ENOSYS) | Some(libc::EPERM) => Ok(OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC)
            .open(path)?),
        Some(libc::ELOOP) => Err(Error::new(&filled(
            "A part of {path} became a link to another place, and NekoServer doesn't follow links here",
            &[("path", &Technical(path.display()))],
        ))),
        _ => Err(at(err, path)),
    }
}
pub fn bytes(path: &Path, limit: usize) -> Result<Vec<u8>> {
    let f = file(path)?;
    if f.metadata()?.len() > limit as u64 {
        return Err(Error::new("This file is bigger than NekoServer expects"));
    }
    let mut b = Vec::new();
    f.take(limit as u64 + 1).read_to_end(&mut b)?;
    if b.len() > limit {
        return Err(Error::new("This file is bigger than NekoServer expects"));
    }
    Ok(b)
}
pub fn json(path: &Path, limit: usize) -> Value {
    bytes(path, limit)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        .filter(Value::is_object)
        .unwrap_or_else(|| serde_json::json!({}))
}
static SERIAL: AtomicU64 = AtomicU64::new(0);
pub fn atomic(path: &Path, data: &[u8], mode: u32) -> Result<()> {
    safe(path)?;
    on_drive(path)?;
    let parent = path
        .parent()
        .ok_or_else(|| Error::new("NekoServer couldn't tell which folder this file goes in"))?;
    fs::create_dir_all(parent)?;
    safe(parent)?;
    let temp = parent.join(format!(
        ".neko-{}-{}-{}",
        std::process::id(),
        (now() * 1e9) as u128,
        SERIAL.fetch_add(1, Ordering::Relaxed)
    ));
    let result = (|| {
        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(mode)
            .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
            .open(&temp)?;
        f.set_permissions(fs::Permissions::from_mode(mode))?;
        f.write_all(data)?;
        f.sync_all()?;
        safe(path)?;
        fs::rename(&temp, path)?;
        File::open(parent)?.sync_all()?;
        Ok(())
    })();
    let _ = fs::remove_file(temp);
    result
}
pub fn atomic_json(path: &Path, v: &Value) -> Result<()> {
    let mut b = serde_json::to_vec(v)?;
    b.push(b'\n');
    atomic(path, &b, 0o600)
}
/// The SHA-256 of a copy just written, read from the drive, not from Linux's memory: the
/// file written out and its cached pages dropped first. Read back without this, a drive
/// that does not keep what it is given (a fake-capacity or failing USB drive) would pass.
pub fn digest_landed(path: &Path) -> Result<String> {
    let f = file(path)?;
    f.sync_data()?;
    // SAFETY: a valid open descriptor; the call only advises the kernel.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let rc = unsafe { libc::posix_fadvise(f.as_raw_fd(), 0, 0, libc::POSIX_FADV_DONTNEED) };
    if rc != 0 {
        return Err(std::io::Error::from_raw_os_error(rc).into());
    }
    drop(f);
    digest(path)
}

pub fn digest(path: &Path) -> Result<String> {
    let mut f = file(path)?;
    let mut h = Sha256::new();
    let mut b = [0u8; 65536];
    loop {
        let n = f.read(&mut b)?;
        if n == 0 {
            break;
        }
        h.update(&b[..n])
    }
    Ok(format!("{:x}", h.finalize()))
}
pub fn sha(b: &[u8]) -> String {
    format!("{:x}", Sha256::digest(b))
}
/// Move `from` to `to` in one step, never replacing anything already at `to`.
pub fn rename_noreplace(from: &Path, to: &Path) -> Result<()> {
    let a = CString::new(from.as_os_str().as_bytes())
        .map_err(|_| Error::new("This path holds a character no path can have"))?;
    let b = CString::new(to.as_os_str().as_bytes())
        .map_err(|_| Error::new("This path holds a character no path can have"))?;
    // SAFETY: both paths are NUL-terminated C strings that outlive the call.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let moved = unsafe {
        libc::syscall(
            libc::SYS_renameat2,
            libc::AT_FDCWD,
            a.as_ptr(),
            libc::AT_FDCWD,
            b.as_ptr(),
            libc::RENAME_NOREPLACE,
        )
    };
    if moved != 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok(())
}
pub fn publish(temp: &Path, target: &Path) -> Result<()> {
    safe(temp)?;
    safe(target)?;
    on_drive(target)?;
    match fs::hard_link(temp, target) {
        Ok(()) => fs::remove_file(temp)?,
        Err(e)
            if matches!(
                e.raw_os_error(),
                Some(libc::EPERM) | Some(libc::EOPNOTSUPP) | Some(libc::ENOSYS)
            ) =>
        {
            rename_noreplace(temp, target)?;
        }
        Err(e) => return Err(e.into()),
    }
    File::open(
        target
            .parent()
            .ok_or_else(|| Error::new("NekoServer couldn't tell which folder this file goes in"))?,
    )?
    .sync_all()?;
    Ok(())
}
/// Send one HTTPS request described by a private curl config (the address and any
/// secret stay out of the process list), then remove the config. Ok only for a 2xx
/// answer; `failure` is the error otherwise.
pub fn deliver(runtime: &Path, name: &str, config: &str, failure: &str) -> Result<()> {
    let path = runtime.join(name);
    atomic(&path, config.as_bytes(), 0o600)?;
    let result = command(
        &[
            "curl",
            "--disable",
            "--config",
            &path.to_string_lossy(),
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--noproxy",
            "*",
            "--globoff",
            "--silent",
            "--output",
            "/dev/null",
            "--write-out",
            "%{http_code}",
            "--connect-timeout",
            "10",
            "--max-time",
            "20",
        ],
        25,
    );
    let _ = fs::remove_file(path);
    let (code, status) = result?;
    if code != 0 {
        // curl got no answer at all: no connection, a name that does not resolve, a
        // certificate refused (a wrong clock). Told apart from a refusal, so the advice
        // fits (an internet down for a day is no reason to set the alerts up again).
        return Err(Error::of(
            ErrorKind::Unreached,
            &format!("{failure}: {UNREACHED}"),
        ));
    }
    if !status
        .trim()
        .parse::<u16>()
        .is_ok_and(|v| (200..300).contains(&v))
    {
        return Err(Error::new(failure));
    }
    Ok(())
}
/// The end of `deliver`'s error when the server couldn't be reached at all.
pub const UNREACHED: &str = "the server couldn't be reached";
/// Whether a `deliver` error is one where the server was not reached (`UNREACHED`).
pub fn unreached(error: &Error) -> bool {
    error.is(ErrorKind::Unreached)
}
pub fn lock(path: &Path) -> Result<File> {
    safe(path)?;
    on_drive(path)?;
    if let Some(p) = path.parent() {
        fs::create_dir_all(p)?;
    }
    let f = OpenOptions::new()
        .create(true)
        .append(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
        .open(path)?;
    if !f.metadata()?.is_file() {
        // Not another job, and never waited for: something else is where the lock goes.
        return Err(Error::new(&filled(
            "{file} is not a normal file, so NekoServer can't use it to keep two tasks apart. Something else was put in its place",
            &[("file", &Technical(path.display()))],
        )));
    }
    if f.try_lock().is_err() {
        return Err(Error::of(ErrorKind::LockBusy, &filled(
            "{busy}: {who}. Only one of these tasks can run at a time, so this one did not start. It runs at its next time, or you can start it again when the other is done",
            &[("busy", &LOCK_BUSY), ("who", &holder(path))],
        )));
    }
    Ok(f)
}
/// How `lock` begins what it says when another job holds the lock. Any other failure
/// (the drive turned read-only, say) is not another job, and waiting hours for it would
/// help nothing.
const LOCK_BUSY: &str = "Another task is running";
fn busy(e: &Error) -> bool {
    e.is(ErrorKind::LockBusy)
}
/// Who holds the lock at `path`, in words: the kernel names the process (/proc/locks)
/// and its command line says which job it is. "another NekoServer job" when that cannot
/// be told (a lock taken through an inherited descriptor, as setup's own is).
fn holder(path: &Path) -> String {
    use std::os::unix::fs::MetadataExt;
    let Ok(lock) = fs::metadata(path) else {
        return ANOTHER_JOB.to_string();
    };
    let locks = fs::read_to_string("/proc/locks").unwrap_or_default();
    lock_holders(&locks, lock.ino())
        .into_iter()
        .filter(|pid| holds_lock_on(*pid, lock.dev(), lock.ino()))
        .find_map(|pid| {
            let line = fs::read(format!("/proc/{pid}/cmdline")).ok()?;
            let words: Vec<String> = line
                .split(|b| *b == 0)
                .map(|w| String::from_utf8_lossy(w).into_owned())
                .collect();
            job_in_words(&words.iter().map(String::as_str).collect::<Vec<_>>())
        })
        .unwrap_or_else(|| ANOTHER_JOB.to_string())
}
const ANOTHER_JOB: &str = "another NekoServer task";
/// A NekoServer job named in words from its command line (`nekoserver-runtime
/// music-backup --config ...`, or one of setup's Python programs); None for any other
/// program.
fn job_in_words(command: &[&str]) -> Option<String> {
    let name = |word: &str| word.rsplit('/').next().unwrap_or("").to_string();
    if let Some(at) = command.iter().position(|w| name(w) == "nekoserver-runtime") {
        let job = command.get(at + 1).copied().unwrap_or("");
        return Some(match job {
            "maintenance" | "maintenance-resume" => "the monthly check".to_string(),
            "update-apps" => "an app update".to_string(),
            "update-check" => "the daily check for app updates".to_string(),
            "preservation" => "the photo copy to the media drive".to_string(),
            "weekly" => "the weekly USB copy".to_string(),
            "music-backup" => "the music backup".to_string(),
            "app-snapshot" | "app-resume" => "the app backup".to_string(),
            "host-snapshot" | "host-resume" => "the server settings backup".to_string(),
            "drive-return" => "starting the apps after a drive came back".to_string(),
            "" => ANOTHER_JOB.to_string(),
            other => filled(
                "{task} ({command})",
                &[("task", &ANOTHER_JOB), ("command", &Technical(&other))],
            ),
        });
    }
    // Setup and the tools it starts: python3 /path/recover.py ...
    command
        .iter()
        .map(|word| name(word))
        .find(|word| word.ends_with(".py"))
        .map(|script| format!("NekoServer's {script} (setup, an upgrade or the recovery menu)"))
}
/// What a job says once when it starts to wait for the lock at `path`.
fn waiting_line(who: &str, max: Duration) -> String {
    filled(
        "Waiting for {who} to finish. Only one of these tasks runs at a time. This one starts automatically as soon as the other is done. It waits up to {wait}",
        &[("who", &who), ("wait", &counted(max.as_secs().div_ceil(60), &MINUTES, &[]))],
    )
}
/// Whether `e` says that a job waited its whole time for another job's lock.
pub fn waited_out(e: &Error) -> bool {
    e.is(ErrorKind::WaitedOut)
}
/// What a job fails with when the other job was still at work after `max`.
fn still_held(path: &Path, max: Duration) -> Error {
    Error::of(ErrorKind::WaitedOut, &filled(
        "This task waited {wait} for another task to finish, so it didn't start: {who} was still running. The other task holds {lock}. This task runs at its next scheduled time. If the other task never ends, restart your server",
        &[
            ("wait", &counted(max.as_secs() / 60, &MINUTES, &[])),
            ("who", &holder(path)),
            ("lock", &Technical(path.display())),
        ],
    ))
}
/// Shared recovery lock for scheduled jobs: wait for a job that is already running
/// (polling every 5 s, up to `max`) instead of failing. Scheduled backups and the
/// monthly update overlap at night; failing would skip that night's or month's run.
pub fn lock_wait(path: &Path, max: Duration) -> Result<File> {
    let start = Instant::now();
    let mut announced = false;
    loop {
        match lock(path) {
            Ok(f) => return Ok(f),
            Err(e) if !busy(&e) => return Err(e),
            Err(_) => {
                if start.elapsed() >= max {
                    return Err(still_held(path, max));
                }
                if !announced {
                    println!("{}", waiting_line(&holder(path), max));
                    announced = true;
                }
                thread::sleep(Duration::from_secs(5).min(max));
            }
        }
    }
}
/// Setup (`sudo bash install.sh`) holds this lock for as long as it runs: install.sh
/// opens it and every setup program inherits it.
pub static SETUP_LOCK: std::sync::LazyLock<&str> = std::sync::LazyLock::new(|| {
    SHARED["setup_lock"]
        .as_str()
        .expect("shared.json names the setup lock")
});
/// Held by every job that changes the server while it runs (Python takes it:
/// neko_common.OPERATION_BUSY names them).
pub static OPERATION_LOCK: std::sync::LazyLock<&str> = std::sync::LazyLock::new(|| {
    SHARED["operation_lock"]
        .as_str()
        .expect("shared.json names the operation lock")
});
/// How a job begins its message when it gave way to setup. Not a failure: the job ends
/// without an error (main.rs), so no alert is sent, and it runs at its next time.
pub const POSTPONED: &str = "Postponed: setup is running";
/// The same for a nightly job that gave way to a job that holds the operation lock: no
/// failure, it runs at its next time.
pub const POSTPONED_FOR_WORK: &str =
    "Postponed: an app being added or removed, a change on the Drives or Media folders page, a restore, an upgrade or a drive move is at work";
pub fn postponed(e: &Error) -> bool {
    e.is(ErrorKind::Postponed)
}
/// `lock_wait` for the backups' shared lock (installer/recovery.lock), which setup holds
/// too while it changes apps, also while it waits at a question for you. When setup is
/// the one holding it after `while_setup` (at most `max`), the job is postponed
/// (POSTPONED), not failed: a setup left open at a question must not page you.
pub fn shared_lock_wait(path: &Path, max: Duration, while_setup: Duration) -> Result<File> {
    shared_lock_wait_with(path, Path::new(*SETUP_LOCK), max, while_setup)
}
/// `shared_lock_wait` for the nightly jobs (the backups, the photo copy, the USB copy and
/// the monthly check): they also give way to a change on the Drives or Media folders
/// page, an upgrade or a drive move, which hold the operation lock (a backup running
/// during an erase from the Drives page would make the erase's steps fail). They wait as
/// they do for setup, then are postponed (rc 0, never "failed") to their next time. A job
/// started by the one holding it (none is today) is not held up by it.
pub fn nightly_lock_wait(path: &Path, max: Duration, while_setup: Duration) -> Result<File> {
    lock_wait_giving_way(
        path,
        Path::new(*SETUP_LOCK),
        &|| operation_elsewhere(Path::new(*OPERATION_LOCK)),
        max,
        while_setup,
    )
}
fn shared_lock_wait_with(
    path: &Path,
    setup_lock: &Path,
    max: Duration,
    while_setup: Duration,
) -> Result<File> {
    lock_wait_giving_way(path, setup_lock, &|| false, max, while_setup)
}
/// Who keeps a job from the backups' lock.
#[derive(PartialEq)]
enum Holder {
    Setup,
    Work,
    Other,
}
/// `work_elsewhere`: whether a Drives job, an upgrade or a drive move is at work (always
/// false for the waits that do not give way to them).
fn lock_wait_giving_way(
    path: &Path,
    setup_lock: &Path,
    work_elsewhere: &dyn Fn() -> bool,
    max: Duration,
    while_setup: Duration,
) -> Result<File> {
    let start = Instant::now();
    let mut announced = false;
    loop {
        let holder = match lock(path) {
            // Taken, and let go again at once while a Drives job (or an upgrade, a drive
            // move) is at work: this job waits for it as for setup.
            Ok(f) if work_elsewhere() => {
                drop(f);
                Holder::Work
            }
            Ok(f) => return Ok(f),
            Err(e) if !busy(&e) => return Err(e),
            Err(_) if held_by(path, setup_lock) => Holder::Setup,
            // Held by the work itself (a copy on the Media folders page holds both locks).
            Err(_) if work_elsewhere() => Holder::Work,
            Err(_) => Holder::Other,
        };
        let limit = if holder == Holder::Other {
            max
        } else {
            while_setup.min(max)
        };
        if start.elapsed() >= limit {
            return Err(match holder {
                Holder::Setup => Error::of(ErrorKind::Postponed, &filled(
                    "{postponed}, perhaps waiting for an answer. This task did not fail: it runs at its next time",
                    &[("postponed", &POSTPONED)],
                )),
                Holder::Work => Error::of(ErrorKind::Postponed, &filled(
                    "{postponed}. The Add apps, Drives, Media folders, Restore or Updates page shows it. This task did not fail: it runs at its next time",
                    &[("postponed", &POSTPONED_FOR_WORK)],
                )),
                Holder::Other => still_held(path, max),
            });
        }
        if !announced {
            let who = match holder {
                Holder::Setup => "setup (sudo bash install.sh)".to_string(),
                Holder::Work => {
                    "an app being added or removed, a change on the Drives or Media folders page, a restore, an upgrade or a drive move"
                        .to_string()
                }
                Holder::Other => self::holder(path),
            };
            println!("{}", waiting_line(&who, limit));
            announced = true;
        }
        thread::sleep(Duration::from_secs(5).min(limit));
    }
}
/// Whether a process other than this one and those that started it holds the lock at
/// `op` (the operation lock, apt's lock on its lists): read-only, as held_by, from the
/// kernel's list of locks, confirmed through the holder's own open file and its lock on it.
pub(crate) fn operation_elsewhere(op: &Path) -> bool {
    use std::os::unix::fs::MetadataExt;
    let Ok(meta) = fs::metadata(op) else {
        return false;
    };
    let locks = fs::read_to_string("/proc/locks").unwrap_or_default();
    held_elsewhere(&locks, meta.ino(), &lineage(std::process::id()), &|pid| {
        holds_lock_on(pid, meta.dev(), meta.ino())
    })
}
/// Whether the kernel's list of locks (`locks`) names a holder of the file `ino` that is
/// not in `mine` and that `holds` confirms (its own open file and its lock on it).
fn held_elsewhere(locks: &str, ino: u64, mine: &[u32], holds: &dyn Fn(u32) -> bool) -> bool {
    lock_holders(locks, ino)
        .into_iter()
        .any(|pid| !mine.contains(&pid) && holds(pid))
}
/// This process and the ones that started it, up to PID 1.
fn lineage(mut pid: u32) -> Vec<u32> {
    let mut seen = vec![pid];
    while pid > 1 && seen.len() < 64 {
        let Some(parent) = parent_of(pid) else { break };
        seen.push(parent);
        pid = parent;
    }
    seen
}
fn parent_of(pid: u32) -> Option<u32> {
    let stat = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    // The command's name, in brackets, may hold spaces: the fields after the last ")".
    stat[stat.rfind(')')? + 1..]
        .split_whitespace()
        .nth(1)?
        .parse()
        .ok()
}
/// Whether setup holds the lock at `path`: a process holding it (the kernel's list of
/// locks) also has setup's own lock (`setup`) open. Read-only: nothing is locked to find
/// out, so a setup starting meanwhile is never kept from taking its own lock.
///
/// /proc/locks names a file by its filesystem's device number and its inode, but on
/// Btrfs that device is not the one stat() gives (each subvolume shows a device of its
/// own), so they would never match and setup would never be recognised there. So the
/// device is not compared: a holder found by inode counts only when one of its open files
/// is this lock file (compared through stat on both sides) and the kernel lists a lock on
/// that very open file (its fdinfo "lock:" line).
fn held_by(path: &Path, setup: &Path) -> bool {
    use std::os::unix::fs::MetadataExt;
    let (Ok(lock), Ok(setup)) = (fs::metadata(path), fs::metadata(setup)) else {
        return false;
    };
    let locks = fs::read_to_string("/proc/locks").unwrap_or_default();
    lock_holders(&locks, lock.ino()).into_iter().any(|pid| {
        holds_lock_on(pid, lock.dev(), lock.ino()) && has_open(pid, setup.dev(), setup.ino())
    })
}
/// Whether setup (`sudo bash install.sh`) is running: some process holds its lock.
pub fn setup_running() -> bool {
    // Unit tests never read this PC's own setup lock (as apps::journals): a setup or an
    // install test holding it on the same PC would answer before the check a test is
    // about. setup_held is tested with a lock of its own.
    if cfg!(test) {
        return false;
    }
    setup_held(Path::new(*SETUP_LOCK), fs::read_link("/proc/1/exe").is_ok())
}
/// install.sh takes its lock with the flock command on a descriptor bash keeps
/// (`flock -n 9`): the lock's owner is that command, gone at once, so the kernel leaves
/// the lock out of /proc/locks (a lock whose owner is no process is hidden there), and
/// /proc/locks cannot tell. The descriptor can: bash and every setup program inherit it,
/// and its fdinfo carries the lock for as long as it is held. So every process's open
/// files are looked at for one on the lock file that holds a lock: read-only, like
/// held_by, so a setup starting this moment is never kept from its lock.
/// `may_look`: whether this process may look at root's open files. The control service
/// may not (its group is its own and it has no CAP_SYS_PTRACE), so it tries the lock
/// instead, without waiting, and lets it go at once.
fn setup_held(setup: &Path, may_look: bool) -> bool {
    use std::os::unix::fs::MetadataExt;
    if !may_look {
        return crate::assist::held(setup);
    }
    let Ok(meta) = fs::metadata(setup) else {
        return false;
    };
    fs::read_dir("/proc")
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|entry| entry.file_name().to_str()?.parse::<u32>().ok())
        .any(|pid| holds_lock_on(pid, meta.dev(), meta.ino()))
}
/// The processes holding a lock on a file with inode `ino`, from /proc/locks lines like
/// "1: FLOCK  ADVISORY  WRITE 1234 08:02:5678 0 EOF" (a waiting one has "->"). Any
/// device: see held_by.
fn lock_holders(locks: &str, ino: u64) -> Vec<u32> {
    let ino = ino.to_string();
    locks
        .lines()
        .filter(|l| !l.contains("->"))
        .filter_map(|l| {
            let fields: Vec<&str> = l.split_whitespace().collect();
            let file_ino = fields.get(5)?.rsplit(':').next()?;
            (fields.len() > 5 && file_ino == ino).then(|| fields[4].parse().ok())?
        })
        .collect()
}
/// The descriptors (their numbers) through which process `pid` has the file (`dev`,
/// `ino`) open.
fn open_as(pid: u32, dev: u64, ino: u64) -> Vec<String> {
    use std::os::unix::fs::MetadataExt;
    fs::read_dir(format!("/proc/{pid}/fd"))
        .into_iter()
        .flatten()
        .flatten()
        .filter(|fd| fs::metadata(fd.path()).is_ok_and(|m| m.dev() == dev && m.ino() == ino))
        .map(|fd| fd.file_name().to_string_lossy().into_owned())
        .collect()
}
/// Whether process `pid` has the file (`dev`, `ino`) open.
fn has_open(pid: u32, dev: u64, ino: u64) -> bool {
    !open_as(pid, dev, ino).is_empty()
}
/// Whether process `pid` holds a lock through one of its open descriptors of the file
/// (`dev`, `ino`): the kernel lists it in that descriptor's fdinfo.
fn holds_lock_on(pid: u32, dev: u64, ino: u64) -> bool {
    open_as(pid, dev, ino).iter().any(|fd| {
        fs::read_to_string(format!("/proc/{pid}/fdinfo/{fd}"))
            .is_ok_and(|info| info.lines().any(|l| l.starts_with("lock:")))
    })
}
/// What the current job is doing, for its report if it fails ("copying photos").
static STAGE: Mutex<String> = Mutex::new(String::new());
pub fn stage(what: &str) {
    if let Ok(mut s) = STAGE.lock() {
        *s = what.to_string();
    }
}
pub fn current_stage() -> String {
    STAGE.lock().map(|s| s.clone()).unwrap_or_default()
}
/// A short, safe reason for reports and the dashboard: one line, printable, at most
/// 300 characters, with anything that looks like a password or key removed. A closing
/// full stop is left off (an ellipsis is kept), as in every reason the runtime writes, so
/// a message that adds a sentence after it ("{reason}. No success recorded.") shows one.
pub fn sanitize(text: &str) -> String {
    let secret =
        regex::Regex::new(r"(?i)\b([a-z_]*(pass(word)?|secret|token|key)[a-z_]*)\s*[=:]\s*\S+")
            .unwrap();
    let line = text
        .lines()
        .map(str::trim)
        .rfind(|l| !l.is_empty())
        .unwrap_or("")
        .chars()
        .filter(|c| !c.is_control())
        .collect::<String>();
    let short = shortened(&secret.replace_all(&line, "$1=<removed>"), 300);
    match short.strip_suffix('.') {
        Some(rest) if !rest.ends_with('.') => rest.to_string(),
        _ => short,
    }
}
/// A file's name for a message: a line break or other control character in it written
/// as "\\n" and the like. sanitize keeps a reason's last line, so a raw line break in a
/// name would cut the message there and leave it naming another file.
pub fn printable(text: &str) -> String {
    text.chars()
        .flat_map(|c| {
            let escaped: Vec<char> = if c.is_control() {
                c.escape_default().collect()
            } else {
                vec![c]
            };
            escaped
        })
        .collect()
}
/// `text` in at most `max` characters: when longer, cut after its last whole sentence
/// that fits (if that keeps most of it; it then ends with that sentence, no "…" after
/// its full stop), else after its last whole word with "…", never in the middle of a
/// word. A quote the cut leaves open is closed.
pub(crate) fn shortened(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        return text.to_string();
    }
    // Room for the "…" and a closing quote.
    let room: String = text.chars().take(max - 2).collect();
    let sentence = room.rfind(". ").map(|at| at + 1);
    let mut kept = match (sentence, room.rfind(' ')) {
        (Some(at), _) if at * 3 >= room.len() * 2 => room[..at].to_string(),
        (_, Some(at)) if at > 0 => format!(
            "{}…",
            room[..at].trim_end_matches([' ', ',', ';', ':', '.'])
        ),
        _ => format!("{room}…"),
    };
    if kept.matches('"').count() % 2 == 1 {
        kept.push('"');
    }
    kept
}
thread_local! {
    /// The last 8 KB of the error output (stderr) of the last command this thread ran;
    /// kept so a failure can say why instead of only that it failed. One for each thread,
    /// so a command another thread runs in between cannot replace it and give a failure
    /// that command's reason instead of its own.
    static LAST_STDERR: std::cell::RefCell<String> = const { std::cell::RefCell::new(String::new()) };
}
/// That error output's reason, sanitized.
pub fn last_stderr() -> String {
    sanitize(&last_errors())
}
/// That error output as written, every line, for a check that must see all of them.
pub fn last_errors() -> String {
    LAST_STDERR.with(|last| last.borrow().clone())
}
/// Turn a failed command into an error that names the program and its reason.
pub fn failed(args: &[&str], code: i32, what: &str) -> Error {
    let program = Path::new(args.first().copied().unwrap_or("command"))
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let detail = last_stderr();
    let failure = Error::by_program(
        &format!(
            "{what}: {program} exited with {code}{}",
            if detail.is_empty() {
                String::new()
            } else {
                format!(" ({detail})")
            }
        ),
        &detail,
    );
    Error {
        exit_code: Some(code),
        ..failure
    }
}
/// Said of a program `command` stopped at its time limit (`took_too_long` looks for it).
const TIME_LIMIT_FOR_IT: &str = "NekoServer's time limit for it";
/// Whether `e` is a program `command` stopped at its time limit.
pub fn took_too_long(e: &Error) -> bool {
    e.is(ErrorKind::TimedOut)
}
fn too_much_output(args: &[&str]) -> String {
    filled(
        "{command} printed more than NekoServer reads (2 MB), so it was stopped",
        &[("command", &Technical(command_name(args)))],
    )
}
/// A program as people know it: its name and what it was asked to do (the plain words
/// before its first file or option value, at most two), "docker image save", not its
/// options and paths.
pub fn command_name(args: &[&str]) -> String {
    let program = Path::new(args.first().copied().unwrap_or(""))
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let words = args
        .iter()
        .skip(1)
        .filter(|a| !a.is_empty() && a.bytes().all(|b| b.is_ascii_lowercase()))
        .take(2);
    std::iter::once(program.as_str())
        .chain(words.copied())
        .collect::<Vec<_>>()
        .join(" ")
}
/// `seconds` in words: "1 second", "30 minutes", "2 hours and 16 minutes".
pub fn duration_words(seconds: u64) -> String {
    let (hours, minutes) = (seconds / 3600, seconds % 3600 / 60);
    match (seconds, hours, minutes) {
        (0..120, _, _) => counted(seconds, &SECONDS, &[]),
        (_, 0..2, _) => counted(seconds / 60, &MINUTES, &[]),
        (_, _, 0) => counted(hours, &HOURS, &[]),
        _ => filled(
            "{hours} and {minutes}",
            &[
                ("hours", &counted(hours, &HOURS, &[])),
                ("minutes", &counted(minutes, &MINUTES, &[])),
            ],
        ),
    }
}
/// The package managers: never killed (see `command`), as setup's host.run_command.
const PACKAGE_TOOLS: [&str; 5] = ["pacman", "apt-get", "dpkg", "dnf", "zypper"];
/// How long a package manager asked to stop as Ctrl+C asks gets before SIGTERM.
pub const STOP_GRACE: u64 = 300;
/// Runs a program and returns its exit code and output, killing it when it runs out of
/// `timeout` seconds or prints more than 2 MB. A package manager is never killed:
/// killed, it can leave half-installed packages behind. Its output past 2 MB is
/// dropped, and when it runs out of time it is asked to stop (see `stop_patiently`).
pub fn command(args: &[&str], timeout: u64) -> Result<(i32, String)> {
    let program = Path::new(args[0])
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let patient = PACKAGE_TOOLS.contains(&program.as_str());
    let mut cmd = Command::new(args[0]);
    cmd.args(&args[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .env("LC_ALL", "C")
        .env("TZ", "UTC");
    // SAFETY: the closure runs in the child between fork and exec and only calls setsid and reads
    // errno, both async-signal-safe; it takes no lock and allocates nothing.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe {
        cmd.pre_exec(|| {
            if libc::setsid() < 0 {
                return Err(std::io::Error::last_os_error());
            }
            Ok(())
        });
    }
    let mut child = cmd.spawn().map_err(|e| not_started(e, args[0]))?;
    let pid = child.id() as i32;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't read what a command printed"))?;
    // Drain stderr too (a full pipe would block the command); keep only its last 8 KB.
    let errors = child
        .stderr
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't read what a command printed"))?;
    let errors = thread::spawn(move || {
        let mut tail: Vec<u8> = Vec::new();
        let mut chunk = [0u8; 4096];
        let mut errors = errors;
        while let Ok(n) = errors.read(&mut chunk) {
            if n == 0 {
                break;
            }
            tail.extend_from_slice(&chunk[..n]);
            if tail.len() > 8192 {
                tail.drain(..tail.len() - 8192);
            }
        }
        tail
    });
    let overflow = Arc::new(AtomicBool::new(false));
    let flag = overflow.clone();
    let read = thread::spawn(move || {
        let mut stdout = stdout;
        let mut b = Vec::new();
        let result = (&mut stdout).take(2_000_001).read_to_end(&mut b);
        if b.len() > 2_000_000 {
            flag.store(true, Ordering::Relaxed);
            if patient {
                let _ = std::io::copy(&mut stdout, &mut std::io::sink());
            }
        }
        result.map(|_| b)
    });
    let start = Instant::now();
    let status = loop {
        let late = start.elapsed() >= Duration::from_secs(timeout);
        if patient && late {
            stop_patiently(&mut child, pid);
            return Err(Error::of(ErrorKind::TimedOut, &filled(
                "{program} was still running after {time}, NekoServer's time limit for it. It was asked to stop after the step it was on",
                &[
                    ("program", &Technical(&program)),
                    ("time", &duration_words(timeout)),
                ],
            )));
        }
        if !patient && (overflow.load(Ordering::Relaxed) || late) {
            // SAFETY: kill takes no pointers. -pid is the process group this child made with
            // setsid; a child's pid is above 1, so it is never 0 or -1 (which would reach other
            // processes).
            // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
            unsafe {
                libc::kill(-pid, libc::SIGKILL);
            }
            // A program stuck on a hung drive cannot die until the drive answers: a
            // thread of its own reaps it, so the caller (the dashboard's collector, say)
            // never waits on it.
            thread::spawn(move || {
                let _ = child.wait();
            });
            // Which of the two, and which program: the reason reaches the dashboard.
            return Err(match late {
                true => Error::of(
                    ErrorKind::TimedOut,
                    &filled(
                        "{command} took longer than {time}, {limit}, so it was stopped",
                        &[
                            ("command", &Technical(command_name(args))),
                            ("time", &duration_words(timeout)),
                            ("limit", &TIME_LIMIT_FOR_IT),
                        ],
                    ),
                ),
                false => Error::new(&too_much_output(args)),
            });
        }
        if let Some(s) = child.try_wait()? {
            break s;
        }
        thread::sleep(Duration::from_millis(10));
    };
    // SAFETY: kill takes no pointers. -pid is the process group this child made with setsid; a
    // child's pid is above 1, so it is never 0 or -1 (which would reach other processes).
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe {
        libc::kill(-pid, libc::SIGKILL);
    }
    // A helper it started that is stuck on a hung drive keeps the output open: waited
    // for briefly, never for good.
    let output = joined(read, Duration::from_secs(5)).ok_or_else(|| {
        Error::new("A command ended, but NekoServer couldn't read everything it printed")
    })??;
    let tail = joined(errors, Duration::from_secs(5)).unwrap_or_default();
    LAST_STDERR.with(|last| *last.borrow_mut() = String::from_utf8_lossy(&tail).into_owned());
    if output.len() > 2_000_000 && !patient {
        return Err(Error::new(&too_much_output(args)));
    }
    Ok((
        status.code().unwrap_or(-1),
        String::from_utf8_lossy(&output).into_owned(),
    ))
}
/// Asks a package manager to stop as Ctrl+C does (pacman, dnf and zypper then finish or
/// undo the step they are on), sends SIGTERM after STOP_GRACE seconds, and waits for it
/// however long it takes. Only the package manager itself is asked: a dpkg it started
/// goes on to the end, as it must, and apt is never sent SIGTERM while that dpkg is at
/// work (apt stops once it ends; without apt waiting for it, systemd would kill it
/// part-way when the job ends).
fn stop_patiently(child: &mut std::process::Child, pid: i32) {
    // SAFETY: kill takes no pointers, and `pid` is this child, not yet waited for, so the number
    // still names it.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe {
        libc::kill(pid, libc::SIGINT);
    }
    let asked = Instant::now();
    let mut terminated = false;
    while matches!(child.try_wait(), Ok(None)) {
        if !terminated && asked.elapsed() >= Duration::from_secs(STOP_GRACE) && !runs(pid, "dpkg") {
            // SAFETY: kill takes no pointers, and `pid` is this child, not yet waited for, so the
            // number still names it.
            // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
            unsafe {
                libc::kill(pid, libc::SIGTERM);
            }
            terminated = true;
        }
        thread::sleep(Duration::from_millis(100));
    }
}
/// Whether the process `pid` has a `program` at work (apt's install step: dpkg).
fn runs(pid: i32, program: &str) -> bool {
    fs::read_to_string(format!("/proc/{pid}/task/{pid}/children"))
        .unwrap_or_default()
        .split_whitespace()
        .any(|child| {
            fs::read_to_string(format!("/proc/{child}/comm"))
                .is_ok_and(|name| name.trim() == program)
        })
}
/// A thread's result if it ends within `max`; None (it is left to finish alone) if not.
pub fn joined<T>(handle: thread::JoinHandle<T>, max: Duration) -> Option<T> {
    let start = Instant::now();
    while !handle.is_finished() {
        if start.elapsed() >= max {
            return None;
        }
        thread::sleep(Duration::from_millis(10));
    }
    handle.join().ok()
}
pub fn probe(args: &[&str], timeout: u64) -> (i32, String) {
    command(args, timeout).unwrap_or((-1, String::new()))
}
/// How long Docker gets to say how its containers are, in seconds: a slow or busy PC can
/// need far more than the second or two it usually takes (status_checks.py DOCKER_ANSWERS).
pub const DOCKER_ANSWERS: u64 = 60;
/// Many questions to one program (systemd, Docker), each given `seconds`. Once one gets no
/// answer in time, the others are not asked for a minute: a program that does not answer
/// holds its caller up once, not once per question.
pub struct Patience {
    seconds: u64,
    /// When a question last got no answer, in whole seconds since 1970 (0: never).
    silent_at: std::sync::atomic::AtomicU64,
}
impl Patience {
    const REST: u64 = 60;
    pub const fn new(seconds: u64) -> Patience {
        Patience {
            seconds,
            silent_at: std::sync::atomic::AtomicU64::new(0),
        }
    }
    /// As `probe`: the exit code and the output, or (-1, "") without an answer.
    pub fn probe(&self, args: &[&str]) -> (i32, String) {
        self.asked(now() as u64, |seconds| command(args, seconds))
    }
    fn asked(&self, at: u64, ask: impl FnOnce(u64) -> Result<(i32, String)>) -> (i32, String) {
        use std::sync::atomic::Ordering::Relaxed;
        let nothing = (-1, String::new());
        if at.saturating_sub(self.silent_at.load(Relaxed)) < Patience::REST {
            return nothing;
        }
        ask(self.seconds).unwrap_or_else(|_| {
            self.silent_at.store(at, Relaxed);
            nothing
        })
    }
}
#[cfg(test)]
mod patience_tests {
    use super::*;

    /// One question without an answer is enough for a minute: the ones after it cost nothing.
    #[test]
    fn a_program_that_does_not_answer_holds_its_caller_up_once() {
        let patience = Patience::new(20);
        let asked = std::cell::Cell::new(0);
        let silent = |seconds: u64| {
            assert_eq!(seconds, 20);
            asked.set(asked.get() + 1);
            Err(Error::new("timed out"))
        };
        let nothing = (-1, String::new());
        for at in [1000, 1001, 1059] {
            assert_eq!(patience.asked(at, silent), nothing);
        }
        assert_eq!(asked.get(), 1);
        // A minute later it is asked again, and an answer (an error too) is one.
        let said = |_| Ok((3, "inactive".to_string()));
        assert_eq!(patience.asked(1060, said).0, 3);
        assert_eq!(patience.asked(1061, said).0, 3);
    }
}
/// findmnt's columns for the mount in effect at `path` (with mounts stacked on one
/// folder it lists them oldest first; the last is the one in use), by `--mountpoint`
/// or `--target`. `Ok(None)` when nothing is mounted there.
pub fn findmnt(columns: &str, by: &str, path: &Path, timeout: u64) -> Result<Option<String>> {
    let (code, out) = command(
        &["findmnt", "-n", "-o", columns, by, &path.to_string_lossy()],
        timeout,
    )?;
    Ok(mount_in_effect(code, &out))
}
/// The last non-empty line of findmnt's output: the mount in effect when several are
/// stacked on one folder; nothing when findmnt failed (nothing mounted there).
pub fn mount_in_effect(code: i32, out: &str) -> Option<String> {
    if code != 0 {
        return None;
    }
    out.lines()
        .map(str::trim)
        .rfind(|l| !l.is_empty())
        .map(str::to_string)
}
/// A folder a NAS shares over NFS, mounted: Linux names its type nfs4, or nfs for
/// version 3 (nfs_exports.py).
pub fn is_nfs(fstype: &str) -> bool {
    matches!(fstype, "nfs" | "nfs4")
}
/// What stands in for a drive's UUID when the drive is a folder a NAS shares over NFS,
/// which has none: "nfs-" and the first 32 hex digits of the SHA-256 of its address
/// ("192.168.1.20:/volume1/media"). Setup saves the same one as the drive's "uuid"
/// (nfs_exports.py identity), so every check that compares UUIDs works for it too.
pub fn nfs_identity(export: &str) -> String {
    format!("nfs-{}", &sha(export.as_bytes())[..32])
}
/// The "uuid" of a drive's record is the identity of a shared folder (no filesystem
/// UUID starts this way): there is no disk to look for under /dev.
pub fn is_nfs_identity(uuid: &str) -> bool {
    uuid.starts_with("nfs-")
}
/// The NAS that shares `export` ("192.168.1.20:/volume1/media") answers on NFS's port
/// within 3 s.
pub fn nfs_answers(export: &str) -> bool {
    use std::net::{TcpStream, ToSocketAddrs};
    let host = export.split(':').next().unwrap_or("");
    let Ok(addresses) = (host, 2049).to_socket_addrs() else {
        return false;
    };
    addresses
        .take(4)
        .any(|a| TcpStream::connect_timeout(&a, std::time::Duration::from_secs(3)).is_ok())
}
/// The address of the shared folder (NFS) a drive's saved record names, if it is one:
/// {"network": {"transport": "nfs", "export": "192.168.1.20:/volume1/media"}}.
pub fn nfs_export(record: &Value) -> Option<&str> {
    let network = &record["network"];
    (network["transport"] == "nfs")
        .then(|| network["export"].as_str())
        .flatten()
}
/// findmnt's "UUID FSTYPE SOURCE" with the identity of a shared folder put where its
/// UUID would be: findmnt prints none for one ("nfs4 192.168.1.20:/volume1/media").
pub fn with_nfs_identity(found: &str) -> String {
    match found.split_whitespace().collect::<Vec<_>>()[..] {
        [fstype, source] if is_nfs(fstype) => {
            format!("{} {fstype} {source}", nfs_identity(source))
        }
        _ => found.to_string(),
    }
}
/// "UUID FSTYPE SOURCE" of the mount in effect at `path`, as findmnt says it; for a
/// shared folder (NFS) the UUID is its identity (nfs_identity). None when nothing is
/// mounted there.
pub fn drive_at(path: &Path, timeout: u64) -> Result<Option<String>> {
    Ok(
        findmnt("UUID,FSTYPE,SOURCE", "--mountpoint", path, timeout)?
            .map(|found| with_nfs_identity(&found)),
    )
}
/// Only systemd's automount holds the folder (findmnt's "FSTYPE SOURCE" reads "autofs
/// systemd-1"): the shared folder behind it is mounted at its first use, and is not now.
pub fn waits_for_first_use(found: &str) -> bool {
    found.split_whitespace().next() == Some("autofs")
}
/// The folder at `path` can be listed within `seconds`, by a program of its own that is
/// stopped after that: a network share (or a drive) that stopped answering holds every
/// look at it, so this job never looks at it itself first.
pub fn answers(path: &Path, seconds: u64) -> bool {
    let shown = path.to_string_lossy();
    command(&["ls", "-1", "--", &shown], seconds).is_ok_and(|(code, _)| code == 0)
}
pub fn mounted(path: &Path) -> bool {
    probe(
        &["findmnt", "-n", "--mountpoint", &path.to_string_lossy()],
        10,
    )
    .0 == 0
}
/// "UUID FSTYPE SOURCE" for the mount in effect at `path`, as findmnt prints them, read
/// from the kernel's mount table and the /dev/disk/by-uuid links. Nothing on the drive is
/// read, so it answers at once while findmnt (which reads the filesystem's label block)
/// can wait on a drive a backup saturates (killed after its 8 s, it would make the
/// dashboard call the HDD missing and block every backup). None when nothing is mounted
/// at `path`; the UUID is empty when no link names the device (a network share).
pub fn mount_table_entry(path: &Path) -> Option<String> {
    let table = std::fs::read_to_string("/proc/self/mountinfo").ok()?;
    mount_table_entry_in(&table, path, Path::new("/dev/disk/by-uuid"))
}
pub(crate) fn mount_table_entry_in(table: &str, path: &Path, by_uuid: &Path) -> Option<String> {
    let wanted = path.to_string_lossy();
    // mountinfo: "id parent major:minor root MOUNTPOINT options [tags...] - FSTYPE SOURCE
    // superoptions"; spaces in names are written as \040. The last line for a folder is
    // the mount in effect (several can be stacked on one folder).
    let mut found = None;
    for line in table.lines() {
        let Some((left, right)) = line.split_once(" - ") else {
            continue;
        };
        let fields: Vec<&str> = left.split(' ').collect();
        if fields.len() < 5 || mount_table_name(fields[4]) != wanted {
            continue;
        }
        let mut rest = right.split(' ');
        let fstype = rest.next().unwrap_or("").to_string();
        let source = mount_table_name(rest.next().unwrap_or(""));
        found = Some((fstype, source, mount_table_name(fields[3])));
    }
    let (fstype, source, inside) = found?;
    let uuid = if is_nfs(&fstype) {
        nfs_identity(&source)
    } else {
        uuid_link_of(&source, by_uuid, Path::new("/sys/fs/btrfs")).unwrap_or_default()
    };
    // A mount of a folder within the filesystem (a Btrfs subvolume, a bind mount) is shown
    // by findmnt as SOURCE[/that/folder]; the drive check reads the subvolume from there,
    // so the answer without findmnt says it the same way.
    if inside == "/" {
        Some(format!("{uuid} {fstype} {source}"))
    } else {
        Some(format!("{uuid} {fstype} {source}[{inside}]"))
    }
}
/// A mountinfo field with its octal escapes (\040 for a space) turned back into text.
pub(crate) fn mount_table_name(field: &str) -> String {
    let mut out = String::with_capacity(field.len());
    let mut rest = field;
    while let Some(at) = rest.find('\\') {
        out.push_str(&rest[..at]);
        let code = rest
            .get(at + 1..at + 4)
            .and_then(|o| u8::from_str_radix(o, 8).ok());
        match code {
            Some(byte) => {
                out.push(byte as char);
                rest = &rest[at + 4..];
            }
            None => {
                out.push('\\');
                rest = &rest[at + 1..];
            }
        }
    }
    out.push_str(rest);
    out
}
/// The name of the link in `by_uuid` that points at the device `source`, if any. A Btrfs
/// filesystem on several disks has one link for all of them, which may point at another
/// of its disks: the kernel's list of its disks (`btrfs`/UUID/devices) names `source` too.
fn uuid_link_of(source: &str, by_uuid: &Path, btrfs: &Path) -> Option<String> {
    let device = std::fs::canonicalize(source).ok()?;
    let name = device.file_name()?;
    std::fs::read_dir(by_uuid)
        .ok()?
        .flatten()
        .find_map(|entry| {
            let uuid = entry.file_name();
            (std::fs::canonicalize(entry.path()).ok()? == device
                || btrfs.join(&uuid).join("devices").join(name).exists())
            .then(|| uuid.to_string_lossy().into_owned())
        })
}
pub fn num(v: &Value, lo: f64, hi: f64) -> Value {
    v.as_f64()
        .filter(|x| x.is_finite() && *x >= lo && *x <= hi)
        .map(|_| v.clone())
        .unwrap_or(Value::Null)
}
pub fn round(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}

/// Set explicit permissions only on directories we create, independent of umask.
/// Existing populated directories retain the administrator's ownership and mode.
/// Below a drive a job holds (`expect_drive`), nothing is made once that drive is gone,
/// and the folder it is mounted on is never made again.
pub fn directory(path: &Path, mode: u32) -> Result<()> {
    safe(path)?;
    on_drive(path)?;
    if path.exists() {
        if !path.is_dir() {
            return Err(Error::new(
                "Something that is not a folder is in the place where a folder should be",
            ));
        }
        return Ok(());
    }
    let parent = path
        .parent()
        .ok_or_else(|| Error::new("NekoServer couldn't tell which folder this file goes in"))?;
    directory(parent, mode)?;
    match fs::create_dir(path) {
        Ok(()) => fs::set_permissions(path, fs::Permissions::from_mode(mode))?,
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
            safe(path)?;
            if !path.is_dir() {
                return Err(Error::new(
                    "Something that is not a folder is in the place where a folder should be",
                ));
            }
        }
        Err(e) => return Err(e.into()),
    }
    Ok(())
}
#[cfg(test)]
mod room_tests {
    use super::{free_bytes, room};
    use std::path::Path;

    /// The one free-space reader (the nest's slots, the update run, backups): a real
    /// folder gives its drive's figures, a missing or impossible path an error.
    #[test]
    fn room_reads_the_drive_and_refuses_a_bad_path() {
        let here = crate::testkit::temp_dir();
        let (total, free) = room(&here).unwrap();
        assert!(total > 0 && free <= total, "{total} {free}");
        // Other programs write meanwhile: the second look need not match to the byte.
        assert!(free_bytes(&here).unwrap() <= total as u128);
        assert!(room(Path::new("/nonexistent/neko-room")).is_err());
        assert!(free_bytes(Path::new("/nonexistent/neko-room")).is_err());
        assert!(room(Path::new("bad\0path")).is_err());
    }
}

#[cfg(test)]
mod media_answer_tests {
    use super::{immich_wanted, media_group, media_services};
    use serde_json::Value;

    /// Any of the media groups is part of this server (neko_common.media_apps_wanted).
    fn media_wanted(cfg: &Value) -> bool {
        ["photos", "movies", "music"]
            .iter()
            .any(|group| media_group(cfg, group))
    }
    use serde_json::json;
    /// "wanted" under "media_apps" (neko_common.media_apps_wanted): yes unless
    /// the answer is no, and no leaves the settings of the apps as they were.
    #[test]
    fn no_leaves_every_media_app_out_and_no_answer_keeps_them() {
        let apps = json!({"services": ["jellyfin", "seerr"]});
        let before = json!({"media": apps, "photos": {"deploy_immich": true}});
        let yes = json!({"media_apps": {"wanted": true}, "media": apps, "photos": {"deploy_immich": true}});
        for cfg in [&before, &yes] {
            assert!(media_wanted(cfg));
            assert_eq!(media_services(cfg), ["jellyfin", "seerr"]);
            assert!(immich_wanted(cfg));
        }
        let no = json!({"media_apps": {"wanted": false}, "media": apps, "photos": {"deploy_immich": true}});
        assert!(!media_wanted(&no));
        assert!(media_services(&no).is_empty());
        assert!(!immich_wanted(&no));
        // Immich still follows its own switch.
        let without = json!({"media_apps": {"wanted": true}, "photos": {"deploy_immich": false}});
        assert!(!immich_wanted(&without));
        assert!(media_services(&without).is_empty());
    }

    /// Free placement: a row's data on any drive under "storage", by the folder
    /// setup names (tests/test_placement.py has setup's side of the same rules).
    #[test]
    fn data_may_be_on_any_drive_the_settings_list() {
        use super::{
            drive_folder, drives_in_use, extra_drive, files_root, movies_library, saved_path,
        };
        use std::path::Path;
        let cfg = json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media",
            "storage": {"data_ssd": {"uuid": "a"}, "media_hdd": {"uuid": "b"}, "d3": {"uuid": "c", "fstype": "xfs"}},
            "locations": {"photos": "d3", "movies": "d3"},
            "paths": {"photos": "/mnt/nekoserver-drives/d3/photos/immich-library",
                "library": "/mnt/nekoserver-drives/d3/library"}});
        assert!(extra_drive(&cfg, "d3"));
        for not_one in ["ssd", "media", "d4", "", "../x", "D3", "data_ssd!"] {
            assert!(!extra_drive(&cfg, not_one), "{not_one}");
        }
        assert_eq!(
            drive_folder(&cfg, "d3").unwrap(),
            Path::new("/mnt/nekoserver-drives/d3")
        );
        assert_eq!(
            drive_folder(&cfg, "media").unwrap(),
            Path::new("/mnt/nekoserver-media")
        );
        assert!(drive_folder(&cfg, "d4").is_none());
        assert_eq!(drives_in_use(&cfg), ["d3"]);
        // A drive holding only a folder the Media folders page made is watched too, after
        // the drives in use; the jobs' list leaves it out.
        let mut made = cfg.clone();
        made["storage"]["d4"] = json!({"uuid": "d"});
        made["placement"] = json!({"movies": {"extra": [{"path": "/mnt/nekoserver-drives/d4/media/movies", "made": "d4"},
            {"path": "/srv/mine", "made": ""}]}, "music": {"extra": [{"path": "/x", "made": "d9"}]}});
        assert_eq!(drives_in_use(&made), ["d3"]);
        assert_eq!(super::drives_watched(&made), ["d3", "d4"]);
        assert_eq!(super::made_on(&made, "d4"), ["movies"]);
        assert!(super::made_on(&made, "d3").is_empty());
        assert_eq!(
            files_root(&cfg, "photos").unwrap(),
            Path::new("/mnt/nekoserver-drives/d3")
        );
        assert_eq!(
            files_root(&cfg, "music").unwrap(),
            Path::new("/srv/nekoserver")
        );
        assert_eq!(
            saved_path(&cfg, "photos").unwrap(),
            Path::new("/mnt/nekoserver-drives/d3/photos/immich-library")
        );
        assert_eq!(
            movies_library(&cfg).unwrap(),
            Path::new("/mnt/nekoserver-drives/d3/library")
        );
        // The films where they always were: the media drive's library, with no "paths" entry.
        let plain =
            json!({"data_mount": "/srv/nekoserver", "media_mount": "/mnt/nekoserver-media"});
        assert_eq!(
            movies_library(&plain).unwrap(),
            Path::new("/mnt/nekoserver-media/library")
        );
        assert!(drives_in_use(&plain).is_empty());
        // Where such an app keeps its settings on its drive; nothing for an app on the app drive.
        let placed_cfg = json!({"storage": {"d4": {"uuid": "u4"}}, "installed": {"immich": "d4", "seerr": "media"}});
        assert_eq!(
            super::installed_base(&placed_cfg, "immich").unwrap(),
            Some(std::path::PathBuf::from(
                "/mnt/nekoserver-drives/d4/nekoserver"
            ))
        );
        assert_eq!(
            super::installed_base(&placed_cfg, "jellyfin").unwrap(),
            None
        );
        assert!(super::installed_base(&placed_cfg, "seerr").is_err());
        let here = crate::testkit::temp_dir();
        assert!(super::same_folder(&here, &here.join(".")));
        assert!(!super::same_folder(&here, std::path::Path::new("/proc")));
        assert!(!super::same_folder(
            &here,
            &here.join("no-such-folder-here")
        ));
        // An app installed on another drive: that drive is checked by every job too.
        let placed = json!({"storage": {"d4": {"uuid": "u4"}, "d3": {"uuid": "u3"}},
            "locations": {"photos": "d3"}, "installed": {"immich": "d4", "jellyfin": "d4", "x": "nowhere"}});
        assert_eq!(drives_in_use(&placed), ["d3", "d4"]);
        // In the order of their numbers: d3 before d10, as the dashboard's cards show them.
        let many = json!({"storage": {"d10": {}, "d3": {}, "d11": {}, "media2": {}, "d9": {}},
            "locations": {"photos": "d10", "music": "d3", "cloud": "d11", "movies": "media2"},
            "installed": {"immich": "d9"}});
        assert_eq!(drives_in_use(&many), ["d3", "d9", "d10", "d11", "media2"]);
        // A folder on a drive nothing is placed on is refused, and so is a drive not listed.
        let mut stray = cfg.clone();
        stray["paths"]["photos"] = json!("/mnt/nekoserver-drives/d9/photos");
        assert!(saved_path(&stray, "photos").is_err());
        let mut unknown = cfg.clone();
        unknown["locations"]["photos"] = json!("d9");
        assert!(files_root(&unknown, "photos").is_err());
    }

    /// One filesystem for the apps and the media only when both are folders of the system
    /// disk by choice, each known by its own folder (modules/storage.py SYSTEM_FOLDERS).
    #[test]
    fn two_roles_share_a_filesystem_only_as_folders_of_the_system_disk() {
        use super::roles_share_one_filesystem;
        let role = |folder: &str, kept: &str| json!({"uuid": "root-1", "fstype": "ext4", "folder": folder, "subvolume": kept});
        let apps = role("/var/lib/nekoserver/apps", "/var/lib/nekoserver/apps");
        let media = role("/var/lib/nekoserver/media", "/var/lib/nekoserver/media");
        assert!(roles_share_one_filesystem(
            &json!({"storage": {"data_ssd": apps, "media_hdd": media}})
        ));
        // One of them a drive of its own, the folder not learned yet, or both the same folder: no.
        let drive = json!({"uuid": "root-1", "fstype": "ext4"});
        assert!(!roles_share_one_filesystem(
            &json!({"storage": {"data_ssd": apps, "media_hdd": drive}})
        ));
        let unknown = role("/var/lib/nekoserver/media", "");
        assert!(!roles_share_one_filesystem(
            &json!({"storage": {"data_ssd": apps, "media_hdd": unknown}})
        ));
        assert!(!roles_share_one_filesystem(
            &json!({"storage": {"data_ssd": apps, "media_hdd": apps}})
        ));
        assert!(!roles_share_one_filesystem(&json!({})));
        // One drive of their own: the same rule, and its mount is known.
        let apps = role(
            "/mnt/nekoserver-drives/one/nekoserver/apps",
            "/nekoserver/apps",
        );
        let media = role(
            "/mnt/nekoserver-drives/one/nekoserver/media",
            "/nekoserver/media",
        );
        let one = json!({"storage": {"data_ssd": apps, "media_hdd": media}});
        assert!(roles_share_one_filesystem(&one));
        assert!(super::one_drive(&one));
        let system = json!({"storage": {"data_ssd": role("/var/lib/nekoserver/apps", "/var/lib/nekoserver/apps"),
            "media_hdd": role("/var/lib/nekoserver/media", "/var/lib/nekoserver/media")}});
        assert!(
            !super::one_drive(&system),
            "the disk Linux runs from is never remounted"
        );
    }
    #[test]
    fn one_filesystem_is_told_by_its_device() {
        use std::{fs, path::Path};
        let root = crate::testkit::temp_dir().join(format!("neko-same-fs-{}", std::process::id()));
        fs::create_dir_all(root.join("apps")).unwrap();
        fs::create_dir_all(root.join("media")).unwrap();
        assert!(super::same_filesystem(
            &root.join("apps"),
            &root.join("media")
        ));
        assert!(!super::same_filesystem(
            &root.join("apps"),
            Path::new("/proc")
        ));
        assert!(!super::same_filesystem(
            &root.join("gone"),
            &root.join("media")
        ));
        let _ = fs::remove_dir_all(&root);
    }

    /// The three groups (neko_common.media_group and tests/test_media_groups.py): each
    /// chosen on its own, any combination, an app set up when every group it names is on.
    #[test]
    fn each_media_group_is_chosen_on_its_own() {
        use super::app_wanted;
        let all = [
            "jellyfin",
            "navidrome",
            "sonarr",
            "radarr",
            "lidarr",
            "prowlarr",
            "seerr",
            "qbittorrent",
        ];
        let with = |groups: Value| json!({"media_apps": groups, "media": {"services": all}, "photos": {"deploy_immich": true}});
        // Photos alone: Immich, and none of the others (an empty list is a server like any other).
        let photos = with(json!({"photos": true, "movies": false, "music": false}));
        assert!(immich_wanted(&photos) && media_wanted(&photos));
        assert!(media_services(&photos).is_empty());
        // Music alone: Navidrome, with Lidarr and what it needs to find and download.
        let music = with(json!({"photos": false, "movies": false, "music": true}));
        assert_eq!(
            media_services(&music),
            ["navidrome", "lidarr", "prowlarr", "qbittorrent"]
        );
        assert!(!immich_wanted(&music));
        // Movies and shows alone: everything but Navidrome and Lidarr.
        let movies = with(json!({"photos": false, "movies": true, "music": false}));
        // (A list saved before Bazarr: it comes with Sonarr and Radarr all the same.)
        assert_eq!(
            media_services(&movies),
            [
                "jellyfin",
                "sonarr",
                "radarr",
                "prowlarr",
                "seerr",
                "qbittorrent",
                "bazarr"
            ]
        );
        // Finding and downloading is a small switch inside each of the two groups
        // (neko_common.FINDING), on unless switched off: off leaves Jellyfin, or Navidrome,
        // alone, and the other group keeps its own.
        let playing = with(
            json!({"photos": false, "movies": true, "music": true, "movies_downloads": false, "music_downloads": false}),
        );
        assert_eq!(media_services(&playing), ["jellyfin", "navidrome"]);
        let films_played = with(
            json!({"photos": false, "movies": true, "music": true, "movies_downloads": false}),
        );
        assert_eq!(
            media_services(&films_played),
            ["jellyfin", "navidrome", "lidarr", "prowlarr", "qbittorrent"]
        );
        let nothing_for = with(
            json!({"photos": true, "movies": false, "music": false, "movies_downloads": true}),
        );
        assert!(media_services(&nothing_for).is_empty() && !media_group(&nothing_for, "downloads"));
        // None, and all.
        let none = with(json!({"photos": false, "movies": false, "music": false}));
        assert!(!media_wanted(&none) && media_services(&none).is_empty() && !immich_wanted(&none));
        let every = with(json!({"photos": true, "movies": true, "music": true}));
        assert_eq!(media_services(&every), [&all[..], &["bazarr"]].concat());
        // A group with no answer is on; the single older yes/no ("wanted") switches off
        // the groups that have none of their own, and a group's own answer wins over it.
        assert!(
            media_wanted(&json!({})) && immich_wanted(&json!({"photos": {"deploy_immich": true}}))
        );
        let old_no = with(json!({"wanted": false, "music": true}));
        assert_eq!(
            media_services(&old_no),
            ["navidrome", "lidarr", "prowlarr", "qbittorrent"]
        );
        assert!(!immich_wanted(&old_no));
        // Nextcloud is in no group, and an app that is not in the list is in none either.
        assert!(app_wanted(&none, "nextcloud") && app_wanted(&none, "unknown"));
        assert!(!app_wanted(&none, "immich"));
    }
    /// Automatic subtitles "as a must" (neko_common.listed_media_apps, tests/test_subtitles.py):
    /// Bazarr with Sonarr or Radarr on every server, an upgraded one's list without it
    /// included; never without them; left out only by "wanted": false under "subtitles".
    #[test]
    fn bazarr_comes_with_sonarr_or_radarr_unless_switched_off() {
        let apps = |services: Value, more: Value| {
            let mut cfg = json!({"media": {"services": services}});
            cfg["subtitles"] = more;
            media_services(&cfg)
                .into_iter()
                .map(String::from)
                .collect::<Vec<_>>()
        };
        let shipped = json!(["jellyfin", "sonarr", "radarr", "bazarr", "prowlarr"]);
        assert_eq!(
            apps(shipped.clone(), Value::Null),
            ["jellyfin", "sonarr", "radarr", "bazarr", "prowlarr"]
        );
        assert_eq!(
            apps(json!(["jellyfin", "radarr"]), Value::Null),
            ["jellyfin", "radarr", "bazarr"]
        );
        assert_eq!(
            apps(json!(["jellyfin", "bazarr"]), Value::Null),
            ["jellyfin"]
        );
        let off = json!({"wanted": false});
        assert_eq!(
            apps(shipped, off.clone()),
            ["jellyfin", "sonarr", "radarr", "prowlarr"]
        );
        assert_eq!(
            apps(json!(["jellyfin", "sonarr"]), off),
            ["jellyfin", "sonarr"]
        );
        assert_eq!(
            apps(json!(["jellyfin", "sonarr"]), json!({"wanted": true})),
            ["jellyfin", "sonarr", "bazarr"]
        );
        // Never without Jellyfin: Sonarr and Radarr alone (a list written by hand), or
        // Jellyfin alone, get no Bazarr.
        assert_eq!(
            apps(json!(["sonarr", "radarr", "bazarr"]), Value::Null),
            ["sonarr", "radarr"]
        );
        assert_eq!(apps(json!(["jellyfin"]), Value::Null), ["jellyfin"]);
    }
}
#[cfg(test)]
mod catalogue_tests {
    #[test]
    fn amounts_of_time_say_one_and_many() {
        use crate::words::counted;
        assert_eq!(counted(1usize, &super::SECONDS, &[]), "1 second");
        assert_eq!(counted(0u64, &super::MINUTES, &[]), "0 minutes");
        assert_eq!(super::duration_words(8160), "2 hours and 16 minutes");
        assert_eq!(super::duration_words(3600), "60 minutes");
        assert_eq!(super::duration_words(7200), "2 hours");
    }
    #[test]
    fn every_app_of_the_shared_catalogue_is_read_whole() {
        let listed = super::SHARED["apps"].as_array().unwrap().len();
        assert_eq!(super::APPS.len(), listed);
        for &(id, name, role, port) in super::APPS.iter() {
            assert!(
                !id.is_empty() && !name.is_empty() && !role.is_empty(),
                "{id}"
            );
            assert!(port > 0, "{id}");
            assert_eq!(super::app_port(id), Some(port));
        }
        assert_eq!(super::MEDIA_APPS.len(), 9);
        assert!(
            !super::MEDIA_APPS.contains(&"immich") && !super::MEDIA_APPS.contains(&"nextcloud")
        );
        assert_eq!(super::app_port("plex"), None);
        // The private Tailscale ports, for the apps the gateway can publish only.
        assert_eq!(super::tailnet_port("jellyfin"), Some(8443));
        assert_eq!(super::tailnet_port("navidrome"), Some(8446));
        assert_eq!(super::tailnet_port("sonarr"), None);
    }
    #[test]
    fn every_recovery_record_and_the_setup_lock_come_from_the_shared_facts() {
        let jobs = super::SHARED["recovery"].as_object().unwrap();
        for job in [
            "maintenance",
            "app",
            "host",
            "immich",
            "nextcloud",
            "upgrade",
            "immich_snapshot",
        ] {
            let journal = super::journal(job);
            assert!(
                journal.starts_with("/etc/nekoserver-backups/") && journal.ends_with(".json"),
                "{job}"
            );
            assert!(
                jobs[job]["service"].as_str().unwrap().ends_with(".service"),
                "{job}"
            );
        }
        assert_eq!(*crate::maintenance::JOURNAL, super::journal("maintenance"));
        assert_eq!(*crate::app_snapshot::JOURNAL, super::journal("app"));
        assert_eq!(*crate::host_snapshot::JOURNAL, super::journal("host"));
        assert_eq!(*super::SETUP_LOCK, "/run/nekoserver-setup.lock");
    }
}
#[cfg(test)]
mod lock_tests {
    #[test]
    fn a_link_anywhere_in_the_path_is_never_followed_when_reading() {
        use std::io::Read;
        let root = crate::testkit::temp_dir().join(format!("neko-no-links-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("real/inner")).unwrap();
        fs::write(root.join("real/inner/secret"), b"outside").unwrap();
        fs::create_dir_all(root.join("tree")).unwrap();
        // A folder of the path swapped for a link after the folders were checked.
        std::os::unix::fs::symlink(root.join("real/inner"), root.join("tree/inner")).unwrap();
        let read = super::open_read_no_links(&root.join("tree/inner/secret"));
        assert!(
            read.is_err(),
            "a link in the middle of the path was followed"
        );
        fs::create_dir_all(root.join("plain")).unwrap();
        fs::write(root.join("plain/file"), b"ok").unwrap();
        let mut text = String::new();
        super::open_read_no_links(&root.join("plain/file"))
            .unwrap()
            .read_to_string(&mut text)
            .unwrap();
        assert_eq!(text, "ok");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn failure_reasons_keep_the_cause_but_not_secrets() {
        assert_eq!(
            sanitize("first line\nERROR: password=hunter2 rejected for DB_PASSWORD: x9y8\n"),
            "ERROR: password=<removed> rejected for DB_PASSWORD=<removed>"
        );
        assert!(sanitize(&"x".repeat(1000)).chars().count() <= 300);
        // A long reason is cut at a sentence or a word, never mid-word, and says so.
        let long = format!(
            "{}. {}",
            "First sentence".repeat(12),
            "next words ".repeat(30)
        );
        let cut = sanitize(&long);
        assert!(cut.chars().count() <= 300 && cut.ends_with('…'), "{cut}");
        let kept = cut.trim_end_matches('…');
        assert!(
            long.starts_with(kept) && long[kept.len()..].starts_with(' '),
            "{cut}"
        );
        // Most of it fits after the last whole sentence: cut there.
        let sentences = format!(
            "{}. And a last one that is too long",
            "A fairly long sentence here".repeat(10)
        );
        // Whole sentences: no "…" after the full stop (which is left off, as below).
        assert_eq!(
            sanitize(&sentences),
            "A fairly long sentence here".repeat(10)
        );
        // Cut inside a quote: the quote is closed, and main.rs's ". No success recorded."
        // then never follows "…" directly (no "….").
        let quoted = format!(
            "{}; when no good copy is left it offers \"accept that this saved copy is lost\" (kept)",
            "To settle it, run the repair".repeat(9)
        );
        let cut = sanitize(&quoted);
        assert!(cut.chars().count() <= 300, "{cut}");
        assert!(
            cut.ends_with("…\"") && cut.matches('"').count().is_multiple_of(2),
            "{cut}"
        );
        assert!(
            !format!("{cut}. No success recorded.").contains("…."),
            "{cut}"
        );
        assert!(!cut.contains(".…"), "{cut}");
        let words = sanitize(&"word ".repeat(100));
        assert!(words.ends_with("word…"), "{words}");
        // A closing full stop is left off, so "{reason}. No success recorded." shows one
        // instead of two; an ellipsis stays.
        assert_eq!(
            sanitize("Linux could use either one."),
            "Linux could use either one"
        );
        assert_eq!(sanitize("still waiting..."), "still waiting...");
        let (code, _) = command(
            &[
                "sh",
                "-c",
                "echo 'disk full: No space left on device' >&2; exit 3",
            ],
            10,
        )
        .unwrap();
        assert_eq!(code, 3);
        let failure = failed(&["/usr/bin/sh"], code, "Copy failed");
        // The program's own words are kept apart from NekoServer's around them.
        assert_eq!(failure.program_said(), "disk full: No space left on device");
        assert_eq!(
            failure.reworded("Reworded").program_said(),
            failure.program_said()
        );
        // So is the code it ended with, which NekoServer's own errors do not have.
        assert_eq!(failure.reworded("Reworded").exit_code(), Some(3));
        assert_eq!(Error::new("Ours").exit_code(), None);
        let error = failure.to_string();
        assert!(
            error.contains("sh exited with 3") && error.contains("No space left on device"),
            "{error}"
        );
    }
    /// A package manager that runs out of time is asked to stop as Ctrl+C asks, never
    /// killed, and the error names it; one that prints more than 2 MB goes on to the end.
    #[test]
    fn a_package_manager_is_asked_to_stop_never_killed() {
        let root = scratch("package-tool");
        private(&root);
        // Waits for what a busy machine may take a while to do, never for a set time.
        let until = |what: &str, done: &dyn Fn() -> bool| {
            let start = std::time::Instant::now();
            while !done() {
                assert!(start.elapsed() < Duration::from_secs(60), "{what}");
                thread::sleep(Duration::from_millis(10));
            }
        };
        let dnf = root.join("dnf");
        let (note, listening) = (root.join("asked"), root.join("listening"));
        fs::write(
            &dnf,
            format!(
                "#!/bin/sh\ntrap 'echo asked > {}; exit 1' INT\ntouch {}\nwhile :; do sleep 0.1; done\n",
                note.display(),
                listening.display()
            ),
        )
        .unwrap();
        fs::set_permissions(&dnf, fs::Permissions::from_mode(0o755)).unwrap();
        // Out of time at once: the error names the tool. It may be asked before its shell
        // has set the trap, so how it was asked is checked below, on one that listens.
        let error = command(&[&dnf.to_string_lossy()], 0)
            .unwrap_err()
            .to_string();
        assert!(
            error.starts_with("dnf was still running after 0 seconds"),
            "{error}"
        );
        let _ = (fs::remove_file(&note), fs::remove_file(&listening));
        let mut tool = Command::new(&dnf).spawn().unwrap();
        until("the tool to set its trap", &|| listening.exists());
        let pid = tool.id() as i32;
        stop_patiently(&mut tool, pid);
        assert_eq!(fs::read_to_string(&note).unwrap(), "asked\n");
        let pacman = root.join("pacman");
        fs::write(&pacman, "#!/bin/sh\nhead -c 3000000 /dev/zero\nexit 0\n").unwrap();
        fs::set_permissions(&pacman, fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(command(&[&pacman.to_string_lossy()], 30).unwrap().0, 0);
        // apt with its dpkg at work is never sent SIGTERM: that dpkg would be left alone.
        let dpkg = root.join("dpkg");
        fs::copy("/bin/sleep", &dpkg).unwrap();
        let apt = |run: &Path, seen: &dyn Fn(i32)| {
            let mut apt = Command::new("/bin/sh")
                .args(["-c", &format!("{} 5; :", run.display())])
                .spawn()
                .unwrap();
            seen(apt.id() as i32);
            let _ = apt.kill();
            let _ = apt.wait();
        };
        apt(&dpkg, &|pid| {
            until("apt's dpkg to be seen", &|| runs(pid, "dpkg"))
        });
        apt(Path::new("/bin/sleep"), &|pid| {
            until("apt's other step to start", &|| runs(pid, "sleep"));
            assert!(!runs(pid, "dpkg"));
        });
        fs::remove_dir_all(&root).unwrap();
    }
    /// Each thread's failure names its own command's error output, even when another
    /// thread runs a command in between. Cargo runs the tests on many threads, and the
    /// control service and the dashboard run commands on several threads too.
    #[test]
    fn a_failure_names_its_own_commands_output_not_another_threads() {
        use std::sync::Barrier;
        let ran = Arc::new(Barrier::new(2));
        let other_ran = Arc::new(Barrier::new(2));
        let (r, o) = (ran.clone(), other_ran.clone());
        let other = thread::spawn(move || {
            r.wait(); // after the first thread's command
            command(&["sh", "-c", "echo 'another program' >&2; exit 1"], 10).unwrap();
            o.wait();
        });
        let (code, _) = command(&["sh", "-c", "echo 'disk full' >&2; exit 3"], 10).unwrap();
        ran.wait();
        other_ran.wait(); // the other thread's command has run in between
        let error = failed(&["sh"], code, "Copy failed").to_string();
        other.join().unwrap();
        assert!(error.contains("(disk full)"), "{error}");
    }
    use super::*;
    fn private(path: &Path) {
        fs::create_dir_all(path).unwrap();
        fs::set_permissions(path, fs::Permissions::from_mode(0o700)).unwrap();
    }
    fn scratch(name: &str) -> PathBuf {
        let root =
            crate::testkit::temp_dir().join(format!("neko-common-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        private(&root);
        root
    }
    #[test]
    fn a_btrfs_mirror_is_known_by_any_of_its_disks() {
        // udev links the filesystem's UUID to only one of its two disks; the kernel mounted
        // it from the other one.
        let root = scratch("btrfs-mirror");
        let (sdb, sdc) = (root.join("sdb"), root.join("sdc"));
        fs::write(&sdb, b"").unwrap();
        fs::write(&sdc, b"").unwrap();
        let by_uuid = root.join("by-uuid");
        fs::create_dir_all(&by_uuid).unwrap();
        std::os::unix::fs::symlink(&sdc, by_uuid.join("ab-cd")).unwrap();
        let btrfs = root.join("btrfs");
        let source = sdb.to_string_lossy();
        assert_eq!(uuid_link_of(&source, &by_uuid, &btrfs), None);
        let devices = btrfs.join("ab-cd/devices");
        fs::create_dir_all(&devices).unwrap();
        std::os::unix::fs::symlink(&sdb, devices.join("sdb")).unwrap();
        std::os::unix::fs::symlink(&sdc, devices.join("sdc")).unwrap();
        assert_eq!(
            uuid_link_of(&source, &by_uuid, &btrfs).as_deref(),
            Some("ab-cd")
        );
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn the_mount_table_answers_like_findmnt_without_reading_the_drive() {
        // findmnt can be killed after its timeout on a saturated drive, which would make
        // the dashboard call the HDD missing; the kernel's table says what is mounted.
        let root = scratch("mount-table");
        let device = root.join("sdz1");
        fs::write(&device, b"").unwrap();
        let by_uuid = root.join("by-uuid");
        fs::create_dir_all(&by_uuid).unwrap();
        std::os::unix::fs::symlink(&device, by_uuid.join("1111-2222")).unwrap();
        let dev = device.display();
        let table = format!(
            "30 1 0:5 / / rw - ext4 /dev/sda1 rw\n\
             36 30 8:1 / /mnt/media\\040drive rw shared:1 - ext4 {dev} rw\n\
             40 30 8:2 / /mnt/media\\040drive rw - xfs {dev} rw,noatime\n\
             41 30 0:9 / /srv/share rw - cifs //nas/share rw\n\
             42 30 0:40 /@data /mnt/data rw,relatime - btrfs {dev} rw,subvol=/@data\n\
             43 30 0:40 /@my\\040files /mnt/files rw - btrfs {dev} rw\n\
             broken line without the separator\n"
        );
        // A subvolume mount: its folder within the filesystem in brackets, as findmnt
        // prints it ("/dev/sdb1[/@data]"); a mount of the whole filesystem has none.
        assert_eq!(
            mount_table_entry_in(&table, Path::new("/mnt/data"), &by_uuid),
            Some(format!("1111-2222 btrfs {dev}[/@data]"))
        );
        assert_eq!(
            mount_table_entry_in(&table, Path::new("/mnt/files"), &by_uuid),
            Some(format!("1111-2222 btrfs {dev}[/@my files]"))
        );
        // The mount in effect is the last one stacked on the folder; the space is unescaped.
        assert_eq!(
            mount_table_entry_in(&table, Path::new("/mnt/media drive"), &by_uuid),
            Some(format!("1111-2222 xfs {dev}"))
        );
        // A source no UUID link names (a network share): empty UUID, as findmnt prints it.
        assert_eq!(
            mount_table_entry_in(&table, Path::new("/srv/share"), &by_uuid),
            Some(" cifs //nas/share".to_string())
        );
        assert_eq!(
            mount_table_entry_in(&table, Path::new("/nowhere"), &by_uuid),
            None
        );
        // A folder a NAS shares over NFS has no UUID: the identity made from its address
        // stands in for it, the one setup saved (nfs_exports.py). Before it is first used
        // only systemd's automount is there, which is no drive.
        let nfs = "44 30 0:50 / /mnt/nas rw - autofs systemd-1 rw\n\
                   45 44 0:51 / /mnt/nas rw - nfs4 192.168.1.20:/volume1/media rw,hard\n";
        let id = nfs_identity("192.168.1.20:/volume1/media");
        assert_eq!(id, "nfs-445c95883321d23be4c45e535d45cc97");
        assert_eq!(
            mount_table_entry_in(nfs, Path::new("/mnt/nas"), &by_uuid),
            Some(format!("{id} nfs4 192.168.1.20:/volume1/media"))
        );
        assert_eq!(
            with_nfs_identity("nfs4 192.168.1.20:/volume1/media"),
            format!("{id} nfs4 192.168.1.20:/volume1/media")
        );
        assert_eq!(
            with_nfs_identity("1111-2222 ext4 /dev/sdb1"),
            "1111-2222 ext4 /dev/sdb1"
        );
        assert_eq!(with_nfs_identity("cifs //nas/share"), "cifs //nas/share");
        assert!(waits_for_first_use("autofs systemd-1"));
        assert!(!waits_for_first_use(&format!(
            "{id} nfs4 192.168.1.20:/volume1/media"
        )));
        let record = serde_json::json!({"uuid": id, "fstype": "nfs4",
            "network": {"transport": "nfs", "export": "192.168.1.20:/volume1/media"}});
        assert_eq!(nfs_export(&record), Some("192.168.1.20:/volume1/media"));
        let lun = serde_json::json!({"uuid": "u", "network": {"transport": "iscsi", "wwn": "0x1"}});
        assert_eq!(nfs_export(&lun), None);
        assert_eq!(mount_table_name("a\\040b\\011c\\x"), "a b\tc\\x");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_drive_that_drops_out_is_never_written_through() {
        use std::os::unix::fs::MetadataExt;
        let root = scratch("drive-gone");
        let mount = root.join("usb");
        fs::create_dir_all(&mount).unwrap();
        let dev = fs::metadata(&mount).unwrap().dev();
        {
            // Still the drive the job started with: folders and files are made.
            let _held = expect_device(&mount, dev).unwrap();
            directory(&mount.join("backups/photos"), 0o755).unwrap();
            atomic(&mount.join("backups/note.txt"), b"x", 0o600).unwrap();
        }
        {
            // Another filesystem is there now (the drive was unmounted, leaving the empty
            // folder on the system disk): nothing is made or published below it.
            let _held = expect_device(&mount, dev + 1).unwrap();
            let error = directory(&mount.join("backups/more"), 0o755).unwrap_err();
            assert!(error.to_string().contains("was disconnected"), "{error}");
            assert!(atomic(&mount.join("backups/note2.txt"), b"x", 0o600).is_err());
            fs::write(mount.join("backups/temp"), b"x").unwrap();
            assert!(publish(&mount.join("backups/temp"), &mount.join("backups/done")).is_err());
            assert!(!mount.join("backups/more").exists() && !mount.join("backups/done").exists());
        }
        {
            // The folder it was mounted on is gone: it is never made again.
            let gone = root.join("gone");
            let _held = expect_device(&gone, dev).unwrap();
            assert!(directory(&gone.join("backups/photos"), 0o755).is_err());
            assert!(!gone.exists());
        }
        // Released: paths are no longer checked.
        directory(&root.join("gone/backups"), 0o755).unwrap();
        fs::remove_dir_all(root).unwrap();
    }
    /// A USB drive unplugged between the check before a write and the write itself is
    /// reported as gone, not as ".neko-part is missing (No such file or directory)".
    #[test]
    fn a_step_that_fails_after_the_drive_went_away_says_the_drive_is_gone() {
        use std::os::unix::fs::MetadataExt;
        let root = scratch("drive-gone-said");
        let dev = fs::metadata(&root).unwrap().dev();
        let raw = || -> Result<()> {
            Err(Error::new(
                "x.neko-part is missing (No such file or directory (os error 2))",
            ))
        };
        {
            // The drive is still there: the step's own error is said.
            let held = expect_device(&root, dev).unwrap();
            assert!(held
                .unless_gone(raw())
                .unwrap_err()
                .to_string()
                .contains("neko-part"));
            assert!(held.unless_gone(Ok(7)).is_ok());
        }
        {
            // Gone meanwhile: that is what is said.
            let held = expect_device(&root, dev + 1).unwrap();
            let said = held.unless_gone(raw()).unwrap_err().to_string();
            assert!(
                said.contains("was disconnected or failed during the backup"),
                "{said}"
            );
        }
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_first_error_stays_first() {
        let first: Result<()> = Err(Error::new("Copy failed: No space left on device"));
        let both = first_error(first, Err(Error::new("umount failed"))).unwrap_err();
        assert_eq!(
            both.to_string(),
            "Copy failed: No space left on device (also: umount failed)"
        );
        assert_eq!(
            first_error(Ok(1), Err(Error::new("umount failed")))
                .unwrap_err()
                .to_string(),
            "umount failed"
        );
        assert_eq!(first_error(Ok(1), Ok(())).unwrap(), 1);
    }
    /// The birth time, on every build: not changed by writing to the file, and None (never a
    /// time) where nothing is there or the filesystem keeps none, as /proc.
    #[test]
    fn a_file_says_when_it_was_made() {
        // Linux stamps files with the time of its last clock tick, a little before now.
        const CLOCK_STEP: f64 = 1.0;
        let before = now() - CLOCK_STEP;
        let file = crate::testkit::temp_dir().join(format!("neko-born-{}", std::process::id()));
        fs::write(&file, b"made").unwrap();
        let made = born(&file).expect("the test folder's filesystem keeps birth times");
        assert!((before..=now()).contains(&made), "{made}");
        crate::testkit::set_times(&file, 1_000_000_000);
        assert_eq!(born(&file), Some(made));
        fs::remove_file(&file).unwrap();
        assert_eq!(born(&file), None);
        assert_eq!(born(Path::new("/proc/self/status")), None);
    }
    #[test]
    fn a_system_error_keeps_its_reason() {
        let error = Error::from(std::io::Error::from_raw_os_error(libc::EIO)).to_string();
        // The words are the C library's ("I/O error" in the static build): the number is not.
        assert!(error.contains("error (os error 5)"), "{error}");
        assert!(error.starts_with("Your server couldn't read or save a file, or start a program"));
    }
    /// A full drive (the real `copy` command against a drive with 3 MB free) is said in
    /// plain words with what to do, not only "No space left on device (os error 28)".
    #[test]
    fn a_full_drive_is_said_in_words_with_what_to_do() {
        for full in [libc::ENOSPC, libc::EDQUOT] {
            let error = Error::from(std::io::Error::from_raw_os_error(full)).to_string();
            assert!(
                error.starts_with("The drive NekoServer was saving to is full ("),
                "{error}"
            );
            assert!(
                error.contains("Free up space on it, or move to a bigger drive"),
                "{error}"
            );
        }
        let said = Error::from(std::io::Error::from_raw_os_error(libc::ENOSPC)).to_string();
        assert!(said.contains("No space left on device"), "{said}");
    }
    #[test]
    fn a_time_from_a_clock_that_was_ahead_is_shown_not_hidden() {
        let now = 1_800_000_000.0;
        assert_eq!(shown_time(&secs(now + 86400.0), now), secs(now));
        assert_eq!(shown_time(&secs(now - 5.0), now), secs(now - 5.0));
        assert!(shown_time(&Value::String("x".into()), now).is_null());
        assert_eq!(kept_time(&secs(now + 86400.0)), secs(now + 86400.0));
        assert!(kept_time(&secs(-1.0)).is_null());
    }
    fn secs(v: f64) -> Value {
        serde_json::json!(v)
    }
    #[test]
    fn a_delete_cut_off_never_leaves_a_snapshot_that_counts() {
        let root = scratch("deleting");
        for name in ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"] {
            private(&root.join(name));
            fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
        }
        // What a power cut during an earlier delete leaves: the manifest may still be there.
        private(&root.join(".snapshot-50-1.deleting"));
        fs::write(root.join(".snapshot-50-1.deleting/manifest.json"), b"{}").unwrap();
        private(&root.join(".snapshot-60-1.partial"));
        let listed: Vec<String> = complete_snapshots(&root)
            .unwrap()
            .into_iter()
            .map(|(_, n)| n)
            .collect();
        assert_eq!(
            listed,
            ["snapshot-100-1", "snapshot-200-1", "snapshot-300-1"]
        );
        assert_eq!(
            prune_snapshots(&root, 2, Some("snapshot-300-1"), &[]).unwrap(),
            ["snapshot-100-1"]
        );
        let mut left: Vec<String> = fs::read_dir(&root)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .collect();
        left.sort();
        // The leftover delete is finished; a snapshot being built is not touched by pruning.
        assert_eq!(
            left,
            [".snapshot-60-1.partial", "snapshot-200-1", "snapshot-300-1"]
        );
        assert_eq!(
            clear_leftovers(&root, true).unwrap(),
            [".snapshot-60-1.partial"]
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_helper_that_keeps_the_output_open_never_holds_the_caller() {
        // A program that ends but leaves a helper (in a session of its own, so it is not
        // killed with it) holding its output, as one stuck on a hung drive would.
        let start = Instant::now();
        let result = command(
            &["sh", "-c", "setsid sleep 30 & sleep 0.5; echo started"],
            10,
        );
        assert!(
            start.elapsed() < Duration::from_secs(15),
            "{:?}",
            start.elapsed()
        );
        assert!(result.is_err());
        // A program that times out returns at its time limit.
        let start = Instant::now();
        assert!(command(&["sleep", "30"], 1).is_err());
        assert!(start.elapsed() < Duration::from_secs(5));
    }
    /// A program stopped by NekoServer says which it was, and why: its time limit, or more
    /// output than is read. Both used to say only "Command timeout or oversized output".
    #[test]
    fn a_stopped_program_says_whether_it_took_too_long_or_said_too_much() {
        let slow = command(&["sleep", "30"], 1).unwrap_err();
        assert_eq!(
            slow.to_string(),
            "sleep took longer than 1 second, NekoServer's time limit for it, so it was stopped"
        );
        assert!(took_too_long(&slow));
        let chatty = command(&["sh", "-c", "head -c 3000000 /dev/zero"], 30).unwrap_err();
        assert_eq!(
            chatty.to_string(),
            "sh printed more than NekoServer reads (2 MB), so it was stopped"
        );
        assert!(!took_too_long(&chatty));
        // Docker is named with what it was asked to do, not with its options.
        let save = [
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "image",
            "save",
            "--output",
            "/x/images.tar",
            "sha256:a",
        ];
        assert_eq!(command_name(&save), "docker image save");
        let up = [
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "compose",
            "-p",
            "neko-jellyfin",
            "-f",
            "/x.json",
            "up",
            "-d",
        ];
        assert_eq!(command_name(&up), "docker compose up");
        assert_eq!(
            command_name(&["tar", "--create", "--file", "/x/data.tar"]),
            "tar"
        );
        assert_eq!(duration_words(1800), "30 minutes");
        assert_eq!(duration_words(8200), "2 hours and 16 minutes");
        assert_eq!(duration_words(21600), "6 hours");
    }
    #[test]
    fn stacked_mounts_give_the_one_in_effect() {
        use super::mount_in_effect;
        assert_eq!(
            mount_in_effect(0, "old-uuid ext4\nnew-uuid btrfs\n"),
            Some("new-uuid btrfs".to_string())
        );
        assert_eq!(mount_in_effect(0, "only\n"), Some("only".to_string()));
        assert_eq!(mount_in_effect(1, ""), None);
        assert_eq!(mount_in_effect(0, "\n"), None);
    }

    /// A missing or damaged file is named in the error, never only "No such file or
    /// directory (os error 2)" or a bare "Invalid JSON".
    #[test]
    fn a_missing_or_damaged_file_and_a_missing_program_are_named() {
        let root = scratch("named-files");
        let gone = root.join("heartbeat.json");
        let shown = gone.display().to_string();
        for said in [
            file(&gone).unwrap_err().to_string(),
            bytes(&gone, 100).unwrap_err().to_string(),
            digest(&gone).unwrap_err().to_string(),
            json_from(&gone, 100).unwrap_err().to_string(),
        ] {
            assert!(
                said.contains(&shown) && said.contains("is missing"),
                "{said}"
            );
            assert!(
                !said.starts_with("Your server couldn't read or save a file"),
                "{said}"
            );
        }
        let said = settings_json(&gone, "the outage warnings", 100)
            .unwrap_err()
            .to_string();
        assert!(
            said.starts_with(&format!(
                "The settings file for the outage warnings is missing: {shown}."
            )),
            "{said}"
        );
        assert!(said.contains("sudo bash install.sh"), "{said}");
        // Damaged: the file and the parser's reason, not a bare "Invalid JSON".
        fs::write(&gone, b"{\"endpoint\": ").unwrap();
        for said in [
            settings_json(&gone, "the outage warnings", 100)
                .unwrap_err()
                .to_string(),
            json_from(&gone, 100).unwrap_err().to_string(),
        ] {
            assert!(
                said.contains(&shown)
                    && (said.contains("it is damaged (")
                        || said.contains("couldn't read the settings file")),
                "{said}"
            );
            assert!(said.contains("line 1"), "{said}");
        }
        fs::write(&gone, b"{}").unwrap();
        assert!(settings_json(&gone, "the outage warnings", 100).is_ok());
        // Any other error keeps its reason and gets the path.
        let other = at(std::io::Error::from_raw_os_error(libc::EACCES), &gone).to_string();
        assert!(
            other.contains("Permission denied") && other.ends_with(&shown),
            "{other}"
        );
        // A program that is not installed is named, with what to do.
        let said = command(&["neko-no-such-program", "x"], 5)
            .unwrap_err()
            .to_string();
        assert!(
            said.contains("neko-no-such-program is not installed")
                && said.contains("sudo bash install.sh"),
            "{said}"
        );
        // JSON that came from no file keeps the parser's reason.
        let bare = Error::from(serde_json::from_str::<Value>("{").unwrap_err()).to_string();
        assert!(
            bare.starts_with("NekoServer couldn't read a saved file or a program's answer")
                && bare.contains("line 1"),
            "{bare}"
        );
        let _ = fs::remove_dir_all(root);
    }
    /// A job that finds the lock taken says which job is at work (when the kernel can
    /// tell), that only one runs at a time, and what happens next.
    #[test]
    fn a_taken_lock_is_said_in_words_with_the_job_that_holds_it() {
        let root = scratch("lock-words");
        let path = root.join("recovery.lock");
        let held = lock(&path).unwrap();
        let taken = lock(&path).unwrap_err();
        let said = taken.to_string();
        assert!(busy(&taken), "{said}");
        // Busy by its kind: reworded it is still waited for, and the words alone are not.
        assert!(busy(&taken.reworded("Reworded")));
        assert!(!busy(&Error::new(&said)), "{said}");
        assert!(!said.contains("unsafe lock"), "{said}");
        assert!(
            said.contains("Only one of these tasks can run at a time"),
            "{said}"
        );
        assert!(said.contains("did not start"), "{said}");
        // Waited out: who, how long, and what to do.
        let late = lock_wait(&path, Duration::from_millis(20)).unwrap_err();
        assert!(waited_out(&late) && waited_out(&late.reworded("Reworded")));
        let late = late.to_string();
        assert!(
            late.contains("waited 0 minutes for another task to finish"),
            "{late}"
        );
        assert!(late.contains(&path.display().to_string()), "{late}");
        assert!(late.contains("runs at its next scheduled time"), "{late}");
        let line = waiting_line("the monthly check", Duration::from_secs(3 * 3600));
        assert!(
            line.starts_with("Waiting for the monthly check to finish"),
            "{line}"
        );
        assert!(line.contains("up to 180 minutes"), "{line}");
        drop(held);
        // The holder's command line says which job it is.
        let job = |words: &[&str]| job_in_words(words);
        let runtime = "/opt/nekoserver/runtime/bin/nekoserver-runtime";
        assert_eq!(
            job(&[runtime, "maintenance", "--config", "x"]).unwrap(),
            "the monthly check"
        );
        assert_eq!(job(&[runtime, "music-backup"]).unwrap(), "the music backup");
        assert_eq!(job(&[runtime, "weekly"]).unwrap(), "the weekly USB copy");
        assert!(job(&["python3", "/opt/nekoserver/recover.py"])
            .unwrap()
            .contains("recover.py"));
        assert_eq!(job(&["sleep", "30"]), None);
        assert_eq!(job(&[runtime]).unwrap(), "another NekoServer task");
        assert_eq!(
            job(&[runtime, "notify"]).unwrap(),
            "another NekoServer task (notify)"
        );
        // A real holder: another process with a job's command line holds the lock.
        // (python3 holds it itself: a lock taken by the flock command is listed under
        // that command, which is gone at once.)
        let mut child = Command::new("python3")
            .args([
                "-c",
                "import fcntl, sys
f = open(sys.argv[1], 'a')
fcntl.flock(f, fcntl.LOCK_EX)
print('held', flush=True)
sys.stdin.read()",
            ])
            .arg(&path)
            .args(["/opt/nekoserver/runtime/bin/nekoserver-runtime", "weekly"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut ready = [0u8; 5];
        child
            .stdout
            .as_mut()
            .unwrap()
            .read_exact(&mut ready)
            .unwrap();
        let named = holder(&path);
        let waited = lock_wait(&path, Duration::from_millis(20))
            .unwrap_err()
            .to_string();
        drop(child.stdin.take());
        child.wait().unwrap();
        assert_eq!(named, "the weekly USB copy");
        assert!(
            waited.contains("didn't start: the weekly USB copy was still running"),
            "{waited}"
        );
        // Something else in the lock's place is said as that, and not waited for.
        let folder = root.join("folder.lock");
        fs::create_dir(&folder).unwrap();
        let odd = lock_wait(&folder, Duration::from_secs(60)).unwrap_err();
        assert!(!busy(&odd), "{odd}");
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn scheduled_jobs_wait_for_the_lock_then_proceed() {
        let path = crate::testkit::temp_dir().join(format!("neko-lock-{}", std::process::id()));
        let held = lock(&path).unwrap();
        // Busy: the plain lock fails at once; the waiting lock gives up after its budget.
        assert!(lock(&path).is_err());
        let start = Instant::now();
        assert!(lock_wait(&path, Duration::from_secs(1)).is_err());
        assert!(start.elapsed() >= Duration::from_secs(1));
        // Released while waiting: the waiter gets it.
        let releaser = thread::spawn(move || {
            thread::sleep(Duration::from_millis(300));
            drop(held);
        });
        let got = lock_wait(&path, Duration::from_secs(60));
        releaser.join().unwrap();
        assert!(got.is_ok());
        drop(got);
        fs::remove_file(path).unwrap();
    }
    #[test]
    fn a_job_that_finds_setup_holding_the_shared_lock_is_postponed_not_failed() {
        use std::os::unix::fs::MetadataExt;
        let root = scratch("setup-holds");
        let (shared, setup) = (root.join("recovery.lock"), root.join("setup.lock"));
        let line = |pid: u32, file: &Path| {
            let m = fs::metadata(file).unwrap();
            format!(
                "1: FLOCK  ADVISORY  WRITE {pid} {:02x}:{:02x}:{} 0 EOF",
                libc::major(m.dev()),
                libc::minor(m.dev()),
                m.ino()
            )
        };
        let held = lock(&shared).unwrap();
        // The kernel's list names this process as the holder; a waiter ("->") does not count.
        let me = std::process::id();
        let waiting = format!("1: -> {}", &line(7, &shared)[3..]);
        let meta = fs::metadata(&shared).unwrap();
        assert_eq!(
            lock_holders(&format!("{}\n{waiting}", line(me, &shared)), meta.ino()),
            vec![me]
        );
        // Btrfs: /proc/locks shows the filesystem's device (00:5b), stat() the
        // subvolume's (00:64). The holder is still found.
        let btrfs = format!("1: FLOCK  ADVISORY  WRITE {me} 00:5b:{} 0 EOF", meta.ino());
        assert_eq!(lock_holders(&btrfs, meta.ino()), vec![me]);
        assert!(lock_holders(&btrfs, meta.ino() + 1).is_empty());
        // ... and confirmed through this process's own open file and the kernel's list
        // of locks on it, not through the device number.
        assert!(holds_lock_on(me, meta.dev(), meta.ino()));
        // A file of this test's own that nothing locks (never "inode + 1": another test of
        // this process may hold a lock on the file that got that inode).
        let unlocked = root.join("unlocked");
        fs::write(&unlocked, b"").unwrap();
        let open = File::open(&unlocked).unwrap();
        let free = fs::metadata(&unlocked).unwrap();
        assert!(!holds_lock_on(me, free.dev(), free.ino()));
        drop(open);
        let short = Duration::from_millis(50);
        // Another job (no setup lock open) still holds it after the wait: a failure.
        fs::write(&setup, b"").unwrap();
        let other = shared_lock_wait_with(&shared, &setup, short, short).unwrap_err();
        assert!(!postponed(&other) && waited_out(&other), "{other}");
        // Setup holds it (the holder has setup's own lock open, as install.sh's programs do).
        let setup_open = File::open(&setup).unwrap();
        let waited =
            shared_lock_wait_with(&shared, &setup, Duration::from_secs(60), short).unwrap_err();
        assert!(postponed(&waited), "{waited}");
        drop(setup_open);
        drop(held);
        // Let go: taken, waiting out a test beside this one whose child, forked a moment
        // ago, still has the descriptor until it runs its program.
        assert!(shared_lock_wait_with(&shared, &setup, Duration::from_secs(5), short).is_ok());
        let _ = fs::remove_dir_all(root);
    }
    /// The nightly jobs give way to a change on the Drives page (an upgrade, a drive move)
    /// that holds the operation lock, and are postponed, not failed; one started by the
    /// holder itself is not held up, and a wait that looks at no operation lock
    /// (drive-return) takes the lock as usual.
    #[test]
    fn a_nightly_job_gives_way_to_a_drives_job_and_is_postponed_not_failed() {
        // No program is started and no operation lock is taken here (the check is given):
        // a child forked by this test would hold other tests' locks for a moment.
        let root = scratch("t1-22");
        let (shared, setup) = (root.join("recovery.lock"), root.join("setup.lock"));
        fs::write(&setup, b"").unwrap();
        let short = Duration::from_millis(50);
        // Another test may fork while it holds a lock of its own: a holder that is not a
        // Drives job is waited for (up to `patient`), never taken as the answer.
        let patient = Duration::from_secs(5);
        drop(lock_wait_giving_way(&shared, &setup, &|| false, patient, short).unwrap());
        let gave = lock_wait_giving_way(&shared, &setup, &|| true, Duration::from_secs(60), short)
            .unwrap_err();
        assert!(postponed(&gave), "{gave}");
        assert!(postponed(&gave.reworded("Reworded")), "told by its kind");
        assert!(
            !postponed(&Error::new(POSTPONED_FOR_WORK)),
            "not by its words"
        );
        assert!(gave.to_string().starts_with(POSTPONED_FOR_WORK), "{gave}");
        // The same when the work holds the backups' lock as well.
        let held = lock(&shared).unwrap();
        let gave = lock_wait_giving_way(&shared, &setup, &|| true, Duration::from_secs(60), short)
            .unwrap_err();
        assert!(gave.to_string().starts_with(POSTPONED_FOR_WORK), "{gave}");
        drop(held);
        assert!(
            lock_wait_giving_way(&shared, &setup, &|| false, patient, short).is_ok(),
            "the backups' lock was let go again"
        );
        // Who holds the operation lock, from the kernel's list: this process and those that
        // started it never count, a waiter ("->") never does, and a holder counts only when
        // confirmed through its own open file.
        let me = std::process::id();
        let mine = lineage(me);
        assert!(mine.contains(&me));
        let line = |pid: u32| format!("1: FLOCK  ADVISORY  WRITE {pid} 00:1a:77 0 EOF");
        let other = 999_999;
        assert!(!mine.contains(&other));
        assert!(held_elsewhere(&line(other), 77, &mine, &|_| true));
        assert!(
            !held_elsewhere(&line(me), 77, &mine, &|_| true),
            "this process"
        );
        if let Some(parent) = mine.get(1) {
            assert!(
                !held_elsewhere(&line(*parent), 77, &mine, &|_| true),
                "its parent"
            );
        }
        assert!(
            !held_elsewhere(&line(other), 78, &mine, &|_| true),
            "another file"
        );
        assert!(
            !held_elsewhere(&line(other), 77, &mine, &|_| false),
            "not confirmed"
        );
        let waiting = format!("1: -> FLOCK  ADVISORY  WRITE {other} 00:1a:77 0 EOF");
        assert!(!held_elsewhere(&waiting, 77, &mine, &|_| true), "a waiter");
        let _ = fs::remove_dir_all(root);
    }
    /// A running setup is told by its own lock being held, nothing else (drive-return
    /// leaves the apps to it then), found through the descriptor that holds it, as
    /// /proc/locks leaves out a lock whose owner (install.sh's flock command) is gone.
    #[test]
    fn a_running_setup_is_recognised_by_its_lock_alone() {
        let setup = scratch("setup-running").join("setup.lock");
        let setup_held = |path: &Path| setup_held(path, true);
        assert!(!setup_held(&setup), "no lock file yet");
        fs::write(&setup, b"").unwrap();
        assert!(!setup_held(&setup), "a lock file nobody holds");
        let held = lock(&setup).unwrap();
        assert!(setup_held(&setup));
        // The same lock taken by a child that exits at once (flock -n 9 in install.sh):
        // the descriptor, inherited by this process's shell, still holds it. The sleep
        // replaces the shell (exec), so killing that one process lets the lock go: a
        // sleep forked by the shell would keep the descriptor, and the lock, after it.
        drop(held);
        crate::testkit::until_free(&setup);
        assert!(!setup_held(&setup));
        let shell = std::process::Command::new("sh")
            .arg("-c")
            .arg(format!(
                "exec 9>>'{}'; flock -n 9 || exit 9; exec sleep 30",
                setup.display()
            ))
            .spawn()
            .unwrap();
        let waited = Instant::now();
        while !setup_held(&setup) && waited.elapsed() < Duration::from_secs(5) {
            thread::sleep(Duration::from_millis(50));
        }
        assert!(setup_held(&setup), "held through an inherited descriptor");
        let mut shell = shell;
        shell.kill().unwrap();
        shell.wait().unwrap();
        assert!(!setup_held(&setup));
    }
    /// The control service may not look at root's open files: it tries setup's lock. A
    /// holder made undumpable hides its open files from this process, as root's setup
    /// hides them from the control service.
    #[test]
    fn a_service_that_may_not_look_tries_setups_lock() {
        let setup = scratch("setup-tried").join("setup.lock");
        assert!(!setup_held(&setup, false), "no lock file yet");
        fs::write(&setup, b"").unwrap();
        assert!(!setup_held(&setup, false), "a lock file nobody holds");
        let mut hidden = std::process::Command::new("python3")
            .arg("-c")
            .arg(
                "import ctypes, fcntl, sys, time\n\
                 ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)\n\
                 f = open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); time.sleep(30)",
            )
            .arg(&setup)
            .spawn()
            .unwrap();
        let waited = Instant::now();
        while !setup_held(&setup, false) && waited.elapsed() < Duration::from_secs(5) {
            thread::sleep(Duration::from_millis(50));
        }
        assert!(
            setup_held(&setup, false),
            "held by a process it may not look at"
        );
        hidden.kill().unwrap();
        hidden.wait().unwrap();
        assert!(!setup_held(&setup, false));
        let source = include_str!("common.rs");
        assert!(source.contains(
            r#"setup_held(Path::new(*SETUP_LOCK), fs::read_link("/proc/1/exe").is_ok())"#
        ));
    }
    /// Setup holding the lock on a real filesystem: the folder in NEKO_LOCKDIR (a Btrfs
    /// subvolume, say; skipped without it). This process holds the shared lock there and
    /// has setup's own lock open, as setup does: a waiting job is postponed, not failed.
    #[test]
    fn setup_holding_the_lock_is_recognised_on_the_filesystem_in_neko_lockdir() {
        let Some(dir) = std::env::var_os("NEKO_LOCKDIR") else {
            return;
        };
        let shared = PathBuf::from(dir).join("recovery.lock");
        let setup = scratch("lockdir-setup").join("setup.lock");
        fs::write(&setup, b"").unwrap();
        let _setup_open = File::open(&setup).unwrap();
        let _held = lock(&shared).unwrap();
        assert!(held_by(&shared, &setup), "{}", shared.display());
        let short = Duration::from_millis(50);
        let waited = shared_lock_wait_with(&shared, &setup, Duration::from_secs(60), short);
        assert!(postponed(&waited.unwrap_err()));
    }
    /// On an SSD turned read-only the jobs' lock file can't be made; that is not another
    /// job, so it fails at once instead of waiting hours. Only a lock another job holds is
    /// waited for.
    #[test]
    fn a_lock_that_cannot_be_made_is_not_waited_for() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-lock-made-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        fs::write(root.join("file"), b"").unwrap();
        let path = root.join("file/recovery.lock"); // its folder can't be made: ENOTDIR
        let start = Instant::now();
        let long = Duration::from_secs(60);
        for result in [
            lock_wait(&path, long),
            shared_lock_wait_with(&path, &root.join("setup.lock"), long, long),
        ] {
            let error = result.unwrap_err();
            let said = error.to_string();
            assert!(!busy(&error), "{said}");
            assert!(!said.contains("was still running"), "{said}");
        }
        assert!(start.elapsed() < Duration::from_secs(5));
        let _ = fs::remove_dir_all(&root);
    }
}
