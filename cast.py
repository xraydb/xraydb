"""Who plays in a title, and photos to compare with. Without any key:
Shows: TVmaze (CC BY-SA), the regulars and the guests of that very episode. Films: Wikidata (CC0), with TVmaze's photos of the same
people, or Wikimedia Commons' if TVmaze has none. Commons photos are only used to compare, never shown: each has its own author to name.
With a key in TMDB_KEY: films from TMDB instead of Wikidata, and the guests TVmaze doesn't have. TMDB's photos are only used to compare too.
Pictures from the title itself, only to compare: of a show TVmaze's from every episode of the season, and TMDB's.
In true stories, if the app wants to know: whom an actor plays in real life, from Wikidata, with photos from Commons and who took them.
This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB."""

import difflib, json, os, re, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from spots import plain

# Wikidata wants to know whom to reach: with a web address in CONTACT it allows 200 questions a minute, without one only 10.
AGENT = {"User-Agent": f"xray-bot/1.0 ({os.environ.get('CONTACT') or 'cast lookup'}) python-urllib/3"}
# "your key" is still the example
KEY = os.environ.get("TMDB_KEY", "").strip()
KEY = "" if " " in KEY else KEY
# nothing else is ever asked, also not when one of them sends us on
HOSTS = ("tvmaze.com", "wikidata.org", "wikimedia.org", "strem.io", "themoviedb.org", "tmdb.org")
MOST = 12_000_000
SUBTITLES = "https://opensubtitles-v3.strem.io/subtitles/"
TMDB, PROFILES, SCENES = (
    "https://api.themoviedb.org/3/",
    "https://image.tmdb.org/t/p/h632",
    "https://image.tmdb.org/t/p/w1280",
)
MAZE, WIKIDATA, COMMONS = (
    "https://api.tvmaze.com",
    "https://www.wikidata.org/w/api.php?format=json&action=",
    "https://commons.wikimedia.org/wiki/Special:FilePath/",
)
ACTORS = {"Q33999", "Q10800557", "Q10798782", "Q2259451", "Q2405480", "Q245068", "Q948329"}
quote = urllib.parse.quote
doors = {}
lock = threading.Lock()


def site(url):
    """Which of our sites this address belongs to. An error for any other."""
    p = urllib.parse.urlsplit(url)
    host = p.hostname or ""
    own = next((h for h in HOSTS if host == h or host.endswith("." + h)), None)
    if p.scheme != "https" or p.port not in (None, 443) or not own:
        raise ValueError("not one of our sites")
    return own


class SentOn(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new):
        # TVmaze sends us from a photo it hasn't used for long to the same one with http
        new = re.sub("^http:", "https:", new)
        site(new)
        return super().redirect_request(req, fp, code, msg, headers, new)


opener = urllib.request.build_opener(SentOn)


def request(url):
    """With our key if it goes to TMDB: a long one in a header, a short one in the address. It is only added here, so no note and no log has it."""
    mine = KEY and urllib.parse.urlsplit(url).hostname == "api.themoviedb.org"
    q = urllib.request.Request(
        url + ("&" if "?" in url else "?") + "api_key=" + quote(KEY) if mine and len(KEY) < 60 else url,
        headers=AGENT,
    )
    if mine and len(KEY) >= 60:
        q.add_unredirected_header("Authorization", "Bearer " + KEY)
    return q


