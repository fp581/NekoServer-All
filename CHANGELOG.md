# Changelog

## [Unreleased]

Changes merged after the newest tag below go here, one plain line each, until the next tag.

## v2.0.1-rc.2

The second test release of 2.0.1. A rebuilt server now gets its apps, logins, photos and files back in one setup run, with nothing to do by hand beyond answering setup's questions.

- **A rebuilt server gets its apps back in one setup run**: on a new apps drive, setup finds the backups of your old server (on the media drive, from a Family Nest or on the USB backup drive) and asks once whether to bring your apps back as they were. It then puts back the app logins, the download VPN, every app's settings and lists from the same night, your photos, Immich's albums and people, and Nextcloud. It says how far it is while it works, goes on where it stopped after a power cut, and ends by saying what came back and what did not. It never restores anything when nobody is at the terminal.
- **Old apps can take the place of empty ones**: when the Family Nest answered only after setup had started the apps, or you started with empty apps by mistake, setup asks once whether to put the old apps back. What the apps have now is set aside, never deleted.
- **Setup asks less on a rebuilt server**: it takes each app's old login from the encrypted list, and it offers no download sources when Prowlarr came back with its own.
- **A login question can be left for later**: the setup window has a button for it, and in the terminal it is Ctrl+D.
- **Bazarr gets time to start**: setup asks a slow Bazarr again before it says that Bazarr is still starting.
- **The recovery menu is named in its own messages**: when `install.sh --recover` can't start, the message gives back that command, not the one for setup.
- **The download VPN is in the backups now**: the VPN file, its login and its switch travel in the encrypted list of app passwords, which only your backup password opens. Without a backup password they are in no backup, as before.
- **A failing backup drive does not keep the rest away**: when it can't read more than 20 of your photos or files and no other backup has them, setup says so and lets you choose: connect another backup and try again, bring back everything else, or go on without the old app.
- **The log says how long Immich was really away at night**: it counts until Immich answers again, not only until it was started.
- **The dashboard says what an app waits for**: while qBittorrent waits for its VPN file, Immich for its photos or Nextcloud for its files, the alert names that and what to do, instead of telling you to restart the app.
- **The release download holds no test files**: the files that only NekoServer's own tests use are left out of it, the ones of the background program too. The two pictures in README.md and GUIDED-SETUP.md show on your server as well.

## v2.0.1-rc.1

The first release candidate of 2.0.1: small fixes found in 2.0.0's tests and first days. Immich's database is copied every night now, so it pauses Immich for about half a minute each night. The work that lets a rebuilt server bring its apps back by itself follows in the next candidate.

- **The weekly USB copy says that new photos are missing only when they are**: before, its card on the Backups page always said so, also after a good copy. Now it says so after a copy that failed, is overdue or left files out, and not when every file was copied and only a database copy is missing.
- **Removing NekoServer no longer stands still when a drive is missing**: Docker, the program that runs your apps, does not start without its drives. The removal asked it twice all the same and waited a minute each time. Now it sees that Docker can't start, and goes on at once.
- **Restoring app settings from the USB backup drive says that it is working**: before, the terminal showed nothing for a minute or more after you typed the backup password. Now a line says that the copy is being opened and can take a few minutes.
- **The alert about a change to your drives that stopped half way asks for what you can do**: before, it said to choose **Retry** also while that button was grey. Now it tells you to restart your server when the drive needs that, or to connect the missing drive first.
- **An old copy on the Drives page can be deleted without a scan first**: when some of its files differ from yours, the box to tick that you saved what you need now appears at once. The marker files Immich keeps in its own folders no longer count as differences: Immich writes them again at every start.
- **The alert about a drive that is not connected no longer calls apps stopped that still run**: before, it said that the apps using an Extra drive were stopped, also while they ran. Now it names the apps that stopped, and the ones that run but can't reach their files.
- **Setup says what the monthly check keeps, and that the apps are offline meanwhile**: it keeps the newest snapshot of each of the last 3 months, not the newest 3 snapshots. While it works, your apps are offline for 20 minutes or longer. The guides say the same.
- **A full space at a Family Nest gets advice that helps, once**: before, the page also told you to untick your photos or to back up fewer folders. That frees no space, because the earlier backups at the nest keep it. Now it says to ask for a bigger space, and says so in one place on the card.
- **"New data sent" on the Family Nest page is what was really sent**: before, it was the size of the files before they were packed, up to about twice as much. With a restic too old to say what it sent, the page gives no number.
- **The databases of Immich and Nextcloud no longer restart themselves on a very slow drive**: when a check of the database took too long, what was left of it could make the database restart all its processes, and the app lost its connection for a moment. The databases now run under a small helper process that clears such leftovers. Setup starts both databases again once for this change.
- **After a rebuild, setup says why Immich shows no photos yet, and what to do**: this happens when the Family Nest answers only after setup made a new, empty Immich. The photo files come back, but the list of your photos, albums and people is still in the backup. Setup now names the copy that brings them back, as it does for Nextcloud. RECOVERY.md has the steps.
- **After a rebuild, Immich lists your photos up to the night before**: Immich's database, the list of your photos and albums, was copied once a week, so a rebuilt server could miss up to a week of photos in Immich. Now it is copied every night, and the newest 7 copies are kept instead of 4. The copy is made before the Family Nest's nightly backup and before the weekly USB copy, so both take the newest one along. Immich pauses for about half a minute each night for it.
- **No alert at night about apps that NekoServer stopped itself**: the nightly app backup, the monthly check and an app update stop the apps for a while. Before, the dashboard then said that each app stopped, and your phone got a message after three minutes. Now neither does. An app that is still stopped two minutes after the work ended is reported as before, and so is one that stopped for any other reason.

## v2.0.0

The first stable release of 2.0. It is 2.0.0-rc.19 with its version number and three small changes: a long command on setup's finishing page wraps inside its card in a narrow window, the recovery tools run a command only when every argument is plain text (as 1.2.10 does), and some long functions were split into named parts without changing what they do. A server on 1.2 should update to 1.2.10 first, which makes the upgrade safer.

What is new since 1.2, in short (each release candidate's section below has the details):

- **Family Nest**: your server backs up to a family member's NekoServer in another home, privately over Tailscale and encrypted before it leaves. It takes your photos in Immich, your Nextcloud files and what the apps need to come back, with up to four nests, single files to bring back, and a Recovery Kit for the day the server is lost.
- **The family library**: share chosen films, shows and music with relatives, each with their own login.
- **Add apps**: a dashboard page that installs any app or extra you did not choose at setup, connected to the others as setup would do it.
- **Automatic subtitles** for Jellyfin (Bazarr), installed by the upgrade.
- **Linux updates**: security fixes every week, the rest every month, never a new Linux version by itself.
- **Downloads through a VPN** (optional), with a kill switch.
- **An upgrade that goes back by itself** when the new release does not come up, and release channels: stable, or betas after **Join the beta**.
- **A server that holds on a bad day**: a lost drive, a power cut in the middle of a change and a server built again from its backups were tested on real machines, and what they found was fixed over the release candidates.
- **A rebuilt server**: computers that sync with Nextcloud keep their files, and the list of your app passwords comes back from the USB backup drive or a Family Nest.
- **Plain words** everywhere: setup, the dashboard, the alerts and the guides were rewritten for people who are not programmers.
- **Underneath**: the background program is written in Rust, every app runs with the fewest rights it needs, SELinux stays on, and shared folders use SMB3 with signing.

## v2.0.0-rc.19

Two fixes on top of rc.18. The first was found by rebuilding a server from its Family Nest backup alone.

- **Family Nest now has your list of app passwords on every server with a backup password**: before, a server without a USB backup drive never made that list, so a rebuild from the nest alone brought your files back but not the logins of your apps. Setup made it only for the weekly USB copy. Now every setup run makes it, this upgrade too, and your server brings it up to date every night. It stays encrypted with your backup password.
- **The Drives page deletes old copies and set-aside files once you tick that you saved what you need**: before, it refused even with the tick set, because the dashboard did not pass the tick on.

## v2.0.0-rc.18

Four changes on top of rc.17, found by the owner's own check of the remote backup and by the disaster tests.

- **Family Nest backs up your photos and Nextcloud files by itself**: before, a backup held them only when you had typed their folders, and still said "Backup completed". Untick **Photos (Immich)** or **Nextcloud files** on the Family Nest page if you don't want them at the nest, and the page then says that they are not in this backup. The first backup after this upgrade takes longer and needs more space. If your space is too small, the page says what was not saved and what to do.
- **A full space at the nest is said plainly, on your phone too**: the alert is now called "Your backup space at … is full", and the phone says that your space at a Family Nest is full. After a backup that did not fit, the next one sends what your apps need to come back first, so a full space can no longer keep those from being saved.
- **Your computers keep their Nextcloud files also when Nextcloud's installation needed a second try**: the setup run that finishes the installation now tells the computers that sync with it. Before, only the first run did, so a slow drive could leave them untold.
- **Setup says so when your earlier Nextcloud was not brought back**: this happens when the Family Nest answers only after setup made a new, empty Nextcloud. Setup now says that the accounts, calendars, contacts and shares from before are missing, and which copy brings them back. RECOVERY.md has the steps for that copy too.

## v2.0.0-rc.17

Two fixes on top of rc.16, found by a test with Nextcloud's own sync program and by the disaster tests.

- **Bringing Nextcloud back works at the first try on a slow drive**: setup now waits until the new database has really started before it loads the copy. If bringing Nextcloud back fails for another reason, setup tells you to try again first, and names a new, empty Nextcloud last.
- **Your computers keep their Nextcloud files after a restore**: when the media drive is new, or Nextcloud comes back from a backup, setup tells the computers that sync with it. They upload what the server lost instead of deleting their own copies. RECOVERY.md says what to do first, and what this can't protect on phones.

## v2.0.0-rc.16

One fix on top of rc.15, found by the checks that ran after rc.15 was published.

- **A busy app no longer makes setup ask for a login that is right**: Navidrome takes only a few sign-ins in a short time, so an upgrade could end with "not set up yet" for its music account. Setup now waits and tries again. If the app is still busy, setup says so and keeps the saved login. The weekly update no longer undoes an app's update for this reason either.

## v2.0.0-rc.15

The fixes from the disaster tests of rc.14: a rebuild from a Family Nest onto new drives brings back the photos and Nextcloud's files, setup asks about that restore again when only the system drive survived, a kept media drive that is nearly full no longer stops a rebuild, a drive that was pulled out is no longer called connected, and a power cut no longer leaves a change to your drives stuck or the server without name lookup.

- **The Family Nest guide starts with a short guide for both homes**: what the home that stores the backups does, one message to send, and what the home that backs up does. The details follow below it.
- **Your apps come back after a power cut during a move, also when your server cannot reach the package sources**: finishing the move no longer refreshes the package lists when there is nothing to install, and any refresh during setup stops after 20 minutes and goes on with the lists from before.
- **The Drives page says when your server is finishing a change by itself**: after a restart it shows "Finishing now" instead of offering a Retry that was refused.
- **The advice after a Retry that failed can be followed**: it no longer sends you to "Scan for drives", which is off while a change waits to be finished. It says when to restart your server instead.
- **The recovery menu dates your last backup correctly** when that backup found nothing new to save. It used to show the date of an earlier one.
- **A rebuild goes on when the media drive you kept is nearly full**: setup no longer refuses it for having less than the 50 GB free a new media drive needs. It says how much room is left instead.
- **Setup offers the Family Nest restore again when the apps drive is new**, also when Linux and the settings file survived: before, its review said that it would ask, and then it started the apps empty without asking. The review now lists this question only when setup really asks it.
- **The alert about backups from before a drive change has its own guide**: how to check that nothing is missing, how to restore from these backups and how to delete them. Before, it opened a general guide about missing drives.
- **The Family Nest and Backup cards pages lead to Add apps when they are switched off**, with a button. They name setup only when Add apps cannot add them.
- **The VPN card on the Apps page fits a phone**: its fields for the file and the login are no longer cut off.
- **The monthly check's card on the Backups page says "Last completed run"**, not "Last completed backup": that check copies no photos or files.
- **The Family Nest page links the short guide at the top.**
- **The Family Nest page says where your restored files are**: inside the folder you chose, each file is under its full old path.
- **The Family Nest page says when a changed upload limit applies**: from the next backup. It adds that a lower limit is easier on a small or old computer that stores your backups.
- **The Family Nest page no longer asks you to switch off key expiry when it is off already.** It says that it is off.
- **A new space for a family member starts at 100 GB**, or at half of the free room when that is less. Before, it could take all the room there was. The page says that you can make a space bigger later, but not smaller.
- **The Family Nest page says "Your unlock has run out" only when you had unlocked it.** Otherwise it asks for your PIN.
- **Setup says that Immich waits for its photos after a new media drive.** Before, it said that Immich's account was not set up yet, although the account was there.
- **Bazarr no longer reports a problem about its allowed host names**: when setup first connects Bazarr, it tells it the names its page is opened under. If you open Bazarr under a name of your own, SUBTITLES.md says where to add it.
- **On a server without a desktop, setup gives the right reason for making no shortcuts.** Before, it spoke of a TV.
- **A monthly snapshot you restored from counts as restored**: the recovery menu marks the ones from before a drive change, and the note about old backups goes away after the restore. RECOVERY.md says that a database copy you restore by hand does not count.
- **RECOVERY.md says when to close the USB backup drive** if you opened it by hand on a server without a desktop.
- **The Family Nest guide says when the first backup starts**: by itself, also before you choose folders or save the Recovery Kit. It also says which account to use when Tailscale refuses the invite.
- **The setup guide says that Arch may need a restart**, also when you run setup only to add an extra.
- **A rebuild from a Family Nest brings your photos and Nextcloud's files back onto a new drive**: setup left them out and said that your server didn't have their drive, although the drive was connected. If a folder is still left out, it stays in the list of folders to back up, and setup no longer says both that your backups wait and that they go on.
- **A short wait is said in seconds**: an app that does not answer before an update is reported "not ready after 30 seconds", not "after 0 minutes".
- **The daily check's log no longer calls a beta the newest stable release**: it names the release your server runs, and says that your channel has no newer one.
- **App updates that could not start at night say which hours they need**, and no longer guess that the night ended while other tasks ran.
- **The note about old backups is true for Immich's database copies**: they stay until you delete them, also after you restored one by hand.
- **A backup is no longer called overdue while a change to your drives stops its schedule**: the Backups page says that the schedule is paused until the change is finished. A schedule that is off is called off, not overdue.
- **The Alerts page no longer says "choose Retry" while your server works on a change to your drives**: while it finishes one by itself, the alert says so.
- **The Drives page and Server health show the same free space for the system drive**: the small partitions your computer starts from no longer count.
- **A drive pulled out during a change is no longer shown as connected**: the Drives page and the alert say that it is not connected, or that your server needs a restart when you have connected it again.
- **Your server can look up names on the internet again after a power cut**: Tailscale could leave it without a name server, so setup hung and updates failed. NekoServer now puts the original settings back before Tailscale starts. RECOVERY.md has the repair by hand for older releases.
- **Setup says so when it keeps the logins you already have**: when you install Linux again and keep the apps drive, the accounts page no longer calls the new logins "Created". Once the drive is open, setup names the apps whose saved logins stay in use.
- **Setup lists the apps' Tailscale addresses only when your server is signed in to Tailscale.** After installing Linux again, its end showed the addresses from before. It now says how to sign in, and the finishing page leaves these addresses out too.
- **RECOVERY.md gives the commands to save your settings file before you replace Linux, and to put it back**: only the administrator can open that file, so copying it needs `sudo`.
- **Setup asks for the backup password only once**, also when it stops part way, as it does at Docker after you install Linux again.
- **After a rebuild, setup offers an app's old login in the same run**, when you restored the list of app passwords before it. Before, it took two or three runs. Only an app that is still starting needs another run, and its line says so.
- **RECOVERY.md's steps for setting the Immich version work on a new Linux**: they say where the settings file comes from, when to stop setup so it stays, and give the commands. They also say that the version must be set before setup installs Immich.
- **Setup says when the music backup is off although there are music backups from before**, as after installing Linux again without the old settings file. RECOVERY.md names the backups to check after such a rebuild, and how to keep your old choices.
- **The Backups page and the guides say that folders you made yourself on a drive are not backed up**, for example one on the media drive, and what to do to have them backed up.
- **RECOVERY.md says how to clear lost songs from Navidrome's lists** after a new media drive, as it did for Jellyfin's films.
- **APP-BACKUPS.md says what to do when an app does not start again with "file exists"** after you put its settings back: restart the server.
- **A restore from a Family Nest shows how far it is**: the Family Nest page shows how much is restored, for example "2.1 GB of 6.1 GB restored (34%).", and setup says the percentage while it waits. Before, both said only that the restore was running.
- **An app that is not ready before an update gets advice that helps**: the message says that no app was changed and to look at that app. It no longer names a setting that does not change this 30-second wait.
- **The phone message about a backup covers a schedule that is off**: before, it spoke only of a run that did not complete or is overdue.
- **After a rebuild, setup installs the Immich version your newest database copy was made with**, from the media drive, the USB backup drive or a Family Nest restore, and says so. You no longer have to set it in the settings file; a version you set there yourself is still used.
- **Setup no longer fails to add the TV Shows library while Jellyfin looks through many films**, as could happen on a computer with 4 processor cores. It now adds Movies and TV Shows first and then has Jellyfin look through both. The same goes for libraries of your own folders.
- **When a restore from a Family Nest left folders out, setup asks about it again**: connect their drive or make room, run setup again and choose Restore from Family Nest, and they go back to their original places. Before, the Family Nest page said to do this, but setup did not ask. It stops asking once every folder is back, or when you choose to continue without restoring.
- **The Family Nest page says at once when a restore has ended.** Before, it could say "A restore is running" for up to 10 minutes more.
- **RECOVERY.md says what to do in Tailscale before you sign in a new Linux on the same PC**: remove the old machine first, so your server keeps its name and the apps' addresses on your phones stay the same.

## v2.0.0-rc.14

Every text a person sees is rewritten in plain, exact English, subtitles arrive by themselves, and the faults found on a slow computer, on a real second network and by the owner's outside review of rc.13 are fixed. Upgrading changes no file of yours. Many buttons and pages have new names; the guides use the new ones.

### New: automatic subtitles

- **Bazarr finds subtitles for your films and shows by itself**, in your server's language and English (Hebrew and English on a server in Israel). It comes with Sonarr and Radarr on servers that have Jellyfin, on new installs and on upgrades, with no question asked. See SUBTITLES.md.
- The languages can be changed with "languages" under "subtitles" in the settings file.
- If you added a subtitle plugin to Jellyfin, setup switches off its downloads for the Movies and TV Shows libraries, which Bazarr looks after. An upgrade from the dashboard leaves them on; that does no harm, because each looks only for a subtitle that is missing. Your own folders are left as they are.
- When an upgrade fails and the server goes back to the release it had, Bazarr is stopped with it.

### Every text rewritten

- Setup, the dashboard, alerts, phone notifications, the recovery menu, upgrades, removal and the guides say what happened, how it affects you and what to do next, in the same words everywhere.
- One name for each thing: **Alerts** (was Needs attention), **Apps** (was Your apps), **App updates**, **NekoServer upgrade** and **Linux updates** (was System updates), **media drive**, **apps drive**, **USB backup drive**, **weekly USB copy**, **Server settings backup**, **Outage warnings**.
- Buttons say what they do: **Scan for drives**, **Refresh backups**, **Save schedule**, **Delete old copy**, **Continue without sources**. "Skip for now" is gone.
- Statements NekoServer could not keep are gone or corrected, such as "Nothing was lost" after a failed upgrade and "Your files are never deleted" for media folders.
- Alerts no longer guess a cause that was not detected, such as a power cut or an internet problem.
- A failed monthly check no longer says that a previous version could not be put back; that check installs nothing.

### The dashboard shows what is true

- **Each backup has one name** in setup, on its finishing page, in the server check, on the dashboard and in phone alerts: Immich database backup, Photo copy to the media drive, Nightly app backup, Server settings backup, Weekly USB copy, Music backup. The finishing page no longer calls the Immich database backup "Weekly photo copy to the media drive".
- A failed backup is never hidden behind a running one: "1 backup failed · 1 running". Home and the Backups page always give the same answer.
- The Backups page gives three separate answers: **Latest backup**, **File check** and **Restore test**. With two or more Family Nests, each nest counts by its own last restore, and the nests that did not work or are not tested yet are named.
- The Backups page no longer shows the music backup as off while it copies music from an Extra drive or from a folder you chose to back up.
- The Backups page's weekly USB copy card says that photos and files added since the last good backup are not on the USB backup drive yet.
- A different drive in a drive's place is "Different drive detected", and a drive that does not answer is "Drive not responding"; neither is called "not connected" any more.
- Alert counts are exact and the same everywhere. Free space is shown for a named drive.
- A wrong PIN's waiting time stands on the right sentence.
- A long label on the Backups page wraps inside its tile or card. Before, it could be hidden behind the next tile, or push the page wider than a phone's screen.
- An alert's Open button always brings its card into view, also on a page you visited before.
- On the Processes page, the refresh every five seconds no longer moves the keyboard focus to another program with the same name.
- On the Apps page with Favourites on, a search that matches none of your favourites says so, instead of "No favourites yet".

### Your server's address on your home network

- **After your server gets another address on your home network (a new router, another Wi-Fi, or a power cut after which the router hands out new addresses), NekoServer keeps trying until the apps' home addresses work again**: after one hour, then two, then every four, and at once after a restart or an upgrade. Before, one failed try was the last, and the home addresses stayed off until someone ran setup by hand.
- While that lasts, one alert says that the address changed, that the home addresses do not work yet, when the next try is and how to do it now. The Tailscale addresses keep working.
- The log of the task that follows a new address says that some apps may restart briefly while setup runs, instead of that they keep running.
- One app that is not ready no longer takes away the other apps' home and Tailscale addresses: each app gets its address when it is ready.

### Slow and busy computers

- A slow answer from Docker or an app is no longer reported as a failure. Setup, the server check, the hourly app check and the dashboard wait longer before they say "not running", "not responding" or "An app failed its check".
- Setup no longer leaves Sonarr stopping and starting without end after it saves Sonarr's login: it restarts the app's container instead of asking the app to restart itself. Radarr, Lidarr and Prowlarr are restarted the same way.
- **The nightly app backup and the monthly check no longer fail because an app started very slowly.** Most media apps cannot be stopped cleanly after a start of more than about five minutes, for example after a power cut on a slow computer. NekoServer now starts such an app once more, stops it cleanly and carries on. Nothing is ever copied from an app that did not stop cleanly.
- The nightly app backup is no longer thrown away because one of NekoServer's own jobs ran for the first time while the copy was made (Python then writes its compiled files into the release folder).
- The media apps are stopped side by side for these backups, so they are away for a shorter time.
- When the nightly app backup fails, the alert names the part that failed, tells "ended by force" from "ran out of memory", and says whether the apps are running again.
- The dashboard and setup no longer make Docker add up the size of every app's files each time they ask how the apps are. On a busy computer that took about 19 seconds, and the dashboard then showed "Docker is not answering" while everything was running.
- Byparr's health check no longer opens a browser every 30 seconds.
- The server check no longer reports two working jobs as "Action required".
- The battery alert tells a charger that is unplugged from one that is too weak for the server.
- GitHub's limit on requests is said as that, with the time it ends, and no longer as a possible internet problem.
- A fan that NekoServer can read but not control no longer brings advice about drivers.
- A command that did not finish in time gets the advice for a cut-off download only when it was downloading. Any other gets advice that fits: the server was busy or short of memory.
- An app on this server that does not answer yet no longer gets the advice for a cut-off download. Setup names the app and says to wait until it opens, or to see the alert about it, and then to run setup again.

### Drives and backups

- **A drive has the same size everywhere, the one printed on its box.** A 2 TB drive no longer reads "1.8 TB" in setup and the recovery menu. The smallest drives setup accepts are the same as before, now named in those sizes: 23 GB for the apps, 58 GB for media, 18 GB for the USB backup drive.
- **With an SSD and a hard disk, setup recommends the SSD for the apps whatever the sizes.** Before, an SSD as big as the hard disk or bigger got the media, and the apps ran from the hard disk.
- **A disk that changed since the page showed it is never erased.** The server looks again first.
- An erase that was refused after it had begun no longer says that nothing was erased.
- When several drives are missing, setup asks about all of them before it gives any of them up, and puts your earlier settings back when a later choice fails.
- Setup recommends a drive inside the server before a USB drive for media and apps.
- After Nextcloud is brought back from its backup, setup asks for the login it had then, and offers the one from a restored list of app passwords first. It no longer advises making an account that the restored Nextcloud does not know.
- **A server rebuilt after everything was lost passes its monthly check again.** The new setup had made up a Nextcloud administrator that the restored Nextcloud does not have, so every monthly check stopped before its snapshot and the Linux updates, and blamed the drive. NekoServer now tests Nextcloud with an administrator it really has, and setup puts the real name in its settings. Servers already in this state are put right without running setup.
- When Nextcloud's test fails, the reason given is the one that was found.
- Backup cards: after a check found damage, the card's inventory was refused and written again on every run. It is read again, and older ones are put right.
- A Nextcloud user whose name has many non-English letters no longer makes card records nothing can read.

### After a drive was replaced

- **A backup result counts only for the drive in use now.** After the media drive was replaced by a new one, the Backups page went on showing "Passed" and "All files match" for the backups and the file check of the old drive. It now says that there is no backup on this drive yet and when the last one was made on the drive before, and a file check counts only for the copy it read.
- One alert says that the drive was replaced, that the backups and files of the old drive are not on the new one, and how to restore.
- **After you replace the media drive, the photo copy's file check says "Not checked yet" until a full check has run on the new drive.** A full check now records which drive it read.
- A restore test you made on the old drive no longer counts as passed for the new one. Test again once the new drive has its first backup.
- **Backups made by 2.0.0-rc.12 or earlier are kept after you replace the apps drive or install Linux again**, as the recovery guide says. The ready-built program that releases carry could not tell how old a drive's files are, so the normal clean-up could delete those backups. The automatic tests now also run on that build.
- A missing apps or media drive is named on the Drives page, and its alert comes before the alerts for what stopped with it.
- The Drives page works while the media drive is missing: the program behind it no longer waits for that drive.
- Setup says what is true after a drive was replaced by a new one: its review no longer says that your files stay as they are, and its last page no longer says that Immich is still starting or that the first backups are made.
- The recovery menu does not offer an empty photo backup.

### Removing NekoServer

- **The removal no longer says "Removal complete." when a drive with files you chose to delete was not connected.** It names the drive, says that NekoServer's files are still on it, and says what to do: connect it and run the removal again, or erase it before you give it away. The plan says so too, instead of "nothing of this is on this server".
- The end names the folders the recovery menu made, such as the restored list of app passwords in /root, so you can delete them when you no longer need them.

### New: fans of Intel Macs

- The Fans & lights page can now set the fans of Intel MacBooks and Macs, between the lowest and highest speed the Mac allows, shown in percent and RPM. "Mac's own control" leaves the fan to the Mac, which also takes it back whenever NekoServer stops.
- When mbpfan or macfanctld controls a Mac's fan, its card says so. "Let NekoServer control this fan" (with the PIN) stops that program and keeps it from starting; it is put back as it was when you choose "Mac's own control" for every fan again, or remove NekoServer.
- NekoServer never sets a fan nobody chose a setting for, on a Mac or any other computer.

### Setup and upgrades

- **If an upgrade to this release fails, the release before comes back with all your logins.** The automatic tests now make an upgrade from 1.2.10 and one from 2.0.0-rc.13 fail near the end, and check that each comes back.
- **An upgrade no longer fails because a nightly backup had been cut off before it.** Setup waited 5 or 20 minutes for a job that was itself waiting for the upgrade.
- After a failed upgrade, the message gives a command you can paste as it is. The alert goes away as soon as setup has put things right, not at the next restart.
- Setup waits for a busy Jellyfin to finish adding its libraries, and asks again when GitHub does not give a plugin's list. Streaming could be left not set up before.
- After an upgrade, setup says that an app this release adds is new, no longer that it "was set up before, but is not running now".
- On a Linux without OpenRGB, the Fans & lights page says so, no longer that lighting is switched off in setup.
- When Linux needs a restart, setup says so plainly, and that its own installs can be the reason.
- An upgrade refused until setup runs in a terminal (new Arch packages) is no longer tried again every night.
- Setup's finishing page: an answer you give to a test shows at once and stays when you reload the page. Test later no longer hides a test that did not work, and Restore test shows as done only when every restore test worked.
- Setup's finishing page, seen on another computer through the SSH tunnel, no longer links to 127.0.0.1 addresses that would open that computer: it gives the Tailscale address where there is one, else the extra ssh -L command to run. It says to type the Show login command in a terminal on your server.
- When an app's home or Tailscale address, or the app menu at home, does not answer in setup's last checks, the finishing page lists it as still to do and no longer says the installation is complete.
- Setup, the recovery menu and the setup window no longer depend on the English words of their own messages, so a reworded text can never change what NekoServer does. New tests hold this.

### Ready for translation

- Whole sentences with plural forms, a layout that also works from right to left, and commands that stay left to right. No other language yet.
- WRITING.md and WRITING-GLOSSARY.md say how NekoServer's texts are written.

## v2.0.0-rc.13

Fixes for what an outside review, two audits, review rounds and the soak test found after rc.12. No new features. What changes for an owner: the backups made before a drive change (a new apps drive, or Linux installed again) are kept until you restore from them or let them go; Family Nest always includes what the apps need to come back, and holds a rebuilt server's backups until the ones from before are restored; and several dashboard buttons say more clearly what they do.

After upgrading, the next setup run recreates the app containers once (a setting's spelling changed).

### Found by an outside review of rc.12
- **A drive move that is undone takes away only what the move itself put at the new place.** Anything else found there (a file someone saved while the copy ran, a folder with the same name as one of the kind's) is left where it is and named in the result, also after a power cut.
- **What a move put at the new place is taken back only while it is exactly as the move put it there.** A folder someone wrote a file into before the undo, or a file of the move's that was replaced, stays where it is and is named; the new copy is deleted only when it holds nothing but the move's own files, and is otherwise kept and named. The result no longer says "Nothing was changed" when something of the move's is left.
- **An undo or a finish that the power cut off and the next start does again never takes or deletes more the second time.** Once the new copy has been taken back, an undo done again only finishes deleting it; once what the apps wrote at the new place has been copied back, or the old folders have started to be retired, that copy is not made again over a folder that has been emptied meanwhile.
- **A drive move finished after a power cut past its switch never deletes at the new place.** The apps, a phone or a shared folder may have written there since the switch, and that stays. What was written at the old place after the last copy is added at the new place without replacing anything newer there, and the result names it; a file it does replace is moved into a folder of kept files at the top of that drive (one folder for each pass, never inside a library folder), which the Drives page lists. What the old place still has exactly as it was copied is not copied again, so a file deleted at the new place since does not come back. When the new drive is full or a file cannot be copied, what was not added stays on the old drive in the old copy, the result says where, and the finish ends all the same with the apps started: no later start stops them again for that move.
- **Move back goes only into an old copy that holds exactly what its move left there.** Move back brings the old copy up to date, following what was changed and deleted since, so it is offered only while NekoServer's record shows everything in the old copy as its move left it. For any other old copy (one a drive brought back after your files were moved back from it while it was away, one something was saved into, one an earlier release made, or one a stopped Move back had started to bring up to date) the Drives page says why Move back is not offered and offers the ordinary move to that drive instead, which copies into a new folder there and changes nothing in the old copy; the old copy says what it may hold before it is deleted. Bringing two such copies together is not part of this release.
- **A move undone while its new drive is unplugged no longer says "Nothing was changed".** What the apps wrote on that drive after the switch stays there, and the result says so; when the drive is connected again, that is copied back to your files without deleting anything, and the rest of what the move put there becomes an old copy you can delete, so the drive can be moved to again.
- **"Finish without that drive" (until now "Give it up") is refused while a mirror's new drive is being copied onto**: giving up would stop nothing, and the run that follows the copy could then remove the journal of a move started meanwhile. That run now removes only its own journal and writes its result only when no other job is at work. A drive job whose record is incomplete is no longer tried again with the same error at every start: the apps it stopped are started, and the result says where the settings put your files.
- **A move undone after its switch (setup could not use the new place) loses nothing written meanwhile.** What is at the new place is added to the old place without deleting anything there (a file it replaces goes into a folder of kept files at the top of that drive), and the new copy is deleted only when every file in it is at the old place too; otherwise it is kept, named, and listed on the Drives page. When the old place is full, what could not be copied back stays in that kept copy and the apps go back to the old place all the same. After a power cut, this is done before the shared folders start as well as before the apps, so nothing can be saved at the new place first.
- Words that say what is true after a drive job stops: a move back undone after it began copying into the old copy says that the old copy was partly brought up to date instead of "Nothing was changed"; a move refused because a folder on the new drive already holds files names what is in it, any new copy an earlier move kept on that drive, and what to do; a move back from a lost drive that an rc.12 power cut stopped in its switch names what it left and that Move to… can still copy your files to that drive; and a whole-drive move (`migrate.py`) refused after a power cut stopped its copy says that its record shows exactly that, how to check the drive, and when it is safe to empty it.
- **A file or folder name is never read as a pattern by the copy.** The copies that must not delete anything gave every name to rsync as an option, and refused any name with a space, a bracket, an apostrophe or an accent (nearly every film, show and album), which left a finish after a power cut with the apps stopped at every start. Names now go to rsync in a list it reads as data; every command the drive jobs can make has been run with the real rsync and names with spaces, brackets, quotes, accents, a leading dash, a backslash, a star, a question mark, a line break and 250 bytes, and with ten thousand names.
- **A full drive is said as a full drive** in every drive job: which drive, how much the step needed, and what is free, with what to do; the apps keep running.
- **What a drive job keeps aside is listed on the Drives page**, under Set-aside files, with what it is, its size and its folder, and can be deleted there after the words shown, a tick and the PIN, only while it is exactly what was kept. This includes a new copy an undo could not delete and the entries of its own it left because they changed.
- **A finish that fails never leaves the apps stopped**: the apps it stopped are started again on the place the settings name, Try again says "Finishing the job stopped" (not "at the start"), and "Finish without that drive" is advised only while a drive of the job is away (it is refused otherwise).
- A move cut off in its switch by rc.12 is now undone fully at the start, so the drive can be moved to again; when its new copy cannot be shown to be the move's own, it is kept and named instead of deleted.
- The result of an undone move names at most twenty of the things it left and says how many more, so the Drives page always shows how the job ended.
- An old copy given back by an undone move back with files the apps wrote since says so on the Drives page.
- **An old copy can no longer be deleted while the drive with your files now is not connected** (or they cannot be read): it may be the only copy you can reach. The Drives page does not offer the button then and says why.
- **Family Nest brings a file back only from the restore point shown:** choosing another restore point no longer leaves the first one's folder list, and its Bring back buttons, on the page.
- The window before Move back no longer promises to copy over what changed since when the drive your files are on now is not connected; it says the old copy is used as it is.
- Move back now gives the same warning, and needs the same tick, as a move when it would put your photos or music on the same drive as their backup.
- A backup whose schedule is off is one alert on Home, not two.
- **A restore test that worked once and failed later now shows as failed** on setup's finishing page: of the answer recorded in the acceptance checklist and the one given on the page, the newer counts, and a failure counts when it is not known which came first. The same goes for the tests you try in the apps.
- **Setup no longer says "Ready" when Docker stops answering during its last checks**: the apps are then still opened at their addresses, one that does not answer (Jellyfin, say) needs fixing, and the page says that setup could not check the apps and should be run again.
- **A server without a USB backup drive yet is ready**: the optional drive was listed twice on the finishing page, once as an optional extra and once as a backup still needed, which made setup look unfinished. It is now listed once, as optional. A backup step that failed is likewise listed once.
- **Setup no longer offers a Nextcloud restore test on a server without Nextcloud**: the finishing page offered it whenever the USB backup was set up.
- **A part beside the apps (Tailscale, the backup service, Ollama) whose update failed and whose previous version also failed is now really put back by the next check, as the night's report promised.** All the parts shared one note of "put this part's previous version back": the next part's update that night, or the daily check's download, wrote over it and removed it. Each part now has its own note.
- **A new major version that waits for your approval no longer stops an app's ordinary updates.** The daily check kept only the newest version that had settled, whatever its major: once a new major had settled, the older version of the major the app runs, which the update night would install, was dropped, and the app got no update until you approved the major. The check now keeps the version the update night would install, and the newest major for you to choose.

### Found by a fourth review of the drive changes
- **An undo compares files by their contents before it deletes the new copy.** A file changed at the new place that kept its size and time (a tag editor that keeps the date) was taken for the same file, skipped when what the apps wrote was copied back, and deleted with the new copy. Copies that must not lose anything now compare contents.
- **Every old copy of a kind has its own row and Delete button** on the Drives page, not only the newest.
- **An old copy that may hold the only copy of a file is flagged by the server**, whatever made it so (a file added by hand, a file a finish could not copy, a version kept because the new place had a newer one, files a drive brought back, a Move back that stopped). Deleting it needs the tick that you saved what you need, and the server checks that tick. A delete names the old copy by an id that changes with what it holds, so a page drawn earlier can not delete it after it changed.
- **Deleting an old copy never touches a folder of yours** that already has the name NekoServer deletes through, and a drive that went read-only now ends the delete with "Nothing was deleted" instead of leaving the Drives page waiting. Moving the old copy aside happens before the point of no return.
- **Nothing NekoServer leaves on a drive goes unlisted.** Old folders it could not move aside (a read-only drive) are listed under Set-aside files and moved aside at the next change or start; files an app saved on a drive after the files were moved off it are listed; a left-behind folder NekoServer named is listed. Old folders are moved aside whole, so what an app wrote in them while their drive was away goes into the old copy with the rest.
- **Look again and Try again do the tidying up that waited for a drive** that is connected again.
- **A change that fails the same way every time has a way out with every drive connected.** After a Try again could not finish it, Cancel this change is offered; Try again and the start always leave a result, also when they stop.
- **The words say what happened.** "Nothing was changed" is said only when nothing on your drives changed: an undo that copied back what the apps saved says so, a Move back that setup refused says the old copy was brought up to date, and a failed copy back is no longer hidden behind a later setup error. A Move back whose old copy can not be renamed no longer says the old copy may have changed. A file a finish skipped because the new place had a newer version is no longer said to be added. Finishing without a drive says when the drive your files are on now is not connected.
- **Move back checks the old copy again once it has renamed it**, so a file put into it a moment before is never copied over.
- The Drives page's results, refusals and advice are rewritten in plain words, with the dashboard's button names.

### Found by a fifth review of the drive changes
- **The Drives page never offers to delete NekoServer's own folders.** The apps drive's backups folder (Immich database copies, monthly runs, an update's way back) was listed under Set-aside files with a Delete button. Only what NekoServer recorded can now be deleted; what it merely finds is shown as information, and never the backups, its own folders, your Media folders, a drive a change is working on, or anything on a server with one drive.
- **A change no longer reads your whole library to prove two copies the same.** An undo after setup refused the new place copies back only what the apps wrote, with the quick check, and keeps the new copy as a listed copy instead of deleting it. Move back sets aside everything its last pass replaces or deletes in the old copy. Contents are compared only when you delete a copy without the tick, while your apps keep running; nothing content-heavy runs at the start.
- **Every action leaves a result**, also Cancel this change when undoing keeps failing on a drive that went read-only. System errors are said in plain words naming the drive, with the raw text once at the end, and services by their app names.
- **Cancel this change after a power cut before setup moves nothing aside** while the apps still use the old folders, and says where the newest files are. An old copy renamed when the power went off gets its own name back once its drive is connected again. The waiting tidying writes the old copy's record, so Move back is offered for it. Look again says when it did tidying up; an empty folder NekoServer left is removed.


### Found by a sixth review of the drive changes
- **Delete the old copy without the tick now checks everything it would delete.** It compared only the folders of that kind, then deleted the whole folder: a file someone put at the old copy's top, in another folder in it, or in the music's downloads folder inside it, was deleted unchecked. Now anything outside the kind's folders stops the delete, and the Drives page asks for the tick for such an old copy from the start. A comparison that did not finish, or a folder of your files now that is missing or empty, never counts as "everything is there".
- **A copy kept by an undo that found something not its own in it needs the tick**, and its row no longer promises a check. A kept copy whose check found files only in it now shows the tick, so it can be deleted once you have looked.
- **A file saved into a copy while NekoServer compares it is never deleted.** The copy is checked again after it is moved aside; if it changed, it gets its name back and nothing is deleted.
- **A delete never goes into another drive connected inside the folder it deletes.** It is refused before anything changes, and names the folder to disconnect. A delete the start finds in that state gives the folder its name back and says so, instead of failing at every start.
- **Move back is not offered while the folder it would put your files in holds files**, and is refused before it copies anything or stops an app. The words after a stopped Move back no longer mention set-aside files that were never made, and name the drive instead of "the new place".
- Words: a change finished by Try again says so; a disk error on NekoServer's own notes names the system drive; one file is "1 file"; a Move back that set files aside says where and points to Set-aside files.

### Last fixes before the release candidate
- **The guides now agree with each other and with what NekoServer does.** Setup never erases a drive, and the Drives page erases one only when you press Erase and prepare and confirm; for more room the guides point to the Drives page's Move to…, and to `migrate.py` only for putting a whole drive in place of another. The weekly USB copy is described the same everywhere (photos, Nextcloud's files, the database copies, the password lists and the apps' settings), Nextcloud's nightly backup is in the storage table, and the power-cut words on the Drives page say what runs before the apps start and what runs just after.
- **RECOVERY.md has one numbered path for the day everything is lost except the USB drive**, in the order that works: new drives, setup once, your old settings from the USB drive, Immich's version, setup again, then the restores.
- Rebuilding Immich now warns not to use the new, empty Immich before the saved database is loaded, and the copy command the recovery menu prints (`cp -a -n`) never overwrites a file already in the library.
- "I deleted photos" now says that your backup cards and a Family Nest may hold a photo newer than the last weekly backup.
- **The NekoServer Dashboard entry on the server's desktop opens in Firefox when Firefox is installed**, the browser setup signs in to the apps, so an app opened from the dashboard no longer asks for its login when a Chromium-family browser is installed too.
- **A task that starts while setup puts another build of the same version on the apps drive no longer fails with a missing file** (seen once in the soak test: "shared.json not found"). The new copy is now filled in a folder of its own and takes the old one's place in one step.

### Found in the soak test
- The Updates page now uses the settle days you chose for its "installs from" dates, and shows when NekoServer upgrades by itself are switched off: setup now gives the dashboard both settings.
- **The monthly check no longer fails on a slow or busy media drive while it saves the apps' images.** Saving them (8.2 GB in the soak test, at 3.8 MB a second) had the same 30 minutes as every Docker command, while the file archives beside them had 6 hours. Saving the images, and loading them again when an update is undone, now get time for their size, between 30 minutes and 6 hours.
- **A program NekoServer stops now says why**: that it took longer than its time limit (and how long that was), or that it printed more than NekoServer reads, instead of "Command timeout or oversized output". When the monthly check stops this way, the dashboard says at which step, that the apps were started again unchanged, and that nothing needs doing unless it happens again.
- **A monthly check that fails before its snapshot is complete no longer leaves it on the media drive for weeks.** Nothing can be restored from such a folder (7.4 GB in the soak test, with the half-written image file Docker left); it is now removed once the apps run again. Only the run's own folder is removed.
- **A monthly check you start yourself after a failed one no longer runs a second time the next night.** The next night's try that the failure had arranged stayed switched on after the check passed; it is now switched off.
- **The hourly favourite shows job no longer fails while a backup or the monthly check has Jellyfin stopped.** It now skips quietly then, as the streaming sync does, and looks again the next hour; when Jellyfin is truly not answering, it still fails.
- Docker no longer warns at every start of an app that a security option is written the old way: NekoServer now writes `no-new-privileges=true` (apps set up by earlier releases are still accepted as they are).

### Found by two audits of rc.12
- **A drive move started again never deletes files you put on the new drive.** A move that stopped (a backup was at work, say) could take a new drive you had since emptied and filled with your own files for its own earlier copy, and its last pass would delete them. It now goes on with an earlier copy only when the drive holds exactly what that move left there; otherwise it says what is on the drive and refuses. Each drive keeps its own note of such a copy, and a Drives page move never copies into a folder that has its new copy's name already.
- **Move back to an old copy on the drive your files are on now is refused before anything is done.** It used to stop every app and fail; for films and shows the apps stayed stopped until a restart, the old copy was left under a name the page no longer showed, and the page said nothing was changed. Whenever a move or a move back stops and putting things back fails, the apps are now started again, the page says what happened, and Try again finishes putting things back.
- **"Stop using this drive" on a drive that is not connected now treats an old copy on it as the connected drive does.** It used to forget the old copy without a word; now the page says the old copy is on it and asks for a tick that NekoServer forgets it. Work that waited for that drive to come back is dropped when it is given up, so a new disk that later gets the same name never receives it.
- **The nightly backups and the weekly USB copy no longer wait for a Btrfs mirror's rebuild.** Adding the replacement drive kept them waiting, and then put off, for the hours of the copy, exactly while the pool had no second copy, and nothing said so. Upgrades, Update now and other Drives page changes still wait for the rebuild.
- **A disk that could replace a mirror's lost drive is no longer made an Extra drive without a word.** Erase and prepare on it now points to the mirror's card first, and goes on only with your tick. A move onto or off a mirror that has lost a drive, or is being rebuilt, says it makes the rebuild slower.
- **Try again on an app no longer says "is added" while the step its own add left failing still fails.** Adding another app in between (whose add was not blamed for that failure) made the Try again treat the failure as one that was there before it.
- **When films and shows both switch to their extra room in the same run, the Media folders page says how each ended.** A films switch that was not finished (Radarr not told) was written over by the shows' "done", so you were never told.
- **Setup no longer says "Ready" when its last checks of the apps could not run at all.** It then judged by the setup steps alone. Now it says "not finished yet", in the terminal and the window, and to run setup again in a few minutes.
- An upgrade that puts the older release back no longer removes a service file that something other than NekoServer wrote under a nekoserver- name while the upgrade ran; it keeps it and says so.
- Setup's check that a shared folder on a NAS can be written to no longer removes a folder that was already there under its check folder's name; it says so and leaves it.
- When setup removes an older release's copy from the apps drive to save room, the settings that copy kept (the oldest of them from before Linux was reinstalled) are first copied into the copy of the release in use.
- Setup's Nextcloud restore clears what an earlier, cut-off try left only when that holds nothing it had set aside; otherwise it says where those files are and changes nothing.
- **The Family Nest Restore card keeps the folders you unticked, and the folder you typed, while the page refreshes.** It refreshes every few seconds during an upload, and each time it ticked every folder again, so Restore brought back the whole restore point. Restoring the whole restore point is now a choice of its own on the card, Everything in this restore point; all folders ticked is never read as it.
- When the restore point you chose on the Restore card is removed by the nest's tidy-up, the card says so and Restore waits until you choose another one. It used to switch to the newest restore point without a word.
- The Family Nest page says "The next tidy-up removes exactly these" only while that is true: once the keep numbers are changed, or after 6 hours, it says the list is out of date. Its button is now called Show what the next tidy-up removes.
- Save on one Family Nest slot is no longer dropped while another slot is saving, and Save pressed again with other numbers is sent once the first has answered.
- Stop backing up to a nest, and Use the new invite, are switched off on the Family Nest page while a restore from that nest runs, and the page says why.
- The Drives page now shows what the last look says before a button is pressed: Move back is not offered, and the reason is said, for an old copy the server would refuse to move back (on the drive your files are on now, or on a drive that is not connected); the move window says when a drive is on a mirror that has lost a drive; and the Delete the old copy window says when the old copy holds files the apps wrote after an undone move back, with a tick before it can be deleted. Stop using this drive on a drive that is away with an old copy, and Erase and prepare on a disk a broken mirror could take, now send the tick the server asks for.
- The Backups page's Restore tried now uses each restore test's answer as setup's finishing page judges it: one marked as not working shows as Did not work and says which, and it no longer depends on the state of the whole acceptance checklist.
- The Family Nest, Drives and Media folders pages no longer show an older answer for a moment when two arrive out of order, and the Media folders picker no longer shows a folder you already left. A refresh asked for right after a change or an unlock now always happens, even when another was on its way.
- **The update night says "undone, everything runs as before" only when every update that failed that night was undone**, whichever failed first. It used to depend on the order: an update undone followed by one the night ended for (or whose downloaded image was gone) read as undone, and the same two the other way round did not.
- **When an app's update is undone, the result now says where what the app saved after the update began is kept, and until when.** It was set aside on the SSD and removed months later with its snapshot, without a word.
- When the record of an unfinished app update cannot be read, the clean-up no longer deletes every work folder, including the private copy of the password files the update's way back needs; it keeps them all and says so in the log.
- **Update now on one app no longer hides what the update night said failed for the others.** After a night where an app's update failed (or a part was left broken), a successful Update now on another app turned the result to "done" and the alert went away. Those failures now stay in the result, and the result says "done in part", until the next update night.
- **Saving a Family Nest Recovery Kit never writes over another kit on the USB key.** A kit already there under the same name (another home's, or this home's from an earlier pairing) was replaced without a word, and a family would only have found out in a disaster. It is now kept beside the new one as `nekoserver-recovery-kept-<date>.kit`, the page says so, and a restore still finds it.
- **The weekly USB copy of the app settings removes only this server's own earlier copies.** It used to delete every other folder in `app-settings` on the USB drive, whatever it was. A folder of yours, or a copy another NekoServer made there with its own backup password, now stays, and the week's report names it.
- **"Stop backing up to" a Family Nest, and pairing it again, wait for a restore from that nest to finish.** Only a running backup was checked: the restore's progress was deleted while it went on writing files, the page stopped showing it, and backups to the other nests could save the half-restored folder as the newest restore point.
- **Setup's Family Nest restore, tried again after it was cut off, never writes over a file you put in a folder since.** Such a folder is now restored without overwriting anything, and setup says a file there may be half written, where it used to say that the files that were there were kept. The restore also no longer takes the special bits off programs, or removes device files, that were in a folder before it wrote there: only what the restore itself wrote is changed.
- "Take these cards back" no longer forgets a backup card that was set up on the page while it read the older cards: it looks at the catalogue again just before putting the rebuilt one in its place, and then changes nothing.
- A second change asked for on the Drives page while a move runs (from another device, or a page left open) is now told the page is busy, not that a change did not finish and the server needs a restart.
- When the Drives page cannot read how the last change ended (its result is damaged or too big), it now says so and where that file is, instead of showing nothing.
- **A restore you marked "did not work" on setup's finishing page now reaches the dashboard.** The dashboard's collector read only the acceptance checklist; it now gives the dashboard each restore test's answer by the finishing page's own rule (the newer answer counts, a failure when the order is not known), and both are tested against one table of cases.
- **A Family Nest restore brings back the whole restore point only when the page asks for everything.** A request that named no folder (for example after the page redrew the list with every box ticked again) was taken as "everything", which could put hundreds of GB on a drive. It is now refused, and so is a restore point that the nest's tidy-up removed since the page listed it, with words that say so instead of a restore from another point.
- "Take these cards back" takes back only the set and the cards the page showed: a card put in after the list was shown, or another set's, is refused with words that ask to look again.

### Found by review rounds of rc.12
- **After a new apps drive, or Linux installed again, the backups no longer delete your last good backups.** Setup switches the nightly backups on again at once, and they then backed up the fresh, empty apps and, keeping the newest few, deleted the backups of your real apps within days (after one night with "keep 1"), while the dashboard said "Passed"; the weekly USB copy then replaced the good app settings, database copies and password lists on the USB drive too, and after a new Linux the host backup did the same to the old Steam saves and Samba accounts. Every backup now records which apps drive (or which Linux install) it was made from, and those made from another are kept, never removed to make room either, until you restore from them or say they may go (the Backups page's **Old backups may go**, with the PIN, or `sudo python3 backup_origin.py --release`). New backups go on being made meanwhile. The Backups page lists them by kind, how many and how big, says to restore first what you need, and asks for the PIN again before they may go (it sends exactly the ones it showed); the recovery menu marks them "from before the apps drive was replaced" and the new ones "made since the drive change", and setup says they are there and how to restore them. RECOVERY.md says that your old backups are safe while you set up the new drive.
- **The monthly snapshots from before a new apps drive are kept too.** The new server's first monthly check replaced the old drive's snapshot of the same month at once, and the next ones pushed out the rest after the number kept; they are now kept beside the new ones, and not counted, until you say the old backups may go. The copies a Family Nest restore brings back after a disaster (the password lists, the app settings, Immich's and Nextcloud's backups) are kept the same way.
- **Setup now says at its start how well your Linux is supported, as SUPPORT.md promised.** One line in the terminal and on the setup window's first page names your Linux, whether it is tested or experimental, and what that means. It comes from the same table as SUPPORT.md, and a test keeps the two the same.
- **SUPPORT.md is brought up to date for 2.0.** Fedora is now tested (a Fedora 45 test machine runs every release candidate), the Debian 12 row says what else its test machine ran, and the page no longer speaks of 1.0.0.
- Ask Neko now keeps every secret NekoServer saves out of what its model sees, including the dashboard PIN, the shared folders' password and the download VPN's login, and a test fails if a secret is ever kept where it does not look.
- **The newest nightly app backup no longer reads as damaged while the weekly USB copy is reading it.** The recovery menu's "App settings, from a nightly backup" and `app-recovery.py verify` refused it with "Snapshot file checksum or size mismatch" for as long as the USB copy held it set aside; the backup was sound all along.

### Family Nest, after a review of the disaster case
- Making or removing a slot and the update night's check of the backup service now take turns at the nest's logins file, so neither can lose a family's login or bring back one just removed.
- When the nest has no repository for a home's slot, the connection test, the backup and setup's restore now say that the slot was removed or that its drive is not connected at the nest, ask whether the nest's page says Its drive is not connected, and warn not to make the slot again, which would delete the backups in it. Before, they said the slot was gone and to ask for a new invite.
- **The nest's tidy-up keeps every backup of a slot that holds restore points dated in the future.** Restore points dated more than a day ahead could take the places the keep rules hold; the tidy-up now removes nothing from such a slot, and Needs attention tells the nest's owner and the family in the same words. On the family's server such restore points are listed last and marked "dated in the future: check the clock", never offered as the newest, and the nest's tidy-up preview lists them under their own heading. Every alert about the Family Nest or the old backups has a button that opens the card it is about.
- **A server paired again with a nest that holds its backups from before (a rebuild with the Recovery Kit) holds its backups until those are restored or you choose "Start new backups".** Before, a restore left for later let the new server's nearly empty backups go to the same slot, and the nest's tidy-up then aged out every restore point from before the disaster. Needs attention says so in one alert (never "No folders are chosen"), setup's restore list always offers the newest restore point from before the pairing, and each restore point shows how many files and GB it holds. The Family Nest page says so on the nest's card, does not offer Back up now meanwhile, and has **Restore** (on the newest restore point from before) and **Start new backups** (with a tick that the older restore points then age out); each restore point is marked as from before or since this server was connected.
- **Needs attention now says when no Recovery Kit is kept for a nest, or when the saved kit is from before you paired again** (it opens only the old slot). A kit kept on paper or in a password manager can be recorded on the Family Nest page with the PIN (**I keep it on paper**, **I keep it in a password manager**), so the reminder ends; the Recovery Kit card says how the kit is kept, from when, and when it is outdated; a new pairing makes it outdated again. On the nest, the words about a lost invite now say that removing the slot to make a new one deletes the backups kept in it.
- **The nest now checks each week that the backups it keeps can still be read.** Each slot's repository is checked on the nest's own disk, one part of its data read back each week, so the whole slot is read every 12 weeks (larger slots: about 50 GB a week, at most a year), after the daily tidy-up, at the lowest priority and never beside a tidy-up or a backup. Its result is on the slot's card ("Last check of these backups", with how much has been read so far, damage said prominently); damage raises a critical alert that asks the nest's owner to tell the family to make a fresh backup elsewhere and to check the media drive. The family's server cannot read this result.
- **Setup's restore from a Family Nest into the folders' own places now checks the room on each drive first.** A folder whose files do not fit, with 2 GB to spare, is left out and named, the others are restored, and what a cut-off try already wrote counts as there, so trying again never fills the disk. While a folder is left out, the backups to that nest keep waiting, so they cannot push out its only copy.
- The family's measure of its slot at the nest is now said as "at least" and warns at 90% (it cannot count the room the nest's disk uses besides its backups), and a backup that did not fit measures it again, so the old percentage never stands beside "The nest is full": the page says "Full".
- A Family Nest backup that could not read a thousand files or more, or a tenth of them, is no longer called a success: "Last successful backup" stays as it was and Needs attention says at once what was skipped. A few skipped files still count as a backup, as before. The Family Nest page shows such a backup as failed and says what to check.
- The nest's "No backup from <name> for N days" now says the cause when the nest knows it: their slot is nearly full (make it bigger), or this server was off after their last backup came in. Only otherwise does it say their server may be switched off.
- The dashboard's restore answers now include a Family Nest restore test, taken from the last restore from a nest (worked, or stopped while restoring), so "Restore tried" can no longer say yes while Family Nest was never restored from: whenever a nest is paired, the Backups page lists Family Nest among the restores to try. Backups to a nest set to "Off" no longer raise "No backup for N days" for ever.
- **Switching Family Nest off on a server that keeps other homes' backups now names those homes and asks for "switch off" to be typed** (in the setup window or the terminal), and so does switching off only its keeping of family backups. An unattended run never stops the backup service while it keeps someone's backups; it says so instead.
- **Family Nest now always backs up what the apps need to come back**, besides the folders you choose: the list of app passwords (sealed with your backup password), the nightly app settings backup, and Immich's and Nextcloud's database copies, also when no folder is chosen. They count toward the slot, and the folders card lists them as "Always included" with their sizes; when the slot is too small for everything, they are saved on their own first, and the page says so. Setup's restore on a new server puts them back in their places. THREAT-MODEL.md now says that the nest's key opens these too, but not the password list.
- RECOVERY.md has a new section, **Rebuilding from a Family Nest**, for the server lost with every drive: which Tailscale account to use, what comes back and what does not, what to do for Immich, Nextcloud, the app settings and passwords, a nest asleep or its drive away, several nests, and no kit or an old kit. FAMILY-NEST.md now says what the dashboard's restore really does (into a new folder only), warns against pairing two servers with one slot, and describes the new protections; README.md says what a Recovery Kit brings back. The kit setup was given to rebuild a server now counts as a kit kept.

### Clearer words on the dashboard
- The Backup cards button "Take these cards back" is now "Use these cards again", with a line above it that says what the cards are ("These cards were made by this server before it was set up again"); its window asks "Use these cards again?" and its button says "Use these cards". It now names the set and the cards it showed, so other cards plugged in since are refused with words that ask to look again, and it can no longer be started twice by a double press. Cards of two different sets plugged in at once are not offered together.
- The Backup cards page now says a card's state in plain words ("cannot be read now", "no longer written to", "another card has the same name: keep only one of them plugged in") instead of words such as "identity conflict".
- The Drives page says what an old copy is under it: where your files were before the last move, kept until you delete it so you can move them back.
- The Family Nest Restore card's button now says where the files go: "Restore into the new folder".
- More buttons say what they do: on the Drives page "Use this one" is now "Erase and use as the replacement", "Move back" names the kind and the drive ("Move photos back to Extra drive d3"), and "Give it up" is "Finish without that drive" (only for a drive you have lost for good; "Let this change go" for a change that names no drive). On the Family Nest page "Remove the slot" is "Delete <name>'s backups and the space kept for them", the badge "Not mounted" is "Its drive is not connected", "Make the slot" is "Make room for their backups", "Tidy up now" is "Remove old backups now" (with "When old backups are removed" for its time), "Pair with this nest" and "Pair with the new invite" are "Connect to this nest" and "Use the new invite", and "Bring back" is "Bring back a copy". The documents and the server's messages use the new names, and taking backup cards back says "Using these cards again".
- The terminal tool that moves a whole drive to a new one (`sudo python3 migrate.py`) now talks the way the dashboard does: "apps drive" and "media drive" instead of "application SSD" and "media HDD", "stopped half way" instead of "cut off", short sentences, and the command to run last, after the plain words.

## v2.0.0-rc.12

The last round of bug hunting by reading the code (round 18), what running the release on real test machines found, and a security review of the whole project (round 19). The monthly check now passes on servers with Prowlarr and qBittorrent, and it is run for real on every change. Two things change how updates behave: the parts beside the apps (the Tailscale machines of Family Nest and the family library, the backup service, the assistant's engine and the download VPN) now follow their makers' releases, checked and undone like an app's update, and a new major version of any app waits until you choose it. Immich stays on version 3 for now. No other new features.

### Bug hunt fixes, round 18

#### One rule for what waits for an unfinished job
- **rc.11's rule "a settings change waits only for an update of an app it writes into" is taken back**: a settings change (the VPN switch, the TMDB key, a family library, a Media folders change, the extra-room switch) waits for any unfinished app update again, and is refused at the button in plain words that name the apps and point to the Updates page.
- A change refused while another job holds the jobs' lock names that job (a Media folders copy, a drive return or an upgrade) instead of "A drives job".

#### Add apps, control service and dashboard
- The Add apps box goes away once a later setup run decides the card, and Try again after a setup run takes a fresh "before" for its report.
- **A media app left off the settings' media.services list shows as "Not added" with Add**, instead of "Not finished" with no reason.
- A slow systemd no longer makes the outside monitor and phone alert cards say "Not set up" or "Off".

#### Setup, logins, media and the download VPN
- **The finishing page's "Try this step again" button works again after a refused try**, and a refused retry no longer counts as a try.
- No Finish step opens for an app that did not answer; the music listener gets its libraries until its login is verified; a changed qBittorrent login is passed on under the jobs' lock.

#### Upgrades
- **The way back after a failed upgrade no longer stops on a missing Python module** when the older setup has removed the new release's folder.
- A way back that waits for a restart shows as waiting on the NekoServer tab, not "An upgrade is at work"; setup from your own folder asks before it offers a release that was put back here.

#### Backups
- **A Nextcloud left stopped by its nightly backup is started again by itself**, and the weekly USB copy goes on when Nextcloud will not start again.
- The weekly USB copy waits for a drive still spinning up at the start; a paused Nextcloud pass that hangs on the backup drive is ended and Nextcloud started again; the weekly Immich job records why it could not start Immich again.

#### Monthly check and system updates
- An app's "Last snapshot" counts only monthly snapshots that hold the app and passed their restore test.
- **The system updates go on when the apps SSD drops out**; apt 3's kept-back and removed lists are read too; apt is never asked to stop while its dpkg is at work.
- A newer kernel's restart is judged by when it was installed, so a DKMS rebuild no longer asks for a restart; the System tab looks again when a failed boot-files step stops the restart.

#### Family Nest and the Btrfs mirror
- **A backup runs at once only after setup's own restore**, not after a later restore from another nest.
- A mirror's finish after a power cut waits for the pool to open before it gives up, and counts its tries, not its starts.

#### Found by running rc.11 on a test machine
- **The monthly check's restore test passes with Byparr and qBittorrent's music downloads folder**: Byparr is left out of it, and nested mount points are made in its stand-in folders.
- A failed restore test names the app and Docker's own reason on the Backups page, and a check cut off by a power cut keeps its notes.
- While a job has stopped the apps, their alerts say they start again by themselves instead of advising Restart, and the family library says Navidrome is not running right now.
- The Real apps tests now run the monthly check for real.

#### Found by the review of round 18's own changes
- A failed monthly check's reason says what it left out of its snapshot last, after the apps that did not come back: the reason is cut at 300 characters, and those apps matter more.

### Round 19: found on test machines, updates, and a security review

#### Monthly check
- **The monthly check waits for every part of a media app that was just started** (its page, its libraries and the links to it) before it judges the connections between the apps, so a slow server no longer fails it on a Jellyfin that answers "busy", or answers its page before its libraries, for a while.
- A retry night the server was off for is caught up at the next start, and the Backups page shows the retry night as the monthly check's next run.
- A refused restart during a monthly check names the monthly check and says NekoServer finishes it on its own; each app that failed is named once in the check's note.
- **After the last retry night the retry timer is removed,** as the report already said ("runs again next month").
- **A service still waiting for Docker at start-up is shown as starting,** not as the critical alert "is not running".

#### Upgrades and the settings backup
- **The first settings backup after an upgrade no longer fails with "Host inventory changed"**: Python's compiled files are left out of it.
- **A server short of memory builds the runtime the lighter way**, and a build Linux stopped for lack of memory says so as its last line.
- The lab upgrade script runs from a fresh checkout without my-config.json.
- While a job has stopped them, the streaming sync is skipped instead of failing, and Samba stopped by the settings backup raises no alert.

#### Updates page, system check and their words
- **The Updates page shows the new version as installed as soon as an app update goes in.**
- **Tailscale, rest-server and Ollama now follow their makers' releases** (Tailscale's `stable`, rest-server's and Ollama's `latest`) instead of waiting for a NekoServer release: the daily check finds a new image, it waits the settle days, and the update night installs it, checks that each Tailscale machine is still the same signed-in machine, that the family backup service still takes logins and keeps append-only and private repositories, and that Ask Neko's model still answers, and otherwise puts the previous image back. They are listed on the Updates page (MONTHLY-MAINTENANCE.md, "Parts beside the apps").
- **A new major version of any app waits until you choose it** (its leading number differs from the one the app runs, as the image labels its version): the Updates page says "a new major version: installed only when you choose it". Immich and Nextcloud keep their own major setting.
- **The download VPN follows gluetun's stable v3 tag** instead of one fixed version, so its fixes come with qBittorrent's weekly update, with its snapshot, checks and undo.
- The start-up system check waits for the network, and hints at dnf's plugins only when they are really missing.
- An app update that was undone as designed no longer leaves its service failed; the reason names qBittorrent as the page does, and advises a longer wait only for an app whose container kept running.
- The system updates' log lists the packages set up (apt and pacman); dnf's skipped packages and a broken package source are worded plainly, with how to switch the source off; the upgrade log is readable by root only.

#### Add apps and documents
- **Torrentio is added even when it does not answer at the moment setup adds the download sources**, as the other sources are, and Prowlarr tries it again by itself.
- The real-apps tests say "NOT JUDGED" for the checks that need Torrentio itself when Torrentio does not answer from the test machine, and judge everything as before when it does.
- When a new app's login could not be verified, Add apps says no app address is added and the ones made before stay as they were.
- RECOVERY.md and STORAGE.md send a failed mirror drive to the Drives page's button first; FAMILY-NEST.md says what removing a slot or pairing again leaves of a family's backups.

#### Family Nest, run between two servers in two Tailscale accounts
- **Test the connection names the right missing step**: a server shared one way only now gets "Step 1 is missing" (the share), and a nest that left Tailscale gets "The nest is offline", where both used to be told to add an access rule.
- A backup that cannot reach the nest says "Connecting to the nest." instead of "Looking at the files to back up.", and FAMILY-NEST.md gives the real time before the warning (about four hours, up to about seven when the nest does not answer at all).
- A folder brought back from Family Nest can be opened by the people on the server; the files inside keep their own owners.
- An old error is cleared when a backup passes, the alert for no chosen folders says "Nothing is being backed up to …", and FAMILY-NEST.md says how the first nest is changed and that daily keeps one restore point per day.
- A home that backed up to its nest before and now has no folders chosen gets the "Nothing is being backed up to …" alert at once, not three days later.
- A second whole-folder restore from the same nest on one day offers a new folder ("… <date> 2") instead of one that is not empty.

#### Found by the review of round 19's own changes
- **The media check after an update waits only for what the update is held to**: a row that was already waiting for you (Seerr never set up, say), or another app's trouble an app's update is not judged on, no longer makes every update and every monthly check wait the full `health_wait_seconds` (5 minutes by default) for nothing. While it does wait, the log says so.
- RECOVERY.md and STORAGE.md send a failed mirror drive to the **Drives** page, where the **Add the replacement drive** button is, not to Server health's drive list, which has no such button.
- After a monthly check or an app update is committed, the log says that the snapshots kept are being checked and older ones removed: on the test machine this read every kept snapshot back from the drive for 8 minutes with no line in the log.
- **Add apps says when the server is already short of memory**: while the "Available RAM is low" alert is up, each Add and Try again says that adding an app now can stall the server and the add fail. On a test machine three apps were added with no warning, and the server stalled for half an hour. (The memory warning of release 2.1 goes further.)

#### Security review
- **A threat-model page, THREAT-MODEL.md**, says who can do what on a NekoServer, how it is reached, where passwords and keys live, which backups are encrypted and which are not, what updates trust, and the known limits.
- **The dashboard answers only the routes in its lists, and a test asks every one of them without the PIN.** It calls each route with no unlock and with a wrong one, from the server itself and through Tailscale, against the real control service, and fails unless the route is refused or is on a short list of open routes, each with its reason. A route added later fails the test until someone decides.
- The setup window's server answers only the routes in its lists too, and a test asks each one without its cookie and with a wrong one: only the page itself opens without it.
- **The server's own wrong PINs have a shared limit too.** All of the server's accounts and programs together may type 50 wrong PINs, then one more every two hours, as phones and tablets together already had; the list of sources the control service keeps stays bounded. Phones and tablets are not held up by it, and choosing a new PIN starts it over.
- DASHBOARD.md says that a device on the tailnet that keeps typing wrong PINs can keep phones and tablets waiting for as long as it goes on, and that removing it from the tailnet ends it.
- **Setup refuses a dashboard PIN that is easy to guess** when one is typed (a digit or group repeated, such as 000000 or 121212, or a straight run such as 123456): on the accounts page and in the terminal. A PIN already saved keeps working, and one setup makes for you is 8 random digits as before.
- DASHBOARD.md says where the dashboard PIN is kept: the control service keeps only its hash, and a PIN from setup's passwords page is also kept in plain text with the app logins (readable by root only), as *Forgot it?* already used.
- SECURITY.md and FAMILY-NEST.md say what the dashboard PIN gives: its root-run jobs, among them Family Nest backups and restores of any folder outside the system's own, with the owners and permissions the backup holds; and that on the server itself fans and lights change without it.
- **The browser sign-in sends the saved logins only to the Firefox it started**: before anything is sent, the kernel's table of connections must show that Firefox's remote-control port is held by the desktop person's own account.
- **An app's key is sent only to the app itself**: before NekoServer's own requests to an app on this server carry its key or a login, the kernel's table of connections must show that the port is held by Docker or the app's container, not by a program of another account while the app is stopped.
- **The nightly settings backup no longer copies the home certificate authority's private keys or the dashboard PIN's hash** to the media drive, so a drive that leaves the house carries neither. After a lost SSD the server makes a new authority and devices install its certificate again; after Linux is installed again setup asks for a PIN.
- GATEWAY.md says what installing the server's certificate means: a device that trusts it accepts any website certificate the server's key signs, so the certificate should be removed from each device when the server or its SSD leaves the house.
- **SECURITY.md says which backups are encrypted** (the password list and the apps' password files, and the app settings on the USB drive) and that the rest, on the HDD, the USB drive and the cards, can be read by anyone holding the drive; STORAGE.md says the USB drive is not encrypted.
- SECURITY.md says which passwords and keys are readable by root only (those NekoServer saves itself), that each media app's own settings belong to the account the apps run as, and that backups keep the passwords unencrypted until a backup key exists.
- STORAGE.md says that a NAS folder shared over NFS is only as safe as the home network.
- SECURITY.md says that nothing on the server can be reached from the internet but the optional torrent peer port, and that the apps reach out to the internet.
- SECURITY.md names the containers that keep Docker's usual rights and the one that gets one more (the download VPN's).
- FAMILY-NEST.md says what reaches the nest's backup service: it is published on Tailscale addresses only, but a home-network device routed to this server's Tailscale address by hand reaches its login, where each slot's own login is needed.
- **A Family Nest slot is made only once the nest is signed in to Tailscale,** so every invite names the nest's own machine, which runs only the backup service. FAMILY-NEST.md and the dashboard say what sharing the whole server opens for a slot made before that, and that its access rule limits only under a strict Tailscale policy.
- FAMILY-NEST.md and the backup card's **What … can see** say plainly that the key in the invite opens the backups, and that the person keeping the nest sees the invite once, when they send it.
- **A family's slot folder is read-only while its disk image is not mounted** (its media drive late or away), and only root may look into it then, so the backup service can write nothing onto the nest's system disk there, and a slot keeps to its size.
- The nest's daily tidy-up opens a family's repository on its own disk without restic's cache, so it copies nothing of the slot onto the app SSD, outside the slot's size.
- Setup's restore from a Family Nest lists every folder of each restore point, none left as "and 2 more", and FAMILY-NEST.md says to choose one whose folders you know: the nest's own key can add a restore point too. The question now says what the restore does: each folder goes back in its place and a file already there is kept (it said a folder with files got its copy beside it).
- **Removing a family's slot takes its login away first**, also when the removal must wait for a backup at work in the slot, so that backup stops and a try a few minutes later goes through.
- The nest's dry run of its tidy-up keeps the names of a family's folders to itself: the page gets each restore point's time and ID only, and the family's **What … can see** now names those times too.
- MONTHLY-MAINTENANCE.md says what settling really does: it gives a bad release time to be reported, but a version that a newer build followed is still installed once it has settled; choosing the newer version on the Updates page passes over it.
- SECURITY.md has a new section, **What updates trust**: the apps' images come from their publishers, and the Jellyfin plugins setup installs are updated by Jellyfin itself from their developers' repositories, without the settle days or a snapshot.
- The same section says that NekoServer's own releases and the runtime program are not signed yet, so updates trust whoever can publish on the project's GitHub, and how to keep upgrades to yourself.
- The SQLite inside the runtime is updated (rusqlite 0.41, with SQLite's fix for RUSTSEC-2026-0459), and the oldest Rust that builds the runtime is now 1.89. Setup installs Debian's newer Rust (`rustc-web`) on Debian 13 too, as it already did on Debian 12, and `rustc-1.89` beside the older one on Ubuntu 24.04. Where Debian's older `rustc` (or an older `rustc-web`) is already installed, setup now switches to the newer one by itself instead of stopping, so an update with no one at the screen goes on; it still stops and says what to run when apt would also remove something else.
- The Rust libraries with published advisories are updated (serde_json, serde, pin-project-lite), and GitHub's checks now run security scans of the code and its libraries on every change.
- **The Family Nest kit's passphrase no longer touches a disk** when setup restores from a USB key: the runtime hands it to OpenSSL through a pipe instead of a file in the shared temporary folder, where another account could make the restore fail and a crash could leave it behind. A passphrase with a line break in it is refused instead of being cut short.
- The CI job that tests the restore tool on Python 3.8 uses uv 0.13.12: older uv trusted a certificate authority whose keys leaked (PYSEC-2026-4321). This never reached a server.
- The security scans' own tools (bandit, semgrep and zizmor) are installed from pinned lists checked against their hashes, each with every library it needs, and from ready-built packages only, so no package's setup script runs and a new release cannot slip in.
- Every flag of the security scanners was judged by reading the code, and the owner approved the list. The flags that are not a risk carry a one-line reason on the exact line (bandit, semgrep, zizmor), and `.gitleaksignore` lists the 29 old gitleaks findings that are checksums or made-up test values, one fingerprint each, so a new key is still found. No rule is switched off. The Rust tests' scratch folders and test helpers moved into one test-only file, and every `unsafe` block in the runtime says why it is sound. A fifth scan checks the GitHub workflows themselves (zizmor and actionlint).
- **A Family Nest invite that names this server's own address is refused**, when it is pasted and again before each backup: a nest is always another machine, so whatever answers at this server's own address is not one.
- **A Family Nest restore no longer brings back a program that runs as its owner, nor a device file**: the set-user-ID and set-group-ID bits come off every file it wrote, and device files are removed, also when the restore stopped part-way.
- **Setup's restore from a Family Nest puts back only the folders the restore point names**: a restore point that named none restored the whole backup into the system's own places. Restores also refuse a folder path that climbs with `..`, and the folder of the system's scheduled jobs (`/var/spool`) is now one of the system's own folders, never restored into or backed up.

#### Found by the review of the security fixes
- The project's GitHub workflows no longer leave their access token in the checked-out folder while they build and test.
- **Ollama is shown on the Updates page by the day its image was built**: its image's version label names only the Ubuntu it is built on (24.04), so every Ollama looked the same, and a new Ubuntu under it would have been taken for a new major version and waited for you forever.
- **A new major version that waits for you is said on the dashboard**, as Immich's and Nextcloud's are: until you choose a version for that app, an alert names it, with the version it runs. It waited on the Updates page only, so an app could stay on its old version for good without anyone knowing.
- While an app is still starting, NekoServer's own requests to it no longer fail with "Another account's program holds the app's port": Docker closes such a connection at once, and that is now said as what it is, "the app may still be starting". The request is still refused, as before.

#### Found when outside releases changed under the tests
- **A new install takes the newest Immich 3, the newest major NekoServer supports, and says when Immich has published a newer one.** Immich 4.0.0 came out on 18 December with a new folder in its Compose file (and PostgreSQL 19 for new databases); setup took Immich's latest release, its check refused the file, and photos failed on every new install. The supported major is written once (shared.json) and read by setup and by the update check, which never looks past it either: Immich 4 is not offered on the dashboard, a release pinned by hand is refused in plain words, and an approval of Immich 4 changes nothing and is said as "NekoServer does not support Immich 4 yet". Immich 4 comes with a NekoServer release that supports it (MONTHLY-MAINTENANCE.md, "Major version updates").
- **A recommended download source that does not answer while setup adds it is really added now**, and setup goes on without asking about it. Prowlarr tests every source it creates switched on and refuses one that fails the test, even when asked to save it anyway, so The Pirate Bay behind Cloudflare (and Torrentio when it was down) was refused and setup asked whether it was saved in Prowlarr. Such a source is now created switched off, which Prowlarr does not test, and then switched on; Prowlarr tries it again at every search.

## v2.0.0-rc.11

Three more rounds of bug hunting through the code (rounds 15 to 17): about 100 more real problems fixed, each with a test and checked again by a second review, and each round's own changes reviewed for side effects. The rules for what waits while another job is at work or was left unfinished are now one table. Immich, Nextcloud and Navidrome are installed for real on every change, with a backup restored to prove it. No new features.

### Bug hunt fixes, round 15

#### Add apps and the dashboard
- **An add cut off by a power cut shows "stopped part-way" with Try again**, and stops blaming the add once setup has run after it, even when a later, unrelated setup run fails.
- The control service sees a setup running in a terminal, so Restart and Run now say so instead of starting.
- An old failed way back of the app backup no longer blocks every later one; Family Nest's "Looking inside" finishes, and a second look is refused while the first runs.

#### Setup, logins and media
- **An update whose app answers every sign-in with a server error is undone**, after three tries a minute apart, and setup names the server error instead of "stopped answering".
- Setup waits for Seerr on its public settings, so a server with no internet no longer hangs there.
- A Media folders copy that left files out shows the reason and stays on the copy list, instead of "Done".

#### Download VPN
- Running only "Connecting the apps" keeps a waiting WireGuard file's card as it was; no VPN alert is raised while qBittorrent is stopped on purpose (the monthly check).

#### Upgrades
- **The NAS check and drive return keep the apps held only while an upgrade is really at work**, told by its services, so a Media folders copy no longer holds them back.
- Setup says the runtime download is tried again only when the download was what failed.

#### Backups
- **The backups wait for an Extra drive still spinning up after a start**, name a read-only or full backups drive, and a backup refused at its first drive check says why in its report.
- The way back of a paused Immich or Nextcloud leaves a container already running alone.

#### Monthly check and system updates
- **An app that is down is left out of the monthly snapshot and named**, instead of failing the whole check; a media update is held back only by its own rows.
- The monthly night names the updates apt held back, the packages autoremove took away and the packages dpkg could not set up; the system updates run with an Extra drive away.
- After the updates' restart the apps are looked at several times; the restart keeps the jobs' lock while it waits for a Family Nest job; the retry after a short night is said as the next night.

#### Family Nest
- **A nest backup waiting to try again no longer holds up the restart**, and waits while a restore is at work.
- Removing a folder from a slot's backups frees room at the nest as the old backups age out; a nest with backups shows as backed up once the restore hold ends; an old slot still made with copy-on-write says so on its card.

#### Drives and recovery
- **Drives page jobs and drive moves are no longer refused while the app backup's record is left**; the app backup's way back waits for them instead.

#### Found by the review of round 15's own changes
- A Family Nest backup that was waiting to try again when setup's restore into the folders' own places was left unfinished says so as a failure again, on Needs attention and the phone, instead of showing a wait that never ends.

### Bug hunt fixes, round 16

#### One rule for what waits for an unfinished job
- **What may start while another job is at work or left unfinished is now one shared rule**, asked by every button, nightly job and drive return, so they can no longer disagree.
- Media folders changes and the extra-room switch wait for an unfinished app update, upgrade, drive move or Drives page job; family library changes wait while an app update waits to be undone.
- The nightly app backup leaves the apps running, and says so, while a Drives page job is unfinished, instead of stopping them.

#### Add apps, control service and dashboard
- "Bring back one file" says a look that was cut off did not finish, with Look again, instead of "Nothing in this folder".
- An old copy-on-write slot's card gives advice that fits the drive's free room; the card and fan dialogs ask for the PIN when the unlock has run out.

#### Setup, logins, media and the download VPN
- **A qBittorrent that blocks this PC for a while keeps its saved login**, instead of being treated as a wrong password.
- An app is called broken only when every sign-in try got a server error; a copied Media folder with files left out leaves the copy list, and the left-out files are named under "What to do next".

#### Upgrades
- **An upgrade keeps running when Docker restarts or a USB media drive drops out for a moment.**
- A step that was already waiting before an upgrade (Tailscale signed out, say) no longer fails the upgrade or its way back.

#### Backups
- Restart and the other dashboard buttons answer at once just after a start with an Extra drive unplugged; only the scheduled jobs wait for a late drive.

#### Monthly check and system updates
- A later, smaller monthly snapshot no longer replaces the month's full one, and an app left out of the newer ones keeps its last monthly snapshot.
- A Seerr that is down no longer holds back other apps' updates; an update's first media check waits for the hourly one; an update's image clean-up keeps pinned images.
- The system updates are called partial only for updates a person must install (not held or phased ones), and dnf's skipped updates are named.
- An Extra drive holding the backups stops only the jobs that use the backups; NekoServer removes its own older system-disk snapshots (Arch and CachyOS); the restart wait lets go of the jobs' lock when a USB copy starts.

#### Family Nest, drives and recovery
- **The nest keeps the newest backup of each folder** (one on a drive that is often unplugged, say) while the keep rule still keeps backups that old.
- Nest backups say why they wait while a restore runs, and the card shows its earlier status, failure included, once the hold ends.

#### Found by the review of round 16's own changes
- The Media folders page shows your folders again while an app update, upgrade, drive move or Drives page job is unfinished: only a change waits for it, never a look.

### Bug hunt fixes, round 17

#### One rule for what waits for an unfinished job
- **A settings change waits only for an update of an app it writes into**: a failed Immich update no longer holds back the TMDB key, a family library or a Media folders change; the VPN switch waits for Prowlarr as well as qBittorrent.
- Family library changes wait while another job (an add, an upgrade, a Drives job) is at work; a Media folders look is never refused for it; the extra-room switch says on the page why it waits.

#### Add apps, control service and dashboard
- Backups held by setup's unfinished restore say they wait for it, not that they failed; an old copy-on-write slot made again says to send the new invite.
- The Add apps box goes away once a later setup run has finished the add; Home no longer says a backup's schedule is off when systemd answers slowly; the VPN-down alert shows only while qBittorrent is there to use it.

#### Setup, logins, media and the download VPN
- **A Drives step that fails after mounting the SSD, or is tried again, keeps this setup's step records**, so the finishing screen no longer counts every step as done.
- A blocked qBittorrent gets no "Finish it in the browser" step; a refused retry says why and goes back to the list instead of stopping setup.

#### Upgrades
- **One broken extra package source no longer stops an upgrade**: setup goes past it and names it.
- The update night hands its jobs lock to the upgrade it starts, so a waiting backup can no longer refuse it; a way back after a power cut keeps the folder it runs from, and one waiting for a restart waits instead of failing.

#### Backups
- The update check and the resume after a power cut wait for a late Extra drive; the password list and the system updates no longer need an Extra drive they do not use, and a system update refused for the HDD says why.

#### Monthly check and system updates
- **An app is left out of the monthly snapshot only when it is down again**, and its last monthly snapshot is kept; an app update is no longer undone because Seerr was restarting.
- A package manager past its time limit is asked to stop, never killed; a newer kernel calls for a restart only when a restart would start it.

#### Family Nest, drives and installs
- **A Btrfs mirror replacement never stops the apps or holds back their start**; a copy it cannot follow lets go and names the balance to run.
- A backup started once setup's restore finishes runs at once and keeps its own words on the card; Immich and Nextcloud installs find the release when GitHub limits its API.

#### Found by the review of round 17's own changes
- The answer to the new recommended download sources waits again for a Jellyfin update left to be undone: it also gives the sources to streaming in Jellyfin.

## v2.0.0-rc.10

Three more rounds of bug hunting through the code (rounds 12 to 14): about 95 more real problems fixed, each with a test and checked again by a second review. The upgrade from 1.2.10 is now tested for real on every change. No new features.

### Bug hunt fixes, round 12

#### Add apps and the dashboard
- **The VPN switch, the TMDB key and the download sources work during backups and app updates**; they wait only for an upgrade, a drive move or a Drives page job.
- Steam on your TV asks the repositories only on Arch; during the Immich or USB copy only the paused app's alert says it may be expected.
- A failed shared step marks Not finished only the add that failed it.

#### Setup, logins and media
- **An hour with no answer ends setup cleanly** at the storage page, the newer-release question and every later question, and the setup window says why it stopped.
- Connecting the apps goes on when only qBittorrent's or Seerr's login is not checked yet, and names the app left out; a Basic login the app never asked for is no longer counted as verified.
- Copying a folder in again copies loose files into a new, empty library folder; a folder copy stays at work when systemd answers slowly.

#### Download VPN
- Setup restarts the VPN for a waiting WireGuard file even when another app fails.

#### Upgrades
- **A refused retry of a put-back release shows its own reason** and still keeps the release put back, also when the retry is cut off by a restart.

#### Backups
- **The weekly USB copy takes the app settings without the backups' lock**, from a set-aside copy of the newest nightly backup, so a hung USB drive or share no longer holds up the nightly backups.

#### Monthly check and system updates
- **A chosen app version refused before anything changed stays chosen**; only a version installed and undone is dropped.
- The monthly system updates have their own row on the Backups page, and are recorded as not installed when the monthly check does not pass; the security updates are recorded as not installed on a night that upgrades NekoServer.

#### Family Nest
- **A family member is not changed while their app cannot list its libraries**, and the form keeps their libraries ticked while the app is silent.
- A restore whose cut-off folder's drive is gone restores the other folders; the nest's timer stays on when setup stops during its restore.
- A family slot that is not mounted raises an alert; a slot can be made bigger after a grow was cut off; an invite to a nest this server already backs up to is refused.

#### Drives and recovery
- Drive return waits for a Drives job, a move or a drive check before starting the apps; giving up a move names the apps that did not start again.

### Bug hunt fixes, round 13

#### Add apps and the dashboard
- **An add that failed a shared step stays Not finished** until an add or setup ends well, also after a Try again cut off by a power cut or an add that was refused.
- The TMDB key, new download sources and the VPN switch wait plainly while a failed app update waits to be finished.
- Restart, Update now, Add and Run now start the app backup's way back at once when it was left over, instead of waiting for the next night.

#### Setup, logins and media
- **The setup window says why setup was refused** after Install, for example a restart that is needed first.
- A Seerr login still waiting no longer says "Finish it in the app"; a second folder's loose files are copied again onto a replaced library drive.

#### Download VPN
- A waiting VPN change keeps waiting when qBittorrent did not start, and a failed VPN restart names every app that did not start.

#### Upgrades
- **Setup from a folder older than the server is refused** before it changes anything.
- No release starts beside an open upgrade record or a move left part-way, so the security updates still run that night.
- A release only a terminal run can install (a new package on Arch) is not tried again every week; setup by hand closing an upgrade that never started keeps the release due.

#### Backups
- **The weekly USB copy runs without Immich and Nextcloud**, and setup asks for its drive then too.
- An Extra drive that is away stops only the backups that read it; a cut-off USB copy's set-aside app backup is removed the next night.

#### Monthly check and system updates
- **Switched-off system updates show as switched off**, and a restart the computer has had since is asked for no more.
- The system updates' restart waits for the weekly USB copy; Update now keeps the night's report when it finds its version installed; a chosen version is dropped when its update and its way back both failed.

#### Family Nest
- **Backups say why they wait for setup's restore**, Back up now waits for it too, and a backup runs at once when the wait ends.

#### Drives and recovery
- Drive return keeps the apps stopped for a stopped Drives job, and mounts a returning drive during a Media folders copy.

### Bug hunt fixes, round 14

#### Add apps and the dashboard
- **When the nightly app backup could not start an app again, Restart on that app tries again**, so no restart of the computer is needed; other buttons no longer start a way back that already failed, and say where its log is.
- The app backup's way back waits for an unfinished upgrade, drive move or Drives job, starts only when systemd clearly says the backup has stopped, and leaves running an app started again since.
- An add that is still at work or was cut off keeps whose add left a step failing; Restart names a setup running in a terminal instead of a backup.

#### Setup, logins and media
- **The Media folders page leaves Jellyfin's plugins alone**, and sends you to setup for Seerr while its login waits.
- An app answering an error (HTTP 500) while it starts counts as not ready, not as a wrong password; a waiting Seerr is left out of Jellyfin's extras.
- Setup's words say the USB copy always takes the app settings and the password list.

#### Download VPN
- A new WireGuard file that waited is flagged also when it is of the same kind, and the card no longer says the old file still runs after qBittorrent failed to start.

#### Upgrades
- **A runtime download that failed on Arch or CachyOS is tried again**, not left for a run in a terminal.
- Drive return waits for an upgrade at work; no release starts while a Drives page change is left part-way.

#### Backups
- **Each backup stops with a clear message when the drive the backups were moved to is away**; a failing Extra drive a job does not read no longer stops it.
- While the weekly copy waits for a USB drive, it names only what it copies on this server.

#### Monthly check and system updates
- **A package tool that stopped part-way still gets the restart and the apps checked**, and apt's closing notes are no longer given as its reason.
- The security updates beside an open upgrade record are recorded as not installed, with why; the system updates need only the app SSD.
- The restart lets go of the jobs' lock while it waits for the USB copy; the month's system updates wait for the monthly check's next-night try; Update now says plainly when a chosen version was dropped.

#### Family Nest
- **A new slot image on a Btrfs drive is made without copy-on-write**; after setup's restore hold, a backup runs only where the schedule would run one.
- A setup restore that stopped points you to setup, not to a new folder.

#### Drives and recovery
- **A Drives job waits while the app backup's record is left.**
- Uninstall gives the way out when a failed job's record stops it, and removes the USB drive's app settings and Nextcloud database copies, and the Family Nest slots and restore tests with the backups.

## v2.0.0-rc.9

Three more rounds of bug hunting through the code (rounds 9 to 11), and three problems found by the owner's review: about 130 more real problems fixed, each with a test and checked again by a second review. No new features.

### Bug hunt fixes, round 9

#### Add apps and the dashboard
- **An add cut off by a restart shows "stopped part-way"** with Try again, and its card says Not finished.
- Steam on your TV is offered on Arch only when every package it needs is installed, and a PC without a desktop is told so before being asked for Steam.
- A hung Docker is said to be "not answering", not stopped, and the alert counts only from this boot, so it does not come back right after a restart.
- The outside heartbeat keeps ticking through a Drives move; the Family Nest page's jobs wait while a Drives job or an add is at work.

#### Setup, logins and media
- **Setup always says why it ended** when it cannot take its lock back after a question.
- Connecting the apps waits only for the logins it signs in with; a login that waits for an administrator's login names it and says plainly what it waits for.
- A dashboard answer about download sources installs no Jellyfin plugin; Prowlarr's sources leave streaming when Downloads are off; a failed Jellyfin sign-in names only the extras switched on.
- Copying a folder in again copies only its new files, so renamed or deleted files do not come back.

#### Download VPN
- Try again is offered when Prowlarr's VPN proxy could not be changed; a VPN switch held up by setup names setup, not a backup; the VPN stays reported on when switching it off fails.

#### Upgrades
- **A step cut off before an upgrade is excused on the way back**, and a newer release's own failed step counts on a second try.
- A refused upgrade puts the monthly-finishing services back on the old release; one message names every job that can hold an upgrade, a drive move or an add back.
- The release copy kept on the SSD no longer offers the release that just failed.

#### Backups
- A Btrfs mirror is known by any of its disks, and the USB drive is checked from the mount table, when findmnt is slow.
- Proton folders are backed up only from the Steam in use; the settings backup takes every source setup lists; the weekly USB copy removes the old app settings copy first when the drive has room only for one.

#### Monthly check and system updates
- **A night that left an app broken still installs the security updates**, and a late update time no longer keeps the system updates from installing.
- A lock wait that gives up is reported, and the monthly check tries again the next night; a cut-off monthly check says what it was doing.
- An app's card shows its unfinished update, not an older one; a night that installs nothing still says a restart is needed; the System tab's daily look runs without Docker or the media drive.

#### Family Nest
- **A restore is refused when the folder's drive has no room for it**, and setup offers the restore on a paired server whose backed-up folders are missing.
- Setup's restore is marked running before its job starts, its old restore ends when pairing anew, and the page settles it by its lock; a folder holding only empty folders counts as empty.
- Switching Family Nest off stops its jobs at work.

#### Drives and recovery
- The Drives page's setup runs count every failed step; an added drive that was away at setup says how it gets mounted.

### Bug hunt fixes, round 10

#### Add apps and the dashboard
- **A Media folders change cut off by a restart raises an alert** without the page being opened, and a change at work marks an app's pause as maybe expected.
- Steam on your TV stays off the Add list on Arch without multilib, and says to switch it on and run install.sh.
- The Family Nest page's jobs wait while a Drives job waits to be finished, and every unfinished job names what finishes it; the page can see folders under /home.

#### Setup, logins and media
- **Setup waits at most an hour for each answer** at the first pages, the "found on this PC" menu, the newer-release question and the retry questions, so it never holds its lock for good.
- A retried step runs while an update waits for a restart; settings copied in a run stopped before the approval are removed.
- Connecting the apps waits for Seerr's login that setup still has to make, also when tried again alone, and leaves the music listener to the Music step; a waiting login is tried again once its administrator's login is right.
- Copying a folder in again copies its files back when their library folder is gone.

#### Download VPN
- The VPN's state is read from qBittorrent's Compose file, so switching it off works while qBittorrent fails to start; a slow Prowlarr no longer raises a false "not switched" alert.

#### Upgrades
- **A due release that finishes a stuck update is started by the night's stop step**, not by the night itself, so the upgrade is not refused as busy.
- The services that finish a monthly update may name a newer release without blocking setup, an add or an upgrade.

#### Backups
- **Nextcloud's failed backup fails the night** when it is the only app; the weekly USB copy says when a failed copy leaves no app settings on the drive.
- Proton saves are taken from the Steam signed in to last, chosen at backup time; media apps added back get time for a nightly backup before it is called stale, and setup no longer resets that time.

#### Monthly check and system updates
- **The system updates wait while an app's update is put back**, and give way to setup before installing and restarting.
- A cut-off monthly check keeps its notes; the update report is closed when the monthly check puts an app back; the app that could not be opened again is named.
- grub-btrfs counts only with its menu service running, openSUSE's sdbootutil boot menu is accepted, and the boot-menu snapshot is named as the OS recovery backup.
- Installs that start late keep the hour of night, and the page says when the system updates are really tried again.

#### Family Nest
- **Setup's restore brings back the folders whose places exist** and says plainly which, or that none, were left out; a restore under a drive that is not mounted is refused.
- The new-server restore question is asked only on a Linux new to the server, also after a run cut off; a "no" keeps a running restore's result.

#### Drives and recovery
- The heartbeat and phone alerts keep ticking through a drive check; Try again keeps the apps stopped when its last copy fails; a drive given up passes over a step that was already failing.

### Bug hunt fixes, round 11

#### Add apps and the dashboard
- **The Family Nest page's jobs run during backups and app updates**; they wait only for an upgrade, a drive move or a Drives page change.
- Steam on your TV is offered only where the repositories have it, and says what to switch on; a refused add names every job that holds the shared lock.
- The VPN switch, the TMDB key and the download sources are refused while a job is unfinished; another add's failure no longer marks a card Not finished; an add stays at work when systemd answers slowly.
- The Drives PIN dialogs ask to unlock again once the unlock ran out; an app's alert during the Immich or USB copy says it may be expected.

#### Setup, logins and media
- A question left unanswered ends setup without keeping the window open another hour; settings copied before the approval are removed however the first page ends.
- Copying a folder in again does not copy loose files back into the library.

#### Download VPN
- Setup restarts the VPN for a WireGuard file the dashboard could not set up.

#### Upgrades
- **A refused upgrade keeps the report of a release that was put back**, so the update night still does not try it by itself; an upgrade cut off before its first setup step changes nothing and is not put back.

#### Backups
- **The SSD's Immich database copies are pruned before the HDD copy**, so they no longer fill the SSD.
- The weekly USB copy takes the backups' lock for the app settings; their stale warning shows once a nightly backup ran since a change.

#### Monthly check and system updates
- **A chosen app version that fails its update is dropped**, so it is not tried again every week.
- System updates that were not started are reported with when they are tried next; an update time late in the night still installs them.
- The System tab promises a boot-menu snapshot only where the monthly night takes one; Limine's snapshots count only with its sync service on.

#### Family Nest
- **Backups to every nest wait while any nest's restore runs**, and the nest's backup timer starts only after setup's restore question.
- A restore that left folders out says "Restored in part"; a "no" to the restore question forgets setup's cut-off restore, which stays open while a folder it wrote is away.
- A family member change goes on while the other media app is down.

#### Drives and recovery
- An fstab folder written with a trailing slash is read as that folder; a kind's files are counted without another kind's folder inside it; giving up a stuck move starts the apps again.

#### Network shares and the home gateway
- **A media app held for an away share starts again** when Docker could not list its containers; the library slot must show the share's own folder, and the alert says when a share answers but is not in the library.
- The home gateway keeps its network-outage note until its start goes through.

## v2.0.0-rc.8

Leaner code and four more rounds of bug hunting (rounds 5 to 8): about 200 more real problems fixed, each with a test and checked again by a second review. No new features.

### Changed
- **Leaner code, same behaviour:** about 480 fewer lines of code (SlimJim), with nothing changed in what NekoServer does.
- **Choosing the disk Linux runs from says when that disk is kept in snapshots.** Seen on a real PC with CachyOS: Linux on Btrfs, with snapper taking a snapshot around every package update (Timeshift in its Btrfs mode does the same). The apps' part and the media's part are then folders inside what is snapshotted (`/var/lib/nekoserver`), so every snapshot would hold them too: files deleted later go on taking room until those snapshots are removed, and going back to a snapshot takes the apps and their files back to that day with Linux. The drive list, in the terminal and in the setup window, now says so with that disk, before it is chosen, and names the tool. Nothing is said where the folder is outside the snapshots (openSUSE, which keeps `/var` in a subvolume of its own, or a `/var/lib/nekoserver` made as a subvolume beforehand). Setup changes nothing about the snapshots themselves.

### Bug hunt fixes, round 5

#### Add apps and the dashboard
- **Try again stays after a failed add** when a later add is refused, an add cut off in its connecting steps shows **Not finished**, and Try again's tick starts from the saved choice.
- An add no longer says it still needs you for waits shared by every app; a running update is no longer called "interrupted".
- Check for updates, Join the beta and Neko's backup run are refused during a drive move or while a drive is away; the system updates count as an update job, not a backup.
- Share all shown works with hundreds of titles; Save on the Family Nest page works right after typing; Media folders shows the last result; each nest keeps its own restore point; a new PIN starts with no old lockouts; the Drives page and its jobs name a disk the same way.

#### Setup, logins and media
- **Setup stopped before approval puts the first page's switches back**, and remembers backup times only once they are approved.
- The first checkup runs once per setup; the backup count and the TMDB key are asked once.
- A Docker timeout during a login check is "not checked", never "refused"; a verified login stays verified; Seerr is given time to see a new quality profile.
- The nightly jobs wait, then postpone themselves, during a long Media folders copy; the extra-room timer leaves a waiting copy alone.

#### Download VPN
- Changing the VPN's kind sets qBittorrent up once, and a VPN that did not switch on says qBittorrent may be stopped.

#### Upgrades
- **A refused upgrade no longer stops the weekly security updates:** the update night runs them first, then tries the release again.
- Changes keep being saved into your own my-config.json after an upgrade from 1.x; Steam on your TV is offered on Arch and CachyOS once Steam is installed.

#### Backups
- The nightly app backup leaves out picture caches that apps rebuild, and names the app when it is still too big; the settings backup leaves Steam out when its folders are too big.
- The weekly USB copy goes on when a photo does not fit, and no longer calls app settings stale once the media apps are off; an app slow to stop gets the time it needs.

#### Monthly check and system updates
- **An app update checks the room it really uses,** on the app's own drive too, and an installed update whose apps reopen late is no longer called failed.
- Debian and Ubuntu: a cut-off dpkg is finished first and keeps changed settings files, apt's own list refresh is waited for, and lists that could not be downloaded are said.
- A needed restart is still said on a night with nothing to install; a night that ended during the wait is recorded; CentOS Stream and openSUSE Slowroll are handled as what they are.
- The waiting Immich version is kept when its release cannot be looked up; the media apps' connections are checked only after a media app update.

#### Family Nest
- **Setup stops and asks again when its Family Nest restore did not finish**, so the apps never start on a half restore.
- A warning when the nest's or library's Tailscale sign-in runs out; a waiting backup takes a newly pasted invite; the saved Recovery Kit is forgotten after pairing with a new invite; Seerr counts as gone once taken out.

#### Drives and recovery
- A mirror can take a replacement drive the same size as the lost one, and a Btrfs mirror that lost a drive is offered one.
- A drive move from another release's folder is refused; every switched-on timer starts again after a drive check; an added drive that is unplugged is never called finished.

### Bug hunt fixes, round 6

#### Add apps and the dashboard
- **Try again is never said to have added an app that still needs you**, and a Needs you card stays Needs you after a later setup run.
- Media folders shows fresh folders each time it opens; an alert is raised when a Drives or Media folders change ends badly, and an app alert during a move, add or media change says it may be expected.
- Family Nest: Save for a second member is not dropped, Share all shown sends every title, a slot that is not mounted says Not mounted, and adding a member waits long enough for the library and the sign-ins.
- Check for updates and Update now are refused while a drive is plugged in but not mounted; Steam on your TV is offered on Arch when Steam comes from Flatpak.

#### Setup, logins and media
- **Setup lets the backups' lock go while it waits for you** at any question or page, and the app logins step no longer holds it.
- A setup run stopped part-way is listed on the dashboard, and the dashboard's VPN choice is kept when setup stops before the approval.
- A busy Navidrome no longer marks the music listener's login refused.

#### Download VPN
- A VPN file given on the dashboard while another is being set up is kept, and slow Docker no longer hides the VPN card's buttons.

#### Upgrades
- An HDD setting changed to "unchanged" removes its unit; a newer release's failed steps stay off the old release's dashboard; an upgrade or add from the dashboard opens no "Setup stopped" window.

#### Backups
- **The weekly USB copy keeps 2 GB free** for the database copies and lists written after the photos.
- The settings backup leaves Steam out when everything together passes the file limit, and says Steam is too big rather than open; the app backup leaves out Jellyfin's downloaded pictures and names the app that is too big, stopping its count at the limit.

#### Monthly check and system updates
- **A server without apps gets its update nights and monthly check**, the backup copies included.
- A login that could not be checked no longer undoes a good update; an update stopped before its install says nothing changed; an app's own drive needs room only for its rollback copy.
- A glibc or systemd update restarts Debian and Arch; an app Docker keeps restarting counts as not back; a failed step after the system install is reported without a restart too.
- A Linux version past its end of support is said; the System tab says CentOS Stream gets its security fixes monthly; package lists are refreshed only on a night that may install.

#### Family Nest
- **A retried restore that cannot start yet stops setup**, and setup leaves a dashboard restore alone.
- A new pairing starts without the old nest's backup results; a member can be changed after Jellyfin or Navidrome is taken out.

#### Drives and recovery
- Move back checks for room first; a drive that Family Nest slots are mounted from is not checked; a Btrfs mirror is offered only disks as big as the one it lost.

### Bug hunt fixes, round 7

#### Add apps and the dashboard
- **An add from the Add apps page that ends badly raises an alert**, and its card and box agree once setup has run again.
- Family Nest is not offered on Arch until restic is installed; a backup card that never passed says Running or Failed; no Home item is raised for an app Docker did not answer for or that is still starting.
- With the one shared drive away, jobs that need it and the backup card's buttons are refused; Join the beta says it waits while a job holds the jobs' lock.
- Family Nest: the nest machine's help and invites stay while that machine is not on, and the page waits long enough for its state; a TMDB key pasted again while Jellyfin was busy is the one given.

#### Setup, logins and media
- **Setup waits as long as it takes for the lock it let go at a question**, and ends the run, rather than going on without the lock, when a monthly update is left unfinished.
- A TMDB key typed at the terminal is checked before it is saved; logins another run saved meanwhile are kept; two Jellyfin sign-ins no longer throw each other out.
- The music listener is made whenever Navidrome lacks it; a local media drive is known by its place, not its device name; a copy tried again reads whole files only when it copies.

#### Download VPN
- The dashboard's VPN choice is put back whenever setup stops; Prowlarr's proxy is set even when the connecting step does not run; the OpenVPN login is kept while an OpenVPN file waits to be set up.

#### Upgrades
- **A step that already failed before an upgrade no longer fails it**, nor the way back; a folder without the release is told to check its tag out, not to pull.

#### Backups
- **A database copy that does not fit on the USB drive is left out** after the older ones are pruned, and the rest of the weekly copy goes on.
- Flatpak Steam's folders are backed up; Jellyfin's pictures stay in app backups unless there are too many files.

#### Monthly check and system updates
- **The update restart waits for a Family Nest restore**, and the system updates have time to wait behind the night's backups.
- Another apt or dpkg run is waited for before repairing dpkg; zypper's failed package script counts as an install that finished; the System tab's zypper waits for PackageKit's lock.

#### Family Nest
- **Setup's restore is offered again when the nest did not answer at first**, writes files again when run after being cut off, and stops setup when a retry skips the restore point.
- Restores have no time limit; the backup history is kept when the same invite is pasted again or only the nest's address changes; "Stop backing up" works while a backup waits to try again.

#### Drives and recovery
- A cut-off "Stop using this drive" is finished by setup run again; an added drive is finished when setup fails on a step that is not the drive's.

### Bug hunt fixes, round 8

#### Add apps and the dashboard
- **Home says "Docker is not answering" after five minutes** instead of "Everything looks good", and sends one alert with the command that restarts it.
- Steam on your TV no longer stays on "Needs you": the tests it cannot run from the dashboard are left for setup; an add's alert follows the card of the last add, and a step that was failing stays failing after the next setup run.
- On Arch, adding Movies or Photos goes on without new video drivers, and the advice to run setup says which switch to turn on.
- "Install at the next update night" names the real date and time; a cut-off app restart is tried again until its containers start; the SSD check is short enough for every dashboard button and for Ask Neko; Join the beta says the job at work must end within 3 hours.

#### Setup, logins and media
- **Setup ends the whole run when it cannot take its lock back after a question**, and the finishing page's wait ends after an hour, in the window's question too.
- Logins are kept when the admin check was slow; the TMDB key is given again when another job took its file meanwhile; "Nothing was changed" is said when this PC could not be looked at.
- The media step goes on when the library drive drops during a copy.

#### Download VPN
- The dashboard's VPN choice is put back exactly as it was when setup stops; Prowlarr stays on the VPN while qBittorrent still runs behind it; a server that never had the VPN is not told Prowlarr's searches fail.

#### Upgrades
- **A drive move or home address change passes a step that was failing before it**, and a step that was only cut off before an upgrade counts against it if it fails; setup brings the release folder up to date with a checkout of the release, not a pull.

#### Backups
- **Every Steam folder in the home is backed up**, Flatpak beside an old native one, and a Steam folder moved to another disk with a link; when the settings backup holds too many files, the bigger part is named.

#### Monthly check and system updates
- **The monthly check is never reported as an undone update**, and neither is an app's update while it runs or when it changed nothing, nor a night where a later app failed untouched.
- A due NekoServer release starts even when an app's update failed; a night that waited past its end for another job is recorded, not failed; the restart waits for a restore from any Family Nest.
- The system updates start only with an hour of the night left, record why they waited, and say they wait for the next update night; images an app's pins name are kept when cleaning downloads; CachyOS and realtime kernel updates say they need a restart.

#### Family Nest
- **A restore of setup's that was cut off keeps newer files when tried again**, and setup refuses its restore while the dashboard's restore runs; setup tells a restore that never reached the nest from an unfinished one.
- A backup waiting to try again ends when its nest was forgotten during the wait, and does not send the old nest's folders to another family member paired in its place.

#### Drives and recovery
- A cut-off drive add or release is finished as the live job does; setup goes on without an unplugged extra drive that holds nothing; a step ended by an unfinished update is recorded as failed.

## v2.0.0-rc.7

Fixes from testing rc.6 on the test machines, from the owner's reports, and from four rounds of bug hunting through the code: about 190 real problems, each fixed with a test and checked again by a second review.

### Fixed
- **Add apps no longer says "Installed" when the add failed.** An app counts as installed only when its setup step did not fail, and a card shows **Not finished** with **Try again** (or **needs you**) after an add that ended that way, until a later add or setup run ends well.
- **Add apps never offers Try again for a part it cannot add.** Phone alerts, outage warnings and Ask Neko say to run `sudo bash install.sh` in a terminal on the server; the download VPN points to its card on Your apps.
- **New episodes of a show already in Jellyfin appear.** The folder watch does not see inside a show's season folders, so the streaming sync now also runs every 10 minutes.
- **The login check waits for an app whose container restarts.** On a retry, Docker can say for a moment that Jellyfin is not running; setup now waits for it to run again instead of giving up.
- **Add apps can add the first app of a server set up without any.** It gets a strong password made for it, as later apps do, instead of "run setup in a terminal".
- **Try again keeps the tick you chose.** After a reload, an add that was cut off is tried again with the same "Also find and download new ones" or Big Picture choice it was started with.
- **Add apps shows an add at work as running.** The page took the add's service for stopped while it worked, showed "stopped part-way" and could offer Add again.
- **Going back after a failed upgrade removes the streaming watch the newer release added**, so the older release keeps no watcher for a removed service.
- **A second Add while one runs no longer replaces the running add's report** on the page.
- **Fedora and RHEL restart after a system update that needs it.** The update now decides by the same rules as the System tab, so a new kernel is started.
- **A system update never restarts the computer after the night has ended.** When installing took it past the night, the restart is left to you, and the dashboard says it is needed.
- **Debian and Ubuntu: security updates that need a new package are installed, and a failed check is said.** The weekly update lists them with the same rule it installs with, and an APT check that fails is a failure, never "No security updates are waiting".
- **A restart after system updates that could not be scheduled is said.** The job no longer promises a restart in a minute when the request failed, and it still names the apps that stayed down.
- **System updates wait when Docker does not say which apps run.** Without that list nothing could check that every app came back, so nothing is installed that night.

### Bug hunt fixes, by area
The fixes from four rounds of a bug hunt through the code, each a real problem with a test.

#### Add apps and the dashboard
- **An add that did not finish is never shown as installed.** Steam that needs you shows **Needs you**, an add cut off by a power cut shows **Not finished**, and **Try again** starts from the beginning with no stale "Step N of M" or earlier log.
- **Add, Upgrade, Update now and Restart wait for an unfinished Drives page change**, a missing drive, or a check or add still at work, and say why.
- A PIN chosen at the Ask Neko step works at once; an old wrong-PIN lockout no longer comes back after a restart.
- "All off" and "Apply to all" on the lights no longer time out, and one missing light no longer makes the others resend every 10 seconds.
- **Join the beta** says when a release check is still running; a release that was put back is not shown as "installs by itself"; a failed way back no longer shows "An upgrade is at work" for good, and names the folder to go back to.
- Photos switched off in the settings can be added again; a monthly check still at work is not called stuck; app alerts during an upgrade or backup say "this may be expected".
- Phone alerts now also go out for extra drives, the time zone, the backup place, setup problems, and a paired nest that has backed up nothing after a day.

#### Setup, logins and media
- **Setup run over SSH prints the tunnel tip** instead of guessing a screen; the finishing page's buttons work through the tunnel.
- Continue unfinished setup runs only the steps left; `--config FILE` works on a fresh PC; a missing apps drive says "connect it", not "run setup again"; a 1.2.x server updated by hand is offered the update review, not a stopped setup.
- **Login checks are fairer:** a slow or restarting app is waited for, not marked as needing setup; Seerr finished by hand can be checked; Basic sign-in in Sonarr, Radarr, Lidarr and Prowlarr is accepted; a failed account creation advises a retry.
- A pasted TMDB key is checked with TMDB, kept until it is given, and its warning goes when streaming is switched off.
- Copying a folder again copies new files; the library drive keeps room free; downloads that still land on a full drive are said; leftover links to a removed Seerr are named.

#### Download VPN
- **The VPN switch is reliable:** a second press waits its turn, a running backup is waited for, a switch that did not take effect raises an alert, and qBittorrent keeps running until the VPN image is in.
- Prowlarr stops using the VPN proxy when the VPN goes off (and a proxy of your own is named); the newer of two VPN files is kept; a slow Docker shows on the card instead of a crash.

#### Upgrades
- **An upgrade never starts over unfinished work:** a kernel update waiting for a restart (on every Linux family), a Drives page change, or a monthly update the newer release must finish first.
- A failed release keeps its tag after a resume; a failed way back is never closed as "passed"; a refused new setup no longer runs the old one; an expired Tailscale sign-in no longer puts a release back.
- A cut-off upgrade is finished when a late drive comes up; apps added on the dashboard stay in my-config.json after an upgrade; a git clone is recognised as one; the update night tries again a release whose upgrade changed nothing.

#### Backups
- **A backup job never hangs or hides a failure:** an encrypted copy ends when the drive fails mid-copy, a resume that fails is in the night's report and names the app, and both snapshot errors are kept.
- Jobs start after Samba and Docker after a boot; a drive too full keeps the older backups; a job done in part each night within its time is not called overdue; a stale Nextcloud database dump is said.
- The weekly USB copy unmounts a desktop's own mount of an exFAT drive first; a read-only films-only drive no longer stops the nightly backups.

#### Monthly check and system updates
- **A cut-off monthly check gets its next nights,** keeps its notes, and its reason reads correctly; a retry never lands on the weekly update night; a step only a person can finish (like Finish Seerr) no longer blocks every run.
- **System updates are safer:** they restart only within the night and by the System tab's rules, never after a failed boot-files step, wait for Family Nest up to 20 minutes, survive Docker restarting, wait for a busy apt or dpkg, and finish a cut-off dpkg first.
- Security updates run even when an app update failed; kernel security updates are found; zypper's restart answers count as success; the System tab names what it installs and which list it could not read.
- Update now reports a failure before its run begins and is never recorded as passed when it installed nothing; apps switched off leave the Updates page.

#### Family Nest
- **A home is told when its backups leave folders out** (a drive not connected) or a nest has none chosen; a backup with skipped files still counts; Back up now is refused during a restore and works on a second nest.
- The first nest can take a new invite; each nest has its own Recovery Kit file; restore goes into folders still there; the page keeps updating while a later nest works.
- On the nest: no slot is made while the media drive is away, a slot cut off while being made is removed (and nothing else), and slot use is never shown as 0 % when it could not be read.
- A family member can be removed once Jellyfin or Navidrome is gone; the family library waits for Tailscale.

#### Drives and recovery
- **A Drives job refuses up front** when an update, upgrade or move is unfinished, when another drive is mounted inside the drive, or when the drive is connected twice; uninstall waits for an unfinished change of drives.
- A move undone after a failure starts the apps again, keeps what it stopped across Try again, unmounts a busy drive before giving it up, and waits 90 seconds for a slow drive after a power cut.
- A move with a setup problem, a mirror rebuild that is not whole, and an erase stopped part-way are shown as warnings with the right words; a repaired Btrfs pool keeps its own layout.
- Ctrl+C or a dropped SSH connection no longer leaves the server stopped during a move; the recovery menu stops NekoServer's timers while it checks a drive.

## v2.0.0-rc.6

A fix for upgrading to rc.5, found by the soak on the Fedora test server.

### Fixed
- **An app that restarts in the middle of its login check is waited for and checked again.** During an upgrade Jellyfin can restart while setup checks its login; the check gave up at once, so the upgrade counted the step as lost and put the previous release back. It now waits for the app and tries again, up to three times. A wrong password is still said at once.

## v2.0.0-rc.5

The fifth release candidate: the Add apps page, streaming in Jellyfin fixed end to end, and the fixes the rc.3 and rc.4 soak found.

- **Fedora and RHEL: the System tab says whether a restart is needed.** It asks `dnf needs-restarting -r` (setup installs dnf5-plugins on Fedora, dnf-plugins-core on RHEL), and without it compares the installed kernels with the running one, instead of saying "not known".
- **Fedora and RHEL: each waiting update shows the version it replaces.** `dnf check-update` names only the new version, so the installed ones are asked of rpm in one call; a new package still shows none.
- **The dashboard can keep the download VPN's file.** Giving the file on the Apps page failed with "Read-only file system": the control service may write only to listed folders, and the VPN's was not one. Setup now makes and lists that one folder when the download apps are on.
- **The dashboard can keep the TMDB key for streaming in Jellyfin.** The card "Streaming in Jellyfin needs a TMDB key" on Your apps always failed with "Is it connected?" (since 1.2.3): the key went into the secrets folder, where the control service may not write. It now waits in a private folder of its own, `secrets/streaming-key`, which setup makes and lists when streaming in Jellyfin is set up; a key left at the old place is still taken, and a server whose setup has not made the folder yet is told to run the upgrade or setup again.
- **Needs attention says when streaming in Jellyfin has no TMDB key.** Films and shows the server doesn't have keep loading until it has one; the alert (sent to the phone too) says how to get the free key on themoviedb.org and that it is pasted on Your apps, and its guide leads there.
- **Films and shows found in Jellyfin's search appear, with their posters, and play.** The plugin's own quick scan often missed what a search wrote into "Streaming films" and "Streaming shows" (always, when the two libraries were made while empty), and added the rest without posters. NekoServer now watches the two folders and, a few seconds after the plugin wrote something, asks Jellyfin to scan that library when a new film, show or episode is missing or has no poster (at most every 20 seconds per library; it looks once more a minute and a half later, for the rest of a show's episodes). Setup also has Jellyfin scan every library once when it makes the two libraries, or when one lists nothing while its folder holds titles.
- **Add apps on the dashboard.** A new page lists every app and extra of setup's first page, says what each needs and whether it is installed, and its **Add** button (with the PIN) runs setup for one you left out, connected to the other apps, with its progress on the page; before, that took `sudo bash install.sh` in a terminal.
- **Apps added later are connected too.** An app added on the Add apps page, or by a setup run from the dashboard, was installed but not connected to the others (Lidarr had no download client or music folder): the connecting step now records which apps it connected and connects any new one.
- The tests never touch the computer they run on: a guard stops any test that reaches the real systemctl, Docker, package managers or system folders, and the tests that did are sealed off.
- Code nothing used is gone: two unused setup files (before_install.py, extras_page.py), a few functions only their own tests called, and an unused dashboard picture.

## v2.0.0-rc.4

A fix for upgrading to rc.3, found by the soak on its first day.

### Fixed
- **An upgrade no longer goes back because of a switched-off Steam option.** On a server without a desktop, "Steam on your TV" switched off was recorded as "not available on this system" instead of "skipped", so the upgrade's check counted the step as lost and put the previous release back.

## v2.0.0-rc.3

The third release candidate: the family sharing features, system updates, the optional download VPN, SELinux support, tighter rights for every app, and a clean-up of code nothing needs any more.

### Added
- **Family Nest: the nest as its own Tailscale machine.** The backup service runs in a Tailscale machine of its own (`<server>-nest`), so a family member is shared that machine and reaches the backup service and nothing else of the server.
- **Family Nest: more than one nest.** Your backups can go to up to four family members' servers, each with its own folders, times, restore points and Recovery Kit.
- **Family Nest: bring back one file.** Look inside a restore point, folder by folder, and bring back a single file.
- **Family Nest: "What *name* can see"** on the backup card, and **the person keeping the backups is told** on their dashboard and phone when a family member's backups stop for three days.
- **The family library.** Films, shows and music shared with family members through a second Tailscale machine (`<server>-library`): their own logins, only the titles you choose (one by one, everything, or everything except some), requests through Seerr that you approve, a quality limit and a *Family picks* playlist.
- **System updates.** Linux's own updates are installed by NekoServer: security fixes every week on the update night, everything else on the monthly night, never a new Linux version by itself. On Arch and other systems that update as a whole, only after a snapshot you can start from the boot menu.
- **Downloads through a VPN (optional, off unless switched on).** qBittorrent's whole traffic and Prowlarr's searches can go through any provider's WireGuard or OpenVPN file, with a kill switch. See DOWNLOAD-VPN.md.
- **Fedora, RHEL and openSUSE with SELinux enforcing.** Setup adds the file labels, ports, switches and small policy module NekoServer needs, instead of asking you to switch SELinux off; the uninstaller removes them again.

### Changed
- **Every app runs with the fewest rights it needs.** Containers drop their Linux capabilities (the few apps that need some get only those), Nextcloud and Immich run with no-new-privileges, qBittorrent sees only the downloads folders, Byparr sits on a network with Prowlarr alone, NekoServer's own services run sandboxed, and the alerts run as their own user.
- Shared folders require SMB3 with signing; qBittorrent's UPnP is off; Samba and Caddy are installed only when they are used.
- The home-address check (every five minutes) and the System tab's daily update check run in the background program, no longer in Python.
- Clearer words in setup and on the dashboard, and the guides call the two sides of Family Nest by their role.
- Release downloads leave out the tests, lab tools and documentation pictures (14.6 MB to 10.2 MB), and the dashboard's cat animations are a fifth of their size (6.3 MB to 1.1 MB).
- The TV option is now called "Steam on your TV", no longer needs Movies and shows, and asks whether Steam starts in Big Picture.

### Fixed
- **Family Nest starts on a server upgraded from rc.2.** Setup took the nest's own older container for another program on its port and refused to start it.
- **A settings file without a photo backup schedule gets the weekly one everywhere.** The dashboard's settings, the setup window and the job check took it for the old daily schedule.
- A Family Nest restore onto a system with SELinux no longer reports every file as an error.
- Image downloads are tried again when the registry drops the connection.

### Removed
- Code that only helped servers older than 1.2.0, three background-program commands nothing started (`archive`, `copy`, `database`), and backup-card code nothing used.

## v2.0.0-rc.2

The second release candidate: what 1.2.8 brought, and the two problems the rc.1 soak found. Nothing else new.

### Added (as in 1.2.8)
- **A progress bar for Upgrade NekoServer**: the step it is at, and how many parts of the background program are compiled.
- **A ready-built background program with each release.** Setup takes it when it was built from exactly the files downloaded (every file checked), in seconds instead of about ten minutes of compiling; otherwise it compiles as before.

### Fixed
- **The host backup no longer fails on a server with nothing to share.** With no media apps setup writes no Samba settings, but the backup asked for them whenever Samba was installed, and failed every night (found by the rc.1 soak).
- **The daily update check no longer fails on a server without apps.** It said "No maintenance applications selected" every day, and missed new NekoServer releases with it (found by the rc.1 soak).
- **Setup names the release the server really runs**, and **an upgrade finishes a stuck monthly update first** (as in 1.2.8).
- An upgrade no longer says "it builds the background program" when it takes the ready-built one.

### Licence
- **NekoServer is now free software under the GNU GPL, version 3** (LICENSE). Until now the project had no licence, which legally meant nobody could copy, change or share it.

## v2.0.0-rc.1

The first release candidate of 2.0.0: the four fixes still due, and nothing new.

### Fixed
- **A monthly check that did not finish is said on the dashboard.** One stuck for hours (tried again every hour, with the nightly backups and setup waiting for it) showed nothing; its row on Backups now fails with the step it stopped at and what waits for it, and Needs attention lists it.
- **The three monthly snapshots kept are of three different months.** A monthly check run again in the same month (by hand, or on the next nights after a failure) pushed earlier months' snapshots out; it now replaces that month's.
- **An upgrade cut off while it was being undone is finished.** The next start could close it on the newer release with its services already removed. And the older release's setup now gets its own settings file on the way back, not the newer release's.

## v2.0.0-beta.4

Help with Family Nest's Tailscale steps, tested between two Tailscale accounts. Still a beta.

### Family Nest
- **Help with the Tailscale steps, in your own names.** The slot's card on the nest says the two steps (share the server with the family member's Tailscale login, which they must accept; add the access rule, with a Copy button) with links to Tailscale's admin console. The other server's backup card says how to accept the share, with a link to Machines. **Test the connection** says which step is missing: "Step 1 is missing" (the share is not there or not accepted) or "Step 2 is missing" (the access rule).

## v2.0.0-beta.3

Family Nest works end to end on real servers, and about 80 fixes from testing it on two of them and from a review of the code. Still a beta.

### Family Nest
- **The buttons work on a real server**, and so do saving, restoring and the Recovery Kit (the web server dropped the page's fields).
- **It runs on Debian 12**: setup installs restic 0.18.1 from restic's own releases, checked against its published checksum, when the system's is too old.
- **A slot keeps the room it promises** (formatting gave the room back to the drive), suggested sizes fit the drive, and a full slot is tidied (what a backup that did not fit left behind).
- **Backups say what really happened**: a nest switched off is "lost connection, trying again", not "your backups are gone"; this server's own full disk is not "the nest is full"; skipped files are listed; progress no longer sits at 100% while the upload goes on.
- **Backups go on through hard times**: a long first backup is not given up after 20 hours; a nest whose Tailscale address changed is followed; a slot not mounted yet is waited for; a stale lock is cleared; a daily time after 23:50 runs.
- **Restoring is safe**: the apps start after setup's restore (not on half-restored folders); a failed restore never leaves empty folders backed up; a folder of a missing drive, or a system folder, is never restored onto the system disk; the restore question is asked again until answered.
- **The page keeps what you type**, shows the folders you chose, follows a backup you start, and forgets the Recovery Kit and invites when it locks.
- **The guide is honest about the nest's own key**: the person who keeps your nest can't open your files from their dashboard, but their server holds a key to remove old backups. Choose a nest you trust.

### Monthly check, updates and upgrades
- **A monthly check that fails no longer stops every app every hour**: it starts them again and closes its record, so backups and setup are not held back. Byparr's health check no longer fails the check after every restart.
- A failed night is reported with its next night; one app that will not start no longer leaves the others stopped; an app has two minutes to stop for the nightly backup.
- An upgrade that was put back is not tried again every week; an upgrade waits for the backups' lock, needs room on the SSD, starts only while the night lasts, and a second start no longer marks the running one failed.
- Numbered betas everywhere: release folders are matched exactly, a mistyped beta tag is never taken for the release, and **Join the beta** works before the first release check.

### Setup and the dashboard
- The setup window and the terminal agree: the same default buttons (the safe answer for a lost drive, a NAS password, a restore), the failure card's words, and an optional step that failed shows as needing a look.
- The dashboard's PIN: a program on the server can no longer pose as a Tailscale device to use up every device's tries, wrong PINs are remembered over a restart of the control service, and Ask Neko cannot be kept busy without the PIN.
- On a beta, the Help guides keep their ready-to-copy commands and the support file names the version.

## v2.0.0-beta.2

### Added
- **Join the beta from the dashboard.** **Join the beta** and **Leave the beta** on the Updates page's NekoServer tab, with the PIN, as in 1.2.4. The choice is kept on the SSD and read first, so a server that joined the beta on 1.2.4 is offered beta.3 and the release candidates after this upgrade too.
- **Family Nest: a slot can be made bigger or removed.** On the nest, under each slot, **Change size or remove**: a slot grows while it stays in use (the new room set aside on the media drive at once), and is never made smaller. Removing one asks for its name, stops its login at once and deletes it with its backups; it waits while a backup or the daily tidy-up is at work. The family member enters the new size under their own settings, so their page measures against it. Before, nothing could change a slot, though the page said "Make the slot bigger" and "Remove the slot and make a new one".

### Fixed
- **The Family Nest page follows a backup you start.** After "Back up now" it looked once, too soon to see the job, and then stopped: it showed the last backup's "Backed up" through the whole new upload. It now keeps looking for a minute after any button that starts a job, and for as long as the job runs.
- **Family Nest's progress no longer says 100% while the upload goes on.** restic counts what it has read, not what has reached the nest, so with an upload limit the page showed 100% for the whole upload. Once everything is read, it now says the rest is on its way. The page's lists of skipped files and of folders that are gone were also always empty; they show now.
- **The Family Nest page keeps the folders you chose, and restore works.** The Folders box showed empty after a save, so pressing Save again backed up nothing; and every restore point showed no folder to restore.
- **The Family Nest page shows the slot's size.** It said "601 KB of ? GB used" for a 2 GB slot, and "New size (GB), now ? GB" on the nest.
- **Family Nest works on Debian 12.** Debian 12's restic (0.14.0) is too old for Family Nest, which needs 0.16.0, so the dashboard refused every slot while setup said "ready". Setup now installs restic 0.18.1 from restic's own GitHub releases when the system's is too old, after checking it is the published file.
- **Family Nest's buttons work on a real server.** The dashboard's web server did not pass the page's fields on, so making a slot was refused with "Give the slot a name" (with a name typed in), and pairing, saving, restoring and the Recovery Kit were refused the same way. Only the tests, which skip the web server, worked.
- **No more "family_nest is not a setting NekoServer knows" warning.** Switching Family Nest on saves the answer under `family_nest`, and every setup after that warned about it. A mistyped one is still caught ("Did you mean family_nest?"). Found while testing the beta on a laptop.
- **Family Nest: switching off "keep family backups" stops the backup service.** With backing up to a nest still on, it kept running, so family logins still reached the slots. The slots and their backups are kept for when it is switched on again.
- **Family Nest on a server that both keeps a nest and backs up to one:** this home's backup and the nest's own work (mounting the slots, the daily tidy-up) now run in jobs of their own. Before, a backup waiting hours to try again held up the tidy-up, and a failed backup skipped it.
- **Saving the Recovery Kit on a FAT or exFAT USB key** (most sticks) no longer fails: the kit's file was written the way NekoServer writes its own files, with a permission change those filesystems refuse.
- **Family Nest at start-up:** the slots are mounted before Docker starts without trying to start the backup service too early (which failed the job at every start); the backup service is started by Docker, and again by the 10-minute check when Tailscale came up later.
- **Every fix of 1.2.3 is in the beta too** (see v1.2.3 below): upgrades from the dashboard finish connecting the apps, streaming and its TMDB key after an upgrade, deleting films and shows in Jellyfin, an upgrade with a backup switched off, and the dashboard's **Add them** and TMDB key buttons.
- **A server on a beta is offered the next one.** The code now knows which beta it is (2.0.0-beta.2, not only 2.0.0), so a server on 2.0.0-beta.1 is offered 2.0.0-beta.2, then 2.0.0-rc.1, then 2.0.0. Each beta keeps its own folder on the SSD (`installer/releases/v2.0.0-beta.2`), so a beta that fails its check puts the one before back, as a release does.
- **The Family Nest page no longer says "switched off" when it is on but waiting.** On a server not yet signed in to Tailscale, setup leaves Family Nest for later, and the page said to switch it on. It now says it waits for Tailscale and to run setup again once signed in.

## v2.0.0-beta.1

**Use 2.0.0-beta.2 instead.** The `v2.0.0-beta.1` tag was made from `main` (1.2.1), not from the beta, so it holds 1.2.1's code. No server is offered it (1.2.1 does not read numbered beta tags), and an upgrade to it by hand stops with "The download says it is 1.2.1", changing nothing.

A beta: Family Nest is a big change and will have bugs. It is tagged `v2.0.0-beta.1` and offered only to servers on the beta channel. Each later beta gets the next number (`-beta.2`, `-beta.3`); a tag is never moved or reused once pushed.

### Added
- **Family Nest: backups at a family member's server.** Switch it on on setup's first page (Optional extras) on both servers. The folders you choose are backed up every day, encrypted by restic, to a family member's NekoServer in another house over Tailscale, with no port opened on either router. In return your server keeps room for theirs. Everything is on the dashboard's new **Family Nest** page (it asks for the PIN). Guide: [FAMILY-NEST.md](nekoserver/FAMILY-NEST.md).
  - **Slots with a fixed size.** The nest makes a slot per family with a size in GB; the room is set aside on the media drive and can never grow past it. An invite (one line, shown once) pairs the other server. The page shows the Tailscale access rule that lets only that family reach the backup service.
  - **Backups can't be erased from the family's side.** The backup service is append-only; only the nest removes old restore points, by its own daily/weekly/monthly rule, after a dry run that lists exactly what goes, never while a backup is coming in.
  - **Clear states.** Looking at files, Uploading, Waiting to retry, Backed up, Backed up with some files skipped, Failed. The last successful backup changes only once the nest confirms the restore point. A cut-off backup is tried again by itself (2 minutes up to an hour apart, 8 tries, also after a restart). A full slot or a refused login is said at once, and the earlier backups stay safe. At 95% both servers say the slot is nearly full.
  - **Connection test** that tells apart a nest that is offline, a backup service that does not answer, and a refused login, and says whether the connection is direct or through a Tailscale relay.
  - **Upload speed limit** in Mbps, so a backup leaves room on the home's internet.
  - **Restore** of any restore point into a new folder, checked file by file.
  - **Recovery Kit**, saved encrypted with a passphrase on a USB key (or kept as a line of text), so a new server can get the backups back.
- **Restore from a Family Nest during setup.** On a server that replaces a lost one, setup asks right after Tailscale and the drives, before the apps: choose the USB key with the Recovery Kit from a list (and type its passphrase), or type the kit. Setup pairs, tests the connection, lists the restore points and restores the chosen one into the folders' places in the background, never over files that are there.

## v1.2.10

A safer upgrade to 2.0. When this server upgrades to the next release, it is this release's own upgrade program that runs the new release's setup, checks the result and puts the old release back if needed. So the upgrade to 2.0 follows this release's rules, not 2.0's. This release brings those rules up to 2.0's, so the upgrade to 2.0 no longer fails, or leaves the server needing you, for reasons that have nothing to do with 2.0. Let the update night install 1.2.10 (or press **Upgrade NekoServer**) before 2.0.

### Fixed
- **A step that only waits for you no longer fails an upgrade.** Tailscale signed out after its 180 days (and the steps that wait on it) counted as a step the upgrade broke: the new release was put back, the way back failed the same check, and the server was left needing you, with app updates and the monthly check stopped. Such a step now does not count, after the upgrade or after the way back.
- **A step that was already failing before an upgrade no longer fails it.** Phone alerts with the push site down, say: the upgrade failed on it, then the way back failed on it too. The upgrade now notes the steps that were failing before it began, and those steps failing again count neither against the new release nor against the way back. A step only the new release has still counts.
- **A setup refused before any step ran changes nothing.** When the new release's setup refused to start (a restart waiting after a kernel update, another setup running), the upgrade ran the old release's setup to put it back, which was refused the same way and left the server needing you. The upgrade now stops there and says the server stays on its release.
- **An upgrade that changed nothing is tried again.** A download cut off, a full SSD or a refusal was recorded like an upgrade that failed and was put back, and the update night then never tried that release again by itself. It now tries it again on the next update night. A release that really failed and was put back is still left to **Upgrade NekoServer**.
- **An upgrade waits for an unfinished Drives page change**, instead of setting up a release over drives half switched.
- **The services that finish a monthly update may name a newer release.** When the newer release finished a stuck monthly update for an upgrade and its own setup then failed or was refused, every later setup, Add and drive move refused, saying the server already runs the newer release.
- The way back keeps in its record which of the new release's services it removed, so 2.0 never takes the server for upgraded when a way back did not pass.

### Tests
- Setup for real upgrades from **v1.2.9** too.

## v1.2.9

Streaming in Jellyfin works again from start to end: the TMDB key can be given from the dashboard, the dashboard says when it is missing, and what you find in Jellyfin's search appears in its libraries with posters and plays.

### Fixed
- **The TMDB key pasted on the dashboard is kept.** On Your apps, the card "Streaming in Jellyfin needs a TMDB key" always failed with "The key could not be kept on the apps drive. Is it connected?", on every server since 1.2.3. The dashboard's control service may write to only a few folders on the apps drive, and the key went into the secrets folder, which is not one of them. The key now waits in a folder of its own, `secrets/streaming-key` (readable by root only). Setup makes it when streaming in Jellyfin is set up, and the control service may write to that folder and nothing else of the secrets folder. A key left at the old place still reaches Jellyfin. If the folder is not there yet (setup not run since the update), the card says to run the upgrade or setup again instead of asking whether the drive is connected.
- **Films and shows found in Jellyfin's search appear, with their posters, and play.** The streaming plugin writes what a search finds into the libraries "Streaming films" and "Streaming shows" and asks Jellyfin for a quick scan of just those titles. That scan often missed them (always, on a server whose two libraries were made while empty), and what it did add had no poster or details. NekoServer now watches the two folders: a few seconds after the plugin has written something, it checks whether Jellyfin lists every new film, show and episode with a poster, and if not asks Jellyfin to scan that library, fetching what is missing (at most every 20 seconds per library; a minute and a half later it looks once more, for the rest of a show's episodes). Setup also has Jellyfin scan every library once when it makes the two libraries, or when one lists nothing while its folder holds titles.

### Added
- **Needs attention says when streaming in Jellyfin has no TMDB key.** Until it has one, films and shows the server doesn't have keep loading and never play. The alert (sent to the phone too) says how to get the free key on themoviedb.org and where to paste it (Your apps, the card "Streaming in Jellyfin needs a TMDB key"); its guide leads there.

### Changed
- **NekoServer is now free software under the GNU GPL, version 3** (LICENSE). Until now the project had no licence, which legally meant nobody could copy, change or share it.

## v1.2.8

Upgrades say how far they are, mostly skip the long compile, and setup no longer says a server is upgraded when it is not.

### Fixed
- **Setup says which release the server really runs.** After `sudo bash install.sh --finish-update` from a newer folder, setup's first page said "NekoServer 1.2.7 is set up on this PC" while every service still ran 1.2.4, and did not offer the update. `--finish-update` points only the three services that finish a monthly update at the newer release; setup took the newest release any service named. It now takes the release most services run, so it says 1.2.4 and offers **Review this NekoServer update** first. Found on a real server.
- **An upgrade finishes a stuck monthly update itself.** A monthly update that its own release could never finish (1.2.4's Byparr health check, fixed in 1.2.5) blocked every upgrade, including the one with the fix: "An app update or the monthly check is not finished yet". The upgrade now lets the new release finish it first, as `sudo bash install.sh --finish-update` does by hand, and then goes on. If it cannot be finished, nothing else changes.

### Added
- **A progress bar for Upgrade NekoServer.** The NekoServer tab shows the upgrade's stage (downloading, the background program, setting up, checking) and, while the background program is compiled, how many of its crates are done of those Cargo.lock holds for the build. The upgrade's log says it too. It shows from the next upgrade on (the dashboard doing the upgrade to 1.2.8 is the older one).
- **The background program comes ready-built with each release.** CI builds the static runtime from the release's tag and attaches it to the release with its build record. Setup uses it only when the record names this release and the static build, the program's checksum is the record's, and every source file's checksum matches the folder setup runs from; otherwise it compiles it as before. This skips most of an upgrade's 13 minutes. See RUST-RUNTIME.md, "The release's ready-built runtime".

### Tests
- Setup for real upgrades from **v1.2.7** too.

## v1.2.7

Three fixes to the monthly check and upgrades, found while testing 2.0.0.

### Fixed
- **A monthly check that did not finish is said on the dashboard.** One stuck for hours (tried again every hour, with the nightly backups and setup waiting for it) showed nothing; its row on Backups now fails with the step it stopped at and what waits for it, and Needs attention lists it.
- **The three monthly snapshots kept are of three different months.** A monthly check run again in the same month (by hand, or on the next nights after a failure) pushed earlier months' snapshots out; it now replaces that month's.
- **An upgrade cut off while it was being undone is finished.** The next start could close it on the newer release with its services already removed. And the older release's setup now gets its own settings file on the way back, not the newer release's.

### Tests
- Setup for real upgrades from **v1.2.6** too.

## v1.2.6

The monthly check and upgrades recover well on a slow or busy server, and the dashboard's PIN is harder to wear down.

### Fixed
- **A monthly check that fails no longer stops every app every hour.** The monthly check installs nothing, but a failure was undone like a failed update: every app stopped and its data put back from the snapshot, every hour, until one try passed, and its record held back every backup and setup. It now starts the apps again, says which one was slow, and closes its record.
- A monthly night that fails early is reported with its next night (the dashboard promised a retry that was never set); one app that will not start no longer leaves the others stopped; an app has two minutes to stop for the nightly backup, not 30 seconds.
- **Upgrades:** a release that was put back is not tried again every week; the upgrade's setup waits for the backups' lock instead of failing at random; it needs room on the SSD first; it starts on the update night only while the night lasts; a second start no longer marks the running upgrade as failed.
- **The dashboard's PIN:** a program on the server can no longer pose as a Tailscale device to use up every device's tries; wrong PINs and lockouts are remembered over a restart of the control service; one account has one count. Ask Neko cannot be kept busy without the PIN.
- **Setup:** the setup window highlights the safe answer where the terminal's default is no (a drive lost for good, a NAS disk's password); the failure card no longer contradicts "Retry this step now?"; an optional step that failed no longer shows as "completed".

### Tests
- Setup for real upgrades from **v1.2.5** too.

## v1.2.5

Moving between 1.2 and the 2.0 beta works both ways.

### Fixed
- **The monthly check and the update night no longer fail on Byparr.** Byparr's own image looks at its health every 15 minutes, and its first look comes before it is ready, so it said "starting" for 15 minutes after every restart. The monthly check and the update night wait 5 minutes for every app to be healthy, so they failed on it every time ("prowlarr was not ready after 5 minutes"), undid the night's work, and retried every hour, stopping the apps each time. NekoServer now gives Byparr a health check every 30 seconds.
- **A failed upgrade to the beta is put back cleanly.** The beta's setup points switched-off schedules (a music backup switched off, say) at its own folder, `/v2.0.0-beta.2/`. 1.2.4 did not read that as a release folder, so after a failed upgrade to the beta the put-back ended as "needs you" ("these services do not run 1.2.4"). 1.2.5 uses the beta's own rule for release folders.
- **An old download folder never sets itself up over the beta.** 1.2.4 read a beta's folder name as no release, so `sudo bash install.sh` in an old NekoServer-All folder would have set 1.2.4 up over a server running the beta. 1.2.5 refuses with "this server already runs 2.0.0-beta.x … run git pull". Old beta folders are also cleaned up like any other.
- **A release folder is matched as a whole path part:** "v2.0.0" was found inside "v2.0.0-beta.3", so its folders were kept for good.
- **A Jellyfin plugin download that GitHub turns away is tried again** (three times, 30 seconds apart), then left for the next run with the reason.

### Tests
- Setup for real also upgrades from **v1.2.4**. CI retries its download of the shell formatter, the release-name check reads numbered betas, the download-sources check no longer fails on sites Cloudflare blocks now and then, and no test reads the machine's own monthly-check record.

## v1.2.4 — (in progress)

The way to the 2.0.0 beta, and a button to join it.

### Added
- **Join the beta from the dashboard.** **Join the beta** (and **Leave the beta**) on the Updates page's NekoServer tab, with the PIN. Joining looks for the newest beta at once. The choice is kept on the SSD and wins over `my-config.json`, so running setup again does not undo it. Before, the only way was to edit `my-config.json` and run setup again.

### Fixed
- **Servers read the numbered betas of 2.0.0.** 1.2.3 and older read a tag such as `v2.0.0-beta.2` as no release at all and said "is not newer than this release", so no server could move to the 2.0.0 beta from the dashboard. Releases now rank 1.2.4 < 2.0.0-beta.1 < 2.0.0-beta.2 < 2.0.0-rc.1 < 2.0.0, in setup and in the dashboard, with the beta's own rule.

## v1.2.3 — (in progress)

Upgrades from the dashboard finish the job, and films and shows can be deleted in Jellyfin.

### Fixed
- **"Add them" for the recommended download sources, and Save for the TMDB key, work.** The dashboard's web service passed on only a fixed list of fields to the control service, and neither the answer nor the key was in it: both buttons were refused ("Add them, or not?"), so streaming had nothing to find after an upgrade. Found on a real server upgraded from 1.1.0.
- **An upgrade no longer fails because a backup was switched off.** A schedule switched off (the music backup, say) kept its files, still naming the old release, and the upgrade's last check, which wants every NekoServer service on the new release, failed on them and put the old release back. The kept files now name the new release; the schedule stays switched off. Found by upgrading a real server from 1.1.0.
- **An upgrade from the dashboard finishes connecting the apps by itself.** When an earlier release had left connecting the apps unfinished (1.0.0 could not add the sites behind Cloudflare), an upgrade without a terminal said "it asks you questions: run sudo bash install.sh in a terminal" and stopped there. It now makes the connections as a terminal run does, asking nothing: the download sources' answer kept or the recommended ones, and what only you can give (the TMDB key, a site's login) left for the dashboard.
- **Sites behind Cloudflare are not left out while Byparr is starting.** Byparr, started with Prowlarr, answers nothing until its browser runs, so the first such site in the list (1337x) was left out of Prowlarr. Setup now waits up to a minute for it.
- **Films and shows can be deleted in Jellyfin.** Jellyfin saw the films' and shows' folders read-only, so *Delete* failed. It now sees them writable, on a new install and after an upgrade. While a monthly update checks the apps, Jellyfin sees them read-only for those minutes, as Sonarr, Radarr and Lidarr do, so a rollback never leaves its database and the files disagreeing; its streaming cache stays writable.
- **An upgrade from the dashboard or the update night sets up the download sources.** Without a terminal, setup only checked the apps and left the download sources step for a terminal, so Byparr ran and Prowlarr never sent it anything: the sites Cloudflare guards stayed turned away, and the new recommended sources were never offered. The step now runs without a terminal too, as it asks nothing then: Byparr becomes Prowlarr's proxy, each site Cloudflare turns away is tried through it, Jellyfin's streaming gets the list, and the new recommended sources wait for the dashboard's **Add them** card.
- **Streaming in Jellyfin gets its TMDB key after an upgrade.** Setup asked for the key only at a terminal, so a server upgraded from the dashboard or on the update night never had it, and Jellyfin's search showed only what Seerr can request. When the key is missing, the dashboard's **Apps** page now asks for it: pasted there (with the PIN), it goes to P2P Stream and is kept nowhere else.
- **Streaming in Jellyfin is set up by an upgrade from the dashboard or the update night.** Without a terminal, P2P Stream was neither installed nor given its two libraries, **Streaming films** and **Streaming shows**, so even with its key Jellyfin's search had nowhere to put what it found and nothing to play. The download sources step now sets streaming up as a terminal run does (the key is still asked at a terminal, or on the dashboard).
- **A PC whose Linux runs from an overlay over its disk is no longer stopped as having a copy of its drive.** With the apps in a folder of such a disk (a copy-on-write overlay such as `/dev/mapper/cow-root`), the partition beneath the overlay shows the same filesystem, and setup stopped with "Two drives look the same" at the passwords step and kept Docker from starting. The partition beneath an overlay now counts as the same drive; a real copy beside it is still refused.

### Changed
- **The TMDB key is asked only when no key is known.** A key P2P Stream already has is kept, as before, and a key you gave Jellyfin's own TMDb plugin (*Dashboard* → *Plugins* → *TMDb*) is now used instead of asking. Jellyfin's and Seerr's built-in keys are never taken: they belong to those projects, and TMDB gives each app its own.

### Tests
- **Setup for real** (`real-apps.yml`) installs this release, and upgrades to it from v1.0.0, v1.1.0 and v1.2.1 the way the dashboard's **Upgrade NekoServer** button does: the old release's own upgrade, downloading this commit (`lab/dashboard_upgrade.py`). Each run checks that Jellyfin can delete in the films' and shows' folders.

## v1.2.1

A clear way to update a server that runs an older release.

### Fixed
- **Sites behind Cloudflare work after an upgrade.** An upgrade sent a source through Byparr only when Prowlarr had already marked it as failing, so a site added by hand on 1.1.0 that had not failed a search yet stayed as it was and Cloudflare kept turning it away. Each source is now tried once on the upgrade, and the ones Cloudflare turns away get Byparr's tag (saved even when Cloudflare turns Byparr away too, so Prowlarr tries again at each search).

### Added
- **`sudo bash install.sh` offers the newest release.** When GitHub has a newer release than the folder holds (on the server's release channel), setup says so before it starts and asks to get it (`git pull`, fast-forward only). Setup then starts again with the new files and offers **Review this update**. Before, a folder never brought up to date with `git pull` found nothing to update and only offered to change settings.
- **The update night upgrades NekoServer too.** A new release, once it has waited the settle days (7 by default) since the check found it, is installed on the weekly update night after the apps, through the same upgrade as the dashboard's button (checked afterwards, the previous release put back if it fails). The NekoServer tab says from which night. `"nekoserver_auto_upgrade": false` under `"maintenance"` turns it off.
- **Check for updates on the NekoServer tab.** The tab offered a new release only once the daily check had seen it, so a release published after that day's check waited until the next day. The button looks now. (Until a server runs 1.2.1, the same button on the **Apps** tab does it.)

## v1.2.0 — (in progress)

Stream what the server doesn't have, inside Jellyfin. Download sites that Cloudflare guards work. A longer list of recommended download sources, ticked and really added.

### Added
- **Stream what you don't have, in Jellyfin.** Setup installs the P2P Stream plugin (a community plugin with a torrent engine of its own) and gives it every download source Prowlarr has, Torrentio among them: Jellyfin's search also finds films and shows the server doesn't have, in every Jellyfin app, and they play in 10 to 60 seconds without being downloaded first. They appear in two new libraries, **Streaming films** and **Streaming shows**; what plays waits in `library/streaming` on the films' drive (at most 30 GB) and goes once nobody watches it. It needs a free TMDB API key, which setup asks for once. Upgrades install it too. `"streaming": false` under `"onboarding"` leaves it out.
- **Download sites behind Cloudflare.** Byparr runs beside Prowlarr and opens the pages of sites that Cloudflare guards (1337x and EZTV among them) as a browser would. Only those sites go through it. On an upgrade, sources Prowlarr already has that fail because of Cloudflare are moved to it.
- **More recommended download sources:** Torrentio, 1337x, YTS, EZTV, Nyaa, Knaben, RuTracker and The Pirate Bay, all ticked in the list. TorrentGalaxy is no longer in Prowlarr's list; its releases come through Torrentio. RuTracker needs a free account, so its login is asked for (and can be skipped).

### Changed
- **An update asks before it adds the new recommended sources.** When the list has sources Prowlarr doesn't have, setup asks once, naming them: **Add them** or **Leave Prowlarr as it is**. Either answer is kept. Your own sources stay as they are.
- **Torrentio finds an episode when it is asked with no category**, as P2P Stream asks.

### Fixed
- **The download sources you chose are added.** Setup run again with last time's answers kept skipped the download sources step altogether, so nothing reached Prowlarr and the sources had to be added by hand. The step now always runs: with the answers kept it asks nothing, and offers the recommended sources Prowlarr lacks.

## v1.1.0 — (in progress)

Storage from the dashboard: add a drive, move data to it, extra folders per app on more drives, and a button to rebuild a mirror. The Professional look is the one a new dashboard starts with; the cat (Moonlit Neko) is a choice in Settings. The apps open signed in on the server, and the phone step is one page. (What was being made as 1.0.1 is part of this release: 1.0.1 was never published.)

### Added
- **A Themes page, three more themes, and a theme that follows you.** **Themes** in the menu shows every theme as a card with a small picture of it, dark and light: press a picture to use it. Beside Professional and Moonlit Neko there are **High contrast** (black on white or white on black, strong lines), **Ocean** and **Rose**, each on Professional's quiet layout and each measured like it (every text colour 4.5:1 or more on every surface, in both schemes). The choice (theme, light or dark, text size, the cat's motion) was kept in each browser alone; the server now keeps it **for each person**: for who Tailscale says you are, on every device you open the dashboard on, and for the browser on the server itself. On the home network the dashboard does not know who you are, so there it stays in the browser, and the page says which it is.
- **The Drives page: add a drive to a running server** (part A). Every disk in the server is listed with what it is. A disk that is not in use and has one Linux filesystem gets **Use this drive**, which keeps its files; any other gets **Erase and prepare** (your PIN again and the disk's size and serial typed), which makes one ext4 filesystem on it. It becomes an **Extra drive** (`d3`, `d4`, ...), connected at every start. **Stop using this drive** disconnects an Extra drive that holds nothing of NekoServer's; nothing on it is erased. The disk Linux runs from, a drive that has a role, a mounted disk, a mirror's drive, swap and a disk under 8 GB are never offered.
- **Move a kind of data to another drive, and back** (part B). Each kind (photos, films and shows, music, Nextcloud files, the backups) has **Move to…** with the drives that have room. The files are copied while the apps keep running; for the last step every app pauses (two minutes on a small server), the copies are compared, and the apps start again reading the new place. The old copy stays where it was, as `nekoserver-old-...`, until **Delete the old copy** (your PIN and typed words); **Move back** uses it again, with what changed since copied over first. A move that would put a kind on the drive of its own backup needs its own tick. Tried on a real server: music moved to the apps drive, back, and the old copy deleted.
- **A mirror's replacement drive from the dashboard** (part D). A mirror (an mdadm RAID1 or a Btrfs pool) with a drive missing shows **Add the replacement drive** on the Drives page, with the disks that can take its place; the rebuild's progress is on the page.
- **A change of the drives survives a power cut and a drive pulled out.** Each job writes what it is doing before it does it (its journal, on the system disk): after a power cut, a job cut before the settings were written is undone and one cut after is finished, before the apps start. A job that needs a drive that is away waits, and the page offers **Try again** and **Give it up** (your PIN). A Drives job and a nightly backup never run at the same time.
- **Three ways to use a new drive for films, shows or music, each with an (i) that says what it means.** The form that makes a folder on an Extra drive asks **How should this drive be used?**: **Add as extra room** (new ones keep being saved on the drive they are saved on now until it has less than 10 GB free, then they are saved on the new drive by themselves; a job looks every ten minutes), **Continue on this drive** (new ones are saved there from now on; what you have stays on the old drive and keeps playing), or **Replace the old drive** (everything of that kind is copied to the new drive, the Drives page's own move, started from here). A small (i) after each choice opens a floating box with these words when it is pressed, and by itself when the pointer has rested on it for three seconds. Each was tried on a real server with simulated drives, the switch at "full" included.
- **A folder for films, shows or music on an Extra drive** (part C). The Media folders page offers **A new folder on an Extra drive** for each kind while one is connected, and each Extra drive's card on the Drives page has **Use for films, shows or music**, which opens it. NekoServer makes `<drive>/media/<kind>` for the apps and connects it as a folder used where it is (new downloads there if ticked); nothing else on the drive changes. It is kept as NekoServer's folder on that drive, so **Stop using this drive** waits until it is taken away. Music there gets the question asked for music on a NAS, **Back this up too?**, with the same default (yes).

- **Fan groups, better curves and named fans on Fans & lights.** **New group** puts fan outputs together under one card and one setting (each keeps its own safety rules); **Members…** and **Ungroup** change it, and an output that leaves keeps its speed. A curve can follow the hottest of up to four temperatures, and **Slow down only after it cools by** (hysteresis, 0 to 10 °C) stops a fan from hunting with every small change. Clicking the chart adds a point there; a picked point's temperature and speed can be typed, and it is the one **Remove point** (or Delete) takes away. **Copy to…** copies a card's setting to other outputs and groups. Every fan is listed with its speed and the output that drives it, and can be named.

### Changed
- **One question about the backups instead of five.** The terminal says when the backups run and how many are kept, and asks once: Enter keeps them, "change" asks each as before. The first page in the terminal shows the four apps, with the extras on one line under "More options" (type m to see them), as the window does. The "found on this PC" page names the step that really waits (the Tailscale sign-in, not the step after it). The finishing page says why Firefox was not looked at ("because Firefox was open").
- **Professional is the theme the dashboard and the setup window start with; the cat is a choice.** A browser that never chose a theme got Moonlit Neko, with the cat. It now gets Professional, from the first paint (the page names it itself, so the cat's colours are not shown for a moment first); **Settings → Theme** still has Moonlit Neko, and a browser that chose it before keeps it. The setup window had only the cat's colours: it starts in Professional too, with a ◐ button beside ☾ / ☀ for the cat's colours. Its Professional colours are measured at 4.5:1 on every surface of the window, as on the dashboard.
- **Streamyfin is the phone app for films and shows.** The phone step, the phone page and the README name Streamyfin instead of Jellyfin's own app (which still works with the same address and login): its search has "Discover", which finds films and shows the server does not have and asks Seerr for them. Setup installs Streamyfin's plugin in Jellyfin (as it installs Jellyfin Enhanced) and gives it Seerr's private address once there is one, so every phone finds Seerr by itself; only that one value of the plugin's settings is written. `"streamyfin": false` under `"onboarding"` leaves it out.
- **The setup window's QR codes are for the phone's apps, not for a password.** Each app of the phone step has a code that opens it in the App Store and one for Google Play (Tailscale too), beside the code of the server's address. Each app's card of the phone step shows its username and password from the start (Hide takes them away), and "Show login" elsewhere shows them the same way: in large letters, each with Copy, far apart, so a phone's camera pointed at one copies that one alone; the window no longer makes a QR code of the password. In the terminal the two are six lines apart.

### Changed

- **Installing is one clear flow in six stages**, shown at the top of the setup window and as headings in the terminal: Choose what you want, Choose storage, Set up access, Review, Install, Ready. The first page shows the four apps; the optional and storage extras are folded under "More options".
- **Fewer stops after you approve.** The backup password and the drive-space warning are asked before the approval; the playback test waits on the finishing page; an empty PIN is not asked for again.
- **A page setup opens in the browser is opened once**, not again on "Not yet", a retry or a rerun. The step's page in the window has the steps, why, the link with a QR code, **Open again** and **Check again**. Setup knows only that it launched the page, not whether its tab is still open.
- **Honest progress.** The steps are grouped under six headings with the words waiting, running, needs you, completed and failed; the log lines are under "Show details". A step that did not finish says what failed, what still works, what you can do and whether a retry is safe.
- **Continue and Retry check the real system**: before a finished step is skipped, setup looks whether its result is still there (drives mounted, apps running, Tailscale connected, saved logins signing in) and sets it up again if not.
- **The finishing screen says "Ready" only for what passed**, from one verdict for the terminal, the window's heading and its badge. Each app shows its home address and its Tailscale address apart, each checked from this server; the account, the saved login and this PC's browser sign-in are separate lines; phones and TVs sign in themselves. The phone and the offline drive, left for later, are listed as things for later and no longer make a working server read "Setup is incomplete".

### Fixed
- **Three sentences of setup that were wrong, found by a first install of 1.1.0 in a virtual machine.** Saying "no" at the review of a server that is already running said "No apps were set up"; it now says nothing was changed and the apps keep running. The "found on this PC" page counted only the parts done before the step that waits ("1 earlier part is done" on a server with 30 done); it now counts them all. And under the headline "NekoServer is almost ready" the next line said "Setup is incomplete"; it now says "Not finished yet. What is left is listed below."
- **"Add as extra room" on a drive that already had films, shows or music in its folder is still extra room.** The folder was connected as yours and the choice was dropped, so new downloads never went there once the other drive was full, and nothing said so. A kind this server downloads none of is not offered as extra room by the server either.
- **The extra-room timer no longer replaces your last answer on the Media folders page.** When it could not switch (a backup at work, setup running) it wrote "Try again once it has finished" over your own last answer, every ten minutes; it now only logs that and tries again. While it switches, the page says a change is at work instead of "stopped before it finished", and a second change waits.
- **The one backups question keeps the clock-change warning and the closing line.** With Enter to keep everything, a time skipped on the night the clocks go forward was kept without the warning (each time is now asked when that is so), and "Backups run … To change this later …" was not shown.
- **A step blocked behind one left for later counts as waiting only when that step comes before it.** One waiting for the person later in the plan explains nothing, so the blocked step is still shown as needing attention.
- **The setup window is easier to follow (a review of every page).** It opens taller where the screen has room (up to 820 rows instead of 480, never taller than the screen), so a page is no longer a small box to scroll in. When an answer is not taken, the window says why, as the terminal does ("D:/Movies is not a folder on this PC", or that the apps may read a folder but not write there); before, the box was only emptied. The terminal's echo of answers no longer stands above the next page, and the backup times and accounts pages no longer show the terminal's text above them. The folder box is a full-size box. On the accounts page the backup password, the one box to fill in, comes first, and the logins made for you are one line instead of a row each. On the storage page a drive's state and Details are inside its line, and "On a drive of their own" is off for a drive that already has a line above. The review shows where your files are kept first, across the page. The first of two choices stands out where Enter takes it in the terminal, a refused password is said in the warning colour, and "[yes/no]:" is no longer in the window's questions. A step that did not finish no longer says "Retry now" while setup runs (there is no button for it yet); the finishing page puts what needs fixing above the apps; and Show login comes before the terminal command for a password.
- **"− Point" on a fan curve took away the second-to-last point**, whichever one you meant. A point is now picked first, and that one is removed.
- **Saving a fan card after Detect fans no longer undoes what it found.** A card sent the fans it showed when it was drawn, so Save after a detection run put the old links back. A save no longer sends them; only Detect fans changes them.
- **A first install with the apps on the disk Linux runs from works on ext4** (Debian, Ubuntu). It stopped at its sixth step with "Mounted data SSD required for installer preservation": the apps' folder is bound in place there, which the check did not call a mount (on Btrfs it is a subvolume, which it did). Found by a first-time install in a virtual machine. The same install showed that the drive-space warning accepted before the approval was asked again a minute later (the answer was kept where the step could not see it), that every "Not yet" at the Tailscale sign-in asked Tailscale for a new link and left the screen silent for up to 45 seconds, and that a new server always ended "needs attention" because checks that only wait for something to be set up were counted as faults. All four are fixed.
- **The installation instructions are easier to read.** The README's "What you need" and "Install" are short steps: the three lines to copy stand out, a quick `sudo true` check comes before them, and the fix for a missing git is a small table after them. GUIDED-SETUP.md's start, its steps 1 to 3 and 8, "If something goes wrong" and "Seeing an app's password" are short points in the order the screens appear, with the same facts (and the `git clone` line the guide never gave). Setup's own words on the drives page are plainer too: "It needs at least 20 GB free (a drive of 22 GB or more). 100 GB or more is recommended.", a shorter note on Linux's drive names, the tip about looking again, "No drive connected now can be the offline backup…" instead of "No eligible backup drive", and "Download sources (Prowlarr)" for "Indexers (Prowlarr)". In the setup window, the drives page no longer stands under "A QUESTION" with the terminal's whole drive list above it: it is headed "YOUR DRIVES", its own lists say what the text said, and a drive that cannot be used is listed with how to make it usable.
- **After a move, "Move back" and "Delete the old copy" are there at once.** The Drives page takes the look of the disks that is there when it sees a job end; the job wrote its new look after saying it had ended, so the page kept the old one until Look again was pressed (seen on the real server after moving films to an Extra drive). The look is now written first, also before a refusal.
- **A drive job that was given up no longer comes back at the next setup.** A job given up, or finished after a power cut, wrote the record of the server's drives into the wrong file, so the real record kept the drive; the next setup put it back into the settings and stopped at "Drive UUID … not found", with no way on. Found on the real server with a drive that was gone. The Drives page also looks again by itself when a disk's contents are no longer what its last look found. A drive unplugged while it was being set up is no longer said to be "ready to use". Tried on the real server by pulling the disk during the job: Give it up left no trace of the drive, and setup ran again. A job killed before and after its commit point (a power cut) was undone and finished by the start-up service, as it should; the page said the power cut twice in one sentence, now once.
- **An Extra drive that is no longer there can be given up.** The Drives page showed nothing of an Extra drive that was not plugged in, so one that died, or was taken out before "Stop using this drive" was pressed, stayed in the settings, in /etc/fstab and as a folder for good (found by taking a drive out of the real server). It now has a "Not connected" card that says to plug it in, or to stop using it, with why not when something is still kept on it. And a folder for films, shows or music on a drive that is gone can be taken away on the Media folders page (the drive check refused it, "nothing is mounted there", so there was no way out); new downloads then go to the NekoServer library again. Tried on the real server: a drive holding the folder new films go to was removed for good, its folder taken away, the drive given up. The alert for an Extra drive that is away now says how ("If you no longer have this drive…"), and names what the drive holds as the pages do (films, shows).
- **The test suite no longer touches the machine it runs on.** Run as the desktop's person on a real server, it reached the real `systemctl` 74 times through code a test had not patched (daemon-reload, reset-failed, `disable --now` of a NekoServer timer, a start of the collector): a password dialog on the screen for each refused one, and with the password typed a test would have switched a real timer off. The first module the suite loads now stops any `systemctl` that would change something (a test's own stand-in on PATH is run as before).
- **A theme chosen is not put back by a page drawn earlier, or by another device.** From a review of the Themes page: its "Light or dark as this device is set" box used the theme as it was when the page was drawn, so a theme chosen in Settings since was replaced; the page now marks what is chosen however it was chosen, and the keyboard stays on the picture pressed. Only the choice just made is sent to the server, which changes that one alone (a second device that switched to light sent its own theme over the one chosen on the first). A choice made while the server could not be reached is sent at the next start instead of being undone, and a question to the server that got no answer is asked again.
- **The home gateway comes back by itself after a long wait for the router.** Started with the router off for long (a power cut that the server came back from first), the gateway gives up after six tries, and nothing started it again when the network returned with the same address. The job that follows the home address now starts it, once, and only after it saw the network away itself: a gateway stopped on purpose or failing for another reason is left alone. The acceptance inspection no longer says "needs setup" for a monthly job that is exactly as setup left it (it compared the job's settings with the wrong file's contents), and the messages about your own folders say "films" throughout.
- **The browser sign-in job ends cleanly, and setup no longer forgets who is signed in.** Taking itself away once every app was signed in, the job stopped its own service: that ended it before its files were removed, it showed as failed, and the person was never told that Firefox could be opened again. And setup run while Firefox happened to be open wrote "not signed in" for every app, though all were, so the job asked to close Firefox once more for nothing. The job now says it is done first and leaves without stopping itself, and what an earlier run found stands when nothing could be looked at.
- **Nextcloud's links follow a new home address.** The old address stays one of Nextcloud's trusted hosts, so the address its background jobs put in links (`overwrite.cli.url`) went on naming it for good after the server moved. The home gateway's new address now takes its place.
- **A drive given up frees its name.** Its empty mount folder stayed, so every drive added later got the next number ("Extra drive d10" for a server's second drive ever). The folder is removed with the drive, and the job's setup logs are kept to the newest twenty.
- **An Extra drive that holds only a folder for films, shows or music is watched like any other.** The runtime knew how to watch such a drive, but no settings file it reads named the folder, and the job that brings a drive back waited only for the drives a whole kind is placed on. Seen on a real server: the drive was pulled and plugged in again, and it was not mounted again, its apps were not restarted, and the dashboard said nothing at all (the Media folders page went on saying "Ready" until Look again). The jobs' settings and the dashboard's own now name these folders, a change on the Media folders page brings them and the drives drive-return waits for up to date at once, and the drive's alert says what it holds ("Drive d4 (a folder of your films) unavailable"). As with any drive something is placed on, the backups wait while it is away.
- **A home-network address that changes is followed without anyone running setup.** With a new router, or one that gave the server another address after a restart, every home address and the shared folders were dead until someone ran `sudo bash install.sh` in a terminal (seen on a real server moved to another home). A small job now looks every five minutes (and two minutes after a start): once the new address is still there a minute later, it runs setup again without questions and the gateway, its certificates and the shared folders move to it. The dashboard's alert says so instead of asking for setup. Nothing is changed while the server has no home-network address at all.
- **A media folder change no longer ends "Partly done" because Jellyfin was still starting.** The apps are restarted when a folder is connected or taken away, and the next step asked Jellyfin for its libraries nine seconds later, while its first page answered and its API still said 503. Each step now waits for the app it talks to, when this change restarted it (Jellyfin is asked through its API).
- **Back on setup's review keeps where each app's files go and the offline backup drive too**, not only the two drives: Enter takes what you chose before, and the window's lists open with it.
- **The browser sign-in says when it is done, whoever finished it.** Setup run meanwhile (a drive change from the dashboard) did the sign-in itself and said nothing, so the person asked to close Firefox was never told to open it again; the job taken away while at work was left "failed" in systemd's list.
- **Setup's storage page can look at the drives again, and Back keeps the drives you chose.** A drive formatted or plugged in while the page was open was not seen until the whole of setup was run again: type **r** instead of a drive's number (or press **Look again** in the setup window) and the page is made again from the drives as they are now, after Linux has taken the change in. Where no drive can have a role, setup now waits ("Press Enter when the drive is ready") instead of stopping. **Back** on the review asked for the drives again with setup's own choices marked; the drives you chose are now the ones Enter takes, marked "chosen before".
- **The browser sign-in no longer waits for ever while Firefox is open.** The job looked every five minutes and said nothing, so on a PC where Firefox is always open no app was ever signed in. A message on the desktop now asks (once a day at most) to close Firefox for a minute; the job notices within seconds, signs in, and a second message says that Firefox can be opened again.
- **Setup says so before it adds up a big photo library.** The drive space step added up your photos and Nextcloud files without a word, for minutes on a slow hard disk, and looked stuck.
- **"Continue on this drive" reaches Seerr every time.** Seerr answers from what Sonarr and Radarr told it earlier, once more, while it asks them again. Right after a folder was added to the app, Seerr did not have it yet: the change ended with "Seerr cannot see the expected Arr root folder/base URL", and requests stayed on the folder before, which had just become read-only. The test is asked again, a few seconds apart, until Seerr has the folder (found with two simulated drives on a real server).
- **A folder NekoServer made on an Extra drive stays open to the apps when new downloads move on.** After "Continue on this drive" on a second Extra drive (or the switch to the extra room), the first drive's folder was made read-only, so Sonarr could save no new episode of a show it kept there, and no better copy could replace a file. Only a folder of your own is read-only now.
- **Take away tidies up in the apps.** A folder taken away stayed in Sonarr, Radarr or Lidarr as a place to save new ones in, and Jellyfin kept the library made for it, with a step for you in Jellyfin's settings even when the library was empty. The root folder leaves the app's list when the app keeps nothing in it, and an empty library NekoServer made is removed; a library that lists films or shows is still yours to remove.
- **"Yes, back it up" for a music folder switches the nightly music backup on at once.** On a server whose music backup was off, the page said "copied each night with the music backup" while no copy was scheduled until setup ran again. Taking the folder away switches it off again.
- **The Drives page looks at the disks again by itself.** A disk plugged in (or swapped) while the page's last look was hours old was offered as that look had found it, and the server refused the press with "That disk is not plugged in the way the page showed it". The page asks for a look when the disks it shows are not the ones looked at, and when the look is from before the server started. A blank disk says "This disk is blank. NekoServer prepares it before it is used."
- **"Stop using this drive" is known everywhere at once.** The dashboard, the backups and the checks each keep their own copy of the drives, and only setup wrote them: after a drive was given up, the Drives page went on showing it as "Extra drive, In use" with **Use for films, shows or music** until setup next ran. The job now runs setup again as it ends, as adding a drive does (about a minute).
- **Media folders shows where things are now each time the page is come to.** Films and shows moved on the Drives page were shown in their old place until the page was loaded again.
- **A folder made on an Extra drive is no longer called "your folder" in Jellyfin and Navidrome.** Its library is named after the drive ("TV Shows (Extra drive d4)"); one made before keeps its name. The form's **Back this up too?** says "in the new folder" for it, not "on the network share", and is not asked for **Replace the old drive**.
- **Setup no longer recommends a hard disk for the apps when Linux runs from an SSD.** On a PC with one SSD, Linux's, and one hard disk, setup recommended the hard disk for the apps and for the media and backups. The apps' databases are written to all the time: on a laptop's hard disk every write took so long that the app accounts timed out (said, wrongly, as "has an account of its own") and Nextcloud did not finish installing within its 15 minutes. The apps are now recommended onto the SSD, in a folder of it, with the hard disk for the media and the backups. A drive of its own that is an SSD still takes both, as before.
- **Setup no longer stops at the offline backup when no drive could be one.** On a server with no drive that can be the offline backup, the step failed with "did not finish" and **Retry this step now?**, though the page before had said that no drive connected now can be one. It now says what such a drive must be, and waits for one: nothing is asked and nothing has failed.
- **Memory used as swap is not shown as a drive.** The Drives page listed `zram0` (compressed memory used as swap, on CachyOS, Fedora and others) as a "System drive" of 8 GB.
- **The Drives page shows what a job changed as soon as it ends.** The page's readings are taken once a minute, so for up to a minute after a job it showed the drives as they were before: a disk just connected was not there after **Look again**, and **Delete the old copy** was offered for a copy **Move back** had just used again (the server refused it). A job of the Drives or Media folders page asks for fresh readings as it ends.
- **The Drives page is ready again as soon as a job ends.** After a job that took a second (its first look at the disks) the page said "Working on it…" with every button off for up to a minute: the job's request file stayed, and the control service counts a young one as a job on its way. The job takes its own request away when it ends.
- **A folder connected on the dashboard is no longer lost when setup runs from a settings file without it.** The Extra drives and the place of each kind were kept in a record on the system disk since the Drives page came; the folders the Media folders page connects or makes were in the settings files alone. Setup run from a settings file that lacked one (an older copy of `my-config.json`, say) disconnected it without a word: seen on a real server, where a folder made on an Extra drive for new films was gone after setup ran again. The record holds the folders too, setup takes them from it, brings the file up to date and says so in one line.
- **A film asked for in Seerr is saved where new films are saved.** With a folder chosen for new downloads the Media folders page said "New films are saved there from now on", while NekoServer's own request provider in Seerr kept the library's folder, and changing it was left to you, in Seerr's settings. The provider setup made follows now (its folder only); one you made yourself, or gave another folder, is kept.
- **The Drives page stays unlocked while it adds a drive.** A job of the page runs setup again, which starts the control service again, and the page asked for the PIN a second time in the middle of the work, though it had said "Unlocked on this device until you close it or 12 hours pass". An unlock now lasts over a restart of that service (not of the computer); a PIN chosen again ends it.
- **"Use for films, shows or music" opens the form for that drive.** Pressed on an Extra drive that had a folder for the kind the form last showed, the form chose another drive without a word (or "Use it where it is" when no drive was left). It now chooses the first kind that drive can still take a folder of, and says so when it can take none. The button is off while a change of the drives is at work.
- **The apps open signed in on the server itself.** Setup proved every login from its own program and threw the session away, so each app asked for its password the first time it was opened on the server's desktop. The desktop step now signs the desktop user's Firefox in: without a window, it types each verified login into the app's own sign-in page at the address the shortcut opens and checks that the app answers as signed in (`browser_signin.py`; Firefox's own remote control, on this PC only, nothing installed). The result is kept apart from the account step's "verified", in `reports/browser-signin.json`. The app shortcuts open in Firefox. Firefox's settings can be used by one Firefox at a time, and during setup Firefox is open (the setup window is in it): setup says so, and a job (`nekoserver-browser-signin.timer`) does it within a few minutes of Firefox being closed and when the PC next starts, then takes itself away. Tried with the real Jellyfin, Navidrome, Sonarr, qBittorrent 5 and Seerr.
- **The phone step is one page in the setup window.** It was three for one thing: a browser page of QR codes and Tailscale's download page opened beside the window, then a page of saved logins with "Go on", then the steps themselves, which have their own Show login buttons. With the window open nothing else is opened, and "Show a login now?" is on the steps' own page (the window's Continue answers both).
- **A step's card in the setup window no longer has its title beside its lines.** The card's switch named a grid area of the settings rows, which made a second column: the title stood at the left and the instructions were squeezed into a narrow column at the right. A step slid to yes is marked at its edge.
- **Searching in Jellyfin finds films and shows you do not have, on every device.** A browser (or Jellyfin's phone app) that had opened Jellyfin before Jellyfin Enhanced was installed kept Jellyfin's page without the plugin for good: the plugin adds its script as the page is sent, but Jellyfin went on answering "not changed" (HTTP 304) for it, so the search there said "No results found" while the plugin itself was working. Setup opens Jellyfin in the server's browser before it installs the plugin, so the server's own browser was always one of them. Setup now gives Jellyfin's page today's date in its container (on every run, so a server set up before gets it too), and every device fetches the page once more, with the plugin in it. Seen and tried with the real Jellyfin 12 and Seerr.
- **A search plugin that is not on is said, with why.** When Jellyfin Enhanced (searching in Jellyfin for films you do not have) could not be installed or connected, the only trace was a line of `reports/onboarding.json`; the step passed without a word. Setup now says "Searching in Jellyfin for films and shows you do not have is not on yet:" with the reason. A run without a terminal (an upgrade, the weekly update) skipped the plugin altogether; it is set up there too, with Jellyfin's saved login.
- **A folder of yours on an Extra drive can be connected** (T1-15). Media folders refused it with "The apps' account (1000:1000) cannot read ... give the account access yourself", though the folder was the apps' own: NekoServer's own `/mnt/nekoserver-drives`, the folder of the drives' mount points, had been made 0700 by setup run inside a Drives job. Setup's storage step now keeps it root's, 0755 (as /mnt), and opens a closed one, saying so once; each drive's own top and your folders are left as they are, and a folder of yours the apps cannot read is still said in your words.

## v1.0.0 — 2026-11-24

The first stable release, built on 0.52.3.

### Changed
- **The release is stable, not a beta**: tagged `v1.0.0`, not marked Pre-release on GitHub. README, SUPPORT.md and MONTHLY-MAINTENANCE.md no longer say every release is a beta.
- **A new server is offered stable releases only.** The Updates page's channel (`maintenance.nekoserver_channel`) is `"stable"` by default now; `"beta"` offers betas too.
- **A server upgraded from before 1.0.0 moves to the stable channel once.** Every older settings file says `"beta"` (it was the default), so setup changes it to `"stable"` one time, without a question, and prints one line saying so and how to get betas back (set `"beta"` again and run setup). Setup marks the settings (`channel_reviewed`), so a `"beta"` chosen on 1.0.0 or later is kept.
- **The USB drive brings back the app settings too.** With the SSD and the HDD both lost, the USB drive gave back the photos, Nextcloud files and the password list, but not the apps' own settings (Jellyfin's users and what was watched, Sonarr, Radarr...), whose nightly backups were on the HDD only. Each weekly USB copy now also takes the newest finished nightly backup of the app settings, encrypted for the backup password like the password list, checked after the copy, and only then replaces the one before. When the drive is short of room the photos come first and the report says the app settings did not fit; without a backup password yet it says so instead of copying them unprotected. The recovery menu's **App settings, from a nightly backup** lists the USB drive's copy beside the HDD's and restores it the same checked way, after asking for the backup password.
- **Nextcloud is backed up every night, from the first night** (C-01). Its database, settings and program were saved only by the weekly USB copy (with a USB drive plugged in) and the monthly snapshot, so a lost SSD could cost up to a month of shares, calendars and contacts. The nightly backup now also saves them to the HDD (`backups/nextcloud-nightly`), with or without the media apps or a USB drive: the database copied with Nextcloud paused for that moment, its program and settings, its `.env` and `config.php` encrypted for the backup password like the password list, each file checked by its checksum, and the newest kept by the nightly count. The people's own files are not in it. A Nextcloud part that fails is reported in plain words and the other apps' backup goes on; a run cut off while Nextcloud was paused starts it again, also on a server without the weekly USB copy. The weekly USB copy and the monthly snapshot are unchanged.
- **One wording for every setup screen, in the terminal and the setup window.** Words only: no question, default, button or step changed. The drives are named by their job (apps drive, media and backups drive, offline backup drive); "Monthly updates" is "Weekly app updates and a monthly backup check"; a first install says the prerequisite packages are in and the apps wait for your approval; the backup password says it encrypts your saved app logins; "Signed in" is "Login verified"; the NAS button is "Find my NAS"; a small drive is named with its free space, the minimum and the recommended size, then "Continue with this drive?"; a missing drive asks "Is this drive permanently unavailable?"; the alerts address is your ntfy notification address. The finishing page says "Installation complete. Scheduled backups and updates are enabled." only when the updates and every first backup were set up (else "NekoServer is ready."), "Setup is incomplete. Review the remaining steps below." when something waits, and "Setup needs attention." when something failed; "Initial backups completed" shows only when every first backup passed, otherwise each backup's own result.

### Fixed
- **The README says what to do when `sudo` is missing or refuses**, before the first command: Debian installed with a root password has no sudo, and its first account is not allowed to use it, so `sudo apt install git` stopped with sudo's own "command not found" or "not in the sudoers file". It now gives the steps (`su -`, `apt install sudo`, `usermod -aG sudo`, log out and in again).
- **An Ask Neko question too long for the dashboard gets its own message.** A question over 4 KB was refused with the connection cut, so the page showed E01 ("Can’t reach the server") instead of E42 ("Request not supported"). The dashboard now reads the rest of a refused request away from its workers and answers 400 with E42.
- **The README says what setup really does, for a first-time reader**: the no-sudo steps cover Arch too (`pacman -S sudo` and the wheel group); Ask Neko's model is among what setup still asks after the approval; the shared folders are set up when there is something to share (not on a server with no apps, or Nextcloud alone), in the README, nekoserver/README.md and GUIDED-SETUP.md; and the PC must be 64-bit Intel or AMD (x86_64), as install.sh checks.
- **The drive check says what to do when the settings lost a drive's UUID**: where it goes in my-config.json and that `lsblk -f` shows it, instead of only "has no drive identity in the settings".
- **A download source Prowlarr refuses says Prowlarr's own reason.** EZTV, one of the three recommended sources, showed only "prowlarr /indexer: HTTP 400" with Retry, while Prowlarr had said the site is blocked by CloudFlare, which a retry cannot fix. Prowlarr's messages are shown now, with the request's own values and API key cut out.
- **A step left for later says how to finish it in plain words**: "This step is left for later. Run sudo bash install.sh again to finish it; your answers are kept."
- **After a new SSD, setup brings Nextcloud back from this server's backup** (blocker T1-R5). With only the SSD replaced, Nextcloud's files were still on the HDD and setup refused ("already holds files"), the gateway step failed after it, and the way it pointed to was not one a first-time user could follow. Setup now finds this server's own Nextcloud backup on the HDD (the monthly snapshot, and the weekly database copy when it is newer), says what it found and asks one yes/no question with the backup's date. Yes brings back the settings, program and database, checked against their checksums (the backup password asked when the snapshot is encrypted), with config.php Nextcloud's own to write, the database loaded as Nextcloud's own database account, and the files found again; it is put together on the SSD first and switched in at the end, and a step that fails puts the SSD back as it was. The files folder is never changed. A backup that does not name this server's Nextcloud is never offered, and a run nobody watches (an upgrade from the dashboard) never restores. No keeps the refusal, which now says what was found.
- **After a new SSD, setup brings Nextcloud back from its nightly backup too** (row C-01). Nextcloud's settings were saved only by the monthly maintenance, so on a server younger than a month setup had nothing to bring Nextcloud back from, and its refusal pointed to an offer that could never come. Now the nightly backup saves Nextcloud too, and setup's offer uses the newest of the nightly backup, the weekly database copy and the monthly snapshot, with its date in the question. It is checked the same way and is never a damaged backup or another server's; the database comes back with Nextcloud's own database user. Before the first night there is no backup at all, and setup says that in plain words: the files stay as they are, so start a new, empty Nextcloud and copy them into it.
- **Setup's Nextcloud bring-back works after a monthly update too** (blocker T1-R9). A monthly update pins Nextcloud to the exact versions it tested, by their image IDs, and the backup brings those pins back; the versions themselves were kept by Docker on the old SSD, and Docker cannot download a version by its ID ("pull access denied for sha256"), so Nextcloud never started and the SSD was put back as it was. Setup now keeps the pins only when this PC has every version they name; otherwise it takes them out, downloads the versions Nextcloud's settings name, and the monthly update pins them again before its next download.
- **Nextcloud installs whatever its administrator password starts with** (blocker T1-R12). A made-up password starting with "-" (1 fresh install in 64), or one typed that way, was read by Nextcloud's own tool as an option ("The --admin-pass option requires a value"): Nextcloud never installed, setup ended at 28 of 34 steps with the end of a usage text, and running setup again failed the same way. Setup now hands each value joined to its option (`--admin-pass=…`), so the install finishes, also on the next setup run of a server already in that state; the saved password stays as it is.
- **The uninstaller with a drive missing says what to do instead of failing** (T4-u1, T4-u2). With Docker unable to start (its data drive gone), `uninstall.sh` asked its questions and then stopped on "Job for docker.service canceled", or on the paused recovery job it found only after the questions. It now says first that it is looking, checks for a cut-off job before any question, skips asking Docker for its apps and says why, stops Docker's socket before Docker itself, and, when Docker cannot start, says to connect the missing drive and restart, or how to go on when that drive is gone for good. This is said whenever Docker is not running, not only when it failed: with the HDD gone, Debian never starts Docker (it waits for the drive), so it was "inactive" and only the start command that cannot work was said (T1-R17).
- **After a new HDD with the photos on it, Immich starts again** (blocker T1-R6). A photo restore brings back only Immich's upload and library folders, and Immich stopped at every start for want of its other folders, also after setup ran again. Setup's Immich step now makes each missing folder with its marker, changing nothing that is there; the restore menu and RECOVERY.md say to run setup again after copying the photos back.
- **After a new HDD, setup says to restore the photos before Immich can start** (T1-R10). Run before the photos were back, setup said only that Immich "did not answer within 180 seconds; it may still be starting", while Immich was restarting over and over without its photo folders, so waiting never helped. With none of Immich's folders on the drive and Immich's own log naming a missing folder marker ("Failed to read (…/.immich)"), setup now says so, and to restore the photos first (`sudo bash install.sh --recover`, "Restore something from a backup", "Photos and videos (Immich)"), after which Immich starts on the next setup run. A new Immich that is only slow or stopped is never told to restore anything.
- **The setup window's second run is not told "Nothing is installed yet"**: on a server set up already, the lines beside Continue and under "Review your changes" say nothing changes until the button is pressed.
- **Backup cards: files gone from the server still count as on the cards.** With the photos gone from the server (a dead HDD, the library deleted), the dashboard said "0 files on the cards" while the cards held every one; files the catalogue holds a healthy copy of now count too.
- **Backup cards: a take-back's damaged copies are said in plain words**: "1 copy on the cards no longer matches its checksum: that file is copied again from the server".
- **RECOVERY.md's by-hand database restores work as the normal user with sudo** (T1-R1). "Rebuild Immich from the USB drive" and "Nextcloud's database" stopped at their first command: the compose folders and the database copies are root's alone, so `cd`, `sha256sum` and the `<` redirect could not open them. The steps now name the folders in full, check the copies with sudo, read the Nextcloud copy with `sudo cat`, and say how to find the USB drive, mounted read-only.
- **RECOVERY.md's Nextcloud database restore brings Nextcloud back** (blocker T1-R2). Loaded as `nextcloud`, as it said, every table belonged to that account, while Nextcloud signs in with an account of its own (`dbuser` in its config.php, `oc_admin` for example): "permission denied for table oc_appconfig", and Nextcloud and the next setup run failed. A step of its own now reads that name; the database is made for that account and the copy loaded as it, stopping at the first error.
- **After a whole-server restore, Nextcloud takes uploads again** (blocker T1-R3). With Nextcloud's database copy put back on new drives, a restored account had no `files` folder, so Nextcloud refused its uploads while setup said PASS. Setup's Nextcloud step now makes the missing folder of each account that has signed in, and scans it; a folder that is there is never touched, and a new account keeps Nextcloud's welcome files.
- **After a whole-server restore, downloads work again with the old Sonarr and Radarr settings** (blocker T1-R13). Put back as APP-BACKUPS.md says, Sonarr and Radarr kept the old server's qBittorrent login, and their retries got their address banned by the new qBittorrent. Setup's save of the new login failed, because the apps test a download client before they save it: "could not save the new qBittorrent login (... Authentication Failure); enter it in sonarr", a page refused the same way. Setup now saves the login anyway, tests it, and when qBittorrent still refuses the app it restarts qBittorrent once (its bans are kept in memory only), but never while a download is being moved or checked, then tests again. What is still refused says what works: the ban ends by itself within an hour, or run setup again.
- **RECOVERY.md says what a restore does not bring back** (T1-R14). A Nextcloud file uploaded again after a lost drive is a new file to Nextcloud, so the link shared to it is gone although the database copy holds the share: the steps now say to share those files again. After a new HDD, Jellyfin kept listing the films lost with it (films are not backed up): the steps say a library scan clears them.
- **A Seerr restored beside another Jellyfin is told what goes with it** (T1-R7). Seerr linked to another Jellyfin now says to put Seerr, Sonarr and Radarr back from the same night as Jellyfin; a Seerr linked to none says to finish its first run. APP-BACKUPS.md step 2 says the four go together.
- **Every recovery text names whose backup password it asks for** (T1-R8, T3-R8b): the password of the server that made the backup, so on a rebuilt server the old one, not a new one chosen since. In the USB copy's review, the password-list review, setup's Nextcloud offer, the wrong-password message and RECOVERY.md.
- **A restore cut off by a kill or a power cut is named as incomplete on the next menu run** (T1-R15). Only Ctrl+C said a recovery-menu restore stopped part-way; killed, or with the power gone, its folder under restored/ held some of the files with nothing to tell it from a finished one. A restore now writes `<folder>-INCOMPLETE.txt` beside its folder first and removes it when it ends, and the menu, when it starts, names every folder still marked with the words Ctrl+C uses: delete it and run the restore again. The menu deletes nothing and asks nothing new.
- **Access from anywhere works again after the server's Tailscale name changed** (blocker T1-R16). Renamed in the Tailscale admin console, or added again and given a "-1" name, the server kept its addresses under the old name, and setup failed on every run with "Gateway command failed (tailscale serve --bg): try `tailscale serve --help`": Tailscale cannot switch off a route under a name that is no longer the server's ("handler does not exist"). Setup now takes such a route as off already and sets the addresses under the current name; the old name's entries stay in Tailscale's settings, where nothing reaches them. A tailscale command that still fails says Tailscale's own reason.
- **Setup run again after the home address changed brings Access at home back at once** (blocker T1-R18). At boot the home gateway waited for the old address, failed, and its retries used up systemd's start limit (6 in 30 minutes) in about 22 minutes. systemd then refused setup's restart for half an hour: "Access at home did not finish: Gateway command failed (systemctl restart nekoserver-gateway-lan.service)", though running setup again is what the dashboard's "home address changed" alert says to do. Setup now clears the gateway's failed state before it restarts it.
- **A server on a mirror (mdadm RAID1) starts when one disk of the mirror is missing** (blocker T1-R19). It went to emergency mode instead (root locked, no ssh). At boot the initramfs put the disk left in the array and left it waiting ("inactive"): Debian's and Ubuntu's start a waiting array only while they wait for the disk Linux runs from, and mdadm's own last resort is never asked for. The drive's mount timed out, and the folders of a drive both roles share had no `nofail` in /etc/fstab, so their failed mounts stopped the boot. Setup now gives those two lines `nofail` (Docker and the apps still wait for them) and, when mdadm is installed, adds a timer that one minute into the boot starts each array left waiting, on the disks it has. Setup run again does both on a server set up before; nothing on the array is changed.
- **A weekly app update that was undone says so, instead of "Urgent ... needs attention"** (T1-R11). Only the monthly update was marked undone, so a weekly update (or Update now) put back correctly showed as urgent with advice for an engineer. It is now a warning: the update was undone, the apps work, it is tried again next week, and why in one sentence. An app left broken after another's update was undone still fails the night.
- **A made-up app password always starts with a letter or digit** (after T1-R12). One in 32 started with "-" or "_", and a command line reads a value starting with "-" as an option. Nextcloud's install now takes any password; no made-up one starts that way any more either.
- **Setup says which backup password is in force when it keeps the backup key** (T4-key). The key is kept on the system disk (`/etc/nekoserver-backups`), not on the SSD or the HDD, so after both data drives were replaced and setup ran again on the same Linux, it went on with a password chosen long before and said nothing: the new backups were sealed with a password the person may have forgotten. Setup's maintenance step now says that the backup password is the one chosen on the day the key was made, that new drives do not change it, and how to choose a new one (`sudo python3 backup_secrets.py --new-password`). `backup_secrets.py --setup` says the same in place of "already set up".

### Tests
- **Tests of the setup driver's own parts** (split out in 0.52.2), the setup report's folder-access rows, the mistyped-settings warnings and the job-time check, each pinning what it does.
- **Tests of the home gateway's set-up, start and Tailscale routes, and of what the snapshot verify and restore refuse, and of the backup password tool's words and recover.py's commands** (mutation testing found them unpinned).
- **The tests no longer depend on the PC they run on**: 28 tests looked at the real `/srv/nekoserver`, `/mnt/nekoserver-media` or systemd's units and failed on a PC with NekoServer installed (one would have removed a real timer's record when run as root); each uses folders of its own now.
- **Tests of the recovery tools' command words, their Docker socket check and the Immich services they name, and of the guided restore's checks, counts and the files it takes, and of which backup and database copy Nextcloud comes back from** (mutation testing found them unpinned).

## v0.52.3 — 2026-11-23

Fixes found by testing 0.52.2 against 0.52.1, old against new, on a test VM, with the real runtime and in a browser: what 0.52.2 did differently, and things 0.52.1 already did wrong. It also adds two buttons to the Backup cards page. What changes is said below.

### Added: two buttons on the Backup cards page
- **Take these cards back**: after the SSD is replaced or NekoServer is set up again, the page shows the old cards as an earlier set. Plug them in and press the button: the server makes its catalogue again from what is on them, and the next run writes on, without copying again what they hold. It is there only while the server has no card of its own set.
- **Check this card**: every copy on a plugged-in card is read again and compared with its checksum. A damaged copy is named and no longer counts, and the next run copies that file again; the check changes nothing on the card.
- Both run in the card job, show their progress and result on the page, and need the PIN like the page's other actions. BACKUP-CARDS.md and CARD-RECOVERY.md say how.

### Fixed: the upgrade
- **The release says its own number.** 0.52.2's download said it was 0.52.1, so every server refused to upgrade to v0.52.2-beta. 0.52.3 says 0.52.3 everywhere the number is kept, and a test now fails when the code's number and the changelog's newest entry differ.

### Fixed: things 0.52.2 did differently from 0.52.1
- **Ask Neko works again in older browsers** (Chrome 93 to 96, Firefox 98 to 103). There, pressing Ask emptied the box and sent nothing, because 0.52.2 used a newer browser function. A test opens the dashboard in a browser without the newer functions.
- **A data folder written with two slashes at its start (`//srv/nekoserver`) or with a NUL character is refused at once, as in 0.52.1.** 0.52.2 let setup go on with such a folder and kept its state in the home folder, as if the SSD were not there; with a NUL, the tools ended with a Python error instead of saying what is wrong.

### Fixed: what the tools, the guides and the review page say
- **`account-setup.py --apply` and `media-connect.py` say plainly what they refuse.** A settings file not named `.json`, or a `--data-root` that is not its own real path (a link, or `//`), is refused in one line that says what to change; `account-setup.py` said only "Account setup incomplete".
- **Setup's review page lists the backup password among what setup stops for**, on a first install: the monthly backup asks for it, typed twice, after the approval. The README says so too.
- **The guides say what setup asks, and when.** The dashboard PIN, the shared-folder password, the app-account choice and the backup times are asked before the install starts, not during it; the TV, phone-alert and outage-alert questions are answered by the first page's switches; pressing Enter at the download sources adds the ticked recommended ones (it does not skip them); the shared-folder password is kept and shown by *Show login*; app updates run every week, the monthly run checks the backups.
- **The recovery guides match the tools**: restored Steam and Samba folders start at `source0`; a card restore's `--card` goes before the command word. ACCOUNT-SETUP.md's option 2 is typing every login yourself, and DASHBOARD.md's readings count as late after 3 minutes at the least.
- **The guides say the TV needs Movies and shows** (README, GUIDED-SETUP, TV-SETUP): setup leaves the TV out without it, as the TV mode opens Jellyfin.
- **The README shows the real pages**: new pictures of the dashboard, its two looks side by side and the setup window and terminal (made by `docs/media/make-pictures.py` from the real pages with made-up data), and both READMEs say what the code does (the Music switch brings Lidarr, Prowlarr and qBittorrent; Nextcloud has its own switch; installing one exact release; Linux's own updates are never installed).

### Fixed: what 0.52.1 did too
- **The monthly update failed on every server with Nextcloud** ("Nextcloud could not write a test file", and it asked you to repair a files folder that was fine): Nextcloud 35 no longer has the call the write test used. The test now uses Nextcloud's public way.
- **After a restart in which the router gave the server another home address**, opening the apps at home stopped working and the dashboard said nothing; running setup again failed at the home gateway ("took over 30 seconds"). The dashboard now says the address moved, and setup moves the gateway at once.
- **`account-setup.py --apply` says why it stopped**: with the app SSD not mounted, or the saved logins unreadable, it says "Nothing was set up:" and what it found, and how to put the logins back from a backup. It said only "Account setup incomplete".
- **A drive folder written with two slashes at its start (`//srv/nekoserver`) is refused at the settings check**, saying how to write it: 'Write the drive folder with one "/" at the start, as /srv/nekoserver'. Setup stopped later with "Refusing symlink path", which names no link.
- **The dashboard's Updates page knows a device is signed in with its PIN**: Check for updates, Update now and the other buttons there asked for the PIN again. When the unlock has run out (after 12 hours, or a restart of the control service), an app change asks for the PIN in the words app changes use, not the fans and lights ones.
- **The dashboard, its guide, setup's PIN question and the README say every app change asks for the PIN on every device**, the server too (restart or close, updates and the upgrade, Ask Neko, media folders, the Backup cards page), not only restarting or closing apps.
- **The dashboard's pages that need the control service say E21 when it is not running**, and Media folders no longer asks for a PIN it cannot check then.
- **Phone alerts and the outage check-in switched off in setup show "Off" and raise no alert**: their last result from before was shown as Passed or Failed beside "Its schedule is off.", and an old failure raised an alert on Home.
- **In the setup window, a card that needs another says which** ("Needs Movies and shows - Jellyfin switched on."), so a TV card that went grey with Movies and shows off no longer looks impossible on this PC.
- **On a phone at 200 % zoom, the dashboard's banner link ("What does this mean?") wraps**, so the Fans & lights page no longer scrolls sideways by 2 pixels.
- **Ask Neko is set up on a first install of an 8 GB PC.** Setup measured the free memory just after Immich started, at its peak, and said there was not enough for a model; a minute later there was. When the apps have just started, setup now looks again for up to 3 minutes before deciding. A later run that finds the apps running measures once and waits for nothing.
- **Ask Neko's model question says once what Enter does.** The list said "0) No assistant (press Enter)" while the line under it said Enter keeps the model, when the first page's Ask Neko switch was on; now only the line under the list says what Enter alone chooses. ASSISTANT.md shows the question as it is.
- **In a server's first minute, Ask Neko says it is waiting for the server's first readings**, instead of "The AI assistant is not set up on this server" whether it was set up or not.
- **An Ask Neko answer that was cut off says so**: "Neko's answer was cut off: it reached its length limit before it ended; ask again about one thing at a time". It said "Neko is not available right now", though Neko had answered and its text stayed on the page.
- **Setup's music step names Lidarr only while Lidarr is set up**, and a desktop shortcut it takes away is said once, not twice.
- **Setup's review says when no connected drive can be the offline backup**: "Offline backup: none yet, as no drive connected now can be one. Connect a drive you can unplug and run  sudo bash install.sh  again to choose it". It said nothing about the offline backup then.
- **An app switched off is said to be "stopped and its containers removed"**, which is what setup does (your files and the apps' data stay). With Photos switched off, Immich's line now says to run setup again and switch Photos back on, as every other app's does, not to edit the settings file.
- **A login an app refused names the command that asks for the real one**: "Run  sudo bash install.sh  again and choose c when it asks about this app". It said to run `account-setup.py` and choose c, which asks nothing.
- **The music listener's check says why it failed** (an administrator typed for the listener, a wrong password, no music folder in Navidrome, Navidrome not running), in setup's Music step and in the nightly check, instead of one line for every case.
- **A setup step that failed keeps its reason on file before "Retry this step now?"**, so pressing Ctrl+C there, or a closed terminal or dropped SSH connection, no longer leaves the step "running" with its reason lost: the next run and the dashboard's Needs attention say what went wrong.

### Cleaned
- **Three pictures nothing showed any more are gone** (`docs/media/dashboard.webp`, `install.webp` and `uninstall.webp`, 2.6 MB), left from the README before 0.50.0.
- **The setup window's unused `.mono` style is gone**; nothing on the window used it.
- **The card restore tool's folder check and a reading of `systemctl show`** are written as SonarCloud asks (S8707, S7494), doing the same.
- **The backup cards catalogue's search is gone**: nothing offered it.

### Tests
- **Tests for what mutation testing found untested** in the split Python (the settings file and source drive checks of the source import, its progress with linked files, `media-connect.py`'s steps and drive check, the store a recovery reattaches), each pinning what 0.52.1 does.
- **Tests of setup's onboarding report, the snapshot rehearsal's steps and preview, and the words said when the dashboard PIN is skipped**, pinned as they are.
- **The dashboard's browser tests wait the way the page's security policy allows**, so the backup cards test runs instead of erroring every time.
- **CI runs the dashboard's and the setup window's browser tests in a job of their own** (Playwright 1.48.2 with its Chromium, Node 18.19.1), and fails when one is skipped.
- **The runtime's unit tests no longer read the PC's own setup lock**, so a setup running on the same PC can't fail them.

## v0.52.2 — 2026-11-23

**Upgrade to 0.52.3, not to this one.** The download of v0.52.2-beta says it is 0.52.1 inside, so a server refuses to upgrade to it ("The download says it is 0.52.1, not v0.52.2; nothing was changed"); testing it also found a few things it did differently from 0.52.1, fixed in 0.52.3.

A clean-up release: the 212 findings SonarCloud had on the code of 0.52.1 (30 vulnerabilities and 182 code smells), fixed. Nothing changes in what NekoServer does or says: the same steps, the same files written, the same messages, pages and exit codes. The exception is three checks that are stricter (below).

### Cleaned: paths checked where they are used
- **A path that comes from the settings file or the command line is now proved safe on the line that opens it**, not only somewhere before. The file is looked up by its real path (links followed) and used only when that lies inside the folder it belongs in: the SSD's data folder for the music listener's login, a backup's reports, Immich's Compose file and `.env`; the backup's `snapshots` folder for the music restore's list; the folder named for a restored secret; a place Linux mounts a card for the card restore tool. One outside is refused as before (a backup's report outside the SSD reads as "it left no report").
- **The music check accepts only the server's own address**, `http://127.0.0.1:` and a port, as before, now without a pattern that spells the address out.
- **Stricter by hand: `account-setup.py --apply` and `source_import.py --config` read only a `.json` settings file, and `media-connect.py` stops at the start for a `--data-root` with a link in its path.**

### Cleaned: long functions split
- **Python**: the long functions of setup and its tools (onboarding, the installer, connecting media, importing a source, the permission, config and gateway checks, recovery, restore, accounts, Docker and the other setup modules) split into small named steps that run in the same order, with the same cleanup on every way out. No function is left that SonarCloud scores over 15.
- **The dashboard** (`app.js`): the same, and the line breaks a path's end is trimmed of are written as escapes, not as invisible characters.
- **The Rust runtime**: collecting the dashboard's figures, backups, app and settings snapshots, the monthly maintenance, media readiness, alerts, fans, the live view and the control service, split the same way.
- **The Rust splits were checked by mutation testing**: each split file went through cargo-mutants, and the changes no test caught got tests that pin what the code did before the split, wherever a test can reach it without root, Docker or the host's own `/proc`. Each split was also read old against new by a second person; none changed what the code does.

### Tests
- **A media folders test passes with any umask.** Its second request was written with the user's umask; on a machine with umask 002 it was group-writable and refused as not the control service's, so the test failed there (it passed on CI, whose umask is 022). It is made private, as the first one is.

## v0.52.1 — 2026-11-22

### Added: favourite shows keep coming
- **A show marked as a favourite in Jellyfin gets its missing episodes and its new ones.** Every hour NekoServer looks at each Jellyfin user's favourite shows; one Sonarr does not follow yet is given to Sonarr, watching every new episode and season, with the quality Seerr's requests use. An hour later, once Sonarr has the show's list of episodes, the episodes that aired and that Jellyfin does not have are searched for (specials left out). What Jellyfin has is what counts, so nothing you have is downloaded again, also from a folder of yours the download apps can't see. Nothing is removed when a show stops being a favourite. This closes the gap for shows from your own folders, which Sonarr did not know.
- **New episodes land beside the old ones** where Sonarr may save (NekoServer's library, or a folder of yours chosen for new downloads). For a show in a folder of yours that the apps may only read, they go to the library's TV folder, and the run's account (`reports/media/favourite-shows.json`) says so for that show.
- **It keeps working through upgrades and app updates.** Every setup run and upgrade writes the job again, so it runs the installed release, also when connecting the apps does not pass that time. A look that fails (an app not answering, or its API changed by an update) is kept in the account with why, and tried again the next hour; the dashboard lists the job under *Starts by itself*.

### Added: search and request in Jellyfin
- **Jellyfin's search also finds films and shows you don't have**, with a button to ask for them; Seerr has them downloaded and they arrive in Jellyfin. In a browser and the official Jellyfin phone apps (not the TV apps). Each Jellyfin user is added to Seerr the first time they search, so requests are in their name.
- **Setup does it all, when Jellyfin and Seerr are both set up**: it adds the Jellyfin Enhanced plugin's repository to Jellyfin, installs the plugin by its ID, restarts Jellyfin once for it, and connects it to Seerr on the apps' own network with Seerr's key. A run that only checks changes nothing; one with everything set already changes nothing either.
- **It never holds setup up.** When Jellyfin has no build of the plugin for its version (or can't reach its repository), or Jellyfin does not run it, setup's last page says so and the rest finishes: Seerr works as before, and the next setup run tries again. `"search_and_request_in_jellyfin": false` under `"onboarding"` leaves it out.

### Added: a Professional theme
- **Settings → Theme: Moonlit Neko or Professional.** Professional is a calm panel with no cat: grey-green neutrals, one blue for what you can press, colour only where there is a status, and plain words. It has a dark and a light mode, like Moonlit Neko, which stays exactly as it was and is still the one a new dashboard starts with. DASHBOARD.md, "Themes", shows both.
- **Every status has a shape as well as a colour in it**: a circle for fine, a triangle for needs you, a square for broken, a ring for not known yet, on the dots, the badges and Home's verdict.
- **Its colours are measured**: every text colour reads at 4.5:1 or more on every surface in both modes (WCAG 2.2), and the status colours differ in lightness too, not only in hue. A test reads them from the stylesheet, so a change is measured again.
- **Its font, Atkinson Hyperlegible Next, comes with the dashboard** (SIL Open Font License), so the page still loads nothing from elsewhere.

### Fixed: found by testing with the real apps
- **Shows already on the drive appear in Jellyfin right after setup.** Setup makes the Movies library, then TV Shows. Jellyfin starts no scan for a library added while another scan is still running, and the running scan passes the new library over: with many films, the shows waited up to 12 hours for Jellyfin's next scheduled scan. Setup now asks Jellyfin to look through each library it makes.
- **Setup no longer says the TV library failed when Jellyfin is busy.** While Jellyfin scans many films, adding the TV library can take longer than setup waited for an answer (12 seconds), and setup reported it as failed though Jellyfin went on and added it. Setup now waits up to 2 minutes for Jellyfin to list it.

### Fixed: from the review of 0.52
- **A backup-card run with only an older, full card plugged in no longer says Passed.** The newest card had room but was not there, so new photos were on no card and the run looked finished. It now says "Card 1 is full: 2 files wait for card 2. Plug in card 2", and the run counts as partly done.
- **A file too big for one card goes onto a bigger card plugged in beside it.** The writer stopped after the first card, and did the same every night after.
- **A cleanup of old inventories cut off on a card (a power cut, the card taken out) is finished by the next run**, also when nothing new was written. Before, the card kept more than the three newest.
- **The restore tool no longer leaves a newer version on the card because of an old progress entry.** With a file deleted and restored from another card since, the progress file named two versions under one name; the tool looked at the one no longer there, and skipped the newest as "a file is there already".
- **Media folders: a look at a change at work that does not get an answer (a network hiccup) is tried again.** The page stopped looking and said "Working on it" for ever.
- **Media folders: settings saved in one copy but not the other are put back.** Setup's own copy kept a change the page called "Not changed", and the next setup run made it. If a copy cannot be put back, the page says which one has the new choice.
- **Media folders: an app that could not be restarted is said, not "Done".** A folder switched to read-only stays writable for an app that runs until it restarts; the page now says Partly done, why, and to restart the server or run setup again.
- **The hourly check of the apps gets a download folder changed on the Media folders page at once.** It kept its own old copy of the settings, and reported a right Seerr folder as wrong until setup ran again.

## v0.52.0 — 2026-11-22

### Added: Media folders page
- **A Media folders page on the dashboard.** After setup, at any time: for films, shows and music it shows NekoServer's own library and each folder of yours connected to it (Ready, or why not), and where new downloads go. Add a folder (type it, or pick one from the drives and shares the PC has mounted), use it where it is or copy its files into the library, send new downloads to a folder or back to the library, or take a folder away. Your files are never deleted, moved or changed. It needs the PIN on every device, and the change is made by the same code setup uses.
- **More than one folder of each kind.** Films, shows and music can each have up to 8 folders of yours connected, used where they are, on the page and in setup (which asks "Is any other folder holding your films?" until you answer That is all). New downloads still go to one place. Each folder keeps its place in the apps for as long as it is connected, so taking one away moves no other, and the folders a 0.51 server had stay exactly where they were.
- **A folder that took only the new downloads stays connected when they go elsewhere.** It becomes an ordinary folder used where it is (read-only), so what was downloaded into it stays in Jellyfin, Navidrome and the other apps; 0.51 disconnected it. The page and setup say so.
- **Copying a folder into the library shows how far it is.** The copy still starts at once, and backups wait for it; the page now shows the files and the size copied of the total, and says that backups wait until it is done. A reload, or another phone or PC, shows the same.
- **Music on a NAS added on the page is asked "Back this up too?"**, in setup's words, and the answer is saved as setup saves it. The scheduled jobs' own copies of your folders (the music backup's list, the apps that wait for a share) are brought up to date at once, so a change made on the page counts from the next run, not from the next setup run.
- **A change that half-fails says which step did not finish**, why, and what to do (for example "Jellyfin's library was not updated: it did not answer. Check that Jellyfin runs, then run setup again"), marked Partly done. Nothing is undone. Before, it said only "Run setup again", and a folder that could not be connected after the settings were saved was even shown as "Not changed".
- **The Media folders page refuses a folder inside, around or the same as one already connected** (the apps would list every film twice), and names the one it overlaps.
- **After sending new downloads elsewhere, the page says that Sonarr, Radarr and Lidarr keep what they already have in its old folder**, and how to move it in the app.
- **A page left open on another device changes only the folder it shows**: a folder added since in the same place is never taken away or retargeted ("Press Look again").
- **A folder typed with a slash at its end is the same folder; a very big folder in the picker says there are more; Ask Neko knows how a new drive or NAS folder is added.**

### Added: backup cards
- **Backup cards: a copy of your photos and documents on SD cards or USB sticks you keep somewhere else.** Switch them on on setup's first page, under Storage; they are off until you do, also after an upgrade. What goes on them: Immich's original photos and videos and each person's Nextcloud files, nothing else. The copies are not encrypted: keep the cards safe. BACKUP-CARDS.md says how to use them.
- **You choose the cards on the dashboard.** A new Backup cards page (with your PIN, on the server too) lists the cards and sticks plugged in, and offers **Use this as card N of the set** for an empty one formatted ext4 or exFAT. NekoServer never formats or erases a card: a card of another set, one that holds files, a full one, a drive built into the PC, the disk Linux runs from and NekoServer's own drives are refused, each saying why.
- **Every night a card of the set is plugged in, what is new goes onto it**, an hour after the other nightly backups, each file checked against its checksum, nothing on a card ever overwritten. **Write to the card now** does it at once. A card taken out in the middle loses nothing.
- **A full card says which card to put in next**: "Card 2 is full: put in a new card (it becomes card 3)", on the dashboard and as a phone alert (a warning, not urgent). A set with no card written for 30 days gets a quiet reminder, without a sound.
- **The Backups page shows the set**: which card is in, how many files are on the cards and how many wait for one, and when a card was last written.
- **The recovery menu restores from a card**: "From backup cards", with the same restore tool every card carries. CARD-RECOVERY.md stays the way without NekoServer.
- **A card keeps only its three newest inventories** (the list of which card held which file), and a new one is written only when something changed, so a card no longer fills up with them.

### Fixed: from the review of 0.51.3
- **A password list restored from a snapshot made without a backup key is the one that was checked.** The archive was checked against its recorded checksum and then unpacked by name, so one replaced in between (another job writing to the HDD, a failing drive) was unpacked unchecked, with "Done" over changed passwords. It is now opened once; the same bytes are checked and unpacked, and moved into place only when they match.
- **A password list restored from a snapshot made without a backup key brings the apps' own password files too**, as the menu promised and the Nextcloud guide counted on: each app's `.env` and Nextcloud's `config.php`, not only the account list. The finished restore names each file.
- **Switching off Movies and shows no longer lets its NAS folder stop the music downloads.** The folder stayed guarded, and its only app still running was qBittorrent (kept for Music), so the films' share going away stopped it.
- **A Jellyfin library on a network share gets an hourly scan instead of a promise.** Setup said new films "appear as soon as they arrive", but an NFS or SMB share does not tell Jellyfin of files another computer puts on the NAS, so they waited up to 12 hours. Setup now says so and makes Jellyfin's library scan run every hour on such a server.
- **A file is "already imported" only when its copy holds exactly the same bytes.** Only three pieces of each were compared, so a film edited after its copy was made (a program rewriting a tag and putting the old date back), or a copy damaged on the library drive, passed as already imported and was never copied again. An import run again (`--again`), or carrying on after being cut off, now reads the files it copied before whole, on both sides; that takes as long as reading them.
- **A restore from a backup card gives the files to your own account**, as a photo or Nextcloud restore does: they were root's, in a folder only root can open, while the menu said "Done".
- **A password list without an app's `.env` restores on a PC in any language.** tar said the missing file was "Nicht im Archiv gefunden" in German, which was not understood, so the list was refused as damaged.
- **A copy of your own music or films that could not be made is tried again at the next setup run.** When the import stopped for want of room or with the folder away, setup said why but took the folder off its list anyway, so after fixing it, setup run again never copied it. Your files were never touched.
- **On a library drive without hard links, a file the source holds under two names is counted twice for room.** It was copied twice but counted once, and the report said the second name "takes no room of its own". The drive is now tried first; the second names are counted, said as copied again, and a copy that would not fit stops with how much room is missing.

### Fixed: the home around the server
- **After a power cut, home addresses come back by themselves.** The PC was up before the router gave out addresses, so the home-address gateway used its tries in about a minute and stayed off until started by hand (and the dashboard said to reconnect drives). It now waits up to four minutes for the address.
- **With the internet down, "Phone alerts are not being delivered" says the internet is probably down** (or the clock is wrong) and that the alerts go out by themselves once it is back, instead of telling you to run setup.
- **The daily update check says plainly when the download site was not reached**: check the internet and whether the router's parental controls block it, before Docker's own words.
- **A server switched off at the wall every night is told why its monthly check and update nights are overdue**: they need it on overnight.

### Fixed: a household's people
- **A restored photo library says whose folder is whose.** Each person's photos come back in a folder named with their Immich user ID, and the menu now says to upload each one with that person's own login; uploaded with the admin's, a child's photos went into the admin's account. The same for each person's Nextcloud files.
- **After putting back a database copy or an app's settings, the guides say the old login is back** and to choose `c` in setup to take it from the restored password list.
- **README says how to replace a family member's forgotten password, and what to remove when a phone is lost.**

## v0.51.3 — 2026-11-16

Fixes only, from the deep checks that go on after 0.51.2. Nothing changes in how NekoServer is used.

### Fixed: from the review of 0.51.2
- **Changing the folder of films, shows or music you already have now connects the new one.** Setup only changed the options of what was connected, so the folder chosen before stayed in the library while the settings and the checks named the new one: new downloads could have gone to the old folder. The old folder is now disconnected first; when an app still has it open, setup says so (restart, then run setup again) and nothing counts as connected meanwhile. A folder taken back is disconnected too.
- **A nightly app backup that fails after making room says what it removed.** When the HDD is too full for the next backup, the oldest ones are removed first (the newest always stays). A run that then failed gave only its own reason; it now adds how many older backups went and how many are left. Setup's words about the number of backups said "a backup that fails removes nothing"; they now name this one exception.
- **Start installs only what the review on the screen said.** Two quick presses of a switch were saved side by side and could arrive the other way round, and a switch saved after the review was drawn changed what Start did. Switches are now saved one after another, and Start is refused with "The choices changed after this review was shown" until the new review has been seen.
- **A new backup password no longer leaves the backups without a key while you type it.** The key in use was moved aside before the question, so a backup running meanwhile kept the password list unencrypted. The new key is now made beside it and swapped in only when it is whole.
- **The card restore tool with `--progress` no longer calls a damaged file restored.** A file counted as "done before" by its size alone; it is now checked against its checksum. An older version is restored when the newer one restored before is gone, instead of being left on the card as "a newer version is restored".
- **A new progress file overwrites nothing beside it**: it was first written as `<name>.new`, whatever was there.
- **The restore rehearsal changes none of your saved text.** It swapped one of the database copy's own statements anywhere in the copy, so the same words inside an album's description were changed in the rehearsal. Only that statement itself is swapped now.
- **A media import no longer takes another file of the same size and date for its copy.** Three pieces of both files (start, middle, end) are compared; reading every film whole at every run would take hours.
- **Restored music is written out and read back from the drive**, like every other restore (it was read back from memory).
- **Music you already have is connected on a server without Jellyfin.** The step that adds your own music folder to Navidrome sat behind a Jellyfin-only part of setup; the Music step now does it.
- **Logins that are not administrators can play a music folder added later.** Navidrome shows a regular user only the libraries given to them, and a library added after the login was made was given to nobody. The listener login and the music check's login now get it, at every setup run. If Navidrome refuses, setup says which login and which library to tick.
- **A folder in a Jellyfin library of the wrong kind no longer passes** (films set up as a music library): the kind is checked with the folder, and setup names the library to remove.
- **The app check fails an app whose own data folder is read-only** (Immich's photos and database, Jellyfin's settings, Navidrome's database), not only a wrong path.
- **An app switched off gets no desktop shortcut**, though its files are kept (Nextcloud, and Immich with only its own switch off); a shortcut setup made for it earlier is taken away.
- **A damaged list of the newest backup's files is said as damaged**, not as "lists no files: the folder was empty then". The recovery menu then recommended an older list, which leaves out the newest backup's files; it now recommends everything ever kept, which has them.
- **A file whose name starts or ends with a space gets its newest version back.** The note naming the current version was trimmed, so after an edit undone since, an older version was restored.
- **A kind of media whose folders could not be used is asked about again**, as "Run setup again to give one" said (the question was saved as answered), and films, shows or music switched on later get the question too.

### Fixed: changing a choice after the first setup
- **A folder of films, shows or music changed, or set to take no new files, while the apps run reaches them as it is now.** Running apps kept seeing it as before, writable too; setup now restarts the apps that see these folders. A Jellyfin library left from a folder taken back (or copied in instead) is named for removal, and Seerr requests still going to a folder that takes no new files are said.
- **Folders shared before stop being shared when no share is left**; Samba kept sharing them.
- **The shared folders' password is asked for the account the shares belong to** (a second administrator running setup got a new password every run that Samba never used).
- **A graphics chip taken out no longer leaves Jellyfin and Immich set to it** (videos that need converting did not play); it is switched back on when the chip returns.
- **Immich follows a time zone changed after its first setup**, as every other schedule and app already did.
- **A dashboard PIN asked again and left empty is no longer shown by "Show login".**

### Fixed: a first install of 0.51.3
- **A server set up with one disk can move its media onto an HDD bought later**, and back. The move refused setup's own line for the folder and said to "disconnect" the system disk.
- **A films drive from Windows (NTFS, exFAT, FAT) is told how to let the apps own it**: the `uid=` and `gid=` mount options. It was told to change the folder's group or that "the NAS maps every account", neither of which works on such a drive.
- **On a PC in another language, a package source that does not answer is retried and named.** install.sh read apt's messages in English only, so "W: Fehlschlag beim Holen von" in German went unnoticed.
- **A weekly job whose first night falls on the 1st is not overdue** before its first run. A server installed on Thursday 25 June 2026 showed weekly app updates as overdue days before they had first run.

### Fixed: loose ends of the everyday checks
- **APP-BACKUPS.md's restore steps work for an app installed on a drive of its own.** Its `mv` failed with "Device or resource busy" there, and the copy after it mixed the backup into the live settings with nothing kept to go back to.
- **The shared-folders password is asked only where something is shared.** A server with only Nextcloud chosen was asked for it at every setup run, and it was never used.
- **Films and music copied into the shared folders can be renamed and upgraded by Radarr and Lidarr.** They belonged to the shared folders' account with read-only access for the apps; they now belong to the media apps' account.
- **The dashboard says when to plug the USB drive in for its monthly check:** early on the 1st, naming the next run. "The night of the 1st" read as the evening, after the check had already run.

### Fixed: restore drills
- **Music comes back from its nightly backup through the recovery menu.** Servers with the nightly music backup were told "music is not backed up", the menu had no line for it, and MUSIC.md pointed to steps that did not exist. Restored music now keeps its file dates and is handed to the music apps' account; if that fails, the menu prints the command that does it.
- **A mistyped backup password is said as such.** It showed as "The USB drive is not looked at: Wrong password…", then "No password list on the HDD, nor on the USB drive" about the list it had just opened.
- **Photos come back from the HDD while the weekly copy is using the USB drive.** The restore refused even the HDD's copy, and RECOVERY.md said the menu waits when it did not.

### Fixed: setup paths a beginner takes
- **Films already on the drive you just chose for NekoServer get advice that works.** They were refused as "not permanent: add it in Disks", and doing that stopped the storage step on "fstab already has a line for this drive".
- **A package source that never answers ends with what to do**, not with apt's own "E: Failed to fetch" lines.
- **In the setup window, a place on the app SSD or the backups' drive is taken.** It said "Type a number from 1 to 3" and, after three tries, quietly used the recommended place.
- **An app that never started is said so.** Setup sent you to the browser to "Finish" it at an address that answers nothing, asked again after every "no" for each of 11 apps, and the next run asked about each one's "refused" login. The step now also says Ctrl+D leaves it for later (Ctrl+C stops setup) and gives the full command to finish it.
- **A first install no longer says "Last time you chose drive 2…"** about a drive picked a minute before.

### Fixed: the server's upkeep over a season
- **A weekly job skipped for the monthly night no longer shows as overdue.** The weekly app updates never run on the 1st, so when the update day fell on the 1st there were two weeks between runs. The dashboard allowed only 9 days, so it and the phone said "Last success is overdue" days before the next run. The same happened to the weekly USB copy skipped for a long monthly run. A weekly job is now overdue only when its next scheduled run is more than a week late.

### Fixed: files and shared folders every day
- **An album copied into the Music share during the nightly music backup no longer fails the whole night.** A copy over Samba keeps its old dates, so it looked settled, and the second listing then found it and stopped with "Music library changed during backup". Such files now wait for the next night.
- **The Media share follows the drive setup put the films on.** With the films on the SSD or another drive, the share showed an empty folder, and films copied into it never reached Jellyfin. Samba now waits for that drive, and the music gets its own share whenever it is not in that library.
- **NEXTCLOUD.md says who can open a share link:** only people on your home network or your Tailscale, because NekoServer opens nothing to the internet.

### Fixed: watching and listening every day
- **Music copied in from another computer now reaches Navidrome.** Music is on the SSD by default, but the only share was the media drive's library, so no share held the folder Navidrome plays (and README said *Media* had the music). There is now a *Music* share. It is read-only unless `samba_media_write` is on, and it waits for its drive.
- **A group of apps switched off later (Music, say) is no longer checked every hour.** Navidrome and Lidarr showed as failed every hour after being stopped, and since the monthly update waits for that check, it was held back for good.
- **Prowlarr's link to an app of a group switched off is removed**, so it no longer warns about the stopped Lidarr forever.

### Fixed: photos every day
- **After a broken SSD, RECOVERY.md sends you to rebuild Immich from the weekly database copies on the HDD**, with the exact commands, checked to bring back every account, album and photo. It sent you to upload the photos in the browser, which puts them all in one account and loses albums, faces and the family's logins; and Immich's own restore steps fail on NekoServer's copy.
- **A drive filling up with the photos on it says that photos deleted in Immich free their room only after 30 days in its Trash**, and how to empty it.
- **An unchanged weekly or monthly file list is said in a whole sentence.** The log read "the 100000 files are you have now the same as in the last list"; it now reads "the 100000 files you have now are the same as in the last list".

### Fixed: a film from request to the TV
- **Finished downloads end, so they no longer fill the drive over time.** Sonarr, Radarr and Lidarr remove a finished download only after qBittorrent stops it at a seeding limit, and qBittorrent had none, so every torrent was shared for ever: a film deleted or upgraded still took its space, and with your own folder every film was stored twice. When qBittorrent has no seeding limit of any kind, setup now sets "share ratio 2 or 7 days, then stop" and says so; a limit you set is left as it is.
- **A film Radarr imports shows in Jellyfin within minutes**, not up to 12 hours later: libraries setup makes now watch their folders, and those made before are switched to it (their other options kept).

### Fixed: Ask Neko's answers
- **Ask Neko is told what to do about each problem, the urgent ones first**, not only their titles.
- **"Is everything backed up?" gets a true answer**: backups waiting for a missing drive were given as fine, and jobs that copy nothing were counted as backups.
- **Ask Neko is given the guides' own steps** for the common how-to questions (a deleted photo, a family member, the TV, updating), is told never to make steps up, and says so for questions NekoServer has nothing to do with.
- **A follow-up question comes with the one before and its answer.**
- **Ask Neko answers in the question's language**, and knows how busy the PC and each app are.
- **A model that doesn't fit in memory is said with what to do.**

### Fixed: the dashboard in a real server's states
- **With Docker stopped, the apps say "Docker stopped" and Docker's alert is the one thing to fix**, naming the apps and the command that starts it; every app said "Not checked yet" and Needs attention listed twelve items.
- **A failing drive says it is failing**, that it may stop working, to check the backups and how to move it, and "What should I do?" opens a guide about drive health (it opened the one about connecting a drive).
- **A nightly backup that failed because Docker was stopped says so**, and how to start it (it said "Application Docker operation failed").
- **An app stopped by the weekly update night says an update is running**, not "needs attention: choose Restart app".

### Fixed: the update from 0.51.2
- **Running setup again no longer restarts the media apps** on a server with its own film or music folders: every folder remounted as it already was counted as a change, so a film playing or a download was cut off, and the log said "Your own folders changed".
- **An update that doesn't fit on the SSD says the SSD is full**, where, and to make room and start again (it showed "[Errno 28] No space left on device"). This helps from the update after 0.51.3.

### Fixed: the first month of a household
- **A USB drive left unplugged on copy night is a warning, not a 3 am urgent alert.** The weekly copy counted it as an urgent failure, so the phone rang at the highest priority that night and every 12 hours after, until the drive came back. The dashboard's card says the drive was not plugged in, as the alert does.
- **A 12-hour reminder comes quietly and says "still"**; only a new problem is sent as urgent.
- **A shared network folder that stops answering reaches the phone** (it was urgent on the dashboard only).
- **"Phone access needs a Tailscale sign-in"**, true whether the sign-in ran out or was never made ("signed out" was said to a server never signed in).
- **For a deleted photo or file, the recovery menu and RECOVERY.md look in the app's own trash first** (Immich's Trash, Nextcloud's Deleted files): the weekly backups don't hold a photo from this week yet.
- **Ask Neko knows when each backup last worked and when it runs next**, so "When were my photos last backed up?" gets a true answer.
- **README says how to give someone in the family a login of their own**, and how to limit a child's Jellyfin login.
- **"Restore tried: Not yet" says how to try a restore and record it.**

### Fixed: the phones, TVs and PCs people use
- **Seerr's "Play on Jellyfin" buttons and alert links open on a phone**: they led to Jellyfin's address inside Docker. Setup now gives Seerr the gateway's Jellyfin address (the Tailscale one first), and keeps one you typed.
- **Setup and README say how to open the shared folders** from Windows, a Mac, Linux and a Chromebook (Windows never lists them under Network by itself), with the login.
- **GATEWAY.md has a part for TVs**: most TVs have no Tailscale app, casting from the phone does not reach the server, and Jellyfin's Quick Connect saves typing the password with the remote.
- **The Immich phone steps say to keep the app open for the first backup**, and which background settings let it go on (iPhones run it rarely in the background; battery-saving Androids never).
- **NEXTCLOUD.md no longer says a reapplied gateway changes Nextcloud's address** (it has not since 0.21.1).

### Fixed: the apps' and systems' new releases
- **Radarr 7 (and Sonarr 5) with "Disabled for Localhost" sign-in keeps its login**: setup said the saved login was wrong at every run, and the weekly update lost its login check.
- **Ubuntu 26.04 with AMD graphics gets its video decoding**: the driver is now part of `mesa-libgallium`, and setup said it was not available.

### Fixed: things that happen to hardware
- **A USB drive that drops out at the start of the weekly copy no longer gets the photos copied onto the system disk.** The copy checked the drive, then held it; a drive gone in between left it copying into the empty folder on the system disk, and every later weekly copy failed. It now holds the drive before it checks it.
- **A USB drive unplugged mid-copy is said as gone**, not as a raw "….neko-part is missing", and without an extra "not mounted" line.
- **A worn SATA SSD is warned about** from 90% of its life used; only an NVMe SSD's wear was read.

### Fixed: names and text with spaces, accents or quotes
- **Your own folder on a NAS share whose name has a space (`//nas/My Media`) counts as connected**: the minute check read only the first word, so its apps were stopped and kept stopped.
- **NAS folders named with a space or an accent ("My Films", "Música") are listed and can be typed**; they were left out silently, and typing one was refused as "without spaces".
- **A folder dragged into the terminal (in quotes), copied from a shell (`My\ Films`) or typed with `~` is that folder**, not "not a folder".
- **A file whose name starts or ends with a space keeps its current version in the weekly file list and its weekly checksum check** (the same trim as the review's finding).
- **The card restore tool's search ignores upper and lower case** ("beach" finds "Beach Trip").
- **A share name or folder Samba cannot take is named, with the rule**; "Música" is a share name.
- **Counts and sizes said right**: "1 file", lists cut at ten say how many more, and "needs 1.6 GB, the drive has 1.5 GB" instead of two equal numbers.

### Fixed: moments when a protection was off
- **A closed terminal or a dropped SSH connection stops setup as Ctrl+C does**, so its clean-up runs: the USB drive measured read-only is unmounted again, the terminal's echo comes back, and the step is not left "running". `recover.py snapshot` starts Immich again when it is stopped that way (it stayed off until the next restart).
- **A review the terminal has gone past cannot start setup from the window** (Back typed in the terminal while the window still showed the earlier review).
- **The monthly snapshot looks for the backup key once.** A key made while it ran (as its own advice says) labelled the snapshot encrypted while its password files were plain; a key gone meanwhile left the passwords nowhere.
- **A new backup password chosen while the monthly snapshot seals its password list no longer leaves a list no password opens**: the list is sealed for the key that is copied with it.

### Fixed: checks that said "pass" wrongly
- **The app check fails Sonarr, Radarr, Lidarr or qBittorrent whose library is read-only** (left so after a monthly check of a slow app failed part-way), and the hourly app check fails app data that is read-only, as setup's check already did.
- **The app SSD and the media HDD fail the check when Linux turned them read-only** after write errors; only their identity was looked at.
- **Seerr's request provider check knows which folder takes new files**, so requests still going to a folder that takes none no longer pass.

### Fixed: logins the apps' own settings change
Each was told "type the login the app has now" at every setup run, though the saved login was right:
- **Sonarr, Radarr, Lidarr or Prowlarr set to "Disabled for Local Addresses"**: the password is checked by the app's sign-in instead.
- **Seerr with "Enable Local Sign-In" off**: the login is kept and said as not tried, as for Nextcloud with two-factor on.
- **qBittorrent with "Bypass authentication" for some computers**: the login is kept and said as not tried; setup's own new login is still checked.
- **An app still updating its database after an update**: setup says it did not answer in time, and to run setup again once it does.

### Fixed: backups and getting files back
- **Restored photos and Nextcloud files get the dates their originals had.** The backup now notes when each original was last changed, and the recovery menu sets it on each restored file once its checksum passes; restored photos without EXIF data no longer land on the day of the restore in Immich. Files copied off the drive by hand keep the copy's date (STORAGE.md, RECOVERY.md).
- **On a full HDD the nightly app backup removes no older backup when that cannot make the room.** It removed them one by one until only the newest was left, and failed anyway (films filling the drive). It now measures first. A night that did remove backups for room says so with any count setting.
- **When an older app backup is removed is said the same everywhere** (the backups page, the lines after a new count, the guides): after a backup that succeeds, or first when the HDD is too full for the next one. The offline copy's row says what the USB drive keeps (the newest 3 password lists and 4 database copies), not "nothing is ever removed".
- **The qBittorrent password question says where the password is kept** (in Sonarr, Radarr and Lidarr); it said "used once and not kept".
- **Nightly backups on the night of the monthly run are skipped, not failed**: they waited 3 hours for it, then failed with an alert.
- **A file too big for the USB drive's free space is left out and named, and the rest is copied**; every file after it was never copied.
- **A file renamed only in upper or lower case stays backed up on an exFAT USB drive** (it was left out every week and could not be restored under either name).
- **A media import keeps a hard-linked file as one file** (it was counted and copied twice), and no longer copies qBittorrent's `.parts` leftovers as media.
- **Errors name the file or the program they are about** (was "No such file or directory (os error 2)" or a bare "Invalid JSON"), and a job waiting for another says which job holds the lock, in plain words.
- **A returning drive no longer says every service "finished what a cut-off job left"** when nothing was cut off.
- **The recovery menu writes the checksum ledger row by row** (38 MB of memory for an 8 MB ledger, now under 1 MB).
- **`notify --test` keeps the number of alerts still waiting**; the card restore tool's `list` says "1 file", not "1 file(s)"; the dashboard no longer says "this backup can't run" on the upgrade row.
- **The uninstaller also removes `systemctl edit` overrides of NekoServer's services and its idle folders under /run.**

### Fixed: the guides and the tools' help
- **README.md and GUIDED-SETUP.md quote the questions, the drive list and the steps as setup has them now** (six questions were in old words; the app updates are weekly, not "on the 1st"; the setup window does open again).
- **Each guide page starts with what a user does**; the reference is kept under "For administrators" (NOTIFICATIONS, HEARTBEAT, NEXTCLOUD, HOST-BACKUPS, SERVER-OS). False statements about upgrades and a Rust compiler are gone.
- **APP-BACKUPS.md and HOST-BACKUPS.md give the exact steps the recovery menu sends you there for** (how to put a restored settings file back).
- **GATEWAY.md says what to do about the browser's warning at the home address.**
- **Every command and option of the recovery and check tools says what it is in `--help`** (`recover.py` had seven commands without a word), and `install.sh --help` lists options README.md really has.
- **CARD-RECOVERY.md describes `verify` as it answers, and `--record`.**
- **The password list is named as the recovery menu shows it**, in messages and guides.
- **Words a beginner may not know are explained at first use** (mount, UUID, snapshot, checksum, NAS, container, certificate).

## v0.51.2 — 2026-11-15

Fixes only, from a wider review of 0.51.0 and from trying the tools on a fresh Ubuntu 24.04. Nothing changes in how NekoServer is used.

### Fixed: copies are checked on the drive, not in memory
Every copy is read back and checked before it counts. That read came straight after the write, so Linux answered from its memory, not from the drive: a fake-capacity or failing drive passed, and a file counted as backed up that the drive did not hold. Each check below now reads the drive itself. Shown on drive images whose bytes were changed under the filesystem: the old checks passed, the new ones fail.
- **The weekly USB photo copy**, and the music, archive, app and host copies that share its copy step.
- **The monthly snapshot's own check**, run right after the snapshot before an update.
- **Moving to a new drive:** the final comparison now reads the new drive (unmounted and mounted again first). The old drive was never changed, so `migrate.py back` always worked. Tested with stand-in drives only.
- **Importing a library you already had**, and **restoring an app snapshot**.
- **The SD-card engine** (not switched on yet) and **the card restore tool**'s second check.

### Fixed: getting files back (the recovery menu, restore tools, backup cards)
- **The recovery menu reads the checksum ledger row by row** (855 MB → 300 MB at a million photos).
- **Two card restores into one folder at once no longer delete each other's half-written files** (both used one temporary name, giving false failures and false "skipped").
- **A Nextcloud restore with very long paths finishes** (its last check ended in a traceback instead of "Done").
- **The card restore tool works on a PC with little memory**: reading even a small progress file reserved 1 GB up front.
- **"1 file … it", "2 files … them"** in the restore summary.
- **The recovery menu says films, shows and music have no backup**, so a deleted film isn't looked for there.
- **The recovery menu left after only looking around says nothing was changed**, not that restores "stay as they are".
- **A backup card unplugged mid-restore is said as such** ("The card stopped answering", the files so far are complete, how to carry on), instead of every remaining file called damaged.
- **Card searches find accented names written the Mac or phone way** (`list --search`, `restore --search`, `where`).
- **Restored files are not given to an account that no longer exists**: they stay root's, with a `chown` line that works.
- **The recovery menu without a settings file says so**, instead of "The HDD is not mounted" about a drive that was plugged in.
- **A restore stopped with Ctrl+C names its folder as incomplete** and says to delete it and restore again; `app-recovery.py` and `host-recovery.py` say it in words, not a traceback.
- **A drive check or repair whose e2fsck fails, hangs or asks a question says so plainly**; e2fsck no longer waits for an answer nobody sees.
- **`recover.py reattach` with another server's settings says what differs** and to use the settings kept on the SSD.
- **A sealed password list's password is asked in the setup window too**, not only in the terminal while the window waited.
- **The recovery menu's drive check names a drive that is not connected**, instead of "Both drives take new files and Linux counted no errors on them" (seen with neither drive connected). "The application SSD" also keeps its capital letters there.
- **A restore says when the HDD that holds its backups is not connected**, instead of "No nightly backup… found on the HDD yet" or "No complete monthly snapshot on the HDD yet", which read as if no backup had ever been made.
- **The monthly and music restore tools say what went wrong in plain words** (a damaged snapshot, a missing folder), instead of a traceback; a music restore onto exFAT restores every file the drive accepts and names the ones it refused.
- **A drive that fills up during a restore leaves no cut-off file**, and says so plainly for every choice (a half-written photo stayed under its own name, said to be "there as it is").
- **A restore refused for lack of room names the space the drive must keep free**, instead of "needs 0.0 GB and 0.1 GB is free".
- **The recovery menu says a read-only or full drive in words, with what to do**, instead of Python's "[Errno 30] Read-only file system: '/mnt/…'".
- **A monthly restore or the password list onto a full, read-only or too small drive is said in plain words**, naming any folder left incomplete, instead of a traceback.
- **Messages name the recovery menu's choices as the menu shows them** ("Fix damaged backup copies", "Check a drive that stopped taking new files"), one wording kept in shared.json; since 0.50.0 they named choices that were no longer there.
- **Restoring from a card, a copy missing or replaced on the card is said as such**, as `verify` says it, instead of "No such file or directory".
- **A card restore killed while it wrote a file finishes that file on the next run** (it failed it with "File exists", and a third run was needed).
- **A card restore stopped while it wrote its progress file can go on**: the next run added its lines after the cut-off one, and the run after that refused the whole file.
- **The recovery menu's drive check no longer freezes on a network share that stopped answering.**
- **A restore that skipped files says how to get them too** (`--rename`), instead of ending with only "skipped 2". Seen restoring onto an exFAT stick, which cannot hold a name with `:` or tell `Same.jpg` from `same.jpg`.
- **Nothing is restored onto the card itself.** `restore /mnt` (the card) copied every file onto the card, among its records; a folder on the card is now refused, also through a link.

### Fixed: backups and upgrades
- **"Upgrade NekoServer" with a drive unplugged says so** and which drive, instead of "Upgrading…" and then nothing.
- **Job reports are written to fit what is read back**, so a long partial report no longer loses the last success.
- **A big checksum ledger is rewritten every tenth of its size**: a first copy of a million photos wrote about 22 GB of ledger, now about 2.4 GB.
- **A new backup password says when the first list with it is made** (setup makes one only with a USB copy).
- **A drive move waits for the dashboard's minute-long jobs** (readings, alerts, heartbeat) instead of stopping after hours of copying; a real backup still stops it.
- **The "a backup is running" message says to run the same command again**, not always `sudo bash install.sh`.
- **A file too deep for Linux's path limit no longer stops the whole backup for good**: it is left out and named, and the rest is copied (every file sorting after it was never backed up again; photo archive, Nextcloud copy and USB photo copy).
- **An upgrade cut off while downloading is not reported as passed** (the dashboard showed it done while the old release still ran).
- **A monthly-run failure is said under its own step**, not "while waiting for a weekly USB copy".
- **The monthly run's reasons keep their advice whole on the dashboard** ("night too short" lost the setting's name, "foreign Docker volume" lost "run setup again").
- **The monthly recovery says when Docker doesn't answer** (after 60 seconds), instead of waiting for good.
- **An upgrade from the dashboard works on Debian 12's Python (3.11.2)**: it stopped with "module 'tarfile' has no attribute 'FilterError'"; the same safety checks are now done by hand there.
- **A returning drive waits for a running job before starting the apps** (up to 30 minutes, then says so), instead of starting Docker in the middle of a job or an update's rollback.
- **Root writes into a folder an app owns through the opened folder**, so a folder swapped for a link meanwhile is refused, not followed.
- **A full USB backup drive says to use a bigger one, never to delete copies on it**; any job on a full drive says so in words (was "No space left on device (os error 28)").
- **A forgotten backup password is said with what to do**, and a new one can be chosen (`backup_secrets.py --new-password`) for future lists.
- **The checksum ledger and the lists of files are read and written row by row**: a 1-million-photo ledger took 2.7 GB of memory to add one photo, now 365 MB; a 100,000-photo archive run went from 345 MB to about 72 MB. The files are the same, byte for byte.
- **The setup log no longer grows forever**: past 2 MB a run starts a new one and keeps the one before.
- **A drive that turned read-only, or that Linux shut down after errors, is named before a job writes to it**, instead of "os error 30" or "os error 5"; a read-only SSD no longer makes every job wait 3 hours "for another NekoServer job".
- **A restore from an exFAT USB drive no longer calls the photos it could not hold "missing"** or lists them for repair: they are safe on the HDD.
- **A failed snapshot's half-made folder is removed when the run ends**, not left (as big as the snapshot) until the next night.
- **A file name with a line break no longer cuts a snapshot's failure reason** (it then named another file).
- **A NekoServer update whose download was cut off or damaged is said in plain words**, not tarfile's list or "IncompleteRead".
- **The weekly Immich database copy never falls on a time the clocks skip**: on the Sunday the clocks go forward in the US and Europe, 02:15 does not exist, and the USB copy got the week-old database copy. It moves earlier (01:45) where that would happen.
- **Setup says when a backup time you choose falls in the hour the clocks skip** (it would not run that night), and offers another; Enter keeps yours. The old default database copy time (02:15) moves to 01:45 where it is skipped.
- **A failed upgrade whose way back was cut off by a power cut is put back at the next start**, instead of being closed as "passed its check" on the release that failed.
- **No "manual major upgrade" notice for an older Immich release marked "latest"**.
- **A missing USB drive for the weekly copy says how to choose a new one** (remove `external_backup_uuid`, then run setup), instead of only "External drive missing".
- **Photos an exFAT USB drive can't name are left out and listed**, not lost: a name with `:` stopped the whole weekly copy, and `IMG_1.JPG` beside `img_1.jpg` shared one file there (the second never copied, or each week one "repaired" over the other). They stay on the HDD; the report counts them.
- **A USB or NAS backup folder that stopped answering is said after 30 seconds**, instead of the weekly copy (and the monthly drive check) waiting for good with no report.
- **A failed database copy says what Docker said** and that the app must be running (it was only "Database dump failed or too small", also for a stopped Immich).
- **A file changed while the nightly app backup copied it is named**, with "the next run tries again".
- **A damaged checksum ledger is named, with how to start a new one**, instead of "Checksum ledger is unreadable" at every run.
- **An older password list after the backup key was made again says it is from the earlier key** and asks for that password, instead of "Wrong password" to the right new one.

### Fixed: setup and its tools
- **A slip in setup's own code is said in words**, with the log and "run setup again", not Python's raw text (`'data_ssd'`).
- **A settings key no release knows is warned about**, naming the one meant (`media.servics` → `media.services`).
- **One list of optional steps for the terminal and the window**: a failed TV, phone-alert or heartbeat step needs you in both.
- **The memory check counts a container's limit**, and 1 GB no longer says "You can go on".
- **DNS down is no longer blamed on the cable or Wi-Fi**; every package source failing is no longer called "some".
- **`install.sh --check` refuses an ARM or 32-bit PC too**, and the Python tools started with doas know whose server it is.
- **The TV step uses a Flatpak Steam already on the PC**, instead of installing a second Steam.
- **Hardware video: a driver not offered (Fedora without RPM Fusion) is named**, not called built in.
- **Setup by hand goes on when an upgrade left the server to you** (a failed way back could block it for good).
- **A number out of range in my-config.json names the setting and its range** (it was "Invalid journal bound" or "Invalid maintenance.keep_snapshots").
- **The gateway certificate export says why it failed**, not one sentence for every cause.
- **`install.sh --check` works in a Latin-1 terminal** (it stopped on a dash it could not show).
- **`doas bash install.sh` knows whose account it is**, and a PC without sudo is told how to get it with its own package manager, not apt.
- **A 32-bit PC is called a 32-bit PC**, not "a Raspberry Pi or another ARM board"; an image-based Fedora gets the read-only-system message.
- **Arch with AMD graphics gets its video decoding** (now part of mesa; it was silently left out).
- **A download with no DNS answering says how to start the name service**, besides the usual causes.
- **`sudo bash install.sh` by hand stops while a NekoServer upgrade is at work or was cut off**, naming the service that finishes it; it took the setup lock, so the upgrade could neither finish nor put the old release back.
- **The source wizard saves nothing while the data SSD is not mounted** (as root it wrote onto the system disk).
- **The review promises only what the steps set up**: the TV switch needs Movies and shows, and Immich follows the photos step's own rule.
- **Ctrl+D at "Show a login now?" keeps the phone or TV part for the next run**, as the screen says, instead of failing the step.
- **A media app mistyped by hand in the settings is named**, with the valid names.
- **Nextcloud's "enabled" is read one way everywhere** (missing means on); some places read it as off.
- **A cut-off settings file, or a setting of the wrong kind, is named in plain words by every command** (music-setup, migrate, media-connect, source-wizard, `upgrade resume`, onboard and system updates showed tracebacks).
- **Phone alerts that stopped arriving are tested again by setup**, which asks for the address again when the test fails (it kept the broken one silently).
- **Turning Nextcloud off says what is kept and what stops** (the files stay on the HDD; the USB copy stops), and its old copies stay restorable from the recovery menu.
- **On a server without a desktop, the setup window's message says the terminal is enough** and gives the `ssh -L` line to open the window from another PC.
- **A laptop as the server keeps running with its lid closed**, and the dashboard says when it runs on battery.
- **The setup window refuses a change sent from another page on this PC** (the sign-in cookie goes to every port of 127.0.0.1), and closes a connection that stops halfway after 10 seconds.
- **A drive's label or model can no longer send escape codes to the terminal** in the drive list.
- **Downloads stop at their whole time limit** (one byte a second ran 40 s against 5 s), and an answer cut off, too large or not a web site's is said plainly.
- **Docs**: two broken links fixed; HOST-BACKUPS.md names all five Linux families; moving to a new PC, letting a friend watch your films (and that they can open the dashboard), renaming the server, where films go and what to do when a drive fills up later.
- **"Continue unfinished setup" says what it really does** (it asks the first page, drives and review again), not that it goes straight on at the step that stopped.
- **On one drive, the review names that drive** for the photos, not "the drive of the backups".
- **Backup times typed as "2:30" are taken** (kept as 02:30).
- **A drive named in the settings with a name no drive can have ("d-1") is said so**, instead of "not a drive under storage".
- **Drive checks name the problem as it is**: a drive mounted out of its place, two roles sharing one filesystem (said for the USB drive too, before), and an exFAT drive mounted through a FUSE helper (now mounted with Linux's own exFAT driver).
- **The runtime build copies only the binary it compiled itself** (two builds sharing one folder copied each other's).
- **An automatic update cut off earlier is said with the command that finishes it** (`sudo dpkg --configure -a`), not apt's raw line.
- **A damaged or missing settings file is named, with what is wrong** (not JSON, with the line and column; not there; no settings in it; no such profile), in `install.sh`, `acceptance.py` and `recover.py`, instead of Python's own words or a vague line.
- **`recover.py check --config my.json` reads my.json.** The option was read only before the command.
- **`recover.py` in a fresh download says the runtime is not built yet, and how to build it**, instead of "…runtime/build.json does not exist. Check the path".
- **`recover.py` with a setting of the wrong kind** (`"storage": "x"`, say) **says so without a Python traceback** around the words.
- **`music-setup.py` with a drive not connected (or the runtime not built) says why and stops**, instead of a Python traceback.
- **`acceptance.py` and `source_import.py` say why they stopped** (a drive not connected, the runtime not built, a setting missing), instead of "inspect configuration and local services" or "check configured mounts".
- **Setup without internet says the package source could not be reached, and why** ("Could not connect to …"), with what to do, instead of apt's "Unable to fetch some archives, maybe run apt-get update or try with --fix-missing?".
- **A clock set years back stops setup at once, saying to fix the date**, instead of failing on the package lists' signatures as "package sources could not be reached".
- **A misspelt time zone is said with the one meant** ("Europe/Londn: did you mean Europe/London?"), instead of "not installed under /usr/share/zoneinfo".
- **A Btrfs drive mounted with the wrong subvolume is refused with what to do** (restart the PC, or run setup), not only named.
- **The wrong folder of an ext4 or XFS drive mounted in its place is called that**, not "another Btrfs subvolume"; a Btrfs subvolume deleted while mounted is said as deleted, with how to get the files back, instead of "restart the PC".
- **The finishing page fits a narrow window**: each app's states, address and test buttons were cut off at the right edge.
- **`migrate.py move --to <not a UUID>` says so**, instead of "move needs --drive and --to".
- **A drive move cut off right after the old drive was unmounted mounts it again before the apps start**: `resume` started them on the empty folder on the system disk and said "the apps run as before". An fstab line the switch can't rewrite now stops the move before anything changes; a retry checks the earlier copy by checksum (a file found different was skipped and failed every time); a cut-off "back" says which drive is mounted.
- **The drive checks name the drive they checked** (an extra drive or the USB drive was "the HDD").
- **The TV step names a TV account that doesn't exist and what to set**, instead of "getpwnam(): name not found".
- **Onboarding checks and connects only the apps whose group is on**: on a music-only server it waited for Jellyfin, Seerr, Sonarr and Radarr and never finished.
- **The finishing page counts the TV tries you said yes to in the TV step**, instead of "nobody has tried this yet".
- **Importing a library you already had**: a damaged source list is said and kept (it crashed, or was rewritten as a list of letters); a full library drive and a share only noted say why, not "Source inaccessible, unmounted, overlapping"; a folder on a drive of this PC is no longer called a network share.
- **The phone page keeps its HTTPS check** between openings, instead of checking every connection again every second time.
- **A number typed as "²" or "①" is asked again**, in setup, the recovery menu, the uninstaller and the drive picker, instead of ending in a Python traceback.
- **A setup stopped for want of a drive says what to free or buy** (how many GB more, or a drive of what size), and the setup window shows the reason too, not only "Setup has ended".
- **On a PC with one drive, every backup says it is on the same drive as what it copies.**
- **Typos are asked again, not taken as an answer**: "no" to "Back this up too?" (media you already have) backed it up, and "yse" to "Does your NAS ask for a password?" was no. Three typos at the "NekoServer was found" menu now say why setup stops.
- **"No apps were set up" no longer claims a system update** where only packages were installed (only Arch updates the whole system first).
- **RECOVERY.md**: what to restore is chosen by its name (the menu's numbers differ per server), and a broken SSD or HDD needs no edit of `my-config.json`.
- **Phone alerts: a test you did not see arrive asks for the address again** at the next setup run (a typo in the hidden address still reaches the alert server), and the step stays "needs you" until a test arrives.
- **`notify --test` says what happened**: that the alert server took the test and to look at your phone, or that it was not sent and what to check. It printed nothing, or only "Notification delivery failed".

### Fixed: the dashboard and Ask Neko
- **Counts agree everywhere in the runtime** ("1 file differs", never "1 files").
- **A home gateway that gave up says it stays stopped**, and the command that starts it.
- **A recovery that lasts only a moment sends no RECOVERED alert.**
- **The SMART cache keeps the 20 newest readings**; the Sensors badge counts the temperatures shown, and no 999,999 °C reaches the Fans page.
- **"Update now" names the app**, and a check for updates that can't start says so.
- **Waiting phone alerts go within a minute once a test gets through**, instead of up to an hour behind the retry delay.
- **What a backup left out is cut at a word or sentence**, not mid-word ("…the whole Nextcl").
- **Ask Neko says when a question is too long** (it was cut at 500 characters silently) **and when the box is empty**.
- **Ask Neko leaves out the alert and heartbeat addresses** read from where setup keeps them (it looked in the settings, where they never are).
- **A home-network address the PC no longer has (a new router) is said**, instead of a green page while home addresses and shared folders had stopped.
- **A time zone changed since setup is said**, with what to do (the monthly update, which stops the apps, could move into the day).
- **Slow connections no longer stop the page**: 200 of them made every page load fail.
- **Help has a guide for a server that got slow.**
- **A drive under LUKS or LVM gets its health (SMART) check** from the one disk under it, instead of "Physical disk mapping unavailable" forever.
- **A drive at exactly 90% is no longer "Over 90% used".**
- **A drive that doesn't answer hdparm in time keeps its own power settings, and that is said**, instead of the power-settings service failing.
- **Keyboard focus stays on its control when the page refreshes** (it fell back to the top every few seconds on the apps' ⋯ buttons, Updates, "See more", "Detect fans").
- **Nothing is covered or pushed sideways on a narrow phone at 200% zoom** (the page title was hidden under the top buttons at 320 px).
- **The processes page with over 5,000 programs lists the busiest and counts them all**; newer busy programs were left out and the count was wrong.
- **A heartbeat check-in made while the clock was ahead is not counted as missed** (a working heartbeat showed "stale" and could send a phone alert).
- **A fan speed Linux can't give (outside 0–255) is not shown as a percentage** ("Now 118%").
- **An app restart with Docker unrunnable says so plainly**, not "Permission denied (os error 13)".
- **One of something is said in the singular** ("1 day ago", "1 output", threads, lights).
- **A question typed before the PIN dialog stays in its box.**
- **A damaged phone-alert record is set aside (kept, with its date) and alerts start fresh**, instead of every alert run failing with "Invalid JSON".
- **Extra drives are listed in the order of their numbers** (d3 before d10).
- **A PC whose system disk has no UUID (Ubuntu's ZFS-on-root install, say) no longer shows "OS SSD unavailable"** as an urgent alert while it runs fine. The blank UUID column was read as "no drive there".
- **A drive Linux turned read-only after errors is shown so on newer kernels** (6.12 and later keep it "rw" with emergency_ro).
- **A RAID array that does not run (broken, or not started at boot) is a lost drive with an alert**, not a quiet warning.
- **A NAS that stopped answering is "waiting for the network storage box"**, and the NAS check and the readings no longer hang on it.
- **A drive that is connected but not the one chosen (reformatted, replaced, or another part of it mounted) is told to run setup**, not to "Reconnect it".
- **An XFS drive Linux shut down after errors shows as read-only**, with the read-only alert and its steps, instead of healthy while every job failed with "Input/output error".
- **An app SSD that turned read-only, or is full, gets its own alert with what fixes it**, not "App SSD can't be written… restart the PC" (a restart fixes neither). The dashboard's own failed write had replaced the read-only alert, or stood beside the "almost full" one.
- **A drive filling up (over 90%) says what stops when it is full and what to do before then**, as the urgent alert does, instead of "Review free space before uploads or backups".
- **A USB copy that lacks the password list says so on the dashboard**, not only "Incomplete; see the job's report".
- **The dashboard says what Tailscale needs**: a sign-in already past while Tailscale still says "Running" is "signed out" (was "phone access stops soon"); a Tailscale switched off, or waiting for your approval in its admin console, now says so and what to do (was nothing).
- **A long address in an alert's title wraps on a phone** instead of pushing the whole page sideways.
- **A greyed-out menu item's note is readable** (it measured 2.3:1; now only the label is dimmed).
- **Ask Neko takes a password in quotes out whole**: `password: "correct horse battery"` kept "horse battery".
- **Ask Neko takes out a password named in another language** (Passwort, contraseña, mot de passe, wachtwoord, senha, סיסמה, пароль), not only in English.
- **Ask Neko says plainly when it is busy** with an answer left by a reloaded page, and when its service is stopped (it said "Fan and light control unavailable").
- **Ask Neko is free for the next question when the page leaves an answer that never ends**, instead of "Neko is busy" until the assistant hung up; an assistant that hangs up at once is said as such, not as "took too long".
- **"What should I do?" on an alert opens the guide about it**, and the alerts' advice names pages the dashboard has, in words a beginner can follow.
- **DASHBOARD.md says where a forgotten PIN can be found**, and what the reset gives.

### Fixed: apps and the network
- **A media import names the files it leaves out because they are still downloading** (`.!qB`, `.part`) and how to copy them later; the finished film was never copied.
- **The home gateway stops retrying a refused start** (it looped for good) and is shown under "Starts by itself" like Docker and Samba.
- **A share name mixing Latin with Cyrillic or Greek letters is refused** ("Меdia" beside "Media").
- **Immich and Nextcloud take only a stable release** (pre-releases and drafts were accepted), and an odd answer from the release list is said plainly, not a traceback.
- **The nftables rule setup advises is inserted, so it works** (added at the end it was never reached under Arch's rules).
- **An IPv6-only home network is said as such**, not "plug in a network cable".
- **Tailscale with MagicDNS or HTTPS off says what to switch on** when nobody is there to answer.
- **A shared-folders password too long for Samba (over 254 bytes) is said plainly**, not "Mismatch - password unchanged".
- **An API key made again by hand in Sonarr or Radarr**: Prowlarr gets the current key (its link was called verified with the old one), and Seerr says where to paste it.
- **Films on a drive of their own are looked for there** when Jellyfin and the Arr apps are connected.
- **Nextcloud over another install's data folder names the folder and what to do**, not "explicit recovery required".
- **A drive's top folder with lost+found is no longer "unreadable"** when you choose your own media folder.
- **Connecting the media apps and qBittorrent has a total time limit per request**, so an app answering a byte at a time can't keep setup waiting without end.
- **The gateway step waits for Tailscale to be ready** when Tailscale answers oddly (still starting, signed out: `"Self": null`), instead of stopping setup with a Python error.
- **Samba shares exactly the folders named**: a share called `global`, `homes` or `printers` (names Samba keeps for itself), two names differing only in case, and a folder ending in a space are now refused with what to change; before, the first vanished, the second merged, and the third shared another folder.
- **qBittorrent's refused login says why**: a wrong saved password, or this PC blocked after too many tries (wait an hour, or restart it), instead of "API request failed; inspect local WebUI"; an odd answer is said plainly.
- **The media apps' connector says plainly when an app answers with a web page or an odd list**, and goes on with the other apps, instead of a traceback or "Expecting value: line 1 column 1".
- **Nextcloud's answers are read with PHP warnings around them**: setup waited 15 minutes for Nextcloud and failed when PHP printed a notice before or after occ's answer; accounts named only with digits ("0", "1") were not seen as accounts.

### Fixed: the uninstaller
- **A Desktop folder that is a link out of the home loses nothing outside it** (a real run deleted a file in /opt), and a pipe or a link to /dev/zero named like a shortcut no longer hangs the plan or fills memory.
- **`uninstall.sh --help` shows what it does, and a mistyped option changes nothing.** Only `--dry-run` was read: `--help`, or a typo such as `--dryrun`, opened the real removal menu (which still asked twice before removing anything).
- **One service reads "1 service or timer"**, not "1 services and timers".
- **Keeping your photos (or Nextcloud files) while removing the apps' data is said before the yes**: the app's database goes, so a new installation starts it empty and does not show them.

### Fixed: SD-card backup sets (the engine, not switched on yet)
- **The catalogue's copy for the host backup is private** (readable by root only). It was readable by every user, and a new catalogue was, for a moment.
- **A card never gets a set inventory it cannot read back.** The engine now stops, naming the limit, before writing a list larger than its reader takes.

### Checked
- The tests run to the end on Python 3.11.0–3.11.2 (Debian 12) as well.
- **The card's restore tool runs on Python 3.8, as it promises**: its tests now run on a real Python 3.8 in CI (they pass), so a newer Python feature in it fails the build instead of a restore on an older PC.

## v0.51.1 — 2026-11-13

Fixes only, found by a code review of 0.51.0 and by trying the restore tool on real card images: mostly in the tool that gets files back from a backup card. Nothing changes in how NekoServer is used.

### Fixed: getting files back from a backup card
- **The newest version of a file is the one restored.** A file that changed between two backups has a copy of each version, on one card or on several. The restore tool restored the oldest under the file's name and skipped the newer one as "a file is there already"; restoring several cards with one progress file did the same whichever card came first. The newest version now gets the file's name and each older one is listed as `older` (with `--rename` it is restored under `_renamed/` too). With a progress file, a newer version found on a later card replaces the older one the tool put there itself, unless that file was changed since. A second copy of the same version (made because the first was damaged) is tried when the first fails, and is not counted as a failure. Tested on cards the backup engine wrote itself (a file backed up, edited, backed up again), not yet on a real SD card.
- **A big folder restores in minutes, not hours.** For every file it restored, the tool listed the whole destination folder again, to find a name that differs only in upper and lower case. A folder of 8,000 photos took 23 seconds and one of 100,000 about an hour; 32,000 now take 24 seconds (measured on test cards). Each folder is listed once per restore, and names that differ only in case are still refused, also between two files of the same restore.
- **A restore with a progress file is as quick as one without.** The progress file (`--progress`, for several cards or after a stop) was written again in full after every file, so 8,000 files took seven minutes; they now take 10 seconds. Each restored file adds one line to it, flushed to the disk at once; a line cut off by a stop or a power cut is not counted. A progress file of the earlier tool is read and carried on.
- **A card mounted on `/mnt` itself is read.** `sudo mount /dev/sdb1 /mnt` is a usual way to mount a card, but the tool took only a card below `/mnt/`, `/media/` or `/run/media/`, and refused this one with "Mount the card under /media or /mnt". Those folders themselves count now; a folder elsewhere is still refused. Tried on an ext4 card image mounted read-only at `/mnt`: info, verify, and a restore with a progress file.
- **Restoring onto a USB stick formatted exFAT works as the guide says.** A name such a stick cannot hold (`meeting 10:30.jpg`, `what?.png`) ended as "failed: No such file or directory", with `--rename` too; it is now skipped, saying the stick cannot hold the name, or with `--rename` put under `_renamed/`. Running the same restore again without a progress file skipped every file it had restored before (or with `--rename` made a second copy of each); a file that is there with exactly the same bytes now counts as `same file`, under `_renamed/` too. Found by restoring a card onto an exFAT image (exFAT through FUSE: Linux's own exFAT driver was not there to try).

### Fixed: Ask Neko
- **A password that holds another is kept out of the question whole.** Before a question goes to the model, NekoServer takes out the apps' passwords and logins. When one of them held another (an app's login inside another app's password), the shorter was taken out first and the rest of the longer one was left in: `<removed>-Fern-Oak`. The longest are now taken out first.

### Tests
- **A setup test no longer waits for the keyboard.** The test of "none for now" at the offline-backup question meant to answer it itself, but the question had taken `input` when its file was loaded, before the test put its answer in place: the test read the real terminal, hung when it was run from one, and its check that the question is not asked a second time could never fail. The three drive questions that took `input` that way look it up when they ask (setup's own, which reaches the window, as before).
- **No test reads the terminal.** The whole suite now passes with the terminal made unreadable (every read fails, naming the test). One more test needed it: the drive size check ran into the media-apps question that 0.50.0 put before the drives, and answered it with whatever the terminal gave.
- **The lock an upgrade or a drive move holds is named once.** Ask Neko's "run this backup now" checked `/run/nekoserver-operation.lock`, written out in the runtime as well as in setup; it is in `shared.json` now, with setup's lock, and the test that keeps journals and locks from being written out twice covers it.

## v0.51.0 — 2026-11-13

Two new parts and the first fixes from the 0.50.0 sweep. One of them is not switched on yet: read "SD-card backup sets" before you count on it.

### New: SD-card backup sets (the engine and the restore tool; not switched on yet)
- **The copy engine** that puts photos and personal videos from Immich onto a numbered set of SD cards, USB sticks or external drives, and asks for the next card when one is full. Every file is checked against its checksum before it counts as backed up; a card pulled out, a power cut or a crash at any step leaves nothing counted that is not on the card, and the next run finishes or undoes what was half done. The catalogue of what is on which card is kept in SQLite on the server, and each card carries an inventory of the whole set, so the catalogue can be rebuilt from the cards.
- **Not switched on yet:** no service, timer or dashboard button runs the engine in 0.51.0; setting it up comes in a later release. Nothing is copied to a card yet.
- **The restore tool goes onto every card** (`neko_restore.py`, with its guide `CARD-RECOVERY.md`): on any Linux computer, with Python 3 only, it lists, checks and restores the files on one card, and says which card of the set holds a file it does not have. It never overwrites a file of yours.
- **The runtime is built statically** (musl, SQLite compiled in), so the same binary runs on every supported system.
- **How it was tested:** unit and crash tests, and the 13 loop-device cases on real ext4 cards (`tests/cardset-loop-tests.sh`: killed at each of the 9 points between the commit steps, the card pulled, the card back). Not yet on a physical SD card.

### New: Torrentio as a download source
- **Torrentio** (a Stremio add-on, not in Prowlarr's catalogue) is a download source NekoServer adds to Prowlarr itself, as a custom definition. Setup's source picker offers it after the install and never ticks it for you. It searches the way Prowlarr 2.7.0 runs it: one path per search, movies or series chosen by category.

### Changed: Ask Neko
- **The model's download and loading get the lowest disk priority**, so pulling a model does not slow down the apps or the backups.

## v0.50.0 — 2026-11-12

Setup was rebuilt around one idea: you choose once, approve once, and setup does the rest. It no longer needs three drives (one is enough), asks far fewer questions, asks nothing after the approval but what needs the running server, and never asks you to vouch for something it can check itself. A server that is already set up keeps exactly the apps, drives, logins and backups it has.

### New

**Setup's pages**
- **One first page, "What would you like this server to do?"** Every part is a switch, chosen once: Photos and phone backup (Immich), Movies and shows (Jellyfin), Music (Navidrome), Personal files (Nextcloud); then a TV connected to this PC, alerts on your phone, a warning when the server stops checking in, a local AI assistant; and whether your drives are in a network storage box. Any combination works, none of the apps included.
- **"Also find and download new ones"** is a small switch inside the Movies and shows card and the Music card, on unless you switch it off. On adds Seerr, Sonarr, Radarr; Lidarr; Prowlarr and qBittorrent. Off leaves Jellyfin, or Navidrome, alone.
- **The storage page, "Where should NekoServer store your apps and files?"**: a line for the apps, a line for your media and the backups, an optional offline backup, and a line for where Immich's photos, the films and shows, the music and Nextcloud's files are kept. Each line is a list of drives; a drive that cannot be used for a line says why (too small, already chosen, the disk Linux runs from for the offline copy, a network share for the apps).
- **"Media you already have"**: films, shows or music on another drive or a NAS are used where they are (nothing copied), with new ones saved there too if you like, or copied into the library. A music folder on a network share is asked about once, "Back this up too?" (yes unless you say no), and the nightly music copy then takes it.
- **The accounts page**: strong passwords made for you (Enter takes this), or your own logins, one row per app, with the dashboard PIN and the shared folders' password made for you or typed. **Show login** shows any of them.
- **The backups page**: when the backups run and how many nightly backups are kept, and a table of what is backed up, where, when and how far back, which also lists what is not backed up (films and shows, music while its copy is off, your own folders).
- **One approval.** "Ready to install NekoServer" lists what will be installed, what is left out, what is always set up and what setup will still stop to ask. One button, **Install selected apps**, starts it; in the terminal `yes`. On a server that exists the page is "Review your changes", the welcome says nothing changes until you approve, and the review says what is kept.
- **After the approval** only the Tailscale sign-in, a drive short of room, the download sources and the phone page stop setup. Lidarr's and Seerr's profiles are picked without asking.
- **Download sources from a list you can search**, once Prowlarr runs: Prowlarr's whole catalogue with a search box and tick boxes, the recommended ones (The Pirate Bay, YTS, EZTV, those the catalogue has) ticked, so Continue (or Enter alone) takes them. One Prowlarr refuses gets a Retry page; the rest still go in. A server whose Prowlarr has sources already keeps them and is not asked: an update or a rerun stops at nothing after the approval.
- **The phone page, "Use your apps away from home"**: status rows for what setup checked itself, each passed, not yet or not known, with the reason and the next step.
- **The finishing page**: what is ready, what a program checked, what you tried yourself and what is still waiting, each with its own Retry, and the dashboard's address and PIN in words.

**Drives**
- **One drive is enough.** A drive of its own, or the disk Linux runs from, can hold the apps, the media and the backups; any number of drives works, in either order. The same-drive warning is asked once.
- **An app's files can be kept on a drive of their own**: Immich's photos, the films and shows, the music, Nextcloud's files. Such a drive is checked, mounted and guarded like the others; while it is away its apps stay stopped and nothing is made in its place, and music on it is in the nightly music copy.
- **Everything connected is shown** before you choose: each drive's size, kind, model, label and how full it is, network shares mounted on this PC too, and for one that cannot be used, the reason.
- **The offline backup is optional.** "None for now" is saved and the weekly copy left out; the next setup run offers it again. A drive under 16 GB says it is too small.
- **A NAS can share folders over NFS** (experimental), beside iSCSI disks. Each folder is tried out before it is used. A NAS that is off never keeps the PC from starting; the apps that use one of its folders stay stopped until it answers, then its folder is mounted again and they start.

**While setup runs**
- **"Retry this step".** A step that does not finish says why and what usually fixes it (no internet, another program installing packages, Docker not running, a full drive, a drive not connected, a download that timed out, Tailscale still getting its certificate), and can be tried again without starting setup over.
- **A test alert and a test check-in**, each answer of the server said in its own words (a wrong address, busy, a server error), and a retry passes only on a good answer.

**The setup window**
- **Night and Lamplight** looks, with a button to switch.
- **Every question has its own words**: a short title, one plain line, and buttons that say what they do.
- **The recovery menu and the uninstaller** open the window too. The terminal alone still does everything.

**Recovery**
- **The recovery menu has three sections**: restore something from a backup; check or repair a drive; fix damaged backup copies. A restore is chosen first, then shown whole and approved once, and always goes into a new folder. A replaced drive is noticed and asked for; Enter takes the recommended answer.

### Changed

- **Backups kept: 3, from 1 to 7.** A new server keeps the newest 3 nightly app backups and 3 nightly settings backups (it was 7). A server that keeps a count from 1 to 7 keeps it; one outside is reviewed and nothing is removed until you choose.
- **The extras are off on a new server** unless you switch them on. A server set up before keeps what it has.
- **Music no longer needs Movies and shows**: Lidarr comes with Music's own download switch.
- **The home network is not asked about.** With several connections setup takes the cable before Wi-Fi and says which.
- **Addresses stay off until the logins are verified.**
- **qBittorrent's login is made and used by setup.**
- **A drive is named the same way everywhere**, by its number and description in the list, and by what this server keeps on it.
- **A group switched off on a server that has it** is stopped and keeps everything.
- **An update keeps the logins** of the apps whose settings were kept, and NekoServer's own Tailscale routes.

### Fixed

From the 0.50.0 gate on virtual machines (a fresh install in the window, one drive in the terminal, two drives with a network share and films already there, an update of a 0.48.2 server):
- The one-drive layout could not be chosen, and the runtime refused two roles on one drive.
- One drive was offered twice in the photos question ("the media drive" and "the SSD"), and the photos line spoke of a USB copy that was not chosen.
- Questions were asked after the approval: the accounts page, the backup times, the PIN, the shared folders' password, "Add a media source?", Lidarr's and Seerr's profiles, "Did you finish what was left in the apps?"; on an update, the films question and "Change any of these answers?" a second time.
- An update was told as a first install ("Nothing is installed yet", "Apps to install", "about an hour").
- The logins question refused Enter alone, though its first answer is the recommended one; so did the recovery menu's.
- The welcome asked for three data drives.
- The backup-times page named the music copy with Music off, and asked the weekly USB copy's day and time with no copy to make.
- The offline drive: an 8 GB drive was offered with nothing said; a drive just chosen for music was offered too; a drive was asked for with nothing to copy; "none" said to edit my-config.json.
- Wording named apps the server does not have ("your apps, photos and music" with Photos off).
- The films, shows and music were in no backup and in no list; music on a drive of its own was in no backup.
- Docker stopped during the connecting step was told as each app failing, not as Docker down.
- The monthly update and app updates refused every server with the new existing-media folders ("Uncovered container bind mount").
- With a group's drive away at the start, Docker made its folders on the system disk and Lidarr started there; the dashboard's stopped list was incomplete.
- A share away at the start: its apps started on the empty folder and the dashboard said nothing.
- The alerts test said a busy server (429) was a wrong topic, a server error (500) a wrong address, and a retry passed with no request sent.
- After a restore, an app whose settings were kept was given new logins; NekoServer's Tailscale routes were lost.
- A replaced drive was not noticed by setup's first page, and a retry forgot the fix.
- A group's drive replaced needed an edit of the settings.
- The uninstaller did not list a group's own drive or the person's folders and shares.
- A network share mounted on the PC was not in the drive list.
- The fresh install stopped at the welcome on a PC with no settings yet (a change made during the gate).
- With every app off, the home-addresses step failed and setup ended "almost ready".
- "Continue unfinished setup" showed the first page, the offline drive question and "Change any of these answers?" again before going on.
- The finishing page offered tries for apps this server does not have.
- `sudo bash uninstall.sh --dry-run` crashed without root.
- Ask Neko's memory said "0.0 GB free" where it meant free memory less the 2 GB kept for the apps; each number is said now.

**The setup window**
- Choosing something no longer moves the page.
- Three steps whose questions reached only the terminal now ask in the window too.
- A question is no longer missed because of when its file was loaded; an answer that was not delivered can be sent again.
- A long list is shown whole with a search box.

**Ask Neko** (from the review of 0.49.0)
- Approve installs only the version the card showed.
- An assistant that needs a look no longer stops the first checkup.
- Changing the model counts its download in the space check; a model named without a tag is not downloaded again at every run.
- An answer cut off part-way is marked as such; no fix or bug report is read from it.
- Leaving the page stops an answer that is still streaming.
- Missing, old or future-dated readings are said as such.
- Drive free space reaches the assistant.
- A copied bug report never carries a password typed into the question.
- Copy works, or says so, on a page without a clipboard.

### Removed

- **Three drives are no longer required**, and the disk Linux runs from is no longer refused.
- **Typing a drive's name to confirm a choice**, and **typing SECURED** to switch the apps' addresses on.
- **"Ready to start? [yes/no]"**, "Install the media apps too?" and "Have you completed this step successfully?".
- **The question about which connection is your home network.**
- **LinuxTracker** as a suggested download source.

### Not in this release

- **An installation drive for one group's apps** (its settings and database on a drive of its own): built, but its gate failed with the drive away, so it is not offered; it moves to 0.51.x. The apps are installed together on one drive, as in 0.49.0.
- **Torrentio** is not in Prowlarr's catalogue (it is a Stremio add-on), so it is not a recommended source; to 0.51.0.
- **"Back this up too?" for films and shows** on a share: NekoServer has no backup job for films; they are listed as not backed up.
- **Spin-down** covers only the media HDD; other drives keep their own power settings.

### How it was tested

On the release commit: 2409 Python tests (19 skipped) and 559 Rust tests pass, `cargo clippy --all-targets -D warnings` is clean, and no function this release made longer is over a cognitive complexity of 15. The gate ran on three virtual machines on 2026-11-12: a fresh install in the setup window, one drive in the terminal, two drives with a network share and films already there, and an update of an installed 0.48.2 server (with an update cut off midway and put right at the next start). Its failures are fixed above; the rows and what they looked at are in the gate results. Not tested on the gate: the assistant's model on the small VMs, the phone on mobile data, a real NAS or ZFS box, and real hardware (a TV, a controller, removable media).

### Known limits

- NFS was tried on virtual machines and with unit tests, not yet on a real NAS box. Folders shared the Windows way (SMB) are not supported.
- A NAS used over iSCSI and NFS at once is not offered: choose one for both drives.
- Restore and repair are in the terminal menu (the window follows it); they have no pages of their own yet.

## v0.49.0 — 2026-11-10

One new, optional part, the one you asked for: an AI assistant inside the dashboard, "Ask Neko". Nothing else changes how NekoServer is used: without the assistant a server works as on 0.48.2, and the settings, timers and units setup writes are the same apart from the release number.

### New: Ask Neko, an AI assistant in the dashboard (optional)
- **What it is.** A page of the dashboard, **Ask Neko**, right under Home. You ask what a reading means or what to do about a problem; each item under **Needs attention** has **Ask Neko about this**. The language model runs on the server itself (Ollama), so nothing you ask leaves your home. ASSISTANT.md says all of this in more detail.
- **Off unless you choose it.** Setup asks once, after the dashboard step, and the setup window has a switch for it. Asking Neko needs the dashboard PIN, so without one setup asks for it there, and without a PIN nothing is downloaded. Before anything is downloaded it also checks the processor (64-bit, with SSE4.2 on Intel and AMD), the memory free with your apps running, the SSD space, and that port 11434 is free (an Ollama of your own keeps it, and nothing is installed). These checks read kernel files and Python's own library, so no extra tool is needed. A run with nobody at the terminal never installs it.
- **A choice of model, with what each costs this PC.** "No assistant" (Enter), then each model that fits, the biggest marked recommended: its download, the memory it uses while it answers ("about X GB of your Y GB"), up to half the processor cores and what that slows (a film Jellyfin converts, new photos in Immich), and that its memory is free again five minutes after the last question. A model that does not fit gets one line with the memory it needs. `qwen3.5:2b-q4_K_M` (3 GB), `qwen3.5:4b` (5 GB), `qwen3.5:9b` (9 GB), each the model's own memory while it answers (measured: 2.2, 3.7 and 6.7 GB) with 20 % to spare, and its hard limit; the memory is only what is left after a reserve for the other apps (at least 2 GB, or 20 % of the memory), measured again on every setup run, and a running assistant is stopped when it no longer fits.
- **What Neko reads, with secrets out.** Your question, a short summary of the readings, and for an attention item its text and the last 40 lines of its service's log. Passwords, keys, tokens, cookies, Tailscale keys, e-mail addresses and every app password and secret NekoServer keeps are taken out before the model sees anything.
- **Fixes only from a short list, approved by you.** Neko may suggest restarting an app, looking for updates, updating an app that has a version waiting, or running one of four backups now. The server checks each suggestion against the list and what is installed, the page says exactly what will happen (the app snapshot pauses the apps for a few minutes), and it runs only when you press **Approve**, with the PIN on every device, the server too. A backup is refused while setup, an upgrade, another backup or an unfinished job runs. Anything else is refused and logged; Neko never runs a command of its own.
- **A bug report, never a change.** When the cause looks like a bug in NekoServer, Neko writes a report (version, question, what the server showed with the secrets out, a fix in words) to read and copy. Nothing is sent anywhere.
- **NekoServer works the same without it.**
  - Ollama runs as a project of its own on 127.0.0.1:11434 only, with a hard memory limit and no swap (a model that needs more is stopped, not the server), half the cores at most, the lowest priority, and the first thing Linux stops when memory runs out. One model and one question at a time.
  - Its setup step never fails setup ("AI assistant needs a look", or "not available on this system", with the reason). No other step, service or timer needs it; the backups, updates and recovery menu never call it; an upgrade never goes back because of it.
  - Stopped, its model missing, out of memory, too slow or answering nonsense: Ask Neko says "Neko is not available right now" with the reason, and nothing else changes. TESTING.md: safety rule S08, controlled failures F07 to F11.

### Found while trying it on the test machine
- **The first design froze a 6 GB server.** The assistant's memory limits were first worked out from the total memory (the model's need or 40 %, and 2 GB for a chat page), without counting what the other apps already used. On the test machine they came to 5 GB with 1.6 GB free, and the first question stalled the whole server under memory pressure for twelve minutes (no SSH, no out-of-memory kill). Now the model gets only what is free with the other apps running, less their reserve, as a hard limit; on that machine setup says there is not enough free memory and installs nothing.
- **An assistant with an address of its own held up every app's address.** The first design gave the chat page a home and Tailscale address; the gateway's check of the running apps found no row for it and refused all of them. With the chat now inside the dashboard, the assistant has no address of its own.
- **Asking needs the PIN on every device, the server too.** The page first asked for the PIN only away from the server, and the server refused the question there. Asking is an app action like Restart app, so the page now asks for the PIN everywhere, and setup sets the assistant up only once a PIN exists.
- **"Not downloaded yet" with the model there.** The check looked for the model's files where an older Ollama kept them. It now asks Ollama itself which models it has.
- **No answer within the time limit.** Qwen3.5 thinks before it answers unless told not to; on four cores that took the whole three minutes. Neko now asks for the answer at once.
- **Answers at a crawl.** Ollama started one thread per core while it may use half of them, and its threads waited for each other: about one word in two seconds. Each question now names the threads of its processor share; the same question then took 4 to 16 seconds.
- **A suggested fix was missed.** The small model wrote its ACTION line in bold with a colon after it. The server and the page now read past such dressing; a fix outside the list is still refused.
- **"an error was encountered while running the model: unexpected".** That is what Ollama says when the kernel ends the model for the apps' sake. Neko now says the model was stopped because your apps needed the memory, and to ask again in a while.
- **Stars and ticks in the answer.** The small model writes Markdown, and the page showed it as it came ("**running too slow**"; a bug report that began with a line of stars). The page now shows plain words, with a dot for a list item. When the browser refuses copying, the bug report is selected and the page says so.

### How it was tested
- Python tests (1574, on openSUSE Tumbleweed with Python 3.13; 67 in tests/test_assistant.py and 8 for the page in tests/test_dashboard_page.py) and Rust tests (510, Rust 1.99; 28 in assist.rs) pass; ruff, rustfmt, clippy and Prettier are clean. Among them: planted secrets never reaching the model, Ollama stopped, the model missing, killed for its memory, too slow, a garbage answer, repairs outside the list, the PIN, Ollama on 127.0.0.1 only, the choice list per memory size, and no checking tool run.
- The Ask Neko page was tried in a browser against a stand-in server, on a desktop and at phone width: the question from an attention item, the answer as it came, the repair card and Approve, the bug report.
- The golden-file tests changed only by the release number and the new `"assistant"` settings in the settings copies.
- **A fresh install** from the clean Debian 13 desktop snapshot of the test machine (6 GB of memory, 4 cores), answered as a person would: 31 of 32 steps, the phone step pending as on every release. With every app running there was 0.4 GB for a model, so setup offered none and said why; the six private addresses answered over HTTPS with valid certificates.
- **A model named by hand** (`qwen3.5:2b-q4_K_M`): refused with the apps running; installed once they were stopped by hand, with its 3 GB limit, no swap, and port 11434 on 127.0.0.1 only. Through the dashboard's own interface: a question without a PIN session is refused; with one, the answer came in 4 to 16 seconds with a redacted excerpt of the app's log; a second question meanwhile is told Neko is busy; a fix outside the list is refused and logged; the approved update check ran.
- **Ollama stopped (TESTING.md F08):** Ask Neko said "Neko is not available right now: the AI assistant does not answer", and the dashboard went on as before. (The media apps were still stopped by hand from the step above, so their own pages were not part of this drill.)
- **Memory needed elsewhere (F09):** with all 16 app containers and the desktop running, the model still fitted and answered in 16 seconds: no harm, no restart. Then Immich was made to load its own models until the PC ran out: the kernel ended Neko's model first (its out-of-memory score is the highest), the question ended with a plain reason, every app's page kept answering, and Ollama came back once and stayed idle (no restart loop). A second, far bigger Immich model then did not fit even without Neko and was ended too; that was the test's doing. A model killed inside its own hard limit was seen in the measurements: the 9b under a 4.5 GB limit, with the machine fine.
- **Setup run again with every app running:** it stopped the assistant ("not enough free memory: qwen3.5:2b-q4_K_M needs about 3 GB free, and this PC has 1.0 GB free with your apps running and room kept for them"), listed it under "Not available on this system", and finished every other step. The model stays on the SSD.
- **The real page on the installed server**, in a browser (apps stopped by hand so the model fitted): "Ask Neko about this" on an attention item, the PIN dialog, the answer arriving, a repair card and **Approve** (Jellyfin restarted, "Done.", one item fewer under Needs attention), **No, thanks** ("Not done."), the bug report box and Copy, and the page at phone width.
- **On a phone** (the Android emulator over Tailscale): the phone reached the server and opened all six private addresses; the dashboard showed 10 of 10 apps and no Ask Neko entry, as it should with the assistant stopped. Ask Neko itself was not tried on the phone: this test machine has no room for a model beside its apps.

### Known limits
- The test machine could run Ask Neko only with its apps stopped, so asking from a real phone was not tried; the page was tried at phone width in a desktop browser.
- The smallest model's answers are sometimes wrong, and the fix it suggests is not always the fitting one. The card says exactly what a fix does, and nothing runs without Approve.
- The model runs on the processor only; a graphics card is not used.
- Ollama is updated by NekoServer releases, not by the weekly app updates.
- On a busy server answers are slower: the other apps come first by design.

## v0.48.2 — 2026-11-09

A cleanup release: less repeated code, the tests that freeze what setup writes, and the written standard every release is now tested by. Three fixes carried from the 0.48.1 review come with it. Nothing changes how NekoServer is used; the new report lines are named below.

### Cleanup
- **Seven places that did the same thing now share one.** The setup window and the terminal start a desktop app through one function; the upgrade and the drive move read their records and check each other's locks through two shared helpers; Debian and the Fedora family settle half-installed packages through one method; two of the four file-checksum functions became the shared one (the other two read in blocks and check the path first, so they stay); the runtime's app port lookup has one copy; the app, host and music backups write their nightly timer through one template; the setup window enables and disables its answer controls in one place. Every unit, timer and settings file setup writes is byte for byte the same as in 0.48.1 (the new golden-file tests compare them).
- **The search found nothing else to remove.** Every file in the repository is used, no test duplicates another or tests code that is gone, and the dead-code tools report nothing.

### Tests
- **Golden-file tests of everything setup writes for systemd and the runtime.** For four fixed setups (the defaults, libraries on the media drive with no USB drive, a settings file from before 0.48.0, and backup times that cross midnight), every unit, timer, drop-in and job settings file (224 files) is rendered and compared byte for byte with a kept copy; a change shows as a diff. A release bump regenerates them with one command (tests/golden/README.md).
- **The test standard.** TESTING.md is how every release is tested: nine fixed user journeys with concrete expected results, seven safety rules with the guard that enforces each and the tests that assert it, six controlled failures, compatibility fixtures, one record format for every case, and a gate report that says passed, failed, skipped or not tested. tests/COVERAGE-MAP.md says what the 0.48.1 gate proved and what it did not, and links each 0.48.1 fix to its regression test. tests/golden/BASELINE-0.48.1.md keeps the numbers this release is measured against.

### How it was tested
- Python tests (1495, on Ubuntu 24.04 with Python 3.12; five tests of the removed 0.21.0 path are gone, fourteen for the Tailscale certificate check and the mutation-pass gaps are new) and Rust tests (480, on Arch Linux with Rust 1.99.1, the one CI uses) pass; ruff, rustfmt and clippy are clean, and Prettier and the setup window's page tests ran on Arch Linux with node 26. The golden-file tests passed unchanged across the cleanup; the version bump changed only the release number in their paths. A mutation pass over the code the 0.48.1 and 0.48.2 fixes added caught 198 of 198 Python and 29 of 32 Rust mutants; the one real gap has a test now.
- The release gate ran on a clean Debian 13 PC with a desktop (a virtual machine), following TESTING.md: a fresh install with the default answers (31 of 32 steps, the phone step left for the person), every backup once with test data in the apps (all pass, and every test file, photo and song is byte for byte the same afterwards), two timers moved two minutes ahead (both started their jobs), setup run again (32 of 32; the first checkup passes 79 checks and no longer flags Immich), and the restore menu for photos from the USB drive, Nextcloud files and app settings (every restored file matches its checksum). The phone reached all six addresses over Tailscale, but the pages could not be checked: Let's Encrypt refused the server's certificate after the test machine's many reinstalls this week, which is how the Tailscale step's missing check was found. The Tailscale step's fix was then run on that same machine: it now stops with the certificate reason where it used to pass. The gateway code is otherwise unchanged since 0.48.1, whose gate opened the dashboard on the phone.

### Setup
- **The Tailscale step checks that the phone addresses really open.** It ended as done once the private routes were in place and HTTPS was switched on for the tailnet, without checking that Tailscale had got the HTTPS certificate for this machine. Without one, every app address on the phone hangs and shows a blank page, and nothing said why (seen on the 0.48.2 gate, where Let's Encrypt had refused the certificate: it gives a machine name at most five a week). Setup now opens the dashboard's address with the certificate checked, trying for up to 90 seconds since Tailscale fetches it on the first connection. When it does not open, the step waits for you and says why, with the time Let's Encrypt allows the next certificate when Tailscale's log names it; the checkup's Tailscale row says the same. New text: "Tailscale has not got the HTTPS certificate for <name> yet, so the app addresses on the phone do not open. ... Run  sudo bash install.sh  again later; it checks again." A phone you confirmed before stays confirmed.
- **The first checkup waits for the containers its own backups restarted.** The checkup runs the Immich database backup, which pauses and restarts Immich's containers, and inspected the server two seconds later: their health checks were still running, so the finishing screen said "something needs a look" and the dashboard's checklist kept "Immich needs a look" until the next setup run (seen on the 0.48.1 gate; present since 0.41.1). The checkup now looks again every 10 seconds for up to two minutes while a failing check is only a container still starting, as the gateway step already did; anything else wrong is reported at once, and so is a container still not up after the wait.

### Backups and updates
- **The weekly USB copy takes the newest database copy and password list that pass their checksum.** When the newest Immich (or Nextcloud) database copy on the HDD, or the newest sealed password list, failed its checksum, the week's copy reported the damage and copied nothing, leaving the USB drive without a fresh copy for as long as the damaged one stayed the newest. It now passes the damaged one over and copies the newest one that still matches, and the report names both: the copy that failed and was skipped, and the one copied instead. With no sound copy at all it behaves as before (nothing copied, the damage reported).

### Upgrade
- **Upgrading straight from 0.21.0 or 0.16.0 is no longer handled.** Setup recognised the exact Compose files those 2025 releases wrote and rewrote them; nobody runs them any more (0.41.2 already said so). Upgrade to 0.41 or later first.
- **Tidy: the release folders an upgrade protects.** `upgrade_needs` also protected the name of the folder the new release's setup runs from, which is always `nekoserver` and never a release folder, so the line did nothing; it is gone, with a comment saying why. Nothing changes in what is kept or removed.

## v0.48.1 — 2026-11-09

Fixes only, from an outside review of 0.48.0: nineteen things in setup, the upgrade tool and the backup jobs, most of them gaps the new backup-times question left. Nothing changes how NekoServer is used; a few lines setup says are new, each named below.

### How it was tested
- Python tests (1476, on Ubuntu 24.04 with Python 3.12 and on Arch Linux with Python 3.14, where the runtime was built and node is present so the setup window's and the dashboard's page tests ran too) and Rust tests (477, on Arch Linux with Rust 1.99.1, the one CI uses) pass; rustfmt, clippy and shfmt are clean. ruff and Prettier were not run on this PC; CI runs them. Each fix has a unit test that fails without it.
- The release gate, a fresh install with a desktop on a clean Debian 13 PC (a virtual machine) with the phone checks, is run before this release is merged; it had not run when this entry was written.

### Setup
- **Immich's weekly database copy lands on the right day when its 45 minutes cross midnight.** The copy runs 45 minutes before the weekly USB copy, but it kept the USB copy's weekday: a USB copy at Sunday 00:20 put the database copy at Sunday 23:35, 23 hours after it instead of 45 minutes before. The database copy's timer is now written for the day before when the subtraction wraps past midnight (Saturday 23:35). A server set up before 0.48.0, where the database copy has a time of its own, keeps the USB copy's day as before.
- **On a server set up before 0.48.0, Enter at the backup times no longer moves them without a word.** Such a server gave the music copy, the copy of this PC's own settings and Immich's database copy times of their own. The drives step showed only the daily, weekly and monthly times and said Enter keeps them, then saved the three, from which the other jobs are placed at fixed distances from the daily time: they moved silently. Now, when every answer keeps the time shown and saving would move one of them, nothing is saved and the log says "Backup times kept as they were"; when an answer changes a time, setup says which jobs move before it saves ("With these times the music copy moves from 03:45 to 22:30"). The setup window's page goes through the same code.
- **Setup run again shows the backup times the settings really hold.** The "Last time, the optional questions were answered this way" line took the backup times from the answers kept on the SSD, and `no` left the settings as they were: with a settings file made again from the template (04:15, Sun 03:00, 02:30), the terminal showed the old times, you kept them in words only, and every timer was written at the template's times. The list now shows the times the settings hold, and when they differ from the remembered answer the drives step says so ("The backup times in the settings (...) are not the ones chosen last time (...), so they are asked again") and asks the questions instead of offering to keep them.
- **Enter never keeps a monthly time the maintenance step refuses.** The monthly question offered the server's current time as its default, and Enter, Ctrl+D or the window's "Skip for now" took it unchecked. When `maintenance.night_end_hour` had been lowered since (to 2, say, with the monthly check at 02:30), the maintenance step then refused the time. The default is now the latest time with the same minutes that is still before the night's end (01:30), the prompt says why ("02:30 is not before 02:00"), and the setup window's page shows the same default.
- **A weekday typed in lowercase no longer blanks the setup window's day selector.** "sat" typed in the terminal reached the window as typed; its selector knows only "Sat" and showed nothing. The answer is recorded in its capitalised form.
- **Only a full setup run changes the backup times.** The drives step asked them in every run that reached it, and nearly every step needs the drives step: `sudo bash install.sh --module host_backup --apply` (or `--profile`, or `--retry-failed`) saved new times and rewrote only that step's timer at them, leaving the other jobs at the old ones. A run that does not cover every step that writes a timer now says "Backup times are changed only by a full setup run (sudo bash install.sh); this run keeps ..." and asks nothing.
- **A NAS disk that cannot be inspected stops setup instead of passing as empty.** When `lsblk` failed, or gave an answer that could not be read, or listed no row for the disk, the LUN was described as "empty: no filesystem yet" and the step offered the command that formats it. Setup now stops with "LUN n could not be inspected (reason); nothing was changed. Run setup again.", and a disk whose size is not known is said to be "size unknown" rather than shown as "?".
- **Ctrl+C during the first checkup still reaches the finishing screen.** The checkup says it may be stopped, but stopping it left setup before the finishing screen, and the setup window never heard that setup had finished. One line now says "First checkup stopped" and how to run it later (`sudo bash install.sh` again), and the finishing screen follows.
- **The setup window's Start button comes back after a refused start.** When setup's server answered Start with 409 (the settings file cannot be read right now, or setup has started already) the button stayed disabled at "Starting…" and nothing said why. The reason is now shown in the page's note and the button is itself again, to press once more.
- **The setup window's Send works again after the backup-times page.** The page's three rows are required inputs of the same form as the plain answer field; when a later question came they were only hidden, and hidden required inputs still stopped the form from sending, so Send did nothing from then on. Off the page the rows are removed.
- **The setup window's header wraps in a narrow window.** Below about 600 px the logo, the name, the progress bar and the badge stayed on one line and the badge was clipped; in the narrow layout the header wraps and the progress bar takes a line of its own.
- **Documentation.** The README links the wiki's Architecture page (how the parts connect) under the documentation links, and GUIDED-SETUP names the backup times among the optional questions a later run offers to ask again.

### Upgrade
- **A runtime copy hidden by a way back that was cut off gets its name back.** The way back to an older release hides the newer release's runtime copy under another name, with a link at its own, while the older setup runs, and only the end of that run gave the name back. When the way back was cut off while the older `install.sh` was still starting (a power cut, the PC out of memory, `systemctl stop` of the upgrade unit), the next start found the server whole and closed the record without touching the copy: the link stayed for good, and every later setup of that release failed with "Refusing symlink path". Closing the record, at a start or after a setup run by hand, now gives every hidden copy its own name back first.
- **A failed step and an `install.sh` refusal no longer pass for a step that waits for you.** Setup's exit code 1 meant three things: a step that only waits for you (Tailscale's sign-in, say), a step that failed, and `install.sh`'s own refusal before setup ran (the setup lock held by another run, its preflight, a missing prerequisite). The upgrade took every 1 for the first: a step new in the release that failed went unseen and the upgrade was reported installed and checked, and a refusal, on the upgrade or on the way back, was accepted and the later check blamed the services while the real cause was only in the log. Setup now ends with 5 when a step failed and 1, as before, when a step only waits; the upgrade also reads the run's log, where a FAILED line is a failed step (also from a release before this one) and a run with no Finished line never reached setup, so `install.sh` refused, and the log's last words are the reason.

### Backups and updates
- **A weekly USB copy that gives way to the monthly run is no longer recorded as a failure.** When the 1st fell on the weekly day, the monthly run copied the USB drive itself and the weekly copy found it at work. That was right (0.47.10's known limit), but the weekly copy's "did not start" message was recorded like a real error: the USB backup read "fail" over the monthly run's pass, and the dashboard showed the external backup failed for a week. The weekly copy now records nothing, as when it gives way to setup, and the weekly USB service exits 0 with its message instead of ending in error. The message is unchanged.
- **A USB drive the monthly check could not check no longer overwrites the weekly report.** The monthly run's checksum check of the drive runs the weekly copy with every file compared and recorded its result as the weekly job's. When the drive was full or would not mount, the monthly run tolerated it ("no damage found, the snapshot and updates go on") and said so in its own report, but the weekly job's last pass had already been replaced by a "fail" with that reason, which the dashboard showed against the USB backup. A problem the monthly run tolerates now leaves the weekly report as it was; a pass, files left out and damage found by the checksums are still recorded, since they are results of the copy itself.
- **The nightly app snapshot says when room was made by cutting the history short.** On a tight HDD it removes complete snapshots, oldest first, until the new one fits, keeping the newest as the one good copy. The number the settings keep (`app_backup.keep_snapshots`, 7 by default) was never consulted, the only trace was a line in the journal, and the job ended "pass": you believed you had a week of history when one or two nights were left. The job now ends "partial" when fewer than the kept number remain, saying how many were removed and why, and the dashboard shows it like the other partial results. Nothing changes when the drive had room.
- **The monthly update's retry after the autumn clock change is set for tomorrow, not today.** A monthly run that gave way to setup, or failed, tries again the next night; tomorrow was worked out as now plus 24 hours, as a local date. On the night the clocks go back the day has 25 hours, so from any moment before the repeated hour that was still today: the timer was set for a time already passed, never fired, and the report said the update would try again that night. Tomorrow is now the calendar day after today in the server's zone.
- **The host snapshot's protected complete snapshot is chosen in the pruning's own order.** A host snapshot made with Steam open leaves Steam's files out, so the newest snapshot that has them is protected from pruning. It was chosen by sorting the snapshot names, while the pruning counts a snapshot dated more than a day ahead (made while the clock was wrong) as the oldest and looks only at this user's private snapshots: a future-dated snapshot became the protected one, and the real newest complete snapshot could be pruned away. Both now count the snapshots the same way.

## v0.48.0 — 2026-11-08

Setup now asks when the backups run: one daily, one weekly and one monthly time, in the terminal and on one page of the setup window. That is the one change in how NekoServer is used. Before it, four fixes from a second outside review of 0.47.10, each a gap one of 0.47.10's own fixes left.

### How it was tested
- Python and Rust tests pass; ruff, Prettier, shfmt, rustfmt and clippy are clean. Each of the four fixes has a unit test that fails without it; the way back is tested against a copy of 0.47.9's own guard.
- A fresh install with a desktop on a clean Debian 13 PC (a virtual machine): the setup window showed the three times on one page, refused a monthly time after 06:00, and its answers reached setup and the settings; the timers were written from them, and the daily snapshot, the weekly USB copy and the monthly check (at 01:00, with the clock moved) each started from its own timer and passed. Setup run again showed the times among the kept answers and did not ask them.
- The way back from a stuck upgrade, on a fresh 0.47.9 install: 0.47.9's own upgrade tool, upgrading to 0.48.0 with its check made to fail, stopped at its own guard ("this server already runs 0.48.0"), as reviewed. 0.48.0's `upgrade.py resume` then put 0.47.9 back past that guard: the services and the dashboard run 0.47.9, the check passed, the record is closed, and 0.48.0's runtime copy has its own name back. When 0.48.0 itself was whole and passed its check, the same command closed the record and kept 0.48.0 instead.

### Known limits
- An upgrade from the dashboard is run by the upgrade tool of the release the server runs. From 0.47.9 that is 0.47.9's own tool, which a newer release cannot change: if its check fails after the new setup has rewritten the services, its way back still meets 0.47.9's guard, the dashboard says putting 0.47.9 back did not pass, and the upgrade waits. Then run `sudo python3 /srv/nekoserver/installer/releases/v0.48.0/upgrade.py resume` (`/srv/nekoserver` is the SSD folder, `data_mount` in your settings): it uses this release's fixed code, and either keeps 0.48.0 when it is whole and passes its check, or puts 0.47.9 back (both tried on a VM). Upgrades from 0.48.0 on, and the resume after a power cut, have the fix.

### Fixes
- **Putting an older release back is no longer stopped by that release's own guard.** 0.47.10 let the way back past the guard of 0.47.10 and later, but the guard that runs is the one of the release being put back, and a release before 0.47.10 knows nothing of the upgrade's record: with the services still pointing at the newer runtime it stopped with "this server already runs ...". While the previous release's setup runs, the newer release's runtime copy now has a hidden name with a link at its own name: the guard and the cleanup count only real folders, every service still finds its program, and afterwards the copy gets its own name back (one hidden when the power was cut is put back first).
- **A drive on a Btrfs subvolume is checked the same with or without `findmnt`.** When `findmnt` did not answer in time (0.47.10 reads the kernel's mount table then), the answer lacked the subvolume that `findmnt` shows as `/dev/sdb1[/@data]`: a drive set up on `/@data` was refused as "mounted with another Btrfs subvolume", and one on another subvolume accepted where the settings name none. The mount table's answer now shows it the same way.
- **An older media report is never shown as the acceptance check's result.** Acceptance started the media check, ignored how it ended and read its last report: when the check stopped before writing (a drive its guard refused, its lock, broken settings), the last run's PASS rows were shown as current. The report now counts only when it was written after the check was started; otherwise one failed row says "The media check did not write a new report", with the reason when the start gave one.
- **A replaced USB drive shows no old check result.** 0.47.10 stopped a new drive's first copy from taking over an entry without a drive id; the dashboard still showed that entry for the new drive until a copy rewrote it. With a USB drive set, a USB copy's result is now shown only when it names that drive.

- **An upgrade's files are tidied also when the way back removed its settings.** Found while trying the way back above: the resume, run from 0.48.0's copy on the SSD, put 0.47.9 back, whose setup removed that copy with its settings file; the tidy after it could not read them, and the download and the build folder (gigabytes) stayed in `installer/upgrades`. The folder is now read before the work starts.

### New: setup asks when the backups run
- **Three questions at the drives step: the daily, the weekly and the monthly time.** Before, every job had its time deep in the settings file (`app_backup.time`, `host_backup.time`, `music.backup_time`, `photos.backup_time`, `photos.backup_weekday`, `photos.database_backup_time`, `maintenance.time`), and nobody was asked. Now setup asks, right after the drives: "When should the daily backups run? (HH:MM, Enter for 04:15)", the day and time of the weekly USB copy (Enter for Sunday 03:00) and the time of the monthly check on the 1st (Enter for 02:30; it must start at night). The answers are `"backup_times"` in your settings, the one place every timer is written from: the music copy runs 30 minutes before the daily time, the media apps' snapshot at it and this PC's own settings an hour after it, so the nightly jobs never start in the same minute; Immich's database copy runs 45 minutes before the USB copy, which takes it along; the weekly app updates and the monthly update's "again next night" retry use the monthly time. Enter keeps every time as it was, so nothing changes unless you ask. Setup run again shows the last answer with the other optional questions and asks again only on yes; a setup without a person at the terminal (an upgrade) never asks, and a server set up before 0.48.0 keeps the times its settings had until setup asks you. The setup window shows the same questions.
- **The setup window asks the same on one page.** Three rows, the daily backups, the weekly USB copy (day and time) and the monthly check, each with a time picker and a line saying what runs then, filled with the times setup would keep; "Save these times" sends all three at once, "Skip for now" keeps the times shown, as Ctrl+D does in the terminal. The terminal still asks them one at a time, and either place can answer.

## v0.47.10 — 2026-11-08

Fixes only, from two sources: a round of backup and installation drills on a clean Debian 13 PC (a virtual machine with small test data), and an outside review of 0.47.9 that found twelve things, each named below with "finding N". Nothing changes how NekoServer is used.

### How it was tested
- Python tests (1427) and Rust tests (473) pass; ruff, Prettier, shfmt, rustfmt and clippy are clean.
- A fresh 0.47.9 install from the clean snapshot, then on it: all four backup jobs by hand and the monthly check in its night window; restores of photos, Nextcloud files and a monthly snapshot into new folders with matching checksums; two damage drills (a damaged copy healed by the monthly check, a copy and its original both damaged repaired from the USB drive by the recovery menu); every timer started by its own schedule with the clock set before it, and the kept counts (7 nightly, 7 host, 3 monthly, 4 database copies); a USB drive filled to the last byte; the USB drive swapped for an empty one and the documented route to the new drive; the media drive remounted read-only under the running apps.
- Installs from the clean snapshot in less common shapes: without a USB drive (added on a later run), stopped with Ctrl+C at a prompt and run again (the saved drive answers kept), and the PC's power cut while the media apps were being deployed, then setup run again (it carried on at that step; the damaged Jellyfin image it left is the fix below).
- Restores onto a second clean VM from the carried-over USB drive and a monthly snapshot: photos, Nextcloud files, the monthly snapshot with its app images, and `monthly-recovery.py --stage`, every checksum matching.
- The twelve review findings each have a unit test that fails without the fix.

### Known limits
- The monthly check peaked at 4.7 to 5 GB of memory and took 14 to 21 minutes on the 6 GB VM (it was swapping; 2 minutes on a quiet run). A server with little memory will see the same.
- A weekly USB copy whose Sunday 03:00 falls while the monthly run is still at work (a Sunday the 1st) refuses with "The monthly update is running, so this week's USB copy did not start" and shows as a failed run; the monthly run makes its own copy of the drive.
- "SSD only" and "HDD only" setups were not tested: setup requires both drives.
- The music library is not in the monthly snapshot (the weekly jobs cover it); the music restore tool is covered by its new unit tests.

### Dashboard and alerts
- **A drive kept busy by a backup is no longer shown as missing.** While the USB drive was being filled and an Immich database copy ran on a small VM (under a load partly made by the test rig itself), one dashboard reading took two minutes and its `findmnt` call for the media HDD was killed after 8 seconds (it reads the filesystem's label block, which the saturated drive held back). The page then said "Media HDD: Missing", every backup row "Can't run: drive missing", and the apps counted as held, until the next reading a minute later. When `findmnt` does not answer in time, the collector (and the drive check every backup job makes) now reads the kernel's own mount table and the drive links, which needs no access to the drive.
- **An app check that could not run no longer leaves the last PASS as current** (finding 3). When the hourly check stopped early (a drive its guard refused, its lock, broken settings) it wrote no report and the dashboard showed the last PASS for up to two intervals; now the collector reads the check service's last failure and marks the report stale with the reason.
- **An app counts as recovered only when its check got an answer** (finding 11). A RECOVERED phone alert went out while the app's answer was not known yet (right after a restart, or a check that did not reach it); now recovery waits for a check that reached the app.

### Setup
- **An app whose downloaded image was damaged by a power loss is noticed and downloaded again.** The PC lost power while setup was downloading Jellyfin's image; Docker listed the image as complete, but the files of its last layer were lost with the unwritten disk cache. Setup run again said "Deployed jellyfin" and went on, and the container restarted for ever with "exec /init: exec format error" (the accounts step then waited three minutes for an answer that never came). Now, after starting an app, setup looks at a container that is not running: when its output says its program cannot run, the image is removed and downloaded anew and the app started again; when that does not help, the step fails and says so instead of passing.

- **The media apps step waits for Docker instead of failing after 20 seconds.** On a PC still busy right after building the runtime (a small VM, under a load partly made by the test rig itself), `docker info` took longer than the step's single 20-second try, the step failed with "docker info --format {{.ServerVersion}} did not finish within 20 seconds", and setup asked to be run again. Docker now gets up to two minutes to answer, as the photos step already gave it.

- **The closing screen no longer points at a list it did not show.** With every step done and only the first checkup finding something ("Needs a look: …"), the screen said "1. Fix the first item under "What needs you" (its line says how)", though no "What needs you" list was printed. It now says to look at the items under "First checkup and backup" (the dashboard's checklist explains each one) and that backups and updates run on their own. A step that still needs you keeps the old wording.

- **The Tailscale step keeps its sign-in link when Tailscale answers late.** The installer asked `tailscale up` for the link with a 15-second bound; when Tailscale's control server took longer (16 seconds on the test VM, when a stopped setup was run again) the step said "No authorization link available. Run sudo tailscale up in another terminal window" although the link arrived a second later. Now the bound is 45 seconds, and when the command still gives up first the link is read from `tailscale status`, which keeps it while the sign-in flow is open.

- **The old-release guard lets the upgrade tool's own way back run** (review of 0.47.9, finding 1). An upgrade that wrote its unit files and then failed was put back by running the previous release's setup from its copy on the SSD; that setup's guard saw the services pointing at the newer runtime and stopped with "this server already runs ...", so the way back never ran and the record stayed open with app updates and the monthly check waiting. The guard now stands down only while the upgrade's own record names the folder being set up or put back; a person's setup from any other folder is still stopped.

- **A narrower setup run keeps the profile the server was set up with** (review of 0.47.9, finding 6). A repair such as `sudo bash install.sh --profile foundation --apply` on a full installation recorded "foundation" as the server's profile, so the next upgrade from the dashboard set up the foundation alone and left the installed apps out. Now the profile is recorded only when the run covers every step already done; otherwise the log says the recorded profile was kept and which steps the run left out.

### Backups
- **A replaced USB drive inherits nothing from a report without a drive id** (finding 2). A previous integrity entry with no drive id (written before drive ids were recorded) carried its full-check date and findings over to a new USB drive; now a missing id counts as another drive.
- **An app whose files live on the media drive is not started without it** (finding 7). After a weekly copy, Immich's or Nextcloud's resume checked the SSD alone; with the photos or Nextcloud's files on the media drive and that drive gone (or another one mounted there) while Docker still ran, the app was started against an empty folder on the system disk and the recovery record cleared. Now the resume also requires that drive and otherwise leaves the record for drive-return.
- **The drive move refuses a copied NAS LUN and a timer that did not stop** (findings 5 and 8). `migrate.py` knew the old drive by UUID, filesystem and subvolume alone, so a restored or cloned LUN with the same filesystem UUID on another NAS disk was accepted as the source; now the disk's WWN is checked the way every backup checks it, at the start and before each step. A timer whose stop failed was passed over, so a backup could start during the quiet copy; now it ends the move with "These did not stop: ...".
- **Two approvals at once both survive** (finding 12). "Install at the next update night" and the cleanup after an update rewrote approved.json and pending.json with no lock, so only one of two overlapping writes survived; now one lock in the updates folder covers each read-modify-write.

### Recovery
- **A copy that fails part-way is removed and the real error shown** (finding 4). When the private copy of a snapshot archive stopped part-way (a backup drive that failed to read, no room left), the partial file stayed in the hidden work folder, removing the folder failed with "Directory not empty", that error hid the real one and every retry left another `.neko-images-*` folder beside the snapshot. Now the copy is removed on any failure and the first error is the one reported.
- **The music restore writes every file through the folder it made** (finding 9). `music-recovery.py` wrote each file by a fresh lookup of its path, so a folder swapped in mid-restore got the rest of the files while the count said all were restored; now everything goes through one descriptor, as the monthly staging does, and a swapped folder ends the restore with a clear message. The tool gained its first unit tests.
- **`monthly-recovery.py --stage` says plainly when the folder above the destination is missing** instead of a traceback.

### Uninstaller
- **Nextcloud's files on the SSD and the USB password lists go with their group** (finding 10). Both were only listed as staying; the top-level folder of each place now comes from the shared locations table and is looked for on both drives, and `passwords/` is one of the USB copy's own folders.
- **"Check a drive that turned read-only" in the recovery menu now runs.** It always answered "Setup (sudo bash install.sh) is running: check the drive once it has finished. Nothing was changed.", with no setup running: the menu is started by `install.sh`, which takes setup's lock first, so the menu counted itself as the running setup. The lock the menu holds itself is now left out of that check; a setup really running elsewhere is still waited for. Found on a VM with the media drive remounted read-only under the running apps: the check now stops the apps, runs `e2fsck`, mounts the drive again and starts the apps.

## v0.47.9 — 2026-11-08

Fixes from upgrading a clean Debian 13 PC (a virtual machine) from 0.47.6 to 0.47.8 from the dashboard and then using it, plus two things you asked for: a "Skip for now" button in the setup window, and a rerun of setup that does not ask the optional questions again unless you want it to.

### How it was tested
- Python tests (1411) and Rust tests (469) pass; ruff, Prettier, shfmt, rustfmt and clippy are clean.
- A fresh install of the published 0.47.6 from a clean Debian 13 snapshot, sample photos, music, Nextcloud files and app settings added, then the upgrade to 0.47.8 from the dashboard: the data was there afterwards, and every restore (photos, Nextcloud files, the password list, app settings, host settings) came back into a new folder with matching checksums.
- A final fresh install from the same snapshot with every change in: setup finished every step but the phone test in one run, the server joined Tailscale through setup's own step, the feature check passed (45 checks, plus the monthly check in its night window), an emulated Android phone opened the six app addresses and the dashboard over Tailscale, and `sudo bash install.sh` run again showed the kept optional answers, asked nothing again on `no`, and the window's "Skip for now" left the phone step pending.
- The git-pull guard was tried on the upgraded VM: a 0.47.6 folder is stopped with the message, a 0.47.8 folder passes.
- The Python suite also ran on the five test distros (Ubuntu 24.04, Arch, Fedora 44, AlmaLinux 10, openSUSE Tumbleweed).

### Known limits
- The guard against setting an old download up over an upgraded server is part of this release's `install.sh`: a folder still at 0.47.8 or older does not have it.
- Running setup again with `no` at "Ask these questions again?" also skips the copy of sources you already added into the libraries (it only runs with the source questions); `yes` runs it as before.

### Improvements
- **The setup window has "Skip for now" at the steps you confirm yourself.** At "Have you completed this step successfully?" (the phone, a TV test) the window had only Yes and No; leaving the step for later needed Ctrl+D in the terminal. The button leaves the step pending and setup goes on, exactly as Ctrl+D does; the terminal shows "(left for now, from the setup window)".
- **Running setup again does not ask the optional questions again unless you want to.** Every `sudo bash install.sh` asked about download sources, the indexer choice and the playback test anew. Setup now keeps the last answer to each (how many sources were added, which indexers were chosen, whether the playback test was done or skipped; no secrets) in `config/onboarding-answers.json` on the SSD, shows them, and asks "Ask these questions again? [yes/no]". `no` keeps them; `yes` asks them as before. The first run after this release still asks them once, since nothing was kept before. A question with no kept answer is asked either way.

### Setup
- **Setup from an old download no longer sets the old release up over an upgraded server.** After an upgrade from the dashboard (0.47.6 to 0.47.8 on a VM), `sudo bash install.sh` in the `NekoServer-All` folder downloaded for 0.47.6 ran the 0.47.6 setup again over the 0.47.8 server. `install.sh` now stops first: "This folder has NekoServer 0.47.6, and this server already runs 0.47.8 (upgraded from the dashboard). Run  git pull  here first, then  sudo bash install.sh  again." The dashboard's NekoServer tab and the upgrade's finishing note say the same after an upgrade. The guard is part of this release's `install.sh`, so it protects from 0.47.9 onward: a folder still at 0.47.8 or older does not have it.
- **Skipping outage alerts is not later reported as switching off a monitor.** With outage alerts skipped at setup, every later run (an upgrade included) said "This server no longer checks in, so pause (or delete) the check at your outside monitor", for a monitor that was never made. That note now comes only when an outage monitor was set up; otherwise it says "Outage monitor: skipped by choice", as setup did. Seen upgrading a VM from 0.47.6 to 0.47.8.
- **An upgrade no longer marks unfinished app connections as done.** An upgrade runs setup without a terminal, and there the step that connects the media apps only checks that the apps answer. On a server where connecting them was not finished (0.47.6 with the music on the media drive), the step passed, Lidarr still had no music folder, and the monthly check then failed on it every night ("Live automated media connections are not ready"). Without a terminal, an unfinished step now stays unfinished and says to run `sudo bash install.sh` in a terminal.
- **The monthly check says which part failed.** A failure of its app-connection check was reported "while checking free space", the part before it. It now says "while checking the connections between the media apps".

### Dashboard
- **After Upgrade, the NekoServer tab says an upgrade is at work right away.** For up to a minute after the click (until the next reading), the tab still offered "Upgrade NekoServer", as if nothing had started, and a second click was possible. It now shows "An upgrade is at work" from the click on. Seen upgrading a VM from 0.47.6 to 0.47.8 from the dashboard.
- **After an upgrade, the release now running is not offered again.** The NekoServer tab said "This server runs NekoServer 0.47.8", then "Available: v0.47.8-beta" with the Upgrade button, until the next daily check. It now offers only a release newer than the one running.

## v0.47.8 — 2026-11-06

Fixes from answering setup in the setup window and stopping it halfway, on a clean Debian 13 PC (a virtual machine). After a wrong answer the window lost the list to choose from; a password or PIN question did not say which one it was; and each step you confirm yourself said Ctrl+C leaves it pending, when Ctrl+C stops setup.

### How it was tested
- Python tests (1404) and Rust tests (469) pass; ruff, Prettier, shfmt, rustfmt and clippy are clean.
- A fresh install from a clean Debian 13 snapshot, answered in the setup window over an SSH tunnel: Start setup from the window, closing and reopening it, wrong drive numbers and names, a mismatched PIN, Ctrl+C at the playback test and at the phone step, Ctrl+D at the phone step, then `sudo bash install.sh` again, which went on where it stopped and finished. Photos and Nextcloud's files on the SSD and music on the media drive ended up where chosen.
- A final fresh install from the same snapshot with every fix in: setup finished every step but the phone test, an emulated Android phone opened the six app addresses and the dashboard over Tailscale, and the feature check passed (45 checks, plus the monthly check in its night window).
- Covered by tests only: what the window shows for a question asked again, and the key words at the playback test.

### Known limits
- The setup window has only Yes and No at the steps you confirm yourself; leaving one for later needs Ctrl+D in the terminal.
- Running setup again asks the optional playback test and the indexer question again.

### Setup
- **The steps you confirm yourself say what Ctrl+C does.** Each one ended with "Ctrl+C leaves it pending", but Ctrl+C stops setup (on purpose since 0.39, as at every question); Ctrl+D is what leaves a step pending while setup goes on. Seen on a VM: Ctrl+C at the phone step ended setup with six steps still to run. The words now say "Ctrl+D leaves it pending and setup goes on; Ctrl+C stops setup" (at the optional playback test, which Ctrl+C does skip: "Ctrl+C or Ctrl+D skips it and setup goes on"), and the same for `acceptance --manual` and in GUIDED-SETUP.md and ACCEPTANCE.md. Nothing else changed: the keys do what they did.

### Setup window
- **After a wrong answer, the list to choose from stays in the window.** The setup window showed what the terminal had said since the last answer, so after a wrong drive number it showed only "Choose another one from the list", without the list. A question asked again keeps its list, with the error under it.
- **A password or PIN question in the window says which one it is.** The window showed every hidden entry as "a hidden entry", so "Same PIN again" looked like the first PIN question. It now shows the question's own words ("PIN:", "Same PIN again:"); the answer is still never shown or kept.

## v0.47.7 — 2026-11-06

Fixes from installing NekoServer from scratch on a clean Debian 13 PC (a virtual machine) with blank drives, as a new user would, and using it from an Android phone over Tailscale. The biggest one: with the music on the media drive, which setup recommends when that drive has more room, connecting the apps never finished. The rest makes setup and the dashboard say clearly what is happening, and stops warnings about things that are fine.

### How it was tested
- Python tests (1400, the dashboard page included) and Rust tests (469) pass; ruff, Prettier, shfmt, rustfmt and clippy are clean.
- Four fresh installs from a clean Debian 13 snapshot with blank drives, following the README: setup's recommended choices with a USB drive (three times, the last one with every fix in), and photos, music and Nextcloud's files on the SSD without a USB drive. The last one finished every step but the phone test in one run, and its feature check passed (45 checks, plus the monthly check in its night window).
- The server joined Tailscale through setup's own step, and an emulated Android phone opened all six app addresses and the dashboard (also from a link) over Tailscale.
- Every backup was run, and app settings, host settings, photos from the USB drive, Nextcloud files and the password list were restored into new folders, with their checksums matching.
- Covered by tests only: the messages for an ARM board or a Linux without systemd, and the one-network-connection case through a whole setup run (checked on the VM with setup's own chooser and one network card turned off).

### Known limits
- Not tried yet: signing in to the apps from the phone, the setup window on a real desktop, a monthly snapshot restored onto a fresh install, and an upgrade from 0.47.6 to this release.
- A monthly check started by hand during the day is refused (it waits for its night), and then shows on the dashboard as needing attention.

### Restore
- **The app and host settings restores end in plain words.** They said "live application startup remains untested" and "symbolic links remain inert text". Now they say the files are in a new folder and nothing on the server was changed or restarted.

### Setup
- **Without a USB drive, setup says how to add one.** With the USB drive skipped, the weekly USB copy waited with the message "Connect the external photo disk and rerun photo_backup interactively to confirm its UUID". It now says no USB drive is chosen yet and to run setup again to choose it.
- **One network connection is used without asking.** Setup asked which network links the PC to your router even when there was only one to choose, so you had to type 1. With one, it now uses it and says which; with several it asks as before. The same holds without a keyboard. (Your decision, after the VM installs.)
- **A skipped quality profile is named as the reason connecting the apps is unfinished.** Pressing Enter at Lidarr's profile questions, or at the quality profile for requests, skips them, as offered. The end screen then blamed "Prowlarr, the download client or the library folders". It now names the skipped profile and says to run setup again and choose one.
- **When setup stops at a question, its last screen says what to do.** It promises that each item "says how", yet said only "Drives: Drive confirmation failed" (the drive's name typed wrong three times), "Selection aborted", or, for Tailscale, "authorization pending; reapply interactively". Each now says what happened and to run `sudo bash install.sh` again.
- **The guides say where your files are, wherever you chose.** STORAGE.md said Nextcloud's files always go on the media drive, though setup offers the SSD too. It and the table above it named the SSD as the place for photos and music "by default", though setup offers whichever drive suits the server. RECOVERY.md's "Rebuild Immich from the USB drive" copied the photos back to the SSD only. Each now says where the files go for either choice.
- **Music on the media drive works.** Setup lets you keep the music on the media drive, and recommends it when that drive has more room. Three parts still looked for the music on the SSD: the library check, Lidarr's music folder, and the import of music you already have. So connecting the apps never finished ("Host library directory missing"), and imported music went where neither Navidrome nor Lidarr look. All three now use the drive you chose.
- **The USB drive question reads like the other drive questions.** It listed each drive as `/dev/sdc 32G ext4 UUID=… mounted=-`. It now shows size, name and model, as the SSD and HDD questions do.

### Installation
- **Installing git on a fresh Debian or Ubuntu works as the README says.** `sudo apt install git` fails there with "Unable to locate package git" until the package lists have been fetched once. The README now says `sudo apt update && sudo apt install git`.
- **Formatting a drive: the terminal command is given too.** When a drive has no filesystem yet (or one Linux apps can't use), setup suggested only the Disks app or KDE Partition Manager. A server often has no desktop, so it now also gives the command, for example `sudo mkfs.ext4 /dev/sdb`.
- **Setup's last screen no longer points at things that aren't there yet.** When setup stopped early (at unformatted drives, say), it still gave the dashboard's address and the command that shows the app passwords, though neither existed yet. Each is shown once its step has run.
- **`sudo bash install.sh --help` explains itself.** It began with "usage: installer.py", a file nobody runs, and called itself a "safe phase-one installer framework". It now names the command you typed, says that with no options it runs the guided setup, and explains every option.
- **Clearer messages on a PC NekoServer can't run on.** A Raspberry Pi or another ARM board was told only "An x86_64 systemd host is required". It now hears that NekoServer needs a 64-bit Intel or AMD PC, and which kind of machine this is. A Linux without systemd (WSL with systemd off, say) is told how to turn it on.

### Dashboard
- **After an upgrade was put back, its note says what to do.** It said only that the server ran the earlier release again. It now starts with "Nothing was lost", says to try the upgrade again when you're ready, and that the note goes away once one succeeds. (It takes effect from the next upgrade on a server running 0.47.7.)
- **The dashboard opens from a link on your phone.** Opened from the phone setup page's QR code, a link in a chat or a shortcut, it answered "E41: Open the dashboard from its own address", though it was its own address: the phone's browser marks such a visit as coming from another site. Opening the page itself is now allowed from a link, on the first visit and every later one; its readings and buttons still answer only to the page itself. Found on an emulated Android phone over Tailscale.
- **A new server says "Getting started", not "needs a look".** Home said "2 things need a look" on a new server with nothing wrong: its backups had not run yet, and the server check was not done. Those are now a note (for example "First backups due Sat 7 Nov, 04:15 · finish checking your server"), Home stays green, and the Backups tile says when the first run is due instead of "Not all checked yet" (once some backups have run, it says their copies are fine and how many are still to run). A backup that ran and failed, or a server check that found a problem, is still listed. (Your decision, after the VM installs.)
- **No more "This dashboard is not running" on the dashboard itself.** Since 0.46.3 the dashboard starts when someone opens it and rests in between. Its reading, taken while nobody had it open, called it stopped, so Home opened with an urgent warning about the very page showing it. A dashboard that will start when asked now counts as running.
- **A server never signed in to Tailscale is told so plainly.** On a new server, Home said, as urgent, that its Tailscale sign-in "ran out" and to sign in again. Now it says phone access is not set up yet and how to do it, as something to review. A server whose sign-in did run out still gets the urgent warning.
- **"All recent copies OK" when your backups are fine.** Home said "Backups: Not all checked yet", and listed "Weekly app updates has not succeeded yet", until the first weekly update night had run, which takes up to a week on a new server. With a backup switched off (the music backup, say), Home never said all was fine at all. Only the backups you use count now. A failed update night is still listed with the other things to look at.

### Tests
- **A test keeps paths to the photos, music and Nextcloud files from being written by hand.** Their folders are named once (shared.json) and every path is built from setup's choice of drive. The music-on-the-media-drive bug came from three places that built "SSD + library/music" themselves; the test fails if that happens again.
- **The acceptance tests no longer touch the server they run on.** They asked the real Docker, systemd and Tailscale, and could start one of the server's own services. On a server where Docker could not start, the test run took over half an hour. They now run the same everywhere, in about a minute.

## v0.47.6 — 2026-11-06

More fixes, found after 0.47.5.

### Fixed
- **A drive with no temperature sensor no longer shows "0 °C".** A virtual disk, and some USB and SAS drives, answer 0 for a temperature they do not measure; the Server health page showed it as a reading.
- **An upgrade that was put back no longer leaves a failed service.** Seen on the rig, with an upgrade cut off part-way (as by a power cut) and put right at the next start: the server was back on its release and passed its check, but the upgrade's service ended with an error. It stayed in the list of failed services, and the dashboard showed, as urgent, "NekoServer upgrade needs attention: Its service could not run (exit-code, exit 1)" in place of what had happened. The service now fails only when the upgrade needs you (putting the release back did not work either). The report says what was put right: "The upgrade to v0.48.3-beta was cut off before it was checked". Like the other upgrade fixes, this works once the server runs this release.
- **The Updates page says a job's state in plain words.** It showed the report's own ("Update night: unknown (No recorded successful run)" before the first update night, "last upgrade: pass"); it says "has not run yet", "passed", "incomplete" now, as the Backups page does. On the Backups page the update night, the daily check and the upgrade say "Last good run", not "Last good copy": they copy nothing.
- **The dashboard no longer says the NekoServer upgrade's schedule is off.** After an upgrade that worked, Home listed "NekoServer upgrade schedule is off: no new copies are made" for good, the Backups page said "Not all checked", and the upgrade finishing was celebrated as a backup copy. The upgrade runs when you choose it and has no schedule. 0.47.4 fixed this in the server's alerts; the page kept its own copy of the rule. The server now says which job has no schedule, and the page reads that.
- **The media apps can write to a library Docker made first.** Seen on the rig after the media drive was replaced: the apps started before setup ran on the new drive, so Docker made the folders it binds (`library/movies`, `tv`, `downloads`) itself, owned by root and closed to the apps. Setup made a folder only when it was missing, so every later run left them, and Radarr, Sonarr, qBittorrent and Lidarr could write nothing there. Setup now hands over such a folder (root's, as Docker makes it, with no file anywhere in it). A folder with files in it, or with another owner or access, is left as it is.
- **A release whose tag was written another way is offered.** 0.47.4 was published as `0.47.4-beta` (no `v`) and 0.47.0 as `v0.47.0-Beta`: neither matched the tag rule, so no server was offered them, and nothing said so. A tag without the `v`, and a beta written `Beta`, `beta`, `-Beta` or `-beta`, is read as the release it is. The dashboard's check and the upgrade read one rule now (`shared.json`), where each had its own copy. Only servers running this release or later read tags this way: until then, publish tags as `vX.Y.Z-beta`.

## v0.47.5 — 2026-11-05

More fixes from the test rig, found after 0.47.4. Each has a test that fails on 0.47.4.

### Fixed
- **The acceptance check passes Docker's drive guard on a newer systemd.** systemd 262 prints a unit name with an escaped dash in quotes (`"mnt-nekoserver\\x2dmedia.mount"`, the usual media drive's), so the guard never matched and the whole check said "failed". Both ways of printing are read now.
- **A failed upgrade no longer pushes out the release that worked.** Two releases are kept on the SSD: this one and the one before. The files of an upgrade that was put back counted as one of the two, so the earlier release that worked was removed and the failed one stayed. The two are now counted from the last release that passed its check, and the files of a release that was put back go when the earlier release is set up again (they stay if they hold settings no other kept release has). This works from this release on: an upgrade put back by 0.47.4 or earlier still leaves its files.
- **After an upgrade is put back, the dashboard says why.** Its alert read "NekoServer upgrade needs attention: This server runs 0.47.5 again, as before the upgrade, and passed its check", with the reason only in the log. The reason is said after it now.

## v0.47.4 — 2026-11-05

Fixes from trying the releases for real on the test rig (an Arch server with the apps running, taken from 0.41.3 through 0.46.2 and 0.46.3 to 0.47.3). All of them are still in 0.47.3. Each fix has a test that fails on 0.47.3.

### Fixed: setup
- **The home addresses' step works again on a server with Immich** (P1). The check of Immich's running containers read a list that 0.47.1 had removed. The error counted as a failed container, so `gateway_lan` failed with "not verified: Immich / immich-server, Immich / database, …" on every setup run and every upgrade, and the apps' home addresses stayed off. The list is in `shared.json` now, read by the snapshot's rules and this check alike. Since 0.47.1.

### Fixed: backups
- **The nightly app backup works with music on the media drive** (P1). qBittorrent's downloads folder (`library/downloads/music` on the media drive) was taken for "unmanaged writable container state", and the backup failed every night. Since 0.46.0.

### Fixed: the dashboard
- **No false "turned read-only" alerts for the SSD and the media drive** (P1). The collector runs with the system read-only to it, so Linux reported every drive as read-only in its view, and both drives showed a critical alert on every server with local drives. The drive's own state is read now. Since 0.46.0.
- **An upgrade that worked no longer shows "NekoServer upgrade needs attention".** The dashboard looked for the upgrade's schedule, found none (you start it yourself) and said "its schedule is gone, run setup again".

### Fixed: upgrades
- **An upgrade from 0.46.0, 0.46.1 or 0.46.2 no longer fails on a copy kept beside a unit file** (P1).
  - 0.46.3 taught its own check to skip the gateway's `.before-<time>` copy. But an upgrade is run and checked by the release the server has, so a 0.46.2 server with such a copy still failed its check, then failed to go back.
  - Setup now keeps a unit's copy in `/etc/nekoserver-backups/units-before/`, and moves the copies already in systemd's folder there. The older release's check then passes.
- **A release put back by an older upgrader no longer loses its dashboard** (P1). 0.46.2's record has no list of the units it found, so the newer release's `nekoserver-dashboard.socket` stayed, held the port, and the 0.46.2 dashboard restarted for ever with "Address already in use". Going back from such a record now removes the units a newer release is known to have added.
- **A release you set up by hand after a failed upgrade stays** (P1). The upgrade's record stayed open, so app updates and the monthly check waited, and at the next start the resume service put the old release back over the new one. Setup run by hand now closes the record and ends the upgrade's report when the server passes the upgrade's check (every step that worked before, the dashboard and every service on this release), and the resume service does the same before it puts anything back.

### Fixed: smaller things
- The question where an app's files go calls the media drive "the most room" only when it has more free space than the SSD.
- A test of the dashboard's port no longer reads this PC's own dashboard (it failed on a server whose dashboard uses port 8788).

## v0.47.3 — 2026-11-05

A stabilization release: fixes from the owner's review of 0.47.2, and a sweep for more of the same kind. Each fix has a test that fails on 0.47.2.

### Fixed: upgrades
- **An upgrade sets up only what this server has.** Every upgrade, and the way back, ran setup with the `full` profile, so an installation set up with a smaller profile gained Immich, Nextcloud and the rest. Setup now records the profile it runs with, and the upgrade runs the same one. For a server set up before 0.47.3, it uses the smallest profile that covers every step already done.
- **An upgrade no longer leaves gigabytes behind.** Each upgrade's download, the release unpacked from it and its build folder stayed in `installer/upgrades` for good. Once an upgrade has finished, whether it succeeded or was put back, they are removed; the ten newest logs stay. The release it set up keeps its own copy, as before.
- **Putting a release back stops before the older setup** when a service of the newer release did not stop. Before, it ran the older setup first and only then said so. Now it changes nothing more, says which services to stop, and `sudo python3 upgrade.py resume` finishes it.

### Fixed: moving a drive
- **A move never copies another Btrfs subvolume than the settings name.** It took whichever subvolume was mounted, even when the settings named another one. Now it stops and says which one to mount. When the settings name none, it notes the mounted one, as before.
- **A move never unmounts what someone else mounted.** It refused a staging folder that was already in use, then its clean-up unmounted that folder anyway. Only the move's own new drive is unmounted now.
- **A drive move record that can't be read is not reported as done.** `migrate.py resume` said all was well and left the record, which still kept upgrades and setup waiting. It now says the record can't be read and what to check.

### Fixed: restoring a monthly snapshot
- **A staged copy is marked checked only if it came from the archive that was checked.** The archives were checked by checksum, then read again by name for unpacking and for the comparison. An archive changed in between was unpacked, compared with itself, and the copy marked as checked. Each archive is now copied once into a private file, checked by checksum as it is copied, and everything after reads only that copy, which is then removed. Loading the saved app versions (`--load-images`) does the same. Unpacking needs room for one archive's copy more.

### Fixed: the Immich snapshot (recovery menu)
- **Immich is not left off by an earlier stop that was still on its way.** When a snapshot's stop of Immich timed out, Docker could still finish it after the restart, and the restart had already cleared its record, so nothing started Immich again. If a recorded service is still running when the restart begins, it now waits longer than the stop's own limit, starts everything again and checks once more before the record goes.
- **A snapshot checks the drives before it starts Immich from an earlier record.** With a record left from a snapshot that was cut off, it started Immich first and only then rejected a wrong drive.

### Fixed: drives and the acceptance check
- **No backup result is read from a drive the acceptance check refused.** The check could reject the SSD and still pass the backup reports on it. It now asks for the backups' states only once both drives passed the drive check. The runtime's `job-states` also counts a drive only when it passes the check every job makes.
- **Moving data to the other drive makes earlier acceptance runs outdated.** Moving the photos from the SSD to the HDD (or the music, or Nextcloud's files) changed neither of the acceptance check's fingerprints, so a restore witnessed before the move still passed. Both now include where the data is, and the USB copy's NAS disk. A server that never moved anything keeps its fingerprints and its witnessed tests.
- **The dashboard reads nothing from a drive every job refuses.** It judged the SSD and HDD by UUID and filesystem only, so a drive on the wrong Btrfs subvolume, or a copied NAS disk, showed its backup reports as current. Such a drive now shows as the wrong drive.
- **The acceptance check verifies the USB backup drive as the weekly copy does,** including its NAS disk. The UUID alone passed a restored or copied NAS disk mounted in its place.
- **A new USB drive inherits no checksum result from the old one.** After you switch to a new USB drive, the dashboard no longer shows the old drive's "every copy matched", and the new drive's weekly copies no longer carry the old full check's date forward.

### Not changed
- The acceptance check keeps two fingerprints of the settings: one decides whether earlier witnessed tests carry over, the other whether the dashboard shows the run as outdated. Each lists the settings it covers, and the two lists differ. Merging them would reset every witnessed test once, so it is left for the owner to decide.
- Setup's estimate of the room the weekly USB copy needs still follows the copy's rules by itself (see 0.47.2).

## v0.47.2 — 2026-11-05

A stabilization release. It has three parts: the owner's review of 0.47.1's dashboard (the cats, the theme switch), the owner's cat placement package, and another sweep for rules written twice. Each fix has a test that fails on 0.47.1.

### Fixed: the dashboard
- **Every page has its cat where it belongs** (the owner's cat placement package):
  - Each page shows its own cat beside its main section, and Home no longer repeats the cats of the panels it shares with Your apps and Needs attention.
  - Server health's grooming cat moved from the drives to "Checks & monitoring". Updates (grooming) and Help (curious) have cats now.
  - Needs attention is calm when its list is empty, and worried only beside real issues (then on Home too).
  - The cats have larger boxes, with room for the pounce and its yarn.
  - Listening, breeze and grooming now have their full animations too. An animation that can't be loaded shows the same cat's other size before its still picture.
- **A page's cat is the page's own, not a verdict on it.** Before, Fans & lights showed the curious cat whenever the fan service couldn't be reached, so its breeze cat never appeared in the preview. A problem now outlines the page's panel, and its own words say what is wrong.
- **The light/dark switch works in the live preview.** The page that hosts the preview keeps its own `data-theme` on the root, which undid every click. The switch now uses its own name (`data-neko-theme`) and sets the colour scheme on the root itself.
- **The apps' names, descriptions and ports come from the one shared list** (`shared.json`, through the readings). The page kept a copy that already differed from setup's wording. The gateway's Tailscale ports are shared too.
- **The app portal on your home network** uses the dashboard's colours and follows the device's light or dark setting (it kept the colours of before 0.47.0).
- **New README recording** of the dashboard, with each cat where it belongs.

### Fixed: rules written twice
- **The acceptance check asks the runtime whether the drives are the right ones** (`check-drives`, the check every job makes). It compared only the UUID and filesystem, so it passed a drive on the wrong Btrfs subvolume, a copied NAS disk, or one with a copy connected, all of which every backup refuses.
- **The acceptance check reads the backups', the outage monitor's and the phone alerts' states from the runtime** (new command `job-states`, the dashboard's own rules). Its copy of those rules passed a backup whose worker systemd couldn't start, or a run cut off part-way, and gave the outage monitor no grace after a restart. The copy is gone.
- **An acceptance run of the `accounts` profile shows on the dashboard.** The collector kept its own list of profiles, without it. Setup now writes the profiles into the dashboard's settings. The collector also no longer works out the settings fingerprint itself: it compares the one setup wrote.
- A copy of the dashboard's acceptance summary in Python, used only by tests, is gone.
- install.sh spells out setup's lock and the monthly journal itself, since it runs before Python may be there. A test now checks them against `shared.json`.

### Corrected
- The 0.47.1 notes said a drive move now stops the gateway too. It already did (it stops every running NekoServer service). That line has been corrected.

### Known, not changed
- Setup's estimate of the room the weekly USB copy needs still follows the copy's rules by itself (`modules/capacity.py`). It only warns, with 20% to spare. Moving it into the runtime means changing the backup copy itself, so it is left for a release of its own.

## v0.47.1 — 2026-11-05

A stabilization release: fixes from a review of 0.47.0, and a sweep for rules written twice. Setup (Python) decides once and writes it down; the runtime (Rust) reads it and checks it; a fact both use is in `runtime/src/shared.json`. Where two copies of a rule already disagreed, that was a bug, and it is fixed here. Each fix has a test that fails on 0.47.0.

### Fixed
- **A USB backup disk on a NAS is checked where it is mounted.** The WWN check looked at a disk by its UUID, but two LUNs can share a UUID. The check now looks at the device that is mounted (or about to be), and both the recovery menu and the weekly copy mount exactly the device they checked. A NAS disk that shows no WWN is refused.
- **While the NAS check holds the apps, nothing else starts them.** An update, the hourly retry or "Update now" could start Docker on the drive that was failing. Docker, Samba and the gateway now refuse to start while the hold is on (for an app drive on the NAS). The check lifts the hold just before it starts them, and puts it back if Docker doesn't start.
- **A broken gateway no longer keeps the apps held for good.** When a drive came back, one service that failed stopped the rest and skipped every resume job. Every service is tried now, and the resume jobs run whenever Docker is up.
- **The NAS check is no longer cut off part-way** (it had one overall time limit; each step has its own now). A check stuck on its test write shows the drive as waiting.
- **A NAS hold is one alert, not one per app.** Each app the hold stopped raised "needs attention, choose Restart app" (on the page and on your phone), advice that couldn't help since the restart is refused, and the hold itself had no alert. Now one urgent alert says the apps are held and names them; the collector decides which apps are held, and the page shows its word.
- **App snapshots no longer refuse a file with setuid/setgid bits.** The bits are not recorded, and a restore clears them instead of refusing the whole snapshot.
- **A cut-off Immich snapshot is finished at boot even when another job is running** (it waits up to 3 hours for the lock instead of giving up).
- **Putting a release back switches off a newer release's template services** (`name@.service`) and checks that none of their instances still run.
- **Systems with dnf4 (older Fedora and RHEL-like):** an update whose long package name wraps onto its own line is counted.
- **A drive move reads the list of services that write to the drives from the shared facts** (no behaviour change: the gateway, the one service its own list lacked, was already stopped with the other NekoServer services; this line said otherwise until 0.47.2).
- The restore report's folder is flushed to disk after the report is put in place.

### Changed: one copy of each rule
- **The drive check is in the runtime only** (`check-drives`): which drive is mounted, that no copy of it is connected, and that the SSD and HDD are two filesystems. Setup asks it. Setup's own copy and `storage-guard.py` are gone; they already disagreed with it (they took a RAID member for a copy).
- **The snapshot's Compose rules are in the runtime only** (`check-compose --upload --database`). Setup asks it. Its own copy refused `privileged: false`, which the update itself installs.
- **The media check is in the runtime only.** The acceptance check runs it and reads its report; `media-health.py`, which already disagreed (a Prowlarr link, a root folder), is gone.
- **The runtime reads the folders setup wrote down** instead of building them again from the drive and a fixed name, so a folder you moved is checked where it is.
- **When readings count as late is decided once**, by the program that collects them (two intervals plus 30 seconds, never under 3 minutes). The dashboard, the acceptance check and the phone alerts had three rules.
- **One list of apps** (names, ports, which are media apps), in `shared.json`, read by setup and the runtime; there were ten copies. Also shared now: the recovery records (journals) of each job and their resume services, setup's lock, and the NAS check's service and timer names.

## v0.47.0 — 2026-11-05

A feature release: the dashboard's new look, **Moonlit Neko**.

### New: the cat
- **Neko, a small black cat, sits at the top of Home** and shows how the server is doing. It is afraid when something needs a look, curious when the readings are not current, playful while a backup runs, happy for a moment when one has just finished, and resting when all is well. The words beside it say the same thing and are what counts; the cat never decides anything (DASHBOARD.md, "The cat").
- **Every page has its own animated cat:** sitting on Home, peeking into Your apps, sleeping between backups, lying back on Hardware, listening on Sensors, enjoying a fan's breeze on Fans & lights, pouncing at yarn on Processes, grooming on Server health, and looking over Needs attention. When something on a page is wrong, its cat is afraid instead; a problem on one page never scares the others, and unreadable or old readings make a cat curious.
- **Less motion:** every cat is a still picture when the device asks for less motion or Settings → *Cat animation* is *Still pictures*. The page cats use small animations (about 60 KB each), so a page loads little.
- A finished job is celebrated once, when the page sees its last good copy move on; opening the page never replays an old one, and a warning always wins.

### Changed
- **The night palette is warmer** (plum-charcoal), and the light theme is now **Lamplight**: soft parchment with no bright white, so switching to it never dazzles. The setup window uses the same colours.
- **A night/Lamplight switch at the top right** (☾ / ☀). The page crossfades into the other theme; with less motion asked for, it simply switches. The choice is kept in the browser, like the other settings.
- **One set of colours for the dashboard and the setup window** (`dashboard/theme.css`, each colour written once for both themes), so the two can't drift apart.
- **The dashboard loads less:** the page's files carry a fingerprint, so the browser keeps them and asks only whether they changed; a page loads only its own cat; offline, the still cats show.
- **Every text colour is easy to read in both themes:** 5:1 or better against every surface it can sit on, tinted badges included (the common standard, WCAG AA, asks for 4.5:1). Lamplight's accents keep the night's hues, made darker, so lavender, green, amber and red mean the same in both.
- **A moonlit Home:** a faint night sky behind the page, and a glow behind the cat in the colour of its mood (lavender at rest, mint while a job runs, peach on success, amber or red on a problem). A new mood fades in; nothing moves when motion is turned down. The four summary facts are a compact line instead of four boxes.
- **New logo and app icons:** Neko peeking in front of a full moon, in the menu, the browser tab and on a phone's home screen (they replace the pink cat face).
- **New README recordings** of the dashboard and the setup window. Both were made from the real programs: the dashboard program serving example readings (the hardware readings are those of the test machine; Fans & lights is not in it, as there was no fan hardware to control), and the setup window with its real steps while setup's progress was replayed (no real installation ran).

## v0.46.4 — 2026-11-05

A stabilization release: fixes only, from the project owner's reviews of v0.46.3-beta. Each fix has a test that fails on 0.46.3.

### Fixed
- **Nextcloud's trusted domains are never overwritten after a silent failure.** A read that was killed (exit 137, or any other failure that printed nothing) was taken for "not set", so the first trusted domain could still be replaced. Only occ's own "not set" answer (exit 1 with no output) counts as empty now; anything else stops the step and changes nothing.
- **The apps on a NAS drive are started again when Docker fails the first time.** After a NAS outage the check lifted its hold even when Docker (or Samba, or the gateway) did not start, so nothing tried again. The hold now stays until every service that was switched on runs, and the check tries again every minute.
- **A USB backup drive that is already mounted is checked to be the NAS disk setup chose.** The WWN check ran only before mounting, so a copy of the LUN mounted there before was taken as it was.
- **Debian 13 servers are told when they need a restart for a new kernel.** Debian 13 names its kernels like `6.12.48+deb13-amd64`, and the version check didn't read that form.
- **Putting a release back no longer reports success while a newer service still runs.** A service the newer release added was switched off without checking that it stopped, and its file was removed, so the check after it couldn't see it. A service that doesn't stop now keeps its file, and the way back says which one to look at.
- **Two restore tests started at the same time no longer break each other.** The clearing of a left test's network ran before the recovery lock, so a second test could remove the first one's new network and containers before they started. It now runs only while the test holds the lock.
- **Repairing the dashboard keeps its port while the dashboard is stopped.** systemd's socket keeps holding the port then, and setup took that for another program, moved the dashboard to a spare port, or failed when none was free.
- **A NAS backup disk's identity is saved in your settings as soon as setup learns it.** The disk's WWN was kept only in memory and in the runtime's drives file, so a later setup could take a replacement disk for its first look at the drive. It is now written to `my-config.json` right away.
- **A restore stays tied to its folder until it has finished.** The folder opened at the start was closed before the report, the owners and the times were written. A folder put at the same path then got them, along with a report saying everything was restored and verified. All three now go through the folder opened at the start, and the restore stops if the path no longer leads there.

## v0.46.3 — 2026-11-04

A stabilization release: fixes only, from a second audit of 0.46.2. It had four separate reviews: 0.46.2's own changes, the dashboard and control service, installing and upgrading, and the apps and restores. Each fix has a test that fails on 0.46.2.

### Fixed: the dashboard
- **No other program can take the dashboard's port and catch the PIN** (P1).
  - The dashboard bound its port itself, after waiting up to three minutes for its first readings at start-up. Any account on the PC could take `127.0.0.1:8787` first (a `@reboot` job, say), serve a copy of the page to the phones and read the PIN they type.
  - systemd now holds the port from the start of the computer (`nekoserver-dashboard.socket`) and hands it to the dashboard. The dashboard also checks that it got the right port.
- **Close app and Force close never stop a program started with sudo from the app.** Setup or a system update run with sudo in a terminal sits in the terminal's group, and Force close killed it. Only the desktop user's own processes are closed now.
- **Slow connections hold the dashboard less.** A request's 3 seconds now count from when it was accepted, so one that waited in the queue is closed at once instead of taking a worker for 3 seconds more.
- **The Processes page lists a process whose name has a byte that isn't UTF-8.** It was left out before.
- **An upgrade from a `-beta` tag shows as running** while it runs.

### Fixed: upgrades
- **A copy kept beside a unit file no longer fails every upgrade.** The gateway keeps a `.before-<time>` copy of a unit it rewrites. That copy named an old release, so the check after an upgrade failed, and so did the check after putting the release back. Only real unit files are looked at now.
- **Putting a release back removes the units the newer one added.** The older setup rewrites only its own units, so a new one kept running the newer release's program.
- **An upgrade waits for a pending restart.** When a system update waits for a restart, setup stops at once, and so does the old release's setup. The upgrade then failed, and then failed to go back. It now says to restart first and changes nothing.
- The upgrade's description now says what it checks: the release's version, from this project's GitHub tag, over HTTPS. Releases are not signed yet.

### Fixed: apps and restores
- **A Nextcloud setting that can't be read is never overwritten.** If occ timed out, or printed a PHP warning before its answer, the list of trusted domains was taken as empty, and its first entry (`localhost`, or the other gateway's address) was replaced. Only "not set" counts as empty now; any other failure stops the step.
- **A restore test left behind no longer blocks the next one on its port.** A failed or stopped test kept its network, and Docker refused the next test's network of the same name. A left network is now removed, with its stopped containers, before the next test, and the advice says `down`.
- **A restore test's own network is never offered as the home network**, neither in setup's choice of network nor at start-up.
- The Nextcloud fallback install's comment now says that its passwords are briefly in its process's arguments, as with the image's own first start.

### Fixed: drives on a NAS (0.46.2's own changes)
- **With only the backup drive on the NAS, the apps start again after a repair.** The menu left the start to the NAS check, which has no drive to look at in that case, so its hold was never lifted. The menu now starts the apps itself then, and the check lifts a hold left from before.
- **Drive-return doesn't start the apps on a NAS drive that fails writes.** It holds them as the NAS check would, and that check starts them once the drive takes writes. A drive that is only waiting for the NAS is no reason to wait.
- **Quitting the recovery menu doesn't wait for a stuck test write.**
- **The recovery menu checks the backup drive's NAS disk identity (WWN) too**, as the weekly copy does.
- **A busy USB drive (the weekly copy) never hides the HDD's password lists.**
- The NAS check no longer claims to keep a failed start "for the dashboard": the failure is reported in the check's log.

### Fixed: Linux families
- **A Fedora derivative that also names `rhel` (Nobara, say) is not taken for RHEL**, whose repositories have no release of its number. It is refused as not supported.

### Tried for real
- **The dashboard with its port handed over by systemd:** run as an ordinary user under `systemd-socket-activate`, it answered on the handed port. Handed another port than its settings name, it refused to start.
- Everything else is covered by tests only (1319 Python, 449 Rust).

### Not changed
- **Releases are not signed.** Whoever can push a tag to the project's GitHub can publish a release. Signed checksums would need a signing key and a step in the release process.
- **Slow connections:** a few hundred slow local connections can still keep the dashboard busy. Each one now holds a worker for much less time.

## v0.46.2 — 2026-11-04

A stabilization release: fixes only. They come from a new audit of 0.46.1 (four separate reviews: the NAS code, the Compose checks, backups and restores, drive moves and setup) and the project owner's two reviews of `v0.46.1-beta`. Each fix has a test that fails on 0.46.1.

### Fixed: Compose files can't reach further than the app
- **Networks are checked** (P1). The check looked at a model's networks only as a key name. These passed:
  - an external network named `host`, which shares the PC's network and makes the loopback-only ports meaningless
  - a network bridged straight onto the home network (`macvlan`)
  - another app's private network, which reaches its database
  - a container name or alias on the shared network that answers for another app (seerr calling itself `sonarr`)

  Now a model may use only its project's own network, made by Compose with no driver, options or addresses of its own. The media apps may also use the shared `nekoserver-media` network, but with no name or alias of their own there.
- **Only the download apps see the whole media library** (P1). Every app may bind `library` before; now only Radarr, Sonarr and qBittorrent may. Jellyfin keeps its movies and TV folders, read-only.
- **A bind's own options** are limited to `create_host_path` and `selinux`. Propagation could carry mounts out of the container.
- **An Immich update can't install a file its snapshot refuses.** The update now also checks what a snapshot needs:
  - the photos and the database bound where Immich looks for them
  - no other user
  - Immich's server using its own database and cache

  The snapshot check refuses unsafe security options, as the update does. Both checks take a cache volume for Redis.
- **The existing-volume check runs on every path:** also when a waiting update is installed, and on the fallback to the current Immich release.

### Fixed: drives on a NAS
- **A Btrfs NAS drive keeps its network mount options** when its default subvolume is pinned. The second fstab write left them out, so at the next start the drive was mounted before the network and the login.
- **A failed start after the NAS returns no longer keeps the apps held.** One app that wouldn't start left "held" set, so every minute everything was restarted again. Once the drives check out, the hold ends; what failed is said and kept for the dashboard.
- **Drive-return starts the apps only when every NAS drive takes writes**, not only when the NAS check holds them.
- **The recovery menu and the NAS check take turns.** The menu's note that the apps should start again could be written over by a check already at work, and the apps stayed stopped. The menu now says when the check refused, instead of always "started again".
- **The menu's test write gives up after 20 s** with a message when the NAS isn't answering, instead of freezing.
- **CHAP logins saved by 0.46.0 are noted**, so a login lost later is noticed. Settings from 0.46.0 didn't say which target had one.
- **A NAS holding only the backup drive gets the minute check**, and a target without a session is logged in to again, also the backup drive's while the media drive is fine.
- **The backup drive on a NAS is checked by its NAS disk identity (WWN)**, like the SSD and the HDD. Setup notes it; the weekly copy refuses a restored or cloned LUN with the same UUID.
- **A drive repair cut off is never called a success.** e2fsck killed part-way returns a negative code, which passed as "repaired"; the drive was mounted again and the apps started. Only 0, 1 and 2 count now.
- **The repair checks it has the drive the settings name** before stopping anything: with another drive mounted at the folder (or settings out of date), it unmounted one filesystem and checked another.
- STORAGE.md says the read-only protection and the repair are for ext4.

### Fixed: backups and recovery
- **The recovery menu offers every password list, newest first:** the monthly snapshots', the ones setup makes, and the USB drive's copies when it is plugged in. It looked only at the monthly snapshots, so a newer list from setup (and the only one before the first monthly snapshot) was never offered, and the USB drive was looked at only when the HDD had none.
- **A password list dated in the future (a wrong clock) is never the newest for good**, and one cut off before its manifest no longer takes the place of a good one.
- **Photos on the media drive:** setup and STORAGE.md say that their weekly archive copy is on the same drive, so the USB backup is the only copy on another drive.
- STORAGE.md says a missed week is caught up when the PC starts again, as the timers do. It said the opposite.

### Fixed: drive moves and setup
- **A move offers only drives setup would take.** An encrypted drive opened by hand (not in `/etc/crypttab`) or a loop device was offered. After the switch, setup refused it, and the move could go neither on nor back.
- **Setup never offers the USB backup drive as the SSD or the HDD.**
- **A server set up before 0.46.0, updated with no one at the keyboard, keeps its layout.** An empty music or photo folder was quietly put on the media drive.
- A cut-off `back` is told to go back again, not to start a move, and STORAGE.md says when a move cut off during its switch starts over.

### Fixed: the System tab
- **Debian shows a restart is needed when a newer kernel waits.** Debian keeps the running kernel's modules when a newer kernel is installed, and writes `/run/reboot-required` only with update-notifier, so "no restart required" was shown. A newer installed kernel of the same kind now counts.

### Fixed: releases
- **A beta tagged `v0.46.1-beta`** (as 0.46.1 was) is read as a beta by the updates page, the upgrade and the release-channel check. The updater accepted only `v0.46.1Beta`, and the check failed, leaving that beta marked as stable on GitHub. Both spellings are betas now (README.md, Release channels).

### Tried for real
- NekoServer's own Compose files pass the new checks, each run through `docker compose config` and the runtime's `check-compose`: the eight media apps, Nextcloud's, and Immich's own release file.
- The rest is covered by tests only. The NAS lab of 0.46.1 still stands; it was not run again for this release.

### Not changed
- `migrate.py back` still refuses while a move's record is unfinished. The move that could get stuck that way (a drive setup refuses) is no longer offered.

## v0.46.1 — 2026-11-04

A stabilization release: fixes only, no new features. It follows the four rules for NAS support:
- a list of what is tested, experimental or not supported (the new **SUPPORT.md**)
- the same guarantees for every kind of drive: the right drive, ready before the apps, and a way back after a fault
- interruption tests kept for good (the new **lab/nas_lab.py**)
- releases like this one, made only of fixes

Setup now also refuses what it can't manage safely, instead of guessing.

The fixes come from the project owner's reviews of 0.46.0 (H01 to H08, then three more lists), each with a test that fails on 0.46.0.

### How the work is split now
- **Setup decides once and writes the decision down; the runtime only checks it against reality.** Setup writes the folders it chose for each app (`paths` in the drives file). The runtime reads them and never works them out again, so the two can't disagree.
- **The facts both use are in one file**, `runtime/src/shared.json`: where each app's files go by default, the NAS check's files, the services that write to the drives, and the Compose keys an app may use. The runtime builds it in; setup reads it.
- **The Compose rules live once, in the runtime.** Setup's first Immich install asks the runtime (`check-compose`) instead of keeping its own copy of the rules.

### Fixed: drives on a NAS
- **A CHAP login is never lost** (H05, P1). Each setup run discovered the targets again in a way that rewrote their saved records, CHAP login included. Discovery now only lists them. Setup reads the login back after saving it and checks at every run that it is still there. If it is gone, setup asks for it again, or stops with a message when no one is there to type it.
- **CHAP logins work for records named `host,port`.** Setup didn't find a record of that form, so it couldn't save the login to it.
- **A wrong CHAP password is named.** The NAS refusing the login gets "the NAS refused the login", and setup asks for the CHAP login once more.
- **After Linux is installed again, the NAS still knows this PC.** Setup keeps this PC's iSCSI name in the settings (`network_storage.initiator`) and puts it back, so a new Linux doesn't get a name the NAS refuses. The host backups keep the name too. The CHAP password is never in a backup: setup asks for it again.
- **A setting that didn't stick stops setup** (H01). Logging in at every start, and the 10-minute wait: each update's result was ignored. Now each one is checked and read back.
- **A chosen target the NAS no longer lists stops setup** (H02). Before, it was silently dropped from the settings.
- **No network wait means no NAS** (H03). The start-up must wait for the network before it logs in. When this PC has no network manager that can say the network is up, or the wait can't be switched on, setup refuses. Before, it warned, and the drives went missing after each restart.
- **A NAS that starts after the PC is logged in to again.** The minute check sees the NAS answer and logs in, and the drive-return service mounts the drives and starts the apps. Before, the drive stayed missing until the next restart.
- **The minute check retries a stop that failed** (H06). A refused stop was recorded as done and never tried again. While the apps are held, any that started again is stopped again.
- **The hold lasts until every NAS drive takes writes.** Plugging the SSD in again (drive-return) started the apps while a NAS drive still didn't take writes. A drive that was gone or waiting while held let a restarted app carry on.
- **A drive with filesystem errors is shown.** ext4 counts its errors; the dashboard reads the count, alerts on it, and calls the drive recovered only once it is back to zero (after a check).
- **The drive repair waits for other work** (H07). "Check a drive that turned read-only" stopped the apps and unmounted the drive with no look at a drive move, an upgrade, an app update or a backup at work. It now holds the operation lock and checks for running NekoServer jobs first.
- **The runtime checks the NAS disk's identity (WWN)**, as setup does. A restored or cloned LUN carrying the same filesystem UUID is refused by the backups, Docker's start check and drive-return.

### Fixed: backups and recovery
- **The weekly USB copy takes Nextcloud's files from where setup put them** (H04, P1). With Nextcloud's files on the SSD, the USB copy refused the folder.
- **The Immich rebuild uses the library Immich really uses** (H08). RECOVERY.md always copied the photos into the SSD's library. The restore menu now ends with the exact command for your server, and the guide gives both folders.
- **The newest password list is the one copied to the USB drive** (P1). Setup named its lists in seconds and the monthly snapshots in microseconds, so an older monthly list outranked setup's newer one. The USB drive's retention could then remove the new copy at once. Lists are compared as times now, and setup's new ones are named in microseconds. The recovery menu sorts and dates them the same way.
- **A damaged password list is made again.** Setup called a list "current" when the passwords hadn't changed, without checking its files. Every weekly USB copy was then incomplete.
- **The weekly USB copy is switched on again with its app.** When no app was left to copy, the copy was switched off. Setting the app up again didn't switch it back on, and a new day or time was never installed.
- **A drive move recovered after a restart never switches to an out-of-date copy on a guess** (P1). A move record without the boot and the time (written before 0.45.8), an unreadable boot ID, or systemd not saying when a service last started now count as "the apps may have run": the move starts over. Before, they counted as "nothing ran".
- **A drive move never offers the USB backup drive, nor a NAS disk for the SSD.** Setup refuses both. The trouble showed only after the copy and the switch.

### Fixed: Compose files
- **More ways to get access are refused** (P1). The checks refused named keys, so new ones passed: `use_api_socket` (Docker's own socket), `post_start`/`pre_stop` hooks running with every right, and `secrets` or `configs` read from this PC's files. Both checks now take only the keys NekoServer knows (`shared.json`), so a key Docker adds later is refused until it is reviewed. The restore-test conversion gets only checked files.
- **A named volume is the app's own.** Any volume name passed, and Compose uses an existing volume of that name as it is, with whatever storage or files it has. The name must now be the app's own (`neko-<app>_<key>`), and an existing volume must be the one Compose made for that app, on Docker's own storage.

### Fixed: setup
- **An app's files on both drives stop setup.** Setup took the SSD's folder without a word. It now asks you to say which one the app uses.
- **The preserved release copy keeps `runtime/src/shared.json`.** Without it, a reinstall from the copy kept on the SSD would not start.

### Documentation
- **SUPPORT.md** says what is tested, experimental or not supported. Setup says "experimental" when the NAS switch is on.
- STORAGE.md, MUSIC.md and NEXTCLOUD.md describe the chosen locations instead of "on the SSD". With music on the media drive, the optional music backup is on the same drive: it keeps older versions, not a copy safe from that drive (or its NAS).
- STORAGE.md's NAS section covers the new refusals, the retries, the error count and reconnecting after Linux is installed again.
- **The front page** (README.md) mentions NAS drives and SUPPORT.md, and its drive table follows the chosen locations. Its pictures show smaller (720 px wide; the overview 480 px), and the dashboard, setup-window and overview images are 20–60% lighter (429, 396 and 108 KB). The two terminal recordings stay as they are: re-encoding saved under 3%.

### Tried for real
The new lab (`sudo python3 lab/nas_lab.py run`) builds an Ubuntu 24.04 VM with the real open-iscsi, and a software iSCSI target stands in for the NAS. NekoServer's own NAS step, drive step and units set the VM up. A stand-in service plays the apps' writer. The lab ran in QEMU without KVM, so slowly.
- **All six scenarios passed** in one clean run, with this release's runtime:
  - **A restart:** the drive was mounted after the network and the login, the writer started, and the waits setup sets were in place again (120 s, 600 s).
  - **A 30-second network cut and a 200-second network cut:** no write failed; the longest waited 204 s.
  - **A NAS power cut:** no write failed.
  - **The NAS switched on four minutes after the PC:** the drive was missing at start. The minute check logged in again once the NAS answered, and drive-return mounted the drive (passing the new WWN check) and started the writer.
  - **An outage longer than the waits:** the minute check stopped the writer and held it, the recovery menu repaired the drive, and the writer started again.
- **CHAP** against a real login (wrong password refused, right one accepted, kept when setup runs again), in the VM, earlier in this release's work.
- **The lab itself had bugs, now fixed:** it put the kernel modules in the wrong folder (no 9p share in the VM), chose disks by `sdX` names (they change between starts; now by label), kept one run's state for the next (each run now starts from a clean disk), and asked for KVM where there was none.

Not tried: a real EX4100, Docker apps on a NAS drive (the lab VM has no Docker), and the password-list and USB-schedule fixes outside their tests.

## v0.46.0 — 2026-11-04

Two new things, built for a NAS-based server (a WD My Cloud EX4100 with two mirrored pools, an i3 laptop running NekoServer, a 250 GB SSD on the laptop by USB):
- **The media drive and the backup drive can be on a network storage box (NAS) over iSCSI.**
- **Setup asks where each app keeps your files**, and every backup follows the choice.

**Tried for real**, in a lab VM (Ubuntu 24.04 with the real open-iscsi), against a software iSCSI target standing in for the NAS:
- Setup's NAS step logged in to two targets and listed both LUNs by their stable names. It refused to format them and gave the commands instead.
- The drive step mounted the NAS LUN with the network options and never offered it for the SSD.
- After a restart, the LUN came back by itself: network, then login, then mount.
- A 30-second outage and a 30-second target power cut only paused the writes.
- With Linux's default waits, a 200-second outage aborted ext4's journal. With the waits setup now sets, the same outage only paused the writes.
- A longer outage, with the waits shortened for the test: the new check stopped the apps once the drive stopped taking writes. The recovery menu's new check repaired the drive, and the apps started again.

Not tried: a real EX4100, Docker apps on a NAS drive (the lab VM has no Docker), and CHAP logins (the lab target had none). The setup window shows these questions the way it shows every setup question; that part wasn't tried in a browser.

### New: drives on a NAS
- **A switch on the setup window's first screen:** *My media and backup drives are in a network storage box (NAS)*. Off by default.
- **The new step "Drives on the network storage box":**
  - Installs the iSCSI tools (open-iscsi; iscsi-initiator-utils on Fedora and RHEL).
  - Shows this PC's initiator name, to allow on the NAS.
  - Asks for the NAS's address, checks that it answers, and lists its targets for you to choose.
  - Asks for a CHAP login if the NAS needs one. The password is written in the target's own settings, readable by root only, never on a command line or in `my-config.json`.
  - Logs in, again at every start, at the address you gave, even when the NAS lists itself at another (found in the lab: the login failed otherwise).
  - Lists each LUN with its size, filesystem and identity (WWN).
- **Never formats.** An empty LUN gets the exact `mkfs.ext4` command, with a label of its own, to check and run yourself.
- **The drive step** marks NAS disks *on the network storage box*, never offers them for the SSD, and keeps their identity (WWN), so a different disk with the same filesystem ID is refused. They are mounted once the network is up and this PC is logged in (`_netdev`, and the login service required). An ext4 one turns read-only on write errors rather than carry on half-written.
- **Longer waits for the NAS.** Setup raises iSCSI's wait to 10 minutes, and the disk driver's to 120 s per try (a udev rule for iSCSI disks only), so a NAS away for up to ten minutes only pauses reads and writes. Linux's defaults give up after two to three minutes, and ext4 then aborted its journal (seen in the lab).
- **A check every minute (`nekoserver-nas-watch`)** tries a small write on each NAS drive. Linux still shows an aborted ext4 as mounted "rw" (statvfs says so too), so only a write tells.
  - When a drive stops taking writes, it stops the apps that write there (Docker, the shared folders, the home gateway), once.
  - It starts them again only when every NAS drive takes writes, through the same checks as when a drive comes back.
  - A NAS that is only slow to answer gets no action: its writes wait.
- **The recovery menu's new "Check a drive that turned read-only":** it stops the apps and unmounts the drive (never by force). It checks and repairs the filesystem with your yes (`e2fsck`; anything it won't fix on its own is left to you), mounts the drive again, makes sure it takes writes, and starts the apps.
- **The dashboard** shows the connection to the NAS, a drive that turned read-only or waits for the NAS, and "health watched by the NAS" instead of SMART, which this PC can't read through iSCSI. A NAS alert recovers only once Linux says the session is logged in again, and a read-only drive is never "back". A NAS connection no longer used is dropped quietly.
- **The guide** (STORAGE.md, "Drives on a network storage box") covers the EX4100's own steps: a target with a LUN on each pool, allowing only this PC, fixed addresses.

### New: where each app keeps your files
- **After the drives, setup asks** where Immich's photos, the music library (with its downloads) and Nextcloud's files go: the SSD (faster) or the media drive (more room). The better one comes first:
  - photos on the SSD from 500 GB, music from 400 GB
  - Nextcloud's files always on the media drive

  The apps' settings and databases stay on the SSD.
- **Everything follows the choice:**
  - the apps' folders
  - the photo archive copy and the weekly USB copy
  - the music backup
  - the repair and restore menus
  - the update's checks
  - the drive space and acceptance checks
  - the media health checks

  All of them read the paths from one place (`neko_common` and the runtime's `common`). A test checks that no path is written out by hand any more.
- **Servers set up before 0.46.0 keep their layout:** a place that already holds files stays where it is, and the apps' definitions come out exactly as before. A setting changed by hand while the files are still on the other drive stops setup instead of starting an app on an empty folder.

## v0.45.8 — 2026-11-03

From a second full audit of every part of the code (the runtime, setup and its window, the gateway, the backups' reports, the dashboard and its alerts), each finding checked against the code before it was fixed. Again no finding allowed getting past the PIN, attacking the page from another site, or injecting commands. Each fix has a test, and each test was run against 0.45.7 and fails there.

### Fixed: from the project owner's review of 0.45.7
- **A drive move cut off before its switch never switches to a copy that is out of date.** 0.45.7 started over when the apps ran again on the old drive, but only if they were running when `resume` looked. Apps that ran after a restart and were then stopped (for a recovery, say) went unseen, and the move switched to the new drive's older copy. The move's record now notes the boot and the time; a restart since, or any of its services started since (still running or not), means starting over.
- **"Start the move again" works.** The copy the first move made is on the new drive, so the move refused it at once as "not empty". A move now notes the copy it makes; started again with the same two drives, it goes on with that copy (its last pass removes what is no longer on the old drive, and every file is compared after it). Any other drive must still be empty.
- **Staging a monthly snapshot can't report success for a split copy.** `monthly-recovery.py --stage` named its folder by path for each part. A folder swapped in at that path between the parts got the second part and the "checked" record. Everything is now written through the folder it made, opened once; if the path no longer leads to it, it says so and writes no record.
- **0.45.5's restore-test firewall rule is removed.** The corrected rule was added beside the old one, which still dropped the traffic between the test's own apps until the PC restarted. Once the right rules are in, each copy of the old one is taken out. Tried on a real iptables.
- **A downloaded Compose file can't reach this PC's files through a named volume, or get devices beyond the graphics chip.** The update's check refused a direct bind of `/`, but took a named volume defined as a bind (`driver_opts: o: bind, device: /`), and any `devices` or `device_cgroup_rules`. A named volume must now be on Docker's own storage: no driver options, no other driver, not external. The only device allowed is the graphics chip (`/dev/dri`, or one of its card or render nodes, at the same place), for Jellyfin and Immich's server. `gpus` and `runtime` are refused too. Setup's first install of Immich now runs the same check on the release's Compose file before starting it. Before, nothing checked it there.
- **Damaged database copies never push out good ones.** The weekly Immich and Nextcloud database copies were kept by date alone. With the default four, three newer damaged copies and a fresh good one removed the older good copy, leaving one good copy of four. Copies without their note took places too. Now only copies that match the checksum in their note count toward the four. A damaged or unchecked copy stays only while it is newer than every good one, and with no good copy at all the newest stay, as before. The copy just made is always kept.
- **Nextcloud names such as `.alice`, `_admin` or `@home` work for the update's login check.** Setup accepted them, but the command filter refused a name that didn't start with a letter or digit. It now takes every first character a Nextcloud name may have, except `-`. Setup also stops taking names that Nextcloud itself can't have.

### Fixed: privacy and safety
- **Your file names no longer reach the dashboard's status file.** That file can be read by every account on the server. A damaged backup copy, or a weekly USB copy that left files out, put up to five of your Nextcloud or photo file names in it, and in the dashboard's alerts. It now gives the counts only; the repair menu (`sudo bash install.sh --recover`) and the backup's own report (readable by root only) still name the files.
- **The race in the backup copy is closed.** 0.45.7 listed a narrow race (a folder in the path swapped for a link between the check and the open). The runtime now opens each file with the kernel refusing a link anywhere in its path (openat2 with `RESOLVE_NO_SYMLINKS`); on a kernel too old for that, it keeps the earlier check.
- **A file on the backup drive can't fill the memory.** The list of files of each weekly copy is unpacked from the drive; a small file that unpacked to gigabytes was read whole. It is now read up to 1 GB, then left.
- **A broken reply from OpenRGB can't make a list of billions of colours.**
- **Setup's window never writes over a settings file it can't read.** When `my-config.json` couldn't be read (a typo made while editing it by hand), a switch pressed in the window replaced it with the defaults. It now says the file can't be read and changes nothing.

### Fixed: the dashboard and alerts
- **The NekoServer tab shows how the last upgrade went.** Its "last upgrade" line read a report nothing wrote, so it always said "unknown". The upgrade now writes it: passed, put back on the release you had (a warning, your apps work), or needs you (with what to do).
- **An upgrade at work is no longer shown as cut off.** The dashboard asked systemd about a service called `nekoserver-upgrade`, which doesn't exist (each upgrade runs as `nekoserver-upgrade@<release>`).
- **No false "RECOVERED" for Tailscale or the outside monitor.** When their state couldn't be read, an open alert was taken as fixed and "RECOVERED" was sent to your phone.
- **A two-drive Btrfs pool whose error counters can't be read stays listed** as "unknown". It was left out, and its open alert was then dropped as if the pool had been taken out on purpose.
- **The log commands name the service that ran.** With weekly photo backups the archive runs as the Immich database copy's service, and the weekly updates, the daily check and upgrades had no service named at all.
- **Setup says "running now" while an app update runs.** The weekly updates, "Update now" and the monthly retry weren't counted, so setup said the update "did not finish" and told you to start the service that finishes it, while it was still working. The uninstaller waits for them too.
- **The acceptance check doesn't ask for the photo jobs without Immich.** With Immich switched off they are off too, so the check could never pass.

### Fixed: setup
- **A chip that decodes 10-bit video gets Jellyfin's 10-bit decoding.** Jellyfin's 10-bit HEVC and VP9 decoding stayed off even when the graphics chip supports them.
- **Nextcloud keeps the trusted proxy you added.** Setup wrote its own proxies over the first two entries of the list, removing one you had added.
- **Drive sizes are never rounded up.** A drive with 19.96 GB free was shown as "20 GB" while being refused as too small. A new drive sold as "1 TB" (931 GiB) is also no longer called smaller than recommended.
- **The music port is described as it is chosen:** 8446 unless another program has it; the phone setup page shows the one in use.

### Tried for real
- The firewall cleanup, on a real iptables: with two copies of 0.45.5's rule in place, both were removed and only the right rules stayed.
- Monthly staging with real tar archives (the swap test runs real `tar`).
- The rest is covered by tests only (the Rust ones on a real Linux kernel, the dashboard's in Node). The lab checks of 0.45.5 to 0.45.7 still stand.

## v0.45.7 — 2026-11-03

From a full audit of the code: five separate reviews (the dashboard and control service, the backups, app updates and rollback, setup, recovery and drive moves), each finding checked against the code before it was fixed. No finding allowed getting past the PIN, attacking the page from another site, or injecting commands. Each fix below has a test; the Python ones fail on 0.45.6.

### Fixed: the more serious ones
- **The daily check now pins each app by image ID, never by tag.** On a new server the check pinned every app by tag (`jellyfin:latest`). Its download then moved the tag, so running `sudo bash install.sh` before that app's first update night started the new image untested, with no snapshot; the dashboard also showed the new version as installed. It now pins what the containers run, by image ID, and re-pins pins made by tag. It downloads nothing for an app it can't pin.
- **A monthly check whose restore test runs past the night is done, not run again.** It installs nothing, but it stopped at the night's end like an update would, and came back every night (all apps stopped for hours each time). Each such run counted as complete, so with `keep_snapshots` 3 the earlier months' snapshots were all removed within three nights.
- **App updates and the monthly check no longer wait hours on each other.** The monthly run holds the backups' lock while it waits for the USB drive; an update held the USB drive's lock while it waited for the backups'. An update on the same night as a monthly retry, or "Update now" during a monthly run, stalled both for up to 3 hours. An update now never holds one of the two while waiting for the other.
- **"Install at the next update night" works on a new server too.** 0.45.6 let the control service write the folder that stores your choice, but systemd skips a folder that doesn't exist when the service starts, and on a new server the first daily check creates it only hours later. Setup now makes the folder before starting the service.
- **A drive move cut off before its switch, whose apps ran again, starts over.** If the switch failed (the old drive was busy) and the computer then restarted, the apps ran on the old drive. `resume` then switched to the new drive's older copy, so what was saved in between was missing from the server. Now `resume` sees the apps ran again and stops the move, keeping the old drive; run the move again.
- **A Nextcloud user can't block the weekly USB copy by naming a file like the copy's own records.** A file called `notes.neko-latest`, `.neko-names.json` or `film.neko-part`, or a user called `neko-damaged`, was copied, then reported "missing" every week. That failed the copy and kept the monthly snapshot and updates waiting. Such names are now named in the report and not copied.

### Fixed: smaller ones
- **Notes on a USB drive are read without following links, and within a size.** This covers the current-version notes and the folder name records: a drive someone else prepared could link them to `/dev/zero` or a file outside the drive.
- **A damaged copy that can't be repaired during the live Nextcloud or photo pass** (the file changed meanwhile) counts as a file in use; it no longer fails the whole copy.
- **Setup never changes a file's owner through a link.** It wrote into folders the desktop user owns (the Steam launcher, the desktop link), then changed owners by path. A link swapped in meanwhile would have been followed.
- **A NekoServer upgrade cut off part-way leaves no record behind.** A download cut short, or a check that got half a reply, ended the upgrade with an error and left its record, so app updates and the monthly check waited until the next restart. The download now just fails ("this server stays on …"); a failed check puts the previous release back.
- **The update's login check works for a Nextcloud administrator whose name has a space** ("Mary Smith"); the command filter refused it.
- **Each account on the server has its own PIN lockout.** A program of another account typing wrong PINs locked out the person at the server for up to a day.
- **More room for slow connections.** A few dozen connections sending a byte now and then kept the dashboard's four workers busy; it now has 16, each held at most about 4 s.
- **On a phone, "Open" shows only for apps the Tailscale gateway publishes.** It showed for every app with a Tailscale port, and those links led nowhere.
- **A lighting change while OpenRGB hangs no longer says "unavailable" when it was saved.** The page and the web server now wait longer than the control service can take.
- **The record that an update went in is written after its commit.** A run cut off in between left a record saying installed though it was undone.
- **An update cut off after its commit is noted installed** (by resume), so it isn't installed again.
- **An update's media check waits for the hourly one** instead of failing at once and undoing a good update.
- **A downloaded Compose file can't gain rights NekoServer's apps don't have.** `volumes_from`, `cap_add`, a security option other than no-new-privileges, `userns_mode` and `cgroup` are refused.

### Not changed
- A narrow race in the backup copy (a parent folder swapped for a link between the check and the open) is still possible for someone who controls the app's files and wins it. A lost race stops the run, loudly. Closing it needs the copy rewritten to open every folder through the one above it; that's for a later release.

## v0.45.6 — 2026-11-03

Found by using the Updates page in the lab (made-up versions waiting, a PIN set), and fixes for the project owner's review of 0.45.5.

**Tried for real** (the lab, with Docker): the restore test's firewall rules with two containers on the test network. With bridge netfilter on (Docker turns it on), 0.45.5's rule also dropped the restored Immich's connection to its own database; with the fixed rule that connection works, while this PC and the network stay unreachable and the published port answers. In the lab dashboard, "Install at the next update night" now saves the choice (it failed before), and each waiting version's line was read in the browser.

### Fixed
- **`migrate.py back --drive media_hdd` takes back the HDD.** `back` ignored `--drive` and took back the first drive with an earlier one in the settings (the SSD). It now takes the drive named; when both drives were moved and none is named, it asks which and changes nothing.
- **A move whose final check failed can be finished.** After setup or the check failed, the apps run again on the new drive; `resume` then tried to unmount that drive, failed (it is in use) and stopped before running setup again. When the new drive is already the one mounted there, `resume` now runs setup and the check again without unmounting it.
- **The restore test's apps reach each other.** The rule that stops the restored Immich reaching this PC and the network also dropped its connections to its own database, Redis and ML service when bridge netfilter is on, as Docker sets it. Traffic that stays on the test network now passes.
- **A drive move never offers a partition of the boot disk or of the system's Btrfs pool.** Only the disk holding `/` counted as the system's. Now the disks holding `/boot`, `/boot/efi`, `/efi`, `/usr`, `/var`, `/home` and swap count too, as does every member of a Btrfs system spread over several drives (lsblk shows its folder on one of them only).
- **"Install at the next update night" works.** The control service may write only a few folders, and the one holding the version you choose (`backups/updates`) was not one of them, so the button always failed ("Read-only file system"). Found by clicking it in the lab with a PIN set; it now saves your choice.
- **Each waiting app version says when it really installs.** A version that had waited long enough said "installs from Nov 1" on Nov 3, and every waiting version said it would install, though an update night installs one: the one you chose, else the newest that has waited long enough. Each now says which it is.
- **The PIN window names updates and upgrades**, not only restarting or closing apps.
- **A drive that is too small says the size it needs.** A 20 GB drive was refused as "too small: it needs at least 20 GB" (a formatted drive keeps some of itself, so 20 GB free needs a 22 GB drive). The messages now name the drive size needed, with the free space it gives.

### Tests
- A test for each; the move ones fail on 0.45.5, the firewall rule's was tried on a live Linux bridge.

## v0.45.5 — 2026-11-03

Found by installing 0.45.4 in the lab and opening its dashboard in a browser.

**Tried for real** (the lab: Ubuntu 24.04 with systemd, two file-backed drives; this lab can't download Docker or app images, so it ran the dashboard profile): setup with `--check`, then `--profile dashboard --apply`; every step passed and the dashboard, its collector and the control service ran. Every dashboard page and the three Updates tabs were opened in Chromium, with no page errors, and at phone width with nothing wider than the screen. The System check ran for real: 116 Ubuntu updates, security fixes marked, the restart "not known" with its reason. The drive move list, a move refused while the operation lock was held, and an upgrade refused for the same release, for an unfinished move and for a release that isn't there were tried for real. Setup started by hand during a move stopped and named the command that finishes it.

### Fixed
- **The dashboard showed lists of words as empty.** Since 0.41.1 the page's list helper kept only rows (objects), and these lists hold plain words, so it dropped every one of them:
  - the System tab said "whether a restart is needed is not known: ." with no reason, and never named the reasons a restart is needed;
  - an update never said it restarts Docker, Samba, Tailscale or SSH;
  - a RAID array or Btrfs pool was never shown with the drives it holds, nor named after them.
- **The System check says why it did not run in one line.** With the SSD missing, it refused correctly but printed a Python traceback; it now prints one line and exits with code 1.

## v0.45.4 — 2026-11-03

Fixes for the project owner's three reviews of 0.45.3 (18 findings). Built on 0.45.3 (merge PR #56 first).

**Tried for real:**
- **The Immich restore test's isolation, with Docker in the lab:** a container on the test network reached a service on this PC, at the network's own address and at the PC's address. With the new firewall rules it reached neither, and the published port still answered. Adding the rules twice adds them once.
- **openSUSE's Python repair step** was run in bash with stand-ins for `zypper` and `python3`: during an upgrade it stops (exit 4) without running zypper; run by hand, it still runs `zypper update`.

Everything else was tested with the automated tests only.

### Fixed: the two most serious
- **A nightly restore stops when its folder's drive goes.** If the drive with the restore folder was unplugged or replaced part-way, the restore made its folders again at the same path and went on writing there: on the system disk, or on another drive. Now the folder is opened once and every file is made from that open folder; before each one, the path must still lead to it, and a folder on another drive is refused. That is how the photo restore already worked; both now share the same code.
- **Failed app updates no longer fill the SSD.** Each update that was undone kept its failed app data (`appdata/<app>.neko-failed-<run>`), and nothing weekly ever removed it. Now it goes with its run's snapshot, and of the undone updates of an app only the newest is kept (to look into).

### Fixed: backups and app updates
- **Nextcloud users whose names start with a dot (`.alice`) are backed up.** Nextcloud allows those names; the USB copy skipped them without a word. Only a name the copy's own records use (`.neko-…`) can't be copied; that user is named in the report, and the copy is not called complete.
- **The daily update check checks the room on the SSD before it downloads.** It downloads a new version's images only when the SSD keeps its reserve afterwards. Images of versions no longer waiting (replaced by a newer one, now running, or changed by setup) are removed after each check, not only after an update installs; an update's own clean-up keeps noting those still waiting, so they are removed later.
- **Old app-update snapshots go only while the newer ones are intact**, as for the monthly ones. A newer snapshot that fails its checksum check keeps the older ones and is named.
- **An update that does not fit can free its own undone updates' snapshots** (on the HDD, with their data on the SSD), oldest first; a complete snapshot is never removed for room.
- **Update now and a weekly USB copy no longer wait on each other.** An update held the backups' lock while it waited for the USB drive's lock, and the USB copy then waited half an hour for the backups' lock and left out its fresh Nextcloud database copy. An update now takes the USB drive's lock first and keeps it to the end; a copy that starts meanwhile waits at its start, holding nothing.
- **Nextcloud with two-factor sign-in is "not known" in the update's login check**, never "signed in": its saved password can't be tried.
- **An app update's record no longer says its restore test passed** (`restore_test: "not_run"`); only the monthly check runs it.
- **A NekoServer upgrade keeps its way back.** Setup's clean-up of earlier releases could remove the release an upgrade at work would put back (with a newer release that failed still kept, say), before the upgrade checked the result. Releases the upgrade's record names are kept, and every release when that record can't be read.
- **The manual Immich restore test can't reach this PC or the network.** Its network only had IP masquerading off, which isn't a firewall: the restored app, with your production settings, could reach services on this PC. Two firewall rules now drop every connection it starts itself; without them the test does not start.

- **Nextcloud accounts with a space or an apostrophe get their folders back on a new HDD.** After the files folder was given back on a new HDD, accounts like `Mary Smith` or `o'brien` were left out (the name check allowed neither, though Nextcloud does), and the file scan's errors went unseen, because `occ files:scan` ends with exit code 0 anyway. So setup said uploads worked again and dropped its note to finish the job. Now every account Nextcloud lists gets its folder, checked to be there, and its own scan, which must report 0 errors. Until every account is done, the note stays and the next setup tries again. An account name Nextcloud itself would not accept is named, never skipped.

### Fixed: drive moves, the System tab and upgrades
- **A move never offers a partition on the system's disk when the system is encrypted.** With `/` on an encrypted (LUKS) partition, the system's disk was taken to be that partition, so another partition of the same disk could be offered. Each filesystem is now traced down to its physical disks, through encryption, LVM and RAID.
- **A backup at work stops a move** instead of being cut off half-way. A running backup is "activating" to systemd, not "active", so the move did not see it. Now it stops the timers first; if a job is still at work, it stops, and the apps run as before.
- **openSUSE's system stays as it is during a NekoServer upgrade.** If Python needed newer libraries, setup brought the whole system up to date even during an upgrade from the dashboard. Now it stops and says to run setup in a terminal, as on Arch.
- **The System check never writes onto the system disk.** With the SSD missing it wrote its answer under the SSD's empty folder. It now checks that the SSD is mounted first.
- **Security fixes on Fedora, RHEL and Arch.** They were always shown as "not a security fix". Fedora and RHEL now ask `dnf updateinfo`; Arch asks `arch-audit` when it is installed. Where the system can't say (openSUSE, Arch without arch-audit), the tab says it is not known.
- **The stable release of the version you run is not offered.** The check offered it, and the upgrade refused it, because both keep their files in the same folder and one can't be the way back to the other. Only a release with a newer version number is offered now.

### Tests
- A setup window test failed on CI by chance: a timestamp's digits held the PIN it checks is never recorded. It now leaves the times out of that check.
- A test for each finding. The Python ones fail on 0.45.3; the Rust ones use functions 0.45.3 doesn't have, so they weren't run against it. The restore that loses its folder, the openSUSE step and the firewall rules are exercised for real (a real folder, bash, iptables).

## v0.45.3 — 2026-11-03

Fixes for the project owner's two reviews of 0.45.2: the drive move's end check, a move overlapping an upgrade, its /etc/fstab switch, finishing one whose apps did not start, an app update's rollback, and the login check of a held-back Immich or Nextcloud.

**Tried for real** (the lab: Ubuntu 24.04 with systemd, two loop-device drives): a move with a commented-out /etc/fstab line naming the new drive (the real line was switched, the new drive mounted, data, links, owners and attributes kept); a `back` refused while another process held the operation lock (nothing changed). Docker (Compose 5.5) was asked what it records for a port it picks (`"0"` asked, the real one under NetworkSettings), which is what the login check now reads. Setup and the server check in the move, the rollback and a real Immich or Nextcloud update were tested with the automated tests only.

### Fixed
- **A drive move is checked at the end the way an upgrade is.** It took setup's exit code 1 as success, but that can also mean a step failed, so a move could say "Done" with broken apps. Now it notes which setup steps work before the move, and after setup and the restart it runs the upgrade's own check: those steps work again, the dashboard answers and every NekoServer service runs this release. If not, it says what, keeps its record, and `migrate.py resume` runs setup and the check again. `back` is checked the same way.
- **A drive move and a NekoServer upgrade can't overlap any more, also from a terminal.** `upgrade.py` didn't look for an unfinished move's record. It does now, and both hold one operation lock (`/run/nekoserver-operation.lock`) from start to end, including when they finish a cut-off run (`resume` waits for the lock).
- **Only the active `/etc/fstab` line counts.** The move skipped the switch when the new drive's UUID appeared anywhere in the file, even in a comment, and left the real line naming the old drive. Now it reads the one active line that mounts the folder, and after mounting it checks that the new drive is the one mounted there; if not, it stops and says so.
- **Finishing a move whose apps did not start no longer talks about the old drive.** A restart failure after the switch was recorded like one before it, so `resume` said "the old drive, unchanged" while the new drive was in use. They are now recorded apart (`started_partly` after the switch), and `resume` starts them on the new drive and runs the check. A 0.45.2 record is told apart by which drive is mounted.

- **A failed app update rolls back only that app.** An update snapshots only the app it updates, but the rollback asked for the folders of every app set up, found the others missing and stopped half-way ("Rollback state incomplete"), which left the update unfinished and every later one waiting. It now puts back only what that run's snapshot holds (its manifest) for the apps that run changed (its record).
- **A healthy Immich or Nextcloud update passes its login check.** While an update is checked they run on a port Docker picks, on this computer only, but the login check accepted only their usual port, so it refused them, and the update was rolled back. The check now reads the held-back container's real port from Docker (on 127.0.0.1 only, never below 1024) and signs in there, with the same identity checks (its project, service, folder and that it runs). Only the update's login check accepts it.

### Tests
- A test for each fails on 0.45.2: setup's step failures found by the end check; a move refused while the operation lock is held, and an upgrade refused while a move is unfinished; a commented line naming the new drive; a mount of the wrong drive; apps that do not start after the switch, finished on the new drive (also from a 0.45.2 record). A rollback asks only for its own app's saved paths; the login check takes the held-back container's port and refuses a low or fixed other one, another project, or a check that is not the update's. The test stand-in for `mount` now mounts what /etc/fstab's active line names, as Linux does.

## v0.45.2 — 2026-11-02

Fixes for the project owner's two reviews of 0.45.1: going back after a drive move, the settling of app updates, the restart check on the System tab, an Immich major's approval, an upgrade's setup that runs out of time, and Update now's version. Built on 0.45.1 (merge PR #54 first).

**Tried for real** (the lab: Ubuntu 24.04 with systemd, two loop-device drives): a drive move, then going back while setup held its lock (refused, nothing changed), then going back for real (fstab and the settings name the old drive again and remember the newer one, the service writing to the drive runs again, no record left). The app updates, the upgrade and the System tab were tested with the automated tests only.

### Fixed
- **Going back after a drive move (`migrate.py back`) has the move's checks and a record that survives a restart.** It did not check that setup, an upgrade, an app update or the monthly check was at work, and the list of what to start again lived in `/run`, which a restart empties. Now it checks the same as a move (also the backups' shared lock), refuses to run from the drive it moves, and keeps its record in `/etc/nekoserver-backups/migrate.json`, so `sudo python3 migrate.py resume` finishes it after a restart, as for a move. It stops and starts the apps the same way, and remembers the newer drive, so you can switch again. A setup started by hand while a move is unfinished now stops and says to run `migrate.py resume` (the move's own setup runs are not affected).
- **Daily app builds now become ready to install.** The daily check kept only the last four versions it found for an app, but a version must wait 7 days (the default) before it is installed. An image that publishes a build every day pushed each one out before it had waited long enough, so it was never updated. Now it keeps the newest version, the oldest one still settling, the newest one that has settled and one you approved (never more than four), so the oldest settling one becomes ready on time.
- **Taking back an Immich major upgrade's approval now stops it.** The approval (`maintenance.immich_major_update`) was checked when the daily check downloaded the new major, but not again when it was installed. Removing it afterwards left the downloaded version to be installed anyway. Now it is checked again when it would be installed, as Nextcloud's already was.
- **A NekoServer upgrade whose setup ran out of time is put back at once.** A setup that ran past its six hours (or could not be started) ended the upgrade with an error before the previous release was put back; the record stayed, so it was put back only at the next start. Now that is a failure like any other: it is noted in the record, and the previous release is set up again and checked straight away (the record stays when that fails too).
- **Update now installs the version shown next to the button.** It used the update night's choice, which prefers a version you chose earlier for the night, so it could install an older version than the one you pressed it for. The dashboard now names the version, the control service checks it is still waiting, and the worker installs exactly that one (`nekoserver-update-now@<app>:<version>`).
- **"Restart not needed" only when the system's check said so.** On Fedora, RHEL and openSUSE a missing `needs-restarting` or `zypper needs-rebooting`, or one that failed, showed as "no restart needed". The System tab now shows needed, not needed or **not known**, with the reason.

### Tests
- Each fix has a test that fails on 0.45.1: going back while another job is at work, a going back cut off part-way and finished by `resume`; daily builds over 12 days with 7 days to settle; a restart check that is missing or fails; an Immich major whose approval was taken back after it was downloaded; an upgrade setup that times out or cannot start; Update now with an older version chosen for the night.

## v0.45.1 — 2026-11-02

Fixes for the project owner's two reviews of 0.45.0: the NekoServer upgrade and the drive move.

**Tried for real** (the lab: Ubuntu 24.04 with systemd, two loop-device drives):
- The drive move again, with its new checks: done, as in 0.45.0.
- The old drive unmounted while the apps were being stopped: the move stopped before its last copy, and the new drive's copy was still there.

### Fixed
- **The upgrade now sees which setup steps worked before.** It looked for the status "complete", which the installer never writes ("success"). So the list of steps that worked before was always empty, and a step the new release broke went unnoticed. The tests used "complete" too, which hid it; they now check the installer's own word.
- **Putting the previous release back is checked before it is called done.** Its setup ending with exit code 1 (which can mean a step failed) was taken as success, the record removed and "runs again as before" said. It now gets the same check as an upgrade: every step that worked before, the dashboard and every service on that release. Until that passes, the record stays, and app updates and the monthly check keep waiting. After a restart, the check uses the steps the upgrade noted when it began.
- **The dashboard is asked on its own port.** The check always asked port 8787. Setup picks another port when 8787 is taken, so a good upgrade could be undone. It now uses the port that release's setup saved.
- **A drive move checks both drives before each step.** It copied from the drive's folder without checking it was still the drive. A drive that dropped out would leave that folder an empty one on the system disk: the last copy (which deletes from the new drive what is not on the old one) would then erase the copy, and the empty-to-empty comparison would pass. Now, before each copy, before the comparison and before the switch, the old drive must still be the one mounted there (UUID, filesystem and Btrfs subvolume), and the new one at its own folder. Otherwise the move stops with nothing changed.
- **A move whose stopping of the apps failed part-way starts again all it had stopped.** It started again an empty list and removed its record, while it said everything ran as before. It now starts again what its record lists. The record goes only once all of it runs; otherwise it stays, names what is left, and `migrate.py resume` finishes once you have started those.
- **Going back to an old Btrfs drive mounts its own subvolume again.** The move remembered only the old drive's UUID and filesystem, so `back` could mount the drive's top level instead of `/@media`, say. It now keeps the whole record, the subvolume as mounted included, and `back` puts it in `/etc/fstab` and the settings again.
- **Every NekoServer service must run the new release, not only the dashboard.** The check looked at the dashboard's service alone. Now any installed `nekoserver-*` service or timer whose definition names another release's folder fails the check: the backups, the monthly check, the updates and the rest.

## v0.45.0 — 2026-11-02

The Updates page's System tab, first step: it shows, it changes nothing. Also two faults in 0.44.0's drive move, found by trying it for real.

**Tried for real** (the lab: Ubuntu 24.04 with systemd, two loop-device drives):
- The System check on real apt: 122 updates waiting, the same count as apt's own.
- A full drive move: a 1 GB ext4 media drive moved to a 2 GB one while a NekoServer service kept writing to it.
  - Owners, permissions, hard links and extended attributes came across.
  - The checksum comparison passed.
  - `/etc/fstab` and the settings named the new drive, and the old fstab was kept aside.
  - The writing service ran again on the new drive.
- `migrate.py back` went back to the old drive. NekoServer's setup run at the end of each was left out: the lab machine has no NekoServer set up.

### Added
- **The System tab** shows:
  - the Linux package updates waiting (from `apt-get -s`, `dnf check-update`, `zypper list-updates`, or `checkupdates` on Arch), each marked when it is a security fix, needs a restart of the computer, or restarts Docker (every app), Samba, Tailscale or SSH;
  - whether the computer needs a restart now;
  - the system's release.
  
  A daily, read-only job (`nekoserver-system-check.timer`, `system_updates.py`) reads them; it never installs, removes or refreshes a package. Installing system updates from the dashboard comes later, with a recovery backup of the system first.

### Fixed
- **0.44.0's drive move always stopped before its last copy.** It asks systemd for NekoServer's running units by the pattern `nekoserver-*`, and its own argument check refused the `*`. The move then stopped as designed, with nothing changed and the apps on the old drive, but it never got through. The pattern is allowed now.
- **`migrate.py list` stopped with an error** when one of the two drives' folders could not be read (not mounted). It now says so for that drive and lists the other.
- **The System check no longer marks `systemd-dev` (or `libc6-dev`) as needing a restart.** Only the packages themselves (systemd, the C library, the kernel, microcode, firmware) do.

## v0.44.0 — 2026-11-02

Moving a working server to bigger drives, from the project owner's review of 0.41.5.

### Added
- **`migrate.py`: the SSD or the HDD moved to a new drive while both are connected.**
  - `list` shows where each drive can move.
  - `move --drive data_ssd|media_hdd --to <UUID>`:
    1. Copies everything while the apps run, keeping owners, permissions, hard links, ACLs and extended attributes.
    2. Stops the apps, Docker, Samba and NekoServer's jobs, and copies what changed meanwhile.
    3. Compares every file on both drives by checksum. Any difference stops the move, with the apps back on the old drive.
    4. Switches: the new drive takes the old one's place in `/etc/fstab` (the old file is kept beside it) and in the settings, and setup runs again without questions or a system update.
  - The old drive is never changed. `back` goes back to it, and `resume` puts a move cut off by a power cut right.
  - App updates, the checks, the monthly check and app restarts wait while a move is at work.
- `rsync` is among the packages setup installs (the move uses it).

### Not tried for real
- The move was tested with stand-ins for the drives, Docker and setup, and the copy and checksum comparison on real folders. It was not done on real drives.

## v0.43.0 — 2026-11-02

The Updates page's NekoServer tab: NekoServer upgrades itself when you approve, as one coordinated operation.

### Added
- **NekoServer finds its own new releases.** The daily check looks on GitHub for releases on your channel (`maintenance.nekoserver_channel`): `"beta"` by default, while every release is a beta, or `"stable"`. It skips drafts and tags that follow neither channel's form, and on the stable channel anything marked a pre-release. A release found is shown, never installed by itself.
- **Upgrade NekoServer from the dashboard** (Updates page, NekoServer tab, with the PIN). A background service (`nekoserver-upgrade@<release>`, which runs `upgrade.py`) goes on if the page is closed:
  - It checks that nothing else is at work.
  - It downloads the release and checks it is that release.
  - It runs that release's setup with your saved settings, without questions, and never updates the system packages.
  - It then checks every step that was done before is done again, that the services run the new release, and that the dashboard answers with the new version.
  - If anything fails, it runs the previous release's setup again from its copy on the SSD.
  - A restart in the middle is put right at the next start (`nekoserver-upgrade-resume.service`).
- **App updates, the checks, the monthly check and app restarts wait** while an upgrade is at work or was cut off, so they never overlap.
- **`NEKOSERVER_KEEP_SYSTEM`**: `install.sh` and `host.py` leave the system packages alone when an upgrade runs setup. On Arch, a release that needs a new package stops and says to run `sudo bash install.sh` in a terminal, which updates the whole system first. Running setup in a terminal is unchanged.

### Not tried for real
- The upgrade was tested with stand-ins for the download and for setup, not end to end on a server: it can only be tried for real once a newer release than this one is published.

## v0.42.1 — 2026-11-02

Follow-ups to 0.42.0: SonarCloud's findings, and superseded and duplicated code taken out.

### Changed
- **The update run's code is split into its steps** (SonarCloud: too complex to follow, at 67 where 30 is allowed): the checks first, room on the drives, the running apps, the snapshot, the new files, the image clean-up. What it does, and in which order, is unchanged.
- **Major-update notices come only from the daily check.** The old way of reading them from the newest monthly snapshot is gone. The Health page no longer repeats the Updates page's box.
- **Duplicated code merged:** one check, in four places, of whether an unfinished run still needs a snapshot folder; one way to write the three night jobs' service files; no nested conditions in the Updates page.
- **Wording:** the next daily check, not "next month's run", looks again at a new Immich release it could not check. A run cut off by a power cut is "tried again at its next time": that covers the update night as well as the monthly check.

### Fixed
- **A cut-off update night is finished at the next start.** The resume service only looked at the monthly run's report when deciding whether there was anything to finish. It now looks at the update night's too.

## v0.42.0 — 2026-11-02

App updates move out of the monthly run: a daily check, weekly protected updates of one app at a time, and a monthly check of every backup copy. The project owner's design for the Updates page.

### Changed
- **App updates are weekly, each app on its own, after a snapshot of it.**
  - A daily check (`nekoserver-update-check`, while the apps run) finds and downloads new versions, and notes the day it first saw each.
  - A version waits `maintenance.settle_days` days (7 by default) before an update night installs it. The update night is Wednesday by default (`maintenance.update_day`), at `maintenance.time`, never on the 1st.
  - On that night each app with a settled version goes on its own: a snapshot of that app, checked against its checksums; the new version, whole stack at once; then its checks. If the app took its saved login before the update, it must take it after. A failure is undone from the snapshot: data, settings and the old images together, since Immich cannot downgrade a database.
  - One app's failed update does not hold back the others. Each app keeps the snapshots of its newest two updates (`backups/updates/` on the HDD).
- **The monthly run is now a check, not an update.** On the 1st it compares every backup copy with its checksum, takes a snapshot of every app, tests that it restores, and starts the apps again as they were. It no longer downloads or installs anything.
- **Major versions** (Immich, Nextcloud) and releases with an unknown layout still wait for your approval. The daily check now finds them.

### Added
- **An Updates page on the dashboard, with Apps, NekoServer and System tabs.**
  - **Apps** shows each app's version, the versions waiting and the day each installs, its last snapshot and how its last update ended. It has **Check for updates**, **Update now**, **Install at the next update night** (each with the PIN) and a link to each app's own release notes.
  - Both update buttons start a background service (`nekoserver-update-now@<app>`) that goes through the same steps as the update night. Closing the page stops nothing, and reopening it shows the progress.
  - **NekoServer** and **System** say what they will cover in later releases, and how to upgrade by hand until then.
- `account-setup.py signin APP`: checks, read-only, that an app takes its saved login (exit code 0, 1, or 3 when there is none).

### Not tried for real
- The update night, Update now and the daily check were tested with stand-ins, not on a real server. The lab can't download app images (Docker Hub and ghcr.io are blocked there).

## v0.41.8 — 2026-11-02

### Changed
- **The weekly USB copy's code is split into parts** (SonarCloud: one function was far too complex to follow, at 85 where 30 is allowed). Checking the drive, the copy of the photos, of Nextcloud and of the password list, and the mounting are now each a part of their own; what the copy does, and in which order, is unchanged.

## v0.41.7 — 2026-11-02

The project owner's second review of 0.41.5.

### Fixed
- **Nextcloud's weekly database copy and files agree.** The weekly USB copy made Nextcloud's database copy first and copied the files later, with Nextcloud running: a file renamed or deleted in between left a database copy naming a file the USB drive did not have, and the checksums could not tell. The copy now works in two passes like Immich's: the files first, with Nextcloud running, then Nextcloud paused (its web app and cron job; the database keeps running), the database copy made and the files that changed meanwhile copied, then Nextcloud started again, whatever happens. A note (`/etc/nekoserver-backups/nextcloud-resume.json`), the job's own stop step and the new `nekoserver-nextcloud-resume.service` at boot start it again after a stop or a power cut; the drive-return service runs it too. When the monthly update is under way, or another job holds the backups' lock for 30 minutes, that week's files are still copied and the backup says incomplete (no database copy).
- **The USB drive gets the app passwords from the first week on.** Its copy of the encrypted password list came only from a monthly snapshot, so for the weeks before the first monthly run the USB backup said it was done without one. Setup now makes an encrypted list of its own on the HDD after every run (`backups/password-lists/`, only when a password or the backup key changed; the newest 3 kept), and the weekly copy takes the newest list, setup's or a monthly snapshot's. Until the HDD has one, the USB backup says it is incomplete.
- **The monthly update's retry the next night survives a restart.** It was a one-off `systemd-run` timer, which a restart forgot while the report still promised the retry. It is now a timer file of its own (`nekoserver-maintenance-next-night.timer`), and the report also gives the time as `next_attempt`.

### Added
- **Release channels.** A tag `vX.Y.Z` is a stable release and `vX.Y.ZBeta` a beta (README.md, "Release channels"). A new GitHub job marks each release as its tag says (a beta as Pre-release, so GitHub's latest release is never a beta), and fails on a tag that is neither.

## v0.41.6 — 2026-11-02

Fixes for the project owner's review of 0.41.5.

### Fixed
- **Setup run again no longer updates your apps.** Choosing the backup app (or any app that needs the media apps) runs the media step again, and that downloaded a newer image for every app on a moving tag (`lscr.io/...:latest`, say) and started it: an app update outside the monthly update, so without its snapshot, restore test or rollback. Setup now downloads only the images not on this PC yet (an app set up for the first time); an app already there starts again on the image it has. Only the monthly update updates apps. (A new NekoServer release whose app templates name a different version still downloads that version when setup runs.)
- **A replacement drive keeps nothing of the drive it replaces.** RECOVERY.md says to take the old drive's `"uuid"` out of `my-config.json`; its Btrfs `"subvolume"` (`/@data`, say) stayed, so an ext4 replacement was refused and a new Btrfs one was looked for in a subvolume it may not have. Picking the new drive now clears the old drive's settings; a Btrfs drive's own subvolume is found when it is mounted.

## v0.41.5 — 2026-11-02

Fixes for the project owner's review of 0.41.4.

### Fixed
- **A restore stops if its folder's drive goes away or changes mid-copy.** The restore folder was checked once, then each file was written by its path again: with the drive unplugged or another one mounted there part-way, the rest of the files went to the empty folder on the system disk or onto the other drive, and the restore still counted them all as restored and verified. The restore folder is now opened once and every folder and file of the restore is made from that open folder (never on another filesystem); before each file the path is checked to still lead to it. If it doesn't, the restore stops, says after how many files, and writes nothing more; NOT-RESTORED.txt and handing the files over to your account are done only through that same folder. This covers photo and Nextcloud restores in every mode.
- **An interrupted Nextcloud recovery finishes at the next setup run.** After a new HDD, setup gives Nextcloud its files folder back and, once Nextcloud answers, makes each account's folder again. If setup stopped in between (Docker slow to answer, the terminal closed, a restart), the next run saw the folder's marker files, took it for one in use and never made the accounts' folders, so uploads stayed refused. Setup now writes a note on the SSD, naming the new HDD, before it gives the folder back, and removes it only once the accounts' folders exist and Nextcloud's file list was refreshed; the next run finishes the job. A note about another HDD is dropped.
- **Nextcloud's accounts that can't be listed are an error, not "no accounts".** A failed `occ user:list` (an error, an answer that is not a list of accounts, or no answer within 2 minutes) used to count as zero accounts, and setup said their folders were made "so uploads work again". It now stops with what went wrong and how to finish it, and the note above stays for the next run.
- STORAGE.md and ACCOUNT-SETUP.md now say that the weekly USB copy keeps the newest 3 encrypted password lists on the USB drive (they still open only with the backup password); they said the list never went there.

## v0.41.4 — 2026-11-02

The sixth round: RECOVERY.md's two drive-replacement rows followed word for word, the 0.41.3 update on a second family, and the application SSD mirrored.

**Tried for real** (WSL rig): on openSUSE Tumbleweed, RECOVERY.md's RAID row on the HDD mirror (`cat /proc/mdstat`, `mdadm --add`, the dashboard's Drives page showing the rebuild, then whole; the app backup ran on it) and its Btrfs row on a two-drive pool missing one (`btrfs replace`, the balance, the ordinary mount again, the dashboard healthy), then the 0.41.3 update (27 of 29 steps, the two left wait for the Tailscale sign-in). On Arch, the same update over a 0.41.2 server (27 of 29, feature check 47 of 47, the fault suite 30 of 30), then the HDD replaced by an empty one: setup refused with the gone drive named and the way out, the rerun rewrote fstab, made every Nextcloud account's folder and refreshed the file list, and the feature check was 47 of 47; the drive-return service run by hand under a lock held install.sh's way said setup was running and ended without an error. The application SSD made an mdadm RAID-1 mirror in place (the filesystem shrunk first, a second drive synced; Docker ran from the array), one drive failed and taken off the bus: writes landed, the storage guard restarted Docker, the drive-return service was fine, every backup and the monthly run passed, the dashboard said degraded with the critical alert; the drive replaced by the row (`mdadm /dev/md1 --add`), the dashboard showing the rebuild and then healthy; the SSD a plain drive again. The Python suite, the Rust suite (394) and clippy pass.

### Fixed
- **After a new HDD, Nextcloud takes uploads again.** Since 0.41.1 setup gives Nextcloud an empty files folder back on a replaced HDD, but Nextcloud's database still listed what the old drive held: it took each account's `files` folder for present, never made it again, and refused every upload ("Could not create path"), the monthly run's test file with it ("Nextcloud could not write a test file after 120 seconds, though Nextcloud answers", so no verified snapshot and no app updates until the folder was made by hand). Setup now makes the folder of every account Nextcloud names on the new drive and refreshes Nextcloud's file list, so the old drive's listing is gone and uploads work; the log says so.

- **The drive-return service leaves a drive that "returns" under a running setup to setup.** On a PC given a new HDD, setup's storage step mounts the drive and rewrites its fstab line; the drive-return service (woken by Docker's socket) took that for a drive plugged back in, started Docker and the gateway at once, and the gateway refused because its record still named the old drive (setup's gateway step brings it up to date a minute later): the service ended as failed and stayed so, though setup itself finished. It now says that setup is running and starts the apps itself, and ends without an error. Seen on the rig: Arch given the drives of the Tumbleweed server.

### Changed
- **RECOVERY.md's RAID row names the whole drive or its partition**, whichever the array's other drive is (`mdadm /dev/md0 --add /dev/sdX`, or `sdX1`), and says a restart mid-rebuild is fine: the rebuild goes on by itself. Tried: the WSL rig's kernel went down in the middle of the rebuild, and on the next start the array resumed it and finished, the dashboard showing it whole.

## v0.41.3 — 2026-11-02

The fifth round: a mirror (RAID-1) that lost a drive, tried for real. The backups keep going on the half of the mirror that is left, and a Btrfs pool missing a drive is opened on the drives left instead of staying unmounted.

**Tried for real** (WSL rig, openSUSE Tumbleweed with its 0.41.2 server on the shared drives): the HDD made an mdadm RAID-1 mirror in place (the array's superblock at the drive's end, the filesystem untouched, a second drive added and synced), then the update over it (27 of 29 steps, the two left wait for the Tailscale sign-in; feature check 47 of 47). With one member taken away mid-run: every backup ran as usual (the weekly USB copy, the nightly app and host copies, the Immich database copy, the monthly verified snapshot with the app updates), the drive policy and the drive-return service were fine, the dashboard's Drives page said degraded with the critical alert, the rebuilding alert came and went when the member was put back, and the array was healthy again. The same HDD as a Btrfs RAID-1 pool over two drives, chosen by setup: with one drive taken offline the ordinary mount refused, the drive-return service opened the pool degraded, Docker and the apps came up and the backups passed; the drive back, the ordinary mount again. The Python suite (1153 tests), the Rust suite (393) and clippy pass.

### Fixed
- **A Btrfs pool that lost a drive is opened on the drives left.** A Btrfs HDD or SSD mirrored over two drives refuses an ordinary mount once one of them is gone (only `degraded` opens it), so after a restart nothing was mounted there: Docker and every app stayed down and the backups said the drive was missing, although the other half of the mirror was fine. The drive-return service now opens such a pool on its remaining drives, says so in its log, and starts Docker and the backups as usual; the dashboard's Drives page shows the pool as degraded and the alert goes out. A rerun of setup on such a server mounts it the same way and says so. RECOVERY.md shows how to replace the drive (`btrfs replace`), after which a restart mounts the pool the ordinary way again. An mdadm mirror never needed this: Linux keeps the array running on one drive, and every backup, the drive policy and the start guard were tried on one.
- **A drive made a RAID-1 member in place no longer stops Docker as a "copy".** Mirroring the existing HDD without reformatting it (the array's superblock at the drive's end, `mdadm --metadata=1.0`) leaves the member showing the filesystem's UUID beside the array's until Linux looks at it again, and the start guard refused to start Docker with "Two drives look the same (one is probably a copy)". A drive under an array is the array's own now, never a copy of it.
- **The gateway step waits for a container that is still starting.** Run a minute after Docker started the apps again (a drive came back, or a step before it restarted Docker), setup's gateway step failed at once with "Selected containers must use the verified persistent mounts..." and named Immich, whose health check simply had not finished; every step after it was skipped. A container that is in place but still on its health check is now waited for (up to two minutes); one that is really wrong is still named at once.

## v0.41.2 — 2026-11-01

What the third round's drills left open: a monthly run that fails no longer costs a whole month, the password list has a copy off the SSD and HDD, two paths nobody runs any more are gone, and two smaller findings.

**Tried for real** (WSL rig, openSUSE Tumbleweed with its 0.41.1 server on the shared drives): the update over it (27 of 29 steps, the two left wait for the Tailscale sign-in; feature check 47 of 47), then the three fixes driven as a person would meet them: the weekly copy put the newest sealed password list on the USB drive (the four files the same bytes as the HDD's, each private, the newest ones kept) and said so; with every sealed list on the HDD set aside, the recovery menu's **App password list** said it looks on the USB drive, offered the drive's copy and restored the current list from it, and unmounted the drive afterwards; with the HDD filled, the monthly run failed on room, its report carried `retries` 1 and the time of the next try, the next night's timer existed, and the next run (space freed) passed and carried no retry note. Then the fault suite (30 of 30). The Python suite (1091 tests), the Rust suite (391) and clippy pass.

### Fixed
- **A monthly run that fails comes back the next night, not next month.** An app not ready in time, the HDD short of room, a damaged copy found: before, the run was left to the next month, so a passing trouble cost a month without a verified snapshot and without the app updates. Now it is tried again the next night at the maintenance time, three nights running, before it is left to the next month (the way a run postponed by setup already came back). The dashboard's "The update was undone" says when the next try is, and the result's reason ends with it ("night 1 of 3"). A run that stopped because the night ran out before the apps were stopped comes back the next night too. Only the hourly retry of an update cut off part-way was already there; it is unchanged.
- **The password list has a copy on the USB drive.** It lived only in the HDD's monthly snapshots (encrypted); with the SSD and the HDD both gone, the photos and Nextcloud files survived on the USB drive and the passwords did not. The weekly copy now puts the newest monthly snapshot's encrypted list on the USB drive with the key copy, certificate and manifest that open it (`passwords/<run>/`, the newest three kept, each file checked against the snapshot's checksums on the HDD and again on the drive; a damaged list on the HDD is said and not copied). The recovery menu's **App password list** finds them there when the HDD has none, and opens them with the backup password as before. A server whose monthly snapshots are not encrypted (no backup key) gets no copy: the list never goes to the USB drive in plain text.
- **A restore into a folder that fills up mid-copy says what is there.** The room is checked before the copy; when the drive fills up anyway (something else wrote to it), the restore stopped with the system's "No space left on device" and a path. It now says how many files were copied, that they stay as they are, and how to go on (free space or remove the folder, then run the restore again, or restore to another drive).
- **Nextcloud's health check no longer waits an hour on a files folder it cannot write.** When Nextcloud answered but the check's test file could not be written (the files folder not Nextcloud's own, as after a new HDD before setup gave it back), the monthly update took the failure for a database migration still running and waited the full hour before rolling back. An answer with a failed test file now ends the wait after two minutes and says what to look at (`sudo bash install.sh`, or Nextcloud's log).

### Removed
- **The recovery menu's review of full monthly snapshots on the USB drive from before v0.21.1**, and the weekly copy's listing of them. Nobody runs those releases; an old drive that still holds a `backups/monthly` folder is looked through and cleared by hand (MONTHLY-MAINTENANCE.md says so).
- **The host step's handling of 0.28.0's Tailscale repository definition** (unmarked, with its key under `/usr/share/keyrings`). Only a definition that carries setup's marker is NekoServer's now; an unmarked one is someone else's and left alone, as any other.

## v0.41.1 — 2026-11-01

The second QA round of 0.41.0 (the three families the first round had not installed end to end: Fedora, Arch, AlmaLinux; the upgrade from 0.40.3; uninstall and reinstall), fixes, QA again.

**Tried for real** (WSL rig, the shared set of small virtual drives): Fedora 44 that had run 0.39.7, given the replaced drives: the fresh driven install (27 of 29 steps; the two left wait for the Tailscale sign-in), the feature check (45 of 45), the RAID drill (8 of 8), the fault suite (30 of 30) and the home gateway after a replaced SSD (the drill that found this release's bug; 11 of 11), then the update 0.41.0 → 0.41.1 on top (27 of 29, 45 of 45). Arch: the uninstaller with every choice, a fresh 0.40.3 install on the emptied drives (27 of 29, 46 of 47: 0.40.3's own minimum-size drive refusal, fixed in 0.41.0), the upgrade to 0.41.1 over it (27 of 29, 47 of 47), the fault suite (30 of 30) and the gateway drill (11 of 11). AlmaLinux 10.2 that had run 0.39.7, given the replaced drives: the fresh install (27 of 29), the feature check (45 of 45), the RAID drill (8 of 8), the fault suite (30 of 30), the gateway drill (11 of 11). The Python suite (1146 tests), the Rust suite (387) and clippy pass on the laid-out code; the dashboard's JavaScript tests on Fedora (where node is). Three things Alma showed were the rig's, not the release's, and are written down for the rig: a second distro started beside the one installing holds the shared SSD's Docker store and leaves its firewall rules in the network namespace all WSL distros share (new container networks then had no route: the restore test and the gateway's container check failed until the foreign rules were dropped); a round resumed outside the night window makes the monthly job refuse, as designed; a fault test interrupted while the HDD was full leaves its fill file. Then a third round on openSUSE Tumbleweed, with its own 0.41.0 server given the drives from the AlmaLinux round (the OS-reinstall family of cases: another server's SSD and HDD, this PC's own settings): the update to 0.41.1 (27 of 29, 47 of 47 once the Nextcloud administrator was taken back), the recovery menu driven end to end for the first time (photos from the USB drive and from the HDD, Nextcloud files, the password list, the nightly app and Steam/Samba settings: every restore checked against the live files by checksum, 3 sample photos among them), the HDD replaced by an empty one (setup's refusal and way out, the new drive asked for, fstab rewritten, backups and the feature check on it, Nextcloud back with an empty files folder, the Nextcloud files restored from the USB drive's last list with files, the photos restored from the USB drive) and the fault suite on the new HDD. The four fixes above for a new HDD came out of that drill; with every fix in, the update over the new HDD once more (27 of 29, 47 of 47) and the fault suite on it (30 of 30).

### Fixed
- **A PC that ran an earlier release, with a new SSD, no longer stops at the home gateway with a `sudo rm` to type.** Setup keeps a record of the gateway files it wrote so it never overwrites a file of someone else's; before 0.41.0 that record lived only on the SSD, so after the SSD was replaced (or Linux reinstalled) setup found its own earlier unit `nekoserver-gateway-lan.service` "not as it would write it, with no record" and refused. A file under NekoServer's own name (its unit, anything in a `nekoserver-*` folder) is nobody else's: it is now set aside (a copy beside it, `name.before-<time>`, said in the log) and written anew. A file outside NekoServer's name is still refused. The uninstaller removes the kept copies with the units. Seen on the rig: Fedora 44 that had run 0.39.7, given the shared SSD.
- **The gateway's certificates on an SSD moved to a reinstalled PC are adopted even when their old owner number now belongs to some other account.** The record on the SSD says NekoServer gave them that number (the old PC's caddy); whether the number is in use here (Fedora: "unbound") says nothing about the files. Before, setup asked for `chown -R caddy:caddy` by hand.
- **Settings from an earlier server, given this SSD, no longer stop the Nextcloud step.** Since 0.41.0 settings made anew after a Linux reinstall (naming the default administrator, "admin") take the installed Nextcloud's administrator back from the account store on the SSD. Settings that named another administrator setup had made up itself (a `neko_…` name from an earlier server of yours, say a new SSD set up before the old one was put back) were refused as "changed since it was installed (its image, trusted hosts or public address)", none of which had changed. A made-up name is never a person's choice, so it is taken back the same way; a name a person chose is still refused, and the refusal now names what differs (the administrator's name among them) and says that name cannot change after the install. Seen on the rig: openSUSE Tumbleweed with its own earlier settings, given the drives from the AlmaLinux round.
- **A new HDD no longer leaves Nextcloud answering 503 and setup waiting a quarter of an hour.** After the HDD was replaced (RECOVERY.md's way), Nextcloud's files folder on the new drive was made by setup as root's: Nextcloud (www-data) could not write there, answered "Service Unavailable", setup took that for an install still running and gave up after 15 minutes, and the gateway, accounts and maintenance steps waited behind it. A Nextcloud already set up whose files folder is empty now gets the folder back as its own, with the marker files it checks for, and setup says how to get the files back (the recovery menu, Nextcloud files, from the USB drive, then upload them again). RECOVERY.md says so in the "SSD or HDD broke" row.
- **A restore from the USB drive that is cut off (a terminal closed, a `kill`) unmounts the drive again, like Ctrl+C.** Before, the recovery menu left the USB drive mounted read-only, and every weekly copy after that failed with "mount exited with 32" (or, on another Linux, could not write). The weekly copy now also says in words when it finds the drive mounted read-only, and how to unmount it.
- **After a new HDD, the weekly USB copy no longer refuses week after week.** The HDD archive made anew holds a file Immich rewrites (its `.immich` marker files, say) under its plain name with the current content, while the USB drive keeps the first content it ever saw under that name and the later ones as dated versions beside it. The weekly copy compared the two, found "files differ between the HDD and the USB drive" and "verified files missing", and stopped with "Backup copies failed their checksum check" (the monthly job with it) until "Repair damaged backup copies" was run, which had nothing to repair. Two intact histories are now told apart from damage: a USB record from before this archive began is the USB drive's own (counted as "on the USB drive only", never as missing), and the archive's current content is added to the USB drive as a dated version, noted as the newest, so a restore has it too.
- **The recovery menu points past a backup that lists no files.** After a new HDD the weekly copy's newest list names no Nextcloud files (the folder was empty then), so "As of the last backup" restored nothing. When the newest list is empty and an earlier one is not, the menu says so and recommends the last backup that lists files.
- **A service whose drive record is older than a replaced drive says what to do.** The backups, the monthly job and the gateway each keep their own record of the drives; after a drive is replaced, a step that stops before theirs leaves them refusing with "should be the HDD (the old UUID); found …". The refusal now adds: if the drive was replaced, run setup so every service learns the new one.
- **The phone notification for a Btrfs pool reads correctly** ("The Btrfs pool (…) counts drive errors", not "The Btrfs drives (…) counts").

### Changed
- **The code is laid out legibly.** Much of the installer was written as one-line chains (`if x:raise …`, several statements per line, 200-column expressions), and the dashboard's and setup window's JavaScript, CSS and HTML and the shell scripts the same way (lines of up to 760 columns). Every `.py` file is now formatted by `ruff format` (`nekoserver/ruff.toml`: 120 columns, quotes kept), the web files by Prettier (`.prettierrc.json`) and `install.sh`/`uninstall.sh` by shfmt, with no change in what the code does (the formatters keep the program the same; the whole suite, the installs and the fault suite on the rig say so). Long message strings and regular expressions are left on one line: splitting those by hand could change them. The CI checks the layout, so a file put back the old way fails there; the step says the command that puts it right. Eight unit tests pinned to the old spacing, the file list or this PC's own maintenance journal were corrected.
- **SonarCloud's reading of the laid-out code, acted on** (the layout touched most lines, so its 70 remarks on code from earlier releases came up as new). Security: the certificate export (`gateway_cert.py`) checks its destination (a new `.crt`/`.pem`/`.cer` file in an ordinary folder, never under the system's own) and reads the SSD path as a checked mount path; the source import reads its two mounts the same way; the account setup's Docker calls refuse an argument with a control character; the CI installs Prettier without running package scripts, fetches shfmt over HTTPS only and keeps it in the runner's own temporary folder; the private network ranges are named once (`network_access.PRIVATE_NETWORKS`, `TAILNET`). Legibility: twenty nested `a if x else b if y else c` expressions became `if`/`elif` or a lookup, the guided setup's `checkpoint` is four short functions, repeated literals are constants (`.incomplete`, `--config `, `seerr:provider:`, `/data`, GNOME's settings program, `.config`), `[0-9]` is `\d`, the dashboard's service worker uses `async` functions instead of nested promise chains, and the `[hidden]` rule outranks the display rules by specificity instead of `!important`. The hardcoded RFC 1918 and Tailscale ranges remain (they are what the checks are for).
- **Code nothing used is gone, and one wrapper written twice is written once.** A hard-link publish helper (`neko_common.publish_no_replace`, superseded by the runtime's own) and the uninstaller's `read_settings` had no caller; the media and photos steps' identical "apply with the drives checked and the lock held" wrapper is `recovery_tools.guarded`; the Immich container bindings the acceptance and the snapshot checks both name are defined once.

## v0.41.0 — 2026-10-31

A QA round run as a company would: beta testers and IT on the WSL rig (fresh installs, the RAID drill, the fault suite), fixes, then QA again. Plus RAID and Btrfs pool health.

**Tried for real** (WSL rig, one shared set of small virtual drives: 40 GB SSD, 56 GB HDD, 19 GB USB): openSUSE Tumbleweed and Ubuntu 24.04, each a fresh driven install on the shared drives (27 of 29 steps; the two left wait for the Tailscale sign-in), the feature check (47 of 47 and 46 of 46), the RAID drill (a loop-device RAID1: healthy, a drive failed, rebuilt, read errors counted, stopped; 8 of 8), the fault suite (power cuts in every phase of the monthly job and the backups, app crash, Docker restart, USB, HDD and SSD unplugged, HDD full; 30 of 30 on both) and the home gateway after a replaced SSD (3 of 3). The Python suite passes on all five rig distros (Tumbleweed, Ubuntu, Fedora 44, Arch, AlmaLinux 10); the Rust suite and clippy on Tumbleweed. Not tried on real hardware: Btrfs pool device counters (unit-tested only), a real mdadm array on physical disks.

### Fixed
- **A replaced SSD or HDD no longer stops setup at /etc/fstab.** After a drive broke and a new one was put in (RECOVERY.md's way), setup refused the fstab line it had itself written for the old drive as "a line NekoServer did not write". A line of NekoServer's own for the same folder whose drive is not connected any more is now rewritten for the new drive, and setup says so; a line for a drive that is still connected, or one someone else wrote, stops setup as before. Found by the test rig's first-time installation after its drives were replaced.

- **A drive of exactly the minimum size is refused by the drive question, not a step later.** The drive space step wants the minimum free (20 GB on the SSD, 50 GB on the HDD), and a drive of that size in all never has it once formatted (ext4 keeps about 5 % for itself). The question now allows for that, so it never accepts a drive that the space check then refuses. Found by the rig's shared test drives, made exactly as big as the minimums.

- **A replaced SSD no longer makes setup refuse the gateway's own files.** The home gateway step keeps a record of the files it wrote (so it never overwrites a file someone else put there); that record lived only on the SSD, and after the SSD was replaced the step refused its own files on the system disk ("Unmanaged or modified gateway file preserved"). A copy of the record now stays on the system disk beside the files. Found on the test rig's fresh install on new drives.

- **The monthly update runs on a small SSD or HDD.** Setup accepts an SSD with 20 GB free (and an HDD with 50 GB), but the monthly job kept a 20 GB reserve (`maintenance.minimum_free_gb`) on top of the room its snapshot and the new app images need, so on such a drive it stopped every month with "Not enough space". The reserve is now at most a fifth of the drive; the message says when that is what it used. Found on the test rig's 33 GB SSD.

- **A monthly job cut off a few times no longer blocks every later one.** Each cut-off run (a power cut, a restart) leaves an unfinished snapshot of nearly full size on the HDD, which retention kept until newer complete runs replaced it; on a full HDD no run could complete, so they stayed for good and the job stopped every month with "Not enough space" (seen on the test rig after the fault suite's three cut-offs). When the HDD lacks room, unfinished snapshots are now removed first, oldest first, until the run fits; a complete snapshot is never removed for room.

- **Linux reinstalled with the SSD kept: Nextcloud is recognised again.** When the settings are made anew (the wizard asked for the drives again) Nextcloud's step compared the default administrator name with the one it was installed with and refused ("settings changed since it was installed"). The name is now taken back from the account store on the SSD, and setup says so. Found on the test rig's Ubuntu with the shared SSD of another install.
- **The gateway's refusal of a file it did not write says which files and what to do.** Instead of "Unmanaged or modified gateway file preserved", the message names the files, and the way out when they are an earlier install's (Linux reinstalled, or the SSD replaced by a release before 0.41.0, which kept no record on the system disk).

### Added
- **RAID arrays and Btrfs pools are watched, with the error counters that show a drive going bad early.** The dashboard's Drives page shows every Linux software RAID array (mdadm): each of its drives, a lost drive, a rebuild with its progress, and each drive's corrected-read-error count; each member's own SMART health is read too, and a member whose SMART fails marks the array as failing so the drive is replaced before it takes the array down. For a Btrfs SSD or HDD (a pool or a single drive) the per-drive read, write and corruption counters (`btrfs device stats`) and missing devices are shown. A lost drive, a rebuild, corruption, mismatching copies or an erring drive raise alerts on the page and the phone, with a "RECOVERED" message once the array is whole again. Setup refuses to put a new server on an array that has already lost a drive and says how to rebuild it first; a server already set up keeps running and warns instead (STORAGE.md, RECOVERY.md).

## v0.40.3 — 2026-10-31

Fixes for the project owner's review of 0.40.2.

### Fixed
- **"Repair damaged backup copies" never writes underneath a missing HDD.** With the HDD unplugged (or another drive in its folder), the repair copied the good USB copy into the empty folder on the system disk, said "repaired the HDD copy" and cleared the warning. Each drive the repair uses is now checked first (UUID, filesystem and Btrfs subvolume); a missing or wrong drive is left out, said as "NOT repaired" with the reason, and its warning stays. Every copy is written through the drive's own open folder, so a drive unplugged or swapped during the repair gets nothing more, and nothing lands on the system disk.
- **A copy found missing during a restore can be repaired right away.** The restore listed it in NOT-RESTORED.txt but did not pass it to the repair option, which then said there was nothing to repair. It is now recorded for repair, with the saved copy and its checksum, also when you stop the restore; copies you accepted as lost stay apart.
- **The uninstaller removes no container before its final checks.** It removed the apps' containers before taking the jobs' lock; now every destructive step comes after the checks under the lock, so a running job stops the uninstall with nothing removed.
- **The uninstaller holds the setup locks even when their files were missing**, so a setup started meanwhile waits instead of running alongside it.
- **A Btrfs pool's size is the pool's, not its first drive's.** A pool of a 32 GB and a 4 TB drive was accepted or refused depending on the order of its drives. A mounted pool now counts what the pool reports; one not yet mounted counts by its data profile (a RAID1 holds what its smallest mirror holds), or only its smallest drive when the profile can't be read.
- A test that gives files to other user IDs is skipped where the system refuses those IDs.

### Not in this release
- RAID and pool health monitoring with error counters is part-way built and comes in a later release.

## v0.40.2 — 2026-10-26

A company-style release test of 0.40.1: an IT team installed it for real on a clean Ubuntu 24.04 machine with systemd and test drives, QA tested every 0.40.1 change, and three customers used it (a first-time installer, a teenager on the phone dashboard, a photographer restoring after a lost HDD). IT fixed everything they found; QA then verified every fix (three rounds) before release.

### Fixed: backups and restores
- **Immich starts again after its weekly pause even when the HDD dropped out**, and when a missing drive comes back. It checks the SSD's Btrfs subvolume too, so it never starts Immich on another tree of the same drive.
- **Backups wait for setup on a Btrfs SSD too** (postponed, not failed).
- **The monthly restore test can't reach this PC's own services** (its network blocks the host as well as the internet).
- **Restored photos and Nextcloud files belong to you**, so you can open and upload them; restores get a folder of their own each time.
- **Damage a restore finds goes to "Repair damaged backup copies"**, the damaged copy is kept beside the restore, and copies you accepted as lost are named instead of asked about every time. The way to fix a damaged copy comes first in the message, so it's never cut off; cut messages end at a whole sentence or word.
- Drive return gives the real reason when something fails, and no longer reports services that aren't installed; each settings backup writes a line to the journal; the recovery menu shows local times, "0. Quit" and "1 file".

### Fixed: dashboard
- **Wrong-PIN messages appear inside the PIN box**, with the tries left and, when locked out, how long to wait and until when.
- **With a drive missing, backups show "Can't run now" / "Drive missing"**, never "All OK" or "Checksums match", and there is one alert naming the apps it stopped.
- **An undone monthly update says your apps are back on their previous version and work**, as a warning.
- Times in your own time zone; long messages cut at a sentence with "Show more"; "1 file"; apps setup never got to show "Not set up yet" (no Open link or restart menu); the Steam card only once the TV is set up; the filter chips fit a phone; the Fans page states the real heat rule.

### Fixed: setup
- **A download from Docker's or Tailscale's site is tried three times**; then setup names the site, the likely causes (a proxy first) and what to do, and the setup window opens to show it ("Stopped").
- **The setup window can be opened again** from the same account.
- **Drive sizes are stated in the question and checked before anything is mounted or saved**; a too-small drive is refused and you pick again. The drive list shows each drive's size, name and model.
- **The finishing screen and the log say in plain words what needs you and what waits for it**; waiting steps are no longer marked failed, and the step counts agree; the finishing screen stays in the window.
- Plain messages for a loop device, no home-network address and the app-login question; "Desktop: no" without a desktop; a 10-second pause when setup runs as root without your account; the READMEs give drive sizes, how to get git, the real step order and when the window appears.

### Fixed: docs and passwords
- **`account-setup.py show APP`** shows one app's login on the PC's screen with a QR code and clears it; the phone guide uses it instead of reading a root-only file.
- GUIDED-SETUP, RECOVERY ("Which situation are you in?") and DASHBOARD put the user first, with the technical detail under "For administrators". The recovery tools say what went wrong and what to do next.

### Fixed: drives and the uninstaller
- **An LVM snapshot is not taken for a copied drive** (a real copy still is). A hard drive that refuses the standby timer is left to its own settings instead of failing at every start.
- **The uninstaller:** never tells you to delete a swapped drive's folders by hand; says "size unknown without sudo"; removes setup's records on the system disk and says your fstab backup stays; removes nested Btrfs subvolumes with their folders.
- Nextcloud two-factor enforced only for other groups no longer lets a wrong saved admin password pass.
- The drive-return, HDD power and host snapshot services run with systemd sandboxing.

### Not in this release
- RAID and pool health monitoring (a degraded mdadm array or Btrfs pool is not yet shown on the dashboard) — planned next.
- Not tried on real hardware: LVM snapshots, LUKS, mdadm, and anything that needs the apps running.

## v0.40.1 — 2026-10-26

A full independent review of 0.40.0 (installing and the host, drives and recovery, the apps, backups and the monthly update, the dashboard), plus the findings of the project owner's own review, each checked against the code and fixed with a regression test.

### Fixed: backups and restores
- **The weekly Immich backup is one consistent point in time.** It copied the photos first (leaving out the ones changed in the last 10 minutes) and then copied the database while Immich kept running, so the database copy could name photos the backup never got. Now the photos are copied, then Immich's server and machine-learning containers are paused (its database keeps running), the last photos are copied whatever their age, the database is copied, and Immich starts again. Before anything stops, a note of what to start again is written, so a failure, a cut-off job or a power cut always starts Immich again (when the job ends, at the next start, or at the next run). The job counts as done only when both copies are verified. Immich is paused for a minute or two each week; one that was not running is left stopped.
- **One damaged copy that can't be repaired no longer stops every monthly update.** When no copy matches its checksum any more (an old version gone bad, a file deleted since), the repair menu can now accept that this saved copy is lost: it is moved to `neko-damaged`, its checksum is retired with the reason, and the monthly snapshot and updates go on. Until you decide, the monthly check says exactly how, and no longer claims "the other copy is kept" where there is none.
- **Editing a file whose first saved copy is damaged still backs up the edit**, and damage in the photo copy no longer skips the week's Immich database copy.
- **"As of the last backup" never quietly means an older backup.** Each copy notes when it starts and marks the run complete only once its files, checksums and list of files are saved. If a run was cut off or its list could not be written, the run shows as incomplete and the recovery menu says the newest backup did not finish, recommends "Everything ever kept", and labels the older list with its date.
- **Restores never land on the system disk.** With the HDD missing, the recovery menu wrote a restore into the empty `restored` folder on the disk Linux runs from. It now restores there only when the right HDD is mounted, and otherwise asks for a folder on another drive.
- **A file that became a folder (or back) in the Immich library no longer stops the photo archive.** It is kept aside in `neko-replaced`, as the Nextcloud copy does.
- **The weekly USB copy and the monthly update can no longer overlap**, also when the monthly run starts while the weekly copy waits for the USB drive.
- **The monthly update's restore test is isolated**: restored apps run on an internal Docker network with no port published, so they can't reach the home network or the internet. The network also gets no address on this PC, so they can't reach this PC either (an internal network alone still let them reach its services that listen on every address, such as Samba or SSH).
- **Backups and the monthly update wait for setup instead of failing.** A setup left at a question overnight made them fail after their 3-hour wait; now they are postponed ("setup is running"), and the monthly update tries again the next night.
- **Long database updates are not rolled back.** The monthly update now waits up to an hour while Immich, Nextcloud, Jellyfin or an Arr app is still updating its database.
- Restore lists are no longer written twice by the monthly check (the history covers what RECOVERY.md says), and half-written copies left by a cut-off run are cleaned up.

### Fixed: drives
- **Btrfs pools over several drives can be set up.** Setup compared the mounted drive with the one Linux names for the pool's UUID, which can be another drive of the same pool, and then refused it as "Wrong filesystem" on every run. It now compares the filesystem's UUID, type and subvolume.
- **An encrypted drive already in your settings** (after reinstalling Linux, say) must also be unlocked at every start (listed in `/etc/crypttab` without `noauto`), as a newly picked one must; setup says which one to add.
- **The HDD power service works on encrypted (LUKS) and LVM hard drives**, which keep their own power settings. It failed at every start before.
- **A copy of the SSD or HDD left connected is caught**: Docker and setup stop with "Two drives look the same (one is probably a copy); unplug the copy", instead of perhaps using the copy.
- Every drive of a Btrfs system pool counts as the system disk (never offered as the SSD, HDD or USB drive), every drive of a Btrfs HDD pool gets the standby timer, and setup without sudo no longer calls a pool "cloned drives".

### Fixed: installing and updating
- **Debian 12 can be updated again.** Every run after the first replaced Debian's newer Rust (rustc-web) with the old rustc 1.63, and the runtime build then failed every time.
- **The runtime build downloads first, with its retries, then works offline**, and says so when crates.io doesn't answer (it blamed "cleaning" before).
- **Setting up again after an older uninstaller no longer runs every backup at once.**
- **openSUSE: one package source that doesn't answer (a Packman mirror, say) no longer stops setup**; setup names it and goes on.
- **Debian without sudo:** install.sh says how to install sudo or run as root with your account named, and setup no longer assumes user ID 1000.
- The READMEs explain how to update a clone made before 0.40.0.

### Fixed: uninstalling
- **The uninstaller checks each drive again right before deleting anything on it**, and deletes only through the drive it checked: a different drive mounted in its folder, before or during the uninstall, loses nothing. The SSD and HDD are checked with their Btrfs subvolume too.
- **It never runs alongside NekoServer's jobs.** It stops if a monthly update or an interrupted backup is unfinished or starts while you confirm, never stops a running update, and holds the jobs' lock while files are deleted. Lock files in `/run` are no longer deleted.
- **Samba must really have stopped** before Samba accounts, shares or files are removed; otherwise it stops and turns everything back on as it was.
- NekoServer's socket units are removed too.

### Fixed: dashboard
- **"Restart app" works again.** Since 0.39.6 it always reported a failure after 4 minutes (and held the backups' lock meanwhile), because the control service could not see the app answer. OpenRGB now runs alone in a private network, reached through a socket only root can open (systemd's socket proxy); the control service is back on the computer's own network. Upgrades take effect without a restart, and setup and the feature check confirm OpenRGB is out of other programs' reach.
- **Wrong PINs lock out only the device that typed them**, also when several devices share one Tailscale account, and programs on the server can't use up the tries the devices share.
- **The setup window can only be opened by the account running setup (or root)**, even when another account sees its address first.

### Fixed: apps
- **A graphics chip that decodes but can't encode video** no longer leaves setup "needs setup" for ever (or suggests switching Immich to hardware conversion).
- **Nextcloud with two-factor sign-in** no longer fails the account check on every run (or holds up hardware video).
- **Imports:** a file whose name isn't UTF-8 no longer stops a whole import; `smb3` shares and shares that mount on first use are recognised; copying from FAT32/exFAT drives and some SMB shares no longer fails part-way with "changed".
- Existing app logins with a dot, a space or a leading digit (or Immich's `admin@localhost`) can be entered; Seerr kept without Sonarr and Radarr no longer leaves connecting the apps unfinished; removing Prowlarr or Jellyfin says which connections to remove by hand.

### Upgrade notes
- `git pull` in `nekoserver` (a clone made before 0.40.0 must be cloned again), then `sudo bash install.sh`. With lighting on, setup sets up the new OpenRGB socket and checks it; no restart of the computer is needed.

## v0.40.0 — 2026-10-26

Bug fixes only. A review of the code that changed since 0.39.2, and every supported Linux family installed for real.

### Tried for real
- **Every family, on this release:** an update from 0.39.1 on openSUSE Tumbleweed and Ubuntu 24.04, an upgrade from 0.35.1 on Fedora 44 (four releases in one step), and the update or a fresh installation on AlmaLinux 10, Arch and openSUSE Leap 16. On each: setup finished every step it can do there (26 of 28: the Tailscale sign-in waits for a person, and the TV and desktop steps need a screen), the feature check passed every check (45 to 47), with the monthly update run for real (checksum check, snapshot, restore test of every app, update), and the fault suite passed 30 of 30 (the monthly update cut off at three points, a backup cut off, the HDD and the USB drive unplugged, an app crash, a full HDD, a Docker restart).
- The unit tests passed on all of them (939 Python tests on Python 3.12 to 3.14, 332 Rust tests).

### Fixed
- **"As of the last backup" restores the newest list, also after the clock was set back.** Each weekly copy's list of the files you had is named by the time it was made, and the restore takes the newest name. A clock that went back (a flat clock battery corrected later, a virtual machine catching up) gave the new list an older name than last week's, so the restore would have used last week's files. A new list now always takes a name after the newest one there. Found by the unit tests on the test rig, where WSL's clock stepped back two seconds.
- **A copy of a Btrfs drive is no longer taken for a pool.** Since 0.39.5 setup accepts a Btrfs pool over several drives (one filesystem UUID, a device on each drive). A drive copied with `dd` or a disk cloner has the same UUID too, and was offered as such a pool; mounted by UUID, the kernel could then write to either drive. Each device of a real pool has its own device UUID (`UUID_SUB`), so setup now checks that, and two drives with the same one stop setup as cloned drives, as before 0.39.5. The system's own drives are never checked (they are never offered).
- **Only the setup window itself can claim it.** The window's address works once: the first page load gets the session, and everything after needs it. A request of another kind (a POST) sent to the address first claimed it too; now only loading the page does.
- **The unit tests no longer depend on this PC's own NekoServer.** One test read the real `/etc/docker/daemon.json`, and failed on a PC running NekoServer whose SSD was mounted; a runtime test of the dashboard's app restart read the PC's own unfinished-job records, and failed on one with a backup left to finish.
- **The unit tests no longer stop at a question when run from a terminal.** One test let setup ask about the backup counts of releases before 0.30.0, and waited for an answer for ever; it now runs as without a keyboard, as in CI.
- **Setting up again after the uninstaller no longer runs every backup at once.** The uninstaller left systemd's record of when each NekoServer timer last ran. A later setup on that PC switched the timers on again, systemd counted every night since as a missed run, and the nightly app snapshot, the settings snapshot and the weekly USB copy all started right away: the apps stopped for the snapshot just as setup said it was done. The uninstaller now removes those records with the timers. Found by a fresh installation on AlmaLinux 10 after the uninstaller.

### Upgrade notes
- `git pull` in `nekoserver`, then `sudo bash install.sh` there (the runtime is built again for this release).
- **The repository's history was cleaned**: old built runtimes and large recordings were taken out, so a clone is about a fifth of the size. A clone made before this cannot simply `git pull`. Clone again, then copy your `my-config.json` into the new `nekoserver` folder.

## v0.39.7 — 2026-10-25

### Fixed: backups
- **Restoring an earlier date can no longer return newer content.** When a Nextcloud file became a folder, the weekly copy moved the file's saved copy into `neko-replaced`, but the list of files from that earlier date still pointed at the old place. That date's restore then called the file missing, and if a new file later took the same name, it restored the new file's content and said its checksum matched. Each list now keeps the checksum of every file's content, and a restore goes by that checksum: it finds the saved copy wherever it was moved, and names a file as not restored rather than hand out other content. Lists made by 0.39.6 have no checksums; from those, a file that changed between file and folder later is left out (with a note), and "Everything ever kept" still has every saved copy.

## v0.39.6 — 2026-10-25

The improvements left out of 0.39.5, plus a fresh review of the drive checks, each with a regression test.

### New: restore only the files you had
- **Restoring photos or Nextcloud files can leave out what you deleted or renamed.** Each weekly copy now writes down which files you had at that moment. The recovery menu asks **Which files?**: as of the last backup (recommended), as of an earlier backup you pick, or everything ever kept. A backup made before 0.39.6 has no list yet; then it restores everything, as before (RECOVERY.md).
- **Nextcloud's database is copied every week.** The weekly USB backup now also saves Nextcloud's database (users, shares, calendars, contacts) on the HDD and the USB drive, the newest 4 in each place. Without a USB backup, only the monthly snapshot has it (STORAGE.md).

### Fixed: drives
- **A working Btrfs drive is no longer unmounted at every start.** The start-up check took a mounted Btrfs SSD or HDD for an unplugged one, unmounted it, mounted it again and restarted Docker.
- **Encrypted drives Linux won't unlock by itself are named.** Setup now refuses a drive that `/etc/crypttab` marks `noauto`, or an LVM volume or RAID array on an encrypted drive that is not unlocked at start, and says which one to add. Otherwise the apps would stay stopped after a restart.

### Fixed: apps
- **Taking an app out cleans up after it.** Removing Sonarr, Radarr, Lidarr or qBittorrent from `media.services` also removes the connections setup made to it in Prowlarr, the other apps and Seerr. Connections you made or changed yourself stay.
- **A new qBittorrent password reaches Sonarr, Radarr and Lidarr.** A password changed with `account-setup.py` is saved in their download clients too, and each setup run checks that they can still sign in.
- **qBittorrent's manual mode is kept when Lidarr is not used.** Automatic mode is now set only when Lidarr is selected (music needs it), and setup says when it switches it back on.
- **Imports can't be redirected while copying.** A file or folder swapped for a link during an import can no longer make it read outside the source or write outside the library. An imported copy is also never more open than its original: other accounts on the server can read it only when they could read the original.

### Fixed: dashboard
- **Wrong PINs lock out only the device that typed them.** One phone typing wrong PINs no longer locks out other devices or the server itself. Many devices guessing together are still slowed down. If you still use a 4-digit PIN from before 0.28.7, set a 6-digit one (`sudo bash install.sh`).
- **Only the control service can reach the lighting service (OpenRGB).** Before, any program on the server could change the lighting without the PIN. Network lighting devices (smart bulbs, light strips on the network) are not reachable from it any more.
- **The fixed fan speed slider starts at "Never slower than".** It showed speeds the fan would never really run at.
- The README says that apps can be restarted or closed from the dashboard (with the PIN), and the "busy" answer (E47) uses the standard reason "Conflict".

### Fixed: monthly update
- **Old app images are always cleaned up.** Also with `keep_snapshots` 1, after a rolled-back update, and after a run that stopped once it had downloaded updates. Each run's `retention.json` lists the images it removed.

### Fixed: uninstalling
- **Samba is switched off again when NekoServer switched it on.** It stays on when it was on before NekoServer, or when your own `smb.conf` uses it.
- **Nothing left behind goes unsaid.** The uninstaller names every file and step it could not remove or switch off, lists them at the end, and no longer says "Done." when something is left.
- **Run from a fresh download, it finds your drives** from setup's records in `/etc`, and says which settings it used.
- **Your own journal size limits are kept.** The server OS step keeps stricter limits you set yourself and says when it replaces a looser one.

### Upgrade notes
- Run `sudo bash install.sh` once after `git pull`, as usual. The "as of" restore works from the first weekly copy after the upgrade.

## v0.39.5 — 2026-10-25

A review round of the parts everyone meets first (installing and setting up, setting up the apps, the monthly update), then a strict review for edge cases, races and system failures, and a full independent review of the whole project, each finding checked against the code and fixed with a regression test.

### Fixed: setting up the apps
- **Lidarr can import music downloads.** qBittorrent puts a download in its category's folder only in its automatic mode, and starts new torrents in manual mode unless told otherwise, so an album landed on the HDD, where Lidarr (which sees only the SSD) could never find it. Setup now switches new torrents to automatic mode. Torrents you already have keep their mode.
- **Choosing an indexer in the terminal works.** Prowlarr refused every indexer chosen there (its catalogue leaves the indexer without a profile), so each one ended at "do it in the Prowlarr page". It now goes into Prowlarr's own profile, switched on.
- **Hardware video you switched off stays off.** Switching it off in Jellyfin or Immich was undone by the next `sudo bash install.sh`. **Intel graphics older than about 2014** (before Broadwell) use VA-API instead of Quick Sync, which they can't do on Linux: a one-second Quick Sync test encode decides, and a Quick Sync setting an earlier NekoServer made on such a chip is replaced.
- **Imported TV shows show up as shows.** Each imported folder went into a folder of its own inside the library, which Jellyfin read as one show (with the real shows as its seasons), and Sonarr, Radarr and Lidarr as one item. Imports now land in the library folder itself. What an earlier release imported is moved up there (a rename on the same drive, nothing copied again); a show already there under the same name is named for you to merge. A file already in the library that differs is never replaced.
- **Importing again is quick, and a source that is gone after its import no longer nags.** A rerun read every file twice (source and copy) to compare them; copies now keep their original's date, so they are recognised by size and date. A drive unplugged after its import finished is reported as "copied before", not as a step left to do.
- **New Jellyfin libraries are scanned at once,** so films and shows imported before them appear without waiting for Jellyfin's 12-hourly scan.
- **A failed onboarding says why,** not only the error's type.
- **NEXTCLOUD.md and MUSIC.md** say where your logins really are (the credentials file) and that a password you change in the app must also be told to setup (`account-setup.py`, **c**); following the old text made every later run stop at the account check.

### Fixed: installing and setup
- **Commands in the docs use your settings.** `sudo bash install.sh --module … --apply` without `--config` ran on the template `config.json` (no drives in it) and saved your answers into it, which git tracks, so the next `git pull` failed. Your `my-config.json` is now the default once the wizard has made it, and changes are never saved into the template.
- **What setup can't run without is said first.** SELinux enforcing (Fedora's default), an older systemd, a pending restart: said before minutes of package installs and the runtime build, and checked once more just before setup starts (an automatic update may have installed a kernel meanwhile).
- **Start in the setup window no longer says yes to everything.** It sent every switch as drawn, all on, so the TV (Steam), phone alerts and outage alerts were saved as wanted without being asked. Only the switches you press are saved; the TV and the alerts you leave alone are asked about when setup gets to them.
- **The setup window's last screen** shows setup's own verdict ("ready" or "almost ready"), the same as the terminal, the first checkup included.
- **A desktop whose Desktop folder is the home folder** (as xdg-user-dirs sets it once `~/Desktop` was deleted) gets its app shortcuts in the menu, instead of a failed step.
- **Ctrl+C at "Use them for this release?"** stops setup. It used to count as "no", make new settings, and never offer the earlier ones again.
- **A FAT32 or NTFS USB stick** is named, with how to make it usable (exFAT or ext4), instead of "connect it first".
- The welcome text and README no longer claim more than setup does (a full system update happens on Arch only; the timezone is the PC's own).

### Fixed: the monthly update
- **Updates are downloaded before any app stops.** The release lookups and image downloads ran after the apps had been stopped for the snapshot and its restore test, often for hours, and one GitHub or registry hiccup then cancelled the month. They now run first, with the apps still up, and a download refused for now is tried again (after 30 s, 1½ and 4 minutes); one that can never work (no such image, no access) is not. A new Immich release that can't be checked waits for next month without holding back the other apps.
- **The apps are never stopped in the morning, and big libraries still get their monthly snapshot.** On a big library, checking every copy could run past the night window. The check now reads each copy once instead of three times; the window is checked right before anything stops (past it, nothing is stopped or changed); and after a month whose night ran out, the next month takes its snapshot first and checks the copies the month after. If even that does not fit, the run fails and says how to give it a longer night.
- **A full or unmountable USB drive no longer cancels the monthly update.** Only damage found by the checksum check does; anything else is "done in part", with the reason.
- **Old app images are cleaned up.** Each update left the replaced images on the SSD for good (a few GB a month). NekoServer's own images from two updates ago that nothing uses are removed; your own images are never touched.
- **A rollback can start apps whose old image Docker lost** (`docker image prune -a`, say): it is loaded from the snapshot's `images.tar` first.
- **Nightly backups wait for an unfinished monthly update** (after a power cut, say) instead of saving its half-updated apps as the newest backup. **The weekly USB copy** no longer runs during the monthly update.
- **A run cut off while it tidied old snapshots** (a restart, the time limit) is finished as the installed update it is, not reported as a failure.
- **A later NekoServer release can finish an unfinished run** an earlier one started. A restore test cut off part-way has its unpacked copy removed (it took a second copy's space on the HDD for months), and a test container Docker can't remove never keeps the real apps from starting. The resume step at boot no longer waits for the backups' lock when there is nothing to finish.

### Fixed: backups and checksums
- **Damage found by the monthly checksum check stays on the dashboard and in the repair tool until it is repaired.** The next weekly or hourly copy (which compares only size and date) wiped it: the dashboard said "Checksums match", the phone got a false "RECOVERED", and the repair tool found nothing to repair. "Checksums match" now means a full check in the last 35 days.
- **A backup drive unplugged or failing during a backup** stops the backup with a clear message, instead of writing onto the system disk.
- **A full HDD no longer stops the nightly app backup for good:** what failed runs left is cleaned up, then older app backups if needed, always keeping the newest. A power cut while old backups are deleted no longer leaves a broken one that looks complete.
- **Files deleted or renamed during a backup** are skipped and counted instead of failing it; Nextcloud names that are not valid text are left out and listed; photos dated in the future (a camera with a wrong clock) are backed up; a copy dated in the future is checked by content. Music added in the last 10 minutes waits for the next run instead of failing it.
- **Errors say the system's reason** ("No space left on device"). If the USB drive fails to unmount, the real reason the copy failed is still shown. After the clock is put back, "last success" and alerts are no longer lost or held back.
- **The weekly USB copy no longer blocks the nightly backups for hours**, and never overlaps the monthly update. **Nightly backups wait only while a monthly update is cut off half-way** through installing or rolling back (the settings backup never waits), and an unfinished update is tried again every hour.
- **The dashboard says why a monthly run was "done in part"** (USB drive full, Immich release not checked).
- **A monthly run that stops before its update** no longer leaves a downloaded version for the next `sudo bash install.sh` to start untested: apps are pinned to the images they run before anything is downloaded.
- **The old-image clean-up** never removes an image that carries a name of your own, and also removes images from updates that were rolled back. Monthly runs that archived nothing no longer leave folders behind.
- **`sudo bash install.sh --finish-update`** lets a newer release finish a monthly update an earlier one left unfinished.
- **A restore that fails says why** (a full drive, a folder that already exists, a damaged file) and names the half-filled folder it left. A restored file is read back from the drive, not from memory, so damage on the drive is seen.
- The docs say which data is backed up nightly, weekly and monthly (the Nextcloud database only monthly), how to start a restored app at its exact saved versions, and that restoring an add-only copy brings back deleted and renamed files.

### Fixed: drives, recovery after reinstalling Linux
- **Reinstalling Linux keeps your earlier settings on the SSD,** also when the runtime is built again: they move with the kept copy, as `config.previous-<date-time>.json` (the oldest is always kept).
- **Reattaching checks first that the NekoServer program kept on the SSD runs on the new Linux** (one built on Arch, Ubuntu 24.04 or Fedora may not run on Debian 12); if not, it says to run `sudo bash install.sh` first and changes nothing. New `recover.py install-docker --apply` installs Docker the way setup does and leaves it stopped for reattaching (RECOVERY.md step 4).
- **More drive layouts work:** a Btrfs pool over several drives (it stopped setup with "Duplicate filesystem UUID"), LVM volumes, software RAID and encrypted (LUKS) drives that Linux unlocks at start. The disk Linux runs from is recognised from every place it is mounted (a Btrfs system partition, an EFI partition at `/efi`).
- **Setup's and the recovery tools' drive checks also check the Btrfs subvolume**, and refuse a mounted folder of an ext4 or XFS drive instead of saving it as a "subvolume" that stopped every later run.
- **Docker's settings are checked before they are written,** and never point Docker at the SSD before its drive guard exists: a setup cut off in between could let Docker fill the folder on the system disk. Settings Docker's service already sets as flags are named instead of leaving Docker unable to start.
- **An fstab line for the same drive or folder written another way** (`/dev/disk/by-uuid/`, `LABEL=`, `PARTUUID=`, a trailing slash) is found, instead of a second line being added. A slow mount (a big drive replaying its journal) is waited for up to 10 minutes. A drive choice is saved only once it passed the checks. The first fstab copy is never left cut off.
- **The shared lock never makes folders on the system disk** when the SSD is not mounted. When the HDD comes back, its power settings are applied again and the dashboard sees the drives again.
- RECOVERY.md: reinstall with a normal `sudo bash install.sh` first; the read-only mount commands for copying the settings off the SSD are really read-only; rebuilding Immich from the USB drive uses the recovery menu's newest-version restore.

### Fixed: setup, packages and interruptions
- **Upgraded servers get the steps newer releases added** (desktop shortcuts, hardware video): they are added to your `my-config.json` profiles (a step you took out stays out), and "ready" counts every step of the release.
- **The tools in the NekoServer folder use your `my-config.json`** without `--config` (`acceptance.py --save` from the docs failed on the template); the copy kept on the SSD uses its own settings. Settings you once put into the template `config.json` are recognised, with how to keep them.
- **Ctrl+C stops setup** at any question (it skipped that step); Ctrl+D leaves a question for later. **Closing the terminal or losing an SSH connection** no longer leaves services blocked from starting.
- **A slow package download** makes setup ask the package manager to stop and wait for it, instead of killing it; a pacman lock left by a cut-off pacman is removed. If automatic updates or a software centre are installing, setup says so and waits (up to 10 minutes). A package source that only gives a warning is tried again. A package that can't finish installing is named, with how to fix it. On Debian and Ubuntu, Steam's licence is accepted for the TV step.
- **A damaged Docker or Tailscale repository key** is downloaded again. **A wrong clock** is named, with `sudo timedatectl set-ntp true`.
- **The runtime build** retries its downloads, says what failed in one line, and is rebuilt when a build was cut off.
- **The setup window's address works once:** the browser that opened it gets a private session, so another account on the PC that reads the address can't answer setup's questions. A window closed mid-reply no longer prints errors into the terminal.
- **Folders setup makes are never left owned by root** after an interruption (TV, desktop shortcuts, app settings); earlier leftovers are repaired. A leftover file from a cut-off first save no longer blocks the account store. An old record on the system disk can no longer undo newer results. Connecting the media apps holds the backups' lock. Onboarding problems end as "needs setup" with the reason.
- **Samba share paths** may use only letters, digits, spaces and `. _ - /` (a line break could have added settings to Samba's configuration). Shared folders over Tailscale work after a restart: Samba waits up to a minute for the Tailscale address.
- **The TV step** brings its own YouTube and Steam shortcuts up to date when the browser or Steam moved, instead of stopping. Debian's Firefox ESR gets the Web Browser shortcut.

### Fixed: apps
- **The setup checkup no longer reports Sonarr, Radarr and Lidarr as "still to set up"** when their qBittorrent connection is correct, and **no longer fails Nextcloud when you switched it off**.
- **Imports:** a finished import is not copied again (Sonarr, Radarr or Lidarr may have renamed those files since; to copy what is new: `source_import.py --again`); a file the library already has differently is kept and named instead of refusing the whole source; earlier imports move up even with their drive unplugged; a network share no longer mounted after its import is "copied before". The source wizard asks for the folder that contains your shows, films or artists.
- **Hardware video you switched off stays off**, even after a run that couldn't check the app. Intel chips that encode only in low-power mode get hardware encoding in Jellyfin. Immich still starts when the graphics chip is gone (also in the monthly update).
- **Nextcloud keeps working over the home and Tailscale addresses** after its Docker network is recreated, and its database gets a minute to shut down cleanly. Seerr request setup accepts Sonarr 5.

### Fixed: dashboard, alerts and fans
- **Restore tests you witnessed stay recorded** through later checks (including the one setup runs at the end), and a complete server check no longer turns into "Finish checking your server" the next day; a recheck is suggested after a month.
- **Phone alerts now include** Tailscale signed out or about to sign out, monthly backups without a backup password, and the outside heartbeat not being reached. A 5-minute collection interval is no longer called "monitoring unavailable".
- **A hung drive no longer freezes the dashboard.** The heartbeat isn't called stale right after boot. The Sensors page no longer shows unconnected 127 °C probes.
- **Fans** keep following their curves while the control service waits for an app restart, survive a crashed request, and a fan that stops at its speed (with Detect fans run) is put to full speed with a note. A processor at its normal 95–100 °C under full load no longer triggers full speed or an urgent alert straight away: that happens at the chip's own limit, at 105 °C, or after 5 minutes above 95 °C. The fan speed slider starts at 20 %.
- The docs no longer call the phone dashboard read-only (changes need the PIN).

### Fixed: uninstalling
- **The uninstaller waits** while a monthly update or setup is running. **If it stops part-way**, NekoServer's services are switched back on. It replaces `/etc/fstab` and Docker's `daemon.json` in one step and keeps the old ones beside them, keeps Docker's start guard while Docker's data stays on the SSD, finishes or safely undoes a package install setup left half-done, and lists drives it couldn't unmount and anything it couldn't remove.
- **A preview of the uninstall without sudo** still says which folders it couldn't look into. On Python 3.14 those folders were quietly skipped instead.

### Upgrade notes
- `git pull` in `nekoserver`, then `sudo bash install.sh` there (the runtime is built again for this release).
- If `git pull` stops because `config.json` has local changes (0.39.4 could save your answers into it): run `git checkout -- config.json` (your settings are in `my-config.json` and on the SSD), then `git pull` again.
- If you imported TV shows with an earlier release, this run moves them up into the TV library; Jellyfin then shows them as shows. If it names a show already in the library, compare and merge the two folders by hand.

## v0.39.4 — 2026-10-25

A review round of the parts no review had covered yet: recovery, the gateways and remote access, and the dashboard.

### Fixed: recovery
- **One damaged or missing file no longer stops a whole restore.** A photo damaged on the HDD (and so never copied to the USB drive), or a file a backup lost, made the recovery menu refuse every photo or Nextcloud restore from that backup, whichever backup was tried. Now the good files are restored. The damaged or missing ones are left out and named (in the restore folder's `NOT-RESTORED.txt`) so they can be taken from the other backup. A missing file is asked about first. A checksum list a drive lost mid-write no longer blocks the restore either: the files come back unchecked, and the restore says so.
- **A Nextcloud folder of your own named `neko-damaged`** (or a file named like NekoServer's checksum list) at the top of your files is restored like any other. Only the backup's own, at the top of the whole backup, is left out, the same line the backup program draws.
- **App and settings restores keep each file's owner and permissions,** so a file copied back works for its app (copy it with `sudo cp -a`). A night when Steam was open (no Steam files in it) is marked in the list of nights and named after the restore.
- **Names that end in a dot** (`notes.`) get their newest version back; **a file without an extension** (`README`) no longer takes another file's versions (`README.md`'s).
- **The monthly restore** says where the password files are when the snapshot was made without a backup key (in it, unencrypted). **Restore tests of a photo snapshot** accept copies on a desktop drive whose path has spaces (`/run/media/you/My Passport`). **A password-list restore that cannot unpack** (a full disk) says why and leaves nothing half-done, instead of a Python traceback.
- **Nextcloud files ending in `.part`** that are your own are backed up; only Nextcloud's own unfinished uploads are left out.
- **Restores and media imports never read the system's own folders** (`/etc`, `/root`, `/usr` and the like), even if a settings file or a backup's own record were changed to point there. Your drives, wherever they are mounted (`/srv`, `/mnt`, `/data`, a USB drive under `/media` or `/run/media`), and folders in `/home` work as before. A drive name may also have brackets and a few other signs (`My Passport (2)`).
- **The weekly USB copy waits** for a restore from the USB drive (up to 8 hours) and for a photo archive run still writing (up to 6 hours), instead of failing.

### Fixed: gateways and remote access
- **Tailscale routes are recognised by their port and where they lead,** not by the server's name or the dashboard's port. A renamed server (or one added to the tailnet again after a reinstall), a dashboard moved to another port, or a Serve route of your own on another port no longer stops remote-access setup with "Malformed gateway ownership journal". A route of your own is never touched. A route of yours on a port NekoServer needs is named, with what to do. A dashboard moved later keeps its phone address: the route follows after every setup run.
- **Nextcloud on this PC itself (`http://127.0.0.1:8088`) works with a gateway set up.** Nextcloud was told to build every link as https, so this PC's own browser was sent to https on that port, which fails. Both gateways already tell Nextcloud the client used https, so the forced setting is taken out (and removed where an earlier release set it). Its link address no longer flips between the two gateways' ports either.
- **Tailscale's 180-day sign-in.** Setup now says to switch off key expiry for the server. The dashboard warns two weeks before a sign-in runs out, and says so at once when the server is signed out.
- **Firewall advice for nftables** gets an `nft` command instead of a `ufw` one, and every firewall hint says to test the home addresses from a phone (the check from the PC itself passes through any firewall).
- **An old home address never opens another app.** A port given to an app stays with it while the app is not selected, and the app gets it back. A port the gateway closed a moment ago no longer looks taken.
- **Immich, Navidrome and Nextcloud are published only once their first account exists,** as Jellyfin and Seerr already were: an app reset or restored empty would otherwise let whoever opened it first become its administrator.

### Fixed: dashboard
- **An unplugged temperature probe no longer holds every fan at full speed.** Many boards report a probe input with nothing connected as 127 °C. Fan control and fan detection took it for overheating. Readings of 127 °C and above, and sensors reporting a fault, are not taken for temperatures.
- **Failing phone alerts and a failing outage monitor** now show as "needs attention", not only as a badge on one card.
- **A backup that keeps failing stays "Failed"** once it is also overdue, instead of dropping to "Overdue".
- **An app that runs but does not answer** raises an urgent alert, as the page shows it, and is not reported as recovered by phone.
- **A switched-off backup** no longer shows "schedule is off" among the issues. An alert sent about a switched-off backup or an app taken out of the list is dropped quietly, never followed by "RECOVERED".

### Upgrade notes
- `git pull` in `nekoserver`, then `sudo bash install.sh` there (the runtime is built again for this release). Afterwards, in the Tailscale admin console, choose **Disable key expiry** for this server if it isn't already.

## v0.39.3 — 2026-10-25

The monthly run now starts by checking every backup copy, a guide for both ways of following the installation and for uninstalling, and a round of fixes to the uninstaller, the setup window, the backups and the dashboard.

### Changed
- **The full checksum check is the monthly run's first step: check, then back up, then update.** Every copy in the HDD photo archive, and every copy on the USB drive when it is plugged in, is read and compared with its recorded checksum before the monthly snapshot is taken and before any app is updated. Damage stops the run there, with nothing backed up or updated, and the dashboard says which files. The hourly photo archive and the weekly USB copy no longer do this every 4 weeks: they compare size and dates, so they stay quick. A USB drive that is not plugged in is checked in the next monthly run it is plugged in for. The setup space check no longer counts the 4-weekly check either.
- **A guide for the two ways of following the installation** (README, "Two ways to follow the installation"): how to open a terminal and start setup, how the setup window opens, how to open it again (the terminal now always shows its address), and what "Answer this step in the terminal" means. **Uninstalling** is now step by step: the dry run, the checklist (numbers switch lines on and off), the plan and the two confirmations.

### Fixed
- **The uninstaller removes only NekoServer's own folders.** It removed whole top-level folders of the drives, so a folder of your own there went too, and it trusted the settings' mount folders whatever was mounted there. Now only the folders NekoServer makes are removed (the plan lists the rest under "Not NekoServer's, so these stay"), and nothing at all on a drive whose UUID is not the one the settings name, or that is not mounted.
- **The uninstaller stops before deleting anything when something does not stop.** A service or timer that would not stop (or timed out), the fan control not handing the fans back to the motherboard, a container that stayed, or Docker that kept running: each now stops the uninstaller with "Nothing has been deleted yet" and what to do, instead of deleting files under a running program.
- **Samba accounts that were there before NekoServer stay.** The uninstaller removed every account in the share's "valid users". Setup now records the accounts it creates, and only those go; an account you had before is named as staying.
- **Only NekoServer's own Tailscale Serve routes are switched off.** `tailscale serve reset` removed your own routes too. The uninstaller now switches off, one by one, only the ports in NekoServer's record that are still exactly as it set them.
- **The PC can sleep again after uninstalling.** The sleep, logind and journald settings NekoServer added are removed, and the five sleep targets it masked are unmasked. Ones you had masked before NekoServer stay masked (setup now records them before masking).
- **Debian 12 builds the runtime with Debian's newer Rust.** Debian 12's own Rust (1.63) is older than the runtime needs (1.85), and the `rustc-1.85` names setup looked for exist only on Ubuntu. Setup now installs `rustc-web` and `cargo-web` (1.85 in bookworm, newer in bookworm-security), which provide the same commands. When an older `rustc` is already installed it does not replace it on its own: it says to run `sudo apt install rustc-web cargo-web`.
- **A late click in the setup window can no longer overwrite the settings.** A switch pressed, or Start pressed again, after setup had started wrote the window's old copy of the whole settings file over the one setup was updating (the drives it had found, say). Once setup starts, from the window or the terminal, the choices are fixed and later requests are refused; a switch before then changes only its own setting, on the file as it is.
- **Steps that ask in the terminal only say so in the window.** Connecting the media apps, music setup and the shared-folder password run programs of their own, whose questions never reached the window. The window now shows "Answer this step in the terminal" while they run.
- **Nextcloud added later is on the USB drive too.** The weekly USB copy kept copying only what was set up when it was installed. It is now brought up to date after every setup run: Nextcloud added later is copied from the next week on, and an Immich switched off is no longer asked for.
- **A Nextcloud-only USB copy no longer needs the old Immich database.** With Immich switched off its Compose file stays, and the weekly copy took that as a reason to copy the Immich database, reporting itself incomplete once the last copy was 8 days old. The database is now copied only with the photos.
- **A file that became a folder (or a folder that became a file) no longer blocks the Nextcloud backup.** The add-only copy kept the old `Projects` file, which stood in the way of the new `Projects/` folder, run after run, and files after it were not copied. The old one is now moved, with its dated copies and checksums, to `neko-replaced/<date>/` beside the user's files, and restores bring it back as "replaced earlier".
- **A file of yours named `.neko-…` is restored.** Every name starting with `.neko-` was taken for NekoServer's bookkeeping, so a Nextcloud file `.neko-notes.txt` was reported missing and stopped the restore. Only NekoServer's exact file names and patterns are left out now, in the backup program and the recovery wizard alike.
- **An approved Nextcloud major upgrade happens with an exact image tag too.** With `nextcloud:33.0.10-apache` (a tag setup accepts) the monthly update recognised version 33 and the approval for 34, but replaced only `nextcloud:33-apache`, so Nextcloud and its cron worker stayed on 33 and the run reported success. Every accepted tag form is moved now; the update fails (and is rolled back) when either service would stay behind, and it is committed only once Nextcloud itself reports the approved version.
- **OS-reinstall recovery accepts Docker's empty default store.** `recover.py reattach` refused `/var/lib/docker` when it held anything, even the empty folders Docker makes on its first start. It now uses the same test as setup: only a container, an image or a volume counts.
- **A Btrfs drive whose default subvolume is not the top level is set up.** With the default set to `/@data` (say) and no subvolume in the settings, setup mounted it and then refused what it found; on a retry it refused its own fstab line. The default tree it mounts is now saved as the drive's subvolume and its fstab line pinned to it, so a restart mounts the same files.
- **The dashboard's acceptance view goes "Needs recheck" when the USB drive or the photo archive changes.** Its fingerprint now includes the USB drive's UUID and filesystem, the archive folder and the weekly copy's schedule (the same in the setup code and the collector).
- **Switching Immich off no longer brings overdue-backup warnings.** Its archive and database jobs now show as "Switched off" (and the music backup when it is off), instead of eventually "Overdue". A schedule that stops while its app is still set up (switched off, or gone after it had run) is still flagged.
- **A server without a desktop can pass the final checkup.** The TV step is skipped on a PC with no desktop, but the acceptance checklist still asked for its launchers and the TV and controller test. Both now use the same decision (TV setup needs Steam on this Linux and a desktop), and any step setup recorded as not available on this PC is left out of the checks.
- **A media app taken out of `media.services` is stopped.** Setup deployed the apps still listed and left the removed one running, without the dashboard, the nightly backup or the monthly update looking after it. It is now stopped (`docker compose down`, without its volumes); its settings, data and Compose file stay, so adding it back starts it as it was.
- **Phone alerts and the outage monitor switched off are switched off.** Turned off in the setup window (or `"wanted": false`) after they were set up, both reused their saved address and switched their timers on again. Now the choice is read first and the timer stopped and disabled; the saved address stays for switching it back on. For the outage monitor setup also says to pause the check at the outside monitor, or it reports the outage it expects. A timer switched off by choice no longer shows as overdue on the dashboard.
- **With Immich and Nextcloud both off, the weekly USB copy is switched off too.** It stopped saying anything to copy but left its old timer running with the old selection. Its timer is now disabled (the copies on the USB drive stay).
- **A drive that comes back finishes the job it cut off.** When a drive disappeared while a backup or the monthly update had the apps stopped, the drive-return service mounted it and started Docker, but the apps the job had stopped stayed stopped (Docker leaves explicitly stopped containers alone). It now runs the jobs' own recovery after Docker: the monthly update's first (it may roll back), then the nightly app and host snapshots' and a photo snapshot's.
- **Hardware video encoding is switched on only on a chip that encodes.** The check accepted any chip that decodes, then switched on hardware encoding and a fixed list of formats. Some chips decode without an encoder (AMD's Radeon RX 6400 and 6500). Setup now reads which formats the chip decodes and whether it encodes, and a one-second test encode on the chip must pass: Jellyfin gets decoding of exactly those formats and encoding only when it passed; Immich, whose setting needs an encoder, stays in software on a decode-only chip.
- **The optional media monitor follows the app selection.** Its saved settings were written once, so it went on checking removed apps and missed new ones. They are brought up to date after every setup run.
- **A file with a backslash in its name is restored from a nightly snapshot.** Linux allows `\` in a name and the snapshots record it, but the restore refused any path with one, so the whole snapshot could not be restored. Only `..`, `.`, absolute paths and NUL are refused now.
- **Backup counts you chose are never lowered without asking.** Setup moved 14 nightly app and host backups to 7, and 8 Immich database copies to 4, on every run, taking any 14 or 8 for the default before v0.30.0, even one you had chosen. Now it asks once, when someone is at the keyboard, and keeps the answer (and without anyone there it keeps the number). A number seen after that is never touched again.
- **A home network on a bridge of your own (`br0`, `bridge0`) can be chosen.** Every interface starting with `br` was taken for a container's, so a server whose address is on its own bridge could not set up home access, and the gateway would not start. Only Docker's bridges (`docker0`, `br-` and 12 hex digits), libvirt's, Podman's, container links and tunnels are left out now, in setup and in the gateway's start check alike.
- **A Nextcloud user named `appdata_…` is backed up.** Every folder starting with `appdata_` was taken for Nextcloud's own (previews, caches), so such a user's files were silently left out of the USB copy and its space check. Only Nextcloud's own folder is left out now: the one its `config.php` names (`instanceid`), or, when that cannot be read, a name of the form Nextcloud gives it.
- **Recovery opens without the internet or Rust.** `sudo bash install.sh --recover` built the runtime first when it was missing (as on a reinstalled PC), which needs the internet. Recovery needs no runtime, so it no longer builds it; the next setup run does.
- **A database copy dated in the future no longer hides the fresh ones.** A copy made while the clock was wrong (named 2030, say) was taken as the newest for ever, so the fresh copies never reached the USB drive, and retention kept it while removing real ones. The newest copy with a believable date is used now; a future-dated one is kept, named in the job's result and never counted by retention.
- **A snapshot's recovery is no longer cut off while it waits.** The app and host snapshots' recovery may wait up to 3 hours for another job (the monthly update, say), but systemd gave it 20 and 5 minutes, and the same after every backup, so a backup that ended well could be reported failed. Recovery now returns at once when there is nothing to finish, and is given 3½ hours when there is.
- **"Restore tried" asks for the right restore tests.** A Nextcloud-only server was asked for a photo test, the music backup was not covered, and a USB copy of photos and Nextcloud files showed "Yes" after the photo test alone. Each backup now names the restore test of each kind of data it holds (photos, Nextcloud files, music, app settings, host and user files), "Yes" needs all of them, and the checklist has the two new ones (`cloud_restore`, `music_restore`).

### Tests
- A test that changed file owners for real failed as root in a container that may not do that; it now only records the change. A test ran setup on the template `config.json` itself and wrote to it; it uses a copy now. A test that read the real apt lists lock waited for minutes as a normal user. Regression tests for each fix above; the cognitive complexity of the changed functions stays within limits.

### Upgrade notes
- `git pull` in `nekoserver`, then `sudo bash install.sh` there (the runtime is built again for this release). Setup records the Samba accounts it creates, and the sleep targets masked before it, from this release on. For an install made earlier, running `sudo bash install.sh` once does not add the account to the record (it already existed), so the uninstaller keeps it and says so; remove it yourself with `sudo smbpasswd -x <name>` if you want. The sleep targets are unmasked as long as NekoServer's sleep settings are still in place.

## v0.39.2 — 2026-10-25

Two things the uninstall-then-install cycle turned up, and four more real tries on the rig.

### Fixed
- **Setup after the uninstaller, or on a PC whose Docker holds nothing.** Found by reinstalling on Ubuntu after the uninstaller had run: Docker, back on its default store, had started once and made its empty folder tree, and the Docker step refused with "Docker is already set up on this PC and keeps its data in /var/lib/docker". A Docker store with no container, image or volume in it (just installed, or NekoServer uninstalled) is now taken over: a running one is stopped, and Docker runs from the SSD from then on. One with something in it still stops setup, as before.
- **Samba's untouched example `smb.conf` no longer stops the Samba step.** The same reinstall showed the other half: with the package's example back in place (the uninstaller puts it back; Samba installed before NekoServer leaves it there too), the step refused with "the Samba package's unchanged example, not your settings", and the nightly settings backup refused the unmanaged Samba. The step now sets that example aside as `smb.conf.packaged` itself, as the bootstrap already did for a package it installed, and says so. A `smb.conf` someone wrote still stops the step as before. With both fixes, the whole cycle on Ubuntu 24.04 (the uninstaller with every choice, then a fresh installation that took the settings left in the `nekoserver-v0.36.1` folder): 26 of 28 steps, 46 of 46 checks.

### Tried for real
- **The OS-reinstall recovery path, tried for real on openSUSE Tumbleweed** (RECOVERY.md, "Replace the OS and reattach the existing store"; until now only on AlmaLinux): the uninstaller stood in for the reinstall (NekoServer itself, the containers and the mounts gone, every drive's data kept), the storage module mounted the drives from the saved settings, the Docker step refused the existing store and pointed at `recover.py`, `recover.py check` / `reattach` / `reattach --apply --confirm <SSD UUID>` reattached it from the copy kept on the SSD, and a normal setup run brought everything back: 26 of 28 steps, 47 of 47 checks, passwords and photos as they were, all 16 containers up. No code change was needed.
- **The setup window's rough edges, tried for real:** setup started from the window's Start button; a question (Tailscale) stayed on the page after a refresh and was answered there, which the terminal showed as `no  (from the setup window)`; the window was then closed and the run went on from the terminal to the end. Nothing to fix.
- **The uninstaller on an older install of the Debian family, tried for real** (Ubuntu 24.04 with NekoServer 0.36.1, the 0.39.1 uninstaller, every choice): 22 seconds; no units, containers, networks, settings, Samba pieces, group, fstab lines or mounts left; Docker back on its default data-root; the apt repositories NekoServer added for Docker and Tailscale kept with their packages. One thing it showed: Samba's own example `smb.conf`, which setup sets aside as `smb.conf.packaged` when it writes its own, was left aside. The uninstaller now puts it back when NekoServer's `smb.conf` goes, and says so in the plan. Then on AlmaLinux 10 with NekoServer 0.31.0 (the RHEL family: `smb.service`, dnf repositories): the same, 22 seconds, the example `smb.conf` back in place, the repositories kept.

### Tests
- **A first mutation-testing pass** (`tests/MUTATION-NOTES.md`): cargo-mutants over the runtime's maintenance, backup, control and serve code (1,459 mutants) and mutmut over the deploy and kept-copy rules, the settings migration, the package maps and the maintenance guard (868 mutants, every one killed by the existing tests). Of the 559 Rust survivors, 25 new tests close the real gaps: above all the monthly update's Compose sandbox checks (`valid_model`, 54 survivors: a model with `privileged`, another network or PID namespace, a bind mount outside the app's folders or a port off loopback must be refused; one test covered one bind mount), the weekly copy's kept-names bookkeeping (the existing test never reached it), the dashboard sign-in's second device, the nvidia readings' freshness window. The rest are boundary swaps no input distinguishes, or defence in depth, each noted. No product bug turned up.

### Upgrade notes
- `git pull` in `nekoserver`, then `sudo bash install.sh` there (the runtime is built again for this release).

## v0.39.1 — 2026-10-25

SonarCloud's review of the uninstaller, and what a dry run without sudo turned up.

### Fixed
- **A settings file can only name NekoServer's drives.** The uninstaller read the drives' mount folders from `my-config.json` and used them as they were. Now a value is used only when it is a plain absolute folder of its own (`/srv/nekoserver`, `/mnt/...`): the root, a system folder or a path with `..` is refused, named in the plan (`!!`) and the default used instead, and the mount check answers only for those folders. Nothing in a settings file can point the removal anywhere else.
- **A dry run without sudo** died on `/root`. A folder the account may not read is noted and the dry run says what it leaves out (`sudo bash uninstall.sh --dry-run` shows the whole plan); the "no app containers found" note also names the missing permission.
- `runtime/build.py` reads the executable from where cargo put it when `CARGO_TARGET_DIR` is set in the environment (a shared build folder), instead of looking in `runtime/target` and failing.
- Code shape: the plan builder is one function per choice, the removal one per step, the menu's toggle its own function; the unused parameter and name are gone; a repeated path is a constant; the tests use `return_value` and `side_effect` instead of lambdas.

## v0.39.0 — 2026-10-25

An uninstaller, and a README that shows the thing.

### Added
- **`sudo bash uninstall.sh`: NekoServer off this PC, what you choose, after two confirmations.** NekoServer itself (its 21 services and timers, programs, settings, the Samba shares and account it made, the Docker and Samba storage guards, the tailnet pages, its group, the desktop shortcuts) always goes. Everything else is a checklist: the apps' containers and networks; the apps' data on the SSD (with Docker's data-root setting put back); your photos; your movies and music; your Nextcloud files; the backups on the HDD and USB drive; the drive mounts (the fstab lines and the empty folders). First the whole plan, with every path and its size, then `yes`, then a phrase that names what goes (`remove NekoServer and delete my photos, backups`). Nothing is ever formatted, and packages NekoServer installed stay for you to keep or remove. `bash uninstall.sh --dry-run` only shows the plan. Tried for real on openSUSE Tumbleweed: every choice, 27 seconds, nothing left behind.
- **The README shows the thing:** the overview picture, and recordings of the real installation, the setup window, the dashboard and the uninstaller from the test rig.

### Fixed
- **The setup window showed the wrong text above a question.** Seen while recording: the drive question ("Choose number") came with the Tailscale step's instructions above it and no drive list, because the window dropped every line the installer had time-stamped (the drive list among them) and kept everything since the step's last heading (the earlier question's text among it). A question now shows what the terminal said since the last answer, or since its step started, with the time stamps taken off and the installer's step markers left out.

## v0.38.1 — 2026-10-24

openSUSE Tumbleweed tried for real, with the one fix it needed; the update flow in the fixed folder tried for real, and the dashboard's runtime copy brought under 0.38.0's replacement rule.

### Fixed
- **openSUSE: lighting is installed under its openSUSE name.** On Tumbleweed the dashboard step failed with `Installing openrgb failed: Did you mean OpenRGB?`. openSUSE spells the lighting package `OpenRGB`; zypper's search found it for `openrgb` anyway (it ignores case) and the install then did not. The openSUSE package map names it, and the availability check asks zypper for the exact spelling (`--case-sensitive`). Leap 16, which has no OpenRGB package, keeps skipping lighting as before.
- **The dashboard's runtime copy follows the same rule as every other copy.** 0.38.0 made a runtime copy NekoServer deployed itself replaceable when the runtime was built again from other sources, with a build record beside each copy; the dashboard step kept its own copy under the older rule and would have stopped with `The installed dashboard file ... differs from the one in this release`. It now installs the record beside its copy and replaces the copy under the same condition. Other dashboard files that differ (the page's files) still stop the step, as a change of yours would.
- **A copy is replaced only when its record names exactly that build.** The rule from 0.38.0 took any record beside a copy as proof that NekoServer put it there. Now the copy's checksum must match the record's: a copy someone put in place of NekoServer's (even with the record left beside it), a record that cannot be read, or a stale one all protect the copy, and setup stops with the same clear message as for a copy without a record. A stale record beside this release's own runtime is simply refreshed.
- **The copy of the release kept on the SSD follows the same rule.** Within one version, the recovery step refused to go on when the copy kept on the SSD (`installer/releases/v<VERSION>`) differed from the folder running setup, which stopped every step after it: a `git pull` into the same folder within a version, the case 0.38.0 set out to handle, got no further than this. Now a kept copy that is NekoServer's own and untouched (every file as its manifest recorded it) is set aside as `v<VERSION>.replaced-<time>` and this folder's files take its place, with a line in the log; one set aside earlier for the same version goes, and the set-aside copy is retired with its version. A kept copy someone changed is still never overwritten.
- **The build checks for room first.** `runtime/build.py` refuses to start when less than 1 GB is free where NekoServer's folder is, naming the folder and what is free, instead of Cargo failing halfway through with a full disk. (A build takes about 150 MB; the margin is for Cargo's cache and other things on the disk.)
- **An answer typed in the terminal that lost the race to the setup window is dropped.** When both were answering the same question and the window's answer arrived first, the line typed in the terminal stayed in its buffer and would have answered the next question. The terminal's input is cleared when the window wins.
- **An earlier settings file that cannot be read is named, never passed over silently.** Updating from a `nekoserver-v0.37.x` folder, setup offers the newest earlier `my-config.json` it finds (then the copies it kept on the SSD). A damaged one is now reported by path and the next readable one offered, instead of setup quietly taking an older file, or starting from scratch, without a word.
- A test of the "monthly update still running" guard asked the real system about its maintenance service (a default argument bound the real check at import time), so it failed on a PC where that job was running at that moment. The check is looked up when it runs.

### Upgrade notes
- `git pull` in `nekoserver`, then `sudo bash install.sh` there: it offers your settings (answer `yes`) and builds the runtime for this release (a minute or so).

## v0.38.0 — 2026-10-24

The release folder is simply `nekoserver` from now on, so `git pull` updates it in place and a release's changes show as changes; the runtime is built again when it would not run here; and the on-PC build was tried on the other families.

### Changed
- **One folder, `nekoserver`, for every release.** Until now each release lived in a folder named for its version (`nekoserver-v0.37.3`), which made every update move every file and left your `my-config.json` behind in the old folder. The version now lives in `neko_common.VERSION` (and `runtime/Cargo.toml`); the copies setup keeps on the SSD and under `/usr/local/lib` are still named by version, so nothing changes on an installed server. Updating is `git pull` then `sudo bash install.sh` in the same folder; coming from a versioned folder, setup still finds the settings left there and offers them.
- **The runtime is built again when it would not run here.** `install.sh` also checks that the runtime starts and names this release, not only that it was built from these sources: a copy built on another Linux (kept on the SSD through a reinstall and taken back by the recovery path) is rebuilt instead of failing later.
- **A runtime NekoServer deployed itself is replaced when it was built again from other sources** (a `git pull` into the same folder within one version). Each deployed copy now has its build record beside it (`nekoserver-runtime.build.json`); a copy without one (someone's own, or from a release before this one) is still never overwritten.
- The on-PC build was tried on Arch, openSUSE Leap and AlmaLinux as well (see below), after Ubuntu, Fedora and Debian in 0.37.1.
- **openSUSE Tumbleweed, tried for real:** the dashboard step failed there with `Installing openrgb failed: Did you mean OpenRGB?`. openSUSE spells the lighting package `OpenRGB`; zypper's search found it for `openrgb` anyway (it ignores case) and the install then did not. The openSUSE package map names it, and the availability check asks zypper for the exact spelling. Leap 16, which has no OpenRGB package, keeps skipping lighting as before.
- Small things around the build and the bootstrap: when the runtime is built as the person who ran sudo, anything an earlier build left as root (`runtime/target`, `runtime/bin`) is handed to them first, instead of failing on permissions; pacman runs without its progress bars in `install.sh` (its output goes through the retry's log, where the bars came out garbled); the setup window opened by a Chromium-family browser is placed from the screen's real size (`xrandr`), low on the screen and always wholly on it, and left to the desktop where the size is unknown (Wayland). The tests no longer print the home-network and qBittorrent lines into the test log.

### Upgrade notes
- `git pull` renames the folder to `nekoserver`; run `sudo bash install.sh` there. Your `my-config.json` is still in the old `nekoserver-v0.37.x` folder: setup finds it and asks `Use them for this release (yes when updating)?`; answer `yes`. The old folder can be deleted afterwards. From now on updates stay in the same folder.
- The runtime is built for this release (a few minutes).

## v0.37.3 — 2026-10-24

Code-quality findings from SonarCloud's review of 0.37.1, and the CI fixed for a checkout without the built runtime. Nothing changes in how NekoServer works. (0.37.2 was the same work before the CI fix; it was never merged.)

### Changed
- The wizard's `run` has one return point; a build test keeps one call inside its failure check; an unused name in `runtime/build.py` is gone.
- Two tests that need a built runtime (the preserved installer bundle, the generated runtime commands) skip themselves where none is built instead of failing on a fresh checkout; the CI's Python job builds the runtime first, as a server has after `install.sh`. The recovery step says plainly when the runtime is not built yet.

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.37.3`: it offers the settings left in the earlier folder, answers `yes`, and builds the runtime for this release (a few minutes).

## v0.37.1 — 2026-10-24

The runtime is now built on the PC that installs NekoServer instead of being kept in git, plus code-quality findings from SonarCloud's review of 0.37.0 and a fuller `.gitignore`. The setup window is unchanged.

### Changed
- **The Rust runtime is built on your PC, not kept in git.** The repository now holds the runtime's sources alone; the 4 MB executable and its build record (`runtime/bin/`, `runtime/build.json`) are no longer tracked. `sudo bash install.sh` builds the runtime when the release folder has none yet (the first run, and after each update): it installs Rust and a C compiler from your Linux's own packages, then runs `runtime/build.py`, which takes a few minutes. The build is for your PC itself (its own C library); `build.py` still makes the static release build when the toolchain has the musl target and rust-lld, as the CI does. The CI builds the runtime both ways on every change (with the oldest Rust the sources allow, 1.85, and with the pinned release toolchain) but commits nothing.
- The setup window's longer functions are split into smaller ones (the wizard's "Ready to start?" and its finish, the window's state and request handling, the answer wait); its page marks hidden parts without `!important`, uses `<output>` for the notice and a labelled answer box, and never leaves a promise unhandled.
- `.gitignore` covers Python and Rust build output, private settings and keys, what setup and the test rig leave behind (logs, state, moved-aside copies) and editor files.

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.37.1`: it offers the settings left in the earlier folder; answer `yes`.
- The bundled runtime was rebuilt for this release (version number only).

## v0.37.0 — 2026-10-24

A setup window: `sudo bash install.sh` now opens a small page in the PC's browser, in the dashboard's look, that explains what is being set up and why, lets you leave out the optional parts, and asks every question setup asks so you can answer there or in the terminal. Tried end to end on Ubuntu 24.04 under WSL (the page followed a real run, showed its questions with their context, and an answer given in the page reached setup).

### Added
- **A setup window beside the terminal.** `sudo bash install.sh` now opens a small window in the PC's own browser (the dashboard's look; Chromium-family browsers open it as a window of its own sized for the bottom of the screen, Firefox as a normal window). Before setup starts it explains the optional parts (a TV, phone alerts, outage alerts, Nextcloud) in plain words, with what each installs, and lets you leave any of them out; **Start setup** there answers the terminal's "Ready to start?". While setup runs it shows the step under way with a one-line explanation, the packages it installs with what each one is for, the step's own messages and the state of every step. Every question setup asks is asked in the window too, with the terminal's last lines as context (the numbered drives, the instructions for a phone step): a text box, Yes/No buttons or a password box, and the answer can be given there or typed in the terminal, whichever comes first. At the end it shows the finishing screen. The page is served by setup itself on this PC only, behind an address nobody can guess, only while setup runs, and loads nothing from the internet. Without a desktop or a browser, setup prints the window's address and goes on in the terminal alone, as before.

### Changed
- SonarCloud's findings on 0.36.1: the retry's queries bind the package name per iteration, and two tests use one call inside their failure check.

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.37.0`: it offers the settings left in the earlier folder; answer `yes`. The setup window opens on its own on a PC with a desktop.
- The bundled runtime was rebuilt for this release (version number only).

## v0.36.1 — 2026-10-24

The TV extras on every family that packages Steam, a retry when a package source does not answer, the fix for the test that failed on GitHub's runner in 0.36.0's CI, and SonarCloud's findings on 0.36.0. The TV step was tried for real on Fedora 44, Ubuntu 24.04 and Debian 13 under WSL (Steam installed from each system's own repositories after doing what the hint says), and the two systems without a Steam package were seen to say so.

### Added
- **The TV extras on every family with a Steam package.** The TV step (Steam Big Picture, a browser shortcut for YouTube, Bluetooth) was Arch/Nyarch-only; it now installs from the system's own repositories on Debian, Ubuntu, Fedora and openSUSE Tumbleweed/Slowroll too, with each family's names (`steam-installer` and Mesa's one Vulkan package with its 32-bit twin on Debian and Ubuntu, `mesa-vulkan-drivers.i686` on Fedora, `libvulkan_*-32bit` and `MozillaFirefox` on openSUSE; `bluetoothctl` comes inside `bluez` there). Steam lives in a part of the repositories that is off by default; NekoServer never switches it on itself: when the packages are not offered, the step stops and the log gives the exact command for this system (Arch's multilib; `dpkg --add-architecture i386` with contrib/non-free or multiverse; Fedora's `rpmfusion-nonfree-steam` repository from `fedora-workstation-repositories`; openSUSE's non-OSS repository), then setup is run again. RHEL and its rebuilds and openSUSE Leap 16 have no Steam package: the step reports itself unavailable there and names Flatpak as the way. Steam's shortcut and the guided handoff open it from `/usr/games` on Debian and Ubuntu; the YouTube shortcut uses the browser the PC already has, and Firefox is installed only where there is none.
- **A package source that does not answer is asked again.** A mirror hiccup, a download cut off or the network still coming up used to fail setup at once, on the first `apt-get update`, `dnf makecache`, `zypper refresh` or `pacman -Syu` as much as on an install later. Both `install.sh` and the installer now run the same command again after 20 seconds, three times in all, and say so; any other failure (a missing package, a conflict, a broken repository file) is still reported at once.

### Fixed
- **The runtime's fan-detection tests no longer depend on a fast machine.** Four of them slept 300 ms and then expected detection to have taken the first fan; on a slow runner (GitHub's) one failed. They wait for it now.

### Changed
- Code-quality findings from SonarCloud on 0.36.0: Samba's unit name is written once, `install.sh` lists the tools every family installs once, and two tests use unittest's own forms.

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.36.1`: it offers the settings left in the earlier folder; answer `yes`.
- The bundled runtime was rebuilt for this release (its tests and the version number; nothing changes in what it does).
- A TV set up on Arch before keeps its shortcuts as they are. To add the TV extras on Debian, Ubuntu, Fedora or openSUSE Tumbleweed, set `"wanted": true` under `"tv"` in `my-config.json` (or answer yes when setup asks) and follow the hint about Steam's repository if setup gives one.

## v0.36.0 — 2026-10-24

openSUSE support, installed for real on Leap 16 under WSL with its own three virtual drives: setup reached 26 of 28 steps (the other two need the owner's Tailscale account and phone), every feature check passed (47) and the fault suite ran on it. Also a standing dashboard warning when the monthly backups are unencrypted, and a fix for a Docker version openSUSE's package reports.

### Added
- **openSUSE Leap 16 and newer, Tumbleweed and Slowroll.** `install.sh` and setup recognise them (anything naming opensuse in its `/etc/os-release`; SLES is not covered) and install with zypper. Everything comes from openSUSE's own repositories, Docker, Compose, Caddy and Tailscale included, so no maker's repository is written. zypper is told to wait for another zypper or YaST instead of failing at once. Leap 15 is refused before anything changes: its Python (3.6) is older than NekoServer needs. When the freshly installed Python cannot load parts of itself because the system's libraries are older than it (openSUSE's packages name a library, not its version; seen on a Leap 16 not updated for a while, where `xml.etree` failed on an old libexpat), setup brings the installed packages up to date (`zypper update`; `zypper dist-upgrade` on the rolling Tumbleweed and Slowroll) and goes on. Tried on Leap 16.0 under WSL.

### Changed
- **The dashboard says when the monthly backups are unencrypted.** When no backup password was chosen at setup, each monthly snapshot holds the app password files in plain text; until now only the monthly job's log said so. The dashboard now shows a standing warning, with the command that fixes it (`sudo python3 backup_secrets.py --setup`), as long as the monthly schedule exists without a backup key.

### Fixed
- **The recovery checkpoint takes a Docker version with a package suffix.** openSUSE's Docker calls itself `29.7.2_ce`; the checkpoint setup records for a later reattach refused that as not a version, so setup listed the checkpoint under "Still needs you" for good. It now reads the version by its leading numbers, as the reattach itself does, and when it refuses a Docker it says what it found (driver, store, version).

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.36.0`: it offers the settings left in the earlier folder; answer `yes`.
- The bundled runtime was rebuilt for this release (the checkpoint's version check and the version number).
- If your monthly backups were set up without a backup password, the dashboard now shows a warning until you choose one (`sudo python3 backup_secrets.py --setup` in the release folder). Nothing else changes.

## v0.35.1 — 2026-10-24

Code-quality findings from SonarCloud's review of 0.35.0. Nothing changes in how NekoServer works or what it says.

### Changed
- Names used in several places (Tailscale's service, the recovery tool, the settings template) are each written once.
- The home gateway's readiness check is split into smaller parts: checking that Jellyfin and Seerr finished their first-run setup, and checking the apps' containers.
- Tests: each test that expects a failure now runs only the call that should fail inside its check, and a set comparison and a mock use unittest's own forms.

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.35.1`: it offers the settings left in the earlier folder; answer `yes`.
- The bundled runtime was rebuilt for this release (version number only).

## v0.35.0 — 2026-10-24

Fedora and RHEL support, and every supported Linux installed and broken on purpose for real: a fresh install on Arch, Ubuntu 24.04, Fedora 44 and AlmaLinux 10, Debian 13 updated from 0.30.0 the way `git pull` leaves it, and the fault suite on them (all under WSL, each with its own three virtual drives). WSL has no SELinux, so SELinux is the part still to be tried on a real Fedora or RHEL: see below. Versions 0.31.0 to 0.34.0 were not released.

### Added
- **Fedora 42 and newer.** `install.sh` and setup recognise Fedora and install with dnf. Docker CE and Tailscale come from their makers' repositories (NekoServer writes the repository definitions itself; dnf checks the packages with the makers' keys), Caddy, Samba and the tools from Fedora's own. Fedora's own container packages (`moby-engine`, `podman-docker`, `containerd`) are never mixed in: setup stops and says how to remove them. New services are kept from starting while they install and stay switched off until their own steps start them on the right drive, as on Debian. Samba's untouched example `smb.conf` is recognised by rpm's record of it and set aside. Only the package lists are refreshed (`dnf makecache`); upgrading Fedora stays your own routine. Reattaching the apps after reinstalling Linux ([RECOVERY.md](nekoserver-v0.35.0/RECOVERY.md)) is allowed on Fedora too, but has not been tried there yet.
- **RHEL 10 and its rebuilds: Rocky Linux, AlmaLinux, CentOS Stream.** `install.sh` and setup recognise them (anything naming rhel in its `/etc/os-release`) and install with dnf, as on Fedora:
  - Docker's packages come from Docker's repository for RHEL (RHEL itself) or for CentOS (the rebuilds); Tailscale's from Tailscale's repository for RHEL.
  - Caddy (the home gateway) and qrencode come from **EPEL**, Fedora's extra packages for these systems. Setup adds EPEL when it isn't there yet: from the system's own repositories (Rocky, AlmaLinux, CentOS Stream), or from EPEL's site on RHEL itself.
  - `runc` and `podman-docker`, which clash with Docker's packages, must be removed first: setup says so. Podman itself can stay.
  - SELinux and firewalld are handled as on Fedora.
  - Version 9 is refused before anything changes: its Python (3.9) is older than NekoServer needs. Oracle Linux is not covered.
  - Tried on AlmaLinux 10.2 under WSL: recognised by itself, it installed what it lacked (openssl, pciutils, EPEL), reached 26 of 28 steps (the other two need the owner's Tailscale account and phone), passed every feature check (45) and the whole fault suite (30: the monthly update and the nightly backup cut off at each stage, a crash, Docker restarting, the USB drive and the HDD unplugged, the HDD full). Moving the server to a reinstalled Linux was tried there too: a fresh AlmaLinux took the drives over as RECOVERY.md describes, the apps' Docker store was reattached, and every feature check passed (45). RHEL itself and Rocky Linux have not been tried yet.
- **SELinux.** NekoServer is not tested with SELinux yet, and Fedora and RHEL have it enforcing by default: setup stops at its system check while SELinux is enforcing, says what may be refused (the shared folders, the home gateway, the backup jobs), how to switch to permissive mode to try it, and which command's output to send (`sudo ausearch -m AVC -ts recent`) so the right rules can be added.
- **Memory is part of the system check.** It shows how much the PC has, and below 8 GB notes that the apps use about 2 GB when idle (measured on a full install), and more while Immich looks at new photos or Jellyfin converts a video, so with less those can be stopped for lack of memory. A note only: setup goes on. The README lists 8 GB under what you need.
- **Image-based systems are turned away before anything changes.** Fedora Silverblue and Kinoite, and SteamOS, call themselves Fedora or Arch, but keep their system files read-only, so installing NekoServer's packages would fail halfway. `install.sh` now says so and stops before the package manager runs.

### Changed
- The firewall note gives a `firewall-cmd` example where firewalld is on (Fedora), and the `ufw` one elsewhere.

### Fixed (every Linux)
- **Updating with `git pull` keeps your settings.** Each release has a folder named for its version, and `my-config.json` (git does not keep it) stayed in the earlier one: setup run from the new folder made a new settings file and started over, asking for the drives and passwords of a server already set up. Setup now finds the earlier settings, in the earlier release's folder or in the copy it keeps on the SSD, and asks `Use them for this release (yes when updating)?`; recovery (`--recover`) reads them too. The README now says how to update.
- **Nextcloud's first install is finished when the image gave up.** Nextcloud's image installs it on its first start only, retrying for about two minutes; with its database out of reach that long, every later start skipped the install, Nextcloud said "not installed" for good and the accounts step reported a login that could not match. After starting Nextcloud, setup now checks it and, once the image's own attempt is over, finishes the install with the same settings (taken from the container, so no password is on a command line).
- **The nightly settings backup no longer fails while OpenRGB writes its log.** It kept OpenRGB's whole folder, logs included, and OpenRGB writes a log while it runs: a backup that copied it as it changed (right after setup restarted OpenRGB, say) was refused as a whole with "Host inventory changed during snapshot", and nothing said which file. It now keeps OpenRGB's settings only (`OpenRGB.json` and `sizes.ors`), and the message names up to three of the files that changed.
- **A new drive with nothing on it is named, not called missing.** When no drive could be used for the SSD or HDD, setup explained drives formatted for Windows and drives in use, but about a brand-new, unformatted one it said "No other drive was found: check that it is connected". It now names that drive and says to format it as ext4 first.
- **An app being stopped when the monthly update or the nightly backup was cut off starts again.** When the job was stopped or crashed just as it stopped the apps (seen on Ubuntu: Sonarr), Docker was still finishing that app's stop when the tidy-up service started the apps again. The stop ended afterwards, and the app stayed down until the next restart, failing every later monthly run with "Managed application is not in a healthy running baseline". The tidy-up now lets each stop finish, then starts the apps. A second tidy-up started meanwhile (the one at the next start, say) waits for the first instead of failing with "Job already running or unsafe lock".
- **A nightly backup missed while the PC was off no longer fails when it starts.** The PC catches the missed backup up as it starts, at the same moment as the service that tidies up after a cut-off backup. The two share a lock, so the app backup failed ("Job already running or unsafe lock") and the dashboard showed it failed until the next night. The nightly app and settings backups now wait for that service. Tried on Fedora: the PC was switched off with both backups due, then on; both ran after it and succeeded.
- **Setup run during the monthly update says the update is running.** It said the update "did not finish" and told you to start the service that finishes a cut-off one, while the update was still working. It now says the update is running right now, and to wait for it to finish.
- **A drive check that fails names the drive.** The backups, the home gateway and the app jobs check the SSD and HDD before they start; when one was wrong or missing they said only "Backup storage identity mismatch". They now say which folder should hold which drive (its UUID and filesystem) and what was found there instead, or that nothing is mounted.
- **Docker installed as a snap is noticed.** Ubuntu offers Docker as a snap too. Tried on Ubuntu: installed next to a running server, its Docker took over the socket every docker command uses, so `docker ps` showed none of the apps (they kept running) and the backups, the monthly update and setup would have reached the wrong Docker. Setup now stops before installing Docker's packages beside it, and at the Docker step and the home gateway. It says what it found and how to undo it: remove the snap, restart Docker (the socket is gone until then), run setup again.
- **The recovery commands work as written.** RECOVERY.md and setup's messages said to `cd /srv/nekoserver/installer/releases/v0.30.0` and then run `sudo python3 recover.py …`. That folder is root's alone, so the `cd` failed for a normal user, and the command then ran whatever `recover.py` was in the current folder: in your own release folder, one that reads the blank template settings ("data_ssd: no configured UUID"). Every command now names the tool on the SSD by its full path. The settings copy taken from the SSD with `sudo cp` was root's alone; the steps now make it yours to edit (`sudo chown`), as setup leaves it. Found by reinstalling Linux (AlmaLinux) and taking the apps back as RECOVERY.md describes.
- **Another program on an app's port is named.** With something else already on an app's port (a Jellyfin installed beside NekoServer's, say), setup said only "Media projects failed: ['jellyfin']", and the home gateway "Application onboarding could not be verified". Setup now checks each app's ports before starting it and says which program holds which one (or which Docker container); the apps step lists each app's reason, and the gateway names the app that did not answer. Tried on AlmaLinux.
- **An app left without its network is put right.** That failed start (a port in use) left Docker starting Jellyfin with no network at all, so it ran, but nothing could reach it, even after the port was free again and setup ran. Setup now notices an app's container running without its network and recreates it. Tried on AlmaLinux: Jellyfin answered again.
- **The home gateway names the containers it could not verify** instead of saying only that the selected containers must use the verified mounts, networks and ports.
- Enabling the weekly photo timers no longer prints systemd's "Created symlink" notes on the screen.

### Fixed (Debian / Ubuntu)
- **Setup waits while the system refreshes its package lists.** Debian and Ubuntu refresh their lists themselves now and then (often just after the PC starts). Setup started then stopped at once with "Could not get lock /var/lib/apt/lists/lock", because apt waits for dpkg's lock but not for that one. It now waits for the refresh to finish, up to 10 minutes. Tried on Ubuntu with the lock held as setup started: it waited, then finished as usual.

### Fixed (Arch)
- **Setup waits for another pacman, and finishes an update cut off by a restart.** With pacman's lock in place (an updater at work, or an update cut off by a power cut), setup stopped at once with pacman's own "unable to lock database". It now waits up to 10 minutes for another pacman to finish. A lock older than the last restart, which nothing can still hold, is removed, and the system update that follows finishes the one that was cut off. A lock that stays is explained, with the command to remove it. Tried on Arch both ways: a lock dated before the last restart was removed and the update ran; a lock held while setup started was waited for until it went.

### Upgrade notes
- After `git pull`, run `sudo bash install.sh` in `nekoserver-v0.35.0`: it offers the settings left in `nekoserver-v0.30.0`; answer `yes`.
- The bundled runtime was rebuilt for this release.
- Nothing else to do on Arch, Debian and Ubuntu.

## v0.30.0 — 2026-10-23

Deliberate failures on the installed Debian and Arch servers: the monthly update and the backups cut off as by a power cut (also while the new app versions start), a drive unplugged and plugged back, the HDD filled up, and Linux reinstalled with the drives put back. What they found, and fewer backups kept:

### Added
- **The server comes back by itself when a drive returns.** When the SSD or HDD disappeared while the server ran (unplugged, a loose cable, a USB case that reset), Docker and every app stopped, as they must, so nothing is written in the drive's place. But when the drive came back, a dead mount stayed behind and everything stayed down until someone restarted the PC. A new service (*nekoserver-drive-return*, installed by the server-OS step) now runs whenever either drive appears: it releases the dead mount, mounts the drive again, checks that both drives are the right ones, and starts Docker, the shared folders and the home gateway again. The dashboard's "drive unavailable" alert says so.

### Changed
- **Fewer backups are kept: 7 nightly, 4 weekly, 3 monthly.** The nightly app and settings backups keep the newest 7 (was 14) and the weekly Immich database copies the newest 4 on the SSD and the HDD (was 8; the USB drive already kept 4); the monthly snapshots stay at 3. A settings file made from an earlier template still holds 14 and 8 without anyone having chosen them: setup moves those to 7 and 4 (and says so in its log), so older backups beyond the new counts are deleted after the next successful runs. A number you set yourself is kept. To keep more, set `keep_snapshots` under `app_backup` or `host_backup`, or `database_keep` under `photos`, in `my-config.json`.
- **Unfinished monthly snapshots are deleted too, once newer ones replace them.** A monthly run cut off by a power cut or a restart (or one whose restore test failed) leaves a snapshot of nearly full size on the HDD, and retention never deleted those, so each such night took its share of the HDD for good. Now one is deleted once `keep_snapshots` (3) complete snapshots newer than it exist, just as a complete snapshot of its age would be. Newer unfinished ones, the run in progress and folders the worker did not create are kept, as before. When the HDD is too full for a monthly run, its message lists the unfinished ones still kept, with their size.

### Fixed (every Linux)
- **A media drive in a USB case, or an SSD, no longer leaves setup waiting on you.** The HDD power-saving service sets only internal spinning SATA disks, and failed on every other drive at every start: setup listed "No-sleep and log limits" under *Still needs you* for good, and the dashboard showed "Drive power settings has stopped with an error", with nothing anyone could do about it. A drive in a USB case, an SSD, a virtual disk or an encrypted, LVM or RAID device now keeps its own power settings: the service ends normally and says why, and setup shows that line and goes on. A drive that refuses the setting is still reported.
- **Docker keeps its start guard when an earlier release is tidied away.** After an upgrade, setup removes the runtime copies of earlier releases that no service uses any more. It never looked inside drop-in folders, where Docker's start guard is named (`docker.service.d`), so a setup run without the Docker step (only the shared folders, say) right after downloading a new release could remove the guard Docker starts with: after the next restart Docker, and every app with it, would not start. Drop-ins are read now. The tidy-up also ran only when every step had passed, so a server with a step still pending (Tailscale not signed in, say) kept every earlier release's files for good; it runs after every setup run now, still removing only what nothing names.
- **A second restore test names the first one.** A restore test is left running for you to check; running another on the same port said only "Restore-test port is already in use". It now names the earlier test, gives the exact command that stops it, and mentions `--port`.
- **A run cut off by a power cut says so.** After the resume service had put things right, the dashboard showed the monthly job, the nightly app backup or the settings backup as failed with no reason. Each now says it was cut off and that what it had stopped was started again; the backups add that the earlier backups are kept, and the monthly job says at which point it was cut off (taking the snapshot, testing it, installing the updates), that the apps run their earlier versions, and that the next run tries again.
- **Setup run again after a monthly update starts the apps.** The monthly update pins each app to the exact image it tested (by ID), and since 0.28.11 setup downloads an app's images before starting it; an image cannot be downloaded by its ID, so every later setup run failed the media, photos and Nextcloud steps with "pull access denied for sha256, repository does not exist". Setup now downloads only images that have a name, checks that a pinned image is still on the PC, and says how to get it back if not.
- **Setup on a reinstalled Linux says how to take the apps back.** With the SSD of an earlier install put back after reinstalling Linux, setup stopped at the Docker step with "...is not empty; refusing to adopt existing Docker data without migration verification" and nothing about what to do. It now says the SSD holds an earlier install's apps and names the reattach steps in RECOVERY.md and their command. RECOVERY.md named a `recovery-config.json` that nothing creates; it now names the settings file and the copy setup keeps on the SSD. Reattaching no longer says it supports Arch only: Debian and Ubuntu were already allowed. And the Docker version that reattaching requires is now kept current by the nightly app backup: it was recorded only when setup ran, while the OS's own updates move Docker on, so after a reinstall the steps could ask for a Docker version the server had stopped using months before. A newer Docker than the recorded one is now accepted too, as a freshly installed Linux usually brings one (the OS's own updates move Docker on over the same store all the time); an older one is still refused, and after the takeover the record names the Docker now running.
- **The home gateway keeps its certificates when Linux is reinstalled.** Tried end to end: the installed server was moved to a freshly reset Debian with the same drives. The gateway refused its own certificates on the SSD ("Persistent TLS-state owner differs; preserve files and plan recovery manually"), because the new Linux's caddy account had another number. Setup now hands them to it when NekoServer itself gave them the old owner and no account on this PC has that number, so phones that trusted the server keep doing so; any other owner is still left alone, and the message names it and the command to use. RECOVERY.md also says how to read the settings copy on the SSD without writing to it, and what a reinstall asks for again (dashboard PIN, Samba and backup passwords, Tailscale).
- **The app-accounts step waits for Docker.** With Docker not running (on a reinstalled Linux, before the reattach), it asked to finish each of the 11 apps by hand, which could not succeed, and the next run asked again for each one. It now waits for the Docker step, like the app steps.
- **Backups made while the clock was wrong no longer crowd out the real ones.** Backups are named after the time they were made, and retention keeps the newest by name. One made while the server's clock ran a day or more ahead looked newest until the clock caught up, possibly years later: the nightly backups kept only the one just made besides it, and the monthly snapshots lost their history the same way. Such a backup now counts as the oldest (it was made before the clock was put right), and the log names it and says to check the clock.
- **A full drive says so on the dashboard.** From 97% the alert read "Media HDD is filling up: Review free space before uploads or backups", even with the drive completely full. It now says the drive is almost full, what stops (on the HDD downloads, the nightly backups and the monthly snapshot; on the SSD the apps themselves) and how to free space.
- **The nightly settings backup names the drive and the space it lacks.** A full HDD failed it with "Insufficient snapshot space"; it now names the HDD, the free and the needed gigabytes, and the reserve setting (`host_backup.minimum_free_gb`).
- **The shared-folders step shows why Samba did not start.** When `systemctl enable --now` failed, the step's message was systemd's "Created symlink …" notice; it now shows the failure itself ("Job for smb.service failed …").

### Fixed (Debian / Ubuntu)
- **The nightly settings backup runs on Debian and Ubuntu: winbind is switched off.** Their `samba` package also installs and starts `winbind`, which NekoServer's standalone shares never use, and the settings backup refused to run beside it ("Writer active or process probe failed"). Setup now keeps winbind from starting when it installs Samba, and the shared-folders step switches it (and nmbd) off on a server already set up, once Samba's settings are NekoServer's own. The backup's refusal names the program it found and how to stop it.
- **The nightly settings backup works on Debian and Ubuntu.** Two of the system files it keeps, `/etc/vconsole.conf` and `/etc/default/locale`, are links there, and a linked file was refused ("Symlink path refused"), which failed the whole backup every night. A linked file is now kept as a link, as links inside a folder already were; and the refusal, where it still applies, names the path.
- **The dashboard lists Samba once on Debian and Ubuntu.** There `smb.service` is another name for `smbd.service`, and the dashboard listed (and alerted about) the shared folders twice.

### Fixed (from code review)
- The Docker version check reads version numbers with a bounded pattern, so a long run of digits can no longer make it backtrack for a long time; the Samba service-state parsing uses a dict comprehension.

### Upgrade notes
- The bundled runtime was rebuilt for this release.
- Run `sudo bash install.sh` once after upgrading: the server-OS step installs the new drive-return service, the shared-folders step switches winbind off on Debian and Ubuntu, and the backup counts still at the earlier defaults (14 nightly, 8 weekly database copies) move to 7 and 4.

## v0.29.0 — 2026-10-23

First run of the installer on real Debian 13 and Arch systems (under WSL, with three loop-device drives). What it found:

### Fixed (every Linux)
- **The Tailscale sign-in link is shown.** The link comes from Tailscale's control server, which takes a few seconds on the first contact; setup waited 3 seconds and then said "No authorization link available. Run sudo tailscale up in another terminal window". It now waits up to 15 seconds, so the sign-in page opens as the step says.
- **A busy image registry no longer fails the app steps.** Setup downloads the images of a dozen apps in a row, and the registry answered some with "toomanyrequests" (it limits requests from one address), which failed the media step (Prowlarr) and the photos step (Immich) on the first run. A download refused for that reason, or cut off by the connection, is now tried again after a wait (30 s, then 1, 2, 4 and 8 minutes), and the log says so, with the registry's own reason. Other download failures still stop the step as before.
- **Sonarr, Radarr, Lidarr and Prowlarr get their account on the first run.** Setup gave each its sign-in settings and login, then checked the login at once; the app applies new sign-in settings only after a restart, so the check found no sign-in page and reported "not verified (identity/administrator check did not match)", and the next step asked you to finish every one of them by hand. Setup now restarts the app after giving it the login and waits for it to answer before checking.
- **Sonarr, Radarr, Lidarr and Prowlarr logins are verified.** After signing in with the saved login (which worked), setup proved the session with an API call; since Sonarr v4 the API wants its key even with a signed-in session, so every check ended "not verified (HTTP 401)" and the login step asked you to finish each app by hand. The session is now proved on the page the app itself loads after sign-in.
- **qBittorrent gets its account.** qBittorrent 5 answers a good login with an empty reply instead of "Ok.", so setup took every login for a failure, including the one with the temporary password from the app's log, and gave up ("identity/administrator check did not match"). Setup now goes by the session cookie the app sets.
- **Seerr gets its account, also when setup is run again.** Two things stopped it: once an earlier run had linked Seerr to Jellyfin, every later run sent the Jellyfin address again and Seerr refused it ("Jellyfin hostname already configured", HTTP 500); and Seerr 3.5 no longer gives the email in its sign-in answers, so setup took its own login for someone else's ("identity/administrator check did not match"). A linked Seerr is now signed into with the Jellyfin login alone, and the signed-in user is checked on Seerr's own account page.
- **Connecting the apps no longer waits three minutes for apps that are up.** The onboarding probe follows no redirects (since 0.28.8), but took an app's redirect to its sign-in page for "not answering", so it waited the full `onboarding.wait_seconds`, then reported every app but qBittorrent as "Startup wait ended; still unavailable" and `http:` needs_setup. A redirect, or a request to sign in, now counts as the app being up.
- **Prowlarr's indexer list is read whole.** The connector read at most 3 MB of an app's answer; Prowlarr's indexer catalogue is larger, so choosing indexers ended with "indexers: incomplete (Expecting value: line 108710 ...)". Up to 64 MB is read now, and a larger answer is named as such.
- **The connector signs into qBittorrent 5** (the same empty-reply and cookie-name change as above), so Sonarr, Radarr and Lidarr get their download client instead of "download clients: incomplete (qBittorrent authentication failed)".
- **Sonarr, Radarr and Lidarr get qBittorrent as their download client.** The connector set a field named `category`; the apps call it `tvCategory`, `movieCategory` and `musicCategory`, so every app ended with "unsupported schema field category; needs manual configuration".
- **Setup run again keeps the Prowlarr links it made.** Prowlarr masks the stored API key in its answers, and the connector compared it with the real key, so a second run reported every link as "existing connection differs; review in Prowlarr". The addresses are compared now; the key was checked when the link was made.
- **Jellyfin 12 accepts NekoServer's key again.** Jellyfin 12 no longer reads an API key from the `X-Emby-Token` header alone, so the library check ended "Jellyfin no longer accepts NekoServer's key (it was revoked or replaced)" and Seerr's library check failed with it, although the key was fine. The key is now sent the way Jellyfin 12 wants it (in the MediaBrowser Authorization header).
- **A rebuilt runtime of the same version says what to do.** When a release's runtime or dashboard files were rebuilt after that release was installed (as happened in this repository's history), every step that deploys them stopped with "Existing native runtime differs; custom file preserved". The message now names the file and says how to move the old copy away.
- **The monthly snapshot and update run on a server that is set up.** The runtime's own check of the media apps (the dashboard's "media" readings and the gate before the monthly update) had the same two mistakes as the connector, qBittorrent's category field name and Prowlarr's masked key, so Sonarr, Radarr, Lidarr and Prowlarr always read "needs setup" and the monthly job refused with "Live automated media connections are not ready". Both are read as the connector now reads them.
- **No indexer no longer stops the monthly update.** Choosing an indexer is optional (it needs an account with a provider); without one the apps cannot find requests, but they, their backups and the monthly update work. A missing indexer is now noted in the media report instead of counting as "needs setup" for the app.
- **The recovery restore test can be opened.** The restored Immich ran on a Docker "internal" network, for which Docker publishes no port, so it never answered at its test address (http://127.0.0.1:2284/) and the test failed although the import had worked. The test network is now an ordinary one without IP masquerading: the address works from this PC, and the restored app still cannot reach the internet or the other apps.
- **The recovery restore test gives the restored Immich 10 minutes to answer.** It allowed about 2 to 5 minutes; a freshly imported Immich starting next to every other app took longer, and the test ended "Isolated application did not become HTTP-ready" although the import had completed. The message now names the address and the commands that show what the restored app is doing.
- **Docker is started again after earlier failed starts.** When Docker had failed to start a few times before setup ran (its start guard missing after a drive problem, say), systemd refused the setup's own start with "start of the service was attempted too often" and the Docker step failed although everything was in place. Setup now clears that count before starting Docker.
- **A new release can change how Nextcloud's containers run.** The Nextcloud step compared the whole container definition with the installed one, so any change a release made to it (such as the cron fix below) stopped setup on an existing server with "Nextcloud's settings in my-config.json changed since it was installed". It now compares the settings that feed the definition (image, administrator, trusted hosts, public address, drives); with those unchanged, the new definition is written and applied.
- **The monthly snapshot and update go through with Nextcloud.** Nextcloud's cron container is built from the Apache image, whose stop signal is Apache's graceful SIGWINCH; crond ignores it, so stopping the apps for the monthly snapshot killed the container after 60 seconds (exit code 137) and the update was refused ("Unclean application shutdown"). It is now stopped with SIGTERM, through an init process, and stops at once. Setup run again rewrites the container; the nightly app backup is not affected.
- **The monthly snapshot's restore test can reach the restored apps.** Like the recovery restore test, it ran the restored apps on a Docker "internal" network, for which Docker publishes no port, so the health check ended "Private health port required". The test network is now an ordinary one without IP masquerading: the ports work on this PC, and the restored apps still cannot reach the outside.
- **A monthly run that runs out of night is "done in part", not failed.** When the snapshot and its restore tests took until the end of the night window, the job deferred the app updates (by design) but reported a failure, so the dashboard showed a failed monthly job and an alert went out although every backup was complete. It now records the run as done in part, with the updates named as what was left for the next run.
- **The monthly snapshot's restore test accepts Seerr.** Its probe asked Seerr's status, which makes Seerr ask GitHub whether an update exists; on the test network (no way out) that hangs, and the probe timed out ("curl exited with 28"). The probe now reads Seerr's public settings, which need nothing from outside.
- **The monthly snapshot's restore test accepts qBittorrent.** The restored qBittorrent answers on a port chosen for the test, and qBittorrent refuses a request whose Host header carries another port than its own (401), so the test failed on it ("curl exited with 22"). The probe now names qBittorrent's own port in the Host header.
- **The monthly snapshot's restore test accepts Immich.** The test copy of Immich's definition gained a `volumes: null` entry for its Redis (which has none), and Docker Compose refused the file ("services.redis.volumes must be a array"), so the monthly job failed after taking the snapshot and the apps stayed stopped until the resume service ran. A service without volumes is left as it is.
- **The monthly update names the app that did not stop cleanly.** "Unclean application shutdown; update refused" now says which app and project, whether it was still running, killed after 60 seconds or out of memory, and the command for its log.
- **The monthly update says which drive is short of space and by how much.** "Not enough space for backup and verified recovery" now names the drive, the free and the needed gigabytes, and the reserve setting (`maintenance.minimum_free_gb`).
- **Shared folders and the USB copy wait for the steps that make their folders.** When Docker could not start (so the media and photos steps did not run), the shared-folders step failed with "Share directory missing or unsafe: …/library" and the USB copy with "Archive folder missing", hiding the real cause. Both now say they are waiting for the media or photos step. A share folder you named yourself must still exist, and the message says how to take it out.
- **A chosen drive that is missing says what to do.** "Configured data_ssd UUID not present or not supported" now says which drive is not connected and, for a drive that was replaced, which line to take out of my-config.json so setup asks for the drive anew.
- **A failed command's message is cut at a line, not mid-word** ("rror toomanyrequests").
- **The HDD power-saving service says why it did not start.** "HDD policy rerun failed; inspect the managed service" now carries the service's own reason (for example that only an internal rotating SATA HDD is supported, as on a virtual disk), says that setup goes on without it, and names the log command.
- **The finishing screen never stops on the dashboard PIN file.** Its folder is root-only; shown without root, the screen crashed with "Permission denied". It now says the PIN state is unknown without root.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (its Jellyfin check sends the key the way Jellyfin 12 wants it).

## v0.28.11 — 2026-10-22

### Fixed (every Linux)
- **Downloads during setup say why they failed.** Finding the current Immich or Nextcloud release, and fetching Immich's compose file, ended with a bare "<urlopen error …>" when offline, "HTTP Error 403" when GitHub was limiting requests from the address, or "HTTP Error 404" for a release that is gone. Each now says which it is and what to do (connect to the internet; wait an hour; try later).
- **A slow internet connection no longer fails the app steps.** The apps' images (several GB for Immich) had to download within the 15 to 30 minutes allowed for starting an app, so on a slow connection the step failed with a timeout. The images are now downloaded first, with up to four hours, and the apps started afterwards; a download cut off with Ctrl+C goes on where it stopped next time. The log says when a download is running.
- **The phone setup page could not be made: the steps say so.** When the QR-code page failed to write (no qrencode, a read-only folder), the first phone step still said "A page with QR codes opened on this PC". It now says the addresses are shown app by app instead, and the log says why the page was not written.
- **The apps get three minutes to answer on their first start, not one.** Sonarr, Radarr and Lidarr set up their databases the first time they start, which can take longer than the 60 seconds the account and onboarding steps waited; both then reported "needs setup" for something that would have solved itself. The default wait is now 180 seconds (settable up to 600 in `onboarding.wait_seconds` and `accounts.wait_seconds`); the wait ends as soon as the apps answer.
- **A home-address port already used by another program: setup takes a free one.** The home HTTPS addresses use ports 8442 to 8447; when another program on the server had one, setup stopped with "LAN gateway address/port unavailable". It now takes the next free port from 8450-8499 for that app, says so, and keeps the choice in `"lan_ports"` under `"gateway"` so the address never changes later. The app menu page, the gateway, Nextcloud's trusted address, the finishing screen and the acceptance check all use the chosen port. The Tailscale addresses are not affected (they listen on the Tailscale address only).
- **The dashboard's port already used by another program: setup takes a free one and checks the page answers.** With port 8787 taken, the dashboard service restarted in a loop while setup reported the step as done. Setup now takes the next free port from 8788-8799, writes it to `"port"` under `"dashboard"` and says so; everything that shows the address (the app menu entry, the finishing screen, the Tailscale proxy) follows. After starting, setup waits up to 30 seconds for the page to answer and otherwise fails the step with the command that shows the service's log.
- **No second, manual sign-in check when the logins were just verified.** Before giving the apps their private addresses, setup opened every app in the browser and asked you to sign into each and confirm, although the accounts step had verified every saved login through the apps' own APIs a moment earlier. When every selected app's login is verified, that confirmation is recorded by itself; the manual check stays for logins that are not.
- **Two mounts stacked on one folder no longer confuse setup or the backups.** When a drive folder had been mounted twice (by hand, or a desktop automount on top of NekoServer's), `findmnt` lists both, and setup read the two lines as one answer: the Docker step said "Data root must itself be a mountpoint", the storage step "Wrong filesystem already mounted", and the backup guards refused with "identity mismatch". Every check now looks at the mount in effect (the top one), in the installer and in the backup program alike.
- **A failure while setting up the Tailscale addresses says what failed**, instead of "inspect the pending journal and current Serve routes locally".
- **A server without a desktop skips the TV and desktop-shortcut steps.** On a PC with no graphical session installed, the TV step asked whether a TV is connected and the shortcut step wrote shortcuts nobody could see. Both now report "not available on this system" instead.
- **An app login that could not be verified says why.** The setup log said only "pending; saved credentials preserved, no success claimed". It now gives the reason (the app did not answer, a wrong saved password, and so on), never the password. A wrong saved password for an app that already has an account now says to run `sudo python3 account-setup.py` and choose `c` to enter the real login.

## v0.28.10 — 2026-10-22

### Fixed (every Linux)
- **An app added later gets its login asked before it starts.** `sudo bash install.sh --module media --apply` (or `--module photos`) started a newly added app without choosing its login, so the next setup took the app for one already set up ("Existing app data: enter the current login") although nobody had ever made one. Both steps now choose the logins first, as Nextcloud already did.
- **A new home address from the router is asked again instead of failing.** When the router gave the server another address, LAN folder sharing and the home HTTPS addresses failed on every setup run with "Configured LAN address/subnet is not on an active physical LAN interface". Setup now says the address changed and asks for the home network again (without a terminal, it says to run setup in one).
- **Docker already used on this PC: setup says what to do.** It stopped with "use separate migration script" or "manual migration required", but no such script or guide existed. The message now names the folder Docker uses and points to a new section in STORAGE.md with the steps. Existing Docker data is still never moved or deleted automatically.
- **The Docker recovery checkpoint says why it wasn't saved**, instead of a fixed "Verified classic overlay2 Docker checkpoint still required".
- **Picking the drives: a typo is asked again, and "no drive" says why.** A wrong number, or a mistyped name at "Type sdb1 to confirm", ended the storage step (and with it the whole setup), and the USB backup picker did the same. Both now ask again (Enter still stops). When no drive can be used, setup lists each drive it found and why: formatted NTFS/exFAT/FAT (with how to format it as ext4), or already in use at another folder (with how to unmount it). The system disk is never listed.
- **Opening a setup page never installs a browser.** When Firefox wasn't installed (a Chrome or Chromium user), each sign-in page installed it first; on Ubuntu that is the Firefox snap, a large download in the middle of a step. Pages now open in the browser you already have.
- **The gateway and Tailscale steps say what failed.** "Gateway command failed; inspect local setup and HTTPS permissions" and "systemctl failed; inspect the local service/package status" now name the command and its own error line.
- **A drive you already mount from /etc/fstab: the message says what to do.** "Conflicting existing fstab entry" now shows the line, explains that NekoServer mounts the drive itself (with options that let the PC start when a drive is missing), and says to take the line out and unmount the drive.
- **Docker's or Tailscale's repository key can't be downloaded: the reason is named.** Without internet, setup ended with a bare "<urlopen error …>"; on a brand-new Ubuntu release the makers don't package for yet, with "HTTP Error 404". Setup now says which it is and what to do.
- **Your own smb.conf no longer blocks shared folders.** On a PC where Samba was set up by hand before, setup said only "refusing to alter it. Review manually." It now says how to move the file aside, or how to keep your own shares as well: add `include = /etc/samba/nekoserver.conf` to your `[global]` section, and setup accepts the file as it is.
- **Shared folders and the TV keep their account.** Both took "the person who ran sudo" on every run, so setup run later by another administrator (or with sudo from a second account) silently moved the shares to that person and set the TV up for them. Both now keep the account chosen the first time; `networking.samba_user` and `tv.user` name another on purpose (settings table in README.md).
- **A firewall that is on: the message names the ports.** It said "allow your home network to reach Samba (port 445) and the home address (gateway port)"; it now names ports 8442-8447 and gives the ufw command, and says Tailscale needs no rule.
- **A command that fails inside a step is reported with its own words.** The summary said "Command '[…]' returned non-zero exit status 1"; it now says which command failed and what it printed (or how long it ran before timing out).

### Changed
- **Files of earlier releases are tidied up.** Each release installs its own copy of the runtime in five places on the system disk and one on the SSD, and kept them for good (20 MB per release). When a setup run has finished, copies that no service uses any more are removed, and release bundles older than the two newest go too (Docker's start-guard folder included). The current release, and any folder a service still points at, are never touched.
- Sonar: two exception tests make a single call inside `assertRaises`.

## v0.28.9 — 2026-10-22

### Fixed (every Linux)
- **Setup runs again after the PC's timezone changes.** The media apps' settings files carry the timezone, and setup replaced one only when it matched what the current settings would write. With `"timezone": "auto"` (the default), setting the PC's timezone after setup made every later run fail the media step with "has local edits or different settings". Setup now keeps a checksum of each file it writes (`.neko-written` next to it), so it recognises its own unedited file whatever changed (timezone, a drive, the graphics chip) and replaces it after keeping a copy. Files from earlier releases are recognised when only the timezone differs. A file changed by hand is still left alone, and the message says how to get a fresh one. Changing `media.uid`/`gid` is still refused, now with a clear message: Navidrome and Seerr couldn't read their own settings and music as another user.
- **The drive space check no longer reads every photo when setup runs again.** On a re-run the result is only shown, yet the 4-weekly checksum comparison of the USB copies could read the whole photo archive on both drives (an hour or more on a big library). Re-runs now compare by size and date; a new install still checks in full.
- **Phone alerts: a topic set in my-config.json gets its access token, and can be changed.** With `notifications.endpoint` set in the settings, setup never asked for the token, so a protected topic refused every alert. Changing the topic later failed the step on every run. Setup now asks for the new topic's token and, when alerts already go elsewhere, asks you to confirm the switch. Without a terminal, alerts keep going to the earlier topic and setup says how to switch.
- **A guided setup without Navidrome goes ahead.** Taking Navidrome out of `media.services` made the whole setup refuse to start ("Music setup requires navidrome"). The music step now says there is no music player to set up; the music backup still keeps Lidarr's music.
- **"yes" means yes when adding media sources.** The source questions accepted only `y`: typing `yes` added nothing, and for "Copy this folder…?" it meant no, without a word. Both now take yes/no (Enter = no) and ask again otherwise; Ctrl+D keeps the sources added so far.
- **A typo in the media connector's lists is asked again.** A number outside the list (choosing an indexer or Lidarr's profiles) failed the step, and onboarding then stopped setup. It is now asked again (Enter or Ctrl+D skips). Ctrl+D elsewhere in the connector stops it cleanly instead of with a Python error.
- **A mistyped Jellyfin password during library setup asks you to try again**, instead of failing onboarding with "rerun after checking the service". (Only when saved app accounts are turned off.)
- **Too old a Python says what to do.** On a system based on an older release (Linux Mint 21 is Ubuntu 22.04), install.sh said "bring the host up to date", which doesn't bring Python 3.11. It now names the version found and the releases that have 3.11.

## v0.28.8 — 2026-10-22

### Fixed (every Linux)
- **Nights with Steam open can't delete the last backup of your Steam saves.** Snapshots made while Steam was open (without its files) counted towards `keep_snapshots` like any other, so a few such nights retired the last snapshot that had them. The newest snapshot with Steam's files is now kept until a newer one has them.
- **A restart cut off part-way is finished only when no backup or update needs the apps stopped.** At start, the control service started what an interrupted restart had stopped right away, without the shared lock or the check for an unfinished backup or update. It now waits for both, as a restart from the dashboard does, retrying every 30 seconds. Its record also moved from `/run` to `/etc/nekoserver-control`, so it survives a restart of the computer.
- **Setup no longer says "NekoServer is ready!" when the first checkup found problems.** The wizard ignored the checkup's result. A backup that finished but left something out (Steam open, say) counted as done, and checks still waiting for setup weren't listed. The checkup now reads each backup's own report (done, done in part, or did not finish) and lists every check that didn't pass. The finishing screen and the exit code include it.
- **"Restore newest" never takes a file of its own for an older version.** With a recorded version of `report.txt`, an older-looking `report.neko-20250101T120000Z.txt` saved in its own right was still treated as a version of it, and only one file came back. A dated copy now counts as a version only when the backup recorded it, or its note names it as the current copy. Older unrecorded versions come back as files of their own.
- **The unencrypted password list is checked before it is restored.** Taking it out of a monthly snapshot made without a backup key skipped the snapshot's checksum, so a changed archive gave changed passwords. `data.tar` is now checked against its recorded checksum first.
- **The monthly Nextcloud check only removes its own test files.** A test file left by a cut-off check was cleaned up by name prefix (`neko-maintenance-…`), which could match a file of yours. Each test file's exact name is now written down before it is made. Only those are removed, and only while they still hold what NekoServer wrote.
- **Btrfs drives mount the same tree after a restart.** A Btrfs drive already mounted with a subvolume (`subvol=@data`, say) got an fstab line without it, so a restart mounted the filesystem's default tree instead and the apps' files looked missing. The subvolume is now remembered in the settings (`storage.<drive>.subvolume`), written into fstab, checked after mounting, and part of the drive identity every backup checks.
- **TV setup finishes on KDE and XFCE.** The step asked for a GNOME power setting that other desktops don't have, and stayed "needs setup" although sleep was already blocked system-wide by the server-OS step. The system-wide block now counts on every desktop; GNOME's own setting is still switched off where it exists.
- **Nextcloud on its own gets its password step.** `--module nextcloud` failed with "Complete the account_credentials prompts before Nextcloud setup", because that step was only reached through the full and cloud profiles. Nextcloud now depends on it.
- **Repairing accounts leaves switched-off apps alone.** Running only the accounts step tried every login ever saved, including apps you had since switched off (whose containers are gone), and then asked you to finish setting them up. It now works on the apps set up in the settings; the other logins stay saved for when those apps come back.
- **A drive under /home is refused before anything is installed.** Such a mount passed the settings check, but NekoServer's services (dashboard, gateway, alerts) run with systemd's ProtectHome and can't see `/home`, `/root` or `/run/user`. The message now says to mount it under `/srv` or `/mnt`.
- **The HDD power setting works on a Btrfs drive.** For a Btrfs subvolume, the mount source reads `/dev/sdb1[/media]`; the drive-policy service took the whole text for a device name and refused it ("Simple physical device path required"), leaving the server-OS step unfinished. The device is now taken from before the bracket; the identity checks stay.
- **A PIN typed in another script's digits asks again instead of failing the step.** Setup accepted digits such as `١٢٣٤٥٦` (Python counts them as digits), the control service refused them, and the dashboard step failed. Setup now takes 0-9 only, and a PIN the service refuses is asked again.
- **Setup on a server that is already set up:**
  - **Shared folders follow your settings.** A share added, Immich switched on, write access, or another account made the Samba step fail for good with "Existing Samba config differs". NekoServer's own share file is now rewritten; only a file someone else wrote, or widening Tailscale-only sharing to the home network (confirm with `"allow_tailnet_to_lan": true`), stops setup.
  - **`my-config.json` stays yours to edit.** The first setup run saved it as root's (readable by root only), though the guide says to edit it and run setup again. It keeps its owner now.
  - **Changing `data_mount` works.** The shipped settings also carried `"persistent_root"` under `"docker"`, which had to match, so the edit the guide invites made setup refuse to start. The line is gone from the template (Docker always uses the app SSD), and an old settings file with it gets a message that says what to do.
  - **The gateway list follows the apps set up.** Left as shipped, `"services"` under `"gateway"` names every app, so a server without Immich or Nextcloud failed both gateway steps. The shipped list now follows your apps; a list you edited is used as it is, and an app in it that isn't set up is named.
  - **A Tailscale address failure says why.** With MagicDNS and HTTPS already on, a failure to set up the addresses (an app not running, say) sent you to the DNS settings page over and over without the reason. The reason is reported, and the step waits for you. Checks in every guided step now show the error they hit.
- **Setup messages and prompts:**
  - **Docker Compose failures say why.** Immich, Nextcloud and the server-OS step reported only "exit status 1"; the command's own message is in the log now.
  - **A mistyped Samba password is asked again** (up to 3 times) instead of failing the shared-folders step.
  - **A wrong number at the home-network question is asked again**; three wrong ones (or Ctrl+D) leave the choice for next time.
  - **Enter at the USB-drive question skips it, as offered**, instead of failing the step; Ctrl+D does the same.
  - **Choosing no backup key (three mismatches) still installs the monthly update**; its snapshots keep the password files unencrypted until a key exists, as the message says.
  - **Ctrl+D at any question** is recorded with a reason instead of a blank one; Ctrl+C while packages install ends with a short message, not a traceback.
  - The timezone message says when the PC's timezone couldn't be read and UTC is used; the dry-run messages show the configured backup times; "Docker: not installed yet" is no longer shown when Docker is installed but not started; an NVIDIA-only PC without `lspci` gets the NVIDIA explanation; a bundled copy that differs, and a changed Nextcloud setting, say what to do.
- **Timezone from `/etc/timezone` too.** On Debian and Ubuntu images where `/etc/localtime` is a copied file rather than a link, the PC's timezone couldn't be read and every backup silently ran at UTC times. `/etc/timezone` is read now, and one-word zones such as `Japan` or `CET` are accepted.
- **install.sh:** too old a Debian or Ubuntu (Python 3.11 needs Debian 12 or Ubuntu 24.04) is refused before apt runs, with the release named; free space is measured in MB (df rounded 4.1 GB up to 5); dpkg never asks about an edited settings file; the message after a kernel update no longer says "nothing else was changed"; a network timeout or HTTP error while repairing repositories is reported, not a traceback; the install time limit in the message matches the real one.
- **Health-check probes during onboarding** go to the apps directly (no proxy, no redirects), so a proxy kept by sudo can't make every app look down.
- **The Docker storage guard check** accepts a `data_mount` with a trailing slash; the recovery checkpoint no longer fails on a settings file without `media.uid`.
- **Switching Immich off removes its photo schedules.** Its weekly photo and database backups stayed scheduled and ran against the stopped Immich. They are now stopped and removed (one you wrote yourself is kept). The USB copy of Nextcloud's files keeps its own schedule.

### Changed
- Code tidied after the 0.28.7 review (no change in behaviour):
  - named constants for the photo archive's default folder and the encrypted password list's file name;
  - simpler parsing of Debian dependency entries;
  - plainer code for the graphics-device decision;
  - single-call exception tests.
- Version 0.28.8; the release folder is now `nekoserver-v0.28.8`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.28.7 — 2026-10-22

### Added
- **First checkup and backup at the end of setup.** Once every step has finished, the wizard runs the app health check and each backup you set up straight away, instead of waiting for the first night (or the first Sunday for the USB copy), then checks the whole server and saves the report for the dashboard. It names any backup that didn't finish (with the command to see its log) and any check that needs a look. Ctrl+C stops it; the backups then run at their usual times.
- **Desktop shortcuts on every Linux** (new step *Desktop shortcuts*): the dashboard, the web browser, Steam (if installed) and each app that was set up, on the desktop and in the app menu. Shortcuts NekoServer made earlier are brought up to date; ones you made or changed are kept. Before, only the TV step (Arch only) made a few.
- **The finishing screen says whether a dashboard PIN is set**, and the welcome screen asks you to have one ready.

### Changed
- **Steam Big Picture no longer opens by itself at login.** The `autostart_big_picture` setting is gone, and the autostart an older version added is removed (one you made yourself is kept). Big Picture is still a shortcut.
- **A new dashboard PIN has 6 to 8 digits** (a 4- or 5-digit one chosen before still works). After five wrong PINs changes lock for 5 minutes, and **each further five lock them twice as long** (up to a day). Before, the 5-minute lock started over each time, so a 4-digit PIN could be guessed in a few days.
- **Close app asks first**, like Force close. It sends Linux's ordinary "please quit" signal: many apps save or ask, but some quit straight away, so unsaved work can be lost. The menu no longer says it is "like closing its window".
- Messages and guides say "terminal" instead of "Konsole": on Ubuntu and Debian it is called Terminal.

### Fixed (every Linux)
- **Drives get 90 seconds to appear at startup** instead of 15. A big hard drive, or one in a USB case, could take longer; the HDD then wasn't mounted, and Docker and every app stayed stopped until someone stepped in. Existing installs get their drive lines updated; your original `/etc/fstab` backup is kept.
- **The dashboard keeps updating when the app SSD can't be written.** A full or read-only SSD made every reading fail, and the page kept showing the last, healthier one. Readings are published anyway, with an urgent "App SSD can't be written" alert.
- **A full drive reads 100%, not 95%.** The space Linux keeps for itself on ext4 (5%) was counted as free, so a drive full for the apps showed 95% and a "filling up" warning, never the urgent alert.
- **A phone whose clock is off no longer sees "old readings".** The page judged how old readings are by the phone's clock; a minute off dimmed live readings, a few minutes off showed every reading as old and stopped browser alerts. It now uses the server's time.
- **A service that has stopped is no longer green.** Docker waiting for a missing drive (or any service that runs all the time) showed "Starts by itself" in green when it wasn't running. It now shows *Not running* and raises an urgent alert; "recovered" is sent only once it runs again.
- **A backup cut off by a power cut no longer shows "Running" for days.** Its report still said running; now the collector sees its service has stopped and shows it as stopped part-way.
- **A health check made after an app started counts.** Docker's "Up 5 minutes" is rounded down, so a failed check from 5½ minutes ago could be discarded as older than the app's start. The exact start time is used now.
- **An app check report dated in the future** (the clock was wrong when it was written) is no longer counted as current.
- **The dashboard's web server restarts itself after a crash** in one of its workers, instead of slowly running out of workers.
- **Setup no longer gives up on the control service while it finishes an app restart.** Setup waited 60 seconds; the service may take up to 10 minutes to stop (its unit now allows 600 s), because it first lets an app restart finish: up to two parts, each up to 2 minutes to stop and 2 to start. If the service is ever stopped by force in the middle of one, what it had stopped is started again when it next starts.
- **exFAT USB drives: names kept from earlier weeks count too.** A new `documents/report.pdf` could still merge with an old `Documents/report.pdf` that stays on the backup (it is add-only). The check now includes the names already on the drive and in its ledger.
- **Repair asks when the HDD and USB ledgers disagree.** It trusted the HDD's checksum, replaced the USB copy and called both verified, though the USB copy then failed its own list. Now nothing changes until you choose which copy is right (or keep both); your choice is recorded in both lists.
- **"Restore newest" never merges two separate files.** A file named like a dated version (`report.neko-20261022T120000Z.txt`) but saved in its own right was taken for a version of `report.txt`, and only one came back. The backup now records which file each dated copy belongs to; older backups count a dated name as a version only beside the note naming the current copy, and not when the record says otherwise.
- **Nextcloud's USB backup no longer needs Immich.** With Nextcloud on and Immich off, setting up the weekly USB copy failed ("Archive folder missing"), and it waited for the photo steps. Nextcloud's files then had no copy off the server, since monthly snapshots leave them out. The USB copy now takes whichever of the two is set up, the photo schedule isn't installed without Immich, and the dashboard calls the job *USB copy (photos and files)*.
- **Monthly snapshots made without a backup key keep the app password list.** The job said the password files stayed (unencrypted) in `data.tar`, but `secrets/accounts` (APP-CREDENTIALS.txt and credentials.json) wasn't in it, and no encrypted archive was written either, so the snapshot had no password list at all. It is in `data.tar` now (root-only, and the manifest says it isn't encrypted), a rollback puts it back, and the recovery wizard's *Restore the password list* also offers these snapshots. With a backup key, nothing changes: the list is kept only in the encrypted archive.
- **Adding an app reaches the backups already installed.** After adding an app (setup run again with `--module media`), the nightly app backup and the monthly update kept working from the settings saved when they were installed, so the new app was left out until they were set up again. Both are now brought up to date after every setup run, like the dashboard's and the host backup's.
- **A damaged backup key is no longer reported as a wrong password.** The key copy and certificate stored in each monthly snapshot had no checksum, so a damaged key passed every check and the restore said "Wrong password". Both now have checksums: the snapshot check and retention catch the damage, and a restore says the key copy is damaged and uses this server's own copy of the same key when it has one.
- **Switching Immich off stops it.** With `"deploy_immich": false` after Immich was set up, it kept running while monitoring, backups and monthly updates left it out. Setup now removes its containers (under the lock backups and updates hold, and not during an unfinished monthly update); its photos, database and settings stay on the SSD.
- **A restore can't go inside a backup.** A destination inside the photo archive, the snapshots or the USB drive (or one around them) was accepted, and the restored files became part of that backup and of every later restore from it. Such a folder is now refused.
- **Jellyfin Quick Sync uses the chip that passed the check.** The device was written to Jellyfin's VA-API setting, which Quick Sync doesn't use. Quick Sync now gets *QSV Device*, VA-API *VA-API Device*.
- **Settings an older NekoServer made get their device.** Immich and Jellyfin set up by an earlier release kept choosing a device by themselves, because setup then reported "kept your setting". A setting NekoServer made (its last report says so) gets the device filled in. One someone else made is kept, but on a server with several chips the step says which device to choose instead of counting as done.
- **A second graphics chip of the same make is tried.** Only the first render device of each vendor was kept, so with two Intel chips the second was never tried when the first failed the video check.
- **Debian / Ubuntu: finishing an interrupted package installation follows Debian's rules for choices.** A dependency like `A (>= 2.0) | B` counted as met by any installed A, even 1.0, so an unfinished B that was needed stayed unfinished. A held package (`hi`) didn't count as installed, so an alternative was set up for nothing. Versions are now compared as dpkg does, an unversioned *Provides* never meets a versioned dependency, and held packages count.
- **Leaving Steam open no longer stops the whole nightly host backup.** With Steam (or its web helper, or Wine) running, the backup refused to run at all, so system and Samba settings weren't saved either, on a PC left on for Steam Remote Play. Now everything else is saved, Steam's own files are left out that night, and the run shows as partial with "Steam was open". Steam is never closed for you.
- **Shared folders work on a server without Immich.** The default shares include *Photos* (the photo archive), which only exists with Immich, so Samba setup failed on a media-only server ("Share directory missing"). The default Photos share is now left out without Immich; a share you added or changed yourself must still exist, as before.
- **Monthly update:**
  - The space check no longer turns down a drive with enough room. It counted every Docker container on the server, also ones that aren't NekoServer's, and the same image again for each container using it (20 containers sharing a 1 GB image counted as 20 GB), then asked the SSD for room for images that are saved on the HDD. Now it counts the selected apps' images once each, and each drive for what goes on it.
  - A finished update is no longer reported as failed when reopening Immich or Nextcloud needed a second try, or a power cut came after it was installed.
  - A rollback no longer unpacks the app data twice (once to the HDD for nothing), and it is never cut off part-way by a time limit: before, a large one could be stopped after 6 hours, leaving the apps stopped.
  - The unpacked copy used by the restore test is removed when the test fails, the rollback stages after a rollback, and the failed update's data that a rollback set aside is removed together with that month's snapshot. Before, each of these stayed for good and slowly filled the drives.
  - Nextcloud's check uses a new test file each try and removes one a cut-off try left behind, so one interrupted check can't make every later one fail.
- **Setup:**
  - **Ctrl+C ends setup cleanly** with a short message, and the step it stopped is recorded as stopped (not left "running"), so the next run starts it again. During recovery it tells you to run recovery again.
  - **A settings file missing a drive setting says which one** (and how to fix it), instead of a bare error.
  - **The first setup log isn't kept twice**: it moves to the SSD once the SSD is mounted.
  - **A typo in the outage-monitor or phone-alert address is asked again** (up to 3 times, with an example of the right form) instead of failing the step; a "/" copied at the end is dropped.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.
- Run `sudo bash install.sh` once: it updates the drive lines in `/etc/fstab`, the control service's stop time, the monthly update's time limits and the desktop shortcuts.

## v0.28.6 — 2026-10-22

### Fixed (every Linux)
- **Closing a desktop app reaches all of its processes.** Some apps put their own processes in a group below the app's own (a browser's helpers, a launcher's children). Those were neither asked to quit nor force-closed, and the app could count as closed while they kept running. Every group below the app's is included now.
- **A program started from another app says so.** Firefox opened from a terminal belongs to the terminal's group, so closing it closes the terminal too. The menu now names the group ("Close Konsole", "Konsole and everything started from it") instead of looking like it closes one program.
- **Two restart requests at once can't both start.** The second was refused with a message about a backup running. Only one app restarts at a time, and the message says so.
- **Immich without machine learning, or Nextcloud without its cron container, can be restarted.** Restart app refused with "one of its parts is missing" when an optional part was left out on purpose. Only the app's main container is required now.
- **A restart that can't start every part says so, and tries them all.** If Docker refused to start one part, the parts after it were left stopped and the message blamed stopping. Every part is started regardless, and the result names what to do.
- **A restart is never cut in half by setup.** When setup restarted the control service during an app restart, the service waited 80 seconds, which two parts stopping (up to 60 s each) could exceed. It now waits until the parts are started again (up to 200 s; the service's stop limit is 240 s), and no longer waits while it is merely checking that the app answers.
- **"Not responding" no longer outlives a restart.** The hourly app check from before a restart could label the app as not responding for up to an hour afterwards, even though Docker reported it running and the restart had seen it answer. A check older than the app's current start no longer counts.
- **Setup no longer complains about fans a moment too early.** With fan control switched off, setup looked for fans still held right after restarting the control service, before the service had handed them back. It now gives the service up to 15 seconds.
- **A restore that can't set a file's date still succeeds.** Restoring the saved modification times (new in 0.28.5) failed the whole restore if the filesystem refused a timestamp, after every file was already copied and verified. The restore now finishes and its report says `times_restored: false`.

### Changed
- Version 0.28.6; the release folder is now `nekoserver-v0.28.6`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.28.5 — 2026-10-22

### Added
- **Restart or close apps from the dashboard**: right-click on a computer, like a task manager, or tap the ⋯ button on a phone or tablet (it stands out there, since phones have no right-click):
  - **Server apps** (on *Your apps*, or any of their programs on *Processes*): **Restart app** stops the whole app and starts it again in order, then waits until it runs and answers. Its database and cache keep running: Immich restarts its server and machine learning, Nextcloud its web part and background jobs.
  - **Desktop apps** (opened on the server's own desktop): **Close app** asks it to quit. If it is still running 10 seconds later, the page says so and offers **Force close**, which warns first that unsaved work is lost.
  - The page shows *Stopping…* or *Restarting…*, then the result. A failure says why (it stopped again, its health check fails, it doesn't answer yet) and what to do.
  - **Protected**: databases and caches inside apps, backups, the monthly update, system services, the desktop itself and NekoServer are never stopped from here. Their menu says so.
  - **Every app action needs the PIN, on every device, the server too.** Without a PIN, app controls stay off.
  - **Backups and updates come first.** A restart waits while a backup or the monthly update runs, or while a cut-off one still has to be finished (new error E47). Only one app restarts at a time.
  - Restarts and closes are done by the control service (root), which checks each request itself. The web server still can't stop anything, and closing goes only to processes in a desktop session's own app group.
- **The Apps page shows each app's health.** It comes from the app's own health check: Docker's where the app has one, otherwise the hourly app check that asks it for a page. *Not responding* never comes from processor use alone, because converting a video can rightly use every core.

### Fixed (every Linux)
- **Long file names no longer stop a backup.** Copies were written as `name.neko-part` first, so a file whose name was 246 bytes or longer (255 is allowed) failed. A version of an edit (`name.neko-<date>.ext`) failed from about 224 bytes. The copy in progress now has a short name of its own. Dated versions and current-version notes that would be too long keep the start of the name plus a short code, and the full name is kept in the folder's `.neko-names.json`. The recovery wizard uses it to restore the file under its own name. This affects the photo archive, the USB copies and Nextcloud.
- **The USB drive keeps its checksum records when the HDD's are lost.** The weekly mirror replaced the USB's ledger with the HDD's. With the HDD's ledger gone, that left the USB with an empty one, which no longer said which copy of a damaged file is the good one. Both ledgers are now read and combined; neither loses a record, and a run that fails part way leaves the USB's ledger as it was. Two ledgers that record different checksums decide nothing: both copies are kept and reported. An unreadable USB ledger is set aside, never overwritten.
- **Nextcloud files whose names differ only in upper/lower case** (`Documents/report.pdf` and `documents/report.pdf`) are no longer merged on an exFAT USB drive. exFAT takes them as one name, so the two folders became one and the files looked like versions of each other. The first keeps its place; the others are left out and listed, and the backup shows as incomplete. An ext4 drive keeps them apart.
- **Restores give files their original modification times back.** Host and app snapshot restores set every file to today's date, which confuses synchronisation and tools that compare ages. Saved times are now set again on files and folders. Nightly app snapshots now record them too; host snapshots already did.
- **Immich uses the graphics chip that passed the check.** Setup set the method (`qsv` for Intel, say) but not the device, so on a computer with two chips Immich could pick the other one (an AMD chip with Intel's method) and fail. The tested device is now set as Immich's preferred hardware device.
- **The boot hook that restarts Immich after a cut-off snapshot works from a folder with spaces.** Its command wasn't quoted, so `Neko Server/recover.py` became two arguments and Immich stayed stopped. The paths are now quoted for systemd. The hook uses the installer copy that setup keeps on the SSD, which isn't moved or deleted like a download folder can be.
- **LAN folder sharing finishes on the first setup run.** With `share_mode: "lan"` and automatic LAN settings, Samba said "Needs setup" because only the LAN gateway step chose the home-network address, and that step ran after Samba. Samba and the gateway now share one choice, made by whichever runs first, so sharing folders no longer needs the HTTPS gateway.
- **Nextcloud with server-side encryption is no longer reported as backed up.** With Nextcloud's *Encryption* app on, the weekly USB copy took the encrypted files but not the keys needed to read them (`files_encryption`). The checksums passed, and the copy still could not be read after losing the server. The weekly backup now detects encryption and reports itself as incomplete, saying why. The recovery wizard warns that such files can't be read instead of suggesting an upload. Encryption is off by default.
- **Onboarding finishes with only Navidrome, or only qBittorrent.** Setup always asks onboarding to connect apps, and onboarding stopped with "No supported connectors selected" when none of the chosen apps had anything to connect. Running setup again didn't help. Onboarding now checks those apps' accounts and readiness and carries on.
- **A media import stops as soon as its drive is gone.** The import checked the drives before it started and again only after copying everything. If the HDD was unmounted midway, the next files went into the empty folder underneath, on the system disk, and could fill it. The drive is now checked before each file and again before each one is published, and the whole import stops at once.
- **The backup password is chosen and typed twice, never taken from sudo.** Setup checked the password by running `sudo -v` with it. Under a passwordless sudo rule that succeeds whatever was typed, so a typo could become the backup password unnoticed. Setup now asks for a backup password (at least 8 characters, your login password is fine), typed twice. Keys made before keep opening with the sudo password you had then.
- **Monthly snapshots without a backup key say what they really hold.** Setup said the app password files would be left out, but the monthly job kept them in `data.tar`, unencrypted (readable by root only), so a restore still has them. That behaviour is kept, and now setup, every monthly run's log, the snapshot's manifest (`"password_files": "unencrypted_in_data_tar"`) and MONTHLY-MAINTENANCE.md all say so.
- **The Rust test that failed in CI now and then is fixed.** Its stand-in for OpenRGB answered after 4 seconds while the client waits 3, so it passed only when the system happened to deliver early. It now answers within the client's limit and still proves the fans never wait for the lights.

### Fixed (Debian / Ubuntu)
- **Finishing half-installed packages no longer sets up unneeded alternatives.** For a dependency with a choice (`A | B`), both counted as needed, so an unfinished B was set up even when A was installed. Now nothing is added when one choice is already set up (or provided by an installed package); otherwise only the first unfinished one is.

### Changed
- NEXTCLOUD.md says what is really backed up. The monthly snapshot holds Nextcloud's application, settings and database, not your files; those get the weekly USB copy. The monthly restore test proves the restored database, not the whole app with your files.
- The control service (`nekoserver-control`) runs whenever the dashboard is installed, because app controls need it. With fan control switched off (`"fan_control": false`), it never takes over a fan, and any fan it held goes back to the motherboard. Setup checks that before carrying on.
- Version 0.28.5; the release folder is now `nekoserver-v0.28.5`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.
- No PIN yet? Run setup again in a terminal to choose one; app controls stay off without it.

## v0.28.4 — 2026-10-21

### Fixed (every Linux)
- **Every Immich original is now archived, whatever its format.** The photo archive copied only files with extensions on its own list. Files Immich accepts but the list lacked (`.jfif`, `.jpe`, `.jp2`, `.psd`, `.svg`, `.mxf`, several camera RAW formats) were left out without a word, and the job still reported success. The USB photo backup copies that archive, so they were missing there too. Now every regular file in Immich's upload and library folders is archived, whatever its name or extension, including Immich's own `.immich` folder markers, so formats Immich adds in later versions are covered too. Every copy is still checked by checksum, a file that changes while it is copied is not kept, and symlinks or special files still stop the run. The next archive run copies the files that were left out before.
- **Immich comes back after a manual snapshot that was cut off.** The manual Immich snapshot (`recover.py snapshot`) stops Immich's services and restarted them only in a `finally` block. That never runs after a power cut, an out-of-memory kill or `kill -9`, so Immich stayed offline until restarted by hand. Before stopping anything, the snapshot now records which services it stopped and installs a one-time boot hook. At the next boot, the hook (or `sudo python3 recover.py resume`, or the next snapshot) starts them again. The record and the hook are removed only once they are confirmed running.
- **A second graphics chip is tried when the first fails.** On a machine with Intel and AMD graphics, only Intel was checked. If it failed, both apps went to software even though the AMD chip might have worked. Each app now gets the first chip, Intel first, that passes the check inside that app.
- **The finishing screen shows the dashboard at its real address.** With `dashboard.port` changed (to 8899, say), it still said `http://127.0.0.1:8787`. It now uses the configured port, and the default port is written in one place instead of seven.
- **Sonarr, Radarr and Lidarr could change the media library while an update was still being checked.** They started normally, with a writable library and their background jobs running. An import, rename or delete in that window stayed after a rollback, while their databases went back, so the two could disagree. While checked they now see the library read-only, keeping their ports for the media connection audit. After the commit they start as usual.
- **Hardware video works with only one of Jellyfin and Immich.** With Immich but not Jellyfin, the chip was checked inside a Jellyfin that doesn't exist, so Immich was never switched over. With Jellyfin but not Immich, setup said "needs setup: Immich" for an app you turned off. Now only the apps this server runs are checked, each inside its own container, and only those count towards finishing the step. A chip that fails one app's check leaves that app in software; that is a result, not a step left to do.
- **A backup that systemd can't even start now raises an alert.** Its worker writes no report then, so the dashboard showed "Unknown — No recorded successful run" for ever, and nothing reached the phone. The collector now reads the backup service's own result: a run systemd couldn't start or that crashed counts as failed, with an alert. A backup that has never succeeded becomes overdue one interval plus a day after its schedule was set up.
- **A monthly update that failed before its snapshot no longer leaves passwords behind.** The saved app definitions (`*-old.json`, with database passwords) are written before the recovery journal exists. When an early check failed there was nothing to roll back, so they stayed in plain text in the snapshot folder on the HDD (root-only). They are now blanked after any failed run; a run a journal still needs is left alone.
- **Immich set up with its own worker split** (`IMMICH_WORKERS_EXCLUDE` in its settings) was left with no worker at all while the monthly update checked it, so every update failed its checks and rolled back. The exclusion is set aside for the check.

### Fixed (Debian / Ubuntu)
- **A package you hold** (`apt-mark hold docker-ce`, say) counted as not installed. Setup then tried to install it again, and apt refused because held packages may not change. Held packages now count as installed and are left alone.
- **Ubuntu's automatic security updates no longer make setup fail at random.** When they were running, apt stopped at once because dpkg was busy. apt now waits for them, up to 10 minutes.
- **Ubuntu's needrestart can no longer restart your running services during setup.** After an install it may restart services that use updated libraries, a Docker you already run included. It is switched off for NekoServer's package installs.
- **A new setup run waits for a cut-off installation that is still working.** After an interruption, setup already waited for apt and dpkg before tidying up. But a fresh setup run went straight into the tidy-up, so it could remove the record, the service masks and the start policy while a surviving dpkg was still installing. Every tidy-up now waits until apt and dpkg have stopped. If they are still busy, it keeps everything protected and says so. A `dpkg --audit` that fails also stops the tidy-up rather than counting as "nothing unfinished".
- **Finishing half-installed packages touches only NekoServer's.** It used `dpkg --configure -a`, which also sets up any unrelated package that is waiting (a half-installed Postfix, say), along with its problems. Now only this installation's packages and the unfinished packages they depend on are set up; others are left as they were.
- **Recovery works offline.** `install.sh --recover` repaired the Docker and Tailscale repositories first. Without a network, a missing signing key stopped it before the recovery wizard opened. Recovery now skips that repair; a recovery step that installs packages does what it needs then.
- **Ubuntu-based systems that name only Ubuntu** in their os-release (elementary OS, for one) passed `install.sh` and then failed at "not supported yet". They are recognised as Debian/Ubuntu everywhere.

### Changed
- The README treats Arch Linux, Nyarch, Debian and Ubuntu alike, and no longer points to the Arch-only edition, which is retired.
- Version 0.28.4; the release folder is now `nekoserver-v0.28.4`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.28.3 — 2026-10-21

### Fixed (every Linux)
- **Passwords no longer stay in monthly snapshots.** The definitions of Immich and Nextcloud as they run during the checks (`*-quarantine.json`, new in 0.28.2) hold the same database passwords as the other saved definitions. When the update was over they were not blanked like the others, so the passwords stayed in plain text in the snapshot on the HDD. They are blanked now; snapshots from 0.28.2 are cleaned at the next monthly run.
- **Nextcloud's file check leaves nothing behind.** Before and after each update, the check writes a small test file in the administrator's files and deletes it. The deleted file went to the trash bin, so one was left there every month. After a rollback, it was also a file the restored database knew nothing about. The trash bin is now paused for that one deletion, where Nextcloud allows it.
- **A failure after the update is committed says so.** If Immich or Nextcloud could not be opened up again, the message read like a failed update. It now says the update is installed and that the resume service retries opening them up, without rolling back.

### Fixed (Debian / Ubuntu)
- **Setup waits for dpkg as well as apt.** When an installation is cut off, apt-get stops and lets go of its lock, but the dpkg it started can keep working. Setup only checked apt's lock, so it could tidy up while dpkg was still installing. It now waits until dpkg's own lock is free too.
- **Packages left half set up are finished under protection.** A cut-off installation can leave packages unpacked but not set up. Setting them up later by hand (`dpkg --configure -a`) would start their services with nothing holding them back. Now NekoServer finishes setting them up itself while their services are still masked and kept from starting, then switches them off as usual. If that fails, the services stay protected and setup says what went wrong. Half-set-up packages that have nothing to do with NekoServer's installation are left to whoever installed them.
- **LMDE (Linux Mint Debian Edition) gets the right Docker and Tailscale repositories.** Its release name (`faye`) is not a Debian one; the Debian release it is built on (`DEBIAN_CODENAME`, `bookworm`) is used, as Ubuntu-based systems already use theirs.
- **A `policy-rc.d` that hangs or can't run** made setup stop with a Python error. It now counts as not refusing, so setup stops with the usual explanation of how to move it aside.
- **Samba's unchanged example installed before NekoServer** (for example with `smbclient`) stopped setup with "Existing unmanaged smb.conf; review manually". When Debian's record proves the file is the untouched example, the message now says so and how to move it aside. NekoServer still doesn't move it by itself, because Samba may be in use for something else.

### Changed
- Version 0.28.3; the release folder is now `nekoserver-v0.28.3`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.28.2 — 2026-10-21

### Fixed (every Linux)
- **A failed monthly update can no longer leave photos or files out of step with their database.** The updated apps used to start on their usual ports before every check had finished, so phones could reconnect and upload, edit or delete in that window. If a later check then failed, the rollback restored the old Immich and Nextcloud databases but not the photo library or user files, which aren't in the monthly snapshot. That could leave uploads with no database entry, or database entries pointing at deleted files.
  - While Immich and Nextcloud are checked, they run on a random port on this computer only, with no background jobs (no Nextcloud cron, Immich API only).
  - The update is committed (journal phase `committed`) only after every check and the media audit have passed. Only then do the two apps open up again.
  - A failure before the commit rolls back while nothing could have changed those files. A failure after it keeps the update and only retries opening the apps up.
  - Tests run the whole sequence with stand-ins for Docker and induce failures at each step. A real Docker run with an induced failure still needs to be done on a server.

### Fixed (Debian / Ubuntu)
- **An installation that times out is tidied up too.** The tidy-up ran only when apt finished on its own. A timeout skipped it, while the "don't start services" policy was already gone. Newly installed Samba services stayed enabled, so a restart before the next setup run could start them before their drive guards existed. Now:
  - The new services are masked before installing, so they cannot start, not even after a restart.
  - After any interruption, setup waits until apt and dpkg have really stopped, then tidies up.
  - The masks and the policy are removed only once the services are confirmed switched off. If that fails, they stay for the next run.
  - A mask the package set itself (`samba-ad-dc`) is left alone.
- **Two setups can't step on each other.**
  - `install.sh` takes a setup lock before doing anything, and the installer keeps it until setup ends; a second `sudo bash install.sh` stops right away.
  - Every package job takes a separate package lock: installing, tidying up and repairing repositories.
  - Tidying up a half-done installation now happens inside the installer's lock. A second process can no longer mistake a running installation for an abandoned one and remove its record and start protection.
- **Repository entries written over several lines are recognised.** In deb822 `.sources` files, a value can continue on the next lines (`URIs:` with the address underneath), and field names are not case-sensitive. NekoServer missed such entries and added a second, conflicting definition.
- **Repository problems are repaired before apt first runs.** A duplicate definition left by 0.28.0 made the first `apt-get update` fail before the repair could happen. `install.sh` now runs `python3 host.py repair` first.
- **Upgrades move the Tailscale key even when nothing needs installing.** The repair now updates NekoServer's own repository definitions on every run:
  - 0.28.0's Tailscale list moves to the key under `/etc/apt/keyrings`.
  - A missing key is downloaded again.
  - Offline, a definition that still works is kept as it is.
- **Samba's `smb.conf` is moved aside only when Debian's record proves it is the untouched example.** That record is the checksum `ucf` keeps for it. Without the record, the file stays, and the Samba step asks you to review it.

### Changed
- Code cleanup from SonarCloud's review of 0.28.1, with no change in behaviour:
  - The base package adapter's `prepare` no longer returns an unused default.
  - Two `dict(...)` calls became dictionary comprehensions.
  - Tests that expect an error now make only the call that should fail inside the check.
- Version 0.28.2; the release folder is now `nekoserver-v0.28.2`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.28.1 — 2026-10-21

### Fixed (Debian / Ubuntu)
- **A package installation that fails part-way is tidied up.** apt can install some packages and then fail. Before, the error came before the tidy-up, and a retry skipped the packages that were already in. Their services stayed switched on for the next restart, before NekoServer's drive guards existed. Samba's example `smb.conf` also stayed, so the Samba step refused it. Now each installation is recorded first (`/var/lib/nekoserver-host/package-install.json`), with what the system was like before. Whatever got installed is tidied up even when apt fails, and an installation cut off earlier is finished at the start of the next setup run.
- **Samba's example settings are told apart from yours.** The packaged `smb.conf` is set aside only when none existed before the installation and the file is still exactly what the package wrote (`ucf`'s record of it). An `smb.conf` you edited is never moved.
- **Existing repository definitions are respected.** Docker's and Tailscale's repositories are recognised by their address in every source file: `.list` or deb822 `.sources`, whatever the file is called, switched-off and commented entries excepted. A second definition with a different key made apt stop working ("Conflicting values set for option Signed-By"). NekoServer now adds its own only when there is none. If it finds its own next to someone else's, it removes its own. A file that has NekoServer's name but isn't NekoServer's is never overwritten.
- **Package checks work in every language.** The package tools and `systemctl` now run with `LC_ALL=C`, because their output is read: French apt prints `Candidat :`, so Caddy, video drivers, smartmontools and OpenRGB looked unavailable.
- **The Tailscale repository key is in host backups.** It now lives in `/etc/apt/keyrings` with the other keys. Restored repository settings whose key is missing get the key downloaded again. 0.28.0's Tailscale list is moved to the new key place.
- **Someone else's `policy-rc.d` can't let services start early.** If one exists, it must already refuse to start the services being installed. If it doesn't, setup stops before installing and explains how to move it aside for the installation. One left behind by an interrupted installation is removed.
- **Switching services off is checked.** After installing, setup checks that each new service is really disabled and stopped. If one isn't, setup stops and tells you the command. Services that aren't installed or are masked are left alone.
- **A Docker you already run is left running.** Installing only a missing part (Buildx, say) no longer reinstalls or upgrades the rest. It also no longer stops and disables Docker's service. Only services that are new with this installation are switched off, and packages already there are never reinstalled.
- **TV setup is "Not available on this system"** on Debian/Ubuntu, instead of passing. It isn't counted as done or as waiting. The finishing screen lists it on its own, and acceptance no longer asks for TV evidence there.

### Fixed
- **The installer copy kept on the SSD can set the dashboard up again.** It kept the dashboard's page, styles, scripts and logo, but not its app manifest and icons (`manifest.webmanifest`, `icon-192.png`, `icon-512.png`, `apple-touch-icon.png`). So after an OS rebuild, running dashboard setup from that copy stopped with "file not found"; the dashboard already installed kept working. The whole dashboard folder is now kept. A test checks that the kept copy has every file of the release, except tests and the template settings, and that dashboard setup can load its files from it.

### Changed
- The acceptance report's host check names both supported families.
- Version 0.28.1; the release folder is now `nekoserver-v0.28.1`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.28.0 — 2026-10-21

The first release of **NekoServer All**, the edition for all major Linux distributions. NekoServer for Arch continues separately.

### Added
- **Debian 12+ and Ubuntu 24.04+** (and systems built on them, such as Linux Mint 22). This is new and not yet proven on a real install, so try it on a spare PC or a virtual machine first.
  - `install.sh` only refreshes the package lists (`apt-get update`) and installs just what NekoServer needs. It never upgrades the rest of the system. If an earlier update is waiting for a restart (`/run/reboot-required`), it stops and asks for the restart before changing anything.
  - **Docker comes from Docker's official repository** (`docker-ce` with the Compose plugin) and Tailscale from Tailscale's. Their signing keys and repository lists are added only when no list for them exists yet. If Debian's own Docker packages (`docker.io`, `podman-docker` and so on) are installed, setup stops and asks you to remove them, rather than mixing the two.
  - Debian's packages start their services as they install. NekoServer prevents that while installing and leaves Docker, Caddy, Samba (with NetBIOS) and Tailscale switched off afterwards. Each one's own setup step switches it on once its drive and settings are ready, so Docker still never starts on the system disk.
  - Samba's example `smb.conf` from the package is moved aside to `smb.conf.packaged`. NekoServer then writes its own, as on Arch. A `smb.conf` that existed before is never touched.
  - Samba runs as `smbd.service`. The dashboard, notifications and the host backup find whichever Samba service is installed.
  - Host backups keep apt's sources, keys and preferences, plus `/etc/default/locale` and `/etc/default/keyboard`, instead of pacman's settings.
  - Package names are mapped; for example, the video drivers are `intel-media-va-driver`, `mesa-va-drivers` and `vainfo`. OpenRGB lighting is skipped when the system's repositories don't offer it.
  - The TV step (Steam Big Picture) is skipped on Debian and Ubuntu for now.
- **Setup checks the computer first.** Before changing anything, every setup run lists what it found and stops when a requirement is missing. The requirements are an x86-64 processor, Python 3.11 or newer, systemd 247 or newer, a supported Linux family and no restart pending from an earlier update. Docker and Compose versions, control groups v2, SELinux, AppArmor, a switched-on firewall (ufw, firewalld, nftables) and whether a desktop runs are reported as well (`capabilities.py`).
- **One place knows the Linux family** (`host.py`): its package manager, package names, service names, vendor repositories and the settings files that belong in host backups. [PORTING.md](nekoserver-v0.28.0/PORTING.md) explains how another family is added.

### Changed
- Every module that installed packages called `pacman` itself (Docker, Compose, Samba, Tailscale, Caddy, OpenRGB, smartmontools, hdparm, video drivers, the TV packages, Firefox/xdg-utils and qrencode). They now all ask `host.py`, and a test fails if `pacman`, `apt-get` or `dpkg` appears anywhere else. On Arch the same packages are installed in the same way.
- `install.sh` installs the apps' packages through `python3 host.py bootstrap` on both families. Arch still runs its full `pacman -Syu` first.
- `neko_common.arch_host()` was replaced by `host.supported()`.
- The guides say which steps differ between Arch and Debian/Ubuntu.
- CI runs on pushes to `main`.
- Version 0.28.0; the release folder is now `nekoserver-v0.28.0`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.8 — 2026-10-21

### Changed
- With `"rgb": false` the fan and light service no longer even opens the saved lighting file (it already ignored it).
- Version 0.27.8; the release folder is now `nekoserver-v0.27.8`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.7 — 2026-10-21

### Fixed
- **Switching off only RGB lighting no longer stops setup.** With fan control still on, setup stopped OpenRGB and then took the records of the fans still under control as a sign that fans had not gone back to the motherboard, and stopped with that error (reproduced). Those records are now only checked when fan control itself is switched off.

- **`"rgb": false` now really leaves lighting alone.** Setup removed NekoServer's OpenRGB service, but the fan and light service still read the saved lighting, asked OpenRGB every few seconds and set its saved colours again, so an OpenRGB you run yourself (its app with the SDK server on) could be overwritten. The service is now told lighting is off: it never reads, asks or changes lighting, and the page says lighting is switched off.
- **Setup tells the truth about old app snapshots.** It said "No automatic backup deletion", although by default the newest 14 complete snapshots are kept and older ones deleted. It now says what the setting does (and "none are deleted" only with `0`).
- **The app backup guide no longer contradicts itself.** One paragraph said symlinks, hard links, special files and nested filesystems make the backup fail; they are skipped and listed (hard links copied as ordinary files), as the guide already said earlier. Only custom writable mounts and folders shared with another container make it fail.

### Changed
- Version 0.27.7; the release folder is now `nekoserver-v0.27.7`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.6 — 2026-10-21

### Changed (code cleanup; no change in what the server does)
- **Removed unused code.** The old Python dashboard collector (replaced by the Rust one in 0.26.0) is gone; the small checks setup, the gateway and the acceptance checker still use moved to `status_checks.py`. A full scan for unused functions, variables, imports, page code, styles and page elements finds nothing left.
- **One definition instead of copies:**
  - one list of apps with their names and ports (`neko_common.APPS`), used by setup, checks, accounts, the TV shortcuts and the phone page (it was typed out in nine places);
  - one way to talk to the apps without proxies or redirects (`local_opener`, was three copies plus eight hand-built openers);
  - one place for systemd units and their "managed by NekoServer" check (`check_units` / `write_units`, was eight copies);
  - one Seerr sign-in, one check for source addresses;
  - in the Rust runtime: one HTTPS delivery (heartbeat and notifications), one way to open a backup job, stage and publish a snapshot (app and host snapshots), one "move without replacing", one fan-speed conversion, one table of error sentences;
  - on the page: one way to show fan speeds and temperatures.
- Duplicated code measured with jscpd: 14 copies (145 lines) before, 2 short ones (27 lines) left.
- **Bug-risk fixes found by a full Python lint pass (ruff):** helper functions inside loops now keep the value of their own loop pass; errors re-raised inside error handlers keep (or deliberately drop) their cause; loop variables are no longer overwritten; default arguments no longer call functions when a file is loaded; and every `subprocess.run` that checks the result itself now says so (`check=False`).
- **The shared command and report helpers are stricter:** only known programs with plain arguments are run, and only plain absolute paths are read (found by SonarCloud after the move).
- New tests check that names the installer and the runtime share (fan recovery files, settings folder, phone address port) stay the same in both.
- Version 0.27.6; the release folder is now `nekoserver-v0.27.6`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.5 — 2026-10-21

### Fixed (review of v0.27.4)
- **Undo can't bring back an old fan speed.** After saving 80 %, Undo read the page's older reading and put 40 % back, which a later name-only save then sent (reproduced). Each fan now remembers the setting the server last confirmed, and Undo returns to that.
- **A passing Tailscale problem no longer removes the phone address.** When Tailscale couldn't be asked during setup (not connected yet, restarting), the dashboard's Tailscale name was removed as if remote access had been switched off. The name already in use is now kept; it is only removed when remote access is switched off.
- **The acceptance check expects the same backup account as setup.** Setup keeps backing up the first account, but the check worked out the account again from whoever ran it and reported "needs setup". Both now use the same answer.

### Changed
- Version 0.27.5; the release folder is now `nekoserver-v0.27.5`.
- Code check: the host snapshot list is built in small steps, and a dashboard constant moved to the top of its file.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.4 — 2026-10-21

### Fixed (review of v0.27.3)
- **A damaged fan record is never "restored".** A recovery record with missing or wrong fields (valid JSON otherwise) switched the fan to mode 2, reported success and deleted the record. Records are now checked field by field; one that isn't a real setting is kept, moved aside and reported, and nothing is changed.
- **A save can't be undone by an older reading.** A reading asked for just before saving 80 % could arrive afterwards and put 40 % back in the editor, and renaming the fan then saved 40 % over the good change (reproduced). Readings asked for before the last save are no longer taken into the editor.
- **"All off" (and "Apply to all") win over edits still on their way.** A colour change sent a moment later could turn a light back on (reproduced).
- **A reset device is noticed whatever it shows.** The check accepted the right effect with the wrong colour or brightness, and an animation as a steady colour. It now checks the effect and its colour, or a steady mode with every light at the chosen colour.
- **Remote access set up after the dashboard now reaches it.** With the dashboard installed before Tailscale was connected, setting up remote access created the phone address, but the dashboard refused it (E41, reproduced). Every setup run now gives the dashboard its current Tailscale name (and restarts it) when that changed.
- **Lighting saved by 0.27.2 isn't lost.** Two different devices sharing a serial string were named by their i2c place in 0.27.2 and by serial in 0.27.3, and the 0.27.2 names weren't moved over (reproduced: both lights lost their choice). 0.27.2 names are now moved too.
- **Host snapshots keep backing up the same person.** With `"user": "auto"`, setup run by another administrator replaced the first user's Steam backup with their own. The account chosen the first time now stays chosen until it is named differently.

### Changed
- Version 0.27.4; the release folder is now `nekoserver-v0.27.4`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.3 — 2026-10-21

### Fixed (review of v0.27.2)
- **Fixed speeds keep their safety net.** A fan at a fixed speed kept running slowly when every temperature reading disappeared (only curves were covered). Losing every temperature now sends every controlled fan to full speed.
- **Failing fan speed sensors can't delay the safety checks.** Each unreadable speed sensor added up to 0.4 s of retries without checking temperatures or Stop, so ten failing sensors delayed the next check by 4 s (reproduced). All fans are now read together, and retries wait through the same safety checks as the rest of detection, at most twice per measurement.
- **Detect fans respects a sensor's own critical limit.** It only stopped at 85 °C, so a sensor with a 70 °C limit could run hot while fans were slowed. Detection now stops on the same limits as normal fan control, with its 85 °C ceiling on top.
- **A fan output that moved is never confused with another chip.** Linux reuses hwmon numbers; an old path could point at a different chip before the next look (reproduced: an unrelated chip's fan changed). Outputs now keep their resolved device folder and are checked to be the same chip on the same device before every change; a moved output is looked for again at once.
- **"Full speed" is claimed only when it was set.** When a fan refused to go back to the motherboard and full speed couldn't be set either, the page still said full speed. It now says the speed couldn't be set.
- **A fan is only taken over when its own setting can be read.** Otherwise its original setting would be unknown and couldn't be put back.
- **Damaged recovery records are kept and reported.** A record that couldn't be read was treated as empty and deleted. It is now kept (moved aside when the service starts), never written over, and the page and the restore command say so.
- **Conflicting recovery records can't undo a good restore.** Both records are now merged first, the main one winning, and each fan is restored once.
- **Lighting names moved at start are saved at once,** so lighting survives a restart that renumbers a device even if the dashboard was never opened.
- **Another device with the same serial no longer renames yours.** Serial clashes now only count between devices with the same name.
- **Lighting comes back after a device or OpenRGB reset.** NekoServer now checks every 10 seconds that each device still shows its choice, and sends it again when not.
- **Switching fan control off in setup is checked.** Failures stopping the services were ignored. Setup now stops with a clear message if the services keep running or a fan didn't go back to the motherboard (the record is kept when the service stops, so it can be checked).
- **Turn off wins over a colour still on its way.** A colour change sent a moment later turned the lights back on.
- **Undo shows what will be saved.** The speed labels and the name kept the discarded values.
- **Host snapshots include the new settings.** Fan curves, lighting choices, the PIN hash, the dashboard settings, OpenRGB's settings and the i2c driver setting were not backed up. They are now, and every setup run brings an existing list of places up to date.

### Changed
- Version 0.27.3; the release folder is now `nekoserver-v0.27.3`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.
- Run setup once so host snapshots pick up the new settings.

## v0.27.2 — 2026-10-20

### Fixed (review of v0.27.1)
- **Fan recovery records are never deleted early.** When a fan couldn't be handed back and the combined record couldn't be saved, both records were deleted; detection also deleted its record without checking that moving it had worked. Now a record is removed only after its replacement is safely on disk, and if saving fails both stay exactly as they were. When both records name the same fan, the one from before NekoServer touched it wins.
- **Detect fans won't start while a fan isn't back with the motherboard.** Otherwise it could record NekoServer's own manual setting as the "original" and later put that back. It now refuses with a short explanation.
- **An unreadable fan speed is no longer read as a slowdown.** A failed reading counted as 0 RPM, so detection could link a fan to the wrong output. Readings are retried, and a fan whose speed stays unreadable is left out of that measurement.
- **Lighting keeps its device after a restart.** A device was named by its connection path first, even `/dev/hidrawN`, which Linux may renumber. Now a usable unique serial number comes first, then a stable place (HID paths left out, i2c bus numbers dropped, slot addresses kept). Choices saved by 0.27.0 and 0.27.1 move to the new names.

### Changed
- Version 0.27.2; the release folder is now `nekoserver-v0.27.2`.
- Code check: the installer's file checks are split into three small steps, and the page copies a fan setting with `structuredClone`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.1 — 2026-10-20

### Fixed (review of v0.27.0)
- **Fans are handed back after a crash during Detect fans.** Detection kept the motherboard's own fan settings only in memory, so a crash during its 35 % test could leave fans in manual mode. Every fan's original setting is now written to disk *before* it is changed (for curves and for detection alike), the recovery command reads both records, and the service also puts back anything left over when it starts. Stopping the service now waits for a running detection to hand its fans back first.
- **Lighting can't delay cooling.** Talking to OpenRGB held the same lock as the fan loop, so a slow or hung OpenRGB could delay temperature checks and the full-speed safety response by seconds. Fans, lighting and the PIN now have separate locks, each request runs on its own, retrying lights has its own thread, and the page shows the last lighting answer while OpenRGB is busy.
- **Detect fans needs temperatures it can read.** A sensor that failed was simply ignored while fans were slowed down. Detection now won't start when no temperature can be read, and stops (handing the fans back) as soon as a watched temperature can no longer be read.
- **A fan that won't go back to the motherboard is never shown as handed back.** Errors putting back the motherboard's setting were ignored and the record of it dropped, so the page could say "Motherboard" while the fan stayed in manual mode. The result is now checked: until it works, the record is kept (in memory and on disk), the fan runs at full speed, the page says *Not handed back*, and NekoServer keeps trying, also after a restart.
- **Changes that can't be saved are refused.** Failures writing the fan or lighting settings were ignored, so a change could work until the next restart and then vanish. Such a change is now refused with the new code E46, and nothing changes.
- **The fan page no longer shows old readings as current.** After losing the connection it kept showing the last temperatures and speeds without a warning. They are now dimmed, the badge and banner show the error, and nothing can be changed until fresh readings arrive.
- **Edits made while saving are kept.** Changing a fan while its Save was on the way marked everything as saved although only the earlier values were sent. The page now tracks which edit was saved and asks you to save again.
- **Lighting controls follow changes.** After *Apply to all* or a change on another device, only the colour dot changed; the colour, brightness and effect controls now follow too, except while you're using them.
- **Brightness is honest about effects with their own colours.** Brightness only scales the chosen colour, so it did nothing for effects such as a rainbow. For those effects, colour and brightness are now switched off with a short explanation.
- **Lights are retried until every device got its setting.** A device missing when the lights were restored (still starting, plugged in later) was skipped for good. The service now keeps retrying until every saved device has received its lighting.
- **Identical lighting devices keep their own settings.** Two identical RAM sticks or controllers shared one name (name and description only), so they shared settings and appeared as one card. Each device is now named by where it is connected (or its serial number, or its position as a last resort), and the card shows where it is. Choices saved by 0.27.0 move to each matching device.

### Changed
- Version 0.27.1; the release folder is now `nekoserver-v0.27.1`.
- Smaller fixes from the code check: no `!important` in the stylesheet, and the dashboard installer is split into short steps.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.27.0 — 2026-10-20

### Added
- **Fan control that really controls the fans.** The new *Fans & lights* page finds every fan output Linux can drive (motherboard chip, graphics card, cooler) and runs each one by a temperature curve, at a fixed speed, or leaves it to the motherboard. Curves are edited by dragging their points (or with the arrow keys), with *Silent*, *Balanced* and *Performance* presets, a minimum speed, and a live marker for the temperature now. Written in Rust like the rest of the runtime.
- **Detect fans.** A guided test finds which fan is on which output: all fans to full speed, then each output slowed in turn while the speeds are watched. It can be stopped at any time, stops by itself at 85 °C, and always hands the fans back to the motherboard.
- **RGB lighting that changes.** OpenRGB is installed from Arch's own repository and runs as a service on this computer only (with the i2c driver for memory and motherboard lights). Each device gets a colour, brightness, an effect and on/off, plus *Apply to all*; choices come back after a restart.
- **A PIN for phones and tablets.** On the server itself changes need nothing more. Other devices (through Tailscale) can always look, but need the PIN chosen during setup to change fans or lights; five wrong tries lock changes for 5 minutes. Only a slow, salted hash is kept.
- New error codes: E21 (fan and light control unavailable), E43 (PIN needed), E44 (wrong PIN), E45 (too many tries). Help has two new guides, *Fans don't change* and *Lights don't change*.

### Safety
- Hardware is changed only by a new root service, `nekoserver-control`, reached over a private socket that only the dashboard's (still unprivileged) web server can use. Every request is checked: known outputs, sensors and lights, sensible ranges, and changes only from the dashboard page itself.
- Fans speed up at once and slow down gently; a controlled fan never goes below 20%; every controlled fan goes to full speed at 95 °C, near a sensor's own limit, or when its temperature can't be read. Whenever the service stops (a crash too) every output is handed back to the motherboard.
- `"fan_control": false` (or `"rgb": false`) under `"dashboard"` turns it off; setup then gives the fans back to the motherboard.

### Changed
- Version 0.27.0; the release folder is now `nekoserver-v0.27.0`.
- RGB devices moved from *Sensors* to *Fans & lights*; live readings no longer ask OpenRGB every minute.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.
- Run setup in a terminal to choose the PIN; without one, fans and lights can be changed on the server only.

## v0.26.2 — 2026-10-20

### Fixed (review of v0.26.1)
- **A missing Nextcloud folder no longer gives a successful weekly backup.** When the Nextcloud files folder was missing, the USB job said "nothing to copy" and could still pass without Nextcloud. It is now recorded as incomplete, with the reason on the dashboard and in notifications.
- **Service alerts reach your phone.** The new "stopped with an error" and "won't start after a restart" alerts had no notification label, so they were silently dropped (reproduced). They are now sent, and "RECOVERED" is sent only when the service list shows the service enabled or no longer failed (never when the list is missing).
- **"Restore tried" asks only about backups you have.** It counted placeholder rows for backups that aren't installed, so a server with only app backups (restore tested) showed "1 of 3" (reproduced). Only backups whose schedule is installed (even if switched off) or that have ever run count now.
- **A failed ownership restore no longer reports success.** The app and host restore wrote "original owners restored" into its report before changing any owner, so a failed `chown` left a report claiming success (reproduced). The report now says "incomplete" until every owner and permission has been applied.
- **NVIDIA figures are never shown as live when they are old.** They come from the minute-by-minute collector, and were merged into the live readings without checking its age. Each card now shows when its figures were measured, and once the collector is late they are left out with a note instead.

### Changed
- Version 0.26.2; the release folder is now `nekoserver-v0.26.2`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.26.1 — 2026-10-20

### Fixed (review of v0.26.0)
- **An open dashboard no longer keeps the media hard drive awake.** Live readings asked SATA drives for their temperature every few seconds, which resets the spin-down timer on some hard drives. Those temperatures now come from the drive health check (every 30 minutes, never waking a sleeping drive).
- **Readings are never shown as current when they aren't.** When live readings failed, Home kept showing the old ones under "Connected"; when the snapshot failed, "Everything looks good" could stay beside the error. Each feed is now tracked on its own: errors show on every page with their code, old live readings are dimmed and marked with their time, and the overall status includes failed requests.
- **"Restore tried" means the backups you have were restored.** It turned green for any completed checklist, including one without a single restore test (reproduced with the dashboard profile). It now counts only the witnessed restore tests for the backups this server makes (photos, apps, host and user files) and names the ones still to try.
- **Checksum results need a date.** A checksum report without a valid date, or older than two weeks, showed "Checksums match" (reproduced). It now shows "Not dated" or "Overdue", and the time of the last recorded check.
- **Keyboard and controller focus stays put.** Starring an app or a refresh rebuilt the cards and dropped focus to the top of the page (reproduced). Focus now returns to the same control.
- **A failed service is never green.** "Starts by itself" only looked at whether a service starts at boot, so an enabled Samba that had failed was green with no warning (reproduced). Working now and starting at boot are shown separately, and a failed service raises an alert (urgent for Docker, Tailscale, the dashboard and Samba).
- **No false "out of date" with a five-minute schedule.** Readings counted as late after a fixed 150 seconds, although a 300-second collection interval is allowed (reproduced: E12 after 151 s). The collector now publishes its interval, and the page and the acceptance check both allow two intervals plus 30 seconds.
- **A manual photo snapshot can't silently leave out an album.** Its file listing skipped folders it couldn't read, so a snapshot missing an album passed, and so did its verification (reproduced). Planning, copying and verifying now share one strict listing: anything unreadable stops the snapshot, which stays marked incomplete.
- **A manual snapshot checks that Immich stopped cleanly.** It now refuses to copy when a container is still running or was killed (exit 137 or out of memory), like the nightly app snapshot.
- **A corrected clock no longer postpones full checksum checks for years.** A check recorded while the clock was wrong (in the future) counted as recent. Future or invalid records now make the full check due, in the backup program and in the space estimate.
- **USB backups on exFAT stay private.** exFAT has no owners or permissions, so the backup's chmod was silently ignored and other local accounts could read the Nextcloud copies and database dumps. exFAT drives are now mounted for root only, and a drive already mounted readable by others is refused before anything private is copied. The restore helper also releases the drive (and unmounts it) when opening it fails.

### Changed
- Version 0.26.1; the release folder is now `nekoserver-v0.26.1`. v0.26.0 was merged before these fixes, so this release carries its own version (an installed release folder is never overwritten).
- The dashboard script was restructured for readability (SonarCloud maintainability: no nested conditions, small functions), with no change in behaviour. Folder walks check their path first (absolute, no `..`, no symlinks; recovery folders use the same plain characters as mount paths).

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.26.0 — 2026-10-20

### New dashboard
- **A new dashboard, in Rust, replacing the old one.** Same cat and colours, rebuilt for everyday use: Home (what needs attention, apps, storage and live readings), Your apps (with each app's processor and memory use), Backups, **Hardware**, **Sensors**, **Processes**, Server health, Needs attention and Help.
- **Hardware and sensors are found automatically** by the dashboard's own web server, with no setup and without root: processor (total, each core, clock, waiting work), memory and swap, every graphics card and AI chip (named from the system's PCI list; AMD load and video memory, Intel clock, NVIDIA through the collector), every hardware-monitoring chip (temperatures, fans, fan outputs, power, voltages; thermal zones when no chip reports a temperature), network traffic per card and Tailscale, drive activity, batteries and UPS, and RGB devices of a running OpenRGB server. Readings are taken only while a page asks for them. Nothing is ever written to fans, lighting or processes. `nekoserver-runtime hardware` prints what it finds.
- **Processes**, with the app each one belongs to (ffmpeg → Jellyfin). Names only: never command lines, environments or users.
- **Phone, tablet and TV:** a bottom tab bar on phones, an icon rail on tablets, larger touch targets and text (Settings → Large or TV).
- **Use it like an app instead of a browser tab:** it can be installed on phones, tablets and computers (Add to Home Screen / Install app) and opens in its own window. If the server can't be reached, the page still opens and says why. On the server, **NekoServer Dashboard** in the app menu opens it in an app window (Chromium, Chrome, Brave, Edge or Vivaldi when installed; otherwise the normal browser).
- **Short error codes** (E01 … E42) with one plain sentence each, shown at the top of the page and explained in Help and DASHBOARD.md.
- **Starts by itself:** the dashboard restarts if it ever stops (Restart=always). Server health lists what starts with the computer (Docker and the apps, Tailscale, the dashboard, Samba, the resume services, the schedules), and Needs attention warns when one of them is switched off.

### Fixed
- **Upgrading from v0.25.1 works.** The follow-up fixes below were merged while the release still called itself 0.25.1 everywhere inside (Python, the Rust runtime, its build manifest and install paths). Releases are installed into immutable per-version folders, so installing it over the real v0.25.1 was refused ("Installed release differs; refusing overwrite" and "Existing native runtime differs; custom file preserved", reproduced). This release is consistently 0.26.0 (0.25.2 to 0.25.31 were not used as internal versions), and a test now checks that the folder, Python, Cargo, config, README, CI and the install paths in the guides all name the same version. The immutable-file protection is unchanged.

### Fixed (follow-up review of v0.25.1)
- **Jellyfin-only setups pass the monthly check too.** The Python check used Jellyfin's own key, but the bundled runtime (used by the monthly update and the dashboard) still read the key only from Seerr's settings, so a Jellyfin-only server stayed "needs setup" and monthly maintenance was blocked (reproduced). The runtime now reads `secrets/jellyfin-readiness.key` first, exactly like Python, and both are tested against the same cases.
- **An update that starts while setup waits now stops setup.** Setup checked for an unfinished monthly update only before it began; a step waiting for the shared lock while an update started (and failed) then went on and started apps (reproduced). Every step that changes or starts apps now checks again once it holds the lock. Docker re-attachment and backup repair stay allowed, since they can be what lets a stuck update finish.
- **Repair finds the live original of a dated version.** A damaged `photo.neko-20261020T010000Z.jpg` was looked up in Immich under that dated name, so a live `photo.jpg` that still matched its recorded checksum was never used (reproduced). Repair now looks for `photo.jpg` and uses it only when its SHA-256 matches the ledger.
- **A revoked or replaced Jellyfin key is renewed by setup.** Setup kept NekoServer's Jellyfin key as long as its file was not empty, so a key revoked in Jellyfin stayed in use and the check kept failing even after rerunning setup (reproduced). Setup, while signed in as administrator, now compares the kept key with Jellyfin's active NekoServer keys and saves the current one (or creates a new one) when it is gone. Scheduled checks never change credentials: they report "Jellyfin no longer accepts NekoServer's key" and say to rerun setup.

### Changed
- Version 0.26.0; the release folder is now `nekoserver-v0.26.0`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.25.1 — 2026-10-20

### Fixed (from an outside review)
- **A verified file that disappears is now reported.** The checks only re-hashed the files that were still there, so a backed-up file deleted from the HDD archive (and from Immich) went unnoticed: the archive audit and the USB copy both passed (reproduced). Every run now compares the ledger's full list with the files actually present. A file missing from the HDD whose USB copy still matches is reported as *missing* and can be put back from the USB drive with **Repair damaged backup copies**; a file gone (or damaged) everywhere is CRITICAL. Missing files show on the dashboard and raise an alert.
- **A restore stops when a verified file is missing.** A restore whose ledger listed two files with only one left on the drive succeeded with "1 files matched" (reproduced). Before anything is chosen or copied, every file the ledger lists for the folder (or Nextcloud user) being restored must be present; otherwise the restore stops and names the missing files.
- **No setup while a monthly update is unfinished, even of the same version.** The check before setup only blocked an unfinished update started by another version; with the same version, setup went on and started Nextcloud before the pending rollback (reproduced in a simulation). Any unfinished monthly update now stops setup first, with the command that finishes or rolls it back.
- **Repair clears a warning only for copies it actually checked.** With the USB drive unplugged, repair checked only the HDD copy but also cleared the USB copy's warning (reproduced). Now a warning is cleared only when every copy it is about was checked: the USB warnings stay until the drive is connected, and the repair says so.
- **A clock jump never deletes the newest app or host snapshot.** Nightly app and host snapshots are pruned by the time in their names; with a snapshot dated in the future, a new one could be deleted right away (reproduced with retention 1). The snapshot just made is never removed, as for database copies since v0.24.6.

### Fixed (setup flow, from a wider review)
- **Setup can reach "ready" without looping on playback.** The media check always listed a real playback test as pending, so onboarding stayed unfinished however often it ran, and your confirmation was ignored (reproduced). Only automatic configuration checks now decide whether onboarding is finished. A real playback test is asked for once, afterwards: a yes is recorded; skipping it still finishes setup, and the finishing screen says "Playback verification pending".
- **Phone setup runs after everything it links to.** The Tailscale and phone step ran before the dashboard was installed but already asked you to test the dashboard on the phone. It now runs after all apps, the dashboard and the TV step, and the dashboard is only offered (and routed) once it is installed.
- **The dashboard's settings fingerprint uses the final setup choices.** Choices made after the dashboard step (TV, heartbeat, ...) changed the fingerprint an acceptance report must match, so a fresh report read as "outdated" (reproduced). The dashboard's collector settings are written again from the final configuration at the end of every setup run.
- **Jellyfin's check no longer needs Seerr.** The Jellyfin library check used the key stored in Seerr's settings, so a Jellyfin-only setup could never pass it (reproduced). Setup now creates Jellyfin's own NekoServer API key the one time it signs in as administrator, kept privately on the SSD (`secrets/jellyfin-readiness.key`, root only); Seerr's link is used only when Seerr is installed.
- **A media import no longer skips folders it cannot read.** The importer's folder walk ignored listing errors, so an unreadable album on a local drive or SMB/NFS share was left out and the import still said "copied" (reproduced). Imports now use the same strict listing as restores: if any folder or file of a source cannot be read, nothing is copied from that source, it is marked incomplete, and the report names the unreadable paths (relative to the source; the source's own location stays private). Files still being written (`.part`, `.tmp`, `.crdownload`, `.!qB`, `.neko-part`) are explicitly excluded.
- **Container logs are size-limited.** Docker keeps container logs forever by default, one way for the SSD to fill up. NekoServer's Docker settings now cap each container's log at 3 files of 10 MB, without overriding a log driver or limits you chose yourself. Containers made before keep unlimited logs until they are recreated after Docker restarts (a reboot, then the monthly update or rerunning setup); the acceptance check lists any that still do.

### Changed
- Version 0.25.1; the release folder is now `nekoserver-v0.25.1`. Two long functions were split for readability (no change in behaviour).
- **Steadier checksum ledger lock.** Opening a ledger now retries a busy lock for up to 2 seconds before reporting another writer: a program started at the same moment by another thread can briefly hold a copy of the lock (seen as an occasional test failure in CI). Paths read from the command line or settings are validated before use (installer state files, Jellyfin's key file).
- **Slimmer release.** Removed `INSTALLATION-GUIDE.pdf`, a v0.21.0 walk-through nothing linked to any more (the README is the current guide). Out-of-date guidance in the docs was corrected: old install paths and commands (for example NOTIFICATIONS.md's test command pointed at v0.15.1), DASHBOARD.md's claims that the dashboard is local-only and can still run in Python, and "use the v0.10.0 installer" in RECOVERY.md. DASHBOARD, NEXTCLOUD, HEARTBEAT and SERVER-OS guides are now linked from the README. Upgrade code for older releases is kept on purpose: it moves existing servers forward safely and protects old backups.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.25.0 — 2026-10-19

### Added: checksum ledger and integrity rules for every backup
Every backup tree (the HDD photo archive, its USB copy and the USB Nextcloud copy) now has a checksum ledger, `.neko-ledger.json`. See STORAGE.md, "How backups are verified".
- **Immutable checksums.** A file's SHA-256 is recorded when a copy of it is first verified and is never replaced, even when the file on a drive changes, so damage can never become the expected content.
- **Unverified files are flagged.** Files from before the ledger stay unverified (counted in the job log) until two independent copies agree (the archive and the Immich original, or the HDD and USB copies); then the agreed checksum is recorded.
- **HDD vs USB vs ledger.** The HDD matches and the USB doesn't: the USB copy is repaired from the HDD (the damaged one is kept in `neko-damaged/`). The USB matches and the HDD doesn't: the USB copy is kept, the HDD file is reported and never copied onto the USB drive. Neither matches: both are kept untouched and the job fails as CRITICAL. No checksum and the copies differ: both are kept and reported. The weekly job finishes every copy first, then fails with the file names.
- **A damaged archive file is no longer taken for an edit.** Before, a rotted archive file looked like a changed photo and got a new dated version. Now it is compared with its checksum. If the Immich original still matches, the archive file is repaired from it; otherwise it is reported.
- **Three-checksum copies.** Every copy is hashed while it streams, fsync'd and read back from disk, and the source is hashed again. It is published only when all three match and the source's size, modification and status-change times did not change. A source rewritten mid-copy (even with its size and mtime put back) is refused.
- **Durable, ordered ledgers.** Each ledger is written to `.neko-ledger.json.<uuid>.tmp`, fsync'd, renamed and its folder fsync'd, always after the files it lists. A lock keeps it to one writer. The USB drive gets its copy of the archive ledger after the files.
- **Fast checks vs deep audits.** Size and dates are used only to skip unchanged files. Every 4 weeks every copy on every drive is read in full against its checksum, which catches bit rot that leaves size and dates unchanged.
- **Strict enumeration and restore.** Backup trees with a symlink, a special file or an unreadable entry are reported, never silently skipped. The recovery wizard checks every restored file against the ledger and stops at a damaged, missing or unreadable file. Ledger paths must be plain relative paths (no leading `/`, no `..`); a ledger with any other path is not trusted at all.
- **Damage shows on the dashboard and can be repaired.** Each job saves what its checks found in `reports/integrity.json`. The dashboard's Backups page shows each tree as intact or needing repair, with the number of unverified files, and raises an alert (also sent to your phone) when anything is damaged. The alert clears only when a later check finds nothing. The new recovery menu option **Repair damaged backup copies** fixes each reported file from whichever copy still matches its SHA-256 checksum (HDD, USB drive or the Immich/Nextcloud original). Files with no checksum whose copies differ are settled by the original, or by you, and then recorded. Damaged copies are moved aside, never deleted. Without this, a damaged HDD file would have failed the weekly job every week.
- **SHA-256 everywhere.** Every backup checksum (ledgers, copies, database copies, snapshots) is SHA-256; tests check the published FIPS 180-2 test values in both the backup program and the Python tools, and the ledger accepts nothing but 64-character SHA-256 values.

### Changed
- Version 0.25.0; the release folder is now `nekoserver-v0.25.0`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.
- The first runs after upgrading record checksums as files are copied. Existing backups are reported as unverified until the next 4-weekly full check confirms them against a second copy.

## v0.24.6 — 2026-10-19

### Fixed (from an outside review)
- **An upgrade waits for an unfinished monthly update.** A monthly update can only be finished (or rolled back) by the program version that started it, and the installer replaced that program without checking, so the new version refused the old update's notes (`Maintenance recovery identity mismatch`) and the apps stayed stopped until someone ran the old program by hand (reproduced). `install.sh` now checks first, before the system update or any NekoServer file changes, and the installer checks again before running anything. If an update from another version is unfinished, they stop and give the exact command: `sudo systemctl start nekoserver-maintenance-resume.service` (still the old version, since nothing was replaced), then run `sudo bash install.sh` again. The version check inside the update itself stays.
- **The dashboard and qBittorrent's peer port cannot be the same.** A custom `dashboard.port` equal to `media.torrent_port` passed both checks, and one of them could not start. Both checks now refuse it.

### Hardened (from a review of failure modes)
- **A database copy cut off by a full disk is never kept.** If the disk fills up while the Immich database copy is written, a program in between can still report success. The nightly database copy and the manual Immich snapshot now require `pg_dump`'s own end-of-dump line; a cut-off copy is removed and the job fails. (Monthly snapshots and file copies already failed on a write error and are checksummed.)
- **A system clock jump never deletes the newest database copy.** Copies are named by their time and the oldest are removed by name; after a clock jump the copy just made could sort as "oldest". The copy just made is now never removed, and a newest copy dated in the future marks the USB backup incomplete with a hint to check the clock.
- Containers that do not stop cleanly were already covered: monthly maintenance and nightly app snapshots allow 60 seconds, then refuse to continue if any container was killed (exit code 137), ran out of memory or is still running.

### Changed
- Version 0.24.6; the release folder is now `nekoserver-v0.24.6`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.24.5 — 2026-10-19

### Fixed (from an outside review)
- **The USB space check counts damaged photos that the weekly job will replace.** Since v0.24.4 the weekly mirror keeps a damaged USB copy aside and writes the archive file again in full, but the estimate still counted a same-size copy as already done (reproduced: 0 bytes estimated while the backup kept the damaged file and wrote a replacement; with large videos this could run the drive out of space unexpectedly). Photos copied from the HDD archive are now estimated with the mirror's own rules: a file named by a current-version note is compared by checksum every week, every file is compared when the 4-weekly full check is due, and a copy that does not match counts its full size.
- **Restoring the password files checks the snapshot's checksum first.** `backup_secrets.py --restore` (and the recovery menu's password option) checked only that the encrypted archive existed. Encrypted data does not reveal damage on its own: a damaged archive decrypted "successfully" into wrong passwords (reproduced). The checksum recorded in the snapshot is now compared before anything is decrypted or created; a damaged archive, or one without a recorded checksum, is refused and nothing is restored. (`monthly-recovery.py` already did this.)
- **Restarting apps after an interrupted backup waits for the drives and the shared lock.** `app-resume` and `host-resume` (run at boot after an interrupted nightly backup) restarted containers and Samba and removed their notes before checking the drives, and without the lock monthly maintenance holds (reproduced with the bundled runtime: with the lock held and the wrong drive mounted, they still started everything). They, the nightly app and host backups, the photo archive and database jobs and the music backup now all check the drives, take the shared lock, check the drives again and only then resume anything. Tests cover the check and the order.
- **A nightly app snapshot is published only if it matches what was listed.** File sizes were recorded when the files were listed; a file rewritten before it was copied (installer and settings files can have other writers while the apps are stopped) was copied in its new form under the old size, the job passed, and the restore check later rejected the snapshot (reproduced: 1 byte listed, 18 copied). Everything is now listed again after copying, and the staged copy is checked file by file (size and checksum) against its own list before it is published. If anything changed, nothing is published and the job fails clearly; it runs again the next night.
- **The dashboard cannot use an app's port.** `dashboard.port` accepted 8088, which Nextcloud uses, so one of them could not start. The dashboard and media import checks now share one list of the ports the apps use (Nextcloud and the private Tailscale addresses included).

### Changed
- Version 0.24.5; the release folder is now `nekoserver-v0.24.5`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.24.4 — 2026-10-19

### Fixed (from an outside review)
- **A damaged USB copy is replaced, never left as the "current" version.** When a photo's copy on the USB drive was damaged (reproduced: `AAAA` → `BBBB`, then the USB copy of `BBBB` changed to `ZZZZ`), the weekly job saved the good content under another name while the current-version note still pointed at the damaged file, and "newest only" recovery restored `ZZZZ`. The HDD archive never changes a file it has saved, so a USB copy that differs from it is damaged: it is now moved to `neko-damaged/<time>/` on the USB drive (kept, never deleted, and outside the folders recovery reads) and the verified archive file is copied back under its own name. Before the run counts as done, every file a current-version note names is compared by checksum with the archive and replaced if it differs, so this is caught every week, not only in the 4-weekly full check.
- **The USB space check includes the whole photo archive.** It compared the Immich library on the SSD with the USB drive, but the weekly job copies the HDD archive, which also keeps photos deleted from Immich and every saved version (reproduced: 0 bytes estimated while a kept photo was still to be copied). It now compares the HDD archive with the USB drive, and adds the photos on the SSD that the archive does not hold yet (they reach the USB drive the same week). The room-to-grow margin uses the archive's size when it is larger than the library.
- **Hardware video setup waits for backups and monthly updates.** It wrote Immich's graphics settings and restarted Immich without the lock that backups and monthly maintenance hold, so a rerun of the installer could restart Immich while maintenance needed it stopped for a consistent snapshot or a rollback (reproduced: with the lock held it still wrote the settings and started Immich). Recreating Immich and switching Jellyfin and Immich over now happen while holding that lock, after checking the drives; when a backup is running, an unattended run stops with a clear message and an interactive one waits for it.
- **Phone alerts no longer announce a recovery without proof.** The list of things that need evidence before "RECOVERED" is sent left out Nextcloud, monthly maintenance and the music backup, so a failed job that was merely running again, or Nextcloud with an unreadable state, produced a recovery message (reproduced with the bundled runtime). The list now comes from the same app and job lists the dashboard uses, and recovery is only announced after a passed job or a running, not unhealthy app. A test checks every app and job.
- **A manual Immich snapshot records the version that made its database.** `recover.py snapshot --apply` read the Compose settings, the Immich version, the exact images and the running services before taking the lock that monthly maintenance holds. If an update finished in between, the snapshot paired the upgraded database with the old version and images, and still passed its checks (reproduced: database from v2.0.0, snapshot recorded v1.0.0). All of that is now read, and the drives checked again, only after the lock is taken.

### Changed
- Version 0.24.4; the release folder is now `nekoserver-v0.24.4`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.24.3 — 2026-10-19

### Fixed (from an outside review)
- **A failed monthly update can roll back with encryption on.** Since v0.24.2 each app's `.env` and Nextcloud's `config.php` go only into the encrypted part of the snapshot, but the automatic rollback restored from `data.tar` alone, so a failed update could leave Nextcloud without its configuration and the apps without their passwords. While an update runs, a root-only copy of those files is now kept on the data SSD (where the live files already are, never in the portable snapshot). The rollback checks it against its checksum and puts the files back before the old apps start, unattended. The copy is removed when the update or its rollback is over. If it is missing or damaged, the rollback stops and points to `monthly-recovery.py --secrets`. A test runs a failed update with encryption on.
- **"Restore the newest version" restores the content you last had.** After an edit was undone (`AAAA → BBBB → AAAA`), the backup correctly made no new copy, but recovery picked the dated `BBBB` because it had the latest date. Version dates also came from the file's own timestamp, which can be set back. When a file has saved versions, the backup now keeps a small hidden note (`.name.ext.neko-latest`) naming the copy that matches the file as the backup last saw it, and recovery restores that one. New version dates are the time the backup saw the change. The weekly USB job mirrors the HDD archive's notes as they are. Backups made before this release have no notes; recovery then uses the newest date, as before.
- **The USB drive's Immich database copy is checked.** A missing database copy, one more than 8 days old, or one made by an older release without a note now marks the weekly USB backup **incomplete** on the dashboard (it passed before). Each database copy now gets a `.sql.json` note when it is made, with the Immich version that made it (not the version installed when the USB copy runs), the time and its checksum. The checksum is checked before copying to the USB drive (a damaged copy is never copied) and a damaged USB copy is replaced. `IMMICH-VERSION.txt` names the version of the newest copy.
- **No database password left behind by an Immich update.** The update's new Immich settings, `.env` included, were written into the snapshot folder on the HDD and stayed there in plain text. They are now prepared in the private SSD work folder and removed after the update; copies left in older snapshots are deleted the next time maintenance runs.
- **A saved USB drive must be a separate disk too.** The drive picker refused another partition of the media HDD or the system disk, but a drive already named in the settings skipped the picker. Setup now refuses it when it is plugged in, and the weekly job checks before every run (through partitions, encryption and LVM) that the USB drive shares no disk with the system, the SSD or the HDD.
- **The USB space check counts same-size edits.** It treated a file as already copied whenever the sizes matched. It now decides like the backup itself: a copy of the same size written after the file last changed counts; otherwise the contents are compared (including saved versions), so an edit of the same size needs room again.
- **Turning Nextcloud off waits for backups and monthly updates.** Stopping a disabled Nextcloud skipped the lock that monthly maintenance and the backups hold, so it could stop Nextcloud during an update, fail its health check and trigger a rollback that started Nextcloud again. It now waits for that lock, and if an unfinished update is waiting to be resumed (which would start Nextcloud again) it says so instead of stopping it.

### Changed
- Version 0.24.3; the release folder is now `nekoserver-v0.24.3`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release.

## v0.24.2 — 2026-10-19

### Fixed (from an outside review)
- **`install.sh` exited silently before setup.** It called `df -P --output=avail`, which GNU df rejects; with `set -euo pipefail` and the error hidden, the installer stopped without a word. It now uses `df --output=avail`, and if the space cannot be measured it says so plainly and continues.
- **Weekly backups could miss a replaced file.** A copy was trusted when its size matched and it was written after the source's *modified* time, which tools that preserve timestamps can set back (reproduced: `AAAA` backed up, replaced by `BBBB` with the old timestamp, nothing copied). The check now uses the source's *status-change* time (ctime), which any rewrite or replacement moves forward and which cannot be set back. In addition, every 4 weeks the archive and USB jobs compare every existing copy by checksum.
- **Turning on the dashboard's Tailscale address broke the dashboard service, local access included.** The service passed `--public-host`, which the runtime's option table did not accept. The option is registered.
- **Incomplete USB backups were reported as successful.** When Nextcloud files were skipped (in use) or refused (names exFAT cannot store), the weekly job still recorded success. It now records **partial**, with counts and up to 50 file names; the dashboard shows *Incomplete* with the files, phone alerts warn, and it does not count as a full success.

- **Password files are no longer in plain text in monthly snapshots.** Encrypting `APP-CREDENTIALS.txt` left other copies readable: each app's Compose `.env` (database and Nextcloud admin passwords) and Nextcloud's `config.php` in `data.tar`, and the resolved app definitions (`*-old.json`, `*-new.json`, `*-rehearsal.json`, `result.json`). The `.env` files and `config.php` now go only into the encrypted `secrets.tar.cms` (left out of `data.tar`), and the saved definitions have their password values blanked once the update or its rollback is over (they are needed until then). Snapshots made before this release stay as they were until retention removes them. Without a backup key the files stay in `data.tar` so the snapshot remains restorable.
- **The USB drive can rebuild Immich on its own.** It held the photos but not the database, so albums, faces and users needed the SSD or HDD. The weekly USB job now also copies the newest Immich database copy (the one made that night; the newest 4 are kept) and `IMMICH-VERSION.txt` with the Immich version that made them (never the database password). RECOVERY.md has a "Rebuild Immich from the USB drive" section.
- **The recovery wizard described file versions backwards.** It called the dated `.neko-<date>` copies "older versions"; they are the later edits. It now offers to restore only the newest version of each file under its own name (the default), shows the date of each file that had several versions, and explains the naming correctly when every version is copied.
- **Every restore checks free space first.** Nightly snapshot restores, monthly snapshot unpacking and loading saved app versions now use the same check as photo and Nextcloud restores (refuse if less than 5 GB or 5% would be left free).
- **Nightly app and host backups use the configured timezone**, like every other schedule (they ran in the system's own timezone). A test checks every generated timer.

- **The USB backup must be a separate physical disk.** The picker excluded the SSD's and HDD's own filesystems but not other partitions on the same disks, so a second partition of the media HDD (or of the system disk) could be chosen, and one disk failure would take both copies. Only partitions on a disk that holds neither the system, the SSD nor the media HDD are offered now.
- **Phone alerts cover Nextcloud and monthly maintenance.** Notifications used a list of known alert names that left out `app:nextcloud`, `backup:maintenance`, `backup:music` and the new major-update notices, so those were shown on the dashboard but never sent. A test now checks every monitored app and job has a notification.
- **The Tailscale acceptance check accepts the installer's own routes.** It compared against the apps only, without the dashboard route the installer adds, and failed. Installation and the check now use one route calculation (`tailnet_routes`).
- **Failures say why and where.** The runtime printed one generic message and dropped every command's error output. It now keeps a short, sanitized reason (anything that looks like a password or key removed) and the step it was on ("copying photos and videos to the USB drive"), in the job report, on the dashboard ("Failed while …: …") and in its error output.

- **Old full snapshots on the USB drive are no longer removed automatically.** Releases before v0.21.1 wrote full monthly snapshots (photos and Nextcloud files included) to the USB drive, and the weekly job removed them once current backups existed, without checking that their files survive elsewhere. A file deleted from the server long ago could exist only there. The weekly job now keeps and lists them; the recovery menu (`sudo bash install.sh --recover`, "Old full snapshots on the USB drive") shows their dates and sizes, offers to copy them to the HDD first, and removes them only when you type DELETE. The automatic cleanup code is gone.
- **qBittorrent's music category must point to the music download folder.** Setup accepted an existing `music` category saving to `/data/downloads` (on the HDD, where Lidarr does not look) and reported success. Music must save to `/data/downloads/music` (on the SSD); a wrong but empty music category is corrected, one with torrents stops setup with instructions. TV and movies may still use the shared `/data/downloads`.
- **Turning Nextcloud off stops an installed Nextcloud.** `"enabled": false` only skipped installation, so an existing Nextcloud, its database, Redis and cron kept running and restarting. Its containers are now stopped (files and database kept; they stay stopped after a reboot), and turning it back on starts them again.

- **`--config` reaches the wizard and recovery.** `sudo bash install.sh --recover --config FILE` (and `--wizard --config FILE`) accepted the option but used the settings next to the installer, so recovery could look for backups on the wrong drives. Both now use the chosen file; without `--config` they use `my-config.json` as before.
- **Nextcloud acceptance results no longer turn the dashboard's acceptance panel to "unknown".** Python writes a manual check named `cloud_client` that the Rust dashboard did not know, so it treated every cloud/full report as invalid. It is known now, and a test checks that every manual check Python can write is known to the dashboard.
- **A pending app login can be corrected.** If creating an app's account did not finish and you completed the app's setup yourself with another login, the account tool kept retrying the saved login and never offered to change it. It now offers to enter the login you used; that switches the app to "existing account", so it is never created or reset.

- **The USB space check no longer counts old backup versions as free room.** It added everything already on the USB drive to its free space, as if those files could be reused. The backup only ever adds: earlier versions stay, and a changed file needs its full size again. With 100 GB of new files, 30 GB free and 150 GB of earlier versions, it gave no warning. It now adds up what the next weekly copy still has to write (files not on the drive yet, files whose copy differs, and this week's Immich database copy) and compares that, plus room to grow, with the free space.
- **An interrupted first setup of Immich or Nextcloud now finishes on the next run.** Each writes several settings files; stopping between them left a half-written set that every rerun refused ("Incomplete … deployment"). `compose.yaml` is now always written last, so it marks a finished step. A rerun that finds only the earlier files completes the step: Immich keeps the `.env` it wrote (its version and database password); Nextcloud writes its files again, since nothing has started yet. Half-written sets left by older releases are completed the same way as long as the app has no database yet; once it has one, the files are still kept for inspection.

- **`--config` paths are checked before they are read.** The installer, the setup wizard and recovery now accept only a `.json` file, with no `..` and no symlinks along the path (flagged by SonarCloud as a possible path traversal).

### Added: tests of how the pieces connect
- `tests/test_integration.py` runs the real `install.sh` preflight with the real `df` (only pacman, network tools and system identity stood in for), and checks every runtime command the installer writes into a systemd unit (22 commands) against the runtime's own option table, and against the bundled binary whenever it matches its sources. Both reported blockers fail these tests.

### Fixed
- **Dashboard app buttons work on the phone.** Opened over Tailscale, the dashboard's app buttons still pointed to `http://127.0.0.1:…`, which on a phone means the phone itself. They now open each everyday app's private Tailscale address (Jellyfin, Seerr, Immich, Navidrome, Nextcloud); the admin apps, which are only reachable on the server, say "Opens only on the server itself" instead of failing.

### Changed
- Version 0.24.2; the release folder is now `nekoserver-v0.24.2`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (version change only).

## v0.24.1 — 2026-10-19

### Added
- **Dashboard on your phone.** The read-only dashboard (drives, apps, backups, alerts) now also has a private Tailscale address, `https://<server>.ts.net:8448/`, on your own devices only (Tailscale Serve, never Funnel). It is on the phone setup page and the finishing screen. The dashboard server accepts only its loopback names and this server's own Tailscale name, and has no way to change anything. `"remote": false` under `"dashboard"` keeps it on the server only.
- **Hardware video in Jellyfin and Immich.** A new step, *Video using the graphics chip*, finds the graphics chip, installs its video drivers, checks from inside Jellyfin that the chip really decodes video, then turns on hardware transcoding: Quick Sync on Intel, VA-API on AMD, in both Jellyfin and Immich (Immich's server also gets the graphics device, kept across monthly updates in a `hardware.yaml` next to its Compose file). A setting you already chose in either app is kept; without a usable chip (or with NVIDIA) both apps keep working in software. See HARDWARE-VIDEO.md.
- Shared `gpu.py` for graphics detection (TV and hardware video).

### Fixed
- **Music no longer stays "unfinished" without Firefox.** Its optional desktop shortcut needed Firefox, which only the TV setup installed; with the TV extra turned down, music (and the finishing screen) stayed "needs setup" forever. A missing browser now just skips the shortcut; music works in any browser and on phones.

### Changed: less duplicated code (same behaviour)
- `app-recovery.py` and `host-recovery.py` were two near-identical 140-line copies. Both now share `snapshot_restore.py`; the commands and their output are unchanged, and the restore logic is covered by tests for the first time.
- One yes/no question (`guided_setup.yes_no`) replaces five copies (setup wizard, space check, recovery wizard, optional extras, guided steps).
- One Arch/Nyarch check (`neko_common.arch_host`) replaces three (Tailscale, TV, recovery); it also tolerates a missing or unusual `/etc/os-release`.
- One drive-list command for all drive pickers.
- Rust: one monthly-snapshot listing for maintenance, the weekly USB job and the dashboard, and one Immich database-copy name check.
- Version 0.24.1; the release folder is now `nekoserver-v0.24.1`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (Rust sources changed).
- Existing servers: add `"hardware_video"` after `"accounts"` in the `full` profile of `my-config.json` (or start from the new template), then run `sudo bash install.sh`. The dashboard's Tailscale address is added on that run too.

## v0.23.3 — 2026-10-19

### Fixed
- **Old full snapshots on the USB drive were removed once an HDD snapshot merely existed.** The weekly job now also checks that snapshot's archives against their checksums before removing them; a missing or altered archive keeps the USB snapshots.
- **The Seerr permission check still assumed user 1000.** Since v0.23.2 Seerr's folder belongs to your user, but the readiness check still checked it as 1000:1000 and reported a false "needs setup" for other users. It now checks the configured user, like every other app.
- **The system disk is checked before the system update.** The update and packages go on the system disk, before the drives are picked; with less than 5 GB free there, `install.sh` now stops before changing anything and says how to free space. (The SSD and HDD are still checked after you pick them, before any app is installed.)
- **Monthly retention could delete the last good snapshot.** Snapshots beyond the newest 3 were deleted without checking that the 3 kept are intact. If any kept one fails its checksum check, nothing older is deleted that month, and the log says why.
- **Running the installer during a night-time backup no longer fails with "Another recovery operation is active".** It waits for the backup (up to 30 minutes, and says so), then explains what to do if it is still running.
- The home-network step and the README now say to reserve the server's address in the router, so the home addresses keep working after a restart.
- Finishing screen: a list join no longer uses `sum()` (SonarCloud).

### Changed
- Version 0.23.3; the release folder is now `nekoserver-v0.23.3`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (Rust sources changed).

## v0.23.2 — 2026-10-19

### Fixed (from an outside review)
- **A monthly backup's SSD copy could be deleted while the HDD copy was missing or damaged.** Old SSD copies of monthly snapshots were removed when their manifest matched the HDD's, without checking the HDD archives themselves. Now the SSD copy is removed only when the HDD run is complete (restore-tested) and every HDD archive matches its checksum. Otherwise it stays, as possibly the only good copy.
- **A failed drive space check did not stop the installation.** Docker, the apps, Immich, Nextcloud, backups and maintenance still ran after the check failed (or you answered no). Every step that writes to the drives now waits for it; Tailscale, which does not, still runs.
- **Seerr could not use its settings folder with a user other than 1000.** It runs as your user (`media.uid`/`gid`), but its folder was created for 1000:1000 with mode 0750. The folder is now created for your user, and an existing one owned by 1000:1000 is handed to your user (that folder only; links are not followed).
- **A correct nightly app-backup setup failed its readiness check.** Setup writes the retention setting into the backup's private settings, but the check expected them without it and reported "needs setup". Both now use one shared definition.
- **The finishing screen could say "ready" with missing or unreadable state.** It now checks every step the installation is meant to run; a step with no record counts as unfinished.
- **The USB space check used the drive's size, not its free space**, so a large but nearly full drive passed. It now measures free space, plus what an earlier weekly copy already holds there (opening the drive read-only if needed).

### Fixed
- **No stale "newer Nextcloud" warning after an approved upgrade.** In the month an approved Nextcloud major was installed, maintenance first recorded "Nextcloud 32 is available (you have 31)" and the dashboard kept showing it for a month. The check is now skipped in the month a major is being installed.
- **Approving an Immich major survives a fix release.** The approval had to be the exact release (`"v3.0.1"`), so it stopped matching if Immich published v3.0.2 before the update night. You can now approve the major itself (`"immich_major_update": "v3"`); an exact release still works.
- **Acceptance checks leave out extras you turned down** (TV, phone alerts, outage alerts), so they no longer stay "not done" on the dashboard.
- **Answering "no" at the wizard's first question no longer says "Nothing was changed"**: by then the system update and packages are already installed, and it now says so.
- Docs: a big Nextcloud can take longer than the 5-minute health wait to upgrade; MONTHLY-MAINTENANCE.md explains raising `health_wait_seconds`.

### Changed
- Version 0.23.2; the release folder is now `nekoserver-v0.23.2`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (Rust sources changed).

## v0.23.1 — 2026-10-19

### Changed: install order
- **The system is updated first.** `sudo bash install.sh` now runs a full `pacman -Syu` (with the Arch keyring first, as Arch recommends) before installing anything, so the apps and their dependencies install at their current versions. If the update installed a new Linux kernel, it stops and asks you to restart, then run the same command again: Docker networking and Tailscale need the running kernel's modules. The recovery wizard (`--recover`) skips the update.
- **Every system package the apps need is installed up front**, before the wizard starts: `docker`, `docker-compose`, `tailscale`, `caddy`, `samba`, `hdparm`, `smartmontools`, `qrencode`, `xdg-utils`. A missing package now stops the setup at the start instead of halfway. (Installing Docker does not start it; the Docker step still sets it up on the SSD.)
- **Tailscale comes right after the system check**, before the drives and apps. The Tailscale addresses for the apps are set up before the home-network addresses.
- **The USB backup drive is chosen with the SSD and HDD**, so the early space check covers it. Before, it was only chosen at the weekly-backup step near the end, and the USB check never ran on a first install.

### Fixed
- **Weekly photo and Nextcloud copies no longer re-read the whole library.** They only ever copied missing files, but checked every existing copy by reading the photo and the copy in full (SSD and HDD, then HDD and USB) each week. A copy with the same size, written after the photo last changed, is now skipped without reading it; new and changed files are still copied and checksum-verified.
- **New major versions of Immich and Nextcloud are no longer silent.** Monthly maintenance recorded a new Immich major only inside the snapshot folder, and never checked Nextcloud at all, which stays on its installed major. Both now show on the dashboard, and you can approve one in `my-config.json` (`immich_major_update`, `nextcloud_major_update`); the next monthly update installs it with the usual snapshot, restore test and automatic rollback. Nextcloud is moved one major at a time.
- **Drives the desktop already opened (`/run/media/...`) can be chosen as the SSD or HDD.** Before, a freshly plugged-in drive was missing from the list.
- **Drive prompts no longer mention "1TB" and "12TB"**, and you confirm a drive by typing its short name (such as `sdb1`) instead of its long UUID.
- **Missed weekly backups run at the next start-up** (the PC was off on Sunday night) instead of being skipped for that week.
- Samba explains the password it asks for.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (Rust sources changed).
- Existing settings keep their old step order (it still works); the new order applies to new settings files.

## v0.23.0 — 2026-10-19

### Fixed
- **Running the installer again no longer repeats finished steps.** The Tailscale HTTPS step is skipped when MagicDNS and HTTPS are already on, the phone walkthrough is skipped when it was already confirmed for the same addresses (the QR page is still refreshed), and TV hardware tests already confirmed are not asked again.
- **Optional extras can be turned down.** TV setup, phone alerts (ntfy) and the outage monitor were part of the main installation with no way to say no, so servers without them stayed "almost ready" for good and were asked again on every run. Each is now asked once; `no` is saved as `"wanted": false` and counts as done. Change it to `true` to set one up later.
- **The drive space check no longer blocks a re-run.** Its minimums are for a new install; once Docker is on the SSD, low space is reported but nothing is stopped.
- **The phone steps and the QR page show the real password-list path** on your data SSD instead of always `/srv/nekoserver/...`.
- **The recovery wizard never shares the USB drive with the weekly backup** (it takes the same lock, and says to try later if the backup is running), so the backup cannot unmount the drive in the middle of a restore. It also checks free space first and refuses a restore that would leave less than 5 GB (or 5%) free.
- **TV setup installs the right Vulkan driver** for Intel or AMD graphics (it always installed the Intel one). With NVIDIA only, it points to the Arch wiki instead of guessing a driver.

### Changed
- Version 0.23.0; the release folder is now `nekoserver-v0.23.0`.

### Upgrade notes
- The bundled runtime must be rebuilt for this release (the version changed; the Rust sources did not).
- The first run after upgrading asks the three optional questions once (unless the extra is already set up).

## v0.22.0 — 2026-10-19

### Added
- **Setup wizard: `sudo bash install.sh`.** One command, no options. It explains what will happen, creates `my-config.json` by itself (your timezone and user filled in), runs the whole installation with every guided pause, and continues where it stopped when run again.
- **Early drive space check**, right after the drives are chosen and before anything is installed. It stops with a plain explanation if the SSD or HDD is too small (under 20 GB / 50 GB free) and warns, with a yes/no to continue, below the recommended sizes or when the USB drive is too small for the photos and Nextcloud files.
- **Tailscale in the main installation.** The wizard pauses to explain Tailscale, opens the sign-in page, and turns on secure addresses. Jellyfin, Seerr, Immich, Navidrome and Nextcloud get private addresses that work anywhere on your own devices: Tailscale Serve, never Funnel, no router changes. The admin apps stay on the server.
- **Phone setup, app by app, with a QR-code page.** For each app: which phone app to install (iPhone and Android), what to type, and which username to use. Passwords are never shown; the steps say where they are. The page is at `/usr/local/share/nekoserver-pages/phone-setup.html`.
- **Finishing screen**: what's done, what still needs you (in plain words), your home and Tailscale addresses, where the passwords and phone page are, and what to do next.
- **Recovery wizard: `sudo bash install.sh --recover`.** A menu for photos, Nextcloud files, the password list, app settings, Steam/Samba settings or a monthly snapshot. It lists backups by date, restores into a new folder only, and explains how to put things back.
- `"timezone": "auto"` (the new default) uses the PC's own timezone.

### Fixed
- **Old monthly snapshots on the USB drive are removed only when it is safe.** Before, they were removed after any weekly run, even one where Nextcloud files were skipped (in use, or names exFAT cannot store). Now the weekly job keeps them unless this week's copies were complete and a restore-tested monthly snapshot (plus, if they covered Immich, an Immich database copy) is on the HDD. It logs why it kept them.

### Changed
- Version 0.22.0; the release folder is now `nekoserver-v0.22.0`.
- The Tailscale and phone steps are rewritten in plain language.

### Upgrade notes
- **Existing servers:** add `"capacity"` after `"storage"`, and `"tailscale"`, `"gateway_tailnet"` after `"gateway_lan"`, in the `full` profile of your config. Or start from the new template; the wizard creates one if `my-config.json` does not exist.
- The bundled runtime must be rebuilt for this release (Rust sources and version changed).
- A monthly update interrupted *during* the upgrade from 0.21.1 cannot be resumed by 0.22.0 (it refuses a journal from another version); finish or resolve it with 0.21.1 first.

## v0.21.1 — 2026-10-19

### Changed: what is backed up where
- **USB drive: only add-only copies of Immich photos/videos and Nextcloud user files.** The weekly USB job now also copies each Nextcloud user's own files (not previews, trash or caches). Monthly maintenance no longer writes to the USB drive or needs it connected; the full monthly snapshots older releases put there are removed by the weekly job once its own copies succeed.
- **HDD: software, OS and photos.** Nightly app-state and host-state snapshots, the weekly add-only photo copy and Immich database dump, and the monthly pre-update snapshot of app settings, databases and container images. The monthly snapshot no longer contains the Immich photo library or Nextcloud files; its restore test checks the Immich and Nextcloud databases by SQL instead of starting those two apps.
- **Add-only copies never fail on a changed file.** A file that changed since it was copied (an edited document, an updated `.xmp` photo sidecar) used to fail the whole job ("Collision or changed original"). It is now kept beside the old copy as `name.neko-<date>.ext`; nothing is overwritten or deleted.

### Fixed
- **Lidarr imports no longer copy music.** Lidarr now mounts the SSD library once at `/data`, so `/data/downloads/music` and `/data/music` share one mount. Previously they were separate bind mounts, so imports failed to hardlink/move (EXDEV) and fell back to copying, doubling SSD use while seeding. Container paths and app settings are unchanged; mount checks in `acceptance.py`, `media-doctor.py`, `media-health.py` and the Rust runtime were updated to match.
- **Seerr honours `media.uid` / `media.gid`** instead of a hardcoded `1000:1000`.
- **Nextcloud works on both gateways.** Applying `remote_access` after the LAN gateway replaced Nextcloud's `overwritehost` with the Tailscale name, breaking Nextcloud on the home network for devices without Tailscale. Gateways now only add their address to `trusted_domains`; a gateway-set `overwritehost` from v0.21.0 is removed. The Docker hop is added to `trusted_proxies`, so Nextcloud sees real client addresses for login throttling and logs.
- **Monthly maintenance no longer fills the SSD and blocks itself.** Each month it copied the full snapshot (all photos, Nextcloud files, images) onto the SSD as well, and never deleted any, so the free-space check soon failed and container updates stopped. Snapshots now go to the HDD only, old SSD copies are reclaimed once the same run is on the HDD, and the newest `maintenance.keep_snapshots` complete snapshots (default 3) are kept.
- **Nightly app backups failed every night with the default apps.** qBittorrent's SSD music-downloads mount (and now Lidarr's SSD library) counted as "unmanaged writable state". The SSD library is media, not app state, and is now allowed.
- **Nightly app and host backups no longer abort on one odd file.** Symlinks, sockets, FIFOs, devices and nested filesystems are skipped and listed in the manifest; hard-linked files are copied normally.
- **Monthly updates no longer require a configured USB drive.** Maintenance still listed the USB photo backup as a required module, so without a USB drive set up the installer blocked it and monthly updates never ran.
- **Overlapping night jobs no longer fail each other.** The weekly photo backup, monthly maintenance and nightly app/host backups share one lock, which failed immediately when busy: the Sunday app backup failed whenever the photo job ran long, the nightly backups failed on maintenance nights, and maintenance was skipped for the month when the 1st was a Sunday. Scheduled jobs now wait up to 3 hours (app/host backup service limits raised from 2 h to 6 h to allow for it).
- **Weekly Immich database dumps no longer pile up forever.** Each week added another full `.sql` dump to the SSD and HDD (often hundreds of MB to GBs). The newest `photos.database_keep` dumps (default 8, about two months) are kept on each drive; `0` keeps all.
- **Jellyfin starts on machines without a GPU.** `/dev/dri` is only passed through when it exists.
- **Weekly Nextcloud copy to an exFAT USB drive** skips (and lists) files whose names exFAT cannot store, such as `Meeting 10:30.docx`, instead of failing the job.
- **Fresh Nextcloud installs avoid a brand-new major** (x.0.0/x.0.1) and install the previous major, since the Docker image can lag the release.
- **Password restore** accepts only absolute snapshot/destination paths without `..` or symlinks, and checks the snapshot is a real monthly snapshot (SonarCloud findings).
- CI: actions pinned by commit, Rust pinned to 1.99.1, PyYAML installed by hash from wheels only.
- **Timezone is configurable.** A new top-level `timezone` config key drives container `TZ`, Immich's `.env` and every systemd timer. It falls back to the old `media.timezone` / `maintenance.timezone` keys, then the host's `/etc/localtime`, then UTC. The default stays `Asia/Jerusalem`.

### Removed
- **Python fallback backend.** Every scheduled job and background service runs the bundled Rust program. Configs that say `runtime.backend: python`, or have no `runtime` setting, are treated as Rust; rerun the installer once to rewrite their units. Deleted: `photo-preserve.py`, `photo-preservation-job.py`, `photo-backup.py`, `photo-weekly.py`, `immich-db-backup.py`, `job_status.py`, `modules/_runtime.py`, `dashboard_server.py`, `gateway_guard.py`. `dashboard_collect.py`, `storage-guard.py` and `media-health.py` stay: they are libraries or manual tools.
- **Unused tools:** `media-doctor.py`, `migrate-docker.py` (referenced by nothing).
- **Historical docs and old test output:** `AUDIT.md`, `INSTALLATION-REVIEW.md`, `PLAN-REVIEW.md`, `RELEASE-CONTENTS.md`, `audit-evidence/`, and old version notes at the top of several docs. Tests now run in CI instead.
- Unused imports and one unused variable.

### Added
- **App password list encrypted in monthly HDD snapshots** (it is never written to the USB drive), opened with your sudo password (`backup_secrets.py`). The installer asks for the sudo password once and checks it; nightly runs need no password. Restore with `monthly-recovery.py --secrets` or `backup_secrets.py --restore`.
- **Retention** for monthly (`maintenance.keep_snapshots`, default 3) and nightly (`app_backup.keep_snapshots`, `host_backup.keep_snapshots`, default 14) snapshots. `0` keeps everything. Incomplete runs and anything the worker did not create are never deleted.
- **Optional qBittorrent peer port** (`media.torrent_port`, default closed). It is the only port allowed beyond localhost, and the installer, monthly worker and acceptance checks refuse any other.
- Docs: device certificate checks for phones/TVs on the LAN gateway.
- Upgrade path: unedited v0.21.0 Lidarr and Seerr manifests are recognised and migrated (`previous_templates()` in `modules/media.py`), alongside the existing Navidrome migration.
- Regression tests: `tests/test_review_fixes.py`, `tests/test_gateway_cloud_origin.py`, `tests/test_backup_secrets.py`, and Rust tests for retention, encryption, skipped files, the peer-port rule, versioned add-only copies, the Nextcloud copy and USB cleanup.
- GitHub Actions CI: Python compile/lint/tests, `docker compose config`, `cargo fmt`/`clippy`/`test`, a check that the bundled runtime matches its sources, and a static musl runtime build that can commit the rebuilt binary.
- `.gitignore`.

### Upgrade notes
- The bundled `runtime/bin/nekoserver-runtime` must be rebuilt for this release (Rust sources and version changed). Run the CI workflow with **commit_runtime**, or `python3 runtime/build.py` as a normal user.
- Rerunning the installer upgrades unedited v0.21.0 Lidarr and Seerr manifests in place, keeps the old one as `compose.before-v0.21.1.yaml`, and recreates those containers. A manifest you edited by hand is left alone and reported, as before.
- Rerun the installer interactively once so it can ask for your sudo password and create the backup key. Until then, monthly backups leave the password files out (they are never stored in plain text).
- **Old backups are deleted.** On the first successful runs after upgrading: HDD monthly snapshots beyond the newest 3, nightly snapshots beyond the newest 14, Immich database dumps beyond the newest 8, v0.21.0's SSD copies of monthly snapshots, and (after the weekly USB copy succeeds) every old full monthly snapshot on the USB drive. v0.21.0 monthly snapshots contain the password list in plain text; the HDD ones go once they fall outside the retention count. Set the `keep_snapshots` values before upgrading if you want to keep more.
- Rerun the `photo_backup` module (or the full profile) so the weekly USB job picks up the Nextcloud copy. The first run copies every Nextcloud file and can take a long time.
- `maintenance.require_external` is no longer used.
- Reapply the gateways (`full`, then `remote_access`) to apply the Nextcloud fix.
- The installation guide PDF still shows v0.21.0 paths; substitute `v0.21.1`.
