# Subtitles

NekoServer finds subtitles for your films and shows by itself. It does this with **Bazarr**, which comes with
Sonarr and Radarr: on a server with **Also find and download new ones** switched on, Bazarr is set up, signed
in and connected to them, with no question asked. A server that upgrades to 2.0 gets it the same way, and your
settings and libraries are not changed.

## What it does

Bazarr reads the list of films and shows that Sonarr and Radarr keep. For each one it looks for subtitles in
your languages and saves each subtitle file next to its video, where Jellyfin finds it. It does this for the
films and shows you have now and for every new one that arrives.

Bazarr only finds subtitles for what Sonarr and Radarr keep. Folders of your own that you added in setup or on the
dashboard's **Media folders** page, and that are played where they are, are not in its list. On a server without Sonarr and Radarr there is no Bazarr, and on a server
without Jellyfin there is none either: NekoServer never adds Jellyfin, or Bazarr, to a server that does not
have Jellyfin.

Jellyfin downloads subtitles itself only when you added a subtitle plugin to it and chose languages for a
library. Setup switches that off for the films and shows libraries that Bazarr looks after. An upgrade leaves
it as it is until you next run setup yourself. Both can stay on: each looks only for a subtitle that is
missing, and takes the one the other saved.

## Which languages

Bazarr looks for subtitles in your server's language first, then in English:

- Your server's language is Linux's language setting.
- When that is English or not set, it is the language of your time zone's country. A server in Israel gets
  Hebrew and English.
- When neither gives another language, it is English alone.

Setup says the languages it chose, and saves them in your settings file, under `"subtitles"`:

```json
"subtitles": {
  "languages": ["he", "en"]
}
```

## Changing the languages

Change the list in your settings file and run setup again (`sudo bash install.sh`). Use two-letter language
codes, the first one first, one to five of them: `"he"` Hebrew, `"en"` English, `"ar"` Arabic, `"ru"` Russian,
`"fr"` French, `"es"` Spanish, `"de"` German. Setup lists every code it knows when one is wrong. It then gives
Bazarr the new list, and keeps any language profiles you made in Bazarr yourself.

You can also change the languages in Bazarr itself (open **Bazarr** from **Apps** on the dashboard, then
**Settings**, **Languages**). Setup leaves the changes you make there as they are, until you change the list in
your settings file.

## More sources, with an account

Bazarr starts with four sources that need no account: **Wizdom** (Hebrew), the subtitles already inside the
video file, **Subvault** (English, shows) and **YIFY** (films, many languages).

More sources find more subtitles. They need a free account of your own, which NekoServer does not make for you:

1. Make an account on the source's website. Good ones for Hebrew: **Ktuvit** (ktuvit.me). For many languages:
   **OpenSubtitles.com** (20 subtitles a day with a free account), **SubDL** or **Subsource** (a free API key).
2. On the server, open **Bazarr** from **Apps** on the dashboard and sign in. To see its login, run
   `account-setup.py show bazarr` as [Seeing an app's password](GUIDED-SETUP.md#seeing-an-apps-password) says.
3. In Bazarr, open **Settings**, **Providers**, add the source, type your account's details, and press
   **Save**.

Use only providers and content you are authorized to access.

## "No subtitle found yet"

That is normal, and never an error: NekoServer does not count it as a problem anywhere, not in setup, not on
the dashboard and not in the monthly check. Not every film or episode has subtitles in every language yet,
and the sources add more over time. Bazarr keeps looking by itself, every few hours, and a subtitle appears in
Jellyfin after one is found. A film or episode that has none in your language stays without one until a
source has it.

When a source has too many requests or does not answer, Bazarr pauses it for a while (from 20 minutes to
12 hours, depending on the problem) and goes on with the others.

## When Bazarr can't reach Sonarr or Radarr

The monthly check looks whether Bazarr reaches Sonarr and Radarr. To have NekoServer look every hour, switch the app
health checks on: set `"enabled": true` under `"monitoring"` in your settings file and run setup again (they are off
unless you do). When a check finds that Bazarr can't reach one of them, the dashboard shows
the alert **Bazarr can't reach Sonarr** (or Radarr, or both): new subtitles aren't found until it can. On the
**Apps** page, right-click the app it names (on a phone, tap ⋯) and choose **Restart app**. If it keeps happening, run setup again
(`sudo bash install.sh`).

## Hebrew depends on one source

Without an account, Hebrew subtitles come from Wizdom alone. When Wizdom is down, no new Hebrew subtitle is
found until it is back; the subtitles you have stay. A free Ktuvit
account (above) gives Bazarr a second source for Hebrew.

## Bazarr's page

Bazarr is a management app, like Sonarr and Radarr: its page opens only on the server itself
(`http://127.0.0.1:6767`), never from the home network or from Tailscale. Setup makes its login, as for Sonarr.

When setup connects Bazarr for the first time, it also tells Bazarr to answer only under those names, `127.0.0.1` and
`localhost`. If you open Bazarr under a name of your own, add that name in Bazarr first: **Settings**, **General**,
**Allowed hosts**. Later setup runs leave that list as it is.

## Backups and updates

Bazarr's settings and its list of what it found are in NekoServer's nightly app backup and the monthly
snapshot, like every other app's ([APP-BACKUPS.md](APP-BACKUPS.md)). Bazarr's own weekly backup is switched off
for that reason. The weekly app updates and the monthly check update and check Bazarr like the other apps
([MONTHLY-MAINTENANCE.md](MONTHLY-MAINTENANCE.md)).

## Leaving Bazarr out

There is no switch for this on any page: the subtitles come with Sonarr and Radarr. To leave Bazarr out
anyway, put `"wanted": false` under `"subtitles"` in your settings file and run setup again. Bazarr is then
stopped; its settings stay, and taking the line out brings it back.
