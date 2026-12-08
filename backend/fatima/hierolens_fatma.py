"""
HieroLens - Fatma's part (classical CV only, no training).

The backend NEVER writes files or opens windows by itself. The GUI calls:

    res = analyze(gray)                       # whole pipeline, in memory
    label, score = recognize(mask, templates) # one symbol -> label
    save_obj(*res["mesh"], "relief.obj")      # Export button

Sections:
  1. Data            load_templates, load_gray
  2. Preprocessing   preprocess, binarize
  3. Core CV         enhance (Top-Hat / Bottom-Hat), edges (Canny / Sobel / Laplacian)
  4. Segmentation    segment_symbols, normalize_symbol
  5. Shape repr.     shape_features, shape_views
  6. Recognition     match_template, match_contour, match_hu
  7. 3D relief       height_map, extrude_symbol, build_relief, depth_to_mesh, save_obj
  8. Evaluation      degrade, evaluate, confusion, ablation
  9. GUI API         analyze, recognize

Debug from terminal:
    python hierolens_fatma.py path/to/image.png            (prints only)
    python hierolens_fatma.py path/to/image.png --save     (also writes out/)
    python hierolens_fatma.py path/to/image.png --plot3d   (matplotlib preview)

Requires: opencv-python, numpy, scikit-image   (matplotlib only for plot_3d)
Images are OpenCV arrays: grayscale = 2D uint8, colored overlays = BGR.
"""
import sys
from pathlib import Path

import cv2
import numpy as np
from skimage.morphology import skeletonize

SYMBOL_SIZE = 64


# ---------------------------------------------------------------- 1. Data
def load_gray(path):
    """Load an image as uint8 grayscale."""
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(path)
    return img


def label_from_name(path):
    """Dataset files look like 030000_S29.png -> label 'S29'."""
    return Path(path).stem.split("_")[-1]


def load_templates(folder, per_class=3, exclude=("UNKNOWN",), top_classes=30):
    """Build the reference library: label -> list of normalized masks.
    Returns (templates, test_items). Items not used as templates go to the
    test set as (gray_image, label). Only the `top_classes` most frequent
    classes are kept. Call ONCE at program start, not per image."""
    root = Path(folder)
    if not root.exists():
        raise FileNotFoundError(folder)
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg"))
    by_label = {}
    for p in files:
        if "_" not in p.stem:      # skip full-page pictures like egyptianTexts3.jpg
            continue
        lab = label_from_name(p)
        if lab not in exclude:
            by_label.setdefault(lab, []).append(p)
    keep = sorted(by_label, key=lambda l: len(by_label[l]), reverse=True)[:top_classes]
    templates, tests = {}, []
    for lab in keep:
        paths = by_label[lab]
        templates[lab] = [symbol_to_mask(load_gray(p)) for p in paths[:per_class]]
        tests += [(load_gray(p), lab) for p in paths[per_class:]]
    rng = np.random.default_rng(0)
    order = rng.permutation(len(tests))
    tests = [tests[i] for i in order]
    return templates, tests


