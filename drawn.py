"""Who is in a drawn picture: the characters of one anime, by name. Like faces.py it only ever chooses among the characters of that one title.

Three models. A name tagger (VBLIS, opoeci6/vblis-anime-characters, Apache-2.0: a WD v3 picture model with a last layer for 24,524 characters by name) looks at the whole
picture once and says which of this title's characters are in it. It needs no picture of them, only their name on its list, and most of a less-known anime isn't on it. So a
finder for drawn faces (deepghs/anime_face_detection, MIT) says where the faces are, and each is compared with a picture or two of every character, twice: by CCIP
(deepghs/ccip_onnx, OpenRAIL), which says whether two drawn pictures show the same character, and by what the tagger saw in the squares around the face, which comes with its one
look. With a few clues to who can be there at all, that gives each character a chance (Pictures).

Counted on 288 paused pictures of 24 anime with 177 characters clearly in them, each anime judged by numbers the others had taught: it names 88 of
the 151 in the less-known ones, 104 right names in all with those who are hard to see, and 1 wrong; and 24 of the 26 in three popular ones. With the same pictures dark, hazy or in
coloured light it has 37 wrong names among 924 right ones; and if somebody isn't on AniList's list at all, their face gets a wrong name in 13 of 261 pictures. Until 1.5 only main
characters were compared, by CCIP alone, and that named 44 and 21.
The models are the makers' own ones made small (get_models.py): they look at smaller pictures and are kept in 8-bit numbers, a tenth of the time and a quarter of the memory of
the big ones."""

import concurrent.futures, json, os, re, threading, time, unicodedata
import cv2, numpy as np

MODELS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "anime")
FILES = (
    "tagger.onnx",
    "tagger-head.npy",
    "tagger-names.json",
    "faces.onnx",
    "ccip.onnx",
    "strangers.npy",
    "strangers-seen.npy",
)
# every size below belongs to a picture this wide, as the counted ones were
WIDE = 640
SEEN = 0.85  # the tagger's makers count a character as found from here
# how sure the finder has to be, and how much two of its boxes may overlap
IS_A_FACE, ONE_FACE = 0.3, 0.7
# pixels: the cut around a face in a paused picture, and in a character's own picture
LEAST, OWN_LEAST = 44, 32
# how sure the faces have to be of a character, see Pictures. From here, 1 name in 100 was wrong; from 0.5 there would be a tenth more names, and 1 in 25 wrong. 1.5.1 had 0.75: of the names it lost with that, 9 in 10 were right
SURE = 0.7
# so much spread there is at least among CCIP's differences; with fewer characters than this at AniList, those who are missing there got the names of the small parts; so many numbers CCIP has for a face
CALM, FEW, CCIP = 0.04, 10, 768
# what each clue counts, learned on 24 anime
BOTH = dict(
    here=2.49,
    usual=0.84,
    second=1.68,
    place=-1.19,
    named=0.52,
    never=-2.0,
    unsaid=-1.28,
    silent=-1.24,
    unlike=0.05,
    seen=3.0,
    nobody=8.12,
)
# the same until the tagger has seen the characters' own pictures, too
EARLY = dict(
    here=2.54,
    usual=1.57,
    second=0,
    place=-1.15,
    named=0.53,
    never=-1.9,
    unsaid=-1.2,
    silent=-1.51,
    unlike=0.2,
    seen=3.0,
    nobody=7.82,
)
# characters of a title, and faces in one paused picture: the biggest ones
MOST, FACES = 40, 16
# besides the main characters, so many are enough to compare faces with; the rest is read when there is time
OTHERS = 10
# pixels: what the tagger sees, what CCIP sees of a face, and the longer side of a character's own picture for the finder
WHOLE, FACE, PORTRAIT = 320, 192, 480
SQUARE = 240  # pixels: a character's picture for a card
# three of the nine series of strangers are anime: for them, their own rows are left out, for CCIP and for the tagger
OWN = (
    ("kimetsunoyaiba", (0, 27), (0, 23)),
    ("jujutsukaisen", (27, 55), (23, 49)),
    ("spyfamily", (55, 99), (49, 85)),
)
# what the tagger saw in each square of a picture, before it makes one description of all of them; its maker's name for it
SQUARES = b"/core_model/norm/LayerNormalization_output_0"
MEAN, SPREAD = (
    np.array([0.48145466, 0.4578275, 0.40821073], np.float32)[:, None, None],
    np.array([0.26862954, 0.26130258, 0.27577711], np.float32)[:, None, None],
)

