//! The key keeper with the real restic, on small repositories. Ignored by a plain `cargo
//! test`: `tests/backup-keys-real-tests.sh` runs them, and sets KEYS_RESTIC, the restic to use.
//!
//! Every run of restic goes through a small script that writes its command line down first, so
//! the tests can say that no password was ever on one.
use super::command::{answer, checked};
use super::folder::KeyFolder;
use super::keeper::Keeper;
use super::locks::Workshop;
use super::record::{Entry, Kind, Record};
use super::tests_cut::{with_power_for, Dice};
use super::{recovery_key, Drive, Place};
use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const OLD: &str = "the first password of all";
const NEW: &str = " räksmörgås \"och\" 'ost' $HOME 🐱 ";

struct Home {
    base: PathBuf,
    keeper: Keeper,
    sheet: String,
}

impl Drop for Home {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.base);
    }
}

fn real_restic() -> String {
    std::env::var("KEYS_RESTIC").expect("KEYS_RESTIC is set by backup-keys-real-tests.sh")
}

fn keeper_at(base: &Path) -> Keeper {
    let drive = |place: Place| Drive {
        place,
        identity: format!("drive-{}", place.word()),
        encrypted: base.join(place.word()),
    };
    Keeper {
        home: base.join("etc"),
        logins: base.join("shadow"),
        workshop: Workshop {
            restic: base.join("restic"),
            scratch: base.join("run"),
        },
        drives: vec![drive(Place::Media), drive(Place::Usb)],
    }
}

