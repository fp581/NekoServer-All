//! The dashboard's Family Nest page, through the control service (root, behind the PIN).
//!
//! The control service cannot reach the network (IPAddressAllow=localhost), so this
//! file only reads what the jobs wrote, writes what the page asked for, and starts the
//! job that does it: `nekoserver-nest@<job>.service`. The page then asks again for the
//! state until the job has written its result.
//!
//! Every request needs the PIN, on the server too: the page shows a one-time invite (it
//! opens a family member's backups), saves the Recovery Kit and restores files.
use super::client;
use super::host;
use super::invite::Invite;
use super::kit;
use super::library;
use super::{read, write, Place};
use crate::common::{self, Error, Result};
use crate::words::{filled, sentences, Given, Technical};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

/// The most folders one home backs up.
const MOST_FOLDERS: usize = 50;
/// The fastest upload limit the page takes, in Mbps.
const FASTEST_MBPS: f64 = 10_000.0;

/// The answer to op `op` of the page (the PIN is already checked). `cfg`: the
/// dashboard's settings; their "nest" block is the Family Nest's own settings, and their
/// "library" block the family library's (both written by setup).
pub fn answer(cfg: &Value, op: &str, request: &Value) -> Value {
    let settings = &cfg["nest"];
    // No settings at all: the switch is on (the page is shown only then), but setup's
    // Family Nest step has not run to its end yet, because it waits for Tailscale. So the
    // page must not say "switched off ... switch it on" about a switch that is on.
    if settings.as_object().map(|s| s.is_empty()).unwrap_or(true) {
        return refuse("Family Nest is switched on, but setup has not finished setting it up. It waits for Tailscale. Sign your server in to Tailscale, then run setup again: sudo bash install.sh");
    }
    if settings["host"]["enabled"] != true && settings["client"]["enabled"] != true {
        return refuse("Family Nest is switched off. To switch it on, run setup again on your server and choose it on the first page: sudo bash install.sh");
    }
    let place = match Place::from_settings(settings) {
        Ok(place) if common::mounted(place.folder.parent().unwrap_or(Path::new("/"))) => place,
        _ => {
            return refuse(
                "The apps drive is not connected, so Family Nest can't be changed right now.",
            )
        }
    };
    // Which nest a request of this home's side is for: "" the first; "new" (pairing with
    // one more) the next free one; another nest's id.
    let nest =
        match (op, request["nest"].as_str().unwrap_or("")) {
            ("nest_pair", "new") => match (2..=super::MOST_NESTS)
                .map(|n| format!("n{n}"))
                .find(|id| !place.for_nest(id).pairing_file().exists())
            {
                Some(id) => id,
                None => return refuse(&filled(
                    "Your server already backs up to {count} nests, which is the most it can use",
                    &[("count", &super::MOST_NESTS)],
                )),
            },
            (_, word) => match super::nest_id(word) {
                Some(id) => id,
                None => return refuse("Your server doesn't back up to this nest"),
            },
        };
    for id in place.nests() {
        settle_cut_off_jobs(&place.for_nest(&id));
    }
    let place = place.for_nest(&nest);
    if let Err(e) = place.prepare() {
        return refuse(&e.to_string());
    }
    let done = match op {
        "nest_state" => Ok(state(&place)),
        "nest_slot_create" => slot_create(&place, request),
        "nest_slot_change" => slot_change(&place, request),
        "nest_invite" => invite_once(&place, request),
        "nest_retention" => retention(&place, request),
        "nest_host_settings" => host_settings(&place, request),
        "nest_preview" => preview(&place, request),
        "nest_maintain" => start(&place, "maintain", "Deleting old backups now."),
        "nest_pair" => pair(&place, request),
        "nest_settings" => client_settings(&place, request),
        "nest_backup" => backup_now(&place),
        "nest_start_new_backups" => start_new_backups(&place, request),
        "nest_check" => start_check(&place),
        "nest_snapshots" => asking_for_snapshots(&place),
        "nest_restore" => restore(&place, request),
        "nest_kit_drives" => kit_drives(cfg),
        "nest_kit_save" => kit_save(&place, cfg, request),
        "nest_kit_text" => kit_text(&place),
        "nest_kit_kept" => kit_kept(&place, request),
        "nest_machine_sign_in" => machine_sign_in(&place),
        "nest_browse" => browse(&place, request),
        "nest_forget" => forget(&place),
        // The family library: setup's list of what its
        // Tailscale machine passes through is in the "library" block.
        "nest_library" => library::state(&place, &cfg["library"]),
        "nest_library_sign_in" => library::sign_in(&place, &cfg["library"]),
        "nest_library_add" => library::add(&place, &cfg["library"], request),
        "nest_library_change" => library::change(&place, &cfg["library"], request),
        "nest_library_remove" => library::remove(&place, &cfg["library"], cfg, request),
        "nest_library_find" => library::find(&place, &cfg["library"], request),
        "nest_library_mark" => library::mark(&place, &cfg["library"], request),
        _ => return refuse("This request is not supported. Reload the page and try again."),
    };
    done.unwrap_or_else(|e| refuse(&e.to_string()))
}

fn refuse(message: &str) -> Value {
    json!({"ok": false, "error": "E42", "message": message})
}

fn ok(message: &str) -> Value {
    json!({"ok": true, "message": message})
}

/// The service of the job `job` for the place's nest. A job for another nest than the
/// first names it: nekoserver-nest@backup.n2.service.
fn unit(place: &Place, job: &str) -> String {
    match place.nest.as_str() {
        "" => format!("{}{job}.service", super::fact("unit")),
        id => format!("{}{job}.{id}.service", super::fact("unit")),
    }
}

/// Start the job `job` (nekoserver-nest@<job>.service), without waiting for it.
fn start(place: &Place, job: &str, message: &str) -> Result<Value> {
    match common::probe(&["systemctl", "start", "--no-block", &unit(place, job)], 30).0 {
        0 => Ok(ok(message)),
        _ => Err(Error::new(
            "This couldn't start. If setup is still running on your server, wait for it to finish and try again.",
        )),
    }
}

/// A job's "running" mark whose job is no longer at work, written "stopped". The page
/// writes the mark before it starts the job, and only the job clears it: when the job
/// never starts, or a restart cuts it off, the page would otherwise show it at work for
/// good and refuse every new restore, slot change, kit save or connection test ("A
/// restore is running already"). A mark younger than a minute is left: its job may be
/// starting. The restore's mark is settled by its lock (client::restore_at_work), as the
/// backups decide: a slow systemctl must never end a restore still at work.
fn settle_cut_off_jobs(place: &Place) {
    client::restore_at_work(place);
    // This home's jobs run for each nest; the host's slot job is one for the server.
    let host = place.for_nest("");
    let marks = [
        (place.client_file("kit-result.json"), "kit", place),
        (place.client_file("check.json"), "check", place),
        (place.client_file("browse.json"), "browse", place),
        (place.host_file("slot-result.json"), "slot", &host),
    ];
    for (file, job, its) in marks {
        let mut mark = read(&file);
        let running = mark["state"] == "running" || mark["running"] == true;
        let since = mark["at"]
            .as_u64()
            .or(mark["started_at"].as_u64())
            .unwrap_or(0);
        if !running || super::now().saturating_sub(since) < 60 || job_at_work(&unit(its, job)) {
            continue;
        }
        mark["state"] = json!("failed");
        mark["running"] = json!(false);
        mark["message"] = json!(client::CUT_OFF);
        let _ = write(&file, &mark);
    }
    // A passphrase a kit job never picked up is not kept on the disk.
    if read(&place.client_file("kit-result.json"))["state"] != "running" {
        let _ = std::fs::remove_file(place.private().join("kit-request.json"));
    }
}

