# -*- coding: utf-8 -*-
"""Chizma xizmati (AutoCAD uchun .dxf).

Detal so'z bilan tasvirlanadi -> tizim 3D tuzilmani (box/silindr qo'shish va kesish) JSON qilib beradi ->
bu modul uni voksellarga aylantirib, 3 ta ko'rinishni (old, ust, chap) hisoblaydi, ko'rinadigan va
ko'rinmas (punktir) chiziqlarni ajratadi, o'qlar, o'lchamlar, GOST ramka va shtamp qo'shib .dxf + .png beradi.
Tashqi kutubxona kerak emas (numpy, matplotlib bor).
"""
import io
import logging
import math
import re

import numpy as np

log = logging.getLogger("chizma")

MAXDIM = 400.0


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _pair(v):
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        a, b = _f(v[0]), _f(v[1])
        return (min(a, b), max(a, b))
    return None


# ------------------------------------------------------------------ spetsifikatsiya
def clean_spec(spec):
    """Tizim bergan JSON'ni tozalab, aniq ops ro'yxatini qaytaradi."""
    ops = []
    for o in (spec.get("ops") or [])[:30]:
        if not isinstance(o, dict):
            continue
        op = "cut" if str(o.get("op", "add")).lower().startswith("cut") else "add"
        sh = str(o.get("shape", "box")).lower()
        if sh.startswith("cyl"):
            ax = str(o.get("axis", "z")).lower()[:1]
            c = o.get("c")
            rng = _pair(o.get("range"))
            r = _f(o.get("r"))
            if ax not in "xyz" or not (isinstance(c, list) and len(c) >= 2) or not rng or r <= 0:
                continue
            ops.append({"op": op, "shape": "cyl", "axis": ax, "c": [_f(c[0]), _f(c[1])], "r": r, "range": rng})
        else:
            x, y, z = _pair(o.get("x")), _pair(o.get("y")), _pair(o.get("z"))
            if not (x and y and z) or x[1] - x[0] <= 0 or y[1] - y[0] <= 0 or z[1] - z[0] <= 0:
                continue
            ops.append({"op": op, "shape": "box", "x": x, "y": y, "z": z})
    # birinchi "add" bo'lishi kerak
    if not any(o["op"] == "add" for o in ops):
        raise ValueError("Detal shakli tuzilmadi")
    return ops


def _extent(o):
    if o["shape"] == "box":
        return o["x"], o["y"], o["z"]
    ax, (a, b), r, (t0, t1) = o["axis"], o["c"], o["r"], o["range"]
    if ax == "z":
        return (a - r, a + r), (b - r, b + r), (t0, t1)
    if ax == "x":
        return (t0, t1), (a - r, a + r), (b - r, b + r)
    return (a - r, a + r), (t0, t1), (b - r, b + r)


def normalize(ops):
    """Hamma "add" larning minimumini (0,0,0) ga ko'chiradi, o'lchamlarni cheklaydi."""
    adds = [_extent(o) for o in ops if o["op"] == "add"]
    mn = [min(e[i][0] for e in adds) for i in range(3)]
    mx = [max(e[i][1] for e in adds) for i in range(3)]
    size = [mx[i] - mn[i] for i in range(3)]
    if max(size) > MAXDIM or min(size) <= 0:
        raise ValueError("Detal o'lchami noto'g'ri")
    out = []
    for o in ops:
        n = dict(o)
        if o["shape"] == "box":
            n["x"] = (o["x"][0] - mn[0], o["x"][1] - mn[0])
            n["y"] = (o["y"][0] - mn[1], o["y"][1] - mn[1])
            n["z"] = (o["z"][0] - mn[2], o["z"][1] - mn[2])
        else:
            ax = o["axis"]
            a, b = o["c"]
            if ax == "z":
                n["c"] = [a - mn[0], b - mn[1]]
                n["range"] = (o["range"][0] - mn[2], o["range"][1] - mn[2])
            elif ax == "x":
                n["c"] = [a - mn[1], b - mn[2]]
                n["range"] = (o["range"][0] - mn[0], o["range"][1] - mn[0])
            else:
                n["c"] = [a - mn[0], b - mn[2]]
                n["range"] = (o["range"][0] - mn[1], o["range"][1] - mn[1])
        out.append(n)
    return out, size


