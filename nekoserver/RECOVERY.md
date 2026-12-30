# Getting things back

**While the dashboard opens, the easiest way is its Restore page.** Open **Restore** in the menu, choose what you want back and from which date, and press **Check this restore**. It restores photos, Nextcloud's files, the list of app passwords, app settings, or one file or folder ([DASHBOARD.md](DASHBOARD.md#restore)).

**Use the recovery menu** when the dashboard does not open, and for what the page does not do: music, Steam and Samba settings, a monthly snapshot, backup cards, every older version of a file, a folder on another drive, and checking or repairing a drive. Both use the same backups, restore into a **new** folder, and replace nothing. In a terminal on the server, go to your NekoServer folder ([which one is it?](README.md#your-nekoserver-folder)) and start the menu:

```bash
cd NekoServer-All/nekoserver
sudo bash install.sh --recover
```

It asks what you need:

- **1. Restore something from a backup** gets files, passwords or settings back. It asks which backup, which date and which files, shows you all of it together, and only after your yes copies them into a **new** folder. It does not overwrite or delete anything you have now.
- **2. Check or repair a drive** is for a drive that stopped taking new files, and for backup copies that failed the file check. A repair changes the drive: read [Check or repair a drive](#check-or-repair-a-drive) first.

On this page, "the USB drive" is your USB backup drive.

The technical tools behind it (photo snapshots, test restores, replacing Linux, database copies) are at the end, under [For administrators](#for-administrators).

## Which situation are you in?

| What happened | The simplest way back |
| --- | --- |
| **I deleted photos or videos by mistake** | **First look in Immich's Trash** ("Trash" in the menu of the app or the website): Immich keeps what was deleted there for 30 days, and *Restore* puts it back where it was. A photo newer than the last weekly backup (Sundays) is not in that backup yet. Two other places may have it: your backup cards, which get the new photos each night one is plugged in (**1. Restore something from a backup** → **From backup cards**, [BACKUP-CARDS.md](BACKUP-CARDS.md#get-files-back)), and a Family Nest you back up Immich's photo folder to ([FAMILY-NEST.md](FAMILY-NEST.md#getting-files-back)). Older than that, or emptied from the Trash: Recovery menu → **1. Restore something from a backup** → **Photos and videos (Immich)** → **The media drive** (or **The USB backup drive**) → at "Which files?" choose **As of the last backup** → the folder it suggests → read the review and answer **yes**. Then upload the photos you need again with the Immich app or website, signed in with the login of the person they belong to: everyone's photos come back together, each person's in a folder named with their Immich user ID (in Immich, *Administration* → *Users*, open the person: the ID is the end of the page's address), and photos uploaded with your login go into your library, not theirs. |
| **I lost files in Nextcloud** | **First look in Nextcloud's Deleted files** (in Files, at the bottom left): it keeps what was deleted for at least 30 days, and *Restore* puts it back where it was, also a file newer than the last weekly copy. Older than that: plug in the USB drive (Nextcloud files are copied there each week). Recovery menu → **1. Restore something from a backup** → **Nextcloud files** → whose files → at "Which files?" choose **As of the last backup** → the folder it suggests → read the review and answer **yes**. Then upload the files you need again with the Nextcloud app or website, signed in with the login of the person whose files they are: uploaded with yours, they go into your files, not theirs. |
| **I deleted music by mistake, or lost it with its drive** | Where the nightly music backup runs ([README.md](README.md#backups)), the recovery menu has it: Recovery menu → **1. Restore something from a backup** → **Music files, from the nightly music backup** → the night → the folder it suggests → read the review and answer **yes**. It ends with the command that copies the files back into your music library without replacing any that is there; Navidrome finds them at its next scan, within the hour. The music backup is off unless you switched it on. Without it, the menu has no such line and says music is not backed up: see the next row. |
| **I deleted a film, a show or music by mistake** | They are **not backed up** (only photos, Nextcloud files and the apps' settings are, and music where its nightly backup runs; [README.md](README.md#backups)), so the recovery menu has no line for them. Search for it again in Radarr (films), Sonarr (shows) or Lidarr (music) if you use them, or copy it again from where you got it. What you watched and your playlists are in the apps' settings: **App settings, from a nightly backup**. |
| **I need one of the app passwords** | The server still works: show it on the screen with `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/account-setup.py show` ([GUIDED-SETUP.md](GUIDED-SETUP.md#seeing-an-apps-password)). After rebuilding the server: Recovery menu → **1. Restore something from a backup** → **The list of app passwords** (from the media drive's monthly snapshots, or from the USB drive's copy of the newest ones when the media drive is lost too); it asks for the **backup password** you chose during setup. Forgot it? See [GUIDED-SETUP.md](GUIDED-SETUP.md#14-the-backup-password). |
| **An app's settings went wrong** (after a change you regret, say) | Recovery menu → **1. Restore something from a backup** → **App settings, from a nightly backup** → the night before the change. It restores every app's settings into a new folder; [APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back) has the commands that copy back the one you need. |
| **I want older Steam saves or shared-folder settings** | Recovery menu → **1. Restore something from a backup** → **Steam and Samba settings, from a nightly backup**. |
| **A backup copy failed the file check** (the dashboard says files are damaged or missing) | Recovery menu → **2. Check or repair a drive** → **3. Fix damaged backup copies**. It says how many copies on which drive, and starts after your yes. |
| **A drive stopped taking new files** (the dashboard shows it as **Not taking new files**, after the NAS or a cable was disconnected, say) | Recovery menu → **2. Check or repair a drive** → **1. Check a drive that stopped taking new files**. See [Check or repair a drive](#check-or-repair-a-drive) below before you choose **2. Repair a drive**. |
| **A NekoServer upgrade failed, and going back failed too** (the dashboard and your phone say so) | Run the one command the **Updates** page shows. See [An upgrade failed, and going back failed too](#an-upgrade-failed-and-going-back-failed-too). |
| **After a power cut, the server can't look up names on the internet** (the dashboard says so, setup hangs while it refreshes its package lists, or updates fail) | See [No name lookup after a power cut](#no-name-lookup-after-a-power-cut). |
| **I am replacing Linux** (a new system drive; the apps drive and the media drive are fine) | Follow [Replace the OS and reattach the existing store](#replace-the-os-and-reattach-the-existing-store), step by step. Your apps and files on the drives stay as they are. Before you sign the new Linux in to Tailscale, remove the old machine in the Tailscale admin console (Machines), so the new one gets the same name and your app addresses stay the same. The nightly backups of the old Linux's Steam saves and Samba accounts stay too, beside the new Linux's, until you restore from them or delete them with **Delete old backups** ([Backups from before a new drive](#backups-from-before-a-new-drive)). |
| **I am moving NekoServer to another computer** (a new PC) | Put the apps drive and the media drive (and the USB drive) into the new PC, and install Linux on the new PC's own system drive. Then it is the same as replacing Linux: follow [Replace the OS and reattach the existing store](#replace-the-os-and-reattach-the-existing-store), starting with step 1 on the old PC while it still works. Before you sign the new PC in to Tailscale, remove the old PC in the Tailscale admin console (Machines), so the new one gets the same name and your app addresses stay the same. The graphics chip for video is found again on the new PC ([HARDWARE-VIDEO.md](HARDWARE-VIDEO.md)). |
| **A drive of a RAID array failed** (the dashboard says the array lost a drive) | The server keeps running on the remaining drive, and starts on it after a restart too (a mirror with a drive missing is started about a minute into the start). Connect a new drive at least as big as the failed one, open the dashboard’s **Drives** page, and press **Erase and use as the replacement** beside it under **Add the replacement drive** on the array’s card (under **A mirror lost a drive**). It erases that drive, so it asks you to type the words it shows, and the PIN. The dashboard checks the drive, lays it out and starts the rebuild. Without the dashboard, in a terminal: `cat /proc/mdstat` names the array (md0, say) and its drives, and `sudo mdadm /dev/md0 --add /dev/sdX` starts the rebuild (the whole new drive when the array's other drive is a whole one, as `sda`; its first partition, `sdX1`, when the other is a partition, as `sda1`). Check the drive's name with `lsblk` first: **this overwrites what is on the drive you name.** The dashboard's **Server health** page shows the progress; keep the server on until it finishes. A restart in the middle is fine: the rebuild goes on from where it was. |
| **A drive of a Btrfs pool failed** (the dashboard says a device of the pool is missing) | The server keeps running on the drives left: at a restart the drive-return service opens the pool on them (`degraded`), and the backups run as before. Connect a new drive at least as big as the failed one, open the dashboard’s **Drives** page, and press **Erase and use as the replacement** beside it under **Add the replacement drive** on the pool’s card (under **A mirror lost a drive**). It erases that drive, so it asks you to type the words it shows, and the PIN. The dashboard checks the drive, lays it out and has Btrfs copy onto it and mirror what was written meanwhile; keep the server on until the card says it is done. The nightly backups, the weekly USB copy and the monthly check go on as usual meanwhile; upgrades, **Update now** and other changes on the Drives page wait until it is done. Without the dashboard, in a terminal: `sudo btrfs filesystem show` names the pool's folder and the number of the device that is not connected (devid), then `sudo btrfs replace start -B <devid> /dev/sdX /mnt/nekoserver-media` copies onto the new drive (check its name with `lsblk` first: **this overwrites what is on it**; keep the server on until it finishes), and `sudo btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft /mnt/nekoserver-media` mirrors anything written while the drive was not connected (put your pool's own layout in place of raid1, as `sudo btrfs filesystem df /mnt/nekoserver-media` names it, for example raid1c3). Either way, restart the server afterwards, so the pool opens the ordinary way again. |
| **The media drive's second copy stopped half way** (you pressed **Add protection**, and the page says that it did not finish) | Your files are safe on the media drive. See [The second copy stopped half way](#the-second-copy-stopped-half-way). |
| **The move to the new drive stopped half way** (you pressed **Add protection**, and your files were moving to the new drive first) | Your files are safe on the old drive. See [The move to the new drive stopped half way](#the-move-to-the-new-drive-stopped-half-way). |
| **I want a bigger apps drive or media drive** (the old one works) | **For more room for your files** (photos, films and shows, music, Nextcloud's files, the backups): connect the new drive and open the dashboard's **Drives** page. Press **Use this drive**, or **Erase and prepare** for a new, empty disk (it erases only after you type the words it shows and your PIN). Then press **Move to…** on the card of each kind you want on it. The old drive stays in use for the rest. See [DASHBOARD.md](DASHBOARD.md#drives). **To put a whole drive in place of the old one** (the apps drive, which holds the apps' settings and databases, or the whole media drive): connect the new drive next to the old one and make its filesystem yourself (`migrate.py` never erases a drive), for example `sudo mkfs.ext4 -L neko-media /dev/sdX1`. **This erases the drive you name**, so check the name with `lsblk -f` first. Then, in the NekoServer folder you downloaded (not the copy on the apps drive): `sudo python3 migrate.py list` shows where each drive can move, and `sudo python3 migrate.py move --drive media_hdd --to <UUID>` (or `--drive data_ssd`) moves it. See [STORAGE.md](STORAGE.md#moving-to-a-bigger-drive). The old drive is never changed: `sudo python3 migrate.py back` goes back to it. |
| **The apps drive or the media drive broke** | Put in a new drive and follow [The apps drive or the media drive broke](#the-apps-drive-or-the-media-drive-broke), step by step. With Immich, read it **before** you run setup. Your backups on the other drives stay. |
| **The server is gone** (a fire, a flood, a theft) and its backups went to a Family Nest | Follow [Rebuilding from a Family Nest](#rebuilding-from-a-family-nest), step by step. You need a new PC, your Tailscale login, and the Recovery Kit (the USB key and its passphrase, or the `NEST1-` line). |
| **Both the apps drive and the media drive are lost** | If the server backed up to a Family Nest, follow [Rebuilding from a Family Nest](#rebuilding-from-a-family-nest) first. With only the USB backup drive left, follow [Everything is lost except the USB drive](#everything-is-lost-except-the-usb-drive), step by step. |

The table names the recovery menu, which works in every case. For photos, Nextcloud files, the list of app passwords and app settings, the dashboard's Restore page does the same.

What to restore is chosen by its name: the menu lists only what this server has (no "Nextcloud files" without Nextcloud, say), so the number in front of each can differ from one server to another.

Not sure? Start the recovery menu anyway. Choosing something there changes nothing yet: it only reads your backups, shows you exactly what would happen, and asks. Pressing Enter alone never approves anything. A restore goes into a new folder and does not overwrite anything.

## The apps drive or the media drive broke

One of the two drives is lost, and the other one is fine. (Both lost? See [the table above](#which-situation-are-you-in).)

**Your old backups are safe while you do this.** The nightly backups start again right after setup, with the new, empty apps. Every backup made before the new drive stays, on the media drive and on the USB drive, until you restore from it or delete the old backups ([Backups from before a new drive](#backups-from-before-a-new-drive)). In the recovery menu's lists they are marked *from before the apps drive was replaced*, and the new ones *made since the drive change*: choose a marked one.

**First, set up the new drive:**

1. Put in the new drive. It can be new and empty: setup then offers to prepare it. A drive with anything on it must be formatted already (ext4, XFS or Btrfs), because setup never formats one that has anything on it.
2. **Was it the apps drive, and do you use Immich?** Then read step 1 of [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive) before you run setup. Setup installs the Immich version that fits your newest database copy by itself. Only for another copy do you set the version, and that must be done before setup installs Immich.
3. Run `sudo bash install.sh`. It says that the drive is not connected, and asks for the new one on the storage page, after the first page. For the new drive, nothing in `my-config.json` needs editing. (The rest of the old drive's settings, such as a Btrfs `"subvolume"`, are taken out when you pick the new drive; a new Btrfs drive's own subvolume is found when setup opens it.)

   A new apps drive needs at least 20 GB free. A media drive you kept may have less than the 50 GB free a new one needs: it already holds your files and backups, so setup says how much room is left and goes on. You do not have to delete anything first.

**Linux is new too?** A new Linux does not have your old settings file, `my-config.json`. If you saved a copy, put it next to `install.sh` before you run setup, as [step 3 of replacing Linux](#replace-the-os-and-reattach-the-existing-store) shows: setup then keeps your choices. Without it, setup starts with new settings, and some backups you had switched on are off. Check these when setup is done, and switch on the ones you had:

- the nightly **music backup** ([MUSIC.md](MUSIC.md#the-music-backup));
- **Backup cards** ([BACKUP-CARDS.md](BACKUP-CARDS.md)) and **Family Nest** ([FAMILY-NEST.md](FAMILY-NEST.md)), both on setup's first page;
- folders of your own that you had added to the server settings backup ([HOST-BACKUPS.md](HOST-BACKUPS.md)).

An Extra drive is not used either until you press **Use this drive** for it on the dashboard's **Drives** page. Its files stay on it.

**Then get your things back:**

- **After a new apps drive, Immich:** albums, faces, people and family accounts were in its database on the apps drive. Setup starts Immich with an empty database, which shows none of your photos. Follow [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive), and take the weekly database copies from `/mnt/nekoserver-media/backups/immich-database/` instead of the USB drive. Photos you only upload again in the browser come back without their albums, and all in your own account.
- **After a new apps drive, Nextcloud:** its files are still on the media drive, and so is this server's own Nextcloud backup (the nightly backups, the monthly snapshots and the weekly database copies; setup uses the newest). Setup finds it, says what it found, and asks one question: *Bring Nextcloud back from the backup of DATE?* (DATE is when its database was saved.)
  - **Yes** brings back Nextcloud's settings, program and database, asks for the backup password when the backup is encrypted, and lets Nextcloud find its files again. The files folder itself is not changed. If a step fails, the apps drive is put back as it was. Then sign in with the Nextcloud login you had before (the recovery menu's **The list of app passwords** has it). When setup says it couldn't sign in to Nextcloud with its saved login, type `c` and enter that login.
  - **No** leaves Nextcloud not set up and the files as they are.
  - Setup asks this only when you run it yourself, not in an upgrade from the dashboard, and only for a backup that names this server's own Nextcloud. Nextcloud is first backed up in the first night after setup. Before that there is nothing to bring it back from, and setup says so. Then start a new, empty Nextcloud: move the files folder away, run setup, and copy your files into Nextcloud.
- **After a new apps drive, the other apps:** get the app passwords and the app settings back with the recovery menu (**The list of app passwords** and **App settings, from a nightly backup**), then [APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back).
- **After a new media drive, when your photos were on it** (`"photos": "media"`): Immich does not start until its photos are back.
  1. In the recovery menu, choose **1. Restore something from a backup**, **Photos and videos (Immich)**, then the USB backup drive.
  2. Copy them with the command the menu ends with.
  3. Run `sudo bash install.sh` again. It makes Immich's other folders on the new drive, and Immich starts with your albums.
- **After a new media drive, Nextcloud** starts again with an empty files folder (setup makes it Nextcloud's own, and makes each account's folder in it again; if setup stops before that, run it again). Get the files back with the recovery menu: **1. Restore something from a backup** → **Nextcloud files** → at "Which files?" the last backup that lists files. (The menu points to it: the newest list was made after the drive broke and names none.) Then upload them again in Nextcloud. Links you had shared to those files do not come back with them: a file uploaded again is a new file to Nextcloud. Share them again.
  Computers that sync with Nextcloud upload the files they still have. Let them finish first, then upload only what is missing. Read [Computers and phones that sync with Nextcloud](#computers-and-phones-that-sync-with-nextcloud) before you run setup.
- **After a new media drive, the backups on the old one** are not on the new one: the nightly backups, the photo copies, Immich's database copies and the monthly snapshots. The dashboard has one alert about it, which says what is still on the USB backup drive or in a family nest. On the Backups page, each of these backups says **No backup on this drive yet** until its next run makes one, and its file check says **Not checked yet**. A restore test you did on the old backups counts as not tested again. Keep the old drive if you still have it, even if it is failing.
- **After a new media drive, films and shows** are gone. Films and shows are not backed up, so only copies of your own can bring them back. Jellyfin keeps listing them until it looks at its folders again: in Jellyfin, *Dashboard* → *Libraries* → *Scan All Libraries* clears the lost ones.
- **After a new media drive, music** is gone too, unless it is in a backup of yours. Navidrome keeps the lost songs in its lists and marks them as missing, also after it has looked at its folders again. If you will put the same music back, leave them: Navidrome then finds the songs again. To clear them for good, sign in to Navidrome as its administrator, open the settings menu at the top right, choose *Missing Files*, then *Remove All*. This also deletes the ratings and play counts of these songs.

**Files moved to an Extra drive** on the Drives page are not on the broken drive and stay where they are: see [Data on an Extra drive](#data-on-an-extra-drive).

## Rebuilding from a Family Nest

For the day the server is gone with every drive in the house, and its backups went to a family member's NekoServer ([FAMILY-NEST.md](FAMILY-NEST.md)). What you need: a computer for the new server (or the old one with new drives), **the Tailscale account the old server was signed in with**, and **the Recovery Kit** of that nest: the USB key and its passphrase, or the `NEST1-` line from paper or a password manager.

1. **Tell the nest's owner first.** Ask them to keep their server on and its media drive connected, and **not to delete your space or make it again**: that deletes your backups. If their Family Nest page says **Its drive is not connected** for your space, their media drive must be connected again (or their server restarted) before anything can come back.
2. **Install Linux and download NekoServer** on the new server as for a new server ([README.md](README.md)), with an apps drive and a media drive as before, if you can. A smaller drive works: a folder that does not fit is left out and named.
3. **Run `sudo bash install.sh`** and switch on **Family Nest** on the first page. When setup asks you to sign in to Tailscale, use **the same Tailscale account as the old server**: the nest was shared with that account, so the new server reaches it at once. With another account, ask the nest's owner to share the nest machine with it too (FAMILY-NEST.md, step 2), and accept the share. Before you sign in, remove the old server's machine in the Tailscale admin console (Machines), so the new one gets the same name and your app addresses stay the same.
4. **Restore the folders.** Right after Tailscale and the drives, before the apps, setup asks `Is this server replacing one backed up to Family Nest?` Choose **Restore from Family Nest** (in the terminal, type `yes`; Enter alone goes on without restoring). Then it asks `Where is your Recovery Kit?` Choose the USB key with the kit and type its passphrase, or choose **I will type the kit**. Setup connects to your space, tests the connection and lists the backups with their folders, files and size. The newest one from before this server is always listed. Choose one, usually the newest that holds your folders. Setup waits for the restore, then sets up the apps on top of it. What comes back:
   - every folder you had chosen on the old server, in its place (a folder whose drive is not on the new server, or that does not fit, is left out and named: connect its drive or make room, run `sudo bash install.sh` and choose **Restore from Family Nest** again, or restore it from the Family Nest page into a folder you choose);
   - what the apps need, always included: the list of app passwords, the nightly backup of the apps' settings, Immich's database copies and Nextcloud's nightly backup, back in `/mnt/nekoserver-media/backups/` (on a server without a media drive, in `backups/` on the apps drive).
5. **The apps.** Setup goes on and sets up the apps:
   - **Nextcloud**: when its files folder came back too, setup finds Nextcloud's own backup and asks *Bring Nextcloud back from the backup of DATE?* Answer yes (it asks for the old backup password). Without its files folder it is set up empty.
   - **Immich** starts with an empty database: your photos come back into its library (when its library folder was chosen on the old server), but Immich shows them only once its database copy is loaded. Follow [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive), steps 1, 3 and 4, with the copies in `/mnt/nekoserver-media/backups/immich-database/`; skip step 2 (the photos are back already). You do not have to set a version: when the restore brought the copies back, setup reads the version from the newest one and installs that Immich.
   - **The other apps' settings** (Jellyfin's users and what was watched, Sonarr, Radarr and the others): recovery menu → **1. Restore something from a backup** → **App settings, from a nightly backup**, then [APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back) for each app you want back.
   - **The app passwords**: recovery menu → **1. Restore something from a backup** → **The list of app passwords**. It asks for the **backup password** of the old server.
   - **Beta releases**: when the old server had joined the beta, setup puts the new one on it again (from the nightly backup of the apps' settings).
   There is no hurry: these copies were made on the old apps drive, so the new server's nightly backups count them as [backups from before a new drive](#backups-from-before-a-new-drive). They stay beside the new ones, however many nights pass, until you restore from them (each kind by itself) or delete them with **Delete old backups** on the dashboard's Backups page. The recovery menu marks them *from before the apps drive was replaced*.
6. **Backups go on.** Once setup's restore has finished with no folder left out, the restored folders are backed up to the same space. Until then, the backups to the nest wait. They also wait while the nest holds backups from before the rebuild that you have not restored. The **Family Nest** page and the **Alerts** page say so. This way new backups don't push those out. When you have everything you need, press **Start new backups** on the Family Nest page. Keep the Recovery Kit you used: it still opens the same space.

**The nest did not answer** (asleep, offline, its drive not connected): the apps start without the restore, and the next `sudo bash install.sh` asks again. Do not let the nest's owner make your space again. No new backup goes to the nest while it holds your old backups.

**Several nests.** Setup restores from one kit (the first nest's). For each other nest, paste its kit on the Family Nest page under **Back up to one more nest**: its backups wait the same way, and you can restore its backups from there into a folder you choose.

**A kit from before you paired again**, after the old server moved to another space, opens only that old space, which the nest's owner may have deleted. **No kit at all**: no new server can open the backups, and a new invite for an existing space is not possible yet (it is planned for a later release). The nest's owner's server has a key of its own that opens your space. So as a last resort, the nest's owner can copy your files out for you, in a terminal on the nest, onto a USB drive or a folder with room. They use your space's ID from their Family Nest page in place of `<slot>`:

```bash
sudo restic --no-cache -r /srv/nekoserver-nest/<slot> --password-file /srv/nekoserver/nest/private/host/<slot>.key snapshots
sudo restic --no-cache -r /srv/nekoserver-nest/<slot> --password-file /srv/nekoserver/nest/private/host/<slot>.key restore <ID> --target /mnt/usb/restored
```

(The first line lists the backups with their dates. `<ID>` is the one to bring back. restic is `/usr/local/lib/nekoserver-nest/restic` where setup installed its own.) They then hand you the drive.

**What does not come back from a nest**: anything you had not chosen (films, shows and music, unless chosen), Linux itself and its settings (Samba accounts, Steam saves), and the dashboard PIN, the backup password and the Tailscale sign-in, which you set again.

## Everything is lost except the USB drive

For the day the apps drive and the media drive are gone, perhaps with the system drive too, and the USB drive of the weekly copy is all you have. It holds your photos and videos, Nextcloud's files, Immich's and Nextcloud's database copies, the password lists and the newest nightly backup of the apps' settings. You need the **backup password** of the old server: the app settings and the password lists on the USB drive open only with it. Do the steps in this order.

1. **New drives and Linux.** Install Linux on the system drive (a new one if it was lost too) and download NekoServer, as for a new server ([README.md](README.md)). If you use Tailscale: before you sign the new Linux in, remove the old machine in the Tailscale admin console (Machines), so the new one gets the same name and your app addresses stay the same. A new, empty apps drive or media drive needs nothing from you: setup offers to prepare it. If a drive has anything on it, setup does not format it. Format it yourself, for example as ext4 with the Disks app (GNOME). The dashboard's Drives page, which can erase one, exists only once setup has run. Plug in the USB drive. Do not format it.
2. **Run setup once.** Leave the USB drive plugged in: setup reads from it which Immich version your newest database copy needs, and installs that one. To load an older copy, read step 1 of [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive) first. If you still have your old `my-config.json` (the system drive survived, or you saved a copy), put it next to `install.sh`, run `sudo bash install.sh`, and go on at step 5. Otherwise run `sudo bash install.sh` as for a new server. Choose the new drives, the same apps as before, and your USB drive as the USB backup drive. Choosing it changes nothing on it. This run is needed because the recovery menu reads the USB drive only once setup has saved settings that name it.
3. **Get your old settings back.** Run `sudo bash install.sh --recover`, choose **1. Restore something from a backup** → **App settings, from a nightly backup** → the copy on the USB drive, and type the old backup password. Your old settings file is in the restored folder, in `installer/releases/`, in the folder of the release the old server ran. Put it next to `install.sh` as `my-config.json`, in place of the one setup just wrote (use the folder names the menu and `sudo ls` show):

   ```bash
   sudo ls /mnt/nekoserver-media/restored/apps-DATE-TIME/installer/releases/
   sudo cp /mnt/nekoserver-media/restored/apps-DATE-TIME/installer/releases/vVERSION/config.json my-config.json
   sudo chown "$USER": my-config.json
   ```

4. **Run setup again** with `sudo bash install.sh`. It says that the old drives are not connected and asks for the new ones on the storage page: choose the same new drives as in step 2. The other answers come from your old settings.
5. **Bring your things back**, from the USB drive. Do it before the weekly copy's day (Sunday, unless you chose another), or at "Which files?" choose **As of an earlier backup** with a date from before the loss.
   - **Photos, albums and accounts in Immich:** [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive), steps 2 to 4.
   - **The app passwords:** recovery menu → **1. Restore something from a backup** → **The list of app passwords**, with the old backup password.
   - **The other apps' settings** (Jellyfin's users and what was watched, Sonarr, Radarr and the others): they are in the folder step 3 restored. [APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back) says how to put each one back.
   - **Nextcloud:** setup does not offer to bring it back, because its nightly backup was on the lost media drive. Load its database copy from the USB drive by hand, then put the files back: [Nextcloud's database](#nextclouds-database).

Jellyfin and Navidrome still list the films and songs that are gone: [The apps drive or the media drive broke](#the-apps-drive-or-the-media-drive-broke) says how to clear them.

What does not come back from the USB drive: films, shows and music (the music backup was on the media drive), folders you had made yourself on the lost drives, the old server's own Linux settings (Steam saves, Samba accounts), and the dashboard PIN and the Tailscale sign-in, which you set again.

## The recovery menu, step by step

1. **Start it:** `sudo bash install.sh --recover` in the NekoServer folder. Type your login password when `sudo` asks. On a server with a desktop the setup window opens too: it shows what the terminal says and asks the same questions, and you can answer in either. Without a desktop, or when the window cannot open, the menu works in the terminal alone.
2. **Choose "1. Restore something from a backup"**, then what you want back, by its number. `0` goes back (or leaves the menu). Nothing is written while you choose.
3. **Choose where from**, when the menu asks: **The media drive** or **The USB backup drive** (plug it in first). The menu shows the folder each backup is in. If it says no backup was found, check that the drive is plugged in.
4. **Choose a backup by its date**, where there are several (a night, a monthly snapshot, a password list). The newest is first.
5. **For photos and Nextcloud files, choose "Which files?":**
   - **As of the last backup** (recommended): the files you had at that backup, each as it was then. Files you had deleted on purpose stay out.
   - **As of an earlier backup**: the same, for a date you pick.
   - **Everything ever saved**: every file the backup has, also ones you deleted or renamed. Use this when you can't find something. The menu then asks **Which versions of each file?**: only the newest version of each (recommended), or every version, the older ones too.
6. **Choose the folder.** The menu suggests a new folder on the media drive, normally in `/mnt/nekoserver-media/restored/`, with the date and time in its name, and shows the free space on that drive. Use it, or type another new folder.
7. **Read "Review this restore".** It shows everything once: what is restored, the exact backup it comes from, which files and how big they are, the exact new folder, any files this backup no longer has, that nothing is overwritten, and that no app is stopped. Then it asks `Restore these items now?` Type `yes` to start (in the setup window: **Restore selected items**). `no` goes back, and nothing has been changed. Enter alone does nothing.
8. **Wait.** Every restored file is checked against the backup. While the weekly USB copy is using the USB drive (on Sundays, for an hour or more), the menu says so and does not read that drive: photos and password lists come from the media drive then, and for Nextcloud files (which only the USB drive has) try again once it has finished.
9. **Find your files** in the folder the review showed. The end of the restore says how to put the files back.

Good to know:

- **A file that could not be restored** (damaged or missing on that backup) is named at the end and in `NOT-RESTORED.txt` in the restore folder. Try the other backup (the media drive or the USB drive) for it.
- **Steam and Samba settings** come back in folders called `source0`, `source1` and so on. `restore-report.json` in the restore folder says which original folder each one is. To read it: `sudo cat /mnt/nekoserver-media/restored/FOLDER/restore-report.json`, with the folder name the menu showed in place of `FOLDER`.
- **The media drive is not connected or broken?** Then the menu asks you to type a folder on another drive for the restore, so it does not fill your system drive.
- **A monthly snapshot** holds the settings and databases of every app, and the app versions they were made with. It does not hold Linux itself, your photos, your Nextcloud files, films, shows or music. The menu looks at which of those app versions are already on the server. Only when some are missing does it ask whether to put them back too, and the review shows the answer.

## Check or repair a drive

This is the menu's second part, **2. Check or repair a drive**. It has three separate actions. None starts by being chosen: each first shows what it is about and asks.

1. **Check a drive that stopped taking new files.** Use it for such a drive, or for one on which Linux counted errors (after a network storage box or a cable was disconnected, say). The menu shows the exact drive: its device name (for example `/dev/sdb1`), where it is connected, what NekoServer stores on it, and that **every app is stopped** while the check runs. That takes a few minutes on a small drive, and an hour or more on a large or badly damaged one. After your `yes` it stops the apps and NekoServer's timers, because a task one of them started would connect the drive again during the check. The outage warnings and the phone alerts keep working. Then it disconnects the drive (never by force) and looks at it without changing anything on it. With no damage found, it connects the drive and starts the apps and the timers again. With damage found, it connects the drive again so you can copy off what you can't lose, and **leaves the apps stopped**, so they write nothing more to a damaged drive.
2. **Repair a drive.** A repair changes the drive and cannot be undone. A file that was damaged can come back empty, cut short, or be moved to a folder named `lost+found` under a number instead of its name; some may be lost. So first copy anything on the drive that you can't lose and that has no backup, and run the check first. A `yes` is not enough here: the menu asks you to type the drive's name as it shows it (for example `sdb1`). Anything else, or Enter alone, leaves the drive as it is.
3. **Fix damaged backup copies.** For backup copies that the file check found damaged or missing (the dashboard says so). The menu says how many, on which drive. After your `yes`, each one is replaced by a copy that still matches: the other backup's, or your own file in the app. A damaged copy is moved to a folder named `neko-damaged` on the same drive, never deleted. No app is stopped.

What the menu never does:

- It never checks or repairs a drive that is still open anywhere (mounted). If the drive could not be fully disconnected, it stops and says where it is still connected.
- It never checks or repairs a shared folder of a network storage box (NAS). The drive behind a shared folder belongs to the NAS, and only the NAS can check it.
- It checks and repairs only drives formatted as ext4 itself. For another kind (xfs, btrfs) it says so before the question; after your approval it stops the apps, disconnects the drive, and shows the command of that drive's own tool.

If a check or repair stops half way, the apps may still be stopped. Run `sudo bash install.sh` to connect the drives and start them again.

---

## The second copy stopped half way

You pressed **Add protection** on the **Drives** page, and the second copy was not finished. The media drive holds all your files and your apps use it, but they are on one drive only. Do not erase or unplug the media drive.

**If your files were moving to the new drive at that moment**, read [The move to the new drive stopped half way](#the-move-to-the-new-drive-stopped-half-way) instead. If you had pressed **Use the old drive as the second copy**, the media drive is the new drive now, and the steps below are about the old one.

1. Check the new drive's cable and power, and that both drives are connected.
2. If the page shows **Retry**, press it. The copy goes on where it stopped.
3. If the page shows **A mirror lost a drive**, add the new drive again there, or another one, under **Add the replacement drive**.

**The page says that the new drive holds part of a RAID array.** It is the half-filled drive itself. In a terminal, `cat /proc/mdstat` names the array (md127, say), and `lsblk` shows the new drive's partition (sdX1, say). Check that it is the new drive and not the media drive: **this deletes what is on the partition you name.** Then:

```bash
sudo mdadm --zero-superblock /dev/sdX1
sudo mdadm /dev/md127 --add /dev/sdX1
```

**The new drive is broken, and the media drive is Btrfs.** Take the broken drive out and restart the server. Press **Cancel this change** on the **Drives** page. The page then shows **A mirror lost a drive**: add another drive there.

**You pressed Cancel this change, the media drive is Btrfs, and both drives work.** The new drive is part of the filesystem already, so do not take it out. This command finishes the second copy, with your apps running. It takes hours:

```bash
sudo btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft /mnt/nekoserver-media
```

When it is done, `sudo btrfs filesystem df /mnt/nekoserver-media` shows RAID1 for Data, System and Metadata.

## The move to the new drive stopped half way

**Add protection** was moving your files to the new drive, and the page says that the move is not finished. The old drive still has all your files as they were when the apps paused. Do not erase either drive.

1. Check that both drives are connected, with their cables and power.
2. Press **Retry** on the **Drives** page. NekoServer finishes the move, or undoes it when your apps had not switched yet. A restart does the same.
3. If the page still says that it is not finished, run this in the NekoServer folder you downloaded. It does the same work and says what stops it:

```bash
sudo python3 migrate.py resume
```

**The new drive broke before the old one became the second copy.** Your files as they were at the move are on the old drive. Connect it and press **Go back to the old drive** on the **Drives** page. When the server or the dashboard does not start, run `sudo python3 migrate.py back --drive media_hdd` in the NekoServer folder. Films, shows and backups saved since the move were only on the new drive.

**The new drive broke while the old drive was being filled.** Then no drive holds all your films any more. Your photos and Nextcloud's files are on the drive you chose for them, and in the weekly USB copy or your Family Nest if you use them. Follow [The apps drive or the media drive broke](#the-apps-drive-or-the-media-drive-broke).

**The page says that the old drive holds part of a RAID array**, and does not offer it. The second copy stopped right after the old drive joined. In a terminal, `lsblk` shows its partition (sdX1, say). Check that it is the old drive and not the media drive: **this deletes what is on the partition you name.** Then press **Scan for drives**:

```bash
sudo mdadm --zero-superblock /dev/sdX1
```

## An upgrade failed, and going back failed too

When a NekoServer upgrade fails, your server goes back to the release it had. If that fails too, NekoServer clears what is known to get in the way, then tries once more by itself. It stops the newer release's apps and services, waits for other installations and for a busy computer, and makes room on a nearly full apps drive by deleting the newer release's download. It does not try a third time, also not after a restart.

If the second try fails as well, you get an alert on the dashboard and, if phone alerts are set up, on your phone.

- **What still works:** the alert names the apps that are running. Your photos, files and backups stay on their drives: going back deletes none of them. App updates and the monthly check are paused until this is fixed.
- **What to do:** open the dashboard's **Updates** page, **NekoServer upgrade** tab. It shows one command. Run it in a terminal on the server. It looks like this, with the release your server had:

  ```bash
  sudo bash /srv/nekoserver/installer/releases/v2.0.0-rc.17/install.sh
  ```

  It sets that release up again, and the alert goes away once your server passes its check.

**If the dashboard does not open,** the same command is at the end of the newest log: `sudo journalctl -u 'nekoserver-upgrade*' -n 40`.

**If the command stops too,** it says why. These causes need you, so NekoServer does not clear them by itself:

- **A drive is not connected.** Connect it, restart the server, and run the command again.
- **Another program uses an app's port.** The message names the port and the program. Stop that program, and run the command again.
- **A Linux installation was cut off.** On Debian and Ubuntu the message shows the command that finishes it (`sudo dpkg --configure -a`).
- **The server is slow to answer.** Wait until it is less busy, and run the command again.

You can also go forward instead: get the newest release with git ([README.md](README.md#install-with-git-instead)), and run `sudo bash install.sh` in its folder. The install file can't do this: it changes nothing on a server that runs another release.

## No name lookup after a power cut

While Tailscale runs, some systems (Debian 12, for example) use Tailscale's own settings for looking up names on the internet. Tailscale saves the original settings and puts them back when the server shuts down normally. A power cut leaves Tailscale's settings behind, and the server may then find no names on the internet, also after more restarts. NekoServer repairs this by itself: at the next start, before Tailscale starts, it puts the original settings back (`nekoserver-name-lookup.service`). It changes nothing when the settings are not Tailscale's own.

From release 2.1 on, the dashboard shows the alert **Your server can't look up names on the internet** while this lasts. Your server tries it every 10 minutes, and the alert comes after two failed tries in a row. Restart your server first, so the repair can run. The alert goes away with the restart, and it comes back within about 15 minutes if the repair did not help.

Do the repair by hand if the alert is still there 30 minutes after the restart, or if your release is older than 2.0.0, which does not have the repair. Do it at the server itself (not over Tailscale, which stops for a moment):

1. Run `head -n 1 /etc/resolv.conf`. Go on only if it shows `# resolv.conf(5) file generated by tailscale`.
2. Run `ls -l /etc/resolv.pre-tailscale-backup.conf`. Go on only if the file is there: it holds the original settings.
3. Put the original settings back:

```bash
sudo systemctl stop tailscaled
sudo mv /etc/resolv.pre-tailscale-backup.conf /etc/resolv.conf
sudo systemctl start tailscaled
```

If the second line says that there is no such file, Tailscale put the original settings back itself as it stopped. Run the third line all the same.

If step 1 shows something else, Tailscale is not the cause. Restart your router: it usually looks up the names for your whole home.

## For administrators

The rest of this page is the technical reference: how the backup lists work, and the command-line recovery tools for snapshots, test restores and replacing Linux.

### Which files: how the lists work

**Restore only the files you had.** The weekly photo and Nextcloud copies only ever add files. A file you deleted on purpose is still on them, and a renamed or moved file is there under both its old and its new name. So each weekly copy also writes down which files you had at that moment, and which saved copy holds each one's content then. These lists are saved in a hidden folder in the backup, the newest 26 of them (`.neko-inventory`). A run writes a new list only when something changed since the last one (the monthly check right after a weekly copy, or a week without changes, adds none), so with the weekly schedule they reach back at least half a year. With the older `"backup_schedule": "legacy"` for photos (a copy every few hours), the photo lists can cover only days. When you restore photos or Nextcloud files, the recovery menu asks **Which files?**:

- **As of the last backup** (recommended): only the files you had at the newest weekly copy, each as it was then. Deleted files stay out, and a renamed file comes back only under its new name.
- **As of an earlier backup**: the same for a date you pick from the list.
- **Everything ever saved**: every file the backup has, also the ones you deleted or renamed. It is followed by **Which versions of each file?**: only the newest version of each (recommended), or every version.

Before it copies anything, each run notes that it has started (`.neko-inventory/last-run.json`, "pending"). It notes itself as complete only once its files, its checksum list and its list of files are all written. The newest backup may not have finished: it was cut off half way, or its list could not be written (on a full drive, say). Then the dashboard shows it as incomplete (when its list failed), and the menu does not offer the older list as "the last backup". It says that the newest backup did not finish, and that the newest complete list is from an earlier date and leaves out the files backed up after it. It recommends **Everything ever saved**. The older list is still offered, named by its date.

**Where a restore goes.** Restores go into a new folder in `restored/` on the media drive, but only while the media drive is open and is the drive your settings name. When it has failed or is unplugged, its folder is an empty one on the system drive. The menu then says so and asks you to type a folder on another drive (a folder under the media drive's folder is refused), so a restore never fills the system drive. Each restore gets a folder of its own, named after the date and time to the second (with `-2`, `-3` added if that name is taken), so restoring again at once never runs into "That folder already exists".

**Who can open restored photos and Nextcloud files.** They are made yours: at the end of a photo or Nextcloud restore the new folder and every file in it are given to the account that ran `sudo` (or, without sudo, to the media account in your settings, `media.uid`), still private to it. So you can open them from your desktop and pick them in the browser's Upload window. The media drive's `restored` folder lets that account's group in. The other restores stored there (app settings, monthly snapshots) stay private to root. If the folder you chose is somewhere that account can't reach, the menu says so and prints the `sudo mv` line that moves it into your home folder.

Each list also keeps the checksum of every file's content, so a date restores exactly what you had then: also when a file later became a folder (and the backup moved its saved copy into `neko-replaced`), or a new file took its name. A file whose content no saved copy holds any more is named as not restored, never replaced by another file's content. Lists written by release 0.39.6 have no checksums: a file that became a folder (or the other way round) after such a list is left out of that date's restore, and the menu says so. "Everything ever saved" still has every saved copy of it. A backup made before 0.39.6 has no list yet. Then the menu says so and restores everything ever saved: look through the restore folder and delete what you had removed before uploading the rest. A list that can't be read is never used; the menu then offers everything too. A photo still being written during a weekly copy is not in that copy yet, so it is not in its list either.

**Restored files keep their dates.** Each restored photo, video or Nextcloud file gets back the date it was last changed, as the backup noted it, so Immich sorts a photo without a date inside it (a scan, a screenshot) under the right day. A file whose date the backup never noted (it was saved before NekoServer noted dates, and is no longer on the server) comes back dated the day of the restore. Files copied off the backup drive by hand carry the date the backup wrote them: use the menu when the dates matter.

### What each operation does

The commands of `recover.py` (`sudo python3 recover.py COMMAND`; `--help` lists them, and `COMMAND --help` a command's own options):

| Command | Default behaviour | With --apply |
| --- | --- | --- |
| check | Checks the UUIDs of the open drives and the saved checksums of the installer | No apply mode |
| checkpoint | Looks at the running Docker and which store it uses | Saves a private note of this server (the host checkpoint) on the apps drive |
| reattach | Checks what reattaching the existing store needs | Sets up the new Linux and starts the same store, after you confirm the apps drive's UUID |
| snapshot | Checks what it needs and shows what it would pause, copy and dump | Makes a new matched Immich snapshot. It pauses the running services for the copy, then starts them again |
| restore-test | Checks every snapshot file and shows the separate test copy it would make | Restores into new, separate files and a new database, after you confirm with RESTORE-ISOLATED |
| resume | Start Immich again after a snapshot that was cut off (power cut, command killed) | No apply mode |
| install-docker | Show which Docker and Compose packages would be installed (after replacing Linux) | Install them and keep Docker stopped, for `reattach` |

These tools are separate from the normal setup. None of them formats a drive, overwrites an existing snapshot or workspace, replaces the live Postgres folder or converts Docker to Podman. A check that passes does not prove that your photos can come back. A snapshot stored on the same media drive as the photos does not protect you when that drive fails.

### Prepare while the current server works

Run this release's foundation profile once. It saves the recovery tools and notes the checkpoint. When Docker is already set up correctly, it sees that and does not restart it. The checkpoint works with rootful Docker on the classic overlay2 store. Any other store needs a recovery plan of its own, tested separately.

```bash
sudo bash install.sh --profile foundation --apply
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py check
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py checkpoint --apply
```

Before you replace Linux, copy the current config.json, host-checkpoint.json, the installer folder and your own separate backups somewhere you can reach, away from the system drive (with `sudo cp`: only root can open these files). Keep the same media UID and GID, and note the Docker version: the new Linux needs that version or newer. The settings name your drives. The apps' secrets belong in the protected Compose and appdata files and in the snapshots. Do not put those secrets into ordinary logs.

### Create a matched photo snapshot

The snapshot reads the Immich that is set up, at its pinned version, and the containers it really uses. It checks the usual upload and database folders and that the database logins and addresses match. External libraries and your own services, hardware or user settings need a recovery plan of your own. The tool refuses rather than quietly leave them out.

Choose a new name directly under recovery-snapshots on the apps drive or the media drive. The free space must hold the whole upload folder, room for the database and some to spare. A snapshot of a large library can take a long time. While it copies and dumps, Immich's running services other than the database stay paused. Do not do other work on Immich at the same time. Before it stops them, it notes which ones it stopped and installs a one-time start-up service (`nekoserver-immich-snapshot-resume.service`). So if the server loses power or the command is killed half way, Immich is started again at the next start. You can also start it yourself with `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py resume`. The note and the service are removed only once the services are seen running.

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py snapshot --destination /mnt/nekoserver-media/recovery-snapshots/first-test
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py snapshot --destination /mnt/nekoserver-media/recovery-snapshots/first-test --apply
```

The finished folder holds upload/, database.sql, compose-resolved.json and snapshot.json. Every file has its checksum, and the images are pinned by digest. A file named .incomplete means the snapshot failed, and it cannot be restored. Use a new name when you try again: finished files are never overwritten. A snapshot that was cut off writes the services it must start again into its private .incomplete file. If the process was killed by force, look at those services and start them yourself. If starting the services fails, the command reports a failure even when the snapshot itself finished. Then look at the services and start them yourself on the server.

Copy the WHOLE finished folder to separate storage, with a tool that keeps its paths and its protected permissions. Then run the restore preview on that copy to check every byte. Keep snapshots private: the Compose settings in them hold database logins, and the SQL holds personal details. On a filesystem without POSIX permissions, protect it through the drive's own settings: copying 0600 files is not enough. Check that the drive you copy it to has room for the whole folder. The weekly add-only photo copy goes on by itself. It does not copy these full snapshots anywhere.

Older SQL dumps on their own, and the add-only archive, cannot be used as this kind of matched snapshot. Those files still hold useful material for a recovery, but you need a by-hand recovery made for their Immich version, and some content made again.

### Rehearse the restore without replacing production

Use a new workspace directly under recovery-tests on the apps drive or the media drive, with room for both the copied upload folder and a new database. The database needs POSIX owners and permissions. The test uses port 2284 unless you choose another; the live Immich uses 2283. An existing workspace is never used again, not even one a failed test left.

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py restore-test --snapshot /mnt/nekoserver-media/recovery-snapshots/first-test --workspace /srv/nekoserver/recovery-tests/first-test
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py restore-test --snapshot /mnt/nekoserver-media/recovery-snapshots/first-test --workspace /srv/nekoserver/recovery-tests/first-test --apply --confirm RESTORE-ISOLATED
```

The tool checks the snapshot, makes separate upload, Postgres and cache folders, writes a protected Compose JSON file and picks a unique neko-restore-* project. Its container, volume and network names and its folders are all separate from your real Immich. The test network has no way out: it has no IP masquerading, and before anything starts on it the tool adds two firewall rules for it (`neko-rt-<port>`, in the `INPUT` and `DOCKER-USER` chains) that drop every connection the restored app starts itself, towards the server (Samba, SSH, your other apps) and through it (the home network, the internet). Connections between the test's own containers (Immich, its database, Redis and the ML service) stay on the test network and are allowed. Without those rules the test does not start. They stay in place, harmless, until the server next restarts. So nothing that reaches outside works: the new ML cache may lack models it would download, and OAuth or other outside services may not work during this test. The test address on the server works. What the test is for: signing in with a local password, and getting your photos and videos back.

Only Postgres starts before the SQL is loaded. The load is one transaction and stops at the first error. After the tables are checked, the app services start and the tool checks the web page on the server. Missing images can be downloaded by their exact digest. A newer release is never used in their place. When the tool's checks pass, it still ends with exit 1 (needs_setup), because you must check the result yourself. A failure ends with exit 2.

Open http://127.0.0.1:2284/ on the server. The private restore-report.json has the project name and the results. Then check:

1. The existing local accounts can sign in, and a sample of albums, photos and videos have the details you expect.
2. Download original files and compare their SHA-256 checksums with the originals you saved separately. Test HEIC, RAW and Live Photo companion files and large videos where you have them.
3. Check the number of photos and videos, and look at a sample of older and newer dates, not just the thumbnails. A count of table rows and a page that loads do not prove that everything came back.
4. Delete one spare copy in the TEST Immich only, and check that the real file, the permanent archive and your separate backup have not changed.
5. Read the test containers' logs on the server for migration, storage or media errors. Restart only the test project and check playback and the files again.

The test leaves its containers and data there for you to look at. To stop it, use the exact project name from its report and that workspace's compose.json:

```bash
sudo docker --host unix:///var/run/docker.sock compose -p PROJECT_FROM_REPORT -f /srv/nekoserver/recovery-tests/first-test/compose.json stop
```

Do not put your real project's name there. On purpose, the tool never deletes anything by itself and never switches your real Immich over. Leave a failed workspace as it is, to find out what went wrong. Never delete the live Postgres folder to try this tool again.

### Replace the OS and reattach the existing store

This works on x86_64 Arch/Nyarch, Debian/Ubuntu, Fedora, RHEL / Rocky / AlmaLinux and openSUSE (tried on AlmaLinux 10 and openSUSE Tumbleweed; not yet on Fedora). It needs the classic overlay2 Docker store, and a Docker of the version that last ran the apps, or newer. An older Docker is refused, because it may not read the store. The apps' data moves between these Linux families. The server's own Linux settings (in the server settings backup) belong to the Linux they came from, so restore those only onto the same family. Converting the store to Podman is not supported. A change of UID or GID, a new drive or a change of storage backend needs a plan of its own, tested first.

1. While the old Linux still works, finish the checkpoint and backup steps above. Copy your settings file, `my-config.json` in the installer folder, off the system drive. Only the administrator (root) can open it, so the copy needs `sudo`. In the installer folder, with a USB stick plugged in and its folder in place of `/media/$USER/STICK` (`lsblk -f` shows it):

   ```bash
   sudo cp my-config.json /media/$USER/STICK/
   ```

   Setup also saves a copy on the apps drive, `/srv/nekoserver/installer/releases/v2.0.0-rc.17/config.json` (and, when the settings change, the earlier ones beside it as `config.previous-<date-time>.json`: always the oldest, and the newest four after it). When a rebuilt copy of the same release replaces the saved one, as after reinstalling Linux, its settings and their earlier copies move into the new one, so they are still there. The same happens when an older release's copy is removed to save room. The copy is next to the host checkpoint (`installer/host-checkpoint.json`), which setup writes by itself. Each nightly app backup keeps the Docker version in it up to date, as Linux's own updates move Docker on. Keep separate backups of the appdata, Compose files, virtual machines and media that matter to you: the photo snapshot covers Immich, not every app.
2. Install the new Linux onto the system drive only (the drive Linux was on before; on a new PC, its own system drive). Leave the apps drive and the media drive as they are. Recreate the desktop user with the expected UID/GID: the first account you make while installing Linux usually has the number 1000; `id -u` shows it, and it must be the `"uid"` under `"media"` in your settings.
3. Download the installer (the same release). In its folder, put your saved settings file next to `install.sh` as `my-config.json` (the first line, with your stick's folder), and run a normal setup. For Tailscale, a new Linux is a new machine, also on the same PC. So before you sign it in, remove the old machine in the Tailscale admin console (Machines). If the old one is still listed, the new one gets another name (the old name with `-1` at the end, say), and the apps' Tailscale addresses on your phones no longer work.

```bash
sudo cp /media/$USER/STICK/my-config.json my-config.json
sudo bash install.sh
```

It opens the drives itself (it formats none of them) and builds NekoServer's program for this Linux. That also replaces the copy saved on the apps drive: the one the old Linux built may not start on this one (one built on Arch, Ubuntu 24.04 or Fedora does not start on Debian 12), and the reattach in step 5 needs it. Until step 5 is done, that run stops at the Docker step and points here. That is expected: it never takes over the existing app store by itself. A Btrfs pool over several drives is opened and recognised like a single drive. Leave any copy of the apps drive or the media drive (made with `dd` or Clonezilla) unplugged: the drive checks refuse while two drives look the same. An encrypted drive must be listed in `/etc/crypttab` on the new Linux too; setup says which one.

If you did not save the settings file, take the copy from the apps drive first. Find the apps drive with `lsblk -f` (by its size or label; `FSTYPE` shows ext4, xfs or btrfs). Then, in the downloaded installer's folder, open it read-only. The extra option makes sure nothing is written, even to a drive that was not shut down cleanly (a plain `-o ro` still replays the filesystem's log of unfinished writes): `noload` for ext4, `norecovery` for XFS, `nologreplay` for Btrfs. A Btrfs apps drive used with a subvolume (`"subvolume"` under `data_ssd` in the settings, `/@data` say) is opened with that subvolume:

```bash
sudo mkdir -p /mnt/neko-ssd-read
sudo mount -o ro,noload /dev/sdX /mnt/neko-ssd-read             # ext4
# sudo mount -o ro,norecovery /dev/sdX /mnt/neko-ssd-read       # XFS
# sudo mount -o ro,nologreplay,subvol=/@data /dev/sdX /mnt/neko-ssd-read   # Btrfs with a subvolume (yours may have another name)
sudo cp /mnt/neko-ssd-read/installer/releases/v2.0.0-rc.17/config.json my-config.json
# If setup already ran on the new Linux with new settings, that file holds those: take
# the config.previous-<date-time>.json beside it whose "storage" UUIDs are your drives'
# (the oldest one there is never removed, so the settings from before are kept).
sudo chown "$USER": my-config.json
sudo umount /mnt/neko-ssd-read
```

(Not sure which Btrfs subvolume? Mount the whole filesystem with `sudo mount -o ro,nologreplay,subvolid=5 /dev/sdX /mnt/neko-ssd-read`: each subvolume is a folder there, and the settings are in the one holding `installer/`, at `/mnt/neko-ssd-read/@data/installer/releases/v2.0.0-rc.17/config.json` for `/@data`.) Then run `sudo bash install.sh` as above. To open only the drives, without the rest of setup, run `sudo bash install.sh --config /path/to/my-config.json --module storage --apply`. It does not replace the program saved on the apps drive, so run the normal setup before step 5 anyway. Settings that were on the old system drive are asked for again: the dashboard PIN, the Samba password, the Tailscale sign-in and the backup password (a new backup key; monthly snapshots made before still open with the password they were made with, see "App password files" below). The gateway's certificate authority is stored on the apps drive, so phones that trusted it keep doing so. Setup gives its files to the new Linux's caddy account.

4. Install Docker the way setup does, and keep it stopped (a Docker that starts on its own makes a fresh, empty store of its own):

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py install-docker --apply
```

It takes Docker's own packages on Debian, Ubuntu, Fedora and RHEL (from Docker's repository, which setup adds) and the system's on Arch and openSUSE, with the Compose plugin, and leaves `docker.service` and `docker.socket` stopped. It must be the version the host checkpoint names (`docker_version`) or newer. Debian's own `docker.io` is usually older (20.10 on Debian 12) and is refused: if you installed it, remove it first (`sudo apt remove docker.io`). If you installed Docker yourself, stop it before step 5: `sudo systemctl stop docker.service docker.socket`. If /var/lib/docker already holds data, recovery refuses to go on, so you can look at it first.
5. From the checked release saved on the apps drive, look at the reattach first, then confirm it:

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py check
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py reattach
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/recover.py reattach --apply --confirm YOUR_APPLICATION_SSD_UUID
```

`check` also says when NekoServer's program saved on the apps drive does not start on this Linux. Then run `sudo bash install.sh` (step 3) first. The UUID must exactly match storage.data_ssd.uuid. The tool puts the drive guard (it checks the UUID) in place before it sets up and starts Docker. The existing store's restart rules may start its existing containers. If the checks after the start fail, the tool stops Docker and its socket. It leaves settings it did not write alone. It refuses to change owners or the storage backend by itself, and it refuses an older Docker. After a successful takeover, the host checkpoint names the Docker version now running.

6. Run the profiles you need again, from the same release, to set up the timers, the network and Steam on your TV on the new Linux. Sign in to Tailscale, set the Samba password and sign in to Steam as needed. Run the media health checks. Test the apps' data, uploads and playback, the backups, and what happens at a restart and with a drive unplugged.

Reattaching the store is not a restore from a backup. Before you delete your only originals, a real change of hardware or Linux, a restore from a matched snapshot and a separate copy of your photos must all have worked.

### Backups from before a new drive

After a new apps drive (or a filesystem made again on the old one), the nightly backups start again with the fresh, empty apps. So that they never push out the good ones, every backup notes which apps drive it was made from. That is an ID NekoServer writes once on the drive (`installer/origin.json`). A move to a new drive with `migrate.py`, a cloned apps drive, or the same drive put in another PC keeps it. A backup made from another drive stays, whatever number of backups the settings ask for, and it is never deleted to make room on a full drive: the nightly app settings and Nextcloud backups, Immich's and Nextcloud's weekly database copies on the media drive and the USB drive, the app settings on the USB drive, the password lists, and the monthly snapshots (the monthly check made on the new drive, even in the same month, never takes the place of one from before). The server settings backup does the same after Linux is installed again: it goes by Linux's own machine id. Backups made by 2.0.0-rc.12 and earlier note no drive: those made before the apps drive's filesystem was made count as another drive's.

New backups go on being made beside the old ones. The old ones stay until:

- you restore that kind of backup from one of them with the recovery menu (or setup brings Nextcloud back from one): the old backups of that kind then go the usual way, oldest first; or
- you delete them: **Delete old backups** on the dashboard's Backups page (it asks for the PIN), or `sudo python3 backup_origin.py --release` in the NekoServer folder (it says how many and how big, and asks).

The recovery menu does not restore Immich's and Nextcloud's weekly database copies. When you [restore one by hand](#rebuild-immich-from-the-usb-drive), NekoServer can't tell, so the old copies stay until you delete them.

Nothing else deletes them. They take room on the backup drives. The dashboard says how many there are and how big. When a backup does not fit, the reason it gives says that they take part of the room and that NekoServer is saving them on purpose.

### Data on an Extra drive

Files the dashboard's Drives page moved to an Extra drive stay on it when the apps drive or the media drive is lost. They are in the same folders as on the drive they came from, under `/mnt/nekoserver-drives/<name>/` (`d3`, say):
- photos: `photos/immich-library`;
- films and shows: `library/movies`, `library/tv` and `library/downloads`;
- music: `library/music` and `library/downloads/music`;
- Nextcloud's files: `cloud/files`;
- the backups: `backups` (the nightly app backups, the server settings backups, the photo and Nextcloud copies, Immich's database copies), and the weekly photo archive in `photos/archive`.

An old copy a move left (`nekoserver-old-<kind>-<id>`) stays on its drive until you press **Delete old copy** on the Drives page.

When a move is undone, it takes away only what it put at the new place itself, and only while that is exactly as the move put it there. Anything else it finds there stays where it is: a file someone saved there while the copy ran, or a folder of the move's that someone wrote a file into. The result of the change names it (the first twenty, and how many more). When the move is undone before its switch, the new copy (`nekoserver-new-<kind>-<id>`) is deleted only when it holds nothing but the move's own files. Otherwise it stays, and the result names it. When the move is undone after its switch, the new copy always stays and is listed, because your apps may have saved files in it.

What a change set aside this way, and its own entries it left because they changed, are listed on the Drives page under **Set-aside files**. Press **Delete set-aside files** once you have looked at them. What NekoServer only finds is shown as information, without a Delete button: a `nekoserver-new-`, `nekoserver-deleting-` or `nekoserver-kept-` folder left behind, and files in a kind's folder on a drive that kind is not on now (old folders that could not be moved aside, or what an app saved there afterwards). To delete set-aside files, or to delete an old copy that may hold the only copy of a file, you tick a box to say you saved what you need. The server checks that tick. An old copy deleted without the tick is first compared with your files, file by file, by what is in them. That covers everything in its folder, also files outside the folders of that kind. It is deleted only if every file in it is also in your files. A file saved into it while it is compared stops the delete. A delete never goes into another drive connected inside the folder it deletes: it is refused before anything changes, and when the start finds one in a folder it was deleting, it gives that folder its name back and says so.

**Switch … back to …** goes only into an old copy whose list shows everything in it exactly as its move left it. It then follows what was changed and deleted since, in the place where the files are now. Any other old copy may hold files that are nowhere else, and nothing is ever copied into it. These are:

- an old copy given back by a switch back that a power cut undid (it may also hold what the apps wrote after it, photos from a phone, say);
- the old copy made when a drive is connected again after your files were switched back from it while it was not connected (it holds what the apps wrote on it before it went);
- one something was saved into;
- one an earlier release made;
- one that a stopped switch back had started to bring up to date.

For those, the Drives page offers the ordinary move to that drive instead, which copies into a new folder there. Then look in the old copy (the page names its folder) and delete it when you are done.

A change itself uses rsync's quick check (each file's size and time), and never deletes anything on the strength of that check alone. An undo after the switch keeps its new copy. A switch back sets aside every file it replaces or deletes in the old copy, in `nekoserver-kept-<kind>-<id>-<n>`. What is in the files is compared only when you delete a copy without the tick. Some copies must not delete anything: a move finished after a power cut, a move undone after its switch because setup could not use the new place, and what comes back from a drive that was not connected. These copies add without deleting, and leave a newer file where it is. Each file they replace is moved into `nekoserver-kept-<kind>-<id>-<n>` at the top of that drive, one folder for each pass, so a later pass never writes over what an earlier one set aside. When the old place is full, what could not be copied back is still in the new copy, which stays and is listed. The apps go back to the old place all the same. Sometimes a move is undone while the drive it went to is unplugged (setup failed because the drive dropped off, say). Then what the apps wrote there stays on that drive. When it is connected again, that is copied back to your files the same way, and the rest becomes an old copy on that drive, which says whether everything could be copied back. NekoServer's list of what an old copy held when its move left it is `/etc/nekoserver-backups/storage/old-<kind>-<id>.json`.

**A new apps drive or media drive.** Put in the new drive and run `sudo bash install.sh` as [The apps drive or the media drive broke](#the-apps-drive-or-the-media-drive-broke) says. Nothing needs editing, even with a `my-config.json` from before the move. Setup reads where the data is from `/etc/nekoserver-os/places.json` on the system drive, and says so in one line ("Your files were moved on the dashboard, so NekoServer uses them where they are now: ..."). It asks for the new drive as before and opens the Extra drives again. When the backups were moved to one, it makes them reachable at `/mnt/nekoserver-media/backups` again. With the backups on an Extra drive, a lost media drive does not take them with it: the recovery menu finds them there.

**The system drive lost too.** NekoServer's note of the places is in the server settings backup (`backups/host-user`). The places are also in the copy of the settings on the apps drive, `/srv/nekoserver/installer/releases/v2.0.0-rc.17/config.json`, which each change on the Drives page writes. That copy is in the nightly app backup, and the weekly USB copy carries it too (the recovery menu's **App settings, from a nightly backup**). With only the system drive lost, use the apps drive's copy as [Replace the OS and reattach the existing store](#replace-the-os-and-reattach-the-existing-store) says. With the apps drive lost too, take `config.json` from the restored app settings and use it as your `my-config.json`. Setup then asks for the new apps drive, and the Extra drives keep their places.

### Gateway recovery

Keep the gateway's settings, its notes of file owners and Caddy's protected certificate authority on the apps drive. Give the files back to the right accounts yourself, and never copy private keys to phones or computers. Run the current home and remote access profile again only once the drives, the accounts and the network are checked. See GATEWAY.md.

### NekoServer's background program

Read RUST-RUNTIME.md before you upgrade NekoServer's program. The recovery files saved with each release hold its source, the program and the build's checksums. You choose the program on purpose. After a new Linux, run the steps that use it again, so its services and the private identities of its backups come back. The server check looks at the chosen program and the commands it loaded. A change of backend needs a new report and a test with a restart. You must still test a real restore of files and databases.

### Media application state

The nightly snapshots of the media apps, and how to restore them into a new folder with their checksums checked, are in [APP-BACKUPS.md](APP-BACKUPS.md). They leave out Immich and its PostgreSQL database, your media, virtual machine disks and the server's own Linux settings and files. Do not run restored Compose files with their original folders.

### App password files

Monthly snapshots store the list of app passwords, encrypted (see MONTHLY-MAINTENANCE.md). To get it back, you need the backup password of the server that made the snapshot, chosen in its setup (on a rebuilt server, the old password, not a new one chosen since; for a key made before 0.28.5: the sudo password you had then). Restore it with:

```bash
sudo python3 backup_secrets.py --restore /ABSOLUTE/BACKUP/RUN --to /ABSOLUTE/NEW-DIRECTORY
```

A snapshot made without a backup key holds the list unencrypted in `data.tar` instead (marked *not encrypted* in the list). The easiest way to get it back from either kind is `sudo bash install.sh --recover`, then **1. Restore something from a backup** and **The list of app passwords**: it copies `secrets/accounts/`, each app's `compose/<app>/.env` and Nextcloud's `appdata/nextcloud/html/config/config.php` into a new folder, says where each one is, and asks for the backup password only when the snapshot is encrypted.

### Rebuild Immich from the USB drive

Use this when both the apps drive and the media drive are lost, or the apps drive alone (Immich's database is on it). In that case the media drive has the same database copies (with their notes) in `/mnt/nekoserver-media/backups/immich-database/`, so take them from there. Photos stored on the media drive (`"photos": "media"` under `"locations"`) are still in place: skip step 2. Photos stored on the apps drive come back from the media drive's archive: choose **The media drive** in step 2. The USB drive holds the photos and videos (`upload/` and `library/`), the newest weekly Immich database copies (`immich-database/immich-<date>.sql`, the newest 4 of them), each with a `.sql.json` note of the Immich version that made it, when, and its checksum, and `immich-database/IMMICH-VERSION.txt`, which names the version of the newest copy. If the newest copy is missing, more than 8 days old or has no note, the weekly USB backup shows as **Incomplete** on the dashboard. Together they bring back albums, faces, people, users and settings as well as the pictures.

**Do not open or upload to the new Immich until step 3 has loaded the saved database.** Setup starts Immich with a new, empty database. Step 3 deletes that database and puts the saved one in its place. So anything added to the new Immich before then is lost from Immich: uploads, accounts, albums. Photos uploaded then stay on the drive as files, but Immich no longer shows them.

1. Run setup with the drive that holds the database copies connected. A database copy must be restored into the same Immich version, so before setup installs Immich it looks for your newest copy: on the media drive, then on the USB backup drive you chose. It installs the version that made that copy, and says so: *Immich: setup installs v3.4.3, the version that made your newest Immich database copy*. Then go on with step 2.

   **Set the version yourself** only when you want to load an older copy that was made by another version, or when the newest copy has no `.sql.json` note. Do it before setup installs Immich: on an Immich that is installed already, setup does not change the version. The version is in the `.sql.json` note of the copy you will restore (`IMMICH-VERSION.txt` names it for the newest copy). The copies' folders can be opened only with `sudo` (not in the file manager), so list them and read the note in the terminal. On the USB drive, plugged in (on a server with a desktop it opens under `/media/` and your user name):

   ```bash
   sudo ls -l /media/$USER/*/immich-database/
   sudo cat /media/$USER/*/immich-database/IMMICH-VERSION.txt
   ```

   On the media drive the folder is `/mnt/nekoserver-media/backups/immich-database/` (`sudo ls -l /mnt/nekoserver-media/backups/immich-database/`). On a server without a desktop the USB drive is not opened for you: `lsblk -f` shows it (by its size and label), then `sudo mkdir -p /mnt/usb` and `sudo mount -o ro /dev/sdX1 /mnt/usb` with its name (read-only: it may be the only copy left, and every step here only reads it), and the folder is `/mnt/usb/immich-database/`. Step 3 says when to close the drive again.

   The version goes into setup's settings file, `my-config.json` in the NekoServer folder you downloaded:

   - **The file is there** (Linux is the same as before, or you put your saved copy there): set the version now, with the commands below.
   - **The file is not there** (a new Linux): setup makes it, but deletes it again when you stop before you approve the installation. So run `sudo bash install.sh`, answer its pages, and approve the installation. Setup then shows **Tailscale: connect this server**. Press Ctrl+C there: setup stops before it installs any app, and the file stays. Now set the version with the commands below.

   In the NekoServer folder, with your copy's version in place of `v3.4.3`:

   ```bash
   sudo sed -i 's/"immich_version": *"[^"]*"/"immich_version": "v3.4.3"/' my-config.json
   sudo grep immich_version my-config.json
   ```

   A copy made by Immich 3 (`v3…` in its note) can be loaded into Immich 3 only, and one made by Immich 4 into Immich 4 only. With the version set, setup installs the database program that fits by itself.

   The second line shows the version that is set now. Then run `sudo bash install.sh` (choose **Continue unfinished setup** if you stopped it). Setup uses the version you set, whatever your copies say.
2. Get the photos back with the recovery menu, not by copying the USB drive's folders as they are: the drive holds every version of a changed file (the plain name is the first one) and NekoServer's own notes beside them. Run `sudo bash install.sh --recover`, choose **1. Restore something from a backup**, **Photos and videos (Immich)**, then **The USB backup drive**. At "Which files?" choose **As of the last backup**; on a backup made before 0.39.6 (no such question) choose **Only the newest version of each file** at "Which versions of each file?". Use the folder it suggests and answer **yes** under "Review this restore". It restores the current version of each file, checked against the backup's checksums, into a new folder on the media drive (`/mnt/nekoserver-media/restored/photos-<date-time>/` with the default folders; the menu names it). Then put its two folders into the folder Immich keeps its library in, keeping their names. That folder depends on where setup put the photos (`"photos"` under `"locations"` in `my-config.json`): `/srv/nekoserver/photos/immich-library/` on the apps drive (`"ssd"`, the default), or `/mnt/nekoserver-media/photos/immich-library/` on the media drive (`"media"`). You don't have to work it out: the menu ends with the exact command for your server, like this one for photos on the apps drive:

```bash
sudo cp -a -n /mnt/nekoserver-media/restored/photos-DATE-TIME/upload /mnt/nekoserver-media/restored/photos-DATE-TIME/library /srv/nekoserver/photos/immich-library/
```

   `-n` leaves a file that is already there as it is, so nothing in the library is overwritten. Use the folder the menu named. If setup put the photos on the media drive, copy them to `/mnt/nekoserver-media/photos/immich-library/` instead (`"photos": "media"` under `"locations"` in `my-config.json`). Then run `sudo bash install.sh` again: it makes Immich's other folders (thumbnails, converted videos, profile pictures, its own backups) on the drive, which Immich needs to start; Immich makes the thumbnails again by itself. When everything works (step 4), you can delete the restore folder.
3. Put the newest database copy back. Immich's own guide (docs.immich.app/administration/backup-and-restore) is written for Immich's own copies, which are compressed and hold every database: followed as it is, its `gunzip` refuses NekoServer's copy, and its `psql --dbname=postgres` puts the tables in the wrong database, so Immich stays empty. NekoServer's copy is plain SQL of the `immich` database (`pg_dump -d immich`). Use these commands instead, with your copy's name in place of `immich-DATE.sql` and its folder in place of `/mnt/nekoserver-media/backups/immich-database/` if it is on the USB drive (the folder step 1 listed). The compose folder, like the copies' folders, opens only for root, so the commands name it in full instead of going into it:

   ```bash
   c=/srv/nekoserver/compose/immich
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env stop immich-server immich-machine-learning
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env exec -T database psql -U postgres -d postgres -c 'DROP DATABASE immich WITH (FORCE)' -c 'CREATE DATABASE immich'
   sudo sed "s/^SELECT pg_catalog.set_config('search_path', '', false);\$/SELECT pg_catalog.set_config('search_path', 'public, pg_catalog', true);/" /mnt/nekoserver-media/backups/immich-database/immich-DATE.sql | sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env exec -T database psql -U postgres -d immich --single-transaction -v ON_ERROR_STOP=1
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env start immich-server immich-machine-learning
   ```

   The first line names the compose folder for the others (type them in the same terminal). The third line empties the new, empty database setup made (its only account is the one setup created, which the copy brings back). The fourth changes one line of the copy as Immich's guide does (it lets Immich's search functions be found), and stops at the first error with nothing half-restored. If it says `ERROR`, the copy and the Immich version differ: check step 1.

   If you opened the USB drive at `/mnt/usb` yourself, close it once the copy is loaded, and before you unplug it: `sudo umount /mnt/usb`. If it says that the drive is busy, type `cd` in each open terminal and try again.
4. Start Immich and check that albums, faces and a few photos open before using it again. **Sign in with the Immich login you had before**, which the copy brought back (everyone in the family signs in with their own login from before, too). The one `account-setup.py show` gives was made for the new, empty Immich and no longer works; the list of app passwords has the old one (recovery menu → **1. Restore something from a backup** → **The list of app passwords**). Then tell setup: restore that list first, and run `sudo bash install.sh`. It says NekoServer couldn't sign in to Immich with its saved login: type `c` at Immich, and it takes the login from the list. It asks this for each app that has its old accounts back. An app that is still starting is left out: its line says so, and setup asks about it when you run it again. Without the restored list, run setup once more, type `c` and type the login.

### Back from Immich 4 to Immich 3

You need this only when Immich 4 was kept and you want Immich 3 back all the same. If the update itself fails, NekoServer goes back by itself.

**Everything added or changed in Immich since the update is lost from Immich**: new albums, names, shares and accounts. Photos uploaded since then stay on the drive as files, but Immich 3 does not show them.

NekoServer stores a copy of the photo database from just before the update for 30 days, on the media drive in `/mnt/nekoserver-media/backups/immich-before-upgrade/`. Its `.sql.json` note names the Immich version that made it.

1. Find the copy and its version, and write both down:

   ```bash
   sudo ls -l /mnt/nekoserver-media/backups/immich-before-upgrade/
   sudo cat /mnt/nekoserver-media/backups/immich-before-upgrade/immich-DATE.sql.json
   ```
2. Stop Immich and move its database and settings aside. Nothing is deleted:

   ```bash
   c=/srv/nekoserver/compose/immich
   sudo docker compose -p neko-immich -f $c/compose.yaml --env-file $c/.env down
   sudo mv /srv/nekoserver/appdata/immich /srv/nekoserver/appdata/immich-4
   sudo mv /srv/nekoserver/compose/immich /srv/nekoserver/compose/immich-4
   ```
3. Set `"immich_version"` in `my-config.json` to the version from step 1, as step 1 of [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive) shows, and run `sudo bash install.sh`. Setup installs Immich 3 with an empty database. Your photo files stay where they are.
4. Load the copy as step 3 of [Rebuild Immich from the USB drive](#rebuild-immich-from-the-usb-drive) shows, with the folder and the name from step 1.
5. Start Immich and check your albums and a few photos. When everything works, you can delete the two `immich-4` folders.

### Computers and phones that sync with Nextcloud

After a drive broke or a restore, Nextcloud on your server has older files than your computers, or none. Setup tells your computers so. At its next sync, each computer uploads the files your server lost. When a file differs, it keeps both copies. A file you had deleted on the server may come back: delete it again. **To be extra careful, do this before you run setup:** pause the sync on each computer (in the Nextcloud app's menu), and copy its Nextcloud folder to another place. Start the sync again when setup is done. **Setup can't protect these:**

- **Files a computer shows but never downloaded** (online-only files). The computer has no copy to upload, so they come only from your backup.
- **Files in the Nextcloud app on an Android phone**, downloaded or kept offline. The app can delete them when the server no longer has them. Copy the ones you need out of the app before you run setup. The photos in the phone's own gallery stay. Only if you told auto upload to move them into the app are they at risk too, and if you told it to delete them after the upload, the phone no longer has them.
- **Files in the Nextcloud app on an iPhone or iPad.** We don't know what the app does with them. Copy the ones you need out of the app too.

### Nextcloud's database

The weekly USB copy first makes a copy of Nextcloud's database (users, shares, calendars, contacts and settings) with `pg_dump`. It is saved on the media drive in `/mnt/nekoserver-media/backups/nextcloud-database/` and on the USB drive in `nextcloud-database/` (the newest 4 in each place). Each copy `nextcloud-<date>.sql` has a `.sql.json` note with the Nextcloud version that made it and its checksum; `NEXTCLOUD-VERSION.txt` names the version of the newest one. The copy is made only while Nextcloud is switched on and the USB backup is set up, and not while an app update or the monthly check is unfinished. If it can't be made, or the newest is more than 8 days old, the weekly USB copy shows as **Incomplete**.

After a new apps drive, setup does this for you when the media drive still holds Nextcloud's files and its backup: see [The apps drive or the media drive broke](#the-apps-drive-or-the-media-drive-broke). To put a database copy back by hand (onto a Nextcloud set up anew, say), on a server where Nextcloud is set up again with the same major version (the first number in the note's version):

1. Find the copy and check it first. Its folder opens only with `sudo` (not in the file manager): on the media drive it is `/mnt/nekoserver-media/backups/nextcloud-database/`; on the USB drive, plugged in, `nextcloud-database` under `/media/` and your user name on a server with a desktop (without one, open the drive as in **Rebuild Immich from the USB drive**, step 1). List the copies, then compare the checksum with the `sha256` in the copy's `.sql.json` note; the two must be the same:

```bash
sudo ls -l /mnt/nekoserver-media/backups/nextcloud-database/
sudo sha256sum /mnt/nekoserver-media/backups/nextcloud-database/nextcloud-DATE.sql
sudo cat /mnt/nekoserver-media/backups/nextcloud-database/nextcloud-DATE.sql.json
```

   For the USB drive's copy use `/media/$USER/*/nextcloud-database/` in place of the media drive's folder.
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

   If you opened the USB drive at `/mnt/usb` yourself, close it once the copy is loaded, and before you unplug it: `sudo umount /mnt/usb`.
5. Tell the computers that sync with Nextcloud to keep their own files ([why](#computers-and-phones-that-sync-with-nextcloud)). Do it in the same terminal, before Nextcloud starts:

   ```bash
   sudo docker compose -p neko-nextcloud -f $c/compose.yaml --env-file $c/.env run --rm -u www-data --entrypoint php nextcloud occ maintenance:data-fingerprint
   ```

6. Start Nextcloud again with `sudo bash install.sh`. The copy brought back the accounts you had before, with their passwords, so it says NekoServer couldn't sign in to Nextcloud with its saved login (the ones made for the new, empty Nextcloud). When you restored the list of app passwords first, type `c` at Nextcloud, and it takes the administrator's login from that list. Without the list, run it once more, type `c` and type the login. Setup then also puts that administrator's name in NekoServer's settings, in place of the one made for the new Nextcloud. Then put your files back (above, **Nextcloud files**) and let Nextcloud find them: `sudo docker exec -u www-data neko-nextcloud-nextcloud-1 php occ files:scan --all`. Links you had shared to files you upload again do not come back, although the copy holds them: a file uploaded again is a new file to Nextcloud. Share those files again.

Nextcloud's own guide (docs.nextcloud.com, "Restoring backup") has the details. Some settings Nextcloud keeps encrypted with its own secret (passwords for external storage, for example) need the old `config.php`. It is in each monthly snapshot (**The list of app passwords** in the recovery menu). This restore was not tried on a real server by NekoServer's tests: try it once before you rely on it.

Changed photo sidecars appear twice on the backup (`name.xmp` and `name.neko-<date>.xmp`); the dated one is a later edit, saved on that date. A hidden note (`.name.xmp.neko-latest`) says which copy matches the file as the backup last saw it, also after an edit was undone. The recovery menu (`sudo bash install.sh --recover`) restores that current version of each file unless you ask for all of them. It checks every restored file against the backup's list of checksums. A file damaged on this backup, or missing from it, is not restored: the rest comes back, and those files are named at the end and in `NOT-RESTORED.txt` in the restore folder, so you can take them from the other backup (photos are on both the media drive and the USB drive; Nextcloud files only on the USB drive). A damaged copy is still saved as it is in the restore's `damaged-as-is` folder (a photo or PDF with a few bad bytes often still opens in part; nothing checked it). Damage a restore finds is also added to the list the menu's **Fix damaged backup copies** (under **Check or repair a drive**) works from (and the dashboard shows), so that option then offers to fix it, as it would after a monthly check. A saved copy you accepted as lost in the repair menu is named as such (with where its damaged copy is stored, in `neko-damaged`) and is not asked about again at each restore. A file it cannot read at all still stops the restore. See STORAGE.md, "How backups are verified".
