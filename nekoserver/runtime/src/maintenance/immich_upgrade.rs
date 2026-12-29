//! The update of Immich to a new major version that also needs a newer PostgreSQL (Immich 4:
//! PostgreSQL 14 to 19). It is never installed by itself: the owner chooses it on the
//! Updates page, or approves it in the settings.
//!
//! It is the ordinary update of one app (maintenance.rs `transaction`: a snapshot, the new
//! version, its checks, then kept or undone) with more care around the photo database, since
//! the earlier Immich cannot read the upgraded one:
//! - before anything stops, a second copy of the database, kept for COPY_DAYS days
//! - before anything changes, the snapshot's database started and read in a test
//! - the upgrade itself, by the image Immich publishes for it, which sees the database's
//!   folder and nothing else
//! - the family's photo files compared before and after
//!
//! Up to the test nothing has changed; after it, any failure is undone from the snapshot. A
//! try that failed is not repeated: it waits until the owner chooses it again.
use super::{
    candidate_file, compose, database_probe, docker, docker_within, drive_space, image_bytes,
    image_id, immich_env, immich_major, immich_new_files, immich_releases, load, night_was_over,
    note_found, pull_image, pull_images, quarantined, rehearsal, release_fetch, release_files,
    reserve_for, reserve_setting, rolled_back, roots, save_candidate, save_journal, size,
    source_model, space_checks, space_needed, string, valid_model, version_of, volumes_ours,
    ARCHIVE_LIMIT, JOURNAL,
};
use crate::common::{self, Error, Result};
use crate::words::{filled, sentences, Technical};
use crate::{backup, updates};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    os::unix::{ffi::OsStrExt, fs::MetadataExt},
    path::{Path, PathBuf},
};

const APP: &str = "immich";
const DATABASE: &str = "appdata/immich/postgres";
const GIB: u64 = 1 << 30;

/// The newest Immich major NekoServer is made for (shared.json "immich_major").
fn supported() -> u64 {
    common::SHARED["immich_major"]["supported"]
        .as_u64()
        .unwrap_or(0)
}

/* ---------- which version ---------- */

/// What the new version's database needs: the image that upgrades it (by its ID once
/// downloaded), and the PostgreSQL majors it goes from and to.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct DatabaseUpgrade {
    image: String,
    from: u64,
    to: u64,
}
/// Beside a found version's settings: its database upgrade.
const UPGRADE_FILE: &str = "upgrade.json";
impl DatabaseUpgrade {
    /// The upgrade from the PostgreSQL that made the database on this server to that of the
    /// new version's database image, or None when they are the same major.
    fn needed(data: &Path, image: &str) -> Result<Option<DatabaseUpgrade>> {
        let from = postgres_major(&data.join(DATABASE)).ok_or_else(|| {
            Error::new("NekoServer couldn't read which PostgreSQL version made Immich's database")
        })?;
        let (to, tool) = upgrade_image(image).ok_or_else(|| {
            Error::new("Immich's new settings file names a database NekoServer doesn't know")
        })?;
        if from > to {
            return Err(Error::new(
                "Immich's database is newer than the one its new version uses",
            ));
        }
        Ok((from < to).then_some(DatabaseUpgrade {
            image: tool,
            from,
            to,
        }))
    }
    fn save(&self, folder: &Path) -> Result<()> {
        common::directory(folder, 0o700)?;
        common::atomic_json(
            &folder.join(UPGRADE_FILE),
            &json!({"image": self.image, "from": self.from, "to": self.to}),
        )
    }
    /// The upgrade saved beside a found version, or None when it needs none.
    pub(super) fn saved(folder: &Path) -> Option<DatabaseUpgrade> {
        let saved = common::json(&folder.join(UPGRADE_FILE), 4_000);
        Some(DatabaseUpgrade {
            image: saved["image"].as_str()?.to_string(),
            from: saved["from"].as_u64()?,
            to: saved["to"].as_u64()?,
        })
    }
}
/// The upgrade image saved in a found version's folder, for the clean-up of images.
pub(crate) fn saved_image(folder: &Path) -> Option<String> {
    DatabaseUpgrade::saved(folder).map(|upgrade| upgrade.image)
}
/// The PostgreSQL major that made the database in `folder`. Up to 17 its files are in the
/// folder itself; from 18 in a folder named after the major.
fn postgres_major(folder: &Path) -> Option<u64> {
    let made_by = |folder: &Path| -> Option<u64> {
        let version = fs::read_to_string(folder.join("PG_VERSION")).ok()?;
        version.trim().parse().ok()
    };
    made_by(folder).or_else(|| {
        fs::read_dir(folder)
            .ok()?
            .flatten()
            .filter(|entry| entry.file_name().to_string_lossy().parse::<u64>().is_ok())
            .filter_map(|entry| made_by(&entry.path()))
            .max()
    })
}
/// The PostgreSQL major of Immich's database image, and the image Immich publishes beside it
/// that upgrades an older database: the same tag with "-upgrade".
fn upgrade_image(image: &str) -> Option<(u64, String)> {
    let known = regex::Regex::new(
        r"^(ghcr\.io/immich-app/postgres:([0-9]+)-[A-Za-z0-9._-]+)(@sha256:[0-9a-f]{64})?$",
    )
    .unwrap();
    let parts = known.captures(image)?;
    Some((parts[2].parse().ok()?, format!("{}-upgrade", &parts[1])))
}
/// The newest fix release of Immich `major`, or None while it has none: v4.0.0 waits for
/// v4.0.1. Setup's new install waits the same way (photos.py newest_fix_release).
fn newest_fix_release(major: u64, ask: &dyn Fn(&str) -> Result<String>) -> Result<Option<String>> {
    Ok(immich_releases(major, ask)?
        .into_iter()
        .filter(|(version, _)| version[2] > 0)
        .max()
        .map(|(_, tag)| tag))
}
/// The daily check's look for the next Immich major: its newest fix release downloaded and
/// noted in `pending`, with the room and the time its update needs, for the owner to choose.
pub(super) fn look(
    cfg: &Value,
    (data, media): (&Path, &Path),
    work: &Path,
    pending: &mut Value,
) -> Result<()> {
    say_unsupported(cfg);
    let env = immich_env(data)?;
    let Some(installed) = release_files::release_of(&env).and_then(immich_major) else {
        return Ok(());
    };
    let next = installed + 1;
    if next > supported() {
        return Ok(());
    }
    let Some(tag) = newest_fix_release(next, &release_fetch)? else {
        return Ok(());
    };
    let files = immich_new_files(data, &env, &tag, work)?;
    let mut model = source_model(&files, APP)?;
    valid_model(&model, APP, data, media, cfg)?;
    volumes_ours(APP, &model)?;
    let image = string(&model["services"]["database"], "image")?;
    let upgrade = DatabaseUpgrade::needed(data, image)?;
    pull_images(data, &mut model)?;
    let sig = updates::signature(&model);
    let upgrades_database = upgrade.is_some();
    if let Some(mut upgrade) = upgrade {
        upgrade.image = pull_image(data, &upgrade.image)?;
        upgrade.save(&updates::candidate_folder(data, APP, &sig))?;
    }
    save_candidate(data, APP, &sig, &model, Some(&files), Some(&tag), None)?;
    let version = version_of(APP, &model, Some(&tag), None);
    let settle = updates::settle_days(cfg);
    note_found(data, pending, APP, (&sig, &version), settle)?;
    if upgrades_database {
        updates::note_needs(pending, APP, &sig, needs(cfg, data, media)?);
    }
    Ok(())
}
/// The major the settings approve ("immich_major_update" under "maintenance"), or its exact
/// release.
fn wanted(cfg: &Value) -> &str {
    cfg["maintenance"]["immich_major_update"]
        .as_str()
        .unwrap_or("")
        .trim()
}
/// Said in the check's log when the settings approve a major NekoServer is not made for.
fn say_unsupported(cfg: &Value) {
    let (wanted, supported) = (wanted(cfg), supported());
    let Some(major) = immich_major(wanted).filter(|major| *major > supported) else {
        return;
    };
    println!("{}", filled(
        "NekoServer doesn't support Immich {major} yet, although \"immich_major_update\" under \"maintenance\" is \"{wanted}\". The newest it installs is Immich {supported}. A later NekoServer release that supports Immich {major} can install it.",
        &[
            ("major", &major),
            ("wanted", &Technical(wanted)),
            ("supported", &supported),
        ],
    ));
}
/// The versions chosen for the update night (updates.rs `approved`), with the Immich major
/// the settings approve (`wanted`): once it has waited like any version, and only until a try
/// of it has failed.
pub(crate) fn choices(cfg: &Value, data: &Path, now: f64) -> Value {
    let mut chosen = updates::approved(data);
    let wanted = wanted(cfg);
    if wanted.is_empty() || chosen["apps"][APP].is_string() {
        return chosen;
    }
    let pending = updates::pending(data);
    let failed = failed_version(data);
    let approved = pending["apps"][APP]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|found| updates::major_jump(&pending, APP, found))
        .filter(|found| updates::settled(found, updates::settle_days(cfg), now))
        .find(|found| {
            let version = found["version"].as_str().unwrap_or("");
            approves(wanted, version)
                && failed.as_deref().and_then(immich_major) != immich_major(version)
        });
    if let Some(found) = approved {
        chosen["apps"][APP] = found["sig"].clone();
    }
    chosen
}
/// The settings approve a new Immich major by its name ("v4") or its exact release
/// ("v4.0.1"). The name keeps working when a fix release comes out before the night.
fn approves(wanted: &str, version: &str) -> bool {
    let major = immich_major(version).map(|major| format!("v{major}"));
    wanted == version || major.as_deref() == Some(wanted)
}