def voxelize(ops, size, maxdim=220):
    W, D, H = size
    s = max(size) / float(maxdim)
    nx, ny, nz = [max(2, int(math.ceil(v / s))) for v in size]
    xs = ((np.arange(nx) + 0.5) * s)[:, None, None]
    ys = ((np.arange(ny) + 0.5) * s)[None, :, None]
    zs = ((np.arange(nz) + 0.5) * s)[None, None, :]
    V = np.zeros((nx, ny, nz), dtype=bool)
    for o in ops:
        if o["shape"] == "box":
            m = ((xs >= o["x"][0]) & (xs <= o["x"][1]) & (ys >= o["y"][0]) & (ys <= o["y"][1]) &
                 (zs >= o["z"][0]) & (zs <= o["z"][1]))
        else:
            a, b = o["c"]
            t0, t1 = o["range"]
            r2 = o["r"] ** 2
            if o["axis"] == "z":
                m = (((xs - a) ** 2 + (ys - b) ** 2) <= r2) & (zs >= t0) & (zs <= t1)
            elif o["axis"] == "x":
                m = (((ys - a) ** 2 + (zs - b) ** 2) <= r2) & (xs >= t0) & (xs <= t1)
            else:
                m = (((xs - a) ** 2 + (zs - b) ** 2) <= r2) & (ys >= t0) & (ys <= t1)
        if o["op"] == "add":
            V = V | m
        else:
            V = V & ~m
    if V.sum() < 10:
        raise ValueError("Detal bo'sh chiqdi")
    return V, s


# ------------------------------------------------------------------ ko'rinishlar
def _view_array(V, name):
    """(U, V, chuqurlik) massiv: u - gorizontal (o'ngga), v - vertikal (yuqoriga), chuqurlik - kuzatuvchidan uzoqlashadi."""
    if name == "front":      # y bo'ylab qaraymiz: u=x, v=z
        return V
    if name == "top":        # yuqoridan: u=x, v=y (oldi pastda), chuqurlik = z teskari
        return V[:, :, ::-1].transpose(0, 1, 2)
    # chap: x bo'ylab, u = -y (oldi o'ngda), v=z, chuqurlik=x
    return V.transpose(1, 2, 0)[::-1]


def _depth_axis_fix(name, A):
    if name == "front":
        # A[x, y, z] -> [u=x, v=z, depth=y]
        return A.transpose(0, 2, 1)
    if name == "top":
        # A[x, y, zrev] -> [u=x, v=y, depth=zrev]
        return A
    # A[yrev, z, x] -> [u, v=z, depth=x]
    return A


