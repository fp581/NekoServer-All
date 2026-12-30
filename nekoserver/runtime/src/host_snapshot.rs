//! Private host/user snapshots. Links are stored as inert text, never followed.
use crate::{
    app_snapshot, backup,
    common::{self, Error, ErrorKind, Result},
    origin,
    words::{counted, filled, listed, listed_first, Forms, How, Technical},
    Args, VERSION,
};
use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
};
pub(crate) static JOURNAL: std::sync::LazyLock<&str> =
    std::sync::LazyLock::new(|| crate::common::journal("host"));
const LOCK: &str = "/run/nekoserver-host-snapshot.lock";
fn command(args: &[&str]) -> Result<String> {
    let (code, text) = common::command(args, 90)?;
    if code != 0 {
        return Err(Error::new(
            "A system command of the server settings backup failed",
        ));
    }
    Ok(text.trim().into())
}
/// Samba's service: `smb.service` on Arch, `smbd.service` on Debian and Ubuntu.
pub(crate) const SAMBA_UNITS: [&str; 2] = ["smb.service", "smbd.service"];
/// Said when setup's settings for this backup cannot be used.
const SETTINGS_DAMAGED: &str =
    "The saved settings of the server settings backup are damaged. Run setup again: sudo bash install.sh";
/// The installed Samba unit ("" when Samba is absent) and whether it runs.
fn samba_state() -> Result<(&'static str, String)> {
    let text = command(&[
        "systemctl",
        "show",
        SAMBA_UNITS[0],
        SAMBA_UNITS[1],
        "--property=Id,LoadState,ActiveState",
    ])?;
    parse_samba(&text)
}
fn parse_samba(text: &str) -> Result<(&'static str, String)> {
    for block in text.split("\n\n") {
        let fields = block
            .lines()
            .filter_map(|s| s.split_once('='))
            .collect::<std::collections::BTreeMap<_, _>>();
        let Some(unit) = SAMBA_UNITS.iter().find(|u| fields.get("Id") == Some(u)) else {
            continue;
        };
        if fields.get("LoadState") != Some(&"loaded") {
            continue;
        }
        return match fields.get("ActiveState").copied() {
            Some("active") => Ok((unit, "active".into())),
            Some("inactive" | "failed") => Ok((unit, "inactive".into())),
            _ => Err(Error::new("Samba, which runs the shared folders, was starting or stopping, so NekoServer couldn't tell whether it runs")),
        };
    }
    Ok(("", "absent".into()))
}
fn resume() -> Result<()> {
    let path = Path::new(*JOURNAL);
    if !path.exists() {
        return Ok(());
    }
    let row = common::json(path, 64000);
    if row["format"] != "neko-host-resume-v1" || !row["smb_was_active"].is_boolean() {
        return Err(Error::new(
            "NekoServer's record of what to start again after the server settings backup is damaged",
        ));
    }
    if row["smb_was_active"] == true {
        let (unit, _) = samba_state()?;
        if unit.is_empty() {
            return Err(Error::new("Samba, which runs the shared folders, did not start again after the server settings backup"));
        }
        command(&["systemctl", "start", unit])?;
        if samba_state()?.1 != "active" {
            return Err(Error::new("Samba, which runs the shared folders, did not start again after the server settings backup"));
        }
    }
    backup::finish_journal(path)
}
pub fn resume_command(a: &Args) -> Result<()> {
    let job = backup::open_job(a, 128000)?;
    let report = job.data.join("reports/jobs/host.json");
    // Nothing to finish (the usual case: right after a backup that ended well, and at
    // every boot): no lock is waited for, so this never waits on another job.
    if !backup::needs_resume(Path::new(*JOURNAL), &report) {
        return Ok(());
    }
    // Another resume may be at work (the one run as the cut-off job stopped): wait for
    // it rather than fail. The service allows for the 3-hour wait for the recovery lock
    // below (neko_common.RESUME_TIMEOUT).
    let _lock = common::lock_wait(Path::new(LOCK), std::time::Duration::from_secs(4 * 60))?;
    let _recovery = backup::coordinate(&job.cfgpath, &job.data, &job.media)?;
    resume()?;
    backup::mark_interrupted(&report, backup::INTERRUPTED)
}
fn probe_absent(args: &[&str]) -> Result<()> {
    let (code, found) = common::command(args, 15)?;
    if code != 1 {
        // The name of what is running, so the reason can be seen (Debian's samba package
        // starts winbind, say); pgrep -a would give the command line, pgrep alone the pid.
        let names = found
            .split_whitespace()
            .filter(|w| w.parse::<u32>().is_err())
            .collect::<Vec<_>>()
            .join(" ");
        return Err(Error::new(&filled(
            "A Samba program that NekoServer doesn't manage is running ({programs}). The server settings backup works only with NekoServer's own Samba. Stop that program and switch it off, then run setup again. To stop it: sudo systemctl disable --now winbind nmbd",
            &[
                ("programs", &Technical(if names.is_empty() { args.last().copied().unwrap_or("?") } else { &names })),
            ],
        )));
    }
    Ok(())
}
/// Steam (or a game it started through Wine) is running for the Steam user. Its files
/// change while it runs, so they are only copied while it is closed.
fn steam_open(cfg: &Value) -> Result<bool> {
    let Some(uid) = cfg["host_backup"]["steam_uid"].as_u64() else {
        return Ok(false);
    };
    if !(1000..=u32::MAX as u64 - 1).contains(&uid) {
        return Err(Error::new("The Linux user for Steam in your settings is not valid (\"steam_uid\" under \"host_backup\"). Run setup again: sudo bash install.sh"));
    }
    let (code, _) = common::command(
        &[
            "pgrep",
            "-u",
            &uid.to_string(),
            "-f",
            "(^|/)(steam|steamwebhelper|wineserver|wine64|wine)( |$)",
        ],
        15,
    )?;
    match code {
        0 => Ok(true),
        1 => Ok(false),
        _ => Err(Error::new("NekoServer couldn't tell whether Steam is open")),
    }
}
/// Steam's files are in this snapshot: Steam must still be closed.
fn steam_still_closed(cfg: &Value, steam_included: bool) -> Result<()> {
    if steam_included && steam_open(cfg)? {
        return Err(Error::new(
            "Steam was started while the server settings backup was running",
        ));
    }
    Ok(())
}
/// The newest snapshot that left nothing out (so it holds Steam's files): kept while
/// later runs, made with Steam open, don't have them. The snapshots as the pruning sees
/// them (common::complete_snapshots: this user's private ones, in age order), so one
/// dated in the future, made while the clock was wrong, counts as the oldest and never
/// takes the place of the real newest complete one.
fn newest_complete(root: &Path) -> Option<String> {
    common::complete_snapshots(root)
        .ok()?
        .into_iter()
        .rev()
        .map(|(_, name)| name)
        .find(|name| {
            let manifest = common::json(&root.join(name).join("manifest.json"), 64_000_000);
            manifest["format"] == "neko-host-snapshot-v1"
                && manifest["left_out"].as_array().is_none_or(Vec::is_empty)
        })
}
/// What the dashboard and the job report say when Steam's files were left out.
const STEAM_LEFT_OUT: &str = "Steam was open, so its settings and saves were not backed up this time. Everything else was backed up. They are backed up on a night when Steam is closed. NekoServer doesn't close Steam for you";
/// What they say when Steam's folders and the other settings together hold more than one
/// snapshot holds, and Steam's are the bigger part.
const STEAM_TOO_BIG: &str = "Steam's settings and saves were not backed up, because Steam's game folders hold too many files (Steam keeps a Windows folder for each Proton game). Everything else was backed up. Uninstall games you no longer play, or add the save folders you want to keep to \"extra_paths\" under \"host_backup\" in my-config.json";
/// What they say when the other folders (mostly "extra_paths") are the bigger part.
const EXTRAS_TOO_BIG: &str = "Steam's settings and saves were not backed up, because the extra folders in the server settings backup hold too many files. Everything else was backed up. Take very big folders out of \"extra_paths\" under \"host_backup\" in my-config.json";
/// Most files, folders and links one snapshot holds (snapshot_restore.py refuses more);
/// small in tests, so a test can pass it.
const MOST_ENTRIES: usize = if cfg!(test) { 100 } else { 200000 };
const TOO_MANY: &str = "The folders of the server settings backup hold more files than one backup can hold. Take very big folders out of \"extra_paths\" under \"host_backup\" in my-config.json";
/// Why Steam's sources are left out tonight, if they are. Too many files comes first,
/// because it holds on the nights Steam is closed as well; it blames whichever part,
/// Steam's or the rest, holds more files.
fn steam_left_out(all: &[Source], steam_open: bool) -> Option<&'static str> {
    let entries = |steam: bool| {
        let part: Vec<Source> = all.iter().filter(|s| s.3 == steam).cloned().collect();
        inventory(&part).map_or(usize::MAX, |i| i.0.len())
    };
    if all.iter().any(|s| s.3) && inventory(all).is_err_and(|e| e.is(ErrorKind::TooMany)) {
        Some(if entries(true) >= entries(false) {
            STEAM_TOO_BIG
        } else {
            EXTRAS_TOO_BIG
        })
    } else if steam_open {
        Some(STEAM_LEFT_OUT)
    } else {
        None
    }
}
/// The sources to copy now: Steam's are left out (`leave_steam`) while Steam is open
/// (never closed for you: the PC may be streaming a game) or too big for one snapshot, so
/// Samba and the other settings are still saved.
fn copied_now(selected: &[Source], leave_steam: bool) -> (Vec<Source>, Vec<String>) {
    let left_out = selected
        .iter()
        .filter(|s| leave_steam && s.3)
        .map(|s| s.0.clone())
        .collect();
    let now = selected
        .iter()
        .filter(|s| !(leave_steam && s.3))
        .cloned()
        .collect();
    (now, left_out)
}
/// Never copied: the home certificate authority's private keys, which every device that
/// installed its certificate trusts for any website (Caddy makes a new authority when
/// it is missing), and the dashboard PIN's hash (setup asks for a PIN when there is
/// none). A drive taken away then holds neither.
const NEVER_KEPT: [&str; 2] = ["caddy-state/caddy/pki", "etc/nekoserver-control/pin.json"];
/// Sockets, FIFOs, devices and nested filesystems are skipped and listed rather than
/// failing the backup; hard-linked files are copied as independent files. Python's
/// __pycache__ folders are left out: Python rebuilds them, and a program's first run
/// writes them into a release folder at any moment, also while it is being copied.
fn walk(
    source: &Path,
    relative: &Path,
    device: u64,
    out: &mut Vec<Value>,
    skipped: &mut Vec<Value>,
) -> Result<()> {
    if relative.file_name() == Some("__pycache__".as_ref())
        || NEVER_KEPT.iter().any(|tail| source.ends_with(tail))
    {
        return Ok(());
    }
    common::safe(
        source
            .parent()
            .ok_or_else(|| Error::new(SETTINGS_DAMAGED))?,
    )?;
    let m = fs::symlink_metadata(source)?;
    let reason = if m.dev() != device && !m.file_type().is_symlink() {
        Some("nested filesystem")
    } else if !(m.is_dir() || m.is_file() || m.file_type().is_symlink()) {
        Some("special file")
    } else {
        None
    };
    if let Some(reason) = reason {
        if relative.components().count() <= 1 {
            return Err(Error::new(
                "A folder or file of the server settings backup is not a normal one, so the backup can't copy it",
            ));
        }
        skipped.push(json!({"path":relative.to_str().unwrap_or("?"),"reason":reason}));
        return Ok(());
    }
    if m.is_file() && m.mode() & 0o6000 != 0 {
        return Err(Error::new("A file in the server settings backup has special rights (setuid or setgid), so the backup doesn't copy it"));
    }
    let kind = if m.is_dir() {
        "directory"
    } else if m.is_file() {
        "file"
    } else {
        "symlink"
    };
    let mut row = json!({"path":relative.to_str().ok_or_else(||Error::new("Non-UTF8 path"))?,"kind":kind,"mode":m.mode()&0o7777,"uid":m.uid(),"gid":m.gid(),"size":if m.is_file(){m.len()}else{0},"mtime":m.mtime(),"mtime_nsec":m.mtime_nsec()});
    if kind == "symlink" {
        row["link_target"] = json!(fs::read_link(source)?
            .to_str()
            .ok_or_else(|| Error::new("Non-UTF8 link"))?);
    }
    out.push(row);
    if out.len() > MOST_ENTRIES {
        return Err(Error::of(ErrorKind::TooMany, TOO_MANY));
    }
    if m.is_dir() {
        let mut children = fs::read_dir(source)?.collect::<std::io::Result<Vec<_>>>()?;
        children.sort_by_key(fs::DirEntry::file_name);
        for child in children {
            walk(
                &child.path(),
                &relative.join(child.file_name()),
                device,
                out,
                skipped,
            )?;
        }
    }
    Ok(())
}
/// (id, path, optional, Steam's own)
type Source = (String, PathBuf, bool, bool);
fn sources(cfg: &Value, media: &Path) -> Result<Vec<Source>> {
    let rows = cfg["host_backup"]["sources"]
        .as_array()
        .ok_or_else(|| Error::new(SETTINGS_DAMAGED))?;
    // Well above what setup lists: every nekoserver-* unit is a source of its own (about 50
    // on a full server), and "extra_paths" adds up to 32.
    if rows.is_empty() || rows.len() > 400 {
        return Err(Error::new(SETTINGS_DAMAGED));
    }
    let mut out = vec![];
    for row in rows {
        let id = row["id"].as_str().unwrap_or("");
        if id.is_empty()
            || !id.bytes().all(|b| b.is_ascii_alphanumeric())
            || out.iter().any(|s: &Source| s.0 == id)
        {
            return Err(Error::new(SETTINGS_DAMAGED));
        }
        // The source itself may be a link (Debian's /etc/vconsole.conf and
        // /etc/default/locale are): it is kept as a link, like a link inside a source.
        // Its parents must not be links, and the path must not climb.
        let source = Path::new(row["path"].as_str().unwrap_or("")).to_path_buf();
        common::safe(
            source
                .parent()
                .ok_or_else(|| Error::new(SETTINGS_DAMAGED))?,
        )?;
        if source
            .components()
            .any(|c| matches!(c, std::path::Component::ParentDir))
        {
            return Err(Error::new(SETTINGS_DAMAGED));
        }
        let backup = media.join("backups");
        if !source.is_absolute()
            || source == Path::new("/")
            || source.starts_with(&backup)
            || backup.starts_with(&source)
        {
            return Err(Error::new("A folder of the server settings backup is not a full path, or holds the backups themselves. Check \"extra_paths\" under \"host_backup\" in my-config.json"));
        }
        let optional = row["optional"]
            .as_bool()
            .ok_or_else(|| Error::new(SETTINGS_DAMAGED))?;
        let steam = row["steam"].as_bool().unwrap_or(false);
        out.push((id.to_string(), source, optional, steam));
    }
    // Setup lists the Proton folders of every Steam folder in the home. Only the one
    // signed in to last holds the current saves, and together they can pass the file
    // limit, so the others are left out; it is chosen each night, as Steam may change.
    let proton = |s: &Source| s.3 && s.1.ends_with("steamapps/compatdata");
    let signed_in = |s: &Source| {
        let steam = s.1.parent().and_then(Path::parent)?;
        let login = fs::metadata(steam.join("config/loginusers.vdf"));
        login.and_then(|m| m.modified()).ok()
    };
    let in_use = out
        .iter()
        .filter(|s| proton(s))
        .max_by_key(|s| signed_in(s));
    let in_use = in_use.map(|s| s.0.clone());
    out.retain(|s| !proton(s) || Some(&s.0) == in_use.as_ref());
    Ok(out)
}
type Inventory = (Vec<Value>, Vec<String>, Vec<Value>);
/// The files that differ between two inventories (added, gone or changed), as the paths
/// they are copied from, so a run that something wrote into says what it was.
fn changed_paths(before: &[Value], after: &[Value], selected: &[Source]) -> Vec<String> {
    let index = |rows: &[Value]| -> std::collections::BTreeMap<String, Value> {
        rows.iter()
            .map(|r| (r["path"].as_str().unwrap_or("").to_string(), r.clone()))
            .collect()
    };
    let (old, new) = (index(before), index(after));
    let mut changed: Vec<String> = old
        .keys()
        .chain(new.keys())
        .filter(|path| old.get(*path) != new.get(*path))
        .map(|path| {
            let rel = Path::new(path);
            selected
                .iter()
                .find(|s| rel.starts_with(&s.0))
                .map(|(id, source, _, _)| {
                    let suffix = rel.strip_prefix(id).unwrap_or(rel);
                    if suffix.as_os_str().is_empty() {
                        source.display().to_string()
                    } else {
                        source.join(suffix).display().to_string()
                    }
                })
                .unwrap_or_else(|| path.clone())
        })
        .collect();
    changed.sort();
    changed.dedup();
    // Said in the run's reason: a name with a line break kept whole (common::printable).
    changed.iter().map(|path| common::printable(path)).collect()
}
fn inventory(selected: &[Source]) -> Result<Inventory> {
    let mut files = vec![];
    let mut missing = vec![];
    let mut skipped = vec![];
    for (id, source, optional, _) in selected {
        match fs::symlink_metadata(source) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound && *optional => {
                missing.push(id.clone());
                continue;
            }
            Err(e) => return Err(e.into()),
            Ok(m) => walk(source, Path::new(id), m.dev(), &mut files, &mut skipped)?,
        }
    }
    if files.is_empty() {
        return Err(Error::new(
            "The server settings backup found none of its folders and files",
        ));
    }
    Ok((files, missing, skipped))
}
/// The settings backup's message when the drive the backups are on (`drive`,
/// backup::backups_drive) is too full: what is free and what is needed, in the GB of the
/// `host_backup.minimum_free_gb` setting.
fn short_of_space(drive: &str, have: u128, needed: u128, reserve: u64) -> String {
    let gb = |b: u128| {
        let g = b as f64 / (1u64 << 30) as f64;
        if g < 10.0 {
            format!("{g:.1}")
        } else {
            format!("{g:.0}")
        }
    };
    filled(
        "The {drive} is too full for the nightly server settings backup. It has {free} GB free, and about {needed} GB is needed for the settings files, plus {reserve} GB that always stays free (\"minimum_free_gb\" under \"host_backup\"). Free up space there",
        &[
            ("drive", &drive),
            ("free", &gb(have)),
            ("needed", &gb(needed)),
            ("reserve", &(reserve >> 30)),
        ],
    )
}
/// The journal's line for a snapshot that was written, so a successful night says more
/// than systemd's "Finished".
fn written(name: &str, files: &[Value], root: &Path, left_out: &[String]) -> String {
    let copied = files.iter().filter(|r| r["kind"] != "directory");
    let (count, bytes) = copied.fold((0u64, 0u64), |(n, b), r| {
        (n + 1, b.saturating_add(r["size"].as_u64().unwrap_or(0)))
    });
    let forms = if left_out.is_empty() {
        Forms::new(
            "Server settings backup {name} was saved in {root}: {count} file, {size} MB. Each copy's checksum was noted.",
            "Server settings backup {name} was saved in {root}: {count} files, {size} MB. Each copy's checksum was noted.",
        )
    } else {
        Forms::new(
            "Server settings backup {name} was saved in {root}: {count} file, {size} MB. Each copy's checksum was noted. Left out of Steam's files: {left_out}",
            "Server settings backup {name} was saved in {root}: {count} files, {size} MB. Each copy's checksum was noted. Left out of Steam's files: {left_out}",
        )
    };
    counted(
        count,
        &forms,
        &[
            ("name", &name),
            ("root", &Technical(root.display())),
            ("size", &format!("{:.1}", bytes as f64 / 1_000_000.0)),
            ("left_out", &listed(left_out, How::And)),
        ],
    )
}
pub fn run(a: &Args) -> Result<()> {
    // This PC's own settings: of the Extra drives, only the one the backups are on stops it.
    backup::reads_only(&["backups"]);
    let job = backup::recorded(a, "host", backup::open_job(a, 128000))?;
    let selected = sources(&job.cfg, &job.media)?;
    let _lock = common::lock(Path::new(LOCK))?;
    let coordinated = backup::coordinate(&job.cfgpath, &job.data, &job.media);
    let _recovery = backup::recorded(a, "host", coordinated)?;
    // Not held back by an unfinished monthly update: it never rolls these settings
    // back, so they are saved as they are. A Samba that a cut-off run left stopped and
    // that does not start is the night's reason in the report.
    backup::execute_with(Some(&job.data), "host", &job.cfgpath, || {
        // The list of app passwords too, on every server, with or without a USB backup drive:
        // a password changed since the last setup run is in the next Family Nest backup.
        let list = backup::refresh_password_list(&job.data, &job.media);
        let problem = list.err().map(|e| password_list_problem(&e));
        resume()?;
        let night = snapshot(&job.cfgpath, &job.cfg, &job.data, &job.media, &selected)?;
        Ok(with_password_list(night, problem))
    })
}
/// What a list of app passwords that could not be brought up to date is said as, in the
/// journal at once (the snapshot after it may fail) and in the night's report.
fn password_list_problem(error: &Error) -> String {
    let said = filled(
        "The encrypted list of app passwords on the media drive could not be brought up to date: {error}",
        &[("error", error)],
    );
    println!("{said}");
    said
}
/// The night's result, "done in part" also for a password list with a `problem`: under the
/// report's key for it (backup::INCOMPLETE_PARTS), beside Steam's files left out.
fn with_password_list(night: backup::Outcome, problem: Option<String>) -> backup::Outcome {
    let Some(problem) = problem else {
        return night;
    };
    let mut missing = night.partial.unwrap_or_else(|| json!({}));
    missing["passwords"] = json!(problem);
    backup::Outcome {
        partial: Some(missing),
    }
}
/// The Samba server setup manages, checked before its files are copied: (whether it is
/// running, its unit). A standalone Samba server only (not AD/DC or winbind), with
/// NekoServer's own settings and its databases in their usual places.
fn managed_samba() -> Result<(bool, &'static str)> {
    probe_absent(&["pgrep", "-x", "winbindd|nmbd|samba"])?;
    let (unit, state) = samba_state()?;
    if state == "absent" {
        return Ok((false, unit));
    }
    // Installed but never set up: a server with nothing to share (no media apps) gets no
    // smb.conf from setup, and every host snapshot failed on "smb.conf is missing" (the
    // 2.0.0-rc.1 VMs). Not running and not set up: no Samba of NekoServer's to keep.
    let main = Path::new("/etc/samba/smb.conf");
    if never_set_up(&state, main.exists()) {
        return Ok((false, unit));
    }
    if common::bytes(main, 64000)? != b"[global]\n   include = /etc/samba/nekoserver.conf\n" {
        return Err(Error::new("Samba's settings file (/etc/samba/smb.conf) was changed outside NekoServer, so the server settings backup leaves Samba alone"));
    }
    for parameter in ["state directory", "private dir"] {
        let value = command(&["testparm", "-s", &format!("--parameter-name={parameter}")])?;
        let path = common::safe(Path::new(&value))?;
        if !path.starts_with("/etc/samba") && !path.starts_with("/var/lib/samba") {
            return Err(Error::new(
                "Samba keeps its accounts in a folder that the server settings backup doesn't include",
            ));
        }
    }
    if command(&["testparm", "-s", "--parameter-name=passdb backend"])? != "tdbsam" {
        return Err(Error::new(
            "Samba stores its passwords in a way that the server settings backup doesn't support",
        ));
    }
    Ok((state == "active", unit))
}
/// Samba installed but never set up by NekoServer: no smb.conf, and not running.
fn never_set_up(state: &str, settings_there: bool) -> bool {
    !settings_there && state != "active"
}
/// Room on the drive the backups are on for every file and the reserve setup chose.
fn room_for(cfg: &Value, root: &Path, files: &[Value]) -> Result<()> {
    let total = files.iter().try_fold(0u64, |n, r| {
        n.checked_add(r["size"].as_u64().unwrap_or(0))
            .ok_or_else(|| Error::new("The server settings backup is too large"))
    })?;
    let reserve = cfg["host_backup"]["minimum_free_bytes"]
        .as_u64()
        .ok_or_else(|| Error::new(SETTINGS_DAMAGED))?;
    if !(1024 * 1024 * 1024..=1024 * 1024 * 1024 * 1024).contains(&reserve) {
        return Err(Error::new(SETTINGS_DAMAGED));
    }
    let have = common::free_bytes(root)?;
    let needed = total as u128 + reserve as u128;
    if have < needed {
        let drive = backup::backups_drive(cfg);
        return Err(Error::new(&short_of_space(&drive, have, needed, reserve)));
    }
    Ok(())
}
/// Every listed file copied into the snapshot's payload, with its checksum recorded (a
/// link as a small file of its target, a folder made).
fn copy_files(files: &mut [Value], selected: &[Source], payload: &Path) -> Result<()> {
    for row in files {
        let rel = Path::new(row["path"].as_str().unwrap());
        let (id, source, _, _) = selected.iter().find(|s| rel.starts_with(&s.0)).unwrap();
        let suffix = rel.strip_prefix(id).unwrap();
        let original = if suffix.as_os_str().is_empty() {
            source.clone()
        } else {
            source.join(suffix)
        };
        let target = payload.join(rel);
        common::directory(target.parent().unwrap(), 0o700)?;
        if row["kind"] == "directory" {
            common::directory(&target, 0o700)?;
        } else if row["kind"] == "symlink" {
            common::atomic(
                &target,
                row["link_target"].as_str().unwrap().as_bytes(),
                0o600,
            )?;
            row["size"] = json!(fs::metadata(&target)?.len());
            row["sha256"] = json!(common::digest(&target)?);
        } else {
            row["sha256"] = json!(app_snapshot::copy_file(&original, &target)?);
        }
    }
    Ok(())
}
/// The sources listed again after the copy: the same files, else the run is not kept
/// and the error names what changed.
fn unchanged_while_copied(files: &[Value], missing: &[String], selected: &[Source]) -> Result<()> {
    let (after, after_missing, _) = inventory(selected)?;
    // The checksums and the links' sizes come from the copy, so they are left out; so are
    // a folder's times, which change with any entry added or removed, compared on its own.
    let plain = |rows: &[Value]| -> Vec<Value> {
        let mut rows = rows.to_vec();
        for row in &mut rows {
            let kind = row["kind"].clone();
            let fields = row.as_object_mut().unwrap();
            fields.remove("sha256");
            if kind == "symlink" {
                fields.insert("size".into(), json!(0));
            } else if kind == "directory" {
                fields.remove("mtime");
                fields.remove("mtime_nsec");
            }
        }
        rows
    };
    let (before, after) = (plain(files), plain(&after));
    if before == after && missing == after_missing.as_slice() {
        return Ok(());
    }
    let mut changed = changed_paths(&before, &after, selected);
    changed.extend(
        missing
            .iter()
            .chain(&after_missing)
            .filter(|m| !(missing.contains(m) && after_missing.contains(m)))
            .cloned(),
    );
    Err(Error::new(&filled(
        "Files changed while the server settings backup copied them ({files}), so this backup was not kept. The next one tries again",
        &[("files", &listed_first(&changed, 3))],
    )))
}
/// The HDD's folder of settings backups: root's own and private, without the half-made
/// snapshots of runs that failed or were cut off (they take space too).
fn host_root(media: &Path) -> Result<PathBuf> {
    let root = media.join("backups/host-user");
    common::directory(&root, 0o700)?;
    let m = fs::metadata(&root)?;
    if m.uid() != 0 || m.mode() & 0o077 != 0 {
        return Err(Error::new(
            "Other accounts on this server can read the folder of the server settings backups, so NekoServer does not use it",
        ));
    }
    common::clear_leftovers(&root, true)?;
    Ok(root)
}
/// The snapshot's manifest: what it holds, what was left out (Steam's files while it is
/// open or too big) or skipped, and whether the managed Samba was running.
fn host_manifest(
    cfg: &Value,
    files: &[Value],
    (missing, skipped, left_out): (&[String], &[Value], &[String]),
    active: bool,
) -> Value {
    let consistency = if left_out.is_empty() {
        "Steam closed; managed Samba stopped; other files checked for changes"
    } else {
        "Steam's files left out; managed Samba stopped; other files checked for changes"
    };
    json!({"format":"neko-host-snapshot-v1","version":VERSION,"created_at":common::now(),"files":files,"sources":cfg["host_backup"]["sources"],"missing_optional":missing,"left_out":left_out,"skipped":skipped,"smb_was_active":active,"links_are_inert":true,"application_consistency":consistency})
}
/// How many snapshots are kept, and those that are never retired: the ones from before
/// Linux was installed again (`held`, origin.rs: a new Linux has no Steam saves or Samba
/// accounts yet, so its backups must never push out the old ones), and, when this run
/// left Steam out, the last complete snapshot, which has it.
fn host_keep(cfg: &Value, root: &Path, left_out: &[String], held: &[String]) -> (u64, Vec<String>) {
    // 1 to 7, or the older count setup recorded under "earlier"; any other count
    // removes nothing, and the journal says so.
    let (keep, refused) = backup::keep_count(
        &cfg["host_backup"]["keep_snapshots"],
        &cfg["host_backup"]["earlier"],
        "host_backup",
    );
    if let Some(why) = refused {
        println!("{}", filled("{why}.", &[("why", &why)]));
    }
    let mut protected = held.to_vec();
    if !left_out.is_empty() {
        protected.extend(newest_complete(root));
    }
    (keep, protected)
}
fn snapshot(
    cfgpath: &Path,
    cfg: &Value,
    data: &Path,
    media: &Path,
    all: &[Source],
) -> Result<backup::Outcome> {
    let steam_out = steam_left_out(all, steam_open(cfg)?);
    let (chosen, left_out) = copied_now(all, steam_out.is_some());
    let selected = &chosen[..];
    let steam_included = selected.iter().any(|s| s.3);
    let samba = cfg["host_backup"]["samba"]
        .as_bool()
        .ok_or_else(|| Error::new(SETTINGS_DAMAGED))?;
    let (active, samba_unit) = if samba { managed_samba()? } else { (false, "") };
    common::directory(Path::new("/etc/nekoserver-backups"), 0o700)?;
    common::atomic_json(
        Path::new(*JOURNAL),
        &json!({"format":"neko-host-resume-v1","smb_was_active":active}),
    )?;
    let result = (|| {
        if active {
            command(&["systemctl", "stop", samba_unit])?;
        }
        if samba {
            probe_absent(&["pgrep", "-x", "smbd|winbindd|nmbd|samba"])?;
        }
        steam_still_closed(cfg, steam_included)?;
        backup::guard(cfgpath, data, media)?;
        // A HDD that drops out mid-run stops it (see common::expect_drive).
        let _hdd = common::expect_drive(media)?;
        let (mut files, missing, skipped) = inventory(selected)?;
        let root = host_root(media)?;
        let held = origin::Held::new("host", origin::system()?, data);
        let kept = held.snapshots_reported(&root)?;
        room_for(cfg, &root, &files).map_err(|short| held.taking_room(short, &root, &kept))?;
        let stage = backup::stage_snapshot(&root)?;
        copy_files(&mut files, selected, &stage.payload)?;
        unchanged_while_copied(&files, &missing, selected)?;
        steam_still_closed(cfg, steam_included)?;
        if samba {
            probe_absent(&["pgrep", "-x", "smbd|winbindd|nmbd|samba"])?;
        }
        let mut manifest = host_manifest(cfg, &files, (&missing, &skipped, &left_out), active);
        manifest["origin"] = held.stamp();
        let (keep, protected) = host_keep(cfg, &root, &left_out, &kept);
        backup::publish_snapshot(
            &root,
            &stage,
            &files,
            || backup::guard(cfgpath, data, media),
            &manifest,
            keep,
            &protected,
        )?;
        println!("{}", written(&stage.name, &files, &root, &left_out));
        Ok(())
    })();
    common::first_error(result, resume())?;
    Ok(backup::Outcome {
        partial: steam_out
            .filter(|_| !left_out.is_empty())
            .map(|why| json!({"source": why, "left_out": left_out})),
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    /// The night brings the password list up to date on every server; one that could not be
    /// is said on the dashboard, beside what else was left out, and never costs the snapshot.
    #[test]
    fn a_password_list_that_could_not_be_made_leaves_the_night_done_in_part() {
        let night = |partial| backup::Outcome { partial };
        assert!(with_password_list(night(None), None).partial.is_none());
        let problem = password_list_problem(&Error::new("The drive is full"));
        let steam = json!({"source": STEAM_LEFT_OUT, "left_out": ["steam"]});
        for partial in [None, Some(steam)] {
            let missing = with_password_list(night(partial.clone()), Some(problem.clone()))
                .partial
                .unwrap();
            let shown = crate::collect::partial_reason(&missing);
            assert!(shown.contains("list of app passwords"), "{shown}");
            assert!(shown.contains("The drive is full"), "{shown}");
            assert_eq!(shown.contains("Steam was open"), partial.is_some());
        }
        let source = include_str!("host_snapshot.rs");
        let run = &source[source.find("pub fn run(").unwrap()..];
        let refreshed = run.find("backup::refresh_password_list(").unwrap();
        assert!(run.find("backup::coordinate(").unwrap() < refreshed);
        assert!(refreshed < run.find("snapshot(&job.cfgpath").unwrap());
    }
    #[test]
    fn a_written_snapshot_says_so_in_the_journal() {
        let files = vec![
            json!({"path": "etc", "kind": "directory"}),
            json!({"path": "etc/fstab", "kind": "file", "size": 600_000}),
            json!({"path": "etc/link", "kind": "symlink", "size": 500_000}),
        ];
        let root = Path::new("/mnt/nekoserver-media/backups/host-user");
        let said = written("snapshot-1-2", &files, root, &[]);
        assert_eq!(
            said,
            "Server settings backup snapshot-1-2 was saved in /mnt/nekoserver-media/backups/host-user: 2 files, 1.1 MB. Each copy's checksum was noted."
        );
        let steam = written("snapshot-1-2", &files, root, &["steam".into()]);
        assert!(
            steam.ends_with("Left out of Steam's files: steam"),
            "{steam}"
        );
    }
    #[test]
    fn a_full_hdd_names_the_drive_and_the_space() {
        let said = short_of_space(
            "HDD (/mnt/nekoserver-media)",
            64 << 20,
            (2 << 30) + (10 << 20),
            2 << 30,
        );
        assert!(
            said.contains("(/mnt/nekoserver-media) is too full"),
            "{said}"
        );
        assert!(
            said.contains("0.1 GB free, and about 2.0 GB is needed"),
            "{said}"
        );
        assert!(
            said.contains(
                "2 GB that always stays free (\"minimum_free_gb\" under \"host_backup\")"
            ),
            "{said}"
        );
    }
    #[test]
    fn a_file_written_during_the_copy_is_named() {
        let selected: Vec<Source> = vec![(
            "source1".into(),
            PathBuf::from("/srv/nekoserver/gateway"),
            false,
            false,
        )];
        let row = |path: &str, size: u64| json!({"path": path, "kind": "file", "size": size});
        let before = vec![
            row("source1/caddy/autosave.json", 10),
            row("source1/caddy/a.crt", 5),
        ];
        let after = vec![
            row("source1/caddy/autosave.json", 12),
            row("source1/caddy/a.crt", 5),
            row("source1/caddy/locks/x.lock", 0),
        ];
        assert_eq!(
            changed_paths(&before, &after, &selected),
            [
                "/srv/nekoserver/gateway/caddy/autosave.json",
                "/srv/nekoserver/gateway/caddy/locks/x.lock"
            ]
        );
        assert!(changed_paths(&before, &before, &selected).is_empty());
    }
    #[test]
    fn recursion_refused() {
        let cfg =
            json!({"host_backup":{"sources":[{"id":"source0","path":"/media","optional":true}]}});
        assert!(sources(&cfg, Path::new("/media")).is_err());
    }
    #[test]
    fn a_full_servers_sources_are_taken() {
        let rows: Vec<Value> = (0..150)
            .map(|n| json!({"id": format!("source{n}"), "path": format!("/etc/systemd/system/nekoserver-{n}.service"), "optional": true}))
            .collect();
        let cfg = json!({"host_backup": {"sources": rows}});
        assert_eq!(sources(&cfg, Path::new("/media")).unwrap().len(), 150);
    }
    #[test]
    fn duplicate_id_refused() {
        let cfg = json!({"host_backup":{"sources":[{"id":"source0","path":"/etc/hosts","optional":true},{"id":"source0","path":"/etc/fstab","optional":true}]}});
        assert!(sources(&cfg, Path::new("/media")).is_err());
    }
    #[test]
    fn samba_unit_on_each_family() {
        let arch = "Id=smb.service\nLoadState=loaded\nActiveState=active\n\nId=smbd.service\nLoadState=not-found\nActiveState=inactive";
        assert_eq!(parse_samba(arch).unwrap(), ("smb.service", "active".into()));
        let debian = "Id=smb.service\nLoadState=not-found\nActiveState=inactive\n\nId=smbd.service\nLoadState=loaded\nActiveState=failed";
        assert_eq!(
            parse_samba(debian).unwrap(),
            ("smbd.service", "inactive".into())
        );
        let none = "Id=smb.service\nLoadState=not-found\nActiveState=inactive\n\nId=smbd.service\nLoadState=not-found\nActiveState=inactive";
        assert_eq!(parse_samba(none).unwrap(), ("", "absent".into()));
        let starting = "Id=smbd.service\nLoadState=loaded\nActiveState=activating";
        assert!(parse_samba(starting).is_err());
    }
    /// Of several Steam folders' Proton saves, only those of the one signed in to last
    /// are taken, chosen at run time.
    #[test]
    fn proton_saves_come_from_the_steam_signed_in_to_last() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-proton-{}", std::process::id()));
        let row = |id: &str, steam: &str| {
            let path = root.join(steam).join("steamapps/compatdata");
            json!({"id": id, "path": path, "optional": true, "steam": true})
        };
        for steam in ["native", "flatpak"] {
            fs::create_dir_all(root.join(steam).join("config")).unwrap();
        }
        let cfg = json!({"host_backup": {"sources": [
            row("source0", "native"), row("source1", "flatpak"),
            {"id": "source2", "path": root.join("native/config"), "optional": true, "steam": true}
        ]}});
        let ids = || -> Vec<String> {
            sources(&cfg, Path::new("/media"))
                .unwrap()
                .into_iter()
                .map(|s| s.0)
                .collect()
        };
        let login = |steam: &str| {
            fs::write(root.join(steam).join("config/loginusers.vdf"), steam).unwrap();
            std::thread::sleep(std::time::Duration::from_millis(20));
        };
        login("native");
        login("flatpak");
        assert_eq!(ids(), ["source1", "source2"]);
        // Signing in to the other Steam later moves the choice with it.
        login("native");
        assert_eq!(ids(), ["source0", "source2"]);
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn steam_files_wait_while_steam_is_open() {
        let all: Vec<Source> = vec![
            ("source0".into(), "/etc/hostname".into(), true, false),
            (
                "source1".into(),
                "/home/u/.local/share/Steam/config".into(),
                true,
                true,
            ),
            ("source2".into(), "/etc/samba".into(), true, false),
        ];
        let (now, left_out) = copied_now(&all, true);
        assert_eq!(
            now.iter().map(|s| s.0.as_str()).collect::<Vec<_>>(),
            ["source0", "source2"]
        );
        assert_eq!(left_out, ["source1"]);
        let (now, left_out) = copied_now(&all, false);
        assert_eq!(now.len(), 3);
        assert!(left_out.is_empty());
        let cfg = json!({"host_backup":{"sources":[{"id":"source0","path":"/etc/hosts","optional":true,"steam":true}]}});
        assert!(sources(&cfg, Path::new("/media")).unwrap()[0].3);
    }
    #[test]
    fn steam_folders_too_big_for_a_snapshot_are_left_out_not_fatal() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-steam-{}", std::process::id()));
        let compatdata = root.join("compatdata");
        fs::create_dir_all(&compatdata).unwrap();
        let etc = root.join("etc");
        fs::create_dir_all(&etc).unwrap();
        let all: Vec<Source> = vec![
            ("source0".into(), etc.clone(), true, false),
            ("source1".into(), compatdata.clone(), true, true),
        ];
        assert_eq!(steam_left_out(&all, false), None);
        assert_eq!(steam_left_out(&all, true), Some(STEAM_LEFT_OUT));
        // Neither folder passes the limit alone; together they do.
        for n in 0..MOST_ENTRIES * 3 / 5 {
            fs::write(compatdata.join(n.to_string()), b"").unwrap();
            fs::write(etc.join(n.to_string()), b"").unwrap();
        }
        assert_eq!(steam_left_out(&all, false), Some(STEAM_TOO_BIG));
        assert_eq!(steam_left_out(&all, true), Some(STEAM_TOO_BIG));
        assert!(inventory(&all[..1]).is_ok());
        // The other folders holding more files are the ones named.
        for n in 0..MOST_ENTRIES / 5 {
            fs::write(etc.join(format!("more{n}")), b"").unwrap();
        }
        assert_eq!(steam_left_out(&all, false), Some(EXTRAS_TOO_BIG));
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn the_last_snapshot_with_steam_outlives_the_ones_without() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-keep-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let snap = |name: &str, left_out: &[&str]| {
            let dir = root.join(name);
            fs::create_dir_all(&dir).unwrap();
            fs::set_permissions(&dir, std::os::unix::fs::PermissionsExt::from_mode(0o700)).unwrap();
            fs::write(
                dir.join("manifest.json"),
                json!({"format":"neko-host-snapshot-v1","left_out":left_out}).to_string(),
            )
            .unwrap();
        };
        fs::create_dir_all(&root).unwrap();
        snap("snapshot-100-1", &[]); // Steam closed: has the saves
        snap("snapshot-200-1", &["source1"]);
        assert_eq!(newest_complete(&root).as_deref(), Some("snapshot-100-1"));
        // A complete snapshot dated years ahead (made while the clock was wrong) counts
        // as the oldest, as everywhere else: the real newest complete one is protected.
        snap("snapshot-4000000000000000-1", &[]);
        assert_eq!(newest_complete(&root).as_deref(), Some("snapshot-100-1"));
        fs::remove_dir_all(root.join("snapshot-4000000000000000-1")).unwrap();
        snap("snapshot-300-1", &["source1"]);
        // Keep 2: 300 (just made) and 200, plus 100 because it is the only one with Steam.
        let removed =
            common::prune_snapshots(&root, 2, Some("snapshot-300-1"), &["snapshot-100-1".into()])
                .unwrap();
        assert!(removed.is_empty());
        snap("snapshot-400-1", &["source1"]);
        let removed = common::prune_snapshots(
            &root,
            2,
            Some("snapshot-400-1"),
            &Vec::from_iter(newest_complete(&root)),
        )
        .unwrap();
        assert_eq!(removed, ["snapshot-200-1"]);
        assert!(root.join("snapshot-100-1").exists());
        // A complete run again: the old one goes as usual.
        snap("snapshot-500-1", &[]);
        let removed = common::prune_snapshots(&root, 2, Some("snapshot-500-1"), &[]).unwrap();
        assert_eq!(removed, ["snapshot-100-1", "snapshot-300-1"]);
        fs::remove_dir_all(root).unwrap();
    }
    /// Debian's /etc/vconsole.conf and /etc/default/locale are links: a linked source is
    /// kept as a link (its parents must still be real folders, and no path may climb).
    #[test]
    fn a_linked_source_is_kept_as_a_link() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-link-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("etc/default")).unwrap();
        fs::write(
            root.join("etc/default/keyboard"),
            "KEYMAP=us
",
        )
        .unwrap();
        std::os::unix::fs::symlink("default/keyboard", root.join("etc/vconsole.conf")).unwrap();
        let link = root
            .join("etc/vconsole.conf")
            .to_string_lossy()
            .into_owned();
        let cfg = json!({"host_backup":{"sources":[{"id":"source0","path":link,"optional":true}]}});
        let selected = sources(&cfg, Path::new("/media")).unwrap();
        let (files, missing, skipped) = inventory(&selected).unwrap();
        assert!(missing.is_empty() && skipped.is_empty());
        assert_eq!(files[0]["kind"], "symlink");
        assert_eq!(files[0]["link_target"], "default/keyboard");
        // A link higher up the path is still refused.
        std::os::unix::fs::symlink("etc", root.join("conf")).unwrap();
        let through = root
            .join("conf/default/keyboard")
            .to_string_lossy()
            .into_owned();
        let cfg =
            json!({"host_backup":{"sources":[{"id":"source0","path":through,"optional":true}]}});
        assert!(sources(&cfg, Path::new("/media")).is_err());
        let cfg = json!({"host_backup":{"sources":[{"id":"source0","path":"/etc/../etc/hosts","optional":true}]}});
        assert!(sources(&cfg, Path::new("/media")).is_err());
        let _ = fs::remove_dir_all(&root);
    }
    #[test]
    fn the_certificate_keys_and_the_pin_hash_are_never_copied() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-never-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let keys = root.join("gateway/caddy-state/caddy/pki/authorities/local");
        fs::create_dir_all(&keys).unwrap();
        fs::write(keys.join("root.key"), "key").unwrap();
        fs::write(root.join("gateway/caddy-state/caddy/a.crt"), "cert").unwrap();
        let control = root.join("etc/nekoserver-control");
        fs::create_dir_all(&control).unwrap();
        fs::write(control.join("pin.json"), "{}").unwrap();
        fs::write(control.join("fans.json"), "{}").unwrap();
        let selected: Vec<Source> = vec![
            ("source1".into(), root.join("gateway"), false, false),
            ("source2".into(), control, false, false),
        ];
        let (files, _, _) = inventory(&selected).unwrap();
        let paths: Vec<&str> = files.iter().filter_map(|r| r["path"].as_str()).collect();
        assert!(
            paths.contains(&"source1/caddy-state/caddy/a.crt"),
            "{paths:?}"
        );
        assert!(paths.contains(&"source2/fans.json"), "{paths:?}");
        assert!(
            !paths
                .iter()
                .any(|p| p.contains("pki") || p.contains("pin.json")),
            "{paths:?}"
        );
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn root_refused() {
        let cfg = json!({"host_backup":{"sources":[{"id":"source0","path":"/","optional":true}]}});
        assert!(sources(&cfg, Path::new("/media")).is_err());
    }
}
/// Tests of the helpers `snapshot` is built from: those that need no root, Samba or
/// Docker.
#[cfg(test)]
mod split_helpers {
    use super::*;

