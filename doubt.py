"""Faces X-Ray isn't sure about: a small cut-out for the app, and the same one faded with a "?" on top, so any app can show it like an ordinary photo. They are only in
memory, for ten minutes, at an address nobody can guess."""

import collections, functools, secrets, threading, time
import cv2, numpy as np

SIZE, KEEP, MOST = 400, 600, 600  # pixels, seconds, and so many of them at the same time


def cut_out(img, box):
    """One face from a picture, a little bigger than its box and light enough to see somebody in a dark scene."""
    x, y, w, h = (float(v) for v in box[:4])
    H, W = img.shape[:2]
    side = max(8, int(min(max(w, h) * 1.5, H, W)))
    left, top = int(min(max(x + w / 2 - side / 2, 0), W - side)), int(
        min(max(y + h / 2 - side * 0.52, 0), H - side)
    )
    part = img[top : top + side, left : left + side]
    light = max(1, np.percentile(part.max(2), 97))
    lift = min(2.6, max(1, 225 / light))
    # or the blocks of a dark JPEG would show
    if lift > 1.3:
        part = cv2.bilateralFilter(part, 5, 9 + 5 * lift, 3)
    part = cv2.resize(part, (SIZE, SIZE), interpolation=cv2.INTER_AREA if side > SIZE else cv2.INTER_CUBIC)
    return np.clip(255 * np.clip(part / 255 * lift, 0, 1) ** (0.8 if light < 150 else 1), 0, 255).astype(
        np.uint8
    )


@functools.lru_cache(1)
def question_mark():
    """A "?" with round ends, white on black, drawn four times as big so its edges are smooth."""
    n = 4 * SIZE
    m = np.zeros((n, n), np.uint8)
    c, r, t, top = n // 2, int(n * 0.135), int(n * 0.06), int(n * 0.37)
    bow = cv2.ellipse2Poly((c, top), (r, r), 0, 180, 390, 3)
    a, b, d, e = np.float64(
        [bow[-1], (c + r * 0.38, top + r * 0.95), (c, top + r * 1.45), (c, top + r * 1.85)]
    )
    q = np.linspace(0, 1, 30)[:, None]
    stem = (1 - q) ** 3 * a + 3 * (1 - q) ** 2 * q * b + 3 * (1 - q) * q**2 * d + q**3 * e
    cv2.polylines(m, [np.vstack([bow, stem.astype(int)]).reshape(-1, 1, 2)], False, 255, t, cv2.LINE_AA)
    for x, y, wide in ((*bow[0], t / 2), (*e, t / 2), (c, top + r * 2.95, t * 0.62)):
        cv2.circle(m, (int(x), int(y)), int(wide), 255, -1, cv2.LINE_AA)
    return cv2.resize(m, (SIZE, SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)[..., None]


def faded(part):
    """The cut-out with nearly no color, darker, and a "?" on top."""
    mark = question_mark()
    shade = cv2.GaussianBlur(mark, (0, 0), 9)[..., None] / 255
    grey = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)[..., None]
    return np.clip(
        ((0.45 * part + 0.55 * grey) * 0.55 + np.float32([10, 9, 8])) * (1 - 0.6 * shade) * (1 - mark / 255)
        + mark,
        0,
        255,
    ).astype(np.uint8)


class Album:
    def __init__(self):
        self.lock, self.kept = threading.Lock(), collections.OrderedDict()

    def add(self, img):
        """Where an app gets this picture, from the address of the server on."""
        token = secrets.token_hex(16)
        raw = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
        now = time.time()
        with self.lock:
            self.kept[token] = now, raw
            while len(self.kept) > MOST or next(iter(self.kept.values()))[0] < now - KEEP:
                self.kept.popitem(last=False)
        return "/look?face=" + token

    def get(self, token):
        with self.lock:
            since, raw = self.kept.get(token, (0, None))
        return raw if since > time.time() - KEEP else None
