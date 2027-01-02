"""An app's database put back from a copy (pg_dump's plain SQL), into the Postgres of its own
Compose project: Immich's (immich_restore.py) and Nextcloud's (nextcloud_anew.py).

The copy is loaded into a database of its own beside the app's, which it replaces only once it
loaded without an error. The two steps are apart, so a run cut off in either is finished by the
next one. The app itself must not run meanwhile."""

import subprocess
from typing import Callable, NamedTuple

from neko_common import checked_run
from nextcloud_restore import STOP_ON_ERROR, database_started
from translatable import filled, technical

SERVICE = 'database'  # its name in both Compose files
EVERYWHERE = 'postgres'  # the database every Postgres has: where the others are made and renamed
START_SECONDS, ASK_SECONDS, LOAD_SECONDS = 1800, 300, 6 * 3600
NOT_LOADED = 'the copy of its database did not load. What the database said: {said}'
COPY_CHANGED = 'the copy of its database does not match its checksum, so it is damaged or was changed'
EMPTY_COPY = 'the copy of its database holds nothing'


class Postgres(NamedTuple):
    """The app's Postgres. `base`: its docker compose command; `user`: its administrator;
    `name`: the app's database."""

    base: list
    user: str
    name: str
    run: Callable = subprocess.run

    @property
    def beside(self):
        return f'{self.name}_restoring'

    @property
    def before(self):
        return f'{self.name}_before'

    def start(self, app):
        """The database's container started, and nothing else of the app."""
        what = filled("{app}'s database (docker compose up)", app=app)
        checked_run([*self.base, 'up', '-d', '--wait', SERVICE], START_SECONDS, what)
        database_started(self.base, self.run, self.user)

    def psql(self, database, args, seconds=ASK_SECONDS, rows=None, user=None):
        """psql in the database's container, stopped at the first error; what it printed."""
        argv = [*self.base, 'exec', '-T', SERVICE, 'psql', '-U', user or self.user, '-d', database]
        argv += ['-v', STOP_ON_ERROR, *args]
        done = self.run(argv, stdin=rows or subprocess.DEVNULL, capture_output=True, timeout=seconds, check=False)
        if done.returncode:
            said = (done.stderr or b'').decode(errors='replace').strip().splitlines()[-1:] or ['no details']
            raise RuntimeError(filled(NOT_LOADED, said=technical(said[0])))
        return done.stdout.decode(errors='replace').strip()

    def asked(self, *sql):
        """What Postgres answers to these commands, each on its own."""
        return self.psql(EVERYWHERE, ['-At', *commands(sql)]).split()

    def databases(self):
        return self.asked('SELECT datname FROM pg_database')

    def tables(self, database):
        """How many tables of the app's own the database holds: none in one no app has used."""
        counted = "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
        return int(self.psql(database, ['-At', *commands([counted])]))

    def load_beside(self, sql, owner=None):
        """The copy (the file `sql`) loaded into a new database beside the app's, all of it or
        nothing. `owner`: the account the app signs in with, when it is not the administrator."""
        belongs = f' OWNER "{owner}"' if owner else ''
        self.asked(f'DROP DATABASE IF EXISTS {self.beside}', f'CREATE DATABASE {self.beside}{belongs}')
        with sql.open('rb') as rows:
            self.psql(self.beside, ['-q', '--single-transaction'], LOAD_SECONDS, rows, owner)
        if not self.tables(self.beside):
            raise RuntimeError(EMPTY_COPY)

    def put_in_place(self):
        """The loaded database takes the name of the app's, both renames together or neither. Run
        again after a power cut, it does what is left."""
        if self.beside in self.databases():
            renames = (
                f'ALTER DATABASE {self.name} RENAME TO {self.before}',
                f'ALTER DATABASE {self.beside} RENAME TO {self.name}',
            )
            self.psql(EVERYWHERE, ['--single-transaction', *commands(renames)])
        self.asked(f'DROP DATABASE IF EXISTS {self.before}')


def commands(sql):
    return [part for command in sql for part in ('-c', command)]
