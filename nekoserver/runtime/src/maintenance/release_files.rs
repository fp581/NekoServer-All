//! The files Immich publishes with a release, as NekoServer installs them: its Compose file
//! with the port and the cache folder led to this server, and the .env that names the
//! release. Setup does the same for a new install (modules/photos.py).
use crate::common::{self, Error, Result};
use crate::words::{filled, Technical};
use std::{
    fs,
    path::{Path, PathBuf},
};

pub(super) const RELEASE_SETTING: &str = "IMMICH_VERSION=";
const UNKNOWN_PORT: &str = "Immich's new settings file opens its port in a way NekoServer doesn't know, so this version is not installed";
const UNKNOWN_CACHE: &str = "Immich's new settings file names its cache folder in a way NekoServer doesn't know, so this version is not installed";
const FOREIGN_CACHE: &str = "The folder {folder} holds files NekoServer did not put there, and Immich needs that place. Move the folder somewhere else, then try again";
const MARKER_TEXT: &[u8] = b"NekoServer made this folder for files Immich can download again.\n";

/// One fact about Immich's cache folder (shared.json "immich_cache").
fn cache(key: &str) -> &'static str {
    common::shared("immich_cache", key)
}
/// The folder on the apps drive Immich keeps what it can download again in. No snapshot
/// holds it.
pub(super) fn cache_path() -> &'static str {
    cache("folder")
}
/// Where Immich's server sees its cache folder.
pub(super) fn cache_target() -> &'static str {
    cache("target")
}
/// Whether an Immich of this major has a cache folder.
fn uses_cache(major: u64) -> bool {
    common::SHARED["immich_cache"]["since"]
        .as_u64()
        .is_some_and(|since| major >= since)
}
/// `manifest` with each list line whose whole value is `from` (in quotes or not) naming `to`
/// instead, and how many such lines there were.
fn rewritten(manifest: &str, from: &str, to: &str) -> (String, usize) {
    let line = format!(
        r#"(?m)^(?P<before>[ \t]*-[ \t]*['"]?){}(?P<after>['"]?[ \t]*)$"#,
        regex::escape(from)
    );
    let line = regex::Regex::new(&line).unwrap();
    let count = line.find_iter(manifest).count();
    let text = line.replace_all(manifest, |found: &regex::Captures| {
        format!("{}{to}{}", &found["before"], &found["after"])
    });
    (text.into_owned(), count)
}
/// Immich's own Compose file of a release of `major`, with its port open on this server
/// only and its cache folder on the apps drive. Refused when it names either in another way.
pub(super) fn localized(manifest: &str, major: u64) -> Result<String> {
    let (text, ports) = rewritten(manifest, "2283:2283", "127.0.0.1:2283:2283");
    if ports != 1 {
        return Err(Error::new(UNKNOWN_PORT));
    }
    let ours = format!("${{{}}}:{}", cache("setting"), cache_target());
    let (text, caches) = rewritten(&text, cache("upstream"), &ours);
    if caches != usize::from(uses_cache(major)) {
        return Err(Error::new(UNKNOWN_CACHE));
    }
    Ok(text)
}
/// Immich's settings `env` (its .env) naming `release`, of `major`, and the cache folder
/// when that release has one.
pub(super) fn env_for(env: &str, release: &str, major: u64, data: &Path) -> String {
    let setting = format!("{}=", cache("setting"));
    let mut lines: Vec<String> = env
        .lines()
        .map(|line| match line.starts_with(RELEASE_SETTING) {
            true => format!("{RELEASE_SETTING}{release}"),
            false => line.to_string(),
        })
        .collect();
    if uses_cache(major) && !lines.iter().any(|line| line.starts_with(&setting)) {
        lines.push(format!("{setting}{}", data.join(cache_path()).display()));
    }
    lines.join("\n") + "\n"
}
/// The release Immich's settings `env` name.
pub(super) fn release_of(env: &str) -> Option<&str> {
    env.lines()
        .find_map(|line| line.strip_prefix(RELEASE_SETTING))
        .map(str::trim)
}
/// Refused when the cache folder's place holds files NekoServer did not put there.
pub(super) fn cache_place_free(data: &Path) -> Result<()> {
    let folder = data.join(cache_path());
    let ours = folder.join(cache("marker")).exists();
    let empty = !folder.exists() || fs::read_dir(common::safe(&folder)?)?.next().is_none();
    if ours || empty {
        return Ok(());
    }
    Err(Error::new(&filled(
        FOREIGN_CACHE,
        &[("folder", &Technical(folder.display()))],
    )))
}
/// The cache folder, made when Immich's settings `env` name one, with the file that says
/// NekoServer made it.
pub(super) fn make_cache(data: &Path, env: &str) -> Result<()> {
    let setting = format!("{}=", cache("setting"));
    if !env.lines().any(|line| line.starts_with(&setting)) {
        return Ok(());
    }
    let folder: PathBuf = data.join(cache_path());
    common::directory(&folder, 0o700)?;
    let marker = folder.join(cache("marker"));
    if marker.exists() {
        return Ok(());
    }
    common::atomic(&marker, MARKER_TEXT, 0o600)
}

