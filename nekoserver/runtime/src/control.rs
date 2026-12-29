//! `nekoserver-runtime control`: the one part of NekoServer that changes hardware.
//!
//! Runs as root (writing fan speeds needs it). The dashboard's unprivileged web server
//! passes requests over a private socket (/run/nekoserver-control/control.sock, group
//! nekoserver-control). On the server itself changes need nothing more; from other
//! devices (Tailscale) they need the PIN chosen during setup.
//!
//! `control --restore` gives every fan back to the motherboard (systemd runs it whenever
//! the service ends, crash included); `control --set-pin` reads a new PIN from stdin.
//!
//! Four separate locks: fans, lighting, the PIN gate, and the other programs that control a
//! Mac's fans. Talking to OpenRGB (which can be slow, or hang until its timeout) only ever
//! holds the lighting lock, and talking to systemd about those programs only theirs, so
//! neither can ever delay a fan step or the emergency full-speed response.
use crate::{
    apps, assist,
    collect::{not_here_now, packages_installed},
    common::{self, Error, Result},
    fan_programs::{FanPrograms, Refused},
    fans::{self, Controller, Setting},
    mac_fan, media_folders, openrgb, restore, storage,
    words::{counted, filled, listed, sentences, Forms, How, Technical},
    Args,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    io::{BufRead, BufReader, Read, Write},
    os::unix::{fs::PermissionsExt, net::UnixListener},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

pub const SOCKET: &str = "/run/nekoserver-control/control.sock";
const RUN_DIR: &str = "/run/nekoserver-control";
const CONFIG_DIR: &str = "/etc/nekoserver-control";
const HWMON: &str = "/sys/class/hwmon";
/// The firmware settings of outputs taken over, one journal per controller.
const JOURNALS: [&str; 2] = ["originals.json", "originals-detect.json"];
const GROUP: &[u8] = b"nekoserver-control\0";
const PIN_ROUNDS: u32 = 200_000;
const TOKEN_LIFETIME: Duration = Duration::from_secs(12 * 3600);
const MAX_TRIES: usize = 5;
/// The first lockout; each one after it lasts twice as long (up to a day), so guessing a
/// PIN takes years instead of days. A right PIN starts over at 5 minutes.
const LOCKOUT: Duration = Duration::from_secs(300);
const LONGEST_LOCKOUT: Duration = Duration::from_secs(86_400);

static STOP: AtomicBool = AtomicBool::new(false);
extern "C" fn on_stop(_: libc::c_int) {
    STOP.store(true, Ordering::SeqCst);
}

/// Short coded answers, shown by the page like the server's other errors.
/// The longest request line the control service reads.
pub(crate) const REQUEST_LINE: u64 = 128 * 1024;
/// A refusal the page shows like the server's other errors: `code` and its sentence.
pub(crate) fn refuse(code: &str, message: &str) -> Value {
    json!({"ok": false, "error": code, "message": message})
}
/// A refusal with the code's own standard sentence.
fn coded(code: &str) -> Value {
    refuse(code, crate::serve::error_message(code))
}

/* ---------- PIN ---------- */
/// `bytes` random bytes from the kernel, as lowercase hex. The system's own error is
/// returned as it is, so a caller that words it itself (Ask Neko) keeps its sentence.
pub(crate) fn random_hex(bytes: usize) -> std::io::Result<String> {
    let mut buf = vec![0u8; bytes];
    fs::File::open("/dev/urandom")?.read_exact(&mut buf)?;
    use std::fmt::Write as _;
    Ok(buf.iter().fold(String::new(), |mut out, b| {
        let _ = write!(out, "{b:02x}");
        out
    }))
}
/// A salted, slow hash: guessing a short PIN offline takes real time per try.
fn pin_hash(salt: &str, pin: &str, rounds: u32) -> String {
    let mut digest = Sha256::digest(format!("{salt}:{pin}").as_bytes());
    for _ in 1..rounds {
        digest = Sha256::digest(digest);
    }
    use std::fmt::Write as _;
    digest.iter().fold(String::new(), |mut out, b| {
        let _ = write!(out, "{b:02x}");
        out
    })
}
pub fn valid_pin(pin: &str) -> bool {
    (4..=8).contains(&pin.len()) && pin.bytes().all(|b| b.is_ascii_digit())
}
/// A new PIN has at least 6 digits (an existing PIN of 4 or 5 digits still works).
pub fn valid_new_pin(pin: &str) -> bool {
    valid_pin(pin) && pin.len() >= 6
}
fn same(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}
pub fn pin_record(pin: &str, salt: &str) -> Value {
    json!({"format": "neko-pin-v1", "salt": salt, "rounds": PIN_ROUNDS, "hash": pin_hash(salt, pin, PIN_ROUNDS)})
}
pub fn pin_matches(record: &Value, pin: &str) -> bool {
    let (Some(salt), Some(hash), Some(rounds)) = (
        record["salt"].as_str(),
        record["hash"].as_str(),
        record["rounds"].as_u64(),
    ) else {
        return false;
    };
    record["format"] == "neko-pin-v1"
        && (1000..=10_000_000).contains(&rounds)
        && same(&pin_hash(salt, pin, rounds as u32), hash)
}

/// Wrong PINs from one place (a device on the tailnet, or the server itself), and the
/// lockout they earned.
#[derive(Default)]
struct Strikes {
    failures: usize,
    lockouts: u32,
    locked_until: Option<Instant>,
    last: Option<Instant>,
}
impl Strikes {
    fn locked(&self) -> bool {
        self.locked_until
            .is_some_and(|until| Instant::now() < until)
    }
    fn failed(&mut self) {
        self.last = Some(Instant::now());
        self.failures += 1;
        if self.failures >= MAX_TRIES {
            self.failures = 0;
            let length = LOCKOUT
                .saturating_mul(1 << self.lockouts.min(10))
                .min(LONGEST_LOCKOUT);
            self.lockouts = self.lockouts.saturating_add(1);
            self.locked_until = Some(Instant::now() + length);
        }
    }
    /// Wrong PINs this device may still type before it is locked out.
    fn left(&self) -> usize {
        MAX_TRIES.saturating_sub(self.failures)
    }
    /// How long this device must still wait (nothing when it is not locked out).
    fn wait(&self) -> Option<Duration> {
        self.locked_until
            .and_then(|until| until.checked_duration_since(Instant::now()))
            .filter(|d| !d.is_zero())
    }
    /// Not locked, and no wrong PIN for a day: safe to forget when the list is full.
    fn quiet(&self) -> bool {
        !self.locked() && self.last.is_none_or(|t| t.elapsed() > LONGEST_LOCKOUT)
    }
}

/// Wrong PINs that many sources together may still type. Each device has its own
/// lockout, so one phone typing wrong PINs never locks out another (or the server). This
/// shared allowance stops many sources from guessing side by side: it refills slowly
/// (one try every two hours). All other devices share one, and the server itself (its
/// accounts and programs, whatever the web server names them) shares another, so each
/// side can still unlock when the other has used up its own.
struct Allowance {
    left: f64,
    refilled: Instant,
}
const SHARED_TRIES: f64 = 50.0;
const SHARED_REFILL: Duration = Duration::from_secs(2 * 3600);
/// Devices remembered one by one; more than this (only an attack makes so many) share
/// one entry.
const MAX_SOURCES: usize = 256;
impl Default for Allowance {
    fn default() -> Self {
        Allowance {
            left: SHARED_TRIES,
            refilled: Instant::now(),
        }
    }
}
impl Allowance {
    fn refill(&mut self) {
        let earned = self.refilled.elapsed().as_secs_f64() / SHARED_REFILL.as_secs_f64();
        if earned > 0.0 {
            self.left = (self.left + earned).min(SHARED_TRIES);
            self.refilled = Instant::now();
        }
    }
    fn used_up(&mut self) -> bool {
        self.refill();
        self.left < 1.0
    }
    /// Until the next shared try comes back (one every SHARED_REFILL).
    fn wait(&self) -> Duration {
        SHARED_REFILL.mul_f64((1.0 - self.left).clamp(0.0, 1.0))
    }
}

/* A refusal says how many tries are left, or how long to wait: what the lockout rule
 * already allows anyone to know (5 tries, then 5 minutes doubling up to a day), never
 * anything about the PIN. The page shows "until 12:41" from wait_seconds in the
 * viewer's own time. */
/// "5 minutes", "1 minute", "about 3 hours" (rounded up: never shorter than the wait).
fn wait_words(wait: Duration) -> String {
    let minutes = wait.as_secs().div_ceil(60).max(1);
    match minutes {
        m if m < 120 => counted(m, &common::MINUTES, &[]),
        m => counted(
            m.div_ceil(60),
            &Forms::new("about {count} hour", "about {count} hours"),
            &[],
        ),
    }
}
/// A refusal that asks the device to wait, with how long (also as wait_seconds) and whose
/// wrong PINs it waits for ("lockout": LOCKOUT_DEVICE, LOCKOUT_SHARED or LOCKOUT_SERVER),
/// so the page can say the time where it belongs, whatever the words.
fn refuse_waiting(code: &str, message: &str, wait: Duration, lockout: &str) -> Value {
    let mut answer = refuse(code, message);
    answer["wait_seconds"] = json!(wait.as_secs().max(1));
    answer["lockout"] = json!(lockout);
    answer
}
/// Whose wrong PINs a refusal waits for: this device's own, the devices' together, or the
/// server's own. A format the page reads, never reworded.
const LOCKOUT_DEVICE: &str = "device";
const LOCKOUT_SHARED: &str = "shared";
const LOCKOUT_SERVER: &str = "server";
/// This device is locked out: for how long.
fn locked_out(wait: Duration) -> Value {
    refuse_waiting(
        "E45",
        &filled(
            "Too many PIN attempts. You can try again on this device in {wait}",
            &[("wait", &wait_words(wait))],
        ),
        wait,
        LOCKOUT_DEVICE,
    )
}
/// A wrong PIN: the tries still left, or (the last one) the lockout it starts.
fn wrong_pin(left: usize, wait: Option<Duration>) -> Value {
    match wait {
        Some(wait) => refuse_waiting(
            "E44",
            &filled(
                "Incorrect PIN. That was the last attempt, so you can try again on this device in {wait}",
                &[("wait", &wait_words(wait))],
            ),
            wait,
            LOCKOUT_DEVICE,
        ),
        None => {
            let mut answer = refuse(
                "E44",
                &counted(
                    left,
                    &Forms::new(
                        "Incorrect PIN. You have {count} attempt left on this device",
                        "Incorrect PIN. You have {count} attempts left on this device",
                    ),
                    &[],
                ),
            );
            answer["tries_left"] = json!(left);
            answer
        }
    }
}

/// Who may change things: the server itself, or a device that unlocked with the PIN.
#[derive(Default)]
pub struct Gate {
    pin: Option<Value>,
    tokens: BTreeMap<String, Instant>,
    strikes: BTreeMap<String, Strikes>,
    shared: Allowance,
    on_server: Allowance,
    /// Where the unlocks are kept across a restart of this service (kept_in), and the
    /// ones read from there: each unlock's fingerprint and when it was made.
    kept: Option<PathBuf>,
    carried: BTreeMap<String, u64>,
}
/// The file the unlocks are kept in while the computer runs (/run: gone when the computer
/// restarts). A Drives job runs setup again, which restarts this service; without this
/// file the page would ask for the PIN again in the middle of adding a drive, though it
/// promised "Unlocked on this device until you close it or 12 hours pass". It never holds
/// an unlock itself: only its SHA-256, which unlocks nothing, with the time it was made;
/// and the PIN record's own, so that choosing a new PIN ends every unlock made with the
/// old one.
pub const UNLOCKS: &str = "/run/nekoserver-control/unlocks.json";
fn fingerprint(text: &str) -> String {
    format!("{:x}", Sha256::digest(text.as_bytes()))
}
fn seconds_now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}
/// Where an unlock comes from, as the web server determined it (never the page): the
/// server itself, the device's tailnet address (or else its Tailscale login) that
/// Tailscale Serve passed on, or a program on the server that sent such headers itself.
fn source_of(request: &Value) -> String {
    if request["local"] == true {
        // Each account on the server itself counts on its own (the web server tells the
        // account from the connection): another account's program typing wrong PINs does
        // not lock out the person at the server, until the server's shared tries run out.
        return match request["source"]
            .as_str()
            .and_then(|s| s.strip_prefix("account:"))
        {
            Some(uid)
                if !uid.is_empty()
                    && uid.len() <= 10
                    && uid.bytes().all(|b| b.is_ascii_digit()) =>
            {
                format!("{LOCAL}:{uid}")
            }
            _ => LOCAL.to_string(),
        };
    }
    match request["source"].as_str() {
        Some(s) if !s.is_empty() && s.len() <= 200 && s != LOCAL => format!("remote:{s}"),
        _ => "remote".to_string(),
    }
}
const LOCAL: &str = "local";
fn is_local(source: &str) -> bool {
    source == LOCAL || source.starts_with("local:")
}
/// A program of another account on the server itself that sent Tailscale's headers (the
/// web server saw that the connection was not Tailscale's). It has its own lockout and
/// shares the server's wrong PINs, never the devices'.
const PROGRAM: &str = "remote:program:";
/// The refusal when the devices together typed too many wrong PINs: not this device's
/// own lockout, so it says so.
const SHARED_USED_UP: &str = "Too many incorrect PINs were entered on other devices. You can still unlock on the server itself. Phones and tablets now get one more attempt every 2 hours";
/// The same for the server itself: phones and tablets can still unlock.
const SERVER_USED_UP: &str = "Too many incorrect PINs were entered on the server itself. Phones and tablets can still unlock. To start over, choose a new PIN by running setup again. The server itself now gets one more attempt every 2 hours";
/// What is said when wrong PINs shared with others ran out, and whose they are.
type UsedUp = (&'static str, &'static str);
impl Gate {
    pub fn new(pin: Option<Value>) -> Self {
        Gate {
            pin,
            ..Default::default()
        }
    }
    /// The unlocks made before this service was started again are still unlocks, for
    /// what is left of their 12 hours: read from `file`, where each new one is written.
    pub fn kept_in(mut self, file: PathBuf) -> Self {
        let found = common::json(&file, 200_000);
        // The wrong PINs and lockouts too: otherwise every restart of this service (each
        // setup run, upgrade or Drives job) would give every device fresh tries and the
        // shared 50 again. A lockout lasts until the time it was written to end, never a
        // whole lockout again from each restart. A PIN chosen again in setup is the
        // owner's own reset, so it starts with none of these.
        let same_pin = found["pin"] == json!(self.pin_fingerprint());
        if same_pin && found["format"] == "neko-unlocks-v1" {
            let now = seconds_now();
            for (key, at) in found["unlocks"].as_object().into_iter().flatten() {
                let at = at.as_u64().unwrap_or(0);
                let fresh = at <= now && now - at < TOKEN_LIFETIME.as_secs();
                if key.len() == 64 && fresh && self.carried.len() < 64 {
                    self.carried.insert(key.clone(), at);
                }
            }
            for (source, row) in found["strikes"]
                .as_object()
                .into_iter()
                .flatten()
                .take(MAX_SOURCES)
            {
                let for_secs = row["locked_until"]
                    .as_u64()
                    .unwrap_or(0)
                    .saturating_sub(now)
                    .min(LONGEST_LOCKOUT.as_secs());
                self.strikes.insert(
                    source.clone(),
                    Strikes {
                        failures: row["failures"].as_u64().unwrap_or(0).min(MAX_TRIES as u64)
                            as usize,
                        lockouts: row["lockouts"].as_u64().unwrap_or(0).min(32) as u32,
                        locked_until: (for_secs > 0)
                            .then(|| Instant::now() + Duration::from_secs(for_secs)),
                        last: Some(Instant::now()),
                    },
                );
            }
            for (field, allowance) in [
                ("shared_left", &mut self.shared),
                ("server_left", &mut self.on_server),
            ] {
                if let Some(left) = found[field].as_f64() {
                    allowance.left = left.clamp(0.0, SHARED_TRIES);
                }
            }
        }
        self.kept = Some(file);
        self
    }
    fn pin_fingerprint(&self) -> String {
        fingerprint(&self.pin.as_ref().map(Value::to_string).unwrap_or_default())
    }
    /// The unlocks written down (best effort: one that cannot be written lasts only until
    /// this service is started again).
    fn keep(&self) {
        let Some(file) = &self.kept else { return };
        let now = seconds_now();
        let mut unlocks = serde_json::Map::new();
        for (key, at) in &self.carried {
            unlocks.insert(key.clone(), json!(at));
        }
        for (token, made) in &self.tokens {
            let age = made.elapsed().as_secs();
            unlocks.insert(fingerprint(token), json!(now.saturating_sub(age)));
        }
        let strikes: serde_json::Map<String, Value> = self
            .strikes
            .iter()
            .filter(|(_, s)| !s.quiet())
            .map(|(source, s)| {
                let locked_until = s.wait().map_or(0, |d| now + d.as_secs());
                (source.clone(), json!({"failures": s.failures, "lockouts": s.lockouts, "locked_until": locked_until}))
            })
            .collect();
        let record = json!({"format": "neko-unlocks-v1", "pin": self.pin_fingerprint(), "unlocks": unlocks,
            "strikes": strikes, "shared_left": self.shared.left, "server_left": self.on_server.left});
        let _ = common::atomic(file, record.to_string().as_bytes(), 0o600);
    }
    /// The record for this source, making room when the list is full.
    fn strikes_for(&mut self, source: &str) -> &mut Strikes {
        // One account, one count: a program that sends Tailscale's headers counts as the
        // same "local:<uid>" as without them, so it cannot get a second set of tries.
        let own;
        let source = match source.strip_prefix(PROGRAM) {
            Some(uid) => {
                own = format!("{LOCAL}:{uid}");
                own.as_str()
            }
            None => source,
        };
        if !self.strikes.contains_key(source) && self.strikes.len() >= MAX_SOURCES {
            self.strikes.retain(|_, s| !s.quiet());
        }
        // The server's accounts count toward the limit too; past it they share "local".
        let key = if self.strikes.contains_key(source) || self.strikes.len() < MAX_SOURCES {
            source
        } else if is_local(source) {
            LOCAL
        } else {
            "remote:others"
        };
        self.strikes.entry(key.to_string()).or_default()
    }
    /// The wrong PINs this source shares with others, and what is said when they run out.
    fn allowance(&mut self, source: &str) -> (&mut Allowance, UsedUp) {
        if is_local(source) || source.starts_with(PROGRAM) {
            (&mut self.on_server, (SERVER_USED_UP, LOCKOUT_SERVER))
        } else {
            (&mut self.shared, (SHARED_USED_UP, LOCKOUT_SHARED))
        }
    }
    pub fn unlock(&mut self, pin: &str, request: &Value) -> Value {
        if let Some(refused) = self.check_pin(pin, request) {
            return refused;
        }
        let token = random_hex(24).unwrap_or_default();
        if token.is_empty() {
            return coded("E21");
        }
        self.tokens.retain(|_, t| t.elapsed() < TOKEN_LIFETIME);
        self.tokens.insert(token.clone(), Instant::now());
        self.keep();
        json!({"ok": true, "token": token})
    }
    /// The PIN typed again (unlock, and the Drives page's erase and delete): None when it
    /// is right, else the refusal. Wrong ones count against the same lockouts as unlock.
    pub fn check_pin(&mut self, pin: &str, request: &Value) -> Option<Value> {
        let source = source_of(request);
        if let Some(wait) = self.strikes_for(&source).wait() {
            return Some(locked_out(wait));
        }
        let (shared, (used_up, lockout)) = self.allowance(&source);
        if shared.used_up() {
            return Some(refuse_waiting("E45", used_up, shared.wait(), lockout));
        }
        let Some(record) = &self.pin else {
            return Some(refuse("E43", NO_PIN));
        };
        if !valid_pin(pin) || !pin_matches(record, pin) {
            self.strikes_for(&source).failed();
            self.allowance(&source).0.left -= 1.0;
            self.keep();
            let strikes = self.strikes_for(&source);
            let (left, wait) = (strikes.left(), strikes.wait());
            let (shared, (used_up, lockout)) = self.allowance(&source);
            // The tries shared with others can run out first.
            if wait.is_none() && shared.left < 1.0 {
                return Some(refuse_waiting(
                    "E44",
                    &format!("Incorrect PIN. {used_up}"),
                    shared.wait(),
                    lockout,
                ));
            }
            return Some(wrong_pin(left.min(shared.left as usize), wait));
        }
        // The right PIN starts this device over; the shared allowance only refills with time.
        self.strikes.remove(&source);
        if let Some(uid) = source.strip_prefix(PROGRAM) {
            self.strikes.remove(&format!("{LOCAL}:{uid}"));
        }
        self.keep();
        None
    }
    pub fn allowed(&mut self, request: &Value) -> bool {
        request["local"] == true || self.signed_in(request)
    }
    /// Unlocked with the PIN on this device. App controls always need this, on the
    /// server itself too: closing or restarting an app can lose someone's work.
    pub fn signed_in(&mut self, request: &Value) -> bool {
        self.tokens.retain(|_, t| t.elapsed() < TOKEN_LIFETIME);
        let Some(token) = request["token"].as_str() else {
            return false;
        };
        if self.tokens.contains_key(token) {
            return true;
        }
        // One made before this service was started again, for what is left of its time.
        let now = seconds_now();
        self.carried
            .retain(|_, at| *at <= now && now - *at < TOKEN_LIFETIME.as_secs());
        !self.carried.is_empty() && self.carried.contains_key(&fingerprint(token))
    }
    fn pin_set(&self) -> bool {
        self.pin.is_some()
    }
}

/* ---------- lighting ---------- */
/// Send one device its chosen lighting: off, a steady colour, or an effect (with the
/// colour, when the effect takes one).
fn apply_light(
    client: &mut openrgb::Client,
    d: &openrgb::Device,
    want: &Value,
) -> std::io::Result<()> {
    let color = want["color"]
        .as_str()
        .and_then(openrgb::parse_color)
        .unwrap_or([255, 255, 255]);
    let brightness = want["brightness"].as_u64().unwrap_or(100).min(100) as u8;
    if want["off"] == true || brightness == 0 {
        return client.set_color(d, [0, 0, 0]);
    }
    let shown = openrgb::dimmed(color, brightness);
    match want["effect"]
        .as_str()
        .and_then(|e| d.modes.iter().position(|m| m.name == e))
    {
        Some(mode) if !["Direct", "Custom"].contains(&d.modes[mode].name.as_str()) => {
            client.set_mode(d, mode, Some(shown))
        }
        _ => client.set_color(d, shown),
    }
}
/// What a device reports matches the choice: its effect, or its LEDs' colour.
fn shows(d: &openrgb::Device, want: &Value) -> bool {
    let color = want["color"]
        .as_str()
        .and_then(openrgb::parse_color)
        .unwrap_or([255, 255, 255]);
    let brightness = want["brightness"].as_u64().unwrap_or(100).min(100) as u8;
    let on = want["off"] != true && brightness > 0;
    let expected = if on {
        openrgb::dimmed(color, brightness)
    } else {
        [0, 0, 0]
    };
    let Some(active) = d.modes.get(d.active_mode.max(0) as usize) else {
        return false;
    };
    let effect = want["effect"]
        .as_str()
        .filter(|e| !e.is_empty() && !["Direct", "Custom"].contains(e));
    match effect.filter(|_| on) {
        // An effect: the right one, running with the chosen colour when it takes one.
        Some(effect) => {
            active.name == effect
                && (!active.takes_color()
                    || (!active.effect_colors().is_empty()
                        && active.effect_colors().iter().all(|c| *c == expected)))
        }
        // A steady colour (or off): a steady mode, every LED showing that colour.
        None => {
            active.is_steady() && !d.colors.is_empty() && d.colors.iter().all(|c| *c == expected)
        }
    }
}
fn light_from(request: &Value, previous: &Value) -> std::result::Result<Value, Value> {
    let mut want = if previous.is_object() {
        previous.clone()
    } else {
        json!({"brightness": 100, "color": "#ffffff"})
    };
    if let Some(c) = request.get("color") {
        let c = c
            .as_str()
            .filter(|c| openrgb::parse_color(c).is_some())
            .ok_or_else(|| refuse("E42", "Give the colour as a code like #ff8800"))?;
        want["color"] = json!(c);
    }
    if let Some(b) = request.get("brightness") {
        want["brightness"] = json!(b
            .as_u64()
            .filter(|b| *b <= 100)
            .ok_or_else(|| refuse("E42", "Choose a brightness from 0 to 100"))?);
    }
    if let Some(e) = request.get("effect") {
        want["effect"] = json!(e
            .as_str()
            .filter(|e| e.len() < 80)
            .ok_or_else(|| refuse("E42", "This light does not know that effect"))?);
    }
    if let Some(off) = request.get("off") {
        want["off"] = json!(off == true);
    }
    Ok(want)
}

