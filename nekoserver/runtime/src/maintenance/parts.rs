//! The parts beside the apps, which follow their makers' releases with the apps' update
//! rules (MONTHLY-MAINTENANCE.md, "Parts beside the apps"): Tailscale (Family Nest's two
//! machines), rest-server (Family Nest's backup service) and Ollama (Ask Neko).
//!
//! The daily check downloads a new image under a part's tag and notes it with the day it
//! was first seen, as it does an app's (updates.rs): the same settle days, the same rule
//! for a new major, the same rows on the Updates page. None of the parts keeps data an
//! image changes (a Tailscale machine's identity, the family members' slots and Ollama's
//! models stay where they are), so there is no snapshot: the way back is the image the
//! part ran before, by its ID. The tag always names the image the part runs (the check
//! puts it back at once after a download), so every `docker compose up` (setup, the
//! nest's tick) starts that one, never one that is not checked yet.
//!
//! One rule for every update (`install`): the part's checks pass as it runs now; the new
//! image is tagged and the part's projects start from it again; the checks pass again, or
//! the previous image is tagged, started and checked once more.
use super::{compose, docker, image_id};
use crate::common::{self, Error, Result};
use crate::nest::machine::{Machine, LIBRARY, NEST};
use crate::words::{filled, Technical};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

/// A part: its service's name in its projects (also its row on the Updates page), what it
/// is called in what is said (as the page's PART_NAMES), the maker's tag it follows (the
/// image line of its Compose file), and whether its image's version label is the maker's
/// version. Ollama's names only the Ubuntu it is built on (24.04), so it is shown by the
/// day it was built, and a new Ubuntu under it is not taken for a new major version of
/// Ollama that would wait for you.
pub(crate) struct Part {
    pub(crate) name: &'static str,
    what: &'static str,
    pub(super) image: &'static str,
    labelled: bool,
}
pub(crate) static PARTS: [Part; 3] = [
    Part {
        name: "tailscale",
        what: "Tailscale (Family Nest's machines)",
        image: "tailscale/tailscale:stable",
        labelled: true,
    },
    Part {
        name: "rest-server",
        what: "Family Nest's backup service",
        image: "restic/rest-server:latest",
        labelled: true,
    },
    Part {
        name: "ollama",
        what: "Ollama (Ask Neko)",
        image: "ollama/ollama:latest",
        labelled: false,
    },
];
/// A Compose project setup writes for parts (compose/<folder>/compose.yaml on the SSD),
/// with the parts it runs.
pub(super) struct Project {
    folder: &'static str,
    name: &'static str,
    services: &'static [&'static str],
}
static PROJECTS: [Project; 3] = [
    Project {
        folder: "nekoserver-nest",
        name: "nekoserver-nest",
        services: &["tailscale", "rest-server"],
    },
    Project {
        folder: "nekoserver-library",
        name: "nekoserver-library",
        services: &["tailscale"],
    },
    Project {
        folder: "assistant",
        name: "neko-assistant",
        services: &["ollama"],
    },
];

/// What an update does on this server (`Docker`); the tests give a fake one.
pub(super) trait Server {
    fn running(&self, project: &Project) -> bool;
    /// Tag `id` as `part`'s image and start each of `projects` from it again.
    fn start(&self, part: &Part, id: &str, projects: &[&Project]) -> Result<()>;
    /// What `service`'s check compares with, read before anything changes.
    fn before(&self, project: &Project, service: &str) -> Result<Value>;
    /// `service` in `project` works as it did `before` (waiting while it starts).
    fn check(&self, project: &Project, service: &str, before: &Value) -> Result<()>;
    /// What the check left behind is taken away.
    fn tidy(&self, service: &str);
    /// The image ID `part`'s tag names now.
    fn image(&self, part: &Part) -> Result<String>;
    /// The maker's newest image downloaded under `part`'s tag.
    fn pull(&self, part: &Part) -> Result<()>;
    /// `part`'s tag put on the image `id` (nothing is started).
    fn tag(&self, part: &Part, id: &str) -> Result<()>;
    /// The image `id` the daily check downloaded for `part` is still on this PC.
    fn here(&self, part: &Part, id: &str) -> Result<()>;
    /// The nest started as its tick starts it, which it does not while a part's update is
    /// marked.
    fn start_nest(&self) -> Result<()>;
}

/// How an update of a part ended.
#[derive(Debug, PartialEq)]
pub(super) enum Outcome {
    Kept,
    /// Nothing was changed: why.
    NotTried(String),
    /// The new image failed its check (why), and the previous one runs again.
    Undone(String),
    /// The new image failed its check, and so did the previous one put back.
    Broken(String, String),
}

/// The projects running here that run `part`.
fn running(server: &dyn Server, part: &Part) -> Vec<&'static Project> {
    PROJECTS
        .iter()
        .filter(|p| p.services.contains(&part.name) && server.running(p))
        .collect()
}

/// The update of `part` from the image `old` to `new` (see the module's words). Every
/// service of each project started again is checked, not only the part: the nest's
/// backup service lives in its Tailscale machine's network.
pub(super) fn install(server: &dyn Server, part: &Part, old: &str, new: &str) -> Outcome {
    let projects = running(server, part);
    if projects.is_empty() {
        return Outcome::NotTried("It is not running on this server".into());
    }
    let checks: Vec<(&Project, &str)> = projects
        .iter()
        .flat_map(|p| p.services.iter().map(move |s| (*p, *s)))
        .collect();
    let mut before = vec![];
    let mut now = Ok(());
    for (project, service) in &checks {
        now = server.before(project, service).and_then(|b| {
            let checked = server.check(project, service, &b);
            before.push(b);
            checked
        });
        if now.is_err() {
            break;
        }
    }
    let tried = |id: &str| {
        server.start(part, id, &projects).and_then(|()| {
            checks
                .iter()
                .zip(&before)
                .try_for_each(|((p, s), b)| server.check(p, s, b))
        })
    };
    let why = |e: Error| e.to_string();
    let outcome = match now {
        Err(e) => Outcome::NotTried(filled(
            "The version that runs now does not pass its check: {why}",
            &[("why", &why(e))],
        )),
        Ok(()) => match tried(new) {
            Ok(()) => Outcome::Kept,
            Err(e) => match tried(old) {
                Ok(()) => Outcome::Undone(why(e)),
                Err(then) => Outcome::Broken(why(e), why(then)),
            },
        },
    };
    for (_, service) in checks.iter().take(before.len()) {
        server.tidy(service);
    }
    outcome
}

