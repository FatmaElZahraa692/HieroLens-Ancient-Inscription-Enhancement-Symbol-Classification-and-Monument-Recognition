"""
HieroLens - web backend (Flask).

Run from the project root:   python backend/app.py
Then open:                   http://127.0.0.1:5000

Parts:
  fatima/ Fatima's pipeline - preprocessing, segmentation, shape features, template matching, relief
  taqwa/  Taqwa's pipeline  - descriptors, fused recognition, Shape-from-Shading, STL
The browser pages live in ../frontend/.
"""
import base64
import re
import threading
import uuid
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, abort, jsonify, render_template, request, send_file

from fatima import hierolens_fatma as F
from taqwa import hierolens_taqwa as T

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
OUT = ROOT / "outputs"
DATASET = ROOT / "Dataset"
TRAIN = DATASET / "train"
TEST = DATASET / "test"

MAX_SIDE = 1400        # larger uploads are shrunk so the pipeline stays fast
MAX_SYMBOLS = 60       # symbols recognized per request
PER_CLASS = 100        # reference images per symbol class (3 -> ~40% accuracy, 100 -> ~86% on Dataset/test)
TOP_CLASSES = 30       # most frequent symbol classes kept in the library

app = Flask(__name__, static_folder=str(FRONTEND / "static"), static_url_path="/static",
            template_folder=str(FRONTEND))
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024
app.config["TEMPLATES_AUTO_RELOAD"] = True

_cache = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- lazy-loaded resources
def library():
    """Reference library + descriptors. Built once (in the background at start-up)."""
    with _lock:
        if "lib" not in _cache:
            if not TRAIN.is_dir():
                raise FileNotFoundError("Dataset/train/ folder not found. Keep the Dataset folder next to backend/ and frontend/.")
            templates, _ = F.load_templates(TRAIN, per_class=PER_CLASS, top_classes=TOP_CLASSES)
            _cache["templates"], _cache["lib"] = templates, T.build_library(templates)
        return _cache["templates"], _cache["lib"]


# ---------------------------------------------------------------- helpers
def to_png_b64(img):
    ok, buf = cv2.imencode(".png", img)
    return "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode()


def decode_gray(data):
    gray = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        abort(400, "That file is not a readable image. Use PNG, JPG or WEBP.")
    return gray


def read_upload():
    f = request.files.get("image")
    if f is None:
        abort(400, "No image was sent. Choose a photo first.")
    gray = decode_gray(f.read())
    s = MAX_SIDE / max(gray.shape[:2])
    return cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else gray


def choice(name, allowed, default):
    v = request.form.get(name, default)
    if v not in allowed:
        abort(400, f"{name} must be one of {list(allowed)}")
    return v


def number(name, default, lo, hi):
    try:
        return float(np.clip(float(request.form.get(name, default)), lo, hi))
    except ValueError:
        abort(400, f"{name} must be a number")


@app.errorhandler(400)
def bad_request(e):
    return jsonify(ok=False, error=e.description), 400


@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error="Not found"), 404
    return e


@app.errorhandler(413)
def too_big(e):
    return jsonify(ok=False, error="The upload is too large (limit 40 MB)."), 413


@app.errorhandler(FileNotFoundError)
def missing(e):
    return jsonify(ok=False, error=str(e)), 503


