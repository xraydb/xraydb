"""Anime, only with ANIME=1: which anime a cartoon is, who is drawn in it and who speaks them. drawn.py then finds them in a paused picture.

Both come from AniList (anilist.co: free if no money is made with it, no key, 30 questions a minute, and it forbids collecting its data). It has every season
as an entry of its own. So a show is looked up by all its names at TVmaze (or TMDB) and by the day the episode first ran: the entry that was running then,
among those called exactly like the show and whatever follows or comes before them. A film is found by the number Wikidata has for it, or by TMDB's names and
the day it came out. Only what TVmaze or TMDB call a cartoon from Japan, China or Korea is looked up at all, so nothing else costs a question.
Of an entry it takes the first 40 characters that have a picture, those who matter most first: name, other names, whether they are main characters, who speaks them in
which language, and where their picture is. That list is noted for a week (store.py), like a cast. The pictures themselves are read to compare, into numbers that stay
in memory and are gone two days after somebody last watched that anime, and a small square of each to show on its card. TVmaze has a second picture of some, mostly taken
from the show. And the subtitles of an episode name most of those who are in it, see called().

A new show takes two to five questions, the next episode of it none. They wait for each other, and whoever doesn't get through stays a cartoon like any
other for a quarter of an hour: what AniList didn't answer is never written down as "not an anime"."""

import collections, datetime, json, os, re, threading, time, unicodedata, urllib.error, urllib.request
import cast as casts, drawn
from limit import Limit

ON = os.environ.get("ANIME", "").strip().lower() in ("1", "true", "yes", "on")
API, MOST = "https://graphql.anilist.co", 2_000_000  # bytes in an answer
PACE = Limit(10, 60)  # ten questions at once, and ten more over a minute
# so many anime are known by their pictures at the same time, about 1 MB each
KEPT = 40
TONGUES = dict(
    ja="Japanese",
    en="English",
    ko="Korean",
    zh="Chinese",
    pt="Portuguese",
    es="Spanish",
    de="German",
    fr="French",
    it="Italian",
    he="Hebrew",
    hu="Hungarian",
    ar="Arabic",
    nl="Dutch",
    sv="Swedish",
    fi="Finnish",
    tr="Turkish",
    th="Thai",
    ca="Catalan",
    pl="Polish",
    ru="Russian",
    hi="Hindi",
    id="Indonesian",
    vi="Vietnamese",
    tl="Tagalog",
)
THREE = dict(
    jpn="ja",
    eng="en",
    kor="ko",
    chi="zh",
    zho="zh",
    por="pt",
    spa="es",
    ger="de",
    deu="de",
    fre="fr",
    fra="fr",
    ita="it",
    heb="he",
    hun="hu",
    ara="ar",
    dut="nl",
    nld="nl",
    swe="sv",
    # what players call the sound of a video
    fin="fi",
    tur="tr",
    tha="th",
    cat="ca",
    pol="pl",
    rus="ru",
    hin="hi",
    ind="id",
    vie="vi",
    tgl="tl",
)
HOME = dict(JP="ja", KR="ko", CN="zh", TW="zh")  # the language an anime was made in, by its country
# as TVmaze and TMDB call the languages a cartoon has to be made in
EAST, SPOKEN = ("Japanese", "Chinese", "Korean"), ("ja", "zh", "ko", "cn")
FIELDS = "id format status episodes popularity title{romaji english native} synonyms startDate{year month day} endDate{year month day} relations{edges{relationType node{id type}}}"
FIND = "query($s:String){Page(perPage:25){media(search:$s,type:ANIME,sort:[SEARCH_MATCH]){%s}}}" % FIELDS
THOSE = "query($i:[Int]){Page(perPage:25){media(id_in:$i,type:ANIME){%s}}}" % FIELDS
NEAR = (
    "query($s:String,$a:FuzzyDateInt,$b:FuzzyDateInt){Page(perPage:25){media(search:$s,type:ANIME,startDate_greater:$a,startDate_lesser:$b,sort:[SEARCH_MATCH]){%s}}}"
    % FIELDS
)
CAST = (
    "query($i:Int,$p:Int){Media(id:$i,type:ANIME){title{romaji english} countryOfOrigin characters(sort:[ROLE,RELEVANCE,ID],page:$p,perPage:25){pageInfo{hasNextPage} "
    "edges{role node{id name{full alternative} image{large}} voiceActors(sort:[RELEVANCE,ID]){name{full} languageV2}}}}}"
)
SHOWS, FILMS, NEXT = (
    ("TV", "TV_SHORT", "ONA", "OVA"),
    ("MOVIE", "SPECIAL", "OVA", "ONA"),
    ("PREQUEL", "SEQUEL"),
)
shut = [0.0]  # until when AniList wants no questions
drawings, drawings_lock = collections.OrderedDict(), threading.Lock()  # {AniList's number: Drawn}
# its questions and its pictures; without ANIME nothing is ever asked there
if ON:
    casts.HOSTS += ("anilist.co",)


