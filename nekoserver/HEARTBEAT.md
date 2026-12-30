# Outage warnings: when the whole server goes quiet

A server that is switched off, or has lost its power or its internet, cannot tell you so itself. Its phone alerts ([NOTIFICATIONS.md](NOTIFICATIONS.md)) stop with it. Outage warnings cover that. Every five minutes the server "checks in" with a service outside your home: it sends a small message that says "I am here". When the check-ins stop, that service warns you by email or its phone app. Outage warnings are optional.

## Set it up

1. Run `sudo bash install.sh` in the NekoServer folder and switch on **Warn me if the server stops checking in** on the first page. (Did you answer no before? Run setup again and switch it on; or set `"wanted": true` under `"heartbeat"` in `my-config.json`.)
2. When setup reaches the step, it shows what to do:
   1. Open an account at a check-in service outside your home, such as Healthchecks.io (free).
   2. Add a check there, with the period and grace time setup shows (5 and 10 minutes unless you changed them). The service then warns you about a quarter of an hour after the last check-in.
   3. Tell the service how to reach you (email, or its phone app). NekoServer cannot do that for you.
   4. Copy the check's **Ping URL** (the address the server checks in at, such as `https://hc-ping.com/1a2b3c4d-…`; not the address of the web page you are looking at) and type it into setup. It is hidden while you type, like a password.
3. Setup sends one test check-in and says what the service answered. Look at the check on the service's website: it should show that check-in.

To do this another time, press Enter alone at the address, or press **Set up outage warnings later** in the setup window. Nothing else waits for it.

**Try it once.** Don't rely on a warning you never saw arrive. [Server check and maintenance](#server-check-and-maintenance) says how to stop only the check-ins for a quarter of an hour and watch the warning come.

**Going away, or switching the server off on purpose?** Pause the check on the service's website, and resume it afterwards. **Prepare to switch off** on the dashboard ([DASHBOARD.md](DASHBOARD.md#switch-your-server-off)) closes your apps first. It can't pause the check for you, and says so.

What it cannot tell you: a missing check-in means only that the service heard nothing from your server. The cause may be the server, the power, your router, your internet provider or the service itself. And a check-in only says that Linux runs and is online, not that every app and backup is well. The dashboard and the phone alerts watch those.

---

## For administrators

The rest of this page is the technical reference.

The product calls this **outage warnings**; the module, its settings and its services are called `heartbeat`. The `heartbeat` module installs a small Rust program on the system drive and a timer that starts it. Every five minutes by default, it sends a small HTTPS GET to your check's private success-ping URL. It runs without the data drives, Docker or the dashboard. A check-in proves only that this program runs and reaches that address. It does not prove that every app, drive and backup is well. The dashboard and the ntfy phone alerts check those.

The service that notices missing check-ins must run **outside your server**, on power and internet that do not fail with it. Healthchecks.io, or a compatible service hosted somewhere else, is one choice. NekoServer creates no account anywhere. A service on this server cannot report its own power loss. A second computer on the same power or internet may fail at the same time. Missing check-ins alone cannot tell a dead server from broken internet, DNS or TLS, or a switched-off timer.

### Setup

1. Create a simple periodic check at the outside service. Default: **period five minutes, grace ten minutes**. The warning comes about period plus grace after the last check-in the service accepted, as fast as the service delivers it. If you change `heartbeat.interval_seconds` (60..3600), change the period and the grace time to match (setup shows twice the period as the grace time).
2. Set up and test how the service warns you, and whom. This is separate from your NekoServer ntfy topic. Setup guesses nobody's address and sends no email or phone message.
3. Copy the check's **base success-ping HTTPS URL**. Do not paste a `/start` or `/fail` URL. Setup refuses an address with a query or fragment, a login inside it, a redirect, or plain HTTP. This release takes simple ASCII paths, including project-key and name paths. A service that wants a login in a query, special headers or a POST body needs another program.
4. Apply the module with someone at the terminal. The address stays hidden while you type it (in the terminal or the setup window). Setup saves it where only root can read it, outside the normal settings file.

```bash
python3 installer.py --module heartbeat --check
sudo bash install.sh --module heartbeat --apply
sudo systemctl start nekoserver-heartbeat.service
systemctl status nekoserver-heartbeat.timer
```

The `full` profile includes the `heartbeat` module, and an update adds the step to the profiles of an older `my-config.json` (a step you took out yourself stays out). With nobody at the terminal and no address, setup reports `needs_setup`. It never switches on a check-in that only pretends to work. If curl or the CA certificates are missing, install them the usual way first. The address is in `/etc/nekoserver-heartbeat/config.json`, which only root can read. To send the check-ins somewhere else, an administrator can edit this file and apply the module again. Keep the period and the warning settings at the service in step yourself.

The program is installed under `/usr/local/lib/nekoserver-heartbeat/v2.0.0-rc.17`, one folder per installed release. Once a setup run has finished, it deletes earlier folders that no service uses. The program trusts the system's CA certificates. It ignores a user's own curl settings and proxy, limits how long a connection and a request may take, and refuses redirects and answers other than 2xx. The secret address goes to curl in a short-lived settings file (mode 0600). It never appears in process arguments, on the dashboard, in the public status or in setup's normal logs. A check-in carries no logs, readings, host names or app data. The service still sees the address, the time and where the check-in came from. The timer's spacing limits retries. Missed check-ins are never saved up and sent later to hide a real gap.

The public status holds only the times of the last try and the last success, and whether it worked. A failure leaves the last success time as it was. A restart clears this status; the outside service has its own history. A successful HTTP answer proves only that the service took the request. It does not prove that the check exists or that a warning reaches your phone or email. Healthchecks answers HTTP 200 even for an unknown check UUID or a check-in it turned away for coming too often. Before you rely on it, see that the check-in appears in the right check. The server check records that separately, after you have seen it. The server settings backup includes the private settings file, so treat that backup as a secret.

### Server check and maintenance

Apply the current recovery and runtime modules and wait for one check-in. Then, in the NekoServer folder, run `sudo python3 acceptance.py --profile full --save` (it reads your `my-config.json`). It checks the program, its settings, the timer and the latest check-in by itself. `outage_delivery` is a check you watch yourself. Once you have done the steps below, note it with `sudo python3 acceptance.py --profile full --save --manual`. Later checks keep a test you noted before:

- See that the service received a check-in, and that its warning to you is switched on.
- Stop **only** the timer of the check-ins, with `sudo systemctl stop nekoserver-heartbeat.timer`.
- Wait longer than your period plus grace, and see the outside warning arrive. Don't stop the whole server or unplug a data drive for this test.
- Start it again with `sudo systemctl enable --now nekoserver-heartbeat.timer` and `sudo systemctl start nekoserver-heartbeat.service`. See the service mark the check as up again, and see the next check-in arrive on time.

Before you switch the server off on purpose, pause the check at the outside service, and remember to resume it. Stopping only the timer should bring the warning. A test fixture or the service's HTTP answer is not a warning that reached your phone. NekoServer's own tests talk only to local TLS fixtures, never to your service.

References: [Healthchecks monitoring and period/grace behavior](https://healthchecks.io/docs/), [Pinging API](https://healthchecks.io/docs/http_api/).