/// Everything about lighting. Only this lock is held while OpenRGB is asked anything.
pub struct Lighting {
    pub chosen: Value,
    pending: bool,
    /// OpenRGB's devices with their lasting names, asked for at most every few seconds.
    devices: Option<(Instant, Vec<(String, openrgb::Device)>)>,
    /// The Unix socket that leads to OpenRGB.
    openrgb: PathBuf,
    config: PathBuf,
}
impl Lighting {
    pub fn new(chosen: Value, openrgb: PathBuf, config: PathBuf) -> Self {
        Lighting {
            chosen,
            pending: true,
            devices: None,
            openrgb,
            config,
        }
    }
    fn save(&self) -> Result<()> {
        common::atomic_json(&self.config.join("lights.json"), &self.chosen)
    }
    fn ask(&self) -> std::io::Result<(openrgb::Client, Vec<(String, openrgb::Device)>)> {
        let mut client = openrgb::Client::connect(&self.openrgb)?;
        let devices = client.devices()?;
        let named = openrgb::identities(&devices)
            .into_iter()
            .zip(devices)
            .collect();
        Ok((client, named))
    }
    fn devices(&mut self) -> Option<&Vec<(String, openrgb::Device)>> {
        let fresh = self
            .devices
            .as_ref()
            .is_some_and(|(at, _)| at.elapsed() < Duration::from_secs(5));
        if !fresh {
            self.devices = self.ask().ok().map(|(_, named)| (Instant::now(), named));
            if let Some((_, named)) = self.devices.take() {
                // A device that was reset or reconnected shows something else again.
                if !self.all_showing(&named) {
                    self.pending = true;
                }
                self.devices = Some((Instant::now(), named));
            }
        }
        self.devices.as_ref().map(|(_, d)| d)
    }
    /// Send the chosen lighting to every device there (or just `only`). A light that is
    /// missing (still starting, unplugged) fails only a change to it: the others are not
    /// sent theirs again and again while it is away, and when it comes back, devices()
    /// finds it not showing its choice and makes the lighting pending again.
    fn apply(&mut self, only: Option<&str>) -> std::io::Result<()> {
        let (mut client, named) = self.ask()?;
        let wanted = self
            .chosen
            .as_object()
            .map(|m| {
                m.keys()
                    .filter(|k| only.is_none_or(|o| o == k.as_str()))
                    .cloned()
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        let mut missing = wanted.len();
        for (key, d) in &named {
            if let (true, Some(want)) = (wanted.contains(key), self.chosen.get(key)) {
                apply_light(&mut client, d, want)?;
                missing -= 1;
            }
        }
        self.devices = None; // read again, so the next look sees what they show now
        if missing > 0 && only.is_some() {
            return Err(std::io::Error::other("That light was not found"));
        }
        Ok(())
    }
    /// Every device with a saved choice shows it now.
    fn all_showing(&self, named: &[(String, openrgb::Device)]) -> bool {
        named
            .iter()
            .all(|(key, d)| self.chosen.get(key).is_none_or(|want| shows(d, want)))
    }
    fn status(&mut self) -> Value {
        let chosen = self.chosen.clone();
        match self.devices() {
            Some(named) => json!({
                "status": if named.is_empty() { "none_reported" } else { "detected" },
                "devices": named.iter().map(|(key, d)| {
                    let mut v = d.to_json();
                    v["key"] = json!(key);
                    v["chosen"] = chosen.get(key).cloned().unwrap_or(Value::Null);
                    v
                }).collect::<Vec<_>>()}),
            None => json!({"status": "not_running", "devices": []}),
        }
    }
    fn change(&mut self, request: &Value) -> Value {
        let key = request["device"].as_str().unwrap_or("").to_string();
        let known = self.chosen.get(&key).is_some()
            || self
                .devices()
                .is_some_and(|d| d.iter().any(|(k, _)| k == &key));
        if !known {
            return refuse(
                "E42",
                "That light was not found. Reload the page and try again.",
            );
        }
        let previous = self.chosen.get(&key).cloned().unwrap_or(Value::Null);
        match light_from(request, &previous) {
            Ok(want) => {
                self.chosen[&key] = want;
                if self.save().is_err() {
                    // Not kept after a restart, so not changed now either.
                    self.chosen[&key] = previous;
                    if self.chosen[&key].is_null() {
                        if let Some(map) = self.chosen.as_object_mut() {
                            map.remove(&key);
                        }
                    }
                    return coded("E46");
                }
                // Shown at once; if OpenRGB is not answering, the service retries.
                if self.apply(Some(&key)).is_ok() {
                    json!({"ok": true})
                } else {
                    self.pending = true;
                    json!({"ok": true, "note": "Saved. The light changes once OpenRGB is running."})
                }
            }
            Err(e) => e,
        }
    }
}

/* ---------- fans ---------- */
pub struct Fans {
    pub controller: Controller,
    detecting: Arc<AtomicBool>,
    cancel: Arc<AtomicBool>,
    detect: Value,
    /// The detection worker, waited for before the service exits.
    worker: Option<JoinHandle<()>>,
    /// A recovery record that couldn't be read at start (shown on the page).
    recovery: Option<String>,
    config: PathBuf,
    run_dir: PathBuf,
    /// Fan groups: outputs that share one setting, by group id ("g1"…).
    groups: BTreeMap<String, FanGroup>,
    /// Names given to fans (speed sensors), by fan id.
    fan_names: BTreeMap<String, String>,
    /// The program that controls this Mac's fans, for the page (FanPrograms::view).
    program: Value,
}
/// Outputs that share one setting. Every member's own setting is the group's (with the
/// member's own name and Detect fans' findings), so fan control and its safety rules
/// still work output by output.
#[derive(Clone, Debug, PartialEq)]
pub struct FanGroup {
    pub name: String,
    pub outputs: Vec<String>,
    pub setting: Setting,
}
const MAX_GROUPS: usize = 8;
const MAX_GROUP_OUTPUTS: usize = 16;
/// A name typed on the page: no control characters, at most 40 characters, trimmed.
fn clean_name(value: &Value) -> String {
    value
        .as_str()
        .unwrap_or("")
        .chars()
        .filter(|c| !c.is_control())
        .take(40)
        .collect::<String>()
        .trim()
        .to_string()
}
fn group_from(value: &Value) -> Option<FanGroup> {
    let name = clean_name(&value["name"]);
    let outputs: Vec<String> = value["outputs"]
        .as_array()?
        .iter()
        .filter_map(|o| o.as_str().map(str::to_string))
        .take(MAX_GROUP_OUTPUTS)
        .collect();
    let mut setting = fans::setting_for(&outputs, &value["setting"]).ok()?;
    setting.name = String::new();
    setting.fans = vec![];
    (!name.is_empty() && !outputs.is_empty()).then_some(FanGroup {
        name,
        outputs,
        setting,
    })
}
fn group_json(g: &FanGroup) -> Value {
    json!({"name": g.name, "outputs": g.outputs, "setting": fans::setting_json(&g.setting)})
}
fn settings_json(c: &Controller) -> serde_json::Map<String, Value> {
    c.settings
        .iter()
        .map(|(k, v)| (k.clone(), fans::setting_json(v)))
        .collect()
}
impl Fans {
    pub fn new(controller: Controller, config: PathBuf, run_dir: PathBuf) -> Self {
        Fans {
            controller: controller.with_journal(run_dir.join(JOURNALS[0])),
            detecting: Arc::new(AtomicBool::new(false)),
            cancel: Arc::new(AtomicBool::new(false)),
            detect: json!({"running": false}),
            worker: None,
            recovery: None,
            config,
            run_dir,
            groups: BTreeMap::new(),
            fan_names: BTreeMap::new(),
            program: Value::Null,
        }
    }
    /// The saved groups and fan names (only with fan control switched on: a group sets
    /// its outputs' settings). Every member follows its group's setting again.
    pub fn load_groups_and_names(&mut self) {
        let saved = common::json(&self.config.join("fans.json"), 1_000_000);
        self.groups = saved["groups"]
            .as_object()
            .map(|m| {
                m.iter()
                    .filter_map(|(k, v)| Some((k.clone(), group_from(v)?)))
                    .take(MAX_GROUPS)
                    .collect()
            })
            .unwrap_or_default();
        // An output is in one group at most: a later group never takes one already taken.
        let mut taken = std::collections::BTreeSet::new();
        for g in self.groups.values_mut() {
            g.outputs.retain(|o| taken.insert(o.clone()));
        }
        self.groups.retain(|_, g| !g.outputs.is_empty());
        self.fan_names = saved["fan_names"]
            .as_object()
            .map(|m| {
                m.iter()
                    .map(|(k, v)| (k.clone(), clean_name(v)))
                    .filter(|(k, v)| !v.is_empty() && k.len() < 400)
                    .collect()
            })
            .unwrap_or_default();
        for g in self.groups.clone().values() {
            self.apply_group(g);
        }
    }
    /// Every member of a group to the group's setting, keeping its own name and fans.
    fn apply_group(&mut self, g: &FanGroup) {
        for id in &g.outputs {
            let own = self.controller.settings.get(id);
            let mut setting = g.setting.clone();
            setting.name = own.map(|s| s.name.clone()).unwrap_or_default();
            setting.fans = own.map(|s| s.fans.clone()).unwrap_or_default();
            self.controller.settings.insert(id.clone(), setting);
        }
    }
    fn group_of(&self, output: &str) -> Option<(&String, &FanGroup)> {
        self.groups
            .iter()
            .find(|(_, g)| g.outputs.iter().any(|o| o == output))
    }
    fn save(&self) -> Result<()> {
        let groups: serde_json::Map<String, Value> = self
            .groups
            .iter()
            .map(|(k, g)| (k.clone(), group_json(g)))
            .collect();
        common::atomic_json(
            &self.config.join("fans.json"),
            &json!({"format": "neko-fans-v1", "outputs": settings_json(&self.controller),
                "groups": groups, "fan_names": self.fan_names}),
        )
    }
    fn status(&self) -> Value {
        let groups: serde_json::Map<String, Value> = self
            .groups
            .iter()
            .map(|(k, g)| (k.clone(), group_json(g)))
            .collect();
        json!({"inventory": fans::inventory_json(&self.controller.inventory),
            "settings": settings_json(&self.controller), "state": self.controller.status,
            "groups": groups, "fan_names": self.fan_names, "program": self.program,
            "detect": self.detect, "floor": fans::MIN_FLOOR, "recovery": self.recovery})
    }
    /// NekoServer sets, or has not given back yet, a fan of an Intel Mac.
    fn sets_a_mac_fan(&self) -> bool {
        let c = &self.controller;
        c.originals.keys().any(|id| mac_fan::is_mac_fan(id))
            || c.settings
                .iter()
                .any(|(id, s)| mac_fan::is_mac_fan(id) && s.mode != fans::Mode::Automatic)
    }
    /// A speed asked for a Mac's fan that another program controls, or will at the next
    /// start: refused until the person has let NekoServer control it.
    fn program_first(&self, request: &Value) -> Option<Value> {
        let asks_a_mac_fan = asked_outputs(request).into_iter().any(mac_fan::is_mac_fan);
        let sets_a_speed = request["setting"]["mode"] != "auto" && request["delete"] != true;
        let in_the_way = match self.program["state"].as_str() {
            Some("active") => true,
            Some("at_start") => !self.sets_a_mac_fan(),
            _ => false,
        };
        if !(asks_a_mac_fan && sets_a_speed && in_the_way) {
            return None;
        }
        let known = |key: &str| self.program[key].as_str().unwrap_or("");
        if self.program["can_stop"] != true {
            return Some(cannot_stop(known("name"), known("unit")));
        }
        Some(refuse(
            "E42",
            &filled(
                "{program} is set up to control this Mac's fans. Select \"Let NekoServer control this fan\" on the fan's card first.",
                &[("program", &Technical(known("name")))],
            ),
        ))
    }
    /// The change asked for with "Let NekoServer control this fan", once no other program
    /// is in the way: undone when a fan doesn't take the speed it is given.
    fn change_and_check(&mut self, request: &Value) -> std::result::Result<Value, NotTaken> {
        let before = (
            self.controller.settings.clone(),
            self.groups.clone(),
            self.fan_names.clone(),
        );
        let answer = if request["outputs"].is_array() {
            self.change_group(request)
        } else {
            self.change(request)
        };
        if answer["ok"] != true {
            return Err(NotTaken::Refused(answer));
        }
        let taken = asked_outputs(request).iter().all(|id| {
            self.controller
                .status
                .get(*id)
                .is_some_and(|s| s["mode"] == "controlled")
        });
        if taken {
            return Ok(answer);
        }
        (self.controller.settings, self.groups, self.fan_names) = before;
        // A save that fails here is made good by the next one; the fan is given back now.
        let _ = self.save();
        self.controller.step();
        Err(NotTaken::ByTheFan)
    }
    /// A setting asked for, checked against this board (its curve's temperatures) and
    /// these outputs.
    fn checked_setting<S: AsRef<str>>(
        &self,
        outputs: &[S],
        value: &Value,
    ) -> std::result::Result<Setting, Value> {
        let setting = fans::setting_for(outputs, value).map_err(|e| refuse("E42", e))?;
        if let fans::Mode::Curve { sensors, .. } = &setting.mode {
            let temps = &self.controller.inventory.temps;
            if !sensors.iter().all(|s| temps.iter().any(|t| &t.id == s)) {
                return Err(refuse(
                    "E42",
                    "That temperature sensor was not found. Reload the page and try again.",
                ));
            }
        }
        Ok(setting)
    }
    /// Saved, or put back as it was when it can't be (so a restart can't surprise anyone).
    fn save_or_undo(
        &mut self,
        settings: BTreeMap<String, Setting>,
        groups: BTreeMap<String, FanGroup>,
        names: BTreeMap<String, String>,
    ) -> Value {
        if self.save().is_err() {
            self.controller.settings = settings;
            self.groups = groups;
            self.fan_names = names;
            return coded("E46");
        }
        if !self.detecting.load(Ordering::SeqCst) {
            self.controller.step();
        }
        json!({"ok": true})
    }
    /// Make, change or remove a group. Outputs leaving a group (or a removed group's)
    /// keep the setting they had, so no fan changes speed by surprise.
    fn change_group(&mut self, request: &Value) -> Value {
        let id = request["group"].as_str().unwrap_or("").to_string();
        if !id.is_empty() && !self.groups.contains_key(&id) {
            return refuse(
                "E42",
                "That fan group was not found. Reload the page and try again.",
            );
        }
        let before = (
            self.controller.settings.clone(),
            self.groups.clone(),
            self.fan_names.clone(),
        );
        if request["delete"] == true {
            if id.is_empty() {
                return refuse(
                    "E42",
                    "That fan group was not found. Reload the page and try again.",
                );
            }
            self.groups.remove(&id);
            return self.save_or_undo(before.0, before.1, before.2);
        }
        let name = clean_name(&request["name"]);
        if name.is_empty() {
            return refuse("E42", "Give the group a name");
        }
        let mut outputs: Vec<String> = Vec::new();
        for o in request["outputs"].as_array().into_iter().flatten() {
            let Some(o) = o.as_str() else {
                return refuse(
                    "E42",
                    "That fan output was not found. Reload the page and try again.",
                );
            };
            if !self.controller.inventory.outputs.iter().any(|x| x.id == o) {
                return refuse(
                    "E42",
                    "That fan output was not found. Reload the page and try again.",
                );
            }
            if self.group_of(o).is_some_and(|(other, _)| *other != id) {
                return refuse("E42", "A fan output can be in only one group");
            }
            if !outputs.iter().any(|x| x == o) {
                outputs.push(o.to_string());
            }
        }
        if outputs.len() < 2 {
            return refuse("E42", "A group needs at least 2 fan outputs");
        }
        if outputs.len() > MAX_GROUP_OUTPUTS {
            return refuse("E42", "A group can have at most 16 fan outputs");
        }
        let mut setting = match self.checked_setting(&outputs, &request["setting"]) {
            Ok(s) => s,
            Err(refused) => return refused,
        };
        setting.name = String::new();
        setting.fans = vec![];
        let id = if id.is_empty() {
            if self.groups.len() >= MAX_GROUPS {
                return refuse("E42", "You can have at most 8 fan groups");
            }
            (1..)
                .map(|n| format!("g{n}"))
                .find(|g| !self.groups.contains_key(g))
                .unwrap_or_default()
        } else {
            id
        };
        let group = FanGroup {
            name,
            outputs,
            setting,
        };
        self.apply_group(&group);
        self.groups.insert(id.clone(), group);
        let mut answer = self.save_or_undo(before.0, before.1, before.2);
        if answer["ok"] == true {
            answer["group"] = json!(id);
        }
        answer
    }
    /// Name a fan output or a fan (an empty name takes it away).
    fn change_name(&mut self, request: &Value) -> Value {
        let id = request["id"].as_str().unwrap_or("").to_string();
        let name = clean_name(&request["name"]);
        let before = (
            self.controller.settings.clone(),
            self.groups.clone(),
            self.fan_names.clone(),
        );
        match request["kind"].as_str() {
            Some("output") if self.controller.inventory.outputs.iter().any(|o| o.id == id) => {
                let min = fans::floor_of(&id);
                self.controller
                    .settings
                    .entry(id)
                    .or_insert(Setting {
                        mode: fans::Mode::Automatic,
                        min,
                        name: String::new(),
                        fans: vec![],
                    })
                    .name = name;
            }
            Some("fan") if self.controller.inventory.fans.iter().any(|f| f.id == id) => {
                if name.is_empty() {
                    self.fan_names.remove(&id);
                } else {
                    self.fan_names.insert(id, name);
                }
            }
            Some("output") => {
                return refuse(
                    "E42",
                    "That fan output was not found. Reload the page and try again.",
                )
            }
            Some("fan") => {
                return refuse(
                    "E42",
                    "That fan was not found. Reload the page and try again.",
                )
            }
            _ => {
                return refuse(
                    "E42",
                    "This request is not supported. Reload the page and try again.",
                )
            }
        }
        self.save_or_undo(before.0, before.1, before.2)
    }
    fn change(&mut self, request: &Value) -> Value {
        let id = request["output"].as_str().unwrap_or("");
        if !self.controller.inventory.outputs.iter().any(|o| o.id == id) {
            return refuse(
                "E42",
                "That fan output was not found. Reload the page and try again.",
            );
        }
        if let Some((_, g)) = self.group_of(id) {
            return refuse(
                "E42",
                &format!(
                    "This output belongs to the group \u{201c}{}\u{201d}. Change the group instead, or take the output out of the group first.",
                    g.name
                ),
            );
        }
        let mut setting = match self.checked_setting(&[id], &request["setting"]) {
            Ok(v) => v,
            Err(refused) => return refused,
        };
        // Detect's findings stay with the output.
        if setting.fans.is_empty() {
            setting.fans = self
                .controller
                .settings
                .get(id)
                .map(|o| o.fans.clone())
                .unwrap_or_default();
        }
        let previous = self.controller.settings.insert(id.to_string(), setting);
        if self.save().is_err() {
            // Not kept after a restart, so the fan keeps its current setting.
            match previous {
                Some(p) => self.controller.settings.insert(id.to_string(), p),
                None => self.controller.settings.remove(id),
            };
            return coded("E46");
        }
        if !self.detecting.load(Ordering::SeqCst) {
            self.controller.step();
        }
        json!({"ok": true})
    }
}

/// The outputs a request to set fans names: one, or a group's.
fn asked_outputs(request: &Value) -> Vec<&str> {
    let one = request["output"].as_str().into_iter();
    let members = request["outputs"].as_array().into_iter().flatten();
    one.chain(members.filter_map(Value::as_str)).collect()
}
/// Why a fan let to NekoServer did not follow it.
enum NotTaken {
    /// The change itself was refused, with this answer.
    Refused(Value),
    /// The fan did not take its speed.
    ByTheFan,
}

/// The running service: four locks. Only `programs` is held while another (the fans') is
/// taken, never the other way round.
pub struct Service {
    pub fans: Mutex<Fans>,
    pub lights: Mutex<Lighting>,
    pub gate: Mutex<Gate>,
    programs: Mutex<FanPrograms>,
    /// The last lighting answer, shown while OpenRGB is busy answering someone else.
    shown_lights: Mutex<Value>,
    /// Lighting switched on in setup. When off, OpenRGB is never asked or changed.
    lighting: bool,
    /// The program lighting needs that this Linux does not offer (its name), when that is why
    /// lighting is off; None when setup switched it off.
    lights_missing: Option<String>,
    /// Fan control switched on in setup. When off, no fan is ever taken over (any left
    /// over from before is handed back) and fan changes are refused.
    fans_on: bool,
    /// The dashboard's settings (which apps are installed, and the drives), for the app
    /// controls; None when they are off.
    config: Option<PathBuf>,
    pub actions: Arc<apps::Actions>,
    host: Arc<apps::Host>,
    /// The dashboard's Media folders page (media_folders.rs): one change at a time.
    media: media_folders::Folders,
    /// "Who can see this dashboard" in Settings (owners.rs): one change at a time.
    owners: crate::owners::Owners,
    /// The Drives page (storage.rs): one job at a time.
    storage: storage::Storage,
    /// The Restore page (restore.rs): one job at a time.
    restores: restore::Restores,
}
/// What setup switched on besides lighting.
pub struct Options {
    pub fans: bool,
    pub lights_missing: Option<String>,
    pub config: Option<PathBuf>,
    pub media: media_folders::Folders,
    pub storage: storage::Storage,
    pub restores: restore::Restores,
    /// The other programs that control a Mac's fans.
    pub programs: FanPrograms,
}
/// The tests' starting point; the control service builds its Options in full.
#[cfg(test)]
impl Default for Options {
    fn default() -> Self {
        Options {
            fans: true,
            lights_missing: None,
            config: None,
            media: media_folders::Folders::default(),
            storage: storage::Storage::default(),
            restores: restore::Restores::default(),
            programs: FanPrograms::new(
                Path::new("/nonexistent"),
                Arc::new(|_| (-1, String::new())),
            ),
        }
    }
}
impl Service {
    /// `lighting`: switched on in setup (when off, OpenRGB is never asked or changed).
    #[cfg(test)]
    pub fn new(fans: Fans, lights: Lighting, gate: Gate, lighting: bool) -> Arc<Self> {
        Self::with(fans, lights, gate, lighting, Options::default())
    }
    pub fn with(
        fans: Fans,
        lights: Lighting,
        gate: Gate,
        lighting: bool,
        options: Options,
    ) -> Arc<Self> {
        Arc::new(Service {
            fans: Mutex::new(fans),
            lights: Mutex::new(lights),
            gate: Mutex::new(gate),
            programs: Mutex::new(options.programs),
            shown_lights: Mutex::new(json!({"status": "not_running", "devices": []})),
            lighting,
            lights_missing: options.lights_missing,
            fans_on: options.fans,
            config: options.config,
            actions: Arc::default(),
            host: Arc::default(),
            media: options.media,
            owners: crate::owners::Owners::default(),
            storage: options.storage,
            restores: options.restores,
        })
    }
    fn lights_status(&self) -> Value {
        if let Some(missing) = &self.lights_missing {
            return json!({"status": "not_available", "missing": missing, "devices": []});
        }
        if !self.lighting {
            return json!({"status": "disabled", "devices": []});
        }
        let fresh = self.lights.try_lock().ok().map(|mut l| l.status());
        let mut shown = self
            .shown_lights
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if let Some(v) = fresh {
            *shown = v;
        }
        shown.clone()
    }
    /// The fans, also after a request thread panicked while holding them: a poisoned lock
    /// would otherwise stop every fan step for good, with no restart to hand them back.
    pub fn fans(&self) -> std::sync::MutexGuard<'_, Fans> {
        self.fans
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    fn programs(&self) -> std::sync::MutexGuard<'_, FanPrograms> {
        self.programs
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    /// Look whether another program controls this Mac's fans, and put back one NekoServer
    /// had switched off once NekoServer sets none of them any more (also after a crash
    /// between the two, or with fan control switched off in setup).
    pub(crate) fn look_after_programs(&self) {
        let mut programs = self.programs();
        let (here, wanted) = {
            let f = self.fans();
            (f.controller.inventory.has_mac_fan(), f.sets_a_mac_fan())
        };
        let held = programs.holds_any();
        if !held && !(here && self.fans_on) {
            return;
        }
        if held && !wanted {
            programs.give_back();
        } else {
            programs.look();
        }
        self.tell_fans(&programs);
    }
    /// What is known of the other programs, to fan control and the page.
    fn tell_fans(&self, programs: &FanPrograms) {
        let mut f = self.fans();
        f.controller.other_program = programs.verdict();
        f.program = programs.view(f.sets_a_mac_fan());
    }
    /// "Let NekoServer control this fan": the program that controls it is stopped and kept
    /// from starting, then the fan gets its setting. When either doesn't work, the program
    /// is put back as it was.
    fn take_fan_over(&self, request: &Value) -> Value {
        let mut programs = self.programs();
        if let Some(refused) = self.not_to_take(request) {
            return refused;
        }
        let name = self.fans().program["name"].as_str().map(str::to_string);
        let stopped = programs.stop();
        self.tell_fans(&programs);
        if let Err(why) = stopped {
            return not_stopped(why);
        }
        let changed = self.fans().change_and_check(request);
        let failed = match changed {
            Ok(answer) => {
                self.tell_fans(&programs);
                return answer;
            }
            Err(failed) => failed,
        };
        let back = programs.give_back();
        self.tell_fans(&programs);
        match failed {
            NotTaken::Refused(answer) => answer,
            NotTaken::ByTheFan => refuse("E42", &fan_kept_away(name.as_deref(), back)),
        }
    }
    /// Why a fan can't be let to NekoServer, before anything is changed.
    fn not_to_take(&self, request: &Value) -> Option<Value> {
        let f = self.fans();
        let asked = asked_outputs(request);
        if asked.is_empty() || !asked.iter().all(|id| mac_fan::is_mac_fan(id)) {
            return Some(refuse("E42", FAN_NOT_FOUND));
        }
        if f.detecting.load(Ordering::SeqCst) {
            return Some(refuse(
                "E42",
                "Fan detection is running. Wait until it has finished, then try again.",
            ));
        }
        match f.checked_setting(&asked, &request["setting"]) {
            Ok(s) if s.mode == fans::Mode::Automatic => Some(refuse("E42", NOT_SUPPORTED)),
            Ok(_) => None,
            Err(refused) => Some(refused),
        }
    }
    /// Stop a running detection and wait until it has handed every fan back.
    pub fn stop_detection(&self) {
        let worker = {
            let mut f = self.fans();
            f.cancel.store(true, Ordering::SeqCst);
            f.worker.take()
        };
        if let Some(w) = worker {
            let _ = w.join();
        }
    }
}

/// "Let NekoServer control this fan" (serve.rs lets it take longer than a fan change).
pub(crate) const TAKE_FAN_OVER: &str = "fan_take_over";
/// The report for a helper (serve.rs waits longer for it too).
pub(crate) const REPORT: &str = "diagnostic_report";
fn fan_control_off(service: &Service) -> Option<Value> {
    (!service.fans_on).then(|| {
        refuse(
            "E42",
            "Fan control is switched off in setup. (The setting is \"fan_control\": false.)",
        )
    })
}
/// A fan's or a group's setting. The program that controlled a Mac's fans before comes
/// back once NekoServer sets none of them any more.
fn set_fans(service: &Service, op: &str, request: &Value) -> Value {
    let (answer, let_go) = {
        let mut f = service.fans();
        if let Some(refused) = f.program_first(request) {
            return refused;
        }
        let set_one = f.sets_a_mac_fan();
        let answer = if op == "fan" {
            f.change(request)
        } else {
            f.change_group(request)
        };
        (answer, set_one && !f.sets_a_mac_fan())
    };
    if let_go {
        service.look_after_programs();
    }
    answer
}
const FAN_NOT_FOUND: &str = "That fan output was not found. Reload the page and try again.";
const NOT_SUPPORTED: &str = "This request is not supported. Reload the page and try again.";
/// The command that switches a program off by hand.
fn stop_command(unit: &str) -> Technical<String> {
    Technical(format!("sudo systemctl disable --now {unit}"))
}
/// The answer about a program that NekoServer couldn't switch on again as it was.
fn cannot_stop(name: &str, unit: &str) -> Value {
    refuse(
        "E42",
        &filled(
            "NekoServer can't switch {program} off. To do it yourself, run {command} on the server, then set the fan here.",
            &[("program", &Technical(name)), ("command", &stop_command(unit))],
        ),
    )
}
/// Why the program that controls a fan could not be switched off, and what to do.
fn not_stopped(why: Refused) -> Value {
    match why {
        Refused::NoAnswer => refuse(
            "E42",
            "NekoServer couldn't check which program controls this fan. Try again in a minute.",
        ),
        Refused::NotSaved => coded("E46"),
        Refused::CannotStop(p) => cannot_stop(p.name, p.unit),
        Refused::KeptRunning(p) => refuse(
            "E42",
            &filled(
                "{program} didn't stop, so NekoServer left this fan to it. To stop it yourself, run {command} on the server.",
                &[("program", &Technical(p.name)), ("command", &stop_command(p.unit))],
            ),
        ),
    }
}
/// A fan that took no speed from NekoServer, and who controls it now: the `program` that
/// did before, when there was one and it is `back`.
fn fan_kept_away(program: Option<&str>, back: bool) -> String {
    let Some(program) = program else {
        return "The fan didn't accept a speed from NekoServer, so the Mac controls it again."
            .to_string();
    };
    let sentence = if back {
        "The fan didn't accept a speed from NekoServer, so {program} controls it again."
    } else {
        "The fan didn't accept a speed from NekoServer, so the Mac controls it. NekoServer couldn't start {program} again yet and keeps trying."
    };
    filled(sentence, &[("program", &Technical(program))])
}

/// A request of the Backup cards page, once its PIN is checked.
fn cards_answer(service: &Service, op: &str, request: &Value) -> Value {
    // Writing, checking and taking cards back run the card service, which needs the
    // media drive too.
    let starts_job = matches!(op, "cards_write" | "cards_take_back" | "cards_check");
    if let Some(refused) = service
        .config
        .as_deref()
        .filter(|_| starts_job)
        .and_then(|c| job_drive_missing(&common::json(c, 64000)))
    {
        return refused;
    }
    crate::cards::page::answer(service.config.as_deref(), &restore_tool(), op, request)
}
/// A request of the Family Nest page, once its PIN is checked.
fn nest_answer(service: &Service, op: &str, request: &Value) -> Value {
    let held = apps_held(op, request, Path::new(*common::OPERATION_LOCK));
    if let Some(refused) = held.or_else(|| nest_waits(op, &apps::journals())) {
        return refused;
    }
    // The dashboard's settings (the drives NekoServer uses, which a Recovery Kit is
    // never saved on) with the Family Nest's and the family library's own settings,
    // which setup writes.
    let mut cfg = service
        .config
        .as_deref()
        .map(|c| common::json(c, 2_000_000))
        .unwrap_or(json!({}));
    cfg["nest"] = common::json(Path::new(crate::nest::fact("settings")), 64_000);
    cfg["library"] = common::json(Path::new(crate::nest::fact("library_settings")), 64_000);
    crate::nest::page::answer(&cfg, op, request)
}

/// One request from the web server (a JSON object; `local` is set by the web server).
pub fn answer(service: &Arc<Service>, request: &Value) -> Value {
    let unavailable = || coded("E21");
    let op = request["op"].as_str().unwrap_or("");
    // The web server's own question about each caller (owner.rs), never the page's: it does
    // not wait for the PIN's lock.
    if op == crate::owner::ADDED {
        return crate::owners::added(service.config.as_deref());
    }
    let Ok(mut gate) = service.gate.lock() else {
        return unavailable();
    };
    match op {
        "unlock" => return gate.unlock(request["pin"].as_str().unwrap_or(""), request),
        "status" => {
            let access = json!({"local": request["local"] == true, "pin_set": gate.pin_set(),
                "unlocked": gate.allowed(request), "signed_in": gate.signed_in(request)});
            drop(gate);
            let mut fans = service.fans().status();
            fans["enabled"] = json!(service.fans_on);
            return json!({"ok": true, "format": "neko-control-v1", "fans": fans,
                "lights": service.lights_status(), "access": access,
                "apps": {"available": service.config.is_some(), "actions": service.actions.list()}});
        }
        _ => {}
    }
    // The Backup cards page: every one of its requests needs the PIN, on the
    // server too, like the app controls: it writes onto a card plugged into the server.
    if op.starts_with("cards_") {
        if let Some(refused) = pin_page_refused(&mut gate, request, PinPage::Cards) {
            return refused;
        }
        drop(gate);
        return cards_answer(service, op, request);
    }
    // The Family Nest page: every request needs the PIN, on the server too, like
    // the backup cards: it shows invites and Recovery Kits, which open a home's backups.
    if op.starts_with("nest_") {
        if let Some(refused) = pin_page_refused(&mut gate, request, PinPage::Nest) {
            return refused;
        }
        drop(gate);
        return nest_answer(service, op, request);
    }
    // Switching off another program is more than a fan change: it needs the PIN on the
    // server too.
    if op == TAKE_FAN_OVER {
        if let Some(refused) = pin_page_refused(&mut gate, request, PinPage::FanProgram) {
            return refused;
        }
        drop(gate);
        return fan_control_off(service).unwrap_or_else(|| service.take_fan_over(request));
    }
    // The report for a helper only reads, but it brings together what is otherwise spread
    // out: it needs the PIN on the server too.
    if op == REPORT {
        if let Some(refused) = pin_page_refused(&mut gate, request, PinPage::Report) {
            return refused;
        }
        drop(gate);
        return crate::report::answer(service.config.as_deref());
    }
    if op.starts_with("app_") || op.starts_with("desktop_") {
        if let Some(refused) = pin_page_refused(&mut gate, request, PinPage::Apps) {
            return refused;
        }
        // Letting old backups go is consent to delete them: the PIN is typed again.
        if storage::needs_pin(op, request) || op == OLD_BACKUPS_GO {
            if let Some(refused) = gate.check_pin(request["pin"].as_str().unwrap_or(""), request) {
                return refused;
            }
        }
        drop(gate);
        return app_control(service, op, request);
    }
    if !gate.allowed(request) {
        return if gate.pin_set() {
            coded("E43")
        } else {
            refuse("E43", "Changing fans and lights from another device needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh")
        };
    }
    drop(gate);
    if ["fan", "fan_group", "fan_name", "detect", "detect_cancel"].contains(&op) {
        if let Some(refused) = fan_control_off(service) {
            return refused;
        }
    }
    match op {
        "fan" | "fan_group" => set_fans(service, op, request),
        "fan_name" => service.fans().change_name(request),
        "detect" => start_detect(service),
        "detect_cancel" => {
            service.fans().cancel.store(true, Ordering::SeqCst);
            json!({"ok": true})
        }
        "light" if service.lights_missing.is_some() => refuse(
            "E42",
            "This server's Linux doesn't offer the programs NekoServer needs to control RGB lighting.",
        ),
        "light" if !service.lighting => refuse(
            "E42",
            "Lighting is switched off in setup. (The setting is \"rgb\": false.)",
        ),
        "light" => service
            .lights
            .lock()
            .map_or_else(|_| unavailable(), |mut l| l.change(request)),
        _ => refuse(
            "E42",
            "This request is not supported. Reload the page and try again.",
        ),
    }
}

/// The release's restore tool, which setup puts beside this program (modules/dashboard.py)
/// and enrolment writes onto every backup card.
fn restore_tool() -> PathBuf {
    // nosemgrep: rust.lang.security.current-exe.current-exe - Linux's /proc/self/exe, this root-owned program's own path; only its folder is used
    std::env::current_exe()
        .ok()
        .and_then(|p| {
            p.parent()
                .map(|d| d.join(crate::cards::fact("restore_tool")))
        })
        .unwrap_or_default()
}

/// The app controls that start, stop, update or move an app (or Docker with it). The
/// update check and joining the beta start the check, whose unit starts Docker.
const CHANGES_APPS: [&str; 12] = [
    "app_restart",
    "app_add",
    "app_remove",
    "app_update_now",
    "app_upgrade_nekoserver",
    "app_update_run",
    "app_media_change",
    "app_recommended_sources",
    "app_streaming_key",
    "app_download_vpn",
    "app_update_check",
    "app_release_channel",
];

/// The Family Nest page's requests that start one of its jobs, or write on the drives.
const NEST_JOBS: [&str; 7] = [
    "nest_backup",
    "nest_restore",
    "nest_slot_create",
    "nest_slot_change",
    "nest_maintain",
    "nest_check",
    "nest_kit_save",
];

/// Refused while another program holds the operation lock: a Drives job stops Docker and
/// the apps while it moves their files, and an app started then would write onto the old
/// place. A Family Nest job would too (a restore into a folder already copied), or hold a
/// drive the job must let go of; a family library change would be cut off when an Add or a
/// Media folders change restarts the apps it writes into. Looking (state, checks, the
/// Drives page, a Media folders look) goes on.
fn apps_held(op: &str, request: &Value, operation_lock: &Path) -> Option<Value> {
    let changes =
        CHANGES_APPS.contains(&op) || NEST_JOBS.contains(&op) || NEST_LIBRARY.contains(&op);
    let looks = op == "app_media_change" && request["change"] == "look";
    (changes && !looks && assist::held(operation_lock)).then(|| {
        let (code, units) = common::probe(
            &[
                "systemctl",
                "list-units",
                "--no-legend",
                "--state=active,activating",
                "nekoserver-add@*",
                "nekoserver-media-folders.service",
                "nekoserver-media-overflow.service",
                "nekoserver-upgrade@*",
                "nekoserver-upgrade-resume.service",
                "nekoserver-storage.service",
                "nekoserver-restore.service",
            ],
            10,
        );
        refuse("E47", held_words(if code == 0 { &units } else { "" }))
    })
}

/// The Family Nest page's requests that write into Jellyfin, Navidrome and Seerr.
const NEST_LIBRARY: [&str; 4] = [
    "nest_library_add",
    "nest_library_change",
    "nest_library_remove",
    "nest_library_mark",
];

/// A Family Nest job, or a family library change, refused while a job it waits for is at
/// work or left unfinished (apps::waits_for); looking goes on.
fn nest_waits(op: &str, journals: &[&Path; 7]) -> Option<Value> {
    let change = if NEST_JOBS.contains(&op) {
        apps::Change::Drives
    } else if NEST_LIBRARY.contains(&op) {
        apps::Change::Settings
    } else {
        return None;
    };
    job_waits(change, journals)
}

/// Why "Run now" of a backup is refused while another job is at work (`why`,
/// assist::job_blocked), with when to try again.
fn not_now(why: &str) -> String {
    filled("{why} Try again when it is done.", &[("why", &why)])
}
/// The refusal of a change that waits for another job (apps::waits_for), in its words.
fn job_waits(change: apps::Change, journals: &[&Path; 7]) -> Option<Value> {
    let job = apps::waits_for(change, journals)?;
    Some(refuse(
        "E47",
        &filled("{job} Try again when it is done.", &[("job", &job)]),
    ))
}

/// What a refused app change says: the job holding the operation lock, named from the
/// units systemd lists as running (`units`), with the page that shows how far it is; or
/// another job, such as a drive move.
fn held_words(units: &str) -> &'static str {
    if units.contains(":remove") {
        "Nothing was changed. An app is being removed right now. Try again when it is done. The Add apps page shows its progress."
    } else if units.contains("nekoserver-add@") {
        "Nothing was changed. An app is being added right now. Try again when it is done. The Add apps page shows its progress."
    } else if units.contains("nekoserver-media-") {
        "Nothing was changed. A change from the Media folders page is still running. Copying files into the library can take hours. Try again when it is done. The Media folders page shows its progress."
    } else if units.contains("nekoserver-upgrade") {
        "Nothing was changed. NekoServer is upgrading right now. Try again when it is done. The NekoServer upgrade section of the Updates page shows its progress."
    } else if units.contains("nekoserver-restore") && !units.contains("nekoserver-storage") {
        // The Restore page's looks run in the same unit, also during a Drives change.
        "Nothing was changed. A restore from a backup is running right now. Try again when it is done. The Restore page shows its progress."
    } else {
        "Nothing was changed. A change to your drives, or another NekoServer task, is running right now. Try again when it is done."
    }
}

/// The same for Ask Neko's approved repairs that change an app, as the control each one
/// stands for (a backup run has its own check, assist::job_blocked).
fn repair_held(kind: &str, operation_lock: &Path) -> Option<Value> {
    let op = match kind {
        "restart_app" => "app_restart",
        "update_check" => "app_update_check",
        "update_app" => "app_update_run",
        _ => return None,
    };
    apps_held(op, &Value::Null, operation_lock)
}

/// A page whose every request needs the PIN, on the server too.
#[derive(Clone, Copy)]
enum PinPage {
    Cards,
    Nest,
    Apps,
    FanProgram,
    Report,
}
/// Why a page that always needs the PIN refuses: no PIN chosen yet, or this browser not
/// signed in.
fn pin_page_refused(gate: &mut Gate, request: &Value, page: PinPage) -> Option<Value> {
    if !gate.pin_set() {
        let words = match page {
            PinPage::Cards => "The Backup cards page needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh",
            PinPage::Nest => "The Family Nest page needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh",
            PinPage::FanProgram => "Letting NekoServer control this fan switches off another program, so it needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh",
            PinPage::Report => "The report needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh",
            PinPage::Apps => "App controls need a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh",
        };
        return Some(refuse("E43", words));
    }
    (!gate.signed_in(request)).then(|| coded("E43"))
}
/// A PIN asked for before one was chosen.
const NO_PIN: &str = "Your server has no PIN yet. To choose one, run setup again in a terminal on the server: sudo bash install.sh";

/// Restart a server app, or close a desktop app (the PIN is already checked).
fn app_control(service: &Arc<Service>, op: &str, request: &Value) -> Value {
    if let Some(refused) = apps_held(op, request, Path::new(*common::OPERATION_LOCK)) {
        return refused;
    }
    let process = || {
        let pid = request["pid"]
            .as_u64()
            .filter(|p| (2..=u64::from(u32::MAX)).contains(p))?;
        Some((pid as u32, request["start"].as_u64()?))
    };
    if let "desktop_close" | "desktop_force" = op {
        return match process() {
            Some((pid, start)) => apps::Close {
                host: service.host.clone(),
                pid,
                start,
                force: op == "desktop_force",
                actions: &service.actions,
            }
            .start(),
            None => refuse("E42", "Which program? Reload the page and try again."),
        };
    }
    // Every server app control needs the dashboard's settings.
    let Some(config) = &service.config else {
        return refuse("E42", "App controls are switched off on this server");
    };
    match op {
        "app_restart" => match request["app"].as_str() {
            Some(app) => apps::Restart {
                config,
                app,
                actions: &service.actions,
            }
            .start(),
            None => refuse("E42", "Which app? Reload the page and try again."),
        },
        "app_update_now" => match (request["app"].as_str(), request["sig"].as_str()) {
            (Some(app), Some(sig)) => update_now(config, app, sig),
            _ => refuse("E42", "Which update? Reload the page and try again."),
        },
        // A version chosen for the update night, chosen no more.
        "app_update_not_now" => match (request["app"].as_str(), request["sig"].as_str()) {
            (Some(app), Some(sig)) => update_not_now(config, app, sig),
            _ => refuse("E42", "Which update? Reload the page and try again."),
        },
        // Both start a background service, so closing the page stops nothing; the
        // Updates page shows its progress (its job report).
        "app_upgrade_nekoserver" => match request["tag"].as_str() {
            Some(tag) => start_upgrade(config, tag),
            None => refuse("E42", "Which release? Reload the page and try again."),
        },
        // "Add them" or "No thanks" for the recommended download sources an update found
        // Prowlarr lacking (media-connect.py): a background service, as for the upgrade.
        "app_recommended_sources" => match request["answer"].as_str() {
            Some(answer @ ("yes" | "no")) => start_recommended_sources(config, answer),
            _ => refuse(
                "E42",
                "Add the new sources, or not? Reload the page and try again.",
            ),
        },
        // The TMDB key streaming in Jellyfin needs, pasted on the dashboard: given to
        // P2P Stream by a background service (p2p_stream.py set-key).
        "app_streaming_key" => match request["key"].as_str() {
            Some(key) => start_streaming_key(config, key),
            None => refuse("E42", "Which key? Reload the page and try again."),
        },
        // The Downloads through a VPN card on the Apps page: switch it on or off, or give a
        // new VPN file; set up by a background service (download_vpn.py apply).
        "app_download_vpn" => download_vpn(config, request),
        OLD_BACKUPS_GO => old_backups_go(config, request),
        // The Add apps page: setup run for one app or extra, by a background service
        // (add_apps.py), so closing the page stops nothing; the page shows its progress.
        "app_add" => start_add(config, request),
        // Its Remove button: the same service, which takes the app away and keeps its data
        // (remove_apps.py).
        "app_remove" => start_remove(config, request),
        // "Who can see this dashboard" in Settings (owners.rs).
        "app_owners_state" => service.owners.state(config),
        "app_owners_change" => service.owners.change(config, request),
        // "Join the beta" or "Leave the beta" on the Updates page.
        "app_release_channel" => match request["channel"].as_str() {
            Some(channel @ ("beta" | "stable")) => choose_channel(config, channel),
            _ => refuse(
                "E42",
                "Join the beta, or leave it? Reload the page and try again.",
            ),
        },
        "app_update_run" | "app_update_check" => start_update_job(
            config,
            op,
            request["app"].as_str().unwrap_or(""),
            request["sig"].as_str().unwrap_or(""),
        ),
        // Ask Neko (assist.rs): the question made ready for the model, a suggested repair
        // checked, an approved one run.
        "app_ask" | "app_assist_check" | "app_assist_run" => {
            assistant(service, config, op, request)
        }
        // The Media folders page (media_folders.rs): its changes are made as root by
        // media_locations.py, in a service of their own, so closing the page stops nothing.
        "app_media_state" | "app_media_change" | "app_media_browse" => {
            media_request(service, config, op, request)
        }
        // The Drives page (storage.rs): its jobs run as root in a service of their own.
        "app_storage_state"
        | "app_storage_look"
        | "app_drive_use"
        | "app_drive_release"
        | "app_data_move"
        | "app_data_move_back"
        | "app_data_delete_old"
        | "app_mirror_add"
        | "app_data_retry"
        | "app_data_give_up" => storage_request(service, config, op, request),
        // The Restore page (restore.rs): its jobs run as root in a service of their own.
        restore::STATE => service.restores.state(),
        restore::START => restore_request(service, config, request),
        _ => refuse(
            "E42",
            "This request is not supported. Reload the page and try again.",
        ),
    }
}

/// The app SSD's folder, when it is mounted and is the drive setup chose
/// (backup::guard_data): the place the app controls keep what they change.
fn guarded_ssd(config: &Path, cfg: &Value) -> Result<PathBuf> {
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    crate::backup::guard_data(config, &data)?;
    Ok(data)
}
/// A request of the Media folders page (the PIN is already checked). A change needs the
/// app SSD: the code that makes it, and the settings, are kept there.
fn media_request(service: &Arc<Service>, config: &Path, op: &str, request: &Value) -> Value {
    let cfg = common::json(config, 64000);
    if op == "app_media_change" {
        let connected = guarded_ssd(config, &cfg);
        if connected.is_err() {
            return refuse("E47", "Your apps drive is not connected, so your media folders can't be changed now. Nothing was changed. Connect the drive, or restart your server, then try again.");
        }
        if let Some(refused) = media_change_waits(request, &apps::journals()) {
            return refused;
        }
    }
    media_folders::answer(&service.media, op, request, &cfg).unwrap_or_else(|| {
        refuse(
            "E42",
            "This request is not supported. Reload the page and try again.",
        )
    })
}
/// A Media folders change restarts the media apps and writes into their settings, so it
/// waits as the TMDB key does. A look changes nothing and never waits (as in
/// media_locations.py), or the page could not show the folders while a job is unfinished.
fn media_change_waits(request: &Value, journals: &[&Path; 7]) -> Option<Value> {
    if request["change"] == "look" {
        return None;
    }
    job_waits(apps::Change::Settings, journals)
}
/// A request of the Drives page (the PIN is already checked). A job needs the app SSD:
/// the code that runs it, and the settings, are kept there.
fn storage_request(service: &Arc<Service>, config: &Path, op: &str, request: &Value) -> Value {
    let cfg = common::json(config, 64000);
    if op != "app_storage_state" {
        let connected = guarded_ssd(config, &cfg);
        if connected.is_err() {
            return refuse("E47", "Your apps drive is not connected, so your drives can't be changed now. Nothing was changed. Connect the drive, or restart your server, then try again.");
        }
    }
    storage::answer(&service.storage, op, request, &cfg).unwrap_or_else(|| {
        refuse(
            "E42",
            "This request is not supported. Reload the page and try again.",
        )
    })
}
/// A job of the Restore page (the PIN is already checked). It needs the app SSD, where the
/// code that runs it is kept; a restore waits for every other task, a look for none.
fn restore_request(service: &Arc<Service>, config: &Path, request: &Value) -> Value {
    if guarded_ssd(config, &common::json(config, 64000)).is_err() {
        return refuse("E47", "Your apps drive is not connected, so nothing can be restored now. Connect the drive, or restart your server, then try again.");
    }
    if restore::writes(request) {
        let lock = Path::new(*common::OPERATION_LOCK);
        let busy = assist::job_blocked(lock, &assist::unit_active).or_else(nest_restoring);
        if let Some(why) = busy {
            return refuse("E47", &not_now(&why));
        }
    }
    service.restores.start(request)
}
/// A restore from a Family Nest at work (its job holds no lock the others take).
fn nest_restoring() -> Option<String> {
    let units = format!("{}{NEST_RESTORE}*", crate::nest::fact("unit"));
    let (code, found) = common::probe(
        &[
            "systemctl",
            "list-units",
            "--no-legend",
            "--state=active,activating",
            &units,
        ],
        10,
    );
    (code == 0 && !found.trim().is_empty())
        .then(|| "A restore from a Family Nest is running.".to_string())
}
/// The Family Nest job that restores, as its unit names it (nest/page.rs unit).
const NEST_RESTORE: &str = "restore";
/// Ask Neko's three requests (the PIN is already checked). The app SSD must be the one
/// setup chose, and the assistant set up on it.
fn assistant(service: &Arc<Service>, config: &Path, op: &str, request: &Value) -> Value {
    // One time limit for making a question ready, the SSD's check included, well inside
    // the web service's wait for this answer.
    let until = Instant::now() + assist::PREPARE;
    let cfg = common::json(config, 64000);
    let Ok(data) = guarded_ssd(config, &cfg) else {
        return refuse(
            "E42",
            "Your apps drive is not connected, so Ask Neko can't check your server right now. Connect the drive, then try again.",
        );
    };
    let Some(model) = assist::model(&cfg, &data) else {
        return refuse("E42", "Ask Neko is not set up on this server.");
    };
    let status = common::json(Path::new(assist::STATUS), 2_000_000);
    if op == "app_ask" {
        // Downloaded during setup, never shipped with NekoServer: when it is not there
        // (yet), say so rather than ask Ollama for it.
        let have = assist::ollama_models(assist::OLLAMA);
        if let Some(why) = assist::model_missing(&data, &model, have.as_deref()) {
            return refuse("E21", &sentences([assist::NOT_AVAILABLE, &why]));
        }
        return ask(&cfg, &data, &status, &model, request, until);
    }
    let id = request["action"].as_str().unwrap_or("");
    let checked = match assist::repair(&cfg, &status, &data, id) {
        Ok(checked) => checked,
        Err(why) => {
            // Anything outside the list is refused and noted in the control service's log.
            eprintln!(
                "Ask Neko: repair refused ({}): {why}",
                id.chars().take(60).collect::<String>()
            );
            return refuse("E42", &why);
        }
    };
    if op == "app_assist_check" {
        return json!({"ok": true, "id": checked.id, "does": checked.does, "warning": checked.warning, "sig": checked.sig});
    }
    run_repair(
        service,
        config,
        &checked,
        request["sig"].as_str().unwrap_or(""),
    )
}
/// The question, made ready for the model: the messages (the readings summary, and the
/// attention item asked about with its log lines, every secret taken out), the repairs
/// it may suggest, and the excerpt the page may put in a bug report.
fn ask(
    cfg: &Value,
    data: &Path,
    status: &Value,
    model: &str,
    request: &Value,
    until: Instant,
) -> Value {
    let Some(question) = assist::question(&request["question"]) else {
        return refuse("E42", "What would you like to ask Neko?");
    };
    let about = assist::item_id(&request["item"])
        .and_then(|id| assist::item(status, id))
        .map(|(words, source)| match assist::log_lines(&source, until) {
            Some(log) => (words, log),
            // Not read in time: left out, and said so, rather than keeping the page waiting.
            None => (format!("{words}\n{}", assist::LOG_LATE), String::new()),
        });
    let known = assist::known_secrets(cfg, data);
    let repairs = assist::offered(cfg, status, data);
    let mut messages = assist::messages(
        &question,
        &assist::summary(status, common::now()),
        about.as_ref().map(|(w, l)| (w.as_str(), l.as_str())),
        &repairs,
        &known,
    );
    // A follow-up: the page's last question and Neko's answer to it come first.
    if let Some((asked, said)) = assist::earlier(&request["before"]) {
        messages = assist::follow_up(messages, (&asked, &said), &known);
    }
    let excerpt = about
        .map(|(words, log)| assist::redact(&format!("{words}\n{log}"), &known))
        .unwrap_or_default();
    // The question as the page may keep and copy it: what was typed, with the same
    // secrets taken out as for the model (a password pasted into it, say).
    json!({"ok": true, "model": model, "threads": assist::threads(data), "messages": messages, "excerpt": excerpt,
        "question": assist::redact(&question, &known),
        "repairs": repairs.iter().map(|(id, _)| id).collect::<Vec<_>>()})
}
/// An approved repair (checked again just before): each one an operation the dashboard
/// already has. `shown`: the version the card named, for an update (its signature).
fn run_repair(
    service: &Arc<Service>,
    config: &Path,
    checked: &assist::Repair,
    shown: &str,
) -> Value {
    let id = checked.id.as_str();
    let (kind, name) = id.split_once(':').unwrap_or((id, ""));
    if let Some(refused) = repair_held(kind, Path::new(*common::OPERATION_LOCK)) {
        return refused;
    }
    eprintln!("Ask Neko: running the approved repair {id}");
    match kind {
        "restart_app" => apps::Restart {
            config,
            app: name,
            actions: &service.actions,
        }
        .start(),
        "update_check" => start_update_job(config, "app_update_check", "", ""),
        "update_app" => match assist::approved_update(checked, shown) {
            Ok(sig) => start_update_job(config, "app_update_run", name, &sig),
            Err(why) => {
                // The page shows the card afresh, with the version waiting now.
                let mut answer = refuse("E42", why);
                answer["changed"] = json!(true);
                answer
            }
        },
        "run_job" => {
            let Some((job, unit, _)) = assist::JOBS.iter().find(|j| j.0 == name) else {
                return refuse("E42", "That backup does not run on this server");
            };
            if let Some(why) =
                assist::job_blocked(Path::new(*common::OPERATION_LOCK), &assist::unit_active)
            {
                return refuse("E47", &not_now(&why));
            }
            if let Some(refused) = job_drive_missing(&common::json(config, 64000)) {
                return refused;
            }
            match common::probe(&["systemctl", "start", "--no-block", unit], 30) {
                (0, _) => {
                    json!({"ok": true, "job": job, "message": "Started. This page and the Backups page show how it ends."})
                }
                _ => refuse(
                    "E47",
                    "The backup couldn't start. The Backups page shows why.",
                ),
            }
        }
        _ => refuse("E42", "Ask Neko can't run that fix."),
    }
}
/// "Install at the next update night" for a version the daily check found: it skips its
/// settling days (an urgent fix, say). The PIN is already checked.
fn update_now(config: &Path, app: &str, sig: &str) -> Value {
    if !crate::updates::valid_signature(sig) {
        return refuse("E42", "Which update? Reload the page and try again.");
    }
    let cfg = common::json(config, 64000);
    let chosen =
        guarded_ssd(config, &cfg).and_then(|data| crate::updates::approve(&data, app, sig));
    match chosen {
        Ok(version) => {
            let next = crate::collect::timer_of("nekoserver-updates")["next_run_at"].as_f64();
            json!({"ok": true, "message": format!("{app} {version} will be installed at the next update night ({}). Your server checks it afterwards and goes back to the old version if it fails.", update_night(&cfg, next))})
        }
        Err(e) => refuse("E42", &e.to_string()),
    }
}
/// "Don't install it" for a version chosen for the update night. The PIN is already checked.
fn update_not_now(config: &Path, app: &str, sig: &str) -> Value {
    let cfg = common::json(config, 64000);
    let still_chosen = guarded_ssd(config, &cfg).and_then(|data| {
        crate::updates::unchoose(&data, app, sig)?;
        let chosen = crate::maintenance::immich_upgrade::choices(&cfg, &data, common::now());
        Ok(chosen["apps"][app] == sig)
    });
    match still_chosen {
        Ok(false) => json!({"ok": true, "message": filled(
            "{app} stays as it is at the next update night. You can choose this version again on the Updates page.",
            &[("app", &apps::app_name(app))],
        )}),
        Ok(true) => refuse("E42", "This version is also approved in my-config.json, with \"immich_major_update\" under \"maintenance\". Empty that setting, then run setup again: sudo bash install.sh"),
        Err(e) => refuse("E42", &e.to_string()),
    }
}
/// When the weekly update night next runs, as people say it: from its timer's next run
/// (`next_run_at`), which is not tonight once the night's run is past and skips the 1st of
/// the month; else the day setup's "update_day" names (Mon to Sun, Wednesday when it is
/// not set).
fn update_night(cfg: &Value, next_run_at: Option<f64>) -> String {
    use chrono::TimeZone;
    if let Some(at) = next_run_at.and_then(|at| chrono::Local.timestamp_opt(at as i64, 0).single())
    {
        return at.format("%H:%M on %A %-d %B").to_string();
    }
    let day = match cfg["maintenance"]["update_day"].as_str().unwrap_or("Wed") {
        "Mon" => "Monday",
        "Tue" => "Tuesday",
        "Thu" => "Thursday",
        "Fri" => "Friday",
        "Sat" => "Saturday",
        "Sun" => "Sunday",
        _ => "Wednesday",
    };
    format!("{day} night")
}
/// The answer to the new recommended download sources, given to setup's own step.
fn start_recommended_sources(config: &Path, answer: &str) -> Value {
    if let Some(refused) = job_drive_missing(&common::json(config, 64000)) {
        return refused;
    }
    if let Some(refused) = job_waits(apps::Change::Settings, &apps::journals()) {
        return refused;
    }
    let unit = format!("nekoserver-recommended-sources@{answer}.service");
    let said = if answer == "yes" {
        "Adding the new download sources to Prowlarr. This takes a minute. Then you find them in Prowlarr's list."
    } else {
        "Prowlarr stays as it is. You can still add the new sources in Prowlarr itself."
    };
    match common::probe(&["systemctl", "start", "--no-block", &unit], 30) {
        (0, _) => json!({"ok": true, "message": said}),
        _ => refuse(
            "E47",
            "NekoServer couldn't start this. Setup or an update may be running. Try again when it is done.",
        ),
    }
}
/// One fact of where the pasted TMDB key waits for the service that gives it to P2P
/// Stream, which removes it once it is given (shared.json "streaming_key", p2p_stream.py
/// KEY_WAITING).
fn streaming_key(fact: &str) -> &'static str {
    common::SHARED["streaming_key"][fact].as_str().unwrap_or("")
}
/// The key kept in its own folder on the SSD, readable by root only: setup makes that
/// folder (when streaming in Jellyfin is set up), and it is the only part of the secrets
/// folder this service may write to. Without it (setup not run since the update) the key
/// has nowhere to go, which is said plainly.
fn keep_streaming_key(data: &Path, key: &str) -> std::result::Result<(), &'static str> {
    let folder = data.join(streaming_key("folder"));
    if !fs::symlink_metadata(&folder).is_ok_and(|m| m.is_dir()) {
        return Err("Nothing was changed. Your apps drive has no place for the key yet, because setup has not run since NekoServer was updated. Run the upgrade again, or run setup again, then paste the key again. The setup command is: sudo bash install.sh");
    }
    common::atomic(&folder.join(streaming_key("file")), key.as_bytes(), 0o600)
        .map_err(|_| "The key couldn't be saved on your apps drive. Nothing was changed.")
}
/// A TMDB key as themoviedb.org shows it (Settings, API): the API Key, 32 hexadecimal
/// characters, or the longer API Read Access Token. Nothing else is written anywhere.
fn tmdb_key_shape(key: &str) -> bool {
    let api_key = key.len() == 32 && key.bytes().all(|b| b.is_ascii_hexdigit());
    let token = key.starts_with("eyJ")
        && (40..=1200).contains(&key.len())
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b));
    api_key || token
}
/// The TMDB key pasted on the dashboard, given to streaming in Jellyfin: kept for the
/// background service, which hands it to P2P Stream; never in a log or a reply.
fn start_streaming_key(config: &Path, key: &str) -> Value {
    let key = key.trim();
    if !tmdb_key_shape(key) {
        return refuse(
            "E42",
            "That does not look like a TMDB key. On themoviedb.org, open Settings, then API, and copy the API Key. It has 32 letters and digits.",
        );
    }
    let cfg = common::json(config, 64000);
    let Ok(data) = guarded_ssd(config, &cfg) else {
        return refuse(
            "E47",
            "The key couldn't be saved on your apps drive. Check that the drive is connected. Nothing was changed.",
        );
    };
    if let Some(refused) = job_drive_missing(&cfg) {
        return refused;
    }
    if let Some(refused) = job_waits(apps::Change::Settings, &apps::journals()) {
        return refused;
    }
    if let Err(said) = keep_streaming_key(&data, key) {
        return refuse("E47", said);
    }
    match common::probe(
        &[
            "systemctl",
            "start",
            "--no-block",
            "nekoserver-streaming-key.service",
        ],
        30,
    ) {
        (0, _) => {
            json!({"ok": true, "message": "Giving the key to streaming in Jellyfin. This takes a minute. Then search Jellyfin for a film you do not have."})
        }
        _ => refuse(
            "E47",
            "NekoServer couldn't start this. Setup or an update may be running. Try again when it is done.",
        ),
    }
}
/// The Downloads through a VPN card (the PIN is already checked): a new VPN file (with its
/// login, for an OpenVPN file that asks for one) is checked and kept root-only on the app
/// SSD, the switch is kept there too, and the background service then sets qBittorrent and
/// Prowlarr up for it. A refused file changes nothing.
fn download_vpn(config: &Path, request: &Value) -> Value {
    use crate::download_vpn as vpn;
    let switch = match request["switch"].as_str() {
        Some("on") => Some(true),
        Some("off") => Some(false),
        None => None,
        Some(_) => {
            return refuse(
                "E42",
                "Switch it on, or off? Reload the page and try again.",
            )
        }
    };
    let file = request["file"].as_str().filter(|f| !f.trim().is_empty());
    if switch.is_none() && file.is_none() {
        return refuse("E42", "Which VPN file? Reload the page and try again.");
    }
    let cfg = common::json(config, 64000);
    let Ok(data) = guarded_ssd(config, &cfg) else {
        return refuse(
            "E47",
            "Your apps drive is not connected, so nothing can change now. Nothing was changed.",
        );
    };
    if let Some(refused) = job_drive_missing(&cfg) {
        return refused;
    }
    if let Some(refused) = job_waits(apps::Change::Settings, &apps::journals()) {
        return refused;
    }
    if let Some(text) = file {
        let login = match (request["user"].as_str(), request["password"].as_str()) {
            (Some(u), Some(p)) if !u.is_empty() || !p.is_empty() => Some((u, p)),
            _ => None,
        };
        if let Err(why) = vpn::keep(&data, text, login) {
            return refuse("E42", &why);
        }
    }
    if switch == Some(true) && vpn::kept(&data).is_none() {
        return refuse(
            "E42",
            "Add the file from your VPN provider first. The VPN can't be switched on without it.",
        );
    }
    if let Some(on) = switch {
        if vpn::choose(&data, on, common::now()).is_err() {
            return refuse(
                "E47",
                "Your choice couldn't be saved on your apps drive. Check that the drive is connected. Nothing was changed.",
            );
        }
    }
    let unit = common::SHARED["download_vpn"]["service"]
        .as_str()
        .unwrap_or("");
    if common::probe(&["systemctl", "start", "--no-block", unit], 30).0 != 0 {
        return refuse(
            "E47",
            "NekoServer couldn't start this. Setup or an update may be running. Try again when it is done.",
        );
    }
    let message = match switch {
        Some(true) => "Switching the download VPN on. qBittorrent restarts inside the VPN. This card shows when it is running.",
        Some(false) => "Switching the download VPN off. qBittorrent restarts without it, on your home connection.",
        None => "The new VPN file is saved. If the VPN is on, it restarts with the new file. This card shows when it is running.",
    };
    json!({"ok": true, "message": message})
}
/// The Backups page's "Old backups may go": the backups from before the drive change
/// that the page showed (`origins`, each kind's from the reading collect.rs old_backups)
/// may go by the usual retention from now on. Only those: another kind, or another
/// origin, the page did not show stays held.
const OLD_BACKUPS_GO: &str = "app_old_backups_go";
fn old_backups_go(config: &Path, request: &Value) -> Value {
    let kinds = common::SHARED["old_backups"]["kinds"].as_array();
    let origin = |o: &Value| {
        o.as_str().is_some_and(|o| {
            o == crate::origin::EARLIER
                || (o.len() == 32 && o.bytes().all(|c| c.is_ascii_hexdigit()))
        })
    };
    let shown = request["origins"].as_object().filter(|shown| {
        !shown.is_empty()
            && shown.iter().all(|(kind, list)| {
                kinds.is_some_and(|k| k.contains(&json!(kind)))
                    && list
                        .as_array()
                        .is_some_and(|l| !l.is_empty() && l.iter().all(origin))
            })
    });
    let Some(shown) = shown else {
        return refuse(
            "E42",
            "Which old backups? Reload the page and try again. Nothing was changed.",
        );
    };
    let cfg = common::json(config, 64000);
    let Ok(data) = guarded_ssd(config, &cfg) else {
        return refuse(
            "E47",
            "Your apps drive is not connected, so nothing can change now. Nothing was changed.",
        );
    };
    for (kind, list) in shown {
        let origins: Vec<String> = list
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect();
        if crate::origin::release(&data, kind, &origins).is_err() {
            return refuse(
                "E47",
                "This couldn't be saved on your apps drive. Check that the drive is connected, then try again.",
            );
        }
    }
    json!({"ok": true, "message": "The backups from before the drive change can now be deleted. They are not deleted all at once. Each new backup deletes the oldest of them, so you keep as many backups as your settings ask for. Until then they stay."})
}
/// The channel chosen on the Updates page, kept on the SSD (updates::choose_channel); then
/// the release check runs at once, so a beta is offered without waiting for the daily one.
fn choose_channel(config: &Path, channel: &str) -> Value {
    let cfg = common::json(config, 64000);
    let kept = guarded_ssd(config, &cfg).and_then(|data| {
        crate::updates::choose_channel(&data, channel, common::now()).map(|()| data)
    });
    let Ok(data) = kept else {
        return refuse(
            "E47",
            "Your choice couldn't be saved on your apps drive. Check that the drive is connected. Nothing was changed.",
        );
    };
    // The release check needs every drive (drive_missing) and no unfinished job (its unit
    // starts Docker): otherwise the answer says the newest beta comes with a later daily
    // check. A check already at work looked on the old channel as it began, and starting
    // it again only joins it, so the answer says to look again once it has finished.
    let can_start = drive_missing(&cfg, Path::new("/dev/disk/by-uuid")).is_none()
        && apps::unfinished_job(&apps::journals()).is_none();
    let unit = "nekoserver-update-check.service";
    // The check is a oneshot: while it works, systemd calls it "activating".
    let running = crate::assist::unit_active(unit);
    // The check first waits for the jobs' lock, which a weekly USB copy holds for hours,
    // at most 3 hours (maintenance::job_lock). It is looked at before the check starts,
    // because the check takes it too.
    let lock_held = crate::assist::held(&data.join("installer/recovery.lock"));
    let checking = can_start
        && !running
        && common::probe(&["systemctl", "start", "--no-block", unit], 30).0 == 0;
    let message = match (channel, checking, running) {
        ("beta", true, _) if lock_held => "You joined the beta. Your server looks for the newest beta when the task that is running now is done, if that is within 3 hours, and offers it here then. The Backups page shows that task. Otherwise the next daily check offers the beta.",
        ("beta", true, _) => "You joined the beta. Your server is looking for the newest beta now. It shows up here in a minute or two.",
        ("beta", _, true) => "You joined the beta. An update check was already running, and it started before you joined. When it is done, press Check for updates to look for the newest beta.",
        ("beta", ..) => "You joined the beta. The newest beta shows up here after the next daily check.",
        _ => "You left the beta. From now on you are offered only stable releases. Your server keeps the release it has now until a newer stable one comes out.",
    };
    json!({"ok": true, "message": message})
}
/// "Upgrade NekoServer" to the release the daily check offered: upgrade.py, as a
/// background service (nekoserver-upgrade@<tag>), so closing the page stops nothing.
fn start_upgrade(config: &Path, tag: &str) -> Value {
    let cfg = common::json(config, 64000);
    let offered = guarded_ssd(config, &cfg).is_ok_and(|data| crate::updates::offered(&data, tag));
    if !offered || crate::updates::release_version(tag).is_none() {
        return refuse(
            "E42",
            "That release is no longer the one on offer. Press Check for updates to check again.",
        );
    }
    // An interrupted monthly update is left out: upgrade.py has the newer release finish it
    // first, which is the way on when this release can't finish it. An app backup's record
    // is said as for Update now, as no upgrade finishes it.
    let mut journals = apps::journals();
    journals[0] = Path::new("");
    if let Some(refused) = job_waits(apps::Change::Apps(None), &journals) {
        return refused;
    }
    if let Some(drive) = drive_missing(&cfg, Path::new("/dev/disk/by-uuid")) {
        return refuse("E47", &filled(
            "Your {drive} is not plugged in, or your server can't open it. NekoServer can't upgrade now, because the upgrade needs every drive. Nothing was changed. Connect the drive, then start the upgrade again.",
            &[("drive", &drive)],
        ));
    }
    let unit = format!("nekoserver-upgrade@{tag}.service");
    match common::probe(&["systemctl", "start", "--no-block", &unit], 30) {
        (0, _) => json!({"ok": true, "message": filled(
            "Upgrading NekoServer to {tag}. You can close this page: the upgrade continues. The NekoServer upgrade section of the Updates page shows its progress.",
            &[("tag", &Technical(tag))],
        )}),
        _ => refuse("E47", "The upgrade couldn't start. An update or a backup may be running. The Backups page shows which one."),
    }
}
/// The service that adds `item` (nekoserver-add@<instance>.service), its instance built
/// only from the items and ticks shared.json lists ("add_apps"), never from the page's
/// words: None for anything else. `option`: the page's tick, for an item that has one.
fn add_unit(item: &str, option: bool) -> Option<String> {
    let facts = &common::SHARED["add_apps"];
    let known = facts["items"]
        .as_array()?
        .iter()
        .filter_map(Value::as_str)
        .find(|known| *known == item)?;
    let instance = match facts["choices"][known].as_str() {
        Some(choice) if option => format!("{known}:{choice}"),
        _ => known.to_string(),
    };
    Some(format!(
        "{}{instance}.service",
        facts["unit"].as_str().unwrap_or("nekoserver-add@")
    ))
}
/// "Add" on the Add apps page (the PIN is already checked): setup for one app or extra,
/// started as a background service. Refused when the page's list says it can't be on this
/// PC, while an upgrade or an unfinished app update is at work, and with a drive away
/// (setup needs them all). Another add, a drives job or a drive move holds the operation
/// lock, and app changes wait for it (apps_held).
fn start_add(config: &Path, request: &Value) -> Value {
    let item = request["item"].as_str().unwrap_or("");
    let Some(unit) = add_unit(item, request["option"] == true) else {
        return refuse("E42", "This can't be added from the dashboard");
    };
    let cfg = common::json(config, 2_000_000);
    let listed = cfg["add_apps"]["items"]
        .as_array()
        .and_then(|items| items.iter().find(|i| i["id"] == item));
    if let Some(why) = listed.and_then(|i| not_here_now(i, &packages_installed)) {
        return refuse(
            "E42",
            &filled(
                "This can't be added on this server: {why}",
                &[("why", &why)],
            ),
        );
    }
    let title = listed.and_then(|i| i["title"].as_str()).unwrap_or("it");
    start_setup_run(
        &cfg,
        &unit,
        "Your {drive} is not plugged in, or your server can't open it. Setup needs every drive. Nothing was changed. Connect the drive, then press Add again.",
        filled(
            "Adding {title}. You can close this page: adding continues. The Add apps page shows its progress.",
            &[("title", &title)],
        ),
    )
}
/// The service of an add or a removal started: refused while an upgrade or an unfinished
/// app update is at work, and with a drive away (`away`: what is then said, naming the
/// `{drive}`), as setup needs them all. `started`: what is said once it runs.
fn start_setup_run(cfg: &Value, unit: &str, away: &str, started: String) -> Value {
    if let Some(refused) = job_waits(apps::Change::Apps(None), &apps::journals()) {
        return refused;
    }
    if let Some(drive) = drive_missing(cfg, Path::new("/dev/disk/by-uuid")) {
        return refuse("E47", &filled(away, &[("drive", &drive)]));
    }
    match common::probe(&["systemctl", "start", "--no-block", unit], 30) {
        (0, _) => json!({"ok": true, "message": started}),
        _ => refuse("E47", "NekoServer couldn't start this. Setup, an upgrade or a backup may be running. Try again when it is done."),
    }
}
/// The service that removes `item`, its instance built only from the items and words
/// shared.json lists ("remove" under "add_apps"): None for a part that is no app.
/// `together`: the person said that the apps that need it go with it.
fn remove_unit(item: &str, together: bool) -> Option<String> {
    let facts = &common::SHARED["add_apps"];
    let known = facts["remove"]["items"]
        .as_array()?
        .iter()
        .filter_map(Value::as_str)
        .find(|known| *known == item)?;
    let word = facts["remove"][if together { "together" } else { "word" }].as_str()?;
    Some(format!("{}{known}:{word}.service", facts["unit"].as_str()?))
}
/// "Remove" on the Add apps page (the PIN is already checked): the app taken away and its
/// data kept, by the same background service as an add. An app that others need is refused
/// with their names, unless the page says that the person chose to remove them with it.
fn start_remove(config: &Path, request: &Value) -> Value {
    let item = request["item"].as_str().unwrap_or("");
    let together = request["option"] == true;
    let Some(unit) = remove_unit(item, together) else {
        return refuse("E42", "This can't be removed from the dashboard");
    };
    let cfg = common::json(config, 2_000_000);
    let removal = cfg["add_apps"]["items"]
        .as_array()
        .and_then(|items| items.iter().find(|i| i["id"] == item))
        .map(|i| i["removal"].clone())
        .unwrap_or_default();
    let title = removal["name"].as_str().unwrap_or("The app");
    if let Some(refused) = needed_by(&removal, title).filter(|_| !together) {
        return refused;
    }
    start_setup_run(
        &cfg,
        &unit,
        "Your {drive} is not plugged in, or your server can't open it. Setup needs every drive. Nothing was changed. Connect the drive, then press Remove again.",
        filled(
            "Removing {title}. Its data stays on your server. You can close this page: removing continues. The Add apps page shows its progress.",
            &[("title", &title)],
        ),
    )
}
/// The refusal of a removal of an app that other apps need, naming them; None when none does.
fn needed_by(removal: &Value, title: &str) -> Option<Value> {
    let apps: Vec<&str> = removal["needed_by"]
        .as_array()?
        .iter()
        .filter_map(Value::as_str)
        .collect();
    if apps.is_empty() {
        return None;
    }
    Some(refuse(
        "E42",
        &filled(
            "{title} is needed by {apps}. Nothing was changed. Remove them together with it, or remove them first.",
            &[("title", &title), ("apps", &listed(&apps, How::And))],
        ),
    ))
}
/// The drive a background job needs that is not connected, as the page names it, if any.
/// The services the dashboard's buttons start (an upgrade, Update now, Check for updates,
/// the recommended download sources, the TMDB key, the download VPN, Neko's backup run)
/// need the SSD and the HDD mounted (RequiresMountsFor): with one unplugged, systemd never
/// starts the service while `systemctl start --no-block` still succeeds, and the page
/// would say "started" and then nothing, so the button is refused first (joining the beta
/// keeps the choice and leaves the release check to a later daily one). A folder a NAS
/// shares, or a folder of the system disk, has no disk to look for; a folder of the one
/// drive both roles share (common::ONE_DRIVE) is looked for as that drive. A drive that
/// is there but did not mount (a Btrfs mirror that lost a disk, an ext4 disk that needs a
/// check) stops the services the same way.
fn drive_missing(cfg: &Value, by_uuid: &Path) -> Option<&'static str> {
    [
        ("data_ssd", "data_mount", "apps drive"),
        ("media_hdd", "media_mount", "media drive"),
    ]
    .into_iter()
    .find(|(key, mount, _)| {
        let record = &cfg["storage"][*key];
        let uuid = record["uuid"].as_str().unwrap_or("");
        let own_disk = record["folder"]
            .as_str()
            .is_none_or(|f| Path::new(f).starts_with(common::ONE_DRIVE))
            && !uuid.is_empty()
            && !uuid.contains('/')
            && !common::is_nfs_identity(uuid);
        own_disk
            && (!by_uuid.join(uuid).exists()
                || cfg[*mount]
                    .as_str()
                    .is_some_and(|m| !common::mounted(Path::new(m))))
    })
    .map(|(.., name)| name)
}
/// The refusal of a button whose background job needs a drive that is not connected.
fn job_drive_missing(cfg: &Value) -> Option<Value> {
    drive_missing(cfg, Path::new("/dev/disk/by-uuid")).map(|drive| {
        refuse("E47", &filled(
            "Your {drive} is not plugged in, or your server can't open it. This needs every drive. Nothing was changed. Connect the drive, then try again.",
            &[("drive", &drive)],
        ))
    })
}
/// "Update now" for one app, to the version `sig` shown on the page
/// (nekoserver-update-now@<app>:<sig>: the same snapshot, update, checks and undo as on
/// the update night), or "Check for updates" (the daily check, now).
fn start_update_job(config: &Path, op: &str, app: &str, sig: &str) -> Value {
    let cfg = common::json(config, 64000);
    if let Some(refused) = job_drive_missing(&cfg) {
        return refused;
    }
    let unit = if op == "app_update_check" {
        "nekoserver-update-check.service".to_string()
    } else {
        let Some(app) = apps::installed(&cfg).into_iter().find(|a| *a == app) else {
            // A part beside the apps (maintenance/parts.rs) has no Update now.
            let part = crate::maintenance::parts::PARTS
                .iter()
                .any(|p| p.name == app);
            return refuse("E42", match part {
                true => "This part updates only on an update night. On the Updates page, choose to install it at the next update night.",
                false => "That app is not installed on this server",
            });
        };
        let waiting = crate::updates::valid_signature(sig)
            && guarded_ssd(config, &cfg).is_ok_and(|data| {
                crate::updates::exact(&crate::updates::pending(&data), app, sig, &|_| true)
                    .is_some()
            });
        if !waiting {
            return refuse(
                "E42",
                "That version is no longer waiting to be installed. Press Check for updates to check again.",
            );
        }
        format!("nekoserver-update-now@{app}:{sig}.service")
    };
    if let Some(refused) = job_waits(apps::Change::Apps(None), &apps::journals()) {
        return refused;
    }
    let started = common::probe(&["systemctl", "start", "--no-block", &unit], 30).0 == 0;
    update_job_answer(op, app, started)
}
/// What "Update now" and "Check for updates" answer: the app by its name ("Jellyfin",
/// not "jellyfin"), and a check that could not start called a check, not an update.
fn update_job_answer(op: &str, app: &str, started: bool) -> Value {
    let check = op == "app_update_check";
    match (check, started) {
        (true, true) => json!({"ok": true, "message": "Checking for app updates now. The Updates page shows what it finds."}),
        (false, true) => json!({"ok": true, "message": filled(
            "Updating {app} now. A snapshot is taken first, so the previous version can be put back. You can close this page: the update continues. The Updates page shows its progress.",
            &[("app", &apps::app_name(app))],
        )}),
        (true, false) => refuse("E47", "The check for app updates couldn't start. An update or a backup may be running. The Backups page shows which one."),
        (false, false) => refuse("E47", &filled(
            "The update of {app} couldn't start. Another update or a backup may be running. The Backups page shows which one.",
            &[("app", &apps::app_name(app))],
        )),
    }
}
/// The temperatures detection watches: every sensor that can be read when it starts.
fn readable_temps(c: &Controller) -> Vec<String> {
    c.inventory
        .temps
        .iter()
        .filter(|t| c.temperature(&t.id).is_some())
        .map(|t| t.id.clone())
        .collect()
}
/// Why detection must stop now, if it must: a temperature of 85 °C, or a watched
/// temperature that can no longer be read (then nobody would know it was overheating).
fn detect_unsafe(c: &Controller, watched: &[String]) -> Option<&'static str> {
    let readings = watched
        .iter()
        .map(|id| c.temperature(id))
        .collect::<Vec<_>>();
    if readings.iter().any(Option::is_none) {
        return Some("Fan detection stopped because a temperature could no longer be read");
    }
    // The same limits as normal fan control (near a sensor's own critical limit, or
    // 95 °C), with detection's lower 85 °C ceiling on top.
    if c.emergency().is_some() {
        return Some(
            "Fan detection stopped because a sensor got close to its highest safe temperature",
        );
    }
    readings
        .iter()
        .flatten()
        .any(|v| *v >= 85.0)
        .then_some("Fan detection stopped because your server got too warm (85 °C)")
}
/// Wait `seconds`, watching for a stop, a cancel and the temperatures.
fn detect_wait(
    c: &Controller,
    seconds: u64,
    cancel: &AtomicBool,
    watched: &[String],
) -> Option<&'static str> {
    for _ in 0..seconds * 10 {
        thread::sleep(Duration::from_millis(100));
        if let Some(why) = detect_unsafe(c, watched) {
            return Some(why);
        }
        if cancel.load(Ordering::SeqCst) || STOP.load(Ordering::SeqCst) {
            return Some("Fan detection stopped. The motherboard controls the fans again.");
        }
    }
    None
}
/// Detection's error in words: when it stopped because of something its wait saw
/// (`why`: too warm, Stop pressed), that reason.
fn detect_error_said(e: fans::DetectError, why: Option<&str>) -> String {
    match (e, why) {
        (fans::DetectError::Stopped, Some(reason)) => reason.to_string(),
        (e, _) => e.to_string(),
    }
}
fn detect_finished(
    f: &mut Fans,
    result: std::result::Result<BTreeMap<String, Vec<String>>, String>,
) {
    match result {
        Ok(found) => {
            for (output, fans_found) in &found {
                let min = fans::floor_of(output);
                let entry = f
                    .controller
                    .settings
                    .entry(output.clone())
                    .or_insert(Setting {
                        mode: fans::Mode::Automatic,
                        min,
                        name: String::new(),
                        fans: vec![],
                    });
                entry.fans = fans_found.clone();
            }
            f.detect = match f.save() {
                Ok(()) => json!({"running": false, "result": found}),
                Err(_) => {
                    json!({"running": false, "result": found, "error": "The fans were found, but the result couldn't be saved (E46)"})
                }
            };
        }
        Err(e) => f.detect = json!({"running": false, "error": e}),
    }
}
fn start_detect(service: &Arc<Service>) -> Value {
    let mut f = service.fans();
    let total = f.controller.inventory.detectable().len();
    if total == 0 {
        return refuse("E42", "There is no fan output to test");
    }
    if f.detecting.swap(true, Ordering::SeqCst) {
        return refuse("E42", "Fan detection is already running");
    }
    // Never test with fans slowed down unless the temperatures are being watched.
    let watched = readable_temps(&f.controller);
    if watched.is_empty() {
        f.detecting.store(false, Ordering::SeqCst);
        return refuse(
            "E42",
            "No temperature can be read, so the fans can't be tested safely",
        );
    }
    f.cancel.store(false, Ordering::SeqCst);
    // Detection drives every output itself, so each must first be back with the
    // motherboard: otherwise it would record NekoServer's own setting as the original.
    if !f.controller.release_all() {
        f.detecting.store(false, Ordering::SeqCst);
        return refuse(
            "E42",
            "A fan didn't go back to motherboard control, so fan detection can't start",
        );
    }
    let inventory = f.controller.inventory.clone();
    f.detect = json!({"running": true, "done": 0, "total": total, "step": "Starting"});
    let (detecting, cancel) = (f.detecting.clone(), f.cancel.clone());
    // Its own journal: a crash mid-test still hands these fans back.
    let journal = f.run_dir.join(JOURNALS[1]);
    let service = service.clone();
    f.worker = Some(thread::spawn(move || {
        let mut probe = Controller::new(inventory, BTreeMap::new()).with_journal(journal);
        let mut done = 0;
        let mut why = None;
        let result = fans::detect(&mut probe, |c, seconds| {
            if seconds == 7 {
                let step = format!("Testing fan output {} of {total}", done + 1);
                service.fans().detect =
                    json!({"running": true, "done": done, "total": total, "step": step});
                done += 1;
            }
            why = detect_wait(c, seconds, &cancel, &watched);
            why.is_none()
        });
        let result = result.map_err(|e| detect_error_said(e, why));
        {
            let mut f = service.fans();
            detect_finished(&mut f, result);
            // Outputs that refused to go back: the fan loop keeps trying them.
            // Detection's journal is removed only once the main one holds them.
            let left = std::mem::take(&mut probe.originals);
            if !left.is_empty() && f.controller.adopt_originals(left).is_ok() {
                let _ = fs::remove_file(f.run_dir.join(JOURNALS[1]));
            }
        }
        detecting.store(false, Ordering::SeqCst);
    }));
    json!({"ok": true})
}

