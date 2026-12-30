#!/usr/bin/env python3
"""
RoseLock Scrapbook Automated Asset Slicing & Manifest Pipeline
==============================================================
Pure Python + Pillow (no numpy/scipy required).

Input folders:
  assets/raw/stickers/     -> Sticker & Frame sheets (RGBA PNG or white-bg JPG)
  assets/raw/mini-notes/   -> Mini Note paper template sheets
  assets/raw/washi-tapes/  -> Horizontal full-width washi tape strip sheets

Output folders:
  assets/scrapbook/stickers/        (<= 420px transparent WebP)
  assets/scrapbook/frames/          (<= 680px transparent WebP with verified cutout holes)
  assets/scrapbook/frames/masks/    (lightweight WebP masks for non-rectangular openings)
  assets/scrapbook/mini-notes/      (<= 680px transparent WebP)
  assets/scrapbook/washi-tapes/     (120px-tall seamless repeat-x WebP tiles)
  assets/scrapbook/thumbs/          (<= 140px fast drawer thumbnails)
  assets/scrapbook/_excluded_tapes/ (excluded static tape strips from sticker sheets)
  assets/scrapbook/manifest.json
  assets/scrapbook/_slice-preview.html

Re-run anytime after dropping new raw sheets into assets/raw/:
  python3 scripts/slice_scrapbook_assets.py
"""

import glob
import html
import json
import math
import os
import re
import shutil
from collections import deque
from PIL import Image, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(ROOT, "assets", "raw")
OUT_DIR = os.path.join(ROOT, "assets", "scrapbook")

# Category mapping from raw sticker sheet filename stems
SHEET_CATEGORY_MAP = {
    "matcha": "Matcha",
    "pink-y2k": "Pink Y2K",
    "pink-coquette": "Pink Y2K",
    "cozy-pink-frames": "Pink Y2K",
    "pink-seals-stamps-buttons": "Ephemera",
    "vintage-ephemera": "Vintage",
    "ephemera-kraft": "Ephemera",
    "mint-choco": "Mint Choco",
    "black-pink-lolita": "Sweet Lolita",
    "ocean-beach": "Ocean",
    "soft-angelic": "Angelic",
    "y2k-retro-toys": "Pink Y2K",
    "silver-pink-device-frames": "Pink Y2K",
    "paris-monochrome": "Paris",
    "cherry-set-1": "Cherry",
    "cherry-set-2": "Cherry",
    "dark-rose": "Dark Rose",
}

# Explicit per-sheet frame & excluded-tape rules using normalized bbox center (cx, cy in 0..1)
# This guarantees 100% deterministic classification matching the user's exact specification
# while remaining resilient to tiny coordinate shifts.
SHEET_RULES = {
    "black-pink-lolita": {
        "frames": [
            # Row 2 Col 1: ornate black filigree oval frame w/ pink pearls
            {"cx": 0.18, "cy": 0.27, "tol": 0.11, "name": "Sweet Lolita Pearl Oval Frame", "subCategory": "Ornate & Vintage", "shape": "oval"},
        ],
    },
    "pink-seals-stamps-buttons": {
        "dilate": 3,
        "merge_top_bar_to_first": True,
        "frames": [
            # Top-left pastel pink music player album-art screen (0:35 / -2:50)
            {"cx": 0.20, "cy": 0.19, "tol": 0.12, "name": "Pastel Music Player Frame", "subCategory": "Devices", "shape": "rect", "force_opaque_cutout": True},
        ],
        "excluded_tapes": [
            # Row 5: 3 horizontal washi tape strips (pink gingham, cream floral, blush polka dot)
            {"cx": 0.15, "cy": 0.77, "tol": 0.08, "reason": "Pink gingham horizontal washi strip (Row 5)"},
            {"cx": 0.39, "cy": 0.77, "tol": 0.08, "reason": "Cream floral horizontal washi strip (Row 5)"},
            {"cx": 0.62, "cy": 0.77, "tol": 0.08, "reason": "Blush polka dot horizontal washi strip (Row 5)"},
        ],
    },
    "soft-angelic": {
        "frames": [
            # Row 4 Col 1: lace heart frame w/ pink bows
            {"cx": 0.18, "cy": 0.59, "tol": 0.10, "name": "Angelic Lace Heart Frame", "subCategory": "Ornate & Vintage", "shape": "heart"},
            # Row 5 Col 1: TODAY'S VIEW window
            {"cx": 0.18, "cy": 0.75, "tol": 0.10, "name": "Today's View Window Frame", "subCategory": "Windows", "shape": "rect"},
        ],
    },
    "ocean-beach": {
        "frames": [
            # Row 2 Col 3: PHOTO VIEW window
            {"cx": 0.81, "cy": 0.27, "tol": 0.10, "name": "Ocean Photo View Window", "subCategory": "Windows", "shape": "rect"},
            # Row 4 Col 3: retro CRT desktop monitor screen
            {"cx": 0.81, "cy": 0.60, "tol": 0.10, "name": "Retro CRT Monitor Frame", "subCategory": "Devices", "shape": "rect"},
            # Row 5 Col 2: SUMMER VIBES Polaroid
            {"cx": 0.50, "cy": 0.76, "tol": 0.10, "name": "Summer Vibes Polaroid Frame", "subCategory": "Film & Polaroid", "shape": "rect"},
        ],
    },
    "dark-rose": {
        "frames": [
            # Row 1 Col 3: ornate charcoal-silver oval filigree frame w/ pink bows & roses
            {"cx": 0.83, "cy": 0.11, "tol": 0.10, "name": "Dark Rose Filigree Oval Frame", "subCategory": "Ornate & Vintage", "shape": "oval"},
        ],
    },
    "cherry-set-1": {
        "frames": [
            # Row 4 Col 1: ornate crimson-ivory oval filigree frame w/ bow
            {"cx": 0.19, "cy": 0.60, "tol": 0.10, "name": "Crimson Cherry Oval Frame", "subCategory": "Ornate & Vintage", "shape": "oval"},
        ],
    },
    "cherry-set-2": {
        "frames": [
            # Row 1 Col 3: ornate gold-crimson rectangular cherry frame w/ oval opening
            {"cx": 0.83, "cy": 0.10, "tol": 0.10, "name": "Gold-Crimson Cherry Oval Frame", "subCategory": "Ornate & Vintage", "shape": "oval"},
        ],
    },
    # Future sheets ready automatically if dropped into assets/raw/stickers/
    "silver-pink-device-frames": {
        "all_frames": True,
        "default_subCategory": "Devices",
        "force_opaque_cutout": True,
        "pale_gray_cutout": True,
    },
    "cozy-pink-frames": {
        "auto_detect_frames": True,
        "force_opaque_cutout": True,
    },
    "vintage-ephemera": {
        "auto_detect_frames": True,
        "excluded_tapes": [
            # Row 3 right frosted clear scotch cellophane strip
            {"cx": 0.82, "cy": 0.45, "tol": 0.12, "reason": "Frosted clear scotch cellophane tape strip (Row 3, right)"},
        ],
    },
    "y2k-retro-toys": {
        "auto_detect_frames": True,
        "flag_review": "Check for duplicate pink Sony digicam LCD screen vs Cozy Pink Frames",
    },
}


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")
    return s or "item"


