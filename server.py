"""X-Ray server: gets one small picture of a paused video from an app and answers with the names of the people in it.

    POST /look  {ids, season, episode, at, length, pictures, people, roles, real, language, audio}  ->  {heading, cards, credit, next, hint; people: [{name, role, photo, ids, real, chance, sure, size, box, characters}], maybe, around, faces, known, empty, more, tmdb, voices, anime, voice, again}
    POST /cast  {ids, season, episode, length, people, roles, now, real, language}  ->  {title, people: [{name, role, photo, ids, real}], spots: [[length, second, [names], homes]], more, tmdb, voices, anime, hint}

An app only needs /look and shows its cards, see cards.py. pictures: [{at, image}], none at first: then the answer tells who was found around that second before.
next says what the app does now: wait so many seconds, add the pictures from these seconds, so wide, and ask again. Without next it's done. So all rules about that are
here, see what_next(), and apps don't need an update when they change. A picture the app couldn't take is only {at}. The rest of the answer is for apps that
make everything themselves: people are in the picture closest to at, around are others from the same scene, and maybe: [{photo, face, box, options}] are faces
it isn't sure about (doubt.py).
report: if somebody says that's not them, the app sends this back with the same question. Then that face isn't called that any more, see take_back().
/cast has everybody who plays in a title and all those places at once, and its title can be sent to /look instead of the ids: that's how apps did it before
version 1.3. They send one image, get no cards and no next, and maybe only with "maybe": true.
people, roles: a film's main actors on the person's own server and whom they play. now: somebody pressed, so the faces
are read at once and the answer doesn't wait for the rest of the cast. spots: who was found where before, by people who
watched this title here or, with SHARE_LISTS on (share.py), on any other server. An app can show them at once and send its
picture while they are on the screen.
soon: like now, for /look with title; whoever asks again gets the others. more: some of the cast is still being looked up, and with ids: somebody has no name yet. tmdb: some of
it is from TMDB, which wants to be named. voices: a cartoon, so nobody can be seen. box: where the face is in the picture:
left, top, width and height in thousandths. empty: there is nothing to see in the picture, as with copy-protected video, so people are those others found there.
ids: somebody's number at TMDB. hint: what would help, for whoever writes the app.
real: only if the app asks for it with "real": true, and only for a part that is somebody who lived: {name, about, born, photo, by, page,
ending: {about, died}} in that language. ending gives the end away, so it is for after the film.
anime: only with ANIME=1 (anime.py, drawn.py), an anime: the people are still the actors, and each has characters: [{id, name, picture, box, report}], the drawn ones
they speak in this picture. picture is on this server. A character nobody speaks is there under its own name. voices is true as in every cartoon, so apps that don't
know anime show the actors. voice: the language of those voices, the one of audio (en, eng, English) if AniList has it, else the one the anime was made in. more:
ask again with the same picture, in again seconds (with ids: next says so): a face there has no name yet, and the characters' own pictures aren't all read. The first
time anybody watches that anime here that takes a few seconds for the main ones, and up to a minute for all of them. Nothing of an anime goes onto the lists.

It only compares with the cast of that one title: with their photos, and with their faces in pictures from the title itself, which it finds with those
photos. The picture somebody sends is thrown away as soon as the faces are read. Only in memory, the numbers of those faces stay for two minutes and the
cut-out of a doubtful one for ten (doubt.py). Nothing about who asked is kept or written down. The faces of the
cast are read when somebody presses X-Ray, are only in memory, and gone two days after somebody last watched the title. What is saved is in store.py and spots.py. All settings are at the top of this file, in share.py and in cast.py.
"""

import base64, collections, contextlib, hashlib, importlib.util, ipaddress, itertools, json, os, queue, random, re, signal, threading, time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import cv2, numpy as np
import anime, cards, cast as casts, doubt, drawn, faces
from limit import Limit, Patience
from share import Shared
from spots import CUT, cant_tell, near, plain, together
from store import Store
from uses import Uses, nobody

VERSION = "1.5.1"
# bytes in one question: three pictures fit even with the best quality. The front doors have the same limit
MOST = 3_000_000
# so many pictures at the same time, about 350 MB of memory each
READERS = int(os.environ.get("READERS", "1"))
# processor cores for one picture; with one reader the cast photos get only one
THREADS = int(os.environ.get("THREADS", "2"))
# so many questions may be open at the same time; more are told to try again
ROOM = int(os.environ.get("ROOM", "48"))
# so many casts an hour are read as soon as a video starts, before anybody presses
AHEAD = int(os.environ.get("AHEAD", "12"))
# ANIME=1: an anime shows its characters and who speaks them. That takes the files in models/anime, onnxruntime and so much memory in all (0.7 GB with films and anime at once)
ANIME, ANIME_NEEDS = anime.ON, 1_000_000_000


def no_anime():
    """What keeps anime from being switched on here, in a few words, or nothing."""
    if not drawn.there():
        return "the files in models/anime are missing (python get_models.py anime)"
    if not importlib.util.find_spec("onnxruntime"):
        return "onnxruntime is missing (pip install -r requirements-anime.txt)"
    # what a container may use
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            most = open(path).read().strip()
        except OSError:
            continue
        if most.isdigit() and int(most) < ANIME_NEEDS:
            return f"this container may use {int(most) // 2**20} MB of memory, with anime the server takes up to {ANIME_NEEDS // 2**20}"
    return ""


if ANIME and no_anime():
    print("ANIME is left off:", no_anime(), flush=True)
    ANIME = False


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
# so many questions a minute from one home, 0: no limit. One pause can be ten
PER_HOME = Limit(int(os.environ.get("PER_HOME", "60")), 60)
WRONG = Limit(30, 60)  # wrong keys from one home, so nobody can try them all
# how a cast is put together: what was saved another way is read again
RULES = 3
# so many seconds from a pause it's still the same scene, and the two pictures that help most are from there
AROUND, BESIDE = 5, 4
# so many homes or servers looked at the same moment, and nobody has to look there any more, except this share
ENOUGH, AGAIN = 4, 0.1
# so many seconds after the first home a second one has to say "that's not them", or it counts as the same: whoever tries that out often has two addresses
LATER = 600
# in a picture less wide than the first some faces are too small, and with more than the second it finds nobody else
SMALL, WIDE = 1280, 1600
UNREAD = 6  # so many casts one home may have looked up at the same time
# so many new shows one home may have looked up at AniList at once, and as many again in two minutes: it allows few questions, and they are for everybody
NEW_ANIME = Limit(4 if PER_HOME.most else 0, 120)
# behind a proxy: the header it writes the visitor's address into, such as X-Forwarded-For
PROXY = os.environ.get("PROXY_HEADER", "").strip()
# web pages that may ask from a browser, such as https://jellyfin.example.com
WEB_APPS = [a.strip().rstrip("/") for a in os.environ.get("WEB_APPS", "").split(",") if a.strip()]
PAGE = "a web page that isn't in WEB_APPS"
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
album = doubt.Album()  # cut-outs of faces it isn't sure about
# the faces in the pictures of the last two minutes, in numbers
read, read_lock = collections.OrderedDict(), threading.Lock()
# {report: (title, [names], numbers of the face, second, length, when)} of the last hour: what somebody can say is wrong
claims = collections.OrderedDict()
# anime: who asks whether it is one (so desk stays free for the casts), who asks AniList which, who reads the characters' pictures, and those nobody waits for
gates, sketches, studies, leftovers = (
    ThreadPoolExecutor(4),
    ThreadPoolExecutor(2),
    ThreadPoolExecutor(2),
    ThreadPoolExecutor(1),
)
# anime: if a site didn't answer, it is asked again when somebody presses X-Ray after so many seconds
ASK_AGAIN = 180
# anime: those whose characters' pictures aren't all read by both models yet
unread, unread_lock = [], threading.Lock()
# anime: so many titles may wait for AniList, so many TVs for a character's picture that wasn't read yet, and so many of the photo line's eight may be busy with such pictures
sketching, fetching, reading = (
    threading.BoundedSemaphore(12),
    threading.BoundedSemaphore(12),
    threading.BoundedSemaphore(4),
)
# anime: {the address of a character's picture for a card: (the anime as an anime.Drawn, which character)}
drawn_faces = {}
# what the models for anime saw in a picture is kept apart from the faces of a filmed one
DRAWN = "drawn "