def ask(query, patience=20, **values):
    """One question to AniList. An error if there are too many at once, if it wants a break or if it doesn't answer: nobody waits long for a character."""
    casts.site(API)
    end = time.time() + patience
    while not PACE.ok("anilist"):
        if time.time() + 1 > end:
            raise TimeoutError("too many questions for AniList at once")
        time.sleep(1)
    if shut[0] > time.time():
        raise ConnectionError("AniList wants a break")
    q = urllib.request.Request(
        API,
        json.dumps(dict(query=query, variables=values)).encode(),
        {"Content-Type": "application/json", "Accept": "application/json", **casts.AGENT},
    )
    try:
        with casts.opener.open(q, timeout=15) as r:
            raw = r.read(MOST + 1)
    except urllib.error.HTTPError as e:
        after = e.headers.get("Retry-After") or ""
        if e.code in (403, 429) or e.code >= 500:
            shut[0] = time.time() + (
                min(300, max(5, int(after))) if after.isdigit() else 60 if e.code == 429 else 300
            )
        raise
    except OSError:
        shut[0] = time.time() + 60
        raise
    if len(raw) > MOST:
        raise ValueError("too big")
    got = json.loads(raw)
    if got.get("errors") or not isinstance(got.get("data"), dict):
        raise ValueError("AniList: " + str((got.get("errors") or [{}])[0].get("message", "no answer"))[:60])
    return got["data"]


def same(name):
    """What a title is called, written one way: Spy×Family is SPY x FAMILY, and the remake AniList calls "Hunter x Hunter (2011)" is Hunter x Hunter."""
    name = re.sub(r"\(\s*\d{4}\s*\)", " ", (name or "").replace("×", "x"))
    return "".join(c for c in unicodedata.normalize("NFKD", name) if c.isalnum()).lower()


def asked_as(name):
    """A name as AniList's search wants it: it finds everything for "Pokemon" and next to nothing for "Pokémon". Only our letters lose their marks."""
    return "".join(
        (
            "".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c))
            if ord(ch) < 0x250
            else ch
        )
        for ch in name
    )[:100]


def day_of(date, last=False):
    """AniList's date, which may lack the day or the month. None without a year."""
    if not date or not date.get("year"):
        return None
    try:
        return datetime.date(
            date["year"], date.get("month") or (12 if last else 1), date.get("day") or (28 if last else 1)
        ).isoformat()
    except ValueError:
        return None


is_day = lambda day: isinstance(day, str) and bool(re.fullmatch(r"\d{4}-\d\d-\d\d", day))
days = lambda a, b: (datetime.date.fromisoformat(a) - datetime.date.fromisoformat(b)).days  # from b to a