/// While a part's tag may name an image not checked yet (a download, an update), the
/// image it ran before: a run cut off there (a power cut) is put back to it by the next
/// job that holds the backups' lock (the resume service at boot, a check, an update or
/// monthly night), and the nest's tick starts nothing meanwhile. An update whose way back
/// failed leaves it too, so the next one tries the way back again.
/// One record per part, in this folder: one shared by every part was overwritten by the
/// next part's update (or the daily check's download) and then removed, so a part whose
/// way back had failed was never put back. The folder goes with its last record, so the
/// nest's tick reads "a part is changing" from it being there.
pub(crate) fn changing(data: &Path) -> PathBuf {
    data.join(crate::updates::FOLDER).join("part-updates")
}
fn record(data: &Path, part: &str) -> PathBuf {
    changing(data).join(format!("{part}.json"))
}
/// rc.12's single record, for every part: moved into the folder when it is first read.
fn single_record(data: &Path) -> PathBuf {
    data.join(crate::updates::FOLDER).join("part-update.json")
}
/// Whether a part's update is at work or left part-way (also by rc.12, whose single
/// record is not moved yet).
pub(crate) fn any_changing(data: &Path) -> bool {
    changing(data).exists() || single_record(data).exists()
}
fn mark(data: &Path, part: &Part, old: &str) -> Result<()> {
    common::directory(&changing(data), 0o700)?;
    common::atomic_json(
        &record(data, part.name),
        &json!({"part": part.name, "old": old}),
    )
}
fn unmark(data: &Path, part: &str) -> Result<()> {
    match std::fs::remove_file(record(data, part)) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e.into()),
        _ => {}
    }
    // Removed only when empty: another part's record keeps it.
    let _ = std::fs::remove_dir(changing(data));
    Ok(())
}
/// rc.12's single record moved to its part's own (a record already there is newer and
/// stays). One that names no part or no image is removed, as rc.12 removed it: nothing
/// can be put back from it.
fn move_single_record(data: &Path) -> Result<()> {
    let single = single_record(data);
    if !single.exists() {
        return Ok(());
    }
    let left = common::json(&single, 64_000);
    let part = PARTS.iter().find(|p| left["part"] == p.name);
    let old = left["old"].as_str().filter(|id| image_id(id));
    if let (Some(part), Some(old)) = (part, old) {
        if !record(data, part.name).exists() {
            mark(data, part, old)?;
        }
    }
    std::fs::remove_file(&single).map_err(Error::from)
}
/// The parts with a record, each with the image it ran before (None when its record
/// cannot be read). A write cut off part-way (common::atomic's `.neko-` file, which only
/// `mark` makes here) never became a record: the part was not changed yet, and it is
/// removed, or it would keep the folder, and so the nest's backup service, waiting.
fn marked(data: &Path) -> Vec<(&'static Part, Option<String>)> {
    let Ok(entries) = std::fs::read_dir(changing(data)) else {
        return vec![];
    };
    for entry in entries.flatten() {
        if entry.file_name().to_string_lossy().starts_with(".neko-") {
            let _ = std::fs::remove_file(entry.path());
        }
    }
    PARTS
        .iter()
        .filter(|p| record(data, p.name).exists())
        .map(|p| {
            let left = common::json(&record(data, p.name), 64_000);
            let old = left["old"].as_str().filter(|id| image_id(id));
            (p, old.map(str::to_string))
        })
        .collect()
}
/// Each part left part-way by a run that was cut off (or by an update whose way back
/// failed): its previous image tagged and started again, the backup service's check login
/// it may have left removed, and, once no part is left, the nest, which its tick left
/// alone meanwhile, started. Said, never a reason to stop the check or the night.
fn put_back_cut_off(server: &dyn Server, data: &Path) {
    if let Err(e) = move_single_record(data) {
        println!("{}", filled(
            "NekoServer couldn't read its record of an update that stopped half way: {error}. The next check for app updates tries again.",
            &[("error", &e)],
        ));
    }
    let left = marked(data);
    if left.is_empty() {
        return;
    }
    let mut all_back = true;
    for (part, old) in left {
        let put = match old {
            Some(old) => server.start(part, &old, &running(server, part)).map(|()| {
                server.tidy("rest-server");
                println!("{}", filled(
                    "{part}: an update that stopped half way was undone. The version it ran before is back.",
                    &[("part", &part.what)],
                ))
            }),
            // A record that names no image: nothing can be put back from it.
            None => Ok(()),
        };
        if let Err(e) = put.and_then(|()| unmark(data, part.name)) {
            all_back = false;
            println!("{}", filled(
                "{part}: an update that stopped half way couldn't be undone yet: {error}. The next check for app updates tries again.",
                &[("part", &part.what), ("error", &e)],
            ));
        }
    }
    if all_back {
        if let Err(e) = server.start_nest() {
            println!("{}", filled(
                "NekoServer couldn't start Family Nest again yet: {error}. It tries again within 10 minutes.",
                &[("error", &e)],
            ));
        }
    }
}

/// `put_back_cut_off` on this server, for the runs that finish what a cut-off one left.
pub(super) fn put_back(cfg: &Value, data: &Path) {
    put_back_cut_off(&Docker { cfg, data }, data);
}

/// The image ID `image` (a tag) names on this PC.
fn id_of(image: &str) -> Result<String> {
    let id = docker(&["image", "inspect", "--format", "{{.Id}}", image])?;
    let id = id.trim();
    match image_id(id) {
        true => Ok(id.to_string()),
        false => Err(Error::new(&filled(
            "NekoServer couldn't find {image} on your server",
            &[("image", &Technical(image))],
        ))),
    }
}
/// The image `part`'s tag names now, and the one the maker's tag names (downloaded). The
/// tag is put back on the first at once, so nothing starts the new one before its night.
fn download(server: &dyn Server, data: &Path, part: &Part) -> Result<(String, String)> {
    // A way back still to be made (the put-back before this failed) keeps its record:
    // a download would write over it and then remove it.
    if record(data, part.name).exists() {
        return Err(Error::new(
            "Its earlier update must be undone first. Each check for app updates tries this again",
        ));
    }
    let old = server.image(part)?;
    mark(data, part, &old)?;
    if let Err(e) = super::retry_transient(super::PULL_WAITS, super::sleep_seconds, || {
        server.pull(part)
    }) {
        // A download that failed moved nothing.
        unmark(data, part.name)?;
        return Err(e);
    }
    let new = server.image(part)?;
    if new != old {
        server.tag(part, &old)?;
    }
    unmark(data, part.name)?;
    Ok((old, new))
}
/// The size of the images the parts named run now (the room a download needs).
fn image_bytes(names: &[String]) -> Result<u64> {
    names
        .iter()
        .filter_map(|n| PARTS.iter().find(|p| p.name == n))
        .map(|p| {
            let size = docker(&["image", "inspect", "--format", "{{.Size}}", p.image])?;
            size.trim()
                .parse::<u64>()
                .map_err(|_| Error::new("NekoServer couldn't read how big the new version is"))
        })
        .sum()
}
fn model(part: &Part, id: &str) -> Value {
    json!({"services": {part.name: {"image": id}}})
}

