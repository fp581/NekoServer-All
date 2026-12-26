"""Explicit LAN or tailnet Samba shares, no guest access or destructive configuration replacement."""

from translatable import as_given, counted, filled, listed, technical
import json, os, pwd, re, shutil, subprocess, sys
import network_access
from pathlib import Path
import host
from neko_common import (
    OWN_FILE_MARK,
    command_failed,
    not_ours,
    in_english,
    look_alike_letters,
    printable,
    safe_path,
    atomic_write,
    findmnt,
    immich_wanted,
    last_words,
    location,
    media_group,
    movies_library,
    music_library,
    SYSTEMD_UNITS,
)

DEPENDENCIES = ['storage', 'system']
DESCRIPTION = 'Share folders with your other computers (Windows, Mac, Linux), always with a password'


# Section names Samba gives a meaning of its own: [global] holds the server's settings
# (a share named so would vanish into them), [homes] and [printers] make home folders and
# printers. Samba compares section names without case.
SAMBA_SECTIONS = ('global', 'homes', 'printers')


SHARE_MODE_WRONG = (
    '"share_mode" under "networking" in my-config.json must be "lan" or "tailnet". Setup stops until it is fixed.'
)


def validate_share(name, relative):
    if not name or not name.replace('_', '').isalnum():
        # Named, with what a name may hold: "Invalid SMB share name" alone would leave a
        # person who added "My Photos" or "Fotos-2024" guessing which one, and why.
        raise RuntimeError(
            f'The share name "{printable(name)}" cannot be used: a share name may hold only letters, digits and _ '
            '(no spaces or other marks), such as My_Photos. This part of setup stops here. Rename it under "shares" in my-config.json, '
            'then run setup again.'
        )
    if look_alike_letters(name):
        # Shown with its letters' codes, so the odd ones can be found.
        raise RuntimeError(
            f'The share name "{name}" ({ascii(name)}) mixes Latin letters with Cyrillic or Greek ones that look '
            'the same, so it could pass for another share on the network. This part of setup stops here. Type it again in one alphabet '
            'under "shares" in my-config.json, then run setup again.'
        )
    if name.lower() in SAMBA_SECTIONS:
        raise RuntimeError(
            f'"{name}" cannot be the name of a shared folder: Samba uses it for something else. '
            'This part of setup stops here. Give the share another name under "shares" in my-config.json, then run setup again.'
        )
    p = Path(relative)
    if p.is_absolute() or '..' in p.parts or not p.parts or str(p) == '.':
        raise RuntimeError(
            f'The folder of the share "{name}" in my-config.json must be a folder on the media drive, written without / at '
            'its start and without .. (such as library/films). Setup stops until it is fixed.'
        )
    # Written into smb.conf, which root's smbd reads: a line break would add settings
    # of its own (a command to run, say) and % starts a Samba variable.
    if not re.fullmatch(r'[A-Za-z0-9_./ -]+', str(relative)):
        raise RuntimeError(
            f'The folder {relative!r} cannot be shared: its name may have only the letters A to Z (no accents), digits, '
            'spaces and . _ - / . This part of setup stops here. Rename the folder or share another one, change it under "shares" in '
            'my-config.json, then run setup again.'
        )
    # Samba drops the spaces at the end of a setting, so "films " would share the folder
    # "films" instead of the one setup checked.
    if str(p) != str(p).rstrip():
        raise RuntimeError(
            f'The folder {relative!r} cannot be shared, because its name ends with a space: Samba would share another folder '
            'instead. This part of setup stops here. Take the space out under "shares" in my-config.json, then run setup again.'
        )
    return p


def same_names(shares):
    """Share names that differ only in upper or lower case: Samba takes them for one share,
    and only the last one's folder is shared."""
    seen = {}
    for name in shares:
        seen.setdefault(name.lower(), []).append(name)
    return [names for names in seen.values() if len(names) > 1]


