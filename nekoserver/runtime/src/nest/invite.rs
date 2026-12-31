//! The invite a host gives a family member, which is also their Recovery Kit.
//!
//! One line of text: `NEST1-` and then the invite's JSON in URL-safe base64, so it can be
//! copied through any chat app or written on paper without breaking. It holds what the
//! family member's NekoServer needs to reach its slot and open its repository:
//!
//! - where the nest is: its Tailscale address and name, and the port of its backup service;
//! - the slot's username and password for the backup service;
//! - the repository key that encrypts the backups;
//! - the slot's size, and the host household's name, for the page.
//!
//! The host never keeps the password or the key in plain text: the backup service keeps
//! only a hash of the password, and the host's own maintenance key is a different one.
//! Whoever has the invite can read the backups, so it is shown once and then deleted
//! from the host; the family member keeps it (FAMILY-NEST.md, "The Recovery Kit").
use crate::common::{Error, Result};
use serde_json::{json, Value};
use std::io::Read;

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// URL-safe base64 without padding.
pub fn encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 4 / 3 + 3);
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        for i in 0..=chunk.len() {
            out.push(ALPHABET[((n >> (18 - 6 * i)) & 63) as usize] as char);
        }
    }
    out
}

/// The bytes of URL-safe base64 (padding and spaces ignored), or None.
pub fn decode(text: &str) -> Option<Vec<u8>> {
    let mut bits = 0u32;
    let mut count = 0;
    let mut out = Vec::with_capacity(text.len() * 3 / 4);
    for c in text
        .bytes()
        .filter(|c| !c.is_ascii_whitespace() && *c != b'=')
    {
        let value = ALPHABET.iter().position(|a| *a == c)? as u32;
        bits = (bits << 6) | value;
        count += 6;
        if count >= 8 {
            count -= 8;
            out.push((bits >> count) as u8);
            bits &= (1 << count) - 1;
        }
    }
    Some(out)
}

/// A random secret of `length` letters and digits, from the kernel's random source.
pub fn secret(length: usize) -> Result<String> {
    const LETTERS: &[u8] = b"abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    let mut source = std::fs::File::open("/dev/urandom")?;
    let mut out = String::with_capacity(length);
    let mut byte = [0u8; 1];
    while out.len() < length {
        source.read_exact(&mut byte)?;
        // Bytes above the largest multiple of the alphabet are skipped: no letter is
        // likelier than another.
        let limit = 256 - 256 % LETTERS.len();
        if usize::from(byte[0]) < limit {
            out.push(LETTERS[usize::from(byte[0]) % LETTERS.len()] as char);
        }
    }
    Ok(out)
}

/// What an invite holds.
#[derive(Debug, Clone, PartialEq)]
pub struct Invite {
    /// The nest's Tailscale IPv4 address.
    pub address: String,
    /// The nest's Tailscale name (MagicDNS), for the page.
    pub host_name: String,
    pub port: u16,
    /// The slot's username at the backup service; also its repository's folder.
    pub user: String,
    pub password: String,
    /// The repository key.
    pub key: String,
    pub quota_gb: u64,
    /// Who keeps the nest ("Grandma's house"), as the host wrote it.
    pub from: String,
}

/// A Tailscale IPv4 address: in 100.64.0.0/10, where Tailscale gives them out.
pub fn tailscale_ipv4(text: &str) -> bool {
    let parts: Vec<_> = text.split('.').map(str::parse::<u8>).collect();
    match parts.as_slice() {
        [Ok(100), Ok(b), Ok(_), Ok(_)]
            if text.split('.').all(|p| !p.is_empty() && p.len() <= 3) =>
        {
            (64..128).contains(b)
        }
        _ => false,
    }
}

/// A slot's username: `nest-` and letters or digits, which the backup service and a
/// folder name both take as they are.
pub fn valid_user(user: &str) -> bool {
    user.len() <= 40
        && user.strip_prefix("nest-").is_some_and(|rest| {
            !rest.is_empty()
                && rest
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
        })
}

fn plain(text: &str, longest: usize) -> String {
    text.chars()
        .filter(|c| !c.is_control())
        .take(longest)
        .collect::<String>()
        .trim()
        .to_string()
}

impl Invite {
    /// Whether `other` opens the same slot and repository: a new Tailscale address or a
    /// bigger slot is still the same pairing, with the same backups.
    pub fn same_slot(&self, other: &Invite) -> bool {
        (&self.user, &self.password, &self.key) == (&other.user, &other.password, &other.key)
    }

    pub fn to_text(&self) -> String {
        let body = json!({
            "v": 1, "address": self.address, "host_name": self.host_name, "port": self.port,
            "user": self.user, "password": self.password, "key": self.key,
            "quota_gb": self.quota_gb, "from": self.from,
        });
        format!(
            "{}{}",
            super::fact("invite_prefix"),
            encode(body.to_string().as_bytes())
        )
    }

