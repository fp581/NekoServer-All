//! Downloads through a VPN (DOWNLOAD-VPN.md). Switched on, qBittorrent runs inside the
//! network of gluetun, a VPN container beside it in qBittorrent's own Compose project
//! (compose/gluetun.yaml, modules/media.py): all of its traffic goes through the VPN,
//! and while the VPN is down gluetun's firewall lets none of it out (the kill switch).
//! Prowlarr's searches go through gluetun's HTTP proxy (download_vpn.py sets Prowlarr's
//! proxy). Every other app is left as it is.
//!
//! Here: the check of a VPN file a person gives (any provider's standard WireGuard or
//! OpenVPN file), keeping it root-only on the app SSD, the dashboard's switch, and the
//! reading the dashboard shows (whether the VPN is up, and the address it shows outside).
use crate::common::{self, Error, Result};
use crate::words::{filled, Technical};
use crate::Args;
use serde_json::{json, Value};
use std::{
    fs,
    io::{Read, Write},
    net::{IpAddr, SocketAddr, TcpStream},
    path::{Path, PathBuf},
    time::Duration,
};

/// One of the download VPN's facts (shared.json "download_vpn"), which setup reads too.
fn fact(key: &str) -> &'static str {
    common::SHARED["download_vpn"][key].as_str().unwrap_or("")
}
fn number(key: &str) -> u64 {
    common::SHARED["download_vpn"][key].as_u64().unwrap_or(0)
}
/// Where the VPN file and its login are kept on the app SSD: root's only.
pub(crate) fn folder(data: &Path) -> PathBuf {
    data.join(fact("folder"))
}

/// Every file of the folder gluetun may be given (read-only): the Compose check allows
/// binds of these only (maintenance.rs, shared.json "compose" "vpn").
pub(crate) fn files(data: &Path) -> Vec<PathBuf> {
    ["control", "wireguard", "openvpn", "user", "password"]
        .into_iter()
        .map(|key| folder(data).join(fact(key)))
        .collect()
}

/// The files the encrypted list of app passwords takes along (maintenance.rs
/// sealed_members), as paths in `data`: the VPN file, its login and the dashboard's switch.
/// Named one by one, so nothing else in the folder travels; a link is never followed.
pub(crate) fn sealed_files(data: &Path) -> Vec<String> {
    ["wireguard", "openvpn", "user", "password", "choice"]
        .into_iter()
        .map(|key| format!("{}/{}", fact("folder"), fact(key)))
        .filter(|name| fs::symlink_metadata(data.join(name)).is_ok_and(|m| m.is_file()))
        .collect()
}

/// The two kinds of file a VPN provider gives.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
    WireGuard,
    OpenVpn,
}
impl Kind {
    /// The name the file is kept under (and gluetun's Compose file binds).
    fn file(self) -> &'static str {
        match self {
            Kind::WireGuard => fact("wireguard"),
            Kind::OpenVpn => fact("openvpn"),
        }
    }
    pub(crate) fn name(self) -> &'static str {
        match self {
            Kind::WireGuard => "wireguard",
            Kind::OpenVpn => "openvpn",
        }
    }
}
/// A VPN file that passed the check: its kind, and whether it asks for a username and
/// password (an OpenVPN file with `auth-user-pass`).
#[derive(Debug, PartialEq, Eq)]
pub(crate) struct Checked {
    pub kind: Kind,
    pub needs_login: bool,
}

const NOT_A_VPN_FILE: &str = "NekoServer can't use this file as a VPN file. On your VPN provider's site, download a WireGuard file (.conf) or an OpenVPN file (.ovpn) for one server. Then add that file here.";

/// Whether `text` is a VPN file gluetun can use as it is, and its kind; why not, in words
/// a person can act on, otherwise.
pub(crate) fn check(text: &str) -> std::result::Result<Checked, String> {
    if text.len() as u64 > number("max_file_bytes") {
        return Err("This file is too big to be a VPN file. A VPN file is under 32 KB. On your VPN provider's site, download a WireGuard file (.conf) or an OpenVPN file (.ovpn) for one server. Then add that file here.".into());
    }
    if text.contains('\0') || text.trim().is_empty() {
        return Err(NOT_A_VPN_FILE.into());
    }
    if text
        .lines()
        .any(|l| l.trim().eq_ignore_ascii_case("[interface]"))
    {
        wireguard(text)
    } else {
        openvpn(text)
    }
}

