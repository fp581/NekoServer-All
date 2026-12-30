# NekoServer dashboard

The dashboard is your server's home page. It shows your apps, your backups and drives, and the hardware (processor, memory, graphics, temperatures, fans, network) live. You can also change things from it: set fan speeds and RGB lighting, restart an app or close a desktop app, install updates, add apps, and look after your drives, media folders, backup cards and Family Nest. When something needs a command, the dashboard shows the command for you to copy into a terminal on the server.

The technical details (what runs behind it, how sensors are read, fan safety) are at the end, under [For administrators](#for-administrators).

## Open it

| Where | Address |
| --- | --- |
| On the server | **http://127.0.0.1:8787/**, or **NekoServer Dashboard** in the app menu |
| Phone, tablet or another computer | **https://yourserver.tailXXXX.ts.net:8448/** with Tailscale switched on (setup shows your exact address, and the phone setup page has a QR code for it) |

The phone address works only on your own devices, signed in to your Tailscale account. Nothing is open to the internet.

### Open it on your other devices

This works on a phone, a tablet or another computer, at home and away.

1. **Sign the server in to Tailscale**, if you skipped that in setup: run `sudo bash install.sh` again in a terminal on the server.
2. **Install Tailscale on the other device** from [tailscale.com/download](https://tailscale.com/download). Sign in with the account your server uses, and leave Tailscale on.
3. **Open the dashboard's address there and bookmark it.** It starts with `https://` and ends in `:8448/`. The end of setup shows it, and so does the phone setup page on the server (`/usr/local/share/nekoserver-pages/phone-setup.html`). The **Apps** page has a link to each of your everyday apps.
4. **Have your PIN ready.** These devices can always look, but need the PIN to change anything. [Your PIN](#your-pin) says how to see it and how to change it.

### Who can see the dashboard

Only you, the server's owner. You need no extra step on your own devices.

| Who is asking | What they get |
| --- | --- |
| You, on the server itself | The dashboard |
| Your phone, tablet or computer, signed in to Tailscale with the account your server uses | The dashboard |
| A friend or relative you shared the server or an app with | A short page that says only the owner can see it |
| Someone else in your Tailscale network, with a login of their own | The same short page, unless you add them (below). It tells them that you can |
| A device with a Tailscale tag (Tailscale's own way to mark a device that belongs to nobody) | The same short page |
| A device on your home network without Tailscale | Nothing: the dashboard has no home address |

The short page does not name your server's apps, drives or backups. There is no PIN to type on it either, so an earlier PIN does not help. If your server can't check who is asking, it shows that page too.

**Someone else should see it too?** For example, your partner has their own login in your Tailscale network. Open Settings (⚙) and press **Choose who can see it** under *Who can see this dashboard*. It needs your PIN on every device.

- **Your own account** is at the top. It always works, so it can't be removed.
- **Other people in your Tailscale network** each have an **Add** button, so you don't have to type a login. You can also type the Tailscale login of someone who will join later.
- **Remove** takes someone off the list. They can't open the dashboard from their next click on.
- **Keep it only for me** says that you want nobody else. The alert *The dashboard now opens only for you* then goes away. You see that alert only while other people are in your Tailscale network and you have not chosen yet.

The people you add see everything you see, and with the PIN they can change everything. Two kinds of device can't be added. One is a device from someone else's Tailscale network that you shared the server with, because your server can't be sure who uses it. The other is a device with a Tailscale tag, because it belongs to no person. NekoServer only reads the names and logins from Tailscale. It changes nothing there.

A TV or a tablet that is signed in to **your** Tailscale account counts as yours, whoever holds it.

### Use it like an app

You can install the dashboard as an app. It then opens in its own window, with the cat icon and without tabs or an address bar.

- **iPhone / iPad (Safari):** Share (□↑) → **Add to Home Screen**.
- **Android (Chrome, Edge, Samsung Internet):** menu ⋮ → **Install app** (or **Add to Home screen**).
- **Windows, macOS, Linux (Chrome, Edge, Brave):** the install icon in the address bar, or menu → **Install NekoServer**.
- **On the server:** the **NekoServer Dashboard** menu entry opens it in Firefox when Firefox is installed. Setup signs Firefox in to the apps, so the apps you open from the dashboard there do not ask for their logins. Firefox opens it in a normal window, because it can't install sites as apps. Without Firefox, the entry opens it in an app window when Chromium, Chrome, Brave, Edge or Vivaldi is installed, otherwise in your normal browser.

To install it, open the secure Tailscale address (https) or the server's own address. Settings → *Use it like an app* shows the steps for the device you are on.

## The pages

| Page | What you see |
| --- | --- |
| **Home** | Overall status, the three most urgent alerts, apps, the free space of the media drive (named on its tile; the first drive when there is no media drive), how long the server has been running, and live processor, memory, temperature and network. The number of alerts on Home and in the menu is the same, with the urgent ones named (*3 alerts, 1 urgent*). The backups tile says what the Backups page says: every trouble with its count, and a failed backup is not hidden behind a running one (*1 backup failed · 1 running*). On a new server Home says **Getting started** until the first backups have run and the server check is done. It tells you when the first backup is due, and how to finish the check. This is not a problem. |
| **Ask Neko** | Only with the AI assistant set up (ASSISTANT.md). Ask what a reading means or what to do about a problem. Each alert on the **Alerts** page has **Ask Neko about this**. A fix it suggests runs only when you press **Run this fix**. Asking needs the PIN on every device, the server too. |
| **Apps** | Every installed app with its health, CPU and memory use, and an Open link. Select ☆ to keep favourites at the top in this browser. Right-click an app (on a phone, tap ⋯) to restart it. With qBittorrent installed, the **Downloads through a VPN** card says whether the download VPN is on and connected, and which address the internet sees. With the PIN, you can switch it on or off there (**Switch VPN on**, **Switch VPN off**) or add a new VPN file ([DOWNLOAD-VPN.md](DOWNLOAD-VPN.md)). |
| **Add apps** | Every app and extra from setup's first page, in the same words: what it does, what it needs, and whether it is installed. **Add** sets up one you left out, the same way setup does (with the PIN), and the page shows how far it has got. **Remove** takes an app away and keeps its data. See **Add apps** below. |
| **Backups** | Three answers at the top: **Latest backup** (whether each backup completed), **File check** (whether the stored files still match what was saved) and **Restore test** (whether bringing files back was tested). Below them, each backup with its last run, its next run and its button or guide. A result counts only for the drive in use now: after the media drive or the USB backup drive is replaced, a backup says **No backup on this drive yet**, with when the last one on the old drive completed. |
| **Restore** | Get photos and videos, Nextcloud's files, the list of app passwords, an app's settings, or one file or folder back from a backup, by date. Everything goes into a new folder, so nothing is replaced. See **Restore** below. Needs the PIN on every device. |
| **Hardware** | Processor (total, each core, clock, system load), memory, every graphics card and AI chip, network traffic, drive activity, batteries and UPS. Updates every 4 seconds. |
| **Sensors** | Every temperature sensor (grouped: processor, graphics, drives, motherboard…), fan speeds, power use and voltages. |
| **Fans & lights** | Fan speeds by temperature, fixed speeds, or the motherboard's own control, for every fan; finding which fan is which; colours, brightness and effects for RGB lighting. |
| **Processes** | Every process, including those inside each app (running, waiting, paused or finished), with processor and memory use. The badge counts them all; while you search, it shows the matches beside the total. Search and sort. Right-click a program (on a phone, tap ⋯) to restart its app, or to close an app opened on the desktop. |
| **Server health** | Drive space and health, RAID arrays and Btrfs pools (each drive of an array, rebuilds with their progress, and the error counters that show a drive going bad early); **Startup services**: what starts with the server, and whether it runs now; and **Health checks**: outage warnings, phone alerts, app health checks and waiting updates. |
| **Updates** | Three tabs. **App updates**: the version each app runs, the new versions waiting and the night each installs, with **Update now** if you don't want to wait. **NekoServer upgrade**: the release this server runs, a newer one to upgrade to, and whether the update night upgrades **NekoServer** automatically (*Automatic upgrades: off* when setup switched that off). **Linux updates**: the Linux updates that are waiting, and whether the server needs a restart. Changing anything here needs the PIN. |
| **Media folders** | Your films, shows and music: the NekoServer library and the folders of yours connected to it, whether each is there now, and where new downloads go. Add a folder, disconnect one, or send new downloads elsewhere; see **Media folders** below. Needs the PIN on every device. |
| **Drives** | Every disk in the server and what it is (the apps drive, the media drive, the USB backup drive, an Extra drive, a mirror's drive, the system drive, or not in use), and where your photos, films and shows, music, Nextcloud files and backups are stored, with their size. **Use this drive** or **Erase and prepare** for a disk not in use, **Stop using this drive** for an empty Extra drive, **Move to…** another drive, the old copy a move leaves (a **Switch … back to …** button, such as *Switch Photos back to Extra drive d3*, and **Delete old copy**), and **Add the replacement drive** for a mirror that lost one. To erase a disk or delete an old copy, you type the words shown and your PIN again. Needs the PIN on every device. |
| **Broken or missing drive** | Not in the menu. It opens from the alert of a drive that is not connected and from that drive's card on the **Drives** page, with **This drive is broken or lost…**. It says what to check first, what was on the drive, which copies NekoServer knows of, and how to get your files back. See **A broken or missing drive** below. |
| **Backup cards** | Only with backup cards switched on ([BACKUP-CARDS.md](BACKUP-CARDS.md)). It shows your backup cards: which one is in, which is full, how many files are on the cards and how many wait for one. **Look for cards** lists the SD cards and USB sticks plugged in. Then: **Use as backup card N** for an empty one, **Check this card**, **Use these cards again** for the cards this server made before it was set up again ([BACKUP-CARDS.md](BACKUP-CARDS.md)), and **Write to the card now**. Everything on it needs the PIN on every device, the server too. The Backups page shows your backup cards too, with **Write to the card now** and **Open Backup cards**. |
| **Family Nest** | Only with Family Nest switched on ([FAMILY-NEST.md](FAMILY-NEST.md)). **Your home’s backups** go to a family member's server: connect with an invite, choose the folders and the time, **Back up now**, **Test the connection** (it says which Tailscale step is missing), save the Recovery Kit on a USB key, and **Restore files** (the card shows how much is restored while it runs). **Family backups stored here** are the spaces you give family members on your server: **Store a family member's backups here** with **Make room for their backups**, the invite (shown once), how many old backups to keep, **Show what the next clean-up deletes**, **Delete old backups now** (in every space) and **When old backups are deleted**. There is also the nest's own Tailscale machine, which you share to let the family member in, with the access rule to copy for a strict Tailscale policy. You can make a space only once the nest is signed in to Tailscale. Everything on it needs the PIN on every device, the server too. |
| **Themes** | Every theme as a card with a small picture of it, dark and light. Press one to use it. Your choice is saved for you on every device you use through Tailscale, and for the server's own browser (see *Themes* below). |
| **Alerts** | Every active alert, most urgent first, each with **View guide**. An alert about the Family Nest or the old backups also has *Open the Family Nest page* or *Open the Backups page*, which takes you to the card with its buttons. The alert of a drive that is not connected has **This drive is broken or lost…**. |
| **Help** | Step-by-step guides, the error codes below, installing the dashboard as an app, and a report for someone who helps you (see **A report for a helper** below). |

On a phone the main pages are in the bar at the bottom; **More** opens the rest. On a tablet the menu becomes a slim icon rail. Settings (⚙) has larger text (Large, or TV for across the room) and the cat's animation (moving, or still pictures).

## Themes

The dashboard starts in the **Professional** theme. The **Themes** page in the menu shows every theme as a card with a small picture of it, dark and light: press a picture to use it (Settings (⚙) → *Theme* has the same list). A browser that had chosen the cat before stays with it.

**Your theme follows you.** Your choice (theme, light or dark, text size, the cat's motion) is saved on the server for each person. Through Tailscale, it follows who Tailscale says you are, on every device you open the dashboard on. It is saved for the browser on the server itself too. On the home network the dashboard does not know who you are, so there the choice stays in that browser. The Themes page says which it is. The server stores only these four choices, in one small file for each person in the dashboard's own folder (`/var/lib/private/nekoserver-dashboard-prefs`). It takes your name only from Tailscale itself.

| Theme | What it is |
| --- | --- |
| **Professional (quiet, no cat)** | The one a browser starts with. A calm panel where only the status has colour: grey-green neutrals, one blue for what you can press, one font made to be easy to read (Atkinson Hyperlegible Next), and no cat. |
| **Moonlit Neko (with the cat)** | Purple and peach, with the cat on every page. The status words are the same as in the other themes. |
| **High contrast** | Professional's layout in black on white, or white on black, with strong lines: most text is 12:1 or more. |
| **Ocean** | Professional's layout in deep blue-greens. |
| **Rose** | Professional's layout in warm greys with a rose accent. |

The setup window has the same two looks: it starts in Professional too, and the ◐ button beside ☾ / ☀ changes to the cat's colours and back.

Each has a dark and a light mode. The ☾ / ☀ button at the top right switches between them (in Moonlit Neko they are Neko night and Lamplight), and Settings can also follow the device.

In Professional every status has a shape as well as a colour, so someone who can't tell red from green still sees which: a **circle** when all is fine, a **triangle** when something needs you, a **square** when something is broken, a **ring** when it is not known yet. Every text colour reads at 4.5:1 or more on every surface, in both modes, as WCAG asks; a test measures it. The font is on the server itself: the page loads nothing from elsewhere.

## The cat

Neko, a small black cat, sits at the top of Home and shows how the server is doing. The words beside it say the same thing, and they are what counts: the cat never decides anything and never runs anything.

| Neko is… | When |
| --- | --- |
| **Afraid** | There is an alert. The words name the most urgent one, and **View alerts** opens the list. This comes first, whatever else is going on. |
| **Curious** | The server's status is out of date (or none has arrived yet), so nothing on the page counts as up to date. |
| **Playful** | A backup or another task is running. |
| **Happy** | A task has just finished. This shows once, for about three seconds. Opening the page does not replay an old one. |
| **Resting** | There are no active alerts. |

Every page also has a smaller cat of its own beside its main section, shown on that page only:

| Page | Its cat |
| --- | --- |
| **Home** (below Neko) | Sits and says hello |
| **Ask Neko** | Listens |
| **Apps** | Peeks in at the apps, from the left |
| **Backups** | Sleeps between runs, plays while one runs, is happy when one has just finished, and is worried when one needs attention |
| **Hardware** | Lies back with a slow tail swish |
| **Sensors** | Listens, ears turning, beside the temperatures |
| **Fans & lights** | Enjoys the breeze of a little fan |
| **Processes** | Pounces at a ball of yarn, with room for it (just for fun: it is not a progress bar) |
| **Server health** | Grooms itself, beside **Health checks** |
| **Updates** | Grooms itself too |
| **Alerts** | Calm while the list is empty, worried when there are alerts (on Home too, then) |
| **Help** | Peeks in at the guides, from the left |

A page's cat belongs to the page. It does not judge it. When something on a page is wrong, the page's panel is outlined and its own words say what is wrong, but the cat stays. For example, the breeze cat stays beside Fan control while the fan service can't be reached. Only the cats on Alerts and Backups follow what happens, as above. The page's own words and numbers are what count. If an animation can't be loaded, the page shows the same cat in its other size, then its still picture.

When the device asks for less motion (or Settings → *Cat animation* is *Still pictures*), every cat is a still picture.

## Fans & lights

- **Every fan output Linux can control is found automatically.** Give a fan output a name if you like ("Processor fan"), and each fan too: the **Fans** list under the cards shows every fan, its speed, and which output drives it (**Rename** to name it).
- **Three ways to run a fan:** **Motherboard control** (the server's own hardware setting stays in charge; this is the default), **Fixed speed** (one speed), or **Automatic by temperature** (a curve: the speed for each temperature). **Silent**, **Balanced** and **Performance** are ready-made starting points. Nothing changes until you press **Save setting**.
- **Curves:** drag a point, or click the chart to add one where you click. Pick a point to type its temperature and speed, or to remove it (**Remove point**, or the Delete key). A curve can follow up to four temperatures (**+ Add temperature**): it follows the hottest, so one fan can cool for the processor and the graphics card. **Slow down only after it cools by** (0 to 10 °C, 2 °C for a new curve) keeps a fan from speeding up and slowing down with every small change: it speeds up at once, and slows down once the temperature has really fallen.
- **Groups:** **New group** puts fan outputs together (the case fans, say), so one card and one setting runs them all. The group starts with the curve or speed of the first output you choose that has one. **Edit members…** adds or takes outputs out, **Ungroup** ends the group; an output that leaves keeps the speed it has. **Copy setting to…** on any card copies what it shows to other outputs and groups.
- **Detect fans** finds which fan is which. Press it, then **Start detection**. Every fan spins up to full speed, then each one is slowed in turn. It is loud, and takes about 10 seconds per fan. You can stop it at any time.
- **Intel MacBooks and Macs:** the fans of a Mac can be set too. 0% to 100% is the range the Mac gives for each fan, and the speed is shown in RPM as well. The mode that leaves the fan to the Mac is called **Mac's own control**. Which fan is which is known, so there is nothing to detect. The setting is saved on the server: it is applied at every start, with the dashboard closed too, by the control service. While that service is stopped, the Mac controls the fan.
- **When mbpfan or macfanctld controls the Mac's fan**, the card says so and offers **Let NekoServer control this fan**. It needs the dashboard PIN, on the server too. NekoServer then stops that program and keeps it from starting. When you choose **Mac's own control** for every fan again, switch fan control off in setup, or remove NekoServer, the program is put back as it was before. If someone starts it again meanwhile, NekoServer stops setting the fan and says so.
- **Safety limits.** NekoServer never sets a fan it controls below 20% (a Mac's fan: below the lowest speed the Mac allows). It sets every fan it controls to full speed when things get hot or a temperature can't be read, and hands the fans back to the motherboard, or to the Mac, when it stops. ("Fan control in detail", below, has the exact limits.)
- **RGB lighting** (on the motherboard, memory, graphics card and USB devices): pick a colour, brightness and effect per device, or **Apply to all lights**. Your choice comes back after a restart. Memory and motherboard lighting need one restart of the server after setup.

To leave fans and lights completely alone, set `"fan_control": false` under `"dashboard"` in `my-config.json` (or `"rgb": false` for the lighting only) and run `sudo bash install.sh` again. The motherboard then takes over again.

## Your PIN

**On the server itself**, anyone using the dashboard can change fans and lights. **Phones, tablets and other computers** can always look, but need the **PIN** chosen during setup to change anything. **Adding, removing, restarting or closing apps, updates, Ask Neko, the Restore page, the Media folders page, the Drives page, the Backup cards page, the Family Nest page, deleting old backups and choosing who can see the dashboard need the PIN on every device**, the server too. Once you unlock a device, it stays unlocked for 12 hours, or until you close the page.

After five wrong PINs, that device is locked out for 5 minutes (each further five, twice as long). Other devices, and the server itself, are not locked out. The PIN box says how many tries are left. When a device is locked out, it says how long it must wait and until what time (on that device's clock).

**Forgot it?** If setup made it for you, or you typed it on setup's accounts page, it is saved with your app logins. Run this in a terminal on the server (`/srv/nekoserver` is your apps drive's folder):

```bash
sudo grep -A1 'Dashboard PIN' /srv/nekoserver/secrets/accounts/APP-CREDENTIALS.txt
```

The number after `Secret:` is your PIN. Nothing shown, or the PIN is refused? Then choose a new one.

**Want a new one?** Run these two lines in a terminal on the server. The first deletes only the old PIN, nothing else. The second is the normal setup, which then gives you a new PIN on its accounts page. It asks you to type one. Or, if setup makes your passwords for you, it makes one: **Show login** on the finishing page shows it, and so does the line above.

```bash
sudo rm /etc/nekoserver-control/pin.json
cd NekoServer-All/nekoserver && sudo bash install.sh
```

If you installed with the install file, your folder has [another name](README.md#your-nekoserver-folder).

No PIN chosen during setup? Then the app controls stay off, and you can change fans and lights only on the server itself. To choose a PIN, run setup again in a terminal on the server: `sudo bash install.sh`.

## Restart or close apps

On a computer, right-click an app on **Apps**, or a program on **Processes**, as in the Windows Task Manager. **On a phone or tablet, tap the ⋯ button** next to it. With the keyboard, use the ⋯ button or the context-menu key.

- **Server apps** (Jellyfin, Immich, Nextcloud and the others): **Restart app** stops the app and starts it again, then waits until it answers again (up to 4 minutes). Its database keeps running. The card shows *Restarting…*, then the result.
- **Desktop apps** (anything opened on the server's own desktop, such as Firefox, Steam or Dolphin): **Close app** asks it to quit. Many apps save or ask first, but some quit straight away and **unsaved work in them can be lost**, so Close asks you first. If the app is still running after 10 seconds (it may be asking whether to save a file), the page offers **Force close**, which stops it at once. **Unsaved work in it is lost**, so Force close always asks first. A program started from another app (Firefox opened from a terminal, say) closes together with that app. The menu says so.
- **Protected, not stopped from here:** databases inside apps, backups, updates and the monthly check, system services, the desktop itself and NekoServer. Their menu says so.

**Backups and updates come first.** While a backup, an app update or the monthly check runs, **Restart app** waits, and the menu says which task is running (E47). Only one app restarts at a time.

**What an app's status means:**

- **Healthy**: the app's own health check passes.
- **Running**: the app runs, and it has no health check to say more. Try opening it.
- **Health check failed**: the app runs, but its own health check reports a problem.
- **Not responding**: the app runs, but gives no answer.
- **Stopped**, **Paused**, **Restarting**: as they say.
- **Not found in Docker**: the app was set up, and the container it runs in is gone. Run setup again.
- **Not set up**: setup has not set it up yet.

A busy processor does not make an app "not responding": converting a video can rightly keep every core at 100%.

## Add apps

**Add apps** lists what setup's first page offers, in the same words: the apps (Photos with Immich, Films and shows with Jellyfin, Music with Navidrome, Personal files with Nextcloud) and the extras (Steam on your TV, phone alerts, outage warnings, Ask Neko, Downloads through a VPN, Family Nest, a NAS, backup cards). Each card says what it does, what it needs (room on a drive, a TV and a desktop, Tailscale signed in, a VPN file), and whether this server has it: **Installed**, **Action required** (with what is left), **Stopped half way**, **Not added**, **Add it in setup**, **Not yet available** (something it needs is off) or **Not on this server** (with the reason). An app counts as installed once setup has set it up and its setup step has not failed since. The app's files alone are not enough, because setup writes them before Docker starts the app. When the last add of a part stopped half way, or still needs you, its card says so and has a **Retry** button, until a later add or setup run ends well. The list comes from the server. Setup writes it when it runs, so a server set up with an older release shows it after its next upgrade or setup run.

- **Add** (it asks for your PIN) sets the app or extra up. Films and shows and Music have the tick box **Also find and download new ones** above **Add** (Seerr, Sonarr, Radarr, Bazarr, Prowlarr and qBittorrent, or Lidarr). Steam on your TV has **Open Steam in Big Picture mode when this server starts**. A part inside a card (finding and downloading, once the app is there) has an Add of its own.
- **There is no second installer.** Add switches the part on in your settings, under the same key setup's first page uses. Then it runs setup itself in the background, with your saved settings and the steps this server is set up with, as an upgrade does. Setup's own steps install the app and make its account (a strong password, saved with your other logins: ACCOUNT-SETUP.md). They connect it to the other apps (a new Sonarr to Jellyfin, Prowlarr and qBittorrent, say), give it its addresses at home and on Tailscale, add it to the nightly backups and show it on the dashboard. The system's own packages are not updated. On Arch, an extra that needs a new package (Steam, say) tells you to run `sudo bash install.sh` in a terminal, which updates the system first. If that installs a new Linux kernel, setup stops and asks you to restart the server and run the command again.
- **While it runs**, the page shows the step setup is on (step 9 of 35, say) and the last lines setup wrote. Closing the page stops nothing. At the end it says that the app is added, *Finish setting up …*, or *Couldn’t add …*. *Finish setting up …* lists each thing left and why, such as signing in to Steam on the TV or signing the server in to Tailscale, with the link. *Couldn’t add …* names the step and its reason. Press **Retry** on its card, and setup carries on where it stopped. A part added while the server was not signed in to Tailscale gets its Tailscale address once you sign the server in and run setup again in a terminal.
- **One add at a time.** An add never runs beside setup, an upgrade, a restore, a drive move, a backup or the monthly check. Add is refused while one of those is at work, and while an add runs, they wait. An add needs every drive connected.
- **Some parts are added in a terminal**, because setup asks for something only you can type at the server: phone alerts (the topic's address), outage warnings (the check-in address), Ask Neko (which model fits the server's memory) and a NAS (its address and its disks). Their card says so: run `sudo bash install.sh` and switch the part on on the first page. You switch on **Downloads through a VPN** by adding your VPN file on its card on **Apps**. When one of these is switched on but stopped half way, its card points the same way again (the terminal, or the VPN card with **Open Apps**). Only the parts this page adds have **Add** and **Retry**. A part this server can't have says why instead of offering Add. Examples: Steam on your TV on a server with no desktop, or on Arch before Steam is installed. Arch installs new packages only with a full Linux update, which `sudo bash install.sh` does and the dashboard does not. Once the packages its card names are installed, the card offers **Add** within a minute.
- **To switch off an extra** (Steam on your TV, phone alerts, Family Nest and so on), run setup again in a terminal and switch it off on its first page. Its data stays.

### Remove an app

**Remove**, on an app's card, takes the app away and keeps its data. It asks for your PIN, and then says what will happen before you confirm.

- **What goes:** the app's containers, its place on the dashboard, its addresses at home and on Tailscale, its schedules, and what the other apps know of it. For example, Prowlarr no longer sends sources to a removed Sonarr, and Jellyfin no longer asks a removed Seerr. If the last app with an address goes, the apps' addresses are switched off. The dashboard's own Tailscale address stays.
- **What stays:** everything the app saved, in the same folders: its settings and database (`appdata/<app>` and `compose/<app>` on the apps drive), its saved login, and your files (photos, films, music, Nextcloud's files). The question and the card name the folders. **NekoServer deletes, moves and changes none of them.**
- **Your backups:** removing an app deletes no backup. New backups leave the app out, and no backup fails or raises an alert because the app is gone. Its data is then no longer backed up. Older nightly and monthly backups make room for new ones as always, so the last one with the app in it goes in time. Copies of photos and files on the USB backup drive stay.
- **Apps that need each other:** Seerr, Sonarr, Radarr and Bazarr need Jellyfin, and Lidarr comes with Navidrome. Removing Films and shows or Music takes them along. The question names them, and the button then says **Remove them all**. To remove only the apps that find and download, use **Remove** beside **Also find and download new ones**. Prowlarr and qBittorrent go with the last kind of downloads. Downloads through a VPN stops with them, and keeps its file and its switch, so downloads you add again go through the VPN again.
- **To use the app again**, press **Add** on its card. The card says that its data is still there. The app starts with the settings, the login and the files it had.
- **If it stops half way**, the card says so and has a **Retry** button. The app's data is safe either way. After a power cut or a restart, the server finishes the removal by itself when it is on again (`nekoserver-remove-resume.service`), once the backups that were missed are done.
- **It waits its turn** like an add: it is refused while setup, an upgrade, a restore, a drive move, a backup or an update night is at work, and it needs every drive connected.

Only apps have **Remove**. The dashboard, the backups, Tailscale and the shared folders are always part of the server. There is no second way to remove an app: Remove switches it off in your settings, as setup's first page does, and runs setup. It runs as `nekoserver-add@<item>:remove.service`, with the add's report and log.

An add never waits for an answer at a keyboard. Setup runs without one, so every question ends at once. Each step then takes its default (a strong password for a new app; Big Picture as you ticked it; no restore for Family Nest), or stops and says in plain words what still needs you. The add runs as `nekoserver-add@<item>.service`. Its report is `reports/jobs/add.json`, and setup's words are in `installer/adds/add.log` on the apps drive.

## Restore

**Restore** gets things back from a backup without a terminal. It uses the same program as the recovery menu ([RECOVERY.md](RECOVERY.md)), and it always restores into a **new folder**. It never replaces, moves or deletes a file you have now, and the apps keep running.

1. **Choose what you want back.** The page lists what this server has: photos and videos (Immich), Nextcloud's files, the list of app passwords, and the apps' settings.
2. **Choose the backup and its date.** Each place that holds a backup is listed with its dates: the media drive, and the USB backup drive while it is connected. The page says which one is the newest. For Nextcloud's files, choose the person. For app settings, choose one app or every app.
3. **For one file or folder**, choose **One file or folder**, then **Show files**. The page lists the folders and files of the backup you chose, as they were on that date. Open a folder, or type part of a name and press **Find files**. Then press **Choose file** or **Choose folder**.
4. Press **Check this restore**. The page shows which files come back, how big they are, how much room is free, and the new folder they go into. When there is not enough room, it says so with both numbers and starts nothing.
5. Press **Restore into the new folder**. For the list of app passwords, and for app settings from the USB backup drive, type the **backup password** first. NekoServer uses it for that restore only and never saves it.

While it runs, the page shows how far it is. You can close the page. At the end it says where the files are, how many there are, and what to do next.

- **Where the files go**: into `restored` on the media drive, for example `/mnt/nekoserver-media/restored/photos-20261114-093000`. Photos and Nextcloud's files are given to your account on the server, so you can open them there. The list of app passwords goes into a folder in `/root` that only the administrator can open. The page never shows what is in the list, only the command that does.
- **App settings are not put into the app.** The page shows the commands that put them in place, with your folder in them ([APP-BACKUPS.md](APP-BACKUPS.md#putting-one-apps-settings-back) explains each one).
- **It runs alone.** A restore does not start while setup, a backup, an app update, an upgrade, a drive move, an add or a removal of an app, or another restore runs, and the page says why. While a restore runs, they wait. A nightly backup that waited too long runs at its next time.
- **A restore that was cut off**, by a power cut for example, is said on the page the next time you open it, with the folder it was writing. That folder holds only part of the files. Delete it, then restore again.
- **Your file names stay private.** The page asks for the PIN before it shows them, and NekoServer does not write them to its logs or to [the report for a helper](#a-report-for-a-helper).
- **"Everything ever saved"** brings back the newest version of each file. The recovery menu can also restore every older version.

Not on this page: music, Steam and Samba settings, a monthly snapshot and backup cards (use the recovery menu), and backups in a Family Nest (use the **Family Nest** page).

## Media folders

Setup asks about the films, shows and music you already have. **Media folders** does the same after setup, at any time. For films, shows and music, it shows the NekoServer library and each folder of yours connected to it (**Ready**, or why it is not there now), and which one new downloads go to. Everything on this page needs your PIN, on the server too.

- **Add a folder**: choose what is in it, then type its path as this server sees it (for a NAS: where its shared folder opens on this server). Or press **Pick a folder** to choose from the drives and shared folders open under /mnt, /media, /run/media and /srv. **Use it where it is** connects it to the apps without copying anything. **Copy its files into the library** copies them, and your folder stays as it is. Tick **New downloads go there** to save new ones in it. For music, the page asks the same question as setup: `Back this up too?` The answer counts for music on a NAS, as in setup, and the music backup copies it from the next night on (each folder of music says whether it is backed up). The server checks the folder first, as the apps' account would use it. If a folder can't be used, it says why in plain words: no drive is open there, the apps can't read it, it is read-only, or it is not connected at every start. (`/mnt/nekoserver-drives`, where the Extra drives open, is NekoServer's own folder. Setup keeps it open to pass through, 0755, as /mnt.)
- **A new folder on an Extra drive**: offered for each kind while an Extra drive is connected. **Use for films, shows or music** on that drive's card on the Drives page opens it too. NekoServer makes `/mnt/nekoserver-drives/<drive>/media/<kind>` (`movies`, `tv` or `music`) for the apps. The apps' account owns it, mode 2775, as with the library's folders. The `media` folder above it is root's, 0755, and nothing else on the drive is changed. NekoServer connects it as a folder used where it is, with **New downloads go there** if you ticked it. It is saved as NekoServer's folder on that drive, so **Stop using this drive** waits until you disconnect it. For music, `Back this up too?` is asked as for a NAS (yes unless you say no), and the Backups page names the folder in the music backup's row. A folder you disconnect keeps its files. If you make it again, it is used as it is. In Jellyfin and Navidrome its library is named after the drive, as *TV Shows (Extra drive d4)*.
- **Send new downloads here**: new films, shows or music go to the NekoServer library, or to a connected folder the apps may write to (checked first). The folder they went to before stays connected, read-only, so what was downloaded into it stays in your library. That is so for a folder that took only the new downloads too. A folder NekoServer made on an Extra drive stays open to the apps instead. It holds only what they saved, and Sonarr, Radarr and Lidarr save a new episode, a better copy or a new album in the folder where its show, film or artist already is.
- **Disconnect folder**: the folder is disconnected from the apps. **NekoServer does not delete, move or change the files in it**. The apps just no longer show them. NekoServer cleans up after itself in the apps. Sonarr, Radarr and Lidarr drop the folder from their list of root folders when nothing of theirs is in it. Jellyfin drops the library NekoServer made for it when that library lists nothing. A library that still lists films or shows holds what you watched, so it is yours to remove, and the page says where.

Each kind can have up to 8 folders of yours connected. New downloads go to one place only (the NekoServer library, or one of those folders). With 8 connected, another one is refused until you disconnect one (or copy it into the library instead). Each folder keeps its place in the apps (`/data/existing/movies`, `/data/existing/movies-2` ...) for as long as it is connected. So disconnecting one does not move the others. The change is made by the same code setup uses, so setup and this page always agree, and both copies of your settings are saved. Then the apps that see these folders are restarted and told (Jellyfin's and Navidrome's libraries, the folders of Sonarr, Radarr and Lidarr). When something is left for you to do, such as a Jellyfin library to remove or Seerr's folder for requests to choose, the page says it under **What to do next**. When a step after the change does not finish (Jellyfin does not answer, say), the change is **Partly done**. It is saved and nothing is undone. **What to do next** names the step, why, and what to do (for example that Jellyfin's library was not updated, and to check that Jellyfin runs and then run setup again).

**A folder an app holds open** (a film playing from it, say) can't be disconnected right away. It is closed to new files at once, and the page says to restart the server. After the restart it is gone. **Copy its files into the library** starts at once. While it copies, the page shows how far it is (files and size copied of the total), the same on every device and after a reload. It also says that backups, app updates and the monthly check wait for the copy, or run at their next time when it takes longer than three hours. While a change is at work, the page says **Working on it…**. A second change waits until it has finished, and so does a change while setup, an upgrade or a backup runs.

## Drives

The **Drives** page shows every disk in the server and where each kind of your data is stored. Looking needs your PIN, on every device. To erase a disk or delete a copy, you type your PIN again and the words the page shows.

**Adding a drive.** Connect the disk and press **Scan for drives**. A disk that is not in use says what you can do with it:

- **Use this drive**: it has one Linux filesystem (ext4, XFS or Btrfs). Its files stay as they are.
- **Erase and prepare**: anything else (a new disk, one from Windows). **Everything on it is permanently erased**, and one ext4 filesystem is made. Check first that it is the right disk. You type the disk's size and the end of its serial number, as the page shows them.
- No button, with the reason: the system drive (the drive Linux runs from), a drive that already has a role, a disk that is in use (your server has something on it open), a mirror's drive, swap, or a disk smaller than 8 GB.

The drive becomes an **Extra drive** and is connected at every start. **Stop using this drive** disconnects one that holds nothing of NekoServer's. Nothing on it is erased. An Extra drive that is not connected is shown too, so you can still stop using one that died. When the last look found an old copy on it, the page says so and asks you to tick that NekoServer may forget that old copy. (If that drive is connected again later, it is refused until the old copy is deleted or used again.) Clean-up work that waited for the drive to be connected again (after an earlier move) is dropped when you stop using it, so a new disk that later gets its name never receives it.

**Giving your apps room on it.**

- **Use for films, shows or music** on the Extra drive's card opens **Media folders** with *A new folder on an Extra drive* chosen for that drive, and asks **How should this drive be used?** (the small (i) after each choice says what it means: press it, or rest the pointer on it for three seconds):
  - **Add as extra room**: new ones keep being saved where they are saved now. Once that drive is nearly full (less than 10 GB free), they are saved on the new drive by themselves. Nothing is moved.
  - **Continue on this drive**: new ones are saved on the new drive from now on. What you have stays on the old drive and keeps playing.
  - **Replace the old drive**: everything of that kind is copied to the new drive and used there (films and shows go together). This is **Move to…**, below, started from here.
- **Move to…** on a kind's card (photos, films and shows, music, Nextcloud files, backups) moves all of that kind. The files are copied while the apps keep running. For the last step every app pauses and then starts again by itself (the page says how long that took last time). The old copy stays on the drive it came from until you press **Delete old copy**.
- **Switching back.** The button names the kind and the drive, such as *Switch Photos back to Extra drive d3*. It uses the old copy again. When the drive with your files now is not connected, the button is *Use the older copy on …* instead: that copy does not have what was saved after the move, and the window says so. It is not offered for an old copy on the drive the files are on now, nor for one on a drive that is not connected. The page then says why.
- **When switching back is offered.** Only for an old copy that holds exactly what its move left there (NekoServer keeps a list of what the move left in it). Switching back brings the old copy up to date, following what was changed and deleted since, so it must hold nothing that exists nowhere else. Some old copies are different: one on a drive connected again after your files were switched back from it while it was away, one something was saved into, one an earlier release made, or one that a switch back had started to bring up to date before it stopped. For those, the page says why, and offers an ordinary move to that drive instead (*Move Photos to Extra drive d3*). It copies your files into a new folder on that drive and changes nothing in the old copy. Switching back is not offered either while the folder it would put your files in already holds files (an app saved there after the move, say). The page names that folder. NekoServer refuses such a move before it copies anything or stops an app.
- **Deleting an old copy.** The old copy is not in a shared folder. The page names its folder on the server, so you can look in it before you delete it. One of the different old copies above also says what it may hold in the **Delete old copy** window, which then asks you to tick that you have saved what you need. The server checks that tick itself. An old copy that holds files outside the folders NekoServer moved (a file someone put at its top, say) asks for the tick too. For any other old copy there is no tick: NekoServer first compares everything in the old copy with your files, by what is in them, while your apps keep running. That includes anything outside the folders it moved. It deletes the old copy only if every file is also in your files. Otherwise it deletes nothing, asks for the tick from then on, and says how many files are only in the old copy. When something is saved into the old copy while it is compared, nothing is deleted either. When another drive is connected inside the old copy's folder, nothing is deleted, and the page names the folder to disconnect first. Every old copy of a kind has its own row and its own **Delete old copy**, not only the newest. Each delete names the old copy by an ID that changes when what it holds changes. So a page shown before a file was added to the old copy cannot delete it. While the drive with the files now is not connected (or they cannot be read), **Delete old copy** is not offered: the old copy may then be the only copy you can reach.
- **When a move goes wrong.** When the page cannot read how the last change ended (its result is damaged or too big), it says so, and where that file is. If a move stops and putting things back stops too, the apps are started again and the page says so. NekoServer then waits for **Retry** to finish putting things back. When a move is undone while its new drive is unplugged, the page says that what the apps saved there stays on that drive. When it is connected again, that is copied back, and the rest shows as an old copy on that drive.
- Photos and Nextcloud's files are always in one place: they are moved, not spread over two drives. The apps' own settings stay on the apps drive.

**A mirror names its drives**: make, size and serial number, under **Mirrors**. NekoServer notes them while the mirror is whole. When one fails, the mirror's card shows **The drive to take out** and the drives to leave in. The serial number is also printed on the drive's label: compare the two before you take a drive out, with the server shut down. When NekoServer is not certain which drive failed, it says why, names none, and lists the drives that still work. You can read all this without the PIN.

**Blink this drive's bay** is there only when your server has bay lights it can switch and check, and only while NekoServer is sure which bay the failed drive is in. To find out, it lets each bay with a mirror's drive in it blink once for about a second. The light stops after 30 minutes, when the rebuild starts, or when you press **Stop blinking**. The first time, the page asks whether you see it. If you answer **No**, the button does not come back.

**A mirror with a drive missing** shows **Add the replacement drive**, and the rebuild's progress. While a mirror has lost a drive, **Erase and prepare** asks first on a disk the mirror could take as its replacement. It points to the mirror's card, and erases the disk for an Extra drive only once you tick that you want that. (**Use this drive**, which keeps a disk's files, is always offered.) Moving files onto or off a mirror that has lost a drive, or is being rebuilt, is not refused, because moving them off can be a sensible rescue. But the move window and its result say that it makes the rebuild slower.

**While a change is at work** you can close the page. The change goes on, and the page shows how it ended. After a power cut, your server deals with it as it starts, before Docker and the apps: a change cut off before its switch is undone, and one cut off after it gets its settings put right. The rest of finishing such a change needs Docker, so it runs just after Docker starts, and the apps start when it is done. Meanwhile the page says *Finishing now* and offers no **Retry**.

- A move cut off after its switch (the settings already name the new drive) is finished without deleting anything on the new drive. What the apps saved there stays, and so does a newer file there. Anything written on the old drive after the last copy is added, as the result says. A file it replaces is moved into a folder of its own at the top of that drive, never left beside your films or photos.
- If the new drive is full, or a file cannot be copied, what was not added stays on the old drive, in the old copy the result names. The move is finished all the same: the apps start, and no later start stops them again for that move.
- When a drive the change needs is not connected, the page names it and offers **Retry** and **Finish without that drive**. Use **Finish without that drive** only for a drive you have lost for good. It shows only while a drive is not connected. For a change that names no drive, the button is **Cancel this change**.
- When a drive was unplugged during a change and is connected again, the page says that your server can't use it until you restart it. After the restart, NekoServer finishes the change or undoes it.
- Some changes fail the same way every time, with all their drives there: an app that never stops, or a drive that stopped taking new files. Once a **Retry** could not finish such a change, the page also offers **Cancel this change**. NekoServer then stops trying, leaves your files where the settings say, and lists what is left.
- **Retry** and a restart leave a result on the page, also when they stop. A full drive is always named as full: which drive, what the step needed and what is free.
- **Finish without that drive** is refused while a mirror's new drive is being copied onto. The copy goes on by itself either way, and the change ends when the copy has finished.

**Set-aside files** lists what a Drives change set aside instead of deleting. That is the older versions of files it replaced (when a move was finished after a power cut, undone after its switch, or when what the apps saved on a drive that was away was copied back), and a copy an undo could not prove to be its own. A move's new copy that was kept when the move was undone after its switch is listed too. You can delete it without the tick, and NekoServer then first compares everything in it with your files. When the undo found something in it that was not the move's, or the check found files that are only in it, it needs the tick instead, and the row says so. Only what NekoServer itself wrote down as set aside has a Delete button.

**Files NekoServer does not use** shows what NekoServer only finds, as information with no button. That is a folder it named for a move and left behind, and files in the folder of photos, films and shows, music or Nextcloud files on a drive that kind is not on now. Such files can come from an app that saved there after a move, or from old folders that could not be moved aside, for example because the drive stopped taking new files. NekoServer tries again to move those aside at the next change and the next start. Look at these files, and delete them yourself if you do not need them. The backups, NekoServer's own folders on the apps drive, your Media folders, a drive a change is working on and a server with one drive are never shown there.

**Scan for drives** first does the clean-up that waited for a drive to be connected again. Each row says what it is, how big it is and where it is on the server (it is not in a shared folder). **Delete set-aside files** asks for the words shown, a tick that you have looked at it (the server checks it too), and your PIN. It deletes only while what is there is exactly what the page showed, and not while the drive with that kind of files is not connected. An undo says "Nothing was changed" only when nothing on your drives was changed. When it copied back what the apps saved meanwhile, it says that instead.

### A broken or missing drive

When the apps drive, the media drive or an Extra drive with files on it is not connected, its alert and its card on the Drives page have the button **This drive is broken or lost…**. You can read the page it opens without the PIN.

1. **Check that it is really broken.** The page names the drive by its make, size and serial number, and starts with the cable and a restart. When the drive is connected again, nothing has to be restored.
2. **What was on it, and what can come back.** For each kind of files, the page lists the copies NekoServer knows of, with their dates: on another drive of the server, on the USB backup drive, in a Family Nest, on backup cards, and an older copy left by a move. A backup on the USB backup drive is said as *last finished on* a date until your server has looked on that drive. **Check these backups** does that. It needs the PIN and is the same look the **Restore** page makes. When there is no known copy, the page says so.
3. **Put in a new drive.** The page says how big it must be. Connect it, press **Scan for drives**, and choose the backup each kind of files comes back from (the newest is chosen already). Then press **Erase it and restore my files** beside the new disk. The window shows the disk's model, size and serial number. Tick that the old drive is broken or lost for good, type the words shown and your PIN, and press **Erase and restore**. Everything on that disk is deleted.
4. **Your files come back.** One kind after another: photos, Nextcloud files, music, and films and shows when a Family Nest has them. The page shows how far each one is, also after a restart. Every file is checked against its checksum; a damaged one is taken from another backup when that has a good copy. At the end the page says how many files are back, and **Show the files that are missing** lists the others. NekoServer never replaces a file that is on the new drive already: the restore then stops and names the folder.

**While files are missing**

- **Nextcloud stays closed**, also after a restart or an update. An empty Nextcloud could make the computers that sync with it delete their own copies. **Start Nextcloud without these files** opens it anyway, with your PIN; pause the sync on each computer first.
- **Immich cannot start** before its photos are back. That is expected, and there is no alert about it.
- **New backups to a Family Nest wait**, so a backup without these files never pushes out one that has them.

**If something stops it**, the page says why and what to do, and **Retry** goes on. Keep the USB backup drive connected until the page says that your files are back. If it was pulled, connect it and press **Retry**. A restart needs nothing from you. If the backup drive is not at hand now, press **Erase it and use it without restoring yet**: the page stays, and you can restore later.

**What NekoServer refuses.** It does not start while your server can still see the old drive, and it never erases your USB backup drive, a backup card, a disk that is in use, or any other disk with NekoServer's backups on it. It never writes on the old drive. If you connect that one again, its card on the Drives page says that you replaced it, and **Use this drive** adds it as an Extra drive with its files.

**Not from this page.** Setup replaces the apps drive, because NekoServer's own programs are on it, and an Extra drive with apps' settings on it: `sudo bash install.sh`. A drive in a network storage box is replaced in the box. The recovery menu restores from backup cards. An Extra drive that held only folders from the Media folders page can simply be given up on the dashboard.

When a new drive was put in with setup instead, the page keeps the steps to your files for 30 days. **Get your files back** on the Drives page opens it.

A mirror that lost one drive still has your files, so it is not on this page: its card on the Drives page has the steps. When a drive's files were spread over several disks without a second copy (RAID 0), the page names the disk that failed.

Without the apps drive, your apps cannot run. The page gives the date of the newest nightly backup of each app on the media drive, by its name only: NekoServer cannot look into it, or read its records of the USB copy and of a Family Nest. A server with one drive has no page when that drive breaks, because Linux is on it too: follow [RECOVERY.md](RECOVERY.md).

## Error codes

When something goes wrong, the dashboard says what happened at the top of the page, with a link (*Help with E12*, say) to the error codes on the Help page. This list has the same codes with a little more detail.

| Code | Means | What to do |
| --- | --- | --- |
| E01 | Can’t reach your server | Check that your server is on. Away from home, turn on Tailscale on this device. |
| E02 | Your server is taking longer than usual | A backup or an update may be running. The page tries again automatically. |
| E10 | Waiting for your server’s status | Normal for up to a minute after the server starts. |
| E11 | Couldn’t load the latest server status | Wait a minute. If this continues, run setup again. |
| E12 | Server status is out of date | No new status for two collection intervals plus 30 seconds, and never under 3 minutes (180 s at the default 60 s): Help → *Server status is out of date*. |
| E20 | Live hardware data is unavailable | Other readings still update every minute. If live data does not return: `sudo systemctl restart nekoserver-dashboard.service`. Until then, older live readings are dimmed and marked with their time. |
| E21 | Server controls are unavailable | The page can’t reach the control service. It handles the PIN, fans and lights, and every app change: restarts, updates, Ask Neko, media folders and backup cards. Help → *Fans don’t change* shows the command to check it. |
| E40 | Page not found | Choose a page from the menu. |
| E41 | Use your dashboard address | Use 127.0.0.1:8787 on the server, or the Tailscale address. |
| E42 | This request is not supported | Reload the page. (For a fan or light change, the message says what was wrong.) |
| E43 | Enter your dashboard PIN | Phones, tablets and other computers need the PIN chosen during setup for fans and lights. Adding, removing, restarting or closing apps, updates, Ask Neko, the Restore page, the Media folders page, the Drives page, the Backup cards page, deleting old backups, the Family Nest page and choosing who can see the dashboard need it on every device. Press *Unlock changes* (for those, the page asks by itself). |
| E44 | Incorrect PIN | Check the PIN and try again. The message says how many tries this device has left; after the last one, how long it must wait. Forgot it? "Your PIN" above says how to find it or choose a new one. |
| E45 | Too many PIN attempts | The message says how long, and until what time. Five wrong PINs lock out that device for 5 minutes; each further five, twice as long. Other devices and the server itself are not locked out. When the message says that other devices together typed too many wrong PINs, phones and tablets get one more try every two hours; on the server itself you can still unlock. When it says the server itself typed too many, the server gets one more try every two hours; phones and tablets can still unlock, and choosing a new PIN (see *Want a new one?*) starts it over. |
| E46 | Couldn’t save your change | Nothing was changed, because it wouldn't survive a restart. The server's system drive may be full or failing. |
| E47 | Can’t complete this action right now | A backup, an update, the monthly check or another app restart is running (or one that stopped half way still has to be finished), or a drive it needs is not connected. Try again when it is done. The message says which. |
| E48 | Can’t stop this process here | Databases, backups, system services and the desktop itself are never stopped from the dashboard. Restart the whole app instead, or close only apps opened on the desktop. |
| E49 | Only the owner can see this | The dashboard opens only for the server's owner: on the server itself, and on devices signed in to Tailscale with the account your server uses. If this is your server, sign this device in with that account, then reload the page. See *Who can see the dashboard*. |

## A report for a helper

When someone helps you with a problem, they first ask which versions you have, which drives, what failed and what the logs say. The report answers all of that at once.

1. Open **Help** and press **Make a report**. It needs your PIN on every device, the server itself too, because it brings together a lot about your server in one place.
2. After a few seconds the whole report is on the page, as plain text. **Read it before you send it.** If you see anything private, do not send it, and tell us.
3. Press **Save the report** or **Copy the report**. What you save is exactly the text on the page.
4. Send it yourself to the person who helps you. NekoServer never sends it anywhere, and keeps no copy of it. **Close** takes it off the page.

**What is in it:** the versions of NekoServer, Linux, Docker and your apps; the processor and the memory; your drives by what they are for ("the media drive"), with their size, free room and health; which apps run; which checks, backups and updates failed, and why; the alerts of the last 30 days; and the last lines of NekoServer's own logs. The times in the logs are in UTC.

**What is left out:** passwords, keys, PINs and invites; email addresses, web addresses and network addresses; names of people, computers and drives; and the names of your files and folders. A word in angle brackets, such as `<name>`, shows where something was taken out. A line that may hold something private is left out whole, and the top of the report says how many were. The apps' own logs are never in it, because they are full of titles and names.

**What it can't promise:** a private word that your server doesn't know, in the middle of an ordinary sentence of a log, can stay in. That is why you read the report first.

**When the dashboard doesn't open,** run this in the NekoServer folder, in a terminal on the server:

```bash
sudo bash install.sh --report
```

It shows the same report and saves it as a new file in the folder you are in. Only you can read that file. It asks for your Linux password, not for the PIN. If NekoServer's background program doesn't run at all, it makes a shorter report and says so.

## After a restart or a power cut

When the server starts again, NekoServer starts by itself: the drives, then the apps, Tailscale (with your phone addresses) and the dashboard. (After a power cut, the computer itself starts again only when its BIOS/UEFI is set to: [SERVER-OS.md](SERVER-OS.md).) **Server health** → **Startup services** shows each of these. Anything that did not come back is on the **Alerts** page.

## Browser alerts and phone alerts

Settings (⚙) → **Turn on browser alerts** shows urgent alerts as notifications while the page is open on that device. For alerts that reach your phone when nothing is open, set up phone alerts ([NOTIFICATIONS.md](NOTIFICATIONS.md)). For a warning when the whole server goes quiet, set up outage warnings ([HEARTBEAT.md](HEARTBEAT.md)).

## A sensor is missing

Many motherboards need a small extra program, `lm_sensors`, before their temperatures and fans show up. Install it with the line for your Linux. Then run `sudo sensors-detect` (answer the questions with Enter) and restart the server:

```bash
sudo pacman -S lm_sensors          # Arch, Nyarch
sudo apt-get install lm-sensors    # Debian, Ubuntu, Linux Mint
sudo dnf install lm_sensors        # Fedora, RHEL, Rocky Linux, AlmaLinux
sudo zypper install sensors        # openSUSE
```

A missing reading shows "—" or "No load data", not a made-up 0. Help → *A sensor is missing* has more.

---

## For administrators

The rest of this page is the technical reference.

### Remote access and the port

The Tailscale address only shows the dashboard to the owner (Tailscale Serve, never Funnel). For each request, the web server asks Tailscale's own service on the server whose device it comes from (`/run/tailscale/tailscaled.sock`, questions only). The device must be signed in with the account the server is signed in with, or with a login in `"owners"` inside the same Tailscale network. Settings saves that list under `"dashboard"` in your settings, through a one-off service (`nekoserver-dashboard-owners.service`), and it counts from the next request. A tagged device, a device shared in from another network, and one that Tailscale does not know are refused (E49), and so is everyone when Tailscale does not answer. If you gave the server itself a tag, it has no account of its own: open Settings on the server itself and add yourself. NekoServer changes nothing in your Tailscale account. The dashboard's port is held by systemd from the start of the computer (`nekoserver-dashboard.socket`), so no other program on the server can take it and pose as the dashboard. To keep the dashboard on the server only, set `"remote": false` under `"dashboard"` in your settings and run `sudo bash install.sh` again. Connecting Tailscale after the dashboard was installed is fine: the next setup run gives the dashboard its Tailscale address. The port 8787 can be changed with `"port"` under `"dashboard"`; when another program on the server already uses it, setup takes the next free port from 8788-8799 by itself, writes it there and says so (the end of setup and the app menu entry show the right address).

### How sensors are found

There is nothing to configure. The dashboard reads what Linux reports:

- **Temperatures, fans, fan outputs, power, voltages:** every hardware-monitoring chip (`/sys/class/hwmon`): processor (coretemp, k10temp, zenpower), graphics (amdgpu, nouveau, i915, xe), NVMe drives, motherboard chips (nct67xx, it87, asus, gigabyte…), Wi-Fi cards and liquid coolers. **SATA drive temperatures are not read live:** on some hard drives that resets the spin-down timer, so an open dashboard could keep the media drive awake. They come from the drive health check instead (every 30 minutes, without waking a sleeping drive). If none report a temperature (some mini PCs, virtual machines), the system's thermal zones are used instead.
- **Graphics cards and AI chips:** every display adapter and NPU, named from the system's PCI list. AMD cards report their load and video memory; Intel graphics report their clock; NVIDIA cards are read through the NVIDIA driver once a minute.
- **Network and drives:** wired, Wi-Fi and Tailscale traffic; activity of every physical drive.
- **Batteries and UPS:** a laptop battery or a USB UPS.

To see everything the dashboard can read on the server:

```bash
/usr/local/lib/nekoserver-dashboard/v2.0.0-rc.17/nekoserver-runtime hardware
```

### Fan control in detail

Fan control is written in Rust, as part of NekoServer's runtime.

- **Every fan output is found automatically** (each `pwm` output Linux can control on the motherboard chip, graphics card or cooler).
- **The fans of an Intel Mac** (Linux's `applesmc` driver) take a speed in RPM instead: `fanN_target` with `pwmN_enable` from Linux 7.3 on, `fanN_output` with `fanN_manual` before. NekoServer keeps between the driver's `fanN_min` and `fanN_max`, and only reads a fan without a readable range. It always goes back to automatic, where the Mac's own controller sets it. Everything below holds for these fans too, but their floor is 0%, which is `fanN_min`.
- **Two programs never set one fan.** Every 10 seconds, on a Mac only, NekoServer asks systemd whether `mbpfan.service` or `macfanctld.service` runs. While one does, NekoServer leaves the fans alone; one it was setting goes back to the Mac. **Let NekoServer control this fan** disables and stops that service, after writing down how it was in `/etc/nekoserver-control/fan-programs.json`. If the service doesn't stop, or the fan doesn't take the speed, everything is put back. A service that systemd can't disable and enable again exactly (one made from an old start script, say) is never stopped: the page gives the command to run instead.
- **A curve that follows several temperatures** goes to full speed when any one of them can't be read (the one that can't may be the hot one). Its hysteresis only ever holds a speed up, never lower than the curve says for the temperature it last followed. **A group** is kept in `/etc/nekoserver-control/fans.json` beside each output's own setting, and each member output gets the group's setting, so everything below (the floor, full speed when hot, the hand-back) still works output by output. An output is in one group at most; there are at most 8 groups.
- **Curves** have 2 to 8 points and follow the temperature you choose. The yellow line shows the temperature now.
- **Detect fans** stops by itself if anything gets hot (85 °C, or near a sensor's own critical limit) or a temperature can no longer be read, and it won't start when no temperature can be read at all, or while a fan hasn't gone back to the motherboard. A fan whose speed can't be read is left out rather than guessed, and retrying it never pauses the temperature checks or Stop.
- **Safety:** speeds rise at once and fall gently (5% every 2 seconds), so fans don't hunt up and down. A controlled fan never goes below 20% (you can set a higher floor). Every controlled fan (**Automatic by temperature** or **Fixed speed**) goes to full speed 3 °C below a sensor's own critical limit, at 105 °C, after five minutes above 95 °C (today's processors run at 95-100 °C under full load by design, so one such reading is no emergency), when its curve's temperature can't be read, or when no temperature can be read at all. A fan that stops at the speed it is given (some fans can't run at 20%) is noticed when *Detect fans* has linked it to its output: after a few seconds it gets full speed, and the page asks you to raise **Never slower than**. A fan is only taken over when its own setting can be read, so it can always be put back; and before every change NekoServer checks the fan output still belongs to the same chip (Linux reuses hwmon numbers when devices come and go). If the control service stops for any reason, a crash included, every output is handed back to the motherboard: the motherboard's own setting is written down before a fan is changed, and kept until it has really been put back. A fan the motherboard won't take back runs at full speed (shown as *Couldn’t return fan control to the motherboard*; if even full speed can't be set, the page says so) while NekoServer keeps trying. A damaged recovery note is not deleted: it stays, and the page asks you to check the fans. Switching fan control off in setup only finishes once every fan is back with the motherboard.

### RGB lighting in detail

**RGB lighting** goes through **OpenRGB**, which setup installs from the system's own repository when it has one (Arch does; Debian and Ubuntu may not; lighting is then skipped, and the page says so) and runs as a service. OpenRGB runs as root, so only the control service can reach it: OpenRGB runs in a private network of its own that no program on the server can connect to, and the only way in is a socket only root may open (`/run/nekoserver-openrgb/openrgb.sock`), which systemd's socket proxy passes on into that network. Of the server's devices it may open only the ones lights are on (the memory and motherboard's SMBus, USB light controllers), and it may write only in its own folder. Lighting also needs that proxy (`systemd-socket-proxyd`, part of systemd); setup looks for it and skips lighting on a system without it. Lighting devices reached over the network (smart bulbs, Wi-Fi light strips) are not supported for that reason; lighting inside the server and on USB is. Each device gets a colour, brightness, an effect and on/off; **Apply to all lights** sets every device at once. Your choice comes back after a restart, also for a device that shows up later or was reset (NekoServer checks every 10 seconds that each device still shows its choice). Effects that make their own colours (a rainbow, say) can't be dimmed, so colour and brightness are switched off for them. Identical devices (two matching RAM sticks) are told apart by their serial number, or else by where they are connected (a slot address, never a path Linux may renumber after a restart). Memory and motherboard lighting need the i2c driver, which setup switches on; restart once after setup. With `"rgb": false` NekoServer leaves lighting completely alone: it never reads or changes it, not even through an OpenRGB you run yourself.

### The PIN in detail

Only the owner's devices get as far as the PIN (see *Who can see the dashboard*). Each device is counted on its own (by its Tailscale address, which Tailscale sets for each device), so a phone typing wrong PINs never locks out another phone, a tablet signed in to the same Tailscale account, or the server itself. All other devices together may type 50 wrong PINs; after that only one more try every two hours is allowed among them, so many devices guessing side by side are stopped too, and the message then says that other devices used up the tries. That also means a device of yours that keeps typing wrong PINs can keep every phone and tablet waiting for as long as it goes on: devices already unlocked stay unlocked until their 12 hours end, the server itself can still unlock, and removing that device from your tailnet (on Tailscale's admin page) ends it. The server itself is never locked out by other devices. On the server itself each account is counted on its own, and a program on the server that pretends to be a Tailscale device is refused, so it can't use up the devices' tries. All of the server's accounts together may type 50 wrong PINs, with one more try every two hours after that (phones and tablets are not held up by it; choosing a new PIN starts it over). These shared limits hold whatever the dashboard's web server names as the source. A PIN has 6 to 8 digits (one chosen before 0.28.7 with 4 or 5 still works), and setup refuses a new one that is easy to guess: a digit or group repeated (000000, 121212) or a straight run (123456, 987654). The control service keeps only a slow, salted hash of the PIN (`/etc/nekoserver-control/pin.json`); setup asks for a PIN only when that file is missing. A PIN made or typed on setup's accounts page is also kept in plain text with your app logins (`secrets/accounts` on the apps drive, readable by root only), so that **Show login** and the line under *Forgot it?* can show it; a monthly snapshot made without a backup key holds that folder unencrypted (see MONTHLY-MAINTENANCE.md). A PIN typed in the terminal is kept only as the hash.

### App restarts in detail

**Restart app** stops all of an app's parts together and in order, then starts them again. Its **database and cache keep running**: Immich restarts its server and machine learning, Nextcloud its web part and its background jobs. **Close app** sends Linux's ordinary "please quit" signal (SIGTERM) to every process of the app's systemd unit in `app.slice`; **Force close** sends SIGKILL. The server refuses a restart while a backup, an app update or the monthly check runs, or one that stopped half way still has to be finished (E47). If a restart is ever cut off half way (the server loses power, say), the parts it had stopped are started again once no backup or update needs the apps stopped (its note is saved in `/etc/nekoserver-control`).

"Not responding" comes from Docker's health check where the app has one (Immich, Seerr), or, when you switched them on (`"enabled": true` under `"monitoring"`; they are off by default), the app health checks, which ask each app for a page every hour (**App health checks** on **Server health**).

### Startup services in detail

After a restart (or a power cut):

- the drives open, then **Docker** starts (it waits for both drives) and starts every app again;
- **Tailscale** reconnects, with its phone addresses. After a power cut, NekoServer first puts back the name lookup settings that Tailscale had replaced ([RECOVERY.md](RECOVERY.md#no-name-lookup-after-a-power-cut));
- the **dashboard** starts, takes its first readings 15 seconds after boot and every minute after that, and restarts itself if it ever stops;
- the **home network gateway** (the HTTPS addresses at home) starts once the drives and the network are there. If its start check refuses (the server's home address changed, say), it tries six times, about a minute, then stops and shows as stopped with an error. When the home address changed, NekoServer follows it by itself (`nekoserver-home-address.timer`): once the new address is still there a minute after it was first seen, setup is run again without questions and the gateway starts at the new address. With no home-network address at all (a cable out, the router off) nothing is changed, and the gateway comes back with the network.

**Server health** → **Startup services** shows each of these, and says two things apart: whether it starts automatically, and whether it is running now. A service that stopped with an error is not shown green, even when it starts automatically; the **Alerts** page lists it (urgent for Docker, Tailscale, the dashboard and Samba), together with anything switched off.

### Install or update

The dashboard is part of the normal setup (the full profile installs it). To install or refresh just the dashboard:

```bash
sudo bash install.sh --profile dashboard --apply
```

Setup refreshes its service definitions and its menu entry. Its files are kept per release under `/usr/local/lib/nekoserver-dashboard/v2.0.0-rc.17` (one folder per release, and when a setup run has finished, the folders of earlier releases that no service uses any more are removed; a changed file there stops setup rather than being overwritten). A menu entry or launcher you wrote yourself at the same place is kept.

### What runs, and what it can see

Three parts, all from the bundled Rust program (see RUST-RUNTIME.md), plus OpenRGB for lighting:

- **The collector** (`nekoserver-dashboard-collect`, root, every minute): drives, SMART, apps and their resource use, backups, checks and what starts at boot. It writes one public snapshot, `/run/nekoserver-dashboard/status.json`, with selected fields only (no passwords, no file lists). Private history and SMART state stay on the apps drive, with one reading a day of how full each drive is (`dashboard-state/space.json`, kept for 400 days, for a later release). It refuses to read them when the apps drive's identity is wrong.
- **The web server** (`nekoserver-dashboard`, an unprivileged throwaway user): serves the page, the snapshot, live hardware readings and the process list. It listens on 127.0.0.1 only, can't reach Docker, the apps drive or the settings, answers only its own addresses and only the owner, refuses cross-site requests and never changes hardware itself: fan and light changes are passed to the control service. Live readings are taken only while a page asks for them.
- **The control service** (`nekoserver-control`, root, because only root may set fan speeds and stop programs): the only part that changes anything. It listens on a private socket that only the web server can use, checks every request (ranges, known outputs, the PIN; for app controls, which app or program it is and whether a backup runs), and its settings are kept in `/etc/nekoserver-control`. It runs whenever the dashboard is installed; with fan control switched off it never takes a fan over. When it stops, the fans go back to the motherboard; an app it is restarting is finished first. It uses the server's own network, but only its 127.0.0.1: after restarting an app it checks there that the app answers.
- **OpenRGB** (`nekoserver-openrgb`): talks to the lighting. It runs in a private network of its own. The control service reaches it through a socket only root may open (`nekoserver-openrgb-proxy.socket`); on the first connection systemd starts `nekoserver-openrgb-proxy.service` (systemd's socket proxy) inside OpenRGB's private network, which passes the requests on. So no other program on the server can reach OpenRGB (and skip the PIN), and OpenRGB shares no `/tmp` with the control service. Setup stops the control service and lighting together and starts them again in order (OpenRGB, its socket, the control service), so an upgrade takes effect at once, without a restart of the server; it then checks that OpenRGB really is in a private network, and stops it if not. The server check (ACCEPTANCE.md) checks both: the control service on the server's own network, OpenRGB in its own.

Process names are shown, never command lines, environments or user names. The page keeps favourites and settings in your browser only; the report in Help is made only when you ask for it, and nothing sends it anywhere.

```bash
systemctl status nekoserver-dashboard.service nekoserver-dashboard-collect.timer nekoserver-control.service nekoserver-openrgb.service nekoserver-openrgb-proxy.socket
sudo journalctl -u nekoserver-dashboard-collect.service -n 50
```

### What the readings mean

| Reading | Source |
| --- | --- |
| Processor | Time spent busy between two readings (`/proc/stat`), total and per core. 100% for a process = one full core. |
| System load | Load average over 1, 5 and 15 minutes; below the number of threads means the processor keeps up. |
| Memory | Total minus available memory (`/proc/meminfo`). |
| Temperature on Home | Hottest processor sensor. An alert after five minutes at 80 °C or more (urgent after five minutes above 95 °C), or at once at the chip's own critical limit or 105 °C: one hot reading under load is normal. |
| Name lookup and the internet | Shown only as an alert. Every 10 minutes your server looks up a name on the internet (`api.github.com`, which the daily update check uses too). When that fails twice in a row, the alert says whether only the name lookup is broken ([RECOVERY.md](RECOVERY.md#no-name-lookup-after-a-power-cut)) or your server can't reach the internet at all. |
| Drives | Space from the apps drive and the media drive, once they are open and their identity is checked; health from read-only SMART every 30 minutes. A sleeping drive is not woken, so its health can show **Not checked yet**. An SSD that is only too hot gets an alert of its own and is not called failing. |
| Apps | Docker containers by their NekoServer project. "Running" doesn't prove that an app works; the app health checks and the server check do. An app setup has not got to yet (setup stopped before it) shows as **Not set up**, with one alert saying to run setup again, and nothing to open or restart; it is not counted as stopped. The *Steam Big Picture* card appears only once setup has set up Steam on your TV. While the apps drive or the media drive is not connected, the apps it stopped are named in that drive's alert instead of one alert each. |
| Updates | Three tabs. **App updates**: each app's version, the new versions waiting and the day each installs by itself, its last snapshot and how its last update ended; **Check for updates**, **Update now**, **Install at the next update night** (each with the PIN) and the app's own release notes. Both update buttons start a background service that takes a snapshot first, checks the app afterwards and undoes a failed update, so closing the page stops nothing. **NekoServer upgrade**: the release this server runs, the newest one on your channel with its release notes, **Check for updates** to look for a new release now (otherwise once a day), the night the update night installs it by itself (not a release whose last upgrade failed and was put back, or waits for setup in a terminal: the tab says so, and only the button tries it again), and **Upgrade NekoServer** (with the PIN): a background service downloads it, runs its setup with your settings (never Linux updates), checks the result and puts the previous release back if it fails. **Linux updates**: the Linux package updates that are waiting and whether the server needs a restart, read once a day; and what NekoServer installs of them by itself: the security updates on the weekly update night and all of them on the monthly night, each unless switched off in setup (on a Linux that updates only as a whole, such as Arch, only the monthly night installs, and only after a snapshot of the system drive that the boot menu can start). See MONTHLY-MAINTENANCE.md, "Weekly app updates", "Upgrading NekoServer itself" and "Linux updates". |
| Backups | Each backup's last attempt, last success and schedule. A last success saved while the clock was ahead (later put back) is kept and shown as "now" rather than disappearing; the same goes for the last check-in and the last check for alerts to send. **File check** shows whether every copy matched its saved checksum (SHA-256) at the **last full check**, which the monthly check makes (for the USB drive, when it is plugged in on that night); the weekly copies compare sizes and dates only, so they do not count as a check, and damage a full check found stays listed until it is repaired. A full check with no valid date, or older than 35 days, is not shown as passed. **Restore test** counts the witnessed restore tests for each kind of data this server backs up (photos, Nextcloud files, music, app settings, server settings), says which were tested, and shows **Passed** only once every one of them has passed. Until then it says how to try one (the recovery menu) and record it (`sudo python3 acceptance.py --profile full --save --manual` in the NekoServer folder): a restore done with the menu counts once it is recorded. An answer given on setup's finishing page counts too: of that answer and the checklist's, the newer one counts, and a "did not work" counts when it is not known which came first, as on the finishing page; a restore marked as not working shows as **Failed**, naming it. Pressing **Test later** on the finishing page does not replace an earlier answer: a restore you said did not work stays **Failed** until you try it again and it works. A USB copy that holds both photos and Nextcloud files needs both tests. While this server backs up to a Family Nest, a restore from the nest is one more test: it counts by itself once a restore on the Family Nest page (**Restore files**) has completed. NekoServer records that by itself when the restore completes, so it is said as *Latest Family Nest restore completed*, apart from the tests you confirmed (*Confirmed by you*). With more than one nest, each nest counts by its own last restore: Family Nest is tested only once restoring has worked from every nest, and shows as **Failed** when the last restore from any nest failed. The words then name each nest, as the Family Nest page does, where it did not work or was not tested yet. A nest you are no longer paired with does not count. A backup that is switched off (its app is not set up) shows as **Off** and needs no test. Every backup needs both the apps drive and the media drive. While one of them is not connected, each backup shows **Drive not connected** (not its last result), the file check of the photo archive on the media drive shows **Drive not connected** too, and only the drive's alert is raised. A weekly app update that was undone (the updated app did not start well, so it was put back on its previous version, and works) shows as **Update undone**: a warning, not an urgent failure; it is tried again the next week. Backups saved from before a drive change (the apps drive replaced, or Linux installed again) are listed by kind, with how many and how big; they stay until you bring files back from them or press **Delete old backups** (with your PIN typed again), after which each new backup deletes the oldest of them. Restore first what you need. Next runs are shown in this device's own time. A long reason is shortened at a whole sentence, with *Show more* for the rest. |

Warnings appear for missing drives, drives 90% full (critical at 97%), SMART problems, stopped apps, failed or overdue backups, damaged backup files, and anything that won't start after a restart.
