# NekoServer installation and acceptance

## Guided setup

With guided_setup.enabled=true (the default), --manual --save asks you yes or no for each test, instead of the old prompt where you typed PASS or FAIL. No shows the steps again and opens the pages or apps that go with them again. Ctrl+D leaves that check "not done yet" (Ctrl+C stops the run, and nothing is saved). Your yes never overrides an automatic check that failed. With the guide switched off, the old PASS/FAIL prompt comes back. See GUIDED-SETUP.md.


## Prepare before installation

Check that your hardware works with NekoServer, and check the prices, before you order. Setup is made for x86_64 Arch Linux / Nyarch, Debian / Ubuntu, Fedora, RHEL / Rocky Linux / AlmaLinux and openSUSE (see README.md for the versions), Docker's classic overlay2 storage, two separate filesystems that stay connected, and a USB backup drive if you like. The apps drive and the media drive must already have a filesystem you can use. Setup finds their UUIDs, asks you to confirm them, and opens the drives. It never formats them.

Keep your own copies of important files. For tests of deleting and cutting things off, use photos and videos you don't need. A USB drive may be too small for a full snapshot of a bigger library, so check how much free space it really has. A recovery snapshot on the media drive does not protect you if that same media drive fails. Set up backup space on another drive before you delete the originals on your phone or test losing a drive.

Use your real settings file, `my-config.json`, which setup made and you confirmed (the copy saved on the apps drive is `installer/releases/v2.0.0-rc.14/config.json`). The `config.json` in a download is only a template. Its drive UUIDs are blank, not your machine's. Never replace your own file with those defaults during an upgrade. The full profile also needs the media sources and accounts you chose, an Immich version set by NekoServer, the USB backup drive's identity, the desktop user for the TV and the shared folders' (Samba) login. remote_access, if you add it, also needs a Tailscale sign-in.

## Deploy and preserve the tools

Look at the plan first, then apply the profile:

```bash
sudo bash install.sh --profile full --dry-run
sudo bash install.sh --profile full --apply
```

A profile may report needs_setup for accounts, sign-ins or a source's settings. Finish those steps, then run the steps again with --module NAME --apply or the right profile, and read their logs on the server. When setup finishes, that does not mean a restore or a download has been tested.

The recovery module saves the current scripts and settings on the apps drive. The examples below use the default folder of the apps drive; use your own if it differs. On a server that is already set up, apply the profiles of this release that you need. That installs the copy of setup on the apps drive, the dashboard's collector and the current backup report helpers. The acceptance report needs a current copy of the foundation and recovery files.

