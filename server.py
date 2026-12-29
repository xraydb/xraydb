"""X-Ray server: gets one small picture of a paused video from an app and answers with the names of the people in it.

    POST /cast  {ids, season, episode, people, roles, now, length, real, language}  ->  {title, people: [{name, role, photo, real}], spots: [[length, second, [names], homes]], more, tmdb, voices}
    POST /look  {title, image, at, length, soon, real, language}                    ->  {people: [{name, role, photo, real, chance, sure, size, box}], faces, known, more}

people, roles: a film's main actors on the person's own server and whom they play. now: somebody pressed, so the faces
are read at once and the answer doesn't wait for the rest of the cast. spots: who was found where before, by people who
watched this title here or, with SHARE_LISTS on (share.py), on any other server. An app can show them at once and send its
picture while they are on the screen.
soon: like now, for /look; whoever asks again gets the others. more: some of the cast is still being looked up. tmdb: some of
it is from TMDB, which wants to be named. voices: a cartoon, so nobody can be seen. box: where the face is in the picture:
left, top, width and height in thousandths.
real: only if the app asks for it with "real": true, and only for a part that is somebody who lived: {name, about, born, photo, by, page,
ending: {about, died}} in that language. ending gives the end away, so it is for after the film.

It only compares with the cast of that one title: with their photos, and with their faces in pictures from the title itself, which it finds with those
photos. The picture somebody sends is thrown away as soon as the faces are read, and nothing about who asked is kept or written down. The faces of the
cast are read when somebody presses X-Ray, are only in memory, and gone two days after somebody last watched the title. What is saved is in store.py and spots.py. All settings are at the top of this file, in share.py and in cast.py.
"""

import base64, collections, contextlib, hashlib, ipaddress, itertools, json, os, queue, re, signal, threading, time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import cv2, numpy as np
import cast as casts, faces
from limit import Limit, Patience
from share import Shared
from spots import CUT, cant_tell, near, plain, together
from store import Store
from uses import Uses

VERSION = "1.2.2"
MOST = 1_500_000  # bytes in one question
# so many pictures at the same time, about 350 MB of memory each
READERS = int(os.environ.get("READERS", "1"))
# processor cores for one picture; with one reader the cast photos get only one
THREADS = int(os.environ.get("THREADS", "2"))
# so many questions may be open at the same time; more are told to try again
ROOM = int(os.environ.get("ROOM", "48"))
# so many casts an hour are read as soon as a video starts, before anybody presses
AHEAD = int(os.environ.get("AHEAD", "12"))


def keys_of(text):
    """{key: name of the app} of "my-key" or, with one for each app, "My Player: key-one, Other App: key-two"."""
    out = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, _, key = part.rpartition(":")
        key = key.strip()
        if not re.fullmatch(r"[\w-]{8,64}", key):
            raise SystemExit("KEY: every key needs 8 to 64 letters, numbers, - or _")
        out[key] = name.strip() or "app"
    return out


# if there are any, one has to be in the address: https://xray.example.com/api/KEY
KEYS = keys_of(os.environ.get("KEY", ""))
# so many questions a minute from one home, 0: no limit
PER_HOME = Limit(int(os.environ.get("PER_HOME", "30")), 60)
WRONG = Limit(30, 60)  # wrong keys from one home, so nobody can try them all
# how a cast is put together: what was saved another way is read again
RULES = 2
UNREAD = 6  # so many casts one home may have looked up at the same time
# behind a proxy: the header it writes the visitor's address into, such as X-Forwarded-For
PROXY = os.environ.get("PROXY_HEADER", "").strip()
# web pages that may ask from a browser, such as https://jellyfin.example.com
WEB_APPS = [a.strip().rstrip("/") for a in os.environ.get("WEB_APPS", "").split(",") if a.strip()]
IDS = {"Imdb": "tt[0-9]{5,10}", "Tvdb": "[0-9]{1,9}", "Tmdb": "[0-9]{1,9}"}
DAY, SALT = 86400, os.urandom(16)  # the salt is new at every start
store = Store(os.environ.get("DATA", "data") + "/xray.db")
common = Shared(store, VERSION)
uses = Uses(store.ask)
readers = [faces.Reader() for _ in range(READERS)]
# the face in each cast photo, in numbers, and when it was last needed
met = {}
titles = collections.OrderedDict()
titles_lock = threading.Lock()
room = threading.BoundedSemaphore(ROOM)
patience = Patience()
# asks other sites what somebody waits for, and all the rest
desk, back = ThreadPoolExecutor(8), ThreadPoolExecutor(2)
# how many casts may be read at once: their main people, all others
meeting, extras = threading.BoundedSemaphore(16), threading.BoundedSemaphore(2)
hurry = []  # one entry for everybody who waits for the faces of a cast
# true stories are looked up one after another; {which one: when it may be looked up again}
stories, looking = ThreadPoolExecutor(1), {}
sights = ThreadPoolExecutor(1)  # so are the pictures from the titles themselves


class Wrong(Exception):
    """The question makes no sense."""


