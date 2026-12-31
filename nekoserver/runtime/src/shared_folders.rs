//! The person's own folders on a network share (NFS, SMB), used where they are
//! (existing_media.py). Setup mounts each into the library (library/existing/<slot>), and
//! the apps that see it bind that folder. When the share does not answer (the NAS is off
//! when the PC starts, say), the library's folder is the empty one left in its place:
//! Jellyfin would show an empty library, and Radarr could start writing there.
//!
//! So, at start (drive-return) and every minute (the NAS check):
//! - a share that does not answer: the apps that see it are stopped, and kept stopped;
//! - a share that answers again: its folder is mounted into the library again, and the
//!   apps this stopped are started again (only those: never one stopped by hand).
//!
//! What it found goes to `<app SSD>/reports/shared-folders.json`, which the dashboard
//! reads to name the missing share; the apps it stopped are kept there too, so they are
//! started again after a restart as well.
use crate::common;
use crate::words::{filled, Technical};
use serde_json::{json, Value};
use std::fs;
use std::path::{Component, Path, PathBuf};

/// An app NekoServer knows (the shared catalogue), as the settings may name one to stop.
fn known_app(app: &str) -> bool {
    common::APPS.iter().any(|a| a.0 == app)
}
/// Where the report is, under the app SSD.
const REPORT: &str = "reports/shared-folders.json";

/// One folder of the person's on a share, as the settings name it.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Share {
    pub holds: String,
    pub path: PathBuf,
    pub mount: PathBuf,
    pub share: String,
    pub point: PathBuf,
    pub apps: Vec<String>,
}

/// The shared folders the settings name ("shared_folders", written by setup), each one
/// checked as far as a settings file can be trusted: plain absolute paths, mounted into
/// the library of one of NekoServer's drives, and only apps that may see one. A broken
/// entry is left out (and said), never used.
pub(crate) fn listed(cfg: &Value) -> Vec<Share> {
    cfg["shared_folders"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|entry| {
            let found = share_of(cfg, entry);
            if found.is_none() {
                println!("Shared folders: NekoServer can't use one of the entries in the settings, so it is left out.");
            }
            found
        })
        .collect()
}

fn share_of(cfg: &Value, entry: &Value) -> Option<Share> {
    let text = |key: &str| entry[key].as_str().unwrap_or("").to_string();
    // A plain absolute path, by its words alone: the share's own folders are not looked
    // at, since a share that is away cannot be read: every entry would be dropped exactly
    // then, and the apps it guards would start.
    let plain = |key: &str| {
        let value = text(key);
        let p = PathBuf::from(&value);
        let clean = p
            .components()
            .all(|c| matches!(c, Component::RootDir | Component::Normal(_)));
        (p.is_absolute() && clean && !value.contains('\n') && !value.contains('\0')).then_some(p)
    };
    // The library's folder the share is shown in, on a drive of this PC: the folders
    // around it are checked on the disk, the folder itself only by its words. While the
    // share is mounted there and away, looking at that folder waits for the share, and
    // the check would hang before it stops anything. It is checked on the disk right
    // before anything is mounted on it (fit_to_mount), when nothing is mounted there.
    let in_place = |p: &PathBuf| p.parent().is_some_and(|up| common::safe(up).is_ok());
    let apps: Vec<String> = entry["apps"]
        .as_array()?
        .iter()
        .map(|a| a.as_str().unwrap_or("").to_string())
        .collect();
    let share = text("share");
    let point = plain("point").filter(in_place)?;
    let fine = !share.is_empty() && apps.iter().all(|a| known_app(a)) && in_a_library(cfg, &point);
    fine.then_some(Share {
        holds: text("holds"),
        path: plain("path")?,
        mount: plain("mount")?,
        share,
        point,
        apps,
    })
}

/// `point` is <one of NekoServer's drives>/library/existing/<slot>: where setup mounts the
/// person's folders, and nowhere else (this runs `mount` on it).
fn in_a_library(cfg: &Value, point: &Path) -> bool {
    let mut drives: Vec<PathBuf> = ["data_mount", "media_mount"]
        .iter()
        .filter_map(|key| common::mount_path(cfg[*key].as_str().unwrap_or("")).ok())
        .collect();
    drives.extend(
        common::drives_in_use(cfg)
            .iter()
            .filter_map(|d| common::drive_folder(cfg, d)),
    );
    let kind = point
        .file_name()
        .and_then(std::ffi::OsStr::to_str)
        .unwrap_or("");
    // One of the slots setup names these folders by (movies, movies-new, movies-2 ...).
    crate::media_folders::is_any_slot(kind)
        && drives
            .iter()
            .any(|d| point.parent() == Some(d.join("library").join("existing").as_path()))
}