def share_config(settings, media, user, placed=None, apps=None):
    """NekoServer's share file. `placed`: the shares whose folder is not on the media drive
    ({'Music': its folder}, placed_shares); they take the place of one of the same name.
    `apps`: (account, group) the media apps run as (apps_account)."""
    shares = settings.get('shares', {})
    if not shares and not placed:
        raise RuntimeError(
            'There is no folder to share. Add one under "shares" in my-config.json, then run setup again.'
        )
    for names in same_names(shares):
        raise RuntimeError(
            filled(
                'The shares {names} differ only in upper and lower case, which Samba takes for one share, so this part of setup '
                'stops here. Rename one of them under "shares" in my-config.json, then run setup again.',
                names=listed([as_given(f'"{name}"') for name in names]),
            )
        )
    mode = settings.get('share_mode', 'tailnet')
    if mode not in ('lan', 'tailnet'):
        raise RuntimeError(SHARE_MODE_WRONG)
    ip, net = (
        network_access.lan({'gateway': {'lan_ip': settings.get('lan_ip'), 'lan_cidr': settings.get('lan_cidr')}})
        if mode == 'lan'
        else ('tailscale0', network_access.TAILNET)
    )
    out = [
        MANAGED_HEADER + '; never expose Samba to public interfaces',
        '[global]',
        '   server role = standalone server',
        '   security = user',
        '   map to guest = Never',
        '   guest ok = no',
        '   interfaces = lo ' + ip,
        '   bind interfaces only = yes',
        '   hosts allow = 127. ' + net,
        '   hosts deny = ALL',
        '   smb ports = 445',
        '   disable netbios = yes',
        # SMB3 only (Windows 8, macOS and phones' file apps have it), every request signed,
        # and the data encrypted for each device that can; no printers are shared.
        '   server min protocol = SMB3',
        '   server signing = mandatory',
        '   server smb encrypt = desired',
        '   load printers = no',
        '',
    ]
    folders = {name: media / validate_share(name, rel) for name, rel in shares.items()}
    for name, path in {**folders, **(placed or {})}.items():
        out += [
            f'[{name}]',
            f'   path = {path}',
            '   browseable = yes',
            '   guest ok = no',
            f'   valid users = {user}',
            f'   read only = {"no" if writable(name, settings) else "yes"}',
            '   follow symlinks = no',
        ]
        if writable(name, settings) and apps:
            # A film or an album copied in belongs to the apps' account, as the files they
            # make do: with the shares another account's ("samba_user"), Samba's own 0744
            # would leave Radarr and Lidarr unable to rename, upgrade or delete what came in.
            out += [f'   force user = {apps[0]}', f'   force group = {apps[1]}']
        out.append('')
    return '\n'.join(out)


def apps_account(config):
    """(account, group) of the media apps' user and group ID ("uid" and "gid" under
    "media"), by name, as Samba takes them."""
    import grp

    settings = config.get('media', {})
    uid, gid = int(settings.get('uid', 1000)), int(settings.get('gid', 1000))
    return pwd.getpwuid(uid).pw_name, grp.getgrgid(gid).gr_name


MUSIC_SHARE = 'Music'


def writable(name, settings):
    """The films and the music take new files from other computers with "samba_media_write"."""
    return name in ('Media', MUSIC_SHARE) and bool(settings.get('samba_media_write', False))


def media_share_drive(config):
    """The drive whose library the Media share shows: the films' (films_share), else the
    media drive."""
    return location(config, 'movies') if films_share(config) else 'media'


def music_share(config):
    """{'Music': the folder Navidrome plays} when the music is not in the library the
    Media share shows (the music is on the SSD by default), else {}. With the music
    elsewhere the Media share holds no music at all, and an album copied into it from
    another computer would never reach Navidrome. A share of yours named
    Music stays the only one of that name."""
    if not media_group(config, 'music') or location(config, 'music') == media_share_drive(config):
        return {}
    if any(name.lower() == MUSIC_SHARE.lower() for name in config.get('networking', {}).get('shares', {})):
        return {}
    return {MUSIC_SHARE: music_library(config)}


def films_share(config):
    """{'Media': the library Jellyfin shows} when the films and shows are placed on
    another drive than the media drive (the SSD, or a drive of their own: setup asks),
    else {}. The default Media share is "library" on the media drive: with the films
    elsewhere it would show none of them, and a film copied into it would never reach
    Jellyfin. A Media share you pointed at another folder stays as you set it."""
    shares = config.get('networking', {}).get('shares', {})
    if shares.get('Media') != 'library' or not media_group(config, 'movies'):
        return {}
    if location(config, 'movies') == 'media':
        return {}
    return {'Media': movies_library(config)}


def placed_shares(config):
    """The default shares whose folder is not on the media drive, {name: its folder}:
    they take the place of a share of the same name in the settings."""
    return {**films_share(config), **music_share(config)}


def media_drive_shares(config):
    """The shares of the media drive's folders: those wanted, but for the ones placed on
    another drive, which are shared from there."""
    placed = placed_shares(config)
    return {name: folder for name, folder in wanted_shares(config).items() if name not in placed}


