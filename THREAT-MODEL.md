# Threat model

What NekoServer protects, from whom, and where its protection stops. This page is written to be read by the person who owns the server; [SECURITY.md](SECURITY.md) holds the short list of promises and how to report a problem.

It describes 2.0, with who can see the dashboard as it is from 2.1 on. Every statement here was checked against the code in a security review in December 2026; what that review found and changed is at the end.

## What is worth protecting

- **Control of the server.** NekoServer installs programs and changes drives, so whoever controls it controls the computer.
- **The family's files**: photos, documents, films, music.
- **The saved logins**: each app's admin login, the keys the apps use to talk to each other, the backup password, the Tailscale identity, a VPN login if there is one.
- **The backups**, wherever a copy lies: the media drive, the USB backup drive, backup cards, another household's server.
- **Other devices in the home.** A server that is taken over is a way in to the rest of the home network.

## Who is trusted with what

NekoServer has **one role**: the person who knows the dashboard PIN. **The PIN is meant to give full control of the server.** It can add and remove apps, move data between drives, switch the server off, and start backups and restores that run with the server's highest rights. Treat it like the server's admin password. Accounts for each family member, with less than full control, are planned for a later release.

| Who | What they can do | What they cannot do |
| --- | --- | --- |
| Someone on the internet | Nothing: no part of the server can be reached from the internet | |
| A device on your home network, not on your Tailscale | Open the apps you chose to share at home (Jellyfin, Seerr, Immich, Navidrome, Nextcloud), each behind its own login | Reach the dashboard, or the apps that manage downloads and subtitles |
| Your own device on Tailscale (signed in with the account the server uses), without the PIN | See the dashboard's readings (temperatures, drives, which apps run, the names of Family Nest households), open the apps, each behind its own login | Change anything, or read any saved login |
| Someone else's device on your Tailscale, or one you shared the server with | Open the apps your Tailscale rules let them reach, each behind its own login | See anything of the dashboard, or try its PIN (unless you named their login as an owner) |
| The same device with the PIN | Everything | |
| A program running on the server under another account | See the dashboard's readings; try the PIN, within a limit | Read the saved logins or the PIN's record |
| The household that keeps your Family Nest backups | Hold your backups; see how big they are and when they were made | Browse or open them from their dashboard or folders. Their server does hold a key for removing old backups, which also opens them (your chosen folders, and what Family Nest always adds: the apps' settings and Immich's and Nextcloud's database copies, but not the list of app passwords, which stays encrypted with your backup password), so choose a household you trust |
| Someone holding a drive or a card | Read whatever on it is not encrypted: see "Backups" below | |

## How the server is reached

- **Nothing is opened to the internet.** NekoServer forwards no port on your router and switches qBittorrent's own port-opening off. Reaching the server from outside your home goes through Tailscale, a private network between your own devices.
- **Every app listens on the server itself only.** You reach an app through Tailscale, or, if you switched it on, through the home addresses, which serve the family apps over HTTPS and nothing else.
- **The dashboard answers on the server itself only**; your own devices reach it through Tailscale. It is not offered on the home network. For each request the server asks Tailscale whose device it is, and anyone but the owner gets a page that says nothing about the server. When Tailscale does not answer, nobody but the server itself is let in.
- **The one deliberate exception** is the port for downloads in qBittorrent, when you switch it on without the download VPN.

### What goes out

Being unreachable from the internet is not the same as never talking to it. **Most apps reach out to the internet by themselves**, and NekoServer does not restrict that:

- the media apps fetch information and pictures about films, shows and music, and ask the download sources;
- Bazarr asks the subtitle sources for subtitles, so they see which films and episodes the server has;
- qBittorrent talks to other people's computers, directly or through the download VPN;
- Immich and Nextcloud fetch map data, updates and their own extras;
- the server fetches app updates, Linux updates and NekoServer's own releases, and sends your phone alerts through the alert service you chose.

So an app that was taken over (by a poisoned update, say) could not be reached from outside, but it could send out whatever it is able to read. What limits the damage is how little each app can read and reach:

- each app runs in its own container and sees only its own folder and the media folders it needs;
- no app can see the saved logins, the installer or Docker itself;
- no app runs on the server's own network, and none can gain rights after it starts;
- with the download VPN on, qBittorrent can reach the internet only through the VPN, and not at all when the VPN is down.

## The dashboard and the PIN

- **Every button that changes something needs the PIN.** The dashboard answers only the requests on its lists, and a test in the project asks every one of them without the PIN, with a wrong one, from the server and through Tailscale. On the server itself, fans and lights change without it, but not the button that switches off another program (mbpfan or macfanctld) that controls a Mac's fans.
- **Wrong PINs are limited.** Five wrong tries lock that device for five minutes, then longer, up to a day. All devices together share 50 wrong tries, which come back at one every two hours; the server's own programs share a second such limit. A device of yours that keeps typing wrong PINs can therefore keep other phones waiting; devices already unlocked keep working, and removing that device from your Tailscale ends it.
- **A PIN you choose must not be easy to guess**: 123456 and the like are refused.
- **A web page on another site cannot press the dashboard's buttons.** The dashboard accepts a change only from its own page, uses no login cookies, and cannot be shown inside another site's frame.
- **The part of the dashboard that faces the network cannot change the server.** A separate service does the changes, checks the PIN itself, and takes only requests from a fixed list.

## Where passwords and keys live

- **What NekoServer saves** (the apps' logins, the keys, the backup password's key, the alert address) is kept in files only the server's administrator can read. They are not encrypted on the server's own disks: someone who can already act as the administrator can read them.
- **The dashboard PIN** is kept as a scrambled record by the service that checks it. A PIN made or typed on setup's accounts page is also kept in plain text beside the app logins, so that **Show login** can show it to you.
- **Each media app keeps its own settings**, its keys among them, in its own folder, which belongs to the account the apps run as. Programs running as that account can read them.
- **NekoServer sends a saved login or key only to the app it belongs to**: before it does, it checks that the app's port on the server is really held by that app.
- **Automatic sign-in at setup**: setup creates each app's admin account and signs in with it to connect the apps to each other. It drives a browser to do so, and hands the logins only to the browser it started itself.

## Backups: what is encrypted and what is not

| Copy | Encrypted? |
| --- | --- |
| Family Nest (another household's server) | **Yes.** Encrypted on your server before it leaves. Besides the folders you choose, it always holds what the apps need to come back: the list of app passwords (still sealed with your backup password inside), the nightly app settings backup, and Immich's and Nextcloud's database copies. The key the nest keeps opens all of it but the password list |
| The list of app passwords and the apps' password files, in the monthly snapshots, Nextcloud's nightly backup and the copies on the USB backup drive | **Yes**, with a key only your backup password opens. A server set up without a backup password keeps them unencrypted, and says so |
| The app settings on the USB backup drive | **Yes**, with the same key |
| Everything else on the media drive: the nightly app backups, the server settings backups and the database copies | **No.** Anyone holding the drive can read them. They hold the apps' keys, sign-in tokens and password hashes |
| Your photos and files, and Immich's and Nextcloud's databases, on the USB backup drive | **No.** Anyone holding the drive can read them |
| Backup cards (your photos and files) | **No.** Anyone holding a card can read it |

The private keys of the home-network certificates and the PIN's record are not copied into any backup.

**What this means:** keep the media drive, the USB backup drive and the cards as safe as you would keep the photos themselves, and wipe a drive before you sell it or throw it away. Encrypting these copies is planned for release 2.2.

## Updates: what they trust

- **Apps** come as images from each app's own publisher. A new version waits seven days by default, is installed with a snapshot first, is checked, and is undone if it fails its checks. A new major version waits for you to choose it. The wait gives a bad release time to be noticed; it does not protect against a publisher who is themselves compromised.
- **The parts beside the apps** (the Tailscale machines of Family Nest and the family library, the backup service, the assistant's engine, the download VPN) follow their makers' releases the same way: they wait, are checked, and the previous version comes back if the check fails.
- **Jellyfin's plugins** that setup installs come from their developers' own repositories, and Jellyfin updates them itself, without the wait or a snapshot.
- **NekoServer itself** comes from this project's GitHub. Upgrades do not check a signature yet, so an update trusts whoever can publish there. Signing is planned.
- **A published release stays as it is**, from 2.1.0 on. GitHub locks its files and its tag, and nobody can change them afterwards, not even the project. So nobody can slip something into a release that people already use. It does not protect you from a new harmful release, published by someone who got into the project's GitHub. The days a new release waits before the server installs it by itself give time to notice one.
- **The install file** you download from a release page accepts only the exact files of its own release, the ready-built background program included: their checksum is written inside it. That protects you when the download is damaged or was swapped. It does not protect you from someone who publishes a release with an install file of their own. For that there is a signed record (an attestation) that the project's release workflow made the file, which you can check yourself. It shows up a file that somebody made and uploaded by hand. It does not help against someone who can change the project's workflows.

## Known limits

These are things NekoServer does not protect against today. None can be used by a stranger on the internet.

- **Most backups on the media drive and the USB backup drive are not encrypted** (see the table above).
- **Someone with the administrator's rights on the server can read every saved login.**
- **The household that keeps your Family Nest backups could open them** with the key their server holds, or with the invite they were shown once when they sent it to you: your chosen folders, and also the apps' settings and Immich's and Nextcloud's database copies (people, albums, places, the apps' keys and password hashes), which Family Nest always backs up so a rebuilt server gets its apps back. The list of app passwords stays sealed with your backup password. A restore onto a rebuilt server trusts the backups the nest presents. Choose a household you trust.
- **The home-network certificate**, which you install on a device so that it trusts your server at home, is not limited to your server's names: whoever held its private key could pretend to be any website to those devices. That key stays on the server and is in no backup.
- **A media or backup drive on a NAS** trusts the server by its address, and the data between them is not encrypted on your home network.
- **A device on your Tailscale could slow the dashboard down** by flooding it, and one of your own could keep your other phones from unlocking by typing wrong PINs, for as long as it keeps going.
- **The dashboard trusts your devices, not the person holding them.** Whoever uses a device signed in to your Tailscale account sees what you see. A device that reaches the server through another device of yours counts as that one.
- **The Family Nest backup service** is published on Tailscale addresses only, but a device on your home network that is set up by hand to route to the server's Tailscale address can reach its login prompt.

## How this was checked

In December 2026 the project was reviewed the way an attacker would look at it: nine starting positions (not signed in; a web page a family member opens; the dashboard's web server taken over; where the saved logins lie; the other household of a Family Nest; a hostile app or file; a poisoned update; someone holding a drive; and every promise in the documents), each answered by reading the code, with a second reviewer trying to disprove each finding. Four scanners look at the code, its libraries, the project's history and its workflows every week, and one test asks every dashboard request without the PIN.

The review found no way in for someone without access. It found 29 smaller problems: places where a saved login was copied somewhere more exposed, where the boundary between the dashboard's two halves was thinner than promised, and where these documents promised more than the code did. The ones with a safe cure were fixed in 2.0; the rest are the "Known limits" above.

This was a careful review by the project itself, not a test by an outside security firm. If you find something, please report it privately: see [SECURITY.md](SECURITY.md).
