//! Running restic for the Family Nest, and reading what it says.
//!
//! restic does the backing up, the restoring and the pruning. This file starts it with
//! the repository and its password in the environment (never on the command line, where
//! every account on the server could read them in the process list), reads its JSON
//! lines as they come, and turns its exit code and its last words into one of a few
//! kinds of outcome the job and the page understand (`Kind`).
//!
//! restic's exit codes (restic 0.16 and newer; older ones only use 0, 1 and 3):
//! 0 done, 1 failed, 3 a snapshot was made but some files could not be read, 10 no
//! repository there, 11 the repository is locked, 12 wrong password, 130 interrupted.
use crate::common::{Error, Result};
use crate::words::{filled, Technical};
use serde_json::Value;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

/// How much of restic's error output is kept: enough for its last lines.
const STDERR_KEPT: usize = 16 * 1024;

/// Where restic is and which repository it opens, with the password to open it. It cannot be
/// printed (no `Debug`): the password would be in what is printed.
#[derive(Clone)]
pub struct Restic {
    pub program: PathBuf,
    /// `rest:http://user:password@100.x.y.z:8765/user/` or a local folder.
    pub repository: String,
    pub password: String,
    /// restic's cache for a repository over the network (it speeds up every run after the
    /// first).
    pub cache: PathBuf,
}

/// What restic printed and how it ended.
#[derive(Debug, Default)]
pub struct Finished {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
}

impl Restic {
    fn command(&self, args: &[String]) -> Command {
        let mut cmd = Command::new(&self.program);
        // A repository on this disk (the nest's own tidy-up) needs no cache: the cache would
        // copy part of a family's slot onto the app SSD, outside the slot's size.
        if self.repository.starts_with('/') {
            cmd.arg("--no-cache");
        }
        cmd.args(args)
            .env_clear()
            .env("PATH", "/usr/local/bin:/usr/bin:/bin")
            .env("LC_ALL", "C")
            .env("HOME", &self.cache)
            .env("RESTIC_REPOSITORY", &self.repository)
            .env("RESTIC_PASSWORD", &self.password)
            .env("RESTIC_CACHE_DIR", &self.cache)
            .env("RESTIC_PROGRESS_FPS", "0.5")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        cmd
    }

    /// Run restic, handing each line of its output to `line` as it comes. Stopped after
    /// `limit` (a run that hangs forever never blocks the next one).
    pub fn stream(
        &self,
        args: &[String],
        limit: Duration,
        line: &mut dyn FnMut(&str),
    ) -> Result<Finished> {
        follow(start(&mut self.command(args))?, limit, line)
    }

    /// Run restic and answer the one question it asks (a new password) on its standard
    /// input: neither a file nor the command line ever holds the answer, and restic takes it
    /// as it is, where it would cut the spaces off the ends of a password file's text.
    pub fn run_answering(
        &self,
        args: &[String],
        answer: &str,
        limit: Duration,
    ) -> Result<Finished> {
        let mut child = start(self.command(args).stdin(Stdio::piped()))?;
        if let Some(mut input) = child.stdin.take() {
            // restic may end before it asks (a wrong password): how it ended says why.
            let _ = input.write_all(format!("{answer}\n").as_bytes());
        }
        follow(child, limit, &mut |_| {})
    }

    /// Run restic and wait for it.
    pub fn run(&self, args: &[String], limit: Duration) -> Result<Finished> {
        self.stream(args, limit, &mut |_| {})
    }
}

fn start(command: &mut Command) -> Result<Child> {
    command.spawn().map_err(|e| {
        Error::new(&filled(
            "NekoServer couldn't start restic, the program that makes these backups: {error}",
            &[("error", &e)],
        ))
    })
}

