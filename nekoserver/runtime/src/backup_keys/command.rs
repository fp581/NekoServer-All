//! `nekoserver-runtime backup-keys --config <settings> --job <job>`: the key keeper's jobs.
//!
//! What a job needs comes as JSON on its standard input, because a command line can be read by
//! every login on the server. What it did goes as JSON to its standard output, and holds no
//! secret, with one exception: `sheet-key` makes a recovery key for the page that shows it,
//! and gives it only to a program that reads it through a pipe.
use super::keeper::{Changed, Condition, Keeper, NewLock};
use super::locks::Workshop;
use super::record::{Entry, Kind, Record};
use super::recovery_key::{self, Typed};
use super::secret::Secret;
use super::{login_watch, Drive, Place};
use crate::common::{self, DriveHold, Error, Result};
use crate::Args;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::os::unix::fs::FileTypeExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

const HOME: &str = "/etc/nekoserver-keys";
const LOGINS: &str = "/etc/shadow";
/// In memory: nothing here outlives a restart.
const SCRATCH: &str = "/run/nekoserver-backup-keys";
const LOCK: &str = "/run/nekoserver-backup-keys.lock";
/// A change of the locks on every drive takes a few minutes at most.
const LOCK_WAIT: Duration = Duration::from_secs(30 * 60);
const LAST_CHECK: &str = "last-check.json";
const SETTINGS_LIMIT: usize = 4_000_000;
const REQUEST_LIMIT: u64 = 64 * 1024;
const DRIVE_ANSWERS: u64 = 20;

pub fn run(args: &Args) -> Result<()> {
    common::require_root()?;
    let settings = common::json_from(&args.path("config")?, SETTINGS_LIMIT)?;
    let job = args.get("job")?;
    if !switched_on(&settings) {
        println!("Encrypted backups are switched off, so nothing was done.");
        return Ok(());
    }
    if job == "sheet-key" {
        return print_sheet_key();
    }
    let _lock = common::lock_wait(Path::new(LOCK), LOCK_WAIT)?;
    let (drives, _held) = connected(&settings)?;
    let keeper = Keeper {
        home: PathBuf::from(HOME),
        logins: PathBuf::from(LOGINS),
        workshop: Workshop {
            restic: restic_program(),
            scratch: PathBuf::from(SCRATCH),
        },
        drives,
    };
    if job == "check" {
        return nightly_check(&keeper);
    }
    println!("{}", answer(&keeper, job, &request()?)?);
    Ok(())
}

/// Encrypted backups are still being built: off, unless the settings say true.
fn switched_on(settings: &Value) -> bool {
    settings["encrypted_backups"]["wanted"] == true
}

/// restic's own release where setup put one (family_nest.py), else the system's.
fn restic_program() -> PathBuf {
    let kept = common::SHARED["nest"]["restic_release"]["path"].as_str();
    kept.map(PathBuf::from)
        .filter(|path| path.is_file())
        .unwrap_or_else(|| PathBuf::from("/usr/bin/restic"))
}

/// The backup drives that are mounted where the settings say, and a hold on each: nothing is
/// written to its folder once the drive is gone.
fn connected(settings: &Value) -> Result<(Vec<Drive>, Vec<DriveHold>)> {
    let mut drives = vec![];
    let mut held = vec![];
    for place in Place::ALL {
        let Some(mount) = settings[place.mount_setting()].as_str() else {
            continue;
        };
        let mount = common::unlooked_mount_path(mount)?;
        let found = common::drive_at(&mount, DRIVE_ANSWERS)?.unwrap_or_default();
        // "UUID FSTYPE SOURCE"; a drive without a UUID can't be told from another one.
        let [identity, _, _] = found.split_whitespace().collect::<Vec<_>>()[..] else {
            continue;
        };
        drives.push(Drive {
            place,
            identity: identity.to_string(),
            encrypted: mount.join(place.folder()),
        });
        held.push(common::expect_drive(&mount)?);
    }
    Ok((drives, held))
}