def entries(names, walk=True, first=None):
    """[{id, kind, start, end, running, episodes, liked, named}]: every entry of AniList that is called exactly like one of these names (named), and with walk
    all that follow or come before those: the other seasons, whatever they are called. One question for the name, sometimes one more with a second name, and up
    to four for seasons that weren't in the answer. first: the day the show began. If none of those called like it began around then, the name has more
    entries than one answer holds (Pokémon), so it asks once more for those of that time only."""
    mine = {same(n) for n in names if len(same(n)) >= 2}
    by, family, asked = {}, set(), 0
    named = lambda: {
        i
        for i, m in by.items()
        if mine
        & {
            same(n)
            for n in [m["title"]["romaji"], m["title"]["english"], m["title"]["native"]]
            + (m["synonyms"] or [])
            if n
        }
    }
    # TVmaze's first name may be its own, so one more try with another in our letters
    for name in [names[0]] + [n for n in names[1:] if re.search("[A-Za-z]", n) and same(n) != same(names[0])][
        :1
    ]:
        for m in ask(FIND, s=asked_as(name))["Page"]["media"]:
            by.setdefault(m["id"], m)
        family = named()
        if family:
            break
    if (
        walk
        and is_day(first)
        and not any(abs(days(day_of(by[i]["startDate"]) or "0001-01-01", first)) <= 366 for i in family)
    ):
        day = datetime.date.fromisoformat(first)
        a, b = (int((day + datetime.timedelta(d)).strftime("%Y%m%d")) for d in (-367, 367))
        for m in ask(NEAR, s=asked_as(names[0]), a=a, b=b)["Page"]["media"]:
            by.setdefault(m["id"], m)
        family = named()
    exact = set(family)
    for more in range(16 if walk else 0):  # a long show has many seasons in a row (Attack on Titan: seven)
        linked = {
            e["node"]["id"]
            for i in family
            for e in by[i]["relations"]["edges"]
            if e["relationType"] in NEXT and e["node"]["type"] == "ANIME"
        } - family
        missing = sorted(linked - set(by))[:25]
        if missing and asked < 4:
            asked += 1
            for m in ask(THOSE, i=missing)["Page"]["media"]:
                by[m["id"]] = m
        linked &= set(by)
        if not linked:
            break
        family |= linked
    return [
        dict(
            id=i,
            kind=by[i]["format"],
            start=day_of(by[i]["startDate"]),
            end=day_of(by[i]["endDate"], True),
            running=by[i]["status"] == "RELEASING",
            episodes=by[i]["episodes"] or 0,
            liked=by[i]["popularity"] or 0,
            named=i in exact,
        )
        for i in sorted(family)
    ]


def over(m):
    """The day an entry ended, or a guess from how many episodes it has if AniList doesn't say. Far away while it runs."""
    if m["end"]:
        return m["end"]
    return (
        "9999-01-01"
        if m["running"]
        else (
            datetime.date.fromisoformat(m["start"]) + datetime.timedelta(7 * (m["episodes"] or 26))
        ).isoformat()
    )


def pick(found, day=None, first=None, season=1, abroad=False):
    """The entry an episode belongs to, or None: the one that was running the day it first ran, a week of slack on either side, rather a series than a
    special and then the one that began closest to it. If nothing ran that day, the last one that began before, unless it was over for months by then.
    Without a day the one called like the show that began when the show did (first), in a first season, or else the oldest of them that began within a year of it.
    Whatever ran on the very day is the show. For all else one of the entries has to have begun within a year of the show: or they only share the name.
    abroad: TVmaze has the show as it ran in another country, years later (FLCL). Then its days say nothing, and only a name no other entry has tells which it is.
    """
    shows = [m for m in found if m["kind"] in SHOWS and m["start"]]
    named = [m for m in shows if m["named"]]
    if is_day(day):
        # so many days before it began or after it ended
        off = lambda m: max(0, days(m["start"], day), days(day, over(m)))
        best = min(shows, key=lambda m: (off(m), m["kind"] != "TV", abs(days(m["start"], day))), default=None)
        if best and off(best) <= 7:
            return best
    if is_day(first) and not any(abs(days(m["start"], first)) <= 366 for m in shows):
        return named[0] if abroad and len(named) == 1 and season < 2 else None
    if is_day(day):
        last = max((m for m in shows if m["start"] <= day), key=lambda m: m["start"], default=None)
        if last and days(day, over(last)) <= 120:
            return last
    if is_day(first) and named and season < 2:
        best = min(named, key=lambda m: abs(days(m["start"], first)))
        if abs(days(best["start"], first)) <= 60:
            return best
    # a remake is called like the show before it: then the one that began when this show did
    near = [m for m in named if is_day(first) and abs(days(m["start"], first)) <= 366]
    return min(near or named, key=lambda m: m["start"], default=None)


def pick_film(found, day=None):
    """The entry of a film: a film, or else a special, that is called exactly like it and came out within two months of that day, or in that year if AniList
    doesn't know the day. None if two fit: sequels are often called nearly the same."""
    named = [m for m in found if m["named"] and m["start"]]
    films = [m for m in named if m["kind"] == "MOVIE"] or [m for m in named if m["kind"] in FILMS]
    if not is_day(day):
        return films[0] if len(films) == 1 else None
    close = [m for m in films if abs(days(m["start"], day)) <= 60] or [
        m for m in films if m["start"][:4] == day[:4]
    ]
    return close[0] if len(close) == 1 else None


