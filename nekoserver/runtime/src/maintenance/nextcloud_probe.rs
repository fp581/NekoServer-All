//! The health check's test file in Nextcloud: written, read back and removed in an
//! administrator's files, by Nextcloud's own classes inside its container. It proves the
//! database and the files folder work together, without storing anybody's password.
use super::{compose, load};
use crate::common::{self, Error, ErrorKind, Result};
use crate::words::{filled, Technical};
use serde_json::json;
use std::path::Path;

/// Seconds a failed test file gets before the health check gives up on it: time enough
/// for Nextcloud's own start (Redis, the first request), far short of the hour a
/// migration may take.
const GRACE: u64 = 120;

/// The codes SCRIPT ends with, one for each reason. Docker Compose hands them on; its own
/// (1, 14 to 18, 125 and up) and PHP's (255) are none of these.
const NO_ADMINISTRATOR: i32 = 3;
const NAME_TAKEN: i32 = 4;
const READ_BACK_DIFFERENT: i32 = 5;
const FOLDER_REFUSED: i32 = 6;
const WRITE_FAILED: i32 = 7;

/// The PHP that makes the test file. Its arguments: the administrator NekoServer's settings
/// name, this attempt's file name, and the names earlier attempts of this run used.
///
/// Settings made by a new setup can name an administrator Nextcloud does not have: a
/// database brought back from a backup holds the accounts of the server before. Then
/// Nextcloud's own list decides: the enabled member of its admin group who signed in last
/// (one who never did, whose files folder would first have to be made, only when there is no
/// other). Accounts of an outside service (LDAP) are not known here, as no app is loaded.
///
/// An earlier file is removed only while it still holds what NekoServer wrote (its own
/// name), and the trash is paused, so nothing is left behind. It reaches Nextcloud through
/// `\OCP\Server::get()`, the public way (Nextcloud 25 and later; 35 no longer has
/// `\OC::$server->getUserManager()`).
///
/// The real apps run (lab/real_home.py) reads this text and tries it in a real Nextcloud.
const SCRIPT: &str = r#"
[, $named, $name] = $argv;
$earlier = array_slice($argv, 3);
require '/var/www/html/lib/base.php';
$admin = \OCP\Server::get(\OCP\IUserManager::class)->get($named);
if (!$admin) {
    $group = \OCP\Server::get(\OCP\IGroupManager::class)->get('admin');
    $able = array_filter($group ? $group->getUsers() : [], fn($user) => $user->isEnabled());
    usort($able, fn($one, $other) => $other->getLastLogin() <=> $one->getLastLogin());
    $admin = $able[0] ?? null;
}
if (!$admin) {
    exit(3);
}
$trash = null;
$file = null;
try {
    $folder = \OCP\Server::get(\OCP\Files\IRootFolder::class)->getUserFolder($admin->getUID());
    try {
        $trash = \OCP\Server::get(\OCA\Files_Trashbin\Trash\ITrashManager::class);
        $trash->pauseTrash();
    } catch (\Throwable $off) {
        $trash = null;
    }
    foreach ($earlier as $old) {
        $left = $folder->nodeExists($old) ? $folder->get($old) : null;
        if ($left instanceof \OCP\Files\File && $left->getContent() === $old) {
            $left->delete();
        }
    }
    if ($folder->nodeExists($name)) {
        exit(4);
    }
    $file = $folder->newFile($name);
    $file->putContent($name);
    $same = $file->getContent() === $name;
    $file->delete();
} catch (\Throwable $error) {
    try {
        $file?->delete();
    } catch (\Throwable $stays) {
        // The next attempt removes it.
    }
    fwrite(STDERR, get_class($error) . ': ' . $error->getMessage() . PHP_EOL);
    exit(is_writable($admin->getHome() . '/files') ? 7 : 6);
}
$trash?->resumeTrash();
exit($same ? 0 : 5);
"#;

