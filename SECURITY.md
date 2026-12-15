# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 2.0.x (latest stable) | Yes |
| 1.2.x | Security fixes until 2.0.0 has been out for three months |
| Older releases | No: upgrade from the dashboard |

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

Report it privately through GitHub: on the repository's **Security** tab, choose **Report a vulnerability**. Include what you found, how to reproduce it, and which version you tested. You will get an answer within a week, and a fix is released as soon as it is ready, with credit to you if you want it.

## How NekoServer is designed to be safe

- Every app listens on the server only; you reach the apps from your own devices over Tailscale, or optionally on your home network, always over HTTPS. Nothing on the server can be reached from the internet: NekoServer forwards no port on your router (it switches qBittorrent's UPnP off; Tailscale may ask the router for one for its own encrypted connections, which only your own devices can use) and uses no Tailscale Funnel. The one exception is yours to switch on: the optional qBittorrent peer port (`"torrent_port"` under `"media"`, off by default, and left out while the download VPN is on) is open on every address of the server, so that other peers can connect once you forward it on your router. It reaches qBittorrent's torrent engine only, not its page. The apps themselves do reach out to the internet: for updates, for what you download and stream, for films' and music's details and artwork, and for Tailscale.
- Changing anything from a phone or another device, and any app change on every device, needs the dashboard PIN, with lockouts after wrong tries (on the server itself, fans and lights change without it). The PIN gives the dashboard's root-run jobs, among them Family Nest backups and restores of any folder outside the system's own, so keep it as private as the server's admin password. The dashboard's web server runs without rights to change the server; a separate control service does the changes.
- The passwords and keys NekoServer saves itself are stored readable by root only; NekoServer does not encrypt them on the server's own disks. Each media app (Jellyfin, Navidrome, Sonarr, Radarr, Lidarr, Prowlarr, Seerr, qBittorrent) keeps its own settings, its keys among them, in its folder under `appdata`, which belongs to the account and group the apps run as (`media.uid` and `media.gid` in `my-config.json`; setup sets them to the account you ran it from with sudo). Programs running as that account can read them.
- In the backups, the list of app passwords (`secrets/accounts`) and the apps' password files (each app's `.env` and Nextcloud's `config.php`) are encrypted with a key only your backup password opens: in the monthly snapshots and Nextcloud's nightly backup on the HDD, and in the copies on the USB drive. So are the app settings on the USB drive. A server set up without a backup password keeps them unencrypted on the HDD, and says so. That needs a backup password: when setup ran without a keyboard there is none until you make one (`sudo python3 backup_secrets.py --setup`), and until then these stay in the backups unencrypted, readable by root only (see `nekoserver/MONTHLY-MAINTENANCE.md`).
- **Everything else in the backups is not encrypted, and anyone holding the drive can read it.** On the HDD, the nightly app and settings backups and the database copies hold the apps' keys, sign-in tokens and password hashes, Prowlarr's logins to your download sites, Navidrome's passwords (stored in a form that can be turned back into the password), the shared folders' password hashes and the phone alerts' address and token. The USB drive holds your photos and files and the Immich and Nextcloud databases (names, email addresses, password hashes, calendars and contacts); the backup cards hold photos and files. The home certificate authority's private keys and the dashboard PIN's hash are never copied into a backup (a PIN chosen on setup's accounts page is in the list of app passwords, encrypted as above). Keep the drives safe, and wipe or destroy one before it leaves the house.
- Every container runs with `no-new-privileges` (no program in it can gain rights after it starts), never in host networking, and never with access to Docker itself. The media apps, the assistant and Family Nest also drop Docker's usual rights and keep only the few they need; Immich's and Nextcloud's containers keep Docker's usual rights. The one right added anywhere is for the download VPN: its gluetun container keeps Docker's usual rights and also gets `NET_ADMIN` and the tunnel device, which change only its own network (shared with qBittorrent).
