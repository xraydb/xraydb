"""The shared list at xraydb.com. This server tells it who was at which second of a title, and gets what everybody else found.

What goes out: the number of a title, seconds and names, and which title it wants to know about. Never a picture, never who watched.
SHARE_LISTS=false turns it off: then nothing goes out and nothing comes in."""

import collections, gzip, json, os, threading, time, urllib.error, urllib.request

ON = os.environ.get("SHARE_LISTS", "true").strip().lower() not in ("false", "no", "off", "0")
ADDRESS = (os.environ.get("LIST_ADDRESS") or "https://xraydb.com/api").rstrip("/")
# seconds an answer is good for, how many are kept in memory, bytes of an answer
FRESH, TITLES, MOST = 900, 200, 20_000_000
# after so many seconds it tries again if the list doesn't answer
PAUSES = (30, 120, 600, 1800)
# what was found before goes out one message after another, and only so much of it a day
GAP, OLD_A_DAY = 0.5, 10_000
# how a question to the list ended. LATER: it is there, but has enough for now. GONE: it doesn't answer
DONE, REFUSED, LATER, GONE = range(4)


class TooMuch(Exception):
    """An answer that is too big, but the list is there."""


class NotFollowed(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None  # our key only goes to the list itself


opener = urllib.request.build_opener(NotFollowed)


def fits(spot):
    """Whether that is a spot as spots.Spots.of() gives it."""
    count = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    return (
        isinstance(spot, list)
        and len(spot) >= 5
        and all(count(spot[i]) for i in (0, 1, 3, 4))
        and 60 <= spot[0] <= 86400
        and 0 <= spot[1] <= 86405
        and isinstance(spot[2], list)
        and all(isinstance(n, str) for n in spot[2])
    )


class Shared:
    def __init__(self, store, version):
        self.store, self.on, self.head = (
            store,
            ON,
            {
                "User-Agent": f"xray-server/{version}",
                "Content-Type": "application/json",
                "Accept-Encoding": "gzip",
            },
        )
        self.titles, self.lock = collections.OrderedDict(), threading.Lock()
        self.door = threading.Lock()
        self.out, self.news = collections.deque(maxlen=5000), threading.Event()
        self.quiet, self.failed = 0, 0
        self.late = threading.Event()
        if not self.on:
            # what it finds now isn't on the list if somebody turns it on later
            store.set_own("handed over", "")
            return print(
                "SHARE_LISTS is off: this server keeps its list to itself and doesn't see the shared one",
                flush=True,
            )
        print(
            f"SHARE_LISTS is on: titles, seconds and names go to {ADDRESS}, no pictures and not who watched. SHARE_LISTS=false turns it off",
            flush=True,
        )
        # it is new there, so the list also gets what was found before
        if not store.own("handed over"):
            store.ask("INSERT OR IGNORE INTO unsent SELECT DISTINCT title FROM spots")
            store.set_own("handed over", "yes")
        self.old = {t for t, in store.ask("SELECT title FROM unsent")}
        for job in (self.send, self.rest):
            threading.Thread(target=job, daemon=True).start()

    def ask(self, path, body=None, again=True):
        key = self.key()
        head = {"Authorization": "Bearer " + key}
        try:
            return self.fetch(path, body, head)
        except urllib.error.HTTPError as e:
            if e.code == 403:
                self.on = False
                print("the shared list doesn't want this server any more", flush=True)
            if e.code != 401 or not again:
                raise
            with self.door:  # it doesn't know us, so we introduce ourselves once more
                if self.store.own("list key") == key:
                    self.store.set_own("list key", "")
            return self.ask(path, body, False)

    def fetch(self, path, body, head):
        with opener.open(
            urllib.request.Request(
                ADDRESS + path,
                None if body is None else json.dumps(body, ensure_ascii=False).encode(),
                {**self.head, **head},
            ),
            timeout=10,
        ) as r:
            raw = (
                gzip.GzipFile(fileobj=r).read(MOST + 1)
                if r.headers.get("Content-Encoding") == "gzip"
                else r.read(MOST + 1)
            )
        if len(raw) > MOST:
            raise TooMuch
        return json.loads(raw)

    def key(self):
        with self.door:
            key = self.store.own("list key")
            if not key:
                key = self.fetch("/servers", {}, {})["key"]
                self.store.set_own("list key", key)
                print("the shared list knows this server now", flush=True)
            return key

    def works(self, job, *what):
        """(how it ended, the answer). Doesn't try if the list was gone a moment ago."""
        if not self.on or time.time() < self.quiet:
            return GONE, None
        try:
            got = job(*what)
            self.failed = 0
            return DONE, got
        except Exception as e:
            code = e.code if isinstance(e, urllib.error.HTTPError) else 0
            if code in (400, 404, 413) or isinstance(e, TooMuch):
                print("the shared list says no:", code or "too much", flush=True)
                return REFUSED, None
            if code in (429, 507):
                return LATER, None
            with self.lock:
                if time.time() >= self.quiet:  # not twice for the same trouble
                    pause = PAUSES[min(self.failed, len(PAUSES) - 1)]
                    self.failed += 1
                    self.quiet = time.time() + pause
                    print(
                        f"the shared list doesn't answer ({type(e).__name__}), again in {pause} s", flush=True
                    )
            return GONE, None

    def of(self, title, wait=0):
        """What others found in this title, as spots.Spots.of() gives it. Read in the background; wait: for so many seconds, if nothing is there yet."""
        if not self.on or not title:
            return []
        with self.lock:
            there = self.titles.get(title)
            if not there or there["until"] < time.time() and there["ready"].is_set():
                there = self.titles[title] = dict(
                    until=time.time() + FRESH,
                    ready=threading.Event(),
                    spots=there["spots"] if there else [],
                    old=bool(there),
                )
                while len(self.titles) > TITLES:
                    self.titles.popitem(last=False)
                threading.Thread(target=self.read, args=(title, there), daemon=True).start()
            self.titles.move_to_end(title)
        if wait and not there["old"]:
            there["ready"].wait(wait)
        return there["spots"]

    def read(self, title, there):
        how, got = self.works(self.ask, "/titles/" + title)
        found = got.get("spots") if isinstance(got, dict) else None
        if isinstance(found, list):
            there["spots"] = [s for s in found if fits(s)]
        elif how != REFUSED:
            there["until"] = max(self.quiet, time.time() + 20)
        there["ready"].set()

    def tell(self, title, look):
        """look: [length, second, faces, [sure], [maybe], full], see spots.Spots.look()."""
        if not self.on or not title:
            return
        with self.lock:
            # so many are waiting that the first one drops out, rest() sends it later
            if len(self.out) == self.out.maxlen:
                self.old.add(self.out[0][0])
                self.late.set()
            self.store.ask("INSERT OR IGNORE INTO unsent VALUES (?)", title)
            self.out.append((title, look))
        self.news.set()

    def deliver(self, title, looks):
        """Waits until the list has them. False if it doesn't want this server any more."""
        while self.on:
            how, _ = self.works(self.ask, "/looks", dict(title=title, looks=looks))
            if how in (DONE, REFUSED):
                return True
            time.sleep(PAUSES[1] if how == LATER else max(0.1, self.quiet - time.time()))
        return False

    def arrived(self, title):
        """With the lock: this title is done, unless more of it is waiting."""
        if title not in self.old and not any(t == title for t, _ in self.out):
            self.store.ask("DELETE FROM unsent WHERE title = ?", title)

    def send(self):
        while self.on:
            # whoever leaves X-Ray open finds more in a moment
            self.news.wait()
            self.news.clear()
            time.sleep(1.5)
            while self.out and self.on:
                title = self.out[0][0]
                mine = [o for o in list(self.out) if o[0] == title][:50]
                if not self.deliver(title, [look for _, look in mine]):
                    return
                with self.lock:
                    for o in mine:
                        try:
                            self.out.remove(o)
                        except ValueError:
                            pass  # so many are waiting that it was already dropped
                    self.arrived(title)

    def rest(self):
        """What was found before this start and isn't on the list yet: all of it if this server is new there, else what was waiting when it stopped. And
        what dropped out of the line since."""
        n = day = 0
        while self.on:
            with self.lock:
                title = min(self.old, default=None)
            if not title:
                if n:
                    print(f"the shared list got {n} moments from before", flush=True)
                n = 0
                self.late.wait()
                self.late.clear()
                continue
            # False: it can't take anybody away there
            looks = [
                [length, second, faces, names, [], False]
                for length, second, names, _, faces in self.store.spots.of(title)
                if names
            ]
            for part in (looks[i : i + 50] for i in range(0, len(looks), 50)):
                if day + len(part) > OLD_A_DAY:
                    time.sleep(86400)
                    day = 0
                if not self.deliver(title, part):
                    return
                n, day = n + len(part), day + len(part)
                time.sleep(GAP)
            with self.lock:
                self.old.discard(title)
                self.arrived(title)
