//! Family Nest: this home's chosen folders backed up to a family member's
//! NekoServer, in another house, over Tailscale; and room on this server for theirs.
//!
//! Two sides, either or both on one server:
//!
//! - The **host** keeps slots for family members. Each slot is a disk image of the size
//!   the host chose (a hard limit: a full slot cannot fill the drive it is on), mounted
//!   under `/srv/nekoserver-nest/<slot>`, holding one restic repository. rest-server
//!   serves them in append-only mode on this server's Tailscale address only
//!   (compose/family-nest.yaml), each slot with its own login that reaches its own
//!   repository only. Old backups are removed here, by the host's maintenance job, with a
//!   key of its own (`host.rs`): a family member's login can add backups, never delete one.
//! - The **client** backs up the folders chosen on the dashboard to its slot, on its
//!   schedule or when "Back up now" is pressed, retries a broken connection by itself, and
//!   restores a backup into a folder of its own (`client.rs`).
//!
//! The work is done by the runtime's `nest` command, as root, in the templated service
//! `nekoserver-nest@<job>.service` (modules/family_nest.py): `tick` (every 10 minutes:
//! starts `client-tick` and `host-tick`, a backup or maintenance that is due), `backup`, `check`, `snapshots`, `restore`,
//! `slot`, `preview`, `maintain`, `slot-check` (check.rs), `pair` (setup's restore on a new server), and at every start `mount` (in
//! nekoserver-nest-mount.service, before Docker). The dashboard's page asks the control service,
//! which only reads and writes the files below and starts those services (`page.rs`):
//! the control service cannot reach the network.
//!
//! What is kept where (shared.json "nest"):
//! - `<app SSD>/nest/`: settings and states the page shows (root only, mode 0700);
//! - `<app SSD>/nest/private/`: the client's invite (its Recovery Kit) and the host's
//!   maintenance keys. Never in a log, a status file or the dashboard's readings;
//! - `<media drive>/nekoserver-nest/<slot>.img`: a host's slot images.
use crate::common::{self, Error, Result};
use crate::words::{counted, filled, listed, Forms, How, Technical};
use crate::Args;
use serde_json::Value;
use std::path::{Path, PathBuf};

pub mod check;
pub mod client;
pub mod connect;
pub mod host;
pub mod invite;
pub mod kit;
pub mod library;
pub mod machine;
pub mod page;
pub mod restic;
#[cfg(test)]
mod tests_real;

/// A fact of shared.json's "nest" block (setup reads the same).
pub fn fact(key: &str) -> &'static str {
    common::shared("nest", key)
}

/// This server's own Tailscale IPv4 address, or None when Tailscale does not say it.
pub fn own_address(place: &Place) -> Option<String> {
    let tool = place.settings["tailscale"].as_str().unwrap_or("tailscale");
    let (code, said) = common::probe(&[tool, "ip", "-4"], 20);
    let address = said.lines().next().unwrap_or("").trim().to_string();
    (code == 0 && !address.is_empty()).then_some(address)
}

/// The port of the backup service (shared.json "port").
pub fn port() -> u16 {
    common::SHARED["nest"]["port"]
        .as_u64()
        .and_then(|p| u16::try_from(p).ok())
        .unwrap_or(8765)
}

/// Where everything of the Family Nest is, from its settings (setup writes them:
/// modules/family_nest.py).
#[derive(Debug, Clone)]
pub struct Place {
    /// `<app SSD>/nest`
    pub folder: PathBuf,
    /// Where a host's slot images are: `<media drive>/nekoserver-nest`.
    pub images: PathBuf,
    /// Where each slot is mounted, and the backup service's folder.
    pub mounts: PathBuf,
    /// restic.
    pub restic: PathBuf,
    /// The settings themselves.
    pub settings: Value,
    /// Which nest this home backs up to: "" for the first one (its files where they
    /// always were), "n2", "n3" ... for each nest added.
    pub nest: String,
}

