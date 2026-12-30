//! Whether nothing else is at work on the drives, for work that can wait (a drive's test of
//! itself, the weekly look at what takes the space). It only looks and takes no lock, so such work never keeps a backup
//! or a person's change waiting.
use crate::{apps, common, nest, system_update};
use std::{collections::BTreeMap, fs, path::Path};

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
        || mirror_at_work(Path::new("/sys/block"))
        || btrfs_at_work(Path::new("/sys/fs/btrfs"), &scrubbing);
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
/// Whether a Btrfs filesystem under `pools` is being balanced, given a new drive or changed
/// otherwise (the kernel names that task), or is being scrubbed, which it does not name.
fn btrfs_at_work(pools: &Path, scrubbing: &dyn Fn() -> bool) -> bool {
    let tasks: Vec<String> = fs::read_dir(pools)
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|pool| fs::read_to_string(pool.path().join("exclusive_operation")).ok())
        .collect();
    tasks.iter().any(|task| task.trim() != "none") || (!tasks.is_empty() && scrubbing())
}
/// Whether an open Btrfs filesystem is being scrubbed, as Btrfs says it.
fn scrubbing() -> bool {
    let mounts = fs::read_to_string("/proc/self/mounts").unwrap_or_default();
    btrfs_folders(&mounts).iter().any(|folder| {
        let (code, said) = common::probe(&["btrfs", "scrub", "status", folder], 15);
        code == 0 && scrub_runs(&said)
    })
}
/// One folder of each open Btrfs filesystem, from the kernel's list of mounts.
fn btrfs_folders(mounts: &str) -> Vec<&str> {
    let mut found: BTreeMap<&str, &str> = BTreeMap::new();
    for line in mounts.lines() {
        if let [device, folder, "btrfs", ..] = line.split_whitespace().collect::<Vec<_>>()[..] {
            found.entry(device).or_insert(folder);
        }
    }
    found.into_values().collect()
}
/// `btrfs scrub status` has a line "Status:           running".
fn scrub_runs(said: &str) -> bool {
    said.lines()
        .filter_map(|line| line.trim().strip_prefix("Status:"))
        .any(|state| state.trim() == "running")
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
    #[test]
    fn a_btrfs_balance_or_scrub_is_work() {
        let pools =
            crate::testkit::temp_dir().join(format!("neko-quiet-btrfs-{}", std::process::id()));
        let _ = fs::remove_dir_all(&pools);
        // No Btrfs filesystem: nobody is asked about a scrub.
        assert!(!btrfs_at_work(&pools, &|| panic!("asked")));
        fs::create_dir_all(pools.join("features")).unwrap();
        fs::create_dir_all(pools.join("aabb")).unwrap();
        for (word, scrub, at_work) in [
            ("none\n", false, false),
            ("none\n", true, true),
            ("balance\n", false, true),
            ("device replace\n", false, true),
        ] {
            fs::write(pools.join("aabb/exclusive_operation"), word).unwrap();
            assert_eq!(btrfs_at_work(&pools, &|| scrub), at_work, "{word}");
        }
        fs::remove_dir_all(&pools).unwrap();
        assert!(scrub_runs(
            "UUID: aabb\nStatus:           running\nDuration: 0:01"
        ));
        assert!(!scrub_runs("UUID: aabb\nStatus:           finished"));
        let mounts = "/dev/sda1 / btrfs rw 0 0\n/dev/sda1 /home btrfs rw 0 0\n/dev/sdb1 /mnt/x ext4 rw 0 0\n/dev/sdc /mnt/pool btrfs rw 0 0";
        assert_eq!(btrfs_folders(mounts), ["/", "/mnt/pool"]);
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
