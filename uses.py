"""How many homes use which app (KEY can have one key for each), and what goes wrong in it, such as black pictures. The homes are only in memory, scrambled, and
gone the next day; the file only gets the numbers. To see them:  docker compose exec xray python uses.py  or /health with the key of the app; the first key in KEY sees all of them.
"""

import collections, hashlib, os, secrets, sqlite3, threading, time

TABLE = "CREATE TABLE IF NOT EXISTS apps(name TEXT NOT NULL, day INT NOT NULL, homes INT NOT NULL, questions INT NOT NULL, PRIMARY KEY(name, day)) WITHOUT ROWID;\
    CREATE TABLE IF NOT EXISTS app_pictures(name TEXT NOT NULL, day INT NOT NULL, pictures INT NOT NULL, found INT NOT NULL, PRIMARY KEY(name, day)) WITHOUT ROWID;\
    CREATE TABLE IF NOT EXISTS app_trouble(name TEXT NOT NULL, day INT NOT NULL, what TEXT NOT NULL, times INT NOT NULL, PRIMARY KEY(name, day, what)) WITHOUT ROWID;"
TROUBLE = (
    "SELECT name, what, SUM(times) FROM app_trouble WHERE day > ? GROUP BY name, what ORDER BY 3 DESC, 2"
)
KEEP, WEEK = 400, 7  # days


class Uses:
    def __init__(self, ask):
        self.ask, self.lock = ask, threading.Lock()
        self.new(0)

    def new(self, day):
        self.day, self.homes, self.asked, self.pictures, self.found, self.wrong, self.salt = (
            day,
            collections.defaultdict(set),
            collections.Counter(),
            collections.Counter(),
            collections.Counter(),
            collections.Counter(),
            secrets.token_bytes(16),
        )

    def count(self, app, home):
        day = int(time.time() // 86400)
        with self.lock:
            if day != self.day:
                self.write()
                self.new(day)
            self.homes[app].add(hashlib.sha256(self.salt + home.encode()).digest()[:8])
            self.asked[app] += 1

    def looked(self, app, found):
        with self.lock:
            self.pictures[app] += 1
            self.found[app] += bool(found)

    def trouble(self, app, *what):
        """What went wrong with a question or a picture, in a few words. They are always the server's own, never something out of the question."""
        with self.lock:
            self.wrong.update((app, w) for w in what)

    def write(self):
        for app, homes in self.homes.items():
            self.ask(
                "INSERT INTO apps VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET homes = MAX(homes, excluded.homes), questions = questions + excluded.questions",
                app,
                self.day,
                len(homes),
                self.asked[app],
            )
        for app, n in self.pictures.items():
            self.ask(
                "INSERT INTO app_pictures VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET pictures = pictures + excluded.pictures, found = found + excluded.found",
                app,
                self.day,
                n,
                self.found[app],
            )
        for (app, what), n in self.wrong.items():
            self.ask(
                "INSERT INTO app_trouble VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET times = times + excluded.times",
                app,
                self.day,
                what,
                n,
            )
        # they are in the file now, so nothing is lost or counted twice after a restart. The homes are scrambled anew then, so there the higher number stays
        self.asked.clear()
        self.pictures.clear()
        self.found.clear()
        self.wrong.clear()
        for table in ("apps", "app_pictures", "app_trouble"):
            self.ask(f"DELETE FROM {table} WHERE day < ?", self.day - KEEP)

    def told(self, app=None):
        """{app: {today: {homes, pictures, found}, week: {pictures, found, trouble: {what: how often}}, all: {pictures, found}}}, of all or of one. found:
        pictures with somebody in them we know. trouble is only there if something went wrong in the last seven days.
        """
        today = int(time.time() // 86400)
        with self.lock:
            self.write()
        rows = self.ask(
            "SELECT name, SUM(CASE day WHEN ? THEN homes ELSE 0 END), SUM(CASE day WHEN ? THEN pictures ELSE 0 END), SUM(CASE day WHEN ? THEN found ELSE 0 END), SUM(pictures), SUM(found), SUM(CASE WHEN day > ? THEN pictures ELSE 0 END), SUM(CASE WHEN day > ? THEN found ELSE 0 END) FROM (SELECT name, day, homes, COALESCE(pictures, 0) AS pictures, COALESCE(found, 0) AS found FROM apps LEFT JOIN app_pictures USING (name, day)) GROUP BY name ORDER BY 5 DESC",
            today,
            today,
            today,
            today - WEEK,
            today - WEEK,
        )
        wrong = collections.defaultdict(dict)
        for name, what, times in self.ask(TROUBLE, today - WEEK):
            wrong[name][what] = times
        return {
            name: dict(
                today=dict(homes=homes, pictures=pictures, found=found),
                week=dict(pictures=lately, found=seen, **({"trouble": wrong[name]} if name in wrong else {})),
                all=dict(pictures=every, found=known),
            )
            for name, homes, pictures, found, every, known, lately, seen in rows
            if app in (None, name)
        }

    def keep(self):
        while True:
            time.sleep(300)
            with self.lock:
                self.write()


if __name__ == "__main__":
    db = sqlite3.connect(os.environ.get("DATA", "data") + "/xray.db")
    rows = db.execute(
        "SELECT day, name, homes, questions, COALESCE(pictures, 0), COALESCE(found, 0) FROM apps LEFT JOIN app_pictures USING (name, day) WHERE day > ? ORDER BY day DESC, homes DESC",
        (int(time.time() // 86400) - 14,),
    ).fetchall()
    for day, name, homes, questions, pictures, found in rows:
        print(
            time.strftime("%Y-%m-%d", time.gmtime(day * 86400)),
            f"{homes:>7} homes {questions:>8} questions {pictures:>8} pictures, {found} with somebody we know  {name}",
        )
    for name, what, times in db.execute(TROUBLE, (int(time.time() // 86400) - WEEK,)):
        print(f"in the last {WEEK} days, {name}: {times} x {what}")
    if not rows:
        print("nobody yet, or KEY is empty (the numbers come every five minutes)")