    #[test]
    fn the_manifest_says_what_was_left_out_and_the_keep_count_spares_steams_snapshot() {
        let cfg = json!({"host_backup": {"sources": [{"id": "source1"}], "keep_snapshots": 3}});
        let files = [json!({"path": "source1", "kind": "directory"})];
        let skipped = [json!({"path": "source1/x", "reason": "special file"})];
        let missing = ["source2".to_string()];
        let closed = host_manifest(&cfg, &files, (&missing, &skipped, &[]), true);
        assert_eq!(closed["format"], "neko-host-snapshot-v1");
        assert_eq!(closed["files"], json!(files));
        assert_eq!(closed["sources"], cfg["host_backup"]["sources"]);
        assert_eq!(closed["missing_optional"], json!(["source2"]));
        assert_eq!(closed["skipped"], json!(skipped));
        assert_eq!(closed["smb_was_active"], true);
        assert_eq!(closed["links_are_inert"], true);
        assert_eq!(
            closed["application_consistency"],
            "Steam closed; managed Samba stopped; other files checked for changes"
        );
        let steam = ["source3".to_string()];
        let open = host_manifest(&cfg, &files, (&[], &[], &steam), false);
        assert_eq!(open["left_out"], json!(["source3"]));
        assert_eq!(
            open["application_consistency"],
            "Steam's files left out; managed Samba stopped; other files checked for changes"
        );
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-keep2-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        // Steam copied: nothing is spared.
        assert_eq!(host_keep(&cfg, &root, &[], &[]), (3, vec![]));
        // Steam left out: the newest complete snapshot (none here yet) is spared.
        assert_eq!(
            host_keep(&cfg, &root, &steam, &[]),
            (3, Vec::from_iter(newest_complete(&root)))
        );
        // A count that is neither 1 to 7 nor an earlier one: nothing removed.
        let odd = json!({"host_backup": {"keep_snapshots": 9}});
        assert_eq!(host_keep(&odd, &root, &[], &[]).0, 0);
        // A new Linux has no Steam saves: the snapshots from before it (origin.rs) are
        // kept whatever this run left out, with the newest complete one when Steam is.
        let before = vec!["snapshot-1-1".to_string()];
        assert_eq!(host_keep(&cfg, &root, &[], &before), (3, before.clone()));
        let with_steam = [before.clone(), Vec::from_iter(newest_complete(&root))].concat();
        assert_eq!(host_keep(&cfg, &root, &steam, &before).1, with_steam);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn a_snapshot_needs_room_for_its_files_and_the_chosen_reserve() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-room-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let gib = 1024u64 * 1024 * 1024;
        let files = [
            json!({"size": 10}),
            json!({"size": 20}),
            json!({"kind": "directory"}),
        ];
        let cfg = |reserve: Value| json!({"host_backup": {"minimum_free_bytes": reserve}, "media_mount": "/mnt/media"});
        let said = |r: Result<()>| r.unwrap_err().to_string();
        assert_eq!(said(room_for(&json!({}), &root, &files)), SETTINGS_DAMAGED);
        for reserve in [gib - 1, 1024 * gib + 1] {
            assert_eq!(
                said(room_for(&cfg(json!(reserve)), &root, &files)),
                SETTINGS_DAMAGED
            );
        }
        let huge = [json!({"size": u64::MAX}), json!({"size": 1})];
        assert_eq!(
            said(room_for(&cfg(json!(gib)), &root, &huge)),
            "The server settings backup is too large"
        );
        // More than any drive holds: the message names the drive.
        let big = [json!({"size": u64::MAX / 2})];
        assert!(said(room_for(&cfg(json!(gib)), &root, &big)).contains("/mnt/media"));
        if common::free_bytes(&root).unwrap() > 2 * gib as u128 {
            room_for(&cfg(json!(gib)), &root, &files).unwrap();
        }
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn the_copy_keeps_each_file_and_link_and_notices_a_change_meanwhile() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-host-copy-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let source = root.join("gateway");
        fs::create_dir_all(source.join("caddy")).unwrap();
        fs::write(source.join("caddy/a.crt"), "cert").unwrap();
        std::os::unix::fs::symlink("a.crt", source.join("caddy/current")).unwrap();
        let selected: Vec<Source> = vec![("source1".into(), source.clone(), false, false)];
        let (mut files, missing, _) = inventory(&selected).unwrap();
        let payload = root.join("payload");
        copy_files(&mut files, &selected, &payload).unwrap();
        let row = |path: &str| files.iter().find(|r| r["path"] == path).unwrap().clone();
        assert!(payload.join("source1/caddy").is_dir());
        assert_eq!(
            fs::read(payload.join("source1/caddy/a.crt")).unwrap(),
            b"cert"
        );
        assert_eq!(
            row("source1/caddy/a.crt")["sha256"],
            common::digest(&source.join("caddy/a.crt")).unwrap()
        );
        // A link is kept as a small file of its target.
        assert_eq!(
            fs::read(payload.join("source1/caddy/current")).unwrap(),
            b"a.crt"
        );
        assert_eq!(row("source1/caddy/current")["size"], 5);
        // Listed again: the same (the checksums and the links' sizes aside).
        unchanged_while_copied(&files, &missing, &selected).unwrap();
        // A file written meanwhile: the run is not kept, and the file is named.
        fs::write(source.join("caddy/a.crt"), "a new cert").unwrap();
        let said = unchanged_while_copied(&files, &missing, &selected)
            .unwrap_err()
            .to_string();
        assert!(
            said.starts_with("Files changed while the server settings backup copied them ("),
            "{said}"
        );
        assert!(
            said.contains(&source.join("caddy/a.crt").display().to_string()),
            "{said}"
        );
        // Python writing its compiled files meanwhile is no change: they are not kept.
        fs::create_dir(source.join("__pycache__")).unwrap();
        fs::write(source.join("__pycache__/a.cpython-315.pyc"), "pyc").unwrap();
        fs::write(source.join("caddy/a.crt"), "cert").unwrap();
        let (mut files, missing, _) = inventory(&selected).unwrap();
        copy_files(&mut files, &selected, &root.join("again")).unwrap();
        fs::create_dir(source.join("caddy/__pycache__")).unwrap();
        fs::write(source.join("caddy/__pycache__/b.cpython-315.pyc"), "pyc").unwrap();
        unchanged_while_copied(&files, &missing, &selected).unwrap();
        assert!(!root.join("again/source1/__pycache__").exists());
        // An optional source that went away meanwhile is named too.
        let gone = vec![("source2".to_string(), root.join("steam"), true, false)];
        let with_gone: Vec<Source> = selected.iter().cloned().chain(gone).collect();
        let (files, missing, _) = inventory(&with_gone).unwrap();
        assert_eq!(missing, ["source2"]);
        assert!(unchanged_while_copied(&files, &[], &with_gone)
            .unwrap_err()
            .to_string()
            .contains("source2"));
        fs::remove_dir_all(root).unwrap();
    }
}