class Wrong(Exception):
    """The question makes no sense. hint: what to do about it."""

    def __init__(self, what, hint):
        super().__init__(what)
        self.hint = hint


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


def film_of(imdb, ids):
    """(whether it is from TMDB, who is in a film as {name: {role, photos, voice, id}}, None), the same for everybody who watches it: from TMDB if we have
    a key, else or if that doesn't work from Wikidata. imdb: its number there, or "tmdb" and the number at TMDB. If it's no film but an episode with these
    ids, nobody and what cast.show_of() says."""
    if casts.KEY:
        try:
            film = dict(Tmdb=imdb[4:]) if imdb.startswith("tmdb") else dict(Imdb=imdb)
            rows = store.noted(
                "titles",
                f"credits{RULES} {imdb}",
                lambda: {
                    p["name"]: dict(role=p["role"], photos=p["photos"], voice=p["voice"], id=p["id"])
                    for p in casts.credits(film)[1]
                },
                30,
            )
            if rows:
                return True, rows, None
            if ids and (own := casts.show_of(ids)):
                return False, {}, own
        except Exception as e:
            print("TMDB doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        if imdb.startswith("tmdb"):
            return False, {}, None
    return False, store.noted("titles", "film " + imdb, lambda: casts.film(imdb), 30), None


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
        # begun: when it began to learn their faces
        self.people, self.known, self.said, self.failed, self.begun, self.door, self.pen = (
            [],
            {},
            None,
            False,
            0,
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
        self.bare = False  # these are the numbers of a show, but which episode?
        # [[name, numbers of a face, {home that said so: when}, second]]: that's not them
        self.wrong = []
        # IMDb's number of the film or the whole show, and by language whom somebody plays in real life
        self.story, self.real = None, {}
        self.anime = None  # with ANIME: a Sketch if this may be an anime
        # with ANIME: whether TVmaze or TMDB call it a cartoon from the East, None if nobody said so yet
        self.east = None
        # with ANIME, for an anime: its subtitles until they are counted, and how often they name each character (anime.called)
        self.texts, self.called = None, None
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
                self.number, self.east = note.get("number"), note.get("east")
                self.sketch()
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
                        ids,
                    )
        except Exception as e:
            self.failed = True
            [e.set() for e in (self.who, self.heard, self.listed, self.ready)]
            print("cast failed:", type(e).__name__, str(e)[:80], flush=True)

    def told(self, new, whole=False):
        [e.set() for e in (self.who, self.heard, self.listed)]
        whole and self.whole.set()
        ANIME and desk.submit(self.count)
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
                    **(dict(east=self.east) if ANIME else {}),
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
        if ANIME and self.east is not False:
            self.texts = texts
        self.heard.set()

    def count(self):
        """For an anime: how often the subtitles name each character, as soon as both are known, who is in it and what is said."""
        state = self.anime and self.anime.drawn
        if not state or not self.heard.is_set():
            return
        try:
            self.called = anime.called(self, state, store)
        except Exception as e:
            print("anime: no subtitles:", type(e).__name__, str(e)[:80], flush=True)
        self.texts = None

    def own(self, ids, episode=None):
        """The numbers of the show, with season and episode, if the app sent those of the episode itself."""
        try:
            return desk.submit(casts.show_of, ids, episode).result(6)
        except Exception as e:
            print("whose episode this is:", type(e).__name__, str(e)[:60], flush=True)

    def show(self, ids, episode, sure=False):
        fits = True
        imdb = ids.get("Imdb")
        texts = desk.submit(casts.subtitles, imdb, *episode) if imdb else None
        more = desk.submit(casts.credits, ids, episode) if casts.KEY else None
        about = {} if ANIME else None
        try:
            self.shared, found, people, fits = casts.show(ids, *episode, about)
        except Exception as e:
            if not more:
                raise
            self.shared, found, people = None, imdb, []
            print("TVmaze doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        if not fits and not sure and (own := self.own(ids, episode)):
            return self.show(*own, True)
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
        self.ask_names()
        self.voices = voices_of(self.people)
        self.sketch(about)
        self.whole.set()
        self.who.set()
        self.lines(texts or found and self.people and desk.submit(casts.subtitles, found, *episode))
        self.told(", new", True)
        if late:
            self.until = time.time() + 900
        else:
            self.keep(found)

    def film(self, imdb, names, now, ids):
        self.shared = imdb
        self.story = imdb if imdb and imdb.startswith("tt") else None
        common.of(imdb)
        texts, rows = desk.submit(casts.subtitles, imdb) if self.story else None, (
            desk.submit(film_of, imdb, None if names else ids) if imdb else None
        )
        self.people = main = [dict(name=n, role="", photos=[], face="", voice=False) for n in names]
        # whether TMDB calls it a cartoon from the East
        kind = (
            gates.submit(store.noted, "titles", "anime kind " + imdb, lambda: anime.film_kind(imdb), 30)
            if ANIME and casts.KEY and imdb
            else None
        )
        self.asked = {p["name"]: desk.submit(self.look_up, p) for p in main[:12]}
        main and self.sketch(kind)
        main and self.who.set()
        self.early(now)
        if main:
            self.lines(texts)
        try:
            self.tmdb, rows, own = rows.result() if rows else (False, {}, None if main else self.own(ids))
        except Exception as e:
            if not main:
                raise
            rows = own = None
            print("Wikidata doesn't answer:", type(e).__name__, str(e)[:60], flush=True)
        if own and own[1]:
            return self.show(*own, True)
        # nobody: people from all episodes in one title would only be a mess
        if own:
            self.bare, self.shared = True, None
        mine = {plain(p["name"]): p for p in main}
        others = [
            dict(
                name=n,
                role=r["role"],
                photos=r["photos"],
                face="",
                voice=r.get("voice", False),
                id=r.get("id"),
            )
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
                        id=r.get("id"),
                    )
            self.voices = voices_of(main + others)
            self.known = {n: v for n, v in self.known.items() if n not in self.voices}
        self.people = main + others
        self.sketch(kind)
        self.who.set()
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
        if rows is None or self.bare:
            self.until = time.time() + 900
        else:
            self.keep(imdb)

    def sketch(self, about=None):
        """With ANIME: finds out in the background whether this is an anime and which (anime.py). It begins as soon as the people are known and before anybody is told
        so: whoever knows the people also knows whether to wait for that. about: what TVmaze said of the show, or what TMDB will say of the film.
        """
        if not ANIME or self.anime is not None:
            return
        job = about if isinstance(about, Future) else None
        try:
            if job:
                about = job.result(2)
            may = anime.known(self, store, about)
            # TVmaze or TMDB has to say it, and nobody's cast waits long for that
            if may == anime.ASK:
                job = gates.submit(anime.gate, self, store)
                may = job.result(2)
        # they may still do so, and no look waits for it
        except TimeoutError:
            self.anime = Sketch(self, None, False, job)
            return
        except Exception as e:
            self.anime = Sketch.later()
            return print("no anime:", type(e).__name__, str(e)[:60], flush=True)
        self.east = may
        if may is not False:
            self.anime = Sketch(self, about if about and "aired" in about else None, may is True)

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
                self.begun = time.time()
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
                # so next time they are one from the start
                self.one_person(self.same_face) and self.keep(self.story)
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
            self.one_person(self.same_names) and self.keep(self.story)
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

    def ask_names(self):
        """TMDB's other names of whoever is alone with the same part, all at once and for a second at most, so they are one person in the first answer already.
        Whoever isn't found in time is asked for again when nobody waits, see look_around()."""
        left = [p for p in self.people if p.get("alone") == "TVmaze"]
        jobs = {
            q["id"]: desk.submit(casts.other_names, q["id"])
            for q in self.people
            if q.get("alone") == "TMDB"
            and q.get("id")
            and any(casts.same_part(p["role"], q["role"]) for p in left)
        }
        if not jobs:
            return
        wait(jobs.values(), 1)
        known = {i: j.result() for i, j in jobs.items() if j.done() and not j.exception()}
        self.one_person(lambda p, q: plain(p["name"]) in known.get(q.get("id"), ()))

    def one_person(self, same):
        """Somebody TVmaze and TMDB know under different names, with the same part. Whether there was one."""
        before = len(self.people)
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
                id=q.get("id"),
                alone=None,
                photos=p["photos"] or ([] if p["voice"] else q["photos"]),
            )
            self.people = [r for r in self.people if r is not q]
            print("one person:", p["name"], "=", q["name"], flush=True)
        return len(self.people) < before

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


class Sketch:
    """Whether a title is an anime and which, asked in the background, away from all other questions: AniList allows few. done: now that is known. drawn: its characters
    (anime.Drawn), or None if it is none or if nobody answered: then again is when to ask once more. sure: TVmaze or TMDB call it a cartoon from the East, so a look
    waits for the answer."""

    def __init__(self, title, about=None, sure=True, job=None):
        """job: TVmaze or TMDB is still being asked whether it is one at all. Until then it takes nobody's place at AniList."""
        self.done, self.drawn, self.again, self.sure = threading.Event(), None, 0, sure
        if job:
            job.add_done_callback(lambda job: self.heard(title))
        else:
            self.begin(title, about)

    def heard(self, title):
        """They answered, or didn't. What they said is noted by now."""
        try:
            may = anime.known(title, store)
        except Exception:
            may = anime.ASK
        if may == anime.ASK:
            self.again = time.time() + ASK_AGAIN
            return self.done.set()
        title.east = may
        if may is False:
            return self.done.set()
        self.begin(title, None)

    def begin(self, title, about):
        # too many at once, from this home or in all
        if (
            anime.new(title, store)
            and not NEW_ANIME.ok(title.asker or "")
            or not sketching.acquire(blocking=False)
        ):
            self.again = time.time() + 60
            return self.done.set()
        try:
            sketches.submit(self.look, title, about)
        except RuntimeError:
            sketching.release()
            self.again = time.time() + 60
            self.done.set()

    @classmethod
    def later(cls, seconds=ASK_AGAIN):
        """One that nobody answered: to be asked again after so many seconds."""
        self = cls.__new__(cls)
        self.done, self.drawn, self.again, self.sure = threading.Event(), None, time.time() + seconds, False
        self.done.set()
        return self

    def look(self, title, about):
        t = time.time()
        try:
            self.drawn = anime.find(title, store, about)
            if self.drawn:
                print(f"anime: {len(self.drawn.people)} characters, {time.time()-t:.1f} s", flush=True)
                self.more(title, about)
                warm(self.drawn)
        except Exception as e:
            self.again = time.time() + ASK_AGAIN
            print("no anime:", type(e).__name__, str(e)[:80], flush=True)
        finally:
            sketching.release()
            self.done.set()
        title.count()
        if not self.drawn and not self.again:
            title.texts = None  # it is no anime

    def more(self, title, about):
        """Where TVmaze has a picture of these characters, too."""
        if self.drawn.twice:
            return
        try:
            self.drawn.twice = anime.twice(anime.maze_pictures(title, store, about), self.drawn.people)
        except Exception as e:
            print("anime: no pictures from TVmaze:", type(e).__name__, str(e)[:80], flush=True)


def sketched(title, patience):
    """The anime a title is, as its characters (anime.Drawn). None if it is none, as far as anybody knows; False if that is still being found out."""
    search = title.anime
    if search is None:
        return None
    # nobody answered then: once more
    if search.done.is_set() and search.drawn is None and search.again and search.again < time.time():
        title.anime = search = (
            Sketch(title)
            if title.east
            else Sketch(title, None, False, gates.submit(anime.gate, title, store))
        )
    # for what only Wikidata can tell nobody waits
    if not search.done.is_set() and (not search.sure or not search.done.wait(max(0, patience))):
        return False if search.sure else None
    return search.drawn


def warm(state, person=False):
    """Loads the models for anime and reads the pictures of an anime's characters, if that isn't done or going on: at once if somebody pressed, else only if little is
    going on, like Title.early()."""
    now = time.time()
    with state.lock:
        if person:
            state.wanted = now
            state.waited = state.waited or now
        if state.begun and not (state.ready.is_set() and state.again and state.again < now):
            return
        if not person:
            if not AHEAD or photos.queue.qsize() or len(ahead) == ahead.maxlen and ahead[0] > now - 3600:
                return
            ahead.append(now)
        # study() knows better in a moment
        state.begun, state.again, state.waited, state.todo = (
            now,
            0,
            now if person else 0,
            max(
                1,
                min(len(state.people), sum(p["main"] for p in state.people) + drawn.OTHERS) - len(state.own),
            ),
        )
    try:
        studies.submit(study, state)
    except RuntimeError:
        state.begun = 0


def study(state):
    """The pictures of an anime's characters that are needed to compare faces. Then all of them by both models, which finds more, when nobody waits for another anime."""
    t = time.time()
    try:
        reader = drawn.get(THREADS, 120)
        if reader is None:
            state.begun = 0
            return  # the models don't load: the next look tries again
        state.names(reader)
        first, more = state.needed()
        state.todo = sum(n not in state.own for n in first)
        if first:
            read_all(state, first, reader, True)
            state.done(reader, first, False)
        state.todo, state.spent, state.read = len(more), 0.0, 0
        state.ready.set()
        print(
            f"anime: the tagger knows {len(state.known)} of {len(state.people)} characters by name, the pictures of {len(state.own)} are read, {time.time()-t:.1f} s",
            flush=True,
        )
        with unread_lock:
            unread.append(state)
        leftovers.submit(study_more, reader)
    except Exception as e:
        state.begun = 0
        print("anime: no pictures of the characters:", type(e).__name__, str(e)[:80], flush=True)


def study_more(reader):
    """All pictures of an anime's characters by both models: one anime after the other, first the one somebody waits for."""
    t = time.time()
    with unread_lock:
        state = max(unread, key=lambda s: s.hoped)
    try:
        places = state.needed()[1]
        read_all(state, places, reader, False)
        state.done(reader, places, True)
        print(
            f"anime: the pictures of {len(state.own)} characters are read by both models, {time.time()-t:.1f} s",
            flush=True,
        )
    except Exception as e:
        print("anime: not all pictures of the characters:", type(e).__name__, str(e)[:80], flush=True)
    finally:
        state.whole.set()
        with unread_lock:
            unread.remove(state)


def hoping():
    """Whether somebody in front of a TV has a face without a name and waits for those pictures: the app asks again every twenty seconds at least. Then they are read without rests."""
    with unread_lock:
        return any(s.hoped > time.time() - 30 for s in unread)


def read_all(state, places, reader, waited):
    """The pictures of these characters, as far as they come. waited: somebody may wait for them, so they are read only by CCIP, a few are on their way while one is read, and they go
    before the extras of other titles. So they do later if somebody hopes for them."""
    jobs = collections.deque()

    def rest(job):
        try:
            job.result()
        except Exception as e:
            print("a character's picture failed:", type(e).__name__, str(e)[-80:].strip(), flush=True)
        state.todo = max(0, state.todo - 1)

    for i, n in enumerate(
        [n for n in places if n not in state.own or not waited and state.own[n].shape[1] == drawn.CCIP]
    ):
        rush = hoping() if not waited else state.wanted > time.time() - 120
        many = waited or rush
        if many:
            reading.acquire()
        jobs.append(
            photos.add(
                (100 if waited and rush else 900 if rush else 3000) + i, learn_drawn, state, n, reader, waited
            )
        )
        if many:
            jobs[-1].add_done_callback(lambda job: reading.release())
        while len(jobs) >= (4 if many else 1):
            rest(jobs.popleft())
    while jobs:
        rest(jobs.popleft())


def own_picture(state, n, patience, back=False, twice=False):
    """A character's own picture from AniList, or the one TVmaze has (twice), no longer than 640 pixels, or an error."""
    kept = state.raw.get((n, twice))
    raw = (
        kept[0]
        if kept
        else casts.get(state.twice[n] if twice else state.people[n]["picture"], patience, back)
    )
    w, h = drawn.size(raw)
    if not (32 <= w <= 4000 and 32 <= h <= 4000) or (img := drawn.unpacked(raw)) is None:
        raise ValueError("not a picture")
    return drawn.small(img, widest=False), raw


def learn_drawn(state, n, reader, waited=True):
    """One character's own pictures: as numbers to compare faces with, and a small square of AniList's for the card. waited: only by CCIP, and the files stay until they are read by
    both models. If nobody waits for it, it takes one processor core on average: the models use all of THREADS, so it rests after each one.
    """
    both, rush, parts, square, took = (
        not waited,
        state.wanted > time.time() - 120 if waited else hoping(),
        [],
        None,
        0.0,
    )
    for twice in (False, True)[: 1 + (n in state.twice)]:
        try:
            img, raw = own_picture(state, n, 20, not rush, twice)
            before = state.raw.get((n, twice))
        except Exception:
            if not twice:
                raise
            continue  # TVmaze's only makes it better
        t = time.time()
        with turn():
            began = time.time()
            numbers, face, seen = reader.own(img, both, before and before[1])
            took += time.time() - began
        parts.append(numbers)
        square = square or drawn.card(img, face)
        if waited:
            state.raw[n, twice] = raw, seen
        if not rush:
            time.sleep((time.time() - t) * max(0, THREADS - 1))
    state.learned(n, np.concatenate(parts), square, took)


def face_of(state, n):
    """Where an app gets a character's picture for a card: on this server, so no TV ever asks AniList, at an address nobody can guess."""
    token = hashlib.sha256(SALT + f"drawn {state.number} {state.people[n]['id']}".encode()).hexdigest()[:32]
    drawn_faces[token] = state, n
    return "/look?face=" + token


def drawn_face(token):
    """That picture, or None. If the character's own wasn't read yet, it is fetched now. Only so many TVs may wait for that, and one that didn't come isn't asked for again for
    five minutes: so a slow AniList can't hold up the answers for films."""
    state, n = drawn_faces.get(token, (None, None))
    if state is None:
        return None
    if (
        n not in state.shown
        and state.missed.get(n, 0) < time.time() - 300
        and fetching.acquire(blocking=False)
    ):
        try:
            img, _ = own_picture(state, n, 10)
            reader = drawn.reader
            n in state.shown or state.learned(n, None, drawn.card(img, reader and reader.biggest(img)[1]))
        except Exception as e:
            state.missed[n] = time.time()
            print("a character's picture failed:", type(e).__name__, flush=True)
        finally:
            fetching.release()
    return state.shown.get(n)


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
    ids = {str(k).lower(): str(v or "").strip() for k, v in ids.items()} if isinstance(ids, dict) else {}
    ids = {k: ids[k.lower()] for k, form in IDS.items() if re.fullmatch(form, ids.get(k.lower(), ""))}
    episode = None
    if body.get("episode") is not None:
        episode = number(body.get("season"), 0, 9999), number(body["episode"], 0, 99999)
        if None in episode:
            raise Wrong(
                "season or episode", "Both have to be numbers, such as 1 and 2, without quotation marks."
            )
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
        raise Wrong(
            "no ids",
            'Send at least one of these: "ids": {"Imdb": "tt0120737", "Tvdb": "75760", "Tmdb": "1100"}. For an episode those of the show, with season and episode.',
        )
    # only for titles without another
    if ids.get("Imdb") or episode and ids.get("Tvdb"):
        ids.pop("Tmdb", None)
    return dict(ids=ids, episode=episode, people=listed)


def title_for(body, now, asker):
    """The title a question is about, by its numbers: the same one for everybody who sends the same."""
    want, roles = wanted(body), body.get("roles")
    roles = (
        {n: r[:80] for n, r in roles.items() if n in want["people"] and isinstance(r, str)}
        if isinstance(roles, dict)
        else {}
    )
    return find(
        hashlib.sha256(json.dumps([want, roles] if roles else want).encode()).hexdigest()[:32],
        want,
        now,
        roles,
        asker,
    )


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


def person(p, real, **more):
    """Somebody of the cast, as an app gets them."""
    return {
        "name": p["name"],
        "role": p["role"],
        "photo": p["face"],
        "ids": {"Tmdb": str(p["id"])} if p.get("id") else {},
        **more,
        **real.get(p["name"], {}),
    }


when = lambda body: (number(body.get("at"), 0, 86400), number(body.get("length"), 60, 86400))


def unusable(body):
    """What is wrong with at and length, in a few words: ["length: missing"]. So whoever writes the app knows where to look, and the numbers themselves are written down nowhere."""
    out = []
    for name, good in zip(("at", "length"), when(body)):
        v = body.get(name)
        if good is None:
            out.append(
                f"{name}: "
                + (
                    "missing"
                    if v is None
                    else (
                        "a text"
                        if isinstance(v, str)
                        else (
                            "not a number"
                            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v
                            else (
                                "more than a day, perhaps in milliseconds"
                                if v > 86400
                                else "below zero" if v < 0 else "less than a minute"
                            )
                        )
                    )
                )
            )
    return out


def advice(title, body, img=None, nothing=False, missing=False, anime=False, dark=False, off=0, alone=False):
    """{hint: what would help to find more people, trouble: the same in a few words, which do_POST takes out for uses.py}, or nothing if all is well. anime: its
    characters are found in a small picture and never go onto a list. dark: nearly all of it is black. off: how many seconds after the pause the picture is from. alone: the
    app couldn't take those from close by."""
    said = {}
    if title.failed:
        said[""] = "TVmaze, TMDB or Wikidata doesn't answer right now. Ask again in a minute."
    elif title.bare:
        said["shows without season and episode"] = (
            "These are the numbers of a show, so send season and episode too."
        )
    elif anime:
        pass
    elif title.whole.is_set() and not title.people:
        said["titles nobody knows"] = (
            "Nobody knows who plays in this. For an episode, send the numbers of the show, with season and episode."
            + ("" if casts.KEY else " This server has no TMDB_KEY, so there are many films it doesn't know.")
        )
    if missing:
        said["pictures the app couldn't take"] = (
            "None of the pictures had an image. If that happens with every video, look at how your app takes them. Copy-protected ones don't give any."
        )
    if nothing:
        said["black pictures"] = "There is nothing to see in this picture, as with copy-protected video." + (
            "" if anime else " people are those whom others found there."
        )
    elif img is not None and img.shape[1] < SMALL and not anime:
        said[f"pictures under {SMALL} pixels wide"] = (
            f"This picture is only {img.shape[1]} pixels wide. With {WIDE} it finds more people."
        )
    if dark:
        said["mostly black pictures"] = (
            "This picture is nearly all black. If the video isn't, your app takes the screen without the video in it."
        )
    if abs(off) > 1:
        said["paused pictures from another second"] = (
            f"This picture is from {abs(off):.1f} seconds {'after' if off > 0 else 'before'} the pause, so it can show somebody else. The one on the screen is best."
        )
    if alone:
        said["pauses without the pictures from close by"] = (
            "The pictures from a few seconds before and after had no image. Whoever looks away in the paused one is mostly found there."
        )
    if img is not None and None in when(body) and not anime:
        said.update(
            {
                "pictures without at or length": f"Send at and length too, both in seconds ({', '.join(unusable(body))}). Then whoever pauses there next sees these names at once.",
                **dict.fromkeys(unusable(body), ""),
            }
        )
    if anime and img is not None and when(body)[0] is None:
        said["anime pictures without at"] = (
            "Send at too, in seconds: without it nobody can say that a name is wrong."
        )
    return dict(hint=" ".join(filter(None, said.values())), trouble=[w for w in said if w]) if said else {}


def tell_cast(body, asker, app):
    now = body.get("now") is True
    title = title_for(body, now, asker)
    if now:
        title.who.wait(20)
    # the app has the main people of a film itself, so the others can come later
    else:
        title.listed.wait(max(0.1, title.start + 3 - time.time()) if title.main else 20)
    spots, real = spots_of(title, when(body)[1]), real_people(title, body)
    state = sketched(title, 3) if ANIME and title.who.is_set() else None
    # an anime: its characters are found in the picture itself, never on a list
    if state:
        warm(state, now)
        spots = []
    return dict(
        title=title.key,
        people=[person(p, real) for p in title.people],
        spots=[s[:4] for s in spots],
        more=not title.whole.is_set(),
        tmdb=title.tmdb,
        voices=title.only_heard() or bool(state),
        **(dict(anime=True) if state else {}),
        **advice(title, body, anime=bool(state)),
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


# what else apps save pictures as
KINDS = ((b"\x89PNG", "a PNG"), (b"RIFF", "a WebP"), (b"GIF8", "a GIF"), (b"BM", "a bitmap"))


def picture(text):
    if not isinstance(text, str):
        raise Wrong("no picture", "image has to be a JPEG as base64 text.")
    # as a web page has it, and base64 for addresses
    text = (text.partition(",")[2] if text.startswith("data:") else text).replace("-", "+").replace("_", "/")
    try:
        raw = base64.b64decode(text + "==")  # some leave the last = out, and too many don't matter
    except ValueError:
        raise Wrong("not a picture", "image isn't complete base64 text.") from None
    if raw[:2] != b"\xff\xd8":
        raise Wrong(
            "not a JPEG",
            "image is "
            + next((name for start, name in KINDS if raw.startswith(start)), "something else")
            + ". It has to be a JPEG as base64 text.",
        )
    w, h = size_of(raw)
    if not (160 <= w <= 2560 and 90 <= h <= 1440 and w / 4 <= h <= w * 2):
        raise Wrong(
            "not a JPEG of a video",
            (
                f"This picture is {w} x {h}. 2560 x 1440 is the most, and {WIDE} wide is best."
                if w and h
                else "This JPEG is broken."
            ),
        )
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise Wrong("broken picture", "This JPEG is broken.")
    return img


def empty(img):
    """Whether there is nothing to see in a picture, except perhaps for some text or buttons: copy-protected video gives such pictures, most of them black."""
    parts = (
        cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (320, 180), interpolation=cv2.INTER_AREA)
        .astype(np.float32)
        .reshape(18, 10, 32, 10)
        .swapaxes(1, 2)
        .reshape(-1, 100)
    )
    # of 1,800 pictures from films and shows only those that really are black
    return (parts.std(1) < 1).mean() > 0.85


def black(img):
    """How much of a picture is black. Of 35 real pauses without a face the darkest had half of it, a screen without its video has nine tenths."""
    return float(
        (
            cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (160, 90), interpolation=cv2.INTER_AREA) < 8
        ).mean()
    )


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


