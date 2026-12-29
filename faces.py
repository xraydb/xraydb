"""Finds the faces in a picture and says which of the given people they are. It only ever compares with the photos it was given
for this title: somebody who isn't in the cast list gets no name.

YuNet (OpenCV Zoo, MIT) finds the faces; RetinaFace (yakhyo/retinaface-pytorch, MIT) looks again at each one, throws out what isn't
a face and gives a second opinion on where the eyes, nose and mouth are. Two models then say what the face looks like: EdgeFace
(Idiap, BSD-3-Clause) is best from the side and far away, SFace (OpenCV Zoo, Apache-2.0) behind a mask."""

import itertools, os
import cv2, numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = os.path.join(HERE, "models")
SMALLEST = 0.027  # of the picture's width; smaller faces say too little
# the finder misses faces that are very small or fill the picture, so it looks at copies
SIZES = (960, 640, 320, 200)
# enough for cast photos: the same numbers in half the time (355 photos)
PORTRAIT = (640, 320, 200)
IS_A_FACE = 0.3
# How much each clue counts, learned from about 5,000 faces in 60 films and episodes and from how much they look like the people
# of all other casts, always tested on titles that weren't used for learning. First for a person: likeness for EdgeFace, for SFace,
# their character's share of all names that are said, never named and not listed for this episode, how many pictures from the title itself there are of them
# (with more of them a stranger is more easily like one). Then for "nobody I know": always, a face from the side, a small one, how clear SFace finds it (a
# clear face must look more like its photo than a dim one), how sure the finder is.
CLUES = dict(
    subtitles=((32.29, 6.85, 2.44, -6.18, -1.19), (6.333, 0.47, -0.677, 0.721, -6.682)),
    none=((33.87, 6.89, 0, 0, -0.69), (11.779, 0.594, -0.659, 0.85, -9.907)),
)
# Over 0.6, in scenes from films, 92 of 100 faces get their name, also from the side and in the dark, and of 250 strangers 1 gets one. Over 0.3 that is 93 and 3.
# ASK: from here on a face gets a "?": half of those are one of the names on it, the others mostly extras
MAYBE, SURE, ASK = 0.3, 0.6, 0.2
# how clear (the length of SFace's numbers) a face in a picture from the title has to be to learn from it
CLEAR = 9.5


def overlap(a, b):
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / min(a[2] * a[3], b[2] * b[3])


def aside(f):
    """Seen from the side: the nose is far from the middle of the eyes."""
    return abs(f[8] - (f[4] + f[6]) / 2) / (abs(f[6] - f[4]) + 1e-6) * 2 >= 0.75


unit = lambda v: v / np.linalg.norm(v, axis=-1, keepdims=True)