/// The name of a server where gluetun needs its address: gluetun never looks a name up
/// before the VPN is up, so nothing leaks out of the tunnel (its own documentation).
fn named_server(name: &str, setting: &str) -> String {
    filled(
        "This file gives its server by name ({server}), but the VPN needs the server's IP address. On your VPN provider's site, choose the file with IP addresses if there is one. Or replace the name after \"{setting}\" with the server's IP address, which your provider lists.",
        &[
            ("server", &Technical(name.chars().take(80).collect::<String>())),
            ("setting", &setting),
        ],
    )
}

/// A WireGuard file (wg-quick's own format): one [Interface] with its private key and
/// address, one [Peer] (the server) with its public key and its address and port.
fn wireguard(text: &str) -> std::result::Result<Checked, String> {
    let (mut section, mut interfaces, mut peers) = (String::new(), 0, 0);
    let mut settings: Vec<(String, String, String)> = vec![];
    for raw in text.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        if let Some(name) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            section = name.trim().to_ascii_lowercase();
            match section.as_str() {
                "interface" => interfaces += 1,
                "peer" => peers += 1,
                _ => return Err(NOT_A_VPN_FILE.into()),
            }
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            return Err(NOT_A_VPN_FILE.into());
        };
        settings.push((
            section.clone(),
            key.trim().to_ascii_lowercase(),
            value.trim().to_string(),
        ));
    }
    if interfaces != 1 || peers != 1 {
        return Err("This WireGuard file has more than one server in it, or none. Download the file of one server from your VPN provider.".into());
    }
    let setting = |section: &str, key: &str| {
        settings
            .iter()
            .find(|(s, k, v)| s == section && k == key && !v.is_empty())
            .map(|(_, _, v)| v.as_str())
    };
    for (section, key, said) in [
        ("interface", "privatekey", "PrivateKey"),
        ("interface", "address", "Address"),
        ("peer", "publickey", "PublicKey"),
        ("peer", "endpoint", "Endpoint"),
    ] {
        if setting(section, key).is_none() {
            return Err(filled(
                "This WireGuard file is not complete: {setting} is missing. Download it again from your VPN provider.",
                &[("setting", &Technical(&said))],
            ));
        }
    }
    let endpoint = setting("peer", "endpoint").unwrap_or("");
    if endpoint.parse::<SocketAddr>().is_err() {
        let name = endpoint.rsplit_once(':').map_or(endpoint, |(host, _)| host);
        return Err(named_server(name, "Endpoint ="));
    }
    Ok(Checked {
        kind: Kind::WireGuard,
        needs_login: false,
    })
}

/// OpenVPN settings that run a program or a script, or reach the outside some other way:
/// a provider's plain file has none, and gluetun is given no such thing to run.
const RUNS: [&str; 20] = [
    "up",
    "down",
    "route-up",
    "route-pre-down",
    "ipchange",
    "learn-address",
    "client-connect",
    "client-disconnect",
    "tls-verify",
    "auth-user-pass-verify",
    "plugin",
    "script-security",
    "config",
    "cd",
    "chroot",
    "management",
    "status",
    "log",
    "log-append",
    "writepid",
];
/// OpenVPN settings that name another file, unless their contents are inside this one
/// (an `<ca>...</ca>` block, or `[inline]`): only this one file is kept.
const READS_A_FILE: [&str; 12] = [
    "ca",
    "cert",
    "key",
    "tls-auth",
    "tls-crypt",
    "tls-crypt-v2",
    "pkcs12",
    "crl-verify",
    "extra-certs",
    "secret",
    "dh",
    "askpass",
];