/* ---------- room and time ---------- */

/// Room for what the new Immich puts in its cache folder in its first days.
const CACHE_ROOM: u64 = 2 * GIB;
/// The room this update needs beyond an ordinary one, for app data of `app` bytes: on the
/// apps drive the upgraded database beside the earlier one, on the media drive the second
/// copy of the database and the snapshot unpacked for its test.
pub(super) fn extra_room(app: u64) -> (u64, u64) {
    (app.saturating_add(CACHE_ROOM), app.saturating_mul(2))
}
/// How long the photos are unavailable: the steps that always take about as long, and the
/// copying, testing and upgrading of the database.
const FIXED_MINUTES: u64 = 10;
const MINUTES_PER_GIB: u64 = 3;
fn minutes(app: u64) -> u64 {
    FIXED_MINUTES + app.div_ceil(GIB).saturating_mul(MINUTES_PER_GIB)
}
/// What the update needs, measured now, for the Updates page: the minutes the photos are
/// unavailable, and for each drive the room needed and free, in bytes.
fn needs(cfg: &Value, data: &Path, media: &Path) -> Result<Value> {
    let names = [APP.to_string()];
    let app = size(data, &roots(&names).0)?;
    let (ssd, hdd) = space_needed(app, 0, image_bytes(&names)?, false);
    let (more_ssd, more_hdd) = extra_room(app);
    let one = common::same_filesystem(data, media);
    let drives = space_checks(
        one,
        (data, ssd.saturating_add(more_ssd)),
        (media, hdd.saturating_add(more_hdd)),
    )
    .into_iter()
    .map(|(root, needed, _)| {
        let (free, drive) = drive_space(root)?;
        let needed = needed.saturating_add(reserve_for(reserve_setting(cfg), drive));
        let id = match (one, root == data) {
            (true, _) => "both",
            (false, true) => "data",
            (false, false) => "media",
        };
        Ok(json!({"drive": id, "needed": needed, "free": free}))
    })
    .collect::<Result<Vec<Value>>>()?;
    Ok(json!({"minutes": minutes(app), "drives": drives}))
}