def get(url, patience=45, back=False):
    """A few at a time for each site, fewer for what nobody waits for (back), and as long a wait as it asks for. One more try if the
    connection breaks. TVmaze's and TMDB's photos come from servers of their own that are made for many at once.
    """
    site(url)
    host = urllib.parse.urlsplit(url).hostname
    with lock:
        door = doors.setdefault(
            (host, back),
            threading.Semaphore(2 if back else 8 if host in ("static.tvmaze.com", "image.tmdb.org") else 4),
        )
    end = time.time() + patience
    again = True
    while True:
        try:
            with door, opener.open(request(url), timeout=max(15, patience / 8)) as r:
                got = r.read(MOST + 1)
                size = r.headers.get("Content-Length")
            if len(got) > MOST:
                raise ValueError("too big")
            if size and size.isdigit() and int(size) > len(got):
                raise ConnectionError("only a part came")
            return got
        except urllib.error.HTTPError as e:
            after = e.headers.get("Retry-After") or ""
            wait = min(max(30, patience / 5), float(after)) if after.isdigit() else 3
            if e.code not in (429, 503) or time.time() + wait > end:
                raise
        except OSError:
            wait = 1
            if not again:
                raise
            again = False
        time.sleep(wait)


ask = lambda url, back=False, patience=45: json.loads(get(url, patience, back))


def wikidata(question, back=False, site=WIKIDATA, patience=45):
    """Its search is sometimes too busy and says so in an ordinary answer, so again after a moment. Commons answers the same way."""
    for pause in (1.5, 4, 0):
        got = ask(site + question, back, patience)
        if "error" not in got:
            return got
        if not pause:
            raise ConnectionError(got["error"].get("code", "error"))
        time.sleep(pause)


def having(statement):
    """The thing in Wikidata that has this statement, in a list, or an empty one."""
    return wikidata(
        "query&list=search&srnamespace=0&srlimit=1&srsearch=" + quote("haswbstatement:" + statement)
    )["query"]["search"]


def together(*jobs):
    """Runs them at the same time and gives their results in order."""
    with ThreadPoolExecutor(len(jobs)) as pool:
        return [f.result() for f in [pool.submit(*job) for job in jobs]]


NO_NAME = {
    "mr",
    "mrs",
    "ms",
    "miss",
    "the",
    "and",
    "son",
    "daughter",
    "girl",
    "boy",
    "man",
    "woman",
    "nurse",
    "young",
    "old",
    "self",
    "narrator",
    "guy",
    "mother",
    "father",
    "doctor",
    "officer",
    "patient",
    "janitor",
    "waiter",
    "waitress",
    "king",
    "queen",
    "agent",
    "detective",
    "captain",
}


def words_of(text):
    """The words of a subtitle file: written small, with a capital, and with a capital in the middle of a sentence."""
    text = re.sub(r"<[^<>]{1,200}>|\{[^{}]{1,200}\}|^[\d:,.> -]+$", " ", text, flags=re.M)
    shout = len(re.findall(r"\b[a-z]{3,}", text)) < 200
    low, big, inside = Counter(), Counter(), Counter()
    for m in re.finditer(r"[A-Za-zÀ-ÿ]+", text):
        w = m[0]
        if w[0].islower() and not shout:
            low[w] += 1
            continue
        w = w.lower()
        big[w] += 1
        if re.search(r"[a-zà-ÿ,] $", text[max(0, m.start() - 2) : m.start()].replace("\n", " ")):
            inside[w] += 1
    return low, big, inside


def said(people, texts):
    """{name: how often the character is called by name}, None for a role without a name. A show lists everybody it ever had, but who
    isn't in this episode is hardly ever mentioned. The most of several files, because some are bad: one of them lacks Gandalf.
    """
    parts = {
        p["name"]: [
            w
            for w in re.findall(r"[a-zà-ÿ]+", re.sub(r"\(.*?\)", " ", p["role"].lower()))
            if len(w) > 2 and w not in NO_NAME
        ]
        for p in people
    }
    shared = Counter(w for ws in parts.values() for w in set(ws))
    files = [words_of(t) for t in texts]
    out = {}
    for n, ws in parts.items():
        # Grey is Meredith and Lexie, so there only the first name counts
        ws = [w for w in ws if shared[w] == 1] or ws
        best = 0
        for low, big, inside in files:
            for w in ws:
                # Sam is Samwise
                short = sum(
                    c for q, c in inside.items() if 3 <= len(q) < len(w) and w.startswith(q) and not low[q]
                )
                # "will" is not Will
                best = max(best, (inside[w] if low[w] else big[w]) + short)
        out[n] = best if ws else None
    return out


