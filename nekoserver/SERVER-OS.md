# Keeping the server on: sleep, the hard drive, logs and memory

A server has to answer day and night, so setup changes a few things on Linux itself. You do nothing for them. This page says what changed.

- **The server no longer goes to sleep.** It does not sleep by itself after a while, and the desktop's menu cannot put it to sleep either. The screen (or the TV) may still go dark. The server keeps running behind it.
- **A laptop keeps running with its lid closed.** Keep its charger plugged in. On battery, the dashboard shows the alert *Your server is running on battery power*. When the battery runs out, the server goes off in the middle of whatever it is doing.
- **A hard drive inside the server rests after an hour without use,** to save power and wear. The first film or file after that takes a few seconds longer, while the drive spins up again. Backups, downloads and the apps wake it when they need it. A drive in a USB case, an SSD and a drive on a NAS keep their own settings.
- **Linux's own log stays small:** at most 512 MB on the system drive (the drive Linux runs from) and two weeks back.
- **Memory that looks full is normal.** Linux uses spare memory to keep files at hand, and gives it back the moment an app needs it. The dashboard counts that memory as free. It warns (*Your server is low on memory*) only when little is really left, about a tenth.
- **After a power cut** the server starts again by itself only if its BIOS/UEFI is set to switch on when the power comes back. (The BIOS/UEFI is the computer's own settings screen, before Linux starts.) You make that setting yourself. NekoServer cannot.

To change one of these (keep the drive spinning, a bigger log), see the sections below. Each one names its setting under `"server_os"` in `my-config.json`.

---

## For administrators

The rest of this page is the technical reference.

### The install file

`nekoserver-install.sh` (from a release's page) runs before `install.sh`. It installs no package and changes no setting of Linux. What it does:

- **Needs:** bash, tar, gzip, sha256sum, and curl or wget. Python is not needed yet.
- **Refuses:** a processor other than x86-64, a Linux that `install.sh` does not support, and a server whose services run another NekoServer release.
- **Writes:** `/opt/nekoserver/<release>`, owned by root. It starts itself again with `sudo` (or `doas`) before it downloads, so no program of your account can change the files between the check and the start of setup. A run that is refused leaves nothing there.
- **Starts:** `install.sh` in that folder. When the folder is already there, it starts setup from it without a download.

The uninstaller leaves `/opt/nekoserver` in place, as it does a folder made with `git clone`. Delete it yourself when you no longer need it: `sudo rm -r /opt/nekoserver`. Your `my-config.json` is in it.

### The check before installing

`install.sh` runs `readiness_page.py` before its first change. It only reads: it takes no lock, mounts nothing and writes no file. It runs again, for what stops setup, right before the first change.

- **Stops setup:** another processor than x86-64, systemd older than 247, a restart that is waiting, SELinux enforcing on a Linux setup has no rules for, less than 5 GB free on the system drive, a Docker with containers, images or data of its own (or a snap or your Linux's own container packages), no internet on a first install, and a clock that is more than a day wrong. `install.sh` itself refuses a Linux it does not support.
- **Is only said:** an experimental Linux, little memory, a port another program uses, a download site that does not answer, a graphics chip NekoServer cannot use for video, snapshots of the system drive, a drive in a disk array, a clock the network does not keep right, and control groups v1.
- **Who is asked:** everyone at a terminal. A run with `--apply` and no terminal prints the check, stops when something stops setup, and goes on otherwise. A run from the dashboard (`NEKOSERVER_KEEP_SYSTEM`) and `--recover` skip the page.

The words are in `readiness.py` and `readiness_changes.py`.

The `server_os` module adds safeguards for the whole OS on top of the GNOME TV power settings. New sample profiles include it. When you update, setup adds the steps a newer release brought to the profiles in your `my-config.json`, and says so in its log. A step you took out of a profile yourself stays out.

```bash
python3 installer.py --module server_os --check
sudo bash install.sh --module server_os --apply
```

### Sleep and display

The module masks the sleep, suspend, hibernate, hybrid-sleep and suspend-then-hibernate targets. It installs a sleep policy that switches those off, and sets logind's idle action to ignore. Ordinary desktop and systemd sleep requests are blocked. The screen may still go blank: the TV going dark does not need the server to sleep. The TV module also keeps its own GNOME setting for idle sleep on mains power (AC).

If target units or links you changed yourself, or other files, are already at the module's drop-in paths, setup leaves them and reports them for you to look at. The masks take effect at once. The module reloads systemd and restarts journald, but does not restart logind or cut off desktop sessions. Its logind idle setting takes effect at the next ordinary restart. Drop-ins of your own may override its values, so the server check looks at both NekoServer's files and the live masked targets.

```bash
systemctl show suspend.target hibernate.target sleep.target --property=LoadState
systemd-analyze cat-config systemd/sleep.conf
systemd-analyze cat-config systemd/logind.conf
```

**On a laptop.** Closing the lid does not put the server to sleep. The same file tells logind to ignore the lid (`HandleLidSwitch=ignore`, on the charger and on battery too). That counts from the next restart, and sleep is blocked at once anyway. The screen may still go dark, which is fine. Keep the charger plugged in. On battery, the dashboard and the phone alerts say *Your server is running on battery power*. When the battery runs out the server goes off at once, in the middle of whatever it is doing. During a power cut, shut it down yourself before then (`sudo poweroff`). Many laptops have a BIOS/UEFI setting to switch on by themselves when the power comes back. A laptop's own disk is the system drive (the drive Linux runs from), so the apps drive and the media drive are usually USB drives (STORAGE.md).

This covers the usual ways the OS goes to sleep. Switching the server off by hand, a loss of power, a kernel failure and direct hardware control by a privileged program are outside any OS sleep setting. The BIOS/UEFI setting to start again after a power cut, and a UPS, are separate hardware choices.

### Switching off

When the server switches off or restarts, also with its power button, every app that saves files gets up to two minutes to close, as in the nightly backup (Docker alone gives 10 seconds). Most apps need a few seconds. Setup writes this time into each app's Compose file (`stop_grace_period`), and lets Docker's service wait for it (`TimeoutStopSec` in `docker.service.d/10-nekoserver-storage.conf`).

### HDD standby

The default `server_os.hdd_policy` is `idle`, with `hdd_idle_minutes: 60`. NekoServer sets a 60-minute standby timer on the drive (`hdparm -S 242`). STORAGE.md has the other times you can choose and what wakes the drive. The `keep_spinning` policy is still supported. The installer installs hdparm from the system's package sources when it is there, and adds a small start-up task in NekoServer's own program (Rust). At every start that task checks the apps drive's and media drive's UUIDs and filesystems, finds the physical disk under the media drive's filesystem, and checks that it is a spinning SATA disk inside the server. Only then does it set that disk's standby timer (`hdparm -S 0` for `keep_spinning`). It finds and checks the device again just before the command. It never guesses `/dev/sda`, never sends a command to every drive, never reads from the drive to keep it awake, and never changes an SSD's power settings.

A drive behind a USB bridge, an SSD, a virtual disk, or a RAID, encrypted or LVM device keeps its own power settings. No command is sent to it. The start-up task ends normally and says why, and setup shows that line and goes on. A command the drive accepts means the standby command worked. It does not prove that every drive's firmware or controller obeys it. Firmware EPC/APM, head parking and USB bridge idle timers are separate, and NekoServer does not change them. Watch the drive after a restart and some time without use before you call its standby setting checked.

When the media drive was missing at start, or went away and came back (a loose cable, a USB case that reset), the drive-return service sets its power settings again as soon as it is connected again, together with Docker and the shared folders. Until then the drive keeps its own.

```bash
systemctl status nekoserver-hdd-policy.service
sudo journalctl -u nekoserver-hdd-policy.service --no-pager
```

Keeping a NAS drive spinning may suit a server that is always on, and avoids stopping and starting the drive again and again. It is no promise of a longer life: the drive's design, how it is used, its temperature and its power use all matter. Follow the advice for your drive model. The drives' health and temperature (SMART) are still watched where the drive supports it, and that check still avoids waking a resting drive.

Set `hdd_policy` to `unchanged` if you want to manage the drive's power yourself or leave it to the maker's settings. Running setup with that choice switches off and deletes NekoServer's earlier start-up task, and does not guess any new hardware setting. It does not put back a timer already changed in the drive. Look up the drive's original settings and the model's advice yourself.

### System log bounds

The defaults are `SystemMaxUse=512M`, `RuntimeMaxUse=64M`, `MaxRetentionSec=14day` and `SystemKeepFree=1G`. To change them, set `journal_disk_mb`, `journal_ram_mb` and `journal_retention_days` under `server_os`.

Limits you set yourself are respected. NekoServer's file (`/etc/systemd/journald.conf.d/90-nekoserver.conf`) would win over `/etc/systemd/journald.conf`, so setup first reads your values there and in your own files in `journald.conf.d`:

- Your limit is stricter (less disk or RAM, a shorter time, more disk left free): NekoServer leaves that line out, and yours stays in force.
- Your limit is looser: NekoServer's replaces it, and the setup log says so (`Logs: your SystemMaxUse=8G (…) is replaced by NekoServer's 512M`). To keep yours, set the matching `journal_…` value under `server_os`.
- Your file in `journald.conf.d` is named after `90-nekoserver.conf` (for example `95-mine.conf`): it is read last and wins. The log says that too.

The installer does not clear the existing log. journald's ordinary rotation brings it within the new limits, one log file at a time.

`RuntimeMaxUse` limits the log files stored in the `/run` folder, which lives in memory. It does not limit all the memory journald itself uses. These limits cover the OS's own log (the systemd journal). Docker's and the apps' logs, downloads and the apps' caches have their own rules. This release does not give existing containers a new Docker logging driver.

### RAM

Linux uses spare memory as a cache for files, and takes it back when it is needed. Little *free* memory by itself is normal. The dashboard already counts memory use as `MemTotal - MemAvailable`, which leaves out the memory the kernel expects to take back. The warning *Your server is low on memory* starts when the memory still available falls to about 10% of the total, and the urgent alert at about 3%. Phone alerts use the usual settings for waiting, grouping and trying again, and need an ntfy destination set up.

The module adds no timer that empties the cache, no guessed swappiness setting, no automatic app restarts and no guessed memory limit per container. Your swap and zram settings stay as they are. An app that really leaks memory, too many programs, or big app databases can still use up the memory. Then look at how much each process and container uses and how much swap is used, and fix or limit that one program. Emptying the cache does not fix a leaking app, and can cause needless disk reads.

### SELinux (Fedora, RHEL, openSUSE)

SELinux may stay enforcing. Where it is on (enforcing or permissive), setup's first step (`system`, in `selinux_policy.py`) adds what NekoServer's services need, before any of them starts. It installs `checkpolicy` and `policycoreutils-python-utils` for the tools, and adds only what is not there yet, so later runs take a second or two. Everything it adds is listed in `/etc/nekoserver-os/selinux.json`. The uninstaller removes exactly that (`semodule -r`, `semanage ... -d`, the switches back off) and leaves SELinux itself as it was.

- **File labels.** NekoServer's runtime copies (`<apps drive>/installer/guards/v<release>/`, `<apps drive>/installer/runtime/v<release>/` and `/usr/local/lib/nekoserver-*/v<release>/`) are labelled `bin_t`, like any program in `/usr/local/bin`. systemd then starts them as `unconfined_service_t`, the domain Fedora gives every service that has no policy of its own (NekoServer's Python services run that way already). On the apps drive they would otherwise be `var_lib_t`, which systemd may not run. The home gateway's state folder (`<apps drive>/gateway/caddy-state`) gets Caddy's own label, `httpd_var_lib_t`, as `/var/lib/caddy` has. When the apps drive is a folder of the system drive (`/var/lib/nekoserver/apps`), its labels are given for that path too, so relabelling the whole drive keeps them. A copy written later (a new release) gets its label at once (`restorecon`).
- **Port labels.** The home gateway's ports, 8442-8447 and 8450-8499 (and any chosen in `"lan_ports"`), are `http_port_t`, so Caddy may listen on them. OpenRGB's port, 6742, is `systemd_socket_proxyd_port_t`, so the lighting link (systemd-socket-proxyd) may connect to it. A port that already has another label is left as it is, and the setup log says so.
- **Switches**, each only when its step is set up: `httpd_can_network_connect` for the home gateway (Caddy passes each request on to the app's own port; the standard switch for a reverse proxy) and `samba_export_all_rw` for the shared folders (Samba shares folders it did not create: your media, photos and files). A switch that was on already stays yours: the uninstaller does not turn it off.
- **A policy module, `nekoserver`**, for what no label or switch covers. It is built on the server from the text in `selinux_policy.MODULE_TE` (`checkmodule`, `semodule_package`) and installed with `semodule -i`. Its rules: systemd may start the lighting link in its own domain with `NoNewPrivileges=yes`, and the link may write to the journal and look at its own process and namespace files; systemd may mount over Docker's socket (`InaccessiblePaths=/run/docker.sock` in NekoServer's services and the home gateway's); and, for a runtime copy that still runs as `init_t` (one whose label is not `bin_t` yet), the lighting control service may connect to the link's socket, the `ip` and `docker` commands it runs keep their own domains under `NoNewPrivileges=yes`, and the Family Nest client may reach its backup server's port (8765, `lirc_port_t`). Rules whose types come from a package that may be missing (container-selinux) are optional blocks.

**Docker and the apps' folders.** Docker is left as Docker CE installs it. It does not label containers for SELinux (`"selinux-enabled"` is off unless someone turns it on), so the apps read their folders through plain bind mounts, as on every other Linux. NekoServer does not add `:z` to its binds. That would relabel your media, photos and shared folders each time a container starts, and take them away from Samba, which shares the same folders. When Docker has been told to label containers (`"selinux-enabled": true` in `/etc/docker/daemon.json`, or `--selinux-enabled` on its command line), setup stops and says so, because the apps could not read their folders.

To look:

```bash
getenforce
sudo semodule -l | grep nekoserver
sudo semanage fcontext -l -C
sudo semanage port -l -C
getsebool httpd_can_network_connect samba_export_all_rw
ls -Z /srv/nekoserver/installer/runtime/v*/nekoserver-runtime    # system_u:object_r:bin_t:s0
ps -eZ | grep nekoserver-runtime                                 # unconfined_service_t
sudo ausearch -m AVC -ts boot                                    # what SELinux refused since the start
```

SELinux on any other family (Debian with SELinux, say) is not set up: setup stops while it is enforcing there.

### Server check and undoing

```bash
# In the NekoServer folder (it reads your my-config.json). Add --manual to record the
# tests you witness yourself; a test recorded before is kept by later checks.
sudo python3 acceptance.py --profile full --save
# Reboot normally and repeat; perform the server_idle witnessed check.
```

The automatic checks look at the live masks, NekoServer's exact drop-ins, the drive standby command and its guard, and that the standby service is switched on and worked. The checks you witness yourself still need you to see the server idle, restart, run its network tasks and rest its hard drive. Tests with sample files do not prove how a real drive spins or that the hardware fits.

To undo the sleep policy, take `server_os` out of your profiles, look at its marked drop-ins and remove only those, and unmask only the five targets it masked. Restart normally to load the logind setting you chose. Put the drive's power settings back as the original or the model's advice says. Stopping a service alone does not undo a command already sent to a drive.

References: [Linux memory availability](https://www.kernel.org/doc/html/latest/filesystems/proc.html), [kernel warning against routine drop_caches](https://kernel.org/doc/html/latest/admin-guide/sysctl/vm.html), [systemd sleep policy](https://www.freedesktop.org/software/systemd/man/latest/systemd-sleep.conf.html), [journald limits](https://www.freedesktop.org/software/systemd/man/latest/journald.conf.html), [Seagate NAS design guidance](https://www.seagate.com/products/nas-drives/ironwolf-hard-drive/health/).