/* ---------- what the Updates page shows ---------- */

/// This update's own record: the step it is at, then how it ended and why.
const RECORD: &str = "immich-major.json";
const RECORD_FORMAT: &str = "neko-immich-major-v1";
const RUNNING: &str = "running";
/// How it ended: installed; undone from the snapshot; stopped before anything changed; or
/// failed with the way back failing too.
const INSTALLED: &str = "installed";
const UNDONE: &str = "undone";
const STOPPED: &str = "stopped";
const BROKEN: &str = "broken";
const CUT_OFF: &str = "The server or the update was stopped before it was done";

fn record_path(data: &Path) -> PathBuf {
    data.join(updates::FOLDER).join(RECORD)
}
fn record(data: &Path) -> Value {
    let saved = common::json(&record_path(data), 16_000);
    if saved["format"] == RECORD_FORMAT {
        saved
    } else {
        Value::Null
    }
}
/// Best effort: the page is told less when it can't be written, and the update goes on.
fn save_record(data: &Path, state: &str, version: &str, more: &[(&str, Value)]) {
    let mut saved =
        json!({"format": RECORD_FORMAT, "state": state, "version": version, "at": common::now()});
    for (key, value) in more {
        saved[*key] = value.clone();
    }
    let written = common::directory(&data.join(updates::FOLDER), 0o700)
        .and_then(|()| common::atomic_json(&record_path(data), &saved));
    if let Err(e) = written {
        println!(
            "{}",
            filled(
                "NekoServer couldn't save how far the Immich update is: {error}",
                &[("error", &e)]
            )
        );
    }
}
/// The record as the dashboard may show it.
pub(crate) fn for_dashboard(data: &Path) -> Value {
    let saved = record(data);
    if saved.is_null() {
        return Value::Null;
    }
    json!({
        "state": saved["state"],
        "version": saved["version"],
        "at": saved["at"],
        "step": saved["step"],
        "files": saved["files"],
        "photos_same": saved["photos_same"],
        "reason": common::sanitize(saved["reason"].as_str().unwrap_or("")),
    })
}
/// The version whose last try failed, which the settings alone do not try again.
fn failed_version(data: &Path) -> Option<String> {
    let saved = record(data);
    let failed = [UNDONE, STOPPED, BROKEN].contains(&saved["state"].as_str()?);
    failed.then(|| saved["version"].as_str().map(str::to_string))?
}
/// The steps the page shows. Its words for each are in dashboard/app.js.
#[derive(Clone, Copy)]
pub(super) enum Step {
    Copy,
    Test,
    Upgrade,
    Start,
    Check,
    Photos,
}
impl Step {
    /// The step's id in the record, and its words in a failed run's report.
    fn said(self) -> (&'static str, &'static str) {
        match self {
            Step::Copy => ("copy", "copying the photo database"),
            Step::Test => ("test", "testing the copy of the photo database"),
            Step::Upgrade => ("upgrade", "upgrading the photo database"),
            Step::Start => ("start", "starting the new Immich"),
            Step::Check => ("check", "checking that the new Immich works"),
            Step::Photos => ("photos", "checking that every photo file is there"),
        }
    }
}

/* ---------- the photo files ---------- */

/// The folders of Immich's library that hold the family's own files. What is in its other
/// folders Immich makes again.
const FAMILY_FOLDERS: [&str; 3] = ["upload", "library", "profile"];
/// The file in each folder that Immich writes the time into at every start.
const IMMICH_MARKER: &str = ".immich";
/// The family's files at one moment: how many, their total size, and one checksum of every
/// name, size and change time. Their names stay out of it.
#[derive(Clone, Debug, PartialEq)]
struct Photos {
    files: u64,
    bytes: u64,
    list: String,
}
impl Photos {
    fn of(library: &Path) -> Result<Photos> {
        if !library.is_dir() {
            return Err(Error::new(
                "Immich's photo folder is not there. Check that its drive is connected",
            ));
        }
        let mut photos = Photos {
            files: 0,
            bytes: 0,
            list: String::new(),
        };
        let mut list = Sha256::new();
        for name in FAMILY_FOLDERS {
            let folder = library.join(name);
            if folder.is_dir() {
                photos.add(library, &folder, &mut list)?;
            }
        }
        photos.list = format!("{:x}", list.finalize());
        Ok(photos)
    }
    /// Every file below `folder`, in the order of their names.
    fn add(&mut self, library: &Path, folder: &Path, list: &mut Sha256) -> Result<()> {
        let mut entries = fs::read_dir(folder)
            .map_err(|e| common::at(e, folder))?
            .collect::<std::io::Result<Vec<_>>>()?;
        entries.sort_by_key(fs::DirEntry::file_name);
        for entry in entries {
            let path = entry.path();
            let about = fs::symlink_metadata(&path).map_err(|e| common::at(e, &path))?;
            if about.is_dir() {
                self.add(library, &path, list)?;
            } else if entry.file_name() != IMMICH_MARKER {
                let name = path.strip_prefix(library).unwrap_or(&path);
                list.update(name.as_os_str().as_bytes());
                list.update([0u8]);
                list.update(about.len().to_le_bytes());
                list.update(about.mtime().to_le_bytes());
                list.update(about.mtime_nsec().to_le_bytes());
                self.files += 1;
                self.bytes = self.bytes.saturating_add(about.len());
            }
        }
        Ok(())
    }
    fn saved(&self) -> Value {
        json!({"files": self.files, "bytes": self.bytes, "list": self.list})
    }
    fn from_saved(saved: &Value) -> Option<Photos> {
        Some(Photos {
            files: saved["files"].as_u64()?,
            bytes: saved["bytes"].as_u64()?,
            list: saved["list"].as_str()?.to_string(),
        })
    }
    /// Refused when the library is not exactly as it was then.
    fn unchanged(&self, library: &Path) -> Result<()> {
        let now = Photos::of(library)?;
        if now == *self {
            return Ok(());
        }
        Err(Error::new(&filled(
            "Some photo files changed during the update: there were {before} files, and now there are {after}",
            &[("before", &self.files), ("after", &now.files)],
        )))
    }
}