# a show as TVmaze has it
eastern = lambda show: show.get("type") == "Animation" and (
    show.get("language") in EAST or "Anime" in (show.get("genres") or [])
)


def maze_show(number):
    """What TVmaze knows of a show: all its names, when it began, and whether it is a cartoon from the East."""
    got = casts.ask(f"{casts.MAZE}/shows/{int(number)}?embed=akas")
    return dict(
        names=[got["name"]]
        + [a["name"] for a in (got.get("_embedded") or {}).get("akas") or [] if a.get("name")],
        first=got.get("premiered") or "",
        cartoon=eastern(got),
        abroad=got.get("language") not in EAST,
    )


def tmdb_show(number):
    got = casts.ask(f"{casts.TMDB}tv/{int(number)}?append_to_response=alternative_titles")
    others = [t.get("title") for t in (got.get("alternative_titles") or {}).get("results") or []]
    return dict(
        names=[n for n in [got.get("name"), got.get("original_name")] + others if n],
        first=got.get("first_air_date") or "",
        cartoon=any(g.get("id") == 16 for g in got.get("genres") or [])
        and got.get("original_language") in SPOKEN,
    )


def tmdb_film(number):
    got = casts.ask(f"{casts.TMDB}movie/{int(number)}?append_to_response=alternative_titles")
    others = [t.get("title") for t in (got.get("alternative_titles") or {}).get("titles") or []]
    return dict(
        names=[n for n in [got.get("original_title"), got.get("title")] + others if n],
        first=got.get("release_date") or "",
        cartoon=any(g.get("id") == 16 for g in got.get("genres") or [])
        and got.get("original_language") in SPOKEN,
    )


def film_kind(shared):
    """{number: TMDB's of a film, cartoon: whether it is one from the East}, by IMDb's number or "tmdb" and TMDB's. One quick question, with TMDB's key."""
    if shared.startswith("tmdb"):
        return dict(number=int(shared[4:]), cartoon=tmdb_film(int(shared[4:]))["cartoon"])
    hit = (
        next(
            iter(casts.ask(f"{casts.TMDB}find/{shared}?external_source=imdb_id").get("movie_results") or []),
            None,
        )
        or {}
    )
    return dict(
        number=hit.get("id") or 0,
        cartoon=16 in (hit.get("genre_ids") or []) and hit.get("original_language") in SPOKEN,
    )


def first_ran(kind, number, season, episode):
    """{day: when an episode first ran, as TVmaze or TMDB has it}. If they don't have that episode, the day its season began, or nothing."""
    try:
        got = casts.ask(
            f"{casts.MAZE}/shows/{number}/episodebynumber?season={season}&number={episode}"
            if kind == "maze"
            else f"{casts.TMDB}tv/{number}/season/{season}/episode/{episode}"
        )
        if got.get("airdate" if kind == "maze" else "air_date"):
            return dict(day=got["airdate" if kind == "maze" else "air_date"])
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    if season < 2:
        return dict(day="")
    try:
        if kind == "maze":
            return dict(
                day=next(
                    (
                        s.get("premiereDate") or ""
                        for s in casts.ask(f"{casts.MAZE}/shows/{number}/seasons")
                        if s.get("number") == season
                    ),
                    "",
                )
            )
        return dict(day=casts.ask(f"{casts.TMDB}tv/{number}/season/{season}").get("air_date") or "")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        return dict(day="")


def by_wikidata(imdb):
    """AniList's number of a film, if Wikidata has one for it, else 0. One short question for a film that has none, never asked twice in a row."""
    hits = casts.wikidata(
        "query&list=search&srnamespace=0&srlimit=1&srsearch="
        + casts.quote(f"haswbstatement:P345={imdb} haswbstatement:P8729"),
        True,
        patience=10,
    )["query"]["search"]
    if not hits:
        return 0
    got = casts.wikidata("wbgetclaims&property=P8729&entity=" + hits[0]["title"], True, patience=10)
    return next(
        (
            int(v)
            for v, _ in casts.values(got, "P8729")
            if isinstance(v, str) and re.fullmatch("[0-9]{1,9}", v)
        ),
        0,
    )


