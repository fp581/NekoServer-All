//! What the next monthly check and the next app updates need free on each drive, measured
//! days ahead for the dashboard. The night itself measures again (`room`), and its answer
//! decides. Nothing here deletes or writes anything.
use super::{
    image_bytes, keep_snapshots, monthly_runs, names_or_none, needs, reserve_for, reserve_setting,
    secrets_key_ready, snapshot_paths, Need, MONTHLY_FOLDER, SECRETS_KEY_DIR,
};
use crate::{common::Result, space_history::files_in};
use serde_json::Value;
use std::path::{Path, PathBuf};

/// The room needed on one drive, without the reserve kept free there.
pub(crate) struct Ahead {
    /// The drive's folder, or the one an app has on a drive of its own.
    pub(crate) folder: PathBuf,
    pub(crate) bytes: u64,
    /// The night keeps its reserve free there too.
    pub(crate) reserve: bool,
}
impl From<Need> for Ahead {
    fn from(need: Need) -> Self {
        Ahead {
            folder: need.root,
            bytes: need.bytes,
            reserve: !need.own_drive,
        }
    }
}

/// The room each night keeps free on a drive, before a small drive's own limit (`share`).
pub(crate) fn reserve(cfg: &Value) -> u64 {
    reserve_setting(cfg)
}
/// That reserve on a drive of `size` bytes.
pub(crate) fn share(reserve: u64, size: u64) -> u64 {
    reserve_for(reserve, size)
}
/// The apps the monthly check and the updates cover, none on a server without any.
pub(crate) fn apps(cfg: &Value) -> Result<Vec<String>> {
    names_or_none(cfg)
}
/// What the monthly check of all `apps` needs.
pub(crate) fn of_monthly_check(cfg: &Value, data: &Path, apps: &[String]) -> Result<Vec<Ahead>> {
    ahead(cfg, data, apps, true, image_bytes(apps)?)
}
/// What an ordinary update of `app` needs (Immich's next major needs more, and the Updates
/// page says how much before you choose it).
pub(crate) fn of_update(cfg: &Value, data: &Path, app: &str) -> Result<Vec<Ahead>> {
    let apps = [app.to_string()];
    ahead(cfg, data, &apps, false, image_bytes(&apps)?)
}
fn ahead(
    cfg: &Value,
    data: &Path,
    apps: &[String],
    audit: bool,
    images: u64,
) -> Result<Vec<Ahead>> {
    let sealing = secrets_key_ready(Path::new(SECRETS_KEY_DIR));
    let paths = snapshot_paths(apps, data, sealing);
    let found = needs(cfg, apps, &paths, (audit, false), images)?;
    Ok(found.into_iter().map(Ahead::from).collect())
}

/// The monthly snapshots on the media drive: the size of the unfinished ones, which the
/// monthly check deletes when it needs their room, and the size of those still to come
/// until as many are kept as the settings say.
pub(crate) fn monthly_snapshots(cfg: &Value, media: &Path) -> (u64, u64) {
    let runs = monthly_runs(media).unwrap_or_default();
    let folders = runs.iter().map(|run| media.join(MONTHLY_FOLDER).join(run));
    let (finished, unfinished): (Vec<PathBuf>, Vec<PathBuf>) =
        folders.partition(|run| finished(run));
    let to_come = keep_snapshots(cfg).saturating_sub(finished.len() as u64);
    let newest = finished.last().map_or(0, |run| files_in(run));
    (
        unfinished.iter().map(|run| files_in(run)).sum(),
        newest.saturating_mul(to_come),
    )
}
/// As `prune_monthly` counts them: the restore test passed.
fn finished(run: &Path) -> bool {
    ["restore-tests.json", "manifest.json"]
        .iter()
        .all(|file| run.join(file).is_file())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;

    const GIB: u64 = 1 << 30;

    fn scratch(name: &str) -> PathBuf {
        let folder = crate::testkit::temp_dir()
            .join(format!("neko-next-room-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }
    fn write(file: &Path, size: usize) {
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, vec![0; size]).unwrap();
    }
    /// Every file below `folder`, with its size.
    fn tree(folder: &Path) -> Vec<(PathBuf, u64)> {
        let mut found = vec![];
        for entry in fs::read_dir(folder).unwrap().flatten() {
            let path = entry.path();
            if path.is_dir() {
                found.extend(tree(&path));
            } else {
                found.push((path, entry.metadata().unwrap().len()));
            }
        }
        found.sort();
        found
    }

    #[test]
    fn asking_for_the_room_deletes_nothing() {
        let root = scratch("asks");
        let (data, media) = (root.join("ssd"), root.join("hdd"));
        write(&data.join("appdata/jellyfin/library.db"), 5000);
        write(&data.join("compose/jellyfin/compose.yaml"), 100);
        // Four finished snapshots of one month and an unfinished one: the night would
        // delete some of them.
        for run in 1..=4 {
            let folder = media.join(MONTHLY_FOLDER).join(format!("{run}00-1"));
            write(&folder.join("restore-tests.json"), 2);
            write(&folder.join("manifest.json"), 2);
        }
        write(&media.join(MONTHLY_FOLDER).join("900-1/data.tar"), 70);
        let cfg = json!({"data_mount": data, "media_mount": media,
            "maintenance": {"keep_snapshots": 1}});
        let before = tree(&root);
        let apps = ["jellyfin".to_string()];
        let monthly = ahead(&cfg, &data, &apps, true, GIB).unwrap();
        let update = ahead(&cfg, &data, &apps, false, GIB).unwrap();
        let (unfinished, to_come) = monthly_snapshots(&cfg, &media);
        assert_eq!(tree(&root), before);
        // Both folders are on one filesystem here: one need, for both.
        assert_eq!((monthly.len(), update.len()), (1, 1));
        assert!(monthly[0].bytes > 3 * GIB && monthly[0].reserve);
        assert_eq!((unfinished, to_come), (70, 0));
        fs::remove_dir_all(&root).unwrap();
    }
    #[test]
    fn the_snapshots_still_to_come_are_as_big_as_the_newest() {
        let media = scratch("to-come");
        let run = media.join(MONTHLY_FOLDER).join("100-1");
        write(&run.join("restore-tests.json"), 1);
        write(&run.join("manifest.json"), 1);
        write(&run.join("data.tar"), 98);
        let keep = |n: u64| json!({"maintenance": {"keep_snapshots": n}});
        assert_eq!(monthly_snapshots(&keep(3), &media), (0, 200));
        assert_eq!(monthly_snapshots(&keep(1), &media), (0, 0));
        // 0 keeps them all: how many that will be is not known.
        assert_eq!(monthly_snapshots(&keep(0), &media), (0, 0));
        fs::remove_dir_all(&media).unwrap();
    }
}