/// The daily check of the parts running here: a new image under a part's tag is
/// downloaded and noted, as an app's new version is. Returns the parts running here (their
/// rows stay on the Updates page).
pub(super) fn look(
    cfg: &Value,
    data: &Path,
    pending: &mut Value,
    settle: u64,
    said: &mut Vec<String>,
) -> Result<Vec<String>> {
    let server = Docker { cfg, data };
    put_back_cut_off(&server, data);
    let mut here = vec![];
    for part in &PARTS {
        if running(&server, part).is_empty() {
            continue;
        }
        here.push(part.name.to_string());
        let room = super::drive_space(data);
        if let Some(why) = super::no_download_room(cfg, data, part.name, room, image_bytes) {
            println!(
                "{}",
                filled(
                    "{part}: {why} The next check tries again.",
                    &[("part", &part.what), ("why", &why)]
                )
            );
            said.push(filled(
                "{part}: {why}",
                &[("part", &part.what), ("why", &why)],
            ));
            continue;
        }
        let (old, new) = match download(&server, data, part) {
            Ok(found) => found,
            Err(e) => {
                println!("{}", filled(
                    "NekoServer couldn't check {part} for updates: {error}. The next check tries again.",
                    &[("part", &part.what), ("error", &e)],
                ));
                said.push(super::not_looked_for(part.name, &e.to_string()));
                continue;
            }
        };
        let now = super::image_version(&old, part.labelled);
        crate::updates::note_installed(pending, part.name, &now, common::now());
        if new == old {
            crate::updates::forget(data, pending, part.name)?;
            continue;
        }
        super::remember_images(data, std::slice::from_ref(&new));
        let candidate = model(part, &new);
        let sig = crate::updates::signature(&candidate);
        super::save_candidate(data, part.name, &sig, &candidate, None, None, None)?;
        let version = super::image_version(&new, part.labelled);
        super::note_found(data, pending, part.name, (&sig, &version), settle)?;
    }
    Ok(here)
}

/// The update night of the parts: each one with a version due (settled, or chosen on the
/// dashboard) is installed by `install`, after the apps (and after `resume` put back what
/// a cut-off run left). Returns how many of the failures it added were updates undone (the
/// night's verdict is made from them once every update has ended).
pub(super) fn update(
    cfg: &Value,
    data: &Path,
    done: &mut Vec<String>,
    failed: &mut super::Failures,
) -> Result<usize> {
    let night = || super::night(cfg);
    update_on(&Docker { cfg, data }, cfg, data, &night, done, failed)
}
/// `update` on `server`, while `night` says the night lasts.
fn update_on(
    server: &dyn Server,
    cfg: &Value,
    data: &Path,
    night: &dyn Fn() -> bool,
    done: &mut Vec<String>,
    failed: &mut super::Failures,
) -> Result<usize> {
    let mut undone = 0;
    let (pending, approved) = (
        crate::updates::pending(data),
        crate::updates::approved(data),
    );
    let (now, settle) = (common::now(), crate::updates::settle_days(cfg));
    let said = failed.len();
    for part in &PARTS {
        let Some(found) =
            super::waiting_version(data, &pending, &approved, part.name, now, settle, None)
        else {
            continue;
        };
        let sig = found["sig"].as_str().unwrap_or("");
        let name = format!("{} {}", part.what, found["version"].as_str().unwrap_or(""));
        if !night() {
            failed.push(
                part.name,
                filled(
                    "{part}: the night ended before its update could be installed, so it is updated on the next update night",
                    &[("part", &part.what)],
                ),
            );
            continue;
        }
        // Its earlier update's way back failed again just now (resume tried it): its
        // record must stay until that is done, and the next check tries it again.
        if record(data, part.name).exists() {
            failed.push(part.name, filled(
                "{name} was not installed: an earlier update of it couldn't be undone yet. The next check for app updates tries to undo it, and this update waits until then",
                &[("name", &name)],
            ));
            continue;
        }
        let saved = common::json(
            &crate::updates::candidate_folder(data, part.name, sig).join("candidate.json"),
            64_000,
        );
        let new = saved["images"][part.name].as_str().unwrap_or("");
        let old = match server.here(part, new).and_then(|()| server.image(part)) {
            Ok(old) => old,
            Err(e) => {
                failed.push(
                    part.name,
                    filled(
                        "{name} was not installed: {error}",
                        &[("name", &name), ("error", &e)],
                    ),
                );
                continue;
            }
        };
        println!("{}", filled(
            "Updating to {name} ({why}). NekoServer checks the version that runs now, starts the new one and checks it too. If a check fails, the previous version is put back.",
            &[
                ("name", &name),
                ("why", &super::why_installed(false, &found)),
            ],
        ));
        mark(data, part, &old)?;
        let outcome = install(server, part, &old, new);
        // A part left broken keeps its own record: the next check puts it back.
        if !matches!(outcome, Outcome::Broken(..)) {
            unmark(data, part.name)?;
        }
        match outcome {
            Outcome::Kept => {
                crate::updates::installed(data, part.name, sig)?;
                // The previous image is removed by the next check's clean-up.
                super::remember_images(data, &[old]);
                println!(
                    "{}",
                    filled(
                        "{name} was installed, and its checks passed.",
                        &[("name", &name)]
                    )
                );
                done.push(name);
            }
            Outcome::NotTried(why) => {
                failed.push(
                    part.name,
                    filled(
                        "{name} was not installed: {why}. The version that runs now stays. NekoServer tries again on the next update night",
                        &[("name", &name), ("why", &why)],
                    ),
                );
            }
            Outcome::Undone(why) => {
                crate::updates::unchoose(data, part.name, sig)?;
                undone += 1;
                failed.push(
                    part.name,
                    filled(
                        "{name} was not installed: {why}. The update was undone, and the previous version runs again",
                        &[("name", &name), ("why", &why)],
                    ),
                );
            }
            Outcome::Broken(why, then) => {
                failed.push(part.name, filled(
                    "{name} was not installed: {why}. The previous version was put back, but it failed its check too: {then}. The next check for app updates tries again to put it back",
                    &[("name", &name), ("why", &why), ("then", &then)],
                ));
            }
        }
    }
    // Each part's failure in a line of the night's log, as its success is.
    for failure in &failed.lines[said..] {
        println!("{}", filled("{failure}.", &[("failure", &failure)]));
    }
    Ok(undone)
}

/* ---------- the checks ---------- */

