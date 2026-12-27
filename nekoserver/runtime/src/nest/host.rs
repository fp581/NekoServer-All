//! The host's side: slots for family members, and the tidying of their old backups.
//!
//! A slot is made in one go (`create`): a disk image of the chosen size on the media
//! drive, with its room set aside at once (so the drive filling up later can never take
//! it away), an ext4 filesystem in it, mounted at `/srv/nekoserver-nest/<slot>`; a restic
//! repository there, opened by two keys: the host's maintenance key (kept here, in
//! `private/host/<slot>.key`) and the family member's (only in the invite); and a login
//! at the backup service, which keeps only its hash. Through that login the family member
//! can only add: rest-server runs append-only.
//!
//! Old backups are removed here only, by `maintain`, which opens the repository on the
//! disk with the maintenance key, never through the backup service:
//!
//! 1. It does nothing while a backup is at work in the slot (a restic lock younger than
//!    ten minutes: restic renews its lock every five), and tries again at the next tick.
//! 2. It removes exactly the backups its dry run listed (`preview-<slot>.json`, which the
//!    page shows), by their IDs: a backup that arrived after the dry run is never removed.
//! 3. It frees the room they took (`restic prune`), after looking at the free room: with
//!    little left it only deletes what nothing uses any more, which needs almost none,
//!    and with almost none it leaves the slot as it is and says so.
use super::invite::{self, Invite};
use super::restic::{self, Restic};
use super::{read, write, Place};
use crate::common::{self, Error, Result};
use crate::words::{counted, filled, sentences, Forms, Given, Technical};
use serde_json::{json, Value};
use std::fs::{self, OpenOptions};
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

/// The default retention: the last 7 days, 4 weeks and 6 months each keep one backup.
pub const DEFAULT_RETENTION: (u64, u64, u64) = (7, 4, 6);
/// The default time of the daily maintenance: the afternoon, when family backups (at
/// night by default) are long finished.
pub const DEFAULT_MAINTENANCE: &str = "13:00";
/// A restic lock younger than this means a backup is at work.
const FRESH_LOCK: Duration = Duration::from_secs(10 * 60);
/// A dry run younger than this is used as it is by the maintenance.
const PREVIEW_KEPT: u64 = 6 * 3600;
/// The smallest and largest slot, in GB.
const SMALLEST_GB: u64 = 1;
const LARGEST_GB: u64 = 100_000;

/// The host's list of slots (host/slots.json).
pub fn slots(place: &Place) -> Vec<Value> {
    read(&place.host_file("slots.json"))["slots"]
        .as_array()
        .cloned()
        .unwrap_or_default()
}

/// A change to slots.json, read and written under its lock. The control service (keep
/// numbers, tidy-up time) and the slot job (make, grow, remove) each read the whole file
/// and write it back; without the lock, saving the keep numbers while a slot is being
/// made could lose the new slot, or bring back one being removed.
pub fn change_slots<T>(place: &Place, change: impl FnOnce(&mut Value) -> Result<T>) -> Result<T> {
    let _held = common::lock_wait(&place.host_file("slots.lock"), Duration::from_secs(60))?;
    let mut all = read(&place.host_file("slots.json"));
    let done = change(&mut all)?;
    write(&place.host_file("slots.json"), &all)?;
    Ok(done)
}

/// The host's own settings: the household's name and the maintenance time.
pub fn host_settings(place: &Place) -> Value {
    let all = read(&place.host_file("slots.json"));
    json!({
        "household": all["household"].as_str().unwrap_or(""),
        "maintenance_time": all["maintenance_time"].as_str().unwrap_or(DEFAULT_MAINTENANCE),
    })
}

/// A slot's retention: (daily, weekly, monthly).
pub fn retention(slot: &Value) -> (u64, u64, u64) {
    let r = &slot["retention"];
    let n = |k: &str, d: u64| r[k].as_u64().unwrap_or(d).min(1000);
    (
        n("daily", DEFAULT_RETENTION.0),
        n("weekly", DEFAULT_RETENTION.1),
        n("monthly", DEFAULT_RETENTION.2),
    )
}

pub fn mount_of(place: &Place, slot: &str) -> PathBuf {
    place.mounts.join(slot)
}
pub fn image_of(place: &Place, slot: &str) -> PathBuf {
    place.images.join(format!("{slot}.img"))
}
fn key_of(place: &Place, slot: &str) -> PathBuf {
    place.private().join("host").join(format!("{slot}.key"))
}
pub fn invite_file(place: &Place, slot: &str) -> PathBuf {
    place.private().join(format!("invite-{slot}.txt"))
}

/// restic, opening a slot's repository on this disk with the maintenance key.
pub fn maintenance_restic(place: &Place, slot: &str) -> Result<Restic> {
    let key = String::from_utf8(common::bytes(&key_of(place, slot), 4096)?)
        .map_err(|_| Error::new("The key your server uses to maintain this space is damaged"))?;
    Ok(Restic {
        program: place.restic.clone(),
        repository: mount_of(place, slot).display().to_string(),
        password: key.trim().to_string(),
        cache: place.cache(),
    })
}

/// Run a command, with `input` on its standard input; Err with its last words.
fn tool(words: &[String], input: &str, limit: u64) -> Result<()> {
    use std::io::Write;
    let (program, rest) = words
        .split_first()
        .ok_or_else(|| Error::new("NekoServer has no command to run for this step"))?;
    let mut child = Command::new(program)
        .args(rest)
        .env("LC_ALL", "C")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| {
            Error::new(&filled(
                "{program} couldn't be started: {error}",
                &[("program", &Technical(program)), ("error", &e)],
            ))
        })?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(input.as_bytes())?;
    }
    let started = std::time::Instant::now();
    loop {
        if let Some(status) = child.try_wait()? {
            let out = child.wait_with_output()?;
            if status.success() {
                return Ok(());
            }
            let said = String::from_utf8_lossy(&out.stderr).into_owned();
            return Err(Error::new(&filled(
                "{program} failed: {error}",
                &[
                    ("program", &Technical(program)),
                    ("error", &common::sanitize(&said)),
                ],
            )));
        }
        if started.elapsed().as_secs() > limit {
            let _ = child.kill();
            return Err(Error::new(&format!("{program} did not finish in time")));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

fn words(v: &Value) -> Vec<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

/// Set the room of a new image aside on the drive at once. On Btrfs the image is first
/// made no-copy-on-write (chattr +C, which works only on an empty file): Btrfs otherwise
/// writes every change into new space, so the slot's own writes would fail, and its
/// filesystem turn read-only, once other files fill the drive.
fn reserve(path: &Path, bytes: u64) -> Result<()> {
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
        .open(path)?;
    if common::findmnt("FSTYPE", "--target", path, 30)?.as_deref() == Some("btrfs") {
        tool(
            &restic::args(&["chattr", "+C", &path.display().to_string()]),
            "",
            60,
        )?;
    }
    let length = libc::off_t::try_from(bytes).map_err(|_| Error::new("This space is too large"))?;
    // SAFETY: an open file of ours, and a length that fits off_t.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    match unsafe { libc::posix_fallocate(file.as_raw_fd(), 0, length) } {
        0 => Ok(()),
        code => Err(std::io::Error::from_raw_os_error(code).into()),
    }
}

/// Whether a slot's image is copy-on-write on Btrfs: one made before reserve() set it
/// aside no-copy-on-write, which chattr cannot change once the image holds backups.
pub fn copy_on_write(image: &Path) -> bool {
    const FS_NOCOW_FL: libc::c_long = 0x0080_0000;
    let Ok(file) = fs::File::open(image) else {
        return false;
    };
    let fd = file.as_raw_fd();
    // SAFETY: statfs is plain data (integers only), for which all zeros is a valid value.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let mut filesystem: libc::statfs = unsafe { std::mem::zeroed() };
    let mut flags: libc::c_long = 0;
    // SAFETY: an open file of ours, and buffers of the types the calls fill.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe {
        libc::fstatfs(fd, &mut filesystem) == 0
            && filesystem.f_type as u32 == libc::BTRFS_SUPER_MAGIC as u32
            && libc::ioctl(fd, libc::FS_IOC_GETFLAGS, &mut flags) == 0
            && flags & FS_NOCOW_FL == 0
    }
}

