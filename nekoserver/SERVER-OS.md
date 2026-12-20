# Keeping the server on: sleep, the hard drive, logs and memory

A server has to answer day and night, so setup changes a few things on Linux itself. You do nothing for them; this page says what changed, so nothing surprises you.

- **The PC no longer goes to sleep.** Not by itself after a while, and not from the desktop's menu. The screen (or the TV) may still go dark; the server keeps running behind it.
- **A laptop keeps running with its lid closed.** Keep its charger plugged in: on its battery the dashboard says *The server is running on its battery*, and when the battery runs out the PC goes off in the middle of whatever it is doing.
- **A hard drive inside the PC rests after an hour without use,** to save power and wear. The first film or file after that takes a few seconds longer, while the drive spins up again. Backups, downloads and the apps wake it when they need it. A drive in a USB case, an SSD and a drive on a NAS keep their own settings.
- **Linux's own log is kept small:** at most 512 MB on the system disk and two weeks back, so it can never fill the disk.
- **Memory that looks full is normal.** Linux uses spare memory to keep files at hand and gives it back the moment an app needs it. The dashboard counts that memory as free, and warns only when little is really left (about a tenth).
- **After a power cut** the PC starts again only if its BIOS/UEFI (the settings screen of the PC itself, before Linux starts) is set to switch on when the power comes back. That setting is yours to make; NekoServer cannot.

To change one of these (keep the drive spinning, a bigger log), see the sections below; each names its setting under `"server_os"` in `my-config.json`.

---

## For administrators

The rest of this page is the technical reference.

The `server_os` module adds OS-wide safeguards to the existing GNOME TV power settings. New sample profiles include it. When you update, setup adds the steps a newer release brought to the profiles in your `my-config.json` (and says so in its log); a step you took out of a profile yourself stays out.

```bash
python3 installer.py --module server_os --check
sudo bash install.sh --module server_os --apply
```

### Sleep and display

The module masks sleep, suspend, hibernate, hybrid-sleep and suspend-then-hibernate targets, installs a managed sleep policy that disables those operations and sets logind idle action to ignore. Normal desktop/systemd sleep requests are blocked. Display blanking can remain enabled: the TV going dark does not need to suspend the server. The TV module also retains its GNOME AC idle-suspend setting.

Existing customized target units/links or conflicting files at the module's owned drop-in paths are preserved and reported for review. OS masks apply immediately. The module reloads systemd and restarts journald but does not restart logind or interrupt desktop sessions; its logind idle setting loads on the next ordinary reboot. Administrator drop-ins may override configuration values, so acceptance checks both managed files and the live masked target state.

```bash
systemctl show suspend.target hibernate.target sleep.target --property=LoadState
systemd-analyze cat-config systemd/sleep.conf
systemd-analyze cat-config systemd/logind.conf
```

**On a laptop.** Closing the lid does not put the server to sleep: the same file tells logind to ignore the lid (`HandleLidSwitch=ignore`, on the charger and on battery too; it counts from the next restart, and sleep is blocked at once anyway). The screen may still go dark, which is fine. Keep the charger plugged in: on its battery the dashboard and the phone alerts say *The server is running on its battery*, and when the battery runs out the PC goes off at once, in the middle of whatever it is doing. During a power cut, shut it down yourself before then (`sudo poweroff`). Many laptops have a setting in their BIOS/UEFI to switch on by themselves when the power comes back. A laptop's own disk is the system drive (the drive Linux runs from), so the SSD and HDD are usually USB drives (STORAGE.md).

This policy covers standard OS sleep paths. Physical shutdown, loss of electricity, kernel failure and privileged direct hardware control remain outside an OS sleep setting. BIOS/UEFI restore-after-power-loss and a UPS are separate hardware setup choices.

### HDD standby

Default `server_os.hdd_policy` is `idle`, with `hdd_idle_minutes: 60`. The native worker applies a 60-minute standby timer (`hdparm -S 242`). See STORAGE.md for configurable intervals and wake-up sources. The optional `keep_spinning` policy remains supported. The installer installs hdparm from the system's package repositories when available and deploys a native Rust boot job. That job verifies the configured SSD/HDD UUIDs and filesystems, resolves the media filesystem to its physical parent disk, checks that it is a rotating internal SATA disk and configures only that disk's legacy standby timer (`hdparm -S 0` for `keep_spinning`). It resolves/checks the device again immediately before the command. No guessed `/dev/sda`, blanket drive command, periodic dummy reads or SSD power changes are used.

