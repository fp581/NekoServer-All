//! The real server, as "Prepare to switch off" uses it (the tests give a stand-in).
use super::{
    close::{self, Which},
    fact,
    note::Power,
    waits, Machine,
};
use crate::{
    app_snapshot, backup,
    clean_stop::{self, Control},
    collect,
    common::{self, Error, ErrorKind, Result},
    drives, media,
    words::{filled, Technical},
};
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    path::{Path, PathBuf},
    thread,
    time::{Duration, SystemTime},
};

/// Seconds a service gets to start or stop: Docker closes the containers that are not
/// NekoServer's itself, and waits for its drives when it starts.
const SERVICE_SECS: u64 = 300;
/// Seconds a drive gets to write out what the server still holds in memory for it.
const WRITE_OUT_SECS: u64 = 1800;
/// Seconds a quick question to the system may take.
const ASK_SECS: u64 = 30;
/// The SMART attribute that counts errors on a SATA drive's cable.
const CABLE_ERRORS: u64 = 199;
/// The disks the list of new or missing disks is not about.
const BESIDE: [&str; 1] = ["offline_backup"];

pub(super) struct Server {
    cfgpath: PathBuf,
    cfg: Value,
}
impl Server {
    pub(super) fn new(cfgpath: &Path) -> Result<Server> {
        let cfg = common::json(cfgpath, 2_000_000);
        common::unlooked_mount_path(close::text(&cfg, "data_mount"))?;
        Ok(Server {
            cfgpath: cfgpath.to_path_buf(),
            cfg,
        })
    }
    fn data(&self) -> &Path {
        Path::new(close::text(&self.cfg, "data_mount"))
    }
    fn inspected(&self) -> Result<Value> {
        let listed = app_snapshot::docker(&[
            "ps",
            "-aq",
            "--no-trunc",
            "--filter",
            "label=com.docker.compose.project",
        ])?;
        let ids: Vec<&str> = listed.split_whitespace().collect();
        if ids.is_empty() {
            return Ok(json!([]));
        }
        let mut inspect = vec!["inspect"];
        inspect.extend(ids);
        Ok(serde_json::from_str(&app_snapshot::docker(&inspect)?)?)
    }
    /// The drives of the settings something of NekoServer's is on: their keys.
    fn drive_keys(&self) -> Vec<String> {
        let mut keys = vec!["data_ssd".to_string(), "media_hdd".to_string()];
        keys.extend(common::drives_watched(&self.cfg));
        keys
    }
    fn folder_of(&self, key: &str) -> Option<PathBuf> {
        let mount = match key {
            "data_ssd" => "data_mount",
            "media_hdd" => "media_mount",
            extra => return common::drive_folder(&self.cfg, extra),
        };
        common::unlooked_mount_path(close::text(&self.cfg, mount)).ok()
    }
}
impl Machine for Server {
    fn boot(&self) -> String {
        let id = fs::read_to_string("/proc/sys/kernel/random/boot_id").unwrap_or_default();
        id.trim().to_string()
    }
    fn uptime(&self) -> f64 {
        collect::uptime().unwrap_or(0.0)
    }
    fn now(&self) -> f64 {
        common::now()
    }
    fn clock_is_right(&self) -> bool {
        let ask = ["timedatectl", "show", "-p", "NTPSynchronized", "--value"];
        common::probe(&ask, ASK_SECS).1.trim() == "yes"
    }
    fn wait(&self, seconds: u64) {
        thread::sleep(Duration::from_secs(seconds));
    }
    fn units(&self, states: &str) -> Result<Vec<String>> {
        let state = format!("--state={states}");
        let ask = [
            "systemctl",
            "list-units",
            "--plain",
            "--no-legend",
            &state,
            "nekoserver-*",
        ];
        let (code, listed) = common::command(&ask, ASK_SECS)?;
        if code != 0 {
            return Err(Error::new("Your server didn't say which tasks are running"));
        }
        let units = listed.lines().filter_map(|l| l.split_whitespace().next());
        Ok(units.map(str::to_string).collect())
    }
    fn systemctl(&self, verb: &str, unit: &str) -> bool {
        common::probe(&["systemctl", verb, unit], SERVICE_SECS).0 == 0
    }
    fn beside_services(&self) -> Option<String> {
        waits::beside_services()
    }
    fn holder(&self) -> Option<String> {
        waits::holder(&self.jobs_lock())
    }
    fn family_backup(&self) -> Option<String> {
        waits::family_backup()
    }
    fn drives_change(&self) -> Option<String> {
        crate::drive_return::drives_job()
    }
    fn hold(&self) -> Result<Option<Vec<File>>> {
        let mut locks = vec![PathBuf::from(*common::OPERATION_LOCK)];
        match backup::guard_data(&self.cfgpath, self.data()) {
            Ok(()) => locks.push(self.jobs_lock()),
            // Without the apps drive no task can run: its lock is on that drive.
            Err(_) if !common::mounted(self.data()) => {}
            Err(e) => return Err(e),
        }
        let mut held = vec![];
        for lock in locks {
            match common::lock(&lock) {
                Ok(file) => held.push(file),
                Err(e) if e.is(ErrorKind::LockBusy) => return Ok(None),
                Err(e) => return Err(e),
            }
        }
        Ok(Some(held))
    }
    fn containers(&self, which: Which) -> Result<Vec<Value>> {
        Ok(close::containers(&self.inspected()?, which))
    }
    fn stop_apps(&self, apps: &[clean_stop::App], again: &dyn Fn() -> Result<()>) -> Result<()> {
        let docker = clean_stop::Docker {
            docker: app_snapshot::docker,
            before_second_stop: again,
        };
        clean_stop::stop_all(&docker, apps).map(drop)
    }
    fn stop(&self, ids: &[&str]) -> Result<()> {
        docker().stop(ids)
    }
    fn state(&self, id: &str) -> Result<Value> {
        docker().state(id)
    }
    fn start(&self, row: &Value, since: f64) -> Result<()> {
        let (project, service) = (close::text(row, "project"), close::text(row, "service"));
        let id = close::text(row, "id");
        // Never stopped by this, and running: left alone.
        let untouched = row["stopping"] != true;
        if untouched && self.state(id).is_ok_and(|state| state["Running"] == true) {
            return Ok(());
        }
        let since = SystemTime::UNIX_EPOCH + Duration::from_secs_f64(since.max(0.0));
        match app_snapshot::restart_container((project, service), id, since)? {
            app_snapshot::Restarted::Unclear(count) => Err(Error::new(&filled(
                "Its container is gone, and {count} others are in its place",
                &[("count", &count)],
            ))),
            _ => Ok(()),
        }
    }
    fn answers(&self, app: &str) -> Option<bool> {
        common::app_port(app).map(|port| media::answers(port).is_some())
    }
    fn drives(&self) -> Vec<Value> {
        let disks = drives::disks(&self.cfg);
        let keys = self.drive_keys();
        let rows = keys.iter().filter_map(|key| {
            let folder = self.folder_of(key)?;
            let own = disks.iter().filter(|disk| disk["drive"] == key.as_str());
            let own: Vec<Value> = own.map(as_noted).collect();
            // Docker waits for these two; an extra drive holds only the apps on it.
            let needed = !drives::extra(key);
            Some(
                json!({"key": key, "words": drives::drive_words(key), "folder": folder,
                "disks": own, "needed": needed}),
            )
        });
        rows.collect()
    }
    fn disks(&self) -> Vec<Value> {
        let disks = drives::disks(&self.cfg);
        let counted = disks
            .iter()
            .filter(|disk| !BESIDE.iter().any(|role| disk["role"] == *role));
        counted.map(as_noted).collect()
    }
    fn in_place(&self, drive: &Value) -> bool {
        let folder = Path::new(close::text(drive, "folder"));
        backup::checked_drive(&self.cfg, close::text(drive, "key"), folder).is_ok()
    }
    fn write_out(&self, folder: &Path) -> Result<()> {
        let shown = folder.to_string_lossy();
        // The filesystem of this folder only; it fails when the drive reports an error.
        let (code, _) = common::command(&["sync", "--file-system", &shown], WRITE_OUT_SECS)?;
        if code == 0 {
            return Ok(());
        }
        Err(Error::new(&filled(
            "Not everything could be saved in {folder}",
            &[("folder", &Technical(shown))],
        )))
    }
    fn cable_errors(&self, disk: &Value) -> Option<u64> {
        let dev = format!("/dev/{}", close::text(disk, "dev"));
        let ask = ["smartctl", "--json", "--attributes", &dev];
        cable_errors_in(&serde_json::from_str(&common::probe(&ask, ASK_SECS).1).ok()?)
    }
    fn power(&self, how: Power) -> bool {
        // -i: a desktop program that asked Linux not to sleep does not keep it on.
        common::probe(&["systemctl", "-i", how.word()], ASK_SECS).0 == 0
    }
}
impl Server {
    pub(super) fn jobs_lock(&self) -> PathBuf {
        self.data().join("installer/recovery.lock")
    }
}
fn docker() -> clean_stop::Docker<'static> {
    clean_stop::Docker {
        docker: app_snapshot::docker,
        before_second_stop: &nothing_first,
    }
}
fn nothing_first() -> Result<()> {
    Ok(())
}
/// What the note keeps of a disk, so a missing one can be named after the start.
fn as_noted(disk: &Value) -> Value {
    json!({"model": disk["model"], "serial": disk["serial"], "size_bytes": disk["size_bytes"],
        "dev": disk["dev"], "drive_words": disk["drive_words"], "role": disk["role"]})
}
fn cable_errors_in(smart: &Value) -> Option<u64> {
    let table = smart["ata_smart_attributes"]["table"].as_array()?;
    let row = table.iter().find(|row| row["id"] == CABLE_ERRORS)?;
    row["raw"]["value"].as_u64()
}
/// Whether the program that prepares, or starts again, is at work.
pub(super) fn at_work() -> bool {
    crate::assist::unit_active(fact("unit"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sata_cables_errors_are_read_and_other_drives_have_none() {
        let smart = json!({"ata_smart_attributes": {"table": [
            {"id": 5, "raw": {"value": 1}}, {"id": 199, "raw": {"value": 12}}]}});
        assert_eq!(cable_errors_in(&smart), Some(12));
        let nvme = json!({"nvme_smart_health_information_log": {}});
        assert_eq!(cable_errors_in(&nvme), None);
    }
    /// The limits fit together: a second try of every app, and Docker closing what is left,
    /// both end long before the page would call the preparation stuck.
    #[test]
    fn docker_gets_longer_to_stop_than_a_container_does() {
        let container: u64 = clean_stop::STOP_LIMIT.parse().unwrap();
        assert!(SERVICE_SECS > 2 * container);
    }
}