def _jumps(Dp, axis, thr):
    big_v = 10 ** 6
    d = np.abs(np.diff(Dp, axis=axis))
    big = d >= big_v // 2
    small = (d >= thr) & ~big
    pad = [(0, 0), (0, 0)]
    pad[axis] = (1, 1)
    dd = np.pad(d, pad, constant_values=0)
    n = d.shape[axis]
    sl = [slice(None), slice(None)]
    sl[axis] = slice(0, n)
    prev = dd[tuple(sl)]
    sl[axis] = slice(2, n + 2)
    nxt = dd[tuple(sl)]
    ok_p = (prev < thr) | (prev >= big_v // 2)
    ok_n = (nxt < thr) | (nxt >= big_v // 2)
    return big | (small & ok_p & ok_n)


def _edges(D, thr):
    """D: (U,V) chuqurlik xaritasi. Qaytaradi: vertikal (U+1,V) va gorizontal (U,V+1) chegara massivlari.
    Egri sirt (silindr yon tomoni) hosil qiladigan zinapoya sakrashlari chiziq hisoblanmaydi."""
    Dp = np.pad(D.astype(np.int64), 1, constant_values=10 ** 6)
    dv = _jumps(Dp, 0, thr)[:, 1:-1]
    dh = _jumps(Dp, 1, thr)[1:-1, :]
    return dv, dh


def _mask_edges(M):
    Mp = np.pad(M, 1, constant_values=False)
    return (Mp[1:, 1:-1] != Mp[:-1, 1:-1]), (Mp[1:-1, 1:] != Mp[1:-1, :-1])


def view_edges(V, name, s):
    A = _depth_axis_fix(name, _view_array(V, name))
    U, Vv, Dp = A.shape
    has = A.any(2)
    first = np.argmax(A, 2)
    last = Dp - 1 - np.argmax(A[:, :, ::-1], 2)
    cnt = A.sum(2)
    big = 10 ** 6
    df = np.where(has, first, big)
    db = np.where(has, last, big)
    thr = max(2, int(math.ceil(0.8 / s)))
    fv, fh = _edges(df, thr)
    bv, bh = _edges(db, thr)
    gap = has & ((last - first + 1) > cnt)
    gv, gh = _mask_edges(gap)
    hv = (bv | gv) & ~fv
    hh = (bh | gh) & ~fh
    return (fv, fh), (hv, hh), (U, Vv)


def _chains(ev, eh):
    """Chegara kataklaridan polilaynlar (zanjirlar) yig'adi. Qaytaradi [(nuqtalar, yopiq_mi)]."""
    adj = {}

    def add(a, b):
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)

    xs, ys = np.nonzero(ev)
    for x, y in zip(xs.tolist(), ys.tolist()):
        add((x, y), (x, y + 1))
    xs, ys = np.nonzero(eh)
    for x, y in zip(xs.tolist(), ys.tolist()):
        add((x, y), (x + 1, y))
    seen = set()
    out = []

    def key(a, b):
        return (a, b) if a < b else (b, a)

    def walk(start, nxt):
        pts = [start]
        prev, cur = start, nxt
        seen.add(key(prev, cur))
        while True:
            pts.append(cur)
            if len(adj[cur]) != 2 or cur == start:
                break
            n = [q for q in adj[cur] if q != prev]
            if not n:
                break
            nx_ = n[0]
            if key(cur, nx_) in seen:
                break
            seen.add(key(cur, nx_))
            prev, cur = cur, nx_
        return pts

    for v0, nb in adj.items():
        if len(nb) != 2:
            for n in nb:
                if key(v0, n) not in seen:
                    out.append((walk(v0, n), False))
    for v0, nb in adj.items():
        for n in nb:
            if key(v0, n) not in seen:
                pts = walk(v0, n)
                out.append((pts, pts[0] == pts[-1]))
    return out


def _simplify(pts, closed, eps):
    import cv2
    a = np.array(pts[:-1] if closed and len(pts) > 1 and pts[0] == pts[-1] else pts, dtype=np.int32).reshape(-1, 1, 2)
    if len(a) < 3:
        return [tuple(p) for p in np.array(pts)]
    r = cv2.approxPolyDP(a, eps, closed).reshape(-1, 2)
    r = [(int(p[0]), int(p[1])) for p in r]
    if closed:
        r.append(r[0])
    return r


def _as_circle(pts, closed, s):
    if not closed or len(pts) < 14:
        return None
    a = np.array(pts[:-1], dtype=float)
    cx, cy = (a[:, 0].min() + a[:, 0].max()) / 2.0, (a[:, 1].min() + a[:, 1].max()) / 2.0
    w, h = a[:, 0].max() - a[:, 0].min(), a[:, 1].max() - a[:, 1].min()
    if w < 4 or abs(w - h) > 0.08 * w + 1.5:
        return None
    d = np.hypot(a[:, 0] - cx, a[:, 1] - cy)
    r = float(d.mean())
    if d.std() > 0.035 * r + 0.5:
        return None
    return (cx, cy, r)


def vectorize(ev, eh, s):
    """-> (chiziq_zanjirlari, doiralar) voksel koordinatalarida."""
    polys, circles = [], []
    for pts, closed in _chains(ev, eh):
        c = _as_circle(pts, closed, s)
        if c:
            circles.append(c)
            continue
        sp = _simplify(pts, closed, 0.9)
        if len(sp) >= 2:
            polys.append((sp, closed))
    return polys, circles


# ------------------------------------------------------------------ chizma elementlari
class Sheet:
    """Qog'oz koordinatalarida (mm) elementlar ro'yxati."""

    def __init__(self):
        self.items = []
        self.SW, self.SH = 297.0, 210.0

    def line(self, x1, y1, x2, y2, layer="ingichka"):
        self.items.append(("line", layer, x1, y1, x2, y2))

    def poly(self, pts, closed, layer="kontur"):
        self.items.append(("poly", layer, list(pts), closed))

    def circle(self, cx, cy, r, layer="kontur"):
        self.items.append(("circle", layer, cx, cy, r))

    def text(self, x, y, h, s, align="l", layer="matn", rot=0):
        self.items.append(("text", layer, x, y, h, s, align, rot))

    def arrow(self, x, y, dx, dy, layer="olcham"):
        """(x,y) uchli o'q, (dx,dy) - yo'nalish (birlik)."""
        L, Wd = 2.5, 0.45
        bx, by = x - dx * L, y - dy * L
        px, py = -dy, dx
        self.items.append(("solid", layer, x, y, bx + px * Wd, by + py * Wd, bx - px * Wd, by - py * Wd))


LAYERS = {  # nom: (rang, chiziq turi)
    "kontur": (7, "CONTINUOUS"), "yashirin": (4, "DASHED"), "o'q": (1, "CENTER"), "ingichka": (3, "CONTINUOUS"),
    "olcham": (3, "CONTINUOUS"), "matn": (2, "CONTINUOUS"), "ramka": (7, "CONTINUOUS"),
}
LAYERS = {re.sub(r"[^A-Za-z0-9_]", "_", k): v for k, v in LAYERS.items()}


def _ln(layer):
    return re.sub(r"[^A-Za-z0-9_]", "_", layer)


def _fmt(v):
    v = round(float(v) * 2) / 2.0
    return ("%d" % v) if abs(v - round(v)) < 1e-9 else ("%.1f" % v)


def dim_h(sh, x1, x2, y_from, y_dim, txt):
    for x in (x1, x2):
        sg = 1 if y_dim < y_from else -1
        sh.line(x, y_from - sg * 1.0, x, y_dim - sg * 1.5)
    sh.line(x1, y_dim, x2, y_dim)
    sh.arrow(x1, y_dim, 1, 0)
    sh.arrow(x2, y_dim, -1, 0)
    sh.text((x1 + x2) / 2.0, y_dim + 0.9, 3.5, txt, "c", "olcham")


def dim_v(sh, y1, y2, x_from, x_dim, txt):
    for y in (y1, y2):
        sg = 1 if x_dim > x_from else -1
        sh.line(x_from + sg * 1.0, y, x_dim + sg * 1.5, y)
    sh.line(x_dim, y1, x_dim, y2)
    sh.arrow(x_dim, y1, 0, 1)
    sh.arrow(x_dim, y2, 0, -1)
    sh.text(x_dim - 0.9, (y1 + y2) / 2.0, 3.5, txt, "c", "olcham", rot=90)


def _ascii(t):
    t = str(t or "")
    for a, b in (("ʻ", "'"), ("ʼ", "'"), ("‘", "'"), ("’", "'"), ("`", "'"), ("Ø", "%%c"), ("ø", "%%c"), ("°", "%%d"),
                 ("±", "%%p"), ("–", "-"), ("—", "-"), ("×", "x")):
        t = t.replace(a, b)
    t = t.encode("ascii", "ignore").decode("ascii")
    return t.strip()


_LIB = None


def _lib():
    global _LIB
    if _LIB is None:
        import json
        import os
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "shtamp_lib.json"), encoding="utf-8") as f:
                _LIB = json.load(f)
        except Exception:  # noqa: BLE001
            log.warning("Shtamp kutubxonasi o'qilmadi", exc_info=True)
            _LIB = {}
    return _LIB