/// What findmnt shows at the share's own mount folder ("FSTYPE SOURCE") is the share
/// itself, really mounted: not systemd's automount alone ("autofs systemd-1"), not
/// another share, not nothing.
fn really_mounted(found: Option<&str>, share: &str) -> bool {
    // The source is the rest of the line, spaces and all: a Windows or NAS share is often
    // called "//nas/My Media". Its first word alone would never match, and its apps would
    // be stopped every minute as if the share were away.
    let (fstype, source) = found
        .unwrap_or("")
        .split_once(char::is_whitespace)
        .map_or(("", ""), |(fstype, rest)| (fstype, rest.trim_start()));
    !fstype.is_empty() && fstype != "autofs" && source == share
}

/// The share answers: its folder can be listed (which mounts an automount), within a
/// time limit, and it is the share that is mounted there.
fn answers(s: &Share) -> bool {
    let shown = s.path.to_string_lossy();
    let listed = common::command(&["ls", "-1", "--", &shown], 15).is_ok_and(|(code, _)| code == 0);
    let found = common::findmnt("FSTYPE,SOURCE", "--mountpoint", &s.mount, 10)
        .ok()
        .flatten();
    listed && really_mounted(found.as_deref(), &s.share)
}

fn bound(point: &Path) -> bool {
    matches!(
        common::findmnt("TARGET", "--mountpoint", point, 10),
        Ok(Some(_))
    )
}

/// What to do now: the apps to stop (they see a share that does not answer) and the ones
/// to start (stopped by this before, and every share they see answers again).
/// `ready`: for each share, whether it answers and is mounted into the library.
fn decide(shares: &[Share], ready: &[bool], held_before: &[String]) -> (Vec<String>, Vec<String>) {
    let mut stop: Vec<String> = vec![];
    for (s, ok) in shares.iter().zip(ready) {
        for app in s.apps.iter().filter(|_| !ok) {
            if !stop.contains(app) {
                stop.push(app.clone());
            }
        }
    }
    let start = held_before
        .iter()
        .filter(|app| !stop.contains(app))
        .cloned()
        .collect();
    (stop, start)
}

/// The apps this check holds stopped from now on, so it starts them again later: those
/// it stopped now (`took`) or held already, and those it could not start again yet
/// (`started` false: tried again in a minute). An app that was not running when its share
/// went away (stopped by hand) is never held, so it is never started for the person.
fn still_held(
    stop: &[String],
    took: &[bool],
    held_before: &[String],
    start: &[String],
    started: &[bool],
) -> Vec<String> {
    let mut held: Vec<String> = stop
        .iter()
        .zip(took)
        .filter(|(app, took)| **took || held_before.contains(app))
        .map(|(app, _)| app.clone())
        .collect();
    held.extend(
        start
            .iter()
            .zip(started)
            .filter(|(_, ok)| !**ok)
            .map(|(app, _)| app.clone()),
    );
    held
}

/// The check, at start and every minute. Never fails its caller: what goes wrong is said.
pub(crate) fn check(cfg: &Value) {
    if common::setup_running() {
        return; // setup mounts the folders and starts the apps itself
    }
    let Ok(data) = common::mount_path(cfg["data_mount"].as_str().unwrap_or("")) else {
        return;
    };
    let report = data.join(REPORT);
    let before = common::json(&report, 64000);
    let held_before: Vec<String> = before["held"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|a| a.as_str())
        .filter(|a| known_app(a))
        .map(str::to_string)
        .collect();
    let shares = listed(cfg);
    if shares.is_empty() && held_before.is_empty() {
        return;
    }
    // Whether each share itself answers, apart from whether it is shown in the library:
    // its place there can be on a drive that is away, and the dashboard
    // then says the drive's alert, not the share's.
    let answering: Vec<bool> = shares.iter().map(answers).collect();
    let ready: Vec<bool> = shares
        .iter()
        .zip(&answering)
        .map(|(s, now)| bring_back(s, *now))
        .collect();
    let (stop, start) = decide(&shares, &ready, &held_before);
    let took: Vec<bool> = stop.iter().map(|app| stop_app(app)).collect();
    let started: Vec<bool> = start.iter().map(|app| start_app(app)).collect();
    let held = still_held(&stop, &took, &held_before, &start, &started);
    let rows: Vec<Value> = shares
        .iter()
        .zip(ready.iter().zip(&answering))
        .map(|(s, (ok, now))| {
            json!({"holds": s.holds, "path": s.path, "share": s.share, "ready": ok,
                   "answers": now, "point": s.point, "apps": s.apps})
        })
        .collect();
    let saved = json!({"at": common::now(), "shares": rows, "held": held});
    if let Err(e) = common::atomic_json(&report, &saved) {
        println!(
            "{}",
            filled(
                "Shared folders: the report couldn't be saved: {error}",
                &[("error", &e)]
            )
        );
    }
}

