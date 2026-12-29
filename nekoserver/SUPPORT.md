# What is supported

This page says how well each way of setting up NekoServer has been tested. The latest stable release is the one the [releases page](https://github.com/fp581/NekoServer-All/releases/latest) shows; 2.0 is being tested as release candidates (`v2.0.0-rc.N`), and this page is about 2.0. Even a **tested** setup hasn't run on many real servers yet. So try a full round on your own server (play a video, upload a photo, bring back a file) before you trust it.

Setup follows the same list. The check of the computer and its first page say how well your Linux is supported (from `linux-support.json`, which a test keeps the same as the Linux table below). It says so when you pick something experimental, and it refuses what this page calls not supported.

| Level | What it means for you |
|---|---|
| **Tested** | Covered by every release's automatic tests, and tested end to end on a test machine. |
| **Experimental** | Built with the same safety checks and covered by the automatic tests, but tested end to end less (or only in a test lab). Before it holds the only copy of anything, keep a backup elsewhere and test restoring from it. Then tell us what happens. |
| **Not supported** | Setup refuses it, with a message that says what to do instead. |

## Drives

| Setup | Level | Notes |
|---|---|---|
| Apps drive, media drive and USB backup drive connected to the server (inside it or by USB) | **Tested** | The layout NekoServer was made for. |
| The media drive or the backup drive on a NAS over **iSCSI** | **Experimental** | STORAGE.md, "Drives on a network storage box (NAS)". Tried in a test lab with a real iSCSI target: restarts, the NAS starting after the server, short and long network cuts, a power cut. Not yet on a real NAS box. |
| A NAS login with a password (**CHAP**) | **Experimental** | Tried in the test lab: a wrong password is refused, the right one connects, and it stays saved when setup runs again. |
| Choosing where each kind of file goes (photos, music, Nextcloud files on the apps drive or the media drive) | **Experimental** | Every backup, restore and check follows the choice. The default layout (photos and music on the apps drive) is the tested one. |
| The **apps drive** (the apps' settings and databases) on a NAS | **Not supported** | The databases need a drive that never goes away while they run. Setup never offers a NAS disk or a shared folder for the apps drive. |
| The media drive or the backup drive as a folder a NAS shares over **NFS** | **Experimental** | STORAGE.md, "Folders a NAS shares over NFS". Setup tries each folder out first (files, owners, permissions, file locks, root not squashed, free space). It refuses a folder that fails, and says what to change on the NAS. Slower than a drive in the server or an iSCSI disk. Tried in a test setup with a Linux NFS server, not yet on a real NAS box. |
| Drives shared by a NAS over **SMB/Samba** (Windows shares) | **Not supported** | The apps need a real Linux filesystem (owners, permissions, file locks), and SMB does not give one. Use iSCSI or NFS instead. |
| A drive that is just a folder of another drive | **Not supported** | Setup stops and asks you to close it (unmount it). Only a whole drive (or a Btrfs subvolume) can be a NekoServer drive. |
| The same app's files on both the apps drive and the media drive | **Not supported** | Setup can't tell which ones the app uses. It stops and asks you to say which (`"locations"` in `my-config.json`). |

## Linux

| System | Level | Notes |
|---|---|---|
| **Ubuntu 24.04** | **Tested** | The automatic tests of each pull request run setup for real on it: a fresh install, upgrades from older releases, the monthly check, and the photo and file apps (TESTING.md). The NAS test lab is an Ubuntu 24.04 machine. |
| **Debian 12** | **Tested** | A Debian 12 test machine was upgraded through 2.0's release candidates from its dashboard, and its nightly backup and monthly check were run for real. So were updates of the parts beside the apps (MONTHLY-MAINTENANCE.md), with failures forced and the power cut in the middle, and holding another home's Family Nest backups. |
| **Arch Linux** / **CachyOS** / **Nyarch**, other Debian- or Ubuntu-based systems | **Experimental** | The automatic tests cover their package handling. The maintainer's own server runs CachyOS; no test machine runs every release on them. |
| **Fedora** | **Tested** | A Fedora 45 test machine runs every release candidate of 2.0: each one is installed as an upgrade from its dashboard, the monthly check runs with its Linux updates, and its Family Nest backup goes to a Debian 12 nest and is restored from there. SELinux may stay enforcing: setup adds the rules NekoServer needs (SERVER-OS.md, "SELinux"). |
| **RHEL** (Rocky, AlmaLinux, CentOS Stream), **openSUSE Leap** | **Experimental** | The automatic tests cover their package handling. They share Fedora's and Tumbleweed's code, and PORTING.md says how each one is handled. Not tried end to end with 2.0. |
| **openSUSE Tumbleweed** / **Slowroll** | **Experimental** | **2.0 has not been run end to end on openSUSE yet.** The automatic tests cover only its package handling. Try it on a spare computer first, and tell us what happens. |
| Anything else, or a processor that isn't x86-64 | **Not supported** | Setup checks this first and stops before changing anything. |

## When something goes wrong

Make a **report for a helper**: on the dashboard, open **Help** and press **Make a report**. When the dashboard doesn't open, run `sudo bash install.sh --report` in the NekoServer folder. It says which versions, drives and apps you have, what failed and why. Read it, then add it to your question or [issue](https://github.com/fp581/NekoServer-All/issues). It leaves out passwords, addresses, names and file names, and NekoServer never sends it anywhere by itself. [DASHBOARD.md](DASHBOARD.md#a-report-for-a-helper) says what is in it.

## When something moves between levels

A choice becomes **tested** only after it has run on real servers through at least one stabilisation release (a release with fixes only, no new features). The [changelog](../CHANGELOG.md) says when one moves.