class Busy(Exception):
    """Too many people at once."""


class Turn:
    """A reader for one picture. Somebody waiting in front of a TV goes before the cast photos."""

    def __init__(self):
        self.free = threading.Condition()
        self.people = 0

    @contextlib.contextmanager
    def __call__(self, person=False):
        with self.free:
            self.people += person
            mine = self.free.wait_for(lambda: readers and (person or not self.people), 15 if person else None)
            self.people -= person
            if not mine:
                self.free.notify_all()
                raise Busy
            reader = readers.pop()
        try:
            if READERS == 1:
                cv2.setNumThreads(THREADS if person or hurry else 1)
            yield reader
        finally:
            with self.free:
                readers.append(reader)
                self.free.notify_all()


class Line:
    """The cast photos wait in line by how likely the person is, whatever the title: nobody waits for the extras of somebody else's show."""

    def __init__(self, workers):
        self.queue, self.number = queue.PriorityQueue(), itertools.count()
        for _ in range(workers):
            threading.Thread(target=self.work, daemon=True).start()

    def add(self, rank, job, *what):
        f = Future()
        self.queue.put((rank, next(self.number), f, job, what))
        return f

    def work(self):
        while True:
            _, _, f, job, what = self.queue.get()
            try:
                f.set_result(job(*what))
            except BaseException as e:
                f.set_exception(e)


turn = Turn()
photos = Line(8)
ahead = collections.deque(maxlen=max(1, AHEAD))


def learn(address):
    """The numbers of the face in one cast photo, or None if there is none in it."""
    if address in met:
        met[address] = met[address][0], time.time()
        return met[address][0]
    raw = casts.get(address)
    big = max(size_of(raw))
    found = None
    with turn() as reader:
        img = cv2.imdecode(
            np.frombuffer(raw, np.uint8),
            (
                cv2.IMREAD_REDUCED_COLOR_4
                if big > 5600
                else cv2.IMREAD_REDUCED_COLOR_2 if big > 2800 else cv2.IMREAD_COLOR
            ),
        )
        if img is not None:
            k = min(1, 700 / max(img.shape[:2]))
            found = reader.photo(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA))
    met[address] = found, time.time()
    return found