/// The restore points asked for: marked on the list (kept as it was) so the page keeps
/// following the job, which may take minutes over a slow relay, until the list comes.
fn asking_for_snapshots(place: &Place) -> Result<Value> {
    let mut listed = read(&place.client_file("snapshots.json"));
    listed["asking_at"] = json!(super::now());
    write(&place.client_file("snapshots.json"), &listed)?;
    start(
        place,
        "snapshots",
        "Getting the list of backups from the nest.",
    )
}

/// "Look inside" a restore point: one folder of it, for bringing back one file. The
/// answer is written by the browse job (client::browse) and shown by the page.
fn browse(place: &Place, request: &Value) -> Result<Value> {
    let snapshot = request["snapshot"].as_str().unwrap_or("");
    let path = client::browse_path(request["path"].as_str().unwrap_or(""));
    let Some(path) =
        path.filter(|_| !snapshot.is_empty() && snapshot.bytes().all(|c| c.is_ascii_hexdigit()))
    else {
        return Err(Error::new("Choose a backup and a folder"));
    };
    // The job at work would answer for the folder it was asked first.
    if read(&place.client_file("browse.json"))["running"] == true {
        return Err(Error::new(
            "NekoServer is still reading a backup. Wait for it to finish",
        ));
    }
    write(
        &place.client_file("browse-request.json"),
        &json!({"snapshot": snapshot, "path": path}),
    )?;
    write(
        &place.client_file("browse.json"),
        &json!({"running": true, "at": super::now(), "snapshot": snapshot, "path": path}),
    )?;
    start(place, "browse", "Reading the backup.")
}

/// Whether the Family Nest job's service `unit` is starting or at work.
fn job_at_work(unit: &str) -> bool {
    let (_, said) = common::probe(&["systemctl", "is-active", unit], 10);
    matches!(said.trim(), "active" | "activating" | "reloading")
}

/// "Sign the nest in to Tailscale": the nest machine asks Tailscale for a sign-in link,
/// which the page then shows (machine::status). Nothing to do once it is signed in.
fn machine_sign_in(place: &Place) -> Result<Value> {
    if !place.host_enabled() {
        return Err(Error::new("Your server doesn't store family backups"));
    }
    if super::machine::NEST.status()["state"] != "on" {
        super::machine::NEST
            .ask_sign_in(place.settings["host"]["host_name"].as_str().unwrap_or(""))?;
    }
    Ok(state(place))
}

/// The address a slot's family member reaches: the nest machine's for a slot invited
/// there (its access rule names it), else this server's own.
fn slot_address(slot: &Value, server: &str, machine: &Value) -> String {
    match machine["address"].as_str() {
        Some(nest) if slot["own_machine"] == true && machine["state"] == "on" => nest.to_string(),
        _ => server.to_string(),
    }
}

/// Everything the page shows.
pub fn state(place: &Place) -> Value {
    let host = place.host_enabled().then(|| {
        let address = place.settings["host"]["address"].as_str().unwrap_or("");
        let port = super::port();
        let maintenance = read(&place.host_file("maintenance.json"));
        let checks = super::check::records(place);
        // Asked once: it is a `docker exec`.
        let machine = super::machine::NEST.status();
        let slots: Vec<Value> = host::slots(place)
            .into_iter()
            .map(|slot| {
                let id = slot["id"].as_str().unwrap_or("").to_string();
                json!({
                    "id": id, "name": slot["name"], "quota_gb": slot["quota_gb"], "login": slot["login"],
                    "created": slot["created"], "retention": slot["retention"],
                    "usage": host::usage(place, &id),
                    "copy_on_write": host::copy_on_write(&host::image_of(place, &id)),
                    "last_backup": host::last_backup(&host::mount_of(place, &id)),
                    "preview": read(&place.host_file(&format!("preview-{id}.json"))),
                    "maintenance": maintenance["slots"][&id],
                    // The weekly check that its backups can still be read (check.rs).
                    "check": checks["slots"][&id],
                    "invite_waiting": host::invite_file(place, &id).exists(),
                    "own_machine": slot["own_machine"] == true,
                    "policy": host::policy(slot["login"].as_str().unwrap_or(""), &slot_address(&slot, address, &machine), port),
                })
            })
            .collect();
        let settings = host::host_settings(place);
        // The most GB a new slot (or a slot made bigger) may take now: the media drive's free
        // room less the 2 GB host.rs keeps spare, so the page never suggests a size the
        // nest would refuse.
        let images = &place.images;
        let room_gb = crate::common::room(images)
            .or_else(|_| crate::common::room(images.parent().unwrap_or(images)))
            .map(|(_, free)| free.saturating_sub(2_000_000_000) / 1_000_000_000)
            .ok()
            .filter(|_| !host::images_drive_away(place));
        json!({"address": address, "host_name": place.settings["host"]["host_name"], "port": port,
            "late_after": host::LATE_AFTER,
            // The nest's own Tailscale machine: shared with a family member, it lets them
            // reach the backup service only.
            "machine": machine,
            "room_gb": room_gb,
            "address_changed": read(&place.host_file("address.json"))["now"],
            "household": settings["household"], "maintenance_time": settings["maintenance_time"],
            "slots": slots, "slot_result": read(&place.host_file("slot-result.json"))})
    });
    let client = place.client_enabled().then(|| client_state(place));
    // The nests added after the first, each as the first is.
    let more: Vec<Value> = if place.client_enabled() {
        place
            .nests()
            .into_iter()
            .filter(|id| !id.is_empty())
            .map(|id| {
                let mut state = client_state(&place.for_nest(&id));
                state["id"] = json!(id);
                state
            })
            .collect()
    } else {
        vec![]
    };
    json!({"ok": true, "host": host, "client": client, "more_nests": more,
        "most_nests": super::MOST_NESTS})
}

/// The apps' folders this server has (client::app_folders), for the page's tick boxes.
fn app_folders_shown(place: &Place, settings: &Value) -> Vec<Value> {
    client::app_folders(place, settings)
        .into_iter()
        .map(|app| json!({"id": app.id, "path": app.path, "chosen": app.chosen}))
        .collect()
}

/// One nest this home backs up to, as the page shows it.
fn client_state(place: &Place) -> Value {
    match client::paired(place) {
        None => json!({"paired": false}),
        Some(invite) => {
            // Read before the status: the page stops looking once the restore has ended, and
            // the status it keeps showing then must know of that end.
            let restore = read(&place.client_file("restore.json"));
            let settings = read(&place.client_file("settings.json"));
            json!({
                "paired": true,
                "nest": {"from": invite.from, "host_name": invite.host_name, "address": invite.address, "quota_gb": invite.quota_gb},
                "app_folders": app_folders_shown(place, &settings),
                "settings": settings,
                "status": client::status_shown(place),
                "check": read(&place.client_file("check.json")),
                "browse": read(&place.client_file("browse.json")),
                "snapshots": read(&place.client_file("snapshots.json")),
                "restore": restore,
                "kit": read(&place.client_file("kit.json")),
                "kit_result": read(&place.client_file("kit-result.json")),
                // Whether the slot held restore points from before this pairing, and the hold
                // of the backups that follows (client::pairing).
                "pairing": client::pairing(place),
            })
        }
    }
}

