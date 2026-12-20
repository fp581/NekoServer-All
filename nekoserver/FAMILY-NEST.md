# Family Nest

Family Nest backs up the folders you choose to a family member's NekoServer in another
house, and keeps room on your server for their backups in return. A fire, a flood or a
burglary that takes your server leaves a copy across town.

- **No router settings.** Both servers talk over Tailscale, which works behind any home
  router, also behind a provider's shared address (CGNAT). No port is opened.
- **Encrypted before it leaves.** Your files are encrypted on your server before they are
  sent, and only a key opens them. The key that opens them is in the invite, which the
  nest's owner sees once, when they send it to you, and their server keeps a key of its
  own to remove your old backups. Either key opens your backups: choose a nest you trust.
- **You can see what they can see.** Under **What <their name> can see** on your backup
  card: your slot's size, how much of it is used, when your last backup came in and, in
  the dry run of their tidy-up, the time of each restore point. If your backups stop for
  3 days, their dashboard (and their phone alerts) tell them, so they can ask you.
- **Backups can't be erased from your side.** Your server can only add backups. Old ones
  are removed by the server that keeps them, on its own schedule, so a virus on your
  computers can't delete them. A slot holding a restore point dated more than a day in
  the future is not tidied up at all until someone has looked (see
  [Old backups](#old-backups-on-the-nest)), so such restore points cannot push the real
  ones out either.
- **What the apps need comes along.** Besides the folders you choose, every backup takes
  what the apps need to come back on a new server (see [What a backup does](#what-a-backup-does)).
- **A fixed amount of room.** Each family gets a *slot* with a size in GB that it can't
  grow past on its own, so one family can't fill the other's drive. The nest's owner can
  make a slot bigger later.

Family Nest is new in 2.0.0 and is a **beta**: try it with folders you also keep
elsewhere before you rely on it.

## Words used here

| Word | What it is |
| --- | --- |
| **Nest** | The server that keeps a family member's backups. |
| **Slot** | The room one family has on a nest: a size in GB, a login and one backup repository. |
| **Invite** | One line starting with `NEST1-` that the nest makes for a slot. Your server pastes it to pair. |
| **Recovery Kit** | The same line, kept safe away from your server, so a new server can get your files back. |

## What you need

- NekoServer 2.0.0 or later on **both** servers, with Tailscale signed in (setup does it).
- On the nest, free room on the media drive for the slot, plus 2 GB.
- On setup's first page, under **Optional extras**, switch on **Family Nest - backups with
  family** on both servers. Setup installs restic and OpenSSL. Family Nest needs restic 0.17.0 or newer; where the
  system's own is older (Debian 12 has 0.14.0, Ubuntu 24.04 0.16.4), setup installs restic 0.18.1 from restic's own
  GitHub releases instead, after checking it is the published file. On the nest, setup also
  starts the backup service (rest-server), on its Tailscale address only.

The family's computers (Windows, Mac, phones) are not set up directly. Your NekoServer
backs up the folders on it: the shared folders your computers save to, Immich's photos,
Nextcloud's files, or any folder you name.

## Setting it up on two servers

Two servers take part: **the nest**, which keeps the backups, and **the family member's
server**, which backs up to it. Steps 1 and 2 are done by the nest's owner, step 3 by the
family member. The dashboard uses the names you give: the slot's **Who it is for** on the
nest, and the household name in the invite on the other server. Each step is on the
dashboard's **Family Nest** page, which asks for the dashboard PIN.

### 1. The nest's owner makes a slot

1. Once, before the first slot: on the nest's dashboard, **Family Nest**, the card **The
   nest on Tailscale**, press **Sign the nest in to Tailscale**, open the link, sign in with
   your server's Tailscale account and press Connect. This gives the nest a Tailscale
   machine of its own, named like `<your server>-nest`, that runs only the backup service.
   In Tailscale's **Machines** page, open its **⋯** menu and choose **Disable key expiry**.
   A slot can't be made until the nest is signed in: every invite names this machine.
2. Under **Family backups kept here**, find the card **Keep a family member's backups here**.
3. Fill in **Who it is for** (the family member's household name), **Size (GB)**, and optionally
   **Their Tailscale login (email)**, then **Make room for their backups**. The room is set aside on the
   media drive at once. **Your household's name, as they will see it** goes into the
   invite and is filled in again for the next slot; an invite already given keeps the
   name it had.
4. Press **Show the invite**. It is shown **once**, then deleted from the nest.
   **Copy** it and send it to the family member by a private way (a message app, a phone
   call). Not by email: anyone with the line can read their backups.

### 2. The nest's owner shares the nest over Tailscale

Two homes usually have two Tailscale accounts. The slot's card on the nest's dashboard has
these steps under **Let *name* reach this nest (Tailscale)**, open until backups come in,
with links to Tailscale's admin console:

1. **Share the nest machine with the family member.** **Open Machines**, find the nest
   machine (`<your server>-nest`), open its **⋯** menu, choose **Share…**, and send the
   share to the family member's Tailscale login (the slot's **Their Tailscale login**, if
   you gave one). **They must accept it** (next step), or their server cannot see the
   nest. The nest machine runs only the backup service, so they reach that and nothing
   else of your server.
2. **Only if your Tailscale policy is strict** (you changed it so people a machine is
   shared with reach only what a rule allows): **Open Access controls**, and add the rule
   shown (its **Copy** button copies it) to the policy file, inside its `grants` list, or
   as that list if there is none. Then save. It looks like this:

   ```json
   {"grants": [{"src": ["family-member@example.com"], "dst": ["100.101.102.103/32"], "ip": ["tcp:8765"]}]}
   ```

   With no login given for the slot, the rule says `family-member@example.com`: put their
   Tailscale email in its place. A new Tailscale account needs no rule.

If both servers are in one Tailscale account, skip the share.

A slot made by an older NekoServer, before the nest had a machine of its own, names this
whole server in its invite, and its card says to share this server and add the rule.
Under Tailscale's default policy, sharing the whole server lets the family member reach
everything it offers over Tailscale (the dashboard and every app's sign-in page too), not
only the backup service: the rule limits them only under a strict policy. To share the
backup service alone, make a new slot for them, send them its invite, and remove the old
slot once their backups reach the new one.

**On the family member's side: accept the share.** Tailscale emails them a link. They
open it, signed in to the Tailscale account their server uses, and accept. The nest is
then in their **Machines** list, among the machines shared with them. Their dashboard
says this under **Reaching *name* over Tailscale** on the backup card, with an **Open
Machines** link to check.

### 3. The family member pairs

1. On the family member's dashboard, **Family Nest**, under **Back up this home to a family nest**,
   paste the invite into **Invite or Recovery Kit** and press **Connect to this nest**.
2. Press **Test the connection**. It tells these apart:
   - **Connected**, and whether **directly** or **through a Tailscale relay** (a relay
     works, only slower).
   - **Step 1 is missing: *name*'s server is not shared with your Tailscale**: the nest's
     owner has not shared the server with your Tailscale login, or you have not accepted
     the share. Having shared your own server with them does not count: each side shares
     its own.
   - **Step 2 is missing: *name*'s server is in your Tailscale and online, but its backup
     service does not let this home in**: the access rule is missing (or leaves you out),
     or Family Nest is off on the nest.
   - **The nest is offline**: the nest is switched off, not on the internet, or not
     connected to Tailscale (even while Tailscale still lists it online for a while).
     Backups wait and try again by themselves.
   - **The nest refused this home's login** (or the repository key is wrong): the invite
     was mistyped, or the slot was removed.
   - **The nest does not have this home's slot right now**: the slot was removed, or the
     drive it is kept on is not connected at the nest. Ask the nest's owner whether their
     Family Nest page says **Its drive is not connected** for your slot: then the drive needs connecting
     (or the server a restart), and your backups are still there. The slot must **not**
     be removed and made again: that deletes the backups in it.
3. Under **What is backed up, and when**, put one folder per line, choose **Every day at**
   a time (or **Only when I press Back up now**), and optionally an **Upload speed limit
   (Mbps)** so the backup leaves room on your internet. Save.
4. **Save the Recovery Kit** (next section). Then press **Back up now** for the first one.

## More than one nest

A second family member can keep a copy too, in another house: if one nest is switched
off or lost, the other still has your backups. Under **Back up to one more nest** (once
the first is paired), paste their invite and press **Connect to this nest too**. Up to 4
nests in all.

Each nest has its own cards under **Also backing up to <their name>**: its folders and
time, its restore points, and its own **Recovery Kit** (save each one: a kit opens the
backups at its own nest only). The backups to each nest run on their own, so a slow or
offline nest never holds up the others. **Needs attention** and your phone say when the
backups to any nest failed, or have not worked for 3 days (not when its time is set to
**Off**: then only **Back up now** backs up, and the card shows the last one), and when
no up-to-date Recovery Kit is kept for it.

**Never pair two servers with one slot.** A second server paired with the same invite or
kit (a rehearsal of a disaster on a spare PC, say) adds its restore points to the same
slot, where the nest's tidy-up counts them with the real ones and can push the real ones
out. A server paired anew with a slot that already holds restore points from before waits
before it backs up there (see [On a new server](#on-a-new-server-after-the-old-one-is-lost)),
but once **Start new backups** is chosen, both servers' backups mix. Rehearse with a slot
of its own, made for the rehearsal, and remove it afterwards.

**Stop backing up to <their name>** ends the backups to a nest added later; your backups
there stay until its owner removes your slot. The first nest has no such button: it is
changed by pairing with another invite. The backups at the old nest are not deleted: they
stay there until its owner removes your slot, and your old Recovery Kit opens only them.
Save the **Recovery Kit** again after the new pairing: it is the only one that opens the
backups at the new nest.
Neither is done while a restore from that nest is running: the page says to try again
once the restore has finished.

## Share your library

A server that keeps family backups can also share films, shows and music with family, by
streaming: nothing is copied to them, no disk fills, new films are there at once, and
taking access back is one click. It needs Jellyfin or Navidrome on your server. What you
may share depends on where the films came from: share only what you have the right to.

Setup gives the library a Tailscale machine of its own, named like `<your server>-library`,
that offers only Jellyfin (port 8096), Navidrome (port 4533) and Seerr (port 5055, for
asking for films), whichever of them you have. Shared with a family member, it lets them
reach those and nothing else of your server: no SSH, no dashboard, no other app.

On the Family Nest page, under **Share your library**:

1. **Sign the library in to Tailscale**, once (as the nest's machine): open the link, sign
   in with your server's Tailscale account and press Connect. Then, in Tailscale's
   **Machines** page, open the library machine's (and the nest machine's) **⋯** menu and
   choose **Disable key expiry**: otherwise its sign-in runs out after 180 days and the
   family's streaming and backups stop. The dashboard warns two weeks before.
2. **Add a family member**: their name (their login is made from it), their Tailscale
   login (email), the libraries to share, which films and shows they see, how many of
   their devices may be signed in at once (Jellyfin counts devices signed in, not films
   playing; a Seerr sign-in counts too), the quality, and how many films and seasons they
   may ask for each week. Press **Add the family member**. Their login and password are shown
   **once**: send them now or write them down. NekoServer does not keep the password.
3. Share the library machine with them: in Tailscale's **Machines** page, find
   `<your server>-library`, open its ⋯ menu, choose **Share…** and send it to their
   email. They accept it in their own Tailscale account.
4. In the Jellyfin app they add the server `http://<your server>-library:8096` and sign
   in. For music, a Subsonic app (Amperfy, Symfonium, Feishin) with
   `http://<your server>-library:4533` and the same login. To ask for a film:
   Seerr at `http://<your server>-library:5055` with the Jellyfin login, or Jellyfin's
   search. You approve every request in Seerr.

Each family member's card says all this in their own names, and what they see:

| Which films and shows | What they see | On their card |
| --- | --- | --- |
| Only the ones I pick (the default) | Nothing until you pick titles on their card | "12 titles chosen" |
| Everything except the ones I untick | The ticked libraries, without the titles you untick | "Films except 3" |
| Everything | The ticked libraries, also what is added later | "Everything in Films" |

To pick or untick titles, open **Choose their films and shows** (or **Hide films or
shows from them**) on their card: filter by name, genre, years or rating, press **Show**,
then tick titles one by one or press **Share all shown** (**Hide all shown**). A whole
series counts as one title: its seasons and episodes follow it. NekoServer marks the
titles with a Jellyfin tag of that family member's (`nekoserver-share-…` or
`nekoserver-hide-…`), which their Jellyfin login requires or hides. Music is shared a
whole Navidrome library at a time.

Their logins have their own watch history and favourites, cannot download, delete or
change anything, are hidden from your TVs' sign-in screens, and can be signed in on at
most the number of devices you chose. Everyone shares a **Family picks** playlist in Jellyfin that
any of them can add to. In Seerr they may only ask; nothing is downloaded until you
approve.

**Remove** on their card removes their Jellyfin login first (so they lose access at
once), then the tags on your titles, their Seerr user and their Navidrome login. If an
app does not answer, the card stays with what is left and says so: press Remove again
once it answers. Stop sharing the machine with them in Tailscale too. If the library is
switched off later (no Jellyfin or Navidrome any more, or no family backups kept here),
the family members stay listed on the page, with only Remove, until you remove them.

The limit is your home's upload speed: a film at 8 Mbps needs 8 Mbps of it. Jellyfin
lowers the quality to the cap you chose by converting the film as it plays, which takes
some of the server's power. Jellyfin applies a quality cap only to someone outside the
home, and counts every private address as home, the library machine's too. So NekoServer
writes Jellyfin's home networks out (Dashboard, Networking, LAN networks: the private
ones, as Jellyfin had them) with the library machine's own address taken out, and allows
remote connections; the library machine is then the only thing outside. Your own
devices are not affected. Until that is in place, their card says "(not in force yet)".

## The Recovery Kit

If your server is ever lost, a new server needs the kit to get the backups back.
Without it no new server can open them. Keep it **away from your server**.

**Needs attention** and your phone say it a day after pairing when no Recovery Kit is kept
for a nest, and when the kit kept is from before this server paired again with another slot
(that kit opens only the old slot). A kit saved on a USB key counts by itself, and so does the kit setup was given to rebuild
this server. A kit kept on
paper or in a password manager counts once you say so: press **I keep it on paper** or **I
keep it in a password manager** under **Recovery Kit** (it asks for the PIN, and the page
shows the day). Pairing with another slot makes any kit kept before outdated.

- **On a USB key** (recommended). Under **Recovery Kit**, plug in a USB key, press
  **Look for USB keys**, choose it, and type a **passphrase** twice: 12 characters or more,
  a few words you'll remember, **not** the dashboard PIN. The kit is saved as
  `nekoserver-recovery.kit` on the key (a nest added later gets its own file beside it,
  such as `nekoserver-recovery-n2.kit`), encrypted with that passphrase, and read back to
  check it. Keep the key in a drawer away from the server, or with the nest's owner.
  A different kit already on the key under that name (another home's, or one saved
  earlier or with another passphrase) is never written over: it is kept beside the new
  one as `nekoserver-recovery-kept-<date>.kit`, the page says so, and a restore lists it
  too, with the nest and the day it was saved.
- **On paper or in a password manager.** Press **Show the Recovery Kit** and keep a copy.
  It is the same line as the invite, not encrypted: anyone with it can read the backups.

### Opening a kit by hand

The kit file is OpenSSL's AES-256 with a key made from the passphrase (PBKDF2, 600,000
rounds), so any computer with OpenSSL opens it:

```bash
tail -n +3 nekoserver-recovery.kit | openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a
```

It asks for the passphrase and prints the `NEST1-` line.

## What a backup does

Every 10 minutes the server looks whether a backup is due. A backup:

- shows **Preparing** (connecting to the nest, then looking at the files), then
  **Uploading** with how much is done;
- saves a *restore point* (a restic snapshot) on the nest;
- shows **Backed up** once the restore point is confirmed there (asked back from the
  nest). **Last successful backup** changes only then;
- shows **Backed up, some files skipped** when files could not be read (open in another
  program, no permission). The restore point holds everything else, and the page lists
  the files skipped. When a thousand files or more, or a tenth of them, could not be read
  (a drive gone half-way, changed permissions), the backup still reaches the nest but is
  **not** counted as a backup: the page says it failed, names what was skipped, and
  **Last successful backup** stays as it was, so Needs attention says it at once.

**Always included.** Besides your folders, every backup takes what the apps need to come
back on a new server, from the media drive, those of them this server has: the list of app
passwords (`backups/password-lists`, sealed with your backup password), the nightly backup
of the apps' settings (`backups/media-applications`), Immich's weekly database copies
(`backups/immich-database`: albums, people, faces) and Nextcloud's nightly backup
(`backups/nextcloud-nightly`: its settings, program and database). They go also when no
folder is chosen, and count toward the slot; the page lists them with their size. When the
slot is too small for everything, they go first: after a backup that did not fit, they are
saved on their own, so the nest holds a restore point a new server can bring the apps back
from. They do not hold your photos or Nextcloud's files: choose those folders (Immich's
library, Nextcloud's files folder) for them to come back.

**When it fails**, it waits and tries again by itself: after 2, 5, 10, 20, 40, 60, 60 and
60 minutes, 9 tries in all, also across a restart of the server. That is about four hours,
or up to about seven when the nest does not answer at all, because restic itself waits
up to 15 minutes for it on each try. Each try runs the same backup again; it never runs
twice at once. The page says **Waiting to retry** and when.

A cut-off upload loses little: restic saves the list of what reached the nest (its index)
every 10 minutes, and the next try sends only what is not on that list. At most the last
10 minutes or so of upload is sent again.

Some failures are not tried again, because waiting changes nothing. They are shown at once:

| The page says | What to do |
| --- | --- |
| **The nest is full: this backup did not fit in the slot … Your earlier backups are safe.** | Ask the nest's owner for a bigger slot (see [Making a slot bigger, or removing it](#making-a-slot-bigger-or-removing-it)), or back up fewer folders. Nothing already on the nest is touched. When it says what the apps need was saved on its own, a new server can still bring the apps back. |
| **The nest refused this home's login or key.** | The slot was removed or the invite changed. Ask the nest's owner for a new invite. |
| **The nest does not have this home's slot right now** | The slot was removed, or its drive is not connected at the nest. Ask the nest's owner whether their page says **Its drive is not connected** for your slot before anything else: a slot made again is empty. |

The nest measures its slot's whole disk, and says **Nearly full** at 95%. Your server can
measure only what its restore points use, a little less than the nest's disk shows, so it
says the slot is **at least** that full, and **Nearly full** from 90%. After a backup that did
not fit it measures again, so the page never shows an old figure beside **The nest is full**.

## Making a slot bigger, or removing it

On the nest, under the slot, open **Change size or remove**:

- **Make it bigger**: type the new size and press the button. The slot stays in use
  while it grows, and the new room is set aside on the media drive at once (the drive
  needs that room plus 2 GB free). A slot is never made smaller. Then tell the family
  member the new size: on their dashboard, under **What is backed up, and when**, they
  enter it as **Size of your slot at the nest**, so their page measures against it.
- **Remove the slot**: type the slot's name and press **Delete <name>'s backups and the space kept for them** (the button shows the slot's own name). Its login
  stops working at once, and the slot with every backup in it is deleted for good. It is
  refused while the daily tidy-up is at work, and while a backup is at work in the slot
  (its login is removed then too, so the backup stops); try again a few minutes later.
  The slot is that family's **off-site copy**, the one that survives a fire or theft at
  their home. **Tell them before you remove it**: NekoServer tells them only when their
  next backup fails, and until they pair with another nest they have no copy away from home.
  Removing a slot is never the way to fix a slot whose badge says **Its drive is not connected**,
  nor the way to a new invite while the family has lost theirs: it deletes their backups,
  which may be the only copy they have left. A new invite for an existing slot is planned
  for a later release; until then, see "No Recovery Kit" in RECOVERY.md.
- **Switching Family Nest off** on setup's first page (or only its keeping of family
  backups) stops the backup service, so the families whose slots are kept here can no
  longer back up or restore from here, until it is switched on again; their backups stay on
  the media drive. Setup names those slots and asks you to type `switch off` (in the setup
  window or the terminal); anything else keeps Family Nest on. An unattended run (an
  upgrade from the dashboard) never stops it while it keeps someone's backups, and says so.
  **Tell them first.**
- A slot on a Btrfs media drive made by an older NekoServer says so on its card: its room
  is copy-on-write, so its backups can fail once other files fill the drive. Make a new
  slot for that family member, send them its invite, and remove the old slot once their
  backups reach the new one. When a second slot of that size does not fit on the drive,
  the card says so: free room first, or remove the old slot and make it again, which
  loses its backups. Either way the family member needs the new slot's invite.

## Old backups (on the nest)

The nest, not the family member's server, removes old restore points: the family member's server can't remove anything.

- Each slot has **How many old backups are kept**: daily (7), weekly (4) and monthly (6)
  restore points. Daily keeps the last restore point of each day, so an earlier one from
  the same day is removed at the next tidy-up.
- The newest backup holding each folder is kept too, as long as the rule keeps any backup
  that old: a folder on a drive plugged in only now and then keeps its last copy.
- **Show what the next tidy-up removes** (a dry run) lists exactly the restore points the
  next tidy-up removes. The tidy-up removes those and nothing else; a backup that arrives
  after that look is never removed by it. Once the keep numbers are changed, or the look is
  more than 6 hours old, the page says it is out of date instead of listing it (the tidy-up
  then looks again for itself).
- The tidy-up runs once a day at the time set under **When old backups are removed** (13:00 by default: family backups
  run at night), never while a backup is coming in. **Remove old backups now** runs it at once, in every slot.
- Before freeing the room, it checks the slot has room to do it. If not, it removes the
  restore points and leaves the freeing of room to a later tidy-up, so the slot never
  ends up half done.
- **Restore points dated in the future.** The keep rules count the newest days, weeks and
  months by each restore point's own date, so restore points dated ahead (made by a server
  whose clock is wrong, or added by someone with the family's key) would take every place
  the rules keep. When a slot holds one dated more than a day ahead, the tidy-up removes
  nothing from it, and Needs attention says so on both servers in the same words; the dry
  run lists them under **Dated in the future**. Once both households know which they are
  (their dates and IDs are on the slot's card), the nest's owner removes them by hand, in
  a terminal on the nest, with the slot's ID and the restore points' IDs:

  ```bash
  sudo restic --no-cache -r /srv/nekoserver-nest/<slot> --password-file /srv/nekoserver/nest/private/host/<slot>.key forget <ID> <ID>
  ```

  (`/srv/nekoserver` is the app SSD; restic is `/usr/local/lib/nekoserver-nest/restic` where
  setup installed its own.) The next tidy-up then works as before. Until then the slot only
  grows.
- **The weekly check.** Once a week, after the day's tidy-up, the nest checks each slot it
  keeps on its own disk with its own key (`restic check`), and reads one part of the
  slot's data back, comparing it with what was saved: the whole slot is read every 12 weeks
  (a slot holding more than 600 GB: about 50 GB a week, so every 40 weeks for 2 TB, at most a
  year). It runs at the lowest priority, never beside the tidy-up or while a backup or
  restore is at work in the slot, and stops after six hours (that part is read again the
  next day). The slot's card shows the last check. When it finds damage, Needs attention
  (critical) asks the nest's owner to tell the family to make a fresh backup to another
  place, and to check the media drive; the same part is read again the next week. The
  family's server cannot see this check: it reaches only its own backups at the nest.

## Getting files back

### On the same server

**Restore files** → **Show the restore points**, choose one, then under **What to restore**
keep **Only the folders ticked below** and tick the folders (or choose **Everything in this
restore point**), choose **Into this new folder**, and press **Restore into the new
folder**. What you choose stays chosen while the page refreshes; when the nest's tidy-up
removes the restore point you chose, the card says so and waits for you to choose another.
Restored files always go to a new or empty
folder, so nothing on the server is overwritten. Every file is checked as it is written.
The new folder is open to every user of the server; each file in it keeps its own owner
and permissions, as it had when it was backed up.
A restore whose files would not fit on that folder's drive, with 2 GB to spare, is
refused before it starts, and says how much it needs and how much is free. A folder on a
drive that is not mounted now (one /etc/fstab mounts) is refused too, and names that
drive: its files would go onto the system disk, under the drive's empty folder.


**Bring back one file.** Under **Bring back one file** on the same card, press **Look
inside**: the restore point opens at the folder that was backed up. Click a folder to
go into it (**Up** goes back), and press **Bring back a copy** next to a file. Each file comes
back into a new folder of its own, next to the restore's folder (the file's name added),
under its full path, so nothing is overwritten. Folders are listed one at a time, so even
a very big backup opens quickly; a folder with more than 2,000 entries shows the first
2,000 (restore the whole folder for the rest).

### On a new server, after the old one is lost

You need: **the Recovery Kit** (the USB key and its passphrase, or the `NEST1-` line), and
the nest reachable (shared with your new server's Tailscale account, step 2 above).

1. Install NekoServer and switch on **Family Nest** on the first page.
2. Right after Tailscale and the drives, before the apps, setup asks **Restore your
   folders from a Family Nest?** Choose **Restore from a Family Nest**. Sign in to
   Tailscale when setup asks: the restore needs it. Left for later, the apps are set up
   first, and the question comes when you run setup again; a file an app has made by
   then is kept and not replaced from the backup, so sign in first on a server that
   replaces a lost one.
3. **Where is your Recovery Kit?** Plug in the USB key and choose it from the list (press
   **Look again** if you plugged it in just now), then type its passphrase. Or choose
   **I will type the kit** and paste the `NEST1-` line.
4. Setup pairs with your slot on the nest, tests the connection, and lists the restore points,
   newest first, each with every folder it puts back and how many files and GB it holds.
   Choose one whose folders you know. The newest restore point from before this pairing is
   always in the list, even after nights of new backups. A nest that does not answer now
   (asleep, offline for the night) leaves the apps to start with empty folders, and the
   next `sudo bash install.sh` asks again. Meanwhile no backup goes to that nest while it
   holds restore points from before this server was paired with it: once it is reached,
   the page and Needs attention say **Backups to <name> wait: it holds backups from before**.
   They wait until setup's restore into the folders' own places has completed (with no
   folder left out), or until you choose **Start new backups** on the Family Nest page,
   which you do only when you do not need them (or have restored what you need into new
   folders from the page): new backups then push them out at the nest's tidy-up over the
   coming weeks and months.
5. The restore starts. Every folder is restored in its place. A file already there is
   kept, never overwritten, so a folder on a drive that survived only gets back what it
   is missing, not a second copy. Before restic starts, each folder's size is set against
   the room on its drive, with 2 GB to spare (less what is in the folder already, so a try
   after a cut-off one asks only for the rest): a folder that does not fit is left out and
   named, and the others are restored. What the apps need to come back (see **Always
   included**) goes back in its place on the media drive, before the apps are set up: setup
   then finds Nextcloud's backup there (and offers to bring Nextcloud back, when Nextcloud's
   files folder came back too), and the recovery menu finds the app settings and the list of
   app passwords. Immich's database copy is loaded by hand: RECOVERY.md says how. The new
   server's nightly backups keep these copies, as backups from before a new drive, until you
   restore from them or let them go on the Backups page. Setup waits for the restore and says how long it has run, so
   the apps start with their files in place. Ctrl+C stops setup there and lets the restore
   go on in the background: the dashboard's Family Nest page says when it has finished,
   and running `sudo bash install.sh` again then starts the apps (run before that, it
   waits for the restore first). A restore that stops before it has finished (the
   connection lost, a power cut, a drive not plugged in) stops setup before the apps
   start; run `sudo bash install.sh` again and it asks again, to restore into the same
   places. What was restored so far is kept. In a folder that was missing or held no files
   (only empty folders or lost+found) before the first try, a file it cut off part-way is written again; a folder that held files keeps them.
   A file you put into such a folder after the cut-off try is never written over: that
   folder is then restored like one that held files, and setup says a file there may be
   half written, so you can restore it into a new folder too and compare.
6. Backups go on to the same slot, with the same folders, once the restore has completed.
   Until then they wait, and **Back up now** too: the Family Nest page and the alerts say
   so. Run `sudo bash install.sh` to finish the restore, or answer No to it there. A
   folder left out (no room, or its drive not here) keeps the backups waiting too, so they
   cannot push out its only copy: restore it from the Family Nest page into a folder on a
   drive with room, then choose **Start new backups**.

A folder whose place is not on the new server (the home folder of an old Linux user name,
or a drive that is not connected), or that does not fit on its drive, is left out, and the
others are restored. Setup names the
folders left out and goes on; restore those from the dashboard into a folder you choose.
A folder left out that a try cut off part-way was writing into may keep a half-written
file: once its drive is back, restore it into a new folder and keep that copy.

A new disk for Linux, with the app SSD kept: the server is still paired, and setup asks
the same question when a folder chosen for the backups is missing on it. It asks on that
new Linux only, until it is answered: a folder renamed or a USB disk unplugged later, on a
server that kept its Linux, does not bring the question back.

When the nest did not answer, or the restore did not finish, the next `sudo bash
install.sh` asks again. Answered No, or skipped the restore point, setup does not ask
again. The dashboard can pair with the kit (**Invite or Recovery Kit**) and restore too, but
only **into a new folder** of your choice, never into the folders' own places: copy the
files back yourself afterwards, then choose **Start new backups**.

**What to keep, so a new server can get everything back:**

| Keep | Where | Why |
| --- | --- | --- |
| The Recovery Kit (USB key) **and** its passphrase | Away from the server | Opens the backups. Without both, nobody can. |
| Or the `NEST1-` line | Password manager or paper, away from the server | The same, without a passphrase. |
| The nest's Tailscale share | The nest owner's admin console | So the new server can reach the nest. |

## Security notes

- Every slot has its own login; rest-server's `--private-repos` keeps each login to its
  own repository, and `--append-only` lets a login add but never delete or overwrite.
- The repository password and the login are kept on the server only in a root-only file
  (`<app SSD>/nest/private`, mode 600). They are never in a command line, a log or
  `my-config.json`; restic's own messages are cleaned of them before they are saved.
- The nest's own login to each slot (to remove old backups) is a separate restic key that
  never leaves the nest (root only). Like the family's own key, it opens the slot's
  repository: restic has one master key per repository. So it can also add a restore
  point, and read what the family sent: their chosen folders and what is always included
  (the apps' settings and Immich's and Nextcloud's database copies; the list of app
  passwords stays sealed with their backup password). A restore onto a new server puts each folder of the chosen restore point back in
  its own place, as root, except the system's own folders: setup names every folder of
  each restore point, so choose one whose folders you know.
- The backup service is published on Tailscale addresses only: the nest's own machine,
  and this server's own Tailscale address, kept for slots made before the nest had a
  machine of its own (2.0.0-rc.3) or while it was not signed in (before 2.0.0-rc.12).
  The home network has no route to them, but a device there that is set up by hand to
  route this server's Tailscale address through it can still reach the service's login,
  where each slot's own login is needed.
- The dashboard PIN decides what is backed up and to which nest: any folder outside the
  system's own may be chosen, folders readable by root only included, and a restore writes
  the files back as root, with the owners and permissions the backup holds, except that no
  restored program runs as its owner (its set-user-ID and set-group-ID bits are taken off)
  and device files are left out. Files that were in a folder before the restore wrote
  there are left exactly as they were. Keep the PIN as private as the server's admin password.
- The nest's Tailscale machines and the backup service follow their makers' releases
  (`tailscale/tailscale:stable`, `restic/rest-server:latest`) on the weekly update nights,
  after the settle days. Each update is checked before it is kept: the machines must still
  be the same signed-in Tailscale machines, and the backup service must take a login made
  with its own tool (one the check adds for itself and removes afterwards: the nest keeps
  only the hashes of the family members' logins), refuse a wrong password, and run with
  `--append-only` and `--private-repos`. Otherwise the previous image is put back. A family
  member's backup that runs during the minute the service restarts fails that once and
  goes on at its next time (MONTHLY-MAINTENANCE.md, "Parts beside the apps").

## Test results

Checked on 2026-11-30 with restic 0.18.1 and rest-server 0.14.0 on one Linux machine
(`tests/nest-real-tests.sh`, also run by CI). The two servers are two folders on the same
machine, talking over 127.0.0.1 instead of Tailscale.

| Acceptance test | Result |
| --- | --- |
| 1. Back up, restore, files are the same (checked by hash) | Passed (loopback, not over Tailscale) |
| 2. An upload cut off mid-way is tried again, resends only what restic had not indexed, and is never shown as a success | Passed: 800 MB at 6 Mbps, cut after restic saved its index (12 minutes in); the retry sent 287 MB, the rest was already at the nest. Not a success until the retry was confirmed |
| 3. Only the restore points the dry run listed are removed, and the backing-up side can't remove any (append-only: 403) | Passed |
| 4. A full slot says so, keeps its earlier restore points, and they still restore | Passed |

**Still needs two real networks:** test 1 over Tailscale between two homes (behind two
routers, one of them CGNAT), the **direct** and **relayed** answers of the connection
test, and the Tailscale share and access rule keeping everyone else out. One machine
can't show those.

### restic versions

Family Nest needs restic 0.17.0 or newer: a restore leaves the SELinux label of each file
to the computer it lands on (`--exclude-xattr security.selinux`), which older restic can't.
Without it, a Debian server's backup restored onto Fedora (restic 0.19) reported every file
as an error, though every byte was in place. Debian 12 (0.14) and Ubuntu 24.04 (0.16)
get restic 0.18.1 from setup; Fedora's own (0.19) is used as it is. restic 0.17 and later
stop at once on a full slot or a refused login.
