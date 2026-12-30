# Nextcloud: your own cloud drive

Nextcloud is a private cloud drive, like Google Drive or Dropbox, that runs on your own server. Your documents are saved on your own drive, and you reach them from a browser, your phone and your computers. Setup installs it when **Personal files - Nextcloud** is switched on on its first page. It is on unless you switch it off.

- **Open it.** At home: `https://192.168.1.20:8447`, with your server's own home address (the end of setup shows it). Anywhere, with Tailscale on: `https://yourserver.tailXXXX.ts.net:8447`. On the server itself: `http://127.0.0.1:8088`.
- **Your login.** Setup made the administrator account and saved its name and password. To see them (with a QR code for your phone): `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/account-setup.py show nextcloud`. Make an account for each person in the family in Nextcloud itself (your picture at the top right, then *Accounts*).
- **On your phone and computer.** Install the **Nextcloud** app, type the address above and sign in. It can keep a folder on your computer the same as on the server.
- **Sharing a file by link.** A share link (*Share*, then *Share link*) opens only where your server can be reached: at home, or with Tailscale on. NekoServer opens nothing to the internet. So a link sent to someone outside your home opens nothing for them, though Nextcloud makes it without a warning. To send a file to someone outside, attach it to an email or a message instead. Someone you trust can use Tailscale too. Share the server with them as for a friend's films (README.md, "A friend should see your films"). They then open the link with Tailscale on.
- **Where the files are.** In `cloud/files` on the drive you chose for Nextcloud (the media drive unless you chose another). Add, change and delete files only through Nextcloud (the website or its apps). Never do it in that folder directly or through the shared folders: Nextcloud would not notice.
- **When the drive with the files is lost.** The dashboard's page [A broken or missing drive](DASHBOARD.md#a-broken-or-missing-drive) brings them back onto a new drive. Until then Nextcloud stays closed, so the computers that sync with it do not take the empty server for deleted files.
- **Backups.** Your Nextcloud files are copied to the **USB backup drive** every week. Backup cards and Family Nest, if you switched them on, hold a copy too. Without any of these, your files have no backup. The weekly USB copy only adds files: it never overwrites or deletes one it copied before. Nextcloud's own settings and database are in the monthly snapshot on the media drive.
- **Getting files back.** `sudo bash install.sh --recover`, then **Restore something from a backup** and **Nextcloud files** ([RECOVERY.md](RECOVERY.md)).
- **After a restore, your computers keep their files.** When your server comes back with older files or none, setup tells the computers that sync with Nextcloud. They upload what the server lost and keep both copies of a file that differs. To be extra careful, pause the sync on each computer before you run setup. Setup can't protect files a computer shows but never downloaded, or files in the app on a phone. What to do about those: [RECOVERY.md](RECOVERY.md#computers-and-phones-that-sync-with-nextcloud).
- **Changed the administrator's password in Nextcloud?** Tell setup too ("Changing that password", below). Until you do, later runs of setup stop at the Nextcloud account check.
- **Don't want it?** "Switching Nextcloud off", below: nothing is deleted.

---

## For administrators

The rest of this page is the technical reference.

Nextcloud is in the full profile, and it has its own cloud profile. It needs no VM. It runs as a Compose project of four containers: Apache with Nextcloud, PostgreSQL 17, Redis 7 and Nextcloud's own cron worker. It uses Nextcloud's own Docker image, not the All-in-One controller, so it stays clear who owns the files and the NekoServer gateway.

- Apps drive: appdata/nextcloud/html (the program, its settings and added apps), appdata/nextcloud/postgres and compose/nextcloud.
- The drive you chose for Nextcloud in setup (the media drive by default, STORAGE.md "Where each app keeps your files"): cloud/files, which Nextcloud uses as its data folder. Don't change this folder through Samba, and don't edit its files directly.
- On the server itself: http://127.0.0.1:8088. Only the app has a port on the server, and it answers on the server only.
- The first install finds a stable Nextcloud release and saves its major Apache tag, such as nextcloud:35-apache. The weekly app updates stay within that major version. They never skip a major release.
- **Your login.** Setup creates the Nextcloud administrator for you (the name you chose, or one it made up), and saves the name and password in the list of app passwords. To see it on the screen (with a QR code for your phone): `sudo python3 /srv/nekoserver/installer/releases/v2.0.0-rc.17/account-setup.py show nextcloud` (see ACCOUNT-SETUP.md). Setup never prints the password or puts it on the dashboard. Set up account recovery, email and two-factor sign-in (MFA) in Nextcloud if you like.
- **Two-factor sign-in (MFA) is fine.** Setup checks the administrator in Nextcloud's own user list (`occ user:info`: the account exists, is switched on and is an administrator), then tries the saved password. Once two-factor sign-in is on for that account (or required for everyone), Nextcloud refuses any plain password from a program like NekoServer. So setup can't try the password any more. It then says that two-factor sign-in is on, and counts the account as checked, and the steps after it (hardware video, say) don't wait. If you want the password tried again, create an *app password* in Nextcloud (Settings, Security, *Create new app password*) and save it with `sudo python3 account-setup.py --apply --config my-config.json` (type `c` when it asks). Your own password stays your sign-in for the website and the apps.
- **Changing that password** in Nextcloud is fine, but tell setup too, or every later `sudo bash install.sh` stops at the Nextcloud account check. In the NekoServer folder (where `install.sh` is), run `sudo python3 account-setup.py --apply --config my-config.json`. It finds that the saved login no longer works. Run it once more, and it now asks about Nextcloud. Type `c`, press Enter, and enter the new password. (With account setup switched off, `accounts.enabled: false`, the administrator is `nextcloud.admin_user`, default `admin`, and its first password is in `compose/nextcloud/.env` on the apps drive, which only root can read.)
- Nextcloud and its cron worker use the same program and data folders. PostgreSQL and Redis have no ports outside Docker. Nextcloud owns new files in cloud/files as www-data, UID and GID 33. Setup refuses a folder that already has files in it, instead of quietly taking it over or changing the rights of everything in it.

