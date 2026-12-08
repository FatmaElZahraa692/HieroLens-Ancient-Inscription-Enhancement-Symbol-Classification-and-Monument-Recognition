"""
HieroLens - Taqwa's part (classical CV only, no training).

Builds on hierolens_fatma.py (import it as F). Nothing here writes files or opens
windows unless you call a save_* / run_* function.

Sections:
  1. Shape representation   chain_code, fourier_descriptors, centroid_signature, hough_features
  2. Pattern recognition    build_library, match_descriptor, decide (min-distance fusion), recognize_any
  3. 3D modeling            sfs_height, relief_depth, solid_mesh, save_stl
  4. Evaluation             evaluate_method, run_recognition_eval, reconstruction_error

Debug from terminal:
    python -m taqwa.hierolens_taqwa eval   (run from the backend/ folder)  [--dataset Dataset/train] [--n 300] [--out out/eval]
    python -m taqwa.hierolens_taqwa relief path/to/image.png [--mode sfs|tophat|blend]
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from fatima import hierolens_fatma as F

# ------------------------------------------------------------------ 1. Shape representation
# Freeman 8-direction chain code, image coordinates (x right, y down): 0=E, 2=N, 4=W, 6=S
_FREEMAN = {(1, 0): 0, (1, -1): 1, (0, -1): 2, (-1, -1): 3,
            (-1, 0): 4, (-1, 1): 5, (0, 1): 6, (1, 1): 7}


def chain_code(contour):
    """Freeman chain code of a CHAIN_APPROX_NONE contour -> int array of 0..7."""
    pts = contour.reshape(-1, 2)
    codes = []
    for a, b in zip(pts, np.roll(pts, -1, axis=0)):
        d = (int(np.sign(b[0] - a[0])), int(np.sign(b[1] - a[1])))
        if d != (0, 0):
            codes.append(_FREEMAN[d])
    return np.array(codes, dtype=int)


def chain_features(contour):
    """16-D vector: histogram of codes (8) + histogram of first differences mod 8 (8).
    The first difference makes the code independent of the starting rotation."""
    c = chain_code(contour)
    if len(c) < 3:
        return np.zeros(16)
    diff = (np.roll(c, -1) - c) % 8
    h1 = np.bincount(c, minlength=8) / len(c)
    h2 = np.bincount(diff, minlength=8) / len(diff)
    return np.concatenate([h1, h2])


def resample_contour(contour, n):
    """n points equally spaced along the contour (closed)."""
    pts = contour.reshape(-1, 2).astype(np.float64)
    pts = np.vstack([pts, pts[:1]])
    seg = np.hypot(*np.diff(pts, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.linspace(0, s[-1], n, endpoint=False)
    return np.column_stack([np.interp(t, s, pts[:, 0]), np.interp(t, s, pts[:, 1])])


def fourier_descriptors(contour, n=64, k=15):
    """Fourier descriptors invariant to position (drop the DC term), rotation and start
    point (magnitudes only) and scale (divide by the first harmonics)."""
    p = resample_contour(contour, n)
    z = p[:, 0] + 1j * p[:, 1]
    mag = np.abs(np.fft.fft(z - z.mean()))
    scale = max(mag[1], mag[-1], 1e-9)
    return np.concatenate([mag[1:k + 1], mag[-k:]]) / scale


def centroid_signature(contour, n=128):
    """Distance from the centroid to the boundary, as a 1-D signal scaled to max 1."""
    p = resample_contour(contour, n)
    r = np.hypot(*(p - p.mean(axis=0)).T)
    return r / max(r.max(), 1e-9)


def signature_distance(a, b):
    """Euclidean distance minimized over circular shifts (start-point invariant), via FFT."""
    corr = np.fft.irfft(np.fft.rfft(a) * np.conj(np.fft.rfft(b)), n=len(a))
    d2 = (a @ a) + (b @ b) - 2.0 * corr.max()
    return float(np.sqrt(max(d2, 0.0) / len(a)))


def hough_features(mask):
    """Basic geometric components: line orientation histogram (4 bins, length-weighted),
    number of line segments and presence of a circle, via the Hough transform."""
    m = (mask > 0).astype(np.uint8) * 255
    edges = cv2.Canny(m, 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=8, minLineLength=10, maxLineGap=2)
    hist, n = np.zeros(4), 0
    if lines is not None:
        for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
            ang = np.degrees(np.arctan2(y2 - y1, x2 - x1)) % 180
            hist[int(((ang + 22.5) % 180) // 45)] += np.hypot(x2 - x1, y2 - y1)
            n += 1
    hist = hist / hist.sum() if hist.sum() > 0 else hist
    circ = cv2.HoughCircles(cv2.GaussianBlur(m, (5, 5), 0), cv2.HOUGH_GRADIENT, dp=1, minDist=8,
                            param1=100, param2=9, minRadius=5, maxRadius=28)
    return np.concatenate([hist, [min(n, 8) / 8.0, 1.0 if circ is not None else 0.0]])


def describe(mask):
    """All of Taqwa's descriptors for one normalized symbol mask (None if no contour)."""
    c = F.largest_contour(mask)
    if c is None or len(c) < 8:
        return None
    return {"fourier": fourier_descriptors(c), "signature": centroid_signature(c),
            "chain": chain_features(c), "hough": hough_features(mask)}