@app.errorhandler(Exception)
def crash(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    app.logger.exception("Unhandled error")
    return jsonify(ok=False, error=f"Something went wrong inside the analysis: {e}"), 500


# ---------------------------------------------------------------- pages
@app.get("/api/status")
def api_status():
    return jsonify(ok=True, library_ready="lib" in _cache)


@app.get("/")
def index():
    return render_template("index.html", methods=T.ALL_METHODS)


# ---------------------------------------------------------------- symbol analysis
@app.post("/api/analyze")
def api_analyze():
    gray = read_upload()
    method = choice("method", T.ALL_METHODS, "template")
    relief = choice("relief", ("blend", "sfs", "tophat"), "blend")
    kind = choice("input_type", ("auto", "single", "inscription"), "auto")
    az = number("azimuth", 225, 0, 360)
    el = number("elevation", 45, 15, 85)
    templates, lib = library()

    # single  = the whole picture is ONE symbol (like the cropped files in Dataset/)
    # inscription = a photo with many symbols, find them one by one
    small = max(gray.shape[:2]) < 200
    single = kind == "single" or (kind == "auto" and small)
    res = F.analyze(gray, single=single)
    fallback = False
    if not single and not res["symbols"]:      # nothing found: treat the picture as one symbol
        res, single, fallback = F.analyze(gray, single=True), True, True

    symbols = []
    for i, s in enumerate(res["symbols"][:MAX_SYMBOLS]):
        top = T.recognize_topk(s["mask"], templates, lib, method, k=3)
        label, sim = (top[0] if top else (None, 0.0))
        symbols.append({"index": i, "label": label, "similarity": round(sim, 3),
                        "candidates": [{"label": l, "similarity": round(v, 3)} for l, v in top],
                        "bbox": s["bbox"], "view": to_png_b64(s["shape_view"]),
                        "mask": to_png_b64(s["mask"])})

    depth = T.relief_depth(gray, res["preprocessed"], res["symbol_mask"], relief, az, el)
    job = uuid.uuid4().hex[:12]
    folder = OUT / job
    folder.mkdir(parents=True, exist_ok=True)
    verts, faces = F.depth_to_mesh(depth, max_dim=300)
    F.save_obj(verts, faces, folder / "relief.obj")
    vv, vf = T.solid_mesh(depth, max_dim=140)
    np.savez_compressed(folder / "view.npz", v=vv, f=vf)
    sv, sf = T.solid_mesh(depth, max_dim=300)
    T.save_stl(sv, sf, folder / "relief.stl")

    return jsonify(ok=True, job=job, symbol_count=len(res["symbols"]), method=method, relief=relief,
                   mode="single" if single else "inscription", fallback=fallback,
                   size=[int(gray.shape[1]), int(gray.shape[0])],
                   images={"original": to_png_b64(gray), "preprocessed": to_png_b64(res["preprocessed"]),
                           "enhanced": to_png_b64(res["enhanced"]),
                           "edges": {k: to_png_b64(v) for k, v in res["edges"].items()},
                           "annotated": to_png_b64(res["annotated"])},
                   symbols=symbols)


@app.get("/api/mesh/<job>")
def api_mesh(job):
    """Lightweight mesh (about 160 vertices wide) for the Three.js viewer; downloads are full resolution."""
    f = OUT / secure_job(job) / "view.npz"
    if not f.exists():
        abort(404)
    d = np.load(f)
    return jsonify(vertices=np.round(d["v"], 2).ravel().tolist(), faces=d["f"].ravel().tolist())


@app.get("/download/<job>/<fmt>")
def download(job, fmt):
    if fmt not in ("obj", "stl"):
        abort(404)
    f = OUT / secure_job(job) / f"relief.{fmt}"
    if not f.exists():
        abort(404)
    return send_file(f, as_attachment=True, download_name=f"hierolens_relief.{fmt}")


def secure_job(job):
    if not (job.isalnum() and len(job) <= 16):
        abort(404)
    return job


# ---------------------------------------------------------------- sample images (so you know what to upload)
@app.get("/api/samples")
def api_samples():
    """A handful of ready-made test photos from Dataset/test, with their true label."""
    if not TEST.is_dir():
        return jsonify(samples=[])
    templates, _ = library()
    by = {}
    for p in sorted(TEST.glob("*.png")):
        lab = F.label_from_name(p)
        if lab in templates:
            by.setdefault(lab, []).append(p.name)
    labels = sorted(by, key=lambda l: len(by[l]), reverse=True)[:12]
    return jsonify(samples=[{"file": n, "label": l} for l in labels for n in by[l][:2]])


@app.get("/samples/<name>")
def sample_file(name):
    f = TEST / Path(name).name
    if not f.is_file():
        abort(404)
    return send_file(f)


@app.get("/ref/<label>.png")
def reference_image(label):
    """One training image of a symbol class: shows what the matched class looks like."""
    if not re.fullmatch(r"[A-Za-z0-9]{1,8}", label):
        abort(404)
    folder = TRAIN / label
    files = sorted(folder.glob("*.png")) if folder.is_dir() else []
    if not files:
        abort(404)
    return send_file(files[len(files) // 2])


# ---------------------------------------------------------------- start
def warm_up():
    try:
        library()
        print("HieroLens: symbol library ready.")
    except Exception as e:  # reported again on the first request
        print("HieroLens: library not ready:", e)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    threading.Thread(target=warm_up, daemon=True).start()
    print("HieroLens is starting...  open  http://127.0.0.1:5000  in your browser")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
