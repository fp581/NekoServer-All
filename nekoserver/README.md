# NekoServer v2.0.0-rc.17

NekoServer turns a PC running **Arch Linux**, **Nyarch**, **Debian**, **Ubuntu**, **Fedora**, **RHEL** (and Rocky Linux, AlmaLinux) or **openSUSE** into a home server: your own video library, photo backup from your phone, music streaming, and a private cloud drive. One command sets up the apps, creates their accounts, connects them together, helps you set up your phone, makes them reachable from anywhere through **Tailscale** (privately, only for your own devices) and schedules backups.

It does **not** install Linux. You do that first (see [What you need](#what-you-need)). Setup **never formats a drive that has anything on it**. It prepares a new, empty drive only when you choose it.

---

## What you get

| App | What it does | Where your files live |
| --- | --- | --- |
| **Jellyfin** | Watch your films and shows on a TV, phone or browser | Media drive |
| **Seerr** | Request a film or show; it is found and added for you | |
| **Sonarr / Radarr / Lidarr** | Find and organise shows / films / music | |
| **Bazarr** | Finds subtitles for the films and shows Sonarr and Radarr keep ([SUBTITLES.md](SUBTITLES.md)) | |
| **Prowlarr** | Manages the sources Sonarr, Radarr and Lidarr search | |
| **qBittorrent** | Downloads what they find | Media drive (video), apps drive (music) |
| **Navidrome** | Stream your music to phones and browsers | Apps drive |
| **Immich** | Back up and browse photos and videos from your phone | Apps drive |
| **Nextcloud** | Your own private cloud drive (like Google Drive) | Media drive |
| **Dashboard** | One page for your apps, backups, drives and live hardware: processor, graphics, temperatures, fans, network. Fan curves, fan groups and RGB lighting (OpenRGB) too. Works on phone and tablet, installable as an app | |
| **Restore page** | On the dashboard: get photos, files, the list of app passwords or an app's settings back from a backup, by date, into a new folder ([DASHBOARD.md](DASHBOARD.md#restore)) | |
| **Tailscale** | Use your apps from anywhere, privately, on your own devices | |

Seerr, Sonarr, Radarr, Bazarr, Lidarr, Prowlarr and qBittorrent come with **Also find and download new ones**, a switch inside Films and shows and inside Music. It is on unless you switch it off. Switched off, you get Jellyfin or Navidrome alone. You don't have to use these apps: Jellyfin, Immich and Navidrome play and show your own files without them.

**Only want some of it?** Setup's first page has a switch for each app: Photos (Immich), Films and shows (Jellyfin, with Seerr and the download apps when you want them), Music (Navidrome) and Personal files (Nextcloud). Any combination works, photos alone or none included; the dashboard, the backups and Tailscale are always set up, and the shared folders when there is something to share (photos, films and shows, or music). To add one you left out, use the dashboard's **Add apps** page later, which runs setup for it, or switch it on when you run setup again. To take an app away, press **Remove** on the same page, or switch it off when you run setup again. That deletes nothing: its settings and your files stay, and adding it again brings it back as it was ([GUIDED-SETUP.md](GUIDED-SETUP.md#the-media-apps-three-groups-a-yes-or-no-each)).

Also included: shared folders on your home network (Samba) and, if you want them, Steam on a TV connected to the server and phone alerts when something fails (ntfy).

**What you can switch on** (setup's first page): **Steam on your TV** (for a TV plugged into the server: Steam with controller and graphics support, Remote Play from your gaming PC, Bluetooth for a controller and a YouTube shortcut), phone alerts, outage warnings, the AI assistant, downloads through a VPN, **Family Nest** (your chosen folders backed up to a family member's NekoServer in another house, over Tailscale, and room on yours for theirs: [FAMILY-NEST.md](FAMILY-NEST.md)), drives in a NAS, and **backup cards**: a copy of your photos and documents on SD cards or USB sticks you keep somewhere else, filled a little more each night one is plugged in ([BACKUP-CARDS.md](BACKUP-CARDS.md)). Each is off until you switch it on, here or later on the dashboard's **Add apps** page ([DASHBOARD.md](DASHBOARD.md#add-apps)).

---

## What you need

**A computer that stays on**, with:

- **A 64-bit Intel or AMD processor** (x86_64). A Raspberry Pi or another ARM board will not do.
- **Linux, 64-bit (x86_64)**, already installed, up to date, and connected to the internet. One of:
  - **Arch Linux** or **Nyarch**
  - **Debian 12** or newer, or **Ubuntu 24.04** or newer (also Linux Mint and other Ubuntu-based systems built on those)
    - On Debian 12 and 13, setup builds NekoServer's program with Debian's newer Rust (`rustc-web`), since their own `rustc` is too old. When Debian's older `rustc` is already installed, setup puts `rustc-web` in its place by itself (it provides the same commands); it asks you to run `sudo apt install rustc-web cargo-web` yourself only when apt would also remove something else with the older Rust.
  - **Fedora 42** or newer (tested: a Fedora 45 test machine runs every release candidate; see *Fedora* below and [SUPPORT.md](SUPPORT.md))
  - **RHEL 10**, **Rocky Linux 10**, **AlmaLinux 10** or **CentOS Stream 10**, or newer (new: tried only on AlmaLinux in a test setup so far; see *RHEL* below). Version 9 is not enough: its Python is too old.
  - **openSUSE Leap 16** or newer, **Tumbleweed** or **Slowroll** (tried on Leap 16 and Tumbleweed in a test setup; see *openSUSE* below). Leap 15 is not enough: its Python is too old.
- **8 GB of memory or more.** The apps use about 2 GB when idle, and more while Immich looks at new photos or Jellyfin converts a video; with less, those can be stopped for lack of memory. Setup shows what it found.
- **Your phone**, to set up the apps on it during installation.
- **One drive is enough**, new and empty or already formatted (ext4 is the safe choice). Any number of drives works. One drive can hold everything (about 70 GB free), even the system drive (the drive Linux runs from). With more, setup asks which one does what. The roles:

| Role | Used for | Size | Notes |
| --- | --- | --- | --- |
| **Apps** (the apps drive) | NekoServer, the apps' settings and databases, and photos and music unless you place them elsewhere | At least 20 GB free; 100 GB or more recommended | The fastest drive you have. |
| **Media and backups** (the media drive) | Films, shows, Nextcloud files, backups | At least 50 GB free; 500 GB or more recommended | The biggest drive you have. Can be the same drive as the apps. |
| **USB backup drive** (optional) | The weekly USB copy: your photos, Nextcloud files, the app settings and the list of app passwords | At least 18 GB, and room for those files | A drive you can unplug and keep elsewhere: exFAT or ext4. **None for now** is an answer too. |

Immich's photos, the films and shows, the music and Nextcloud's files can each go on a different drive. The apps themselves are installed together on the apps drive. Setup checks the sizes when you pick the drives, before it opens a drive or saves anything. If a drive is too small, setup tells you at once, with the numbers, and you pick another one. If a backup would be on the same drive as what it protects, setup tells you so, once.

The apps drive and the media drive can be ext4, XFS or Btrfs (a Btrfs pool over several drives counts as one). They can also be inside an LVM volume, a software RAID array or an encrypted (LUKS) drive. Linux must unlock an encrypted drive at every start (it is listed in `/etc/crypttab`), because that is when setup opens it.

> ⚠️ **Formatting erases everything on a drive.** Setup never formats a drive that has anything on it. It prepares a new, empty drive only when you choose it. A drive counts as empty when setup finds nothing at all on it. A drive that is already formatted, as most new USB drives are, does not count as empty. The USB backup drive can stay as it was sold, when that is exFAT. To use such a drive for your apps or your media, format it as ext4 yourself (for example with GNOME Disks), and double-check which drive you are formatting. Later, the dashboard's **Drives** page can erase a disk you add, but only when you press a button that says so (**Erase and prepare**, for example) and confirm.

Steam on your TV comes from your Linux's own repositories on Arch/Nyarch, Debian, Ubuntu, Fedora and openSUSE Tumbleweed; RHEL (and Rocky/AlmaLinux) and openSUSE Leap have no Steam package, so the step skips itself there. Steam is in a part of the repositories that is off by default: Arch's **multilib**, Debian's contrib/non-free with 32-bit packages, Fedora's RPM Fusion Steam repository, or openSUSE's non-OSS. Setup never switches those on by itself. It tells you the exact command, and then you run setup again. On Debian and Ubuntu, Steam's installer asks you to accept Valve's licence. Since you chose Steam on your TV, setup answers "I agree" for you (without an answer the install fails). See [TV-SETUP.md](TV-SETUP.md).

---

## Install

Open a **terminal** (Ctrl+Alt+T on most desktops), logged in as your normal user.

**First, check that `sudo` works.** Type `sudo true` and press Enter. It asks for your own login password (nothing appears while you type it; that is normal). If it then says nothing, `sudo` works: go on below.

If it says `command not found`, or that you are `not in the sudoers file` (Debian does this when a root password was set during its installation):

- Become root: type `su -` and give the root password.
- On Debian: `apt install sudo`, then `usermod -aG sudo yourname` (your own login name).
- On Arch: `pacman -S sudo`, then `usermod -aG wheel yourname`, then `echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/wheel`.
- On another Linux: install sudo with its package manager and let your account use it.
- Type `exit`, log out, log in again, and check `sudo true` again.

**Then download the install file and run it.** This one command does both:

```bash
curl -fLo nekoserver-install.sh https://github.com/fp581/NekoServer-All/releases/latest/download/nekoserver-install.sh && bash nekoserver-install.sh
```

`curl: command not found`? Ubuntu Desktop and some other systems have `wget` instead:

```bash
wget -O nekoserver-install.sh https://github.com/fp581/NekoServer-All/releases/latest/download/nekoserver-install.sh && bash nekoserver-install.sh
```

You can also download `nekoserver-install.sh` in your browser from the [releases page](https://github.com/fp581/NekoServer-All/releases/latest). Then open a terminal in your downloads folder and run `bash nekoserver-install.sh`. Double-clicking the file does not work on most desktops.

The install file belongs to one release and installs only that one. It checks that NekoServer supports your computer, asks for your password, downloads the release's files and compares their checksum with the one written inside it. If they differ, it deletes the download and stops. Otherwise it puts the files in `/opt/nekoserver/<release>` and starts setup.

On a server that already has NekoServer:

- **It runs another release:** the install file changes nothing and tells you what to do. Update on the dashboard's **Updates** page instead.
- **It runs the same release:** the install file starts that release's setup again.

#### Your NekoServer folder

The guides say `cd NekoServer-All/nekoserver`. That is the folder `git clone` makes. If you used the install file, your folder is `/opt/nekoserver/<release>/nekoserver` instead, for example `/opt/nekoserver/2.1.0/nekoserver`. Everything else in the guides is the same. The folder belongs to the administrator, so put `sudo` in front of a command that changes a file there.

#### Check the install file first

This is optional. The file is plain text: `less nekoserver-install.sh` shows it (press `q` to close it).

- **Its checksum.** Run `sha256sum nekoserver-install.sh` and compare the result with the `sha256` shown next to the file on the [releases page](https://github.com/fp581/NekoServer-All/releases/latest). This shows that your download is complete and unchanged.
- **That it is the published file.** GitHub signs a record of every release from 2.1.0 on, and lets nobody change the release after that. [GitHub's command line tool](https://cli.github.com) compares your file with that record. It asks you to sign in to GitHub first. Put the release's number in place of `2.1.0`:

  ```bash
  gh release verify-asset v2.1.0 nekoserver-install.sh --repo fp581/NekoServer-All
  ```

- **Where it was made.** With the same tool, this shows that the project's own release workflow made the file:

  ```bash
  gh attestation verify nekoserver-install.sh --repo fp581/NekoServer-All \
    --signer-workflow fp581/NekoServer-All/.github/workflows/release-files.yml
  ```

#### Install with git instead

```bash
git clone https://github.com/fp581/NekoServer-All.git
cd NekoServer-All/nekoserver
sudo bash install.sh
```

`git: command not found`? Ubuntu Desktop and some other systems don't come with git. Install it with `sudo apt update && sudo apt install git` (Fedora and RHEL: `sudo dnf install git`; openSUSE: `sudo zypper install git`; Arch: `sudo pacman -S git`), then run the three lines again.

#### What happens next

Setup begins with a check of the computer. After your yes to it, allow 5 to 15 minutes before the next questions, or longer on a slow connection. The review shows which steps still need you, such as signing in to Tailscale or testing your phone. Which questions you see depends on your choices.

1. It **checks whether the computer is ready** and shows you what it found: what must be fixed first, what is good to know, and what is fine. Below that it lists what setup is about to change. Nothing has been changed at this point. Type `yes` (or press **Go on to setup** in the window) to go on. Python is needed for the check: on a Linux without it, setup asks before it installs it.
2. It **gets the system ready and installs the packages the apps need** (Docker, Tailscale and a few tools), switched off until their own setup step. Samba and Caddy are installed later, and only when you share folders or turn on the home gateway. It needs 5 GB free on the system drive (the drive Linux runs from). With less, it stops before it changes anything. How this works on each Linux is under *What setup does on your Linux* below.
3. It **prepares NekoServer's background program**, which runs the backups, the dashboard and the checks. Setup uses the ready-built one if it matches your release and folder. Otherwise it installs the tools it needs and builds it on the server. [How setup verifies the release build](RUST-RUNTIME.md#the-releases-ready-built-runtime)
4. The **questions start**, in the terminal and in the same window (on a server with a desktop).

**If a download fails.** A site that does not answer is tried up to three times in all, 20 seconds apart. If it still cannot be reached, setup names the site (`download.docker.com`, say) and the likely causes: something on your network blocking that site (a proxy, a router or parental filter, an ad-blocker such as Pi-hole, a VPN), the site being down for a while, or no internet right now. Check that the site opens in a browser on the server, allow it if your network blocks it, and run `sudo bash install.sh` again. On a server with a desktop the setup window opens to show this too.

**A firewall?** If one such as ufw is switched on, allow your home network to reach the shared folders (port 445) and the home addresses (ports 8442-8447, or 8450-8499 when another program has one of those), for example `sudo ufw allow from 192.168.1.0/24 to any port 445,8442:8447,8450:8499 proto tcp` with your own network instead of `192.168.1.0/24`; the Tailscale addresses need no rule.

<details>
<summary><b>What setup does on your Linux</b> (Arch, Debian and Ubuntu, Fedora, RHEL, openSUSE): only if you want the details</summary>

- **Debian / Ubuntu:** it only **refreshes the package lists** (`apt-get update`) and installs just what NekoServer needs. Updating the rest of your system stays your own routine. If a Linux update is waiting for a restart (one setup itself just installed can be the cause), it asks you to restart first; run setup again after the restart and it carries on where it stopped. Docker comes from Docker's own repository and Tailscale from Tailscale's. If Debian's or Ubuntu's own Docker (`docker.io`) is installed, it stops and asks you to remove it first, because the two must not be mixed.
- **Arch / Nyarch:** after your yes to the check, it **updates the system** (`pacman -Syu`, because Arch only supports full updates). If the update installed a new Linux kernel, it asks you to restart the server and run the command again.
- **Fedora:** like Debian, it only **refreshes the package lists** (`dnf makecache`) and installs just what NekoServer needs; Docker comes from Docker's own repository and Tailscale from Tailscale's. If Fedora's own Docker (`moby-engine`, `podman-docker`) is installed, it stops and asks you to remove it first. **SELinux** can stay enforcing (Fedora's default): setup's first step adds the file labels, ports and small policy module NekoServer needs, and the uninstaller takes them away again (SERVER-OS.md, "SELinux"). Fedora's firewall (firewalld) needs the shared-folder and home-address ports opened; setup shows the command.
- **RHEL, Rocky Linux, AlmaLinux, CentOS Stream:** as on Fedora (package lists refreshed only, Docker and Tailscale from their makers' repositories, SELinux and firewalld the same). Caddy (the home gateway) and qrencode come from **EPEL**, Fedora's extra packages for these systems: setup adds it if it isn't there yet (from the system's own repositories, or from EPEL's site on RHEL itself). RHEL's own container tools that clash with Docker's (`runc`, `podman-docker`) must be removed first; setup says so. Podman itself can stay.
- **openSUSE:** everything comes from openSUSE's own repositories (Docker, Compose, Caddy and Tailscale included), and only the package lists are refreshed (`zypper refresh`). One exception: when the freshly installed Python cannot load parts of itself because the system's libraries are older than it (seen on a Leap 16 that had not been updated for a while), setup brings the installed packages up to date (`zypper update`; on Tumbleweed and Slowroll, which are rolling, `zypper dist-upgrade`) and goes on. SELinux is handled as on Fedora (Leap 16 enforces it by default on new installs); firewalld needs the same ports opened.

While it installs, a package source that does not answer is tried again a little later (also when `apt-get update` only warns about it), and when another program is already installing packages (automatic updates, a software centre) setup says so and waits for it, up to 10 minutes. Refreshing the package lists on Debian, Ubuntu, Fedora, RHEL and openSUSE is stopped after 20 minutes, and setup goes on with the lists from before. A package manager that runs out of time while it installs is asked to stop and waited for, never killed, so it never leaves its lock or a half-made change behind; a pacman lock that no program has open (left by one that was cut off) is removed. A damaged repository key (Docker's or Tailscale's) is downloaded again. If the server's clock is wrong, downloads and package checks fail ("not yet valid", "expired"); setup then says so and how to fix it: `sudo timedatectl set-ntp true`. The list of what setup found on the server notes it too when the network does not keep the clock right.

</details>

### Choose apps and review the plan

On **What would you like this server to do?**, choose the apps and extras you want. In the terminal, type the number of a line to switch it on or off. **Films and shows** and **Music** each have an **Also find and download new ones** switch. Turning it off leaves Jellyfin or Navidrome available for your own library.

Go on through the drives, the backup times and the app accounts. Then read the review. It shows the apps you chose, where they will store files and which steps still need you. To go ahead, press **Install selected apps** in the window or type `yes` in the terminal. Type `back` to go back to the first page. Enter alone does not say yes. Setup's own tools were installed before this, and setup saves your choices in `my-config.json` as you go.

After you approve, setup asks you to choose a model if you enabled Ask Neko.

On a server that already has NekoServer, setup first says what it found (the release that is set up, a setup that was cut off and where, or saved answers) and offers the choices that apply.

**Where should NekoServer store your apps and files?** is asked before that yes. Setup lists every drive connected to the server (size, kind, model, the name you gave it, how full it is) and asks for the apps drive, the media drive, where Immich's photos, the films and shows, the music and Nextcloud's files are stored (the apps drive, the media drive or another connected drive), and an optional USB backup drive. Each line comes with a recommended drive: press Enter to take it, or type another drive's number. You never type a drive's name, and choosing a drive changes nothing on it. A new, empty drive can be chosen too. It is never the one Enter takes: setup shows its make, size and serial number, asks you to type `yes`, and prepares it (as ext4) only after you approve the installation. Setup never formats a drive that has anything on it. It prepares a new, empty drive only when you choose it. A drive that cannot be used for a role is still listed, with the reason and the sizes in numbers (the apps need at least 20 GB free, the media and backups 50 GB). The system drive can be chosen too, so a server with one drive works; setup says what that means first. (Another drive for one group's apps is not offered yet: the apps are installed together, on the apps drive.)

Then it asks **whether you already have films, shows or music**, and for their folders (up to 8 of each kind): used where it is (nothing is copied) or copied into the library, and whether new ones are saved there too. After setup, the dashboard's **Media folders** page adds more folders, disconnects one (**Disconnect folder**) and chooses where new downloads go (DASHBOARD.md).

Still before that yes, it asks **when the backups run and how many nightly backups to save** (1 to 7, 3 unless you choose), and **how to set up your app accounts**: strong passwords made for you (recommended; the dashboard PIN and the shared-folder password are made too) or your own logins (you type each app's login, a dashboard PIN of 6 to 8 digits and the shared-folder password, each twice).

Once you start, it first lists what it found on the server (processor, systemd, Linux family, Docker, firewall and so on), then it:

1. **Connects the server to Tailscale** so you can use your apps from anywhere. It pauses, explains what Tailscale is, and opens the sign-in page. You create a free account (with Google, Microsoft, Apple or GitHub) and approve the server.
2. **Opens the drives you chose** and checks that each one is the drive you meant, at every start from then on. Files it finds on a drive stay where they are.
3. **Saves the logins and secrets from the accounts page** on the apps drive, where only root can read them.
4. **Installs the apps, creates an account for each one**, connects them to each other, and **turns on the graphics chip for video** in Jellyfin and Immich when your server has an Intel or AMD one ([HARDWARE-VIDEO.md](HARDWARE-VIDEO.md)). Their questions (download sources, the music check's login, and the shared-folder password only if the accounts page left it unchosen) are asked in the setup window as well as the terminal. The download sources come as a list with the recommended ones selected: Torrentio, 1337x, YTS, EZTV, Nyaa, Knaben, RuTracker and The Pirate Bay (TorrentGalaxy is no longer in Prowlarr's list; its releases come through Torrentio). Press **Add selected sources** and they are added to Prowlarr. RuTracker needs a free account there, so setup asks for its login, and you can skip it. Some sites (1337x and EZTV among them) are guarded by Cloudflare, which turns away anything that is not a browser: setup adds them through **Byparr**, a small helper beside Prowlarr that opens their pages as a browser would. Only those sites go through it. When you update NekoServer and the list has new sources, setup asks once whether to add them (**Add them** or **Leave Prowlarr as it is**); your own sources stay as they are.
5. **Sets the dashboard PIN** from the accounts page. It lets you change fans and lights from your phone, and change apps from the dashboard on every device (restarts, updates, Ask Neko, media folders, backup cards). Only if none was chosen there does it ask for one (6 to 8 digits, typed twice; Enter skips it).
6. **Sets up the TV** if you switched that extra on (nothing is asked otherwise) and **puts shortcuts on the desktop** for the dashboard, the web browser, Steam and each app ([Desktop shortcuts](#desktop-shortcuts)).
7. **Gives each app a private Tailscale address and helps you set up your phone.** First it shows what it checked itself: this server signed in to Tailscale, the private addresses, a phone in your Tailscale account, each app. Then the steps for the phone, with a page of QR codes: scan a code with the phone camera to open each address. For every app it tells you which phone app to install (iPhone and Android), what to type, and which username to use.
8. **Uses your home network by itself**, for the apps at home without Tailscale: with several connections it takes the cable before Wi-Fi and says which it uses.
9. **Sets up the extras you switched on**: phone alerts (the steps, the topic's address, then a test message and `Did the test message arrive on your phone?`) and outage warnings (the steps for the outside service, the check-in address, then a test check-in).
10. **Makes the backup key with the backup password you chose** on the accounts page. That password encrypts your saved app logins in the backups. Write it down: you need it to bring that list back. You are asked for it only once, and the night-time backups run on their own.
11. **Runs the first checkup and backup**, once every step is done: an app health check, then each backup you set up, straight away instead of the first night, then a check of the whole server. It says which ones finished and names anything that needs attention. This takes a few minutes to an hour, depending on how much is on the drives.
12. **Shows the finishing page**: what's done, what needs you first and what waits for it, your app addresses, whether a dashboard PIN is set, and how to see your passwords.

Whenever it needs you, it shows numbered instructions, opens the right page, and asks in the step's own words, such as `Is this server connected to Tailscale?`, with a line under it on how to answer (`Type yes or no, then press Enter.`). Answer `no` to see the step again. Steps that belong together (setting up the phone, trying the TV) are listed as one part with one question at the end.

### Two ways to follow the installation: the terminal and the setup window

It is one installation, which you can follow and answer in two places at the same time. Use whichever you like; you can switch between them at any moment.

**1. The terminal** (always there). This is where the installation runs.

1. Open a terminal: on most desktops press **Ctrl+Alt+T**, or open the apps menu and search for **Terminal** (it may be called Konsole, GNOME Terminal or Console).
2. Go to the folder and start setup:

   ```bash
   cd NekoServer-All/nekoserver
   sudo bash install.sh
   ```

3. Type your own login password when `sudo` asks for it (nothing appears while you type; that is normal) and press Enter.
4. Answer the questions by typing and pressing Enter: `yes` or `no`, a number from a list, or a password. Keep this terminal open until the finishing page: closing it stops the installation (running the command again continues where it stopped).

**2. The setup window** (on a server with a desktop). A small window opens in your web browser by itself, with the check of the computer. After your yes it waits while the packages are installed and NekoServer's program is built (usually 5 to 15 minutes), then it goes on to setup's first page. The terminal says so and shows the window's address, for example `http://127.0.0.1:40123/t/AbC.../`. If setup stops before then (a site it downloads from cannot be reached, say), the window says why.

- **Before setup starts** it shows the same first page as cards, each with a switch that says yes or no, then **Continue** to the storage page and the review, and one button, **Install selected apps** (the same as typing `yes` in the terminal). From then on the choices are fixed for this run; run setup again to change one.
- **While setup runs** it shows the step under way, what that step installs and why, and every question setup asks, with buttons and boxes to answer it. Answer it there or in the terminal: whichever comes first counts. A step you confirm yourself (the phone, a TV test) also has **Finish this step later**: it leaves that step for later and setup goes on, the same as Ctrl+D in the terminal.
- **Every question can be answered in the window or the terminal.** That includes connecting the media apps, music setup and the shared-folder password.
- **Closed the window, or it did not open?** Copy the address the terminal showed into a browser **on the server**, from your own account, and it opens again (a window still open elsewhere then says it was opened somewhere else). It works only on the server (it is not reachable from another computer or a phone) and only while setup runs. Without a desktop, use the terminal alone: it asks everything too. **No desktop on the server** (Ubuntu Server, say)? The terminal is enough. To follow in a browser on another computer anyway, the terminal shows a line such as `ssh -L 40123:127.0.0.1:40123 you@<this server's address>`: run it on that computer, keep it open, and open the window's address there. The window then lets you in as the account that ran `sudo`. That tunnel brings only the setup window to your computer. So its finishing page gives the apps' home and Tailscale addresses, and the dashboard's Tailscale address, where they are set up. For an app or the dashboard that opens on the server only, it shows the extra `ssh -L` command to run instead of a link.
- **At the end** it shows the finishing page (what's done, what still needs you, your app addresses), which stays in the window until you close it, also after setup has closed.

More detail: [GUIDED-SETUP.md](GUIDED-SETUP.md#the-setup-window-in-detail).

**Stopped, or something not finished?** Run `sudo bash install.sh` again. It keeps everything already done and continues with the rest. Steps you already confirmed (Tailscale, the phone, the TV tests) are not asked again.

Your settings are saved in `my-config.json` next to the installer. Setup creates it the first time, with your user filled in (the timezone is the server's own, `"auto"`), so you don't need to edit it. See [Optional settings](#optional-settings).

**Updating to a newer release.** In the `NekoServer-All/nekoserver` folder:

```bash
sudo bash install.sh
```

When GitHub has a newer release than the folder holds (on your release channel), it says so first and asks whether to get it (`git fetch --tags && git checkout <release>` in this folder). Enter takes it: the folder is brought up to date (git refuses when that would overwrite a change of your own in it) and setup starts again with the new files, offering **Review this NekoServer upgrade**. Without the internet, or for a folder not made with `git clone` (the install file's, for example), it says so and goes on with the files it has. If you check the release out yourself first, the same happens. From the dashboard: **Updates** page, **NekoServer upgrade** tab, **Check for updates**, then **Upgrade NekoServer**.

Your `my-config.json` stays where it is (git does not touch it); setup updates what changed, gets the background program for the new version and keeps everything else. Steps the new release added are added to your settings' profiles (the log names them); a step you took out yourself stays out. Read the new version's *Upgrade notes* in [CHANGELOG.md](../CHANGELOG.md) first.

**Updating from a clone made before 0.40.0** (a server running 0.39.x or older). The repository's history was cleaned in 0.40.0, so an older clone cannot simply `git pull`: git refuses ("refusing to merge unrelated histories") or wants to merge the whole old history back. Clone it again once, in the folder that holds `NekoServer-All`:

```bash
mv NekoServer-All NekoServer-All.old
git clone https://github.com/fp581/NekoServer-All.git
cp NekoServer-All.old/nekoserver/my-config.json NekoServer-All/nekoserver/
cd NekoServer-All/nekoserver
sudo bash install.sh
```

The third line copies your settings into the new folder. If you forget it, setup finds the copy it saves on the apps drive and copies it in by itself. It says so (`The settings of this server are in …`). Nothing installed runs from the old folder, so once setup has finished you can delete `NekoServer-All.old`. After this, updates are `git pull` again.

Coming from a release before 0.39.2, where each release had a folder named for its version (`nekoserver-v0.37.3`, say)? After `git pull` the folder is simply `nekoserver`, and your `my-config.json` is still in the old one. Setup finds it there, or the copy it saves on the apps drive, and copies your settings in by itself. It says where it found them (`The settings of this server are in …`). The old folder can then be deleted.

---

## Using your server

**Passwords.** Every app's username and password is saved on the server. To see an app's login (with a QR code to scan on your phone; the screen is cleared afterwards):

```bash
sudo python3 /srv/nekoserver/installer/releases/v<version>/account-setup.py show jellyfin
```

(`/srv/nekoserver` is the apps drive's folder and `<version>` the release you run, the number at the top of this page; the finishing page shows the exact command.)

Keep a copy somewhere safe, such as a password manager.

**On your phone (anywhere, at home or away).** Keep the **Tailscale** app turned on, then use the apps setup installed. The addresses look like `https://yourserver.tailXXXX.ts.net:8443`. Setup shows yours, and the phone setup page lists them with QR codes; open it again any time on the server at `/usr/local/share/nekoserver-pages/phone-setup.html`.

| App | Phone app | Address ends in |
| --- | --- | --- |
| Jellyfin (films and shows) | Streamyfin (Jellyfin's own app works too) | `:8443` |
| Seerr (requests) | Phone browser (add it to your home screen) | `:8444` |
| Immich (photos) | Immich | `:8445` |
| Navidrome (music) | Amperfy (iPhone), Substreamer or Ultrasonic (Android) | `:8446` |
| Nextcloud (files) | Nextcloud | `:8447` |
| Dashboard (status) | Phone browser (add it to your home screen) | `:8448` |

The short guide to this is in [DASHBOARD.md](DASHBOARD.md#open-it-on-your-other-devices).

These addresses are **private**: they work only on devices signed in to your Tailscale account. Nothing is opened to the public internet, and your router needs no changes.

**On a TV** Tailscale runs on Android TV, Google TV and Apple TV, but not on LG, Samsung or Roku TVs, and casting from the phone does not work: [GATEWAY.md](GATEWAY.md#on-a-tv) says what to do on each.

**On other devices at home** you can also use your server's home address.

> **First, in your router, reserve that address for the server** (the setting is usually called "DHCP reservation" or "static lease"). Otherwise it can change after a restart (or with a new router) and the home addresses and shared folders stop working; the dashboard then shows the alert *Your server's address on your home network changed*, and NekoServer moves them to the new address by itself within about ten minutes (it looks every five minutes, and two minutes after a start, and runs setup again without questions; `nekoserver-home-address.timer`). Every bookmark and phone app then needs the new address, which is why the reservation is worth making.

The home address is, for example, `https://192.168.1.20:8442` for the app menu (ports 8443–8447 for the apps, as above; when another program on the server already uses one of these ports, setup takes a free one from 8450–8499 instead and says so, and the app menu links each app with its right port). The end of setup shows the app menu address. Browsers warn about the certificate the first time, because your server made its own; [GATEWAY.md](GATEWAY.md#the-warning-at-the-home-address) explains what to do. The Tailscale addresses have ordinary certificates, so there is no such warning. At the end, setup opens each home and Tailscale address from the server. One that does not answer is listed on the finishing page as still to do.

**The dashboard** shows your apps, backups, drives, alerts and live hardware (processor, memory, graphics, every temperature sensor and fan it can find, network, processes). On the server it is at `http://127.0.0.1:8787` (or **NekoServer Dashboard** in the app menu); on your phone or laptop (Tailscale on) at `https://yourserver.tailXXXX.ts.net:8448`, also on the phone setup page. You can change fan curves, group fans that should share one curve, name your fans, and set RGB lighting (*Fans & lights*; phones and tablets need the PIN chosen during setup). Every app change needs the PIN on every device, the server too: restarting or closing an app, app updates and upgrading NekoServer, Ask Neko, Media folders, Drives, Backup cards and Family Nest. The dashboard has several themes, each light or dark: it starts in **Professional**, and **Moonlit Neko** has the cat. Choose on the **Themes** page. The server remembers your choice for your Tailscale login, on every device, and for the browser on the server itself. On the home network, each browser remembers its own. On a phone or tablet, choose *Add to Home Screen* / *Install app* to use it like an app. To keep it on the server only, set `"remote": false` under `"dashboard"`. Sonarr, Radarr, Bazarr, Lidarr, Prowlarr and qBittorrent are only reachable from the server's own browser, on purpose.

**The shared folders** open from any computer at home: *Media* with your films and shows, *Music* with the music Navidrome plays, and *Photos* with the photo archive. (With the music placed on the same drive as the films, it is in *Media*, under `music`.) They are read-only by default; `"samba_media_write": true` under `"networking"` lets other computers add films and music. Windows does not list them under *Network* by itself (a Mac may): type the address, with your server's home address instead of `192.168.1.20` (setup's log shows these lines with your own address and username).

- **Windows:** in File Explorer's address bar type `\\192.168.1.20\Media` and press Enter. To keep it as a drive letter, right-click *This PC*, *Map network drive*, and type the same address.
- **Mac:** in Finder choose *Go*, *Connect to Server*, type `smb://192.168.1.20/Media`, and choose *Registered User*.
- **Linux** (GNOME Files, Dolphin): press Ctrl+L and type `smb://192.168.1.20/Media`.
- **Chromebook:** in *Files* choose *More* (⋮), *Services*, *SMB file share*, and type `\\192.168.1.20\Media` as the file share URL.

Sign in with the username of the account that ran setup (`"samba_user"` under `"networking"` names another) and the password you chose for the shared folders in setup. Windows offers to remember it.

**A friend should see your films.** The simplest way is **Share your library** on the dashboard's **Family Nest** page: a machine of its own on Tailscale that reaches only the library, and logins that see only what you choose ([FAMILY-NEST.md](FAMILY-NEST.md#share-your-library)). To do it by hand instead, give them a login of their own in Jellyfin, never yours: open Jellyfin on the server, *Dashboard* → *Users* → **+**, and leave *administrator* off. At your home, they use the home address (`:8443`). From their own home, NekoServer opens nothing to the internet, so they need Tailscale too: in the Tailscale admin console (*Machines*), open this server's menu and choose **Share**, and send them the link; they install Tailscale with a free account of their own, accept it, and open the Jellyfin address ending in `:8443`. Sharing the server lets them reach its other addresses too (each app still asks for a login). The dashboard shows them nothing: only you can see your server's status, drives and backups ([DASHBOARD.md](DASHBOARD.md#who-can-see-the-dashboard)). Share the server only with people you trust, or limit them to port 8443 with Tailscale's access rules. (Not tried in NekoServer's own tests yet.)

**Someone else in the family.** Give each person a login of their own, never yours, so their photos and files stay theirs:

- **Photos (Immich):** sign in to Immich with your login, open *Administration* → *Users* → **Create user**. On their phone, in the Immich app, they use the same address with their own login and switch on *Backup*. Their photos go into their own library, and the weekly backups copy every person's photos, theirs too.
- **Files (Nextcloud):** your picture at the top right, then *Accounts* ([NEXTCLOUD.md](NEXTCLOUD.md)).
- **Films (Jellyfin):** *Dashboard* → *Users* → **+**, with *administrator* off. For a child, open their user's *Parental control* and choose a *Maximum allowed parental rating*, and under *Access* leave out the libraries they should not see. With a Jellyfin login they can also sign in to Seerr and ask for films; what they ask for waits for you to approve it in Seerr (*Requests*). (Not tried in NekoServer's own tests yet.)

**Favourite shows keep coming.** Mark a show as a favourite in Jellyfin (the heart), and within the hour Sonarr follows it: the episodes that aired and that you don't have are downloaded, and each new episode when it airs. What Jellyfin shows you have is what counts, so nothing you have is downloaded again (also from a folder of yours that the download apps can't see). Specials are left out. Nothing is removed; a show that stops being a favourite stays followed (to stop it, open Sonarr on the server and switch the show's monitoring off). The missing episodes are asked for an hour after the show is added, once Sonarr has its list of episodes. A show asked for in Seerr is followed already; this is for shows from your own folders. Where Sonarr may save in the show's folder (the NekoServer library, or a folder of yours chosen for new downloads), the episodes land beside yours. A show in a folder of yours the apps may only read gets them in the library's TV folder, so Jellyfin shows them under *TV Shows*. What the last look did is in `reports/media/favourite-shows.json` on the apps drive. That includes a look that failed, with the reason. A look that ran while a backup or the monthly check had the apps stopped is skipped quietly, and the file keeps the last result. The system log has it too (`journalctl -u nekoserver-favourite-shows`). The dashboard lists this task on **Server health**, under **Startup services**. Every setup run and upgrade sets the task up again, so it always runs the release that is installed. It needs Jellyfin and Sonarr (**Also find and download new ones**).

**Streamyfin, the phone app for watching.** Setup names [Streamyfin](https://github.com/streamyfin/streamyfin) (a free, open app for iPhone and Android, made by a community developer) for films and shows: it plays what Jellyfin has with the same address and login, and its search has **Discover**, which finds films and shows you don't have and asks Seerr for them. For that the app must know where Seerr is, so setup also installs Streamyfin's plugin in Jellyfin ([github.com/streamyfin/jellyfin-plugin-streamyfin](https://github.com/streamyfin/jellyfin-plugin-streamyfin)) and gives it Seerr's private address, which every phone then gets by itself when it signs in; nothing else of the plugin's settings is changed. The phone step of setup has a QR code for the app in the App Store and one for Google Play. Jellyfin's own phone app still works with the same address and login. To leave the plugin out, set `"streamyfin": false` under `"onboarding"`.

**Stream what you don't have, in Jellyfin.** Jellyfin's search also finds films and shows the server doesn't have, in every Jellyfin app (the TV apps too). Press play and it starts in 10 to 60 seconds, while the rest comes in; nothing has to be downloaded first. It is the P2P Stream plugin (made by a community developer, [github.com/rejectedwaffle/jellyfin-plugin-p2pstream](https://github.com/rejectedwaffle/jellyfin-plugin-p2pstream)), which has a torrent engine of its own. Setup installs it and gives it every download source Prowlarr has, Torrentio among them, so it finds what to play the way Sonarr and Radarr do (no debrid account is needed). What you find appears in two libraries, **Streaming films** and **Streaming shows**. NekoServer watches the two folders behind them, and looks again every 10 minutes for new episodes of a show it has already (a new episode inside a season folder is not seen by the watch): when something found in a search is not in Jellyfin a few seconds later, or has no poster yet, it asks Jellyfin to scan that library (at most every 20 seconds), so new films, and shows with all their seasons and episodes, appear with their posters. What is playing waits in `library/streaming` on the films' drive, at most 30 GB, and is gone once nobody watches it: to keep a film, ask for it in Seerr as before. It needs a free **TMDB API key** to look titles up (make an account at themoviedb.org, then *Settings* → *API*): setup asks for it once, in the terminal or the setup window, and Jellyfin keeps it in the plugin's settings. When the server has none (after an upgrade, which asks nothing), the dashboard's **Alerts** page says so, and the key is pasted on **Apps**, in the card **Streaming in Jellyfin needs a TMDB key** (the short API Key or the long API Read Access Token both work). A key pasted while Jellyfin is busy is saved and tried again, and the card says why Jellyfin has not taken it yet. Good to know: the torrents go out from your home connection, as qBittorrent's do without the download VPN; **Downloads through a VPN** does not cover them (the plugin's own settings page, *Network*, can send them through a VPN of its own), and it needs Jellyfin 12.4 or later. To leave it out, set `"streaming": false` under `"onboarding"`.

**Downloads through a VPN (optional).** Switched on (setup's first page, under **More options**, or the **Downloads through a VPN** card on the dashboard's **Apps** page), everything qBittorrent downloads, and Prowlarr's searches, go through your VPN provider instead of your home address, with any provider's WireGuard (`.conf`) or OpenVPN (`.ovpn`) file. If the VPN goes down, qBittorrent stops too (a kill switch); the card and the **Alerts** page say so. Your other apps are not changed. You need a plan that allows torrents: free plans usually forbid them. Streaming in Jellyfin (above) does not use it. [DOWNLOAD-VPN.md](DOWNLOAD-VPN.md) explains it all.

**Firefox on the server is signed in to the apps.** On a server with a desktop, setup signs the server's Firefox in to each app with the login it saved: it opens Firefox without a window, types the login into the app's own sign-in page at the address the shortcut opens (`http://127.0.0.1:<port>/`), and checks that the app answers as signed in. The shortcuts on the desktop open the apps in Firefox. What it did is in `reports/browser-signin.json` on the apps drive (no password is in it). Firefox must be closed while this is done, but during setup it is open, because the setup window is in it. Setup then says so and leaves a small task that does it by itself. A message on the desktop asks you (once a day at most) to close Firefox for a minute. The task notices within seconds that Firefox is closed and signs in. A second message then says you can open Firefox again. It also does this when the server next starts, if Firefox is not open yet. The task removes itself once every app is signed in (`nekoserver-browser-signin.timer`). Another browser is not signed in: there an app asks for its login once. Phones and TVs are not signed in either: you sign in there yourself (**Show login** on the finishing page gives you the login). An app may ask again in Firefox too once its own sign-in ends: qBittorrent, for one, ends a sign-in nobody used for an hour. The finishing page says, for each app, whether Firefox was seen signed in during this run or only by an earlier one.

**Search and request in Jellyfin.** Jellyfin's search also finds films and shows you don't have: they appear below your own results (from Seerr), with a button to ask for them, and Seerr has them downloaded; they arrive in Jellyfin when they are done. It works in Jellyfin in a browser and in the official Jellyfin apps on Android and iPhone, not in the TV apps (Android TV and the others): there you watch, and ask from your phone. Each Jellyfin user is added to Seerr the first time they search, so what they ask for is in their name; what someone other than you asks for waits for you to approve it in Seerr (*Requests*), unless you give them *Auto-Approve* there. A browser or phone app that opened Jellyfin before the plugin was installed would keep Jellyfin's old page (Jellyfin tells it the page has not changed), so setup gives the page a new date each time it runs and every device loads it afresh; if a device's search still finds nothing new, reload the page there once (Ctrl+F5, or close the app and open it again). It is the Jellyfin Enhanced plugin (made by a community developer, [github.com/n00bcodr/Jellyfin-Enhanced](https://github.com/n00bcodr/Jellyfin-Enhanced)): setup adds its repository to Jellyfin, installs it, restarts Jellyfin once for it and connects it to Seerr, when Jellyfin and Seerr are both set up. Jellyfin keeps it up to date with its other plugins, straight from the developer's repository: those updates do not wait the settle days (see [SECURITY.md](../SECURITY.md#what-updates-trust)). When Jellyfin has no build of it for its version yet, setup says so (a line beginning *Searching in Jellyfin ... is not on yet*, with the reason) and nothing else waits: Seerr works as before, and setup tries again the next time it runs. To leave it out, set `"search_and_request_in_jellyfin": false` under `"onboarding"` (one installed before stays: remove it in Jellyfin, *Dashboard* → *Plugins*).

**Someone forgot their password.** You give them a new one with your login; nobody else's is changed, and NekoServer's own saved logins stay as they are. In Immich: *Administration* → *Users* → the person → **Reset password** (Immich shows the new one: tell it to them). In Jellyfin: *Dashboard* → *Users* → the person → *Password*. In Nextcloud: *Accounts* → the person's row → **Edit**, then type a new password. Your own login is shown by `account-setup.py show` ([ACCOUNT-SETUP.md](ACCOUNT-SETUP.md)).

**A phone was lost or stolen.** First, in the Tailscale admin console (*Machines*), open the phone's menu and choose **Remove**: away from your home it then reaches none of the server's addresses, the dashboard included. Then sign it out of the apps it had: in Immich, signed in with its owner's login, the picture at the top right, *Account Settings* → *Authorized devices*; in Nextcloud, the same way, *Personal settings* → *Security* → *Devices & sessions*; in Jellyfin, with your login, *Dashboard* → *Devices*. Change the passwords that were saved in its browser.

**Renaming the server.** Its name is part of the app addresses (`https://NAME.tailXXXX.ts.net`). Change it in the Tailscale admin console (*Machines* → this server's menu → *Edit machine name*), then run `sudo bash install.sh` again: it gives the apps and the dashboard their addresses under the new name and makes a new phone setup page. Open the new addresses on each phone and computer (the old ones stop working; setup asks you to check the phone again). The home addresses (`https://192.168.1.20:8442`) stay the same.

---

## Backups

What is copied, where, and when (times are in your `timezone`):

| What | Where it is backed up | When |
| --- | --- | --- |
| Photos and videos (Immich) | Media drive **and** USB backup drive | Sundays, unless you chose another day in setup |
| Immich albums, faces, settings (database) | Media drive **and** USB backup drive (newest 4 copies on it) | Sundays, unless you chose another day in setup |
| Nextcloud files | USB backup drive | Sundays, unless you chose another day in setup |
| App settings, with Nextcloud's settings and database | Media drive | Every night |
| The newest nightly app settings and the list of app passwords, encrypted | USB backup drive | Sundays, unless you chose another day in setup |
| Steam saves and settings, Samba settings, any extra folders you list | Media drive | Every night |
| All app settings, databases and app versions (the monthly snapshot) | Media drive | 1st of each month |
| The one app being updated, just before its update | Media drive | On the update night (Wednesdays), only when a new version is installed |
| Music, on servers with the music backup: off until you set `"backup_enabled": true` under `"music"`, unless your music is on an Extra drive or in a folder you chose to back up ([MUSIC.md](MUSIC.md#the-music-backup)) | Media drive | Every night |
| Photos and videos (Immich) and Nextcloud files, with **Backup cards** switched on | SD cards or USB sticks you store somewhere else | Every night one of your backup cards is plugged in |
| The folders you choose and what the apps need to come back, with **Family Nest** switched on | A family member's NekoServer in another house, encrypted, over Tailscale ([FAMILY-NEST.md](FAMILY-NEST.md)) | Every day at the time you choose |
| **Films and shows**, and music without the music backup | **Not backed up** | |
| **Folders you made yourself** on the media drive or another drive, outside your apps | **Not backed up**, unless you choose them for a Family Nest | |

Without a USB backup drive, backup cards or a Family Nest, **your Nextcloud files have no backup**, and your photos have one only on the media drive.

**Your own folders on a drive are not backed up.** A folder you made on the media drive yourself, or a file you put among the films, is lost with that drive. To have such files backed up, put them in Nextcloud (with a USB backup drive or backup cards) or choose their folder on the **Family Nest** page.

- **Photos, videos and Nextcloud files are only added to the weekly copies.** What is already there is not overwritten or deleted. If you edit a file, the new version is saved next to the old one with a date in its name.
- **Old snapshots are deleted automatically.** NekoServer keeps the newest 3 nightly backups (apps and settings; setup lets you choose 1 to 7), 4 weekly Immich database copies and 3 monthly snapshots. A database copy counts only while it still matches the checksum in its note, which changes when even one byte does. So a damaged copy, or one without its note, does not push out a good older one. You choose the nightly count on setup's backups page. To change the others, edit `my-config.json`: `keep_snapshots` under `maintenance` for the monthly snapshots (3), and `database_keep` under `photos` for the weekly Immich database copies on the media drive (4). The USB drive always holds the newest 4 database copies and 3 password lists.
- **On the 1st of each month**, at night, the server checks every backup copy, takes a snapshot of every app and tests that it can be restored. It updates nothing.
- **App updates come once a week**, on the update night (Wednesday unless you change `update_day`). A new version of an app first waits a week (`settle_days`); then that app alone is stopped, a snapshot of it is taken, and it is updated and checked. If the update fails, NekoServer puts the app back from its snapshot. New major versions are only shown on the dashboard until you choose them (see [Optional settings](#optional-settings) and [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md)).
- **Weekly copies only add what is new.** Photos already backed up are recognised without being read again, so a weekly run takes minutes, not hours, even for a big library. Any file rewritten or replaced since its copy is compared by content. Once a month, as the first step of the monthly check (before its snapshot), every copy is compared with its saved checksum (the **file check**).
- **An incomplete weekly copy is shown as one.** If some Nextcloud files could not be copied (open while copying, or names an exFAT USB drive cannot store, including two names that differ only in upper/lower case, such as `Documents` and `documents`, which exFAT treats as one), the dashboard shows the copy as **Incomplete** and lists them, and a phone alert says that it did not fully complete.

**Getting something back.** Run `sudo bash install.sh --recover`. A menu asks what you want back: photos, Nextcloud files, the list of app passwords, app settings, a whole monthly snapshot, or the files on a backup card. It lists the backups by date and copies what you chose into a **new** folder, so nothing you have now is overwritten. It checks first that there is enough free space, and it does not read the USB drive while the weekly USB copy is using it. At the end it tells you how to put things back. More detail: [RECOVERY.md](RECOVERY.md).

---

## Optional settings

Everything works without editing anything. If you want to change something, edit `my-config.json` (next to the installer) and run `sudo bash install.sh` again.

| Setting | What it does | Default |
| --- | --- | --- |
| `"timezone"` | Timezone for the night-time backups and updates, e.g. `"Europe/London"` | `"auto"`: the server's own timezone, as it was when setup last ran (change it later and the dashboard says so: run setup again) |
| `"user"` under `"tv"` | Which account is the TV user (below) | `"auto"`: you |
| `"big_picture"` under `"tv"` | Steam starts in Big Picture, its full-screen view for a TV and a controller, when the TV user logs in. Setup asks once, with Steam on your TV switched on. | asked once (off until answered) |
| `"search_and_request_in_jellyfin"` under `"onboarding"` | Jellyfin's search also finds films and shows you don't have, with a button to ask for them (above). | on, with Jellyfin and Seerr |
| `"streaming"` under `"onboarding"` | Jellyfin streams films and shows you don't have, through Prowlarr's download sources (above). | on, with Jellyfin |
| `"torrent_port"` under `"media"` | Lets other peers connect to qBittorrent for faster downloads. Set a port such as `51413`, then forward it on your router. The port is open on every address of the server (qBittorrent's torrent engine only, not its page). Left out while downloads go through a VPN. | off |
| `"download_vpn"` under `"media"` | qBittorrent's downloads and Prowlarr's searches go through your VPN provider, with a kill switch. Setup asks for the VPN file, which it stores apart from this file. The dashboard's switch wins over this setting. See [DOWNLOAD-VPN.md](DOWNLOAD-VPN.md). | `false` |
| `"keep_snapshots"` and `"database_keep"` | How many backups to keep: `keep_snapshots` under `app_backup` and `host_backup` (nightly: 1 to 7, chosen on setup's backups page; a count from before 0.50.0 stays until you choose) and under `maintenance` (monthly), `database_keep` under `photos` (weekly database copies on the media drive; the USB drive always holds 4) | 3 nightly, 4 weekly database copies, 3 monthly |
| `"immich_major_update"`, `"nextcloud_major_update"` under `"maintenance"` | Approve a new major version of Immich or Nextcloud here; an update night installs it once it has waited long enough. You can choose Immich 4 on the **Updates** page instead. See [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md#major-version-updates). | empty (not installed) |
| `"settle_days"` under `"maintenance"` | How many days a new app version waits before an update night installs it (1 to 30). See [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md#weekly-app-updates). | `7` |
| `"update_day"` under `"maintenance"` | The night of the week app updates are installed: `Mon` to `Sun`. | `"Wed"` |
| `"daily"`, `"weekly_day"`, `"weekly"` and `"monthly"` under `"backup_times"` | When the backups run, as setup asked at the drives step: the nightly backups (the music copy 30 minutes before the daily time, the apps' snapshot at it, the server's own settings an hour after it), the weekly USB copy (with Immich's database copy 45 minutes before it) and the monthly check (at night, before `night_end_hour`). Times as `HH:MM` on the server's clock. A time the clocks skip when they go forward (02:00 to 02:59 in most of Europe and the US, 01:00 to 01:59 in London) would make that night's backup wait for its next run: setup says so and offers another time, and Enter keeps yours. Run `sudo bash install.sh` again and say yes to asking the optional questions again to change them. A server set up before 0.48.0 keeps the times its settings had until setup asks. | asked at setup: `04:15`, `Sun` `03:00`, `02:30` |
| `"nekoserver_channel"` under `"maintenance"` | Which NekoServer releases the Updates page offers: `"stable"` (stable only) or `"beta"` (stable and beta). **Join the beta** on the Updates page's **NekoServer upgrade** tab changes it, and that choice wins over this setting. See [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md#upgrading-nekoserver-itself). | `"stable"` |
| `"nekoserver_auto_upgrade"` under `"maintenance"` | Whether the weekly update night upgrades NekoServer itself to a new release once it has waited the settle days (`settle_days`), as app updates do. `false`: only **Upgrade NekoServer** on the dashboard does. See [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md#upgrading-nekoserver-itself). | `true` |
| `"wanted"` under `"tv"`, `"notifications"` or `"heartbeat"` | Your answer to the optional extras (Steam on your TV, phone alerts, outage warnings). Change `false` to `true` to set one up later. | asked once |
| `"data_mount"`, `"media_mount"`, `"external_backup_mount"` | The folders where the apps drive, the media drive and the USB backup drive open (are mounted). Anywhere under `/srv` or `/mnt`. Not under `/home`, `/root` or `/run/user`, which NekoServer's services can't see. | `/srv/nekoserver`, `/mnt/nekoserver-media`, `/mnt/nekoserver-photos` |
| `"enabled"` under `"nextcloud"` | Set to `false` if you don't want Nextcloud | on |
| `"lan_ports"` under `"gateway"` | The home addresses' ports, written by setup only when the usual port (8442-8447) was taken by another program. Delete an entry to go back to the usual port once that program is gone. | none |
| `"owners"` under `"dashboard"` | Other people in your Tailscale network who may see the dashboard, by their Tailscale login, such as `["sam@example.com"]`. The dashboard's Settings change it too, without running setup. See [DASHBOARD.md](DASHBOARD.md#who-can-see-the-dashboard). | none: only you |
| `"samba_user"` under `"networking"` | Whose login opens the shared folders from other computers. `"auto"` is the person who ran `sudo bash install.sh` the first time; later runs keep that account, whoever runs them. Put a username here to choose another. | `"auto"` |
| `"services"` under `"gateway"` | Which apps get a private address at home and through Tailscale. Left as shipped, the list follows the apps you set up; a list you edit is used as it is. | all the apps |

### Who is the TV user?

The **TV user** is the account you log into on the server itself: the one whose desktop shows on a TV connected to it. NekoServer puts its shortcuts on that account's desktop (see "Desktop shortcuts" below). Nothing starts by itself when it logs in, except Steam in Big Picture when you said yes to it (`"big_picture"` under `"tv"`). Left as `"auto"`, it is the person who ran `sudo bash install.sh` the first time, and later runs keep that account; put a username under `"user"` in `"tv"` to choose another.

### Desktop shortcuts

At the end of setup, the server's desktop (and its app menu) gets a shortcut for:

- the **NekoServer Dashboard**, in Firefox when it is installed (the browser setup signs in to the apps), otherwise in its own window;
- the **web browser**;
- **Steam**, if it is installed (with Steam on your TV, also **Steam Big Picture** and **YouTube**);
- **each app** that was set up: Jellyfin, Immich, Seerr, Navidrome, Nextcloud and the others. Each opens in your browser.

A shortcut you changed or made yourself with the same name is not replaced. To leave the desktop alone (the app menu still gets them), set `"desktop_shortcuts": false` under `"tv"`. On GNOME (Ubuntu's desktop), desktop icons need the desktop-icons extension; Ubuntu has it already.

`"auto"` means "the user who ran `sudo`", which is you. Only change it if a **different** account on the server should be the TV account; then type that account's username, e.g. `"user": "livingroom"`.

### Other ways to run setup

`sudo bash install.sh` with nothing after it is all most people ever need. The other options are for repairs and checks; the guides name them where they are needed. `bash install.sh --help` lists them too.

| Command | What it does |
| --- | --- |
| `sudo bash install.sh` | The guided setup of everything (the same as `--wizard`). |
| `sudo bash install.sh --readiness` | Only looks: says whether this computer is ready for NekoServer, and what setup would change. Nothing is changed. |
| `sudo bash install.sh --recover` | The recovery menu: get things back from your backups ([Backups](#backups)). |
| `sudo bash install.sh --finish-update` | Finishes an app update or monthly check that an earlier release left unfinished. Setup says so when it is needed. |
| `sudo bash install.sh --report` | Makes a report for the person who helps you, for when the dashboard does not open. It shows the whole report and saves it in the folder you are in. It leaves out passwords, addresses, names and file names; read it before you send it. |
| `bash install.sh --check` | Only looks: checks that your settings file is valid and lists the steps. Nothing is changed, and no password is needed. |
| `bash install.sh --dry-run` | Only looks: shows what a run would do. Nothing is changed. |
| `sudo bash install.sh --module NAME --apply` | Runs one step (a module, such as `dashboard` or `notifications`) and the steps it needs. |
| `sudo bash install.sh --profile NAME --apply` | Runs a named set of steps (a profile, such as `remote_access` for Tailscale and the phone). |
| `sudo bash install.sh --all --apply` | Runs every step switched on in the settings, without setup's questions. |
| `sudo bash install.sh --retry-failed --apply` | Runs again only the steps that failed or waited last time, and the steps they need. |

`--apply` is what lets a run change anything: without it, `--module`, `--profile`, `--all` and `--retry-failed` only show what they would do. Add `--config FILE` to use a settings file other than `my-config.json` in this folder. `--state-dir FOLDER` moves the folder where setup notes which steps are done. It is for tests and you will rarely need it.

---

## Uninstalling

The uninstaller removes NekoServer from the server: what you choose, after two confirmations. It never formats a drive.

1. Open a terminal (**Ctrl+Alt+T**, or search the apps menu for **Terminal**) and go to the folder you installed from ([which one is it?](#your-nekoserver-folder)):

   ```bash
   cd NekoServer-All/nekoserver
   ```

2. **Look first** (optional, changes nothing, no password needed): `bash uninstall.sh --dry-run` shows what each choice would remove, with sizes.
3. **Start it:** `sudo bash uninstall.sh`, then type your login password. On a server with a desktop the setup window opens with the same questions; the terminal works too.
4. **Choose what goes.** A numbered checklist appears; `[x]` means it will be removed. Type a number and press Enter to switch that line on or off (several at once work too: `3 4`), `all` to take everything, or just press Enter when the list is the way you want it. Only NekoServer itself and the app containers are switched on to begin with: your photos, films, music, Nextcloud files and backups stay unless you switch them on.
5. **Check the plan.** It lists every folder that would go, with its size, and what stays. Type `yes` to go on (anything else stops, with nothing changed).
6. **Type the phrase** it shows, exactly, for example `remove NekoServer and delete my photos, backups`. Then it removes what you chose and says what it did. **Nothing it removed can be brought back.**

What each choice means:

- **NekoServer itself always goes:** its services and timers, programs, settings, the Samba shares and account it made, the Samba storage guard (and Docker's, when its data goes too: see below), the pages it served on your tailnet, its group, the desktop shortcuts.
- **Everything else is a checklist** you switch on or off:
  - the apps' containers and networks;
  - the apps' data on the apps drive (databases, settings, passwords, downloads, NekoServer's own files; Docker's data-root setting is put back);
  - your photos and videos;
  - your films, shows and music;
  - your Nextcloud files;
  - the backups on the media drive and the USB backup drive;
  - how the drives open at start (the lines NekoServer wrote in `/etc/fstab`, and the empty folders the drives opened at);
  - the old copies that moves on the dashboard's Drives page left (`nekoserver-old-...`). They stay unless you choose them.
- **Extra drives** (added on the Drives page, under `/mnt/nekoserver-drives`) are named in the plan, each with what of NekoServer's is on it and its size. Each choice deletes your files where they really are, on whichever drive, and the plan says which. The choice "How the drives open at start" also removes every Extra drive's `/etc/fstab` line and the folder it opens at. No drive is ever formatted or wiped, and a folder of your own on an Extra drive stays. So does a folder the Media folders page made there for your films or music (`<drive>/media/<kind>`). The plan names it under its drive, and it stays whatever you choose.
- **Keeping your photos (or Nextcloud files) to install again later?** Keep the apps' data too: Immich's and Nextcloud's databases are in it. Without them, Immich or Nextcloud installed again starts empty and does not show the files you left (they stay on the drive). The plan says so when you choose that.
- **Then the plan**, every path with its size, and the first confirmation (`yes`). **Then the phrase** that names what goes, typed exactly, such as `remove NekoServer and delete my photos, backups`. Nothing listed can be brought back afterwards.
- **What stays:** the drives and whatever you kept on them, this folder (delete it yourself), and the packages NekoServer installed (Docker, Tailscale, Rust, Samba and Caddy if you shared folders or used the home gateway, OpenRGB, Steam if the TV step added it): remove any you do not want with your package manager (the package repositories NekoServer added for Docker and Tailscale stay with them). Samba's own example `smb.conf`, which setup set aside, is put back. If setup stopped half way through installing packages, the uninstaller finishes that first, as setup would. When that is not possible, it takes away the protection setup put in place, so no service stays unable to start (the masks on the new services and NekoServer's `/usr/sbin/policy-rc.d`). The server stays signed in to Tailscale. Setup's own notes on the system drive (`/root/.local/state/nekoserver`) are removed. `/etc/fstab.nekoserver.bak` stays: it is your fstab from before NekoServer. Delete it yourself once you no longer need it.
- **Samba is left as it was before NekoServer.** If NekoServer switched Samba on, it is switched off again (so the example `smb.conf` that comes back is not used). If Samba was already on before NekoServer, or your own `smb.conf` uses it, it stays on. The plan says which.

Good to know:

- **It does not start** while an app update or the monthly check is running or did not finish, or while setup is running: it says what to do and removes nothing.
- **If a service or a container won't stop**, the uninstaller stops before it deletes anything, and switches NekoServer's services and timers back on as they were. Fix what it names and run it again. If you stop the uninstaller yourself later (Ctrl+C), what it already removed is gone: run it again to remove the rest.
- **Docker's start guard stays** while Docker keeps its data on the apps drive (you kept the apps drive's data and how the drives open at start). So Docker never starts an empty store on the system drive while the apps drive is not connected. The guard goes when you remove the apps drive's data or how the drives open at start.
- **`/etc/fstab`** is replaced in one step, and a copy of the file as it was stays beside it (`fstab.before-nekoserver-uninstall-<date-time>`). The same goes for Docker's `daemon.json`. A drive that is still in use is not closed. It then says `could not unmount (busy): sudo umount …`.
- **It names what it could not do.** A file it could not delete is named, with the reason (`could not delete …: Device or resource busy`). So is a command that did not work, with the command to run yourself. At the end it lists everything it could not remove or switch off, and then it says "Removal incomplete." instead of "Removal complete."
- **A drive that was not connected keeps its files.** If you chose to delete something on it, the plan says that its files stay. The end then says "NekoServer is removed from this server, but not everything you chose was deleted.", names the drive (the media drive, the USB backup drive, an Extra drive) and says what to do. If you kept how the drives open at start, you can connect the drive, restart the server and run `sudo bash uninstall.sh` again in the same folder. Otherwise erase the drive with the disk tool of your Linux (GNOME Disks, for example) before you give it away. That deletes everything on it, so first copy what you want to keep.
- **What the recovery menu restored stays.** The end names the folders: `/root/nekoserver-passwords-<date-time>` (a list of your app passwords) and `restored` on the media drive (files restored from a backup). Delete them when you no longer need them.
- **Which settings it used** is the first line it shows (`Settings: …`). It uses `my-config.json` in this folder. Run from a fresh download (no `my-config.json`), it reads the drives setup noted in `/etc/nekoserver-os/drives.json` or `/etc/nekoserver-backups/storage.json` (the newer one): the folders the drives open at, and the drives' IDs. The USB backup drive is not in those files, so nothing on it is removed then. With neither file, nothing on the drives is removed.

`bash uninstall.sh --dry-run` only shows what each choice would remove.

## Words you might see

| Word | Meaning |
| --- | --- |
| **Tailscale** | A free app that lets your devices reach your server from anywhere, privately. |
| **SSD, HDD** | Two kinds of drive: an SSD is fast, an HDD (a hard disk) is slower and usually bigger. These guides and the dashboard say "the apps drive" for the drive you chose for the apps, and "the media drive" for the one for the media and the backups, whatever kind they are. In settings and commands they are still `data_ssd` and `media_hdd`. |
| **Mount** | Opening a drive at a folder, so its files show up there (`/srv/nekoserver` for the apps drive). Setup does it for the drives you chose. You see the word in commands such as `mount` and `umount`. |
| **UUID** | The ID a drive's filesystem carries. NekoServer remembers each drive by it, because Linux's short names (`sda1`) can change at a restart. You never have to type it. |
| **Snapshot** | A copy of an app's settings and databases as they were at one moment, saved with its date, so you can bring them back as they were then. |
| **Checksum** | A number worked out from everything in a file, which changes when even one byte does. A backup copy whose checksum no longer matches is damaged. Comparing them is the **file check**. |
| **NAS** | A storage box on your home network that shares its drives with your computers. |
| **Docker, container** | Docker is the program that runs the apps; each app runs in a "container", a closed box of its own with everything it needs. |
| **Samba** | The program behind the shared folders other computers at home can open. |
| **Module** | One part of setup (for example `photos` or `dashboard`). |
| **NEEDS SETUP** | A step needs something from you. The message says what. Do it and run `sudo bash install.sh` again. |
| **BLOCKED** | A step waits for another step that has not succeeded yet. |
| **Gateway** | The secure front door other devices use to reach your apps. |
| **Profile** | (Advanced) a named set of steps. The guided setup runs `full`. |

---

## More guides

| Topic | File |
| --- | --- |
| What is tested, experimental or not supported | [SUPPORT.md](SUPPORT.md) |
| Drive layout and backup details | [STORAGE.md](STORAGE.md) |
| Backup cards (SD cards and USB sticks kept elsewhere) | [BACKUP-CARDS.md](BACKUP-CARDS.md) |
| Family Nest (backups at a family member's server) | [FAMILY-NEST.md](FAMILY-NEST.md) |
| App accounts and passwords | [ACCOUNT-SETUP.md](ACCOUNT-SETUP.md) |
| Each guided step | [GUIDED-SETUP.md](GUIDED-SETUP.md) |
| Home and remote access, certificates | [GATEWAY.md](GATEWAY.md) |
| Steam on your TV (Steam, controllers) | [TV-SETUP.md](TV-SETUP.md) |
| Music | [MUSIC.md](MUSIC.md) |
| Downloads through a VPN (optional) | [DOWNLOAD-VPN.md](DOWNLOAD-VPN.md) |
| The AI assistant (optional) | [ASSISTANT.md](ASSISTANT.md) |
| App updates and the monthly check | [MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md) |
| Hardware video (graphics chip) | [HARDWARE-VIDEO.md](HARDWARE-VIDEO.md) |
| Restoring from backup | [RECOVERY.md](RECOVERY.md) |
| Phone alerts | [NOTIFICATIONS.md](NOTIFICATIONS.md) |
| The dashboard | [DASHBOARD.md](DASHBOARD.md) |
| Nextcloud | [NEXTCLOUD.md](NEXTCLOUD.md) |
| Outage warnings from an outside service | [HEARTBEAT.md](HEARTBEAT.md) |
| Sleep, logs and memory settings | [SERVER-OS.md](SERVER-OS.md) |
| Checking the installation | [ACCEPTANCE.md](ACCEPTANCE.md) |

---

## Status

Every change is tested automatically (Python and Rust tests, and checks of every app's configuration), but those tests simulate the hardware. Before trusting it with your only copy of anything, try a full round on your own server: play a video, upload a photo from your phone, and restore a file from backup.

How each release is tested (the fixed user journeys, the safety rules, the release gate report): [TESTING.md](TESTING.md); what the last gate proved: [tests/COVERAGE-MAP.md](tests/COVERAGE-MAP.md).