# ------------------------------------------------------------------ 2. Pattern recognition
def build_library(templates):
    """Pre-compute descriptors of every template: label -> [descriptor dict]. Call once."""
    return {lab: [d for d in (describe(m) for m in tl) if d is not None]
            for lab, tl in templates.items()}


_DIST = {
    "fourier": lambda a, b: float(np.linalg.norm(a - b)),
    "signature": signature_distance,
    "chain": lambda a, b: float(np.abs(a - b).sum()),
    "hough": lambda a, b: float(np.abs(a - b).sum()),
}
DESCRIPTOR_METHODS = tuple(_DIST)
ALL_METHODS = ("fused", "template", "contour", "hu") + DESCRIPTOR_METHODS


def descriptor_class_distances(mask, lib, method):
    """label -> smallest distance between the query and that class's templates."""
    d = describe(mask)
    if d is None:
        return {}
    fn = _DIST[method]
    return {lab: min(fn(d[method], t[method]) for t in tl) for lab, tl in lib.items() if tl}


def match_descriptor(mask, lib, method="fourier"):
    """Minimum-distance decision rule on one descriptor. Returns (label, distance)."""
    dist = descriptor_class_distances(mask, lib, method)
    if not dist:
        return (None, float("inf"))
    lab = min(dist, key=dist.get)
    return lab, dist[lab]


def _fatma_class_distances(mask, templates, method):
    """Per-class distances for Fatma's methods (all converted to 'lower is better')."""
    fn, out = F.METHODS[method], {}
    for lab, tl in templates.items():
        _, s = fn(mask, {lab: tl})
        if s is None or not np.isfinite(s):
            continue
        out[lab] = (1.0 - s) if method == "template" else s
    return out


DEFAULT_WEIGHTS = {"template": 1.0, "contour": 0.5, "hu": 0.5,
                   "fourier": 1.0, "signature": 1.0, "chain": 0.5, "hough": 0.25}


def decide(mask, templates, lib, weights=None):
    """Decision rule: min-max normalize each method's per-class distances, take the weighted
    sum, and assign the class with the smallest fused distance.
    Returns (label, confidence 0..1, ranking [(label, fused_distance)...])."""
    weights = weights or DEFAULT_WEIGHTS
    fused, wsum = {}, 0.0
    for m, w in weights.items():
        dist = (descriptor_class_distances(mask, lib, m) if m in _DIST
                else _fatma_class_distances(mask, templates, m))
        if len(dist) < 2:
            continue
        lo, hi = min(dist.values()), max(dist.values())
        for lab, d in dist.items():
            fused[lab] = fused.get(lab, 0.0) + w * (d - lo) / (hi - lo + 1e-9)
        wsum += w
    if not fused:
        return None, 0.0, []
    rank = sorted(fused.items(), key=lambda kv: kv[1])
    return rank[0][0], float(1.0 - rank[0][1] / max(wsum, 1e-9)), rank