class SecondLook:
    # as good as 320 for a face that is cut out already, in a quarter of the time
    SIDE = 160

    def __init__(self):
        self.net = cv2.dnn.readNetFromONNX(os.path.join(MODELS, "retinaface_mnet_v2.onnx"))
        self.boxes = np.array(
            [
                ((j + 0.5) * step / self.SIDE, (i + 0.5) * step / self.SIDE, m / self.SIDE, m / self.SIDE)
                for sizes, step in (((16, 32), 8), ((64, 128), 16), ((256, 512), 32))
                for i, j in itertools.product(range(self.SIDE // step), repeat=2)
                for m in sizes
            ],
            np.float32,
        )

    def __call__(self, img, f):
        """How sure it is that this is a face, and the same face with its own points."""
        x, y, w, h = f[:4]
        x0, y0 = max(0, int(x - w * 0.55)), max(0, int(y - h * 0.55))
        part = img[y0 : int(y + h * 1.55), x0 : int(x + w * 1.55)]
        k = self.SIDE / max(part.shape[:2])
        small = cv2.resize(
            part,
            (max(1, int(part.shape[1] * k)), max(1, int(part.shape[0] * k))),
            interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC,
        )
        page = np.zeros((self.SIDE, self.SIDE, 3), np.float32)
        page[: small.shape[0], : small.shape[1]] = small
        self.net.setInput(np.ascontiguousarray((page - np.float32((104, 117, 123))).transpose(2, 0, 1)[None]))
        out = {o.shape[-1]: o[0] for o in self.net.forward(self.net.getUnconnectedOutLayersNames())}
        p = self.boxes
        middle = p[:, :2] + out[4][:, :2] * 0.1 * p[:, 2:]
        size = p[:, 2:] * np.exp(out[4][:, 2:] * 0.2)
        box = np.c_[middle - size / 2, size] * self.SIDE / k + (x0, y0, 0, 0)
        sure = out[2][:, 1]
        wide = np.clip(np.minimum(box[:, 0] + box[:, 2], x + w) - np.maximum(box[:, 0], x), 0, None)
        high = np.clip(np.minimum(box[:, 1] + box[:, 3], y + h) - np.maximum(box[:, 1], y), 0, None)
        both = wide * high
        same = both / (box[:, 2] * box[:, 3] + w * h - both + 1e-6)
        fits = (same > 0.35) & (sure > IS_A_FACE)
        if not fits.any():
            return 0.0, f
        i = int(np.argmax(np.where(fits, sure + same, 0)))
        g = f.copy()
        g[4:14] = ((p[i, :2] + out[10][i].reshape(5, 2) * 0.1 * p[i, 2:]) * self.SIDE / k + (x0, y0)).reshape(
            -1
        )
        return float(sure[i]), g


class Reader:
    """One set of models. Only one thread at a time may use it."""

    def __init__(self):
        self.finder = cv2.FaceDetectorYN.create(
            os.path.join(MODELS, "yunet.onnx"), "", (320, 320), 0.6, 0.3, 50
        )
        self.again = SecondLook()
        self.sface = cv2.FaceRecognizerSF.create(os.path.join(MODELS, "sface.onnx"), "")
        self.edge = cv2.dnn.readNetFromONNX(os.path.join(MODELS, "edgeface_base.onnx"))

    def find(self, img, sizes=SIZES):
        """Every face once: [(the face, the same with the other finder's points)]."""
        H, W = img.shape[:2]
        found = []
        for w in sizes:
            small = cv2.resize(
                img, (w, w * H // W), interpolation=cv2.INTER_AREA if w <= W else cv2.INTER_CUBIC
            )
            self.finder.setInputSize((small.shape[1], small.shape[0]))
            _, faces = self.finder.detect(small)
            for f in [] if faces is None else faces:
                f = f.copy()
                f[:14] *= W / w
                if f[2] < W * SMALLEST:
                    continue
                same = next((i for i, g in enumerate(found) if overlap(g, f) > 0.5), None)
                if same is None:
                    found.append(f)
                elif f[14] > found[same][14]:
                    found[same] = f
        looked = [(f, *self.again(img, f)) for f in found]
        return [(f, g) for f, sure, g in looked if sure >= IS_A_FACE]

    def numbers(self, img, face):
        """What this face looks like, for both models: the middle of two looks, one with each finder's points, the second mirrored. Two more
        (each mirrored and not) took twice as long and named the same 901 of 936 people. And how much SFace sees in it: before they are made
        equal, its numbers are bigger for a clear face."""
        looks = []
        for mirrored, f in enumerate(face):
            k = min(1, 260 / max(1, f[3]))  # a big face is made smaller first, or the cut skips over details
            if k < 1:
                x0, y0 = max(0, int(f[0] - f[2])), max(0, int(f[1] - f[3]))
                part = img[y0 : int(f[1] + 2 * f[3]), x0 : int(f[0] + 2 * f[2])]
                g = f.copy()
                g[[0, 4, 6, 8, 10, 12]] -= x0
                g[[1, 5, 7, 9, 11, 13]] -= y0
                g[:14] *= k
                crop = self.sface.alignCrop(
                    cv2.resize(part, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), g
                )
            else:
                crop = self.sface.alignCrop(img, f)
            looks.append(cv2.flip(crop, 1) if mirrored else crop)
        self.edge.setInput(
            np.stack(
                [((c[:, :, ::-1].astype(np.float32) / 255 - 0.5) / 0.5).transpose(2, 0, 1) for c in looks]
            )
        )
        seen = np.stack([self.sface.feature(c).flatten() for c in looks])
        return (
            unit(unit(self.edge.forward().reshape(len(looks), -1)).sum(0)),
            unit(unit(seen).sum(0)),
            float(np.linalg.norm(seen, axis=1).mean()),
        )

    def everybody(self, img):
        return [(f[0], self.numbers(img, f)) for f in self.find(img)]

    def photo(self, img):
        """The numbers of the person in a cast photo: the biggest face that surely is one. Or None."""
        faces = self.find(img, PORTRAIT)
        if not faces:
            return None
        # a dress can look like a big face, a little
        clear = [f for f in faces if f[0][14] >= 0.9] or [max(faces, key=lambda f: f[0][14])]
        return self.numbers(img, max(clear, key=lambda f: f[0][2] * f[0][3]))


def alike(faces, people):
    """How much each face looks like the most alike picture of each person, for both models: two tables, faces x people. Two strangers get about 0."""
    edge, sface = (
        np.stack(
            [
                (np.stack([v[i] for _, v in faces]) @ np.stack([p[i] for p in pictures]).T).max(1)
                for pictures in people
            ],
            1,
        )
        for i in (0, 1)
    )
    return edge, (sface - 0.11) / 0.89


def likely(faces, cast, said=None, width=1280, scenes=None):
    """([names], how likely each face is each of them), see name()."""
    names = [n for n, photos in cast.items() if photos]
    if not names or not faces:
        return [], None
    person, nobody = CLUES["subtitles" if said else "none"]
    told = [(said or {}).get(n) for n in names]
    count = np.array([t or 0 for t in told]) + 0.5
    scenes = scenes or {}
    edge, sface = alike(faces, [cast[n] + scenes.get(n, []) for n in names])
    score = (
        person[0] * edge
        + person[1] * sface
        + person[2] * np.log(count / count.sum()) / 3
        + person[3] * np.array([t == 0 for t in told])
        + person[4] * np.log1p([len(scenes.get(n, [])) for n in names])
    )
    nobody = np.array(
        [np.dot(nobody, (1, aside(f), f[2] * 1280 / width < 70, v[2], f[14])) for f, v in faces]
    )
    top = np.maximum(score.max(1), nobody)
    chances = np.exp(score - top[:, None])
    chances /= chances.sum(1, keepdims=True) + np.exp(nobody - top)[:, None]
    return names, chances


def name(faces, cast, said=None, width=1280, scenes=None, doubts=None, wrong=()):
    """faces: [(face, numbers)], cast: {name: [numbers, one for each photo]}, said: {name: how often the character is mentioned, None
    if that says nothing}, or None without subtitles, scenes: {name: [numbers of their face in pictures from the title itself]}. Nobody can be in the picture twice, so the clearest face goes first.
    doubts: a list that gets (box, [(name, chance)]) of whoever has no sure name but looks a bit like somebody: up to three who aren't in the picture already.
    wrong: [(name, numbers)] of faces that surely aren't this person, because somebody said so. Without numbers: nobody in this picture is.
    """
    names, chances = likely(faces, cast, said, width, scenes)
    out, taken, sure = [], set(), {}
    if not names:
        return out
    for n, seen in wrong:
        if n in names:
            chances[
                [i for i, (_, v) in enumerate(faces) if seen is None or same_face([v], [seen])],
                names.index(n),
            ] = 0
    for i in np.argsort(-chances.max(1)):
        best = int(np.argmax(chances[i]))
        chance = float(chances[i, best])
        # a second face like somebody already named is a mirror or a double
        if best in taken or chance < MAYBE:
            continue
        taken.add(best)
        if chance >= SURE:
            sure[int(i)] = best
        out.append(
            dict(
                name=names[best],
                chance=round(chance, 2),
                sure=chance >= SURE,
                size=int(faces[i][0][2]),
                box=[float(v) for v in faces[i][0][:4]],
            )
        )
    most = max(f[2] for f, _ in faces)
    for i, (f, _) in enumerate(faces) if doubts is not None else ():
        best = [int(k) for k in np.argsort(-chances[i]) if k not in sure.values() and chances[i, k] >= 0.05][
            :3
        ]
        if i not in sure and best and chances[i, best[0]] >= ASK and f[2] >= most / 2:
            doubts.append(
                ([float(v) for v in f[:4]], [(names[k], round(float(chances[i, k]), 2)) for k in best])
            )
    return sorted(out, key=lambda p: (not p["sure"], -p["size"]))


def certain(faces, cast, said, width):
    """[(name, numbers)]: who in a picture from the title itself is surely somebody of the cast, by their photos alone, and clear enough to learn from. A blurry
    face looks like every other blurry one, so with a lower limit a single still made strangers look like that person.
    """
    named = {tuple(p["box"]): p["name"] for p in name(faces, cast, said, width) if p["sure"]}
    return [
        (named[box], v)
        for f, v in faces
        if (box := tuple(float(x) for x in f[:4])) in named and v[2] >= CLEAR
    ]


def same_picture(numbers, others):
    """The same picture comes in several colors."""
    return any(float(numbers[0] @ o[0]) > 0.9 for o in others)


def same_face(photos, others):
    """Whether two people are one, by their photos."""
    return (
        max(float(a[0] @ b[0]) for a in photos for b in others) >= 0.5
        and max(float(a[1] @ b[1]) for a in photos for b in others) >= 0.45
    )
