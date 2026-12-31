# Encrypted backups: what was tried before building (step 1)

Tried on 31 December 2026 on GitHub's runners (Ubuntu 24.04, with throwaway data and passwords), for the design "Encrypted backups (NekoServer 2.2)". The runs are [52877653813](https://github.com/fp581/NekoServer-All/actions/runs/52877653813) (time, memory, locks, cut-offs), [52879674682](https://github.com/fp581/NekoServer-All/actions/runs/52879674682) (the laptop's experiments, old versions, Mac, Windows), [52880201793](https://github.com/fp581/NekoServer-All/actions/runs/52880201793) (passwords, the guide on five Linuxes) and [52880229966](https://github.com/fp581/NekoServer-All/actions/runs/52880229966) (a repaired cut-off). The first two were stopped by hand once their useful jobs had ended; the job "What was tried on the laptop, again" of the first and "commands" and the guide jobs of the second waited for a typed answer because of a mistake in the test script, and were run again in the third. The scripts are in this branch's history (commit `746b7020`, `.github/ground/`) and were taken out again.

**Result: the ground holds.** No point fails in a way that changes the design's structure. Five things must be done differently in detail; they are listed first.

## What to change in the details

1. **The guide's step 3 and step 5 need `sudo` and full paths** (5.1). On an ext4 drive restic's folders are open to root only, so `cd /mnt/backup/nekoserver-encrypted` and `cp -r …/spare-keys/files/* .` fail for an ordinary user. What worked everywhere: `sudo restic -r /mnt/backup/nekoserver-encrypted/files --no-lock snapshots`, and `sudo cp -r /mnt/backup/nekoserver-encrypted/spare-keys/files/. .` (step 12 writes the guide).
2. **Older versions say other words for a damaged key file** (5.1, step 5). restic 0.14 and 0.16 say `Unmarshal: invalid character`, not `invalid data returned`. The guide should send the reader to step 5 for any message but a clear answer.
3. **A new password goes to restic through a pipe, not a file** (3.5: "the new password through a root-only file under `/run`"). restic cuts the spaces off both ends of a password file's text, but not of what is typed at a terminal. A password with a space at its end, set through a file, would not open the backups when typed. Through a pipe every character stays, and the password is never in a file.
4. **restic writes the account's and the server's name into each key file, readable to whoever holds the drive** (4: "Labels are neutral"). So every lock must be made with a neutral name, and the lock that `restic init` makes must be replaced by such a one.
5. **After a first copy was cut off, `restic unlock` and `restic repair index` come before the next run** (3.9). Without them restic finds again only what it had noted in its index, which it writes every ten minutes or so. The rest is written a second time, and the first copy of it stays on the drive as unused room, for good in `photos` and `files`, which are never pruned (step 7 builds this).

## Section 5.1, the guide

| The design's sentence | What was run | What came out | |
| --- | --- | --- | --- |
| "**Not yet tried:** the whole block above on a fresh computer with a real drive" | The block, line by line, by an ordinary user with `sudo`, in fresh containers of Debian 12 and 13, Ubuntu 24.04, Fedora 45 and Arch, each with its own restic package. The drive was a disk image with a partition and ext4, connected as a block device and mounted read-only. The password was given to restic's question, once at a real terminal | Installing, mounting, listing with the password and with the sheet's key, restoring photos and one folder, unmounting: all worked, and every restored file was identical. `cd` as written failed (detail 1) | **Holds, with changed words.** A real drive on a real computer, the desktop that opens the drive by itself, and "Try Ubuntu" from a USB stick: **needs a real machine** |
| "restic 0.14 (Debian 12) and 0.16 (Ubuntu 24.04) reading a repository made by 0.20" | The distributions' own 0.14.0, 0.16.4, 0.18.0, 0.19.1 and 0.20.0, and restic's releases 0.14.0, 0.15.2, 0.16.4, 0.16.5, 0.17.3, 0.18.0, 0.18.1 and 0.19.1 | Each opened it with the password (accents, quotes, spaces) and the sheet's key, restored identical files; the releases also passed `check --read-data` | **Holds** |
| Step 5: "The drive holds a second copy. Make a folder that uses it" | The same drive with one damaged key file in each repository, on the same five Linuxes | Every password was refused; after step 5 (with `sudo cp`) both opened it and the photos came back identical | **Holds, with changed words** |
| "A USB drive formatted as **exFAT** opens on both" (Mac, Windows) | An exFAT disk image on GitHub's macOS and Windows machines, with restic from Homebrew and from its release page | Opened with the password and the sheet's key; restored files identical | **Holds.** A real USB drive: **needs a real machine** (the design's check by hand) |
| 5.2: "searches the raw drive image for known plain texts … It must find none" | Two lines of documents, a table's name, a file's name and a folder's name, looked for in the raw ext4 and exFAT images | None found | **Holds** (with small made-up files; the real backups come with step 5) |

## Section 3.1, restic and what was tried on the laptop

| The design's sentence | What was run | What came out | |
| --- | --- | --- | --- |
| Experiment 1: three keys, three passwords | The same with 0.20.0 | Each opens; another word is refused (code 12) | **Holds** |
| Experiment 2: "One damaged key file locks out every password" | Each of three key files damaged in turn, and each password tried; also an empty and a missing file | restic tries the files one after another and stops at the damaged one, so a password whose file came earlier still opened. In six of the nine tries the password was refused; with one of the three files damaged, all three passwords were. A missing file harms only its own password. The good copy put back repaired all | **Holds, and is milder:** a damaged file *can* lock out every password. The conclusion (spare copies, nothing damaged left in `keys/`) stays |
| Experiment 3: `config` or the key files missing | The same, and a damaged `config` | Code 10, "repository does not exist"; no key files: "wrong password or no key found"; damaged `config`: "config or key … is damaged", but only for a right password | **Holds** |
| Experiment 4: names are the SHA-256 of the content | Compared for all | Equal | **Holds** |
| Experiment 5: a key added in a copy with only `config` and `keys` | The same | The new key file opened the real repository | **Holds** |
| Experiment 6: removal, and an old key file copied back | The same | Refused after the removal, opens again with the file back | **Holds** |
| Experiment 7: a damaged data file, `repair packs`, `backup --force` | The same | Found, repaired, and the older backup came back identical | **Holds** |
| Experiment 8: a command that fails leaves no backup | The same, and 60 commands that work, with 0.20.0 | No backup; none of the 60 hung | **Holds.** That 0.19.0 fixed the hang is from restic's change log; the hang itself was not made to happen with an older version |
| "at most 60 MB of memory and about half a second, measured on the machine that adds the key" | The settings restic chose, read from the key files | N=32768, r=8, p between 4 and 9 at 0.65 to 0.72 s for one opening of the whole program, 63 MB for the program | **Holds** |
| "A slow server will choose a lower p" | A whole processor, and 50, 25, 10 and 5 % of one (**imitated** with a limit on processor time) | p = 9, 4, 2, then N=16384 p=1, then N=8192 p=1. With the processor busy with other work: p = 2 or 3 | **Holds, but not only p falls:** below a quarter of a fast processor, N falls too, so a check of `p` alone is not enough. A busy moment lowers it as well. A real old Atom or Celeron: **needs a real machine** |

## Sections 3.2 to 3.9

| The design's sentence | What was run | What came out | |
| --- | --- | --- | --- |
| 3.2: "`restic copy` from the media drive, so a block that fails its check on the media drive is never copied" | A copy out of a repository with one damaged block, then after its repair | The copy stopped with an error, and the other repository had no backup from it and passed its check. After the repair everything was copied | **Holds.** One damaged block stops the whole copy, so the weekly copy must say so and the repair must come first |
| 3.2: `init --from-repo … --copy-chunker-params` | The same files backed up straight into the copy | No new data blocks | **Holds** |
| 3.3: the recovery key "capitals and dashes included, *is* the restic password" | Everywhere above | It opened every repository | **Holds** |
| 3.5: "restic tries the locks one after another, about half a second each" | A wrong password against 2 to 8 locks | 0.67 s with 2, then about 0.48 s for each more; 3.5 s with 8 | **Holds** |
| 3.7: "`--no-cache` … so no copy of the list of names lands elsewhere" | The home folder looked at after a run | Nothing in it | **Holds** |
| 3.7: "on a nearly full drive it runs with `--max-repack-size 0`" | A 400 MB drive filled up to its last 60 KB | `forget` worked, plain `prune` failed for lack of room, `prune --max-repack-size 0` worked, and the check passed | **Holds** |
| 3.7, Speed: "Processors without built-in AES support … are the worry" | 4 GB of files like photos (random bytes), with 2 GB of memory. AES and the other special instructions switched off inside restic, and the processor limited (**both imitated**) | First copy: 99 MB/s with everything, 66 MB/s without AES, 29 MB/s with one core and no AES, 18 MB/s with half a core and no AES. The next night: 1 to 2 seconds. Reading everything back: 219, 100, 58 and 36 MB/s | **Holds:** 400 GB would take about 1 to 6 hours at these speeds. That is worked out, not measured, and the runner's disk is not a USB drive. No number may be shown before a real slow computer was timed: **needs a real machine** |
| 3.7, Speed: "memory use grows with the number of files" | 500,000 files of 1.2 KB, with 8, 2 and 1 GB of memory allowed (**imitated** with a limit, no swap) | At most 0.25 GB for the first backup, 0.17 GB for the next, 0.26 GB for the copy, 0.17 GB for the check and for prune, 0.35 GB for a restore. The limit made no difference | **Holds, and is no worry.** 400 GB of photos has fewer blocks than these 500,000 files, so its index is no bigger. The real 400 GB were not tried |
| 3.9: "restic keeps the files already written, and the next night continues from them" | A slowed first copy of 6 GB, killed after 2 and after 13 minutes, then run again | After 2 minutes (0.7 GB written) nothing was found again. After 13 minutes (4.6 GB written) 3.7 GB were. With `unlock` and `repair index` first, all of it was, also after 2 minutes, and the check passed | **Holds with detail 5** |

## What could not be tried here

- A real slow processor, a real USB drive (its speed, being pulled out, a real power cut), and a real server with 8 GB of memory.
- 400 GB of photos.
- "Try Ubuntu" from a USB stick, and a desktop that opens the drive by itself.
- The statements of 3.4 about the login check (PAM on each Linux, a fingerprint reader, `systemd-homed`). The design does not mark them as untested; they belong to step 3 and should be tried before it is written.
- The nightly pause of the apps compared with 2.1: there is nothing to time before step 6.