/// An OpenVPN file: its first server (`remote`) by address, everything it needs inside
/// it, and nothing that runs a program.
fn openvpn(text: &str) -> std::result::Result<Checked, String> {
    let (mut block, mut remote, mut needs_login, mut client) = (None::<String>, None, false, false);
    for raw in text.lines() {
        let line = raw.trim();
        if let Some(tag) = &block {
            if line.eq_ignore_ascii_case(&format!("</{tag}>")) {
                block = None;
            }
            continue;
        }
        if line.is_empty() || line.starts_with('#') || line.starts_with(';') {
            continue;
        }
        if let Some(tag) = line.strip_prefix('<').and_then(|l| l.strip_suffix('>')) {
            block = Some(tag.to_ascii_lowercase());
            continue;
        }
        let mut words = line.split_whitespace();
        let directive = words.next().unwrap_or("").to_ascii_lowercase();
        let first = words.next();
        if RUNS.contains(&directive.as_str()) {
            return Err(filled(
                "This OpenVPN file asks to run a program or write a file ({directive}), and NekoServer doesn't allow that. Download the plain file for one server from your VPN provider.",
                &[("directive", &Technical(&directive))],
            ));
        }
        if READS_A_FILE.contains(&directive.as_str()) && first.is_some_and(|f| f != "[inline]") {
            return Err(filled(
                "This OpenVPN file needs another file next to it ({file}). From your VPN provider, download the single .ovpn file that has everything inside it.",
                &[("file", &Technical(first.unwrap_or("").chars().take(80).collect::<String>()))],
            ));
        }
        match directive.as_str() {
            "remote" if remote.is_none() => remote = first.map(str::to_string),
            "auth-user-pass" => needs_login = true,
            "client" | "tls-client" | "pull" => client = true,
            _ => {}
        }
    }
    if block.is_some() {
        return Err("This OpenVPN file is not complete: a block in it never ends. Download it again from your VPN provider.".into());
    }
    let Some(remote) = remote else {
        return Err(NOT_A_VPN_FILE.into());
    };
    if !client {
        return Err(NOT_A_VPN_FILE.into());
    }
    if remote.parse::<IpAddr>().is_err() {
        return Err(named_server(&remote, "remote"));
    }
    Ok(Checked {
        kind: Kind::OpenVpn,
        needs_login,
    })
}

/// A username or password as a provider gives them: one line of printable characters.
fn login_part(value: &str) -> bool {
    !value.is_empty() && value.len() <= 256 && !value.chars().any(char::is_control)
}

/// What gluetun's control server lets the dashboard ask: whether the VPN runs and the
/// address it shows outside, and nothing else (every other route stays closed; the server
/// is published on this PC only).
const CONTROL: &str = "# NekoServer's dashboard asks only these (download_vpn.rs).\n[[roles]]\nname = \"nekoserver-dashboard\"\nroutes = [\"GET /v1/publicip/ip\", \"GET /v1/vpn/status\"]\nauth = \"none\"\n";

/// The VPN file kept for gluetun, with its login when it needs one (`login`: the username
/// and password; None keeps the ones kept before), replacing the file kept before. A file
/// of the other kind stays until download_vpn.py apply has set qBittorrent up with the
/// new one: gluetun's project binds it until then. The file is checked first; nothing is
/// changed when it is refused.
pub(crate) fn keep(
    data: &Path,
    text: &str,
    login: Option<(&str, &str)>,
) -> std::result::Result<Kind, String> {
    let checked = check(text)?;
    let dir = folder(data);
    let user = dir.join(fact("user"));
    let password = dir.join(fact("password"));
    if let Some((u, p)) = login {
        if !login_part(u) || !login_part(p) {
            return Err(
                "The username and the password must each be one line of at most 256 characters."
                    .into(),
            );
        }
    }
    let kept_login = user.is_file() && password.is_file();
    if checked.kind == Kind::OpenVpn && checked.needs_login && login.is_none() && !kept_login {
        return Err("This OpenVPN file needs the username and password your VPN provider gives you for it. Enter them too.".into());
    }
    let written = (|| -> Result<()> {
        common::directory(&dir, 0o700)?;
        fs::set_permissions(&dir, std::os::unix::fs::PermissionsExt::from_mode(0o700))?;
        common::atomic(&dir.join(checked.kind.file()), text.as_bytes(), 0o600)?;
        if let (Kind::OpenVpn, Some((u, p))) = (checked.kind, login) {
            common::atomic(&user, u.as_bytes(), 0o600)?;
            common::atomic(&password, p.as_bytes(), 0o600)?;
        }
        common::atomic(&dir.join(fact("control")), CONTROL.as_bytes(), 0o600)
    })();
    written.map_err(|e| {
        filled(
            "NekoServer couldn't save the VPN file on the apps drive: {error}. Nothing else was changed.",
            &[("error", &e)],
        )
    })?;
    Ok(checked.kind)
}