impl Home {
    /// Two drives with a repository each, with a backup in it, that OLD and a sheet open.
    fn new(name: &str) -> Home {
        let base = crate::testkit::temp_dir()
            .join(format!("neko-keys-real-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        let script = format!(
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >>'{}'\nexec '{}' \"$@\"\n",
            base.join("command-lines").display(),
            real_restic()
        );
        crate::testkit::write_program(&base.join("restic"), &script);
        std::fs::write(
            base.join("shadow"),
            "lidor:first:1::::::\namy:hers:1::::::\n",
        )
        .unwrap();
        let sheet = recovery_key::new().unwrap().expose().to_string();
        let home = Home {
            keeper: keeper_at(&base),
            base,
            sheet,
        };
        for (place, name) in [("media", "photos"), ("usb", "files")] {
            home.ask("create", &json!({"place": place, "name": name}));
        }
        home.done(
            "password",
            &json!({"person": "lidor", "secret": OLD, "login": true}),
        );
        home.done("sheet", &json!({"sheet": home.sheet}));
        for (id, entry) in home.record().repositories {
            let key = home.keeper.server_key(&id).unwrap();
            let folder = home.folder(&entry);
            let saved = restic(
                &folder,
                key.expose(),
                &["backup", &home.base.join("shadow").display().to_string()],
            );
            assert_eq!(saved, 0, "a backup in {id}");
        }
        home
    }
    fn ask(&self, job: &str, request: &Value) -> Value {
        let said = answer(&self.keeper, job, request).unwrap_or_else(|e| panic!("{job}: {e}"));
        self.holds_no_secret(&said.to_string(), "an answer");
        said
    }
    /// A change that every repository took.
    fn done(&self, job: &str, request: &Value) {
        let said = self.ask(job, request);
        for (id, how) in said["changed"].as_object().unwrap() {
            assert_eq!(how["state"], "done", "{job}: {id}: {how}");
        }
    }
    fn refused(&self, job: &str, request: &Value) -> String {
        let said = answer(&self.keeper, job, request);
        let words = said.expect_err("it was not refused").to_string();
        self.holds_no_secret(&words, "an error");
        words
    }
    fn record(&self) -> Record {
        Record::load(&self.keeper.record_file()).unwrap()
    }
    fn folder(&self, entry: &Entry) -> PathBuf {
        self.base.join(&entry.place).join(&entry.name)
    }
    fn folders(&self) -> Vec<PathBuf> {
        let record = self.record();
        record
            .repositories
            .values()
            .map(|entry| self.folder(entry))
            .collect()
    }
    /// Every folder that holds locks: repositories and spare copies, on drives and server.
    fn lock_folders(&self) -> Vec<PathBuf> {
        let found = Command::new("find")
            .arg(&self.base)
            .args(["-type", "d", "-name", "keys"])
            .output()
            .unwrap();
        let text = String::from_utf8(found.stdout).unwrap();
        text.lines()
            .map(|line| Path::new(line).parent().unwrap().to_path_buf())
            .collect()
    }
    fn holds_no_secret(&self, text: &str, what: &str) {
        for secret in [OLD, NEW, NEW.trim(), &self.sheet] {
            assert!(!text.contains(secret), "a secret in {what}");
        }
        for id in self.record_ids() {
            if let Some(key) = self.keeper.server_key(&id) {
                assert!(!text.contains(key.expose()), "a server key in {what}");
            }
        }
    }
    fn record_ids(&self) -> Vec<String> {
        Record::load(&self.keeper.record_file())
            .map(|r| r.repositories.into_keys().collect())
            .unwrap_or_default()
    }
    /// Nothing kept anywhere holds a password or the sheet's key, and the server keys are in
    /// their own files only.
    fn nothing_leaked(&self) {
        let lines = std::fs::read_to_string(self.base.join("command-lines")).unwrap();
        assert!(lines.lines().count() > 5);
        self.holds_no_secret(&lines, "a command line");
        let files = Command::new("find")
            .arg(&self.base)
            .args(["-type", "f"])
            .output()
            .unwrap();
        for file in String::from_utf8(files.stdout).unwrap().lines() {
            if Path::new(file).parent() == Some(&self.keeper.home) && file.ends_with(".key") {
                let mode = std::fs::metadata(file).unwrap().permissions().mode() & 0o777;
                assert_eq!(mode, 0o600, "{file}");
                continue;
            }
            self.holds_no_secret(
                &String::from_utf8_lossy(&std::fs::read(file).unwrap()),
                file,
            );
        }
    }
    /// What opens a repository opens all its spare copies, and nothing else does: their key
    /// files are the same ones, and they are the record's.
    fn spares_match(&self) {
        for (id, entry) in &self.record().repositories {
            let wanted = KeyFolder::at(self.folder(entry)).names().unwrap();
            assert_eq!(wanted.len(), entry.locks.len(), "{id}");
            for spare in self.keeper.spares(id, entry) {
                assert_eq!(spare.names().unwrap(), wanted, "{}", spare.root().display());
            }
        }
    }
    fn all_good(&self) {
        let (report, bad) = checked(&self.keeper).unwrap();
        assert_eq!(bad, None, "{report}");
        self.holds_no_secret(&report.to_string(), "the report");
    }
}

/// restic as anyone has it, without NekoServer: how it ended.
fn restic(repository: &Path, password: &str, words: &[&str]) -> i32 {
    let run = Command::new(real_restic())
        .args(["--no-cache", "-q", "-r"])
        .arg(repository)
        .args(words)
        .env("RESTIC_PASSWORD", password)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    run.unwrap().code().unwrap()
}
const WRONG_PASSWORD: i32 = 12;
fn opens(repository: &Path, password: &str) -> bool {
    match restic(repository, password, &["snapshots", "--no-lock"]) {
        0 => true,
        WRONG_PASSWORD => false,
        other => panic!("restic ended with {other} at {}", repository.display()),
    }
}
/// A spare copy has no list of backups; its locks open its `config`.
fn lock_opens(folder: &Path, password: &str) -> bool {
    restic(folder, password, &["cat", "config", "--no-lock"]) == 0
}
fn damage(file: &Path) {
    std::fs::remove_file(file).unwrap();
    std::fs::write(file, "damaged").unwrap();
}
fn copy(from: &Path, to: &Path) {
    let _ = std::fs::remove_dir_all(to);
    assert!(Command::new("cp")
        .arg("-a")
        .args([from, to])
        .status()
        .unwrap()
        .success());
}

#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn any_password_opens_as_typed_here_and_with_restic_alone() {
    let home = Home::new("words");
    let mut dice = Dice::new(20_261_231);
    let letters: Vec<char> = "aZ09 éüßאम漢🐱'\"\\$`!%#&*(){}[]<>|;~^=+-_,.?/@:\t"
        .chars()
        .collect();
    let mut words = vec![
        NEW.to_string(),
        "x".repeat(1000),
        "-r".into(),
        "e\u{301} is not é".into(),
    ];
    for _ in 0..8 {
        let length = 1 + dice.below(40);
        words.push(
            (0..length)
                .map(|_| letters[dice.below(letters.len())])
                .collect(),
        );
    }
    let mut before = OLD.to_string();
    for word in &words {
        home.done(
            "password",
            &json!({"person": "lidor", "secret": word, "login": false}),
        );
        for folder in home.folders() {
            assert!(opens(&folder, word), "{word:?}");
            assert!(!opens(&folder, &before), "{before:?} still opens it");
        }
        let lines = std::fs::read_to_string(home.base.join("command-lines")).unwrap();
        assert!(
            word.len() < 6 || !lines.contains(word.as_str()),
            "{word:?} on a command line"
        );
        before.clone_from(word);
    }
    for bad in ["", "two\nlines", "two\rlines"] {
        home.refused(
            "password",
            &json!({"person": "lidor", "secret": bad, "login": false}),
        );
    }
}

