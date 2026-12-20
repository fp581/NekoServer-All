# Downloads through a VPN

With this switched on, everything qBittorrent downloads and uploads goes through your VPN provider instead of your home internet address, and so do Prowlarr's searches. If the VPN stops working, qBittorrent stops too: nothing it sends goes out from your home address (a "kill switch"). Your other apps are not changed: Jellyfin, Immich, Nextcloud, Seerr, Sonarr, Radarr, Lidarr and the dashboard work exactly as before.

It is **off** unless you switch it on. It needs **Also find and download new ones** (in Movies and shows, or in Music) switched on, on setup's first page.

## Before you start: the VPN plan

- **You need a VPN provider whose plan allows torrents** (P2P). **Free plans usually forbid them**, and are slow and limited even where they don't. A paid plan from a provider that says it allows P2P is the honest way to do this.
- Any provider works if it gives you a standard **WireGuard file** (`.conf`) or **OpenVPN file** (`.ovpn`) for one of its servers. Look for "manual setup", "WireGuard configuration" or "OpenVPN configuration" on the provider's website, after you sign in.
- The file must name its server by its **IP address** (numbers like `185.159.157.1`), not by a name like `nl-1.example-vpn.com`: the VPN container never looks a name up before the VPN is up, so nothing leaks outside it. Many providers let you choose; otherwise replace the name after `Endpoint =` (WireGuard) or after `remote` (OpenVPN) with the address your provider lists for that server. NekoServer says so if your file has a name there.
- An OpenVPN file usually asks for a **username and password**. Many providers give special ones for this ("service credentials"), not the ones you sign in to their website with.
- An OpenVPN file must have everything inside it (one `.ovpn` file, not one with a `ca.crt` beside it), and must not run programs (`up`, `down`, `script-security`): NekoServer refuses those and says why.

## Switching it on

**In setup:** on the first page, under **More options**, switch on **Downloads through a VPN**. When setup reaches the apps, it asks where the file is on this PC (for example `/home/you/Downloads/vpn.conf`), and for an OpenVPN file that asks for one, the username and password. If you skip the question, the VPN stays off and qBittorrent downloads as before; you can add the file later on the dashboard.

**On the dashboard:** open **Your apps**. The **Downloads through a VPN** card has **Switch VPN on** and **Switch VPN off**, and a place to give a new VPN file (with its username and password, for an OpenVPN file that asks for them). Every change needs the PIN. The change takes about a minute: qBittorrent stops and starts again inside the VPN (or outside it). If you press the switch again while it is changing, that change is made right after. A backup or monthly update running at that moment is waited for (up to 15 minutes); if it runs longer, nothing is changed and the card says so. The dashboard's switch wins over the one on setup's first page, until you change that one again.

The VPN file and its login are kept on the apps drive in `secrets/download-vpn`, readable only by the system. They are never written into `my-config.json`, never shown again, and not part of the backups: after a new apps drive, give the file again on the dashboard.

## What the card tells you

- **Connected**, with the address the world sees for your downloads: that is the VPN's address, not your home's.
- **Connecting**: the VPN is starting.
- **Not connected**: the VPN is switched on but down. qBittorrent downloads nothing until it connects, and nothing goes out from your home address; Prowlarr's searches fail too. **Needs attention** says so too, and so does your phone if you have phone alerts. The provider may be down, your plan may have ended, or the server in your file may have changed: download a fresh file from your provider and give it on the card. If the card says qBittorrent could not be set up, the VPN never started: fix what the card names, then switch the VPN off and on again. To download without the VPN for now, press **Switch VPN off**.
- **Not switched on yet** or **Not switched off yet**: the last change (a switch or a new VPN file) did not take effect in qBittorrent or in Prowlarr's searches; the card says why (a backup or setup that ran too long, say). **Needs attention** says so too, and so does your phone if you have phone alerts. Press **Try again** once that is fixed.
- **Off**: qBittorrent downloads from your home address.

## Good to know

- **Streaming in Jellyfin still uses your home address.** The P2P Stream plugin (*Stream what you don't have, in Jellyfin* in the [README](README.md#using-your-server)) has a torrent engine of its own inside Jellyfin, which does not go through this VPN. To stop that, switch streaming off: in Jellyfin, open *Dashboard*, *Plugins*, *P2P Stream* and choose *Disable*, and set `"streaming": false` under `"onboarding"` in `my-config.json` so setup leaves it off. (The plugin's own settings page, *Network*, can also send its torrents through a VPN of its own.)
- **No peer port through the VPN.** `"torrent_port"` under `"media"` lets other peers connect to qBittorrent through your router; through a VPN that port would lead nowhere, so it is left out while the VPN is on. Downloads still work: qBittorrent connects out to the others.
- **Prowlarr's searches** go through the VPN's proxy (Prowlarr's own *Settings*, *General*, *Proxy*, which NekoServer sets and takes away again). A proxy you set there yourself is left as it is, and then its searches don't use the VPN. Sites behind Cloudflare that Prowlarr opens through Byparr are opened by Byparr, which does not use the VPN.
- **Sonarr, Radarr and Lidarr** reach qBittorrent where they always did: nothing in them changes.
- **Updates:** the VPN container (gluetun, `qmcgaw/gluetun:v3`) follows its maker's stable major version. The daily check finds each new v3 release, and it is installed with qBittorrent's weekly update: it goes into qBittorrent's snapshot, must come back healthy (gluetun's own health check says the VPN is up) with qBittorrent's page answering through it, and is put back with qBittorrent if not. A new major (v4) comes with a NekoServer release.

## How it works

The VPN runs in a container of its own, [gluetun](https://github.com/qdm12/gluetun), beside qBittorrent in qBittorrent's own Compose project (`compose/qbittorrent/compose.yaml` on the apps drive; NekoServer's template is `compose/gluetun.yaml`). qBittorrent runs inside gluetun's network (`network_mode: service:gluetun`), so it has no way out but the VPN; gluetun's firewall lets nothing out while the VPN is down. qBittorrent's page is published by gluetun, on this PC only (`127.0.0.1:8080`, as before), and gluetun is known on the apps' network by qBittorrent's name. gluetun's control server (`127.0.0.1:8190`, this PC only) answers the dashboard two questions and nothing else: whether the VPN runs, and its outside address. gluetun gets the right to manage its own network (`NET_ADMIN`) and the tunnel device: the weekly updates' checks allow these for gluetun beside qBittorrent only, never for any other app.

The setting is `"download_vpn"` under `"media"` (`false` unless switched on). The dashboard's changes are made by `nekoserver-download-vpn.service`; what was set up last is in `reports/download-vpn.json` on the apps drive.