def infer_category(stem):
    low = stem.lower()
    for key, cat in SHEET_CATEGORY_MAP.items():
        if low == key or low.startswith(key):
            return cat
    if "matcha" in low:
        return "Matcha"
    if "cherry" in low:
        return "Cherry"
    if "lolita" in low:
        return "Sweet Lolita"
    if "ocean" in low or "beach" in low:
        return "Ocean"
    if "angel" in low:
        return "Angelic"
    if "paris" in low:
        return "Paris"
    if "dark" in low and "rose" in low:
        return "Dark Rose"
    if "mint" in low:
        return "Mint Choco"
    if "vintage" in low:
        return "Vintage"
    if "ephemera" in low or "seal" in low or "stamp" in low:
        return "Ephemera"
    return "Pink Y2K"


def extract_safe_rgba(im):
    """
    Returns (rgba_image, binary_fg_mask).
    - If RGBA with genuine transparent background, preserves exact alpha channel.
    - If RGB/opaque JPEG, uses strictly EDGE-CONNECTED white flood-fill with
      1px soft edge feathering — NEVER global white color-key removal!
    """
    w, h = im.size
    if "A" in im.mode:
        rgba = im.convert("RGBA")
        a = rgba.getchannel("A")
        mn, _ = a.getextrema()
        if mn < 16:
            fg = a.point(lambda p: 255 if p >= 24 else 0)
            return rgba, fg

    rgb = im.convert("RGB")
    px = rgb.tobytes()
    bg = bytearray(w * h)
    q = deque()

    def is_bg_px(idx):
        r, g, b = px[idx * 3], px[idx * 3 + 1], px[idx * 3 + 2]
        return r >= 238 and g >= 238 and b >= 238 and (max(r, g, b) - min(r, g, b)) <= 16

    for x in range(w):
        for y in (0, h - 1):
            i = y * w + x
            if not bg[i] and is_bg_px(i):
                bg[i] = 1
                q.append(i)
    for y in range(h):
        for x in (0, w - 1):
            i = y * w + x
            if not bg[i] and is_bg_px(i):
                bg[i] = 1
                q.append(i)

    while q:
        i = q.popleft()
        x, y = i % w, i // w
        if x > 0 and not bg[i - 1] and is_bg_px(i - 1):
            bg[i - 1] = 1
            q.append(i - 1)
        if x + 1 < w and not bg[i + 1] and is_bg_px(i + 1):
            bg[i + 1] = 1
            q.append(i + 1)
        if y > 0 and not bg[i - w] and is_bg_px(i - w):
            bg[i - w] = 1
            q.append(i - w)
        if y + 1 < h and not bg[i + w] and is_bg_px(i + w):
            bg[i + w] = 1
            q.append(i + w)

    # Gentle 1px border de-fringe: only soften near-white pixels directly touching bg
    alpha = bytearray(255 if not b else 0 for b in bg)
    for y in range(1, h - 1):
        row = y * w
        for x in range(1, w - 1):
            i = row + x
            if not bg[i]:
                if bg[i - 1] or bg[i + 1] or bg[i - w] or bg[i + w]:
                    r, g, b = px[i * 3], px[i * 3 + 1], px[i * 3 + 2]
                    lum = (r + g + b) // 3
                    if lum >= 232 and (max(r, g, b) - min(r, g, b)) <= 20:
                        alpha[i] = max(0, min(255, int((250 - lum) * 14)))

    rgba = rgb.convert("RGBA")
    rgba.putalpha(Image.frombytes("L", (w, h), bytes(alpha)))
    fg = Image.frombytes("L", (w, h), bytes(0 if b else 255 for b in bg))
    return rgba, fg