pub(crate) fn load_settings(config: &Path) -> BTreeMap<String, Setting> {
    common::json(&config.join("fans.json"), 1_000_000)["outputs"]
        .as_object()
        .map(|m| {
            m.iter()
                .filter_map(|(k, v)| Some((k.clone(), fans::setting_for(&[k], v).ok()?)))
                .collect()
        })
        .unwrap_or_default()
}
/// Give every fan in a journal back to the motherboard (after a crash too). Returns how
/// many went back, and the ones that didn't (still to do).
pub fn restore(hwmon: &Path, saved: &Value) -> (usize, BTreeMap<String, fans::Original>) {
    let inventory = fans::discover(hwmon);
    let mut restored = 0;
    let mut left = BTreeMap::new();
    for (id, original) in fans::originals_from(saved) {
        if fans::restore_in(&inventory, &id, &original) {
            restored += 1;
        } else {
            left.insert(id, original);
        }
    }
    (restored, left)
}
/// Every journal (fan control and detection). What could not be put back stays in the
/// main journal, so the next attempt (or the service, when it starts) tries again.
///
/// Detection's journal goes first, the main one last: for an output in both, the main
/// journal holds the setting from before NekoServer touched it, so that one wins. A
/// journal is only removed once nothing in it is left to do, or once what is left has
/// been safely written to the main journal.
///
/// Both journals are merged first (the main one wins for an output in both) and each
/// output is restored once. A journal that can't be read is never deleted or written
/// over: it is kept for diagnosis, and `unreadable_journals` reports it.
fn restore_journals(hwmon: &Path, run_dir: &Path) -> (usize, BTreeMap<String, fans::Original>) {
    let mut merged = BTreeMap::new();
    for name in JOURNALS.iter().rev() {
        if let Journal::Records(records) = read_journal(&run_dir.join(name)) {
            merged.extend(fans::originals_from(&records)); // main, read last, wins
        }
    }
    let (restored, left) = restore(hwmon, &fans::originals_json(&merged));
    let bad = unreadable_journals(run_dir);
    let main = run_dir.join(JOURNALS[0]);
    let keep_main = left.is_empty()
        || (!bad.contains(&main)
            && common::atomic_json(&main, &fans::originals_json(&left)).is_ok());
    if keep_main {
        for name in JOURNALS {
            let path = run_dir.join(name);
            let needed = path == main && !left.is_empty();
            if !needed && !bad.contains(&path) {
                let _ = fs::remove_file(path);
            }
        }
    } // else: every journal stays exactly as it was
    (restored, left)
}
enum Journal {
    Absent,
    Records(Value),
    Unreadable,
}
fn read_journal(path: &Path) -> Journal {
    match fs::read_to_string(path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Journal::Absent,
        Err(_) => Journal::Unreadable,
        Ok(text) => match serde_json::from_str::<Value>(&text) {
            Ok(v) if fans::originals_valid(&v) => Journal::Records(v),
            _ => Journal::Unreadable,
        },
    }
}
/// Journals that exist but can't be read (damaged): kept, and reported.
fn unreadable_journals(run_dir: &Path) -> Vec<PathBuf> {
    JOURNALS
        .iter()
        .map(|n| run_dir.join(n))
        .filter(|p| matches!(read_journal(p), Journal::Unreadable))
        .collect()
}
fn report_unreadable(run_dir: &Path) -> Option<String> {
    let bad = unreadable_journals(run_dir);
    (!bad.is_empty()).then(|| {
        filled(
            "Some fans may not be back under motherboard control: NekoServer couldn't read the file that says which fans it changed. Check that every fan behaves normally again. In Help, \"Fans don't change\" says how. The file was saved for checking: {files}",
            &[(
                "files",
                &Technical(listed(bad.iter().map(|p| p.display()), How::And)),
            )],
        )
    })
}

