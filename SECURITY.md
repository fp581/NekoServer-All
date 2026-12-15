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
- Changing anything on the dashboard needs a PIN, with lockouts after wrong tries. The dashboard's web server runs without rights to change the server; a separate control service does the changes.
- Passwords and keys are stored readable by root only. Backups of passwords are encrypted with a key only you can open.
- Containers run without extra privileges (`no-new-privileges`), never in host networking, and never with access to Docker itself.

## What updates trust

- **Apps** come as images from each app's own publisher (LinuxServer.io, the Immich and Nextcloud projects and the others in `nekoserver/compose`). A new version waits the settle days, then is installed with a snapshot first and undone if it fails its checks. Waiting gives a bad release time to be reported; it does not check where the image came from. See [MONTHLY-MAINTENANCE.md](nekoserver/MONTHLY-MAINTENANCE.md#weekly-app-updates).
- **Jellyfin's plugins** that setup installs (Jellyfin Enhanced, Streamyfin and P2P Stream, each made by a community developer) come from their developers' own repositories on GitHub, and Jellyfin updates them by itself with its other plugins. Those updates do not wait the settle days and take no snapshot. Setting a plugin's switch under `"onboarding"` to `false` (`search_and_request_in_jellyfin`, `streamyfin`, `streaming`) leaves it out; one installed before stays until you remove it in Jellyfin (*Dashboard* → *Plugins*).
- **NekoServer itself** comes from this project's GitHub: an upgrade downloads the release's tag, and setup downloads the runtime program built for that release when it can, checked only against the build record published next to it. Releases are not signed yet, so updates trust whoever can publish on the project's GitHub. The weekly update night upgrades to a new release by itself once it has waited the settle days; `"nekoserver_auto_upgrade": false` under `"maintenance"` leaves that to you (see [README.md](nekoserver/README.md#optional-settings)).
