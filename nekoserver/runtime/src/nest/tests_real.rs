//! The Family Nest with the real tools: restic, rest-server (append-only, private
//! repositories) and a slot made the way a host makes one (a disk image, ext4, mounted).
//! Ignored by a plain `cargo test`: they need root and the script's setup,
//! `tests/nest-real-tests.sh`, which sets:
//!
//! - `NEST_BASE`: an empty folder for the server's drives and the family's files;
//! - `NEST_RESTIC`, `NEST_REST_SERVER`, `NEST_HTPASSWD`: the three programs;
//! - `NEST_LONG=1` (optional): also the interrupted-upload test, which takes about 15
//!   minutes (restic saves what it has sent to its index every 10 minutes only).
//!
//! What they cannot show: two houses. Tailscale is replaced by the loopback network here
//! (the client's invite is pointed at 127.0.0.1), so the trip through two routers, an
//! ISP's CGNAT and a relay is acceptance test 1 on two real networks (FAMILY-NEST.md).
use super::client;
use super::host::{self, SlotRequest};
use super::invite::Invite;
use super::{read, write, Place};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

/// More than the index and the lists restic may write anew when it cleans up, and much less
/// than one of the packs (16 MB) an unfinished upload leaves behind.
const RESTIC_NOTES: u64 = 2_000_000;

fn env(name: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| panic!("{name} is set by nest-real-tests.sh"))
}

/// A nest on this computer: the host's place, its running backup service, and a family
/// member's place paired with one of its slots.
struct Nest {
    host: Place,
    family: Place,
    slot: String,
    server: Child,
    base: PathBuf,
}

impl Drop for Nest {
    fn drop(&mut self) {
        let _ = self.server.kill();
        let _ = self.server.wait();
        let mount = host::mount_of(&self.host, &self.slot);
        let _ = Command::new("umount").arg(&mount).status();
        let _ = Command::new("umount")
            .arg(self.base.join("host-media"))
            .status();
    }
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

fn random_file(path: &Path, bytes: usize) {
    let mut source = fs::File::open("/dev/urandom").unwrap();
    let mut out = fs::File::create(path).unwrap();
    std::io::copy(
        &mut std::io::Read::take(&mut source, bytes as u64),
        &mut out,
    )
    .unwrap();
}

/// The SHA-256 of every file under `root`, by its path below it.
fn hashes(root: &Path) -> BTreeMap<PathBuf, String> {
    let mut found = BTreeMap::new();
    let mut todo = vec![root.to_path_buf()];
    while let Some(dir) = todo.pop() {
        for entry in fs::read_dir(&dir).unwrap().flatten() {
            let path = entry.path();
            if path.is_dir() {
                todo.push(path);
            } else {
                let digest = Sha256::digest(fs::read(&path).unwrap());
                found.insert(
                    path.strip_prefix(root).unwrap().to_path_buf(),
                    format!("{digest:x}"),
                );
            }
        }
    }
    found
}

impl Nest {
    fn new(name: &str, quota_gb: u64) -> Nest {
        let base = PathBuf::from(env("NEST_BASE")).join(name);
        let _ = fs::remove_dir_all(&base);
        for folder in [
            "host-ssd",
            "host-media",
            "mounts",
            "family-ssd",
            "files",
            "auth",
        ] {
            fs::create_dir_all(base.join(folder)).unwrap();
        }
        // The media drive is a mount point, as on a real host: slots are made only on it
        // (host::images_drive_away).
        let media = base.join("host-media");
        assert!(Command::new("mount")
            .arg("--bind")
            .args([&media, &media])
            .status()
            .unwrap()
            .success());
        let port = free_port();
        let auth = base.join("auth/.htpasswd");
        fs::write(&auth, "").unwrap();
        let host = Place::from_settings(&json!({
            "data_mount": base.join("host-ssd"), "media_mount": base.join("host-media"),
            "mounts": base.join("mounts"), "restic": env("NEST_RESTIC"),
            "host": {"enabled": true, "address": "100.64.0.1", "host_name": "gran.example.ts.net", "port": port,
                "auth_file": auth, "htpasswd": [env("NEST_HTPASSWD"), "-iB", auth.display().to_string()]},
        }))
        .unwrap();
        host.prepare().unwrap();
        let server = Command::new(env("NEST_REST_SERVER"))
            .args([
                "--path",
                &base.join("mounts").display().to_string(),
                "--listen",
                &format!("127.0.0.1:{port}"),
                "--htpasswd-file",
                &auth.display().to_string(),
                "--append-only",
                "--private-repos",
            ])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        let started = Instant::now();
        while TcpStream::connect(("127.0.0.1", port)).is_err() {
            assert!(
                started.elapsed() < Duration::from_secs(10),
                "rest-server did not start"
            );
            std::thread::sleep(Duration::from_millis(100));
        }
        let request = SlotRequest::from_value(
            &json!({"name": "Amy", "quota_gb": quota_gb, "household": "Gran"}),
        )
        .unwrap();
        // No nest machine runs here: its state is given as signed in, and the family's
        // server reaches the backup service on loopback below.
        let machine = json!({"state": "on", "address": "100.64.0.2", "host_name": "gran-nest.example.ts.net"});
        let slot = host::create(&host, &request, &machine).unwrap();
        let text = host::take_invite(&host, &slot).expect("an invite for the new slot");
        assert!(
            host::take_invite(&host, &slot).is_none(),
            "the invite is shown once only"
        );
        // Tailscale's part, on one computer: the family's server reaches the nest on loopback.
        let mut invite = Invite::from_text(&text).unwrap();
        invite.address = "127.0.0.1".into();
        let family = Place::from_settings(&json!({
            "data_mount": base.join("family-ssd"), "restic": env("NEST_RESTIC"), "client": {"enabled": true},
        }))
        .unwrap();
        family.prepare().unwrap();
        common_write_invite(&family, &invite);
        // rest-server reads its logins again at most every 30 seconds.
        let started = Instant::now();
        while !client_can_open(&family, &invite) {
            assert!(
                started.elapsed() < Duration::from_secs(45),
                "the new login was never taken"
            );
            std::thread::sleep(Duration::from_secs(1));
        }
        Nest {
            host,
            family,
            slot,
            server,
            base,
        }
    }