SHOW, FILM = re.compile(r"(maze|tmdb)(\d+):(\d+):(\d+)"), re.compile("tt[0-9]{5,10}")
# like server.Title.only_heard(), before everybody is listed
cartoon = lambda title: bool(title.voices) and len(title.voices) > 0.8 * len(title.people)


ASK = "ask"


def known(title, store, about=None):
    """Whether a title is a cartoon from Japan, China or Korea, as far as that can be said without asking anybody: nothing else is ever looked up at AniList. ASK if
    TVmaze or TMDB has to say it, see gate(). None for a film on a server without TMDB's key: there only Wikidata can tell, and nobody waits for that. title: a
    server.Title whose people are known. about: what TVmaze just said of the show, if it was asked, or what film_kind() said of the film.
    """
    shared = title.shared or ""
    show = SHOW.fullmatch(shared)
    if title.east is not None:
        return title.east  # it was said before, and saved with the cast
    if show:
        kind, number = show[1], int(show[2])
        if kind == "maze" and about:
            return eastern(about)
        note = store.note("titles", f"anime show {kind}{number}")
        if note:
            return bool(note["cartoon"])
        # a cast that was saved before we asked this doesn't say what kind of show it is, but who is only heard in it; TMDB often doesn't say even that
        return (
            False
            if kind == "tmdb" and not casts.KEY or kind == "maze" and title.people and not cartoon(title)
            else ASK
        )
    if ":" in shared or title.bare or not shared:
        return False
    if casts.KEY:
        note = about or store.note("titles", "anime kind " + shared)
        return bool(note["cartoon"]) if note else ASK
    return None if FILM.fullmatch(title.story or "") else False


def gate(title, store, about=None):
    """The same, and if need be TVmaze or TMDB is asked one quick question, which is noted."""
    may = known(title, store, about)
    if may != ASK:
        return may
    show = SHOW.fullmatch(title.shared)
    if show:
        return bool(
            store.noted(
                "titles",
                f"anime show {show[1]}{int(show[2])}",
                lambda: (maze_show if show[1] == "maze" else tmdb_show)(int(show[2])),
                7,
            )["cartoon"]
        )
    return bool(
        store.noted("titles", "anime kind " + title.shared, lambda: film_kind(title.shared), 30)["cartoon"]
    )


def new(title, store):
    """Whether AniList has to be asked which one a title is: not if somebody watched the same show or film in the last days."""
    show = SHOW.fullmatch(title.shared or "")
    return (
        store.note(
            "titles",
            f"anime seasons {show[1]}{int(show[2])}" if show else "anime film " + (title.story or ""),
        )
        is None
    )


def number_of(title, store, about=None):
    """AniList's number of what this title is, or None if it isn't there. title: a server.Title that gate() let through."""
    shared = title.shared or ""
    show = SHOW.fullmatch(shared)
    if show:
        kind, number, season, episode = show[1], int(show[2]), int(show[3]), int(show[4])
        its = store.noted(
            "titles",
            f"anime show {kind}{number}",
            lambda: (maze_show if kind == "maze" else tmdb_show)(number),
            7,
        )
        if not its["cartoon"] or not its["names"]:
            return None
        found = store.noted(
            "titles",
            f"anime seasons {kind}{number}",
            lambda: dict(found=entries(its["names"], True, its["first"])),
            7,
        )["found"]
        if not found:
            return None
        # so the next one who watches it asks nobody
        if about and is_day(about.get("aired")):
            day = about["aired"]
            store.keep("titles", f"anime day {shared}", dict(day=day), 7)
        else:
            day = store.noted(
                "titles", f"anime day {shared}", lambda: first_ran(kind, number, season, episode), 7
            )["day"]
        return (pick(found, day, its["first"], season, its.get("abroad", False)) or {}).get("id")
    imdb = title.story if FILM.fullmatch(title.story or "") else None
    if imdb:
        try:
            number = store.noted("titles", "anime film " + imdb, lambda: dict(number=by_wikidata(imdb)), 30)[
                "number"
            ]
        except Exception:
            if not casts.KEY:
                raise
            number = 0  # Wikidata is too busy: then by the names TMDB has
        if number or not casts.KEY:
            return number or None
    kind = store.noted("titles", "anime kind " + shared, lambda: film_kind(shared), 30)
    if not kind["cartoon"] or not kind["number"]:
        return None
    its = store.noted("titles", f"anime names tmdb{kind['number']}", lambda: tmdb_film(kind["number"]), 30)
    if not its["names"]:
        return None
    names = its["names"][:2] + [n for n in its["names"][2:] if re.search("[A-Za-z]", n)][:1]
    return (
        pick_film(
            store.noted(
                "titles", f"anime films tmdb{kind['number']}", lambda: dict(found=entries(names, False)), 7
            )["found"],
            its["first"],
        )
        or {}
    ).get("id")


