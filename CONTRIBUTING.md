# Contributing to NekoServer

Thank you for helping. This page says how the project is built and tested, and what a change needs before it is merged.

## Reporting a bug

Open an [issue](https://github.com/fp581/NekoServer-All/issues) with:

- your Linux and its version, and the NekoServer version (the dashboard's **Updates** page, **NekoServer upgrade** tab, shows it);
- what you did, what you expected, and what happened;
- the **report for a helper** (the dashboard's **Help** page, **Make a report**; or `sudo bash install.sh --report`). Read it before you add it;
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

## Making a release

Releases are immutable. Once one is published, nobody can change its files or move its tag, and its number can never be used again. So everything is attached and looked at while the release is a draft. Nobody but the maintainers sees a draft, and no server is offered it.

1. **Push the tag**, then make the draft. For a beta or a release candidate, add `--prerelease`:

   ```bash
   gh release create v2.1.0 --draft --verify-tag --title "NekoServer 2.1.0" --notes-file notes.md
   ```

2. **Start the Release files workflow** for that tag. It builds the background program, the archive and the install file, signs them and attaches them to the draft. It never publishes:

   ```bash
   gh workflow run release-files.yml --ref v2.1.0 -f tag=v2.1.0
   ```

3. **Look at the draft.** It needs five files: the program, its `.build.json`, the archive, `nekoserver-install.sh` and its `.sha256`. A draft's tag can still move, so check that these two show the same commit:

   ```bash
   gh release download v2.1.0 --pattern '*.build.json' --output - | grep '"commit"'
   git ls-remote origin 'refs/tags/v2.1.0*'
   ```

   (For an annotated tag, it is the line that ends in `^{}`.)

4. **Publish it**, then check GitHub's own signed record of the release:

   ```bash
   gh release edit v2.1.0 --draft=false
   gh release verify v2.1.0
   ```

If the workflow stops half way, delete the files it attached to the draft and start it again. A mistake found after publishing needs a new release with a new number.

To see the archive and the install file on your own computer, build the program (`python3 nekoserver/runtime/build.py`) and run `python3 nekoserver/release/build_installer.py --tag v<release> --runtime nekoserver/runtime/bin/nekoserver-runtime --out <folder>`. It uses the last commit, not your uncommitted changes.

## Guidelines

- **Small, focused changes**, one pull request each, with a clear title and a short description of what and why.
- **Tests** for every fix and feature: small and fast. A fix comes with a test that fails without it.
- **Comments say what the code does and why**, in the present tense. History belongs in the commit message and the changelog.
- **Plain words** for everything a person reads: setup's questions, the dashboard, the alerts, the guides. Before you write or change such a text, read [WRITING.md](nekoserver/WRITING.md) (how NekoServer is written, and the tests that check it) and take the names from [WRITING-GLOSSARY.md](nekoserver/WRITING-GLOSSARY.md).
- **Jobs the server runs by itself are Rust**; Python sets them up.
- **Never** format a drive, delete a person's files, open a port to the internet, or say a check passed that was not made.
- **New major versions.** Every Monday `.github/workflows/app-majors.yml` opens an issue for each new major version of something NekoServer installs. A change that installs a new app or part adds it to `.github/app-majors.json`, and one that supports a new major raises the number there.

## Commit messages

A short subject in the imperative (under about 70 characters), a blank line, then what changed and why:

```
Restore: leave SELinux labels to the computer

A restore onto a system with SELinux reported every file as an error,
because restic tried to remove each file's label to match the backup.
```

## Licence

By contributing, you agree that your contribution is licensed under the project's licence, the [GNU GPL, version 3](LICENSE).