A drive behind a USB bridge, an SSD, a virtual disk or a RAID/device-mapper (encrypted, LVM) device keeps its own power settings: no command is sent to it, the boot job ends normally and says why, and setup shows that line and goes on (before v0.30.0 the step stayed pending for good, with a failed service on the dashboard). An accepted command means the legacy standby command succeeded; it does not prove every drive firmware/controller policy obeys it. Firmware EPC/APM, head parking and bridge idle timers are separate and are not modified automatically. Observe the intended drive after reboot and an idle period before calling its spindle policy verified.

When the HDD was missing at startup, or disappeared and came back (a loose cable, a USB case that reset), the drive-return service sets its power settings again as soon as it is back, together with Docker and the shared folders; until then the drive keeps its own.

```bash
systemctl status nekoserver-hdd-policy.service
sudo journalctl -u nekoserver-hdd-policy.service --no-pager
```

Keeping a NAS-rated drive spinning may suit an always-on workload and avoid repeated standby/wake transitions. It is not a universal promise of longer life; drive design, access patterns, temperature and power use matter. Use the actual model's guidance. SMART health/temperature monitoring remains enabled where supported and continues avoiding unnecessary wake requests.

Set `hdd_policy` to `unchanged` if you want manual/vendor power management. Reapplying that choice disables and deletes an earlier managed boot job without guessing replacement hardware settings. It does not restore a previous timer already changed in hardware; review the original settings and model guidance explicitly.

### System log bounds

Defaults are `SystemMaxUse=512M`, `RuntimeMaxUse=64M`, `MaxRetentionSec=14day` and `SystemKeepFree=1G`. Configure `journal_disk_mb`, `journal_ram_mb` and `journal_retention_days` under `server_os` to change them.

Limits you set yourself are respected. NekoServer's file (`/etc/systemd/journald.conf.d/90-nekoserver.conf`) would win over `/etc/systemd/journald.conf`, so setup first reads your values there and in your own files in `journald.conf.d`:

