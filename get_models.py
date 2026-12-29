"""Fetches the four models if they aren't there yet, and checks every one. Runs while the image is built."""

import hashlib, os, urllib.request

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
folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
for name, (address, want) in FILES.items():
    path = os.path.join(folder, name + ".onnx")
    if not os.path.exists(path):
        print("fetching", name, flush=True)
        with urllib.request.urlopen(
            urllib.request.Request(address, headers={"User-Agent": "xray-server"}), timeout=300
        ) as r:
            raw = r.read()
        with open(path, "wb") as f:
            f.write(raw)
    with open(path, "rb") as f:
        have = hashlib.sha256(f.read()).hexdigest()
    if have != want:
        raise SystemExit(f"{name}: this is not the right file")
print("all four models are right")