fn slot_create(place: &Place, request: &Value) -> Result<Value> {
    if !place.host_enabled() {
        return Err(Error::new("Your server doesn't store family backups"));
    }
    host::SlotRequest::from_value(request)?;
    if read(&place.host_file("slot-result.json"))["state"] == "running" {
        return Err(Error::new(
            "A space is already being made or changed. Wait for it to finish",
        ));
    }
    write(&place.host_file("slot-request.json"), request)?;
    write(
        &place.host_file("slot-result.json"),
        &json!({"state": "running", "at": super::now()}),
    )?;
    start(
        place,
        "slot",
        "Making the space. A large one takes a minute or two.",
    )
}

/// A slot made bigger or removed, by the slot job (host::slot_requested).
fn slot_change(place: &Place, request: &Value) -> Result<Value> {
    if !place.host_enabled() {
        return Err(Error::new("Your server doesn't store family backups"));
    }
    let slot = request["slot"].as_str().unwrap_or("");
    let known = host::slots(place).into_iter().find(|s| s["id"] == slot);
    let Some(known) = known else {
        return Err(Error::new("This space is no longer on your server"));
    };
    let (asked, message) = match request["change"].as_str() {
        Some("grow") => {
            let size = request["quota_gb"].as_u64().unwrap_or(0);
            let now = known["quota_gb"].as_u64().unwrap_or(0);
            if size <= now {
                return Err(Error::new(&filled(
                    "Choose a size above this space's {now} GB. A space can only grow, not shrink",
                    &[("now", &now)],
                )));
            }
            (
                json!({"change": "grow", "slot": slot, "quota_gb": size}),
                "Making the space bigger. It can still be used meanwhile.",
            )
        }
        Some("remove") if request["confirm"] == known["name"] => (
            json!({"change": "remove", "slot": slot}),
            "Deleting the space and its backups.",
        ),
        Some("remove") => return Err(Error::new(
            "Type the name of the space to confirm. Its backups are deleted, and this can't be undone",
        )),
        _ => {
            return Err(Error::new(
                "This request is not supported. Reload the page and try again.",
            ))
        }
    };
    if read(&place.host_file("slot-result.json"))["state"] == "running" {
        return Err(Error::new(
            "A space is already being changed. Wait for it to finish",
        ));
    }
    write(&place.host_file("slot-request.json"), &asked)?;
    write(
        &place.host_file("slot-result.json"),
        &json!({"state": "running", "at": super::now()}),
    )?;
    start(place, "slot", message)
}

/// The invite of a new slot, once: it is deleted from this server as it is shown.
fn invite_once(place: &Place, request: &Value) -> Result<Value> {
    let slot = request["slot"].as_str().unwrap_or("");
    // A slot of the list only, as every other slot request: the name goes into a file
    // path (private/invite-<slot>.txt) that root reads, returns and deletes.
    if !host::slots(place).iter().any(|s| s["id"] == slot) {
        return Err(Error::new("This space is no longer on your server"));
    }
    match host::take_invite(place, slot) {
        Some(text) => Ok(json!({"ok": true, "invite": text})),
        None => Err(Error::new("This space's invite was shown once and is not stored. A new invite needs a new space, and deleting this space deletes all of that family member's backups in it. First ask them whether they still have the invite or their Recovery Kit")),
    }
}

fn number(v: &Value, key: &str, most: u64) -> Result<u64> {
    v[key]
        .as_u64()
        .filter(|n| *n <= most)
        .ok_or_else(|| Error::new(&format!("Choose a number from 0 to {most}")))
}

fn retention(place: &Place, request: &Value) -> Result<Value> {
    let wanted = request["slot"].as_str().unwrap_or("");
    let policy = json!({
        "daily": number(request, "daily", 1000)?,
        "weekly": number(request, "weekly", 1000)?,
        "monthly": number(request, "monthly", 1000)?,
    });
    if policy
        .as_object()
        .is_some_and(|p| p.values().all(|n| n == 0))
    {
        return Err(Error::new(
            "Keep at least one backup. Set one of the numbers above 0",
        ));
    }
    host::change_slots(place, |all| {
        let slot = all["slots"]
            .as_array_mut()
            .and_then(|list| list.iter_mut().find(|s| s["id"] == wanted))
            .ok_or_else(|| Error::new("This space is no longer on your server"))?;
        slot["retention"] = policy;
        Ok(())
    })?;
    // A dry run for the old numbers no longer says what will happen.
    let _ = std::fs::remove_file(place.host_file(&format!("preview-{wanted}.json")));
    Ok(ok(
        "Saved. Press Show what the next clean-up deletes to see which backups these numbers keep.",
    ))
}

fn host_settings(place: &Place, request: &Value) -> Result<Value> {
    let time = request["maintenance_time"].as_str().unwrap_or("");
    if super::minutes(time).is_none() {
        return Err(Error::new("Choose a time like 13:00"));
    }
    host::change_slots(place, |all| {
        all["maintenance_time"] = json!(time);
        Ok(())
    })?;
    Ok(ok("Saved."))
}

fn preview(place: &Place, request: &Value) -> Result<Value> {
    let slot = request["slot"].as_str().unwrap_or("");
    if !host::slots(place).iter().any(|s| s["id"] == slot) {
        return Err(Error::new("This space is no longer on your server"));
    }
    write(
        &place.host_file("preview-request.json"),
        &json!({"slot": slot}),
    )?;
    start(
        place,
        "preview",
        "Checking which old backups the next clean-up deletes.",
    )
}

/// "Stop backing up to this nest", for a nest added after the first: its pairing and
/// this server's notes of it go; the backups at the nest stay there until its owner
/// removes the slot. The first nest is changed by pairing again.
fn forget(place: &Place) -> Result<Value> {
    if place.nest.is_empty() {
        return Err(Error::new(
            "This is your first nest. To change it, connect with another invite",
        ));
    }
    refuse_while_restoring(place)?;
    // A backup waiting to try again holds the lock through its wait, often because this
    // nest is gone for good: it ends at the end of the wait (client.rs try_again).
    let lock = common::lock(&place.client_file("backup.lock"));
    if lock.is_err() && read(&place.client_file("status.json"))["state"] != "waiting_retry" {
        return Err(Error::new(
            "A backup to this nest is running. Try again when it has finished",
        ));
    }
    let _ = std::fs::remove_file(place.pairing_file());
    let _ = std::fs::remove_dir_all(place.client());
    Ok(ok("Your server stopped sending backups to this nest. Your backups that are already there stay until the nest's owner deletes your space. Your other backups continue as before."))
}

/// Refused while a restore from this nest is at work: it writes its progress and result in
/// this nest's folder, and the backups to the other nests wait for it only while that mark
/// is there. Forgotten or paired anew meanwhile, the restore would go on writing files that
/// nothing shows, and a backup could save the half-restored folder as the newest restore
/// point.
fn refuse_while_restoring(place: &Place) -> Result<()> {
    match client::restore_at_work(place) {
        true => Err(Error::new(
            "A restore from this nest is running. Try again when it is done. The Family Nest page shows its progress",
        )),
        false => Ok(()),
    }
}

fn pair(place: &Place, request: &Value) -> Result<Value> {
    paired_with(place, request["invite"].as_str().unwrap_or(""))?;
    start_check(place)?;
    Ok(ok(
        "Your server saved the invite. Testing the connection to the nest now.",
    ))
}

