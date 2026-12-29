"""How many homes use which app (KEY can have one key for each). The homes are only in memory, scrambled, and gone the next day; the file only
gets the numbers. To see them:  docker compose exec xray python uses.py"""

import collections, hashlib, os, secrets, sqlite3, threading, time

TABLE = "CREATE TABLE IF NOT EXISTS apps(name TEXT NOT NULL, day INT NOT NULL, homes INT NOT NULL, questions INT NOT NULL, PRIMARY KEY(name, day)) WITHOUT ROWID;"
KEEP = 400  # days


class Uses:
    def __init__(self, ask):
        self.ask, self.lock = ask, threading.Lock()
        self.new(0)

    def new(self, day):
        self.day, self.homes, self.asked, self.salt = (
            day,
            collections.defaultdict(set),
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

    def write(self):
        for app, homes in self.homes.items():
            self.ask(
                "INSERT INTO apps VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET homes = MAX(homes, excluded.homes), questions = questions + excluded.questions",
                app,
                self.day,
                len(homes),
                self.asked[app],
            )
        # they are in the file now, so nothing is lost or counted twice after a restart. The homes are scrambled anew then, so there the higher number stays
        self.asked.clear()
        self.ask("DELETE FROM apps WHERE day < ?", self.day - KEEP)

    def keep(self):
        while True:
            time.sleep(300)
            with self.lock:
                self.write()


if __name__ == "__main__":
    rows = (
        sqlite3.connect(os.environ.get("DATA", "data") + "/xray.db")
        .execute(
            "SELECT day, name, homes, questions FROM apps WHERE day > ? ORDER BY day DESC, homes DESC",
            (int(time.time() // 86400) - 14,),
        )
        .fetchall()
    )
    for day, name, homes, questions in rows:
        print(
            time.strftime("%Y-%m-%d", time.gmtime(day * 86400)),
            f"{homes:>7} homes {questions:>8} questions  {name}",
        )
    if not rows:
        print("nobody yet, or KEY is empty (the numbers come every five minutes)")