def characters(number):
    """{titles: what AniList calls the entry, home: the language it was made in, people: [{id, name, other, main, picture, voices: {language: [names]}}]}: its
    first characters that have a picture, the main ones first, as the counted way took them."""
    edges, titles, home = [], [], "ja"
    neat = lambda s: " ".join((s or "").split())
    for page in (1, 2):
        got = ask(CAST, i=int(number), p=page)["Media"]
        titles, home = [got["title"]["romaji"], got["title"]["english"]], HOME.get(
            got.get("countryOfOrigin"), "ja"
        )
        edges += got["characters"]["edges"]
        if not got["characters"]["pageInfo"]["hasNextPage"]:
            break
    codes = {name: code for code, name in TONGUES.items()}
    people = []
    for e in edges:
        c = e["node"]
        picture = (c.get("image") or {}).get("large") or ""
        voices = {}
        if not neat(c["name"]["full"]) or not picture or "default" in picture:
            continue
        for v in e.get("voiceActors") or []:
            name, tongue = neat((v.get("name") or {}).get("full")), codes.get(v.get("languageV2") or "")
            if name and tongue and name not in voices.setdefault(tongue, []) and len(voices[tongue]) < 2:
                voices[tongue].append(name[:80])
        people.append(
            dict(
                id=c["id"],
                name=neat(c["name"]["full"])[:80],
                other=[neat(n)[:80] for n in c["name"]["alternative"] or [] if neat(n)][:12],
                main=e["role"] == "MAIN",
                picture=picture,
                voices={t: v for t, v in voices.items() if v},
            )
        )
    return dict(titles=titles, home=home, people=people[: drawn.MOST])


def words(name):
    """The words of a character's name, written one way. A single letter says nothing."""
    return frozenset(w for w in map(drawn.simple, re.split(r"[\s/,.\-]+", name)) if len(w) > 1)


def twice(pictures, people):
    """{place in people: address} for TVmaze's pictures of the characters, {name: address}: the one character with these very words in one of the names, or else with all
    words of one in the other ("Prince Bojji" is Bojji). Nobody if two fit."""
    out, names = {}, [{words(n) for n in [p["name"], *p["other"]]} - {frozenset()} for p in people]
    for name, address in pictures.items():
        mine = words(name)
        hits = [n for n, all_ in enumerate(names) if mine in all_] or [
            n for n, all_ in enumerate(names) if any(mine <= w or w <= mine for w in all_)
        ]
        if mine and len(hits) == 1:
            out.setdefault(hits[0], address)
    return out


def maze_pictures(title, store, about=None):
    """{a character's name: the address of TVmaze's picture} of a show. It comes with the cast, so TVmaze is only asked for it if that was saved without."""
    show = SHOW.fullmatch(title.shared or "")
    if not show or show[1] != "maze":
        return {}
    key = "anime pictures " + show[2]
    if about and "drawn" in about:
        store.keep("titles", key, about["drawn"], 7)
        return about["drawn"]
    return store.noted(
        "titles", key, lambda: casts.drawings_in(casts.ask(f"{casts.MAZE}/shows/{int(show[2])}/cast")), 7
    )


def called(title, mine, store):
    """{a character's number: how often the subtitles of this very episode name them}, or None without subtitles. It tells who of the small parts can be there at all."""
    key = f"anime called {mine.number} {title.shared}"
    found = store.note("titles", key)
    if found is not None:
        return found
    texts = title.texts
    if texts is None:  # its cast had been saved, so nobody asked for the subtitles this time
        show = SHOW.fullmatch(title.shared or "")
        texts = (
            casts.subtitles(title.story, *((int(show[3]), int(show[4])) if show else ()))
            if FILM.fullmatch(title.story or "")
            else []
        )
    if not texts:
        return None
    # None: a name without a word to look for
    counts = casts.said([dict(name=str(p["id"]), role=p["name"]) for p in mine.people], texts)
    found = {
        str(p["id"]): int(p["main"]) if counts[str(p["id"])] is None else counts[str(p["id"])]
        for p in mine.people
    }
    store.keep("titles", key, found, 7)
    return found