    fn files(&self) -> PathBuf {
        self.base.join("files")
    }

    fn choose(&self, folders: &[&Path], limit_mbps: f64) {
        let list: Vec<String> = folders.iter().map(|f| f.display().to_string()).collect();
        write(
            &self.family.client_file("settings.json"),
            &json!({"folders": list, "time": "off", "limit_mbps": limit_mbps}),
        )
        .unwrap();
    }

    fn status(&self) -> Value {
        read(&self.family.client_file("status.json"))
    }

    fn snapshots(&self) -> Vec<Value> {
        client::snapshots(&self.family).unwrap();
        read(&self.family.client_file("snapshots.json"))["snapshots"]
            .as_array()
            .cloned()
            .unwrap_or_default()
    }

    fn restore(&self, snapshot: &str, into: &Path) -> Value {
        write(
            &self.family.client_file("restore-request.json"),
            &json!({"snapshot": snapshot, "target": into, "paths": []}),
        )
        .unwrap();
        client::restore(&self.family).unwrap();
        read(&self.family.client_file("restore.json"))
    }

    /// The family's restic, as the client job runs it.
    fn family_restic(&self) -> super::restic::Restic {
        client::restic_for(&self.family, &client::paired(&self.family).unwrap())
    }
}

fn common_write_invite(place: &Place, invite: &Invite) {
    crate::common::atomic_json(&place.pairing_file(), &invite.to_value()).unwrap();
}

fn client_can_open(place: &Place, invite: &Invite) -> bool {
    let restic = client::restic_for(place, invite);
    restic
        .run(
            &super::restic::args(&["cat", "config", "--no-lock"]),
            Duration::from_secs(30),
        )
        .is_ok_and(|d| d.code == 0)
}

/// Acceptance test 1, on one computer: a backup and a restore, compared by hash.
#[test]
#[ignore]
fn backed_up_files_come_back_the_same() {
    let nest = Nest::new("hash", 1);
    let photos = nest.files().join("Photos");
    fs::create_dir_all(photos.join("2024/summer")).unwrap();
    random_file(&photos.join("2024/summer/beach.jpg"), 3_000_000);
    random_file(&photos.join("2024/cat.png"), 700_000);
    fs::write(photos.join("notes.txt"), "Grandma's recipes").unwrap();
    nest.choose(&[&photos], 0.0);
    client::backup_now(&nest.family).unwrap();
    let status = nest.status();
    assert_eq!(status["state"], "completed", "{status}");
    let snapshot = status["last_success"]["snapshot"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(nest.snapshots()[0]["id"], snapshot.as_str());
    let into = nest.base.join("restored");
    let restored = nest.restore(&snapshot, &into);
    assert_eq!(restored["state"], "completed", "{restored}");
    // restic puts each file under its full path below the restore folder.
    let back = hashes(&into.join(photos.strip_prefix("/").unwrap()));
    assert_eq!(back, hashes(&photos));
    assert_eq!(back.len(), 3);
    // A restore never goes into a folder that holds files.
    let again = nest.restore(&snapshot, &into);
    assert_eq!(again["state"], "failed");
    assert!(again["message"].as_str().unwrap().contains("not empty"));
}

/// Immich's library goes along with no folder added, and stays out once it is unticked.
#[test]
#[ignore]
fn the_photos_go_along_until_they_are_unticked() {
    let mut nest = Nest::new("apps", 1);
    let library = nest.files().join("library");
    fs::create_dir_all(library.join("upload")).unwrap();
    random_file(&library.join("upload/beach.jpg"), 3_000_000);
    nest.family.settings["app_folders"] = json!({"photos": library});
    nest.choose(&[], 0.0);
    client::backup_now(&nest.family).unwrap();
    let status = nest.status();
    assert_eq!(status["state"], "completed", "{status}");
    let point = nest.snapshots()[0].clone();
    assert_eq!(point["paths"], json!([library]));
    let into = nest.base.join("restored");
    let restored = nest.restore(point["id"].as_str().unwrap(), &into);
    assert_eq!(restored["state"], "completed", "{restored}");
    let back = hashes(&into.join(library.strip_prefix("/").unwrap()));
    assert_eq!(back, hashes(&library));
    assert_eq!(back.len(), 1);
    // Unticked, with a folder of the person's own: only that one goes.
    let docs = nest.files().join("Documents");
    fs::create_dir_all(&docs).unwrap();
    fs::write(docs.join("diary.txt"), "today").unwrap();
    write(
        &nest.family.client_file("settings.json"),
        &json!({"folders": [docs], "time": "off", "opted_out": ["photos"]}),
    )
    .unwrap();
    client::backup_now(&nest.family).unwrap();
    assert_eq!(nest.snapshots()[0]["paths"], json!([docs]));
}

/// Acceptance test 3: the family's login cannot delete a backup; the host's maintenance
/// removes exactly what its dry run listed, even when a new backup came in meanwhile.
#[test]
#[ignore]
fn only_the_dry_run_is_removed_and_never_by_the_family() {
    let nest = Nest::new("retention", 1);
    let docs = nest.files().join("Documents");
    fs::create_dir_all(&docs).unwrap();
    let restic = nest.family_restic();
    let user = client::paired(&nest.family).unwrap().user;
    // Ten daily backups, ten days ago to yesterday.
    for day in (1..=10).rev() {
        fs::write(docs.join("diary.txt"), format!("day {day}")).unwrap();
        let time = (chrono::Local::now() - chrono::Duration::days(day))
            .format("%Y-%m-%d 12:00:00")
            .to_string();
        let done = restic
            .run(
                &super::restic::args(&[
                    "backup",
                    "--host",
                    &user,
                    "--time",
                    &time,
                    &docs.display().to_string(),
                ]),
                Duration::from_secs(120),
            )
            .unwrap();
        assert_eq!(done.code, 0, "{}", done.stderr);
    }
    let all: Vec<String> = nest
        .snapshots()
        .iter()
        .map(|s| s["id"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(all.len(), 10);

    // The family's login: append-only, so forgetting a backup is refused and it stays.
    // (restic itself ends with exit code 0 even so: it says the 403 and goes on.)
    let refused = restic
        .run(
            &super::restic::args(&["forget", &all[0]]),
            Duration::from_secs(120),
        )
        .unwrap();
    assert!(
        refused.stderr.contains("403"),
        "the nest did not refuse: {}",
        refused.stderr
    );
    assert_eq!(
        nest.snapshots().len(),
        10,
        "the family could delete a backup"
    );

    // The host keeps 3 days: the dry run lists the 7 oldest.
    let mut slots = read(&nest.host.host_file("slots.json"));
    slots["slots"][0]["retention"] = json!({"daily": 3, "weekly": 0, "monthly": 0});
    write(&nest.host.host_file("slots.json"), &slots).unwrap();
    let slot = host::slots(&nest.host)[0].clone();
    let preview = host::preview(&nest.host, &slot).unwrap();
    let listed: Vec<String> = preview["remove"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["id"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(listed.len(), 7);
    // A backup arrives after the dry run, dated so old that the rule would remove it too.
    let time = (chrono::Local::now() - chrono::Duration::days(30))
        .format("%Y-%m-%d 12:00:00")
        .to_string();
    let late = restic
        .run(
            &super::restic::args(&[
                "backup",
                "--json",
                "--host",
                &user,
                "--time",
                &time,
                &docs.display().to_string(),
            ]),
            Duration::from_secs(120),
        )
        .unwrap();
    let late_id = late
        .stdout
        .lines()
        .find_map(|l| match super::restic::event(l) {
            super::restic::Event::Summary { snapshot_id, .. } => Some(snapshot_id),
            _ => None,
        });
    let late_id = late_id.expect("the late backup");
    // The backup's lock is gone once it finished; the maintenance runs now.
    let done = host::maintain(&nest.host, &slot).unwrap();
    assert_eq!(done["result"], "done", "{done}");
    assert_eq!(done["removed"].as_array().unwrap().len(), 7);
    let left: Vec<String> = nest
        .snapshots()
        .iter()
        .map(|s| s["id"].as_str().unwrap().to_string())
        .collect();
    for id in &all {
        assert_eq!(
            left.contains(id),
            !listed.contains(id),
            "{id}: removed only if the dry run listed it"
        );
    }
    assert!(
        left.contains(&late_id),
        "the backup that came after the dry run was kept"
    );
    assert_eq!(left.len(), 4);
}

/// Acceptance test 4: a full slot is said as full, and the backups already in it can
/// still be restored.
#[test]
#[ignore]
fn a_full_slot_says_so_and_keeps_its_backups() {
    let nest = Nest::new("full", 1);
    let small = nest.files().join("Small");
    fs::create_dir_all(&small).unwrap();
    random_file(&small.join("letter.pdf"), 2_000_000);
    nest.choose(&[&small], 0.0);
    client::backup_now(&nest.family).unwrap();
    let first = nest.status()["last_success"]["snapshot"]
        .as_str()
        .unwrap()
        .to_string();

    // Fill the slot, as a family's many earlier backups would, leaving about 30 MB.
    let mount = host::mount_of(&nest.host, &nest.slot);
    let (_, free) = crate::common::room(&mount).unwrap();
    let filler = mount.join("filler");
    let status = Command::new("fallocate")
        .args([
            "-l",
            &(free - 30_000_000).to_string(),
            &filler.display().to_string(),
        ])
        .status()
        .unwrap();
    assert!(status.success());
    let (_, before) = crate::common::room(&mount).unwrap();
    assert_eq!(
        host::usage(&nest.host, &nest.slot)["nearly_full"],
        true,
        "the host is warned at 95%"
    );

    let big = nest.files().join("Big");
    fs::create_dir_all(&big).unwrap();
    random_file(&big.join("video.mp4"), 150_000_000);
    nest.choose(&[&small, &big], 0.0);
    client::backup_now(&nest.family).unwrap();
    let status = nest.status();
    assert_eq!(status["state"], "failed", "{status}");
    assert_eq!(status["error_kind"], "storage_full", "{status}");
    assert!(status["message"]
        .as_str()
        .unwrap()
        .contains("earlier backups are not affected"));
    assert_eq!(
        status["last_success"]["snapshot"],
        first.as_str(),
        "the failed backup is never a success"
    );

    // The nest's clean-up frees all that the upload left behind: the room is what it was
    // before it. (Not only "more than after it": an upload of which no pack fitted whole
    // leaves nothing.) The next backup then sends what the apps need before the rest, which
    // still does not fit.
    let (_, left) = crate::common::room(&mount).unwrap();
    host::maintain(&nest.host, &host::slots(&nest.host)[0]).unwrap();
    let (_, freed) = crate::common::room(&mount).unwrap();
    eprintln!(
        "free before the upload: {before}, after it failed: {left}, after the clean-up: {freed}"
    );
    assert!(
        freed + RESTIC_NOTES >= before,
        "{freed} is free after the clean-up, not the {before} from before the upload"
    );
    let lists = nest.base.join("family-ssd/backups/password-lists");
    fs::create_dir_all(&lists).unwrap();
    random_file(&lists.join("list"), 12_000_000);
    client::backup_now(&nest.family).unwrap();
    let status = nest.status();
    assert_eq!(status["error_kind"], "storage_full", "{status}");
    let apps = nest.snapshots()[0].clone();
    assert_eq!(apps["paths"], json!([lists]));
    assert_eq!(status["always_saved"]["snapshot"], apps["id"], "{status}");

    // The backup made before is still whole.
    let into = nest.base.join("restored");
    assert_eq!(nest.restore(&first, &into)["state"], "completed");
    assert_eq!(
        hashes(&into.join(small.strip_prefix("/").unwrap())),
        hashes(&small)
    );

    // The host makes the slot bigger while it stays mounted: the same backup now fits.
    assert!(
        host::grow(&nest.host, &nest.slot, 1).is_err(),
        "never smaller or the same"
    );
    host::grow(&nest.host, &nest.slot, 2).unwrap();
    let (total, _) = crate::common::room(&mount).unwrap();
    assert!(total > 1_500_000_000, "the filesystem grew: {total}");
    assert_eq!(host::slots(&nest.host)[0]["quota_gb"], 2);
    client::backup_now(&nest.family).unwrap();
    assert_eq!(nest.status()["state"], "completed", "{}", nest.status());

    // Removing the slot: its login stops working, and nothing of it is left.
    let invite = client::paired(&nest.family).unwrap();
    host::remove(&nest.host, &nest.slot).unwrap();
    assert!(!crate::common::mounted(&mount));
    assert!(!host::image_of(&nest.host, &nest.slot).exists());
    assert!(host::slots(&nest.host).is_empty());
    let started = Instant::now();
    while client_can_open(&nest.family, &invite) {
        assert!(
            started.elapsed() < Duration::from_secs(45),
            "the removed login still works"
        );
        std::thread::sleep(Duration::from_secs(1));
    }
}

/// Acceptance test 2: an upload cut off is tried again by itself, does not send again
/// what restic had saved to its index, and is never shown as a success. About 15
/// minutes: run with NEST_LONG=1.
#[test]
#[ignore]
fn an_interrupted_upload_is_resumed() {
    if std::env::var("NEST_LONG").as_deref() != Ok("1") {
        eprintln!("skipped: set NEST_LONG=1 (about 15 minutes)");
        return;
    }
    let nest = Nest::new("resume", 2);
    let videos = nest.files().join("Videos");
    fs::create_dir_all(&videos).unwrap();
    for n in 0..80 {
        random_file(&videos.join(format!("clip-{n:02}.mp4")), 10_000_000);
    }
    // 6 Mbps: 800 MB take about 18 minutes. restic saves its index once the index it
    // keeps is 10 minutes old, at the next pack it stores: the cut comes right after.
    nest.choose(&[&videos], 6.0);
    let family = nest.family.clone();
    let job = std::thread::spawn(move || client::backup_now(&family));
    let index = host::mount_of(&nest.host, &nest.slot).join("index");
    let started = Instant::now();
    while fs::read_dir(&index).map(|d| d.count()).unwrap_or(0) == 0 {
        assert!(
            started.elapsed() < Duration::from_secs(15 * 60),
            "restic saved no index in 15 minutes"
        );
        std::thread::sleep(Duration::from_secs(5));
    }
    eprintln!(
        "restic saved its index after {} s",
        started.elapsed().as_secs()
    );
    assert_eq!(nest.status()["state"], "uploading");
    // The connection breaks: restic is stopped mid-upload.
    Command::new("pkill")
        .args(["-INT", "-f", "restic backup --json"])
        .status()
        .unwrap();
    let waited = Instant::now();
    while nest.status()["state"] != "waiting_retry" {
        assert!(
            waited.elapsed() < Duration::from_secs(60),
            "{}",
            nest.status()
        );
        std::thread::sleep(Duration::from_secs(1));
    }
    let cut = nest.status();
    assert!(
        cut["last_success"].is_null(),
        "the cut-off upload is never a success: {cut}"
    );
    assert_eq!(cut["attempt"], 1);
    // The retry, without waiting its two minutes and without the speed limit.
    let mut settings = read(&nest.family.client_file("settings.json"));
    settings["limit_mbps"] = json!(0);
    write(&nest.family.client_file("settings.json"), &settings).unwrap();
    fs::File::create(nest.family.client_file("run-now"))
        .unwrap()
        .flush()
        .unwrap();
    job.join().unwrap().unwrap();
    let done = nest.status();
    assert_eq!(done["state"], "completed", "{done}");
    let sent = done["last_success"]["data_sent"].as_u64().unwrap();
    eprintln!("data sent by the retry: {sent} of 800000000 bytes");
    assert!(
        sent < 400_000_000,
        "the retry sent again what the nest had: {sent} bytes"
    );
}

/// The Recovery Kit saved on a USB key formatted as most are (FAT32, then exFAT), mounted
/// as a desktop or `mount` does by default: read back and opened with its passphrase.
/// Skipped where mkfs.vfat or mkfs.exfat is missing.
#[test]
#[ignore]
fn the_kit_is_saved_on_fat_and_exfat_usb_keys() {
    let base = PathBuf::from(env("NEST_BASE")).join("kit-usb");
    fs::create_dir_all(&base).unwrap();
    let invite = Invite {
        address: "100.64.0.1".into(),
        host_name: "gran.example.ts.net".into(),
        port: 8765,
        user: "nest-abcd1234".into(),
        password: "p".repeat(32),
        key: "k".repeat(40),
        quota_gb: 20,
        from: "Gran".into(),
    };
    for kind in ["vfat", "exfat"] {
        let tool = format!("mkfs.{kind}");
        if Command::new(&tool).arg("--help").output().is_err() {
            eprintln!("skipped {kind}: {tool} is not installed");
            continue;
        }
        let image = base.join(format!("{kind}.img"));
        let mount = base.join(kind);
        fs::create_dir_all(&mount).unwrap();
        let made = Command::new("truncate")
            .args(["-s", "64M", &image.display().to_string()])
            .status()
            .unwrap();
        assert!(made.success());
        assert!(Command::new(&tool)
            .arg(&image)
            .stdout(Stdio::null())
            .status()
            .unwrap()
            .success());
        let mounted = Command::new("mount")
            .args([
                "-o",
                "loop",
                &image.display().to_string(),
                &mount.display().to_string(),
            ])
            .status()
            .unwrap();
        if !mounted.success() {
            eprintln!("skipped {kind}: this kernel can't mount it");
            continue;
        }
        let saved = super::kit::save(&invite, "", "a long passphrase", &mount);
        // Saved again with another passphrase: the first kit is kept aside, on this
        // filesystem too.
        let again = super::kit::save(&invite, "", "another long passphrase", &mount);
        let _ = Command::new("umount").arg(&mount).status();
        let saved = saved.unwrap_or_else(|e| panic!("{kind}: {e}"));
        assert!(saved.path.ends_with(super::kit::file_name("")), "{kind}");
        let again = again.unwrap_or_else(|e| panic!("{kind}: {e}"));
        assert!(again.kept.is_some(), "{kind}");
    }
}