/// The promise of "add, prove, copy, remove", with the power cut before every single change.
#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn a_change_cut_off_anywhere_leaves_a_password_the_family_knows() {
    let home = Home::new("cut");
    home.all_good();
    let before = home.base.with_extension("before");
    copy(&home.base, &before);
    let request = json!({"person": "lidor", "secret": NEW, "login": true});
    let mut changes = 0;
    loop {
        copy(&before, &home.base);
        let finished = with_power_for(changes, || answer(&home.keeper, "password", &request));
        for folder in home.folders() {
            assert!(
                opens(&folder, OLD) || opens(&folder, NEW),
                "after {changes} changes"
            );
            assert!(opens(&folder, &home.sheet), "after {changes} changes");
        }
        // The night's check finishes what was recorded, without any password.
        home.all_good();
        let taken = home
            .folders()
            .iter()
            .filter(|folder| opens(folder, NEW))
            .count();
        assert!(taken == 0 || taken == 2, "after {changes} changes");
        let holds = if taken == 0 { OLD } else { NEW };
        let gone = if taken == 0 { NEW } else { OLD };
        for folder in home.folders() {
            assert!(
                opens(&folder, holds) && !opens(&folder, gone),
                "after {changes} changes"
            );
        }
        home.spares_match();
        home.nothing_leaked();
        if finished {
            assert_eq!(taken, 2);
            break;
        }
        changes += 1;
    }
    assert!(changes > 15, "only {changes} changes were cut");
    std::fs::remove_dir_all(before).unwrap();
}

/// Random changes one after the other, each perhaps cut off, and a check now and then.
#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn any_order_of_changes_and_cuts_leaves_a_way_in() {
    let home = Home::new("order");
    let mut dice = Dice::new(7);
    let mut sheets = vec![home.sheet.clone()];
    let mut passwords = vec![OLD.to_string()];
    for round in 0..14 {
        let (job, request) = match dice.below(3) {
            0 => {
                sheets.push(recovery_key::new().unwrap().expose().to_string());
                ("sheet", json!({"sheet": sheets.last()}))
            }
            1 => {
                passwords.push(format!("password of round {round}"));
                (
                    "password",
                    json!({"person": "lidor", "secret": passwords.last(), "login": false}),
                )
            }
            _ => {
                passwords.push(format!("amy's of round {round}"));
                (
                    "password",
                    json!({"person": "amy", "secret": passwords.last(), "login": false}),
                )
            }
        };
        with_power_for(dice.below(45) as u32, || {
            answer(&home.keeper, job, &request)
        });
        for folder in home.folders() {
            let known = passwords.iter().chain(&sheets).rev();
            assert!(
                known.clone().any(|word| opens(&folder, word)),
                "round {round}"
            );
        }
        if dice.below(3) == 0 {
            home.all_good();
        }
    }
    home.all_good();
    home.spares_match();
}