/// nekoserver-nest@pair.service: setup restoring a new server pairs it with the invite
/// from its Recovery Kit (private/pair-request.txt, deleted once read).
pub fn pair_requested(place: &Place) -> Result<()> {
    let path = place.private().join("pair-request.txt");
    let text = String::from_utf8(common::bytes(&path, 8192)?).unwrap_or_default();
    let _ = std::fs::remove_file(&path);
    paired_with(place, &text)?;
    // The kit setup was given opens this very slot: it is kept, wherever it came from.
    let mut kit = read(&place.client_file("kit.json"));
    if !kit["saved_at"].is_u64() && !kit["kept_elsewhere_at"].is_u64() {
        kit = json!({"kept_elsewhere_at": super::now(), "how": "used_to_restore"});
        write(&place.client_file("kit.json"), &kit)?;
    }
    Ok(())
}

/// Pair this server with the nest of `text` (an invite, or a Recovery Kit's line).
fn paired_with(place: &Place, text: &str) -> Result<()> {
    if !place.client_enabled() {
        return Err(Error::new(
            "Backing up to a Family Nest is switched off on your server",
        ));
    }
    let invite = Invite::from_text(text)?;
    if super::own_address(place).as_deref() == Some(invite.address.as_str()) {
        return Err(Error::new(client::AT_THIS_SERVER));
    }
    let same_slot = client::paired(place).is_some_and(|now| now.same_slot(&invite));
    // Two pairings with one slot would show two copies where there is one.
    if let Some(other) = place
        .nests()
        .iter()
        .filter(|id| **id != place.nest)
        .filter_map(|id| client::paired(&place.for_nest(id)))
        .find(|other| other.same_slot(&invite))
    {
        return Err(Error::new(&filled(
            "This invite is for {nest}, and your server already backs up there. Ask another family member for an invite to their nest",
            &[("nest", &Given(other.from))],
        )));
    }
    // A backup at work would write the old nest's results over the new pairing's clean
    // state; one waiting to try again goes to the new nest instead, or ends when its nest
    // was forgotten during the wait (client.rs try_again).
    if client::backup_running(place) {
        return Err(Error::new(
            "A backup to this nest is running. Connect again when it has finished",
        ));
    }
    refuse_while_restoring(place)?;
    common::atomic_json(&place.pairing_file(), &invite.to_value())?;
    let mut settings = read(&place.client_file("settings.json"));
    if settings["time"].is_null() {
        settings["time"] = json!("02:00");
        settings["limit_mbps"] = json!(0);
        settings["folders"] = json!([]);
    }
    write(&place.client_file("settings.json"), &settings)?;
    // A new pairing starts with a clean state: the old one's results, and setup's restore
    // from the old nest that did not finish, belong to another slot. The same slot's invite
    // or Recovery Kit pasted again keeps them.
    if !same_slot {
        // A kit kept for the old slot opens only that one: noted, so Needs attention says
        // the kit is from before the new pairing, not that none was ever kept.
        let kit = read(&place.client_file("kit.json"));
        let kept_at = kit["saved_at"]
            .as_u64()
            .or(kit["kept_elsewhere_at"].as_u64())
            .or(kit["outdated_at"].as_u64());
        for old in [
            "status.json",
            "check.json",
            "snapshots.json",
            "restore.json",
            "restore-original.json",
            "restore-tested.json",
            "kit.json",
        ] {
            let _ = std::fs::remove_file(place.client_file(old));
        }
        if let Some(at) = kept_at {
            write(&place.client_file("kit.json"), &json!({"outdated_at": at}))?;
        }
        // Whether this slot holds restore points from before is asked once the nest is
        // reached: until then no backup goes to it (client::pairing).
        client::new_pairing(place)?;
    }
    Ok(())
}

fn start_check(place: &Place) -> Result<Value> {
    write(
        &place.client_file("check.json"),
        &json!({"running": true, "at": super::now()}),
    )?;
    start(place, "check", "Testing the connection.")
}

/// A folder this home may back up: an absolute folder that is there, not a system one,
/// and not the Family Nest's own.
pub fn valid_folder(place: &Place, folder: &str) -> Result<PathBuf> {
    let path = PathBuf::from(folder.trim_end_matches('/'));
    if !path.is_absolute() || folder.len() > 4096 {
        return Err(Error::new(&filled(
            "\"{folder}\" is not a full folder path. A full path starts with /",
            &[("folder", &Technical(folder))],
        )));
    }
    common::safe(&path).map_err(|_| {
        Error::new(&filled(
            "\"{folder}\" is a link to another folder. Choose the folder it leads to",
            &[("folder", &Technical(folder))],
        ))
    })?;
    // The folders a restore refuses too (client::system_folder): one of them in a backup
    // would make the whole restore on a new server refuse (/root/Documents beside the
    // photos, say). /tmp is never backed up either.
    if path.starts_with("/tmp") || client::system_folder(&path) {
        return Err(Error::new(&filled(
            "\"{folder}\" is one of the system's own folders",
            &[("folder", &Technical(folder))],
        )));
    }
    // Inside the nest's own folders, or a folder that holds them (the media drive's top
    // folder holds the families' slot images: chosen on a server that is a nest too, it
    // would send other families' backups, hundreds of GB, into this home's slot).
    let nest_own = [&place.folder, &place.mounts, &place.images];
    if path == Path::new("/")
        || nest_own
            .iter()
            .any(|own| path.starts_with(own) || own.starts_with(&path))
    {
        return Err(Error::new(&filled(
            "\"{folder}\" can't be backed up to the nest, because it holds NekoServer's own files or a nest's backups",
            &[("folder", &Technical(folder))],
        )));
    }
    if !path.is_dir() {
        return Err(Error::new(&filled(
            "\"{folder}\" is not a folder on your server",
            &[("folder", &Technical(folder))],
        )));
    }
    Ok(path)
}

/// The apps whose files are unticked: as the page sends them, or as saved when a page
/// opened before this release sends none.
fn opted_out(request: &Value, saved: &Value) -> Result<Vec<&'static str>> {
    let listed = request["opted_out"]
        .as_array()
        .or(saved[client::OPTED_OUT].as_array());
    listed
        .into_iter()
        .flatten()
        .map(|id| {
            client::APP_FOLDERS
                .into_iter()
                .find(|known| id == known)
                .ok_or_else(|| {
                    Error::new("This request is not supported. Reload the page and try again.")
                })
        })
        .collect()
}

/// Refused when a chosen folder holds an app's files that are unticked: the backup would
/// carry them all the same, while the page says that it does not.
fn refuse_unticked_inside(chosen: &[PathBuf], apps: &[client::AppFolder]) -> Result<()> {
    for app in apps.iter().filter(|app| !app.chosen) {
        if let Some(folder) = chosen.iter().find(|folder| app.path.starts_with(folder)) {
            let words = match app.id {
                client::PHOTOS_ID => "\"{folder}\" holds your photos, which you unticked. Take that folder off the list, or tick Photos (Immich)",
                _ => "\"{folder}\" holds your Nextcloud files, which you unticked. Take that folder off the list, or tick Nextcloud files",
            };
            return Err(Error::new(&filled(
                words,
                &[("folder", &Technical(folder.display()))],
            )));
        }
    }
    Ok(())
}

