//! Which containers there are, in what order they close, and closing them. An app closes
//! before the database it writes to, so its last changes are saved.
use super::Machine;
use crate::{
    apps,
    clean_stop::{self, Ending},
    common::{self, Error, Result},
    words::{filled, Technical},
};
use serde_json::{json, Value};

const PROJECT: &str = "com.docker.compose.project";
const SERVICE: &str = "com.docker.compose.service";
const DEPENDS: &str = "com.docker.compose.depends_on";
/// Before the ID, in the network of a container that uses another one's (qBittorrent, behind
/// its VPN).
const NETWORK_OF: &str = "container:";
/// The Compose projects that are NekoServer's: the apps ("neko-immich"), and Family Nest and
/// the family library ("nekoserver-nest").
const OURS: [&str; 2] = ["neko-", "nekoserver-"];
pub(super) const DOWNLOADS: &str = "qbittorrent";

/// Which of NekoServer's containers are wanted.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Which {
    /// Those that run now.
    Running,
    /// Those that are meant to run ("unless-stopped"), whether they do or not.
    MeantToRun,
}

/// NekoServer's containers in `docker inspect`'s answer, as the note keeps them: `project`,
/// `service`, `id`, and `layer`, the order they close in (0 first).
pub(super) fn containers(inspected: &Value, which: Which) -> Vec<Value> {
    let all = inspected.as_array().map_or(&[][..], Vec::as_slice);
    let mut rows: Vec<Value> = all
        .iter()
        .filter(|one| wanted(one, which))
        .map(|one| {
            json!({"project": label(one, PROJECT), "service": label(one, SERVICE),
                "id": one["Id"], "needs": needs(one, all)})
        })
        .collect();
    let layers: Vec<usize> = rows.iter().map(|row| layer(row, &rows, 0)).collect();
    for (row, layer) in rows.iter_mut().zip(layers) {
        row["layer"] = json!(layer);
        if let Some(fields) = row.as_object_mut() {
            fields.remove("needs");
        }
    }
    rows
}
fn label<'a>(container: &'a Value, key: &str) -> &'a str {
    container["Config"]["Labels"][key].as_str().unwrap_or("")
}
fn wanted(container: &Value, which: Which) -> bool {
    let project = label(container, PROJECT);
    let policy = container["HostConfig"]["RestartPolicy"]["Name"].as_str();
    OURS.iter().any(|own| project.starts_with(own))
        && match which {
            Which::Running => container["State"]["Running"] == true,
            Which::MeantToRun => matches!(policy, Some("unless-stopped" | "always")),
        }
}
/// The services of its own project that a container needs: those its Compose file says it
/// depends on ("database:service_healthy:true,redis:..."), and the one whose network it uses.
fn needs(container: &Value, all: &[Value]) -> Vec<String> {
    let mut found: Vec<String> = label(container, DEPENDS)
        .split(',')
        .filter_map(|one| one.split(':').next())
        .filter(|service| !service.is_empty())
        .map(str::to_string)
        .collect();
    let network = container["HostConfig"]["NetworkMode"]
        .as_str()
        .unwrap_or("");
    let shared = network.strip_prefix(NETWORK_OF);
    let owner = shared.and_then(|id| all.iter().find(|one| one["Id"] == id));
    found.extend(owner.map(|one| label(one, SERVICE).to_string()));
    found
}
/// How many containers must close one after the other before this one may. `depth` ends a
/// circle, which Compose refuses anyway.
fn layer(row: &Value, rows: &[Value], depth: usize) -> usize {
    let needs_it = |other: &&Value| {
        other["project"] == row["project"]
            && other["needs"]
                .as_array()
                .is_some_and(|needs| needs.contains(&row["service"]))
    };
    if depth >= rows.len() {
        return depth;
    }
    let above = rows.iter().filter(needs_it);
    above
        .map(|other| layer(other, rows, depth + 1) + 1)
        .max()
        .unwrap_or(0)
}
pub(super) fn layer_of(row: &Value) -> u64 {
    row["layer"].as_u64().unwrap_or(0)
}