/// A share that answers is mounted into the library again when it is not. True when it
/// answers and its folder is what is mounted there.
fn bring_back(s: &Share, answering: bool) -> bool {
    if !answering {
        println!("{}", filled(
            "Shared folders: {share} ({folder}) is not responding. The apps that use it stay stopped, so that nothing is saved in its place.",
            &[
                ("share", &Technical(&s.share)),
                ("folder", &Technical(s.path.display())),
            ],
        ));
        return false;
    }
    if !bound(&s.point) {
        let shown = s.point.to_string_lossy();
        if !fit_to_mount(&s.point) {
            println!("{}", filled(
                "Shared folders: {folder} is not a normal folder (it may be a link), so {share} is not connected there. To correct it, run setup again: sudo bash install.sh",
                &[
                    ("folder", &Technical(&shown)),
                    ("share", &Technical(&s.share)),
                ],
            ));
            return false;
        }
        match common::command(&["mount", &shown], 60) {
            Ok((0, _)) => println!(
                "{}",
                filled(
                    "Shared folders: {share} responds again and is connected at {folder}.",
                    &[
                        ("share", &Technical(&s.share)),
                        ("folder", &Technical(&shown)),
                    ],
                )
            ),
            _ => println!("{}", filled(
                "Shared folders: {share} responds, but it couldn't be connected at {folder} yet.",
                &[
                    ("share", &Technical(&s.share)),
                    ("folder", &Technical(&shown)),
                ],
            )),
        }
    }
    if !bound(&s.point) {
        return false;
    }
    let chosen = shows(s);
    if !chosen {
        println!("{}", filled(
            "Shared folders: another folder than {folder} is still connected at {place}, so the apps that use it stay stopped. Restart your server to connect the chosen folder there.",
            &[
                ("folder", &Technical(s.path.display())),
                ("place", &Technical(s.point.display())),
            ],
        ));
    }
    chosen
}

/// What is mounted at the library's folder is the share's folder itself (the same device
/// and inode, the rule setup's same_folder uses), not one chosen before. Asked of stat
/// with a time limit: an old share mounted there may be away, and a look at it would wait.
fn shows(s: &Share) -> bool {
    let (point, path) = (s.point.to_string_lossy(), s.path.to_string_lossy());
    common::command(&["stat", "-L", "-c", "%d:%i", "--", &point, &path], 10).is_ok_and(
        |(code, out)| {
            let ids: Vec<&str> = out.lines().collect();
            code == 0 && ids.len() == 2 && ids[0] == ids[1]
        },
    )
}

/// The library's folder, with nothing mounted on it, is a folder of its own: never a
/// link (mount would follow it and mount the share somewhere else).
fn fit_to_mount(point: &Path) -> bool {
    common::safe(point).is_ok() && fs::symlink_metadata(point).is_ok_and(|m| m.is_dir())
}

/// The containers of one app (its Compose project neko-<app>), all of them (`-a`) or
/// only the running ones. None when Docker failed or did not answer in time.
fn containers(app: &str, all: bool) -> Option<Vec<String>> {
    let label = format!("label=com.docker.compose.project=neko-{app}");
    let mut args = vec!["docker", "ps", "-q", "--filter", label.as_str()];
    if all {
        args.push("-a");
    }
    let found = ids(common::command(&args, 30));
    if found.is_none() {
        println!("{}", filled(
            "Shared folders: Docker did not list the containers of {app}. NekoServer tries again in a minute.",
            &[("app", &crate::apps::app_name(app))],
        ));
    }
    found
}