#[cfg(test)]
mod tests {
    use super::*;
    /// The lines of Immich's own files that NekoServer rewrites (v3.4.3 and v4.0.1).
    const V3: &str = "services:\n  immich-server:\n    volumes:\n      - ${UPLOAD_LOCATION}:/data\n    ports:\n      - '2283:2283'\n";
    const V4: &str = "services:\n  immich-server:\n    volumes:\n      - ${UPLOAD_LOCATION}:/data\n      - ./cache:/cache\n    ports:\n      - '2283:2283'\n";

    #[test]
    fn a_v4_file_gets_its_cache_on_the_apps_drive() {
        let text = localized(V4, 4).unwrap();
        assert!(text.contains("      - ${IMMICH_CACHE_LOCATION}:/cache\n"));
        assert!(text.contains("      - '127.0.0.1:2283:2283'\n"));
        assert!(!text.contains("./cache"));
        // Every other line stays as Immich wrote it.
        assert!(text.contains("      - ${UPLOAD_LOCATION}:/data\n"));
    }
    #[test]
    fn a_v4_file_without_the_cache_line_or_with_two_is_refused() {
        assert!(localized(V3, 4).is_err());
        assert!(localized(&format!("{V4}      - ./cache:/cache\n"), 4).is_err());
        assert!(localized(&V4.replace("./cache", "./other"), 4).is_err());
    }
    #[test]
    fn a_v3_file_asking_for_a_cache_is_refused() {
        assert!(localized(V3, 3).is_ok());
        assert!(localized(V4, 3).is_err());
    }
    #[test]
    fn the_port_is_known_in_each_way_of_quoting() {
        for (theirs, ours) in [
            ("- 2283:2283", "- 127.0.0.1:2283:2283"),
            ("- '2283:2283'", "- '127.0.0.1:2283:2283'"),
            ("- \"2283:2283\"", "- \"127.0.0.1:2283:2283\""),
        ] {
            let text = localized(&V3.replace("- '2283:2283'", theirs), 3).unwrap();
            assert!(text.contains(ours), "{text}");
        }
        assert!(localized(&V3.replace("'2283:2283'", "'80:2283'"), 3).is_err());
        assert!(localized(&format!("{V3}      - '2283:2283'\n"), 3).is_err());
    }
    #[test]
    fn the_settings_name_the_release_and_the_cache_once() {
        let data = Path::new("/srv/neko");
        let old = "IMMICH_VERSION=v3.4.3\nDB_PASSWORD=x\n";
        assert_eq!(
            env_for(old, "v3.4.4", 3, data),
            "IMMICH_VERSION=v3.4.4\nDB_PASSWORD=x\n"
        );
        let new = env_for(old, "v4.0.1", 4, data);
        assert_eq!(
            new,
            "IMMICH_VERSION=v4.0.1\nDB_PASSWORD=x\nIMMICH_CACHE_LOCATION=/srv/neko/appdata/immich/cache\n"
        );
        assert_eq!(
            env_for(&new, "v4.0.2", 4, data),
            new.replace("4.0.1", "4.0.2")
        );
        assert_eq!(release_of(&new), Some("v4.0.1"));
    }
    #[test]
    fn a_cache_folder_nekoserver_did_not_make_is_never_used() {
        let data = crate::testkit::temp_dir().join(format!("neko-cache-{}", std::process::id()));
        let _ = fs::remove_dir_all(&data);
        let folder = data.join(cache_path());
        assert!(cache_place_free(&data).is_ok());
        fs::create_dir_all(&folder).unwrap();
        assert!(cache_place_free(&data).is_ok()); // empty
        fs::write(folder.join("holiday.jpg"), b"x").unwrap();
        let refused = cache_place_free(&data).unwrap_err().to_string();
        assert!(refused.contains("appdata/immich/cache"), "{refused}");
        fs::remove_file(folder.join("holiday.jpg")).unwrap();
        make_cache(&data, "IMMICH_VERSION=v3.4.3\n").unwrap();
        assert!(!folder.join(cache("marker")).exists());
        make_cache(&data, "IMMICH_CACHE_LOCATION=/x\n").unwrap();
        fs::write(folder.join("places.bin"), b"x").unwrap();
        assert!(cache_place_free(&data).is_ok()); // NekoServer's own
        fs::remove_dir_all(data).unwrap();
    }
}
