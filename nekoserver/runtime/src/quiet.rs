//! Whether nothing else is at work on the drives, for work that can wait (the weekly look at
//! what takes the space). It only looks and takes no lock, so such work never keeps a backup
//! or a person's change waiting.
use crate::{apps, common, nest, system_update};
use std::{fs, path::Path};

/// Whether nothing is at work: no setup, change to the drives, upgrade or Add, no backup,
/// update or check, none of them stopped half way, and no mirror being rebuilt or checked.
/// `data`: the apps drive.
pub fn now(data: &Path) -> bool {
    let nest = common::json(Path::new(nest::fact("settings")), 64_000);
    let busy = common::setup_running()
        || common::operation_elsewhere(Path::new(*common::OPERATION_LOCK))
        || common::operation_elsewhere(&data.join("installer/recovery.lock"))
        || apps::journals().iter().any(|journal| journal.exists())
        || system_update::backup_elsewhere(&nest)
        || mirror_at_work(Path::new("/sys/block"));
    !busy
}
/// Whether an mdadm mirror under `block` is being rebuilt, checked or repaired.
fn mirror_at_work(block: &Path) -> bool {
    /// md's own words for an array that does nothing (the kernel's format).
    const RESTING: [&str; 2] = ["idle", "frozen"];
    let arrays = fs::read_dir(block).into_iter().flatten().flatten();
    arrays
        .filter_map(|array| fs::read_to_string(array.path().join("md/sync_action")).ok())
        .any(|action| !RESTING.contains(&action.trim()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_mirror_being_rebuilt_is_work() {
        let block = crate::testkit::temp_dir().join(format!("neko-quiet-{}", std::process::id()));
        let _ = fs::remove_dir_all(&block);
        fs::create_dir_all(block.join("sda")).unwrap();
        fs::create_dir_all(block.join("md0/md")).unwrap();
        let action = block.join("md0/md/sync_action");
        for (word, at_work) in [("idle\n", false), ("resync\n", true), ("check\n", true)] {
            fs::write(&action, word).unwrap();
            assert_eq!(mirror_at_work(&block), at_work, "{word}");
        }
        fs::remove_dir_all(&block).unwrap();
    }
    /// A task that holds the backups' lock in another process is seen, without a lock taken.
    #[test]
    fn a_backup_at_work_is_not_quiet() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-quiet-lock-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("installer")).unwrap();
        let lock = data.join("installer/recovery.lock");
        fs::write(&lock, "").unwrap();
        let mut backup = std::process::Command::new("flock")
            .arg(&lock)
            .args(["sleep", "30"])
            .spawn()
            .unwrap();
        while !common::operation_elsewhere(&lock) {
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        let quiet = now(&data);
        backup.kill().unwrap();
        backup.wait().unwrap();
        fs::remove_dir_all(&data).unwrap();
        assert!(!quiet);
    }
}
