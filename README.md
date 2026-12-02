# NekoServer
**Turn a Linux PC into a home server** for your photos, films, music and files. One guided setup installs the apps you choose, makes an account in each one, connects them to each other and sets up the backups. You choose once, approve once, and setup does the rest. It never formats a drive and never deletes your files.



<p align="center">
  <img src="docs/media/nekoserver-overview.webp" alt="NekoServer: turn your Linux PC into a home media server. Movies and shows, requests and downloads, music, phone photo backup, private files, a live hardware dashboard, backups and recovery, private remote access, guided setup." width="480">
</p>

## What you can switch on

Setup's first page asks one thing: *What would you like this server to do?* Each line is a switch.

| | |
| --- | --- |
| 📷 **Photos and phone backup** | Immich: store and browse your photos, and back them up from your phone |
| 🎬 **Movies and shows** | Jellyfin: watch your films and shows on any device. With **Also find and download new ones** switched on (it is, unless you switch it off) it comes with Seerr, Sonarr, Radarr, Prowlarr and qBittorrent |
| 🎵 **Music** | Navidrome: play your music from your phone or browser. With **Also find and download new ones** switched on (it is, unless you switch it off) it comes with Lidarr, Prowlarr and qBittorrent |
| ☁️ **Personal files** | Nextcloud: your files on your own devices |
| 📺 **A TV connected to this PC** | Steam Big Picture and a YouTube shortcut. It needs **Movies and shows**: its TV mode opens Jellyfin (off unless you switch it on) |
| 🔔 **Alerts on your phone** | A message, through the free ntfy app, when a backup or an app fails (off unless you switch it on) |
| 💓 **A warning when the server stops** | An outside service you choose notices when the server goes quiet (off unless you switch it on) |
| 🐈 **Ask Neko** | A local AI assistant in the dashboard (off unless you switch it on) |
| 🪺 **Family Nest** | Back up your folders every night to the NekoServer of someone you trust, in another house, over Tailscale; and keep room on yours for theirs. Encrypted on your side; a Recovery Kit on a USB key brings everything back onto a new server ([FAMILY-NEST.md](nekoserver/FAMILY-NEST.md); 2.0.0 betas only, off unless you switch it on) |
| 💾 **Backup cards** | A copy of your photos and Nextcloud files on SD cards or USB sticks you keep somewhere else, filled a little more each night one is plugged in; each card can be read on any Linux computer with nothing installed (off unless you switch it on) |

Always set up, whatever you choose: the **dashboard** (with a PIN, and five themes to choose from on its Themes page: a quiet Professional one, which it starts with, Moonlit Neko with its cat, High contrast, Ocean and Rose, each light or dark), **backups**, weekly app updates and a monthly backup check, **private access from your own devices** through Tailscale, and **shared folders** on your home network when there is something to share (photos, films and shows, or music).

Any combination works, including none of the apps. Switching something off later stops it and keeps its data.

## What you need

- **A PC:** a 64-bit Intel or AMD PC (x86_64). A Raspberry Pi or another ARM board will not do.
- **Linux on it**, one of:
  - Arch Linux or Nyarch
  - Debian 12 or newer
  - Ubuntu 24.04 or newer (also Linux Mint and others built on Debian, Ubuntu or Arch)
  - Fedora 42 or newer, RHEL 10 or newer (also Rocky Linux, AlmaLinux, CentOS Stream 10)
  - openSUSE Leap 16 or newer, or Tumbleweed

Fedora, RHEL and openSUSE support is new and was tried only in a test setup without SELinux. NekoServer has not been proven on many real installs yet, so try it on a spare PC or a virtual machine first.

**Somewhere to keep things. One drive is enough.** Setup shows every drive connected to the PC, and you choose where the apps, your media and the backups go.

- **One drive** can hold everything: a drive of its own, or the disk Linux runs from (about 70 GB free). Setup says what that means before you choose it: if that one drive fails, your files and their backups are lost together.
- **With more drives**, put the apps on the fastest and the media and backups on the biggest. Photos, films and shows, music and Nextcloud's files can each have a drive of their own. The apps themselves are installed together, on one drive.
- **Drives must already be formatted** (ext4 is the safe choice). Setup never formats one.

How much room each choice needs is shown on the storage page, before anything is installed.

**Optional:**