/// Makes the test file in the Nextcloud of `project`; `scratch` is the run's folder, with
/// its settings and the names of its test files so far.
pub(super) fn run(file: &Path, project: &str, scratch: &Path) -> Result<()> {
    // A new name each attempt, written down before the file is made: a test file a cut-off
    // attempt left behind is removed by the next one.
    let name = format!(
        "neko-maintenance-{}-{}",
        std::process::id(),
        (common::now() * 1e6) as u128
    );
    let earlier = names(scratch, &name)?;
    let cfg = load(&scratch.join("config.json"))?;
    let named = cfg["nextcloud"]["admin_user"].as_str().unwrap_or("admin");
    let mut args = vec!["exec", "-T", "--user", "www-data", "nextcloud"];
    args.extend(["php", "-r", SCRIPT, "--", named, &name]);
    args.extend(earlier.iter().map(String::as_str));
    compose(file, project, &args).map_err(|e| failure(&e))?;
    Ok(())
}
/// A test file that failed (`error`: Docker's), as the health check reports it.
fn failure(error: &Error) -> Error {
    error.of_kind(
        ErrorKind::ProbeFailed,
        &filled(
            "Nextcloud couldn't write a test file: {error}",
            &[("error", error)],
        ),
    )
}
/// Whether the health check stops waiting now: the test file failed again after GRACE.
/// Nextcloud answered, so this is no migration still running.
pub(super) fn gave_up(error: &Error, elapsed: u64) -> bool {
    error.is(ErrorKind::ProbeFailed) && elapsed >= GRACE
}
/// What the health check says when it gives up on the test file: the reason SCRIPT's code
/// stands for, and what to do. Reports keep 300 characters, so each reason is short and
/// what a program said comes last.
pub(super) fn advice(error: &Error) -> String {
    let sentence = match error.exit_code() {
        Some(NO_ADMINISTRATOR) => "Nextcloud is running, but it has no administrator account that NekoServer can test it with (one from an outside service such as LDAP can't be used). In Nextcloud, enable an account in the admin group, or add one. NekoServer looks again at the next check or update",
        Some(NAME_TAKEN) => "Nextcloud is running, but a file with the name of NekoServer's test file was there already, so NekoServer left it alone and tested nothing. You don't need to do anything: the next test uses another name",
        Some(READ_BACK_DIFFERENT) => "Nextcloud is running, but a test file it saved was not the same when read back. The drive with Nextcloud's files may be full or failing: look at Drive space and health on the dashboard's Server health page",
        Some(FOLDER_REFUSED) => "Nextcloud is running, but it can't write in its files folder. The folder may be missing or no longer belong to Nextcloud, for example after a drive was replaced. Run setup again, which makes a missing folder again: sudo bash install.sh",
        Some(WRITE_FAILED) => "Nextcloud is running and may write in its files folder, but saving a test file failed. Look in Nextcloud's log (Administration settings, Logging). Nextcloud said: {said}",
        _ => "Nextcloud is running, but NekoServer's test of it stopped before its end. See what Nextcloud wrote: {command}. The test said: {said}",
    };
    filled(
        sentence,
        &[
            (
                "command",
                &Technical("sudo docker logs neko-nextcloud-nextcloud-1"),
            ),
            ("said", &said(error)),
        ],
    )
}
/// What the test itself said, or the code it ended with when it said nothing.
fn said(error: &Error) -> String {
    match (error.program_said(), error.exit_code()) {
        ("", Some(code)) => filled("error {code}", &[("code", &code)]),
        (words, _) => words.to_string(),
    }
}
/// The test files of this run so far (in the snapshot folder), with `name` added before
/// its file is made; returns the earlier ones.
fn names(scratch: &Path, name: &str) -> Result<Vec<String>> {
    let path = scratch.join("nextcloud-probes.json");
    let mut names: Vec<String> = common::json(&path, 64000)["names"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|v| v.as_str())
        .filter(|n| own_name(n))
        .map(str::to_string)
        .collect();
    let earlier = names.clone();
    names.push(name.to_string());
    let keep = names.len().saturating_sub(50);
    common::atomic_json(&path, &json!({"names": names[keep..]}))?;
    Ok(earlier)
}
fn own_name(name: &str) -> bool {
    name.strip_prefix("neko-maintenance-").is_some_and(|rest| {
        !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit() || b == b'-')
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    /// SCRIPT ending with `code`, as Docker reports it.
    fn ended(code: i32) -> Error {
        failure(&common::failed(
            &["docker"],
            code,
            "A step of the monthly check or an app update failed",
        ))
    }
    #[test]
    fn test_files_are_noted_and_cleaned_up_by_exact_name_only() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-probe-names-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let first = names(&root, "neko-maintenance-1-100").unwrap();
        assert!(first.is_empty());
        let second = names(&root, "neko-maintenance-1-200").unwrap();
        assert_eq!(second, ["neko-maintenance-1-100"]);
        // Only the recorded name, and only while it holds its own name.
        assert!(SCRIPT.contains("foreach ($earlier as $old)"));
        assert!(SCRIPT.contains("$left->getContent() === $old"));
        assert!(!SCRIPT.contains("getDirectoryListing"));
        // A user's file that merely starts the same way can never be on the list.
        assert!(!own_name("neko-maintenance-notes.txt"));
        assert!(!own_name("neko-maintenance-1'); evil"));
        fs::remove_dir_all(root).unwrap();
    }
    /// Nextcloud 35 has no `\OC::$server->getUserManager()`: a write test using it dies
    /// with "Call to undefined method" (docker exec exit 255) and fails every monthly run.
    #[test]
    fn the_script_uses_the_public_server_api() {
        assert!(!SCRIPT.contains("OC::$server"));
        for class in [
            r"\OCP\IUserManager",
            r"\OCP\IGroupManager",
            r"\OCP\Files\IRootFolder",
            r"\OCA\Files_Trashbin\Trash\ITrashManager",
        ] {
            assert!(
                SCRIPT.contains(&format!(r"\OCP\Server::get({class}::class)")),
                "{class}"
            );
        }
    }
    /// A server rebuilt after everything was lost: the settings name an administrator its
    /// Nextcloud, back with its old accounts, does not have. Nextcloud's own list is asked
    /// then, and only then (lab/restored_nextcloud.py tries it in a real Nextcloud).
    #[test]
    fn an_administrator_nextcloud_does_not_have_is_replaced_by_one_it_has() {
        let named = SCRIPT.find("->get($named);").unwrap();
        let missing = SCRIPT.find("if (!$admin) {\n    $group").unwrap();
        let none = SCRIPT.find("if (!$admin) {\n    exit(3);").unwrap();
        assert!(named < missing && missing < none);
        let choice = &SCRIPT[missing..none];
        assert!(choice.contains("->get('admin')") && choice.contains("->isEnabled()"));
        assert!(choice.contains("$other->getLastLogin() <=> $one->getLastLogin()"));
    }
    #[test]
    fn the_script_ends_with_the_codes_that_are_explained() {
        for code in [NO_ADMINISTRATOR, NAME_TAKEN] {
            assert!(SCRIPT.contains(&format!("exit({code});")), "{code}");
        }
        assert!(SCRIPT.contains(&format!("exit($same ? 0 : {READ_BACK_DIFFERENT});")));
        assert!(SCRIPT.contains(&format!("? {WRITE_FAILED} : {FOLDER_REFUSED});")));
    }
    /// Nextcloud answering but unable to write its test file is no migration: the health
    /// check gives up after a short grace, not after the hour a migration may take.
    #[test]
    fn a_failed_test_file_ends_the_wait_early() {
        let failed = ended(WRITE_FAILED);
        assert!(!gave_up(&failed, GRACE - 1));
        assert!(gave_up(&failed, GRACE));
        // Told by its kind, not its words.
        assert!(gave_up(&failed.reworded("Some other words"), GRACE));
        assert!(!gave_up(&Error::new(&failed.to_string()), GRACE));
    }
    /// Each code has its own reason, whole in a report; only the code that says so blames
    /// the files folder.
    #[test]
    fn each_code_gets_its_own_true_reason() {
        for (code, says) in [
            (NO_ADMINISTRATOR, "it has no administrator account that"),
            (NAME_TAKEN, "was there already"),
            (READ_BACK_DIFFERENT, "was not the same when read back"),
            (FOLDER_REFUSED, "it can't write in its files folder"),
            (WRITE_FAILED, "may write in its files folder, but saving"),
            (255, "stopped before its end"),
        ] {
            let advice = advice(&ended(code));
            assert!(advice.contains(says), "{code}: {advice}");
            assert_eq!(
                advice.contains("no longer belong to Nextcloud"),
                code == FOLDER_REFUSED,
                "{code}: {advice}"
            );
            assert_eq!(common::sanitize(&advice), advice, "{code}: cut in a report");
        }
    }
    #[test]
    fn what_nextcloud_said_is_told_when_it_could_not_save() {
        let (code, _) = common::command(
            &["sh", "-c", "echo 'LockedException: in use' >&2; exit 7"],
            10,
        )
        .unwrap();
        assert!(advice(&ended(code)).ends_with("Nextcloud said: LockedException: in use"));
        common::command(&["true"], 10).unwrap();
        assert!(advice(&ended(255)).ends_with("The test said: error 255"));
    }
}