# Rus (kirill) to'plamida yetishmagan yozuvlar (lotin to'plamidagi kabi joylashadi)
_RU_EXTRA = [(110.5, 37.5, "Изм."), (115.5, 32.5, "Разраб."), (115.5, 22.5, "Пров.")]


def frame(sh, title, scale_txt, SW=297.0, SH=210.0, lang="uz"):
    """GOST ramka + 1-shakl shtamp (185x55). Shtamp foydalanuvchining AutoCAD kutubxonasidan olingan."""
    dx = SW - 297.0
    sh.poly([(0, 0), (SW, 0), (SW, SH), (0, SH)], True, "ingichka")
    sh.poly([(20, 5), (SW - 5, 5), (SW - 5, SH - 5), (20, SH - 5)], True, "ramka")
    lib = _lib().get("ru" if lang == "ru" else "uz")
    if not lib:
        sh.poly([(SW - 190, 5), (SW - 5, 5), (SW - 5, 60), (SW - 190, 60)], True, "ramka")
        sh.text(SW - 100, 34, 6, title[:30], "c", "matn")
        return
    for x1, y1, x2, y2 in lib["lines"]:
        sh.line(x1 + dx, y1, x2 + dx, y2, "ingichka")
    sh.poly([(x + dx, y) for x, y in lib["outer"]], False, "ramka")
    for t in lib["texts"]:
        sh.text(t["x"] + dx, t["y"] - t["h"] * 0.35, t["h"], t["s"], "c", "matn")
    if lang == "ru":
        for x, y, tx in _RU_EXTRA:
            sh.text(x + dx, y - 0.9, 2.5, tx, "c", "matn")
    t = (title or "Detal").strip()
    h = 5.0 if len(t) <= 22 else (4.0 if len(t) <= 28 else 3.2)
    sh.text(207 + dx, 32.5 - h * 0.35, h, t[:40], "c", "matn")
    sh.text(282 + dx, 32.5 - 1.2, 3.5, scale_txt, "c", "matn")
    sh.text(251.9 + dx, 12.5 - 1.2, 3.5, "1", "c", "matn")
    sh.text(276.9 + dx, 12.5 - 1.2, 3.5, "1", "c", "matn")


# ------------------------------------------------------------------ 3 ko'rinish chizmasi
SCALES = [5, 4, 2.5, 2, 1.5, 1, 0.75, 0.5, 0.4, 0.25, 0.2, 0.1]
SC_TXT = {5: "5:1", 4: "4:1", 2.5: "2.5:1", 2: "2:1", 1.5: "1.5:1", 1: "1:1", 0.75: "3:4", 0.5: "1:2", 0.4: "1:2.5",
          0.25: "1:4", 0.2: "1:5", 0.1: "1:10"}


