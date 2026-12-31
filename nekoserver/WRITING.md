# Writing for NekoServer

How every text a person sees in NekoServer is written: the setup window and terminal, the dashboard in every
look, alerts and phone alerts, the recovery and removal tools, and the guides. Read it before you write or
change such a text. The names of things are in [WRITING-GLOSSARY.md](WRITING-GLOSSARY.md), and
[The tests that check it](#the-tests-that-check-it) says what runs on every change.

## Who reads it

Someone who has never heard of Docker, SSH, a reverse proxy, a Linux service or a mount, and who may not read
English as a first language. They are intelligent. They want to know what happened, whether their files are
safe, and what to do. An experienced person must still be able to find the technical detail.

## The voice

Write like the person in the house who set the server up and wants everyone else to be able to use it.

- Friendly, not childish. Professional, not corporate. Short, but never at the cost of a fact the person needs.
- Give the answer first. If the person must act, name the action. If the server is already retrying, say so.
- Trust the reader: no slogans, no decorative headings, no reassurance that carries no information.
- If a sentence repeats the title, or explains a button that could explain itself, delete it.
- Talk to "you". The server is "your server" or "NekoServer", not "we" or "I".
- British English: colour, favourites, organise. Sentence case for headings and buttons.
- Contractions are fine (can't, didn't, you'll) where they read naturally.
- Personality lives in greetings, artwork and quiet moments. A status, a warning or an error reads the same
  in every look.

## One name per thing

Use the names in the [glossary](WRITING-GLOSSARY.md) and no others. A second name for the same thing makes a
reader think there are two things. Keep familiar app names (Jellyfin, Immich) and searchable technical terms;
explain a term once, where it first matters, then use it.

The dashboard PIN, an app password and a Recovery Kit are three different things and are never called by each
other's names.

## Headings and pages

- A page has one title. A second heading is for a real subsection.
- No line above the title that says the same thing in other words.
- A page's first sentence says what you can do there, or it is left out.

## Buttons and links

A person must be able to predict what happens before they press.

- Verb plus object, naming the real action: **Save schedule**, **Add selected sources**, **Delete old copy**,
  **Restart Jellyfin**, **Scan for drives**.
- Never one label for different actions. "Skip for now" is not a label; say what skipping means here:
  **Keep current times**, **Continue without a VPN**, **Skip Seerr**, **Test later**.
- **Refresh** fetches current data. **Retry** repeats something that failed. **Check for updates** starts a new
  scan. **View details** opens more information. Say what is refreshed when a page has more than one:
  **Refresh backups**.
- A button that goes somewhere is named for where it goes: **View alerts**, **Open dashboard**.
- The destructive button repeats the action in its label; **Cancel** is always the other choice.
- A text that names a button uses the button's exact label. The guides set it in bold: **Save schedule**. A
  label of another program (an app, a browser, Windows) is set in italics where it can be mistaken for ours.
  When a label changes, every text that names it changes with it.

## States

Each of these is a different fact. Never let one stand in for another.

| State | Meaning |
| --- | --- |
| Completed | A backup or another task ran to its end. |
| Passed | A check or a test found nothing wrong. |
| Failed | It ran and did not work. |
| Incomplete | It ran and left something out; say what. |
| Waiting for {task} | Another task must finish first; nothing is needed from the person. |
| Action required | The person must do something; say what. |
| Temporarily unavailable | It cannot be reached right now; say whether it is being retried. |
| Off | Switched off on purpose. |
| Not set up | Never configured. |
| Not tested yet | Could be fine; nobody has checked. |
| Out of date | The information is old; show its age and do not present it as current. |
| Unknown | NekoServer cannot tell. Say so. |

Counts are exact and agree everywhere: "1 alert", "2 alerts", the same number on Home, in the menu and on the
page. Never "a few".

## Errors and warnings

Every error a person can act on answers three questions, in this order:

1. **What happened?** The headline, in plain words: "Fan and lighting controls are unavailable".
2. **How does it affect me?** What works and what does not; whether files are safe.
3. **What should I do next?** One step. If nothing is needed, say that it will be tried again and when.

Then, in second place, what a helper needs: the error code (E21), a command, a log line. Codes stay stable,
searchable and easy to copy. A command comes after the plain explanation, never instead of it.

**Never invent a cause.** Say only what the system has confirmed. "The backup drive wasn't connected" only when
that was detected; otherwise "Open the backup details to see what happened." A power cut is "the server
stopped while this was running" unless a power cut is known.

**No absolute promises** unless the code guarantees them in every case: "nothing was changed", "you lose
nothing", "your files are never deleted", "always", "never". If the promise holds, it may be made, and a test
must hold it. If it holds only on one path, say it only on that path.

## Backups and storage

This is where a wrong word costs someone their photos. Keep these apart, always:

- A backup **completed** (the copy was made).
- A **file check passed** (the stored files still match their checksums).
- A **restore worked** (files were brought back by the software).
- A restore **confirmed by you** (a person opened the files).
- **Not tested yet**, **overdue**, **destination not connected**, **schedule off**.

One destination's success never speaks for another: say "1 of 2" and name the one that failed or is untested.
A running backup never hides a failed one: "1 backup failed · 1 running".

Before any change to where files live, say, with the real names:

- the drive the files are on now, and the drive they go to;
- which files move and which stay;
- whether apps stop, and that they start again;
- whether anything is permanently deleted;
- whether newer files may exist only on another drive;
- what happens if the change fails.

Keep the difference between "differs" (it was compared) and "may differ" (it was not). Every existing
confirmation, typed word, PIN and warning stays. A warning never gets weaker or later.

Name a drive by what the person can see: its label, size and, if two look alike, the end of its serial number.
Free space is said for a named drive, never as if it were the whole server.

## Numbers, times and technical values

- Use the person's local time. "2 hours ago" for recent things, the date and time for older ones.
- Singular and plural are both written out and both correct: "1 file", "2 files". Never "1 files", never
  "file(s)".
- Commands, paths, addresses, setting names and codes are shown exactly, set apart from the sentence, and are
  never translated or reworded.

## Writing for translation

NekoServer will be translated, Hebrew first. Write so that it can be:

- Every message is one complete sentence with named placeholders, filled by `filled()`:
  `filled('Move {folder} from {source} to {target}?', { folder, source, target })`. Never build a sentence from
  fragments (`'Copied to ' + where + '.'`), and never choose "is/are", "a/an", "it/them" or a plural "s" in code.
- A sentence about a number is `counted()`, with a whole sentence for each form:
  `counted(n, { one: '{count} backup failed', other: '{count} backups failed' })`. English writes `one` and
  `other`; other languages add theirs. A sentence whose grammar changes in another way (music "is", films "are")
  is two whole sentences chosen by a flag, not one with a word swapped in.
- A list is `listed()`: `filled('Waiting for {apps}.', { apps: listed(names) })` says "A, B and C" as each
  language does. Never `.join(', ')` or `' and '` in a sentence.
- A placeholder holds a value, never words that change the grammar around it ("the media drive", "your
  films"). If the words differ, so does the sentence.
- Write words in the case they are read. Never lower-case a title to fit it into a sentence, or capitalise a
  fragment because it now starts one.
- A message used in more than one place, or shown by one layer and named by another, lives once in a named
  constant or table under a stable id (error codes, state words, alert ids, `runtime/src/shared.json`). The id
  stays when the words change. A one-off sentence stays where it is used.
- Code decides by identifiers, flags and codes, never by the words of a message.
- Do not put meaning in word order, capital letters or punctuation that code then relies on.
- Leave room: a translated label can be a third longer. A label may wrap to a second line; never rely on it
  fitting a fixed width. No text in images.
- Technical values (commands, paths, IP addresses, serial numbers, setting names, error codes) are marked
  `technical()`, and names a person or another app gave (drive labels, folders, family members) `asGiven()`.
  They are never translated, and they keep their own direction inside right-to-left text:
  `filled('Run {command} on the server.', { command: technical(SETUP_COMMAND) })`.
- The page's layout uses start and end, never left and right (`margin-inline-start`, `text-align: start`),
  so a right-to-left language mirrors it by itself.
- Format markers are not text: the Recovery Kit header, unit descriptions that mark NekoServer's own services,
  installer log markers, names NekoServer gives things inside other apps, typed confirmation words and the
  answers the setup window sends. They are constants marked "never reword or translate".

### The helpers

The same helpers exist in each language: in a block called "words for people" in `dashboard/app.js` and
`setup-gui/setup.js` (the two copies must match), in `translatable.py`, and in `runtime/src/words.rs`.

| Helper | What it gives | Example |
| --- | --- | --- |
| `filled` | A whole sentence with its `{name}` marks filled in. A mark without a value stays, so a mistake is seen. | `filled('Back up {folder} to {drive}', folder=f, drive=d)` |
| `counted` | The whole sentence for a number's plural form. `{count}` is the number. | `counted(n, {'one': '{count} file', 'other': '{count} files'})` |
| `listed` | A list as the language says it: "A, B and C", or with `'or'` "A, B or C", or with `'plain'` "A, B, C". | `filled('Waiting for {apps}.', apps=listed(names))` |
| `technical` | Marks a command, path, address, serial number, setting name or code. | `filled('Run {command}.', command=technical('sudo bash install.sh'))` |
| `asGiven` / `as_given` | Marks a name a person or another app gave. | `filled('Restart {app}?', app=as_given(name))` |
| `number` | A whole number with the language's separator (Python and Rust). | `number(12345)` gives "12,345" |

In the pages, `filled` and `counted` take the values as one object: `filled('Remove {name}', { name })`.

## Before a text ships

1. Is it true in every state where it can appear?
2. Does it use the glossary's names?
3. Could the person say what the buttons will do?
4. If it is an error: what happened, how it affects me, what to do next?
5. Does every promise hold, and does a test hold it?
6. Do the terminal, the window, the dashboard, the alert and the guide say the same thing?
7. Read it as someone installing their first home server. Then read it without the artwork.

## The guides

- Start with what the thing is and what to do. What only an administrator needs comes after a heading that
  says so ("For administrators").
- A procedure is a numbered list. One step says one thing to do and names the exact button in bold.
- A step that can cost someone their files says so in the same step, before the command.
- Commands, paths and flags are exact. Try a command before you write it down.
- Quote a question of setup in `code`, exactly as it is asked.
- Before you rename a heading, look for links to it: other guides, the dashboard, setup and the runtime name
  guides and their sections.
- The guides describe this release. What changed, and when, belongs in the changelog, whose old entries keep
  the names of their time.

## The tests that check it

They run with the rest of the Python tests (`python3 -m unittest discover -s tests`, from `nekoserver/`).

| Test | What it stops |
| --- | --- |
| `tests/test_quoted_labels.py` | A text or a guide that names a button, page or card the product does not have, and a guide that uses a name the glossary replaced. |
| `tests/test_no_logic_on_words.py`, `tests/test_no_logic_on_words_rust.py` | Code that decides something by the words of a message, in Python, JavaScript and Rust. |
| `tests/test_translatable_text.py`, `tests/test_translatable_text_rust.py` | A new sentence built from fragments, a plural "s" chosen in code, a list joined with English words. |
| `tests/test_docs_follow_setup.py`, `tests/test_doc_links.py` | A guide that quotes a question setup does not ask, or links to a section that is not there. |

**When one of them fails**, the text or the code is nearly always what has to change. Ask first which of the
two the test protects. If it protects behaviour, your change broke something: fix your change. If it holds the
old words of a text you changed on purpose, update the words in the test, and check that the new sentence still
says what the test's name promises.

**An exception** is a line in a table, always with its reason:

- a label of something outside NekoServer (another app's menu, a key on the keyboard): `ELSEWHERE` in
  `test_quoted_labels.py`, with where it is;
- code that must read words: `ALLOWED` in the `test_no_logic_on_words` files. That is only for a format that
  is frozen and has its own test, for another program's output, or for what an older release wrote (a constant
  named `OLD_...` needs no entry);
- the two `translatable_text*_allowed.json` files hold what was there before the rule. Their numbers only go
  down: lower one when you rewrite its place. Do not add to them; use the helpers.

Do not add an exception to make a test pass for a text you could write differently, for a label that will exist
"soon", or for a decision that could use an id, a flag or a code instead.