/// The kind of VPN file kept, if one is.
pub(crate) fn kept(data: &Path) -> Option<Kind> {
    let dir = folder(data);
    // Both kinds are there only while the newer one waits to be set up (keep): it is the one.
    [Kind::WireGuard, Kind::OpenVpn]
        .into_iter()
        .filter_map(|k| {
            let meta = fs::symlink_metadata(dir.join(k.file())).ok()?;
            meta.file_type()
                .is_file()
                .then(|| (meta.modified().ok(), k))
        })
        .max_by_key(|(when, _)| *when)
        .map(|(_, k)| k)
}

/// The dashboard's switch, kept beside the file: it wins over "download_vpn" under
/// "media" in the settings (setup reads it too), as the release channel's does.
pub(crate) fn choose(data: &Path, on: bool, now: f64) -> Result<()> {
    common::directory(&folder(data), 0o700)?;
    common::atomic_json(
        &folder(data).join(fact("choice")),
        &json!({"format": "neko-download-vpn-choice-v1", "on": on, "chosen_at": now}),
    )
}

/// `nekoserver-runtime download-vpn --config <settings> --file <VPN file> [--login <file>]`:
/// setup's question, checked and kept with the same rules as the dashboard's. `--login`
/// names a file of two lines, the username and the password.
pub fn keep_command(a: &Args) -> Result<()> {
    common::require_root()?;
    let config = a.path("config")?;
    let cfg = common::json(&config, 2_000_000);
    let data = common::mount_path(cfg["data_mount"].as_str().unwrap_or(""))?;
    crate::backup::guard_data(&config, &data)?;
    let file = a.path("file")?;
    let text = String::from_utf8(common::bytes(&file, number("max_file_bytes") as usize)?)
        .map_err(|_| Error::new(NOT_A_VPN_FILE))?;
    let login = match a.0.get("login") {
        Some(path) => {
            let both = String::from_utf8(common::bytes(Path::new(path), 1024)?)
                .map_err(|_| Error::new("NekoServer couldn't read the username and password"))?;
            let mut lines = both.lines();
            Some((
                lines.next().unwrap_or("").to_string(),
                lines.next().unwrap_or("").to_string(),
            ))
        }
        None => None,
    };
    let kind = keep(
        &data,
        &text,
        login.as_ref().map(|(u, p)| (u.as_str(), p.as_str())),
    )
    .map_err(|why| Error::new(&why))?;
    println!("{}", kind.name());
    Ok(())
}