/// A slot's use, for the page: used, size, share, and whether it is nearly full (95%).
pub fn usage(place: &Place, slot: &str) -> Value {
    let mount = mount_of(place, slot);
    if !common::mounted(&mount) {
        return json!({"mounted": false});
    }
    match common::room(&mount) {
        Ok((total, free)) => {
            let used = total.saturating_sub(free);
            let share = if total == 0 {
                0.0
            } else {
                used as f64 / total as f64
            };
            json!({"mounted": true, "total": total, "used": used, "free": free,
                "percent": (share * 1000.0).round() / 10.0, "nearly_full": share >= super::client::NEARLY_FULL})
        }
        Err(_) => json!({"mounted": false}),
    }
}

/// What the page asks for a new slot, checked.
pub struct SlotRequest {
    pub name: String,
    pub quota_gb: u64,
    pub login: String,
    pub household: String,
}

impl SlotRequest {
    pub fn from_value(v: &Value) -> Result<SlotRequest> {
        let text = |k: &str, longest: usize| -> String {
            v[k].as_str()
                .unwrap_or("")
                .chars()
                .filter(|c| !c.is_control())
                .take(longest)
                .collect::<String>()
                .trim()
                .to_string()
        };
        let request = SlotRequest {
            name: text("name", 40),
            quota_gb: v["quota_gb"].as_u64().unwrap_or(0),
            login: text("login", 120),
            household: text("household", 60),
        };
        if request.name.is_empty() {
            return Err(Error::new(
                "Give the space a name, such as the name of the family member it is for",
            ));
        }
        if !(SMALLEST_GB..=LARGEST_GB).contains(&request.quota_gb) {
            return Err(Error::new("Choose a size between 1 and 100000 GB"));
        }
        if !request.login.is_empty()
            && (!request.login.contains('@')
                || request.login.contains(char::is_whitespace)
                || request.login.contains('"'))
        {
            return Err(Error::new("Enter the family member's Tailscale login: the email address they sign in to Tailscale with"));
        }
        Ok(request)
    }
}

/// nekoserver-nest@slot.service: the change the page asked for (slot-request.json): a new
/// slot, or with "change" a slot made bigger ("grow") or removed ("remove"). Its outcome
/// is written to slot-result.json; a new slot's invite, once, to private/invite-<slot>.txt.
pub fn slot_requested(place: &Place) -> Result<()> {
    let request = read(&place.host_file("slot-request.json"));
    let _ = fs::remove_file(place.host_file("slot-request.json"));
    write(
        &place.host_file("slot-result.json"),
        &json!({"state": "running", "at": super::now()}),
    )?;
    let wanted = request["slot"].as_str().unwrap_or("");
    let done = match request["change"].as_str() {
        None => SlotRequest::from_value(&request)
            .and_then(|r| create(place, &r, &super::machine::NEST.status())),
        Some("grow") => grow(place, wanted, request["quota_gb"].as_u64().unwrap_or(0)),
        Some("remove") => remove(place, wanted),
        Some(_) => Err(Error::new(
            "This request is not supported. Reload the page and try again",
        )),
    };
    let result = match &done {
        Ok(slot) => {
            json!({"state": "done", "slot": slot, "change": request["change"], "at": super::now()})
        }
        Err(e) => {
            println!("{}", filled("Family Nest: {error}", &[("error", &e)]));
            json!({"state": "failed", "message": e.to_string(), "at": super::now()})
        }
    };
    // A refusal is the job's answer, said in its log and recorded for the page, never a
    // failed unit.
    write(&place.host_file("slot-result.json"), &result)
}

/// The slot `id` from the host's list.
fn find_slot(place: &Place, id: &str) -> Result<Value> {
    slots(place)
        .into_iter()
        .find(|s| s["id"] == id && !id.is_empty())
        .ok_or_else(|| Error::new("This space is not on your server any more"))
}

/// Make the slot `id` bigger, to `quota_gb`, while it stays in use: its image grows on
/// the drive (the new room set aside at once, as for a new slot), then its filesystem.
/// A slot is never made smaller: its backups may need the room.
pub fn grow(place: &Place, id: &str, quota_gb: u64) -> Result<String> {
    let slot = find_slot(place, id)?;
    let now_gb = slot["quota_gb"].as_u64().unwrap_or(0);
    if quota_gb <= now_gb || quota_gb > LARGEST_GB {
        return Err(Error::new(&filled(
            "Choose a size above this space's {now} GB, up to {most} GB. A space can only grow, not shrink",
            &[("now", &now_gb), ("most", &LARGEST_GB)],
        )));
    }
    let mount = mount_of(place, id);
    if !common::mounted(&mount) {
        return Err(Error::new(
            "This space's drive is not connected. Connect the drive, or restart your server",
        ));
    }
    let image = image_of(place, id);
    let extra = room_still_needed(&image, quota_gb)?;
    let (_, free) = common::room(&place.images)?;
    if free < extra + 2_000_000_000 {
        return Err(Error::new(&filled(
            "The drive has {free} free. The bigger space needs {needed} more, and 2 GB to spare",
            &[
                ("free", &super::size_words(free)),
                ("needed", &super::size_words(extra)),
            ],
        )));
    }
    common::stage("setting the new room aside for the space");
    let file = OpenOptions::new()
        .write(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
        .open(&image)?;
    let length = libc::off_t::try_from(quota_gb * 1_000_000_000)
        .map_err(|_| Error::new("This space is too large"))?;
    // SAFETY: an open file of ours, and a length that fits off_t.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    match unsafe { libc::posix_fallocate(file.as_raw_fd(), 0, length) } {
        0 => {}
        code => return Err(std::io::Error::from_raw_os_error(code).into()),
    }
    drop(file);
    common::stage("making the space bigger");
    let (code, said) = common::probe(
        &[
            "losetup",
            "-n",
            "-O",
            "NAME",
            "-j",
            &image.display().to_string(),
        ],
        30,
    );
    let device = said.lines().next().unwrap_or("").trim().to_string();
    if code != 0 || !device.starts_with("/dev/loop") {
        return Err(Error::new(
            "NekoServer couldn't find the open storage file of this space. Restart your server, then try again",
        ));
    }
    tool(&restic::args(&["losetup", "-c", &device]), "", 120)?;
    tool(&restic::args(&["resize2fs", &device]), "", 3600)?;
    change_slots(place, |all| {
        if let Some(entry) = all["slots"]
            .as_array_mut()
            .and_then(|list| list.iter_mut().find(|s| s["id"] == id))
        {
            entry["quota_gb"] = json!(quota_gb);
        }
        Ok(())
    })?;
    Ok(id.to_string())
}

/// The bytes a slot's image still takes from the drive to hold `quota_gb`: a grow cut off
/// after it made the image bigger (before slots.json says so) has set that room aside.
fn room_still_needed(image: &Path, quota_gb: u64) -> Result<u64> {
    Ok((quota_gb * 1_000_000_000).saturating_sub(fs::symlink_metadata(image)?.len()))
}

/// Remove the slot `id` and every backup in it: its login first (so nothing can reach
/// it any more; the backup service reads its logins again when they change), then its
/// mount, disk image, maintenance key, invite and dry run. Refused while a backup is at
/// work in it, with its login already gone, so a try a few minutes later finds it quiet.
pub fn remove(place: &Place, id: &str) -> Result<String> {
    find_slot(place, id)?;
    let Ok(_tidying) = common::lock(&place.host_file("maintenance.lock")) else {
        return Err(Error::new(
            "The daily clean-up of old backups or the weekly check is running. Try again when it is done",
        ));
    };
    let mount = mount_of(place, id);
    // The slot's image lives on the media drive: removing the slot while that drive is
    // away would drop it from the list and leave its image (perhaps hundreds of GB) on the
    // drive for good.
    if images_drive_away(place) && !image_of(place, id).exists() {
        return Err(Error::new(
            "The media drive that holds this space is not connected. Connect it, then delete the space",
        ));
    }
    remove_login(&place.settings["host"], id)?;
    if backup_at_work(&mount) {
        return Err(Error::new(
            "A backup is running in this space. Its login is already deleted, so the backup stops soon. Try again in a few minutes",
        ));
    }
    common::stage("deleting the space");
    if common::mounted(&mount) {
        tool(
            &restic::args(&["umount", &mount.display().to_string()]),
            "",
            120,
        )?;
    }
    let _ = fs::remove_dir(&mount);
    let image = image_of(place, id);
    if image.exists() {
        fs::remove_file(&image)?;
    }
    let _ = fs::remove_file(key_of(place, id));
    let _ = fs::remove_file(invite_file(place, id));
    let _ = fs::remove_file(place.host_file(&format!("preview-{id}.json")));
    change_slots(place, |all| {
        if let Some(list) = all["slots"].as_array_mut() {
            list.retain(|s| s["id"] != id);
        }
        Ok(())
    })?;
    let mut state = read(&place.host_file("maintenance.json"));
    if let Some(found) = state["slots"].as_object_mut() {
        found.remove(id);
        write(&place.host_file("maintenance.json"), &state)?;
    }
    super::check::forget(place, id)?;
    Ok(id.to_string())
}