def scene_of(title, at, length, asker, but=0):
    """{name: second} of whoever was found around there before, the closest first, except whom this home said isn't there. but: not from the very same picture, when it is
    being looked at now."""
    if at is None:
        return {}
    near_by = sorted(
        (s for s in spots_of(title, length) if but <= abs(s[1] - at) <= AROUND), key=lambda s: abs(s[1] - at)
    )
    out = {}
    not_them = {
        n for n, _, homes, s in title.wrong if asker in homes and s is not None and abs(s - at) <= 2 * AROUND
    }
    for s in near_by:
        [out.setdefault(n, s[1]) for n in s[2] if n not in not_them]
    return out


def around(title, body, asker, waited=False):
    """What /look says without looking. waited: the cast was already waited for."""
    waited or title.who.wait(1 if "title" not in body and body.get("at") is not None else 8)
    cast, real = {p["name"]: p for p in title.people}, real_people(title, body)
    old = "title" in body
    length = when(body)[1]
    report = lambda n, s: {} if old else dict(report=claim(title, [n], None, s, length, asker))
    return dict(
        people=[
            person(cast[n], real, sure=True, **report(n, s))
            for n, s in scene_of(title, *when(body), asker).items()
        ],
        more=not title.whole.is_set(),
        tmdb=title.tmdb,
        voices=title.only_heard(),
    )


