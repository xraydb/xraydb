"""Fetches the four models if they aren't there yet, and checks every one. Runs while the image is built.

get_models.py anime: also what ANIME=1 needs, into models/anime: a face finder and a model that compares drawn faces (deepghs), and a name tagger (VBLIS). The
two big ones are made smaller here, from 500 MB to 135: they look at smaller pictures, and their matrices are kept in 8-bit numbers. That gives as many right names
as the big ones on 168 paused pictures. Only this step takes the onnx package (requirements-build.txt); the server never needs it.
"""

import hashlib, json, os, sys, urllib.request

HF = "https://huggingface.co/"
FILES = {
    "yunet": (
        HF + "opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "sface": (
        HF + "opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
    "edgeface_base": (
        HF + "yakhyo/uniface-weights/resolve/main/edgeface_base.onnx",
        "b56942f072c67385f44734b9458b0ccc4a2226888a113f77e0c802ad0c77b4c3",
    ),
    "retinaface_mnet_v2": (
        HF + "yakhyo/uniface-weights/resolve/main/retinaface_mnet_v2.onnx",
        "3ca44c045651cabeed1193a1fae8946ad1f3a55da8fa74b341feab5a8319f757",
    ),
}
# Apache-2.0; these three as they were on 30 December 2026
VBLIS = HF + "opoeci6/vblis-anime-characters/resolve/b25c012b9952506196783b43d3f7ed1cf7f3c6a2/"
DEEP = HF + "deepghs/"
# name in models/anime: where the original is, and its checksum; all as they were on 30 December 2026
ANIME = {
    # MIT
    "faces.onnx": (
        DEEP
        + "anime_face_detection/resolve/784dc4c0bb692351ddcdbe6131a050b17d3025d5/face_detect_v1.4_n/model.onnx",
        "fd860b650a4377046842c3cd80d01b0b408bdfbdb4acee5759630f82c6ef04a9",
    ),
    # OpenRAIL
    "ccip.onnx": (
        DEEP
        + "ccip_onnx/resolve/eb2acdd29af1703388d3d0c04221add322bc9110/ccip-caformer-24-randaug-pruned/model_feat.onnx",
        "4ea118d16496274f4f6e08d3afc768cc592389e8f7f32f8732ce2215c228ac5f",
    ),
    "tagger.onnx": (VBLIS + "vit.onnx", "2cd4defe28b208fe3d1bf007922817ca5a1a7f4af8bd20991875061c75f4ee1d"),
    "tagger-head.npy": (
        VBLIS + "head.npz",
        "eb9d4b826ac4903033374e6137dec8fb67fba36149a0b93d1d6abe7d7ebd5bf1",
    ),
    "tagger-names.json": (
        VBLIS + "characters.json",
        "5baccac20e5b7979e8ecfc15d6a98cb59523951cc9dd3d2f8f8f2724f33eb3c5",
    ),
}
# what is made here can differ by a few bytes with another version of onnx
SIZES = {
    "faces.onnx": 12_102_558,
    "ccip.onnx": 45_931_533,
    "tagger.onnx": 89_615_604,
    "tagger-head.npy": 37_718_040,
    "tagger-names.json": 3_902_677,
}
# these come with the code
OURS = {
    "strangers.npy": "c943c69e0168ea15864508eceea6f33c12b49af673b81f1b88ae0890d3517efd",
    "strangers-seen.npy": "069cd1bd952dc74a95f6a8768c27603422805969451f490d79c6600b37e8990a",
}
# what the tagger saw in each square of a picture, before it makes one description of all of them
SQUARES = b"/core_model/norm/LayerNormalization_output_0"
# these few bytes at the end of its file make it tell that, too: model.graph.output.name
MORE = (
    bytes([7 << 3 | 2, len(SQUARES) + 4, 12 << 3 | 2, len(SQUARES) + 2, 1 << 3 | 2, len(SQUARES)]) + SQUARES
)
folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")


def fetched(address):
    with urllib.request.urlopen(
        urllib.request.Request(address, headers={"User-Agent": "xray-server"}), timeout=600
    ) as r:
        return r.read()


def sum_of(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def there(path, name, address, want):
    """The file, fetched if it isn't there or isn't the right one, and checked before it gets its name."""
    if os.path.exists(path) and sum_of(path) == want:
        return
    print("fetching", name, flush=True)
    raw = fetched(address)
    if hashlib.sha256(raw).hexdigest() != want:
        raise SystemExit(f"{name}: this is not the right file")
    kept(path, raw)


def kept(path, raw):
    with open(path + ".part", "wb") as f:
        f.write(raw)
    os.replace(path + ".part", path)  # so a file that was cut short never has the name


def model(raw):
    try:
        import onnx
    except ImportError:
        raise SystemExit(
            "the models for anime are made smaller here, and that takes the onnx package: pip install onnx"
        ) from None
    return onnx.load_from_string(raw)


def single(m):
    """A model in half precision, which a plain processor cannot run, as one in single precision: its weights, its declared types and its casts."""
    import numpy as np, onnx
    from onnx import numpy_helper, TensorProto as TP

    def tensor(t):
        if t.data_type == TP.FLOAT16:
            t.CopyFrom(numpy_helper.from_array(numpy_helper.to_array(t).astype(np.float32), t.name))

    def graph(g):
        for t in g.initializer:
            tensor(t)
        for v in list(g.input) + list(g.output) + list(g.value_info):
            if v.type.tensor_type.elem_type == TP.FLOAT16:
                v.type.tensor_type.elem_type = TP.FLOAT
        for n in g.node:
            for a in n.attribute:
                if a.type == onnx.AttributeProto.TENSOR:
                    tensor(a.t)
                elif a.type == onnx.AttributeProto.TENSORS:
                    [tensor(t) for t in a.tensors]
                elif a.type == onnx.AttributeProto.GRAPH:
                    graph(a.g)
                elif a.name in ("to", "dtype") and a.type == onnx.AttributeProto.INT and a.i == TP.FLOAT16:
                    a.i = TP.FLOAT

    graph(m.graph)
    return m


def places(grid, n):
    """What a model knows about each square of its picture, for a picture of n x n squares."""
    import cv2, numpy as np

    return np.stack(
        [
            cv2.resize(grid[:, :, c], (n, n), interpolation=cv2.INTER_AREA if n < 14 else cv2.INTER_CUBIC)
            for c in range(grid.shape[2])
        ],
        -1,
    ).reshape(n * n, -1)


def for_320(m):
    """The tagger for pictures of 320 x 320 instead of 448 x 448: 400 squares instead of 784."""
    import numpy as np
    from onnx import numpy_helper

    t = next(t for t in m.graph.initializer if t.name == "core_model.pos_embed")
    grid = numpy_helper.to_array(t).reshape(28, 28, -1).astype(np.float32)
    t.CopyFrom(numpy_helper.from_array(places(grid, 20)[None], t.name))
    for d in m.graph.input[0].type.tensor_type.shape.dim[1:3]:
        d.dim_value = 320
    del m.graph.value_info[:]
    return m


def for_192(m):
    """CCIP for faces of 192 x 192 instead of 384 x 384. Its layers don't mind, only a few numbers in the file say how many squares there are."""
    import numpy as np
    from onnx import numpy_helper

    half = {576: 144, 24: 12, 144: 36, 12: 6}
    changed = 0
    for t in m.graph.initializer:
        v = numpy_helper.to_array(t)
        if v.dtype == np.int64 and v.ndim == 1 and len(v) > 3:
            v = np.array(
                [half.get(int(x), int(x)) if 0 < n < 3 else int(x) for n, x in enumerate(v)], np.int64
            )
        # one for the whole face, and one for each square
        elif 145 in v.shape:
            v = np.concatenate([v[:1], places(v[1:, 0].reshape(12, 12, -1), 6)[:, None]])
        else:
            continue
        t.CopyFrom(numpy_helper.from_array(v, t.name))
        changed += 1
    if changed != 5:
        raise SystemExit("CCIP isn't built as expected")
    for d in m.graph.input[0].type.tensor_type.shape.dim[2:]:
        d.dim_value = 192
    del m.graph.value_info[:]
    return m


def small(m):
    """The same model with its matrices in 8-bit numbers, each column with a scale of its own: a quarter of the size. What goes in is turned into such numbers while it runs."""
    import numpy as np
    from onnx import helper, numpy_helper, TensorProto as TP

    have = {t.name: t for t in m.graph.initializer}
    used, nodes, seen = {}, [], set()
    for n in m.graph.node:
        for x in n.input:
            used[x] = used.get(x, 0) + 1
    for n in m.graph.node:
        t = have.get(n.input[1]) if n.op_type == "MatMul" else None
        if t is None or len(t.dims) != 2 or used[t.name] > 1:
            nodes.append(n)
            continue
        w = numpy_helper.to_array(t).astype(np.float32)
        low, high = np.minimum(w.min(0), 0), np.maximum(w.max(0), 0)
        scale = np.where(high > low, (high - low) / 255, 1).astype(np.float32)
        zero = np.clip(np.round(-low / scale), 0, 255)
        x, y, name = n.input[0], n.output[0], t.name
        new = {
            "_n": np.clip(np.round(w / scale) + zero, 0, 255).astype(np.uint8),
            "_scale": scale,
            "_zero": zero.astype(np.uint8),
        }
        m.graph.initializer.remove(t)
        m.graph.initializer.extend(numpy_helper.from_array(v, name + end) for end, v in new.items())
        if x not in seen:
            seen.add(x)
            nodes.append(
                helper.make_node(
                    "DynamicQuantizeLinear", [x], [x + "_n", x + "_scale", x + "_zero"], x + "_small"
                )
            )
        nodes += [
            helper.make_node(
                "MatMulInteger",
                [x + "_n", name + "_n", x + "_zero", name + "_zero"],
                [y + "_whole"],
                y + "_multiply",
            ),
            helper.make_node("Cast", [y + "_whole"], [y + "_real"], y + "_cast", to=TP.FLOAT),
            helper.make_node("Mul", [x + "_scale", name + "_scale"], [y + "_scale"], y + "_scales"),
            helper.make_node("Mul", [y + "_real", y + "_scale"], [y], y + "_back"),
        ]
    del m.graph.node[:]
    m.graph.node.extend(nodes)
    return m


def head(raw, names):
    """The tagger's last layer as one array: a row for each character, and what is added in the last column. Its rows have to belong to the list of names."""
    import io, numpy as np

    h = np.load(io.BytesIO(raw))
    names = json.loads(names)["characters"]
    if len(names) != len(h["weight"]) or any(
        str(c["id"]).split(":")[-1] != str(int(i)) for c, i in zip(names, h["tag_ids"])
    ):
        raise SystemExit("the tagger's names and rows don't belong together")
    out = io.BytesIO()
    np.save(out, np.concatenate([h["weight"], h["bias"].astype(np.float16)[:, None]], 1))
    return out.getvalue()


MADE = {
    "ccip.onnx": lambda raw: small(for_192(model(raw))).SerializeToString(),
    "tagger.onnx": lambda raw: small(for_320(single(model(raw)))).SerializeToString() + MORE,
}

for name, (address, want) in FILES.items():
    there(os.path.join(folder, name + ".onnx"), name, address, want)
print("all four models are right")
if "anime" in sys.argv[1:]:
    os.makedirs(os.path.join(folder, "anime"), exist_ok=True)
    at = lambda name: os.path.join(folder, "anime", name)
    for name, want in OURS.items():
        if not os.path.exists(at(name)) or sum_of(at(name)) != want:
            raise SystemExit(f"models/anime/{name} is missing or not the right file: it comes with the code")
    fits = lambda name: os.path.exists(at(name)) and abs(os.path.getsize(at(name)) - SIZES[name]) < 1_000_000
    for name in ("tagger-names.json", *ANIME):
        if not fits(name):  # or it is one of an older version
            print("fetching", name, flush=True)
            address, want = ANIME[name]
            raw = fetched(address)
            if hashlib.sha256(raw).hexdigest() != want:
                raise SystemExit(f"{name}: this is not the right file")
            if name in MADE:
                raw = MADE[name](raw)
            elif name == "tagger-head.npy":
                with open(at("tagger-names.json"), "rb") as f:
                    raw = head(raw, f.read())
            kept(at(name), raw)
        if not fits(name):
            raise SystemExit(f"{name}: this is not the right file")
    with open(at("tagger.onnx"), "rb") as f:
        raw = f.read()
    # it was made for a version before 1.5
    if not raw.endswith(MORE):
        kept(at("tagger.onnx"), raw + MORE)
        print("the tagger also tells what it saw in each square now")
    print("the models for anime are right")
