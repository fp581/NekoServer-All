# Phone alerts

NekoServer can send a message to your phone when something on the server needs you: a drive that is not connected, a backup that failed, an app that stopped, the server running hot. The message is sent even when the dashboard is closed. Phone alerts are optional. Without them, the dashboard still shows every alert.

The messages go through **ntfy** (say "notify"), a free notification app. In ntfy you follow a **topic**. A topic is like a private channel with an address, such as `https://ntfy.sh/neko-k3v9…`. The server sends its alerts to that address, and every phone that follows the topic gets them.

The technical details (what is sent and when, the files, the timings) are at the end, under [For administrators](#for-administrators).

## Set it up

1. Run `sudo bash install.sh` in the NekoServer folder and switch on **Send alerts to my phone** on the first page. (Did you answer no before? Run setup again and switch it on; or set `"wanted": true` under `"notifications"` in `my-config.json`.)
2. When setup reaches the step, it shows what to do on the phone:
   1. Install the free app **ntfy** on your phone and open it.
   2. In the app, add a topic to follow. Its name is all that keeps others from reading your alerts, so take a name nobody could guess. Setup makes one for you and shows its full address.
   3. Type the same address into setup (it is hidden while you type, like a password). If your ntfy server gave you an **access token** (a key that lets NekoServer send to a private topic), type that too; most people leave it empty.
3. Setup sends one test message, called **NekoServer test**, and asks `Did the test message arrive on your phone?`. Look at the phone and answer.

Answered no? The address is hidden while you type, so you cannot see a typo. Check the address in the ntfy app, and check that the phone lets ntfy show notifications. Then run `sudo bash install.sh` again. It asks for the address again and sends a new test.

To do this another time, press Enter alone at the address, or press **Set up phone alerts later** in the setup window. Nothing else waits for it.

## Later

- **Is it worth waking for?** Each line of a message starts with how urgent it is. A new urgent problem (a drive not connected, an app that does not answer, a backup that failed) starts with **Urgent**. It comes at ntfy's highest priority, which can sound through the phone's quiet hours. Look at the dashboard when you can. A smaller problem (a drive filling up, the USB drive not plugged in for the weekly copy) starts with **Needs attention**. It comes with the phone's normal sound and can wait for the morning. A problem that is solved starts with **Fixed**. While a problem lasts, a reminder comes every 12 hours. Its lines start with **Still urgent** or **Still needs attention**, and ntfy delivers it without sound or vibration.
- **Alerts stopped arriving?** The dashboard then says *Phone alerts are not being delivered*. When your server could not reach the alert server at all (the internet is down, say), the dashboard says so. The alerts wait, and they are sent automatically once the alert server can be reached again. If your internet works, or the alert server refused the message, run `sudo bash install.sh` in a terminal. It sends a test message. When the alert server refuses the saved address or access token (a token you took back in ntfy, say), setup asks for both again and tests the new ones. When it is a network problem, setup says so, and the step stays unfinished until you retry it.
- **To change the address later:** put the new one in `"endpoint"` under `"notifications"` in `my-config.json`, then run `sudo bash install.sh --module notifications --apply` in a terminal and answer yes. It asks you to confirm the change, and asks for the new topic's token. Until you do, alerts keep going to the earlier topic.
- **To switch alerts off:** run `sudo bash install.sh` and switch **Send alerts to my phone** off on the first page.
- **The whole server is off?** Then it cannot send its own alert. For that, set up outage warnings ([HEARTBEAT.md](HEARTBEAT.md)): a service outside your home warns you when your server stops checking in.

Who can read your alerts: on the public ntfy server (`ntfy.sh`), anyone who knows a topic's address can read it without signing in. A long random name makes it hard to guess, but it is not a lock. The alerts name what is wrong ("Media drive needs attention."), never your files, passwords or addresses. When a mirror loses a drive, the alert also has that drive's make, size and serial number. For a topic only you can read, use an ntfy server with accounts and an access token.

---

## For administrators

The rest of this page is the technical reference.

A Rust program sends the alerts, started every minute by `nekoserver-notifications.timer`, even when no browser has the dashboard open. It sends them to an HTTPS ntfy topic on the ntfy server you chose, or on your own. Use a topic with access control and a token to send with. A hard-to-guess public topic name alone is not access control.

Setup does not create an ntfy account, reserve a topic or install a phone app. Where it is hosted, subscriptions, the provider's limits and any costs stay your choice. The only message setup sends is the test message, to the address you typed.

### The step on its own

The alert sender is part of NekoServer's own program, which setup downloads ready-made for the release or builds on this server ([README.md](README.md)). curl and the system CA certificates must be available (setup installs them).

```bash
python3 installer.py --module notifications --check
sudo bash install.sh --module notifications --apply
```

The step asks for the full topic address, such as `https://ntfy.example.com/my_private_topic`, and an optional bearer access token; both are typed hidden, in the terminal or in the setup window. Setup saves them in `/etc/nekoserver-notifications/config.json`, which only root can read. They are not in the settings file, on the dashboard, in the service's command line or in the copies of the release. Running setup again keeps the address and token, and updates the timings. You can also put the topic address in `notifications.endpoint` in `my-config.json`: setup then asks only for its token. The private file itself must stay `0600`, owned by root; do not paste it into logs or support reports.

With nobody at the terminal and no address saved, the module reports `needs_setup` and does not switch on a new timer. The `full` profile includes notifications, and an update adds the step to the profiles of an older `my-config.json` (a step you took out yourself stays out). The address, the token and what was sent are saved on the system drive (the drive Linux runs from). A copy is in the server settings backup on the media drive, not encrypted (HOST-BACKUPS.md). After you replace Linux, setup asks for the address again.

Setup takes only an HTTPS address with a host name or IP, an optional port and one topic path. It refuses a login inside the address, a token in a query and a redirect. TLS checking stays on. If your own ntfy server uses a private CA, the server must trust it the usual way. The sender ignores proxy settings, so the server needs a direct connection to the ntfy server.

### Test on your phone

```bash
sudo systemctl start nekoserver-notifications-test.service
sudo journalctl -u nekoserver-notifications-test.service -n 20 --no-pager
systemctl status nekoserver-notifications.timer
sudo journalctl -u nekoserver-notifications.service --no-pager
```

The test sends a message marked as a test, and notes whether the ntfy server took it. Its log (the second command) says what happened and what to check. It runs as the alerts' own user, as the timer does. The alerts never run as root. Check that the phone that follows the topic gets it, with the dashboard closed. An alert server takes a message for a topic name with a typo in it just the same (ntfy.sh makes any topic it is sent to). So "accepted" does not prove the address is the one your phone follows. During setup, when you answer that the test did not arrive, the step waits, and the next `sudo bash install.sh` asks for the address again (changing it: "Later", above). The ntfy server taking a message does not prove that the phone shows it, how fast it arrives, or that the phone allows it. Test your own phone, network and ntfy server together, including what ntfy needs for iOS or for your own server's push.

### Alerts and grouping

| Condition | Behaviour |
| --- | --- |
| A drive that is not connected, or the wrong drive in its place | Can be sent at once as urgent, within the usual spacing and waiting between messages |
| A NekoServer upgrade that failed, when going back to the earlier release failed too | Urgent, at once, within the usual spacing between messages; fixed once the server passes its check again |
| A shared folder of yours on the network (films or music used where they are) that does not answer or is not in the library, with its apps stopped | Urgent, after the waiting time; fixed only once its check says it answers and is in the library |
| A drive's health ([STORAGE.md](STORAGE.md#your-drives-test-themselves)) | Says what to do first: check its cable, have a new drive ready, or replace the drive (urgent). While nothing changes, it is repeated once a week. A drive that passed its test sends nothing |
| Little free space on a drive, an SSD that is too hot, the processor too hot for five minutes (or at the chip's own limit) | Needs attention, from the latest readings |
| Tailscale signed out or its sign-in running out, monthly backups without a backup password, the outside service of the outage warnings not reached, phone alerts that could not be delivered for a while | Needs attention, like the others, so a problem shown on the dashboard also reaches the phone |
| A photo or media app backup that failed, is late or has its schedule off | Names that backup; a backup that is running, or whose state is unknown, does not count as fixed |
| A media app that does not answer or is unwell | Waits for the set waiting time first, so a short restart sends nothing |
| The check of the media apps' connections failed or stopped running | Says so; no raw answer from an app is sent |
| The dashboard's readings are missing, damaged or out of date | Says the readings are out of date, and keeps the problems already sent |
| Backup cards ([BACKUP-CARDS.md](BACKUP-CARDS.md)): a card that is full, or a copy onto a card that stopped | Needs attention, never urgent. The phone says that the latest run of the backup cards did not fully complete; the dashboard says which card, and what to do (*Card N is full. Plug in a new card. It becomes card N+1.*) |
| Backup cards switched on, and nothing saved to any of your backup cards for 30 days | A quiet reminder, sent at the low priority (no sound or vibration) even the first time |
| A problem sent before is now fixed | Sends **Fixed** in the next message, with any other news |

By default, the sender runs every 60 seconds, waits 180 seconds before it reports a new problem, sends at most one normal message every 5 minutes, and repeats a lasting problem every 12 hours (a drive's health and its cable once a week). To change these, set `notifications.debounce_seconds`, `notifications.minimum_interval_seconds` and `notifications.repeat_seconds` in your settings file and apply the module again. Reminders and problems that became more urgent go into one message. The message's ntfy priority is 5 when it holds an urgent problem that is new or newly urgent, 3 for other news (fixed problems included), and 2 (no sound or vibration) when it holds only reminders, whose lines start with `Still`. A short problem that was never sent brings no **Fixed** message.

When sending fails (an HTTP error, a refused token, too many messages, a network error), the alert stays unsent. The sender tries again after a wait that doubles each time, from one minute up to one hour. A retry time more than an hour ahead can only come from a clock that was ahead and was put back. So the sender ignores it and sends the alert at the next check, instead of waiting until the clock reaches that time again. Only a message the server took counts as sent. A new address or token starts a fresh list of what was sent. Every alert arrives at least once. If the program stops after the ntfy server took a message but before it noted that, the same alert can come twice.

### Monitoring and permissions

The sender reads the dashboard's cleaned-up readings and uses a fixed list of alert titles. It never sends file paths, API keys, raw error text, SQL, the names of your files or any other title from the readings. Its own errors stay general. The short-lived HTTPS settings file only root can read, and the sender deletes it after each message. If the sender is killed, the file may stay in its private runtime folder until the next message or a restart.

The list of what was sent is private, on the system drive, under `/var/lib/nekoserver-notifications`. The latest sending status is under `/run/nekoserver-notifications`. So the sender works even when the apps drive is not connected. If its list of sent alerts (`state.json` there) is ever damaged (a power cut while it was written, say), it is moved aside as `state.json.damaged-<date>`. The service log names both files, and the alerts start fresh. A problem already sent may be sent once more. The service can only read the system, has its own private folders and cannot reach Docker. The root collector passes only a cleaned-up sending status to the dashboard, which runs without root. The dashboard shows when alerts are not set up, the timer is not running, the status is old or sending failed, and when the ntfy server last took a message. The browser's own notifications are a separate choice, as before.

Alerts need the server switched on, Linux and the service working, and a way out to the internet. A server that is completely down cannot report it. For that, set up outage warnings (HEARTBEAT.md), which a service elsewhere sends. With a lot of data, a backup snapshot can stop the apps for longer than the waiting time. If you don't want alerts during maintenance, change the backup times or the waiting time.

### Server check

```bash
# In the NekoServer folder (it reads your my-config.json). Add --manual to record the
# tests you witness yourself; a test recorded before is kept by later checks.
sudo python3 acceptance.py --profile full --save
```

The automatic checks look at the schedule, the protected settings file, the timer and whether the ntfy server took the test. A separate check you watch yourself needs a real message on the phone with the browser closed, a problem and its **Fixed** message, and alerts coming through after a network cut. A real restart, systemd, the ntfy server and the phone stay "not done yet" until you test them on the installed server.

Protocol references: [ntfy publishing and authentication](https://docs.ntfy.sh/publish/), [ntfy phone subscriptions](https://docs.ntfy.sh/subscribe/phone/), [curl transport options](https://curl.se/docs/manpage.html).
