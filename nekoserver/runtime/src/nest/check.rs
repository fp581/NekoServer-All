//! The nest's weekly check that the backups it keeps can still be read.
//!
//! Without it, damage in a slot (a failing media drive, a file cut short by a power cut)
//! would be found only during the restore that matters, after a disaster. Once a week for
//! each slot, the nest runs `restic check --read-data-subset n/N` on the slot's repository
//! on its own disk, with its own maintenance key: restic checks the repository's structure
//! and reads one part in N of the data back, comparing it with what was saved. The next
//! week reads the next part, so the whole slot is read once in N weeks: 12 weeks for a
//! slot holding up to 600 GB, and for a bigger one as many weeks as it takes to read about
//! 50 GB a week, at most a year (52 weeks).
//!
//! So that a home server stays usable, the check runs in its own job
//! (nekoserver-nest@slot-check.service), started by the nest's tick only once the day's
//! tidy-up is done, at the lowest CPU and disk priority; one run stops after six hours
//! (and that part is read again the next day). It never runs beside the tidy-up or the
//! removal of a slot (it holds their lock), and a slot where a backup or restore is at
//! work is left for the next tick.
//!
//! One record per slot, in host/checks.json: when, which part, how it ended, and the part
//! to read next. A part found damaged is read again the next week, so the record says
//! "damaged" until that part reads back well (after the drive and the slot were looked
//! at). The family's server cannot read this record: it reaches only its own repository
//! through the backup service, which serves nothing else. So the nest's owner is told,
//! with words that ask them to tell the family.
use super::host::{self, backup_at_work, mount_of};
use super::restic::{self, Restic};
use super::{read, write, Place};
use crate::common::{self, Error, Result};
use crate::words::{filled, Technical};
use serde_json::{json, Value};
use std::time::Duration;

/// A slot is checked again a week after its last check.
const EVERY: u64 = 7 * 86_400;
/// A check that could not run, or was cut off by its time limit, is tried again a day later.
const AGAIN: u64 = 86_400;
/// The longest one check may run.
const LIMIT: Duration = Duration::from_secs(6 * 3600);
/// About how much one week's check reads, at most, for a slot of more than 12 times this.
const WEEKLY_BYTES: u64 = 50_000_000_000;

/// The checks' records (host/checks.json "slots": one per slot).
pub fn records(place: &Place) -> Value {
    read(&place.host_file("checks.json"))
}

/// Into how many parts a slot using `used` bytes is read, one part a week.
pub fn parts(used: u64) -> u64 {
    used.div_ceil(WEEKLY_BYTES).clamp(12, 52)
}

/// Whether a slot whose last check is `record` is due at `now`.
pub fn due(record: &Value, now: u64) -> bool {
    let Some(at) = record["at"].as_u64() else {
        return true;
    };
    let wait = match record["result"].as_str() {
        Some("ok" | "damaged") => EVERY,
        _ => AGAIN,
    };
    now.saturating_sub(at) >= wait
}

/// The part to read now, of `parts`: the record's next one (the first for a slot never
/// checked), kept within the parts when the slot grew or shrank in use.
fn part(record: &Value, parts: u64) -> u64 {
    record["next"].as_u64().unwrap_or(1).clamp(1, parts)
}

/// What `restic check` says when what it read does not match what was saved: damage, not
/// a check that could not run. restic's own words (it has no other locale; NekoServer
/// runs it with LC_ALL=C): no restic from minimum_restic (0.17.0, shared.json) to the
/// release setup installs (0.18.1) says this in a form for programs, as its `check` has
/// no JSON output before 0.18, so these words are kept as they are. A restic that words
/// them differently would file damage as "could not run": the test below pins them.
const RESTIC_DAMAGE: [&str; 2] = ["repository contains errors", "Pack ID does not match"];