# Tanjirou is tanjiro, Yuuji is yuji, and so are Tanjirō and Yūji
simple = lambda s: re.sub(
    r"ou|oo", "o", re.sub(r"uu", "u", re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", s.lower())))
)


def parts(tag):
    """A name on the tagger's list as (the words of the name, the words in brackets behind it): "anya_(spy_x_family)"."""
    m = re.match(r"^(.*?)(?:_\((.*)\))?$", tag)
    return frozenset(filter(None, map(simple, m[1].split("_")))), set(
        filter(None, map(simple, (m[2] or "").split("_")))
    )


def ties(people, titles, by):
    """{place in people: row of the tagger} for the characters it knows by name. people: [{name, other: [names]}], titles: what the anime is called.
    Tried in this order, and only if exactly one name on its list fits: the same words in any order; a name there that has this title in brackets and is
    a part of the character's ("anya_(spy_x_family)" for Anya Forger); the same for the character's other names ("twilight_(spy_x_family)"); one long word
    of the name that only one name there has ("thorfinn"). A name that has another series in brackets never counts, and none is given twice.
    """
    words = {simple(w) for s in titles if s for w in re.split(r"[\s:×-]+", s) if len(simple(w)) > 2}
    out = {}
    of = lambda n: frozenset(simple(w) for w in re.split(r"[\s]+", re.sub(r"\(.*?\)", " ", n)) if simple(w))

    def exact(name, loose):
        hits = by.get(name, [])
        return [i for i, where in hits if where & words] or [
            i for i, where in hits if not where and (loose or len(name) > 1)
        ]

    for n, p in enumerate(people):
        main = of(p["name"])
        tries = [
            exact(main, True),
            [i for base, hits in by.items() if base and base < main for i, where in hits if where & words],
        ] + [exact(of(o), False) for o in p.get("other") or []]
        tries.append(
            [
                i
                for base, hits in by.items()
                if len(base) == 1 and base < main and len(next(iter(base))) >= 6 and len(hits) == 1
                for i, where in hits
                if not where
            ]
        )
        for found in (sorted(set(t)) for t in tries):
            if len(found) == 1 and found[0] not in out.values():
                out[n] = found[0]
            if found:
                break
    return out


def overlap(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    both = max(0, w) * max(0, h)
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both + 1e-9)


def around(box, img, by=2.0):
    """A square this many times as big around the middle of a face, cut to the picture: CCIP wants the hair too. None if hardly anything is left."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = box[:4]
    cx, cy, side = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) * by
    x0, y0, x1, y1 = (
        int(max(0, cx - side / 2)),
        int(max(0, cy - side / 2)),
        int(min(W, cx + side / 2)),
        int(min(H, cy + side / 2)),
    )
    return (x0, y0, x1, y1) if x1 - x0 >= 8 and y1 - y0 >= 8 else None


side = lambda box: min(box[2] - box[0], box[3] - box[1])


def small(img, most=WIDE, widest=True):
    """The picture no wider than the counted ones were, or with no side longer."""
    h, w = img.shape[:2]
    big = w if widest else max(h, w)
    return (
        img
        if big <= most
        else cv2.resize(img, (round(w * most / big), round(h * most / big)), interpolation=cv2.INTER_AREA)
    )


def unpacked(raw):
    """A picture file as OpenCV wants it. What is see-through becomes white."""
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.dtype != np.uint8:
        img = (img / 257).astype(np.uint8) if img.dtype == np.uint16 else img.astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:
        clear = img[:, :, 3:4].astype(np.float32) / 255
        img = (img[:, :, :3].astype(np.float32) * clear + 255 * (1 - clear)).astype(np.uint8)
    return np.ascontiguousarray(img[:, :, :3])


def alike(a, b):
    """How alike each of these is to each of those for CCIP, by their numbers: minus its difference, so 0 is the same picture and -1 nothing in common. Its
    second model is nothing but this sum."""
    if not len(a) or not len(b):
        return np.zeros((len(a), len(b)), np.float32)
    a, b = (
        v / np.linalg.norm(v, axis=-1, keepdims=True)
        for v in (np.asarray(a, np.float32), np.asarray(b, np.float32))
    )
    return -np.clip((29.186422 - 29.186419 * (a @ b.T)) / 58.372845, 0, 1).astype(np.float32)


def size(raw):
    """(width, height) as the start of a JPEG, PNG, GIF or WebP file gives them, or (0, 0): nobody can make us unpack a giant."""
    if raw[:2] == b"\xff\xd8":
        i = 2
        while i + 9 <= len(raw) and raw[i] == 0xFF:
            kind = raw[i + 1]
            if kind == 0xFF:
                i += 1
                continue
            if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(raw[i + 7 : i + 9], "big"), int.from_bytes(raw[i + 5 : i + 7], "big")
            if kind < 0xC0 or 0xD0 <= kind <= 0xD9:
                break
            i += 2 + int.from_bytes(raw[i + 2 : i + 4], "big")
    elif raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[12:16] == b"IHDR":
        return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
    elif raw[:4] == b"GIF8":
        return int.from_bytes(raw[6:8], "little"), int.from_bytes(raw[8:10], "little")
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" and len(raw) >= 30:
        if raw[12:16] == b"VP8X":
            return 1 + int.from_bytes(raw[24:27], "little"), 1 + int.from_bytes(raw[27:30], "little")
        if raw[12:16] == b"VP8 ":
            return (
                int.from_bytes(raw[26:28], "little") & 0x3FFF,
                int.from_bytes(raw[28:30], "little") & 0x3FFF,
            )
        if raw[12:16] == b"VP8L":
            bits = int.from_bytes(raw[21:25], "little")
            return 1 + (bits & 0x3FFF), 1 + (bits >> 14 & 0x3FFF)
    return 0, 0


def card(img, face=None):
    """A character's picture as a small square JPEG for a card: around the face if one was found, else the top of the picture, where a portrait has the head."""
    H, W = img.shape[:2]
    if face:
        x0, y0, x1, y1 = face[:4]
        side = int(min(max(x1 - x0, y1 - y0) * 2.2, W, H))
        left, top = int(min(max((x0 + x1 - side) / 2, 0), W - side)), int(
            min(max((y0 + y1) / 2 - side * 0.52, 0), H - side)
        )
    else:
        side = min(W, H)
        left, top = (W - side) // 2, 0
    part = cv2.resize(
        img[top : top + side, left : left + side],
        (SQUARE, SQUARE),
        interpolation=cv2.INTER_AREA if side > SQUARE else cv2.INTER_CUBIC,
    )
    return cv2.imencode(".jpg", part, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


class Reader:
    """The three models. They can be used by several threads at once."""

    def __init__(self, threads=2):
        # before it loads: else it tells its maker about every model it runs
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        import onnxruntime as ort  # only here, so a server without anime never needs it

        def model(name):
            so = ort.SessionOptions()
            so.intra_op_num_threads, so.inter_op_num_threads, so.log_severity_level = threads, 1, 3
            # or its threads would keep the processor busy while they wait, and it the memory
            so.add_session_config_entry("session.intra_op.allow_spinning", "0")
            so.enable_cpu_mem_arena = False
            return ort.InferenceSession(os.path.join(MODELS, name), so, providers=["CPUExecutionProvider"])

        self.tagger, self.finder, self.ccip = model("tagger.onnx"), model("faces.onnx"), model("ccip.onnx")
        # a row for each character it knows, in half precision; it stays on the disk, a title only needs a few rows
        self.head = np.load(os.path.join(MODELS, "tagger-head.npy"), mmap_mode="r")
        # the faces of nine other series, in CCIP's numbers: what a character's picture looks like to somebody else
        self.strangers = np.load(os.path.join(MODELS, "strangers.npy")).astype(np.float32)
        # those the finder of today sees in the same pictures, as the tagger sees them
        self.strangers_seen = np.load(os.path.join(MODELS, "strangers-seen.npy")).astype(np.float32)
        if (
            self.strangers.shape != (298, 768)
            or self.strangers_seen.shape != (236, 768)
            or self.head.shape[1] != 769
        ):
            raise ValueError(
                "strangers.npy, strangers-seen.npy or tagger-head.npy isn't the one this was counted with"
            )

    def strangers_for(self, titles):
        """The strangers for an anime with these names, for CCIP and for the tagger: all of them, but never its own characters."""
        names = [simple(t) for t in titles if t]
        mine = [rows for key, *rows in OWN if any(key in n for n in names)]
        return tuple(
            np.delete(all_, [i for rows in mine for i in range(*rows[way])], axis=0)
            for way, all_ in enumerate((self.strangers, self.strangers_seen))
        )

    def rows(self, people, titles):
        """(which characters the tagger knows: their places in people, its weights for them). Its list of 24,524 names is only read for this, once for each anime."""
        with open(os.path.join(MODELS, "tagger-names.json"), encoding="utf-8") as f:
            names = json.load(f)["characters"]
        if len(names) != len(self.head):
            raise ValueError("the tagger's names and rows don't belong together")
        by = {}
        for row, c in enumerate(names):
            name, where = parts(c["tag"])
            by.setdefault(name, []).append((row, where))
        found = ties(people, titles, by)
        rows = np.array([self.head[row] for row in found.values()], np.float32).reshape(-1, 769)
        return list(found), (rows[:, :768], rows[:, 768])

    def squares(self, img):
        """What the tagger sees in a picture, in 768 numbers for each of its 20 x 20 squares. The average of all of them is its description of the whole picture. As its makers want
        it: made square on white, blue first, 0 to 255. The white bars have to stay: it uses them, and without them it knew a third fewer. But 320 pixels are as good as the 448 it
        was made for."""
        h, w = img.shape[:2]
        m = max(h, w)
        page = np.full((m, m, 3), 255, np.uint8)
        page[(m - h) // 2 : (m - h) // 2 + h, (m - w) // 2 : (m - w) // 2 + w] = img
        page = cv2.resize(
            page, (WHOLE, WHOLE), interpolation=cv2.INTER_AREA if m > WHOLE else cv2.INTER_CUBIC
        ).astype(np.float32)
        return self.tagger.run([SQUARES.decode()], {"input": page[None]})[0][0].astype(np.float32)

    @staticmethod
    def parts(squares, img, cuts):
        """What it saw in each of these parts of the picture: the average of the squares there, each by how much of it lies inside. 768 numbers each."""
        h, w = img.shape[:2]
        m, n = max(h, w), WHOLE // 16
        left, top = (m - w) // 2, (m - h) // 2
        inside = lambda a, b: np.clip(
            np.minimum(np.arange(1, n + 1), b * n / m) - np.maximum(np.arange(n), a * n / m), 0, 1
        )
        shares = np.array(
            [
                np.outer(inside(y0 + top, y1 + top), inside(x0 + left, x1 + left)).reshape(-1)
                for x0, y0, x1, y1 in cuts
            ],
            np.float32,
        ).reshape(-1, n * n)
        return shares @ squares / (shares.sum(1, keepdims=True) + 1e-6)

    def find(self, img, size):
        """The drawn faces at one size (width, height), as [(left, top, right, bottom)] in the picture's own pixels, the surest first."""
        H, W = img.shape[:2]
        w, h = size
        x = (
            cv2.cvtColor(cv2.resize(img, (w, h), interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2RGB).astype(
                np.float32
            )
            / 255
        ).transpose(2, 0, 1)[None]
        out = self.finder.run(["output0"], {"images": x})[0][0]
        sure = out[4:].max(axis=0)
        keep = sure > IS_A_FACE
        out, sure = out[:, keep].T, sure[keep]
        if not len(out):
            return []
        boxes = np.stack(
            [
                out[:, 0] - out[:, 2] / 2,
                out[:, 1] - out[:, 3] / 2,
                out[:, 0] + out[:, 2] / 2,
                out[:, 1] + out[:, 3] / 2,
            ],
            axis=1,
        )
        order, chosen = sure.argsort()[::-1], []
        area = lambda b: (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
        while len(order):
            i, rest = order[0], order[1:]
            chosen.append(i)
            both = np.clip(
                np.minimum(boxes[i, 2], boxes[rest, 2]) - np.maximum(boxes[i, 0], boxes[rest, 0]), 0, None
            ) * np.clip(
                np.minimum(boxes[i, 3], boxes[rest, 3]) - np.maximum(boxes[i, 1], boxes[rest, 1]), 0, None
            )
            order = rest[both / (area(boxes[i]) + area(boxes[rest]) - both + 1e-9) <= ONE_FACE]
        return [
            (
                max(0, int(round(x0 / w * W))),
                max(0, int(round(y0 / h * H))),
                min(W, int(round(x1 / w * W))),
                min(H, int(round(y1 / h * H))),
            )
            for x0, y0, x1, y1 in boxes[chosen]
        ]

    def faces(self, img, wide):
        """[(the cut around a face, the face itself)], each face once, in a picture made so wide."""
        H, W = img.shape[:2]
        found = []
        for face in self.find(img, (32 * max(1, round(wide / 32)), 32 * max(1, round(wide * H / W / 32)))):
            cut = around(face, img)
            if cut and not any(overlap(f[0], cut) >= 0.8 for f in found):
                found.append((cut, face))
        return found

    def numbers(self, img, cuts):
        """What CCIP makes of each of these parts of a picture: 768 numbers each."""
        out = []
        for i in range(0, len(cuts), 8):
            some = [
                cv2.cvtColor(
                    cv2.resize(
                        img[y0:y1, x0:x1],
                        (FACE, FACE),
                        interpolation=cv2.INTER_AREA if min(x1 - x0, y1 - y0) > FACE else cv2.INTER_LINEAR,
                    ),
                    cv2.COLOR_BGR2RGB,
                )
                for x0, y0, x1, y1 in cuts[i : i + 8]
            ]
            out.append(
                self.ccip.run(
                    ["output"],
                    {
                        "input": np.stack(
                            [((c.astype(np.float32) / 255).transpose(2, 0, 1) - MEAN) / SPREAD for c in some]
                        ).astype(np.float32)
                    },
                )[0]
            )
        return np.concatenate(out) if out else np.zeros((0, 768), np.float32)

    def biggest(self, img):
        """(the cut around the biggest face in a character's own picture, that face), or (None, None). Posters full of small heads only gave wrong names. img: already small()."""
        h, w = img.shape[:2]
        found = [f for f in self.faces(img, PORTRAIT * w / max(h, w)) if side(f[0]) >= OWN_LEAST]
        return max(found, key=lambda f: side(f[0]), default=(None, None))

    def own(self, img, both=False, before=None):
        """(a character's own picture as numbers: the whole of it and the biggest face in it, that face or None, what to give back as before). By CCIP, or by both models. before: what CCIP
        and the finder made of the same picture, so only the tagger has to look."""
        if before:
            cuts, numbers, face = before
        else:
            h, w = img.shape[:2]
            cut, face = self.biggest(img)
            cuts = [(0, 0, w, h)] + ([cut] if cut else [])
            numbers = self.numbers(img, cuts)
        return (
            np.concatenate([numbers, self.parts(self.squares(img), img, cuts)], 1) if both else numbers,
            face,
            (cuts, numbers, face),
        )

    def cuts(self, img):
        """([the cut around each face that is big enough], [those faces themselves in thousandths of the picture]) of a paused picture, small(). With very many faces only the biggest."""
        h, w = img.shape[:2]
        found = [(cut, face) for cut, face in self.faces(img, WIDE) if side(cut) >= LEAST]
        if len(found) > FACES:
            least = sorted(side(cut) for cut, _ in found)[-FACES]
            found = [f for f in found if side(f[0]) >= least][:FACES]
        return [cut for cut, _ in found], [
            [round(1000 * v / d) for v, d in zip((x0, y0, x1 - x0, y1 - y0), (w, h, w, h))]
            for _, (x0, y0, x1, y1) in found
        ]

    def look(self, img):
        """(what the tagger sees, the cuts around the faces, their numbers by both models, the faces themselves) of a paused picture, all at once. The server takes these steps one by one."""
        img = small(img)
        cuts, boxes = self.cuts(img)
        squares = self.squares(img)
        return (
            squares.mean(0),
            cuts,
            np.concatenate([self.numbers(img, cuts), self.parts(squares, img, cuts)], 1),
            boxes,
        )


# how sure the tagger is of each character it knows, by what it saw
chances = lambda seen, head: 1 / (1 + np.exp(-(seen @ head[0].T + head[1])))


unit = lambda v: v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-9)
# numbers as chances that make one together
share = lambda x: (lambda e: e / e.sum(-1, keepdims=True))(np.exp(x - x.max(-1, keepdims=True)))


def best_of(scores, owners, n):
    """Faces x characters: how alike each face is to the most alike picture of each character. owners: whose picture each column is."""
    table = np.full((scores.shape[0], n), -9.0, np.float32)
    for c in range(n):
        mine = [j for j, o in enumerate(owners) if o == c]
        if mine:
            table[:, c] = scores[:, mine].max(axis=1)
    return table


class Likeness:
    """How far each character stands out for a face, by one of the two models that saw the pictures."""

    def __init__(self, pictures, owners, count, strangers, compare):
        self.pictures, self.owners, self.count, self.compare = pictures, owners, count, compare
        others = best_of(compare(strangers, pictures), owners, count)
        self.usual, self.spread = others.mean(0), others.std(0) + 1e-6

    def out(self, faces, calm=1e-6):
        """Faces x characters, twice: how much more alike they are than the other characters are to this face, and than this character's picture is to the faces of strangers: some
        pictures are a little like everybody, and that says nothing."""
        table = best_of(self.compare(faces, self.pictures), self.owners, self.count)
        rest = np.sort(table, axis=1)[:, :-1]
        return (
            (table - rest.mean(1, keepdims=True)) / np.sqrt(rest.var(1, keepdims=True) + calm**2)
            if self.count > 3
            else table
        ), (table - self.usual) / self.spread


class Pictures:
    """What is known of the characters of one anime, to say who a face is: a sum of a few clues for each character, against a fixed number for nobody we know, as chances that make one
    together. How alike the face is to their pictures counts most, for CCIP and for the tagger (what it saw in the squares around the face). Then whether they can be there at all:
    AniList has those who matter most first, the subtitles of this very episode name most of those who are in it, and whom the tagger knows in the whole picture is most likely the face
    that is most like them: without that, Gojo's face got Megumi's name while the tagger was sure of Gojo."""

    def __init__(self, known, main, place, strangers, named=None):
        """known: [numbers of a character's pictures], in the order of their names, each by CCIP or all of them by both models; main: which of them are main characters; place: where they are on
        AniList's list; strangers: (faces of other series by CCIP, and by the tagger); named: ([which of them the tagger knows by name], its weights for them).
        """
        self.by_name = named or ([], None)
        owners, every, self.main, self.place = (
            [n for n, v in enumerate(known) for _ in v],
            np.concatenate(known),
            np.array(main, bool),
            np.log1p(np.array(place, np.float32)),
        )
        self.both = every.shape[1] > CCIP
        self.first = Likeness(every[:, :CCIP], owners, len(known), strangers[0], alike)
        if self.both:
            middle, wide = strangers[1].mean(0), strangers[1].std(0) + 1e-6
            self.second = Likeness(
                every[:, CCIP:],
                owners,
                len(known),
                strangers[1],
                lambda a, b: unit((a - middle) / wide) @ unit((b - middle) / wide).T,
            )

    def clues(self, faces, said=None):
        """{clue: faces x characters}, by the names in BOTH. said: how often the subtitles of this very episode name each character, None without subtitles."""
        unlike, (which, head) = np.zeros((len(faces), len(self.main)), np.float32), self.by_name
        # it is often wrong about who a small part of a picture is, but seldom about who it isn't
        if which and faces.shape[1] > CCIP:
            unlike[:, which] = np.clip(faces[:, CCIP:] @ head[0].T + head[1], -10, 0)
        here, usual = self.first.out(faces[:, :CCIP], CALM)
        never = np.zeros(len(self.main), bool) if said is None else np.array(said) == 0
        other = ~self.main
        return dict(
            here=here,
            usual=usual,
            second=sum(self.second.out(faces[:, CCIP:])) / 2 if self.both else 0 * here,
            place=self.place,
            named=other & ~never & (said is not None),
            never=other & never,
            unsaid=self.main & never,
            silent=other & (said is None),
            unlike=unlike,
        )

    def chances(self, faces, said=None, whole=None):
        """Faces x (characters and nobody). whole: what the tagger saw in the whole picture. Whoever it knows there by name is one of the faces, so that counts for the one most like them."""
        how, clues, (which, head) = BOTH if self.both else EARLY, self.clues(faces, said), self.by_name
        out = sum(how[k] * v for k, v in clues.items()) - (99 * ~self.main if len(self.main) < FEW else 0)
        table = lambda: share(np.concatenate([out, np.full((len(faces), 1), how["nobody"])], 1))
        if which and whole is not None and len(faces):
            out[table()[:, which].argmax(0), which] += how["seen"] * chances(whole, head)
        return table()

    def named(self, faces, said=None, whole=None):
        """{character: (how sure, which face)} for a picture, by the numbers of its faces. Each face has one favourite, and each character one face."""
        found = {}
        for face, row in enumerate(self.chances(faces, said, whole)[:, :-1] if len(faces) else ()):
            c = int(np.argmax(row))
            if row[c] >= SURE and row[c] > found.get(c, (0,))[0]:
                found[c] = float(row[c]), face
        return found


def there():
    """Whether all files are there, and the tagger is one that also tells what it saw in each square: get_models.py names that at the end of its file (since version 1.5)."""
    if not all(os.path.exists(os.path.join(MODELS, f)) for f in FILES):
        return False
    with open(os.path.join(MODELS, FILES[0]), "rb") as f:
        f.seek(-len(SQUARES), 2)
        return f.read() == SQUARES


lock, reader, loading, used, failed = threading.Lock(), None, None, 0.0, 0.0


def load(job, threads):
    global reader, failed
    t = time.time()
    try:
        mine = Reader(threads)
    except BaseException as e:
        with lock:
            failed = time.time()
        print("the models for anime don't load:", type(e).__name__, str(e)[:120], flush=True)
        job.set_exception(e)
        return
    with lock:
        reader = mine
    print(f"anime: the models are loaded, {time.time() - t:.1f} s", flush=True)
    job.set_result(mine)


def get(threads=2, patience=30):
    """The models, loaded in the background when the first anime needs them: about 250 MB of memory. None if they aren't there after so many seconds, or don't load at
    all: then it tries again ten minutes later."""
    global loading, used
    with lock:
        used = time.time()
        if reader is not None:
            return reader
        if loading is None or loading.done() and failed < time.time() - 600:
            job = concurrent.futures.Future()
            try:
                threading.Thread(target=load, args=(job, threads), daemon=True).start()
            except RuntimeError:
                return None  # no thread to be had: the next look tries again
            loading = job
        job = loading
    try:
        return job.result(max(0, patience))
    except Exception:
        return None  # not yet, or not at all


def drop(idle=3600):
    """Gives the memory back if no anime was looked at for an hour. Whether it did."""
    global reader, loading
    with lock:
        if reader is None or used > time.time() - idle:
            return False
        reader = loading = None
        return True
