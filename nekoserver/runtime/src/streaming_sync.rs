//! Keeps Jellyfin's two streaming libraries ("Streaming films", "Streaming shows") in step
//! with what P2P Stream writes into them (p2p_stream.py, README.md "Stream what you don't
//! have, in Jellyfin").
//!
//! A search in Jellyfin makes the plugin write a folder for each title it found: a film's
//! folder holds its .strm entry, a show's folder holds season folders with one .strm per
//! episode. The plugin then asks Jellyfin for a quick scan of just those folders, which
//! does not always add them, and adds them without posters or details. What it missed
//! stays out of Jellyfin: it can't be found again, and it never plays.
//!
//! nekoserver-streaming-sync.path starts this when an entry appears in either folder, and
//! nekoserver-streaming-sync.timer every 10 minutes (maintenance.py): the folder watch is
//! not recursive, so a new episode in a season folder that was there already is caught by
//! the timer. It waits until the plugin has stopped writing, then compares the title
//! folders changed since its last look (a title, or one of its season folders: a new
//! episode changes its season folder's time, not its show's) with what Jellyfin lists in
//! that library.
//! When something is not listed, or a film or show has no poster, it asks Jellyfin to scan
//! that one library, all the way down, fetching missing details and images (what
//! Jellyfin's own "Scan library" does). A library is asked at most once every
//! REFRESH_GAP. A scan asked for is looked at again after VERIFY, which also catches the
//! episodes the plugin writes for a few minutes after a show was found.
use crate::{
    common::{self, Error, ErrorKind, Result},
    media,
    words::{counted, filled, Forms, Given},
    Args,
};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    fs,
    path::{Path, PathBuf},
    thread::sleep,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

/// Where the plugin's folders are on the SSD, and where Jellyfin's container sees them
/// (p2p_stream.py CATALOG_ON_SSD, CATALOG).
const CATALOG: &str = "appdata/jellyfin/p2pstream";
const SEEN_AS: &str = "/config/p2pstream";
/// The two folders, each a library (p2p_stream.py LIBRARIES); true for the shows' one.
const LIBRARIES: [(&str, bool); 2] = [("P2P Movies", false), ("P2P Shows", true)];
/// When each library was last looked at and last scanned (gone after a restart, when
/// everything is looked at once more).
const STATE: &str = "/run/nekoserver-streaming-sync.json";
const LOCK: &str = "/run/nekoserver-streaming-sync.lock";
/// The plugin has finished writing once nothing changed for this long...
const QUIET: f64 = 5.0;
/// ...or after this long at most.
const QUIET_MAX: f64 = 120.0;
/// At most one scan of a library this often.
const REFRESH_GAP: f64 = 20.0;
/// How long after asking for a scan the library is looked at again.
const VERIFY: f64 = 90.0;
/// Items asked of Jellyfin at a time.
const PAGE: usize = 500;
/// A folder's time is compared with this much slack (file systems keep coarse times).
const SLACK: f64 = 1.0;

/// Something on disk Jellyfin should list: by its path as Jellyfin sees it, and whether
/// it should have a poster (a film or a show; an episode may have no picture).
#[derive(Debug, Clone, PartialEq)]
struct Wanted {
    path: String,
    poster: bool,
}

fn modified(path: &Path) -> f64 {
    fs::symlink_metadata(path)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map_or(0.0, |d| d.as_secs_f64())
}

/// The real folders in `dir` (no links, nothing hidden), sorted.
fn folders(dir: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
        .filter(|e| !e.file_name().to_string_lossy().starts_with('.'))
        .map(|e| e.path())
        .collect();
    found.sort();
    found
}

/// The .strm entries in `dir`, sorted.
fn entries(dir: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_file()))
        .map(|e| e.path())
        .filter(|p| {
            p.extension()
                .is_some_and(|x| x.eq_ignore_ascii_case("strm"))
        })
        .collect();
    found.sort();
    found
}

/// The newest change in a library's folder: the folder, its titles and their seasons.
fn newest(root: &Path) -> f64 {
    let mut newest = modified(root);
    for title in folders(root) {
        newest = newest.max(modified(&title));
        for season in folders(&title) {
            newest = newest.max(modified(&season));
        }
    }
    newest
}

