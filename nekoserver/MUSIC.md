# Music

The player on your server is **Navidrome**. Setup makes its logins for you, and NekoServer checks one of them with a real sign-in. With **Also find and download new ones** switched on, Lidarr finds and brings in new music (it is not the player). Setup connects Prowlarr and qBittorrent to Lidarr with the same guided steps as for films (sources, indexers, categories). With Lidarr in your list, setup sets qBittorrent to start new torrents in automatic mode. Then music downloads land on the drive you chose for music, where Lidarr finds them (see TV-SETUP.md, "Taking an app out, or changing the qBittorrent password").

**Your music is not backed up unless you switch that on.** See [The music backup](#the-music-backup).

Use Navidrome's browser player on the TV or on the server, **Amperfy on iPhone**, and if you like, **Feishin on Windows/Linux/macOS** for a polished desktop player. You get album artwork, artists, playlists, favourites and listening offline on the phone, for the music you have. You do not get a subscription catalogue or its recommendations. Apple's own Music app does not play from Navidrome. Install Amperfy from its App Store page, and Feishin from its own project page or Flathub. NekoServer changes nothing on your phones or computers.

## Storage and connections

- Your music is in library/music, on the drive you chose for music in setup (the apps drive unless you chose the media drive: STORAGE.md, "Where each app keeps your files"). Lidarr sees it as /data/music, and Navidrome as /music, which it can only read. Music downloads (library/downloads/music) use the same drive. Other computers at home open library/music as the *Music* shared folder (in *Media*, under `music`, when the music is on the same drive as the films); to copy albums in from them, set `"samba_media_write": true` under `"networking"` (README.md, "The shared folders").
- Music you already have (up to 8 folders, on another drive or on a NAS) stays where it is. Each folder becomes a library of its own in Navidrome, and every login NekoServer saved can play it (STORAGE.md, "Folders of films, shows and music you already have"). For music on a NAS, setup and the dashboard's **Media folders** page ask the same question: `Back this up too?` Yes (Enter in setup, already chosen on the page) means the nightly music backup copies it onto the backups' drive from the next night on, also when your other music is not backed up. No leaves its backup to you. For a folder of yours on a drive in the server, nobody asks, and NekoServer does not back it up.
- Apps drive: appdata/navidrome, with Navidrome's database, accounts, playlists, history and saved artwork; appdata/lidarr; and each app's own Compose file.
- Browser setup: http://127.0.0.1:4533 on the server itself.
- Phones and other devices: the home music address, https://YOUR-SERVER-IP:8446, or your private Tailscale music address on port 8446. On your phone, localhost means the phone, not the server. Use the same login on every device to share its playlists and favourites ("Your logins" below says which one is yours).
- The apps' own ports answer on the server only. Other devices reach them through the home addresses and the secure addresses (Tailscale). Nothing opens a port on your router.
- Navidrome notices changed files after a short wait, and looks through the whole library every hour as well, with its current Scanner settings. NekoServer adds nothing that reads the media drive just to keep it spinning. Tags and cover art inside the files make browsing better. Files you add need proper artist, album and title tags. An empty library is reported as empty.

A new install uses the current scanner settings and switches public share links off. When you changed the app's files or settings, or an existing backup differs, setup keeps them and asks you to look at them.

## Setup on the real server

The full profile includes music setup. There is also a music profile. It follows `media.services` in your confirmed settings, and leaves the other apps you chose on.

```bash
sudo bash install.sh --profile music --apply --config /absolute/path/to/confirmed-config.json
```

**Your logins.** Setup creates two Navidrome accounts: an **administrator** and a separate **listening account** that is not an administrator.

- **A server set up with 0.50.0 or later:** your Navidrome login is the **administrator**, on your phone and computer too, as in every other app. To see it on the screen (with a QR code for your phone): `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.18/account-setup.py show navidrome` (see ACCOUNT-SETUP.md). The listening account is NekoServer's own, for checking the music library: a login with the fewest rights is the safer one to save a token of.
- **A server set up before 0.50.0:** nothing was switched. Your phones are signed in with the **listening account** (`show navidrome_listener`) and keep working. The administrator (`show navidrome`) is the one that manages Navidrome: users, settings, libraries. Navidrome saves playlists and favourites per login, so a phone you move to the administrator starts without the listening account's. Stay with the listening account on a phone whose playlists you want to keep, or make them again after the move.

If you change one of these passwords in Navidrome, tell setup. In the NekoServer folder (where `install.sh` is), run `sudo python3 account-setup.py --apply --config my-config.json`. It finds that the saved login no longer works. Run it once more, and it asks about that account. Type `c`, press Enter, and enter the new password.

You make them yourself only when account setup is switched off (`accounts.enabled: false`). On Navidrome's first web page, create the administrator. Then, in its Users settings, create a separate listening account that is not an administrator.

Setup runs `music-setup.py` when someone is at the terminal. You can also run it later from the copy of this release on the apps drive:

```bash
sudo python3 music-setup.py --config /absolute/path/to/confirmed-config.json --configure
```

It checks a signed-in Subsonic ping, that the account is not an administrator, the music folders and the album list. Only when all that works does it save a token and salt in `appdata/navidrome/nekoserver-client.json`, which only root can read. This helper never saves the password as plain text or puts it in process arguments. The token and salt still let anyone sign in as that account, so treat them as a secret. Run it again if the listening account's password changes. The MD5 token and salt are what the Subsonic protocol asks for, not strong password protection.

With nobody at the terminal, this step waits until the listening account is set up. Without a saved login it waits too. A private file with the wrong owner or rights, an answer it cannot read, a wrong login or a missing library makes the sign-in check fail. An empty library can pass this step, but nobody has checked real playing yet. The TV's music shortcut stays as it is. When Firefox or the desktop user is not ready yet, the shortcut step waits, instead of making a shortcut that does not work.

## Phone and desktop

1. Install Amperfy: https://apps.apple.com/app/amperfy-music/id1530145038 . Choose its Subsonic or Navidrome connection, and type the HTTPS music address and your Navidrome login ("Your logins" above). Amperfy offers offline listening, CarPlay, Siri and gapless playing for files that allow it. Test those on your own phone.
2. A desktop player, if you like: https://github.com/jeffvli/feishin . Choose Navidrome as the server type, and use the same HTTPS address and login. Linux Flatpak: https://flathub.org/apps/org.jeffvli.feishin . It is a player for your computer from its own makers. NekoServer does not install it on the server.
3. Test an album with tags: play and pause, next track, jumping within a song, album artwork, favourites and a playlist. Save an album on the iPhone and play it offline. If you chose Tailscale, test it away from home. For the home address alone, the phone and the player must trust the server's private CA.

## The music backup

The nightly app backup and the monthly snapshot include Navidrome's playlists, accounts and history. They do not include the music files.

**The nightly music backup is off on a new server.** To switch it on:

1. In `my-config.json` in the NekoServer folder, set `"backup_enabled": true` under `"music"`.
2. Run `sudo bash install.sh`.

It then copies new and changed music to the backups' drive every night, half an hour before the daily backup time (at 03:45 unless you chose another). It keeps older versions and never deletes one, so it needs at least as much room there as your music takes. It also runs, without that setting, when your music is on an Extra drive, and for a folder you answered yes for at `Back this up too?`.

When the music itself is on the media drive, the backup saves older versions of your files, but it does not protect them if you lose that drive (or the NAS it is on). Music is not in the weekly USB copy. See STORAGE.md for schedules and version retention. To get music back from the backup, use the recovery menu (RECOVERY.md, "I deleted music by mistake, or lost it with its drive").

## Automatic checks and app updates

Music setup uses Python only as a tool you run for logins and setup. The app health check is written in Rust. It runs before and after a media app's update and in the monthly check, and every hour when you switch that on (`"enabled": true` under `"monitoring"`; off by default). It signs in and only reads from the apps on the server. No login is printed or saved in public reports.

The app health check always lists three tests that only a person can do: playing music, a real download, and a whole run from request to playing. They stay "not done yet" until you do them, and they do not hold back the app updates. Real failures, a missing connection between apps and a music login that does not work do stop an app's update. The dashboard and the server check still show the tests a person has not done. The updates never mark them as passed.

References: https://www.navidrome.org/docs/ ; https://github.com/BLeeEZ/amperfy ; https://github.com/jeffvli/feishin
