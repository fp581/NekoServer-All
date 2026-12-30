# NekoServer

[![CI](https://github.com/fp581/NekoServer-All/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fp581/NekoServer-All/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/fp581/NekoServer-All?label=release)](https://github.com/fp581/NekoServer-All/releases/latest)
[![Licence: GPL-3.0](https://img.shields.io/badge/licence-GPL--3.0-blue)](LICENSE)

**Turn a Linux PC into a private home server** for your photos, films, music and files. One guided setup installs the apps you choose, makes their accounts, connects them to each other, sets up the backups and gives you one dashboard for all of it. Nothing is opened to the internet: you reach the server from your own devices only.

<p align="center">
  <img src="docs/media/nekoserver-overview.webp" alt="NekoServer: films and shows, requests and downloads, music, phone photo backup, private files, a live hardware dashboard, backups and recovery, and private remote access." width="760">
</p>

## Features

| | |
| --- | --- |
| 📷 **Photos** | [Immich](https://immich.app): browse your photos and back them up from your phone |
| 🎬 **Films and shows** | [Jellyfin](https://jellyfin.org), with optional requests and downloads (Seerr, Sonarr, Radarr, Prowlarr, qBittorrent) and automatic subtitles (Bazarr) |
| 🎵 **Music** | [Navidrome](https://www.navidrome.org), with optional downloads (Lidarr) |
| ☁️ **Files** | [Nextcloud](https://nextcloud.com): your files on all your devices |
| 🛡️ **Backups** | App settings every night and photos every week, onto your media drive; with a USB backup drive, your photos, files and app settings every week onto that too. A monthly check compares every copy and tests a restore. The dashboard's Restore page gets things back by date, into a new folder. Films and shows are not backed up, and music only when you switch that on |
| 🔄 **Updates** | App updates that wait a week, take a snapshot first, and are undone if they fail; your Linux's own updates too (security fixes weekly, the rest monthly) |
| 🪺 **Family Nest** | Your folders backed up every night to the NekoServer of someone you trust, in another house, encrypted before they leave, with what the apps need to come back; a Recovery Kit brings them back onto a new server |
| 👪 **Sharing with family** | Films, shows and music shared with family members, each seeing only what you choose, with their own logins and requests you approve |
| 📊 **Dashboard** | Apps, drives, backups, updates and hardware in one place, on the server and your phone. Add an app you left out, or remove one and keep its data |
| 📱 **Remote access** | A private address for each everyday app through [Tailscale](https://tailscale.com), on your own devices only |

Optional extras: Steam on your TV, phone alerts, outage warnings when your server stops, downloads through a VPN, a local AI assistant (Ask Neko), backup cards (SD cards or USB sticks you store somewhere else), and network storage (NAS). Switch on any combination. You can also choose none of the apps.

## Requirements

- **A 64-bit Intel or AMD PC** (x86_64). ARM boards such as the Raspberry Pi are not supported.
- **Linux**, one of: Debian 12+, Ubuntu 24.04+ (and Linux Mint and others built on them), Arch Linux, Fedora 42+, RHEL 10+ (and Rocky Linux, AlmaLinux, CentOS Stream 10), openSUSE Leap 16+ or Tumbleweed; SELinux can stay switched on. 2.0 has been installed and run for real on Ubuntu, Debian, Fedora and CachyOS; on openSUSE and RHEL it is written and unit-tested but not yet run end to end. [SUPPORT.md](nekoserver/SUPPORT.md) says what is tested on each.
- **Memory**: 8 GB or more.
- **Storage**: one drive is enough, new and empty or already formatted. The system drive (the drive Linux runs from) also works if it has about 70 GB free. More drives let you keep the apps, the media and the backups apart. Setup never formats a drive that has anything on it. It prepares a new, empty drive only when you choose it.

Try it on a spare computer or a virtual machine first.

## Quick start

1. Download **[nekoserver-install.sh](https://github.com/fp581/NekoServer-All/releases/latest/download/nekoserver-install.sh)**, the install file of the newest stable release.
2. Open a terminal in the folder you saved it in and run:

```bash
bash nekoserver-install.sh
```

Or do both with one command:

```bash
curl -fLo nekoserver-install.sh https://github.com/fp581/NekoServer-All/releases/latest/download/nekoserver-install.sh && bash nekoserver-install.sh
```

If your Linux has no `curl` (Ubuntu Desktop, for example), put `wget -O` in place of `curl -fLo`.

The file asks for your password, downloads the files of its own release, checks that they are exactly the ones the project released, and starts setup. You can read it before you run it, and [check where it came from](nekoserver/README.md#check-the-install-file-first).

If you prefer git:

```bash
git clone https://github.com/fp581/NekoServer-All.git
cd NekoServer-All/nekoserver
sudo bash install.sh
```

Setup first checks whether the computer is ready, and changes nothing until you say yes to what it found. Then it installs the tools it needs, asks what you want and shows you a review. It installs the apps you chose once you say yes. On a computer with a desktop, you can answer in the setup window in your browser or in the terminal. On a server without a screen, use the terminal. Allow about an hour.

To look first, without installing anything, run `sudo bash install.sh --readiness` in the folder made with `git clone`.

New to the terminal, or `sudo` or `git` not working? **[The install manual](nekoserver/README.md#install)** walks through every step, and **[the setup guide](nekoserver/GUIDED-SETUP.md)** explains every page of setup.

## Documentation

| Guide | What it covers |
| --- | --- |
| [Setup guide](nekoserver/GUIDED-SETUP.md) | Every page of setup, and what each answer does |
| [Dashboard](nekoserver/DASHBOARD.md) | The dashboard's pages, the PIN and Ask Neko |
| [App backups](nekoserver/APP-BACKUPS.md) · [Server settings backup](nekoserver/HOST-BACKUPS.md) | What is backed up, when, and how many copies are kept |
| [Monthly check and updates](nekoserver/MONTHLY-MAINTENANCE.md) | The monthly check, app updates and NekoServer upgrades |
| [Recovery](nekoserver/RECOVERY.md) | Getting files back, and rebuilding after a lost drive |
| [Storage](nekoserver/STORAGE.md) | Drives, network storage (NAS) and moving data |
| [Remote access](nekoserver/GATEWAY.md) | The private app addresses, at home and away |
| [Family Nest](nekoserver/FAMILY-NEST.md) | Backups to family, sharing your library, and getting files back |
| [Support](nekoserver/SUPPORT.md) | What is tested, experimental or not supported |
| [Wiki](https://github.com/fp581/NekoServer-All/wiki) | The install walkthrough, themes, backup cards, and the [architecture](https://github.com/fp581/NekoServer-All/wiki/Architecture) for developers |

## Updating

On the dashboard, open **Updates** → **NekoServer upgrade** and press **Upgrade NekoServer** when a new release is there. If its setup or the checks afterwards fail, NekoServer tries to go back to the release you had. The **Linux updates** tab lists the updates waiting for Linux itself. NekoServer installs those on its update nights: security fixes weekly, the rest monthly.

**Release channels:** stable releases are named `vX.Y.Z`. Betas (`vX.Y.Z-beta.N`) and release candidates (`vX.Y.Z-rc.N`) are test releases. Your server gets them only after you press **Join the beta** on the Updates page.

To remove NekoServer, first look at the choices with `bash uninstall.sh --dry-run` in the installer folder. If you want to go on, run `sudo bash uninstall.sh`. It asks you twice before it removes what you chose. Your own files and backups stay unless you choose them. [Uninstall instructions](nekoserver/README.md#uninstalling)

## Promises

- **No drive is erased unless you say so.** Setup never formats a drive that has anything on it. It prepares a new, empty drive only when you choose it. It leaves what is on your other drives in place. The dashboard erases a disk only when you press a button that says so, type the words it shows and enter your PIN.
- **Your server is not opened to the internet.** No port forwarding, no public address. (One exception is yours to switch on: a port for qBittorrent. [SECURITY.md](SECURITY.md) explains it.)
- **It checks that each drive is the right one.** If a drive is not connected, the apps that need it stay stopped, so nothing is written in its place.
- **It says "not tested yet"** when nobody has checked, instead of "passed".

## How it is made and checked

NekoServer is written with an AI coding assistant (Anthropic's Claude), directed by its owner, who decides what it does and what is released. That is worth knowing before you trust a server to it, so here is what stands between the code and your files:

- **Every release is run with the real apps before it is published.** GitHub's machines install it from nothing, upgrade to it from several older versions, set up the real apps, make a backup and restore it.
- **Release 2.0 was also run on test machines** through power cuts, failed updates, unplugged drives and two households backing up to each other.
- **Its security was reviewed by the project itself**, not by an outside firm: the way an attacker would look at it, with scanners on the code, its libraries and its history every week. [THREAT-MODEL.md](THREAT-MODEL.md) says what that found, what it protects and where its protection stops.
- **It is young.** It has been tested hard by its makers and used by few people so far. Keep a second copy of anything you cannot lose, as you would with any server.

## Contributing

Bug reports and ideas are welcome as [issues](https://github.com/fp581/NekoServer-All/issues). [CONTRIBUTING.md](CONTRIBUTING.md) explains how to build and test, and [SECURITY.md](SECURITY.md) how to report a security problem privately. What changed in each release is in the [changelog](CHANGELOG.md).

## Licence

NekoServer is free software under the [GNU General Public License, version 3](LICENSE). Copyright © 2026 fp581 and NekoServer's contributors. Components from other projects keep their own licences: see [THIRD-PARTY-NOTICES.md](nekoserver/runtime/THIRD-PARTY-NOTICES.md) and the [font licence](nekoserver/dashboard/ATKINSON-LICENSE.txt).
