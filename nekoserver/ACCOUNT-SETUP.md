# App accounts and passwords

## Guided setup

Setup makes an account in each app you chose. Before it installs the apps, it asks you once how, in the terminal and in the setup window:

```text
How would you like to set up your app accounts?
Each app you chose has its own account. NekoServer saves each login privately, so it can connect the apps and check them.
  1) Create strong passwords for me (recommended)
  2) Choose my own logins
Type 1 or 2, then press Enter. Enter alone takes the first.
```

With 1 you never type or remember a password. "To see one app's login", below, shows any of them later.

With 2, you type a user name and password for every new app. Nothing is made up for you. Then you type the dashboard PIN (6 to 8 digits, not an easy one like 123456 or 121212, or Enter for none) and the shared folders' password. Your passwords stay hidden while you type, and you type each one twice. A new password has 12 to 128 characters, with no control characters. A user name starts with a letter and uses letters, digits, underscores or hyphens. Immich and Seerr want an email address instead of a user name. It is only a name to sign in with: nobody checks that the address gets mail.

When setup cannot finish an account by itself, it opens the app's page for you and says what to do there. Answer no and it shows the steps again. Answer yes and it checks again that it can sign in. [GUIDED-SETUP.md](GUIDED-SETUP.md) shows every page of setup.

A user name setup makes comes from Python's `secrets.token_hex`. A password it makes has 32 characters from `secrets.choice`, which uses your Linux's secure randomness. It uses letters, digits, "-" and "_", and always starts with a letter or digit, so no command reads it as an option. Every app gets its own login. A made-up email login ends in @server.invalid. You can sign in with it, but it can never receive a password-reset email. If you want password-reset emails later, choose your real email address yourself, and set up mail in the app.

## What is configured

| App | Account setup | Local URL |
| --- | --- | --- |
| Jellyfin | The first administrator, and the start wizard finished; the automatic router opening stays off | http://127.0.0.1:8096 |
| Navidrome | The first administrator, plus a separate listener (not an administrator) who can play the music library; the listener's token for checks is saved | http://127.0.0.1:4533 |
| Sonarr / Radarr | An administrator with a login form, asked for from every address; a real sign-in with the password is checked, without the API key | :8989 / :7878 |
| Bazarr | Its sign-in page ("Form"), with the password kept only as a hash by Bazarr; a real sign-in with the password is checked, without the API key, on Bazarr's own page | :6767 |
| Lidarr / Prowlarr | An administrator with a login form, asked for from every address; a real sign-in with the password is checked | :8686 / :9696 |
| qBittorrent | The first-run temporary login is replaced by your chosen one; the "no login needed at home" shortcut is switched off | http://127.0.0.1:8080 |
| Seerr | The first owner linked to Jellyfin, a separate email and password of your choice for signing in, and the start wizard finished | http://127.0.0.1:5055 |
| Immich | The first administrator, and a check of who it is and its rights | http://127.0.0.1:2283 |
| Nextcloud | Your chosen administrator given to the first start, then its password and administrator rights checked | http://127.0.0.1:8088 |

Before setup sends a login to an app, it checks that it talks to NekoServer's own Docker project for that app, with its folder on the apps drive and its port open on this server only. Setup creates the first administrator only in an app it noted as new. Once that account is checked, setup never creates it again for that app. When an app already has data, setup asks you for its current login and only signs in with it. It never resets a password. Setup takes that login as the app has it. Names with dots, spaces or a leading digit (`mary.smith`, `Mary Smith`, `1stuser`) and Immich's `admin@localhost` are fine. Setup refuses only control characters, spaces at either end and, for Nextcloud, a `:` or a leading `-`. Logins NekoServer creates still start with a letter and use only letters, digits, `_` and `-`.

The full profile sets up the accounts before it connects the media apps. The Jellyfin library step and the qBittorrent and Arr step use the checked saved logins, so you don't type them again. Sources, indexers and their logins are asked separately. On a server set up with 0.50.0 or later, your Navidrome login is its administrator. The listener is then only NekoServer's login for checking the music library. A server set up before that keeps the listener on its phones (MUSIC.md, "Your logins").

## The list of app passwords

Setup saves every login on your server, in these files. They are not in the release you download:

```text
/srv/nekoserver/secrets/accounts/APP-CREDENTIALS.txt
/srv/nekoserver/secrets/accounts/credentials.json
/srv/nekoserver/secrets/accounts/newer-apps.json
```