/// How long a part has to pass its check once it is started again, and how often it is
/// asked meanwhile (Tailscale needs a few seconds to reach its coordination server).
const CHECK_WAIT: Duration = Duration::from_secs(180);
const CHECK_EVERY: Duration = Duration::from_secs(5);
/// The login the backup service's check makes for itself, for the length of an update:
/// the nest keeps only the hashes of the slots' logins, so none of theirs can be tried.
/// With private repositories it reaches only its own folder, where there is nothing.
const CHECK_LOGIN: &str = "neko-update-check";

/// This server's Docker, Tailscale machines, backup service and Ollama.
struct Docker<'a> {
    cfg: &'a Value,
    data: &'a Path,
}
impl Docker<'_> {
    fn file(&self, project: &Project) -> PathBuf {
        self.data
            .join("compose")
            .join(project.folder)
            .join("compose.yaml")
    }
}
fn machine(project: &Project) -> &'static Machine {
    match project.folder {
        "nekoserver-library" => &LIBRARY,
        _ => &NEST,
    }
}
/// What `service` in `project` is called in what is said.
fn what(project: &Project, service: &str) -> &'static str {
    match service {
        "tailscale" => machine(project).what,
        _ => named(service).unwrap_or("This part"),
    }
}
/// A part's name in what is said, from its id (None: not a part).
pub(super) fn named(id: &str) -> Option<&'static str> {
    PARTS.iter().find(|p| p.name == id).map(|p| p.what)
}
impl Server for Docker<'_> {
    fn running(&self, project: &Project) -> bool {
        let file = self.file(project);
        file.is_file()
            && compose(&file, project.name, &["ps", "-q"]).is_ok_and(|ids| !ids.trim().is_empty())
    }
    fn start(&self, part: &Part, id: &str, projects: &[&Project]) -> Result<()> {
        self.tag(part, id)?;
        for project in projects {
            // Docker's own words are long: they go to the log, and the reason stays short
            // enough for the report to hold every part's.
            compose(
                &self.file(project),
                project.name,
                &["up", "-d", "--force-recreate"],
            )
            .map_err(|e| {
                println!("{}", filled(
                    "{project}: Docker said: {error}",
                    &[("project", &Technical(project.name)), ("error", &e)],
                ));
                Error::new(&filled(
                    "Docker couldn't start {project} on the new version. The log of this run has Docker's own words",
                    &[("project", &Technical(project.name))],
                ))
            })?;
        }
        Ok(())
    }
    fn before(&self, project: &Project, service: &str) -> Result<Value> {
        match service {
            "tailscale" => machine_reading(machine(project)).ok_or_else(|| {
                Error::new(&filled(
                    "{machine} is not responding",
                    &[("machine", &what(project, service))],
                ))
            }),
            "rest-server" => Ok(json!({"password": crate::nest::invite::secret(32)?})),
            _ => Ok(json!({"model": crate::assist::model(self.cfg, self.data)})),
        }
    }
    fn check(&self, project: &Project, service: &str, before: &Value) -> Result<()> {
        let started = Instant::now();
        // The backup service's login is made once a try reaches the container.
        let mut login_made = false;
        loop {
            let tried = match service {
                "tailscale" => same_machine(
                    what(project, service),
                    before,
                    &machine_reading(machine(project)).unwrap_or(Value::Null),
                ),
                "rest-server" => backup_service(before, &mut login_made),
                _ => model_answers(self.data, before),
            };
            match tried {
                Ok(()) => return Ok(()),
                Err(e) if started.elapsed() >= CHECK_WAIT => return Err(Error::new(&e)),
                Err(_) => std::thread::sleep(CHECK_EVERY),
            }
        }
    }
    fn tidy(&self, service: &str) {
        if service == "rest-server" {
            if let Err(e) = crate::nest::host::remove_login(&nest_settings()["host"], CHECK_LOGIN) {
                println!("{}", filled(
                    "NekoServer couldn't remove the login it made to check Family Nest's backup service: {error}. The next update removes it.",
                    &[("error", &e)],
                ));
            }
        }
    }
    fn image(&self, part: &Part) -> Result<String> {
        id_of(part.image)
    }
    fn pull(&self, part: &Part) -> Result<()> {
        docker(&["pull", part.image]).map(drop)
    }
    fn tag(&self, part: &Part, id: &str) -> Result<()> {
        docker(&["tag", id, part.image]).map(drop)
    }
    fn here(&self, part: &Part, id: &str) -> Result<()> {
        super::images_here(&model(part, id))
    }
    fn start_nest(&self) -> Result<()> {
        let settings = nest_settings();
        if settings == json!({}) {
            return Ok(()); // Family Nest is not set up here.
        }
        crate::nest::host::mount_all(&crate::nest::Place::from_settings(&settings)?, true)
    }
}

/// A Tailscale machine as its check compares it: connected or not, who it is, and what it
/// passes through. None when it is not responding.
fn machine_reading(machine: &Machine) -> Option<Value> {
    let status: Value =
        serde_json::from_str(&machine.tailscale(&["status", "--json"], 20)?).ok()?;
    let serve = machine
        .tailscale(&["serve", "status", "--json"], 20)
        .and_then(|said| serde_json::from_str(&said).ok())
        .unwrap_or(Value::Null);
    Some(
        json!({"state": status["BackendState"], "key": status["Self"]["PublicKey"],
        "id": status["Self"]["ID"], "serve": serve}),
    )
}
/// The machine is the one it was `before`: signed in as the same machine (its key and
/// its ID) when it was signed in, and passing through the same ports.
fn same_machine(machine: &str, before: &Value, now: &Value) -> std::result::Result<(), String> {
    if now.is_null() {
        return Err(filled(
            "{machine} is not responding",
            &[("machine", &machine)],
        ));
    }
    if before["state"] == "Running" {
        if now["state"] != "Running" {
            return Err(filled(
                "{machine} is not connected to Tailscale (its state is {state})",
                &[("machine", &machine), ("state", &Technical(&now["state"]))],
            ));
        }
        if now["key"] != before["key"] || now["id"] != before["id"] {
            return Err(filled(
                "{machine} is no longer the same Tailscale machine (its identity changed)",
                &[("machine", &machine)],
            ));
        }
    }
    if now["serve"] != before["serve"] {
        return Err(filled(
            "{machine} no longer uses the same ports",
            &[("machine", &machine)],
        ));
    }
    Ok(())
}