def recognize_any(mask, templates, lib, method="fused"):
    """One entry point for the GUI. Returns (label, similarity in 0..1).
    Distance methods are mapped with 1/(1+d); template uses NCC (clipped to 0..1)."""
    if method == "fused":
        lab, conf, _ = decide(mask, templates, lib)
        return lab, conf
    if method in _DIST:
        lab, d = match_descriptor(mask, lib, method)
        return lab, (1.0 / (1.0 + d) if np.isfinite(d) else 0.0)
    lab, s = F.recognize(mask, templates, method)
    if method == "template":
        return lab, float(np.clip(s, 0, 1))
    return lab, (1.0 / (1.0 + s) if np.isfinite(s) else 0.0)


def recognize_topk(mask, templates, lib, method="fused", k=3):
    """Like recognize_any but returns the k best classes: [(label, similarity 0..1), ...].
    Lets the GUI show alternatives instead of a single guess."""
    if method == "fused":
        _, _, rank = decide(mask, templates, lib)
        wsum = sum(DEFAULT_WEIGHTS.values())
        return [(lab, float(np.clip(1.0 - d / wsum, 0, 1))) for lab, d in rank[:k]]
    if method in _DIST:
        dist = descriptor_class_distances(mask, lib, method)
    else:
        dist = _fatma_class_distances(mask, templates, method)
    if method == "template":      # stored as 1 - NCC
        sims = {lab: float(np.clip(1.0 - d, 0, 1)) for lab, d in dist.items()}
    else:
        sims = {lab: 1.0 / (1.0 + d) for lab, d in dist.items()}
    return sorted(sims.items(), key=lambda kv: kv[1], reverse=True)[:k]


# ------------------------------------------------------------------ 3. 3D modeling
def sfs_height(gray, azimuth=225.0, elevation=45.0, eps=0.02, sigma=1.2):
    """Single-image Shape from Shading (Pentland's linear, Fourier-domain method).
    Assumes a Lambertian surface lit from ONE known direction. `azimuth` is where the light
    comes FROM in image coordinates (225 = top-left, 315 = top-right), `elevation` is its
    angle above the surface. Result: relative relief in [-1, 1], not metric depth."""
    I = cv2.GaussianBlur(gray.astype(np.float32) / 255.0, (0, 0), sigma)
    I -= I.mean()
    tau, sig = np.deg2rad(azimuth), np.deg2rad(90.0 - elevation)
    h, w = I.shape
    wx, wy = np.meshgrid(np.fft.fftfreq(w) * 2 * np.pi, np.fft.fftfreq(h) * 2 * np.pi)
    H = -1j * np.sin(sig) * (wx * np.cos(tau) + wy * np.sin(tau))
    reg = (eps * np.abs(H).max()) ** 2          # Tikhonov term: avoids blowing up near-zero frequencies
    Z = np.real(np.fft.ifft2(np.fft.fft2(I) * np.conj(H) / (np.abs(H) ** 2 + reg)))
    Z -= np.median(Z)
    return np.clip(Z / max(np.percentile(np.abs(Z), 99), 1e-9), -1, 1).astype(np.float32)


def relief_depth(gray, preprocessed=None, symbol_mask=None, mode="blend", azimuth=225.0, elevation=45.0):
    """Height map used for the mesh. mode: 'tophat' (Fatma's Top/Bottom-Hat on the preprocessed
    image), 'sfs' (Shape from Shading on the original brightness) or 'blend' (average).
    SFS deliberately uses the ORIGINAL gray: contrast enhancement distorts the shading it relies on
    (the synthetic test in reconstruction_error shows this). Symbol outlines are extruded on top
    when symbol_mask is given."""
    parts = []
    if mode in ("tophat", "blend"):
        parts.append(F.height_map(preprocessed if preprocessed is not None else F.preprocess(gray)))
    if mode in ("sfs", "blend"):
        parts.append(F.smooth_depth(sfs_height(gray, azimuth, elevation), 2.0))
    if not parts:
        raise ValueError("mode must be tophat, sfs or blend")
    return F.build_relief(sum(parts) / len(parts), symbol_mask)


def _grid_step(depth, step, max_dim):
    return step or max(1, int(np.ceil(max(depth.shape[:2]) / max_dim)))