The text file is the list for you to read. It has a heading for each app, with its local address, its status, its user name and its password; the dashboard PIN and the shared folders' password are at the end, when setup saved them. The JSON files are the private originals, which setup reads when it goes on. `newer-apps.json` holds the logins of apps that releases before 2.0 do not know (Bazarr), so an older release put back after a failed upgrade can still read the other file. Only root can read these files (mode 0600), in a folder only root can open (mode 0700). Setup never writes a password to its log or shows one on the dashboard.

**To see one app's login** (to type it on a phone, say), show it on the screen, one app at a time, with a QR code of the password to scan:

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/account-setup.py show
```

It lists the saved logins. Type a number to show one, and press Enter to hide it again (the screen is cleared). `show jellyfin` (or `immich`, `seerr`, `nextcloud`, `navidrome`…) goes straight to one. For Navidrome's two logins it says which one is yours. It runs only with sudo and only in a terminal. It refuses to print into a file or another program, so a password never lands in a log. `qrencode` draws the QR code. It gets the password on its input, not on its command line, because other accounts can read command lines.

To see every app's login at once:

```bash
sudo less /srv/nekoserver/secrets/accounts/APP-CREDENTIALS.txt
```

This list is plain text, not encrypted. Keep any copy of it private. Each login has a status:

| Status | What it means |
| --- | --- |
| `verified` | NekoServer signed in with this login, and it worked |
| `not created yet` | Setup has not made this account yet |
| `being set up, not verified yet` | Setup started on this account and has not signed in with it yet |
| `not working: NekoServer couldn't sign in with it` | The app refused this login. Run setup again: it asks for the right one |

When you run setup again, it keeps your saved passwords and remakes a missing text file from the JSON file. It does not change a password inside an app. The list holds what NekoServer knows: a password you change later inside an app is not in it until you give it to setup.

The monthly snapshots on the media drive hold an encrypted copy of this list, when it exists. It opens with the backup password you chose during setup (see MONTHLY-MAINTENANCE.md). Setup also saves such an encrypted list on the media drive after each run, so there is one before the first monthly snapshot. The weekly USB copy saves the newest 3 encrypted lists on the USB backup drive (`passwords/`), so you still have them if the media drive is lost. They still open only with the backup password, and they are never written there unencrypted (STORAGE.md, "Private account inventory"). Keep a safe copy of your own as well, before you count on the server to bring things back. The release ZIP holds no logins made on your server.

## Install and resume

Account setup is part of setup. Run setup, or run it again to go on:

```bash
sudo bash install.sh
```

The media, photos, cloud and music profiles include their account steps. The advanced `--module` runs only set up a part. To set up accounts, use the full or a named profile, or the account helper below. A check or a dry run (`--check`, `--dry-run`) never asks for, creates or prints a password. A first run with nobody at the terminal leaves the accounts unfinished (`needs_setup`) until you choose the logins in a terminal.

For apps that are already installed, use this release's helper with your confirmed settings:

```bash
sudo python3 account-setup.py --apply --config /absolute/path/to/confirmed-config.json
```

It picks the apps that are installed. If an existing login does not work, run it again in a terminal. Press Enter to try the saved login again, or type `c` to enter the login the app has now. Correcting the saved login does not change the password in the app. For qBittorrent, setup also saves the corrected login in the download client it made in Sonarr, Radarr and Lidarr, so they keep sending downloads (see TV-SETUP.md). When a first setup stopped half way, setup keeps the logins it saved, so it can sign in and go on with the password it made at first.

For a new server, start from this release's sample `config.json`. For a server that is already set up, use the helper above with its confirmed settings. Don't replace its drive or network settings with a fresh sample. NekoServer does not change an app's password for you.

## What still asks for you

Some choices stay yours: confirming each drive (its filesystem UUID), where films and shows come from and the logins for those sources, home network and Tailscale access and trusting the certificate, phone permissions and albums, signing in to Steam and Tailscale, and the checks you watch yourself (a download, playing a film, bringing files back). This question does not make a new administrator login for Caddy, the dashboard or the apps' databases. They keep their own service passwords and access rules. Samba and Linux users keep their own setup step.

Apps can change how they answer. When an answer is unknown, a sign-in fails or an account has the wrong rights, the account stays unfinished, and the saved login stays. The test fixtures are not a test with real Docker and real hardware.

Primary API/source references: https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/StartupController.cs ; https://github.com/immich-app/immich/blob/main/server/src/controllers/auth.controller.ts ; https://github.com/navidrome/navidrome/blob/master/server/auth.go ; https://github.com/seerr-team/seerr/blob/develop/seerr-api.yml ; https://github.com/Sonarr/Sonarr/blob/develop/src/Sonarr.Api.V3/Config/HostConfigController.cs ; https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29
