//! Noticing that a login password was changed.
//!
//! Linux tells no other program when a password changes. So when a login password becomes a
//! lock, NekoServer saves a keyed fingerprint (HMAC-SHA256, with a random key of its own) of
//! that account's line in `/etc/shadow`, and compares it every night. Neither the line nor
//! the name is in the fingerprint, and without the key nobody can test a guess against it.
use crate::common::{self, Error, Result};
use sha2::{Digest, Sha256};
use std::path::Path;

/// SHA-256 works on blocks of this many bytes, and HMAC pads its key to one.
const BLOCK: usize = 64;
const MOST_BYTES: usize = 4_000_000;

/// The fingerprint of `person`'s line in the file of logins; None when it has no such line.
pub fn fingerprint(key: &[u8], logins: &Path, person: &str) -> Result<Option<String>> {
    let text = common::bytes(logins, MOST_BYTES)
        .map_err(|e| e.reworded("NekoServer couldn't read this server's list of logins"))?;
    let line = text
        .split(|b| *b == b'\n')
        .find(|line| line.split(|b| *b == b':').next() == Some(person.as_bytes()));
    Ok(line.map(|line| hex(&hmac(key, line))))
}

/// A name that can stand in the list of logins.
pub fn valid_person(name: &str) -> Result<()> {
    if name.is_empty() || name.len() > 256 || name.contains([':', '\n', '\r', '\0']) {
        return Err(Error::new("This is not the name of a login on this server"));
    }
    Ok(())
}

/// HMAC-SHA256 (RFC 2104), checked below against the published examples of RFC 4231.
fn hmac(key: &[u8], message: &[u8]) -> [u8; 32] {
    let mut block = [0u8; BLOCK];
    if key.len() > BLOCK {
        block[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let padded = |with: u8| block.map(|b| b ^ with);
    let inner = Sha256::new()
        .chain_update(padded(0x36))
        .chain_update(message)
        .finalize();
    Sha256::new()
        .chain_update(padded(0x5c))
        .chain_update(inner)
        .finalize()
        .into()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hmac_gives_the_published_answers() {
        let cases: [(&[u8], &[u8], &str); 3] = [
            (
                &[0x0b; 20],
                b"Hi There",
                "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7",
            ),
            (
                b"Jefe",
                b"what do ya want for nothing?",
                "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843",
            ),
            (
                &[0xaa; 131],
                b"Test Using Larger Than Block-Size Key - Hash Key First",
                "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54",
            ),
        ];
        for (key, message, wanted) in cases {
            assert_eq!(hex(&hmac(key, message)), wanted);
        }
    }

    #[test]
    fn a_changed_line_is_noticed_and_nothing_of_it_is_in_the_fingerprint() {
        let folder = crate::testkit::temp_dir().join(format!("neko-logins-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let logins = folder.join("shadow");
        let write = |hash: &str| {
            std::fs::write(
                &logins,
                format!("root:*:1::::::\nlid:$6$other:1::::::\nlidor:{hash}:20000::::::\n"),
            )
            .unwrap();
        };
        let print = |person: &str| fingerprint(b"a random key", &logins, person).unwrap();
        write("$6$salt$first");
        let first = print("lidor").unwrap();
        assert_eq!(print("lidor").unwrap(), first);
        assert!(!first.contains("lidor") && !first.contains("first") && first.len() == 64);
        assert_ne!(print("lid").unwrap(), first);
        assert_eq!(print("lido"), None);
        write("$6$salt$second");
        assert_ne!(print("lidor").unwrap(), first);
        assert!(fingerprint(b"k", &folder.join("nowhere"), "lidor").is_err());
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn only_a_name_a_login_can_have_is_taken() {
        assert!(valid_person("lidor").is_ok() && valid_person("DOMAIN\\amy").is_ok());
        for bad in ["", "a:b", "a\nb"] {
            assert!(valid_person(bad).is_err());
        }
    }
}