def find_components(mask, dilate_size=5, min_area=240):
    """
    Connected-component grouping on 2x downsampled mask with morphological dilation.
    Merges tiny detached satellite speckles (< 36x36) into nearest neighbor within 22px.
    """
    w, h = mask.size
    sw, sh = w // 2, h // 2
    sm = mask.resize((sw, sh), Image.NEAREST)
    if dilate_size > 1:
        sm = sm.filter(ImageFilter.MaxFilter(dilate_size))
    data = sm.tobytes()
    vis = bytearray(sw * sh)
    raw_boxes = []

    for idx in range(sw * sh):
        if data[idx] and not vis[idx]:
            q = deque([idx])
            vis[idx] = 1
            x0 = x1 = idx % sw
            y0 = y1 = idx // sw
            cnt = 0
            while q:
                c = q.popleft()
                cnt += 1
                cx, cy = c % sw, c // sw
                if cx < x0: x0 = cx
                if cx > x1: x1 = cx
                if cy < y0: y0 = cy
                if cy > y1: y1 = cy
                for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                    if 0 <= nx < sw and 0 <= ny < sh:
                        ni = ny * sw + nx
                        if data[ni] and not vis[ni]:
                            vis[ni] = 1
                            q.append(ni)
            if cnt >= 24:
                raw_boxes.append([x0 * 2, y0 * 2, min(w, (x1 + 1) * 2), min(h, (y1 + 1) * 2), cnt * 4])

    # Merge tiny satellite pieces (sparkles, top bars) into nearest larger component within 24px
    big = [b for b in raw_boxes if b[4] >= min_area and (b[2] - b[0] >= 36 or b[3] - b[1] >= 36)]
    small = [b for b in raw_boxes if b not in big]
    for sb in small:
        best_i = -1
        best_d = 999999
        for i, bb in enumerate(big):
            dx = max(0, max(bb[0] - sb[2], sb[0] - bb[2]))
            dy = max(0, max(bb[1] - sb[3], sb[1] - bb[3]))
            d = math.hypot(dx, dy)
            if d < best_d:
                best_d = d
                best_i = i
        if best_i >= 0 and best_d <= 28:
            bb = big[best_i]
            bb[0] = min(bb[0], sb[0])
            bb[1] = min(bb[1], sb[1])
            bb[2] = max(bb[2], sb[2])
            bb[3] = max(bb[3], sb[3])
            bb[4] += sb[4]

    # Sort cleanly row-by-row, left-to-right
    big.sort(key=lambda b: (b[1] // 110, b[0]))
    return [(b[0], b[1], b[2], b[3]) for b in big]


def crop_tight_with_pad(rgba, box, pad=6):
    w, h = rgba.size
    x0, y0, x1, y1 = box
    crop = rgba.crop((max(0, x0 - 2), max(0, y0 - 2), min(w, x1 + 2), min(h, y1 + 2)))
    tb = crop.getbbox()
    if tb:
        crop = crop.crop(tb)
    cw, ch = crop.size
    out = Image.new("RGBA", (cw + pad * 2, ch + pad * 2), (0, 0, 0, 0))
    out.paste(crop, (pad, pad))
    return out


def resize_max(im, max_dim):
    w, h = im.size
    if max(w, h) <= max_dim:
        return im
    sc = max_dim / float(max(w, h))
    return im.resize((max(1, int(round(w * sc))), max(1, int(round(h * sc)))), Image.LANCZOS)


def find_interior_holes_and_cutout(frame_rgba, force_opaque=False, pale_gray=False, shape_hint=None):
    """
    ONLY run on classified `type: "frame"` assets!
    1. Detects existing interior transparent holes (not connected to outer border).
    2. If none found (or force_opaque=True), detects interior opaque white / pale-gray
       screen regions (not touching outer border) and cuts them out cleanly with 1px feathering.
    Returns (processed_rgba, openings_list, mask_images_list).
    """
    w, h = frame_rgba.size
    rgba = frame_rgba.copy()
    px_rgba = bytearray(rgba.tobytes())
    total_area = w * h

    def find_existing_alpha_holes():
        # Flood fill exterior transparent pixels (alpha < 40) from border
        ext = bytearray(w * h)
        q = deque()
        for x in range(w):
            for y in (0, h - 1):
                i = y * w + x
                if px_rgba[i * 4 + 3] < 40 and not ext[i]:
                    ext[i] = 1
                    q.append(i)
        for y in range(h):
            for x in (0, w - 1):
                i = y * w + x
                if px_rgba[i * 4 + 3] < 40 and not ext[i]:
                    ext[i] = 1
                    q.append(i)
        while q:
            i = q.popleft()
            x, y = i % w, i // w
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h:
                    ni = ny * w + nx
                    if not ext[ni] and px_rgba[ni * 4 + 3] < 40:
                        ext[ni] = 1
                        q.append(ni)

        vis = bytearray(w * h)
        holes = []
        for idx in range(w * h):
            if px_rgba[idx * 4 + 3] < 40 and not ext[idx] and not vis[idx]:
                q = deque([idx])
                vis[idx] = 1
                pixels = []
                x0 = x1 = idx % w
                y0 = y1 = idx // w
                while q:
                    c = q.popleft()
                    pixels.append(c)
                    cx, cy = c % w, c // w
                    if cx < x0: x0 = cx
                    if cx > x1: x1 = cx
                    if cy < y0: y0 = cy
                    if cy > y1: y1 = cy
                    for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                        if 0 <= nx < w and 0 <= ny < h:
                            ni = ny * w + nx
                            if px_rgba[ni * 4 + 3] < 40 and not ext[ni] and not vis[ni]:
                                vis[ni] = 1
                                q.append(ni)
                if len(pixels) >= total_area * 0.025:
                    holes.append((x0, y0, x1 + 1, y1 + 1, pixels))
        holes.sort(key=lambda t: (t[1], t[0]))
        return holes

    holes = [] if force_opaque else find_existing_alpha_holes()

    if not holes:
        # Targeted interior opaque window cutout (white or pale grey-white screen fill)
        min_ch = 195 if pale_gray else 222
        max_sat = 32 if pale_gray else 24

        # First mark exterior transparent pixels so we know what touches outside
        ext = bytearray(w * h)
        q = deque()
        for x in range(w):
            for y in (0, h - 1):
                i = y * w + x
                if px_rgba[i * 4 + 3] < 40:
                    ext[i] = 1
                    q.append(i)
        for y in range(h):
            for x in (0, w - 1):
                i = y * w + x
                if px_rgba[i * 4 + 3] < 40:
                    ext[i] = 1
                    q.append(i)
        while q:
            i = q.popleft()
            x, y = i % w, i // w
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h:
                    ni = ny * w + nx
                    if not ext[ni] and px_rgba[ni * 4 + 3] < 40:
                        ext[ni] = 1
                        q.append(ni)

        def is_screen_px(i):
            a = px_rgba[i * 4 + 3]
            if a < 180:
                return False
            r, g, b = px_rgba[i * 4], px_rgba[i * 4 + 1], px_rgba[i * 4 + 2]
            return min(r, g, b) >= min_ch and (max(r, g, b) - min(r, g, b)) <= max_sat

        vis = bytearray(w * h)
        candidates = []
        for idx in range(w * h):
            if not vis[idx] and is_screen_px(idx):
                q = deque([idx])
                vis[idx] = 1
                pixels = []
                touches_ext = False
                x0 = x1 = idx % w
                y0 = y1 = idx // w
                while q:
                    c = q.popleft()
                    pixels.append(c)
                    cx, cy = c % w, c // w
                    if cx < x0: x0 = cx
                    if cx > x1: x1 = cx
                    if cy < y0: y0 = cy
                    if cy > y1: y1 = cy
                    for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                        if 0 <= nx < w and 0 <= ny < h:
                            ni = ny * w + nx
                            if ext[ni]:
                                touches_ext = True
                            elif not vis[ni] and is_screen_px(ni):
                                vis[ni] = 1
                                q.append(ni)
                        else:
                            touches_ext = True
                if not touches_ext and len(pixels) >= total_area * 0.03:
                    candidates.append((x0, y0, x1 + 1, y1 + 1, pixels))

        # Keep largest valid interior screen region(s)
        candidates.sort(key=lambda t: len(t[4]), reverse=True)
        if candidates:
            max_cnt = len(candidates[0][4])
            # Keep all regions at least 35% of largest (preserves 2-slot / 4-slot windows!)
            holes = [c for c in candidates if len(c[4]) >= max_cnt * 0.35]
            holes.sort(key=lambda t: (t[1], t[0]))
            hole_set = set()
            for _, _, _, _, pix in holes:
                for p in pix:
                    px_rgba[p * 4 + 3] = 0
                    hole_set.add(p)
            # 1px gentle anti-alias feather around cut edges
            for p in list(hole_set):
                x, y = p % w, p // w
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if 0 <= nx < w and 0 <= ny < h:
                        ni = ny * w + nx
                        if ni not in hole_set and px_rgba[ni * 4 + 3] > 80:
                            r, g, b = px_rgba[ni * 4], px_rgba[ni * 4 + 1], px_rgba[ni * 4 + 2]
                            if min(r, g, b) >= min_ch - 18 and (max(r, g, b) - min(r, g, b)) <= max_sat + 8:
                                px_rgba[ni * 4 + 3] = int(px_rgba[ni * 4 + 3] * 0.45)

    out_rgba = Image.frombytes("RGBA", (w, h), bytes(px_rgba))

    openings = []
    masks = []
    for idx, (x0, y0, x1, y1, pix) in enumerate(holes):
        bw, bh = max(1, x1 - x0), max(1, y1 - y0)
        fill_ratio = len(pix) / float(bw * bh)
        if shape_hint:
            shape = shape_hint
        elif fill_ratio >= 0.89:
            shape = "rect"
        elif abs(bw - bh) / float(max(bw, bh)) < 0.14 and 0.72 <= fill_ratio <= 0.86:
            shape = "circle"
        else:
            shape = "oval"

        # Expand opening rect by 2px so clipped photo sits seamlessly tucked behind the frame rim
        ex0 = max(0, x0 - 2)
        ey0 = max(0, y0 - 2)
        ex1 = min(w, x1 + 2)
        ey1 = min(h, y1 + 2)
        openings.append({
            "x": round(ex0 / float(w), 4),
            "y": round(ey0 / float(h), 4),
            "w": round((ex1 - ex0) / float(w), 4),
            "h": round((ey1 - ey0) / float(h), 4),
            "shape": shape,
        })

        # Build exact alpha mask inside the opening box (expanded by 1px so photo never shows gaps)
        mw, mh = max(1, ex1 - ex0), max(1, ey1 - ey0)
        m_bytes = bytearray(mw * mh)
        for p in pix:
            px_x, px_y = p % w, p // w
            mx, my = px_x - ex0, px_y - ey0
            if 0 <= mx < mw and 0 <= my < mh:
                m_bytes[my * mw + mx] = 255
        m_img = Image.frombytes("L", (mw, mh), bytes(m_bytes)).filter(ImageFilter.MaxFilter(3))
        masks.append(m_img)

    return out_rgba, openings, masks


def compute_mini_note_meta(rgba):
    """
    Computes safeArea ({top, right, bottom, left} in %) and defaultTextColor
    by analyzing interior paper pixels of a Mini Note image.
    """
    w, h = rgba.size
    px = rgba.tobytes()

    # Find horizontal and vertical extent of opaque body at mid-bands
    # Sample interior 25%..75% to detect dark vs light paper accurately
    lumas = []
    for y in range(int(h * 0.25), int(h * 0.75), 2):
        for x in range(int(w * 0.25), int(w * 0.75), 2):
            i = (y * w + x) * 4
            if px[i + 3] > 200:
                r, g, b = px[i], px[i + 1], px[i + 2]
                lumas.append(0.299 * r + 0.587 * g + 0.114 * b)
    med_luma = sorted(lumas)[len(lumas) // 2] if lumas else 235
    is_dark = med_luma < 130
    default_color = "#F6EFE9" if is_dark else "#3A2D2D"

    # Estimate safe interior margins based on opaque coverage along rows/cols
    def row_fill(y):
        c = 0
        for x in range(w):
            if px[(y * w + x) * 4 + 3] > 180:
                c += 1
        return c / float(w)

    def col_fill(x):
        c = 0
        for y in range(h):
            if px[(y * w + x) * 4 + 3] > 180:
                c += 1
        return c / float(h)

    # Top/bottom where note is at least 55% wide (avoids clips/bows/twine sticking out top)
    top_y = int(h * 0.16)
    for y in range(int(h * 0.05), int(h * 0.45)):
        if row_fill(y) >= 0.58:
            top_y = y + int(h * 0.11)
            break
    bot_y = int(h * 0.86)
    for y in range(int(h * 0.95), int(h * 0.55), -1):
        if row_fill(y) >= 0.58:
            bot_y = y - int(h * 0.09)
            break
    left_x = int(w * 0.13)
    for x in range(int(w * 0.04), int(w * 0.40)):
        if col_fill(x) >= 0.48:
            left_x = x + int(w * 0.10)
            break
    right_x = int(w * 0.87)
    for x in range(int(w * 0.96), int(w * 0.60), -1):
        if col_fill(x) >= 0.48:
            right_x = x - int(w * 0.10)
            break

    top_pct = max(12, min(32, round(top_y / float(h) * 100)))
    bot_pct = max(10, min(28, round((h - bot_y) / float(h) * 100)))
    left_pct = max(10, min(24, round(left_x / float(w) * 100)))
    right_pct = max(10, min(24, round((w - right_x) / float(w) * 100)))

    return {
        "safeArea": {"top": top_pct, "right": right_pct, "bottom": bot_pct, "left": left_pct},
        "defaultTextColor": default_color,
        "isDarkPaper": is_dark,
    }


def avg_hex_color(im):
    rgb = im.convert("RGB").resize((24, 12), Image.BILINEAR)
    px = list(rgb.getdata())
    r = sum(p[0] for p in px) // len(px)
    g = sum(p[1] for p in px) // len(px)
    b = sum(p[2] for p in px) // len(px)
    return f"#{r:02X}{g:02X}{b:02X}"


def match_rule_entry(cx_norm, cy_norm, entries):
    for entry in entries or []:
        tol = entry.get("tol", 0.10)
        if abs(cx_norm - entry["cx"]) <= tol and abs(cy_norm - entry["cy"]) <= tol:
            return entry
    return None


def main():
    # Clean output directories cleanly before rebuilding
    if os.path.exists(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    for sub in ("stickers", "frames", "frames/masks", "mini-notes", "washi-tapes", "thumbs", "_excluded_tapes"):
        os.makedirs(os.path.join(OUT_DIR, sub), exist_ok=True)

    manifest = {
        "version": 1,
        "stickers": [],
        "frames": [],
        "miniNotes": [],
        "washiTapes": [],
    }
    excluded_tapes = []
    review_flags = []
    sheet_stats = []

    # ------------------------------------------------------------------
    # 1. PROCESS STICKER & FRAME SHEETS (assets/raw/stickers/)
    # ------------------------------------------------------------------
    sticker_files = sorted(
        p for p in glob.glob(os.path.join(RAW_DIR, "stickers", "*.*"))
        if os.path.splitext(p)[1].lower() in (".png", ".jpg", ".jpeg", ".webp")
    )

    for path in sticker_files:
        fname = os.path.basename(path)
        stem = os.path.splitext(fname)[0]
        slug = slugify(stem)
        category = infer_category(stem)
        rules = SHEET_RULES.get(stem.lower(), {})

        im = Image.open(path)
        sw, sh = im.size
        rgba, fg = extract_safe_rgba(im)
        dilate = rules.get("dilate", 5)
        boxes = find_components(fg, dilate_size=dilate, min_area=240)

        s_count = 0
        f_count = 0
        ex_count = 0

        for idx, box in enumerate(boxes):
            x0, y0, x1, y1 = box
            cx_norm = ((x0 + x1) / 2.0) / sw
            cy_norm = ((y0 + y1) / 2.0) / sh
            bw, bh = x1 - x0, y1 - y0
            ar = bw / float(max(1, bh))

            # Check explicit tape exclusion rule first!
            ex_rule = match_rule_entry(cx_norm, cy_norm, rules.get("excluded_tapes"))
            if ex_rule:
                ex_id = f"excluded_tape_{slug}_{idx+1:02d}"
                crop = crop_tight_with_pad(rgba, box, pad=6)
                out_p = os.path.join(OUT_DIR, "_excluded_tapes", f"{ex_id}.webp")
                crop.save(out_p, "WEBP", quality=88, method=4)
                excluded_tapes.append({
                    "id": ex_id,
                    "sheet": fname,
                    "src": f"_excluded_tapes/{ex_id}.webp",
                    "reason": ex_rule.get("reason", "Standalone static washi/cellophane tape strip"),
                    "size": f"{bw}x{bh}",
                })
                ex_count += 1
                continue

            # Check explicit frame rule (or all_frames / auto_detect_frames)
            frame_rule = match_rule_entry(cx_norm, cy_norm, rules.get("frames"))
            is_frame = bool(frame_rule) or bool(rules.get("all_frames"))

            crop = crop_tight_with_pad(rgba, box, pad=6)

            # Optional auto-detection for future frame sheets
            if not is_frame and rules.get("auto_detect_frames"):
                _, auto_ops, _ = find_interior_holes_and_cutout(
                    crop,
                    force_opaque=bool(rules.get("force_opaque_cutout")),
                    pale_gray=bool(rules.get("pale_gray_cutout")),
                )
                if auto_ops and bw >= 95 and bh >= 95:
                    is_frame = True

            if is_frame:
                f_count += 1
                item_id = f"frm_{slug}_{f_count:02d}"
                force_op = bool((frame_rule or {}).get("force_opaque_cutout") or rules.get("force_opaque_cutout"))
                pale_gr = bool((frame_rule or {}).get("pale_gray_cutout") or rules.get("pale_gray_cutout"))
                shape_hint = (frame_rule or {}).get("shape")
                sub_cat = (frame_rule or {}).get("subCategory") or rules.get("default_subCategory") or "Ornate & Vintage"
                label = (frame_rule or {}).get("name") or f"{category} Frame {f_count}"

                proc, openings, masks = find_interior_holes_and_cutout(
                    crop, force_opaque=force_op, pale_gray=pale_gr, shape_hint=shape_hint
                )
                proc = resize_max(proc, 680)
                thumb = resize_max(proc, 140)

                rel_src = f"assets/scrapbook/frames/{item_id}.webp"
                rel_thumb = f"assets/scrapbook/thumbs/{item_id}.webp"
                proc.save(os.path.join(ROOT, rel_src), "WEBP", quality=90, method=4)
                thumb.save(os.path.join(ROOT, rel_thumb), "WEBP", quality=82, method=4)

                # Save lightweight opening masks for non-rectangular shapes (oval/circle/heart)
                for oi, op in enumerate(openings):
                    if oi < len(masks) and op["shape"] != "rect":
                        mask_rel = f"assets/scrapbook/frames/masks/{item_id}_m{oi}.webp"
                        m_im = resize_max(masks[oi], 320)
                        # Store white shape with alpha=mask so CSS mask-image / canvas destination-in works natively
                        m_rgba = Image.new("RGBA", m_im.size, (255, 255, 255, 0))
                        m_rgba.putalpha(m_im)
                        m_rgba.save(os.path.join(ROOT, mask_rel), "WEBP", quality=85, method=4)
                        op["maskSrc"] = mask_rel

                if not openings:
                    review_flags.append(f"{item_id} ({fname}): 0 interior openings detected — review manually")
                if rules.get("flag_review"):
                    review_flags.append(f"{item_id} ({fname}): {rules['flag_review']}")

                manifest["frames"].append({
                    "id": item_id,
                    "type": "frame",
                    "name": label,
                    "category": category,
                    "subCategory": sub_cat,
                    "sheet": fname,
                    "src": rel_src,
                    "thumb": rel_thumb,
                    "aspectRatio": round(proc.size[0] / float(max(1, proc.size[1])), 4),
                    "openings": openings,
                })
            else:
                s_count += 1
                item_id = f"stk_{slug}_{s_count:02d}"
                out_im = resize_max(crop, 420)
                thumb = resize_max(out_im, 140)

                rel_src = f"assets/scrapbook/stickers/{item_id}.webp"
                rel_thumb = f"assets/scrapbook/thumbs/{item_id}.webp"
                out_im.save(os.path.join(ROOT, rel_src), "WEBP", quality=88, method=4)
                thumb.save(os.path.join(ROOT, rel_thumb), "WEBP", quality=80, method=4)

                manifest["stickers"].append({
                    "id": item_id,
                    "type": "sticker",
                    "name": f"{category} #{s_count}",
                    "category": category,
                    "sheet": fname,
                    "src": rel_src,
                    "thumb": rel_thumb,
                    "aspectRatio": round(out_im.size[0] / float(max(1, out_im.size[1])), 4),
                })

        sheet_stats.append({
            "group": "Stickers/Frames",
            "sheet": fname,
            "category": category,
            "stickers": s_count,
            "frames": f_count,
            "excluded": ex_count,
        })

    # ------------------------------------------------------------------
    # 2. PROCESS MINI NOTES SHEETS (assets/raw/mini-notes/)
    # ------------------------------------------------------------------
    note_files = sorted(
        p for p in glob.glob(os.path.join(RAW_DIR, "mini-notes", "*.*"))
        if os.path.splitext(p)[1].lower() in (".png", ".jpg", ".jpeg", ".webp")
    )
    NOTE_NAMES_SHAPED = [
        "Pink Spiral Ribbon Note",
        "Botanical Clip Grid Note",
        "Burgundy Ornate Wax Note",
        "Scalloped Ivory Bow Card",
        "Lavender Vintage Postcard",
        "Starry Night Slate Grid",
        "Blush Lace Torn Card",
        "Kraft Shipping Tag",
        "Today Gingham Checklist",
        "Antique Cameo Note",
        "Rose Wax-Seal Envelope",
        "Ruffled Heart Grid Note",
    ]

    for path in note_files:
        fname = os.path.basename(path)
        stem = os.path.splitext(fname)[0]
        slug = slugify(stem)
        low = stem.lower()
        if "label" in low or "struct" in low:
            sub_cat = "Labeled"
        elif "blank" in low or "torn" in low:
            sub_cat = "Blank"
        else:
            sub_cat = "Shaped"

        im = Image.open(path)
        rgba, fg = extract_safe_rgba(im)
        boxes = find_components(fg, dilate_size=5, min_area=600)

        for idx, box in enumerate(boxes):
            item_id = f"note_{slug}_{idx+1:02d}"
            crop = crop_tight_with_pad(rgba, box, pad=6)
            meta = compute_mini_note_meta(crop)
            out_im = resize_max(crop, 680)
            thumb = resize_max(out_im, 140)

            rel_src = f"assets/scrapbook/mini-notes/{item_id}.webp"
            rel_thumb = f"assets/scrapbook/thumbs/{item_id}.webp"
            out_im.save(os.path.join(ROOT, rel_src), "WEBP", quality=90, method=4)
            thumb.save(os.path.join(ROOT, rel_thumb), "WEBP", quality=82, method=4)

            note_name = NOTE_NAMES_SHAPED[idx] if (sub_cat == "Shaped" and idx < len(NOTE_NAMES_SHAPED)) else f"{sub_cat} Note #{idx+1}"
            # Checklist note has a printed "today" header, so give it a tiny extra top margin
            sa = meta["safeArea"]
            if "today" in note_name.lower():
                sa["top"] = max(sa["top"], 26)
            elif "envelope" in note_name.lower():
                sa["top"] = max(sa["top"], 22)
                sa["bottom"] = max(sa["bottom"], 18)
            elif "heart" in note_name.lower():
                sa["top"] = max(sa["top"], 22)
                sa["left"] = max(sa["left"], 18)
                sa["right"] = max(sa["right"], 18)
                sa["bottom"] = max(sa["bottom"], 20)
            elif "tag" in note_name.lower():
                sa["top"] = max(sa["top"], 26)

            manifest["miniNotes"].append({
                "id": item_id,
                "type": "mini_note",
                "name": note_name,
                "category": "Mini Notes",
                "subCategory": sub_cat,
                "sheet": fname,
                "src": rel_src,
                "thumb": rel_thumb,
                "aspectRatio": round(out_im.size[0] / float(max(1, out_im.size[1])), 4),
                "safeArea": sa,
                "defaultTextColor": meta["defaultTextColor"],
            })

        sheet_stats.append({
            "group": "Mini Notes",
            "sheet": fname,
            "category": sub_cat,
            "stickers": len(boxes),
            "frames": 0,
            "excluded": 0,
        })

    # ------------------------------------------------------------------
    # 3. PROCESS WASHI TAPE STRIP SHEETS (assets/raw/washi-tapes/)
    # ------------------------------------------------------------------
    washi_files = sorted(
        p for p in glob.glob(os.path.join(RAW_DIR, "washi-tapes", "*.*"))
        if os.path.splitext(p)[1].lower() in (".png", ".jpg", ".jpeg", ".webp")
    )
    washi_idx = 0
    for path in washi_files:
        fname = os.path.basename(path)
        im = Image.open(path).convert("RGB")
        ww, wh = im.size
        px = im.tobytes()

        row_nonwhite = []
        for y in range(wh):
            c = 0
            off = y * ww * 3
            for x in range(ww):
                r, g, b = px[off + x * 3], px[off + x * 3 + 1], px[off + x * 3 + 2]
                if not (r >= 242 and g >= 242 and b >= 242):
                    c += 1
            row_nonwhite.append(c)

        bands = []
        in_b = False
        y0 = 0
        for y, c in enumerate(row_nonwhite):
            if c > ww * 0.25 and not in_b:
                in_b = True
                y0 = y
            elif c <= ww * 0.25 and in_b:
                in_b = False
                if y - y0 >= 15:
                    bands.append((y0, y))
        if in_b and wh - y0 >= 15:
            bands.append((y0, wh))

        for (by0, by1) in bands:
            washi_idx += 1
            # Find horizontal non-white bounds inside the band, then trim uneven torn ends slightly (4.5%)
            band_crop = im.crop((0, by0, ww, by1))
            bpx = band_crop.tobytes()
            bw, bh = band_crop.size
            col_hits = []
            for x in range(bw):
                c = 0
                for y in range(bh):
                    i = (y * bw + x) * 3
                    r, g, b = bpx[i], bpx[i + 1], bpx[i + 2]
                    if not (r >= 242 and g >= 242 and b >= 242):
                        c += 1
                col_hits.append(c)
            xs = [x for x, c in enumerate(col_hits) if c >= bh * 0.65]
            if xs:
                lx = xs[0] + max(10, int((xs[-1] - xs[0]) * 0.045))
                rx = xs[-1] - max(10, int((xs[-1] - xs[0]) * 0.045))
            else:
                lx, rx = int(bw * 0.08), int(bw * 0.92)
            # Also trim 2px top & bottom white anti-alias halo so vertical edges are razor clean
            ty = min(2, bh // 10)
            by = max(ty + 8, bh - ty)
            tile = band_crop.crop((lx, ty, max(lx + 40, rx), by))

            # Normalize height to 120px preserving crisp pattern aspect ratio
            target_h = 120
            target_w = max(120, int(round(tile.size[0] * (target_h / float(tile.size[1])))))
            tile = tile.resize((target_w, target_h), Image.LANCZOS)

            item_id = f"washi_{washi_idx:02d}"
            rel_src = f"assets/scrapbook/washi-tapes/{item_id}.webp"
            tile.save(os.path.join(ROOT, rel_src), "WEBP", quality=90, method=4)
            swatch = avg_hex_color(tile)

            manifest["washiTapes"].append({
                "id": item_id,
                "type": "washi",
                "name": f"Washi Pattern #{washi_idx:02d}",
                "category": "Washi Tape",
                "sheet": fname,
                "src": rel_src,
                "swatchColor": swatch,
                "aspectRatio": round(target_w / float(target_h), 4),
            })

        sheet_stats.append({
            "group": "Washi Tapes",
            "sheet": fname,
            "category": "Washi Tape",
            "stickers": len(bands),
            "frames": 0,
            "excluded": 0,
        })

    # ------------------------------------------------------------------
    # 4. WRITE MANIFEST.JSON
    # ------------------------------------------------------------------
    manifest_path = os.path.join(OUT_DIR, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    # ------------------------------------------------------------------
    # 5. WRITE VISUAL QA PREVIEW HTML (assets/scrapbook/_slice-preview.html)
    # ------------------------------------------------------------------
    by_cat = {}
    for s in manifest["stickers"]:
        by_cat.setdefault(s["category"], []).append(s)

    def rel_from_out(p):
        return p.replace("assets/scrapbook/", "")

    parts = [
        """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoseLock Scrapbook Asset Slice QA Preview</title>
<style>
  body { font-family: system-ui, -apple-system, sans-serif; background:#FFF6F9; color:#4E2A3A; margin:0; padding:24px; }
  h1 { margin:0 0 6px; font-size:24px; }
  h2 { margin:28px 0 12px; padding-bottom:6px; border-bottom:2px dashed #E5C6D2; font-size:18px; }
  h3 { margin:18px 0 8px; font-size:14px; color:#6B3F52; }
  .summary { display:flex; flex-wrap:wrap; gap:10px; margin:14px 0 22px; }
  .pill { background:#FFFDFB; border:1.5px solid #6B3F52; border-radius:999px; padding:6px 14px; font-weight:700; font-size:13px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(126px, 1fr)); gap:12px; }
  .card { background:#FFFDFB; border:1.5px solid rgba(107,63,82,.25); border-radius:14px; padding:8px; text-align:center; }
  .card img { max-width:100%; max-height:110px; object-fit:contain; display:block; margin:0 auto; }
  .lbl { font-size:10px; margin-top:6px; color:#6B3F52; word-break:break-word; }
  .checker { background-image: linear-gradient(45deg, #333 25%, transparent 25%), linear-gradient(-45deg, #333 25%, transparent 25%), linear-gradient(45deg, transparent 75%, #333 75%), linear-gradient(-45deg, transparent 75%, #333 75%); background-size:16px 16px; background-position:0 0,0 8px,8px -8px,-8px 0; background-color:#bbb; border-radius:10px; padding:10px; display:flex; align-items:center; justify-content:center; min-height:140px; position:relative; }
  .checker img { max-width:100%; max-height:160px; object-fit:contain; }
  .badge { display:inline-block; background:#F48DA9; color:#fff; font-size:10px; font-weight:800; padding:2px 7px; border-radius:999px; margin-top:5px; }
  .note-wrap { position:relative; display:inline-block; max-width:100%; }
  .note-wrap img { display:block; max-width:100%; max-height:180px; }
  .safe-box { position:absolute; border:1.5px dashed #F48DA9; background:rgba(244,141,169,.12); pointer-events:none; box-sizing:border-box; }
  .washi-row { display:flex; align-items:center; gap:12px; margin-bottom:10px; background:#FFFDFB; border:1.5px solid rgba(107,63,82,.2); border-radius:12px; padding:8px 12px; }
  .washi-tile { flex:1; height:38px; background-repeat:repeat-x; background-size:auto 100%; border-radius:4px; box-shadow:0 2px 5px rgba(0,0,0,.08); }
  .swatch { width:20px; height:20px; border-radius:50%; border:1.5px solid #6B3F52; shrink:0; }
</style></head><body>
<h1>RoseLock Scrapbook Asset Slice QA Preview</h1>
"""
    ]
    parts.append(
        f'<div class="summary">'
        f'<span class="pill">Stickers: {len(manifest["stickers"])}</span>'
        f'<span class="pill">Frames: {len(manifest["frames"])}</span>'
        f'<span class="pill">Mini Notes: {len(manifest["miniNotes"])}</span>'
        f'<span class="pill">Washi Tapes: {len(manifest["washiTapes"])}</span>'
        f'<span class="pill">Excluded Tapes: {len(excluded_tapes)}</span>'
        f'</div>'
    )

    # Section 2: Frames on high-contrast checkerboard
    parts.append("<h2>1. Frames (High-Contrast Checkerboard — Verify Cutout Openings)</h2><div class='grid' style='grid-template-columns:repeat(auto-fill,minmax(190px,1fr))'>")
    for fr in manifest["frames"]:
        ops_str = ", ".join(o["shape"] for o in fr["openings"]) if fr["openings"] else "NONE"
        parts.append(
            f"<div class='card'><div class='checker'><img src='{html.escape(rel_from_out(fr['src']))}' alt=''/></div>"
            f"<div class='badge'>openings: {len(fr['openings'])} ({html.escape(ops_str)})</div>"
            f"<div class='lbl'><b>{html.escape(fr['name'])}</b><br>{html.escape(fr['id'])} · {html.escape(fr['subCategory'])}</div></div>"
        )
    parts.append("</div>")

    # Section 3: Excluded Tapes
    parts.append("<h2>2. Excluded (Tape Strips — Not in Stickers Tab)</h2><div class='grid'>")
    for ex in excluded_tapes:
        parts.append(
            f"<div class='card'><img src='{html.escape(ex['src'])}' alt=''/>"
            f"<div class='lbl'><b>{html.escape(ex['id'])}</b><br>{html.escape(ex['reason'])}</div></div>"
        )
    parts.append("</div>")

    # Section 4: Mini Notes with safeArea & defaultTextColor
    parts.append("<h2>3. Mini Notes (Safe Area Box + Auto Default Text Color)</h2><div class='grid' style='grid-template-columns:repeat(auto-fill,minmax(185px,1fr))'>")
    for mn in manifest["miniNotes"]:
        sa = mn["safeArea"]
        parts.append(
            f"<div class='card'><div class='note-wrap'><img src='{html.escape(rel_from_out(mn['src']))}' alt=''/>"
            f"<div class='safe-box' style='top:{sa['top']}%;right:{sa['right']}%;bottom:{sa['bottom']}%;left:{sa['left']}%;'></div></div>"
            f"<div class='lbl'><b>{html.escape(mn['name'])}</b><br>ink: <span style='display:inline-block;width:10px;height:10px;border-radius:50%;border:1px solid #6B3F52;background:{mn['defaultTextColor']};vertical-align:middle;'></span> {mn['defaultTextColor']} · safe {sa['top']}/{sa['right']}/{sa['bottom']}/{sa['left']}%</div></div>"
        )
    parts.append("</div>")

    # Section 5: Washi Tapes tiled repeat-x
    parts.append("<h2>4. Washi Tapes (Seamless repeat-x Verification)</h2>")
    for wt in manifest["washiTapes"]:
        parts.append(
            f"<div class='washi-row'><span style='width:84px;font-weight:700;font-size:12px;'>{html.escape(wt['id'])}</span>"
            f"<span class='swatch' style='background:{wt['swatchColor']}'></span>"
            f"<div class='washi-tile' style='background-image:url(\"{html.escape(rel_from_out(wt['src']))}\")'></div></div>"
        )

    # Section 1: Stickers grouped by theme
    parts.append("<h2>5. Stickers Grouped by Theme (No Frames, No Washi Strips)</h2>")
    for cat in sorted(by_cat.keys()):
        items = by_cat[cat]
        parts.append(f"<h3>{html.escape(cat)} ({len(items)})</h3><div class='grid'>")
        for s in items:
            parts.append(
                f"<div class='card'><img src='{html.escape(rel_from_out(s['thumb']))}' loading='lazy' alt=''/>"
                f"<div class='lbl'>{html.escape(s['id'])}</div></div>"
            )
        parts.append("</div>")

    parts.append("</body></html>")
    with open(os.path.join(OUT_DIR, "_slice-preview.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(parts))

    # Print clean summary report
    print("=== SCRAPBOOK ASSET SLICING COMPLETE ===")
    for row in sheet_stats:
        print(f"  [{row['group']:15s}] {row['sheet']:32s} ({row['category']:12s}) -> items={row['stickers']:2d} frames={row['frames']:2d} excluded={row['excluded']:2d}")
    print(f"\nTOTALS: Stickers={len(manifest['stickers'])}, Frames={len(manifest['frames'])}, MiniNotes={len(manifest['miniNotes'])}, WashiTapes={len(manifest['washiTapes'])}, ExcludedTapes={len(excluded_tapes)}")
    if excluded_tapes:
        print("\nEXCLUDED TAPE STRIPS (_excluded_tapes/):")
        for ex in excluded_tapes:
            print(f"  - {ex['id']} ({ex['sheet']}): {ex['reason']}")
    print("\nFRAMES DETECTED:")
    for fr in manifest["frames"]:
        print(f"  - {fr['id']} [{fr['subCategory']}] openings={len(fr['openings'])} {[(o['shape'], o['w'], o['h']) for o in fr['openings']]}")
    if review_flags:
        print("\nREVIEW FLAGS:")
        for fl in review_flags:
            print("  !", fl)


if __name__ == "__main__":
    main()
