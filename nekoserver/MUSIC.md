# Your personal music service

The player on your server is **Navidrome**, one of the media apps. Setup makes its logins for you, and NekoServer checks it with a real sign-in. Lidarr finds and brings in new music. It is not the player. Setup connects Prowlarr and qBittorrent to Lidarr with the same guided steps as for films (sources, indexers, categories). With Lidarr in your list, setup sets qBittorrent to start new torrents in automatic mode. Then music downloads land on the drive you chose for music, where Lidarr finds them (see TV-SETUP.md, "Taking an app out, or changing the qBittorrent password").

Use Navidrome's browser player on the TV or the Linux PC, **Amperfy on iPhone**, and if you like, **Feishin on Windows/Linux/macOS** for a polished desktop player. You get your own library in the style of Apple Music: album artwork, artists, playlists, favourites and listening offline on the phone. You do not get Apple's subscription catalogue or its recommendations. Apple's own Music app does not play from Navidrome. Install Amperfy from its App Store page, and Feishin from its own project page or Flathub. NekoServer changes nothing on your phones or computers.

## Storage and connections

- Your music is in library/music, on the drive you chose for music in setup (the apps drive unless you chose the media drive: STORAGE.md, "Where each app keeps your files"). Lidarr sees it as /data/music, and Navidrome as /music, which it can only read. Music downloads (library/downloads/music) use the same drive. Other computers at home open library/music as the *Music* shared folder (in *Media*, under `music`, when the music is on the same drive as the films); to copy albums in from them, set `"samba_media_write": true` under `"networking"` (README.md, "The shared folders").
- Music you already have (up to 8 folders, on another drive or on a NAS) stays where it is. Each folder becomes a library of its own in Navidrome, and every login NekoServer saved can play it (STORAGE.md, "Folders of films, shows and music you already have"). For music on a NAS, setup and the dashboard's **Media folders** page ask the same question: **Back this up too?** Yes (Enter in setup, already chosen on the page) means the nightly music backup copies it too, onto the backups' drive, from the next night on. No leaves its backup to you. For music on a drive of this PC, nobody asks, and NekoServer does not back it up.
- Apps drive: appdata/navidrome, with Navidrome's database, accounts, playlists, history and saved artwork; appdata/lidarr; and each app's own Compose file.
- Browser setup: http://127.0.0.1:4533 on the server itself.
- Phones and other devices: the home HTTPS music address, https://YOUR-SERVER-IP:8446, or your private Tailscale music address on port 8446. On your phone, localhost means the phone, not the server. Use the same login on every device to share its playlists and favourites ("Your logins" below says which one is yours).
- The apps' own pages answer on this PC only. Other devices reach them through the HTTPS gateway, once you confirmed the accounts are safe. Nothing opens a port on your router.
- Navidrome notices changed files after a short wait, and looks through the whole library every hour as well, with its current Scanner settings. NekoServer adds nothing that reads the media drive just to keep it spinning. Tags and cover art inside the files make browsing better. Files you add need proper artist, album and title tags. An empty library is reported as empty.

A new install uses the current scanner settings and switches public share links off. When you changed the app's files or settings, or an existing backup differs, setup keeps them and asks you to look at them. The monthly updates keep each app at its exact checked version, as before.

## Setup on the real server

The full profile includes music setup. There is also a music profile. It follows media.services in your confirmed settings, and does not quietly switch off the other apps you chose.

```bash
sudo bash install.sh --profile music --apply --config /absolute/path/to/confirmed-config.json
```

**Your logins.** Setup creates two Navidrome accounts: an **administrator** and a separate **listener** that is not an administrator.

- **A server set up with 0.50.0 or later:** your Navidrome login is the **administrator**, on your phone and computer too, as in every other app. To see it on the screen (with a QR code for your phone): `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/account-setup.py show navidrome` (see ACCOUNT-SETUP.md). The listener is NekoServer's own login for checking the music library. A login with the fewest rights is the safer one to save a token of.
- **A server set up before 0.50.0:** nothing was switched. Your phones are signed in with the **listener** (`show navidrome_listener`) and keep working. The administrator (`show navidrome`) is the one that manages Navidrome: users, settings, libraries. Navidrome saves playlists and favourites per login, so a phone you move to the administrator starts without the listener's. Stay with the listener on a phone whose playlists you want to keep, or make them again after the move.