/// Tests of the free-space reserve's bounds.
#[cfg(test)]
mod split_tests {
    use super::*;

    const GIB: u64 = 1024 * 1024 * 1024;

    /// The reserve setup chose is taken from 1 GiB to 1 TiB; outside that it is refused
    /// before the drive is even looked at.
    #[test]
    fn samba_installed_but_never_set_up_has_nothing_to_keep() {
        // The 2.0.0-rc.1 VMs: nothing to share, so no smb.conf, and every host snapshot
        // failed on "smb.conf is missing".
        assert!(never_set_up("inactive", false));
        // Set up, or running without settings (not NekoServer's): the checks go on.
        assert!(!never_set_up("inactive", true));
        assert!(!never_set_up("active", false));
    }
    #[test]
    fn the_reserve_is_taken_from_one_gib_to_one_tib() {
        let root = crate::testkit::temp_dir();
        let reserve = |bytes: u64| json!({"host_backup":{"minimum_free_bytes":bytes}});
        let said = |bytes: u64| {
            room_for(&reserve(bytes), &root, &[])
                .err()
                .map(|e| e.to_string())
        };
        for refused in [GIB / 2, GIB - 1, 1024 * GIB + 1, 2048 * GIB] {
            assert_eq!(
                said(refused).as_deref(),
                Some(SETTINGS_DAMAGED),
                "{refused}"
            );
        }
        // Taken: whether this computer has that much room is another question.
        for taken in [GIB, 2 * GIB, 1024 * GIB] {
            assert_ne!(said(taken).as_deref(), Some(SETTINGS_DAMAGED), "{taken}");
        }
    }
}