/// How a check of part `n` of `parts` ended (restic's exit code and what it said), as the
/// record keeps it. The part read next is the following one, but after damage, which is
/// read again until it reads well.
pub fn result(code: i32, said: &str, n: u64, parts: u64, now: u64) -> Value {
    let following = n % parts + 1;
    let (result, next, message) = if code == 0 {
        (
            "ok",
            following,
            "The check found no damage: everything it read matches what was saved.".to_string(),
        )
    } else if RESTIC_DAMAGE.iter().any(|words| said.contains(words)) {
        (
            "damaged",
            n,
            filled(
                "Some of these backups are damaged: they no longer match what was saved. What the check found: {found}",
                &[("found", &restic::reason(said, &[]))],
            ),
        )
    } else if code == 130 {
        (
            "unfinished",
            n,
            "The check ran out of time. It reads the same backups again tomorrow.".to_string(),
        )
    } else {
        (
            "could_not",
            n,
            filled(
                "The check couldn't run. It tries again tomorrow. The reason: {error}.",
                &[("error", &restic::reason(said, &[]))],
            ),
        )
    };
    json!({"at": now, "result": result, "part": format!("{n}/{parts}"), "next": next, "parts": parts, "message": message})
}

/// `restic check` of part `n` of `parts` of the repository `restic` opens.
fn check(restic: &Restic, n: u64, parts: u64, now: u64) -> Result<Value> {
    let subset = format!("--read-data-subset={n}/{parts}");
    let done = restic.run(&restic::args(&["check", &subset]), LIMIT)?;
    Ok(result(
        done.code,
        &format!("{}\n{}", done.stdout, done.stderr),
        n,
        parts,
        now,
    ))
}

/// The lowest CPU and disk priority for this job and the restic it starts, so a family
/// watching a film or uploading photos meanwhile does not feel the check.
fn lowest_priority() {
    const IOPRIO_WHO_PROCESS: libc::c_long = 1;
    const IOPRIO_IDLE: libc::c_long = 3 << 13;
    // SAFETY: plain system calls on this process (0: itself), with integer arguments only.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe {
        libc::setpriority(libc::PRIO_PROCESS, 0, 19);
        libc::syscall(libc::SYS_ioprio_set, IOPRIO_WHO_PROCESS, 0, IOPRIO_IDLE);
    }
}

/// nekoserver-nest@slot-check.service: each slot whose check is due, checked.
pub fn run(place: &Place) -> Result<()> {
    lowest_priority();
    for slot in host::slots(place) {
        let id = slot["id"].as_str().unwrap_or("").to_string();
        if !due(&records(place)["slots"][&id], super::now()) {
            continue;
        }
        // Never beside the tidy-up or a slot's removal; the next tick comes back for it.
        let Ok(_held) = common::lock(&place.host_file("maintenance.lock")) else {
            return Ok(());
        };
        let mount = mount_of(place, &id);
        if !common::mounted(&mount) {
            note(
                place,
                &id,
                json!({"at": super::now(), "result": "could_not", "message": "This space's drive is not connected, so its backups couldn't be checked. The check tries again tomorrow."}),
            )?;
            continue;
        }
        if backup_at_work(&mount) {
            continue;
        }
        let record = records(place)["slots"][&id].clone();
        let used = common::room(&mount).map_or(0, |(total, free)| total.saturating_sub(free));
        let parts = parts(used);
        let found = host::maintenance_restic(place, &id)
            .and_then(|restic| check(&restic, part(&record, parts), parts, super::now()))
            .unwrap_or_else(|e| {
                json!({"at": super::now(), "result": "could_not", "message": filled(
                    "The check couldn't run. It tries again tomorrow. The reason: {error}.",
                    &[("error", &e)],
                )})
            });
        println!(
            "{}",
            filled(
                "Family Nest: the check of the space {space}: {result}",
                &[
                    ("space", &Technical(&id)),
                    ("result", &found["message"].as_str().unwrap_or(""))
                ]
            )
        );
        note(place, &id, found)?;
    }
    Ok(())
}

/// The record of one slot's check, written beside the others'.
fn note(place: &Place, id: &str, found: Value) -> Result<()> {
    let mut all = records(place);
    all["slots"][id] = found;
    write(&place.host_file("checks.json"), &all)
}

/// The record of a slot removed goes with it.
pub fn forget(place: &Place, id: &str) -> Result<()> {
    let mut all = records(place);
    if let Some(found) = all["slots"].as_object_mut() {
        if found.remove(id).is_some() {
            write(&place.host_file("checks.json"), &all)?;
        }
    }
    Ok(())
}

/// Whether a slot's check is due (the tick starts the check job then).
pub fn any_due(place: &Place) -> bool {
    let all = records(place);
    host::slots(place).iter().any(|slot| {
        due(
            &all["slots"][slot["id"].as_str().unwrap_or("")],
            super::now(),
        )
    })
}