# ---------------------------------------------------------- 2. Preprocessing
def preprocess(gray, clip=2.0, tiles=8, denoise=5):
    """Illumination normalization, edge-preserving denoising, then CLAHE.
    Denoising comes before CLAHE and Top/Bottom-Hat so grain is not amplified."""
    img = gray.astype(np.uint8, copy=False)
    h, w = img.shape[:2]

    # Flatten uneven lighting across stone surfaces while preserving local contrast
    sigma = max(15, min(h, w) // 16)
    bg = cv2.GaussianBlur(img, (0, 0), sigma)
    if bg.std() > 8.0 and min(h, w) >= 120:
        img = np.clip(cv2.divide(img, np.maximum(bg, 1), scale=128), 0, 255).astype(np.uint8)

    if denoise and denoise >= 3:
        if min(h, w) < 120:
            img = cv2.bilateralFilter(img, 3, 20, 20)
        else:
            k = int(denoise) | 1
            img = cv2.medianBlur(img, min(k, 3))
            img = cv2.bilateralFilter(img, k, 25, 25)

    eff_tiles = min(tiles, max(2, min(h, w) // 16))
    clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(eff_tiles, eff_tiles))
    return clahe.apply(img)


def binarize(gray, method="auto"):
    """Binarize with symbol white (255) on black (0).
    Otsu on clean/bimodal symbol crops, local thresholding on textured scenes."""
    img = gray.astype(np.uint8, copy=False)
    if img.size == 0 or img.max() == img.min():
        return np.zeros_like(img, dtype=np.uint8)

    h, w = img.shape[:2]
    blur = cv2.GaussianBlur(img, (3, 3), 0)
    _, otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if (otsu > 0).mean() > 0.5:
        otsu = cv2.bitwise_not(otsu)

    if method == "auto":
        bg = cv2.GaussianBlur(img, (0, 0), max(15, min(h, w) // 16))
        bg_ratio = float(bg.std()) / max(float(img.std()), 1e-6)
        otsu_fg = float((otsu > 0).mean())
        is_textured_scene = min(h, w) >= 200 and (bg_ratio > 0.45 or otsu_fg > 0.28)
        method = "adaptive" if is_textured_scene else "otsu"

    if method == "otsu":
        return otsu

    # Local adaptive thresholding for uneven/textured stone backgrounds
    win = min(31, max(11, (min(h, w) // 16) | 1))
    f = img.astype(np.float32)
    mu = cv2.GaussianBlur(f, (win, win), 0)
    sq = cv2.GaussianBlur(f * f, (win, win), 0)
    std = np.sqrt(np.maximum(sq - mu * mu, 0.0))
    thresh = mu - np.maximum(18.0, 0.85 * std)
    b = (f < thresh).astype(np.uint8) * 255
    if (b > 0).mean() > 0.5:
        b = cv2.bitwise_not(b)
    return b


# ------------------------------------------------------------- 3. Core CV
def tophat_blackhat(gray, k=15):
    k = max(3, int(k) | 1)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    top = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, ker)      # small bright details
    black = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, ker)  # small dark details
    return top, black


def enhance(gray, k=15, alpha=0.4):
    """Add weighted bright details, subtract dark ones -> stronger local contrast
    without clipping stone texture to pure black/white."""
    top, black = tophat_blackhat(gray, k)
    out = gray.astype(np.float32) + alpha * top.astype(np.float32) - alpha * black.astype(np.float32)
    return np.clip(out, 0, 255).astype(np.uint8)


def edges(gray):
    """Returns a dict with Canny, Sobel and Laplacian edge maps (uint8)."""
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    med = float(np.median(blur))
    if med < 15.0:
        otsu_hi, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        hi = int(max(45.0, otsu_hi))
        lo = int(max(15.0, 0.5 * hi))
    else:
        lo = int(max(15.0, 0.66 * med))
        hi = int(min(255.0, max(45.0, 1.33 * med)))
    canny = cv2.Canny(blur, lo, hi)

    gx = cv2.Sobel(blur, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(blur, cv2.CV_64F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    sobel = (cv2.normalize(mag, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
             if mag.max() > 0 else np.zeros_like(blur))
    lap = cv2.convertScaleAbs(cv2.Laplacian(blur, cv2.CV_64F, ksize=3))
    return {"canny": canny, "sobel": sobel, "laplacian": lap}


# ---------------------------------------------------------- 4. Segmentation
def segment_symbols(binary, min_area=60, gap=3, max_area=None):
    """Split an inscription into symbols. Returns list of (bbox, mask), left to right.
    Removes tiny speckles before dilation so noise does not merge into fake blobs."""
    h_img, w_img = binary.shape[:2]
    is_scene = max(h_img, w_img) >= 200
    eff_max_area = max_area if max_area is not None else (
        int(0.04 * h_img * w_img) if is_scene else h_img * w_img)

    opened = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    min_speck = max(4, min(18, min_area // 3))
    n0, l0, s0, _ = cv2.connectedComponentsWithStats(opened, connectivity=8)
    clean_bin = np.zeros_like(opened)
    for i in range(1, n0):
        if s0[i, cv2.CC_STAT_AREA] >= min_speck:
            clean_bin[l0 == i] = 255

    joined = cv2.dilate(clean_bin, np.ones((gap, gap), np.uint8)) if gap and gap > 1 else clean_bin

    n, labels, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    items = []
    for i in range(1, n):
        x, y, w, h, _ = stats[i]
        if w <= 0 or h <= 0:
            continue
        if is_scene:
            if w < 8 or h < 8 or w > 0.30 * w_img or h > 0.30 * h_img:
                continue
            if max(w / h, h / w) > 7.0:
                continue
        mask = ((labels[y:y + h, x:x + w] == i) & (clean_bin[y:y + h, x:x + w] > 0)).astype(np.uint8) * 255
        fg_area = int((mask > 0).sum())
        if fg_area < min_area or fg_area > eff_max_area:
            continue
        if is_scene and (fg_area / float(w * h)) < 0.12:
            continue
        items.append(((int(x), int(y), int(w), int(h)), mask))
    return sorted(items, key=lambda it: it[0][0])


def clean_mask(mask, min_frac=0.05):
    """Remove speckles: opening, then drop components much smaller than the biggest."""
    m = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 1:
        return m
    biggest = stats[1:, cv2.CC_STAT_AREA].max()
    if biggest <= 0:
        return np.zeros_like(m)
    out = np.zeros_like(m)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_frac * biggest:
            out[labels == i] = 255
    return out


def normalize_symbol(mask, size=SYMBOL_SIZE, margin=4):
    """Crop to the symbol, pad to a square, resize, and keep a background margin.
    The margin matters: a symbol that fills the whole box makes correlation undefined."""
    ys, xs = np.where(mask > 0)
    if len(xs) == 0:
        return np.zeros((size, size), np.uint8)
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = crop.shape
    s = max(h, w)
    pad = np.zeros((s, s), np.uint8)
    pad[(s - h) // 2:(s - h) // 2 + h, (s - w) // 2:(s - w) // 2 + w] = crop
    inner = max(4, size - 2 * margin)
    interp = cv2.INTER_AREA if s > inner else cv2.INTER_LINEAR
    pad = cv2.resize(pad, (inner, inner), interpolation=interp)
    out = np.zeros((size, size), np.uint8)
    out[margin:margin + inner, margin:margin + inner] = pad
    return (out > 127).astype(np.uint8) * 255


def symbol_to_mask(gray, enhance_first=False, k=15):
    """Single symbol image -> normalized binary mask. enhance_first applies
    preprocess + Top/Bottom-Hat (used for the ablation study).
    Otsu is forced so the template library stays stable."""
    if enhance_first:
        gray = enhance(preprocess(gray), k)
    return normalize_symbol(clean_mask(binarize(gray, method="otsu")))


# ------------------------------------------------------ 5. Shape representation
def largest_contour(mask):
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return max(cnts, key=cv2.contourArea) if cnts else None


def hu_log(mask):
    if (mask > 0).sum() == 0:
        return np.zeros(7, dtype=np.float64)
    hu = cv2.HuMoments(cv2.moments(mask, binaryImage=True)).flatten()
    return -np.sign(hu) * np.log10(np.abs(hu) + 1e-30)


def shape_features(mask):
    """Boundary, polygon, hull, skeleton and region descriptors of one symbol mask."""
    c = largest_contour(mask)
    if c is None:
        return None
    area = cv2.contourArea(c)
    peri = cv2.arcLength(c, True)
    approx = cv2.approxPolyDP(c, 0.02 * peri, True)
    hull = cv2.convexHull(c)
    hull_area = cv2.contourArea(hull)
    x, y, w, h = cv2.boundingRect(c)
    m = cv2.moments(mask, binaryImage=True)
    cov = np.array([[m["mu20"], m["mu11"]], [m["mu11"], m["mu02"]]]) / max(m["m00"], 1e-9)
    l2, l1 = np.linalg.eigvalsh(cov)
    skel = (skeletonize(mask > 0) * 255).astype(np.uint8)
    return {
        "contour": c, "polygon": approx, "hull": hull, "skeleton": skel,
        "area": area, "perimeter": peri,
        "compactness": 4 * np.pi * area / (peri ** 2 + 1e-9),
        "aspect_ratio": w / max(h, 1),
        "solidity": area / (hull_area + 1e-9),
        "eccentricity": float(np.sqrt(max(0.0, 1.0 - max(0.0, l2) / max(l1, 1e-9)))),
        "polygon_vertices": len(approx),
        "skeleton_length": int((skel > 0).sum()),
        "hu": hu_log(mask),
    }


def shape_views(mask, feats):
    """Colored BGR overlay: contour (green), polygon (blue), convex hull (red),
    skeleton (yellow)."""
    s = 4
    big = cv2.resize(mask, (mask.shape[1] * s, mask.shape[0] * s), interpolation=cv2.INTER_NEAREST)
    vis = cv2.cvtColor(big // 3, cv2.COLOR_GRAY2BGR)
    if feats is None:
        return vis
    cv2.drawContours(vis, [feats["hull"] * s], -1, (0, 0, 255), 1)
    cv2.drawContours(vis, [feats["contour"] * s], -1, (0, 255, 0), 1)
    cv2.polylines(vis, [feats["polygon"] * s], True, (255, 128, 0), 2)
    sk = cv2.resize(feats["skeleton"], (big.shape[1], big.shape[0]), interpolation=cv2.INTER_NEAREST)
    vis[sk > 0] = (0, 255, 255)
    return vis


# ------------------------------------------------------------ 6. Recognition
def match_template(mask, templates):
    """Normalized cross-correlation. Higher is better. Returns (label, score)."""
    q = mask.astype(np.float32)
    best = (None, -2.0)
    for lab, tl in templates.items():
        for t in tl:
            qt = q if q.shape == t.shape else cv2.resize(q, (t.shape[1], t.shape[0]), interpolation=cv2.INTER_AREA)
            s = float(np.nan_to_num(cv2.matchTemplate(qt, t.astype(np.float32), cv2.TM_CCOEFF_NORMED))[0, 0])
            if s > best[1]:
                best = (lab, s)
    return best


def match_contour(mask, templates):
    """cv2.matchShapes on contours. Lower is better. Returns (label, distance)."""
    c = largest_contour(mask)
    best = (None, float("inf"))
    if c is None or cv2.contourArea(c) <= 0:
        return best
    for lab, tl in templates.items():
        for t in tl:
            ct = largest_contour(t)
            if ct is None or cv2.contourArea(ct) <= 0:
                continue
            d = cv2.matchShapes(c, ct, cv2.CONTOURS_MATCH_I1, 0.0)
            if d < best[1]:
                best = (lab, d)
    return best


def match_hu(mask, templates, n=4):
    """L1 distance between the first n log Hu moments (higher ones are too noisy
    on small, worn symbols). Lower is better."""
    if (mask > 0).sum() == 0:
        return (None, float("inf"))
    q = hu_log(mask)[:n]
    best = (None, float("inf"))
    for lab, tl in templates.items():
        for t in tl:
            if (t > 0).sum() == 0:
                continue
            d = float(np.abs(q - hu_log(t)[:n]).sum())
            if d < best[1]:
                best = (lab, d)
    return best


METHODS = {"template": match_template, "contour": match_contour, "hu": match_hu}


# --------------------------------------------------------------- 7. 3D relief
def height_map(gray, k=15, sigma=2.5):
    """Top-Hat -> raised parts, Bottom-Hat -> engraved parts.
    Returns a float map in [-1, 1] (positive = raised, negative = carved)."""
    den = cv2.bilateralFilter(gray.astype(np.uint8, copy=False), 5, 25, 25)
    top, black = tophat_blackhat(den, k)
    h = top.astype(np.float32) - black.astype(np.float32)
    h /= max(np.abs(h).max(), 1e-6)
    return smooth_depth(h, sigma)


def smooth_depth(depth, sigma=2.5):
    d = cv2.GaussianBlur(depth.astype(np.float32), (0, 0), sigma)
    return cv2.bilateralFilter(d, 7, 0.25, 7)


def extrude_symbol(mask, height=1.0):
    """Rounded relief: thickness grows with the distance to the symbol's outline."""
    dist = cv2.distanceTransform((mask > 0).astype(np.uint8), cv2.DIST_L2, 5)
    if dist.max() > 0:
        dist = np.sqrt(dist / dist.max())  # sqrt gives a rounder profile
    return dist.astype(np.float32) * height


def build_relief(height, symbol_mask=None, symbol_weight=0.6):
    """Combine the image-based height map with the extruded symbol outlines."""
    depth = height.astype(np.float32, copy=True)
    if symbol_mask is not None:
        if symbol_mask.shape[:2] != depth.shape[:2]:
            symbol_mask = cv2.resize(symbol_mask, (depth.shape[1], depth.shape[0]),
                                     interpolation=cv2.INTER_NEAREST)
        depth += symbol_weight * extrude_symbol(symbol_mask)
    return depth


def depth_to_mesh(depth, step=None, z_scale=10.0, max_dim=300):
    """depth map -> (vertices Nx3 float32, faces Mx3 int32). The GUI renders it.
    If step is None it is chosen so the mesh is at most ~max_dim vertices wide,
    which keeps the GUI viewer smooth on big photos."""
    if step is None:
        step = max(1, int(np.ceil(max(depth.shape[:2]) / max_dim)))
    d = depth[::step, ::step]
    h, w = d.shape
    yy, xx = np.mgrid[0:h, 0:w]
    verts = np.column_stack([xx.ravel(), -yy.ravel(), d.ravel() * z_scale]).astype(np.float32)
    idx = np.arange(h * w).reshape(h, w)
    a, b = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel()
    c, e = idx[1:, :-1].ravel(), idx[1:, 1:].ravel()
    faces = np.concatenate([np.column_stack([a, c, b]), np.column_stack([b, c, e])]).astype(np.int32)
    return verts, faces


def save_obj(verts, faces, path):
    """Export the relief as a Wavefront OBJ (opens in Blender / MeshLab)."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        f.writelines(f"v {x:.4f} {y:.4f} {z:.4f}\n" for x, y, z in verts)
        f.writelines(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in faces)


def plot_3d(depth, out_path, step=2):
    """Debug only (matplotlib, slow). The GUI should render verts/faces instead."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LightSource

    d = depth[::step, ::step]
    yy, xx = np.mgrid[0:d.shape[0], 0:d.shape[1]]
    fig = plt.figure(figsize=(7, 5))
    ax = fig.add_subplot(111, projection="3d")
    ls = LightSource(azdeg=315, altdeg=45)
    rgb = ls.shade(d, cmap=plt.cm.copper, vert_exag=0.3, blend_mode="soft")
    ax.plot_surface(xx, -yy, d, facecolors=rgb, rstride=1, cstride=1,
                    linewidth=0, antialiased=False, shade=False)
    ax.set_box_aspect((d.shape[1], d.shape[0], max(d.shape) * 0.14))
    ax.set_axis_off()
    ax.view_init(elev=58, azim=-60)
    fig.savefig(out_path, dpi=140, bbox_inches="tight")
    plt.close(fig)


# -------------------------------------------------------------- 8. Evaluation
def degrade(gray, rng=None, blur=1.5, contrast=0.5, noise=12):
    """Simulate a worn inscription: blur + low contrast + noise."""
    if rng is None:
        rng = np.random.default_rng()
    g = cv2.GaussianBlur(gray, (0, 0), blur).astype(np.float32) if blur > 0 else gray.astype(np.float32)
    g = (g - g.mean()) * contrast + g.mean()
    if noise > 0:
        g += rng.normal(0, noise, g.shape)
    return np.clip(g, 0, 255).astype(np.uint8)


def evaluate(templates, tests, method="template", enhance_first=False):
    """tests: list of (gray_image, true_label). Returns (accuracy, y_true, y_pred)."""
    if method not in METHODS:
        raise ValueError(f"Unknown method {method!r}; expected one of {list(METHODS)}")
    fn = METHODS[method]
    y_true, y_pred = [], []
    for img, lab in tests:
        pred, _ = fn(symbol_to_mask(img, enhance_first), templates)
        y_true.append(lab)
        y_pred.append(pred)
    acc = float(np.mean([t == p for t, p in zip(y_true, y_pred)])) if y_true else 0.0
    return acc, y_true, y_pred


def confusion(y_true, y_pred):
    has_none = any(p is None for p in y_pred)
    labels = sorted({t for t in y_true if t is not None} | {p for p in y_pred if p is not None})
    if has_none:
        labels.append("<none>")
    idx = {l: i for i, l in enumerate(labels)}
    cm = np.zeros((len(labels), len(labels)), int)
    for t, p in zip(y_true, y_pred):
        cm[idx[t], idx[p if p is not None else "<none>"]] += 1
    return labels, cm


def ablation(templates, tests):
    """Accuracy of every matching method on raw vs enhanced images."""
    rows = []
    for m in METHODS:
        raw = evaluate(templates, tests, m, enhance_first=False)[0]
        enh = evaluate(templates, tests, m, enhance_first=True)[0]
        rows.append((m, raw, enh))
    return rows


# ------------------------------------------------------------ 9. GUI API
def analyze(gray, k=15, single=False):
    """Run the whole pipeline IN MEMORY. The single function the GUI calls.
    Nothing is written to disk and nothing is displayed.

    Returns a dict:
      preprocessed, enhanced, binary   -> uint8 images
      edges                            -> {"canny", "sobel", "laplacian"} uint8 images
      symbols                          -> list of {bbox, mask, features, shape_view}
      symbol_mask                      -> full-size mask of all kept symbols
      annotated                        -> BGR image with numbered symbol boxes
      depth                            -> float32 relief map
      mesh                             -> (verts Nx3, faces Mx3)
    """
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    pre = preprocess(gray)
    enh = enhance(pre, k)
    binary = binarize(enh)

    symbols = []
    full_mask = np.zeros_like(gray, dtype=np.uint8)
    annotated = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    if single:
        # The whole picture IS one symbol (a cropped glyph, like the files in Dataset/).
        # Same preparation the template library uses, so scores are comparable.
        h0, w0 = gray.shape[:2]
        raw_mask = clean_mask(binarize(gray, method="otsu"))
        if (raw_mask > 0).sum() == 0:
            raw_mask = clean_mask(binary)
        full_mask = raw_mask
        found = [((0, 0, w0, h0), symbol_to_mask(gray))]
    else:
        found = segment_symbols(binary)
    for bbox, mask in found:
        norm = mask if single else normalize_symbol(mask)
        f = shape_features(norm)
        if f is None:
            continue
        x, y, w, h = bbox
        if not single:
            full_mask[y:y + h, x:x + w] = np.maximum(full_mask[y:y + h, x:x + w], mask)
        i = len(symbols)
        cv2.rectangle(annotated, (x, y), (x + w, y + h), (0, 255, 0), 1)
        cv2.putText(annotated, str(i), (x, max(y - 2, 10)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
        symbols.append({"bbox": bbox, "mask": norm, "features": f,
                        "shape_view": shape_views(norm, f)})

    depth = build_relief(height_map(pre, k), full_mask)
    return {
        "preprocessed": pre, "enhanced": enh, "edges": edges(pre),
        "binary": binary, "symbols": symbols, "symbol_mask": full_mask,
        "annotated": annotated, "depth": depth, "mesh": depth_to_mesh(depth),
    }


def recognize(norm_mask, templates, method="template"):
    """One normalized symbol mask -> (label, score).
    method: 'template' (higher = better) | 'contour' | 'hu' (lower = better)."""
    if method not in METHODS:
        raise ValueError(f"Unknown method {method!r}; expected one of {list(METHODS)}")
    return METHODS[method](norm_mask, templates)


# ------------------------------------------------------------------ CLI (debug only)
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    res = analyze(load_gray(sys.argv[1]))
    print(f"{len(res['symbols'])} symbols found")
    for i, s in enumerate(res["symbols"]):
        f = s["features"]
        print(f"  symbol {i}: bbox={s['bbox']} vertices={f['polygon_vertices']} "
              f"solidity={f['solidity']:.2f} compactness={f['compactness']:.2f} "
              f"skeleton_len={f['skeleton_length']}")
    if "--save" in sys.argv:          # files are written ONLY if you ask
        out = Path("out")
        out.mkdir(exist_ok=True)
        cv2.imwrite(str(out / "enhanced.png"), res["enhanced"])
        cv2.imwrite(str(out / "binary.png"), res["binary"])
        cv2.imwrite(str(out / "canny.png"), res["edges"]["canny"])
        cv2.imwrite(str(out / "symbols_detected.png"), res["annotated"])
        save_obj(*res["mesh"], out / "relief.obj")
        print("saved in", out.resolve())
    if "--plot3d" in sys.argv:
        Path("out").mkdir(exist_ok=True)
        plot_3d(res["depth"], "out/relief_3d.png")
