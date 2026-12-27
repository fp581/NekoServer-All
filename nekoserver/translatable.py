"""Words for people, written so that each sentence can be translated later as one whole
(WRITING.md, "Writing for translation", which shows each helper with an example). The same helpers as the dashboard's and the setup window's ("words for
people" in dashboard/app.js), for the terminal, the reports and the pages setup makes.

Only the standard library: setup, the root jobs and the recovery tools can all import it.
LANGUAGE is the one place the language is set; English is the only one today."""

import re

LANGUAGE = 'en'
# Each language's writing direction. A value marked technical() or as_given() is set apart
# by Unicode's invisible isolates, only in a sentence that reads right to left.
DIRECTIONS = {'en': 'ltr'}
# A value's place in a sentence: '{name}'.
MARK = re.compile(r'\{(\w+)\}')


def english_plural(n):
    """English's plural forms (CLDR): "one" for exactly 1, "other" for anything else."""
    return 'one' if n == 1 else 'other'


# Each language's rule: a number in, the name of its form out ("zero", "one", "two", "few",
# "many" or "other", the names Intl.PluralRules gives in the pages). A translation adds its
# language's rule here.
PLURAL_RULES = {'en': english_plural}
# How each language says a list (listed()): the words between the items, and before the last.
LIST_WORDS = {'en': {'and': (', ', ' and '), 'or': (', ', ' or '), 'plain': (', ', ', ')}}


class Technical(str):
    """A value never translated and always read left to right: a command, a path, an
    address, a serial number, a setting's name, an error code."""

    isolates = ('\u2066', '\u2069')  # left to right, whatever is around it


class Given(str):
    """A name a person or another app gave (a drive's label, a folder, an app's own name, a
    family member): shown as it was given, in the direction it is written in."""

    isolates = ('\u2068', '\u2069')  # in the direction of its own first letters


def technical(value):
    """`value` marked as technical. As a string it is unchanged."""
    return Technical(value)


def as_given(value):
    """`value` marked as a name someone gave. As a string it is unchanged."""
    return Given(value)


def plain_value(value):
    """A value as text in a sentence. A marked one is set apart by the isolates only when the
    language reads right to left: left to right, it needs none."""
    if not isinstance(value, (Technical, Given)) or DIRECTIONS[LANGUAGE] == 'ltr':
        return str(value)
    start, end = value.isolates
    return f'{start}{value}{end}'


def filled(sentence, **named):
    """`sentence` with its named values put in: filled('Back up {folder}', folder='Photos').
    A mark that `named` does not name stays as it is."""
    return MARK.sub(lambda mark: plain_value(named[mark[1]]) if mark[1] in named else mark[0], sentence)


def counted(n, forms, **named):
    """A sentence about a number, in the form the language's plural rules choose for it. Each
    form is a whole sentence, '{count}' standing for the number:
    counted(2, {'one': '{count} backup failed', 'other': '{count} backups failed'}).
    English has "one" and "other"; "other" stands in for any form `forms` does not give.
    `named`: the sentence's other values, and `count` too, to show the number some other
    way than as it is (number(n), say)."""
    form = forms.get(PLURAL_RULES[LANGUAGE](n), forms['other'])
    return filled(form, **{'count': n, **named})


def listed(items, how='and'):
    """A list as the language says it: listed(['A', 'B', 'C']) is "A, B and C"; with 'or',
    "A, B or C"; 'plain' is a list that is not part of a sentence: "A, B, C"."""
    between, last = LIST_WORDS[LANGUAGE][how]
    shown = [plain_value(item) for item in items]
    if len(shown) < 2:
        return ''.join(shown)
    return between.join(shown[:-1]) + last + shown[-1]


def number(n):
    """A whole number with the language's thousands separator: 12,345."""
    return f'{n:,}'


# A size: its units above the byte, each 1000 times the one before, as a drive's box counts.
SIZE_UNITS = ('KB', 'MB', 'GB', 'TB', 'PB')
BYTES = {'one': '{count} byte', 'other': '{count} bytes'}


def size_words(count):
    """A number of bytes as the box of a drive says it: "500 GB", "2.0 TB" (1 KB is 1000
    bytes). The one form of a size, for every text a person sees: the dashboard (`bytes` in
    dashboard/app.js) and the runtime (`size_words` in runtime/src/nest/mod.rs) round the
    same way. None, a size that could not be read, is "0 bytes"."""
    left = int(count or 0)
    if left < 1000:
        return counted(left, BYTES)
    for unit in SIZE_UNITS:
        left /= 1000
        if left < 1000 or unit == SIZE_UNITS[-1]:
            break
    return f'{left:.0f} {unit}' if left >= 100 else f'{left:.1f} {unit}'