def _cands(ops, axis_idx):
    """(chegaralar, markazlar): berilgan o'q (0=x,1=y,2=z) bo'yicha spetsifikatsiyadan qiymatlar (mm)."""
    edges, centers = set(), set()
    for o in ops:
        if o["shape"] == "box":
            edges.update(_extent(o)[axis_idx])
        else:
            ax = "xyz".index(o["axis"])
            if ax == axis_idx:
                continue
            others = [i for i in range(3) if i != ax]
            centers.add(o["c"][others.index(axis_idx)])
    return sorted(edges), sorted(centers)


def _chain_vals(cands, total, has_edge):
    edges, centers = cands
    vals = {0.0, float(total)}
    for c in edges:
        if 0.4 < c < total - 0.4 and has_edge(c):
            vals.add(round(c, 2))
    for c in centers:
        if 0.4 < c < total - 0.4:
            vals.add(round(c, 2))
    vs = sorted(vals)
    merged = [vs[0]]
    for v in vs[1:]:
        if v - merged[-1] >= 1.5:
            merged.append(v)
    merged[-1] = vs[-1]
    if len(merged) > 8:
        return [0.0, float(total)]
    return merged


def _circle_overlay(ev, eh, cu, cv, R):
    """(cu,cv,R voksel birligida). Aylana chegaralari yetarli darajada ko'rinsa True va aylana halqasini o'chiradi."""
    U1, V = ev.shape
    U, V1 = eh.shape
    M = np.zeros((U + 3, V + 3), dtype=bool)
    xs, ys = np.nonzero(ev)
    M[xs, ys] = True; M[xs, ys + 1] = True
    xs, ys = np.nonzero(eh)
    M[xs, ys] = True; M[xs + 1, ys] = True
    ang = np.linspace(0, 2 * math.pi, 96, endpoint=False)
    hit = 0
    for a in ang:
        px, py = int(round(cu + R * math.cos(a))), int(round(cv + R * math.sin(a)))
        if px < 1 or py < 1 or px >= M.shape[0] - 1 or py >= M.shape[1] - 1:
            continue
        if M[px - 1:px + 2, py - 1:py + 2].any():
            hit += 1
    if hit < 0.93 * len(ang):
        return False
    xs, ys = np.nonzero(ev)
    d = np.hypot(xs - cu, ys + 0.5 - cv)
    k = np.abs(d - R) <= 1.7
    ev[xs[k], ys[k]] = False
    xs, ys = np.nonzero(eh)
    d = np.hypot(xs + 0.5 - cu, ys - cv)
    k = np.abs(d - R) <= 1.7
    eh[xs[k], ys[k]] = False
    return True


def _axis_circles(ops, D, view):
    """Ko'rinish o'qi bo'ylab yo'nalgan silindrlar: (u, v, r) mm."""
    out = []
    for o in ops:
        if o["shape"] != "cyl":
            continue
        a, b = o["c"]
        if view == "front" and o["axis"] == "y":
            out.append((a, b, o["r"]))
        elif view == "top" and o["axis"] == "z":
            out.append((a, b, o["r"]))
        elif view == "left" and o["axis"] == "x":
            out.append((D - a, b, o["r"]))
    return out


def _fit_scale(W, D, H, SW, SH):
    X0, X1, Y0, Y1 = 25.0, SW - 7.0, 67.0, SH - 9.0
    padL, Gx, Gy = 24.0, 32.0, 34.0
    for c in SCALES:
        wneed = padL + W * c + Gx + D * c + 4
        hneed = H * c + Gy + D * c + 8
        if wneed <= X1 - X0 and hneed <= Y1 - Y0:
            return c, (X0, X1, Y0, Y1)
    return SCALES[-1], (X0, X1, Y0, Y1)