- Your limit is stricter (less disk or RAM, a shorter time, more disk kept free): NekoServer leaves that line out, and yours stays in force.
- Your limit is looser: NekoServer's replaces it, and the setup log says so (`Journal: your SystemMaxUse=8G (…) is replaced by NekoServer's 512M`). To keep yours, set the matching `journal_…` value under `server_os`.
- Your file in `journald.conf.d` is named after `90-nekoserver.conf` (for example `95-mine.conf`): it is read last and wins. The log says that too. Existing records are not explicitly vacuumed by the installer; normal journald rotation/retention enforces the new policy with journald's active-file granularity.

`RuntimeMaxUse` bounds journal files stored in the RAM-backed `/run` filesystem, not every byte of the journald process's memory. These limits cover the OS systemd journal. Docker/app logs, media downloads and application caches have separate policies; this release does not impose a new Docker logging driver on existing containers.

### RAM

Linux uses spare RAM for page cache and reclaims it when needed. Low *free* RAM by itself is normal. The dashboard's memory use is already calculated from `MemTotal - MemAvailable`, accounting for memory the kernel expects to reclaim. New warnings begin when available RAM falls to about 10% of total; critical alerts begin around 3%. Background delivery uses the existing debounce/grouping/retry settings and requires a configured ntfy destination.

The module does not install a cache-flushing timer, arbitrary swappiness tuning, automatic app restarts or guessed per-container RAM caps. Existing swap/zram settings remain intact. A genuinely leaking application, too many workloads or large app databases can still exhaust RAM: inspect process/container usage and swap activity, then fix or limit the specific workload. Cache flushing does not repair an application leak and can cause unnecessary I/O.

### SELinux (Fedora, RHEL, openSUSE)

SELinux may stay enforcing. Where it is on (enforcing or permissive), setup's first step (`system`, in `selinux_policy.py`) adds what NekoServer's services need, before any of them starts. It installs `checkpolicy` and `policycoreutils-python-utils` for the tools, and adds only what is not there yet, so later runs take a second or two. Everything it adds is recorded in `/etc/nekoserver-os/selinux.json`; the uninstaller removes exactly that (`semodule -r`, `semanage ... -d`, the switches back off) and leaves SELinux itself as it was.

- **File labels.** NekoServer's runtime copies (`<apps drive>/installer/guards/v<release>/`, `<apps drive>/installer/runtime/v<release>/` and `/usr/local/lib/nekoserver-*/v<release>/`) are labelled `bin_t`, like any program in `/usr/local/bin`. systemd then starts them as `unconfined_service_t`, the domain Fedora gives every service that has no policy of its own (NekoServer's Python services run that way already). On the apps drive they would otherwise be `var_lib_t`, which systemd may not run. The home gateway's state folder (`<apps drive>/gateway/caddy-state`) gets Caddy's own label, `httpd_var_lib_t`, as `/var/lib/caddy` has. When the apps drive is a folder of the system disk (`/var/lib/nekoserver/apps`), its labels are given for that path too, so a relabel of the whole disk keeps them. A copy written later (a new release) gets its label at once (`restorecon`).
- **Port labels.** The home gateway's ports, 8442-8447 and 8450-8499 (and any chosen in `"lan_ports"`), are `http_port_t`, so Caddy may listen on them. OpenRGB's port, 6742, is `systemd_socket_proxyd_port_t`, so the lighting link (systemd-socket-proxyd) may connect to it. A port that already has another label is left as it is, and the setup log says so.
- **Switches**, each only when its step is set up: `httpd_can_network_connect` for the home gateway (Caddy passes each request on to the app's own port; the standard switch for a reverse proxy) and `samba_export_all_rw` for the shared folders (Samba shares folders it did not create: your media, photos and files). A switch that was on already stays yours: the uninstaller does not turn it off.
- **A policy module, `nekoserver`**, for what no label or switch covers. It is built on this PC from the text in `selinux_policy.MODULE_TE` (`checkmodule`, `semodule_package`) and installed with `semodule -i`. Its rules: systemd may start the lighting link in its own domain with `NoNewPrivileges=yes`, and the link may write to the journal and look at its own process and namespace files; systemd may mount over Docker's socket (`InaccessiblePaths=/run/docker.sock` in NekoServer's services and the home gateway's); and, for a runtime copy that still runs as `init_t` (one whose label is not `bin_t` yet), the lighting control service may connect to the link's socket, the `ip` and `docker` commands it runs keep their own domains under `NoNewPrivileges=yes`, and the Family Nest client may reach its backup server's port (8765, `lirc_port_t`). Rules whose types come from a package that may be missing (container-selinux) are optional blocks.

**Docker and the apps' folders.** Docker is left as Docker CE installs it: it does not label containers for SELinux (`"selinux-enabled"` is off unless someone turns it on), so the apps read their folders through plain bind mounts, as on every other Linux. NekoServer does not add `:z` to its binds: that would relabel your media, photos and shared folders each time a container starts, and take them away from Samba, which shares the same folders. When Docker has been told to label containers (`"selinux-enabled": true` in `/etc/docker/daemon.json`, or `--selinux-enabled` on its command line), setup stops and says so, because the apps could not read their folders.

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

### Acceptance and reversal

```bash
# In the NekoServer folder (it reads your my-config.json). Add --manual to record the
# tests you witness yourself; a test recorded before is kept by later checks.
sudo python3 acceptance.py --profile full --save
# Reboot normally and repeat; perform the server_idle witnessed check.
```

Automatic checks inspect the live masks, exact managed drop-ins, loaded native HDD command/guard and enabled successful HDD unit. Witnessed acceptance still requires real idle/reboot/network-job and HDD behavior checks. Fixture tests do not establish actual spindle behavior or hardware compatibility.

To reverse the managed sleep policy, stop selecting `server_os` in your profiles, review/remove only its marked drop-ins and explicitly unmask only the five targets it owns. Reboot normally to load the chosen logind policy. Restore HDD settings according to the original/model-specific policy; stopping a service alone does not undo a device command.

References: [Linux memory availability](https://www.kernel.org/doc/html/latest/filesystems/proc.html), [kernel warning against routine drop_caches](https://kernel.org/doc/html/latest/admin-guide/sysctl/vm.html), [systemd sleep policy](https://www.freedesktop.org/software/systemd/man/latest/systemd-sleep.conf.html), [journald limits](https://www.freedesktop.org/software/systemd/man/latest/journald.conf.html), [Seagate NAS design guidance](https://www.seagate.com/products/nas-drives/ironwolf-hard-drive/health/).