/// The login `id` with `password` added to the backup service's logins file, by the login
/// tool setup named (`host`: the settings' "host"), which keeps only its hash.
pub fn add_login(host: &Value, id: &str, password: &str) -> Result<()> {
    let mut htpasswd = words(&host["htpasswd"]);
    if htpasswd.is_empty() {
        return Err(Error::new(
            "Family Nest's login tool is not set up. Run setup again: sudo bash install.sh",
        ));
    }
    htpasswd.push(id.to_string());
    let _held = logins_lock(host)?;
    tool(&htpasswd, &format!("{password}\n"), 120)
}

/// Held around every change to the logins file. The slot job (a slot made or removed) and
/// the update night's check of the backup service (maintenance/parts.rs, its own login
/// added and removed) each read the whole file and write it back, so two at once could
/// lose a family's new login or bring back one just removed.
fn logins_lock(host: &Value) -> Result<Option<fs::File>> {
    match host["auth_file"].as_str() {
        Some(auth) => {
            common::lock_wait(Path::new(&format!("{auth}.lock")), Duration::from_secs(300))
                .map(Some)
        }
        None => Ok(None),
    }
}

/// The login `id` taken out of the backup service's logins file (`host`: the settings'
/// "host").
pub fn remove_login(host: &Value, id: &str) -> Result<()> {
    if let Some(auth) = host["auth_file"].as_str() {
        let _held = logins_lock(host)?;
        let auth = Path::new(auth);
        let text = String::from_utf8(common::bytes(auth, 1 << 20)?).unwrap_or_default();
        let kept = without_login(&text, id);
        if kept != text {
            common::atomic(auth, kept.as_bytes(), 0o600)?;
        }
    }
    Ok(())
}

/// The logins file (htpasswd: one `login:hash` a line) without the login `id`.
fn without_login(text: &str, id: &str) -> String {
    let prefix = format!("{id}:");
    text.lines()
        .filter(|line| !line.starts_with(&prefix))
        .map(|line| format!("{line}\n"))
        .collect()
}

/// Whether the drive that holds the slot images is not mounted: its mount point is then
/// a folder of the system disk, which the drive hides again once it is back.
pub fn images_drive_away(place: &Place) -> bool {
    !common::mounted(place.images.parent().unwrap_or(&place.images))
}

/// Make a slot; its ID on success. `machine` is the nest machine's state (machine::status).
pub fn create(place: &Place, request: &SlotRequest, machine: &Value) -> Result<String> {
    if !place.host_enabled() {
        return Err(Error::new(
            "Your server doesn't store family backups. To switch this on, run setup again: sudo bash install.sh",
        ));
    }
    // Every invite names the nest's own Tailscale machine, which runs only the backup
    // service: sharing it gives the family member that and nothing else of this server.
    let address = machine["address"].as_str().unwrap_or("");
    if machine["state"] != "on" || !invite::tailscale_ipv4(address) {
        return Err(Error::new("The nest is not signed in to Tailscale and running yet, so no space was made. Sign it in under The nest on Tailscale on this page, or wait a minute if it is restarting. Then make the space again"));
    }
    if images_drive_away(place) {
        return Err(Error::new(
            "The media drive is not connected. Connect it or restart your server, then make the space",
        ));
    }
    restic::new_enough(&place.restic)?;
    common::directory(&place.images, 0o700)?;
    let bytes = request.quota_gb * 1_000_000_000;
    let (_, free) = common::room(&place.images)?;
    if free < bytes + 2_000_000_000 {
        return Err(Error::new(&filled(
            "The drive has {free} free. That is not enough for a space of {size} GB and 2 GB to spare. Choose a smaller size",
            &[
                ("free", &super::size_words(free)),
                ("size", &request.quota_gb),
            ],
        )));
    }
    let slot = format!("nest-{}", invite::secret(8)?.to_lowercase());
    // Kept while the slot is being made: a restart part-way leaves it, and the next start
    // takes away what was made (forget_unfinished).
    let making = place.host_file(&format!("{slot}.making"));
    common::atomic(&making, b"", 0o600)?;
    let made = make(place, &slot, request, bytes, machine);
    if made.is_err() {
        undo(place, &slot);
    }
    let _ = fs::remove_file(&making);
    made.map(|()| slot)
}

fn make(
    place: &Place,
    slot: &str,
    request: &SlotRequest,
    bytes: u64,
    machine: &Value,
) -> Result<()> {
    let image = image_of(place, slot);
    common::stage("setting room aside for the space");
    reserve(&image, bytes)?;
    tool(
        &restic::args(&[
            "mkfs.ext4",
            "-q",
            "-F",
            // Without it mkfs punches holes through the whole image ("discard"), and the
            // room reserve() set aside is free again (a 1 GB image can hold only 33 MB
            // after mkfs), so films could fill the drive under a family's slot.
            "-E",
            "nodiscard",
            "-m",
            "0",
            "-L",
            slot,
            &image.display().to_string(),
        ]),
        "",
        3600,
    )?;
    mount_one(place, slot)?;
    common::stage("making the place where the space keeps its backups");
    let maintenance = invite::secret(40)?;
    let family_key = invite::secret(40)?;
    let password = invite::secret(32)?;
    common::directory(&place.private().join("host"), 0o700)?;
    common::atomic(&key_of(place, slot), maintenance.as_bytes(), 0o600)?;
    let restic = maintenance_restic(place, slot)?;
    let init = restic.run(&restic::args(&["init"]), Duration::from_secs(300))?;
    if init.code != 0 {
        return Err(Error::new(&filled(
            "NekoServer couldn't prepare this space for backups. The error: {error}",
            &[("error", &restic::reason(&init.stderr, &[&maintenance]))],
        )));
    }
    let key_file = place.private().join(format!(".new-key-{slot}"));
    common::atomic(&key_file, family_key.as_bytes(), 0o600)?;
    let mut add = restic::args(&["key", "add", "--new-password-file"]);
    add.push(key_file.display().to_string());
    let added = restic.run(&add, Duration::from_secs(300));
    let _ = fs::remove_file(&key_file);
    let added = added?;
    if added.code != 0 {
        return Err(Error::new(&filled(
            "NekoServer couldn't add the family member's key. The error: {error}",
            &[(
                "error",
                &restic::reason(&added.stderr, &[&maintenance, &family_key]),
            )],
        )));
    }
    common::stage("adding the space's login");
    let host = &place.settings["host"];
    if let Some(auth) = host["auth_file"].as_str() {
        let auth = Path::new(auth);
        if !auth.exists() {
            common::atomic(auth, b"", 0o600)?;
        }
    }
    add_login(host, slot, &password)?;
    start_service(place)?;
    let text = |v: &Value| v.as_str().unwrap_or("").to_string();
    let invite = Invite {
        address: text(&machine["address"]),
        host_name: text(&machine["host_name"]),
        port: u16::try_from(host["port"].as_u64().unwrap_or(super::port() as u64))
            .unwrap_or(super::port()),
        user: slot.to_string(),
        password,
        key: family_key,
        quota_gb: request.quota_gb,
        from: request.household.clone(),
    };
    common::atomic(
        &invite_file(place, slot),
        invite.to_text().as_bytes(),
        0o600,
    )?;
    change_slots(place, |all| {
        let entry = json!({
            "id": slot, "name": request.name, "quota_gb": request.quota_gb, "login": request.login,
            "created": super::now(),
            // Invited at the nest's own Tailscale machine: sharing that machine is enough.
            "own_machine": true,
            "retention": {"daily": DEFAULT_RETENTION.0, "weekly": DEFAULT_RETENTION.1, "monthly": DEFAULT_RETENTION.2},
        });
        match all["slots"].as_array_mut() {
            Some(list) => list.push(entry),
            None => all["slots"] = json!([entry]),
        }
        if !request.household.is_empty() {
            all["household"] = json!(request.household);
        }
        Ok(())
    })
}

