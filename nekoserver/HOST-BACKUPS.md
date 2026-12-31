# Server settings backup

Every night NekoServer copies the server's own settings to the media drive: the server settings backup. It holds the settings of the server and of NekoServer (the drives, the dashboard, the fans and lights), Samba's settings and accounts (Samba is the program behind the shared folders), Steam's settings and saves, and the extra folders you list yourself. It does not hold the rest of your home folder. The apps' settings and your photos have backups of their own ([APP-BACKUPS.md](APP-BACKUPS.md), [STORAGE.md](STORAGE.md)).

You do nothing for it. It runs by itself an hour after the daily backup time (05:15 unless you chose another time). It stores the newest 3 nights (on setup's backups page you can choose 1 to 7). The dashboard's **Backups** page shows how the last backup went.

- **Getting something back:** run `sudo bash install.sh --recover`, then choose **Restore something from a backup** and **Steam and Samba settings, from a nightly backup**. It restores into a new folder and replaces nothing ([RECOVERY.md](RECOVERY.md)). The restored folders are called `source0`, `source1` and so on. The file `restore-report.json` beside them says which original folder each one is. To use a file from them, close the program it belongs to (Steam, say). Then copy the file back to where it belongs with `sudo cp -a FILE WHERE-IT-BELONGS` (`-a` keeps its owner), and start the program again.
- **Steam left open at night?** Steam's files are copied only while Steam is closed, because they change while it runs. On such a night everything else is still backed up. The dashboard shows the backup as **Incomplete** and says Steam was open. Close Steam now and then, so its saves are copied. With very many Proton games, Steam's game folders can hold more than the 200,000 files one backup can hold. Steam's files are then left out the same way, the dashboard says Steam's game folders hold too many files, and everything else is still backed up.
- **Game saves somewhere else, or a folder of your own?** Add them under `"extra_paths"` in `"host_backup"` in `my-config.json` (see the example below) and run `sudo bash install.sh` again.
- **What it does not protect against:** the copy is on the media drive. So it survives losing the system drive (the drive Linux runs from) or the apps drive, but not losing the media drive itself.

---

## For administrators

The rest of this page is the technical reference.

The server settings backup (the `host_backup` module) runs in NekoServer's own program (Rust). It is separate from the media apps' backups and the photo copies. Python sets up the timer and does the checks and restores you start by hand. The `full` profile includes the step, and an update adds it to the profiles of an older `my-config.json` (a step you took out yourself stays out).

```bash
python3 installer.py --module host_backup --check
sudo bash install.sh --module host_backup --apply
sudo systemctl start nekoserver-host-backup.service
systemctl status nekoserver-host-backup.timer
```

### Scope and setup

Schedule: an hour after the daily backup time setup asked for (05:15 unless you said otherwise: `"daily"` under `"backup_times"`). A night missed while the server was off is caught up after it starts. The backup stops Samba while it copies Samba's accounts, and it holds the backups' shared lock while it does. Setup's shared folders step changes and restarts Samba only under the same lock, so the two never meet.

`host_backup.user` names an existing desktop account that is not root. With `auto`, the first run takes the sudo/TV account, then the media account's UID. After that the same account stays chosen, even when another administrator runs setup. To change it, name the account in `host_backup.user`. Paths and identities are worked out during setup and saved in the private guard. Run setup again after moving Steam or adding an external Steam library.

**Steam left open** (for Remote Play, say): Steam's files are copied only while Steam is closed, and that includes running games, Wine and Proton, because they change while Steam runs. On a night Steam is open, everything else (the server's settings, Samba and the rest) is still backed up, and Steam's files are left out. The dashboard shows the backup as **Incomplete** (`partial` in its report) and says Steam was open, and the snapshot's manifest lists Steam's files under `left_out`. They are backed up on the next night Steam is closed. Until then, `keep_snapshots` never deletes the newest snapshot that does have them (it is stored on top of that number). So a run of nights with Steam open can't remove the last copy of your saves. The backup never closes Steam, a game or a session, and never signs in to Steam. If Steam starts in the middle of a backup that is copying its files, that backup fails and the next one tries again. A failed check of the running programs also fails the backup.

Included, when present:

- Selected OS identity/mount/locale/package-manager settings (pacman's `/etc/pacman.conf` and `/etc/pacman.d/mirrorlist` on Arch Linux / Nyarch; apt's sources, preferences and keys (`/etc/apt/sources.list`, `/etc/apt/sources.list.d`, `/etc/apt/preferences.d`, `/etc/apt/keyrings`) plus `/etc/default/locale` and `/etc/default/keyboard` on Debian / Ubuntu; dnf's `/etc/dnf/dnf.conf` and `/etc/yum.repos.d` on Fedora and on RHEL / Rocky Linux / AlmaLinux; zypper's `/etc/zypp/zypp.conf` and `/etc/zypp/repos.d` on openSUSE) and user/group ID references (not shadow passwords).
- Docker's own settings, the home gateway's state on the apps drive, NekoServer's power, notification, gateway and backup settings, and the NekoServer service files and drop-ins installed. The home certificate authority's keys (`gateway/caddy-state/caddy/pki`) are never copied: every device that installed its certificate trusts them for any website. After a lost apps drive the server makes a new authority, and devices install its certificate again (GATEWAY.md).
- Dashboard settings, fan curves and lighting choices (`/etc/nekoserver-dashboard`, `/etc/nekoserver-control`). The dashboard PIN's hash, `pin.json`, is not copied: after Linux is installed again, setup asks for a PIN. Also OpenRGB's settings (`/var/lib/nekoserver-openrgb`) and the i2c driver setting for memory and motherboard lighting. Every setup run brings an existing list of places up to date, so upgrading adds these too.
- The NekoServer release folders saved on the apps drive, so a server settings backup on its own also has the recovery code and settings.
- Steam's config and userdata from every Steam folder in the home (native and Flatpak, also one that is a link to another disk, when the desktop user owns it), and the default library's compatdata from the Steam account signed in to last when the backup runs. Other Steam libraries, save folders of native games, and mods or game files outside these folders need extra paths named by you. Game files that can be downloaded again are not copied by default.
- `/etc/samba` and `/var/lib/samba`, for the standalone Samba that NekoServer manages. The backup refuses Samba settings it does not manage, and a detected AD/DC, winbind or NetBIOS writer. While it runs, testparm must confirm that Samba's state and private database folders are inside these trees and that it uses the tdbsam backend. Other places or backends are refused.

Optional paths that are not there are noted in the private manifest by source ID. A successful copy does not mean that a missing Steam or Samba, or every game save, was backed up. Look at `sources` and `missing_optional` when you go through the server check. Extra paths you name must exist: a missing one fails the backup.

Set `host_backup.extra_paths` to absolute save or share folders inside the chosen user's home or on the checked apps or media drive. Paths under the backup folder, and source folders that contain the backup folder, are refused. This is how your own game saves and the **contents** of Samba shares get in: the backup of Samba's accounts and settings does not include every shared file by itself. For example:

```json
"host_backup": {
  "user": "lidor",
  "steam": true,
  "samba": true,
  "extra_paths": ["/home/lidor/.local/share/MyGame", "/mnt/nekoserver-media/documents"],
  "minimum_free_gb": 2
}
```

Use paths that really exist; these are examples. Files that change while they are listed or copied, special files, hard links, privileged file modes and filesystems opened inside a folder are refused. Other programs that write all the time need their own backup method: extra paths are copies of files, not consistent backups of a program or a database. A copy that failed half way is left as a hidden `.partial` folder, never shown as a finished snapshot. The next backup deletes it before it checks the free space. An app update that stopped half way does not hold this backup back (undoing an app update does not touch these settings).

### Storage, links and availability

Finished snapshots are private folders, named by their time, under `<media_mount>/backups/host-user`. Each file's original UID, GID and mode are written in the list of files. ACLs, extended attributes and security labels are not saved, so share folders that depend on ACLs need a separate backup that saves them. Snapshot folders are 0700 and their files 0600. Snapshots can contain account databases, API keys and sign-in tokens, not encrypted. The private modes protect them on this server, not on a drive someone takes away (SECURITY.md). Do not share this folder through Samba or the web gateway. A backup folder that is already readable by others is refused, rather than its permissions being changed without a word.