- **A removable drive for an offline backup:** a weekly copy of your photos and Nextcloud files onto a drive of 16 GB or more that you can take away. "None for now" is an answer; run setup again to add one later.
- **A network storage box (NAS):** your media and the backups can be on a NAS, as a disk of its own (iSCSI) or as a folder it shares (NFS). The apps always stay on a drive in or on this PC. NAS storage is experimental; folders shared the Windows way (SMB) are not supported yet. [SUPPORT.md](nekoserver/SUPPORT.md) says what is tested.

## Install

1. **Open a terminal** (Ctrl+Alt+T on most desktops).
2. **Check that `sudo` works.** Type `sudo true` and press Enter. It asks for your own login password (nothing appears while you type it; that is normal). If it then says nothing, go on to step 3.

   If it says `command not found`, or that you are `not in the sudoers file` (Debian does this when a root password was set during its installation):

   - Become root: type `su -` and give the root password.
   - On Debian: `apt install sudo`, then `usermod -aG sudo yourname` (your own login name).
   - On Arch: `pacman -S sudo`, then `usermod -aG wheel yourname`, then `echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/wheel`.
   - On another Linux: install sudo with its package manager and let your account use it.
   - Type `exit`, log out, log in again, and start again at step 1.
3. **Copy these three lines into the terminal**, pressing Enter after each:

   ```bash
   git clone https://github.com/fp581/NekoServer-All.git
   cd NekoServer-All/nekoserver
   sudo bash install.sh
   ```

4. **Answer setup's questions.** On a PC with a desktop a **setup window** opens in your browser beside the terminal. Both show the same pages; answer in whichever you like. Nothing is installed until you approve the review page.

Every page is walked through in **[nekoserver/GUIDED-SETUP.md](nekoserver/GUIDED-SETUP.md)**.

### If git is missing

`git: command not found`? Install git, then run the three lines again:

| Your Linux | Type this |
| --- | --- |
| Debian, Ubuntu, Mint | `sudo apt update && sudo apt install git` |
| Fedora, RHEL | `sudo dnf install git` |
| openSUSE | `sudo zypper install git` |
| Arch | `sudo pacman -S git` |

### One exact release

To install one exact release instead of the newest, name its tag when you clone, for example `git clone --branch v1.0.0 https://github.com/fp581/NekoServer-All.git`.

## What setup looks like

The setup window shows the same pages as the terminal: the apps you want, the review before anything is installed, the steps as they run (with a question when a step needs you), and the last page.

<p align="center">
  <img src="docs/media/setup-window.webp" alt="The setup window: the first page with a card for each app, the review before anything is installed, the steps running, a question during a step, and the last page that says NekoServer is ready." width="720">
</p>

Without a desktop, the same pages are asked in the terminal:

<p align="center">
  <img src="docs/media/setup-terminal.webp" alt="Setup's first page in a terminal: each app and extra as a numbered switch." width="720">
</p>

## What setup asks, once

Setup has six stages. It shows which one you are in at the top of its window, and as a heading in the terminal.

1. **Choose what you want.** The four apps, each with a switch. The extras (a TV, phone alerts, an outage warning, an AI assistant, a NAS, backup cards) are under **More options**.
2. **Choose storage.** A drive for each line, chosen from a list, with a recommended one already chosen. Nothing is typed, and choosing changes nothing on a drive. A drive with less free space than recommended is said right then, and you choose whether to go on with it. If you already have films, shows or music, you can use their folders where they are or copy them into the library.
3. **Set up access.** One question about the backups: setup says when they run and how many are kept, and Enter keeps that. Then your app logins: strong passwords made for you (Enter takes this), or your own. On a first install you also choose a **backup password**, typed twice. You need it to open your saved app logins on a new or rebuilt server, and it cannot be recovered, so write it down.
4. **Review.** One page lists everything that will happen, and one button starts it.
5. **Install.** Setup works on its own and shows its steps under a few headings. After the approval only these stop it: signing in to Tailscale, choosing the download sources once Prowlarr runs (the recommended ones are ticked, so Continue alone takes them), and, if you switched them on, Ask Neko's model and the addresses for phone alerts and outage warnings.
6. **Ready.** The last page shows each app with its address at home and its address away from home, which backups have run, and what still waits for you.

**When setup stops for you**, the page has everything in one place: what to do, why, the link, **Open again** and **Check again**. Setup opens a page in your browser once, not every time you answer "Not yet".