/* ---------- the second copy of the database ---------- */

/// Where the second copy is kept on the media drive, and for how long.
const COPIES: &str = "backups/immich-before-upgrade";
const COPY_DAYS: f64 = 30.0;
const DAY_SECONDS: f64 = 86_400.0;
/// The copies in `folder` that `old` picks by their name, removed with their notes.
fn remove_copies(folder: &Path, old: &dyn Fn(&str) -> bool) -> Result<()> {
    if !folder.is_dir() {
        return Ok(());
    }
    for entry in fs::read_dir(common::safe(folder)?)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        if entry.file_type()?.is_file() && backup::is_dump(APP, &name) && old(&name) {
            fs::remove_file(entry.path())?;
            let note = folder.join(format!("{name}.json"));
            if note.is_file() {
                fs::remove_file(note)?;
            }
        }
    }
    Ok(())
}
/// The daily check removes a second copy once it is COPY_DAYS days old. One it can't remove
/// is said, and never stops the check.
pub(super) fn drop_old_copies(media: &Path, now: f64) {
    let folder = media.join(COPIES);
    let old = |name: &str| now - backup::dump_time(name) > COPY_DAYS * DAY_SECONDS;
    if let Err(e) = remove_copies(&folder, &old) {
        println!("{}", filled(
            "NekoServer couldn't delete an old copy of the photo database in {folder}: {error}. The next check tries again.",
            &[("folder", &Technical(folder.display())), ("error", &e)],
        ));
    }
}

/* ---------- the upgrade ---------- */

const CONTAINER: &str = "neko-immich-database-upgrade";
/// Where the upgrade image looks for the database, as Immich's own Compose file binds it.
const DATABASE_TARGET: &str = "/var/lib/postgresql/data";
/// The journal's key for what this update must finish or undo after it was cut off.
const JOURNAL_KEY: &str = "immich_upgrade";
/// The folder the upgrade image moves the earlier database into, beside the new one.
fn earlier_database(data: &Path, from: u64) -> PathBuf {
    data.join(DATABASE).join(format!("{from}.bak"))
}
/// The upgrade's container gone, so nothing writes to the database any more.
fn remove_container() -> Result<()> {
    let filter = format!("name={CONTAINER}");
    for id in docker(&["ps", "-aq", "--filter", &filter])?.split_whitespace() {
        // One that ends by itself removes itself: what counts is that none still runs.
        let _ = docker(&["rm", "-f", id]);
    }
    if docker(&["ps", "-q", "--filter", &filter])?
        .trim()
        .is_empty()
    {
        return Ok(());
    }
    Err(Error::new(
        "The upgrade of the photo database is still running, and Docker couldn't stop it",
    ))
}
/// One try of this update, as `transaction` takes it from step to step.
pub(super) struct Upgrade<'a> {
    pub(super) cfg: &'a Value,
    pub(super) data: &'a Path,
    pub(super) media: &'a Path,
    pub(super) snapshot: &'a Path,
    pub(super) work: &'a Path,
    pub(super) sig: &'a str,
    pub(super) version: &'a str,
    pub(super) database: &'a DatabaseUpgrade,
}
impl Upgrade<'_> {
    pub(super) fn step(&self, step: Step) {
        let (id, words) = step.said();
        common::stage(words);
        let more = [("step", json!(id)), ("sig", json!(self.sig))];
        save_record(self.data, RUNNING, self.version, &more);
    }
    /// While Immich still runs: what the upgrade needs is there, and the second copy of the
    /// database is made.
    pub(super) fn before_stop(&self) -> Result<()> {
        self.step(Step::Copy);
        self.ready()?;
        let settings = self.data.join("compose/immich");
        let (file, env) = (settings.join("compose.yaml"), settings.join(".env"));
        let folder = self.media.join(COPIES);
        let copy = backup::database_of(APP, &file, &env, &folder, true)?
            .ok_or_else(|| Error::new("The second copy of the photo database is missing"))?;
        backup::describe_dump(&copy, &env)?;
        // Only the newest try's copy stays.
        let made = copy.file_name().unwrap_or_default().to_string_lossy();
        remove_copies(&folder, &|name| name != made)
    }
    fn ready(&self) -> Result<()> {
        release_files::cache_place_free(self.data)?;
        if postgres_major(&self.data.join(DATABASE)) != Some(self.database.from) {
            return Err(Error::new(
                "Immich's database changed since this version was found. Check for updates again on the Updates page",
            ));
        }
        let earlier = earlier_database(self.data, self.database.from);
        if earlier.exists() {
            return Err(Error::new(&filled(
                "The folder {folder} is left from an earlier database upgrade. Move it somewhere else, then try again",
                &[("folder", &Technical(earlier.display()))],
            )));
        }
        if !image_id(&self.database.image)
            || docker(&["image", "inspect", &self.database.image]).is_err()
        {
            return Err(Error::new(
                "The program that upgrades the photo database is not on this server any more. Check for updates again on the Updates page",
            ));
        }
        remove_container()
    }
    /// Once Immich has stopped, so no phone adds a photo in between: how the photo files are
    /// now, noted in the journal for the check afterwards.
    pub(super) fn after_stop(&self) -> Result<()> {
        let photos = Photos::of(&common::photo_library(self.cfg)?)?;
        let mut journal = load(Path::new(*JOURNAL))?;
        journal[JOURNAL_KEY] = json!({
            "version": self.version,
            "from": self.database.from,
            "photos": photos.saved(),
        });
        save_journal(&journal)
    }
    /// The last step before anything changes: the snapshot's database starts and holds
    /// Immich's tables.
    pub(super) fn prove_snapshot(&self, models: &Value) -> Result<()> {
        self.step(Step::Test);
        rehearsal(self.snapshot, self.cfg, models, self.snapshot)
    }
    /// The database upgraded, then started with the new version's own image and read.
    pub(super) fn upgrade_database(&self, model: &Value, wait: u64) -> Result<()> {
        self.step(Step::Upgrade);
        self.run_upgrade(&model["services"]["database"]["environment"])?;
        let file = candidate_file(self.snapshot, APP, false);
        common::atomic_json(&file, &quarantined(model, APP)?)?;
        let project = format!("neko-{APP}");
        compose(
            &file,
            &project,
            &["up", "-d", "--pull", "never", "database"],
        )?;
        database_probe(&file, &project, APP, "asset", wait, self.work)?;
        self.step(Step::Start);
        Ok(())
    }
    /// The upgrade image, run once: it sees the database's folder only, and no network.
    /// Asked for PostgreSQL's version, it upgrades the database first, then says it and ends.
    fn run_upgrade(&self, environment: &Value) -> Result<()> {
        let env = self.work.join("upgrade.env");
        common::atomic(&env, upgrade_env(environment)?.as_bytes(), 0o600)?;
        let folder = self.data.join(DATABASE);
        let ran = docker_within(
            &[
                "run",
                "--rm",
                "--name",
                CONTAINER,
                "--pull",
                "never",
                "--network",
                "none",
                "--security-opt",
                "no-new-privileges",
                "--env-file",
                &env.to_string_lossy(),
                "--mount",
                &format!(
                    "type=bind,source={},target={DATABASE_TARGET}",
                    folder.display()
                ),
                &self.database.image,
                "postgres",
                "--version",
            ],
            ARCHIVE_LIMIT,
        );
        let _ = fs::remove_file(&env);
        if ran.is_err() {
            let error = common::last_stderr();
            remove_container()?;
            return Err(Error::new(&filled(
                "The photo database could not be upgraded ({error})",
                &[("error", &Technical(error))],
            )));
        }
        self.upgraded(&folder)
    }
    /// The database on the drive is the new one, and the earlier one was set aside whole
    /// (its PG_VERSION is moved last).
    fn upgraded(&self, folder: &Path) -> Result<()> {
        let (from, to) = (self.database.from, self.database.to);
        let new = postgres_major(&folder.join(to.to_string())) == Some(to);
        let earlier = postgres_major(&earlier_database(self.data, from)) == Some(from);
        if new && earlier {
            return Ok(());
        }
        Err(Error::new(
            "The photo database is not complete after its upgrade",
        ))
    }
    /// Before the update is kept: every photo file as it was before it.
    pub(super) fn photos_unchanged(&self) -> Result<()> {
        self.step(Step::Photos);
        let journal = load(Path::new(*JOURNAL))?;
        let before = Photos::from_saved(&journal[JOURNAL_KEY]["photos"]).ok_or_else(|| {
            Error::new("NekoServer's note of the photo files before the update is missing")
        })?;
        before.unchanged(&common::photo_library(self.cfg)?)
    }
}
/// The database's own settings as `docker run --env-file` reads them.
fn upgrade_env(environment: &Value) -> Result<String> {
    ["POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"]
        .iter()
        // `docker compose config` writes a "$" in a value as "$$".
        .map(|key| {
            Ok(format!(
                "{key}={}\n",
                string(environment, key)?.replace("$$", "$")
            ))
        })
        .collect()
}