fn request() -> Result<Value> {
    let mut text = String::new();
    std::io::stdin()
        .take(REQUEST_LIMIT)
        .read_to_string(&mut text)?;
    // serde's own error would quote what it could not read.
    serde_json::from_str(&text).map_err(|_| Error::new(NOT_UNDERSTOOD))
}

const NOT_UNDERSTOOD: &str =
    "NekoServer did not understand this request about the keys of the backups";

fn word<'a>(request: &'a Value, key: &str) -> Result<&'a str> {
    request[key]
        .as_str()
        .ok_or_else(|| Error::new(NOT_UNDERSTOOD))
}
fn yes(request: &Value, key: &str) -> Result<bool> {
    request[key]
        .as_bool()
        .ok_or_else(|| Error::new(NOT_UNDERSTOOD))
}

/// A new recovery key, for the page that shows it once. Written nowhere: not to a terminal,
/// not to a file, and not to the journal, which is what a service's output is.
fn print_sheet_key() -> Result<()> {
    let output = std::fs::metadata("/proc/self/fd/1")?.file_type();
    if !output.is_fifo() {
        return Err(Error::new(
            "The recovery key is shown on NekoServer's own page only",
        ));
    }
    println!("{}", json!({"key": recovery_key::new()?.expose()}));
    Ok(())
}

/// Carries out one job of a person and says how it went.
pub fn answer(keeper: &Keeper, job: &str, request: &Value) -> Result<Value> {
    match job {
        "create" => {
            let (drive, name) = asked_repository(keeper, request)?;
            Ok(json!({"repository": keeper.create(drive, name)?}))
        }
        "open" => {
            let (drive, name) = asked_repository(keeper, request)?;
            let person = request["person"].as_str().unwrap_or("");
            let takes_over = yes(request, "takes_over")?;
            let id = keeper.open(drive, name, word(request, "secret")?, person, takes_over)?;
            Ok(json!({"repository": id}))
        }
        "password" => set_password(keeper, request),
        "remove-password" => remove_password(keeper, word(request, "person")?),
        "sheet" => {
            let new = [sheet_lock(keeper, word(request, "sheet")?)?];
            let changed = keeper.change(&new, |_| true, |lock| lock.kind == Kind::Sheet)?;
            Ok(said(&changed))
        }
        "new-owner" => new_owner(keeper, request),
        "spread" => spread(keeper, word(request, "secret")?),
        "try" => try_secret(keeper, word(request, "secret")?),
        _ => Err(Error::new(
            "NekoServer doesn't know this task for the keys of the backups",
        )),
    }
}

fn asked_repository<'a>(keeper: &'a Keeper, request: &Value) -> Result<(&'a Drive, &'static str)> {
    let place = word(request, "place")?;
    let drive = keeper
        .drives
        .iter()
        .find(|drive| drive.place.word() == place);
    let drive = drive.ok_or_else(|| {
        Error::new("This backup drive is not connected. Connect it, then try again")
    })?;
    Ok((drive, drive.repository_name(word(request, "name")?)?))
}

fn password_lock(keeper: &Keeper, request: &Value) -> Result<NewLock> {
    let person = word(request, "person")?;
    login_watch::valid_person(person)?;
    Ok(NewLock {
        kind: Kind::Password,
        number: Record::load(&keeper.record_file())?.next_number(Kind::Password),
        person: person.to_string(),
        secret: Secret::typed(word(request, "secret")?)?,
    })
}

fn sheet_lock(keeper: &Keeper, typed: &str) -> Result<NewLock> {
    let Typed::Key(secret) = recovery_key::read(typed) else {
        return Err(Error::new(
            "This is not a recovery key. Compare it with your sheet again",
        ));
    };
    Ok(NewLock {
        kind: Kind::Sheet,
        number: Record::load(&keeper.record_file())?.next_number(Kind::Sheet),
        person: String::new(),
        secret,
    })
}