def anything_to_share(config):
    """This server has a folder to share, so the shared folders need a password: with
    none (only Nextcloud chosen, say) the step shares nothing and asks for none."""
    return bool(media_drive_shares(config) or placed_shares(config))


# With "bind interfaces only", smbd listens only on the addresses tailscale0 has when it
# starts; Tailscale gives it one only once it has reached its servers, a little after
# tailscaled itself has started. Waited for up to a minute; the wait always ends well,
# so Samba still starts (for this PC itself) when Tailscale is down or signed out.
TAILNET_WAIT = 60
TAILNET_ADDRESS = (
    "ExecStartPre=-/bin/sh -c 'i=0; while [ $$i -lt {seconds} ] && "
    "! ip -4 -o addr show dev tailscale0 2>/dev/null | grep -q inet; do sleep 1; i=$$((i+1)); done; exit 0'\n"
)


def storage_guard(media, unit, mode, tailscale, also=()):
    """Samba's drop-in: it runs only with the media HDD mounted, stops when the HDD goes,
    and in tailnet mode starts once the Tailscale address is there (or a minute passed).
    `also`: other shared folders (the films or the music on the SSD), whose drives must be mounted too,
    or a share would show (and take files into) the empty folder on the system disk."""
    mounts = ' '.join(str(path) for path in (media, *also))
    text = (
        f'{MANAGED_HEADER}\n[Unit]\nRequiresMountsFor={mounts}\nBindsTo={unit}\n'
        f'After={unit} {tailscale if mode == "tailnet" else "network-online.target"}\n'
    )
    if mode == 'tailnet':
        text += '[Service]\n' + TAILNET_ADDRESS.format(seconds=TAILNET_WAIT)
    return text


def wanted_shares(config):
    """The shares to set up: the settings' list, without the default Photos share when
    Immich isn't set up (its photo archive only exists with Immich), nor the default
    Media share when the media apps are left out and its library folder was never made
    (a server that had them keeps sharing its films). A share you added or changed
    yourself stays, and must exist."""
    shares = dict(config.get('networking', {}).get('shares', {}))
    archive = config.get('photos', {}).get('archive_dir', 'photos/archive')
    if not immich_wanted(config) and shares.get('Photos') == archive:
        del shares['Photos']
    if (
        # Neither group that makes the library (films and shows, music) is on.
        not (media_group(config, 'movies') or media_group(config, 'music'))
        and shares.get('Media') == 'library'
        and not (Path(config['media_mount']) / 'library').is_dir()
    ):
        del shares['Media']
    return shares


MANAGED_HEADER = OWN_FILE_MARK
SHARE_FILE = '/etc/samba/nekoserver.conf'
# Default share folders that other setup steps create (relative to the media HDD).
MADE_BY_SETUP = {
    'library': 'media apps',
    'photos/archive': 'photos (Immich)',
}  # NekoServer's own share file, included by smb.conf


def shares_in(text):
    """The names of the folders a share file shares: every section but Samba's own."""
    sections = [line.strip()[1:-1] for line in text.splitlines() if re.fullmatch(r'\[[^\]]+\]', line.strip())]
    return [name for name in sections if name.lower() not in SAMBA_SECTIONS]


def without_shares(text):
    """NekoServer's share file with every shared folder taken out; the server's own
    settings ([global]: who may connect, and from where) stay as they are."""
    kept, keeping = [], True
    for line in text.splitlines():
        if re.fullmatch(r'\[[^\]]+\]', line.strip()):
            keeping = line.strip()[1:-1].lower() in SAMBA_SECTIONS
        if keeping:
            kept.append(line)
    return '\n'.join(kept).rstrip('\n') + '\n'


NO_LONGER_SHARED = {
    'one': (
        'Shared folders: {names} is no longer shared, because your settings name no folder to share. Other computers can '
        'no longer open it. The folder and every file in it stay on the drive.'
    ),
    'other': (
        'Shared folders: {names} are no longer shared, because your settings name no folder to share. Other computers '
        'can no longer open them. The folders and every file in them stay on the drive.'
    ),
}


