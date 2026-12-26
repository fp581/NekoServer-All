//! Reapply only a verified internal SATA media HDD's legacy standby timer.
use crate::{
    backup,
    common::{self, Error, Result},
    startup,
    words::{counted, filled, Named, Technical},
    Args,
};
use std::path::{Component, Path, PathBuf};
fn output(args: &[&str]) -> Result<String> {
    let (code, text) = common::command(args, 20)?;
    if code != 0 {
        return Err(Error::new("NekoServer couldn't read the drive's details"));
    }
    Ok(text.trim().into())
}
/// The block device behind what findmnt reports: for a Btrfs subvolume that is
/// "/dev/sdb1[/@media]", and the device is the part before the bracket.
fn block_device(source: &str) -> &str {
    source.split('[').next().unwrap_or(source)
}
fn device(value: &str) -> Result<PathBuf> {
    let name = block_device(value);
    let name = name.strip_prefix("/dev/").unwrap_or(name);
    if name.is_empty() || !name.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return Err(Error::new("NekoServer doesn't recognise this drive's name"));
    }
    Ok(Path::new("/dev").join(name))
}
/// A /dev path made only of plain names (/dev/sdb1, /dev/mapper/luks-3f2a, /dev/dm-2).
fn plain_device(path: &Path) -> bool {
    path.strip_prefix("/dev").is_ok_and(|rest| {
        rest.components().next().is_some()
            && rest.components().all(|part| match part {
                Component::Normal(name) => name.to_str().is_some_and(|name| {
                    !name.starts_with(['-', '.'])
                        && name
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b"-_.+:".contains(&b))
                }),
                _ => false,
            })
    })
}
/// The device findmnt reports for the HDD, resolved through its link (/dev/mapper/<name>
/// links to /dev/dm-N), for lsblk to say what it is. An encrypted (LUKS) or LVM drive is
/// such a device; it is only classified, never given to hdparm (`device` stays strict).
fn source_device(
    value: &str,
    resolve: impl Fn(&Path) -> std::io::Result<PathBuf>,
) -> Result<PathBuf> {
    let path = Path::new(block_device(value));
    if !plain_device(path) {
        return Err(Error::new("NekoServer doesn't recognise this drive's name"));
    }
    let real = resolve(path).map_err(|_| Error::new("NekoServer couldn't find the media drive"))?;
    if !plain_device(&real) {
        return Err(Error::new("NekoServer doesn't recognise this drive's name"));
    }
    Ok(real)
}
/// The devices of the HDD's filesystem: the one findmnt names (`source`) and, for a Btrfs
/// pool ("<uuid> btrfs" in `ids`), every other device of it, since findmnt names only the
/// one with the lowest device ID and the timer is for each drive of the pool.
fn with_members(
    source: &str,
    ids: &str,
    listed: impl FnOnce(&str) -> Option<Vec<String>>,
) -> Vec<String> {
    let mut all = vec![source.to_string()];
    if let [uuid, "btrfs"] = ids.split_whitespace().collect::<Vec<_>>()[..] {
        all.extend(
            listed(uuid)
                .unwrap_or_default()
                .into_iter()
                .filter(|d| d != source),
        );
    }
    all
}
/// The whole disk under a device of the HDD's filesystem, None for an encrypted, LVM or
/// RAID device (the disks under it are not set one by one).
fn disk_of(member: &str) -> Result<Option<PathBuf>> {
    let source = source_device(member, |path: &Path| std::fs::canonicalize(path))?;
    let text = source.to_string_lossy();
    Ok(
        match output(&["lsblk", "-dn", "-o", "TYPE", "--", &text])?.as_str() {
            "disk" => Some(device(&text)?),
            "part" => Some(device(&output(&[
                "lsblk", "-dn", "-o", "PKNAME", "--", &text,
            ])?)?),
            _ => None,
        },
    )
}
fn standby(cfg: &serde_json::Value) -> Result<u64> {
    match cfg["server_os"]["hdd_policy"]
        .as_str()
        .unwrap_or("keep_spinning")
    {
        "keep_spinning" => Ok(0),
        "idle" => {
            let minutes = cfg["server_os"]["hdd_idle_minutes"].as_u64().unwrap_or(0);
            if !(30..=330).contains(&minutes) || !minutes.is_multiple_of(30) {
                return Err(Error::new("\"hdd_idle_minutes\" under \"server_os\" in my-config.json must be 30 to 330, in steps of 30"));
            }
            Ok(240 + minutes / 30)
        }
        _ => Err(Error::new(
            "\"hdd_policy\" under \"server_os\" in my-config.json is not one NekoServer knows",
        )),
    }
}
/// What is said (of `{drive}`) when the standby timer is not for this drive, from lsblk's TYPE, ROTA and TRAN of the
/// whole disk; None for an internal spinning SATA disk, the one hdparm's timer is for.
/// The others keep their own power settings: a USB case may ignore the timer or pass it
/// on wrongly, and an SSD does not spin.
fn not_for_timer(shape: &str) -> Option<String> {
    match shape.split_whitespace().collect::<Vec<_>>().as_slice() {
        ["disk", "1", "sata"] => None,
        [_, _, "usb"] => Some(
            "{drive} keeps its own power settings, because it is connected by USB".to_string(),
        ),
        [_, "0", ..] => Some(
            "{drive} keeps its own power settings, because it is not a spinning disk".to_string(),
        ),
        [_, _, other] => Some(filled(
            "{drive} keeps its own power settings, because it is not an internal SATA disk (it is connected by {connection})",
            &[("connection", &Technical(other))],
        )),
        _ => Some(
            "{drive} keeps its own power settings, because Linux doesn't show that it is a SATA disk"
                .to_string(),
        ),
    }
}
/// What the service did for one drive: whether it set the standby timer (`applied`), and
/// in words what was set or why the drive keeps its own settings.
#[derive(Debug, PartialEq)]
struct Said {
    applied: bool,
    words: String,
}
impl std::fmt::Display for Said {
    /// The line setup shows from the service's log (server_os.py hdd_service_said).
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Drive power settings: {}", self.words)
    }
}
/// How the line for programs begins that follows each Said line in the service's log:
/// setup reads it (server_os.py hdd_result) rather than the words. A format, never
/// reworded.
const RESULT_LINE: &str = "NekoServer HDD policy result: ";
/// Say `said` in the log: the line for people, then the same as JSON for setup.
fn tell(said: &Said) {
    println!("{said}");
    println!(
        "{RESULT_LINE}{}",
        serde_json::json!({"applied": said.applied, "said": said.words})
    );
}
/// The drive keeps its own settings, and why.
fn left_to_drive(sentence: &str, named: &Named) -> Said {
    Said {
        applied: false,
        words: filled(sentence, named),
    }
}
pub fn run(a: &Args) -> Result<()> {
    let backup::Job {
        cfgpath: config,
        cfg,
        data,
        media,
    } = backup::open_job(a, 64000)?;
    standby(&cfg)?;
    if common::nfs_export(&cfg["storage"]["media_hdd"]).is_some() {
        tell(&left_to_drive("The media drive is a folder on the network storage box, which looks after its own disks", &[]));
        return Ok(());
    }
    let source = common::findmnt("SOURCE", "--mountpoint", &media, 20)?
        .ok_or_else(|| Error::new("The media drive is not connected"))?;
    if !source.starts_with("/dev/") {
        return Err(Error::new(
            "The media drive is not a drive whose power settings NekoServer can change",
        ));
    }
    // A copy of the HDD left connected would be counted as a device of a pool.
    startup::copies(&cfg)?;
    let raw = block_device(&source).to_string();
    let ids = common::findmnt("UUID,FSTYPE", "--mountpoint", &media, 20)?.unwrap_or_default();
    let mut disks: Vec<PathBuf> = vec![];
    for member in with_members(&raw, &ids, startup::devices_with_uuid) {
        match disk_of(&member)? {
            Some(disk) if !disks.contains(&disk) => disks.push(disk),
            Some(_) => {}
            None => {
                tell(&left_to_drive("The media drive keeps its own power settings, because it is an encrypted, LVM or RAID device", &[]));
                return Ok(());
            }
        }
    }
    let several = disks.len() > 1;
    let mut timed = vec![];
    for disk in disks {
        let shape = output(&[
            "lsblk",
            "-dn",
            "-o",
            "TYPE,ROTA,TRAN",
            "--",
            &disk.to_string_lossy(),
        ])?;
        match not_for_timer(&shape) {
            Some(why) if several => tell(&left_to_drive(
                &why,
                &[("drive", &Technical(disk.display()))],
            )),
            Some(why) => tell(&left_to_drive(&why, &[("drive", &"The media drive")])),
            None => timed.push(disk),
        }
    }
    if timed.is_empty() {
        return Ok(());
    }
    // Resolve again immediately before mutation; never use a guessed /dev/sdX.
    backup::guard(&config, &data, &media)?;
    let again = output(&[
        "findmnt",
        "-n",
        "-o",
        "SOURCE",
        "--mountpoint",
        &media.to_string_lossy(),
    ])?;
    if block_device(&again) != raw {
        return Err(Error::new("Another drive took the media drive's place while its power settings were being changed"));
    }
    let timer = standby(&cfg)?;
    for disk in timed {
        let shown = disk.to_string_lossy();
        let line = match common::command(&["hdparm", "-S", &timer.to_string(), &shown], 20) {
            Ok((code, _)) => applied(&shown, timer, code, &common::last_stderr()),
            Err(_) => no_answer(&shown),
        };
        tell(&line);
    }
    Ok(())
}
/// The line for a disk that did not answer hdparm within its 20 seconds: like a refusal,
/// the drive keeps its own settings, and the service does not fail at every start with
/// only "hdparm took longer than 20 seconds".
fn no_answer(disk: &str) -> Said {
    left_to_drive(
        "{disk} keeps its own power settings, because it did not answer the standby timer within 20 seconds. If this happens at every start, look at its health on the dashboard",
        &[("disk", &Technical(disk))],
    )
}
/// The line for one disk once hdparm has run: what was set, or, when the drive (or its
/// controller) refused the standby timer, that it keeps its own power settings, with
/// hdparm's reason. A refusal is the drive's answer, not a fault: failing for it would
/// leave the service failed at every start, for a drive that works.
fn applied(disk: &str, timer: u64, code: i32, said: &str) -> Said {
    if code != 0 {
        let sentence = if said.is_empty() {
            "{disk} keeps its own power settings, because it refused the standby timer (hdparm ended with exit code {code})"
        } else {
            "{disk} keeps its own power settings, because it refused the standby timer (hdparm said: {said})"
        };
        return left_to_drive(
            sentence,
            &[("disk", &Technical(disk)), ("code", &code), ("said", &said)],
        );
    }
    let sentence = if timer == 0 {
        "{disk} keeps spinning, because its standby timer is off"
    } else {
        "{disk} stops spinning after {minutes} without use"
    };
    let minutes = counted(timer.saturating_sub(240) * 30, &common::MINUTES, &[]);
    Said {
        applied: true,
        words: filled(
            sentence,
            &[("disk", &Technical(disk)), ("minutes", &minutes)],
        ),
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn idle_timer_encoding_and_invalid_policies() {
        for (minutes, code) in [(30, 241), (60, 242), (330, 251)] {
            assert_eq!(standby(&serde_json::json!({"server_os":{"hdd_policy":"idle","hdd_idle_minutes":minutes}})).unwrap(), code);
        }
        for minutes in [0, 1, 29, 31, 331] {
            assert!(standby(
                &serde_json::json!({"server_os":{"hdd_policy":"idle","hdd_idle_minutes":minutes}})
            )
            .is_err());
        }
        assert!(standby(&serde_json::json!({"server_os":{"hdd_policy":"unchanged"}})).is_err());
    }
    #[test]
    fn only_an_internal_spinning_sata_disk_gets_the_timer() {
        assert_eq!(not_for_timer("disk 1 sata"), None);
        assert_eq!(not_for_timer(" disk   1 sata\n"), None);
        assert_eq!(
            not_for_timer("disk 1 usb").unwrap(),
            "{drive} keeps its own power settings, because it is connected by USB"
        );
        assert_eq!(
            not_for_timer("disk 0 nvme").unwrap(),
            "{drive} keeps its own power settings, because it is not a spinning disk"
        );
        assert_eq!(
            not_for_timer("disk 0 sata").unwrap(),
            "{drive} keeps its own power settings, because it is not a spinning disk"
        );
        assert!(not_for_timer("disk 1 sas").unwrap().contains("sas"));
        // A virtual disk reports no connection at all.
        assert!(not_for_timer("disk 1").unwrap().contains("doesn't show"));
        assert_eq!(
            left_to_drive(
                &not_for_timer("disk 1 usb").unwrap(),
                &[("drive", &"The media drive")]
            )
            .to_string(),
            "Drive power settings: The media drive keeps its own power settings, because it is connected by USB"
        );
    }
    #[test]
    fn a_drive_that_refuses_the_timer_is_left_to_itself_not_failed() {
        // What a disk that rejects the timer gives (exit 22) is a line, not an error.
        let said = "HDIO_DRIVE_CMD(setidle) failed: Invalid argument";
        assert_eq!(
            applied("/dev/sdb", 242, 22, said).to_string(),
            "Drive power settings: /dev/sdb keeps its own power settings, because it refused the standby timer (hdparm said: HDIO_DRIVE_CMD(setidle) failed: Invalid argument)"
        );
        assert!(applied("/dev/sdb", 242, 5, "")
            .to_string()
            .contains("(hdparm ended with exit code 5)"));
        assert_eq!(
            applied("/dev/sdb", 242, 0, "").to_string(),
            "Drive power settings: /dev/sdb stops spinning after 60 minutes without use"
        );
        assert_eq!(
            applied("/dev/sdb", 0, 0, "").to_string(),
            "Drive power settings: /dev/sdb keeps spinning, because its standby timer is off"
        );
        let source = include_str!("os_policy.rs");
        assert!(!source.contains(&["HDD standby command ", "refused"].concat()));
        // A drive that does not answer in time is said so, and the service does not fail.
        let late = no_answer("/dev/sdb").to_string();
        assert!(
            late.starts_with("Drive power settings: /dev/sdb keeps its own power settings, because it did not answer"),
            "{late}"
        );
        assert!(source.contains("Err(_) => no_answer(&shown),"));
        // Whether the timer was set is said for programs too, whatever the words.
        assert!(applied("/dev/sdb", 242, 0, "").applied);
        assert!(!applied("/dev/sdb", 242, 22, said).applied && !no_answer("/dev/sdb").applied);
        assert_eq!(RESULT_LINE, "NekoServer HDD policy result: ");
    }
    #[test]
    fn device_paths_are_narrow() {
        assert_eq!(device("sda").unwrap(), PathBuf::from("/dev/sda"));
        // What hdparm is given: a plain disk name only, never a mapper path.
        for name in ["../sda", "/dev/mapper/disk", "sda\n-S1", ""] {
            assert!(device(name).is_err());
        }
        // A Btrfs subvolume: the device is what comes before the bracket.
        assert_eq!(
            device("/dev/sdb1[/@media]").unwrap(),
            PathBuf::from("/dev/sdb1")
        );
        assert_eq!(block_device("/dev/sdb1[/media]"), "/dev/sdb1");
        assert_eq!(block_device("/dev/sdb1"), "/dev/sdb1");
        assert!(device("/dev/sdb1[/../x]").is_ok()); // only the device part is used
    }
    #[test]
    fn an_encrypted_or_lvm_hdd_is_classified_not_refused() {
        // /dev/mapper/<name> links to /dev/dm-N; lsblk then says crypt or lvm, and the
        // drive is left to itself instead of the service failing at every start.
        let links = |path: &Path| -> std::io::Result<PathBuf> {
            Ok(match path.to_str() {
                Some("/dev/mapper/luks-3f2a") => PathBuf::from("/dev/dm-0"),
                Some("/dev/mapper/vg-media") => PathBuf::from("/dev/dm-2"),
                Some("/dev/mapper/evil") => PathBuf::from("/etc/passwd"),
                _ => path.to_path_buf(),
            })
        };
        for (source, real) in [
            ("/dev/mapper/luks-3f2a", "/dev/dm-0"),
            ("/dev/mapper/vg-media[/@media]", "/dev/dm-2"),
            ("/dev/dm-2", "/dev/dm-2"),
            ("/dev/md127", "/dev/md127"),
            ("/dev/sdb1", "/dev/sdb1"),
        ] {
            assert_eq!(source_device(source, links).unwrap(), PathBuf::from(real));
        }
        for bad in [
            "/dev/mapper/evil",
            "/dev/../etc/passwd",
            "/dev/mapper/-S1",
            "/dev/",
            "/etc/x",
            "/dev/sd b",
        ] {
            assert!(source_device(bad, links).is_err(), "{bad}");
        }
        assert!(source_device("/dev/gone", |_: &Path| Err(std::io::Error::other("x"))).is_err());
    }
    #[test]
    fn every_device_of_a_btrfs_pool_gets_the_timer() {
        let listed = |uuid: &str| {
            assert_eq!(uuid, "pool-uuid");
            Some(vec!["/dev/sdb".to_string(), "/dev/sdc".to_string()])
        };
        assert_eq!(
            with_members("/dev/sdb", "pool-uuid btrfs", listed),
            ["/dev/sdb", "/dev/sdc"]
        );
        let unused = |_: &str| -> Option<Vec<String>> { panic!("only a Btrfs pool is listed") };
        assert_eq!(with_members("/dev/sdb1", "u ext4", unused), ["/dev/sdb1"]);
        assert_eq!(
            with_members("/dev/sdb", "pool-uuid btrfs", |_| None),
            ["/dev/sdb"]
        );
    }
}