If you change one of these passwords in Navidrome, tell setup. In the NekoServer folder (where `install.sh` is), run `sudo python3 account-setup.py --apply --config my-config.json`. It finds that the saved login no longer works. Run it once more, and it asks about that account. Press **c** and type the new password.

You make them yourself only when account setup is switched off (`accounts.enabled: false`). On Navidrome's first web page, create the administrator. Then, in its Users settings, create a separate listener that is not an administrator.

Setup runs music-setup.py when someone is at the terminal. You can also run it later from the copy of this release on the apps drive:

```bash
sudo python3 music-setup.py --config /absolute/path/to/confirmed-config.json --configure
```

It checks a signed-in Subsonic ping, that the listener is not an administrator, the music folders and the album list. Only when all that works does it save a token and salt in appdata/navidrome/nekoserver-client.json, which only root can read. This helper never saves the password as plain text or puts it in process arguments. The token and salt still let anyone sign in as that listener, so treat them as a secret. Run it again if the listener's password changes. The MD5 token and salt are what the Subsonic protocol asks for, not strong password protection.

With nobody at the terminal, this step waits until the listener is set up. Without a saved login it waits too. A private file with the wrong owner or rights, an answer it cannot read, a wrong login or a missing library makes the sign-in check fail. An empty library can pass this step, but nobody has checked real playing yet. The TV's music shortcut stays as it is. When Firefox or the desktop user is not ready yet, the shortcut step waits, instead of making a shortcut that does not work.

## Phone and desktop

1. Install Amperfy: https://apps.apple.com/app/amperfy-music/id1530145038 . Choose its Subsonic or Navidrome connection, and type the HTTPS music address and your Navidrome login ("Your logins" above). Amperfy offers offline listening, CarPlay, Siri and gapless playing for files that allow it. Test those on your own phone.
2. A desktop player, if you like: https://github.com/jeffvli/feishin . Choose Navidrome as the server type, and use the same HTTPS address and login. Linux Flatpak: https://flathub.org/apps/org.jeffvli.feishin . It is a player for your computer from its own makers. NekoServer does not install it on the server.
3. Test an album with tags: play and pause, next track, jumping within a song, album artwork, favourites and a playlist. Save an album on the iPhone and play it offline. If you chose Tailscale, test it away from home. For the home address alone, the phone and the player must trust the server's private CA.

The app snapshots include Navidrome's playlists, accounts and history. Music files have no automatic backup (STORAGE.md). You can switch the music backup on again with `music.backup_enabled`. It writes to the media drive. When the music itself is on the media drive, the backup saves older versions of your files, but it does not protect them if you lose that drive (or the NAS it is on). See STORAGE.md for schedules and version retention. To get music back from it, use the recovery menu (RECOVERY.md, "I deleted music by mistake, or lost it with its drive").

## Automated checks and monthly updates

Music setup uses Python only as a tool you run for logins and setup. The regular media check is written in Rust. It signs in and only reads from the apps on this PC. No Python program keeps running, and no login is printed or saved in public reports. The listening tests stay "not done yet" until you have done them yourself.

The monthly updates and the media check: the media check always lists the playing tests a person has to do, and they stay "not done yet" until you do them. Once, that stopped the monthly updates for good, even with every media app well. Now the updates go ahead with "not done yet" only when every automatic check of the apps, their connections and their libraries passes. Only three tests that only a person can do are let through this way. Real failures, a missing connection between apps, a music login that does not work, warnings and other setup left to do still stop the updates. The dashboard and the acceptance check still show the tests a person has not done. The updates never mark them as passed.

References: https://www.navidrome.org/docs/ ; https://github.com/BLeeEZ/amperfy ; https://github.com/jeffvli/feishin
