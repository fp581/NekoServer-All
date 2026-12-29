# The AI assistant: Ask Neko (optional)

Ask Neko is an assistant on the dashboard. On its **Ask Neko** page you can ask what a reading means, why a backup failed or what to do about an alert. It reads the logs of the problem (with known passwords and keys taken out first), and can suggest a fix from a short list that runs only when you press **Run this fix**. The language model runs on the server itself (Ollama), so your questions are not sent to an outside service. Like any language model, it can be wrong: check what it says against the page.

It is **optional and off unless you choose it**, with the switch **Add a local AI assistant** on setup's first page. Everything else in NekoServer works the same without it.

## Choosing it in setup

Setup first checks whether the server can have it, before anything is downloaded:

- **The processor:** 64-bit Intel or AMD with SSE4.2 (every one made since about 2010), or 64-bit ARM.
- **The memory that is free with your apps running.** Setup saves some memory for your other apps to grow into: at least 2 GB, or 20 % of the memory when that is more. Only the rest is offered to the assistant.
- **The apps drive:** room for Ollama (about 5 GB) and the model, with 10 GB to spare.
- **Port 11434:** if a program of your own already uses it (an Ollama you installed yourself), NekoServer installs nothing beside it, and says so.

These checks need no extra program. They read the kernel's own files (`/proc/meminfo`, `/proc/cpuinfo`) and use Python's own library.

When the server can have it, setup shows a choice:

```text
=== Optional: AI assistant ("Ask Neko" in the dashboard) ===
This server has 16 GB of memory: 9.5 GB free with your apps running, and keeps 3.2 GB for the apps to grow into, which leaves 6.3 GB for the assistant.
  0) No assistant
  1) qwen3.5:2b-q4_K_M: short, simple answers, the quickest, but the weakest.
     The download is 1.9 GB. While it answers, it uses up to 3 GB of your 16 GB of memory
     and up to 4 of your 8 processor cores, so converting a film in Jellyfin or adding new photos
     in Immich is slower then. 5 minutes after the last question, its memory is free again.
  2) qwen3.5:4b (recommended): good everyday answers.
     The download is 3.3 GB. While it answers, it uses up to 5 GB of your 16 GB of memory
     and up to 4 of your 8 processor cores, so converting a film in Jellyfin or adding new photos
     in Immich is slower then. 5 minutes after the last question, its memory is free again.
  Not possible here: qwen3.5:9b. It needs about 9 GB, and this server has 9.5 GB free with your apps running, and keeps 3.2 GB for the apps to grow into, which leaves 6.3 GB for the assistant.
Which AI assistant do you want?
Type its number, then press Enter. Enter alone chooses qwen3.5:4b.
```

| Model | Download | Memory while it answers (its limit) | Answers |
|---|---|---|---|
| `qwen3.5:2b-q4_K_M` | 1.9 GB | 3 GB | short and simple, the quickest, but the weakest |
| `qwen3.5:4b` | 3.3 GB | 5 GB | good everyday answers |
| `qwen3.5:9b` | 6.6 GB | 9 GB | the best answers here, the slowest |

The memory is what each model used while it answered (2.2, 3.7 and 6.7 GB, measured for 0.49.0 with an 8192-token context), with 20 % to spare. It is also that model's hard memory limit. The small one is the 4-bit build of Qwen3.5 2B. The plain `qwen3.5:2b` is an 8-bit build that needs almost as much memory as the 4b.

Answer speed depends on the processor, so these numbers are rough. On the test machine's 4 cores the 4b wrote about 7 words a second; on a 16-core computer the 2b wrote about 30, the 4b 16 and the 9b 9. The first words of the first question take a few seconds more while the model is loaded.

The biggest model that fits is marked recommended. With **Add a local AI assistant** switched on on the first page, Enter takes that one. Otherwise Enter means no assistant. **Ctrl+D** leaves the question for the next setup run. When nobody is at the terminal (during an upgrade, say), setup asks nothing and installs nothing.

Setup saves your choice as `"wanted"` and `"model"` under `"assistant"` in `my-config.json`. When you run setup again, it keeps your choice and checks again that it still fits. If your other apps have grown and it does not fit any more, setup stops the assistant and says why. Its model stays on the apps drive.

The graphics card is not used: the model runs on the processor only.

## The model is downloaded, never part of NekoServer