/// The ids `docker ps -q` printed. A failed or timed-out lookup is not "no containers":
/// it gives None, so the app is tried again in a minute instead of counted as done.
fn ids(found: common::Result<(i32, String)>) -> Option<Vec<String>> {
    match found {
        Ok((0, out)) => Some(out.split_whitespace().map(str::to_string).collect()),
        _ => None,
    }
}

/// Stops the app's running containers. True when it was running (so this holds it
/// stopped), also when the stop failed and is tried again in a minute; false when it was
/// not running at all, or Docker could not say (the stop is tried again in a minute).
fn stop_app(app: &str) -> bool {
    let running = containers(app, false).unwrap_or_default();
    if running.is_empty() {
        return false;
    }
    let mut args = vec!["docker", "stop"];
    args.extend(running.iter().map(String::as_str));
    match common::command(&args, 180) {
        Ok((0, _)) => {
            println!("{}", filled(
                "Shared folders: {app} is stopped until the shared folder it uses responds again.",
                &[("app", &crate::apps::app_name(app))],
            ))
        }
        _ => println!(
            "{}",
            filled(
                "Shared folders: {app} couldn't be stopped. NekoServer tries again in a minute.",
                &[("app", &crate::apps::app_name(app))]
            )
        ),
    }
    true
}

