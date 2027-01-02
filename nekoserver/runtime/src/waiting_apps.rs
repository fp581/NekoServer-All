//! The apps setup has not finished bringing back from the backup of a rebuilt server's old
//! apps drive, and keeps stopped until the person has done something: qBittorrent without the
//! VPN its old server used, Immich without its photos, Nextcloud without its files. Nothing is
//! wrong with them and a restart helps none of them, so the dashboard and the phone say what
//! each waits for instead of "stopped". Setup's record of what came back says which they are
//! (bring_back_journal.py).
use crate::{
    common, download_vpn,
    words::{filled, sentences, Technical},
};
use serde_json::{json, Value};
use std::{fs, io::ErrorKind, path::Path};

/// Setup's record, on the apps drive.
const RECORD: &str = "installer/bring-back.json";
const FORMAT: &str = "neko-bring-back-v1";
const RECORD_LIMIT: usize = 1_000_000;
/// The states of a part that setup still has to bring back.
const TO_BRING_BACK: [&str; 2] = ["waiting", "placing"];
/// The states of an app that does not run.
const DOWN: [&str; 4] = ["exited", "created", "dead", "missing"];
/// The field of an app's row that says what it waits for.
pub(crate) const WAITS_FOR: &str = "waits_for";
const SETUP_COMMAND: &str = "sudo bash install.sh";
/// Said with each app whose photos or files the backups leave out meanwhile.
const BACKUPS_WAIT: &str = "Its backups wait too.";
const FOR_VPN: &str = "vpn";
const FOR_PHOTOS: &str = "photos";
const FOR_FILES: &str = "files";
const FOR_SETUP: &str = "setup";

