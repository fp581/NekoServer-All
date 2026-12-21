# NekoServer

[![CI](https://github.com/fp581/NekoServer-All/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fp581/NekoServer-All/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/fp581/NekoServer-All?label=release)](https://github.com/fp581/NekoServer-All/releases/latest)
[![Licence: GPL-3.0](https://img.shields.io/badge/licence-GPL--3.0-blue)](LICENSE)

**Turn a Linux PC into a private home server** for your photos, films, music and files. One guided setup installs the apps you choose, makes their accounts, connects them to each other, sets up the backups and gives you one dashboard for all of it. Your server stays yours: nothing is opened to the internet, and you reach it from your own devices only.

<p align="center">
  <img src="docs/media/nekoserver-overview.webp" alt="NekoServer: movies and shows, requests and downloads, music, phone photo backup, private files, a live hardware dashboard, backups and recovery, and private remote access." width="760">
</p>

## Features

| | |
| --- | --- |
| 📷 **Photos** | [Immich](https://immich.app): browse your photos and back them up from your phone |
| 🎬 **Films and shows** | [Jellyfin](https://jellyfin.org), with optional requests and downloads (Seerr, Sonarr, Radarr, Prowlarr, qBittorrent) and automatic subtitles (Bazarr) |
| 🎵 **Music** | [Navidrome](https://www.navidrome.org), with optional downloads (Lidarr) |
| ☁️ **Files** | [Nextcloud](https://nextcloud.com): your files on all your devices |
| 🛡️ **Backups** | Every night, every week and every month, each one checked, with a monthly restore test |
| 🔄 **Updates** | App updates that wait a week, take a snapshot first, and undo themselves if they fail; your Linux's own updates too (security fixes weekly, the rest monthly) |
| 🪺 **Family Nest** | Your folders backed up every night to the NekoServer of someone you trust, in another house, encrypted before they leave, with what the apps need to come back; a Recovery Kit brings those folders and the apps' data back onto a new server |
| 👪 **Sharing with family** | Films, shows and music shared with family members, each seeing only what you choose, with their own logins and requests you approve |
| 📊 **Dashboard** | Apps, drives, backups, updates and hardware on one page, on the server and your phone |
| 📱 **Remote access** | A private address for each app through [Tailscale](https://tailscale.com), on your own devices only |

Optional extras: Steam on your TV, alerts on your phone, a warning when your server stops, a local AI assistant (Ask Neko), backup cards (SD cards or USB sticks you store somewhere else), and network storage (NAS). Switch on any combination. You can also choose none of the apps.

## Requirements

- **A 64-bit Intel or AMD PC** (x86_64). ARM boards such as the Raspberry Pi are not supported.
- **Linux**, one of: Debian 12+, Ubuntu 24.04+ (and Linux Mint and others built on them), Arch Linux, Fedora 42+, RHEL 10+ (and Rocky Linux, AlmaLinux, CentOS Stream 10), openSUSE Leap 16+ or Tumbleweed; SELinux can stay switched on. 2.0 has been installed and run for real on Ubuntu, Debian, Fedora and CachyOS; on openSUSE and RHEL it is written and unit-tested but not yet run end to end. [SUPPORT.md](nekoserver/SUPPORT.md) says what is tested on each.
- **Memory**: 8 GB or more.
- **Storage**: one drive is enough, already formatted. The system drive (the drive Linux runs from) also works if it has about 70 GB free. More drives let you keep the apps, the media and the backups apart. NekoServer never formats a drive.

Try it on a spare PC or a virtual machine first.

## Quick start

```bash
git clone https://github.com/fp581/NekoServer-All.git
cd NekoServer-All/nekoserver
sudo bash install.sh
```

Setup first installs the programs it needs. Then it asks what you want and shows you a review. It sets up the apps you chose once you say yes. On a PC with a desktop, you can answer in the setup window in your browser or in the terminal. On a server without a screen, use the terminal. Allow about an hour.

New to the terminal, or `sudo` or `git` not working? **[The install manual](nekoserver/README.md#install)** walks through every step, and **[the setup guide](nekoserver/GUIDED-SETUP.md)** explains every page of setup.

## Documentation

| Guide | What it covers |
| --- | --- |
| [Setup guide](nekoserver/GUIDED-SETUP.md) | Every page of setup, and what each answer does |
| [Dashboard](nekoserver/DASHBOARD.md) | The dashboard's pages, the PIN and Ask Neko |
| [App backups](nekoserver/APP-BACKUPS.md) · [System backups](nekoserver/HOST-BACKUPS.md) | What is backed up, when, and how many copies are kept |
| [Monthly check and updates](nekoserver/MONTHLY-MAINTENANCE.md) | The monthly check, app updates and NekoServer upgrades |
| [Recovery](nekoserver/RECOVERY.md) | Getting files back, and rebuilding after a lost drive |
| [Storage](nekoserver/STORAGE.md) | Drives, network storage (NAS) and moving data |
| [Remote access](nekoserver/GATEWAY.md) | The private app addresses, at home and away |
| [Family Nest](nekoserver/FAMILY-NEST.md) | Backups to family, sharing your library, and getting files back |
| [Support](nekoserver/SUPPORT.md) | What is tested, experimental or not supported |
| [Wiki](https://github.com/fp581/NekoServer-All/wiki) | The install walkthrough, themes, backup cards, and the [architecture](https://github.com/fp581/NekoServer-All/wiki/Architecture) for developers |

## Updating

On the dashboard, open **Updates** → **NekoServer** and press **Upgrade NekoServer** when a new release is there. NekoServer checks the new release first. If setup or its checks fail, it tries to go back to the release you had. The **System** tab lists the updates waiting for Linux itself. NekoServer installs those on its update nights: security fixes weekly, the rest monthly.

**Release channels:** stable releases are named `vX.Y.Z`. Betas (`vX.Y.Z-beta.N`) and release candidates (`vX.Y.Z-rc.N`) are test releases. Your server gets them only after you press **Join the beta** on the Updates page.

To remove NekoServer, first look at the choices with `bash uninstall.sh --dry-run` in the installer folder. If you want to go on, run `sudo bash uninstall.sh`. It asks you twice before it removes what you chose. Your own files and backups stay unless you choose them. [Uninstall instructions](nekoserver/README.md#uninstalling)

## Promises

- **Never formats a drive**, and never deletes your files. It uses the drives you prepare and leaves what is on them in place.
- **Never opens your server to the internet.** No port forwarding, no public address.
- **Never writes onto the wrong drive.** If a drive is not connected, the apps that need it stay stopped.
- **Never says something passed that was not checked.**

## How it is made and checked

NekoServer is written with an AI coding assistant (Anthropic's Claude), directed by its owner, who decides what it does and what is released. That is worth knowing before you trust a server to it, so here is what stands between the code and your files:

- **Every release is run with the real apps before it is published.** GitHub's machines install it from nothing, upgrade to it from three older versions, set up the real apps, make a backup and restore it.
- **Release 2.0 was also run on test machines** through power cuts, failed updates, unplugged drives and two households backing up to each other.
- **Its security was reviewed by the project itself**, not by an outside firm: the way an attacker would look at it, with scanners on the code, its libraries and its history every week. [THREAT-MODEL.md](THREAT-MODEL.md) says what that found, what it protects and where its protection stops.
- **It is young.** It has been tested hard by its makers and used by few people so far. Keep a second copy of anything you cannot lose, as you would with any server.

## Contributing

Bug reports and ideas are welcome as [issues](https://github.com/fp581/NekoServer-All/issues). [CONTRIBUTING.md](CONTRIBUTING.md) explains how to build and test, and [SECURITY.md](SECURITY.md) how to report a security problem privately. What changed in each release is in the [changelog](CHANGELOG.md).

## Licence

NekoServer is free software under the [GNU General Public License, version 3](LICENSE). Copyright © 2026 fp581 and NekoServer's contributors. Components from other projects keep their own licences: see [THIRD-PARTY-NOTICES.md](nekoserver/runtime/THIRD-PARTY-NOTICES.md) and the [font licence](nekoserver/dashboard/ATKINSON-LICENSE.txt).