fn client_settings(place: &Place, request: &Value) -> Result<Value> {
    let folders = request["folders"].as_array().cloned().unwrap_or_default();
    if folders.len() > MOST_FOLDERS {
        return Err(Error::new(&filled(
            "Choose at most {most} folders",
            &[("most", &MOST_FOLDERS)],
        )));
    }
    // A folder chosen before stays chosen while its drive is not connected, so changing
    // the time or the limit never needs it taken off the list.
    let before = read(&place.client_file("settings.json"));
    let saved = client::folders(&before);
    let opted_out = opted_out(request, &before)?;
    let apps = client::app_folders(place, &json!({(client::OPTED_OUT): opted_out}));
    let mut chosen = vec![];
    for folder in &folders {
        let word = folder.as_str().unwrap_or("");
        let typed = Path::new(word.trim_end_matches('/'));
        // An app's own folder, typed before the page had its tick: the tick decides.
        if apps.iter().any(|app| app.path == typed) {
            continue;
        }
        let path = match saved.iter().find(|p| *p == typed) {
            Some(kept) => kept.clone(),
            None => valid_folder(place, word)?,
        };
        if !chosen.contains(&path) {
            chosen.push(path);
        }
    }
    refuse_unticked_inside(&chosen, &apps)?;
    let time = request["time"].as_str().unwrap_or("02:00");
    if time != "off" && super::minutes(time).is_none() {
        return Err(Error::new("Choose a time like 02:00, or Off"));
    }
    let limit = request["limit_mbps"].as_f64().unwrap_or(0.0);
    if !(0.0..=FASTEST_MBPS).contains(&limit) {
        return Err(Error::new(
            "Choose an upload limit from 0 (no limit) to 10000 Mbps",
        ));
    }
    // The slot's size, when its host made it bigger: only the host can make it so, and
    // nothing at the nest tells this home, so the page says it (the usage and the "full"
    // messages are measured against it).
    if let Some(size) = request["quota_gb"].as_u64() {
        let mut invite = client::paired(place)
            .ok_or_else(|| Error::new("Connect your server to a Family Nest first"))?;
        if !(1..=100_000).contains(&size) {
            return Err(Error::new("Choose a space size between 1 and 100000 GB"));
        }
        if size != invite.quota_gb {
            invite.quota_gb = size;
            common::atomic_json(&place.pairing_file(), &invite.to_value())?;
        }
    }
    let settings = json!({
        "folders": chosen.iter().map(|p| p.display().to_string()).collect::<Vec<_>>(),
        "time": time,
        "limit_mbps": limit,
        (client::OPTED_OUT): opted_out,
    });
    write(&place.client_file("settings.json"), &settings)?;
    Ok(ok("Saved."))
}

fn backup_now(place: &Place) -> Result<Value> {
    if client::paired(place).is_none() {
        return Err(Error::new("Connect your server to a Family Nest first"));
    }
    let settings = read(&place.client_file("settings.json"));
    if client::chosen_folders(place, &settings).is_empty() {
        return Err(Error::new("Choose what to back up first"));
    }
    if let Some(hold) = client::backup_held(place) {
        return Err(Error::new(hold.words()));
    }
    // Also ends the wait of a backup waiting to try again (client.rs try_again).
    common::atomic(&place.client_file("run-now"), b"", 0o600)?;
    start(
        place,
        "backup",
        "Backing up now. You can close this page: the backup continues.",
    )
}

/// "Start new backups": the nest holds restore points from before this server was paired
/// with it, and the owner does not need them (client::start_new_backups). The page asks
/// first, in words that say the nest's tidy-up then removes them over the coming months.
fn start_new_backups(place: &Place, request: &Value) -> Result<Value> {
    if request["confirm"] != true {
        return Err(Error::new(
            "Confirm this first. When new backups start, the nest's clean-up deletes the older backups over time",
        ));
    }
    client::start_new_backups(place)?;
    Ok(ok("New backups start now. The older backups stay at the nest for now. The nest's clean-up deletes them over the coming weeks and months, as it does with all old backups."))
}

fn restore(place: &Place, request: &Value) -> Result<Value> {
    let snapshot = request["snapshot"].as_str().unwrap_or("");
    if snapshot.is_empty()
        || snapshot.len() > 64
        || !snapshot.bytes().all(|c| c.is_ascii_hexdigit())
    {
        return Err(Error::new("Choose a backup to restore from"));
    }
    // A restore point the nest's tidy-up removed since the page listed it: said, never
    // swapped for another one.
    let listed = read(&place.client_file("snapshots.json"));
    if let Some(points) = listed["snapshots"].as_array() {
        if !points
            .iter()
            .any(|p| p["id"] == snapshot || p["short_id"] == snapshot)
        {
            return Err(Error::new(client::POINT_GONE));
        }
    }
    let target = client::restore_target(request["target"].as_str().unwrap_or(""))?;
    // The whole restore point only when the page says so ("everything"), with no folder
    // named; otherwise the folders ticked, each a full path. A list that came out empty (a
    // redraw that lost the ticks, or names that are not full paths) is refused, never read
    // as "everything": that could be hundreds of GB onto a drive.
    let named = request["paths"].as_array().cloned().unwrap_or_default();
    let paths: Vec<String> = named
        .iter()
        .filter_map(Value::as_str)
        .filter(|p| p.starts_with('/') && p.len() < 4096)
        .map(str::to_string)
        .collect();
    let everything = request["everything"] == true;
    if paths.len() != named.len() || paths.is_empty() != everything {
        return Err(Error::new(
            "Select the folders to restore, or Everything, then press Restore again",
        ));
    }
    if read(&place.client_file("restore.json"))["state"] == "running" {
        return Err(Error::new("A restore is already running"));
    }
    write(
        &place.client_file("restore-request.json"),
        &json!({"snapshot": snapshot, "target": target.display().to_string(), "paths": paths}),
    )?;
    write(
        &place.client_file("restore.json"),
        &json!({"state": "running", "snapshot": snapshot, "target": target.display().to_string(), "started_at": super::now(), "message": "Restoring."}),
    )?;
    start(
        place,
        "restore",
        "Restoring. You can close this page: the restore continues.",
    )
}

/// The USB keys a Recovery Kit can be saved on: plugged in, with a filesystem, mounted or
/// not, and not one of NekoServer's own drives. Unmounted keys count because a server
/// without a desktop mounts nothing by itself; the kit job mounts one that is not
/// (kit_requested).
fn kit_drives(cfg: &Value) -> Result<Value> {
    let drives: Vec<Value> = usable_keys(cfg)?
        .into_iter()
        .map(|d| {
            let has_kit = d
                .mount
                .as_ref()
                .is_some_and(|m| !kit::kits_on(m).is_empty());
            json!({"path": d.path, "label": d.label, "size": d.size, "has_kit": has_kit})
        })
        .collect();
    Ok(json!({"ok": true, "drives": drives}))
}

fn usable_keys(cfg: &Value) -> Result<Vec<crate::cards::drives::Drive>> {
    let own = crate::cards::drives::own_uuids(cfg);
    Ok(crate::cards::drives::plugged_in()?
        .into_iter()
        .filter(|d| d.removable && !d.system && !d.fstype.is_empty() && !own.contains(&d.uuid))
        .collect())
}

/// Where the kit job mounts a key that is not mounted, while it saves the kit on it.
const KIT_MOUNTS: &str = "/run/nekoserver-kit-save";