def faces_in(text, img):
    """The faces in a picture and their numbers. The same picture often comes again, because its cast was still being learned or with two others, so they stay for two minutes."""
    key, now = hashlib.sha256(text.encode()).digest(), time.time()
    with read_lock:
        while read and next(iter(read.values()))[0] < now - 120:
            read.popitem(last=False)
        if key in read:
            return read[key][1]
    with turn(person=True) as reader:
        found = reader.everybody(img)
    with read_lock:
        read[key] = now, found, {}
        read.move_to_end(key)
        while len(read) > 300:
            read.popitem(last=False)
    return found


def counted(text, title, why, app, home, trouble=()):
    """(what this picture counted as until now for this title, app and home, None if it's new, what it counts as from now on, which of this trouble it didn't have yet), see
    uses.nobody(). It often comes more than once, see faces_in(). Then the last answer counts, because by then the app has sent the rest of the scene, but whoever was found stays found.
    """
    with read_lock:
        seen, _, there = read.get(hashlib.sha256(text.encode()).digest(), (0, 0, {}))
        whose = title, app, home
        before = there.get(whose) if seen // DAY == time.time() // DAY else None
        if before != "":
            there[whose] = why
        had = there.setdefault((*whose, "trouble"), set()) if before is not None else set()
        new = [w for w in trouble if w not in had]
        there[*whose, "trouble"] = had | set(new)
        return before, there[whose], new


