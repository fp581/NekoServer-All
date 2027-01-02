"""A stand-in for the Postgres in an app's Compose project, for the tests that put a database back
(immich_restore.py, nextcloud_anew.py). It can stop the computer after any command."""

import re
import subprocess


class PowerCut(BaseException):
    """The computer stops: nothing in the code under test may catch it and go on."""


class FakePostgres:
    """The database container of an app: {database: how many tables}, and what psql does to them.
    Every other command given to Docker Compose is noted in `others`, and works."""

    def __init__(self, name='immich'):
        self.databases = {'postgres': 0, name: 0}
        self.owners = {}
        self.others = []
        self.loaded = b''
        self.calls = 0
        self.cut_at = None
        self.refuses_the_copy = False
        self.people = 0  # who use the app besides setup (nextcloud_anew.USED)

    def __call__(self, argv, stdin=None, **kwargs):
        said = b''
        if 'psql' in argv:
            database = argv[argv.index('-d') + 1]
            commands = [argv[n + 1] for n, word in enumerate(argv) if word == '-c']
            try:
                said = '\n'.join(filter(None, (self.command(sql, database) for sql in commands))).encode()
                if not commands:
                    self.load(database, stdin.read())
            except ValueError as exc:
                return subprocess.CompletedProcess(argv, 3, b'', f'ERROR:  {exc}'.encode())
        else:
            self.others.append(' '.join(argv))
        self.calls += 1
        if self.calls == self.cut_at:
            raise PowerCut
        return subprocess.CompletedProcess(argv, 0, said, b'')

    def load(self, database, sql):
        if self.refuses_the_copy:
            raise ValueError('type "vector" does not exist')
        self.loaded = sql
        self.databases[database] = sql.count(b'CREATE TABLE')

    def command(self, sql, database):
        if sql.startswith('SELECT datname'):
            return '\n'.join(self.databases)
        if sql.startswith('SELECT (SELECT count'):
            return str(self.people)
        if sql.startswith('SELECT count'):
            return str(self.databases[database])
        if made := re.fullmatch(r'CREATE DATABASE (\w+)(?: OWNER "(\w+)")?', sql):
            self.databases[made[1]] = 0
            self.owners[made[1]] = made[2]
        elif dropped := re.fullmatch(r'DROP DATABASE IF EXISTS (\w+)', sql):
            self.databases.pop(dropped[1], None)
        elif renamed := re.fullmatch(r'ALTER DATABASE (\w+) RENAME TO (\w+)', sql):
            if renamed[2] in self.databases:
                raise ValueError(f'database "{renamed[2]}" already exists')
            self.databases[renamed[2]] = self.databases.pop(renamed[1])
        else:
            raise AssertionError(sql)
        return ''
