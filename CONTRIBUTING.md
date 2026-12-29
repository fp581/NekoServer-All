# Contributing to NekoServer

Thank you for helping. This page says how the project is built and tested, and what a change needs before it is merged.

## Reporting a bug

Open an [issue](https://github.com/fp581/NekoServer-All/issues) with:

- your Linux and its version, and the NekoServer version (the dashboard's **Updates** page, **NekoServer upgrade** tab, shows it);
- what you did, what you expected, and what happened;
- what the dashboard's **Alerts** page says (a screenshot helps), and the step's log if setup failed (setup prints where it is). Leave passwords and keys out.

For a security problem, do not open an issue: see [SECURITY.md](SECURITY.md).

## How the code is organised

NekoServer has two halves: **setup** in Python (`nekoserver/install.sh`, `installer.py`, `modules/`) and **the runtime** in Rust (`nekoserver/runtime/`), which runs the backups, the updates, the checks and the dashboard's server. The [Architecture page](https://github.com/fp581/NekoServer-All/wiki/Architecture) explains how they fit together and where to start reading.

## Checks a change must pass

Run these from `nekoserver/`. CI runs the same and more.

```bash
# Python
ruff format --check . && ruff check --select E9,F63,F7,F82 .
mkdir -p /var/tmp/neko && TMPDIR=/var/tmp/neko python3 -m unittest discover -s tests

# Rust
cd runtime && cargo fmt --check && cargo clippy --locked --all-targets -- -D warnings && cargo test --locked

# The web pages
npx prettier@3.3.3 --check "dashboard/*.{js,css,html}" "setup-gui/*.{js,css,html}"
```

`TMPDIR` must be outside `/home`: NekoServer refuses drives under `/home`, so tests that make drives there fail.

## The files of a release

Publishing a release starts the **Release files** workflow. It adds the ready-built background program, the archive and the install file to that release. It never makes or publishes a release. To see the archive and the install file yourself, build the program (`python3 nekoserver/runtime/build.py`) and run `python3 nekoserver/release/build_installer.py --tag v<release> --runtime nekoserver/runtime/bin/nekoserver-runtime --out <folder>`. It uses the last commit, not your uncommitted changes.

## Guidelines

- **Small, focused changes**, one pull request each, with a clear title and a short description of what and why.
- **Tests** for every fix and feature: small and fast. A fix comes with a test that fails without it.
- **Comments say what the code does and why**, in the present tense. History belongs in the commit message and the changelog.
- **Plain words** for everything a person reads: setup's questions, the dashboard, the alerts, the guides. Before you write or change such a text, read [WRITING.md](nekoserver/WRITING.md) (how NekoServer is written, and the tests that check it) and take the names from [WRITING-GLOSSARY.md](nekoserver/WRITING-GLOSSARY.md).
- **Jobs the server runs by itself are Rust**; Python sets them up.
- **Never** format a drive, delete a person's files, open a port to the internet, or say a check passed that was not made.

## Commit messages

A short subject in the imperative (under about 70 characters), a blank line, then what changed and why:

```
Restore: leave SELinux labels to the computer

A restore onto a system with SELinux reported every file as an error,
because restic tried to remove each file's label to match the backup.
```

## Licence

By contributing, you agree that your contribution is licensed under the project's licence, the [GNU GPL, version 3](LICENSE).
