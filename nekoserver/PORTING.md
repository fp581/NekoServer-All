# Supporting another Linux family

NekoServer is built in three layers. Most of the code never needs to know which Linux it runs on.

| Layer | What it holds | Where |
| --- | --- | --- |
| **Shared** | The apps, Docker Compose files, accounts, backups, the dashboard, the Rust runtime | everything else |
| **Family adapter** | Package manager, package names, service names, the family's own settings files | [`host.py`](host.py) |
| **Capability detection** | What the server can do, found by looking instead of guessing from the name | [`capabilities.py`](capabilities.py) |

## Fixed requirements

Every supported system must have all of these. Setup checks them first and stops before changing anything when one is missing:

- an **x86-64** processor
- **systemd** 247 or newer (NekoServer's services, timers and storage guards are systemd units)
- **Python 3.11** or newer (to run setup)
- **Docker Engine** with the Compose plugin (setup installs them when missing)
- a **supported Linux family**, and no restart left pending by a Linux update

## What a family adapter provides

Each family is a small class in `host.py`:

```python
class Arch(Family):
    name = 'arch'
    label = 'Arch Linux / Nyarch'
    manager = 'pacman'
    ids = ('arch', 'nyarch')  # /etc/os-release ID
    like = ('arch',)  # /etc/os-release ID_LIKE words of derivatives
    services = {'samba': 'smb.service', 'tailscale': 'tailscaled.service'}
    settings = ('/etc/pacman.conf', '/etc/pacman.d/mirrorlist')

    def available(self, wanted): ...  # the repositories offer it
    def has(self, package): ...  # this one package is installed
    def _install(self, names, timeout): ...
```

A family can also override:

- `prepare(missing)`, run before installing: conflict checks and vendor repositories. Debian refuses its own `docker.io` next to Docker's packages, and adds Docker's and Tailscale's repositories unless someone already defined them. It returns what `settle` must know about the system as it was before: whether `smb.conf` existed, and which services were already there.
- `settle(packages, before)`, run after installing, including after a failed one: undo what the packages did on their own. Debian's packages enable their services, so the new ones are switched off (and checked) until NekoServer's own steps start them on the right drive. Services that existed before are left alone.
- `journal`: where an installation is recorded before it starts, so one that fails, times out or is cut off is tidied up by `reconcile()`, at once when the package tools have stopped, or else at the next install or setup run.
- `protect(before)`, run just before installing: Debian masks the new services and writes a `policy-rc.d`, and both stay until `settle` has switched the services off.
- `locked()`: one package job at a time across processes (`/run/nekoserver-packages.lock`). `install.sh` also holds `/run/nekoserver-setup.lock` for the whole setup.
- `wait_until_idle()`: wait until the package tools have stopped (another program's job, or one that was cut off). Arch removes a `db.lck` that no process has open (libalpm keeps it open while it works); the others wait for the lock to be free. Every wait says when it starts.

The package managers (`pacman`, `apt-get`, `dpkg`, `dnf`, `zypper`) are run through `host.run_command`: one that runs out of time, or is running when setup is stopped, is asked to stop (SIGINT, then SIGTERM after five minutes) and waited for, never killed. The runtime's `common::command` (the Linux updates at night) treats them the same way, and keeps only their first 2 MB of output instead of stopping them. `retrying()` tries a command again when a source did not answer (`TRANSIENT`), and waits up to 10 minutes, without counting attempts, while another program holds the package manager's lock (`BUSY`). A question a package asks while it is set up is answered beforehand from `ANSWERS` (debconf on Debian: Steam's licence).
- `repair()`: brings NekoServer's own package-manager settings up to date on every setup run, whether or not anything needs installing. `install.sh` runs it (`python3 host.py repair`) before the package manager first runs.
- `reboot_pending(root)`: Debian and Ubuntu leave `/run/reboot-required` after an update that needs a restart.

- `packages` maps NekoServer's package names (the Arch names) to the family's own name or names, for example `'docker-compose': 'docker-compose-plugin'`. Two of them are for building the runtime on the server (`python3 host.py toolchain`, run by `install.sh`): `rust` (cargo and rustc; `('rustc', 'cargo')` on Debian, `('rust', 'cargo')` on Fedora and openSUSE) and `gcc`, the C compiler cargo links with. Cargo.toml's `rust-version` is the oldest Rust that builds it; a family whose plain Rust is older must offer a newer one. Ubuntu 24.04 has `rustc-1.89` and `cargo-1.89` beside the old one; Debian 12 and 13 have `rustc-web` and `cargo-web` (Debian's newer Rust, 1.96 in bookworm-security and trixie), which take the place of `rustc` and `cargo` under the same commands. `toolchain` installs whichever applies. On Debian 12 or 13 with an older `rustc` or `rustc-web` already installed it switches to (or brings up to date) `rustc-web` and `cargo-web` by itself, after apt's dry run (`apt-get -s install`) shows that nothing but the older `rustc` and `cargo` would be removed; otherwise it stops and says to run `sudo apt install rustc-web cargo-web`. An older Rust that is not Debian's package (rustup, one set up by hand) is never replaced: setup says to update it.
- `services` maps a service to its systemd unit when the name differs. Samba is `smb.service` on Arch and Fedora, but `smbd.service` on Debian and Ubuntu.
- `settings` lists the family's package-manager settings, which the server settings backup keeps.
- `install()` is shared. It installs only the packages that are missing, never reinstalls or upgrades one that is there, and never upgrades the rest of the system.
- Commands whose output is read run with `LC_ALL=C`, so they answer in English on every system.

Shared code must never call a package manager itself. `tests/test_host.py` fails if `pacman`, `apt-get` or `dpkg` appears outside `host.py`. The only other place is `install.sh`, which installs Python and the basic tools before `host.py` can run, then calls `python3 host.py bootstrap` for the apps' packages.

## Rules that stay the same on every family

- **Storage.** A missing data disk must stop Docker, Samba and the apps rather than let them write to the system drive (`RequiresMountsFor=` drop-ins).
- **Docker.** An existing Docker installation and its data are never adopted or moved silently. Docker must not start before its data folder is on the apps drive.
- **Apps listen on 127.0.0.1.** Ports Docker publishes skip host firewalls (ufw, firewalld), so the apps are reached only through the gateway, Tailscale and Samba, which are host services a firewall does govern.
- **Backups.** App data is portable between families. The server's own settings are not. A restore keeps numeric ownership but maps accounts on the destination, and it never blindly replaces the user database or a service's configuration.
- **Desktop features** (TV, OpenRGB lighting) are optional. The TV step (`modules/tv.py`) uses the family's `packages` map for Steam, the Vulkan drivers, the browser and BlueZ, and `tv.STEAM_SOURCES` says, per family, what the owner switches on before the repositories offer Steam; a family without a Steam package returns a reason from `tv.unavailable_reason`.
- **A package source that does not answer is asked again.** `Family.retrying()` runs a package-manager call again after `RETRY_PAUSE` seconds when its output matches `TRANSIENT` (a download that failed, a host that did not resolve, a mirror's 5xx), `RETRIES` times in all; `install.sh` has the same `retrying` function for the bootstrap. Any other failure is reported at once.

## Adding a family, step by step

1. Add the class to `host.py` and append it to `FAMILIES`.
2. Teach `install.sh` the family's bootstrap: how it is recognised, its update policy, the reboot-needed check and the basic tools' package names.
3. Map service names that differ. The Rust runtime lists every family's Samba unit (`runtime/src/collect.rs`, `host_snapshot.rs`) and uses the one that is installed.
4. Handle the family's security module. SELinux is set up on the Fedora family (Fedora, RHEL, openSUSE) by `selinux_policy.py`, with the tools in the family's `selinux_packages` (`checkpolicy` and `policycoreutils-python-utils`); a family with none of those makes setup stop while SELinux is enforcing (`capabilities.SELINUX_ENFORCING`). SERVER-OS.md, "SELinux", says what is added and why. AppArmor (on by default on Ubuntu) works with the profile Docker applies itself, so it needs nothing extra.
5. Check the firewall. Ports published by Docker bypass ufw and firewalld, so on such a family a firewall rule alone does not keep an app private. Setup must check which addresses each app port is published on.
6. Add tests with a fake package manager, as `tests/test_host.py` does for pacman.

## Status

How well each Linux is tested is in [SUPPORT.md](SUPPORT.md#linux), which setup's check of the computer (`readiness.py`) and its first page follow. A new family needs its package server in `readiness.PACKAGE_SITES`; what setup is about to install is listed from the adapter itself. What is particular to each family's adapter:

| Family | Notes |
| --- | --- |
| Arch Linux / Nyarch (and systems built on them) | The packages are the system's own |
| Debian 12+ / Ubuntu 24.04+ (and systems built on them) | Docker's and Tailscale's own repositories |
| Fedora 42+ | Docker's and Tailscale's own repositories. SELinux may stay enforcing: `selinux_policy.py` adds the rules |
| RHEL 10+ / Rocky Linux / AlmaLinux / CentOS Stream | Built on the Fedora adapter (`Rhel`): Docker's rhel/ or centos/ packages, Tailscale's rhel/<major>, Caddy and qrencode from EPEL. Tried on AlmaLinux 10 under WSL. Version 9 is refused (Python 3.9); Oracle Linux is not covered |
| openSUSE Leap 16+ / Tumbleweed / Slowroll | Built on the Fedora adapter's rpm handling with zypper (`Suse`): everything from openSUSE's own repositories, no maker's repository. Tried on Leap 16 and Tumbleweed under WSL (no SELinux there). Package names that differ in case matter: zypper's search ignores case, its install does not, so the availability check asks for the exact spelling (`OpenRGB`). Leap 15 is refused (Python 3.6); SLES is not covered |
