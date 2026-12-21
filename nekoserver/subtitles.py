"""Which languages the automatic subtitles are found in (SUBTITLES.md).

The rule (the owner's decision D3 of plans/subtitles-2.0-plan.md): the server's own
language, then English. The server's language is Linux's language setting (LANG in
/etc/locale.conf or /etc/default/locale); when that is English or not set, it is the
language of the time zone's country (ZONE_LANGUAGES), so a server in Israel gets Hebrew.
The result is saved in the settings as "languages" under "subtitles", where the owner can
change it; a saved list is used as it is.
"""

import re
from pathlib import Path

from neko_common import SUBTITLES, host_timezone, listed

ENGLISH = 'en'
# The languages NekoServer can choose, by their two-letter code (ISO 639-1, the codes
# Bazarr's own list uses), with the name the setup log says.
LANGUAGE_NAMES = {
    'ar': 'Arabic',
    'bg': 'Bulgarian',
    'cs': 'Czech',
    'da': 'Danish',
    'de': 'German',
    'el': 'Greek',
    'en': 'English',
    'es': 'Spanish',
    'et': 'Estonian',
    'fa': 'Persian',
    'fi': 'Finnish',
    'fr': 'French',
    'he': 'Hebrew',
    'hr': 'Croatian',
    'hu': 'Hungarian',
    'id': 'Indonesian',
    'is': 'Icelandic',
    'it': 'Italian',
    'ja': 'Japanese',
    'ko': 'Korean',
    'lt': 'Lithuanian',
    'lv': 'Latvian',
    'ms': 'Malay',
    'nl': 'Dutch',
    'no': 'Norwegian',
    'pl': 'Polish',
    'pt': 'Portuguese',
    'ro': 'Romanian',
    'ru': 'Russian',
    'sk': 'Slovak',
    'sl': 'Slovenian',
    'sr': 'Serbian',
    'sv': 'Swedish',
    'th': 'Thai',
    'tr': 'Turkish',
    'uk': 'Ukrainian',
    'vi': 'Vietnamese',
    'zh': 'Chinese',
}
# The language of each time zone's country, for a server whose Linux language is English
# or not set. A zone not listed (and every English-speaking country's) adds nothing.
ZONE_LANGUAGES = {
    'Asia/Jerusalem': 'he',
    'Asia/Tel_Aviv': 'he',
    'Israel': 'he',
    'Europe/Amsterdam': 'nl',
    'Europe/Athens': 'el',
    'Europe/Belgrade': 'sr',
    'Europe/Berlin': 'de',
    'Europe/Bratislava': 'sk',
    'Europe/Bucharest': 'ro',
    'Europe/Budapest': 'hu',
    'Europe/Copenhagen': 'da',
    'Europe/Helsinki': 'fi',
    'Europe/Istanbul': 'tr',
    'Europe/Kiev': 'uk',
    'Europe/Kyiv': 'uk',
    'Europe/Lisbon': 'pt',
    'Europe/Ljubljana': 'sl',
    'Europe/Madrid': 'es',
    'Europe/Moscow': 'ru',
    'Europe/Oslo': 'no',
    'Europe/Paris': 'fr',
    'Europe/Prague': 'cs',
    'Europe/Riga': 'lv',
    'Europe/Rome': 'it',
    'Europe/Sofia': 'bg',
    'Europe/Stockholm': 'sv',
    'Europe/Tallinn': 'et',
    'Europe/Vienna': 'de',
    'Europe/Vilnius': 'lt',
    'Europe/Warsaw': 'pl',
    'Europe/Zagreb': 'hr',
    'Europe/Zurich': 'de',
    'Atlantic/Reykjavik': 'is',
    'America/Argentina/Buenos_Aires': 'es',
    'America/Bogota': 'es',
    'America/Buenos_Aires': 'es',
    'America/Caracas': 'es',
    'America/Lima': 'es',
    'America/Mexico_City': 'es',
    'America/Santiago': 'es',
    'America/Sao_Paulo': 'pt',
    'Asia/Bangkok': 'th',
    'Asia/Ho_Chi_Minh': 'vi',
    'Asia/Jakarta': 'id',
    'Asia/Kuala_Lumpur': 'ms',
    'Asia/Riyadh': 'ar',
    'Asia/Seoul': 'ko',
    'Asia/Shanghai': 'zh',
    'Asia/Taipei': 'zh',
    'Asia/Tehran': 'fa',
    'Asia/Tokyo': 'ja',
    'Africa/Cairo': 'ar',
}
# An old code Linux may still give for a language: the code the table uses for it.
OLD_CODES = {'iw': 'he'}
# Where Linux keeps its language setting: Arch and Fedora, then Debian and Ubuntu.
LOCALE_FILES = (Path('/etc/locale.conf'), Path('/etc/default/locale'))
LANG_LINE = re.compile(r'LANG=["\']?([a-z]{2,3})(?:[_.@][^"\'\s]*)?["\']?')
# The most languages one profile is given (each one is searched for separately).
MOST_LANGUAGES = 5
WRONG_SETTING = (
    'The subtitle languages in the settings file ("languages" under "subtitles") must be a list of one to '
    '{most} language codes that NekoServer knows, such as ["he", "en"]. It is now: {value}. Fix that line, '
    "or take it out to use the server's own language and English. The codes NekoServer knows: {known}."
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
            WRONG_SETTING.format(most=MOST_LANGUAGES, value=repr(value)[:200], known=', '.join(LANGUAGE_NAMES))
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