/// Starts the app's containers again. False when that failed (tried again in a minute);
/// an app with no containers any more has nothing to start.
fn start_app(app: &str) -> bool {
    let Some(all) = containers(app, true) else {
        return false;
    };
    if all.is_empty() {
        return true;
    }
    let mut args = vec!["docker", "start"];
    args.extend(all.iter().map(String::as_str));
    let ok = matches!(common::command(&args, 180), Ok((0, _)));
    if ok {
        println!(
            "{}",
            filled(
                "Shared folders: {app} was started again.",
                &[("app", &crate::apps::app_name(app))]
            )
        );
    } else {
        println!(
            "{}",
            filled(
                "Shared folders: {app} couldn't be started. NekoServer tries again in a minute.",
                &[("app", &crate::apps::app_name(app))]
            )
        );
    }
    ok
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings(point: &str, apps: Value) -> Value {
        json!({
            "data_mount": "/srv/nekoserver",
            "media_mount": "/mnt/nekoserver-media",
            "storage": {"d3": {"uuid": "d3-1", "fstype": "ext4"}},
            "locations": {"music": "d3"},
            "shared_folders": [{
                "holds": "movies", "path": "/mnt/tank/films", "mount": "/mnt/tank",
                "share": "nas:/tank", "point": point, "apps": apps,
            }],
        })
    }

    #[test]
    fn only_folders_mounted_into_a_library_and_apps_that_see_them_are_used() {
        let apps = json!(["jellyfin", "radarr"]);
        let good = listed(&settings(
            "/mnt/nekoserver-media/library/existing/movies",
            apps.clone(),
        ));
        assert_eq!(good.len(), 1);
        assert_eq!(
            good[0].point,
            Path::new("/mnt/nekoserver-media/library/existing/movies")
        );
        // On a drive something is placed on (the music's d3), too.
        assert_eq!(
            listed(&settings(
                "/mnt/nekoserver-drives/d3/library/existing/music",
                apps.clone()
            ))
            .len(),
            1
        );
        // A second folder of films, under a slot of its own.
        assert_eq!(
            listed(&settings(
                "/mnt/nekoserver-media/library/existing/movies-2",
                apps.clone()
            ))
            .len(),
            1
        );
        // Anything else is never mounted or stopped for.
        for point in [
            "/etc/fstab",
            "/mnt/nekoserver-media/library/existing/films-old",
            "/mnt/nekoserver-media/library/movies",
            "/mnt/nekoserver-media/library/existing/../../x",
            "/mnt/nekoserver-drives/d4/library/existing/movies",
            "library/existing/movies",
        ] {
            assert!(listed(&settings(point, apps.clone())).is_empty(), "{point}");
        }
        let docker = settings(
            "/mnt/nekoserver-media/library/existing/movies",
            json!(["portainer"]),
        );
        assert!(listed(&docker).is_empty());
        assert!(listed(&json!({})).is_empty());
    }

    /// With the NAS off at the start, the share's own folders cannot be read. They are
    /// judged by their words, so the entry is still listed and the apps it guards are not
    /// started.
    #[test]
    fn an_entry_whose_share_cannot_be_read_is_still_guarded() {
        let point = "/mnt/nekoserver-media/library/existing/movies";
        let mut away = settings(point, json!(["jellyfin"]));
        away["shared_folders"][0]["path"] = json!("/mnt/nas-that-is-off/films");
        away["shared_folders"][0]["mount"] = json!("/mnt/nas-that-is-off");
        assert_eq!(listed(&away).len(), 1);
        // A path that leaves its folder, or is not absolute, is never used.
        for bad in ["/mnt/tank/../etc", "mnt/tank/films"] {
            let mut wrong = settings(point, json!(["jellyfin"]));
            wrong["shared_folders"][0]["path"] = json!(bad);
            assert!(listed(&wrong).is_empty(), "{bad}");
        }
    }

    /// The library's folder itself is not looked at while listing (with the share away
    /// and mounted there, that look waits for it), but nothing is mounted on a link.
    #[test]
    fn the_library_folder_is_judged_by_its_words_and_checked_before_a_mount() {
        let top = crate::testkit::temp_dir().join(format!("neko-sf-point-{}", std::process::id()));
        let _ = fs::remove_dir_all(&top);
        let existing = top.join("library/existing");
        fs::create_dir_all(&existing).unwrap();
        let movies = existing.join("movies");
        std::os::unix::fs::symlink("/etc", &movies).unwrap();
        let mut cfg = settings(&movies.to_string_lossy(), json!(["jellyfin"]));
        cfg["media_mount"] = json!(top.to_string_lossy());
        assert_eq!(listed(&cfg).len(), 1, "still guarded");
        assert!(!fit_to_mount(&movies), "a link is never mounted on");
        fs::remove_file(&movies).unwrap();
        fs::create_dir(&movies).unwrap();
        assert!(fit_to_mount(&movies));
        // A link in the folders around it is still refused.
        let elsewhere = top.join("elsewhere");
        fs::create_dir_all(elsewhere.join("library/existing")).unwrap();
        let linked = top.join("linked");
        std::os::unix::fs::symlink(&elsewhere, &linked).unwrap();
        let mut around = settings(
            &linked.join("library/existing/movies").to_string_lossy(),
            json!(["jellyfin"]),
        );
        around["media_mount"] = json!(linked.to_string_lossy());
        assert!(listed(&around).is_empty());
        let _ = fs::remove_dir_all(&top);
    }

    #[test]
    fn an_automount_alone_or_another_share_is_not_the_share() {
        assert!(really_mounted(Some("nfs4 nas:/tank"), "nas:/tank"));
        assert!(!really_mounted(Some("autofs systemd-1"), "nas:/tank"));
        assert!(!really_mounted(Some("nfs4 other:/tank"), "nas:/tank"));
        assert!(!really_mounted(None, "nas:/tank"));
        assert!(!really_mounted(Some(""), "nas:/tank"));
    }

    #[test]
    fn a_share_with_spaces_in_its_name_is_the_share() {
        // findmnt's "FSTYPE SOURCE" for a Windows share, as it prints it.
        assert!(really_mounted(
            Some("cifs //nas/My Media"),
            "//nas/My Media"
        ));
        assert!(really_mounted(
            Some("cifs   //nas/My Media"),
            "//nas/My Media"
        ));
        assert!(!really_mounted(Some("cifs //nas/My"), "//nas/My Media"));
        assert!(!really_mounted(
            Some("autofs //nas/My Media"),
            "//nas/My Media"
        ));
    }

    /// With the share away, the apps that see it stop; once it answers and
    /// is mounted into the library again, exactly the ones stopped for it start again.
    #[test]
    fn the_apps_that_see_a_share_that_is_away_stop_and_start_with_it() {
        let share = |holds: &str, apps: &[&str]| Share {
            holds: holds.into(),
            path: PathBuf::from("/mnt/tank/films"),
            mount: PathBuf::from("/mnt/tank"),
            share: "nas:/tank".into(),
            point: PathBuf::from("/mnt/nekoserver-media/library/existing").join(holds),
            apps: apps.iter().map(|a| a.to_string()).collect(),
        };
        let both = [
            share("movies", &["jellyfin", "radarr", "sonarr", "qbittorrent"]),
            share("music", &["navidrome", "lidarr"]),
        ];
        let names = |list: &[&str]| list.iter().map(|a| a.to_string()).collect::<Vec<_>>();
        // The films' share away at start: its apps stop, the music's run.
        let (stop, start) = decide(&both, &[false, true], &[]);
        assert_eq!(
            stop,
            names(&["jellyfin", "radarr", "sonarr", "qbittorrent"])
        );
        assert!(start.is_empty());
        // A minute later, still away: still stopped, nothing started.
        let (stop, start) = decide(&both, &[false, true], &stop);
        assert_eq!(stop.len(), 4);
        assert!(start.is_empty());
        // Back and mounted: the four start again.
        let (stop, start) = decide(
            &both,
            &[true, true],
            &names(&["jellyfin", "radarr", "sonarr", "qbittorrent"]),
        );
        assert!(stop.is_empty());
        assert_eq!(
            start,
            names(&["jellyfin", "radarr", "sonarr", "qbittorrent"])
        );
        // An app that sees two shares starts only once both answer.
        let two = [share("movies", &["jellyfin"]), share("tv", &["jellyfin"])];
        let (stop, start) = decide(&two, &[true, false], &names(&["jellyfin"]));
        assert_eq!((stop, start), (names(&["jellyfin"]), vec![]));
        // Nothing stopped before, all there: nothing to do.
        assert_eq!(decide(&both, &[true, true], &[]), (vec![], vec![]));
    }
    /// The share's folder counts as ready only when it is what the library's folder
    /// shows: a folder chosen before, still mounted there, is not it.
    #[test]
    fn only_the_chosen_folder_at_the_library_slot_is_ready() {
        let top = crate::testkit::temp_dir().join(format!("neko-sf-shows-{}", std::process::id()));
        let _ = fs::remove_dir_all(&top);
        let (chosen, old) = (top.join("chosen"), top.join("old"));
        fs::create_dir_all(&chosen).unwrap();
        fs::create_dir_all(&old).unwrap();
        let at = |point: &Path| Share {
            holds: "movies".into(),
            path: chosen.clone(),
            mount: top.clone(),
            share: "nas:/tank".into(),
            point: point.to_path_buf(),
            apps: vec![],
        };
        assert!(shows(&at(&chosen)));
        assert!(!shows(&at(&old)));
        assert!(!shows(&at(&top.join("gone"))));
        let _ = fs::remove_dir_all(&top);
    }
    /// A Docker that failed or timed out has listed nothing, so the app stays held for
    /// the next try; only a lookup that worked can say it has no containers.
    #[test]
    fn a_failed_container_lookup_is_not_an_empty_one() {
        assert_eq!(
            ids(Ok((0, "a1\nb2\n".into()))),
            Some(vec!["a1".into(), "b2".into()])
        );
        assert_eq!(ids(Ok((0, String::new()))), Some(vec![]));
        assert_eq!(ids(Ok((1, String::new()))), None);
        assert_eq!(ids(Err(common::Error::new("timed out"))), None);
    }
    /// An app the person had stopped themselves before the share went away is not held, so
    /// it is not started for them when the share answers again; one that failed to start
    /// stays held and is tried again.
    #[test]
    fn only_apps_this_stopped_are_started_again_and_a_failed_start_is_kept() {
        let names = |list: &[&str]| list.iter().map(|a| a.to_string()).collect::<Vec<_>>();
        let stop = names(&["jellyfin", "radarr"]);
        // Jellyfin was running and is stopped now; Radarr was already stopped by hand.
        assert_eq!(
            still_held(&stop, &[true, false], &[], &[], &[]),
            names(&["jellyfin"])
        );
        // A minute later Radarr is not running either, but this stopped it before: still held.
        assert_eq!(
            still_held(&stop, &[true, false], &names(&["radarr"]), &[], &[]),
            stop
        );
        // Back again: Jellyfin starts, Sonarr's start fails and stays held for the next try.
        let start = names(&["jellyfin", "sonarr"]);
        assert_eq!(
            still_held(&[], &[], &start, &start, &[true, false]),
            names(&["sonarr"])
        );
    }
}