def draw_part(ops, size, title="Detal", lang="uz"):
    W, D, H = size
    V, s = voxelize(ops, size)
    vw = {n: view_edges(V, n, s) for n in ("front", "top", "left")}

    SW, SH = 297.0, 210.0
    sc, (X0, X1, Y0, Y1) = _fit_scale(W, D, H, SW, SH)
    if sc < 1:
        sc3, box3 = _fit_scale(W, D, H, 420.0, 297.0)
        if sc3 > sc:
            SW, SH, sc, (X0, X1, Y0, Y1) = 420.0, 297.0, sc3, box3
    padL, Gx, Gy = 24.0, 32.0, 34.0
    totw = padL + W * sc + Gx + D * sc
    ox = X0 + max(0.0, (X1 - X0 - totw) / 2.0) + padL
    fy = Y1 - 6 - H * sc                         # old ko'rinish pastki chegarasi
    ty = fy - Gy - D * sc                        # ust ko'rinish pastki chegarasi
    lx = ox + W * sc + Gx                        # chap ko'rinish chap chegarasi
    org = {"front": (ox, fy), "top": (ox, ty), "left": (lx, fy)}
    sh = Sheet()
    sh.SW, sh.SH = SW, SH

    def P(name, u, v):  # mm (ko'rinish koordinatalari) -> qog'oz
        return org[name][0] + u * sc, org[name][1] + v * sc

    for name in ("front", "top", "left"):
        (fv, fh), (hv, hh), _ = vw[name]
        for (ev, eh), layer in (((hv.copy(), hh.copy()), "yashirin"), ((fv.copy(), fh.copy()), "kontur")):
            for cu, cv_, rr_ in _axis_circles(ops, D, name):
                if _circle_overlay(ev, eh, cu / s, cv_ / s, rr_ / s):
                    px, py = P(name, cu, cv_)
                    sh.circle(px, py, rr_ * sc, layer)
            polys, circles = vectorize(ev, eh, s)
            for pts, closed in polys:
                pp = [P(name, x * s, y * s) for x, y in pts]
                if layer == "yashirin":
                    for a, b in zip(pp[:-1], pp[1:]):
                        sh.line(a[0], a[1], b[0], b[1], "yashirin")
                else:
                    sh.poly(pp, closed, "kontur")
            for cx, cy, r in circles:
                px, py = P(name, cx * s, cy * s)
                if layer == "yashirin":
                    sh.circle(px, py, r * s * sc, "yashirin")
                else:
                    sh.circle(px, py, r * s * sc, "kontur")

    # o'q chiziqlari va teshik o'lchamlari
    ext = 3.0 * 1.0
    done_d = set()
    for o in ops:
        if o["shape"] != "cyl":
            continue
        ax, (a, b), r, (t0, t1) = o["axis"], o["c"], o["r"], o["range"]
        t0, t1 = max(t0, 0), t1
        if ax == "z":
            t1 = min(t1, H); cross = ("top", a, b); lines = [("front", a, 0, a, H), ("left", D - b, 0, D - b, H)]
        elif ax == "x":
            t1 = min(t1, W); cross = ("left", D - a, b); lines = [("front", 0, b, W, b), ("top", 0, a, W, a)]
        else:
            t1 = min(t1, D); cross = ("front", a, b); lines = [("top", a, 0, a, D), ("left", 0, b, D, b)]
        vn, cu, cv_ = cross
        rr = r * sc
        px, py = P(vn, cu, cv_)
        e = rr + 3
        sh.line(px - e, py, px + e, py, "o'q")
        sh.line(px, py - e, px, py + e, "o'q")
        for nm, u1, v1, u2, v2 in lines:
            d = math.hypot(u2 - u1, v2 - v1)
            ux, uy = ((u2 - u1) / d, (v2 - v1) / d) if d else (0, 0)
            p1 = P(nm, u1 - ux * ext / sc, v1 - uy * ext / sc)
            p2 = P(nm, u2 + ux * ext / sc, v2 + uy * ext / sc)
            sh.line(p1[0], p1[1], p2[0], p2[1], "o'q")
        k = (vn, round(r, 2), round(cu, 1), round(cv_, 1))
        if k not in done_d:
            done_d.add(k)
            ang = math.radians(45)
            sx, sy = px + rr * math.cos(ang), py + rr * math.sin(ang)
            ex, ey = sx + 7, sy + 7
            sh.line(sx, sy, ex, ey, "olcham")
            sh.line(ex, ey, ex + 9, ey, "olcham")
            sh.arrow(sx, sy, -math.cos(ang), -math.sin(ang))
            sh.text(ex + 0.8, ey + 0.8, 3.5, "%%c" + _fmt(2 * r), "l", "olcham")

    # o'lchamlar: old ko'rinish (x zanjiri, z zanjiri), ust (y zanjiri)
    fvv, _fhh = vw["front"][0]
    tvv, thh = vw["top"][0]

    def has_x(c):
        xi = int(round(c / s))
        return bool(fvv[max(0, xi - 1):xi + 2, :].any())

    def has_z(c):
        zi = int(round(c / s))
        return bool(_fhh[:, max(0, zi - 1):zi + 2].any())

    def has_y(c):
        yi = int(round(c / s))
        return bool(thh[:, max(0, yi - 1):yi + 2].any())

    xs_ = _chain_vals(_cands(ops, 0), W, has_x)
    zs_ = _chain_vals(_cands(ops, 2), H, has_z)
    ys_ = _chain_vals(_cands(ops, 1), D, has_y)
    xb = org["front"]
    if len(xs_) > 2:
        for a, b in zip(xs_[:-1], xs_[1:]):
            dim_h(sh, xb[0] + a * sc, xb[0] + b * sc, xb[1], xb[1] - 8, _fmt(b - a))
        dim_h(sh, xb[0], xb[0] + W * sc, xb[1], xb[1] - 16, _fmt(W))
    else:
        dim_h(sh, xb[0], xb[0] + W * sc, xb[1], xb[1] - 9, _fmt(W))
    if len(zs_) > 2:
        for a, b in zip(zs_[:-1], zs_[1:]):
            dim_v(sh, xb[1] + a * sc, xb[1] + b * sc, xb[0], xb[0] - 8, _fmt(b - a))
        dim_v(sh, xb[1], xb[1] + H * sc, xb[0], xb[0] - 16, _fmt(H))
    else:
        dim_v(sh, xb[1], xb[1] + H * sc, xb[0], xb[0] - 9, _fmt(H))
    tb = org["top"]
    xr = tb[0] + W * sc
    if len(ys_) > 2:
        for a, b in zip(ys_[:-1], ys_[1:]):
            dim_v(sh, tb[1] + a * sc, tb[1] + b * sc, xr, xr + 8, _fmt(b - a))
        dim_v(sh, tb[1], tb[1] + D * sc, xr, xr + 16, _fmt(D))
    else:
        dim_v(sh, tb[1], tb[1] + D * sc, xr, xr + 9, _fmt(D))

    frame(sh, title, SC_TXT.get(sc, "1:1"), SW, SH, lang)
    return sh


