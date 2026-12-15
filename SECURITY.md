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

- Every app listens on the server only; you reach the apps from your own devices over Tailscale, or optionally on your home network, always over HTTPS. Nothing is opened to the internet.
- Changing anything from a phone or another device, and any app change on every device, needs the dashboard PIN, with lockouts after wrong tries (on the server itself, fans and lights change without it). The PIN gives the dashboard's root-run jobs, among them Family Nest backups and restores of any folder outside the system's own, so keep it as private as the server's admin password. The dashboard's web server runs without rights to change the server; a separate control service does the changes.
- The passwords and keys NekoServer saves itself are stored readable by root only. Monthly snapshots keep the files of passwords encrypted with a key only you can open, once a backup password is chosen in setup; without one (setup ran without a keyboard, say) there is no key until you make one (`sudo python3 backup_secrets.py --setup`), and until then a snapshot keeps them unencrypted, readable by root only (see `nekoserver/MONTHLY-MAINTENANCE.md`). Each media app (Jellyfin, Navidrome, Sonarr, Radarr, Lidarr, Prowlarr, Seerr, qBittorrent) keeps its own settings, its keys among them, in its folder under `appdata`, which belongs to the account and group the apps run as (`media.uid` and `media.gid` in `my-config.json`; setup sets them to the account you ran it from with sudo). Programs running as that account can read them.
- Containers run without extra privileges (`no-new-privileges`), never in host networking, and never with access to Docker itself.