class Drawn:
    """The characters of one anime, and what the models know of them: the tagger some by name, at once; the others by a picture or two of each, once those are read. The same for every
    episode of a season and for everybody who watches it."""

    def __init__(self, number, cast):
        # ready: faces can be compared; whole: with everybody's pictures, by both models
        self.number, self.titles, self.home, self.people = (
            number,
            cast["titles"],
            cast.get("home") or "ja",
            cast["people"],
        )
        self.lock, self.ready, self.whole = threading.Lock(), threading.Event(), threading.Event()
        # which of them the tagger knows, by their places, and its weights for them
        self.known, self.head = None, None
        # the numbers of each one's pictures; their places in the order of their names; all of them as drawn.py wants them
        self.own, self.order, self.pictures = {}, [], None
        # where TVmaze has a picture of them, too; the files of those that will be read once more, see needed(), and what CCIP saw in them
        self.twice, self.raw = {}, {}
        # a small square of each one's picture, as a JPEG; when one couldn't be fetched for a card
        self.shown, self.missed = {}, {}
        # when it began to read their pictures, and when it was last needed
        self.begun, self.used = 0, time.time()
        # when somebody last waited for it, and when somebody last had a face without a name before it was whole
        self.wanted, self.hoped = 0, 0
        # when to try the pictures that didn't come once more; how often it tried
        self.again, self.tries = 0, 0
        # since when somebody waits for the pictures being read now; how many are still to come; seconds and pictures so far
        self.waited, self.todo, self.spent, self.read = 0, 0, 0.0, 0

    def names(self, reader):
        with self.lock:
            if self.known is None:
                self.known, self.head = reader.rows(self.people, self.titles)
        return self.known, self.head

    def needed(self):
        """([places of the characters whose pictures have to be read before faces can be compared], [all whose pictures are read when nobody waits]). The first ones only by
        CCIP, which is quick, and then everybody's by both models, which finds a third more. Nobody has to wait for any if the tagger knows every main character, or if faces can
        be compared already."""
        main = [n for n, p in enumerate(self.people) if p["main"]]
        others = [n for n, p in enumerate(self.people) if not p["main"]]
        return (
            []
            if set(main) <= set(self.known or []) or self.pictures is not None
            else main + others[: drawn.OTHERS]
        ), main + others

    def learned(self, place, numbers, square, took=None):
        with self.lock:
            if numbers is not None and len(numbers):
                self.own = {**self.own, place: numbers}
            if square:
                self.shown = {**self.shown, place: square}
            if took is not None:
                self.spent += took
                self.read += 1

    def left(self):
        """About how many seconds until the characters' own pictures are read, first the needed ones and then everybody's by both models: 0 if all are, None if nobody is reading them, or
        if somebody has been waiting for that for over two minutes: an app is told to ask again as long as this is a number, and that has to end.
        """
        if self.whole.is_set():
            return 0
        now = time.time()
        if not self.begun or self.waited and self.waited < now - 150:
            return None
        return max(1.0, self.todo * (self.spent / self.read if self.read else 0.3))

    def done(self, reader, places, last):
        """The pictures of the characters at these places are read, as far as they came: from now on faces are compared with them. With fewer than half of them, or with no
        main character, it wouldn't be the way that was counted, so then it stays with the tagger. last: this was everybody, by both models. Those that didn't come are tried twice
        more then, a quarter of an hour apart, and after that every six hours."""
        own = {n: v for n, v in self.own.items() if n in places and (not last or v.shape[1] > drawn.CCIP)}
        if own and 2 * len(own) >= len(places) and any(self.people[n]["main"] for n in own):
            order = sorted(own, key=lambda n: self.people[n]["name"])
            pictures = drawn.Pictures(
                [own[n] if last else own[n][:, : drawn.CCIP] for n in order],
                [self.people[n]["main"] for n in order],
                order,
                reader.strangers_for(self.titles),
                self.named(order),
            )
            with self.lock:
                self.order, self.pictures = order, pictures
        if last:
            self.tries += 1
            self.raw = {}
            self.again = (
                time.time() + (900 if self.tries < 3 else 6 * 3600)
                if any(n not in own for n in places)
                else 0
            )
        self.ready.set()

    def named(self, order):
        """For drawn.Pictures: whom of these the tagger knows by name, and its weights for them."""
        mine = [(order.index(n), i) for i, n in enumerate(self.known or []) if n in order]
        rows = [i for _, i in mine]
        return ([c for c, _ in mine], (self.head[0][rows], self.head[1][rows])) if mine else None

    def who(self, seen, numbers, called=None):
        """{place of a character: [how sure the tagger is of them or None, which face is theirs or None]} for one picture, by what both models saw in it. called: see called()."""
        found = {
            n: [round(float(s), 2), None]
            for n, s in zip(self.known or [], drawn.chances(seen, self.head) if self.known else [])
            if s >= drawn.SEEN
        }
        with self.lock:
            order, pictures = self.order, self.pictures
        said = None if called is None else [called.get(str(self.people[n]["id"]), 0) for n in order]
        for c, (_, face) in (
            pictures.named(numbers, said, seen) if pictures is not None and numbers is not None else {}
        ).items():
            found.setdefault(order[c], [None, None])[1] = face
        return found

    def count(self, called=None):
        """How many of them it can find at all: whom the tagger knows, and of those whose picture is read the main ones and whoever the subtitles name."""
        return len(
            set(self.known or [])
            | {
                n
                for n in self.order
                if self.people[n]["main"] or (called or {}).get(str(self.people[n]["id"]))
            }
        )

    def spoken(self, heard=None):
        """The language the voices are named in: the one somebody hears if AniList has voices in it, else the one the anime was made in."""
        return next(
            (t for t in (heard, self.home, "ja") if t and any(p["voices"].get(t) for p in self.people)), None
        )