## Collect a baseline, then check after reboot

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.14/acceptance.py --profile full
# Inspection only: no report write.
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.14/acceptance.py --profile full --save
# Now reboot normally through the desktop or your normal system administration flow.
# After reboot, return to the same directory and run:
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.14/acceptance.py --profile full --save
```

--config picks another real settings file. --profile is full unless you name another, and it checks that profile with every profile it needs. The standard profiles are foundation, media, photos, network, networking, lan_access, remote_access, media_monitor, dashboard, tv and full. You can check a profile of your own in the terminal, but the dashboard's summary shows only the standard ones. The dashboard-only profile does not look at media apps that are not there, Docker or backup tasks.

The first saved report notes the drives as checked and which start of Linux this is (its boot). The same boot never counts as proof of a restart. A later boot counts only with the same profile, the same settings and the right drives. Once it is noted, later checks during that same boot keep that proof. Changing the settings or the profile starts it over. The services and containers are always checked again. Without a checked first report, nothing proves the restart went well. Nothing in acceptance.py restarts the server.

By default the check only prints its results. --save replaces **reports/acceptance/latest.json** on the checked apps drive with a private report (mode 0600). Just before it saves, it checks both drive UUIDs again. If they don't match, it saves nothing. The report holds each result, fixed descriptions, a fingerprint of the settings it checked, the boot and run numbers, and the times. It never holds Docker's environment, an app's answers, keys, passwords, SQL or free error text.

## Automatic checks and what they establish

| Check | Evidence |
| --- | --- |
| Configuration | The chosen profile and the profiles it needs are valid. |
| Host | A supported x86_64 Linux that recovery works on: Arch Linux / Nyarch, Debian / Ubuntu, Fedora, RHEL / Rocky Linux / AlmaLinux or openSUSE. |
| Data drives | Each drive's real UUID and filesystem, and that they are two separate filesystems. With the wrong drives, nothing private or depending on them is looked at. |
| Reboot | The right drives are checked now, after a saved, checked first report from an earlier boot. |
| Preserved installer | The copy of this release on the apps drive matches its list of files and the drive settings. |
| Docker store | The running Docker keeps its data on the apps drive (docker-engine) with classic overlay2, and its service is on and starts at boot. |
| Startup guard | The service file NekoServer manages, the guard's program and settings, and what systemd has loaded now (its ExecStartPre lines and the drives it waits for) agree. |
| Checkpoint | Docker's version, the processor type, the storage and the user and group IDs match the recovery checkpoint. |
| Container logs | Every container's log has a size limit. When Docker cannot be asked (not installed or not running), this is not checked and does not pass. |
| Containers | Exactly one of each expected project and service, running and not unwell, with the right folders on both sides, the media network, and ports open on this PC only. The Jellyfin and music libraries are still read-only for the apps. |
| Media configuration | The current read-only (GET) checks of each app, its library and its sources. This is not a test of a real download or of playing. |
| Backups | A recent report of a backup that worked (archive, database, USB copy), with its timer on. A success that is only noted, not checked, stays "not done yet". |
| External identity | The USB backup drive with the expected UUID and filesystem is plugged in for this check. Unplugged between backups is normal; the wrong UUID fails. |
| Dashboard | The dashboard's local cleaned-up readings answer, no older than 150 seconds, and its web service and collection timer are on and start at boot. |
| Networking | The Samba and Tailscale services you chose start at boot and are signed in; the gateway's settings, who owns them, and HTTPS where you chose them. Real sign-ins, trusting the certificate, uploads, streaming, and refusals for guests and protected folders need tests you watch. |
| TV | The fingerprints of the TV shortcuts still match the desktop user's install report. The picture, sound, controller and power behavior are tests you watch. |

A passing automatic check means what it says in that table, not that every part of the app works. Containers that are not running or are unwell, Docker ports open to the network, wrong folders, or media libraries the apps could write to make a check fail. A backup task that worked does not prove that its files can be brought back. The private reports, Docker and the drive guards need root; --help does not. Plug in the USB drive when you check its identity and its copies.

## Perform and record witnessed tests

The check prints the tests your profile needs. Do each one on the server, then run:

```bash
sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.14/acceptance.py --profile full --save --manual
```

The command runs the automatic checks again. By default it opens the pages or apps for each test you watch, and asks yes or no. Yes notes that test as done by you. No shows its steps again. A page or app it opened is not opened again unless you type `open` (in the setup window: Open again). Ctrl+D leaves that test "not done yet". The report keeps the time of each yes and marks it as yours (user_reported). Don't say yes to a test you have not done. Your answers never override an automatic check that failed. With guided_setup.enabled=false, the old prompt (PASS exact_test_id / FAIL exact_test_id / Enter) is still there.

| Witnessed test | Required exercise |
| --- | --- |
| missing_drive | With backups you checked, and the server shut down, make one data drive unavailable on purpose. See that what depends on it does not start. Shut down before you connect it again. Never unplug a running drive that holds files you cannot replace. |
| media_workflow | With material you may use, test the whole chain: request, find, bring in and play. Look at hardware video if you asked for it. |
| music_playback | Test bringing in music and really playing it on a phone or computer. |
| photo_preservation | Upload photos you don't need, check that they are saved with their fingerprints (checksums), and test what deleting on the phone and in Immich does, without risking your real originals. |
| independent_restore | Copy a snapshot somewhere else, bring it back into a new, separate folder, and open the originals, videos and albums. Check the database and what deleting does; see RECOVERY.md. |
| cloud_restore | (Nextcloud with the USB copy) Bring back one user's Nextcloud files with `sudo bash install.sh --recover` into a new folder, and open a few of them. |
| music_restore | (The music backup) Bring back the newest music backup with `music-recovery.py` into a new folder, and play a few songs. |
| external_backup | Check that the copies only add files and match their fingerprints, that unplugging and plugging in again is safe, and that a copy cut off half way recovers. See that files you deleted are still in the backups. |
| remote_permissions | Use the real phones and computers you plan to use, away from home too if you use that. Check that guests are refused and that protected folders refuse writing. The gateway for apps on this PC only is left for later. |
| tv_session | Test HDMI and sound, the Xbox controller, Steam sign-in and Remote Play, the app shortcuts, and leaving it idle while plugged in with tasks still running. |
| os_recovery | With backups you checked, practise replacing Linux the supported way, see that the apps and files are still there, and restart once more. See RECOVERY.md. |

The check uses only the tests that fit your profile. Answers from an older run do not carry over. Check and confirm again when you make a new report. An earlier yes shows only that it worked then, not that it still works. A failed test stays failed. Proof of a restart seen during this same boot stays, as long as the profile and settings still match.

## Read the result

Exit 0 means **all checks in that selected profile** passed, including the tests you noted as done. Exit 1 means setup or tests are still to do. Exit 2 means a check failed, or the check or the save could not finish. The command does not promise the hardware is safe. It never quietly starts downloads, changes who has access, or brings back files for you.

The **Backups** page of the dashboard shows the result in its **Server check** box: the profile, how old it is, how many automatic and manual checks there are, and the result. It shows only fixed words and totals, never boot numbers or the private details. A report from an older release, or after a change of drives or of the apps you chose, is out of date. A complete report older than 24 hours still counts as complete, only older. After 30 days, **Needs attention** shows "Time to recheck your server". A failed or unfinished report stays failed or "not done yet", however old it is. Each saved check keeps the tests you noted before for the same profile and settings (setup's own checkup at the end of every run included), so you note a test restore only once. Changing the settings or the profile starts them over. A report of an unknown kind, damaged or empty, can never show as complete, and a manual pass needs the note of who saw it. The page only shows the result; it changes nothing.

The warning about bringing back your photos stays on the page even when the checklist is complete. Making sure you can get your original photos back is something you keep doing, not a promise made once. The dashboard shows a new report after its next reading. Reload the page once the collector has run. This release adds no new outside alert and no new way in from outside.

## Application gateways

See GATEWAY.md for trusting the home certificate, the app ports and private Tailscale access. gateway_clients notes tests with real phones and computers, apart from the automatic checks of the connection. The full profile uses home network access. remote_access is optional, and you should check it on its own once it is set up.

## Native worker selection

See RUST-RUNTIME.md before you update the Rust programs. The current recovery copy includes the Rust source, the program and the fingerprints of the build. Which program runs is set on purpose, never guessed. After you replace Linux, apply the affected modules again, to bring back the services and the private backup identities. The acceptance check looks at the chosen program and the commands it has loaded. Changing to another program needs a new report and a new restart. You still have to test bringing back real files and databases.

The media app snapshots have their own `app_restore` test that you watch. Check that the files come back matching their fingerprints, that the database and the app really start on their own, and that a run cut off half way, or by a restart, recovers; see [APP-BACKUPS.md](APP-BACKUPS.md).

The phone alerts add their own `notification_delivery` test that you watch: a real message on the phone with the browser closed, a problem and its fix, and what happens when the network fails. An HTTP answer that worked does not complete it.

The `server_idle` test you watch covers the apps still answering when the server sits idle and after a restart, and the media drive behaving as you set it. The check looks at the blocked sleep settings and the log and standby settings by itself.

The host backup check needs a current host backup task and timer, its program and guard, and the `host_restore` test you watch. Look at which folders it takes and which optional ones are missing, copy it somewhere else, and test that games load and the shared folders' login works, before you call recovery proven.

The heartbeat check adds a check of its timer and the latest check-in, and the `outage_delivery` test you watch. An HTTP answer does not replace seeing the outside warning arrive, and seeing it clear again.
