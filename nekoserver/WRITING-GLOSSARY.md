# The NekoServer glossary

One name for each thing, in setup, the terminal tools, the dashboard, alerts, phone alerts and the guides. How to
write around these names is in [WRITING.md](WRITING.md). British English; sentence case.

"Replaces" lists names that must not come back: older releases, old screenshots and the changelog still have
them. Need a name that is not here? Add it to this list in the same change that uses it. File names, settings keys, unit names, ids, typed
confirmation words and texts kept inside other apps are formats: they keep what they had, whatever this list says.

`tests/test_quoted_labels.py` checks that every button, page and card a text or a guide names exists.

## The server and its programs

| Name | What it is | Replaces |
| --- | --- | --- |
| NekoServer | The product | |
| this server | The machine NekoServer runs on, said by something on it (setup, the tools, the dashboard's settings) | this PC, the PC, this computer |
| your server | The same machine, said to a person who may be elsewhere (dashboard, alerts) | |
| the server | The same machine, where a sentence sets it apart from the phone or computer in use ("Firefox on the server", "run this on the server") | |
| this computer | Only the machine the person is sitting at, when it is another one (the setup window opened over SSH) | |
| setup | The guided setup, in the terminal and in its window | the installer, the wizard |
| the setup window | Setup's page in a browser | |
| report for a helper | The text about the server for the person who helps: **Make a report** on the Help page, or `sudo bash install.sh --report`. "The report" once it is named | support summary, diagnostic report |
| the install file | `nekoserver-install.sh`, which a person downloads from the release page to install one release | the installer, the installer file |
| setup tools | The programs setup installs before the apps | prerequisite packages, the programs setup needs |
| NekoServer's background program | The compiled program that runs the tasks | the runtime |
| the control service | The service that carries out what the dashboard asks for. "Can't reach the control service", never that it stopped | |
| settings file, my-config.json | The person's settings | |
| task | A backup, update or check at work in the background | job, run |
| Not used on this server | A step this server has no use for: nothing here can use it, or it was left out | Not available on this system, Not available on this PC |

## Drives

| Name | What it is | Replaces |
| --- | --- | --- |
| apps drive | Holds the apps and their settings | app SSD, data SSD, application SSD, the SSD |
| media drive | Holds films and shows, and the backups. Where setup first asks for it, it says so: "(films, shows and the backups)" | media and backups drive, media HDD, the HDD |
| USB backup drive | The drive of the weekly USB copy. Where setup first explains it: a drive you can unplug and keep elsewhere. "The USB drive" only right after the full name | offline backup drive, backup USB, external backup |
| system drive | The drive Linux runs from (said so where a page first names it) | OS disk, system disk |
| Extra drive | A drive added on the Drives page ("Extra drive d3") | |
| mirror | Two drives that hold the same files | array, in sentences |
| disk | One physical device, on the Drives page's list | |
| connected / not connected | The drive is there, or not | mounted / not mounted |
| old copy | What a move left on the drive the files came from | |
| set-aside files | Files NekoServer put apart when two versions differed | kept aside |
| move | To put files on another drive ("Move Photos to …") | migrate |
| switch back | To use the old copy again | move back |
| stopped half way | A change, setup or update that was cut off | cut off part-way, interrupted |

A kind of files in a sentence is its card's name: Photos, Films and shows, Music, Nextcloud files, Backups.

## Files and media

| Name | What it is | Replaces |
| --- | --- | --- |
| films, films and shows | What Jellyfin plays | movies, movies and shows |
| Media folders | The dashboard page for folders of films, shows and music | |
| NekoServer library | NekoServer's own media folders | managed library |
| Subtitles; Bazarr | The feature; the app | |
| Media apps | Setup's step for Jellyfin, Navidrome and the apps beside them | Movie, TV and music apps |

## Backups

| Name | What it is | Replaces |
| --- | --- | --- |
| backup | One copy that was made; "the backup from {date}" | restore point, snapshot, except below |
| snapshot | The copy of an app taken before it is updated, and the monthly one | |
| server settings backup | The nightly backup of the settings of the server and NekoServer, Samba's settings and accounts, Steam's settings and saves, and the extra folders the owner lists in `extra_paths`. Never "home folders" or "user files" | host backup, host and user snapshot, nightly settings backup, system backup, system and user settings, server settings and user files |
| weekly USB copy | The weekly task that copies to the USB backup drive. "The weekly copy" only in a sentence that has just named it | weekly offline backup, weekly USB backup, offline copy, USB photo backup |
| nightly app backup | The nightly copy of the apps' settings and databases, with Nextcloud's | media apps backup, app backup, nightly app snapshot |
| music backup | The nightly copy of the music to the media drive | music library backup |
| photo copy to the media drive | The task that copies Immich's originals. What it made is "the photo copy on the media drive". Weekly on most servers, but a setting can change that, so its name says no schedule | weekly photo copy, weekly photo backup, photo archive (which stays the name of its folder, in the technical guides) |
| Immich database backup | The task that copies Immich's database (albums, people, faces) to the media drive | photo database copy, Immich database, as the name of a task |
| monthly check | The task of the 1st of the month: every backup compared, a new snapshot made and one tested. Setup introduces it as "a monthly backup check" | monthly update, monthly maintenance, monthly check and snapshot |
| file check | Whether stored files are still what was saved: "passed the file check" | fingerprint, integrity check, files intact, checksum check |
| checksum, SHA-256 checksums | The technical name only, in second place or in a tool's own words | fingerprint |
| restore; restore test | Bringing files back; trying it to see that it works | restore tried, rehearsal |
| Confirmed by you | A restore a person said worked. A restore the software finished is "completed" | |
| recovery menu | `sudo bash install.sh --recover` | recovery helper, recovery tool |
| Backup cards | SD cards and USB sticks that take turns: "backup card 2" | SD and USB backups, set |
| the backup password | Opens the password list and settings in the backups | |

Each task has one name in setup, the server check, the dashboard and the phone alerts: `job_names` in
`runtime/src/shared.json`. A name must be true for every schedule the settings allow.

The three answers on the Backups page: **Latest backup**, **File check**, **Restore test**.

## Family Nest

| Name | What it is | Replaces |
| --- | --- | --- |
| Family Nest; the nest | Backups between two homes; the server that stores them | |
| the nest's owner | The person whose server that is | the host |
| space | A family member's place in it ("Amy's space") | slot |
| Recovery Kit | What opens a home's nest backups on a new server. Never called a PIN or password | |
| the clean-up of old backups | The nest's regular deleting of old backups | pruning, tidy-up |
| invite | What the owner sends to connect a home | |

## Accounts, PINs and passwords

The dashboard PIN, an app password, the backup password and a Recovery Kit are four things and never lend each
other their names.

| Name | What it is | Replaces |
| --- | --- | --- |
| dashboard PIN, PIN | Unlocks changes on the dashboard | |
| Confirm PIN, Confirm password, Confirm backup password | The second entry field | The same again, Same PIN again, Same … once more |
| login; login details | A user name and password for an app | credentials |
| the list of app passwords | All logins NekoServer saved | the password list, where a menu or button names it |
| listening account | Navidrome's ordinary account, for phones and checks | listener, non-admin listener |
| Login details verified | NekoServer signed in with them | Login verified |
| Account available | The app has the account; setup does not know who made it | Account created |

## Addresses

| Name | What it is | Replaces |
| --- | --- | --- |
| home addresses | The apps' addresses on the home network | LAN gateway |
| secure addresses | The apps' addresses through Tailscale | private HTTPS routes |
| At home; Away, with Tailscale; Opens on the server | The three on the finishing page | |

## Alerts and checks

| Name | What it is | Replaces |
| --- | --- | --- |
| alert; urgent alert | An item of the Alerts page: "3 alerts, 1 urgent" | issue, item to review |
| phone alerts | Messages to a phone through ntfy | phone notifications |
| alerts topic | The ntfy address they go to: "the address of your alerts topic" | notification address |
| browser alerts | A browser's own notifications while the page is open | |
| outage warnings | An outside service that warns when the server stops checking in | heartbeat, server heartbeat, outage monitor |
| the outside service; check-in; check-in address | That service; one message to it; its Ping URL | the monitor |
| app health checks | The hourly check of the apps | media monitor, app connection checks, detailed app checks |
| server check | The checklist run by acceptance.py | acceptance test |
| Startup services | What starts with the server. "Starts automatically" and "running now" are two facts | Starts by itself |
| Prepare to switch off; Start everything again | The button that closes the apps before the server is switched off, and the one that calls it off. "Your server is getting ready to be switched off" while it works, "It is safe to switch off now" when it is done | maintenance mode |

## States

Each is a different fact; one never stands in for another. The dashboard's words are in one table
(`LABELS` in `dashboard/app.js`), the setup window's in `WORDS` (`setup-gui/setup.js`), the finishing page's in
`wizard.py`.

| State | Meaning | Replaces |
| --- | --- | --- |
| Completed | A backup or task that ran to its end | Passed, for a task |
| Passed / Failed | A check or test; a task that did not work also "Failed" | Yes / Did not work |
| Incomplete | It ran and left something out | |
| {n} of {m} passed | Some did, some did not or were not tried | |
| Running, In progress | At work now | |
| Overdue | Its time has passed | Stale |
| Not checked yet | No check has looked | |
| Not tested yet | Nobody has tried it: the only form | not tried yet, untested, nobody has tested this |
| Not set up | Never configured | Not set up yet, No schedule |
| Off | Switched off on purpose | Switched off, Checks off |
| Action required | The person must do something | Setup needed, Needs you, Waiting for you |
| Waiting for {task} | Another task must finish first | |
| Needs attention | A warning with no more exact word | Needs a look, Review |
| Out of date; Status unavailable | Old information, with its age and last known result | Old reading |
| Status unknown | NekoServer cannot tell | Check setup |
| Health check failed; Not responding | The app's own check reports a problem; the app gives no answer | both were "Not responding" |
| Not found in Docker | The app was set up, and its container is gone | Not installed |
| Docker not responding | Docker is stopped or gives no answer | Docker down |
| Different drive detected; Drive not responding; Not connected; Not taking new files | Four states of a drive | |

## Fans

| Name | What it is | Replaces |
| --- | --- | --- |
| fan output | What sets the speed of one or more fans on a motherboard; on a Mac each fan is its own | |
| Motherboard control | The mode in which the motherboard sets the fan | Motherboard, automatic |
| Mac's own control | The same mode on an Intel Mac, where the Mac sets the fan | Motherboard control, on a Mac |
| Let NekoServer control this fan | Switches off the program (mbpfan, macfanctld) that controls a Mac's fan, and sets the fan here | |
| Speed only | Fans NekoServer reads and nothing on the page can set | |

## Pages of the dashboard

Home · Ask Neko · Apps · Add apps · Backups · Hardware · Sensors · Fans & lights · Processes · Server health ·
Updates · Media folders · Drives · Backup cards · Family Nest · Themes · Alerts · Help.

The title is in the top bar and no panel repeats it. A place on a page is written "Server health → Startup
services". Sections named elsewhere: Drive space and health, Startup services, Health checks (Server health); App
updates, NekoServer upgrade, Linux updates (Updates); Guides, Error codes (Help).

Replaces: Your apps, Needs attention, Checks & monitoring, Backups & protection.

## Buttons

| Button | What it does | Replaces |
| --- | --- | --- |
| Refresh {what} | Fetches current data (backups, folders, library, card list, USB keys, Family Nest) | Look again |
| Scan for drives | Reads the disks again | Look again |
| Check for updates | Looks for new versions | |
| Retry | Repeats something that failed | Try again (which stays in sentences) |
| View guide, View alerts, View backups, Open {page} | Goes there | See what to do, Show me how |
| Save {what} | Save schedule, Save settings, Save PIN | Save |
| Delete old copy; Delete old backups; Delete set-aside files | Delete, with the object named | |
| Switch {kind} back to {drive}; Use the older copy on {drive} | Uses the old copy again | Move … back |
| Skip {what}, Continue without {what}, Test later, Finish this step later, Keep current times | Says what leaving it does | Skip for now |
| Remove; Remove {app}; Remove them all | Takes an app away and keeps its data (Add apps); the last when the apps that need it go too. Never for data: that is Delete | |
| Update now; Install at the next update night | The two ways to take a waiting version; the second only where that night would not install it anyway | |
| Restart app, Run this fix, Disconnect folder, Stop using this drive | Named for the action | |
| Cancel | The other choice in every confirmation | |

## Updates

**App updates**, **NekoServer upgrade** and **Linux updates** are three things. Linux updates are the updates of the
operating system's packages (replaces: system updates). App updates install on the
**weekly update night**. An update is "undone"; an upgrade that did not pass is "going back to {release}".

## Error codes

After the words, never before: "Couldn't save your change. (E46)".