**When a step does not finish**, setup says what failed, what still works, what you can do, and whether it is safe to try again, with **Retry this step**.

**What can wait.** Setting up your phone and choosing a USB drive for the offline copy can be left for later; the server is ready without them. Playing a film in Jellyfin is not asked during the run: the last page lists it under the things to try.

Run `sudo bash install.sh` again at any time: it keeps your answers and asks only about what is new. On a server that is set up it says so: nothing changes until you approve.

**Films, shows or music you already have** can be used where they are (nothing is copied or changed) or copied into the library, up to 8 folders of each kind. After setup, the dashboard's **Media folders** page adds more, takes one away and chooses where new downloads go ([DASHBOARD.md](nekoserver/DASHBOARD.md)).

**Favourite shows keep coming.** Mark a show as a favourite in Jellyfin, and Sonarr downloads the episodes you are missing and each new one when it airs, also for shows from your own folders ([guide](nekoserver/README.md)).

**Search and request in Jellyfin.** Jellyfin's search also finds films and shows you don't have, with a button to ask for them; they download and arrive in your library, like a streaming app with your own storage. In a browser and the Jellyfin phone apps, not on TV apps ([guide](nekoserver/README.md)).

## Backups

- **Every night**: the apps' settings and databases, and this PC's own settings. The newest **3** of each are kept; you can choose any number from **1 to 7**. An older one is removed only after a new one has succeeded, with one exception: when the HDD is too full for the next app backup, the oldest app backups are removed first to make room (never the newest). Music kept on a drive of its own is copied every night too.
- **Every week**: your original photos and the Immich database to the backup drive, and (if you chose a removable drive) photos and Nextcloud files to it. These copies only ever add: a photo you delete stays in the backup.
- **Every month** (on the 1st): every backup copy is checked, a snapshot of every app is made and a restore is tried. Nothing is updated then. The snapshots of the last **3** months are kept, one per month. If a monthly check does not finish, it is tried again every hour and the dashboard's **Needs attention** says so, with what it waits for.
- **App updates** come once a week, on Wednesday night unless you change it: an app whose new version has waited a week gets a snapshot first, then the update; an update that fails is undone.
- **Backup cards** (if you switched them on): every night a card of your set is plugged in, what is new among your photos and Nextcloud files is copied onto it. When one is full, the dashboard and your phone say to put in the next ([BACKUP-CARDS.md](nekoserver/BACKUP-CARDS.md)).
- Films and shows are **not** backed up: the backups page lists them, and what the download apps found can be downloaded again.
- A backup kept on the same drive as what it copies protects against a mistake, not against that drive failing. The backups page says so for each one.
- **Restore**: `sudo bash install.sh --recover` opens a menu. A restore always goes into a new folder, and nothing is written before you have seen all of it and approved.

## From your phone

