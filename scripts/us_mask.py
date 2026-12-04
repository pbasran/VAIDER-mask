"""VAIDER-mask ultrasound pixel masking. numpy only (no OpenCV), so the engine keeps its small set of dependencies.

Ultrasound images almost always carry text burned into the pixels: patient name, ID, date, clinic, operator, machine settings.
This module finds the ultrasound picture itself and paints everything else black, on every frame of a cine loop.

How the picture is found (adapted from MEDE, Rempe et al., European Radiology 2025, as re-written in ultrasound_deidentify.py):
  1. DICOM Sequence of Ultrasound Regions (0018,6011): the scanner's own record of where the scan is.
  2. If that is missing, the speckle: ultrasound has fine texture everywhere inside the scan, text sits on flat backgrounds.
     The largest textured area is taken and its convex outline is kept.
  3. If both are present, the detected shape is used when it sits inside the regions rectangle (sector scans only fill part of it).
If neither finds a convincing scan area, the image is NOT written (the caller skips it). There is no "blank the top strip and hope" fallback.
"""
import struct, zlib
import numpy as np


# ---------- small numpy image helpers ----------
def to_gray_uint8(a):
    """Any image (gray/RGB, any bit depth) -> 2D uint8, for analysis and previews only."""
    a = np.asarray(a)
    if a.ndim == 3: a = a[..., :3].astype(np.float32).mean(axis=2)
    a = a.astype(np.float32)
    lo, hi = float(a.min()), float(a.max())
    if hi <= lo: return np.zeros(a.shape, np.uint8)
    if hi > 255 or lo < 0: a = (a - lo) / (hi - lo) * 255.0
    return np.clip(a, 0, 255).astype(np.uint8)

def box_sum(a, k):
    """Sum over a k x k window centred on each pixel (edges padded with 0)."""
    r = k // 2
    p = np.pad(a.astype(np.float64), ((r + 1, r), (r + 1, r)))
    c = p.cumsum(0).cumsum(1)
    return c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]

def box_mean(a, k):
    return box_sum(a, k) / (k * k)

def erode(m, k): return box_sum(m, k) >= k * k - 0.5
def dilate(m, k): return box_sum(m, k) > 0.5
def opening(m, k): return dilate(erode(m, k), k)
def closing(m, k): return erode(dilate(m, k), k)