/// The control service may not mount (it has no CAP_SYS_ADMIN), so the kit is saved by
/// the kit job: the passphrase waits in the private folder (root only) until it starts.
fn kit_save(place: &Place, cfg: &Value, request: &Value) -> Result<Value> {
    client::paired(place)
        .ok_or_else(|| Error::new("Connect your server to a Family Nest first"))?;
    let wanted = request["drive"].as_str().unwrap_or("");
    if !usable_keys(cfg)?.iter().any(|d| d.path == wanted) {
        return Err(Error::new(
            "This USB key is no longer connected. Connect it and choose it again",
        ));
    }
    let passphrase = request["passphrase"].as_str().unwrap_or("");
    kit::check_passphrase(passphrase)?;
    if read(&place.client_file("kit-result.json"))["state"] == "running" {
        return Err(Error::new(
            "The Recovery Kit is already being saved. Wait for it to finish",
        ));
    }
    let asked = json!({"drive": wanted, "passphrase": passphrase});
    common::atomic(
        &place.private().join("kit-request.json"),
        asked.to_string().as_bytes(),
        0o600,
    )?;
    write(
        &place.client_file("kit-result.json"),
        &json!({"state": "running", "at": super::now()}),
    )?;
    start(place, "kit", "Saving the Recovery Kit on the USB key.")
}

/// The kit job: the kit saved on the USB key the page chose, mounted here when it is not,
/// read back to check it, and the key unmounted again when it was mounted here.
pub fn kit_requested(place: &Place) -> Result<()> {
    let path = place.private().join("kit-request.json");
    let asked: Value = serde_json::from_slice(&common::bytes(&path, 8192)?).unwrap_or(json!({}));
    let _ = std::fs::remove_file(&path);
    let result = match kit_saved(place, &asked) {
        Ok((saved, label)) => {
            let mut kit = read(&place.client_file("kit.json"));
            if let Some(fields) = kit.as_object_mut() {
                fields.remove("outdated_at");
            }
            kit["saved_at"] = json!(super::now());
            kit["label"] = json!(label);
            write(&place.client_file("kit.json"), &kit)?;
            let name = |path: &Path| {
                path.file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .to_string()
            };
            let file = name(&saved.path);
            let mut said = vec![filled(
                "The Recovery Kit is saved on the USB key as {file}.",
                &[("file", &Technical(&file))],
            )];
            if let Some(kept) = &saved.kept {
                said.push(filled(
                    "The USB key already had a different Recovery Kit with this name. It may belong to another family, or be one you saved earlier or with another passphrase. It is now stored as {kept}, and a restore still finds it.",
                    &[("kept", &Technical(name(kept)))],
                ));
            }
            said.push("You can unplug the USB key now. Store it away from your server, and remember the passphrase: without it nobody can open the Recovery Kit.".to_string());
            json!({"state": "completed", "at": super::now(), "message": sentences(said)})
        }
        Err(e) => json!({"state": "failed", "at": super::now(), "message": e.to_string()}),
    };
    write(&place.client_file("kit-result.json"), &result)
}

fn kit_saved(place: &Place, asked: &Value) -> Result<(kit::Saved, String)> {
    let invite = client::paired(place)
        .ok_or_else(|| Error::new("Connect your server to a Family Nest first"))?;
    let wanted = asked["drive"].as_str().unwrap_or("");
    let drive = crate::cards::drives::plugged_in()?
        .into_iter()
        .find(|d| d.path == wanted && d.removable && !d.system)
        .ok_or_else(|| {
            Error::new("This USB key is no longer connected. Connect it and choose it again")
        })?;
    let (mount, ours) = match &drive.mount {
        Some(mount) => (mount.clone(), false),
        None => (mounted_for_kit(&drive)?, true),
    };
    let saved = kit::save(
        &invite,
        &place.nest,
        asked["passphrase"].as_str().unwrap_or(""),
        &mount,
    );
    if ours {
        let _ = common::command(&["sync"], 60);
        let _ = common::command(&["umount", &mount.to_string_lossy()], 60);
        let _ = std::fs::remove_dir(&mount);
    }
    Ok((saved?, drive.label))
}

/// A key that is not mounted, mounted for writing under KIT_MOUNTS (named by its device).
fn mounted_for_kit(drive: &crate::cards::drives::Drive) -> Result<PathBuf> {
    let name = Path::new(&drive.path)
        .file_name()
        .ok_or_else(|| Error::new("Linux shows no device name for this USB key"))?;
    let mount = Path::new(KIT_MOUNTS).join(name);
    std::fs::create_dir_all(&mount).map_err(|e| {
        Error::new(&filled(
            "NekoServer couldn't make the folder {folder}: {error}",
            &[("folder", &Technical(mount.display())), ("error", &e)],
        ))
    })?;
    match common::command(
        &[
            "mount",
            "-o",
            "nosuid,nodev,noexec",
            &drive.path,
            &mount.to_string_lossy(),
        ],
        60,
    ) {
        Ok((0, _)) => Ok(mount),
        _ => {
            let _ = std::fs::remove_dir(&mount);
            Err(Error::new("NekoServer couldn't open the USB key. It may not be formatted as FAT, exFAT or ext4. Try another USB key"))
        }
    }
}

/// "I keep the kit on paper" (or in a password manager): recorded with the day, so Needs
/// attention no longer says no kit is kept. A USB save beside it is kept; a new pairing
/// with another slot makes it outdated (paired_with).
fn kit_kept(place: &Place, request: &Value) -> Result<Value> {
    client::paired(place)
        .ok_or_else(|| Error::new("Connect your server to a Family Nest first"))?;
    let how = match request["how"].as_str() {
        Some(how @ ("paper" | "password_manager")) => how,
        _ => {
            return Err(Error::new(
                "Choose where you store the Recovery Kit: on paper, or in a password manager",
            ))
        }
    };
    let mut kit = read(&place.client_file("kit.json"));
    if let Some(fields) = kit.as_object_mut() {
        fields.remove("outdated_at");
    }
    kit["kept_elsewhere_at"] = json!(super::now());
    kit["how"] = json!(how);
    write(&place.client_file("kit.json"), &kit)?;
    Ok(ok(
        "Saved. Store the Recovery Kit away from your server, where only you can find it.",
    ))
}

