# How NekoServer is tested

This is the standard every release follows. The description of the test rig (the virtual
machine and the WSL distros) is as of 1.0.0; what each Linux was tested on for 2.0 is in
[SUPPORT.md](SUPPORT.md#linux). This page names the fixed user journeys, the safety rules, the controlled failures, the fixtures, the
record format and the release gate report. The filled-in journey records are in `tests/journeys/`, the
coverage map for the last release in `tests/COVERAGE-MAP.md`. Code references are given
as `file:line` as of the commit this file ships with; test names are stable, line numbers
drift.

## The tiers

**CI tier (on a pull request, and by hand).** `.github/workflows/ci.yml` runs when a pull
request is opened, reopened or marked **Ready for review**, and by hand (`workflow_dispatch`)
for any other commit. It is not started by a plain push, so a commit pushed to an open draft
is checked by starting the workflow by hand. It runs the Python suite
(`python -m unittest discover -s tests`), the restore tool's tests on Python 3.8, the browser
tests (Chromium, `.github/browser-tests/run.sh`), `cargo test --locked`, rustfmt and clippy
in `runtime/`, the runtime builds, ruff, Prettier, shfmt, and `docker compose config` on every
file in `compose/`. `.github/workflows/real-apps.yml` (**Real apps**) starts the same way and
runs real app containers (Jellyfin, Sonarr, Seerr, Bazarr and Prowlarr). Its **Setup for real**
jobs run `install.sh` itself on a runner, answered at a terminal by `lab/at_a_terminal.py`: a
fresh install of this release, and upgrades from the earlier releases the workflow's `from` list
names (v1.2.5, v1.2.8, v1.2.10 and v2.0.0-rc.13; installed at a terminal, then upgraded without
one, as from the dashboard). `lab/real_setup.py check` then wants every step finished, Byparr running, every
recommended source in Prowlarr (the Cloudflare ones through Byparr) and the apps connected.
Both kinds of job then run `lab/real_setup.py monthly`: the monthly check started by its own
unit (`nekoserver-maintenance.service`, its clock set to the night by a drop-in for that run),
which must pass with every app set up in its snapshot and each app's restore test passed.
The fresh install also runs `lab/real_remove.py media_music` before it (and `real-home`
`lab/real_remove.py media_photos`): the app is removed as the Add apps page does it, its service
killed half way and carried on by `nekoserver-remove-resume.service`; the other apps, their logins
and the nightly backup must work without it, no file of it may be gone, and added again it must
take the login it had. The media profile has no step for Tailscale, so the removal must not run one;
the add runs the full profile, and only its Tailscale addresses may wait for a sign-in.
Two of these jobs, from v1.2.10 and v2.0.0-rc.13, first try the upgrade with a release whose
last step fails (`lab/dashboard_upgrade.py --fail-late`), with a settings backup cut off before
it: `lab/real_setup.py way_back` then wants the older release back by its own setup, every saved
login accepted, Bazarr stopped and a true message, before the upgrade is tried again.
Its **a failed upgrade that cannot be undone at once** job (`real-way-back`) installs this release and
offers it a made-up next one that fails and leaves a container on Sonarr's port
(`lab/dashboard_upgrade.py --blocks-port`), so going back fails the first time. When the container is
NekoServer's own, the second try must put the server back by itself (`lab/real_setup.py healed`). When it is
someone else's, the upgrade must stop after the second try, leave that container alone and say so on the
dashboard (`stopped`); the command it gives must then put the server right (`finished_by_hand`).
Its **Setup for real (photos, files and music)** job (`real-home`) is a fresh install, at a
terminal, of a person who chose Photos (Immich), Personal files (Nextcloud) and Music
(Navidrome, without finding and downloading) on one disk; `lab/real_home.py` says what it
checks. `check` proves, for each of the three apps, that its containers run, that its health
address answers as the app (Immich's ping, Nextcloud's `status.php` installed and not in
maintenance, Navidrome's ping), and that the login setup saved for it signs in (the weekly
update's own check, `account_setup.signs_in`; Navidrome's listening account too). `backup` makes a
Navidrome playlist and uploads a file to Nextcloud, runs the nightly app backup by its own
unit (`nekoserver-app-backup.service`), and restores it into new folders: the app settings
with `app-recovery.py restore`, as the recovery menu runs it, and Nextcloud's nightly backup
with the functions setup brings Nextcloud back with (`nextcloud_restore.py`; nothing restores
it into a new folder for a person). The playlist must be in the restored Navidrome database
and the file's row in the restored Nextcloud database. Then `lab/real_restore_page.py` asks the
dashboard for what the Restore page asks for: it uploads a photo to Immich, has the photo copy
made by its own unit, chooses a dashboard PIN (setup answered with Enter leaves none), and restores every photo, that one photo and Navidrome's settings into new
folders, each compared with the original. Without the PIN, and while another task runs, it must
be refused, and no photo's name may be in the services' logs. Then `lab/restored_nextcloud.py` makes
Nextcloud what it is on a server rebuilt after everything was lost: its accounts are the
earlier server's, and the administrator the settings name is not one of them. The monthly
check must pass like that, setup run again must take the real name into its settings without
making Nextcloud's container again, and the health check's script is tried with each kind of
administrator and each way it can fail. The job does not prove: the bytes of a
person's Nextcloud files or Immich's photos coming back (neither is in the nightly backup:
the weekly USB copy and Immich's own snapshots hold them, and a runner has no USB drive), a
restored app started and used, Nextcloud brought back in place on a new apps drive, Nextcloud's
password files sealed for a backup key (setup at a terminal makes none, so they stay in
`data.tar`), setup finding the Immich and Nextcloud releases itself when GitHub's limit for
the runner's shared address is nearly used up (the lab then pins the releases setup would
find, looked up with the job's token), an upgrade with
these apps, or the gateways, Tailscale and Samba (not in its steps).
`lab/immich_upgrade.py fresh` and `no-cache` also want Immich 4 there with its cache folder
made by NekoServer, and that folder left out of the monthly snapshot.
Its **Immich 3 to Immich 4** job (`real-immich-upgrade`) sets up a server on the newest Immich 3
and puts photos in an album (`lab/immich_upgrade.py` says what each step checks). The update
check must find Immich 4 and leave Immich 3 running. Then Update now is made to fail after the
database was really upgraded (a photo file changes while the new Immich is checked): Immich 3
must run again on PostgreSQL 14 with every photo and the album, and nothing may try again by
itself. A second Update now must end with Immich 4 and the same photos. It does not prove: a
large library or database, a power cut during the upgrade, or a drive that fills up.
Its **Synced computers after a
restore (Nextcloud)** job (`real-sync`) sets up the same server and keeps a folder the same as
Nextcloud with Nextcloud's own command-line client (`lab/synced_computer.py`). The files on that
computer must stay when the media drive is replaced by an empty one and setup runs again, and
when setup's Nextcloud step brings Nextcloud back from a backup older than they are. It does not
prove what a phone does, or the desktop client's windows.

Before a commit is handed in, CI's steps are run
locally with CI's own versions (ruff 0.16.8, the pinned Rust). Everything here simulates the
hardware. It holds the unit suites, the golden-file tests (the setup window and dashboard
page harnesses `tests/setup_window_harness.mjs` and `tests/dashboard_harness.mjs`, the
fixtures under `tests/fixtures/`) and the safety-rule tests listed below. Nothing in this tier
may need root, a drive, a VM or the network.

**Release gate (the rig, once per release candidate).** It runs outside the repository, on
the rig:

- The **NekoDebian VM** (Hyper-V; Debian 13 with a desktop; virtual SSD, HDD and USB disks).
  It is started from checkpoints: `clean-debian13-desktop` for a fresh install, the previous
  release installed with test data for the upgrade, and an `installed-<commit>` checkpoint of
  each installed state, so a drill starts from where the last one left off rather than from a
  new install. It is the only machine with drives to replace and a restart, and the only one
  for the Debian and Ubuntu family.
- **One WSL distro per Linux family**: Arch, Fedora, the RHEL family (AlmaLinux) and openSUSE.
  Each runs a fresh install with the recommended answers, the nightly app backup started by
  its own unit, and a restore of app settings. WSL cannot prove anything about drives (no
  drive of its own to pull or replace), restarts, or Tailscale sign-in. Its known artifacts are
  set right on the rig before a run and are not NekoServer bugs: `/` is a private mount, so
  run `mount --make-rshared /`, and Docker's iptables chains are shared between distros, so
  restart Docker. A test that does not depend on the distro runs on one distro only.

The stages, in order:

1. The upgrade from the previous release's installed checkpoint (J08).
2. A fresh install from the clean checkpoint (J01), and a checkpoint of it.
3. The recovery drills on installed checkpoints (J09): both data drives lost, the apps drive lost,
   the media drive lost, and the restored data opened in the apps.
4. The on-purpose interruptions (S04, F03): a backup, a restore and an upgrade cut off part
   way.
5. A failed update rolled back (J07), the release channels (J08), and the uninstaller with a
   drive missing.
6. A restart (every installed layout).
7. The distro subset on the WSL distros.

A failed stage is fixed, covered by a unit test, and rerun from its checkpoint; the whole gate
runs again on the final commit. The rig scripts live outside this repository; the coverage
map names the findings row of each run instead.

**Lab (before a release, when the code it covers changed).** `lab/nas_lab.py`: the iSCSI
interruption tests, which need a kernel with iSCSI and a VM; run by hand as root.

## Sealed off from the real computer

The Python tests never touch the computer they run on. They pass the same way on CI's
runners, on a developer's laptop and on a PC that runs NekoServer itself, and they never
change that NekoServer. A test does not start the real systemctl, docker, mount or a package
manager, does not write under `/etc`, `/srv`, `/mnt`, `/usr` or `/var/lib`, and does not
depend on what this computer happens to have: its drives and mounts, its graphics, its
desktop, its Tailscale account, its systemd units, whether sudo is installed, or where
`TMPDIR` points. Each of those is given to the code under test as a stand-in instead: a
`mock.patch`, a temporary folder, or a small stand-in program the test writes into its
temporary folder and puts first on `PATH`.

A guard stops a test that tries anyway. Every test file imports `tests/real_computer_guard.py`
first of all (a test in `tests/test_real_computer_guard.py` checks that each one does). For
the whole run, the guard checks every program a test starts and every file it writes:

- Starting systemctl, systemd-run, docker (and docker compose), runuser, mount, umount,
  semanage, semodule, setsebool, apt, apt-get, dnf, pacman, zypper, sudo or doas stops the
  test at once, with the whole command in the message. The guard also looks past `env`, `nice` and
  `timeout`, and into `sh -c` and `bash -c` command lines. A stand-in of the same name in the
  test's temporary folder or in this repository is let through. So is `docker compose config`,
  which only reads and checks a compose file and never talks to Docker itself.
- Writing, creating, removing or renaming anything under `/etc`, `/srv`, `/mnt`, `/usr` or
  `/var/lib` stops the test at once, with the path in the message.
- Everything else runs as usual: python3, node, git, `bash -n`, the coreutils, and reading
  any file.

The guard lists the dangerous programs rather than the harmless ones: the tests start many
harmless programs, and a list of those would have to grow with every new test, while the
programs that change a system are few and known. The test stops with
`TouchedTheRealComputer`, which the code under test can't catch with `except Exception` and
carry on. Add a program to the guard's list when NekoServer starts using a new one that
changes the system.

## Leaving alone what is not NekoServer's

A job that copies, moves or deletes may reverse or replace only what it made itself; anything
whose ownership it cannot prove stays as it was. `tests/foreign_files.py` checks that from the
outside, the same way for every job:

- `Sentinel.plant` puts the owner's files, a folder with a file in it and a link at the top of
  each place a job works and one level down, and under names that collide with the job's own
  (its new copy's folder, say). `assert_untouched` checks each one is still there with the same
  bytes, mode and inode, and that no link was followed.
- `assert_unchanged_when_said` lets a result say "Nothing was changed" or "unchanged" only when
  the whole tree is as it was before.
- `every_step` runs a job once per step with a failure at that step, and again with a power
  cut there followed by the start's repair, lets the owner add files, then tries the job again.

It is used today for `migrate.py`'s drive move (`tests/test_migrate_own_copy.py`), the Drives
page's move (`tests/test_storage_jobs_owned.py`), the undo of a move and a move back
(`tests/test_storage_undo_owned.py`) and setup's NAS check. Steps over `os.rename`, `os.unlink`
and `os.rmdir` stop a job in the middle of a rename loop or of a folder's delete, not only
between its own functions. A new job that deletes,
or a change to one, gets such a test.

## The fourteen user journeys

The same fourteen journeys are run for every release (J10 to J14 since 0.50.0). Each has a record in
`tests/journeys/<ID>-<name>.md` in the standard format below. A journey passes only when
every expected result below is seen, not when a command exits 0.

**J01 Fresh installation with default settings.** A blank PC (the VM from its clean
snapshot, three blank drives), the README steps, `sudo bash install.sh`, the first page as
it comes, **Install selected apps** (in the terminal: `yes`), Enter at every question after
it, the phone confirmed. Expected: the finishing screen says `Setup complete`
and `Done: 34 of 34 steps.` (the count is the installer's plan, `wizard.finishing_screen`:
34 on the VM with the apps drive, the media drive and the USB drive in 1.0.0, and 33 of 34 while the phone
step waits),
then `Setup complete. The nightly backups, the weekly app updates and the monthly backup check`
`are scheduled.`, the line `Dashboard:          http://127.0.0.1:8787  (on this server)` and `Dashboard PIN:      set`.
The timers hold the template's times (`config.json` `backup_times`: 04:15, Sun 03:00,
02:30, placed by `neko_common.job_times`): `nekoserver-music-backup.timer` 03:45 (only
when the music backup is on), `nekoserver-app-backup.timer` 04:15,
`nekoserver-host-backup.timer` 05:15, `nekoserver-immich-db-backup.timer` Sun 02:15,
`nekoserver-photo-backup.timer` Sun 03:00, `nekoserver-maintenance.timer` the 1st at
02:30, `nekoserver-updates.timer` Wed 02:30. The first checkup prints `done` under each
backup and `Checkup: N checks passed.` with no `Needs attention:` line; the reports
`/srv/nekoserver/reports/jobs/{applications,host,database,external}.json` say
`"status": "pass"` and `reports/acceptance/latest.json` has every automatic check at
`pass`. The dashboard's backup cards read `Completed`. Evidence: the terminal log, the
finishing screen, `systemctl list-timers 'nekoserver-*'`, the report files, a dashboard
screenshot. Cleanup: the VM goes back to the post-install snapshot.

**J02 Installation with optional features disabled.** The TV, phone alerts, outage
warnings and Nextcloud switched off on setup's first page (the window's switches, or each
line's number in the terminal). Expected: `"wanted": false` under each in `my-config.json`; no
`nekoserver-notifications.timer`, `nekoserver-heartbeat.timer` or Nextcloud container;
those steps count as done, so the finishing screen still says `Setup complete`;
the first checkup runs only the backups whose timers are enabled; the dashboard has no
Nextcloud card and its checklist asks for no Nextcloud restore test. Evidence: the
settings file, `systemctl list-timers`, `docker ps`, the checklist. Cleanup: snapshot.

**J03 Skip a step, close setup, then resume.** Finish this step later (or Ctrl+D) at the phone step,
Ctrl+C at a later waiting step. Expected: `install.sh` exits 1 (waiting, not 5 = a failed
step, `installer.py` `WAITING, STEP_FAILED`); the finishing screen says
`Setup isn't finished yet`, `Done: 33 of 34 steps.` (J01's count less one) and lists the phone step under
`Action required`; the setup window shows the same title and count. A step left for later says
`This step is left for later. To finish it, run  sudo bash install.sh  again. Your answers stay
saved.` `sudo bash install.sh` again asks no confirmed question again and ends `Setup complete`,
`Done: 34 of 34 steps.`
Evidence: both finishing screens, the state file, the window's `finished` event.

**J04 Switch between browser and terminal answers.** One question answered in the window,
the next in the terminal, then the backup-times page in the window and a plain question
after it. Expected: whichever answer comes first counts, once; the window shows the
terminal's answer; after the page, Send still works for the plain question; a weekday
typed `sat` reaches the page as `Sat`; nothing is asked twice. Evidence: the terminal
log, the window's events (`setup_progress`), the saved answers.

**J05 Add or disable an app after installation.** Take one app out of `media.apps`, rerun
setup, put it back, rerun. Expected: the removed app's container is stopped and its files
kept; the app health checks and the dashboard follow the list; Prowlarr's and Seerr's links to
it are taken away; the app comes back with its password step and appears again in the
health report. Evidence: `docker ps`, the dashboard's app list, the credentials file's
keys (never its values).

**J06 Change backup times through full and partial setup.** A full run with new answers
(say 23:00, Mon 01:00, 03:30), then `sudo bash install.sh --module host_backup --apply`.
Expected: setup says which jobs move before saving; the timers read music 22:30, app
23:00, host 00:00, Immich database Mon 00:15, USB copy Mon 01:00, monthly the 1st at
03:30, updates Wed 03:30; a rerun lists those times and Enter logs `Backup times kept:
...`; the partial run asks nothing and says `Only a full setup run
(sudo bash install.sh) changes the backup times. This run keeps ...`; the witnessed restore
results on the dashboard are marked outdated after a change. Evidence: `systemctl cat`
of each timer, `backup_times` in the settings, the log lines.

**J07 Update one app, fail its update, and roll it back.** An update night (or **Update
now**) with one app's new image made to fail its health check, and once more with
the service stopped in the middle. Expected: a snapshot with `manifest.json` under
`backups/updates/` exists before any image changes; the rollback puts back the images
and config files that run saved; the app answers at its old version; the report says
`fail` with a sanitized reason and that it tries again next week; after the stop,
`nekoserver-maintenance-resume.service` reads `/etc/nekoserver-backups/maintenance-resume.json`
and finishes or rolls back; the journal is gone when it ends. A weekly update that was
undone is shown on the dashboard as a warning, `Weekly app updates: an update was undone,
and the app runs as before`, with the reason in one sentence, never as `Urgent`; an app left broken
after another app's update was undone that night makes the night a failure. The update
stays pending, and **Update now** with nothing made to fail installs it. The 1.0 round's
drill: pin one app (Prowlarr) to its previous build, start its **Update now**, and kill the
new image's container while it is checked. Evidence: the report, the journal before and
after, `docker image ls`, the app's version page, the dashboard's alert.

**J08 Upgrade NekoServer from an older installation.** The previous release installed with
test data (the VM's checkpoint of it; 0.52.3 for 1.0.0), then the new release's
`sudo bash install.sh` (or the dashboard's upgrade) to the release under test. Expected: the
first page reads `Review this NekoServer upgrade` and `From <old> to <new>`; the saved
answers are kept; the older release's kept copy stays in its own folder under
`/srv/nekoserver/installer/releases/`; the upgrade runs the profile the server was set up
with; every installed service runs the new release; the dashboard answers with the new
version and no alert; the settings keep each job's own time (a server from before 0.48.0
has no `backup_times`); `/etc/nekoserver-backups/upgrade.json` is removed at the end; the release channel in the
settings is kept. With the check made to fail: the release you had is put back and
checked. An upgrade from a release older than the previous one (0.47.9, say) is still
wanted, and was not run in the 1.0 round. Evidence: the upgrade log in
`installer/upgrades/`, `systemctl show` of the services, `maintenance.nekoserver_channel`
in `my-config.json`, the dashboard.

**J09 Replace a drive and restore onto a separate system.** Test data in the apps (a few
photos and an album in Immich, a file in Nextcloud, a short film, a changed app setting),
then the nightly backup, the monthly snapshot and the weekly USB copy. Three drills, each
from that installed checkpoint:

- **Both the apps drive and the media drive lost** (a new system drive, new blank SSD and HDD, a copy of
  the old USB drive): a fresh install, then RECOVERY.md "Both the apps drive and the media drive are lost"
  and the recovery menu (`sudo bash install.sh --recover`): the photos, the Immich
  database copy, the password list, the app settings from the USB copy (the weekly USB
  copy carries the newest app settings since 1.0.0, sealed for the backup key and opened
  with the old server's backup password), the Nextcloud database by RECOVERY.md's steps,
  and the Nextcloud files.
- **The apps drive lost**, with Nextcloud on: setup on the new SSD finds this server's own
  Nextcloud backup on the media drive (the newest of the nightly backup, which saves Nextcloud
  from the first night since 1.0.0, the weekly database copy and the monthly snapshot)
  and asks whether to bring Nextcloud back from the backup of that date, yes or no. Yes brings back its
  settings, program and database and leaves the files folder as it was; no keeps the
  refusal and changes nothing.
- **The media drive lost**, with the photos on it: setup on the new HDD, the photos restored from
  the USB drive through the menu and copied with the menu's own command, then setup again,
  which makes Immich's other folders so that Immich starts.

Expected: every restored file matches its checksum (the menu says `checksums matched` or
`checksums verified`); restores go into a new folder only and are checked against
`.neko-ledger.json`; a verified file that is missing stops the restore and is named; a
replaced drive is never used in the old one's place by itself: setup says the old drive is not
connected and asks for the new one on its storage page, and a replacement drive
keeps nothing of the old one. Then the restored data is opened in the apps: the photos and
the album in Immich with the old login, the Nextcloud file read back and a new upload
taken, the film in Jellyfin's library, the changed setting back; and the next backups run.
Evidence: the checksum comparison, the menu's output, the apps' pages, the next backups'
reports.

**J10 Installation without the media apps, then with them.** Photos, Films and shows
and Music switched off on setup's first page on a blank PC, then on at a later run, then
off again with test data in the apps. Expected: with all three off,
a `false` for each group under `"media_apps"` in `my-config.json`, no container, timer,
dashboard tile, address, shortcut, login, checkup check or recovery-menu entry of
Jellyfin, Seerr, the apps that find and download, Immich or Navidrome, and
`Setup complete` all the same; the app and music backups show as switched off,
never overdue; on at a later run installs them as J01 does; off on a server that has them
stops them and every file of theirs is byte for byte the same. With **Also find and
download new ones** off inside a card, Jellyfin (or Navidrome) is installed alone.
Evidence: the settings file, `docker ps`, `systemctl list-timers`, the dashboard,
checkdata.py. Cleanup: snapshot.

**J11 The media drive and the backup drive as folders a NAS shares (NFS).** An NFS
server on the test network with a good media export, a good backup export and one with
root squash. Expected: setup says what the NAS offers and lists its exports; the
squashed one is refused with the reason and what to change, with nothing mounted or
saved; the good ones are tried out, the media folder gets its `/etc/fstab` line
(`_netdev`, `nofail`, automount) and the apps run on it; the weekly copy mounts the
backup folder, passes and unmounts it; with the server stopped the server still starts, and
once it answers again the folder is mounted and the apps start by themselves. Evidence:
the setup log, `/etc/fstab`, `findmnt`, `external.json`, the journals of the NAS check
and drive return. Cleanup: snapshot, the NFS server stopped.

**J12 A server with one drive.** The VM with no drive besides the system drive (the drive Linux runs from),
Photos alone, the terminal only. Expected: the storage page recommends the system drive
for the apps and for the media and backups, and says first what that means; the two
parts are the folders `/var/lib/nekoserver/apps` and `/var/lib/nekoserver/media`, each
with its own `/etc/fstab` bind line, and the system's own lines are as they were; the
room of the one disk is counted once; the USB backup drive is **None for now**, saved, and
no weekly USB job exists; the backups being on the same disk as the apps is said once;
the server restarts into a running server; the nightly backup holds an uploaded photo; the
uninstaller removes its own lines and folders and leaves the system's `/etc/fstab` lines
alone. Evidence: the terminal log, `/etc/fstab` before and after, `findmnt`, the
settings' drive records, `systemctl list-timers`. Cleanup: snapshot.

**J13 Films, shows and music you already have (a folder shared over NFS).** A Linux
box on the test network sharing folders of films and of music over NFS, mounted on the
PC, and given at "Do you already have films, shows or music that this server should
use?". Three ways, each with its own folder: (a) used where it is; (b) used where it is
with **Save new films here too?** (or music) yes, on a writable and on a read-only export; (c) copied
into the NekoServer library. Expected: each folder is read as the apps' account before
it is accepted, and one that account cannot read is refused with who and where to fix
it; nothing of the person's is changed in any of the three; (a) the folder is bound
read-only into the library at every start, waiting for the share, Jellyfin has a library
at it and shows the films, Navidrome has a second library and plays a track; (b) Radarr
and Sonarr list the person's folder as a root folder, a request made in Seerr lands
there, the download is gone from the library's downloads afterwards, and the read-only
export says why and asks for another place; (c) setup says what the copy will do, the
files are in the library afterwards and the share is unchanged; with the share away the
PC starts, nothing is written into the empty folder, and the other apps run. Evidence:
the setup log, the placement table in the settings, `/etc/fstab`, `findmnt`, the
libraries in Jellyfin and Navidrome, Radarr's root folders, a file list of the share
before and after. Cleanup: snapshot, the NFS server stopped.

**J14 A group's apps installed on a drive of their own.** The VM with a spare local
drive besides the apps drive and the backups' drive; on the storage page Films and shows
is installed on the spare drive. Expected: the review names that drive; each app's
settings folder there is mounted at its usual place by a line in setup's own block of
`/etc/fstab`; the nightly app backup holds those apps' settings; the monthly snapshot
holds them; an update of one of them made to fail is rolled back, its settings as they
were, on that drive; the dashboard has a card for the drive; with the drive detached the
PC starts, Docker runs, that group's apps write nothing on the apps drive, the other
groups run, and every backup job stops with the app named; setup run then says what to
do about a lost drive; the uninstaller leaves no line of the block in `/etc/fstab` and
unmounts the drive. Evidence: the review, `/etc/fstab`, `findmnt`, the app snapshot's
manifest, `tar -t` of the monthly snapshot, the rollback's log, the dashboard, the
journal with the drive away. Cleanup: snapshot.

## A mirror names the drive it lost

By hand, when the code of `known_drives.rs`, `mirror_words.rs` or `bays.rs` changed. A virtual machine whose disks have a model and a
serial number (set in the machine's settings), once with an mdadm RAID1 and once with a Btrfs
RAID1 as the media drive, and a spare disk. Run it in this order:

1. The mirror whole: the Drives page lists both disks under **Mirrors**, and
   `/var/lib/nekoserver-drives/known.json` holds them, readable by root only.
2. One disk detached while the server runs, and something written on the mirror. Expected within
   a few minutes: the alert, the phone alert and the mirror's card name that disk by its serial
   number, and the other one as the one to leave in.
3. The same again from the snapshot, but with the server off while the first disk is detached, so
   that the kernel names shift. The same disk is named.
4. The spare added from the page. While it is filled, the old disk is still named, and the note is
   unchanged. The result names both disks. Once the mirror is whole, the note holds the new one.
   Then the other old disk is detached: that one is named.
5. The power cut while the spare is filled: after the start the failed disk is still named.
6. A server of an earlier release whose mirror has already lost a disk, upgraded: no disk is named
   as failed, and the one that works is listed.
7. An mdadm mirror with a spare of its own: the spare takes over, and the failed disk is named.
8. Two disks with one serial number: no disk is named, and the working one is told by its port.

`tests/mirror-loop-tests.sh` (as root) checks on real arrays that Linux still shows what the note
is made from. The rest needs real hardware, and nothing else proves it: a bay's light (that only the right bay
blinks, that it stops after 30 minutes, after a restart and when the rebuild starts, and that
**No** takes the button away); what a USB case gives as its serial number, awake and asleep; and
that the serial number shown is the one on the label, for each brand at hand. Evidence: the alert, the
phone's message, the page, the note before and after, `cat /proc/mdstat` or `btrfs filesystem show`.
Cleanup: snapshot.

## A drive that is broken or lost

By hand, when the code of `broken_drive.rs`, the page about a broken or missing drive (`app.js` renderBroken) or setup's storage page changed. A virtual
machine with an apps drive, a media drive, an Extra drive and a USB backup drive, each with a model
and a serial number, with Immich, Nextcloud and planted files, after a weekly USB copy:

1. The media drive detached while the server runs. Expected within a few minutes: the alert and the
   Drives page have **This drive is broken or lost…**, also without the PIN. The page names the disk,
   starts with the cable, lists the kinds that were on it with their size from before, and calls the
   USB copy *last finished on* its date.
2. The disk attached again and the server restarted: the page says that nothing has to be done, and
   `/var/lib/nekoserver-drives/lost.json` names no drive.
3. The media drive destroyed. **Check these backups** with the USB backup drive attached, then
   detached: the page says *Checked* only with it, and its date is the one the Restore page shows.
4. A new disk put in with setup in a terminal instead of from the page. The page and the Drives page
   still offer the way to the files.
5. The Extra drive destroyed: with the backups on it (the page offers the new disk, and the next nightly
   backup is on it), with an app's settings on it (the page leads to setup), and with only a folder from
   the Media folders page (it is given up on the dashboard).
6. The apps drive destroyed: the page opens, says that its records are away, and gives the date of the
   newest nightly backup on the media drive.
7. The same as 1 with a Family Nest: the date is the one of the newest backup that has the folder in it,
   also after a night without the drive.
8. A drive over two disks without a second copy, one of them detached: the page names that disk.

Real hardware is needed for a USB disk that hangs instead of vanishing. Evidence: the alert, the page at each step, `lost.json`, setup's log, the
comparison of the planted files. Cleanup: snapshot.

### A new drive in the lost one's place, and the files back

By hand, when `lost_drive.py`, `lost_files.py`, `disk_contents.py`, `restoring_list.py` or the Nextcloud
step changed. `sudo bash tests/storage-loop-tests.sh` (CI job *Drives (loop devices)*) runs the real erase,
mounts and copy with the server stopped at each step, with setup and Docker faked. What only a whole
server shows is below. The machine is the one above, with shared Nextcloud links, an Immich album, a spare
disk bigger than what comes back, one that is too small, and an earlier USB backup drive the settings no
longer name. Take a snapshot first, and compare every planted file by its checksum.

1. The media drive destroyed, the USB backup drive connected: the whole page, from the alert to *Your new
   drive is ready*. Immich opens with its albums. Nextcloud is closed from the press until its files are
   back (its address does not answer, `docker ps` shows none of its containers), also after a restart and
   after `sudo bash install.sh` in between. Then it opens, and the shared links are tried: whether they
   still work is written down, not promised.
2. The Extra drive with the photos destroyed, the copies on the media drive. The new drive is d3 again.
   Then the same with the music.
3. The same as 1 from a Family Nest. While files are missing, the nest's card says that its backups wait.
4. The power cut in the erase, in setup, in the copy, in the rename, and between two kinds of files. After
   each start the page goes on without a press, or offers the disk again when the erase had not finished.
   The disk is never erased a second time by itself.
5. The USB backup drive pulled during the restore: the page says so. Connected again, **Retry** goes on.
6. The old drive connected again, once during the work and once after it: nothing is written on it (compare
   an image of it from before), its card says that it was replaced, **Use this drive** adds it as an Extra
   drive, and erasing it needs the tick.
7. The disk that is too small and the earlier USB backup drive chosen: both refused, both unchanged.
8. The apps drive destroyed: the page is reachable, true, and has no button that changes a drive.
9. A move cut off half way, then its drive lost for good: one press ends the move and replaces the drive.
10. An encrypted drive, a drive over two disks, and a disk with an empty XFS filesystem as the new one.

**With a real desktop client.** Nobody has done this yet, and the tests cannot stand in for it. Two
computers with Nextcloud's desktop client, synced. One of them is offline when the media drive is
destroyed, and has files that are newer than the last weekly USB copy, a new file, and a renamed folder.
First with setup alone (`sudo bash install.sh` with the new disk, nothing restored yet), then from the
snapshot with the page. Both computers stay on through the whole restore. Expected with the page: the
clients say that the server is not available, no file goes from either computer, and once Nextcloud is
open, the newer files are offered or uploaded again. Then once more with **Start Nextcloud without these
files** and the sync not paused. `lab/synced_computer.py` does the first part with Nextcloud's
command-line client, which is not the same program. Evidence: a list of each computer's files with
their checksums before and after, the clients' activity lists, and setup's log.

Real hardware is needed for a USB disk pulled for good, and for a disk that is failing or hangs. Evidence:
the page at each step, `restoring.json`, `places.json`, `/etc/fstab` before and after, the job's setup logs
(`/etc/nekoserver-backups/storage/setup-*.log`) and the comparison of the files. Cleanup: snapshot.

## The eight safety rules

Each rule holds across many tests. The invariant is stated for NekoServer, with the
code that enforces it and the tests that already assert it. A new test that touches a
rule names its ID in a comment. Rust tests are in `#[cfg(test)]` blocks of the file named.

**S01 Missing storage never redirects writes onto the system drive.** Every backup job runs
with the guard file setup writes, `/etc/nekoserver-backups/storage.json`
(`backup_guard`, `native_runtime.py:311`). The runtime's `guard_data`
(`runtime/src/backup.rs:2842`) refuses a job whose `data_mount` is not the mounted drive
with the identity the guard names, and `execute_keeping` (`runtime/src/backup.rs:2726`)
stops with `The apps drive is not connected` when nothing is mounted there. Tests:
`the_ssd_check_refuses_the_right_drive_with_the_wrong_subvolume` (runtime/src/backup.rs:8216),
`nothing_is_locked_or_resumed_on_the_wrong_drives` (runtime/src/backup.rs:5241),
`guard_config_does_not_allow_root_mount` (runtime/src/startup.rs:437),
`test_the_ssd_data_root_is_never_set_without_the_drive_guard` (tests/test_setup_flow.py:372),
`test_a_restore_never_writes_onto_the_system_disk_when_the_hdd_is_missing` (tests/test_wizards.py:1544),
`test_repair_never_writes_onto_another_drive_at_the_hdd_folder` (tests/test_wizards.py:1213),
`test_nothing_is_written_while_the_ssd_is_not_mounted` (tests/test_upgrade.py:940),
`the_answer_is_never_written_where_the_ssd_is_missing` (runtime/src/system_check.rs).

**S02 Wrong UUID, subvolume or NAS identity blocks the operation.** Drives are mounted by
UUID only (`modules/storage.py:35`), two devices with one UUID are clones and stop setup
(`CLONED`, `modules/storage.py:77`; `pool_members`, `modules/storage.py:192`); the runtime
checks UUID, filesystem type and Btrfs subvolume together (`guard_data`, above); a NAS
disk is known by its WWN and refused without one (`modules/network_storage.py:652`); a
folder a NAS shares over NFS has no UUID and is known by its address, from which setup
and the runtime make the same identity (`identity`, `nfs_exports.py`; `nfs_identity`,
`runtime/src/common.rs`), so another folder mounted in its place is refused like another
drive, and it is never the apps drive.
Tests: `a_btrfs_subvolume_is_part_of_the_drive_identity` (runtime/src/backup.rs:4905),
`the_subvolume_is_checked_the_same_with_or_without_findmnt` (runtime/src/backup.rs:4574),
`test_a_cloned_btrfs_drive_is_not_taken_for_a_pool` (tests/test_setup_flow.py:547),
`test_two_clones_of_one_drive_still_stop_setup` (tests/test_setup_flow.py:593),
`test_a_folder_of_an_ext4_drive_mounted_there_is_refused_not_saved_as_a_subvolume` (tests/test_storage_identity.py:82),
`test_a_nas_disk_that_shows_no_wwn_is_refused_as_the_runtime_refuses_it` (tests/test_network_storage.py:619),
`test_a_drive_on_another_nas_disk_than_the_settings_name_is_refused` (tests/test_migrate.py:463),
`test_a_subvolume_the_settings_name_is_never_swapped_for_the_mounted_one` (tests/test_migrate.py:362),
`test_the_wwn_check_looks_at_the_mounted_device_not_the_uuids_link` (tests/test_wizards.py:1799),
`a_folder_the_nas_shares_is_checked_by_its_address` (runtime/src/backup.rs:4800),
`test_its_identity_stands_in_for_a_uuid_and_is_the_runtimes` (tests/test_nfs_storage.py:53),
`test_what_is_mounted_is_checked_by_its_address` (tests/test_nfs_storage.py:606),
`test_the_apps_ssd_is_never_a_shared_folder` (tests/test_nfs_storage.py:533).

**S03 Failed inspection never means "safe", "empty" or "healthy".** `lsblk_row`
(`modules/network_storage.py:396`) raises when lsblk fails, answers unreadably or lists no
disk, and `listed_disks` (`modules/network_storage.py:652`) then stops setup with `LUN n
could not be inspected`. The finishing screen counts a step with no record as `missing`,
never as done (`wizard.py:430`); a backup that left no report is `fail` (`first_checkup.py:39`);
a dashboard check that could not run turns `stale`, never stays green
(`runtime/src/collect.rs:1348`); the Tailscale step and its acceptance row are never a pass
while the HTTPS addresses do not answer with a trusted certificate (`gateway_tools.https_problem`,
B-0482-01). Tests:
`test_a_missing_certificate_ends_the_step_as_needs_setup_with_the_reason` and
`test_matching_routes_whose_addresses_do_not_answer_are_not_a_pass` (tests/test_tailnet_certificate.py),
`test_a_lun_that_cannot_be_inspected_stops_setup_instead_of_passing_as_empty` (tests/test_network_storage.py:263),
`test_a_failed_checkup_is_never_ready` (tests/test_wizards.py:376),
`test_the_finishing_screen_judges_against_the_templates_steps` (tests/test_setup_flow.py:1080),
`test_a_pool_whose_layout_cannot_be_read_counts_only_its_smallest_drive` (tests/test_setup_flow.py:444),
`a_restart_check_that_cannot_answer_is_not_known_never_not_needed` (runtime/src/system_check.rs),
`a_check_that_could_not_run_since_the_last_report_makes_it_stale` (runtime/src/collect.rs:3066),
`an_unreadable_journal_is_reported_not_taken_for_absent` (runtime/src/control.rs:2571),
`a_refused_stop_is_never_taken_for_a_stop` (runtime/src/nas_watch.rs:480),
`heat_or_a_lost_sensor_means_full_speed` (runtime/src/fans.rs:868).

**S04 Interrupted work retains enough information to recover.** Every long job keeps a
journal under `/etc/nekoserver-backups/` with a boot service that reads it
(`runtime/src/shared.json` `recovery`: `app-resume.json`, `host-resume.json`,
`maintenance-resume.json`, `immich-resume.json`, `nextcloud-resume.json`, `upgrade.json`,
`immich-snapshot-resume.json`; `migrate.json` for a drive move). `needs_resume`
(`runtime/src/backup.rs:2879`) treats a report still saying `running` as work to finish;
the maintenance journal carries the drive identities and is used only when they match
(`runtime/src/maintenance.rs:1822`); the upgrade's record is written at each phase
(`upgrade.py:83`). Tests:
`a_resume_has_work_only_with_a_journal_or_a_cut_off_report` (runtime/src/backup.rs:4747),
`services_are_resumed_only_after_the_drives_and_the_lock_are_checked` (runtime/src/backup.rs:5290),
`a_written_snapshot_says_so_in_the_journal` (runtime/src/host_snapshot.rs:569),
`review_corrupt_journal_is_reported_and_retained_for_diagnosis` (runtime/src/control.rs:2661),
`test_a_cut_off_upgrade_is_put_right_at_the_next_start` (tests/test_upgrade.py),
`test_a_download_or_check_cut_off_part_way_never_leaves_the_record_behind` (tests/test_upgrade.py:560),
`test_a_move_cut_off_before_its_switch_whose_apps_ran_again_starts_over` (tests/test_migrate.py:575),
`test_after_a_cut_off_snapshot_the_hook_restarts_immich_and_clears_itself` (tests/test_install_order.py:1191),
`test_a_run_cut_off_after_copying_files_makes_the_menu_warn` (tests/test_restore_as_of.py:134),
`test_an_interrupted_recovery_finishes_at_the_next_setup_run` (tests/test_review_fixes.py:2692).

**S05 Backups verify their contents before being reported successful.** Every copied
file's SHA-256 goes into the ledger (`Ledger::record`, `runtime/src/ledger.rs:159`,
`.neko-ledger.json`) and a copy is published only when stream, disk and source agree;
the check results go to `reports/integrity.json` (`runtime/src/backup.rs:849`); a job that
left files out ends `partial`, never `pass` (`execute_with`, `runtime/src/backup.rs:2716`).
Tests: `a_copy_is_published_only_when_stream_disk_and_source_checksums_agree` (runtime/src/backup.rs:5348),
`hdd_usb_and_the_ledger_decide_which_copy_is_good` (runtime/src/backup.rs:5395),
`files_without_a_checksum_stay_unverified_until_two_copies_agree` (runtime/src/backup.rs:5446),
`a_stale_or_unrecorded_database_copy_makes_the_usb_backup_incomplete` (runtime/src/backup.rs:5209),
`a_recorded_checksum_is_never_replaced` (runtime/src/ledger.rs:384),
`test_app_snapshot_verifies_restores_and_catches_tampering` (tests/test_snapshot_restore.py:50),
`test_a_copy_that_reads_back_differently_is_refused` (tests/test_music_recovery.py:85),
`test_an_archive_changed_after_its_check_is_never_unpacked_or_marked` (tests/test_monthly_recovery.py:106),
`test_restored_files_are_checked_against_their_recorded_checksums` (tests/test_wizards.py:1003),
`test_a_restore_stops_when_a_verified_file_is_missing` (tests/test_wizards.py:1450),
`test_python_reads_the_ledger_the_runtime_writes` (tests/test_integration.py:1064).

**S06 Failed updates preserve a usable recovery path.** An app update snapshots
first and rolls back to that snapshot; a NekoServer upgrade keeps the previous release's
copy on the apps drive (`kept_release`, `upgrade.py:169`) and is refused without it
(`upgrade_held`, `upgrade.py:537`); the way back (`go_back`, `upgrade.py:613`) is checked
before it is called done, and runtime copies a 1.2 release's way back hid get their names
back (`show_hidden`). Tests:
`a_rollback_puts_back_only_what_its_run_saved` (runtime/src/maintenance.rs:6808),
`a_rollback_puts_back_earlier_images_docker_no_longer_has` (runtime/src/maintenance.rs:7615),
`rollback_with_encryption_restores_the_left_out_config_files` (runtime/src/maintenance.rs:6026),
`test_a_failed_setup_or_check_puts_the_release_you_had_back` (tests/test_upgrade.py:325),
`test_a_new_step_that_failed_puts_the_release_you_had_back` (tests/test_upgrade.py:384),
`test_putting_the_release_back_is_checked_before_it_is_called_done` (tests/test_upgrade.py:632),
`test_the_old_release_guard_lets_the_way_back_run_its_setup` (tests/test_upgrade.py:403),
`test_a_copy_hidden_by_a_cut_off_way_back_gets_its_name_back_when_the_record_is_closed` (tests/test_upgrade.py:772),
`test_this_release_finishes_an_earlier_releases_update` (tests/test_finish_update.py:87),
`test_every_older_release_reads_the_logins_this_one_saves` (tests/test_older_releases.py: the
published releases' own code, from their tags, asked about the files this one writes).

**S07 Passwords never appear in public reports or logs.** Every reason written to
`reports/` or shown on the dashboard goes through `sanitize` (`runtime/src/common.rs:883`),
which removes anything that looks like a password or key; saved app definitions are
scrubbed after an update; the password list is sealed before it is copied
(`seal_passwords`, `modules/photo_backup.py:413`); passwords travel on stdin or in a
root-only file, never on a command line; the setup window's event log keeps questions,
never their answers. Tests:
`failure_reasons_keep_the_cause_but_not_secrets` (runtime/src/common.rs:1270),
`a_run_that_failed_before_its_journal_keeps_no_passwords` (runtime/src/maintenance.rs:6106),
`scrub_blanks_passwords_in_every_saved_model` (runtime/src/maintenance.rs:6128),
`plain_data_archive_leaves_out_password_files` (runtime/src/maintenance.rs:6166),
`password_files_are_encrypted_and_open_only_with_the_password` (runtime/src/maintenance.rs:6244),
`setup_seals_a_password_list_before_the_first_monthly_snapshot` (runtime/src/backup.rs:7705),
`test_password_never_on_command_line` (tests/test_backup_secrets.py:256),
`test_a_chap_password_is_written_in_the_targets_settings_never_on_a_command_line` (tests/test_network_storage.py:193),
`test_instructions_show_address_and_username_never_password` (tests/test_phone_guide.py:52),
`test_the_qr_code_gets_the_password_on_its_input_not_its_command_line` (tests/test_show_login.py:97),
`test_questions_are_seen_while_they_wait_and_never_their_answers` (tests/test_setup_gui.py:86),
`test_the_pin_is_asked_twice_and_only_passed_to_the_runtime` (tests/test_dashboard.py:505).
A login shown at a sign-in step (0.50.0, "Show login") goes to the terminal's screen alone or to the window's own
page on request, never into an event, the log or a report:
`test_the_login_is_offered_and_shown_on_the_screen_alone`,
`test_the_words_for_the_terminal_alone_are_in_no_event`,
`test_show_login_gives_the_login_of_the_step_under_way`,
`test_only_a_login_the_question_waiting_offers`,
`test_only_the_windows_own_page_may_ask`,
`test_the_qr_code_is_made_from_qrencodes_input_never_its_command_line` (tests/test_sign_in_logins.py);
a password typed in the window (0.50.0, item 8) likewise:
`test_a_program_of_setups_asks_its_questions_in_the_window_too`,
`test_the_shared_folders_password_is_one_hidden_page_and_goes_to_samba_on_its_input`,
`test_a_page_field_is_asked_once_and_the_windows_copy_is_never_reused` (tests/test_setup_gui.py).

**S08 NekoServer works the same without the AI assistant.** The assistant (ASSISTANT.md) is
optional and off unless chosen; with its model missing, unsupported, slow, out of memory or
broken, setup, the backups, the updates, the recovery menu and the rest of the dashboard
behave exactly as without it. Its setup step never raises (a problem is `needs_setup` or
`unavailable`, `modules/assistant.py` `run`); no other step depends on it and no unit or
job names it; an upgrade never goes back because of it (`upgrade.works_on`); Ollama runs
on 127.0.0.1 only, with a hard memory limit (no swap), the lowest processor priority and
`oom_score_adj` 1000 (`compose/assistant.yaml`), and its memory comes only from what is free
with the other apps running, less a reserve for them. Ask Neko says "Neko is not available
right now" with the reason and changes nothing by itself: passwords, keys, tokens and
NekoServer's own secrets are taken out before the model sees anything (`redact`,
`runtime/src/assist.rs`), and a repair it names runs only if it is on the fixed list, checked
by the runtime and approved with the PIN. Tests:
`test_any_error_becomes_a_step_that_waits_for_you` (tests/test_assistant.py:59),
`test_nobody_at_the_terminal_installs_nothing` (tests/test_assistant.py:110),
`test_no_room_any_more_stops_a_running_assistant` (tests/test_assistant.py:223),
`test_the_trial_vm_has_no_room` (tests/test_assistant.py:303),
`test_a_hard_memory_limit_and_the_lowest_priority` (tests/test_assistant.py:379),
`test_an_upgrade_never_goes_back_because_of_the_assistant` (tests/test_assistant.py:496),
`test_no_other_step_needs_it` (tests/test_assistant.py:506),
`test_no_unit_or_job_names_it` (tests/test_assistant.py:514),
`no_planted_secret_reaches_the_model` (runtime/src/assist.rs:757),
`a_repair_is_checked_against_the_list_and_what_is_installed` (runtime/src/assist.rs:904),
`only_an_exact_action_line_from_the_list_counts` (runtime/src/assist.rs:959),
`ollama_is_asked_on_this_pc_only` (runtime/src/assist.rs:1140).

## The thirteen controlled failures

Failures are introduced at named checkpoints, in a disposable VM or on test storage,
never against anyone's only data.

| ID | Failure | What we verify | Covered today by |
| --- | --- | --- | --- |
| F01 | NAS disappears | Writes stop safely; recovery is possible | `runtime/src/nas_watch.rs` tests (`the_apps_stop_once_on_a_failing_drive_and_start_only_when_all_take_writes`, runtime/src/nas_watch.rs:435), the recovery menu's read-only check, `lab/nas_lab.py` (lab, not the gate) |
| F02 | Backup disk fills | No false success; existing backups survive | rig `usb-full.sh` (VM); `a_full_drive_removes_the_oldest_snapshots_but_keeps_the_newest` (runtime/src/backup.rs:7092), `unfinished_runs_make_room_on_a_full_hdd_but_complete_ones_stay` (runtime/src/maintenance.rs:6653), `test_a_drive_that_fills_up_mid_restore_says_what_is_there` (tests/test_wizards.py:1827) |
| F03 | Process stops mid-update | Resume or rollback uses its journal correctly | rig `cut.sh` (an upgrade cut off, then `nekoserver-upgrade-resume`) and the fault suite's cut-off monthly run; `test_a_cut_off_upgrade_is_put_right_at_the_next_start` (tests/test_upgrade.py); a gate stage since 1.0.0 (stage 4, the on-purpose interruptions, with a backup and a restore cut off too) |
| F04 | API returns 409/500 | UI explains the problem and permits recovery | `test_a_refused_start_gives_the_button_back_with_the_reason` (tests/test_setup_flow.py:174), `test_error_codes_are_explained_everywhere` (tests/test_dashboard.py:67), `test_a_body_too_large_or_broken_is_refused` (tests/test_setup_gui.py:620), `an_oversized_body_sent_whole_still_gets_its_refusal` (runtime/src/serve.rs: a request over the limit gets its 400 E42, not a cut connection); a 500 from the runtime to the dashboard page: not yet covered |
| F05 | Settings are malformed | Existing settings remain untouched | `test_a_settings_file_that_cannot_be_read_is_never_written_over` (tests/test_setup_gui.py:448), `test_a_setting_that_could_not_be_read_is_never_overwritten` (tests/test_gateway_cloud_origin.py:144), `test_changes_are_never_saved_into_the_template` (tests/test_setup_flow.py:42), `test_a_wrong_time_is_refused_in_plain_words` (tests/test_backup_times.py:118); no rig stage |
| F06 | Health report is stale | Dashboard cannot present it as current proof | `only_a_complete_check_turns_stale` (runtime/src/collect.rs:3554), `stale_input_never_recovers_reported_problem` (runtime/src/notify.rs:844), `test_a_changed_schedule_makes_witnessed_results_outdated` (tests/test_backup_times.py:194), `test_a_new_usb_drive_archive_or_schedule_makes_it_outdated` (tests/test_acceptance_scope.py:40); the page shows `Overdue` (`dashboard/app.js:215`); no rig stage moves the clock past a report |
| F07 | The assistant's model is missing | Ask Neko says it is not downloaded yet (run setup again, it needs the internet), or still downloading while a download runs, never "downloading" for ever after a cut-off one; everything else unchanged | `a_model_not_downloaded_says_so_and_never_downloading_for_ever` (runtime/src/assist.rs), `a_missing_model_says_it_is_not_there_yet` (runtime/src/assist.rs) |
| F08 | Ollama is stopped | Ask Neko says "not available right now"; everything else unchanged | `ollama_stopped_is_not_available_right_now` (runtime/src/assist.rs:1045); VM gate: `docker stop` its container, then ask and run a backup |
| F09 | The model is killed for its memory | Only the model's container is stopped; SSH and every app keep working | `an_out_of_memory_model_is_said_as_such` (runtime/src/assist.rs:1069), `test_a_hard_memory_limit_and_the_lowest_priority` (tests/test_assistant.py:379); VM gate: a model whose need is over its limit, asked once (the 0.49.0 trial froze the VM for 12 minutes before the limits came from free memory) |
| F10 | The model is too slow | The answer is stopped with the reason; the page stays usable | `a_model_too_slow_to_start_is_stopped` (runtime/src/assist.rs:1100) |
| F11 | The model answers garbage | It is only text: no repair runs from it | `a_garbage_answer_is_only_text` (runtime/src/assist.rs:1087), `only_an_exact_action_line_from_the_list_counts` (runtime/src/assist.rs:959) |
| F12 | A NAS that shares the media folder (NFS) is off when the server starts | The server starts; the apps stay stopped, never writing to the empty folder; once the NAS answers, the folder is mounted and the apps start | `a_mounted_shared_folder_is_never_released_and_an_automount_is_no_mount` (runtime/src/drive_return.rs:547), `a_folder_the_nas_shares_is_checked_by_its_address` (runtime/src/backup.rs:4800: only the automount there is "not mounted"), `test_the_line_in_fstab_never_holds_up_the_start` (tests/test_nfs_storage.py:79), `test_a_nas_that_is_off_is_said_when_the_folder_is_opened` (tests/test_nfs_storage.py:634); on the gate machine, J11 (d) |
| F13 | A setup step fails (a blocked download, Docker stopped) | The reason is shown with the fix setup knows; "Retry this step" runs that step and the steps that waited for it, nothing that is done; three tries at most; the dashboard gives the fix and the command and never runs setup | `test_every_entry_is_found_by_the_words_of_its_failure`, `test_a_retry_that_works_lets_the_run_go_on_as_if_nothing_failed`, `test_a_retry_that_fails_again_is_asked_again_up_to_three_times`, `test_a_retry_run_does_only_those_steps`, `test_a_step_is_retried_three_times_at_most_then_left_for_later`, `test_the_dashboard_never_runs_setup` (tests/test_known_fixes.py), `a_setup_step_that_failed_is_said_with_its_fix_and_the_command` (runtime/src/collect.rs), `test_a_step_that_failed_has_its_reason_its_fix_and_retry` (tests/test_setup_flow.py); on the gate machine: one step broken on purpose, fixed, and retried from the window |

## Compatibility fixtures

Every release must show that it still reads its supported historical formats. What
exists under `tests/` today:

- `tests/fixtures/jellyfin_key_cases.json`: Jellyfin API key cases (used by `tests/test_review_fixes.py`).
- `tests/fixtures/request_folder_cases.json`: the folders a request may land in (used by `tests/test_seerr_folders.py`).
- `tests/fixtures/cardset/records/`: backup-card records, good and hostile, as the card tool reads them (used by `tests/test_neko_restore.py`).
- `tests/golden/before-0.48.0/`: what setup writes for a settings file from before 0.48.0 (`tests/test_golden_units.py`; `tests/golden/README.md`).
- Older settings shapes are built inline in test code, not kept as files: settings from
  before 0.48.0 without `backup_times` (`tests/test_backup_times.py:95`, `:380`, `:458`),
  pre-0.18 settings without switches (`installer.py:251`), NAS settings in
  `tests/test_network_storage.py`, drive moves in `tests/test_migrate.py`.
- Manifests and journals are also inline: monthly `manifest.json` and resume journals in
  `runtime/src/backup.rs`, `runtime/src/maintenance.rs`, `tests/test_wizards.py`,
  `tests/test_snapshot_restore.py`, `tests/test_backup_secrets.py`; inventory lists with
  and without checksums in `tests/test_restore_as_of.py:309`.

What is missing, to add under `tests/fixtures/` with one loader test each:
`settings/v0.37.x.json`, `v0.46.3.json`, `v0.47.9.json`, `v0.48.0.json` (a `my-config.json`
as setup left it on the rig); `manifests/` (one monthly `manifest.json` per format, an
app snapshot's `.neko-names.json`, a `.neko-ledger.json`); `journals/` (an interrupted
`maintenance-resume.json` of format `neko-maintenance-resume-v1`, an `app-resume.json`,
an `upgrade.json` from 0.46.3 and from 0.48.0); `reports/` (one `reports/jobs/*.json`
of each status from 0.47.10). A fixture is never edited; a new format gets a new file.

## The standard test record

Every case, in `tests/journeys/` or in a test's docstring, has these fields:

```
ID: UI-SETUP-007
Purpose: Hidden backup fields cannot block the next question
Preconditions: Backup-time page is open
Actions: Clear a time; finish in terminal; answer next browser question
Expected: Answer submits successfully
Evidence: Browser result and received API request
Cleanup: Close fixture and remove temporary state
```

IDs: `J01`..`J14` for journeys, `S01`..`S08` for safety rules, `F01`..`F13` for
controlled failures, `UI-SETUP-nnn`, `UI-DASH-nnn`, `REC-nnn` for single cases, and
`B-<release>-<nn>` for bugs (below). The record says what is manual.

## The release gate report

The report for a release candidate names every journey, rule, failure and gate stage with
one of four words: **passed**, **failed**, **skipped** (a stage chosen not to run, with
the reason), **not tested** (no hardware, no script, or the integration was unavailable).
A green CI run never stands in for a stage. Hardware that was not there is `not tested`,
never `passed`. A stage rerun from a checkpoint says so. The changelog's
"How it was tested" section carries the summary and `tests/COVERAGE-MAP.md` the table.
The coverage map sums each row up as **proved**, **partly proved** or **not tested**,
and **pending** for a final-gate stage that has not reported yet. Each row names the commit
it ran on and where it ran (the VM, or which WSL distro), and a run on an earlier commit of
the release branch is written with that commit, never as a run of the final one. Unit test
names are the evidence a reader can rerun; a VM or WSL run is named by its findings row.

What a gate covers grows with the release. In 1.0.0 these are new, and each has its stage:

- the nightly backup saves Nextcloud's database, settings and program from the first
  night (J09, the apps drive lost);
- setup's offer to bring Nextcloud back after a new SSD (J09, the apps drive lost);
- the weekly USB copy carries the newest app settings (J09, both drives lost);
- a weekly app update that was undone is shown as undone, not as urgent (J07);
- the stable and beta channels, and the one-time move to stable (J08);
- the backup password in force named when setup keeps the key after new drives (J09).

Not provable on the rig, and always written as `not tested`: real hardware (a PC's own
drives, fans and sensors, NVIDIA graphics), phone alerts end to end, a real router, real
USB sticks and SD cards in a reader, NFS shares and a NAS when the rig has none, and anything about drives or
restarts on the families that only run under WSL.
A known bug's reproduction becomes a test that asserts the correct behavior; a test that
passes because the bug still occurs is a bug of its own.

## Seeded randomness

Generated input (file names, timestamps, unusual combinations of answers) comes from a
seeded generator: the rig's `adddata.py` and the answer rules (`mkrules.py`) take a seed,
print it on the first line of the stage log, and save the failing input beside the stage
report. A failure is rerun with the same seed first. Exploratory testing stays, with a
checklist and recorded observations in the journey record's Evidence field.

## Bug IDs

A bug gets the ID `B-<release without dots>-<nn>` in the order of its changelog entry
(`B-0481-07` is the seventh entry of 0.48.1). The coverage map lists each ID with the
changelog line, the regression test that fails without the fix (file and test name), and
the journey or rule it belongs to. A fix without such a test is listed as `no test` and
is the first thing the next release adds. Tests name the ID in their docstring or a
comment, so `grep B-0481-07` finds the bug, its test and its journey.
