# Steam on your TV

## Guided setup

**Steam on your TV** is a switch on setup's first page, for a TV plugged into the server. It installs Steam with what controllers and graphics need, so you can play there and use Remote Play from your gaming PC. It also sets up Bluetooth for a controller, and a YouTube shortcut. Leave it off if the server has no TV.

With someone at the terminal or the setup window, setup opens Steam, the Bluetooth settings (when you chose Bluetooth), the display settings and a video in the browser for you, and asks whether everything worked on the TV. Only you can see whether Remote Play, the controller and HDMI work. Setup cannot test them by itself. See GUIDED-SETUP.md.

## Before applying

This module installs Steam from your Linux's own repositories on x86_64 **Arch/Nyarch, Debian, Ubuntu, Fedora and openSUSE Tumbleweed/Slowroll**. Two systems have no Steam package, so the step says it is not available there: **RHEL and its rebuilds** (Rocky, AlmaLinux, CentOS Stream) and **openSUSE Leap 16** (it dropped the 32-bit libraries Steam needs). On those, Flatpak Steam is the way, which NekoServer does not set up yet. Bazzite needs support NekoServer does not have yet. Sign in to your desktop user, connect the TV, and make sure the desktop works.

Steam and its 32-bit libraries live in a part of the repositories that is off by default. NekoServer never switches repositories on by itself. When the packages are not offered, the step stops with `needs_setup`, and the log says what to run. Run that, then run setup again. For each family:

| Family | Switch on first |
| --- | --- |
| Arch / Nyarch | `multilib` in `/etc/pacman.conf` (remove the `#` before `[multilib]` and its `Include` line), then `sudo pacman -Syu` |
| Debian | `sudo dpkg --add-architecture i386`, add `contrib non-free` to every `Components:` line in `/etc/apt/sources.list.d/*.sources` (`debian.sources` on an installed Debian; or to each `deb` line of `/etc/apt/sources.list`), then `sudo apt update` |
| Ubuntu | `sudo dpkg --add-architecture i386 && sudo add-apt-repository multiverse && sudo apt update` (a desktop install usually has both already) |
| Fedora | `sudo dnf install fedora-workstation-repositories && sudo dnf config-manager setopt rpmfusion-nonfree-steam.enabled=1` (RPM Fusion's Steam repository, Fedora's own third-party source for it) |
| openSUSE Tumbleweed / Slowroll | `sudo zypper addrepo -f https://download.opensuse.org/tumbleweed/repo/non-oss/ repo-non-oss` (Slowroll: `.../slowroll/repo/non-oss/`), then `sudo zypper refresh` |

The installer does not refresh package databases separately for this step.

Review `tv` in config.json:

```json
"tv": {
  "user": "auto",
  "desktop_shortcuts": true,
  "bluetooth": true,
  "keep_awake": true
}
```

Setup also asks once whether Steam should start in Big Picture when the server starts. It saves the answer as `"big_picture"` under `"tv"` (`true` or `false`). With nobody at the keyboard to ask, it stays off.

`auto` takes the user who ran sudo (SUDO_USER, when it is not root), otherwise the account with `media.uid` (default 1000). If you install from another administrator account, write the TV user's name there. That user must own a real home folder and real shortcut folders, not links. Setup creates no users.

```bash
bash install.sh --profile tv --check
bash install.sh --profile tv --dry-run
sudo bash install.sh --profile tv --apply
```

This profile includes the drive checks and the recovery copy of NekoServer on the apps drive. You still confirm which drive is which. Nothing is formatted. The full profile also includes Steam on your TV. When a package repository is not available, the step reports needs_setup, so you can fix it and try again.

## What is installed

It installs Steam, its device rules (`steam-devices`), the Vulkan driver for your Intel or AMD graphics for both 64-bit and 32-bit programs, a web browser only if the server has none (Firefox, or Firefox ESR on Debian), and BlueZ if you want Bluetooth. Each family's own names are used (`steam-installer` and `mesa-vulkan-drivers:i386` on Debian and Ubuntu, `mesa-vulkan-drivers.i686` on Fedora, `libvulkan_intel-32bit` and `MozillaFirefox` on openSUSE). Bluetooth is switched on when you chose it. Steam's device rules give controllers the rights they need. Pairing a controller, or a driver for one model, is a separate step. NVIDIA graphics need the maker's driver, installed your Linux's own way. Steam is then installed without a Vulkan package.

Steam on your TV adds two shortcuts of its own to the app menu (`.local/share/applications`), and with `desktop_shortcuts` to the desktop as well: **Steam Big Picture** (Steam with `-gamepadui`, from `/usr/games` on Debian and Ubuntu) and **YouTube** in the browser the server has. The shortcuts for the dashboard, the web browser, Steam in a normal window and each app come from the desktop step, on every Linux (see README.md, "Desktop shortcuts"). GNOME shows desktop icons only with a desktop-icons extension. The app menu always has them.