/// What a slot that could not be made left behind is taken away again.
fn undo(place: &Place, slot: &str) {
    // Its login too: it is added before steps that can fail, so it must be removed here.
    let _ = remove_login(&place.settings["host"], slot);
    let mount = mount_of(place, slot);
    if common::mounted(&mount) {
        let _ = tool(
            &restic::args(&["umount", &mount.display().to_string()]),
            "",
            120,
        );
    }
    let _ = fs::remove_dir(&mount);
    let _ = fs::remove_file(image_of(place, slot));
    let _ = fs::remove_file(key_of(place, slot));
    let _ = fs::remove_file(invite_file(place, slot));
}

/// Take away what a slot cut off while it was being made (a restart or a power cut) left
/// behind: its image, perhaps hundreds of GB, and its login. Only a slot marked as being
/// made and not listed in slots.json: an image is never removed just because the list
/// does not name it (a lost or older slots.json). nekoserver-nest@mount.service runs this
/// at every start, when no slot is being made.
pub fn forget_unfinished(place: &Place) {
    let listed = slots(place);
    for entry in fs::read_dir(place.host()).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        let Some(slot) = name.strip_suffix(".making") else {
            continue;
        };
        if !listed.iter().any(|s| s["id"] == slot) {
            println!("{}", filled(
                "Family Nest: deleting {slot}, a space that was only half made when NekoServer stopped.",
                &[("slot", &Technical(slot))],
            ));
            undo(place, slot);
        }
        let _ = fs::remove_file(entry.path());
    }
}

/// Mount one slot's image, if it is not mounted yet.
fn mount_one(place: &Place, slot: &str) -> Result<()> {
    let mount = mount_of(place, slot);
    // The kernel's own table, read at once: findmnt can wait on a busy media drive, and
    // its timeout would count as "not mounted", so the image would be mounted a second
    // time on top (and a removal would then unmount only the top one).
    if common::mount_table_entry(&mount).is_some() || common::mounted(&mount) {
        return Ok(());
    }
    // Read-only while nothing is mounted on it: the backup service, which runs without
    // the power to override permissions, can then write nothing onto the system disk
    // while a slot's image is not mounted (its media drive late or away). Only root, the
    // folder's owner, may look in: the nest's jobs and the backup service's container,
    // which runs as root; no one else needs the folder.
    fs::create_dir_all(&mount)?;
    fs::set_permissions(&mount, fs::Permissions::from_mode(0o500))?;
    tool(
        &restic::args(&[
            "mount",
            "-o",
            "loop,nosuid,nodev,noexec",
            &image_of(place, slot).display().to_string(),
            &mount.display().to_string(),
        ]),
        "",
        120,
    )
}

/// Start the backup service when it is not running (compose/family-nest.yaml).
fn start_service(place: &Place) -> Result<()> {
    let up = words(&place.settings["host"]["start"]);
    if up.is_empty() {
        return Ok(());
    }
    tool(&up, "", 600)
}

/// Each slot mounted (a slot mounted already is left as it is); with `start`, then the
/// backup service started too. nekoserver-nest@mount.service runs this at every start,
/// before Docker, so without `start`: Docker starts the service itself, and the tick
/// (every 10 minutes) starts it again when it could not bind its Tailscale address yet
/// because Tailscale came up after Docker.
pub fn mount_all(place: &Place, start: bool) -> Result<()> {
    let list = slots(place);
    let mut failed = vec![];
    for slot in &list {
        let id = slot["id"].as_str().unwrap_or("");
        if let Err(e) = mount_one(place, id) {
            failed.push(filled(
                "{space}: {error}",
                &[
                    ("space", &Given(slot["name"].as_str().unwrap_or(id))),
                    ("error", &e),
                ],
            ));
        }
    }
    if start && !list.is_empty() {
        start_service(place)?;
    }
    match failed.is_empty() {
        true => Ok(()),
        false => Err(Error::new(&filled(
            "NekoServer couldn't open the spaces of some family members. {failures}",
            &[("failures", &sentences(failed))],
        ))),
    }
}

/// The once-only invite of a slot: read and deleted. The control service calls this.
pub fn take_invite(place: &Place, slot: &str) -> Option<String> {
    let path = invite_file(place, slot);
    let text = String::from_utf8(common::bytes(&path, 8192).ok()?).ok()?;
    let _ = fs::remove_file(&path);
    Some(text.trim().to_string())
}

/// The Tailscale access rule for one slot, for the host to paste into the tailnet policy
/// (the Access controls page of Tailscale's admin console): only that family member
/// reaches this server's backup service, on its port only.
pub fn policy(login: &str, address: &str, port: u16) -> String {
    let who = if login.is_empty() {
        "family-member@example.com"
    } else {
        login
    };
    json!({"grants": [{"src": [who], "dst": [format!("{address}/32")], "ip": [format!("tcp:{port}")]}]}).to_string()
}

/// How long a slot may go without a backup before its owner is told: 3 days, the daily
/// backups missed twice with a day to spare.
pub const LATE_AFTER: u64 = 3 * 86_400;

/// When the slot last received a backup: the newest file in its repository's `snapshots`
/// folder. restic writes one there for each backup; its time needs no key to read, so the
/// nest knows without opening anything. None for a slot with no backup yet.
pub fn last_backup(mount: &Path) -> Option<u64> {
    fs::read_dir(mount.join("snapshots"))
        .ok()?
        .flatten()
        .filter_map(|entry| entry.metadata().ok()?.modified().ok())
        .filter_map(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .max()
}

/// The slots whose backups have stopped, for the page and Needs attention: no backup for
/// `LATE_AFTER` (or none since the slot was made that long ago), so the person keeping the
/// backups hears it too, not only the backing-up side. A slot not mounted while the media
/// drive is here takes no backup at all, so it is listed at once, as `not_mounted`; with
/// the media drive away, the drive's own alert says it.
pub fn late_slots(place: &Place, now: u64) -> Vec<Value> {
    let drive_away = images_drive_away(place);
    let awake = read(&place.host_file("awake.json"));
    slots(place)
        .into_iter()
        .filter_map(|slot| {
            let id = slot["id"].as_str()?.to_string();
            let mount = mount_of(place, &id);
            if !common::mounted(&mount) {
                return (!drive_away)
                    .then(|| json!({"id": id, "name": slot["name"], "not_mounted": true}));
            }
            let last = last_backup(&mount);
            let since = last.or_else(|| slot["created"].as_u64())?;
            if !late(since, now) {
                return None;
            }
            let mut found =
                json!({"id": id, "name": slot["name"], "since": since, "never": last.is_none()});
            // The causes the nest knows itself, so its owner is not sent to ask the family
            // about a full slot, or about days this server was off.
            let used = usage(place, &id);
            if used["nearly_full"] == true {
                found["full"] = used["percent"].clone();
            }
            if awake["off_until"]
                .as_u64()
                .is_some_and(|until| until > since)
            {
                found["nest_off"] = json!({"from": awake["off_from"], "until": awake["off_until"]});
            }
            Some(found)
        })
        .collect()
}

/// Each slot kept here as Needs attention reads it, besides a late backup: its tidy-up
/// held by restore points dated in the future (maintenance.json), and the weekly check of
/// its backups (check.rs).
pub fn slot_readings(place: &Place) -> Vec<Value> {
    let maintenance = read(&place.host_file("maintenance.json"));
    let checks = super::check::records(place);
    slots(place)
        .into_iter()
        .map(|slot| {
            let id = slot["id"].as_str().unwrap_or("").to_string();
            json!({"id": id, "name": slot["name"], "future": maintenance["slots"][&id]["future"],
                "check": checks["slots"][&id]})
        })
        .collect()
}

/// The nest's note of when it was last awake (host/awake.json), written by its tick at most
/// once an hour. A gap of more than six hours means this server was off, or its ticks
/// stopped, from then until now: kept as the last such span, so a late backup can be said
/// as this server's absence, not the family's.
fn note_awake(place: &Place, now: u64) -> Result<()> {
    let file = place.host_file("awake.json");
    let mut awake = read(&file);
    match awake["at"].as_u64() {
        Some(at) if now.saturating_sub(at) < 3600 => return Ok(()),
        Some(at) if now.saturating_sub(at) > 6 * 3600 => {
            awake["off_from"] = json!(at);
            awake["off_until"] = json!(now);
        }
        _ => {}
    }
    awake["at"] = json!(now);
    write(&file, &awake)
}

/// Whether a slot last heard of at `since` is late at `now`.
pub fn late(since: u64, now: u64) -> bool {
    now.saturating_sub(since) >= LATE_AFTER
}

/// Whether a backup is at work in the slot: a restic lock younger than `FRESH_LOCK`.
pub fn backup_at_work(mount: &Path) -> bool {
    let Ok(locks) = fs::read_dir(mount.join("locks")) else {
        return false;
    };
    locks.flatten().any(|entry| {
        entry
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| t.elapsed().ok())
            .is_some_and(|age| age < FRESH_LOCK)
    })
}