/// What Jellyfin should list of the titles changed since `since`: a title folder counts
/// when it or one of its season folders changed. A film is its .strm entry; a show is its
/// folder and each episode's entry in its seasons.
fn changed(root: &Path, seen_as: &str, shows: bool, since: f64) -> Vec<Wanted> {
    let seen = |path: &Path| -> String {
        let inside = path.strip_prefix(root).unwrap_or(path);
        format!("{seen_as}/{}", inside.to_string_lossy())
    };
    let mut wanted = Vec::new();
    for title in folders(root) {
        let seasons = folders(&title);
        let touched = std::iter::once(&title)
            .chain(&seasons)
            .any(|dir| modified(dir) + SLACK >= since);
        if !touched {
            continue;
        }
        if shows {
            let episodes: Vec<PathBuf> = seasons.iter().flat_map(|s| entries(s)).collect();
            if episodes.is_empty() {
                continue;
            }
            wanted.push(Wanted {
                path: seen(&title),
                poster: true,
            });
            wanted.extend(episodes.iter().map(|e| Wanted {
                path: seen(e),
                poster: false,
            }));
        } else {
            wanted.extend(entries(&title).iter().map(|e| Wanted {
                path: seen(e),
                poster: true,
            }));
        }
    }
    wanted
}

/// How many of `wanted` Jellyfin does not list (`listed`: each listed path, and whether
/// it has a poster), or lists without the poster it should have.
fn missing(wanted: &[Wanted], listed: &HashMap<String, bool>) -> usize {
    wanted
        .iter()
        .filter(|w| match listed.get(w.path.trim_end_matches('/')) {
            None => true,
            Some(poster) => w.poster && !poster,
        })
        .count()
}

/// Seconds to wait before a library last scanned at `last` may be scanned again.
fn turn_in(last: Option<f64>, now: f64) -> f64 {
    last.map_or(0.0, |last| {
        (last + REFRESH_GAP - now).clamp(0.0, REFRESH_GAP)
    })
}

/// The library at `folder`, as Jellyfin's list of libraries has it: (its ID, its name).
fn library_at(libraries: &Value, folder: &str) -> Option<(String, String)> {
    libraries.as_array()?.iter().find_map(|library| {
        let here = library["Locations"].as_array()?.iter().any(|l| {
            l.as_str()
                .is_some_and(|l| l.trim_end_matches('/') == folder)
        });
        let id = library["ItemId"].as_str().filter(|id| !id.is_empty())?;
        here.then(|| {
            let name = library["Name"].as_str().unwrap_or(folder);
            (id.to_string(), name.to_string())
        })
    })
}

/// What this needs of Jellyfin.
trait Jellyfin {
    fn libraries(&self) -> Result<Value>;
    /// Every film, show and episode in the library: its path, and whether it has a poster.
    fn listed(&self, library: &str) -> Result<HashMap<String, bool>>;
    /// Scan the library, all the way down, fetching missing details and images.
    fn refresh(&self, library: &str) -> Result<()>;
}

/// Jellyfin on this computer, with NekoServer's own key (secrets/jellyfin-readiness.key).
struct Local {
    key: String,
}

impl Local {
    fn auth(&self) -> Option<(&str, &str)> {
        Some(("X-Emby-Token", &self.key))
    }
}

impl Jellyfin for Local {
    fn libraries(&self) -> Result<Value> {
        media::call(
            "jellyfin",
            "GET",
            "/Library/VirtualFolders",
            self.auth(),
            None,
            media::QUICK,
        )
    }
    fn listed(&self, library: &str) -> Result<HashMap<String, bool>> {
        let mut listed = HashMap::new();
        for page in 0.. {
            let answer = media::call(
                "jellyfin",
                "GET",
                &format!(
                    "/Items?ParentId={library}&Recursive=true&IncludeItemTypes=Movie,Series,Episode&Fields=Path&EnableImageTypes=Primary&ImageTypeLimit=1&EnableUserData=false&EnableTotalRecordCount=false&StartIndex={}&Limit={PAGE}",
                    page * PAGE
                ),
                self.auth(),
                None,
                media::QUICK,
            )?;
            let items = answer["Items"].as_array().ok_or_else(|| {
                Error::new("NekoServer couldn't read Jellyfin's list of films and shows")
            })?;
            for item in items {
                if let Some(path) = item["Path"].as_str() {
                    listed.insert(
                        path.trim_end_matches('/').to_string(),
                        item["ImageTags"]["Primary"].is_string(),
                    );
                }
            }
            if items.len() < PAGE {
                break;
            }
        }
        Ok(listed)
    }
    fn refresh(&self, library: &str) -> Result<()> {
        media::call(
            "jellyfin",
            "POST",
            &format!("/Items/{library}/Refresh?Recursive=true&MetadataRefreshMode=Default&ImageRefreshMode=Default&ReplaceAllMetadata=false&ReplaceAllImages=false"),
            self.auth(),
            None,
            media::QUICK,
        )
        .map(|_| ())
    }
}