# ------------------------------------------------------------------ DXF (R12)
def _dxf_text(t):
    """DXF uchun: ASCII + yagona \\U+XXXX belgilari (har qanday AutoCAD versiyasida ishlaydi)."""
    t = str(t or "")
    for a, b in (("ʻ", "'"), ("ʼ", "'"), ("‘", "'"), ("’", "'"), ("`", "'"), ("Ø", "%%c"), ("ø", "%%c"), ("°", "%%d"), ("±", "%%p")):
        t = t.replace(a, b)
    return "".join(ch if ord(ch) < 128 else "\\U+%04X" % ord(ch) for ch in t).strip()


def to_dxf(sh):
    L = []

    def g(code, val):
        L.append("%d\n%s" % (code, val))

    g(0, "SECTION"); g(2, "HEADER"); g(9, "$ACADVER"); g(1, "AC1009"); g(9, "$LTSCALE"); g(40, "1.0"); g(0, "ENDSEC")
    g(0, "SECTION"); g(2, "TABLES")
    g(0, "TABLE"); g(2, "LTYPE"); g(70, 3)
    g(0, "LTYPE"); g(2, "CONTINUOUS"); g(70, 0); g(3, "Solid line"); g(72, 65); g(73, 0); g(40, "0.0")
    g(0, "LTYPE"); g(2, "DASHED"); g(70, 0); g(3, "Dashed"); g(72, 65); g(73, 2); g(40, "6.0"); g(49, "4.0"); g(49, "-2.0")
    g(0, "LTYPE"); g(2, "CENTER"); g(70, 0); g(3, "Center"); g(72, 65); g(73, 4); g(40, "17.0")
    g(49, "10.0"); g(49, "-2.5"); g(49, "2.0"); g(49, "-2.5")
    g(0, "ENDTAB")
    g(0, "TABLE"); g(2, "LAYER"); g(70, len(LAYERS))
    for nm, (col, lt) in LAYERS.items():
        g(0, "LAYER"); g(2, nm); g(70, 0); g(62, col); g(6, lt)
    g(0, "ENDTAB")
    g(0, "TABLE"); g(2, "STYLE"); g(70, 1)
    g(0, "STYLE"); g(2, "STANDARD"); g(70, 0); g(40, "0.0"); g(41, "1.0"); g(50, "0.0"); g(71, 0); g(42, "2.5"); g(3, "txt"); g(4, "")
    g(0, "ENDTAB")
    g(0, "ENDSEC")
    g(0, "SECTION"); g(2, "ENTITIES")
    W_THICK = 0.6
    for it in sh.items:
        k, layer = it[0], _ln(it[1])
        if k == "line":
            _, _, x1, y1, x2, y2 = it
            g(0, "LINE"); g(8, layer); g(10, "%.3f" % x1); g(20, "%.3f" % y1); g(30, "0.0")
            g(11, "%.3f" % x2); g(21, "%.3f" % y2); g(31, "0.0")
        elif k == "poly":
            _, _, pts, closed = it
            thick = it[1] in ("kontur", "ramka")
            w = W_THICK if it[1] == "kontur" else (0.8 if it[1] == "ramka" else 0.0)
            g(0, "POLYLINE"); g(8, layer); g(66, 1); g(70, 1 if closed else 0)
            if w:
                g(40, w); g(41, w)
            for x, y in pts[:-1] if closed and pts[0] == pts[-1] else pts:
                g(0, "VERTEX"); g(8, layer); g(10, "%.3f" % x); g(20, "%.3f" % y); g(30, "0.0")
            g(0, "SEQEND"); g(8, layer)
        elif k == "circle":
            _, _, cx, cy, r = it
            if it[1] == "kontur":
                # qalin aylana: 72 burchakli yopiq polilayn (hamma dasturda bir xil ko'rinadi)
                g(0, "POLYLINE"); g(8, layer); g(66, 1); g(70, 1); g(40, W_THICK); g(41, W_THICK)
                for i in range(72):
                    a_ = 2 * math.pi * i / 72.0
                    g(0, "VERTEX"); g(8, layer); g(10, "%.4f" % (cx + r * math.cos(a_))); g(20, "%.4f" % (cy + r * math.sin(a_))); g(30, "0.0")
                g(0, "SEQEND"); g(8, layer)
            else:
                g(0, "CIRCLE"); g(8, layer); g(10, "%.3f" % cx); g(20, "%.3f" % cy); g(30, "0.0"); g(40, "%.3f" % r)
        elif k == "text":
            _, _, x, y, h, s_, al, rot = it
            s_ = _dxf_text(s_)
            if not s_:
                continue
            g(0, "TEXT"); g(8, layer); g(10, "%.3f" % x); g(20, "%.3f" % y); g(30, "0.0"); g(40, "%.2f" % h); g(1, s_)
            if rot:
                g(50, "%d" % rot)
            if al == "c":
                g(72, 1); g(11, "%.3f" % x); g(21, "%.3f" % y); g(31, "0.0")
        elif k == "solid":
            _, _, x, y, ax_, ay_, bx_, by_ = it
            g(0, "SOLID"); g(8, layer)
            g(10, "%.3f" % x); g(20, "%.3f" % y); g(30, "0.0")
            g(11, "%.3f" % ax_); g(21, "%.3f" % ay_); g(31, "0.0")
            g(12, "%.3f" % bx_); g(22, "%.3f" % by_); g(32, "0.0")
            g(13, "%.3f" % bx_); g(23, "%.3f" % by_); g(33, "0.0")
    g(0, "ENDSEC"); g(0, "EOF")
    return ("\n".join(L) + "\n").encode("ascii")