/// What setup wrote for Family Nest (the backup service's address, port and login tool).
fn nest_settings() -> Value {
    common::json(Path::new(common::shared("nest", "settings")), 1_000_000)
}
/// The backup service: the check's login made (once, `made`) with the slots' own tool in
/// the container that runs now, then asked for on the service's port with it and with a
/// wrong password.
fn backup_service(before: &Value, made: &mut bool) -> std::result::Result<(), String> {
    let host = &nest_settings()["host"];
    let password = before["password"].as_str().unwrap_or("");
    if !*made {
        crate::nest::host::add_login(host, CHECK_LOGIN, password).map_err(|e| {
            filled(
                "The login tool of Family Nest's backup service couldn't create a login: {error}",
                &[("error", &e)],
            )
        })?;
        *made = true;
    }
    let asked = |password: &str| {
        let login = crate::nest::invite::Invite {
            address: host["address"].as_str().unwrap_or("").to_string(),
            host_name: String::new(),
            port: u16::try_from(host["port"].as_u64().unwrap_or(0)).unwrap_or(0),
            user: CHECK_LOGIN.into(),
            password: password.into(),
            key: String::new(),
            quota_gb: 0,
            from: String::new(),
        };
        crate::nest::connect::login_answer(&login, Duration::from_secs(8))
    };
    let container = common::shared("nest", "container");
    let (_, args) = common::probe(&["docker", "top", container, "-o", "pid,args"], 20);
    backup_service_verdict(asked(password), asked("not-the-password"), &args)
}
/// The answers to the check's login (`right`) and a wrong password (`wrong`), and the
/// service's command line: logins in force, a login of its own tool taken, append-only
/// and private repositories.
fn backup_service_verdict(
    right: Option<u16>,
    wrong: Option<u16>,
    args: &str,
) -> std::result::Result<(), String> {
    let (Some(right), Some(wrong)) = (right, wrong) else {
        return Err("Family Nest's backup service is not responding on its port".into());
    };
    if wrong != 401 {
        return Err(filled(
            "Family Nest's backup service accepted a wrong password or didn't check it (it answered {code}), so the logins of the family spaces are not being checked",
            &[("code", &Technical(wrong))],
        ));
    }
    if matches!(right, 401 | 403) || right >= 500 {
        return Err(filled(
            "Family Nest's backup service refused a login made with its own tool (it answered {code})",
            &[("code", &Technical(right))],
        ));
    }
    match ["--append-only", "--private-repos"]
        .into_iter()
        .find(|flag| !args.split_whitespace().any(|w| w == *flag))
    {
        Some(flag) => Err(filled(
            "Family Nest's backup service runs without {flag}, a protection it needs",
            &[("flag", &Technical(flag))],
        )),
        None => Ok(()),
    }
}