#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn a_drive_that_is_not_connected_takes_the_new_password_when_it_is_back() {
    let mut home = Home::new("away");
    let usb = home.keeper.drives.pop().unwrap();
    let said = home.ask(
        "password",
        &json!({"person": "lidor", "secret": NEW, "login": true}),
    );
    let states: Vec<&Value> = said["changed"]
        .as_object()
        .unwrap()
        .values()
        .map(|how| &how["state"])
        .collect();
    assert_eq!(states, ["done", "waits"]);
    let files = usb.encrypted.join("files");
    assert!(opens(&files, OLD) && !opens(&files, NEW));
    // Asked now, NekoServer can say that the new password will open it.
    let opened = home.ask("try", &json!({"secret": NEW}));
    assert!(opened["opens"]
        .as_object()
        .unwrap()
        .values()
        .all(|opens| opens == true));
    home.all_good();
    home.keeper.drives.push(usb);
    home.all_good();
    assert!(!opens(&files, OLD) && opens(&files, NEW) && opens(&files, &home.sheet));
    for folder in home.lock_folders() {
        assert!(!lock_opens(&folder, OLD), "{}", folder.display());
    }
    home.nothing_leaked();
}

#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn one_damaged_or_missing_file_anywhere_is_repaired_by_the_nightly_check() {
    let home = Home::new("damage");
    for folder in home.lock_folders() {
        let keys = KeyFolder::at(&folder);
        let mut files: Vec<PathBuf> = keys
            .names()
            .unwrap()
            .iter()
            .map(|n| folder.join("keys").join(n))
            .collect();
        files.push(folder.join("config"));
        for (n, file) in files.iter().enumerate() {
            std::fs::remove_file(file).unwrap();
            if n % 2 == 0 {
                std::fs::write(file, "damaged").unwrap();
            }
            let (report, bad) = checked(&home.keeper).unwrap();
            assert_eq!(bad, None, "{report}");
            let rows = report["repositories"].as_object().unwrap();
            assert_eq!(
                rows.values()
                    .filter(|row| row["state"] == "repaired")
                    .count(),
                1,
                "{report}"
            );
        }
    }
    for folder in home.folders() {
        assert!(opens(&folder, OLD) && opens(&folder, &home.sheet));
    }
}