/// Whether downloads through a VPN is switched on now: the dashboard's switch, else what
/// the last set-up was asked for; None before either was ever written.
pub(crate) fn wanted(data: &Path) -> Option<bool> {
    let choice = common::json(&folder(data).join(fact("choice")), 4_000);
    choice["on"]
        .as_bool()
        .or_else(|| common::json(&data.join(fact("report")), 64_000)["wanted"].as_bool())
}
/// The dashboard's card: whether the VPN is wanted and set up, whether it is up and the
/// address it shows outside. None where qBittorrent is not one of the apps; `data` is the
/// app SSD while it is mounted.
pub(crate) fn reading(cfg: &Value, data: Option<&Path>) -> Option<Value> {
    if !common::media_services(cfg).contains(&"qbittorrent") {
        return None;
    }
    let Some(data) = data else {
        return Some(json!({"state": "unknown"}));
    };
    let report = common::json(&data.join(fact("report")), 64_000);
    let choice = common::json(&folder(data).join(fact("choice")), 4_000);
    let on = report["on"] == true;
    let (state, address) = if on {
        let state = gluetun_state();
        let address = (state == "up")
            .then(|| outside_address(number("control_port") as u16))
            .flatten();
        (state, address)
    } else {
        ("off", None)
    };
    let wanted = wanted(data).unwrap_or(false);
    // A change asked for on the dashboard that is not set up yet.
    let changing =
        choice["chosen_at"].as_f64().unwrap_or(0.0) > report["applied_at"].as_f64().unwrap_or(0.0);
    // Set up, and still not as it is switched, or Prowlarr's proxy not changed with it, or
    // a new file of the same kind that waited while the VPN is on (download_vpn.py
    // change_waits): the change did not take effect (the report's message says why).
    // A VPN switched on with no file kept is said apart.
    let waited = on && unchanged(&report);
    let not_applied = !changing
        && ((wanted != on && (on || kept(data).is_some()))
            || report["prowlarr_pending"] == true
            || waited);
    Some(json!({
        "on": on,
        "wanted": wanted,
        "not_applied": not_applied,
        "file": kept(data).map(Kind::name),
        "state": state,
        "address": address,
        "changing": changing,
        "streaming": report["streaming"] == true,
        "message": common::sanitize(report["message"].as_str().unwrap_or("")),
    }))
}
/// The change asked for was not set up (the report's `unchanged`, download_vpn.py), so a
/// VPN file kept with it is not used; for a report written by 2.0.0-rc.13 or earlier,
/// with no such field, its message's first words (OLD_NOTHING_CHANGED).
fn unchanged(report: &Value) -> bool {
    match report["unchanged"].as_bool() {
        Some(unchanged) => unchanged,
        None => report["message"]
            .as_str()
            .is_some_and(|m| m.starts_with(OLD_NOTHING_CHANGED)),
    }
}
/// How a report written by 2.0.0-rc.13 or earlier, with no `unchanged` field, begins its
/// message when the change was not set up. Never shown, never reworded.
const OLD_NOTHING_CHANGED: &str = "Nothing was changed";
/// The VPN container as Docker sees it: "up" (running, its own health check passes: the
/// tunnel works), "starting", "down", or "no_answer" when Docker does not answer.
fn gluetun_state() -> &'static str {
    let (code, out) = common::probe(
        &[
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "ps",
            "-a",
            "--filter",
            "label=com.docker.compose.project=neko-qbittorrent",
            "--filter",
            "label=com.docker.compose.service=gluetun",
            // The format prints every field, so without this Docker adds up the container's files.
            "--size=false",
            "--format",
            "{{json .}}",
        ],
        15,
    );
    if code != 0 {
        return "no_answer";
    }
    let rows: Vec<Value> = out
        .lines()
        .filter_map(|l| serde_json::from_str(l).ok())
        .collect();
    match rows.as_slice() {
        [one] => state_of(
            one["State"].as_str().unwrap_or(""),
            one["Status"].as_str().unwrap_or(""),
        ),
        _ => "down",
    }
}
/// The state from `docker ps`'s State and Status ("Up 3 minutes (healthy)").
fn state_of(state: &str, status: &str) -> &'static str {
    match state {
        "running" if status.contains("(healthy)") => "up",
        "running" if status.contains("(health: starting)") => "starting",
        _ => "down",
    }
}
/// The address the VPN shows outside, from gluetun's control server on this PC; None
/// when it does not answer, or answers something else.
fn outside_address(port: u16) -> Option<String> {
    let limit = Duration::from_secs(2);
    let at = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&at, limit).ok()?;
    stream.set_read_timeout(Some(limit)).ok()?;
    stream.set_write_timeout(Some(limit)).ok()?;
    let request = format!(
        "GET /v1/publicip/ip HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut answer = String::new();
    stream.take(16_000).read_to_string(&mut answer).ok()?;
    public_ip(&answer)
}
/// The address in the control server's answer: `{"public_ip":"58.98.64.104"}` after a
/// 200 head.
fn public_ip(answer: &str) -> Option<String> {
    let (head, body) = answer.split_once("\r\n\r\n")?;
    if head.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    let value: Value = serde_json::from_str(body.trim()).ok()?;
    let ip = value["public_ip"].as_str()?.parse::<IpAddr>().ok()?;
    Some(ip.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    const WIREGUARD: &str = "[Interface]\n# Key for my-laptop\nPrivateKey = cGFzc3dvcmRwYXNzd29yZHBhc3N3b3JkcGFzc3dvcmQ=\nAddress = 10.2.0.2/32\nDNS = 10.2.0.1\n\n[Peer]\nPublicKey = c2VydmVyc2VydmVyc2VydmVyc2VydmVyc2VydmVyMTI=\nAllowedIPs = 0.0.0.0/0\nEndpoint = 185.159.157.1:51820\n";
    const OPENVPN: &str = "client\ndev tun\nproto udp\nremote 185.159.157.1 1194\nremote 185.159.157.2 1194\nauth-user-pass\nkey-direction 1\n<ca>\n-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n</ca>\n<tls-auth>\nabc\n</tls-auth>\n";

    #[test]
    fn a_providers_wireguard_and_openvpn_files_are_taken() {
        assert_eq!(
            check(WIREGUARD),
            Ok(Checked {
                kind: Kind::WireGuard,
                needs_login: false
            })
        );
        assert_eq!(
            check(OPENVPN),
            Ok(Checked {
                kind: Kind::OpenVpn,
                needs_login: true
            })
        );
        // Without auth-user-pass (a certificate of its own): no login needed.
        let no_login = OPENVPN.replace("auth-user-pass\n", "");
        assert!(!check(&no_login).unwrap().needs_login);
        // An IPv6 server is an address too.
        let six = WIREGUARD.replace("185.159.157.1:51820", "[2a07:b944::2:1]:51820");
        assert_eq!(check(&six).unwrap().kind, Kind::WireGuard);
    }

    #[test]
    fn a_server_named_by_its_name_is_refused_with_how_to_fix_it() {
        let named = WIREGUARD.replace("185.159.157.1", "nl-free-1.protonvpn.net");
        let why = check(&named).unwrap_err();
        assert!(
            why.contains("nl-free-1.protonvpn.net") && why.contains("Endpoint ="),
            "{why}"
        );
        let named = OPENVPN.replace("remote 185.159.157.1", "remote nl.example-vpn.com");
        let why = check(&named).unwrap_err();
        assert!(
            why.contains("nl.example-vpn.com") && why.contains("\"remote\""),
            "{why}"
        );
    }

    #[test]
    fn a_file_that_runs_a_program_or_needs_another_file_is_refused() {
        for added in [
            "up /etc/openvpn/update-resolv-conf",
            "script-security 2",
            "plugin /usr/lib/x.so",
        ] {
            let text = OPENVPN.replace("dev tun\n", &format!("dev tun\n{added}\n"));
            assert!(
                check(&text).unwrap_err().contains("run a program"),
                "{added}"
            );
        }
        let text = OPENVPN.replace("key-direction 1\n", "ca ca.crt\n");
        assert!(check(&text).unwrap_err().contains("ca.crt"));
        // `[inline]` and a setting inside a block are no file of their own.
        let text = OPENVPN.replace("key-direction 1\n", "tls-auth [inline] 1\n");
        assert!(check(&text).is_ok());
    }

    #[test]
    fn anything_else_is_refused_in_plain_words() {
        for text in [
            "",
            "hello",
            "\0",
            "[Interface]\nPrivateKey = x\n",
            &WIREGUARD.replace("[Peer]", "[Peer]\n[Peer]"),
            &OPENVPN.replace("client\n", ""),
            &OPENVPN.replace("</tls-auth>\n", ""),
        ] {
            assert!(check(text).is_err(), "{text:?}");
        }
        assert!(check(&"#".repeat(40_000)).unwrap_err().contains("too big"));
        let short = WIREGUARD.replace("Address = 10.2.0.2/32\n", "");
        assert!(check(&short).unwrap_err().contains("Address is missing"));
    }

    #[test]
    fn the_file_is_kept_root_only_with_its_login_and_the_newer_kind_counts() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = crate::testkit::temp_dir().join(format!("neko-vpn-keep-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        // An OpenVPN file that asks for a login is refused without one.
        assert!(keep(&tmp, OPENVPN, None).unwrap_err().contains("username"));
        assert_eq!(kept(&tmp), None);
        assert!(keep(&tmp, OPENVPN, Some(("user\nx", "p"))).is_err());
        assert_eq!(
            keep(&tmp, OPENVPN, Some(("me", "secret"))),
            Ok(Kind::OpenVpn)
        );
        let dir = folder(&tmp);
        let mode = |p: &Path| fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(&dir), 0o700);
        for name in [
            "custom.ovpn",
            "openvpn_user",
            "openvpn_password",
            "control.toml",
        ] {
            assert_eq!(mode(&dir.join(name)), 0o600, "{name}");
        }
        assert_eq!(
            fs::read_to_string(dir.join("openvpn_password")).unwrap(),
            "secret"
        );
        // Replaced by an OpenVPN file again: the login kept before is used.
        assert_eq!(keep(&tmp, OPENVPN, None), Ok(Kind::OpenVpn));
        // Replaced by a WireGuard file: the OpenVPN file and its login stay until apply has
        // set qBittorrent up without them (gluetun binds them until then); the newer counts.
        let hour_ago = std::time::SystemTime::now() - std::time::Duration::from_secs(3600);
        fs::File::options()
            .write(true)
            .open(dir.join("custom.ovpn"))
            .unwrap()
            .set_modified(hour_ago)
            .unwrap();
        assert_eq!(keep(&tmp, WIREGUARD, None), Ok(Kind::WireGuard));
        assert_eq!(kept(&tmp), Some(Kind::WireGuard));
        for stays in ["custom.ovpn", "openvpn_user", "openvpn_password"] {
            assert!(dir.join(stays).exists(), "{stays}");
        }
        let control = fs::read_to_string(dir.join("control.toml")).unwrap();
        assert!(control.contains("routes = [\"GET /v1/publicip/ip\", \"GET /v1/vpn/status\"]"));
        // A refused file changes nothing.
        assert!(keep(&tmp, "hello", None).is_err());
        assert_eq!(kept(&tmp), Some(Kind::WireGuard));
        // The other way round: an OpenVPN file newer than the WireGuard one is the one used.
        fs::File::options()
            .write(true)
            .open(dir.join(Kind::WireGuard.file()))
            .unwrap()
            .set_modified(hour_ago)
            .unwrap();
        assert_eq!(keep(&tmp, OPENVPN, None), Ok(Kind::OpenVpn));
        assert_eq!(kept(&tmp), Some(Kind::OpenVpn));
        fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    fn the_card_reads_what_was_set_up_and_the_dashboards_newer_choice() {
        let tmp = crate::testkit::temp_dir().join(format!("neko-vpn-card-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(tmp.join("reports")).unwrap();
        let cfg = json!({"media": {"services": ["qbittorrent"]}});
        // No qBittorrent: no card at all.
        assert!(reading(&json!({"media": {"services": ["jellyfin"]}}), Some(&tmp)).is_none());
        // The SSD away: not known.
        assert_eq!(reading(&cfg, None).unwrap()["state"], "unknown");
        // Never switched on.
        let card = reading(&cfg, Some(&tmp)).unwrap();
        assert_eq!(
            (
                card["state"].as_str(),
                card["wanted"].as_bool(),
                card["changing"].as_bool()
            ),
            (Some("off"), Some(false), Some(false))
        );
        // Switched on on the dashboard, not set up yet.
        choose(&tmp, true, 100.0).unwrap();
        let report = json!({"on": false, "wanted": false, "applied_at": 50.0, "streaming": true, "message": "x"});
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        let card = reading(&cfg, Some(&tmp)).unwrap();
        assert_eq!(card["wanted"], true);
        assert_eq!(card["changing"], true);
        assert_eq!(card["streaming"], true);
        assert_eq!(card["file"], Value::Null);
        // Still changing, so not said as not applied.
        assert_eq!(card["not_applied"], false);
        // Set up after the switch, and still off: not applied. With no file kept that is
        // the card's "No file" instead.
        let report = json!({"on": false, "wanted": true, "applied_at": 150.0,
            "message": "Nothing was changed yet: a backup was still running"});
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        assert_eq!(reading(&cfg, Some(&tmp)).unwrap()["not_applied"], false);
        fs::write(folder(&tmp).join(Kind::WireGuard.file()), "[Interface]\n").unwrap();
        let card = reading(&cfg, Some(&tmp)).unwrap();
        assert_eq!(
            (card["changing"].as_bool(), card["not_applied"].as_bool()),
            (Some(false), Some(true))
        );
        // Set up as switched: applied.
        let report = json!({"on": false, "wanted": false, "applied_at": 250.0});
        choose(&tmp, false, 200.0).unwrap();
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        assert_eq!(reading(&cfg, Some(&tmp)).unwrap()["not_applied"], false);
        // Set up as switched, but Prowlarr's proxy could not be changed: not applied.
        let report =
            json!({"on": false, "wanted": false, "applied_at": 250.0, "prowlarr_pending": true});
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        assert_eq!(reading(&cfg, Some(&tmp)).unwrap()["not_applied"], true);
        // On as switched, but a new file of the same kind waited for a backup: not applied.
        // Said by the report's `unchanged`, whatever its words.
        let report = json!({"on": true, "wanted": true, "applied_at": 250.0,
            "unchanged": true, "message": "Reworded"});
        choose(&tmp, true, 200.0).unwrap();
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        assert_eq!(reading(&cfg, Some(&tmp)).unwrap()["not_applied"], true);
        let report = json!({"on": true, "wanted": true, "applied_at": 250.0,
            "unchanged": false, "message": "Nothing was changed yet: a backup was still running"});
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        assert_eq!(reading(&cfg, Some(&tmp)).unwrap()["not_applied"], false);
        // A report as 2.0.0-rc.13 wrote it, without `unchanged`: read by its words.
        let report = json!({"on": true, "wanted": true, "applied_at": 250.0,
            "message": "Nothing was changed yet: a backup was still running"});
        fs::write(tmp.join("reports/download-vpn.json"), report.to_string()).unwrap();
        assert_eq!(reading(&cfg, Some(&tmp)).unwrap()["not_applied"], true);
        fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    fn the_containers_health_says_whether_the_vpn_is_up() {
        assert_eq!(state_of("running", "Up 3 minutes (healthy)"), "up");
        assert_eq!(
            state_of("running", "Up 3 seconds (health: starting)"),
            "starting"
        );
        assert_eq!(state_of("running", "Up 9 minutes (unhealthy)"), "down");
        assert_eq!(state_of("exited", "Exited (1) 2 minutes ago"), "down");
        assert_eq!(
            state_of("restarting", "Restarting (1) 5 seconds ago"),
            "down"
        );
    }

    #[test]
    fn the_outside_address_is_read_from_the_control_servers_answer() {
        let ok = "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{\"public_ip\":\"58.98.64.104\"}\n";
        assert_eq!(public_ip(ok).as_deref(), Some("58.98.64.104"));
        assert_eq!(public_ip("HTTP/1.0 401 Unauthorized\r\n\r\n{}"), None);
        assert_eq!(
            public_ip("HTTP/1.0 200 OK\r\n\r\n{\"public_ip\":\"<b>\"}"),
            None
        );
        assert_eq!(
            public_ip("HTTP/1.0 200 OK\r\n\r\n{\"public_ip\":\"\"}"),
            None
        );
    }
}