Files have SHA-256 checksums. Both drives' identities are checked before the work and again before the snapshot is finished. The free space is checked against the size of the copy plus the reserve you set. The app backups and the recovery tools share the same recovery lock. Before Samba is stopped (smb.service), a note is saved so Samba can be started again. At the end, success or failure, Samba is started again only if it was running before. If that fails, the note stays. ExecStopPost and a recovery service at start try again after a backup that was cut off. When a check of the programs that write cannot tell or is not supported, the backup does not run. SMB clients can be cut off during the copy.

Proton and user data may contain symlinks. The backup saves where each one points as a **plain text file** and never reads through it. A restore keeps them as text files, and the report lists where each one pointed. Look at them and make the links again by hand when you take a restored prefix into use. This keeps the backup from following a game's or user's link into unrelated live OS data. So a restored prefix does not run straight away.

After each successful backup, the newest `host_backup.keep_snapshots` finished snapshots are stored (3 on a new server; setup takes 1 to 7) and older ones are deleted. A count from a server set up before 0.50.0 (more than 7, or `0` for every one) stays as it is until you choose a number on setup's backups page. Sockets, FIFOs, devices and filesystems opened inside a folder are skipped and listed under `skipped` in the manifest, instead of failing the backup. Python's `__pycache__` folders are left out: Python makes them again by itself.

The same nightly run brings the encrypted list of app passwords on the media drive up to date (`backups/password-lists`; see [STORAGE.md](STORAGE.md)). If that fails, the snapshot is still made, and the dashboard shows the backup as **Incomplete** with the reason.

A snapshot on the media drive protects the apps drive's and the system drive's settings against losing those drives. It cannot protect the media drive against its own failure. Copies of shared folders that are on the media drive itself are older versions, not a separate backup. The weekly USB copy does not hold these snapshots. It holds your photos, Nextcloud's files, Immich's and Nextcloud's database copies, the password lists and the apps' settings, but not the server's own settings. Copy these snapshots to a big enough separate device or place yourself: they are never copied to the USB drive. **After Linux is installed again**, the snapshots the old Linux made (its Steam saves, its Samba accounts) are stored on top of `keep_snapshots` until you restore from one or press **Delete old backups**: see [RECOVERY.md, "Backups from before a new drive"](RECOVERY.md#backups-from-before-a-new-drive).

### Verify and rehearse restoration

```bash
sudo python3 host-recovery.py verify --snapshot /mnt/nekoserver-media/backups/host-user/snapshot-EXAMPLE
sudo python3 host-recovery.py restore --snapshot /mnt/nekoserver-media/backups/host-user/snapshot-EXAMPLE --destination /srv/host-restore-rehearsal
```

The destination must be a new absolute folder whose parent exists. The tool checks every file in the list, and refuses files that are not in the list, paths that climb out of the folder, links and changed files. Sources are restored under `sourceN` names. `restore-report.json` says which original path each one is, lists the optional paths that were missing, and says that links are plain text. Restored files are private by default. Every file and folder gets back the time it was last changed (saved in the snapshot), so sync tools and age comparisons don't see restored files as new. `--preserve-owners` is optional and needs root. It applies the saved UID, GID and modes to the restored copy only. Saved link text stays 0600.

No live `/etc`, home folder, Samba database or Docker data is overwritten, and no service or container is started. Look at the restored settings before you take them into use. On a new OS, do not replace `/etc/passwd` or `/etc/group` whole: match the user names and numeric IDs by hand. The server's settings belong to the Linux family they came from (Arch Linux / Nyarch, Debian / Ubuntu, Fedora, RHEL / Rocky Linux / AlmaLinux or openSUSE). Don't take one family's package-manager settings into another. Restoring Samba needs the same standalone Samba version and settings, its services stopped, matching users and IDs, the database permissions put back, and a real test login from a client. Restoring Steam needs the chosen user, links you have looked at, saves that fit the games, and a real test of loading a game. Try these on a separate installation before you rely on the backup.

In the NekoServer folder, run `sudo python3 acceptance.py --profile full --save` (it reads your `my-config.json`) after a successful backup or restart. Record `host_restore` with `--save --manual` once you have done it. The tests with sample files prove the checksums, the restore copy and the restart behaviour, not a real restored OS, Steam game or Samba login.

References: [Steam Cloud/data locations](https://help.steampowered.com/en/faqs/view/68D2-35AB-09A9-7678), [Samba database handling](https://www.samba.org/samba/docs/old/Samba3-HOWTO/tdb.html).
