"""What the server saves, all in one SQLite file: who plays in a title, and which people were found at which second (spots.py). No pictures, no
faces, nothing about who asked, no times of day."""

import json, time, uses
from spots import Book, Spots

DAY, TITLES = 86400, 20000
today = lambda: int(time.time() // DAY)


class Store(Book):
    def __init__(self, path):
        super().__init__(
            path,
            """CREATE TABLE IF NOT EXISTS titles(id TEXT PRIMARY KEY, found TEXT NOT NULL, until INT NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS portraits(name TEXT PRIMARY KEY, found TEXT NOT NULL, until INT NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS own(name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS unsent(title TEXT PRIMARY KEY) WITHOUT ROWID;"""
            + uses.TABLE
            + Spots.TABLES,
        )
        self.spots = Spots(self)
        self.tidy()

    def tidy(self):
        """Old notes go; what is still needed is read again."""
        # nobody can fill the disk
        self.ask(
            "DELETE FROM titles WHERE id IN (SELECT id FROM titles ORDER BY until LIMIT MAX(0, (SELECT COUNT(*) FROM titles) - ?))",
            TITLES,
        )
        self.ask("DELETE FROM titles WHERE until < ?", today())
        self.ask("DELETE FROM portraits WHERE until < ?", today())

    # Notes for some days: the cast of a title, where the portrait of an actor is. None if there is no fresh one.
    def note(self, table, key):
        row = self.ask(
            f"SELECT found FROM {table} WHERE {'id' if table == 'titles' else 'name'} = ? AND until >= ?",
            key,
            today(),
        )
        return json.loads(row[0][0]) if row else None

    def keep(self, table, key, found, days):
        self.ask(
            f"INSERT OR REPLACE INTO {table} VALUES (?, ?, ?)",
            key,
            json.dumps(found, ensure_ascii=False),
            today() + days,
        )

    def noted(self, table, key, look, days, empty=1):
        """A note, looked up and written down first if there is none. empty: for so many days if nothing was found."""
        found = self.note(table, key)
        if found is None:
            found = look()
            self.keep(table, key, found, days if found else empty)
        return found

    # What belongs to this server alone, such as its key for the shared list.
    def own(self, name):
        row = self.ask("SELECT value FROM own WHERE name = ?", name)
        return row[0][0] if row else None

    def set_own(self, name, value):
        (
            self.ask("INSERT OR REPLACE INTO own VALUES (?, ?)", name, value)
            if value
            else self.ask("DELETE FROM own WHERE name = ?", name)
        )

    def counts(self):
        return dict(
            titles=self.ask("SELECT COUNT(*) FROM titles WHERE id NOT LIKE '% %'")[0][0],
            seen=self.spots.count(),
        )