def find(title, store, about=None):
    """The characters of a title as a Drawn, or None if AniList doesn't have it. An error if somebody didn't answer. title: a server.Title that gate() let through."""
    number = number_of(title, store, about)
    if not number:
        return None
    cast = store.noted("titles", f"anime cast {int(number)}", lambda: characters(number), 7)
    if not cast or not cast["people"]:
        return None
    with drawings_lock:
        mine = drawings.get(number) or Drawn(number, cast)
    return keep(mine)


def keep(mine):
    """An anime somebody just needed stays known, and goes back among the known ones if it had been forgotten while a title still used it."""
    with drawings_lock:
        mine = drawings.setdefault(mine.number, mine)
        drawings.move_to_end(mine.number)
        mine.used = time.time()
        while len(drawings) > KEPT:
            drawings.popitem(last=False)
    return mine


def forget(now):
    """The anime nobody watched for two days."""
    with drawings_lock:
        for number in [n for n, d in drawings.items() if d.used < now - 2 * 86400]:
            del drawings[number]


def tongue(text):
    """The language of a video's sound as an app says it (en, eng, en-US, English), as two letters, or None."""
    text = str(text or "").strip().lower()
    short = re.split(r"[-_ ]", text)[0]
    return (
        short
        if short in TONGUES
        else THREE.get(short) or next((code for code, name in TONGUES.items() if name.lower() == text), None)
    )


def voice(person, home, heard=None):
    """(who speaks a character, in which language): in the language somebody hears, else in the one the anime was made in, else in Japanese. (None, None) if AniList has nobody."""
    return next(
        ((person["voices"][t][0], t) for t in (heard, home, "ja") if t and person["voices"].get(t)),
        (None, None),
    )


def fold(name):
    """A name as the set of its words, written one way: the sites write Japanese names in more than one way and order (Yūma Uchida, Uchida Yuuma, Jun'ya Enoki)."""
    return frozenset(
        filter(
            None,
            (
                re.sub(
                    "ou|oo|oh(?![aeiou])",
                    "o",
                    "".join(c for c in unicodedata.normalize("NFD", w) if c.isalnum())
                    .lower()
                    .replace("uu", "u"),
                )
                for w in re.split(r"[\s,.\-]+", name)
            ),
        )
    )


def listed(name, people):
    """Whoever on a cast list is this voice actor, or None: the same words in any order. Never by a part of the name, because many share a first name, and
    not if two on the list fit."""
    mine = fold(name)
    fits = [p for p in people if mine and mine in (fold(p["name"]), fold(p.get("also") or ""))]
    return fits[0] if len(fits) == 1 else next((p for p in fits if p["name"] == name), None)