/// The app a container belongs to, as the page calls it.
pub(super) fn app_of(row: &Value) -> String {
    let project = text(row, "project");
    match project.strip_prefix(OURS[0]) {
        Some("assistant") => "Ask Neko".into(),
        Some(app) if apps::known(app) => apps::app_name(app).into(),
        Some(_) => text(row, "service").into(),
        None => "Family Nest".into(),
    }
}
/// The apps of `rows`, each named once.
pub(super) fn apps_of(rows: &[Value]) -> Vec<String> {
    let mut names = vec![];
    for name in rows.iter().map(app_of) {
        if !names.contains(&name) {
            names.push(name);
        }
    }
    names
}
/// The app whose address this container answers at, if it is the one that does.
pub(super) fn address_of(row: &Value) -> Option<&str> {
    let app = text(row, "project").strip_prefix(OURS[0])?;
    let answers = apps::restart_plan(app).first() == Some(&text(row, "service"));
    answers.then_some(app)
}
/// The apps of `rows` by their ids ("immich"), as the readings know them.
pub(super) fn ids_of(rows: &[Value]) -> Vec<&str> {
    rows.iter()
        .filter_map(|row| text(row, "project").strip_prefix(OURS[0]))
        .collect()
}
pub(super) fn text<'a>(row: &'a Value, key: &str) -> &'a str {
    row[key].as_str().unwrap_or("")
}