def solid_mesh(depth, step=None, z_scale=10.0, max_dim=300, base=2.0):
    """Watertight mesh for 3D printing: the relief surface + side walls + flat bottom.
    Returns (verts Nx3 float32, faces Mx3 int32)."""
    step = _grid_step(depth, step, max_dim)
    verts, faces = F.depth_to_mesh(depth, step=step, z_scale=z_scale, max_dim=max_dim)
    h, w = depth[::step, ::step].shape
    idx = np.arange(h * w).reshape(h, w)
    loop = np.concatenate([idx[0, :-1], idx[:-1, -1], idx[-1, :0:-1], idx[::-1, 0][:-1]])
    zmin = float(verts[:, 2].min()) - base
    bottom = verts[loop].copy()
    bottom[:, 2] = zmin
    centre = np.array([[verts[:, 0].mean(), verts[:, 1].mean(), zmin]], dtype=np.float32)
    nb, nl = len(verts), len(loop)
    b_idx = nb + np.arange(nl)
    c_idx = nb + nl
    t_i, t_j = loop, np.roll(loop, -1)
    b_i, b_j = b_idx, np.roll(b_idx, -1)
    walls = np.concatenate([np.column_stack([t_i, t_j, b_j]), np.column_stack([t_i, b_j, b_i])])
    floor = np.column_stack([np.full(nl, c_idx), b_i, b_j])
    return (np.vstack([verts, bottom, centre]).astype(np.float32),
            np.concatenate([faces, walls, floor]).astype(np.int32))