Tailscale gives each app a private address that works at home and away, on your own devices only. Nothing is opened to the internet. The phone page shows what setup checked itself (the server signed in, the addresses answering, each app's login verified) and what only you can see (that an app opened on mobile data).

## The dashboard

One page on the server and on your phone shows how everything is: the apps, the drives, the backups and backup cards, your media folders, the updates, and Ask Neko if you switched it on. Changing anything needs the dashboard PIN.

<p align="center">
  <img src="docs/media/dashboard-tour.webp" alt="A short tour of the dashboard: Home, the drives, the backups and backup cards, the media folders, Ask Neko and the updates." width="720">
</p>

## Two looks

The dashboard has two looks, each light or dark: a quiet **Professional** one with no cat, where only the status has colour, which is the one it starts with, and **Moonlit Neko**, with its cat (dark: Neko night, light: Lamplight). Professional's layout also comes in three more sets of colours: **High contrast**, **Ocean** and **Rose**. Choose on the **Themes** page, which shows a small picture of each, or in **Settings → Theme** (in Moonlit Neko the Settings window is called *Make yourself at home*). Your choice follows you: the server keeps it for who Tailscale says you are, on every device, and for the browser on the server itself; on the home network, where it does not know who you are, each browser remembers its own. The setup window starts in Professional as well, with a button for the cat's colours beside its light and dark switch.

<p align="center">
  <img src="docs/media/looks-side-by-side.gif" alt="The two looks side by side, Moonlit Neko on the left and Professional on the right, walking the same pages together: Home, Your apps, Backups, Hardware, Ask Neko and Settings, first dark, then light." width="100%">
</p>

## Ask Neko

An optional AI assistant on the dashboard. It explains what the dashboard shows and what to do about a problem, and can suggest a fix from a fixed list, which runs only when you approve it. Its model runs on this PC. See [ASSISTANT.md](nekoserver/ASSISTANT.md) for what it needs.

## What NekoServer never does

- **Format a drive.** A drive that cannot be used is listed with the reason and what to do yourself.
- **Delete your photos, films, music or files.** Switching an app off stops it and keeps everything. The uninstaller lists what it would remove and asks twice; your own folders and shares stay.
- **Open your server to the internet.** No port forwarding, no public address.
- **Write onto the wrong drive.** If a drive or a share is missing, the apps that need it stay stopped and nothing is written in its place; the dashboard names it.
- **Say something passed that nobody tested.** A check a program made, a thing you saw yourself and a thing not tried yet are shown apart.

## Updating, and taking it off

- **Update**: on the dashboard's Updates page, **NekoServer** tab, press **Check for updates**, then **Upgrade NekoServer**. Or run `sudo bash install.sh` in your NekoServer folder: when GitHub has a newer release than the folder, it offers to get it (`git pull`) and then updates the server. Your settings, accounts and files stay. A server keeps exactly the apps it has, and nothing is removed from its backups until you choose a number.
- **Linux's own updates** are never installed by NekoServer: the Updates page shows what is waiting and whether the PC needs a restart, and you install them yourself.
- **Cloned before 0.40.0?** `git pull` does not work once: clone it again and copy your `my-config.json` into the new folder; [Updating from a clone made before 0.40.0](nekoserver/README.md#install) shows the commands.
- **Uninstall**: `sudo bash uninstall.sh`. It lists what it would remove, you choose, and it asks twice.

## Release channels

Each release on GitHub is one of two kinds, and its tag says which:

- **Stable**, tagged `vX.Y.Z` (for example `v1.0.0`, the first stable release).
- **Beta**, numbered from 2.0.0: `vX.Y.Z-beta.N` (for example `v2.0.0-rc.2`), then release candidates `vX.Y.Z-rc.N`, then the release itself. Each number is used once. (The betas before 2.0.0 were `vX.Y.Z-beta` or `vX.Y.ZBeta`.) A beta is marked **Pre-release** on GitHub, so GitHub's "Latest" release is never a beta. Servers are offered betas after **Join the beta** on the Updates page's NekoServer tab (1.2.4 and later).

A check on GitHub (the "Release channel" job) marks each new release as its tag says, and fails on a tag that is neither. `git pull` follows the `main` branch, whatever the tags say.

## More

- What changed in each version: [CHANGELOG.md](CHANGELOG.md)
- How the parts connect: [the wiki's Architecture page](https://github.com/fp581/NekoServer-All/wiki/Architecture)
- What is tested, experimental or not supported: [SUPPORT.md](nekoserver/SUPPORT.md)
- Storage and the NAS: [STORAGE.md](nekoserver/STORAGE.md) · Recovery: [RECOVERY.md](nekoserver/RECOVERY.md)
- How support for another Linux family is added: [PORTING.md](nekoserver/PORTING.md)
- Every change is tested automatically. The tests simulate the hardware, so try a full round on your own PC (play a video, upload a photo, restore a file) before trusting it with your only copy of anything.

## Licence

NekoServer is free software under the **GNU General Public License, version 3** ([LICENSE](LICENSE)). Copyright © 2026 fp581 and NekoServer's contributors.

In plain words: you may use it, study it, change it and share it, also for money. When you share it, changed or not, you give the people who receive it the source code and the same freedoms, under the same licence. Nobody may turn it into a closed product. It comes with no warranty.

What NekoServer bundles from others keeps its own licence: the Rust libraries of the background program ([THIRD-PARTY-NOTICES.md](nekoserver/runtime/THIRD-PARTY-NOTICES.md): MIT, Apache-2.0, BSD and public domain) and the dashboard's Atkinson Hyperlegible font ([SIL Open Font License](nekoserver/dashboard/ATKINSON-LICENSE.txt)). The apps NekoServer sets up (Jellyfin, Immich, Nextcloud and the others) are downloaded from their own projects, under their own licences.