def everybody_in(address):
    """([(a face, its numbers)], how wide the picture is) of a picture from the title itself. Each step takes its own turn, so nobody in front of a TV has to
    wait for all of it."""
    if address in met:
        met[address] = met[address][0], time.time()
        return met[address][0]
    raw = casts.get(address, back=True)
    img = cv2.imdecode(
        np.frombuffer(raw, np.uint8),
        cv2.IMREAD_REDUCED_COLOR_2 if max(size_of(raw)) > 2800 else cv2.IMREAD_COLOR,
    )
    found, wide = [], 1280
    if img is not None:
        wide = min(1280, img.shape[1])
        img = cv2.resize(img, (wide, img.shape[0] * wide // img.shape[1]), interpolation=cv2.INTER_AREA)
        with turn() as reader:
            seen = reader.find(img)
        for f in seen:
            with turn() as reader:
                found.append((f[0], reader.numbers(img, f)))
    met[address] = (found, wide), time.time()
    return found, wide


def two_by_two(places):
    """Looks at pictures from a title when no cast photo waits, never more than two at once: if their site is slow, all others would have to wait."""
    jobs = collections.deque()
    for i, a in enumerate(places):
        jobs.append(photos.add(5000 + i, everybody_in, a))
        if len(jobs) == 2:
            yield jobs.popleft()
    yield from jobs


def film_of(imdb):
    """(whether it is from TMDB, who is in a film as {name: {role, photos, voice}}), the same for everybody who watches it: from TMDB if we have
    a key, else or if that doesn't work from Wikidata. imdb: its number there, or "tmdb" and the number at TMDB.
    """
    if casts.KEY:
        try:
            ids = dict(Tmdb=imdb[4:]) if imdb.startswith("tmdb") else dict(Imdb=imdb)
            rows = store.noted(
                "titles",
                "credits " + imdb,
                lambda: {
                    p["name"]: dict(role=p["role"], photos=p["photos"], voice=p["voice"])
                    for p in casts.credits(ids)[1]
                },
                30,
            )
            if rows:
                return True, rows
        except Exception as e:
            print("TMDB doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        if imdb.startswith("tmdb"):
            return False, {}
    return False, store.noted("titles", "film " + imdb, lambda: casts.film(imdb), 30)


voices_of = lambda people: {p["name"] for p in people if p.get("voice")}
from_tmdb = lambda photos: [a for a in photos if a.startswith(casts.PROFILES)]


class Title:
    """One episode or film: who plays in it, their faces in numbers and how often each character is named. For a film the app sends the names of
    the main people, so their faces can be read while Wikidata is still asked who else is in it."""

    def __init__(self, key, want, now, roles, asker=None):
        self.asker = asker
        self.key, self.until, self.used, self.start = key, time.time() + 7 * DAY, time.time(), time.time()
        self.who, self.heard, self.listed, self.first, self.likely, self.whole, self.ready = (
            threading.Event() for _ in range(7)
        )
        # who: at least the main people are known. heard: how often their characters are named. listed: everybody. first: the main people's faces. likely: those of all
        # whose name is said. whole: all photos are found. ready: all faces are known.
        self.people, self.known, self.said, self.failed, self.begun, self.door, self.pen = (
            [],
            {},
            None,
            False,
            False,
            threading.Lock(),
            threading.Lock(),
        )
        self.tmdb = False
        # films only: the names the app sent, and for whom TVmaze is being asked
        self.main = want["people"][:12] if want else []
        self.asked = {}
        self.voices = set()  # who is only heard: they are in the list, but never found in a picture
        self.by = {}  # films only: the photo somebody is known by
        self.scenes = {}  # their faces in pictures from the title itself
        self.places, self.number = [], None  # where those pictures are, and TMDB's number of a show
        # IMDb's number of the film or the whole show, and by language whom somebody plays in real life
        self.story, self.real = None, {}
        # the roles only help with the subtitles: they come from somebody's app, so nobody else sees them
        self.roles = roles or {}
        self.shared = want["ids"].get("Imdb") if self.main else None
        threading.Thread(target=self.read, args=(want, now), daemon=True).start()

    def read(self, want, now):
        try:
            note = store.note("titles", self.key)
            # what was saved before version 1.2, or before we had TMDB, is read again
            if note and (note.get("rules") == RULES and ("tmdb" in note or not casts.KEY) or not want):
                self.voices = voices_of(note["people"])
                self.said, self.shared, self.people, self.main = (
                    note["said"],
                    note["shared"],
                    note["people"],
                    note.get("main", []),
                )
                self.tmdb, self.story = note.get("tmdb", False), note.get("story")
                common.of(self.shared)
                self.number = note.get("number")
                self.told("", True)
                self.early(now)
            else:
                ids, episode = dict(want["ids"]), want["episode"]
                if ids.get("Tmdb"):
                    ids["Imdb"] = casts.imdb_of(ids["Tmdb"], bool(episode))
                if episode:
                    self.show(ids, episode)
                    self.early(now)
                else:
                    self.film(
                        ids.get("Imdb") or casts.KEY and ids.get("Tmdb") and "tmdb" + ids["Tmdb"] or None,
                        want["people"],
                        now,
                    )
        except Exception as e:
            self.failed = True
            [e.set() for e in (self.who, self.heard, self.listed, self.ready)]
            print("cast failed:", type(e).__name__, str(e)[:80], flush=True)

    def told(self, new, whole=False):
        [e.set() for e in (self.who, self.heard, self.listed)]
        whole and self.whole.set()
        print(
            f"cast: {len(self.people)} people, {len(self.said or {})} looked up in the subtitles, {time.time()-self.start:.1f} s{new}",
            flush=True,
        )

    def keep(self, imdb):
        if self.said or not imdb:
            store.keep(
                "titles",
                self.key,
                dict(
                    said=self.said,
                    shared=self.shared,
                    people=self.people,
                    main=self.main,
                    tmdb=self.tmdb,
                    story=self.story,
                    number=self.number,
                    rules=RULES,
                ),
                7,
            )
        else:
            self.until = time.time() + 3600  # no subtitles, or nobody found: ask again soon

    def find_places(self):
        """Where pictures from the title itself are. If a site doesn't answer, what the others have has to do for now."""
        if not self.shared:
            return []
        key = "scenes " + self.shared
        found = store.note("titles", key)
        if found is not None:
            return found
        kind, *episode = self.shared.split(":")
        ids = dict(Imdb=self.story) if self.story else {}
        if self.number or kind.startswith("tmdb"):
            ids = dict(Tmdb=self.number or kind[4:])
        found, all_answered = casts.scenes(ids, self.shared, [int(n) for n in episode] or None)
        if all_answered:
            store.keep("titles", key, found, 30 if found else 3)
        return found

    def lines(self, texts):
        """How often each character is named, if the subtitles come in time."""
        try:
            texts = texts.result(8) if texts else []
        except Exception:
            texts = []
        # never named means little for somebody who is listed for this very title, but a show lists everybody it ever had
        if texts and self.people:
            here = {p["name"] for p in self.people if p.get("here", True)}
            self.said = {
                n: c or (None if n in here else c)
                for n, c in casts.said(
                    [dict(p, role=p["role"] or self.roles.get(p["name"], "")) for p in self.people], texts
                ).items()
            }
        self.heard.set()

    def show(self, ids, episode):
        imdb = ids.get("Imdb")
        texts = desk.submit(casts.subtitles, imdb, *episode) if imdb else None
        more = desk.submit(casts.credits, ids, episode) if casts.KEY else None
        try:
            self.shared, found, people = casts.show(ids, *episode)
        except Exception as e:
            if not more:
                raise
            self.shared, found, people = None, imdb, []
            print("TVmaze doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        # nobody waits long for the last guests
        try:
            number, others = more.result(3 if people else 20) if more else (None, [])
        except Exception as e:
            if not people:
                raise
            number, others = None, []
            late = True
            print("TMDB doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        else:
            late = False
        self.story, self.number = found, number
        self.people = casts.joined(people, others)
        self.tmdb = bool(others)
        self.shared = self.shared or (f"tmdb{number}:{episode[0]}:{episode[1]}" if others else None)
        common.of(self.shared)
        self.voices = voices_of(self.people)
        self.whole.set()
        self.who.set()
        self.lines(texts or found and self.people and desk.submit(casts.subtitles, found, *episode))
        self.told(", new", True)
        if late:
            self.until = time.time() + 900
        else:
            self.keep(found)

    def film(self, imdb, names, now):
        self.shared = imdb
        self.story = imdb if imdb and imdb.startswith("tt") else None
        common.of(imdb)
        texts, rows = desk.submit(casts.subtitles, imdb) if self.story else None, (
            desk.submit(film_of, imdb) if imdb else None
        )
        self.people = main = [dict(name=n, role="", photos=[], face="", voice=False) for n in names]
        self.asked = {p["name"]: desk.submit(self.look_up, p) for p in main[:12]}
        main and self.who.set()
        self.early(now)
        if main:
            self.lines(texts)
        try:
            self.tmdb, rows = rows.result() if rows else (False, {})
        except Exception as e:
            if not main:
                raise
            rows = None
            print("Wikidata doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        mine = {plain(p["name"]): p for p in main}
        others = [
            dict(name=n, role=r["role"], photos=r["photos"], face="", voice=r.get("voice", False))
            for n, r in (rows or {}).items()
            if plain(n) not in mine
        ]
        there = {plain(n) for n in rows or {}}
        with self.pen:
            for n, r in (rows or {}).items():
                p = mine.get(plain(n))
                if p:
                    p.update(
                        role=r["role"],
                        voice=r.get("voice", False),
                        photos=(p["photos"] + from_tmdb(r["photos"]))[:2] or r["photos"],
                    )
            self.voices = voices_of(main + others)
            self.known = {n: v for n, v in self.known.items() if n not in self.voices}
        self.people = main + others
        self.lines(texts)
        self.asked = {
            **self.asked,
            **{p["name"]: back.submit(self.look_up, p, True) for p in self.people[len(self.main) : 40]},
        }
        self.told(", new")
        wait(list(self.asked.values()))
        lost = [p["name"] for n, p in mine.items() if not p["photos"] and n not in there]
        if lost and rows is not None and not self.tmdb:
            try:
                found = casts.strays(lost)
            except Exception as e:
                found = {}
                print("no strays:", type(e).__name__, flush=True)
            with self.pen:
                [mine[plain(n)].update(photos=a) for n, a in found.items()]
        self.people = [p for p in self.people if p["photos"] or p["name"] not in lost]
        self.whole.set()
        if rows is None:
            self.until = time.time() + 900
        else:
            self.keep(imdb)

    def look_up(self, p, back=False):
        """TVmaze's photo of somebody in a film takes the place of the one from Commons and goes before the one from TMDB: its photos are closer to
        how they looked in the film. Those with a small part (back) are known by TMDB's until it is there, see meet().
        """
        try:
            found = casts.portrait(p["name"], store, back)
        except Exception as e:
            return print("no portrait:", type(e).__name__, flush=True)
        if found:
            with self.pen:
                p["photos"], p["face"] = found[:1] + from_tmdb(p["photos"])[:1], found[1]

    def early(self, now):
        """Reads the faces before anybody presses if we know them all, or if little is going on: with many people it would mostly be work for
        nothing. At once if somebody just pressed."""
        if not now and not (
            self.whole.is_set() and all(a in met for p in self.people for a in p["photos"][:2])
        ):
            if (
                not AHEAD
                or photos.queue.qsize()
                or len(ahead) == ahead.maxlen
                and ahead[0] > time.time() - 3600
            ):
                return
            ahead.append(time.time())
        try:
            self.begin()
        except Busy:
            pass

    def begin(self):
        with self.door:
            if self.begun:
                return
            if not meeting.acquire(blocking=False):
                raise Busy
            try:
                threading.Thread(target=self.meet, daemon=True).start()
                self.begun = True
            except RuntimeError:
                meeting.release()
                raise Busy

    def meet(self):
        """The faces. First the main people of a film, then everybody whose name is said, the most often named first, so the first look finds the
        main people soon. Then those who are never named and the second photos, in a film only of those whose first shows no face. At last, in a
        film, TVmaze's photos of those who were known by TMDB's. With many new titles at once all this has to wait for another time.
        """
        t = time.time()
        done = False
        try:
            self.greet(self.main, 0, 0)
            self.main and self.first.set()
            first = time.time() - t
            self.listed.wait(60)
            if self.failed:
                return
            said = self.said or {}
            order = [p["name"] for p in sorted(self.people, key=lambda p: -(said.get(p["name"]) or 0))]
            named = [n for n in order if n not in self.known and (n in self.main or said.get(n) or not said)]
            if not self.main:
                self.greet(named[:10], 0, 0)
                self.first.set()
                first = time.time() - t
                named = named[10:]
            self.greet(named, 0, 20)
            done = True
        finally:
            meeting.release()
            done and (self.first.set(), self.likely.set())
        likely = time.time() - t
        everybody = extras.acquire(blocking=False)
        if everybody:
            unknown = lambda: [p["name"] for p in self.people if p["name"] not in self.known]
            try:
                self.greet([n for n in order if n not in self.known], 0, 1000)
                self.greet(order if self.two() else unknown(), 1, 1100)
                self.whole.wait(60)
                self.greet(
                    (
                        unknown()
                        if self.two()
                        else [p["name"] for p in self.people if p["photos"][:1] != [self.by.get(p["name"])]]
                    ),
                    0,
                    1000,
                )
                self.greet(unknown(), 1, 1100)
                self.one_person(self.same_face)
            finally:
                extras.release()
        else:
            self.until = min(self.until, time.time() + 900)
        self.ready.set()
        print(
            f"faces: {len(self.known)} of {len(self.people)} people; main ones in {first:.1f} s, all named ones in {likely:.1f} s, {'everybody' if everybody else 'not the others'} in {time.time()-t:.1f} s",
            flush=True,
        )
        if everybody and self.known:
            sights.submit(self.look_around)

    def look_around(self):
        """In the title's own pictures people look as they do in the title, unlike in the photos of the cast. Whoever is surely somebody of the cast there, by
        those photos alone, is compared with that face too from now on."""
        t, found_in, n = time.time(), {}, 0
        try:
            self.one_person(self.same_names)
        except Exception as e:
            print("no other names:", type(e).__name__, str(e)[:60], flush=True)
        try:
            self.places = self.find_places()
        except Exception as e:
            return print("no scenes:", type(e).__name__, str(e)[:60], flush=True)
        for job in two_by_two(self.places):
            try:
                found, wide = job.result()
            except Exception as e:
                print("scene failed:", type(e).__name__, str(e)[:60], flush=True)
                continue
            for name, numbers in faces.certain(found, self.known, self.said, wide):
                mine = found_in.setdefault(name, [])
                if not faces.same_picture(numbers, mine):
                    mine.append(numbers)
                    n += 1
            self.scenes = {name: list(seen) for name, seen in found_in.items()}
        print(
            f"scenes: {n} more faces of the cast in {len(self.places)} pictures, {time.time()-t:.1f} s",
            flush=True,
        )

    def one_person(self, same):
        """Somebody TVmaze and TMDB know under different names, with the same part."""
        for q in [q for q in self.people if q.get("alone") == "TMDB"]:
            p = next(
                (
                    p
                    for p in self.people
                    if p.get("alone") == "TVmaze" and casts.same_part(p["role"], q["role"]) and same(p, q)
                ),
                None,
            )
            if not p:
                continue
            with self.pen:
                both = self.known.get(p["name"], []) + self.known.get(q["name"], [])
                self.known = {
                    **{n: v for n, v in self.known.items() if n != q["name"]},
                    **({p["name"]: both} if both else {}),
                }
            p.update(
                here=True,
                also=q["name"],
                alone=None,
                photos=p["photos"] or ([] if p["voice"] else q["photos"]),
            )
            self.people = [r for r in self.people if r is not q]
            print("one person:", p["name"], "=", q["name"], flush=True)

    def same_face(self, p, q):
        return (
            p["name"] in self.known
            and q["name"] in self.known
            and faces.same_face(self.known[p["name"]], self.known[q["name"]])
        )

    def same_names(self, p, q):
        return bool(q.get("id")) and plain(p["name"]) in casts.other_names(q["id"])

    # in a show the part and the person have a photo each; in a film a second one only gave strangers wrong names
    def two(self):
        return (self.shared or "").startswith("maze")

    # a cartoon
    def only_heard(self):
        return self.listed.is_set() and bool(self.voices) and len(self.voices) > 0.8 * len(self.people)

    def greet(self, names, photo, rank):
        """Learns this photo of each of them, as soon as it is found."""
        jobs, people = [], {p["name"]: p for p in self.people}
        for i, n in enumerate(names):
            if n in self.voices:
                continue
            asked = self.asked.get(n)
            # the others only wait for TVmaze if there is no photo yet
            if asked and (n in self.main or not (n in people and people[n]["photos"][photo:])):
                asked.exception()
            at = people[n]["photos"][photo : photo + 1] if n in people else []
            if at:
                job = photos.add(rank + i, learn, at[0])
                job.add_done_callback(lambda f, n=n, a=at[0]: self.got(n, a, f))
                jobs.append(job)
        wait(jobs)

    def got(self, name, photo, job):
        if job.exception():
            return print(
                "photo failed:",
                type(job.exception()).__name__,
                str(job.exception())[-80:].strip(),
                flush=True,
            )
        if job.result() and name not in self.voices:
            with self.pen:
                self.known = {
                    **self.known,
                    name: (self.known.get(name, []) if self.two() else []) + [job.result()],
                }
                self.by[name] = photo


def find(key, want=None, now=False, roles=None, asker=None):
    """The title with this key, read now if we don't have it. None if we don't have it and don't know what it is."""
    with titles_lock:
        title = titles.get(key)
        if title and not title.failed and title.until > time.time():
            title.used = time.time()
            titles.move_to_end(key)
            now and title.early(True)
            return title
        if not want and not store.note("titles", key):
            return None
        unread = [t.asker for t in titles.values() if not t.listed.is_set()]
        if len(unread) > 30 or asker and unread.count(asker) >= UNREAD:
            raise Busy
        titles[key] = title = Title(key, want, now, roles, asker)
        titles.move_to_end(key)
        while len(titles) > 80:
            titles.popitem(last=False)
        return title


def number(v, low, high):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high else None


def wanted(body):
    """What somebody is watching, with everything thrown out that isn't an ID, a number or a name."""
    ids, listed = body.get("ids"), body.get("people")
    ids = (
        {k: str(ids[k]) for k, form in IDS.items() if re.fullmatch(form, str(ids.get(k) or ""))}
        if isinstance(ids, dict)
        else {}
    )
    episode = None
    if body.get("episode") is not None:
        episode = number(body.get("season"), 0, 9999), number(body["episode"], 0, 99999)
        if None in episode:
            raise Wrong("season or episode")
        episode = [int(n) for n in episode]
    listed = (
        list(
            dict.fromkeys(
                n.strip()
                for n in listed[:60]
                if isinstance(n, str) and 1 < len(n.strip()) <= 80 and "|" not in n
            )
        )
        if isinstance(listed, list) and not episode
        else []
    )
    if not ids and not listed:
        raise Wrong("no ids")
    # only for titles without another
    if ids.get("Imdb") or episode and ids.get("Tvdb"):
        ids.pop("Tmdb", None)
    return dict(ids=ids, episode=episode, people=listed)


def spots_of(title, length):
    """[[length, second, [names], homes, faces]] where people were found, here or on another server. Only names of this cast count, so nobody can
    write anything else onto a TV."""
    if not title.shared:
        return []
    # another server may write somebody in another way
    cast = {plain(name): p["name"] for key in ("also", "name") for p in title.people if (name := p.get(key))}
    out = []
    for l, s, names, homes, seen in together(store.spots.of(title.shared), common.of(title.shared, 1)):
        names = [cast[k] for k in map(plain, names) if k in cast]
        if names and (not length or abs(l - length) <= CUT):
            out.append([l, s, names, homes, seen])
    return out


def find_real(key, imdb, language):
    t = time.time()
    again = None
    try:
        rows = store.noted("titles", key, lambda: casts.lived(imdb, language), 45, 14)
        print(f"true story: {len(rows)} real people, {time.time()-t:.1f} s", flush=True)
    except Exception as e:
        again = time.time() + 900
        print("no real people:", type(e).__name__, str(e)[:60], flush=True)
    with titles_lock:
        looking.pop(key) if again is None else looking.update({key: again})


def real_people(title, body):
    """{name: {real: whom they play in real life}}, if the app wants to know. The first time nothing is there yet: it is looked up in the background, and
    that can take a minute."""
    if body.get("real") is not True or not title.story:
        return {}
    language = str(body.get("language") or "en").lower()[:2]
    language = language if language in casts.TONGUES else "en"
    key = f"real {language} {title.story}"
    if key in title.real:
        return title.real[key]
    rows, now = store.note("titles", key), time.time()
    if rows is None:
        with titles_lock:
            for k in [k for k, again in looking.items() if again < now]:
                del looking[k]
            if key not in looking and sum(again == float("inf") for again in looking.values()) < 40:
                looking[key] = float("inf")
                stories.submit(find_real, key, title.story, language)
        return {}
    done = title.whole.is_set()
    found = {n: dict(real=r) for n, r in casts.plays(title.people, rows).items()}
    if done:
        title.real[key] = found
    return found


def tell_cast(body, asker):
    want, now, roles = wanted(body), body.get("now") is True, body.get("roles")
    roles = (
        {n: r[:80] for n, r in roles.items() if n in want["people"] and isinstance(r, str)}
        if isinstance(roles, dict)
        else {}
    )
    title = find(
        hashlib.sha256(json.dumps([want, roles] if roles else want).encode()).hexdigest()[:32],
        want,
        now,
        roles,
        asker,
    )
    if now:
        title.who.wait(20)
    # the app has the main people of a film itself, so the others can come later
    else:
        title.listed.wait(max(0.1, title.start + 3 - time.time()) if title.main else 20)
    spots, real = spots_of(title, number(body.get("length"), 60, 86400)), real_people(title, body)
    return dict(
        title=title.key,
        people=[
            dict(name=p["name"], role=p["role"], photo=p["face"], **real.get(p["name"], {}))
            for p in title.people
        ],
        spots=[s[:4] for s in spots],
        more=not title.whole.is_set(),
        tmdb=title.tmdb,
        voices=title.only_heard(),
    )


def size_of(jpeg):
    """Width and height as the file's start gives them, so nobody can make us unpack a giant."""
    i = 2
    while jpeg[:2] == b"\xff\xd8" and i + 9 <= len(jpeg) and jpeg[i] == 0xFF:
        kind = jpeg[i + 1]
        if kind == 0xFF:
            i += 1
            continue  # may be repeated, the real one comes after it
        # nothing that belongs before the size
        if kind < 0xC0 or 0xD0 <= kind <= 0xD9 or jpeg[i + 2 : i + 4] < b"\0\2":
            break
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(jpeg[i + 7 : i + 9], "big"), int.from_bytes(jpeg[i + 5 : i + 7], "big")
        i += 2 + int.from_bytes(jpeg[i + 2 : i + 4], "big")
    return 0, 0


def picture(text):
    if not isinstance(text, str):
        raise Wrong("no picture")
    raw = base64.b64decode(text)
    w, h = size_of(raw)
    if not (160 <= w <= 2560 and 90 <= h <= 1440 and w / 4 <= h <= w * 2):
        raise Wrong("not a JPEG of a video")
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise Wrong("broken picture")
    return img


def remember(title, length, at, people, seen, asker):
    """Puts a look into our list and, if we share, into the common one. It also corrects what others found there."""
    sure, maybe, full = (
        [p["name"] for p in people if p["sure"]],
        [p["name"] for p in people if not p["sure"]],
        title.ready.is_set() and bool(title.known) and not title.failed,
    )
    there = [
        s for s in (store.spots.at(title.shared, length, at), near(common.of(title.shared), length, at)) if s
    ]
    # nobody can find out later who that was
    maybe += cant_tell(dict.fromkeys(n for s in there for n in s[2]), sure + maybe, seen, title.known)
    mark = hashlib.sha256(SALT + f"{title.shared} {asker}".encode()).hexdigest()[:8]
    if store.spots.look(title.shared, length, at, sure, mark, maybe, seen, full, bool(there)) or there:
        common.tell(title.shared, [length, at, seen, sure, maybe, full])


def tell_who(body, asker):
    t = time.time()
    key, soon = body.get("title"), body.get("soon") is True
    title = find(key) if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{32}", key) else None
    if not title:
        return dict(error="unknown title"), 404
    # the cast photos can already be on their way while we look
    img = picture(body.get("image"))
    title.begin()
    hurry.append(1)
    try:
        with turn(person=True) as reader:
            found = reader.everybody(img)
        # the subtitles help to tell people apart
        spent = time.time() - t
        title.heard.wait(max(0, title.start + 2.5 - time.time()) if title.main else 12)
        while True:  # the first look at a title in two days: its cast photos may still be on their way
            people = faces.name(found, title.known, title.said, img.shape[1], title.scenes)
            late = time.time() - t
            if (
                sum(p["sure"] for p in people) == len(found)
                or title.ready.is_set()
                or late > 20
                or title.first.is_set()
                and (soon or late > (3 if title.likely.is_set() else 6))
            ):
                break
            title.ready.wait(0.1)
    finally:
        hurry.pop()
    # too much going on to say that we don't know them
    if found and not people and not title.first.is_set():
        raise Busy
    cast = {p["name"]: p for p in title.people}
    h, w = img.shape[:2]
    real = real_people(title, body)
    people = [
        dict(
            p,
            role=cast[p["name"]]["role"],
            photo=cast[p["name"]]["face"],
            box=[round(1000 * v / d) for v, d in zip(p["box"], (w, h, w, h))],
            **real.get(p["name"], {}),
        )
        for p in people
        if p["name"] in cast
    ]
    print(
        f"look: {len(found)} faces, {len(people)} names, {img.shape[1]} wide, {spent:.2f} s, {time.time()-t:.2f} s in all",
        flush=True,
    )
    at, length = number(body.get("at"), 0, 86400), number(body.get("length"), 60, 86400)
    if title.shared and at is not None and length:
        remember(title, round(length), round(at, 2), people, len(found), asker)
    return dict(
        people=people,
        faces=len(found),
        known=len(title.known),
        more=not title.ready.is_set(),
        voices=title.only_heard(),
    )


class Handler(BaseHTTPRequestHandler):
    timeout = 20
    server_version, sys_version = "xray", ""

    def log_message(self, *a):
        pass

    def answer(self, body, code=200):
        raw = json.dumps(body, ensure_ascii=False).encode()
        try:
            self.send_response(code)
            self.welcome()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)
        except OSError:
            pass  # the TV didn't wait

    def home(self):
        """Where somebody asks from. It only tells homes apart: nothing of it is written down."""
        try:
            ip = ipaddress.ip_address(self.client_address[0])
            # from outside anybody could write that header
            if PROXY and ip.is_private:
                ip = ipaddress.ip_address((self.headers.get(PROXY) or "").split(",")[-1].strip())
            return str(ipaddress.ip_network(f"{ip}/{64 if ip.version == 6 else 32}", strict=False))
        except ValueError:
            return ""

    def welcome(self):
        """Lets a web page read the answer, if it is one of ours. A browser asks for that first (OPTIONS)."""
        page = self.headers.get("Origin") or ""
        if page and page in WEB_APPS:
            self.send_header("Access-Control-Allow-Origin", page)
            self.send_header("Vary", "Origin")
            return True

    def do_OPTIONS(self):
        self.send_response(204)
        if self.welcome():
            for name, value in (
                ("Methods", "POST, GET"),
                ("Headers", "Content-Type, X-App"),
                ("Private-Network", "true"),
            ):
                self.send_header("Access-Control-Allow-" + name, value)
            self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def inside(self):
        """The path without /api, which may be left out, and without the key, or None without a right one. This machine itself may always ask how we are."""
        path = self.path[4:] if self.path.startswith("/api/") else self.path
        self.app = ""
        if not KEYS or path == "/health" and self.client_address[0] == "127.0.0.1":
            return path
        if not WRONG.ok(self.home(), 0):
            return None
        key, _, rest = path[1:].partition("/")
        self.app = KEYS.get(key, "")
        if not self.app:
            WRONG.ok(self.home())
        return "/" + rest if self.app else None

    def do_GET(self):
        patience.done(self.connection)
        path = self.inside()
        if path == "/health":
            self.answer(
                dict(
                    ok=True,
                    version=VERSION,
                    faces=len(met),
                    shares=common.on,
                    **store.counts(),
                    **(
                        dict(apps=uses.told(None if self.app == next(iter(KEYS.values())) else self.app))
                        if self.app
                        else {}
                    ),
                )
            )
        else:
            self.answer(dict(error="unknown"), 404)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        tell = {"/cast": tell_cast, "/look": tell_who}.get(self.inside())
        if not tell:
            return self.answer(dict(error="unknown"), 404)
        if not PER_HOME.ok(self.home()):
            return self.answer(dict(error="too often"), 429)
        if self.app:
            uses.count(self.app, self.home())
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= MOST:
            return self.answer(dict(error="wrong question: size"), 400)
        # browsers send that, apps don't
        if self.headers.get("Origin") and self.headers["Origin"] not in WEB_APPS:
            return self.answer(dict(error="this web page may not ask, see WEB_APPS"), 403)
        try:
            raw = self.rfile.read(n)
        except OSError:
            return
        patience.done(self.connection)
        if not room.acquire(blocking=False):
            return self.answer(dict(error="busy"), 503)
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise Wrong("not an object")
            said = tell(body, self.home())
            if self.app and tell is tell_who and isinstance(said, dict) and not said["more"]:
                uses.looked(self.app, any(p["sure"] for p in said["people"]))
            self.answer(*(said if isinstance(said, tuple) else (said,)))
        except (Wrong, ValueError, RecursionError) as e:
            self.answer(
                dict(error="wrong question: " + (str(e) if isinstance(e, Wrong) else type(e).__name__)), 400
            )
        except Busy:
            self.answer(dict(error="busy"), 503)
        except Exception as e:
            print("failed:", type(e).__name__, flush=True)
            self.answer(dict(error=type(e).__name__), 500)
        finally:
            room.release()


class Server(ThreadingHTTPServer):
    request_queue_size = 128

    def shutdown_request(self, request):
        patience.done(request)
        super().shutdown_request(request)

    def process_request(self, request, address):
        if threading.active_count() < ROOM + 42:
            patience.begin(request)
            return super().process_request(request, address)
        try:
            request.sendall(
                b'HTTP/1.0 503 Busy\r\nContent-Type: application/json\r\nContent-Length: 16\r\n\r\n{"error":"busy"}'
            )
        except OSError:
            pass
        self.shutdown_request(request)


def stop(*_):
    """Docker wants us to end: the numbers of the last minutes are written down first."""
    if uses.lock.acquire(timeout=3):
        uses.write()
    os._exit(0)


def forget(now):
    """Titles nobody watched for two days, and the faces only they needed. If there are very many faces, the oldest go sooner."""
    with titles_lock:
        for k in [k for k, t in titles.items() if t.used < now - 2 * DAY]:
            del titles[k]
        needed = {a for t in titles.values() for p in t.people for a in p["photos"][:2]} | {
            a for t in titles.values() for a in t.places
        }
    old = sorted((used, a) for a, (_, used) in list(met.items()) if a not in needed)
    for i, (used, a) in enumerate(old):
        if used < now - 2 * DAY or len(old) - i > 40000:
            met.pop(a, None)


def tidy():
    while True:
        time.sleep(3600)
        forget(time.time())
        store.tidy()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    cv2.setNumThreads(THREADS)
    threading.Thread(target=tidy, daemon=True).start()
    threading.Thread(target=uses.keep, daemon=True).start()
    if not casts.KEY:
        print("TMDB_KEY is missing: films will show far fewer people", flush=True)
    print("ready", store.counts(), f"{READERS} at once", flush=True)
    Server(("0.0.0.0", int(os.environ.get("PORT", "8791"))), Handler).serve_forever()