/// A new system drive: `/etc` is empty, and the family has the password or the sheet.
#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn a_rebuilt_server_opens_the_drives_with_the_password_or_the_sheet() {
    let home = Home::new("rebuilt");
    let media = json!({"place": "media", "name": "photos", "person": "lidor", "takes_over": true});
    let with = |typed: &str| {
        let mut request = media.clone();
        request["secret"] = json!(typed);
        request
    };
    let old_key = home
        .keeper
        .server_key(&home.record_ids()[0])
        .unwrap()
        .expose()
        .to_string();
    std::fs::remove_dir_all(&home.keeper.home).unwrap();

    let photos = home.base.join("media/photos");
    let wrong = home.refused("open", &with("not the password"));
    let mut mistyped = home.sheet.clone().into_bytes();
    mistyped[0] = if mistyped[0] == b'2' { b'3' } else { b'2' };
    let mistyped = home.refused("open", &with(&String::from_utf8(mistyped).unwrap()));
    assert_ne!(wrong, mistyped);

    // A damaged key file: the drive's own spare copy is used, and the repository repaired.
    let damaged = KeyFolder::at(&photos).names().unwrap()[0].clone();
    let damaged = photos.join("keys").join(damaged);
    std::fs::remove_file(&damaged).unwrap();
    std::fs::write(&damaged, "damaged").unwrap();
    home.ask("open", &with(&home.sheet.to_lowercase()));
    assert!(opens(&photos, OLD) && opens(&photos, &home.sheet));
    assert!(
        !opens(&photos, &old_key),
        "the lost server's key still opens it"
    );
    home.all_good();

    // The other drive, with its `config` gone, and with the password this time.
    let usb = json!({"place": "usb", "name": "files", "person": "lidor", "takes_over": true, "secret": OLD});
    std::fs::remove_file(home.base.join("usb/files/config")).unwrap();
    home.ask("open", &usb);
    home.all_good();
    let locks = home
        .record()
        .repositories
        .into_values()
        .flat_map(|entry| entry.locks);
    let theirs = locks.filter(|lock| lock.kind == Kind::Password);
    assert_eq!(
        theirs.map(|lock| lock.person).collect::<Vec<_>>(),
        ["", "lidor"]
    );
    home.nothing_leaked();
}

/// This server lost only its own key, in the middle of a change: the old password is still in
/// the repository, but the record says that it is gone.
#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn a_removed_password_does_not_open_the_drive_for_a_server_that_removed_it() {
    let home = Home::new("removed");
    let id = home.record_ids()[0].clone();
    let photos = home.base.join("media/photos");
    copy(&photos.join("keys"), &home.base.join("old-keys"));
    home.done(
        "password",
        &json!({"person": "lidor", "secret": NEW, "login": false}),
    );
    copy(&home.base.join("old-keys"), &photos.join("keys"));
    assert!(opens(&photos, OLD));
    std::fs::remove_file(home.keeper.home.join(format!("{id}.key"))).unwrap();

    let (_, bad) = checked(&home.keeper).unwrap();
    assert!(bad.is_some(), "a missing server key is said");
    copy(&home.base.join("old-keys"), &photos.join("keys"));
    let request = |typed: &str| json!({"place": "media", "name": "photos", "person": "lidor", "takes_over": false, "secret": typed});
    home.refused("open", &request(OLD));
    home.ask("open", &request(NEW));
    assert!(opens(&photos, NEW) && opens(&photos, &home.sheet) && !opens(&photos, OLD));
    home.all_good();
    home.spares_match();
}

/// "Wrong" is never said for damage, and the other backup drive has a copy that helps.
#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn a_damaged_drive_is_never_called_a_wrong_password() {
    let mut home = Home::new("wrong");
    let request = |typed: &str| json!({"place": "media", "name": "photos", "person": "", "takes_over": true, "secret": typed});
    std::fs::remove_dir_all(&home.keeper.home).unwrap();
    let usb = home.keeper.drives.pop().unwrap();
    let wrong = home.refused("open", &request("not the password"));
    let photos = home.base.join("media/photos");
    let beside = home.base.join("media/spare-keys/photos");
    for name in KeyFolder::at(&photos).names().unwrap() {
        for folder in [&photos, &beside] {
            damage(&folder.join("keys").join(&name));
        }
    }
    let no_locks = home.refused("open", &request(OLD));
    for folder in [&photos, &beside] {
        damage(&folder.join("config"));
    }
    let no_config = home.refused("open", &request(OLD));
    for folder in [&photos, &beside] {
        std::fs::remove_dir_all(folder.join("keys")).unwrap();
    }
    let no_folder = home.refused("open", &request(OLD));
    assert!(wrong != no_locks && no_locks == no_config && no_locks == no_folder);

    // Only `config` is damaged: said for the right password as well.
    home.keeper.drives = vec![usb];
    for folder in ["usb/files", "usb/spare-keys/files"] {
        damage(&home.base.join(folder).join("config"));
    }
    let files =
        json!({"place": "usb", "name": "files", "person": "", "takes_over": true, "secret": OLD});
    assert_eq!(home.refused("open", &files), no_locks);

    // With both drives connected, each has the other's keys.
    home.keeper.drives = keeper_at(&home.base).drives;
    home.ask("open", &request(OLD));
    home.ask("open", &files);
    home.all_good();
    assert!(home
        .folders()
        .iter()
        .all(|folder| opens(folder, OLD) && opens(folder, &home.sheet)));
}

