# Getting things back

**Easiest way:** in a terminal on the server, run this in the NekoServer folder:

```bash
cd NekoServer-All/nekoserver
sudo bash install.sh --recover
```

A menu asks what you need. To get something back, choose **1. Restore something from a backup**: it asks which backup, which date and which files, shows you all of it together, and only after your yes copies them into a **new** folder. Nothing you have now is overwritten or deleted. **2. Check or repair a drive** is for a drive that stopped taking new files, and for backup copies the checks found damaged.

The technical tools behind it (photo snapshots, test restores, replacing Linux, database copies) are at the end, under [For administrators](#for-administrators).

## Which situation are you in?

| What happened | The simplest way back |
| --- | --- |
| **I deleted photos or videos by mistake** | **First look in Immich's Trash** ("Trash" in the menu of the app or the website): Immich keeps what was deleted there for 30 days, and *Restore* puts it back where it was. It is the only way back for a photo newer than the last weekly backup (Sundays), which no backup holds yet. Older than that, or emptied from the Trash: Recovery menu → **1. Restore something from a backup** → **Photos and videos (Immich)** → the HDD (or the USB drive) → at "Which files?" choose **As of the last backup** → the folder it suggests → read the review and answer **yes**. Then upload the photos you need again with the Immich app or website, signed in with the login of the person they belong to: everyone's photos come back together, each person's in a folder named with their Immich user ID (in Immich, *Administration* → *Users*, open the person: the ID is the end of the page's address), and photos uploaded with your login go into your library, not theirs. |
| **I lost files in Nextcloud** | **First look in Nextcloud's Deleted files** (in Files, at the bottom left): it keeps what was deleted for at least 30 days, and *Restore* puts it back where it was, also a file newer than the last weekly copy. Older than that: plug in the USB drive (Nextcloud files are copied there each week). Recovery menu → **1. Restore something from a backup** → **Nextcloud files** → whose files → at "Which files?" choose **As of the last backup** → the folder it suggests → read the review and answer **yes**. Then upload the files you need again with the Nextcloud app or website, signed in with the login of the person whose files they are: uploaded with yours, they go into your files, not theirs. |
| **I deleted music by mistake, or lost it with its drive** | Where the nightly music backup runs ([README.md](README.md#backups)), the recovery menu has it: Recovery menu → **1. Restore something from a backup** → **Music files, from the nightly music backup** → the night → the folder it suggests → read the review and answer **yes**. It ends with the line that copies the files back into your music library without replacing any that is there; Navidrome finds them at its next scan, within the hour. Without the music backup, the menu has no such line and says music is not backed up: see the next row. |
| **I deleted a film, a show or music by mistake** | They are **not backed up** (only photos, Nextcloud files and the apps' settings are, and music where its nightly backup runs; [README.md](README.md#backups)), so the recovery menu has no line for them. Search for it again in Radarr (films), Sonarr (shows) or Lidarr (music) if you use them, or copy it again from where you got it. What you watched and your playlists are in the apps' settings: **App settings, from a nightly backup**. |
| **I need one of the app passwords** | The server still works: show it on the screen with `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/account-setup.py show` ([GUIDED-SETUP.md](GUIDED-SETUP.md#seeing-an-apps-password)). After rebuilding the server: Recovery menu → **1. Restore something from a backup** → **The list of app passwords** (from the HDD's monthly snapshots, or from the USB drive's copy of the newest ones when the HDD is gone too); it asks for the **backup password** you chose during setup. Forgot it? See [GUIDED-SETUP.md](GUIDED-SETUP.md#14-the-backup-password). |
| **An app's settings went wrong** (after a change you regret, say) | Recovery menu → **1. Restore something from a backup** → **App settings, from a nightly backup** → the night before the change. It restores every app's settings into a new folder; [APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back) has the commands that copy back the one you need. |
| **I want older Steam saves or shared-folder settings** | Recovery menu → **1. Restore something from a backup** → **Steam and Samba settings, from a nightly backup**. |
| **The checks found a damaged backup copy** (the dashboard says so) | Recovery menu → **2. Check or repair a drive** → **3. Fix damaged backup copies**. It says how many copies on which drive, and starts after your yes. |
| **A drive stopped taking new files** (the dashboard says a drive is read-only, after the NAS or a cable was away) | Recovery menu → **2. Check or repair a drive** → **1. Check a drive**. See [Check or repair a drive](#check-or-repair-a-drive) below before you choose **2. Repair a drive**. |
| **I am replacing Linux** (new system disk; the SSD and HDD are fine) | Follow [Replace the OS and reattach the existing store](#replace-the-os-and-reattach-the-existing-store), step by step. Your apps and files on the drives are kept. The nightly backups of the old Linux's Steam saves and Samba accounts are kept too, beside the new Linux's, until you restore from them or say they may go ([Backups from before a new drive](#backups-from-before-a-new-drive)). |
| **I am moving NekoServer to a new PC** | The SSD and the HDD (and the USB drive) go into the new PC, and Linux is installed on the new PC's own system disk; then it is the same as replacing Linux: follow [Replace the OS and reattach the existing store](#replace-the-os-and-reattach-the-existing-store), starting with step 1 on the old PC while it still works. Before you sign the new PC in to Tailscale, remove the old PC in the Tailscale admin console (Machines), so the new one gets the same name and your app addresses stay the same. The graphics chip for video is found again on the new PC ([HARDWARE-VIDEO.md](HARDWARE-VIDEO.md)). |
| **A drive of a RAID array failed** (the dashboard says the array lost a drive) | The server keeps running on the remaining drive, and starts on it after a restart too (a mirror with a drive missing is started about a minute into the start). Connect a new drive at least as big as the failed one, open the dashboard’s **Drives** page, and press **Erase and use as the replacement** beside it under **Add the replacement drive** on the array’s card (under **A mirror lost a drive**) (it asks for words typed to confirm and the PIN, as it erases that drive). The dashboard checks the drive, lays it out and starts the rebuild. Without the dashboard, in a terminal: `cat /proc/mdstat` names the array (md0, say) and its drives, and `sudo mdadm /dev/md0 --add /dev/sdX` starts the rebuild (the whole new drive when the array's other drive is a whole one, as `sda`; its first partition, `sdX1`, when the other is a partition, as `sda1`). The dashboard’s Server health → Drives shows the progress; keep the PC on until it finishes. A restart in the middle is fine: the rebuild goes on from where it was. |
| **A drive of a Btrfs pool failed** (the dashboard says a device of the pool is missing) | The server keeps running on the drives left: at a restart the drive-return service opens the pool on them (`degraded`), and the backups run as before. Connect a new drive at least as big as the failed one, open the dashboard’s **Drives** page, and press **Erase and use as the replacement** beside it under **Add the replacement drive** on the pool’s card (under **A mirror lost a drive**) (it asks for words typed to confirm and the PIN, as it erases that drive). The dashboard checks the drive, lays it out and has Btrfs copy onto it and mirror what was written meanwhile; keep the PC on until the card says it is done. The nightly backups, the weekly USB copy and the monthly update go on as usual meanwhile; upgrades, **Update now** and other changes on the Drives page wait until it is done. Without the dashboard, in a terminal: `sudo btrfs filesystem show` names the pool's folder and the missing device's number (devid), then `sudo btrfs replace start -B <devid> /dev/sdX /mnt/nekoserver-media` copies onto the new drive (keep the PC on until it finishes), and `sudo btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft /mnt/nekoserver-media` mirrors anything written while the drive was missing (put your pool's own layout in place of raid1, as `sudo btrfs filesystem df /mnt/nekoserver-media` names it, for example raid1c3). Either way, restart the PC afterwards, so the pool is mounted the ordinary way again. |
| **I want a bigger SSD or HDD** (the old one works) | Connect the new drive next to the old one and make its filesystem yourself (NekoServer never formats a drive), for example `sudo mkfs.ext4 -L neko-media /dev/sdX1`. Then, in the NekoServer folder you downloaded (not the copy on the SSD): `sudo python3 migrate.py list` shows where each drive can move, and `sudo python3 migrate.py move --drive media_hdd --to <UUID>` (or `--drive data_ssd`) moves it. See [STORAGE.md](STORAGE.md#moving-to-a-bigger-drive). The old drive is never changed: `sudo python3 migrate.py back` goes back to it. |
| **The SSD or the HDD broke** | Put in a new drive (formatted) and run `sudo bash install.sh`. It says that the drive is not connected, and asks for the new one on the storage page, after the first page (Enter takes the first choice of the question before it); nothing needs editing. The rest of the old drive's settings (a Btrfs `"subvolume"`, say) go with it when you pick the new drive; a new Btrfs drive's own subvolume is found when it is mounted. Then get your things back with the recovery menu: photos from the other drive or the USB drive, app settings, the password list. **Your old backups are safe while you do this:** the nightly backups start again right after setup, with the new, empty apps, but every backup made before the new drive is kept, on the HDD and on the USB drive, until you restore from it or say that the old backups may go (see [Backups from before a new drive](#backups-from-before-a-new-drive)). In the recovery menu's lists they are marked *from before the apps drive was replaced*, and the new ones *made since the drive change*: choose a marked one. **After a new SSD with Immich:** Immich's albums, faces, people and family accounts were in its database on the SSD, and setup starts Immich with an empty one, which shows none of your photos. Its weekly database copies are on the HDD: follow [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive), whose step 1 comes before you run setup, and take the copies from `/mnt/nekoserver-media/backups/immich-database/` instead of the USB drive. Photos you only upload again in the browser come back without their albums, and all in your own account. **After a new SSD with Nextcloud:** its files are still on the HDD, and so is this server's own Nextcloud backup (the nightly backups, the monthly snapshots and the weekly database copies; setup uses the newest). Setup finds it, says what it found, and asks one question: *Bring Nextcloud back from the backup of DATE?* (DATE is when its database was saved; type yes or no). Yes brings back Nextcloud's settings, program and database, asks for the backup password when the backup is encrypted, and lets Nextcloud find its files again; the files folder itself is never changed, and if a step fails the SSD is put back as it was. Then sign in with the Nextcloud login you had before (the recovery menu's **The list of app passwords** has it); at the accounts step choose **c** at Nextcloud to take it. No leaves Nextcloud not set up and the files as they are. Setup asks only when you run it yourself, never in an upgrade from the dashboard, and only for a backup that names this server's own Nextcloud. Nextcloud is first backed up in the first night after setup: before that there is nothing to bring it back from, and setup says so; start a new, empty Nextcloud then (move the files folder away, run setup, copy your files into Nextcloud). **After a new HDD with the photos on it** (`"photos": "media"`): Immich does not start until its photos are back. Restore them with the recovery menu → **1. Restore something from a backup** → **Photos and videos (Immich)** → **The USB drive**, copy them with the command the menu ends with, and run `sudo bash install.sh` again: it makes Immich's other folders on the new drive and Immich starts with your albums. After a new HDD, Nextcloud starts again with an empty files folder (setup makes it Nextcloud's own, and makes each account's folder in it again; if setup stops before that, running it again finishes it): get the files back with the recovery menu → **1. Restore something from a backup** → **Nextcloud files** → at "Which files?" the last backup that lists files (the menu points to it: the newest list was made after the drive broke and names none), then upload them again in Nextcloud. Links you had shared to those files do not come back with them (a file uploaded again is a new file to Nextcloud): share them again. Films and shows are not backed up, so they are gone with the old HDD, but Jellyfin keeps listing them until it looks at its folders again: in Jellyfin, *Dashboard* → *Libraries* → *Scan All Libraries* clears the lost ones. **Files moved to an Extra drive** on the Drives page are not on the broken drive and stay where they are: see [Data on an Extra drive](#data-on-an-extra-drive). |
| **The server is gone** (a fire, a flood, a theft) and its backups went to a Family Nest | Follow [Rebuilding from a Family Nest](#rebuilding-from-a-family-nest), step by step. You need a new PC, your Tailscale login, and the Recovery Kit (the USB key and its passphrase, or the `NEST1-` line). |
| **Both the SSD and the HDD are lost** | If the server backed up to a Family Nest, follow [Rebuilding from a Family Nest](#rebuilding-from-a-family-nest) first. Your photos and videos are on the USB drive: follow [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive). Your app passwords are there too: the weekly copy keeps the newest encrypted password lists on it (setup's and the monthly snapshots'), and the recovery menu's **The list of app passwords** (under **1. Restore something from a backup**) lists them with the HDD's, newest first, when the USB drive is plugged in (it asks for the backup password). Since 1.0.0 the apps' own settings are there too (Jellyfin's users and what was watched, Sonarr, Radarr and the others): each weekly copy also takes the newest nightly backup of the app settings, encrypted like the password list. The menu's **App settings, from a nightly backup** lists it as "copy on the USB drive", asks for the backup password and restores it into a new folder, every file checked as one from the HDD. A weekly copy made before the first nightly backup, or before a backup password was chosen, has none: its report says so. |

What to restore is chosen by its name: the menu lists only what this server has (no "Nextcloud files" without Nextcloud, say), so the number in front of each can differ from one server to another.

Not sure? Start the recovery menu anyway. Choosing something there changes nothing yet: it only reads your backups, shows you exactly what would happen, and asks. Pressing Enter alone never approves anything. A restore never overwrites anything.

## Rebuilding from a Family Nest

For the day the server is gone with every drive in the house, and its backups went to a family member's NekoServer ([FAMILY-NEST.md](FAMILY-NEST.md)). What you need: a new PC (or the old one with new drives), **the Tailscale account the old server was signed in with**, and **the Recovery Kit** of that nest: the USB key and its passphrase, or the `NEST1-` line from paper or a password manager.

1. **Tell the nest's owner first.** Ask them to keep their server on and its media drive connected, and **not to remove your slot or make it again**: that deletes your backups. If their Family Nest page says **Its drive is not connected** for your slot, their media drive needs connecting (or their server a restart) before anything can come back.
2. **Install Linux and download NekoServer** on the new PC as for a new server ([README.md](README.md)), with an app SSD and a media drive as before if you can. A smaller disk works: a folder that does not fit is left out and named, never squeezed onto the system disk.
3. **Run `sudo bash install.sh`** and switch on **Family Nest** on the first page. When setup asks you to sign in to Tailscale, use **the same Tailscale account as the old server**: the nest was shared with that account, so the new server reaches it at once. With another account, ask the nest's owner to share the nest machine with it too (FAMILY-NEST.md, step 2), and accept the share. In Tailscale's admin console (Machines) you can remove the old server's machine.
4. **Restore from a Family Nest.** Right after Tailscale and the drives, before the apps, setup asks **Restore your folders from a Family Nest?** Choose it, then the USB key with the kit (type its passphrase) or **I will type the kit**. Setup pairs with your slot, tests the connection and lists the restore points with their folders, files and size; the newest from before this server is always listed. Choose one, usually the newest that holds your folders. Setup waits for the restore, then sets up the apps on top of it. What comes back:
   - every folder you had chosen on the old server, in its place (a folder whose drive is not on the new PC, or that does not fit, is left out and named: restore it later from the Family Nest page into a folder you choose);
   - what the apps need, always included: the list of app passwords, the nightly backup of the apps' settings, Immich's database copies and Nextcloud's nightly backup, back in `/mnt/nekoserver-media/backups/` (on a server without a media drive, in `backups/` on the app SSD).
5. **The apps.** Setup goes on and sets up the apps:
   - **Nextcloud**: when its files folder came back too, setup finds Nextcloud's own backup and asks **Bring Nextcloud back from the backup of DATE?** Answer yes (it asks for the old backup password). Without its files folder it is set up empty.
   - **Immich** starts with an empty database: your photos come back into its library (when its library folder was chosen on the old server), but Immich shows them only once its database copy is loaded. Follow [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive), steps 1, 3 and 4, with the copies in `/mnt/nekoserver-media/backups/immich-database/`; skip step 2 (the photos are back already). Step 1 matters: if the copy's Immich version (`IMMICH-VERSION.txt`) is not the one setup installed, set it in `my-config.json` and run `sudo bash install.sh` again before you load the copy.
   - **The other apps' settings** (Jellyfin's users and what was watched, Sonarr, Radarr and the others): recovery menu → **1. Restore something from a backup** → **App settings, from a nightly backup**, then [APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back) for each app you want back.
   - **The app passwords**: recovery menu → **1. Restore something from a backup** → **The list of app passwords**. It asks for the **backup password** of the old server.
   There is no hurry: these copies were made on the old apps drive, so the new server's nightly backups count them as [backups from before a new drive](#backups-from-before-a-new-drive). They are kept beside the new ones, however many nights pass, until you restore from them (each kind by itself) or say on the dashboard's Backups page that they may go; the recovery menu marks them *from before the apps drive was replaced*.
6. **Backups go on.** Once setup's restore has completed with no folder left out, the restored folders are backed up to the same slot. Until then, and while the nest holds restore points from before the rebuild that you have not restored, the backups to it wait (the Family Nest page and Needs attention say so), so nothing pushes those restore points out. When you have everything you need, choose **Start new backups** on the Family Nest page. Keep the Recovery Kit you used: it still opens the same slot.

**The nest did not answer** (asleep, offline, its drive not connected): the apps start without the restore, and the next `sudo bash install.sh` asks again. Do not let the nest's owner make your slot again. No new backup goes to the nest while it holds your old restore points.

**Several nests.** Setup restores from one kit (the first nest's). For each other nest, paste its kit on the Family Nest page under **Back up to one more nest**: its backups wait the same way, and its restore points can be restored from there into a folder you choose.

**A kit from before you paired again**, after the old server moved to another slot, opens only that old slot, which the nest's owner may have removed. **No kit at all**: no new server can open the backups, and a new invite for an existing slot is not possible yet (it is planned for a later release). The nest's owner's server holds a key of its own that opens your slot, so as a last resort the nest's owner can copy your files out for you, in a terminal on the nest, onto a USB drive or a folder with room, with the slot's ID from their Family Nest page:

```bash
sudo restic --no-cache -r /srv/nekoserver-nest/<slot> --password-file /srv/nekoserver/nest/private/host/<slot>.key snapshots
sudo restic --no-cache -r /srv/nekoserver-nest/<slot> --password-file /srv/nekoserver/nest/private/host/<slot>.key restore <ID> --target /mnt/usb/restored
```

(The first line lists the restore points with their dates; `<ID>` is the one to bring back. restic is `/usr/local/lib/nekoserver-nest/restic` where setup installed its own.) They then hand you the drive.

**What does not come back from a nest**: anything you had not chosen (films, shows and music, unless chosen), Linux itself and its settings (Samba accounts, Steam saves), and the dashboard PIN, the backup password and the Tailscale sign-in, which you set again.

## The recovery menu, step by step

1. **Start it:** `sudo bash install.sh --recover` in the NekoServer folder. Type your login password when `sudo` asks. On a PC with a desktop the setup window opens too (since 0.50.0): it shows what the terminal says and asks the same questions, and you can answer in either. Without a desktop, or when the window cannot open, the menu works in the terminal alone, as it always did.
2. **Choose "1. Restore something from a backup"**, then what you want back, by its number. `0` goes back (or leaves the menu). Nothing is written while you choose.
3. **Choose where from**, when the menu asks: the HDD, or the USB drive (plug it in first). The menu shows the folder each backup is in. If it says no backup was found, check that the drive is plugged in.
4. **Choose a backup by its date**, where there are several (a night, a monthly snapshot, a password list). The newest is first.
5. **For photos and Nextcloud files, choose "Which files?":**
   - **As of the last backup** (recommended): the files you had at that backup, each as it was then. Files you had deleted on purpose stay out.
   - **As of an earlier backup**: the same, for a date you pick.
   - **Everything ever saved**: every file the backup has, also ones you deleted or renamed. Use this when you can't find something. The menu then asks **Which versions of each file?**: only the newest version of each (recommended), or every version, the older ones too.
6. **Choose the folder.** The menu suggests a new folder on the HDD, normally in `/mnt/nekoserver-media/restored/`, with the date and time in its name, and shows the free space on that drive. Use it, or type another new folder.
7. **Read "Review this restore".** It shows everything once: what is restored, the exact backup it comes from, which files and how big they are, the exact new folder, any files this backup no longer has, that nothing is overwritten, and that no app is stopped. Then it asks **Restore these items now?** Type `yes` to start. `no` goes back, and nothing has been changed. Enter alone does nothing.
8. **Wait.** Every restored file is checked against the backup. While the weekly backup is using the USB drive (on Sundays, for an hour or more), the menu says so and does not read that drive: photos and password lists come from the HDD then, and for Nextcloud files (which only the USB drive has) try again once it has finished.
9. **Find your files** in the folder the review showed. The end of the restore says how to put the files back.

Good to know:

- **A file that could not be restored** (damaged or missing on that backup) is named at the end and in `NOT-RESTORED.txt` in the restore folder. Try the other backup (HDD or USB) for it.
- **Steam and Samba settings** come back in folders called `source0`, `source1` and so on. `restore-report.json` in the restore folder says which original folder each one is. To read it: `sudo cat /mnt/nekoserver-media/restored/FOLDER/restore-report.json`, with the folder name the menu showed in place of `FOLDER`.
- **The HDD is missing or broken?** Then the menu asks you to type a folder on another drive for the restore, so your system disk never fills up.
- **A monthly snapshot** holds the settings and databases of every app, and the app versions they were made with. It does not hold Linux itself, your photos, your Nextcloud files, movies, shows or music. The menu looks at which of those app versions are already on this PC. Only when some are missing does it ask whether to put them back too, and the review shows the answer.

## Check or repair a drive

This is the menu's second part, **2. Check or repair a drive**. It has three separate actions. None starts by being chosen: each first shows what it is about and asks.

1. **Check a drive.** For a drive that stopped taking new files, or on which Linux counted errors (after a network storage box or a cable was away, say). The menu shows the exact drive: its device name (for example `/dev/sdb1`), where it is connected, what NekoServer keeps on it, and that **every app is stopped** while the check runs (a few minutes on a small drive, an hour or more on a large or badly damaged one). After your `yes` it stops the apps and NekoServer's timers (a job one of them started would connect the drive again mid-check; the outside heartbeat and the phone alerts keep ticking), disconnects the drive (never by force), and looks at it without changing anything on it. With no damage found, it connects the drive and starts the apps and the timers again. With damage found, it connects the drive again so you can copy off what you can't lose, and **leaves the apps stopped**, so they write nothing more to a damaged drive.
2. **Repair a drive.** A repair changes the drive and cannot be undone. A file that was damaged can come back empty, cut short, or be moved to a folder named `lost+found` under a number instead of its name; some may be lost. So first copy anything on the drive that you can't lose and that has no backup, and run the check first. A `yes` is not enough here: the menu asks you to type the drive's name as it shows it (for example `sdb1`). Anything else, or Enter alone, leaves the drive as it is.
3. **Fix damaged backup copies.** For backup copies the checksum checks found damaged or missing (the dashboard says so). The menu says how many, on which drive. After your `yes`, each one is replaced by a copy that still matches: the other backup's, or your own file in the app. A damaged copy is moved to a folder named `neko-damaged` on the same drive, never deleted. No app is stopped.

What the menu never does:

- It never checks or repairs a drive that is still connected (mounted) anywhere. If the drive could not be fully disconnected, it stops and says where it is still connected.
- It never checks or repairs a shared folder of a network storage box (NAS). The drive behind a shared folder belongs to the NAS, and only the NAS can check it.
- It checks and repairs only drives formatted as ext4 itself. For another kind (xfs, btrfs) it says so before the question; after your approval it stops the apps, disconnects the drive, and shows the command of that drive's own tool.

If a check or repair stops part-way, the apps may still be stopped. Run `sudo bash install.sh` to connect the drives and start them again.

---

## For administrators

The rest of this page is the technical reference: how the backup lists work, and the command-line recovery tools for snapshots, test restores and replacing Linux.

### Which files: how the lists work

**Restore only the files you had.** The weekly photo and Nextcloud copies only ever add files. A file you deleted on purpose is still on them, and a renamed or moved file is there under both its old and its new name. So since 0.39.6 each weekly copy also writes down which files you had at that moment, and which saved copy holds each one's content then. These lists are kept in a hidden `.neko-inventory` folder in the backup (the newest 26). A run writes a new list only when something changed since the last one (the monthly check right after a weekly copy, or a week without changes, adds none), so with the weekly schedule they reach back at least half a year. With the older `"backup_schedule": "legacy"` for photos (a copy every few hours), the photo lists can cover only days. When you restore photos or Nextcloud files, the recovery menu asks **Which files?**:

- **As of the last backup** (recommended): only the files you had at the newest weekly copy, each as it was then. Deleted files stay out, and a renamed file comes back only under its new name.
- **As of an earlier backup**: the same for a date you pick from the list.
- **Everything ever saved**: every file the backup has, also the ones you deleted or renamed. It is followed by **Which versions of each file?**: only the newest version of each (recommended), or every version.

Each run notes, before it copies anything, that it has started (`.neko-inventory/last-run.json`, "pending"), and marks itself complete only once its files, checksum list and list of files are all written. If the newest backup did not finish (it was cut off part-way, or its list could not be written, a full drive say), it is shown as incomplete on the dashboard (when its list failed), and the menu does not offer the older list as "the last backup": it says the newest backup did not finish, that the newest complete list is from an earlier date and leaves out the files backed up after it, and recommends **Everything ever saved**. The older list is still offered, named by its date.

**Where a restore goes.** Restores go into a new folder in `restored/` on the HDD, but only while the HDD is mounted and is the drive in your settings. When it has failed or is unplugged, its folder is an empty one on the system disk; the menu then says so and asks you to type a folder on another drive (one under the HDD's folder is refused), so a restore never fills the system disk. Each restore gets a folder of its own, named after the date and time to the second (with `-2`, `-3` added if that name is taken), so restoring again at once never runs into "That folder already exists".

**Who can open restored photos and Nextcloud files.** They are made yours: at the end of a photo or Nextcloud restore the new folder and every file in it are given to the account that ran `sudo` (or, without sudo, to the media account in your settings, `media.uid`), still private to it. So you can open them from your desktop and pick them in the browser's Upload window. The HDD's `restored` folder lets that account's group in; the other restores kept there (app settings, monthly snapshots) stay private to root. If the folder you chose is somewhere that account can't reach, the menu says so and prints the `sudo mv` line that moves it into your home folder.

Each list also keeps the checksum of every file's content, so a date restores exactly what you had then: also when a file later became a folder (and the backup moved its saved copy into `neko-replaced`), or a new file took its name. A file whose content no saved copy holds any more is named as not restored, never replaced by another file's content. Lists written by 0.39.6 have no checksums yet: a file that became a folder (or the other way round) after such a list is left out of that date's restore, and the menu says so; "Everything ever kept" still has every saved copy of it. A backup made before 0.39.6 has no list yet. Then the menu says so and restores everything ever kept, as before: look through the restore folder and delete what you had removed before uploading the rest. A list that can't be read is never used; the menu then offers everything too. A photo still being written during a weekly copy is not in that copy yet, so it is not in its list either.

**Restored files keep their dates.** Each restored photo, video or Nextcloud file gets back the date it was last changed, as the backup noted it, so Immich sorts a photo without a date inside it (a scan, a screenshot) under the right day. A file whose date the backup never noted (it was saved before NekoServer kept dates and is no longer on the server) comes back dated the day of the restore. Files copied off the backup drive by hand carry the date the backup wrote them: use the menu when the dates matter.

### What each operation does

The commands of `recover.py` (`sudo python3 recover.py COMMAND`; `--help` lists them, and `COMMAND --help` a command's own options):

| Command | Default behavior | With --apply |
| --- | --- | --- |
| check | Check mounted UUIDs and preserved installer checksums | No apply mode |
| checkpoint | Inspect running Docker/store identity | Save private host checkpoint on SSD |
| reattach | Verify existing-store reattachment prerequisites | Configure the fresh OS and start the same store after SSD UUID confirmation |
| snapshot | Verify prerequisites and show a pause/copy/dump preview | Create a new matched Immich bundle; temporarily pause and then resume running services |
| restore-test | Check all snapshot files and preview a separate instance | Restore into fresh isolated files/database after RESTORE-ISOLATED confirmation |
| resume | Start Immich again after a snapshot that was cut off (power cut, command killed) | No apply mode |
| install-docker | Show which Docker and Compose packages would be installed (after replacing Linux) | Install them and keep Docker stopped, for `reattach` |

These operations are separate from ordinary installation. Nothing formats drives, overwrites an existing snapshot/workspace, replaces the live Postgres directory or converts Docker to Podman. A successful check is not proof of restored photos. A snapshot stored alongside the source HDD does not protect against that HDD failing.

### Prepare while the current server works

Apply this release's foundation profile once to preserve the recovery tools and record the checkpoint. This recognizes an already correctly configured Docker foundation and does not restart it. The checkpoint supports rootful classic overlay2 Docker; other stores need a separately tested recovery plan.

```bash
sudo bash install.sh --profile foundation --apply
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py check
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py checkpoint --apply
```

Save the current config.json, host-checkpoint.json, installer bundle and independent backups somewhere accessible outside the OS disk before replacing the OS. Keep the configured media UID/GID and note the Docker version (the reinstalled Linux needs that version or newer). Configuration contains drive identities; application secrets belong in the protected Compose/appdata files and snapshot bundles. Do not put those secrets into ordinary logs.

### Create a matched photo snapshot

The snapshot reads the existing pinned Immich deployment and the containers it actually uses. It checks the standard upload/database mounts and matches database credentials/routing. External libraries and custom services/hardware/user settings require a manual recovery plan; the tool refuses to silently omit them.

Choose a new name directly beneath recovery-snapshots on the application SSD or media HDD. Free space must cover the full upload copy, a database size allowance and reserve. Snapshot creation can take a long time for large libraries; it keeps Immich's running non-database services paused during copy/dump. Do not perform other Immich maintenance at the same time. Before stopping them it records which ones it stopped and installs a one-time boot hook (`nekoserver-immich-snapshot-resume.service`). So if the PC loses power or the command is killed part-way, Immich is started again at the next boot. You can also run `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py resume` to start it yourself. The record and the hook are removed only after the services are confirmed running.

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py snapshot --destination /mnt/nekoserver-media/recovery-snapshots/first-test
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py snapshot --destination /mnt/nekoserver-media/recovery-snapshots/first-test --apply
```

The completed directory contains upload/, database.sql, compose-resolved.json and snapshot.json. All files are hashed; images are pinned by digest. An .incomplete marker means a failed snapshot and blocks restoration. Use a new name when retrying; published files are never overwritten. An interrupted snapshot records the original services to resume in its private .incomplete marker; if the process was forcibly killed, inspect and resume those services manually. If service resumption fails, the command reports failure even if the snapshot was already completed; inspect and resume the original services locally.

Copy the WHOLE completed directory to independent storage using a tool that preserves its paths and protected permissions, then run the restore preview against that copied directory to verify every byte. Keep bundles private: resolved Compose configuration includes database credentials and the SQL contains personal metadata. On a filesystem without POSIX permissions, protect access through the storage/mount settings; merely copying 0600 files is insufficient. Check that the drive you copy it to has room for the whole folder. The automatic weekly add-only photo archive copy continues separately; it does not automatically export these full snapshots.

Old standalone SQL dumps and the add-only archive cannot be passed as this matched snapshot format. Those files still preserve useful recovery material, but require a version-specific manual recovery procedure and regenerated content as appropriate.

### Rehearse the restore without replacing production

Use a fresh workspace directly under recovery-tests on either SSD/HDD, with enough capacity for both the copied upload tree and a fresh database. The database requires POSIX ownership/permissions. The default test port is 2284, while live Immich uses 2283. No existing workspace is reused, including one left by a failed test.

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py restore-test --snapshot /mnt/nekoserver-media/recovery-snapshots/first-test --workspace /srv/nekoserver/recovery-tests/first-test
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py restore-test --snapshot /mnt/nekoserver-media/recovery-snapshots/first-test --workspace /srv/nekoserver/recovery-tests/first-test --apply --confirm RESTORE-ISOLATED
```

The tool verifies the snapshot, creates separate upload/Postgres/cache directories, generates protected Compose JSON and chooses a unique neko-restore-* project. Container/volume/network names and storage paths are independent of production. The test network has no way out: it has no IP masquerading, and before anything starts on it the tool adds two firewall rules for it (`neko-rt-<port>`, in the `INPUT` and `DOCKER-USER` chains) that drop every connection the restored app starts itself, towards this PC (Samba, SSH, your other apps) and through it (the home network, the internet). Connections between the test's own containers (Immich, its database, Redis and the ML service) stay on the test network and are allowed. Without those rules the test does not start. They stay in place, harmless, until the next restart of the computer. So outbound integrations don't work: its fresh ML cache may lack downloadable models, and OAuth/external services may not work during this isolated rehearsal. The published test address on this PC works. Local password login and media recovery are the acceptance focus.

Only Postgres starts before SQL import. The import is transactional and stops on errors. After table checks, the app services start and the tool checks the localhost web endpoint. Missing images can be pulled by their exact digest. No newer release is substituted. Successful software checks still return exit 1/needs_setup for manual acceptance; failures return exit 2.

Open http://127.0.0.1:2284/ on the server. Read the private restore-report.json for the project name and results. Check:

1. Existing local accounts can sign in, and representative albums/photos/videos have their expected metadata.
2. Download original files and compare their SHA-256 values with the independently preserved originals; test HEIC/RAW/Live Photo companions and large videos where present.
3. Confirm the photo/video count and review representative older/newer dates, not just thumbnails. Public table count and HTTP success do not prove complete restoration.
4. Delete only a sacrificial copy from the TEST instance and confirm the production file, permanent archive and independent backup remain unchanged.
5. Inspect the test container logs locally for migration, storage or media errors. Restart only the test project and repeat playback/file checks.

The rehearsal leaves its containers/data available for review. To stop it, use the exact project name from its report and that workspace's compose.json:

```bash
sudo docker --host unix:///var/run/docker.sock compose -p PROJECT_FROM_REPORT -f /srv/nekoserver/recovery-tests/first-test/compose.json stop
```

Do not substitute the production project name. Automatic destructive cleanup and production cutover are deliberately absent. Preserve failed workspaces for diagnosis; never delete the live Postgres directory to retry this tool.

### Replace the OS and reattach the existing store

This path supports x86_64 Arch/Nyarch, Debian/Ubuntu, Fedora, RHEL / Rocky / AlmaLinux and openSUSE (tried on AlmaLinux 10 and openSUSE Tumbleweed; not yet on Fedora) with the classic overlay2 Docker store, and a Docker client/daemon of the version that last ran the apps or newer (an older one is refused: it may not read the store). App data moves between them; host settings (the host backup) belong to the Linux they came from, so restore those only onto the same family. Converting the store to Podman is not supported. A UID/GID change, drive replacement or storage-backend migration needs a separate validated plan.

1. While the old OS works, finish checkpoint/backup preparation above and copy your settings file, `my-config.json` in the installer folder, off the OS drive. Setup also keeps a copy on the application SSD, `/srv/nekoserver/installer/releases/v2.0.0-rc.13/config.json` (and, when the settings change, the earlier ones beside it as `config.previous-<date-time>.json`: the oldest always, and the newest four after it; when a rebuilt copy of the same release replaces the kept one, as after reinstalling Linux, its settings and their earlier copies move into the new one, so they are still there; the same happens when an older release's copy is removed to save room), next to the host checkpoint (`installer/host-checkpoint.json`) that setup records by itself; each nightly app backup keeps the Docker version in it current, as the OS's own updates move Docker on. Keep independent backups of important appdata/Compose/VM/media state; the photo snapshot covers Immich rather than every application.
2. Install the new Linux onto the system disk only (the disk Linux was on before; on a new PC, its own system disk). Keep the data SSD and HDD as they are. Recreate the desktop user with the expected UID/GID: the first account you make while installing Linux usually has the number 1000; `id -u` shows it, and it must be the `"uid"` under `"media"` in your settings.
3. Download the installer (the same release), put your saved settings file next to `install.sh` as `my-config.json`, and run a normal setup:

```bash
sudo bash install.sh
```

It mounts the drives itself (the storage step never formats) and builds NekoServer's program for this Linux, which also replaces the copy kept on the SSD: the one the old Linux built may not start on this one (one built on Arch, Ubuntu 24.04 or Fedora does not start on Debian 12), and the reattach in step 5 needs it. Until step 5 is done, that run stops at the Docker step and points here: that is expected, it never takes over the existing app store by itself. A Btrfs pool over several drives is mounted and recognised like a single drive. Leave any copy of the SSD or HDD (made with `dd` or Clonezilla) unplugged: the drive checks refuse while two drives look the same. An encrypted drive must be listed in `/etc/crypttab` on the new Linux too; setup says which one.

If you did not save the settings file, take the copy from the SSD first. Find the SSD with `lsblk -f` (by its size or label; `FSTYPE` shows ext4, xfs or btrfs), then, in the downloaded installer's folder, mount it read-only. The extra option keeps even a drive that was not shut down cleanly from being written to (a plain `-o ro` still finishes its journal): `noload` for ext4, `norecovery` for XFS, `nologreplay` for Btrfs. A Btrfs SSD used with a subvolume (`"subvolume"` under `data_ssd` in the settings, `/@data` say) is mounted with that subvolume:

```bash
sudo mkdir -p /mnt/neko-ssd-read
sudo mount -o ro,noload /dev/sdX /mnt/neko-ssd-read             # ext4
# sudo mount -o ro,norecovery /dev/sdX /mnt/neko-ssd-read       # XFS
# sudo mount -o ro,nologreplay,subvol=/@data /dev/sdX /mnt/neko-ssd-read   # Btrfs with a subvolume (yours may have another name)
sudo cp /mnt/neko-ssd-read/installer/releases/v2.0.0-rc.13/config.json my-config.json
# If setup already ran on the new Linux with new settings, that file holds those: take
# the config.previous-<date-time>.json beside it whose "storage" UUIDs are your drives'
# (the oldest one there is never removed, so the settings from before are kept).
sudo chown "$USER": my-config.json
sudo umount /mnt/neko-ssd-read
```

(Not sure which Btrfs subvolume? Mount the whole filesystem with `sudo mount -o ro,nologreplay,subvolid=5 /dev/sdX /mnt/neko-ssd-read`: each subvolume is a folder there, and the settings are in the one holding `installer/`, at `/mnt/neko-ssd-read/@data/installer/releases/v2.0.0-rc.13/config.json` for `/@data`.) Then run `sudo bash install.sh` as above. Mounting only the drives, without the rest of setup, is `sudo bash install.sh --config /path/to/my-config.json --module storage --apply`; it does not replace the program kept on the SSD, so run the normal setup before step 5 anyway. Settings that lived on the old system disk are asked for again: the dashboard PIN, the Samba password, the Tailscale sign-in and the backup password (a new backup key; monthly snapshots made before still open with the password they were made with, see "App password files" below). The gateway's certificate authority is kept on the SSD, so phones that trusted it keep doing so; setup hands its files to the new Linux's caddy account.

4. Install Docker the way setup does, and keep it stopped (a Docker that starts on its own makes a fresh, empty store of its own):

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py install-docker --apply
```

It takes Docker's own packages on Debian, Ubuntu, Fedora and RHEL (from Docker's repository, which setup adds) and the system's on Arch and openSUSE, with the Compose plugin, and leaves `docker.service` and `docker.socket` stopped. It must be the version the host checkpoint names (`docker_version`) or newer. Debian's own `docker.io` is usually older (20.10 on Debian 12) and is refused: if you installed it, remove it first (`sudo apt remove docker.io`). If you installed Docker yourself, stop it before step 5: `sudo systemctl stop docker.service docker.socket`. If /var/lib/docker already contains data, recovery refuses it for review.
5. From the verified persistent release, preview and then explicitly confirm reattachment:

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py check
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py reattach
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.13/recover.py reattach --apply --confirm YOUR_APPLICATION_SSD_UUID
```

`check` also says when NekoServer's program kept on the SSD does not start on this Linux; then run `sudo bash install.sh` (step 3) first. The UUID must exactly match storage.data_ssd.uuid. The tool installs the mount/UUID guard before daemon configuration/startup. The existing Docker store's restart policies may start its existing containers. Failed post-start verification stops Docker and its socket. The tool preserves foreign configuration and refuses an automatic ownership or backend change, or an older Docker; after a successful takeover the host checkpoint names the Docker version now running.

6. Rerun the needed deployment profiles from the same release to recreate OS-side timers/networking/Steam on your TV. Complete Tailscale authentication, Samba credentials and Steam login as required. Run media health checks and test application data, uploads/playback, backup jobs and reboot/missing-disk behavior.

Do not treat this store reattachment as a backup restore. Actual hardware/OS replacement, matched-snapshot restoration and independent photo retention must still pass before deleting your only originals.

### Backups from before a new drive

After a new apps drive (or a filesystem made again on the old one), the nightly backups start again with the fresh, empty apps. So that they never push out the good ones, every backup records which apps drive it was made from (an id NekoServer writes once on the drive, `installer/origin.json`; a move to a new drive with `migrate.py`, a cloned SSD or the SSD put in another PC keep it). A backup made from another drive is kept, whatever number of backups the settings keep, and is never removed to make room on a full drive: the nightly app settings and Nextcloud backups, Immich's and Nextcloud's weekly database copies on the HDD and the USB drive, the app settings on the USB drive, the password lists, and the monthly snapshots (the monthly check made on the new drive, even in the same month, never takes the place of one from before). The host backup (Steam saves, Samba's accounts) does the same after Linux is installed again: it goes by Linux's own machine id. Backups made by 2.0.0-rc.12 and earlier record no drive: those made before the apps drive's filesystem was made count as another drive's.

New backups go on being made beside the old ones. The old ones stay until:

- you restore that kind of backup from one of them with the recovery menu (or setup brings Nextcloud back from one): the old backups of that kind then go the usual way, oldest first; or
- you say they may go: **Delete old backups** on the dashboard's Backups page (it asks for the PIN), or `sudo python3 backup_origin.py --release` in the NekoServer folder (it says how many and how big, and asks).

Nothing else ends it, not even time. They take room on the backup drives: the dashboard says how many there are and how big, and when a backup does not fit, its reason says that they take part of the room and are kept.

### Data on an Extra drive

Files the dashboard's Drives page moved to an Extra drive stay on it when the SSD or the HDD is lost. They are in the same folders as on the drive they came from, under `/mnt/nekoserver-drives/<name>/` (`d3`, say):
- photos: `photos/immich-library`;
- films and shows: `library/movies`, `library/tv` and `library/downloads`;
- music: `library/music` and `library/downloads/music`;
- Nextcloud's files: `cloud/files`;
- the backups: `backups` (the nightly app and host backups, the photo and Nextcloud copies, Immich's database copies), and the weekly photo archive in `photos/archive`.

An old copy a move left (`nekoserver-old-<kind>-<id>`) stays on the drive it is on until **Delete the old copy** on the Drives page. A move that is undone takes away only what it put at the new place itself, and only while it is exactly as the move put it there: anything else it finds there (a file someone saved there while the copy ran, or a folder of the move's that someone wrote a file into) is left where it is, and the job's result names it (the first twenty, and how many more). The new copy (`nekoserver-new-<kind>-<id>`) is deleted only when it holds nothing but the move's own files; otherwise it is kept and named. What a job kept this way, and the entries of its own it left because they changed, are listed on the Drives page under **Set-aside files**, with **Delete set-aside files** for when you have looked at them. What NekoServer merely finds (a `nekoserver-new-`, `nekoserver-deleting-` or `nekoserver-kept-` folder left behind, or files in a kind's folder on a drive that kind is not on now) is shown as information only, without a Delete button. Deleting set-aside files, or an old copy that may hold the only copy of a file, needs a tick that you saved what you need, which the server checks; an old copy deleted without the tick is first compared, file by file, with your files. **Move back** goes only into an old copy whose record shows everything in it exactly as its move left it; it then follows what was changed and deleted since where the files are now. Any other old copy may hold files that are in no other place, and nothing is ever copied into it: an old copy given back by a move back that a power cut undid (it may also hold what the apps wrote after it, photos from a phone, say), the old copy made when a drive comes back after your files were moved back from it while it was away (it holds what the apps wrote on it before it went), one something was saved into, one an earlier release made, and one a stopped Move back had started to bring up to date. For those the Drives page offers the ordinary move to that drive instead, which copies into a new folder there; then look in the old copy (its folder is named on the page) and delete it when you are done. A change itself uses rsync's quick check (size and time) and never deletes on its strength: an undo after the switch keeps its new copy, and a Move back sets aside every file it replaces or deletes in the old copy into `nekoserver-kept-<kind>-<id>-<n>`. Contents are compared only when you delete a copy without the tick. Copies that must not delete anything (a move finished after a power cut, a move undone after its switch because setup could not use the new place, and what comes back from a drive that was away) add without deleting, leave a newer file where it is, and move each file they replace into `nekoserver-kept-<kind>-<id>-<n>` at the top of that drive, one folder for each pass, so a later pass never writes over what an earlier one kept. A move undone after its switch deletes its new copy only when every file in it is at the old place as well. When the old place is full, what could not be copied back stays in the new copy, which is kept and listed, and the apps go back to the old place all the same. A move undone while the drive it went to was unplugged (setup failed because the drive dropped off, say) leaves what the apps wrote there on that drive; when it is connected again, that is copied back to your files the same way, and the rest becomes an old copy on that drive, which says whether everything could be copied back. The record of what an old copy holds as its move left it is `/etc/nekoserver-backups/storage/old-<kind>-<id>.json`.

**A new SSD or HDD.** Put in the new drive and run `sudo bash install.sh` as the row above says. Nothing needs editing, even with a `my-config.json` from before the move: setup reads where the data is from `/etc/nekoserver-os/places.json` on the system disk and says so in one line ("This server's data was moved from the dashboard; using its current places: ..."). It asks for the new drive as before, mounts the Extra drives again and, when the backups were moved to one, makes them reachable at `/mnt/nekoserver-media/backups` again. With the backups on an Extra drive, a lost HDD does not take them: the recovery menu finds them there.

**The system disk lost too.** The record is in the nightly host backup (`backups/host-user`). The places are also in the copy of the settings on the SSD, `/srv/nekoserver/installer/releases/v2.0.0-rc.13/config.json`, which each Drives job writes. That copy is in the nightly app backup, and the weekly USB copy carries it (the recovery menu's **App settings, from a nightly backup**). With only the system disk lost, use the SSD's copy as [Replace the OS and reattach the existing store](#replace-the-os-and-reattach-the-existing-store) says. With the SSD lost too, take `config.json` from the restored app settings and use it as your `my-config.json`. Setup then asks for the new SSD, and the Extra drives keep their places.

### Gateway recovery

Preserve gateway configuration, ownership journals and protected Caddy CA state on the application SSD. Restore the intended account ownership explicitly; do not copy private keys to clients. Reapply the current LAN/remote profile only after drive identity, accounts and network identity are verified. See GATEWAY.md.

### Native worker selection

See RUST-RUNTIME.md before upgrading workers. The current recovery bundle includes native source, executable and build checksums. Native selection is explicit; reapply affected modules after an OS replacement to restore services and private backup identities. Acceptance checks the selected native binary and loaded commands; changing backend requires new report/reboot evidence. Real file/database restoration remains required.

### Media application state

Nightly media app snapshots and explicit checksum/new-directory restoration are documented in [APP-BACKUPS.md](APP-BACKUPS.md). They exclude Immich/PostgreSQL, media content, VM disks and host/user state. Do not run restored Compose manifests with their original production paths.

### App password files

Monthly snapshots store the account inventory encrypted (see MONTHLY-MAINTENANCE.md). To get it back, you need the backup password of the server that made the snapshot, chosen in its setup (on a rebuilt server, the old password, not a new one chosen since; for a key made before 0.28.5: the sudo password you had then). Restore it with:

```bash
sudo python3 backup_secrets.py --restore /ABSOLUTE/BACKUP/RUN --to /ABSOLUTE/NEW-DIRECTORY
```

A snapshot made without a backup key holds the list unencrypted in `data.tar` instead (marked *not encrypted* in the list). The easiest way to get it back from either kind is `sudo bash install.sh --recover`, then **1. Restore something from a backup** and **The list of app passwords**: it copies `secrets/accounts/`, each app's `compose/<app>/.env` and Nextcloud's `appdata/nextcloud/html/config/config.php` into a new folder, says where each one is, and asks for the backup password only when the snapshot is encrypted.

### Rebuild Immich from the USB drive

Use this when both the SSD and the HDD are lost, or the SSD alone (Immich's database is on it): the HDD then has the same database copies (with their notes) in `/mnt/nekoserver-media/backups/immich-database/`, so take them from there. Photos kept on the media drive (`"photos": "media"` under `"locations"`) are still in place: skip step 2. Photos kept on the SSD come back from the HDD's archive: choose **The HDD** in step 2. The USB drive holds the photos and videos (`upload/` and `library/`), the newest weekly Immich database copies (`immich-database/immich-<date>.sql`, the newest 4 are kept), each with a `.sql.json` note of the Immich version that made it, when, and its checksum, and `immich-database/IMMICH-VERSION.txt`, which names the version of the newest copy. If the newest copy is missing, more than 8 days old or has no note, the weekly USB backup is reported as incomplete on the dashboard. Together they bring back albums, faces, people, users and settings as well as the pictures.

1. Set up NekoServer on the new drives as usual, but before the Immich step set `"immich_version"` under `"photos"` in `my-config.json` to the version in the `.sql.json` note of the copy you will restore (`IMMICH-VERSION.txt` names it for the newest copy). A database copy must be restored into the same Immich version. The copies' folders can be opened only with `sudo` (not in the file manager), so list them and read the note in the terminal. On the USB drive, plugged in (on a PC with a desktop it opens under `/media/` and your user name):

   ```bash
   sudo ls -l /media/$USER/*/immich-database/
   sudo cat /media/$USER/*/immich-database/IMMICH-VERSION.txt
   ```

   On the HDD the folder is `/mnt/nekoserver-media/backups/immich-database/` (`sudo ls -l /mnt/nekoserver-media/backups/immich-database/`). On a PC without a desktop the USB drive is not opened for you: `lsblk -f` shows it (by its size and label), then `sudo mkdir -p /mnt/usb` and `sudo mount -o ro /dev/sdX1 /mnt/usb` with its name (read-only: it may be the only copy left, and every step here only reads it), and the folder is `/mnt/usb/immich-database/`.
2. Get the photos back with the recovery menu, not by copying the USB drive's folders as they are: the drive keeps every version of a changed file (the plain name is the first one) and NekoServer's own notes beside them. Run `sudo bash install.sh --recover`, choose **1. Restore something from a backup**, **Photos and videos (Immich)**, then **The USB drive**. At "Which files?" choose **As of the last backup**; on a backup made before 0.39.6 (no such question) choose **Only the newest version of each file** at "Which versions of each file?". Use the folder it suggests and answer **yes** under "Review this restore". It restores the current version of each file, checked against the backup's checksums, into a new folder on the HDD (`/mnt/nekoserver-media/restored/photos-<date-time>/` with the default folders; the menu names it). Then put its two folders into the folder Immich keeps its library in, keeping their names. That folder depends on where setup put the photos (`"photos"` under `"locations"` in `my-config.json`): `/srv/nekoserver/photos/immich-library/` on the SSD (`"ssd"`, the default), or `/mnt/nekoserver-media/photos/immich-library/` on the media drive (`"media"`). You don't have to work it out: the menu ends with the exact command for your server, like this one for photos on the SSD:

```bash
sudo cp -a /mnt/nekoserver-media/restored/photos-DATE-TIME/upload /mnt/nekoserver-media/restored/photos-DATE-TIME/library /srv/nekoserver/photos/immich-library/
```

   Use the folder the menu named. If setup put the photos on the media drive, copy them to `/mnt/nekoserver-media/photos/immich-library/` instead (`"photos": "media"` under `"locations"` in `my-config.json`). Then run `sudo bash install.sh` again: it makes Immich's other folders (thumbnails, converted videos, profile pictures, its own backups) on the drive, which Immich needs to start; Immich makes the thumbnails again by itself. When everything works (step 4), you can delete the restore folder.
3. Put the newest database copy back. Immich's own guide (docs.immich.app/administration/backup-and-restore) is written for Immich's own copies, which are compressed and hold every database: followed as it is, its `gunzip` refuses NekoServer's copy, and its `psql --dbname=postgres` puts the tables in the wrong database, so Immich stays empty. NekoServer's copy is plain SQL of the `immich` database (`pg_dump -d immich`). Use these commands instead, with your copy's name in place of `immich-DATE.sql` and its folder in place of `/mnt/nekoserver-media/backups/immich-database/` if it is on the USB drive (the folder step 1 listed). The compose folder, like the copies' folders, opens only for root, so the commands name it in full instead of going into it:

   ```bash
   c=/srv/nekoserver/compose/immich
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env stop immich-server immich-machine-learning
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env exec -T database psql -U postgres -d postgres -c 'DROP DATABASE immich WITH (FORCE)' -c 'CREATE DATABASE immich'
   sudo sed "s/^SELECT pg_catalog.set_config('search_path', '', false);\$/SELECT pg_catalog.set_config('search_path', 'public, pg_catalog', true);/" /mnt/nekoserver-media/backups/immich-database/immich-DATE.sql | sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env exec -T database psql -U postgres -d immich --single-transaction -v ON_ERROR_STOP=1
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env start immich-server immich-machine-learning
   ```

   The first line names the compose folder for the others (type them in the same terminal). The third line empties the new, empty database setup made (its only account is the one setup created, which the copy brings back). The fourth changes one line of the copy as Immich's guide does (it lets Immich's search functions be found), and stops at the first error with nothing half-restored. If it says `ERROR`, the copy and the Immich version differ: check step 1.
4. Start Immich and check that albums, faces and a few photos open before using it again. **Sign in with the Immich login you had before**, which the copy brought back (everyone in the family signs in with their own login from before, too). The one `account-setup.py show` gives was made for the new, empty Immich and no longer works; the list of app passwords has the old one (recovery menu → **1. Restore something from a backup** → **The list of app passwords**). Then tell setup: the next `sudo bash install.sh` says NekoServer couldn't sign in to Immich with the saved credentials; run it once more, choose **c** at Immich, and it takes the login from the list you restored (or type it).

### Nextcloud's database

Since 0.39.6 the weekly USB backup first makes a copy of Nextcloud's database (users, shares, calendars, contacts and settings) with `pg_dump`. It is kept on the HDD in `/mnt/nekoserver-media/backups/nextcloud-database/` and on the USB drive in `nextcloud-database/` (the newest 4 in each place). Each copy `nextcloud-<date>.sql` has a `.sql.json` note with the Nextcloud version that made it and its checksum; `NEXTCLOUD-VERSION.txt` names the version of the newest one. The copy is made only while Nextcloud is switched on and the USB backup is set up, and never while a monthly update is unfinished. If it can't be made, or the newest is more than 8 days old, the weekly USB backup is reported as incomplete.

After a new SSD, setup does this for you when the HDD still holds Nextcloud's files and its backup: see **The SSD or the HDD broke** above. To put a database copy back by hand (onto a Nextcloud set up anew, say), on a server where Nextcloud is set up again with the same major version (the first number in the note's version):

1. Find the copy and check it first. Its folder opens only with `sudo` (not in the file manager): on the HDD it is `/mnt/nekoserver-media/backups/nextcloud-database/`; on the USB drive, plugged in, `nextcloud-database` under `/media/` and your user name on a PC with a desktop (without one, open the drive as in **Rebuild Immich from the USB drive**, step 1). List the copies, then compare the checksum with the `sha256` in the copy's `.sql.json` note; the two must be the same:

```bash
sudo ls -l /mnt/nekoserver-media/backups/nextcloud-database/
sudo sha256sum /mnt/nekoserver-media/backups/nextcloud-database/nextcloud-DATE.sql
sudo cat /mnt/nekoserver-media/backups/nextcloud-database/nextcloud-DATE.sql.json
```

   For the USB drive's copy use `/media/$USER/*/nextcloud-database/` in place of the HDD folder.
2. Find the name of the database account Nextcloud signs in with. Nextcloud made it for itself when it was set up, and its own settings file (`config.php`) names it. The copy must be loaded as this account, or Nextcloud cannot read its own tables afterwards:

```bash
sudo docker exec neko-nextcloud-nextcloud-1 php -r 'include "/var/www/html/config/config.php"; echo $CONFIG["dbuser"], PHP_EOL;'
```

It prints one name, such as `oc_admin`. In step 4, type that name where it says `DBUSER` (twice).
3. Stop Nextcloud but keep its database running. The compose folder opens only for root, so the commands name it in full (the first line), in this step and the next, typed in the same terminal:

```bash
c=/srv/nekoserver/compose/nextcloud
sudo docker compose -p neko-nextcloud -f $c/compose.yaml --env-file $c/.env stop nextcloud cron
```

4. Empty the database and load the copy into it, with the name from step 2 in place of `DBUSER` and your copy (from step 1, with its folder) in place of `/path/to/nextcloud-DATE.sql`:

```bash
sudo docker compose -p neko-nextcloud -f $c/compose.yaml --env-file $c/.env exec -T database sh -c 'dropdb -U nextcloud nextcloud && createdb -U nextcloud -O DBUSER nextcloud'
sudo cat /path/to/nextcloud-DATE.sql | sudo docker compose -p neko-nextcloud -f $c/compose.yaml --env-file $c/.env exec -T database psql -U DBUSER -d nextcloud --single-transaction -v ON_ERROR_STOP=1
```

   The first line makes a new, empty database that belongs to Nextcloud's account. The second reads the copy as root (`sudo cat`: its folder is root's) and loads it as that account, and stops at the first error with nothing half-loaded. If it says `ERROR`, the copy and this Nextcloud do not match: check step 1 and the version in the note.
5. Start Nextcloud again with `sudo bash install.sh`. The copy brought back the accounts you had before, with their passwords, so it says NekoServer couldn't sign in to Nextcloud with the saved credentials (the ones made for the new, empty Nextcloud): run it once more and choose **c** at Nextcloud, and it takes the administrator's login from the list of app passwords you restored (or type it). Then put your files back (above, **Nextcloud files**) and let Nextcloud find them: `sudo docker exec -u www-data neko-nextcloud-nextcloud-1 php occ files:scan --all`. Links you had shared to files you upload again do not come back, although the copy holds them: a file uploaded again is a new file to Nextcloud. Share those files again.

Nextcloud's own guide (docs.nextcloud.com, "Restoring backup") has the details. Some settings Nextcloud keeps encrypted with its own secret (passwords for external storage, for example) need the old `config.php`. It is in each monthly snapshot (**The list of app passwords** in the recovery menu). This restore was not tried on a real server by NekoServer's tests: try it once before you rely on it.

Changed photo sidecars appear twice on the backup (`name.xmp` and `name.neko-<date>.xmp`); the dated one is a later edit, saved on that date. A hidden note (`.name.xmp.neko-latest`) records which copy matches the file as the backup last saw it, also after an edit was undone. The recovery wizard (`sudo bash install.sh --recover`) restores that current version of each file unless you ask for all of them. It checks every restored file against the backup's checksum ledger. A file damaged on this backup, or missing from it, is not restored: the rest comes back, and those files are named at the end and in `NOT-RESTORED.txt` in the restore folder, so you can take them from the other backup (photos are on both the HDD and the USB drive; Nextcloud files only on the USB drive). A damaged copy is still kept as it is in the restore's `damaged-as-is` folder (a photo or PDF with a few bad bytes often still opens in part; nothing checked it). Damage a restore finds is also added to the list the menu's **Fix damaged backup copies** (under **Check or repair a drive**) works from (and the dashboard shows), so that option then offers to fix it, as it would after a monthly check. A saved copy you accepted as lost in the repair menu is named as such (with where its damaged copy is kept, in `neko-damaged`) and is not asked about again at each restore. A file it cannot read at all still stops the restore. See STORAGE.md, "How backups are verified".