/// The Recovery Kit as text, for a password manager or paper.
fn kit_text(place: &Place) -> Result<Value> {
    let invite = client::paired(place)
        .ok_or_else(|| Error::new("Connect your server to a Family Nest first"))?;
    Ok(json!({"ok": true, "kit": invite.to_text()}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn place(root: &Path) -> Place {
        Place::from_settings(&json!({"data_mount": root.display().to_string(), "mounts": root.join("mounts").display().to_string(),
            "client": {"enabled": true}, "tailscale": root.join("no-tailscale").display().to_string()})).unwrap()
    }

    #[test]
    fn an_invite_naming_this_server_itself_is_never_paired() {
        use std::os::unix::fs::PermissionsExt;
        let root =
            crate::testkit::temp_dir().join(format!("neko-pair-self-{}", std::process::id()));
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        let tailscale = root.join("no-tailscale");
        std::fs::write(&tailscale, "#!/bin/sh\necho 100.101.102.103\n").unwrap();
        std::fs::set_permissions(&tailscale, std::fs::Permissions::from_mode(0o755)).unwrap();
        let invite = crate::nest::invite::tests::sample().to_text();
        let refused = paired_with(&p, &invite).unwrap_err().to_string();
        assert_eq!(refused, client::AT_THIS_SERVER);
        assert!(!p.pairing_file().exists());
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_job_for_another_nest_is_asked_about_by_its_own_service() {
        // A restore from the second nest runs as nekoserver-nest@restore.n2.service: the
        // page that settles cut-off jobs asks about that service, as it was started.
        let first = place(Path::new("/nonexistent"));
        assert_eq!(unit(&first, "restore"), "nekoserver-nest@restore.service");
        assert_eq!(
            unit(&first.for_nest("n2"), "restore"),
            "nekoserver-nest@restore.n2.service"
        );
        let source = include_str!("page.rs");
        let settle = &source[source.find("fn settle_cut_off_jobs(").unwrap()..];
        let settle = &settle[..settle.find("\n}\n").unwrap()];
        assert!(settle.contains("job_at_work(&unit(its, job))"));
        // The host's slot job is one for the whole server, whichever nest is looked at.
        assert!(settle.contains("(place.host_file(\"slot-result.json\"), \"slot\", &host)"));
    }

    #[test]
    fn a_restore_holding_its_lock_is_never_settled_as_cut_off() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-settle-{}", std::process::id()));
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        let mark = json!({"state": "running", "started_at": super::super::now() - 600});
        write(&p.client_file("restore.json"), &mark).unwrap();
        let held = crate::testkit::lock_now(&p.client_file("restore.lock"));
        settle_cut_off_jobs(&p);
        assert_eq!(read(&p.client_file("restore.json"))["state"], "running");
        drop(held);
        settle_cut_off_jobs(&p);
        assert_eq!(read(&p.client_file("restore.json"))["state"], "failed");
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_look_inside_is_refused_while_one_is_at_work() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-browse-{}", std::process::id()));
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        let mark = json!({"running": true, "at": super::super::now(), "path": "/srv"});
        write(&p.client_file("browse.json"), &mark).unwrap();
        let refused = browse(&p, &json!({"snapshot": "ab12", "path": "/home"})).unwrap_err();
        assert!(refused.to_string().contains("still reading"), "{refused}");
        assert_eq!(read(&p.client_file("browse.json")), mark);
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn folders_are_checked() {
        // Not under /tmp, which is never backed up.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-page-{}", std::process::id()));
        let photos = root.join("share/Photos");
        std::fs::create_dir_all(&photos).unwrap();
        let p = place(&root);
        assert_eq!(
            valid_folder(&p, &format!("{}/", photos.display())).unwrap(),
            photos
        );
        assert!(valid_folder(&p, "share/Photos").is_err());
        assert!(valid_folder(&p, "/proc/1").is_err());
        // The folders a restore refuses are refused here too.
        assert!(valid_folder(&p, "/root/Documents").is_err());
        assert!(valid_folder(&p, "/etc").is_err());
        assert!(valid_folder(&p, "/").is_err());
        assert!(valid_folder(&p, &root.join("missing").display().to_string()).is_err());
        assert!(valid_folder(&p, &root.join("nest/private").display().to_string()).is_err());
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_folder_on_a_drive_that_is_away_never_blocks_the_other_settings() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-settings-{}", std::process::id()));
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        let away = root.join("usb/Photos").display().to_string();
        write(
            &p.client_file("settings.json"),
            &json!({"folders": [away], "time": "02:00"}),
        )
        .unwrap();
        client_settings(&p, &json!({"folders": [away], "time": "03:00"})).unwrap();
        let saved = read(&p.client_file("settings.json"));
        assert_eq!(
            (saved["folders"][0].as_str(), saved["time"].as_str()),
            (Some(&*away), Some("03:00"))
        );
        // A new folder that is not there is still refused.
        let new = root.join("usb/Films").display().to_string();
        assert!(client_settings(&p, &json!({"folders": [away, new], "time": "03:00"})).is_err());
        // A slot size that is refused keeps the whole change out.
        assert!(client_settings(
            &p,
            &json!({"folders": [away], "time": "04:00", "quota_gb": 0})
        )
        .is_err());
        assert_eq!(read(&p.client_file("settings.json"))["time"], "03:00");
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn the_apps_folders_go_by_their_ticks_never_by_the_list() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-ticks-{}", std::process::id()));
        let mut p = place(&root);
        let library = root.join("photos/immich-library");
        p.settings["app_folders"] = json!({"photos": library});
        std::fs::create_dir_all(&library).unwrap();
        std::fs::create_dir_all(p.client()).unwrap();
        let saved = || read(&p.client_file("settings.json"));
        let shown = || app_folders_shown(&p, &saved());
        // Typed by hand before the ticks: ticked, and off the list at the next save, also
        // from a page opened before this release.
        write(
            &p.client_file("settings.json"),
            &json!({"folders": [library], "time": "02:00"}),
        )
        .unwrap();
        client_settings(&p, &json!({"folders": [library], "time": "02:00"})).unwrap();
        assert_eq!(saved()["folders"], json!([]));
        assert_eq!(shown()[0]["chosen"], true);
        // Unticked, and still so after a save that says nothing of the ticks.
        let unticked = json!({"folders": [], "time": "02:00", "opted_out": ["photos"]});
        client_settings(&p, &unticked).unwrap();
        assert_eq!(shown()[0]["chosen"], false);
        client_settings(&p, &json!({"folders": [], "time": "03:00"})).unwrap();
        assert_eq!(shown()[0]["chosen"], false);
        // Refused while a folder on the list holds them.
        let holds =
            json!({"folders": [root.join("photos")], "time": "02:00", "opted_out": ["photos"]});
        let refused = client_settings(&p, &holds).unwrap_err().to_string();
        assert!(refused.contains("holds your photos"), "{refused}");
        let unknown = json!({"folders": [], "opted_out": ["films"]});
        assert!(client_settings(&p, &unknown).is_err());
        // Ticked again.
        client_settings(&p, &json!({"folders": [], "opted_out": []})).unwrap();
        assert_eq!(shown()[0]["chosen"], true);
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_slot_only_grows_and_is_removed_by_its_name() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-slot-change-{}", std::process::id()));
        let p = Place::from_settings(&json!({"data_mount": root.display().to_string(),
            "mounts": root.join("mounts").display().to_string(), "host": {"enabled": true}}))
        .unwrap();
        write(
            &p.host_file("slots.json"),
            &json!({"slots": [{"id": "nest-aa", "name": "Amy", "quota_gb": 10}]}),
        )
        .unwrap();
        let refused = |request: Value| slot_change(&p, &request).unwrap_err().to_string();
        assert!(
            refused(json!({"slot": "nest-aa", "change": "grow", "quota_gb": 10}))
                .contains("above this space's 10 GB")
        );
        assert!(
            refused(json!({"slot": "nest-aa", "change": "remove", "confirm": "amy"}))
                .contains("Type the name of the space")
        );
        assert!(
            refused(json!({"slot": "nest-zz", "change": "remove", "confirm": "Amy"}))
                .contains("This space is no longer on your server")
        );
        assert!(refused(json!({"slot": "nest-aa", "change": "shrink"})).contains("not supported"));
        // Nothing was asked of the slot job.
        assert!(!p.host_file("slot-request.json").exists());
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_new_pairing_starts_clean_and_waits_for_a_backup_at_work() {
        // The kit saved earlier holds the old invite, which no longer reaches the backups.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-pair-kit-{}", std::process::id()));
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        write(&p.client_file("kit.json"), &json!({"saved_at": 1})).unwrap();
        let invite = crate::nest::invite::tests::sample().to_text();
        // Not while a backup to the old nest is at work, except while it waits to try again.
        let held = crate::testkit::lock_now(&p.client_file("backup.lock"));
        write(
            &p.client_file("status.json"),
            &json!({"state": "uploading"}),
        )
        .unwrap();
        assert!(paired_with(&p, &invite).is_err());
        write(
            &p.client_file("status.json"),
            &json!({"state": "waiting_retry"}),
        )
        .unwrap();
        write(&p.client_file("restore-original.json"), &json!({})).unwrap();
        paired_with(&p, &invite).unwrap();
        drop(held);
        // The kit of the old slot is noted as from before this pairing.
        assert_eq!(read(&p.client_file("kit.json")), json!({"outdated_at": 1}));
        assert!(!p.client_file("restore-original.json").exists());
        // The same invite or Recovery Kit pasted again keeps the history and the kit.
        write(
            &p.client_file("kit.json"),
            &json!({"saved_at": "2026-12-02"}),
        )
        .unwrap();
        write(
            &p.client_file("status.json"),
            &json!({"last_success": {"at": 5}}),
        )
        .unwrap();
        paired_with(&p, &invite).unwrap();
        assert!(p.client_file("kit.json").exists());
        assert_eq!(read(&p.client_file("status.json"))["last_success"]["at"], 5);
        std::fs::remove_dir_all(&root).unwrap();
    }

    /// "I keep it on paper" is recorded with its day and ends the note of a kit from before
    /// the pairing; anything but paper or a password manager is refused.
    #[test]
    fn a_kit_kept_on_paper_is_recorded() {
        let root = crate::testkit::temp_dir().join(format!("neko-kit-kept-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        assert!(kit_kept(&p, &json!({"how": "paper"})).is_err()); // not paired
        paired_with(&p, &crate::nest::invite::tests::sample().to_text()).unwrap();
        write(&p.client_file("kit.json"), &json!({"outdated_at": 5})).unwrap();
        assert!(kit_kept(&p, &json!({"how": "drawer"})).is_err());
        kit_kept(&p, &json!({"how": "password_manager"})).unwrap();
        let kit = read(&p.client_file("kit.json"));
        assert!(kit["kept_elsewhere_at"].is_u64() && kit.get("outdated_at").is_none());
        assert_eq!(kit["how"], "password_manager");
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn the_invite_of_a_nest_already_paired_is_not_paired_as_one_more() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-pair-twice-{}", std::process::id()));
        let first = place(&root);
        std::fs::create_dir_all(first.client()).unwrap();
        let invite = crate::nest::invite::tests::sample().to_text();
        paired_with(&first, &invite).unwrap();
        let second = first.for_nest("n2");
        std::fs::create_dir_all(second.client()).unwrap();
        let refused = paired_with(&second, &invite).unwrap_err().to_string();
        assert!(
            refused.contains("your server already backs up there"),
            "{refused}"
        );
        assert!(!second.pairing_file().exists());
        // The same nest's invite pasted again is kept as it was.
        paired_with(&first, &invite).unwrap();
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_nest_is_forgotten_while_its_backup_waits_to_try_again() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("target/nest-forget-{}", std::process::id()));
        let p = place(&root).for_nest("n2");
        std::fs::create_dir_all(p.client()).unwrap();
        let held = crate::testkit::lock_now(&p.client_file("backup.lock"));
        write(
            &p.client_file("status.json"),
            &json!({"state": "uploading"}),
        )
        .unwrap();
        assert!(forget(&p).is_err());
        write(
            &p.client_file("status.json"),
            &json!({"state": "waiting_retry"}),
        )
        .unwrap();
        forget(&p).unwrap();
        assert!(!p.client().exists());
        drop(held);
        std::fs::remove_dir_all(&root).unwrap();
    }

    /// A restore from a nest at work: its folder and marks are what the restore writes to,
    /// so neither "Stop backing up to" that nest nor pairing it with another nest goes on.
    #[test]
    fn a_nest_is_neither_forgotten_nor_paired_again_while_a_restore_from_it_runs() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-forget-restore-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let first = place(&root);
        std::fs::create_dir_all(first.client()).unwrap();
        let p = first.for_nest("n2");
        std::fs::create_dir_all(p.client()).unwrap();
        let mark = json!({"state": "running", "started_at": super::super::now() - 600});
        write(&p.client_file("restore.json"), &mark).unwrap();
        let held = crate::testkit::lock_now(&p.client_file("restore.lock"));
        let refused = forget(&p).unwrap_err().to_string();
        assert!(
            refused.contains("A restore from this nest is running"),
            "{refused}"
        );
        assert!(p.client_file("restore.json").exists());
        let invite = crate::nest::invite::tests::sample().to_text();
        let refused = paired_with(&p, &invite).unwrap_err().to_string();
        assert!(
            refused.contains("A restore from this nest is running"),
            "{refused}"
        );
        assert_eq!(read(&p.client_file("restore.json")), mark);
        assert!(!p.pairing_file().exists());
        // Once it has finished, both go on.
        drop(held);
        write(
            &p.client_file("restore.json"),
            &json!({"state": "completed"}),
        )
        .unwrap();
        paired_with(&p, &invite).unwrap();
        forget(&p).unwrap();
        assert!(!p.client().exists());
        std::fs::remove_dir_all(&root).unwrap();
    }

    /// The whole restore point is restored only when the page says "everything": no folder
    /// named (a redraw that ticked every box, or folders the check dropped) is refused, as
    /// is a restore point the nest no longer has.
    #[test]
    fn a_restore_names_its_folders_or_everything_and_a_point_the_nest_has() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-restore-asked-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let p = place(&root);
        std::fs::create_dir_all(p.client()).unwrap();
        let listed = json!({"at": 1, "snapshots": [{"id": "aa11", "short_id": "aa"}]});
        write(&p.client_file("snapshots.json"), &listed).unwrap();
        let into = root.join("restored").display().to_string();
        let asked = |request: Value| restore(&p, &request).map_err(|e| e.to_string());
        let refused = asked(json!({"snapshot": "aa11", "target": into, "paths": []})).unwrap_err();
        assert!(refused.contains("Select the folders"), "{refused}");
        let refused =
            asked(json!({"snapshot": "aa11", "target": into, "paths": ["photos"]})).unwrap_err();
        assert!(refused.contains("Select the folders"), "{refused}");
        let refused =
            asked(json!({"snapshot": "aa11", "target": into, "paths": ["/x"], "everything": true}))
                .unwrap_err();
        assert!(refused.contains("Select the folders"), "{refused}");
        let refused =
            asked(json!({"snapshot": "bb22", "target": into, "paths": ["/x"]})).unwrap_err();
        assert!(refused.contains("no longer at the nest"), "{refused}");
        assert!(!p.client_file("restore-request.json").exists());
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn switched_off_says_so() {
        let off = json!({"nest": {"host": {"enabled": false}, "client": {"enabled": false}}});
        let answer = answer(&off, "nest_state", &json!({}));
        assert_eq!(answer["ok"], false);
        assert!(answer["message"].as_str().unwrap().contains("switched off"));
    }

    #[test]
    fn not_set_up_yet_says_it_waits_for_tailscale_not_that_it_is_off() {
        for cfg in [json!({}), json!({"nest": {}})] {
            let answer = answer(&cfg, "nest_state", &json!({}));
            assert_eq!(answer["ok"], false);
            let message = answer["message"].as_str().unwrap();
            assert!(
                message.contains("switched on") && message.contains("Tailscale"),
                "{message}"
            );
        }
    }
}