/// How a run waits and tells the time (a test gives its own).
trait Clock {
    fn now(&self) -> f64;
    fn wait(&self, seconds: f64);
}

struct RealClock;

impl Clock for RealClock {
    fn now(&self) -> f64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64())
    }
    fn wait(&self, seconds: f64) {
        sleep(Duration::from_secs_f64(seconds.max(0.0)));
    }
}

/// Waits until nothing in the libraries' folders changed for QUIET (at most QUIET_MAX).
fn settle(roots: &[PathBuf], clock: &dyn Clock) {
    let start = clock.now();
    loop {
        let now = clock.now();
        let quiet = now - roots.iter().map(|r| newest(r)).fold(0.0, f64::max);
        if quiet >= QUIET || now - start >= QUIET_MAX {
            return;
        }
        clock.wait((QUIET - quiet).clamp(1.0, QUIET));
    }
}

/// One look at both libraries. `last`: the look after a scan, after which a title is not
/// looked at again until it changes. Returns whether a scan was asked for.
fn round(
    catalog: &Path,
    state: &mut Value,
    jellyfin: &dyn Jellyfin,
    clock: &dyn Clock,
    last: bool,
    log: &mut dyn FnMut(String),
) -> Result<bool> {
    let roots: Vec<PathBuf> = LIBRARIES.iter().map(|(f, _)| catalog.join(f)).collect();
    settle(&roots, clock);
    let started = clock.now();
    let libraries = jellyfin.libraries()?;
    let mut scanned = false;
    for ((folder, shows), root) in LIBRARIES.iter().zip(&roots) {
        let seen_as = format!("{SEEN_AS}/{folder}");
        let Some((id, name)) = library_at(&libraries, &seen_as) else {
            continue; // setup makes the library; until then there is nothing to scan
        };
        let since = state[folder]["checked"].as_f64().unwrap_or(0.0);
        let wanted = changed(root, &seen_as, *shows, since);
        let absent = if wanted.is_empty() {
            0
        } else {
            match jellyfin.listed(&id) {
                Ok(listed) => missing(&wanted, &listed),
                Err(e) => {
                    log(filled(
                        "Streaming in Jellyfin: NekoServer couldn't read what \"{library}\" lists ({error}), so it asks Jellyfin to scan that library.",
                        &[("library", &Given(&name)), ("error", &e)],
                    ));
                    wanted.len()
                }
            }
        };
        if absent > 0 {
            clock.wait(turn_in(state[folder]["refreshed"].as_f64(), clock.now()));
            jellyfin.refresh(&id)?;
            state[folder]["refreshed"] = json!(clock.now());
            log(counted(
                absent,
                &Forms::new(
                    "Streaming in Jellyfin: {count} new film, show or episode found in search was missing from \"{library}\" or had no poster. NekoServer asked Jellyfin to scan that library.",
                    "Streaming in Jellyfin: {count} new films, shows or episodes found in search were missing from \"{library}\" or had no poster. NekoServer asked Jellyfin to scan that library.",
                ),
                &[("library", &name)],
            ));
            scanned = true;
        }
        // A title still missing after a scan is looked at again once, after VERIFY.
        if absent == 0 || last {
            state[folder]["checked"] = json!(started);
        }
    }
    Ok(scanned)
}