fn serve_socket(service: Arc<Service>) -> Result<()> {
    let path = Path::new(SOCKET);
    let _ = fs::remove_file(path);
    let listener = UnixListener::bind(path)?;
    // SAFETY: getgrnam reads the group database; the name is a NUL-terminated constant.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    let gid = unsafe {
        let g = libc::getgrnam(GROUP.as_ptr() as *const libc::c_char);
        if g.is_null() {
            None
        } else {
            Some((*g).gr_gid)
        }
    };
    if let Some(gid) = gid {
        std::os::unix::fs::chown(path, Some(0), Some(gid))?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o660))?;
    } else {
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
    }
    answer_on(listener, service);
    Ok(())
}

/// The web server's requests on `listener`, each answered on a thread of its own.
pub(crate) fn answer_on(listener: UnixListener, service: Arc<Service>) {
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            // One thread per request: a slow lighting answer never holds up a fan change.
            let service = service.clone();
            thread::spawn(move || {
                let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
                let mut line = String::new();
                let Ok(reading) = stream.try_clone() else {
                    return;
                };
                // Room for the largest request the web service passes on: a VPN file
                // (serve.rs VPN_FILE_BODY) with the PIN and the login.
                if BufReader::new(reading.take(REQUEST_LINE))
                    .read_line(&mut line)
                    .is_err()
                {
                    return;
                }
                let reply = match serde_json::from_str::<Value>(&line) {
                    Ok(request) if request.is_object() => answer(&service, &request),
                    _ => refuse(
                        "E42",
                        "This request is not supported. Reload the page and try again.",
                    ),
                };
                let mut stream = stream;
                let _ = writeln!(stream, "{reply}");
            });
        }
    });
}