def subtitles(imdb, season=None, episode=None):
    """The texts of up to three English subtitle files, or nothing."""
    try:
        path = f"series/{imdb}:{season}:{episode}" if episode is not None else f"movie/{imdb}"
        found = [
            s["url"] for s in ask(SUBTITLES + path + ".json").get("subtitles", []) if s.get("lang") == "eng"
        ][:3]
        return [
            t
            for t in (
                raw.decode("utf-8", "replace")
                for raw in (together(*((get, u) for u in found)) if found else [])
            )
            if 8000 < len(t) < 1_000_000
        ]
    except Exception as e:
        print("no subtitles:", type(e).__name__, flush=True)
        return []


def show(ids, season, episode, about=None):
    """(which episode this is for everybody, its IMDb number, [{name, role, photos: [addresses], face: address, voice, here}], whether the numbers fit). Who
    only lends their voice has a face to show, but no photos to compare with. here: listed for this very episode, not only for the show. If the numbers
    don't fit, TVmaze has no show with them or one with another IMDb number: they may be those of the episode itself, see show_of().
    about: a dict that gets what else TVmaze says on the way: type, language, genres, name, premiered, aired for the day the episode ran, and drawn, see drawings_in() (anime.py).
    """
    found, imdb, fits = None, ids.get("Imdb"), False
    for key, name in (("Tvdb", "thetvdb"), ("Imdb", "imdb")):
        if ids.get(key) and not found:
            try:
                hit = ask(f"{MAZE}/lookup/shows?{name}={ids[key]}")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
            else:
                found, theirs = int(hit["id"]), (hit.get("externals") or {}).get("imdb")
                fits = not (imdb and theirs) or imdb == theirs
                imdb = imdb or theirs
                if about is not None:
                    about.update(
                        type=hit.get("type"),
                        language=hit.get("language"),
                        genres=hit.get("genres") or [],
                        name=hit.get("name"),
                        premiered=hit.get("premiered") or "",
                    )
    if not found:
        return None, imdb, [], False

    def guests():
        try:
            this = ask(f"{MAZE}/shows/{found}/episodebynumber?season={season}&number={episode}")
            if about is not None:
                about["aired"] = this.get("airdate") or ""
            return ask(f"{MAZE}/episodes/{int(this['id'])}/guestcast")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            return []

    rows, own = together((ask, f"{MAZE}/shows/{found}/cast"), (guests,))
    people = {}
    if about is not None:
        about["drawn"] = drawings_in(rows + own)
    for r in own + rows:
        p = people.setdefault(
            r["person"]["name"],
            dict(
                name=r["person"]["name"],
                role=r["character"]["name"],
                photos=[],
                face="",
                voice=True,
                here=r in own,
            ),
        )
        p["voice"] = p["voice"] and bool(r.get("voice"))
        for image in (r["character"].get("image"), r["person"].get("image")):
            if image and image["original"] not in p["photos"]:
                p["photos"].append(image["original"])
        p["face"] = p["face"] or (
            (r["person"].get("image") or r["character"].get("image") or {}).get("medium") or ""
        )
    # everybody who ever played the Queen has the same photo of her
    shared = Counter(a for p in people.values() for a in p["photos"])
    for p in people.values():
        p["photos"] = [] if p["voice"] else [a for a in p["photos"] if shared[a] == 1]
    return f"maze{found}:{season}:{episode}", imdb, list(people.values()), fits


def drawings_in(rows):
    """{a character's name: the address of TVmaze's picture} of a cast: those of a cartoon are mostly taken from it."""
    return {
        r["character"]["name"]: r["character"]["image"]["original"]
        for r in rows
        if (r["character"].get("image") or {}).get("original") and r["character"].get("name")
    }


