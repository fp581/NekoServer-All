# Downloads through a VPN

With this switched on, everything qBittorrent downloads and uploads goes through your VPN provider instead of your home internet address, and so do Prowlarr's searches. If the VPN stops working, qBittorrent stops too, so nothing it sends goes out from your home address (a "kill switch"). Your other apps do not change.

It is **off** unless you switch it on. It needs **Also find and download new ones** switched on, on setup's first page (under **Films and shows - Jellyfin** or **Music - Navidrome**).

## Before you start: the VPN plan

- **You need a VPN provider whose plan allows torrents** (P2P). **Free plans usually forbid them**, and they are slow and limited even where they allow them. Use a paid plan from a provider that says it allows P2P.
- Any provider works if it gives you a standard **WireGuard file** (`.conf`) or **OpenVPN file** (`.ovpn`) for one of its servers. Look for "manual setup", "WireGuard configuration" or "OpenVPN configuration" on the provider's website, after you sign in.
- The file must name its server by its **IP address** (numbers like `185.159.157.1`), not by a name like `nl-1.example-vpn.com`. The VPN container never looks up a name before the VPN is up, so nothing leaks outside it. Many providers let you choose. Otherwise, replace the name after `Endpoint =` (WireGuard) or after `remote` (OpenVPN) with the address your provider lists for that server. NekoServer says so if your file has a name there.
- An OpenVPN file usually asks for a **username and password**. Many providers give special ones for this ("service credentials"), not the ones you sign in to their website with.
- An OpenVPN file must have everything inside it (one `.ovpn` file, not one with a `ca.crt` beside it). It must not run programs (`up`, `down`, `script-security`). NekoServer refuses such a file and says why.

## Switching it on

**In setup:** on the first page, switch on **Downloads through a VPN** (in the setup window it is under **More options**). When setup reaches the apps, it asks where the file is on the server (for example `/home/you/Downloads/vpn.conf`). For an OpenVPN file that needs a login, it also asks for the username and password. If you skip the question, the VPN stays off and qBittorrent downloads as before. You can add the file later on the dashboard.

**On the dashboard:** open **Apps**. The **Downloads through a VPN** card has **Switch VPN on** or **Switch VPN off**. Below it you can add a new VPN file, with its username and password for an OpenVPN file that needs them, and press **Use this file** (or **Use this file and switch VPN on**). **Switch VPN on** is there once a VPN file is saved. Every change needs the PIN. A change takes about a minute: qBittorrent stops and starts again inside the VPN (or outside it). If you press the switch again during a change, NekoServer makes that change right after. If a backup, an app update or the monthly check is running, NekoServer waits for it, up to 15 minutes. If it runs longer, nothing changes and the card says so. The dashboard's switch wins over the one on setup's first page, until you change that one again.

NekoServer saves the VPN file and its login on the apps drive, in `secrets/download-vpn`, where only the system can read them. They are never written into `my-config.json` and never shown again. In the backups they are only in the encrypted list of app passwords, which opens with your backup password. A new or changed VPN file is in that list from the next night. When you rebuild the server, setup brings the VPN back with your apps, switched on or off as it was; if the backup doesn't say, setup switches it on. If qBittorrent came back from an old server that used the VPN, and the VPN's file did not (a list made before 2.0.1, or no backup password), qBittorrent stays stopped, so it does not go on with the old downloads from your home address. Setup asks for the file. You can also add it on the dashboard later, or select **Switch VPN off** there to download without the VPN. On a server without a backup password they are in no backup: keep the file from your provider, and add it again after a new apps drive.

## What the card tells you

- **Connected**, with the address the world sees for your downloads. That is the VPN's address, not your home's.
- **Connecting**: the VPN is starting.
- **Changing**: qBittorrent is being set up again, inside or outside the VPN. This takes a minute.
- **No VPN file**: the VPN is switched on, but no VPN file is saved yet. Add one on the card.
- **Not connected**: the VPN is switched on but not connected. qBittorrent downloads nothing until it connects, and nothing goes out from your home address. Prowlarr's searches fail too. The **Alerts** page says so, and so does your phone if you have phone alerts. The provider may be down, your plan may have ended, or the server in your file may have changed. Download a fresh file from your provider and add it on the card. If the card says qBittorrent could not be set up, the VPN never started. Fix what the card names, then switch the VPN off and on again. To download without the VPN for now, press **Switch VPN off**.
- **Not switched on yet** or **Not switched off yet**: your last change (a switch or a new VPN file) did not reach qBittorrent or Prowlarr's searches yet. The card says why (a backup or setup that ran too long, say). The **Alerts** page says so, and so does your phone if you have phone alerts. Fix that, then press **Retry**.
- **Unknown**: NekoServer cannot tell just now, because the apps drive is not connected or Docker did not answer.
- **Off**: qBittorrent downloads from your home address.

## Good to know

- **Streaming in Jellyfin still uses your home address.** The P2P Stream plugin (*Stream what you don't have, in Jellyfin* in the [README](README.md#using-your-server)) has a torrent engine of its own inside Jellyfin, which does not go through this VPN. To stop that, switch streaming off. In Jellyfin, open *Dashboard*, *Plugins*, *P2P Stream* and choose *Disable*, and set `"streaming": false` under `"onboarding"` in `my-config.json` so setup leaves it off. (The plugin's own settings page, *Network*, can also send its torrents through a VPN of its own.)
- **No peer port through the VPN.** `"torrent_port"` under `"media"` lets other peers connect to qBittorrent through your router. Through a VPN that port would lead nowhere, so NekoServer leaves it out while the VPN is on. Downloads still work, because qBittorrent connects out to the others.
- **Prowlarr's searches** go through the VPN's proxy (Prowlarr's own *Settings*, *General*, *Proxy*, which NekoServer sets and takes away again). A proxy you set there yourself stays as it is, and then the searches don't use the VPN. Sites behind Cloudflare that Prowlarr opens through Byparr are opened by Byparr, which does not use the VPN.
- **Sonarr, Radarr and Lidarr** reach qBittorrent where they always did: nothing in them changes.
- **Updates:** the VPN container (gluetun, `qmcgaw/gluetun:v3`) follows its maker's stable major version. The daily check finds each new v3 release, and NekoServer installs it with qBittorrent's weekly update. It goes into qBittorrent's snapshot. It must come back healthy (gluetun's own health check says the VPN is up), with qBittorrent's page answering through it. If not, it is put back with qBittorrent. A new major (v4) comes with a NekoServer release.

## How it works

The VPN runs in a container of its own, [gluetun](https://github.com/qdm12/gluetun), beside qBittorrent in qBittorrent's own Compose project (`compose/qbittorrent/compose.yaml` on the apps drive; NekoServer's template is `compose/gluetun.yaml`). qBittorrent runs inside gluetun's network (`network_mode: service:gluetun`), so it has no way out but the VPN; gluetun's firewall lets nothing out while the VPN is down. qBittorrent's page is published by gluetun, on the server only (`127.0.0.1:8080`, as before), and gluetun is known on the apps' network by qBittorrent's name. gluetun's control server (`127.0.0.1:8190`, the server only) answers the dashboard two questions and nothing else: whether the VPN runs, and its outside address. gluetun gets the right to manage its own network (`NET_ADMIN`) and the tunnel device: the weekly updates' checks allow these for gluetun beside qBittorrent only, never for any other app.

The setting is `"download_vpn"` under `"media"` (`false` unless switched on). The dashboard's changes are made by `nekoserver-download-vpn.service`; what was set up last is in `reports/download-vpn.json` on the apps drive.