/// Lighting is re-applied at start (OpenRGB may start later) and after a failed change,
/// on its own thread so OpenRGB never holds up the fans.
fn retry_lights(service: Arc<Service>) {
    thread::spawn(move || {
        while !STOP.load(Ordering::SeqCst) {
            if let Ok(mut l) = service.lights.lock() {
                l.devices(); // notices a reset or reconnected device (sets pending)
                if l.pending && l.apply(None).is_ok() {
                    l.pending = false;
                }
            }
            for _ in 0..100 {
                if STOP.load(Ordering::SeqCst) {
                    return;
                }
                thread::sleep(Duration::from_millis(100));
            }
        }
    });
}

/// How often the other programs that control a Mac's fans are looked for.
const PROGRAMS_EVERY: Duration = Duration::from_secs(10);
/// On a thread of its own, so a slow answer from systemd never holds up a fan step. Until
/// the first answer, a Mac's fans stay with the Mac. It is started once, and only when
/// `needed`: a computer without a Mac's fan never has it. True once it runs.
pub(crate) fn watch_programs(service: &Arc<Service>, watched: bool, needed: bool) -> bool {
    if watched || !needed {
        return watched;
    }
    let service = service.clone();
    thread::spawn(move || {
        while !STOP.load(Ordering::SeqCst) {
            service.look_after_programs();
            let looked = Instant::now();
            while looked.elapsed() < PROGRAMS_EVERY && !STOP.load(Ordering::SeqCst) {
                thread::sleep(Duration::from_millis(100));
            }
        }
    });
    true
}

/// One step of fan control (outputs found again every minute, or when one moved).
fn fan_step(service: &Service, hwmon: &Path, rediscovered: &mut Instant) {
    let mut f = service.fans();
    if f.detecting.load(Ordering::SeqCst) {
        return;
    }
    if rediscovered.elapsed() > Duration::from_secs(60) || f.controller.rediscover {
        f.controller.rediscover = false;
        // A driver loaded late (or a card added): pick up its outputs.
        f.controller.inventory = fans::discover(hwmon);
        *rediscovered = Instant::now();
    }
    f.controller.step();
}
/// While `busy` (up to `limit`), call `step` every `every`.
fn wait_while(busy: impl Fn() -> bool, limit: Duration, every: Duration, mut step: impl FnMut()) {
    let waiting = Instant::now();
    while busy() && waiting.elapsed() < limit {
        step();
        thread::sleep(every);
    }
}

fn set_pin(config: &Path) -> Result<()> {
    let mut pin = String::new();
    std::io::stdin().read_line(&mut pin)?;
    let pin = pin.trim();
    if !valid_new_pin(pin) {
        return Err(Error::new("A PIN is 6 to 8 digits"));
    }
    common::atomic_json(&config.join("pin.json"), &pin_record(pin, &random_hex(16)?))?;
    fs::set_permissions(config.join("pin.json"), fs::Permissions::from_mode(0o600))?;
    println!("PIN saved");
    Ok(())
}