/* ---------- how it ended ---------- */

/// The update is kept: the earlier database, which the upgrade set aside, is removed (the
/// snapshot and the second copy hold it), and the page says the photos were checked.
/// `journal`: the run's, also one finished after it was cut off.
pub(super) fn finish(data: &Path, journal: &Value) {
    let ours = &journal[JOURNAL_KEY];
    let (Some(version), Some(from)) = (ours["version"].as_str(), ours["from"].as_u64()) else {
        return;
    };
    let earlier = earlier_database(data, from);
    if postgres_major(&earlier) == Some(from) {
        if let Err(e) = common::safe(&earlier).and_then(|folder| Ok(fs::remove_dir_all(folder)?)) {
            println!("{}", filled(
                "NekoServer couldn't delete the earlier photo database in {folder}: {error}. You can delete that folder.",
                &[("folder", &Technical(earlier.display())), ("error", &e)],
            ));
        }
    }
    let files = ours["photos"]["files"].clone();
    save_record(data, INSTALLED, version, &[("files", files)]);
}
/// Before an update cut off or failed is undone: its container is gone.
pub(super) fn before_way_back(journal: &Value) -> Result<()> {
    match journal[JOURNAL_KEY].is_null() {
        true => Ok(()),
        false => remove_container(),
    }
}
/// The earlier database is back and Immich has not started yet, so no phone has added
/// anything: whether the photo files are as they were before the update (null when that
/// can't be told).
pub(super) fn photos_after_undo(cfg: &Value, journal: &Value) -> Value {
    let before = Photos::from_saved(&journal[JOURNAL_KEY]["photos"]);
    let now = common::photo_library(cfg).and_then(|library| Photos::of(&library));
    match (before, now) {
        (Some(before), Ok(now)) => json!(before == now),
        _ => Value::Null,
    }
}
/// The earlier Immich runs again after a failure in `phase`. Why it failed is added by the
/// run itself (`failed`), when it was not the run that was cut off.
pub(super) fn came_back(data: &Path, journal: &Value, phase: &str, photos_same: Value) {
    let Some(version) = journal[JOURNAL_KEY]["version"].as_str() else {
        return;
    };
    // A way back that failed at first said why then; that reason stays.
    let before = record(data);
    let reason = match before["state"] == BROKEN {
        true => before["reason"].clone(),
        false => json!(CUT_OFF),
    };
    let undone = rolled_back(Some(phase));
    let state = if undone { UNDONE } else { STOPPED };
    let files = journal[JOURNAL_KEY]["photos"]["files"].clone();
    let more = [
        ("reason", reason),
        ("photos_same", photos_same),
        ("files", files),
    ];
    save_record(data, state, version, &more);
}
/// How a try failed: undone, or stopped before anything changed, and why; or not put back
/// either. The night running out is no failure: it is tried on the next update night.
pub(super) fn failed(data: &Path, version: &str, reason: &Error, ended: Ended) {
    let state = match ended {
        Ended::NightOver => {
            let _ = fs::remove_file(record_path(data));
            return;
        }
        Ended::Undone => UNDONE,
        Ended::Stopped => STOPPED,
        Ended::Broken => BROKEN,
    };
    let before = record(data);
    let more = [
        ("reason", json!(common::sanitize(&reason.to_string()))),
        ("photos_same", before["photos_same"].clone()),
        ("files", before["files"].clone()),
    ];
    save_record(data, state, version, &more);
}
/// The run of `journal` was cut off (a power cut, a restart) and is put right now: unless it
/// was kept (`installed`), its version is chosen no more, so no night tries it again.
pub(super) fn cut_off(data: &Path, journal: &Value, installed: bool) -> Result<()> {
    match journal["candidate"]["sig"].as_str() {
        Some(sig) if !installed && !journal[JOURNAL_KEY].is_null() => {
            updates::unchoose(data, APP, sig)
        }
        _ => Ok(()),
    }
}
/// A try cut off before Immich was stopped leaves no journal, only a record that still says
/// it is at work. Asked while no update runs (the jobs' lock is held).
pub(super) fn close_left_record(data: &Path) -> Result<()> {
    let left = record(data);
    if left["state"] != RUNNING {
        return Ok(());
    }
    let version = left["version"].as_str().unwrap_or("");
    save_record(data, STOPPED, version, &[("reason", json!(CUT_OFF))]);
    updates::unchoose(data, APP, left["sig"].as_str().unwrap_or(""))
}
#[derive(Clone, Copy, PartialEq)]
pub(super) enum Ended {
    NightOver,
    Undone,
    Stopped,
    Broken,
}
impl Ended {
    /// A try that failed with `failure` in `phase`; `put_back`: the earlier Immich runs again.
    pub(super) fn of(put_back: bool, failure: &Error, phase: Option<&str>) -> Ended {
        if !put_back {
            Ended::Broken
        } else if night_was_over(failure) {
            Ended::NightOver
        } else if rolled_back(phase) {
            Ended::Undone
        } else {
            Ended::Stopped
        }
    }
}
/// The update night's line for a try that failed and is not repeated (`aside`: where what the
/// new Immich saved is stored, maintenance.rs `set_aside`).
pub(super) fn not_installed(
    version: &str,
    reason: &Error,
    ended: Ended,
    aside: Option<&str>,
) -> String {
    let sentence = match ended {
        Ended::Undone => "Immich {version} could not be set up, so the previous Immich is back: {reason}. NekoServer does not try again by itself. The Updates page shows what to do",
        _ => "Immich {version} was not installed, and nothing was changed: {reason}. NekoServer does not try again by itself. The Updates page shows what to do",
    };
    let said = filled(
        sentence,
        &[("version", &Technical(version)), ("reason", reason)],
    );
    sentences(std::iter::once(said.as_str()).chain(aside))
}