/// The most nests one home backs up to.
pub const MOST_NESTS: usize = 4;

/// A nest's id as the page or a job names it: "" (the first), or "n2" to "n4".
pub fn nest_id(word: &str) -> Option<String> {
    match word {
        "" => Some(String::new()),
        w if w.len() == 2
            && w.starts_with('n')
            && ('2'..='4').contains(&w.chars().nth(1).unwrap_or('0')) =>
        {
            Some(w.to_string())
        }
        _ => None,
    }
}

/// "backup" or "backup.n2": the job and the nest it is for.
pub fn job_and_nest(word: &str) -> Option<(&str, String)> {
    let (job, nest) = word.split_once('.').unwrap_or((word, ""));
    Some((job, nest_id(nest)?))
}

impl Place {
    pub fn from_settings(settings: &Value) -> Result<Place> {
        let data = common::mount_path(settings["data_mount"].as_str().unwrap_or(""))?;
        let media = settings["media_mount"].as_str().unwrap_or("");
        let images = match media {
            "" => data.join(fact("images")),
            m => common::mount_path(m)?.join(fact("images")),
        };
        let mounts = PathBuf::from(settings["mounts"].as_str().unwrap_or(fact("mounts")));
        Ok(Place {
            folder: data.join(fact("folder")),
            images,
            mounts,
            restic: PathBuf::from(settings["restic"].as_str().unwrap_or("/usr/bin/restic")),
            settings: settings.clone(),
            nest: String::new(),
        })
    }
    /// The same place, for nest `nest` ("" the first).
    pub fn for_nest(&self, nest: &str) -> Place {
        Place {
            nest: nest.to_string(),
            ..self.clone()
        }
    }
    /// The nests this home is paired with, the first ("") always listed first.
    pub fn nests(&self) -> Vec<String> {
        let mut found = vec![String::new()];
        found.extend(
            (2..=MOST_NESTS)
                .map(|n| format!("n{n}"))
                .filter(|id| self.for_nest(id).pairing_file().exists()),
        );
        found
    }
    /// This nest's pairing (the invite, private).
    pub fn pairing_file(&self) -> PathBuf {
        match self.nest.as_str() {
            "" => self.private().join("client.json"),
            id => self.private().join(format!("client-{id}.json")),
        }
    }
    pub fn private(&self) -> PathBuf {
        self.folder.join("private")
    }
    pub fn client(&self) -> PathBuf {
        match self.nest.as_str() {
            "" => self.folder.join("client"),
            id => self.folder.join(format!("client-{id}")),
        }
    }
    pub fn host(&self) -> PathBuf {
        self.folder.join("host")
    }
    pub fn cache(&self) -> PathBuf {
        self.folder.join("cache")
    }
    /// The file the client's job writes for the page (status.json, check.json, ...).
    pub fn client_file(&self, name: &str) -> PathBuf {
        self.client().join(name)
    }
    pub fn host_file(&self, name: &str) -> PathBuf {
        self.host().join(name)
    }
    pub fn host_enabled(&self) -> bool {
        self.settings["host"]["enabled"] == true
    }
    pub fn client_enabled(&self) -> bool {
        self.settings["client"]["enabled"] == true
    }
    /// Make the folders, root only.
    pub fn prepare(&self) -> Result<()> {
        for folder in [
            self.folder.clone(),
            self.private(),
            self.client(),
            self.host(),
            self.cache(),
        ] {
            common::directory(&folder, 0o700)?;
        }
        Ok(())
    }
}

/// A JSON file of the nest (an empty object when it is not there or not readable).
pub fn read(path: &Path) -> Value {
    common::json(path, 4_000_000)
}

/// Write a JSON file of the nest, root only, all at once.
pub fn write(path: &Path, v: &Value) -> Result<()> {
    common::atomic_json(path, v)
}