/// A person's password, new or in place of the one they had.
fn set_password(keeper: &Keeper, request: &Value) -> Result<Value> {
    let is_login = yes(request, "login")?;
    let new = [password_lock(keeper, request)?];
    let person = &new[0].person;
    let changed = keeper.change(
        &new,
        |_| true,
        |lock| lock.kind == Kind::Password && lock.person == *person,
    )?;
    if any_taken(&changed) {
        keeper.watch_login(person, is_login)?;
    }
    Ok(said(&changed))
}

fn remove_password(keeper: &Keeper, person: &str) -> Result<Value> {
    let theirs = |kind: Kind, whose: &str| kind == Kind::Password && whose == person;
    let changed = keeper.change(
        &[],
        |entry| {
            entry
                .locks
                .iter()
                .any(|lock| theirs(lock.kind, &lock.person))
        },
        |lock| theirs(lock.kind, &lock.person),
    )?;
    if any_taken(&changed) {
        keeper.watch_login(person, false)?;
    }
    Ok(said(&changed))
}

/// The server changes hands: a new password and a new sheet in place of every one there was.
fn new_owner(keeper: &Keeper, request: &Value) -> Result<Value> {
    let is_login = yes(request, "login")?;
    let new = [
        password_lock(keeper, request)?,
        sheet_lock(keeper, word(request, "sheet")?)?,
    ];
    let before = Record::load(&keeper.record_file())?;
    let changed = keeper.change(&new, |_| true, |_| true)?;
    if any_taken(&changed) {
        for person in before.logins.keys() {
            keeper.watch_login(person, false)?;
        }
        keeper.watch_login(&new[0].person, is_login)?;
    }
    Ok(said(&changed))
}

/// For a new backup drive: what opens the others is typed once, and opens the new one too.
fn spread(keeper: &Keeper, typed: &str) -> Result<Value> {
    let (secret, opens) = tried(keeper, typed)?;
    let record = Record::load(&keeper.record_file())?;
    let known = opens
        .iter()
        .find_map(|(id, file)| record.repositories[id].lock(file.as_ref()?))
        .ok_or_else(|| Error::new("That opens none of your backups yet. Type the password or the recovery key that opens the others"))?;
    let new = [NewLock {
        kind: known.kind,
        number: known.number,
        person: known.person.clone(),
        secret,
    }];
    let lacks_it = |entry: &Entry| {
        opens
            .values()
            .flatten()
            .all(|file| entry.lock(file).is_none())
    };
    Ok(said(&keeper.change(&new, lacks_it, |_| false)?))
}

/// "Check my sheet": which backups a password or a recovery key opens, now.
fn try_secret(keeper: &Keeper, typed: &str) -> Result<Value> {
    let (_, opens) = tried(keeper, typed)?;
    keeper.mark_proven(&opens.values().flatten().cloned().collect::<BTreeSet<_>>())?;
    let shown = opens
        .iter()
        .map(|(id, file)| (id.clone(), json!(file.is_some())));
    Ok(json!({"opens": shown.collect::<Map<_, _>>()}))
}

/// What was typed, and for each repository the lock it opens. The locks are tried in their
/// spare copies, so a drive that is not connected is answered for as well.
fn tried(keeper: &Keeper, typed: &str) -> Result<(Secret, BTreeMap<String, Option<String>>)> {
    let secret = match recovery_key::read(typed) {
        Typed::Key(key) => key,
        Typed::Mistyped | Typed::Other => Secret::typed(typed)?,
    };
    let record = Record::load(&keeper.record_file())?;
    let mut opens = BTreeMap::new();
    for (id, entry) in &record.repositories {
        opens.insert(id.clone(), keeper.opened_by(id, entry, &secret)?);
    }
    Ok((secret, opens))
}

