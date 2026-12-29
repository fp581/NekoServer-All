# Your app addresses, at home and away

Each everyday app (Jellyfin, Immich, Navidrome, Nextcloud and Seerr) can have two private addresses:

- **Secure addresses, with Tailscale** (anywhere, at home too): `https://yourserver.tailXXXX.ts.net:8443` and so on, on every device signed in to your Tailscale account. These have ordinary certificates, so browsers and apps show no warning. Use these on phones.
- **Home addresses, without Tailscale**: `https://192.168.1.20:8443` and so on, with your server's home address. The app menu at port 8442 lists them all. These work only on your home network.

Nothing is opened to the internet, and your router needs no changes.

## The warning at the home address

The first time you open a home address, the browser warns that the connection "is not private". That is expected. For the home addresses, your server makes its own certificate (the proof a site gives that it is what it says). Your browser does not know who signed it: your server did.

- **Simplest:** in the browser, choose *Advanced* and then *Proceed* (or *Accept the risk and continue*). The connection is encrypted all the same. Do this only for your own server's address, on your own home network. You do it once per browser.
- **To make the warning go away**, give the device your server's public certificate:
  1. On the server, in the NekoServer folder, save it to a file: `sudo python3 gateway_cert.py --export ~/nekoserver-root.crt` (it refuses to replace a file that is already there). It also shows the certificate's fingerprint. That is a long code you can compare, to be sure the file is the right one.
  2. Copy that file to the device (a USB stick, or the shared folders).
  3. Install it there as a trusted certificate authority. Windows: double-click the file, *Install Certificate*, *Local Machine*, *Trusted Root Certification Authorities*. macOS: double-click it, then in Keychain Access open it and set *Trust* to *Always Trust*. iPhone and iPad: open the file, install the profile in Settings, then switch it on under *General*, *About*, *Certificate Trust Settings*. Android: Settings, *Security*, *Install a certificate*, *CA certificate*. Firefox keeps its own list: Settings, *Privacy & Security*, *View Certificates*, *Import*.

  The file holds no secret, but trusting it is a big step. A device that trusts it accepts any website's certificate that your server's private key signs, not only your server's. So that key matters. It stays on the server's apps drive, and the nightly backups leave it out. If the server or its apps drive is ever lost, sold or given away, remove the certificate from each device. Then install the new one the next server makes.
- **Phone and TV apps often refuse** a certificate you installed yourself (Android apps do by default, and many TV apps have no way to add one). When an app won't connect at the home address, use its Tailscale address instead.

## On a TV

You can't add your server's certificate to TV apps, so a TV uses the Tailscale addresses. Tailscale runs only on some TVs:

- **Android TV and Google TV** (Sony, Philips, TCL and others, and the Google TV Streamer or Chromecast with Google TV) and **Apple TV** (tvOS 17 or later): install Tailscale from the TV's app store and sign in to your Tailscale account, then install Jellyfin (on Apple TV: Swiftfin or Infuse) and enter the Jellyfin address ending in `:8443`.
- **Fire TV:** Tailscale is not in Amazon's app store. You install it from Tailscale's own site (https://tailscale.com/docs/install/amazon-fire), which takes some fiddling. The newest sticks (Vega OS, such as the Fire TV Stick 4K Select) cannot run it.
- **LG (webOS), Samsung (Tizen) and Roku TVs** have no Tailscale app, so their Jellyfin app cannot reach your server. Plug in a box or stick that has one (Google TV Streamer, Apple TV), or connect the server to the TV with an HDMI cable ([TV-SETUP.md](TV-SETUP.md)).
- **Signing in on the TV** needs no typing of the long password with the remote: choose **Quick Connect** on the TV's sign-in screen (behind *Manual Login* on some), and it shows a six-letter code. In Jellyfin on your phone, already signed in, open your picture, then *Quick Connect*, and type that code.
- **Casting from the phone** (the cast button in the Jellyfin app) does not work. The Chromecast or TV then fetches the film itself, and it cannot reach the private address. Use the Jellyfin app on the TV or stick instead.

---

## For administrators

The rest of this page is the technical reference.

Everyday apps: Jellyfin (8443), Seerr (8444), Immich (8445), Navidrome (8446), Nextcloud (8447), and the dashboard (8448, Tailscale only and for the owner only, see [DASHBOARD.md](DASHBOARD.md#who-can-see-the-dashboard): it shows everything, and changes fans, lights and apps only with your PIN; `"remote": false` under `"dashboard"` turns it off). Backends stay on localhost; management UIs (Sonarr, Radarr, Bazarr, Lidarr, Prowlarr, qBittorrent) are not in the private remote Serve routes. On the home network, when another program on the server already uses a port, setup takes a free one from 8450-8499 instead. It saves the choice in `"lan_ports"` under `"gateway"` in your settings, and the app menu page links each app with its port.

### Home LAN

Apply `lan_access` or the base `full` profile with your confirmed settings. Setup finds the home network connection by itself (a cable before Wi-Fi) and says which one it uses. `"lan_ip"` and `"lan_cidr"` under `"gateway"` name another. An app gets a home address only after setup has signed in to it with its saved login and the app itself says that its first account exists. When setup could not verify a login, it adds no address, says which app it is and what to do, and leaves the addresses made before as they were.

The home network's Caddy gateway uses a private certificate authority. A device that uses the home addresses must trust the exported public root certificate. Never copy the private key anywhere. The authority is Caddy's internal `local` one, with no limit on names, so a device that trusts its root accepts any name it signs. Its key stays in `gateway/caddy-state/caddy/pki` on the apps drive, and the server settings backup leaves that folder out (HOST-BACKUPS.md). `sudo python3 gateway_cert.py --export FILE` writes that certificate ("The warning at the home address", above). The home portal uses port 8442.

**Check each device before you rely on the home addresses.** Phones, and TV apps even more, often ignore a certificate authority you install. Android apps do so by default, and many smart-TV, Roku and Fire TV apps offer no way to add one. Test the Jellyfin, Immich and Nextcloud apps on each device you plan to use. If an app refuses the home certificate, use the Tailscale addresses below (with publicly trusted certificates), or a TV plugged into the server ([TV-SETUP.md](TV-SETUP.md)). Tailscale has clients for Android TV/Google TV, Apple TV and (sideloaded, not Vega OS) Fire TV only; LG webOS, Samsung Tizen and Roku TVs have none and need a streaming stick or the TV session ("On a TV", above). Casting to a Chromecast fails on both kinds of address. The receiver fetches the stream itself, and it neither trusts the private CA nor joins the tailnet. Reserve the server's address in your router (a DHCP reservation), so its home address stays the same.

### Away from home

Tailscale is part of the main installation (`sudo bash install.sh`). After the apps are set up, setup pauses to connect this server to your Tailscale account, turn on secure addresses (MagicDNS and HTTPS), create a private address for each everyday app (Jellyfin, Seerr, Immich, Navidrome, Nextcloud) and for the dashboard, and walk you through each app on your phone with a QR-code page. In the setup window, each app's phone step has a button that shows its login; in the terminal it shows the command that puts the password on the server's screen, with a QR code (`account-setup.py show APP`; see GUIDED-SETUP.md). These addresses are private to devices on your Tailscale account: Tailscale Serve, never Funnel, and no router port forwarding. Sonarr, Radarr, Bazarr, Lidarr, Prowlarr and qBittorrent stay reachable only on the server. To add or redo only this part later: `sudo bash install.sh --profile remote_access --apply --config my-config.json`. Exact steps: GUIDED-SETUP.md.

Setup writes the addresses in `/srv/nekoserver/reports/gateway-tailnet.json`, under `links`. Use the same complete https://...ts.net:port/ addresses at home and away, with Tailscale connected. The phone needs the official Tailscale app with its VPN allowed, access to the same tailnet, and each app's own login. Test with Wi-Fi off and mobile data on.

Tailscale Serve's HTTPS addresses are publicly trusted, so the phone does not need the home Caddy CA. They reach only the tailnet users and devices you allow, and the dashboard's address shows the dashboard only to you, the owner. This is not Funnel. These six addresses (five apps and the dashboard) need no router port forwarding, public IP, exit node or subnet router. When another program already owns a Serve address, don't reset Serve addresses that are not NekoServer's to get past it.

Tailscale lets the device connect. It is not a shared app login, a backup place or a photo or music player. Both the server and the phone need the internet. The server must stay switched on, with its drives connected. **Keep the server signed in:** Tailscale signs a device out after 180 days unless key expiry is switched off for it. In the Tailscale admin console (Machines), open this server's menu and choose **Disable key expiry** (setup says so too). Two weeks before the sign-in runs out, the dashboard shows the alert "Your server's Tailscale sign-in expires soon". When the server is signed out, it shows the urgent alert "Phone access stopped: Tailscale is signed out". To sign in again, run `sudo tailscale up`. Who may reach the server is yours to set in Tailscale (the tailnet policy).

Nextcloud answers on every gateway address at once. Each gateway only adds its address to Nextcloud's trusted domains, and links follow whichever address the device used. The first gateway's address is used for links in background emails. The Docker hop between the gateway and Nextcloud is a trusted proxy, so Nextcloud sees each device's real address for its sign-in limits and logs. Seerr's *Play on Jellyfin* buttons follow its Jellyfin *External URL* (Settings, Jellyfin). When it was empty, they led to `http://jellyfin:8096`, Seerr's own address for Jellyfin inside Docker, which no phone opens. Each gateway puts its Jellyfin address there: the Tailscale one, or the home one while there is no Tailscale one. An address you typed there yourself stays. Setup notes your phone tests as confirmed by you, apart from its automatic checks of the addresses and from the full server check.
