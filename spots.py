"""Who was seen at which second of a title. An X-Ray server and the shared list at xraydb.com both keep it this way.

A spot is one second of a title, in a video of one length: another cut has other times. One look is enough to show its names. Whoever stops there
later looks again in the background, and from then on a name needs half of the homes that looked, so a wrong one is soon gone. All that is kept
are names, seconds, and for each look a mark that tells two homes apart in that one title and leads to nobody.
"""

import collections, contextlib, functools, json, sqlite3, threading, unicodedata

# so many seconds apart is the same spot, and by so many the length of the same video may differ
CLOSE, CUT = 0.75, 2
HOMES, MOST = 12, 6000  # the last looks at a spot, and the spots of one title


@functools.lru_cache(20000)
def plain(name):
    """The same person is written in different ways: with or without an accent, a comma or a full stop."""
    return "".join(c for c in unicodedata.normalize("NFD", name) if c.isalnum()).lower()


def there(looks):
    """Whom at least half of the homes saw. If it is exactly half, the last look decides: it is the check."""
    votes, seen = {}, []
    for seen in looks.values():
        # one vote from each home
        for k, n in {plain(n): n for n in seen}.items():
            votes.setdefault(k, [n, 0])[1] += 1
    last = {plain(n) for n in seen}
    return sorted(n for k, (n, v) in votes.items() if 2 * v > len(looks) or 2 * v == len(looks) and k in last)


def cant_tell(listed, people, faces, known):
    """Whom of those on the list this server can't rule out: it has no photo of them, and there are faces left without a name."""
    named, known = {plain(n) for n in people}, {plain(n) for n in known}
    return [n for n in listed if plain(n) not in named and plain(n) not in known][
        : max(0, faces - len(named))
    ]


def near(spots, length, second):
    """The spot there, or None."""
    return min(
        (s for s in spots if abs(s[1] - second) <= CLOSE and abs(s[0] - length) <= CUT),
        key=lambda s: abs(s[1] - second),
        default=None,
    )


def together(own, others):
    """Two lists as Spots.of() gives them, as one. Where both have the same spot, more homes win, else the own one: it is the last check."""
    at, out = collections.defaultdict(list), []
    for s in own:
        at[int(s[1])].append(s)
    for s in others:
        same = near([o for k in (-1, 0, 1) for o in at.get(int(s[1]) + k, [])], s[0], s[1])
        if same and s[3] <= same[3]:
            continue
        if same:
            at[int(same[1])].remove(same)
        out.append(s)
    return sorted(out + [s for rows in at.values() for s in rows], key=lambda s: s[1])


class Book:
    """An SQLite file for several threads."""

    def __init__(self, path, tables):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.executescript("PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL;" + tables)

    def ask(self, sql, *values):
        with self.lock:
            return self.db.execute(sql, values).fetchall()

    @contextlib.contextmanager
    def change(self):
        """Reads and writes in one piece, also for another program that has the same file open."""
        with self.lock:
            if self.db.in_transaction:
                yield
                return
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")