# ------------------------------------------------------------------ PNG ko'rinish
def to_png(sh, dpi=150):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, Polygon
    SW, SH = getattr(sh, "SW", 297.0), getattr(sh, "SH", 210.0)
    fig = plt.figure(figsize=(SW / 25.4, SH / 25.4), dpi=dpi)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, SW); ax.set_ylim(0, SH); ax.axis("off")
    pt = 72.0 / 25.4
    for it in sh.items:
        k, layer = it[0], it[1]
        if k == "line":
            _, _, x1, y1, x2, y2 = it
            if layer == "yashirin":
                ax.plot([x1, x2], [y1, y2], color="#222", lw=0.35 * pt, dashes=(6 * 0.7, 2 * 0.7))
            elif layer == "o'q":
                ax.plot([x1, x2], [y1, y2], color="#222", lw=0.25 * pt, dashes=(10 * 0.7, 2.5 * 0.7, 2 * 0.7, 2.5 * 0.7))
            else:
                ax.plot([x1, x2], [y1, y2], color="#111", lw=0.25 * pt)
        elif k == "poly":
            _, _, pts, closed = it
            lw = 0.6 if layer == "kontur" else (0.8 if layer == "ramka" else 0.2)
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            if closed and pts[0] != pts[-1]:
                xs.append(xs[0]); ys.append(ys[0])
            ax.plot(xs, ys, color="#000", lw=lw * pt, solid_joinstyle="miter")
        elif k == "circle":
            _, _, cx, cy, r = it
            if layer == "yashirin":
                ax.add_patch(Circle((cx, cy), r, fill=False, ec="#222", lw=0.35 * pt, ls=(0, (4, 1.5))))
            else:
                ax.add_patch(Circle((cx, cy), r, fill=False, ec="#000", lw=0.6 * pt))
        elif k == "text":
            _, _, x, y, h, s_, al, rot = it
            s_ = str(s_).replace("%%c", "Ø").replace("%%d", "°").replace("%%p", "±")
            ax.text(x, y, s_, fontsize=h * pt * 0.95, ha="center" if al == "c" else "left", va="baseline",
                    rotation=rot, rotation_mode="anchor", color="#000", family="DejaVu Sans")
        elif k == "solid":
            _, _, x, y, ax_, ay_, bx_, by_ = it
            ax.add_patch(Polygon([(x, y), (ax_, ay_), (bx_, by_)], closed=True, fc="#000", ec="none"))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def make(spec, title=None, lang="uz"):
    ops = clean_spec(spec)
    ops, size = normalize(ops)
    sh = draw_part(ops, size, title or spec.get("title") or "Detal", lang)
    return to_dxf(sh), to_png(sh), size
