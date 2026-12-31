"""How many homes use which app (KEY can have one key for each), why nobody was found in some of its pictures, and what goes wrong in it, such as small ones. The homes are only in memory, scrambled, and
gone the next day; the file only gets the numbers. To see them:  docker compose exec xray python uses.py  or /health with the key of the app; the first key in KEY sees all of them.
"""

import collections, hashlib, os, secrets, sqlite3, threading, time

TABLE = "CREATE TABLE IF NOT EXISTS apps(name TEXT NOT NULL, day INT NOT NULL, homes INT NOT NULL, questions INT NOT NULL, PRIMARY KEY(name, day)) WITHOUT ROWID;\
    CREATE TABLE IF NOT EXISTS app_pictures(name TEXT NOT NULL, day INT NOT NULL, pictures INT NOT NULL, found INT NOT NULL, PRIMARY KEY(name, day)) WITHOUT ROWID;\
    CREATE TABLE IF NOT EXISTS app_nobody(name TEXT NOT NULL, day INT NOT NULL, why TEXT NOT NULL, pictures INT NOT NULL, PRIMARY KEY(name, day, why)) WITHOUT ROWID;\
    CREATE TABLE IF NOT EXISTS app_trouble(name TEXT NOT NULL, day INT NOT NULL, what TEXT NOT NULL, times INT NOT NULL, PRIMARY KEY(name, day, what)) WITHOUT ROWID;"
TROUBLE = (
    "SELECT name, what, SUM(times) FROM app_trouble WHERE day > ? GROUP BY name, what ORDER BY 3 DESC, 2"
)
NOBODY = "SELECT name, why, SUM(pictures) FROM app_nobody WHERE day > ? GROUP BY name, why HAVING SUM(pictures) > 0 ORDER BY 3 DESC, 2"
KEEP, WEEK = 400, 7  # days


def nobody(said, taken, dark=False):
    """Why nobody in a paused picture has a sure name, in a few words, or "" if somebody has. said: what /look answers. taken: somebody would have one if it hadn't been reported.
    dark: it is nearly all black."""
    # the tagger of an anime knows who is there, but not where
    if any(p["sure"] and ("box" in p or said.get("anime")) for p in said["people"]):
        return ""
    reasons = (
        ("a black picture", said.get("empty")),
        ("the name was reported before", said.get("anime") and taken),
        ("nobody it knows in an anime", said.get("anime")),
        ("a cartoon", said["voices"]),
        ("a mostly black picture", dark),
        ("no face in it", not said["faces"]),
        ("no photos of the cast", not said["known"]),
        ("the name was reported before", taken),
        ("only names from close by", said.get("around")),
        ("only a question mark", said.get("maybe")),
        ("hardly any photos of the cast", said["known"] <= 3),
    )
    return next((why for why, so in reasons if so), "a face it doesn't know")


class Uses:
    def __init__(self, ask):
        self.ask, self.lock = ask, threading.Lock()
        self.new(0)

    def new(self, day):
        self.day, self.homes, self.asked, self.looks, self.wrong, self.salt = (
            day,
            collections.defaultdict(set),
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

    def looked(self, app, why, before=None):
        """A paused picture, and why nobody in it was found, see nobody(). before: what it counted as until now, if it isn't new."""
        with self.lock:
            self.looks[app, why] += 1
            if before is not None:
                self.looks[app, before] -= 1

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
        for app in {a for a, _ in self.looks}:
            n = {why: times for (a, why), times in self.looks.items() if a == app}
            self.ask(
                "INSERT INTO app_pictures VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET pictures = pictures + excluded.pictures, found = found + excluded.found",
                app,
                self.day,
                sum(n.values()),
                n.pop("", 0),
            )
            for why, times in n.items():
                self.ask(
                    "INSERT INTO app_nobody VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET pictures = pictures + excluded.pictures",
                    app,
                    self.day,
                    why,
                    times,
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
        self.looks.clear()
        self.wrong.clear()
        for table in ("apps", "app_pictures", "app_nobody", "app_trouble"):
            self.ask(f"DELETE FROM {table} WHERE day < ?", self.day - KEEP)

    def told(self, app=None):
        """{app: {today: {homes, pictures, found, nobody: {why: pictures}}, week: {pictures, found, nobody, trouble: {what: how often}}, all: {pictures, found}}}, of all or of one. found:
        pictures with somebody in them we know. nobody: why there was none in the others. That and trouble, of the last seven days, are only there if there is something.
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
        now, week = collections.defaultdict(dict), collections.defaultdict(dict)
        for more, what, sql, day in (
            (now, "nobody", NOBODY, today - 1),
            (week, "nobody", NOBODY, today - WEEK),
            (week, "trouble", TROUBLE, today - WEEK),
        ):
            for name, why, times in self.ask(sql, day):
                more[name].setdefault(what, {})[why] = times
        return {
            name: dict(
                today=dict(homes=homes, pictures=pictures, found=found, **now.get(name, {})),
                week=dict(pictures=lately, found=seen, **week.get(name, {})),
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
    for sql, start in ((NOBODY, "nobody found, "), (TROUBLE, "")):
        for name, what, times in db.execute(sql, (int(time.time() // 86400) - WEEK,)):
            print(f"in the last {WEEK} days, {name}: {times} x {start}{what}")
    if not rows:
        print("nobody yet, or KEY is empty (the numbers come every five minutes)")