    /// The invite in `text`, checked field by field; the error says what is wrong in
    /// words for the page.
    pub fn from_text(text: &str) -> Result<Invite> {
        let wrong = || {
            Error::new("This is not a Family Nest invite. Copy the whole line that the nest's owner sees on their dashboard. It starts with NEST1-")
        };
        let text = text.trim();
        let body = text
            .strip_prefix(super::fact("invite_prefix"))
            .ok_or_else(wrong)?;
        let bytes = decode(body).ok_or_else(wrong)?;
        let v: Value = serde_json::from_slice(&bytes).map_err(|_| wrong())?;
        if v["v"] != 1 {
            return Err(Error::new(
                "This invite comes from a newer version of NekoServer. Upgrade your server first, on the Updates page",
            ));
        }
        let field = |key: &str| v[key].as_str().unwrap_or("").to_string();
        let invite = Invite {
            address: field("address"),
            host_name: plain(&field("host_name"), 120),
            port: v["port"]
                .as_u64()
                .and_then(|p| u16::try_from(p).ok())
                .unwrap_or(0),
            user: field("user"),
            password: field("password"),
            key: field("key"),
            quota_gb: v["quota_gb"].as_u64().unwrap_or(0),
            from: plain(&field("from"), 60),
        };
        let fine = tailscale_ipv4(&invite.address)
            && invite.port > 0
            && valid_user(&invite.user)
            && invite.password.len() >= 20
            && invite.key.len() >= 20
            && invite.quota_gb > 0;
        if fine {
            Ok(invite)
        } else {
            Err(Error::new(
                "This invite is damaged or incomplete. Ask the nest's owner to make a new one",
            ))
        }
    }

    /// The repository address restic opens, with the login in it.
    pub fn repository(&self) -> String {
        format!(
            "rest:http://{}:{}@{}:{}/{}/",
            self.user, self.password, self.address, self.port, self.user
        )
    }

    pub fn to_value(&self) -> Value {
        json!({
            "address": self.address, "host_name": self.host_name, "port": self.port,
            "user": self.user, "password": self.password, "key": self.key,
            "quota_gb": self.quota_gb, "from": self.from,
        })
    }

    pub fn from_value(v: &Value) -> Option<Invite> {
        let s = |k: &str| v[k].as_str().map(str::to_string);
        Some(Invite {
            address: s("address")?,
            host_name: s("host_name").unwrap_or_default(),
            port: u16::try_from(v["port"].as_u64()?).ok()?,
            user: s("user")?,
            password: s("password")?,
            key: s("key")?,
            quota_gb: v["quota_gb"].as_u64().unwrap_or(0),
            from: s("from").unwrap_or_default(),
        })
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    pub(crate) fn sample() -> Invite {
        Invite {
            address: "100.101.102.103".into(),
            host_name: "grandma-nas.tail1234.ts.net".into(),
            port: 8765,
            user: "nest-k3x9q2".into(),
            password: "a".repeat(32),
            key: "b".repeat(40),
            quota_gb: 500,
            from: "Grandma's house".into(),
        }
    }

    #[test]
    fn base64_goes_there_and_back() {
        for text in [
            "",
            "f",
            "fo",
            "foo",
            "foob",
            "fooba",
            "foobar",
            "\u{1F431} nest",
        ] {
            assert_eq!(decode(&encode(text.as_bytes())).unwrap(), text.as_bytes());
        }
        assert_eq!(encode(b"foobar"), "Zm9vYmFy");
        assert_eq!(decode("Zm9v!"), None);
    }

    #[test]
    fn an_invite_survives_copying() {
        let text = sample().to_text();
        assert!(text.starts_with("NEST1-"));
        assert!(!text.contains(' ') && !text.contains('+') && !text.contains('/'));
        // Pasted with spaces and a line break around it, as chat apps do.
        assert_eq!(Invite::from_text(&format!("  {text}\n")).unwrap(), sample());
    }

    #[test]
    fn damaged_invites_are_refused_in_words() {
        assert!(Invite::from_text("hello")
            .unwrap_err()
            .to_string()
            .contains("NEST1-"));
        let mut bad = sample();
        bad.address = "192.168.1.4".into();
        assert!(Invite::from_text(&bad.to_text())
            .unwrap_err()
            .to_string()
            .contains("damaged"));
        let mut bad = sample();
        bad.user = "../etc".into();
        assert!(Invite::from_text(&bad.to_text()).is_err());
        let text = sample().to_text();
        assert!(Invite::from_text(&text[..text.len() - 10]).is_err());
    }

    #[test]
    fn secrets_are_long_and_different() {
        let a = secret(32).unwrap();
        let b = secret(32).unwrap();
        assert_eq!(a.len(), 32);
        assert_ne!(a, b);
        assert!(a.bytes().all(|c| c.is_ascii_alphanumeric()));
    }

    #[test]
    fn addresses_and_users_are_checked() {
        assert!(tailscale_ipv4("100.64.0.1") && tailscale_ipv4("100.127.255.254"));
        assert!(
            !tailscale_ipv4("100.128.0.1")
                && !tailscale_ipv4("10.0.0.1")
                && !tailscale_ipv4("100.64.0")
        );
        assert!(
            valid_user("nest-ab12")
                && !valid_user("nest-")
                && !valid_user("nest-AB")
                && !valid_user("root")
        );
        assert_eq!(
            sample().repository(),
            format!(
                "rest:http://nest-k3x9q2:{}@100.101.102.103:8765/nest-k3x9q2/",
                "a".repeat(32)
            )
        );
    }
}