fn any_taken(changed: &[(String, Changed)]) -> bool {
    changed
        .iter()
        .any(|(_, how)| !matches!(how, Changed::Refused(_)))
}

fn said(changed: &[(String, Changed)]) -> Value {
    let rows = changed.iter().map(|(id, how)| {
        let row = match how {
            Changed::Done => json!({"state": "done"}),
            Changed::Waits => json!({"state": "waits"}),
            Changed::Unfinished(why) => {
                json!({"state": "unfinished", "reason": common::sanitize(why)})
            }
            Changed::Refused(why) => json!({"state": "refused", "reason": common::sanitize(why)}),
        };
        (id.clone(), row)
    });
    json!({"changed": rows.collect::<Map<_, _>>()})
}

/// The nightly check: repairs what it can, opens every repository on a connected drive with
/// this server's key, and looks whether a login password changed. It fails when a repository
/// does not open as it should, so the task's alert says so.
fn nightly_check(keeper: &Keeper) -> Result<()> {
    let (report, bad) = checked(keeper)?;
    println!("{report}");
    common::directory(&keeper.home, 0o700)?;
    common::atomic_json(&keeper.home.join(LAST_CHECK), &report)?;
    bad.map_or(Ok(()), |why| Err(Error::new(&why)))
}

/// What the check found, for the Backups page, and the first thing that is wrong.
pub fn checked(keeper: &Keeper) -> Result<(Value, Option<String>)> {
    let record = Record::load(&keeper.record_file())?;
    let mut bad = None;
    let mut rows = Map::new();
    for (id, entry) in &record.repositories {
        let weak = entry
            .locks
            .iter()
            .filter(|lock| lock.kind == Kind::Password && !lock.stretching.enough());
        let mut row = json!({"place": entry.place, "name": entry.name,
            "easier_to_guess": weak.map(|lock| lock.label()).collect::<Vec<_>>()});
        let (state, found) = match keeper.check(id, entry) {
            Condition::Good(found) if found.repaired > 0 => ("repaired", Some(found)),
            Condition::Good(found) => ("good", Some(found)),
            Condition::Away => ("away", None),
            Condition::Missing => {
                bad.get_or_insert(REPOSITORY_GONE.to_string());
                ("missing", None)
            }
            Condition::Bad(found, why) => {
                row["reason"] = json!(common::sanitize(&why));
                bad.get_or_insert(why);
                ("bad", Some(found))
            }
        };
        row["state"] = json!(state);
        if let Some(found) = found {
            row["repaired"] = json!(found.repaired);
            row["lost"] = json!(found.lost);
            row["unknown"] = json!(found.unknown);
        }
        rows.insert(id.clone(), row);
    }
    let report = json!({"at": common::now() as u64, "repositories": rows,
        "changed_logins": keeper.changed_logins(&record)?});
    Ok((report, bad))
}

const REPOSITORY_GONE: &str = "Encrypted backups that were on this backup drive are not there any more. Your files on the server are not affected";

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encrypted_backups_are_off_until_the_settings_say_true() {
        let shipped = include_str!("../../../config.json");
        assert!(!switched_on(&serde_json::from_str(shipped).unwrap()));
        for off in [
            json!({"wanted": false}),
            json!({"wanted": "true"}),
            json!({}),
            json!(true),
        ] {
            assert!(!switched_on(&json!({"encrypted_backups": off})));
        }
        assert!(switched_on(&json!({"encrypted_backups": {"wanted": true}})));
    }

    #[test]
    fn a_request_that_is_not_whole_is_refused_without_being_quoted() {
        let request = json!({"secret": 12_345_678, "login": "yes"});
        for e in [
            word(&request, "secret").err(),
            yes(&request, "login").err(),
            word(&request, "person").err(),
        ] {
            assert_eq!(e.unwrap().to_string(), NOT_UNDERSTOOD);
        }
    }
}