class Spots:
    TABLES = """CREATE TABLE IF NOT EXISTS spots(id INTEGER PRIMARY KEY, title TEXT NOT NULL, length INT NOT NULL, second REAL NOT NULL, faces INT NOT NULL, looks TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS spots_at ON spots(title, second);"""

    def __init__(self, book, table="spots"):
        self.book, self.ask, self.table = book, book.ask, table

    def look(self, title, length, second, sure, home, maybe=(), faces=0, full=True, note=False):
        """Somebody looked there and saw these people for sure and perhaps those. faces: how many faces there were. full: that server knew the
        whole cast, so whoever it didn't see isn't there. note: remember it even if nobody was there. True if the spot is new or changed.
        """
        with self.book.change():
            row = self.ask(
                f"SELECT id, looks FROM {self.table} WHERE title = ? AND second BETWEEN ? AND ? AND ABS(length - ?) <= ? ORDER BY ABS(second - ?), ABS(length - ?) LIMIT 1",
                title,
                second - CLOSE,
                second + CLOSE,
                length,
                CUT,
                second,
                length,
            )
            if not row:
                if (
                    not sure
                    and not (note and full)
                    or self.ask(f"SELECT COUNT(*) FROM {self.table} WHERE title = ?", title)[0][0] >= MOST
                ):
                    return False
                self.ask(
                    f"INSERT INTO {self.table}(title, length, second, faces, looks) VALUES (?, ?, ?, ?, ?)",
                    title,
                    length,
                    second,
                    faces,
                    json.dumps({home: list(sure)}, ensure_ascii=False),
                )
                return True
            looks = json.loads(row[0][1])
            known = {plain(n) for n in there(looks)}
            seen = list(sure) + [n for n in maybe if plain(n) in known]
            # it can't tell that somebody isn't there
            if not full and known - {plain(n) for n in seen}:
                return False
            # the last look of this home counts, and it is the newest
            looks.pop(home, None)
            looks[home] = seen
            while len(looks) > HOMES:
                looks.pop(next(iter(looks)))
            self.ask(
                f"UPDATE {self.table} SET faces = ?, looks = ? WHERE id = ?",
                faces,
                json.dumps(looks, ensure_ascii=False),
                row[0][0],
            )
            return True

    def of(self, title):
        """[[length of the video, second, [names], how many homes looked, how many faces there were]] in order. No names: somebody checked, and nobody was there."""
        # one after another: together they can be big
        with self.book.lock:
            return self.told(
                self.book.db.execute(
                    f"SELECT length, second, looks, faces FROM {self.table} WHERE title = ? ORDER BY second",
                    (title,),
                )
            )

    def at(self, title, length, second):
        """The one spot there as of() gives it, or None."""
        return next(
            iter(
                self.told(
                    self.ask(
                        f"SELECT length, second, looks, faces FROM {self.table} WHERE title = ? AND second BETWEEN ? AND ? AND ABS(length - ?) <= ? ORDER BY ABS(second - ?) LIMIT 1",
                        title,
                        second - CLOSE,
                        second + CLOSE,
                        length,
                        CUT,
                        second,
                    )
                )
            ),
            None,
        )

    def told(self, rows):
        return [
            [length, second, there(looks), len(looks), faces]
            for length, second, looks, faces in ((l, s, json.loads(k), f) for l, s, k, f in rows)
        ]

    def strike(self, title, length, second, name, around):
        """Takes a name out of every look around there, because people said that's not them. [(length, second, faces, [names that are left])] of what changed."""
        out, wrong = [], plain(name)
        with self.book.change():
            for key, l, s, faces, looks in self.ask(
                f"SELECT id, length, second, faces, looks FROM {self.table} WHERE title = ? AND second BETWEEN ? AND ? AND ABS(length - ?) <= ?",
                title,
                second - around,
                second + around,
                length,
                CUT,
            ):
                looks = json.loads(looks)
                if not any(plain(n) == wrong for seen in looks.values() for n in seen):
                    continue
                looks = {home: [n for n in seen if plain(n) != wrong] for home, seen in looks.items()}
                out.append((l, s, faces, there(looks)))
                self.ask(
                    f"UPDATE {self.table} SET looks = ? WHERE id = ?",
                    json.dumps(looks, ensure_ascii=False),
                    key,
                )
        return out

    def without(self, title, home):
        """Takes back every look of this home at a title. How many there were."""
        n = 0
        with self.book.change():
            for key, looks in self.ask(f"SELECT id, looks FROM {self.table} WHERE title = ?", title):
                looks = json.loads(looks)
                if home not in looks:
                    continue
                del looks[home]
                n += 1
                if looks:
                    self.ask(
                        f"UPDATE {self.table} SET looks = ? WHERE id = ?",
                        json.dumps(looks, ensure_ascii=False),
                        key,
                    )
                else:
                    self.ask(f"DELETE FROM {self.table} WHERE id = ?", key)
        return n

    def titles(self):
        return [t for t, in self.ask(f"SELECT DISTINCT title FROM {self.table}")]

    def count(self):
        return self.ask(f"SELECT COUNT(*) FROM {self.table}")[0][0]