Setup downloads the model from the Ollama library (<https://ollama.com/library>) after you chose it, so setup needs the internet then. The download is the size in the table above. The model is saved on the apps drive in `/srv/nekoserver/appdata/assistant/models`. Setup notes which build it downloaded (its ID) in `/srv/nekoserver/reports/assistant.json`.

NekoServer itself contains no model. The copy of NekoServer that setup saves on the apps drive, the nightly app backup and the monthly snapshot leave the models folder out. A test fails if a model file gets into NekoServer's repository.

If the download is cut off (no network, a restart), Ask Neko says the model is not downloaded yet. Run `sudo bash install.sh` again, and it starts the download again. While a download runs, Ask Neko says so instead.

## It never gets in the way

- **Its own project, on the server only.** Ollama runs as a Docker project of its own (`neko-assistant`), on `127.0.0.1:11434` only. Nothing on your home network or Tailscale can reach it. Only the dashboard's own server asks it questions.
- **Hard limits.** The model's memory limit is the figure in the table, with no swap. A model that needs more is stopped. It may use at most half the processor cores, at the lowest processor priority, and it is the first thing Linux stops if memory ever runs out. It answers with as many threads as its share of the cores, and it has the lowest disk priority: downloading or loading a model waits for the apps and the system, which works where Linux enforces disk priorities (the BFQ disk scheduler, or io.cost switched on). One question and one model at a time; the model leaves memory five minutes after the last question.
- **It does not fail setup.** If its download is cut off or it does not start, setup says why, lists it under the optional steps to finish later, and every other step runs as usual. A server that cannot have it is told so under **Not used on this server**.
- **Nothing else needs it.** No other setup step, service or timer needs it. The backups, the monthly check and the recovery menu do not call it. An upgrade of NekoServer does not go back to the previous release because of it.
- **When it is broken.** When it is stopped, its model is missing, it runs out of memory, or it is too slow or answers nonsense, Ask Neko says "Neko is not available right now" with the reason. The rest of the dashboard works as always.

## Ask Neko

The **Ask Neko** page is right under **Home** in the menu, and only on a server with the assistant. Each alert on the **Alerts** page has an **Ask Neko about this** button, which opens the page with the question filled in.

- **The PIN.** Asking uses the server's processor, so it needs the dashboard PIN on every device, the server itself too, as restarting an app does. So setup sets the assistant up only once you chose a PIN. If you chose none at the dashboard step, setup asks for one before it downloads anything. Without a PIN, it leaves the assistant for later. If the PIN is removed later, the page says "Ask Neko needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server."
- **What Neko reads.** Your question, a short summary of the dashboard's readings (the alerts, the most urgent first and with what to do about each, the backups with when each last worked and runs next, the drives, how busy the server and each app is), the guides' steps for what is asked most (a deleted photo or file, a login for someone in the family, updating, a film on a TV), and for an alert its own text and the last 40 lines of its service's log. Before the model sees any of it, the server takes out what it recognises as passwords, keys, tokens, cookies, Tailscale keys and email addresses, and the secrets NekoServer saves: the app logins, the dashboard PIN, the shared folders' password, the download VPN's login, the keys it saves for the apps, a Family Nest's pairing and the alert addresses.
- **Nothing is saved.** The chat lives in the open page only. Reloading or closing the page clears it. Nothing is stored on the server. Each question goes with the one before it and Neko's answer to it, so you can ask a follow-up ("And how do I do that?").
- **On the phone** it works through the dashboard's own Tailscale address.

### Fixes Neko may suggest

Neko can name one fix from this list, and nothing else:

| Fix | What it does |
|---|---|
| Restart an app | Its containers stop and start again, as **Restart app** on the Apps page does |
| Check for updates | The daily check for new app versions, now; it changes nothing |
| Update an app now | Installs a version that is waiting, as **Update now** does: a snapshot first, the update, a check, and the update is undone if the check fails |
| Run a backup now | The nightly app backup, the server settings backup, the Immich database backup or the weekly USB copy, as its timer would |

The server checks every suggestion against this list and against what is installed here. The page then shows exactly what will happen, with any warning (the nightly app backup pauses the apps for a few minutes). The fix runs only when you press **Run this fix** and type the PIN. A backup is refused while setup, an upgrade or another backup is running, or while a task waits after it stopped half way. Anything outside the list is refused and noted in the control service's log (`journalctl -u nekoserver-control`). Neko cannot run a command of its own.

### When it looks like a bug in NekoServer

Neko then writes a **bug report** for you: the NekoServer version, your question, what the server showed (with the secrets taken out), and what it thinks went wrong, with a fix in words. Read it before you share it, then press **Copy report** and paste it where you report the problem. NekoServer does not send it anywhere.

Whoever helps you may need to know more. **Open the Help page** under the bug report leads to **Make a report**: a plain text report about the whole server, without passwords, addresses or names ([DASHBOARD.md](DASHBOARD.md#a-report-for-a-helper)).

## Changing your mind

- **Switch it off:** set `"wanted": false` under `"assistant"` in `my-config.json` and run `sudo bash install.sh`. The assistant stops, and Ask Neko leaves the menu. Its model stays on the apps drive.
- **Another model:** set `"model"` under `"assistant"` to one from the table, or to another from <https://ollama.com/library> (for example `"gemma4:12b"`), and run setup again. Setup checks a model from the table against the memory it needs. Another model gets all the memory left for a model (at least 1 GB), so pick one that fits.
- **Remove it completely:** switch it off as above, then delete `/srv/nekoserver/appdata/assistant` and `/srv/nekoserver/compose/assistant`. `sudo bash uninstall.sh` removes it with the rest of NekoServer.

Here `/srv/nekoserver` is the apps drive's folder (`data_mount` in the settings).

## Known limits

- The model runs on the processor only. It does not use a graphics card.
- On a busy server (a monthly check, a film being converted) answers are slower. The other apps come first, on purpose.
- Ollama follows its maker's releases (`ollama/ollama:latest`). It is updated on the weekly update nights, after the settle days. Its model must still answer a short question after the update, or the previous version (image) is put back. It has no snapshot, because the update does not touch the models, and no **Update now** button (MONTHLY-MAINTENANCE.md, "Parts beside the apps").