/// The tick starts the check job once the day's tidy-up is done, when a slot is due.
pub fn start_if_due(place: &Place, tidied_today: bool) -> Result<()> {
    if !tidied_today || !any_due(place) {
        return Ok(());
    }
    let unit = format!("{}slot-check.service", super::fact("unit"));
    match common::probe(&["systemctl", "start", "--no-block", &unit], 30).0 {
        0 => Ok(()),
        _ => Err(Error::new(&filled(
            "NekoServer couldn't start {unit}",
            &[("unit", &Technical(unit))],
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_slot_is_read_in_full_over_twelve_weeks_or_about_50_gb_a_week() {
        assert_eq!(parts(0), 12);
        assert_eq!(parts(600_000_000_000), 12);
        assert_eq!(parts(2_000_000_000_000), 40);
        assert_eq!(parts(100_000_000_000_000), 52);
    }

    #[test]
    fn a_check_is_due_weekly_and_a_day_after_one_that_could_not_run() {
        let day = 86_400;
        assert!(due(&Value::Null, 0));
        assert!(!due(&json!({"at": 10, "result": "ok"}), 10 + 6 * day));
        assert!(due(&json!({"at": 10, "result": "ok"}), 10 + 7 * day));
        assert!(due(&json!({"at": 10, "result": "could_not"}), 10 + day));
        assert!(due(&json!({"at": 10, "result": "unfinished"}), 10 + day));
    }

    #[test]
    fn each_week_reads_the_next_part_and_damage_is_read_again() {
        let ok = result(0, "no errors were found", 12, 12, 5);
        assert_eq!(
            (
                ok["result"].as_str(),
                ok["next"].as_u64(),
                ok["part"].as_str()
            ),
            (Some("ok"), Some(1), Some("12/12"))
        );
        let damaged = result(
            1,
            "error: pack 1a2b: Pack ID does not match\nFatal: repository contains errors",
            3,
            12,
            5,
        );
        assert_eq!(
            (damaged["result"].as_str(), damaged["next"].as_u64()),
            (Some("damaged"), Some(3))
        );
        // restic's own words for damage, each alone, as restic 0.17 and 0.18 print them:
        // pinned, as they decide "damaged" (no output for programs says it).
        assert_eq!(
            RESTIC_DAMAGE,
            ["repository contains errors", "Pack ID does not match"]
        );
        for words in [
            "Fatal: repository contains errors",
            "error: pack 1a2b: Pack ID does not match",
        ] {
            assert_eq!(result(1, words, 3, 12, 5)["result"], "damaged", "{words}");
        }
        let cut = result(130, "", 4, 12, 5);
        assert_eq!(
            (cut["result"].as_str(), cut["next"].as_u64()),
            (Some("unfinished"), Some(4))
        );
        let locked = result(
            11,
            "Fatal: unable to create lock in backend: repository is already locked",
            4,
            12,
            5,
        );
        assert_eq!(locked["result"], "could_not");
        // A slot that grew past its old parts keeps within the new ones.
        assert_eq!(part(&json!({"next": 40}), 12), 12);
        assert_eq!(part(&Value::Null, 12), 1);
    }

    #[test]
    fn the_check_reads_its_part_with_restic() {
        use std::os::unix::fs::PermissionsExt;
        let dir =
            crate::testkit::temp_dir().join(format!("neko-slot-check-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let fake = dir.join("restic");
        let script = format!("#!/bin/sh\necho \"$@\" > {}/args\necho 'Fatal: repository contains errors' >&2\nexit 1\n", dir.display());
        std::fs::write(&fake, script).unwrap();
        std::fs::set_permissions(&fake, std::fs::Permissions::from_mode(0o755)).unwrap();
        let restic = Restic {
            program: fake,
            repository: "/srv/nekoserver-nest/nest-ab12".into(),
            password: "k".repeat(40),
            cache: dir.clone(),
        };
        let found = check(&restic, 3, 12, 5).unwrap();
        assert_eq!(found["result"], "damaged");
        let args = std::fs::read_to_string(dir.join("args")).unwrap();
        assert_eq!(args.trim(), "--no-cache check --read-data-subset=3/12");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