def portrait(name, store, back=False):
    """TVmaze's photo of somebody, as [original, small], or nothing. It knows most film actors from a show, and its photos are closer to how
    they looked in the film than Commons' recent ones."""

    def look():
        image = next(
            (
                h["person"]["image"]
                for h in ask(f"{MAZE}/search/people?q={quote(name)}", back)
                if h["person"]["name"] == name and h["person"].get("image")
            ),
            None,
        )
        return [image["original"], image["medium"]] if image else []

    return store.noted("portraits", name, look, 90, 14)


def number_of(ids, series):
    """TMDB's number of a film or show, or nothing."""
    for key, source in (("Imdb", "imdb_id"), ("Tvdb", "tvdb_id")):
        hit = ids.get(key) and next(
            iter(
                ask(f"{TMDB}find/{ids[key]}?external_source={source}").get(
                    "tv_results" if series else "movie_results"
                )
                or []
            ),
            None,
        )
        if hit:
            return hit["id"]
    return ids.get("Tmdb")


def show_of(ids, episode=None):
    """({Imdb, Tvdb, Tmdb} of the show, [season, episode]) if these are the numbers of an episode itself, which is what a media server has for one. ({}, None)
    if they are those of a show and the episode is missing. Else nothing. TheTVDB's number of an episode can also be that of some show, so if a season
    comes with it, it only counts if that is the right one."""
    bare = False
    for key, source in (("Imdb", "imdb_id"), ("Tvdb", "tvdb_id")) if KEY else ():
        hit = ask(f"{TMDB}find/{ids[key]}?external_source={source}") if ids.get(key) else {}
        if hit.get("movie_results") or hit.get("tv_results") and episode:
            return None
        bare = bare or bool(hit.get("tv_results"))
        if bare and key == "Imdb":
            break
        for own in hit.get("tv_episode_results") or []:
            there = [int(own["season_number"]), int(own["episode_number"])]
            if key == "Tvdb" and episode and there != episode:
                continue
            more = ask(f"{TMDB}tv/{int(own['show_id'])}/external_ids")
            numbers = dict(Imdb=more.get("imdb_id"), Tvdb=more.get("tvdb_id"), Tmdb=own["show_id"])
            return {
                k: str(v)
                for k, v in numbers.items()
                if re.fullmatch("tt[0-9]{5,10}" if k == "Imdb" else "[0-9]{1,9}", str(v))
            }, episode or there
    return ({}, None) if bare else None


def credits(ids, episode=None):
    """(TMDB's number of the title, [{name, role, photos, face, voice, id}]): everybody in a film or in that very episode, the main people first.
    Somebody who only lends their voice gets no photo, and extras without a photo are left out."""
    number, people = number_of(ids, episode), {}
    if not number:
        return None, []
    try:
        got = ask(
            f"{TMDB}tv/{number}/season/{episode[0]}/episode/{episode[1]}/credits"
            if episode
            else f"{TMDB}movie/{number}/credits"
        )
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        return number, []
    for r in (got.get("cast") or []) + (got.get("guest_stars") or []):
        name, part, photo = (
            (r.get("name") or "").strip(),
            r.get("character") or "",
            r.get("profile_path") or "",
        )
        low = part.lower()
        if not 1 < len(name) <= 80 or "|" in name or "uncredited" in low and not photo:
            continue
        p = people.setdefault(
            plain(name),
            dict(
                name=name,
                role=re.sub(r"\s*\((uncredited|voice|credit only)\)", "", part, flags=re.I).strip()[:80],
                photos=[],
                face="",
                voice=True,
                here=True,
                id=r.get("id"),
            ),
        )
        p["voice"] = p["voice"] and "(voice" in low
        if re.fullmatch(r"/[\w.-]+", photo) and "(voice" not in low:
            p["photos"] = [PROFILES + photo]
    return number, list(people.values())[:60]


@lru_cache(2000)
def other_names(number):
    """What else TMDB knows somebody as, by their number there."""
    return frozenset(plain(n) for n in ask(f"{TMDB}person/{int(number)}").get("also_known_as") or [])