/// restic's dry run as the page shows it: what would be kept and what removed.
pub fn preview_from(listed: &Value, policy: (u64, u64, u64)) -> Value {
    let mut keep = vec![];
    let mut remove = vec![];
    for group in listed.as_array().into_iter().flatten() {
        for (list, into) in [("keep", &mut keep), ("remove", &mut remove)] {
            for s in group[list].as_array().into_iter().flatten() {
                into.push(json!({"id": s["id"], "short_id": s["short_id"], "time": s["time"], "paths": s["paths"]}));
            }
        }
    }
    // The newest backup of each folder stays while it is younger than the oldest backup
    // the rule keeps: a folder on a drive plugged in now and then keeps its last copy,
    // and a folder taken off the list ages out with the rest.
    let at = |s: &Value| chrono::DateTime::parse_from_rfc3339(s["time"].as_str()?).ok();
    let paths = |s: &Value| s["paths"].as_array().cloned().unwrap_or_default();
    let oldest_kept = keep.iter().filter_map(at).min();
    let mut held: Vec<Value> = keep.iter().flat_map(paths).collect();
    remove.sort_by_key(|s| std::cmp::Reverse(at(s)));
    let mut gone = vec![];
    for s in remove {
        let missing: Vec<Value> = paths(&s)
            .into_iter()
            .filter(|p| !held.contains(p))
            .collect();
        if !missing.is_empty() && oldest_kept.is_some_and(|o| at(&s) >= Some(o)) {
            held.extend(missing);
            keep.push(s);
        } else {
            gone.push(s);
        }
    }
    // restic's rules count the newest days, weeks and months by each restore point's own
    // date, not by today: restore points dated in the future (added with the family's key,
    // or by a server whose clock is far ahead) would take every place the rules keep, and
    // every real backup would be removed. So with one of them, nothing is removed until a
    // person has looked (the page and Needs attention say so, on both servers).
    let mut future: Vec<Value> = keep
        .iter()
        .chain(gone.iter())
        .filter(|s| at(s).is_some_and(|t| t.timestamp() > common::now() as i64 + FUTURE_SLACK))
        .cloned()
        .collect();
    if !future.is_empty() {
        keep.append(&mut gone);
    }
    // The folders served only the rule above: the page, which the person keeping the nest
    // sees, gets each backup's time and ID, not the names of the family's folders.
    for s in keep
        .iter_mut()
        .chain(gone.iter_mut())
        .chain(future.iter_mut())
    {
        if let Some(fields) = s.as_object_mut() {
            fields.remove("paths");
        }
    }
    json!({"at": super::now(), "policy": {"daily": policy.0, "weekly": policy.1, "monthly": policy.2}, "keep": keep, "remove": gone, "future": future})
}

/// How far ahead of this server's clock a restore point may be dated before it counts as
/// dated in the future: a day, so two servers' clocks or time zones never trip it.
pub const FUTURE_SLACK: i64 = 86_400;

/// restic's dry run for one slot, written to preview-<slot>.json.
pub fn preview(place: &Place, slot: &Value) -> Result<Value> {
    let id = slot["id"].as_str().unwrap_or("");
    let policy = retention(slot);
    let restic = maintenance_restic(place, id)?;
    let (d, w, m) = (
        policy.0.to_string(),
        policy.1.to_string(),
        policy.2.to_string(),
    );
    let done = restic.run(
        &restic::args(&[
            "forget",
            "--dry-run",
            "--json",
            "--no-lock",
            // By home only: a folder added to or taken off the list (or a drive away for
            // a night) changes a backup's paths, and a group of its own would keep its
            // newest backups, and their room, for good. preview_from keeps each folder's
            // newest backup for as long as the rule keeps any backup that old.
            "--group-by",
            "host",
            "--keep-daily",
            &d,
            "--keep-weekly",
            &w,
            "--keep-monthly",
            &m,
        ]),
        Duration::from_secs(600),
    )?;
    if done.code != 0 {
        return Err(Error::new(&filled(
            "NekoServer couldn't list which old backups to delete. The error: {error}",
            &[("error", &restic::reason(&done.stderr, &[&restic.password]))],
        )));
    }
    let json_line = done
        .stdout
        .lines()
        .rfind(|l| l.trim_start().starts_with('['))
        .unwrap_or("[]");
    let listed: Value = serde_json::from_str(json_line).unwrap_or(json!([]));
    let found = preview_from(&listed, policy);
    write(&place.host_file(&format!("preview-{id}.json")), &found)?;
    Ok(found)
}

/// nekoserver-nest@preview.service: the dry run the page asked for (preview-request.json).
pub fn preview_requested(place: &Place) -> Result<()> {
    let request = read(&place.host_file("preview-request.json"));
    let wanted = request["slot"].as_str().unwrap_or("");
    let slot = slots(place)
        .into_iter()
        .find(|s| s["id"] == wanted)
        .ok_or_else(|| Error::new("This space is not on your server any more"))?;
    if let Err(e) = preview(place, &slot) {
        write(
            &place.host_file(&format!("preview-{wanted}.json")),
            &json!({"at": super::now(), "error": e.to_string()}),
        )?;
        return Err(e);
    }
    Ok(())
}

/// The dry run to act on: the one the page showed when it is recent and for the
/// retention as it is now; otherwise a new one (which the page then shows).
fn current_preview(place: &Place, slot: &Value) -> Result<Value> {
    let id = slot["id"].as_str().unwrap_or("");
    let shown = read(&place.host_file(&format!("preview-{id}.json")));
    let policy = retention(slot);
    let same =
        shown["policy"] == json!({"daily": policy.0, "weekly": policy.1, "monthly": policy.2});
    let recent = super::now().saturating_sub(shown["at"].as_u64().unwrap_or(0)) < PREVIEW_KEPT;
    // A dry run made before restore points dated in the future were looked for (an older
    // release's) is made again, so it never removes real backups in their place.
    if same && recent && shown["remove"].is_array() && shown["future"].is_array() {
        Ok(shown)
    } else {
        preview(place, slot)
    }
}

/// The least room a prune that rewrites nothing needs: restic then writes only its new
/// index (about 88 KB for a full 2 GB slot), so a few MB are plenty.
const ROOM_FOR_INDEX: u64 = 8_000_000;

/// How to prune with `free` of `total` bytes left: Some(extra restic words), or None
/// when there is too little room to prune safely. With little room, only whole files
/// nothing uses are deleted and none is rewritten (rewriting needs room). That is what
/// a backup cut off by a full slot leaves behind: an upload that did not fit can leave a
/// 2 GB slot 99% full (29 MB free), and a full prune refuses to run below 64 MB, so the
/// slot would stay full until made bigger. Deleting those unused files frees most of it.
pub fn prune_plan(total: u64, free: u64) -> Option<Vec<&'static str>> {
    if free >= (total / 10).max(1_000_000_000) {
        Some(vec![])
    } else if free >= ROOM_FOR_INDEX {
        Some(vec!["--max-unused", "unlimited", "--max-repack-size", "1K"])
    } else {
        None
    }
}