/// The whole run: a look, and when it asked for a scan, one more after VERIFY.
fn sync(
    catalog: &Path,
    state: &mut Value,
    jellyfin: &dyn Jellyfin,
    clock: &dyn Clock,
    log: &mut dyn FnMut(String),
) -> Result<()> {
    if round(catalog, state, jellyfin, clock, false, log)? {
        clock.wait(VERIFY);
        round(catalog, state, jellyfin, clock, true, log)?;
    }
    Ok(())
}

pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfg = common::json(&a.path("config")?, 2_000_000);
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    let _lock = common::lock(Path::new(LOCK))?;
    let Some(key) = media::jellyfin_key(&data, &Value::Null, "") else {
        println!("Streaming in Jellyfin: NekoServer has no key for Jellyfin yet, so nothing was checked. Setup makes the key.");
        return Ok(());
    };
    let mut state = common::json(Path::new(STATE), 64000);
    let result = sync(
        &data.join(CATALOG),
        &mut state,
        &Local { key },
        &RealClock,
        &mut |line| println!("{line}"),
    );
    common::atomic_json(Path::new(STATE), &state)?;
    unless_job_at_work(result, &data.join("installer/recovery.lock"))
}
/// A run that failed while a NekoServer job holds the jobs' lock (`lock`): that job (a
/// backup, the monthly check, an app's restart) may have Jellyfin stopped. A run that
/// failed because Jellyfin does not answer yet (it starts for a few minutes after a
/// restart). Either is skipped quietly, and the next run catches up.
fn unless_job_at_work(result: Result<()>, lock: &Path) -> Result<()> {
    match result {
        Err(e) if crate::assist::held(lock) => {
            println!("{}", filled(
                "Streaming in Jellyfin: another NekoServer task is running, so nothing was checked now ({error}). The next run does it.",
                &[("error", &e)],
            ));
            Ok(())
        }
        Err(e) if e.is(ErrorKind::NotReady) => {
            println!("{}", filled(
                "Streaming in Jellyfin: Jellyfin is not responding yet ({error}). The next run tries again.",
                &[("error", &e)],
            ));
            Ok(())
        }
        other => other,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    /// Jellyfin refused while a job holds the jobs' lock: skipped. With no job at work,
    /// the failure stands.
    #[test]
    fn a_run_while_a_job_is_at_work_is_skipped_not_failed() {
        let lock =
            crate::testkit::temp_dir().join(format!("neko-sync-lock-{}", std::process::id()));
        let refused = || Err(Error::new("Connection refused (os error 111)"));
        assert!(unless_job_at_work(refused(), &lock).is_err());
        let held = common::lock(&lock).unwrap();
        assert!(unless_job_at_work(refused(), &lock).is_ok());
        drop(held);
        assert!(unless_job_at_work(refused(), &lock).is_err());
        let _ = fs::remove_file(lock);
    }
    /// Jellyfin that is still starting after a restart (it takes the connection but does
    /// not answer in time): skipped, not a failed unit.
    #[test]
    fn a_jellyfin_still_starting_is_tried_again_at_the_next_run() {
        let lock =
            crate::testkit::temp_dir().join(format!("neko-sync-starting-{}", std::process::id()));
        let silent = Error::of(
            ErrorKind::NotReady,
            &format!(
                "The app did not answer within 5 seconds. {}",
                media::STARTING
            ),
        );
        assert!(unless_job_at_work(Err(silent), &lock).is_ok());
        // Told by its kind, not by how its words end (a full stop dropped, a rewording).
        let reworded = Error::of(ErrorKind::NotReady, "Reworded");
        assert!(unless_job_at_work(Err(reworded), &lock).is_ok());
        let words = Error::new(&format!("Refused. {}", media::STARTING));
        assert!(unless_job_at_work(Err(words), &lock).is_err());
    }
    use std::cell::{Cell, RefCell};
    use std::time::Duration;

    /// A folder for one test, gone at its end.
    struct Folder(PathBuf);
    impl Folder {
        fn new(name: &str) -> Self {
            let dir = crate::testkit::temp_dir()
                .join(format!("neko-streaming-sync-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&dir);
            for (folder, _) in LIBRARIES {
                fs::create_dir_all(dir.join(folder)).unwrap();
            }
            Folder(dir)
        }
        fn write(&self, inside: &str) {
            let path = self.0.join(inside);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, "http://jellyfin:8096/P2PStream/play/x\n").unwrap();
        }
    }
    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    /// Time that only moves when waited on (starts well after any folder's time).
    struct Fake(Cell<f64>);
    impl Clock for Fake {
        fn now(&self) -> f64 {
            self.0.get()
        }
        fn wait(&self, seconds: f64) {
            self.0.set(self.0.get() + seconds);
        }
    }
    fn clock() -> Fake {
        Fake(Cell::new(RealClock.now() + 3600.0))
    }

    /// Jellyfin with the two libraries; `listed` is what it lists, `scans` what was asked.
    #[derive(Default)]
    struct Server<'a> {
        listed: RefCell<HashMap<String, bool>>,
        scans: RefCell<Vec<(String, f64)>>,
        broken_list: bool,
        clock: Option<&'a Fake>,
    }
    impl Jellyfin for Server<'_> {
        fn libraries(&self) -> Result<Value> {
            Ok(json!([
                {"Name": "Films", "Locations": ["/data/movies"], "ItemId": "f"},
                {"Name": "Streaming films", "Locations": ["/config/p2pstream/P2P Movies"], "ItemId": "sf"},
                {"Name": "Streaming shows", "Locations": ["/config/p2pstream/P2P Shows/"], "ItemId": "ss"}
            ]))
        }
        fn listed(&self, library: &str) -> Result<HashMap<String, bool>> {
            assert!(["sf", "ss"].contains(&library));
            if self.broken_list {
                return Err(Error::new("HTTP 400"));
            }
            Ok(self.listed.borrow().clone())
        }
        fn refresh(&self, library: &str) -> Result<()> {
            let at = self.clock.map_or(0.0, Clock::now);
            self.scans.borrow_mut().push((library.to_string(), at));
            Ok(())
        }
    }

    fn list(server: &Server, paths: &[(&str, bool)]) {
        *server.listed.borrow_mut() = paths
            .iter()
            .map(|(p, poster)| (p.to_string(), *poster))
            .collect();
    }

    const FILM: &str = "P2P Movies/Heat (1995) [tmdbid-949]/Heat (1995).strm";
    const FILM_SEEN: &str =
        "/config/p2pstream/P2P Movies/Heat (1995) [tmdbid-949]/Heat (1995).strm";
    const SHOW: &str = "P2P Shows/Dark (2017) [tmdbid-70523]";
    const SHOW_SEEN: &str = "/config/p2pstream/P2P Shows/Dark (2017) [tmdbid-70523]";

    #[test]
    fn a_film_jellyfin_does_not_list_or_lists_without_a_poster_is_missing() {
        let dir = Folder::new("film");
        dir.write(FILM);
        let root = dir.0.join("P2P Movies");
        let wanted = changed(&root, "/config/p2pstream/P2P Movies", false, 0.0);
        assert_eq!(
            wanted,
            [Wanted {
                path: FILM_SEEN.into(),
                poster: true
            }]
        );
        let listed = |poster| HashMap::from([(FILM_SEEN.to_string(), poster)]);
        assert_eq!(missing(&wanted, &HashMap::new()), 1);
        assert_eq!(missing(&wanted, &listed(false)), 1); // added "fast", names only
        assert_eq!(missing(&wanted, &listed(true)), 0);
        // Nothing changed since the last look: nothing to compare.
        assert!(changed(
            &root,
            "/config/p2pstream/P2P Movies",
            false,
            RealClock.now() + 60.0
        )
        .is_empty());
    }

    #[test]
    fn a_show_is_its_folder_and_every_episode_in_its_seasons() {
        let dir = Folder::new("show");
        for entry in [
            "Season 01/Dark S01E01.strm",
            "Season 01/Dark S01E02.strm",
            "Season 02/Dark S02E01.strm",
        ] {
            dir.write(&format!("{SHOW}/{entry}"));
        }
        fs::write(dir.0.join(SHOW).join("Season 01/notes.txt"), "").unwrap();
        let root = dir.0.join("P2P Shows");
        let wanted = changed(&root, "/config/p2pstream/P2P Shows", true, 0.0);
        let paths: Vec<(&str, bool)> = wanted.iter().map(|w| (w.path.as_str(), w.poster)).collect();
        let episode = |e: &str| format!("{SHOW_SEEN}/{e}");
        assert_eq!(
            paths,
            [
                (SHOW_SEEN, true),
                (episode("Season 01/Dark S01E01.strm").as_str(), false),
                (episode("Season 01/Dark S01E02.strm").as_str(), false),
                (episode("Season 02/Dark S02E01.strm").as_str(), false),
            ]
        );
        // The show and its first season listed, the rest not yet: two episodes missing.
        let mut listed = HashMap::from([
            (SHOW_SEEN.to_string(), true),
            (episode("Season 01/Dark S01E01.strm"), false),
        ]);
        assert_eq!(missing(&wanted, &listed), 2);
        listed.insert(episode("Season 01/Dark S01E02.strm"), false);
        listed.insert(episode("Season 02/Dark S02E01.strm"), false);
        assert_eq!(missing(&wanted, &listed), 0); // an episode needs no picture
        listed.insert(SHOW_SEEN.to_string(), false);
        assert_eq!(missing(&wanted, &listed), 1); // the show itself has no poster
    }

    #[test]
    fn a_library_is_scanned_at_most_once_every_twenty_seconds() {
        assert_eq!(turn_in(None, 100.0), 0.0);
        assert_eq!(turn_in(Some(90.0), 100.0), 10.0);
        assert_eq!(turn_in(Some(80.0), 100.0), 0.0);
        assert_eq!(turn_in(Some(500.0), 100.0), REFRESH_GAP); // a clock set back
    }

    #[test]
    fn the_streaming_libraries_are_found_by_their_folder() {
        let server = Server::default();
        let libraries = server.libraries().unwrap();
        assert_eq!(
            library_at(&libraries, "/config/p2pstream/P2P Shows"),
            Some(("ss".into(), "Streaming shows".into()))
        );
        assert_eq!(library_at(&libraries, "/config/p2pstream/Other"), None);
        assert_eq!(library_at(&json!({}), "/data/movies"), None);
    }

    #[test]
    fn a_missing_title_gets_its_library_scanned_and_looked_at_again() {
        let dir = Folder::new("run");
        dir.write(FILM);
        let clock = clock();
        let server = Server {
            clock: Some(&clock),
            ..Server::default()
        };
        let (mut state, mut said) = (json!({}), Vec::new());
        sync(&dir.0, &mut state, &server, &clock, &mut |l| said.push(l)).unwrap();
        // Scanned once, then once more when the second look still did not find it.
        let scans = server.scans.borrow().clone();
        assert_eq!(
            scans.iter().map(|s| s.0.as_str()).collect::<Vec<_>>(),
            ["sf", "sf"]
        );
        assert!(scans[1].1 - scans[0].1 >= REFRESH_GAP);
        assert!(said[0].contains("\"Streaming films\""), "{said:?}");
        assert!(
            said[0].contains("asked Jellyfin to scan that library"),
            "{said:?}"
        );
        // After the second look the film is not looked at again until it changes.
        let checked = state["P2P Movies"]["checked"].as_f64().unwrap();
        assert!(checked > 0.0);
        server.scans.borrow_mut().clear();
        sync(&dir.0, &mut state, &server, &clock, &mut |l| said.push(l)).unwrap();
        assert!(server.scans.borrow().is_empty());
    }

    #[test]
    fn what_jellyfin_lists_with_its_posters_is_left_alone() {
        let dir = Folder::new("listed");
        dir.write(FILM);
        dir.write(&format!("{SHOW}/Season 01/Dark S01E01.strm"));
        let clock = clock();
        let server = Server::default();
        list(
            &server,
            &[
                (FILM_SEEN, true),
                (SHOW_SEEN, true),
                (&format!("{SHOW_SEEN}/Season 01/Dark S01E01.strm"), false),
            ],
        );
        let (mut state, mut said) = (json!({}), Vec::new());
        sync(&dir.0, &mut state, &server, &clock, &mut |l| said.push(l)).unwrap();
        assert!(server.scans.borrow().is_empty());
        assert!(said.is_empty(), "{said:?}");
        assert!(state["P2P Shows"]["checked"].as_f64().is_some());
    }

    #[test]
    fn a_new_episode_of_a_listed_show_gets_the_shows_library_scanned() {
        let dir = Folder::new("episode");
        dir.write(&format!("{SHOW}/Season 01/Dark S01E01.strm"));
        let clock = clock();
        let server = Server {
            clock: Some(&clock),
            ..Server::default()
        };
        list(
            &server,
            &[
                (SHOW_SEEN, true),
                (&format!("{SHOW_SEEN}/Season 01/Dark S01E01.strm"), false),
            ],
        );
        let mut state = json!({});
        sync(&dir.0, &mut state, &server, &clock, &mut |_| ()).unwrap();
        assert!(server.scans.borrow().is_empty());
        // The plugin writes the rest of the show after that look, into a new season.
        dir.write(&format!("{SHOW}/Season 02/Dark S02E01.strm"));
        let season = dir.0.join(SHOW).join("Season 02");
        fs::File::open(&season)
            .unwrap()
            .set_modified(UNIX_EPOCH + Duration::from_secs_f64(clock.now() + 1.0))
            .unwrap();
        sync(&dir.0, &mut state, &server, &clock, &mut |_| ()).unwrap();
        assert_eq!(server.scans.borrow()[0].0, "ss");
    }

    #[test]
    fn a_new_episode_in_a_season_that_was_there_already_is_seen() {
        let dir = Folder::new("season");
        dir.write(&format!("{SHOW}/Season 01/Dark S01E01.strm"));
        let clock = clock();
        let server = Server {
            clock: Some(&clock),
            ..Server::default()
        };
        list(
            &server,
            &[
                (SHOW_SEEN, true),
                (&format!("{SHOW_SEEN}/Season 01/Dark S01E01.strm"), false),
            ],
        );
        let mut state = json!({});
        sync(&dir.0, &mut state, &server, &clock, &mut |_| ()).unwrap();
        assert!(server.scans.borrow().is_empty());
        // The next episode goes into the same season: only that season folder's time
        // changes; the show's folder keeps its old time.
        dir.write(&format!("{SHOW}/Season 01/Dark S01E02.strm"));
        let at = |path: &Path, seconds: f64| {
            fs::File::open(path)
                .unwrap()
                .set_modified(UNIX_EPOCH + Duration::from_secs_f64(seconds))
                .unwrap();
        };
        let show = dir.0.join(SHOW);
        at(&show, clock.now() - 7200.0);
        at(&show.join("Season 01"), clock.now() + 1.0);
        sync(&dir.0, &mut state, &server, &clock, &mut |_| ()).unwrap();
        assert_eq!(server.scans.borrow()[0].0, "ss");
    }

    #[test]
    fn a_list_jellyfin_will_not_give_is_scanned_to_be_sure() {
        let dir = Folder::new("broken");
        dir.write(FILM);
        let clock = clock();
        let server = Server {
            broken_list: true,
            ..Server::default()
        };
        let (mut state, mut said) = (json!({}), Vec::new());
        sync(&dir.0, &mut state, &server, &clock, &mut |l| said.push(l)).unwrap();
        assert_eq!(server.scans.borrow().len(), 2);
        assert!(
            said[0].contains("asks Jellyfin to scan that library"),
            "{said:?}"
        );
    }

    #[test]
    fn it_waits_until_the_plugin_has_stopped_writing() {
        let dir = Folder::new("settle");
        dir.write(FILM);
        // Written an hour before: quiet at once.
        let late = clock();
        let start = late.now();
        settle(&[dir.0.join("P2P Movies")], &late);
        assert_eq!(late.now(), start);
        // Written "now": it waits QUIET.
        let now = Fake(Cell::new(newest(&dir.0.join("P2P Movies"))));
        let start = now.now();
        settle(&[dir.0.join("P2P Movies")], &now);
        assert!(
            (now.now() - start - QUIET).abs() < 1.0,
            "{}",
            now.now() - start
        );
    }

    #[test]
    fn the_folders_are_those_setup_makes() {
        let python = include_str!("../../p2p_stream.py");
        assert!(python.contains("CATALOG = '/config/p2pstream'"));
        assert!(python.contains("CATALOG_ON_SSD = ('appdata', 'jellyfin', 'p2pstream')"));
        assert!(python.contains("('P2P Movies', 'movies', 'Streaming films'), ('P2P Shows', 'tvshows', 'Streaming shows')"));
    }
}
