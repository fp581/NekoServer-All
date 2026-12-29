# App backups

Every night NekoServer copies the settings of the media apps to the media drive: Jellyfin (your users, what you watched), Navidrome (playlists, favourites), Seerr, Sonarr, Radarr, Bazarr, Lidarr, Prowlarr and qBittorrent. Each night's copy is a **snapshot**: the settings as they were at that moment, saved with its date. The newest 3 are stored (on setup's backups page you can choose 1 to 7). Your films, shows and music files are not in it. NekoServer never backs up films and shows, and it backs up music only when you switch that on ([MUSIC.md](MUSIC.md#the-music-backup)). Immich has backups of its own ([STORAGE.md](STORAGE.md)).

The same nightly backup saves **Nextcloud** too. It does so whether or not you have the media apps, and whether or not a USB backup drive is plugged in. It saves Nextcloud's database (users, shares, calendars, contacts), its settings and its program, in `backups/nextcloud-nightly` on the media drive, with the same number of nights stored. The files people store in Nextcloud are not in it. They stay on their drive, and the weekly USB copy has a copy of them. Nextcloud is paused while its database is copied, usually well under a minute. Uploads and the web page wait until it is running again. Its passwords (`.env` and `config.php`) are encrypted for the backup password, like the list of app passwords. If Nextcloud's part fails, the Backups page says so in plain words, and the other apps' backup is saved as usual. After a new apps drive, setup brings Nextcloud back from the newest of its backups ([RECOVERY.md](RECOVERY.md)).

You do nothing for it. It runs at the daily backup time (04:15 unless you chose another). It stops the media apps for a short while as it copies, so a film playing at that moment stops. The dashboard's **Backups** page shows how the last backup went.

## Putting one app's settings back

When a change went wrong (a setting you regret, a library that got muddled), you can bring that app's settings back from the night before:

1. On the dashboard, open **Restore**. Choose **App settings, from a nightly backup**, the night you want and the app. Press **Check this restore**, then **Restore into the new folder**. It restores that app's settings into a **new** folder and replaces nothing. At the end the page shows the commands of step 2 with your folder already in them.

   When the dashboard does not open, run `sudo bash install.sh --recover` instead. Choose **Restore something from a backup**, then **App settings, from a nightly backup**, and the night you want. It restores every app's settings into a **new** folder and replaces nothing. It names the folder, for example `/mnt/nekoserver-media/restored/apps-20261114-093000`.
2. Stop the app, put its present settings aside, copy the restored ones in their place, and start it again. For Jellyfin, with the folder the page or the menu named in place of `FOLDER`:

   ```bash
   sudo docker stop neko-jellyfin-jellyfin-1
   sudo mv /srv/nekoserver/appdata/jellyfin /srv/nekoserver/appdata/jellyfin.before &&
     sudo cp -a FOLDER/appdata/jellyfin /srv/nekoserver/appdata/
   sudo docker start neko-jellyfin-jellyfin-1
   ```

   For another app, write its name in place of `jellyfin` everywhere (`sonarr`, `radarr`, `bazarr`, `lidarr`, `prowlarr`, `seerr`, `navidrome`, `qbittorrent`). Seerr is linked to Jellyfin, Sonarr and Radarr. When you put one of those four back on a rebuilt server, put all four back, from the same night. Otherwise Seerr stays linked to the old ones, and setup then says "Seerr is linked to another Jellyfin server". Bazarr is linked to Sonarr and Radarr in the same way: put it back from the same night as them. `/srv/nekoserver` is your apps drive's folder. `cp -a` keeps each file's owner, which the app needs.

   **If `docker start` says "file exists"**, Docker did not clean up after it stopped the app, which can happen on a very busy server. Your files are in place. Restart the server (`sudo reboot`), then run the `docker start` line again if the app is not running.

   **If `mv` says "Device or resource busy"**, nothing was copied, and the app started again with its present settings. It means the app is installed on a drive of its own (a server whose `my-config.json` has `"install"`), and its folder on the apps drive only shows that drive's folder. `grep appdata/jellyfin /etc/fstab` prints a line that starts with the app's folder on that drive, for example `/mnt/nekoserver-drives/big/nekoserver/appdata/jellyfin`. With that folder in place of `ONDRIVE`:

   ```bash
   sudo docker stop neko-jellyfin-jellyfin-1
   sudo umount /srv/nekoserver/appdata/jellyfin &&
     sudo mv ONDRIVE ONDRIVE.before &&
     sudo cp -a FOLDER/appdata/jellyfin ONDRIVE
   sudo mount /srv/nekoserver/appdata/jellyfin
   sudo docker start neko-jellyfin-jellyfin-1
   ```

3. Open the app and check it. Its logins come back as they were that night. A password changed in the app since then, yours or a family member's, is the old one again. Setup's saved login for the app may no longer work (you told setup a new password since that night, or the settings come from before a new apps drive). Then the next `sudo bash install.sh` says so. Restore the list of app passwords before you run it (in the recovery menu, choose **Restore something from a backup**, then the list of app passwords): setup then asks in the same run, and you type `c` at that app to use the login from the list. Without the list, run setup once more, type `c` at that app, and enter the login the app has now. When all is well, delete the settings you put aside (`sudo rm -r /srv/nekoserver/appdata/jellyfin.before`, or `sudo rm -r ONDRIVE.before` for an app on a drive of its own) and the restore folder. If it is not, stop the app again and move the `.before` folder back. (On a drive of its own: close the drive's folder with `umount` first, as above, and open it with `mount` again after.)

Only the `appdata` folder is copied back. The `compose` folder in the restore is only there for you to look at: never start an app from it.

---

## For administrators

The rest of this page is the technical reference.

The `app_backup` module sets up a private nightly snapshot at the daily backup time setup asked for (**04:15** unless you said otherwise: `"daily"` under `"backup_times"` in your settings). It stops the chosen media apps for a short while, and then starts exactly the containers that were running. That includes qBittorrent, so downloads pause while the snapshot runs. Choose a time when nobody watches or downloads. Do not deploy, upgrade or change app settings at the same time.

### Install or upgrade

Use your existing, confirmed settings. The backup runs in NekoServer's background program.

```bash
python3 installer.py --config /path/to/your/config.json --module app_backup --check
sudo bash install.sh --config /path/to/your/config.json --module app_backup --apply
```

The `media` and `full` profiles include the module, and an update adds it to the profiles of an older `my-config.json` (a step you took out yourself stays out). The installer checks both drives' UUIDs before it sets up the timer. It does not format disks or change the owner of existing appdata.

```bash
systemctl status nekoserver-app-backup.timer
# An immediate snapshot briefly interrupts selected media apps:
sudo systemctl start nekoserver-app-backup.service
sudo journalctl -u nekoserver-app-backup.service --no-pager
```

Snapshots are made under `/mnt/nekoserver-media/backups/media-applications/snapshot-*` with the default drive folders. Every backup adds a new folder; existing snapshots are never replaced. A backup that fails never reports success, and deletes its half-made snapshot (a hidden `.partial` folder) as it ends. One cut off by a power cut leaves it, and the next backup deletes it before it starts.

After each successful backup, the newest `app_backup.keep_snapshots` finished snapshots are stored (3 on a new server; setup takes 1 to 7) and older ones are deleted. Anything else in the folder is never touched. To delete a snapshot, NekoServer first renames it to a hidden `.snapshot-….deleting` name. So a power cut part way never leaves a half-deleted snapshot that still looks finished, and the next backup finishes such a delete. A count from a server set up before 0.50.0 (more than 7, or `0` for every one) stays as it is until you choose a number on setup's backups page. Written by hand now, such a count is refused. A snapshot holds a full copy of the chosen apps' settings, so check the media drive's space against the number you chose. **After a new apps drive**, the snapshots made from the old one are stored on top of that number, and never deleted to make room, until you restore from one or press **Delete old backups**: see [RECOVERY.md, "Backups from before a new drive"](RECOVERY.md#backups-from-before-a-new-drive).

**The one exception to "deleted after each successful run": a full media drive.** Before copying, each backup checks that the media drive has room for the app files plus 2 GB. When it does not, the oldest app snapshots are deleted first, one at a time, to make room, whatever the number you chose (also when every one is stored). So a backup that then fails has deleted backups, and its message says how many. The newest finished one is always stored. If deleting all the older ones would still not make enough room (the films fill the media drive, say), none is deleted. The backup then fails with a message that says how much is free and how much is needed.

Symlinks, sockets, FIFOs, devices and filesystems opened inside an app's folder are not settings that can be restored. They are skipped and listed under `skipped` in the snapshot's manifest, instead of failing the night's backup. So are the picture caches the apps fill again by themselves (Jellyfin's `cache` folder, the `MediaCover` folders of Sonarr, Radarr and Lidarr), which hold hundreds of thousands of files in a big library. Jellyfin's `data/metadata` folder also holds the pictures chosen with Edit images, which cannot be downloaded again. So it is left out only when the snapshot would otherwise pass the limit below. One snapshot holds at most 200,000 files and folders. Past that, the night's backup fails and names the app. Hard-linked files are copied as ordinary files. The music library and downloads on the apps drive (`library/` there) are media, not app settings, and are not included.

### Contents and permissions

| Included | Excluded |
| --- | --- |
| The chosen apps' appdata: Jellyfin, Navidrome, Sonarr, Radarr, Bazarr, Lidarr, Prowlarr, Seerr and qBittorrent | Films, music, downloads and other media |
| Their Compose folders, with the settings stored there | Immich's uploads and database; Immich has its own matched backup |
| The NekoServer release folders saved on the apps drive, with their saved settings | Docker's own storage, image layers, other volumes, VM disks |
| File checksums, original numeric owners and modes, container identities and image IDs | Steam and the user's home, Samba's password database, Tailscale's sign-in and other settings of the server's Linux |

Snapshots contain API keys and possibly passwords, not encrypted. The private modes protect them on this server, not on a drive someone takes away (SECURITY.md). Folders are private (`0700`), and the copied files and manifests are private too (`0600`), owned by root, which runs the backup. The original owners and modes are written down instead of being set on the backup copy. Copy the **whole snapshot** to another protected device or a place away from this server, and check it there. Image IDs are noted to help find problems. The container images themselves are not backed up, and may no longer be available to download.

Writable folders of your own added to an app, and app folders shared with another container, are refused. The backup fails and says why, so you can look at it, instead of trusting a partial snapshot to cover everything. Symlinks, special files and filesystems opened inside an app's folder are skipped and listed under `skipped` in the manifest (see above), and hard-linked files are copied as ordinary files. Nothing is skipped without being listed. Compose folders and release folders must not change while the snapshot runs. A file that changes, appears or disappears during the copy makes the backup fail.

### Verify and restore into a separate directory

```bash
sudo python3 app-recovery.py verify --snapshot /mnt/nekoserver-media/backups/media-applications/snapshot-EXAMPLE
# The destination must not already exist; its parent must exist.
sudo python3 app-recovery.py restore \
  --snapshot /mnt/nekoserver-media/backups/media-applications/snapshot-EXAMPLE \
  --destination /srv/nekoserver/restore-rehearsal-EXAMPLE
```

This checks the full list of files and their checksums, then copies the files into a **new** folder. It does not start containers, change the live Compose files or overwrite the live appdata. The copied Compose files still name the original live paths: **do not run them directly from the restore folder**. Restored files stay private by default. Files and folders get back the time they were last changed (snapshots from 0.28.5 on save it; older ones restore with today's date). `--preserve-owners` applies the saved numeric owners and modes inside the new private folder, and needs root.

The `restore-report.json` it writes records that every file was checked, and says plainly that the apps' start was not tested. A complete test of the restore still needs a separate Docker host or VM, or a carefully separated project with changed paths, no network, and no live media or database folders. Check that the databases, users, libraries, API settings and request and download routing really work before you count the snapshot as a proven restore. This release does not do that container test for you.

### An app that does not stop

Files are copied only after every app stopped cleanly. Each app has two minutes to stop. One that takes longer is ended by force, and gets one second try: NekoServer starts it, waits up to about five minutes until it answers, and stops it again. Several apps get their second try together, so it adds about ten minutes at most. If it is ended by force again or does not answer, or if an app ran out of memory, the media apps are not backed up that night. The apps are started again, and the earlier backups stay. Nextcloud's backup is still made.

### Interrupted runs

Before it stops any container, the backup saves a private note of which containers it stops. When it fails in an ordinary way, it tries to start every one of them again, and keeps the note if one does not start. The backup service runs the resume command through `ExecStopPost`, and a service at start tries again once Docker is running. The resume uses the saved container IDs and exact Compose labels, and never starts containers that were already stopped.

A saved container may be gone because the app was set up again since (that gives it a new container). If exactly one container with that app's Compose labels is there now, that one is started if it is stopped, and the app counts as recovered. With none or several, nothing is guessed and the log says what to do: start the app again, or remove the extra containers, then run the resume service below. If you removed the app on purpose, delete the note.

The same resume starts Nextcloud again when its pause (nightly or weekly) left it stopped (`/etc/nekoserver-backups/nextcloud-resume.json`). It does so on every server with Nextcloud, with or without the weekly USB copy. A later snapshot first tries any resume that is still waiting, before it stops apps again. An app update that stopped half way holds the nightly app backup back only while its note says it was in the middle of updating or undoing the update. Before it changed anything, or once the update stands, the nightly backups go on.

```bash
sudo systemctl start nekoserver-app-resume.service
sudo journalctl -u nekoserver-app-resume.service --no-pager
```

If the resume still fails, look at Docker and at the private note `/etc/nekoserver-backups/app-resume.json` on the server. Do not delete the note until the original containers are running again. A snapshot of the files can succeed while an app fails to start again: the backup then still counts as failed. The resume through `ExecStopPost` after a forced stop, and after a restart or a power cut, still needs a real test on a server with systemd.

### Server check

```bash
# In the NekoServer folder (it reads your my-config.json). Add --manual to record the
# tests you witness yourself; a test recorded before is kept by later checks.
sudo python3 acceptance.py --profile full --save
```

The dashboard shows this backup and its timer. The automatic part of the server check needs a recent successful backup and a running timer. The restore of an app that you witness yourself stays pending. The current tests run the real copy and restore in Rust, with Docker and the drives simulated. They do not prove a live database, an app's start, or that the hardware is ready.
