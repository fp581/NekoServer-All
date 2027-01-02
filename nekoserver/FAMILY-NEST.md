# Family Nest

**New here?** Follow the short guide first. Everything below it explains the details.

## The short guide

Family Nest keeps a second copy of your photos and files at another home. If you lose your
server, you can restore your files from that copy with your Recovery Kit.

**Who goes first?** If you are backing up your files to your parents' server, your parents start
with **Home A**. You follow **Home B** once you receive their message.

**Both homes** need NekoServer 2.0.0 or later, signed in to their own Tailscale account. On each
server, open **Add apps** on the dashboard and add **Family Nest - backups with family**, or switch it
on under **Optional extras** in setup.

**Choose someone you trust.** Your files are encrypted, but Home A's server holds a key that can
open them.

### Home A: I'm providing storage

**1. Make room for backups**

1. Open **Family Nest** and select **Sign the nest in to Tailscale**. Open the link, use the account
   your server already uses and select **Connect**. You only do this once.
2. Under **Store a family member's backups here**, enter their name and a size, such as 100 GB.
3. Select **Make room for their backups**. After a few seconds, select **Show the invite**.
4. Copy the invite into line 2 of the message below. It is shown only once, so copy it right away.
   Don't send the message yet.

**2. Create a one-time sharing link**

