//! Monthly cold snapshots, isolated restored-stack probes and recoverable image updates.
//! The journal on the OS disk survives process death and SSD application restores.
use crate::{
    apps::app_name,
    backup,
    clean_stop::{self, Control, Ending},
    common::{self, Error, ErrorKind, Result},
    media,
    words::{counted, filled, listed, sentences, Forms, Given, How, Technical},
    Args, VERSION,
};
use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::MetadataExt,
    path::{Component, Path, PathBuf},
    thread,
    time::{Duration, Instant},
};
pub(crate) static JOURNAL: std::sync::LazyLock<&str> =
    std::sync::LazyLock::new(|| crate::common::journal("maintenance"));
use crate::common::MEDIA_APPS as MEDIA;
pub(crate) mod parts;
fn checked(args: &[&str], seconds: u64) -> Result<String> {
    let (code, output) = common::command(args, seconds)?;
    if code != 0 {
        return Err(common::failed(
            args,
            code,
            "A step of the monthly check or an app update failed",
        ));
    }
    Ok(output)
}
/// How long a Docker command may take, and the snapshot's file archives (`tar`).
const DOCKER_LIMIT: u64 = 1800;
const ARCHIVE_LIMIT: u64 = 6 * 3600;
/// The speed (bytes a second) saving or loading the apps' images is given time for: half
/// the slowest seen, 3.8 MB/s on a busy media drive in the soak test, where 8.2 GB of
/// images needed 36 minutes and were stopped at the 30 every Docker command had.
const SLOW_IMAGES: u64 = 2_000_000;
/// How long saving or loading `bytes` of the apps' images may take: SLOW_IMAGES, at least
/// any Docker command's limit and at most the file archives' (a real hang, with the apps
/// stopped, never lasts longer than one of those would).
fn images_limit(bytes: u64) -> u64 {
    (bytes / SLOW_IMAGES).clamp(DOCKER_LIMIT, ARCHIVE_LIMIT)
}
fn docker(args: &[&str]) -> Result<String> {
    docker_within(args, DOCKER_LIMIT)
}
fn docker_within(args: &[&str], seconds: u64) -> Result<String> {
    let mut all = vec!["docker", "--host", "unix:///var/run/docker.sock"];
    all.extend_from_slice(args);
    checked(&all, seconds)
}
fn compose(file: &Path, project: &str, args: &[&str]) -> Result<String> {
    let file = file.to_string_lossy();
    let mut all = vec!["compose", "-p", project, "-f", &file];
    all.extend_from_slice(args);
    docker(&all)
}
/// A JSON file that must be there; a missing or damaged one is named.
fn load(path: &Path) -> Result<Value> {
    common::json_from(path, 2_000_000)
}
fn string<'a>(v: &'a Value, key: &str) -> Result<&'a str> {
    v[key].as_str().ok_or_else(|| {
        Error::new("A NekoServer settings or progress file is missing a value it needs")
    })
}
/// Owner required for private maintenance state: root in production. Unit tests run
/// unprivileged in CI, so they expect the current user instead.
#[cfg(not(test))]
fn state_owner() -> u32 {
    0
}
#[cfg(test)]
fn state_owner() -> u32 {
    common::euid()
}
fn private(path: &Path) -> Result<()> {
    let safe = common::safe(path)?;
    let m = fs::metadata(&safe).map_err(|e| common::at(e, &safe))?;
    if m.uid() != state_owner() || m.mode() & 0o077 != 0 {
        return Err(Error::new("NekoServer's own records of the monthly check and app updates can be read or changed by other accounts on this server, so NekoServer does not use them. Run setup again: sudo bash install.sh"));
    }
    Ok(())
}
fn names(cfg: &Value) -> Result<Vec<String>> {
    let mut names = vec![];
    let listed = cfg["media"]["services"].as_array();
    if listed.is_some_and(|v| v.iter().any(|n| !n.is_string())) {
        return Err(Error::new("The list of media apps in my-config.json (\"services\" under \"media\") names an app NekoServer does not have"));
    }
    for n in common::media_services(cfg) {
        if !MEDIA.contains(&n) || names.contains(&n.to_string()) {
            return Err(Error::new("The list of media apps in my-config.json (\"services\" under \"media\") names an app NekoServer does not have"));
        }
        names.push(n.to_string());
    }
    if common::immich_wanted(cfg) {
        names.push("immich".into());
    }
    if cfg["nextcloud"]["enabled"] == true {
        names.push("nextcloud".into());
    }
    if names.is_empty() {
        return Err(Error::of(ErrorKind::NoApps, NO_APPS));
    }
    Ok(names)
}
const NO_APPS: &str = "No app that the monthly check covers is set up on this server";
/// The apps to look at, none on a server set up without any (`names` refuses that, for
/// the monthly snapshot). The daily update check failed every day on such a server, and
/// with it its look for a new NekoServer release (the 2.0.0-rc.1 VMs).
fn names_or_none(cfg: &Value) -> Result<Vec<String>> {
    match names(cfg) {
        Err(e) if e.is(ErrorKind::NoApps) => Ok(vec![]),
        other => other,
    }
}
fn roots(names: &[String]) -> (Vec<String>, Vec<String>) {
    let mut data = vec![];
    let media = vec![];
    for name in names {
        data.extend([format!("appdata/{name}"), format!("compose/{name}")]);
    }
    // Photos and Nextcloud files are not in the monthly snapshot: they get
    // add-only weekly copies (HDD and USB for photos, USB for Nextcloud files).
    // Updates change the databases in appdata, which the snapshot does cover.
    // App password files are never archived in plain text: see encrypt_secrets.
    (data, media)
}
#[cfg(test)]
mod assistant_tests {
    use super::*;
    /// The AI assistant's models (appdata/assistant/models) are downloaded during setup and
    /// never kept in a monthly snapshot: no app name the snapshot takes can be it.
    #[test]
    fn the_monthly_snapshot_never_takes_the_assistants_models() {
        let cfg = json!({"media": {"services": ["jellyfin", "seerr"]}, "photos": {"deploy_immich": true},
            "nextcloud": {"enabled": true}, "assistant": {"wanted": true, "model": "qwen3.5:4b"}});
        let taken = names(&cfg).unwrap();
        assert!(!taken.iter().any(|n| n == "assistant"), "{taken:?}");
        let (data, media) = roots(&taken);
        assert!(
            !data.iter().chain(&media).any(|p| p.contains("assistant")),
            "{data:?}"
        );
        let sneaked = json!({"media": {"services": ["jellyfin", "assistant"]}});
        assert!(names(&sneaked).is_err());
    }
}
/// What a rollback puts back: the paths this run's snapshot holds (its manifest) for
/// the apps this run changed (its journal), nothing else. An app update snapshots only
/// its own app; asking for every app set up would find the others missing and stop the
/// rollback half-way ("Rollback state incomplete"). A snapshot made without a backup key
/// holds the password list (secrets/accounts) in data.tar too.
fn rollback_paths(apps: &[String], manifest: &Value) -> (Vec<String>, Vec<String>) {
    let wanted = roots(apps);
    let held = |kind: &str, ours: &[String], extra: &[&str]| -> Vec<String> {
        manifest["paths"][kind]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .filter(|p| ours.iter().any(|o| o == p) || extra.contains(p))
            .map(str::to_string)
            .collect()
    };
    (
        held("data", &wanted.0, &["secrets/accounts"]),
        held("media", &wanted.1, &[]),
    )
}
/// What data.tar and media.tar hold. Without a backup key the app password list
/// (secrets/accounts) goes into data.tar too, root-only and disclosed in the manifest
/// ("unencrypted_in_data_tar"): no encrypted archive is written then, and leaving it
/// out would leave the snapshot without it at all.
fn snapshot_paths(names: &[String], data: &Path, sealing: bool) -> (Vec<String>, Vec<String>) {
    let mut paths = roots(names);
    if !sealing && data.join("secrets/accounts").is_dir() {
        paths.0.push("secrets/accounts".to_string());
    }
    paths
}
/// The size of the images the selected apps' containers use, each image counted once
/// (several containers may share one; other containers on this Docker are not ours).
fn image_bytes(names: &[String]) -> Result<u64> {
    let mut images = std::collections::BTreeMap::new();
    for name in names {
        let label = format!("label=com.docker.compose.project=neko-{name}");
        let ids = docker(&["ps", "-aq", "--no-trunc", "--filter", &label])?;
        for id in ids.split_whitespace() {
            let v: Value = serde_json::from_str(&docker(&["inspect", id])?)?;
            let image = string(&v[0], "Image")?.to_string();
            if let std::collections::btree_map::Entry::Vacant(slot) = images.entry(image) {
                let meta: Value =
                    serde_json::from_str(&docker(&["image", "inspect", slot.key()])?)?;
                slot.insert(meta[0]["Size"].as_u64().unwrap_or(1 << 30));
            }
        }
    }
    Ok(images
        .values()
        .fold(0u64, |sum, size| sum.saturating_add(*size)))
}
/// (SSD, HDD) bytes a run needs, before the reserve. The HDD holds the snapshot (app
/// data, media paths and the saved images) and what is unpacked from it: the monthly
/// check's (`audit`) restore test of all of it, or an update's rollback copy of the media
/// paths. The SSD holds an update's rollback copy of the app data; its new images are on
/// the PC already (the daily check downloaded them). 1 GiB to spare on each.
fn space_needed(app: u64, media: u64, images: u64, audit: bool) -> (u64, u64) {
    let spare = 1u64 << 30;
    let (ssd, unpacked) = if audit {
        (0, app.saturating_add(media))
    } else {
        (app, media)
    };
    let snapshot = app.saturating_add(media).saturating_add(images);
    (
        ssd.saturating_add(spare),
        snapshot.saturating_add(unpacked).saturating_add(spare),
    )
}
/// (free, size) bytes of the drive holding `path`.
fn drive_space(path: &Path) -> Result<(u64, u64)> {
    let (size, free) = common::room(path)
        .map_err(|_| Error::new("NekoServer couldn't read how much free space the drive has"))?;
    Ok((free, size))
}
/// The space the run keeps free on a drive of `size` bytes: `maintenance.minimum_free_gb`
/// (room for the apps' files to keep growing after the update), but at most a fifth of
/// the drive. Setup accepts an SSD with 20 GB free and an HDD with 50 GB, and the
/// setting's default of 20 GB alone would then stop every monthly run for good.
fn reserve_for(setting: u64, size: u64) -> u64 {
    setting.min(size / 5)
}
/// `maintenance.minimum_free_gb` in bytes (20 GB when it is not set).
fn reserve_setting(cfg: &Value) -> u64 {
    let gb = cfg["maintenance"]["minimum_free_gb"].as_u64().unwrap_or(20);
    gb.saturating_mul(1 << 30)
}
fn size(root: &Path, paths: &[String]) -> Result<u64> {
    if paths.is_empty() {
        return Ok(0);
    }
    let mut args = vec!["du", "-s", "-B1", "--apparent-size", "--"];
    let all = paths
        .iter()
        .map(|p| root.join(p).to_string_lossy().into_owned())
        .collect::<Vec<_>>();
    args.extend(all.iter().map(String::as_str));
    checked(&args, 1800)?.lines().try_fold(0u64, |total, line| {
        let n = line
            .split_whitespace()
            .next()
            .and_then(|s| s.parse::<u64>().ok())
            .ok_or_else(|| Error::new("NekoServer couldn't read the size of the apps' folders"))?;
        total
            .checked_add(n)
            .ok_or_else(|| Error::new("The apps' folders are too big for NekoServer to measure"))
    })
}
pub(crate) fn night(cfg: &Value) -> bool {
    night_in(cfg, 0)
}
/// Whether it is still night `ahead` seconds from now.
pub(crate) fn night_in(cfg: &Value, ahead: libc::time_t) -> bool {
    // SAFETY: with a null pointer, time only returns the clock and writes nothing.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let stamp = unsafe { libc::time(std::ptr::null_mut()) } + ahead;
    let mut value = std::mem::MaybeUninit::<libc::tm>::uninit();
    // SAFETY: `stamp` and `value` live through the call and localtime_r writes only `value`; it
    // reads TZ, which this program never changes.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    if unsafe { libc::localtime_r(&stamp, value.as_mut_ptr()) }.is_null() {
        return false;
    }
    // SAFETY: localtime_r did not fail (checked just above), so it filled `value`.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let hour = unsafe { value.assume_init() }.tm_hour;
    (0..cfg["maintenance"]["night_end_hour"].as_i64().unwrap_or(6)).contains(&(hour as i64))
}
fn mounts(cfgpath: &Path, cfg: &Value, external: bool) -> Result<()> {
    let data = common::mount_path(string(cfg, "data_mount")?)?;
    let media = common::mount_path(string(cfg, "media_mount")?)?;
    backup::wait_for_late_drives(cfgpath)?;
    backup::guard(cfgpath, &data, &media)?;
    if external {
        let ext = common::mount_path(string(cfg, "external_backup_mount")?)?;
        let uuid = cfg["photos"]["external_backup_uuid"].as_str().unwrap_or("");
        if uuid.is_empty()
            || [
                cfg["storage"]["data_ssd"]["uuid"].as_str().unwrap_or(""),
                cfg["storage"]["media_hdd"]["uuid"].as_str().unwrap_or(""),
            ]
            .contains(&uuid)
        {
            return Err(Error::new(
                "No USB backup drive is chosen, or it is the apps drive or the media drive itself",
            ));
        }
        backup::validate_external(&ext, uuid)?;
    }
    Ok(())
}
/// Optional per-app Compose addition written by the installer's hardware video step
/// (graphics device for Immich). Kept next to compose.yaml and applied on every update.
const HARDWARE: &str = "hardware.yaml";
/// NekoServer's own rights settings for a Compose file it downloads (Immich's:
/// no-new-privileges for each service, modules/photos.py), read with it everywhere.
const HARDENING: &str = "security.yaml";
/// The graphics devices Immich's hardware.yaml hands to its server. Docker refuses to
/// create a container whose device is missing (a graphics card taken out, a driver
/// gone), so without them Immich starts without that file and converts in software.
fn graphics_present() -> bool {
    Path::new("/dev/dri").exists()
}
/// The Compose additions setup wrote next to `from` (the graphics device, the rights),
/// copied next to a new release's file in `to`.
fn keep_additions(from: &Path, to: &Path) -> Result<()> {
    for name in [HARDWARE, HARDENING] {
        if from.join(name).is_file() {
            common::atomic(
                &to.join(name),
                &common::bytes(&from.join(name), 64000)?,
                0o600,
            )?;
        }
    }
    Ok(())
}
fn model(config: &Value, name: &str) -> Result<Value> {
    let dir = Path::new(string(config, "data_mount")?)
        .join("compose")
        .join(name);
    let manifest = common::safe(&dir.join("compose.yaml"))?;
    let file = manifest.to_string_lossy();
    let project = format!("neko-{name}");
    let env = dir.join(".env");
    let envs = env.to_string_lossy();
    let mut args = vec!["compose", "-p", &project, "-f", &file];
    if env.exists() {
        private(&env)?;
        args.extend(["--env-file", &envs]);
    }
    let hardware = dir.join(HARDWARE);
    let hardware_name = hardware.to_string_lossy();
    if hardware.exists() && graphics_present() {
        private(&hardware)?;
        args.extend(["-f", &hardware_name]);
    }
    let hardening = dir.join(HARDENING);
    let hardening_name = hardening.to_string_lossy();
    if hardening.exists() {
        private(&hardening)?;
        args.extend(["-f", &hardening_name]);
    }
    let override_file = dir.join("maintenance-images.json");
    let override_name = override_file.to_string_lossy();
    if override_file.exists() {
        private(&override_file)?;
        args.extend(["-f", &override_name]);
    }
    args.extend(["config", "--format", "json"]);
    Ok(serde_json::from_str(&docker(&args)?)?)
}
fn expected_service(name: &str, service: &str) -> bool {
    match name {
        "immich" => [
            "immich-server",
            "immich-machine-learning",
            "database",
            "redis",
        ]
        .contains(&service),
        "nextcloud" => ["nextcloud", "cron", "database", "redis"].contains(&service),
        // Byparr opens Cloudflare-guarded pages for Prowlarr, beside it (compose/prowlarr.yaml).
        "prowlarr" => ["prowlarr", "byparr"].contains(&service),
        // The download VPN's container beside qBittorrent, when it is switched on.
        _ if name == vpn("app") => service == name || service == vpn("service"),
        _ => service == name && MEDIA.contains(&name),
    }
}
fn image_id(s: &str) -> bool {
    s.strip_prefix("sha256:")
        .is_some_and(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit()))
}
/// A service asking for more than NekoServer's apps have. Only the keys NekoServer knows
/// what they give an app are allowed (shared.json "compose"): anything else, such as
/// `privileged`, `cap_add` beyond Docker's own defaults, another container's volumes, a host name space,
/// `use_api_socket` (Docker's own socket), a `post_start` hook, `secrets` or `configs`
/// read from this PC's files, or a key a later Docker adds, is refused. A security
/// option other than no-new-privileges is refused too. A downloaded Compose file (a new
/// Immich release) with one is not used.
fn widens_rights(v: &Value) -> bool {
    let allowed = common::shared_list(&["compose", "security_opt"]);
    let known = common::shared_list(&["compose", "service_keys"]);
    v.as_object().is_none_or(|o| {
        o.iter().any(|(k, value)| {
            // `privileged: false` is what Docker does anyway.
            !(known.contains(&k.as_str()) || (k == "privileged" && *value == false))
        })
    }) || v.get("security_opt").is_some_and(|o| {
        o.as_array().is_none_or(|opts| {
            opts.iter()
                .any(|o| !allowed.contains(&o.as_str().unwrap_or("")))
        })
    }) || v.get("cap_add").is_some_and(|c| !docker_default_caps(c))
        || v.get("cap_drop").is_some_and(|c| !strings(c))
        || v.get("read_only").is_some_and(|r| !r.is_boolean())
}
/// One fact of the download VPN's exception to the Compose rules (shared.json "compose"
/// "vpn"): in qBittorrent's own project only, gluetun may add NET_ADMIN and have the
/// tunnel device, bind the download VPN's files read-only and also answer for qBittorrent
/// on the apps' network; qBittorrent then runs in gluetun's network.
fn vpn(key: &str) -> &'static str {
    common::SHARED["compose"]["vpn"][key].as_str().unwrap_or("")
}
/// The VPN container in the VPN app's own project.
fn is_vpn(name: &str, service: &str) -> bool {
    name == vpn("app") && service == vpn("service")
}
/// The VPN app itself, running in the VPN container's network.
fn behind_vpn(name: &str, service: &str, v: &Value) -> bool {
    name == vpn("app") && service == name && v["network_mode"] == vpn("network_mode")
}
/// The service as the general rules (widens_rights) judge it: without what the download
/// VPN's exception allows that one service (NET_ADMIN for gluetun, gluetun's network for
/// qBittorrent). Anything else it asks for is still judged.
fn without_vpn_rights(name: &str, service: &str, v: &Value) -> Value {
    let mut v = v.clone();
    if is_vpn(name, service) {
        let allowed = common::shared_list(&["compose", "vpn", "cap_add"]);
        if let Some(caps) = v.get_mut("cap_add").and_then(Value::as_array_mut) {
            caps.retain(|c| {
                let cap = c.as_str().unwrap_or("").to_ascii_uppercase();
                !allowed.contains(&cap.strip_prefix("CAP_").unwrap_or(&cap))
            });
        }
    }
    if behind_vpn(name, service, &v) {
        if let Some(o) = v.as_object_mut() {
            o.remove("network_mode");
        }
    }
    v
}
/// The devices of the VPN container: the tunnel device only, at the same place.
fn vpn_device_only(name: &str, service: &str, v: &Value) -> bool {
    let allowed = common::shared_list(&["compose", "vpn", "devices"]);
    is_vpn(name, service)
        && v["devices"].as_array().is_some_and(|list| {
            list.iter().all(|d| {
                device_mapping(d).is_some_and(|(source, target, rights)| {
                    allowed.contains(&source.as_str())
                        && source == target
                        && !rights.is_empty()
                        && rights.chars().all(|c| "rwm".contains(c))
                })
            })
        })
}
/// A list of names only.
fn strings(v: &Value) -> bool {
    v.as_array()
        .is_some_and(|list| list.iter().all(Value::is_string))
}
/// `cap_add` naming only capabilities Docker gives every container anyway (shared.json
/// "compose" "cap_add"), with or without the CAP_ prefix: given back after `cap_drop: [ALL]`.
fn docker_default_caps(v: &Value) -> bool {
    let allowed = common::shared_list(&["compose", "cap_add"]);
    strings(v)
        && v.as_array().into_iter().flatten().all(|c| {
            let name = c.as_str().unwrap_or("").to_ascii_uppercase();
            allowed.contains(&name.strip_prefix("CAP_").unwrap_or(&name))
        })
}
/// The devices a service is given: none, or the graphics chip as NekoServer's apps get it
/// (`/dev/dri`, or one of its card / render nodes, at the same place), for Jellyfin and
/// Immich's server only. Compose shows each as "/dev/dri:/dev/dri[:rwm]" or as
/// {"source", "target", "permissions"}.
fn gpu_only(service: &str, v: &Value) -> bool {
    let Some(devices) = v.get("devices") else {
        return true;
    };
    let Some(list) = devices.as_array() else {
        return false;
    };
    let chip = |path: &str| {
        path == "/dev/dri"
            || path
                .strip_prefix("/dev/dri/")
                .and_then(|n| n.strip_prefix("renderD").or_else(|| n.strip_prefix("card")))
                .is_some_and(|d| {
                    !d.is_empty() && d.len() <= 4 && d.bytes().all(|b| b.is_ascii_digit())
                })
    };
    ["jellyfin", "immich-server"].contains(&service)
        && list.iter().all(|d| {
            device_mapping(d).is_some_and(|(source, target, rights)| {
                chip(&source)
                    && source == target
                    && !rights.is_empty()
                    && rights.chars().all(|c| "rwm".contains(c))
            })
        })
}
/// One device as Compose shows it, "/dev/dri:/dev/dri[:rwm]" or {"source", "target",
/// "permissions"}: (source, target, rights).
fn device_mapping(d: &Value) -> Option<(String, String, String)> {
    if let Some(text) = d.as_str() {
        let mut parts = text.split(':');
        let source = parts.next()?.to_string();
        let target = parts.next().unwrap_or(&source).to_string();
        let rights = parts.next().unwrap_or("rwm").to_string();
        return parts.next().is_none().then_some((source, target, rights));
    }
    let o = d.as_object()?;
    if o.keys()
        .any(|k| !["source", "target", "permissions"].contains(&k.as_str()))
    {
        return None;
    }
    let source = o.get("source")?.as_str()?.to_string();
    let target = o
        .get("target")
        .and_then(Value::as_str)
        .unwrap_or(&source)
        .to_string();
    let rights = o
        .get("permissions")
        .and_then(Value::as_str)
        .unwrap_or("rwm")
        .to_string();
    Some((source, target, rights))
}
/// A named volume as Docker makes it by itself: on its own storage, never one defined to
/// bind a folder of this PC (driver_opts "o: bind", "device: /"), another driver's, one
/// made outside this Compose file (`external`), or one under another name: Compose would
/// use any volume of that name that already exists, whatever it holds. Its name is the
/// app's own (`neko-<app>_<key>`, as Compose names it).
fn plain_volume(name: &str, key: &str, v: &Value) -> bool {
    let Some(o) = v.as_object() else {
        return v.is_null();
    };
    o.get("name")
        .is_none_or(|n| n.as_str() == Some(format!("neko-{name}_{key}").as_str()))
        && o.get("driver").is_none_or(|d| d == "local")
        && o.get("driver_opts")
            .is_none_or(|d| d.as_object().is_some_and(|m| m.is_empty()))
        && o.get("external").is_none_or(|e| e == false)
        && o.keys()
            .all(|k| ["name", "driver", "driver_opts", "external", "labels"].contains(&k.as_str()))
}
/// The named volumes a model declares, as Docker has them now: each one that already
/// exists must be the one Compose made for this app (its labels), on Docker's own storage
/// with no options. Compose would use any existing volume of that name as it is
/// (`external: false` notwithstanding), also one made by hand to bind a folder of this PC
/// or holding someone else's files.
fn volumes_ours(name: &str, model: &Value) -> Result<()> {
    for (key, v) in model["volumes"].as_object().into_iter().flatten() {
        let volume = v["name"]
            .as_str()
            .map_or_else(|| format!("neko-{name}_{key}"), str::to_string);
        let found = docker(&["volume", "ls", "-q", "--filter", &format!("name={volume}")])?;
        if !found.lines().any(|line| line.trim() == volume) {
            continue; // Compose makes it, with its labels
        }
        let inspected: Value = serde_json::from_str(&docker(&["volume", "inspect", &volume])?)?;
        if !volume_is_ours(name, key, &inspected[0]) {
            return Err(foreign_volume(&volume, name));
        }
    }
    Ok(())
}
/// The volume's name twice, not three times, so the reason stays within its 300 characters.
fn foreign_volume(volume: &str, name: &str) -> Error {
    Error::new(&filled(
        "The Docker volume {volume} is not the one NekoServer made for {app}, or it has its own storage options. Docker would still use it as it is. If you don't need what it holds, delete it and run setup again: sudo docker volume rm {volume}",
        &[("volume", &Technical(volume)), ("app", &app_name(name))],
    ))
}
/// One volume as `docker volume inspect` shows it: Compose's own for this app's `key`.
fn volume_is_ours(name: &str, key: &str, v: &Value) -> bool {
    let labels = &v["Labels"];
    v["Driver"] == "local"
        && v["Options"].as_object().is_none_or(|o| o.is_empty())
        && labels["com.docker.compose.project"] == format!("neko-{name}").as_str()
        && labels["com.docker.compose.volume"] == key
}
/// `locations`: where setup put the photos, the music and Nextcloud's files (the
/// settings' "locations"; null on older settings, which use the default layout).
fn valid_model(model: &Value, name: &str, data: &Path, media: &Path, cfg: &Value) -> Result<()> {
    // The folders setup decided (`paths`, or shared.json's defaults for older settings
    // without them): read, never worked out again here, so setup and this check agree.
    let mut view = cfg.clone();
    if !view.is_object() {
        view = json!({});
    }
    view["data_mount"] = json!(data);
    view["media_mount"] = json!(media);
    let places = Places {
        name,
        data,
        photos: common::saved_path(&view, "photos")?,
        cloud: common::saved_path(&view, "cloud")?,
        music: common::saved_path(&view, "music")?,
        downloads: common::saved_path(&view, "downloads")?,
        library: common::movies_library(&view)?,
        existing_media: common::files_root(&view, "movies")?
            .join("library")
            .join("existing"),
        existing_music: common::files_root(&view, "music")?
            .join("library")
            .join("existing"),
    };
    let services = model["services"]
        .as_object()
        .ok_or_else(|| Error::new("The app's settings file (compose.yaml) lists no containers"))?;
    let file_keys = common::shared_list(&["compose", "file_keys"]);
    if model
        .as_object()
        .is_none_or(|o| o.keys().any(|k| !file_keys.contains(&k.as_str())))
    {
        // `secrets` and `configs` hand the app files of this PC.
        return Err(Error::new("The app's settings file (compose.yaml) uses settings NekoServer can't back up, such as secrets or configs"));
    }
    if let Some(volumes) = model.get("volumes") {
        let plain = volumes
            .as_object()
            .is_some_and(|all| all.iter().all(|(key, v)| plain_volume(name, key, v)));
        if !plain {
            return Err(Error::new(
                "The app keeps data in a Docker volume that its snapshot doesn't include",
            ));
        }
    }
    let expected = match name {
        "immich" | "nextcloud" => 4,
        "prowlarr" => 2,
        _ if name == vpn("app") && services.contains_key(vpn("service")) => 2,
        _ => 1,
    };
    if services.len() != expected {
        return Err(Error::new(
            "The app's settings file (compose.yaml) has other containers than the ones NekoServer set up, so NekoServer doesn't snapshot or update the app",
        ));
    }
    // The VPN container runs only with qBittorrent in its network, and qBittorrent only
    // runs in it while it is there (compose/gluetun.yaml).
    if name == vpn("app")
        && services.contains_key(vpn("service"))
            != services
                .get(name)
                .is_some_and(|v| behind_vpn(name, name, v))
    {
        return Err(Error::new("The app's settings file (compose.yaml) no longer keeps the app separate from the rest of your server, as NekoServer set it up"));
    }
    networks_ok(name, model)?;
    for (service, v) in services {
        if !isolated(name, service, v) {
            return Err(Error::new("The app's settings file (compose.yaml) no longer keeps the app separate from the rest of your server, as NekoServer set it up"));
        }
        for volume in v["volumes"].as_array().cloned().unwrap_or_default() {
            places.volume_ok(service, &volume)?;
        }
        published_ok(name, service, v)?;
    }
    if name == "immich" {
        immich_ok(services, data, &places.photos)?;
    }
    Ok(())
}
/// The networks a model may use: its project's own (`neko-<app>_<key>`, made by Compose
/// with no driver or options of its own), and for the media apps the shared
/// `nekoserver-media` they reach each other on. Never the host's network, one bridged
/// straight onto the home network (macvlan), another app's, nor a name or alias on the
/// shared network that could answer for another app.
fn networks_ok(name: &str, model: &Value) -> Result<()> {
    let refused = || {
        Err(Error::new(
            "The app's settings file (compose.yaml) uses a network NekoServer didn't set up for it",
        ))
    };
    let shared = MEDIA.contains(&name);
    let mut known = vec![];
    let mut shared_keys = vec![];
    for (key, v) in model["networks"].as_object().into_iter().flatten() {
        let Some(o) = v.as_object() else {
            return refused();
        };
        let ipam_empty = o
            .get("ipam")
            .is_none_or(|i| i.as_object().is_some_and(|m| m.is_empty()));
        // `internal` only takes the way out away (Byparr's network with Prowlarr).
        let own = o
            .get("name")
            .is_none_or(|n| n.as_str() == Some(format!("neko-{name}_{key}").as_str()))
            && o.get("external").is_none_or(|e| *e == false)
            && o.get("internal").is_none_or(Value::is_boolean)
            && o.keys()
                .all(|k| ["name", "ipam", "external", "labels", "internal"].contains(&k.as_str()));
        let shared_network = shared
            && o.get("external") == Some(&json!(true))
            && o.get("name") == Some(&json!("nekoserver-media"))
            && o.keys()
                .all(|k| ["name", "ipam", "external"].contains(&k.as_str()));
        if !ipam_empty || !(own || shared_network) {
            return refused();
        }
        known.push(key.as_str());
        if shared_network {
            shared_keys.push(key.as_str());
        }
    }
    for (service, v) in model["services"].as_object().into_iter().flatten() {
        if shared && v.get("container_name").is_some() {
            return refused(); // a name of its own on the shared network
        }
        // The VPN container may also answer for its app (qBittorrent, which runs in its
        // network) on the shared network: that name only, nothing else.
        let vpn_alias = |key: &str, n: &Value| {
            is_vpn(name, service)
                && shared_keys.contains(&key)
                && *n == json!({"aliases": [vpn("alias")]})
        };
        let joined: Vec<&str> = match &v["networks"] {
            Value::Null => vec![],
            Value::Array(list) => list.iter().filter_map(Value::as_str).collect(),
            Value::Object(map) => {
                if map.iter().any(|(key, n)| {
                    !vpn_alias(key, n)
                        && (n.as_object().is_some_and(|o| !o.is_empty())
                            || !(n.is_null() || n.is_object()))
                }) {
                    return refused(); // aliases, a fixed address, a MAC, driver options
                }
                map.keys().map(String::as_str).collect()
            }
            _ => return refused(),
        };
        if joined.iter().any(|n| *n != "default" && !known.contains(n)) {
            return refused();
        }
    }
    Ok(())
}
/// What a snapshot and a restore of Immich rely on (recovery_tools.py validate_model),
/// checked here too so an update never installs a file the snapshot would then refuse:
/// the photos and the database bound where Immich looks for them, no other user, and
/// Immich's server talking to its own database and cache.
fn immich_ok(services: &serde_json::Map<String, Value>, data: &Path, photos: &Path) -> Result<()> {
    immich_binds_ok(services, photos, &data.join("appdata/immich/postgres"))?;
    immich_env_ok(services)
}
/// Where Immich's container `service` sees the photo library (older and newer image) or
/// the database (shared.json "immich_targets"; the acceptance check reads the same list).
fn immich_targets(service: &str) -> Vec<&'static str> {
    common::SHARED["immich_targets"][service]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect()
}
/// Immich's photos and database are bound where its snapshot looks: `photos` and `database`,
/// at the places its containers use them, and nothing else (but /etc/localtime).
fn immich_binds_ok(
    services: &serde_json::Map<String, Value>,
    photos: &Path,
    database: &Path,
) -> Result<()> {
    let wanted: [(&str, &Path, Vec<&str>); 2] = [
        ("immich-server", photos, immich_targets("immich-server")),
        ("database", database, immich_targets("database")),
    ];
    for (service, v) in services {
        if v.get("user").is_some() {
            return Err(Error::new(
                "Immich is set to run as another Linux user, which its snapshot doesn't include",
            ));
        }
        let binds: Vec<&Value> = v["volumes"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|m| m["type"] == "bind" && m["source"] != "/etc/localtime")
            .collect();
        let expected = wanted.iter().find(|(s, _, _)| s == service);
        let fits = |m: &&Value| {
            expected.is_some_and(|(_, source, targets)| {
                Path::new(m["source"].as_str().unwrap_or("")) == *source
                    && targets.contains(&m["target"].as_str().unwrap_or(""))
            })
        };
        if !binds.iter().all(fits) || (expected.is_some() && binds.is_empty()) {
            return Err(Error::new(
                "Immich's photos or database are not in the folders its snapshot copies",
            ));
        }
    }
    Ok(())
}
/// Immich's server uses its own database and cache (the ones its snapshot holds).
fn immich_env_ok(services: &serde_json::Map<String, Value>) -> Result<()> {
    let env = |service: &str, key: &str| {
        services[service]["environment"][key]
            .as_str()
            .map(str::to_string)
    };
    let routed = env("immich-server", "DB_URL").is_none()
        && env("immich-server", "REDIS_URL").is_none()
        && env("immich-server", "DB_HOSTNAME").is_none_or(|h| h == "database")
        && env("immich-server", "REDIS_HOSTNAME").is_none_or(|h| h == "redis");
    let same = [
        ("DB_USERNAME", "POSTGRES_USER", Some("postgres")),
        ("DB_DATABASE_NAME", "POSTGRES_DB", Some("immich")),
        ("DB_PASSWORD", "POSTGRES_PASSWORD", None),
    ]
    .iter()
    .all(|(key, db_key, default)| {
        let or = |v: Option<String>| v.or(default.map(str::to_string));
        or(env("immich-server", key)) == or(env("database", db_key))
    });
    if !(routed && same) {
        return Err(Error::new(
            "Immich's server doesn't use its own database and cache",
        ));
    }
    Ok(())
}
/// The Immich Compose file a snapshot covers and a restore test rebuilds, with the photos at
/// `upload` and the database at `database` (where the snapshot found them): the update's own
/// keys and isolation (valid_model's), the four standard services, no device or other user
/// (a restore test runs without them), each folder bound once where Immich looks for it
/// (and /etc/localtime only read-only), caches only as named volumes of their own, and
/// Immich's server on its own database and cache. Kept here only: setup asks it too
/// (check-compose --upload --database), so setup and the update can never disagree.
fn snapshot_ok(model: &Value, upload: &Path, database: &Path) -> Result<()> {
    let file_keys = common::shared_list(&["compose", "file_keys"]);
    if model
        .as_object()
        .is_none_or(|o| o.keys().any(|k| !file_keys.contains(&k.as_str())))
    {
        return Err(Error::new(
            "Immich's settings file (compose.yaml) uses extra settings, such as secrets or configs, so Immich must be restored by hand",
        ));
    }
    let services = model["services"]
        .as_object()
        .ok_or_else(|| Error::new("The app's settings file (compose.yaml) lists no containers"))?;
    if services.len() != 4 || !services.keys().all(|s| expected_service("immich", s)) {
        return Err(Error::new(
            "Immich's settings file (compose.yaml) has other containers than its four standard ones, so a restore must be checked by hand",
        ));
    }
    let refused = || {
        Error::new("Immich's settings file (compose.yaml) has extra settings, such as devices, another Linux user or more access, so Immich must be restored by hand")
    };
    for (service, v) in services {
        if !v["image"].is_string() || !isolated("immich", service, v) {
            return Err(refused());
        }
        if v.get("devices").is_some() || v.get("user").is_some() {
            return Err(refused());
        }
        let mut targets = vec![];
        for volume in v["volumes"].as_array().into_iter().flatten() {
            let target = volume["target"].as_str().unwrap_or("");
            if target.is_empty() || targets.contains(&target) {
                return Err(Error::new("Immich's settings file (compose.yaml) names a folder inside the app twice, or with no name"));
            }
            targets.push(target);
            let cache = volume["type"] == "volume"
                && ["immich-machine-learning", "redis"].contains(&service.as_str())
                && volume["source"].as_str().is_some_and(|n| {
                    !n.is_empty()
                        && n.bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
                });
            let clock = volume["type"] == "bind"
                && volume["source"] == "/etc/localtime"
                && volume["read_only"] == true;
            if !(cache || clock || volume["type"] == "bind" && volume["source"] != "/etc/localtime")
            {
                return Err(Error::new(
                    "Immich keeps data in a place its snapshot doesn't include",
                ));
            }
        }
    }
    immich_binds_ok(services, upload, database)?;
    immich_env_ok(services)
}
/// A service of the app's own that keeps to NekoServer's isolation.
fn isolated(name: &str, service: &str, v: &Value) -> bool {
    expected_service(name, service)
        && !widens_rights(&without_vpn_rights(name, service, v))
        && (gpu_only(service, v) || vpn_device_only(name, service, v))
}
/// The folders one app may bind: its own settings, and your files where setup put them.
struct Places<'a> {
    name: &'a str,
    data: &'a Path,
    photos: PathBuf,
    cloud: PathBuf,
    /// The music library and the downloaded music (common::saved_path "music", "downloads").
    music: PathBuf,
    downloads: PathBuf,
    /// The films, the shows and their downloads (common::movies_library).
    library: PathBuf,
    /// Where setup mounts the person's own folders (existing_media.py): library/
    /// existing on the films' drive and on the music's drive.
    existing_media: PathBuf,
    existing_music: PathBuf,
}
impl Places<'_> {
    fn volume_ok(&self, service: &str, volume: &Value) -> Result<()> {
        if is_vpn(self.name, service) {
            return self.vpn_volume_ok(volume);
        }
        if volume["type"] == "bind" {
            // A bind's own options: only these, and propagation only inwards (rslave or
            // slave: a share mounted later is seen; shared could carry mounts out).
            let options_ok = volume["bind"].as_object().is_none_or(|o| {
                o.iter().all(|(k, v)| {
                    ["create_host_path", "selinux"].contains(&k.as_str())
                        || (k == "propagation" && (v == "rslave" || v == "slave"))
                })
            });
            if !options_ok {
                return Err(Error::new(
                    "The app uses a folder on your server that its snapshot doesn't include",
                ));
            }
            let source = Path::new(string(volume, "source")?);
            let localtime = source == Path::new("/etc/localtime") && volume["read_only"] == true;
            let p = if localtime {
                source.to_path_buf()
            } else {
                common::safe(source)?
            };
            if !(localtime || self.bind_ok(&p)) {
                return Err(Error::new(
                    "The app uses a folder on your server that its snapshot doesn't include",
                ));
            }
        } else if volume["type"] != "volume"
            || !(service == "redis" || service == "immich-machine-learning")
        {
            return Err(Error::new(
                "The app keeps data in a Docker volume that its snapshot doesn't include",
            ));
        }
        Ok(())
    }
    /// The VPN container sees only the download VPN's own files, read-only: the VPN
    /// file, its login and what its control server may answer (download_vpn.rs files).
    fn vpn_volume_ok(&self, volume: &Value) -> Result<()> {
        let options_ok = volume["bind"]
            .as_object()
            .is_none_or(|o| o.keys().all(|k| k == "create_host_path"));
        let source = Path::new(volume["source"].as_str().unwrap_or(""));
        if volume["type"] == "bind"
            && volume["read_only"] == true
            && options_ok
            && crate::download_vpn::files(self.data)
                .iter()
                .any(|f| f == source)
        {
            return Ok(());
        }
        Err(Error::new(
            "The app uses a folder on your server that its snapshot doesn't include",
        ))
    }
    fn bind_ok(&self, p: &Path) -> bool {
        let name = self.name;
        let own = self.data.join("appdata").join(name);
        let library = &self.library;
        p.starts_with(&own)
            || (name == "immich" && p == self.photos)
            || (name == "nextcloud" && p == self.cloud)
            || (["radarr", "sonarr", "bazarr"].contains(&name) && p == library.as_path())
            // streaming: P2P Stream's cache of what plays and is not kept (p2p_stream.py).
            || (name == "jellyfin"
                && ["movies", "tv", "streaming"]
                    .iter()
                    .any(|n| p == library.join(n)))
            || (name == "navidrome" && p == self.music)
            // Lidarr sees the folder both music folders are in (it moves downloads in).
            || (name == "lidarr" && self.music.parent().is_some_and(|top| p == top))
            // qBittorrent sees the films' and shows' downloads and the music's, nothing else.
            || (name == "qbittorrent" && (p == self.downloads || p == library.join("downloads")))
            // The person's own folders, seen at /data/existing (existing_media.py).
            || (["jellyfin", "radarr", "sonarr", "bazarr"].contains(&name)
                && p == self.existing_media)
            || (["navidrome", "lidarr"].contains(&name) && p == self.existing_music)
    }
}
/// The app's own port on this PC only (qBittorrent's peer port excepted); its helpers
/// publish nothing. qBittorrent in the VPN's network publishes nothing itself: the VPN
/// container publishes its page (and its own control server), on this PC only.
fn published_ok(name: &str, service: &str, v: &Value) -> Result<()> {
    if behind_vpn(name, service, v) {
        if v["ports"].as_array().is_some_and(|p| !p.is_empty()) {
            return Err(Error::new(
                "One of the app's helper containers is open to the network. NekoServer didn't set it up that way",
            ));
        }
        return Ok(());
    }
    if service == name || service == "immich-server" || is_vpn(name, service) {
        let ports = v["ports"].as_array().ok_or_else(|| {
            Error::new("The app's settings file (compose.yaml) doesn't say which port it uses")
        })?;
        let peer = peer_port(service, v);
        let public = |p: &Value| p["host_ip"] != "127.0.0.1" && !is_peer_binding(p, peer);
        if ports.is_empty() || ports.iter().any(public) {
            return Err(Error::new("The app's port is missing, or it is open to your whole network. NekoServer opens it only on the server itself"));
        }
    } else if v["ports"].as_array().is_some_and(|p| !p.is_empty()) {
        return Err(Error::new(
            "One of the app's helper containers is open to the network. NekoServer didn't set it up that way",
        ));
    }
    Ok(())
}
/// qBittorrent's optional peer port (TORRENTING_PORT), the one publication allowed
/// beyond loopback so other peers can connect in.
fn peer_port(service: &str, v: &Value) -> Option<u16> {
    if service != "qbittorrent" {
        return None;
    }
    let env = &v["environment"];
    let value = env["TORRENTING_PORT"]
        .as_str()
        .map(str::to_string)
        .or_else(|| {
            env.as_array()?.iter().find_map(|e| {
                e.as_str()?
                    .strip_prefix("TORRENTING_PORT=")
                    .map(str::to_string)
            })
        })?;
    value.parse::<u16>().ok().filter(|p| *p >= 1024)
}
fn is_peer_binding(p: &Value, peer: Option<u16>) -> bool {
    let Some(peer) = peer else {
        return false;
    };
    let host = p["host_ip"].as_str().unwrap_or("");
    let published = p["published"]
        .as_str()
        .map(str::to_string)
        .or_else(|| p["published"].as_u64().map(|n| n.to_string()));
    ["", "0.0.0.0", "::"].contains(&host)
        && p["target"].as_u64() == Some(peer as u64)
        && published.as_deref() == Some(peer.to_string().as_str())
        && ["tcp", "udp"].contains(&p["protocol"].as_str().unwrap_or("tcp"))
}
fn containers(name: &str, model: &mut Value) -> Result<Vec<Value>> {
    let mut out = vec![];
    for (service, v) in model["services"]
        .as_object_mut()
        .ok_or_else(|| Error::new("The app's settings file (compose.yaml) lists no containers"))?
    {
        let project = format!("label=com.docker.compose.project=neko-{name}");
        let label = format!("label=com.docker.compose.service={service}");
        let ids = docker(&[
            "ps",
            "-aq",
            "--no-trunc",
            "--filter",
            &project,
            "--filter",
            &label,
        ])?;
        let ids = ids.split_whitespace().collect::<Vec<_>>();
        if ids.len() != 1 {
            return Err(Error::new(&filled(
                "{app} should have exactly one container for {service}, and it has {count}",
                &[
                    ("count", &ids.len()),
                    ("app", &app_name(name)),
                    ("service", &Technical(service)),
                ],
            )));
        }
        let info: Value = serde_json::from_str(&docker(&["inspect", ids[0]])?)?;
        let c = &info[0];
        if c["State"]["Running"] != true
            || c["State"]["Paused"] == true
            || c["State"]["Restarting"] == true
            || c["Config"]["Labels"]["com.docker.compose.project"] != format!("neko-{name}")
            || c["Config"]["Labels"]["com.docker.compose.service"] != *service
            || !image_id(c["Image"].as_str().unwrap_or(""))
        {
            return Err(Error::new(&filled(
                "{app} is not running as NekoServer set it up: its container {service} is stopped, paused, restarting or was changed by hand",
                &[
                    ("app", &app_name(name)),
                    ("service", &Technical(service)),
                ],
            )));
        }
        // The running model must really use the declared persistent mounts.
        for volume in v["volumes"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .iter()
            .filter(|m| m["type"] == "bind")
        {
            if !c["Mounts"].as_array().is_some_and(|mounts| {
                mounts.iter().any(|m| {
                    m["Type"] == "bind"
                        && m["Source"] == volume["source"]
                        && m["Destination"] == volume["target"]
                })
            }) {
                return Err(Error::new(
                    "The app is running with other folders than its settings file (compose.yaml) names",
                ));
            }
        }
        out.push(json!({"id":ids[0],"project":format!("neko-{name}"),"service":service}));
        v["image"] = c["Image"].clone();
    }
    Ok(out)
}
/// Every container of `rows` stopped cleanly, so the snapshot can copy its files.
fn stop(rows: &[Value]) -> Result<()> {
    let docker = clean_stop::Docker {
        docker,
        // The resume of a cut-off run stops every app first (stop_every_app), so this
        // run's record is right as it is.
        before_second_stop: &|| Ok(()),
    };
    stop_with(&docker, rows)
}
fn stop_with(ctl: &dyn Control, rows: &[Value]) -> Result<()> {
    // The media apps first, so one ended by force gets its second try (clean_stop) while
    // what it needs still runs: the VPN's container is qBittorrent's network. Then the
    // other containers, frontends and cron before the databases.
    let (media, mut others): (Vec<&Value>, Vec<&Value>) =
        rows.iter().partition(|row| is_media_app(row));
    others.sort_by_key(|row| row["service"] == "database");
    let mut apps = vec![];
    for row in media {
        apps.push((string(row, "service")?, string(row, "id")?));
    }
    if let Some((app, ending)) = clean_stop::stop_all(ctl, &apps)? {
        let row = rows.iter().find(|row| row["service"] == app);
        return Err(not_stopped(row.unwrap_or(&Value::Null), ending));
    }
    for row in others {
        ctl.stop(&[string(row, "id")?])?;
    }
    for row in rows {
        match clean_stop::ending(&ctl.state(string(row, "id")?)?) {
            Ending::Clean => {}
            ending => return Err(not_stopped(row, ending)),
        }
    }
    Ok(())
}
/// The container is a media app itself: it answers on its own address and needs no other
/// container of its app to stop cleanly, as Immich's server needs its database.
fn is_media_app(row: &Value) -> bool {
    let service = row["service"].as_str().unwrap_or("");
    MEDIA.contains(&service) && row["project"] == format!("neko-{service}")
}
/// Why the snapshot is not made when a container did not stop cleanly.
fn not_stopped(row: &Value, ending: Ending) -> Error {
    let why = match ending {
        Ending::StillRunning => "It was still running after it was stopped.",
        Ending::OutOfMemory => "It ran out of memory.",
        Ending::NeverCameUp => "It was ended by force (exit code 137). NekoServer started it for a second try, but it did not respond.",
        Ending::KilledTwice => "It was ended by force, also on a second try (exit code 137).",
        Ending::Killed | Ending::Clean => "It was ended by force (exit code 137).",
    };
    let text = |key: &str| row[key].as_str().unwrap_or("");
    Error::new(&filled(
        "{app} did not shut down cleanly ({service}). {why} The snapshot would not be complete, so nothing was updated, and the apps are started again. To see its log: docker logs {id}",
        &[
            ("app", &app_name(text("project").trim_start_matches("neko-"))),
            ("service", &Technical(text("service"))),
            ("why", &why),
            ("id", &Technical(text("id"))),
        ],
    ))
}
fn no_other_writers(
    rows: &[Value],
    data: &Path,
    media: &Path,
    paths: &(Vec<String>, Vec<String>),
) -> Result<()> {
    let ids = docker(&["ps", "-q", "--no-trunc"])?;
    let protected = paths
        .0
        .iter()
        .map(|p| data.join(p))
        .chain(paths.1.iter().map(|p| media.join(p)))
        .collect::<Vec<_>>();
    for id in ids
        .split_whitespace()
        .filter(|id| !rows.iter().any(|r| r["id"] == *id))
    {
        let v: Value = serde_json::from_str(&docker(&["inspect", id])?)?;
        for mount in v[0]["Mounts"].as_array().cloned().unwrap_or_default() {
            if mount["RW"] == true {
                let p = PathBuf::from(mount["Source"].as_str().unwrap_or("/"));
                if protected
                    .iter()
                    .any(|root| p.starts_with(root) || root.starts_with(&p))
                {
                    return Err(Error::new("A Docker container that is not one of NekoServer's apps writes to folders the snapshot includes. Stop it, or give it another folder"));
                }
            }
        }
    }
    Ok(())
}
pub(crate) fn tar(root: &Path, paths: &[String], output: &Path, exclude: &[&str]) -> Result<()> {
    let root = root.to_string_lossy();
    let output = output.to_string_lossy();
    let mut args = vec![
        "tar",
        "--create",
        "--file",
        &output,
        "--acls",
        "--xattrs",
        "--one-file-system",
        "-C",
        &root,
        "--",
    ];
    let excluded: Vec<String> = exclude.iter().map(|e| format!("--exclude={e}")).collect();
    // Exclusions go before the -C/-- part so tar applies them to every path.
    let at = args
        .iter()
        .position(|a| *a == "--one-file-system")
        .unwrap_or(args.len());
    for (offset, e) in excluded.iter().enumerate() {
        args.insert(at + offset, e);
    }
    if paths.is_empty() {
        args.pop();
        args.extend(["--files-from", "/dev/null"]);
    } else {
        args.extend(paths.iter().map(String::as_str));
    }
    checked(&args, ARCHIVE_LIMIT)?;
    fs::File::open(Path::new(output.as_ref()))?.sync_all()?;
    Ok(())
}
pub(crate) const SECRETS_KEY_DIR: &str = "/etc/nekoserver-backups";
pub(crate) const SECRETS_KEY: &str = "secrets-key.p8";
pub(crate) const SECRETS_CERT: &str = "secrets-recipient.pem";
pub(crate) const SECRETS_ARCHIVE: &str = "secrets.tar.cms";
/// Files that hold passwords or secret keys in plain text: the app password list, each
/// app's Compose `.env` (database and Nextcloud admin passwords) and Nextcloud's
/// config.php (database password, secret). With a backup key they are kept only in the
/// encrypted archive; data.tar leaves them out.
const SEALED_EXCLUDES: [&str; 2] = ["compose/*/.env", "appdata/nextcloud/html/config/config.php"];
pub(crate) fn sealed_members(data: &Path) -> Vec<String> {
    let mut out = vec![];
    if data.join("secrets/accounts").exists() {
        out.push("secrets/accounts".to_string());
    }
    let mut envs: Vec<String> = fs::read_dir(data.join("compose"))
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.path().join(".env").is_file())
        .map(|e| format!("compose/{}/.env", e.file_name().to_string_lossy()))
        .collect();
    envs.sort();
    out.extend(envs);
    if data.join(SEALED_EXCLUDES[1]).is_file() {
        out.push(SEALED_EXCLUDES[1].to_string());
    }
    out
}
/// Private per-run folder on the data SSD for files an update needs but the portable
/// snapshot must not hold in plain text: a copy of the sealed config files (so an
/// automatic rollback restores them without the sudo password) and the Immich
/// candidate settings. The live copies of these files sit on the same SSD already.
/// Removed once the update or its rollback is over.
fn work_dir(data: &Path, run: &str) -> PathBuf {
    data.join("backups/maintenance-work").join(run)
}
const SEALED_COPY: &str = "sealed-config.tar";
/// Keep the sealed files of this run on the SSD for an unattended rollback; returns its checksum.
fn save_sealed_copy(data: &Path, work: &Path) -> Result<Option<String>> {
    let members: Vec<String> = sealed_members(data)
        .into_iter()
        .filter(|m| m != "secrets/accounts")
        .collect();
    if members.is_empty() {
        return Ok(None);
    }
    let output = work.join(SEALED_COPY);
    tar(data, &members, &output, &[])?;
    fs::set_permissions(
        &output,
        <fs::Permissions as std::os::unix::fs::PermissionsExt>::from_mode(0o600),
    )?;
    Ok(Some(common::digest(&output)?))
}
/// Put the sealed config files back into a rollback stage before the old apps restart.
fn restore_sealed_copy(journal: &Value, data: &Path, stage: &Path) -> Result<()> {
    let Some(expected) = journal["sealed_copy"].as_str() else {
        return Ok(()); // nothing was left out of data.tar
    };
    let copy = work_dir(data, string(journal, "run")?).join(SEALED_COPY);
    if !copy.is_file() || common::digest(&copy)? != expected {
        return Err(Error::new(
            "NekoServer stopped putting the previous version back: the saved copy of the app password files is missing or damaged. Restore them with monthly-recovery.py --secrets (see MONTHLY-MAINTENANCE.md)",
        ));
    }
    for action in ["--extract", "--compare"] {
        let mut args = vec!["tar", action, "--file"];
        let file = copy.to_string_lossy();
        let dir = stage.to_string_lossy();
        args.push(&file);
        if action == "--extract" {
            args.extend(["--acls", "--xattrs", "--numeric-owner", "--same-owner"]);
        }
        args.extend(["-C", &dir]);
        checked(&args, 3600)?;
    }
    Ok(())
}
/// Remove the work folders of finished runs (all but the run an unfinished update uses).
fn clear_work(data: &Path) {
    clear_work_beside(data, Path::new(*JOURNAL));
}
/// `journal`: the update record. One that is there but cannot be read (or names no run)
/// may belong to an unfinished update whose rollback needs its work folder (the private
/// copy of the password files): every folder is then kept, and that is said.
fn clear_work_beside(data: &Path, journal: &Path) {
    let active = match fs::symlink_metadata(journal) {
        Err(_) => None,
        Ok(_) => match load(journal)
            .ok()
            .and_then(|j| j["run"].as_str().map(str::to_string))
        {
            Some(run) => Some(run),
            None => {
                println!("{}", filled(
                    "NekoServer couldn't read its record of the unfinished update ({file}), so it keeps every work folder. Putting the previous version back may need the copy of the password files in one of them.",
                    &[("file", &Technical(journal.display()))],
                ));
                return;
            }
        },
    };
    let root = data.join("backups/maintenance-work");
    for entry in fs::read_dir(&root).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        if Some(&name) != active.as_ref() && entry.file_type().is_ok_and(|t| t.is_dir()) {
            if let Err(e) = common::safe(&entry.path()).and_then(|p| Ok(fs::remove_dir_all(p)?)) {
                println!(
                    "{}",
                    filled(
                        "NekoServer couldn't delete the old work folder {folder}: {error}",
                        &[("folder", &Technical(name)), ("error", &e)]
                    )
                );
            }
        }
    }
}
pub(crate) fn secrets_key_ready(key_dir: &Path) -> bool {
    key_dir.join(SECRETS_KEY).is_file() && key_dir.join(SECRETS_CERT).is_file()
}
/// The password files of a snapshot, kept the way that was decided when it began
/// (`sealing`: a backup key was there, so data.tar is written without them). The key is
/// not looked for a second time: the apps are stopped and data.tar written in between,
/// which takes long enough for `backup_secrets.py --setup` to make a key (the snapshot's
/// own advice) or for one to be taken away. Asked again, the two answers could differ:
/// "encrypted" on a snapshot whose data.tar held every password in plain text, or
/// "unencrypted_in_data_tar" on one that held them nowhere.
fn seal_as_decided(
    data: &Path,
    snapshot: &Path,
    key_dir: &Path,
    sealing: bool,
) -> Result<&'static str> {
    if !sealing {
        return Ok(if sealed_members(data).is_empty() {
            "none"
        } else {
            "unencrypted_in_data_tar"
        });
    }
    match encrypt_secrets_with(data, snapshot, key_dir)? {
        "unencrypted_in_data_tar" => Err(Error::new(
            "The backup key was there when this snapshot began, and it is gone now, so the snapshot would hold no copy of the app password files. Nothing was updated. Choose the backup password again (see MONTHLY-MAINTENANCE.md): sudo python3 backup_secrets.py --setup",
        )),
        kept => Ok(kept),
    }
}
/// Store secrets/accounts only as a CMS envelope for the backup certificate. The tar
/// stream is piped straight into openssl, so no plain-text copy reaches the backup
/// drive. The password-protected key travels with the snapshot for restores.
/// Returns "encrypted", "none" (no password files) or, without a backup key,
/// "unencrypted_in_data_tar": then data.tar keeps them (see SEALED_EXCLUDES), readable
/// by root only, and the snapshot's manifest says so.
pub(crate) fn encrypt_secrets_with(
    data: &Path,
    snapshot: &Path,
    key_dir: &Path,
) -> Result<&'static str> {
    encrypt_members_with(data, snapshot, key_dir, &sealed_members(data))
}
/// `members` (paths in `data`) sealed for the backup key into `snapshot`, as
/// encrypt_secrets_with seals the password list (the nightly Nextcloud backup seals its
/// own two files this way).
pub(crate) fn encrypt_members_with(
    data: &Path,
    snapshot: &Path,
    key_dir: &Path,
    members: &[String],
) -> Result<&'static str> {
    if members.is_empty() {
        return Ok("none");
    }
    let key = key_dir.join(SECRETS_KEY);
    let cert = key_dir.join(SECRETS_CERT);
    if !key.is_file() || !cert.is_file() {
        return Ok("unencrypted_in_data_tar");
    }
    private(&key)?;
    private(&cert)?;
    // The key and its certificate are read once, as a pair, and go into the snapshot
    // first; the list is then sealed for the snapshot's own copy of the certificate.
    // Sealing for the key folder's certificate and copying the files afterwards would let
    // a new backup password, chosen in between, leave a list sealed for the old
    // certificate beside the new key, which no password opens.
    let (key_bytes, cert_bytes) = key_pair(&key, &cert)?;
    let recipient = snapshot.join(SECRETS_CERT);
    common::atomic(&snapshot.join(SECRETS_KEY), &key_bytes, 0o600)?;
    common::atomic(&recipient, &cert_bytes, 0o600)?;
    let output = snapshot.join(SECRETS_ARCHIVE);
    let mut archive = std::process::Command::new("tar")
        .args(["--create", "--file", "-", "--acls", "--xattrs", "-C"])
        .arg(data)
        .arg("--")
        .args(members)
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null())
        .spawn()
        .map_err(|e| common::not_started(e, "tar"))?;
    let stream = archive
        .stdout
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't pack the apps' password files"))?;
    let sealed = std::process::Command::new("openssl")
        .args([
            "cms", "-encrypt", "-binary", "-aes256", "-outform", "DER", "-out",
        ])
        .arg(&output)
        .arg(&recipient)
        .stdin(stream)
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()
        .map_err(|e| common::not_started(e, "openssl"))?;
    let archived = archive.wait()?;
    if !archived.success() || !sealed.success() {
        for name in [SECRETS_ARCHIVE, SECRETS_KEY, SECRETS_CERT] {
            let _ = fs::remove_file(snapshot.join(name));
        }
        return Err(Error::new(
            "NekoServer couldn't encrypt the apps' password files",
        ));
    }
    fs::set_permissions(
        &output,
        <fs::Permissions as std::os::unix::fs::PermissionsExt>::from_mode(0o600),
    )?;
    fs::File::open(&output)?.sync_all()?;
    Ok("encrypted")
}
/// The backup key and its certificate, read as the pair they are. A new backup password
/// (backup_secrets.py --new-password) puts a new certificate and a new key in their
/// places, one after the other: two reads that agree are of one pair, and reads that
/// differ are made again a moment later.
pub(crate) fn key_pair(key: &Path, cert: &Path) -> Result<(Vec<u8>, Vec<u8>)> {
    let read = || -> Result<(Vec<u8>, Vec<u8>)> {
        Ok((common::bytes(key, 64_000)?, common::bytes(cert, 64_000)?))
    };
    let mut pair = read()?;
    for _ in 0..20 {
        let again = read()?;
        if again == pair {
            return Ok(pair);
        }
        pair = again;
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    Err(Error::new(
        "The backup key keeps changing, perhaps because someone is choosing a new backup password right now. The app password files were not encrypted. Try again when the new password is saved",
    ))
}
pub(crate) fn verify(snapshot: &Path) -> Result<Value> {
    private(snapshot)?;
    let manifest = load(&snapshot.join("manifest.json"))?;
    if manifest["format"] != "neko-maintenance-v1" {
        return Err(Error::new(
            "This folder doesn't hold a snapshot NekoServer can read",
        ));
    }
    for key in ["data", "media", "images"] {
        let archive = snapshot.join(format!("{key}.tar"));
        // Read from the drive, not from Linux's memory: right after tar wrote the archives
        // the page cache still holds them, so a copy the HDD did not keep would pass and
        // show up only at a restore.
        if common::digest_landed(&archive)? != manifest["sha256"][key].as_str().unwrap_or("") {
            return Err(Error::new(&filled(
                "A file in the snapshot ({file}) failed its file check: its checksum doesn't match",
                &[("file", &Technical(archive.display()))],
            )));
        }
    }
    for (key, name) in [
        ("secrets", SECRETS_ARCHIVE),
        ("secrets_key", SECRETS_KEY),
        ("secrets_cert", SECRETS_CERT),
    ] {
        if let Some(expected) = manifest["sha256"][key].as_str() {
            if common::digest_landed(&snapshot.join(name))? != expected {
                return Err(Error::new(&filled(
                    "A file in the snapshot ({file}) failed its file check: its checksum doesn't match",
                    &[("file", &Technical(name))],
                )));
            }
        }
    }
    Ok(manifest)
}
/// Unpack (and compare) the named archives of a snapshot whose checksums the caller has
/// just verified. Done once: a finished extraction is marked and reused after a crash.
fn extract(snapshot: &Path, target: &Path, keys: &[&str]) -> Result<()> {
    if target.exists() {
        private(target)?;
        if target.join("extraction-complete.json").exists() {
            return Ok(());
        }
        fs::remove_dir_all(common::safe(target)?)?;
    }
    common::directory(target, 0o700)?;
    for key in keys {
        let dir = target.join(key);
        common::directory(&dir, 0o700)?;
        checked(
            &[
                "tar",
                "--extract",
                "--file",
                &snapshot.join(format!("{key}.tar")).to_string_lossy(),
                "--acls",
                "--xattrs",
                "--numeric-owner",
                "--same-owner",
                "-C",
                &dir.to_string_lossy(),
            ],
            21600,
        )?;
        checked(
            &[
                "tar",
                "--compare",
                "--file",
                &snapshot.join(format!("{key}.tar")).to_string_lossy(),
                "-C",
                &dir.to_string_lossy(),
            ],
            21600,
        )?;
    }
    common::atomic_json(
        &target.join("extraction-complete.json"),
        &json!({"status":"pass"}),
    )?;
    Ok(())
}
/// `host`: a Host header to send instead of the address in the URL (qBittorrent refuses
/// a request whose Host carries another port than its own, and the restore test reaches it
/// on a port chosen for the test).
fn curl_as(url: &str, output: Option<&Path>, host: Option<&str>) -> Result<String> {
    let header;
    let mut args = vec![
        "curl",
        "--disable",
        "--noproxy",
        "*",
        "--silent",
        "--fail",
        "--max-time",
        "15",
        "--max-redirs",
        "0",
    ];
    let out = output.map(|p| p.to_string_lossy().into_owned());
    if let Some(p) = &out {
        args.extend(["--output", p]);
    }
    if let Some(h) = host {
        header = format!("Host: {h}");
        args.extend(["--header", &header]);
    }
    args.push(url);
    checked(&args, 20)
}
/// The process ID (on this PC) of `service`'s container: its network is entered there.
fn container_pid(file: &Path, project: &str, service: &str) -> Result<String> {
    let id = compose(file, project, &["ps", "-q", service])?;
    let id = id
        .split_whitespace()
        .next()
        .ok_or_else(|| Error::new("The container of the restore test is missing"))?;
    let pid = docker(&["inspect", "--format", "{{.State.Pid}}", id])?;
    let pid = pid.trim();
    if pid.parse::<u32>().map_or(true, |p| p == 0) {
        return Err(Error::new(
            "The container of the restore test is not running",
        ));
    }
    Ok(pid.to_string())
}
/// `curl_as`, run by this PC's own curl inside the network of the process `pid` (a
/// restore-test container): nothing outside that network is reachable or exposed.
fn curl_inside(pid: &str, url: &str, host: Option<&str>) -> Result<String> {
    let header = host.map(|h| format!("Host: {h}"));
    let mut args = vec![
        "nsenter",
        "--target",
        pid,
        "--net",
        "--",
        "curl",
        "--disable",
        "--noproxy",
        "*",
        "--silent",
        "--fail",
        "--max-time",
        "15",
        "--max-redirs",
        "0",
    ];
    if let Some(h) = &header {
        args.extend(["--header", h.as_str()]);
    }
    args.push(url);
    checked(&args, 20)
}
fn app_port(name: &str) -> Result<(u16, &'static str)> {
    let path = match name {
        "jellyfin" => "/health",
        "navidrome" | "sonarr" | "radarr" | "lidarr" | "prowlarr" => "/ping",
        // Not /api/v1/status: that makes Seerr ask GitHub whether an update exists, and on
        // the restore test's network (no way out) the question hangs until the probe's
        // own time limit. Its public settings need nothing from outside.
        "seerr" => "/api/v1/settings/public",
        "qbittorrent" => "/",
        // Bazarr's own "are you there", which needs no sign-in and nothing from outside.
        "bazarr" => "/api/system/ping",
        "immich" => "/api/server/ping",
        // Probed inside its container, where the web server listens on 80 (the
        // catalogue's port is the one published on the server).
        "nextcloud" => return Ok((80, "/status.php")),
        _ => return Err(Error::new("NekoServer has no check for this app")),
    };
    let port =
        common::app_port(name).ok_or_else(|| Error::new("NekoServer has no check for this app"))?;
    Ok((port, path))
}
/// Apps whose first start on a new release can update their database for a long time
/// (Jellyfin's library, Immich's and Nextcloud's databases, the Arr apps'): while one
/// keeps running and working past `health_wait_seconds`, the update waits for it, up to
/// MIGRATION_WAIT, instead of being rolled back half-way every month.
const MIGRATING: [&str; 7] = [
    "immich",
    "nextcloud",
    "jellyfin",
    "sonarr",
    "radarr",
    "lidarr",
    "prowlarr",
];
const MIGRATION_WAIT: u64 = 3600;
/// How a Nextcloud health check that got an answer, but could not write its test file,
/// begins: an exception inside Nextcloud (its files folder not its own any more, say),
/// never a migration still running, so the hour's wait for one would be for nothing.
const PROBE_FAILED: &str = "Nextcloud couldn't write a test file: {error}";
/// Seconds a failed test file gets before the health check gives up on it: time enough
/// for Nextcloud's own start (Redis, the first request), far short of the hour.
const PROBE_GRACE: u64 = 120;
/// Whether the health check stops waiting now: the test file failed again after PROBE_GRACE.
fn probe_gave_up(error: &Error, elapsed: u64) -> bool {
    error.is(ErrorKind::ProbeFailed) && elapsed >= PROBE_GRACE
}
/// What the health check says when it gives up on the test file (`error`, PROBE_FAILED).
fn probe_advice(error: &Error, elapsed: u64) -> String {
    filled(
        "Nextcloud is running, but it couldn't write a test file for {seconds} seconds ({error}). Its files folder on the media drive may no longer belong to Nextcloud, for example after a drive was replaced. Run setup again to correct that, and look in Nextcloud's log if it comes back: sudo bash install.sh",
        &[("seconds", &elapsed), ("error", &error.program_said())],
    )
}
/// Whether the health check goes on waiting after `wait` seconds (`elapsed` now): for an
/// app that can migrate for long, not in a restore test, up to MIGRATION_WAIT, and only
/// while `working` says its container is still running and doing something.
fn keep_waiting(
    name: &str,
    elapsed: u64,
    wait: u64,
    rehearsal: bool,
    working: impl FnOnce() -> bool,
) -> bool {
    !rehearsal
        && MIGRATING.contains(&name)
        && elapsed >= wait
        && elapsed < MIGRATION_WAIT.max(wait)
        && working()
}
/// The app's main container (its id) and Docker's state of it, when it has one.
fn container_state(file: &Path, project: &str, service: &str) -> Option<(String, Value)> {
    let id = compose(file, project, &["ps", "-q", service])
        .ok()?
        .split_whitespace()
        .next()?
        .to_string();
    let state = docker(&["inspect", &id])
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())?[0]["State"]
        .clone();
    Some((id, state))
}
/// The app's main container is running, has not restarted since the health check began
/// (`seen`: its first start time and restart count), and shows work: something written
/// to its log, or processor use, in the last two minutes.
fn still_working(file: &Path, project: &str, service: &str, seen: &mut Option<Value>) -> bool {
    let Some((id, state)) = container_state(file, project, service) else {
        return false;
    };
    let run = json!([state["StartedAt"], state["RestartCount"]]);
    if state["Running"] != true
        || state["Restarting"] == true
        || *seen.get_or_insert(run.clone()) != run
    {
        return false;
    }
    let logged = docker(&["logs", "--since", "2m", "--tail", "5", &id])
        .is_ok_and(|out| !out.trim().is_empty());
    logged
        || docker(&["stats", "--no-stream", "--format", "{{.CPUPerc}}", &id]).is_ok_and(|out| {
            out.trim()
                .trim_end_matches('%')
                .parse::<f64>()
                .is_ok_and(|cpu| cpu >= 1.0)
        })
}
/// One app's health check after an update or in a restore test: what it is asked with.
struct Probe<'a> {
    file: &'a Path,
    project: &'a str,
    name: &'a str,
    service: &'a str,
    rehearsal: bool,
    scratch: &'a Path,
}

impl Probe<'_> {
    /// One attempt: every container running and healthy, the app answering at its
    /// address, and for Nextcloud and Immich their own database checks.
    fn once(&self) -> Result<()> {
        self.containers_healthy()?;
        let body = self.answer()?;
        if self.name == "nextcloud" {
            self.nextcloud_works(&body)?;
        }
        if self.name == "immich" {
            self.immich_database_answers()?;
        }
        if self.rehearsal {
            let name = self.name;
            common::atomic_json(
                &self.scratch.join(format!("{name}-restore-test.json")),
                &json!({"status":"pass","database_and_files":name=="nextcloud","database_sql":name=="immich","http":true}),
            )?;
        }
        Ok(())
    }
    /// Every service of this model running and not unhealthy (a quarantined Nextcloud
    /// runs without its cron).
    fn containers_healthy(&self) -> Result<()> {
        let ids = compose(self.file, self.project, &["ps", "-q"])?;
        let mut count = 0;
        for id in ids.split_whitespace() {
            let info: Value = serde_json::from_str(&docker(&["inspect", id])?)?;
            let state = &info[0]["State"];
            if state["Running"] != true
                || state["Restarting"] == true
                || ["unhealthy", "starting"]
                    .contains(&state["Health"]["Status"].as_str().unwrap_or(""))
            {
                return Err(Error::new(
                    "Docker says one of the app's containers is not healthy yet",
                ));
            }
            count += 1;
        }
        let expected = load(self.file)?["services"]
            .as_object()
            .map_or(0, serde_json::Map::len);
        if count != expected {
            return Err(Error::new("Not all of the app's containers are running"));
        }
        Ok(())
    }
    /// The app's answer at its health address.
    fn answer(&self) -> Result<String> {
        let (port, path) = app_port(self.name)?;
        let own = format!("127.0.0.1:{port}");
        let host = (self.name == "qbittorrent").then_some(own.as_str());
        if self.rehearsal {
            // The restore test runs on an internal network with no published port:
            // asked from inside the app's own network (see restored_model).
            return curl_inside(
                &container_pid(self.file, self.project, self.service)?,
                &format!("http://{own}{path}"),
                host,
            );
        }
        let publisher = publishing_service(&load(self.file)?, self.name, self.service);
        let binding = compose(
            self.file,
            self.project,
            &["port", publisher, &port.to_string()],
        )?;
        let published = binding
            .trim()
            .strip_prefix("127.0.0.1:")
            .filter(|s| s.parse::<u16>().is_ok())
            .ok_or_else(|| {
                Error::new("NekoServer found no port on this server to check the app through")
            })?
            .to_string();
        curl_as(&format!("http://127.0.0.1:{published}{path}"), None, host)
    }
    /// Nextcloud installed, not in maintenance, migrated, and doing real database and
    /// file operations, without storing a user's password.
    fn nextcloud_works(&self, body: &str) -> Result<()> {
        let s: Value = serde_json::from_str(body)?;
        if s["installed"] != true || s["maintenance"] != false || s["needsDbUpgrade"] != false {
            return Err(Error::new("Nextcloud hasn't finished updating itself. It is in maintenance mode or still updating its database"));
        }
        // A new name each attempt, written down before the file is made. A test
        // file a cut-off attempt left behind is removed by the next one: only a
        // name on that list, and only while it still holds what NekoServer wrote
        // (its own name), never a file of the user's that merely looks alike.
        let token = format!(
            "neko-maintenance-{}-{}",
            std::process::id(),
            (common::now() * 1e6) as u128
        );
        let earlier = probe_names(self.scratch, &token)?;
        let script = probe_script(&earlier, &token);
        // Use the recorded initial administrator username instead of assuming it is admin.
        let cfg = load(&self.scratch.join("config.json"))?;
        let user = cfg["nextcloud"]["admin_user"].as_str().unwrap_or("admin");
        let script = script.replace(
            "get(\"admin\")",
            &format!("get({})", serde_json::to_string(user)?),
        );
        compose(
            self.file,
            self.project,
            &[
                "exec",
                "-T",
                "--user",
                "www-data",
                "nextcloud",
                "php",
                "-r",
                &script,
            ],
        )
        .map_err(|e| {
            Error::of(
                ErrorKind::ProbeFailed,
                &filled(PROBE_FAILED, &[("error", &e)]),
            )
            .saying(&e.to_string())
        })?;
        Ok(())
    }
    /// Immich's database answers a query.
    fn immich_database_answers(&self) -> Result<()> {
        let result = compose(
            self.file,
            self.project,
            &[
                "exec",
                "-T",
                "database",
                "sh",
                "-c",
                "psql -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -Atc 'SELECT 1'",
            ],
        )?;
        if result.trim() != "1" {
            return Err(Error::new(
                "The restored Immich database didn't pass its check",
            ));
        }
        Ok(())
    }
}

/// Seconds an app gets to answer after a maintenance run starts it ("health_wait_seconds").
fn health_wait(cfg: &Value) -> u64 {
    cfg["maintenance"]["health_wait_seconds"]
        .as_u64()
        .unwrap_or(300)
}
fn health(
    file: &Path,
    project: &str,
    name: &str,
    wait: u64,
    rehearsal: bool,
    scratch: &Path,
) -> Result<()> {
    let service = app_service(name);
    // An app without a health address is refused at once, never waited for.
    app_port(name)?;
    let probe = Probe {
        file,
        project,
        name,
        service,
        rehearsal,
        scratch,
    };
    let start = Instant::now();
    let (mut seen, mut said) = (None, false);
    loop {
        let Err(e) = probe.once() else {
            return Ok(());
        };
        let elapsed = start.elapsed().as_secs();
        // Nextcloud answers but cannot write: not a migration, so no hour's wait.
        if probe_gave_up(&e, elapsed) {
            return Err(Error::new(&probe_advice(&e, elapsed)));
        }
        if elapsed >= wait {
            let working = keep_waiting(name, elapsed, wait, rehearsal, || {
                still_working(file, project, service, &mut seen)
            });
            if !working {
                // More time helps only a container that runs and never restarted.
                let steady = container_state(file, project, service).is_some_and(|(_, s)| {
                    s["Running"] == true && s["Restarting"] != true && s["RestartCount"] == 0
                });
                return Err(not_ready(name, elapsed, &e, steady));
            }
            if !said {
                println!(
                    "{}",
                    filled(
                        "{app} is still starting after {after}. A new release may be updating its database. NekoServer waits up to {most} in total.",
                        &[
                            ("app", &app_name(name)),
                            ("after", &counted(wait / 60, &common::MINUTES, &[])),
                            ("most", &counted(
                                MIGRATION_WAIT.max(wait) / 60,
                                &common::MINUTES,
                                &[],
                            )),
                        ],
                    )
                );
                said = true;
            }
        }
        thread::sleep(Duration::from_secs(5));
    }
}
/// The Compose service that publishes the app's page: the VPN container for qBittorrent
/// in the VPN's network (it publishes nothing itself), otherwise the app's own service.
fn publishing_service<'a>(model: &Value, name: &str, service: &'a str) -> &'a str {
    if behind_vpn(name, service, &model["services"][service]) {
        vpn("service")
    } else {
        service
    }
}
/// The Compose service that is app `name` itself (Immich's server, beside its database).
fn app_service(name: &str) -> &str {
    if name == "immich" {
        "immich-server"
    } else {
        name
    }
}
/// An app that was not ready in time: with how to give it longer when its container ran
/// all along (`steady`), else that it stopped or kept restarting.
fn not_ready(name: &str, elapsed: u64, e: &Error, steady: bool) -> Error {
    let sentence = if steady {
        "{app} was not ready after {after} ({error}). If it was still updating its database, give it more time: raise \"health_wait_seconds\" under \"maintenance\" in my-config.json (up to 1800), then run setup again: sudo bash install.sh"
    } else {
        "{app} was not ready after {after} ({error}). Its container stopped or kept restarting, so this version doesn't start on your server"
    };
    Error::new(&filled(
        sentence,
        &[
            ("app", &app_name(name)),
            ("after", &counted(elapsed / 60, &common::MINUTES, &[])),
            ("error", &e),
        ],
    ))
}
fn restored_model(original: &Value, stage: &Path, data: &Path, media: &Path) -> Result<Value> {
    let mut model = original.clone();
    model
        .as_object_mut()
        .ok_or_else(|| {
            Error::new("NekoServer couldn't read the app's settings file (compose.yaml)")
        })?
        .remove("name");
    // An internal network: the restored apps (with production's settings, so their
    // webhooks and links to other apps) reach neither the home network nor the internet.
    // An internal network alone still lets them reach this PC itself (every service
    // listening on all its addresses, Samba or SSH, say) through the bridge's own
    // address: the bridge gets no address of its own (inhibit_ipv4, known to Docker
    // since 19.03), so there is nothing on this PC to reach either. No port is published; the
    // health check asks the app from inside its own network (curl_inside), which needs
    // no address on the bridge.
    model["networks"] = json!({"restore":{"internal":true,"driver_opts":{"com.docker.network.bridge.inhibit_ipv4":"true"}}});
    model.as_object_mut().unwrap().remove("volumes");
    without_vpn(&mut model);
    // Byparr keeps nothing to restore, and it asks the internet when it starts, which the
    // test's network never reaches.
    model["services"].as_object_mut().unwrap().remove("byparr");
    for (service, v) in model["services"].as_object_mut().unwrap() {
        let map = v.as_object_mut().unwrap();
        for key in [
            "container_name",
            "devices",
            "deploy",
            "networks",
            "restart",
            "labels",
            "extra_hosts",
        ] {
            map.remove(key);
        }
        map.insert("networks".into(), json!(["restore"]));
        map.insert("restart".into(), json!("no"));
        map.remove("ports");
        // Only a service that has volumes is touched: indexing a missing key would
        // insert "volumes": null, which Compose rejects ("must be a array").
        let listed = v
            .get_mut("volumes")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten();
        for volume in listed {
            if volume["type"] == "bind" {
                restored_bind(volume, stage, data, media)?;
            } else {
                // Cache volumes are intentionally recreated in the rehearsal's private namespace.
                let name = format!("cache-{service}");
                volume["source"] = json!(name);
            }
        }
        nested_mount_points(v, stage)?;
    }
    let mut volumes = serde_json::Map::new();
    for v in model["services"].as_object().unwrap().values() {
        for m in v["volumes"].as_array().into_iter().flatten() {
            if m["type"] == "volume" {
                volumes.insert(string(m, "source")?.to_string(), json!({}));
            }
        }
    }
    if !volumes.is_empty() {
        model["volumes"] = Value::Object(volumes);
    }
    Ok(model)
}
/// The restore test runs without the download VPN's container: the test's network has
/// no way out, which is all the VPN is for, and its files are no app data (they are not
/// in the snapshot). qBittorrent is then tested on the test's own network.
fn without_vpn(model: &mut Value) {
    let Some(services) = model["services"].as_object_mut() else {
        return;
    };
    if services.remove(vpn("service")).is_none() {
        return;
    }
    for v in services.values_mut() {
        if let Some(o) = v.as_object_mut() {
            if o.get("network_mode") == Some(&json!(vpn("network_mode"))) {
                o.remove("network_mode");
            }
            if let Some(after) = o.get_mut("depends_on").and_then(Value::as_object_mut) {
                after.remove(vpn("service"));
            }
        }
    }
}
/// A bind mount of the restored model led into the rehearsal's own folder (`stage`), or
/// left as it is for this PC's clock (/etc/localtime).
fn restored_bind(volume: &mut Value, stage: &Path, data: &Path, media: &Path) -> Result<()> {
    let source = Path::new(string(volume, "source")?);
    let target = if let Ok(relative) = source.strip_prefix(data) {
        stage.join("data").join(relative)
    } else if let Ok(relative) = source.strip_prefix(media) {
        stage.join("media").join(relative)
    } else if let Ok(relative) = source.strip_prefix(common::EXTRA_MOUNTS) {
        // A drive beyond the two (an app's files on a drive of their own): its
        // files are not in the snapshot, so the rehearsal gets an empty folder of
        // its own, read-only; the drive itself is never seen.
        stage.join("drives").join(relative)
    } else if source == Path::new("/etc/localtime") {
        return Ok(());
    } else {
        return Err(Error::new(
            "A folder in the restored copy points outside the restore test, so the test was stopped",
        ));
    };
    // Under the rehearsal's own folder, always: a source with ".." in it (from
    // a snapshot's settings) would lead out of it, onto this PC's own files.
    let inside = source
        .components()
        .all(|c| matches!(c, Component::RootDir | Component::Normal(_)));
    if !inside {
        return Err(Error::new(
            "A folder in the restored copy points outside the restore test, so the test was stopped",
        ));
    }
    if !target.exists() {
        common::directory(&target, 0o755)?;
        volume["read_only"] = json!(true);
    }
    volume["source"] = json!(target);
    Ok(())
}
/// The folder of each bind mounted inside another (qBittorrent's music downloads inside
/// its downloads) made in the outer one's folder in the test copy: Docker cannot make it
/// there itself when the outer one is an empty stand-in mounted read-only.
fn nested_mount_points(service: &Value, stage: &Path) -> Result<()> {
    let binds: Vec<(&str, &str)> = service["volumes"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|v| v["type"] == "bind")
        .filter_map(|v| Some((v["source"].as_str()?, v["target"].as_str()?)))
        .collect();
    for (source, target) in &binds {
        for (_, inner) in &binds {
            let Ok(within) = Path::new(inner).strip_prefix(target) else {
                continue;
            };
            if Path::new(source).starts_with(stage) && !within.as_os_str().is_empty() {
                common::directory(&Path::new(source).join(within), 0o755)?;
            }
        }
    }
    Ok(())
}
/// The Nextcloud test files of this run so far (in the snapshot folder), with `token`
/// added before its file is made; returns the earlier ones.
fn probe_names(scratch: &Path, token: &str) -> Result<Vec<String>> {
    let path = scratch.join("nextcloud-probes.json");
    let mut names: Vec<String> = common::json(&path, 64000)["names"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|v| v.as_str())
        .filter(|n| probe_name(n))
        .map(str::to_string)
        .collect();
    let earlier = names.clone();
    names.push(token.to_string());
    let keep = names.len().saturating_sub(50);
    common::atomic_json(&path, &json!({"names": names[keep..]}))?;
    Ok(earlier)
}
fn probe_name(name: &str) -> bool {
    name.strip_prefix("neko-maintenance-").is_some_and(|rest| {
        !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit() || b == b'-')
    })
}
/// The PHP that writes, reads back and removes one test file in the administrator's
/// files (the trash paused), after removing this run's earlier test files that are still
/// exactly what NekoServer wrote. It reaches Nextcloud through `\OCP\Server::get()`, the
/// public way (Nextcloud 25 and later; 35 no longer has `\OC::$server->getUserManager()`).
fn probe_script(earlier: &[String], token: &str) -> String {
    let list = earlier
        .iter()
        .filter(|n| probe_name(n))
        .map(|n| format!("'{n}'"))
        .collect::<Vec<_>>()
        .join(",");
    format!("require '/var/www/html/lib/base.php'; $u=\\OCP\\Server::get(\\OCP\\IUserManager::class)->get(\"admin\"); if(!$u){{exit(3);}} $root=\\OCP\\Server::get(\\OCP\\Files\\IRootFolder::class)->getUserFolder($u->getUID()); $t=null; try{{$t=\\OCP\\Server::get(\\OCA\\Files_Trashbin\\Trash\\ITrashManager::class); $t->pauseTrash();}}catch(\\Throwable $e){{$t=null;}} foreach([{list}] as $old){{if($root->nodeExists($old)){{$o=$root->get($old); if($o instanceof \\OCP\\Files\\File && $o->getContent()===$old){{$o->delete();}}}}}} $n='{token}'; if($root->nodeExists($n)){{exit(4);}} $f=$root->newFile($n); $f->putContent('{token}'); if($f->getContent()!=='{token}'){{exit(5);}} $f->delete(); if($t){{$t->resumeTrash();}}")
}
/// For the apps whose user data (photos, Nextcloud files) the monthly snapshot leaves
/// out: a table that proves their restored database is the real one.
fn database_only_table(name: &str) -> Option<&'static str> {
    match name {
        "immich" => Some("asset"),
        "nextcloud" => Some("oc_filecache"),
        _ => None,
    }
}
fn database_probe(
    file: &Path,
    project: &str,
    name: &str,
    table: &str,
    wait: u64,
    report: &Path,
) -> Result<()> {
    // Immich v2 calls the table "asset"; v1 called it "assets".
    let query = format!(
        "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name IN ('{table}','{table}s')"
    );
    let command = format!("psql -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -Atc \"{query}\"");
    let start = Instant::now();
    loop {
        let attempt = compose(
            file,
            project,
            &["exec", "-T", "database", "sh", "-c", &command],
        )
        .and_then(|out| {
            if out.trim().parse::<u32>().unwrap_or(0) >= 1 {
                Ok(())
            } else {
                Err(Error::new(
                    "The restored database doesn't hold the app's tables",
                ))
            }
        });
        if attempt.is_ok() {
            return common::atomic_json(
                &report.join(format!("{name}-restore-test.json")),
                &json!({"status":"pass","database_sql":true,"table":table,"http":false,"files":"not in monthly snapshot; weekly add-only copies"}),
            );
        }
        if start.elapsed() >= Duration::from_secs(wait) {
            return attempt;
        }
        thread::sleep(Duration::from_secs(5));
    }
}
/// Restore the snapshot into throwaway containers and prove it works. The unpacked test
/// copy is removed whatever the result, so a failed test never leaves a second copy of
/// the apps' data on the HDD.
fn rehearsal(snapshot: &Path, cfg: &Value, models: &Value, report: &Path) -> Result<()> {
    let stage = snapshot.join("restore-test");
    let result = rehearse(snapshot, &stage, cfg, models, report);
    let tidy = if stage.exists() {
        fs::remove_dir_all(common::safe(&stage)?).map_err(Error::from)
    } else {
        Ok(())
    };
    result.and(tidy)
}
fn rehearse(
    snapshot: &Path,
    stage: &Path,
    cfg: &Value,
    models: &Value,
    report: &Path,
) -> Result<()> {
    extract(snapshot, stage, &["data", "media"])?;
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    for (name, original) in models.as_object().unwrap() {
        let clone = restored_model(original, stage, data, media)?;
        let file = report.join(format!("{name}-rehearsal.json"));
        common::atomic_json(&file, &clone)?;
        let project = format!("neko-rehearsal-{name}");
        // Record cleanup before creating any containers so interruption recovery can remove only these projects.
        let mut journal = load(Path::new(*JOURNAL))?;
        journal["rehearsals"]
            .as_array_mut()
            .unwrap()
            .push(json!({"file":file,"project":project}));
        common::atomic_json(Path::new(*JOURNAL), &journal)?;
        let wait = health_wait(cfg);
        // The snapshot holds the database of Immich and Nextcloud but not their photos or
        // files, so the full app cannot start from it: the restored database is proved.
        let table = database_only_table(name);
        let only: &[&str] = if table.is_some() { &["database"] } else { &[] };
        let result = compose(
            &file,
            &project,
            &[&["up", "-d", "--pull", "never"], only].concat(),
        )
        .map_err(docker_refused)
        .and_then(|_| match table {
            Some(table) => database_probe(&file, &project, name, table, wait, report),
            None => health(&file, &project, name, wait, true, report),
        });
        let down = compose(&file, &project, &["down", "--volumes", "--remove-orphans"]);
        result.and(down).map_err(|e| {
            Error::new(&filled(
                "The restore test of {app} failed: {error}",
                &[("app", &app_name(name)), ("error", &e)],
            ))
        })?;
    }
    Ok(())
}
/// Why Docker could not start a restore test's containers: the end of its last line, which
/// names what failed (its start is the same for every failure, "Error response from daemon:
/// failed to create task for container..."), so it is the end that is kept. Docker cut off
/// at its time limit wrote nothing of this run, so its own error stands then.
fn docker_refused(e: Error) -> Error {
    if !e.is(ErrorKind::ProgramFailed) {
        return e;
    }
    let said = common::last_errors();
    let line = said
        .lines()
        .map(str::trim)
        .rfind(|l| !l.is_empty())
        .unwrap_or("");
    let cut = line.chars().count().saturating_sub(160);
    let end: String = line.chars().skip(cut).collect();
    let mark = if cut > 0 { "…" } else { "" };
    Error::new(&filled(
        "Docker couldn't start it ({error})",
        &[("error", &Given(format!("{mark}{}", common::sanitize(&end))))],
    ))
}
/// What a restore test cut off part-way left behind (a power cut, a restart): its test
/// containers and its unpacked copy of the app data under the snapshot, which would
/// otherwise take a second copy's space on the HDD for months. Best effort: a test
/// container Docker can't remove now never keeps the real apps from being started;
/// what is left is said, and the next run tries again.
fn tidy_restore_test(journal: &Value, snapshot: &Path) {
    for r in journal["rehearsals"]
        .as_array()
        .cloned()
        .unwrap_or_default()
    {
        let (Some(file), Some(project)) = (r["file"].as_str(), r["project"].as_str()) else {
            continue;
        };
        if let Err(e) = compose(
            Path::new(file),
            project,
            &["down", "--volumes", "--remove-orphans"],
        ) {
            println!("{}", filled(
                "NekoServer couldn't remove the restore test's containers ({project}) now: {error}. The apps are started anyway.",
                &[("project", &Technical(project)), ("error", &e)],
            ));
        }
    }
    let stage = snapshot.join("restore-test");
    if stage.exists() {
        if let Err(e) =
            common::safe(&stage).and_then(|s| fs::remove_dir_all(s).map_err(Error::from))
        {
            println!("{}", filled(
                "NekoServer couldn't delete the restore test's unpacked copy at {folder}: {error}",
                &[("folder", &Technical(stage.display())), ("error", &e)],
            ));
        }
    }
}
/// The old apps' images (by ID) put back from the snapshot's images.tar when Docker no
/// longer has one (`docker image prune -a`, a reset Docker store): the old apps start
/// with `--pull never`, and without its image a rolled-back app would stay stopped.
fn restore_images(
    models: &Value,
    snapshot: &Path,
    present: &dyn Fn(&str) -> bool,
    load: &dyn Fn(&str) -> Result<()>,
) -> Result<()> {
    let wanted: Vec<String> = models
        .as_object()
        .into_iter()
        .flat_map(|m| m.values())
        .flat_map(|m| {
            m["services"]
                .as_object()
                .into_iter()
                .flat_map(|s| s.values())
        })
        .filter_map(|v| v["image"].as_str().map(str::to_string))
        .collect();
    let missing: Vec<&String> = wanted.iter().filter(|id| !present(id)).collect();
    if missing.is_empty() {
        return Ok(());
    }
    let archive = snapshot.join("images.tar");
    if !archive.is_file() {
        return Err(Error::new(&filled(
            "Docker no longer has the previous versions of the apps ({images}), and this snapshot holds no saved copy of them (images.tar). NekoServer can't start them again on its own",
            &[("images", &Technical(listed(&missing, How::Plain)))],
        )));
    }
    println!("{}", counted(
        missing.len(),
        &Forms::new(
            "Docker no longer has {count} previous app version. Loading it from the snapshot.",
            "Docker no longer has {count} previous app versions. Loading them from the snapshot.",
        ),
        &[],
    ));
    load(&archive.to_string_lossy())?;
    if let Some(still) = wanted.iter().find(|id| !present(id)) {
        return Err(Error::new(&filled(
            "The snapshot's saved copy of the apps (images.tar) doesn't hold the previous version {image}",
            &[("image", &Technical(still))],
        )));
    }
    Ok(())
}
fn save_journal(value: &Value) -> Result<()> {
    common::atomic_json(Path::new(*JOURNAL), value)
}
/// A journal this program can finish: the same journal format, for the same drives and
/// folders. Any release may finish it, not only the one that started it, so a fix to
/// the way back can reach a server whose earlier way back failed.
/// Not one written by a newer release (its phases may mean something this one does not
/// know, after a downgrade), and only phases this release knows how to finish.
fn resumable(journal: &Value, cfg: &Value) -> bool {
    journal["format"] == "neko-maintenance-resume-v1"
        && journal["storage"] == cfg["storage"]
        && journal["data_mount"] == cfg["data_mount"]
        && journal["media_mount"] == cfg["media_mount"]
        && journal["version"]
            .as_str()
            .and_then(crate::updates::release_rank)
            .is_some_and(|v| Some(v) <= crate::updates::release_rank(VERSION))
        && journal["phase"].as_str().is_some_and(|p| {
            [
                "snapshot",
                "backed_up",
                "updating",
                "restoring",
                "committed",
            ]
            .contains(&p)
        })
}
/// A committed run finished by resume: its record that the update went in (result.json,
/// when it was cut off before writing it), and the version noted installed, so the
/// update night does not install it again. Best effort: the update stands either way.
fn finish_committed(journal: &Value, snapshot: &Path, data: &Path) {
    let result = snapshot.join("result.json");
    if !result.exists() {
        let audit = journal["kind"] == "audit";
        let _ = common::atomic_json(
            &result,
            &json!({"status":"pass","updated_at":common::now(),"restore_test":if audit {"pass"} else {"not_run"},"snapshot":"hdd","finished_by":"resume"}),
        );
    }
    if let (Some(app), Some(sig)) = (
        journal["candidate"]["app"].as_str(),
        journal["candidate"]["sig"].as_str(),
    ) {
        if let Err(e) = crate::updates::installed(data, app, sig) {
            println!("{}", filled(
                "{app} is installed, but NekoServer couldn't save a note of it ({error}). The next check for app updates notes it.",
                &[("app", &app_name(app)), ("error", &e)],
            ));
        }
    }
}
/// The update stands: finish opening the apps up, never roll back.
fn resume_committed(cfg: &Value, journal: &Value, snapshot: &Path) -> Result<()> {
    let names: Vec<String> = journal["models"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect();
    let wait = health_wait(cfg);
    open_up(
        &names,
        snapshot,
        &|file, name| live(file, name),
        &|file, name| health(file, &format!("neko-{name}"), name, wait, false, snapshot),
    )?;
    finish_committed(journal, snapshot, Path::new(string(cfg, "data_mount")?));
    fs::remove_file(*JOURNAL)?;
    fs::File::open(Path::new(*JOURNAL).parent().unwrap())?.sync_all()?;
    scrub_all(Path::new(string(cfg, "media_mount")?));
    clear_work(Path::new(string(cfg, "data_mount")?));
    Ok(())
}
/// Every app of the run stopped (each stop finished), from its old model.
fn stop_every_app(journal: &Value, snapshot: &Path) -> Result<()> {
    for (name, _) in journal["models"].as_object().unwrap() {
        let file = snapshot.join(format!("{name}-old.json"));
        compose(&file, &format!("neko-{name}"), &["stop", "--timeout", "60"])?;
    }
    Ok(())
}
/// The snapshot unpacked for the rollback: its app data onto the SSD's stage (checked
/// against the archive), its media paths onto the HDD's when it has any.
fn unpack_rollback(
    cfg: &Value,
    journal: &mut Value,
    snapshot: &Path,
    snapshot_manifest: &Value,
) -> Result<()> {
    // The app data is unpacked straight onto the SSD below; the HDD stage only
    // ever serves media paths, so it is unpacked only when the snapshot has any.
    let has_media = snapshot_manifest["paths"]["media"]
        .as_array()
        .is_some_and(|paths| !paths.is_empty());
    if has_media {
        extract(snapshot, &snapshot.join("rollback-stage"), &["media"])?;
    }
    let ssd_stage = Path::new(string(cfg, "data_mount")?)
        .join("backups")
        .join(format!("rollback-{}", string(journal, "run")?));
    common::directory(&ssd_stage, 0o700)?;
    checked(
        &[
            "tar",
            "--extract",
            "--file",
            &snapshot.join("data.tar").to_string_lossy(),
            "--acls",
            "--xattrs",
            "--numeric-owner",
            "--same-owner",
            "-C",
            &ssd_stage.to_string_lossy(),
        ],
        21600,
    )?;
    checked(
        &[
            "tar",
            "--compare",
            "--file",
            &snapshot.join("data.tar").to_string_lossy(),
            "-C",
            &ssd_stage.to_string_lossy(),
        ],
        21600,
    )?;
    restore_sealed_copy(journal, Path::new(string(cfg, "data_mount")?), &ssd_stage)?;
    journal["phase"] = json!("restoring");
    journal["restored"] = json!([]);
    save_journal(journal)
}
/// Every path the rollback may restore put back from its stage, each noted in the
/// journal once it is back (a resumed rollback skips those).
fn put_back_all(
    cfg: &Value,
    journal: &mut Value,
    snapshot: &Path,
    snapshot_manifest: &Value,
) -> Result<()> {
    let apps: Vec<String> = journal["models"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect();
    let allowed = rollback_paths(&apps, snapshot_manifest);
    for (kind, root, paths) in [
        ("data", Path::new(string(cfg, "data_mount")?), allowed.0),
        ("media", Path::new(string(cfg, "media_mount")?), allowed.1),
    ] {
        for relative in paths {
            let key = format!("{kind}/{relative}");
            if journal["restored"]
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v == &key)
            {
                continue;
            }
            let run = string(journal, "run")?.to_string();
            let stage = if kind == "data" {
                root.join("backups").join(format!("rollback-{run}"))
            } else {
                snapshot.join("rollback-stage/media")
            };
            let base = if kind == "data" {
                placed_base(cfg, &relative)?
            } else {
                None
            };
            put_back(root, &stage, &relative, &run, base.as_deref(), &remount)?;
            journal["restored"].as_array_mut().unwrap().push(json!(key));
            save_journal(journal)?;
        }
    }
    Ok(())
}
fn resume(cfgpath: &Path, cfg: &Value) -> Result<()> {
    resume_unwell(cfgpath, cfg).map(|_| ())
}
/// `resume`, saying which app a cut-off or failed monthly check left not healthy: its
/// record is closed all the same (nothing was installed), but the run is no success.
fn resume_unwell(cfgpath: &Path, cfg: &Value) -> Result<Option<String>> {
    parts::put_back(cfg, &common::mount_path(string(cfg, "data_mount")?)?);
    if !Path::new(*JOURNAL).exists() {
        return Ok(None);
    }
    private(Path::new(*JOURNAL))?;
    let mut journal = load(Path::new(*JOURNAL))?;
    if !resumable(&journal, cfg) {
        return Err(Error::new("NekoServer's record of the unfinished update doesn't match this server's settings, so NekoServer can't finish the update on its own"));
    }
    mounts(cfgpath, cfg, false)?;
    let snapshot = PathBuf::from(string(&journal, "snapshot")?);
    tidy_restore_test(&journal, &snapshot);
    let phase = string(&journal, "phase")?.to_string();
    if phase == "committed" {
        return resume_committed(cfg, &journal, &snapshot).map(|_| None);
    }
    // The monthly check installs nothing: its apps' data is as the snapshot has it, apart
    // from what they wrote since they started again. Putting the snapshot back would lose
    // that and stop every app on each hourly retry, so its apps are only started again
    // and looked at.
    let audit = journal["kind"] == "audit";
    if ["updating", "restoring"].contains(&phase.as_str()) && !audit {
        roll_back(cfg, &mut journal, &snapshot, &phase)?;
    }
    if phase == "snapshot" {
        // Cut off while the apps were being stopped: a stop Docker is still finishing
        // would end after the start below and leave that app stopped (Docker does not
        // restart an app it was asked to stop). Each stop finishes first.
        stop_every_app(&journal, &snapshot)?;
    }
    let mut unwell = None;
    if let Err(e) = start_old_apps(cfg, &journal, &snapshot) {
        if !audit {
            return Err(e);
        }
        // Nothing was installed, so an app slow to be healthy is no reason to hold every
        // backup, update and setup back: said, and the record closed.
        println!("{}", filled(
            "Every app was started again, but one is not working: {error}. This run changed no app. Look at that app on the dashboard.",
            &[("error", &e)],
        ));
        unwell = Some(e.to_string());
    }
    if phase != "snapshot" && phase != "backed_up" {
        remove_spent_stages(cfg, &journal, &snapshot)?;
    }
    fs::remove_file(*JOURNAL)?;
    fs::File::open(Path::new(*JOURNAL).parent().unwrap())?.sync_all()?;
    scrub_all(Path::new(string(cfg, "media_mount")?));
    clear_work(Path::new(string(cfg, "data_mount")?));
    Ok(unwell)
}
/// An update cut off while it was `phase` ("updating" or "restoring") undone: every app
/// stopped, its old data put back from the snapshot, its old settings written again.
fn roll_back(cfg: &Value, journal: &mut Value, snapshot: &Path, phase: &str) -> Result<()> {
    let snapshot_manifest = verify(snapshot)?;
    stop_every_app(journal, snapshot)?;
    if phase == "updating" {
        unpack_rollback(cfg, journal, snapshot, &snapshot_manifest)?;
    }
    put_back_all(cfg, journal, snapshot, &snapshot_manifest)?;
    for (name, model) in journal["models"].as_object().unwrap() {
        write_override(cfg, name, model)?;
    }
    Ok(())
}
/// The apps started again on their old images, each checked healthy, also after a run cut
/// off while it stopped them: an app killed while it stopped may not come up.
fn start_old_apps(cfg: &Value, journal: &Value, snapshot: &Path) -> Result<()> {
    restore_images(
        &journal["models"],
        snapshot,
        &|id| docker(&["image", "inspect", id]).is_ok(),
        // The way back: a size that cannot be read gets the longest limit.
        &|archive| {
            let bytes = fs::metadata(archive).map_or(u64::MAX, |m| m.len());
            docker_within(&["load", "--input", archive], images_limit(bytes)).map(drop)
        },
    )?;
    let apps = journal["models"].as_object().unwrap();
    // Every app is started, and every one looked at, before a failure is said: stopping at
    // the first would leave the apps after it (in name order) stopped until the next try.
    let mut failed = vec![];
    for (name, _) in apps {
        let file = snapshot.join(format!("{name}-old.json"));
        if let Err(e) = compose(
            &file,
            &format!("neko-{name}"),
            &["up", "-d", "--pull", "never"],
        ) {
            failed.push(filled(
                "{app} couldn't be started: {error}",
                &[("app", &app_name(name)), ("error", &e)],
            ));
        }
    }
    for (name, _) in apps {
        let file = snapshot.join(format!("{name}-old.json"));
        if let Err(e) = health(
            &file,
            &format!("neko-{name}"),
            name,
            health_wait(cfg),
            false,
            snapshot,
        ) {
            failed.push(e.to_string());
        }
    }
    match failed.is_empty() {
        true => Ok(()),
        false => Err(Error::new(&sentences(&failed))),
    }
}
/// Rolled back and healthy: the stages the old data came from are spent, also the stage
/// of an app installed on another drive, on that drive.
fn remove_spent_stages(cfg: &Value, journal: &Value, snapshot: &Path) -> Result<()> {
    let rollback = format!("rollback-{}", string(journal, "run")?);
    let stage = Path::new(string(cfg, "data_mount")?)
        .join("backups")
        .join(&rollback);
    let mut spent = vec![snapshot.join("rollback-stage"), stage];
    for (name, _) in journal["models"].as_object().unwrap() {
        if let Some(base) = common::installed_base(cfg, name)? {
            spent.push(base.join(&rollback));
        }
    }
    for spent in spent {
        if spent.exists() {
            fs::remove_dir_all(common::safe(&spent)?)?;
        }
    }
    Ok(())
}
/// For the settings folder of an app installed on another drive: the folder
/// on that drive that holds it (<drive>/nekoserver). Its usual place is a mount of
/// <drive>/nekoserver/appdata/<app> and cannot be renamed; on the drive itself it can.
/// None for every other path: those are put back on the app drive as always.
fn placed_base(cfg: &Value, relative: &str) -> Result<Option<PathBuf>> {
    match relative.strip_prefix("appdata/") {
        Some(app) if !app.contains('/') => common::installed_base(cfg, app),
        _ => Ok(None),
    }
}
/// The snapshot's copy of such an app's settings is unpacked on the app drive with the
/// rest; a rename cannot cross drives, so it is copied to the app's own drive first
/// (`on_drive`), whole or not at all: under another name until the copy is complete.
fn stage_on_drive(unpacked: &Path, on_drive: &Path) -> Result<()> {
    if on_drive.exists() || !unpacked.exists() {
        return Ok(()); // copied already (a rollback cut off and run again), or put back
    }
    let parent = on_drive.parent().ok_or_else(|| {
        Error::new("A folder the update saved so it can be undone has no parent folder")
    })?;
    common::directory(parent, 0o700)?;
    let partial = on_drive.with_file_name(format!(
        "{}.partial",
        on_drive.file_name().unwrap().to_string_lossy()
    ));
    if partial.exists() {
        fs::remove_dir_all(common::safe(&partial)?)?;
    }
    checked(
        &[
            "cp",
            "--archive",
            "--",
            &unpacked.to_string_lossy(),
            &partial.to_string_lossy(),
        ],
        21600,
    )?;
    fs::rename(&partial, on_drive)?;
    fs::File::open(parent)?.sync_all()?;
    fs::remove_dir_all(common::safe(unpacked)?)?;
    Ok(())
}
/// The app's usual place shows the folder now at `home` on its drive: after a rollback
/// swapped that folder, the mount still shows the one set aside until it is made again.
fn remount(place: &Path, home: &Path) -> Result<()> {
    if common::same_folder(place, home) {
        return Ok(());
    }
    let at = place.to_string_lossy();
    if common::command(&["mountpoint", "-q", &at], 30)?.0 == 0 {
        checked(&["umount", &at], 300)?;
    }
    checked(&["mount", &at], 300)?;
    if !common::same_folder(place, home) {
        return Err(Error::new(
            "The update was undone, but the app's settings folder is not the one on its drive",
        ));
    }
    Ok(())
}
/// One path of a rollback put back: the failed update's copy is set aside beside it
/// (`<name>.neko-failed-<run>`) and the snapshot's copy takes its place, each by a
/// rename, so a rollback cut off half-way finds one or the other and goes on.
/// `base`: for an app installed on another drive, the folder there that holds its
/// settings (placed_base); the two renames are then made on that drive, and `remount`
/// shows the folder put back at the app's usual place.
fn put_back(
    root: &Path,
    stage: &Path,
    relative: &str,
    run: &str,
    base: Option<&Path>,
    remount: &dyn Fn(&Path, &Path) -> Result<()>,
) -> Result<()> {
    let unpacked = common::safe(&stage.join(relative))?;
    let (live, source) = match base {
        Some(base) => {
            let on_drive = base.join(format!("rollback-{run}")).join(relative);
            stage_on_drive(&unpacked, &on_drive)?;
            (
                common::safe(&base.join(relative))?,
                common::safe(&on_drive)?,
            )
        }
        None => (common::safe(&root.join(relative))?, unpacked),
    };
    let quarantine = live.with_file_name(format!(
        "{}.neko-failed-{run}",
        live.file_name().unwrap().to_string_lossy()
    ));
    if source.exists() {
        if live.exists() && !quarantine.exists() {
            fs::rename(&live, &quarantine)?;
            fs::File::open(live.parent().unwrap())?.sync_all()?;
        }
        if live.exists() {
            return Err(Error::new("NekoServer can't undo the update: something is already in the place where the previous copy must go back"));
        }
        fs::rename(&source, &live)?;
        fs::File::open(live.parent().unwrap())?.sync_all()?;
    } else if !live.exists() || !quarantine.exists() {
        return Err(Error::new(
            "NekoServer can't undo the update: part of what it saved for this is missing",
        ));
    }
    if base.is_some() {
        remount(&root.join(relative), &live)?;
    }
    Ok(())
}
/// Environment names that carry a password or secret.
fn secret_name(name: &str) -> bool {
    let upper = name.to_ascii_uppercase();
    ["PASSWORD", "SECRET", "TOKEN", "PASS", "KEY"]
        .iter()
        .any(|w| upper.contains(w))
}
const REMOVED: &str = "<removed: stored in the encrypted password archive>";
/// Blank password values in a saved app definition (Compose `environment` maps or
/// `NAME=value` lists), leaving everything else.
fn redact(value: &mut Value) {
    match value {
        Value::Object(map) => {
            for (key, item) in map.iter_mut() {
                if key == "environment" {
                    redact_environment(item);
                } else {
                    redact(item);
                }
            }
        }
        Value::Array(items) => items.iter_mut().for_each(redact),
        _ => {}
    }
}
fn redact_environment(env: &mut Value) {
    match env {
        Value::Object(map) => {
            for (key, item) in map.iter_mut() {
                if secret_name(key) && item.is_string() {
                    *item = json!(REMOVED);
                }
            }
        }
        Value::Array(items) => {
            for item in items.iter_mut() {
                let name = item
                    .as_str()
                    .and_then(|s| s.split_once('='))
                    .map(|(k, _)| k.to_string());
                if let Some(name) = name.filter(|k| secret_name(k)) {
                    *item = json!(format!("{name}={REMOVED}"));
                }
            }
        }
        _ => {}
    }
}
/// Once an update (or its rollback) is over, the saved app definitions in a monthly
/// snapshot no longer need their resolved passwords: blank them so the snapshot holds
/// passwords only inside the encrypted archive. Not used while a rollback may need them.
fn scrub_snapshot(snapshot: &Path) -> Result<()> {
    // A snapshot may still hold the Immich candidate settings (database password
    // included); the update is over, so they are not needed.
    let candidate_env = snapshot.join("immich-candidate/.env");
    if fs::symlink_metadata(&candidate_env).is_ok_and(|m| m.is_file()) {
        fs::remove_file(&candidate_env)?;
    }
    for entry in fs::read_dir(common::safe(snapshot)?)? {
        let path = entry?.path();
        let name = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        let model = name.ends_with("-old.json")
            || name.ends_with("-new.json")
            || name.ends_with("-quarantine.json")
            || name.ends_with("-rehearsal.json")
            || name == "result.json";
        if !model || !fs::symlink_metadata(&path)?.is_file() {
            continue;
        }
        let mut value = common::json_from(&path, 50_000_000)?;
        let before = value.clone();
        redact(&mut value);
        if value != before {
            common::atomic_json(&path, &value)?;
        }
    }
    Ok(())
}
/// Whether the unfinished run's journal (`active`) needs the snapshot folder `run`.
fn journal_names(active: Option<&Value>, run: &str) -> bool {
    active.is_some_and(|j| {
        j["snapshot"]
            .as_str()
            .is_some_and(|s| Path::new(s).file_name().is_some_and(|f| f == run))
    })
}
/// Scrub every monthly snapshot no unfinished update still depends on (snapshots made by
/// older releases may still hold resolved passwords). Best effort: never fails a finished
/// update.
fn scrub_all(media: &Path) {
    for folder in [MONTHLY_FOLDER, UPDATE_FOLDER] {
        scrub_folder(&media.join(folder));
    }
}
fn scrub_folder(hdd: &Path) {
    let active = load(Path::new(*JOURNAL)).ok();
    for run in runs_in(hdd).unwrap_or_default() {
        let in_use = journal_names(active.as_ref(), &run);
        if !in_use {
            if let Err(e) = scrub_snapshot(&hdd.join(&run)) {
                println!("{}", filled(
                    "NekoServer couldn't remove saved passwords from the settings copies in the monthly snapshot {run}: {error}",
                    &[("run", &Technical(run)), ("error", &e)],
                ));
            }
        }
    }
}
/// A run can fail before its recovery journal exists (an app's settings or a health
/// check before the snapshot), with its saved definitions, passwords included, already
/// written. Nothing will roll it back, so they are blanked now; a run a journal still
/// needs is left alone (scrub_all and clear_work skip it).
fn tidy_after_failure(cfg: &Value) {
    if let Ok(media) = string(cfg, "media_mount") {
        scrub_all(Path::new(media));
        remove_unarchived(Path::new(media));
    }
    if let Ok(data) = string(cfg, "data_mount") {
        clear_work(Path::new(data));
    }
}
/// What a snapshot folder holds once anything was archived into it.
const ARCHIVED: [&str; 6] = [
    "data.tar",
    "media.tar",
    "images.tar",
    "manifest.json",
    "restore-tests.json",
    "result.json",
];
/// Monthly run folders that never got as far as archiving anything (the night ran out
/// before the apps were stopped, a download failed): only the apps' saved settings are
/// in them. They are removed, so they don't pile up month after month and aren't listed
/// as unfinished snapshots taking space. A folder a journal still needs, or one the
/// worker did not make (not private), stays.
fn remove_unarchived(media: &Path) {
    for folder in [MONTHLY_FOLDER, UPDATE_FOLDER] {
        remove_unarchived_in(&media.join(folder));
    }
}
fn remove_unarchived_in(hdd: &Path) {
    let active = load(Path::new(*JOURNAL)).ok();
    for run in runs_in(hdd).unwrap_or_default() {
        let in_use = journal_names(active.as_ref(), &run);
        let folder = hdd.join(&run);
        if in_use
            || ARCHIVED
                .iter()
                .any(|name| fs::symlink_metadata(folder.join(name)).is_ok())
        {
            continue;
        }
        if let Err(e) = remove_run(&folder) {
            println!(
                "{}",
                filled(
                    "NekoServer couldn't delete the empty snapshot folder {run}: {error}",
                    &[("run", &Technical(run)), ("error", &e)]
                )
            );
        }
    }
}
/// What a `docker image save` stopped part-way left in this run's own folder `snapshot`
/// (the docker client writes to `.tmp-images.tar<random>` and renames it when done): GBs
/// nothing reads.
fn remove_partial_save(snapshot: &Path) {
    for entry in fs::read_dir(snapshot).into_iter().flatten().flatten() {
        if entry
            .file_name()
            .to_string_lossy()
            .starts_with(".tmp-images.tar")
        {
            let _ = fs::remove_file(entry.path());
        }
    }
}
/// A failed or cut-off monthly check's own run folder (its `journal` names it), once its
/// apps run again: when it never got its manifest, nothing can ever be restored from it,
/// and the data and images archived so far (7.4 GB in the soak test) would stay on the
/// media drive for weeks, until newer snapshots pushed it out. Only the folder this run
/// made is removed: the journal names it, it is in the monthly folder on `media`, and its
/// name is the run's own id.
fn remove_unrestorable(journal: &Value, media: &Path) {
    let (Some(run), Some(snapshot)) = (journal["run"].as_str(), journal["snapshot"].as_str())
    else {
        return;
    };
    let snapshot = Path::new(snapshot);
    if journal["kind"] != "audit"
        || snapshot != media.join(MONTHLY_FOLDER).join(run)
        || fs::symlink_metadata(snapshot.join("manifest.json")).is_ok()
        || !snapshot.is_dir()
    {
        return;
    }
    match remove_run(snapshot) {
        Ok(()) => println!("{}", filled(
            "NekoServer deleted the monthly snapshot {run}: it stopped half way, so nothing could be restored from it.",
            &[("run", &Technical(run))],
        )),
        Err(e) => println!("{}", filled(
            "NekoServer couldn't delete the unfinished monthly snapshot {run}: {error}",
            &[("run", &Technical(run)), ("error", &e)],
        )),
    }
}
fn write_override(cfg: &Value, name: &str, model: &Value) -> Result<()> {
    write_pins(Path::new(string(cfg, "data_mount")?), name, model)
}
/// The image IDs `model` runs, saved where setup and every `docker compose up` read them
/// (compose/<app>/maintenance-images.json), so they start exactly those images.
fn write_pins(data: &Path, name: &str, model: &Value) -> Result<()> {
    let services = model["services"]
        .as_object()
        .ok_or_else(|| {
            Error::new("NekoServer couldn't read the app's settings file (compose.yaml)")
        })?
        .iter()
        .map(|(k, v)| (k.clone(), json!({"image":v["image"]})))
        .collect::<serde_json::Map<_, _>>();
    common::atomic_json(
        &data
            .join("compose")
            .join(name)
            .join("maintenance-images.json"),
        &json!({"services":services}),
    )
}
/// Before the first download: each app not pinned yet (no update has gone in for it) is
/// pinned to the images it runs now, by image ID. A download moves the app's tag
/// (jellyfin:latest) to the new image; without the pin, or with a pin by tag, the next
/// `sudo bash install.sh` would start that image, untested and with no snapshot to go
/// back to. An existing pin by tag is made again, by ID, from what the app's containers
/// run. Returns the apps pinned now.
fn pin_unpinned(data: &Path, names: &[String], models: &Value) -> Result<Vec<String>> {
    pin_unpinned_with(data, names, models, &|name, model| {
        containers(name, model).map(drop)
    })
}
fn pin_unpinned_with(
    data: &Path,
    names: &[String],
    models: &Value,
    running: &dyn Fn(&str, &mut Value) -> Result<()>,
) -> Result<Vec<String>> {
    let mut pinned = vec![];
    for name in names {
        if pinned_by_id(data, name, &models[name.as_str()]) {
            continue;
        }
        // What the containers run now (the image IDs), never the tags the settings name.
        let mut model = models[name.as_str()].clone();
        match running(name, &mut model) {
            Ok(()) if model_images_all_ids(&model) => {
                write_pins(data, name, &model)?;
                pinned.push(name.clone());
            }
            Ok(()) | Err(_) => println!("{}", filled(
                "{app} is not running as NekoServer set it up, so its current version was not noted. NekoServer checks for its updates again once it runs.",
                &[("app", &app_name(name))],
            )),
        }
    }
    Ok(pinned)
}
/// The app's pins (maintenance-images.json) name each image by ID, for every service of
/// its `model` now: a service added since (the download VPN's container beside
/// qBittorrent) runs its image by tag until it is pinned too.
fn pinned_by_id(data: &Path, name: &str, model: &Value) -> bool {
    let pins = data
        .join("compose")
        .join(name)
        .join("maintenance-images.json");
    let pins = common::json(&pins, 64_000);
    model_images_all_ids(&pins)
        && model["services"]
            .as_object()
            .into_iter()
            .flatten()
            .all(|(service, _)| pins["services"].get(service).is_some())
}
/// Every service of the model names its image by ID ("sha256:…").
fn model_images_all_ids(model: &Value) -> bool {
    model["services"].as_object().is_some_and(|services| {
        !services.is_empty()
            && services
                .values()
                .all(|v| image_id(v["image"].as_str().unwrap_or("")))
    })
}
fn source_model(folder: &Path, name: &str) -> Result<Value> {
    let manifest = folder.join("compose.yaml");
    let file = manifest.to_string_lossy();
    let project = format!("neko-{name}");
    let env = folder.join(".env");
    let env_name = env.to_string_lossy();
    let mut args = vec!["compose", "-p", &project, "-f", &file];
    if env.exists() {
        private(&env)?;
        args.extend(["--env-file", &env_name]);
    }
    let hardware = folder.join(HARDWARE);
    let hardware_name = hardware.to_string_lossy();
    if hardware.exists() && graphics_present() {
        private(&hardware)?;
        args.extend(["-f", &hardware_name]);
    }
    let hardening = folder.join(HARDENING);
    let hardening_name = hardening.to_string_lossy();
    if hardening.exists() {
        private(&hardening)?;
        args.extend(["-f", &hardening_name]);
    }
    args.extend(["config", "--format", "json"]);
    Ok(serde_json::from_str(&docker(&args)?)?)
}
fn release_fetch(url: &str) -> Result<String> {
    retry_transient(PULL_WAITS, sleep_seconds, || release_fetch_once(url))
}
fn release_fetch_once(url: &str) -> Result<String> {
    checked(
        &[
            "curl",
            "--disable",
            "--silent",
            "--show-error",
            "--fail",
            "--location",
            "--max-redirs",
            "3",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--max-time",
            "60",
            "--max-filesize",
            "500000",
            "--user-agent",
            "NekoServer-maintenance",
            url,
        ],
        70,
    )
}
/// What GitHub's latest Immich release means for the one installed.
#[derive(Debug, PartialEq)]
enum ImmichNext {
    /// Not newer than the one installed: nothing to do.
    Nothing,
    /// A newer major, not approved yet: noted for the dashboard, never installed.
    MajorWaits(String),
    /// A newer release to install.
    Install(String),
}
/// The latest release (`release`, GitHub's answer) against the installed `current` tag,
/// `wanted` being the approved major (maintenance.immich_major_update). Whether it is
/// newer is asked first: GitHub's "latest" can be an older major (a fix published for
/// it after the new major), which must not be noted as a "manual major upgrade
/// required" to that older release.
fn immich_next(current: &str, release: &Value, wanted: &str) -> Result<ImmichNext> {
    let before = immich_version(current)
        .ok_or_else(|| Error::new("NekoServer couldn't read which Immich version is installed"))?;
    let tag = string(release, "tag_name")?;
    let next = immich_version(tag)
        .ok_or_else(|| Error::new("NekoServer couldn't read the new Immich version's number"))?;
    if release["prerelease"] == true || release["draft"] == true {
        return Err(Error::new(
            "The new Immich version is a test version, so NekoServer does not install it",
        ));
    }
    if next <= before {
        return Ok(ImmichNext::Nothing);
    }
    // A different major is installed only when you approved exactly this release.
    if before[0] != next[0] && !immich_major_approved(wanted, tag, &next[0].to_string()) {
        return Ok(ImmichNext::MajorWaits(tag.to_string()));
    }
    Ok(ImmichNext::Install(tag.to_string()))
}
fn immich_candidate(cfg: &Value, snapshot: &Path, work: &Path) -> Result<Option<PathBuf>> {
    let original = Path::new(string(cfg, "data_mount")?).join("compose/immich");
    let env = String::from_utf8(common::bytes(&original.join(".env"), 64000)?)
        .map_err(|_| Error::new("NekoServer couldn't read Immich's settings (.env)"))?;
    let current = env
        .lines()
        .find_map(|line| line.strip_prefix("IMMICH_VERSION="))
        .ok_or_else(|| {
            Error::new("Immich's settings (.env) don't say which version is installed")
        })?;
    let release = immich_target(&release_fetch)?;
    let wanted = cfg["maintenance"]["immich_major_update"]
        .as_str()
        .unwrap_or("")
        .trim();
    let supported = immich_supported();
    if let Some(major) = immich_major(wanted).filter(|m| *m > supported) {
        println!("{}", filled(
            "NekoServer doesn't support Immich {major} yet, although \"immich_major_update\" under \"maintenance\" is \"{wanted}\". Immich stays on version {supported}. A later NekoServer release that supports Immich {major} can install it.",
            &[
                ("major", &major),
                ("wanted", &Technical(wanted)),
                ("supported", &supported),
            ],
        ));
    }
    let tag = match immich_next(current, &release, wanted)? {
        ImmichNext::Nothing => return Ok(None),
        ImmichNext::MajorWaits(tag) => {
            common::atomic_json(
                &snapshot.join("immich-major-pending.json"),
                &json!({"status":"manual_major_upgrade_required","current":current,"available":tag}),
            )?;
            return Ok(None);
        }
        ImmichNext::Install(tag) => tag,
    };
    let manifest = release_fetch(&format!(
        "https://github.com/immich-app/immich/releases/download/{tag}/docker-compose.yml"
    ))?;
    let mut count = 0;
    let mut lines = vec![];
    for line in manifest.lines() {
        let indent = &line[..line.len() - line.trim_start().len()];
        let target = match line.trim() {
            "- 2283:2283" => Some("- 127.0.0.1:2283:2283"),
            "- '2283:2283'" => Some("- '127.0.0.1:2283:2283'"),
            "- \"2283:2283\"" => Some("- \"127.0.0.1:2283:2283\""),
            _ => None,
        };
        if let Some(target) = target {
            count += 1;
            lines.push(format!("{indent}{target}"));
        } else {
            lines.push(line.to_string());
        }
    }
    if count != 1 {
        return Err(Error::new(
            "Immich's new settings file opens its port in a way NekoServer doesn't know, so this version is not installed",
        ));
    }
    // On the SSD work folder, not in the snapshot: its .env holds the database password.
    let folder = work.join("immich-candidate");
    common::directory(&folder, 0o700)?;
    let env = env
        .lines()
        .map(|line| {
            if line.starts_with("IMMICH_VERSION=") {
                format!("IMMICH_VERSION={tag}")
            } else {
                line.to_string()
            }
        })
        .collect::<Vec<_>>()
        .join("\n")
        + "\n";
    common::atomic(&folder.join(".env"), env.as_bytes(), 0o600)?;
    common::atomic(
        &folder.join("compose.yaml"),
        (lines.join("\n") + "\n").as_bytes(),
        0o600,
    )?;
    // The new release keeps the graphics device the installer gave Immich, and its rights.
    keep_additions(&original, &folder)?;
    Ok(Some(folder))
}

/// The newest Immich major NekoServer is made for (shared.json "immich_major").
fn immich_supported() -> u64 {
    common::SHARED["immich_major"]["supported"]
        .as_u64()
        .unwrap_or(0)
}
/// The numbers of a stable Immich release ("v3.4.3" is [3, 4, 3]); None for anything else.
fn immich_version(tag: &str) -> Option<Vec<u64>> {
    let parts = regex::Regex::new(r"^v([0-9]+)\.([0-9]+)\.([0-9]+)$")
        .unwrap()
        .captures(tag)?;
    (1..=3).map(|i| parts[i].parse().ok()).collect()
}
/// The major of an Immich release ("v3.4.3") or of an approval ("v3").
fn immich_major(tag: &str) -> Option<u64> {
    tag.strip_prefix('v')?.split('.').next()?.parse().ok()
}
/// The newest Immich release NekoServer supports, as GitHub's API answers it (`ask`
/// fetches an address): the latest, or when that is a newer major than NekoServer
/// supports, the newest release of the supported one, from its tags. Setup's new install
/// finds it the same way (photos.py resolve_immich_version).
fn immich_target(ask: &dyn Fn(&str) -> Result<String>) -> Result<Value> {
    const API: &str = "https://api.github.com/repos/immich-app/immich/";
    let supported = immich_supported();
    let latest: Value = serde_json::from_str(&ask(&format!("{API}releases/latest"))?)?;
    let major = latest["tag_name"].as_str().and_then(immich_major);
    if major.is_none_or(|m| m <= supported) {
        return Ok(latest);
    }
    let refs = ask(&format!("{API}git/matching-refs/tags/v{supported}."))?;
    serde_json::from_str::<Value>(&refs)?
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|r| r["ref"].as_str()?.strip_prefix("refs/tags/"))
        .filter_map(|tag| Some((immich_version(tag)?, tag)))
        .filter(|(version, _)| version[0] == supported)
        .max()
        .map(|(_, tag)| json!({"tag_name": tag}))
        .ok_or_else(|| {
            Error::new(&format!(
                "GitHub lists no Immich release of version {supported}"
            ))
        })
}
/// Whether the Immich release `tag` may be installed over the one the .env text names:
/// the same major always; another major only while `immich_major_update` approves it.
fn immich_release_allowed(cfg: &Value, env: &str, tag: &str) -> bool {
    let installed = env
        .lines()
        .find_map(|line| line.strip_prefix("IMMICH_VERSION="))
        .and_then(immich_major);
    let Some(next) = immich_major(tag) else {
        return false;
    };
    if installed == Some(next) {
        return true;
    }
    let wanted = cfg["maintenance"]["immich_major_update"]
        .as_str()
        .unwrap_or("")
        .trim();
    immich_major_approved(wanted, tag, &next.to_string())
}
/// You approve a new Immich major by naming it ("v3") or its exact release ("v3.0.1").
/// Naming the major keeps working when a fix release comes out before the night it runs.
fn immich_major_approved(wanted: &str, tag: &str, major: &str) -> bool {
    !wanted.is_empty() && (wanted == tag || wanted.strip_prefix('v') == Some(major))
}
/// The Nextcloud major worth running now: a brand-new x.0.0 or x.0.1 counts as the
/// previous major, as on a fresh install.
fn nextcloud_recommended_major(tag: &str) -> Option<u64> {
    let caps = regex::Regex::new(r"^v(\d+)\.(\d+)\.(\d+)$")
        .unwrap()
        .captures(tag)?;
    let major: u64 = caps[1].parse().ok()?;
    let minor: u64 = caps[2].parse().ok()?;
    let patch: u64 = caps[3].parse().ok()?;
    Some(if minor == 0 && patch < 2 {
        major.saturating_sub(1)
    } else {
        major
    })
}
fn installed_nextcloud_major(manifest: &str) -> Option<u64> {
    regex::Regex::new(r"nextcloud:(\d+)(?:\.\d+)*-apache")
        .unwrap()
        .captures(manifest)?[1]
        .parse()
        .ok()
}
/// Record, never apply, a newer Nextcloud major: monthly updates stay on the installed
/// major, and Nextcloud must be upgraded one major at a time. The dashboard shows it.
fn nextcloud_major_notice(cfg: &Value, snapshot: &Path) -> Result<()> {
    let manifest = common::bytes(
        &Path::new(string(cfg, "data_mount")?).join("compose/nextcloud/compose.yaml"),
        200000,
    )?;
    let Some(current) = installed_nextcloud_major(&String::from_utf8_lossy(&manifest)) else {
        return Ok(());
    };
    let release: Value = serde_json::from_str(&release_fetch(
        "https://api.github.com/repos/nextcloud/server/releases/latest",
    )?)?;
    if release["prerelease"] == true || release["draft"] == true {
        return Ok(());
    }
    match nextcloud_recommended_major(string(&release, "tag_name")?) {
        Some(next) if next > current => common::atomic_json(
            &snapshot.join("nextcloud-major-pending.json"),
            &json!({"status":"manual_major_upgrade_required","current":current.to_string(),"available":next.to_string(),"next_step":(current + 1).to_string()}),
        ),
        _ => Ok(()),
    }
}

/// Files that move Nextcloud to the approved next major, or None. Nextcloud upgrades
/// one major at a time, so only `installed + 1` is ever accepted.
fn nextcloud_major_step(cfg: &Value, folder: &Path) -> Result<Option<(u64, u64)>> {
    let Some(approved) = cfg["maintenance"]["nextcloud_major_update"]
        .as_str()
        .and_then(|s| s.trim().parse::<u64>().ok())
    else {
        return Ok(None);
    };
    let manifest =
        String::from_utf8_lossy(&common::bytes(&folder.join("compose.yaml"), 200000)?).to_string();
    match installed_nextcloud_major(&manifest) {
        Some(current) if approved == current + 1 => Ok(Some((current, approved))),
        Some(current) if approved > current + 1 => {
            println!("{}", filled(
                "Nextcloud {approved} was approved, but Nextcloud can only be updated one major version at a time. To install {next} first, set \"nextcloud_major_update\" under \"maintenance\" to {next}.",
                &[("approved", &approved), ("next", &(current + 1))],
            ));
            Ok(None)
        }
        _ => Ok(None),
    }
}
/// The major of a Nextcloud image tag setup accepts: `nextcloud:33-apache`,
/// `nextcloud:33.0-apache` or `nextcloud:33.0.10-apache` (nextcloud.py checks the same).
fn nextcloud_tag_major(image: &str) -> Option<u64> {
    regex::Regex::new(r"^nextcloud:(\d+)(?:\.\d+){0,2}-apache$")
        .unwrap()
        .captures(image)?[1]
        .parse()
        .ok()
}
/// Every saved Nextcloud tag of major `from`, in any accepted form, moved to the
/// approved major's own stream (`nextcloud:{to}-apache`).
fn retag_nextcloud(text: &str, from: u64, to: u64) -> String {
    regex::Regex::new(&format!(r#""nextcloud:{from}(?:\.\d+){{0,2}}-apache""#))
        .unwrap()
        .replace_all(text, format!("\"nextcloud:{to}-apache\"").as_str())
        .into_owned()
}
/// The candidate's Nextcloud and its cron worker moved to the approved major; an error
/// when either would stay on another one (the upgrade would silently not happen).
fn step_nextcloud_images(candidate: &mut Value, from: u64, to: u64) -> Result<()> {
    for service in ["nextcloud", "cron"] {
        let image = &mut candidate["services"][service]["image"];
        if image.as_str().and_then(nextcloud_tag_major) == Some(from) {
            *image = json!(format!("nextcloud:{to}-apache"));
        }
        if image.as_str().and_then(nextcloud_tag_major) != Some(to) {
            return Err(Error::new(&filled(
                "NekoServer couldn't select Nextcloud {to}, the major version you approved, for its container {service} ({image}). Nextcloud was not changed",
                &[
                    ("to", &to),
                    ("service", &Technical(service)),
                    ("image", &Technical(image.as_str().unwrap_or("missing"))),
                ],
            )));
        }
    }
    Ok(())
}
/// Nextcloud's own `occ status` reports the approved major.
fn reached_major(status: &str, to: u64) -> bool {
    serde_json::from_str::<Value>(status.trim())
        .ok()
        .is_some_and(|v| {
            v["versionstring"]
                .as_str()
                .and_then(|s| s.split('.').next())
                .and_then(|s| s.parse::<u64>().ok())
                == Some(to)
        })
}
/// After the approved major started: Nextcloud really runs it, or the update fails
/// (and is rolled back) instead of reporting a success it did not have.
fn nextcloud_reached(snapshot: &Path, to: u64) -> Result<()> {
    let said = compose(
        &candidate_file(snapshot, "nextcloud", false),
        "neko-nextcloud",
        &[
            "exec",
            "-T",
            "-u",
            "www-data",
            "nextcloud",
            "php",
            "occ",
            "status",
            "--output=json",
        ],
    )?;
    if reached_major(&said, to) {
        Ok(())
    } else {
        Err(Error::new(&filled(
            "Nextcloud did not reach version {to}, the major version you approved, so the update is undone",
            &[("to", &to)],
        )))
    }
}

/// The media check's rows that are not ready, named ("seerr:current_libraries:
/// needs_setup"), less the playback checks only a person can witness. Before the snapshot
/// (`waiting` None), a connection a person has yet to finish (needs_setup) is no reason
/// to stop, and those rows are returned; after the update, only those same rows may wait.
/// An app's update (`only`) is held only to that app's rows and the links to it, never to
/// another media app's hiccup (Seerr's libraries come from Jellyfin).
pub(crate) fn media_ready(
    report: &Value,
    waiting: Option<&[String]>,
    only: Option<&str>,
) -> Result<Vec<String>> {
    let manual = [
        "end_to_end_media",
        "navidrome:authenticated_playback_or_transfer",
        "qbittorrent:authenticated_playback_or_transfer",
    ];
    let not_ready = |why: &str| {
        Error::new(&filled(
            "The connections between your media apps are not working. {why}",
            &[("why", &why)],
        ))
    };
    if report["services"].as_object().is_none_or(|v| v.is_empty()) {
        return Err(not_ready("The app health checks found no app"));
    }
    let (mut person, mut blocking) = (vec![], vec![]);
    for group in ["services", "integrations", "readiness"] {
        let Some(rows) = report[group].as_object() else {
            return Err(not_ready(&filled(
                "The app health checks gave no results for \"{group}\"",
                &[("group", &Technical(group))],
            )));
        };
        for (key, row) in rows {
            let result = row["result"].as_str().unwrap_or("no result");
            if result == "pass"
                || (group == "readiness"
                    && manual.contains(&key.as_str())
                    && result == "needs_setup")
            {
                continue;
            }
            if only.is_some_and(|app| !counts_for_update(report, key, app, &mut person)) {
                continue;
            }
            // An app's own row and its readiness row share its name: said once.
            let said = format!("{key}: {result}");
            let list = match waiting {
                None if group != "services" && result == "needs_setup" => &mut person,
                Some(before) if before.contains(&said) => &mut person,
                _ => &mut blocking,
            };
            if !list.contains(&said) {
                list.push(said);
            }
        }
    }
    if !blocking.is_empty() {
        return Err(not_ready(&filled(
            "These app health checks did not pass: {checks}",
            &[("checks", &Technical(listed(&blocking, How::And)))],
        )));
    }
    Ok(person)
}

/// Whether the media check's row `key` counts for an update of `app` (media_ready): only a
/// row about it does. Another app's row about this one counts only while that app is up: a
/// Seerr that is down is Seerr's own hiccup. Whether a person finished that row is then
/// unknown, so it may still wait for one after the update (put in `person`).
fn counts_for_update(report: &Value, key: &str, app: &str, person: &mut Vec<String>) -> bool {
    let owner = key.split(':').next().unwrap_or_default();
    let about = key.split(':').any(|part| part == app)
        || (app == "jellyfin" && key == "seerr:current_libraries");
    let owner_down = owner != app && report["services"][owner]["result"] != "pass";
    if about && owner_down {
        person.push(format!("{key}: needs_setup"));
    }
    about && !owner_down
}
/// The media apps' connections, checked before the snapshot (`waiting` None) and after
/// the update (`waiting`: what the first check found waiting for a person). See media_ready.
fn integrations(
    cfgpath: &Path,
    cfg: &Value,
    waiting: Option<&[String]>,
    only: Option<&str>,
) -> Result<Vec<String>> {
    // Its own stage, so a failure here is not reported as "while checking free space".
    common::stage("checking the connections between the media apps");
    if common::media_services(cfg).is_empty() {
        return Ok(vec![]);
    }
    // nosemgrep: rust.lang.security.current-exe.current-exe - Linux's /proc/self/exe, this root-owned program itself, run again
    let exe = std::env::current_exe()?;
    let report = Path::new(string(cfg, "data_mount")?).join("reports/media/latest.json");
    let exe = exe.to_string_lossy();
    let config = cfgpath.to_string_lossy();
    let output = report.to_string_lossy();
    // --checking waits for an hourly check at work, before the snapshot as well as after.
    let args = [
        &*exe,
        "media-health",
        "--config",
        &*config,
        "--output",
        &*output,
        "--checking",
    ];
    let check = || {
        let (code, _) = common::command(&args, 900)?;
        // 2: a row failed, 3: a row needs setup; the report names them either way.
        if ![0, 2, 3].contains(&code) {
            return Err(Error::new(&filled(
                "The connections between your media apps couldn't be checked: the app health checks stopped with code {code}",
                &[("code", &code)],
            )));
        }
        load(&report)
    };
    // The apps this run started moments ago get time to finish starting.
    crate::media::once_started(health_wait(cfg), check, |report| {
        media_ready(report, waiting, only)
    })
}

fn keep_snapshots(cfg: &Value) -> u64 {
    cfg["maintenance"]["keep_snapshots"].as_u64().unwrap_or(3)
}
/// Monthly snapshot folders (`<time>-<pid>`, never symlinks) under `root/backups/monthly`,
/// oldest first. Shared by maintenance, the weekly USB job and the dashboard.
pub(crate) fn monthly_runs(root: &Path) -> Result<Vec<String>> {
    runs_in(&root.join(MONTHLY_FOLDER))
}
/// The weekly app updates' snapshot folders on the HDD, oldest first.
pub(crate) fn update_runs(media: &Path) -> Result<Vec<String>> {
    runs_in(&media.join(UPDATE_FOLDER))
}
/// The run folders in `folder` (`<time>-<pid>`, never symlinks), oldest first.
fn runs_in(folder: &Path) -> Result<Vec<String>> {
    let pattern = regex::Regex::new(r"^[0-9]+-[0-9]+$").unwrap();
    let mut runs = vec![];
    if !folder.exists() {
        return Ok(runs);
    }
    for entry in fs::read_dir(common::safe(folder)?)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        if entry.file_type()?.is_dir() && pattern.is_match(&name) {
            runs.push(name);
        }
    }
    // Run names start with a microsecond timestamp, so numeric order is age order (a run
    // dated far ahead, made while the clock was wrong, counts as the oldest).
    runs.sort_by_key(|n| {
        let (a, b) = n.split_once('-').unwrap();
        common::age_key(
            a.parse::<u128>().unwrap_or(0),
            b.parse::<u128>().unwrap_or(0),
        )
    });
    Ok(runs)
}
fn same_manifest(a: &Path, b: &Path) -> bool {
    match (
        fs::read(a.join("manifest.json")),
        fs::read(b.join("manifest.json")),
    ) {
        (Ok(x), Ok(y)) => x == y,
        _ => false,
    }
}
/// What a rollback set aside on the SSD for that run: the failed update's app data
/// (`appdata/<app>.neko-failed-<run>`, `compose/<app>.neko-failed-<run>`, ...). Kept
/// to look into until the run's snapshot itself is retired, then removed with it.
fn failed_copies(data: &Path, run: &str) -> Result<Vec<PathBuf>> {
    let suffix = format!(".neko-failed-{run}");
    let mut found = vec![];
    let mut folders = vec![
        data.to_path_buf(),
        data.join("appdata"),
        data.join("compose"),
        data.join("secrets"),
    ];
    // An app installed on another drive is set aside there, beside its folder.
    for drive in fs::read_dir(common::EXTRA_MOUNTS)
        .into_iter()
        .flatten()
        .flatten()
    {
        folders.push(drive.path().join("nekoserver/appdata"));
    }
    for folder in folders {
        let Ok(entries) = fs::read_dir(&folder) else {
            continue;
        };
        for entry in entries {
            let entry = entry?;
            if entry.file_type()?.is_dir() && entry.file_name().to_string_lossy().ends_with(&suffix)
            {
                found.push(entry.path());
            }
        }
    }
    Ok(found)
}
fn remove_run(path: &Path) -> Result<()> {
    private(path)?;
    fs::remove_dir_all(common::safe(path)?)?;
    Ok(())
}
/// The SSD's copies of a failed update of `run`, removed with it.
fn remove_failed_copies(data: &Path, run: &str, removed: &mut Vec<Value>) -> Result<()> {
    for copy in failed_copies(data, run)? {
        fs::remove_dir_all(common::safe(&copy)?)?;
        removed.push(json!({"run":run,"drive":"ssd","failed_update":copy}));
    }
    Ok(())
}
/// A snapshot the clean-up could not delete.
const KEPT_UNFINISHED: &str =
    "NekoServer couldn't delete the unfinished monthly snapshot {run}: {error}";
const KEPT_UPDATE_SNAPSHOT: &str =
    "NekoServer couldn't delete the app update snapshot {run}: {error}";
/// The unfinished runs older than `oldest_kept` (the oldest complete run kept), removed.
fn prune_unfinished(
    (data, media): (&Path, &Path),
    complete: &[String],
    oldest_kept: &str,
    protected: &dyn Fn(&str) -> bool,
    removed: &mut Vec<Value>,
) -> Result<()> {
    let hdd = media.join("backups/monthly");
    let all = monthly_runs(media)?;
    let older = all.iter().position(|r| r == oldest_kept).unwrap_or(0);
    for run in &all[..older] {
        if complete.contains(run) || protected(run) {
            continue;
        }
        // A folder that is not the worker's own (not private) stays, reported.
        if let Err(e) = remove_run(&hdd.join(run)) {
            println!(
                "{}",
                filled(KEPT_UNFINISHED, &[("run", &Technical(&run)), ("error", &e)])
            );
            continue;
        }
        removed.push(json!({"run":run,"drive":"hdd","unfinished":true}));
        remove_failed_copies(data, run, removed)?;
    }
    Ok(())
}
/// Keep the newest `keep` complete monthly snapshots on the HDD (0 keeps everything),
/// and the newest one holding each of `apps` (those set up now) beyond them.
/// A run is complete once its restore test passed; an incomplete one is removed once
/// `keep` complete runs newer than it are kept, and reported until then. Folders that
/// are not the worker's own are never deleted. Monthly copies on the SSD (older releases
/// kept them there) are removed once the same run (identical manifest) is on the HDD.
/// The USB drive is not touched here: the weekly USB job retires the old monthly copies
/// there.
fn prune_monthly(
    data: &Path,
    media: &Path,
    keep: u64,
    current: Option<&str>,
    apps: &[String],
) -> Result<Value> {
    let journal = load(Path::new(*JOURNAL)).ok();
    let hdd = media.join("backups/monthly");
    let complete: Vec<String> = monthly_runs(media)?
        .into_iter()
        .filter(|r| hdd.join(r).join("restore-tests.json").is_file())
        .filter(|r| hdd.join(r).join("manifest.json").is_file())
        .collect();
    let held = monthly_held(data, &hdd, &complete);
    let protected = |run: &str| {
        Some(run) == current
            || journal_names(journal.as_ref(), run)
            || held.iter().any(|h| h == run)
    };
    let mut removed = vec![];
    let complete = one_per_month((data, &hdd), complete, &protected, &mut removed)?;
    let (kept, held_back) = prune_hdd(
        (data, media),
        &complete,
        keep,
        apps,
        &protected,
        &mut removed,
    )?;
    reclaim_ssd_copies(data, &hdd, &complete, &protected, &mut removed)?;
    let unmanaged: Vec<String> = monthly_runs(media)?
        .into_iter()
        .filter(|r| !complete.contains(r) && !protected(r))
        .collect();
    Ok(
        json!({"keep":keep,"kept":kept,"removed":removed,"incomplete_not_removed":unmanaged,"held_back":held_back}),
    )
}
/// The complete monthly snapshots made before the apps drive was replaced (origin.rs),
/// reported for the dashboard: never removed by the retention, nor counted in the number
/// kept, until the owner says they may go. After a new apps drive, the new server's
/// monthly snapshots of fresh, empty apps would otherwise push out the last ones of the
/// family's apps (one of the same month at once).
fn monthly_held(data: &Path, hdd: &Path, complete: &[String]) -> Vec<String> {
    let Some(now) = apps_origin(data) else {
        return vec![];
    };
    let held = crate::origin::Held::new("monthly", now, data);
    let found = complete
        .iter()
        .map(|run| {
            let micros: u64 = run
                .split('-')
                .next()
                .and_then(|m| m.parse().ok())
                .unwrap_or(0);
            let manifest = common::json(&hdd.join(run).join("manifest.json"), 2_000_000);
            (run.clone(), manifest, micros as f64 / 1e6)
        })
        .collect();
    let free = held.sort_out(hdd, found);
    complete
        .iter()
        .filter(|run| !free.contains(run))
        .cloned()
        .collect()
}
/// The apps drive's origin (origin.rs), written now when it has none yet: only on a drive
/// setup prepared (its installer folder is there), so nothing is held or recorded where
/// it is not (a drive not set up, a test's folders).
fn apps_origin(data: &Path) -> Option<crate::origin::Origin> {
    data.join("installer")
        .is_dir()
        .then(|| crate::origin::apps(data).ok())
        .flatten()
}
/// The month a run (`<microseconds>-<pid>`) was made in, by this server's clock.
fn run_month(run: &str) -> Option<(i32, u32)> {
    use chrono::{Datelike, TimeZone};
    let micros: i64 = run.split('-').next()?.parse().ok()?;
    let at = chrono::Local
        .timestamp_opt(micros / 1_000_000, 0)
        .single()?;
    Some((at.year(), at.month()))
}
/// The complete runs, with any older run of a month that has a newer intact one removed:
/// the snapshots kept are of different months. A monthly check run again (by hand, or
/// on the next nights after a failure) makes a complete snapshot each time; without
/// this, three in one week would push every earlier month's snapshot out of those kept.
fn one_per_month(
    (data, hdd): (&Path, &Path),
    complete: Vec<String>,
    protected: &dyn Fn(&str) -> bool,
    removed: &mut Vec<Value>,
) -> Result<Vec<String>> {
    let mut kept: Vec<String> = vec![];
    let apps =
        |run: &str| common::json(&hdd.join(run).join("manifest.json"), 2_000_000)["apps"].clone();
    // Newest first: the newest run of each month stays, unless it left out an app the
    // older one holds (that app was down that night).
    for run in complete.into_iter().rev() {
        let newer_same_month = kept
            .iter()
            .find(|k| run_month(k).is_some() && run_month(k) == run_month(&run));
        let replaced = newer_same_month.is_some_and(|newer| {
            let holds = apps(newer);
            verify(&hdd.join(newer)).is_ok()
                && apps(&run)
                    .as_array()
                    .into_iter()
                    .flatten()
                    .all(|app| holds.as_array().is_some_and(|h| h.contains(app)))
        });
        if replaced && !protected(&run) {
            remove_run(&hdd.join(&run))?;
            removed.push(json!({"run":run,"drive":"hdd","same_month":true}));
            remove_failed_copies(data, &run, removed)?;
            continue;
        }
        kept.push(run);
    }
    kept.reverse();
    Ok(kept)
}
/// The HDD's monthly runs beyond the newest `keep` complete ones removed (none while
/// `keep` is 0, or while a kept one is damaged), except the newest one holding an app of
/// `apps`: the runs kept, and why older ones were held back.
fn prune_hdd(
    (data, media): (&Path, &Path),
    complete: &[String],
    keep: u64,
    apps: &[String],
    protected: &dyn Fn(&str) -> bool,
    removed: &mut Vec<Value>,
) -> Result<(Vec<String>, Option<String>)> {
    let hdd = media.join("backups/monthly");
    let cut = complete.len().saturating_sub(keep as usize);
    // Old snapshots are only deleted while the ones kept in their place are intact.
    let damaged = damaged_kept(&hdd, complete, keep, cut);
    if !damaged.is_empty() {
        let held_back = filled(
            "The older monthly snapshots are kept, because a newer one failed its file check: {runs}.",
            &[("runs", &Technical(listed(&damaged, How::And)))],
        );
        println!("{held_back}");
        return Ok((complete.to_vec(), Some(held_back)));
    }
    if keep == 0 {
        return Ok((complete.to_vec(), None));
    }
    let mut kept = vec![];
    let holds = |r: &String, app: &String| run_of(&hdd.join(r), app);
    for (i, run) in complete[..cut].iter().enumerate() {
        // An app left out of the newer runs (down on those monthly nights) keeps its
        // last snapshot.
        let last = apps
            .iter()
            .find(|app| holds(run, app) && !complete[i + 1..].iter().any(|r| holds(r, app)));
        if let Some(app) = last {
            println!(
                "{}",
                filled(
                    "The monthly snapshot {run} is kept because it is the only one of {app}.",
                    &[("run", &Technical(run)), ("app", &app_name(app))]
                )
            );
        }
        if protected(run) || last.is_some() {
            kept.push(run.clone());
            continue;
        }
        remove_run(&hdd.join(run))?;
        removed.push(json!({"run":run,"drive":"hdd"}));
        remove_failed_copies(data, run, removed)?;
    }
    kept.extend(complete[cut..].iter().cloned());
    // An unfinished run (cut off, or its restore test failed) is worth less than a
    // complete one: it goes once `keep` complete runs newer than it are kept, as a
    // complete run of its age would. Each one is nearly a full snapshot in size.
    if complete.len() >= keep as usize {
        let newest = &complete[cut];
        prune_unfinished((data, media), complete, newest, protected, removed)?;
    }
    Ok((kept, None))
}
/// The kept runs (from `cut` on) whose archives fail their checksum check.
fn damaged_kept<'a>(hdd: &Path, complete: &'a [String], keep: u64, cut: usize) -> Vec<&'a String> {
    if keep == 0 || cut == 0 {
        return vec![];
    }
    complete[cut..]
        .iter()
        .filter(|r| verify(&hdd.join(r)).is_err())
        .collect()
}
/// The SSD copies of monthly runs removed where the HDD's run is good. The SSD copy may
/// be the only good copy left: it goes only when the HDD run is complete (restore-tested)
/// and its archives really match their checksums; a matching manifest alone proves
/// nothing about the archives next to it.
fn reclaim_ssd_copies(
    data: &Path,
    hdd: &Path,
    complete: &[String],
    protected: &dyn Fn(&str) -> bool,
    removed: &mut Vec<Value>,
) -> Result<()> {
    let ssd = data.join("backups/monthly");
    for run in monthly_runs(data)? {
        if protected(&run) {
            continue;
        }
        let copy = ssd.join(&run);
        let original = hdd.join(&run);
        if complete.contains(&run) && same_manifest(&copy, &original) && verify(&original).is_ok() {
            remove_run(&copy)?;
            removed.push(json!({"run":run,"drive":"ssd"}));
        }
    }
    Ok(())
}
/// For the Updates page: when the newest snapshot holding `app` was made (its own update
/// snapshot, or a complete monthly one that holds it: an app that was down on a monthly
/// night is left out of that night's snapshot), and how its last update ended
/// ("installed", "undone" for one rolled back or cut off, or "unfinished" for the one its
/// journal still names: at work, or waiting to be put back). Times and words only.
pub(crate) fn app_history(media: &Path, app: &str) -> Value {
    let made =
        |run: &Path| common::json(&run.join("manifest.json"), 2_000_000)["created_at"].as_f64();
    let folder = media.join(UPDATE_FOLDER);
    let own: Vec<PathBuf> = update_runs(media)
        .unwrap_or_default()
        .into_iter()
        .map(|r| folder.join(r))
        .filter(|r| run_of(r, app))
        .collect();
    let monthly = media.join(MONTHLY_FOLDER);
    let monthly: Vec<PathBuf> = monthly_runs(media)
        .unwrap_or_default()
        .into_iter()
        .map(|r| monthly.join(r))
        .filter(|r| r.join("restore-tests.json").is_file() && run_of(r, app))
        .collect();
    let snapshot = own
        .iter()
        .chain(&monthly)
        .filter_map(|r| made(r))
        .fold(None, |best: Option<f64>, t| {
            Some(best.map_or(t, |b| b.max(t)))
        });
    let active = load(Path::new(*JOURNAL)).ok();
    let last = own.iter().rev().find_map(|r| {
        let run = r.file_name()?.to_str()?;
        let at = made(r)?;
        let how = if journal_names(active.as_ref(), run) {
            "unfinished"
        } else if r.join("result.json").is_file() {
            "installed"
        } else {
            "undone"
        };
        Some(json!({"at": at, "result": how}))
    });
    json!({"last_snapshot": snapshot, "last_update": last})
}
/// How many snapshots of each app's own updates are kept (the newest complete ones).
const UPDATE_SNAPSHOTS: usize = 2;
/// Whether the update snapshot `run` is of `app`: its manifest says so, or (before it
/// was archived) it holds the app's saved settings.
fn run_of(run: &Path, app: &str) -> bool {
    let manifest = common::json(&run.join("manifest.json"), 2_000_000);
    manifest["apps"]
        .as_array()
        .is_some_and(|a| a.iter().any(|n| n == app))
        || run.join(format!("{app}-old.json")).is_file()
}
/// Keep the newest UPDATE_SNAPSHOTS complete update snapshots of `app` (an update that
/// was installed); older ones go, and so does an unfinished one older than those (its
/// update was undone, or cut off and finished). Of the unfinished ones newer than those,
/// only the newest stays (to look into): updates that keep failing would otherwise pile
/// up a snapshot on the HDD and the failed app data on the SSD each week. Old ones go
/// only while the complete ones kept in their place pass their checksum check, as for
/// the monthly snapshots. With a run, its rollback's copies on the SSD
/// (`<app>.neko-failed-<run>`) go too. Never the one `current` or a journal names, nor a
/// folder that is not the worker's own.
fn prune_updates(data: &Path, media: &Path, app: &str, current: Option<&str>) -> Result<Value> {
    let journal = load(Path::new(*JOURNAL)).ok();
    let protected = |run: &str| Some(run) == current || journal_names(journal.as_ref(), run);
    let folder = media.join(UPDATE_FOLDER);
    let mine: Vec<String> = update_runs(media)?
        .into_iter()
        .filter(|r| run_of(&folder.join(r), app))
        .collect();
    let complete: Vec<&String> = mine
        .iter()
        .filter(|r| folder.join(r).join("result.json").is_file())
        .collect();
    let mut removed = vec![];
    let cut = complete.len().saturating_sub(UPDATE_SNAPSHOTS);
    let damaged: Vec<&String> = if cut > 0 {
        complete[cut..]
            .iter()
            .filter(|r| verify(&folder.join(r)).is_err())
            .copied()
            .collect()
    } else {
        vec![]
    };
    // The runs older than the oldest one kept, when those kept are intact.
    let older = match complete.get(cut) {
        Some(oldest_kept) if cut > 0 && damaged.is_empty() => {
            mine.iter().position(|r| &r == oldest_kept).unwrap_or(0)
        }
        _ => 0,
    };
    let unfinished_newer: Vec<&String> = mine[older..]
        .iter()
        .filter(|r| !complete.contains(r))
        .collect();
    let mut going: Vec<&String> = mine[..older].iter().collect();
    if let Some((_, older_unfinished)) = unfinished_newer.split_last() {
        going.extend(older_unfinished);
    }
    for run in going {
        if protected(run) {
            continue;
        }
        if let Err(e) = remove_update_run(data, &folder, run, &mut removed) {
            println!(
                "{}",
                filled(
                    KEPT_UPDATE_SNAPSHOT,
                    &[("run", &Technical(&run)), ("error", &e)]
                )
            );
        }
    }
    let mut report = json!({"app": app, "keep": UPDATE_SNAPSHOTS, "removed": removed});
    if !damaged.is_empty() {
        let names: Vec<&str> = damaged.iter().map(|r| r.as_str()).collect();
        println!(
            "{}",
            filled(
                "The older update snapshots of {app} are kept, because a newer one failed its file check: {runs}.",
                &[
                    ("app", &app_name(app)),
                    ("runs", &Technical(listed(&names, How::And))),
                ],
            )
        );
        report["held_back"] = json!(names);
    }
    Ok(report)
}
/// One update snapshot off the HDD, and its rollback's copies off the SSD.
fn remove_update_run(
    data: &Path,
    folder: &Path,
    run: &str,
    removed: &mut Vec<Value>,
) -> Result<()> {
    remove_run(&folder.join(run))?;
    removed.push(json!(run));
    remove_failed_copies(data, run, removed)
}
/// An update that does not fit: the unfinished update snapshots of `app` (its updates
/// that were undone) are removed, oldest first, until it fits, with their copies on the
/// SSD; a complete one is never removed for room. Without this a failed update's
/// snapshot could take the room the next update needs, and nothing would ever free it.
fn make_update_room(data: &Path, media: &Path, app: &str, retention: &mut Value) -> Result<()> {
    let journal = load(Path::new(*JOURNAL)).ok();
    let folder = media.join(UPDATE_FOLDER);
    let mut removed = vec![];
    for run in update_runs(media)? {
        let path = folder.join(&run);
        if !run_of(&path, app)
            || path.join("result.json").is_file()
            || journal_names(journal.as_ref(), &run)
        {
            continue;
        }
        match remove_update_run(data, &folder, &run, &mut removed) {
            Ok(()) => println!("{}", filled(
                "NekoServer deleted the unfinished app update snapshot {run} of {app} to make room.",
                &[("run", &Technical(run)), ("app", &app_name(app))],
            )),
            Err(e) => println!("{}", filled(
                KEPT_UPDATE_SNAPSHOT,
                &[("run", &Technical(&run)), ("error", &e)],
            )),
        }
        break;
    }
    if let Some(list) = retention["removed"].as_array_mut() {
        list.extend(removed);
    }
    Ok(())
}
/// The unfinished monthly runs retention kept (its `incomplete_not_removed`).
fn unfinished_runs(retention: &Value) -> Vec<String> {
    retention["incomplete_not_removed"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|r| r.as_str().map(str::to_string))
        .collect()
}
/// A full HDD: the unfinished monthly snapshots (cut off, or their restore test failed)
/// that retention still keeps are removed, oldest first, until the run fits (`wanted`
/// bytes free); a complete snapshot is never removed for room. They would otherwise go
/// only once newer complete runs replace them, which the full HDD prevents: a server cut
/// off a few times could never run its monthly job again. Returns the free bytes after.
fn make_room(media: &Path, retention: &mut Value, wanted: u64) -> Result<u64> {
    let folder = media.join("backups/monthly");
    let runs = unfinished_runs(retention);
    let mut have = drive_space(media)?.0;
    let mut left = vec![];
    for run in runs {
        if have >= wanted {
            left.push(run);
            continue;
        }
        match remove_run(&folder.join(&run)) {
            Ok(()) => {
                println!("{}", filled(
                    "NekoServer deleted the unfinished monthly snapshot {run} to make room on the media drive.",
                    &[("run", &Technical(&run))],
                ));
                if let Some(removed) = retention["removed"].as_array_mut() {
                    removed
                        .push(json!({"run":run,"drive":"hdd","unfinished":true,"for_room":true}));
                }
                have = drive_space(media)?.0;
            }
            Err(e) => {
                println!(
                    "{}",
                    filled(KEPT_UNFINISHED, &[("run", &Technical(&run)), ("error", &e)])
                );
                left.push(run);
            }
        }
    }
    retention["incomplete_not_removed"] = json!(left);
    Ok(have)
}
/// For a full HDD: the unfinished snapshots that could not be removed to make room (not
/// the worker's own folders, or in use), named as the room a person can free.
fn unfinished_note(folder: &Path, runs: &[String], bytes: u64) -> String {
    if runs.is_empty() {
        return String::new();
    }
    filled(
        "Unfinished monthly snapshots take about {size} GB there: {runs} in {folder}. NekoServer couldn't delete them to make room, so delete the ones you don't need",
        &[
            ("size", &((bytes as f64 / 1e9).ceil() as u64)),
            ("runs", &Technical(listed(runs, How::And))),
            ("folder", &Technical(folder.display())),
        ],
    )
}
fn live(file: &Path, name: &str) -> Result<()> {
    compose(
        file,
        &format!("neko-{name}"),
        &["up", "-d", "--pull", "never"],
    )
    .map(|_| ())
}
/// Apps whose user files (photos, Nextcloud files) the monthly snapshot leaves out: a
/// rollback restores their database but not their files, so nothing may change those
/// files until the update is committed.
fn guarded(name: &str) -> bool {
    database_only_table(name).is_some()
}
/// Apps held back until the update commits: the guarded ones, and the ones that import,
/// move or delete media in the library (also not in the snapshot) while they are checked.
fn held(name: &str) -> bool {
    guarded(name) || media::LIBRARY_WRITERS.contains(&name)
}
/// The updated app as it runs while it is checked, before the update is committed.
/// Immich and Nextcloud: no client can reach them (a random port on this computer only,
/// so the gateway, Tailscale and phones get nothing) and they do no background work of
/// their own (no Nextcloud cron; Immich answers requests but runs no jobs). Sonarr,
/// Radarr, Lidarr and Jellyfin keep their ports (the media audit uses them) but see the
/// library read-only, so no import, rename or delete can change it before the commit.
/// Jellyfin's streaming folder stays writable: it is only a cache, and what plays is
/// written there.
fn quarantined(model: &Value, name: &str) -> Result<Value> {
    let mut model = model.clone();
    let services = model["services"].as_object_mut().ok_or_else(|| {
        Error::new("NekoServer couldn't read the app's settings file (compose.yaml)")
    })?;
    if media::LIBRARY_WRITERS.contains(&name) {
        for v in services.values_mut() {
            // get_mut: indexing a service without volumes would insert "volumes": null.
            let listed = v
                .get_mut("volumes")
                .and_then(Value::as_array_mut)
                .into_iter()
                .flatten();
            for volume in listed {
                let kept_writable = ["/config", "/data/streaming"];
                if volume["type"] == "bind"
                    && !kept_writable.contains(&volume["target"].as_str().unwrap_or(""))
                {
                    volume["read_only"] = json!(true);
                }
            }
        }
        return Ok(model);
    }
    if name == "nextcloud" {
        services.remove("cron");
    }
    for (service, v) in services.iter_mut() {
        if let Some(ports) = v.get_mut("ports").and_then(Value::as_array_mut) {
            for p in ports {
                p["published"] = json!("0");
                p["host_ip"] = json!("127.0.0.1");
            }
        }
        if name == "immich" && service == "immich-server" {
            if !v["environment"].is_object() {
                v["environment"] = json!({});
            }
            v["environment"]["IMMICH_WORKERS_INCLUDE"] = json!("api");
            // An exclusion list as well would leave it no worker at all.
            v["environment"]
                .as_object_mut()
                .unwrap()
                .remove("IMMICH_WORKERS_EXCLUDE");
        }
    }
    Ok(model)
}
fn candidate_file(snapshot: &Path, name: &str, committed: bool) -> PathBuf {
    let kind = if held(name) && !committed {
        "quarantine"
    } else {
        "new"
    };
    snapshot.join(format!("{name}-{kind}.json"))
}
/// Start and check the updated apps, commit, and only then let clients reach the apps
/// whose user files a rollback cannot restore. A failure before the commit rolls back
/// (nothing has changed those files); after it, the update stands and only the opening
/// up is repeated (resume, phase "committed").
fn go_live(
    names: &[String],
    updated: &Value,
    snapshot: &Path,
    start: &dyn Fn(&Path, &str) -> Result<()>,
    check: &dyn Fn(&Path, &str) -> Result<()>,
    verify: impl FnOnce() -> Result<()>,
    commit: impl FnOnce() -> Result<()>,
) -> Result<()> {
    for name in names {
        common::atomic_json(&candidate_file(snapshot, name, true), &updated[name])?;
        if held(name) {
            common::atomic_json(
                &candidate_file(snapshot, name, false),
                &quarantined(&updated[name], name)?,
            )?;
        }
        start(&candidate_file(snapshot, name, false), name)?;
    }
    for name in names {
        check(&candidate_file(snapshot, name, false), name)?;
    }
    verify()?;
    commit()?;
    open_up(names, snapshot, start, check).map_err(|e| {
        Error::new(&filled(
            "The checks passed and what was changed stays. {error}. NekoServer tries to open it again on its own",
            &[("error", &e)],
        ))
    })
}
fn open_up(
    names: &[String],
    snapshot: &Path,
    start: &dyn Fn(&Path, &str) -> Result<()>,
    check: &dyn Fn(&Path, &str) -> Result<()>,
) -> Result<()> {
    let failed = |name: &str, e: Error| {
        Error::new(&filled(
            "{app} couldn't be opened for use again: {error}",
            &[("app", &app_name(name)), ("error", &e)],
        ))
    };
    let opened: Vec<&String> = names.iter().filter(|n| held(n)).collect();
    for name in &opened {
        start(&candidate_file(snapshot, name, true), name).map_err(|e| failed(name, e))?;
    }
    for name in &opened {
        check(&candidate_file(snapshot, name, true), name).map_err(|e| failed(name, e))?;
    }
    Ok(())
}
/// What the monthly checksum check covers: (the HDD photo archive folder, when Immich
/// is set up; the USB copy's options, when its drive is named).
fn copies_to_check(cfg: &Value, cfgpath: &Path) -> (Option<String>, Option<Args>) {
    let photos = &cfg["photos"];
    let immich = common::immich_wanted(cfg);
    let media = Path::new(cfg["media_mount"].as_str().unwrap_or(""));
    let archive_dir = photos["archive_dir"]
        .as_str()
        .unwrap_or("photos/archive")
        .to_string();
    let uuid = photos["external_backup_uuid"].as_str().unwrap_or("").trim();
    let cloud = cfg["nextcloud"]["enabled"] == true;
    let usb = (!uuid.is_empty()).then(|| {
        let mut options = std::collections::BTreeMap::new();
        for (key, value) in [
            ("uuid", uuid.to_string()),
            (
                "fstype",
                photos["external_backup_fstype"]
                    .as_str()
                    .unwrap_or("ext4")
                    .to_string(),
            ),
            (
                "dest",
                cfg["external_backup_mount"]
                    .as_str()
                    .unwrap_or("")
                    .to_string(),
            ),
            ("media-root", media.to_string_lossy().into_owned()),
            ("data", cfg["data_mount"].as_str().unwrap_or("").to_string()),
            ("config", cfgpath.to_string_lossy().into_owned()),
        ] {
            options.insert(key.to_string(), value);
        }
        if immich {
            options.insert(
                "source".into(),
                media.join(&archive_dir).to_string_lossy().into_owned(),
            );
        }
        if cloud {
            if let Ok(cloud) = common::saved_path(cfg, "cloud") {
                options.insert("cloud".into(), cloud.to_string_lossy().into_owned());
            }
        }
        Args(options)
    });
    (immich.then_some(archive_dir), usb)
}
/// The monthly run's first step, before anything is backed up or updated: every backup
/// copy compared with its recorded checksum (the hourly and weekly copies compare only
/// size and dates). Damage stops the run here, with nothing changed. The USB drive is
/// checked when it is plugged in.
fn check_copies(cfgpath: &Path, cfg: &Value) -> Result<Vec<String>> {
    // Each HDD archive file is read once in this check, not by each step again.
    let _once = backup::read_once();
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    let (archive, usb) = copies_to_check(cfg, cfgpath);
    let mut notes = vec![];
    if let Some(archive_dir) = archive {
        if media.join(&archive_dir).is_dir() {
            common::stage("checking that every photo copy on the media drive is intact");
            let age = cfg["photos"]["archive_min_age_seconds"]
                .as_u64()
                .unwrap_or(600);
            // A list of files that could not be written stops nothing; the run says so.
            if let Some(why) =
                backup::monthly_archive_check(cfgpath, data, media, &archive_dir, age)?
            {
                notes.push(why);
            }
        }
    }
    if let Some(options) = usb {
        let uuid = options.get("uuid")?;
        // A backup folder on the NAS (NFS) has no disk to see plugged in: it is tried,
        // and a NAS that is off is said like a drive that would not mount.
        if common::is_nfs_identity(uuid) || Path::new("/dev/disk/by-uuid").join(uuid).exists() {
            common::stage("checking that every copy on the USB backup drive is intact");
            if let Err(e) = backup::monthly_usb_check(&options) {
                if usb_damage(&e) {
                    return Err(e);
                }
                // A full drive, one that would not mount, another filesystem: no damage
                // found, so the snapshot and updates go on, and the result says so.
                println!("{}", filled(
                    "NekoServer couldn't check the copies on the USB backup drive this month: {error}. The monthly check continues without them.",
                    &[("error", &e)],
                ));
                notes.push(filled(
                    "The copies on the USB backup drive were not checked. {error}",
                    &[("error", &e)],
                ));
            }
        } else {
            println!("The USB backup drive is not connected, so its copies are not checked this month. They are checked when the drive is connected during a monthly check.");
        }
    }
    Ok(notes)
}
/// The USB check found damage (rather than failing to run): that stops the monthly run.
fn usb_damage(e: &Error) -> bool {
    e.is(ErrorKind::BackupDamaged)
}
/// Said when the night ended before the apps were stopped even with the checksum check
/// postponed: no monthly snapshot can be taken until the night is longer.
/// Short enough, with the hour it ends now, to stay whole in the 300-character reason.
const NIGHT_TOO_SHORT: &str = "The monthly check doesn't fit in the night: the night ended before the apps were stopped, even without the file check, so no snapshot was taken. Start it earlier (the monthly backup time in setup), or let it run longer: \"night_end_hour\" under \"maintenance\" in my-config.json";
/// Kept on the SSD when a month's night ran out before the apps were stopped.
const NIGHT_MARKER: &str = "reports/jobs/maintenance-night-ran-out.json";
fn night_ran_out(data: &Path) -> bool {
    data.join(NIGHT_MARKER).is_file()
}
fn mark_night_ran_out(data: &Path) {
    let _ = common::atomic_json(&data.join(NIGHT_MARKER), &json!({"at": common::now()}));
}
fn clear_night_ran_out(data: &Path) {
    let _ = fs::remove_file(data.join(NIGHT_MARKER));
}
/// Whether `failure` is that the night ran out, before the apps were
/// stopped or before the updates: done in part, not failed.
fn night_was_over(failure: &Error) -> bool {
    matches!(
        failure.kind(),
        ErrorKind::NightEnded | ErrorKind::NightEndedBeforeStop
    )
}
/// Said when the night ended before the apps were stopped: nothing was changed.
const NIGHT_BEFORE_STOP: &str = "The night ended before the file check of every copy was finished, so no monthly snapshot was taken. The next monthly check takes the snapshot first and leaves the file check for next month";
/// Waits between tries of a download refused for now (a busy registry, GitHub's hourly
/// limit, a dropped connection), in seconds.
const PULL_WAITS: &[u64] = &[30, 90, 240];
/// What a download refused for now says (Docker's and curl's own words, lower case).
const TRANSIENT: [&str; 13] = [
    "toomanyrequests",
    "too many requests",
    "tls handshake timeout",
    "unexpected eof",
    "i/o timeout",
    "connection reset",
    "temporary failure",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "timed out",
    "could not resolve",
    "rate limit",
];
/// What a download that can never work says (no such image or release, no access):
/// trying it again only wastes the night, whatever else the message holds.
const PERMANENT: [&str; 4] = ["manifest unknown", "not found", "unauthorized", "denied"];
/// A download refused for now. An HTTP status (429, 502, 503, 504) counts only where it
/// is said as one ("error: 503", "status 429"): the same digits occur in image digests,
/// which the message quotes.
fn transient(said: &str) -> bool {
    let said = said.to_lowercase();
    if PERMANENT.iter().any(|mark| said.contains(mark)) {
        return false;
    }
    let status = regex::Regex::new(
        r"(?:error|status(?: code)?|http(?:/[0-9.]+)?|response)[: ]+(?:429|50[234])\b",
    )
    .unwrap();
    TRANSIENT.iter().any(|mark| said.contains(mark)) || status.is_match(&said)
}
/// What a download says when the server it comes from was not reached at all (Docker's
/// and curl's own words, lower case): no internet, or a router's parental controls or ad
/// blocker that answers for the name with nothing or with a page of its own.
const NOT_REACHED: [&str; 9] = [
    "no such host",
    "could not resolve",
    "temporary failure in name resolution",
    "network is unreachable",
    "connection refused",
    "no route to host",
    "i/o timeout",
    "x509:",
    "certificate is valid for",
];
/// `app`'s look for a new version that failed with `error`, as the update check says it.
/// Docker's own words alone ("dial tcp: lookup registry-1.docker.io ... no such host")
/// do not tell a person to check the internet, or a router blocking the site, so the
/// plain words come first; Docker's stay after them, for whoever helps.
fn not_looked_for(app: &str, error: &str) -> String {
    let said = error.to_lowercase();
    if NOT_REACHED.iter().any(|mark| said.contains(mark)) {
        filled(
            "{app}: your server couldn't reach the site its new versions come from. Check that your server is connected to the internet, and that your router's parental controls or ad blocker don't block that site. The error: {error}",
            &[("app", &shown_name(app)), ("error", &error)],
        )
    } else {
        filled(
            "{app}: {error}",
            &[("app", &shown_name(app)), ("error", &error)],
        )
    }
}
/// What an app, or a part beside the apps (parts.rs), is called in what is said.
fn shown_name(id: &str) -> &'static str {
    parts::named(id).unwrap_or_else(|| app_name(id))
}
fn sleep_seconds(seconds: u64) {
    std::thread::sleep(std::time::Duration::from_secs(seconds));
}
/// `attempt`, tried again after each wait in `waits` while it fails for a reason that
/// passes (TRANSIENT, in the program's own words only, never NekoServer's around them);
/// any other failure, or one that keeps failing, is returned.
fn retry_transient<T>(
    waits: &[u64],
    sleep: impl Fn(u64),
    mut attempt: impl FnMut() -> Result<T>,
) -> Result<T> {
    let mut left = waits.iter();
    loop {
        match attempt() {
            Ok(value) => return Ok(value),
            Err(e) => match left.next() {
                Some(&wait) if transient(e.program_said()) => {
                    println!(
                            "{}",
                            filled(
                                "A download was refused for now: {error}. NekoServer tries again in {wait}.",
                                &[("error", &e), ("wait", &counted(wait, &common::SECONDS, &[]))],
                            )
                        );
                    sleep(wait);
                }
                _ => return Err(e),
            },
        }
    }
}
type Downloads = (Value, Option<PathBuf>, Option<(u64, u64)>, Vec<String>);
/// Each app's new model with its downloaded images pinned by ID, the new Immich release
/// files (when there is one), the approved Nextcloud major step (when there is one) and
/// what was left for later (the next daily check looks again; said in its result).
fn download_updates(
    cfg: &Value,
    names: &[String],
    data: &Path,
    media: &Path,
    snapshot: &Path,
    work: &Path,
) -> Result<Downloads> {
    common::stage("downloading app updates");
    // Pull the declared version streams. Major-version migrations and OS upgrades are excluded.
    let mut updated = json!({});
    let mut immich_files = None;
    let mut nextcloud_step = None;
    let mut deferred = vec![];
    for name in names {
        let source = if name == "immich" {
            // A new Immich release that can't be looked up or checked this month waits
            // for the next one; the other apps (and Immich's own pinned release) update.
            immich_files = immich_candidate(cfg, snapshot, work).unwrap_or_else(|e| {
                println!("{}", filled(
                    "NekoServer couldn't check Immich's new release: {error}. The next check tries again.",
                    &[("error", &e)],
                ));
                deferred.push(filled(
                    "Immich's new release couldn't be checked: {error}",
                    &[("error", &e)],
                ));
                None
            });
            immich_files
                .clone()
                .unwrap_or_else(|| data.join("compose/immich"))
        } else {
            data.join("compose").join(name)
        };
        let checked = source_model(&source, name).and_then(|m| {
            valid_model(&m, name, data, media, cfg)?;
            volumes_ours(name, &m)?;
            Ok(m)
        });
        let mut candidate = match checked {
            Ok(model) => model,
            // A new Immich release whose files don't pass the checks (another service, a
            // new folder) waits too, like one that can't be looked up: Immich stays on its
            // release, and the other apps update.
            Err(e) if name == "immich" && immich_files.is_some() => {
                println!("{}", filled(
                    "The files of Immich's new release did not pass NekoServer's checks: {error}. The next check tries again.",
                    &[("error", &e)],
                ));
                deferred.push(filled(
                    "Immich's new release couldn't be checked: {error}",
                    &[("error", &e)],
                ));
                immich_files = None;
                let current = data.join("compose/immich");
                let model = source_model(&current, name)?;
                valid_model(&model, name, data, media, cfg)?;
                volumes_ours(name, &model)?;
                model
            }
            Err(e) => return Err(e),
        };
        if name == "nextcloud" {
            let step = nextcloud_major_step(cfg, &source)?;
            // Only report a newer major when none is being installed this month;
            // otherwise the notice would describe the version being replaced.
            if step.is_none() {
                if let Err(e) = nextcloud_major_notice(cfg, snapshot) {
                    println!("{}", filled(
                        "NekoServer couldn't check for a newer major version of Nextcloud: {error}",
                        &[("error", &e)],
                    ));
                }
            }
            if let Some((from, to)) = step {
                println!("{}", filled(
                    "Installing Nextcloud {to}, the major version you approved. Nextcloud {from} is installed now.",
                    &[("to", &to), ("from", &from)],
                ));
                step_nextcloud_images(&mut candidate, from, to)?;
                nextcloud_step = Some((from, to));
            }
        }
        for v in candidate["services"].as_object_mut().unwrap().values_mut() {
            let image = string(v, "image")?.to_string();
            retry_transient(PULL_WAITS, sleep_seconds, || docker(&["pull", &image]))?;
            let info: Value = serde_json::from_str(&docker(&["image", "inspect", &image])?)?;
            let id = info[0]["Id"]
                .as_str()
                .filter(|s| image_id(s))
                .ok_or_else(|| {
                    Error::new("NekoServer couldn't read the new version it downloaded")
                })?;
            // Noted at once: a run that stops later (the night ran out, a later download
            // failed, a rollback) leaves no other record of what it downloaded.
            remember_images(data, &[id.to_string()]);
            v["image"] = json!(id);
        }
        updated[name] = candidate;
    }
    Ok((updated, immich_files, nextcloud_step, deferred))
}
/// What a night's run does (MONTHLY-MAINTENANCE.md).
pub(crate) enum Plan {
    /// The monthly check: every backup copy compared with its checksum, a snapshot of
    /// every app with its isolated restore test, and the apps started again as they
    /// were. No app is updated.
    Audit,
    /// The weekly update of one app: a snapshot of that app alone (checked by checksum,
    /// so a failed update can be undone), then the version that settled installed,
    /// checked (signing in too) and kept, or undone.
    Update(Box<Candidate>),
}
/// A version of one app the daily check found (updates.rs), as the weekly update
/// installs it: its model with every image pinned by ID, a new Immich release's files,
/// an approved Nextcloud major step.
pub(crate) struct Candidate {
    pub(crate) app: String,
    pub(crate) sig: String,
    pub(crate) version: String,
    pub(crate) model: Value,
    pub(crate) immich_files: Option<PathBuf>,
    pub(crate) nextcloud_step: Option<(u64, u64)>,
    /// You chose "Update now" on the dashboard: it runs whatever the time of day.
    pub(crate) anytime: bool,
}
/// The snapshot folder of each kind of run, on the HDD.
pub(crate) const MONTHLY_FOLDER: &str = "backups/monthly";
pub(crate) const UPDATE_FOLDER: &str = "backups/updates";
fn transaction(cfgpath: &Path, cfg: &Value, plan: &Plan) -> Result<Vec<String>> {
    mounts(cfgpath, cfg, false)?;
    let audit = matches!(plan, Plan::Audit);
    // The night window, except for an update you started yourself.
    let in_window = || matches!(plan, Plan::Update(c) if c.anytime) || night(cfg);
    let data_root = Path::new(string(cfg, "data_mount")?);
    let (mut notes, postponed) = checks_first(cfgpath, cfg, audit, data_root)?;
    // A server without apps has nothing to snapshot: its copies are checked, and the
    // monthly system updates still start.
    if audit && names_or_none(cfg)?.is_empty() {
        println!("No app that the monthly check covers is set up on this server, so there is nothing to snapshot.");
        return Ok(notes);
    }
    // A weekly USB copy at work (also when the check above was left out, or the USB
    // drive was not checked) is waited for before any app stops; a later one sees this
    // run and does not start (backup::no_weekly_copy).
    // An app update holds the USB drive's lock already (update_apps, before the
    // backups' lock); the monthly run, which a weekly copy sees and stays out of, waits here.
    if audit {
        common::stage("waiting for a weekly USB copy to finish");
        backup::no_weekly_copy()?;
        // Waited: a later failure is not said to be "while waiting" (deep check 314).
        common::stage("");
    }
    mounts(cfgpath, cfg, false)?;
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    let names = match plan {
        // An app left stopped or restarting is left out, so the others still get their
        // snapshot. One that runs is checked for health with the others (running_models),
        // with the files that check needs, and a failure there is tried again next night.
        Plan::Audit => apps_running(names(cfg)?, &mut notes, &|name| {
            model(cfg, name).and_then(|mut m| containers(name, &mut m).map(drop))
        })?,
        Plan::Update(c) => vec![c.app.clone()],
    };
    let folder = media.join(if audit { MONTHLY_FOLDER } else { UPDATE_FOLDER });
    // Password files go only into the encrypted archive when the backup key exists;
    // without it they stay in data.tar so the snapshot can still be restored.
    let sealing = secrets_key_ready(Path::new(SECRETS_KEY_DIR));
    let paths = snapshot_paths(&names, data, sealing);
    let mut retention = room(cfg, &folder, &names, &paths, audit)?;
    let run = format!("{}-{}", (common::now() * 1e6) as u128, std::process::id());
    common::directory(&folder, 0o700)?;
    let snapshot = folder.join(&run);
    common::directory(&snapshot, 0o700)?;
    clear_work(data);
    let work = work_dir(data, &run);
    common::directory(&data.join("backups/maintenance-work"), 0o700)?;
    common::directory(&work, 0o700)?;
    let (models, rows) = running_models(cfg, &names, &snapshot)?;
    // The media apps' connections, when the run touches a media app: the monthly check,
    // or an update of one of them. Immich and Nextcloud are in none, so a media app's
    // hiccup during their update never undoes it.
    let media_run = audit || common::media_services(cfg).contains(&names[0].as_str());
    let only = (!audit).then_some(names[0].as_str());
    let (media_run, waiting) = if media_run {
        first_media_check(cfgpath, cfg, only, &mut notes)?
    } else {
        (false, vec![])
    };
    no_other_writers(&rows, data, media, &paths)?;
    // The new version was downloaded by the daily check, while the apps ran: the
    // running apps, the snapshot and a rollback use the current images by their IDs. The
    // monthly check updates nothing: it starts the apps again as they were.
    pin_unpinned(data, &names, &models)?;
    let (updated, immich_files, nextcloud_step) = match plan {
        Plan::Audit => (models.clone(), None, None),
        Plan::Update(c) => {
            images_here(&c.model)?;
            (
                json!({ c.app.as_str(): c.model.clone() }),
                c.immich_files.clone(),
                c.nextcloud_step,
            )
        }
    };
    // Whether the app takes its saved login now: checked again after the update.
    let signed_in = match plan {
        Plan::Update(c) => signs_in(data, &c.app),
        Plan::Audit => None,
    };
    if !in_window() {
        return Err(night_ended(cfg, postponed, audit, data_root));
    }
    if audit {
        clear_night_ran_out(data_root);
    }
    common::directory(Path::new("/etc/nekoserver-backups"), 0o700)?;
    // The version an update installs, so a run cut off after its commit still marks it
    // installed (resume): it is not found and installed once more.
    let candidate = match plan {
        Plan::Update(c) => json!({"app": c.app, "sig": c.sig}),
        Plan::Audit => Value::Null,
    };
    save_journal(
        &json!({"format":"neko-maintenance-resume-v1","version":VERSION,"run":run,"kind":if audit {"audit"} else {"update"},"phase":"snapshot","snapshot":snapshot,"storage":cfg["storage"],"data_mount":cfg["data_mount"],"media_mount":cfg["media_mount"],"models":models,"containers":rows,"rehearsals":[],"candidate":candidate,"notes":notes}),
    )?;
    common::stage("stopping the apps so the snapshot is complete");
    stop(&rows)?;
    mounts(cfgpath, cfg, false)?;
    write_snapshot(cfg, &snapshot, &work, &names, &paths, sealing, &models)?;
    set_phase("backed_up")?;
    // The isolated restore test is the monthly check's: an update's snapshot is checked
    // by checksum (verify, above), so its rollback is safe, without the extra downtime.
    if audit {
        common::stage("testing that the snapshot can be restored");
        rehearsal(&snapshot, cfg, &models, &snapshot)?;
        common::atomic_json(
            &snapshot.join("restore-tests.json"),
            &json!({"status":"pass","method":"isolated containers started from extracted backups with HTTP probes; Immich and Nextcloud databases restored and checked by SQL","at":common::now()}),
        )?;
    }
    // An update waits for the next night when this one ended meanwhile. The monthly check
    // installs nothing: done here (the snapshot and its restore test passed), it starts
    // the apps again as they were, also past the night. Waiting would make it run again
    // every night (all apps stopped for hours), and each run, complete, would push the
    // earlier months' snapshots out of those kept.
    if !audit && !in_window() {
        return Err(Error::of(
            ErrorKind::NightEnded,
            "The night ended before the update could be installed. The app is started again on the version it had",
        ));
    }
    mounts(cfgpath, cfg, false)?;
    set_phase("updating")?;
    put_new_files(data, immich_files.as_deref(), nextcloud_step)?;
    common::stage(if audit {
        "starting the apps again"
    } else {
        "starting the updated apps"
    });
    // Originals have remained stopped since the consistent backup; no writes are lost.
    let wait = health_wait(cfg);
    let start = |file: &Path, name: &str| live(file, name);
    let check = |file: &Path, name: &str| {
        health(file, &format!("neko-{name}"), name, wait, false, &snapshot)
    };
    go_live(
        &names,
        &updated,
        &snapshot,
        &start,
        &check,
        || {
            if let Some((_, to)) = nextcloud_step {
                nextcloud_reached(&snapshot, to)?;
            }
            if signed_in == Some(true) {
                signed_in_again(data, &names[0])?;
            }
            if media_run {
                integrations(cfgpath, cfg, Some(&waiting), only)?;
            }
            mounts(cfgpath, cfg, false)
        },
        || {
            // Persist successful image identities for installer reruns and reboot reproducibility.
            for name in &names {
                write_override(cfg, name, &updated[name])?;
            }
            // Committed first, then the record that says so: a run cut off between the two
            // is finished as the installed update it is (resume writes the record), and one
            // cut off before both is undone with no record saying it was installed.
            set_phase("committed")?;
            common::atomic_json(
                &snapshot.join("result.json"),
                &json!({"status":"pass","updated_at":common::now(),"restore_test":if audit {"pass"} else {"not_run"},"snapshot":"hdd","images":updated}),
            )
        },
    )?;
    // The update is committed. Cleanup is best effort: a failure here must never be
    // mistaken for a failed update, and deletes only touch a re-verified USB drive.
    // Done while the journal still says "committed": checking the snapshots kept can
    // take long, and a run cut off here (a restart, the time limit) is then finished as
    // the installed update it is, not reported as a failure rolled back.
    retention["after_update"] = pruned_after(cfgpath, cfg, (data, media), &names[0], &run, audit);
    // The monthly check updated nothing, so no image was replaced.
    if !audit {
        retention["images_removed"] = json!(clean_images(cfg, &run, &names[0], &updated, &models)?);
    }
    let _ = common::atomic_json(&snapshot.join("retention.json"), &retention);
    finish(data, media, notes)
}
/// The media apps' connections, checked before the snapshot of a run that touches a media
/// app (`only`: the app an update updates; None for the monthly check). Ok((whether they
/// are checked again after the update, what the check found waiting for a person)). The
/// monthly check updates nothing: a connection that does not work is said in `notes`,
/// every app's snapshot is still taken, and it is not checked again after.
fn first_media_check(
    cfgpath: &Path,
    cfg: &Value,
    only: Option<&str>,
    notes: &mut Vec<String>,
) -> Result<(bool, Vec<String>)> {
    match integrations(cfgpath, cfg, None, only) {
        Ok(waiting) => Ok((true, waiting)),
        Err(e) if only.is_none() => {
            notes.push(e.to_string());
            Ok((false, vec![]))
        }
        Err(e) => Err(e),
    }
}
/// The snapshots kept, once the run is committed (`run`): the monthly check's (`audit`)
/// or app `app`'s updates', on the SSD (`data`) and the HDD (`media`). Best effort: the
/// report of what was removed, or why nothing was.
fn pruned_after(
    cfgpath: &Path,
    cfg: &Value,
    (data, media): (&Path, &Path),
    app: &str,
    run: &str,
    audit: bool,
) -> Value {
    // Each snapshot kept is read back from the drive first, which takes minutes on a big
    // one: said, so the log does not go quiet until the run ends.
    println!(
        "{}",
        if audit {
            "Checking the monthly snapshots that stay, then deleting older ones. Each is read back from the drive, which can take several minutes."
        } else {
            "Checking the update snapshots that stay, then deleting older ones. Each is read back from the drive, which can take several minutes."
        }
    );
    let pruned = mounts(cfgpath, cfg, false).and_then(|_| {
        if audit {
            prune_monthly(
                data,
                media,
                keep_snapshots(cfg),
                Some(run),
                &names_or_none(cfg)?,
            )
        } else {
            prune_updates(data, media, app, Some(run))
        }
    });
    pruned.unwrap_or_else(|e| json!({"status":"skipped","reason":e.to_string()}))
}
/// The monthly check's first step, before anything else: every backup copy compared
/// with its checksum (an update has no such step). When the last try's night ran out
/// before the apps could be stopped (checking every copy of a big library takes long),
/// the check waits a month so the snapshot is taken this time. Returns the run's notes
/// and whether the check was postponed.
fn checks_first(
    cfgpath: &Path,
    cfg: &Value,
    audit: bool,
    data_root: &Path,
) -> Result<(Vec<String>, bool)> {
    if !audit {
        return Ok((vec![], false));
    }
    if night_ran_out(data_root) {
        println!("The night ended during the file check in the last monthly check, so this one takes the snapshot first. The file check runs next month.");
        return Ok((
            vec!["The file check of every copy was moved to next month, because the night ended during it last time".to_string()],
            true,
        ));
    }
    Ok((check_copies(cfgpath, cfg)?, false))
}
/// Old snapshots tidied first (the monthly ones by keep_snapshots, an app's own update
/// snapshots by UPDATE_SNAPSHOTS), then each drive checked for room: the HDD for the
/// snapshot, the SSD (and the drive an app is kept on) for a rollback copy of the app
/// data, each keeping its reserve.
/// For the monthly check, unfinished monthly snapshots are removed to make room. Returns
/// the retention report.
fn room(
    cfg: &Value,
    folder: &Path,
    names: &[String],
    paths: &(Vec<String>, Vec<String>),
    audit: bool,
) -> Result<Value> {
    // Before measuring, so a folder du can't read is not reported under the step before
    // ("while waiting for a weekly USB copy at work to finish").
    common::stage("checking free space");
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    let setting = reserve_setting(cfg);
    let app_bytes = size(data, &paths.0)?;
    let media_bytes = size(media, &paths.1)?;
    let mut retention = if audit {
        prune_monthly(data, media, keep_snapshots(cfg), None, &names_or_none(cfg)?)?
    } else {
        prune_updates(data, media, &names[0], None)?
    };
    let (ssd, hdd) = space_needed(app_bytes, media_bytes, image_bytes(names)?, audit);
    // The USB drive is not used by monthly maintenance.
    let one = common::same_filesystem(data, media);
    let mut checks = space_checks(one, (data, ssd), (media, hdd));
    // An update of an app kept on another drive copies its rollback copy there too
    // (stage_on_drive), beside the folder there now. That drive often holds media that
    // fills it, so it needs only room for that copy, not the reserve.
    let own = if audit {
        None
    } else {
        common::installed_base(cfg, &names[0])?
    };
    checks.extend(own.as_deref().map(|base| {
        (
            base,
            app_bytes.saturating_add(1 << 30),
            "drive the app is stored on",
        )
    }));
    for (root, needed, what) in checks {
        let (mut have, drive) = drive_space(root)?;
        let own_drive = Some(root) == own.as_deref();
        let reserve = if own_drive {
            0
        } else {
            reserve_for(setting, drive)
        };
        let wanted = needed.saturating_add(reserve);
        if have < wanted && own_drive {
            return Err(Error::new(&filled(
                "There is not enough free space on the drive {app} is stored on ({folder}). The copy that lets NekoServer undo the update needs about {needed} GB, and {free} GB is free. Free up space on that drive",
                &[
                    ("app", &app_name(&names[0])),
                    ("folder", &Technical(root.display())),
                    ("needed", &wanted.div_ceil(1_000_000_000)),
                    ("free", &have.div_ceil(1_000_000_000)),
                ],
            )));
        }
        let snapshots_here = root == media;
        if have < wanted && snapshots_here && audit {
            have = make_room(media, &mut retention, wanted)?;
        }
        // An update: its own undone updates' snapshots (HDD) and their failed app data (SSD).
        while have < wanted && !audit {
            let before = retention["removed"].as_array().map_or(0, Vec::len);
            make_update_room(data, media, &names[0], &mut retention)?;
            if retention["removed"].as_array().map_or(0, Vec::len) == before {
                break;
            }
            have = drive_space(root)?.0;
        }
        if have < wanted {
            let unfinished = if snapshots_here {
                let runs = unfinished_runs(&retention);
                unfinished_note(folder, &runs, size(folder, &runs).unwrap_or(0))
            } else {
                String::new()
            };
            return Err(no_room(
                what,
                root,
                have,
                wanted,
                reserve,
                setting,
                &unfinished,
            ));
        }
    }
    Ok(retention)
}
/// The room checks of a run: the SSD for what it needs there, the HDD for what it needs
/// there; or, with both on one filesystem (one drive for everything, or the disk Linux
/// runs from), that one for the two together, so its free space is counted once.
fn space_checks<'a>(
    one: bool,
    (data, ssd): (&'a Path, u64),
    (media, hdd): (&'a Path, u64),
) -> Vec<(&'a Path, u64, &'static str)> {
    if one {
        vec![(media, ssd.saturating_add(hdd), "drive")]
    } else {
        vec![(data, ssd, "apps drive"), (media, hdd, "media drive")]
    }
}
fn no_room(
    what: &str,
    root: &Path,
    have: u64,
    wanted: u64,
    reserve: u64,
    setting: u64,
    unfinished: &str,
) -> Error {
    let gb = |b: u64| (b as f64 / 1e9).ceil() as u64;
    let sentence = if reserve < setting {
        "There is not enough free space on the {drive} ({folder}): about {needed} GB is needed for the snapshot, and {free} GB is free. This includes the {reserve} GB that NekoServer keeps free there (a fifth of the drive). Free up space on it"
    } else {
        "There is not enough free space on the {drive} ({folder}): about {needed} GB is needed for the snapshot, and {free} GB is free. This includes the {reserve} GB that NekoServer keeps free there (\"minimum_free_gb\" under \"maintenance\"). Free up space on it"
    };
    let said = filled(
        sentence,
        &[
            ("drive", &what),
            ("folder", &Technical(root.display())),
            ("needed", &gb(wanted)),
            ("free", &gb(have)),
            ("reserve", &gb(reserve)),
        ],
    );
    Error::new(&sentences(
        [said.as_str(), unfinished].iter().filter(|s| !s.is_empty()),
    ))
}
/// The apps the monthly check snapshots: those of `names` running as set up (`running`).
/// An app that is down (stopped, or restarting again and again) is left out and named in
/// `notes`, so it does not cost every other app its snapshot; when none runs, it fails.
fn apps_running(
    names: Vec<String>,
    notes: &mut Vec<String>,
    running: &dyn Fn(&str) -> Result<()>,
) -> Result<Vec<String>> {
    let (mut up, mut down) = (vec![], vec![]);
    for name in names {
        match running(&name) {
            Ok(_) => up.push(name),
            Err(e) => down.push(filled(
                "{app} was left out of the monthly snapshot. {reason}",
                &[("app", &app_name(&name)), ("reason", &e)],
            )),
        }
    }
    if up.is_empty() {
        return Err(Error::new(&sentences(&down)));
    }
    notes.extend(down);
    Ok(up)
}
/// The apps' models as they run now, each saved in the snapshot folder (`<app>-old.json`)
/// and checked to be healthy, with the containers to stop.
fn running_models(cfg: &Value, names: &[String], snapshot: &Path) -> Result<(Value, Vec<Value>)> {
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    let mut models = json!({});
    let mut rows = vec![];
    for name in names {
        let mut current = model(cfg, name)?;
        valid_model(&current, name, data, media, cfg)?;
        rows.extend(containers(name, &mut current)?);
        common::atomic_json(&snapshot.join(format!("{name}-old.json")), &current)?;
        models[name] = current;
    }
    common::atomic_json(&snapshot.join("config.json"), cfg)?;
    for name in names {
        health(
            &snapshot.join(format!("{name}-old.json")),
            &format!("neko-{name}"),
            name,
            30,
            false,
            snapshot,
        )?;
    }
    Ok((models, rows))
}
/// The night ended before anything stopped. The monthly check notes it, so the next one
/// puts the snapshot first; when even that was too short, it is a failure, so it is seen.
fn night_ended(cfg: &Value, postponed: bool, audit: bool, data_root: &Path) -> Error {
    if postponed {
        return Error::new(&filled(
            "{too_short} (now {hour}, at most 7)",
            &[
                ("too_short", &NIGHT_TOO_SHORT),
                (
                    "hour",
                    &cfg["maintenance"]["night_end_hour"].as_i64().unwrap_or(6),
                ),
            ],
        ));
    }
    if audit {
        mark_night_ran_out(data_root);
    }
    Error::of(ErrorKind::NightEndedBeforeStop, NIGHT_BEFORE_STOP)
}
fn set_phase(phase: &str) -> Result<()> {
    let mut journal = load(Path::new(*JOURNAL))?;
    journal["phase"] = json!(phase);
    save_journal(&journal)
}
/// The snapshot of the stopped apps: their data and settings, the password files
/// (encrypted when there is a backup key), their images, and a manifest with every
/// checksum, checked once written.
fn write_snapshot(
    cfg: &Value,
    snapshot: &Path,
    work: &Path,
    names: &[String],
    paths: &(Vec<String>, Vec<String>),
    sealing: bool,
    models: &Value,
) -> Result<()> {
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    common::stage("writing the snapshot");
    let exclude: &[&str] = if sealing { &SEALED_EXCLUDES } else { &[] };
    tar(data, &paths.0, &snapshot.join("data.tar"), exclude)?;
    tar(media, &paths.1, &snapshot.join("media.tar"), &[])?;
    let password_files = seal_as_decided(data, snapshot, Path::new(SECRETS_KEY_DIR), sealing)?;
    if password_files == "unencrypted_in_data_tar" {
        println!("There was no backup key when this snapshot began, so it holds the app password files unencrypted, inside data.tar (only the administrator can read it). To encrypt them from now on, choose a backup password: sudo python3 backup_secrets.py --setup");
    }
    if sealing {
        // data.tar left these out; keep a private SSD copy so a failed update can be
        // rolled back unattended (the encrypted copy needs the sudo password).
        let mut journal = load(Path::new(*JOURNAL))?;
        journal["sealed_copy"] = json!(save_sealed_copy(data, work)?);
        save_journal(&journal)?;
    }
    let mut images = std::collections::BTreeSet::new();
    for m in models.as_object().unwrap().values() {
        for v in m["services"].as_object().unwrap().values() {
            images.insert(string(v, "image")?.to_string());
        }
    }
    let image_archive = snapshot.join("images.tar");
    let image_name = image_archive.to_string_lossy();
    let mut image_args = vec!["image", "save", "--output", &image_name];
    image_args.extend(images.iter().map(String::as_str));
    let mut size_args = vec!["image", "inspect", "--format", "{{.Size}}"];
    size_args.extend(images.iter().map(String::as_str));
    // Sizes Docker cannot give: the save then fails at once anyway.
    let bytes = docker(&size_args).map_or(0, |sizes| {
        sizes
            .lines()
            .filter_map(|l| l.trim().parse::<u64>().ok())
            .sum()
    });
    if let Err(e) = docker_within(&image_args, images_limit(bytes)) {
        remove_partial_save(snapshot);
        return Err(e);
    }
    fs::File::open(&image_archive)?.sync_all()?;
    let kind = if snapshot
        .parent()
        .is_some_and(|p| p.ends_with(MONTHLY_FOLDER))
    {
        "monthly"
    } else {
        "update"
    };
    // Which apps drive the snapshot was made from (origin.rs): one from before the drive
    // was replaced is kept by the monthly retention (monthly_held).
    let origin = apps_origin(data).map_or(Value::Null, |now| json!(now.id));
    let mut manifest = json!({"format":"neko-maintenance-v1","kind":kind,"apps":names,"version":VERSION,"created_at":common::now(),"origin":origin,"storage":cfg["storage"],"paths":{"data":paths.0,"media":paths.1},"sha256":{"data":common::digest(&snapshot.join("data.tar"))?,"media":common::digest(&snapshot.join("media.tar"))?,"images":common::digest(&image_archive)?},"password_files":password_files});
    if password_files == "encrypted" {
        // The archive and the key copy and certificate that open it: a damaged key would
        // otherwise only show up at a restore, as a "wrong password".
        for (key, name) in [
            ("secrets", SECRETS_ARCHIVE),
            ("secrets_key", SECRETS_KEY),
            ("secrets_cert", SECRETS_CERT),
        ] {
            manifest["sha256"][key] = json!(common::digest(&snapshot.join(name))?);
        }
    }
    common::atomic_json(&snapshot.join("manifest.json"), &manifest)?;
    verify(snapshot).map(drop)
}
/// The files of the new version, into the app's settings folder: a new Immich release's
/// .env and compose file, the tag of an approved Nextcloud major (so later updates and
/// setup runs stay on it; the snapshot covers these files).
fn put_new_files(
    data: &Path,
    immich_files: Option<&Path>,
    nextcloud_step: Option<(u64, u64)>,
) -> Result<()> {
    if let Some(folder) = immich_files {
        for name in [".env", "compose.yaml"] {
            common::atomic(
                &data.join("compose/immich").join(name),
                &common::bytes(&folder.join(name), 500000)?,
                0o600,
            )?;
        }
    }
    if let Some((from, to)) = nextcloud_step {
        for name in ["compose.yaml", "managed.json"] {
            let path = data.join("compose/nextcloud").join(name);
            if path.exists() {
                let text = String::from_utf8_lossy(&common::bytes(&path, 500000)?).to_string();
                common::atomic(&path, retag_nextcloud(&text, from, to).as_bytes(), 0o600)?;
            }
        }
    }
    Ok(())
}
/// After `app`'s update: the images nothing will use again are removed (its own from
/// two updates ago, and the record's), never another app's way back (what its last
/// update replaced) nor a version the daily check downloaded for a later night. Read
/// before the old snapshots are tidied; the record on the SSD (OLD_IMAGES) also names
/// those whose run folders are gone. Returns the IDs removed.
fn clean_images(
    cfg: &Value,
    run: &str,
    app: &str,
    updated: &Value,
    models: &Value,
) -> Result<Vec<String>> {
    let data = Path::new(string(cfg, "data_mount")?);
    let media = Path::new(string(cfg, "media_mount")?);
    let mut older = previous_images(media, run, app);
    older.extend(recorded_images(data));
    let others: Vec<String> = names(cfg)?.into_iter().filter(|n| n != app).collect();
    let stay = still_needed(data, media, run, &others);
    let waiting: Vec<String> = older.intersection(&stay).cloned().collect();
    older.retain(|id| !stay.contains(id));
    let own = own_repositories(updated, &image_tags);
    let removed = prune_images(&older, updated, models, &|id| {
        image_tags(id).is_some_and(|tags| only_ours(&tags, &own))
            && docker(&["image", "rm", id]).is_ok()
    });
    let mut recorded = still_recorded(&older, &removed, models, &|id| image_tags(id).is_some());
    // Still needed now (a version waiting, another app's way back, a pinned one), but
    // noted, so the daily check removes them once they are not.
    recorded.extend(waiting);
    if let Err(e) = save_recorded_images(data, &recorded) {
        println!("{}", filled(
            "NekoServer couldn't save its list of replaced app versions for the next clean-up: {error}",
            &[("error", &e)],
        ));
    }
    if !removed.is_empty() {
        println!(
            "{}",
            counted(
                removed.len(),
                &Forms::new(
                    "NekoServer deleted {count} old app version that nothing uses any more. Each snapshot that is kept still holds its own.",
                    "NekoServer deleted {count} old app versions that nothing uses any more. Each snapshot that is kept still holds its own.",
                ),
                &[],
            )
        );
    }
    Ok(removed)
}
/// The run is over: its journal goes, saved passwords in old snapshots are blanked.
fn finish(data: &Path, media: &Path, notes: Vec<String>) -> Result<Vec<String>> {
    fs::remove_file(*JOURNAL)?;
    fs::File::open(Path::new(*JOURNAL).parent().unwrap())?.sync_all()?;
    scrub_all(media);
    clear_work(data);
    Ok(notes)
}
pub fn run(a: &Args, recover: bool) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    private(&cfgpath)?;
    let cfg = load(&cfgpath)?;
    let data = common::mount_path(string(&cfg, "data_mount")?)?;
    if recover && nothing_to_finish(&data) {
        // At every boot, and when setup enables this: nothing to finish, so no wait for
        // the lock a nightly backup may hold for hours.
        return Ok(());
    }
    mounts(&cfgpath, &cfg, false)?;
    // Read before the run writes its own report: how many nights running it failed.
    let tried = retries_made(&common::json(
        &data.join("reports/jobs/maintenance.json"),
        common::REPORT_LIMIT,
    ));
    // A failed run comes back the next night (a few nights), not next month: a month
    // without a verified snapshot and the updates is too long for a passing trouble.
    let retried = |failure: Error| -> Error {
        Error::new(&sentences([
            failure.to_string(),
            retry_next_night(&cfg, &cfgpath, &data, tried),
        ]))
    };
    // A night that fails before its report opens is still reported and still gets its
    // next night; otherwise the dashboard would keep saying "tries again on <the night
    // that failed>", and the next try would be next month.
    // The month's system updates come only after a check that passed (system_update.rs):
    // a check that did not pass says they were not installed, since on a Linux that
    // updates only as a whole this night is its only one for them.
    let updates_wait = || {
        if crate::system_update::wanted(&cfg, crate::system_update::Kind::All) {
            crate::system_update::not_started(
                crate::system_update::Kind::All,
                &cfgpath,
                &data,
                SYSTEM_UPDATES_WAIT,
            );
        }
    };
    let reported = |why: Error| -> Result<()> {
        updates_wait();
        backup::execute_with(Some(&data), "maintenance", &cfgpath, || Err(why)).map_err(retried)
    };
    let lock = data.join("installer/recovery.lock");
    let _lock = if recover && hourly_retry() {
        // The hourly retry of an unfinished update: when another job holds the lock (the
        // monthly run itself, a backup), it simply tries again next hour.
        match common::lock(&lock) {
            Ok(held) => held,
            Err(_) => {
                println!("Another NekoServer task is running. NekoServer tries to finish the unfinished update again in an hour.");
                return Ok(());
            }
        }
    } else if recover {
        common::lock_wait(&lock, std::time::Duration::from_secs(3 * 3600))?
    } else {
        // Setup holds this lock too, also while it waits at a question: after half an
        // hour the month's run gives way (it would take the night) and comes back the
        // next night, instead of failing and paging you.
        // ... and to a Drives job, an upgrade or a drive move the same way.
        match common::nightly_lock_wait(&lock, std::time::Duration::from_secs(3 * 3600), SETUP_WAIT)
        {
            Ok(held) => held,
            Err(e) if common::postponed(&e) => {
                return Err(e.reworded(&sentences([
                    common::POSTPONED,
                    &again_next_night(&cfg).words,
                ])))
            }
            Err(e) => return reported(e),
        }
    };
    let installed = committed();
    // Read before resume() finishes the run and removes the journal: where it was cut
    // off, and whose run it is (the monthly check's "audit", an app's "update").
    let journal = load(Path::new(*JOURNAL)).unwrap_or_default();
    let cut_in = journal["phase"].as_str().map(str::to_string);
    let ours = |kind: &str| journal["kind"].as_str().is_none_or(|k| k == kind);
    let unwell = match resume_unwell(&cfgpath, &cfg) {
        Ok(unwell) => unwell,
        Err(e) if recover => {
            // A night job's stop step (systemd sets SERVICE_RESULT only there) that cannot
            // finish it either: a newer release that is due finishes it first (upgrade.py);
            // without it the server would stay stuck. Started from here, the last step of
            // the night, which hands the lock over to it (start_release) and ends at once.
            if std::env::var_os("SERVICE_RESULT").is_some() && night(&cfg) {
                if let Some(tag) = crate::updates::release_due(&cfg, &data, common::now()) {
                    start_release(&cfg, &tag);
                    drop(_lock);
                }
            }
            return Err(e);
        }
        Err(e) => return reported(e),
    };
    // An app update put right at last, here or by the monthly check's own way back: its
    // report says so, never the monthly check's.
    if ours("update") {
        if let Err(e) = finish_report(
            &data.join("reports/jobs/updates.json"),
            installed,
            cut_in.as_deref(),
            unwell.as_deref(),
            true,
            &Value::Null,
        ) {
            return if recover { Err(e) } else { reported(e) };
        }
    }
    if recover {
        let report = data.join("reports/jobs/maintenance.json");
        // The running report carries the count of the nights tried so far (running_row).
        let tried = load(&report).map_or(0, |r| r["retries"].as_u64().unwrap_or(0));
        // Only the report of the run the journal belongs to: an app update put right must
        // never rewrite the monthly check's own failure, nor the other way round.
        let cut_off = ours("audit")
            && finish_report(
                &report,
                installed,
                cut_in.as_deref(),
                unwell.as_deref(),
                false,
                &journal["notes"],
            )?;
        // A monthly check cut off before its manifest, whose apps run again now.
        if let (true, Ok(media)) = (ours("audit"), string(&cfg, "media_mount")) {
            remove_unrestorable(&journal, Path::new(media));
        }
        // A monthly check cut off after its commit passed: the month's system updates
        // start now, while the night lasts, as they do at the end of a run. Cut off before
        // it passed, they are not installed, and that is said.
        if installed && ours("audit") {
            retry_not_needed(Path::new("/etc/systemd/system"), &systemctl);
        }
        if installed
            && ours("audit")
            && crate::system_update::wanted(&cfg, crate::system_update::Kind::All)
        {
            crate::system_update::start(
                crate::system_update::Kind::All,
                &cfgpath,
                &data,
                night(&cfg),
            );
        } else if cut_off {
            updates_wait();
        }
        if cut_off {
            // Stopped by its time limit before the snapshot: checking every copy took
            // too long, so the next run puts the snapshot first.
            if cut_in.is_none() && std::env::var("SERVICE_RESULT").is_ok_and(|r| r == "timeout") {
                mark_night_ran_out(&data);
            }
            retry_next_night(&cfg, &cfgpath, &data, tried);
        }
        return Ok(());
    }
    // The wait for the lock may have used the night up: nothing broke, it runs the next
    // night.
    if !night(&cfg) {
        updates_wait();
        return backup::execute_with(Some(&data), "maintenance", &cfgpath, || {
            Ok(backup::Outcome {
                partial: Some(json!([filled(
                    "The monthly check was not started: it runs only at night, and the night was over before it could start. {next}",
                    &[("next", &again_next_night(&cfg).words)],
                )])),
            })
        });
    }
    // The night ran out before the check passed: it is tried again the next night.
    let mut again = false;
    let result = backup::execute_with(Some(&data), "maintenance", &cfgpath, || {
        no_upgrade()?;
        let failure = match transaction(&cfgpath, &cfg, &Plan::Audit) {
            Ok(deferred) if deferred.is_empty() => return Ok(backup::Outcome::default()),
            // Updated, with one part left for next month (a new Immich release that
            // could not be checked): done in part, and the dashboard says which.
            Ok(deferred) => {
                return Ok(backup::Outcome {
                    partial: Some(json!(deferred)),
                })
            }
            Err(failure) => failure,
        };
        // The step it was at, before putting things right moves on to others.
        let step = common::current_stage();
        // Said first, so the reason survives whatever happens while putting things right.
        println!("The monthly check stopped: {failure}");
        let installed = committed();
        let journal = load(Path::new(*JOURNAL)).unwrap_or_default();
        let unwell = match resume_unwell(&cfgpath, &cfg) {
            Ok(unwell) => unwell,
            // The check passed and stands: the resume service opens the apps once this
            // run ends, so it is not a failure to try again the next night.
            Err(e) if installed => {
                return Ok(backup::Outcome {
                    partial: Some(json!([filled(
                        "{failure}. Then: {error}. The apps open again when this run ends",
                        &[("failure", &failure), ("error", &e)]
                    )])),
                })
            }
            Err(e) => return Err(way_back_failed(&failure, &e, false)),
        };
        tidy_after_failure(&cfg);
        if let Ok(media) = string(&cfg, "media_mount") {
            remove_unrestorable(&journal, Path::new(media));
        }
        if installed {
            // The check passed and its apps are now open again: a success, with what it
            // left out (the journal keeps its notes).
            println!("The monthly check passed. Opening the apps again needed a second try.");
            let notes = &journal["notes"];
            return Ok(backup::Outcome {
                partial: notes
                    .as_array()
                    .is_some_and(|n| !n.is_empty())
                    .then(|| notes.clone()),
            });
        }
        if night_was_over(&failure) {
            // The night ran out: after the snapshot and its restore test (only the update
            // waits), or before the apps were stopped (no snapshot either, said as it is).
            // Done in part, not failed: the next run goes on from there.
            let said = failure.to_string();
            // What the night left undone is taken up again the next night, not next month.
            again = true;
            return Ok(backup::Outcome {
                partial: Some(json!([sentences([said, again_next_night(&cfg).words])])),
            });
        }
        // The monthly check installs nothing, so a failure never undid an update.
        let failure = match unwell {
            None => too_slow_said(failure, &step),
            Some(_) => failure,
        };
        Err(with_notes(
            &failed_run(failure, None, unwell).0,
            &journal["notes"],
        ))
    });
    // The system's own updates, all within this Linux version (system_update.rs):
    // after the month's snapshot and restore test went well, while the night lasts,
    // as their own job; not while its apps wait to be opened again (system_update::start).
    if result.is_err() || again {
        updates_wait();
    }
    match result {
        Err(failure) if !common::postponed(&failure) => Err(retried(failure)),
        Ok(()) => {
            if !again {
                retry_not_needed(Path::new("/etc/systemd/system"), &systemctl);
            }
            if !again && crate::system_update::wanted(&cfg, crate::system_update::Kind::All) {
                crate::system_update::start(
                    crate::system_update::Kind::All,
                    &cfgpath,
                    &data,
                    night(&cfg),
                );
            }
            Ok(())
        }
        other => other,
    }
}
/// A monthly check stopped because a step took longer than its time limit (a slow or busy
/// drive), once its apps run again and are well: said for you, with the step it was at
/// (`step`), that nothing was changed, and that nothing is needed unless it happens again.
/// Any other failure is said as it is.
fn too_slow_said(failure: Error, step: &str) -> Error {
    if !common::took_too_long(&failure) {
        return failure;
    }
    let sentence = match step {
        "" => "The monthly check stopped: {failure}. The apps were started again, unchanged. You don't need to do anything unless this happens again",
        _ => "The monthly check stopped at this step: {step}. The reason: {failure}. The apps were started again, unchanged. You don't need to do anything unless this happens again",
    };
    Error::new(&filled(sentence, &[("step", &step), ("failure", &failure)]))
}
/// Said of the month's system updates when the monthly check before them did not pass.
const SYSTEM_UPDATES_WAIT: &str = "The Linux updates were not installed. They come after the monthly check, and it did not pass this time. They wait for the next monthly check that passes";
/* ---------- weekly app updates (updates.rs keeps the versions found) ---------- */

/// The USB drive's lock and the backups' one, for an app update. A weekly USB copy holds
/// the USB lock and then takes the backups' lock for its Nextcloud database copy; the
/// monthly run holds the backups' lock and then waits for the USB lock. Holding one while
/// waiting for the other would make one of them wait hours for the other. So: the USB lock
/// (waited for, holding nothing), then the backups' lock only if it is free at once;
/// otherwise the USB lock goes back, the backups' lock is waited for (holding nothing),
/// let go, and it starts again.
fn both_locks<U, R>(
    _data: &Path,
    usb: impl Fn() -> Result<U>,
    try_backups: impl Fn() -> Result<R>,
    wait_backups: impl Fn() -> Result<R>,
) -> Result<(U, R)> {
    for _ in 0..12 {
        let held = usb()?;
        if let Ok(backups) = try_backups() {
            return Ok((held, backups));
        }
        drop(held);
        drop(wait_backups()?);
    }
    Err(Error::new(
        "The app updates were not started, because another NekoServer task kept the backups or the USB backup drive busy. They run at their next time",
    ))
}
/// The backups' shared lock, as the monthly run takes it: setup holding it for half an
/// hour postpones the job (it is not a failure, and it runs at its next time).
pub(crate) fn job_lock(data: &Path) -> Result<fs::File> {
    job_lock_within(data, Duration::from_secs(3 * 3600))
}
/// `job_lock`, waited for at most `max`.
pub(crate) fn job_lock_within(data: &Path, max: Duration) -> Result<fs::File> {
    common::nightly_lock_wait(&data.join("installer/recovery.lock"), max, SETUP_WAIT)
}
const UNFINISHED_UPDATE: &str = "An earlier app update is not finished yet, so NekoServer neither checks for updates nor installs any. To finish it: sudo systemctl start nekoserver-maintenance-resume.service";
/// A NekoServer upgrade at work or cut off (upgrade.py keeps this record): no app update,
/// check or monthly run starts until it is over, so the two never overlap.
pub(crate) static UPGRADE_JOURNAL: std::sync::LazyLock<&str> =
    std::sync::LazyLock::new(|| crate::common::journal("upgrade"));
const UPGRADING: &str = "A NekoServer upgrade is running, stopped half way or couldn't be undone, so this task waits for its next time. The NekoServer upgrade section of the Updates page shows its progress and what to do";
/// A move of the SSD or the HDD to a new drive at work or cut off (migrate.py).
pub(crate) const MIGRATE_JOURNAL: &str = "/etc/nekoserver-backups/migrate.json";
/// Only the terminal's whole-drive move (migrate.py) writes this record: a change on the
/// Drives page keeps its own and is finished with its Try again (storage_jobs.py).
const MOVING: &str = "Your apps drive or media drive is being moved to a new drive, or that move stopped half way, so this task waits for its next time. The move was started in a terminal, not on the Drives page. If it stopped, finish it with this command in the NekoServer folder: sudo python3 migrate.py resume";
pub(crate) fn no_upgrade() -> Result<()> {
    if Path::new(*UPGRADE_JOURNAL).exists() {
        return Err(Error::new(UPGRADING));
    }
    if Path::new(MIGRATE_JOURNAL).exists() {
        return Err(Error::new(MOVING));
    }
    Ok(())
}
/// Every image of `model` (pinned by ID) is still on this PC.
fn images_here(model: &Value) -> Result<()> {
    for (service, v) in model["services"].as_object().into_iter().flatten() {
        let image = v["image"].as_str().unwrap_or("");
        if !image_id(image) || docker(&["image", "inspect", "--format", "{{.Id}}", image]).is_err()
        {
            return Err(Error::new(&filled(
                "The new version that the daily check downloaded for {service} is no longer on your server. The next check downloads it again",
                &[("service", &Technical(service))],
            )));
        }
    }
    Ok(())
}
/// What `account-setup.py signin` answered, by its exit code.
#[derive(Debug, PartialEq)]
enum Signin {
    Yes,
    Refused,
    /// The app is not running, gave no answer in time, or said "not ready" while it
    /// restarts: that says nothing about its login, so it is asked again.
    NotChecked,
    /// The app runs but answered the sign-in with its own server error: asked again, as
    /// it may only be busy, and taken as refused when it does so on every try.
    ServerError,
    /// No saved login to try, or the tool could not run.
    Unknown,
}
fn signin_answer(code: i32) -> Signin {
    match code {
        0 => Signin::Yes,
        1 => Signin::Refused,
        4 => Signin::NotChecked,
        5 => Signin::ServerError,
        _ => Signin::Unknown,
    }
}
/// How many times an app that could not be checked, or gave a server error, is asked, a
/// minute apart.
const SIGNIN_TRIES: u32 = 3;
/// Whether `app` takes its saved login (account-setup.py signin, of this release): Some
/// answer, or None when there is no saved login to try (accounts off, or none for it),
/// the tool is not there, or the app could not be checked on any try. Read-only:
/// nothing is made or changed in the app.
fn signs_in(data: &Path, app: &str) -> Option<bool> {
    let release = data.join(format!("installer/releases/v{VERSION}"));
    let tool = release.join("account-setup.py");
    let settings = release.join("config.json");
    if !tool.is_file() || !settings.is_file() {
        return None;
    }
    for attempt in 1..=SIGNIN_TRIES {
        let (code, said) = common::probe(
            &[
                "python3",
                // No environment or user packages; the tool's own folder holds its modules.
                "-Es",
                &tool.to_string_lossy(),
                "signin",
                app,
                "--config",
                &settings.to_string_lossy(),
            ],
            300,
        );
        let last = said.trim().lines().last().unwrap_or("").to_string();
        match signin_answer(code) {
            Signin::Yes => return Some(true),
            Signin::NotChecked | Signin::ServerError if attempt < SIGNIN_TRIES => {
                println!(
                    "{}",
                    filled(
                        "{app}: {answer}. NekoServer tries to sign in again in a minute.",
                        &[("app", &app_name(app)), ("answer", &last)]
                    )
                );
                std::thread::sleep(std::time::Duration::from_secs(60));
            }
            Signin::Refused | Signin::ServerError => {
                let why = if last.is_empty() {
                    "It refused the saved login"
                } else {
                    &last
                };
                println!("{app}: {why}");
                return Some(false);
            }
            Signin::NotChecked | Signin::Unknown => return None,
        }
    }
    None
}
/// After an update: the app took its saved login before it, so it must take it now. A
/// refusal, or a server error on every try, undoes the update; a login that could not be
/// checked keeps it, as it passed its health check.
fn signed_in_again(data: &Path, app: &str) -> Result<()> {
    match signs_in(data, app) {
        Some(true) => {
            println!(
                "{}",
                filled(
                    "NekoServer signed in to {app} with its saved login after the update.",
                    &[("app", &app_name(app))]
                )
            );
            Ok(())
        }
        None => {
            println!("{}", filled(
                "NekoServer couldn't check {app}'s saved login after the update. The update is kept.",
                &[("app", &app_name(app))],
            ));
            Ok(())
        }
        Some(false) => Err(Error::new(&filled(
            "After the update, {app} no longer accepts its saved login. It did before the update",
            &[("app", &app_name(app))],
        ))),
    }
}
/// The service that stands for the app: its version is the one shown.
fn main_service(app: &str) -> &str {
    if app == "immich" {
        "immich-server"
    } else {
        app
    }
}
/// How a version found is shown: an Immich release, a Nextcloud major, the image's own
/// version label, or the day its image was built.
fn version_of(
    app: &str,
    model: &Value,
    release: Option<&str>,
    step: Option<(u64, u64)>,
) -> crate::updates::Version {
    if let Some(tag) = release {
        return crate::updates::Version::label(tag);
    }
    if let Some((_, to)) = step {
        return crate::updates::Version::label(&format!("{to} (a new major version you approved)"));
    }
    let image = model["services"][main_service(app)]["image"]
        .as_str()
        .unwrap_or("");
    image_version(image, true)
}
/// How the image `image` (a tag or an ID) is shown: its version label when that is the
/// maker's own version (`labelled`), else the day it was built.
fn image_version(image: &str, labelled: bool) -> crate::updates::Version {
    let inspect = |format: &str| docker(&["image", "inspect", "--format", format, image]).ok();
    shown_version(&inspect, labelled)
}
/// `image_version` from the image's fields as `inspect` reads them.
fn shown_version(
    inspect: &dyn Fn(&str) -> Option<String>,
    labelled: bool,
) -> crate::updates::Version {
    let label = labelled
        .then(|| inspect("{{index .Config.Labels \"org.opencontainers.image.version\"}}"))
        .flatten()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty() && s != "<no value>");
    match label {
        Some(label) => crate::updates::Version::label(&label),
        None => {
            let built = inspect("{{.Created}}").unwrap_or_default();
            crate::updates::Version::built(&format!(
                "new build of {}",
                built.trim().get(..10).unwrap_or("an unknown day")
            ))
        }
    }
}
/// `update-check` (daily, while the apps run): look for a new version of each app,
/// download it, and note it with the day it was first seen. Nothing is stopped or
/// changed: the weekly update installs a version once it has settled.
/// `check-compose --config <settings> --app <name> --model <file>`: an app's Compose
/// model (as `docker compose config --format json` gives it) checked with the update's
/// own rules (valid_model), for setup to use before it first starts an app, so the rules
/// exist once. Says "ok", or fails with the reason.
pub fn check_compose(a: &Args) -> Result<()> {
    if let (Ok(upload), Ok(database)) = (a.path("upload"), a.path("database")) {
        // A snapshot's Immich file (setup's recovery_tools.validate_model asks this).
        let model = common::json_from(&a.path("model")?, 4_000_000)?;
        snapshot_ok(&model, &upload, &database)?;
        println!("ok");
        return Ok(());
    }
    let cfg = common::json(&a.path("config")?, 2_000_000);
    let app = a.get("app")?;
    if !["immich", "nextcloud"].contains(&app) && !MEDIA.contains(&app) {
        return Err(Error::new(
            "NekoServer can't check the settings of this app",
        ));
    }
    let model = common::json_from(&a.path("model")?, 4_000_000)?;
    let data = common::mount_path(string(&cfg, "data_mount")?)?;
    let media = common::mount_path(string(&cfg, "media_mount")?)?;
    valid_model(&model, app, &data, &media, &cfg)?;
    volumes_ours(app, &model)?;
    println!("ok");
    Ok(())
}
pub fn check_updates(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    private(&cfgpath)?;
    let cfg = load(&cfgpath)?;
    let data = common::mount_path(string(&cfg, "data_mount")?)?;
    let media = common::mount_path(string(&cfg, "media_mount")?)?;
    mounts(&cfgpath, &cfg, false)?;
    let _lock = job_lock(&data)?;
    backup::execute_with(Some(&data), "update_check", &cfgpath, || {
        no_upgrade()?;
        let release = look_for_release(&cfg, &data)?;
        if Path::new(*JOURNAL).exists() {
            return Err(Error::new(UNFINISHED_UPDATE));
        }
        mounts(&cfgpath, &cfg, false)?;
        let mut notes = look_for_updates(&cfg, &data, &media)?;
        notes.extend(release);
        Ok(backup::Outcome {
            partial: (!notes.is_empty()).then(|| json!(notes)),
        })
    })
}
/// Folders under the SSD's updates folder: major-version notices for the dashboard, and
/// the work folder a new Immich release's files are checked in.
const NOTES: &str = "notes";
const WORK: &str = "work";
fn look_for_updates(cfg: &Value, data: &Path, media: &Path) -> Result<Vec<String>> {
    let names = names_or_none(cfg)?;
    let mut models = json!({});
    for name in &names {
        models[name] = model(cfg, name)?;
    }
    // An app never updated yet is pinned to what it runs now, so a later setup run never
    // starts the downloaded version untested.
    if !pin_unpinned(data, &names, &models)?.is_empty() {
        for name in &names {
            models[name] = model(cfg, name)?;
        }
    }
    let root = data.join(crate::updates::FOLDER);
    common::directory(&root, 0o700)?;
    let (notes, work) = (root.join(NOTES), root.join(WORK));
    for folder in [&notes, &work] {
        if fs::symlink_metadata(folder).is_ok() {
            fs::remove_dir_all(common::safe(folder)?)?;
        }
        common::directory(folder, 0o700)?;
    }
    let mut pending = crate::updates::pending(data);
    let settle = crate::updates::settle_days(cfg);
    let mut said = vec![];
    for name in &names {
        // Never a download for an app not pinned by image ID: it would move the app's tag
        // to an image setup would then start untested.
        if !pinned_by_id(data, name, &models[name.as_str()]) {
            said.push(filled(
                "NekoServer did not check {app} for updates, because it couldn't note the version that is installed now. Check that {app} is running",
                &[("app", &app_name(name))],
            ));
            continue;
        }
        // Docker keeps the images on the SSD: a download that would leave it with less
        // than the reserve waits (the next check looks again), as an update would.
        if let Some(why) = no_download_room(cfg, data, name, drive_space(data), image_bytes) {
            println!(
                "{}",
                filled(
                    "{app}: {why} The next check tries again.",
                    &[("app", &app_name(name)), ("why", &why)]
                )
            );
            said.push(filled(
                "{app}: {why}",
                &[("app", &app_name(name)), ("why", &why)],
            ));
            continue;
        }
        let (updated, immich_files, step, deferred) = match download_updates(
            cfg,
            std::slice::from_ref(name),
            data,
            media,
            &notes,
            &work,
        ) {
            Ok(found) => found,
            Err(e) => {
                println!("{}", filled(
                    "NekoServer couldn't check {app} for updates: {error}. The next check tries again.",
                    &[("app", &app_name(name)), ("error", &e)],
                ));
                said.push(not_looked_for(name, &e.to_string()));
                continue;
            }
        };
        // A new Immich release that could not be looked up or checked: the version built
        // from its current files says nothing about what waits, so the waiting one stays.
        let looked_up = deferred.is_empty();
        said.extend(deferred);
        let candidate = &updated[name.as_str()];
        let current = &models[name.as_str()];
        let running = match name.as_str() {
            "immich" => immich_release(&data.join("compose/immich")).ok(),
            _ => None,
        };
        let now = version_of(name, current, running.as_deref(), None);
        crate::updates::note_installed(&mut pending, name, &now, common::now());
        if !looked_up {
            continue;
        }
        let sig = crate::updates::signature(candidate);
        if sig == crate::updates::signature(current) {
            crate::updates::forget(data, &mut pending, name)?;
            continue;
        }
        let release = match &immich_files {
            Some(folder) => Some(immich_release(folder)?),
            None => None,
        };
        let version = version_of(name, candidate, release.as_deref(), step);
        save_candidate(
            data,
            name,
            &sig,
            candidate,
            immich_files.as_deref(),
            release.as_deref(),
            step,
        )?;
        note_found(data, &mut pending, name, (&sig, &version), settle)?;
    }
    let mut shown = names.clone();
    shown.extend(parts::look(cfg, data, &mut pending, settle, &mut said)?);
    crate::updates::forget_all_but(data, &mut pending, &shown)?;
    crate::updates::save_pending(data, &pending)?;
    let _ = fs::remove_dir_all(common::safe(&work)?);
    // The images of versions no longer waiting (a newer one replaced them, the app runs
    // them now, setup changed the app): removed now, not only after an update installs.
    let removed = clean_downloads(data, media, &models, &names);
    if !removed.is_empty() {
        println!("{}", counted(
            removed.len(),
            &Forms::new(
                "NekoServer deleted {count} downloaded app version that no waiting update needs any more.",
                "NekoServer deleted {count} downloaded app versions that no waiting update needs any more.",
            ),
            &[],
        ));
    }
    Ok(said)
}
/// The version `found` of `app` noted in `pending` (updates::record), and said in the
/// check's log when it is new: when it installs by itself, or that a new major waits for
/// the owner.
fn note_found(
    data: &Path,
    pending: &mut Value,
    app: &str,
    found: (&str, &crate::updates::Version),
    settle: u64,
) -> Result<()> {
    let version = found.1;
    if crate::updates::record(data, pending, app, found, common::now(), settle)? {
        let said = if crate::updates::major_jump(pending, app, &version.saved()) {
            filled(
                "{app}: {version} is available. It is a new major version, so it is installed only if you choose it on the Updates page",
                &[("app", &shown_name(app)), ("version", &Technical(&version.shown))],
            )
        } else {
            counted(
                settle,
                &Forms::new(
                    "{app}: {version} is available. It is installed on an update night after it has waited {count} day, or sooner if you choose that on the Updates page",
                    "{app}: {version} is available. It is installed on an update night after it has waited {count} days, or sooner if you choose that on the Updates page",
                ),
                &[("app", &shown_name(app)), ("version", &Technical(&version.shown))],
            )
        };
        println!("{said}");
    }
    Ok(())
}
/// NekoServer's own releases: the newest one on the server's channel, noted for the
/// NekoServer tab. Looked up before the apps, so an app that fails its check, or the
/// downloads of a slow one, never keep a new release from being offered. Returns what to
/// say when GitHub could not be asked.
fn look_for_release(cfg: &Value, data: &Path) -> Result<Option<String>> {
    let channel = crate::updates::server_channel(cfg, data);
    match release_fetch(crate::updates::RELEASES)
        .and_then(|text| Ok(serde_json::from_str::<Value>(&text)?))
    {
        Ok(list) => {
            let found = crate::updates::newest_release(&list, channel, VERSION);
            match found.as_ref().and_then(|r| r["tag"].as_str()) {
                Some(tag) => println!("{}", filled(
                    "NekoServer {tag} is available. This server runs {current}. You can start the upgrade on the Updates page of the dashboard.",
                    &[
                        ("tag", &Technical(tag)),
                        ("current", &Technical(VERSION)),
                    ],
                )),
                None => println!("{}", filled(
                    "NekoServer {current} is the newest release on the {channel} channel.",
                    &[("current", &Technical(VERSION)), ("channel", &channel)],
                )),
            }
            crate::updates::save_release(data, channel, found, common::now())?;
            Ok(None)
        }
        Err(e) => Ok(Some(filled(
            "NekoServer couldn't check for a new NekoServer release: {error}",
            &[("error", &e)],
        ))),
    }
}
/// Why the daily check must not download `app`'s new images now, or None: the SSD
/// (Docker's data folder) would keep less than the update's reserve
/// (`maintenance.minimum_free_gb`, at most a fifth of the drive) after images as big as
/// the ones the app runs now.
fn no_download_room(
    cfg: &Value,
    data: &Path,
    app: &str,
    space: Result<(u64, u64)>,
    images: fn(&[String]) -> Result<u64>,
) -> Option<String> {
    let setting = reserve_setting(cfg);
    let (free, drive) = match space {
        Ok(found) => found,
        Err(e) => {
            return Some(filled(
                "NekoServer couldn't read how much free space the apps drive ({folder}) has. The error: {error}.",
                &[("folder", &Technical(data.display())), ("error", &e)],
            ))
        }
    };
    let need = images(&[app.to_string()]).unwrap_or(0);
    let wanted = need.saturating_add(reserve_for(setting, drive));
    (free < wanted).then(|| {
        let gb = |b: u64| (b as f64 / 1e9).ceil() as u64;
        filled(
            "Its new version was not downloaded, because the apps drive has {free} GB free and about {needed} GB is needed. That is room for a version as big as the one installed now, plus the space NekoServer keeps free.",
            &[("free", &gb(free)), ("needed", &gb(wanted))],
        )
    })
}
/// After the daily check: the images it downloaded (noted in OLD_IMAGES) that no
/// version waiting, no app now and no last update's way back uses are removed from
/// Docker; images of your own never (only IDs NekoServer noted, with only its names).
/// Returns those removed. The ones still needed stay noted for a later clean-up.
fn clean_downloads(data: &Path, media: &Path, models: &Value, names: &[String]) -> Vec<String> {
    let noted = recorded_images(data);
    let stay = still_needed(data, media, "", names);
    let older: std::collections::BTreeSet<String> = noted.difference(&stay).cloned().collect();
    let own = own_repositories(models, &image_tags);
    let removed = prune_images(&older, models, &json!({}), &|id| {
        image_tags(id).is_some_and(|tags| only_ours(&tags, &own))
            && docker(&["image", "rm", id]).is_ok()
    });
    let mut recorded = still_recorded(&older, &removed, &json!({}), &|id| image_tags(id).is_some());
    recorded.extend(noted.intersection(&stay).cloned());
    if let Err(e) = save_recorded_images(data, &recorded) {
        println!("{}", filled(
            "NekoServer couldn't save its list of downloaded app versions for the next clean-up: {error}",
            &[("error", &e)],
        ));
    }
    removed
}
/// The images a clean-up never removes: a version waiting to install, the way back of
/// each of `apps` (what its last update before `run` replaced), and every pinned image.
fn still_needed(
    data: &Path,
    media: &Path,
    run: &str,
    apps: &[String],
) -> std::collections::BTreeSet<String> {
    let mut stay = crate::updates::waiting_images(data);
    for app in apps {
        stay.extend(last_replaced(media, run, app));
    }
    stay.extend(pinned_images(data));
    stay
}
/// Every image the apps' pins name (compose/<app>/maintenance-images.json), also those of
/// an app switched off: setup starts it from them when it is added back.
fn pinned_images(data: &Path) -> std::collections::BTreeSet<String> {
    let pins = fs::read_dir(data.join("compose"))
        .into_iter()
        .flatten()
        .flatten()
        .map(|app| {
            let pins = common::json(&app.path().join("maintenance-images.json"), 64_000);
            (app.file_name().to_string_lossy().into_owned(), pins)
        })
        .collect();
    model_images(&Value::Object(pins))
}
/// The release a new Immich candidate's files name (IMMICH_VERSION in its .env).
fn immich_release(folder: &Path) -> Result<String> {
    String::from_utf8_lossy(&common::bytes(&folder.join(".env"), 64000)?)
        .lines()
        .find_map(|l| l.strip_prefix("IMMICH_VERSION="))
        .map(|v| v.trim().to_string())
        .filter(|v| {
            regex::Regex::new(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
                .unwrap()
                .is_match(v)
        })
        .ok_or_else(|| Error::new("Immich's new files don't name a valid version"))
}
/// What the weekly update needs of a version found, kept on the SSD: the image of each
/// service, a new Immich release's compose file (its .env, with the passwords, is made
/// again from the current one when it is installed) and an approved Nextcloud step.
fn save_candidate(
    data: &Path,
    app: &str,
    sig: &str,
    model: &Value,
    immich_files: Option<&Path>,
    release: Option<&str>,
    step: Option<(u64, u64)>,
) -> Result<()> {
    let folder = crate::updates::candidate_folder(data, app, sig);
    if folder.join("candidate.json").is_file() {
        return Ok(());
    }
    common::directory(folder.parent().unwrap_or(&folder), 0o700)?;
    common::directory(&folder, 0o700)?;
    if let Some(files) = immich_files {
        common::atomic(
            &folder.join("compose.yaml"),
            &common::bytes(&files.join("compose.yaml"), 500000)?,
            0o600,
        )?;
    }
    let images: serde_json::Map<String, Value> = model["services"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(service, v)| (service.clone(), v["image"].clone()))
        .collect();
    common::atomic_json(
        &folder.join("candidate.json"),
        &json!({"format": "neko-update-candidate-v1", "app": app, "images": images, "immich_release": release, "nextcloud_step": step.map(|(f, t)| [f, t])}),
    )
}
/// The version `found` of `app`, made from the app's settings as they are now (setup may
/// have changed them since the check) with the images the check downloaded. None when
/// its services no longer match what is set up (setup changed the app): the next check
/// looks again.
fn load_candidate(
    cfg: &Value,
    data: &Path,
    app: &str,
    found: &Value,
    work: &Path,
) -> Result<Option<Candidate>> {
    let sig = found["sig"].as_str().unwrap_or("").to_string();
    let folder = crate::updates::candidate_folder(data, app, &sig);
    let saved = load(&folder.join("candidate.json"))?;
    if saved["format"] != "neko-update-candidate-v1" || saved["app"] != app {
        return Err(Error::new(
            "NekoServer couldn't read the new version it saved",
        ));
    }
    let current = data.join("compose").join(app);
    let mut immich_files = None;
    let source = match saved["immich_release"].as_str() {
        Some(tag) => {
            // A new major only while you still approve it: an approval taken back after
            // the check downloaded it keeps the cached version from being installed.
            let installed =
                String::from_utf8_lossy(&common::bytes(&current.join(".env"), 64000)?).into_owned();
            if !immich_release_allowed(cfg, &installed, tag) {
                println!("{}", filled(
                    "Immich {tag} was not installed: it is a new major version that is no longer approved (\"immich_major_update\" under \"maintenance\").",
                    &[("tag", &Technical(tag))],
                ));
                return Ok(None);
            }
            // The new release's compose file, with today's .env (and graphics file)
            // naming the new release.
            let files = work.join("immich-candidate");
            common::directory(work, 0o700)?;
            common::directory(&files, 0o700)?;
            common::atomic(
                &files.join("compose.yaml"),
                &common::bytes(&folder.join("compose.yaml"), 500000)?,
                0o600,
            )?;
            let env: String =
                String::from_utf8_lossy(&common::bytes(&current.join(".env"), 64000)?)
                    .lines()
                    .map(|l| {
                        if l.starts_with("IMMICH_VERSION=") {
                            format!("IMMICH_VERSION={tag}")
                        } else {
                            l.to_string()
                        }
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
                    + "\n";
            common::atomic(&files.join(".env"), env.as_bytes(), 0o600)?;
            keep_additions(&current, &files)?;
            immich_files = Some(files.clone());
            files
        }
        None => current.clone(),
    };
    let mut model = source_model(&source, app)?;
    let step = match saved["nextcloud_step"]
        .as_array()
        .map(|s| (s[0].as_u64(), s[1].as_u64()))
    {
        Some((Some(from), Some(to))) => {
            // Still approved, and still the next major from what is installed.
            if nextcloud_major_step(cfg, &source)? != Some((from, to)) {
                return Ok(None);
            }
            step_nextcloud_images(&mut model, from, to)?;
            Some((from, to))
        }
        _ => None,
    };
    let images = saved["images"].as_object().cloned().unwrap_or_default();
    let services = model["services"].as_object_mut().ok_or_else(|| {
        Error::new("NekoServer couldn't read the app's settings file (compose.yaml)")
    })?;
    if services.len() != images.len() || services.keys().any(|k| !images.contains_key(k)) {
        return Ok(None);
    }
    for (service, v) in services.iter_mut() {
        v["image"] = images[service].clone();
    }
    valid_model(
        &model,
        app,
        data,
        Path::new(string(cfg, "media_mount")?),
        cfg,
    )?;
    // Checked again when it is installed: a volume of its name may have been made since.
    volumes_ours(app, &model)?;
    Ok(Some(Candidate {
        app: app.to_string(),
        sig,
        version: found["version"].as_str().unwrap_or("").to_string(),
        model,
        immich_files,
        nextcloud_step: step,
        anytime: false,
    }))
}
/// `update-apps` (weekly, on the update night): each app with a version that has
/// settled (or that you chose to install) is updated on its own, one after the other:
/// a snapshot of that app, the update, the checks, then kept or undone. One app's
/// failed update is undone and the others still go ahead.
pub fn update_apps(a: &Args) -> Result<()> {
    common::require_root()?;
    let cfgpath = a.path("config")?;
    private(&cfgpath)?;
    let cfg = load(&cfgpath)?;
    let data = common::mount_path(string(&cfg, "data_mount")?)?;
    // "Update now" that fails before its run opens the report is still reported: the
    // Updates page would otherwise keep showing the last result. (The update night's
    // own service says so.)
    let update_now = !a.value("app", "").is_empty();
    let reported = |why: Error| -> Result<()> {
        if !update_now {
            return Err(why);
        }
        backup::execute_with(Some(&data), "updates", &cfgpath, || {
            Err::<backup::Outcome, _>(why)
        })
    };
    // The security updates are their own job, which checks its own drives and waits for
    // the lock itself: on the update night they still start while the night lasts when
    // the apps' updates cannot run.
    let security = || {
        if !update_now && crate::system_update::wanted(&cfg, crate::system_update::Kind::Security) {
            crate::system_update::start(
                crate::system_update::Kind::Security,
                &cfgpath,
                &data,
                night(&cfg),
            );
        }
    };
    let ready = (|| {
        mounts(&cfgpath, &cfg, false)?;
        // "Update now" for one app (the dashboard starts nekoserver-update-now@<app>:<sig>):
        // exactly the version you chose there, whatever the time, through the same steps.
        update_now_target(&a.value("app", ""), &names_or_none(&cfg)?)
    })();
    let only = match ready {
        Ok(only) => only,
        Err(e) => {
            security();
            return reported(e);
        }
    };
    // Both the USB drive's lock and the backups' one, never one held while waiting for
    // the other (see both_locks): a weekly copy takes them in one order, the monthly run
    // in the other.
    common::stage("waiting for a weekly USB copy or another job at work to finish");
    let locks = both_locks(
        &data,
        backup::hold_usb,
        || common::lock(&data.join("installer/recovery.lock")),
        || job_lock(&data),
    );
    common::stage("");
    let (_usb, _lock) = match locks {
        Ok(locks) => locks,
        Err(e) if update_now => return reported(e),
        // The night's wait gave up, or gave way to setup or a page's job: the Updates page
        // says so, and the security updates still start.
        Err(e) => {
            security();
            return backup::execute_with(Some(&data), "updates", &cfgpath, || {
                crate::system_update::lock_given_up(e, "the next update night")
            });
        }
    };
    // Anything a cut-off run left is finished first (or undone). One this release can't
    // finish is tried again by the service's stop step, which starts a newer release
    // that is due (see run).
    if let Err(e) = resume(&cfgpath, &cfg) {
        return reported(e);
    }
    // Update now that waited behind the update night, which installed that very version:
    // nothing is left to do, and the night's report stays as it is.
    if let Some((app, sig)) = &only {
        if model(&cfg, app).is_ok_and(|m| crate::updates::signature(&m) == *sig) {
            println!(
                "{}",
                filled(
                    "{app}: the version you chose is already installed.",
                    &[("app", &app_name(app))]
                )
            );
            return Ok(());
        }
    }
    // Update now on one app leaves standing what the last report said of the others.
    let standing = match &only {
        Some((app, _)) => standing_failures(
            &common::json(
                &data.join("reports/jobs/updates.json"),
                common::REPORT_LIMIT,
            ),
            app,
        ),
        None => Standing::default(),
    };
    let told = Told::default();
    let result = backup::execute_with(Some(&data), "updates", &cfgpath, || {
        no_upgrade()?;
        // The waits for the locks above may have used the night up: nothing broke.
        if only.is_none() && !night(&cfg) {
            return Ok(backup::Outcome {
                partial: Some(json!([NIGHT_USED_UP])),
            });
        }
        install_due(
            &cfgpath,
            &cfg,
            &data,
            &told,
            only.as_ref().map(|(app, sig)| (app.as_str(), sig.as_str())),
            &standing,
        )
    });
    // An update undone as designed ends well for systemd: its report says it was undone
    // and the apps work, and its service (Update now's too) is not left as failed.
    // A failed run's report keeps only a reason cut at 300 characters: its failures, one
    // line each, are kept beside it for the next Update now (standing_failures).
    let failures = told.failed.take();
    if result.is_err() && !failures.is_empty() {
        let _ = backup::note_failed_report(
            &cfgpath,
            &data,
            "updates",
            "failures",
            json!(failures.lines),
        );
    }
    // Which app or part each line is about, for the next Update now (standing_failures).
    if !failures.is_empty() {
        let apps = (FAILURE_APPS, json!(failures.apps));
        let _ = backup::note_report(&cfgpath, &data, "updates", &["fail", "partial"], apps);
    }
    let result = match result {
        Err(_) if told.undone.get() => {
            backup::note_failed_report(&cfgpath, &data, "updates", "rolled_back", json!(true))
        }
        other => other,
    };
    // NekoServer's own new release, once it has waited the settle days: started after
    // the apps' night, also when an app's update failed (that app is tried again next
    // week, and the release does not depend on it), and before this run lets go of its
    // locks (start_release hands them over). It checks the result and puts the previous
    // release back when it fails, as Upgrade NekoServer on the dashboard does.
    // Only while the night lasts: the apps' updates can take hours, and an upgrade started
    // after them (a build, two setup runs, every app restarted twice) began in the morning
    // while people used the server. A release not started now waits for the next night.
    // The system's own security updates (system_update.rs), after the apps' night, also
    // when an app's update failed (they do not depend on it), while the night lasts, as
    // their own job: not on a night that upgrades NekoServer itself (that one restarts
    // every service already), unless that release's last try was refused.
    // An app left broken keeps its journal, and the service's stop step tries its way
    // back now: an upgrade started beside it would be refused, and the security updates
    // wait for it (system_update::start), so both wait a week. An upgrade record still
    // open (its way back failed), a move left part-way (no_upgrade) or a Drives page
    // change left part-way starts no release either: upgrade.py would refuse it, so the
    // night never says it upgrades tonight and the security updates never wait for an
    // upgrade that never runs. With an upgrade record open they record that they are
    // not installed, and why.
    let security = crate::system_update::wanted(&cfg, crate::system_update::Kind::Security);
    let release = (only.is_none()
        && night(&cfg)
        && !Path::new(*JOURNAL).exists()
        && no_upgrade().is_ok()
        && !crate::storage::JOURNAL.exists())
    .then(|| crate::updates::release_due(&cfg, &data, common::now()))
    .flatten()
    .filter(|tag| !(security && crate::updates::refused_since_system_updates(&data, tag)));
    let system = only.is_none() && release.is_none() && security;
    if let Some(tag) = release.as_ref().filter(|_| security) {
        crate::system_update::not_started(
            crate::system_update::Kind::Security,
            &cfgpath,
            &data,
            &filled(
                "The Linux updates were not installed, because NekoServer upgrades to {tag} tonight. They wait for the next update night",
                &[("tag", &Technical(tag))],
            ),
        );
    }
    if let Some(tag) = release {
        start_release(&cfg, &tag);
    }
    drop((_usb, _lock));
    if system {
        crate::system_update::start(
            crate::system_update::Kind::Security,
            &cfgpath,
            &data,
            night(&cfg),
        );
    }
    result
}
/// Said when the update night could start only after the night was over.
const NIGHT_USED_UP: &str = "The app updates were not installed, because other tasks were still running when the night ended. They wait for the next update night";
/// Starts the upgrade to NekoServer's release `tag` (upgrade.py, as its own service) and
/// waits, up to a minute, until it holds the operation lock. Only then does the night let
/// go of the backups' lock: a backup waiting for the night gives way to an upgrade at work,
/// instead of taking the lock first and having the upgrade refused.
fn start_release(cfg: &Value, tag: &str) {
    let unit = format!("nekoserver-upgrade@{tag}.service");
    match common::probe(&["systemctl", "start", "--no-block", &unit], 30) {
        (0, _) => {
            println!(
                "{}",
                counted(
                    crate::updates::settle_days(cfg),
                    &Forms::new(
                        "NekoServer is upgrading to {tag}, which has waited {count} day. The Updates page shows its progress.",
                        "NekoServer is upgrading to {tag}, which has waited {count} days. The Updates page shows its progress.",
                    ),
                    &[("tag", &Technical(tag))],
                )
            );
            let started = std::time::Instant::now();
            while !common::operation_elsewhere(Path::new(*common::OPERATION_LOCK))
                && started.elapsed() < std::time::Duration::from_secs(60)
            {
                std::thread::sleep(std::time::Duration::from_secs(1));
            }
        }
        _ => println!("{}", filled(
            "NekoServer couldn't start the upgrade to {tag}. It tries again on the next update night. You can also start it with Upgrade NekoServer on the Updates page.",
            &[("tag", &Technical(tag))],
        )),
    }
}
/// An app whose update failed and could not be put back either: the night is a failure,
/// not "undone", even when an earlier app's update was undone that night (install_due
/// returns it before it makes the night's verdict).
fn left_broken(
    app: &str,
    failure: &impl std::fmt::Display,
    then: &impl std::fmt::Display,
) -> Error {
    Error::of(
        ErrorKind::WayBackFailed,
        &filled(
            "{app} was not updated: {failure}. NekoServer couldn't put {app} back as it was: {then}",
            &[("app", &app_name(app)), ("failure", failure), ("then", then)],
        ),
    )
}
/// A failure after which putting things back failed too (`then`): WayBackFailed, so the
/// run's report says so (backup.rs settled_report, "way_back_failed").
/// `installing`: the run had begun to install an update; if not (the monthly check never
/// does), only its apps had to be started again.
fn way_back_failed(
    failure: &impl std::fmt::Display,
    then: &impl std::fmt::Display,
    installing: bool,
) -> Error {
    let sentence = if installing {
        "{failure}. Putting the previous version back failed too: {then}"
    } else {
        "{failure}. Starting the apps again as they were didn't fully work either: {then}"
    };
    Error::of(
        ErrorKind::WayBackFailed,
        &filled(sentence, &[("failure", failure), ("then", then)]),
    )
}
/// Whether a failed run's report says that putting things back failed too: its flag
/// ("way_back_failed"); for a report written by 2.0.0-rc.14 or earlier, which has none,
/// the words that joined the two failures in its reason (OLD_THEN).
fn way_back_failed_in(report: &Value) -> bool {
    match report["way_back_failed"].as_bool() {
        Some(failed) => failed,
        None => report["reason"]
            .as_str()
            .is_some_and(|reason| reason.contains(OLD_THEN)),
    }
}
/// How releases up to 2.0.0-rc.14 joined a failure and the failure of putting things back
/// in a report's reason, with no flag beside it. Never reworded.
const OLD_THEN: &str = "; then: ";
/// The night reads as "undone, everything runs as before" only when every one of its
/// failures (`failed`) was an update undone (`undone` of them). Made once, from all of
/// them: made as each ended, it depended on which failed first.
fn undone_night(failed: &[String], undone: usize) -> bool {
    !failed.is_empty() && undone == failed.len()
}
/// "Update now"'s `<app>:<sig>`: the app (one set up here) and the version chosen. No
/// value: the update night, every app.
fn update_now_target(value: &str, apps: &[String]) -> Result<Option<(String, String)>> {
    if value.is_empty() {
        return Ok(None);
    }
    let Some((app, sig)) = value.split_once(':') else {
        return Err(Error::new(
            "To install an update now, NekoServer needs its version (<app>:<version>). Start the update on the Updates page of the dashboard",
        ));
    };
    if !apps.iter().any(|n| n == app) {
        return Err(Error::new("This app is not set up on this server"));
    }
    if !crate::updates::valid_signature(sig) {
        return Err(Error::new(
            "This version is not one that NekoServer's check for app updates found",
        ));
    }
    Ok(Some((app.to_string(), sig.to_string())))
}
/// What install_due tells update_apps besides its outcome: whether the run reads as
/// "undone, everything runs as before", and its failures, one line each.
#[derive(Default)]
struct Told {
    undone: std::cell::Cell<bool>,
    failed: std::cell::RefCell<Failures>,
}
/// The failures of an update night, one line each for people, and the app or part each
/// line is about (its id), for the programs that read them back (standing_failures).
#[derive(Default, Clone, Debug, PartialEq)]
pub(crate) struct Failures {
    lines: Vec<String>,
    apps: Vec<String>,
}
impl Failures {
    pub(crate) fn push(&mut self, app: &str, line: String) {
        self.apps.push(app.to_string());
        self.lines.push(line);
    }
    fn extend(&mut self, other: &Failures) {
        self.lines.extend(other.lines.iter().cloned());
        self.apps.extend(other.apps.iter().cloned());
    }
    pub(crate) fn len(&self) -> usize {
        self.lines.len()
    }
    pub(crate) fn is_empty(&self) -> bool {
        self.lines.is_empty()
    }
}
/// The failures of the last update night (or Update now) about other apps and parts, which
/// still stand while Update now installs one app, and whether they were all updates undone.
#[derive(Default)]
struct Standing {
    lines: Failures,
    undone: bool,
}
/// What the last run's `report` said failed, except what it said of `app` (Update now on it
/// supersedes that): a run done in part keeps its failures as `missing`, a failed one in
/// `failures` (update_apps notes them). A failure without them (a run refused before it
/// started, or a report written by rc.12) is about no app's update, and is not carried.
/// Without this, Update now on one app turned a failed night's report to "pass", and the
/// alert about another app (or a part left broken) went away.
fn standing_failures(report: &Value, app: &str) -> Standing {
    let lines: Vec<&str> = match report["status"].as_str() {
        Some("partial") => &report["missing"],
        Some("fail") => &report["failures"],
        _ => &Value::Null,
    }
    .as_array()
    .into_iter()
    .flatten()
    .filter_map(Value::as_str)
    .collect();
    let apps = lines_apps(report, &lines);
    let mut standing = Failures::default();
    for (line, about) in lines.iter().zip(apps) {
        if about != app {
            standing.push(&about, line.to_string());
        }
    }
    Standing {
        lines: standing,
        undone: report["rolled_back"] == true,
    }
}
/// The app or part each of a report's failure `lines` is about: the report's
/// "failure_apps", which update_apps saves beside them, when it still matches them line
/// for line (a report cut to fit keeps fewer lines); else, as in a report of 2.0.0-rc.14 or
/// earlier, which has none, each line's first word (old_line_app).
fn lines_apps(report: &Value, lines: &[&str]) -> Vec<String> {
    let saved: Vec<&str> = report[FAILURE_APPS]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect();
    if saved.len() == lines.len() {
        return saved.into_iter().map(str::to_string).collect();
    }
    lines.iter().map(|line| old_line_app(line)).collect()
}
/// The report's list of the app or part each failure line is about (update_apps).
const FAILURE_APPS: &str = "failure_apps";
/// The app a failure line of 2.0.0-rc.14 or earlier is about: those releases began each
/// one with the app's id, followed by a space or ":".
fn old_line_app(line: &str) -> String {
    line.split([' ', ':']).next().unwrap_or("").to_string()
}
/// `only`: "Update now" for that one app, with exactly the version chosen; `standing`: the
/// failures of the last run it leaves standing.
fn install_due(
    cfgpath: &Path,
    cfg: &Value,
    data: &Path,
    told: &Told,
    only: Option<(&str, &str)>,
    standing: &Standing,
) -> Result<backup::Outcome> {
    let pending = crate::updates::pending(data);
    let approved = crate::updates::approved(data);
    let settle = crate::updates::settle_days(cfg);
    let now = common::now();
    let work = data.join(crate::updates::FOLDER).join(WORK);
    let (mut done, mut failed) = (vec![], Failures::default());
    // How many of `failed` are updates undone.
    let mut undone_now = 0;
    let apps = match only {
        Some((app, _)) => vec![app.to_string()],
        None => names_or_none(cfg)?,
    };
    for app in apps {
        let found = waiting_version(data, &pending, &approved, &app, now, settle, only);
        let Some(found) = found else {
            if only.is_some() {
                failed.push(&app, filled(
                    "{app}: the version you chose is no longer waiting to be installed. Press Check for updates on the Updates page to check again",
                    &[("app", &app_name(&app))],
                ));
            }
            continue;
        };
        let Some(candidate) = ready_candidate(cfg, data, &app, &found, &work, only, &mut failed)?
        else {
            continue;
        };
        let (sig, version) = (candidate.sig.clone(), candidate.version.clone());
        println!("{}", filled(
            "Updating {app} to {version} ({why}). NekoServer takes a snapshot of {app}, installs the update and checks that the app works.",
            &[
                ("app", &app_name(&app)),
                ("version", &Technical(&version)),
                ("why", &why_installed(only.is_some(), &found)),
            ],
        ));
        let outcome = transaction(cfgpath, cfg, &Plan::Update(Box::new(candidate)));
        let _ = fs::remove_dir_all(&work);
        match outcome {
            Ok(_) => {
                crate::updates::installed(data, &app, &sig)?;
                println!(
                    "{}",
                    filled(
                        "{app} {version} was installed, and its checks passed.",
                        &[("app", &app_name(&app)), ("version", &Technical(&version))]
                    )
                );
                done.push(format!("{app} {version}"));
            }
            Err(failure) => {
                println!(
                    "{}",
                    filled(
                        "{app}: {failure}",
                        &[("app", &app_name(&app)), ("failure", &failure)]
                    )
                );
                let installed = committed();
                let journal = load(Path::new(*JOURNAL)).unwrap_or_default();
                let phase = journal["phase"].as_str();
                let resumed = resume(cfgpath, cfg);
                let chosen = crate::updates::approved(data)["apps"][&app] == sig.as_str();
                // A version chosen on the dashboard (for the night, or with Update now) that
                // got as far as installing is chosen no more, also when putting the earlier
                // one back failed: later nights install the newest settled version instead.
                if rolled_back(phase) {
                    crate::updates::unchoose(data, &app, &sig)?;
                }
                if let Err(e) = resumed {
                    if !installed {
                        let broken = left_broken(&app, &failure, &e);
                        failed.push(&app, broken.to_string());
                        failed.extend(&standing.lines);
                        told.failed.replace(failed);
                        return Err(broken);
                    }
                    // The update stands: the resume service opens the app once this run
                    // ends. The other apps wait, as no update starts beside its journal.
                    crate::updates::installed(data, &app, &sig)?;
                    done.push(format!("{app} {version}"));
                    failed.push(&app, filled(
                        "{app} {version} was installed, but {app} is not open for use yet: {error}. It opens when this run ends, and the other updates wait for the next update night",
                        &[
                            ("app", &app_name(&app)),
                            ("version", &Technical(&version)),
                            ("error", &e),
                        ],
                    ));
                    break;
                }
                tidy_after_failure(cfg);
                drop_unused_snapshot(&journal, installed, phase);
                if installed {
                    crate::updates::installed(data, &app, &sig)?;
                    done.push(format!("{app} {version}"));
                } else if night_was_over(&failure) {
                    failed.push(
                        &app,
                        filled(
                            "{app}: the night ended before its update could be installed, so it is updated on the next update night",
                            &[("app", &app_name(&app))],
                        ),
                    );
                } else {
                    undone_now += usize::from(rolled_back(phase));
                    let run = journal["run"].as_str().unwrap_or("");
                    let aside = rolled_back(phase)
                        .then(|| set_aside(data, &app, run))
                        .flatten();
                    failed.push(
                        &app,
                        not_installed(&app, &version, &failure, (phase, chosen), aside.as_deref()),
                    );
                }
            }
        }
    }
    if only.is_none() {
        undone_now += parts::update(cfg, data, &mut done, &mut failed)?;
    }
    if standing.undone {
        undone_now += standing.lines.len();
    }
    failed.extend(&standing.lines);
    told.undone.set(undone_night(&failed.lines, undone_now));
    told.failed.replace(failed.clone());
    night_outcome(&done, &failed.lines)
}
/// The update of `app` to `found`, ready to install. None, with why added to `failed`,
/// when the night has ended, when setup changed the app since the check (the version is
/// forgotten, and said only for Update now) or when it could not be read. `only`: "Update
/// now", which runs at any hour.
fn ready_candidate(
    cfg: &Value,
    data: &Path,
    app: &str,
    found: &Value,
    work: &Path,
    only: Option<(&str, &str)>,
    failed: &mut Failures,
) -> Result<Option<Candidate>> {
    if only.is_none() && !night(cfg) {
        failed.push(
            app,
            filled(
                "{app}: the night ended before its update could be installed, so it is updated on the next update night",
                &[("app", &app_name(app))],
            ),
        );
        return Ok(None);
    }
    match load_candidate(cfg, data, app, found, work) {
        Ok(Some(c)) => Ok(Some(Candidate {
            anytime: only.is_some(),
            ..c
        })),
        Ok(None) => {
            let said = forget_changed(data, app)?;
            // Update now installed nothing: not a success.
            if only.is_some() {
                failed.push(app, said);
            }
            Ok(None)
        }
        Err(e) => {
            failed.push(app, format!("{app}: {e}"));
            Ok(None)
        }
    }
}
/// A failed update that installed nothing: its snapshot goes, so the Updates page never
/// lists it as an update that was undone.
fn drop_unused_snapshot(journal: &Value, installed: bool, phase: Option<&str>) {
    if !installed && !rolled_back(phase) {
        if let Some(snapshot) = journal["snapshot"].as_str() {
            let _ = fs::remove_dir_all(snapshot);
        }
    }
}
/// The version of `app` to install: exactly the one chosen with Update now (`only`), else
/// the one due tonight. None when none is waiting with its downloaded settings.
fn waiting_version(
    data: &Path,
    pending: &Value,
    approved: &Value,
    app: &str,
    now: f64,
    settle: u64,
    only: Option<(&str, &str)>,
) -> Option<Value> {
    let ready = |sig: &str| {
        crate::updates::candidate_folder(data, app, sig)
            .join("candidate.json")
            .is_file()
    };
    match only {
        Some((_, sig)) => crate::updates::exact(pending, app, sig, &ready),
        None => crate::updates::due(pending, approved, app, now, settle, &ready),
    }
}
/// An app setup changed since its new version was found: said, and the version forgotten,
/// so the next check looks again. Returns what was said.
fn forget_changed(data: &Path, app: &str) -> Result<String> {
    let said = filled(
        "{app}: setup changed the app after its new version was found, so the next check for app updates looks for a version again",
        &[("app", &app_name(app))],
    );
    println!("{said}");
    let _held = crate::updates::hold(data)?;
    let mut left = crate::updates::pending(data);
    crate::updates::forget(data, &mut left, app)?;
    crate::updates::save_pending(data, &left)?;
    Ok(said)
}
/// Why an app's update is installed tonight, as the log says it.
fn why_installed(update_now: bool, found: &Value) -> &'static str {
    if update_now {
        "you chose Update now"
    } else if found["approved"] == true {
        "you chose to install it"
    } else {
        "it has waited long enough"
    }
}
/// Where the way back of `app`'s update `run` set aside what the app saved after the
/// update began (`<name>.neko-failed-<run>`, see put_back), and until when it stays: the
/// update snapshot it belongs to goes (prune_updates), and it with it, once at least two
/// later updates of the app are installed or another update of it is undone. Said, so you know
/// it is there and for how long; None when nothing was set aside.
fn set_aside(data: &Path, app: &str, run: &str) -> Option<String> {
    let copies = failed_copies(data, run).ok()?;
    let shown = copies
        .iter()
        .find(|c| c.parent().is_some_and(|p| p.ends_with("appdata")))
        .or(copies.first())?;
    let named: &crate::words::Named = &[
        ("app", &app_name(app)),
        ("folder", &Technical(shown.display())),
    ];
    Some(match copies.len() - 1 {
        0 => filled(
            "What {app} saved after the update began is stored in {folder}. It is deleted together with the snapshot of this update, once at least two later updates of {app} are installed or another update of {app} is undone",
            named,
        ),
        n => counted(
            n,
            &Forms::new(
                "What {app} saved after the update began is stored in {folder} and {count} other folder beside it. It is deleted together with the snapshot of this update, once at least two later updates of {app} are installed or another update of {app} is undone",
                "What {app} saved after the update began is stored in {folder} and {count} other folders beside it. It is deleted together with the snapshot of this update, once at least two later updates of {app} are installed or another update of {app} is undone",
            ),
            named,
        ),
    })
}
/// What the night's report says of an app's update that failed and stands no more
/// (`aside`: what its way back set aside, see set_aside).
fn not_installed(
    app: &str,
    version: &str,
    failure: &Error,
    (phase, chosen): (Option<&str>, bool),
    aside: Option<&str>,
) -> String {
    // Before the install the run changed nothing, and the app is as it was
    // (perhaps not running: the reason says so).
    // A version you chose (for the night, or also with Update now) that fails is no
    // longer chosen (install_due drops it). One refused before anything changed (no
    // room, a drive away) stays chosen.
    let sentence = match (rolled_back(phase), chosen) {
        (false, _) => "{app} {version} was not installed: {failure}. The version of {app} that was installed stays. NekoServer tries again on the next update night",
        (true, false) => "{app} {version} was not installed: {failure}. The update was undone, and {app} is back on its previous version. NekoServer tries again on the next update night",
        (true, true) => "{app} {version} was not installed: {failure}. The update was undone, and {app} is back on its previous version. This version is no longer chosen: the next update nights install the newest version that has waited long enough",
    };
    let said = filled(
        sentence,
        &[
            ("app", &app_name(app)),
            ("version", &Technical(version)),
            ("failure", failure),
        ],
    );
    sentences(std::iter::once(said.as_str()).chain(aside))
}
/// The update night's outcome from the updates `done` and those `failed`.
fn night_outcome(done: &[String], failed: &[String]) -> Result<backup::Outcome> {
    if done.is_empty() && failed.is_empty() {
        println!("No app update was due tonight. No app was stopped.");
    }
    match (done.is_empty(), failed.is_empty()) {
        (_, true) => Ok(backup::Outcome::default()),
        (false, false) => Ok(backup::Outcome {
            partial: Some(json!(failed)),
        }),
        (true, false) => Err(Error::new(&whole_failures(failed))),
    }
}
/// The night's failures as its report keeps them (common::sanitize keeps 300
/// characters): as many as fit whole, then how many more this run's log has, so none
/// is cut part-way.
fn whole_failures(failed: &[String]) -> String {
    let said = |k: usize| match failed.len() - k {
        0 => sentences(failed),
        more => counted(
            more,
            &Forms::new(
                "{first}. The log of this run has {count} more problem",
                "{first}. The log of this run has {count} more problems",
            ),
            &[("first", &sentences(&failed[..k]))],
        ),
    };
    (1..=failed.len())
        .rev()
        .map(said)
        .find(|s| s.chars().count() <= 300)
        .unwrap_or_else(|| said(1))
}
/// A failed monthly check's reason, followed by what its journal's `notes` say it left out
/// (an app that was down, a USB drive not checked): a failed run's report keeps only its
/// reason, so these would otherwise never reach the dashboard. They come last, after what
/// an app that did not come back said (way_back_failed): a reason is cut at 300 characters.
fn with_notes(failure: &Error, notes: &Value) -> Error {
    let failed = failure.to_string();
    let notes = notes.as_array().into_iter().flatten();
    failure.reworded(&sentences(
        std::iter::once(failed.as_str()).chain(notes.filter_map(Value::as_str)),
    ))
}
/// A run's report that still says "running" after it was cut off (a power cut, say),
/// once the resume service has finished it: a success when the update had been
/// installed (it stands), done in part when its journal kept `notes` (what the monthly
/// check left out), else a failure saying when it was cut off.
/// `unwell`: what an app that did not come back healthy said. `undoes`: whether the run
/// could undo an update (an app's update can; the monthly check installs nothing).
/// Whether it closed the run as a failure.
fn finish_report(
    report: &Path,
    installed: bool,
    cut_in: Option<&str>,
    unwell: Option<&str>,
    undoes: bool,
    notes: &Value,
) -> Result<bool> {
    if !report.exists() {
        return Ok(false);
    }
    let mut value = load(report)?;
    // Putting the earlier version back failed during the run (way_back_failed_in, its journal
    // kept) and is done now, with every app well: the report says the update was undone
    // after all.
    let reason = value["reason"].as_str().unwrap_or("").to_string();
    if undoes
        && value["status"] == "fail"
        && value["rolled_back"] != true
        && way_back_failed_in(&value)
        && cut_in.is_some()
        && !installed
        && unwell.is_none()
    {
        value["rolled_back"] = json!(true);
        value["reason"] = json!(filled(
            "{reason}. A later try put the previous version back",
            &[("reason", &reason)]
        ));
        return common::atomic_json(report, &value).map(|_| false);
    }
    if value["status"] != "running" {
        return Ok(false);
    }
    let now = common::now();
    value["status"] = json!(if installed { "pass" } else { "fail" });
    value["finished_at"] = json!(now);
    if installed && notes.as_array().is_some_and(|n| !n.is_empty()) {
        value["status"] = json!("partial");
        value["missing"] = notes.clone();
        value["last_partial"] = json!(now);
    } else if installed {
        value["last_success"] = json!(now);
    } else {
        let (reason, undone) = failed_run(
            Error::new(&cut_off_reason(cut_in, undoes)),
            cut_in.filter(|_| undoes),
            unwell.map(str::to_string),
        );
        value["reason"] = json!(with_notes(&reason, notes).to_string());
        if reason.is(ErrorKind::WayBackFailed) {
            value["way_back_failed"] = json!(true);
        }
        if undone {
            value["rolled_back"] = json!(true);
        }
    }
    common::atomic_json(report, &value).map(|_| !installed)
}
/// Arrange the failed monthly run's next night (after `tried` nights) and note it in its
/// report, or after RETRY_NIGHTS nights leave it to next month and remove the next-night
/// timer an earlier try set: what is said about it.
fn retry_next_night(cfg: &Value, cfgpath: &Path, data: &Path, tried: u64) -> String {
    if tried >= RETRY_NIGHTS {
        retry_timer(Path::new("/etc/systemd/system"), None, &systemctl);
        return filled(
            "The monthly check failed {nights} nights in a row, so its next try is next month",
            &[("nights", &RETRY_NIGHTS)],
        );
    }
    let again = again_next_night(cfg);
    let said = filled(
        "{next} (try {tried} of {nights})",
        &[
            ("next", &again.words),
            ("tried", &(tried + 1)),
            ("nights", &RETRY_NIGHTS),
        ],
    );
    // On a line of its own too: a long failure text leaves no room for it in the
    // report's reason (300 characters, in the log's last line as well).
    println!("{said}.");
    let note = |key: &str, value: Value| {
        backup::note_failed_report(cfgpath, data, "maintenance", key, value)
    };
    let _ = note("retries", json!(tried + 1));
    let _ = note(backup::RETRYING, json!(true));
    let _ = note("retry_at", json!(again.words));
    // The time itself too, for programs (the dashboard), when it was arranged.
    let next = again.at;
    let _ = note("next_attempt", json!(next));
    said
}
/// How many nights running a failed monthly run is tried again before it is left to the
/// next month.
const RETRY_NIGHTS: u64 = 3;
/// How many nights running the last run failed and was set to try again (its report
/// says, "retries" with backup::set_to_retry); 0 after a success, a partial run or a first
/// failure.
fn retries_made(report: &Value) -> u64 {
    if report["status"] == "fail" && backup::set_to_retry(report) {
        report["retries"].as_u64().unwrap_or(0)
    } else {
        0
    }
}
/// A failed monthly run once its apps were started again (`unwell`: what an app that did
/// not come back healthy said): the failure to report, and whether the run was undone
/// with every app working again (the report's "rolled_back").
fn failed_run(failure: Error, phase: Option<&str>, unwell: Option<String>) -> (Error, bool) {
    match unwell {
        Some(unwell) => (
            way_back_failed(&failure, &unwell, rolled_back(phase)),
            false,
        ),
        None => (failure, rolled_back(phase)),
    }
}
/// Whether a failed run undid an update: its journal had got as far as installing it
/// (or putting it back). Before that nothing was changed; the apps were only stopped
/// and started again, as they were.
fn rolled_back(phase: Option<&str>) -> bool {
    matches!(phase, Some("updating" | "restoring"))
}
/// Every image ID the apps' models in `models` ({app: model}) name.
fn model_images(models: &Value) -> std::collections::BTreeSet<String> {
    models
        .as_object()
        .into_iter()
        .flat_map(|m| m.values())
        .flat_map(|m| {
            m["services"]
                .as_object()
                .into_iter()
                .flat_map(|s| s.values())
        })
        .filter_map(|v| {
            v["image"]
                .as_str()
                .filter(|s| image_id(s))
                .map(str::to_string)
        })
        .collect()
}
/// The images the last update of `app` before `current` replaced (that run's
/// `<app>-old.json`): the app's own update snapshots first, else (on servers updated by
/// older releases) the last monthly run that updated every app. A monthly check (kind
/// "monthly") updates nothing, so it is passed over.
fn last_replaced(media: &Path, current: &str, app: &str) -> std::collections::BTreeSet<String> {
    let old = format!("{app}-old.json");
    [UPDATE_FOLDER, MONTHLY_FOLDER]
        .iter()
        .map(|f| media.join(f))
        .find_map(|folder| {
            runs_in(&folder)
                .ok()?
                .into_iter()
                .rev()
                .filter(|r| r != current)
                .map(|r| folder.join(r))
                .find(|run| {
                    run.join("result.json").is_file()
                        && run.join(&old).is_file()
                        && common::json(&run.join("manifest.json"), 2_000_000)["kind"] != "monthly"
                })
        })
        .and_then(|run| load(&run.join(&old)).ok())
        .map(|model| model_images(&json!({ "app": model })))
        .unwrap_or_default()
}
/// The images of `app` nothing will use again once this update is in: those its
/// update before this one replaced (two updates ago now), and those an update of it that
/// was rolled back had downloaded (its `-new.json`, or the `-quarantine.json` Immich,
/// Nextcloud and the library apps are checked from, in a run without a result).
fn previous_images(media: &Path, current: &str, app: &str) -> std::collections::BTreeSet<String> {
    let mut older = last_replaced(media, current, app);
    for folder in [UPDATE_FOLDER, MONTHLY_FOLDER].map(|f| media.join(f)) {
        for run in runs_in(&folder).unwrap_or_default() {
            let run = folder.join(&run);
            if run.file_name().is_some_and(|f| f == current) || run.join("result.json").exists() {
                continue;
            }
            for suffix in ["-new.json", "-quarantine.json"] {
                if let Ok(model) = load(&run.join(format!("{app}{suffix}"))) {
                    older.extend(model_images(&json!({ "app": model })));
                }
            }
        }
    }
    older
}
/// On the SSD, outside every run folder: the image IDs the monthly update downloaded or
/// replaced. The run folders that also name them can be gone by the time the clean-up
/// looks (with keep_snapshots 1 the run of two updates ago is tidied first; a rolled-back
/// or cut-off run's folder goes once newer snapshots replace it, or at once when nothing
/// was archived), so the clean-up reads them from here as well.
const OLD_IMAGES: &str = "backups/maintenance-old-images.json";
const OLD_IMAGES_FORMAT: &str = "neko-old-images-v1";
/// The IDs recorded in OLD_IMAGES. A missing, damaged or unknown file is "none
/// recorded": only something nothing is known about is left in place.
fn recorded_images(data: &Path) -> std::collections::BTreeSet<String> {
    let saved = common::json(&data.join(OLD_IMAGES), 4_000_000);
    if saved["format"] != OLD_IMAGES_FORMAT {
        return Default::default();
    }
    saved["images"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|s| image_id(s))
        .map(str::to_string)
        .collect()
}
fn save_recorded_images(data: &Path, ids: &std::collections::BTreeSet<String>) -> Result<()> {
    common::atomic_json(
        &data.join(OLD_IMAGES),
        &json!({"format": OLD_IMAGES_FORMAT, "images": ids}),
    )
}
/// Add `ids` to OLD_IMAGES. Best effort: an image that is not recorded is only left on
/// the SSD (as before), so a failure here never stops an update.
fn remember_images(data: &Path, ids: &[String]) {
    let mut all = recorded_images(data);
    let before = all.len();
    all.extend(ids.iter().filter(|s| image_id(s)).cloned());
    if all.len() != before {
        if let Err(e) = save_recorded_images(data, &all) {
            println!("{}", filled(
                "NekoServer couldn't save its note of a downloaded app version for the clean-up: {error}",
                &[("error", &e)],
            ));
        }
    }
}
/// What OLD_IMAGES keeps after a clean-up: the images this update replaced (they go at
/// the next update) and every one that could not be removed yet (still in use, or
/// carrying a name of your own), except those Docker no longer has.
fn still_recorded(
    older: &std::collections::BTreeSet<String>,
    removed: &[String],
    replaced: &Value,
    present: &dyn Fn(&str) -> bool,
) -> std::collections::BTreeSet<String> {
    let mut keep: std::collections::BTreeSet<String> = older
        .iter()
        .filter(|id| !removed.contains(id))
        .filter(|id| present(id))
        .cloned()
        .collect();
    keep.extend(model_images(replaced));
    keep
}
/// The repositories NekoServer's apps use ("jellyfin/jellyfin"), from the tags of the
/// images this update installed (each was just downloaded under its app's tag).
fn own_repositories(
    updated: &Value,
    tags: &dyn Fn(&str) -> Option<Vec<String>>,
) -> std::collections::BTreeSet<String> {
    model_images(updated)
        .iter()
        .filter_map(|id| tags(id))
        .flatten()
        .map(|tag| repository(&tag).to_string())
        .collect()
}
/// "ghcr.io/immich-app/immich-server" from "ghcr.io/immich-app/immich-server:v2.1.0"
/// (a port in the registry's name, "host:5000/app:1", is kept).
fn repository(tag: &str) -> &str {
    let tag = tag.split('@').next().unwrap_or(tag);
    match tag.rfind(':') {
        Some(at) if !tag[at..].contains('/') => &tag[..at],
        _ => tag,
    }
}
/// An old image may be removed only when every name it still has is one of
/// NekoServer's own repositories: a name of your own on it (your stack's
/// "postgres:16") keeps it, even when no container uses it right now.
fn only_ours(tags: &[String], own: &std::collections::BTreeSet<String>) -> bool {
    tags.iter().all(|tag| own.contains(repository(tag)))
}
/// The names (RepoTags) an image has, or None when Docker can't say (it is gone).
fn image_tags(id: &str) -> Option<Vec<String>> {
    let said = docker(&["image", "inspect", "--format", "{{json .RepoTags}}", id]).ok()?;
    let tags: Option<Vec<String>> = serde_json::from_str(said.trim()).ok()?;
    Some(tags.unwrap_or_default())
}
/// Those of `older` that nothing uses any more, removed from Docker: the images in use
/// now and the ones this update replaced stay. Docker refuses to remove one a container
/// still uses, which is fine. Images of your own are never touched: only IDs a
/// NekoServer snapshot names. Each pulled update otherwise stays on the SSD for good, a
/// few GB a month. Returns the IDs removed.
fn prune_images(
    older: &std::collections::BTreeSet<String>,
    updated: &Value,
    replaced: &Value,
    remove: &dyn Fn(&str) -> bool,
) -> Vec<String> {
    let mut keep = model_images(updated);
    keep.extend(model_images(replaced));
    older
        .iter()
        .filter(|id| !keep.contains(*id))
        .filter(|id| remove(id))
        .cloned()
        .collect()
}
/// Set by nekoserver-maintenance-retry.service, the hourly retry of an unfinished update
/// (modules/maintenance.py): it never waits for the lock.
const RETRY_ENV: &str = "NEKOSERVER_MAINTENANCE_RETRY";
/// How long the monthly run waits for setup to let go of the shared lock.
const SETUP_WAIT: std::time::Duration = std::time::Duration::from_secs(30 * 60);
/// The monthly timer fires on the 1st only: a run that gave way to setup, or failed,
/// comes back at the same time the next night, through a timer file of its own in
/// /etc/systemd/system: an enabled timer file is set up again at every start, where a
/// one-off transient timer would be forgotten by a restart while the report still
/// promised the retry. Each retry rewrites the same file; one whose night has passed
/// never fires again. Says what was arranged.
fn again_next_night(cfg: &Value) -> NextTry {
    let time = cfg["maintenance"]["time"].as_str().unwrap_or("02:30");
    let Some(day) = next_night(time) else {
        return NextTry::next_month("The monthly check runs again next month");
    };
    let day = past_update_night(
        &day,
        cfg["maintenance"]["update_day"].as_str().unwrap_or("Wed"),
    );
    // The service runs with TZ set to the server's time zone, like the monthly timer.
    let zone = std::env::var("TZ").unwrap_or_default();
    let when = format!("{day} {time}:00 {zone}").trim().to_string();
    if retry_timer(Path::new("/etc/systemd/system"), Some(&when), &systemctl) {
        NextTry {
            words: filled(
                "The monthly check runs again on {when}",
                &[("when", &Technical(&when))],
            ),
            at: Some(when),
        }
    } else {
        NextTry::next_month("NekoServer couldn't plan another try for tomorrow night, so it runs again next month. To run it yourself during a night: sudo systemctl start nekoserver-maintenance.service")
    }
}
/// When the monthly run tries again: `at`, the calendar time of the next night's timer
/// (None: next month), and `words`, that said for people.
struct NextTry {
    at: Option<String>,
    words: String,
}
impl NextTry {
    fn next_month(words: &str) -> NextTry {
        NextTry {
            at: None,
            words: words.to_string(),
        }
    }
}
/// The start of the next night's timer unit. Its Description is a format, never reworded
/// or translated: setup, the upgrade and the uninstaller know NekoServer's own units by it
/// (tests/test_unit_descriptions.py pins it on their side).
const RETRY_TIMER_UNIT: &str =
    "[Unit]\nDescription=NekoServer monthly update, tried again the next night\n";
pub(crate) const RETRY_NIGHT_TIMER: &str = "nekoserver-maintenance-next-night.timer";
/// Runs systemctl with the given arguments: whether it succeeded.
fn systemctl(args: &[&str]) -> bool {
    let mut all = vec!["systemctl"];
    all.extend_from_slice(args);
    common::probe(&all, 60).0 == 0
}
/// Write the next night's timer (`when`, a systemd calendar time) into `units` and switch
/// it on, or with no `when` switch it off and remove it; `systemctl` runs systemctl with
/// the given arguments. A night the server was off for is caught up at its next start
/// (Persistent=true): the run then waits for the night when it starts in the day ("Not
/// started", tried again the next night).
fn retry_timer(units: &Path, when: Option<&str>, systemctl: &dyn Fn(&[&str]) -> bool) -> bool {
    let Some(when) = when else {
        systemctl(&["disable", "--now", RETRY_NIGHT_TIMER]);
        let _ = fs::remove_file(units.join(RETRY_NIGHT_TIMER));
        return systemctl(&["daemon-reload"]);
    };
    let text = format!(
        "{RETRY_TIMER_UNIT}[Timer]\nOnCalendar={when}\nAccuracySec=1min\nPersistent=true\nUnit=nekoserver-maintenance.service\n[Install]\nWantedBy=timers.target\n"
    );
    common::atomic(&units.join(RETRY_NIGHT_TIMER), text.as_bytes(), 0o644).is_ok()
        && systemctl(&["daemon-reload"])
        && systemctl(&["enable", RETRY_NIGHT_TIMER])
        && systemctl(&["restart", RETRY_NIGHT_TIMER])
}
/// A monthly check that passed needs no try the next night: the timer an earlier failure
/// set is switched off (when you then started the check by hand, as its message says you
/// may, it would otherwise run a second full check). Only when NekoServer's timer file is
/// there, so a month without one reloads nothing.
fn retry_not_needed(units: &Path, systemctl: &dyn Fn(&[&str]) -> bool) {
    if units.join(RETRY_NIGHT_TIMER).exists() {
        retry_timer(units, None, systemctl);
    }
}
/// `day` ("YYYY-MM-DD"), or the day after when it is the weekly update night (`update_day`,
/// "Mon" to "Sun"): both start at the same time, and one would lose its night.
fn past_update_night(day: &str, update_day: &str) -> String {
    match chrono::NaiveDate::parse_from_str(day, "%Y-%m-%d") {
        Ok(date) if date.format("%a").to_string() == update_day => date
            .succ_opt()
            .map_or(day.to_string(), |next| next.format("%Y-%m-%d").to_string()),
        _ => day.to_string(),
    }
}
/// Tomorrow's date (local time, "YYYY-MM-DD") for a valid "HH:MM", else None.
fn next_night(time: &str) -> Option<String> {
    // SAFETY: with a null pointer, time only returns the clock and writes nothing.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let now = unsafe { libc::time(std::ptr::null_mut()) };
    next_night_at(time, now, &local_date)
}
/// The calendar date `stamp` falls on in the server's time zone (TZ, which the service
/// runs with, like the monthly timer).
fn local_date(stamp: libc::time_t) -> Option<chrono::NaiveDate> {
    let mut value = std::mem::MaybeUninit::<libc::tm>::uninit();
    // SAFETY: `stamp` and `value` live through the call and localtime_r writes only `value`; it
    // reads TZ, which this program never changes.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    if unsafe { libc::localtime_r(&stamp, value.as_mut_ptr()) }.is_null() {
        return None;
    }
    // SAFETY: localtime_r did not fail (checked just above), so it filled `value`.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let tm = unsafe { value.assume_init() };
    chrono::NaiveDate::from_ymd_opt(tm.tm_year + 1900, (tm.tm_mon + 1) as u32, tm.tm_mday as u32)
}
/// Tomorrow: the calendar day after the one `now` falls on (`local` gives it), never now
/// plus 24 hours. On the night the clocks go back the day has 25 hours, so from any
/// moment before the repeated hour now plus 24 hours is still today: the retry timer
/// would be set for a time already passed and fire at once, by day, while the report
/// promised the next night.
fn next_night_at(
    time: &str,
    now: libc::time_t,
    local: &dyn Fn(libc::time_t) -> Option<chrono::NaiveDate>,
) -> Option<String> {
    let valid = regex::Regex::new(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$").ok()?;
    if !valid.is_match(time) {
        return None;
    }
    Some(local(now)?.succ_opt()?.format("%Y-%m-%d").to_string())
}
fn hourly_retry() -> bool {
    std::env::var_os(RETRY_ENV).is_some_and(|v| v == "1")
}
/// No unfinished monthly run: no journal, no part's update left part-way, and the last
/// run's report doesn't still say "running" (a run cut off before it wrote its journal is
/// marked failed by recovery).
fn nothing_to_finish(data: &Path) -> bool {
    !Path::new(*JOURNAL).exists()
        && !parts::any_changing(data)
        && ["maintenance", "updates"].iter().all(|job| {
            load(&data.join(format!("reports/jobs/{job}.json")))
                .map_or(true, |r| r["status"] != "running")
        })
}
/// What the dashboard says about a monthly check or an app update (`update`) that was
/// cut off (a power cut, a restart) before its update was installed, once the resume
/// service has put things right.
fn cut_off_reason(phase: Option<&str>, update: bool) -> String {
    let what = match (phase, update) {
        (Some("snapshot"), false) => {
            "The monthly check stopped while it was taking the snapshot, with the apps stopped"
        }
        (Some("snapshot"), true) => {
            "An app update stopped while it was taking its snapshot, with the app stopped"
        }
        (Some("backed_up"), false) => "The monthly check stopped while it was testing the snapshot",
        (Some("backed_up"), true) => {
            "An app update stopped just before the new version was installed"
        }
        (Some("updating"), false) => {
            "The monthly check stopped while it was starting the apps again"
        }
        (Some("updating"), true) => {
            "An app update stopped while the new version was being installed"
        }
        (Some(_), false) => "The monthly check stopped half way",
        (Some(_), true) => "An app update stopped half way",
        (None, false) => "The monthly check stopped before it took the snapshot",
        // Between two apps, or at a part beside them, which takes no snapshot.
        (None, true) => "The app updates stopped between two updates",
    };
    let mut said = vec![
        what,
        "Perhaps your server restarted, or the time limit was reached",
        "The apps it had stopped were started again as they were",
    ];
    if update {
        said.push("Apps that were already updated keep their new versions");
    }
    said.push("It runs again at its next time");
    sentences(said)
}
/// The update was installed (the journal says so): finishing it never rolls back.
fn committed() -> bool {
    load(Path::new(*JOURNAL)).is_ok_and(|j| j["phase"] == "committed")
}
#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    /// A part's update cut off part-way brings the resume service to work at boot, which
    /// puts its previous image back before the nest's tick starts anything.
    #[test]
    fn a_part_update_cut_off_part_way_is_finished_at_boot() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-part-boot-{}", std::process::id()));
        let marker = parts::changing(&data).join("rest-server.json");
        fs::create_dir_all(marker.parent().unwrap()).unwrap();
        fs::write(&marker, r#"{"part": "rest-server"}"#).unwrap();
        assert!(!nothing_to_finish(&data));
        // rc.12's single record too, before it is moved.
        fs::remove_dir_all(parts::changing(&data)).unwrap();
        let single = data.join(crate::updates::FOLDER).join("part-update.json");
        fs::write(&single, r#"{"part": "rest-server"}"#).unwrap();
        assert!(!nothing_to_finish(&data));
        let _ = fs::remove_dir_all(&data);
    }
    /// The update's check reads the folders setup wrote down, never works them out again
    /// (from the drive, then a fixed name).
    #[test]
    fn the_updates_check_reads_the_folders_setup_wrote_down() {
        let (data, media) = (Path::new("/srv/n"), Path::new("/mnt/m"));
        let music = |library: &str| {
            json!({"services": {"navidrome": {"image": "x", "networks": {"default": null},
                "ports": [{"host_ip": "127.0.0.1", "target": 4533, "published": "4533"}],
                "volumes": [{"type": "bind", "source": library, "target": "/music", "read_only": true}]}}})
        };
        let written = json!({"paths": {"music": "/mnt/m/songs"}});
        assert!(valid_model(&music("/mnt/m/songs"), "navidrome", data, media, &written).is_ok());
        assert!(valid_model(
            &music("/srv/n/library/music"),
            "navidrome",
            data,
            media,
            &written
        )
        .is_err());
        // Older settings without them: shared.json's own folder.
        assert!(valid_model(
            &music("/srv/n/library/music"),
            "navidrome",
            data,
            media,
            &Value::Null
        )
        .is_ok());
    }
    #[test]
    fn a_snapshots_immich_file_is_checked_with_the_updates_own_rules() {
        let (upload, db) = (
            Path::new("/srv/n/photos/immich-library"),
            Path::new("/srv/n/appdata/immich/postgres"),
        );
        let env = json!({"DB_PASSWORD": "x"});
        let model = json!({"services": {
            "immich-server": {"image": "a", "environment": env, "volumes": [
                {"type": "bind", "source": upload, "target": "/data"},
                {"type": "bind", "source": "/etc/localtime", "target": "/etc/localtime", "read_only": true}]},
            "immich-machine-learning": {"image": "b", "volumes": [{"type": "volume", "source": "model-cache", "target": "/cache"}]},
            "redis": {"image": "c", "privileged": false},
            "database": {"image": "d", "environment": {"POSTGRES_PASSWORD": "x"}, "volumes": [
                {"type": "bind", "source": db, "target": "/var/lib/postgresql/data"}]}}});
        snapshot_ok(&model, upload, db).unwrap();
        let mut changed = model.clone();
        changed["services"]["immich-server"]["devices"] = json!(["/dev/dri:/dev/dri"]);
        assert!(snapshot_ok(&changed, upload, db).is_err()); // a restore test runs without it
        let mut changed = model.clone();
        changed["services"]["immich-server"]["volumes"][1]["read_only"] = json!(false);
        assert!(snapshot_ok(&changed, upload, db).is_err()); // the clock only read-only
        let mut changed = model.clone();
        changed["services"]["database"]["environment"]["POSTGRES_PASSWORD"] = json!("y");
        assert!(snapshot_ok(&changed, upload, db).is_err()); // not its own database
        assert!(snapshot_ok(&model, upload, Path::new("/elsewhere")).is_err());
    }
    #[test]
    fn a_due_release_is_started_when_a_cut_off_run_cannot_be_finished() {
        // The newer release finishes it first (upgrade.py); without it the server stays stuck.
        // Started by the night's stop step once it fails too, never by the night itself:
        // the stop step would then hold the lock and the night service while the upgrade
        // looks at them.
        let source = include_str!("maintenance.rs");
        let night = &source[source.find("pub fn update_apps(").unwrap()..];
        let failed = &night[night.find("if let Err(e) = resume(").unwrap()..];
        assert!(!failed[..failed.find("return reported(e)").unwrap()].contains("start_release("));
        let stop = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let failed = &stop[stop.find("Err(e) if recover =>").unwrap()..];
        let failed = &failed[..failed.find("return Err(e)").unwrap()];
        // It hands the lock over: started first, let go of once the upgrade is at work.
        assert!(failed.find("SERVICE_RESULT").unwrap() < failed.find("start_release(").unwrap());
        assert!(failed.find("start_release(").unwrap() < failed.find("drop(_lock)").unwrap());
        let night = &night[night.find("let system = only.is_none()").unwrap()..];
        assert!(night.find("start_release(").unwrap() < night.find("drop((_usb, _lock))").unwrap());
        // The Upgrade button does not wait for it either.
        let control = include_str!("control.rs");
        let button = &control[control.find("fn start_upgrade(").unwrap()..];
        let button = &button[..button.find("drive_missing(").unwrap()];
        assert!(
            button.find("journals[0] = Path::new(\"\")").unwrap()
                < button
                    .find("job_waits(apps::Change::Apps(None), &journals)")
                    .unwrap()
        );
        assert!(include_str!("apps.rs").contains("[\n        Path::new(*maintenance::JOURNAL),"));
    }
    #[test]
    fn nothing_that_stops_apps_starts_while_nekoserver_is_upgraded() {
        let source = include_str!("maintenance.rs");
        for start in [
            "pub fn check_updates(",
            "pub fn update_apps(",
            "pub fn run(",
        ] {
            let body = &source[source.find(start).unwrap()..];
            let body = &body[..body.find("\n}\n").unwrap()];
            assert!(body.contains("no_upgrade()?;"), "{start}");
        }
        // The same record upgrade.py keeps, and app restarts wait for it too.
        assert!(include_str!("../../upgrade.py").contains("JOURNAL = RECOVERY['upgrade'][0]"));
        assert!(UPGRADE_JOURNAL.ends_with("/upgrade.json"));
        assert!(include_str!("../../migrate.py")
            .contains("JOURNAL = Path('/etc/nekoserver-backups/migrate.json')"));
        assert!(MIGRATE_JOURNAL.ends_with("/migrate.json"));
        assert!(include_str!("apps.rs").contains("Path::new(*maintenance::UPGRADE_JOURNAL)"));
    }
    /// An update snapshot of `app` at `at`: installed (`done`) or not, as the weekly
    /// update leaves it.
    fn update_run(media: &Path, run: &str, app: &str, at: f64, done: bool, old: Option<char>) {
        use std::os::unix::fs::DirBuilderExt;
        let dir = media.join(UPDATE_FOLDER).join(run);
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&dir)
            .unwrap();
        let mut sums = json!({});
        for key in ["data", "media", "images"] {
            let archive = dir.join(format!("{key}.tar"));
            fs::write(&archive, format!("{run} {key}")).unwrap();
            sums[key] = json!(common::digest(&archive).unwrap());
        }
        common::atomic_json(
            &dir.join("manifest.json"),
            &json!({"format":"neko-maintenance-v1","kind":"update","apps":[app],"created_at":at,"sha256":sums}),
        )
        .unwrap();
        if let Some(c) = old {
            common::atomic_json(
                &dir.join(format!("{app}-old.json")),
                &json!({"services":{app:{"image":format!("sha256:{}", c.to_string().repeat(64))}}}),
            )
            .unwrap();
        }
        if done {
            fs::write(dir.join("result.json"), b"{}").unwrap();
        }
    }
    #[test]
    fn each_app_keeps_its_own_two_newest_update_snapshots() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-update-runs-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let media = root.join("hdd");
        update_run(&media, "100-1", "jellyfin", 100.0, true, None);
        update_run(&media, "150-1", "jellyfin", 150.0, false, None); // undone
        update_run(&media, "200-1", "jellyfin", 200.0, true, None);
        update_run(&media, "250-1", "immich", 250.0, true, None);
        update_run(&media, "300-1", "jellyfin", 300.0, true, None);
        let report = prune_updates(&root.join("ssd"), &media, "jellyfin", Some("300-1")).unwrap();
        assert_eq!(report["removed"], json!(["100-1", "150-1"]));
        // Another app's snapshot is never touched by this one's retention.
        assert_eq!(update_runs(&media).unwrap(), ["200-1", "250-1", "300-1"]);
        // The Updates page: the newest snapshot holding the app, and its last update.
        let history = app_history(&media, "jellyfin");
        assert_eq!(history["last_snapshot"], json!(300.0));
        assert_eq!(
            history["last_update"],
            json!({"at": 300.0, "result": "installed"})
        );
        update_run(&media, "400-1", "jellyfin", 400.0, false, None);
        assert_eq!(
            app_history(&media, "jellyfin")["last_update"]["result"],
            "undone"
        );
        // An update its journal still names (at work, or left broken and waiting to be put
        // back) is not called undone, nor passed over for an older one.
        let source = include_str!("maintenance.rs");
        let history = &source[source.find("fn app_history(").unwrap()..];
        let last = &history[history.find("let last = ").unwrap()..];
        assert!(last.contains(
            "let how = if journal_names(active.as_ref(), run) {\n            \"unfinished\""
        ));
        assert!(!last[..last.find("let how").unwrap()].contains("return None"));
        assert_eq!(
            app_history(&media, "sonarr"),
            json!({"last_snapshot": null, "last_update": null})
        );
        // A monthly snapshot counts only when it holds the app and passed its restore test.
        let monthly = |run: &str, apps: Value, at: f64, tested: bool| {
            let dir = media.join(MONTHLY_FOLDER).join(run);
            fs::create_dir_all(&dir).unwrap();
            common::atomic_json(
                &dir.join("manifest.json"),
                &json!({"apps":apps,"created_at":at}),
            )
            .unwrap();
            if tested {
                fs::write(dir.join("restore-tests.json"), b"{}").unwrap();
            }
        };
        monthly("500-1", json!(["sonarr"]), 500.0, true);
        monthly("600-1", json!(["jellyfin", "sonarr"]), 600.0, false);
        monthly("700-1", json!(["immich"]), 700.0, true);
        assert_eq!(app_history(&media, "sonarr")["last_snapshot"], json!(500.0));
        assert_eq!(
            app_history(&media, "jellyfin")["last_snapshot"],
            json!(400.0)
        );
        let _ = fs::remove_dir_all(root);
    }
    /// A downloaded Compose file must never give an app the host's whole filesystem
    /// through a named volume defined as a bind, nor any device.
    #[test]
    fn a_compose_file_gets_no_host_folder_through_a_volume_and_no_device_but_the_chip() {
        let root = scratch("volume-device");
        let (data, media) = (root.join("srv"), root.join("mnt"));
        let port = json!([{"host_ip": "127.0.0.1", "published": "8096", "target": 8096}]);
        let plain = json!({"services": {"jellyfin": {"image": "sha256:8", "ports": port}}});
        let with = |key: &str, value: Value| {
            let mut m = plain.clone();
            m["services"]["jellyfin"][key] = value;
            m
        };
        let ok = |m: &Value| valid_model(m, "jellyfin", &data, &media, &Value::Null).is_ok();
        // The chip, as NekoServer's own files give it, in both of Compose's shapes.
        assert!(ok(&with("devices", json!(["/dev/dri:/dev/dri"]))));
        assert!(ok(&with(
            "devices",
            json!([{"source": "/dev/dri", "target": "/dev/dri", "permissions": "rwm"}])
        )));
        assert!(ok(&with(
            "devices",
            json!(["/dev/dri/renderD128:/dev/dri/renderD128:rw"])
        )));
        for odd in [
            json!(["/dev/sda:/dev/sda"]),
            json!(["/dev/mem"]),
            json!(["/dev/dri:/dev/other"]),
            json!(["/dev/dri/../sda:/dev/dri/../sda"]),
            json!([{"source": "/dev/kmsg", "target": "/dev/kmsg"}]),
            json!([{"source": "/dev/dri", "target": "/dev/dri", "cgroup": "a"}]),
            json!("/dev/dri:/dev/dri"),
        ] {
            assert!(!ok(&with("devices", odd.clone())), "{odd}");
        }
        assert!(!ok(&with("device_cgroup_rules", json!(["a *:* rwm"]))));
        assert!(!ok(&with("gpus", json!("all"))));
        assert!(!ok(&with("runtime", json!("nvidia"))));
        // The chip only for the apps that use it.
        let mut redis = json!({"services": {}});
        for s in [
            "immich-server",
            "immich-machine-learning",
            "database",
            "redis",
        ] {
            redis["services"][s] = json!({"image": "sha256:8"});
        }
        redis["services"]["redis"]["devices"] = json!(["/dev/dri:/dev/dri"]);
        assert!(!gpu_only("redis", &redis["services"]["redis"]));
        assert!(gpu_only(
            "immich-server",
            &json!({"devices": ["/dev/dri:/dev/dri"]})
        ));
        // Named volumes: Docker's own storage only.
        let named = |def: Value| {
            let mut m = plain.clone();
            m["volumes"] = json!({"cache": def});
            ok(&m)
        };
        assert!(named(json!({"name": "neko-jellyfin_cache"})));
        assert!(named(json!(null)));
        assert!(named(
            json!({"name": "neko-jellyfin_cache", "driver": "local", "driver_opts": {}})
        ));
        for odd in [
            json!({"driver_opts": {"type": "none", "o": "bind", "device": "/"}}),
            json!({"driver": "local", "driver_opts": {"device": "/etc"}}),
            json!({"driver": "sshfs"}),
            json!({"external": true, "name": "someone-elses"}),
            json!("bind"),
            // Any other name is refused: Compose would use it as it is, even a volume
            // that already exists with other storage or someone else's files in it.
            json!({"name": "x"}),
            json!({"name": "neko-nextcloud_cache"}),
        ] {
            assert!(!named(odd.clone()), "{odd}");
        }
        let mut list = plain.clone();
        list["volumes"] = json!(["x"]);
        assert!(!ok(&list));
        let _ = fs::remove_dir_all(root);
    }
    /// Setup's first Immich install uses this same check (check-compose), so the rules
    /// exist once.
    #[test]
    fn setup_checks_a_compose_model_with_the_updates_rules() {
        let root = scratch("check-compose");
        let cfg = root.join("settings.json");
        fs::write(
            &cfg,
            r#"{"data_mount":"/srv/neko","media_mount":"/mnt/neko"}"#,
        )
        .unwrap();
        let model = root.join("model.json");
        let args = |app: &str| {
            Args(std::collections::BTreeMap::from([
                ("config".to_string(), cfg.to_string_lossy().into_owned()),
                ("app".to_string(), app.to_string()),
                ("model".to_string(), model.to_string_lossy().into_owned()),
            ]))
        };
        let port = json!([{"host_ip": "127.0.0.1", "published": "8096", "target": 8096}]);
        fs::write(
            &model,
            json!({"services": {"jellyfin": {"image": "x", "ports": port}}}).to_string(),
        )
        .unwrap();
        assert!(check_compose(&args("jellyfin")).is_ok());
        fs::write(
            &model,
            json!({"services": {"jellyfin": {"image": "x", "ports": port, "cap_add": ["ALL"]}}})
                .to_string(),
        )
        .unwrap();
        assert!(check_compose(&args("jellyfin")).is_err());
        assert!(check_compose(&args("../etc")).is_err());
        let _ = fs::remove_dir_all(root);
    }
    /// Setup asks where the photos, the music and Nextcloud's files live; the update's
    /// check accepts the folders where they are, and only those.
    #[test]
    fn the_apps_folders_are_checked_where_setup_put_them() {
        let (data, media) = (Path::new("/srv/neko"), Path::new("/mnt/neko"));
        let port = json!([{"host_ip": "127.0.0.1", "published": "4533", "target": 4533}]);
        let navidrome = |source: &Path| {
            json!({"services": {"navidrome": {"image": "sha256:8", "ports": port,
                "volumes": [{"type": "bind", "source": source.join("library/music"), "target": "/music", "read_only": true}]}}})
        };
        let on_media = json!({"music": "media"});
        assert!(valid_model(&navidrome(data), "navidrome", data, media, &Value::Null).is_ok());
        assert!(valid_model(&navidrome(media), "navidrome", data, media, &Value::Null).is_err());
        assert!(valid_model(
            &navidrome(media),
            "navidrome",
            data,
            media,
            &json!({"locations": on_media})
        )
        .is_ok());
        assert!(valid_model(
            &navidrome(data),
            "navidrome",
            data,
            media,
            &json!({"locations": on_media})
        )
        .is_err());
        let at = |locations: Value, what: &str| {
            common::saved_path(
                &json!({"data_mount": data, "media_mount": media, "locations": locations}),
                what,
            )
            .unwrap()
        };
        assert!(at(json!({"cloud": "ssd"}), "cloud").starts_with(data));
        assert!(at(Value::Null, "cloud").starts_with(media));
        assert!(at(Value::Null, "photos").starts_with(data));
        let cfg = json!({"data_mount": "/srv/neko", "media_mount": "/mnt/neko", "locations": {"photos": "media"}});
        assert_eq!(
            common::photo_library(&cfg).unwrap(),
            media.join("photos/immich-library")
        );
        assert!(common::files_root(
            &json!({"data_mount": "/srv/neko", "locations": {"photos": "usb"}}),
            "photos"
        )
        .is_err());
    }
    #[test]
    fn a_model_keeps_to_its_own_networks() {
        // The networks are checked too.
        let port = json!([{"host_ip": "127.0.0.1", "published": "5055", "target": 5055}]);
        let (data, media) = (Path::new("/srv/neko"), Path::new("/mnt/neko"));
        let seerr = |networks: Value, service: Value| {
            let mut m = json!({"services": {"seerr": {"image": "sha256:1", "ports": port}}, "networks": networks});
            for (k, v) in service.as_object().unwrap() {
                m["services"]["seerr"][k] = v.clone();
            }
            valid_model(&m, "seerr", data, media, &Value::Null)
        };
        let shared =
            json!({"neko-media": {"name": "nekoserver-media", "ipam": {}, "external": true}});
        assert!(seerr(shared.clone(), json!({"networks": {"neko-media": null}})).is_ok());
        assert!(seerr(shared.clone(), json!({"networks": ["neko-media"]})).is_ok());
        for (networks, service) in [
            (
                json!({"hostnet": {"external": true, "name": "host"}}),
                json!({"networks": ["hostnet"]}),
            ),
            (
                json!({"default": {"driver": "macvlan", "driver_opts": {"parent": "eth0"}}}),
                json!({}),
            ),
            (
                json!({"x": {"external": true, "name": "neko-nextcloud_default"}}),
                json!({}),
            ),
            (
                json!({"default": {"ipam": {"config": [{"subnet": "192.168.1.0/24"}]}}}),
                json!({}),
            ),
            (
                shared.clone(),
                json!({"networks": {"neko-media": {"aliases": ["sonarr", "prowlarr"]}}}),
            ),
            (
                shared.clone(),
                json!({"container_name": "radarr", "networks": ["neko-media"]}),
            ),
            (shared.clone(), json!({"networks": ["elsewhere"]})),
        ] {
            assert!(
                seerr(networks.clone(), service.clone()).is_err(),
                "{networks} {service}"
            );
        }
        // Immich's own file: its project's default network, its own container names.
        let immich = json!({"default": {"name": "neko-immich_default", "ipam": {}}});
        assert!(networks_ok("immich", &json!({"networks": immich, "services": {"database": {"container_name": "immich_postgres", "networks": {"default": null}}}})).is_ok());
        // Only the download apps see the whole media library.
        let library = |name: &str| {
            let m = json!({"services": {name: {"image": "sha256:1", "ports": port,
                "volumes": [{"type": "bind", "source": "/mnt/neko/library", "target": "/lib"}]}}});
            valid_model(&m, name, data, media, &Value::Null).is_ok()
        };
        assert!(library("radarr") && library("sonarr") && library("bazarr"));
        assert!(!library("seerr") && !library("prowlarr") && !library("navidrome"));
        // qBittorrent sees the downloads only: not the library, nor the person's own folders.
        let bound = |name: &str, source: &str| {
            let m = json!({"services": {name: {"image": "sha256:1", "ports": port,
                "volumes": [{"type": "bind", "source": source, "target": "/data"}]}}});
            valid_model(&m, name, data, media, &Value::Null).is_ok()
        };
        assert!(bound("qbittorrent", "/mnt/neko/library/downloads"));
        assert!(bound("qbittorrent", "/srv/neko/library/downloads/music"));
        assert!(!bound("qbittorrent", "/mnt/neko/library"));
        assert!(!bound("qbittorrent", "/mnt/neko/library/existing"));
        assert!(!bound("qbittorrent", "/mnt/neko/library/movies"));
        assert!(bound("radarr", "/mnt/neko/library/existing"));
        assert!(bound("bazarr", "/mnt/neko/library/existing"));
        // A bind's propagation could carry mounts out of the container.
        let m = json!({"services": {"seerr": {"image": "sha256:1", "ports": port, "volumes": [
            {"type": "bind", "source": "/srv/neko/appdata/seerr", "target": "/c", "bind": {"propagation": "rshared"}}]}}});
        assert!(valid_model(&m, "seerr", data, media, &Value::Null).is_err());
    }
    #[test]
    fn byparr_may_run_beside_prowlarr_and_nowhere_else() {
        let (data, media) = (Path::new("/srv/neko"), Path::new("/mnt/neko"));
        let port = json!([{"host_ip": "127.0.0.1", "published": "9696", "target": 9696}]);
        let shared = json!({"neko-media": {"external": true, "name": "nekoserver-media"}});
        let model = |name: &str, byparr: Value| {
            json!({"networks": shared, "services": {
                name: {"image": "sha256:1", "ports": port, "networks": ["neko-media"]},
                "byparr": byparr}})
        };
        let plain = json!({"image": "sha256:2", "shm_size": "1gb", "tmpfs": ["/tmp:exec,mode=1777,size=1G"],
            "security_opt": ["no-new-privileges:true"], "networks": ["neko-media"]});
        let ok = |m: &Value, name: &str| valid_model(m, name, data, media, &Value::Null).is_ok();
        assert!(ok(&model("prowlarr", plain.clone()), "prowlarr"));
        // Nothing of Byparr's is published, and no other app gets it.
        let mut published = plain.clone();
        published["ports"] = json!([{"host_ip": "127.0.0.1", "published": "8191", "target": 8191}]);
        assert!(!ok(&model("prowlarr", published), "prowlarr"));
        assert!(!ok(&model("sonarr", plain.clone()), "sonarr"));
        // Byparr on a network with Prowlarr alone (no way out) and one of its own to go out.
        let mut apart = model("prowlarr", plain.clone());
        apart["networks"]["byparr"] =
            json!({"name": "neko-prowlarr_byparr", "ipam": {}, "internal": true});
        apart["networks"]["byparr-internet"] =
            json!({"name": "neko-prowlarr_byparr-internet", "ipam": {}});
        apart["services"]["prowlarr"]["networks"] = json!(["neko-media", "byparr"]);
        apart["services"]["byparr"]["networks"] = json!(["byparr", "byparr-internet"]);
        assert!(ok(&apart, "prowlarr"));
        let mut odd = apart.clone();
        odd["networks"]["byparr"]["internal"] = json!("yes");
        assert!(!ok(&odd, "prowlarr"));
        odd["networks"]["byparr"] = json!({"name": "neko-sonarr_default", "internal": true});
        assert!(!ok(&odd, "prowlarr"));
    }
    /// A new Immich release keeps the graphics device and the rights setup gave Immich.
    #[test]
    fn a_new_release_keeps_the_additions_setup_wrote() {
        let top = crate::testkit::temp_dir().join(format!("neko-additions-{}", std::process::id()));
        let (from, to) = (top.join("current"), top.join("new"));
        fs::create_dir_all(&from).unwrap();
        fs::create_dir_all(&to).unwrap();
        fs::write(from.join(HARDENING), "services: {}\n").unwrap();
        keep_additions(&from, &to).unwrap();
        assert_eq!(
            fs::read_to_string(to.join(HARDENING)).unwrap(),
            "services: {}\n"
        );
        assert!(!to.join(HARDWARE).exists());
        fs::write(from.join(HARDWARE), "services: {}\n").unwrap();
        keep_additions(&from, &to).unwrap();
        assert!(to.join(HARDWARE).is_file());
        let _ = fs::remove_dir_all(top);
    }
    #[test]
    fn only_the_volume_compose_made_for_the_app_is_used() {
        let ours = json!({"Driver": "local", "Options": null, "Labels": {
            "com.docker.compose.project": "neko-immich", "com.docker.compose.volume": "model-cache"}});
        assert!(volume_is_ours("immich", "model-cache", &ours));
        let mut empty = ours.clone();
        empty["Options"] = json!({});
        assert!(volume_is_ours("immich", "model-cache", &empty));
        // A volume made by hand under that name (no labels, or another app's, or binding a
        // folder of this PC) is not ours: Compose would use it as it is.
        let mut by_hand = ours.clone();
        by_hand["Labels"] = Value::Null;
        let mut bound = ours.clone();
        bound["Options"] = json!({"type": "none", "o": "bind", "device": "/root"});
        let mut other = ours.clone();
        other["Labels"]["com.docker.compose.project"] = json!("neko-nextcloud");
        let mut driver = ours.clone();
        driver["Driver"] = json!("sshfs");
        for odd in [by_hand, bound, other, driver] {
            assert!(!volume_is_ours("immich", "model-cache", &odd), "{odd}");
        }
        assert!(!volume_is_ours("immich", "cache", &ours));
    }
    #[test]
    fn a_compose_file_never_gains_more_than_neko_servers_apps_have() {
        // Secrets and configs read from this PC's files are refused with the file's other
        // settings.
        let port = json!([{"host_ip": "127.0.0.1", "published": "8096", "target": 8096}]);
        let (data, media) = (Path::new("/srv/neko"), Path::new("/mnt/neko"));
        for (key, value) in [
            ("secrets", json!({"key": {"file": "/root/.ssh/id_ed25519"}})),
            ("configs", json!({"settings": {"file": "/etc/shadow"}})),
        ] {
            let mut m = json!({"services": {"jellyfin": {"image": "sha256:8", "ports": port}}});
            m[key] = value;
            assert_eq!(
                valid_model(&m, "jellyfin", data, media, &Value::Null)
                    .unwrap_err()
                    .to_string(),
                "The app's settings file (compose.yaml) uses settings NekoServer can't back up, such as secrets or configs"
            );
        }
        // NekoServer's own apps' setting passes: written with "=" (Docker warns at every
        // start about ":"), and with ":" as releases before rc.13 wrote it.
        for setting in ["no-new-privileges=true", "no-new-privileges:true"] {
            assert!(!widens_rights(
                &json!({"image": "x", "security_opt": [setting]})
            ));
        }
        assert!(widens_rights(
            &json!({"security_opt": ["seccomp=unconfined"]})
        ));
        assert!(!widens_rights(&json!({"image": "x"})));
        // Rights taken away, and the linuxserver images' own given back after that.
        for fewer in [
            json!({"image": "x", "cap_drop": ["ALL"], "read_only": true}),
            json!({"image": "x", "cap_drop": ["ALL"],
                "cap_add": ["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE", "FOWNER", "KILL"]}),
            json!({"image": "x", "cap_add": ["cap_chown"]}),
        ] {
            assert!(!widens_rights(&fewer), "{fewer}");
        }
        for extra in [
            json!({"cap_add": ["NET_ADMIN"]}),
            json!({"cap_add": ["CHOWN", "NET_RAW"]}),
            json!({"cap_add": "CHOWN"}),
            json!({"cap_drop": "ALL"}),
            json!({"read_only": "no"}),
            json!({"volumes_from": ["neko-nextcloud-nextcloud-1"]}),
            json!({"cap_add": ["SYS_ADMIN"]}),
            json!({"security_opt": ["apparmor:unconfined"]}),
            json!({"security_opt": "seccomp:unconfined"}),
            json!({"userns_mode": "host"}),
            json!({"cgroup": "host"}),
        ] {
            assert!(widens_rights(&extra), "{extra}");
        }
        // The update's check refuses them: a model that asks for one is not used.
        let port = json!([{"host_ip": "127.0.0.1", "published": "8096", "target": 8096}]);
        let (data, media) = (Path::new("/srv/neko"), Path::new("/mnt/neko"));
        let plain = json!({"services": {"jellyfin": {"image": "sha256:8", "ports": port}}});
        assert!(valid_model(&plain, "jellyfin", data, media, &Value::Null).is_ok());
        let mut wider = plain.clone();
        wider["services"]["jellyfin"]["cap_add"] = json!(["SYS_ADMIN"]);
        assert_eq!(
            valid_model(&wider, "jellyfin", data, media, &Value::Null)
                .unwrap_err()
                .to_string(),
            "The app's settings file (compose.yaml) no longer keeps the app separate from the rest of your server, as NekoServer set it up"
        );
    }
    #[test]
    fn an_updates_media_check_waits_for_the_hourly_one() {
        let media = include_str!("media.rs");
        let at = media
            .find("let lock = Path::new(\"/run/nekoserver-media-health.lock\");")
            .unwrap();
        assert!(media[at..at + 400]
            .contains("if a.flag(\"checking\") {\n        common::lock_wait(lock"));
        // Within the time the update gives the whole check (900 s).
        assert!(media[at..at + 400].contains("from_secs(10 * 60)"));
        assert!(include_str!("maintenance.rs")
            .contains("let (code, _) = common::command(&args, 900)?;"));
    }
    #[test]
    fn a_run_cut_off_after_its_commit_is_recorded_and_noted_installed() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-committed-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let (data, snapshot) = (root.join("ssd"), root.join("hdd/run"));
        fs::create_dir_all(&snapshot).unwrap();
        let mut pending = crate::updates::pending(&data);
        crate::updates::record(
            &data,
            &mut pending,
            "jellyfin",
            (
                "abcdef0123456789",
                &crate::updates::Version::label("10.11.3"),
            ),
            1.0,
            7,
        )
        .unwrap();
        crate::updates::save_pending(&data, &pending).unwrap();
        let journal =
            json!({"kind": "update", "candidate": {"app": "jellyfin", "sig": "abcdef0123456789"}});
        finish_committed(&journal, &snapshot, &data);
        assert!(snapshot.join("result.json").is_file());
        assert!(crate::updates::pending(&data)["apps"]["jellyfin"]
            .as_array()
            .is_none_or(Vec::is_empty));
        // The order at the commit: the phase first, then the record.
        let source = include_str!("maintenance.rs");
        let commit = &source[source.find("Persist successful image identities").unwrap()..];
        assert!(
            commit.find("set_phase(\"committed\")?;").unwrap()
                < commit.find("\"result.json\"").unwrap()
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn an_app_that_is_down_is_left_out_of_the_monthly_snapshot_and_named() {
        let running = |name: &str| -> Result<()> {
            match name {
                "immich" => Err(Error::new(
                    "The app immich (immich-machine-learning) is not running as set up",
                )),
                _ => Ok(()),
            }
        };
        let mut notes = vec!["checksum check: passed".to_string()];
        let names = vec!["jellyfin".to_string(), "immich".to_string()];
        assert_eq!(
            apps_running(names, &mut notes, &running).unwrap(),
            ["jellyfin"]
        );
        assert_eq!(
            notes[1],
            "Immich was left out of the monthly snapshot. The app immich (immich-machine-learning) is not running as set up"
        );
        // With no app running there is nothing to snapshot: the check fails, naming why.
        let mut notes = vec![];
        let e = apps_running(vec!["immich".into()], &mut notes, &running).unwrap_err();
        assert!(e.to_string().contains("immich (immich-machine-learning)"));
        assert!(notes.is_empty());
        // Only whether its containers run decides: the health check is running_models',
        // which has the snapshot's config.json (Nextcloud's admin); its failure is retried.
        let source = include_str!("maintenance.rs");
        let audit = &source[source.find("Plan::Audit => apps_running(").unwrap()..];
        let audit = &audit[..audit.find("Plan::Update(c)").unwrap()];
        assert!(audit.contains("containers(name, &mut m)") && !audit.contains("health("));
    }
    #[test]
    fn apps_are_pinned_by_image_id_never_by_tag() {
        let root = crate::testkit::temp_dir().join(format!("neko-pins-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("compose/jellyfin")).unwrap();
        fs::create_dir_all(root.join("compose/immich")).unwrap();
        let id = format!("sha256:{}", "a".repeat(64));
        let tags = json!({"jellyfin": {"services": {"jellyfin": {"image": "jellyfin/jellyfin:latest"}}},
            "immich": {"services": {"immich-server": {"image": "ghcr.io/immich-app/immich-server:v2"}}}});
        // An old pin by tag (as older releases wrote) is made again from what runs.
        common::atomic_json(
            &root.join("compose/jellyfin/maintenance-images.json"),
            &json!({"services": {"jellyfin": {"image": "jellyfin/jellyfin:latest"}}}),
        )
        .unwrap();
        let running = |name: &str, model: &mut Value| -> Result<()> {
            if name == "immich" {
                return Err(Error::new("not running"));
            }
            for v in model["services"].as_object_mut().unwrap().values_mut() {
                v["image"] = json!(format!("sha256:{}", "a".repeat(64)));
            }
            Ok(())
        };
        let pinned = pin_unpinned_with(
            &root,
            &["jellyfin".into(), "immich".into()],
            &tags,
            &running,
        )
        .unwrap();
        assert_eq!(pinned, ["jellyfin"]);
        let pins = common::json(
            &root.join("compose/jellyfin/maintenance-images.json"),
            64_000,
        );
        assert_eq!(pins["services"]["jellyfin"]["image"], json!(id));
        assert!(pinned_by_id(&root, "jellyfin", &tags["jellyfin"]));
        // Not running: no pin by tag is written, and its new version is not downloaded.
        assert!(!root.join("compose/immich/maintenance-images.json").exists());
        assert!(!pinned_by_id(&root, "immich", &tags["immich"]));
        let source = include_str!("maintenance.rs");
        let check = &source[source.find("fn look_for_updates(").unwrap()..];
        assert!(
            check
                .find("if !pinned_by_id(data, name, &models[name.as_str()])")
                .unwrap()
                < check.find("download_updates(cfg").unwrap()
        );
        let _ = fs::remove_dir_all(root);
    }
    /// The download VPN switched on after qBittorrent was pinned: its container is pinned
    /// too before any new version is looked for, so it is never compared by its tag.
    #[test]
    fn a_service_added_since_the_pin_is_pinned_too() {
        let root = crate::testkit::temp_dir().join(format!("neko-pins-vpn-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("compose/qbittorrent")).unwrap();
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        common::atomic_json(
            &root.join("compose/qbittorrent/maintenance-images.json"),
            &json!({"services": {"qbittorrent": {"image": id('a')}}}),
        )
        .unwrap();
        let alone = json!({"services": {"qbittorrent": {"image": id('a')}}});
        let with_vpn = json!({"services": {"qbittorrent": {"image": id('a')},
            "gluetun": {"image": "qmcgaw/gluetun:v3.41.3"}}});
        assert!(pinned_by_id(&root, "qbittorrent", &alone));
        assert!(!pinned_by_id(&root, "qbittorrent", &with_vpn));
        let running = |_: &str, model: &mut Value| -> Result<()> {
            model["services"]["gluetun"]["image"] = json!(id('b'));
            Ok(())
        };
        let models = json!({ "qbittorrent": with_vpn });
        let pinned = pin_unpinned_with(&root, &["qbittorrent".into()], &models, &running).unwrap();
        assert_eq!(pinned, ["qbittorrent"]);
        assert!(pinned_by_id(&root, "qbittorrent", &models["qbittorrent"]));
        let pins = common::json(
            &root.join("compose/qbittorrent/maintenance-images.json"),
            64_000,
        );
        assert_eq!(pins["services"]["gluetun"]["image"], json!(id('b')));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_night_s_failures_are_kept_whole_in_its_report() {
        let tailscale = "Tailscale (Family Nest's machines) new build of 2026-11-12: Docker could not start nekoserver-nest on it (what Docker said is in this run's log). It went back to its previous version".to_string();
        let backup = "Family Nest's backup service 0.15.0: it runs without --private-repos. It went back to its previous version".to_string();
        let both = format!("{tailscale}. {backup}");
        let report = |failed: &[String]| {
            common::sanitize(&night_outcome(&[], failed).unwrap_err().to_string())
        };
        assert_eq!(report(&[tailscale.clone(), backup.clone()]), both);
        let three = [backup.clone(), backup.clone(), tailscale.clone()];
        assert_eq!(
            report(&three),
            format!("{backup}. {backup}. The log of this run has 1 more problem")
        );
        let long = [tailscale.clone(), tailscale.clone(), backup];
        assert_eq!(
            report(&long),
            format!("{tailscale}. The log of this run has 2 more problems")
        );
    }
    #[test]
    fn a_monthly_check_that_runs_past_the_night_is_finished_not_repeated() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn transaction(").unwrap()..];
        let body = &body[..body.find("\nfn finish(").unwrap()];
        let late = body
            .find("\"The night ended before the update could be installed.")
            .unwrap();
        assert!(body[..late]
            .trim_end()
            .ends_with("if !audit && !in_window() {\n        return Err(Error::of(\n            ErrorKind::NightEnded,"));
        // An update the night ended for after its snapshot is deferred, not undone, and
        // its snapshot is not left to be listed as an undone update.
        let due = &source[source.find("fn install_due(").unwrap()..];
        let deferred = due.find("} else if night_was_over(&failure) {").unwrap();
        assert!(
            deferred
                < due
                    .find("not_installed(&app, &version, &failure, (phase, chosen)")
                    .unwrap()
        );
        // Nor is that of any other update that installed nothing.
        let gone = due
            .find("drop_unused_snapshot(&journal, installed, phase);")
            .unwrap();
        assert!(gone < deferred);
        let drop = &source[source.find("fn drop_unused_snapshot(").unwrap()..];
        let drop = &drop[..drop.find("\n}\n").unwrap()];
        assert!(
            drop.contains("if !installed && !rolled_back(phase) {\n        if let Some(snapshot)")
        );
        assert!(drop.contains("fs::remove_dir_all(snapshot)"));
        // One that stopped before its install (no journal yet, or while the app was being
        // stopped) changed nothing, and says so.
        assert!(source.contains("(false, _) => \"{app} {version} was not installed: {failure}. The version of {app} that was installed stays."));
        // Nor does such a failure after an earlier app's update was undone read as undone:
        // only an update undone counts as one.
        assert!(due.contains("undone_now += usize::from(rolled_back(phase));"));
        // An app started again after any cut-off run, also one killed while it stopped, is
        // checked healthy.
        assert!(!source.contains(&["if phase != ", "\"snapshot\" {"].concat()));
    }
    #[test]
    fn an_update_that_stands_is_never_a_failure_while_its_apps_reopen() {
        let source = include_str!("maintenance.rs");
        let due = &source[source.find("fn install_due(").unwrap()..];
        let due = &due[..due.find("\n}\n").unwrap()];
        let broken = due.find("let broken = left_broken(").unwrap();
        assert!(due[..broken].ends_with("if !installed {\n                        "));
        assert!(due[broken..].contains("done.push(format!(\"{app} {version}\"));"));
        let run = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(
            run.contains("Err(e) if installed => {\n                return Ok(backup::Outcome {")
        );
    }
    #[test]
    fn a_media_apps_hiccup_never_undoes_an_immich_or_nextcloud_update() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn transaction(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        assert!(body.contains(
            "let media_run = audit || common::media_services(cfg).contains(&names[0].as_str());"
        ));
        assert_eq!(body.matches("integrations(cfgpath, cfg").count(), 1);
        assert_eq!(body.matches("if media_run {\n").count(), 2);
        assert!(body.contains("first_media_check(cfgpath, cfg, only, &mut notes)?"));
        // The monthly check says a connection that does not work, and still snapshots.
        let first = &source[source.find("fn first_media_check(").unwrap()..];
        let first = &first[..first.find("\n}\n").unwrap()];
        assert!(first.contains("integrations(cfgpath, cfg, None, only)"));
        assert!(
            first.contains("Err(e) if only.is_none() => {\n            notes.push(e.to_string());")
        );
    }
    #[test]
    fn a_run_put_right_at_boot_finishes_only_its_own_report() {
        let source = include_str!("maintenance.rs");
        let run = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(run.contains("journal[\"kind\"].as_str().is_none_or(|k| k == kind)"));
        assert!(
            run.contains("let cut_off = ours(\"audit\")\n            && finish_report(\n                &report,")
        );
        // Also when the monthly check, not the resume service, puts it right.
        let update = run
            .find("if ours(\"update\") {\n        if let Err(e) = finish_report(")
            .unwrap();
        assert!(update < run.find("if recover {\n        let report").unwrap());
        // The monthly check never says it undid an update.
        assert!(!run.contains("\"rolled_back\", json!(true)"));
    }
    #[test]
    fn an_immich_release_not_looked_up_keeps_the_version_waiting() {
        let source = include_str!("maintenance.rs");
        let check = &source[source.find("fn look_for_updates(").unwrap()..];
        let check = &check[..check.find("\n}\n").unwrap()];
        let skip = check
            .find("if !looked_up {\n            continue;")
            .unwrap();
        assert!(check.find("let looked_up = deferred.is_empty();").unwrap() < skip);
        assert!(
            skip < check
                .find("crate::updates::forget(data, &mut pending, name)?")
                .unwrap()
        );
    }
    #[test]
    fn an_update_night_that_starts_too_late_writes_its_report() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("pub fn update_apps(").unwrap()..];
        let run = &body[body
            .find("backup::execute_with(Some(&data), \"updates\"")
            .unwrap()..];
        let late = run.find("partial: Some(json!([NIGHT_USED_UP])),").unwrap();
        assert!(late < run.find("install_due(").unwrap());
        assert!(!body[..body.find("\n}\n").unwrap()].contains("only within the configured night"));
    }
    #[test]
    fn an_app_update_that_fails_never_holds_the_security_updates_up() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("let system = only.is_none()").unwrap()..];
        assert!(!body[..body.find(';').unwrap()].contains("result.is_ok()"));
        // Nor NekoServer's own release.
        let release = &source[source.find("let release = (only.is_none()\n").unwrap()..];
        assert!(!release[..release.find(';').unwrap()].contains("result.is_ok()"));
        // But not beside the way back of an app left broken (the stop step's resume).
        assert!(release[..release.find(';').unwrap()].contains("!Path::new(*JOURNAL).exists()"));
        // Nor beside an upgrade record or a move left part-way, which upgrade.py refuses.
        assert!(release[..release.find(';').unwrap()].contains("&& no_upgrade().is_ok()"));
        // Nor beside a Drives page change left part-way, which upgrade.py refuses too.
        assert!(
            release[..release.find(';').unwrap()].contains("&& !crate::storage::JOURNAL.exists())")
        );
        // Nor the system's own updates, whichever job starts them.
        let start = include_str!("system_update.rs");
        let start = &start[start.find("pub fn start(").unwrap()..];
        assert!(start[..start.find("systemctl").unwrap()].contains("} else if !journal.exists() {"));
        // Past the night they are not started, and that is said (system_update::start).
        assert!(!body[..body.find(';').unwrap()].contains("night(&cfg)"));
        assert!(body.contains("crate::system_update::Kind::Security,"));
        assert!(source.contains("crate::system_update::Kind::All,"));
        assert!(body.contains("&data,\n            night(&cfg),\n"));
    }
    #[test]
    fn update_now_of_a_version_the_night_installed_keeps_the_nights_report() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("pub fn update_apps(").unwrap()..];
        let installed = body.find("crate::updates::signature(&m) == *sig").unwrap();
        let run = body.find("let result = backup::execute_with(").unwrap();
        assert!(installed < run);
        assert!(body[installed..run].contains("return Ok(());"));
    }
    #[test]
    fn update_now_that_cannot_start_writes_its_report() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("pub fn update_apps(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        // Every step before the run's own report goes through `reported`, which writes a
        // failed report for Update now.
        let early = &body[body.find("let ready = (|| {").unwrap()..body.find("})();").unwrap()];
        for step in ["mounts(", "update_now_target("] {
            assert!(early.contains(step), "{step}");
        }
        // On the update night the security updates still start (they check their own
        // drives: an extra films drive away does not stop them).
        assert!(
            body.contains("Err(e) => {\n            security();\n            return reported(e);")
        );
        assert!(body.contains("Err(e) if update_now => return reported(e),"));
        // The night's wait for the locks that ends is reported too, and the security
        // updates still start.
        let gave_up = &body[body
            .find("Err(e) if update_now => return reported(e),")
            .unwrap()..];
        let gave_up = &gave_up[..gave_up.find("\n    };\n").unwrap()];
        assert!(gave_up.contains("security();"));
        let security = &body[body.find("let security = || {").unwrap()..];
        let security = &security[..security.find("\n    };\n").unwrap()];
        assert!(security.contains("if !update_now && crate::system_update::wanted("));
        assert!(security.contains("crate::system_update::Kind::Security,"));
        assert!(gave_up.contains("lock_given_up(e, \"the next update night\")"));
        // The resume runs once the locks are held, and its failure is reported too.
        let resume = &body[body.find("if let Err(e) = resume(").unwrap()..];
        assert!(resume[..resume.find("\n    }\n").unwrap()].ends_with("return reported(e);"));
        assert!(body.contains("backup::execute_with(Some(&data), \"updates\", &cfgpath, || {\n            Err::<backup::Outcome, _>(why)"));
    }
    #[test]
    fn an_update_takes_the_usb_lock_before_the_backups_lock() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("pub fn update_apps(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        assert!(body.contains("both_locks(") && body.contains("backup::hold_usb,"));
        // Never one held while waiting for the other: a stand-in where the backups' lock
        // is busy at first lets the USB lock go before it waits.
        use std::cell::RefCell;
        let events = RefCell::new(vec![]);
        let busy = std::cell::Cell::new(1);
        struct Held<'a>(&'a RefCell<Vec<&'static str>>, &'static str);
        impl Drop for Held<'_> {
            fn drop(&mut self) {
                self.0.borrow_mut().push(self.1);
            }
        }
        let got = both_locks(
            Path::new("/x"),
            || {
                events.borrow_mut().push("usb");
                Ok(Held(&events, "usb released"))
            },
            || {
                if busy.get() > 0 {
                    busy.set(busy.get() - 1);
                    Err(Error::new("busy"))
                } else {
                    events.borrow_mut().push("backups");
                    Ok(Held(&events, "backups released"))
                }
            },
            || {
                events.borrow_mut().push("waited for backups");
                Ok(Held(&events, "backups released"))
            },
        )
        .unwrap();
        drop(got);
        assert_eq!(
            events.borrow()[..5],
            [
                "usb",
                "usb released",
                "waited for backups",
                "backups released",
                "usb"
            ]
        );
        // And the transaction never waits for that lock again (it would wait on itself).
        let run = &source[source.find("fn transaction(").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(run.contains("if audit {\n        common::stage(\"waiting for a weekly USB copy"));
        // The connection check reports its own stage, never the one before it ("checking
        // free space").
        let check = &source[source.find("fn integrations(").unwrap()..];
        assert!(check[..check.find("if cfg[").unwrap()]
            .contains("common::stage(\"checking the connections between the media apps\")"));
        // The weekly copy takes the USB lock first, and the backups' one only later.
        let backup = include_str!("backup.rs");
        let copy = &backup[backup.find("fn usb_copy(").unwrap()..];
        assert!(
            copy.find("Path::new(USB_LOCK)").unwrap() < copy.find("copy_to_usb(&run)").unwrap()
        );
    }
    #[test]
    fn the_daily_check_downloads_only_with_room_and_clears_what_it_no_longer_needs() {
        const GB: u64 = 1 << 30;
        let cfg = json!({"maintenance": {"minimum_free_gb": 20}});
        let images = |_: &[String]| -> Result<u64> { Ok(3 * GB) };
        let data = Path::new("/srv/nekoserver");
        // 500 GB SSD: 20 GB reserve + 3 GB of images.
        assert!(
            no_download_room(&cfg, data, "jellyfin", Ok((24 * GB, 500 * GB)), images).is_none()
        );
        let why =
            no_download_room(&cfg, data, "jellyfin", Ok((22 * GB, 500 * GB)), images).unwrap();
        assert!(why.contains("not downloaded"), "{why}");
        assert!(no_download_room(&cfg, data, "jellyfin", Err(Error::new("x")), images).is_some());
        // The check guards each download, and clears the images left over afterwards.
        let source = include_str!("maintenance.rs");
        let check = &source[source.find("fn look_for_updates(").unwrap()..];
        let check = &check[..check.find("\n}\n").unwrap()];
        assert!(
            check.find("no_download_room(").unwrap() < check.find("download_updates(").unwrap()
        );
        assert!(check.contains("clean_downloads(data, media, &models, &names)"));
        // An image an app's pins name stays, also for an app switched off.
        let root = scratch("pinned-images");
        let pinned = format!("sha256:{}", "a".repeat(64));
        fs::create_dir_all(root.join("compose/radarr")).unwrap();
        fs::create_dir_all(root.join("compose/lidarr")).unwrap();
        let pins = json!({"services": {"lidarr": {"image": pinned}}});
        common::atomic_json(&root.join("compose/lidarr/maintenance-images.json"), &pins).unwrap();
        assert_eq!(pinned_images(&root), [pinned.clone()].into());
        // Both clean-ups, the daily check's and an update's, keep it.
        assert!(still_needed(&root, &root.join("hdd"), "", &[]).contains(&pinned));
        for clean in ["fn clean_downloads(", "fn clean_images("] {
            let clean = &source[source.find(clean).unwrap()..];
            assert!(clean[..clean.find("let own").unwrap()].contains("still_needed(data, media,"));
        }
        let _ = fs::remove_dir_all(root);
        // An update's clean-up keeps noting the images still waiting, for that clean-up.
        let clean = &source[source.find("fn clean_images(").unwrap()..];
        assert!(clean[..clean.find("\n}\n").unwrap()].contains("recorded.extend(waiting);"));
    }
    #[test]
    fn failed_updates_do_not_pile_up_and_a_damaged_snapshot_keeps_the_older_ones() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-update-fails-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let (ssd, media) = (root.join("ssd"), root.join("hdd"));
        let failed = |run: &str| ssd.join(format!("appdata/jellyfin.neko-failed-{run}"));
        update_run(&media, "100-1", "jellyfin", 100.0, true, None);
        // Three weeks of updates that were undone, each leaving its failed app data.
        for run in ["200-1", "300-1", "400-1"] {
            update_run(&media, run, "jellyfin", 200.0, false, None);
            fs::create_dir_all(failed(run).join("db")).unwrap();
        }
        let report = prune_updates(&ssd, &media, "jellyfin", None).unwrap();
        // Only the newest undone one stays (to look into), with its failed app data.
        assert_eq!(update_runs(&media).unwrap(), ["100-1", "400-1"]);
        assert!(!failed("200-1").exists() && !failed("300-1").exists());
        assert!(failed("400-1").exists());
        assert!(report["removed"]
            .to_string()
            .contains("jellyfin.neko-failed-200-1"));
        // An update that does not fit can free that one too (never a complete one).
        let mut retention = json!({"removed": []});
        make_update_room(&ssd, &media, "jellyfin", &mut retention).unwrap();
        assert_eq!(update_runs(&media).unwrap(), ["100-1"]);
        assert!(!failed("400-1").exists());
        make_update_room(&ssd, &media, "jellyfin", &mut retention).unwrap();
        assert_eq!(update_runs(&media).unwrap(), ["100-1"]);
        // Old complete ones go only while the newer ones kept pass their checksum check.
        update_run(&media, "500-1", "jellyfin", 500.0, true, None);
        update_run(&media, "600-1", "jellyfin", 600.0, true, None);
        fs::write(media.join(UPDATE_FOLDER).join("600-1/data.tar"), b"bit rot").unwrap();
        let report = prune_updates(&ssd, &media, "jellyfin", None).unwrap();
        assert_eq!(report["held_back"], json!(["600-1"]));
        assert_eq!(update_runs(&media).unwrap(), ["100-1", "500-1", "600-1"]);
        update_run(&media, "600-1", "jellyfin", 600.0, true, None); // intact again
        prune_updates(&ssd, &media, "jellyfin", None).unwrap();
        assert_eq!(update_runs(&media).unwrap(), ["500-1", "600-1"]);
        // A weekly update does not run the restore test, and its record says so.
        let source = include_str!("maintenance.rs");
        assert!(source.contains(r#""restore_test":if audit {"pass"} else {"not_run"}"#));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn an_update_clears_only_its_own_apps_old_images() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-update-images-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let media = root.join("hdd");
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        // Jellyfin's last update replaced "a"; Immich's replaced "b" (its way back).
        update_run(&media, "100-1", "jellyfin", 100.0, true, Some('a'));
        update_run(&media, "200-1", "immich", 200.0, true, Some('b'));
        let older = previous_images(&media, "300-1", "jellyfin");
        assert_eq!(older, [id('a')].into_iter().collect());
        assert_eq!(
            last_replaced(&media, "300-1", "immich"),
            [id('b')].into_iter().collect()
        );
        // A monthly check updates nothing: it is never "the last update".
        use std::os::unix::fs::DirBuilderExt;
        let audit = media.join(MONTHLY_FOLDER).join("250-1");
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&audit)
            .unwrap();
        fs::write(audit.join("result.json"), b"{}").unwrap();
        fs::write(audit.join("manifest.json"), br#"{"kind":"monthly"}"#).unwrap();
        common::atomic_json(
            &audit.join("sonarr-old.json"),
            &json!({"services":{"sonarr":{"image":id('c')}}}),
        )
        .unwrap();
        assert!(last_replaced(&media, "300-1", "sonarr").is_empty());
        // The update itself keeps every other app's way back and what waits to install.
        let source = include_str!("maintenance.rs");
        let commit = &source[source.find("fn clean_images(").unwrap()..];
        let commit = &commit[..commit.find("let own = ").unwrap()];
        assert!(commit.contains("still_needed(data, media, run, &others)"));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn the_monthly_check_updates_nothing_and_an_update_skips_the_restore_test() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn transaction(").unwrap()..];
        let body = &body[..body.find("\nfn finish(").unwrap()];
        // The monthly check starts the apps again as they were.
        assert!(body.contains("Plan::Audit => (models.clone(), None, None),"));
        // The restore test and the full checksum check are the monthly check's.
        let test = body.find("rehearsal(&snapshot").unwrap();
        assert!(body[..test]
            .trim_end()
            .ends_with("common::stage(\"testing that the snapshot can be restored\");"));
        assert!(body[body
            .find("if audit {\n        common::stage(\"testing")
            .unwrap()..]
            .starts_with("if audit {"));
        assert!(body.contains("checks_first(cfgpath, cfg, audit, data_root)?"));
        assert!(source.contains("    if !audit {\n        return Ok((vec![], false));\n    }"));
        // An update signs in before and after.
        assert!(body.find("signs_in(data, &c.app)").unwrap() < body.find("stop(&rows)").unwrap());
        assert!(body.contains("signed_in_again(data, &names[0])?;"));
        // And is snapshotted on its own, with its own retention, never the monthly one's.
        let room = &source[source.find("fn room(").unwrap()..];
        assert!(room.contains("prune_updates(data, media, &names[0], None)?"));
        assert!(room.contains("&& audit {\n            have = make_room("));
    }
    #[test]
    fn an_app_that_could_not_be_checked_has_not_refused_its_login() {
        // account-setup.py signin's exit codes: a slow or restarting app (4) is asked
        // again, never taken for a refused login, which would undo a good update.
        assert_eq!(signin_answer(0), Signin::Yes);
        assert_eq!(signin_answer(1), Signin::Refused);
        assert_eq!(signin_answer(4), Signin::NotChecked);
        assert_eq!(signin_answer(5), Signin::ServerError);
        assert_eq!(signin_answer(3), Signin::Unknown);
        assert_eq!(signin_answer(-1), Signin::Unknown);
    }
    #[test]
    fn the_next_night_retry_is_kept_across_a_restart() {
        // A timer file of its own, switched on (enabled): a restart before the next night
        // keeps it.
        let units = crate::testkit::temp_dir().join(format!("neko-retry-{}", std::process::id()));
        fs::create_dir_all(&units).unwrap();
        let ran = std::cell::RefCell::new(vec![]);
        let systemctl = |args: &[&str]| {
            ran.borrow_mut().push(args.join(" "));
            true
        };
        assert!(retry_timer(
            &units,
            Some("2026-11-03 02:30:00 Europe/Lisbon"),
            &systemctl
        ));
        let text = fs::read_to_string(units.join(RETRY_NIGHT_TIMER)).unwrap();
        // Its Description is how other releases know the unit as NekoServer's: pinned.
        assert!(text.starts_with(
            "[Unit]\nDescription=NekoServer monthly update, tried again the next night\n[Timer]\n"
        ));
        assert!(
            text.contains("OnCalendar=2026-11-03 02:30:00 Europe/Lisbon\n"),
            "{text}"
        );
        assert!(text.contains("Unit=nekoserver-maintenance.service\n"));
        assert!(text.contains("WantedBy=timers.target\n"));
        // A retry night the server was off for is caught up when it starts again.
        assert!(text.contains("Persistent=true\n"));
        assert_eq!(
            *ran.borrow(),
            [
                "daemon-reload".to_string(),
                format!("enable {RETRY_NIGHT_TIMER}"),
                format!("restart {RETRY_NIGHT_TIMER}")
            ]
        );
        // systemd refusing it is said (the report then promises no retry).
        assert!(!retry_timer(&units, Some("x"), &|_: &[&str]| false));
        // Left to next month, the timer is switched off and removed: it would run again.
        ran.borrow_mut().clear();
        assert!(retry_timer(&units, None, &systemctl));
        assert!(!units.join(RETRY_NIGHT_TIMER).exists());
        assert_eq!(
            *ran.borrow(),
            [
                format!("disable --now {RETRY_NIGHT_TIMER}"),
                "daemon-reload".to_string()
            ]
        );
        // A check that passes before that night switches the timer off; with none
        // there, nothing is done.
        ran.borrow_mut().clear();
        retry_not_needed(&units, &systemctl);
        assert!(ran.borrow().is_empty());
        assert!(retry_timer(&units, Some("2026-11-03 02:30:00"), &systemctl));
        ran.borrow_mut().clear();
        retry_not_needed(&units, &systemctl);
        assert!(!units.join(RETRY_NIGHT_TIMER).exists());
        assert_eq!(
            ran.borrow()[0],
            format!("disable --now {RETRY_NIGHT_TIMER}")
        );
        let source = include_str!("maintenance.rs");
        let run = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert_eq!(run.matches("retry_not_needed(").count(), 2);
        let body = &source[source.find("fn again_next_night(").unwrap()..];
        assert!(!body[..body.find("\n}\n").unwrap()].contains("systemd-run"));
        // The report has the time for programs too.
        assert!(source.contains("note(\"next_attempt\", json!(next))"));
        // A check reopened at the second try keeps what it left out: its journal has it.
        assert!(source.contains("\"candidate\":candidate,\"notes\":notes}"));
        // A monthly check cut off (a power cut, its time limit) gets its next night too.
        let run = &source[source.find("pub fn run(").unwrap()..];
        assert!(run.contains("let notes = &journal[\"notes\"];"));
        let recover = &run[run.find("if recover {\n        let report").unwrap()..];
        assert!(recover[..recover.find("return Ok(());").unwrap()]
            .contains("retry_next_night(&cfg, &cfgpath, &data, tried);"));
        let _ = fs::remove_dir_all(units);
    }
    #[test]
    fn the_monthly_check_covers_the_copies_that_are_set_up() {
        let cfgpath = Path::new("/etc/nekoserver-backups/maintenance.json");
        let both = json!({"data_mount":"/srv/nekoserver","media_mount":"/mnt/m","external_backup_mount":"/mnt/usb",
            "photos":{"deploy_immich":true,"external_backup_uuid":"cccc-3333","external_backup_fstype":"exfat"},
            "nextcloud":{"enabled":true}});
        let (archive, usb) = copies_to_check(&both, cfgpath);
        assert_eq!(archive.as_deref(), Some("photos/archive"));
        let usb = usb.unwrap();
        assert_eq!(usb.get("source").unwrap(), "/mnt/m/photos/archive");
        assert_eq!(usb.get("cloud").unwrap(), "/mnt/m/cloud/files");
        assert_eq!(usb.get("fstype").unwrap(), "exfat");
        assert_eq!(usb.get("config").unwrap(), cfgpath.to_str().unwrap());
        // Nextcloud only: no archive, and the USB copy without photos.
        let cloud = json!({"media_mount":"/mnt/m","photos":{"deploy_immich":false,"external_backup_uuid":"cccc-3333"},
            "nextcloud":{"enabled":true}});
        let (archive, usb) = copies_to_check(&cloud, cfgpath);
        assert!(archive.is_none());
        assert!(!usb.unwrap().flag("source"));
        // No USB drive named.
        let none = json!({"media_mount":"/mnt/m","photos":{"deploy_immich":true}});
        assert!(copies_to_check(&none, cfgpath).1.is_none());
        // Neither photos nor Nextcloud: the password list and the app settings still go.
        let off = json!({"media_mount":"/mnt/m","photos":{"external_backup_uuid":"cccc-3333"}});
        let (archive, usb) = copies_to_check(&off, cfgpath);
        let usb = usb.unwrap();
        assert!(archive.is_none() && !usb.flag("source") && !usb.flag("cloud"));
    }
    #[test]
    fn a_folder_that_cannot_be_measured_is_said_under_checking_free_space() {
        // A failure after the wait (`du` on a missing app folder, say) is never reported
        // as "failed while waiting for a weekly USB copy at work to finish", a step
        // already done.
        let root = scratch("stage");
        let cfg = json!({"data_mount": root.join("ssd"), "media_mount": root.join("hdd"),
            "maintenance": {"keep_snapshots": 3}});
        let paths = (vec!["compose/nextcloud".to_string()], vec![]);
        common::stage("waiting for a weekly USB copy to finish");
        let folder = root.join("hdd/backups/monthly");
        let failed = room(&cfg, &folder, &["nextcloud".to_string()], &paths, true);
        let stage = common::current_stage();
        let _ = fs::remove_dir_all(&root);
        assert!(failed.is_err());
        assert_eq!(stage, "checking free space");
        // Once the wait is over its stage is cleared, in both runs that wait.
        let source = include_str!("maintenance.rs");
        assert!(source.contains("backup::no_weekly_copy()?;\n        // Waited: a later failure is not said to be \"while waiting\" (deep check 314).\n        common::stage(\"\");"));
        assert!(source.contains("|| job_lock(&data),\n    );\n    common::stage(\"\");"));
    }
    use std::os::unix::fs::DirBuilderExt;
    fn scratch(name: &str) -> PathBuf {
        let root =
            crate::testkit::temp_dir().join(format!("neko-prune-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        for drive in ["ssd", "hdd", "usb"] {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(root.join(drive).join("backups/monthly"))
                .unwrap();
        }
        root
    }
    fn snapshot(root: &Path, drive: &str, run: &str, complete: bool) {
        let dir = root.join(drive).join("backups/monthly").join(run);
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        snapshot_archives(&dir, run);
        if complete {
            fs::write(dir.join("restore-tests.json"), b"{}").unwrap();
        }
    }
    /// A real-looking snapshot: archives plus a manifest with their checksums.
    fn snapshot_archives(dir: &Path, run: &str) {
        let mut sums = serde_json::Map::new();
        for key in ["data", "media", "images"] {
            let path = dir.join(format!("{key}.tar"));
            fs::write(&path, format!("{run}-{key}")).unwrap();
            sums.insert(key.into(), json!(common::digest(&path).unwrap()));
        }
        fs::write(
            dir.join("manifest.json"),
            json!({"format":"neko-maintenance-v1","run":run,"sha256":sums}).to_string(),
        )
        .unwrap();
    }
    fn runs(root: &Path, drive: &str) -> Vec<String> {
        monthly_runs(&root.join(drive)).unwrap()
    }
    fn sh(args: &[&str], stdin: Option<&[u8]>) -> Vec<u8> {
        use std::io::Write;
        let mut child = std::process::Command::new(args[0])
            .args(&args[1..])
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(stdin.unwrap_or(b""))
            .unwrap();
        let out = child.wait_with_output().unwrap();
        assert!(out.status.success(), "{args:?}");
        out.stdout
    }
    /// A backup key in `keys`, locked with `password`: the format backup_secrets.py makes
    /// (fewer rounds, so the tests stay quick).
    pub(crate) fn backup_key(keys: &Path, password: &str) {
        let pass = format!("pass:{password}");
        let plain = sh(
            &[
                "openssl",
                "genpkey",
                "-algorithm",
                "RSA",
                "-pkeyopt",
                "rsa_keygen_bits:2048",
            ],
            None,
        );
        let locked = sh(
            &[
                "openssl",
                "pkcs8",
                "-topk8",
                "-v2",
                "aes-256-cbc",
                "-v2prf",
                "hmacWithSHA256",
                "-iter",
                "1000",
                "-passout",
                &pass,
            ],
            Some(&plain),
        );
        let cert = sh(
            &[
                "openssl",
                "req",
                "-new",
                "-x509",
                "-key",
                "/dev/stdin",
                "-passin",
                &pass,
                "-subj",
                "/CN=test",
                "-days",
                "1",
            ],
            Some(&locked),
        );
        for (name, bytes) in [(SECRETS_KEY, &locked), (SECRETS_CERT, &cert)] {
            fs::write(keys.join(name), bytes).unwrap();
            fs::set_permissions(
                keys.join(name),
                <fs::Permissions as std::os::unix::fs::PermissionsExt>::from_mode(0o600),
            )
            .unwrap();
        }
    }
    /// Whether a backup key is there is decided once, when the snapshot begins (it
    /// decides whether data.tar holds the password files), and that decision also sets
    /// the label. Asking again after data.tar is written would, for a key made in between
    /// as the snapshot's own advice says, give "encrypted" for a snapshot whose data.tar
    /// holds every password in plain text; the recovery menu would then say the password
    /// files "are not in it".
    #[test]
    fn password_files_are_kept_as_decided_when_the_snapshot_began() {
        let root = scratch("decided");
        let (data, keys) = (root.join("ssd"), root.join("keys"));
        let snap = root.join("hdd/backups/monthly/700-1");
        for dir in [keys.clone(), snap.clone()] {
            fs::DirBuilder::new().mode(0o700).create(dir).unwrap();
        }
        for (rel, body) in [
            (
                "secrets/accounts/APP-CREDENTIALS.txt",
                "jellyfin: admin / pw\n",
            ),
            ("compose/jellyfin/.env", "TZ=UTC\n"),
            ("appdata/jellyfin/config.xml", "<x/>\n"),
        ] {
            fs::create_dir_all(data.join(rel).parent().unwrap()).unwrap();
            fs::write(data.join(rel), body).unwrap();
        }
        let names = vec!["jellyfin".to_string()];
        let listed = |archive: &Path| {
            String::from_utf8(sh(&["tar", "-t", "-f", &archive.to_string_lossy()], None)).unwrap()
        };
        // Began without a key: data.tar holds the password files...
        let sealing = secrets_key_ready(&keys);
        let (paths, _) = snapshot_paths(&names, &data, sealing);
        tar(&data, &paths, &snap.join("data.tar"), &[]).unwrap();
        assert!(listed(&snap.join("data.tar")).contains("secrets/accounts/APP-CREDENTIALS.txt"));
        // ...and the key is made while it is written. The label still says where they are.
        backup_key(&keys, "made-meanwhile");
        assert_eq!(
            seal_as_decided(&data, &snap, &keys, sealing).unwrap(),
            "unencrypted_in_data_tar"
        );
        assert!(!snap.join(SECRETS_ARCHIVE).exists());
        // Began with a key (data.tar leaves them out), and the key is gone when they are to
        // be sealed: the snapshot stops with the reason, never one without the passwords.
        let snap = root.join("hdd/backups/monthly/800-1");
        fs::DirBuilder::new().mode(0o700).create(&snap).unwrap();
        let sealing = secrets_key_ready(&keys);
        let (paths, _) = snapshot_paths(&names, &data, sealing);
        tar(&data, &paths, &snap.join("data.tar"), &SEALED_EXCLUDES).unwrap();
        assert!(!listed(&snap.join("data.tar")).contains("APP-CREDENTIALS"));
        assert!(!listed(&snap.join("data.tar")).contains(".env"));
        fs::rename(keys.join(SECRETS_KEY), keys.join("moved-aside")).unwrap();
        let said = seal_as_decided(&data, &snap, &keys, sealing)
            .unwrap_err()
            .to_string();
        assert!(said.contains("backup_secrets.py --setup"), "{said}");
        // The usual case: the key there throughout.
        fs::rename(keys.join("moved-aside"), keys.join(SECRETS_KEY)).unwrap();
        assert_eq!(
            seal_as_decided(&data, &snap, &keys, sealing).unwrap(),
            "encrypted"
        );
        fs::remove_dir_all(root).unwrap();
    }
    /// Whether the snapshot's own copy of the backup key, with `password`, opens its list.
    fn opens(snap: &Path, password: &str) -> bool {
        std::process::Command::new("openssl")
            .args(["cms", "-decrypt", "-binary", "-inform", "DER", "-in"])
            .arg(snap.join(SECRETS_ARCHIVE))
            .arg("-inkey")
            .arg(snap.join(SECRETS_KEY))
            .args(["-passin", &format!("pass:{password}"), "-recip"])
            .arg(snap.join(SECRETS_CERT))
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
            .unwrap()
            .success()
    }
    /// A new backup password (backup_secrets.py --new-password) puts a new certificate
    /// and a new key in the key folder, one after the other. A swap while the list is
    /// sealed must never leave a snapshot whose list is sealed for the old certificate
    /// beside the new key, which no password opens. Run for real, with a list large
    /// enough that the swap falls inside its sealing.
    #[test]
    fn a_new_backup_password_while_the_list_is_sealed_leaves_a_list_that_opens() {
        let root = scratch("new-password");
        let (data, keys, newer) = (root.join("ssd"), root.join("keys"), root.join("new-key"));
        let snap = root.join("hdd/backups/monthly/900-1");
        for dir in [
            data.join("secrets/accounts"),
            keys.clone(),
            newer.clone(),
            snap.clone(),
        ] {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(dir)
                .unwrap();
        }
        fs::write(
            data.join("secrets/accounts/APP-CREDENTIALS.txt"),
            b"jellyfin admin pw\n",
        )
        .unwrap();
        // 64 MB of zeros (they take no room on the drive): sealing them takes a moment.
        fs::File::create(data.join("secrets/accounts/large"))
            .unwrap()
            .set_len(64 << 20)
            .unwrap();
        backup_key(&keys, "old-password");
        backup_key(&newer, "new-password");
        // The swap, in backup_secrets.new_password's order, once the sealing is under way:
        // openssl has read the certificate by the time it creates the archive.
        let (archive, from, to) = (snap.join(SECRETS_ARCHIVE), newer.clone(), keys.clone());
        let swap = std::thread::spawn(move || {
            for _ in 0..40_000 {
                if archive.exists() {
                    for name in [SECRETS_CERT, SECRETS_KEY] {
                        fs::rename(from.join(name), to.join(name)).unwrap();
                    }
                    return true;
                }
                std::thread::sleep(std::time::Duration::from_micros(500));
            }
            false
        });
        assert_eq!(
            encrypt_secrets_with(&data, &snap, &keys).unwrap(),
            "encrypted"
        );
        assert!(swap.join().unwrap(), "the key was never swapped");
        // The key that travels with the snapshot opens its list, with that key's password.
        assert!(
            opens(&snap, "old-password") || opens(&snap, "new-password"),
            "the snapshot's key copy does not open its password list"
        );
        // And the folder holds the new pair, whole, for the next snapshot.
        let next = root.join("hdd/backups/monthly/901-1");
        fs::DirBuilder::new().mode(0o700).create(&next).unwrap();
        assert_eq!(
            encrypt_secrets_with(&data, &next, &keys).unwrap(),
            "encrypted"
        );
        assert!(opens(&next, "new-password"));
        fs::remove_dir_all(root).unwrap();
    }
    /// The rollback of an app whose settings are on another drive: its usual
    /// place is a mount and cannot be renamed, and the snapshot's copy is unpacked on the
    /// app drive, which a rename cannot leave. The copy is taken to the app's drive first
    /// and the swap is made there; then the mount is made again. Cut off anywhere, the
    /// same call goes on from where it stopped.
    #[test]
    fn a_rollback_puts_an_app_on_another_drive_back_on_that_drive() {
        let root = scratch("placed-rollback");
        let (data, base) = (root.join("ssd"), root.join("d3/nekoserver"));
        let stage = data.join("backups/rollback-200-1");
        let home = base.join("appdata/jellyfin");
        for (folder, name, body) in [
            (&home, "library.db", "after the failed update"),
            (
                &stage.join("appdata/jellyfin"),
                "library.db",
                "as the snapshot has it",
            ),
            (&data.join("compose/jellyfin"), "compose.yaml", "new"),
            (&stage.join("compose/jellyfin"), "compose.yaml", "old"),
        ] {
            fs::create_dir_all(folder).unwrap();
            fs::write(folder.join(name), body).unwrap();
        }
        let remounted = std::cell::RefCell::new(vec![]);
        let shown = |place: &Path, home: &Path| {
            remounted
                .borrow_mut()
                .push((place.to_path_buf(), home.to_path_buf()));
            Ok(())
        };
        let read = |path: PathBuf| fs::read_to_string(path).unwrap();
        // Cut off once the copy is on the app's drive: nothing is swapped yet.
        stage_on_drive(
            &stage.join("appdata/jellyfin"),
            &base.join("rollback-200-1/appdata/jellyfin"),
        )
        .unwrap();
        assert!(!stage.join("appdata/jellyfin").exists());
        assert_eq!(read(home.join("library.db")), "after the failed update");
        for _ in 0..2 {
            // ... and run again, twice: the second time finds it done and changes nothing.
            put_back(
                &data,
                &stage,
                "appdata/jellyfin",
                "200-1",
                Some(&base),
                &shown,
            )
            .unwrap();
            assert_eq!(read(home.join("library.db")), "as the snapshot has it");
            assert_eq!(
                read(base.join("appdata/jellyfin.neko-failed-200-1/library.db")),
                "after the failed update"
            );
        }
        // The app's usual place is shown the folder put back, both times.
        assert_eq!(
            *remounted.borrow(),
            vec![(data.join("appdata/jellyfin"), home.clone()); 2]
        );
        // Nothing of it was put on the app drive, where the closed folder under the mount is.
        assert!(!data.join("appdata/jellyfin.neko-failed-200-1").exists());
        // Its Compose file stays on the app drive and is put back there as always.
        put_back(&data, &stage, "compose/jellyfin", "200-1", None, &shown).unwrap();
        assert_eq!(read(data.join("compose/jellyfin/compose.yaml")), "old");
        assert_eq!(remounted.borrow().len(), 2);
        // A copy cut off half-way is made again from the start, never used as it is.
        let again = stage.join("appdata/seerr");
        fs::create_dir_all(&again).unwrap();
        fs::write(again.join("settings.json"), "whole").unwrap();
        let on_drive = base.join("rollback-200-1/appdata/seerr");
        fs::create_dir_all(on_drive.with_file_name("seerr.partial")).unwrap();
        fs::write(on_drive.with_file_name("seerr.partial").join("half"), "x").unwrap();
        stage_on_drive(&again, &on_drive).unwrap();
        assert_eq!(read(on_drive.join("settings.json")), "whole");
        assert!(
            !on_drive.join("half").exists() && !on_drive.with_file_name("seerr.partial").exists()
        );
        // Which paths: an app's settings folder only, for an app the settings place elsewhere.
        let cfg = json!({"storage": {"d3": {"uuid": "u"}}, "installed": {"jellyfin": "d3"}});
        assert_eq!(
            placed_base(&cfg, "appdata/jellyfin").unwrap(),
            Some(PathBuf::from("/mnt/nekoserver-drives/d3/nekoserver"))
        );
        for elsewhere in [
            "compose/jellyfin",
            "appdata/seerr",
            "appdata/jellyfin/config",
            "secrets/accounts",
        ] {
            assert_eq!(placed_base(&cfg, elsewhere).unwrap(), None, "{elsewhere}");
        }
        // A server with everything on the app drive (no "installed" in its settings): no
        // path is ever taken to another drive, so the rollback is just the two renames on
        // the app drive.
        for settings in [
            json!({}),
            json!({"storage": {"d3": {"uuid": "u"}}, "locations": {"photos": "d3"}}),
        ] {
            for path in [
                "appdata/jellyfin",
                "appdata/immich",
                "compose/jellyfin",
                "secrets/accounts",
            ] {
                assert_eq!(placed_base(&settings, path).unwrap(), None, "{path}");
            }
        }
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn rollback_with_encryption_restores_the_left_out_config_files() {
        // A failed update with a backup key: data.tar lacks .env and config.php, and the
        // rollback stage must get them back without anyone typing the sudo password.
        let root = scratch("seal-rollback");
        let data = root.join("ssd");
        for (rel, body) in [
            ("compose/nextcloud/.env", "ADMIN_PASSWORD=nc-admin-pw\n"),
            (
                "compose/immich/.env",
                "DB_PASSWORD=im-db-pw\nIMMICH_VERSION=v1.2.3\n",
            ),
            ("compose/immich/compose.yaml", "services: {}\n"),
            (
                "appdata/nextcloud/html/config/config.php",
                "'dbpassword' => 'nc-db-pw'\n",
            ),
            ("appdata/nextcloud/html/index.php", "<?php\n"),
            (
                "secrets/accounts/APP-CREDENTIALS.txt",
                "only in the encrypted archive\n",
            ),
        ] {
            fs::create_dir_all(data.join(rel).parent().unwrap()).unwrap();
            fs::write(data.join(rel), body).unwrap();
        }
        let paths = ["appdata/nextcloud".to_string(), "compose".to_string()];
        let snapshot = root.join("hdd/run");
        fs::create_dir_all(&snapshot).unwrap();
        tar(&data, &paths, &snapshot.join("data.tar"), &SEALED_EXCLUDES).unwrap();
        let work = work_dir(&data, "run-1");
        fs::create_dir_all(&work).unwrap();
        let journal =
            json!({"run": "run-1", "sealed_copy": save_sealed_copy(&data, &work).unwrap()});
        let copy = fs::read(work.join(SEALED_COPY)).unwrap();
        assert!(!copy.windows(13).any(|w| w == b"encrypted arc")); // accounts list stays sealed only
                                                                   // The update fails and changes the live files; rollback stages the snapshot.
        fs::write(
            data.join("compose/immich/.env"),
            "DB_PASSWORD=im-db-pw\nIMMICH_VERSION=v9.9.9\n",
        )
        .unwrap();
        let stage = data.join("backups/rollback-run-1");
        fs::create_dir_all(&stage).unwrap();
        sh(
            &[
                "tar",
                "-x",
                "-f",
                &snapshot.join("data.tar").to_string_lossy(),
                "-C",
                &stage.to_string_lossy(),
            ],
            None,
        );
        assert!(!stage.join("compose/nextcloud/.env").exists());
        restore_sealed_copy(&journal, &data, &stage).unwrap();
        assert_eq!(
            fs::read_to_string(stage.join("compose/immich/.env")).unwrap(),
            "DB_PASSWORD=im-db-pw\nIMMICH_VERSION=v1.2.3\n"
        );
        assert!(
            fs::read_to_string(stage.join("appdata/nextcloud/html/config/config.php"))
                .unwrap()
                .contains("nc-db-pw")
        );
        assert!(stage.join("compose/nextcloud/.env").is_file());
        // A damaged copy stops the rollback with instructions instead of starting broken apps.
        fs::write(work.join(SEALED_COPY), b"damaged").unwrap();
        let error = restore_sealed_copy(&journal, &data, &stage)
            .unwrap_err()
            .to_string();
        assert!(error.contains("monthly-recovery.py --secrets"), "{error}");
        // Nothing left out (no backup key): nothing to restore.
        restore_sealed_copy(&json!({"run": "run-1"}), &data, &stage).unwrap();
        // Finished runs' work folders are removed.
        clear_work(&data);
        assert!(!work.exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn a_run_that_failed_before_its_journal_keeps_no_passwords() {
        // Only meaningful without a live journal on this machine (never in CI).
        if Path::new(*JOURNAL).exists() {
            return;
        }
        let root = scratch("early-failure");
        let run = root.join("hdd/backups/monthly/1700000000000000-42");
        fs::create_dir_all(&run).unwrap();
        let model = json!({"services":{"database":{"environment":{"DB_PASSWORD":"pw"}}}});
        fs::write(run.join("immich-old.json"), model.to_string()).unwrap();
        tidy_after_failure(
            &json!({"media_mount": root.join("hdd"), "data_mount": root.join("ssd")}),
        );
        let saved: Value =
            serde_json::from_slice(&fs::read(run.join("immich-old.json")).unwrap()).unwrap();
        assert_eq!(
            saved["services"]["database"]["environment"]["DB_PASSWORD"],
            REMOVED
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn scrub_blanks_passwords_in_every_saved_model() {
        let root = scratch("scrub-models");
        let model =
            json!({"services":{"database":{"environment":{"POSTGRES_PASSWORD":"pw","TZ":"UTC"}}}});
        for name in [
            "immich-old.json",
            "immich-new.json",
            "immich-quarantine.json",
            "nextcloud-quarantine.json",
        ] {
            fs::write(root.join(name), model.to_string()).unwrap();
        }
        scrub_snapshot(&root).unwrap();
        for name in [
            "immich-old.json",
            "immich-new.json",
            "immich-quarantine.json",
            "nextcloud-quarantine.json",
        ] {
            let saved: Value = serde_json::from_slice(&fs::read(root.join(name)).unwrap()).unwrap();
            let env = &saved["services"]["database"]["environment"];
            assert_eq!(env["POSTGRES_PASSWORD"], REMOVED, "{name}");
            assert_eq!(env["TZ"], "UTC", "{name}");
        }
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn scrub_removes_the_old_immich_candidate_password_file() {
        let root = scratch("scrub-candidate");
        fs::create_dir_all(root.join("immich-candidate")).unwrap();
        fs::write(root.join("immich-candidate/.env"), "DB_PASSWORD=secret\n").unwrap();
        fs::write(root.join("immich-candidate/compose.yaml"), "services: {}\n").unwrap();
        scrub_snapshot(&root).unwrap();
        assert!(!root.join("immich-candidate/.env").exists());
        assert!(root.join("immich-candidate/compose.yaml").exists());
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn plain_data_archive_leaves_out_password_files() {
        let root = scratch("seal-tar");
        let data = root.join("ssd");
        for (rel, body) in [
            ("compose/nextcloud/.env", "ADMIN_PASSWORD=nc-admin-pw\n"),
            ("compose/nextcloud/compose.yaml", "services: {}\n"),
            (
                "appdata/nextcloud/html/config/config.php",
                "'dbpassword' => 'nc-db-pw'\n",
            ),
            ("appdata/nextcloud/html/index.php", "<?php\n"),
        ] {
            fs::create_dir_all(data.join(rel).parent().unwrap()).unwrap();
            fs::write(data.join(rel), body).unwrap();
        }
        let out = root.join("data.tar");
        let paths = [
            "appdata/nextcloud".to_string(),
            "compose/nextcloud".to_string(),
        ];
        tar(&data, &paths, &out, &SEALED_EXCLUDES).unwrap();
        let listing =
            String::from_utf8(sh(&["tar", "-t", "-f", &out.to_string_lossy()], None)).unwrap();
        assert!(listing.contains("compose/nextcloud/compose.yaml"));
        assert!(listing.contains("appdata/nextcloud/html/index.php"));
        assert!(
            !listing.contains(".env") && !listing.contains("config.php"),
            "{listing}"
        );
        assert!(!fs::read(&out)
            .unwrap()
            .windows(9)
            .any(|w| w == b"nc-db-pw'"));
        // Without a backup key nothing is left out, so the snapshot stays restorable.
        tar(&data, &paths, &out, &[]).unwrap();
        let listing =
            String::from_utf8(sh(&["tar", "-t", "-f", &out.to_string_lossy()], None)).unwrap();
        assert!(listing.contains("compose/nextcloud/.env"));
        assert_eq!(
            sealed_members(&data),
            [
                "compose/nextcloud/.env",
                "appdata/nextcloud/html/config/config.php"
            ]
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn saved_app_definitions_lose_their_passwords_once_the_update_is_over() {
        let root = scratch("scrub");
        fs::create_dir_all(&root).unwrap();
        let model = json!({"services":{"nextcloud":{"image":"nextcloud:31-apache","environment":{"POSTGRES_PASSWORD":"pw1","NEXTCLOUD_ADMIN_PASSWORD":"pw2","POSTGRES_HOST":"database"}},"x":{"environment":["DB_PASSWORD=pw3","TZ=UTC"]}}});
        common::atomic_json(&root.join("nextcloud-old.json"), &model).unwrap();
        common::atomic_json(
            &root.join("result.json"),
            &json!({"images":{"nextcloud":model}}),
        )
        .unwrap();
        common::atomic_json(&root.join("manifest.json"), &json!({"keep":"as is"})).unwrap();
        scrub_snapshot(&root).unwrap();
        for name in ["nextcloud-old.json", "result.json"] {
            let text = fs::read_to_string(root.join(name)).unwrap();
            assert!(
                !text.contains("pw1") && !text.contains("pw2") && !text.contains("pw3"),
                "{name}"
            );
            assert!(
                text.contains("database")
                    && text.contains("TZ=UTC")
                    && text.contains("nextcloud:31-apache")
            );
        }
        let kept: Value =
            serde_json::from_str(&fs::read_to_string(root.join("manifest.json")).unwrap()).unwrap();
        assert_eq!(kept, json!({"keep":"as is"}));
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn password_files_are_encrypted_and_open_only_with_the_password() {
        let root = scratch("secrets");
        let data = root.join("ssd");
        let keys = root.join("keys");
        let snap = root.join("hdd/backups/monthly/500-1");
        for dir in [data.join("secrets/accounts"), keys.clone(), snap.clone()] {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(dir)
                .unwrap();
        }
        fs::write(
            data.join("secrets/accounts/APP-CREDENTIALS.txt"),
            b"jellyfin admin hunter2-topsecret\n",
        )
        .unwrap();
        // No key yet: no encrypted archive, and the manifest says the files stay in
        // data.tar unencrypted (the snapshot still restores; the label says how).
        assert_eq!(
            encrypt_secrets_with(&data, &snap, &keys).unwrap(),
            "unencrypted_in_data_tar"
        );
        assert!(fs::read_dir(&snap).unwrap().next().is_none());
        backup_key(&keys, "sudo-pw");
        assert_eq!(
            encrypt_secrets_with(&data, &snap, &keys).unwrap(),
            "encrypted"
        );
        let sealed = fs::read(snap.join(SECRETS_ARCHIVE)).unwrap();
        assert!(!sealed.windows(9).any(|w| w == b"topsecret"));
        for name in [SECRETS_ARCHIVE, SECRETS_KEY, SECRETS_CERT] {
            assert_eq!(
                fs::metadata(snap.join(name)).unwrap().mode() & 0o777,
                0o600,
                "{name}"
            );
        }
        let archive = snap.join(SECRETS_ARCHIVE).to_string_lossy().to_string();
        let key = snap.join(SECRETS_KEY).to_string_lossy().to_string();
        let recip = snap.join(SECRETS_CERT).to_string_lossy().to_string();
        let opened = sh(
            &[
                "openssl",
                "cms",
                "-decrypt",
                "-binary",
                "-inform",
                "DER",
                "-in",
                &archive,
                "-inkey",
                &key,
                "-passin",
                "pass:sudo-pw",
                "-recip",
                &recip,
            ],
            None,
        );
        let text = sh(&["tar", "-xO", "-f", "-"], Some(&opened));
        assert_eq!(text, b"jellyfin admin hunter2-topsecret\n");
        // App .env files and Nextcloud's config.php are sealed too, never in plain text.
        for (rel, body) in [
            ("compose/immich/.env", "DB_PASSWORD=immich-db-pw\n"),
            ("compose/nextcloud/.env", "ADMIN_PASSWORD=nc-admin-pw\n"),
            (
                "appdata/nextcloud/html/config/config.php",
                "<?php $CONFIG = ['dbpassword' => 'nc-db-pw'];\n",
            ),
        ] {
            fs::create_dir_all(data.join(rel).parent().unwrap()).unwrap();
            fs::write(data.join(rel), body).unwrap();
        }
        let snap2 = root.join("hdd/backups/monthly/600-1");
        fs::DirBuilder::new().mode(0o700).create(&snap2).unwrap();
        assert_eq!(
            encrypt_secrets_with(&data, &snap2, &keys).unwrap(),
            "encrypted"
        );
        let sealed = fs::read(snap2.join(SECRETS_ARCHIVE)).unwrap();
        for secret in [&b"immich-db-pw"[..], b"nc-admin-pw", b"nc-db-pw"] {
            assert!(!sealed.windows(secret.len()).any(|w| w == secret));
        }
        let archive2 = snap2.join(SECRETS_ARCHIVE).to_string_lossy().to_string();
        let opened2 = sh(
            &[
                "openssl",
                "cms",
                "-decrypt",
                "-binary",
                "-inform",
                "DER",
                "-in",
                &archive2,
                "-inkey",
                &key,
                "-passin",
                "pass:sudo-pw",
                "-recip",
                &recip,
            ],
            None,
        );
        let listing = String::from_utf8(sh(&["tar", "-t", "-f", "-"], Some(&opened2))).unwrap();
        for member in [
            "secrets/accounts/APP-CREDENTIALS.txt",
            "compose/immich/.env",
            "compose/nextcloud/.env",
            "appdata/nextcloud/html/config/config.php",
        ] {
            assert!(
                listing.lines().any(|l| l == member),
                "{member} in {listing}"
            );
        }
        let wrong = std::process::Command::new("openssl")
            .args([
                "cms",
                "-decrypt",
                "-binary",
                "-inform",
                "DER",
                "-in",
                &archive,
                "-inkey",
                &key,
                "-passin",
                "pass:wrong",
                "-recip",
                &recip,
            ])
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
            .unwrap();
        assert!(!wrong.success());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn only_the_configured_qbittorrent_peer_port_may_be_public() {
        let qbit = json!({"environment":{"TORRENTING_PORT":"51413"}});
        let peer = peer_port("qbittorrent", &qbit);
        assert_eq!(peer, Some(51413));
        let tcp = json!({"target":51413,"published":"51413","protocol":"tcp"});
        let udp = json!({"host_ip":"0.0.0.0","target":51413,"published":"51413","protocol":"udp"});
        assert!(is_peer_binding(&tcp, peer) && is_peer_binding(&udp, peer));
        // Web UI, a different port, or a remapped port stays forbidden.
        for p in [
            json!({"target":8080,"published":"8080","protocol":"tcp"}),
            json!({"target":51414,"published":"51414","protocol":"tcp"}),
            json!({"target":51413,"published":"6881","protocol":"tcp"}),
        ] {
            assert!(!is_peer_binding(&p, peer), "{p}");
        }
        assert_eq!(peer_port("jellyfin", &qbit), None);
        assert_eq!(peer_port("qbittorrent", &json!({"environment":{}})), None);
        assert_eq!(
            peer_port(
                "qbittorrent",
                &json!({"environment":["TORRENTING_PORT=51413"]})
            ),
            Some(51413)
        );
    }
    #[test]
    fn monthly_snapshot_holds_app_state_not_photos_or_cloud_files() {
        let (data, media) = roots(&["immich".into(), "nextcloud".into(), "sonarr".into()]);
        assert!(data.contains(&"appdata/immich".into()));
        assert!(data.contains(&"appdata/nextcloud".into()));
        assert!(!data.iter().any(|p| p.starts_with("photos")));
        assert!(media.is_empty());
        assert_eq!(database_only_table("immich"), Some("asset"));
        assert_eq!(database_only_table("nextcloud"), Some("oc_filecache"));
        assert_eq!(database_only_table("jellyfin"), None);
    }
    #[test]
    fn nextcloud_test_files_are_cleaned_up_by_exact_name_only() {
        let root = scratch("probes");
        let first = probe_names(&root, "neko-maintenance-1-100").unwrap();
        assert!(first.is_empty());
        let second = probe_names(&root, "neko-maintenance-1-200").unwrap();
        assert_eq!(second, ["neko-maintenance-1-100"]);
        let php = probe_script(&second, "neko-maintenance-1-200");
        // Only the recorded name, and only while it holds its own name.
        assert!(php.contains("foreach(['neko-maintenance-1-100'] as $old)"));
        assert!(php.contains("$o->getContent()===$old"));
        assert!(!php.contains("strncmp"));
        assert!(!php.contains("getDirectoryListing"));
        // The saved administrator's name replaces this (see health).
        assert!(php.contains("IUserManager::class)->get(\"admin\")"));
        assert!(php.starts_with("require '/var/www/html/lib/base.php'; $u="));
        // A user's file that merely starts the same way can never be on the list.
        assert!(!probe_name("neko-maintenance-notes.txt"));
        assert!(!probe_name("neko-maintenance-1'); evil"));
        fs::remove_dir_all(root).unwrap();
    }
    /// Nextcloud 35 has no `\OC::$server->getUserManager()`: a write test using it dies
    /// with "Call to undefined method" (docker exec exit 255) and fails every monthly run.
    /// The test uses the public `\OCP\Server::get()` way, which Nextcloud has had since 25.
    #[test]
    fn nextcloud_test_file_uses_the_public_server_api() {
        let php = probe_script(&[], "neko-maintenance-1-300");
        assert!(!php.contains("OC::$server"), "{php}");
        assert!(php.contains(r#"\OCP\Server::get(\OCP\IUserManager::class)->get("admin")"#));
        assert!(php.contains(
            r#"\OCP\Server::get(\OCP\Files\IRootFolder::class)->getUserFolder($u->getUID())"#
        ));
        assert!(php.contains(r#"\OCP\Server::get(\OCA\Files_Trashbin\Trash\ITrashManager::class)"#));
    }
    #[test]
    fn space_is_counted_per_drive_and_each_image_once() {
        let gib = 1u64 << 30;
        // 10 GiB of app data, no media paths, 1 GiB of images (shared by 20 containers:
        // image_bytes counts it once).
        let (ssd, hdd) = space_needed(10 * gib, gib, gib, false);
        assert_eq!(ssd, 11 * gib); // rollback copy + spare (the new images are here already)
        assert_eq!(hdd, 14 * gib); // snapshot (12) + media copy + spare, no restore test
        assert_eq!(space_needed(u64::MAX, 1, 1, false).0, u64::MAX);
        // The monthly check downloads nothing and rolls nothing back.
        assert_eq!(space_needed(10 * gib, gib, gib, true), (gib, 24 * gib));
    }
    #[test]
    fn the_reserve_is_at_most_a_fifth_of_the_drive() {
        let gib = 1u64 << 30;
        // A 24 GB SSD (setup's minimum, about): the 20 GB default would stop every run.
        assert_eq!(reserve_for(20 * gib, 24 * gib), 24 * gib / 5);
        // A big drive keeps the whole setting.
        assert_eq!(reserve_for(20 * gib, 500 * gib), 20 * gib);
        assert_eq!(reserve_for(2 * gib, 0), 0);
    }
    #[test]
    #[ignore = "needs root and a loop drive: run cardset-loop-tests.sh (NEKO_LOOP_HDD, NEKO_LOOP_IMAGE)"]
    fn loop_a_snapshot_the_drive_does_not_hold_fails_its_check() {
        // The check after a snapshot must read its archives from the drive, not Linux's
        // page cache, or an archive the HDD did not keep would pass it. The archive's
        // bytes are changed under the mounted ext4 here: the check must fail.
        let root = std::path::PathBuf::from(std::env::var("NEKO_LOOP_HDD").unwrap());
        let image = std::env::var("NEKO_LOOP_IMAGE").unwrap();
        fs::create_dir_all(root.join("hdd/backups/monthly")).unwrap();
        snapshot(&root, "hdd", "100-1", true);
        let dir = root.join("hdd/backups/monthly/100-1");
        let archive = dir.join("data.tar");
        fs::File::open(&archive).unwrap().sync_all().unwrap();
        assert!(verify(&dir).is_ok(), "the snapshot as made");
        crate::lying_drive::change_on_disk(&image, &archive);
        let e = verify(&dir)
            .expect_err("an archive the drive does not hold passed")
            .to_string();
        assert!(e.contains("checksum mismatch"), "{e}");
    }
    #[test]
    fn a_damaged_backup_key_copy_fails_the_snapshot_check() {
        let root = scratch("key");
        let dir = root.join("hdd/backups/monthly/100-1");
        snapshot(&root, "hdd", "100-1", true);
        for (name, body) in [
            (SECRETS_ARCHIVE, "sealed"),
            (SECRETS_KEY, "key"),
            (SECRETS_CERT, "cert"),
        ] {
            fs::write(dir.join(name), body).unwrap();
        }
        let mut manifest = load(&dir.join("manifest.json")).unwrap();
        for (key, name) in [
            ("secrets", SECRETS_ARCHIVE),
            ("secrets_key", SECRETS_KEY),
            ("secrets_cert", SECRETS_CERT),
        ] {
            manifest["sha256"][key] = json!(common::digest(&dir.join(name)).unwrap());
        }
        common::atomic_json(&dir.join("manifest.json"), &manifest).unwrap();
        assert!(verify(&dir).is_ok());
        fs::write(dir.join(SECRETS_KEY), "kez").unwrap();
        let e = verify(&dir).unwrap_err().to_string();
        assert!(e.contains(SECRETS_KEY), "{e}");
        fs::write(dir.join(SECRETS_KEY), "key").unwrap();
        fs::write(dir.join(SECRETS_CERT), "cerz").unwrap();
        assert!(verify(&dir).unwrap_err().to_string().contains(SECRETS_CERT));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn runs_are_ordered_by_number_not_by_text() {
        let root = scratch("order");
        for run in ["200-1", "1000-1", "300-1"] {
            snapshot(&root, "hdd", run, true);
        }
        assert_eq!(runs(&root, "hdd"), ["200-1", "300-1", "1000-1"]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn snapshots_kept_are_of_different_months() {
        // Three complete runs in one week of December (a monthly check run again on the
        // next nights) and one each in October and November: keeping only the newest
        // three would keep December's three and lose October's and November's.
        let root = scratch("months");
        let day = |d: i64| format!("{}-1", (1_764_547_200 + d * 86_400) * 1_000_000); // 1 Dec 2025
        let october = day(-50);
        let november = day(-20);
        let december = [day(1), day(2), day(3)];
        for run in [
            &october,
            &november,
            &december[0],
            &december[1],
            &december[2],
        ] {
            snapshot(&root, "hdd", run, true);
        }
        let report = prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &[]).unwrap();
        assert_eq!(runs(&root, "hdd"), [october, november, december[2].clone()]);
        let same_month = report["removed"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|r| r["same_month"] == true)
            .count();
        assert_eq!(same_month, 2);
        fs::remove_dir_all(root).unwrap();
    }
    /// After a new apps drive, the new server's monthly snapshots (of fresh, empty apps)
    /// never push out those made on the old drive: not one of the same month, not by
    /// their number. They are reported for the dashboard, and once the owner says they
    /// may go, the usual retention takes them.
    #[test]
    fn monthly_snapshots_from_before_a_new_drive_are_kept() {
        let root = scratch("held-months");
        let (ssd, hdd) = (root.join("ssd"), root.join("hdd"));
        let day = |d: i64| format!("{}-1", (1_764_547_200 + d * 86_400) * 1_000_000); // 1 Dec 2025
        let stamp = |run: &str, origin: Value| {
            let path = hdd.join("backups/monthly").join(run).join("manifest.json");
            let mut manifest = common::json(&path, 2_000_000);
            manifest["origin"] = origin;
            common::atomic_json(&path, &manifest).unwrap();
        };
        // The old drive's: two of rc.12 (no origin), one of rc.13.
        let old = [day(-61), day(-30), day(0)];
        for run in &old {
            snapshot(&root, "hdd", run, true);
        }
        stamp(&old[2], json!("a".repeat(32)));
        // The new drive came into being on 10 December; its first check that month.
        fs::create_dir_all(ssd.join("installer")).unwrap();
        let record = json!({"format": "neko-origin-v1", "id": "b".repeat(32),
            "since": 1_764_547_200 + 9 * 86_400});
        common::atomic_json(&ssd.join(crate::origin::APPS_RECORD), &record).unwrap();
        let new = [day(19), day(40), day(71), day(99), day(130)];
        for run in &new {
            snapshot(&root, "hdd", run, true);
            stamp(run, json!("b".repeat(32)));
            prune_monthly(&ssd, &hdd, 3, None, &[]).unwrap();
        }
        let mut kept = old.to_vec();
        kept.extend(new[2..].iter().cloned());
        assert_eq!(runs(&root, "hdd"), kept);
        let said = crate::origin::taken().unwrap();
        let row = &said["monthly"][hdd.join("backups/monthly").to_string_lossy().as_ref()];
        assert_eq!(row["count"], 3, "{said}");
        assert_eq!(
            row["origins"],
            json!(["a".repeat(32), crate::origin::EARLIER])
        );
        // Let go: the usual retention, the newest three.
        let origins = ["a".repeat(32), crate::origin::EARLIER.to_string()];
        crate::origin::release(&ssd, "monthly", &origins).unwrap();
        prune_monthly(&ssd, &hdd, 3, None, &[]).unwrap();
        assert_eq!(runs(&root, "hdd"), new[2..]);
        let _ = crate::origin::taken();
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn an_older_run_of_the_month_stays_while_the_newer_one_left_an_app_out() {
        let root = scratch("partial-month");
        let day = |d: i64| format!("{}-1", (1_764_547_200 + d * 86_400) * 1_000_000);
        for (d, apps) in [(1, json!(["immich", "jellyfin"])), (2, json!(["jellyfin"]))] {
            snapshot(&root, "hdd", &day(d), true);
            let path = root
                .join("hdd/backups/monthly")
                .join(day(d))
                .join("manifest.json");
            let mut manifest = common::json(&path, 2_000_000);
            manifest["apps"] = apps;
            common::atomic_json(&path, &manifest).unwrap();
        }
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &[]).unwrap();
        assert_eq!(runs(&root, "hdd"), [day(1), day(2)]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn an_older_run_of_the_month_stays_while_the_newer_one_is_damaged() {
        let root = scratch("damaged-month");
        let day = |d: i64| format!("{}-1", (1_764_547_200 + d * 86_400) * 1_000_000);
        snapshot(&root, "hdd", &day(1), true);
        snapshot(&root, "hdd", &day(2), true);
        fs::write(
            root.join("hdd/backups/monthly")
                .join(day(2))
                .join("data.tar"),
            b"bit rot",
        )
        .unwrap();
        let report = prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &[]).unwrap();
        assert_eq!(runs(&root, "hdd"), [day(1), day(2)]);
        assert!(report["removed"].as_array().unwrap().is_empty());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn monthly_retention_keeps_newest_complete_runs_on_the_hdd() {
        let root = scratch("keep");
        for run in [
            "1500864000000000-1",
            "1531104000000000-1",
            "1561344000000000-1",
            "1591584000000000-1",
            "1773024000000000-1",
        ] {
            snapshot(&root, "hdd", run, true);
        }
        snapshot(&root, "usb", "1500864000000000-1", false);
        let report = prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &[]).unwrap();
        // Runs a month or more apart: the newest three stay.
        assert_eq!(
            runs(&root, "hdd"),
            [
                "1561344000000000-1",
                "1591584000000000-1",
                "1773024000000000-1"
            ]
        );
        assert_eq!(report["removed"].as_array().unwrap().len(), 2);
        // Monthly maintenance never touches the USB drive.
        assert_eq!(runs(&root, "usb"), ["1500864000000000-1"]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn the_last_monthly_snapshot_of_an_app_left_out_since_is_kept() {
        let root = scratch("last-of-app");
        let all = [
            "1500864000000000-1",
            "1531104000000000-1",
            "1561344000000000-1",
            "1591584000000000-1",
            "1773024000000000-1",
        ];
        for (i, run) in all.iter().enumerate() {
            snapshot(&root, "hdd", run, true);
            let dir = root.join("hdd/backups/monthly").join(run);
            fs::write(dir.join("jellyfin-old.json"), b"{}").unwrap();
            // Immich was down on the last three monthly nights.
            if i < 2 {
                fs::write(dir.join("immich-old.json"), b"{}").unwrap();
            }
        }
        let apps = ["jellyfin".to_string(), "immich".to_string()];
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &apps).unwrap();
        assert_eq!(runs(&root, "hdd"), all[1..]);
        // An app no longer set up keeps nothing beyond the newest three.
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &apps[..1]).unwrap();
        assert_eq!(runs(&root, "hdd"), all[2..]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_retired_run_takes_the_failed_update_data_it_set_aside_with_it() {
        let root = scratch("failed");
        let ssd = root.join("ssd");
        for run in ["1500864000000000-1", "1531104000000000-1"] {
            snapshot(&root, "hdd", run, true);
            for folder in ["appdata/jellyfin", "compose/jellyfin"] {
                fs::create_dir_all(ssd.join(format!("{folder}.neko-failed-{run}/x"))).unwrap();
            }
        }
        fs::create_dir_all(ssd.join("appdata/jellyfin")).unwrap();
        fs::create_dir_all(ssd.join("appdata/notes.neko-failed-1500864000000000-1-keep")).unwrap();
        prune_monthly(&ssd, &root.join("hdd"), 1, None, &[]).unwrap();
        assert!(!ssd
            .join("appdata/jellyfin.neko-failed-1500864000000000-1")
            .exists());
        assert!(!ssd
            .join("compose/jellyfin.neko-failed-1500864000000000-1")
            .exists());
        // The kept run's copy, the live app and anything merely similar stay.
        assert!(ssd
            .join("appdata/jellyfin.neko-failed-1531104000000000-1/x")
            .exists());
        assert!(ssd.join("appdata/jellyfin").exists());
        assert!(ssd
            .join("appdata/notes.neko-failed-1500864000000000-1-keep")
            .exists());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn monthly_retention_removes_unfinished_runs_like_complete_ones_of_their_age() {
        let root = scratch("safe");
        snapshot(&root, "hdd", "1500864000000000-1", true);
        snapshot(&root, "hdd", "1515984000000000-1", false); // cut off, older than the kept run: goes
        snapshot(&root, "hdd", "1531104000000000-1", true);
        snapshot(&root, "hdd", "1561344000000000-1", true);
        snapshot(&root, "hdd", "1576464000000000-1", false); // newer than every kept run: stays
        let report = prune_monthly(
            &root.join("ssd"),
            &root.join("hdd"),
            1,
            Some("1531104000000000-1"),
            &[],
        )
        .unwrap();
        assert_eq!(
            runs(&root, "hdd"),
            [
                "1531104000000000-1",
                "1561344000000000-1",
                "1576464000000000-1"
            ]
        );
        assert_eq!(
            report["incomplete_not_removed"],
            json!(["1576464000000000-1"])
        );
        assert!(report["removed"]
            .as_array()
            .unwrap()
            .contains(&json!({"run":"1515984000000000-1","drive":"hdd","unfinished":true})));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn unfinished_runs_stay_while_fewer_complete_runs_than_kept_or_when_not_ours() {
        let root = scratch("unfinished");
        snapshot(&root, "hdd", "1515984000000000-1", false);
        snapshot(&root, "hdd", "1531104000000000-1", true);
        snapshot(&root, "hdd", "1561344000000000-1", true);
        // Only two complete runs of the three kept: the unfinished one may still matter.
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &[]).unwrap();
        assert_eq!(
            runs(&root, "hdd"),
            [
                "1515984000000000-1",
                "1531104000000000-1",
                "1561344000000000-1"
            ]
        );
        // The current run, and a folder that is not the worker's own, are never removed.
        prune_monthly(
            &root.join("ssd"),
            &root.join("hdd"),
            1,
            Some("1515984000000000-1"),
            &[],
        )
        .unwrap();
        assert_eq!(
            runs(&root, "hdd"),
            ["1515984000000000-1", "1561344000000000-1"]
        );
        let foreign = root.join("hdd/backups/monthly/1515984000000000-1");
        fs::set_permissions(
            &foreign,
            <fs::Permissions as std::os::unix::fs::PermissionsExt>::from_mode(0o755),
        )
        .unwrap();
        let report = prune_monthly(&root.join("ssd"), &root.join("hdd"), 1, None, &[]).unwrap();
        assert_eq!(
            runs(&root, "hdd"),
            ["1515984000000000-1", "1561344000000000-1"]
        );
        assert_eq!(
            report["incomplete_not_removed"],
            json!(["1515984000000000-1"])
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_monthly_run_dated_ahead_counts_as_the_oldest() {
        let root = scratch("ahead");
        for run in [
            "1500864000000000-1",
            "99999999999999999-1",
            "1531104000000000-1",
        ] {
            snapshot(&root, "hdd", run, true);
        }
        assert_eq!(
            runs(&root, "hdd"),
            [
                "99999999999999999-1",
                "1500864000000000-1",
                "1531104000000000-1"
            ]
        );
        // Keep 2: the run made while the clock was far ahead goes first.
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 2, None, &[]).unwrap();
        assert_eq!(
            runs(&root, "hdd"),
            ["1500864000000000-1", "1531104000000000-1"]
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_full_hdd_names_the_unfinished_snapshots_kept_there() {
        let folder = Path::new("/mnt/media/backups/monthly");
        assert_eq!(unfinished_note(folder, &[], 0), "");
        let note = unfinished_note(
            folder,
            &["150-1".to_string(), "250-1".to_string()],
            9_300_000_000,
        );
        assert!(note.contains("about 10 GB"), "{note}");
        assert!(
            note.contains("150-1 and 250-1 in /mnt/media/backups/monthly"),
            "{note}"
        );
        assert!(note.contains("delete the ones you don't need"), "{note}");
    }
    #[test]
    fn unfinished_runs_make_room_on_a_full_hdd_but_complete_ones_stay() {
        let root = scratch("room");
        snapshot(&root, "hdd", "150-1", false);
        snapshot(&root, "hdd", "200-1", true);
        snapshot(&root, "hdd", "250-1", false);
        let mut retention =
            prune_monthly(&root.join("ssd"), &root.join("hdd"), 3, None, &[]).unwrap();
        assert_eq!(
            retention["incomplete_not_removed"],
            json!(["150-1", "250-1"])
        );
        // Room enough: nothing goes.
        make_room(&root.join("hdd"), &mut retention, 0).unwrap();
        assert_eq!(runs(&root, "hdd"), ["150-1", "200-1", "250-1"]);
        // Never room enough: every unfinished run goes, the complete one stays.
        make_room(&root.join("hdd"), &mut retention, u64::MAX).unwrap();
        assert_eq!(runs(&root, "hdd"), ["200-1"]);
        assert_eq!(retention["incomplete_not_removed"], json!([]));
        let removed = retention["removed"].as_array().unwrap();
        assert_eq!(removed.len(), 2);
        assert_eq!(removed[0]["for_room"], json!(true));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn monthly_retention_zero_keeps_everything_and_reclaims_old_ssd_copies() {
        let root = scratch("ssd");
        for run in ["1500864000000000-1", "1531104000000000-1"] {
            snapshot(&root, "hdd", run, true);
            snapshot(&root, "ssd", run, false);
        }
        snapshot(&root, "ssd", "1561344000000000-1", false); // only on the SSD: the only copy, keep it
        fs::write(
            root.join("ssd/backups/monthly/1531104000000000-1/manifest.json"),
            b"different",
        )
        .unwrap();
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 0, None, &[]).unwrap();
        assert_eq!(
            runs(&root, "hdd"),
            ["1500864000000000-1", "1531104000000000-1"]
        );
        // 1531104000000000-1 on the SSD differs from the HDD copy, so it is not ours to delete.
        assert_eq!(
            runs(&root, "ssd"),
            ["1531104000000000-1", "1561344000000000-1"]
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn old_snapshots_stay_while_a_newer_kept_one_is_damaged() {
        let root = scratch("hold");
        for run in ["100-1", "200-1", "300-1"] {
            snapshot(&root, "hdd", run, true);
        }
        fs::write(root.join("hdd/backups/monthly/300-1/data.tar"), b"bit rot").unwrap();
        let report = prune_monthly(&root.join("ssd"), &root.join("hdd"), 1, None, &[]).unwrap();
        assert_eq!(runs(&root, "hdd"), ["100-1", "200-1", "300-1"]);
        assert!(report["held_back"].as_str().unwrap().contains("300-1"));
        // Once the newest is intact again, retention removes the older ones as usual.
        snapshot_archives(&root.join("hdd/backups/monthly/300-1"), "300-1");
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 1, None, &[]).unwrap();
        assert_eq!(runs(&root, "hdd"), ["300-1"]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn ssd_copy_is_kept_when_the_hdd_archives_are_missing_or_damaged() {
        let root = scratch("ssd-verify");
        for run in ["100-1", "200-1", "300-1"] {
            snapshot(&root, "hdd", run, true);
            snapshot(&root, "ssd", run, false);
        }
        // Same manifest on both drives, but the HDD archive is gone or altered.
        fs::remove_file(root.join("hdd/backups/monthly/200-1/data.tar")).unwrap();
        fs::write(
            root.join("hdd/backups/monthly/300-1/images.tar"),
            b"bit rot",
        )
        .unwrap();
        prune_monthly(&root.join("ssd"), &root.join("hdd"), 0, None, &[]).unwrap();
        // Only 100-1 has a verified HDD copy, so only its SSD copy is reclaimed.
        assert_eq!(runs(&root, "ssd"), ["200-1", "300-1"]);
        assert_eq!(runs(&root, "hdd"), ["100-1", "200-1", "300-1"]);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn monthly_manual_playback_does_not_block_healthy_automation() {
        let report = json!({"services":{"navidrome":{"result":"pass"}},"integrations":{},"readiness":{"navidrome:catalogue":{"result":"pass"},"end_to_end_media":{"result":"needs_setup"},"navidrome:authenticated_playback_or_transfer":{"result":"needs_setup"}}});
        assert!(media_ready(&report, None, None).unwrap().is_empty());
    }
    #[test]
    fn a_step_only_a_person_can_finish_never_holds_the_runs_up() {
        let row = |state: &str| json!({"services":{"seerr":{"result":"pass"}},"integrations":{},"readiness":{"seerr:current_libraries":{"result":state}}});
        // Before the snapshot it waits for a person, and is named.
        let waiting = media_ready(&row("needs_setup"), None, None).unwrap();
        assert_eq!(waiting, ["seerr:current_libraries: needs_setup"]);
        // After the update the same row may still wait; one that passed before may not.
        assert!(media_ready(&row("needs_setup"), Some(&waiting), None).is_ok());
        let said = media_ready(&row("needs_setup"), Some(&[]), None)
            .unwrap_err()
            .to_string();
        assert!(
            said.contains("seerr:current_libraries: needs_setup"),
            "{said}"
        );
        // A failure blocks, and is named.
        for state in ["fail", "warning"] {
            let said = media_ready(&row(state), None, None)
                .unwrap_err()
                .to_string();
            assert!(
                said.contains(&format!("seerr:current_libraries: {state}")),
                "{said}"
            );
        }
        // An app's own service is never only waiting for a person.
        let service =
            json!({"services":{"seerr":{"result":"needs_setup"}},"integrations":{},"readiness":{}});
        assert!(media_ready(&service, None, None).is_err());
        // An app's service row and readiness row share its name: it is said once.
        let both = json!({"services":{"lidarr":{"result":"fail"}},"integrations":{},"readiness":{"lidarr":{"result":"fail"}}});
        let said = media_ready(&both, None, None).unwrap_err().to_string();
        assert_eq!(said.matches("lidarr: fail").count(), 1, "{said}");
        assert!(media_ready(
            &json!({"services":{},"integrations":{},"readiness":{}}),
            None,
            None
        )
        .is_err());
    }
    #[test]
    fn every_maintenance_media_check_waits_for_the_hourly_one() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn integrations(").unwrap()..];
        let body = &body[..body.find("\n}\n").unwrap()];
        assert!(body.contains("\"--checking\",\n    ];"));
        assert!(!body.contains("if waiting"));
    }
    #[test]
    fn a_media_apps_update_is_held_only_to_its_own_rows() {
        let full = |seerr: &str, libraries: &str, navidrome: &str| {
            json!({"services":{"jellyfin":{"result":"pass"},"seerr":{"result":seerr},"navidrome":{"result":navidrome}},
                "integrations":{},"readiness":{"seerr:current_libraries":{"result":libraries},"seerr:provider:sonarr":{"result":libraries},"jellyfin:current_libraries":{"result":"pass"}}})
        };
        let report = |seerr: &str, navidrome: &str| full(seerr, seerr, navidrome);
        // Navidrome failing does not undo a good Jellyfin update...
        assert!(media_ready(&report("pass", "fail"), Some(&[]), Some("jellyfin")).is_ok());
        // ...but Seerr's libraries, which come from Jellyfin, do while Seerr is up.
        let said = media_ready(&full("pass", "fail", "pass"), Some(&[]), Some("jellyfin"))
            .unwrap_err()
            .to_string();
        assert!(said.contains("seerr:current_libraries: fail"), "{said}");
        assert!(!said.contains("seerr: "), "{said}");
        // A Seerr that is down holds back neither Jellyfin nor Sonarr.
        for app in ["jellyfin", "sonarr"] {
            assert!(media_ready(&report("fail", "pass"), None, Some(app)).is_ok());
        }
        assert!(media_ready(&full("pass", "fail", "pass"), None, Some("sonarr")).is_err());
        // A link Seerr's restart hid before the update may still wait for a person after
        // it, but may not fail.
        let waiting = media_ready(&report("fail", "pass"), None, Some("sonarr")).unwrap();
        let unfinished = full("pass", "needs_setup", "pass");
        assert!(media_ready(&unfinished, Some(&waiting), Some("sonarr")).is_ok());
        assert!(media_ready(&report("pass", "pass"), Some(&waiting), Some("sonarr")).is_ok());
        assert!(media_ready(
            &full("pass", "fail", "pass"),
            Some(&waiting),
            Some("sonarr")
        )
        .is_err());
        // Navidrome's own update is held to its own row.
        assert!(media_ready(&report("fail", "pass"), Some(&[]), Some("navidrome")).is_ok());
        assert!(media_ready(&report("pass", "fail"), Some(&[]), Some("navidrome")).is_err());
        // The monthly check (no one app) is held to every row.
        assert!(media_ready(&report("pass", "fail"), None, None).is_err());
    }
    #[test]
    fn root_scope_excludes_downloads_and_includes_all_state() {
        let (a, b) = roots(&[
            "immich".into(),
            "nextcloud".into(),
            "jellyfin".into(),
            "navidrome".into(),
            "lidarr".into(),
            "qbittorrent".into(),
        ]);
        assert!(a.contains(&"appdata/immich".into()));
        assert!(!b.contains(&"cloud/files".into()));
        assert!(a.contains(&"appdata/navidrome".into()));
        assert!(!a.contains(&"secrets/accounts".into()));
        assert!(!a.iter().chain(b.iter()).any(|p| p.starts_with("library")));
    }
    #[test]
    fn without_a_backup_key_the_password_list_is_in_data_tar() {
        let root = scratch("no-key");
        let data = root.join("ssd");
        for (rel, body) in [
            (
                "secrets/accounts/APP-CREDENTIALS.txt",
                "jellyfin: admin / pw\n",
            ),
            ("secrets/accounts/credentials.json", "{}\n"),
            ("appdata/jellyfin/config.xml", "<x/>\n"),
            ("compose/jellyfin/compose.yaml", "services: {}\n"),
            ("compose/jellyfin/.env", "TZ=UTC\n"),
        ] {
            fs::create_dir_all(data.join(rel).parent().unwrap()).unwrap();
            fs::write(data.join(rel), body).unwrap();
        }
        let names = vec!["jellyfin".to_string()];
        let archive = root.join("hdd/data.tar");
        fs::create_dir_all(archive.parent().unwrap()).unwrap();
        // No key: everything, the password list included, in the archive itself.
        let (paths, _) = snapshot_paths(&names, &data, false);
        tar(&data, &paths, &archive, &[]).unwrap();
        let listed =
            String::from_utf8(sh(&["tar", "-t", "-f", &archive.to_string_lossy()], None)).unwrap();
        for member in [
            "secrets/accounts/APP-CREDENTIALS.txt",
            "secrets/accounts/credentials.json",
            "compose/jellyfin/.env",
            "appdata/jellyfin/config.xml",
        ] {
            assert!(
                listed.lines().any(|l| l == member),
                "{member} missing:\n{listed}"
            );
        }
        // With a key they go only into the encrypted archive.
        let (sealed, _) = snapshot_paths(&names, &data, true);
        assert!(!sealed.contains(&"secrets/accounts".into()));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn image_ids_are_immutable() {
        assert!(image_id(&format!("sha256:{}", "a".repeat(64))));
        assert!(!image_id("nextcloud:latest"));
    }
    #[test]
    fn a_rollback_puts_back_only_what_its_run_saved() {
        // An update of Jellyfin alone, on a server with Immich and Nextcloud too.
        let manifest = json!({"paths": {"data": ["appdata/jellyfin", "compose/jellyfin", "secrets/accounts"], "media": []}});
        let (data, media) = rollback_paths(&["jellyfin".to_string()], &manifest);
        assert_eq!(
            data,
            ["appdata/jellyfin", "compose/jellyfin", "secrets/accounts"]
        );
        assert!(media.is_empty());
        // Never another app's folders, even if a manifest named them, nor one it lacks.
        let wider = json!({"paths": {"data": ["appdata/jellyfin", "appdata/immich", "../etc"], "media": ["x"]}});
        let (data, media) = rollback_paths(&["jellyfin".to_string()], &wider);
        assert_eq!(data, ["appdata/jellyfin"]);
        assert!(media.is_empty());
        // The source: the journal's apps and the manifest, not every app set up.
        let source = include_str!("maintenance.rs");
        let recovery = &source[source.find("fn put_back_all(\n    cfg: &Value").unwrap()..];
        let recovery = &recovery[..recovery.find("\n}\n").unwrap()];
        assert!(recovery.contains("rollback_paths(&apps, snapshot_manifest)"));
        assert!(!recovery.contains("roots(&names(cfg)?)"));
    }
    #[test]
    fn update_now_names_the_app_and_the_version() {
        let apps = vec!["jellyfin".to_string()];
        assert_eq!(update_now_target("", &apps).unwrap(), None);
        assert_eq!(
            update_now_target("jellyfin:0123abcd", &apps).unwrap(),
            Some(("jellyfin".into(), "0123abcd".into()))
        );
        // Without the version (an older unit): refused, never "the newest found".
        assert!(update_now_target("jellyfin", &apps).is_err());
        assert!(update_now_target("immich:0123abcd", &apps).is_err());
        assert!(update_now_target("jellyfin:../../x", &apps).is_err());
    }
    #[test]
    fn update_now_that_installs_nothing_is_not_a_success() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-update-now-none-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let data = root.join("ssd");
        fs::create_dir_all(data.join("compose/immich")).unwrap();
        fs::write(data.join("compose/immich/.env"), "IMMICH_VERSION=v2.5.0\n").unwrap();
        let sig = "0123abcd";
        let folder = crate::updates::candidate_folder(&data, "immich", sig);
        fs::create_dir_all(&folder).unwrap();
        fs::write(
            folder.join("candidate.json"),
            json!({"format": "neko-update-candidate-v1", "app": "immich", "images": {}, "immich_release": "v3.0.1"}).to_string(),
        )
        .unwrap();
        let found = json!({"format": "neko-pending-updates-v1",
            "apps": {"immich": [{"sig": sig, "version": "v3.0.1", "first_seen": 1.0}]}});
        crate::updates::save_pending(&data, &found).unwrap();
        // The major's approval was taken back since the check: nothing is installed.
        let cfg = json!({"media_mount": "/mnt/m", "maintenance": {}});
        let said = install_due(
            &root.join("config.json"),
            &cfg,
            &data,
            &Told::default(),
            Some(("immich", sig)),
            &Standing::default(),
        )
        .expect_err("Update now that installed nothing must not pass")
        .to_string();
        assert!(said.contains("setup changed the app"), "{said}");
        let _ = fs::remove_dir_all(&root);
    }
    /// A failed update night, then Update now on another app: what the night said of the
    /// other apps and parts stays in the report (and so the alert), and what it said of the
    /// app Update now installs is left to Update now.
    #[test]
    fn update_now_leaves_the_nights_other_failures_standing() {
        let sonarr = "sonarr 4.1: it did not start. The update was undone, sonarr runs its previous version again, and the update is tries again on the next update night";
        let part = "Ollama (Ask Neko) 1.1: its model did not answer. Then its previous version failed its check too (Docker refused). The next update check puts it back again";
        let jellyfin = "jellyfin: the night ended first, so it is updated on the next update night";
        let failed = json!({"status": "fail", "reason": "…", "failures": [sonarr, part, jellyfin]});
        // A report of rc.14 or earlier: each line's first word names its app.
        assert_eq!(
            standing_failures(&failed, "jellyfin").lines.lines,
            [sonarr, part]
        );
        let partial = json!({"status": "partial", "missing": [sonarr, jellyfin]});
        assert_eq!(
            standing_failures(&partial, "sonarr").lines.lines,
            [jellyfin]
        );
        // A report that names each line's app is read by that, whatever the words.
        let named = json!({"status": "fail", "failures": ["Reworded", "Also reworded"],
            "failure_apps": ["jellyfin", "sonarr"]});
        let standing = standing_failures(&named, "jellyfin").lines;
        assert_eq!(
            (standing.lines, standing.apps),
            (
                vec!["Also reworded".to_string()],
                vec!["sonarr".to_string()]
            )
        );
        // A list cut to fit, so no longer line for line: read by the words.
        let cut = json!({"status": "partial", "missing": [jellyfin], "failure_apps": ["sonarr", "jellyfin"]});
        assert!(standing_failures(&cut, "jellyfin").lines.is_empty());
        // A refusal, a report from rc.12, a pass: nothing is carried.
        for report in [
            json!({"status": "fail", "reason": sonarr}),
            json!({"status": "pass", "missing": [sonarr]}),
        ] {
            assert!(standing_failures(&report, "jellyfin").lines.is_empty());
        }
        // Update now that fails keeps them too, and is no "undone" night for them.
        let root = crate::testkit::temp_dir()
            .join(format!("neko-update-now-keeps-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let data = root.join("ssd");
        fs::create_dir_all(&data).unwrap();
        let told = Told::default();
        let mut undone = standing_failures(&failed, "jellyfin");
        undone.undone = true;
        let said = install_due(
            &root.join("config.json"),
            &json!({"media_mount": "/mnt/m", "maintenance": {}}),
            &data,
            &told,
            Some(("jellyfin", "0123abcd")),
            &undone,
        )
        .expect_err("nothing waits for jellyfin")
        .to_string();
        assert!(
            said.contains("no longer waiting") && said.contains("2 more problems"),
            "{said}"
        );
        assert_eq!(told.failed.borrow().len(), 3);
        assert!(!told.undone.get());
        // Done in part: the alert stays.
        let done = night_outcome(&["jellyfin 10.11.3".into()], &[sonarr.into()]).unwrap();
        assert_eq!(done.partial, Some(json!([sonarr])));
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn a_cached_immich_major_needs_its_approval_still_when_installed() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-immich-revoke-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let data = root.join("ssd");
        fs::create_dir_all(data.join("compose/immich")).unwrap();
        fs::write(
            data.join("compose/immich/.env"),
            "IMMICH_VERSION=v2.5.0\nDB_PASSWORD=x\n",
        )
        .unwrap();
        let folder = crate::updates::candidate_folder(&data, "immich", "s1");
        fs::create_dir_all(&folder).unwrap();
        fs::write(folder.join("compose.yaml"), "services: {}\n").unwrap();
        fs::write(
            folder.join("candidate.json"),
            json!({"format": "neko-update-candidate-v1", "app": "immich", "images": {}, "immich_release": "v3.0.1"}).to_string(),
        )
        .unwrap();
        let found = json!({"sig": "s1", "version": "v3.0.1"});
        let cfg = |wanted: &str| json!({"media_mount": "/mnt/m", "maintenance": {"immich_major_update": wanted}});
        // The approval was taken back after the check downloaded it: not installed.
        let revoked = load_candidate(&cfg(""), &data, "immich", &found, &root.join("work"));
        assert!(matches!(revoked, Ok(None)));
        // Still approved: it goes on to be loaded (this fake one then fails its model).
        let approved = load_candidate(&cfg("v3"), &data, "immich", &found, &root.join("work"));
        assert!(!matches!(approved, Ok(None)));
        // The same major needs no approval.
        assert!(immich_release_allowed(
            &cfg(""),
            "IMMICH_VERSION=v2.5.0",
            "v2.6.1"
        ));
        assert!(!immich_release_allowed(
            &cfg(""),
            "IMMICH_VERSION=v2.5.0",
            "v3.0.1"
        ));
        assert!(!immich_release_allowed(
            &cfg("v3"),
            "IMMICH_VERSION=v2.5.0",
            "nonsense"
        ));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn nextcloud_major_notice_waits_for_early_fixes() {
        assert!(immich_major_approved("v3", "v3.0.2", "3"));
    }
    /// Immich 4.0.0 came out with a folder NekoServer does not give Immich: the check
    /// looks no further than the newest release of the major NekoServer supports.
    #[test]
    fn a_newer_immich_major_than_supported_is_never_looked_at() {
        assert_eq!(immich_supported(), 3);
        let asked = &std::cell::RefCell::new(vec![]);
        let github = |latest: &'static str| {
            move |url: &str| -> Result<String> {
                asked
                    .borrow_mut()
                    .push(url.rsplit("immich/").next().unwrap().to_string());
                Ok(if url.ends_with("releases/latest") {
                    json!({"tag_name": latest, "draft": false, "prerelease": false}).to_string()
                } else {
                    let tags = [
                        "v3.3.6",
                        "v3.4.3",
                        "v3.4.0-rc.3",
                        "v3.10.0_1-dev",
                        "v3.4.10",
                    ];
                    json!(tags.map(|t| json!({"ref": format!("refs/tags/{t}")}))).to_string()
                })
            }
        };
        let target = immich_target(&github("v4.0.0")).unwrap();
        assert_eq!(target["tag_name"], "v3.4.10");
        assert_eq!(
            *asked.borrow(),
            ["releases/latest", "git/matching-refs/tags/v3."]
        );
        // An owner who approved Immich 4 is installed the newest 3 still.
        assert_eq!(
            immich_next("v3.4.3", &target, "v4").unwrap(),
            ImmichNext::Install("v3.4.10".into())
        );
        asked.borrow_mut().clear();
        assert_eq!(
            immich_target(&github("v3.4.3")).unwrap()["tag_name"],
            "v3.4.3"
        );
        assert_eq!(asked.borrow().len(), 1);
        assert_eq!(
            (
                immich_major("v4"),
                immich_major("v3.4.3"),
                immich_major("4")
            ),
            (Some(4), Some(3), None)
        );
    }
    /// GitHub's "latest" as the API answers it: an older major's fix published after the
    /// new major. It must not be noted as a "manual major upgrade required" to that older
    /// release.
    #[test]
    fn an_older_major_marked_latest_is_no_upgrade_notice() {
        let latest = |tag: &str| {
            json!({"tag_name": tag, "name": tag, "draft": false, "prerelease": false,
                "published_at": "2026-11-02T10:00:00Z",
                "html_url": format!("https://github.com/immich-app/immich/releases/tag/{tag}")})
        };
        assert_eq!(
            immich_next("v3.0.2", &latest("v2.7.6"), "").unwrap(),
            ImmichNext::Nothing
        );
        assert_eq!(
            immich_next("v3.0.2", &latest("v3.0.2"), "").unwrap(),
            ImmichNext::Nothing
        );
        assert_eq!(
            immich_next("v3.0.2", &latest("v3.1.0"), "").unwrap(),
            ImmichNext::Install("v3.1.0".into())
        );
        assert_eq!(
            immich_next("v2.7.6", &latest("v3.0.2"), "").unwrap(),
            ImmichNext::MajorWaits("v3.0.2".into())
        );
        assert_eq!(
            immich_next("v2.7.6", &latest("v3.0.2"), "v3").unwrap(),
            ImmichNext::Install("v3.0.2".into())
        );
        let mut beta = latest("v3.1.0");
        beta["prerelease"] = json!(true);
        assert!(immich_next("v3.0.2", &beta, "").is_err());
        assert!(immich_major_approved("v3.0.2", "v3.0.2", "3"));
        assert!(!immich_major_approved("v3.0.1", "v3.0.2", "3"));
        assert!(!immich_major_approved("v2", "v3.0.2", "3"));
        assert!(!immich_major_approved("", "v3.0.2", "3"));
        assert_eq!(nextcloud_recommended_major("v32.0.0"), Some(31));
        assert_eq!(nextcloud_recommended_major("v32.0.2"), Some(32));
        assert_eq!(nextcloud_recommended_major("v32.1.0"), Some(32));
        assert_eq!(nextcloud_recommended_major("32.1.0"), None);
        assert_eq!(
            installed_nextcloud_major("\"image\": \"nextcloud:31-apache\""),
            Some(31)
        );
        assert_eq!(
            installed_nextcloud_major("\"image\": \"postgres:17\""),
            None
        );
        assert_eq!(
            retag_nextcloud(
                "{\"image\": \"nextcloud:31-apache\", \"x\": \"postgres:17\"}",
                31,
                32
            ),
            "{\"image\": \"nextcloud:32-apache\", \"x\": \"postgres:17\"}"
        );
        // Exact tags setup accepts move too; another major's tag stays.
        assert_eq!(
            retag_nextcloud(
                "\"nextcloud:33.0.10-apache\" \"nextcloud:33.1-apache\" \"nextcloud:330-apache\"",
                33,
                34
            ),
            "\"nextcloud:34-apache\" \"nextcloud:34-apache\" \"nextcloud:330-apache\""
        );
        assert_eq!(nextcloud_tag_major("nextcloud:33.0.10-apache"), Some(33));
        assert_eq!(nextcloud_tag_major("nextcloud:33-apache"), Some(33));
        assert_eq!(nextcloud_tag_major("nextcloud:33.0.10"), None);
        let mut exact = json!({"services":{"nextcloud":{"image":"nextcloud:33.0.10-apache"},
            "cron":{"image":"nextcloud:33.0.10-apache"}}});
        step_nextcloud_images(&mut exact, 33, 34).unwrap();
        assert_eq!(
            exact["services"]["nextcloud"]["image"],
            "nextcloud:34-apache"
        );
        assert_eq!(exact["services"]["cron"]["image"], "nextcloud:34-apache");
        let mut odd = json!({"services":{"nextcloud":{"image":"nextcloud:33-apache"},
            "cron":{"image":"example/nextcloud-cron:1"}}});
        assert!(step_nextcloud_images(&mut odd, 33, 34).is_err());
        assert!(reached_major(
            "{\"installed\":true,\"versionstring\":\"34.0.1\"}\n",
            34
        ));
        assert!(!reached_major("{\"versionstring\":\"33.0.10\"}", 34));
        assert!(!reached_major("not json", 34));
        let root = crate::testkit::temp_dir().join(format!("neko-ncstep-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        fs::write(
            root.join("compose.yaml"),
            "{\"image\": \"nextcloud:31-apache\"}",
        )
        .unwrap();
        let cfg = |v: &str| json!({"maintenance":{"nextcloud_major_update":v}});
        assert_eq!(
            nextcloud_major_step(&cfg("32"), &root).unwrap(),
            Some((31, 32))
        );
        assert_eq!(nextcloud_major_step(&cfg("33"), &root).unwrap(), None);
        assert_eq!(nextcloud_major_step(&cfg(""), &root).unwrap(), None);
        assert_eq!(nextcloud_major_step(&json!({}), &root).unwrap(), None);
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn reject_uncovered_persistent_state() {
        let m = json!({"services":{"jellyfin":{"image":"test","ports":[{"host_ip":"127.0.0.1"}],"volumes":[{"type":"bind","source":"/etc","target":"/config"}]}}});
        assert!(valid_model(
            &m,
            "jellyfin",
            Path::new("/srv/neko"),
            Path::new("/mnt/neko"),
            &Value::Null
        )
        .is_err());
    }
    #[test]
    fn a_cut_off_run_says_when_it_was_cut_off() {
        assert!(cut_off_reason(Some("snapshot"), true)
            .contains("taking its snapshot, with the app stopped"));
        assert!(cut_off_reason(Some("backed_up"), false).contains("testing the snapshot"));
        assert!(cut_off_reason(None, false).contains("before it took the snapshot"));
        assert!(!cut_off_reason(None, true).contains("snapshot"));
        assert!(
            cut_off_reason(Some("odd"), true).contains("half way. Perhaps your server restarted")
        );
        assert!(cut_off_reason(Some("updating"), true).contains("It runs again at its next time"));
        // Never that every app runs its old version: those updated earlier that night keep
        // the new one.
        assert!(!cut_off_reason(None, true).contains("versions from before the run"));
        assert!(cut_off_reason(None, true).contains("already updated keep their new versions"));
        // The monthly check installs nothing, and an app update tests no snapshot.
        let audit = cut_off_reason(Some("updating"), false);
        assert!(
            audit.contains("while it was starting the apps again"),
            "{audit}"
        );
        assert!(
            !audit.contains("install") && !audit.contains("updated"),
            "{audit}"
        );
        assert!(cut_off_reason(Some("backed_up"), true)
            .contains("just before the new version was installed"));
    }
    /// A failed run is tried again the next night, three nights running, then left to
    /// next month: the count carries over through the report of the failed run only
    /// while that run was set to try again.
    #[test]
    fn a_failed_run_is_tried_again_a_few_nights_before_next_month() {
        assert_eq!(retries_made(&json!({"status": "pass"})), 0);
        assert_eq!(
            retries_made(&json!({"status": "fail"})),
            0,
            "a first failure"
        );
        // A report as 2.0.0-rc.14 and earlier wrote it: its retry_at sentence says so.
        assert_eq!(
            retries_made(
                &json!({"status": "fail", "retries": 2, "retry_at": "It tries again on 2026-11-03 02:30:00"})
            ),
            2
        );
        // Now its flag does, whatever the sentence beside it.
        let flagged =
            json!({"status": "fail", "retries": 2, "retrying": true, "retry_at": "Reworded"});
        assert_eq!(retries_made(&flagged), 2);
        let unset = json!({"status": "fail", "retries": 2, "retrying": false, "retry_at": "x"});
        assert_eq!(retries_made(&unset), 0);
        assert_eq!(
            retries_made(&json!({"status": "partial", "retries": 2, "retry_at": "x"})),
            0,
            "a run that got through in part starts the count anew"
        );
        let source = include_str!("maintenance.rs");
        let run = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(run.contains("retry_next_night(&cfg, &cfgpath, &data, tried)"));
        let retry = &source[source.find("fn retry_next_night(").unwrap()..];
        assert!(retry.contains(
            "if tried >= RETRY_NIGHTS {\n        retry_timer(Path::new(\"/etc/systemd/system\"), None, &systemctl);"
        ));
        assert!(
            run.contains("Err(failure) if !common::postponed(&failure) => Err(retried(failure)),"),
            "a postponed run already has its night"
        );
        // A failure before the run's report opens (a wait for the lock that gave up) is
        // reported and counted the same way.
        assert!(run.contains("|| Err(why)).map_err(retried)"));
        let wait = &run[run.find("match common::nightly_lock_wait(").unwrap()..];
        assert!(wait[..wait.find("\n    };\n").unwrap()]
            .ends_with("Err(e) => return reported(e),\n        }"));
        // A night used up by that wait broke nothing: done in part, tried the next night.
        assert!(!run.contains("only within the configured night"));
        let late = &run[run.find("if !night(&cfg) {").unwrap()..];
        assert!(late[..late.find("\n    }\n").unwrap()]
            .contains("\"The monthly check was not started: it runs only at night"));
    }
    /// Nextcloud answering but unable to write its test file is no migration: the health
    /// check gives up after a short grace, not after the hour a migration may take.
    #[test]
    fn a_test_file_nextcloud_cannot_write_ends_the_wait_early() {
        let said = "docker exited with 255 (thrown in /var/www/html/lib/private/Files/Node/Folder.php on line 180)";
        let probe = Error::of(
            ErrorKind::ProbeFailed,
            &filled(PROBE_FAILED, &[("error", &said)]),
        )
        .saying(said);
        assert!(!probe_gave_up(&probe, PROBE_GRACE - 1));
        assert!(probe_gave_up(&probe, PROBE_GRACE));
        assert!(
            !probe_gave_up(
                &Error::new("Docker says one of the app's containers is not healthy yet"),
                MIGRATION_WAIT
            ),
            "not the test file"
        );
        // Told by its kind, not its words.
        assert!(probe_gave_up(
            &probe.reworded("Some other words"),
            PROBE_GRACE
        ));
        assert!(!probe_gave_up(
            &Error::new(&filled(PROBE_FAILED, &[("error", &"not from the probe")])),
            PROBE_GRACE
        ));
        let said = probe_advice(&probe, 130);
        assert!(said.starts_with("Nextcloud is running, but it couldn't write a test file for 130 seconds (docker exited with 255"), "{said}");
        assert!(said.contains("sudo bash install.sh"));
    }
    /// Immich's redis has no volumes: the rehearsal copy must not gain "volumes": null
    /// (Compose refuses the whole file with "services.redis.volumes must be a array").
    #[test]
    fn a_service_without_volumes_stays_without_them_in_the_rehearsal() {
        let m = json!({"services":{"redis":{"image":"valkey"},"server":{"image":"immich","volumes":[{"type":"bind","source":"/srv/neko/photos","target":"/data"}]}}});
        let clone = restored_model(
            &m,
            Path::new("/tmp/neko-stage-novol"),
            Path::new("/srv/neko"),
            Path::new("/mnt/neko"),
        )
        .unwrap();
        assert!(clone["services"]["redis"].get("volumes").is_none());
        assert!(clone["services"]["server"]["volumes"].is_array());
        let _ = fs::remove_dir_all("/tmp/neko-stage-novol");
    }
    /// Music on a drive of its own (and the person's own folder mounted in its library)
    /// must not stop the monthly run at "Unsafe restored bind mount": such a bind gets an
    /// empty read-only folder of the rehearsal's own; anything else stays refused.
    #[test]
    fn a_drive_beyond_the_two_gets_an_empty_folder_in_the_rehearsal() {
        let stage = Path::new("/tmp/neko-stage-drives");
        let _ = fs::remove_dir_all(stage);
        let bind = |source: &str| json!({"services":{"navidrome":{"image":"n","volumes":[{"type":"bind","source":source,"target":"/music"}]}}});
        let music = format!("{}/d3/library/music", common::EXTRA_MOUNTS);
        let clone = restored_model(
            &bind(&music),
            stage,
            Path::new("/srv/neko"),
            Path::new("/mnt/neko"),
        )
        .unwrap();
        let volume = &clone["services"]["navidrome"]["volumes"][0];
        assert_eq!(
            volume["source"],
            json!(stage.join("drives/d3/library/music"))
        );
        assert_eq!(volume["read_only"], json!(true));
        assert!(restored_model(
            &bind("/home/someone/music"),
            stage,
            Path::new("/srv/neko"),
            Path::new("/mnt/neko")
        )
        .is_err());
        // A path that leads out of a drive's folder is refused, never bound.
        for away in [
            format!("{}/d3/../../../etc", common::EXTRA_MOUNTS),
            "/srv/neko/appdata/../../../etc".to_string(),
        ] {
            assert!(
                restored_model(
                    &bind(&away),
                    stage,
                    Path::new("/srv/neko"),
                    Path::new("/mnt/neko")
                )
                .is_err(),
                "{away}"
            );
        }
        let _ = fs::remove_dir_all(stage);
    }
    #[test]
    fn rehearsal_never_joins_production_networks() {
        let m = json!({"name":"production","networks":{"media":{"external":true}},"services":{"jellyfin":{"image":"test","container_name":"live","networks":["media"],"ports":[{"host_ip":"0.0.0.0","published":"8096","target":8096}],"volumes":[]}}});
        let clone = restored_model(
            &m,
            Path::new("/tmp/neko-stage"),
            Path::new("/srv/neko"),
            Path::new("/mnt/neko"),
        )
        .unwrap();
        // Strictly isolated: an internal network only, with no address of this PC on it
        // (a gateway address on the bridge would reach this PC's own services), and no
        // port on this PC.
        assert_eq!(
            clone["networks"],
            json!({"restore": {"internal": true, "driver_opts": {"com.docker.network.bridge.inhibit_ipv4": "true"}}})
        );
        let app = &clone["services"]["jellyfin"];
        assert_eq!(app["networks"], json!(["restore"]));
        assert!(app.get("container_name").is_none() && app.get("ports").is_none());
        // Its health check asks the app from inside that network.
        let source = include_str!("maintenance.rs");
        let check = &source[source.find(&["fn ", "answer(&self)"].concat()).unwrap()..];
        let check = &check[..check.find("\n    }\n").unwrap()];
        assert!(check.contains("if self.rehearsal {") && check.contains("curl_inside(\n"));
        assert!(check.contains("&container_pid(self.file, self.project, self.service)?"));
    }
    fn models() -> Value {
        let port = |n: u16| json!([{"host_ip":"127.0.0.1","published":n.to_string(),"target":n}]);
        json!({
            "immich": {"services": {
                "immich-server": {"image":"sha256:1","ports":port(2283),"environment":{"DB_HOSTNAME":"database"}},
                "immich-machine-learning": {"image":"sha256:2"},
                "redis": {"image":"sha256:3"},
                "database": {"image":"sha256:4"}}},
            "nextcloud": {"services": {
                "nextcloud": {"image":"sha256:5","ports":port(8081)},
                "cron": {"image":"sha256:5"},
                "redis": {"image":"sha256:6"},
                "database": {"image":"sha256:7"}}},
            "jellyfin": {"services": {"jellyfin": {"image":"sha256:8","ports":port(8096)}}},
            "sonarr": {"services": {"sonarr": {"image":"sha256:9","ports":port(8989),"volumes":[
                {"type":"bind","source":"/srv/nekoserver/appdata/sonarr","target":"/config"},
                {"type":"bind","source":"/mnt/media/library","target":"/data"}]}}}
        })
    }
    #[test]
    fn checked_apps_with_user_files_are_unreachable_and_idle() {
        let all = models();
        let immich = quarantined(&all["immich"], "immich").unwrap();
        let server = &immich["services"]["immich-server"];
        assert_eq!(server["ports"][0]["published"], "0");
        assert_eq!(server["ports"][0]["host_ip"], "127.0.0.1");
        assert_eq!(server["environment"]["IMMICH_WORKERS_INCLUDE"], "api");
        assert_eq!(server["environment"]["DB_HOSTNAME"], "database");
        // A split set-up's exclusion list would leave the checked server no worker at all.
        let mut split = all["immich"].clone();
        split["services"]["immich-server"]["environment"]["IMMICH_WORKERS_EXCLUDE"] = json!("api");
        let checked = quarantined(&split, "immich").unwrap();
        let env = &checked["services"]["immich-server"]["environment"];
        assert!(env.get("IMMICH_WORKERS_EXCLUDE").is_none());
        assert_eq!(env["IMMICH_WORKERS_INCLUDE"], "api");
        assert_eq!(immich["services"].as_object().unwrap().len(), 4);
        let nextcloud = quarantined(&all["nextcloud"], "nextcloud").unwrap();
        assert!(nextcloud["services"].get("cron").is_none());
        assert_eq!(
            nextcloud["services"]["nextcloud"]["ports"][0]["published"],
            "0"
        );
        // The production model itself is untouched.
        assert_eq!(
            all["nextcloud"]["services"]["nextcloud"]["ports"][0]["published"],
            "8081"
        );
        assert!(guarded("immich") && guarded("nextcloud") && !guarded("jellyfin"));
        // Jellyfin deletes films and shows: its library is read-only, its cache is not.
        let jellyfin = json!({"services": {"jellyfin": {"volumes": [
            {"type": "bind", "source": "/srv/nekoserver/appdata/jellyfin", "target": "/config"},
            {"type": "bind", "source": "/mnt/media/library/movies", "target": "/data/movies"},
            {"type": "bind", "source": "/mnt/media/library/streaming", "target": "/data/streaming"}]}}});
        let mounts =
            &quarantined(&jellyfin, "jellyfin").unwrap()["services"]["jellyfin"]["volumes"];
        assert_eq!(mounts[0]["read_only"], Value::Null);
        assert_eq!(mounts[1]["read_only"], true);
        assert_eq!(
            mounts[2]["read_only"],
            Value::Null,
            "what plays is still written"
        );
        // Library writers keep their port (the media audit uses it) but see the library read-only.
        let sonarr = quarantined(&all["sonarr"], "sonarr").unwrap();
        let mounts = &sonarr["services"]["sonarr"]["volumes"];
        assert_eq!(
            mounts[0]["read_only"],
            Value::Null,
            "its own settings stay writable"
        );
        assert_eq!(mounts[1]["read_only"], true);
        assert_eq!(
            sonarr["services"]["sonarr"]["ports"][0]["published"],
            "8989"
        );
        assert!(
            held("sonarr")
                && held("radarr")
                && held("lidarr")
                && held("jellyfin")
                && !held("qbittorrent")
        );
    }
    /// Runs go_live with stand-ins for docker; `fail` names the step that fails.
    fn rehearse(fail: &str) -> (Result<()>, Vec<String>) {
        let snapshot = scratch(&format!("go-live-{}", fail.replace([' ', '/'], "-")));
        let names: Vec<String> = ["immich", "nextcloud", "jellyfin", "sonarr"]
            .map(String::from)
            .to_vec();
        let steps = std::cell::RefCell::new(Vec::<String>::new());
        let step = |kind: &str, file: &Path| -> Result<()> {
            let label = format!("{kind} {}", file.file_name().unwrap().to_string_lossy());
            steps.borrow_mut().push(label.clone());
            if label == fail {
                Err(Error::new("induced failure"))
            } else {
                Ok(())
            }
        };
        let start = |file: &Path, _: &str| step("start", file);
        let check = |file: &Path, _: &str| step("check", file);
        let result = go_live(
            &names,
            &models(),
            &snapshot,
            &start,
            &check,
            || step("verify", Path::new("integrations")),
            || step("commit", Path::new("journal")),
        );
        let _ = fs::remove_dir_all(&snapshot);
        (result, steps.into_inner())
    }
    #[test]
    fn nothing_reaches_user_files_before_the_update_commits() {
        let (result, steps) = rehearse("");
        result.unwrap();
        assert_eq!(
            steps,
            [
                "start immich-quarantine.json",
                "start nextcloud-quarantine.json",
                "start jellyfin-quarantine.json",
                "start sonarr-quarantine.json",
                "check immich-quarantine.json",
                "check nextcloud-quarantine.json",
                "check jellyfin-quarantine.json",
                "check sonarr-quarantine.json",
                "verify integrations",
                "commit journal",
                "start immich-new.json",
                "start nextcloud-new.json",
                "start jellyfin-new.json",
                "start sonarr-new.json",
                "check immich-new.json",
                "check nextcloud-new.json",
                "check jellyfin-new.json",
                "check sonarr-new.json",
            ]
        );
    }
    #[test]
    fn a_failed_check_rolls_back_before_clients_could_write() {
        for fail in [
            "check nextcloud-quarantine.json",
            "check jellyfin-quarantine.json",
            "check sonarr-quarantine.json",
            "verify integrations",
        ] {
            let (result, steps) = rehearse(fail);
            assert!(result.is_err(), "{fail}");
            // No commit, and the apps with user files never ran reachable or with jobs.
            assert!(
                !steps.iter().any(|s| s == "commit journal"),
                "{fail}: {steps:?}"
            );
            assert!(
                !steps.iter().any(|s| s == "start immich-new.json"
                    || s == "start nextcloud-new.json"
                    || s == "start jellyfin-new.json"
                    || s == "start sonarr-new.json"),
                "{fail}: {steps:?}"
            );
        }
    }
    #[test]
    fn a_failure_after_the_commit_keeps_the_update() {
        let (result, steps) = rehearse("check nextcloud-new.json");
        let message = result.unwrap_err().to_string();
        assert!(
            message.contains("The checks passed and what was changed stays. Nextcloud could"),
            "{message}"
        );
        assert!(!message.contains("undo"), "{message}");
        let commit = steps.iter().position(|s| s == "commit journal").unwrap();
        let opened = steps
            .iter()
            .position(|s| s == "start nextcloud-new.json")
            .unwrap();
        assert!(commit < opened);
    }
    #[test]
    fn only_known_apps_are_selected_and_each_once() {
        let cfg = |services: Value| json!({"media": {"services": services}});
        assert_eq!(
            names(&cfg(json!(["jellyfin", "sonarr"]))).unwrap(),
            ["jellyfin", "sonarr", "bazarr"] // Bazarr comes with Sonarr (common::media_services)
        );
        for bad in [
            json!(["jellyfin", "jellyfin"]),
            json!(["plex"]),
            json!([7]),
            json!(["immich"]),
        ] {
            let error = names(&cfg(bad.clone())).unwrap_err().to_string();
            assert!(
                error.starts_with("The list of media apps in my-config.json"),
                "{bad}: {error}"
            );
        }
        assert_eq!(
            names(&json!({})).unwrap_err().to_string(),
            "No app that the monthly check covers is set up on this server"
        );
        // The update check, the weekly updates and the monthly run: no apps, nothing to look at.
        assert!(names_or_none(&json!({})).unwrap().is_empty());
        let source = include_str!("maintenance.rs");
        assert!(!source.contains(&["&names(&", "cfg)?)?;"].concat()));
        assert!(source.contains("if audit && names_or_none(cfg)?.is_empty() {"));
        assert!(names_or_none(&cfg(json!([7]))).is_err());
        let all = json!({"media": {"services": ["navidrome"]}, "photos": {"deploy_immich": true}, "nextcloud": {"enabled": true}});
        assert_eq!(names(&all).unwrap(), ["navidrome", "immich", "nextcloud"]);
        let flags = json!({"photos": {"deploy_immich": "yes"}, "nextcloud": {"enabled": true}});
        assert_eq!(names(&flags).unwrap(), ["nextcloud"]);
    }
    #[test]
    fn a_login_that_could_not_be_checked_keeps_the_update() {
        // No sign-in tool there: the login cannot be checked.
        assert!(signed_in_again(Path::new("/nonexistent"), "jellyfin").is_ok());
    }
    #[test]
    fn an_image_id_is_a_full_hex_digest() {
        assert!(image_id(&format!("sha256:{}", "0f".repeat(32))));
        assert!(!image_id(&format!("sha256:{}", "a".repeat(63))));
        assert!(!image_id(&format!("sha256:{}", "g".repeat(64))));
        assert!(!image_id(&"a".repeat(71)));
    }
    /// With one filesystem for the apps and the media, its free space is
    /// counted once, for what the run needs on both; two drives are checked each alone.
    #[test]
    fn one_drive_is_checked_once_for_what_both_need() {
        let (data, media) = (
            Path::new("/srv/nekoserver"),
            Path::new("/mnt/nekoserver-media"),
        );
        assert_eq!(
            space_checks(true, (data, 3), (media, 5)),
            [(media, 8, "drive")]
        );
        assert_eq!(
            space_checks(false, (data, 3), (media, 5)),
            [(data, 3, "apps drive"), (media, 5, "media drive")]
        );
        assert_eq!(
            space_checks(true, (data, u64::MAX), (media, 5))[0].1,
            u64::MAX
        );
        let source = include_str!("maintenance.rs");
        let room = &source[source.find("fn room(").unwrap()..];
        assert!(room.contains("common::same_filesystem(data, media)"));
        // An app kept on another drive: that drive too, for its rollback copy only, without
        // the reserve and without removing snapshots that are not on it.
        let room = &room[..room.find("\n}\n").unwrap()];
        assert!(room.contains("common::installed_base(cfg, &names[0])?"));
        assert!(room.contains("app_bytes.saturating_add(1 << 30),"));
        assert!(room.contains("let reserve = if own_drive {\n            0\n"));
        assert!(
            room.find("if have < wanted && own_drive {").unwrap()
                < room.find("make_update_room").unwrap()
        );
    }
    /// The Music group installed on a drive of its own (d3), its
    /// music and downloads there, and the person's own folders (library/existing) of both
    /// groups, exactly as the settings place them (storage, locations, paths, installed).
    #[test]
    fn the_update_accepts_the_binds_the_placement_gives_and_nothing_else() {
        let root = scratch("placed");
        let (data, media) = (root.join("srv"), root.join("mnt"));
        let d3 = Path::new(common::EXTRA_MOUNTS).join("d3");
        // The monthly run reads the settings file as setup keeps it (my-config.json with
        // "paths" added); the other jobs read the drives' file with "installed" too.
        let settings = json!({
            "storage": {"d3": {"uuid": "d3-uuid", "fstype": "ext4"}},
            "locations": {"music": "d3"},
        });
        let mut jobs = settings.clone();
        jobs["paths"] = json!({
            "music": d3.join("library/music"),
            "downloads": d3.join("library/downloads/music"),
            "photos": data.join("photos/immich-library"),
            "cloud": media.join("cloud/files"),
        });
        jobs["installed"] = json!({"navidrome": "d3", "lidarr": "d3"});
        let port = json!([{"host_ip": "127.0.0.1", "published": "4533", "target": 4533}]);
        let binds = |name: &str, sources: &[PathBuf]| {
            let volumes: Vec<Value> = sources
                .iter()
                .map(|source| {
                    json!({"type": "bind", "source": source, "target": format!("/v{}", source.display()),
                        "bind": {"propagation": "rslave", "create_host_path": false}})
                })
                .collect();
            json!({"services": {name: {"image": "sha256:1", "ports": port, "volumes": volumes}}})
        };
        for cfg in [&settings, &jobs] {
            let check = |name: &str, sources: &[PathBuf]| {
                valid_model(&binds(name, sources), name, &data, &media, cfg)
            };
            let own = |name: &str| data.join("appdata").join(name);
            // Each app with every folder its Compose file binds on such a server.
            for (name, sources) in [
                (
                    "navidrome",
                    vec![
                        own("navidrome"),
                        d3.join("library/music"),
                        d3.join("library/existing"),
                    ],
                ),
                (
                    "lidarr",
                    vec![
                        own("lidarr"),
                        d3.join("library"),
                        d3.join("library/existing"),
                    ],
                ),
                (
                    "qbittorrent",
                    vec![
                        own("qbittorrent"),
                        media.join("library/downloads"),
                        d3.join("library/downloads/music"),
                    ],
                ),
                (
                    "jellyfin",
                    vec![
                        own("jellyfin"),
                        media.join("library/movies"),
                        media.join("library/existing"),
                    ],
                ),
            ] {
                assert!(
                    check(name, &sources).is_ok(),
                    "{name}: {:?}",
                    check(name, &sources)
                );
            }
            // Anything else is still refused: another drive, the top of the music's drive, a
            // group's folder seen by an app of the other group, a drive the settings do not name.
            for (name, source) in [
                ("navidrome", d3.join("library")),
                ("lidarr", d3.clone()),
                ("jellyfin", d3.join("library/existing")),
                ("navidrome", media.join("library/existing")),
                ("lidarr", Path::new(common::EXTRA_MOUNTS).join("d4/library")),
                ("qbittorrent", d3.join("library/music")),
                ("navidrome", data.join("library/music")),
            ] {
                let said = check(name, std::slice::from_ref(&source))
                    .unwrap_err()
                    .to_string();
                assert_eq!(
                    said,
                    "The app uses a folder on your server that its snapshot doesn't include",
                    "{name} {}",
                    source.display()
                );
            }
        }
    }
    #[test]
    fn the_update_refuses_models_that_leave_their_sandbox() {
        let root = scratch("sandbox");
        let (data, media) = (root.join("srv"), root.join("mnt"));
        fs::create_dir_all(data.join("appdata/jellyfin")).unwrap();
        fs::create_dir_all(data.join("appdata/sonarr")).unwrap();
        fs::create_dir_all(media.join("library/movies")).unwrap();
        let port = json!([{"host_ip": "127.0.0.1", "published": "8096", "target": 8096}]);
        let plain = json!({"services": {"jellyfin": {"image": "sha256:8", "ports": port}}});
        valid_model(&plain, "jellyfin", &data, &media, &Value::Null).unwrap();
        let with = |key: &str, value: Value| {
            let mut m = plain.clone();
            m["services"]["jellyfin"][key] = value;
            m
        };
        let refused = |m: &Value, name: &str| {
            valid_model(m, name, &data, &media, &Value::Null)
                .unwrap_err()
                .to_string()
        };
        for (key, value) in [
            ("privileged", json!(true)),
            ("network_mode", json!("host")),
            ("pid", json!("host")),
            ("ipc", json!("host")),
            ("build", json!({"context": "."})),
            // Docker's own socket in the container, and a hook that runs as root with
            // every right.
            ("use_api_socket", json!(true)),
            (
                "post_start",
                json!([{"command": "sh", "privileged": true, "user": "root"}]),
            ),
            ("pre_stop", json!([{"command": "sh", "privileged": true}])),
            ("secrets", json!(["key"])),
            ("configs", json!(["settings"])),
            ("cap_add", json!(["SYS_ADMIN"])),
            ("group_add", json!(["docker"])),
            ("a_key_docker_adds_later", json!(true)),
        ] {
            assert_eq!(
                refused(&with(key, value), "jellyfin"),
                "The app's settings file (compose.yaml) no longer keeps the app separate from the rest of your server, as NekoServer set it up",
                "{key}"
            );
        }
        assert!(valid_model(
            &with("privileged", json!(false)),
            "jellyfin",
            &data,
            &media,
            &Value::Null
        )
        .is_ok());
        // Another app's name, an unknown one, or a second service: refused.
        assert_eq!(refused(&plain, "sonarr"), "The app's settings file (compose.yaml) no longer keeps the app separate from the rest of your server, as NekoServer set it up");
        assert_eq!(refused(&plain, "plex"), "The app's settings file (compose.yaml) no longer keeps the app separate from the rest of your server, as NekoServer set it up");
        let mut two = plain.clone();
        two["services"]["helper"] = json!({"image": "sha256:9"});
        assert_eq!(
            refused(&two, "jellyfin"),
            "The app's settings file (compose.yaml) has other containers than the ones NekoServer set up, so NekoServer doesn't snapshot or update the app"
        );
        // Bind mounts: the app's own folder and the library; the clock read-only; nothing else.
        let bind = |source: &Path, read_only: bool| json!([{"type": "bind", "source": source, "target": "/x", "read_only": read_only}]);
        let own = data.join("appdata/jellyfin/cache");
        assert!(valid_model(
            &with("volumes", bind(&own, false)),
            "jellyfin",
            &data,
            &media,
            &Value::Null
        )
        .is_ok());
        let movies = media.join("library/movies");
        assert!(valid_model(
            &with("volumes", bind(&movies, true)),
            "jellyfin",
            &data,
            &media,
            &Value::Null
        )
        .is_ok());
        // Each app's own library folders, and nobody else's.
        for folder in [
            "library/music",
            "library/downloads/music",
            "photos/immich-library",
        ] {
            fs::create_dir_all(data.join(folder)).unwrap();
        }
        fs::create_dir_all(media.join("cloud/files")).unwrap();
        fs::create_dir_all(media.join("library/tv")).unwrap();
        fs::create_dir_all(media.join("library/streaming")).unwrap();
        let one = |name: &str, source: &Path| json!({"services": {name: {"image": "sha256:1", "ports": port, "volumes": bind(source, false)}}});
        for (name, folder) in [
            ("jellyfin", media.join("library/tv")),
            ("jellyfin", media.join("library/streaming")),
            ("navidrome", data.join("library/music")),
            ("lidarr", data.join("library")),
            ("qbittorrent", data.join("library/downloads/music")),
            ("sonarr", media.join("library")),
        ] {
            fs::create_dir_all(data.join("appdata").join(name)).unwrap();
            assert!(
                valid_model(&one(name, &folder), name, &data, &media, &Value::Null).is_ok(),
                "{name}"
            );
        }
        for (name, folder) in [
            ("navidrome", data.join("library")),
            ("sonarr", data.join("library/music")),
            ("jellyfin", data.join("library/downloads/music")),
            ("lidarr", media.join("library/tv")),
            ("radarr", media.join("library/streaming")),
        ] {
            assert_eq!(
                refused(&one(name, &folder), name),
                "The app uses a folder on your server that its snapshot doesn't include",
                "{name}"
            );
        }
        // The person's own folders (library/existing) as the Compose
        // files bind them, inwards propagation included; nobody else's and never outwards.
        fs::create_dir_all(media.join("library/existing")).unwrap();
        fs::create_dir_all(data.join("library/existing")).unwrap();
        let theirs = |name: &str, source: &Path, propagation: &str| {
            json!({"services": {name: {"image": "sha256:1", "ports": port, "volumes": [{
                "type": "bind", "source": source, "target": "/data/existing",
                "bind": {"propagation": propagation, "create_host_path": true}}]}}})
        };
        for (name, folder) in [
            ("jellyfin", media.join("library/existing")),
            ("radarr", media.join("library/existing")),
            ("sonarr", media.join("library/existing")),
            ("navidrome", data.join("library/existing")),
            ("lidarr", data.join("library/existing")),
        ] {
            fs::create_dir_all(data.join("appdata").join(name)).unwrap();
            let model = theirs(name, &folder, "rslave");
            assert!(
                valid_model(&model, name, &data, &media, &Value::Null).is_ok(),
                "{name}"
            );
            assert_eq!(
                refused(&theirs(name, &folder, "rshared"), name),
                "The app uses a folder on your server that its snapshot doesn't include",
                "{name}"
            );
        }
        for (name, folder) in [
            ("navidrome", media.join("library/existing")),
            ("jellyfin", data.join("library/existing")),
            ("seerr", media.join("library/existing")),
            ("qbittorrent", media.join("library/existing")),
        ] {
            assert_eq!(
                refused(&theirs(name, &folder, "rslave"), name),
                "The app uses a folder on your server that its snapshot doesn't include",
                "{name}"
            );
        }
        let mut photos = models()["immich"].clone();
        let at = |source: &Path, target: &str| json!([{"type": "bind", "source": source, "target": target}]);
        photos["services"]["immich-server"]["volumes"] =
            at(&data.join("photos/immich-library"), "/data");
        fs::create_dir_all(data.join("appdata/immich/postgres")).unwrap();
        photos["services"]["database"]["volumes"] = at(
            &data.join("appdata/immich/postgres"),
            "/var/lib/postgresql/data",
        );
        valid_model(&photos, "immich", &data, &media, &Value::Null).unwrap();
        let immich_model = photos.clone();
        photos["services"]["immich-server"]["volumes"] = bind(&media.join("cloud/files"), false);
        assert_eq!(
            refused(&photos, "immich"),
            "The app uses a folder on your server that its snapshot doesn't include"
        );
        // What Immich's snapshot needs is checked by the update too.
        let mut moved = photos.clone();
        moved["services"]["immich-server"]["volumes"] =
            at(&data.join("photos/immich-library"), "/elsewhere");
        assert!(refused(&moved, "immich").contains("not in the folders its snapshot copies"));
        let mut user = photos.clone();
        user["services"]["immich-server"]["volumes"] =
            at(&data.join("photos/immich-library"), "/data");
        user["services"]["immich-server"]["user"] = json!("1000:1000");
        assert!(refused(&user, "immich").contains("another Linux user"));
        let mut routed = photos.clone();
        routed["services"]["immich-server"]["volumes"] =
            at(&data.join("photos/immich-library"), "/data");
        routed["services"]["immich-server"]["environment"]["DB_URL"] =
            json!("postgres://elsewhere");
        assert!(refused(&routed, "immich").contains("own database"));
        let mut cloud = models()["nextcloud"].clone();
        valid_model(&cloud, "nextcloud", &data, &media, &Value::Null).unwrap();
        cloud["services"]["nextcloud"]["volumes"] = bind(&media.join("cloud/files"), false);
        valid_model(&cloud, "nextcloud", &data, &media, &Value::Null).unwrap();
        cloud["services"]["nextcloud"]["volumes"] =
            bind(&data.join("photos/immich-library"), false);
        assert_eq!(
            refused(&cloud, "nextcloud"),
            "The app uses a folder on your server that its snapshot doesn't include"
        );
        let clock = Path::new("/etc/localtime");
        assert!(valid_model(
            &with("volumes", bind(clock, true)),
            "jellyfin",
            &data,
            &media,
            &Value::Null
        )
        .is_ok());
        assert!(valid_model(
            &with("volumes", bind(clock, false)),
            "jellyfin",
            &data,
            &media,
            &Value::Null
        )
        .is_err());
        let other = data.join("appdata/sonarr");
        assert_eq!(
            refused(&with("volumes", bind(&other, false)), "jellyfin"),
            "The app uses a folder on your server that its snapshot doesn't include"
        );
        let named = json!([{"type": "volume", "source": "cache", "target": "/x"}]);
        assert_eq!(
            refused(&with("volumes", named), "jellyfin"),
            "The app keeps data in a Docker volume that its snapshot doesn't include"
        );
        // Ports: the app on loopback only; supporting services publish nothing.
        let open = json!([{"host_ip": "0.0.0.0", "published": "8096", "target": 8096}]);
        assert_eq!(
            refused(&with("ports", open), "jellyfin"),
            "The app's port is missing, or it is open to your whole network. NekoServer opens it only on the server itself"
        );
        assert_eq!(
            refused(&with("ports", json!([])), "jellyfin"),
            "The app's port is missing, or it is open to your whole network. NekoServer opens it only on the server itself"
        );
        let mut immich = immich_model;
        valid_model(&immich, "immich", &data, &media, &Value::Null).unwrap();
        immich["services"]["redis"]["ports"] = port.clone();
        assert_eq!(
            refused(&immich, "immich"),
            "One of the app's helper containers is open to the network. NekoServer didn't set it up that way"
        );
        immich["services"]["redis"]["ports"] = json!([]);
        immich["services"]["redis"]["volumes"] =
            json!([{"type": "volume", "source": "redis", "target": "/data"}]);
        valid_model(&immich, "immich", &data, &media, &Value::Null).unwrap();
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn every_app_is_probed_on_its_own_port() {
        let probes = [
            ("jellyfin", 8096, "/health"),
            ("navidrome", 4533, "/ping"),
            ("sonarr", 8989, "/ping"),
            ("radarr", 7878, "/ping"),
            ("lidarr", 8686, "/ping"),
            ("prowlarr", 9696, "/ping"),
            ("seerr", 5055, "/api/v1/settings/public"),
            ("qbittorrent", 8080, "/"),
            ("bazarr", 6767, "/api/system/ping"),
            ("immich", 2283, "/api/server/ping"),
            ("nextcloud", 80, "/status.php"),
        ];
        for (name, port, path) in probes {
            assert_eq!(app_port(name).unwrap(), (port, path), "{name}");
        }
        assert!(app_port("plex").is_err());
    }
    #[test]
    fn the_secrets_key_is_ready_only_with_its_certificate() {
        let dir = scratch("secrets-key");
        assert!(!secrets_key_ready(&dir));
        fs::write(dir.join(SECRETS_KEY), b"key").unwrap();
        assert!(!secrets_key_ready(&dir), "the key alone encrypts nothing");
        fs::write(dir.join(SECRETS_CERT), b"cert").unwrap();
        assert!(secrets_key_ready(&dir));
        fs::remove_file(dir.join(SECRETS_KEY)).unwrap();
        assert!(
            !secrets_key_ready(&dir),
            "the certificate alone decrypts nothing"
        );
        let _ = fs::remove_dir_all(dir);
    }
    #[test]
    fn three_monthly_snapshots_are_kept_unless_the_settings_say_otherwise() {
        assert_eq!(keep_snapshots(&json!({})), 3);
        assert_eq!(
            keep_snapshots(&json!({"maintenance": {"keep_snapshots": 7}})),
            7
        );
        assert_eq!(
            keep_snapshots(&json!({"maintenance": {"keep_snapshots": 0}})),
            0
        );
        assert_eq!(
            keep_snapshots(&json!({"maintenance": {"keep_snapshots": "7"}})),
            3
        );
    }

    // ---- the monthly and weekly update runs

    #[test]
    fn a_refused_download_is_tried_again_and_another_failure_is_not() {
        let tries = std::cell::Cell::new(0);
        let waited = std::cell::RefCell::new(vec![]);
        let result = retry_transient(
            &[30, 90],
            |s| waited.borrow_mut().push(s),
            || {
                tries.set(tries.get() + 1);
                if tries.get() < 3 {
                    Err(pull_failed("Error response from daemon: toomanyrequests: You have reached your pull rate limit"))
                } else {
                    Ok("pulled")
                }
            },
        );
        assert_eq!(result.unwrap(), "pulled");
        assert_eq!(*waited.borrow(), vec![30, 90]);
        // Not a passing reason (an image that does not exist): no second try.
        tries.set(0);
        let missing: Result<()> = retry_transient(
            &[30],
            |_| panic!("waited"),
            || {
                tries.set(tries.get() + 1);
                Err(pull_failed("manifest unknown"))
            },
        );
        assert!(missing.is_err());
        assert_eq!(tries.get(), 1);
        // One that keeps failing: tried once per wait, then given up.
        tries.set(0);
        let busy: Result<()> = retry_transient(
            &[1, 1],
            |_| (),
            || {
                tries.set(tries.get() + 1);
                Err(pull_failed(
                    "curl: (22) The requested URL returned error: 503",
                ))
            },
        );
        assert!(busy.is_err());
        assert_eq!(tries.get(), 3);
        // Only the program's own words count: NekoServer's around them never decide.
        tries.set(0);
        let ours: Result<()> = retry_transient(
            &[30],
            |_| panic!("waited"),
            || {
                tries.set(tries.get() + 1);
                Err(Error::by_program(
                    "The download timed out: docker exited with 1 (manifest unknown)",
                    "manifest unknown",
                ))
            },
        );
        assert!(ours.is_err());
        assert_eq!(tries.get(), 1);
    }
    /// A download that failed as `checked` says it, the program having said `said`.
    fn pull_failed(said: &str) -> Error {
        Error::by_program(
            &format!(
                "A step of the monthly check or app update failed: docker exited with 1 ({said})"
            ),
            said,
        )
    }

    #[test]
    fn the_downloads_and_the_night_check_come_before_any_app_is_stopped() {
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn transaction(").unwrap()..];
        let body = &body[..body.find("\nfn finish(").unwrap()];
        let at = |s: &str| body.find(s).unwrap_or_else(|| panic!("{s}"));
        // The daily check downloads, while the apps run; the update night only checks
        // the downloaded images are still here, before anything stops.
        assert!(!body.contains("download_updates("));
        assert!(at("images_here(") < at("save_journal("));
        assert!(at("night_ended(") < at("stop(&rows)"));
        let check = &source[source.find("fn look_for_updates(").unwrap()..];
        let check = &check[..check.find("\n}\n").unwrap()];
        assert!(check.contains("download_updates(") && !check.contains("stop(&"));
        // The night ended before anything stopped: done in part, not a failure, whatever
        // the words.
        let before_stop = night_ended(&json!({}), false, false, Path::new("/nonexistent"));
        assert!(night_was_over(&before_stop) && night_was_over(&before_stop.reworded("x")));
    }

    #[test]
    fn a_later_release_may_finish_an_earlier_releases_run() {
        let cfg = json!({"storage":{"data_ssd":{"uuid":"a"}},"data_mount":"/srv/n","media_mount":"/mnt/m"});
        let journal = json!({"format":"neko-maintenance-resume-v1","version":"0.0.1","storage":{"data_ssd":{"uuid":"a"}},
            "data_mount":"/srv/n","media_mount":"/mnt/m","phase":"updating"});
        assert!(resumable(&journal, &cfg));
        // Written by a newer release (a downgrade since), or a phase this one doesn't know.
        let mut newer = journal.clone();
        newer["version"] = json!("999.0.0");
        assert!(!resumable(&newer, &cfg));
        let mut strange = journal.clone();
        strange["phase"] = json!("migrating");
        assert!(!resumable(&strange, &cfg));
        // A journal a beta wrote is read by that beta and the releases after it.
        let mut beta = journal.clone();
        beta["version"] = json!("2.0.0-beta.1");
        assert!(resumable(&beta, &cfg));
        beta["version"] = json!("0.39");
        assert!(!resumable(&beta, &cfg));
        let mut other = journal.clone();
        other["storage"]["data_ssd"]["uuid"] = json!("b");
        assert!(!resumable(&other, &cfg));
        let mut unknown = journal;
        unknown["format"] = json!("neko-maintenance-resume-v2");
        assert!(!resumable(&unknown, &cfg));
    }

    #[test]
    fn a_rollback_puts_back_earlier_images_docker_no_longer_has() {
        let dir = crate::testkit::temp_dir().join(format!("neko-images-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        let models = json!({"jellyfin":{"services":{"jellyfin":{"image":id('a')}}},
                            "immich":{"services":{"server":{"image":id('b')}}}});
        let have = std::cell::RefCell::new(vec![id('a')]);
        let loads = std::cell::Cell::new(0);
        let present = |i: &str| have.borrow().iter().any(|h| h == i);
        // No saved copy: said plainly instead of an app left stopped without a reason.
        let gone = restore_images(&models, &dir, &present, &|_| Ok(()));
        assert!(gone.unwrap_err().to_string().contains("images.tar"));
        fs::write(dir.join("images.tar"), b"x").unwrap();
        restore_images(&models, &dir, &present, &|_| {
            loads.set(loads.get() + 1);
            have.borrow_mut().push(id('b'));
            Ok(())
        })
        .unwrap();
        assert_eq!(loads.get(), 1);
        // Everything there: nothing loaded.
        restore_images(&models, &dir, &present, &|_| panic!("loaded")).unwrap();
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn images_from_two_updates_ago_are_removed_and_nothing_newer() {
        let root = scratch("images");
        let media = root.join("hdd");
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        let earlier = media.join("backups/monthly/100-1");
        fs::create_dir_all(&earlier).unwrap();
        fs::write(earlier.join("result.json"), b"{}").unwrap();
        // Two months ago the update replaced images "d" (old) and "e" (still in use now).
        common::atomic_json(
            &earlier.join("jellyfin-old.json"),
            &json!({"services":{"jellyfin":{"image":id('d')},"db":{"image":id('e')}}}),
        )
        .unwrap();
        fs::create_dir_all(media.join("backups/monthly/200-1")).unwrap();
        let replaced =
            json!({"jellyfin":{"services":{"jellyfin":{"image":id('f')},"db":{"image":id('e')}}}});
        let updated =
            json!({"jellyfin":{"services":{"jellyfin":{"image":id('c')},"db":{"image":id('e')}}}});
        let asked = std::cell::RefCell::new(vec![]);
        let older = previous_images(&media, "200-1", "jellyfin");
        // Read before the old snapshots are tidied: still known once that run is gone.
        fs::remove_dir_all(&earlier).unwrap();
        let removed = prune_images(&older, &updated, &replaced, &|i| {
            asked.borrow_mut().push(i.to_string());
            true
        });
        assert_eq!(removed, vec![id('d')]);
        assert_eq!(*asked.borrow(), vec![id('d')]);
        // The first update ever (no earlier run): nothing removed.
        let fresh = scratch("images-fresh");
        assert!(previous_images(&fresh.join("hdd"), "200-1", "jellyfin").is_empty());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&fresh);
    }

    #[test]
    fn a_failed_update_that_was_undone_says_so_in_its_report() {
        // The dashboard can tell "undone, your apps run as before" from a failure
        // before anything was changed (the report's "rolled_back").
        assert!(rolled_back(Some("updating")) && rolled_back(Some("restoring")));
        for before in [None, Some("snapshot"), Some("backed_up"), Some("committed")] {
            assert!(!rolled_back(before), "{before:?}");
        }
        let source = include_str!("maintenance.rs");
        assert!(source.contains("note_failed_report(&cfgpath, &data, \"updates\", \"rolled_back\""));
        // Its service ends well, so it is not left among systemd's failed ones.
        assert!(source.contains("Err(_) if told.undone.get() => {"));
    }
    /// An update undone: what the app saved after it began is set aside on the SSD, and
    /// the night's result says where, and until when it is kept.
    #[test]
    fn an_undone_update_says_where_the_apps_newer_files_are_kept() {
        let data = scratch("set-aside").join("ssd");
        let run = "1765000000000000-77";
        assert_eq!(set_aside(&data, "jellyfin", run), None);
        fs::create_dir_all(data.join(format!("appdata/jellyfin.neko-failed-{run}"))).unwrap();
        fs::create_dir_all(data.join(format!("compose/jellyfin.neko-failed-{run}"))).unwrap();
        let aside = set_aside(&data, "jellyfin", run).unwrap();
        let folder = data.join(format!("appdata/jellyfin.neko-failed-{run}"));
        assert_eq!(aside, format!("What Jellyfin saved after the update began is stored in {} and 1 other folder beside it. It is deleted together with the snapshot of this update, once at least two later updates of Jellyfin are installed or another update of Jellyfin is undone", folder.display()));
        let said = not_installed(
            "jellyfin",
            "10.11",
            &Error::new("jellyfin did not start"),
            (Some("updating"), false),
            Some(&aside),
        );
        assert!(said.contains("The update was undone, and Jellyfin is back on its previous version. NekoServer tries again on the next update night. What Jellyfin saved"), "{said}");
        // The night says it of every update undone.
        let source = include_str!("maintenance.rs");
        let due = &source[source.find("fn install_due(").unwrap()..];
        assert!(due.contains(".then(|| set_aside(data, &app, run))"));
        let _ = fs::remove_dir_all(data.parent().unwrap());
    }
    /// The work folders hold the private copy of the password files a rollback needs: with
    /// an update record that cannot be read, none of them is removed, as the one it names
    /// cannot be told apart. With no record, they all go; with one, all but its own.
    #[test]
    fn an_unreadable_update_record_keeps_every_work_folder() {
        let data = scratch("clear-work").join("ssd");
        let journal = data.parent().unwrap().join("maintenance.json");
        let make = || {
            for run in ["100-1", "200-1"] {
                fs::create_dir_all(work_dir(&data, run).join("sealed")).unwrap();
            }
        };
        make();
        fs::write(&journal, b"{ not json").unwrap();
        clear_work_beside(&data, &journal);
        assert!(work_dir(&data, "100-1").exists() && work_dir(&data, "200-1").exists());
        fs::write(&journal, json!({"run": "200-1"}).to_string()).unwrap();
        clear_work_beside(&data, &journal);
        assert!(!work_dir(&data, "100-1").exists() && work_dir(&data, "200-1").exists());
        fs::remove_file(&journal).unwrap();
        clear_work_beside(&data, &journal);
        assert!(!work_dir(&data, "200-1").exists());
        let _ = fs::remove_dir_all(data.parent().unwrap());
    }
    #[test]
    fn a_chosen_version_refused_before_any_change_stays_chosen() {
        let said = |phase, chosen| {
            let failure = Error::new("not enough room");
            not_installed("jellyfin", "10.11", &failure, (phase, chosen), None)
        };
        assert!(said(None, true).ends_with(
            "The version of Jellyfin that was installed stays. NekoServer tries again on the next update night"
        ));
        assert!(said(Some("updating"), true).contains("This version is no longer chosen"));
        assert!(said(Some("updating"), false).ends_with("tries again on the next update night"));
        // The choice is dropped before the way back is tried, so a way back that fails
        // (left_broken) or an Update now of the chosen version drops it too.
        let source = include_str!("maintenance.rs");
        let due = &source[source.find("fn install_due(").unwrap()..];
        let dropped = due
            .find("crate::updates::unchoose(data, &app, &sig)?;")
            .unwrap();
        assert!(dropped < due.find("let broken = left_broken(").unwrap());
        assert!(due[..dropped].contains("if rolled_back(phase) {"));
        // Whether a choice is dropped is read from the chosen versions themselves, as
        // Update now's version never carries the night's "approved" mark.
        assert!(due[..dropped].contains("approved(data)[\"apps\"][&app] == sig.as_str()"));
    }
    /// A monthly check cut off after its commit keeps what it left out (its journal's
    /// notes): done in part, not a clean pass.
    #[test]
    fn a_monthly_check_cut_off_after_its_commit_keeps_its_notes() {
        let report =
            crate::testkit::temp_dir().join(format!("neko-notes-{}.json", std::process::id()));
        let notes = json!(["USB copy not checked: the drive would not mount"]);
        fs::write(&report, r#"{"status":"running"}"#).unwrap();
        assert!(!finish_report(&report, true, Some("committed"), None, false, &notes).unwrap());
        let saved = load(&report).unwrap();
        assert_eq!(
            (saved["status"].as_str(), &saved["missing"]),
            (Some("partial"), &notes)
        );
        assert!(saved["last_success"].is_null());
        fs::write(&report, r#"{"status":"running"}"#).unwrap();
        finish_report(&report, true, Some("committed"), None, false, &json!([])).unwrap();
        assert_eq!(load(&report).unwrap()["status"], "pass");
        // Cut off before it passed: a failure, whose reason still says what it left out.
        fs::write(&report, r#"{"status":"running"}"#).unwrap();
        assert!(finish_report(&report, false, Some("snapshot"), None, false, &notes).unwrap());
        let reason = load(&report).unwrap()["reason"]
            .as_str()
            .unwrap()
            .to_string();
        assert!(
            reason.ends_with(". USB copy not checked: the drive would not mount"),
            "{reason}"
        );
        // The notes come last, after what an app that did not come back said: a reason is
        // cut at 300 characters, and they matter least.
        fs::write(&report, r#"{"status":"running"}"#).unwrap();
        let unwell = Some("Immich did not become healthy");
        finish_report(&report, false, Some("snapshot"), unwell, false, &notes).unwrap();
        let reason = load(&report).unwrap()["reason"]
            .as_str()
            .unwrap()
            .to_string();
        assert!(
            reason.ends_with(". Starting the apps again as they were didn't fully work either: Immich did not become healthy. USB copy not checked: the drive would not mount"),
            "{reason}"
        );
        assert_eq!(load(&report).unwrap()["way_back_failed"], true);
        fs::remove_file(&report).unwrap();
        let source = include_str!("maintenance.rs");
        let resume = &source[source.find("    if recover {\n        let report").unwrap()..];
        assert!(resume[..resume.find("return Ok(());").unwrap()]
            .contains("crate::system_update::Kind::All,"));
    }
    /// The monthly check fails while its apps are started again, and one of them does
    /// not come back healthy: the report must not say "rolled_back" (the page would read
    /// "an update was undone; everything runs as before").
    #[test]
    fn a_monthly_check_that_leaves_an_app_unwell_is_not_undone() {
        let (said, undone) = failed_run(
            Error::new("immich was not ready after 5 minutes"),
            Some("updating"),
            Some("jellyfin was not ready after 5 minutes".into()),
        );
        assert!(!undone, "the report would say rolled_back");
        assert_eq!(
            said.to_string(),
            "immich was not ready after 5 minutes. Putting the previous version back failed too: jellyfin was not ready after 5 minutes"
        );
        assert!(said.is(ErrorKind::WayBackFailed));
        let (said, undone) = failed_run(Error::new("refused"), Some("updating"), None);
        assert!(undone);
        assert_eq!(said.to_string(), "refused");
        assert!(!said.is(ErrorKind::WayBackFailed));
        // A way back that failed is known by the report's flag, whatever its reason says;
        // a report of 2.0.0-rc.14 or earlier, without one, by its words.
        for (saved, failed) in [
            (json!({"reason": "Reworded", "way_back_failed": true}), true),
            (
                json!({"reason": "a; then: b", "way_back_failed": false}),
                false,
            ),
            (json!({"reason": "immich: refused; then: not ready"}), true),
            (json!({"reason": "refused"}), false),
        ] {
            assert_eq!(way_back_failed_in(&saved), failed, "{saved}");
        }
        // The same check cut off, finished at the next start.
        let report =
            crate::testkit::temp_dir().join(format!("neko-unwell-{}.json", std::process::id()));
        for (unwell, undone) in [(Some("jellyfin was not ready"), false), (None, true)] {
            fs::write(&report, r#"{"status":"running"}"#).unwrap();
            // Closed as a failure once; a report no longer running is left as it is.
            assert!(
                finish_report(&report, false, Some("updating"), unwell, true, &Value::Null)
                    .unwrap()
            );
            assert!(
                !finish_report(&report, false, Some("updating"), unwell, true, &Value::Null)
                    .unwrap()
            );
            // A way back that failed in the run and was finished at a later try.
            let broken = r#"{"status":"fail","reason":"immich: refused; then: not ready"}"#;
            fs::write(&report, broken).unwrap();
            // Without a journal nothing was put back now (an app left unwell in the run).
            finish_report(&report, false, None, unwell, true, &Value::Null).unwrap();
            assert!(load(&report).unwrap()["rolled_back"].is_null());
            // Nor for the monthly check, which installs nothing.
            finish_report(
                &report,
                false,
                Some("restoring"),
                unwell,
                false,
                &Value::Null,
            )
            .unwrap();
            assert!(load(&report).unwrap()["rolled_back"].is_null());
            finish_report(
                &report,
                false,
                Some("restoring"),
                unwell,
                true,
                &Value::Null,
            )
            .unwrap();
            assert_eq!(
                load(&report).unwrap()["rolled_back"] == true,
                unwell.is_none()
            );
            fs::write(&report, r#"{"status":"running"}"#).unwrap();
            finish_report(
                &report,
                false,
                Some("updating"),
                unwell,
                false,
                &Value::Null,
            )
            .unwrap();
            assert!(load(&report).unwrap()["rolled_back"].is_null());
            fs::write(&report, r#"{"status":"running"}"#).unwrap();
            finish_report(&report, false, Some("updating"), unwell, true, &Value::Null).unwrap();
            let saved = load(&report).unwrap();
            assert_eq!(saved["rolled_back"] == true, undone, "{unwell:?}");
            assert_eq!(
                saved["reason"]
                    .as_str()
                    .unwrap()
                    .ends_with("jellyfin was not ready"),
                unwell.is_some()
            );
        }
        let _ = fs::remove_file(&report);
    }
    /// On an update night app A's update is undone, then app B's fails and
    /// putting B back fails too. The night's report must not say "rolled_back" (the page
    /// would read "everything runs as before" while B is broken).
    #[test]
    fn an_app_left_broken_after_an_undone_one_makes_the_night_a_failure() {
        let said = left_broken(
            "sonarr",
            &"sonarr was not ready after 5 minutes",
            &"Rollback state incomplete",
        );
        assert_eq!(
            said.to_string(),
            "Sonarr was not updated: sonarr was not ready after 5 minutes. NekoServer couldn't put Sonarr back as it was: Rollback state incomplete"
        );
        // install_due returns it before it makes the night's verdict, which starts false.
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn install_due(").unwrap()..];
        let broken = body.find("return Err(broken);").unwrap();
        assert!(broken < body.find("undone.set(undone_night(").unwrap());
        assert!(!body[..broken].contains("undone.set("));
    }
    /// The night is "undone" only when every failure was an update undone.
    #[test]
    fn a_night_is_undone_only_when_every_failure_was_undone() {
        let failed = |n: usize| vec!["x".to_string(); n];
        assert!(!undone_night(&failed(0), 0));
        assert!(undone_night(&failed(2), 2));
        assert!(!undone_night(&failed(2), 1));
        assert!(!undone_night(&failed(1), 0));
    }
    /// Saving and loading the apps' images get time for their size: the 8.2 GB the soak
    /// test saved at 3.8 MB/s took 36 minutes, past the 30 every Docker command had.
    #[test]
    fn saving_and_loading_the_images_get_time_for_their_size() {
        let soak = 8_200_000_000 / 3_800_000;
        assert!(images_limit(8_200_000_000) > soak * 3 / 2);
        assert_eq!(images_limit(500_000_000), DOCKER_LIMIT);
        assert_eq!(images_limit(u64::MAX), ARCHIVE_LIMIT);
        let source = include_str!("maintenance.rs");
        for step in [
            r#"docker_within(&image_args, images_limit("#,
            r#"docker_within(&["load", "--input", archive], images_limit("#,
        ] {
            assert!(source.contains(step), "{step}");
        }
    }
    /// A step past its time limit is said for the owner, with the step, once the apps run
    /// again; anything else is said as it was.
    #[test]
    fn a_step_that_took_too_long_is_said_plainly() {
        let slow = common::command(&["sleep", "5"], 1).unwrap_err();
        let said = too_slow_said(slow, "writing the snapshot").to_string();
        assert_eq!(said, "The monthly check stopped at this step: writing the snapshot. The reason: sleep took longer than 1 second, NekoServer's time limit for it, so it was stopped. The apps were started again, unchanged. You don't need to do anything unless this happens again");
        let other = Error::new("qbittorrent's restore test failed");
        assert_eq!(
            too_slow_said(other, "testing that the snapshot can be restored").to_string(),
            "qbittorrent's restore test failed"
        );
        // Said only when every app came back well.
        let source = include_str!("maintenance.rs");
        assert!(source
            .contains("None => too_slow_said(failure, &step),\n            Some(_) => failure,"));
    }
    #[test]
    fn only_damage_on_the_usb_drive_stops_the_monthly_run() {
        let damage = backup::damaged(&["2 HDD archive files no longer match".to_string()]);
        assert!(usb_damage(&damage), "{damage}");
        // Damage whatever its words: a rewording never lets the monthly run go on to
        // update over damaged backups.
        assert!(usb_damage(&damage.reworded("Reworded")));
        // Nor do the words alone make damage of a drive that could not be checked.
        assert!(!usb_damage(&Error::new(&format!(
            "{}2 HDD archive files no longer match",
            backup::INTEGRITY
        ))));
        assert!(!usb_damage(&Error::new(
            "Your server couldn't read or save a file, or start a program"
        )));
        assert!(!usb_damage(&Error::new(
            "Nonempty mount destination refused"
        )));
    }

    /// A failed job's reason is cut at 300 characters (common::sanitize) for its report
    /// and the dashboard, so the night's message must fit whole: otherwise the limit,
    /// "up to 7", and the hour it is now are cut off.
    #[test]
    fn a_night_too_short_keeps_its_advice_whole() {
        for hour in [5, 7] {
            let cfg = json!({"maintenance": {"night_end_hour": hour}});
            let said = night_ended(&cfg, true, false, Path::new("/nonexistent")).to_string();
            assert_eq!(common::sanitize(&said), said, "{} characters", said.len());
            assert!(said.contains("at most 7") && said.contains(&format!("now {hour}")));
        }
    }
    /// The reason for a volume Compose would take over as it is stays within 300
    /// characters with a real volume name, so the cut never drops the command that
    /// removes it and "run setup again".
    #[test]
    fn a_foreign_volume_keeps_its_advice_whole() {
        for (app, key) in [("immich", "model-cache"), ("nextcloud", "nextcloud-db")] {
            let said = foreign_volume(&format!("neko-{app}_{key}"), app).to_string();
            assert_eq!(common::sanitize(&said), said, "{} characters", said.len());
            assert!(said.contains(&format!("sudo docker volume rm neko-{app}_{key}")));
        }
    }
    #[test]
    fn a_night_that_ran_out_lets_the_next_month_take_its_snapshot() {
        // On a big library the checksum check can use up the night before any snapshot
        // is taken. The next month then postpones the check; if even that night is too
        // short, the run fails instead of passing "in part".
        let data = scratch("night").join("ssd");
        fs::create_dir_all(data.join("reports/jobs")).unwrap();
        assert!(!night_ran_out(&data));
        mark_night_ran_out(&data);
        assert!(night_ran_out(&data));
        clear_night_ran_out(&data);
        assert!(!night_ran_out(&data));
        // A failure, not "done in part".
        let too_short = night_ended(&json!({}), true, false, &data);
        assert!(!night_was_over(&too_short), "{too_short}");
        let source = include_str!("maintenance.rs");
        let first = &source[source.find("fn checks_first(").unwrap()..];
        assert!(
            first.find("night_ran_out(data_root)").unwrap()
                < first.find("check_copies(cfgpath, cfg)").unwrap()
        );
        let ended = &source[source.find("fn night_ended(").unwrap()..];
        assert!(ended.find("if postponed").unwrap() < ended.find("NIGHT_TOO_SHORT").unwrap());
        let body = &source[source.find("fn transaction(").unwrap()..];
        let at = |s: &str| body.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(at("night_ended(cfg, postponed, audit, data_root)") < at("stop(&rows)"));
        assert!(at("clear_night_ran_out(data_root)") < at("stop(&rows)"));
    }

    /// The internet down, or the router's parental controls blocking Docker's registry:
    /// the daily check says first what to check, before Docker's own words.
    #[test]
    fn a_download_server_not_reached_says_to_check_the_internet_and_the_router() {
        for blocked in [
            "Error response from daemon: Get \"https://registry-1.docker.io/v2/\": dial tcp: lookup registry-1.docker.io on 127.0.0.53:53: no such host",
            "Error response from daemon: Get \"https://ghcr.io/v2/\": dial tcp 0.0.0.0:443: connect: connection refused",
            "Error response from daemon: Get \"https://lscr.io/v2/\": tls: failed to verify certificate: x509: certificate is valid for blocked.router.lan, not lscr.io",
            "curl: (6) Could not resolve host: api.github.com",
        ] {
            let said = not_looked_for("jellyfin", blocked);
            assert!(said.starts_with("Jellyfin: your server couldn't reach the site its new versions come from"), "{said}");
            assert!(said.contains("parental controls"), "{said}");
            assert!(said.contains(blocked), "{said}");
        }
        let other = "Error response from daemon: manifest unknown";
        assert_eq!(
            not_looked_for("jellyfin", other),
            format!("Jellyfin: {other}")
        );
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn look_for_updates(").unwrap()..];
        assert!(body[..body.find("\n}\n").unwrap()]
            .contains("said.push(not_looked_for(name, &e.to_string()))"));
    }
    // ---- downloads, image pins and image clean-up
    #[test]
    fn only_a_download_refused_for_now_is_tried_again() {
        // The digits of an HTTP status occur in image digests, which Docker quotes.
        let digest = "Error response from daemon: manifest for ghcr.io/immich-app/postgres@sha256:41eacbe83eca995561fe43814fd4891e16e39632806253848efaf04d3c8a5034 not found: manifest unknown";
        assert!(!transient(digest));
        let tries = std::cell::Cell::new(0);
        let r: Result<()> = retry_transient(
            &[30, 90],
            |_| panic!("waited"),
            || {
                tries.set(tries.get() + 1);
                Err(pull_failed(digest))
            },
        );
        assert!(r.is_err());
        assert_eq!(tries.get(), 1);
        for permanent in [
            "unauthorized: authentication required (status 503 nowhere near)",
            "pull access denied for neko/none, repository does not exist",
            "curl: (22) The requested URL returned error: 404",
        ] {
            assert!(!transient(permanent), "{permanent}");
        }
        for passing in [
            "curl: (22) The requested URL returned error: 503",
            "received unexpected HTTP status: 502 Bad Gateway",
            "toomanyrequests: You have reached your pull rate limit",
            "Get \"https://registry-1.docker.io/v2/\": net/http: TLS handshake timeout",
            "status code 429",
            "http/1.1 504",
        ] {
            assert!(transient(passing), "{passing}");
        }
    }
    #[test]
    fn apps_are_pinned_to_the_images_they_run_before_any_download() {
        let data = scratch("pins").join("ssd");
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        for app in ["jellyfin", "sonarr"] {
            fs::create_dir_all(data.join("compose").join(app)).unwrap();
        }
        // Sonarr was updated before: its pins are the update's and stay as they are.
        let earlier = data.join("compose/sonarr/maintenance-images.json");
        let update = format!(
            "{{\"services\":{{\"sonarr\":{{\"image\":\"{}\"}}}}}}",
            id('c')
        );
        fs::write(&earlier, &update).unwrap();
        let models = json!({"jellyfin":{"services":{"jellyfin":{"image":id('a')}}},
                            "sonarr":{"services":{"sonarr":{"image":id('b')}}}});
        let names = vec!["jellyfin".to_string(), "sonarr".to_string()];
        let as_running = |_: &str, _: &mut Value| -> Result<()> { Ok(()) };
        assert_eq!(
            pin_unpinned_with(&data, &names, &models, &as_running).unwrap(),
            ["jellyfin"]
        );
        let pins = load(&data.join("compose/jellyfin/maintenance-images.json")).unwrap();
        assert_eq!(pins, json!({"services":{"jellyfin":{"image":id('a')}}}));
        assert_eq!(fs::read(&earlier).unwrap(), update.as_bytes());
        // Before the first pull, in the run itself.
        let source = include_str!("maintenance.rs");
        let body = &source[source.find("fn transaction(").unwrap()..];
        let at = |s: &str| body.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(at("pin_unpinned(data, &names, &models)") < at("download_updates(cfg"));
        let _ = fs::remove_dir_all(data.parent().unwrap());
    }
    #[test]
    fn an_image_with_a_name_of_your_own_is_never_removed() {
        let own: std::collections::BTreeSet<String> = ["jellyfin/jellyfin", "host:5000/app"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        assert_eq!(
            repository("ghcr.io/immich-app/immich-server:v2.1.0"),
            "ghcr.io/immich-app/immich-server"
        );
        assert_eq!(repository("host:5000/app"), "host:5000/app");
        assert_eq!(repository("host:5000/app:1@sha256:abc"), "host:5000/app");
        assert!(only_ours(&[], &own)); // untagged: an old image nothing names
        assert!(only_ours(&["jellyfin/jellyfin:10.10.6".to_string()], &own));
        assert!(!only_ours(
            &[
                "jellyfin/jellyfin:10.10.6".to_string(),
                "postgres:16".to_string()
            ],
            &own
        ));
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        let updated = json!({"jellyfin":{"services":{"jellyfin":{"image":id('c')}}}});
        let found = own_repositories(&updated, &|_| {
            Some(vec!["jellyfin/jellyfin:latest".to_string()])
        });
        assert!(found.contains("jellyfin/jellyfin"));
    }
    #[test]
    fn images_a_rolled_back_update_downloaded_are_cleaned_up_too() {
        let media = scratch("rolled").join("hdd");
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        let failed = media.join("backups/monthly/150-1");
        fs::create_dir_all(&failed).unwrap();
        common::atomic_json(
            &failed.join("jellyfin-new.json"),
            &json!({"services":{"jellyfin":{"image":id('e')}}}),
        )
        .unwrap();
        // This run's own candidates are never counted.
        let current = media.join("backups/monthly/200-1");
        fs::create_dir_all(&current).unwrap();
        common::atomic_json(
            &current.join("jellyfin-new.json"),
            &json!({"services":{"jellyfin":{"image":id('f')}}}),
        )
        .unwrap();
        let older = previous_images(&media, "200-1", "jellyfin");
        assert!(older.contains(&id('e')));
        assert!(!older.contains(&id('f')));
        let _ = fs::remove_dir_all(media.parent().unwrap());
    }
    #[test]
    fn images_are_cleaned_up_after_their_run_folders_are_gone() {
        // keep_snapshots 1: the run of two updates ago and a rolled-back run were tidied
        // away before this update's clean-up looked. The record on the SSD still names
        // what they downloaded and replaced.
        let root = scratch("old-images");
        let (data, media) = (root.join("ssd"), root.join("hdd"));
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        // The last update replaced "a" with "b"; a rolled-back one then downloaded "f";
        // this run downloaded "c" (noted as it was downloaded).
        save_recorded_images(&data, &[id('a')].into_iter().collect()).unwrap();
        remember_images(&data, &[id('f')]);
        remember_images(&data, &[id('c'), "nextcloud:31-apache".to_string()]);
        let mut older = previous_images(&media, "300-1", "jellyfin");
        assert!(older.is_empty());
        older.extend(recorded_images(&data));
        assert_eq!(older, [id('a'), id('c'), id('f')].into_iter().collect());
        let replaced = json!({"jellyfin":{"services":{"jellyfin":{"image":id('b')}}}});
        let updated = json!({"jellyfin":{"services":{"jellyfin":{"image":id('c')}}}});
        let removed = prune_images(&older, &updated, &replaced, &|i| i != id('f'));
        assert_eq!(removed, vec![id('a')]);
        // "f" could not be removed (say, still in use): it stays recorded, with "b" (to
        // go at the next update) and "c" (in use now). An image Docker no longer has
        // ("e") is dropped.
        older.insert(id('e'));
        let kept = still_recorded(&older, &removed, &replaced, &|i| i != id('e'));
        assert_eq!(kept, [id('b'), id('c'), id('f')].into_iter().collect());
        save_recorded_images(&data, &kept).unwrap();
        assert_eq!(recorded_images(&data), kept);
        // A damaged or unknown record is "nothing recorded", never a crash.
        fs::write(data.join(OLD_IMAGES), b"{not json").unwrap();
        assert!(recorded_images(&data).is_empty());
        fs::write(
            data.join(OLD_IMAGES),
            br#"{"format":"other","images":["x"]}"#,
        )
        .unwrap();
        assert!(recorded_images(&data).is_empty());
        // Downloads are noted as they happen; the clean-up reads the record.
        let source = include_str!("maintenance.rs");
        let pulls = &source[source.find("fn download_updates(").unwrap()..];
        let pulls = &pulls[..pulls.find("\nfn transaction(").unwrap()];
        assert!(pulls.contains("remember_images(data, &[id.to_string()]);"));
        let commit = &source[source
            .find("let mut older = previous_images(media, run, app);")
            .unwrap()..];
        assert!(commit[..200].contains("older.extend(recorded_images(data));"));
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn a_rolled_back_immich_update_s_images_are_found_in_its_quarantine_model() {
        let media = scratch("rolled-quarantine").join("hdd");
        let id = |c: char| format!("sha256:{}", c.to_string().repeat(64));
        let failed = media.join("backups/monthly/150-1");
        fs::create_dir_all(&failed).unwrap();
        common::atomic_json(
            &failed.join("immich-quarantine.json"),
            &json!({"services":{"immich-server":{"image":id('e')}}}),
        )
        .unwrap();
        assert!(previous_images(&media, "200-1", "immich").contains(&id('e')));
        let _ = fs::remove_dir_all(media.parent().unwrap());
    }
    /// A monthly check that failed while it saved the images (the docker client's own
    /// `.tmp-images.tar…` left beside data.tar): its folder can never be restored from, and
    /// is removed once its apps run again. The clean-up of folders with nothing archived
    /// keeps it, and so did everything else until newer snapshots pushed it out.
    #[test]
    fn a_failed_monthly_runs_own_unrestorable_folder_is_removed() {
        let media = scratch("unrestorable").join("hdd");
        let run = "1765000000000000-4242";
        let folder = media.join(MONTHLY_FOLDER).join(run);
        let make = |dir: &Path| {
            common::directory(dir, 0o700).unwrap();
            fs::write(dir.join("data.tar"), b"x").unwrap();
            fs::write(dir.join(".tmp-images.tar1234"), b"x").unwrap();
        };
        make(&folder);
        // A save stopped part-way: only the docker client's own file goes.
        remove_partial_save(&folder);
        assert!(!folder.join(".tmp-images.tar1234").exists());
        assert!(folder.join("data.tar").exists());
        let journal = json!({"run": run, "kind": "audit", "snapshot": folder});
        remove_unarchived(&media);
        assert!(folder.exists());
        // Not this run's, or another kind's, or restorable: kept.
        let other = media.join(MONTHLY_FOLDER).join("1765000000000001-4243");
        make(&other);
        let named_other = json!({"run": run, "kind": "audit", "snapshot": other});
        remove_unrestorable(&named_other, &media);
        assert!(other.exists());
        remove_unrestorable(
            &json!({"run": run, "kind": "update", "snapshot": folder}),
            &media,
        );
        assert!(folder.exists());
        fs::write(folder.join("manifest.json"), b"{}").unwrap();
        remove_unrestorable(&journal, &media);
        assert!(folder.exists());
        fs::remove_file(folder.join("manifest.json")).unwrap();
        remove_unrestorable(&journal, &media);
        assert!(!folder.exists());
        // Called once the failed run's apps run again.
        let source = include_str!("maintenance.rs");
        let run_body = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let tidied = run_body.find("tidy_after_failure(&cfg);").unwrap();
        assert!(run_body[tidied..tidied + 200].contains("remove_unrestorable(&journal"));
        let _ = fs::remove_dir_all(media.parent().unwrap());
    }
    #[test]
    fn a_run_folder_with_nothing_archived_is_removed_after_a_failure() {
        use std::os::unix::fs::PermissionsExt;
        let media = scratch("unarchived").join("hdd");
        let folder = media.join("backups/monthly");
        let make = |run: &str, mode: u32| {
            let dir = folder.join(run);
            fs::create_dir_all(&dir).unwrap();
            fs::write(dir.join("jellyfin-old.json"), b"{}").unwrap();
            fs::set_permissions(&dir, fs::Permissions::from_mode(mode)).unwrap();
            dir
        };
        let empty = make("100-1", 0o700);
        let archived = make("200-1", 0o700);
        fs::write(archived.join("data.tar"), b"x").unwrap();
        let not_ours = make("300-1", 0o755);
        remove_unarchived(&media);
        assert!(!empty.exists());
        assert!(archived.exists());
        assert!(not_ours.exists());
        let source = include_str!("maintenance.rs");
        let tidy = &source[source.find("fn tidy_after_failure(").unwrap()..];
        assert!(tidy[..400].contains("remove_unarchived("));
        let _ = fs::remove_dir_all(media.parent().unwrap());
    }
    #[test]
    fn the_hourly_retry_never_waits_for_the_lock() {
        let source = include_str!("maintenance.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        let at = |s: &str| run.find(s).unwrap_or_else(|| panic!("{s}"));
        assert!(at("hourly_retry()") < at("common::lock_wait(&lock"));
        assert!(at("common::lock(&lock)") < at("common::lock_wait(&lock"));
        assert_eq!(RETRY_ENV, "NEKOSERVER_MAINTENANCE_RETRY");
        // A night that ran out before the stop is said as it is (no snapshot either).
        assert!(NIGHT_BEFORE_STOP.contains("no monthly snapshot was taken"));
        // The next try may be tomorrow night: neither text says it is next month.
        assert!(NIGHT_BEFORE_STOP.contains("The next monthly check takes the snapshot first"));
        let first = &source[source.find("fn checks_first(").unwrap()..];
        assert!(first[..first.find("\n}\n").unwrap()]
            .contains("because the night ended during it last time"));
        assert!(run.contains("if said == NIGHT_BEFORE_STOP"));
    }
    #[test]
    fn the_monthly_check_reads_each_archive_file_once() {
        let source = include_str!("maintenance.rs");
        let check = &source[source.find("fn check_copies(").unwrap()..];
        assert!(check[..300].contains("backup::read_once()"));
    }

    #[test]
    fn immich_starts_without_its_graphics_file_when_the_device_is_gone() {
        let source = include_str!("maintenance.rs");
        // Built from parts, so this test's own text is not counted.
        let guarded = format!("if hardware.exists() && {}() {{", "graphics_present");
        assert_eq!(source.matches(guarded.as_str()).count(), 2);
        assert_eq!(graphics_present(), Path::new("/dev/dri").exists());
    }
    #[test]
    fn a_slow_database_update_is_waited_for_while_the_app_keeps_working() {
        let busy = || true;
        let idle = || false;
        // Within health_wait_seconds nothing changes.
        assert!(!keep_waiting("jellyfin", 100, 300, false, busy));
        // Past it: Jellyfin, Immich, Nextcloud and the Arr apps get longer while working.
        for app in [
            "jellyfin",
            "immich",
            "nextcloud",
            "sonarr",
            "radarr",
            "lidarr",
            "prowlarr",
        ] {
            assert!(keep_waiting(app, 301, 300, false, busy), "{app}");
        }
        // Not when it stopped working (or restarted), not for other apps, not in the
        // restore test, and never past the bound.
        assert!(!keep_waiting("jellyfin", 301, 300, false, idle));
        assert!(!keep_waiting("qbittorrent", 301, 300, false, busy));
        assert!(!keep_waiting("jellyfin", 301, 300, true, busy));
        assert!(!keep_waiting("jellyfin", MIGRATION_WAIT, 300, false, busy));
        // A longer health_wait_seconds is never cut short.
        assert!(!keep_waiting("jellyfin", 1799, 1800, false, busy));
    }
    #[test]
    fn a_monthly_run_that_finds_setup_working_gives_way_and_comes_back_the_next_night() {
        let day = next_night("02:30").unwrap();
        assert!(
            regex::Regex::new(r"^\d{4}-\d{2}-\d{2}$")
                .unwrap()
                .is_match(&day),
            "{day}"
        );
        assert!(next_night("2:30; rm -rf /").is_none());
        let source = include_str!("maintenance.rs");
        let run = &source[source.find(&["pub fn ", "run("].concat()).unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(run.contains("common::nightly_lock_wait("));
        assert!(run.contains("again_next_night(&cfg)"));
        let main = include_str!("main.rs");
        assert!(main.contains("if common::postponed(&e)"));
    }
    /// On the night the clocks go back, now + 24 hours can still be the same calendar
    /// date: the retry is set for the next calendar day, never a time already passed.
    #[test]
    fn the_retry_on_the_night_the_clocks_go_back_is_set_for_tomorrow_not_today() {
        // America/New_York on 2026-11-01, when the clocks go back at 02:00 (06:00 UTC):
        // UTC-4 before that moment, UTC-5 after it.
        let change: libc::time_t = 1_793_512_800;
        let new_york = |t: libc::time_t| {
            let offset = if t < change { -4 * 3600 } else { -5 * 3600 };
            chrono::DateTime::from_timestamp(t + offset, 0).map(|d| d.date_naive())
        };
        // 00:45 local on the change day: the day has 25 hours, so 24 hours later is
        // still 2026-11-01 (23:45), a time already passed for the retry.
        let early = change - 3600 - 15 * 60;
        let date = |t| new_york(t).unwrap().to_string();
        assert_eq!(date(early), "2026-11-01");
        assert_eq!(date(early + 86400), "2026-11-01");
        assert_eq!(
            next_night_at("02:30", early, &new_york).as_deref(),
            Some("2026-11-02")
        );
        // Later that day, and on an ordinary day, tomorrow is what it always was.
        assert_eq!(
            next_night_at("02:30", change + 17 * 3600, &new_york).as_deref(),
            Some("2026-11-02")
        );
        assert_eq!(
            next_night_at("02:30", change - 3 * 3600, &new_york).as_deref(),
            Some("2026-11-01")
        );
        assert_eq!(
            next_night_at("02:30", change + 3 * 86400, &new_york).as_deref(),
            Some("2026-11-05")
        );
        assert!(next_night_at("2:30", early, &new_york).is_none());
        assert!(next_night_at("02:30", early, &|_| None).is_none());
        // Never on the weekly update night (2026-11-04 is a Wednesday).
        assert_eq!(past_update_night("2026-11-04", "Wed"), "2026-11-05");
        assert_eq!(past_update_night("2026-11-04", "Sat"), "2026-11-04");
        // The real clock: the day after today's local date, in the same form.
        let today = local_date(common::now() as libc::time_t).unwrap();
        assert_eq!(
            next_night("02:30").as_deref(),
            Some(
                today
                    .succ_opt()
                    .unwrap()
                    .format("%Y-%m-%d")
                    .to_string()
                    .as_str()
            )
        );
    }
    #[test]
    fn a_night_that_upgrades_neko_server_records_the_security_updates_not_installed() {
        let source = include_str!("maintenance.rs");
        let night = &source[source
            .find("let system = only.is_none() && release")
            .unwrap()..];
        let night = &night[..night.find("drop((_usb, _lock));").unwrap()];
        assert!(night.contains("crate::system_update::not_started("));
        assert!(night.contains("crate::system_update::Kind::Security"));
    }
    #[test]
    fn a_monthly_check_that_did_not_pass_says_the_system_updates_wait() {
        let source = include_str!("maintenance.rs");
        let run = &source[source.find("pub fn run(a: &Args, recover: bool)").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        // Cut off before it passed, failed before its report, started too late, or
        // failed: each records them.
        assert_eq!(run.matches("updates_wait();").count(), 4);
        assert!(run.contains("} else if cut_off {\n            updates_wait();"));
        assert!(run.contains("if result.is_err() || again {\n        updates_wait();"));
        // A check the night ran out on is tried again the next night: so are they, and they
        // are not started (and said to wait a month) tonight.
        assert!(run.contains("again = true;\n            return Ok(backup::Outcome {"));
        assert!(run.contains("if !again && crate::system_update::wanted("));
    }
}
/// Tests of the short helpers of `health` that need no Docker. `resume` and
/// `prune_monthly` are tested through themselves.
#[cfg(test)]
mod split_helpers {
    use super::*;

    #[test]
    fn an_app_not_ready_in_time_is_told_how_to_wait_longer() {
        assert_eq!(app_service("immich"), "immich-server");
        assert_eq!(app_service("jellyfin"), "jellyfin");
        let said = not_ready("jellyfin", 125, &Error::new("refused"), true).to_string();
        assert_eq!(
            said,
            "Jellyfin was not ready after 2 minutes (refused). If it was still updating its database, give it more time: raise \"health_wait_seconds\" under \"maintenance\" in my-config.json (up to 1800), then run setup again: sudo bash install.sh"
        );
        assert!(not_ready("navidrome", 60, &Error::new("x"), true)
            .to_string()
            .starts_with("Navidrome was not ready after 1 minute (x)."));
        // A container that stopped or kept restarting gets no advice to wait longer.
        assert_eq!(
            not_ready("qbittorrent", 300, &Error::new("refused"), false).to_string(),
            "qBittorrent was not ready after 5 minutes (refused). Its container stopped or kept restarting, so this version doesn't start on your server"
        );
    }
}
#[cfg(test)]
mod vpn_compose {
    use super::*;
    /// qBittorrent's project with the download VPN, as `docker compose config --format
    /// json` shows the file modules/media.py writes (compose/gluetun.yaml beside
    /// compose/qbittorrent.yaml).
    fn behind_vpn_model() -> Value {
        let file = |name: &str, target: &str| {
            json!({"type": "bind", "source": format!("/srv/n/secrets/download-vpn/{name}"),
                "target": target, "read_only": true, "bind": {"create_host_path": false}})
        };
        json!({
            "name": "neko-qbittorrent",
            "services": {
                "qbittorrent": {
                    "image": "lscr.io/linuxserver/qbittorrent:latest", "command": null, "entrypoint": null,
                    "restart": "unless-stopped", "network_mode": "service:gluetun",
                    "cap_drop": ["ALL"], "cap_add": ["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE", "FOWNER", "KILL"],
                    "security_opt": ["no-new-privileges:true"],
                    "depends_on": {"gluetun": {"condition": "service_started", "restart": true, "required": true}},
                    "environment": {"WEBUI_PORT": "8080"},
                    "volumes": [
                        {"type": "bind", "source": "/srv/n/appdata/qbittorrent", "target": "/config", "bind": {"create_host_path": true}},
                        {"type": "bind", "source": "/mnt/m/library/downloads", "target": "/data/downloads", "bind": {"create_host_path": false}},
                        {"type": "bind", "source": "/srv/n/library/downloads/music", "target": "/data/downloads/music", "bind": {"create_host_path": false}}
                    ]
                },
                "gluetun": {
                    "image": "qmcgaw/gluetun:v3.41.3", "command": null, "entrypoint": null,
                    "restart": "unless-stopped", "cap_add": ["NET_ADMIN"],
                    "devices": [{"source": "/dev/net/tun", "target": "/dev/net/tun", "permissions": "rwm"}],
                    "security_opt": ["no-new-privileges:true"],
                    "environment": {"VPN_SERVICE_PROVIDER": "custom", "VPN_TYPE": "openvpn"},
                    "networks": {"neko-media": {"aliases": ["qbittorrent"]}},
                    "ports": [
                        {"mode": "ingress", "host_ip": "127.0.0.1", "target": 8080, "published": "8080", "protocol": "tcp"},
                        {"mode": "ingress", "host_ip": "127.0.0.1", "target": 8000, "published": "8190", "protocol": "tcp"}
                    ],
                    "volumes": [
                        file("control.toml", "/gluetun/auth/config.toml"),
                        file("custom.ovpn", "/gluetun/custom.ovpn"),
                        file("openvpn_user", "/run/secrets/openvpn_user"),
                        file("openvpn_password", "/run/secrets/openvpn_password")
                    ]
                }
            },
            "networks": {"neko-media": {"name": "nekoserver-media", "ipam": {}, "external": true}}
        })
    }
    fn checked(model: &Value, name: &str) -> Result<()> {
        valid_model(
            model,
            name,
            Path::new("/srv/n"),
            Path::new("/mnt/m"),
            &Value::Null,
        )
    }

    #[test]
    fn qbittorrent_behind_the_download_vpn_passes_the_update_check() {
        assert!(checked(&behind_vpn_model(), "qbittorrent").is_ok());
        // And without it (its file as before: its own page and network).
        let mut plain = behind_vpn_model();
        let services = plain["services"].as_object_mut().unwrap();
        services.remove("gluetun");
        let q = services["qbittorrent"].as_object_mut().unwrap();
        q.remove("network_mode");
        q.remove("depends_on");
        q.insert("networks".into(), json!({"neko-media": null}));
        q.insert(
            "ports".into(),
            json!([{"host_ip": "127.0.0.1", "target": 8080, "published": "8080"}]),
        );
        assert!(checked(&plain, "qbittorrent").is_ok());
    }

    #[test]
    fn qbittorrent_behind_the_download_vpn_is_asked_at_the_vpns_port() {
        let model = behind_vpn_model();
        assert_eq!(
            publishing_service(&model, "qbittorrent", "qbittorrent"),
            "gluetun"
        );
        let mut plain = model.clone();
        plain["services"]["qbittorrent"]
            .as_object_mut()
            .unwrap()
            .remove("network_mode");
        assert_eq!(
            publishing_service(&plain, "qbittorrent", "qbittorrent"),
            "qbittorrent"
        );
        assert_eq!(
            publishing_service(&model, "immich", "immich-server"),
            "immich-server"
        );
    }

    #[test]
    fn the_vpns_rights_are_allowed_to_gluetun_beside_qbittorrent_only() {
        let refused = |change: &dyn Fn(&mut Value)| {
            let mut m = behind_vpn_model();
            change(&mut m);
            checked(&m, "qbittorrent").is_err()
        };
        fn g(m: &mut Value) -> &mut Value {
            &mut m["services"]["gluetun"]
        }
        // More rights than the VPN needs.
        assert!(refused(
            &|m| g(m)["cap_add"] = json!(["NET_ADMIN", "SYS_ADMIN"])
        ));
        assert!(refused(&|m| g(m)["cap_add"] = json!(["NET_RAW"])));
        assert!(refused(&|m| g(m)["privileged"] = json!(true)));
        assert!(refused(&|m| g(m)["devices"] = json!(["/dev/sda:/dev/sda"])));
        assert!(refused(
            &|m| g(m)["devices"] = json!(["/dev/net/tun:/dev/other"])
        ));
        assert!(refused(&|m| g(m)["network_mode"] = json!("host")));
        // Another name on the apps' network, or another alias.
        assert!(refused(&|m| {
            g(m)["networks"] = json!({"neko-media": {"aliases": ["sonarr"]}})
        }));
        assert!(refused(&|m| {
            g(m)["networks"] =
                json!({"neko-media": {"aliases": ["qbittorrent"], "ipv4_address": "172.18.0.9"}})
        }));
        // A port beyond this PC, or another folder (writable, or not the VPN's own).
        assert!(refused(&|m| g(m)["ports"][0]["host_ip"] = json!("0.0.0.0")));
        assert!(refused(&|m| g(m)["volumes"][1]["read_only"] = json!(false)));
        assert!(refused(&|m| {
            g(m)["volumes"][1]["source"] = json!("/srv/n/secrets/accounts/vault.json")
        }));
        assert!(refused(&|m| {
            g(m)["volumes"][1]["source"] = json!("/srv/n/appdata/qbittorrent")
        }));
        // qBittorrent in another network than gluetun's, or publishing a port of its own there.
        assert!(refused(&|m| {
            m["services"]["qbittorrent"]["network_mode"] = json!("host")
        }));
        assert!(refused(&|m| {
            m["services"]["qbittorrent"]["ports"] =
                json!([{"host_ip": "127.0.0.1", "target": 8080, "published": "8080"}])
        }));
        // gluetun alone, with qBittorrent on its own network: nothing to send through it.
        assert!(refused(&|m| {
            let q = m["services"]["qbittorrent"].as_object_mut().unwrap();
            q.remove("network_mode");
            q.insert("networks".into(), json!({"neko-media": null}));
        }));
        // A third service.
        assert!(refused(&|m| {
            m["services"]["extra"] = json!({"image": "x"});
        }));
    }

    #[test]
    fn no_other_app_or_service_gets_the_vpns_rights() {
        let gluetun = behind_vpn_model()["services"]["gluetun"].clone();
        let port = json!([{"host_ip": "127.0.0.1", "target": 8096, "published": "8096"}]);
        // Jellyfin (or any other app) asking for NET_ADMIN, the tunnel or the alias.
        for (key, value) in [
            ("cap_add", json!(["NET_ADMIN"])),
            ("devices", json!(["/dev/net/tun:/dev/net/tun"])),
            (
                "networks",
                json!({"neko-media": {"aliases": ["qbittorrent"]}}),
            ),
            ("network_mode", json!("service:gluetun")),
        ] {
            let mut m = json!({"services": {"jellyfin": {"image": "x", "ports": port.clone()}},
                "networks": {"neko-media": {"name": "nekoserver-media", "ipam": {}, "external": true}}});
            m["services"]["jellyfin"][key] = value;
            assert!(checked(&m, "jellyfin").is_err(), "{key}");
        }
        // A gluetun service in another app's project.
        for app in ["sonarr", "prowlarr", "jellyfin"] {
            let mut m = json!({"services": {app: {"image": "x", "ports": port.clone()}},
                "networks": {"neko-media": {"name": "nekoserver-media", "ipam": {}, "external": true}}});
            m["services"]["gluetun"] = gluetun.clone();
            assert!(checked(&m, app).is_err(), "{app}");
        }
        // Another service of qBittorrent's project named otherwise, with gluetun's rights.
        let mut m = behind_vpn_model();
        let renamed = m["services"]["gluetun"].clone();
        m["services"].as_object_mut().unwrap().remove("gluetun");
        m["services"]["vpn"] = renamed;
        m["services"]["qbittorrent"]["network_mode"] = json!("service:vpn");
        assert!(checked(&m, "qbittorrent").is_err());
    }

    /// qBittorrent's music downloads are bound inside its downloads, which the snapshot
    /// does not hold: the empty read-only stand-in must already have the inner folder, or
    /// Docker fails to make it ("read-only file system") and qBittorrent never starts.
    #[test]
    fn a_bind_inside_an_empty_stand_in_has_its_folder_made() {
        let stage =
            crate::testkit::temp_dir().join(format!("neko-nested-stage-{}", std::process::id()));
        let _ = fs::remove_dir_all(&stage);
        let model = json!({"services": {"qbittorrent": {"image": "q", "volumes": [
            {"type": "bind", "source": "/mnt/m/library/downloads", "target": "/data/downloads"},
            {"type": "bind", "source": "/srv/n/library/downloads/music", "target": "/data/downloads/music"}]}}});
        let clone =
            restored_model(&model, &stage, Path::new("/srv/n"), Path::new("/mnt/m")).unwrap();
        let outer = &clone["services"]["qbittorrent"]["volumes"][0];
        assert_eq!(outer["read_only"], json!(true));
        assert!(stage.join("media/library/downloads/music").is_dir());
        let _ = fs::remove_dir_all(&stage);
    }

    /// A restore test Docker cannot start says what failed, from the end of Docker's
    /// long line, and a failed run keeps what it left out of the snapshot: seen on the
    /// test VM as a reason cut off before it named the app or the folder.
    #[test]
    fn a_failed_restore_test_says_what_failed_and_what_was_left_out() {
        let docker = "Error response from daemon: failed to create task for container: failed to create shim task: OCI runtime create failed: runc create failed: unable to start container process: error during container init: error mounting \"/mnt/m/backups/monthly/1-2/restore-test/data/library/downloads/music\" to rootfs at \"/data/downloads/music\": mkdirat /var/lib/docker/overlay2/0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef/merged/data/downloads/music: read-only file system: unknown";
        let script = format!("echo '{}' >&2; exit 1", docker.replace('\'', ""));
        let refused = docker_refused(super::checked(&["sh", "-c", &script], 10).unwrap_err());
        let said = format!("qbittorrent's restore test failed: {refused}");
        assert!(
            said.ends_with("/data/downloads/music: read-only file system: unknown)"),
            "{said}"
        );
        assert_eq!(
            common::sanitize(&said),
            said,
            "{} characters",
            said.chars().count()
        );
        let notes =
            json!(["left out of the monthly snapshot: The app prowlarr is not running as set up"]);
        let reason = with_notes(&Error::new(&said), &notes).to_string();
        assert!(
            reason.starts_with("qbittorrent's restore test failed: Docker couldn't start it (…")
        );
        assert!(reason.ends_with(
            ". left out of the monthly snapshot: The app prowlarr is not running as set up"
        ));
        assert_eq!(with_notes(&Error::new("x"), &Value::Null).to_string(), "x");
        // Docker stopped at its time limit leaves an earlier command's error output.
        let said = "docker compose up took longer than 30 minutes, NekoServer's time limit for it, so it was stopped";
        assert_eq!(docker_refused(Error::new(said)).to_string(), said);
    }

    #[test]
    fn the_restore_test_runs_prowlarr_without_byparr() {
        let model = json!({"services": {
            "prowlarr": {"image": "p", "networks": ["neko-media", "byparr"]},
            "byparr": {"image": "b", "networks": ["byparr", "byparr-internet"]}}});
        let stage =
            crate::testkit::temp_dir().join(format!("neko-byparr-stage-{}", std::process::id()));
        let clone =
            restored_model(&model, &stage, Path::new("/srv/n"), Path::new("/mnt/m")).unwrap();
        let services = clone["services"].as_object().unwrap();
        assert_eq!(services.keys().collect::<Vec<_>>(), ["prowlarr"]);
        assert_eq!(services["prowlarr"]["networks"], json!(["restore"]));
    }

    #[test]
    fn the_restore_test_runs_qbittorrent_without_the_vpn() {
        let model = behind_vpn_model();
        let stage =
            crate::testkit::temp_dir().join(format!("neko-vpn-stage-{}", std::process::id()));
        let _ = fs::remove_dir_all(&stage);
        let clone =
            restored_model(&model, &stage, Path::new("/srv/n"), Path::new("/mnt/m")).unwrap();
        let services = clone["services"].as_object().unwrap();
        assert_eq!(services.keys().collect::<Vec<_>>(), ["qbittorrent"]);
        let q = &services["qbittorrent"];
        assert!(q.get("network_mode").is_none());
        assert_eq!(q["networks"], json!(["restore"]));
        assert!(q["depends_on"].as_object().is_none_or(|d| d.is_empty()));
        let _ = fs::remove_dir_all(&stage);
    }
}
/// The stop before a snapshot, with a stand-in for Docker.
#[cfg(test)]
mod stop_tests {
    use super::*;
    use crate::clean_stop::fake::*;

    fn row(app: &str, service: &str) -> Value {
        json!({"id": service, "project": format!("neko-{app}"), "service": service})
    }
    /// The monthly check is made after one forced stop of a media app: qBittorrent gets its
    /// second try while the VPN's container, its network, still runs.
    #[test]
    fn a_media_app_ended_by_force_once_does_not_fail_the_snapshot() {
        let rows = [
            row("immich", "database"),
            row("qbittorrent", "gluetun"),
            row("qbittorrent", "qbittorrent"),
            row("immich", "immich-server"),
        ];
        let docker = FakeDocker::ending(&[("qbittorrent", &[killed()])]);
        stop_with(&docker, &rows).unwrap();
        assert_eq!(
            docker.asked(),
            [
                "stop qbittorrent",
                "start qbittorrent",
                "wait for qbittorrent",
                "note",
                "stop qbittorrent",
                "stop gluetun",
                "stop immich-server",
                "stop database"
            ]
        );
    }
    #[test]
    fn a_snapshot_is_never_made_of_an_app_that_did_not_stop_cleanly() {
        let rows = [row("bazarr", "bazarr"), row("immich", "database")];
        let said = |id: &str, endings: &[Value]| {
            let docker = FakeDocker::ending(&[(id, endings)]);
            let error = stop_with(&docker, &rows).unwrap_err().to_string();
            (error, docker.asked())
        };
        let (error, _) = said("bazarr", &[killed(), killed()]);
        assert!(
            error.starts_with("Bazarr did not shut down cleanly (bazarr). It was ended by force, also on a second try (exit code 137)."),
            "{error}"
        );
        let (error, asked) = said("bazarr", &[out_of_memory()]);
        assert!(error.contains("(bazarr). It ran out of memory."), "{error}");
        assert_eq!(asked, ["stop bazarr"]);
        // A database is not started a second time: the apps that use it are stopped.
        let (error, asked) = said("database", &[killed()]);
        assert!(
            error.starts_with("Immich did not shut down cleanly (database). It was ended by force (exit code 137)."),
            "{error}"
        );
        assert_eq!(asked, ["stop bazarr", "stop database"]);
    }
}