/// Closes the containers of one layer and returns those that had to be ended by force. An
/// app with an address of its own gets clean_stop's second try; a database closes in one.
/// `again` is called before a second try's stop. An error when one still runs afterwards.
pub(super) fn close_layer(
    machine: &dyn Machine,
    rows: &[&Value],
    again: &dyn Fn() -> Result<()>,
) -> Result<Vec<String>> {
    let (apps, others): (Vec<&Value>, Vec<&Value>) = rows
        .iter()
        .copied()
        .partition(|row| common::app_port(text(row, "service")).is_some());
    let named: Vec<clean_stop::App> = apps
        .iter()
        .map(|row| (text(row, "service"), text(row, "id")))
        .collect();
    // What is left running or was ended by force is seen below, from Docker itself.
    if let Err(e) = machine.stop_apps(&named, again) {
        println!("Switch off: {e}");
    }
    stop(machine, &others);
    let mut forced = vec![];
    for row in rows {
        if ended(machine, row)? == Ending::StillRunning {
            stop(machine, &[row]);
        }
        match ended(machine, row)? {
            Ending::Clean => {}
            Ending::StillRunning => return Err(not_closed(row)),
            _ => forced.push(app_of(row)),
        }
    }
    Ok(forced)
}
fn stop(machine: &dyn Machine, rows: &[&Value]) {
    let ids: Vec<&str> = rows.iter().map(|row| text(row, "id")).collect();
    if ids.is_empty() {
        return;
    }
    if let Err(e) = machine.stop(&ids) {
        println!("Switch off: {e}");
    }
}
fn ended(machine: &dyn Machine, row: &Value) -> Result<Ending> {
    Ok(clean_stop::ending(&machine.state(text(row, "id"))?))
}
fn not_closed(row: &Value) -> Error {
    Error::new(&filled(
        "Docker couldn't close {app} ({service})",
        &[
            ("app", &app_of(row)),
            ("service", &Technical(text(row, "service"))),
        ],
    ))
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;

    pub(crate) fn container(app: &str, service: &str, needs: &str) -> Value {
        json!({"Id": format!("{app}-{service}"), "State": {"Running": true},
            "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "NetworkMode": "neko"},
            "Config": {"Labels": {PROJECT: format!("neko-{app}"), SERVICE: service, DEPENDS: needs}}})
    }
    fn order(rows: &[Value]) -> Vec<(String, u64)> {
        rows.iter()
            .map(|row| (text(row, "id").to_string(), layer_of(row)))
            .collect()
    }

    /// Immich's server closes before its database, and Nextcloud's cron before Nextcloud,
    /// which closes before its own: no app loses the database it is still writing to.
    #[test]
    fn an_app_closes_before_what_it_needs() {
        let all = json!([
            container("immich", "database", ""),
            container(
                "immich",
                "immich-server",
                "redis:service_started:true,database:service_healthy:true"
            ),
            container("nextcloud", "nextcloud", "database:service_healthy:true"),
            container("nextcloud", "cron", "nextcloud:service_started:true"),
            container("nextcloud", "database", ""),
            container("jellyfin", "jellyfin", ""),
        ]);
        let expected = [
            ("immich-database", 1),
            ("immich-immich-server", 0),
            ("nextcloud-nextcloud", 1),
            ("nextcloud-cron", 0),
            ("nextcloud-database", 2),
            ("jellyfin-jellyfin", 0),
        ];
        let found = order(&containers(&all, Which::Running));
        assert_eq!(found, expected.map(|(id, at)| (id.to_string(), at)));
    }
    /// The download VPN closes after qBittorrent, never before: a download never runs
    /// outside it.
    #[test]
    fn the_download_vpn_closes_after_qbittorrent() {
        let mut downloads = container("qbittorrent", "qbittorrent", "");
        downloads["HostConfig"]["NetworkMode"] = json!("container:qbittorrent-gluetun");
        let all = json!([container("qbittorrent", "gluetun", ""), downloads]);
        let found = order(&containers(&all, Which::Running));
        assert_eq!(
            found,
            [
                ("qbittorrent-gluetun".to_string(), 1),
                ("qbittorrent-qbittorrent".to_string(), 0)
            ]
        );
    }
    #[test]
    fn a_circle_of_needs_still_gets_an_order() {
        let all = json!([container("x", "a", "b:x:y"), container("x", "b", "a:x:y")]);
        assert_eq!(containers(&all, Which::Running).len(), 2);
    }
    #[test]
    fn only_nekoservers_own_containers_are_touched_and_only_those_wanted() {
        let mut stopped = container("sonarr", "sonarr", "");
        stopped["State"]["Running"] = json!(false);
        let mut once = container("jellyfin", "setup", "");
        once["HostConfig"]["RestartPolicy"]["Name"] = json!("no");
        let mut foreign = container("x", "wiki", "");
        foreign["Config"]["Labels"][PROJECT] = json!("my-wiki");
        let all = json!([stopped, once, foreign]);
        let ids = |which| {
            let rows = containers(&all, which);
            rows.iter()
                .map(|row| text(row, "id").to_string())
                .collect::<Vec<_>>()
        };
        assert_eq!(ids(Which::Running), ["jellyfin-setup"]);
        assert_eq!(ids(Which::MeantToRun), ["sonarr-sonarr"]);
    }
    #[test]
    fn the_container_that_answers_for_an_app_is_known() {
        for (app, service, answers) in [
            ("immich", "immich-server", Some("immich")),
            ("immich", "database", None),
            ("jellyfin", "jellyfin", Some("jellyfin")),
            ("assistant", "ollama", None),
        ] {
            let row = json!({"project": format!("neko-{app}"), "service": service});
            assert_eq!(address_of(&row), answers, "{app} {service}");
        }
    }
    #[test]
    fn each_app_is_named_once_and_by_its_name() {
        let rows = [
            json!({"project": "neko-immich", "service": "database"}),
            json!({"project": "neko-immich", "service": "immich-server"}),
            json!({"project": "neko-assistant", "service": "ollama"}),
            json!({"project": "nekoserver-nest", "service": "rest-server"}),
        ];
        assert_eq!(apps_of(&rows), ["Immich", "Ask Neko", "Family Nest"]);
    }
}