1. Open [Tailscale's Machines page](https://login.tailscale.com/admin/machines) and find the machine
   whose name ends in **`-nest`**.
2. Open its **⋯** menu, select **Share…**, then the **Copy invite link** tab.
3. Leave **Reusable link** off. Select **Copy share link** and paste the link into line 1 of the message
   below.
4. Open the same **⋯** menu again and select **Disable key expiry**. Otherwise Tailscale asks for a new
   sign-in after about 6 months, and the backups stop until then.
   [How key expiry works](https://tailscale.com/docs/features/access-control/key-expiry)

**3. Send one private message**

Fill in both lines and send the message in a private chat, not by email. Anyone who has the invite can
open the backups.

> I've made room for your backups. Please follow these steps in order.
>
> 1. Open this link and accept it with your server's Tailscale account: [Tailscale link]
> 2. Open Family Nest on your server and paste this invite: [Family Nest invite]
>
> Then select **Connect to this nest** and **Test the connection**.

**Home A is done.** Keep your server on and connected to the internet, so it can receive backups.

### Home B: I'm backing up my files

**1. Open the link in line 1**

Before you accept, check that you are signed in with **the same Tailscale account your NekoServer uses**.
Then accept the share.

**2. Paste the invite from line 2**

1. Open **Family Nest** on your server.
2. Paste only the invite. It starts with `NEST1-`.
3. Select **Connect to this nest**, then **Test the connection**.
4. When you see **Connected**, continue.

**3. Set up daily backups**

1. **Photos (Immich)** and **Nextcloud files** are ticked already. Untick what you don't want at the
   other home. Add other folders, one per line, and choose a time.
2. Select **Save settings**.
3. Select **Show the Recovery Kit** and save it somewhere you can reach even if you lose your server,
   such as a password manager. Then select **I keep it in a password manager**, so the dashboard stops
   reminding you.

> **Without the Recovery Kit, you can't restore your files if you lose your server.**

The first backup starts by itself. After that, backups run every day at the time you chose.

**Want to store each other's backups?** Follow the guide again with the homes swapped.

### If something doesn't work

| What you see | What to do |
| --- | --- |
| **Failed to accept invite** (Tailscale) | Check that you are signed in to your own Tailscale account (the one your server uses), not the one that shared the server. Then open the link again. |
| **Step 1 is missing** | The Tailscale share isn't accepted yet. Open the link in line 1, accept it, then select **Test the connection** again. |
| The Tailscale link has expired or was already used | Ask Home A for a new link for the same **`-nest`** machine. Unused links stop working after 30 days. [Tailscale's help on sharing](https://tailscale.com/docs/features/sharing) |
| **The nest is offline** | Ask Home A to check that their server is on and connected to the internet. Backups try again by themselves. |
| **You can't add it on this server** (Add apps) | Follow the steps on that card. You may have to run setup in a terminal and restart the server. |

## How it works

Family Nest backs up your photos in Immich, your Nextcloud files and the folders you add to a
family member's NekoServer in another house. In return, you give them room on your server for their backups. If a fire, a flood
or a burglary takes your server, there is still a copy in the other house.

- **No router settings.** Both servers talk over Tailscale, which works behind any home
  router, also behind a provider's shared address (CGNAT). No port is opened.
- **Encrypted before it leaves.** Your server encrypts your files before it sends them,
  and only a key opens them. The key that opens them is in the invite. The nest's
  owner sees it once, when they send it to you. Their server also stores a key of its own,
  to delete your old backups. Either key opens your backups, so choose a nest you trust.
- **You can see what they can see.** Your backup card has **What <their name> can see**.
  They see how big your space is, how much of it is used, when your last backup came in,
  and the time of each backup. If your backups stop for 3 days, their dashboard (and their
  phone alerts, when those are on) tell them, so they can ask you.
- **Backups can't be erased from your side.** Your server can only add backups. The server
  that stores them deletes old ones, on its own schedule, so a virus on your computers
  can't delete them. If a space holds a backup dated more than a day in the future, the
  clean-up of old backups deletes nothing from it until someone has looked (see
  [Old backups](#old-backups-on-the-nest)). So such backups cannot push the real ones out
  either.
- **What the apps need comes along.** Besides your photos, files and folders, every backup takes
  what the apps need to come back on a new server (see [What a backup does](#what-a-backup-does)).
- **A fixed amount of room.** Each family gets a *space* with a size in GB that it can't
  grow past on its own, so one family can't fill the other's drive. The nest's owner can
  make a space bigger later.

Family Nest is new in 2.0.0. Try it with folders you also store elsewhere before you rely
on it.

## Words used here

| Word | What it is |
| --- | --- |
| **Nest** | The server that stores a family member's backups. |
| **Space** | The room one family has on a nest: a size in GB, a login and one backup repository. In commands and file names it is called a *slot*. |
| **Invite** | One line starting with `NEST1-` that the nest makes for a space. You paste it on your own server to connect. |
| **Recovery Kit** | The same line, stored safely away from your server, so a new server can get your files back. |

## What you need

- NekoServer 2.0.0 or later on **both** servers, with Tailscale signed in (setup does it).
- On the nest, free room on the media drive for the space, plus 2 GB.
- On setup's first page, under **Optional extras**, switch on **Family Nest - backups with
  family** on both servers. Setup installs restic and OpenSSL. Family Nest needs restic 0.17.0 or newer. Where the
  system's own is older (Debian 12 has 0.14.0, Ubuntu 24.04 0.16.4), setup installs restic 0.18.1 from restic's own
  GitHub releases instead, after checking it is the published file. On the nest, setup also
  starts the backup service (rest-server), on its Tailscale address only.

The family's computers (Windows, Mac, phones) are not set up directly. Your NekoServer
backs up what is on it: Immich's photos and Nextcloud's files by itself, and any folder you
add, such as the shared folders your computers save to.

## Setting it up on two servers, in detail

Two servers take part: **the nest**, which stores the backups, and **the family member's
server**, which backs up to it. The nest's owner does steps 1 and 2, and the family member
does step 3. The dashboard uses the names you give: the space's **Who it is for** on the
nest, and the household name in the invite on the other server. Each step is on the
dashboard's **Family Nest** page, which asks for the dashboard PIN.

### 1. The nest's owner makes a space

1. Once, before the first space: on the nest's dashboard, open **Family Nest**. On the card
   **The nest on Tailscale**, press **Sign the nest in to Tailscale**, open the link, sign in
   with your server's Tailscale account and press Connect. This gives the nest a Tailscale
   machine of its own, named like `<your server>-nest`, that runs only the backup service.
   In Tailscale's **Machines** page, open its **⋯** menu and choose **Disable key expiry**.
   You can't make a space until the nest is signed in, because every invite names this machine.
2. Under **Family backups stored here**, find the card **Store a family member's backups here**.
3. Fill in **Who it is for** (the family member's household name) and **Size (GB)**. If you
   like, also fill in **Their Tailscale login (email)**. Then press **Make room for their
   backups**. The room is set aside on the media drive at once. **Your household's name, as
   they will see it** goes into the invite, and is filled in again for the next space. An
   invite you already gave keeps the name it had.
4. Press **Show the invite**. It is shown **once**, then deleted from the nest.
   **Copy** it and send it to the family member in a private way (a message app, a phone
   call). Not by email: anyone with the line can read their backups.

### 2. The nest's owner shares the nest over Tailscale

Two homes usually have two Tailscale accounts. The space's card on the nest's dashboard has
these steps under **Let *name* reach this nest (Tailscale)**, with links to Tailscale's admin
console. It stays open until backups come in.

1. **Share the nest machine with the family member.** Press **Open Machines** and find the
   nest machine (`<your server>-nest`). Open its **⋯** menu, choose **Share…**, and send the
   share to the family member's Tailscale login (the space's **Their Tailscale login**, if
   you gave one). **They must accept it** (next step), or their server cannot see the
   nest. The nest machine runs only the backup service, so they reach that and nothing
   else on your server.
2. **Only if your Tailscale policy is strict** (you changed it so that people you share a
   machine with reach only what a rule allows): press **Open Access controls**. Add the rule
   shown (its **Copy** button copies it) to the policy file, inside its `grants` list, or
   as that list if there is none. Then save. It looks like this:

   ```json
   {"grants": [{"src": ["family-member@example.com"], "dst": ["100.101.102.103/32"], "ip": ["tcp:8765"]}]}
   ```

   If you gave no login for the space, the rule says `family-member@example.com`. Put their
   Tailscale email in its place. A new Tailscale account needs no rule.

If both servers are in one Tailscale account, skip the share.

A space made by an older NekoServer, before the nest had a machine of its own, names your
whole server in its invite. Its card says to share your server and add the rule, under
**Let *name* reach your server (Tailscale)**. Under Tailscale's default policy, sharing the
whole server lets the family member reach everything it offers over Tailscale, not only the
backup service: the dashboard and every app's sign-in page too. The rule limits them only
under a strict policy. To share only the backup service, make a new space for them, send
them its invite, and delete the old space once their backups reach the new one.

**On the family member's side: accept the share.** Tailscale emails them a link. They
open it while signed in to the Tailscale account their server uses, and accept. The nest is
then in their **Machines** list, among the machines shared with them. Their dashboard
says this under **Reaching *name* over Tailscale** on the backup card, with an **Open
Machines** link to check.

### 3. The family member connects

1. On the family member's dashboard, open **Family Nest**. Under **Back up this home to a
   family nest**, paste the invite into the box (**Invite or Recovery Kit**) and press
   **Connect to this nest**.
2. Press **Test the connection**. It tells these apart:
   - **Connected. Your backups can reach the nest.** It also says whether the connection is
     **direct** or **relayed through Tailscale** (a relay works, only slower).
   - **Step 1 is missing: *name*'s server is not shared with your Tailscale.** The nest's
     owner has not shared the server with your Tailscale login, or you have not accepted
     the share. Having shared your own server with them does not count: each side shares
     its own.
   - **Step 2 is missing: *name*'s server is in your Tailscale and online, but its backup
     service does not let your server in.** The access rule is missing (or leaves you out),
     or Family Nest is switched off on the nest.
   - **The nest is offline.** The nest is switched off, not on the internet, or not
     connected to Tailscale (even while Tailscale still lists it as online for a while).
     Backups wait and try again by themselves.
   - **The nest refused your server's login.** The space was deleted, or the invite is an old one.
   - **The nest accepted the login, but the backup key in the invite is wrong.** Paste the
     invite again, exactly as you were given it.
   - **The nest can't find your space right now.** The space was deleted, or the drive
     it is stored on is not connected at the nest. Ask the nest's owner whether their
     Family Nest page says **Its drive is not connected** for your space. If it does, the
     drive needs connecting (or the server a restart), and your backups are still there.
     The space must **not** be deleted and made again: that deletes the backups in it.
3. Under **What is backed up, and when**, **Photos (Immich)** and **Nextcloud files** are ticked
   (only the apps your server has are shown). Untick what should not go to this nest. Under
   **Other folders on this server, one per line**, add any other folder. Choose **Every day at**
   a time (or **Only when I press Back up now**). If you like, set an **Upload speed limit
   (Mbps)**, so the backup leaves room on your internet. Press **Save settings**.
4. **Save the Recovery Kit** (next section).

The first backup starts by itself, within about ten minutes of your server reaching the nest,
or at the time you chose if that is still to come today. It does not wait for you to untick
anything, add folders or save the Recovery Kit. It holds your photos in Immich, your Nextcloud
files and what the apps need (see [What a backup does](#what-a-backup-does)). To back up other
folders before the next daily backup, press **Back up now** once you have saved them. If you
chose **Only when I press Back up now**, no backup starts by itself.

## More than one nest

A second family member can store a copy too, in another house. If one nest is switched
off or lost, the other still has your backups. Once the first nest is connected, go to
**Back up to one more nest**, paste their invite and press **Connect to this nest too**.
You can have up to 4 nests in all.

Each nest has its own cards under **Also backing up to *name***: its folders and
time, its backups, and its own **Recovery Kit**. Save each kit: a kit opens the backups at
its own nest only. The backups to each nest run on their own, so a slow or offline nest
does not hold up the others. The **Alerts** page and your phone tell you when the backups to
any nest failed, or have not worked for 3 days. (Not when its time is set to **Only when I
press Back up now**: then only **Back up now** backs up, and the card shows the last
backup.) They also tell you when no up-to-date Recovery Kit is saved for a nest.

**Never connect two servers to one space.** A second server connected with the same
invite or kit (a rehearsal of a disaster on a spare computer, say) adds its backups to the same
space. The clean-up of old backups at the nest then counts them with the real ones, and
can push the real ones out. A server connected anew to a space that already holds backups
from before waits before it backs up there (see [On a new server](#on-a-new-server-after-the-old-one-is-lost)).
But once you choose **Start new backups**, both servers' backups mix. To rehearse, use a
space of its own, made for the rehearsal, and delete it afterwards.

**Stop sending backups to *name*** ends the backups to a nest you added later. Your
backups there stay until its owner deletes your space. The first nest has no such button: it is
changed by pairing with another invite. The backups at the old nest are not deleted: they
stay there until its owner deletes your space, and your old Recovery Kit opens only them.
Save the **Recovery Kit** again after the new pairing: it is the only one that opens the
backups at the new nest.
Neither works while files are being brought back from that nest. The page then says to
try again once that has finished.

## Share your library

A server that stores family backups can also share films, shows and music with family, by
streaming. Nothing is copied to them, no disk fills up, new films are there at once, and
you take access back with one click. It needs Jellyfin or Navidrome on your server. What you
may share depends on where the films came from: share only what you have the right to.

Setup gives the library a Tailscale machine of its own, named like `<your server>-library`.
It offers only Jellyfin (port 8096), Navidrome (port 4533) and Seerr (port 5055, for
asking for films), whichever of them you have. Shared with a family member, it lets them
reach those and nothing else on your server: no SSH, no dashboard, no other app.

On the Family Nest page, under **Share your library**:

1. On the card **The library on Tailscale**, press **Sign the library in to Tailscale**,
   once, as for the nest's machine. Open the link, sign in with your server's Tailscale
   account and press Connect. Then, in Tailscale's **Machines** page, open the library
   machine's (and the nest machine's) **⋯** menu and choose **Disable key expiry**.
   Otherwise its sign-in runs out after 180 days, and the family's streaming and backups
   stop. The dashboard warns you two weeks before.
2. On the card **Add a family member**, fill in their name (their login is made from it),
   their Tailscale login (email), the libraries to share, which films and shows they see,
   how many of their devices may be signed in at once, the quality, and how many films and
   seasons they may ask for each week. Jellyfin counts devices signed in, not films
   playing, and signing in to Seerr counts too. Press **Add the family member**. Their
   login and password are shown **once**: send them now or write them down. NekoServer
   does not store the password.
3. Share the library machine with them. In Tailscale's **Machines** page, find
   `<your server>-library`, open its ⋯ menu, choose **Share…** and send it to their
   email. They accept it in their own Tailscale account.
4. In the Jellyfin app, they add the server `http://<your server>-library:8096` and sign
   in. For music, they use a Subsonic app (Amperfy, Symfonium, Feishin) with
   `http://<your server>-library:4533` and the same login. To ask for a film, they use
   Seerr at `http://<your server>-library:5055` with the Jellyfin login, or Jellyfin's
   search. You approve every request in Seerr.

Each family member's card says all this in their own names, and what they see:

| Which films and shows | What they see | On their card |
| --- | --- | --- |
| **Only the films and shows I pick** (the default) | Nothing until you pick titles on their card | "12 titles chosen" |
| **Everything in the ticked libraries, except the ones I untick** | The ticked libraries, without the titles you untick | "Films, except 3 hidden titles" |
| **Everything in the ticked libraries, also what is added later** | The ticked libraries, also what is added later | "Everything in Films" |

To pick or untick titles, open **Choose their films and shows** (or **Hide films or
shows from them**) on their card. Filter by name, genre, years or rating and press **Show**.
Then tick titles one by one, or press **Share all shown** (or **Hide all shown**). A whole
series counts as one title: its seasons and episodes follow it. NekoServer marks the
titles with a Jellyfin tag for that family member (`nekoserver-share-…` or
`nekoserver-hide-…`). Their Jellyfin login then shows only the tagged titles, or hides
them. Music is shared one whole Navidrome library at a time.

Their logins have their own watch history and favourites. They cannot download, delete or
change anything, are hidden from your TVs' sign-in screens, and can be signed in on at
most the number of devices you chose. Everyone shares a **Family picks** playlist in Jellyfin that
any of them can add to. In Seerr they can only ask. Nothing is downloaded until you
approve.

**Remove *name*** on their card deletes their Jellyfin login first, so they lose access at
once. Then it deletes the tags on your titles, their Seerr user and their Navidrome login.
If an app does not answer, the card stays with what is left and says so. Press the button
again once the app answers. Also stop sharing the machine with them in Tailscale. If the
library is switched off later (no Jellyfin or Navidrome any more, or no family backups
stored here), the family members stay listed on the page, with only the Remove button,
until you remove them.

The limit is your home's upload speed: a film at 8 Mbps needs 8 Mbps of it. Jellyfin
lowers the quality to the limit you chose by converting the film as it plays, which takes
some of the server's power. Jellyfin applies a quality limit only to someone outside the
home, and it counts every private address as home, the library machine's too. So NekoServer
writes out Jellyfin's home networks (Dashboard, Networking, LAN networks: the private
ones, as Jellyfin had them), leaving out the library machine's own address, and allows
remote connections. The library machine is then the only thing outside. Your own
devices are not affected. Until that is in place, their card says "(not active yet)".

## The Recovery Kit

If your server is ever lost, a new server needs the kit to get your backups back.
Without it, no new server can open them. Store it **away from your server**.

The **Alerts** page and your phone remind you a day after you connect if no Recovery Kit is
saved for a nest. They also remind you when the kit you saved is from before your server
connected again to another space (that kit opens only the old space). A kit saved on a USB
key counts by itself, and so does the kit setup was given to rebuild this server. A kit
you store on paper or in a password manager counts once you say so. Press **I keep it on
paper** or **I keep it in a password manager** on the **Recovery Kit** card (it asks for the
PIN, and the page shows the day). Connecting to another space makes any kit saved before
out of date.

- **On a USB key** (recommended). On the **Recovery Kit** card, plug in a USB key, press
  **Look for USB keys** and choose it. Type a **passphrase** twice: 12 characters or more,
  a few words you'll remember, **not** the dashboard PIN. Press **Save the kit on this USB
  key**. The kit is saved as `nekoserver-recovery.kit` on the key (a nest added later gets
  its own file beside it, such as `nekoserver-recovery-n2.kit`), encrypted with that
  passphrase. NekoServer reads it back to check it. Keep the key in a drawer away from the
  server, or with the nest's owner. A different kit already on the key under that name
  (another home's, or one saved earlier or with another passphrase) is never written over.
  It stays beside the new one as `nekoserver-recovery-kept-<date>.kit`, and the page says
  so. A restore lists it too, with the nest and the day it was saved.
- **On paper or in a password manager.** Press **Show the Recovery Kit** and store a copy.
  It is the same line as the invite, not encrypted: anyone with it can read the backups.

### Opening a kit by hand

The kit file is OpenSSL's AES-256 with a key made from the passphrase (PBKDF2, 600,000
rounds), so any computer with OpenSSL opens it:

```bash
tail -n +3 nekoserver-recovery.kit | openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a
```

It asks for the passphrase and prints the `NEST1-` line.

## What a backup does

Every 10 minutes, your server looks whether a backup is due. A backup:

- shows **Preparing** (connecting to the nest, then looking at the files), then
  **Uploading** with how much is done;
- saves a backup (a restic snapshot) on the nest;
- shows **Completed** once the nest confirms the backup is there (your server asks it
  back). The time of the last completed backup changes only then;
- shows **Completed, some files skipped** when some files could not be read (open in
  another program, no permission). The backup holds everything else, and the page lists
  the files skipped. When a thousand files or more, or a tenth of them, could not be read
  (a drive gone half way, changed permissions), the backup still reaches the nest but does
  **not** count as a backup. The page says it failed and names what was skipped, and the
  time of the last completed backup stays as it was.

**Your photos and files.** Every backup takes Immich's photos and videos and Nextcloud's files, from
wherever they are now, also after you moved them on the Drives page. To leave one out, untick it
under **What is backed up, and when** and press **Save settings**. The page then says **Your photos
are not in this backup.** or **Your Nextcloud files are not in this backup.** Each nest has its own
ticks. If the drive they are on is not connected, they are left out of that backup, and the page and
the **Alerts** page name the folder.

After you change what is backed up, the next backup reads every file again, so it takes longer. It
does not send again what the nest already has. This also happens once after an upgrade that adds
your photos and files to the backup.

**Always included.** Besides your photos, files and folders, every backup takes what the apps need to come
back on a new server, from the media drive, as far as this server has them: the list of app
passwords, with the download VPN's file and login (`backups/password-lists`, sealed with your backup password), the nightly backup
of the apps' settings (`backups/media-applications`), Immich's nightly database copies
(`backups/immich-database`: albums, people, faces) and Nextcloud's nightly backup
(`backups/nextcloud-nightly`: its settings, program and database). They go along even when
you choose nothing else, and count toward your space. The page lists them with their size.
Setup brings the list of app passwords up to date each time it runs, and your server does so every night.
Without a backup password there is no such list, and the nest gets none: see
[The backup password](GUIDED-SETUP.md#14-the-backup-password). When
your space is too small for everything, they go first. After a backup that did not fit,
they are saved on their own, so the nest has a backup that a new server can bring the apps
back from. The next backups send them before the rest, until everything fits again. If even
they don't fit, the page says so. They do not hold your photos or Nextcloud's files. To get those back too, leave
**Photos (Immich)** and **Nextcloud files** ticked, in a space that is big enough for them.

**When it fails**, it waits and tries again by itself: after 2, 5, 10, 20, 40, 60, 60 and
60 minutes, 9 tries in all, also across a restart of the server. That is about four hours,
or up to about seven when the nest does not answer at all, because restic itself waits
up to 15 minutes for it on each try. Each try runs the same backup again, one at a time. The page says **Waiting to try again** and when the next try is.

An upload that is cut off loses little. Every 10 minutes, restic saves the list of what
has reached the nest (its index), and the next try sends only what is not on that list. At
most the last 10 minutes or so of upload are sent again.

Some failures are not tried again, because waiting changes nothing. They are shown at once:

| The page says | What to do |
| --- | --- |
| **Your space at the nest is full. This backup didn't fit in the … GB that *name* gives you. Your earlier backups are not affected …** | Ask the nest's owner for a bigger space (see [Making a space bigger, or deleting it](#making-a-space-bigger-or-deleting-it)), then press **Back up now**. Backing up less does not help by itself: the earlier backups at the nest still hold those files and keep their space. The message says when your photos or files were not saved. Nothing already on the nest is touched. When it says what the apps need was saved on its own, a new server can still bring the apps back. |
| **The nest refused your server's login or key** | The space was deleted or the invite changed. Ask the nest's owner for a new invite. |
| **The nest can't find your space right now** | The space was deleted, or its drive is not connected at the nest. Before anything else, ask the nest's owner whether their page says **Its drive is not connected** for your space: a space made again is empty. |

The nest measures its space's whole disk, and says **Nearly full** at 95%. Your server can
measure only what its backups use, a little less than the nest's disk shows. So it says the
space is **at least** that full, and **Nearly full** from 90%. After a backup that did not
fit, it measures again, so the page does not show an old figure beside a space that is full.

<a id="making-a-slot-bigger-or-removing-it"></a>

## Making a space bigger, or deleting it

On the nest, under the space, open **Change size or delete**:

- **Make it bigger**: type the new size and press the button. The space stays in use
  while it grows, and the new room is set aside on the media drive at once (the drive
  needs that room plus 2 GB free). A space can't be made smaller. Then tell the family
  member the new size. On their dashboard, under **What is backed up, and when**, they
  enter it as **Size of your space at the nest (GB)**, so their page measures against it.
- **Delete the space**: type the family member's name and press **Delete *name*’s space and backups** (the button shows their name). **You can't undo this.** The space's login
  stops working at once, and the space is deleted with every backup in it, for good. This is
  refused while the daily clean-up of old backups is at work, and while a backup is at work
  in the space (its login is removed then too, so the backup stops). Try again a few minutes
  later. The space is that family's **off-site copy**, the one that survives a fire or theft at
  their home. **Tell them before you delete it**: NekoServer tells them only when their
  next backup fails, and until they connect to another nest they have no copy away from home.
  Never delete a space to fix one whose badge says **Its drive is not connected**.
  Never delete it to make a new invite when the family has lost theirs: it deletes their backups,
  which may be the only copy they have left. A new invite for an existing space is planned
  for a later release. Until then, see "No Recovery Kit" in RECOVERY.md.
- **Switching Family Nest off** on setup's first page (or only its storing of family
  backups) stops the backup service. The families whose spaces are stored here can then no
  longer back up or restore from here, until it is switched on again. Their backups stay on
  the media drive. Setup names those spaces and asks you to type `switch off` (in the setup
  window or the terminal). Anything else keeps Family Nest on. A run with nobody at the
  keyboard (an upgrade from the dashboard) does not switch it off while it stores someone's
  backups, and says so. **Tell them first.**
- A space on a Btrfs media drive made by an older NekoServer says so on its card. Its room
  is set to copy-on-write, so its backups can fail once other files fill the drive. Make a
  new space for that family member, send them its invite, and delete the old space once their
  backups reach the new one. When a second space of that size does not fit on the drive,
  the card says so. Then free up room first, or delete the old space and make it again,
  which loses its backups. Either way, the family member needs the new space's invite.

## Old backups (on the nest)

The nest deletes old backups, not the family member's server. The family member's server can't delete anything.

- Each space has **How many old backups to keep**: daily (7), weekly (4) and monthly (6).
  Daily keeps the last backup of each day, so an earlier one from the same day is deleted
  at the next clean-up.
- The newest backup holding each folder is kept too, as long as the rule keeps any backup
  that old. So a folder on a drive that is plugged in only now and then keeps its last copy.
- **Show what the next clean-up deletes** (a dry run) lists exactly the backups the next
  clean-up deletes. The clean-up deletes those and nothing else. A backup that arrives
  after that look is not deleted by it. Once the numbers to keep are changed, or the look
  is more than 6 hours old, the page says the list is out of date instead of showing it.
  (The clean-up then looks again for itself.)
- The clean-up runs once a day at the time set under **When old backups are deleted** (13:00 by default, because family backups
  run at night), never while a backup is coming in. **Delete old backups now** runs it at once, in every space.
- Before it frees the room, it checks that the space has room to do it. If not, it deletes
  the backups and leaves freeing the room to a later clean-up, so the space never ends up
  half done.
- **Backups dated in the future.** The rules count the newest days, weeks and months by
  each backup's own date. So backups dated ahead (made by a server whose clock is wrong, or
  added by someone with the family's key) would take every place the rules keep. When a
  space holds one dated more than a day ahead, the clean-up deletes nothing from it, and
  the **Alerts** page says so on both servers. The dry run lists them under **Dated in the
  future**. Once both households know which they are (their dates and IDs are on the
  space's card), the nest's owner deletes them by hand, in a terminal on the nest, with the
  space's ID and the backups' IDs:

  ```bash
  sudo restic --no-cache -r /srv/nekoserver-nest/<slot> --password-file /srv/nekoserver/nest/private/host/<slot>.key forget <ID> <ID>
  ```

  (`/srv/nekoserver` is the apps drive. restic is `/usr/local/lib/nekoserver-nest/restic` where
  setup installed its own.) The next clean-up then works as before. Until then the space only
  grows.
- **The weekly check.** Once a week, after the day's clean-up, the nest checks each space it
  stores, on its own disk and with its own key (`restic check`). It also reads one section of
  the space's data back and compares it with what was saved. The whole space is read every
  12 weeks. A space holding more than 600 GB is read at about 50 GB a week, so every 40 weeks
  for 2 TB, and at most a year. The check runs at the lowest priority, never beside the
  clean-up or while a backup or restore is at work in the space, and stops after six hours
  (that section is read again the next day). The space's card shows the last check. When it
  finds damage, an urgent alert asks the nest's owner to tell the family to make a
  fresh backup to another place, and to check the media drive. The same section is read
  again the next week. The family's server cannot see this check: it reaches only its own
  backups at the nest.

## Getting files back

### On the same server

On the **Restore files** card, press **Show the backups** and choose one under **Backup to
restore from**. Under **What to restore**, keep **Only the folders ticked below** and tick
the folders (or choose **Everything in this backup**). Check the folder under **Into this
new folder**, and press **Restore into the new folder**. What you choose stays chosen while
the page refreshes. If the nest's clean-up deletes the backup you chose, the card says so
and waits for you to choose another.
Restored files always go into a new or empty folder, so nothing on the server is
overwritten. Every file is checked as it is written.
While the restore runs, the card shows how much is restored, for example `2.1 GB of 6.1 GB
restored (34%).` Once everything is restored, it says that the files are being checked. That
can take a while too.
The new folder is open to every user of the server. Each file in it keeps its own owner
and permissions, as it had when it was backed up.
A restore whose files would not fit on that folder's drive, with 2 GB to spare, is
refused before it starts, and says how much it needs and how much is free. A folder on a
drive that is not open now (one that /etc/fstab opens) is refused too, and the message
names that drive. Its files would otherwise go onto the system drive, under the drive's
empty folder.


**Bring back one file.** On the same card, open **Bring back one file** and press **Look
inside**. The backup opens at the folder that was backed up. Click a folder to go into it
(**Up** goes back), and press **Bring back a copy** next to a file. Each file comes back
into a new folder of its own, next to the restore's folder (with the file's name added),
under its full path, so nothing is overwritten. Folders are listed one at a time, so even
a very big backup opens quickly. A folder with more than 2,000 entries shows the first
2,000 (restore the whole folder for the rest).

### On a new server, after the old one is lost

You need **the Recovery Kit** (the USB key and its passphrase, or the `NEST1-` line), and
the nest must be reachable (shared with your new server's Tailscale account, step 2 above).

1. Install NekoServer and switch on **Family Nest** on the first page.
2. Right after Tailscale and the drives, before the apps, setup asks `Is this server
   replacing one backed up to Family Nest?` Choose **Restore from Family Nest** (in the
   terminal, type `yes`; Enter alone goes on without restoring). Sign in to
   Tailscale when setup asks, because the restore needs it. If you leave it for later, the
   apps are set up first, and the question comes when you run setup again. A file an app has
   made by then stays, and is not replaced from the backup. So on a server that replaces a
   lost one, sign in first.
3. At `Where is your Recovery Kit?`, plug in the USB key and choose it from the list (choose
   **Refresh USB keys** if you plugged it in just now), then type its passphrase. Or choose
   **I will type the kit** and paste the `NEST1-` line.
4. Setup connects to your space on the nest, tests the connection, and lists the backups,
   newest first, each with every folder it puts back and how many files and GB it holds.
   Choose one whose folders you know. The newest backup from before this connection is
   always in the list, even after nights of new backups. If the nest does not answer now
   (asleep, offline for the night), the apps start with empty folders, and the
   next `sudo bash install.sh` asks again. Meanwhile, no backup goes to that nest while it
   holds backups from before this server was connected to it. Once the nest is reached, the
   **Family Nest** page and the **Alerts** page say that the backups wait. They wait until setup's restore into the folders'
   own places has completed (with no folder left out). Or they wait until you choose
   **Start new backups** on the Family Nest page. Do that only when you do not need the old
   backups (or have restored what you need into new folders from the page). New backups
   then push the old ones out at the nest's clean-up of old backups, over the coming weeks
   and months.
5. The restore starts. Every folder is restored in its place. A file already there stays,
   and is not overwritten. So a folder on a drive that survived only gets back what it
   is missing, not a second copy. Before restic starts, each folder's size is compared with
   the room on its drive, with 2 GB to spare (minus what is in the folder already, so a try
   after a cut-off one asks only for the rest). A folder that does not fit is left out and
   named, and the others are restored. What the apps need to come back (see **Always
   included**) goes back in its place on the media drive, before the apps are set up. Setup
   then asks once whether to bring your apps back as they were, and does it itself: the app
   logins, the download VPN, every app's settings and lists, Immich's albums and people, and
   Nextcloud when its files folder came back too. It asks for the backup password of the old
   server. [RECOVERY.md](RECOVERY.md#setup-brings-your-apps-back) says what it does. The new
   server's nightly backups keep these copies, as backups from before a new drive, until every
   app is back and its login works, or you delete them on the Backups page (**Delete old backups**). Setup waits
   for the restore and says how long it has run and how much is restored, so the apps start with their files in place.
   Ctrl+C stops setup there and lets the restore go on in the background. The dashboard's
   Family Nest page says when it has finished. Running `sudo bash install.sh` again then
   starts the apps (if you run it before that, it waits for the restore first). A restore
   can stop before it has finished (the connection lost, a power cut, a drive not plugged
   in). Then setup stops before the apps start. Run `sudo bash install.sh` again and it asks
   again, to restore into the same places. What was restored so far stays. In a folder that
   was missing or held no files (only empty folders or lost+found) before the first try, a
   file the cut-off try had half written is written again. A folder that held files keeps them.
   A file you put into such a folder after the cut-off try is not written over. That
   folder is then restored like one that held files, and setup says a file there may be
   half written, so you can restore it into a new folder too and compare.
6. Backups go on to the same space, with the same folders, once the restore has completed. Your
   photos and Nextcloud's files are ticked again, also if you had unticked them on the old server.
   Until then they wait, and **Back up now** waits too. The Family Nest page and the alerts say
   so. Run `sudo bash install.sh` to finish the restore, or choose **Continue without restoring** there. A
   folder left out (no room, or its drive not here) keeps the backups waiting too, so they
   cannot push out its only copy. Connect its drive or make room, then run `sudo bash
   install.sh` and choose **Restore from Family Nest** again: it goes back into its own place.
   Or restore it from the Family Nest page into a folder on a drive with room, then choose
   **Start new backups**. It stays in the list of folders to back
   up. While it is missing or empty on this server, the page and the alerts say so.

Some folders are left out, and the others restored: a folder whose place is not on the new
server (the home folder of an old Linux user name, or a drive that is not connected), or a
folder that does not fit on its drive. Setup names the folders left out and goes on.
The next `sudo bash install.sh` asks the restore question again. Once the drive is connected
or has room, choose **Restore from Family Nest**: the folders left out go back into their own
places, and no file already there is overwritten. A file you deleted since the first restore
comes back too. Setup asks at each run until a restore leaves nothing out, or until you choose
**Continue without restoring**. Or restore those folders from the dashboard into a folder you
choose.
A folder left out that a cut-off try was writing into may still hold a half-written
file. Once its drive is connected again, restore it into a new folder and keep that copy.

A new disk for Linux, with the apps drive kept: the server is still connected to its nest.
Setup asks the same question when a folder that goes to the nest is missing on the new
Linux. It asks on that new Linux only, until you answer it. A folder renamed or a USB disk
unplugged later, on a server that kept its Linux, does not bring the question back.

A new apps drive, with the drive for Linux kept: the connection to the nest was on the old
apps drive. So setup asks the question again, also when you answered it before.

When the nest did not answer, or the restore did not finish or left folders out, the next
`sudo bash install.sh` asks again. If you chose **Continue without restoring**, or **Skip the
restore** at the list of backups the first time, setup does not ask again until the server
gets a new drive as above. The dashboard can also connect with the kit (**Invite or Recovery Kit**) and
restore, but only **into a new folder** of your choice, never into the folders' own places.
Copy the files back yourself afterwards, then choose **Start new backups**.

**What to keep, so a new server can get everything back:**

| Keep | Where | Why |
| --- | --- | --- |
| The Recovery Kit (USB key) **and** its passphrase | Away from the server | Opens the backups. Without both, nobody can. |
| Or the `NEST1-` line | Password manager or paper, away from the server | The same, without a passphrase. |
| The nest's Tailscale share | The nest owner's admin console | So the new server can reach the nest. |

## Security notes

- Every space has its own login. rest-server's `--private-repos` keeps each login to its
  own repository, and `--append-only` lets a login add but never delete or overwrite.
- The repository password and the login are stored on the server only in a root-only file
  (`<apps drive>/nest/private`, mode 600). They are never in a command line, a log or
  `my-config.json`. restic's own messages are cleaned of them before they are saved.
- The nest's own login to each space (to delete old backups) is a separate restic key that
  never leaves the nest (root only). Like the family's own key, it opens the space's
  repository, because restic has one master key per repository. So it can also add a
  backup, and read what the family sent: their photos, files and folders, and what is always included
  (the apps' settings and Immich's and Nextcloud's database copies; the list of app
  passwords stays sealed with their backup password). A restore onto a new server puts each folder of the chosen backup back in
  its own place, as root, except the system's own folders. Setup names every folder of
  each backup, so choose one whose folders you know.
- The backup service is published on Tailscale addresses only: the nest's own machine,
  and this server's own Tailscale address, kept for spaces made before the nest had a
  machine of its own or while it was not signed in.
  The home network has no route to them. But a device there that is set up by hand to
  route this server's Tailscale address through it can still reach the service's login,
  where each space's own login is needed.
- The dashboard PIN decides what is backed up and to which nest. Any folder outside the
  system's own may be chosen, folders readable by root only included. A restore writes
  the files back as root, with the owners and permissions the backup holds, except that no
  restored program runs as its owner (its set-user-ID and set-group-ID bits are taken off)
  and device files are left out. Files that were in a folder before the restore wrote
  there are left exactly as they were. Keep the PIN as private as the server's admin password.
- The nest's Tailscale machines and the backup service follow their makers' releases
  (`tailscale/tailscale:stable`, `restic/rest-server:latest`) on the weekly update nights,
  after the settle days. Each update is checked before it stays. The machines must still
  be the same signed-in Tailscale machines. The backup service must take a login made
  with its own tool (one the check adds for itself and removes afterwards, because the nest
  stores only the hashes of the family members' logins), refuse a wrong password, and run with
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
| 2. An upload cut off half way is tried again, resends only what restic had not indexed, and is never shown as a success | Passed: 800 MB at 6 Mbps, cut after restic saved its index (12 minutes in); the retry sent 287 MB, the rest was already at the nest. Not a success until the retry was confirmed |
| 3. Only the backups the dry run listed are deleted, and the backing-up side can't delete any (append-only: 403) | Passed |
| 4. A full space says so, keeps its earlier backups, and they still restore | Passed |

**Still needs two real networks:** test 1 over Tailscale between two homes (behind two
routers, one of them CGNAT), the **direct** and **relayed** answers of the connection
test, and the Tailscale share and access rule keeping everyone else out. One machine
can't show those.

### restic versions

Family Nest needs restic 0.17.0 or newer: a restore leaves the SELinux label of each file
to the computer it lands on (`--exclude-xattr security.selinux`), which older restic can't.
Without it, a Debian server's backup restored onto Fedora (restic 0.19) reported every file
as an error, though every byte was in place. Debian 12 (0.14) and Ubuntu 24.04 (0.16)
get restic 0.18.1 from setup. Fedora's own (0.19) is used as it is. restic 0.17 and later
stop at once on a full space or a refused login.