/// The maintenance of one slot: remove what the dry run listed, then free its room.
pub fn maintain(place: &Place, slot: &Value) -> Result<Value> {
    let id = slot["id"].as_str().unwrap_or("");
    let mount = mount_of(place, id);
    if !common::mounted(&mount) {
        return Err(Error::new(
            "This space's drive is not connected. Connect the drive, or restart your server",
        ));
    }
    if backup_at_work(&mount) {
        return Ok(
            json!({"result": "postponed", "at": super::now(), "message": "A backup was running in this space, so the clean-up waits until it has finished."}),
        );
    }
    let shown = current_preview(place, slot)?;
    let ids: Vec<String> = shown["remove"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|s| s["id"].as_str().map(str::to_string))
        .collect();
    let restic = maintenance_restic(place, id)?;
    // A lock left by a run that died (a family's backup cut by a power cut, a tidy-up
    // stopped by a restart) refuses every tidy-up after it, and a stale exclusive lock
    // every backup: restic unlock removes only the locks it finds stale.
    let _ = restic.run(&restic::args(&["unlock"]), Duration::from_secs(300));
    if !ids.is_empty() {
        let mut forget = restic::args(&["forget"]);
        forget.extend(ids.iter().cloned());
        let done = restic.run(&forget, Duration::from_secs(1800))?;
        if done.code != 0 {
            return Err(Error::new(&filled(
                "NekoServer couldn't delete the old backups. The error: {error}",
                &[("error", &restic::reason(&done.stderr, &[&restic.password]))],
            )));
        }
    }
    let (total, free) = common::room(&mount)?;
    let (pruned, low_space, message) = match prune_plan(total, free) {
        Some(extra) => {
            let mut prune = restic::args(&["prune"]);
            prune.extend(extra.iter().map(ToString::to_string));
            let done = restic.run(&prune, Duration::from_secs(12 * 3600))?;
            if done.code != 0 {
                return Err(Error::new(&filled(
                    "Old backups were deleted, but NekoServer couldn't free the space they used. The error: {error}",
                    &[("error", &restic::reason(&done.stderr, &[&restic.password]))],
                )));
            }
            let low = !extra.is_empty();
            (true, low, if low { "Done. This space was nearly full, so NekoServer freed only the parts that nothing uses, such as what an unfinished backup left behind." } else { "Done." })
        }
        None => (false, true, "Old backups were deleted, but this space is too full to free the room they used. Make the space bigger on the Family Nest page."),
    };
    let _ = fs::remove_file(place.host_file(&format!("preview-{id}.json")));
    let mut done = json!({"result": "done", "at": super::now(), "removed": ids, "pruned": pruned, "low_space": low_space, "message": message});
    if let Some(newest) = newest_future(&shown) {
        let count = shown["future"].as_array().map_or(0, Vec::len);
        done["future"] = json!({"count": count, "newest": newest});
        done["message"] = json!(counted(
            count,
            &Forms::new(
                "Nothing was deleted, because {count} backup in this space is dated in the future ({newest}). Old backups stay until it is gone, so that no real backup is deleted in its place.",
                "Nothing was deleted, because {count} backups in this space are dated in the future (the newest: {newest}). Old backups stay until those are gone, so that no real backup is deleted in their place.",
            ),
            &[("newest", &newest)],
        ));
    }
    Ok(done)
}

/// The date of the newest restore point a dry run found dated in the future, as
/// "2027-06-01", or None when it found none.
pub fn newest_future(preview: &Value) -> Option<String> {
    preview["future"]
        .as_array()?
        .iter()
        .filter_map(|s| s["time"].as_str())
        .max()
        .map(|t| t.chars().take(10).collect())
}

/// The maintenance of every slot; `asked`: from the page, not the schedule.
pub fn maintain_all(place: &Place, asked: bool) -> Result<()> {
    let mut state = read(&place.host_file("maintenance.json"));
    let today = super::local_now().0;
    let mut all_done = true;
    for slot in slots(place) {
        let id = slot["id"].as_str().unwrap_or("").to_string();
        // A slot tidied up today already is left alone when the daily run comes back for
        // another slot's sake: it is not pruned again every 10 minutes.
        if !asked && done_on(&state["slots"][&id], &today) {
            continue;
        }
        let mut result = maintain(place, &slot).unwrap_or_else(
            |e| json!({"result": "failed", "at": super::now(), "message": e.to_string()}),
        );
        // Postponed or failed (not mounted, locked, a restic error): looked at again at the
        // next tick, not only tomorrow.
        if result["result"] == "done" {
            result["day"] = json!(today);
        } else {
            all_done = false;
        }
        state["slots"][&id] = result;
    }
    if all_done && !asked {
        state["last_day"] = json!(today);
    }
    write(&place.host_file("maintenance.json"), &state)
}

/// Whether a slot's last tidy-up (its entry in maintenance.json) was done on `day`.
fn done_on(entry: &Value, day: &str) -> bool {
    entry["result"] == "done" && entry["day"] == day
}

/// "Remove old backups now" on the page: under the tidy-up's lock, as the daily one, so it never
/// runs beside it, nor beside a slot being removed (which unmounts the slot under it).
pub fn maintain_now(place: &Place) -> Result<()> {
    let Ok(_lock) = common::lock(&place.host_file("maintenance.lock")) else {
        return Err(Error::new("A clean-up of old backups is already running"));
    };
    maintain_all(place, true)
}

/// Whether this server's Tailscale address is still the one the backup service listens
/// on (set by setup). When the machine is added to Tailscale again with a new address,
/// rest-server cannot start on the old one and the families' backups stop, so the page
/// says why (address.json).
fn note_address(place: &Place) {
    let file = place.host_file("address.json");
    let expected = place.settings["host"]["address"].as_str().unwrap_or("");
    let now = match super::own_address(place) {
        Some(now) if !expected.is_empty() && now != expected => now,
        _ => {
            let _ = fs::remove_file(&file);
            return;
        }
    };
    let _ = write(
        &file,
        &json!({"expected": expected, "now": now, "at": super::now()}),
    );
}

/// While a part's update is at work or was cut off (also one rc.12 recorded in its single
/// record, not yet moved to the part's own), the backup service is started only by the
/// job that checks it or puts its previous image back.
fn part_changing(place: &Place) -> bool {
    place
        .folder
        .parent()
        .is_some_and(crate::maintenance::parts::any_changing)
}