def largest_component(m):
    """Largest 8-connected True area of a boolean mask. Run on a downsampled grid so plain Python is fast enough."""
    h, w = m.shape
    s = max(1, int(np.ceil(max(h, w) / 256)))
    g = m[: h - h % s or h, : w - w % s or w]
    g = g.reshape(g.shape[0] // s, s, g.shape[1] // s, s).mean(axis=(1, 3)) >= 0.5 if s > 1 else g.copy()
    gh, gw = g.shape
    lab = np.zeros((gh, gw), np.int32); best, best_n, cur = 0, 0, 0
    for y0, x0 in zip(*np.nonzero(g)):
        if lab[y0, x0]: continue
        cur += 1; lab[y0, x0] = cur; stack = [(y0, x0)]; n = 0
        while stack:
            y, x = stack.pop(); n += 1
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    yy, xx = y + dy, x + dx
                    if 0 <= yy < gh and 0 <= xx < gw and g[yy, xx] and not lab[yy, xx]:
                        lab[yy, xx] = cur; stack.append((yy, xx))
        if n > best_n: best, best_n = cur, n
    if not best: return None
    keep = np.repeat(np.repeat(lab == best, s, 0), s, 1)
    out = np.zeros((h, w), bool); out[: keep.shape[0], : keep.shape[1]] = keep[:h, :w]
    return out & m

def convex_fill(m):
    """Filled convex hull of a boolean mask (monotone chain on the left/right edge of each row)."""
    ys = np.nonzero(m.any(axis=1))[0]
    if ys.size == 0: return m
    pts = set()
    for y in ys:
        xs = np.nonzero(m[y])[0]; pts.add((int(xs[0]), int(y))); pts.add((int(xs[-1]), int(y)))
    pts = sorted(pts)
    def cross(o, a, b): return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0: lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0: upper.pop()
        upper.append(p)
    hull = np.array(lower[:-1] + upper[:-1], float)
    h, w = m.shape; out = np.zeros((h, w), bool)
    if len(hull) < 3:
        out[m] = True; return out
    a, b = hull, np.roll(hull, -1, axis=0)
    rows = np.arange(h, dtype=float)[:, None]
    y0, y1 = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    hit = (rows >= y0) & (rows <= y1)
    dy = b[:, 1] - a[:, 1]
    t = np.where(dy != 0, (rows - a[:, 1]) / np.where(dy != 0, dy, 1), 0.0)
    x = np.where(dy != 0, a[:, 0] + t * (b[:, 0] - a[:, 0]), np.nan)
    flat = (dy == 0) & hit                                 # horizontal edges: both end points
    xmin = np.where(hit & (dy != 0), x, np.inf).min(axis=1)
    xmax = np.where(hit & (dy != 0), x, -np.inf).max(axis=1)
    xmin = np.minimum(xmin, np.where(flat, np.minimum(a[:, 0], b[:, 0]), np.inf).min(axis=1))
    xmax = np.maximum(xmax, np.where(flat, np.maximum(a[:, 0], b[:, 0]), -np.inf).max(axis=1))
    cols = np.arange(w)
    ok = np.isfinite(xmin) & np.isfinite(xmax)
    out[ok] = (cols[None, :] >= np.floor(xmin[ok])[:, None]) & (cols[None, :] <= np.ceil(xmax[ok])[:, None])
    return out


# ---------- finding the ultrasound picture ----------
def detect_scan_mask(gray):
    """Ultrasound picture (sector / linear / curved) in a 2D uint8 image, from the speckle texture.
    Returns a boolean mask (True = keep), or None if nothing convincing is found."""
    h, w = gray.shape
    g = gray.astype(np.float32)
    k = max(5, (min(h, w) // 80) | 1)
    mean = box_mean(g, k)
    detail = box_mean(np.abs(g - box_mean(g, 3)), k)           # speckle scores high; flat backgrounds and smooth bars ~0
    textured = (detail > 0.6) & (mean > 3)
    textured = opening(textured, max(3, (min(h, w) // 60) | 1))   # removes thin things: letters, lines, ticks
    textured = closing(textured, max(3, (min(h, w) // 40) | 1))
    blob = largest_component(textured)
    if blob is None or blob.sum() < 0.05 * h * w: return None
    return convex_fill(blob)

def regions_mask(ds, h, w):
    """Keep-mask from the DICOM Sequence of Ultrasound Regions (0018,6011), or None."""
    seq = ds.get("SequenceOfUltrasoundRegions")
    if not seq: return None
    m = np.zeros((h, w), bool)
    for r in seq:
        try:
            x0, y0, x1, y1 = (int(r.RegionLocationMinX0), int(r.RegionLocationMinY0), int(r.RegionLocationMaxX1), int(r.RegionLocationMaxY1))
        except (AttributeError, ValueError, TypeError): continue
        x0, x1 = sorted((max(0, x0), min(w - 1, x1))); y0, y1 = sorted((max(0, y0), min(h - 1, y1)))
        if (x1 - x0) * (y1 - y0) < 0.02 * h * w: continue          # ignore tiny or odd regions (colour bars, spectra labels)
        m[y0:y1 + 1, x0:x1 + 1] = True
    return m if m.any() else None

def apply_margin(m, margin):
    if not margin: return m
    k = 2 * abs(int(margin)) + 1
    return dilate(m, k) if margin > 0 else erode(m, k)

def keep_mask(gray, mode="scan_only", region=None, margin=0):
    """-> (keep mask or None, method). keep True = pixel kept, False = painted black. None = scan area not found: do not write."""
    h, w = gray.shape
    auto = detect_scan_mask(gray)
    if region is not None:
        inter = region & auto if auto is not None else None
        if inter is not None and inter.sum() > 0.5 * auto.sum(): scan, method = inter, "dicom_regions+speckle"
        else: scan, method = region, "dicom_regions"
    elif auto is not None: scan, method = auto, "speckle"
    else: return None, "scan_area_not_found"
    scan = apply_margin(scan, margin)
    if mode == "top_banner":
        rows = np.nonzero(scan.any(axis=1))[0]
        keep = np.ones((h, w), bool); keep[: int(rows[0]) if rows.size else 0] = False
        return keep, method + "/top_banner"
    return scan, method

def analysis_image(arr, multiframe):
    """For cine loops, the brightest value over up to 15 frames: text is still, the scan moves, so the outline is found reliably."""
    if multiframe:
        idx = np.linspace(0, arr.shape[0] - 1, min(arr.shape[0], 15)).astype(int)
        return to_gray_uint8(arr[idx].max(axis=0))
    return to_gray_uint8(arr)

def apply_mask(arr, keep, multiframe):
    out = np.array(arr, copy=True)
    if multiframe: out[:, ~keep] = 0
    else: out[~keep] = 0
    return out


# ---------- DICOM: decode, mask, re-encode ----------
def ensure_transfer_syntax(ds):
    """Raw exports (no preamble, no DICM header) have no transfer syntax; pixels can only be decoded once one is set.
    Such files are always uncompressed, so the syntax follows from how the file was read."""
    from pydicom.dataset import FileMetaDataset
    import pydicom.uid as U
    if getattr(ds, "file_meta", None) is None: ds.file_meta = FileMetaDataset()
    if "TransferSyntaxUID" not in ds.file_meta:
        imp = getattr(ds, "is_implicit_VR", None)
        if imp is None: imp = (getattr(ds, "original_encoding", (True, True)) or (True, True))[0]
        ds.file_meta.TransferSyntaxUID = U.ImplicitVRLittleEndian if imp else U.ExplicitVRLittleEndian

def mask_dataset(ds, mode="scan_only", margin=0):
    """Mask burned-in text in a DICOM ultrasound dataset, in place. Pixels are written back uncompressed (lossless, readable everywhere).
    -> (method, keep mask or None, frames). If the scan area is not found the dataset is left untouched and keep is None."""
    ensure_transfer_syntax(ds)
    arr = ds.pixel_array                                      # decodes JPEG / RLE / JPEG-LS / JPEG 2000 (needs the pylibjpeg plugins or Pillow)
    photometric = str(ds.get("PhotometricInterpretation", "MONOCHROME2")).strip()
    samples = int(ds.get("SamplesPerPixel", 1) or 1)
    frames = int(ds.get("NumberOfFrames", 1) or 1); multiframe = frames > 1
    if photometric == "PALETTE COLOR":
        from pydicom.pixels import apply_color_lut
        arr = apply_color_lut(arr, ds); out_pi = "RGB"
    elif samples == 3: out_pi = "RGB"                          # pydicom converts YBR to RGB while decoding
    else: out_pi = photometric
    h, w = (arr.shape[1], arr.shape[2]) if multiframe else (arr.shape[0], arr.shape[1])
    keep, method = keep_mask(analysis_image(arr, multiframe), mode, regions_mask(ds, h, w), margin)
    if keep is None: return method, None, frames
    arr = apply_mask(arr, keep, multiframe)
    if photometric == "PALETTE COLOR":
        for kw in [k for k in ("RedPaletteColorLookupTableDescriptor", "GreenPaletteColorLookupTableDescriptor", "BluePaletteColorLookupTableDescriptor",
                               "RedPaletteColorLookupTableData", "GreenPaletteColorLookupTableData", "BluePaletteColorLookupTableData",
                               "SegmentedRedPaletteColorLookupTableData", "SegmentedGreenPaletteColorLookupTableData",
                               "SegmentedBluePaletteColorLookupTableData", "PaletteColorLookupTableUID") if k in ds]:
            del ds[kw]
    bits = 8 if arr.dtype == np.uint8 else int(ds.get("BitsStored", 16))
    ds.set_pixel_data(arr, photometric_interpretation=out_pi, bits_stored=bits)
    return method, keep, frames

def masked_area_is_black(ds, keep):
    """Re-check a written dataset: every pixel outside the kept area is 0 on every frame."""
    arr = ds.pixel_array
    multi = int(ds.get("NumberOfFrames", 1) or 1) > 1
    return not np.any((arr[:, ~keep] if multi else arr[~keep]) != 0)


# ---------- QC preview (PNG, standard library only) ----------
def write_png(path, ds, max_side=800):
    """First frame of a (masked) dataset as an 8-bit PNG for visual review."""
    arr = ds.pixel_array
    if int(ds.get("NumberOfFrames", 1) or 1) > 1: arr = arr[0]
    if arr.ndim == 3 and arr.shape[2] >= 3:
        rgb = arr[..., :3]
        img = rgb if rgb.dtype == np.uint8 else np.stack([to_gray_uint8(rgb[..., c]) for c in range(3)], axis=2)
    else: img = to_gray_uint8(arr)
    step = int(np.ceil(max(img.shape[:2]) / max_side))
    if step > 1: img = img[::step, ::step]
    img = np.ascontiguousarray(img); h, w = img.shape[:2]; ct = 2 if img.ndim == 3 else 0
    raw = b"".join(b"\0" + img[y].tobytes() for y in range(h))
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ct, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