#[cfg(test)]
mod tests {
    use super::*;
    const NOW: f64 = 1_800_000_000.0;

    fn scratch(name: &str) -> PathBuf {
        let folder = crate::testkit::temp_dir()
            .join(format!("neko-immich-upgrade-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }
    fn write(path: &Path, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    const PG14: &str = "ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0@sha256:bcf63357191b76a916ae5eb93464d65c07511da41e3bf7a8416db519b40b1c23";
    const PG19: &str = "ghcr.io/immich-app/postgres:19-vectorchord1.5.0";

    #[test]
    fn the_upgrade_image_is_the_databases_own_with_its_ending() {
        assert_eq!(upgrade_image(PG19), Some((19, format!("{PG19}-upgrade"))));
        let (major, tool) = upgrade_image(PG14).unwrap();
        assert_eq!(major, 14);
        assert!(tool.ends_with("pgvectors0.2.0-upgrade"), "{tool}");
        for other in ["postgres:19", "example.com/immich-app/postgres:19-x", ""] {
            assert_eq!(upgrade_image(other), None, "{other}");
        }
    }
    #[test]
    fn the_databases_own_files_say_which_postgresql_made_it() {
        let data = scratch("made-by");
        let folder = data.join(DATABASE);
        assert!(DatabaseUpgrade::needed(&data, PG19).is_err()); // no database there
        write(&folder.join("PG_VERSION"), "14\n");
        let upgrade = DatabaseUpgrade::needed(&data, PG19).unwrap().unwrap();
        assert_eq!((upgrade.from, upgrade.to), (14, 19));
        assert_eq!(DatabaseUpgrade::needed(&data, PG14).unwrap(), None);
        // As the upgrade image leaves it: the new one in a folder of its own.
        fs::remove_file(folder.join("PG_VERSION")).unwrap();
        write(&folder.join("19/PG_VERSION"), "19\n");
        write(&folder.join("14.bak/PG_VERSION"), "14\n");
        assert_eq!(postgres_major(&folder), Some(19));
        assert_eq!(DatabaseUpgrade::needed(&data, PG19).unwrap(), None);
        assert!(DatabaseUpgrade::needed(&data, PG14).is_err()); // never back
        fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn a_new_major_waits_for_its_first_fix_release() {
        let tags = |list: &'static [&'static str]| {
            move |_: &str| -> Result<String> {
                let refs: Vec<Value> = list
                    .iter()
                    .map(|tag| json!({"ref": format!("refs/tags/{tag}")}))
                    .collect();
                Ok(json!(refs).to_string())
            }
        };
        let newest = |list: &'static [&'static str]| newest_fix_release(4, &tags(list)).unwrap();
        assert_eq!(newest(&["v4.0.0", "v4.0.1-rc.1", "v4.1.0"]), None);
        let out = &["v4.0.1", "v4.0.10", "v4.0.9", "v4.1.0", "v5.0.1"];
        assert_eq!(newest(out), Some("v4.0.10".to_string()));
    }
    #[test]
    fn the_settings_approve_a_major_once_it_has_waited_and_until_a_try_fails() {
        let data = scratch("choices");
        let day = 86_400.0;
        let mut pending = updates::pending(&data);
        updates::note_installed(&mut pending, APP, &updates::Version::label("v3.4.3"), NOW);
        let found = ("abcdabcd", &updates::Version::label("v4.0.1"));
        updates::record(&data, &mut pending, APP, found, NOW - 8.0 * day, 7).unwrap();
        updates::save_pending(&data, &pending).unwrap();
        let chosen = |wanted: &str, now: f64| {
            let cfg = json!({"maintenance": {"immich_major_update": wanted}});
            choices(&cfg, &data, now)["apps"][APP].clone()
        };
        assert_eq!(chosen("", NOW), Value::Null);
        assert_eq!(chosen("v5", NOW), Value::Null);
        assert_eq!(chosen("v4.0.0", NOW), Value::Null);
        assert_eq!(chosen("v4", NOW - 2.0 * day), Value::Null); // not waited yet
        assert_eq!(chosen("v4", NOW), "abcdabcd");
        assert_eq!(chosen("v4.0.1", NOW), "abcdabcd");
        // A try that failed: only the owner's own choice tries again.
        failed(&data, "v4.0.1", &Error::new("no room"), Ended::Stopped);
        assert_eq!(chosen("v4", NOW), Value::Null);
        updates::approve(&data, APP, "abcdabcd").unwrap();
        assert_eq!(chosen("", NOW), "abcdabcd");
        // The night ran out: that was no try.
        failed(&data, "v4.0.1", &Error::new("too late"), Ended::NightOver);
        updates::unchoose(&data, APP, "abcdabcd").unwrap();
        assert_eq!(chosen("v4", NOW), "abcdabcd");
        fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn room_counts_the_upgraded_database_the_second_copy_and_the_test() {
        assert_eq!(extra_room(5 * GIB), (7 * GIB, 10 * GIB));
        assert_eq!(extra_room(u64::MAX), (u64::MAX, u64::MAX));
        assert_eq!(minutes(0), FIXED_MINUTES);
        assert_eq!(minutes(5 * GIB), 25);
    }
    #[test]
    fn the_photo_check_sees_every_change_to_the_familys_files_and_nothing_else() {
        let library = scratch("photos");
        let photo = library.join("upload/amy/holiday.jpg");
        write(&photo, "a photo");
        write(&library.join("library/ben/boat.mp4"), "a video");
        write(&library.join("upload/.immich"), "1");
        let before = Photos::of(&library).unwrap();
        assert_eq!((before.files, before.bytes), (2, 14));
        assert_eq!(Photos::from_saved(&before.saved()), Some(before.clone()));
        // Immich's own files: the time it started, and what it can make again.
        write(&library.join("upload/.immich"), "22");
        write(&library.join("thumbs/amy/small.webp"), "x");
        assert!(before.unchanged(&library).is_ok());
        // One more, one gone, one renamed, one changed in place.
        let extra = library.join("upload/amy/new.jpg");
        write(&extra, "x");
        let said = before.unchanged(&library).unwrap_err().to_string();
        assert!(said.contains("2 files") && said.contains("are 3"), "{said}");
        fs::rename(&photo, &extra).unwrap();
        assert!(before.unchanged(&library).is_err());
        fs::rename(&extra, &photo).unwrap();
        assert!(before.unchanged(&library).is_ok());
        write(&photo, "A photo, longer");
        assert!(before.unchanged(&library).is_err());
        fs::remove_file(&photo).unwrap();
        assert!(before.unchanged(&library).is_err());
        // The drive is away: never "0 files, all unchanged".
        assert!(Photos::of(&library.join("gone")).is_err());
        fs::remove_dir_all(library).unwrap();
    }
    #[test]
    fn the_second_copy_stays_thirty_days() {
        let media = scratch("copies");
        let folder = media.join(COPIES);
        let (old, new) = ("immich-20261201T020000Z.sql", "immich-20261220T020000Z.sql");
        for name in [old, new] {
            write(&folder.join(name), "sql");
            write(&folder.join(format!("{name}.json")), "{}");
        }
        write(&folder.join("notes.txt"), "someone's own");
        let day = |n: f64| backup::dump_time(old) + n * DAY_SECONDS;
        drop_old_copies(&media, day(29.0));
        assert!(folder.join(old).exists());
        drop_old_copies(&media, day(31.0));
        assert!(!folder.join(old).exists() && !folder.join(format!("{old}.json")).exists());
        assert!(folder.join(new).exists() && folder.join("notes.txt").exists());
        drop_old_copies(&media.join("never-made"), day(31.0));
        fs::remove_dir_all(media).unwrap();
    }
    #[test]
    fn the_upgrade_gets_the_databases_own_login_and_nothing_else() {
        let environment = json!({"POSTGRES_USER": "postgres", "POSTGRES_PASSWORD": "a$$b",
            "POSTGRES_DB": "immich", "TZ": "UTC"});
        assert_eq!(
            upgrade_env(&environment).unwrap(),
            "POSTGRES_USER=postgres\nPOSTGRES_PASSWORD=a$b\nPOSTGRES_DB=immich\n"
        );
        assert!(upgrade_env(&json!({})).is_err());
        let source = include_str!("immich_upgrade.rs");
        let run = &source[source.find("fn run_upgrade(").unwrap()..];
        let run = &run[..run.find("\n    }\n").unwrap()];
        assert_eq!(run.matches("--mount").count(), 1);
        assert!(run.contains("\"--network\",\n                \"none\""));
    }
    fn journal() -> Value {
        json!({"candidate": {"app": APP, "sig": "abcdabcd"}, JOURNAL_KEY: {
            "version": "v4.0.1", "from": 14, "photos": {"files": 3, "bytes": 9, "list": "x"}}})
    }
    #[test]
    fn a_kept_update_removes_the_earlier_database_and_says_the_photos_were_checked() {
        let data = scratch("kept");
        write(&data.join(DATABASE).join("14.bak/PG_VERSION"), "14\n");
        write(&data.join(DATABASE).join("19/PG_VERSION"), "19\n");
        finish(&data, &json!({})); // another app's update: nothing
        assert!(data.join(DATABASE).join("14.bak").exists());
        assert_eq!(for_dashboard(&data), Value::Null);
        finish(&data, &journal());
        assert!(!data.join(DATABASE).join("14.bak").exists());
        assert!(data.join(DATABASE).join("19/PG_VERSION").exists());
        let shown = for_dashboard(&data);
        assert_eq!(
            (&shown["state"], &shown["files"]),
            (&json!(INSTALLED), &json!(3))
        );
        fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn a_folder_of_that_name_that_is_no_earlier_database_stays() {
        let data = scratch("not-ours");
        write(&data.join(DATABASE).join("14.bak/keep.txt"), "x");
        finish(&data, &journal());
        assert!(data.join(DATABASE).join("14.bak/keep.txt").exists());
        fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn the_page_is_told_how_a_try_ended_and_why() {
        let data = scratch("ended");
        came_back(&data, &journal(), "backed_up", Value::Null);
        assert_eq!(for_dashboard(&data)["state"], STOPPED);
        came_back(&data, &journal(), "updating", json!(true));
        let shown = for_dashboard(&data);
        assert_eq!(
            (&shown["state"], &shown["photos_same"]),
            (&json!(UNDONE), &json!(true))
        );
        assert!(shown["reason"]
            .as_str()
            .unwrap()
            .contains("was stopped before"));
        // The run itself knows the reason; what was found about the photos stays.
        failed(
            &data,
            "v4.0.1",
            &Error::new("the drive is full"),
            Ended::Undone,
        );
        let shown = for_dashboard(&data);
        assert_eq!(
            (&shown["reason"], &shown["photos_same"]),
            (&json!("the drive is full"), &json!(true))
        );
        // The way back failed at first, then worked: the first reason stays.
        failed(
            &data,
            "v4.0.1",
            &Error::new("the drive is full"),
            Ended::Broken,
        );
        assert_eq!(for_dashboard(&data)["state"], BROKEN);
        came_back(&data, &journal(), "restoring", json!(true));
        let shown = for_dashboard(&data);
        assert_eq!(
            (&shown["state"], &shown["reason"]),
            (&json!(UNDONE), &json!("the drive is full"))
        );
        fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn the_night_running_out_is_no_failed_try() {
        let error = Error::new("x");
        let late = Error::of(common::ErrorKind::NightEnded, "x");
        assert!(Ended::of(false, &late, Some("updating")) == Ended::Broken);
        assert!(Ended::of(true, &late, Some("backed_up")) == Ended::NightOver);
        assert!(Ended::of(true, &error, Some("backed_up")) == Ended::Stopped);
        assert!(Ended::of(true, &error, None) == Ended::Stopped);
        assert!(Ended::of(true, &error, Some("updating")) == Ended::Undone);
        assert!(Ended::of(true, &error, Some("restoring")) == Ended::Undone);
    }
    #[test]
    fn a_try_that_was_cut_off_is_not_repeated() {
        let data = scratch("cut-off");
        let choose = || {
            let chosen = json!({"format": "neko-approved-updates-v1", "apps": {APP: "abcdabcd"}});
            let path = data.join(updates::FOLDER).join("approved.json");
            write(&path, &chosen.to_string());
        };
        let chosen = || updates::approved(&data)["apps"][APP].is_string();
        choose();
        cut_off(&data, &journal(), true).unwrap(); // kept: `installed` tidies the choice
        cut_off(
            &data,
            &json!({"candidate": {"app": APP, "sig": "abcdabcd"}}),
            false,
        )
        .unwrap();
        assert!(chosen()); // an ordinary update of Immich
        cut_off(&data, &journal(), false).unwrap();
        assert!(!chosen());
        // Before anything stopped there is no journal, only the record.
        choose();
        save_record(&data, RUNNING, "v4.0.1", &[("sig", json!("abcdabcd"))]);
        close_left_record(&data).unwrap();
        assert!(!chosen());
        assert_eq!(for_dashboard(&data)["state"], STOPPED);
        close_left_record(&data).unwrap(); // nothing left to close
        fs::remove_dir_all(data).unwrap();
    }
    /// What must come before what in the update itself (maintenance.rs `transaction`).
    #[test]
    fn nothing_changes_before_the_copies_are_made_and_tested() {
        let source = include_str!("../maintenance.rs");
        let body = &source[source.find("fn transaction(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        let at = |step: &str| body.find(step).unwrap_or_else(|| panic!("{step}"));
        let order = [
            "immich.before_stop()?",
            "stop(&rows)?",
            "immich.after_stop()?",
            "write_snapshot(",
            "immich.prove_snapshot(&models)?",
            "set_phase(\"updating\")?",
            "put_new_files(",
            "immich.upgrade_database(",
            "go_live(",
            "immich.photos_unchanged()?",
            "set_phase(\"committed\")?",
            "immich_upgrade::finish(",
        ];
        for pair in order.windows(2) {
            assert!(at(pair[0]) < at(pair[1]), "{pair:?}");
        }
        // Cut off or failed: the upgrade's container ends before the old data goes back, and
        // the photos are compared before Immich runs again.
        let back = &source[source.find("fn resume_unwell(").unwrap()..];
        let at = |step: &str| back.find(step).unwrap_or_else(|| panic!("{step}"));
        assert!(at("immich_upgrade::before_way_back(") < at("roll_back(cfg,"));
        assert!(at("roll_back(cfg,") < at("immich_upgrade::photos_after_undo("));
        assert!(at("immich_upgrade::photos_after_undo(") < at("start_old_apps(cfg,"));
    }
}