/// Reads what a started restic says until it ends, or stops it after `limit`.
fn follow(mut child: Child, limit: Duration, line: &mut dyn FnMut(&str)) -> Result<Finished> {
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't read what restic said"))?;
    let mut stderr = child
        .stderr
        .take()
        .ok_or_else(|| Error::new("NekoServer couldn't read what restic said"))?;
    let (send, lines) = mpsc::channel();
    // restic --json writes its "error" lines (the files it could not read) to its error
    // output, not with the progress: they are handed on with the progress too, so the
    // page can list the skipped files.
    let send_errors = send.clone();
    let errors = thread::spawn(move || {
        let mut kept = Vec::new();
        let mut chunk = [0u8; 4096];
        let mut partial = Vec::new();
        while let Ok(n) = stderr.read(&mut chunk) {
            if n == 0 {
                break;
            }
            kept.extend_from_slice(&chunk[..n]);
            if kept.len() > STDERR_KEPT {
                kept.drain(..kept.len() - STDERR_KEPT);
            }
            partial.extend_from_slice(&chunk[..n]);
            while let Some(end) = partial.iter().position(|b| *b == b'\n') {
                let text = String::from_utf8_lossy(&partial[..end]).into_owned();
                partial.drain(..=end);
                if text.starts_with("{\"message_type\":\"error\"") {
                    let _ = send_errors.send(text);
                }
            }
            if partial.len() > 1 << 20 {
                partial.clear(); // a line that long is no JSON line of restic's
            }
        }
        String::from_utf8_lossy(&kept).into_owned()
    });
    let reader = thread::spawn(move || {
        for read in BufReader::new(stdout).lines() {
            let Ok(text) = read else { break };
            if send.send(text).is_err() {
                break;
            }
        }
    });
    let started = Instant::now();
    let mut out = String::new();
    let mut timed_out = false;
    loop {
        match lines.recv_timeout(Duration::from_millis(500)) {
            Ok(text) => {
                line(&text);
                if out.len() < 4 * 1024 * 1024 {
                    out.push_str(&text);
                    out.push('\n');
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
        if started.elapsed() > limit {
            timed_out = true;
            let _ = child.kill();
            break;
        }
    }
    let _ = reader.join();
    let status = child.wait()?;
    let stderr = errors.join().unwrap_or_default();
    let code = match (timed_out, status.code()) {
        (true, _) => 130,
        (false, Some(code)) => code,
        // Killed by a signal (the service was stopped): restic's own "interrupted".
        (false, None) => 130,
    };
    Ok(Finished {
        code,
        stdout: out,
        stderr,
    })
}

/// The words `args` makes from plain strings.
pub fn args(words: &[&str]) -> Vec<String> {
    words.iter().map(ToString::to_string).collect()
}

/// restic's `--limit-upload` from a speed in megabits per second: restic counts in
/// KiB per second (1 Mbps = 1,000,000 bits = 125,000 bytes = 122.07 KiB). None means no
/// limit (0, or anything that is not a speed). Never rounded down to 0, which restic
/// would read as "no limit".
pub fn upload_limit_kib(mbps: f64) -> Option<u64> {
    if !mbps.is_finite() || mbps <= 0.0 {
        return None;
    }
    Some(((mbps * 125_000.0) / 1024.0).floor().max(1.0) as u64)
}

/// One line of `restic backup --json`.
#[derive(Debug, PartialEq)]
pub enum Event {
    /// How far it is. `bytes_done` stays 0 while restic is still looking at files.
    Progress {
        percent: f64,
        bytes_done: u64,
        total_bytes: u64,
        files_done: u64,
        total_files: u64,
        seconds_remaining: Option<u64>,
    },
    /// A file or folder that could not be read; the backup goes on without it.
    Unreadable {
        item: String,
        message: String,
    },
    /// The snapshot was saved.
    Summary {
        snapshot_id: String,
        data_added: u64,
        files_new: u64,
        files_changed: u64,
        total_bytes: u64,
        /// The files restic read and saved.
        total_files: u64,
    },
    /// restic gave up (restic 0.17 and newer say why as JSON too).
    Failed {
        message: String,
    },
    Other,
}

fn number(v: &Value, key: &str) -> u64 {
    v[key].as_u64().unwrap_or(0)
}

/// What one line of restic's JSON output says.
pub fn event(line: &str) -> Event {
    let Ok(v) = serde_json::from_str::<Value>(line) else {
        return Event::Other;
    };
    match v["message_type"].as_str().unwrap_or("") {
        "status" => Event::Progress {
            percent: v["percent_done"].as_f64().unwrap_or(0.0).clamp(0.0, 1.0),
            bytes_done: number(&v, "bytes_done"),
            total_bytes: number(&v, "total_bytes"),
            files_done: number(&v, "files_done"),
            total_files: number(&v, "total_files"),
            seconds_remaining: v["seconds_remaining"].as_u64(),
        },
        "error" => Event::Unreadable {
            item: v["item"].as_str().unwrap_or("").to_string(),
            message: v["error"]["message"].as_str().unwrap_or("").to_string(),
        },
        "summary" if v["snapshot_id"].is_string() => Event::Summary {
            snapshot_id: v["snapshot_id"].as_str().unwrap_or("").to_string(),
            data_added: number(&v, "data_added"),
            files_new: number(&v, "files_new"),
            files_changed: number(&v, "files_changed"),
            total_bytes: number(&v, "total_bytes_processed"),
            total_files: number(&v, "total_files_processed"),
        },
        "exit_error" => Event::Failed {
            message: v["message"].as_str().unwrap_or("").to_string(),
        },
        _ => Event::Other,
    }
}

/// How a restic run ended, in the kinds the job acts on.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Done,
    /// A snapshot was made, but some files could not be read (exit 3).
    DoneWithUnreadable,
    /// The nest refused the username or password, or the repository key is wrong.
    Credentials,
    /// The nest's slot is full.
    StorageFull,
    /// There is no repository where the invite says.
    NoRepository,
    /// The repository is locked by another run (the host's maintenance, say).
    Locked,
    /// The nest could not be reached, or the connection broke.
    Network,
    /// Stopped before it finished (the service was stopped, the PC shut down).
    Interrupted,
    /// Anything else.
    Other,
}

impl Kind {
    /// Worth trying again soon by itself: it may well work in a few minutes.
    pub fn transient(self) -> bool {
        // NoRepository too: a slot the nest has not mounted (its drive late or missing)
        // answers "no repository" as a removed one does. Taken for removed at once, the
        // family's backups would stop for good ("ask for a new invite"); tried again, the
        // slot is back once the nest mounts it, and only then is it said to be gone.
        matches!(
            self,
            Kind::Locked | Kind::Network | Kind::Interrupted | Kind::Other | Kind::NoRepository
        )
    }
    pub fn name(self) -> &'static str {
        match self {
            Kind::Done => "done",
            Kind::DoneWithUnreadable => "unreadable",
            Kind::Credentials => "credentials",
            Kind::StorageFull => "storage_full",
            Kind::NoRepository => "no_repository",
            Kind::Locked => "locked",
            Kind::Network => "network",
            Kind::Interrupted => "interrupted",
            Kind::Other => "other",
        }
    }
}

/// The kind of ending from restic's exit code and what it printed. The words are
/// checked because restic before 0.17 says most failures with exit code 1 only.
pub fn kind(code: i32, said: &str) -> Kind {
    let said = said.to_lowercase();
    let has = |words: &[&str]| words.iter().any(|w| said.contains(w));
    match code {
        0 => return Kind::Done,
        3 => return Kind::DoneWithUnreadable,
        10 => return Kind::NoRepository,
        11 => return Kind::Locked,
        12 => return Kind::Credentials,
        130 => return Kind::Interrupted,
        _ => {}
    }
    // The nest's answers only: "no space left on device" alone is this server's own disk
    // (restic's cache, /tmp), which a bigger slot at the nest would not help, so it must
    // not be reported as "the nest is full, ask for more room".
    if has(&[
        "insufficient storage",
        "(507)",
        "(413)",
        "request entity too large",
    ]) {
        Kind::StorageFull
    } else if has(&[
        "(401)",
        "(403)",
        "unauthorized",
        "forbidden",
        "wrong password",
        "no key found",
    ]) {
        Kind::Credentials
    // An unreachable nest comes before "no repository": restic ends a failed look at the
    // repository with "Is there a repository at the following location?" whatever the
    // cause, so otherwise a nest switched off for the night would be taken as "the nest
    // has no backups for this home any more" and never tried again. A repository that is
    // really gone answers 404 with none of these words.
    } else if has(&[
        "connection refused",
        "no route to host",
        "network is unreachable",
        "i/o timeout",
        "timeout",
        "connection reset",
        "broken pipe",
        "eof",
        "dial tcp",
        "host is down",
        "(500)",
        "(502)",
        "(503)",
        "(504)",
    ]) {
        Kind::Network
    } else if has(&[
        "is there a repository at the following location",
        "unable to open config file",
        "repository does not exist",
    ]) {
        Kind::NoRepository
    } else if has(&["repository is already locked", "unable to create lock"]) {
        Kind::Locked
    } else if has(&["signal interrupt", "context canceled", "terminated"]) {
        Kind::Interrupted
    } else {
        Kind::Other
    }
}

/// `text` with every secret in `secrets` taken out, for anything written where others
/// may read it (a status file, the journal).
pub fn hide(text: &str, secrets: &[&str]) -> String {
    let mut shown = text.to_string();
    for secret in secrets.iter().filter(|s| s.len() >= 6) {
        shown = shown.replace(secret, "<removed>");
    }
    // A repository address with its login in it: rest:http://user:<anything>@host
    let login = regex::Regex::new(r"://([^:/@\s]+):[^@\s]+@").unwrap();
    login.replace_all(&shown, "://$1:<removed>@").into_owned()
}

/// The last line of restic's error output that says something, without secrets.
pub fn reason(stderr: &str, secrets: &[&str]) -> String {
    let line = stderr
        .lines()
        .map(str::trim)
        .rfind(|l| !l.is_empty() && !l.starts_with("{\"message_type\":\"status\""))
        .unwrap_or("");
    let line = match event(line) {
        Event::Failed { message } => message,
        _ => line.to_string(),
    };
    crate::common::sanitize(&hide(&line, secrets))
}

/// restic's version from `restic version` ("restic 0.16.4 compiled with ..."), as
/// (major, minor, patch).
pub fn version(said: &str) -> Option<(u64, u64, u64)> {
    let word = said.split_whitespace().nth(1)?;
    let mut parts = word.split('.').map(|p| p.parse::<u64>().ok());
    Some((
        parts.next()??,
        parts.next()??,
        parts.next().flatten().unwrap_or(0),
    ))
}

/// Whether the restic at `program` is new enough (shared.json "minimum_restic").
pub fn new_enough(program: &Path) -> Result<()> {
    let out = Command::new(program)
        .arg("version")
        .stdin(Stdio::null())
        .output()
        .map_err(|_| {
            Error::new("restic, the program that makes these backups, is not installed. Run setup again with Family Nest switched on: sudo bash install.sh")
        })?;
    let found = version(&String::from_utf8_lossy(&out.stdout));
    let wanted =
        version(&format!("restic {}", super::fact("minimum_restic"))).unwrap_or((0, 16, 0));
    match found {
        Some(v) if v >= wanted => Ok(()),
        Some((a, b, c)) => Err(Error::new(&filled(
            "restic, the program that makes these backups, is too old on your server: it has version {found}, and Family Nest needs {wanted} or newer",
            &[
                ("found", &Technical(format!("{a}.{b}.{c}"))),
                ("wanted", &Technical(super::fact("minimum_restic"))),
            ],
        ))),
        None => Err(Error::new("NekoServer couldn't tell which version of restic is installed")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_repository_on_this_disk_is_opened_without_a_cache() {
        let restic = |repository: &str| Restic {
            program: PathBuf::from("/bin/echo"),
            repository: repository.to_string(),
            password: String::new(),
            cache: crate::testkit::temp_dir(),
        };
        let said = |r: Restic| {
            r.run(&args(&["prune"]), Duration::from_secs(10))
                .unwrap()
                .stdout
        };
        assert_eq!(
            said(restic("/srv/nekoserver-nest/nest-ab12")).trim(),
            "--no-cache prune"
        );
        assert_eq!(
            said(restic(
                "rest:http://nest-ab12:pw@100.64.0.1:8765/nest-ab12/"
            ))
            .trim(),
            "prune"
        );
    }

    #[test]
    fn an_answer_reaches_restic_as_it_is_and_never_its_command_line() {
        let folder = crate::testkit::temp_dir().join(format!("neko-answer-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let program = folder.join("restic");
        // It says its own command line, then what it was answered.
        crate::testkit::write_program(
            &program,
            "#!/bin/sh\ntr '\\0' ' ' </proc/$$/cmdline\necho\ncat\n",
        );
        let restic = Restic {
            program,
            repository: "/nowhere".into(),
            password: "the first one".into(),
            cache: folder.clone(),
        };
        let words = args(&["key", "add"]);
        let done = restic
            .run_answering(&words, " new 🐱 ", Duration::from_secs(10))
            .unwrap();
        let (line, answer) = done.stdout.split_once('\n').unwrap();
        assert!(line.contains("key add") && !line.contains("new") && !line.contains("first"));
        assert_eq!(answer, " new 🐱 \n");
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn megabits_become_kibibytes_and_never_zero() {
        assert_eq!(upload_limit_kib(0.0), None);
        assert_eq!(upload_limit_kib(-3.0), None);
        assert_eq!(upload_limit_kib(f64::NAN), None);
        assert_eq!(upload_limit_kib(1.0), Some(122));
        assert_eq!(upload_limit_kib(20.0), Some(2441));
        assert_eq!(upload_limit_kib(50.0), Some(6103));
        assert_eq!(upload_limit_kib(0.001), Some(1));
    }

    #[test]
    fn progress_lines_are_read() {
        let line = r#"{"message_type":"status","seconds_elapsed":24,"seconds_remaining":16,"percent_done":0.597,"total_files":30,"files_done":16,"total_bytes":314572800,"bytes_done":187828742}"#;
        assert_eq!(
            event(line),
            Event::Progress {
                percent: 0.597,
                bytes_done: 187828742,
                total_bytes: 314572800,
                files_done: 16,
                total_files: 30,
                seconds_remaining: Some(16),
            }
        );
    }

    #[test]
    fn summary_unreadable_and_failure_lines_are_read() {
        let summary = r#"{"message_type":"summary","files_new":30,"files_changed":0,"data_added":314595856,"total_bytes_processed":314572800,"snapshot_id":"4f2a9c1e0b"}"#;
        assert!(
            matches!(event(summary), Event::Summary { ref snapshot_id, data_added: 314595856, .. } if snapshot_id == "4f2a9c1e0b")
        );
        let error = r#"{"message_type":"error","error":{"message":"open /home/a/locked.db: permission denied"},"during":"archival","item":"/home/a/locked.db"}"#;
        assert_eq!(
            event(error),
            Event::Unreadable {
                item: "/home/a/locked.db".into(),
                message: "open /home/a/locked.db: permission denied".into()
            }
        );
        let failed = r#"{"message_type":"exit_error","code":1,"message":"Fatal: unable to save snapshot: context canceled"}"#;
        assert!(matches!(event(failed), Event::Failed { .. }));
        assert_eq!(event("not json"), Event::Other);
        // A summary without a snapshot is not a saved backup.
        assert_eq!(event(r#"{"message_type":"summary"}"#), Event::Other);
    }

    #[test]
    fn exit_codes_and_words_become_kinds() {
        assert_eq!(kind(0, ""), Kind::Done);
        assert_eq!(kind(3, ""), Kind::DoneWithUnreadable);
        assert_eq!(kind(12, ""), Kind::Credentials);
        assert_eq!(kind(10, ""), Kind::NoRepository);
        assert_eq!(kind(11, ""), Kind::Locked);
        assert_eq!(kind(130, ""), Kind::Interrupted);
        assert_eq!(
            kind(1, "Fatal: unable to open config file: unexpected HTTP response (401): 401 Unauthorized"),
            Kind::Credentials
        );
        assert_eq!(
            kind(1, "Save(<data/1a2b>) returned error, retrying after 1s: server response unexpected: 507 Insufficient Storage (507)"),
            Kind::StorageFull
        );
        assert_eq!(
            kind(1, "Fatal: unable to open repository: Get \"http://100.64.0.2:8765/x/config\": dial tcp 100.64.0.2:8765: connect: connection refused"),
            Kind::Network
        );
        // This server's own disk full (restic's cache): not the nest's slot.
        assert_eq!(
            kind(1, "Fatal: unable to save snapshot: write /srv/nekoserver/nest/cache/x: no space left on device"),
            Kind::Other
        );
        // A nest switched off: restic adds its hint about the repository all the same.
        assert_eq!(
            kind(1, "Fatal: unable to open config file: Stat: Head \"http://100.64.0.2:8765/x/config\": dial tcp 100.64.0.2:8765: i/o timeout\nIs there a repository at the following location?\nrest:http://100.64.0.2:8765/x/"),
            Kind::Network
        );
        // A repository that is really gone: 404, and no network words.
        assert_eq!(
            kind(1, "Fatal: unable to open config file: <config/> does not exist\nIs there a repository at the following location?\nrest:http://100.64.0.2:8765/x/"),
            Kind::NoRepository
        );
        assert_eq!(
            kind(1, "Fatal: wrong password or no key found"),
            Kind::Credentials
        );
        assert_eq!(
            kind(1, "unable to create lock in backend: repository is already locked exclusively by PID 4 on nest"),
            Kind::Locked
        );
        assert_eq!(kind(1, "Fatal: something new"), Kind::Other);
        assert!(Kind::Network.transient() && Kind::Interrupted.transient());
        assert!(!Kind::Credentials.transient() && !Kind::StorageFull.transient());
    }

    #[test]
    fn secrets_never_leave_in_words() {
        let said = "Fatal: rest:http://nest-ab12cd:S3cretPassw0rd@100.64.0.2:8765/nest-ab12cd/ failed for key Xk9-very-long";
        let shown = hide(said, &["Xk9-very-long"]);
        assert!(!shown.contains("S3cretPassw0rd") && !shown.contains("Xk9-very-long"));
        assert!(shown.contains("nest-ab12cd:<removed>@100.64.0.2"));
        assert_eq!(
            reason("first\n{\"message_type\":\"exit_error\",\"code\":12,\"message\":\"Fatal: wrong password or no key found\"}\n", &[]),
            "Fatal: wrong password or no key found"
        );
    }

    #[test]
    fn versions_are_compared() {
        assert_eq!(
            version("restic 0.16.4 compiled with go1.22.2 on linux/amd64"),
            Some((0, 16, 4))
        );
        assert_eq!(
            version("restic 0.18.1 compiled with go1.24.7"),
            Some((0, 18, 1))
        );
        assert_eq!(version("nonsense"), None);
    }
}