def pictures_of(body):
    """([(second, picture as text)], the closest to the pause first, how many the app tried to take). One without image is one it couldn't take. image alone is the
    paused one."""
    at, sent = when(body)[0], body.get("pictures")
    if not sent or "title" in body:
        return ([(at, body["image"])], 1) if body.get("image") is not None else ([], 0)
    if (
        not isinstance(sent, list)
        or len(sent) > 5
        or not all(
            isinstance(p, dict) and (p.get("at") is None or number(p["at"], 0, 86400) is not None)
            for p in sent
        )
    ):
        raise Wrong("pictures", 'pictures has to look like [{"at": 300, "image": "…"}], five at most.')
    there = [(at if p.get("at") is None else p["at"], p["image"]) for p in sent if p.get("image") is not None]
    return sorted(there, key=lambda p: abs(p[0] - at) if at is not None and p[0] is not None else 0), len(
        sent
    )


def enough(title, at, length):
    """Whether so many looked at this very moment already that nobody has to look again: the names come from the list, and the app doesn't even take a picture. Every
    tenth time it does anyway, because all servers make the same mistakes and a newer version may find somebody they all missed. So it does for as long as we know
    the title, if somebody said that a name around there is wrong. A new server on the shared list counts as one look, whatever it sends.
    """
    if any(s is not None and abs(s - at) <= AROUND for _, _, _, s in title.wrong):
        return False
    return (
        any(s[3] >= ENOUGH and abs(s[1] - at) <= 0.5 for s in spots_of(title, length))
        and random.random() >= AGAIN
    )


def what_next(title, body, said, tried):
    """{pictures: [seconds], width: pixels, wait: seconds}: what the app does before it asks again, or nothing if it's done. tried: so many pictures it took or
    couldn't take."""
    at, length = when(body)
    out = {}
    if said["voices"] or said.get("empty") or title.whole.is_set() and not title.people:
        return out
    if not tried:
        return out if at is None or enough(title, at, length) else dict(pictures=[at], width=WIDE)
    if tried == 1 and at is not None:  # the rest of the scene, unless somebody looked there before
        looked_at = [s[1] for s in spots_of(title, length)] if length else []
        seconds = [
            round(s, 1)
            for s in (at - BESIDE, at + BESIDE)
            if 0 <= s <= (length or 86400) - 1 and not any(abs(s - o) <= 1.5 for o in looked_at)
        ]
        if seconds:
            out.update(pictures=seconds, width=WIDE)
    # it is still learning their faces, the main people first. So the later, the less changes
    age = time.time() - title.begun
    if said["more"] and age < 60:
        out["wait"] = max(2, round(age / 3))
    return out


