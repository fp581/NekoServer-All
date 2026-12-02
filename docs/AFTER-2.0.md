# After 2.0.0: what Family Nest learns from similar projects

Written on 1 December 2026, during the 2.0.0-rc.1 soak. Nothing here goes into 2.0.0:
it is built on the branch `feature/after-2.0`, for 2.1.

We looked at the other projects that back up to a friend's or family member's server, to
learn from them. We take ideas, never code: PeerStash is AGPL-3.0 and Backup Buddies is
GPL-3.0, and NekoServer has no licence of its own yet.

| Project | What it is | What we learn from it |
| --- | --- | --- |
| [PeerStash](https://github.com/BPR02/PeerStash) | Tailscale, restic and a storage user with a hard size limit per friend; command line only | Browsing a backup like a folder (`peerstash mount`); spreading over several friends (planned there) |
| [Backup Buddies](https://github.com/mspencerl87/backup-buddies-client) | restic-format backups to a buddy, over its own direct-or-relay connection; a dashboard per buddy | Showing the buddy exactly what they hold; a "stale" badge when a buddy goes quiet; per-file history |
| [ts-restic-server](https://github.com/c-mueller/ts-restic-server) (Apache-2.0) | A restic server that is its own Tailscale machine, and knows who connects by their Tailscale login | The nest as its own Tailscale machine, so sharing it needs no access rule |
| [HexOS Buddy Backups](https://docs.hexos.com/blog/2026-09-09) | Encrypted backups between two HexOS boxes (commercial, beta since September 2026) | Its design is not published yet |
| [YunoHost borg app](https://github.com/YunoHost-Apps/borg_ynh) | A YunoHost server backed up to a friend's server running the matching app | The same "an app on each side" pairing |

Where Family Nest is already ahead of all of them: the backing-up side cannot delete its
own old backups (against a virus), each slot has a fixed size, the Recovery Kit and
setup's restore onto a new server, plain words for every step, and a restore test every
month.

## The ideas, in the order we build them

### 1. The nest as its own Tailscale machine

**Now:** the nest's backup service listens on the nest server's own Tailscale address. The
owner shares their whole server with the family member, then adds an access rule so they
reach the backup port only (the two steps the 2.0.0 dashboard explains).

**After:** the backup service gets a Tailscale machine of its own, named like
`<server>-nest`, running nothing else. A Tailscale share gives the other person only the
shared machine, and a shared machine cannot start connections into their network. So the
owner shares `<server>-nest`, and that is all: no access rule, no policy file.

**How:** the official Tailscale container image runs beside the rest-server container,
which uses its network (`network_mode: service:...`), so the backup service is reachable
only at that machine's Tailscale address. Its state is kept on the SSD, so it stays the
same machine across restarts. The first time, the dashboard shows a **Sign the nest in to
Tailscale** link (the container's login address), the owner's one extra click; or the owner
pastes an auth key. Invites name the new machine; slots made before keep working on the
old address until they are paired again.

**Proven on the VMs (2 December 2026):** the nest VM ran a Tailscale container
(`nekotest-nest-1`) with a rest-server in its network, signed in to the owner's account
and shared with the test account. From the backing-up VM, with the owner's default
"allow everything" policy and no rule added: the backup service answered, SSH and the
dashboard on the nest machine did not, and nothing of the nest server itself was
reachable. A real restic backup (35 MB) went through, and a `forget` was refused (403):
append-only holds. Lessons:

- The image's start-up script (containerboot) waits only 60 seconds for a sign-in, then
  restarts with a new sign-in link (11 links in 11 minutes): no link on a page would
  live long enough. Running `tailscaled` itself in the container (userspace networking,
  state on the SSD) and `tailscale up --timeout=5s` gives one link that holds until used,
  read any time from `tailscale status --json` (`AuthURL`).
- A sign-in that was thrown away leaves its name taken: the next one became
  `<name>-1`. The page shows the name Tailscale gave.
- With a strict policy (only the owner's own devices), the nest machine still needs one
  rule, a simpler one: this person may reach the nest machine.

### 2. "What <name> can see"

On the backing-up side, a short honest list of what the nest's owner holds: the slot's
size, how much is used, the dates of the backups. No file or folder names, no contents.
And next to it, the truth we already wrote in the guide: their server holds a key to
remove old backups. It makes the trust visible instead of a paragraph in a guide.

### 3. The nest's owner hears when backups stop

Today only the backing-up side knows when its backups stop. The nest sees when each slot
last received a backup (its newest snapshot). After 3 days without one (the daily backups
missed twice), the slot's card says so ("No backup from Amy since Saturday"), **Needs
attention** lists it, and phone alerts (ntfy) send it if they are on. Quiet again once a
backup comes in. A slot set to "only when I press Back up now" is never called late.

### 4. Getting one file back

Restore today brings back whole folders. Browsing a restore point like a folder, and
bringing back one file (or one older version of it), is what people need most often.
restic can list a snapshot's files and restore single paths; the page gets a file browser
for a restore point.

### 5. More than one nest

Backing up to two family members, so one house being offline or lost does not matter. Each
nest gets its own invite and its own schedule; the restore chooses the newest good copy.
(PeerStash plans to spread one backup over several friends with erasure coding; two whole
copies is simpler and fits restic.)

### 6. The family library

Sharing films, shows and music with family, by streaming, not copying. Built on idea 1's
machinery: a second Tailscale machine of the server's own, `<server>-library`, offers only
Jellyfin and Navidrome. The owner shares it with the family member (one click each, as the
nest), and NekoServer makes them their own Jellyfin and Navidrome logins, with the libraries
the owner chooses (films yes, home videos no). They watch and listen in their own Jellyfin
and Navidrome apps, with their own history and favourites; both families can do it both
ways round.

Why streaming: nothing is copied, so no disk fills; new films are there at once; taking
access back is one click. The limit is the owner's upload speed, so the page caps how many
streams a family member may run, and at what quality. The guide says in one line that what
may be shared depends on where the films came from.

**Built (2 December 2026, branch `feature/family-library`):** setup's `family_library`
step starts the library machine (compose/family-library.yaml) on the apps' Docker network
with the list of ports it passes through (Jellyfin, Navidrome, Seerr: data, so another
kind of share is one more entry); the runtime keeps `tailscale serve` in line with that
list (nest/machine.rs, shared with the nest's machine) and makes each family member's
logins (nest/library.rs): Jellyfin with the chosen libraries, a limit on devices
signed in at once and a quality cap; Navidrome with the chosen music libraries; Seerr allowed to ask only, with a
weekly limit; and a shared "Family picks" playlist. Only what the owner chooses is shared:
titles picked one by one or by a filter, everything but the titles unticked, or whole
libraries (a Jellyfin tag per family member, which their policy requires or blocks). The
dashboard's Family Nest page has the cards; FAMILY-NEST.md "Share your library" is the
guide. Jellyfin caps the quality only for someone outside the home, and the library
machine comes from a private Docker address, so its address is taken out of Jellyfin's
home networks (kept up to date every 10 minutes). Still to do: the test on the two VMs
with the two Tailscale accounts, above all that this makes the quality cap hold.

**Planned second way, the mounted library:** for a family member who runs NekoServer too,
the library machine would also offer the chosen media folders as a read-only network share
(SMB or NFS, folder by folder), which their NekoServer adds to their own Jellyfin and
Navidrome as one more library. They then have one place to watch from, with their own
history. What it costs: the files are read over the internet as they play, sharing is a
whole folder at a time, and both sides need NekoServer.

## Order and testing

3 and 2 first (small, no new moving parts; done), then 1 (proven on the VMs before it
is built), then 6 (it reuses 1; built), then 4, then 5. Every one is tested on the two VMs with the two Tailscale accounts,
as 2.0.0's help was, and goes into the guide (FAMILY-NEST.md), the README and the Wiki.
