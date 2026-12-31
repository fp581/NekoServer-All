//! Shared pieces of the runtime's tests. main.rs takes this file in for `cargo test` only
//! (`#[cfg(test)]`), so nothing here is ever in the installed program; the security scan
//! (.github/workflows/security.yml) leaves it out by name for that reason.
use std::net::TcpStream;
use std::os::fd::AsRawFd;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

/// The folder the tests make their scratch folders in: the system's temporary folder.
pub fn temp_dir() -> PathBuf {
    std::env::temp_dir()
}

/// The test program itself, for a test that must run one of its tests in a process of its
/// own (with its own PATH, say).
pub fn this_test_program() -> PathBuf {
    std::env::current_exe().expect("the test program's own path")
}

/// Writes a small program for a test to run. A child process writes it: written here, it could
/// still be open in another test's child when it is started, and Linux then refuses to.
pub fn write_program(path: &Path, text: &str) {
    use std::io::Write;
    let mut child = std::process::Command::new("sh")
        .args(["-c", "cat >\"$1\" && chmod 755 \"$1\"", "sh"])
        .arg(path)
        .stdin(std::process::Stdio::piped())
        .spawn()
        .expect("sh");
    let mut input = child.stdin.take().expect("its input");
    input
        .write_all(text.as_bytes())
        .expect("the program's text");
    drop(input);
    assert!(child.wait().expect("sh ends").success());
}

/// `path` last read and changed `seconds` after 1970 (as a file written long ago), or left
/// as it is when it cannot be.
pub fn set_times(path: &Path, seconds: u64) {
    let past = SystemTime::UNIX_EPOCH + Duration::from_secs(seconds);
    let times = std::fs::FileTimes::new()
        .set_accessed(past)
        .set_modified(past);
    let _ = std::fs::File::open(path).and_then(|file| file.set_times(times));
}

/// The connection acknowledges what it gets a little later, as one over Wi-Fi or
/// Tailscale does (TCP_QUICKACK off).
pub fn slow_acks(stream: &TcpStream) {
    let off: libc::c_int = 0;
    // SAFETY: a live socket, and an int option of the size given.
    unsafe {
        libc::setsockopt(
            stream.as_raw_fd(),
            libc::IPPROTO_TCP,
            libc::TCP_QUICKACK,
            (&off as *const libc::c_int).cast(),
            std::mem::size_of::<libc::c_int>() as libc::socklen_t,
        );
    }
}

/// The lock at `path`, taken for a test, waiting a few seconds for it. A lock the code under
/// test has just let go of can still be held for a moment by another test's child process:
/// forked while the lock was held, it keeps a copy of its descriptor until it starts its
/// program (O_CLOEXEC closes it only then), and flock's lock belongs to that open file.
/// Taken at once, the test would fail whenever another test forks at that moment.
pub fn lock_now(path: &Path) -> std::fs::File {
    crate::common::lock_wait(path, Duration::from_secs(10)).expect("the lock is free")
}

/// Waits up to ten seconds until nobody holds the lock at `path`, looking only: taking it, as
/// `lock_now` does, gives another test's child the chance to copy it at that very moment, and
/// a job that must find it free then finds it held. This process took the lock, so the kernel
/// lists it for as long as such a copy lives.
pub fn until_free(path: &Path) {
    use std::os::unix::fs::MetadataExt;
    let Ok(file) = std::fs::metadata(path) else {
        return; // no lock file yet: nobody holds it
    };
    let of_this_file = format!(":{} ", file.ino());
    let held =
        || std::fs::read_to_string("/proc/locks").is_ok_and(|all| all.contains(&of_this_file));
    let deadline = std::time::Instant::now() + Duration::from_secs(10);
    while held() && std::time::Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(5));
    }
}