def beside(title, others, length, asker):
    """[(second, who is surely in it)] of the pictures from close by."""
    out = []
    for at, text, img in others:
        found = faces_in(text, img)
        if not found and empty(img):
            continue
        people = [
            p
            for p in faces.name(
                found, title.known, title.said, img.shape[1], title.scenes, wrong=wrong_for(title, asker, at)
            )
            if p["name"] in {q["name"] for q in title.people}
        ]
        out.append((at, [p["name"] for p in people if p["sure"]]))
        if title.shared and length:
            remember(title, round(length), round(at, 2), people, len(found), asker)
    return out


def claim(title, names, numbers, at, length, asker, box=None):
    """What an app sends back if that's not them. The same again if the same home asks the same again."""
    token, now = (
        hashlib.sha256(SALT + repr((title.key, names, at, length, asker, box)).encode()).hexdigest()[:24],
        time.time(),
    )
    with read_lock:
        claims[token] = title.key, names, numbers, at, length, now
        claims.move_to_end(token)
        while len(claims) > 10000 or next(iter(claims.values()))[5] < now - 3600:
            claims.popitem(last=False)
    return token


def agreed(homes):
    """Whether two homes said so, see LATER. homes: {home: when it said so, by a clock that nobody sets}."""
    return max(homes.values()) - min(homes.values()) >= LATER


def take_back(title, token, asker):
    """Somebody says that's not them. For that home the face isn't called that again as long as we know the title, and as soon as a second home says so, it counts for all
    others too, see agreed(): then the name leaves the list around there, however many looks agreed on it, because every server makes the same mistake with the same face.
    How many names that were."""
    with read_lock:
        said = claims.pop(token, None) if isinstance(token, str) else None
    if not said or said[0] != title.key:
        return 0
    _, names, numbers, at, length, _ = said
    # without a face, for a name from the list, only the place counts
    alike = lambda v, s: (
        faces.same_face([v], [numbers])
        if v is not None and numbers is not None
        else v is numbers and None not in (s, at) and abs(s - at) <= AROUND
    )
    for name in names:
        with title.pen:
            there = next((w for w in title.wrong if w[0] == name and alike(w[1], w[3])), None)
            # a new one, because others may be reading the old one
            if there:
                there[2] = {asker: time.monotonic(), **there[2]}
            elif len(title.wrong) < 500:
                there = [name, numbers, {asker: time.monotonic()}, at]
                title.wrong.append(there)
        everybody = bool(there) and agreed(there[2])
        print(
            f"reported: a wrong name, by {len(there[2]) if there else 0} homes{', so for everybody' if everybody else ''}",
            flush=True,
        )
        # an anime's characters are on no list
        if everybody and title.shared and at is not None and length and not name.startswith("anilist:"):
            for l, s, seen, left in store.spots.strike(title.shared, round(length), at, name, AROUND):
                common.tell(title.shared, [l, s, max(seen, 1), left, [], True])
    return len(names)


def wrong_for(title, asker, at):
    """[(name, numbers)]: which faces in a picture from this second aren't called that, see faces.name(). Of a name from the list nobody knows the face, so there nobody is
    called that for a few seconds."""
    return [
        (n, v)
        for n, v, homes, s in title.wrong
        if (asker in homes or agreed(homes))
        and (v is not None or None not in (s, at) and abs(s - at) <= AROUND)
    ]


def told(title, body, said, after=None):
    """The answer. For the new way with cards and with what the app does next. after: that, for an anime, which has rules of its own."""
    if "title" in body:
        return said
    at, length = when(body)
    source = "tmdb" if title.tmdb else "tv" if title.two() else "film"
    after = what_next(title, body, said, pictures_of(body)[1]) if after is None else after
    if said.get("anime") and not title.people:
        source = None  # nobody but AniList knows who is in it
    return {
        **cards.of(
            said,
            body.get("language"),
            source,
            title.whole.is_set() and not title.people and not said.get("anime"),
            bool(after),
            bool(at and length and at >= cards.END * length),
        ),
        **(dict(next=after) if after else {}),
        **said,
    }


def drawn_in(text, img, state, reader):
    """(what the tagger sees in a paused picture of an anime, the numbers of the faces in it by both models, where those faces are). Like faces_in(), it stays for two minutes:
    the same picture comes again while the characters' own pictures are read. The tagger only looks if there are any faces, or if it knows somebody of this anime by name. What wasn't
    looked at is None. Each step takes its own turn."""
    key, now = hashlib.sha256((DRAWN + text).encode()).digest(), time.time()
    with read_lock:
        while read and next(iter(read.values()))[0] < now - 120:
            read.popitem(last=False)
        # also if nothing is looked at yet, so the picture is only counted once
        seen, numbers, boxes = read.setdefault(key, (now, (None, None, []), {}))[1]
    ask, compare = seen is None and bool(state.known), numbers is None
    if not ask and not compare:
        return seen, numbers, boxes
    small, cuts = drawn.small(img), None
    try:
        if compare:
            with turn(person=True):
                cuts, found = reader.cuts(small)
        if ask or cuts:
            with turn(person=True):
                squares = reader.squares(small)
            seen = squares.mean(0)
        if cuts is not None:
            with turn(person=True):
                numbers, boxes = (
                    np.concatenate([reader.numbers(small, cuts), reader.parts(squares, small, cuts)], 1)
                    if cuts
                    else np.zeros((0, 2 * drawn.CCIP), np.float32)
                ), found
    except Busy:
        if seen is None:
            raise  # else the names the tagger knows are better than nothing
    finally:
        if seen is not None or numbers is not None:
            with read_lock:
                read[key] = now, (seen, numbers, boxes), read[key][2] if key in read else {}
                read.move_to_end(key)
                while len(read) > 300:
                    read.popitem(last=False)
    return seen, numbers, boxes