pub fn run(a: &Args) -> Result<()> {
    common::require_root()?;
    let hwmon = PathBuf::from(HWMON);
    let run_dir = PathBuf::from(RUN_DIR);
    if a.flag("restore") {
        let (n, left) = restore_journals(&hwmon, &run_dir);
        println!("Fans: {n} outputs handed back to the motherboard");
        if let Some(problem) = report_unreadable(&run_dir) {
            return Err(Error::new(&problem));
        }
        if !left.is_empty() {
            return Err(Error::new(
                "Some fan outputs didn't go back to the motherboard. NekoServer tries again when this service starts",
            ));
        }
        return Ok(());
    }
    if a.flag("await-drives") {
        crate::startup::await_drives(&common::json(&a.path("config")?, 2_000_000));
        return Ok(());
    }
    let config = PathBuf::from(CONFIG_DIR);
    common::directory(&config, 0o700)?;
    if a.flag("set-pin") {
        return set_pin(&config);
    }
    // SAFETY: installing a handler that only stores to an atomic flag.
    // nosemgrep: rust.lang.security.unsafe-usage.unsafe-usage - sound: see SAFETY above
    unsafe {
        libc::signal(
            libc::SIGTERM,
            on_stop as extern "C" fn(libc::c_int) as libc::sighandler_t,
        );
        libc::signal(
            libc::SIGINT,
            on_stop as extern "C" fn(libc::c_int) as libc::sighandler_t,
        );
    }
    common::directory(&run_dir, 0o755)?;
    // Anything left from a run that ended without its cleanup goes back first; what
    // refuses stays with the controller, which keeps trying (at full speed meanwhile).
    let (_, left) = restore_journals(&hwmon, &run_dir);
    // A damaged record is moved aside (never written over) and reported on the page.
    let recovery = report_unreadable(&run_dir);
    if let Some(problem) = &recovery {
        eprintln!("{problem}");
        for bad in unreadable_journals(&run_dir) {
            let _ = fs::rename(&bad, bad.with_extension("json.unreadable"));
        }
    }
    let pin = Some(common::json(&config.join("pin.json"), 64000))
        .filter(|v| v["format"] == "neko-pin-v1");
    // With lighting switched off in setup, saved lighting is not even read.
    let lighting = !a.flag("no-lights");
    let chosen = if lighting {
        Some(common::json(&config.join("lights.json"), 1_000_000))
            .filter(Value::is_object)
            .unwrap_or_else(|| json!({}))
    } else {
        json!({})
    };
    // With fan control switched off, no saved fan setting is used: every output stays
    // with (or goes back to) the motherboard.
    let fans_on = !a.flag("no-fans");
    let settings = if fans_on {
        load_settings(&config)
    } else {
        BTreeMap::new()
    };
    let controller = Controller::new(fans::discover(&hwmon), settings);
    let mut fans_state = Fans::new(controller, config.clone(), run_dir.clone());
    if fans_on {
        fans_state.load_groups_and_names();
    }
    let _ = fans_state.controller.adopt_originals(left); // the journal already holds them
    fans_state.recovery = recovery;
    let options = Options {
        fans: fans_on,
        lights_missing: a.0.get("lights-missing").cloned(),
        config: a
            .0
            .contains_key("config")
            .then(|| a.path("config"))
            .transpose()?,
        media: media_folders::Folders::default(),
        storage: storage::Storage::default(),
        restores: restore::Restores::default(),
        programs: FanPrograms::new(&config, Arc::new(|a| common::probe(a, 30))),
    };
    // An app restart cut off part-way (the service stopped by force, or the computer
    // restarted): its parts run again once no backup or update needs the apps stopped.
    if let Some(settings) = &options.config {
        apps::finish_restarts_when_free(settings.clone(), PathBuf::from(apps::RESTART_RECORDS));
    }
    let service = Service::with(
        fans_state,
        // OpenRGB is reached through its root-only Unix socket: this service stays on
        // the computer's own network (a restarted app is checked to answer there).
        Lighting::new(chosen, PathBuf::from(openrgb::SOCKET), config),
        Gate::new(pin).kept_in(PathBuf::from(UNLOCKS)),
        lighting,
        options,
    );
    serve_socket(service.clone())?;
    if lighting {
        retry_lights(service.clone());
    }
    // A program switched off before is put back even when the Mac's fan is gone.
    let held = service.programs().holds_any();
    let mut watched = watch_programs(&service, false, held);
    let mut rediscovered = Instant::now();
    while !STOP.load(Ordering::SeqCst) {
        let mac = service.fans().controller.inventory.has_mac_fan();
        watched = watch_programs(&service, watched, mac);
        fan_step(&service, &hwmon, &mut rediscovered);
        for _ in 0..20 {
            if STOP.load(Ordering::SeqCst) {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
    }
    // An app being restarted is never left half stopped: its parts are stopped and
    // started again before this service ends (setup restarts it; the unit allows longer).
    // The fans keep following their curves meanwhile (and go to full speed when hot).
    wait_while(
        || service.actions.changing_apps(),
        Duration::from_secs(apps::LONGEST_CHANGE_SECS),
        Duration::from_secs(2),
        || fan_step(&service, &hwmon, &mut rediscovered),
    );
    // Detection first (it hands its fans back itself), then the curves.
    service.stop_detection();
    service.fans().controller.release_all();
    let (_, left) = restore_journals(&hwmon, &run_dir);
    let _ = fs::remove_file(SOCKET);
    if !left.is_empty() {
        return Err(Error::new(
            "Some fan outputs didn't go back to the motherboard. NekoServer tries again when this service starts",
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    /// "Old backups may go" lets go only origins as the page shows them: anything else
    /// is refused before anything is written.
    #[test]
    fn old_backups_may_go_only_for_origins_shown() {
        let config = Path::new("/nonexistent/settings.json");
        let good = "a".repeat(32);
        for origins in [
            json!({}),
            json!([good.clone()]),
            json!({"apps": []}),
            json!({"apps": ["../x"]}),
            json!({"apps": [good.clone(), 5]}),
            json!({"photos": [good.clone()]}),
            Value::Null,
        ] {
            let said = old_backups_go(config, &json!({"origins": origins}));
            assert_eq!(said["ok"], json!(false), "{said}");
            assert!(said.to_string().contains("Which old backups?"), "{said}");
        }
    }
    #[test]
    fn update_answers_name_the_app_and_say_what_did_not_start() {
        // The app is named as people know it ("Jellyfin", not "jellyfin"), and a check
        // that could not start is called a check, not an update.
        let said = |op: &str, started: bool| {
            update_job_answer(op, "jellyfin", started)["message"]
                .as_str()
                .unwrap()
                .to_string()
        };
        assert!(said("app_update_run", true).starts_with("Updating Jellyfin now"));
        assert!(said("app_update_run", false).starts_with("The update of Jellyfin couldn't start"));
        assert!(
            said("app_update_check", false).starts_with("The check for app updates couldn't start")
        );
        assert!(said("app_update_check", true).starts_with("Checking for app updates now"));
    }

    #[test]
    fn install_at_the_next_update_night_names_the_day_it_is_set_to() {
        assert_eq!(update_night(&json!({}), None), "Wednesday night");
        assert_eq!(
            update_night(&json!({"maintenance": {"update_day": "Sat"}}), None),
            "Saturday night"
        );
        // The timer's next run says the date: next week's, once tonight's run is past.
        let next = update_night(&json!({}), Some(1_797_422_400.0)); // 16 December 2026, noon UTC
        assert!(next.contains(" on Wednesday 16 December"), "{next}");
        // The answer uses it, not a fixed day.
        let source = include_str!("control.rs");
        let answer = &source[source.find("fn update_now(").unwrap()..];
        let answer = &answer[..answer.find("\n}\n").unwrap()];
        assert!(answer.contains("update_night(&cfg, next)"));
        assert!(!answer.contains(concat!("(Wednes", "day night)")));
    }
    #[test]
    fn an_upgrade_is_refused_while_a_drive_is_unplugged() {
        // Without this, the page would say "Upgrading" and the service would never start.
        let by_uuid =
            crate::testkit::temp_dir().join(format!("neko-upgrade-drives-{}", std::process::id()));
        fs::create_dir_all(&by_uuid).unwrap();
        fs::write(by_uuid.join("ssd-1"), "").unwrap();
        let cfg =
            json!({"storage": {"data_ssd": {"uuid": "ssd-1"}, "media_hdd": {"uuid": "hdd-1"}}});
        assert_eq!(drive_missing(&cfg, &by_uuid), Some("media drive"));
        fs::write(by_uuid.join("hdd-1"), "").unwrap();
        assert_eq!(drive_missing(&cfg, &by_uuid), None);
        // A folder a NAS shares, or one of the system disk, has no disk to look for.
        let shared = json!({"storage": {"data_ssd": {"uuid": "ssd-1"},
            "media_hdd": {"uuid": "nfs-0123456789abcdef", "network": {"transport": "nfs"}}}});
        assert_eq!(drive_missing(&shared, &by_uuid), None);
        let folder = json!({"storage": {"data_ssd": {"uuid": "gone", "folder": "/var/lib/nekoserver/apps"},
            "media_hdd": {"uuid": "hdd-1"}}});
        assert_eq!(drive_missing(&folder, &by_uuid), None);
        // One drive of its own for both roles: away, it is missing.
        let one = json!({"storage": {"data_ssd": {"uuid": "gone", "folder": "/mnt/nekoserver-drives/one/nekoserver/apps"},
            "media_hdd": {"uuid": "hdd-1"}}});
        assert_eq!(drive_missing(&one, &by_uuid), Some("apps drive"));
        // Plugged in but not mounted (a Btrfs mirror that lost a disk): refused too.
        let unmounted = json!({"storage": {"data_ssd": {"uuid": "ssd-1"}, "media_hdd": {"uuid": "hdd-1"}},
            "data_mount": "/", "media_mount": by_uuid});
        assert_eq!(drive_missing(&unmounted, &by_uuid), Some("media drive"));
        fs::remove_dir_all(&by_uuid).unwrap();
        // Asked before the service is started, by every button that starts one of these
        // services, and before anything is written.
        let source = include_str!("control.rs");
        for button in [
            "fn start_upgrade(",
            "fn start_add(",
            "fn start_update_job(",
            "fn start_recommended_sources(",
            "fn start_streaming_key(",
            "fn download_vpn(",
            "fn choose_channel(",
            "\"run_job\" => {",
        ] {
            let start = &source[source.find(button).unwrap()..];
            let asked = start.find("drive_missing(").unwrap();
            assert!(asked < start.find("systemctl").unwrap(), "{button}");
            for write in ["keep_streaming_key(&", "vpn::keep(&"] {
                assert!(start.find(write).is_none_or(|w| asked < w), "{button}");
            }
            // Each of these services starts Docker, and with it every app, so none starts
            // while a job left unfinished keeps the apps stopped (a Drives move, say).
            if button != "\"run_job\" => {" {
                let waits = ["unfinished_job(", "job_waits("]
                    .iter()
                    .filter_map(|w| start.find(w))
                    .min()
                    .unwrap();
                // A backup does not refuse these: apps::Change::Settings leaves it out.
                let changes = [
                    "fn start_recommended_sources(",
                    "fn start_streaming_key(",
                    "fn download_vpn(",
                ];
                assert_eq!(
                    changes.contains(&button),
                    start.find("job_waits(apps::Change::Settings,") == Some(waits),
                    "{button}"
                );
                assert!(waits < start.find("systemctl").unwrap(), "{button}");
                for write in ["keep_streaming_key(&", "vpn::keep(&"] {
                    assert!(start.find(write).is_none_or(|w| waits < w), "{button}");
                }
            }
        }
        // The Backup cards page's buttons that start the card service ask first as well.
        let cards = &source[source.find("if op.starts_with(\"cards_\")").unwrap()..];
        assert!(
            cards.find("job_drive_missing(").unwrap() < cards.find("cards::page::answer(").unwrap()
        );
        // Joining the beta asks whether a check is at work already before starting one.
        let joining = &source[source.find("fn choose_channel(").unwrap()..];
        assert!(joining.find("unit_active(").unwrap() < joining.find("\"start\"").unwrap());
        // It says the check waits while a job holds the jobs' lock, looked at before the
        // check starts and takes that lock itself.
        assert!(joining.find("assist::held(").unwrap() < joining.find("\"start\"").unwrap());
    }

    fn service(board: &fans::tests::Board, pin: Option<&str>, openrgb: &Path) -> Arc<Service> {
        let config = board.0.join("config");
        let run_dir = board.0.join("run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let mut lights = Lighting::new(json!({}), openrgb.to_path_buf(), config.clone());
        lights.pending = false;
        Service::new(
            Fans::new(controller, config, run_dir),
            lights,
            Gate::new(pin.map(|p| pin_record(p, "salt"))),
            true,
        )
    }
    fn first_output(s: &Arc<Service>, n: usize) -> String {
        s.fans.lock().unwrap().controller.inventory.outputs[n]
            .id
            .clone()
    }

    /// The VPN card's request: a switch that is neither on nor off, or nothing to do, is
    /// refused before anything is looked at; with the app SSD not there, nothing changes.
    #[test]
    fn the_vpn_card_says_what_was_wrong_and_changes_nothing_without_the_ssd() {
        let config = Path::new("/nonexistent/neko-tests/config.json");
        let said = |request: Value| {
            let answer = download_vpn(config, &request);
            (
                answer["error"].as_str().unwrap_or("").to_string(),
                answer["message"].as_str().unwrap_or("").to_string(),
            )
        };
        assert_eq!(
            said(json!({"switch": "maybe"})).1,
            "Switch it on, or off? Reload the page and try again."
        );
        assert_eq!(
            said(json!({})).1,
            "Which VPN file? Reload the page and try again."
        );
        assert_eq!(
            said(json!({"file": "  "})).1,
            "Which VPN file? Reload the page and try again."
        );
        let (code, message) = said(json!({"switch": "on"}));
        assert_eq!(code, "E47");
        assert!(message.contains("apps drive is not connected"), "{message}");
    }

    #[test]
    fn the_tmdb_key_waits_in_its_own_folder_and_a_missing_one_is_said_plainly() {
        // The key waits in a folder of its own: the secrets folder itself is one this service
        // may not write to, and a save there fails with "Is it connected?".
        let data =
            crate::testkit::temp_dir().join(format!("neko-streaming-key-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("secrets")).unwrap();
        let key = "0123456789abcdef0123456789abcdef";
        let said = keep_streaming_key(&data, key).unwrap_err();
        assert!(
            said.contains("Run the upgrade again, or run setup again"),
            "{said}"
        );
        assert!(!said.contains("connected"), "{said}");
        assert_eq!(fs::read_dir(data.join("secrets")).unwrap().count(), 0);
        fs::create_dir(data.join("secrets/streaming-key")).unwrap();
        keep_streaming_key(&data, key).unwrap();
        let kept = data.join("secrets/streaming-key/tmdb-key");
        assert_eq!(fs::read_to_string(&kept).unwrap(), key);
        assert_eq!(
            fs::metadata(&kept).unwrap().permissions().mode() & 0o777,
            0o600
        );
        assert_eq!(fs::read_dir(data.join("secrets")).unwrap().count(), 1);
        fs::remove_dir_all(&data).unwrap();
    }

    #[test]
    fn only_a_tmdb_key_is_taken() {
        assert!(tmdb_key_shape("0123456789abcdef0123456789ABCDEF"));
        assert!(tmdb_key_shape(&format!(
            "eyJ{}.{}.{}",
            "a".repeat(30),
            "b".repeat(40),
            "c-_"
        )));
        for wrong in [
            "",
            "0123",
            "0123456789abcdef0123456789abcdeg",
            "eyJshort",
            "a b c d e f g h i j k l m n o p q r",
        ] {
            assert!(!tmdb_key_shape(wrong), "{wrong}");
        }
        assert!(!tmdb_key_shape(&format!("eyJ{}", "a;".repeat(30))));
    }
    /// The question goes back to the page for the bug report people copy and share, so a
    /// password typed into it must be taken out first.
    #[test]
    fn the_question_goes_back_to_the_page_with_its_secrets_removed() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-ask-question-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        fs::create_dir_all(data.join("secrets/accounts")).unwrap();
        // Planted values, put together here so nothing in this file is shaped like one.
        let saved = ["Saved", "-app-", "Pw", "-0042"].concat();
        let key = ["tskey", "-auth-", "kAbCdEf1CNTRL", "-0123456789abcdef"].concat();
        fs::write(
            data.join("secrets/accounts/credentials.json"),
            json!({"apps": {"jellyfin": {"username": "neko-admin", "password": saved}}})
                .to_string(),
        )
        .unwrap();
        // One written out in a sentence: not a saved login, not shaped like a key.
        let spoken = ["Blue", "-Horse-", "77"].concat();
        let typed = format!(
            "Jellyfin refuses {saved} and tailscale said {key}, and I changed the Immich password to {spoken} today: why?"
        );
        let ready = ask(
            &json!({}),
            &data,
            &json!({"generated_at": common::now()}),
            "qwen3.5:4b",
            &json!({"question": typed}),
            Instant::now() + assist::PREPARE,
        );
        assert_eq!(ready["ok"], true, "{ready}");
        let back = ready["question"].as_str().unwrap();
        assert!(
            back.starts_with("Jellyfin refuses ") && back.ends_with(": why?"),
            "{back}"
        );
        // None of the values is in the question the page keeps, nor anywhere else in the answer.
        let whole = ready.to_string();
        for planted in [&saved, &key, &spoken] {
            assert!(!back.contains(planted.as_str()), "{back}");
            assert!(!whole.contains(planted.as_str()), "{whole}");
        }
        // The web service hands it on to the page with the ask's id.
        let web = include_str!("serve.rs");
        assert!(web.contains(r#""question": ready["question"]"#));
        let _ = fs::remove_dir_all(&data);
    }

    /// "Why did the backup fail?", then "How do I fix that?": the model can only know what
    /// "that" is when the page's last question and answer come before the new one, with
    /// their secrets taken out.
    #[test]
    fn a_follow_up_question_comes_with_the_one_before_and_its_answer() {
        let data =
            crate::testkit::temp_dir().join(format!("neko-ask-follow-{}", std::process::id()));
        let spoken = ["Blue", "-Horse-", "77"].concat();
        let earlier = json!({"question": format!("Why did the backup fail? my password is {spoken}"),
            "answer": "The Server settings backup failed: the HDD is full."});
        let ready = ask(
            &json!({}),
            &data,
            &json!({"generated_at": common::now(), "alerts": []}),
            "qwen3.5:4b",
            &json!({"question": "How do I fix that?", "before": earlier}),
            Instant::now() + assist::PREPARE,
        );
        assert_eq!(ready["ok"], true, "{ready}");
        let m = ready["messages"].as_array().unwrap();
        let roles: Vec<&str> = m.iter().map(|m| m["role"].as_str().unwrap()).collect();
        assert_eq!(roles, ["system", "user", "assistant", "user"], "{ready}");
        assert!(m[1]["content"]
            .as_str()
            .unwrap()
            .starts_with("Why did the backup fail?"));
        assert_eq!(
            m[2]["content"],
            "The Server settings backup failed: the HDD is full."
        );
        let new = m[3]["content"].as_str().unwrap();
        assert!(
            new.starts_with("How do I fix that?") && new.contains("The dashboard now"),
            "{new}"
        );
        assert!(!ready.to_string().contains(&spoken), "{ready}");
        // A first question, or a "before" that is not one, is asked alone.
        for before in [
            json!(null),
            json!({"question": "x"}),
            json!("x"),
            json!({"question": "", "answer": "y"}),
        ] {
            let alone = ask(
                &json!({}),
                &data,
                &json!({"generated_at": common::now(), "alerts": []}),
                "qwen3.5:4b",
                &json!({"question": "Is it fine?", "before": before}),
                Instant::now() + assist::PREPARE,
            );
            assert_eq!(alone["messages"].as_array().unwrap().len(), 2, "{before}");
        }
    }

    /// What the control service itself does with the readings' age and a log that is
    /// late (run here, not read from the source): the model is told both.
    #[test]
    fn the_model_is_told_how_old_the_readings_are_and_that_a_log_is_late() {
        let data = crate::testkit::temp_dir().join(format!("neko-ask-old-{}", std::process::id()));
        let status = json!({"generated_at": common::now() - 7200.0, "alerts": [
            {"id": "backup:music", "title": "Music library backup failed", "detail": "It stopped", "level": "warning"}]});
        // No time left for the log: its command is not started, and that is said.
        let ready = ask(
            &json!({}),
            &data,
            &status,
            "qwen3.5:4b",
            &json!({"question": "why?", "item": "backup:music"}),
            Instant::now(),
        );
        assert_eq!(ready["ok"], true, "{ready}");
        let user = ready["messages"][1]["content"].as_str().unwrap();
        assert!(user.contains("as it was 2 hours ago"), "{user}");
        assert!(!user.contains("The dashboard now"), "{user}");
        assert!(
            user.contains("Music library backup failed: It stopped"),
            "{user}"
        );
        assert!(user.contains(assist::LOG_LATE), "{user}");
        assert!(!user.contains("Its last log lines"), "{user}");
        // The excerpt a bug report quotes says so too.
        assert!(
            ready["excerpt"]
                .as_str()
                .unwrap()
                .trim_end()
                .ends_with(assist::LOG_LATE),
            "{ready}"
        );
    }

    /// Approve as the control service runs it: only the version the card showed goes on
    /// to "Update now"; any other signature is refused and the page is told to show the
    /// card again.
    #[test]
    fn an_approved_update_goes_on_only_with_the_signature_the_card_showed() {
        let board = fans::tests::Board::new("ask-approve");
        let s = service(&board, Some("4321"), &openrgb::tests::nowhere());
        let config = board.0.join("no-settings.json");
        let (shown, newer) = ("a".repeat(16), "b".repeat(16));
        let waiting = |sig: &str| assist::Repair {
            id: "update_app:jellyfin".into(),
            does: String::new(),
            warning: String::new(),
            sig: sig.into(),
        };
        // Another version waits than the one shown, or the press names none: refused,
        // and marked so the page makes the card again.
        for (now, sent) in [
            (&newer, shown.as_str()),
            (&shown, ""),
            (&shown, "not-a-signature"),
        ] {
            let refused = run_repair(&s, &config, &waiting(now), sent);
            assert_eq!(refused["ok"], false, "{refused}");
            assert_eq!(refused["changed"], true, "{refused}");
            assert_eq!(refused["message"], assist::NEWER_ARRIVED, "{refused}");
        }
        // The version shown is the one waiting: it goes on to "Update now", which then
        // makes its own checks (here: these settings have no such app). Not "changed".
        let went_on = run_repair(&s, &config, &waiting(&shown), &shown);
        assert_eq!(went_on["changed"], Value::Null, "{went_on}");
        assert_eq!(
            went_on["message"], "That app is not installed on this server",
            "{went_on}"
        );
    }

    #[test]
    fn update_now_on_a_part_points_to_the_update_night() {
        let config = Path::new("/nonexistent/settings.json");
        let sig = "a".repeat(16);
        let part = start_update_job(config, "app_update_run", "tailscale", &sig);
        assert!(
            part["message"]
                .as_str()
                .unwrap()
                .contains("next update night"),
            "{part}"
        );
        let app = start_update_job(config, "app_update_run", "jellyfin", &sig);
        assert_eq!(app["message"], "That app is not installed on this server");
    }

    #[test]
    fn pins_are_hashed_checked_and_rate_limited() {
        assert!(valid_pin("1234") && valid_pin("12345678"));
        assert!(!valid_pin("123") && !valid_pin("123456789") && !valid_pin("12a4"));
        let record = pin_record("4321", "salt");
        assert!(pin_matches(&record, "4321") && !pin_matches(&record, "1234"));
        assert!(!record.to_string().contains("4321"));
        let mut gate = Gate::new(Some(record));
        let phone = json!({"source": "phone@example.com"});
        for _ in 0..MAX_TRIES {
            assert_eq!(gate.unlock("0000", &phone)["error"], "E44");
        }
        assert_eq!(
            gate.unlock("4321", &phone)["error"],
            "E45",
            "locked out even with the right PIN"
        );
        // Each lockout is twice as long as the one before.
        let mut gate = Gate::new(Some(pin_record("4321", "salt")));
        let key = "remote:phone@example.com";
        for round in 0..3u32 {
            if let Some(s) = gate.strikes.get_mut(key) {
                s.locked_until = None;
            }
            for _ in 0..MAX_TRIES {
                gate.unlock("0000", &phone);
            }
            let left = gate.strikes[key].locked_until.unwrap() - Instant::now();
            assert!(left > LOCKOUT * (1 << round) - Duration::from_secs(5));
            assert!(left <= LOCKOUT * (1 << round));
        }
        gate.strikes.get_mut(key).unwrap().locked_until = None;
        assert!(gate.unlock("4321", &phone)["ok"] == true);
        assert!(!gate.strikes.contains_key(key), "the right PIN starts over");
        assert!(valid_new_pin("123456") && !valid_new_pin("1234"));
        let mut gate = Gate::new(Some(pin_record("4321", "salt")));
        let token = gate.unlock("4321", &json!({}))["token"]
            .as_str()
            .unwrap()
            .to_string();
        assert!(gate.allowed(&json!({"token": token})));
        assert!(!gate.allowed(&json!({"token": "guess"})));
        assert!(gate.allowed(&json!({"local": true})));
    }

    #[test]
    fn the_add_service_is_named_only_from_the_items_shared_json_lists() {
        assert_eq!(
            add_unit("media_music", false).as_deref(),
            Some("nekoserver-add@media_music.service")
        );
        // The tick of an item that has one names its choice; of one that has none, nothing.
        assert_eq!(
            add_unit("media_music", true).as_deref(),
            Some("nekoserver-add@media_music:downloads.service")
        );
        assert_eq!(
            add_unit("tv", true).as_deref(),
            Some("nekoserver-add@tv:big_picture.service")
        );
        assert_eq!(
            add_unit("family_nest", true).as_deref(),
            Some("nekoserver-add@family_nest.service")
        );
        // Anything else is refused: free text, another unit's name, a part added elsewhere.
        for item in [
            "",
            "Media_Music",
            "media_music ",
            "media_music:downloads",
            "media_music.service",
            "../tv",
            "tv;reboot",
            "download_vpn",
            "notifications",
            "network_storage",
        ] {
            assert_eq!(add_unit(item, true), None, "{item}");
        }
        let start = start_add(
            Path::new("/nonexistent/settings.json"),
            &json!({"item": "nope"}),
        );
        assert_eq!(start["error"], "E42");
    }

    #[test]
    fn the_removal_service_is_named_only_from_the_apps_shared_json_lists() {
        assert_eq!(
            remove_unit("nextcloud", false).as_deref(),
            Some("nekoserver-add@nextcloud:remove.service")
        );
        assert_eq!(
            remove_unit("media_movies", true).as_deref(),
            Some("nekoserver-add@media_movies:remove-together.service")
        );
        // The parts that are no apps, NekoServer's own parts and free text.
        for item in [
            "",
            "tv",
            "family_nest",
            "dashboard",
            "nextcloud:remove",
            "../x",
        ] {
            assert_eq!(remove_unit(item, true), None, "{item}");
        }
        let start = start_remove(
            Path::new("/nonexistent/settings.json"),
            &json!({"item": "tailscale"}),
        );
        assert_eq!(start["error"], "E42");
    }

    #[test]
    fn an_app_others_need_is_refused_with_their_names() {
        let films = json!({"name": "Films and shows - Jellyfin", "needed_by": ["Seerr", "Sonarr"]});
        let refused = needed_by(&films, "Films and shows - Jellyfin").unwrap();
        assert_eq!(refused["error"], "E42");
        assert!(refused["message"]
            .as_str()
            .unwrap()
            .contains("is needed by Seerr and Sonarr. Nothing was changed."));
        assert!(needed_by(&json!({"needed_by": []}), "Nextcloud").is_none());
        assert!(needed_by(&Value::Null, "Nextcloud").is_none());
        // The control service stops it, before any service starts.
        let dir = crate::testkit::temp_dir().join(format!("neko-needed-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let settings = dir.join("settings.json");
        let items = json!({"add_apps": {"items": [{"id": "media_movies", "removal": films}]}});
        fs::write(&settings, items.to_string()).unwrap();
        let start = start_remove(&settings, &json!({"item": "media_movies"}));
        assert!(start["message"].as_str().unwrap().contains("is needed by"));
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn adding_and_removing_an_app_need_the_pin_even_on_the_server() {
        for op in ["app_add", "app_remove"] {
            needs_the_pin(op);
        }
    }

    fn needs_the_pin(op: &str) {
        let board = fans::tests::Board::new(&format!("{op}-pin"));
        let add = json!({"op": op, "item": "media_music", "local": true});
        let none = service(&board, None, &openrgb::tests::nowhere());
        let refused = answer(&none, &add);
        assert_eq!(refused["error"], "E43");
        assert!(refused["message"].as_str().unwrap().contains("need a PIN"));
        let s = service(&board, Some("2468"), &openrgb::tests::nowhere());
        assert_eq!(answer(&s, &add)["error"], "E43");
        let token = answer(&s, &json!({"op": "unlock", "pin": "2468"}))["token"].clone();
        let mut unlocked = add.clone();
        unlocked["token"] = token;
        // Unlocked: the request reaches the app checks (no settings here, so they're off).
        assert!(answer(&s, &unlocked)["message"]
            .as_str()
            .unwrap()
            .contains("switched off"));
        assert!(
            CHANGES_APPS.contains(&op),
            "waits for a drives job or another add"
        );
    }

    #[test]
    fn app_controls_always_need_the_pin_even_on_the_server() {
        let board = fans::tests::Board::new("app-pin");
        let restart = json!({"op": "app_restart", "app": "jellyfin", "local": true});
        let close = json!({"op": "desktop_force", "pid": 4242, "start": 1, "local": true});
        // No PIN chosen: app controls are off everywhere, and the page says why.
        let none = service(&board, None, &openrgb::tests::nowhere());
        for request in [&restart, &close] {
            let refused = answer(&none, request);
            assert_eq!(refused["error"], "E43");
            assert!(refused["message"].as_str().unwrap().contains("need a PIN"));
        }
        // A PIN chosen: being on the server itself is not enough (fans and lights are).
        let s = service(&board, Some("2468"), &openrgb::tests::nowhere());
        for request in [&restart, &close] {
            assert_eq!(answer(&s, request)["error"], "E43", "{request}");
        }
        let token = answer(&s, &json!({"op": "unlock", "pin": "2468"}))["token"].clone();
        let status = answer(&s, &json!({"op": "status", "local": true, "token": token}));
        assert_eq!(status["access"]["signed_in"], true);
        assert_eq!(status["apps"], json!({"available": false, "actions": []}));
        // Unlocked: the request reaches the app checks (no settings here, so they're off).
        let mut unlocked = restart.clone();
        unlocked["token"] = token.clone();
        assert!(answer(&s, &unlocked)["message"]
            .as_str()
            .unwrap()
            .contains("switched off"));
        // A program number that can't be one is refused before anything looks at it.
        for pid in [json!(0), json!(1), json!(-5), json!("12"), json!(u64::MAX)] {
            let r = answer(
                &s,
                &json!({"op": "desktop_close", "pid": pid, "start": 1, "token": token}),
            );
            assert_eq!(
                r["message"], "Which program? Reload the page and try again.",
                "{pid}"
            );
        }
        // An unknown app control is refused too: with app controls off, as switched off.
        let unknown = answer(&s, &json!({"op": "app_format", "token": token}));
        assert_eq!(unknown["error"], "E42");
        assert_eq!(
            unknown["message"],
            "App controls are switched off on this server"
        );
    }

    /// The Drives page needs the PIN like every app control, and the
    /// PIN typed again to erase a drive or delete an old copy (wrong ones count as unlock's).
    #[test]
    fn no_app_is_changed_while_a_drives_job_holds_the_lock() {
        use std::os::unix::io::AsRawFd;
        let lock = crate::testkit::temp_dir().join(format!("neko-op-lock-{}", std::process::id()));
        fs::write(&lock, "").unwrap();
        let holder = fs::File::open(&lock).unwrap();
        // SAFETY: flock on a descriptor this test owns, as the Python job takes it.
        assert_eq!(unsafe { libc::flock(holder.as_raw_fd(), libc::LOCK_EX) }, 0);
        for op in CHANGES_APPS.iter().chain(&NEST_JOBS).chain(&NEST_LIBRARY) {
            let refused = apps_held(op, &Value::Null, &lock).expect(op);
            assert_eq!(refused["error"], "E47", "{op}");
            assert!(refused["message"]
                .as_str()
                .unwrap()
                .contains("change to your drives"));
        }
        // Looking goes on: the Drives page follows its own job, checks only look.
        for op in [
            "app_storage_state",
            "app_storage_look",
            "app_media_state",
            "desktop_close",
            "nest_state",
        ] {
            assert!(apps_held(op, &Value::Null, &lock).is_none(), "{op}");
        }
        // A look at the media folders changes nothing (media_locations.py takes no lock).
        let look = json!({"change": "look"});
        assert!(apps_held("app_media_change", &look, &lock).is_none());
        let add = json!({"change": "add"});
        assert!(apps_held("app_media_change", &add, &lock).is_some());
        // Ask Neko: an approved restart, update or update check is refused too; asking
        // and checking a repair only look, and a backup run has job_blocked of its own.
        for kind in ["restart_app", "update_app", "update_check"] {
            assert_eq!(
                repair_held(kind, &lock).expect(kind)["error"],
                "E47",
                "{kind}"
            );
        }
        assert!(repair_held("run_job", &lock).is_none());
        for op in ["app_ask", "app_assist_check"] {
            assert!(apps_held(op, &Value::Null, &lock).is_none(), "{op}");
        }
        drop(holder);
        assert!(repair_held("restart_app", &lock).is_none());
        assert!(
            apps_held("app_restart", &Value::Null, &lock).is_none(),
            "let go: allowed again"
        );
        fs::remove_file(&lock).unwrap();
        assert!(
            apps_held("app_restart", &Value::Null, &lock).is_none(),
            "no lock file: nothing at work"
        );
    }

    #[test]
    fn no_nest_job_starts_while_a_drives_job_waits_to_be_finished() {
        let journal =
            crate::testkit::temp_dir().join(format!("neko-nest-journal-{}", std::process::id()));
        let none = Path::new("/nonexistent/neko-tests/journal.json");
        let journals = [none, none, none, none, none, none, journal.as_path()];
        assert!(nest_waits("nest_restore", &journals).is_none());
        fs::write(&journal, "{}").unwrap();
        let backup_or_update = [journal.as_path(), none, none, none, none, none, none];
        assert!(
            nest_waits("nest_restore", &backup_or_update).is_none(),
            "a nightly backup or app update does not hold the Family Nest"
        );
        for op in NEST_JOBS {
            let refused = nest_waits(op, &journals).expect(op);
            assert_eq!(refused["error"], "E47", "{op}");
            assert!(refused["message"]
                .as_str()
                .unwrap()
                .contains("Finish without that drive"));
        }
        assert!(
            nest_waits("nest_state", &journals).is_none(),
            "looking goes on"
        );
        // The family library writes into the apps: a failed app update waiting to be
        // undone would put their settings back over it.
        for op in NEST_LIBRARY {
            let refused = nest_waits(op, &backup_or_update).expect(op);
            assert!(refused["message"]
                .as_str()
                .unwrap()
                .starts_with("An app update"));
        }
        assert!(nest_waits("nest_library", &backup_or_update).is_none());
        fs::remove_file(&journal).unwrap();
    }

    #[test]
    fn the_tmdb_key_and_sources_wait_for_an_app_update_not_a_backup() {
        let journal =
            crate::testkit::temp_dir().join(format!("neko-change-journal-{}", std::process::id()));
        fs::write(&journal, "{}").unwrap();
        let none = Path::new("/nonexistent/neko-tests/journal.json");
        let waits = |at: usize| {
            let mut journals = [none; 7];
            journals[at] = &journal;
            job_waits(apps::Change::Settings, &journals)
        };
        assert!(waits(1).is_none(), "an app backup");
        // A failed app update waiting to be undone would wipe what the service writes.
        let refused = waits(0).unwrap();
        assert!(refused["message"]
            .as_str()
            .unwrap()
            .starts_with("An app update"));
        assert!(waits(6).is_some(), "a Drives change");
        // A Media folders change restarts the media apps and tells them their folders; a
        // look at them changes nothing, so it goes on.
        let mut journals = [none; 7];
        journals[0] = &journal;
        let asked = |change: &str| media_change_waits(&json!({ "change": change }), &journals);
        assert!(asked("add").is_some(), "a change");
        assert!(asked("look").is_none(), "a look");
        // An update of an app the change does not write into is waited for too: the job's
        // shared lock waits for every app update, and the button must not promise more.
        fs::write(&journal, r#"{"models": {"immich": {}}}"#).unwrap();
        let refused = asked("add").expect("an Immich update");
        let said = refused["message"].as_str().unwrap();
        assert!(said.starts_with("An app update of Immich"), "{said}");
        assert!(
            !said.contains("sudo") && !said.contains("monthly update"),
            "{said}"
        );
        fs::remove_file(&journal).unwrap();
        let source = include_str!("control.rs");
        let media = &source[source.find("fn media_request(").unwrap()..];
        assert!(
            media
                .find("media_change_waits(request, &apps::journals())")
                .unwrap()
                < media.find("media_folders::answer(").unwrap()
        );
    }

    #[test]
    fn the_drives_page_needs_the_pin_and_again_to_erase() {
        let board = fans::tests::Board::new("drives-page");
        let config = board.0.join("config");
        let run_dir = board.0.join("run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let settings = board.0.join("dashboard.json");
        fs::write(&settings, r#"{"data_mount": "/srv/nekoserver-not-here"}"#).unwrap();
        let started = Arc::new(Mutex::new(Vec::<String>::new()));
        let seen = started.clone();
        let run: media_folders::Runner = Arc::new(move |args: &[&str]| {
            seen.lock().unwrap().push(args.join(" "));
            (3, "inactive".into())
        });
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let s = Service::with(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), openrgb::tests::nowhere(), config),
            Gate::new(Some(pin_record("2468", "salt"))),
            false,
            Options {
                fans: false,
                config: Some(settings),
                media: media_folders::Folders::default(),
                storage: storage::Storage::new(
                    board.0.join("storage"),
                    board.0.join("storage-state"),
                    run,
                ),
                ..Options::default()
            },
        );
        let erase = json!({"op": "app_drive_use", "local": true, "disk": "ata-X_1", "serial": "1",
            "size_bytes": 9, "how": "erase", "confirm": "9 B 1"});
        assert_eq!(
            answer(&s, &erase)["error"],
            "E43",
            "unlocked first, on the server too"
        );
        let token = answer(&s, &json!({"op": "unlock", "pin": "2468"}))["token"].clone();
        let mut erase = erase.clone();
        erase["token"] = token.clone();
        // No PIN typed again, or a wrong one: refused before anything is checked further.
        let none = answer(&s, &erase);
        assert_eq!(none["error"], "E44", "{none}");
        erase["pin"] = json!("1111");
        let wrong = answer(&s, &erase);
        assert_eq!(wrong["error"], "E44");
        assert!(wrong["message"]
            .as_str()
            .unwrap()
            .contains("left on this device"));
        // The right one passes the gate; the app SSD is not here, so nothing starts.
        erase["pin"] = json!("2468");
        let past = answer(&s, &erase);
        assert_eq!(past["error"], "E47", "{past}");
        assert!(past["message"]
            .as_str()
            .unwrap()
            .contains("apps drive is not connected"));
        let mut delete = json!({"op": "app_data_delete_old", "token": token, "kind": "music",
            "copy": "0123456789abcdef", "confirm": "delete music"});
        assert_eq!(answer(&s, &delete)["error"], "E44");
        delete["pin"] = json!("2468");
        assert_eq!(answer(&s, &delete)["error"], "E47");
        // Try again and Finish without that drive: the PIN again too.
        for op in ["app_data_retry", "app_data_give_up"] {
            let mut finish = json!({"op": op, "token": token});
            assert_eq!(answer(&s, &finish)["error"], "E44", "{op}");
            finish["pin"] = json!("2468");
            assert_eq!(answer(&s, &finish)["error"], "E47", "{op}");
        }
        // Taking a drive over as it is, or a move: the unlock is enough.
        let take = json!({"op": "app_drive_use", "token": token, "disk": "ata-X_1", "serial": "1",
            "size_bytes": 9, "how": "take_over"});
        assert_eq!(answer(&s, &take)["error"], "E47");
        assert!(started.lock().unwrap().iter().all(|a| !a.contains("start")));
        // Its state needs no SSD: no look yet, nothing at work.
        let state = answer(&s, &json!({"op": "app_storage_state", "token": token}));
        assert_eq!(state["ok"], true, "{state}");
        assert_eq!(state["looked_at"], Value::Null);
        assert_eq!(state["storage_job"]["working"], false);
    }

    #[test]
    fn media_folders_need_the_pin_the_settings_and_the_app_ssd() {
        let board = fans::tests::Board::new("media-folders");
        let config = board.0.join("config");
        let run_dir = board.0.join("run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        // The dashboard's settings name an app SSD that is not mounted here.
        let settings = board.0.join("dashboard.json");
        fs::write(&settings, r#"{"data_mount": "/srv/nekoserver-not-here"}"#).unwrap();
        let started = Arc::new(Mutex::new(Vec::<String>::new()));
        let seen = started.clone();
        let run: media_folders::Runner = Arc::new(move |args: &[&str]| {
            seen.lock().unwrap().push(args.join(" "));
            (3, "inactive".into())
        });
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let s = Service::with(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), openrgb::tests::nowhere(), config),
            Gate::new(Some(pin_record("2468", "salt"))),
            false,
            Options {
                fans: false,
                config: Some(settings),
                media: media_folders::Folders::new(board.0.join("media-folders"), run),
                storage: storage::Storage::new(
                    board.0.join("storage"),
                    board.0.join("storage-state"),
                    Arc::new(|_: &[&str]| (3, String::new())),
                ),
                ..Options::default()
            },
        );
        let change = json!({"op": "app_media_change", "change": "look", "local": true});
        let browse = json!({"op": "app_media_browse", "local": true});
        // On the server itself too: like every app control, it needs the PIN.
        for request in [&change, &browse] {
            assert_eq!(answer(&s, request)["error"], "E43", "{request}");
        }
        let token = answer(&s, &json!({"op": "unlock", "pin": "2468"}))["token"].clone();
        let mut change = change.clone();
        change["token"] = token.clone();
        // The SSD the change's code and settings are on is not there: refused, and said.
        let refused = answer(&s, &change);
        assert_eq!(refused["error"], "E47");
        assert!(refused["message"]
            .as_str()
            .unwrap()
            .contains("apps drive is not connected"));
        assert!(started.lock().unwrap().iter().all(|a| !a.contains("start")));
        // Looking needs no SSD: the last answer (none yet) and whether one is at work.
        let state = answer(&s, &json!({"op": "app_media_state", "token": token}));
        assert_eq!(
            state,
            json!({"ok": true, "working": false, "result": null, "progress": null})
        );
        let places = answer(&s, &json!({"op": "app_media_browse", "token": token}));
        assert_eq!(places["ok"], true, "{places}");
        // The Restore page's jobs need the PIN and the app SSD too.
        let look = json!({"op": restore::START, "job": "look", "local": true});
        assert_eq!(answer(&s, &look)["error"], "E43");
        let mut look = look.clone();
        look["token"] = token.clone();
        let away = answer(&s, &look);
        assert_eq!(away["error"], "E47");
        assert!(away["message"]
            .as_str()
            .unwrap()
            .contains("nothing can be restored now"));
        let outside = answer(
            &s,
            &json!({"op": "app_media_browse", "token": token, "path": "/etc"}),
        );
        assert_eq!(outside["error"], "E42");
    }

    #[test]
    fn the_backup_cards_page_always_needs_the_pin_and_the_switch_on() {
        let board = fans::tests::Board::new("cards-pin");
        let ops = [
            "cards_list",
            "cards_enrol",
            "cards_write",
            "cards_take_back",
            "cards_check",
        ];
        let none = service(&board, None, &openrgb::tests::nowhere());
        for op in ops {
            let refused = answer(&none, &json!({"op": op, "local": true}));
            assert_eq!(refused["error"], "E43");
            assert!(refused["message"]
                .as_str()
                .unwrap()
                .contains("Backup cards page needs a PIN"));
        }
        let s = service(&board, Some("2468"), &openrgb::tests::nowhere());
        for op in ops {
            assert_eq!(
                answer(&s, &json!({"op": op, "local": true}))["error"],
                "E43",
                "{op}"
            );
        }
        let token = answer(&s, &json!({"op": "unlock", "pin": "2468"}))["token"].clone();
        // Unlocked, with no settings saying the cards are on: nothing is looked at.
        for op in ops {
            let r = answer(&s, &json!({"op": op, "token": token}));
            assert!(
                r["message"]
                    .as_str()
                    .unwrap()
                    .starts_with("Backup cards are switched off"),
                "{op}"
            );
        }
        assert_eq!(
            answer(&s, &json!({"op": "cards_format", "token": token}))["error"],
            "E42"
        );
    }

    #[test]
    fn with_fan_control_off_no_fan_is_ever_taken_over() {
        let board = fans::tests::Board::new("no-fans");
        let config = board.0.join("config");
        let run_dir = board.0.join("run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let output = controller.inventory.outputs[0].id.clone();
        let s = Service::with(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), openrgb::tests::nowhere(), config),
            Gate::new(None),
            false,
            Options {
                fans: false,
                config: None,
                ..Options::default()
            },
        );
        for op in ["fan", "detect", "detect_cancel"] {
            let r = answer(
                &s,
                &json!({"op": op, "local": true, "output": output, "setting": {"mode": "fixed", "fixed": 100}}),
            );
            assert!(
                r["message"].as_str().unwrap().contains("switched off"),
                "{op}"
            );
        }
        assert_eq!(board.get("pwm1_enable"), "5", "left with the motherboard");
        assert_eq!(
            answer(&s, &json!({"op": "status", "local": true}))["fans"]["enabled"],
            false
        );
    }

    #[test]
    fn changes_need_the_server_itself_or_the_pin() {
        let board = fans::tests::Board::new("gate");
        let s = service(&board, Some("2468"), &openrgb::tests::nowhere());
        let output = first_output(&s, 0);
        let change = |extra: Value| {
            let mut r =
                json!({"op": "fan", "output": output, "setting": {"mode": "fixed", "fixed": 60}});
            for (k, v) in extra.as_object().unwrap() {
                r[k] = v.clone();
            }
            answer(&s, &r)
        };
        assert_eq!(change(json!({}))["error"], "E43");
        assert_eq!(board.get("pwm1_enable"), "5", "nothing changed");
        assert_eq!(change(json!({"local": true}))["ok"], true);
        assert_eq!(
            (
                board.get("pwm1_enable").as_str(),
                board.get("pwm1").as_str()
            ),
            ("1", "153")
        );
        let token = answer(&s, &json!({"op": "unlock", "pin": "2468"}))["token"]
            .as_str()
            .unwrap()
            .to_string();
        assert_eq!(
            change(json!({"token": token, "setting": {"mode": "auto"}}))["ok"],
            true
        );
        assert_eq!(
            board.get("pwm1_enable"),
            "5",
            "Automatic hands it back to the firmware"
        );
        let saved = common::json(&board.0.join("config/fans.json"), 100000);
        assert_eq!(saved["outputs"][&output]["mode"], "auto");
        // Bad requests are refused with a reason.
        assert_eq!(
            change(json!({"local": true, "setting": {"mode": "fixed", "fixed": 60, "min": 5}}))
                ["error"],
            "E42"
        );
        assert_eq!(
            answer(
                &s,
                &json!({"op": "fan", "local": true, "output": "nope", "setting": {"mode": "auto"}})
            )["error"],
            "E42"
        );
        // Lighting only for devices OpenRGB reports (or chosen before).
        let light = answer(
            &s,
            &json!({"op": "light", "local": true, "device": "made up", "color": "#ffffff"}),
        );
        assert_eq!(light["error"], "E42");
        assert!(s.lights.lock().unwrap().chosen.get("made up").is_none());
        let status = answer(&s, &json!({"op": "status"}));
        assert_eq!(status["access"]["pin_set"], true);
        assert_eq!(status["access"]["unlocked"], false);
        assert_eq!(
            status["fans"]["inventory"]["outputs"]
                .as_array()
                .unwrap()
                .len(),
            2
        );
    }

    /// The firmware setting is on disk before an output is changed, so a crash at any
    /// moment (SIGKILL, power to the service lost) still lets `--restore` hand it back.
    #[test]
    fn a_crashed_service_still_hands_fans_back() {
        let board = fans::tests::Board::new("restore");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let output = first_output(&s, 1);
        answer(
            &s,
            &json!({"op": "fan", "local": true, "output": output, "setting": {"mode": "fixed", "fixed": 80}}),
        );
        assert_eq!(board.get("pwm2_enable"), "1");
        let journal = common::json(&board.0.join("run/originals.json"), 100000);
        assert_eq!(journal[&output]["enable"], "5");
        drop(s); // the service is gone without releasing anything
        assert_eq!(restore_journals(&board.hwmon(), &board.0.join("run")).0, 1);
        assert_eq!(board.get("pwm2_enable"), "5");
        assert!(!board.0.join("run/originals.json").exists());
    }

    /// "Run now" refused while setup runs says when to try again once (it said
    /// "Try again when it is done" twice).
    #[test]
    fn a_backup_refused_while_setup_runs_says_when_to_try_again_once() {
        assert_eq!(
            not_now(assist::SETUP_RUNNING),
            "Setup is running. Try again when it is done."
        );
    }
    /// Detection that its wait stopped says the wait's reason (too warm, Stop pressed);
    /// a failure is said as it is, even one whose words happen to be "Stopped".
    #[test]
    fn a_detection_stopped_by_its_wait_says_why() {
        let warm = "detection stopped because your server got too warm";
        let stopped = detect_error_said(fans::DetectError::Stopped, Some(warm));
        assert_eq!(stopped, warm);
        assert_eq!(
            detect_error_said(fans::DetectError::Stopped, None),
            "Stopped"
        );
        let failed = fans::DetectError::Failed("Stopped".into());
        assert_eq!(detect_error_said(failed, Some(warm)), "Stopped");
    }
    /// Detection's own journal holds every output it drives while it tests them.
    #[test]
    fn a_crash_during_detection_still_hands_fans_back() {
        let board = fans::tests::Board::new("detect-crash");
        let hwmon = board.hwmon();
        let journal = board.0.join("originals-detect.json");
        let mut probe =
            Controller::new(fans::discover(&hwmon), BTreeMap::new()).with_journal(journal.clone());
        let mut checked = false;
        let _ = fans::detect(&mut probe, |_, seconds| {
            if seconds == 7 {
                // The 35 % test: both outputs in manual mode, both in the journal.
                assert_eq!(
                    (board.get("pwm1_enable"), board.get("pwm2_enable")),
                    ("1".into(), "1".into())
                );
                let saved = common::json(&journal, 100000);
                assert_eq!(fans::originals_from(&saved).len(), 2);
                // What systemd's ExecStopPost would do after a crash right now:
                assert_eq!(restore(&hwmon, &saved).0, 2);
                assert_eq!(
                    (board.get("pwm1_enable"), board.get("pwm2_enable")),
                    ("5".into(), "5".into())
                );
                checked = true;
                return false;
            }
            true
        });
        assert!(checked);
        assert!(fans::originals_from(&common::json(&journal, 100000)).is_empty());
    }

    /// Stopping the service waits for detection, which hands the fans back.
    #[test]
    fn stopping_waits_for_detection_to_hand_fans_back() {
        let board = fans::tests::Board::new("detect-stop");
        let s = service(&board, None, &openrgb::tests::nowhere());
        assert_eq!(
            answer(&s, &json!({"op": "detect", "local": true}))["ok"],
            true
        );
        wait_until_driving(&board);
        let started = Instant::now();
        s.stop_detection();
        assert!(started.elapsed() < Duration::from_secs(2));
        assert_eq!(
            (board.get("pwm1_enable"), board.get("pwm2_enable")),
            ("5".into(), "5".into())
        );
        assert!(fans::originals_from(&common::json(
            &board.0.join("run/originals-detect.json"),
            100000
        ))
        .is_empty());
        assert!(
            answer(&s, &json!({"op": "status"}))["fans"]["detect"]["error"]
                .as_str()
                .unwrap()
                .contains("motherboard")
        );
    }

    /// A slow (or hung) OpenRGB only holds up lighting: fan changes and the fan step
    /// carry on, and the page still gets an answer.
    #[test]
    fn slow_lighting_never_holds_up_the_fans() {
        let body = openrgb::tests::device_bytes("Strip", &[("Direct", 0)], 2, false);
        // OpenRGB takes 2 s for each answer (the light change needs two); the fans must
        // not wait for even one. Each answer still comes within the client's 3 s read
        // limit, so the light change itself succeeds. Keep the fake's delay under that
        // limit, or the test fails at random on a busy CI machine.
        let (port, _) = openrgb::tests::fake_server(vec![body], Duration::from_millis(2000));
        let board = fans::tests::Board::new("slow-rgb");
        let s = service(&board, None, &port);
        let output = first_output(&s, 0);
        let busy = s.clone();
        let slow = thread::spawn(move || {
            answer(
                &busy,
                &json!({"op": "light", "local": true, "device": "Strip · Desk strip · HID", "color": "#ff0000"}),
            )
        });
        thread::sleep(Duration::from_millis(200)); // the light change now waits on OpenRGB
        let started = Instant::now();
        let fan = answer(
            &s,
            &json!({"op": "fan", "local": true, "output": output, "setting": {"mode": "fixed", "fixed": 100}}),
        );
        assert_eq!(fan["ok"], true);
        s.fans.lock().unwrap().controller.step();
        let status = answer(&s, &json!({"op": "status"}));
        assert!(
            started.elapsed() < Duration::from_millis(1800),
            "{:?}",
            started.elapsed()
        );
        assert!(
            !slow.is_finished(),
            "the light change was still waiting on OpenRGB"
        );
        assert_eq!(board.get("pwm1"), "255");
        assert!(status["lights"].is_object());
        let light = slow.join().unwrap();
        assert_eq!(light["ok"], true, "{light}");
    }

    #[test]
    fn identical_lights_keep_their_own_settings() {
        let modes = [("Direct", 0)];
        let devices = vec![
            openrgb::tests::device_at("Vengeance", "I2C: address 0x58", &modes, 2, false),
            openrgb::tests::device_at("Vengeance", "I2C: address 0x59", &modes, 2, false),
        ];
        let (port, seen) = openrgb::tests::fake_server(devices, Duration::ZERO);
        let board = fans::tests::Board::new("twins");
        let s = service(&board, None, &port);
        s.lights.lock().unwrap().chosen =
            json!({"Vengeance · Desk strip · I2C: address 0x58": {"color": "#00ff00"}});
        let status = answer(&s, &json!({"op": "status"}));
        let keys = status["lights"]["devices"]
            .as_array()
            .unwrap()
            .iter()
            .map(|d| d["key"].as_str().unwrap().to_string())
            .collect::<Vec<_>>();
        assert_eq!(
            keys,
            [
                "Vengeance · Desk strip · I2C: address 0x58",
                "Vengeance · Desk strip · I2C: address 0x59"
            ]
        );
        assert_eq!(status["lights"]["devices"][0]["chosen"]["color"], "#00ff00");
        assert!(status["lights"]["devices"][1]["chosen"].is_null());
        // Now each stick has its own colour, and only that stick is sent it.
        seen.lock().unwrap().clear();
        let r = answer(
            &s,
            &json!({"op": "light", "local": true, "device": keys[1], "color": "#0000ff"}),
        );
        assert_eq!(r["ok"], true);
        let chosen = s.lights.lock().unwrap().chosen.clone();
        assert_eq!(chosen[&keys[0]]["color"], "#00ff00");
        assert_eq!(chosen[&keys[1]]["color"], "#0000ff");
        thread::sleep(Duration::from_millis(300)); // the last packets have no answer
        let sent = seen
            .lock()
            .unwrap()
            .iter()
            .filter(|(_, id)| *id == 1050)
            .map(|(dev, _)| *dev)
            .collect::<Vec<_>>();
        assert_eq!(sent, [1], "only the second stick changes");
    }

    fn wait_for_detection(s: &Arc<Service>) -> Value {
        for _ in 0..50 {
            let d = answer(s, &json!({"op": "status"}))["fans"]["detect"].clone();
            if d["running"] == false {
                return d;
            }
            thread::sleep(Duration::from_millis(100));
        }
        panic!("detection did not stop");
    }

    /// Detection has taken the first fan (its worker thread is under way). A slow
    /// machine takes longer than a fixed pause would allow.
    fn wait_until_driving(board: &fans::tests::Board) {
        for _ in 0..100 {
            if board.get("pwm1_enable") == "1" {
                return;
            }
            thread::sleep(Duration::from_millis(50));
        }
        panic!("detection did not take the first fan");
    }

    #[test]
    fn detection_needs_a_temperature_it_can_read() {
        let board = fans::tests::Board::new("detect-blind");
        fs::remove_file(board.hwmon().join("hwmon1/temp1_input")).unwrap();
        let s = service(&board, None, &openrgb::tests::nowhere());
        let r = answer(&s, &json!({"op": "detect", "local": true}));
        assert_eq!(r["error"], "E42");
        assert!(r["message"].as_str().unwrap().contains("temperature"));
        assert_eq!(board.get("pwm1_enable"), "5", "no fan was touched");
        assert!(!s.fans.lock().unwrap().detecting.load(Ordering::SeqCst));
    }

    #[test]
    fn detection_stops_when_a_temperature_stops_reading() {
        let board = fans::tests::Board::new("detect-lost");
        let s = service(&board, None, &openrgb::tests::nowhere());
        assert_eq!(
            answer(&s, &json!({"op": "detect", "local": true}))["ok"],
            true
        );
        wait_until_driving(&board);
        board.set("temp1_input", "not a number"); // the sensor driver failed
        let d = wait_for_detection(&s);
        assert!(
            d["error"]
                .as_str()
                .unwrap()
                .contains("could no longer be read"),
            "{d}"
        );
        assert_eq!(
            (board.get("pwm1_enable"), board.get("pwm2_enable")),
            ("5".into(), "5".into())
        );
        // Too warm stops it too.
        board.set("temp1_input", "45000");
        assert_eq!(
            answer(&s, &json!({"op": "detect", "local": true}))["ok"],
            true
        );
        wait_until_driving(&board);
        board.set("temp1_input", "86000");
        assert!(wait_for_detection(&s)["error"]
            .as_str()
            .unwrap()
            .contains("too warm"));
        assert_eq!(board.get("pwm1_enable"), "5");
    }

    /// A change that can't be written to disk is refused, not shown as saved.
    #[test]
    fn a_change_that_cant_be_saved_is_refused() {
        let board = fans::tests::Board::new("readonly");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let output = first_output(&s, 0);
        // The settings folder is gone (a full or broken disk behaves the same).
        fs::remove_dir_all(board.0.join("config")).unwrap();
        fs::write(board.0.join("config"), "not a folder").unwrap();
        let r = answer(
            &s,
            &json!({"op": "fan", "local": true, "output": output, "setting": {"mode": "fixed", "fixed": 70}}),
        );
        assert_eq!(r["error"], "E46");
        assert_eq!(board.get("pwm1_enable"), "5", "the fan keeps its setting");
        assert!(!s
            .fans
            .lock()
            .unwrap()
            .controller
            .settings
            .contains_key(&output));
        s.lights.lock().unwrap().chosen = json!({"Strip": {"color": "#ff0000"}});
        let r = answer(
            &s,
            &json!({"op": "light", "local": true, "device": "Strip", "color": "#00ff00"}),
        );
        assert_eq!(r["error"], "E46");
        assert_eq!(s.lights.lock().unwrap().chosen["Strip"]["color"], "#ff0000");
    }

    /// An output that refuses to go back is never reported as handed back: it runs at
    /// full speed and stays recorded until it does go back.
    #[test]
    fn a_fan_that_wont_go_back_is_kept_and_retried() {
        let board = fans::tests::Board::new("stuck");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let output = first_output(&s, 0);
        let set = |mode: Value| {
            answer(
                &s,
                &json!({"op": "fan", "local": true, "output": output, "setting": mode}),
            )
        };
        set(json!({"mode": "fixed", "fixed": 40}));
        assert_eq!(board.get("pwm1_enable"), "1");
        // The driver stops accepting the mode (here: the file can't be written).
        let enable = board.hwmon().join("hwmon1/pwm1_enable");
        fs::remove_file(&enable).unwrap();
        fs::create_dir(&enable).unwrap();
        set(json!({"mode": "auto"}));
        let status = answer(&s, &json!({"op": "status"}));
        assert_eq!(status["fans"]["state"][&output]["mode"], "stuck");
        assert_eq!(board.get("pwm1"), "255", "full speed meanwhile");
        let journal = common::json(&board.0.join("run/originals.json"), 100000);
        assert_eq!(journal[&output]["enable"], "5", "still recorded");
        // A crash now: --restore can't do it either, and keeps the record.
        let (_, left) = restore_journals(&board.hwmon(), &board.0.join("run"));
        assert!(left.contains_key(&output));
        assert!(board.0.join("run/originals.json").exists());
        // The driver works again: the next step hands it back for real.
        fs::remove_dir(&enable).unwrap();
        fs::write(&enable, "1").unwrap();
        s.fans.lock().unwrap().controller.step();
        assert_eq!(board.get("pwm1_enable"), "5");
        let status = answer(&s, &json!({"op": "status"}));
        assert_eq!(status["fans"]["state"][&output]["mode"], "auto");
        assert!(s.fans.lock().unwrap().controller.originals.is_empty());
    }

    fn block(path: &Path) {
        // A path that can't be replaced: a folder with something in it.
        let _ = fs::remove_file(path);
        fs::create_dir_all(path).unwrap();
        fs::write(path.join("x"), "").unwrap();
    }

    /// Records of fans not yet handed back are never deleted before their replacement
    /// is safely on disk.
    #[test]
    fn recovery_records_survive_a_failed_save() {
        let board = fans::tests::Board::new("journal-save");
        let run = board.0.join("run");
        fs::create_dir_all(&run).unwrap();
        let output = fans::discover(&board.hwmon()).outputs[0].id.clone();
        let record = json!({&output: {"enable": "5", "pwm": "128"}});
        common::atomic_json(&run.join(JOURNALS[1]), &record).unwrap();
        block(&board.hwmon().join("hwmon1/pwm1_enable")); // the output refuses
        block(&run.join(JOURNALS[0])); // and the main journal can't be written
        let (_, left) = restore_journals(&board.hwmon(), &run);
        assert!(left.contains_key(&output));
        assert_eq!(
            common::json(&run.join(JOURNALS[1]), 100000),
            record,
            "kept as it was"
        );
    }

    #[test]
    fn detection_wont_start_while_a_fan_isnt_back() {
        let board = fans::tests::Board::new("detect-stuck");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let output = first_output(&s, 0);
        answer(
            &s,
            &json!({"op": "fan", "local": true, "output": output, "setting": {"mode": "fixed", "fixed": 40}}),
        );
        block(&board.hwmon().join("hwmon1/pwm1_enable"));
        let r = answer(&s, &json!({"op": "detect", "local": true}));
        assert_eq!(r["error"], "E42");
        assert!(r["message"].as_str().unwrap().contains("didn't go back"));
        assert!(!s.fans.lock().unwrap().detecting.load(Ordering::SeqCst));
        // NekoServer's own setting was never recorded as the original.
        let journal = common::json(&board.0.join("run").join(JOURNALS[0]), 100000);
        assert_eq!(journal[&output]["enable"], "5");
        assert!(!board.0.join("run").join(JOURNALS[1]).exists());
    }

    /// When detection can't hand a fan back and its record can't be moved to the main
    /// journal, detection's own journal stays.
    #[test]
    fn detection_keeps_its_journal_until_the_records_are_moved() {
        let board = fans::tests::Board::new("detect-move");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let run = board.0.join("run");
        assert_eq!(
            answer(&s, &json!({"op": "detect", "local": true}))["ok"],
            true
        );
        wait_until_driving(&board);
        block(&board.hwmon().join("hwmon1/pwm1_enable"));
        block(&run.join(JOURNALS[0]));
        s.stop_detection();
        let kept = fans::originals_from(&common::json(&run.join(JOURNALS[1]), 100000));
        assert_eq!(kept.len(), 1, "{kept:?}");
        assert_eq!(kept.values().next().unwrap().enable, "5");
    }

    /// A saved light that is not there keeps only a change to it waiting: the lights that
    /// are there are set and nothing stays pending (or they would be sent their lighting
    /// every 10 s for as long as it is away), and a light that shows up late is noticed
    /// by the look at the devices, which makes the lighting pending again.
    #[test]
    fn a_missing_light_keeps_only_itself_waiting() {
        let strip = openrgb::tests::device_bytes("Strip", &[("Direct", 0)], 2, false);
        let (port, seen) = openrgb::tests::fake_server(vec![strip.clone()], Duration::ZERO);
        let board = fans::tests::Board::new("late-light");
        let s = service(&board, None, &port);
        let mut l = s.lights.lock().unwrap();
        let hub = openrgb::tests::device_at("Fan hub", "HID: hub", &[("Direct", 0)], 2, false);
        let (both, _) = openrgb::tests::fake_server(vec![strip, hub], Duration::ZERO);
        l.openrgb = both.clone();
        let hub_key = l.status()["devices"][1]["key"]
            .as_str()
            .unwrap()
            .to_string();
        l.openrgb = port;
        l.chosen = json!({"Strip · Desk strip · HID": {"color": "#ff0000"}, hub_key.clone(): {"color": "#00ff00"}});
        assert!(
            l.apply(None).is_ok(),
            "the strip is set while the fan hub is away"
        );
        assert!(l.apply(Some("Strip · Desk strip · HID")).is_ok());
        assert!(l.apply(Some(&hub_key)).is_err(), "a change to it waits");
        l.pending = false;
        l.openrgb = both;
        l.devices = None;
        l.devices();
        assert!(l.pending, "the fan hub came back without its lighting");
        drop(l);
        thread::sleep(Duration::from_millis(200));
        assert!(
            seen.lock().unwrap().iter().any(|(_, id)| *id == 1050),
            "the strip was still set"
        );
    }

    /// A device with a serial number is named by it, not by its /dev/hidraw path, so its
    /// choice keeps working when the path changes.
    #[test]
    fn lighting_follows_the_serial_when_the_path_changes() {
        let modes = [("Direct", 0)];
        let keyboard =
            |path| openrgb::tests::device_full("Keyboard", "KB7731A", path, &modes, 2, false);
        let (port, _) =
            openrgb::tests::fake_server(vec![keyboard("HID: /dev/hidraw5")], Duration::ZERO);
        let board = fans::tests::Board::new("hidraw");
        let s = service(&board, None, &port);
        s.lights.lock().unwrap().chosen =
            json!({"Keyboard · Desk strip · serial KB7731A": {"color": "#123456"}});
        let status = answer(&s, &json!({"op": "status"}));
        let device = &status["lights"]["devices"][0];
        assert_eq!(device["key"], "Keyboard · Desk strip · serial KB7731A");
        assert_eq!(device["chosen"]["color"], "#123456");
        // After a restart the same keyboard is /dev/hidraw2: same name, same colour.
        let (port, _) =
            openrgb::tests::fake_server(vec![keyboard("HID: /dev/hidraw2")], Duration::ZERO);
        s.lights.lock().unwrap().openrgb = port;
        s.lights.lock().unwrap().devices = None;
        let status = answer(&s, &json!({"op": "status"}));
        assert_eq!(status["lights"]["devices"][0]["chosen"]["color"], "#123456");
    }

    /// A record with missing or wrong fields is never "restored" (that would switch the
    /// fan to mode 2 and delete the record): it is kept and reported.
    #[test]
    fn malformed_recovery_records_are_kept_not_applied() {
        let board = fans::tests::Board::new("journal-fields");
        let run = board.0.join("run");
        fs::create_dir_all(&run).unwrap();
        let output = fans::discover(&board.hwmon()).outputs[0].id.clone();
        board.set("pwm1_enable", "1"); // taken over by NekoServer
        for bad in [
            json!({&output: {"enable": "", "pwm": "128"}}),
            json!({&output: {"enable": 5, "pwm": "128"}}),
            json!({&output: {"enable": "5", "pwm": "300"}}),
            json!({&output: {"enable": "5"}}),
            json!({&output: "5"}),
        ] {
            common::atomic_json(&run.join(JOURNALS[0]), &bad).unwrap();
            let (restored, _) = restore_journals(&board.hwmon(), &run);
            assert_eq!(restored, 0, "{bad}");
            assert_eq!(board.get("pwm1_enable"), "1", "nothing changed for {bad}");
            assert_eq!(
                common::json(&run.join(JOURNALS[0]), 100000),
                bad,
                "kept as it was"
            );
            assert_eq!(unreadable_journals(&run), vec![run.join(JOURNALS[0])]);
            assert!(report_unreadable(&run).is_some());
        }
        // A record with valid fields still works.
        common::atomic_json(
            &run.join(JOURNALS[0]),
            &json!({&output: {"enable": "5", "pwm": "128"}}),
        )
        .unwrap();
        assert_eq!(restore_journals(&board.hwmon(), &run).0, 1);
        assert_eq!(board.get("pwm1_enable"), "5");
    }

    /// A reset device is noticed whatever it shows instead: another colour, another
    /// brightness, an effect with the wrong colour, or an animation.
    #[test]
    fn a_device_shows_its_choice_only_when_everything_matches() {
        let body = openrgb::tests::device_bytes(
            "Strip",
            &[("Direct", 0), ("Breathing", 1), ("Rainbow", 0)],
            2,
            false,
        );
        let device = || openrgb::parse_device(0, &body).unwrap(); // LEDs at #ff0080, Direct
        let steady = json!({"color": "#ff0080", "brightness": 100});
        assert!(shows(&device(), &steady));
        assert!(!shows(&device(), &json!({"color": "#00ff00"})));
        assert!(
            !shows(&device(), &json!({"color": "#ff0080", "brightness": 50})),
            "brightness counts"
        );
        // An animation that happens to leave the LED colours alone is not a steady colour.
        let mut rainbow = device();
        openrgb::tests::in_mode(&mut rainbow, 2, 0, vec![]);
        assert!(!shows(&rainbow, &steady));
        assert!(
            shows(&rainbow, &json!({"effect": "Rainbow"})),
            "an effect with its own colours"
        );
        // An effect that takes a colour must run with the chosen one, dimmed.
        let mut breathing = device();
        openrgb::tests::in_mode(&mut breathing, 1, 2, vec![openrgb::dimmed([0, 255, 0], 40)]);
        assert!(shows(
            &breathing,
            &json!({"effect": "Breathing", "color": "#00ff00", "brightness": 40})
        ));
        assert!(!shows(
            &breathing,
            &json!({"effect": "Breathing", "color": "#00ff00", "brightness": 100})
        ));
        assert!(!shows(
            &breathing,
            &json!({"effect": "Breathing", "color": "#ff0000", "brightness": 40})
        ));
        assert!(!shows(&breathing, &json!({"effect": "Rainbow"})));
        // Off: a steady mode with every LED dark.
        let mut dark = device();
        dark.colors = vec![[0, 0, 0]; 2];
        assert!(shows(&dark, &json!({"off": true, "color": "#ff0080"})));
        assert!(!shows(&device(), &json!({"off": true})));
    }

    /// Chosen in setup, on a Linux without OpenRGB (Debian): the page is told what is missing.
    #[test]
    fn lighting_this_linux_cannot_have_is_not_said_to_be_switched_off() {
        let board = fans::tests::Board::new("lights-missing");
        let (config, run_dir) = (board.0.join("config"), board.0.join("run"));
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let s = Service::with(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), PathBuf::from("/nonexistent"), config),
            Gate::new(None),
            false,
            Options {
                lights_missing: Some("openrgb".into()),
                ..Options::default()
            },
        );
        let status = answer(&s, &json!({"op": "status"}));
        assert_eq!(status["lights"]["status"], "not_available");
        assert_eq!(status["lights"]["missing"], "openrgb");
        let refused = answer(&s, &json!({"op": "light", "local": true, "device": "x"}));
        assert_eq!(refused["error"], "E42");
        let message = refused["message"].as_str().unwrap();
        assert!(!message.contains("switched off"), "{message}");
    }
    /// RGB switched off in setup: OpenRGB is never asked or changed, even when one is
    /// running (its own app with the SDK server on), and lighting changes are refused.
    #[test]
    fn lighting_switched_off_never_touches_openrgb() {
        let body = openrgb::tests::device_bytes("Strip", &[("Direct", 0)], 2, false);
        let (port, seen) = openrgb::tests::fake_server(vec![body], Duration::ZERO);
        let board = fans::tests::Board::new("no-lights");
        let config = board.0.join("config");
        let run_dir = board.0.join("run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let s = Service::new(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), port, config),
            Gate::new(None),
            false,
        );
        let status = answer(&s, &json!({"op": "status"}));
        assert_eq!(status["lights"]["status"], "disabled");
        let r = answer(
            &s,
            &json!({"op": "light", "local": true, "device": "Strip · Desk strip · HID", "color": "#ff0000"}),
        );
        assert_eq!(r["error"], "E42");
        assert!(r["message"].as_str().unwrap().contains("switched off"));
        thread::sleep(Duration::from_millis(200));
        assert!(
            seen.lock().unwrap().is_empty(),
            "OpenRGB was never contacted"
        );
        // Fans still work.
        let output = first_output(&s, 0);
        assert_eq!(
            answer(
                &s,
                &json!({"op": "fan", "local": true, "output": output, "setting": {"mode": "fixed", "fixed": 50}})
            )["ok"],
            true
        );
    }

    #[test]
    fn lighting_requests_are_checked_and_remembered() {
        let want = light_from(
            &json!({"color": "#00ff88", "brightness": 40, "effect": "Breathing"}),
            &Value::Null,
        )
        .unwrap();
        assert_eq!(
            (
                want["color"].as_str(),
                want["brightness"].as_u64(),
                want["effect"].as_str()
            ),
            (Some("#00ff88"), Some(40), Some("Breathing"))
        );
        let off = light_from(&json!({"off": true}), &want).unwrap();
        assert_eq!(
            off["color"], "#00ff88",
            "turning off keeps the colour for later"
        );
        assert!(light_from(&json!({"color": "red"}), &Value::Null).is_err());
        assert!(light_from(&json!({"brightness": 150}), &Value::Null).is_err());
    }

    /// Off, a steady colour and an effect each send the right OpenRGB requests.
    #[test]
    fn lighting_reaches_openrgb() {
        let body =
            openrgb::tests::device_bytes("Strip", &[("Direct", 0), ("Breathing", 1)], 2, false);
        let (port, seen) = openrgb::tests::fake_server(vec![body], Duration::ZERO);
        let mut client = openrgb::Client::connect(&port).unwrap();
        let devices = client.devices().unwrap();
        apply_light(
            &mut client,
            &devices[0],
            &json!({"color": "#ff0000", "brightness": 50}),
        )
        .unwrap();
        apply_light(
            &mut client,
            &devices[0],
            &json!({"color": "#ff0000", "effect": "Breathing"}),
        )
        .unwrap();
        apply_light(&mut client, &devices[0], &json!({"off": true})).unwrap();
        drop(client);
        thread::sleep(Duration::from_millis(200));
        let ids = seen
            .lock()
            .unwrap()
            .iter()
            .map(|(_, id)| *id)
            .collect::<Vec<_>>();
        // name, count, data, then: custom mode + LEDs, effect, custom mode + LEDs (off).
        assert_eq!(ids, vec![50, 0, 1, 1100, 1050, 1101, 1100, 1050]);
    }
    #[test]
    fn a_second_sign_in_keeps_the_first_device_signed_in() {
        let mut gate = Gate::new(Some(pin_record("4321", "salt")));
        let phone = gate.unlock("4321", &json!({}))["token"]
            .as_str()
            .unwrap()
            .to_string();
        let laptop = gate.unlock("4321", &json!({}))["token"]
            .as_str()
            .unwrap()
            .to_string();
        assert_ne!(phone, laptop);
        assert!(gate.signed_in(&json!({"token": phone})));
        assert!(gate.signed_in(&json!({"token": laptop})));
        assert!(!gate.signed_in(&json!({})));
    }
    /// A quick PIN record for tests that type many PINs (the real one is slow on purpose).
    fn quick_pin(pin: &str) -> Value {
        json!({"format": "neko-pin-v1", "salt": "s", "rounds": 1000, "hash": pin_hash("s", pin, 1000)})
    }
    /// Wrong PINs are kept on disk: otherwise each restart of this service (setup, an
    /// upgrade, a Drives job) would give every device fresh tries and the shared 50 again.
    #[test]
    fn wrong_pins_and_a_lockout_last_over_a_restart_of_the_service() {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-strikes-{}", std::process::id()));
        fs::create_dir_all(&folder).unwrap();
        let file = folder.join("unlocks.json");
        let phone = json!({"source": "phone@example.com"});
        let mut gate = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        for _ in 0..MAX_TRIES {
            assert_eq!(gate.unlock("0000", &phone)["ok"], false);
        }
        let left = gate.shared.left;
        let mut again = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        // Still locked out after the restart, even with the right PIN, and the shared tries
        // the devices used are still used.
        assert_eq!(again.unlock("4321", &phone)["ok"], false);
        assert!(again.shared.left <= left);
        // So are the server's own.
        assert_eq!(again.unlock("0000", &json!({"local": true}))["ok"], false);
        let server_left = again.on_server.left;
        assert!(server_left < SHARED_TRIES);
        let restarted = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        assert_eq!(restarted.on_server.left, server_left);
        // A lockout that ended while the service ran on is not started again by a restart.
        let mut record: Value = serde_json::from_str(&fs::read_to_string(&file).unwrap()).unwrap();
        let row = &mut record["strikes"]["remote:phone@example.com"];
        assert!(row["locked_until"].as_u64().unwrap() > seconds_now());
        row["locked_until"] = json!(seconds_now() - 60);
        fs::write(&file, record.to_string()).unwrap();
        let mut later = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        assert_eq!(later.unlock("4321", &phone)["ok"], true);
        // A new PIN chosen in setup starts with no lockouts and the shared tries full.
        let mut fresh = Gate::new(Some(quick_pin("9876"))).kept_in(file.clone());
        assert_eq!(fresh.shared.left, SHARED_TRIES);
        assert_eq!(fresh.unlock("9876", &phone)["ok"], true);
        fs::remove_dir_all(&folder).unwrap();
    }
    /// A job of the Drives page starts this service again (it runs setup); the page must
    /// not ask for the PIN a second time in the middle of adding a drive.
    #[test]
    fn an_unlock_lasts_over_a_restart_of_the_service_and_not_over_a_new_pin() {
        let folder =
            crate::testkit::temp_dir().join(format!("neko-unlocks-{}", std::process::id()));
        fs::create_dir_all(&folder).unwrap();
        let file = folder.join("unlocks.json");
        let phone = json!({"source": "phone@example.com"});
        let mut gate = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        let token = gate.unlock("4321", &phone)["token"]
            .as_str()
            .unwrap()
            .to_string();
        let asks = json!({"source": "phone@example.com", "token": token});
        assert!(gate.signed_in(&asks));
        // What is written unlocks nothing: the unlock itself is not in the file.
        let written = fs::read_to_string(&file).unwrap();
        assert!(!written.contains(&token));
        assert_eq!(
            fs::metadata(&file).unwrap().permissions().mode() & 0o777,
            0o600
        );
        // The service started again: the same unlock is still one; another is not.
        let mut again = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        assert!(again.signed_in(&asks));
        assert!(!again.signed_in(&json!({"token": "0".repeat(48)})));
        assert!(!again.signed_in(&json!({})));
        // A second unlock after the restart keeps the first one written too.
        let second = again.unlock("4321", &phone)["token"]
            .as_str()
            .unwrap()
            .to_string();
        let mut third = Gate::new(Some(quick_pin("4321"))).kept_in(file.clone());
        assert!(third.signed_in(&asks) && third.signed_in(&json!({"token": second})));
        // A PIN chosen again ends every unlock made with the old one.
        let mut new_pin = Gate::new(Some(quick_pin("9876"))).kept_in(file.clone());
        assert!(!new_pin.signed_in(&asks));
        // One older than its 12 hours is none, and neither is one dated in the future.
        let old = seconds_now() - TOKEN_LIFETIME.as_secs() - 1;
        let pin = Gate::new(Some(quick_pin("4321"))).pin_fingerprint();
        for at in [old, seconds_now() + 3600] {
            let record = json!({"format": "neko-unlocks-v1", "pin": pin, "unlocks": {fingerprint(&token): at}});
            fs::write(&file, record.to_string()).unwrap();
            assert!(!Gate::new(Some(quick_pin("4321")))
                .kept_in(file.clone())
                .signed_in(&asks));
        }
        // A file that is not one, or is not there: no unlock, and the service starts.
        fs::write(&file, "not json").unwrap();
        assert!(!Gate::new(Some(quick_pin("4321")))
            .kept_in(file.clone())
            .signed_in(&asks));
        fs::remove_dir_all(&folder).unwrap();
        assert!(!Gate::new(Some(quick_pin("4321")))
            .kept_in(file)
            .signed_in(&asks));
    }
    #[test]
    fn one_device_locked_out_never_locks_out_another_or_the_server() {
        let mut gate = Gate::new(Some(quick_pin("4321")));
        let phone = json!({"source": "phone@example.com"});
        let laptop = json!({"source": "laptop@example.com"});
        for _ in 0..MAX_TRIES {
            assert_eq!(gate.unlock("0000", &phone)["error"], "E44");
        }
        assert_eq!(gate.unlock("4321", &phone)["error"], "E45");
        assert_eq!(gate.unlock("4321", &laptop)["ok"], true);
        assert_eq!(gate.unlock("4321", &json!({"local": true}))["ok"], true);
        // Whatever the page sends, the server itself has its own entry.
        let pretend = json!({"source": "local"});
        assert_eq!(source_of(&pretend), "remote");
        assert_eq!(source_of(&json!({"local": true, "source": "x"})), "local");
        // Each account has its own lockout: a shared one would let another account's
        // program lock out the person at the server for up to a day.
        let mine = json!({"local": true, "source": "account:1000"});
        let other = json!({"local": true, "source": "account:1001"});
        assert_eq!(source_of(&mine), "local:1000");
        for _ in 0..MAX_TRIES + 2 {
            gate.unlock("0000", &other);
        }
        assert_eq!(gate.unlock("4321", &mine)["ok"], true);
        assert_eq!(
            source_of(&json!({"local": true, "source": "account:1x"})),
            "local"
        );
        assert_eq!(source_of(&json!({"source": "a".repeat(300)})), "remote");
        // The server itself is still limited on its own.
        let local = json!({"local": true});
        for _ in 0..MAX_TRIES {
            gate.unlock("0000", &local);
        }
        assert_eq!(gate.unlock("4321", &local)["error"], "E45");
        assert_eq!(gate.unlock("4321", &laptop)["ok"], true);
    }
    /// Two devices of one person (one Tailscale login) have their own tailnet addresses,
    /// which the web server names first: each has its own lockout.
    #[test]
    fn two_devices_of_one_person_are_locked_out_apart() {
        let mut gate = Gate::new(Some(quick_pin("4321")));
        let tablet = json!({"source": "ip:100.64.0.7"});
        let phone = json!({"source": "ip:100.64.0.8"});
        for _ in 0..MAX_TRIES {
            assert_eq!(gate.unlock("0000", &tablet)["error"], "E44");
        }
        assert_eq!(gate.unlock("4321", &tablet)["error"], "E45");
        assert_eq!(gate.unlock("4321", &phone)["ok"], true);
    }
    /// Programs on the server pretending to be devices use up the server's shared tries,
    /// never the devices'; when the devices used theirs, the refusal says so instead of
    /// blaming this device.
    #[test]
    fn local_programs_never_use_up_the_devices_allowance() {
        let mut gate = Gate::new(Some(quick_pin("4321")));
        for n in 0..SHARED_TRIES as usize {
            let program = json!({"source": format!("program:{}", 1000 + n)});
            assert_eq!(gate.unlock("0000", &program)["error"], "E44");
        }
        let refused = gate.unlock("4321", &json!({"source": "program:999"}));
        assert_eq!(
            (refused["error"].as_str(), refused["message"].as_str()),
            (Some("E45"), Some(SERVER_USED_UP))
        );
        // Whose wrong PINs it waits for, for the page, whatever the words.
        assert_eq!(refused["lockout"], "server");
        assert_eq!(gate.shared.left, SHARED_TRIES);
        assert_eq!(
            gate.unlock("4321", &json!({"source": "ip:100.64.0.7"}))["ok"],
            true
        );
        // A program has its own lockout, with the usual message.
        gate.on_server.left = SHARED_TRIES;
        let program = json!({"source": "program:1000"});
        for _ in 0..MAX_TRIES {
            gate.unlock("0000", &program);
        }
        let refused = gate.unlock("4321", &program);
        assert_eq!(refused["error"], "E45");
        assert_eq!(
            refused["message"],
            "Too many PIN attempts. You can try again on this device in 5 minutes"
        );
        assert_eq!(refused["lockout"], "device");
        // The devices' allowance used up: the message names that cause.
        gate.shared.left = 0.0;
        let refused = gate.unlock("4321", &json!({"source": "ip:100.64.0.9"}));
        assert_eq!(
            (refused["error"].as_str(), refused["message"].as_str()),
            (Some("E45"), Some(SHARED_USED_UP))
        );
    }
    /// Each refusal says how many tries are left, and the one that locks the device out
    /// (and every one after it) how long to wait: in words and as wait_seconds, which the
    /// page turns into "until 12:41" in the viewer's own time.
    #[test]
    fn wrong_pins_say_the_tries_left_and_how_long_to_wait() {
        let mut gate = Gate::new(Some(quick_pin("4321")));
        let phone = json!({"source": "ip:100.64.0.7"});
        for left in (1..MAX_TRIES).rev() {
            let refused = gate.unlock("0000", &phone);
            assert_eq!(refused["error"], "E44");
            assert_eq!(refused["tries_left"], left, "{refused}");
            let said = if left == 1 {
                "Incorrect PIN. You have 1 attempt left on this device".to_string()
            } else {
                format!("Incorrect PIN. You have {left} attempts left on this device")
            };
            assert_eq!(refused["message"], said);
        }
        let last = gate.unlock("0000", &phone);
        assert_eq!(last["error"], "E44");
        assert_eq!(
            last["message"],
            "Incorrect PIN. That was the last attempt, so you can try again on this device in 5 minutes"
        );
        let wait = last["wait_seconds"].as_u64().unwrap();
        assert!((295..=300).contains(&wait), "{last}");
        assert!(last.get("tries_left").is_none());
        for pin in ["0000", "4321"] {
            let refused = gate.unlock(pin, &phone);
            assert_eq!(refused["error"], "E45");
            assert!(refused["wait_seconds"].as_u64().is_some_and(|w| w <= 300));
            assert!(text_of(&refused).contains("try again on this device in 5 minutes"));
        }
        // Nothing in any answer says anything about the PIN itself.
        assert!(!last.to_string().contains("4321"));
        // Longer waits read in hours; never shorter than the wait itself.
        assert_eq!(wait_words(Duration::from_secs(1)), "1 minute");
        assert_eq!(wait_words(Duration::from_secs(61)), "2 minutes");
        assert_eq!(wait_words(Duration::from_secs(40 * 60)), "40 minutes");
        assert_eq!(wait_words(Duration::from_secs(80_000)), "about 23 hours");
        // The devices' shared tries running out is said on the wrong PIN that uses the last.
        let mut gate = Gate::new(Some(quick_pin("4321")));
        gate.shared.left = 1.0;
        let refused = gate.unlock("0000", &phone);
        assert_eq!(
            refused["message"],
            format!("Incorrect PIN. {SHARED_USED_UP}")
        );
        assert!(refused["wait_seconds"].as_u64().is_some_and(|w| w > 3600));
        assert_eq!(refused["lockout"], "shared");
    }
    fn text_of(answer: &Value) -> String {
        answer["message"].as_str().unwrap_or("").to_string()
    }
    /// However many accounts the server itself names, together they have the server's
    /// one shared allowance, and the list of sources stays bounded.
    #[test]
    fn the_servers_accounts_share_one_allowance() {
        let mut gate = Gate::new(Some(quick_pin("4321")));
        let account = |n: usize| json!({"local": true, "source": format!("account:{n}")});
        let mut tried = 0;
        while gate.unlock("0000", &account(tried))["error"] == "E44" {
            tried += 1;
            assert!(tried <= 100, "never stopped");
        }
        assert_eq!(tried, SHARED_TRIES as usize);
        let refused = gate.unlock("4321", &account(1000));
        assert_eq!(
            (refused["error"].as_str(), refused["message"].as_str()),
            (Some("E45"), Some(SERVER_USED_UP))
        );
        // Phones and tablets are not held up by it.
        assert_eq!(
            gate.unlock("4321", &json!({"source": "ip:100.64.0.7"}))["ok"],
            true
        );
        for n in 0..MAX_SOURCES + 10 {
            gate.on_server.left = SHARED_TRIES;
            gate.unlock("0000", &account(5000 + n));
        }
        assert!(gate.strikes.len() <= MAX_SOURCES + 2);
    }
    #[test]
    fn many_devices_guessing_side_by_side_are_still_stopped() {
        let mut gate = Gate::new(Some(quick_pin("4321")));
        // Each device stays below its own limit, but together they use up the allowance.
        let mut tried = 0;
        let mut device = 0;
        while gate.unlock("0000", &json!({"source": format!("d{device}")}))["error"] == "E44" {
            tried += 1;
            if tried % (MAX_TRIES - 1) == 0 {
                device += 1;
            }
            assert!(tried <= 100, "never stopped");
        }
        assert_eq!(tried, SHARED_TRIES as usize);
        // Now every other device waits, even with the right PIN; the server itself doesn't.
        assert_eq!(
            gate.unlock("4321", &json!({"source": "new"}))["error"],
            "E45"
        );
        assert_eq!(gate.unlock("4321", &json!({}))["error"], "E45");
        assert_eq!(gate.unlock("4321", &json!({"local": true}))["ok"], true);
        // It refills slowly: one more try two hours later.
        // (Only where the computer has been up that long: Instant can't go before boot.)
        if let Some(earlier) = Instant::now().checked_sub(SHARED_REFILL) {
            gate.shared.refilled = earlier;
            assert_eq!(
                gate.unlock("0000", &json!({"source": "new"}))["error"],
                "E44"
            );
            assert_eq!(
                gate.unlock("4321", &json!({"source": "new"}))["error"],
                "E45"
            );
        }
        // So many devices that the list is full: the rest share one entry.
        let mut gate = Gate::new(Some(quick_pin("4321")));
        for n in 0..MAX_SOURCES + 10 {
            gate.unlock("0000", &json!({"source": format!("d{n}")}));
            gate.shared.left = SHARED_TRIES;
        }
        assert!(gate.strikes.len() <= MAX_SOURCES + 2);
        assert!(gate.strikes["remote:others"].locked());
        assert_eq!(gate.unlock("4321", &json!({"local": true}))["ok"], true);
    }
    #[test]
    fn a_curve_needs_a_temperature_the_board_has() {
        let board = fans::tests::Board::new("curve-sensor");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let output = first_output(&s, 0);
        let sensor = s.fans.lock().unwrap().controller.inventory.temps[0]
            .id
            .clone();
        let curve = |sensor: &str| {
            answer(
                &s,
                &json!({"op": "fan", "local": true, "output": output, "setting": {
                    "mode": "curve", "sensor": sensor, "points": [[30, 20], [60, 60], [80, 100]]}}),
            )
        };
        let refused = curve("hwmon9/temp7_input");
        assert_eq!(refused["error"], "E42");
        assert_eq!(
            refused["message"],
            "That temperature sensor was not found. Reload the page and try again."
        );
        assert_eq!(board.get("pwm1_enable"), "5", "nothing changed");
        assert_eq!(curve(&sensor)["ok"], true);
    }
    /// A group gives every member its setting (each keeps its own name and fans),
    /// a member can only be changed through its group, and leaving a group (or removing
    /// it) keeps the setting the fan had. Groups and fan names survive a restart.
    #[test]
    fn fan_groups_share_one_setting_and_are_kept() {
        let board = fans::tests::Board::new("groups");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let (a, b) = (first_output(&s, 0), first_output(&s, 1));
        let ask = |request: Value| {
            let mut r = request;
            r["local"] = json!(true);
            answer(&s, &r)
        };
        let fixed = |pct: u32| json!({"mode": "fixed", "fixed": pct, "min": 20});
        assert_eq!(
            ask(json!({"op": "fan_name", "kind": "output", "id": a, "name": "Front"}))["ok"],
            true
        );
        let made = ask(
            json!({"op": "fan_group", "name": "Case fans", "outputs": [a, b],
            "setting": fixed(60)}),
        );
        assert_eq!(made["ok"], true, "{made}");
        let group = made["group"].as_str().unwrap().to_string();
        assert_eq!(
            (board.get("pwm1"), board.get("pwm2")),
            ("153".into(), "153".into())
        );
        let status = ask(json!({"op": "status"}));
        assert_eq!(status["fans"]["groups"][&group]["name"], "Case fans");
        assert_eq!(
            status["fans"]["settings"][&a]["name"], "Front",
            "own name kept"
        );
        let refused = ask(json!({"op": "fan", "output": b, "setting": fixed(80)}));
        assert_eq!(refused["error"], "E42");
        assert!(
            refused["message"].as_str().unwrap().contains("Case fans"),
            "{refused}"
        );
        for bad in [
            json!({"op": "fan_group", "name": "One", "outputs": [a], "setting": fixed(50)}),
            json!({"op": "fan_group", "name": "", "outputs": [a, b], "setting": fixed(50)}),
            json!({"op": "fan_group", "name": "X", "outputs": [a, "nope"], "setting": fixed(50)}),
            json!({"op": "fan_group", "name": "Twice", "outputs": [a, b], "setting": fixed(50)}),
            json!({"op": "fan_group", "group": "g9", "name": "X", "outputs": [a, b], "setting": fixed(50)}),
        ] {
            assert_eq!(ask(bad.clone())["error"], "E42", "{bad}");
        }
        assert_eq!(board.get("pwm1"), "153", "nothing refused changed a fan");
        // Restarted: the group, its setting and the names are all still there.
        let config = board.0.join("config");
        let mut again = Fans::new(
            Controller::new(fans::discover(&board.hwmon()), load_settings(&config)),
            config,
            board.0.join("run"),
        );
        again.load_groups_and_names();
        assert_eq!(again.groups[&group].outputs, vec![a.clone(), b.clone()]);
        assert!(matches!(again.controller.settings[&b].mode, fans::Mode::Fixed(f) if f == 60.0));
        assert_eq!(again.controller.settings[&a].name, "Front");
        // Changed for both at once, then removed: each output keeps 80 %.
        let changed = ask(
            json!({"op": "fan_group", "group": group, "name": "Case fans",
            "outputs": [a, b], "setting": fixed(80)}),
        );
        assert_eq!(changed["ok"], true, "{changed}");
        assert_eq!(
            (board.get("pwm1"), board.get("pwm2")),
            ("204".into(), "204".into())
        );
        assert_eq!(
            ask(json!({"op": "fan_group", "group": group, "delete": true}))["ok"],
            true
        );
        assert_eq!(board.get("pwm2"), "204", "no surprise when a group goes");
        assert_eq!(
            ask(json!({"op": "fan", "output": b, "setting": fixed(40)}))["ok"],
            true
        );
    }
    #[test]
    fn fans_can_be_named_and_unnamed() {
        let board = fans::tests::Board::new("fan-names");
        let s = service(&board, None, &openrgb::tests::nowhere());
        let fan = s.fans.lock().unwrap().controller.inventory.fans[0]
            .id
            .clone();
        let ask = |kind: &str, id: &str, name: &str| {
            answer(
                &s,
                &json!({"op": "fan_name", "local": true, "kind": kind, "id": id, "name": name}),
            )
        };
        assert_eq!(ask("fan", &fan, "  Rear exhaust\u{7}  ")["ok"], true);
        let names =
            answer(&s, &json!({"op": "status", "local": true}))["fans"]["fan_names"].clone();
        assert_eq!(names[&fan], "Rear exhaust");
        assert_eq!(ask("fan", &fan, "")["ok"], true);
        let names =
            answer(&s, &json!({"op": "status", "local": true}))["fans"]["fan_names"].clone();
        assert_eq!(names, json!({}));
        assert_eq!(ask("fan", "nope", "X")["error"], "E42");
        assert_eq!(ask("light", &fan, "X")["error"], "E42");
    }
    #[test]
    fn an_unreadable_journal_is_reported_not_taken_for_absent() {
        let root = crate::testkit::temp_dir().join(format!("neko-journal-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        assert!(matches!(
            read_journal(&root.join(JOURNALS[0])),
            Journal::Absent
        ));
        assert!(report_unreadable(&root).is_none());
        // A journal that cannot be read for another reason than being absent (here it is
        // a folder) is kept and named, never taken for "nothing to hand back".
        fs::create_dir_all(root.join(JOURNALS[1])).unwrap();
        assert!(matches!(
            read_journal(&root.join(JOURNALS[1])),
            Journal::Unreadable
        ));
        let report = report_unreadable(&root).unwrap();
        assert!(
            report.contains(JOURNALS[1]) && report.contains("couldn't read"),
            "{report}"
        );
        let _ = fs::remove_dir_all(root);
    }
    #[test]
    fn saved_fan_settings_are_loaded_at_start() {
        let root =
            crate::testkit::temp_dir().join(format!("neko-fan-settings-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        assert!(load_settings(&root).is_empty());
        fs::write(
            root.join("fans.json"),
            r#"{"outputs": {"hwmon1/pwm1": {"mode": "fixed", "fixed": 60}, "hwmon1/pwm2": {"mode": "nonsense"}}}"#,
        )
        .unwrap();
        let settings = load_settings(&root);
        assert_eq!(settings.keys().collect::<Vec<_>>(), ["hwmon1/pwm1"]);
        assert!(
            matches!(settings["hwmon1/pwm1"].mode, fans::Mode::Fixed(f) if (f - 60.0).abs() < 1e-9)
        );
        let _ = fs::remove_dir_all(root);
    }
}

#[cfg(test)]
mod review_extra_tests {
    use super::*;
    #[test]
    fn review_detection_respects_a_lower_sensor_critical_limit() {
        let b = fans::tests::Board::new("review-detect-critical");
        b.set("temp1_crit", "70000");
        b.set("temp1_input", "75000");
        let c = Controller::new(fans::discover(&b.hwmon()), BTreeMap::new());
        assert!(
            c.emergency().is_some(),
            "normal fan control recognizes the critical temperature"
        );
        let watched = readable_temps(&c);
        assert!(
            detect_unsafe(&c, &watched).is_some(),
            "detection must also recognize the critical temperature"
        );
    }
    #[test]
    fn review_main_journal_success_clears_a_failed_duplicate_detection_record() {
        let b = fans::tests::Board::new("review-journal-priority");
        let run = b.0.join("run");
        fs::create_dir_all(&run).unwrap();
        let output = fans::discover(&b.hwmon()).outputs[0].id.clone();
        common::atomic_json(
            &run.join(JOURNALS[0]),
            &json!({&output:{"enable":"5","pwm":"128"}}),
        )
        .unwrap();
        common::atomic_json(
            &run.join(JOURNALS[1]),
            &json!({&output:{"enable":"1","pwm":"255"}}),
        )
        .unwrap();
        let pwm = b.hwmon().join("hwmon1/pwm1");
        fs::remove_file(&pwm).unwrap();
        fs::create_dir(&pwm).unwrap();
        let (restored, left) = restore_journals(&b.hwmon(), &run);
        assert_eq!(restored, 1);
        assert_eq!(b.get("pwm1_enable"), "5");
        assert!(
            left.is_empty(),
            "firmware was restored, but stale manual record survives: {left:?}"
        );
    }
    #[test]
    fn review_corrupt_journal_is_reported_and_retained_for_diagnosis() {
        let b = fans::tests::Board::new("review-invalid-journal");
        let run = b.0.join("run");
        fs::create_dir_all(&run).unwrap();
        let path = run.join(JOURNALS[1]);
        fs::write(&path, b"{truncated").unwrap();
        let (_, left) = restore_journals(&b.hwmon(), &run);
        assert!(
            path.exists(),
            "unreadable recovery data was silently treated as empty and deleted; left={left:?}"
        );
    }
}

#[cfg(test)]
mod review_rgb_extra_tests {
    use super::*;
    #[test]
    fn review_restarted_openrgb_is_reconfigured_even_after_an_earlier_success() {
        let b = fans::tests::Board::new("review-rgb-restart");
        let config = b.0.join("config");
        fs::create_dir_all(&config).unwrap();
        let body = openrgb::tests::device_full(
            "Keyboard",
            "KB7731A",
            "HID: /dev/hidraw5",
            &[("Direct", 0)],
            2,
            false,
        );
        let (port, _) = openrgb::tests::fake_server(vec![body.clone()], Duration::ZERO);
        let mut lighting = Lighting::new(
            json!({"Keyboard · Desk strip · serial KB7731A":{"color":"#00ff00"}}),
            port,
            config,
        );
        lighting.apply(None).unwrap();
        lighting.pending = false;
        let (port2, seen) = openrgb::tests::fake_server(vec![body], Duration::ZERO);
        lighting.openrgb = port2;
        lighting.devices = None;
        let status = lighting.status();
        assert_eq!(status["devices"][0]["chosen"]["color"], "#00ff00");
        assert!(
            lighting.pending,
            "fresh server's actual colour is #ff0080, but no retry is scheduled; packets={:?}",
            seen.lock().unwrap()
        );
    }
}

#[cfg(test)]
mod held_words_tests {
    use super::*;
    #[test]
    fn the_job_holding_the_operation_lock_is_named() {
        for (unit, words) in [
            ("nekoserver-add@immich.service", "An app is being added"),
            (
                "nekoserver-add@nextcloud:remove-together.service",
                "An app is being removed",
            ),
            (
                "nekoserver-media-folders.service",
                "A change from the Media folders page",
            ),
            (
                "nekoserver-media-overflow.service",
                "A change from the Media folders page",
            ),
            (
                "nekoserver-upgrade@v2.0.0.service",
                "NekoServer is upgrading",
            ),
            (
                "nekoserver-upgrade-resume.service",
                "NekoServer is upgrading",
            ),
            ("nekoserver-restore.service", "A restore from a backup"),
            (
                "nekoserver-storage.service nekoserver-restore.service",
                "A change to your drives",
            ),
            ("", "A change to your drives"),
        ] {
            let listed = format!("  {unit} loaded active running NekoServer\n");
            assert!(held_words(&listed).contains(words), "{unit}");
        }
    }
}

#[cfg(test)]
mod review_tests {
    use super::*;
    /// While the service waits at stop for an app restart to finish, fan control goes on.
    #[test]
    fn fans_keep_being_controlled_while_an_app_restart_finishes() {
        let left = std::cell::Cell::new(3);
        let mut steps = 0;
        wait_while(
            || {
                left.set(left.get() - 1);
                left.get() >= 0
            },
            Duration::from_secs(5),
            Duration::from_millis(1),
            || steps += 1,
        );
        assert_eq!(steps, 3);
    }
    /// A panic while holding the fans must not stop fan control for good.
    #[test]
    fn a_poisoned_fan_lock_is_recovered() {
        let board = fans::tests::Board::new("poisoned");
        let config = board.0.join("config");
        let run_dir = board.0.join("run");
        fs::create_dir_all(&config).unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let controller = Controller::new(fans::discover(&board.hwmon()), BTreeMap::new());
        let s = Service::new(
            Fans::new(controller, config.clone(), run_dir),
            Lighting::new(json!({}), openrgb::tests::nowhere(), config),
            Gate::new(None),
            false,
        );
        let poisoner = s.clone();
        let _ = thread::spawn(move || {
            let _held = poisoner.fans.lock().unwrap();
            panic!("a request thread fails");
        })
        .join();
        assert!(s.fans.is_poisoned());
        let mut rediscovered = Instant::now();
        fan_step(&s, &board.hwmon(), &mut rediscovered);
        assert!(answer(&s, &json!({"op": "status", "local": true}))["ok"] == true);
    }
}
