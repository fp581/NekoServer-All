# Guided setup: what it asks, and what to answer

`sudo bash install.sh` sets up your whole server in one go. It stops whenever it needs you, explains what to do, and waits for your answer. This page walks through every question in the order you will see it, and says what to answer.

The technical details (how the setup window works inside, every guided step, running without a screen) are at the end, under [For administrators](#for-administrators).

## Before you start

Have these ready:

- **Your drives, plugged in.** Each can be new and empty, or already formatted (ext4 is the safe choice). Setup never formats a drive that has anything on it. It prepares a new, empty drive only when you choose it.
  - A fast one for the apps, best an SSD. Setup calls it the apps drive. It needs at least **20 GB** free. **100 GB** or more is recommended.
  - A big one for your films and the backups, often a hard drive (HDD). Setup calls it the media drive. It needs at least **50 GB** free. **500 GB** or more is recommended.
  - If you have one, a USB drive for the weekly USB copy: the USB backup drive. It must be a drive of its own, formatted ext4 or exFAT, with at least 18 GB.
  - One drive can also hold everything, even the system drive (the drive Linux runs from).
- **Your phone**, with its app store working.
- **About an hour**, and the server connected to the internet.
- **A backup password** you choose now and write down (8 characters or more). It opens the saved app logins in your backups if you ever rebuild the server ([step 6](#6-app-passwords)). Setup makes every other password and the dashboard PIN for you, unless you want to choose your own.

Then start setup:

1. Open a **terminal**: press **Ctrl+Alt+T**, or open the apps menu and search for **Terminal**.
2. Type this line and press Enter. It downloads the install file and starts it, and the install file starts setup:

   ```bash
   curl -fLo nekoserver-install.sh https://github.com/fp581/NekoServer-All/releases/latest/download/nekoserver-install.sh && bash nekoserver-install.sh
   ```

   If the terminal says that it does not know `curl`, put `wget -O` in place of `curl -fLo`.

3. If you downloaded NekoServer with `git clone` instead, type these two lines, pressing Enter after each:

   ```bash
   cd NekoServer-All/nekoserver
   sudo bash install.sh
   ```

`sudo` asks for **your own login password**. Nothing appears while you type it. That is normal. Press Enter when done.

How to answer:

- In the terminal, type the answer and press Enter: `yes` or `no`, a number from a list, or a password.
- **Ctrl+C** stops setup at any time.
- Running `sudo bash install.sh` again later continues where it stopped. Finished steps stay finished.

## What setup asks, screen by screen

### 1. The check of the computer, then getting the server ready

Before it changes anything, setup looks at the computer and shows you what it found:

- **Must be fixed first:** setup cannot go on until this is fixed. Each line says what to do. Fix it, then press **Check again** (in the terminal: type `again`).
- **Good to know before you go on:** setup can go on, but you should know this first. An example is a computer with little memory.
- **What we found:** facts about the computer, such as its Linux, its drives and its graphics chip.

Below that, setup lists what it is about to change on the computer, and what it never does. To test the internet connection, it asks GitHub, Docker and your Linux's package servers whether they answer. It sends nothing about you.

Press **Go on to setup**, or type `yes` in the terminal. If you stop here, nothing on the computer has been changed.

- The check is written in Python. If your Linux does not have Python yet, setup asks before it installs it. On Arch, that means a full update of the system first.
- On a server that already runs NekoServer, you see a short form: only what must be fixed, what is good to know, and what changes this time.
- To run only the check, use `sudo bash install.sh --readiness`. You can do that as often as you like.
- An upgrade from the dashboard never asks this question.

**Then setup gets the server ready.** This takes 5 to 15 minutes and asks no questions.

Setup installs its **setup tools** (the programs it needs itself), and looks for a ready-made NekoServer background program that matches this release. If there is none, or it fails its check, setup builds the program on the server.

- The terminal shows a lot of text. You don't need to read it.
- On Arch, the whole system is updated first, each time you run setup. If that installs a new Linux kernel, setup stops and asks you to restart the server. Restart it, then run `sudo bash install.sh` again. This can also happen when you run setup only to add an extra.
- The setup window waits during this part. Leave it open: it goes on by itself.

If it stops with an error here, it says what went wrong. Most often it is the internet connection, or a website your network blocks. Fix that, then run `sudo bash install.sh` again.

### 2. Welcome, and the setup window

When the server is ready, the terminal shows a short welcome and setup's first page, **What would you like this server to do?**

On a server with a desktop, the small **setup window** in your web browser shows the same page. It opened with the check. It shows the same questions as the terminal, with buttons. You can answer in either place.

![The setup window](../docs/media/setup-window.webp)

The window opens in the **Professional** look, dark, like the dashboard. Two buttons at its top right change that: ☾ / ☀ switches between dark and light, and ◐ changes to the cat's colours (Moonlit Neko) and back. The browser remembers your choice.

**The first page is a list of switches.** Each line says yes or no. In the window, press a switch. In the terminal, type the number of a line to switch it.

- **Apps:** Photos and phone backup (Immich), Films and shows (Jellyfin), Music (Navidrome), Personal files (Nextcloud).
- **Also find and download new ones:** one more switch inside Films and shows, and one inside Music. It is on unless you switch it off. Off means only Jellyfin, or only Navidrome, is installed. See [the media groups](#the-media-apps-three-groups-a-yes-or-no-each) below.
- **More options** opens the rest: the optional extras and storage. All of them are off until you switch them on.
  - Steam on your TV, for a TV plugged into the server: Steam with controller and graphics support, Remote Play from your gaming PC, Bluetooth for a controller and a YouTube shortcut.
  - Phone alerts, when something fails.
  - Outage warnings: an outside service warns you when the server stops checking in.
  - A local AI assistant for the dashboard ("Ask Neko"; see ASSISTANT.md).
  - Downloads through a VPN, for qBittorrent ([DOWNLOAD-VPN.md](DOWNLOAD-VPN.md)).
  - Family Nest: backups with family ([FAMILY-NEST.md](FAMILY-NEST.md)).
  - Media and backup drives in a NAS, a storage device on your home network ([STORAGE.md](STORAGE.md#drives-on-a-network-storage-box-nas)).
  - Backup cards: SD cards or USB sticks you store somewhere else ([BACKUP-CARDS.md](BACKUP-CARDS.md)).

These switches are your answer. No later step asks whether you want them. Where a card adds programs to the server, it has a line such as **Installs 3 packages**. Press it to see which.

**Continue** (in the terminal: Enter) goes on to these pages:

1. The drives ([Choosing the drives](#choosing-the-drives), below).
2. The backup times. Keep the times shown (in the terminal: Enter), or choose your own and press **Save schedule**.
3. The app passwords ([step 6](#6-app-passwords)).
4. The review (in the window: **Review your installation**). It lists the apps that will be installed, the extras, what is left out, what is always set up, where your apps and files are stored, and what setup still stops to ask you.

**Setup installs the apps you chose after you approve the review.** Until then it has installed only its setup tools. Press **Install selected apps** in the window, or type `yes` in the terminal. **Back** (in the terminal: `back`) goes back to the first page. Enter alone does not approve the review.

On a server that already has NekoServer, setup says so before this page: which release is set up and where, or that a setup stopped half way and at which step. It then offers the choices that apply: **Continue unfinished setup**, **Review this NekoServer upgrade**, **Change apps or settings** or **Restore from a backup**.

### 3. Your drives

You choose the drives after you choose the apps, and before you approve the review. What you switched on on the first page decides which folders setup asks about.

#### The media apps: three groups, a yes or no each

The three media groups are on setup's first page, and each can be left out:

- **Photos and phone backup**: **Immich**, your own photo backup and gallery, with an archive copy of every original on the media drive, and the weekly USB copy when you have a USB backup drive.
- **Films and shows**: **Jellyfin** to watch your films and shows, with video on the graphics chip. With **Also find and download new ones** on (it is, unless you switch it off): **Seerr** to ask for new ones, and **Sonarr, Radarr and Prowlarr** with **qBittorrent**, which find and download them. **Bazarr** comes with them and finds their subtitles in your server's language and English, with no question asked ([SUBTITLES.md](SUBTITLES.md)).
- **Music**: **Navidrome**, your music player. With **Also find and download new ones** on: **Lidarr**, with Prowlarr and qBittorrent, finds and downloads music; it does not need Films and shows. **Your music files are not backed up**: the nightly music backup is off until you switch it on. To do that, set `"backup_enabled": true` under `"music"` in `my-config.json` and run `sudo bash install.sh` again ([MUSIC.md](MUSIC.md#the-music-backup)).

Good to know:

- All three together take about 6 GB on the apps drive and about 2 GB of memory when idle.
- Any combination works: all of them, photos alone, music alone, or none for a smaller server.
- The dashboard, the backups and Tailscale are set up either way, and the shared folders when there is something to share (photos, films and shows, or music).
- A group you leave out is not asked about again: no place for its files, no sign-in, no test.

You can change your mind. On the dashboard's **Add apps** page, **Add** and **Remove** do it for you ([DASHBOARD.md](DASHBOARD.md#add-apps)). Or run `sudo bash install.sh` again and switch the line on the first page the other way.

- **Switched on later**, a group's apps are installed as on any server.
- **Switched off later**, a group's apps are stopped, and nothing is deleted. Their settings, your photos, music and films and the backups stay where they are, so switching it back on brings the apps back as they were.

#### Choosing the drives

Setup first shows **everything connected to this server**, numbered. For each drive it says:

- what it is: its model, its size, its kind (SSD, HDD, NVMe, USB, or a disk on a NAS) and the name you gave it;
- what it can be used as, or why it cannot be used;
- its details: Linux's name for it, how it is formatted, where it is open and how full it is.

```text
Everything connected to this server:
  1) WD SN770, 512 GB NVMe SSD - the system drive (the drive Linux runs from)
       Can be the apps drive or the media drive.
       Details: nvme0n1
  2) Samsung SSD 870, 500 GB SSD, named "apps" - ready to use
       Can be the apps drive, the media drive or the USB backup drive.
       Details: sda1 on sda, ext4, UUID ssd-0001, not open, about 1 % full
  3) WDC WD20EZRZ, 2.0 TB HDD, named "media" - has files: kept as they are
       Can be the apps drive, the media drive or the USB backup drive.
       Details: sdb1 on sdb, ext4, UUID hdd-0001, open at /run/media/neko/media, about 40 % full, holds files
  6) ST1000DM010, 1.0 TB HDD - can't be used: it has no filesystem yet
```

Three things to know about this list:

- **You never type a drive's name.** The names in the details (`sda1`, `sdb1`) are Linux's own and can change at the next start. NekoServer remembers a drive by its ID (the UUID in the details).
- **Setup never formats a drive that has anything on it.** It prepares a new, empty drive only when you choose it. Before the list, setup looks closely at each drive that seems empty. That can take a minute for each. A drive with nothing at all on it says `new and empty: NekoServer prepares it`. For any other drive that can't be used, the list says why, and how to format it yourself.
- **A new USB drive is usually formatted already** (exFAT or NTFS), so it does not count as empty. With exFAT it can be your USB backup drive as it is. To use it for your apps or your media, format it as ext4 first, which erases everything on it.
- **Formatted or plugged in a drive just now?** Type `r` instead of a drive's number (in the window: **Scan for drives**), and setup looks at the drives again. When no drive can have a role yet, setup waits for one instead of stopping.

**In the terminal** the questions come one after another. For each, type the drive's **number** and press Enter, or just press Enter to take the recommended one.

1. **The apps drive**, for your apps, photos and music.
2. **The media drive**, for your films and shows, Nextcloud's files and the backups.
3. **Where each kind of file is stored:** Immich's photos, the films and shows, the music and Nextcloud's files. Each can be on the apps drive, on the media drive, or on another connected drive.
4. **The USB backup drive**, for the weekly USB copy: a drive you can unplug and keep elsewhere. It is optional. Enter (in the window, **None for now**) leaves it out. That is saved as your choice, and nothing asks about it again.
5. **Films, shows or music you already have:** the folder of each, whether it is used where it is or copied into the library, and whether new ones are saved there too. You can name more folders of each kind (up to 8; in the window, **Done adding folders** ends the list).

**In the setup window** all of this is one page, **Where should NekoServer store your apps and files?** Every line has a list to choose from, with the recommended drive already chosen. Press **Use these drives** when you are done. If you go **Back** from the review, the drives you chose are still chosen when the page comes again.

**When you choose a new, empty drive**, setup shows its make, its size and its serial number, and asks `Prepare this new drive?`. Compare the serial number with the drive's label. Type `yes` (in the window: **Prepare this drive**) to go on. Press Enter alone (in the window: **Choose another drive**) to see the list again. Nothing is written to the drive before you approve the installation on the review. Then setup looks at the drive once more. If anything is on it by then, setup leaves it alone and stops. If the server switches off while setup prepares the drive, run `sudo bash install.sh` again: the list says that setup had begun with it, and offers to finish.

What setup tells you as you choose:

- **Choosing changes nothing on a drive.** Setup says the choice back in words, for example `Drive 2 (Samsung SSD 870, 500 GB SSD, named "apps") is the apps drive. Choosing it changes nothing on it.`
- **A drive that cannot have a role is still in the list, with the reason** ("not this one: it is too small ..."). In the terminal, choosing it anyway says why and asks again. In the window it cannot be chosen.
- **The system drive can be chosen** (for a server with one drive). Setup then stores that part in a folder on it, and says what that means. If that drive fails, you lose Linux and your files together, and a full drive stops Linux too. On a server that takes snapshots of that drive (Linux on Btrfs with snapper, as CachyOS has it, or Timeshift in its Btrfs mode), it says that too. The snapshots would hold what NekoServer stores there. So files you delete later go on taking room until those snapshots are removed, and going back to a snapshot takes the apps and their files back to that day as well. A drive of its own has neither problem.
- **Photos or music stored on the backups' drive**: setup tells you that their backup copy is then on the same drive. That protects against a mistake, not against losing that drive.
- **The apps themselves** (their settings and databases) are installed together, on the apps drive. Another drive for one group's apps is not offered yet.
- **A drive with less free space than recommended**: setup says so as soon as you have chosen the drives, and asks `Continue with this drive?` ([step 5](#5-drive-space)).

Then come the backup times and the app passwords ([step 6](#6-app-passwords)), then the review, and your `yes` (step 2). Everything from step 4 on happens once setup has started. That is also when setup opens the drives for use.

### 4. Tailscale: reaching your server from anywhere

Tailscale is a free app that lets your own phone and laptop reach the server privately, at home or away. Setup opens the Tailscale sign-in page in your browser.

1. Create a free account, or sign in (with Google, Microsoft, Apple or GitHub). Use the account you will also use on your phone.
2. Press **Connect** when the page asks, to add the server to your account.
3. Go back to the terminal and answer `yes` to `Is this server connected to Tailscale?`. Setup checks it itself, too.

Answer `no` to see the step again. Setup opens each page only once. `no`, a retry and running setup again do not open it again, but a new sign-in link from Tailscale does open. Type `open` (in the setup window: **Open page again**) to open it once more, or `check` (**Check again**) to check without opening anything. The setup window also shows the link and its QR code. If no page opened, the step says what to do instead: run `sudo tailscale up` in a second terminal and open the link it prints.

### 5. Drive space

Setup checks that the drives have room right after you choose them on the drives page, before anything is installed. If a drive has less than the recommended space, setup names the drive, its free space, the minimum and the recommended amount, and asks `Continue with this drive?`. Answer `yes` (in the window: **Continue with this drive**) to go on. The drive just fills up sooner. Answer `no` (in the window: **Stop setup to change the drive**) to change it: choose another drive, or free up space on this one first.

Once setup has started, it measures the drives again. It goes on without asking when you already said `yes` for the same drives. It asks once more only when it finds something it could not see before: a drive whose free space could be read only once setup had opened it, or the USB backup drive, whose room depends on the photos and files to copy.

If a drive is too small (less than 20 GB free on the apps drive, or 50 GB on the media drive), setup stops. Free up space on that drive and run `sudo bash install.sh` again. To use a different drive instead, open `my-config.json` (in the same folder as `install.sh`) and find the `"storage"` part. Delete the line `"uuid": "…",` under `"data_ssd"` (the apps drive) or `"media_hdd"` (the media drive). Save the file and run `sudo bash install.sh` again. It then asks for that drive again.

A media drive you kept from before is different. It already holds files or backups from your server, so setup does not stop when it has less than 50 GB free. Setup says how much room is left and goes on. Free up space on it soon, or move files to another drive on the dashboard's **Drives** page. The apps drive always needs its 20 GB, because setup downloads the apps to it. If one drive holds both, those 20 GB must be free on it.

### 6. App passwords

This page comes before the review, right after the drives and the backup times. Every app gets its own administrator login. The server gets a dashboard PIN, a password for the shared folders and, on a first install, a backup password. Setup asks:

```text
How would you like to set up your app accounts?
Each app you chose has its own account. NekoServer saves each login privately, so it can connect the apps and check them.
  1) Create strong passwords for me (recommended)
  2) Choose my own logins
Type 1 or 2, then press Enter. Enter alone takes the first.
```

Type `1` and press Enter (recommended). Setup then makes a long random password for each app, an 8-digit dashboard PIN and the shared-folder password, and saves them on the server. Nothing more is asked. You don't have to remember them: [Seeing an app's password](#seeing-an-apps-password) shows how to look one up.

Choose `2` only if you want to type your own. Then you type a username and password for every new app (12 characters or more), the dashboard PIN and the shared-folder password, each one twice. The PIN has 6 to 8 digits and must not be an easy one like 123456 or 121212. Enter alone means no PIN. Nothing appears while you type. These are saved on the server too, and **Show login** shows them.

**The backup password** (first install only) you type yourself with either choice, twice, 8 characters or more. You choose it yourself because you need it to open the saved app logins in your backups on a new or rebuilt server. Nobody can recover it or show it again, so write it down. It is not saved anywhere readable, and **Show login** does not show it ([step 14](#14-the-backup-password)).

### 7. Installing the apps (usually no questions, 15 to 60 minutes)

Setup now downloads and starts the apps: Jellyfin, Immich, Nextcloud, Navidrome and the others. This is the longest wait. You can watch the progress in the setup window.

Setup also makes your account in each app. When it cannot finish one by itself, it opens that app's page and asks `Could you sign in to Jellyfin?` (or the app it is about). Answer `yes` once you are in.

### 8. Connecting the apps, music and the shared-folder password

These three steps ask a few questions of their own. Answer in the window or in the terminal, whichever you like.

**Download sources (the media apps).** Setup may ask which download sources to add. Prowlarr calls them indexers.

- **Don't know what to choose? Press Enter.** That adds the recommended ones, which are already selected. With nothing selected, Enter skips the question. You can add or remove sources later in Prowlarr.
- **In the window**, Prowlarr's whole catalogue is one list that scrolls, with a search box and a tick box on every row. Each row says whether the source is public or needs an account, its language, and whether it is for torrents or Usenet. Select as many as you like and press **Add selected sources**, or press **Continue without sources**.
- **In the terminal**, filter the list by name if you like, then type the numbers together: `1 4 7`, or a range such as `1-5`. `r` chooses the recommended ones.
- **Sources that need no account are added at once.** Each one that needs a login or a key gets a small form of its own, and the login is hidden while you type it. **Skip …**, with the source's name, leaves that one out. The others are not affected.
- **A source Prowlarr refuses** shows Prowlarr's reason and **Retry this step**, which asks for its details again. A mistyped key is the usual cause. The others are added all the same.
- Use only providers and content you are authorized to access.

The recommended sources are a short list that comes with NekoServer, with names from Prowlarr's own catalogue (`recommended-indexers.json`). A name Prowlarr no longer has is left out.

**Music** (only if the automatic check did not pass). If setup asks for `Listener username:` and a password, type the login of Navidrome's listening account. That is the account the music check signs in with, not your own login (on a server set up before 0.50.0, it is your own). To see it, open a second terminal (Ctrl+Alt+T) and run the command in [Seeing an app's password](#seeing-an-apps-password) with `show navidrome_listener`.

**The shared-folder password** (only if it was not chosen on the accounts page in step 6). This is the password other computers at home use to open the shared folders.

- In the terminal: type it, press Enter, then type it again. Nothing appears while you type.
- In the window: one page with two hidden fields, which must match before it can be sent.
- A password typed here goes straight to Samba and is not saved. One from the accounts page is saved with the app logins, so **Show login** shows it.

**A playback test** is not asked here, because the server is not ready to play anything yet. Once setup has finished, the finishing page lists **Play a video in Jellyfin** among the things to try. Play a film or show and answer there. The terminal's finishing screen says so too.

**Running setup again later.** Setup shows how you answered the optional questions last time (the media apps, the backup times, the download sources, the playback test) and asks `Change any of these answers?` Answer `no` to keep them and move on. `yes` asks them again.

### 9. The dashboard PIN

The dashboard is a page that shows how your server is doing. Its **PIN** (6 to 8 digits) lets you change fans and lights from your phone, and restart an app from the dashboard. You make or choose it on the accounts page (step 6). This step only sets it up, and asks nothing. If you left it empty there (or typed it wrong three times), the dashboard has no PIN, and this step does not ask again. You can choose one later by running setup again. Only a run that did not show the accounts page asks for a PIN here. You type it twice (nothing appears while you type), and Enter skips it.

### 10. Steam on your TV (optional)

Only if you switched on **Steam on your TV** on the first page. Setup installs Steam and asks once: `Open Steam in Big Picture mode when this server starts?` Big Picture is Steam's full-screen view for a TV and a controller. Enter alone means yes. Then setup walks you through a few tests on the TV. With the switch off, nothing is asked.

### 11. Your phone

**First, two switches in Tailscale** (once). Setup opens a Tailscale settings page in the browser and asks `Did you switch on both settings in Tailscale?`. On that page, switch on **MagicDNS** and **HTTPS Certificates** (the step says where each one is), then answer `yes`. They give each app a safe address of its own. Nothing is opened to the internet.

In the setup window the phone is **one page**. It has a card for each app, with a QR code that opens the app in the App Store, one for Google Play, a QR code of the server's address, and the app's username and password (**Hide** hides them again). Nothing else opens beside it. Without the setup window (a server with no desktop), setup makes a **phone setup page** on the server with the same codes, and the terminal tells you which phone app to install and what to type.

1. **Tailscale first.** Install **Tailscale** on the phone (or scan the first QR code), sign in with the **same account** as in step 4, allow the VPN (the phone asks whether Tailscale may set up a private connection; it must), and switch it on.
2. **Then each app**, one at a time: Jellyfin (films and shows; its phone app is **Streamyfin**), Seerr (requests), Immich (photos), Navidrome (music), Nextcloud (files) and the dashboard. Scan the app's QR code with the phone camera to open its address, or type the address shown.
3. **Signing in.** The terminal shows the app's username. To see its password, open a **second terminal** on the server (Ctrl+Alt+T) and run the command the step shows, for example:

   ```bash
   sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/account-setup.py show jellyfin
   ```

   It shows the username and password on the server's screen, with a QR code you can scan with the phone to copy the password. Press Enter to hide it again. (Your server may store its files somewhere other than `/srv/nekoserver`, so copy the command exactly as the step shows it.)
4. **A test away from home.** Turn off Wi-Fi on the phone, keep Tailscale on, and open one of the apps. If it works on mobile data, your phone reaches the server from outside your home. Turn Wi-Fi back on.

**One question at the end.** The phone steps are one part. The terminal lists them all in order and asks once: `Is your phone set up?` That means the apps open on the phone, also with Wi-Fi off. Answer `yes` when all of it worked. `no` (or Ctrl+D) leaves the phone part for the next run of setup.

**In the setup window** the phone part is one page. Each step has its own switch that goes from *not yet* to *done*. Switch it once that step is done (the keyboard works too: Tab to it, then Space). **Continue** is there from the start. With every step done, the phone is confirmed. With some still on *not yet*, setup goes on, says which steps are left, and leaves them for the next run. The ones you marked are remembered and not asked for again.

The TV steps (Steam, the controller, picture and sound) are one part in the same way.

### 12. Your home network

Nothing is asked here. Setup finds the connection that links the server to your router and says which it uses, for example:

```text
Home network: using your cable connection, 192.168.1.20
```

With more than one (a cable and Wi-Fi, say), it takes the cable. Other devices at home can then open the apps without Tailscale too. Tip: in your router, reserve this address for the server (often called "DHCP reservation" or "static lease"), so it doesn't change after a restart. If the router does give the server another address later, NekoServer moves the home addresses to it by itself within about ten minutes. Or run `sudo bash install.sh` to do it at once.

### 13. Phone alerts and outage warnings (optional)

Only the ones you switched on on the first page. Nothing else depends on them. For each, setup explains what to set up on the phone or website, and asks for a private address: your alerts topic, or your check-in address. **Set up phone alerts later** and **Set up outage warnings later** leave them for another day. See [NOTIFICATIONS.md](NOTIFICATIONS.md) and [HEARTBEAT.md](HEARTBEAT.md).

### 14. The backup password

Monthly backups lock the list of app passwords with a **backup password**. You choose it on the accounts page before the review ([step 6](#6-app-passwords)) and type it twice (8 characters or more; your login password is fine too). Setup makes the backup key with it before it installs the apps, so a run that stops later does not ask again. **Write it down somewhere safe**: you need it to get the password list back from a backup. You are asked only this once. Only when it was not chosen there (typed wrong three times, or a run that did not show the accounts page) does this step ask for it, twice.

**Forgot it?** The password lists already in your backups cannot be opened without it, and nobody can open them for you. While the server still works, the logins themselves are not lost: `account-setup.py show` still shows each app's login ([Seeing an app's password](#seeing-an-apps-password)). Choose a new backup password for the backups from now on. In a terminal in the NekoServer folder, run:

```bash
sudo python3 backup_secrets.py --new-password
sudo bash install.sh
```

The first line asks for the new password twice. With a USB backup drive, the second line makes a new password list with it at once. Without one, the next monthly backup is the first to make a list with it (the first line says which). Backups made before still use the old password. If you remember it later, they still open with it.

### 15. The first checkup, and the finishing page

Setup checks every app, runs each backup once straight away, and checks the whole server. This takes from a few minutes to an hour. Then it shows the **finishing page** (in the terminal, the same facts as a summary): what is done, anything that still needs you, and your app addresses.

It ends with short guides to what comes next: how to open the dashboard on your other devices and what its PIN is for ([DASHBOARD.md](DASHBOARD.md#open-it-on-your-other-devices)), and, with Family Nest switched on and not in use yet, how to set it up ([FAMILY-NEST.md](FAMILY-NEST.md#the-short-guide)).

If something still needs you, the finishing page says what. Fix it, then run `sudo bash install.sh` again. It redoes only what is not finished. In the setup window, a step setup can run again has a **Try this step again** button on that page.

The page says **Setup complete** only when every needed step finished and nothing it checked failed. Optional extras that did not finish (the AI assistant, say) are listed apart ("Setup complete. You can finish these steps later.") and hold nothing up. Otherwise it says *Setup isn't finished yet*, with what is left.

For each app, the window shows its addresses (**At home** and **Away, with Tailscale**) separately. Each says whether it worked when the server opened it, is not tested yet, or is not set up. Setup cannot see whether your phone reaches it, so try it there. The page also shows where signing in stands: whether the app has the account, whether the saved login works in the app, and whether the server's Firefox was seen signed in. On phones and TVs you sign in yourself. **Show login** gives you the login.

## If something goes wrong

**A step did not finish.** Setup says why.

- When it knows a fix, it shows the fix as a few steps under the reason. It knows fixes for these: no internet or a blocked site, another program installing packages, Docker not running, a full drive, a drive not connected, a download cut off, Tailscale still getting its certificate.
- Do the steps, then press **Retry this step** in the window, or answer `yes` to `Retry this step now? [yes/no]` in the terminal. That step runs again, and then the steps that waited for it. Steps that are done do not run again.
- A step can be retried three times in one run. After that, come back to it later with `sudo bash install.sh`.
- At the end of the run, setup lists every step that did not finish, each with its fix and its own retry. In the terminal, type its number, or press Enter alone to finish. In the window, the button is **Finish setup**.
- The dashboard shows a failed step on the **Alerts** page, with the same fix and the command to run.

**Setup stopped, or you closed the terminal.** Run `sudo bash install.sh` again in the same folder. It continues where it stopped. Steps you already confirmed (Tailscale, the phone, the TV tests) are not asked again. The optional questions (download sources, the playback test) are asked again only if you say so.

**You upgraded from the dashboard.** The server then runs a newer release than the folder you downloaded, so `sudo bash install.sh` in that folder stops and says so. First run `git fetch --tags && git checkout <release>` in `NekoServer-All`, with the release the dashboard shows (`v2.0.0`, say). Then run `sudo bash install.sh` again. `git pull` alone cannot bring a beta into a copy of main.

**You answered `yes` too early.** If setup can check the result, it shows the step again. If not, the finishing page lists what is not tested yet.

**You closed the setup window.** Copy the address the terminal showed (it starts with `http://127.0.0.1:`) into a browser on the server, signed in to your own account. The window opens again. A window still open elsewhere then says "This setup window is open somewhere else". Or just go on in the terminal: every question is asked there too.

**There is no setup window at all.** On a server without a desktop, or when no browser could be opened, the terminal asks and shows everything.

## Seeing an app's password

Your app passwords are saved on the server, and only the administrator can read them.

**During setup**, every step that asks you to sign in to an app offers its login right there.

- **In the window**, the step has a **Show login** button for each app. Press it and the username and the password appear, each with **Copy**. They are in large letters and far apart, so a phone's camera pointed at one copies only that one. **Hide** hides them again.
- **In the terminal**, the step asks `Show a login now? Type its number (Enter alone: go on):`. The login appears on the screen, and the screen is cleared when you press Enter.
- Right after setup makes a login it says so, with its username.
- The window shows no QR code of a password. Its codes are for the phone's apps in the App Store and on Google Play, and for the server's address.
- Setup never writes a login shown this way to a log, a report or the dashboard. The window fetches it from setup on the server only when you press the button.

**Any time later**, to see one app's login on the screen (with a QR code for your phone), run this in a terminal:

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/account-setup.py show
```

It lists the saved logins. Type a number to show one. Press Enter to hide it again (the screen is cleared), and press Enter on the list to stop. To go straight to one app, add its name: `show jellyfin`, `show immich`, `show seerr`, `show nextcloud`, or `show navidrome` for music (on a server set up before 0.50.0 the phones' music login is `show navidrome_listener`; the tool says which is which). Check that nobody else can see your screen first.

## Doing one part again later

To redo only Tailscale and the phone part:

```bash
sudo bash install.sh --profile remote_access --apply --config my-config.json
```

Nextcloud works on the home address and the Tailscale address at the same time. Redoing either part does not change that.

---

## For administrators

The rest of this page is the technical reference for the guided steps.

### The setup window, in detail

Beside the terminal, `sudo bash install.sh` opens a **setup window** in the server's own browser, with the check of the computer. After your yes to the check, the same window waits while the packages are installed and the background program is made, then goes on with setup's first page. It is served by setup itself, on the server only (`127.0.0.1`, a port chosen at random, behind an address nobody can guess) and only while setup runs. Every question setup asks is asked in both places, and either can answer it. Only the account that runs setup (or root) can open it: another account on the server that sees its address gets a page saying so.

- **Before setup starts** it shows the first page as cards under headings, each with its switch and, where it adds packages, what it installs. A switch you press is saved to `my-config.json` at once. **Continue** goes on to the storage page and then the review; **Install selected apps** there answers the terminal's question, and typing `yes` in the terminal works the same. Every switch is then saved as it stands, so a step that finds its answer does not ask. Once setup has started (from either place) the choices are fixed for this run: a switch pressed later, or a second press of the button, is refused (`409`) and the settings file is left as setup is writing it.
- **While it runs** it shows the step under way with a one-line explanation, the packages that step installs with what each one is for, the step's own messages, and the list of all steps with their state. **When setup asks something**, the window asks it too, in plain words: what setup said before the question (the instructions for a phone step, say) without the terminal's own typing hints ("press Enter", `[yes/no]`, the numbered lines that the window shows as buttons), then the question with a text box, Yes/No buttons for a yes/no question, or a password box for a hidden entry (a password or PIN, which the window never shows and the terminal does not echo). A step you confirm yourself (it asks in its own words, such as "Is this server connected to Tailscale?") also has **Finish this step later**, which leaves the step pending and lets setup go on, as Ctrl+D in the terminal does. The answer can be given in the window or typed in the terminal, whichever comes first; the other side is told. An answer from the window travels only over the server's loopback, to setup's own process.
- **Every question is asked in the window too.** A hidden entry (a password, a PIN) typed in the window goes to setup over the server's own loopback, and setup does not write it to a log or show it again.
- **At the end** it shows the finishing page (what is done, what still needs you, your app addresses).
- **Opening it again.** The page's session lives in a cookie of the browser that opened it first, so a reload in that browser works. The account that opened it first (or root) may load the address again in another browser window: that one gets a new session, and the earlier window says "This setup window is open somewhere else". Any other account gets no session: a second program that learns the address cannot take it over. The terminal keeps asking every question meanwhile.

With Chromium, Chrome, Brave or Edge the page opens as a window of its own, sized to the screen (up to 820 pixels tall, less on a small screen); Firefox opens it as a normal window. On a server without a desktop, or when no browser could be opened, setup prints the window's address instead and goes on in the terminal alone. The page needs no internet connection and loads nothing from outside the server. The words it shows live in `explanations.py`; the events behind it in `setup_progress.py`; the server in `setup_gui.py`.

### The yes/no loop

During interactive `--apply`, a step that needs a browser, desktop app or phone:

1. Prints the step name, where to do it, what to enter and the result to check.
2. Opens the appropriate local browser page or installed desktop application as the normal desktop user.
3. Asks its own question, which says what yes means for that step: `Is this server connected to Tailscale?`, `Could you sign in to Jellyfin?` (the words of every question are in `questions.py`).
4. On **no**, repeats the instructions. A page or app already opened in this setup is not opened again (setup's note of them is `installer/state/opened-pages.json` on the apps drive, with each page's site and a checksum of its address, not the full address); `open` opens it once more. An interrupted Tailscale authorization obtains its current authorization flow, and a new link is opened.
5. On **yes**, runs any available automatic verification. If it fails, the step repeats instead of reporting success.

`y`/`n` also work, case-insensitively. Other input is rejected. Ctrl+D or an unavailable input stream (or **Finish this step later** in the setup window) leaves the step pending (Ctrl+C stops setup), preserves saved account choices and allows an interactive reapply later. No answer is inferred from elapsed time. No terminal polling loop or Python service remains running after installation.

### Which steps use it?

- App accounts that automatic provisioning could not finish: open the app, use the saved local username/email and password, complete any app-requested verification, then recheck authenticated access. Existing credentials are not reset. Incorrect existing credentials can be corrected with `account-setup.py --apply` on reapply.
- The home and secure addresses ask nothing: an app gets one only after setup has signed in to it with its saved login and the app says that its first account exists (GATEWAY.md, "Home LAN").
- Tailscale: start the official CLI login, open only its official authorization link, then check `BackendState=Running`. Already-connected servers are not forced to authenticate again. No auth key or external identity password is collected by NekoServer.
- Private HTTPS: open the Tailscale DNS settings, explain MagicDNS/HTTPS and the certificate-name disclosure, then attempt the managed private routes. Conflicting unmanaged routes remain protected. No Funnel or router port forwarding is enabled.
- Phone setup: open installation guidance on the server, print the actual private app links, explain phone VPN permissions and each app's own login, then walk through photo/file/music/video and mobile-data tests. The server cannot launch apps or grant permissions on a different phone. Their confirmations are labelled user-witnessed, not independent automatic probes. Passwords are never printed by the phone step nor written to its page (`/usr/local/share/nekoserver-pages/phone-setup.html`, readable by every account). Each app's step names `account-setup.py show APP` from the release copy on the apps drive instead: it shows one login, to root only, on a terminal only (it refuses a pipe or a file, so nothing lands in a log), passes the password to `qrencode` on its standard input rather than its command line, and clears the screen afterwards.
- Media sources/providers: after selecting a provider that needs credentials, explain its account/API requirements and open Prowlarr. Rejected provider setup can be completed in its UI and checked for a retained definition. End-to-end acquisition/playback remains a separate witnessed test.
- After an update, the steps the new release added are added to the `full` profile (and any other profile) in your `my-config.json`, in their place, with a line in the log for each; a step you took out of a profile yourself stays out, and steps you added stay. The finishing page counts every step the release's `full` profile has, so a settings file from an older release can't read "Setup complete" with a step never run.
- Optional extras (TV, phone alerts, outage warnings, the AI assistant) are answered by their switches on the first page: at the approval each is saved as `"wanted": true` or `false` in `my-config.json`, and a step whose extra is off counts as done; set it to `true` to set the extra up on a later run. Only a settings file with no answer at all (edited by hand) is asked once with yes/no.
- Steps already confirmed are not repeated on a re-run: Tailscale sign-in and HTTPS, the phone walkthrough (for the same app addresses) and each TV hardware test.
- TV: open Steam, Bluetooth settings when selected, display settings and browser playback; explain main-PC Remote Play and Xbox-controller tests. Hardware results are user-confirmed; package/service checks remain automatic.
- New alerts topics and outside check-in services: open setup guidance, explain the work on the phone/provider, then collect the private address in a hidden field (in the terminal or the setup window) and send one test to it: a test message for the phone alerts (`Did the test message arrive on your phone?`), a test check-in for the outage warnings. Subscription/recipient choices are yours.
- `acceptance.py --manual --save`: open relevant app pages and guide witnessed tests with the same yes/no loop. User confirmation never overrides a failed automatic check or performs a destructive restore for you.

### The order of the steps

The `full` profile runs: system, tailscale, storage, capacity, recovery, account_credentials, server_os, docker, recovery_checkpoint, family_nest (only when switched on; its restore comes before the apps), media, photos, photo_preservation, photo_backup, nextcloud, accounts, hardware_video, onboarding, music, family_library, samba, media_monitor, dashboard (the PIN), assistant (only when chosen; it needs the PIN), tv, desktop, gateway_tailnet (the phone), gateway_lan (the home network), app_backup, notifications, heartbeat, host_backup, backup_cards (only when switched on), maintenance (the backup password). Then the first checkup and backup.

The Tailscale part, in order: connect this server (sign-in page, free account), turn on secure addresses (MagicDNS and HTTPS), create the private app addresses, then the phone: install Tailscale, then each app with its QR code from the page at `/usr/local/share/nekoserver-pages/phone-setup.html`, then a test on mobile data. If no sign-in page opens, the step explains the `sudo tailscale up` fallback.

### Email accounts

Immich and Seerr normally use an email-shaped **local app login**. This does not require an external mailbox login or imply that a verification email will be sent. Automatic local provisioning stays automatic. Generated `@server.invalid` logins cannot receive mail. If a service actually requests external identity sign-in or email verification, complete it in that service/email application and return to the terminal. External account passwords/2FA codes are never requested or saved by these handoffs. Supported machine checks must still pass.

### Desktop and noninteractive behaviour

Launch from a terminal window (Konsole on KDE, Terminal on Ubuntu/GNOME) in the existing desktop session using sudo. The launcher drops to the original normal user and uses a minimal environment with that user's session bus/runtime. Root browsers, shell evaluation of URLs and forwarding of the root environment are avoided. The browser launch helper (xdg-utils) is installed when it is missing and an interactive desktop launch is needed.

If there is no usable local GUI, the launcher explains the manual page/app fallback and still waits for your actual yes/no answer in an interactive terminal. It does not assume that a process starting proves that a window appeared. A phone or another computer must still be operated on that device.

Read-only modes, background runs and runs without an interactive terminal never launch windows or block waiting for confirmation. Required unfinished work remains pending. `guided_setup.enabled=false` disables guided windows/prompts for intentional headless administration; it cannot invent a completed sign-in/phone test. Noninteractive setup still requires already configured, verified prerequisites. This is one-time Python setup; scheduled server work remains in Rust.

### Validation limits

Unit/integration fixtures exercise retry/cancel/EOF, real local account protocol contracts, machine-check failures, private state, preserved installer imports and command construction. Browser windows, real provider approval, installed app versions and actual phones/controllers still need acceptance on the intended machine. A user-confirmed record describes the result you witnessed; it is not a live automated phone or hardware probe.
