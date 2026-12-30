# Storage and scheduled work

This page says where your files and their backups are stored, how the backups are checked, and what to do when a drive is full, not connected or too small. Three words come back all through this page:

- **The apps drive** is the drive you chose for the apps (their settings and databases), usually an SSD. **The media drive** is the one for films, shows, Nextcloud's files and the backups, often a hard drive (HDD). **The USB backup drive** ("the USB drive" for short on this page) is the optional removable drive for the weekly USB copy, which you can unplug and store away. They keep these names whatever kind of drive each one is. On a server with one drive, the apps drive and the media drive are two folders of that drive. The drive Linux itself runs from is **the system drive**.
- **Add-only** copy: new files are added to the backup, and the copies already there are not overwritten or deleted.
- **Checksum**: a number worked out from everything in a file (SHA-256), which changes when even one byte does. A copy whose checksum no longer matches is damaged. Each backup stores the list of its checksums, its **ledger**. Comparing the files with that list is the **file check**.

The first table says, for each kind of file, where it lives and how it is backed up. The longer sections after it are for when you need the details.

| Content | Working location | Backup policy |
|---|---|---|
| Music audio and downloads | `library/music` and `library/downloads/music` on the drive you chose for music (see "Where each app keeps your files") | No backup of the files unless you switch the music backup on ([MUSIC.md](MUSIC.md#the-music-backup)), and none in the monthly snapshots either. That backup writes to the media drive (`backups/music`). When the music is on the media drive too, that copy gives you older versions of a file, not protection against losing that drive |
| Music app settings, accounts and playlists | appdata on the apps drive | Backed up with the other app settings |
| Immich photos and videos | `photos/immich-library` on the drive you chose for photos | Weekly add-only copy of the originals to the media drive and to the USB drive; weekly copy of Immich's database on the apps drive and the media drive (the newest `photos.database_keep` copies are stored, 4 by default) |
| Films, shows and their downloads | library on the media drive | No backup of the media files; the apps' settings are still backed up |
| Nextcloud files | `cloud/files` on the drive you chose for Nextcloud | Weekly add-only copy of each user's files to the USB drive, with a list of the files you had at each copy (for "as of" restores, RECOVERY.md) |
| Media app settings and databases (Jellyfin, Navidrome, Sonarr, Radarr, Bazarr, Lidarr, Prowlarr, Seerr, qBittorrent) | appdata on the apps drive | Nightly snapshot of the app settings and the monthly snapshot, both on the media drive |
| Immich database and settings | appdata on the apps drive | Weekly database copy (see the photos row; also copied to the USB drive) and the monthly snapshot on the media drive; not in the nightly snapshot |
| Nextcloud database and settings (users, shares, calendars, contacts) | appdata on the apps drive | Nightly backup of its database, settings and program on the media drive (`backups/nextcloud-nightly`), with or without a USB drive, the same number of nights as the other app settings. The weekly USB backup also makes a database copy on the media drive and on the USB drive (the newest 4 in each place), so only when the USB backup is set up. Also the monthly snapshot on the media drive |
| The apps' program files (container images) | Docker on the apps drive | The images in use at each monthly snapshot, in its `images.tar` on the media drive |
| Linux and user settings (Steam, Samba) | system drive, home | Nightly snapshot of the server's own settings on the media drive |

**What goes where.** The USB drive holds:

- the weekly add-only copies of Immich's photos and videos and of Nextcloud's user files;
- the newest 4 weekly copies of Immich's database, each with a note of the Immich version that made it and its checksum, so it can rebuild Immich on its own (RECOVERY.md, "Rebuild Immich from the USB drive");
- the newest 4 weekly copies of Nextcloud's database (RECOVERY.md, "Nextcloud's database").

**NekoServer does not encrypt the USB drive.** Only the app settings and the password lists on it are encrypted. Anyone who has it can read the photos, the files and the database copies (every account's name, email address and password hash, and the calendars and contacts). So store it somewhere safe.

It also holds the newest nightly backup of the app settings, in `app-settings/`. That backup is encrypted for the backup password, like the password list, because it holds the apps' keys. It is copied after everything else. It replaces the one before only once it has been read back and checked. (On a drive with room for one copy only, the one before is deleted first.) Only this server's own earlier copies are ever deleted there. Anything else in `app-settings/` stays, and the week's report names it: a folder of yours, or a copy another NekoServer sealed with its own backup password.

A database copy on the media drive that no longer matches the checksum in its note is never copied. The newest one that still matches goes to the USB drive instead, and the week's report names the damaged one (as it does for the password list below). Each weekly copy of the photos and of the Nextcloud files also writes a list of the files you had then (`.neko-inventory/`). So a restore can leave out what you deleted or renamed.

**Your own folders are not backed up.** A folder you made yourself on the media drive or another drive, or a file you put among the films, is in none of them and is lost with its drive. To have such files backed up, put them in Nextcloud, which the USB drive has a copy of, or choose their folder on the **Family Nest** page ([FAMILY-NEST.md](FAMILY-NEST.md)).

The media drive holds the software side (app settings, databases, the apps' program files, Linux and user settings). It also holds the same add-only copy of Immich's photos, and Immich's database.

"Add-only" means new files are added, and the copies already there are not overwritten or deleted. A file that changed (an edited document, an updated photo sidecar) is saved next to the old one as `name.neko-<date>.ext`. A hidden `.name.ext.neko-latest` note says which copy is the current one. The folder's hidden `.neko-names.json` also says which file each dated copy belongs to. So a file that only *looks* dated (one you named `report.neko-20261022T120000Z.txt` yourself) is restored as a file of its own, never merged into `report.txt`. A dated copy counts as a version only when the backup wrote it down there (or its note names it as the current copy). An older version from before that list began comes back as a file of its own too. At worst you get an extra file, never a lost one. Names may be as long as Linux allows (255 bytes). When a dated name would be longer, its start is saved with a short code (`Long name…~1a2b3c4d.neko-<date>.docx`), and the full name is written down in the folder's hidden `.neko-names.json`. So a restore puts the file back under its own name.

**A file that became a folder (or a folder that became a file).** Say you delete a file `Projects` in Nextcloud and make a folder `Projects` (or the other way round). The old one on the USB drive would then stand in the new one's way. So the weekly copy moves the old one, with its dated copies and their checksums, into `neko-replaced/<date>/` beside that user's `files` folder (the same path inside). Then it copies the new one. Nothing is deleted, and the next copy is not blocked. Restoring that user's files brings these back too, in a folder called `replaced earlier`. A restore leaves out only NekoServer's own bookkeeping files (the checksum list, `.neko-names.json`, the `.neko-latest` notes and `.neko-part` copies that did not finish). A file of yours that happens to start with `.neko-` is restored like any other.

The weekly USB copy needs only the apps you set up. With Nextcloud and no Immich, it copies just the Nextcloud files (and with Immich and no Nextcloud, just the photos). The password list and the app settings go every week, whatever is set up. With neither Immich nor Nextcloud, only they are copied. The USB drive must be a disk of its own. Setup and every weekly copy refuse a partition of the system drive, the apps drive or the media drive. (When Linux itself is on a Btrfs pool over several disks, each of them counts as the system drive.) "How backups are verified" below says what happens to damaged copies. Nextcloud's previews, trash and caches are not copied, and group folders are not covered.

**The USB drive is full.** The photos and Nextcloud files that do not fit are left out and named in the weekly report. 2 GB stays free for the database copies, the password list and the checksum lists, so those are still copied. The dashboard says that the drive is full and tells you to use a bigger one. Don't delete anything on the USB drive to make room. Deleting files on it does not help: the next copy puts the photos back, and the USB drive holds the only copy of older versions of Nextcloud files. Use a bigger USB drive as described below, and keep the full one as an older copy. Only one USB backup drive is used at a time. A second one for the same copies (to store one away from home, say) is not supported yet. For copies away from home there are backup cards and Family Nest ([BACKUP-CARDS.md](BACKUP-CARDS.md), [FAMILY-NEST.md](FAMILY-NEST.md)).

**The USB drive not plugged in** on the night of the weekly copy: that week's copy is not made. The dashboard says that the drive was not plugged in. It is a warning, not an urgent alert, and with phone alerts on your phone hears of it too. Plug it in, and the next weekly copy catches up with everything since.

**Another USB drive.** The weekly copy goes to the one USB drive you chose at setup, found by its filesystem identity (UUID). If a different drive is plugged in (a new one, or the old one formatted again), the copy is not made, and the dashboard says that the USB backup drive you chose at setup is not plugged in. To use the new drive:

1. Take `"external_backup_uuid"` (and `"external_backup_fstype"`) out from under `"photos"` in your `my-config.json`.
2. Run `sudo bash install.sh` again, and choose the new drive when setup asks for the USB backup drive.

The next weekly copy then fills it from the media drive: every photo and Nextcloud file again, the newest database copies and the password list. Nothing is written to the old drive. Keep it as an older copy, or wipe it yourself.

**When the server starts.** NekoServer adds lines to `/etc/fstab` that open the apps drive and the media drive at start. (`/etc/fstab` is the file of drives Linux opens at start. The original is saved once as `/etc/fstab.nekoserver.bak`.) Each drive gets up to 90 seconds to appear, enough for a big hard drive or one in a USB case to spin up. If a drive still doesn't appear, the server starts anyway. But Docker and the apps stay stopped until it is connected again, so that nothing is written to the system drive by mistake. Plug the drive in (or check its cable) and restart.

A Btrfs drive that was already opened with a subvolume when you picked it keeps that subvolume (saved as `"subvolume"` under the drive in your settings). So a restart opens the same tree. Every check that the right drive is open (setup's, the backups' and Docker's start check) also checks that subvolume. An encrypted (LUKS) drive, or an LVM volume or RAID array on encrypted drives, must be unlocked by Linux at every start: listed in `/etc/crypttab` without the `noauto` option. Setup says which one is not, also for a drive already in your settings (settings reused after reinstalling Linux, with the drive opened by hand).

**A Btrfs pool over several drives** is recognised by its UUID, whichever of its drives Linux names as mounted. When the pool holds Linux itself, every drive of it counts as the system drive. Setup tells the drives of a pool apart from copies of one drive by each drive's own Btrfs device ID. It can read that ID only with `sudo`, and says so instead of calling the drives copies.

**A copy of the apps drive or the media drive left connected** (made with `dd` or Clonezilla) carries the same UUID. Linux opens the drives by UUID, so it could open the copy instead. Docker's start check and setup's drive check then refuse, and say that two drives look the same, so one is probably a copy of the other. Unplug the copy. The drives of one Btrfs pool are not copies. If the check can't be made (lsblk or blkid can't say), the drive is used as before. Only a whole drive (or, on Btrfs, a subvolume) can be the apps drive or the media drive. When just a folder of an ext4 or XFS drive is opened at the drive's folder, setup stops and says to close it (unmount it).

The system drive (the drive Linux runs from) is never offered as the USB drive. That is any disk with a partition opened at `/`, `/boot`, `/efi` or `/boot/efi`. All the places a Btrfs system partition is opened at are looked at, not only the first. It can be chosen as the apps drive or the media drive, for a server with one drive. NekoServer then stores that part in a folder of it (`/var/lib/nekoserver`), and setup says what that means before you choose. If that disk fails, Linux and what is stored there are lost together, and a full disk stops Linux too.

Navidrome, Lidarr and qBittorrent's music category use the drive chosen for music. Local imports send music there and videos to the media drive. Downloads that are not finished may use the shared temporary folder you set. A finished download is shared until it has been uploaded twice, or for 7 days. Then qBittorrent stops it, and Sonarr, Radarr or Lidarr delete it from the downloads folder (the film, show or album stays in the library). Without such a limit, a download is shared for ever and its files stay in the downloads folder. Setup sets the limit only while qBittorrent has no seeding limit. A limit of your own (qBittorrent, *Tools*, *Options*, *BitTorrent*, *Seeding Limits*) stays as it is. Keep its action at *Stop torrent*, because the apps delete only stopped downloads. Setup also switches off qBittorrent's UPnP / NAT-PMP, so it never opens a port on your router by itself. NekoServer does not move watched videos between the apps drive and the media drive.

## Backup cards

With **Backup cards** switched on (on the dashboard's **Add apps** page, or on setup's first page), Immich's original
photos and videos and each person's Nextcloud files are also copied onto SD cards or USB
sticks that you store somewhere else. The cards are numbered. Every night one of them is
plugged in, NekoServer adds a little more to it (an hour after the other nightly backups).
The copy is add-only, and each file is checked against its checksum. You choose the cards
on the dashboard's Backup cards page. NekoServer never formats or erases one. How to use
them, what happens when a card is full and how to get files back:
[BACKUP-CARDS.md](BACKUP-CARDS.md). Without the server: [CARD-RECOVERY.md](CARD-RECOVERY.md).

## Where each app keeps your files

Setup asks once, after the drives are chosen, where four things go: **Immich's photos and videos**, **the films and shows** (with their downloads), **the music library** (with its downloads: Lidarr moves finished downloads into the library, which only works on one drive) and **Nextcloud's files**. For each one, you choose the apps drive (faster), the media drive (more room), or another drive connected to the server. The better one for this server is offered first, and Enter takes it:
- Photos and music go on the apps drive when it is big enough to hold them for years (500 GB or more for photos, 400 GB for music). Otherwise they go on the media drive.
- **Photos on the media drive:** the weekly photo archive copy (`photos/archive`) is always on the media drive, so it is then on the same drive as the photos. It stores older versions, but losing that drive (or the NAS it is on) loses both. The weekly USB copy is then your only copy on another drive. Setup says so, and asks for the USB drive.
- Films and shows, and Nextcloud's files: the media drive is offered first, because they keep growing and don't need the speed. You can still choose the apps drive.

The apps' settings and databases stay on the apps drive. (Installing one group's apps on another drive is not offered yet. A server whose settings already name one, under `"install"`, keeps working with it.) Every backup, restore, check and update follows your choice. The weekly copies, the photo archive, the repair menu, the monthly snapshot and the update's checks all read where the files are from your settings (`"locations"` in `my-config.json`).

A place that already holds files stays where it is: servers set up before 0.46.0 keep photos and music on the apps drive. If you change `"locations"` by hand while the files are still on the other drive, setup stops, because the app would start with an empty folder. Moving them is a separate piece of work: stop the apps, copy the folder with `rsync -aHAX`, then change the setting.

**After data was moved on the dashboard's Drives page.** A move, a switch back (**Switch Photos back to …**, say), or an Extra drive added or stopped is also written down in `/etc/nekoserver-os/places.json` on the system drive (readable by root only). That file names the Extra drives (`d3`, `d4`: their identity and filesystem) and `"locations"` (which kind of files is on which drive). It also names the folders of films, shows and music connected or made on the Media folders page. It does not name the apps drive or the media drive themselves. Setup, setup run again, the recovery menu, `migrate.py`, the upgrade and the uninstaller read it after your `my-config.json` (the uninstaller only reads it, to delete on the right drives).

When the two differ (a copy of `my-config.json` from before the move, say), the places in that file are used, the settings file is brought up to date, and one line says so: "Your files were moved on the dashboard, so NekoServer uses them where they are now: ...". So a hand edit of `"locations"` or of an Extra drive, made after a move on the Drives page, is replaced. Change places on the Drives page instead. (A place you choose in setup's own drives questions updates the file too.) To make `my-config.json` decide again, delete `/etc/nekoserver-os/places.json` and run `sudo bash install.sh`. The next change on the Drives page writes a new file. Do this only when the file's places really are where the files are. Otherwise the apps start on empty folders. A server whose Drives page was never used has no such file, and nothing changes for it. A damaged file is not used, and the settings file is used as before.

**Adding a drive later** (a second hard drive because the films no longer fit, say). On a server that is set up, setup does not ask again where the films, the photos, the music or Nextcloud's files go. They stay where they are. The dashboard's **Drives** page does this ([DASHBOARD.md](DASHBOARD.md#drives)). Connect the disk and press **Use this drive** (or **Erase and prepare**), and it becomes an Extra drive. Then you can do one of two things:

- Give the films, shows or music more room on it. **Use for films, shows or music** makes a folder there, beside the library, and new downloads can go to it.
- Move one kind of files to it whole, with **Move to…**. Photos and Nextcloud's files stay in one place, so they are moved, never spread over two drives.

The apps' own settings and databases are not moved this way. To put a whole drive in place of another, `migrate.py` copies everything onto it and switches over, and leaves the old drive as it was ([Moving to a bigger drive](#moving-to-a-bigger-drive), below).

### Folders of films, shows and music you already have

You can use folders of your own where they are (on another drive of the server, or on a NAS), beside the NekoServer library. Setup asks for them, and later the dashboard's **Media folders** page adds one, or disconnects one with **Disconnect folder** ([DASHBOARD.md](DASHBOARD.md#media-folders)). Each kind (films, shows, music) can have up to 8 such folders. So a film collection already spread over two drives can stay where it is. What NekoServer downloads still goes to one place.

Each folder is connected under `library/existing` on its group's drive, and every app sees it at `/data/existing/<name>`. The name is `movies`, `tv` or `music` for the first one, `movies-new` for a folder that release 0.51 used only for new downloads, then `movies-2`, `movies-3` and so on. A folder keeps its name for as long as it is connected. So disconnecting one does not move the others in Jellyfin, Navidrome, Sonarr, Radarr or Lidarr. Nothing in your folders is changed, and they are not in NekoServer's backups (except music on a NAS, when you said yes to backing it up: see [MUSIC.md](MUSIC.md)). Keep your own copy of them.

## Drives on a network storage box (NAS)

NekoServer can use disks on a NAS for the **media drive** and the **backup drive**. This is **experimental** (SUPPORT.md): tried in a test lab, not yet on many real NAS boxes. It needs a NAS that offers **iSCSI** (a WD My Cloud EX, Synology, QNAP and most others do), or one that shares folders over NFS ([below](#folders-a-nas-shares-over-nfs)). iSCSI hands the server a virtual disk over the network (a *LUN*), and the server uses it like a disk of its own. The apps drive stays on the server (by USB 3, or inside it). It holds the databases and setup's own notes.

**On the NAS first** (on a WD My Cloud EX4100: *Storage > iSCSI* in its web page):
1. Switch iSCSI on.
2. Make one *target* with one *LUN* on each pool: one on the media pool (the 2 TB mirror, say) and one on the backup pool (the 1 TB mirror). Use the pool's full size.
3. Allow only your server on each target. Setup shows your server's name for that (its *initiator name*, `iqn.…`) at the start of the NAS step.
4. Give the NAS a fixed address on your router, and your server too.

**Then in setup:** on setup's first page, switch on *My media and backup drives are in a NAS (a storage device on my home network)*. Setup installs the iSCSI tools and shows your server's initiator name. Then it asks:
1. The NAS's address.
2. Which targets to use.
3. Whether the NAS asks for a CHAP login. The password is saved in the target's own settings, readable by root only, not in `my-config.json`. Setup reads it back after saving it, and checks at every run that it is still there. When it is gone (open-iscsi lost it), setup asks for it again, or stops with a message when no one is there to type it. When the NAS refuses the login, setup says so and asks for the CHAP login once more. **After installing Linux again**, setup puts back your server's iSCSI name from your settings (`"initiator"` under `"network_storage"`; the server settings backup has it too), so the NAS still knows your server. It asks for the CHAP password again: that is not in any backup.

Setup signs in to the NAS, and again at every start. It lists each LUN with its size, its filesystem and its identity (WWN). Every setting it saves for a target (sign in at every start, the waits below) is read back. If one didn't stick, setup stops and names the target. A target you chose before that the NAS no longer lists stops setup too, instead of being dropped from the settings without a word.

**NekoServer never formats a LUN.** For an empty one, setup shows the exact command (`sudo mkfs.ext4 -L neko-media1 /dev/disk/by-path/…`). Check the size and the LUN number, run it, then run setup again. After that, the drive step offers the LUNs like any other disk, marked *on the network storage box*, but never for the apps drive.

**Each LUN belongs to your server alone.** If another computer opened the same LUN at the same time, it would damage it. Other computers reach the files through the apps and NekoServer's shared folders. The NAS's own shares do not show what is inside a LUN.

**At every start**, the network comes up first. Then the server signs in to the NAS, then the LUNs are opened, then the apps start. "The network comes up first" needs the service that waits for it (`systemd-networkd-wait-online` or `NetworkManager-wait-online`). Setup switches it on. It stops when there is none, or when it can't be switched on, because the drives would then be looked for before the network is there. If the NAS is off, the server still starts, and the drives show as not connected. The check every minute (below) sees when the NAS answers again and signs in. Then the drive-return service opens the drives and starts the apps. Tried in the lab: the NAS switched on only after the server had started.

**When the NAS is away:**
- **Up to ten minutes** (a restart, a cable, a firmware update): reads and writes wait for it, then go on. Tried in the lab: a 200-second outage only paused the writes. Linux's defaults give up after two to three minutes, which broke off the filesystem, so setup raises them.
- **Longer:** the writes fail, and Linux makes the drive read-only to protect it (it still shows as open). A check every minute tries a small write on each NAS drive. When one fails, it stops the apps that write there, so nothing carries on half-written, and the dashboard shows the drive as **Not taking new files**. If stopping them fails, the next check tries again, and any app that started again meanwhile is stopped again. The dashboard also reads the drive's own error count (ext4 keeps one). A drive that had errors is shown as one to check even after it takes writes again, until it has been checked. To check it, run `sudo bash install.sh --recover` in a terminal, and choose **Check or repair a drive**, then **Check a drive that stopped taking new files**. (The read-only protection and the repair are for **ext4**, the filesystem setup's `mkfs.ext4` command makes. On an XFS or Btrfs LUN the menu closes the drive and gives you the command to check it with.) The menu waits when something else is at work (a drive move, an update, a backup), and says so. Otherwise it stops the apps and closes the drive (never by force). With your yes, it checks and repairs the filesystem (`e2fsck`). Then it opens the drive again, makes sure it takes writes, and starts the apps.

**What your server can and can't see.** The dashboard shows the connection to the NAS, whether each drive takes writes, and its free space. The disks' health (SMART) and the RAID are inside the NAS: **keep the NAS's own alerts on.**

**One box, one risk.** With the media drive and the backup drive in the same NAS, a fault of the NAS (its power supply, a setting) can take both. The weekly USB copy holds your photos, Nextcloud files and database copies, not films and shows. When you can, store a second copy of what matters somewhere else.

## Folders a NAS shares over NFS

The **media drive** and the **backup drive** can also be folders the NAS shares over **NFS**. That is for a NAS that has no iSCSI, or when you want the files to stay visible on the NAS itself. It is **experimental** (SUPPORT.md). The apps drive is never one: it holds the databases and setup's own notes. SMB (Windows shares) is not supported.

**NFS is slower** than a drive connected to the server, and than an iSCSI disk on the same NAS. It is fine for films, music and backups.

**NFS trusts your server's address, not a password,** and its files cross the home network unencrypted (NekoServer sets up no Kerberos and no NFS over TLS). So a NAS folder is only as safe as your home network. A device on it that takes your server's address can read and change everything in the folder, backups included. Keep the NAS and your server on a cable, ideally on a network of their own (a separate VLAN), and prefer iSCSI with a CHAP password where the NAS offers it.

**On the NAS first:**
1. Switch NFS on (version 4 where it is offered; version 3 works too).
2. Share one folder for the media and, if you want, a second one for the backup, on other disks of the NAS when it has them. Neither may be inside the other.
3. In each folder's NFS permissions, allow your server's address, with **read and write** access and **without squashing**. The NAS must not turn your server's administrator into a guest ("root squash"), nor store every file as one account ("all squash", "map all users"). The setting is called `no_root_squash`, *Squash: no mapping* or *Maproot user: root*, depending on the NAS.
4. Give the NAS a fixed address on your router, and your server too.

**Then in setup:** switch on *My media and backup drives are in a NAS (a storage device on my home network)* and give the NAS's address. Setup looks at what answers there: iSCSI, NFS or both (then it asks which to use). For NFS it installs the NFS tools when they are missing (`nfs-common` on Debian and Ubuntu, `nfs-utils` on Arch and Fedora, `nfs-client` on openSUSE). It lists the folders the NAS shares (`showmount -e`), and asks which one is the media drive and which the backup drive. You answer with its number, or type it as the NAS names it (`/volume1/media`). A NAS that speaks only NFS version 4 gives no list: type the folder. A shared folder whose name has a space or a letter other than A to Z (`My Films`, `Música`) cannot be used, because it goes into `/etc/fstab` as it is. Setup names it, and you rename it on the NAS (or share another folder). Enter alone uses a drive on the server for that instead.

**Each folder is tried out before it is used.** Setup opens it privately and checks, as root and as the apps' account, that:
- files can be written and read back
- a file given to the apps' account stays theirs, with its permissions
- a file lock one program holds is refused to another
- root stays root (the backups write down who owns each file)
- the size and the free space the NAS reports make sense, and the media folder is big enough

If one of them fails, setup stops there and says which one, with what to change on the NAS. Nothing is opened for good and nothing is saved. The folders are tried again at every setup run.

**How it is mounted.** The media folder gets a line in `/etc/fstab` by its address (`192.168.1.20:/volume1/media`), with `_netdev`, `nofail` and a systemd automount. So a NAS that is off does not keep the server from starting, and the folder is opened the first time it is used once the NAS answers. Writes wait for a NAS that stopped answering (`hard`) instead of leaving cut-off files. The backup folder is opened only while the weekly copy, the monthly check or a restore uses it, like a USB drive.

**When the NAS is away.** Reads and writes wait for it, and go on when it answers again. If it was off when the server started, the apps stay stopped. The check every minute sees when the NAS answers again, opens the folder and starts them. The dashboard shows the drive as on the network storage box, whether it takes writes, and its free space. The disks' health is inside the NAS: keep its own alerts on.

**What NekoServer does not do for a shared folder.** It never formats or repairs anything on it (the filesystem is the NAS's), and `migrate.py` does not move it. It cannot tell apart two folders the NAS serves under the same address. When you change which folder that address names, run setup again. To go back to a drive on the server:

1. Stop the apps.
2. Copy the folder's contents to the new drive (`rsync -aHAX`).
3. Take `"media_hdd"` out of `"storage"`, and `"media"` out of `"nfs"` under `"network_storage"`, in `my-config.json`.
4. Take the folder's line out of `/etc/fstab`.
5. Run setup again to choose the drive.

## How backups are verified

Every backup tree has a **checksum ledger**, `.neko-ledger.json`, at its top: the photo archive on the media drive, its copy on the USB drive, and the Nextcloud copy on the USB drive.

- **Recorded once, never replaced.** Every checksum is SHA-256. A file's checksum is written down the moment a copy of it is first checked. It is never updated afterwards, even when the file on a drive changes, so damage can never become the "expected" content.
- **Unverified until confirmed.** Files backed up before the ledger existed have no checksum. They stay *unverified* (the dashboard log says how many) until two separate copies agree: the archive file and the Immich original, or the media drive's and the USB drive's copies. Then the agreed checksum is written down.
- **Every copy is checked three ways.** The data is hashed while it streams into a temporary file. The file is flushed to disk (fsync) and read back from disk. And the source is hashed again. The file takes its real name (never over an existing one, and then the folder is flushed too) only when all three match and the source did not change during the copy (same size, modification time and status-change time).
- **The ledger is written last.** It is written to `.neko-ledger.json.<uuid>.tmp`, flushed, renamed, and the folder flushed, always after the files it lists. Only one task writes it at a time.
- **Two ledgers back each other up.** The USB copy of the photo archive has its own copy of the ledger. A checksum either one has is saved in both. If the media drive's ledger is lost or incomplete, the USB drive's still says which copy is good (and the media drive's ledger takes those checksums back). A copy that fails part way leaves the USB drive's ledger as it was. If the two ever have different checksums for a file, neither decides: both copies stay and are reported. **Fix damaged backup copies** (in the recovery menu, under **Check or repair a drive**) then shows each copy with the list it matches, and asks which one is right (or leaves both as they are). Only the copy you choose is written into both lists afterwards. A USB ledger that can't be read is set aside as `.neko-ledger.json.unreadable-<time>`, never written over.

When copies disagree, the ledger decides:

| Media drive archive | USB copy | What happens |
|---|---|---|
| matches | matches | Nothing to do |
| matches | damaged | The USB copy is moved to `neko-damaged/<time>/` on the USB drive and copied again from the media drive |
| damaged | matches | The USB copy stays; the media drive's file is reported as damaged and never copied onto the USB drive |
| damaged | damaged | Both stay untouched, and the backup fails with a CRITICAL message |
| no checksum, copies equal | | The checksum is written down |
| no checksum, copies differ | | Both stay untouched and are reported |

A damaged archive file whose Immich original still matches the ledger is replaced from the original (the damaged one is moved to `neko-damaged/` on the media drive). Damage fails the backup, with the file names, after the rest of the copy has finished. A damaged first copy never stops the file's later versions from being saved. When the original was edited since, the new content is still saved as a dated version (`name.neko-<date>.ext`), and the damage is still reported.

**Seeing and fixing problems.** The dashboard's Backups page shows the result of each copy's last file check (**Passed**, **Some files unchecked** or **Failed**), with how many files are not checked yet and how many are damaged. An alert goes out when anything is damaged. To fix them, run `sudo bash install.sh --recover` and choose **Check or repair a drive**, then **Fix damaged backup copies**:
- A file with a saved checksum is fixed from whichever copy still matches it: the media drive, the USB drive or the Immich original (for Nextcloud: the live Nextcloud file).
- If none matches (or the saved copy is gone), it can't be repaired. This is common for Nextcloud files, whose only backup is the USB drive: the file was edited or deleted since, or the damaged copy is an older dated version. You choose: **Keep it as it is for now**, or **Accept that this saved copy is lost**. Accepting moves the copy to `neko-damaged/<time>/` (where it stays, never deleted) and takes it off the checksum list, with a note of when and why (`"retired"` in the list). The checks then pass again, and the next weekly copy saves the file's current content anew. Until you decide, the monthly check finds the same damage every month and stops before the monthly snapshot. Its message says to use this option. A photo copy is offered as lost only with the USB drive plugged in, so its second copy is looked at first.
- A file with no saved checksum whose copies differ is settled by the Immich original when it matches one of them. Otherwise you choose the right copy. Its checksum is then written down.
- Damaged copies are moved to `neko-damaged/<time>/`, never deleted.

**Missing files.** Every copy also compares the ledger's list with the files really there. A backed-up file missing from the media drive's archive, whose USB copy still matches, is reported as missing (it can be repaired from the USB drive). A file that is gone or damaged everywhere is critical. A restore stops before copying anything if a file the ledger lists for that folder is missing.

**Quick checks and full file checks.** Path, size, modification time and status-change time are used only to skip files that have not changed since they were last copied. They never prove that a file is intact. Files named by a current-version note are read every week. Once a month, as the very first step of the monthly check, every copy on the media drive and (when it is plugged in) the USB drive is read in full and compared with its saved checksum. That finds silent bit rot that leaves size and dates unchanged. Only then does the monthly check take its snapshot. Damage found stops it before that, and the dashboard says which files. The weekly copies don't do this full read, so they stay quick.

**File dates.** A saved copy on the media drive or the USB drive is dated the moment the backup wrote it, not the day the photo or document was last changed. The quick checks above go by that date (a copy written after its original last changed needs no second read), so it can't be set to the original's date. The original's date is saved instead in the checksum list beside the copies (`.neko-ledger.json`, `mtime_ns` in each file's row), on the media drive and on the USB drive, for each saved version of a file. **A restore from the recovery menu gives every file its original date back**, once the restored copy has passed its checksum. This matters for photos without a date inside them (scans, screenshots, pictures from messengers): Immich files those under the file's date. Two cases keep the date of the copy or of the restore instead: files you copy off the backup drive by hand, without the recovery menu, and copies made before this was added whose original is gone. (A copy whose original is still there gets its date noted by the next backup.)

**Restores.** The recovery menu checks every file it restores against the ledger of the backup it reads from. A damaged file, a file or folder that can't be read, or a symlink in the backup stops the restore, with the file named. Nothing is restored from a partial list. Files without a saved checksum are restored and counted as unverified. Paths in a ledger must be plain relative paths (no `/` at the start, no `..`), or the whole ledger is refused.

## Weekly photo protection

The photo copy to the media drive copies the originals and makes the database copy in one go. It runs **Sunday at 02:15** unless setup was told otherwise: 45 minutes before the weekly USB copy, on its day (`backup_times` in [README.md](README.md#optional-settings)). It uses your `timezone` setting. Where 02:15 does not exist on the Sunday the clocks go forward (New York, Berlin), it runs at 01:45 instead, so the USB copy never takes a week-old one. It copies photos that have settled from the apps drive to the media drive, add-only, and checks the bytes. It makes the database copy and checks the database copies on the apps drive and the media drive. Both share one worker and one recovery lock.

**Immich is paused for a moment each week.** The photo copy to the media drive works in two passes, so the photo copy and the database copy are from one moment:

1. With Immich running, it copies the new photos and videos. Files changed in the last 10 minutes wait: they may still be uploading.
2. It notes what runs (`/etc/nekoserver-backups/immich-resume.json`), and stops Immich's server and machine-learning containers gracefully. The database keeps running. It checks with Docker that none of them still runs. (If one does, nothing more is copied and Immich is started again.)
3. It copies what came in meanwhile. Now every file is copied, also the newest ones: nothing can be half-written while Immich is stopped.
4. It makes the database copy and starts Immich again.

The week's copy counts as done only when both the photo copy and the database copy were checked. A photo upload cut off by the pause may leave a partial file that is copied too. Immich doesn't list it, and the phone sends it again. The pause is usually a minute or two, and the log says how long it was. Uploads from the phone app wait and carry on by themselves.

Immich is started again whatever happens: also when the copy or the database copy fails, when the backup is stopped, or when the power goes. A note in `/etc/nekoserver-backups/immich-resume.json` says what to start. The backup's own stop step and `nekoserver-immich-resume.service` at the next start use it. Starting Immich again needs only the apps drive, Immich's own drive. So a media drive that dropped out part way (the likeliest reason a weekly backup fails) does not keep Immich stopped until the next week. When a drive that was not connected is connected again, the drive-return service runs `nekoserver-immich-resume.service` too. If Immich was not running when the backup started, it is left stopped.

Why this order: a restore from the USB drive alone uses the newest database copy and the photo copy beside it, so no photo the database names may be missing from the copy. Damage found in the photo copy is reported, but never keeps the database copy from being made. A file that became a folder (or a folder that became a file) in Immich's library is moved aside into `neko-replaced/<date>/` at the archive's top, as for Nextcloud files, and the USB copy follows. Restoring photos brings these back too, in `replaced earlier`. The next backup deletes a partial copy left by a backup that was cut off (`.neko-<code>.neko-part`), also when its file was deleted meanwhile. A database copy that was cut off (a power cut) leaves an `immich-<date>.sql.part` file. The next backup deletes it once it is over an hour old. The database copy also has its own 30-minute limit inside the database container, so a copy that hangs is really stopped there. The dashboard's archive and database cards use this combined result, and count a backup as late after a week.

**Nextcloud is paused for a moment each week too.** The weekly USB copy makes Nextcloud's database copy, and its last pass over the files, with Nextcloud paused. So a file renamed or deleted during the copy can't leave a database copy that names a file the USB drive lacks (the checksums can't tell that). It works like this:

1. With Nextcloud running, it copies the new and changed files.
2. It notes what runs (`/etc/nekoserver-backups/nextcloud-resume.json`), and stops Nextcloud's web app and its cron task gracefully. The database keeps running.
3. It makes the database copy, copies what changed meanwhile, and starts Nextcloud again.

Nextcloud is offline while it is paused (usually a minute or two; the log says how long), and the apps on phones and computers sync again by themselves afterwards. It is started again whatever happens, like Immich: the backup's own stop step and `nekoserver-nextcloud-resume.service` at the next start use the note, and the next weekly copy starts it first. A last pass that has not ended after an hour (a USB drive or a NAS folder that stopped answering) ends the week's copy there. Nextcloud is started again, the backups' lock is let go, and the Backups page says why. The pause waits for the backups' shared lock. When the monthly check is under way (it makes its own copy of Nextcloud), or another task holds the lock for 30 minutes, the files are still copied, but that week has no database copy, and the backup shows as **Incomplete**.

The USB copy runs **Sunday at 03:00** unless setup was told otherwise (the weekly day and time of `backup_times`). If the photo copy to the media drive is still running then (a first big archive, say), it waits for it to finish (up to six hours) and then copies everything, instead of failing. It waits for a restore from the USB drive in the recovery menu the same way. The right USB drive must be connected. Otherwise the copy fails where you can see it, without writing to the system drive. All of NekoServer's photo timers are weekly. A week missed because the server was off is caught up when it starts again (the timers are `Persistent=true`). So the copy may then run during the day, and pause Immich and Nextcloud for a minute or two, as it does at night. Files changed in the last ten minutes wait for the next copy, so they are complete (the log counts them). A photo dated in the future (a camera or phone with a wrong clock) is copied at once, not held back until that date comes; every copy is checked byte for byte anyway. A photo or folder deleted, renamed or changed while it is being copied is left for the next copy (the log counts these), instead of failing the whole copy. So a new upload can wait about a week for its first copy.

The weekly USB copy does not hold the shared lock for the whole copy, because a first or big copy can take hours. It waits for the lock only to check that no monthly check or app update is under way, then lets it go. If it cannot start because of that (or the wait runs out), the dashboard shows the reason like any other failed backup. Nextcloud files whose names are not valid text (UTF-8, usually from an old system with another character set) are left out. The report names them and says to rename them, instead of the whole Nextcloud copy stopping. When a copy on the backup is dated after the current time (written while the clock was ahead), the quick weekly check compares it by content instead of trusting its date. The monthly full snapshots, taken with the apps stopped, and the separate restore tests stay switched on.

Immich's own database backup on the apps drive is separate from these copies NekoServer makes to the media drive and the USB drive.

## Removed recurring work

`monitoring.enabled: false` (the default) switches off and stops the hourly app health checks and their worker. The checks before and after an app update, and checks you start yourself, are still there. The dashboard still collects the status of the server and the containers. It shows the app health checks as **Off**, and does not show old failed ones.

When the music backup you switched on runs, music files changed in the last ten minutes (an album still being added) wait for the next backup and are listed in its log. The rest is backed up, instead of the whole backup failing. A file dated far in the future (a wrong clock) is backed up at once. Only the waiting files are left out of that backup's list. Anything that changes while it copies fails the backup. `music.backup_enabled: false` switches off and stops the music backup timer and its worker. The monthly snapshots leave out the music files and music downloads too. The apps' accounts, playlists and settings are still in the usual app backups. Earlier backup files stay; no data of yours is deleted. The music backup's command-line tool and its restore reader are still there for when you use them by hand, also for old file lists.

The clean-up steps stay in the setup plans, so applying the current full, media or music setup can switch off the old timers. NekoServer recognises its own unit files before it changes services. Files an administrator made are left as they are, and reported for you to look at. The server check then expects a timer that is switched off to be missing or not running.

## When the hard drive rests

The standby timer for a hard drive on SATA is **60 minutes** (`hdparm -S 242`), and setup keeps the server itself from going to sleep ([SERVER-OS.md](SERVER-OS.md)). Reading the drive's health (SMART) does not wake a resting disk. Playing videos from the media drive, Nextcloud activity, torrents being shared, the apps' own scans, the nightly app backups, the server settings backup, the weekly photo copies and the monthly check can still wake it. How the drive rests and how long it takes to wake up depend on your drive. Every drive of a Btrfs media drive pool gets the timer, not only the one Linux names as mounted. An encrypted (LUKS), LVM or RAID media drive keeps its own power settings ("left to the drive itself").

The planned tasks run in NekoServer's background program (Rust). Python does setup and the recovery you start by hand. NekoServer never erases a drive by itself. The Drives page erases a disk only when you press **Erase and prepare** (or **Erase and use as the replacement**) and confirm. **Erase and prepare** leaves the last 128 MB of the disk unused, so that a second drive of the same size, which may be a little smaller, can mirror it one day. MONTHLY-MAINTENANCE.md, APP-BACKUPS.md and HOST-BACKUPS.md say how many snapshots are stored. Old copies are not cleared out of the add-only photo and Nextcloud copies.

## Your drives test themselves

Every drive counts its own faults, and most drives can test themselves. NekoServer has each drive do that once a month and follows its counts from day to day. **Server health** shows the result on each drive's card, with more under **About this drive's health**.

**The test.** The drive reads its own surface. NekoServer only starts the test, looks how far it is and stops it. It writes nothing to your files or partitions.

| Drive | Its monthly test |
| --- | --- |
| Hard drive on SATA | Its whole surface, in parts of about 45 minutes over several nights. A drive that can't be tested in parts gets its long test in a night with room for it, or else its short one. |
| SSD (SATA or NVMe) | Its own short test, about two minutes. For an NVMe SSD this needs smartctl 7.4 or newer. Debian 12 has an older one, so the card then says to install the newest Linux updates. |
| Drive in a USB case | The short test, when the case lets it through. A hard drive's whole surface is read only after two short tests ended properly. A case that cuts the long test off three nights in a row gets only the short one from then on. |
| Drive in a mirror | As the same drive alone, one drive at a time, and never while the mirror lacks a drive or is being rebuilt |
| USB backup drive, USB stick, memory card, drive in a network storage box | None |

**When.** `nekoserver-drive-test.timer` tries at 10 and 40 minutes past each hour between midnight and 07:00, in your `timezone`. A new round begins on the 2nd, because the 1st belongs to the monthly check. A test starts only when all of this is true:

- No backup, restore, update, check, upgrade, setup, drive change or Family Nest task is running or left unfinished. No mirror is being rebuilt, checked or scrubbed.
- The next backup or update is more than 15 minutes after the test would end.
- Jellyfin has no film open, and the drive did little in the last two minutes.
- The drive is awake, and a hard drive is cooler than 50 °C. A drive that always sleeps at night is woken after ten nights without a test, at most once a night.
- The drive is not failing. A failing drive is not worked harder.

While a test runs, NekoServer looks every 15 seconds whether another task has begun. If one has, it stops the drive's test, and that part is done again another night. The same happens after a restart. A test that was stopped or cut off is never counted as a fault of the drive. A missed night is not caught up in the daytime.

**Test this drive now** on the drive's card (with the PIN) tests the whole drive at once, also in the daytime. It waits while another task runs, then goes on. **Stop this test** ends it.

If Linux already tests the drives on a schedule of its own (`smartd` with `-s`), NekoServer starts no tests. It only reads how those ended.

**What the alerts mean.** A count from years ago says nothing about today, so the first count NekoServer sees is only the starting point. An alert needs a count that grows or stays, in at least two readings.

| Alert | It comes when |
| --- | --- |
| **Check the cable** | Errors between the drive and the server grew by 10 or more in 7 days, on at least two days, or by 100 or more in one day, and nothing else about the drive got worse in 30 days. After you press **I checked the cable**, only new errors count. |
| **Trouble reading some places**, **signs of wear**, **did not pass its self-test** | A sign of damage: a place that could not be read for a day, 10 or more such places at once, data the drive could not give back, worn places replaced with spare ones, or one failed test. Many drives with such a sign go on for years. The alert is calm: the drive still works, so check your backups and have a new drive ready. It ends by itself once no place was unreadable for 14 days, nothing else grew for 30 days and a whole test passed. |
| **Replace the drive** | The drive is very likely failing: its own verdict is "failing" twice in a row; or the same part failed its test on two nights; or within 30 days it failed 150 times or more to give back data, or 50 times or more while new places became unreadable; or within 30 days 500 or more places became unreadable and 20 or more were replaced with spare ones. This alert stays until the drive is replaced. |
| **The drive is worn** | An SSD has used 90% or more of the writing it was made for. That is age, not damage. |

Many drives fail without any sign. Your backups are what protect your files.

NekoServer keeps each drive's counts in `/var/lib/nekoserver-drives/health`, on the system drive, so they are still there when the drive they are about is gone. The file is named after the drive itself, so it follows the drive to another socket. Two drives that give the same identity can't be told apart, and neither gets a history. To see what the last test run did:

```bash
systemctl list-timers nekoserver-drive-test.timer
sudo journalctl -u nekoserver-drive-test.service -n 30 --no-pager
```

## If a drive disappears

When the apps drive or the media drive disappears while the server runs (unplugged, a loose cable, a USB case that reset), Docker stops and every app with it, so that nothing is written in the drive's place on the system drive. The backups refuse to run, and the dashboard shows the drive as **Not connected**. An Extra drive that is not connected stops only the tasks that use it:

- the photo archive and Immich's database copy go on, unless Immich's photos or settings are on it;
- the weekly USB copy goes on, unless Nextcloud's files or settings are on it;
- the backup of the server's own settings goes on.

A drive (the apps drive, the media drive or the USB backup drive) that drops out while a backup is copying stops that backup, with a message that names the drive. Every folder and file the backup makes is first checked to still be on the drive it started with. So it does not carry on writing into the empty folder left on the system drive. A drive that hangs instead of going away shows as **Drive not responding** on the dashboard after a few seconds, and the rest of the dashboard keeps updating.

Connect the drive again. The *nekoserver-drive-return* service runs as soon as the drive appears. It closes what the drive left behind, opens it again, checks that both drives are the ones chosen at setup, and starts Docker, the shared folders and the home gateway again. Two things can make it wait:

- While a change on the Drives page, a drive move or setup (a drive check, an Add or an upgrade) is at work, it waits for that to finish first.
- While a change on the Drives page or a drive move stopped half way and waits to be finished, it opens the drive but leaves the apps stopped, for that change to start them.

If the drive went while a backup, an app update or the monthly check had the apps stopped, the service then finishes that work the way a restart would: the update or the monthly check first (which may undo the update), then the nightly snapshots. So the apps it stopped start again. The apps are running again within a minute or two (longer when an update has to be undone). If they are not, restart the server. To see what the service did:

```bash
sudo journalctl -u nekoserver-drive-return.service
```

## Existing installations and recovery

Setup updates the schedules and switches off the old timers it recognises. A server whose Immich or music folders are somewhere other than this release expects (set up by hand, or by a much older release) is not changed. Setup stops and says that Immich keeps its photos or its database in other folders than `my-config.json` names, rather than start the app on an empty folder. Move the files yourself as [Where each app keeps your files](#where-each-app-keeps-your-files) says (stop the apps, copy the folder with `rsync -aHAX`, then change `"locations"`), and run setup again. Do not point a drive's folder at an empty folder on the apps drive and assume the files moved.

The monthly snapshots cover the chosen apps' settings and databases (Immich's and Nextcloud's too) and the exact old images. They do not contain the Immich photo library or Nextcloud files. Those are restored from the weekly add-only copies. The music, film and show files themselves are not covered when an update is undone. Restored test stacks use separate, empty, read-only folders in place of the media folders left out. When setup says that an update stopped half way, [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md#recovery-and-visibility) says how to finish it.

<a id="if-docker-is-already-used-on-this-pc"></a>

## If Docker is already used on the server

NekoServer runs Docker from the apps drive. When Docker was already set up on the server before (its data in `/var/lib/docker`, or in another folder named as `"data-root"` in `/etc/docker/daemon.json`), setup stops at the Docker step and says so. It never moves or deletes existing Docker data by itself.

A Docker with nothing in it (no container, image or volume: the package just installed, or NekoServer uninstalled) is not "already used". Setup stops it and runs it from the apps drive from then on. The message above comes only when something is in it.

If nothing in that Docker needs to stay (you only tried it out, say), put its data aside and run setup again:

```bash
sudo systemctl stop docker.service docker.socket
sudo mv /var/lib/docker /var/lib/docker.before-nekoserver
sudo bash install.sh
```

Use the folder the message names if it isn't `/var/lib/docker`, and take the `"data-root"` line out of `/etc/docker/daemon.json` if it has one. Nothing is deleted: the old folder stays where you moved it until you delete it yourself.

If you run containers there that you want to keep, first write down what they are (`docker ps -a`) and where they store their files. After NekoServer's setup they run from the apps drive: make them again there, pointing at the same files.

## Moving to a bigger drive

For more room for one kind of files (photos, films and shows, music, Nextcloud's files or the backups), the Drives page's **Move to…** is simpler: see *Adding a drive later*, above. To put a whole drive in place of the old one (the apps drive, with the apps' settings and databases, or the whole media drive), use `migrate.py`.

`migrate.py` moves the apps drive or the media drive to a new drive while both are connected, and leaves the old drive exactly as it was. On a server set up with one disk, the apps drive's or the media drive's part is a folder of the system drive (`/var/lib/nekoserver/apps` or `/var/lib/nekoserver/media`). Then it moves that part onto the new drive the same way, and leaves the folder as it was (it still takes its room there until you delete it). When both parts are folders of one drive of their own, they can't be moved apart yet: the move says so and changes nothing. Run it from the NekoServer folder you downloaded, which is on the system drive. The drive being moved is closed during the switch, so a copy of NekoServer on that drive can't do it.

1. **Make the new drive's filesystem first**: ext4, XFS or Btrfs, and leave it empty. For example, `sudo mkfs.ext4 -L neko-media /dev/sdX1`. `migrate.py` never erases a drive. A disk you prepare with **Erase and prepare** on the Drives page becomes an Extra drive, which is open, so the move does not offer it.
2. `sudo python3 migrate.py list` shows each drive and the filesystems it can move to. A filesystem is offered when all of this is true:
   - it is not open (mounted);
   - it sits on a disk of its own (not the system drive, the other NekoServer drive, the old drive or the USB backup drive);
   - it is one setup would take (not a loop device; an encrypted drive only when Linux unlocks it at every start);
   - it is in the server or connected to it by USB when it is for the apps drive (not on a NAS);
   - it is 5% bigger than what the old drive holds.

   The others are listed with the reason. The move itself also needs the drive empty, or holding exactly the copy an earlier try of the same move left on it when it stopped. The move notes what it left there, and goes on with it only when nothing on the drive was added, removed or changed since. Anything else on the drive (a copy a power cut stopped, or files of yours) is refused, and the move says what it found: empty the drive and start the move again. When the move's own note shows that an earlier try of the same move began copying onto that drive and stopped part way, the refusal says so. It names the folder to compare it with, and says that emptying it is safe only if you put nothing of your own on it since.
3. `sudo python3 migrate.py move --drive media_hdd --to <UUID>` (or `--drive data_ssd`) does the move:
   1. It copies everything while the apps still run. This is the long part: hours for a big hard drive.
   2. It stops the apps, Docker, Samba and NekoServer's tasks, and copies what changed meanwhile.
   3. It compares every file on both drives by checksum. That reads both drives once more.
   
   Owners, permissions, hard links, ACLs and extended attributes stay as they were. Before each of these steps, both drives must still be the ones the move began with (the old drive's UUID, filesystem and Btrfs subvolume, and the new drive's UUID). If a drive dropped out, the new drive is full (the move says so), or any file differs, the move stops, and the apps start again on the old drive as before.
4. Then it switches:
   - The new drive is opened where the old one was. The one active line of `/etc/fstab` that opens that folder is changed (a commented-out line doesn't count), and the drive Linux then opens there must be the new one, or the move stops and says so. `/etc/fstab` as it was is saved beside it, as `fstab.neko-before-move-<time>`.
   - Some things inside the old drive's folder keep the drive busy, so they are closed first: a folder of yours that `/etc/fstab` binds there, and Family Nest spaces whose disk images are on that drive. Your folders are opened again on the new drive from `/etc/fstab`. The spaces' own service opens them again when it starts. If the old drive still can't be closed, nothing is switched: everything is opened again, the apps start again on the old drive, and the move says what kept it busy.
   - The settings name the new drive and remember the old one, whole (`"previous_drive"`, its Btrfs subvolume included, so `back` opens the same tree again).
   - Setup runs again, without questions and without Linux updates, so every service and backup learns the new drive.
   - What the move stopped starts again, and the server gets the same check as after a NekoServer upgrade: every setup step that worked before the move works again, the dashboard answers, and every NekoServer service runs this release. Only then is the move done. If something did not start or the check fails, the move says what. Put that right and run `sudo python3 migrate.py resume`, which carries on with the new drive (it never goes back by itself).
5. **Keep the old drive until you are sure.** `sudo python3 migrate.py back` goes back to it (add `--drive media_hdd` or `--drive data_ssd` when you moved both drives). The settings and `/etc/fstab` name it again (its Btrfs subvolume too), and setup runs. It has the same checks as a move, the check at the end too: nothing else may be at work, and its note lets `resume` finish it after a restart. What was saved to the new drive since the move is not on the old one. The settings then remember the new drive in turn, so `back` once more goes to it again.

Ctrl+C before the switch stops a move the way an error does: everything it stopped starts again on the drive in place. Once the switch has begun, Ctrl+C does nothing until it is done. A dropped SSH connection never stops a move: it goes on to its end without the terminal.

While a move is at work (or stopped half way), app updates, the checks, the monthly check, app restarts and a NekoServer upgrade wait. A move and an upgrade hold the same lock, also when started from a terminal. NekoServer's note of the drive move, `/etc/nekoserver-backups/migrate.json`, says how far it got. After a power cut, run `sudo python3 migrate.py resume` from the same folder:
- A move cut off before the switch changed nothing. The apps run from the old drive.
- A move cut off during the switch is finished when nothing can have written to the old drive since (the server has not restarted, and the apps have not started again). After a restart, or when that can't be told, it starts over instead: start the move again (or `back` again), and only what changed is copied.

## RAID arrays and Btrfs pools

The apps drive, the media drive or the system drive may sit on a Linux software RAID array (mdadm) or a Btrfs pool over several drives. Setup accepts them like any drive. The dashboard then watches the array itself: every drive of it, a rebuild and its progress, and the early signs of a failing drive. Those signs are corrected read errors on a RAID member, and the read, write and corruption counts Btrfs keeps for each drive (`btrfs device stats`). An array that lost a drive, a rebuild, growing error counts, or a member whose own health check (SMART) fails show on the dashboard's **Server health** page, under **Drive space and health**, and go out as phone alerts when those are on. So you can replace the failing drive before the second one goes too. Setup refuses to put a new server on an array that has already lost a drive. A server already set up keeps running and says so instead. You replace the failed drive from the dashboard's **Drives** page: **A mirror lost a drive** → **Add the replacement drive** on the array's card (RECOVERY.md has the steps, and the terminal commands that do the same without the dashboard).

While a mirror is whole, NekoServer notes each of its drives: the make, the size and the serial number the drive gives. When one fails, the alert and the Drives page can then name it. The note is `/var/lib/nekoserver-drives/known.json`, on the system drive, and only root can read it. It also holds the drives under the apps drive, the media drive and each Extra drive. It does not change while the mirror has lost a drive or is being rebuilt. A mirror that had lost a drive before NekoServer first noted it cannot be named, and the page then lists the drives that still work. Some USB cases give their own serial number instead of the drive's, and the page says so. Drives inside a network storage box or behind a hardware RAID card are not seen by your server, so nothing is said of them.

A mirror that lost a drive keeps the server going. An mdadm array runs on its remaining drive by itself. When a disk is missing at power-on, the start itself leaves the array waiting for the missing one, so NekoServer's `nekoserver-mirror-start.timer` starts the array on the disk left, one minute into the start. The drive stays open, Docker starts through the storage guard, and every backup (the nightly snapshots, the weekly photo copy, the monthly check) runs as before. The array shows as having lost a drive on the **Server health** page, and an alert says so. A Btrfs pool is different. With a drive gone, it refuses to open the ordinary way, so at a restart its fstab line fails. The drive-return service then opens it on the drives left (`degraded`), writes in the log that the data there has one copy fewer, and starts Docker and the shared folders. The backups run as before. Once the drive is replaced (RECOVERY.md), restart the server so the pool opens the ordinary way again.

## Private account inventory

The app passwords (the secrets/accounts folder) are in the monthly snapshots on the media drive, encrypted. They open only with the backup password chosen during setup (see MONTHLY-MAINTENANCE.md, also for what happens without one). Setup also makes an encrypted list of its own on the media drive after every run that makes or changes passwords (`backups/password-lists/`, the newest 3 stored; a new one only when a password or the backup key changed). So there is one before the first monthly snapshot. The weekly USB copy takes the newest list that still matches its checksum, setup's or a monthly snapshot's, into `passwords/<date>/` on the USB drive (the newest 3 are stored there). A damaged newer list is passed over and named in the report. So the passwords can come back even when the media drive is gone too (in the recovery menu: **The list of app passwords**; RECOVERY.md, "I need one of the app passwords"). That copy is the same encrypted archive. You still need the backup password to open it, and without one no list is made at all. Until the media drive has a list, the weekly USB copy shows as **Incomplete** (the USB drive has no copy of your app passwords). The list never goes to the USB drive unencrypted. See ACCOUNT-SETUP.md.