words = lambda text, least=2: {
    w
    for w in re.findall(
        r"\w+", "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)).lower()
    )
    if len(w) >= least
}


def same_part(a, b):
    """At least half of the words are the same, as in "Bobby 'Bacala' Baccalieri" and "Bobby Baccalieri Jr.". Player 069 isn't Player 244."""
    a, b = words(a, 3), words(b, 3)
    numbers = [{w for w in s if w.isdigit()} for s in (a, b)]
    return (
        bool(a and b)
        and 2 * len(a & b) >= min(len(a), len(b))
        and not (all(numbers) and not numbers[0] & numbers[1])
    )


def same_name(p, q):
    """TMDB writes some names in another way or order: Kim Yun-jin is Kim Yoon Jin in TVmaze, and some have married. With the same part that is one person:
    of the 70 pairs found like this in 48 episodes none was wrong."""
    if not same_part(p["role"], q["role"]):
        return False
    a, b = words(p["name"], 1), words(q["name"], 1)
    if (
        a
        and b
        and (a <= b or b <= a)
        or difflib.SequenceMatcher(None, plain(p["name"]), plain(q["name"])).ratio() >= 0.7
    ):
        return True
    return (
        plain(p["role"]) == plain(q["role"])
        and bool(words(p["role"], 3) - NO_NAME)
        and bool(words(p["name"], 3) & words(q["name"], 3))
    )


def joined(people, more):
    """TVmaze's people and after them those only TMDB has. Whoever has no photo or part in TVmaze gets TMDB's."""
    known, theirs, out = {plain(p["name"]): p for p in people}, {plain(q["name"]) for q in more}, []
    alone = [p for p in people if plain(p["name"]) not in theirs]
    for q in more:
        p = known.get(plain(q["name"])) or next((p for p in alone if same_name(p, q)), None)
        if p:
            p["role"], p["photos"], p["here"] = (
                p["role"] or q["role"],
                p["photos"] or ([] if p["voice"] else q["photos"]),
                True,
            )
            p["also"], p["id"] = q["name"], q.get("id")
            alone = [a for a in alone if a is not p]
        else:
            out.append(q)
    # perhaps one person after all, their photos or TMDB's other names will tell: Hoyeon is Jung Ho Yun in TVmaze
    for p in alone if out else []:
        p["alone"] = "TVmaze"
    for q in out:
        q["alone"] = "TMDB"
    return people + out


def scenes(ids, shared, episode=None):
    """(addresses of pictures from the title itself, whether every site answered). There people look as they do in it, with its hair, light and age. For an
    episode one from each episode of the season (TVmaze, no key), all TMDB has of this one and ten of the show, for a film thirty.
    """
    missing = []

    def answer(url):
        try:
            return ask(url, True)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                missing.append(url)
        except Exception as e:
            missing.append(url)
            print("no scenes from", urllib.parse.urlsplit(url).hostname + ":", type(e).__name__, flush=True)
        return None

    def season():
        if not episode or not (shared or "").startswith("maze"):
            return []
        number = next(
            (
                s["id"]
                for s in answer(f"{MAZE}/shows/{shared[4:].split(':')[0]}/seasons") or []
                if s["number"] == episode[0]
            ),
            None,
        )
        rows = [r for r in number and answer(f"{MAZE}/seasons/{number}/episodes") or [] if r.get("image")]
        return [
            r["image"]["original"]
            for r in sorted(rows, key=lambda r: abs((r.get("number") or 0) - episode[1]))[:24]
        ]

    def tmdb():
        try:
            number = number_of(ids, episode) if KEY else None
        except Exception as e:
            missing.append("find")
            number = None
            print("no scenes from TMDB:", type(e).__name__, flush=True)
        if not number:
            return []
        where, textless = (
            f"{TMDB}{'tv' if episode else 'movie'}/{number}/",
            "images?include_image_language=null",
        )
        pictures = lambda got, kind, most: [
            SCENES + r["file_path"]
            for r in (got or {}).get(kind) or []
            if re.fullmatch(r"/[\w.-]+", r.get("file_path") or "")
        ][:most]
        if not episode:
            return pictures(answer(where + textless), "backdrops", 30)
        return pictures(
            answer(f"{where}season/{episode[0]}/episode/{episode[1]}/images"), "stills", 20
        ) + pictures(answer(where + textless), "backdrops", 10)

    found = [a for part in together((season,), (tmdb,)) for a in part]
    return found, not missing