/// `nekoserver-runtime nest --config <settings> --job <job>`
pub fn run(args: &Args) -> Result<()> {
    common::require_root()?;
    let settings = common::json(&args.path("config")?, 64_000);
    if settings.as_object().is_none_or(|o| o.is_empty()) {
        return Err(Error::new(
            "Family Nest's settings are missing. Run setup again: sudo bash install.sh",
        ));
    }
    let (job, nest) = job_and_nest(args.get("job")?)
        .ok_or_else(|| Error::new("NekoServer doesn't know this Family Nest task"))?;
    let place = Place::from_settings(&settings)?.for_nest(&nest);
    place.prepare()?;
    match job {
        "tick" => tick(&place),
        "client-tick" => client::tick(&place),
        "host-tick" => host::tick(&place),
        "backup" => client::backup_now(&place),
        "check" => client::check(&place),
        "snapshots" => client::snapshots(&place),
        "browse" => client::browse(&place),
        "restore" => client::restore(&place),
        "slot" => host::slot_requested(&place),
        "preview" => host::preview_requested(&place),
        "maintain" => host::maintain_now(&place),
        "slot-check" => check::run(&place),
        "mount" => {
            host::forget_unfinished(&place);
            host::mount_all(&place, false)
        }
        "pair" => page::pair_requested(&place),
        "kit" => page::kit_requested(&place),
        _ => Err(Error::new("NekoServer doesn't know this Family Nest task")),
    }
}

/// Every 10 minutes: this home's side and the nest's side each in a job of its own, so a
/// backup waiting hours to try again never holds up the nest's mounting and tidy-up (nor
/// the other way round), and one side failing never stops the other. A side whose job is
/// still at work is left as it is.
fn tick(place: &Place) -> Result<()> {
    // One job for each nest this home backs up to (a long backup to one never holds up
    // another), and one for the nest's own side.
    let mut sides: Vec<(bool, String)> = place
        .nests()
        .into_iter()
        .map(|nest| match nest.as_str() {
            "" => (place.client_enabled(), "client-tick".to_string()),
            id => (place.client_enabled(), format!("client-tick.{id}")),
        })
        .collect();
    sides.push((place.host_enabled(), "host-tick".to_string()));
    let mut failed = vec![];
    for (_, job) in sides.iter().filter(|(on, _)| *on) {
        let unit = format!("{}{job}.service", fact("unit"));
        if common::probe(&["systemctl", "start", "--no-block", &unit], 30).0 != 0 {
            failed.push(unit);
        }
    }
    match failed.is_empty() {
        true => Ok(()),
        false => Err(Error::new(&filled(
            "NekoServer couldn't start {units}",
            &[("units", &listed(failed.iter().map(Technical), How::And))],
        ))),
    }
}

/// "HH:MM" as minutes after midnight, or None.
pub fn minutes(time: &str) -> Option<u32> {
    let (h, m) = time.split_once(':')?;
    let (h, m) = (h.parse::<u32>().ok()?, m.parse::<u32>().ok()?);
    (h < 24 && m < 60 && time.len() == 5).then_some(h * 60 + m)
}

/// Today on this server's clock, as ("2026-11-30", minutes after midnight).
pub fn local_now() -> (String, u32) {
    use chrono::Timelike;
    let now = chrono::Local::now();
    (
        now.format("%Y-%m-%d").to_string(),
        now.hour() * 60 + now.minute(),
    )
}

/// The last tick of a day: the timer looks every 10 minutes (:00, :10 ... :50).
const LAST_TICK: u32 = 23 * 60 + 50;

/// Whether a daily job at `time` is due: its time has come today, and it has not run
/// today yet (`last_day`). A day the server was off is not caught up twice: the next
/// tick runs it once. A time after the day's last tick (23:51 to 23:59) is run at that
/// tick: no tick comes after it, and the one at 00:00 belongs to the next day, so
/// otherwise a backup set for 23:55 would never run.
pub fn daily_due(time: &str, last_day: &str, today: &(String, u32)) -> bool {
    match minutes(time) {
        Some(at) => today.1 >= at.min(LAST_TICK) && last_day != today.0,
        None => false,
    }
}

