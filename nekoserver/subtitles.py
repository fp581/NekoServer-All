"""Which languages the automatic subtitles are found in (SUBTITLES.md).

The rule (the owner's decision D3 of plans/subtitles-2.0-plan.md): the server's own
language, then English. The server's language is Linux's language setting (LANG in
/etc/locale.conf or /etc/default/locale); when that is English or not set, it is the
language of the time zone's country (ZONE_LANGUAGES), so a server in Israel gets Hebrew.
The result is saved in the settings as "languages" under "subtitles", where the owner can
change it; a saved list is used as it is.
"""

import json
import re
from pathlib import Path

from neko_common import SUBTITLES, host_timezone
from translatable import filled, listed, number, technical

ENGLISH = 'en'
# The languages NekoServer can choose and the language of each time zone's country: a
# table kept as data (subtitle-languages.json), checked as it is read.
TABLE_FILE = Path(__file__).resolve().parent / 'subtitle-languages.json'
CODE = re.compile(r'[a-z]{2}')


def language_table(path=TABLE_FILE):
    """({code: name}, {time zone: code}) from the table, every code checked."""
    table = json.loads(path.read_text(encoding='utf-8'))
    names, zones = table['names'], table['zones']
    if not all(CODE.fullmatch(code) and isinstance(name, str) for code, name in names.items()):
        raise RuntimeError(
            filled('{file}: every language needs a two-letter code and a name.', file=technical(path.name))
        )
    if not set(zones.values()) <= set(names):
        raise RuntimeError(
            filled('{file}: a time zone names a language the table does not have.', file=technical(path.name))
        )
    return names, zones


LANGUAGE_NAMES, ZONE_LANGUAGES = language_table()
# An old code Linux may still give for a language: the code the table uses for it.
OLD_CODES = {'iw': 'he'}
# Where Linux keeps its language setting: Arch and Fedora, then Debian and Ubuntu.
LOCALE_FILES = (Path('/etc/locale.conf'), Path('/etc/default/locale'))
LANG_LINE = re.compile(r'LANG=["\']?([a-z]{2,3})(?:[_.@][^"\'\s]*)?["\']?')
# The most languages one profile is given (each one is searched for separately).
MOST_LANGUAGES = 5
WRONG_SETTING = (
    'The subtitle languages in the settings file ({setting}) are not a list NekoServer can use: {value}. '
    'Setup stops here until the line is fixed. Write one to {most} language codes NekoServer knows, such as '
    '{example}, or take the line out to use the server\'s own language and English. The codes NekoServer '
    'knows: {known}.'
)


def locale_language(files=LOCALE_FILES):
    """The language of Linux's language setting (its two-letter code), or None when it is
    not set, cannot be read, or is one NekoServer does not know."""
    for path in files:
        try:
            text = path.read_text(encoding='utf-8', errors='replace')[:4096]
        except OSError:
            continue
        for line in text.splitlines():
            found = LANG_LINE.fullmatch(line.strip())
            if found:
                code = OLD_CODES.get(found.group(1), found.group(1))
                return code if code in LANGUAGE_NAMES else None
    return None


def server_language(config, files=LOCALE_FILES):
    """The server's own language: Linux's language setting, else (English or not set)
    the time zone's country's, else English."""
    spoken = locale_language(files)
    if spoken and spoken != ENGLISH:
        return spoken
    try:
        zone = host_timezone(config)
    except RuntimeError:  # a time zone the settings name wrongly: the setup checks say so
        zone = None
    return ZONE_LANGUAGES.get(zone, ENGLISH)


def saved_languages(config):
    """The languages saved in the settings, checked, or None when none are saved."""
    section = config.get(SUBTITLES)
    value = section.get('languages') if isinstance(section, dict) else None
    if value is None:
        return None
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= MOST_LANGUAGES
        or len(set(value)) != len(value)
        or any(code not in LANGUAGE_NAMES for code in value)
    ):
        raise RuntimeError(
            filled(
                WRONG_SETTING,
                setting=technical('subtitles.languages'),
                value=technical(repr(value)[:200]),
                most=number(MOST_LANGUAGES),
                example=technical('["he", "en"]'),
                known=listed([technical(code) for code in LANGUAGE_NAMES], 'plain'),
            )
        )
    return list(value)


def subtitle_languages(config, files=LOCALE_FILES):
    """The languages subtitles are found in, first one first: the saved ones, else the
    server's own language and English."""
    saved = saved_languages(config)
    if saved is not None:
        return saved
    return list(dict.fromkeys((server_language(config, files), ENGLISH)))


def remember_languages(config, files=LOCALE_FILES):
    """The languages saved in the settings (`config`, changed in place) when none are yet;
    True when they were saved now, so the caller writes the settings file."""
    if saved_languages(config) is not None:
        return False
    section = config.get(SUBTITLES)
    if not isinstance(section, dict):
        section = config[SUBTITLES] = {}
    section['languages'] = subtitle_languages(config, files)
    return True


def languages_said(codes):
    """The languages by name, as a sentence says them: "Hebrew and English"."""
    return listed([LANGUAGE_NAMES[code] for code in codes])