def values(entity, key):
    return [
        (s["mainsnak"]["datavalue"]["value"], s.get("qualifiers", {}))
        for s in entity.get("claims", {}).get(key, [])
        if "datavalue" in s["mainsnak"]
    ]


def entities(ids):
    out = {}
    for i in range(0, len(ids), 50):
        out.update(
            wikidata(
                "wbgetentities&props=claims%7Clabels&languages=en%7Cmul&ids=" + "%7C".join(ids[i : i + 50])
            ).get("entities", {})
        )
    return out


def imdb_of(tmdb, series):
    """IMDb's number for something only TMDB's number is known of."""
    if KEY:
        return next(
            (
                v
                for v in [
                    ask(f"{TMDB}{'tv' if series else 'movie'}/{tmdb}/external_ids").get("imdb_id") or ""
                ]
                if re.fullmatch("tt[0-9]{5,10}", v)
            ),
            None,
        )
    hits = having(f"{'P4983' if series else 'P4947'}={tmdb}")
    return (
        next(
            (
                v
                for v, _ in values(entities([hits[0]["title"]])[hits[0]["title"]], "P345")
                if re.fullmatch("tt[0-9]{5,10}", v)
            ),
            None,
        )
        if hits
        else None
    )


def commons(file):
    return COMMONS + quote(file.replace(" ", "_")) + "?width=500"


def film(imdb):
    """{name: {role, photos}} of a film, in Wikidata's order. The photos are Commons', only to compare with. Three or four short questions: the
    one that tells everything about everybody took up to 5 seconds. Wikidata only allows 10 a minute from those who don't say who they are.
    """
    hits = having("P345=" + imdb)
    if not hits:
        return {}
    cast = [
        (v["id"], q)
        for v, q in values(wikidata("wbgetclaims&property=P161&entity=" + hits[0]["title"]), "P161")
    ]
    first = lambda q, key: next((s["datavalue"]["value"] for s in q.get(key, []) if "datavalue" in s), None)
    roles = {i: first(q, "P453") for i, q in cast}
    ids = list(dict.fromkeys([i for i, _ in cast] + [r["id"] for r in roles.values() if r]))
    label, picture = {}, {}
    for language in ("en", "mul"):  # some names are only there as "the same in all languages"
        left = [i for i in ids if i not in label]
        for part in (left[i : i + 50] for i in range(0, len(left), 50)):
            for e in wikidata(
                f"query&prop=pageprops%7Centityterms&ppprop=page_image_free&wbetterms=label&wbetlanguage={language}&titles="
                + "%7C".join(part)
            )["query"]["pages"].values():
                if e.get("entityterms", {}).get("label"):
                    label[e["title"]] = e["entityterms"]["label"][0]
                if "page_image_free" in e.get("pageprops", {}):
                    picture[e["title"]] = e["pageprops"]["page_image_free"]
    return {
        label[i]: dict(
            role=first(q, "P4633") or (label.get(roles[i]["id"], "") if roles[i] else ""),
            photos=[commons(picture[i])] if i in picture else [],
        )
        for i, q in cast
        if i in label
    }


def strays(names):
    """{name: [photos]} for names on the person's own server that Wikidata doesn't have in the film and TVmaze has no photo of. They only
    count if Wikidata has an actor called exactly that."""
    titles = {t: n for n in names[:16] for t in (n, n + " (actor)", n + " (actress)")}
    out = {}
    if not titles:
        return out
    found = wikidata(
        "wbgetentities&sites=enwiki&props=claims%7Csitelinks&sitefilter=enwiki&titles="
        + quote("|".join(titles)),
        True,
    ).get("entities", {})
    for e in found.values():
        n = titles.get(e.get("sitelinks", {}).get("enwiki", {}).get("title"))
        if n and ACTORS & {v["id"] for v, _ in values(e, "P106")}:
            out[n] = [commons(v) for v, _ in values(e, "P18")[:2]]
    return out