/// Seconds since 1970, as the files store times.
pub fn now() -> u64 {
    common::now() as u64
}

/// A number of bytes as a drive's box says it: "1.4 GB", "500 GB". The dashboard (`bytes`
/// in app.js) and setup (`size_words` in translatable.py) round the same way: one drive has
/// one size (tests/fixtures/sizes.json).
pub fn size_words(bytes: u64) -> String {
    const UNITS: [&str; 5] = ["bytes", "KB", "MB", "GB", "TB"];
    let mut value = bytes as f64;
    let mut unit = 0;
    while value >= 1000.0 && unit < UNITS.len() - 1 {
        value /= 1000.0;
        unit += 1;
    }
    match unit {
        0 => counted(bytes, &Forms::new("{count} byte", "{count} bytes"), &[]),
        _ if value >= 100.0 => format!("{value:.0} {}", UNITS[unit]),
        _ => format!("{value:.1} {}", UNITS[unit]),
    }
}

#[cfg(test)]
mod tests {

    #[test]
    fn a_job_names_the_nest_it_is_for() {
        assert_eq!(job_and_nest("backup"), Some(("backup", String::new())));
        assert_eq!(
            job_and_nest("backup.n2"),
            Some(("backup", "n2".to_string()))
        );
        assert_eq!(
            job_and_nest("client-tick.n4"),
            Some(("client-tick", "n4".to_string()))
        );
        for bad in [
            "backup.n5",
            "backup.n1",
            "backup.x",
            "backup.n2.n3",
            "backup.../x",
        ] {
            assert_eq!(job_and_nest(bad), None, "{bad}");
        }
    }

    #[test]
    fn each_nest_keeps_its_own_files_and_the_first_keeps_where_they_were() {
        let place =
            Place::from_settings(&serde_json::json!({"data_mount": "/srv/nekoserver"})).unwrap();
        assert_eq!(
            place.client(),
            Path::new("/srv/nekoserver")
                .join(fact("folder"))
                .join("client")
        );
        assert!(place.pairing_file().ends_with("private/client.json"));
        let second = place.for_nest("n2");
        assert!(second.client().ends_with("client-n2"));
        assert!(second.pairing_file().ends_with("private/client-n2.json"));
        assert_eq!(place.nests(), [""]); // nothing paired on this machine
    }
    use super::*;

    #[test]
    fn times_and_days() {
        assert_eq!(minutes("02:00"), Some(120));
        assert_eq!(minutes("23:59"), Some(1439));
        assert_eq!(minutes("24:00"), None);
        assert_eq!(minutes("2:00"), None);
        let today = ("2026-11-30".to_string(), 125);
        assert!(daily_due("02:00", "2026-11-29", &today));
        assert!(!daily_due("02:00", "2026-11-30", &today));
        assert!(!daily_due("03:00", "2026-11-29", &today));
        assert!(!daily_due("off", "", &today));
        // 23:55 runs at the 23:50 tick, the day's last; nothing earlier runs early.
        let late = ("2026-11-30".to_string(), 23 * 60 + 50);
        assert!(daily_due("23:55", "2026-11-29", &late));
        assert!(!daily_due("23:55", "2026-11-30", &late));
        let before = ("2026-11-30".to_string(), 23 * 60 + 40);
        assert!(!daily_due("23:45", "2026-11-29", &before));
    }

    #[test]
    fn sizes_in_words() {
        // The table setup (tests/test_one_size.py) and the dashboard are checked with too.
        let sizes: Vec<(u64, String)> =
            serde_json::from_str(include_str!("../../../tests/fixtures/sizes.json")).unwrap();
        for (bytes, words) in sizes {
            assert_eq!(size_words(bytes), words, "{bytes}");
        }
    }
}