def tell_drawn(title, body, asker, state, shots, tried, t):
    """What /look says of an anime: the characters in the paused picture, under who speaks them. state: its characters (anime.Drawn), or False while AniList is still
    being asked. Only the paused picture counts, no wider than drawn.WIDE. Nothing goes onto the lists: a drawn face is found again at once, and other servers
    couldn't check it. A name somebody reports is "anilist:" and the character's number, without a face: so it isn't said again around there.
    """
    old, (at, length) = "title" in body, when(body)
    marked = not old or body.get("maybe") is True
    again = lambda said, after: said if old else told(title, body, said, after)
    if state is False:
        return again(
            dict(people=[], faces=0, known=0, more=True, tmdb=title.tmdb, voices=True, anime=True),
            dict(wait=2),
        )
    state = anime.keep(state)
    warm(state, True)
    heard = anime.tongue(body.get("audio"))
    spoken = state.spoken(heard)
    base = dict(tmdb=title.tmdb, voices=True, anime=True, **(dict(voice=spoken) if spoken else {}))
    if not shots:
        return again(
            dict(
                people=[],
                more=False,
                **base,
                **(dict(empty=True) if tried else {}),
                **advice(title, body, missing=tried > 0, anime=True),
            ),
            dict(pictures=[at], width=drawn.WIDE) if not tried and at is not None else {},
        )
    # an app with two servers may give each only ten seconds
    (second, text), *_ = shots
    img = picture(text)
    reader = drawn.get(THREADS, t + 8 - time.time())
    if reader is None:
        loading = drawn.loading is not None and not drawn.loading.done()
        return again(dict(people=[], faces=0, known=0, more=loading, **base), dict(wait=2) if loading else {})
    # the few pictures that are needed are mostly read within that time
    state.names(reader)
    state.needed()[0] or state.ready.set()
    state.begun and state.ready.wait(max(0, min(4, t + 7 - time.time())))
    blank = empty(img)
    seen, numbers, boxes = drawn_in(text, img, state, reader)
    found = state.who(seen, numbers, title.called)
    called = lambda n: f"anilist:{state.people[n]['id']}"
    taken = {name for name, _ in wrong_for(title, asker, second)}
    there = {n: v for n, v in found.items() if called(n) not in taken}
    if not found and not boxes and blank:
        return again(
            dict(
                people=[],
                faces=0,
                known=state.count(title.called),
                empty=True,
                more=False,
                **base,
                counts=(DRAWN + text, title.key),
                **advice(title, body, img, True, anime=True),
            ),
            {},
        )
    report = lambda *places: (
        dict(report=claim(title, [called(n) for n in places], None, second, length, asker))
        if marked and second is not None
        else {}
    )
    people, places = {}, {}
    for n in sorted(there):  # the main characters first, as AniList has them
        c = state.people[n]
        face = there[n][1]
        actor = anime.voice(c, state.home, heard)[0]
        listed = anime.listed(actor, title.people) if actor else None
        name = listed["name"] if listed else actor or c["name"]
        p = people.setdefault(
            name,
            dict(
                name=name,
                role="",
                photo=listed["face"] if listed else "",
                ids={"Tmdb": str(listed["id"])} if listed and listed.get("id") else {},
                sure=True,
                characters=[],
            ),
        )
        p["characters"].append(
            {
                "id": c["id"],
                "name": c["name"],
                "picture": face_of(state, n),
                **({"box": boxes[face]} if face is not None else {}),
                **report(n),
            }
        )
        places.setdefault(name, []).append(n)
    for name, p in people.items():
        p["role"] = ", ".join(c["name"] for c in p["characters"] if c["name"] != name)
        p.update(report(*places[name]))
        box = next((c["box"] for c in p["characters"] if "box" in c), None)
        if box:
            p["box"] = box
    # a face has no name yet. It may get one once the characters' own pictures are read, and a third more do by both models, so it is worth asking again
    hope = numbers is None or len(numbers) > len(found)
    if hope and not state.whole.is_set():
        state.hoped = time.time()
    left = hope and state.left()
    more = bool(left) and left <= 90
    wait = max(2, min(20, round(left))) if more else 0
    print(
        f"look: an anime, {len(boxes)} faces, {len(there)} characters, {sum(v[0] is not None for v in there.values())} by name and {sum(v[1] is not None for v in there.values())} by face, {img.shape[1]} wide, {time.time()-t:.2f} s",
        flush=True,
    )
    said = dict(
        people=list(people.values()),
        faces=max(len(boxes), len(there)),
        known=state.count(title.called),
        more=more,
        **(dict(again=wait) if more else {}),
        **base,
        counts=(DRAWN + text, title.key),
        taken=bool(found) and not there,
        **advice(title, body, img, anime=True, off=second - at if None not in (second, at) else 0),
    )
    # an app as before 1.3 doesn't ask an anime again, so this one counts
    return {**said, "final": True} if old else told(title, body, said, dict(wait=wait) if more else {})