# True stories: whom an actor plays in real life.
TONGUES = frozenset(
    "ar bg ca cs da de el en es et eu fa fi fr gl he hi hr hu id it ja ko lt lv nl pl pt ro ru sk sl sr sv th tr uk vi zh".split()
)
READ = frozenset("de en es fr hi it pt".split())  # in these languages SPOILS knows the words
SPOILS = re.compile(
    r"surviv|victim|\bdie[ds]?\b|\bdead|death|kill|murder|execut|assassin|sink|sank|disaster|suicid|hanged|perish|überleb|opfer|gestorben|getötet|ermord|hingericht|untergang|katastroph|selbstmord"
    r"|sobreviv|superviv|v[ií]cti|vítima|vittim|\bmuri|\bmorr|\bmort|muert|ases|assas|ejecut|exécut|naufr|hundim|afund|desastr|disastr|catástrof|catastroph|rescap|\btué|sopravv|ucciso|giustiz"
    r"|मृत्यु|मौत|हत्या|शिकार|जीवित|आपदा|फाँसी|आत्महत्या",
    re.I,
)
LIVED = """SELECT ?actor ?r ?rLabel ?rDescription (SAMPLE(?p) AS ?photo) (SAMPLE(?b) AS ?born) (SAMPLE(?d) AS ?died) (GROUP_CONCAT(DISTINCT ?work; separator="|") AS ?works) (SAMPLE(?here) AS ?own) (SAMPLE(?there) AS ?english) WHERE {
  ?f wdt:P345 "%(imdb)s"; p:P161 ?s. ?s ps:P161 ?a; pq:P453 ?r. ?r wdt:P31 wd:Q5. FILTER(?a != ?r)
  OPTIONAL { ?a rdfs:label ?ae. FILTER(LANG(?ae) = "en") } OPTIONAL { ?a rdfs:label ?am. FILTER(LANG(?am) = "mul") } BIND(COALESCE(?ae, ?am) AS ?actor)
  OPTIONAL { ?r wdt:P18 ?p } OPTIONAL { ?r wdt:P569 ?b } OPTIONAL { ?r wdt:P570 ?d }
  OPTIONAL { ?r wdt:P106/rdfs:label ?o. FILTER(LANG(?o) IN ("%(own)s", "en")) BIND(CONCAT(LANG(?o), ":", STR(?o)) AS ?work) }
  OPTIONAL { ?here schema:about ?r; schema:isPartOf <https://%(own)s.wikipedia.org/> } OPTIONAL { ?there schema:about ?r; schema:isPartOf <https://en.wikipedia.org/> }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "%(own)s,en,mul" }
} GROUP BY ?actor ?r ?rLabel ?rDescription LIMIT 400"""


