//! Private, immutable media configuration snapshots on the distinct media HDD.
//! A durable resume journal is committed before stopping any application.
use crate::{
    backup,
    clean_stop::{self, Ending},
    common::{self, Error, ErrorKind, Result},
    nextcloud_nightly, origin,
    words::{counted, filled, listed, sentences, Forms, How, Technical},
    Args, VERSION,
};
use serde_json::{json, Value};
use std::{
    fs::{self, OpenOptions},
    io::{Read, Write},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    time::SystemTime,
};
pub(crate) static JOURNAL: std::sync::LazyLock<&str> =
    std::sync::LazyLock::new(|| crate::common::journal("app"));
/// The resume journal's format.
const RESUME_FORMAT: &str = "neko-app-resume-v1";
const LOCK: &str = "/run/nekoserver-app-snapshot.lock";
use crate::common::MEDIA_APPS as SERVICES;
pub(crate) fn docker(args: &[&str]) -> Result<String> {
    let mut command = vec!["docker", "--host", "unix:///var/run/docker.sock"];
    command.extend_from_slice(args);
    let (code, output) = common::command(&command, time_limit(args))?;
    if code != 0 {
        return Err(Error::new(&docker_failed(&common::last_stderr())));
    }
    Ok(output)
}
/// Seconds a Docker command may take: two minutes, and for `docker stop --time N`, which
/// itself waits up to N seconds for the app, a minute more than N, so an app slow to stop
/// is told by its exit code, not by the command being cut off.
fn time_limit(args: &[&str]) -> u64 {
    args.windows(2)
        .find(|pair| pair[0] == "--time")
        .and_then(|pair| pair[1].parse::<u64>().ok())
        .map_or(120, |grace| grace + 60)
}
/// Why a Docker command of the backup failed, from what Docker said (`said`, its error
/// output), so a night with Docker stopped says so and what to do, not only "Application
/// Docker operation failed".
fn docker_failed(said: &str) -> String {
    if said.contains("Cannot connect to the Docker daemon") {
        return "Docker, which runs the apps, was not running, so the apps' settings were not backed up. Start Docker or restart your server, and the next night's backup saves them. To start it: sudo systemctl start docker".to_string();
    }
    let said = said.trim().lines().last().unwrap_or("").trim();
    if said.is_empty() {
        "A Docker command for the apps failed".to_string()
    } else {
        filled(
            "A Docker command for the apps failed: {error}",
            &[("error", &common::sanitize(said))],
        )
    }
}
pub(crate) fn inspect(id: &str) -> Result<Value> {
    if id.len() != 64 || !id.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(Error::new(
            "Docker gave NekoServer a container ID it doesn't understand",
        ));
    }
    let v: Value = serde_json::from_str(&docker(&["inspect", id])?)?;
    v.as_array()
        .filter(|a| a.len() == 1)
        .and_then(|a| a.first())
        .cloned()
        .ok_or_else(|| Error::new("Docker doesn't know this container any more"))
}
fn identity(v: &Value, service: &str, id: &str) -> bool {
    let project = format!("neko-{service}");
    belongs(v, (project.as_str(), service), id)
}
/// The container is `id`, of this Compose project and service.
fn belongs(v: &Value, (project, service): (&str, &str), id: &str) -> bool {
    v["Id"] == id
        && v["Config"]["Labels"]["com.docker.compose.project"] == project
        && v["Config"]["Labels"]["com.docker.compose.service"] == service
}
/// The apps the resume journal says to start again: at most one row for each media app.
fn journal_rows(journal: &Value) -> Result<&Vec<Value>> {
    journal["containers"]
        .as_array()
        .filter(|rows| journal["format"] == RESUME_FORMAT && rows.len() <= SERVICES.len())
        .ok_or_else(|| {
            Error::new("NekoServer's list of apps to start again after the backup is damaged")
        })
}
fn resume() -> Result<()> {
    let path = Path::new(*JOURNAL);
    if !path.exists() {
        return Ok(());
    }
    let v = common::json_from(path, 64000)?;
    let rows = journal_rows(&v)?;
    // Written once, just before the backup stopped the apps.
    let stopped_at = fs::metadata(path)?.modified()?;
    // A drive move or Drives change at work holds the operation lock, which the backups'
    // lock gives way to; one stopped part-way keeps the apps stopped on purpose until it
    // is finished, so the apps are not started at a half-moved place.
    if let Some(job) = crate::drive_return::drives_job() {
        return Err(Error::new(&job));
    }
    let mut problems = vec![];
    for row in rows {
        let service = row["service"].as_str().unwrap_or("");
        let id = row["id"].as_str().unwrap_or("");
        if let Err(e) = restart(service, id, stopped_at) {
            problems.push(filled(
                "{app}: {error}",
                &[("app", &crate::apps::app_name(service)), ("error", &e)],
            ));
        }
    }
    if !problems.is_empty() {
        return Err(Error::new(&filled(
            "Some apps that the backup stopped did not start again. {problems}. NekoServer tries again on its own",
            &[("problems", &sentences(&problems))],
        )));
    }
    backup::finish_journal(path)
}
/// What is there now for an app the journal names by its container ID.
#[derive(Debug, PartialEq)]
enum Found {
    /// The container the backup stopped.
    Same,
    /// It is gone, and exactly one container with the app's Compose labels is there
    /// instead (the app was set up again, which makes a new container).
    Replaced(String),
    /// It is gone, and this many containers have the app's labels (none, or several).
    Unclear(usize),
}
fn found(id: &str, labelled: &[&str]) -> Found {
    match labelled {
        _ if labelled.contains(&id) => Found::Same,
        [only] => Found::Replaced(only.to_string()),
        _ => Found::Unclear(labelled.len()),
    }
}
/// What to do when the app's container cannot be told apart, so the journal stays.
fn unclear(service: &str, count: usize) -> String {
    if count == 0 {
        return filled(
            "Its container from before the backup is gone, and there is no {service} container now. Run setup again to set it up (sudo bash install.sh), then run: sudo systemctl start nekoserver-app-resume.service. If you removed {service} on purpose, delete {file} instead",
            &[
                ("service", &Technical(service)),
                ("file", &Technical(*JOURNAL)),
            ],
        );
    }
    counted(
        count,
        &Forms::new(
            "Its container from before the backup is gone, and {count} {service} container is there now, so NekoServer can't tell which one to start. Delete the extra ones (sudo docker ps -a lists them). Then run setup again (sudo bash install.sh), and run: sudo systemctl start nekoserver-app-resume.service",
            "Its container from before the backup is gone, and {count} {service} containers are there now, so NekoServer can't tell which one to start. Delete the extra ones (sudo docker ps -a lists them). Then run setup again (sudo bash install.sh), and run: sudo systemctl start nekoserver-app-resume.service",
        ),
        &[("service", &Technical(service))],
    )
}
/// Started again since the backup stopped it (by setup or by hand) and running.
pub(crate) fn running_since(state: &Value, stopped_at: SystemTime) -> bool {
    let started = state["State"]["StartedAt"].as_str().unwrap_or("");
    state["State"]["Running"] == true
        && state["State"]["Restarting"] != true
        && chrono::DateTime::parse_from_rfc3339(started)
            .is_ok_and(|at| SystemTime::from(at) > stopped_at)
}
/// Which container runs again after `restart_container`.
#[derive(Debug, PartialEq)]
pub(crate) enum Restarted {
    /// The one that was stopped.
    Same,
    /// The one that took its place (the app was set up again).
    Replaced,
    /// None: it is gone, and this many others have its labels.
    Unclear(usize),
}
/// Starts the container of the Compose project and service again that was stopped at
/// `stopped_at`, or the one that took its place.
pub(crate) fn restart_container(
    (project, service): (&str, &str),
    id: &str,
    stopped_at: SystemTime,
) -> Result<Restarted> {
    let of_project = format!("label=com.docker.compose.project={project}");
    let label = format!("label=com.docker.compose.service={service}");
    let listed = docker(&[
        "ps",
        "-aq",
        "--no-trunc",
        "--filter",
        &of_project,
        "--filter",
        &label,
    ])?;
    let labelled: Vec<&str> = listed.split_whitespace().collect();
    match found(id, &labelled) {
        Found::Same => {
            let state = inspect(id)?;
            if !belongs(&state, (project, service), id) {
                return Err(Error::new("Its container was changed while it was stopped"));
            }
            // Cut off while the apps were being stopped: a stop Docker is still finishing
            // would end after the start and leave the app stopped (Docker does not restart
            // an app it was asked to stop). The stop finishes first (nothing to do for an
            // app already stopped), then the app starts. An app already started again
            // since then is left running. An app ended by force here only starts again:
            // nothing is copied from it.
            if !running_since(&state, stopped_at) {
                docker(&["stop", "--time", "60", id])?;
                docker(&["start", id])?;
            }
            if inspect(id)?["State"]["Running"] != true {
                return Err(Error::new("It did not start again"));
            }
            Ok(Restarted::Same)
        }
        // Set up again since it was stopped (by setup or the monthly update): the app's one
        // container now is the one to have running.
        Found::Replaced(new) => {
            let state = inspect(&new)?;
            if !belongs(&state, (project, service), &new) {
                return Err(Error::new("Its container was changed while it was stopped"));
            }
            if state["State"]["Running"] != true {
                docker(&["start", &new])?;
            }
            if inspect(&new)?["State"]["Running"] != true {
                return Err(Error::new("It did not start again"));
            }
            Ok(Restarted::Replaced)
        }
        Found::Unclear(count) => Ok(Restarted::Unclear(count)),
    }
}
/// A media app the backup stopped, started again.
fn restart(service: &str, id: &str, stopped_at: SystemTime) -> Result<()> {
    if !SERVICES.contains(&service) {
        return Err(Error::new("NekoServer doesn't know this app"));
    }
    let project = format!("neko-{service}");
    match restart_container((project.as_str(), service), id, stopped_at)? {
        Restarted::Same => {}
        Restarted::Replaced => {
            println!("{}", filled(
            "{app} was set up again since the backup stopped it. Its new container is running.",
            &[("app", &crate::apps::app_name(service))],
        ))
        }
        Restarted::Unclear(count) => return Err(Error::new(&unclear(service, count))),
    }
    Ok(())
}
pub fn resume_command(a: &Args) -> Result<()> {
    let job = backup::open_job(a, 64000)?;
    let report = job.data.join("reports/jobs/applications.json");
    // Nothing to finish (the usual case: right after a backup that ended well, and at
    // every boot): no lock is waited for, so this never waits on another job. A
    // Nextcloud left stopped (its note there) is something to finish, even after a run
    // that ended.
    let cloud_note = Path::new(backup::NEXTCLOUD.journal()).exists();
    if !cloud_note && !backup::needs_resume(Path::new(*JOURNAL), &report) {
        return Ok(());
    }
    // Another resume may be at work (the one run as the cut-off job stopped): wait for
    // it rather than fail. The service allows for the 3-hour wait for the recovery lock
    // below (neko_common.RESUME_TIMEOUT).
    let _lock = common::lock_wait(Path::new(LOCK), std::time::Duration::from_secs(15 * 60))?;
    let _recovery_lock = backup::coordinate(&job.cfgpath, &job.data, &job.media)?;
    // A run cut off while Nextcloud was paused for its nightly backup, or one that could
    // not start it again: Nextcloud is started again here too, under the same lock. Every
    // server with Nextcloud has this service, so its failed restarts name it.
    let cloud = backup::resume_cloud_held(&job.cfg);
    let apps = resume();
    common::first_error(apps, cloud)?;
    note_apps_started(&job)?;
    backup::mark_interrupted(&report, backup::INTERRUPTED)
}
/// Picture caches the apps fill again by themselves (Jellyfin's resized pictures, the
/// covers Sonarr, Radarr and Lidarr download). A big library has hundreds of thousands
/// of files there, so they are left out of the snapshot and listed as skipped.
const REBUILT: [&str; 4] = [
    "appdata/jellyfin/cache",
    "appdata/sonarr/MediaCover",
    "appdata/radarr/MediaCover",
    "appdata/lidarr/MediaCover",
];
/// Jellyfin's posters and actor photos, and the pictures chosen with "Edit images",
/// which cannot be downloaded again: left out only when the snapshot would otherwise
/// hold more than `MOST_FILES`.
const JELLYFIN_PICTURES: &str = "appdata/jellyfin/data/metadata";
/// Python's compiled files. They are left out without a word: Python makes them again, and a
/// NekoServer job's first run writes them into a release folder at any moment, also during a
/// backup (as host_snapshot::walk).
const PYTHON_CACHE: &str = "__pycache__";
/// Most files and folders one snapshot holds (snapshot_restore.py refuses more);
/// small in tests, so a test can pass it.
const MOST_FILES: usize = if cfg!(test) { 100 } else { 200000 };
/// Collect regular files and directories. Symlinks, sockets, FIFOs, devices and
/// nested filesystems are not application state worth restoring; they are skipped
/// and listed in the manifest rather than failing the whole night's backup.
/// Hard-linked files are copied as independent files.
fn entries(
    root: &Path,
    relative: &Path,
    device: u64,
    out: &mut Vec<Value>,
    skipped: &mut Vec<Value>,
    without_pictures: bool,
) -> Result<()> {
    // Past the limit the walk stops at once; `listing` then names the folders that hold
    // the most.
    if out.len() > MOST_FILES || relative.file_name() == Some(PYTHON_CACHE.as_ref()) {
        return Ok(());
    }
    // Check the parents for symlinks; the entry itself may be one (and is then skipped).
    let path = root.join(relative);
    common::safe(path.parent().ok_or_else(|| {
        Error::new("NekoServer couldn't tell where an app's file belongs in the backup")
    })?)?;
    let m = fs::symlink_metadata(&path)?;
    let name = relative.to_str().ok_or_else(|| {
        Error::new(
            "An app has a file whose name is not valid text (UTF-8), so the backup can't record it",
        )
    })?;
    let reason = if m.file_type().is_symlink() {
        Some("symlink")
    } else if REBUILT.contains(&name) {
        Some("cache the app rebuilds")
    } else if without_pictures && name == JELLYFIN_PICTURES {
        Some("too many files: Refresh metadata downloads these pictures again, but the ones chosen with Edit images are not in this backup")
    } else if m.dev() != device {
        Some("nested filesystem")
    } else if !m.is_dir() && !m.is_file() {
        Some("special file")
    } else {
        None
    };
    if let Some(reason) = reason {
        if relative.components().count() <= 2 {
            // The application folder itself must be real, or nothing is backed up.
            return Err(Error::new("An app's settings folder is a link or a separate drive, so the backup can't copy it"));
        }
        skipped.push(json!({"path":name,"reason":reason}));
        return Ok(());
    }
    // When it was last changed, so a restore can give that time back (as host snapshots do).
    // A file's setuid/setgid bits are not kept: a restore never gives them back, and a
    // snapshot that recorded them would be refused whole at restore.
    let mode = m.mode() & if m.is_file() { 0o1777 } else { 0o7777 };
    out.push(json!({"path":name,"kind":if m.is_dir(){"directory"}else{"file"},"mode":mode,"uid":m.uid(),"gid":m.gid(),"size":if m.is_file(){m.len()}else{0},"mtime":m.mtime(),"mtime_nsec":m.mtime_nsec()}));
    if m.is_dir() {
        let mut children = fs::read_dir(path)?.collect::<std::io::Result<Vec<_>>>()?;
        children.sort_by_key(fs::DirEntry::file_name);
        for child in children {
            entries(
                root,
                &relative.join(child.file_name()),
                device,
                out,
                skipped,
                without_pictures,
            )?;
        }
    }
    Ok(())
}
/// The drive each folder the snapshot copies must be on, by its device number: the
/// app drive's, and for an app installed on another drive ("installed" in the
/// settings: {app: drive}) that drive's for its settings folder. A folder found on any
/// other device is not that app's settings: the drive is away, or something else is
/// mounted in its place.
pub(crate) struct Devices {
    data: u64,
    apps: std::collections::BTreeMap<String, u64>,
}
impl Devices {
    /// Every app on the app drive (no app installed on another drive).
    #[cfg(test)]
    fn plain(data: u64) -> Self {
        Devices {
            data,
            apps: Default::default(),
        }
    }
    /// From the job's settings. `backup::guard` has checked each drive named there by
    /// its UUID before this is asked.
    fn of(cfg: &Value, data: &Path) -> Result<Self> {
        let mut apps = std::collections::BTreeMap::new();
        for (app, drive) in cfg["installed"].as_object().into_iter().flatten() {
            let folder = drive
                .as_str()
                .filter(|name| common::extra_drive(cfg, name))
                .and_then(|name| common::drive_folder(cfg, name))
                .ok_or_else(|| {
                    Error::new(&filled(
                        "\"{app}\" under \"installed\" in my-config.json must name a drive listed under \"storage\"",
                        &[("app", &app)],
                    ))
                })?;
            apps.insert(app.clone(), fs::metadata(folder)?.dev());
        }
        Ok(Devices {
            data: fs::metadata(data)?.dev(),
            apps,
        })
    }
    /// The device an app's settings folder must be on.
    fn settings(&self, service: &str) -> u64 {
        self.apps.get(service).copied().unwrap_or(self.data)
    }
}
/// Everything the snapshot copies, listed in a fixed order. Jellyfin's pictures are left
/// out only when the listing with them holds too many files.
fn listing(
    data: &Path,
    names: &[String],
    devices: &Devices,
    files: &mut Vec<Value>,
    skipped: &mut Vec<Value>,
) -> Result<()> {
    for without_pictures in [false, true] {
        files.clear();
        skipped.clear();
        for service in names {
            // An app installed on another drive whose folder is not on that drive (the drive
            // is away, so the empty folder of the app drive shows): said by name, and nothing
            // is backed up. An empty copy published as tonight's would push a good one out.
            let settings = data.join("appdata").join(service);
            if devices.apps.contains_key(service)
                && !fs::metadata(&settings).is_ok_and(|m| m.dev() == devices.settings(service))
            {
                return Err(Error::new(&filled(
                    "{app} is installed on another drive, and that drive is not connected now. No app was backed up. Connect the drive, and the backup runs again tomorrow night. Its settings folder is {folder}",
                    &[
                        ("app", &crate::apps::app_name(service)),
                        ("folder", &Technical(settings.display())),
                    ],
                )));
            }
            for (folder, device) in [
                ("appdata", devices.settings(service)),
                ("compose", devices.data),
            ] {
                named(
                    service,
                    entries(
                        data,
                        &PathBuf::from(folder).join(service),
                        device,
                        files,
                        skipped,
                        without_pictures,
                    ),
                )?;
            }
        }
        let device = devices.data;
        if data.join("installer/releases").is_dir() {
            entries(
                data,
                Path::new("installer/releases"),
                device,
                files,
                skipped,
                without_pictures,
            )?;
        }
        if files.len() <= MOST_FILES {
            return Ok(());
        }
    }
    Err(too_many(data, files))
}
/// The error for a listing past `MOST_FILES`. The count is shared by all apps, so it
/// names the two app folders that hold the most, not the one read when the limit passed.
fn too_many(data: &Path, files: &[Value]) -> Error {
    let mut counts = std::collections::BTreeMap::<String, usize>::new();
    for row in files {
        let path = row["path"].as_str().unwrap_or("");
        *counts
            .entry(path.split('/').take(2).collect::<Vec<_>>().join("/"))
            .or_default() += 1;
    }
    let mut biggest: Vec<_> = counts.into_iter().collect();
    biggest.sort_by_key(|(_, count)| std::cmp::Reverse(*count));
    let names: Vec<String> = biggest
        .iter()
        .take(2)
        .map(|(folder, count)| format!("{} ({count})", data.join(folder).display()))
        .collect();
    Error::new(&filled(
        "The apps' settings folders hold more than {most} files and folders. That is more than one backup can hold, so no app settings were backed up tonight. Most of them are in {folders}. Look there for a folder with very many files, and report it on NekoServer's issue page",
        &[
            ("most", &MOST_FILES),
            ("folders", &Technical(listed(&names, How::And))),
        ],
    ))
}
/// A listed file or folder as two listings compare it: without the checksum the copy added.
/// A folder's own time says nothing more: what was added to it or removed is seen by name,
/// and what is left out on purpose (PYTHON_CACHE) changes that time too.
fn as_compared(row: &Value) -> Value {
    let mut row = row.clone();
    let folder = row["kind"] == "directory";
    if let Some(fields) = row.as_object_mut() {
        fields.remove("sha256");
        if folder {
            fields.remove("mtime");
            fields.remove("mtime_nsec");
        }
    }
    row
}
fn unchanged_since_listing(
    data: &Path,
    names: &[String],
    devices: &Devices,
    files: &[Value],
    skipped: &[Value],
) -> Result<()> {
    let (mut again, mut skipped_again) = (vec![], vec![]);
    listing(data, names, devices, &mut again, &mut skipped_again)?;
    let before: Vec<Value> = files.iter().map(as_compared).collect();
    let now: Vec<Value> = again.iter().map(as_compared).collect();
    if before != now || skipped != skipped_again.as_slice() {
        let changed = before
            .iter()
            .zip(&now)
            .find(|(a, b)| a != b)
            .map(|(a, _)| common::printable(a["path"].as_str().unwrap_or("")))
            .unwrap_or_else(|| "a file was added or removed".into());
        return Err(Error::new(&filled(
            "App files changed while the backup was being made ({changed}), so this backup was not kept. It runs again tomorrow night",
            &[("changed", &changed)],
        )));
    }
    Ok(())
}
/// The staged copy must match its own manifest (size and checksum of every file)
/// before it is published, exactly as the restore check will read it.
fn verify_staged(payload: &Path, files: &[Value]) -> Result<()> {
    for row in files.iter().filter(|r| r["kind"] == "file") {
        let path = payload.join(row["path"].as_str().unwrap_or(""));
        let size = fs::symlink_metadata(&path)?.len();
        if Some(size) != row["size"].as_u64()
            || common::digest_landed(&path)? != row["sha256"].as_str().unwrap_or("")
        {
            return Err(Error::new(&filled(
                "The new app backup didn't match its own list of files ({file}), so it was not kept",
                &[("file", &Technical(common::printable(row["path"].as_str().unwrap_or(""))))],
            )));
        }
    }
    Ok(())
}
/// Said when a file changed while the nightly (or host) snapshot copied it: which file,
/// so the program still writing it can be found, and that nothing is lost. Without the
/// name the dashboard would say only "Application file changed during snapshot".
fn changed_while_copied(source: &Path) -> String {
    filled(
        "{file} changed while it was being copied, so this backup was not kept. The earlier backups stay, and the next run tries again",
        &[("file", &Technical(common::printable(&source.display().to_string())))],
    )
}
pub(crate) fn copy_file(source: &Path, target: &Path) -> Result<String> {
    let mut input = common::file(source)?;
    let before = input.metadata()?;
    let mut output = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(target)?;
    let mut buf = [0u8; 65536];
    loop {
        let count = input.read(&mut buf)?;
        if count == 0 {
            break;
        }
        output.write_all(&buf[..count])?;
    }
    output.sync_all()?;
    let after = input.metadata()?;
    if (
        before.ino(),
        before.len(),
        before.mtime(),
        before.mtime_nsec(),
    ) != (after.ino(), after.len(), after.mtime(), after.mtime_nsec())
    {
        return Err(Error::new(&changed_while_copied(source)));
    }
    let hash = common::digest_landed(target)?;
    if common::digest(source)? != hash {
        return Err(Error::new("A copied app file didn't match the original"));
    }
    Ok(hash)
}
fn selected(cfg: &Value) -> Result<Vec<String>> {
    let items = cfg["media"]["services"].as_array().ok_or_else(|| {
        Error::new("The list of apps to back up is damaged. Run setup again: sudo bash install.sh")
    })?;
    let mut names = vec![];
    for v in items {
        let s = v.as_str().ok_or_else(|| {
            Error::new(
                "The list of apps to back up is damaged. Run setup again: sudo bash install.sh",
            )
        })?;
        if !SERVICES.contains(&s) || names.contains(&s.to_string()) {
            return Err(Error::new(
                "The list of apps to back up is damaged. Run setup again: sudo bash install.sh",
            ));
        }
        names.push(s.to_string());
    }
    // Nextcloud is backed up each night too, so a server with Nextcloud and
    // none of the media apps runs this job for Nextcloud alone.
    if names.is_empty() && cfg["nextcloud"] != true {
        return Err(Error::new(
            "No app that this backup covers is set up on this server",
        ));
    }
    Ok(names)
}
pub fn run(a: &Args) -> Result<()> {
    let job = backup::recorded(a, "applications", backup::open_job(a, 64000))?;
    let names = selected(&job.cfg)?;
    let _lock = common::lock(Path::new(LOCK))?;
    let coordinated = backup::coordinate(&job.cfgpath, &job.data, &job.media);
    let _recovery_lock = backup::recorded(a, "applications", coordinated)?;
    let cloud = job.cfg["nextcloud"] == true;
    let result = backup::execute_with(Some(&job.data), "applications", &job.cfgpath, || {
        // Apps a cut-off run left stopped are started first; one that does not start is
        // the night's reason in the report, by name.
        resume()?;
        backup::no_unfinished_update()?;
        // The media apps first; then Nextcloud, which runs whether
        // their backup went well or not, and whose failure leaves theirs as it is. The
        // apps are stopped only when they may be started again (apps::Change::Start): a
        // drive move or Drives change left unfinished skips them tonight, and says why.
        let apps = || match crate::drive_return::drives_job() {
            Some(job) => Ok(backup::Outcome {
                partial: done_in_part(
                    Some(filled(
                        "The apps were not backed up tonight, and no app was stopped. {job}",
                        &[("job", &job)],
                    )),
                    None,
                ),
            }),
            None => snapshot(&job.cfgpath, &job.data, &job.media, &names),
        };
        let nextcloud = || {
            if cloud {
                nextcloud_nightly::run(&job.cfgpath, &job.data, &job.media)
            } else {
                Ok(None)
            }
        };
        both_parts(
            &common::stage,
            (!names.is_empty()).then_some(apps),
            nextcloud,
        )
    });
    if result.is_ok() {
        record_docker_version(&job.data);
        return result;
    }
    common::first_error(result, note_apps_started(&job))
}
/// The step a failed media apps' part is reported at.
const MEDIA_APPS_STEP: &str = "backing up the media apps";
/// The media apps' part, then Nextcloud's, which runs whether theirs went well or not. The
/// step reported for a failure (`stage`) is the part that failed: Nextcloud's comes last,
/// so the media apps' is named again when theirs did not work.
fn both_parts(
    stage: &dyn Fn(&str),
    apps: Option<impl FnOnce() -> Result<backup::Outcome>>,
    nextcloud: impl FnOnce() -> Result<Option<String>>,
) -> Result<backup::Outcome> {
    let apps = apps.map(|part| {
        stage(MEDIA_APPS_STEP);
        part()
    });
    let cloud = nextcloud();
    if matches!(apps, Some(Err(_))) {
        stage(MEDIA_APPS_STEP);
    }
    with_cloud(apps, cloud)
}
/// The field of a failed run's report that says every app it stopped runs again.
pub(crate) const APPS_STARTED: &str = "apps_started";
/// Every app the backup stopped runs again: each record of stopped apps goes only when
/// every app in it was seen running (`resume`).
fn all_started(records: [&Path; 2]) -> bool {
    !records.iter().any(|record| record.exists())
}
/// Says so in the report once it is a fact.
fn note_apps_started(job: &backup::Job) -> Result<()> {
    let nextcloud = Path::new(backup::NEXTCLOUD.journal());
    if !all_started([Path::new(*JOURNAL), nextcloud]) {
        return Ok(());
    }
    let started = (APPS_STARTED, json!(true));
    backup::note_report(&job.cfgpath, &job.data, "applications", &["fail"], started)
}
/// The night's result with what became of Nextcloud's backup (`cloud`: Some(words) when
/// it removed older ones for room). With media apps (`apps`), a Nextcloud backup that was
/// not made, or that removed older ones, makes the night "done in part", or is added to
/// the media apps' own failure. Without them, Nextcloud's failure is the night's failure.
fn with_cloud(
    apps: Option<Result<backup::Outcome>>,
    cloud: Result<Option<String>>,
) -> Result<backup::Outcome> {
    let Some(apps) = apps else {
        let partial = cloud?.map(|words| json!([words]));
        return Ok(backup::Outcome { partial });
    };
    let missed = match cloud {
        Ok(None) => return apps,
        Ok(Some(words)) => words,
        Err(e) => nextcloud_nightly::not_saved(&e),
    };
    println!("{missed}");
    match apps {
        Ok(backup::Outcome { partial }) => {
            let mut notes = partial
                .and_then(|p| p.as_array().cloned())
                .unwrap_or_default();
            notes.push(json!(missed));
            Ok(backup::Outcome {
                partial: Some(json!(notes)),
            })
        }
        Err(e) => Err(e.reworded(&format!("{e}. Also: {missed}"))),
    }
}
/// The host checkpoint, setup's record for taking the apps over after Linux is
/// reinstalled, names the Docker version they must run with. The OS's own updates move
/// Docker on, so each nightly backup that passed brings the record up to date (best
/// effort: the backup's result never depends on it).
fn record_docker_version(data: &Path) {
    let path = data.join("installer/host-checkpoint.json");
    let Ok(info) = docker(&["info", "--format", "{{.ServerVersion}} {{.DockerRootDir}}"]) else {
        return;
    };
    let (version, root) = info.trim().split_once(' ').unwrap_or(("", ""));
    if let Some(updated) = current_checkpoint(&common::json(&path, 100_000), version, root) {
        match common::atomic_json(&path, &updated) {
            Ok(()) => println!("{}", filled(
                "Noted Docker's version ({version}), which a reinstalled Linux needs to run the apps again.",
                &[("version", &Technical(&version))],
            )),
            Err(e) => println!("{}", filled(
                "NekoServer couldn't note Docker's version ({version}): {error}",
                &[("version", &Technical(&version)), ("error", &e)],
            )),
        }
    }
}
/// The checkpoint with the running Docker version, when it describes this Docker store
/// and names another version; None: nothing to change (or no checkpoint at all).
fn current_checkpoint(saved: &Value, version: &str, root: &str) -> Option<Value> {
    // A package suffix is part of the version (openSUSE's Docker says "29.7.2_ce").
    let plausible = !version.is_empty()
        && version
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b".-+~_".contains(&c));
    if saved["format"] != "neko-host-checkpoint-v1"
        || saved["docker_root"] != root
        || !plausible
        || saved["docker_version"] == version
    {
        return None;
    }
    let mut updated = saved.clone();
    updated["docker_version"] = json!(version);
    Some(updated)
}
/// The nightly app backup's message when the drive the backups are on (`drive`,
/// backup::backups_drive) is too full: what is free and what is needed.
/// `backup::make_room` adds what became of the older app backups.
fn short_of_space(drive: &str, have: u128, needed: u128) -> String {
    let gb = |b: u128| format!("{:.1}", b as f64 / (1u64 << 30) as f64);
    filled(
        "The {drive} is too full for the nightly app backup. It has {free} GB free, and about {needed} GB is needed for the app files, plus 2 GB that always stays free",
        &[
            ("drive", &drive),
            ("free", &gb(have)),
            ("needed", &gb(needed)),
        ],
    )
}
/// Whether a container's mount is one this backup accounts for: read-only, the app's
/// own folder (`own`, which it copies), or a bind of the media library or a folder in
/// it, on either drive (the library is not the app backup's to copy). A folder inside the
/// library counts too: with the music on the media drive, qBittorrent binds the music
/// downloads folder there beside the library itself, and refusing that bind would stop
/// every nightly app backup.
fn covered(mount: &Value, own: &Path, drives: &[&Path]) -> bool {
    if mount["RW"] != true {
        return true;
    }
    let source = Path::new(mount["Source"].as_str().unwrap_or(""));
    mount["Type"] == "bind"
        && (source == own
            || drives
                .iter()
                .any(|drive| source.starts_with(drive.join("library"))))
}
/// The drives a library may be on: the SSD, the media drive, and wherever the settings
/// place the films or the music.
fn library_drives(cfgpath: &Path, data: &Path, media: &Path) -> Vec<PathBuf> {
    let cfg = common::json(cfgpath, 64000);
    let mut drives = vec![data.to_path_buf(), media.to_path_buf()];
    for what in ["movies", "music"] {
        if let Ok(root) = common::files_root(&cfg, what) {
            if !drives.contains(&root) {
                drives.push(root);
            }
        }
    }
    drives
}
/// What a backup that was made still has to report: a count of backups to keep that was
/// refused (`refused`), and older backups removed early for room (`short`, from
/// `backup::short_history`). Both are said when both happened: the refused count alone
/// would say "no older backup was removed" on a night that removed some for room.
fn done_in_part(refused: Option<String>, short: Option<Value>) -> Option<Value> {
    let mut notes = vec![];
    if let Some(why) = refused {
        println!("{}", filled("{why}.", &[("why", &why)]));
        notes.push(json!(why));
    }
    notes.extend(
        short
            .as_ref()
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .cloned(),
    );
    (!notes.is_empty()).then(|| json!(notes))
}
/// The one container of app `name`, checked: its own, not paused or restarting, its
/// settings folder mounted where the app keeps them, and no writable state elsewhere
/// (that would make a backup silently incomplete). Returns its row for the journal.
fn app_container(name: &str, data: &Path, library_drives: &[&Path]) -> Result<Value> {
    let project = format!("label=com.docker.compose.project=neko-{name}");
    let service = format!("label=com.docker.compose.service={name}");
    let ids = docker(&[
        "ps",
        "-aq",
        "--no-trunc",
        "--filter",
        &project,
        "--filter",
        &service,
    ])?;
    let ids = ids.split_whitespace().collect::<Vec<_>>();
    if ids.len() != 1 {
        return Err(Error::new(
            "This app should have exactly one container, and Docker shows another number",
        ));
    }
    let v = inspect(ids[0])?;
    if !identity(&v, name, ids[0])
        || v["State"]["Paused"] == true
        || v["State"]["Restarting"] == true
    {
        return Err(Error::new(
            "The app is restarting or paused, or its container is not the one setup made",
        ));
    }
    let expected = data.join("appdata").join(name);
    let mounts = v["Mounts"]
        .as_array()
        .ok_or_else(|| Error::new("Docker didn't say which folders the container uses"))?;
    let destination = match name {
        "seerr" => "/app/config",
        "navidrome" => "/data",
        _ => "/config",
    };
    if !mounts.iter().any(|m| {
        m["Type"] == "bind"
            && m["Source"] == expected.to_string_lossy().as_ref()
            && m["Destination"] == destination
    }) {
        return Err(Error::new(
            "Its container doesn't use the app's settings folder",
        ));
    }
    if mounts
        .iter()
        .any(|m| !covered(m, &expected, library_drives))
    {
        return Err(Error::new(
            "Its container writes to a place outside the folders the backup saves",
        ));
    }
    Ok(
        json!({"id":ids[0],"service":name,"image":v["Image"],"was_running":v["State"]["Running"]==true}),
    )
}
/// No container that is not one of the apps writes into a selected app's settings.
fn no_other_writer(containers: &[Value], names: &[String], data: &Path) -> Result<()> {
    let all = docker(&["ps", "-aq", "--no-trunc"])?;
    for id in all.split_whitespace() {
        if containers.iter().any(|r| r["id"] == id) {
            continue;
        }
        let v = inspect(id)?;
        let mounts = v["Mounts"]
            .as_array()
            .ok_or_else(|| Error::new("Docker didn't say which folders the container uses"))?;
        for m in mounts.iter().filter(|m| m["RW"] == true) {
            let source = PathBuf::from(m["Source"].as_str().unwrap_or(""));
            if names.iter().any(|n| {
                let p = data.join("appdata").join(n);
                source.starts_with(&p) || p.starts_with(&source)
            }) {
                return Err(Error::new(
                    "Another Docker container writes to an app's settings folder, so the backup would not be complete",
                ));
            }
        }
    }
    Ok(())
}
/// The running apps stopped, and every app checked to have stopped cleanly: never a copy of
/// a half write. An app ended by force at the limit gets one second try first (clean_stop).
fn stop_cleanly(
    ctl: &dyn clean_stop::Control,
    running: &[Value],
    containers: &[Value],
) -> Result<()> {
    let apps: Vec<(&str, &str)> = running.iter().map(app_and_id).collect();
    if let Some((app, ending)) = clean_stop::stop_all(ctl, &apps)? {
        return Err(not_stopped(app, ending));
    }
    // Every app once more, after the second tries: also those that did not run before.
    for row in containers {
        let (app, id) = app_and_id(row);
        let ending = clean_stop::ending(&named(app, ctl.state(id))?);
        let ended_before = row["was_running"] != true && ending != Ending::StillRunning;
        if ending != Ending::Clean && !ended_before {
            return Err(not_stopped(app, ending));
        }
    }
    Ok(())
}
/// The app a row of the record names, and its container.
fn app_and_id(row: &Value) -> (&str, &str) {
    let text = |key: &str| row[key].as_str().unwrap_or("");
    (text("service"), text("id"))
}
/// Why no media app is backed up when `app` did not stop cleanly. Short: the report keeps
/// 300 characters, and an app that does not start again is said after it.
fn not_stopped(app: &str, ending: Ending) -> Error {
    let sentence = match ending {
        Ending::StillRunning => "{app} was still running after it was stopped. The media apps were not backed up this time, and their earlier backups stay",
        Ending::OutOfMemory => "{app} did not shut down cleanly: it ran out of memory. The media apps were not backed up this time, and their earlier backups stay",
        Ending::NeverCameUp => "{app} did not shut down cleanly: it was ended by force. NekoServer started it for a second try, but it did not respond. The media apps were not backed up this time, and their earlier backups stay",
        Ending::KilledTwice => "{app} did not shut down cleanly: it was ended by force, also on a second try. The media apps were not backed up this time, and their earlier backups stay",
        Ending::Killed | Ending::Clean => "{app} did not shut down cleanly: it was ended by force. The media apps were not backed up this time, and their earlier backups stay",
    };
    Error::of(
        ErrorKind::AppNotStopped,
        &filled(sentence, &[("app", &crate::apps::app_name(app))]),
    )
}
/// `result`, with the app it is about named before its error, so the dashboard says
/// which app to look at.
pub(crate) fn named<T>(app: &str, result: Result<T>) -> Result<T> {
    result.map_err(|e| {
        Error::new(&filled(
            "{app}: {error}",
            &[("app", &crate::apps::app_name(app)), ("error", &e)],
        ))
    })
}
/// Every listed file copied into the snapshot's payload, with its checksum recorded.
fn copy_listed(files: &mut [Value], data: &Path, payload: &Path) -> Result<()> {
    for row in files {
        let rel = PathBuf::from(row["path"].as_str().unwrap());
        let target = payload.join(&rel);
        if row["kind"] == "directory" {
            common::directory(&target, 0o700)?;
        } else {
            common::directory(target.parent().unwrap(), 0o700)?;
            row["sha256"] = json!(copy_file(&data.join(&rel), &target)?);
        }
    }
    Ok(())
}
/// The record of the apps the backup stops, for the resume. The resume leaves an app
/// running that was started after the record was written, so the record is written again
/// before the apps started for a second try are stopped once more: cut off there, they may
/// still be stopping, and they are started again like the others.
fn note_stopped(running: &[Value]) -> Result<()> {
    common::atomic_json(
        Path::new(*JOURNAL),
        &json!({"format": RESUME_FORMAT, "containers": running}),
    )
}
fn snapshot(
    cfgpath: &Path,
    data: &Path,
    media: &Path,
    names: &[String],
) -> Result<backup::Outcome> {
    let mut containers = vec![];
    let mut running = vec![];
    let library_drives = library_drives(cfgpath, data, media);
    let library_drives: Vec<&Path> = library_drives.iter().map(PathBuf::as_path).collect();
    for name in names {
        let row = named(name, app_container(name, data, &library_drives))?;
        if row["was_running"] == true {
            running.push(row.clone());
        }
        containers.push(row);
    }
    no_other_writer(&containers, names, data)?;
    common::directory(Path::new("/etc/nekoserver-backups"), 0o700)?;
    note_stopped(&running)?;
    // A resume that failed on an earlier record is not this one's: cleared, so the
    // dashboard's buttons start the resume for this record (apps::waits_for).
    common::probe(
        &["systemctl", "reset-failed", "nekoserver-app-resume.service"],
        15,
    );
    let result = (|| {
        let docker = clean_stop::Docker {
            docker,
            before_second_stop: &|| note_stopped(&running),
        };
        stop_cleanly(&docker, &running, &containers)?;
        backup::guard(cfgpath, data, media)?;
        // A HDD that drops out mid-run stops it (see common::expect_drive).
        let _hdd = common::expect_drive(media)?;
        let root = media.join("backups/media-applications");
        common::directory(&root, 0o700)?;
        // Existing backup destination must also be private; do not silently chmod it.
        if fs::metadata(&root)?.mode() & 0o077 != 0 || fs::metadata(&root)?.uid() != 0 {
            return Err(Error::new(
                "Other accounts on this server can read the app backup folder, so NekoServer does not use it",
            ));
        }
        // Half-made snapshots of runs that failed or were cut off go first (each is as
        // big as a whole snapshot), then room is made for this one.
        common::clear_leftovers(&root, true)?;
        crate::usb_app_settings::clear_aside(&root, Path::new(backup::USB_LOCK))?;
        let settings = common::json(cfgpath, 64000);
        let devices = Devices::of(&settings, data)?;
        let mut files = vec![];
        let mut skipped = vec![];
        listing(data, names, &devices, &mut files, &mut skipped)?;
        let needed = files
            .iter()
            .map(|r| r["size"].as_u64().unwrap_or(0) as u128)
            .sum::<u128>()
            + common::RESERVE;
        let drive = backup::backups_drive(&settings);
        // Those from before the apps drive was replaced are never removed (origin.rs).
        let held = origin::Held::new("apps", origin::apps(data)?, data);
        let kept = held.snapshots_reported(&root)?;
        let removed = backup::make_room(&root, needed, &kept, &|have| {
            short_of_space(&drive, have, needed)
        })
        .map_err(|short| held.taking_room(short, &root, &kept))?;
        // From here a failure comes after older snapshots may have been removed for room:
        // it says so (`failed_after_room`), not only why it failed.
        let made = (|| -> Result<(u64, Option<String>)> {
            let stage = backup::stage_snapshot(&root)?;
            let payload = &stage.payload;
            copy_listed(&mut files, data, payload)?;
            // Containers are stopped, but installer and settings files can still have
            // other writers. List everything again: a file that changed, appeared or went
            // away since the first listing makes this snapshot inconsistent.
            unchanged_since_listing(data, names, &devices, &files, &skipped)?;
            verify_staged(payload, &files)?;
            let manifest = json!({"format":"neko-media-snapshot-v1","version":VERSION,"created_at":common::now(),"containers":containers,"files":files,"skipped":skipped,"storage":common::json(cfgpath,64000)["storage"],"origin":held.stamp()});
            // 1 to 7, or the earlier count setup marked; a count that is neither
            // removes nothing and is reported.
            let settings = common::json(cfgpath, 64000);
            let (keep, refused) = backup::keep_count(
                &settings["app_backup"]["keep_snapshots"],
                &settings["app_backup"]["earlier"],
                "app_backup",
            );
            backup::publish_snapshot(
                &root,
                &stage,
                &files,
                || backup::guard(cfgpath, data, media),
                &manifest,
                keep,
                &kept,
            )?;
            Ok((keep, refused))
        })();
        let (keep, refused) =
            made.map_err(|error| backup::failed_after_room(&root, &removed, error))?;
        // Snapshots removed early for room, leaving fewer than the settings keep: the
        // run is done in part, so the dashboard says the history is shorter.
        let short = backup::short_history(&root, &removed, keep)?;
        Ok(done_in_part(refused, short))
    })();
    let partial = common::first_error(result, resume())?;
    Ok(backup::Outcome { partial })
}
#[cfg(test)]
mod tests {
    use super::*;
    use crate::clean_stop::fake::*;
    use std::os::unix::fs::DirBuilderExt;
    /// Apps or Samba a cut-off run left stopped are started inside the night's run, so
    /// one that does not start is written in the report instead of leaving it "running".
    #[test]
    fn a_failed_resume_is_written_in_the_nights_report() {
        let source = include_str!("app_snapshot.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        assert!(run.find("execute_with(").unwrap() < run.find("resume()?").unwrap());
        let source = include_str!("host_snapshot.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        assert!(run.find("execute_with(").unwrap() < run.find("resume()?").unwrap());
    }
    /// A new record of stopped apps clears the resume's failure on an earlier one, so
    /// the dashboard does not say "starting them again failed too" from an old night.
    #[test]
    fn a_new_record_clears_an_old_failed_resume() {
        let source = include_str!("app_snapshot.rs");
        let body = &source[source.find("\nfn snapshot(").unwrap()..];
        let written = body.find("note_stopped(&running)?;").unwrap();
        let cleared = body
            .find(r#"["systemctl", "reset-failed", "nekoserver-app-resume.service"]"#)
            .unwrap();
        assert!(written < cleared && cleared < body.find("stop_cleanly(").unwrap());
    }
    /// A server with every media app has them all started again after its backup.
    #[test]
    fn a_journal_that_names_every_media_app_is_not_damaged() {
        let row = |app: &&str| json!({"service": app, "id": "a".repeat(64), "was_running": true});
        let mut rows: Vec<Value> = SERVICES.iter().map(row).collect();
        let journal = |rows: &[Value]| json!({"format": RESUME_FORMAT, "containers": rows});
        assert_eq!(journal_rows(&journal(&rows)).unwrap(), &rows);
        // More rows than there are apps, or another format, is no journal of the backup's.
        rows.push(rows[0].clone());
        assert!(journal_rows(&journal(&rows)).is_err());
        assert!(journal_rows(&json!({"format": "other", "containers": []})).is_err());
    }
    /// Never in the middle of a drive move or Drives change, nor at a boot after one was
    /// cut off: those jobs are not refused while the record is there. So the night's run
    /// asks before it stops the apps, never only after, which would leave them stopped.
    #[test]
    fn the_resume_waits_for_a_drives_job() {
        let source = include_str!("app_snapshot.rs");
        let resume = &source[source.find("fn resume() ").unwrap()..];
        assert!(
            resume.find("drive_return::drives_job()").unwrap()
                < resume.find("restart(service, id").unwrap()
        );
        let run = &source[source.find("pub fn run(").unwrap()..];
        let asked = run.find("drive_return::drives_job()").unwrap();
        assert!(asked < run.find("None => snapshot(").unwrap());
    }
    /// Nextcloud alone is enough for the nightly job; with neither Nextcloud nor a media
    /// app, it is refused.
    #[test]
    fn nextcloud_alone_is_backed_up_each_night() {
        let only_cloud = json!({"media": {"services": []}, "nextcloud": true});
        assert_eq!(selected(&only_cloud).unwrap(), Vec::<String>::new());
        let neither = json!({"media": {"services": []}, "nextcloud": false});
        assert_eq!(
            selected(&neither).unwrap_err().to_string(),
            "No app that this backup covers is set up on this server"
        );
        // An older settings file has no "nextcloud": the same as false.
        let before = json!({"media": {"services": []}});
        assert_eq!(
            selected(&before).unwrap_err().to_string(),
            "No app that this backup covers is set up on this server"
        );
        let both = json!({"media": {"services": ["sonarr", "radarr"]}, "nextcloud": true});
        assert_eq!(selected(&both).unwrap(), ["sonarr", "radarr"]);
    }
    /// A Nextcloud backup that was not made makes the night "done in part" in plain
    /// words; the media apps' outcome is kept as it was.
    #[test]
    fn a_missed_nextcloud_backup_leaves_the_other_apps_backup_as_it_is() {
        let ok = || Some(Ok(backup::Outcome { partial: None }));
        let full = || Err(Error::new("disk full"));
        let missed = "Nextcloud was not backed up tonight: disk full. The backup of your other apps is not affected. The Nextcloud backup tries again the next night";
        assert!(with_cloud(ok(), Ok(None)).unwrap().partial.is_none());
        assert_eq!(
            with_cloud(ok(), full()).unwrap().partial,
            Some(json!([missed]))
        );
        let short = Some(Ok(backup::Outcome {
            partial: Some(json!(["2 older backups were removed for room"])),
        }));
        assert_eq!(
            with_cloud(short, full()).unwrap().partial,
            Some(json!(["2 older backups were removed for room", missed]))
        );
        let failed = with_cloud(
            Some(Err(Error::new("Application did not shut down cleanly"))),
            full(),
        );
        assert_eq!(
            failed.unwrap_err().to_string(),
            format!("Application did not shut down cleanly. Also: {missed}")
        );
        assert_eq!(
            with_cloud(Some(Err(Error::new("x"))), Ok(None))
                .unwrap_err()
                .to_string(),
            "x"
        );
    }
    /// With Nextcloud alone, its failure fails the night, so the job turns overdue and
    /// no words speak of other apps.
    #[test]
    fn nextcloud_alone_fails_the_night_when_its_backup_fails() {
        assert_eq!(
            with_cloud(None, Err(Error::new("Database dump failed")))
                .unwrap_err()
                .to_string(),
            "Database dump failed"
        );
        assert!(with_cloud(None, Ok(None)).unwrap().partial.is_none());
        assert_eq!(
            with_cloud(None, Ok(Some("1 older backup was removed for room".into())))
                .unwrap()
                .partial,
            Some(json!(["1 older backup was removed for room"]))
        );
    }
    /// An app that stops the night's backup is named, so the person knows which to look at.
    #[test]
    fn an_app_that_stops_the_night_is_named() {
        let row = json!({"id": "gone", "service": "sonarr", "was_running": false});
        assert_eq!(
            stop_cleanly(&FakeDocker::default(), &[], &[row])
                .unwrap_err()
                .to_string(),
            "Sonarr: Docker doesn't know this container any more"
        );
    }
    fn app(service: &str) -> Value {
        json!({"id": service, "service": service, "was_running": true})
    }
    /// One forced stop no longer costs the night's backup; a second one does, and nothing
    /// is copied from an app whose last stop was not clean.
    #[test]
    fn only_an_app_that_does_not_stop_cleanly_in_the_end_fails_the_backup() {
        let rows = [app("sonarr"), app("bazarr")];
        let stopped = |endings: &[Value], silent: &[&str]| {
            let mut docker = FakeDocker::ending(&[("bazarr", endings)]);
            docker.silent = silent.iter().map(|id| id.to_string()).collect();
            stop_cleanly(&docker, &rows, &rows)
        };
        assert!(stopped(&[], &[]).is_ok());
        assert!(stopped(&[killed()], &[]).is_ok());
        let kept = "The media apps were not backed up this time, and their earlier backups stay";
        for (endings, silent, why) in [
            (
                vec![killed(), killed()],
                vec![],
                "Bazarr did not shut down cleanly: it was ended by force, also on a second try",
            ),
            (
                vec![out_of_memory()],
                vec![],
                "Bazarr did not shut down cleanly: it ran out of memory",
            ),
            (
                vec![killed()],
                vec!["bazarr"],
                "Bazarr did not shut down cleanly: it was ended by force. NekoServer started it for a second try, but it did not respond",
            ),
        ] {
            let error = stopped(&endings, &silent).unwrap_err();
            assert_eq!(error.to_string(), format!("{why}. {kept}"));
            assert!(error.is(ErrorKind::AppNotStopped));
        }
    }
    /// The last look is at every app, after the second tries. An app that did not run
    /// before is only checked not to run now: how it ended back then is not this backup's.
    #[test]
    fn every_app_is_looked_at_again_after_the_second_tries() {
        let off = json!({"id": "radarr", "service": "radarr", "was_running": false});
        let rows = [app("bazarr"), off];
        let running = &rows[..1];
        let with_radarr = |state: Value| {
            let docker = FakeDocker::ending(&[("bazarr", &[killed()])]);
            docker.states.borrow_mut().insert("radarr".into(), state);
            stop_cleanly(&docker, running, &rows)
        };
        assert!(with_radarr(killed()).is_ok());
        let error = with_radarr(json!({"Running": true})).unwrap_err();
        assert!(error
            .to_string()
            .starts_with("Radarr was still running after it was stopped"));
    }
    /// Cut off during the second stop, the app looks started since the record was written,
    /// and the resume would leave it to a stop Docker is still finishing. So the record is
    /// newer than that start.
    #[test]
    fn the_record_is_written_again_before_an_app_is_stopped_a_second_time() {
        let docker = FakeDocker::ending(&[("bazarr", &[killed()])]);
        stop_cleanly(&docker, &[app("bazarr")], &[app("bazarr")]).unwrap();
        let asked = docker.asked();
        let again = ["start bazarr", "wait for bazarr", "note", "stop bazarr"];
        assert_eq!(asked[1..], again);
        let source = include_str!("app_snapshot.rs");
        let body = &source[source.find("\nfn snapshot(").unwrap()..];
        assert!(body.contains("before_second_stop: &|| note_stopped(&running)"));
    }
    /// The report says the apps run again only when no record of stopped apps is left.
    #[test]
    fn the_apps_are_said_to_run_again_only_when_no_record_stands() {
        let root = scratch("started");
        let (apps, nextcloud) = (root.join("app.json"), root.join("nextcloud.json"));
        assert!(all_started([&apps, &nextcloud]));
        for record in [&apps, &nextcloud] {
            fs::write(record, b"{}").unwrap();
            assert!(!all_started([&apps, &nextcloud]));
            fs::remove_file(record).unwrap();
        }
        let _ = fs::remove_dir_all(root);
    }
    /// The report names the part that failed as its step, whichever part ran last.
    #[test]
    fn the_step_of_a_failed_night_is_the_part_that_failed() {
        const NEXTCLOUD: &str = "backing up Nextcloud";
        let step = std::cell::RefCell::new(String::new());
        let stage = |what: &str| *step.borrow_mut() = what.to_string();
        let killed = || Err(not_stopped("bazarr", Ending::KilledTwice));
        let made = || Ok(backup::Outcome { partial: None });
        let cloud = |result: Result<Option<String>>| {
            stage(NEXTCLOUD);
            result
        };
        let failed = both_parts(&stage, Some(killed), || cloud(Ok(None)));
        assert!(failed.unwrap_err().is(ErrorKind::AppNotStopped));
        assert_eq!(*step.borrow(), "backing up the media apps");
        // Both failed: the media apps' failure is the reason said first, and its kind stays.
        let both = both_parts(&stage, Some(killed), || cloud(Err(Error::new("disk full"))));
        assert!(both.unwrap_err().is(ErrorKind::AppNotStopped));
        assert_eq!(*step.borrow(), "backing up the media apps");
        assert!(both_parts(&stage, Some(made), || cloud(Ok(None))).is_ok());
        // Nextcloud alone on the server.
        let none: Option<fn() -> Result<backup::Outcome>> = None;
        assert!(both_parts(&stage, none, || cloud(Err(Error::new("no")))).is_err());
        assert_eq!(*step.borrow(), NEXTCLOUD);
    }
    /// An app that did not start again either is still said within the 300 characters the
    /// report keeps, whatever the first failure was.
    #[test]
    fn the_reason_leaves_room_for_an_app_that_did_not_start_again() {
        for ending in [
            Ending::StillRunning,
            Ending::OutOfMemory,
            Ending::Killed,
            Ending::KilledTwice,
            Ending::NeverCameUp,
        ] {
            let down = Error::new(&filled(
                "Some apps that the backup stopped did not start again. {problems}. NekoServer tries again on its own",
                &[("problems", &"qBittorrent: It did not start again")],
            ));
            let stopped: Result<()> = Err(not_stopped("qbittorrent", ending));
            let error = common::first_error(stopped, Err(down)).unwrap_err();
            let saved = common::sanitize(&error.to_string());
            assert!(saved.contains("stopped did not start again"), "{saved}");
        }
    }
    #[test]
    fn a_night_with_docker_stopped_says_so_and_what_to_do() {
        // With Docker stopped, the Backups card says so and how to start it, not only
        // "Application Docker operation failed".
        let said = docker_failed("Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?\n");
        assert!(
            said.starts_with("Docker, which runs the apps, was not running"),
            "{said}"
        );
        assert!(said.contains("sudo systemctl start docker"), "{said}");
        // Anything else Docker says is kept after the old words.
        assert_eq!(
            docker_failed("Error response from daemon: No such container: 0123\n"),
            "A Docker command for the apps failed: Error response from daemon: No such container: 0123"
        );
        assert_eq!(docker_failed(""), "A Docker command for the apps failed");
    }
    fn dir(path: &Path) {
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(path)
            .unwrap();
    }
    fn scratch(name: &str) -> PathBuf {
        let root =
            crate::testkit::temp_dir().join(format!("neko-app-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        dir(&root);
        root
    }
    /// A file that another program writes during the copy is named in the reason, with
    /// the next step, not only "Application file changed during snapshot".
    #[test]
    fn a_file_written_during_the_copy_is_named() {
        let root = scratch("written");
        let source = root.join("sonarr.db");
        fs::write(&source, vec![7u8; 4 << 20]).unwrap();
        let done = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let writer = {
            let (done, source) = (done.clone(), source.clone());
            std::thread::spawn(move || {
                while !done.load(std::sync::atomic::Ordering::Relaxed) {
                    let mut file = fs::OpenOptions::new().append(true).open(&source).unwrap();
                    file.write_all(b"row\n").unwrap();
                    std::thread::sleep(std::time::Duration::from_micros(200));
                }
            })
        };
        // Each try copies while the writer appends; one that happened to see no write
        // between its two looks is tried again.
        let said = (0..50).find_map(|n| {
            copy_file(&source, &root.join(format!("copy-{n}")))
                .err()
                .map(|e| e.to_string())
        });
        done.store(true, std::sync::atomic::Ordering::Relaxed);
        writer.join().unwrap();
        let said = said.expect("the writer changed the file during a copy");
        assert!(said.contains(&source.display().to_string()), "{said}");
        assert!(said.contains("the next run tries again"), "{said}");
        // A name with a line break is kept whole in the reason.
        let odd = changed_while_copied(Path::new("/srv/nekoserver/appdata/x/two\nlines.db"));
        let reason = common::sanitize(&odd);
        assert!(
            reason.starts_with("/srv/nekoserver/appdata/x/two\\nlines.db changed"),
            "{reason}"
        );
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn an_app_set_up_again_is_started_instead_of_blocking_backups() {
        let (old, new) = ("a".repeat(64), "b".repeat(64));
        assert_eq!(found(&old, &[old.as_str()]), Found::Same);
        // Re-created since the backup stopped it: its one container now is started.
        assert_eq!(found(&old, &[new.as_str()]), Found::Replaced(new.clone()));
        // None, or several: nothing is guessed, and the message says what to do.
        assert_eq!(found(&old, &[]), Found::Unclear(0));
        assert_eq!(
            found(&old, &[new.as_str(), "c".repeat(64).as_str()]),
            Found::Unclear(2)
        );
        // Started again since the backup stopped it: left running. Still running from
        // before (a stop Docker is finishing) or never started: stopped, then started.
        let stopped_at = std::time::UNIX_EPOCH + std::time::Duration::from_secs(1_800_000_000);
        let at =
            |started: &str, running| json!({"State": {"Running": running, "StartedAt": started}});
        assert!(running_since(
            &at("2027-02-01T00:00:00.5Z", true),
            stopped_at
        ));
        assert!(!running_since(
            &at("2026-12-01T00:00:00Z", true),
            stopped_at
        ));
        assert!(!running_since(
            &at("2027-02-01T00:00:00Z", false),
            stopped_at
        ));
        assert!(!running_since(
            &at("0001-01-01T00:00:00Z", true),
            stopped_at
        ));
        for count in [0, 2] {
            let said = unclear("sonarr", count);
            assert!(said.contains("nekoserver-app-resume.service"), "{said}");
        }
        assert!(unclear("sonarr", 0).contains(*JOURNAL));
        assert!(unclear("sonarr", 2).contains("sudo docker ps -a"));
    }
    /// With the music on the media drive, qBittorrent's second writable bind (the music
    /// downloads folder in the media drive's library) is part of the library, not an
    /// unmanaged mount that would stop the nightly app backup.
    #[test]
    fn the_music_downloads_folder_on_the_media_drive_is_part_of_the_library() {
        let (data, media) = (Path::new("/srv/nekoserver"), Path::new("/mnt/media"));
        let own = data.join("appdata/qbittorrent");
        let bind = |source: &str, rw: bool| json!({"Type": "bind", "Source": source, "RW": rw});
        for source in [
            "/srv/nekoserver/appdata/qbittorrent",
            "/mnt/media/library",
            "/mnt/media/library/downloads/music",
            "/srv/nekoserver/library/downloads/music",
        ] {
            assert!(
                covered(&bind(source, true), &own, &[data, media]),
                "{source}"
            );
        }
        for source in [
            "/mnt/media/cloud/files",
            "/mnt/media/library-old",
            "/srv/nekoserver/appdata/sonarr",
            "/home/neko",
        ] {
            assert!(
                !covered(&bind(source, true), &own, &[data, media]),
                "{source}"
            );
            assert!(
                covered(&bind(source, false), &own, &[data, media]),
                "read-only"
            );
        }
        let volume = json!({"Type": "volume", "Source": "/mnt/media/library", "RW": true});
        assert!(!covered(&volume, &own, &[data, media]));
    }
    /// With a refused count, the night's report still says which older backups were
    /// removed to make room, not only "no older backup was removed".
    #[test]
    fn a_refused_count_does_not_hide_what_was_removed_for_room() {
        let refused = Some("the count is wrong".to_string());
        let short = Some(json!(["2 older application snapshots were removed"]));
        assert_eq!(
            done_in_part(refused.clone(), short.clone()),
            Some(json!([
                "the count is wrong",
                "2 older application snapshots were removed"
            ]))
        );
        assert_eq!(
            done_in_part(refused, None),
            Some(json!(["the count is wrong"]))
        );
        assert_eq!(done_in_part(None, short.clone()), short);
        assert_eq!(done_in_part(None, None), None);
    }
    #[test]
    fn a_full_hdd_message_says_what_is_free_and_needed() {
        let mut c = json!({"media_mount": "/mnt/media", "storage": {"d4": {"uuid": "d4"}}});
        let said = short_of_space(&backup::backups_drive(&c), 1 << 29, 3 << 30);
        assert!(said.contains("(/mnt/media) is too full"), "{said}");
        // The backups moved to Extra drive d4: the message names d4, where space is short.
        c["locations"]["backups"] = json!("d4");
        let said = short_of_space(&backup::backups_drive(&c), 1 << 29, 3 << 30);
        assert!(said.contains("The Extra drive d4 (/mnt/"), "{said}");
        assert!(
            said.contains("0.5 GB free, and about 3.0 GB is needed"),
            "{said}"
        );
    }
    #[test]
    fn the_checkpoint_follows_the_docker_the_os_updated_to() {
        let saved = json!({"format":"neko-host-checkpoint-v1","docker_version":"29.9.2","docker_root":"/srv/nekoserver/docker-engine","uid":1000});
        let updated =
            current_checkpoint(&saved, "30.1.0", "/srv/nekoserver/docker-engine").unwrap();
        assert_eq!(updated["docker_version"], "30.1.0");
        // Everything else is kept.
        assert_eq!(updated["uid"], 1000);
        // Same version, another store, no checkpoint or an odd answer: nothing written.
        assert!(current_checkpoint(&saved, "29.9.2", "/srv/nekoserver/docker-engine").is_none());
        assert!(current_checkpoint(&saved, "30.1.0", "/var/lib/docker").is_none());
        assert!(
            current_checkpoint(&json!({}), "30.1.0", "/srv/nekoserver/docker-engine").is_none()
        );
        assert!(current_checkpoint(&saved, "", "/srv/nekoserver/docker-engine").is_none());
        assert!(current_checkpoint(&saved, "30 1", "/srv/nekoserver/docker-engine").is_none());
        // openSUSE's package suffix is kept as it is.
        assert_eq!(
            current_checkpoint(&saved, "29.7.2_ce", "/srv/nekoserver/docker-engine").unwrap()
                ["docker_version"],
            "29.7.2_ce"
        );
    }
    /// A file's setuid/setgid bits are never recorded: the restore refuses any snapshot
    /// that has them, so recording them would make the night's backup unrestorable.
    #[test]
    fn a_files_setuid_and_setgid_bits_are_never_recorded() {
        use std::os::unix::fs::PermissionsExt;
        let data = scratch("set-id");
        dir(&data.join("appdata/jellyfin"));
        let tool = data.join("appdata/jellyfin/tool");
        fs::write(&tool, b"x").unwrap();
        fs::set_permissions(&tool, fs::Permissions::from_mode(0o6755)).unwrap();
        let shared = data.join("appdata/jellyfin");
        fs::set_permissions(&shared, fs::Permissions::from_mode(0o2775)).unwrap();
        let (mut out, mut skipped) = (vec![], vec![]);
        let device = fs::metadata(&data).unwrap().dev();
        entries(
            &data,
            Path::new("appdata/jellyfin"),
            device,
            &mut out,
            &mut skipped,
            false,
        )
        .unwrap();
        let mode = |name: &str| {
            out.iter().find(|e| e["path"] == name).unwrap()["mode"]
                .as_u64()
                .unwrap()
        };
        assert_eq!(mode("appdata/jellyfin/tool"), 0o755);
        assert_eq!(mode("appdata/jellyfin"), 0o2775); // a folder's setgid is kept (new files' group)
        let _ = fs::remove_dir_all(&data);
    }
    /// An app installed on another drive. Its settings folder is that drive's folder
    /// mounted at the usual place, so it is on another device than the app drive: the
    /// snapshot takes it rather than refusing it as "not a regular directory". With the
    /// drive away the app drive's empty folder shows there
    /// instead: that is never backed up as the app's settings, it stops the backup by name.
    #[test]
    fn an_app_on_another_drive_is_backed_up_from_that_drive_and_never_as_an_empty_folder() {
        let data = scratch("installed-elsewhere");
        for folder in [
            "appdata/jellyfin",
            "compose/jellyfin",
            "appdata/sonarr",
            "compose/sonarr",
        ] {
            dir(&data.join(folder));
        }
        fs::write(data.join("appdata/jellyfin/library.db"), b"films").unwrap();
        let names = vec!["jellyfin".to_string(), "sonarr".to_string()];
        let here = fs::metadata(&data).unwrap().dev();
        let elsewhere = fs::metadata("/proc").unwrap().dev();
        assert_ne!(here, elsewhere);
        let placed = |jellyfin: u64| Devices {
            data: here,
            apps: [("jellyfin".to_string(), jellyfin)].into(),
        };
        // The folder is on the drive the settings name: listed with its files.
        let (mut files, mut skipped) = (vec![], vec![]);
        listing(&data, &names, &placed(here), &mut files, &mut skipped).unwrap();
        assert!(files
            .iter()
            .any(|f| f["path"] == "appdata/jellyfin/library.db"));
        // The device its folder must be on is the app's own, not the app drive's: with the
        // app drive taken for another device, only the placed app's settings still pass.
        let other_app_drive = Devices {
            data: elsewhere,
            apps: [("jellyfin".to_string(), here)].into(),
        };
        let (mut files, mut skipped) = (vec![], vec![]);
        assert!(entries(
            &data,
            Path::new("appdata/jellyfin"),
            other_app_drive.settings("jellyfin"),
            &mut files,
            &mut skipped,
            false,
        )
        .is_ok());
        assert!(entries(
            &data,
            Path::new("appdata/sonarr"),
            other_app_drive.settings("sonarr"),
            &mut files,
            &mut skipped,
            false,
        )
        .is_err());
        // The drive is away: nothing is listed, and the reason names the app.
        let (mut files, mut skipped) = (vec![], vec![]);
        let error = listing(&data, &names, &placed(elsewhere), &mut files, &mut skipped)
            .unwrap_err()
            .to_string();
        assert!(
            error.starts_with("Jellyfin is installed on another drive"),
            "{error}"
        );
        assert!(error.contains("No app was backed up"), "{error}");
        assert!(files.is_empty());
        // The settings name the apps and their drive; one that is no drive is refused.
        let cfg = json!({"storage": {"d3": {"uuid": "u"}}, "installed": {"jellyfin": "media"}});
        assert!(Devices::of(&cfg, &data).is_err());
        assert_eq!(
            Devices::of(&json!({}), &data).unwrap().settings("jellyfin"),
            here
        );
        let _ = fs::remove_dir_all(data);
    }
    #[test]
    fn a_file_changed_after_listing_is_never_published() {
        let data = scratch("changed-after-listing");
        dir(&data.join("appdata/jellyfin"));
        dir(&data.join("compose/jellyfin"));
        fs::write(data.join("appdata/jellyfin/settings.xml"), b"a").unwrap();
        let names = vec!["jellyfin".to_string()];
        let device = fs::metadata(&data).unwrap().dev();
        let (mut files, mut skipped) = (vec![], vec![]);
        listing(
            &data,
            &names,
            &Devices::plain(device),
            &mut files,
            &mut skipped,
        )
        .unwrap();
        // Each entry keeps when it was last changed, for the restore to give back.
        let changed = fs::metadata(data.join("appdata/jellyfin/settings.xml")).unwrap();
        let row = files
            .iter()
            .find(|r| r["path"] == "appdata/jellyfin/settings.xml")
            .unwrap();
        assert_eq!(
            (row["mtime"].as_i64(), row["mtime_nsec"].as_i64()),
            (Some(changed.mtime()), Some(changed.mtime_nsec()))
        );
        assert!(files
            .iter()
            .all(|r| r["mtime"].is_i64() && r["mtime_nsec"].is_i64()));
        // Another program rewrites the file before it is copied: 1 byte -> 18 bytes.
        fs::write(
            data.join("appdata/jellyfin/settings.xml"),
            b"rewritten settings",
        )
        .unwrap();
        let payload = data.join("stage");
        for row in &mut files {
            let rel = PathBuf::from(row["path"].as_str().unwrap());
            if row["kind"] == "directory" {
                dir(&payload.join(&rel));
            } else {
                row["sha256"] = json!(copy_file(&data.join(&rel), &payload.join(&rel)).unwrap());
            }
        }
        let error =
            unchanged_since_listing(&data, &names, &Devices::plain(device), &files, &skipped)
                .unwrap_err()
                .to_string();
        assert!(error.contains("settings.xml"), "{error}");
        let error = verify_staged(&payload, &files).unwrap_err().to_string();
        assert!(
            error.contains("didn't match its own list of files"),
            "{error}"
        );
        // Nothing changed: both checks pass.
        let (mut files, mut skipped) = (vec![], vec![]);
        fs::remove_dir_all(&payload).unwrap();
        listing(
            &data,
            &names,
            &Devices::plain(device),
            &mut files,
            &mut skipped,
        )
        .unwrap();
        for row in &mut files {
            let rel = PathBuf::from(row["path"].as_str().unwrap());
            if row["kind"] == "directory" {
                dir(&payload.join(&rel));
            } else {
                row["sha256"] = json!(copy_file(&data.join(&rel), &payload.join(&rel)).unwrap());
            }
        }
        unchanged_since_listing(&data, &names, &Devices::plain(device), &files, &skipped).unwrap();
        verify_staged(&payload, &files).unwrap();
        let _ = fs::remove_dir_all(data);
    }
    /// A NekoServer job that runs for the first time while the copy is made leaves Python's
    /// compiled files in the release folder. That is no change, and they are not kept.
    #[test]
    fn python_writing_its_compiled_files_meanwhile_is_no_change() {
        let data = scratch("python-cache");
        let release = data.join("installer/releases/v1");
        dir(&release);
        fs::write(release.join("host.py"), b"program").unwrap();
        let devices = Devices::plain(fs::metadata(&data).unwrap().dev());
        let (mut files, mut skipped) = (vec![], vec![]);
        listing(&data, &[], &devices, &mut files, &mut skipped).unwrap();
        dir(&release.join("__pycache__"));
        fs::write(release.join("__pycache__/host.cpython-315.pyc"), b"pyc").unwrap();
        crate::testkit::set_times(&release, 1_000_000_000);
        unchanged_since_listing(&data, &[], &devices, &files, &skipped).unwrap();
        // Any other new file still is one.
        fs::write(release.join("new.py"), b"program").unwrap();
        assert!(unchanged_since_listing(&data, &[], &devices, &files, &skipped).is_err());
        let _ = fs::remove_dir_all(data);
    }
    #[test]
    fn docker_stop_gets_more_time_than_the_app_has_to_stop() {
        assert_eq!(time_limit(&["stop", "--time", "120", "abc"]), 180);
        assert_eq!(time_limit(&["inspect", "abc"]), 120);
    }
    #[test]
    fn unusual_entries_are_skipped_not_fatal() {
        let root = scratch("skip");
        let app = root.join("appdata/sonarr");
        dir(&app.join("logs"));
        fs::write(app.join("config.xml"), b"<Config/>").unwrap();
        fs::write(app.join("logs/sonarr.txt"), b"log").unwrap();
        dir(&app.join("MediaCover/1"));
        fs::write(app.join("MediaCover/1/poster.jpg"), b"jpg").unwrap();
        std::os::unix::fs::symlink("/etc/passwd", app.join("link")).unwrap();
        fs::hard_link(app.join("config.xml"), app.join("config.hardlink")).unwrap();
        let socket = std::os::unix::net::UnixListener::bind(app.join("ipc.sock")).unwrap();
        let device = fs::metadata(&root).unwrap().dev();
        let (mut files, mut skipped) = (vec![], vec![]);
        entries(
            &root,
            Path::new("appdata/sonarr"),
            device,
            &mut files,
            &mut skipped,
            false,
        )
        .unwrap();
        let names: Vec<&str> = files.iter().map(|f| f["path"].as_str().unwrap()).collect();
        assert!(names.contains(&"appdata/sonarr/config.xml"));
        assert!(names.contains(&"appdata/sonarr/config.hardlink"));
        assert!(names.contains(&"appdata/sonarr/logs/sonarr.txt"));
        assert!(!names
            .iter()
            .any(|n| n.ends_with("link") && !n.ends_with("hardlink")));
        assert_eq!(
            skipped,
            vec![
                json!({"path":"appdata/sonarr/MediaCover","reason":"cache the app rebuilds"}),
                json!({"path":"appdata/sonarr/ipc.sock","reason":"special file"}),
                json!({"path":"appdata/sonarr/link","reason":"symlink"}),
            ]
        );
        drop(socket);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn too_many_files_names_the_app_that_holds_them() {
        let data = scratch("too-many");
        dir(&data.join("appdata/jellyfin/metadata"));
        dir(&data.join("appdata/sonarr"));
        dir(&data.join("compose/jellyfin"));
        dir(&data.join("compose/sonarr"));
        for n in 0..MOST_FILES - 10 {
            fs::write(
                data.join("appdata/jellyfin/metadata").join(n.to_string()),
                b"",
            )
            .unwrap();
        }
        for n in 0..20 {
            fs::write(data.join("appdata/sonarr").join(n.to_string()), b"").unwrap();
        }
        let names = vec!["jellyfin".to_string(), "sonarr".to_string()];
        let device = fs::metadata(&data).unwrap().dev();
        let (mut files, mut skipped) = (vec![], vec![]);
        let error = listing(
            &data,
            &names,
            &Devices::plain(device),
            &mut files,
            &mut skipped,
        )
        .unwrap_err()
        .to_string();
        assert!(error.starts_with("The apps'"), "{error}");
        assert_eq!(files.len(), MOST_FILES + 1, "the walk stops at the limit");
        assert!(error.contains(&format!("{} (", data.join("appdata/jellyfin").display())));
        fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn jellyfin_pictures_are_left_out_only_when_there_are_too_many() {
        let root = scratch("jellyfin");
        let app = root.join("appdata/jellyfin");
        dir(&app.join("data/metadata/library/A"));
        dir(&root.join("compose/jellyfin"));
        fs::write(app.join("data/jellyfin.db"), b"db").unwrap();
        fs::write(app.join("data/metadata/library/A/poster.jpg"), b"jpg").unwrap();
        let names = vec!["jellyfin".to_string()];
        let devices = Devices::plain(fs::metadata(&root).unwrap().dev());
        let (mut files, mut skipped) = (vec![], vec![]);
        let listed = |files: &[Value], path: &str| files.iter().any(|f| f["path"] == path);
        let poster = "appdata/jellyfin/data/metadata/library/A/poster.jpg";
        // A picture chosen with "Edit images" cannot be downloaded again: it is kept.
        listing(&root, &names, &devices, &mut files, &mut skipped).unwrap();
        assert!(listed(&files, poster));
        assert_eq!(skipped, Vec::<Value>::new());
        // Too many to keep: the pictures are left out, said so, and the rest is backed up.
        for n in 0..MOST_FILES {
            fs::write(app.join("data/metadata/library/A").join(n.to_string()), b"").unwrap();
        }
        listing(&root, &names, &devices, &mut files, &mut skipped).unwrap();
        assert!(listed(&files, "appdata/jellyfin/data/jellyfin.db"));
        assert!(!listed(&files, poster));
        assert_eq!(skipped.len(), 1);
        assert_eq!(skipped[0]["path"], JELLYFIN_PICTURES);
        assert!(skipped[0]["reason"]
            .as_str()
            .unwrap()
            .contains("Edit images"));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn symlinked_application_folder_is_still_refused() {
        let root = scratch("top");
        dir(&root.join("real"));
        dir(&root.join("appdata"));
        std::os::unix::fs::symlink(root.join("real"), root.join("appdata/sonarr")).unwrap();
        let device = fs::metadata(&root).unwrap().dev();
        let (mut files, mut skipped) = (vec![], vec![]);
        assert!(entries(
            &root,
            Path::new("appdata/sonarr"),
            device,
            &mut files,
            &mut skipped,
            false,
        )
        .is_err());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn nightly_retention_keeps_newest_complete_snapshots() {
        let root = scratch("prune");
        for name in [
            "snapshot-100-1",
            "snapshot-900-1",
            "snapshot-1000-1",
            "snapshot-50-1",
            ".snapshot-10-1.partial",
            "snapshot-20-1",
            "notes",
        ] {
            dir(&root.join(name));
            if name != "snapshot-20-1" {
                fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
            }
        }
        let removed = common::prune_snapshots(&root, 2, None, &[]).unwrap();
        assert_eq!(removed, ["snapshot-50-1", "snapshot-100-1"]);
        let mut left: Vec<String> = fs::read_dir(&root)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .collect();
        left.sort();
        // Newest two complete ones, plus everything that is not a complete snapshot.
        assert_eq!(
            left,
            [
                ".snapshot-10-1.partial",
                "notes",
                "snapshot-1000-1",
                "snapshot-20-1",
                "snapshot-900-1"
            ]
        );
        assert!(common::prune_snapshots(&root, 0, None, &[])
            .unwrap()
            .is_empty());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_clock_jump_never_deletes_the_snapshot_just_made() {
        // Keep 1; a snapshot dated far in the future exists; today's sorts as oldest.
        let root = scratch("clock");
        for name in ["snapshot-99999999999999999-1", "snapshot-1000-7"] {
            dir(&root.join(name));
            fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
        }
        let removed = common::prune_snapshots(&root, 1, Some("snapshot-1000-7"), &[]).unwrap();
        assert_eq!(removed, ["snapshot-99999999999999999-1"]);
        assert!(root.join("snapshot-1000-7/manifest.json").is_file());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_snapshot_dated_ahead_counts_as_the_oldest() {
        // Keep 3: one made while the clock was far ahead must not outlive the real ones
        // (it would look newest for years, leaving a single real backup).
        let root = scratch("ahead");
        for name in [
            "snapshot-100-1",
            "snapshot-200-1",
            "snapshot-300-1",
            "snapshot-99999999999999999-1",
            "snapshot-400-1",
        ] {
            dir(&root.join(name));
            fs::write(root.join(name).join("manifest.json"), b"{}").unwrap();
        }
        let removed = common::prune_snapshots(&root, 3, Some("snapshot-400-1"), &[]).unwrap();
        assert_eq!(removed, ["snapshot-99999999999999999-1", "snapshot-100-1"]);
        assert!(root.join("snapshot-200-1").is_dir() && root.join("snapshot-300-1").is_dir());
        fs::remove_dir_all(root).unwrap();
    }
}
/// Tests for the helper of `snapshot` that needs no Docker.
#[cfg(test)]
mod split_helpers {
    use super::*;

    #[test]
    fn every_listed_file_and_folder_is_copied_with_its_checksum() {
        let root = crate::testkit::temp_dir().join(format!("neko-app-copy-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let data = root.join("ssd");
        fs::create_dir_all(data.join("appdata/jellyfin/empty")).unwrap();
        fs::write(data.join("appdata/jellyfin/settings.xml"), "<a/>").unwrap();
        let mut files = vec![
            json!({"path": "appdata/jellyfin", "kind": "directory"}),
            json!({"path": "appdata/jellyfin/empty", "kind": "directory"}),
            json!({"path": "appdata/jellyfin/settings.xml", "kind": "file"}),
        ];
        let payload = root.join("payload");
        copy_listed(&mut files, &data, &payload).unwrap();
        assert!(payload.join("appdata/jellyfin/empty").is_dir());
        assert_eq!(
            fs::read(payload.join("appdata/jellyfin/settings.xml")).unwrap(),
            b"<a/>"
        );
        assert_eq!(
            files[2]["sha256"],
            common::digest(&data.join("appdata/jellyfin/settings.xml")).unwrap()
        );
        // A folder gets no checksum.
        assert!(files[0].get("sha256").is_none() && files[1].get("sha256").is_none());
        fs::remove_dir_all(root).unwrap();
    }
}
