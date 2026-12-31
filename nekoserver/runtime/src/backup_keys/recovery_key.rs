//! The recovery key: the printed key that opens the backups when the password is forgotten.
//!
//! Eight groups of four characters, from 32 that are hard to confuse (2 to 9, and A to Z
//! without I and O). Seven groups are random (140 bits). The eighth is worked out from them,
//! so a typing mistake is recognised at once, before the slow try at the backups. The whole
//! text, capitals and dashes included, is the password restic is given: on a computer without
//! NekoServer, nothing has to be worked out.
use super::secret::Secret;
use crate::common::Result;
use sha2::{Digest, Sha256};
use std::io::Read;

const LETTERS: &[u8; 32] = b"23456789ABCDEFGHJKLMNPQRSTUVWXYZ";
const GROUP: usize = 4;
const RANDOM: usize = 7 * GROUP;
const WHOLE: usize = RANDOM + GROUP;

/// What was typed where a recovery key may be typed.
pub enum Typed {
    /// A recovery key, in the one form that is the password.
    Key(Secret),
    /// It has a recovery key's form, but its last group does not belong to the others.
    Mistyped,
    /// Something else: a password.
    Other,
}

/// A new recovery key. The caller shows it to the person and keeps it nowhere.
pub fn new() -> Result<Secret> {
    let mut random = [0u8; RANDOM];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut random)?;
    // 256 is a multiple of 32: every letter is equally likely.
    let mut letters: Vec<u8> = random
        .iter()
        .map(|b| LETTERS[usize::from(b % 32)])
        .collect();
    letters.extend(check_group(&letters));
    Secret::typed(&in_groups(&letters))
}

/// Reads what was typed. Small letters, and dashes or spaces left out or added, are accepted.
pub fn read(typed: &str) -> Typed {
    let letters: Vec<u8> = typed
        .bytes()
        .filter(|b| !matches!(b, b'-' | b' '))
        .map(|b| b.to_ascii_uppercase())
        .collect();
    if letters.len() != WHOLE || !letters.iter().all(|b| LETTERS.contains(b)) {
        return Typed::Other;
    }
    if check_group(&letters[..RANDOM]) != letters[RANDOM..] {
        return Typed::Mistyped;
    }
    Secret::typed(&in_groups(&letters)).map_or(Typed::Other, Typed::Key)
}

/// The last group: the first 20 bits of the SHA-256 of the 28 letters before it.
fn check_group(random: &[u8]) -> [u8; GROUP] {
    let sum = Sha256::digest(random);
    let bits = u32::from_be_bytes([sum[0], sum[1], sum[2], sum[3]]);
    [27, 22, 17, 12].map(|shift| LETTERS[((bits >> shift) & 31) as usize])
}

fn in_groups(letters: &[u8]) -> String {
    let groups: Vec<_> = letters.chunks(GROUP).map(String::from_utf8_lossy).collect();
    groups.join("-")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn key() -> String {
        new().unwrap().expose().to_string()
    }
    fn reads_as_key(typed: &str) -> bool {
        matches!(read(typed), Typed::Key(_))
    }

    #[test]
    fn a_new_key_has_the_form_the_sheet_promises() {
        let key = key();
        assert_eq!(key.len(), 39);
        assert!(key.split('-').count() == 8 && key.split('-').all(|g| g.len() == GROUP));
        assert!(!key.contains(['0', '1', 'I', 'O']));
        assert_ne!(key, self::key());
    }

    /// The form is printed on paper: a key of today must read the same in ten years.
    #[test]
    fn the_check_group_never_changes() {
        // SHA-256 of 28 times "2" begins with the bits the last group is made of.
        let sum = Sha256::digest([b'2'; RANDOM]);
        let first = usize::from(sum[0] >> 3);
        let group = check_group(&[b'2'; RANDOM]);
        assert_eq!(group[0], LETTERS[first]);
        assert_eq!(
            group[1],
            LETTERS[usize::from(((sum[0] & 7) << 2) | (sum[1] >> 6))]
        );
    }

    #[test]
    fn small_letters_and_missing_dashes_give_the_same_key() {
        let key = key();
        for typed in [
            key.to_lowercase(),
            key.replace('-', ""),
            key.replace('-', " "),
        ] {
            match read(&typed) {
                Typed::Key(read) => assert_eq!(read.expose(), key),
                _ => panic!("not read as a key"),
            }
        }
    }

    #[test]
    fn a_password_is_not_taken_for_a_key() {
        for word in [
            "",
            "correct horse battery staple",
            &"0".repeat(WHOLE),
            &"é".repeat(16),
        ] {
            assert!(matches!(read(word), Typed::Other), "{word}");
        }
    }

    /// Every single wrong character, and every two swapped neighbours, of many random keys.
    /// Of a million mistakes about one gets past a check of 20 bits, so one is allowed here.
    #[test]
    fn a_mistyped_key_is_recognised() {
        let mut passed = 0;
        for _ in 0..40 {
            let letters: Vec<u8> = key().bytes().filter(|b| *b != b'-').collect();
            for at in 0..WHOLE {
                for wrong in LETTERS.iter().filter(|w| **w != letters[at]) {
                    let mut typed = letters.clone();
                    typed[at] = *wrong;
                    passed += usize::from(reads_as_key(&String::from_utf8(typed).unwrap()));
                }
                if at > 0 && letters[at] != letters[at - 1] {
                    let mut typed = letters.clone();
                    typed.swap(at - 1, at);
                    passed += usize::from(reads_as_key(&String::from_utf8(typed).unwrap()));
                }
            }
        }
        assert!(passed <= 1, "{passed} mistakes were not recognised");
    }
}