def tell_who(body, asker, app):
    # with ANIME each home has its share, see NEW_ANIME
    t = time.time()
    key, old, (shots, tried) = body.get("title"), "title" in body, pictures_of(body)
    shown, soon = bool(shots), not old or body.get("soon") is True
    title = (
        find(key, asker=asker if ANIME else None)
        if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{32}", key)
        else None
    )
    if not title and old and not body.get("ids"):
        return (
            dict(
                error="unknown title",
                hint="Send ids instead of title, then this can't happen. Or ask /cast again.",
            ),
            404,
        )
    title = title or title_for(body, shown, asker)
    marked = not old or body.get("maybe") is True
    if body.get("report"):
        title.who.wait(8)
        wrong = take_back(title, body["report"], asker)
        app and uses.trouble(app, *["names reported as wrong"] * wrong)
    late = ANIME and not title.who.is_set()  # nobody knows yet what this is
    # as long as around() waits
    if late and not shown:
        late = not title.who.wait(1 if not old and body.get("at") is not None else 8)
    if ANIME and not late and (state := sketched(title, t + (8 if shown else 3) - time.time())) is not None:
        return tell_drawn(title, body, asker, state, shots, tried, t)
    if not shown:
        return told(
            title,
            body,
            {
                **around(title, body, asker, late),
                **(dict(empty=True) if tried else {}),
                **advice(title, body, missing=tried > 0),
            },
        )
    # the cast photos can already be on their way while we look
    (second, text), *others = shots
    img, others = picture(text), [(s, x, picture(x)) for s, x in others]
    title.begin()
    hurry.append(1)
    (at, length), doubts, close = when(body), [], {}
    try:
        found = faces_in(text, img)
        # by now we know: an anime
        if (
            late
            and title.who.wait(8 if found or old else 1)
            and (state := sketched(title, t + 8 - time.time())) is not None
        ):
            return tell_drawn(title, body, asker, state, shots, tried, t)
        # says nothing about who is there
        if not found and empty(img):
            return told(
                title,
                body,
                {
                    **around(title, body, asker, late),
                    "faces": 0,
                    "known": len(title.known),
                    "empty": True,
                    "counts": (text, title.key),
                    **advice(title, body, img, True),
                },
            )
        # the subtitles help to tell people apart
        spent = time.time() - t
        title.heard.wait(max(0, title.start + 2.5 - time.time()) if title.main else 12)
        # the cast came in the meantime: an anime
        if late and title.who.is_set() and (state := sketched(title, t + 8 - time.time())) is not None:
            return tell_drawn(title, body, asker, state, shots, tried, t)
        while True:  # the first look at a title in two days: its cast photos may still be on their way
            doubts = []
            people = faces.name(
                found,
                title.known,
                title.said,
                img.shape[1],
                title.scenes,
                doubts,
                wrong_for(title, asker, second),
            )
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
        if not old:
            for s, names in beside(title, others, length, asker):
                [close.setdefault(n, s) for n in names]
            close = {
                **close,
                **{
                    n: s
                    for n, s in scene_of(title, at if second is None else second, length, asker, 1).items()
                    if n not in close
                },
            }
    finally:
        hurry.pop()
    # too much going on to say that we don't know them
    if found and not people and not title.first.is_set():
        raise Busy
    cast = {p["name"]: p for p in title.people}
    h, w = img.shape[:2]
    real = real_people(title, body)
    people = [
        person(
            cast[p["name"]],
            real,
            **{**p, "box": [round(1000 * v / d) for v, d in zip(p["box"], (w, h, w, h))]},
        )
        for p in people
        if p["name"] in cast
    ]
    # numbers that tell a good picture from a bad one
    off = second - at if None not in (second, at) else 0
    nobody_sure = (
        ""
        if any(p["sure"] for p in people)
        else f"; nobody: {h} high, light {img.mean():.0f}, {black(img):.0%} black, {off:+.1f} s from the pause, {len(others)} of {tried - 1} from close by"
    )
    print(
        f"look: {len(found)} faces, {len(people)} names, {img.shape[1]} wide, {spent:.2f} s, {time.time()-t:.2f} s in all{nobody_sure}",
        flush=True,
    )
    if title.shared and second is not None and length:
        remember(title, round(length), round(second, 2), people, len(found), asker)
    # for uses.nobody()
    taken = (
        not any(p["sure"] for p in people)
        and bool(wrong_for(title, asker, second))
        and any(p["sure"] for p in faces.name(found, title.known, title.said, img.shape[1], title.scenes))
    )
    # with a title as before 1.3, when apps decided that themselves
    more = not title.ready.is_set() and (old or sum(p["sure"] for p in people) < len(found))
    dark = not found and black(img) > 0.7
    said = dict(
        people=people,
        faces=len(found),
        known=len(title.known),
        more=more,
        tmdb=title.tmdb,
        voices=title.only_heard(),
        counts=(text, title.key),
        taken=taken,
        dark=dark,
        **advice(title, body, img, dark=dark, off=off, alone=tried > len(shots)),
    )
    if not marked:
        return said
    whole = lambda box: [round(1000 * v / d) for v, d in zip(box, (w, h, w, h))]
    maybe = []
    number_of = {tuple(whole([float(v) for v in f[:4]])): v for f, v in found}
    report = lambda names, box: (
        claim(title, names, number_of[tuple(box)], second, length, asker, box)
        if tuple(box) in number_of
        else ""
    )
    for p in people:
        p["report"] = report([p["name"]], p["box"])
    for box, options in doubts:
        options = [(n, c) for n, c in options if n in cast]
        # whom it looks like most is surely there a moment before or after, so that's them
        if options and options[0][0] in close:
            n, c = options[0]
            people[:] = [p for p in people if p["name"] != n]
            people.insert(
                sum(p["sure"] for p in people),
                person(
                    cast[n],
                    real,
                    chance=c,
                    sure=True,
                    size=int(box[2]),
                    box=whole(box),
                    report=report([n], whole(box)),
                ),
            )
        elif options:
            part = doubt.cut_out(img, box)
            maybe.append(
                dict(
                    photo=album.add(doubt.faded(part)),
                    face=album.add(part),
                    box=whole(box),
                    report=report([n for n, _ in options], whole(box)),
                    options=[person(cast[n], real, chance=c) for n, c in options],
                )
            )
    if maybe:
        said["maybe"] = maybe
    if old:
        return said
    there = {p["name"] for p in people if p["sure"]}
    also = [
        person(cast[n], real, at=s, report=claim(title, [n], None, s, length, asker))
        for n, s in close.items()
        if n in cast and n not in there
    ]
    if also:
        said["around"] = also
    return told(title, body, said)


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

    def refuse(self, code, error, hint, what=""):
        """What was wrong, and what to do about it. Whoever is still sending when we hang up never gets to read that, so the rest comes in first. what: how
        uses.py calls it, if not like the error."""
        if self.app and self.command == "POST":
            uses.trouble(self.app, "refused: " + (what or error).removeprefix("wrong question: "))
        try:
            left = (
                min(int(self.headers.get("Content-Length") or 0), 10 * MOST) if self.command == "POST" else 0
            )
            while left > 0 and (part := self.rfile.read(min(left, 65536))):
                left -= len(part)
        except (OSError, ValueError):
            pass
        self.answer(dict(error=error, hint=hint), code)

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
        # its browser won't even ask
        elif self.headers.get("Origin") and (
            app := KEYS.get(re.sub("^/(api/)?", "", self.path).partition("/")[0])
        ):
            uses.count(app, self.home())
            uses.trouble(app, "refused: " + PAGE)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def inside(self):
        """The path without /api, which may be left out, and without the key. None without a right one: then that is answered. This machine itself may always
        ask how we are."""
        path = self.path[4:] if self.path.startswith("/api/") else self.path
        self.app = ""
        if not KEYS or path == "/health" and self.client_address[0] == "127.0.0.1":
            return path
        if not WRONG.ok(self.home(), 0):
            return self.refuse(429, "too often", "Too many wrong keys from here. Wait a minute.")
        key, _, rest = path[1:].partition("/")
        self.app = KEYS.get(key, "")
        if self.app:
            return "/" + rest
        WRONG.ok(self.home())
        self.refuse(
            403,
            "wrong key",
            "The address has to be /api/KEY/look, with one of the keys this server has in KEY.",
        )

    def do_GET(self):
        patience.done(self.connection)
        path = self.inside()
        if path and path.startswith("/look?face="):
            self.show(album.get(path[11:]) or ANIME and drawn_face(path[11:]))
        elif path == "/health":
            self.answer(
                dict(
                    ok=True,
                    version=VERSION,
                    faces=len(met),
                    shares=common.on,
                    **store.counts(),
                    **(dict(anime=len(anime.drawings)) if ANIME else {}),
                    **(
                        dict(apps=uses.told(None if self.app == next(iter(KEYS.values())) else self.app))
                        if self.app
                        else {}
                    ),
                )
            )
        elif path in ("/look", "/cast"):
            self.refuse(405, "only POST", "Ask this with POST and JSON.")
        elif path is not None:
            self.lost()

    def show(self, raw):
        """The cut-out of a face it wasn't sure about, see doubt.py, or the picture of an anime's character."""
        if not raw:
            return self.answer(dict(error="gone", hint="Such a picture is only there for ten minutes."), 404)
        try:
            self.send_response(200)
            self.welcome()
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "private, max-age=600")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)
        except OSError:
            pass

    def lost(self):
        self.refuse(
            404,
            "unknown",
            "There is POST /look, POST /cast and GET /health."
            + ("" if KEYS else " This server has no KEY, so none belongs into the address."),
        )

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        path = self.inside()
        tell = {"/cast": tell_cast, "/look": tell_who}.get(path)
        if not tell:
            return path is not None and self.lost()
        if not PER_HOME.ok(self.home()):
            return self.refuse(
                429, "too often", f"One home may ask {PER_HOME.most} times a minute. Wait a few seconds."
            )
        if self.app:
            uses.count(self.app, self.home())
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= MOST:
            return self.refuse(
                400,
                "wrong question: size",
                f"This has to be JSON with its Content-Length, at most {MOST // 1_000_000} MB. A JPEG {WIDE} pixels wide has about 80 to 160 KB with quality 80.",
            )
        # browsers send that, apps don't
        if self.headers.get("Origin") and self.headers["Origin"] not in WEB_APPS:
            return self.refuse(
                403,
                "this web page may not ask, see WEB_APPS",
                "The server only lets in web pages whose address is in its WEB_APPS.",
                PAGE,
            )
        try:
            raw = self.rfile.read(n)
        except OSError:
            return
        patience.done(self.connection)
        busy = dict(
            error="busy", hint="Too many people at once. Ask again in a moment, or ask your second server."
        )
        if not room.acquire(blocking=False):
            return self.answer(busy, 503)
        try:
            try:
                body = json.loads(raw)
            except (ValueError, RecursionError) as e:
                raise Wrong(type(e).__name__, "This isn't JSON.") from None
            if not isinstance(body, dict):
                raise Wrong(
                    "not an object",
                    'The question has to look like {"ids": {"Imdb": "tt0120737"}, "at": 300, "length": 10700}.',
                )
            said = tell(body, self.home(), self.app)
            if isinstance(said, dict):
                # counts: which picture that was
                trouble, counts, taken, dark, final = (
                    said.pop("trouble", []),
                    said.pop("counts", None),
                    said.pop("taken", False),
                    said.pop("dark", False),
                    said.pop("final", False),
                )
                if self.app and (final or not said["more"]):
                    before, why, trouble = (
                        counted(*counts, nobody(said, taken, dark), self.app, self.home(), trouble)
                        if counts
                        else (None, None, trouble)
                    )
                    uses.trouble(self.app, *trouble)
                    if counts:
                        uses.looked(self.app, why, before)
            self.answer(*(said if isinstance(said, tuple) else (said,)))
        except Wrong as e:
            self.app and uses.trouble(self.app, f"refused: {e}")
            self.answer(dict(error=f"wrong question: {e}", hint=e.hint), 400)
        except Busy:
            self.answer(busy, 503)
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
        if threading.active_count() < ROOM + (51 if ANIME else 42):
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
    if ANIME:
        anime.forget(now)
        drawn.drop() and print("anime: the models are put away, nobody needed them for an hour", flush=True)
        for token, (state, _) in list(drawn_faces.items()):
            if anime.drawings.get(state.number) is not state:
                drawn_faces.pop(token, None)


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
    if ANIME:
        print("anime is on: characters and who speaks them, from AniList", flush=True)
    print("ready", store.counts(), f"{READERS} at once", flush=True)
    Server(("0.0.0.0", int(os.environ.get("PORT", "8791"))), Handler).serve_forever()