/// Ollama: its model (the one setup chose, in `before`) answers a short question; with no
/// model downloaded yet, its API answers.
fn model_answers(data: &Path, before: &Value) -> std::result::Result<(), String> {
    let have = crate::assist::ollama_models(crate::assist::OLLAMA);
    let model = before["model"]
        .as_str()
        .filter(|m| crate::assist::model_missing(data, m, have.as_deref()).is_none());
    let answer = |model: &str| {
        crate::assist::stream(
            crate::assist::OLLAMA,
            model,
            crate::assist::threads(data),
            &json!([{"role": "user", "content": "Answer with one word: are you ready?"}]),
            &crate::assist::LIMITS,
            &|| true,
            &mut |_| {},
        )
    };
    ollama_verdict(have.is_some(), model, &answer)
}
fn ollama_verdict(
    answers: bool,
    model: Option<&str>,
    answer: &dyn Fn(&str) -> std::result::Result<String, String>,
) -> std::result::Result<(), String> {
    if !answers {
        return Err("Ollama is not responding".into());
    }
    match model.map(|m| (m, answer(m))) {
        None => Ok(()),
        Some((_, Ok(said))) if !said.trim().is_empty() => Ok(()),
        Some((m, Ok(_))) => Err(filled(
            "Ollama's AI model {model} gave an empty answer",
            &[("model", &Technical(m))],
        )),
        Some((m, Err(e))) => Err(filled(
            "Ollama's AI model {model} did not answer: {error}",
            &[("model", &Technical(m)), ("error", &e)],
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    /// A server whose parts give, with each image, the readings `reading` says, checked
    /// with the real verdicts.
    struct Fake {
        running: Vec<&'static str>,
        /// The image each part runs ("old" until it is started from another).
        images: RefCell<std::collections::BTreeMap<String, String>>,
        reading: fn(&str, &str) -> Value,
        log: RefCell<Vec<String>>,
        start_fails_with: Vec<String>,
        pull_fails: bool,
        /// Downloaded images that are not on this PC any more.
        gone: Vec<&'static str>,
        /// Every service reads the image Tailscale runs.
        as_tailscale: bool,
    }
    impl Fake {
        fn new(running: &[&'static str], reading: fn(&str, &str) -> Value) -> Fake {
            Fake {
                running: running.to_vec(),
                images: RefCell::default(),
                reading,
                log: RefCell::new(vec![]),
                start_fails_with: vec![],
                pull_fails: false,
                gone: vec![],
                as_tailscale: false,
            }
        }
        fn log(&self) -> Vec<String> {
            self.log.borrow().clone()
        }
        fn now(&self, part: &str) -> String {
            let part = if self.as_tailscale { "tailscale" } else { part };
            self.images
                .borrow()
                .get(part)
                .cloned()
                .unwrap_or("old".into())
        }
        fn set(&self, part: &str, image: &str) {
            self.images.borrow_mut().insert(part.into(), image.into());
        }
    }
    impl Server for Fake {
        fn running(&self, project: &Project) -> bool {
            self.running.contains(&project.name)
        }
        fn start(&self, part: &Part, id: &str, projects: &[&Project]) -> Result<()> {
            let names: Vec<&str> = projects.iter().map(|p| p.name).collect();
            self.log
                .borrow_mut()
                .push(format!("start {id} {}", names.join(" ")));
            if self.start_fails_with.iter().any(|f| f == id) {
                return Err(Error::new("Docker refused"));
            }
            self.set(part.name, id);
            Ok(())
        }
        fn before(&self, _: &Project, service: &str) -> Result<Value> {
            Ok((self.reading)(service, &self.now(service)))
        }
        fn check(&self, project: &Project, service: &str, before: &Value) -> Result<()> {
            let now = (self.reading)(service, &self.now(service));
            let verdict = match service {
                "tailscale" => same_machine("The nest", before, &now),
                "rest-server" => backup_service_verdict(
                    now["right"].as_u64().map(|c| c as u16),
                    now["wrong"].as_u64().map(|c| c as u16),
                    now["args"].as_str().unwrap_or(""),
                ),
                _ => ollama_verdict(true, Some("qwen3.5:4b"), &|_| {
                    now["answer"]
                        .as_str()
                        .map(str::to_string)
                        .ok_or_else(|| "the AI assistant stopped answering".to_string())
                }),
            };
            verdict.map_err(|e| Error::new(&e))
        }
        fn tidy(&self, service: &str) {
            self.log.borrow_mut().push(format!("tidy {service}"));
        }
        fn start_nest(&self) -> Result<()> {
            self.log.borrow_mut().push("start the nest".into());
            Ok(())
        }
        fn image(&self, part: &Part) -> Result<String> {
            Ok(self.now(part.name))
        }
        fn pull(&self, part: &Part) -> Result<()> {
            self.log.borrow_mut().push(format!("pull {}", part.name));
            match self.pull_fails {
                true => Err(Error::new("no such image")),
                false => Ok(()),
            }
        }
        fn tag(&self, _: &Part, id: &str) -> Result<()> {
            self.log.borrow_mut().push(format!("tag {id}"));
            Ok(())
        }
        fn here(&self, _: &Part, id: &str) -> Result<()> {
            match self.gone.contains(&id) {
                true => Err(Error::new(
                    "the image the daily check downloaded is not on this PC any more",
                )),
                false => Ok(()),
            }
        }
    }
    /// An image ID as Docker gives them.
    fn id(c: char) -> String {
        format!("sha256:{}", c.to_string().repeat(64))
    }
    fn scratch(name: &str) -> PathBuf {
        let data =
            crate::testkit::temp_dir().join(format!("neko-parts-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&data);
        data
    }
    /// A settled version of each of `parts` waits, with its downloaded image `new`.
    fn waiting(data: &Path, parts: &[(&str, &str)]) {
        let mut pending = json!({"format": "neko-pending-updates-v1", "apps": {}});
        for (i, (name, new)) in parts.iter().enumerate() {
            let sig = format!("{:016x}", i + 1);
            pending["apps"][name] = json!([{"sig": sig, "version": "1.1", "first_seen": 0.0}]);
            let folder = crate::updates::candidate_folder(data, name, &sig);
            std::fs::create_dir_all(&folder).unwrap();
            std::fs::write(
                folder.join("candidate.json"),
                json!({"images": {*name: new}}).to_string(),
            )
            .unwrap();
        }
        crate::updates::save_pending(data, &pending).unwrap();
    }
    fn part(name: &str) -> &'static Part {
        PARTS.iter().find(|p| p.name == name).unwrap()
    }
    const WORKING: &str = "rest-server --path /data --htpasswd-file /auth/.htpasswd --append-only --private-repos --listen :8765";
    /// Each image as the tests know them: "old" and "new" work, the others fail one way.
    fn reading(service: &str, image: &str) -> Value {
        let key = if image == "new-identity" {
            "nodekey:b"
        } else {
            "nodekey:a"
        };
        match service {
            "tailscale" => json!({"state": "Running", "key": key, "id": "n1", "serve": {}}),
            "rest-server" => match image {
                "new-open" => json!({"right": 404, "wrong": 404, "args": WORKING}),
                "new-flags" => {
                    json!({"right": 404, "wrong": 401, "args": "rest-server --path /data"})
                }
                _ => json!({"right": 404, "wrong": 401, "args": WORKING}),
            },
            _ => match image {
                "new-mute" => json!({}),
                _ => json!({"answer": "Ready"}),
            },
        }
    }

    #[test]
    fn a_new_image_that_passes_its_check_is_kept() {
        let fake = Fake::new(&["nekoserver-nest", "nekoserver-library"], reading);
        assert_eq!(
            install(&fake, part("tailscale"), "old", "new"),
            Outcome::Kept
        );
        assert_eq!(
            fake.log(),
            [
                "start new nekoserver-nest nekoserver-library",
                "tidy tailscale",
                "tidy rest-server",
                "tidy tailscale"
            ]
        );
    }

    #[test]
    fn a_tailscale_machine_with_a_new_identity_goes_back_to_the_previous_image() {
        let fake = Fake::new(&["nekoserver-nest"], reading);
        let outcome = install(&fake, part("tailscale"), "old", "new-identity");
        assert!(
            matches!(&outcome, Outcome::Undone(why) if why.contains("no longer the same Tailscale machine")),
            "{outcome:?}"
        );
        assert_eq!(fake.now("tailscale"), "old");
        assert_eq!(
            fake.log()[..2],
            [
                "start new-identity nekoserver-nest",
                "start old nekoserver-nest"
            ]
        );
    }

    #[test]
    fn a_backup_service_that_lets_anyone_in_or_lost_its_rules_goes_back() {
        for (new, said) in [
            ("new-open", "a wrong password"),
            ("new-flags", "without --append-only"),
        ] {
            let fake = Fake::new(&["nekoserver-nest"], reading);
            let outcome = install(&fake, part("rest-server"), "old", new);
            assert!(
                matches!(&outcome, Outcome::Undone(why) if why.contains(said)),
                "{new}: {outcome:?}"
            );
            assert_eq!(fake.now("rest-server"), "old");
        }
    }

    #[test]
    fn a_failed_check_names_the_service() {
        let fake = Fake::new(&["nekoserver-nest"], reading);
        assert_eq!(
            install(&fake, part("rest-server"), "old", "new-flags"),
            Outcome::Undone(
                "Family Nest's backup service runs without --append-only, a protection it needs"
                    .into()
            )
        );
        // The nest's backup service fails after Tailscale's update (both read Tailscale's
        // image here): it is named.
        let mut fake = Fake::new(&["nekoserver-nest"], |service, image| match service {
            "rest-server" => reading(service, image.replace("new", "new-open").as_str()),
            _ => reading(service, image),
        });
        fake.as_tailscale = true;
        let outcome = install(&fake, part("tailscale"), "old", "new");
        assert!(
            matches!(&outcome, Outcome::Undone(why) if why.starts_with("Family Nest's backup service accepted a wrong password or didn't check it (it answered 404)")),
            "{outcome:?}"
        );
    }

    #[test]
    fn an_ollama_whose_model_no_longer_answers_goes_back() {
        let fake = Fake::new(&["neko-assistant"], reading);
        let outcome = install(&fake, part("ollama"), "old", "new-mute");
        assert!(
            matches!(&outcome, Outcome::Undone(why) if why.contains("did not answer")),
            "{outcome:?}"
        );
        assert_eq!(
            fake.log(),
            [
                "start new-mute neko-assistant",
                "start old neko-assistant",
                "tidy ollama"
            ]
        );
    }

    #[test]
    fn nothing_changes_when_the_check_fails_before_the_update_or_nothing_runs() {
        let fake = Fake::new(&["neko-assistant"], reading);
        fake.set("ollama", "new-mute");
        let outcome = install(&fake, part("ollama"), "new-mute", "new");
        assert!(matches!(outcome, Outcome::NotTried(_)), "{outcome:?}");
        assert_eq!(fake.log(), ["tidy ollama"]);
        let idle = Fake::new(&[], reading);
        assert_eq!(
            install(&idle, part("tailscale"), "old", "new"),
            Outcome::NotTried("It is not running on this server".into())
        );
        assert!(idle.log().is_empty());
    }

    #[test]
    fn a_way_back_that_fails_too_is_broken_not_undone() {
        let mut fake = Fake::new(&["neko-assistant"], reading);
        fake.start_fails_with = vec!["old".into()];
        let outcome = install(&fake, part("ollama"), "old", "new-mute");
        assert!(matches!(outcome, Outcome::Broken(..)), "{outcome:?}");
    }

    #[test]
    fn a_run_cut_off_part_way_is_put_back_to_the_previous_image() {
        let data = scratch("cut");
        let old = id('a');
        mark(&data, part("tailscale"), &old).unwrap();
        let fake = Fake::new(&["nekoserver-library"], reading);
        put_back_cut_off(&fake, &data);
        assert_eq!(
            fake.log(),
            [
                format!("start {old} nekoserver-library"),
                "tidy rest-server".into(),
                // The nest, its containers left only made by the cut, is not running.
                "start the nest".into()
            ]
        );
        assert!(!any_changing(&data));
        // Nothing left: nothing is done.
        put_back_cut_off(&fake, &data);
        assert_eq!(fake.log().len(), 3);
        let _ = std::fs::remove_dir_all(&data);
    }

    /// Two parts left part-way (a power cut at boot finds both): each is put back from its
    /// own record, and the nest is started once, when none is left. One whose way back
    /// fails keeps its record, and the nest still waits for it.
    #[test]
    fn two_parts_left_part_way_are_each_put_back_from_their_own_record() {
        let data = scratch("two");
        mark(&data, part("tailscale"), &id('a')).unwrap();
        mark(&data, part("ollama"), &id('b')).unwrap();
        let mut fake = Fake::new(&["nekoserver-nest", "neko-assistant"], reading);
        fake.start_fails_with = vec![id('b')];
        put_back_cut_off(&fake, &data);
        assert!(!record(&data, "tailscale").exists());
        assert!(record(&data, "ollama").exists());
        assert!(any_changing(&data));
        assert!(!fake.log().contains(&"start the nest".to_string()));
        fake.start_fails_with.clear();
        put_back_cut_off(&fake, &data);
        assert_eq!(
            fake.log()[fake.log().len() - 3..],
            [
                format!("start {} neko-assistant", id('b')),
                "tidy rest-server".into(),
                "start the nest".into()
            ]
        );
        assert!(!any_changing(&data));
        let _ = std::fs::remove_dir_all(&data);
    }

    /// rc.12 kept one record for every part: it is put back from as before, and moved.
    #[test]
    fn rc12s_single_record_is_still_put_back() {
        let data = scratch("rc12");
        std::fs::create_dir_all(single_record(&data).parent().unwrap()).unwrap();
        std::fs::write(
            single_record(&data),
            json!({"part": "rest-server", "old": id('c')}).to_string(),
        )
        .unwrap();
        assert!(any_changing(&data));
        let fake = Fake::new(&["nekoserver-nest"], reading);
        put_back_cut_off(&fake, &data);
        assert_eq!(fake.log()[0], format!("start {} nekoserver-nest", id('c')));
        assert!(!any_changing(&data));
        let _ = std::fs::remove_dir_all(&data);
    }

    /// The update night with two parts due: the first is left broken (its update failed,
    /// and so did its previous image), the second is kept. The first's record survives the
    /// second's update, and the next check puts it back, as the night's report promised.
    #[test]
    fn a_part_left_broken_is_put_back_after_the_next_parts_update() {
        let data = scratch("broken-then-kept");
        waiting(&data, &[("tailscale", "new-identity"), ("ollama", "new")]);
        let mut fake = Fake::new(&["nekoserver-nest", "neko-assistant"], reading);
        fake.set("tailscale", &id('a'));
        fake.start_fails_with = vec![id('a')];
        let (mut done, mut failed) = (vec![], super::super::Failures::default());
        let cfg = json!({});
        update_on(&fake, &cfg, &data, &|| true, &mut done, &mut failed).unwrap();
        assert_eq!(done, ["Ollama (Ask Neko) 1.1"]);
        // Each line names the part it is about, for the next Update now.
        assert_eq!(failed.apps, ["tailscale"]);
        assert!(
            failed.lines[0].contains("The next check for app updates tries again to put it back"),
            "{failed:?}"
        );
        assert!(record(&data, "tailscale").exists());
        assert!(!record(&data, "ollama").exists());
        fake.start_fails_with.clear();
        put_back_cut_off(&fake, &data);
        assert!(fake
            .log()
            .contains(&format!("start {} nekoserver-nest", id('a'))));
        assert!(!any_changing(&data));
        let _ = std::fs::remove_dir_all(&data);
    }

    /// How a part's update ends in `the_nights_verdict_does_not_depend_on_the_order`.
    #[derive(Clone, Copy, Debug, PartialEq)]
    enum Ends {
        Kept,
        Undone,
        NotTried,
        Unreadable,
        NightEnded,
        Broken,
    }
    /// Tailscale then Ollama on one update night, each ending every way: the night reads as
    /// "undone, everything runs as before" only when every failure was an update undone,
    /// whichever came first.
    #[test]
    fn the_nights_verdict_does_not_depend_on_the_order() {
        use Ends::*;
        let all = [Kept, Undone, NotTried, Unreadable, NightEnded, Broken];
        for first in all {
            for second in all {
                let data = scratch("verdict");
                let mut fake = Fake::new(&["nekoserver-library", "neko-assistant"], reading);
                let mut new = vec![];
                for ((name, old, failing), ends) in [
                    ("tailscale", id('a'), "new-identity"),
                    ("ollama", id('b'), "new-mute"),
                ]
                .into_iter()
                .zip([first, second])
                {
                    fake.set(name, &old);
                    new.push((
                        name,
                        match ends {
                            Undone | Broken => failing,
                            Unreadable => "gone",
                            _ => "new",
                        },
                    ));
                    match ends {
                        Broken => fake.start_fails_with.push(old),
                        NotTried if name == "tailscale" => {
                            fake.running.retain(|p| *p != "nekoserver-library")
                        }
                        NotTried => fake.set(name, failing),
                        _ => {}
                    }
                }
                fake.gone.push("gone");
                waiting(&data, &new);
                let nights = std::cell::Cell::new(0);
                let night = || {
                    nights.set(nights.get() + 1);
                    [first, second][nights.get() - 1] != NightEnded
                };
                let (mut done, mut failed) = (vec![], super::super::Failures::default());
                let undone =
                    update_on(&fake, &json!({}), &data, &night, &mut done, &mut failed).unwrap();
                let ends = [first, second];
                let failures: Vec<&Ends> = ends.iter().filter(|e| **e != Kept).collect();
                assert_eq!(failed.len(), failures.len(), "{ends:?}: {failed:?}");
                assert_eq!(
                    super::super::undone_night(&failed.lines, undone),
                    !failures.is_empty() && failures.iter().all(|e| **e == Undone),
                    "{ends:?}: {failed:?}"
                );
                let _ = std::fs::remove_dir_all(&data);
            }
        }
    }

    /// The daily check after a way back that failed again: its download neither writes over
    /// the part's record nor removes it (also when the download itself fails).
    #[test]
    fn the_daily_check_keeps_a_record_whose_way_back_failed() {
        let data = scratch("daily");
        mark(&data, part("ollama"), &id('a')).unwrap();
        let mut fake = Fake::new(&["neko-assistant"], reading);
        fake.start_fails_with = vec![id('a')];
        put_back_cut_off(&fake, &data);
        for fails in [false, true] {
            fake.pull_fails = fails;
            assert!(download(&fake, &data, part("ollama")).is_err());
            assert_eq!(
                common::json(&record(&data, "ollama"), 64_000)["old"],
                id('a')
            );
        }
        assert!(!fake.log().iter().any(|l| l.starts_with("pull")));
        // Another part is still looked for, and leaves no record behind.
        fake.pull_fails = true;
        assert!(download(&fake, &data, part("tailscale")).is_err());
        assert!(!record(&data, "tailscale").exists());
        assert!(record(&data, "ollama").exists());
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn a_machine_is_the_same_only_with_its_identity_and_its_ports() {
        let before = json!({"state": "Running", "key": "nodekey:a", "id": "n1", "serve": {"TCP": {"8096": {}}}});
        assert_eq!(same_machine("The nest", &before, &before.clone()), Ok(()));
        let mut starting = before.clone();
        starting["state"] = json!("Starting");
        assert!(same_machine("The nest", &before, &starting)
            .unwrap_err()
            .contains("not connected"));
        let mut other = before.clone();
        other["id"] = json!("n2");
        assert!(same_machine("The nest", &before, &other)
            .unwrap_err()
            .contains("identity"));
        let mut closed = before.clone();
        closed["serve"] = json!({});
        assert!(same_machine("The nest", &before, &closed)
            .unwrap_err()
            .contains("ports"));
        assert!(same_machine("The nest", &before, &Value::Null).is_err());
        // A machine not signed in yet has no identity to keep.
        let waiting = json!({"state": "NeedsLogin", "key": null, "id": null, "serve": null});
        let signed_in =
            json!({"state": "NeedsLogin", "key": "nodekey:c", "id": null, "serve": null});
        assert_eq!(same_machine("The nest", &waiting, &signed_in), Ok(()));
    }

    #[test]
    fn the_backup_service_must_take_its_tools_login_and_refuse_others() {
        assert_eq!(
            backup_service_verdict(Some(404), Some(401), WORKING),
            Ok(())
        );
        assert!(backup_service_verdict(Some(401), Some(401), WORKING)
            .unwrap_err()
            .contains("refused a login"));
        assert!(backup_service_verdict(None, Some(401), WORKING)
            .unwrap_err()
            .contains("is not responding"));
        assert!(
            backup_service_verdict(Some(404), Some(401), "rest-server --append-only")
                .unwrap_err()
                .contains("--private-repos")
        );
    }

    #[test]
    fn ollama_without_a_model_needs_only_its_api_to_answer() {
        let never = |_: &str| -> std::result::Result<String, String> { unreachable!() };
        assert_eq!(ollama_verdict(true, None, &never), Ok(()));
        assert!(ollama_verdict(false, None, &never).is_err());
        let blank = |_: &str| Ok(" ".to_string());
        assert!(ollama_verdict(true, Some("m"), &blank).is_err());
    }

    /// Ollama's image is labelled with its Ubuntu's version: it is shown by the day it was
    /// built, so a new Ubuntu under it is no new major version waiting for you.
    #[test]
    fn ollama_is_shown_by_its_build_day_not_its_ubuntus_version() {
        let image = |ubuntu: &'static str| {
            move |field: &str| {
                Some(match field.contains("Labels") {
                    true => ubuntu.to_string(),
                    false => "2026-12-10T08:00:00Z".to_string(),
                })
            }
        };
        let ollama = part("ollama").labelled;
        let (now, new) = (
            super::super::shown_version(&image("24.04"), ollama),
            super::super::shown_version(&image("26.04"), ollama),
        );
        assert_eq!(new.shown, "new build of 2026-12-10");
        assert!(!new.labelled);
        let mut pending = json!({});
        crate::updates::note_installed(&mut pending, "ollama", &now, 0.0);
        assert!(!crate::updates::major_jump(
            &pending,
            "ollama",
            &new.saved()
        ));
        // rest-server's label is its own version.
        let labelled = part("rest-server").labelled;
        assert_eq!(
            super::super::shown_version(&image("0.15.0"), labelled),
            crate::updates::Version::label("0.15.0")
        );
    }

    /// What the night says names each part as the Updates page does, never by its image.
    #[test]
    fn the_parts_are_named_as_the_updates_page_names_them() {
        let page = include_str!("../../../dashboard/app.js").replace('\u{2019}', "'");
        for part in &PARTS {
            assert!(page.contains(&format!("'{}'", part.what)), "{}", part.what);
        }
        assert_eq!(
            what(&PROJECTS[0], "rest-server"),
            "Family Nest's backup service"
        );
    }

    /// The tags here are the ones the Compose files start, and the projects the ones setup
    /// makes: a part whose file named another tag would never be updated.
    #[test]
    fn the_parts_follow_the_tags_and_projects_setup_writes() {
        let files = [
            include_str!("../../../compose/family-nest.yaml"),
            include_str!("../../../compose/family-library.yaml"),
            include_str!("../../../compose/assistant.yaml"),
        ];
        for (project, file) in PROJECTS.iter().zip(files) {
            for service in project.services {
                let image = format!("    image: {}\n", part(service).image);
                assert!(file.contains(&image), "{}: {image}", project.folder);
            }
        }
        assert_eq!(PROJECTS[0].name, common::shared("nest", "project"));
        assert_eq!(PROJECTS[1].name, common::shared("nest", "library_project"));
        assert_eq!(PROJECTS[0].folder, PROJECTS[0].name);
        assert_eq!(PROJECTS[1].folder, PROJECTS[1].name);
        assert_eq!(machine(&PROJECTS[1]).container, LIBRARY.container);
    }
}