def stop_sharing(service, log, managed=None, run=None):
    """Nothing is to be shared any more (the last share taken out of the settings, or its
    app switched off), while NekoServer's share file still shares the folders of an
    earlier run. With several shares the one taken out goes when the file is written
    again; with none left the file is not written, so this takes them out of the file
    and Samba reads it again. Returns the names no longer shared."""
    managed = safe_path(managed or SHARE_FILE)
    try:
        current = managed.read_text()
    except OSError:
        return []  # never set up
    names = shares_in(current)
    if not current.startswith(MANAGED_HEADER) or not names:
        return []
    atomic_write(managed, without_shares(current), 0o644)
    # While it runs it reads the file again; stopped, it reads it when it next starts.
    (run or call)(['systemctl', 'try-restart', service], timeout=40)
    log(counted(len(names), NO_LONGER_SHARED, names=listed(names)))
    return names


def check_rewrite(current, mode, settings):
    """NekoServer's own share file is rewritten when the settings change (a share added,
    Immich switched on, write access, another account). Two cases stop setup: a file
    someone else wrote, and widening tailnet-only sharing to the home network, which
    you confirm with "allow_tailnet_to_lan": true under "networking"."""
    if not current.startswith(MANAGED_HEADER):
        raise RuntimeError(
            '/etc/samba/nekoserver.conf was not written by NekoServer, so setup leaves it as it is and this part of setup stops here. Move it '
            'away if you do not need it, then run setup again.'
        )
    was_tailnet = '   interfaces = lo tailscale0' in current
    if mode == 'lan' and was_tailnet and settings.get('allow_tailnet_to_lan') is not True:
        raise RuntimeError(
            'Your shared folders open only through Tailscale now, and your settings would open them to your home network '
            'too, so this part of setup stops here. If you want that, set "allow_tailnet_to_lan" to true under "networking" in '
            'my-config.json, then run setup again.'
        )


def previous_account(path=Path(SHARE_FILE)):
    """The account the shares already belong to (from NekoServer's own share file), or
    None before the first setup."""
    try:
        text = path.read_text()
    except OSError:
        return None
    if not text.startswith(MANAGED_HEADER):
        return None
    users = {line.split('=', 1)[1].strip() for line in text.splitlines() if line.strip().startswith('valid users =')}
    return users.pop() if len(users) == 1 else None


def samba_account(settings, previous=None):
    """The account the shares belong to. "auto" (the default) is the person who ran sudo
    the first time; later runs keep that account, whoever runs setup then (another
    administrator, or sudo from a second account), instead of silently switching the
    shares to them. networking.samba_user names another account on purpose."""
    chosen = settings.get('samba_user', 'auto')
    if chosen != 'auto':
        return chosen
    return (previous_account() if previous is None else previous) or os.environ.get('SUDO_USER', '')


def call(args, timeout=180):
    # In English: its "Created symlink" notices are left out by their words below.
    p = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False, env=in_english())
    if p.returncode:
        # systemctl enable --now prints its "Created symlink" notices too; the reason is
        # in the other lines ("Job for smb.service failed ...").
        said = '\n'.join(
            l for l in (p.stderr or p.stdout or '').splitlines() if not l.startswith(('Created symlink', 'Removed '))
        )
        raise RuntimeError(command_failed(args, last_words(said)))
    return p.stdout.strip()


NO_ANSWER = 'no answer within a minute'
# What a password longer than smbpasswd reads (account_store.SAMBA_LONGEST) is told.
TOO_LONG = (
    'That password is too long: Samba takes at most 254 letters (fewer with accents or emoji). Choose a shorter one.'
)
NOT_TAKEN = 'Samba did not take that password. smbpasswd said: {said}'


