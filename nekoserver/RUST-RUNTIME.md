# NekoServer's background program (the Rust runtime)

This page is the technical reference for the compiled program that runs NekoServer's scheduled tasks and services. Setup and its modules are Python. The dashboard's page is HTML, CSS and JavaScript. The runtime handles:

| Native command | Installed task |
| --- | --- |
| serve | Continuously running localhost dashboard HTTP service, including live hardware readings and the process list (unprivileged; fan and light changes are only passed to `control`) |
| control | Root fan-curve and RGB lighting service behind a private socket (`--restore` hands every fan back to the motherboard; `--set-pin` reads a new PIN on standard input) |
| hardware | Prints what the dashboard can read on the server (sensors, graphics, network, drives), for checking detection |
| media-health | The app health check: a GET-only local media API and container audit. It runs before and after a media app's update and in the monthly check, and every hour when `monitoring.enabled` is `true` |
| maintenance, maintenance-resume | The monthly check, and finishing or undoing an update or check that was cut off |
| update-check, update-apps | The daily look for new app versions, and installing one (the update night, or **Update now**) |
| system-update | Installs the Linux updates the update nights start (`--kind security` or `all`) |
| cards | The nightly copy onto the backup cards, and the Backup cards page's jobs |
| music-backup | The nightly versioned music backup |
| host-snapshot, host-resume | The nightly backup of the server's own settings, Steam and Samba, and starting Samba again after one that was cut off |
| immich-resume, cloud-resume | Start Immich or Nextcloud again after a copy that was cut off |
| seal-passwords | Encrypts the list of app passwords for the backup password |
| download-vpn | The Downloads through a VPN card's changes |
| heartbeat | The check-in with the outside service of the outage warnings |
| storage-guard, gateway-guard, check-drives, check-compose | The checks before Docker, the home gateway, a backup or an update starts |
| drive-return, nas-watch | Bring a drive or a NAS that came back into use again |
| name-lookup | Before Tailscale starts: puts back the `/etc/resolv.conf` that a power cut left with Tailscale (`nekoserver-name-lookup.service`) |
| diagnostic-report | The report for a helper, printed as plain text (`sudo bash install.sh --report`; the dashboard's Help page gets the same through the control service). Only the fields listed in `src/shared.json` can be in it, and free text goes through `src/report_filter.rs`. It writes nothing and sends nothing. |
| name-lookup-check | Every 10 minutes (`nekoserver-name-lookup-check.timer`): whether names on the internet can be looked up, by asking for the address of `api.github.com`, which the daily update check uses too. When that fails, it tries the last address it found, to tell a broken name lookup from an internet that is down. The dashboard's collector, which has no network, reads the result |
| jellyfin-streaming-sync | Started when P2P Stream writes into its two folders (a systemd folder watch), and every 10 minutes by a timer, because the watch is not recursive and misses a new episode in a season folder that was there already. It looks only at the title and season folders changed since its last check, and asks Jellyfin to scan "Streaming films" or "Streaming shows" when something found in search is not listed there or has no poster, at most every 20 seconds per library |
| collect | Scheduled dashboard metrics, disks/SMART, application state and sanitized reports |
| preservation | Weekly original-photo archive and Immich database dump |
| weekly | Scheduled mounted external add-only photo copy |
| hdd-policy | Guarded media SATA standby setup at installation/boot |
| system-check | Daily (`nekoserver-system-check.timer`), installs nothing: the Linux package updates waiting (after refreshing the package lists on Debian, Ubuntu and openSUSE) and whether a restart is needed, for the Updates page's **Linux updates** tab (`backups/updates/system.json`) |
| space-measure | Started at 05:30, 06:00 and 06:30 (`nekoserver-space-measure.timer`), it measures once a week, on Sunday or the first morning after: the size of each kind of files, each app, the backups and Docker's folder, and the room the next monthly check and app updates need. It only reads, starts only when no other task is at work, and ends within 15 seconds when one starts. The dashboard shows the result (`dashboard-state/space-sizes.json`) |
| home-address | Every five minutes (`nekoserver-home-address.timer`): whether the server's home-network address changed; only when a new one is still there a minute later does it start `home_address.py move`, which runs setup again (setup is Python) |
| notify | Phone alerts through ntfy, and durable deduplication/retry tracking |
| app-snapshot | Nightly private media app state snapshots on the separate media drive |
| app-resume | Restart original containers after failure/interruption or reboot |
| nest | Family Nest jobs ([FAMILY-NEST.md](FAMILY-NEST.md)), one systemd instance each (`nekoserver-nest@<job>.service`): `tick` (every 10 minutes: a backup or a clean-up that is due), `backup`, `check` (the connection test), `snapshots`, `restore`, `slot` (make a space, a *slot* in the code), `preview` and `maintain` (old backups on the nest), `mount` (the spaces, at every start), `pair`. They run restic and read restic's JSON |
| nest-kit | Opens a Recovery Kit for setup (`--kit <file>`, the passphrase on standard input), or lists the USB keys that hold one (`--find <folder>`) |

Interactive application API onboarding, recovery/acceptance tools and installer orchestration stay Python. The scheduled media API audit runs natively; it is a bounded timer job, not a permanent daemon. Jellyfin, Immich, Navidrome, Caddy, Tailscale and Docker retain their own implementations. PostgreSQL still performs pg_dump inside its database container; the Rust worker coordinates and verifies its output.

## Rust only

Every scheduled job and background service runs the Rust program, except tasks that run setup or are part of it, which are Python: an upgrade, **Add apps**, a change on the Drives page, the download VPN's switch, new download sources, favourite shows and signing Firefox in. A config whose `runtime.backend` says `python`, or that has no `runtime` setting, is treated as Rust.

The repository holds the runtime's sources; the executable is **downloaded ready-built for the release** ([below](#the-releases-ready-built-runtime)) **or built on the server that installs NekoServer**. `sudo bash install.sh` does this when the release folder has none yet (the first run, and after each update): it installs Rust and a C compiler from the Linux's own packages (Cargo.toml's `rust-version` is the oldest Rust that builds it; on Debian 12 and 13, whose own `rustc` is 1.63 and 1.85, that is Debian's newer Rust, `rustc-web` and `cargo-web`), then runs `runtime/build.py`, which writes `runtime/bin/nekoserver-runtime` and its record `runtime/build.json` (version, target, rustc, the checksums of the binary and of every source file). Neither is tracked by git. The build is for the server itself, with its own C library; when the toolchain also has the `x86_64-unknown-linux-musl` standard library and rust-lld, `build.py` makes the static build instead, as the CI does. The record's checksums are checked before every deployment, with no silent fallback: a runtime built from other sources than the release folder's is refused until it is built again, and `install.sh` also builds it again when it does not start here or names another version (a copy built on another Linux, kept on the apps drive through a reinstall). Each copy setup deploys (`/usr/local/lib/nekoserver-*/v<VERSION>/`, the apps drive's `installer/guards` and `installer/runtime`) has its build record beside it, `nekoserver-runtime.build.json`: a copy with such a record is replaced when the runtime was built again from other sources (a `git pull` into the same folder within one version); a copy without one is never overwritten. `install.sh` only runs on x86_64. The native services still need Linux/systemd and external tools such as findmnt, Docker and optional smartctl. Before compiling, `build.py` checks that about 1 GB is free where NekoServer's folder is and stops with the folder and the free space named when it is not (a build takes about 150 MB; the rest is margin). With less than 3 GB of memory free, it compiles one crate at a time without link-time optimisation, which takes longer and needs less memory; when Linux stops the compiler for lack of memory anyway, the error says so. It downloads the locked dependencies first (`cargo fetch --locked`, tried three times, 20 seconds apart) and then compiles without the network (`--offline`); a failure is one line naming the step, never a Python traceback. The binary and then its record are each written beside their place and renamed over it, and `install.sh` builds again when the binary is not the one its record names, so a build cut off half-way is never mistaken for a finished one. Every copy setup deploys gets the build record beside it (`nekoserver-runtime.build.json`); when the runtime is built again from other sources, a copy is replaced only if its checksum matches that record, so a copy you changed or put there yourself is never overwritten (setup stops and says which file).

## Safeguards and operation

The web service binds only 127.0.0.1, refuses root and keeps the existing DynamicUser/systemd restrictions. It serves fixed assets and a bounded, format-checked snapshot through GET/HEAD. Host/Origin/cross-site checks, security headers and forbidden management methods remain enforced. Its fixed four-worker pool, bounded queue, maximum header size and read/write deadlines bound connection resource usage. Development diagnostics are absent from the shipped executable.

The privileged collector only publishes the existing restricted dashboard schema. Matching apps drive identity is required before reading private reports/state; the apps drive identity is rechecked before writing internal state. Device probing retains the sleeping-disk SMART option, bounded command output and timeouts. Reports continue to omit credentials, raw application responses, SQL, personal files and arbitrary errors. The server check's scope digests include the backend, so a backend change requires new evidence.

Photo workers remain add-only. They verify content checksums and source stability, create partial files exclusively, flush data, and publish atomically without replacing a concurrent destination. Symlink paths, overlapping source/destination, changed originals and collisions fail. Interrupted recognized partial copies can be retried; published copies are preserved after source deletion. Linux no-replace rename is retained for filesystems without hard links. Special source files are rejected.

Scheduled native jobs additionally compare both drive UUIDs/filesystems against private /etc/nekoserver-backups/storage.json before work. Jobs require root, take exclusive locks and record private fixed-schema running/pass/fail outcomes. Failed jobs retain the last successful timestamp without claiming a new success. Database dumps are private and copied with checksum verification to both the apps drive and the media drive. Weekly copies check the configured external drive and only unmount a drive mounted by that run. No drive is formatted, no deletions are synchronized and no ordinary rename substitutes for no-replace publication.

Reapply the affected modules after an OS replacement to restore OS-side services and the private backup guard. The preserved release on the apps drive includes the executable, source, Cargo.lock and build metadata. Save a fresh server check after deployment and verify real reboot, client permissions, photo deletion behavior and independently restored files/databases. Rust does not replace those checks.

## The release's ready-built runtime

Every published release from 1.2.8 on carries the static runtime that CI built from its tag (`.github/workflows/release-files.yml`), with its build record:

- `nekoserver-runtime-x86_64-linux-musl`, the program;
- `nekoserver-runtime-x86_64-linux-musl.build.json`, its record, as `build.py` writes it, plus `built_by`: the CI run and the commit it built.

When the release folder has no runtime yet, `install.sh` (`native_runtime.py take-release-build`) downloads both and uses them only when every check passes:

1. the record names this release and the static musl build;
2. the program's SHA-256 is the record's;
3. the record lists exactly the source files this folder has, and each file's SHA-256 is the record's (so the program was built from these very sources);
4. in a folder the install file unpacked, the program's SHA-256 is also the one in `runtime/release-build.sha256`. The archive brings that file, and the install file's own checksum covers it;
5. the program starts here and names this release.

Then the program and the record go in `runtime/bin/` and `runtime/build.json`, as a build on the server would put them, and nothing is compiled. If the download fails or any check does not pass, setup says which in one line and compiles the runtime as before. A folder from `git pull` of a commit that is not a release has other sources than any release's record, so it is always compiled. In a `git clone` and in an upgrade from the dashboard, the download is trusted as far as the release's own files are: both come from the project's GitHub. The files are attached while the release is a draft. The job stops when the draft has one of them already, and once the release is published nobody can change them (CONTRIBUTING.md, "Making a release").

While the runtime is compiled as root (by an upgrade, say), `build.py` writes how far it is to `/run/nekoserver-upgrade-progress.json` (shared.json `upgrade_progress`): the crates compiled of those Cargo.lock holds for this build (`cargo metadata --filter-platform`). The dashboard's **NekoServer upgrade** tab shows it during an upgrade; a build without a terminal also says it in its log every tenth of the way. At a terminal, cargo's own progress bar says it.

## Test builds

The workspace only maps UID/GID zero and cannot start an actual unprivileged service. HTTP tests and dashboard measurements therefore use a separately compiled test-fixtures executable that bypasses only the development server's root check and exposes a fixture metrics route. Production root refusal and absence of that route/marker are independently tested. The fixture executable is not shipped. The native collector, file copy and database job tests run the actual production binary with disposable files; system commands are mocked where hardware/Docker would be required. Real DynamicUser permissions, systemd isolation, SMART devices, external filesystem disconnects and full photo/database restoration remain hardware acceptance tasks.

## Rebuild and development

`sudo bash install.sh` builds the runtime by itself. To build it by hand, as an ordinary user with Rust installed (the static release build needs the musl target too):

```bash
rustup target add x86_64-unknown-linux-musl   # optional: the static build
python3 runtime/build.py
```

The build uses Cargo.lock and writes the binary/source record. It refuses to compile as root unless `install.sh` runs it (`NEKOSERVER_BUILD_AS_ROOT=1`). Source/build artifacts under runtime/target are not installation payloads. Do not install a development test-fixtures executable.


## Scheduled media audit

The native `media-health` command uses fixed localhost services and GET-only API requests with bounded headers/bodies and deadlines. It never follows redirects or exports raw API payloads. Exact container mounts, read-only playback paths, Prowlarr routing keys, Arr roots/download categories and Seerr live request-provider profiles are checked. Configuration or playback tasks remain visible as incomplete. HTTP fixture port overrides are compiled only into the separate development build; they do not exist in the shipped executable.

Native media exit 3 means remaining setup, exit 2 means reported failed checks and exit 1 means runtime/guard failure. Only exit 3 is a successful incomplete timer run; runtime refusal must remain a failed systemd unit.

Phone alerts require curl/system CA certificates and a configured alerts topic. Read [NOTIFICATIONS.md](NOTIFICATIONS.md).

The server settings backup, and starting Samba again after it, use `host-snapshot` and `host-resume`; the Python host-recovery tool runs only on demand. See HOST-BACKUPS.md.

Docker and LAN gateway startup guards use native `storage-guard` and `gateway-guard`. Setup asks the runtime the same drive check (`check-drives`) instead of keeping its own.

## Storage workers

`music-backup --config /etc/nekoserver-backups/storage.json` runs the native versioned music backup from the apps drive to the media drive. The nightly timer is installed by `music_backup` (included by the music/full profiles and the media profile). `music-recovery.py` is an ad hoc inventory verification/restore tool. `hdd-policy` accepts a guarded `server_os` policy object with `idle` plus `hdd_idle_minutes`, alongside `keep_spinning`; see SERVER-OS.md. Photo preservation and monthly recovery read Immich's originals from the drive the settings name (`"locations"`).
