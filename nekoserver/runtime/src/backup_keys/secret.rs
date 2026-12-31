//! A password, a server key or a recovery key while NekoServer holds it.
//!
//! `Secret` cannot be printed: it has no `Display`, and its `Debug` says only that something
//! is there. The one way to the text is `expose`, so every place that uses it can be found by
//! that name: restic's environment and its standard input (restic.rs), and the server key's
//! own file. Nothing else may call it.
use crate::common::{Error, Result};
use crate::control::random_hex;
use std::fmt;

/// The longest password, in bytes: a terminal hands a program lines of up to 4,095, and what
/// locks a backup must also be typed at one, on a computer without NekoServer.
const LONGEST: usize = 4000;
/// The server key's length: 256 bits, written as 64 hex digits.
const SERVER_KEY_BYTES: usize = 32;

pub struct Secret(String);

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("<secret>")
    }
}

impl Secret {
    /// What a person typed, exactly as typed: spaces and accents included. How long a password
    /// must be is not decided here.
    pub fn typed(text: &str) -> Result<Secret> {
        if text.is_empty() {
            return Err(Error::new(
                "Type a password. An empty one can't lock a backup",
            ));
        }
        if text.contains(['\n', '\r', '\0']) {
            return Err(Error::new(
                "A password for the backups can't have a line break in it",
            ));
        }
        if text.len() > LONGEST {
            return Err(Error::new("This password is too long for the backups"));
        }
        Ok(Secret(text.to_string()))
    }

    /// A new server key, from the kernel's random source.
    pub fn new_server_key() -> Result<Secret> {
        Ok(Secret(random_hex(SERVER_KEY_BYTES)?))
    }

    /// A server key as its file holds it; None when the file holds anything else.
    pub fn saved_server_key(bytes: &[u8]) -> Option<Secret> {
        let text = std::str::from_utf8(bytes).ok()?.trim_end();
        let whole =
            text.len() == SERVER_KEY_BYTES * 2 && text.bytes().all(|b| b.is_ascii_hexdigit());
        whole.then(|| Secret(text.to_string()))
    }

    pub fn expose(&self) -> &str {
        &self.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_secret_is_never_printed() {
        let secret = Secret::typed("correct horse battery").unwrap();
        assert_eq!(
            format!("{secret:?} {:?}", Some(&secret)),
            "<secret> Some(<secret>)"
        );
    }

    #[test]
    fn a_password_is_taken_as_typed_and_never_with_a_line_break() {
        assert_eq!(Secret::typed(" é 🐱 ").unwrap().expose(), " é 🐱 ");
        assert!(Secret::typed(&"x".repeat(1000)).is_ok());
        for bad in [
            "",
            "two\nlines",
            "two\rlines",
            "nul\0",
            &"x".repeat(LONGEST + 1),
        ] {
            assert!(Secret::typed(bad).is_err(), "{} bytes", bad.len());
        }
    }

    #[test]
    fn a_server_key_is_random_and_read_back_whole_or_not_at_all() {
        let (one, two) = (
            Secret::new_server_key().unwrap(),
            Secret::new_server_key().unwrap(),
        );
        assert_eq!(one.expose().len(), 64);
        assert_ne!(one.expose(), two.expose());
        let saved = format!("{}\n", one.expose());
        assert_eq!(
            Secret::saved_server_key(saved.as_bytes()).unwrap().expose(),
            one.expose()
        );
        for damaged in ["", &saved[1..], &saved.replacen(|_: char| true, "x", 1)] {
            assert!(Secret::saved_server_key(damaged.as_bytes()).is_none());
        }
    }
}
