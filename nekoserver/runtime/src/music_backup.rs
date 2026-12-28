//! Incremental, immutable music objects plus a verified inventory per successful run.
use crate::{
    backup,
    common::{self, Error, Result},
    words::{counted, filled, listed_first, Forms, Technical},
    Args,
};
use serde_json::json;
use std::{
    fs,
    os::unix::fs::MetadataExt,
    path::{Component, Path, PathBuf},
};
/// A file changed in the last 10 minutes may still be being written (a download or an
/// import): it waits for the next run, and the rest of the library is backed up now.
const SETTLE: f64 = 600.0;
/// The files to back up (`rows`) and, in `waiting`, the ones changed too recently.
fn inventory(
    root: &Path,
    current: &Path,
    rows: &mut Vec<serde_json::Value>,
    waiting: &mut Vec<String>,
) -> Result<()> {
    common::safe(current)?;
    // Named: a music folder that is gone (the library moved, a folder removed while it
    // was listed) would otherwise fail the backup with "No such file or directory" and no
    // name.
    for entry in fs::read_dir(current).map_err(|e| common::at(e, current))? {
        let path = entry.map_err(|e| common::at(e, current))?.path();
        common::safe(&path)?;
        let meta = fs::symlink_metadata(&path).map_err(|e| common::at(e, &path))?;
        if meta.is_dir() {
            inventory(root, &path, rows, waiting)?;
        } else if meta.is_file() {
            let rel = path.strip_prefix(root).map_err(|_| {
                Error::new("NekoServer couldn't tell where a music file belongs in the backup")
            })?;
            let name = rel
                .to_str()
                .ok_or_else(|| Error::new("A music file has a name that is not valid text (UTF-8), so the backup can't record it. Rename it"))?;
            // A file dated far ahead (a wrong clock) is backed up: its date may never come.
            let modified = meta.mtime() as f64 + meta.mtime_nsec() as f64 / 1e9;
            if common::settling(modified, SETTLE) {
                waiting.push(name.to_string());
                continue;
            }
            // With its date (whole seconds), so a restore gives it back. Otherwise the music
            // comes back dated the day of the restore, as "recently added".
            rows.push(json!({"path":name,"size":meta.len(),"sha256":common::digest(&path)?,"mtime":meta.mtime()}));
        } else {
            return Err(Error::new("The music backup stopped because it found a link or a special file. It copies only normal files and folders"));
        }
    }
    Ok(())
}
/// The library listed again after copying, for comparison with the first listing
/// (`rows`). A file that waited then (and may have settled since) is left out of both; a
/// file changed during the run waits now, so it shows as changed. A file that was not
/// there at all then came in during the run: it waits for the next run too (added to
/// `waiting`). Explorer, a Mac's Finder and cp -a give a copied file its original's date,
/// so an album copied into the Music share during the run looks settled; without this
/// the whole night would fail with "Music library changed".
fn listed_again(
    sources: &[(String, PathBuf)],
    rows: &[serde_json::Value],
    waiting: &mut Vec<String>,
) -> Result<Vec<serde_json::Value>> {
    let (mut after, _waiting) = listing(sources)?;
    let before: std::collections::BTreeSet<&str> =
        rows.iter().filter_map(|r| r["path"].as_str()).collect();
    let mut arrived = vec![];
    after.retain(|r| {
        let path = r["path"].as_str().unwrap_or("");
        if waiting.iter().any(|w| w == path) {
            return false;
        }
        if !before.contains(path) {
            arrived.push(path.to_string());
            return false;
        }
        true
    });
    waiting.extend(arrived);
    Ok(after)
}
/// Where the person's own music folders are listed in a snapshot: under
/// this folder and the folder's name, apart from the library's own files.
const OWN: &str = "your-own";
/// What is copied: the library (no prefix), then each of the person's own music folders
/// on a network share that they asked to back up ("music_extra" in the jobs' settings:
/// [{"slot": "music", "path": <where setup mounts it>}]), each under OWN/<slot>.
fn sources(cfg: &serde_json::Value, library: PathBuf) -> Result<Vec<(String, PathBuf)>> {
    let mut found = vec![(String::new(), library)];
    for extra in cfg["music_extra"].as_array().into_iter().flatten() {
        let slot = extra["slot"].as_str().unwrap_or("");
        // Judged by its words, with the folders around it checked on the disk: the folder
        // itself is the person's share mounted there, and while the share is away any look
        // at it waits for it. It is looked at only once it answers (own_folders_there).
        let path = PathBuf::from(extra["path"].as_str().unwrap_or(""));
        let plain = path.is_absolute()
            && path
                .components()
                .all(|c| matches!(c, Component::RootDir | Component::Normal(_)));
        if !plain || path.parent().is_none_or(|up| common::safe(up).is_err()) {
            return Err(Error::new("The settings name a music folder that the music backup can't use. Run setup again: sudo bash install.sh"));
        }
        // Only a folder setup mounts under library/existing (existing_media.mount_point).
        let under_existing = path
            .parent()
            .is_some_and(|p| p.ends_with("library/existing"))
            && path.file_name().and_then(std::ffi::OsStr::to_str) == Some(slot);
        // Any slot of music: "music", "music-new", "music-2" ... (existing_media.slot_of).
        if !crate::media_folders::is_slot("music", slot) || !under_existing {
            return Err(Error::new("The settings name a music folder that the music backup can't use. Run setup again: sudo bash install.sh"));
        }
        found.push((format!("{OWN}/{slot}/"), path));
    }
    Ok(found)
}
/// Each of the person's own music folders is there now (`there`: mounted where setup puts
/// it, and answering a listing within a time limit). With its share away the folder is the
/// empty one left in its place: backing that up would save a "successful" inventory
/// without their music, so the run stops instead and the last good one stays the newest.
fn own_folders_there(sources: &[(String, PathBuf)], there: &dyn Fn(&Path) -> bool) -> Result<()> {
    for (_, path) in sources.iter().filter(|(prefix, _)| !prefix.is_empty()) {
        if !there(path) {
            return Err(Error::new(&filled(
                "Your own music folder ({folder}) is not responding: its network share is off or not connected. The music backup waits for it, and your last music backup stays the newest one",
                &[("folder", &Technical(path.display()))],
            )));
        }
        // It answers: now it may be looked at, and it must not be a link to elsewhere.
        common::safe(path)?;
    }
    Ok(())
}
/// A folder setup mounts is mounted (findmnt names it), and can be listed within 30
/// seconds: a share that stopped answering never holds the run up for hours.
fn mounted_and_answering(path: &Path) -> bool {
    let mounted = matches!(
        common::findmnt("TARGET", "--mountpoint", path, 10),
        Ok(Some(_))
    );
    mounted && common::answers(path, 30)
}
/// Every source listed: (rows sorted by path, files still being added).
fn listing(sources: &[(String, PathBuf)]) -> Result<(Vec<serde_json::Value>, Vec<String>)> {
    let (mut rows, mut waiting) = (vec![], vec![]);
    for (prefix, root) in sources {
        let (mut found, mut later) = (vec![], vec![]);
        inventory(root, root, &mut found, &mut later)?;
        for mut row in found {
            let name = row["path"].as_str().unwrap_or("").to_string();
            if prefix.is_empty() && name.starts_with(&format!("{OWN}/")) {
                return Err(Error::new(
                    "Your music library has a folder named your-own. NekoServer uses this name for your own music folders, so rename that folder",
                ));
            }
            row["path"] = json!(format!("{prefix}{name}"));
            rows.push(row);
        }
        waiting.extend(later.into_iter().map(|name| format!("{prefix}{name}")));
    }
    rows.sort_by(|a, b| a["path"].as_str().cmp(&b["path"].as_str()));
    Ok((rows, waiting))
}
/// The file a row names, in the source it was listed from.
fn file_of(sources: &[(String, PathBuf)], path: &str) -> Result<PathBuf> {
    let (prefix, root) = sources
        .iter()
        .rev()
        .find(|(prefix, _)| !prefix.is_empty() && path.starts_with(prefix.as_str()))
        .or_else(|| sources.first())
        .ok_or_else(|| Error::new("NekoServer couldn't find the folder of a music file"))?;
    Ok(root.join(&path[prefix.len()..]))
}
pub fn run(a: &Args) -> Result<()> {
    let backup::Job {
        cfgpath: config,
        data,
        media,
        ..
    } = backup::recorded(a, "music", backup::open_job(a, 64000))?;
    let _lock = backup::recorded(a, "music", backup::coordinate(&config, &data, &media))?;
    backup::execute(Some(&data), "music", &config, || {
        backup::no_unfinished_update()?;
        // A HDD that drops out mid-run stops it (see common::expect_drive).
        let _hdd = common::expect_drive(&media)?;
        // Where setup put the music (the SSD or the media drive, "locations").
        let cfg = common::json(&config, 64000);
        let source = common::safe(&common::music_library(&cfg)?)?;
        let from = sources(&cfg, source)?;
        own_folders_there(&from, &mounted_and_answering)?;
        let root = common::safe(&media.join("backups/music"))?;
        let (rows, mut waiting) = listing(&from)?;
        common::directory(&root, 0o700)?;
        for row in &rows {
            backup::guard(&config, &data, &media)?;
            let hash = row["sha256"]
                .as_str()
                .ok_or_else(|| Error::new("A music file's checksum is missing from the list"))?;
            let path = row["path"]
                .as_str()
                .ok_or_else(|| Error::new("A music file's name is missing from the list"))?;
            let target = common::safe(&root.join("objects").join(&hash[..2]).join(hash))?;
            backup::verified_copy(&file_of(&from, path)?, &target, true, 0o600)?;
            if common::digest(&target)? != hash
                || Some(fs::metadata(&target)?.len()) != row["size"].as_u64()
            {
                return Err(Error::new("A copied music file didn't match the original, or the file changed meanwhile, so this backup was not finished"));
            }
        }
        // Refuse a partial catalogue if a download/import changed the source during copying.
        if listed_again(&from, &rows, &mut waiting)? != rows {
            return Err(Error::new(
                "The music library changed during the backup, so this backup was not finished",
            ));
        }
        backup::guard(&config, &data, &media)?;
        let snapshots = root.join("snapshots");
        common::directory(&snapshots, 0o700)?;
        let target = snapshots.join(format!(
            "{}-{}.json",
            (common::now() * 1_000_000.0) as u64,
            std::process::id()
        ));
        if target.exists() {
            return Err(Error::new("A music backup with this name already exists"));
        }
        common::atomic_json(
            &target,
            &json!({"format":"neko-music-backup-v1","created_at":common::now(),"files":rows,"waiting":waiting}),
        )?;
        if !waiting.is_empty() {
            let said = counted(
                waiting.len(),
                &Forms::new(
                    "Music backup: {count} file waits for the next backup, because it changed in the last 10 minutes or was added during this backup: {files}",
                    "Music backup: {count} files wait for the next backup, because they changed in the last 10 minutes or were added during this backup: {files}",
                ),
                &[("files", &listed_first(waiting.as_slice(), 10))],
            );
            println!("{said}");
        }
        Ok(())
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn the_persons_own_music_folder_is_listed_apart_and_copied_from_where_it_is() {
        let top = crate::testkit::temp_dir().join(format!("neko-music-own-{}", std::process::id()));
        let _ = fs::remove_dir_all(&top);
        let library = top.join("library/music");
        let own = top.join("library/existing/music");
        fs::create_dir_all(library.join("Album")).unwrap();
        fs::create_dir_all(own.join("Mine")).unwrap();
        let old = std::time::SystemTime::now() - std::time::Duration::from_secs(86400);
        for path in [library.join("Album/a.flac"), own.join("Mine/b.flac")] {
            fs::write(&path, b"x").unwrap();
            fs::File::options()
                .write(true)
                .open(&path)
                .unwrap()
                .set_modified(old)
                .unwrap();
        }
        let cfg = json!({"music_extra": [{"slot": "music", "path": own}]});
        let from = sources(&cfg, library.clone()).unwrap();
        let (rows, waiting) = listing(&from).unwrap();
        let names: Vec<_> = rows
            .iter()
            .map(|r| r["path"].as_str().unwrap().to_string())
            .collect();
        assert_eq!(names, ["Album/a.flac", "your-own/music/Mine/b.flac"]);
        assert!(waiting.is_empty());
        assert_eq!(
            file_of(&from, "your-own/music/Mine/b.flac").unwrap(),
            own.join("Mine/b.flac")
        );
        assert_eq!(
            file_of(&from, "Album/a.flac").unwrap(),
            library.join("Album/a.flac")
        );
        // Only a folder under library/existing, named as its slot.
        let elsewhere =
            json!({"music_extra": [{"slot": "music", "path": top.join("library/music")}]});
        assert!(sources(&elsewhere, library.clone()).is_err());
        // A second music folder has a slot of its own; another kind's never passes.
        let second = top.join("library/existing/music-2");
        let more = json!({"music_extra": [{"slot": "music-2", "path": second}]});
        assert_eq!(
            sources(&more, library.clone()).unwrap()[1],
            ("your-own/music-2/".to_string(), second.clone())
        );
        let films = top.join("library/existing/movies-2");
        let other = json!({"music_extra": [{"slot": "movies-2", "path": films}]});
        assert!(sources(&other, library.clone()).is_err());
        // With its share away, the run stops before anything is listed or saved.
        assert!(own_folders_there(&from, &|_| true).is_ok());
        let said = own_folders_there(&from, &|path| path != own.as_path())
            .unwrap_err()
            .to_string();
        assert!(said.contains("Your own music folder"), "{said}");
        assert!(
            said.contains("your last music backup stays the newest one"),
            "{said}"
        );
        // A link in place of the folder is refused once it answers; ".." never passes.
        let linked = top.join("library/existing/music");
        if linked.exists() || linked.is_symlink() {
            let _ = fs::remove_dir_all(&linked);
            let _ = fs::remove_file(&linked);
        }
        fs::create_dir_all(linked.parent().unwrap()).unwrap();
        std::os::unix::fs::symlink("/etc", &linked).unwrap();
        let rows = vec![("own/music/".to_string(), linked.clone())];
        assert!(own_folders_there(&rows, &|_| true).is_err());
        let away = json!({"music_extra": [{"slot": "music", "path": format!("{}/../etc/music", top.display())}]});
        assert!(sources(&away, library.clone()).is_err());
        // The library alone needs no share: never checked.
        let alone = sources(&json!({}), library.clone()).unwrap();
        assert!(own_folders_there(&alone, &|_| false).is_ok());
        let _ = fs::remove_dir_all(&top);
    }
    #[test]
    fn a_file_still_being_added_waits_instead_of_failing_the_backup() {
        let root = crate::testkit::temp_dir().join(format!("neko-music-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("Album")).unwrap();
        let day = std::time::Duration::from_secs(86400);
        let set = |name: &str, when: std::time::SystemTime| {
            let path = root.join(name);
            fs::write(&path, name).unwrap();
            fs::File::options()
                .write(true)
                .open(&path)
                .unwrap()
                .set_modified(when)
                .unwrap();
        };
        let now = std::time::SystemTime::now();
        set("Album/old.flac", now - day);
        set("Album/new.flac", now);
        // Dated a year ahead by a wrong clock: backed up, not left waiting for a year.
        set("Album/ahead.flac", now + day * 365);
        let (mut rows, mut waiting) = (vec![], vec![]);
        inventory(&root, &root, &mut rows, &mut waiting).unwrap();
        let mut names: Vec<&str> = rows.iter().map(|r| r["path"].as_str().unwrap()).collect();
        names.sort();
        assert_eq!(names, ["Album/ahead.flac", "Album/old.flac"]);
        assert_eq!(waiting, ["Album/new.flac"]);
        // Each file's date is listed, for the restore to give back.
        let old = fs::metadata(root.join("Album/old.flac")).unwrap().mtime();
        assert!(rows
            .iter()
            .any(|r| r["path"] == "Album/old.flac" && r["mtime"] == old));
        rows.sort_by(|a, b| a["path"].as_str().cmp(&b["path"].as_str()));
        // It settles during the run: not counted as a change.
        set("Album/new.flac", now - day);
        assert_eq!(
            listed_again(
                &[(String::new(), root.clone())],
                &rows,
                &mut waiting.clone()
            )
            .unwrap(),
            rows
        );
        // A file that was backed up and then changes during the run is a change.
        set("Album/old.flac", now);
        assert_ne!(
            listed_again(
                &[(String::new(), root.clone())],
                &rows,
                &mut waiting.clone()
            )
            .unwrap(),
            rows
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn an_album_copied_in_with_its_old_dates_during_the_run_waits_instead_of_failing_it() {
        // Windows Explorer, a Mac's Finder, cp -a and rsync -a give a copied file its
        // original's date (over Samba the data, then the dates, arrive: mtime in 2019 and
        // ctime now). An album copied into the Music share while the nightly backup runs
        // must wait for the next run, not fail the night with "Music library changed".
        let root =
            crate::testkit::temp_dir().join(format!("neko-music-copied-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("Album")).unwrap();
        let old = std::time::SystemTime::now() - std::time::Duration::from_secs(5 * 365 * 86400);
        let copied = |name: &str| {
            let path = root.join(name);
            fs::write(&path, name).unwrap();
            fs::File::options()
                .write(true)
                .open(&path)
                .unwrap()
                .set_modified(old)
                .unwrap();
        };
        copied("Album/00.flac");
        let sources = [(String::new(), root.clone())];
        let (rows, mut waiting) = listing(&sources).unwrap();
        assert_eq!(rows.len(), 1);
        assert!(waiting.is_empty());
        // Copied in between the two listings: dated years back, written just now.
        copied("Album/01.flac");
        assert_eq!(listed_again(&sources, &rows, &mut waiting).unwrap(), rows);
        // It is named among the files that wait for the next run (the snapshot says so).
        assert_eq!(waiting, ["Album/01.flac"]);
        // A file of the first listing that changed is still a change.
        fs::write(root.join("Album/00.flac"), "other").unwrap();
        assert_ne!(listed_again(&sources, &rows, &mut vec![]).unwrap(), rows);
        fs::remove_dir_all(root).unwrap();
    }
}