#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn people_come_and_go_and_the_last_way_in_stays() {
    let home = Home::new("people");
    let password =
        |person: &str, secret: &str| json!({"person": person, "secret": secret, "login": false});
    for (person, secret) in [
        ("amy", "amy's own password"),
        ("ben", "ben's own password"),
        ("cy", "cy's own password"),
    ] {
        home.done("password", &password(person, secret));
    }
    let fifth = home.ask("password", &password("dan", "dan's own password"));
    assert!(fifth["changed"]
        .as_object()
        .unwrap()
        .values()
        .all(|how| how["state"] == "refused"));
    home.done("remove-password", &json!({"person": "amy"}));
    for folder in home.folders() {
        assert!(!opens(&folder, "amy's own password") && !opens(&folder, "dan's own password"));
        assert!(opens(&folder, "ben's own password") && opens(&folder, OLD));
    }
    let sheet = recovery_key::new().unwrap().expose().to_string();
    let mut owner = password("eve", "eve bought the server");
    owner["sheet"] = json!(sheet);
    home.done("new-owner", &owner);
    for folder in home.lock_folders() {
        assert!(lock_opens(&folder, "eve bought the server") && lock_opens(&folder, &sheet));
        for old in [OLD, "ben's own password", "cy's own password", &home.sheet] {
            assert!(!lock_opens(&folder, old), "{}", folder.display());
        }
    }
    home.done("remove-password", &json!({"person": "eve"}));
    // Only the sheet is left now, and a password that is not there takes nothing away.
    home.done("remove-password", &json!({"person": "eve"}));
    assert!(home.folders().iter().all(|folder| opens(folder, &sheet)));
    home.all_good();
}

#[test]
#[ignore = "needs restic: tests/backup-keys-real-tests.sh"]
fn a_new_drive_takes_the_sheet_and_a_lock_names_nobody() {
    let home = Home::new("spread");
    home.ask("create", &json!({"place": "usb", "name": "settings"}));
    let settings = home.base.join("usb/settings");
    assert!(!opens(&settings, &home.sheet));
    home.refused("spread", &json!({"secret": "opens nothing at all"}));
    home.done("spread", &json!({"secret": home.sheet}));
    home.done("spread", &json!({"secret": OLD}));
    assert!(opens(&settings, &home.sheet) && opens(&settings, OLD));
    home.refused("create", &json!({"place": "usb", "name": "settings"}));
    home.refused("create", &json!({"place": "usb", "name": "../../etc"}));

    let record = home.record();
    for entry in record.repositories.values() {
        let sheet = entry
            .locks
            .iter()
            .find(|lock| lock.kind == Kind::Sheet)
            .unwrap();
        assert_eq!(sheet.number, 1, "the same sheet has one number everywhere");
        let folder = KeyFolder::at(home.folder(entry));
        for lock in &entry.locks {
            let file: Value = serde_json::from_slice(&folder.key(&lock.file).unwrap()).unwrap();
            assert_eq!(
                (&file["username"], &file["hostname"]),
                (&json!(lock.label()), &json!("nekoserver"))
            );
        }
        assert_eq!(
            folder.names().unwrap().len(),
            entry.locks.len(),
            "restic's first lock, with this server's name, is gone"
        );
    }
    home.nothing_leaked();
}