/// Marks the apps that are down and wait for the person (WAITS_FOR). `data`: the apps drive.
pub(crate) fn mark(apps: &mut Value, data: &Path) {
    let record = common::json(&data.join(RECORD), RECORD_LIMIT);
    if record["format"] != FORMAT {
        return;
    }
    for app in apps.as_array_mut().into_iter().flatten() {
        if !DOWN.contains(&app["state"].as_str().unwrap_or("")) {
            continue;
        }
        if let Some(what) = waits_for(app["id"].as_str().unwrap_or(""), &record, data) {
            app[WAITS_FOR] = json!(what);
        }
    }
}
fn waits_for(app: &str, record: &Value, data: &Path) -> Option<&'static str> {
    let state = record["parts"][app]["state"].as_str()?;
    let unfinished = TO_BRING_BACK.contains(&state);
    match app {
        // As setup decides it (download_vpn.py held).
        "qbittorrent" => (state == "back"
            && record["vpn_needed"] == true
            && download_vpn::kept(data).is_none()
            && download_vpn::wanted(data) != Some(false))
        .then_some(FOR_VPN),
        "immich" if unfinished => Some(if record["immich_waited"] == true {
            FOR_PHOTOS
        } else {
            FOR_SETUP
        }),
        "nextcloud" if unfinished => {
            let gone = record["nextcloud_without_files"] == true;
            Some(if record["nextcloud_waited"] == true && !gone {
                FOR_FILES
            } else {
                FOR_SETUP
            })
        }
        _ => None,
    }
}
/// Why a backup leaves Immich's photos out for now, in words; None when they are all back, as
/// setup's record says. A list of the files there are now would take the place of the old
/// server's in the backup, which says what is still to come. An Immich that is to be replaced and
/// still works (its part is "aside") is backed up as always.
pub(crate) fn photos_wait(data: &Path) -> Option<String> {
    let record = match record_of(data) {
        Ok(record) => record,
        Err(file) => {
            return Some(filled(
                "Immich's photos are left out: setup can't read its record, {file} . If they are all back, delete that file",
                &[("file", &file)],
            ))
        }
    };
    let waits = coming_back(&record, "photos", "immich") && state_of(&record, "immich") != "aside";
    waits.then(|| {
        filled(
            "Immich's photos are left out until setup has brought the old ones back. Run setup again in the NekoServer folder: {command}",
            &[("command", &Technical(SETUP_COMMAND))],
        )
    })
}
/// The same for Nextcloud's files.
pub(crate) fn cloud_waits(data: &Path) -> Option<String> {
    let record = match record_of(data) {
        Ok(record) => record,
        Err(file) => {
            return Some(filled(
                "Nextcloud's files are left out: setup can't read its record, {file} . If they are all back, delete that file",
                &[("file", &file)],
            ))
        }
    };
    coming_back(&record, "nextcloud", "nextcloud").then(|| {
        filled(
            "Nextcloud's files are left out until setup has brought the old ones back. Run setup again in the NekoServer folder: {command}",
            &[("command", &Technical(SETUP_COMMAND))],
        )
    })
}
/// Setup's record, empty when there is none; Err with its path when it is there and can't be
/// read: what is still to come back is then not known.
fn record_of(data: &Path) -> std::result::Result<Value, Technical<String>> {
    let path = data.join(RECORD);
    let record = common::json(&path, RECORD_LIMIT);
    let there = !matches!(fs::symlink_metadata(&path), Err(e) if e.kind() == ErrorKind::NotFound);
    if there && record["format"] != FORMAT {
        return Err(Technical(path.display().to_string()));
    }
    Ok(record)
}
fn state_of<'a>(record: &'a Value, part: &str) -> &'a str {
    record["parts"][part]["state"].as_str().unwrap_or("")
}
/// `part` of `app` is still to come back. Nobody waits for an app that was switched off since.
fn coming_back(record: &Value, part: &str, app: &str) -> bool {
    let off = record["switched_off"].as_array();
    record["format"] == FORMAT
        && TO_BRING_BACK.contains(&state_of(record, part))
        && !off.into_iter().flatten().any(|off| off == app)
}
/// Whether qBittorrent waits for its VPN: its alert then speaks for the VPN's own.
pub(crate) fn for_the_vpn(apps: &Value) -> bool {
    let mut rows = apps.as_array().into_iter().flatten();
    rows.any(|app| app[WAITS_FOR] == FOR_VPN)
}
/// The title and the advice of a waiting app's alert; None for an app that waits for nothing.
pub(crate) fn said(app: &Value) -> Option<(String, String)> {
    let (title, detail) = match app[WAITS_FOR].as_str()? {
        FOR_VPN => (
            "{name} waits for your VPN file",
            "Your old server downloaded through a VPN, and its VPN file did not come back from the backup. Add the file on the Apps page, in the card Downloads through a VPN, and {name} starts again. To download without the VPN, select Switch VPN off there.",
        ),
        FOR_PHOTOS => (
            "{name} waits for your old photos",
            "Your albums and people are in the backup, but setup found no backup of the photos themselves. Connect your USB backup drive, then run setup again in the NekoServer folder: {command}. If you have no backup of the photos, setup asks whether to start {name} without them.",
        ),
        FOR_FILES => (
            "{name} waits for your old files",
            "Your accounts, calendars, contacts and shares are in the backup, but the USB backup drive with the files is not connected. Connect it, then run setup again in the NekoServer folder: {command}. If the files are gone, setup asks whether to go on without them.",
        ),
        _ => (
            "{name} is not back from the backup yet",
            "Setup brings it back only when you run it yourself. Run setup in the NekoServer folder on your server: {command}. If setup is running now, let it finish.",
        ),
    };
    let name = app["name"].as_str().unwrap_or("");
    let command = Technical(SETUP_COMMAND);
    let mut detail = filled(detail, &[("name", &name), ("command", &command)]);
    if app[WAITS_FOR] != FOR_VPN {
        detail = sentences([detail, BACKUPS_WAIT.to_string()]);
    }
    Some((filled(title, &[("name", &name)]), detail))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit;
    use std::path::PathBuf;

    fn apps_drive(name: &str, record: &Value) -> PathBuf {
        let data = testkit::temp_dir().join(format!("neko-waiting-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("installer")).unwrap();
        fs::write(data.join(RECORD), record.to_string()).unwrap();
        data
    }
    /// The alerts about apps, with the VPN down, once `app` in `state` was marked.
    fn alerts(app: &str, state: &str, data: &Path) -> Vec<Value> {
        let mut apps = json!([{"id": app, "name": app, "state": state}]);
        mark(&mut apps, data);
        let s = json!({"applications": apps, "download_vpn": {"state": "down"}});
        crate::collect::alerts(&s).as_array().unwrap().clone()
    }

    #[test]
    fn a_waiting_app_says_once_what_it_waits_for() {
        let record = json!({
            "format": FORMAT,
            "parts": {
                "qbittorrent": {"state": "back"},
                "immich": {"state": "waiting"},
                "nextcloud": {"state": "waiting"},
            },
            "vpn_needed": true,
            "immich_waited": true,
            "nextcloud_waited": true,
        });
        let data = apps_drive("each", &record);
        for (app, state, title) in [
            (
                "qbittorrent",
                "created",
                "qbittorrent waits for your VPN file",
            ),
            ("immich", "missing", "immich waits for your old photos"),
            ("nextcloud", "exited", "nextcloud waits for your old files"),
        ] {
            let said = alerts(app, state, &data);
            let about: Vec<&Value> = said
                .iter()
                .filter(|a| a["id"] == format!("app:{app}") || a["id"] == crate::collect::VPN_DOWN)
                .filter(|a| app == "qbittorrent" || a["id"] != crate::collect::VPN_DOWN)
                .collect();
            assert_eq!(about.len(), 1, "{said:?}");
            assert_eq!(about[0]["title"], title);
            assert_eq!(about[0]["level"], "warning");
            let detail = about[0]["detail"].as_str().unwrap();
            assert!(!detail.contains("Restart app"), "{detail}");
            assert!(!detail.contains('{'), "{detail}");
            assert_eq!(
                detail.contains(BACKUPS_WAIT),
                app != "qbittorrent",
                "{detail}"
            );
        }
        fs::remove_dir_all(&data).unwrap();
    }
    #[test]
    fn a_backup_waits_until_the_files_it_lists_are_all_back() {
        let parts = |photos: &str, immich: &str, cloud: &str| {
            json!({"format": FORMAT, "parts": {"photos": {"state": photos},
                "immich": {"state": immich}, "nextcloud": {"state": cloud}}})
        };
        let mut off = parts("waiting", "waiting", "waiting");
        off["switched_off"] = json!(["immich", "nextcloud"]);
        for (record, photos_go, cloud_goes) in [
            (json!({}), true, true),
            (off, true, true),
            (parts("back", "waiting", "back"), true, true),
            (parts("waiting", "waiting", "back"), false, true),
            (parts("placing", "waiting", "without"), false, true),
            (parts("waiting", "aside", "aside"), true, true),
            (parts("back", "back", "waiting"), true, false),
            (parts("back", "back", "placing"), true, false),
        ] {
            let data = apps_drive("lists", &record);
            assert_eq!(photos_wait(&data).is_none(), photos_go, "{record}");
            assert_eq!(cloud_waits(&data).is_none(), cloud_goes, "{record}");
            for said in [photos_wait(&data), cloud_waits(&data)]
                .into_iter()
                .flatten()
            {
                // Both are whole on the Backups page, which cuts a reason at 300 characters.
                assert!(said.len() < 149 && said.contains(SETUP_COMMAND), "{said}");
            }
            fs::remove_dir_all(&data).unwrap();
        }
    }
    #[test]
    fn a_record_that_cannot_be_read_keeps_the_backups_waiting_and_a_deleted_one_does_not() {
        let data = apps_drive("damaged", &json!({"format": "something else"}));
        for damaged in [
            "{\"format\": \"neko-br",
            "",
            "{\"format\": \"something else\"}",
        ] {
            fs::write(data.join(RECORD), damaged).unwrap();
            for said in [photos_wait(&data), cloud_waits(&data)] {
                let said = said.expect(damaged);
                assert!(said.contains(RECORD) && said.contains("delete"), "{said}");
            }
        }
        fs::remove_file(data.join(RECORD)).unwrap();
        assert!(photos_wait(&data).is_none() && cloud_waits(&data).is_none());
        fs::remove_dir_all(&data).unwrap();
    }
    #[test]
    fn every_job_that_lists_the_files_looks_first() {
        let source = include_str!("backup.rs");
        for (job, look, lists) in [
            (
                "pub fn preservation(",
                "waiting_apps::photos_wait(",
                "quick_archive_step(",
            ),
            (
                "pub fn monthly_archive_check(",
                "waiting_apps::photos_wait(",
                "archive_step(",
            ),
            (
                "fn copy_onto_usb(",
                "waiting_apps::photos_wait(",
                "mirror_on(",
            ),
            (
                "fn copy_onto_usb(",
                "waiting_apps::cloud_waits(",
                "cloud_to_usb(",
            ),
        ] {
            let body = &source[source.find(job).unwrap()..];
            let body = &body[..body.find("\n}\n").unwrap()];
            let looked = body.find(look).expect(job);
            assert!(looked < body.find(lists).unwrap(), "{job}");
        }
        // Only the part that waits is left out of the USB copy: the rest of it goes on.
        let copy = &source[source.find("fn copy_onto_usb(").unwrap()..];
        let copy = &copy[..copy.find("\n}\n").unwrap()];
        let looked = copy.find("waiting_apps::cloud_waits(").unwrap();
        assert!(looked < copy.find("copy_newest_secrets(").unwrap());
        assert!(!copy.contains("waiting_apps::photos_wait(&run.data)?"));
    }
    #[test]
    fn an_app_that_waits_for_nothing_is_an_alert_as_before() {
        let record = json!({
            "format": FORMAT,
            "parts": {
                "qbittorrent": {"state": "back"},
                "immich": {"state": "aside"},
                "nextcloud": {"state": "back"},
                "sonarr": {"state": "waiting"},
            },
            "vpn_needed": true,
            "immich_waited": true,
        });
        let data = apps_drive("none", &record);
        // Its VPN file was added since.
        let vpn = download_vpn::folder(&data);
        fs::create_dir_all(&vpn).unwrap();
        fs::write(vpn.join("wg0.conf"), "x").unwrap();
        // The Immich that is to be replaced goes on working: stopped, it is a real alert.
        for app in ["qbittorrent", "immich", "nextcloud", "sonarr"] {
            let said = alerts(app, "exited", &data);
            let title = format!("{app} stopped");
            assert!(said.iter().any(|a| a["title"] == title), "{said:?}");
        }
        fs::remove_dir_all(&data).unwrap();
    }
    #[test]
    fn an_app_only_the_person_can_bring_back_says_so_and_a_running_one_waits_for_nothing() {
        let record = json!({"format": FORMAT, "parts": {"immich": {"state": "waiting"}}});
        let data = apps_drive("person", &record);
        let said = alerts("immich", "missing", &data);
        assert!(said
            .iter()
            .any(|a| a["title"] == "immich is not back from the backup yet"));
        let mut apps = json!([{"id": "immich", "name": "Immich", "state": "running"}]);
        mark(&mut apps, &data);
        assert!(apps[0][WAITS_FOR].is_null());
        fs::remove_dir_all(&data).unwrap();
    }
}