/// Every 10 minutes: the daily maintenance, once its time has come.
pub fn tick(place: &Place) -> Result<()> {
    // The family library's machine lives beside the nest's: it keeps passing through its
    // apps, also on a nest without slots yet.
    super::library::keep(place);
    if slots(place).is_empty() {
        return Ok(());
    }
    let _ = mount_all(place, !part_changing(place));
    note_address(place);
    let _ = note_awake(place, super::now());
    let settings = host_settings(place);
    let state = read(&place.host_file("maintenance.json"));
    let time = settings["maintenance_time"]
        .as_str()
        .unwrap_or(DEFAULT_MAINTENANCE);
    let today = super::local_now();
    if !super::daily_due(time, state["last_day"].as_str().unwrap_or(""), &today) {
        // The weekly check of each slot's backups, after the day's tidy-up (check.rs).
        return super::check::start_if_due(place, state["last_day"] == today.0);
    }
    let Ok(_lock) = common::lock(&place.host_file("maintenance.lock")) else {
        return Ok(());
    };
    maintain_all(place, false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_slot_image_on_btrfs_is_not_copy_on_write() {
        // Shown where the temporary folder is on Btrfs (as on CachyOS); elsewhere the image
        // is only made, as before.
        let image =
            crate::testkit::temp_dir().join(format!("neko-nocow-{}.img", std::process::id()));
        reserve(&image, 1_000_000).unwrap();
        let btrfs = common::findmnt("FSTYPE", "--target", &image, 30).unwrap();
        let (_, flags) = common::probe(&["lsattr", &image.display().to_string()], 30);
        assert!(!copy_on_write(&image));
        let _ = fs::remove_file(&image);
        // An image made before that is copy-on-write on Btrfs, and the slot's card says so.
        fs::File::create(&image).unwrap();
        assert_eq!(copy_on_write(&image), btrfs.as_deref() == Some("btrfs"));
        let _ = fs::remove_file(&image);
        if btrfs.as_deref() == Some("btrfs") {
            assert!(
                flags.split_whitespace().next().unwrap_or("").contains('C'),
                "{flags}"
            );
        }
    }

    /// The tick starts no backup service while a part changes: by the part's own record,
    /// and by rc.12's single record that no job has moved yet.
    #[test]
    fn the_tick_starts_nothing_while_a_part_changes() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-part-changing-{}", std::process::id()));
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "mounts": root.join("mounts").display().to_string(), "host": {"enabled": true}}))
        .unwrap();
        let updates = root.join(crate::updates::FOLDER);
        fs::create_dir_all(&updates).unwrap();
        assert!(!part_changing(&place));
        fs::write(updates.join("part-update.json"), b"{}").unwrap();
        assert!(part_changing(&place));
        fs::remove_file(updates.join("part-update.json")).unwrap();
        fs::create_dir_all(crate::maintenance::parts::changing(&root)).unwrap();
        assert!(part_changing(&place));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_refused_slot_change_is_recorded_for_the_page_and_the_job_ends_well() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-slot-refused-{}", std::process::id()));
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "mounts": root.join("mounts").display().to_string(), "host": {"enabled": true}}))
        .unwrap();
        fs::create_dir_all(place.host_file("")).unwrap();
        write(
            &place.host_file("slot-request.json"),
            &json!({"change": "shrink", "slot": "nest-a"}),
        )
        .unwrap();
        assert!(slot_requested(&place).is_ok());
        let result = read(&place.host_file("slot-result.json"));
        assert_eq!(result["state"], "failed");
        assert!(result["message"]
            .as_str()
            .unwrap()
            .starts_with("This request is not supported"));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_grow_cut_off_after_the_image_grew_asks_only_for_the_room_still_needed() {
        let image =
            crate::testkit::temp_dir().join(format!("neko-grow-{}.img", std::process::id()));
        fs::File::create(&image)
            .unwrap()
            .set_len(1_100_000_000)
            .unwrap();
        assert_eq!(room_still_needed(&image, 1).unwrap(), 0);
        assert_eq!(room_still_needed(&image, 2).unwrap(), 900_000_000);
        let _ = fs::remove_file(&image);
    }

    #[test]
    fn a_slot_tidied_up_today_is_not_tidied_up_again() {
        // One slot postponed brings the daily run back at every tick: the slots done
        // today are skipped, the postponed and failed ones tried again.
        let day = "2026-12-06";
        assert!(done_on(&json!({"result": "done", "day": day}), day));
        assert!(!done_on(
            &json!({"result": "done", "day": "2026-12-05"}),
            day
        ));
        assert!(!done_on(&json!({"result": "postponed", "day": day}), day));
        assert!(!done_on(&json!({"result": "failed"}), day));
        assert!(!done_on(&Value::Null, day));
        let source = include_str!("host.rs");
        let body = &source[source.find("pub fn maintain_all(").unwrap()..];
        assert!(body.contains("if !asked && done_on(&state[\"slots\"][&id], &today) {"));
        assert!(body.contains("result[\"day\"] = json!(today);"));
    }

    #[test]
    fn removing_a_login_keeps_the_others() {
        let text = "nest-aa:$2y$hash1\nnest-ab:$2y$hash2\nnest-aab:$2y$hash3\n";
        assert_eq!(
            without_login(text, "nest-aa"),
            "nest-ab:$2y$hash2\nnest-aab:$2y$hash3\n"
        );
        assert_eq!(without_login(text, "nest-zz"), text);
        assert_eq!(without_login("", "nest-aa"), "");
    }

    /// The slot job and the update night's check of the backup service each rewrite the
    /// logins file; one waits for the other, so neither loses the other's change.
    #[test]
    fn a_change_to_the_logins_file_waits_for_one_at_work() {
        let dir = crate::testkit::temp_dir().join(format!("neko-logins-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let auth = dir.join(".htpasswd");
        fs::write(&auth, "nest-aa:$2y$hash1\nnest-bb:$2y$hash2\n").unwrap();
        let host = json!({"auth_file": auth.display().to_string()});
        let held = common::lock(&dir.join(".htpasswd.lock")).unwrap();
        let changing = {
            let host = host.clone();
            std::thread::spawn(move || remove_login(&host, "nest-aa"))
        };
        std::thread::sleep(Duration::from_millis(500));
        assert_eq!(
            fs::read_to_string(&auth).unwrap(),
            "nest-aa:$2y$hash1\nnest-bb:$2y$hash2\n"
        );
        drop(held);
        changing.join().unwrap().unwrap();
        assert_eq!(fs::read_to_string(&auth).unwrap(), "nest-bb:$2y$hash2\n");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn slot_requests_are_checked() {
        assert!(SlotRequest::from_value(&json!({"name": "Grandma", "quota_gb": 500})).is_ok());
        assert!(SlotRequest::from_value(&json!({"name": "", "quota_gb": 500})).is_err());
        assert!(SlotRequest::from_value(&json!({"name": "G", "quota_gb": 0})).is_err());
        assert!(SlotRequest::from_value(&json!({"name": "G", "quota_gb": 200000})).is_err());
        assert!(SlotRequest::from_value(
            &json!({"name": "G", "quota_gb": 5, "login": "not an email"})
        )
        .is_err());
        let r = SlotRequest::from_value(
            &json!({"name": " Grandma\u{7} ", "quota_gb": 5, "login": "amy@gmail.com"}),
        )
        .unwrap();
        assert_eq!(r.name, "Grandma");
        assert_eq!(r.login, "amy@gmail.com");
    }

    #[test]
    fn no_slot_is_made_on_the_system_disk_while_the_media_drive_is_away() {
        // A media drive folder that is not a mount point: the drive is away.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-away-{}", std::process::id()));
        let media = root.join("media");
        fs::create_dir_all(&media).unwrap();
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "media_mount": media.display().to_string(), "host": {"enabled": true}}))
        .unwrap();
        let request = SlotRequest::from_value(&json!({"name": "Grandma", "quota_gb": 5})).unwrap();
        let machine = json!({"state": "on", "address": "100.110.79.102"});
        let refused = create(&place, &request, &machine).unwrap_err().to_string();
        assert!(
            refused.starts_with("The media drive is not connected"),
            "{refused}"
        );
        assert!(!place.images.exists());
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_slot_cut_off_while_it_was_made_is_taken_away_at_start() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-unfinished-{}", std::process::id()));
        let place =
            Place::from_settings(&json!({"data_mount": root.display().to_string()})).unwrap();
        fs::create_dir_all(&place.images).unwrap();
        fs::create_dir_all(place.host()).unwrap();
        write(
            &place.host_file("slots.json"),
            &json!({"slots": [{"id": "nest-kept"}]}),
        )
        .unwrap();
        for name in ["nest-kept", "nest-cutoff", "nest-unlisted"] {
            fs::write(place.images.join(format!("{name}.img")), "").unwrap();
        }
        // Cut off while being made, and cut off once listed (only the mark was left).
        for name in ["nest-cutoff", "nest-kept"] {
            fs::write(place.host_file(&format!("{name}.making")), "").unwrap();
        }
        forget_unfinished(&place);
        assert!(!place.images.join("nest-cutoff.img").exists());
        assert!(place.images.join("nest-kept.img").exists());
        // An image slots.json does not name, with no mark (an older slots.json): kept.
        assert!(place.images.join("nest-unlisted.img").exists());
        assert!(!place.host_file("nest-cutoff.making").exists());
        assert!(!place.host_file("nest-kept.making").exists());
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn the_policy_lets_one_login_reach_one_port() {
        let rule: Value =
            serde_json::from_str(&policy("amy@gmail.com", "100.101.102.103", 8765)).unwrap();
        assert_eq!(rule["grants"][0]["src"], json!(["amy@gmail.com"]));
        assert_eq!(rule["grants"][0]["dst"], json!(["100.101.102.103/32"]));
        assert_eq!(rule["grants"][0]["ip"], json!(["tcp:8765"]));
    }

    #[test]
    fn pruning_looks_at_the_room_first() {
        let gb = 1_000_000_000;
        assert_eq!(prune_plan(100 * gb, 20 * gb), Some(vec![]));
        let only_unused = Some(vec!["--max-unused", "unlimited", "--max-repack-size", "1K"]);
        assert_eq!(prune_plan(100 * gb, 5 * gb), only_unused);
        // A small slot needs a whole GB free for a full prune.
        assert_eq!(prune_plan(5 * gb, gb / 2), only_unused);
        // A 2 GB slot left 99% full by a backup that did not fit (29 MB free) is still
        // tidied: whole unused files are deleted, which needs room for the index only.
        assert_eq!(prune_plan(2 * gb, 29_000_000), only_unused);
        assert_eq!(prune_plan(100 * gb, 1_000_000), None);
    }

    #[test]
    fn the_dry_run_is_read_group_by_group() {
        let listed = json!([
            {"host": "nest-a", "paths": ["/x"], "keep": [{"id": "k1", "short_id": "k1", "time": "t"}], "remove": [{"id": "r1", "short_id": "r1", "time": "t"}]},
            {"host": "nest-a", "paths": ["/y"], "keep": [{"id": "k2"}], "remove": null}]);
        let p = preview_from(&listed, (7, 4, 6));
        assert_eq!(p["keep"].as_array().unwrap().len(), 2);
        assert_eq!(p["remove"].as_array().unwrap().len(), 1);
        assert_eq!(p["remove"][0]["id"], "r1");
        assert_eq!(p["policy"]["monthly"], 6);
        // A drive plugged in now and then: the newest backup holding its folder stays,
        // an older one of it goes, and one older than every kept backup goes too.
        let snap = |id: &str, day: u32, paths: &[&str]| json!({"id": id, "time": format!("2026-11-{day:02}T03:00:00+01:00"), "paths": paths});
        let listed = json!([{"keep": [snap("k", 20, &["/docs"]), snap("k0", 5, &["/docs"])],
            "remove": [snap("usb1", 10, &["/docs", "/usb"]), snap("usb2", 12, &["/docs", "/usb"]), snap("old", 1, &["/gone"])]}]);
        let p = preview_from(&listed, (7, 4, 6));
        let ids = |list: &str| {
            p[list]
                .as_array()
                .unwrap()
                .iter()
                .map(|s| s["id"].as_str().unwrap().to_string())
                .collect::<Vec<_>>()
        };
        assert_eq!(ids("keep"), ["k", "k0", "usb2"]);
        assert_eq!(ids("remove"), ["usb1", "old"]);
        for list in ["keep", "remove"] {
            assert!(p[list]
                .as_array()
                .unwrap()
                .iter()
                .all(|s| s.get("paths").is_none()));
        }
        // Grouped by home only, so backups of folders taken off the list age out.
        let source = include_str!("host.rs");
        let dry_run = &source[source.find("pub fn preview(").unwrap()..];
        assert!(dry_run[..dry_run.find("\n}\n").unwrap()]
            .contains("\"--group-by\",\n            \"host\",\n"));
    }

    /// restic's keep rules count the newest days, weeks and months by each restore point's
    /// own date, so restore points dated in the future would take every place the rules
    /// keep, and the real ones would all be removed. One such point is enough to stop it.
    #[test]
    fn a_restore_point_dated_in_the_future_stops_the_tidy_up() {
        let now = chrono::Utc::now();
        let at = |days: i64| (now + chrono::Duration::days(days)).to_rfc3339();
        let snap = |id: &str, days: i64| json!({"id": id, "short_id": id, "time": at(days), "paths": ["/srv/photos"]});
        let listed = json!([{"keep": [snap("future", 40), snap("real1", -1)],
            "remove": [snap("real2", -2), snap("real3", -3)]}]);
        let p = preview_from(&listed, (7, 4, 6));
        assert_eq!(p["remove"], json!([]));
        assert_eq!(p["future"].as_array().unwrap().len(), 1);
        assert_eq!(p["future"][0]["id"], "future");
        assert!(p["future"][0].get("paths").is_none());
        // A clock a few hours ahead is not taken for that.
        let listed = json!([{"keep": [snap("real1", 0)], "remove": [snap("real2", -2)]}]);
        let p = preview_from(&listed, (7, 4, 6));
        assert_eq!(p["remove"].as_array().unwrap().len(), 1);
        assert!(p["future"].as_array().unwrap().is_empty());
    }

    #[test]
    fn a_long_gap_between_ticks_is_noted_as_the_nest_being_off() {
        let root = crate::testkit::temp_dir().join(format!("neko-awake-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let place =
            Place::from_settings(&json!({"data_mount": root.display().to_string()})).unwrap();
        fs::create_dir_all(place.host()).unwrap();
        let hour = 3600;
        note_awake(&place, 100 * hour).unwrap();
        note_awake(&place, 100 * hour + 600).unwrap(); // within the hour: not written
        assert_eq!(read(&place.host_file("awake.json"))["at"], 100 * hour);
        note_awake(&place, 102 * hour).unwrap();
        assert!(read(&place.host_file("awake.json"))["off_until"].is_null());
        note_awake(&place, 150 * hour).unwrap();
        let awake = read(&place.host_file("awake.json"));
        assert_eq!(
            (awake["off_from"].as_u64(), awake["off_until"].as_u64()),
            (Some(102 * hour), Some(150 * hour))
        );
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn retention_has_defaults_and_limits() {
        assert_eq!(retention(&json!({})), DEFAULT_RETENTION);
        assert_eq!(
            retention(&json!({"retention": {"daily": 3, "weekly": 99999}})),
            (3, 1000, 6)
        );
    }

    #[test]
    fn fresh_locks_mean_a_backup_is_at_work() {
        let dir = crate::testkit::temp_dir().join(format!("nest-locks-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        assert!(!backup_at_work(&dir));
        fs::create_dir_all(dir.join("locks")).unwrap();
        assert!(!backup_at_work(&dir));
        fs::write(dir.join("locks").join("abc"), "lock").unwrap();
        assert!(backup_at_work(&dir));
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_last_backup_is_the_newest_snapshot_file_and_three_days_make_it_late() {
        let dir = crate::testkit::temp_dir().join(format!("neko-nest-last-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        assert_eq!(last_backup(&dir), None); // no repository yet
        fs::create_dir_all(dir.join("snapshots")).unwrap();
        assert_eq!(last_backup(&dir), None); // a repository with no backup
        fs::write(dir.join("snapshots/aa"), b"x").unwrap();
        let written = last_backup(&dir).unwrap();
        assert!(super::super::now().abs_diff(written) < 60);
        assert!(!late(written, written + LATE_AFTER - 1));
        assert!(late(written, written + LATE_AFTER));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_slot_removal_that_waits_for_a_backup_takes_its_login_away_first() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-remove-{}", std::process::id()));
        let auth = root.join("auth");
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "mounts": root.join("mounts").display().to_string(),
            "host": {"enabled": true, "auth_file": auth.display().to_string()}}))
        .unwrap();
        fs::create_dir_all(place.host()).unwrap();
        fs::create_dir_all(&place.images).unwrap();
        fs::write(image_of(&place, "nest-ab12"), "").unwrap();
        write(
            &place.host_file("slots.json"),
            &json!({"slots": [{"id": "nest-ab12"}]}),
        )
        .unwrap();
        fs::write(&auth, "nest-ab12:$2y$hash1\nnest-cd34:$2y$hash2\n").unwrap();
        fs::create_dir_all(mount_of(&place, "nest-ab12").join("locks")).unwrap();
        fs::write(mount_of(&place, "nest-ab12").join("locks/new"), "lock").unwrap();
        let refused = remove(&place, "nest-ab12").unwrap_err().to_string();
        assert!(
            refused.starts_with("A backup is running in this space"),
            "{refused}"
        );
        assert_eq!(fs::read_to_string(&auth).unwrap(), "nest-cd34:$2y$hash2\n");
        assert_eq!(slots(&place).len(), 1);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_slot_folder_is_read_only_while_nothing_is_mounted_on_it() {
        // Also a folder an older NekoServer left open: it is made read-only at the next mount.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-unmounted-{}", std::process::id()));
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "mounts": root.join("mounts").display().to_string()}))
        .unwrap();
        let mount = mount_of(&place, "nest-ab12");
        fs::create_dir_all(&mount).unwrap();
        fs::set_permissions(&mount, fs::Permissions::from_mode(0o755)).unwrap();
        // No image here, so the mount itself fails.
        assert!(mount_one(&place, "nest-ab12").is_err());
        let mode = fs::metadata(&mount).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o500);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn no_slot_is_made_before_the_nest_machine_is_signed_in() {
        // Until then an invite could only name this whole server.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-unsigned-{}", std::process::id()));
        let place = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "host": {"enabled": true, "address": "100.122.164.7"}}))
        .unwrap();
        let request = SlotRequest::from_value(&json!({"name": "Grandma", "quota_gb": 5})).unwrap();
        for machine in [
            json!({"state": "sign_in"}),
            json!({"state": "starting"}),
            json!({"state": "off"}),
            json!({"state": "on"}),
        ] {
            let refused = create(&place, &request, &machine).unwrap_err().to_string();
            assert!(
                refused.starts_with("The nest is not signed in"),
                "{refused}"
            );
        }
        assert!(!place.images.exists());
        let _ = fs::remove_dir_all(&root);
    }
}