Setup never overwrites a shortcut file you made or changed. It stops and asks you to look at it. A shortcut it made before, unchanged, stays in use. With `"big_picture": true`, Steam starts in Big Picture when the TV user logs in. The step adds a login autostart entry, `.config/autostart/nekoserver-steam.desktop`, marked as NekoServer's. With `false`, or with Steam on your TV switched off, setup removes that entry again, but only NekoServer's own. One you made yourself, or one reached through a link, stays. The uninstaller removes NekoServer's entry too. Setup does not set up automatic login, so the TV user logs in as usual first.

With `keep_awake=true`, the step checks that sleep is blocked for the whole system. The server-OS step blocks every way to sleep (it masks the sleep targets), and no desktop setting can undo that. That counts on every desktop, KDE and XFCE included. On GNOME, its own "suspend when plugged in" setting is switched off too, so the power panel agrees. The step asks you to turn off automatic suspend in your desktop's power settings only when the system-wide block is missing. A dark screen is something else: the screen switches off, but the server does not sleep.

The private report is `/srv/nekoserver/reports/tv-setup.json`, with the default folders. Signing in, Remote Play, the controller and HDMI stay at needs_setup even when the packages and shortcuts installed well. Steam's settings live in the user's home folder on the system drive. After you replace Linux, run this profile again to make the shortcuts again. The apps' databases stay on the apps drive.

## Complete the TV experience

1. Open **NekoServer Steam Big Picture** as the desktop user and sign in. Sign in to the same Steam account on the main gaming PC.
2. Switch on Remote Play on the main gaming PC. Run the game there once to see that it works, then choose Stream in the server's Steam library. Test with a cable first when you can.
3. Connect the Xbox controller by USB first, and check Steam's controller (Steam Input) settings. For Bluetooth, pair your controller in the desktop's Bluetooth settings and test again. Some controller models and Xbox wireless dongles need an extra driver for that model. Setup does not add AUR or DKMS drivers.
4. Check the HDMI resolution, the sound on the TV, moving around with the controller, and the keyboard and mouse. Stream long enough to check lag and what happens when the connection drops. The step does not force display or sound settings, and it does not change the firewall.
5. Test YouTube from its shortcut, and the other apps' shortcuts (Jellyfin, music, Seerr) when they are set up. Check hardware video separately. A working shortcut does not prove that video decoding, the browser's DRM or the TV's resolution work.
6. Leave the server idle, plugged in, and check that the apps still answer. Then restart it and check that Docker and the media apps start.

## Check current media connections

After you finish each app's first-run pages, run the current onboarding command from README.md. To check the live settings now without changing them (the app health check, which runs every hour when it is switched on: `"enabled": true` under `"monitoring"`, off by default):

```bash
sudo systemctl start nekoserver-media-health.service
```

Its report is `/srv/nekoserver/reports/media/latest.json`, and the dashboard shows it too. If the check is not there, apply the `media_monitor` profile from this release. The checks only read (GET), with the apps' own keys, on the server. When a key or a link between apps is missing, the check stays incomplete. They check the libraries and the connections to the request and download sources. A real qBittorrent download, playing music, and a whole run from request to download to import to playing still need a test on the real server. Keep your original photos until you have brought Immich back in full from a separate copy.

## Taking an app out, or changing the qBittorrent password

- **An app you take out of `services` under `media`** (in `my-config.json`, then `sudo bash install.sh`) stops. Its settings and data stay, so putting it back starts it as it was.
- **The same setup run takes away the connections other apps have to it**, so the other apps don't keep warning about it. These are only the ones setup made: Prowlarr's `neko-sonarr`, `neko-radarr` or `neko-lidarr` app, the `Neko-qBittorrent` download client in Sonarr, Radarr and Lidarr, and Seerr's `NekoServer Sonarr` and `NekoServer Radarr` servers. Setup knows them by their name and by where they point. A connection you made yourself, or one you changed to point somewhere else, stays. Setup says so, and you can delete it in the app that has it (Prowlarr: Settings, Apps; Sonarr, Radarr, Lidarr: Settings, Download Clients; Seerr: Settings, Services). When you put the app back, the next setup run makes its connections again.
- **A new qBittorrent password:** tell setup, as for any app login. In the NekoServer folder run `sudo python3 account-setup.py --apply --config my-config.json` and type `c` at qBittorrent. Setup then checks the new login and saves it in the `Neko-qBittorrent` download client in Sonarr, Radarr and Lidarr too (it says so for each app). Each later `sudo bash install.sh` checks again that these download clients can sign in to qBittorrent, and gives them the saved login if not. A download client you changed to point somewhere else is left alone.
- **qBittorrent's "automatic mode"** (Options, Downloads, Default Torrent Management Mode) is set to Automatic by setup only when Lidarr is in your list. Lidarr needs it. In Manual mode an album is saved on the media drive, where Lidarr can't see it. If you switch it back to Manual, the next setup run switches it to Automatic again and says so. Without Lidarr, setup leaves this setting as you choose.
