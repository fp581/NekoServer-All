# Backup cards

Backup cards are SD cards and USB sticks that hold a copy of your photos, videos and
documents. You store them away from the server: at work, with family, in a drawer away
from home. If a fire, a flood or a burglary takes the server and its drives, the cards
are still there. They are an extra copy, on top of the backups on the media drive and the
USB backup drive.

What goes on the cards: **Immich's original photos and videos** and **each person's
Nextcloud files**. Nothing else. Immich's albums, faces and accounts are not on them (they
are in its database), and neither are films, shows, music or app settings.

**The copies on the cards are not encrypted.** Anyone who has a card can read it. Store
the cards somewhere safe.

## Switch them on

On the dashboard, open **Add apps**, find **Backup cards** and press **Add**. Or run setup again
(`sudo bash install.sh`) and switch on **Backup cards** on its first page, under **Storage** (in
the setup window, first open **More options**). Until you do, no card is written.

## Choose a card

1. Take an **empty** SD card or USB stick, formatted **ext4** or **exFAT** (Windows and
   macOS can read exFAT too). NekoServer never formats a card and never erases one. If
   the card is not empty, format it on a computer first (that erases it).
2. Plug it into the server. On the desktop it opens as a folder by itself. Without a
   desktop, open it yourself, for example `sudo mkdir -p /mnt/card && sudo mount /dev/sdb1 /mnt/card`
   (`lsblk -f` shows its name).
3. On the dashboard, open **Backup cards** (it asks for your PIN, on the server too) and
   press **Look for cards**. The page lists each card or stick that is plugged in and says what it is:
   - *Empty. It can become backup card N.* Press **Use as backup card N**, tick the box
     that says you understand the files on the cards are not encrypted, and press **Use as backup card N** again.
     NekoServer adds a `NekoBackup` folder to the card, with a README and its own restore
     tool. Write the number on the card.
   - *This is backup card N.* Your server uses it already.
   - Otherwise the page says why it can't be a backup card. It may belong to other backup
     cards (your server's own cards from before it was set up again count too: see below).
     It may already hold files, or be full. Its filesystem may be something other than ext4
     or exFAT. Or it is a drive built into the server, the system drive (the drive Linux runs
     from) or one of NekoServer's own drives.

The cards are numbered: card 1, card 2 and so on. Together they are **your backup cards**.

## How the cards are filled

Every night, an hour after the other nightly backups (06:15 with the usual times),
NekoServer copies what is new or changed onto the card that is plugged in. A file that is
already on a card is not copied again. Each file is copied whole, read back and checked
against its checksum before it counts. Nothing on a card is ever overwritten or deleted.

If none of your backup cards is plugged in, nothing is written that night. The dashboard
shows how many files are waiting for a card. **Write to the card now** (on the Backups page
and the Backup cards page) starts the copy at once. Leave the card in until the Backups
page says the copy is completed. If you take a card out in the middle, the files already
checked on it stay. Plug it in again and the next copy carries on where it stopped.

**A card is full.** The copy stops while a little room is still free (at least 256 MB, so
the card always has room for its own lists). The dashboard then says *Card N is
full. Plug in a new card. It becomes card N+1.* With phone alerts on, your phone says that the
backup cards need attention. This is a warning, not an urgent alert.
Choose a new empty card as above, and the files that waited go onto it. Keep the full card:
its files stay on it.

**No card written for 30 days.** While backup cards are on, and none of your cards has been
plugged in for 30 days, you get a quiet reminder on the dashboard and on your phone (without
a sound). Leave one of your cards plugged in overnight.

Each card also holds a list of which card has which file, as it was when that card was last
written. Each card stores only the newest three lists, and a new one is written only when
something changed.

**Check your cards now and then.** The server reads a file on a card only when it writes
it, and an SD card can go bad over the years. Once a year or so, plug each card in and
press **Check this card** on its row of the Backup cards page (PIN). Every copy on the card
is read again and compared with its checksum. The page shows how far the check got, and
then what it found. A damaged copy is named and no longer counts. The next copy writes that
file again onto the card plugged in then (tonight, or at once with **Write to the card now**).
Keep the card: its other copies are fine. A check changes nothing on the card. If you take
the card out during the check, nothing changes at all (plug it in and press the button
again). Without the server, the card's own tool does the same check: `verify`
([CARD-RECOVERY.md](CARD-RECOVERY.md)).

## Get files back

- **With the server**: run `sudo bash install.sh --recover`, then choose **Restore something from a
  backup** and **From backup cards**. Plug in a card. The menu shows what is on it, asks
  for a word to look for (or every file) and a new folder, and restores into that folder.
  Nothing on the card or in your apps changes, and nothing is overwritten.
- **Without the server**, on any Linux computer: [CARD-RECOVERY.md](CARD-RECOVERY.md).

## For administrators

- The copy runs as `nekoserver-cards.service` (`nekoserver-runtime cards`). The
  `nekoserver-cards.timer` starts it, and so does **Write to the card now**. It holds the
  backups' lock, so it never runs at the same time as another backup, an app update or the
  monthly check.
  Its report is `reports/jobs/cards.json` on the apps drive. What the server knows of your
  backup cards is in `cards/` on the apps drive: a catalogue of which file is on which card
  (the cards can rebuild it with **Use these cards again**), and the status the dashboard
  shows. The two buttons' work runs in the same service: `cards/request.json` is what the
  page asked for, and `cards/task.json` says how far it got and how it ended.
- **The apps drive replaced, or NekoServer set up again.** The new catalogue doesn't know
  the old cards. The Backup cards page shows each one as *Card N of your earlier backup
  cards, made on* that date. Plug in your cards (all of them, or as many as you can). The
  page says *Your server made these cards before it was set up again*. Press **Use these
  cards again** (PIN), check the card numbers in the window, and press **Use these cards
  again** once more. The server reads the cards and makes its catalogue again from what is
  on them and from the list each card holds. It reads only the cards that window named. If
  other cards were plugged in or taken out meanwhile, it says so and the page looks again.
  When two different groups of backup cards are plugged in at once, the page does not
  offer to take them back: leave in only one group. After that the cards are your server's backup cards
  again. What is on them is not copied again, and the next copy carries on. A card that was
  not plugged in is known from the other cards' lists. Its files count again once it has
  been plugged in for one copy. The button is there only while the server has no backup
  cards of its own. A card is never taken back without that click. Once you set up a new
  card 1, the old cards stay earlier backup cards. You can still restore from them without
  the server ([CARD-RECOVERY.md](CARD-RECOVERY.md)), or in the recovery menu with **From
  backup cards**.
- A card is written only when all of this is true: it is removable and open (mounted); this
  server enrolled it on that very filesystem (its UUID); its `NekoBackup/identity.json`
  names these backup cards; and it is not the system drive or one of NekoServer's drives.
- The format of the cards ("archive format 1") does not change with NekoServer's updates.