Apply with the already confirmed configuration:

```bash
sudo bash install.sh --profile cloud --apply --config /absolute/path/to/confirmed-config.json
```

The home gateway adds Nextcloud at https://YOUR-LAN-IP:8447. Tailscale Serve, if you chose it, uses the server's private Tailscale name on the same port. Before it opens Nextcloud, the gateway checks that setup's saved login works, all four containers, the drive folders it expects, that the port answers on the server only, and that Nextcloud is installed and up to date. Each gateway only adds its address to the trusted hosts, with Nextcloud's own occ. Links follow the address each device used, so the home and the Tailscale addresses both work. Background tasks (emails) use the first gateway's address (`overwrite.cli.url`), as long as it is still one of the trusted hosts. Trusting the certificate on each device, and real phone, computer and sharing rights, still need checks you watch yourself.

**Removing Nextcloud** (press **Remove** on its card on the dashboard's **Add apps** page, or run `sudo bash install.sh` and switch *Personal files* off on its first page; in the settings it is `"enabled": false` under `"nextcloud"`) stops its four containers and takes them away. **What stays:** your files (in `cloud/files` on their drive; setup's log names the folder), its database, and the copies already on the USB drive, which the recovery menu can still bring back (**Nextcloud files**). **What stops:** the weekly USB copy no longer copies Nextcloud's files or its database, and the same run takes away its home and Tailscale addresses. Adding it again (**Add** on the same card, or the switch in setup) starts it as it was. Phones and computers with the Nextcloud app keep trying to sync until you remove the account in that app.

Nextcloud trusts the gateways' hop through Docker for the whole of Docker's own range (`172.16.0.0/12`), not one address. So it keeps making https links, and signing in keeps working, after Docker makes its network again with another number. Docker's other range, `192.168.0.0/16`, which most home networks use, is not trusted as a whole. Nextcloud answers only on the server itself (`127.0.0.1:8088`), so no other device can talk to it directly.

The dashboard lists Nextcloud. The server check looks at its containers and status by itself, and asks you to test adding, downloading and sharing a file from a device.

**What is backed up, and how it is tested:**

- **Monthly snapshot (on the media drive):** Nextcloud's program folder, its database and its Compose settings (the passwords in `.env` and `config.php` encrypted with the backup key; see MONTHLY-MAINTENANCE.md). **Not your files**: `cloud/files` is not in the monthly snapshot.
- **Weekly USB copy:** your files (each user's own `files` folder), add-only, with checksums (STORAGE.md). Previews, trash, versions and group folders are not copied. It first makes a copy of Nextcloud's database, saved on the media drive and on the USB drive (RECOVERY.md, "Nextcloud's database").
- **The monthly restore test** starts the restored database on its own and checks that Nextcloud's file table can be read from it. It does not start the whole restored Nextcloud with your files. The health check of the running Nextcloud (a throwaway file written, read and deleted) happens only after an update, on the live server. So try bringing files back for real (`sudo bash install.sh --recover` → Nextcloud files) before you rely on it.

**Server-side encryption** (Nextcloud's *Encryption* app) is not covered. The weekly USB copy takes the encrypted files, but not the keys Nextcloud needs to read them (its `files_encryption` folders). After losing the server, nobody could read them. When it is on, the weekly USB copy says so and shows as **Incomplete**, and the recovery menu warns you instead of suggesting an upload. Leave it off (the default), or keep your own backup of the whole Nextcloud data folder and its keys.

References: https://github.com/nextcloud/docker ; https://docs.nextcloud.com/server/stable/admin_manual/maintenance/backup.html ; https://docs.nextcloud.com/server/stable/admin_manual/maintenance/upgrade.html