def samba_password(user, run=subprocess.run, ask=None, output=print):
    """The shared folders' password: chosen through setup's own question (typed twice,
    hidden; in the setup window too), then handed to smbpasswd on its input (-s), never
    on a command line and never kept. False when no password was chosen or Samba refused it (said)."""
    import guided_setup

    import account_store

    password = account_store.AHEAD.get('others', {}).get('shared_folders')
    if not password:
        password = guided_setup.new_password(f'Password for the shared folders (account {user})', ask, output)
    if password is None:
        return False
    if len(password.encode()) > account_store.SAMBA_LONGEST:
        output(TOO_LONG)
        return False
    try:
        done = run(
            ['smbpasswd', '-s', '-a', user],
            input=f'{password}\n{password}\n',
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        hung = isinstance(exc, subprocess.TimeoutExpired)
        output(filled(NOT_TAKEN, said=technical(NO_ANSWER if hung else exc)))
        return False
    if done.returncode:
        output(filled(NOT_TAKEN, said=technical(last_words(done.stderr or done.stdout or 'nothing'))))
        return False
    return True


def includes_ours(text):
    """smb.conf loads NekoServer's share file: the tiny file setup writes, or your own
    file with that include line added (comments and spacing aside)."""
    for line in text.splitlines():
        key, _, value = line.partition('=')
        if key.strip().lower() == 'include' and value.strip() == SHARE_FILE:
            return True
    return False


# Samba programs a standalone server (NekoServer's own smb.conf) never uses. Debian's and
# Ubuntu's samba package starts winbind (and may start nmbd); the settings backup refuses
# to run beside them. Arch names nmbd "nmb".
UNUSED_UNITS = ('winbind.service', 'nmbd.service', 'nmb.service')


def switch_off_unused(run=subprocess.run):
    """Stop and disable the unused Samba programs that are installed and switched on, and
    return their names. Only reached once smb.conf is NekoServer's own."""
    stopped = []
    for unit in UNUSED_UNITS:
        shown = run(
            ['systemctl', 'show', unit, '-p', 'LoadState', '-p', 'UnitFileState', '-p', 'ActiveState'],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        ).stdout
        state = {key: value for key, _, value in (line.partition('=') for line in shown.splitlines() if '=' in line)}
        if state.get('LoadState') != 'loaded':
            continue
        if state.get('UnitFileState') in ('enabled', 'enabled-runtime') or state.get('ActiveState') in (
            'active',
            'activating',
        ):
            done = run(['systemctl', 'disable', '--now', unit], capture_output=True, text=True, timeout=40, check=False)
            if done.returncode:
                raise RuntimeError(
                    filled(
                        'Setup could not switch off {unit}, which a standalone Samba server never uses, so the shared '
                        'folders are not set up. Switch it off with  sudo systemctl disable --now {unit} , then run '
                        'setup again. systemctl said: {said}',
                        unit=technical(unit),
                        said=technical((done.stderr or '').strip()[-200:]),
                    )
                )
            stopped.append(unit)
    return stopped


def network_chosen(context, settings, mode):
    """The network the shares are on: the home network's address (chosen here when Samba
    runs first; the LAN gateway, HTTPS, is not needed for it) into `settings`, or the
    tailnet only. A needs_setup result when no home address is chosen yet."""
    if mode == 'lan':
        if not network_access.choose_lan(context):
            return {
                'status': 'needs_setup',
                'reason': (
                    'The shared folders wait until setup knows which network is your home network. Run  sudo bash '
                    'install.sh  in a terminal on the server: it asks which one connects to your router.'
                ),
            }
        settings['lan_ip'] = context.config['gateway']['lan_ip']
        settings['lan_cidr'] = context.config['gateway']['lan_cidr']
        network_access.verify_lan({'gateway': settings})
    elif settings.get('tailnet_only') is not True:
        raise RuntimeError(
            'The shared folders are set to be reached through Tailscale only, so "tailnet_only" under "networking" in '
            'my-config.json must be true. Setup stops until it is fixed.'
        )
    return None


def checked_user(settings):
    """The account the shares are opened with: a real desktop account, never root."""
    user = samba_account(settings)
    if (
        not user
        or user == 'root'
        or any(ch not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-' for ch in user)
    ):
        raise RuntimeError(
            'Setup cannot tell whose account opens the shared folders, so they are not set up. Run  sudo bash install.sh  from '
            'your own login (not as root), or put your login name in "samba_user" under "networking" in my-config.json, then '
            'run setup again.'
        )
    pwd.getpwnam(user)
    return user


def checked_media(config, mode):
    """The media drive the shares are on, mounted as a drive of its own; on the tailnet,
    Tailscale signed in."""
    media = Path(config['media_mount'])
    if media.is_symlink() or not media.is_dir():
        raise RuntimeError(
            'The media drive\'s folder is missing or is a link, so the shared folders are not set up. Check that the '
            'media drive is connected, then run setup again.'
        )
    if findmnt('TARGET', media) != str(media):
        raise RuntimeError(
            'The media drive is not open as a drive of its own, so the shared folders are not set up. Check that the '
            'media drive is connected, then run setup again.'
        )
    if mode == 'tailnet':
        if not shutil.which('tailscale') or not Path('/sys/class/net/tailscale0').exists():
            raise RuntimeError(
                'The shared folders are shared through Tailscale, and this server is not signed in to Tailscale yet. '
                'Sign it in (on the server run  sudo tailscale up  and open the link it prints), then run setup again.'
            )
    return media


def folders_waiting(settings, media, placed):
    """The shared folders that are not there yet, each with the step that makes it. A
    link stops setup, and so does a folder you named yourself that is missing."""
    waiting = []
    for name, rel in settings.get('shares', {}).items():
        path = safe_path(media / validate_share(name, rel))
        if path.is_symlink():
            raise RuntimeError(filled(SHARE_IS_LINK, folder=technical(str(path))))
        if not path.is_dir():
            # The library and photo archive are made by the media and photos steps; when
            # those could not run yet, the shares wait for them. A folder you named
            # yourself must exist.
            if rel in MADE_BY_SETUP:
                waiting.append(waiting_share(name, path, MADE_BY_SETUP[rel]))
                continue
            raise RuntimeError(
                filled(
                    'The folder of the share "{name}" is missing, so the shared folders are not set up: {folder}. '
                    'Create it, or take the "{name}" share out of "shares" under "networking" in my-config.json, then '
                    'run setup again.',
                    name=as_given(name),
                    folder=technical(str(path)),
                )
            )
    for name, path in placed.items():
        path = safe_path(path)
        if path.is_symlink():
            raise RuntimeError(filled(SHARE_IS_LINK, folder=technical(str(path))))
        if not path.is_dir():
            waiting.append(waiting_share(name, path, 'media apps'))
    return waiting


SHARE_IS_LINK = (
    'A shared folder is a link, not a folder, so setup does not share it and this part of setup stops here: {folder}. Replace the link '
    'with a folder, then run setup again.'
)


def waiting_share(name, path, step):
    """One share whose folder another step makes, in the step's reason."""
    return filled(
        '{name} ({folder}, made by the {step} step)', name=as_given(name), folder=technical(str(path)), step=step
    )


def write_samba_config(context, samba, how, shared):
    """Samba installed and NekoServer's share file written, included from smb.conf (made
    only when there is none), then checked with testparm. A Samba set up by someone else
    is not changed. `samba`: (this Linux, its Samba service); `how`: (the settings, the
    mode); `shared`: (the media drive, the account, the folders placed on other drives)."""
    family, service = samba
    settings, mode = how
    media, user, placed = shared
    main = safe_path('/etc/samba/smb.conf')
    managed = safe_path(SHARE_FILE)
    remember_service(service, managed)
    if not shutil.which('smbd'):
        family.install(['samba'])
    desired = share_config(settings, media, user, placed, apps_account(context.config))
    # Safest: don't modify a pre-existing unmanaged Samba installation.
    if main.exists() and not includes_ours(main.read_text()):
        unmanaged_config(main, family, context.log)
    if managed.exists() and managed.read_text() != desired:
        check_rewrite(managed.read_text(), mode, settings)
    managed.parent.mkdir(parents=True, exist_ok=True)
    if not managed.exists() or managed.read_text() != desired:
        atomic_write(managed, desired, 0o644)
    # Default samba configuration is a tiny [global] include, only when no config exists.
    if not main.exists():
        atomic_write(main, '[global]\n   include = /etc/samba/nekoserver.conf\n', 0o644)
    call(['testparm', '-s', str(main)], timeout=30)


def write_storage_guard(family, service, media, mode, placed):
    """Samba's drop-in that runs it only with the drives of its shares mounted (storage_guard)."""
    unit = call(['systemd-escape', '--path', '--suffix=mount', str(media)])
    override = SYSTEMD_UNITS / (service + '.d') / '10-nekoserver-storage.conf'
    content = storage_guard(media, unit, mode, family.service('tailscale'), placed.values())
    if override.exists() and not safe_path(override).read_text().startswith(MANAGED_HEADER + '\n'):
        raise RuntimeError(not_ours(override))
    atomic_write(override, content, 0o644)


def has_samba_account(user):
    """Samba has an account for `user` (pdbedit lists it)."""
    account = subprocess.run(['pdbedit', '-L', '-u', user], capture_output=True, text=True, timeout=15, check=False)
    return account.returncode == 0 and any(line.startswith(user + ':') for line in account.stdout.splitlines())


def account_made(context, user):
    """Samba's account for `user` made, with the password chosen on the accounts page (or
    typed now); a needs_setup result when there is no one to type it, or none was set."""
    if not sys.stdin.isatty():
        context.log('Shared folders: Samba is installed, but its account still needs a password.')
        return {
            'status': 'needs_setup',
            'reason': filled(
                'The shared folders need a password before other computers can open them. Run setup again in a '
                'terminal on the server to choose it, or run  {command} .',
                command=technical('sudo smbpasswd -a ' + user),
            ),
        }
    # The password chosen on the accounts page goes straight to Samba, in no log (the
    # account store keeps it privately, for "Show login").
    import account_store

    if not account_store.AHEAD.get('others', {}).get('shared_folders'):
        print(
            filled(
                "\nShared folders: choose a password for opening the server's folders from other computers (user: "
                '{user}). Type it twice; nothing is shown while you type.',
                user=as_given(user),
            )
        )
    if not samba_password(user):
        return {
            'status': 'needs_setup',
            'reason': filled(
                'No password was set for the shared folders (the two did not match three times, or Samba refused '
                'it), so other computers cannot open them yet. Run setup again, or run  {command} .',
                command=technical('sudo smbpasswd -a ' + user),
            ),
        }
    account = subprocess.run(['pdbedit', '-L', '-u', user], capture_output=True, text=True, timeout=15, check=False)
    if account.returncode or not any(line.startswith(user + ':') for line in account.stdout.splitlines()):
        raise RuntimeError(
            filled(
                'Samba took the password, but its account for {user} is not there afterwards, so other computers '
                'cannot open the shared folders. Check Samba\'s accounts with  sudo pdbedit -L , then run setup again.',
                user=as_given(user),
            )
        )
    # Made by NekoServer: the uninstaller removes it again. One that was there before
    # (shares of your own use it) is never on this list, and stays.
    remember_account(user)
    return None


def run(context):
    if not context.apply:
        context.log('Shared folders: set up only with --apply (sudo python3 installer.py --module samba --apply).')
        return
    # The nightly settings backup stops and starts Samba while it copies Samba's accounts:
    # Samba is changed and restarted only under the lock that backup holds.
    from recovery_tools import lock

    family = host.current()
    service = family.service('samba')
    settings = context.config.get('networking', {})
    # The films and the music placed on another drive are shared from there, never from
    # the media drive's folder of the same name.
    placed = placed_shares(context.config)
    settings = dict(settings, shares=media_drive_shares(context.config))
    if not anything_to_share(context.config):
        # Folders shared at an earlier run stop being shared, as one taken out of several does.
        with lock(context.config, changes_apps=False):
            stop_sharing(service, context.log)
        context.log(
            'Shared folders: nothing to share, because the media and photos folders come with apps that are switched off. To '
            'share a folder of your own, add it under "shares" in my-config.json, then run setup again.'
        )
        return None
    mode = settings.get('share_mode', 'tailnet')
    if mode not in ('lan', 'tailnet'):
        raise RuntimeError(SHARE_MODE_WRONG)
    no_address = network_chosen(context, settings, mode)
    if no_address:
        return no_address
    user = checked_user(settings)
    media = checked_media(context.config, mode)
    waiting = folders_waiting(settings, media, placed)
    if waiting:
        return {
            'status': 'needs_setup',
            'reason': filled(
                'The shared folders wait for {folders}. Finish those steps, then run setup again.',
                folders=listed(waiting),
            ),
        }
    with lock(context.config, changes_apps=False):
        write_samba_config(context, (family, service), (settings, mode), (media, user, placed))
        write_storage_guard(family, service, media, mode, placed)
        call(['systemctl', 'daemon-reload'])
        for unused in switch_off_unused(subprocess.run):
            context.log(
                filled(
                    'Shared folders: switched off {unit}, which a standalone Samba server never uses (it would also '
                    'stop the nightly settings backup).',
                    unit=technical(unused),
                )
            )
        call(['systemctl', 'enable', '--now', service], timeout=40)
        call(['systemctl', 'restart', service], timeout=40)
    if not has_samba_account(user):
        no_password = account_made(context, user)
        if no_password:
            return no_password
    context.log(filled(SHARED_ON[mode], user=as_given(user)))
    for line in how_to_open(mode, settings.get('lan_ip'), user, {**settings['shares'], **placed}):
        context.log(line)


# The first line of how_to_open, by how the folders are shared.
HOW_TO_OPEN = {
    'lan': (
        'Shared folders: to open them from another computer, type their address; they may not show up by '
        'themselves under "Network". Shares: {shares}.'
    ),
    'tailnet': (
        'Shared folders: to open them from another computer, type their address; they may not show up by '
        'themselves under "Network". Tailscale must be on there. Shares: {shares}.'
    ),
}
# Said once the shares are set up, by how they are shared.
SHARED_ON = {
    'lan': 'Shared folders: shared on your home network, opened as {user}; an existing password stays as it was.',
    'tailnet': 'Shared folders: shared through Tailscale, opened as {user}; an existing password stays as it was.',
}


def how_to_open(mode, ip, user, shares):
    """What to type on another computer to open the shares. Windows never lists them
    under "Network" by itself: it finds servers there with WS-Discovery and the old
    NetBIOS browsing, which this Samba does not offer (disable netbios); a Mac or Linux
    lists them only when the server's avahi announces them. Typing the address always works."""
    where = ip if mode == 'lan' else '100.x.y.z'
    first = next(iter(shares))
    lines = [
        filled(HOW_TO_OPEN[mode], shares=listed([as_given(name) for name in shares])),
        f'  Windows: in File Explorer\'s address bar type  \\\\{where}\\{first}  (to keep it, right-click '
        '"This PC", "Map network drive").',
        f'  Mac: in Finder choose Go, "Connect to Server", type  smb://{where}/{first}  and choose "Registered User".',
        f'  Linux: in the file manager press Ctrl+L and type  smb://{where}/{first}',
        f'  Chromebook: in Files choose More (\u22ee), Services, "SMB file share", and type  \\\\{where}\\{first}',
        f'  Sign in as {user} with the shared folders\' password chosen in setup.',
    ]
    if mode != 'lan':
        lines.append(
            "  Put the server's Tailscale address in place of 100.x.y.z: on the server,  tailscale ip -4  shows it."
        )
    return lines


# Whether Samba was switched on before NekoServer switched it on: the uninstaller then
# switches it off again only when it was not (an uninstall leaves Samba as it found it).
SERVICE_BEFORE = '/etc/samba/nekoserver-samba-before.json'


def service_state(unit, run=subprocess.run):
    """(switched on at startup, running now) of a unit; both False when it is not installed."""
    shown = run(
        ['systemctl', 'show', unit, '-p', 'LoadState', '-p', 'UnitFileState', '-p', 'ActiveState'],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    ).stdout
    state = {key: value for key, _, value in (line.partition('=') for line in shown.splitlines() if '=' in line)}
    loaded = state.get('LoadState') == 'loaded'
    return (
        loaded and state.get('UnitFileState') in ('enabled', 'enabled-runtime'),
        loaded and state.get('ActiveState') in ('active', 'activating', 'reloading'),
    )


def remember_service(unit, managed, record=None, run=subprocess.run):
    """Written once, before the first setup of the shares (before Samba is installed or
    switched on). A server whose shares are already NekoServer's (set up by a release from
    before this record) gets none: then the uninstaller decides from smb.conf."""
    record = Path(record or SERVICE_BEFORE)
    if record.exists() or Path(managed).exists():
        return
    enabled, active = service_state(unit, run)
    atomic_write(
        record,
        json.dumps({'format': 'neko-samba-before-v1', 'unit': unit, 'enabled': enabled, 'active': active}) + '\n',
        0o644,
    )


# The Samba accounts NekoServer created itself, one per line.
CREATED_ACCOUNTS = '/etc/samba/nekoserver-accounts'


def created_accounts(path=CREATED_ACCOUNTS):
    try:
        return [
            line.strip() for line in Path(path).read_text().splitlines() if line.strip() and not line.startswith('#')
        ]
    except OSError:
        return []


def remember_account(user, path=CREATED_ACCOUNTS):
    known = created_accounts(path)
    if user not in known:
        atomic_write(
            Path(path),
            MANAGED_HEADER
            + ': Samba accounts it created (the uninstaller removes only these)\n'
            + ''.join(a + '\n' for a in [*known, user]),
            0o600,
        )


def unmanaged_config(main, family, log):
    """smb.conf exists and is not NekoServer's. The package's untouched example (Samba
    installed before NekoServer, with smbclient say, or the example put back by the
    uninstaller) is nobody's settings: set aside, as the bootstrap does for a package it
    installs itself. Anything else is someone's and stops setup."""
    if family.packaged_example(str(main)):
        aside = main.with_name('smb.conf.packaged')
        main.replace(aside)
        log(f"Samba: {main} was only the example that comes with Samba. Setup moved it to {aside}.")
        return
    raise RuntimeError(
        'Samba on this server already has settings of its own (/etc/samba/smb.conf), so setup leaves them as they are and the '
        "shared folders are not set up. If you don't use Samba for anything else, move that file away with  sudo mv "
        '/etc/samba/smb.conf /etc/samba/smb.conf.mine , then run setup again. To keep your own shares too, add the line\n'
        '   include = /etc/samba/nekoserver.conf\nto the [global] section of your smb.conf, then run setup again. Setup then '
        'does not change your file.'
    )