def lived(imdb, language):
    """[{actor, name, about, born, photo, by, page, ending: {about, died}}] for every part in a film or show that is somebody who lived. In one line
    Wikidata often gives the end away ("victim of the disaster"). Then about only says what they did, and that line is in ending.
    """
    told = ask(
        "https://query.wikidata.org/sparql?format=json&query=" + quote(LIVED % dict(imdb=imdb, own=language)),
        True,
        600,
    )["results"]["bindings"]
    rows = []
    year = lambda b: int(m[1]) if b and (m := re.match(r"(-?\d+)-\d\d-\d\dT", b["value"])) else None
    upper = lambda s: s[:1].upper() + s[1:]
    for b in told:
        value = lambda key: b.get(key, {}).get("value", "")
        name = value("rLabel")
        if not value("actor") or not name or re.fullmatch(r"Q\d+", name):
            continue
        line = re.sub(r"\s*\([^()]*\d{3,4}[^()]*\)", "", value("rDescription")).strip()
        work = [w.split(":", 1) for w in value("works").split("|") if ":" in w]
        mine = [w for w in work if w[0] == language] or work
        safe = (
            line
            if b.get("rDescription", {}).get("xml:lang") in READ and not SPOILS.search(line)
            else ", ".join(w for _, w in mine[:2])
        )
        rows.append(
            dict(
                actor=value("actor"),
                name=name,
                about=upper(safe),
                born=year(b.get("born")),
                photo=urllib.parse.unquote(value("photo").split("/")[-1]),
                by="",
                page=value("own") or value("english"),
                ending=dict(about=upper(line) if line != safe else "", died=year(b.get("died"))),
            )
        )
    small = small_photos([r["photo"] for r in rows if r["photo"]])
    for r in rows:
        file = r["photo"]
        there = small.get(file)
        r["photo"] = ""
        if there and (not there["wide"] or named(file, r["name"])):
            r.update(photo=there["photo"], by=there["by"])
    return rows


def small_photos(files):
    """{file: {photo, by, wide}}: where Commons has these photos in a small size, and who took them. If an original is smaller than the size
    asked for, Commons only names the original, which not every app may load, so it is asked for once more in the next smaller size.
    """
    left, found = list(dict.fromkeys(files)), {}
    clean = lambda part: re.sub(
        r"^(.{3,}) \1$",
        r"\1",
        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", (part or {}).get("value", ""))).strip(),
    )[:60]
    for width in (330, 250, 120):
        small = []
        for part in (left[i : i + 40] for i in range(0, len(left), 40)):
            got = wikidata(
                f"query&formatversion=2&prop=imageinfo&iiprop=url%7Csize%7Cextmetadata&iiurlwidth={width}&iiextmetadatafilter=Artist%7CLicenseShortName&titles="
                + "%7C".join(quote("File:" + f) for f in part),
                True,
                "https://commons.wikimedia.org/w/api.php?format=json&action=",
                300,
            ).get("query", {})
            asked = {n["to"]: n["from"] for n in got.get("normalized", [])}
            for page in got.get("pages", []):
                info, file = (page.get("imageinfo") or [{}])[0], asked.get(page["title"], page["title"])[5:]
                # behind the ? is only where we have it from
                address = info.get("thumburl", "").split("?")[0]
                if not re.match(r"https://\w+\.wikimedia\.org/", address):
                    continue
                if info["width"] <= width:
                    small.append(file)
                more = info.get("extmetadata") or {}
                found[file] = dict(
                    photo=address,
                    by=", ".join(
                        filter(None, (clean(more.get("Artist")), clean(more.get("LicenseShortName"))))
                    ),
                    wide=info["width"] > info["height"],
                )
        left = small
        if not left:
            break
    return found


def named(file, name):
    """For a few people Wikidata has a park or a monument. Such pictures are wide, and the person's name isn't in the file's."""
    low = lambda s: "".join(
        c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c)
    ).lower()
    latin = lambda s: re.search("[a-z]{3}", low(s))
    return (
        not latin(re.sub(r"\.\w+$", "", file))
        or not latin(name)
        or any(len(w) > 3 and w in low(file) for w in re.split(r"[\W\d_]+", low(name)))
    )


def plays(people, rows):
    """{name: whom they play}: found by the actor's name, or by the part if it is written the same."""
    actors, lives, out = {}, {}, {}
    for r in rows:
        actors.setdefault(plain(r["actor"]), []).append(r)
        lives.setdefault(plain(r["name"]), r)
    for p in people:
        part = plain(p["role"])
        mine = actors.get(plain(p["name"]), [])
        found = (
            next((r for r in mine if plain(r["name"]) == part), None)
            or next(iter(mine), None)
            or (part and lives.get(part))
        )
        if found:
            out[p["name"]] = {k: v for k, v in found.items() if k != "actor"}
    return out