def save_stl(verts, faces, path, name="HieroLens"):
    """Binary STL export (opens in any slicer / MeshLab / Blender)."""
    tri = verts[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    rec = np.zeros(len(faces), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["n"], rec["v"] = n, tri
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        f.write(name.encode().ljust(80, b" ")[:80])
        f.write(np.uint32(len(faces)).tobytes())
        f.write(rec.tobytes())


# ------------------------------------------------------------------ 4. Evaluation
def evaluate_method(templates, lib, tests, method, enhance_first=False):
    """-> (accuracy, y_true, y_pred, ms per symbol) for one recognition method."""
    y_true, y_pred = [], []
    t0 = time.perf_counter()
    for img, lab in tests:
        y_true.append(lab)
        y_pred.append(recognize_any(F.symbol_to_mask(img, enhance_first), templates, lib, method)[0])
    ms = (time.perf_counter() - t0) * 1000.0 / max(len(tests), 1)
    acc = float(np.mean([a == b for a, b in zip(y_true, y_pred)])) if tests else 0.0
    return acc, y_true, y_pred, ms


def save_confusion_png(labels, cm, title, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    n = len(labels)
    fig, ax = plt.subplots(figsize=(max(6, n * 0.28), max(5, n * 0.26)))
    ax.imshow(cm, cmap="Blues")
    ax.set_xticks(range(n), labels, rotation=90, fontsize=6)
    ax.set_yticks(range(n), labels, fontsize=6)
    ax.set_xlabel("predicted")
    ax.set_ylabel("true")
    ax.set_title(title)
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)


def run_recognition_eval(dataset="Dataset/train", n=300, out="out/eval", methods=ALL_METHODS):
    """Accuracy + confusion matrix + speed for every method, on raw vs enhanced symbols
    (this is the ablation study). Writes recognition.csv and confusion_<method>.png."""
    templates, tests = F.load_templates(dataset, per_class=3, top_classes=30)
    tests = tests[:n]
    lib = build_library(templates)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows = ["method,acc_raw,acc_enhanced,ms_per_symbol_raw"]
    for m in methods:
        a_raw, yt, yp, ms = evaluate_method(templates, lib, tests, m, False)
        a_enh = evaluate_method(templates, lib, tests, m, True)[0]
        labels, cm = F.confusion(yt, yp)
        save_confusion_png(labels, cm, f"{m} (raw)", out / f"confusion_{m}.png")
        rows.append(f"{m},{a_raw:.4f},{a_enh:.4f},{ms:.2f}")
        print(f"{m:10s} raw={a_raw:.3f} enhanced={a_enh:.3f} {ms:.1f} ms/symbol")
    (out / "recognition.csv").write_text("\n".join(rows), encoding="utf-8")
    return rows


def make_synthetic_relief(kind="bumps", size=192, seed=0):
    """Known ground-truth height maps for measuring 3D reconstruction error."""
    rng = np.random.default_rng(seed)
    Z = np.zeros((size, size), np.float32)
    if kind == "bumps":
        yy, xx = np.mgrid[0:size, 0:size]
        for _ in range(7):
            cx, cy, s = rng.uniform(0.15, 0.85, 2).tolist() + [rng.uniform(0.04, 0.10)]
            Z += rng.choice([-1, 1]) * np.exp(-(((xx / size - cx) ** 2 + (yy / size - cy) ** 2) / (2 * s * s)))
    elif kind == "cartouche":
        cv2.rectangle(Z, (size // 5, size // 3), (4 * size // 5, 2 * size // 3), 1.0, -1)
        cv2.rectangle(Z, (size // 4, 2 * size // 5), (3 * size // 4, 3 * size // 5), 0.3, -1)
    elif kind == "glyphs":
        cv2.circle(Z, (size // 3, size // 2), size // 8, 1.0, -1)
        cv2.line(Z, (size // 2, size // 5), (size // 2, 4 * size // 5), 1.0, size // 14)
        cv2.ellipse(Z, (2 * size // 3, size // 2), (size // 7, size // 4), 20, 0, 360, 0.7, -1)
    else:
        raise ValueError("kind must be bumps, cartouche or glyphs")
    Z = cv2.GaussianBlur(Z, (0, 0), 3.0)
    return Z - Z.mean()


def render_lambertian(Z, azimuth=225.0, elevation=45.0, slope=1.2):
    """Render a height map with a known light (ground-truth lighting for the SFS test)."""
    Zs = Z / max(np.abs(Z).max(), 1e-9) * slope * 4.0
    q, p = np.gradient(Zs)
    tau, sig = np.deg2rad(azimuth), np.deg2rad(90.0 - elevation)
    L = np.array([np.cos(tau) * np.sin(sig), np.sin(tau) * np.sin(sig), np.cos(sig)])
    I = (-p * L[0] - q * L[1] + L[2]) / np.sqrt(1 + p * p + q * q)
    return np.clip(I * 200.0, 0, 255).astype(np.uint8)


def _std(a):
    return (a - a.mean()) / (a.std() + 1e-9)


def reconstruction_error(azimuth=225.0, elevation=45.0, degrade_it=True):
    """RMSE between reconstructed and ground-truth height (both standardized, since single-image
    methods only recover relative relief). Rows: (relief, method, raw_rmse, enhanced_rmse)."""
    rows, rng = [], np.random.default_rng(1)
    for kind in ("bumps", "cartouche", "glyphs"):
        Z = make_synthetic_relief(kind)
        img = render_lambertian(Z, azimuth, elevation)
        if degrade_it:
            img = F.degrade(img, rng, blur=1.0, contrast=0.6, noise=6)
        enh = F.enhance(F.preprocess(img))
        for name, fn in (("sfs", lambda g: sfs_height(g, azimuth, elevation)),
                         ("tophat", lambda g: F.height_map(g))):
            raw = float(np.sqrt(np.mean((_std(fn(img)) - _std(Z)) ** 2)))
            e = float(np.sqrt(np.mean((_std(fn(enh)) - _std(Z)) ** 2)))
            rows.append((kind, name, raw, e))
    return rows


# ------------------------------------------------------------------ CLI (debug only)
def _arg(flag, default):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    cmd = sys.argv[1]
    if cmd == "eval":
        out = _arg("--out", "out/eval")
        run_recognition_eval(_arg("--dataset", "Dataset/train"), int(_arg("--n", 300)), out)
        print("\n3D reconstruction error (standardized RMSE, lower is better):")
        for kind, m, raw, enh in reconstruction_error():
            print(f"  {kind:10s} {m:7s} raw={raw:.3f} enhanced={enh:.3f}")
    elif cmd == "relief":
        g = F.load_gray(sys.argv[2])
        res = F.analyze(g)
        depth = relief_depth(g, res["preprocessed"], res["symbol_mask"], _arg("--mode", "blend"))
        v, f = solid_mesh(depth)
        save_stl(v, f, "out/relief.stl")
        F.save_obj(*F.depth_to_mesh(depth), "out/relief.obj")
        print("saved out/relief.stl and out/relief.obj", len(v), "vertices")
