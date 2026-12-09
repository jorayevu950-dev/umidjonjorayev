# -*- coding: utf-8 -*-
"""Materiallar qarshiligi: statik aniq balkalar (oddiy, konsolli, sharnirli — Gerber).

AI faqat balka sxemasini JSON ko'rinishida o'qiydi (tayanchlar, sharnirlar, yuklar);
reaksiyalar, Q va M ni KOD hisoblaydi va chizma (sxema + Q(z) + M(z) epyuralari) matplotlib bilan chiziladi.

Birliklar: kN, m, kN*m. Yuk "pastga" musbat, tayanch reaksiyasi "yuqoriga" musbat.
Eguvchi moment M: pastki tola cho'zilsa musbat (sagging); epyura cho'zilgan tola tomonga chiziladi.
"""
import io
import json
import logging
import math

log = logging.getLogger(__name__)

EPS = 1e-9


# ----------------------------------------------------------------------------- model
def _f(v, default=0.0):
    try:
        return float(str(v).replace(",", "."))
    except Exception:  # noqa: BLE001
        return default


def normalize(model):
    """AI/foydalanuvchi modelini tekshirib, toza ko'rinishga keltiradi. Xato bo'lsa ValueError."""
    if not isinstance(model, dict):
        raise ValueError("model yo'q")
    L = _f(model.get("length"))
    sup, hin, loads = [], [], []
    for s in model.get("supports") or []:
        t = str(s.get("type") or "roller").lower()
        t = "fixed" if t in ("fixed", "qistirma", "clamped", "embedded") else ("pin" if t in ("pin", "hinge", "sharnir") else "roller")
        sup.append({"x": _f(s.get("x")), "type": t, "name": str(s.get("name") or "")})
    for h in model.get("hinges") or []:
        hin.append({"x": _f(h.get("x")), "name": str(h.get("name") or "")})
    for l in model.get("loads") or []:
        t = str(l.get("type") or "point").lower()
        if t in ("point", "force", "p"):
            loads.append({"type": "point", "x": _f(l.get("x")), "P": _f(l.get("P", l.get("value"))), "name": str(l.get("name") or "")})
        elif t in ("udl", "q", "distributed"):
            x1, x2 = _f(l.get("x1")), _f(l.get("x2"))
            if x2 < x1:
                x1, x2 = x2, x1
            loads.append({"type": "udl", "x1": x1, "x2": x2, "q": _f(l.get("q", l.get("value"))), "name": str(l.get("name") or "")})
        elif t in ("moment", "m"):
            loads.append({"type": "moment", "x": _f(l.get("x")), "M": _f(l.get("M", l.get("value"))), "name": str(l.get("name") or "")})
    xs = [s["x"] for s in sup] + [h["x"] for h in hin]
    for l in loads:
        xs += [l["x"]] if "x" in l else [l["x1"], l["x2"]]
    if L <= 0:
        L = max(xs) if xs else 0
    if L <= 0 or not sup:
        raise ValueError("uzunlik yoki tayanch yo'q")
    if any(x < -EPS or x > L + EPS for x in xs):
        raise ValueError("koordinata balka tashqarisida")
    sup.sort(key=lambda s: s["x"])
    hin.sort(key=lambda s: s["x"])
    loads.sort(key=lambda l: l.get("x", l.get("x1", 0)))
    for i, s in enumerate(sup):
        s["name"] = s["name"] or "ABCDEFGH"[i % 8]
    for i, h in enumerate(hin, 1):
        h["name"] = h["name"] or "Sh%d" % i
    k = {"point": 0, "udl": 0, "moment": 0}
    for l in loads:
        k[l["type"]] += 1
        if not l["name"]:
            l["name"] = {"point": "P%d", "udl": "q%d" if k["udl"] > 1 else "q", "moment": "M%d"}[l["type"]] % k[l["type"]] \
                if l["type"] != "udl" or k["udl"] > 1 else "q"
    for s in sup:
        if s["type"] == "fixed" and not (abs(s["x"]) < 1e-6 or abs(s["x"] - L) < 1e-6):
            raise ValueError("qistirma faqat balka uchida bo'ladi")
    return {"length": L, "supports": sup, "hinges": hin, "loads": loads}


# ----------------------------------------------------------------------------- yechish
def solve(model):
    """Reaksiyalarni topadi. Qaytaradi: model + 'react' [{name,x,V,M}], 'F' (kuchlar ro'yxati)."""
    import numpy as np
    m = normalize(model)
    L = m["length"]
    sup, hin, loads = m["supports"], m["hinges"], m["loads"]
    unk = []                                   # (support index, 'V'|'M')
    for i, s in enumerate(sup):
        unk.append((i, "V"))
        if s["type"] == "fixed":
            unk.append((i, "M"))
    n_eq = 2 + len(hin)
    if len(unk) != n_eq:
        raise ValueError("statik aniq emas (noma'lumlar %d, tenglamalar %d)" % (len(unk), n_eq))

    # tashqi yuklar: kuch ro'yxati (x, F_up), taqsimlangan (x1,x2,q), momentlar (x, M_cw)
    pts = [(l["x"], -l["P"]) for l in loads if l["type"] == "point"]
    udl = [(l["x1"], l["x2"], l["q"]) for l in loads if l["type"] == "udl"]
    mom = [(l["x"], l["M"]) for l in loads if l["type"] == "moment"]

    def msag_load(x):                          # tashqi yuklarning x kesimdagi chap tomon momenti (sagging)
        v = sum(F * (x - xi) for xi, F in pts if xi < x - EPS)
        for x1, x2, q in udl:
            a = max(0.0, x - x1)
            b = max(0.0, x - x2)
            v += -q * (a * a - b * b) / 2.0
        v += sum(M for xi, M in mom if xi < x - EPS)
        return v

    A = np.zeros((n_eq, len(unk)))
    b = np.zeros(n_eq)
    tot_F = sum(F for _, F in pts) - sum(q * (x2 - x1) for x1, x2, q in udl)
    tot_M = (sum(F * xi for xi, F in pts) - sum(q * (x2 - x1) * (x1 + x2) / 2.0 * 1.0 for x1, x2, q in udl)
             - sum(M for _, M in mom))
    for j, (i, kind) in enumerate(unk):
        if kind == "V":
            A[0, j] = 1.0
            A[1, j] = sup[i]["x"]
        else:
            A[1, j] = 1.0                      # qistirma momenti (soat strelkasiga teskari musbat)
    b[0] = -tot_F
    b[1] = -tot_M
    for r, h in enumerate(hin, start=2):
        xh = h["x"]
        for j, (i, kind) in enumerate(unk):
            if kind == "V":
                if sup[i]["x"] < xh - EPS:
                    A[r, j] = xh - sup[i]["x"]
            else:
                if sup[i]["x"] < xh - EPS:     # chapdagi qistirma
                    A[r, j] = -1.0
        b[r] = -msag_load(xh)
    try:
        sol = np.linalg.solve(A, b)
    except np.linalg.LinAlgError:
        raise ValueError("balka mexanizm (tayanchlar noto'g'ri joylashgan)")
    if not np.all(np.isfinite(sol)):
        raise ValueError("yechim topilmadi")
    react = [{"name": s["name"], "x": s["x"], "V": 0.0, "M": 0.0, "type": s["type"]} for s in sup]
    for (i, kind), v in zip(unk, sol):
        react[i]["V" if kind == "V" else "M"] = float(v)
    m = dict(m)
    m["react"] = react
    m["F"] = pts + [(r["x"], r["V"]) for r in react]
    m["Mf"] = [(r["x"], r["M"]) for r in react if r["type"] == "fixed"]
    m["udl"] = udl
    m["mom"] = mom
    return m


def _Q(m, x, side):
    """Kesuvchi kuch (chapdan yuqoriga musbat). side: -1 chap tomon, +1 o'ng tomon."""
    tol = -EPS if side > 0 else EPS
    v = sum(F for xi, F in m["F"] if (xi <= x + EPS if side > 0 else xi < x - EPS))
    for x1, x2, q in m["udl"]:
        v -= q * max(0.0, min(x, x2) - x1)
    return v


def _M(m, x, side=-1):
    """Eguvchi moment (sagging musbat)."""
    def le(xi):
        return xi <= x + EPS if side > 0 else xi < x - EPS
    v = sum(F * (x - xi) for xi, F in m["F"] if le(xi))
    for x1, x2, q in m["udl"]:
        a = max(0.0, x - x1)
        b = max(0.0, x - x2)
        v += -q * (a * a - b * b) / 2.0
    v += sum(M for xi, M in m["mom"] if le(xi))
    v -= sum(M for xi, M in m["Mf"] if le(xi) and xi < m["length"] - EPS)   # chapdagi qistirma
    return v


def diagrams(m):
    """Epyuralar: nuqtalar ro'yxati va xarakterli qiymatlar."""
    L = m["length"]
    xs = {0.0, L}
    for s in m["supports"]:
        xs.add(round(s["x"], 9))
    for h in m["hinges"]:
        xs.add(round(h["x"], 9))
    for l in m["loads"]:
        for k in ("x", "x1", "x2"):
            if k in l:
                xs.add(round(l[k], 9))
    bp = sorted(xs)
    Qline, Mline, extra = [], [], []
    for a, b in zip(bp[:-1], bp[1:]):
        qa, qb = _Q(m, a, +1), _Q(m, b, -1)
        Qline += [(a, qa), (b, qb)]
        has_udl = any(x1 < b - EPS and x2 > a + EPS for x1, x2, _ in m["udl"])
        n = 48 if has_udl else 1
        for i in range(n + 1):
            x = a + (b - a) * i / n
            Mline.append((x, _M(m, x, +1 if i == 0 else (-1 if i == n else +1))))
        if has_udl and qa * qb < 0:                    # Q=0 nuqtasi — moment ekstremumi
            xz = a + (b - a) * qa / (qa - qb)
            extra.append((xz, _M(m, xz, +1)))
    return {"bp": bp, "Q": Qline, "M": Mline, "Mext": extra}


def steps(m, d):
    """Yechim qadamlari (matn) — hamma sonlar koddan."""
    sup, hin = m["supports"], m["hinges"]
    out = []
    parts = ["%s %s m da (%s)" % ("tayanch" if True else "", fmt(s["x"]), {"roller": "sharnirli-qo'zg'aluvchan", "pin": "sharnirli-qo'zg'almas", "fixed": "qistirma"}[s["type"]]) for s in sup]
    out.append("Balka uzunligi %s m. Tayanchlar: %s." % (fmt(m["length"]), "; ".join("%s – z = %s m (%s)" % (s["name"], fmt(s["x"]), {"roller": "sharnirli-qo'zg'aluvchan", "pin": "sharnirli-qo'zg'almas", "fixed": "qistirma"}[s["type"]]) for s in sup))
               + (" Oraliq sharnirlar: %s." % "; ".join("%s – z = %s m" % (h["name"], fmt(h["x"])) for h in hin) if hin else ""))
    ld = []
    for l in m["loads"]:
        if l["type"] == "point":
            ld.append("%s = %s kN (z = %s m)" % (l["name"], fmt(l["P"]), fmt(l["x"])))
        elif l["type"] == "udl":
            ld.append("%s = %s kN/m (z = %s…%s m, teng ta'sir etuvchi %s kN)" % (l["name"], fmt(l["q"]), fmt(l["x1"]), fmt(l["x2"]), fmt(l["q"] * (l["x2"] - l["x1"]))))
        else:
            ld.append("%s = %s kN·m (z = %s m)" % (l["name"], fmt(l["M"]), fmt(l["x"])))
    out.append("Yuklar: " + "; ".join(ld) + ".")
    unk = ", ".join(("R_%s" % r["name"]) + (", M_%s" % r["name"] if r["type"] == "fixed" else "") for r in m["react"])
    eqs = ["ΣY = 0", "ΣM_(z=0) = 0"] + ["M(%s) = 0 (sharnirdan chapdagi qism)" % h["name"] for h in hin]
    out.append("Noma'lum reaksiyalar: %s. Muvozanat tenglamalari: %s." % (unk, "; ".join(eqs)))
    out.append("Tenglamalar sistemasini yechib: " + "; ".join(
        "R_%s = %s kN" % (r["name"], fmt(r["V"])) + ("; M_%s = %s kN·m" % (r["name"], fmt(abs(r["M"]))) if r["type"] == "fixed" else "") for r in m["react"]) + ".")
    tot = sum(F for _, F in m["F"]) - sum(q * (x2 - x1) for x1, x2, q in m["udl"])
    out.append("Tekshirish: ΣY = %s kN (nolga teng) ✓" % fmt(tot, 3))
    out.append("Kesuvchi kuch Q(z) va eguvchi moment M(z) ni har bir oraliqda (kesish usuli) hisoblaymiz: "
               "tekis yuk bor oraliqda Q — chiziqli, M — kvadrat parabola; yuksiz oraliqda Q = const, M — chiziqli. "
               "Qiymatlar jadvalda va epyuralarda berilgan. Sharnirlarda M = 0.")
    return out


def fmt(v, nd=2):
    s = ("%.*f" % (nd, abs(v))).rstrip("0").rstrip(".")
    return s or "0"


# ----------------------------------------------------------------------------- tushuntirish matni
def report(m, d):
    """Yechim: reaksiyalar va epyura qiymatlari (matn qatorlari)."""
    lines = []
    for r in m["react"]:
        lines.append("R_%s = %s kN%s" % (r["name"], fmt(r["V"]), ("; M_%s = %s kN·m" % (r["name"], fmt(r["M"])) if r["type"] == "fixed" else "")))
    lines.append("Tekshirish: ΣY = 0 → %s kN" % fmt(sum(F for _, F in m["F"]) - sum(q * (x2 - x1) for x1, x2, q in m["udl"]), 4))
    rows = [["z, m", "Q chap, kN", "Q o'ng, kN", "M, kN·m"]]
    for x in d["bp"]:
        rows.append([fmt(x), ("%s" % ("%.2f" % _Q(m, x, -1)) if x > EPS else "—"),
                     ("%s" % ("%.2f" % _Q(m, x, +1)) if x < m["length"] - EPS else "—"),
                     "%.2f" % _M(m, x, -1 if x > EPS else +1)])
    qmax = max(d["Q"], key=lambda t: abs(t[1]))
    pts = d["M"] + d["Mext"]
    mmax = max(pts, key=lambda t: abs(t[1]))
    lines.append("Q_max = %s kN (z = %s m); M_max = %s kN·m (z = %s m)" % (fmt(qmax[1]), fmt(qmax[0]), fmt(mmax[1]), fmt(mmax[0])))
    return lines, rows


# ----------------------------------------------------------------------------- chizma
def draw(m, d, title=None):
    """PNG baytlar (sxema + Q + M). matplotlib bo'lmasa None."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Arc, Circle, FancyArrowPatch, Polygon, Rectangle
    except Exception:  # noqa: BLE001
        log.warning("matplotlib yo'q — balka chizmasi o'tkazib yuborildi")
        return None
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Liberation Serif", "Times New Roman", "STIXGeneral", "DejaVu Serif"],
                         "mathtext.fontset": "stix", "font.size": 10})
    L = m["length"]
    bp = d["bp"]
    padx = max(L * 0.07, 0.8)
    fig = plt.figure(figsize=(8.0, 11.0), dpi=150)
    gs = fig.add_gridspec(3, 1, height_ratios=[3.3, 3.0, 3.0], hspace=0.05, left=0.07, right=0.97, top=0.965, bottom=0.03)
    ax0, axq, axm = (fig.add_subplot(gs[i]) for i in range(3))
    for a in (ax0, axq, axm):
        a.set_xlim(-padx, L + padx)
        a.axis("off")
    k = 1.0 / max(L, 1.0)               # masshtab (metr -> shartli birlik)
    lw = 0.9

    # ---- sxema ----
    ax0.set_ylim(-8.2, 4.2)
    ax0.set_aspect("auto")
    sx = (L + 2 * padx) / 1.0
    unit = sx / 40.0                    # tayanch/strelka o'lchami
    th = unit * 0.45
    ax0.add_patch(Rectangle((0, -th / 2), L, th, facecolor="white", edgecolor="black", hatch="//////", lw=1.1, zorder=3))
    # ustki chiziq qalinroq
    ax0.plot([0, L], [th / 2, th / 2], color="black", lw=1.6, zorder=4)
    hy = th / 2
    names = {}
    ymax_load = 0.0
    for l in m["loads"]:
        if l["type"] == "point":
            x, P = l["x"], l["P"]
            up = P < 0
            y0, y1 = (hy + 2.2, hy) if not up else (-hy - 2.2, -hy)
            ax0.add_patch(FancyArrowPatch((x, y0), (x, y1), arrowstyle="-|>", mutation_scale=9, lw=lw, color="black", zorder=5))
            ax0.text(x, y0 + (0.2 if not up else -0.2), "$%s$=%skN" % (l["name"].replace("P", "P_{") + "}" if l["name"].startswith("P") and l["name"][1:].isdigit() else l["name"], fmt(abs(P))),
                     ha="center", va="bottom" if not up else "top", fontsize=9, style="italic")
        elif l["type"] == "udl":
            x1, x2, q = l["x1"], l["x2"], l["q"]
            h = 1.2
            yb, yt = (hy, hy + h) if q > 0 else (-hy, -hy - h)
            ax0.plot([x1, x2], [yt, yt], color="black", lw=lw, zorder=5)
            n = max(int((x2 - x1) / (L / 40.0)), 3)
            for i in range(n + 1):
                x = x1 + (x2 - x1) * i / n
                ax0.add_patch(FancyArrowPatch((x, yt), (x, yb), arrowstyle="-|>", mutation_scale=6, lw=0.7, color="black", zorder=5))
            ax0.text((x1 + x2) / 2, yt + (0.2 if q > 0 else -0.2), "$%s$=%skN/m" % (l["name"], fmt(abs(q))), ha="center",
                     va="bottom" if q > 0 else "top", fontsize=9, style="italic")
        elif l["type"] == "moment":
            x, M = l["x"], l["M"]
            r = 0.9
            ax0.add_patch(Arc((x, 0), 2 * r, 2 * r, theta1=-40, theta2=200 if M > 0 else 220, lw=lw, color="black", zorder=5))
            ax0.text(x, r + 0.3, "$%s$=%skN·m" % (l["name"], fmt(abs(M))), ha="center", va="bottom", fontsize=9, style="italic")
    # tayanchlar va reaksiyalar
    for r, s in zip(m["react"], m["supports"]):
        x = s["x"]
        if s["type"] == "fixed":
            wall = padx * 0.3
            xx = x - wall if x < L / 2 else x
            ax0.add_patch(Rectangle((xx, -1.6), wall, 3.2, facecolor="white", edgecolor="black", hatch="////", lw=1.0, zorder=2))
            ax0.plot([x, x], [-1.6, 1.6], color="black", lw=1.6, zorder=4)
        else:
            # sharnirli tayanch: aylana + uchburchak + shtrixovka
            ax0.add_patch(Circle((x, -hy - unit * 0.18), unit * 0.18, facecolor="white", edgecolor="black", lw=0.9, zorder=6))
            top = -hy - unit * 0.36
            ax0.add_patch(Polygon([[x, top], [x - unit * 0.55, top - 0.75], [x + unit * 0.55, top - 0.75]], closed=True,
                                  facecolor="white", edgecolor="black", lw=0.9, zorder=5))
            ax0.plot([x - unit * 0.7, x + unit * 0.7], [top - 0.75, top - 0.75], color="black", lw=1.0)
            for i in range(5):
                xi = x - unit * 0.7 + i * unit * 0.35
                ax0.plot([xi, xi - unit * 0.2], [top - 0.75, top - 1.05], color="black", lw=0.6)
            ya = top - 0.75 - 0.5
        v = r["V"]
        if s["type"] != "fixed":
            y_tail, y_tip = -hy - 5.4, -hy - 1.9
            if v < 0:
                y_tail, y_tip = y_tip, y_tail
            ax0.add_patch(FancyArrowPatch((x, y_tail), (x, y_tip), arrowstyle="-|>", mutation_scale=9, lw=lw, color="black", zorder=5))
            ax0.text(x + unit * 0.25, -hy - 5.5, "$R_{%s}$=%skN" % (r["name"], fmt(abs(v))), ha="center", va="top", fontsize=9, style="italic")
        else:
            ax0.text(x - unit * 0.2, -2.6, "$R_{%s}$=%skN" % (r["name"], fmt(abs(v))), ha="right" if x > L / 2 else "left", va="top", fontsize=9, style="italic")
        if s["type"] == "fixed" and abs(r["M"]) > 1e-9:
            ax0.text(x + (padx * 0.1 if x > L / 2 else -padx * 0.1), 2.0, "$M_{%s}$=%skN·m" % (r["name"], fmt(abs(r["M"]))),
                     ha="right" if x > L / 2 else "left", va="bottom", fontsize=9, style="italic")
    for h in m["hinges"]:
        ax0.add_patch(Circle((h["x"], 0), unit * 0.18, facecolor="white", edgecolor="black", lw=1.0, zorder=7))
        ax0.text(h["x"], -hy - 0.9, "$Sh_{%s}$" % h["name"][2:] if h["name"].startswith("Sh") else h["name"], ha="center", va="top", fontsize=9, style="italic")
    # o'lcham chizig'i
    yd = -7.3
    ax0.plot([bp[0], bp[-1]], [yd, yd], color="black", lw=0.8)
    for x in bp:
        ax0.plot([x, x], [yd - 0.25, yd + 0.25], color="black", lw=0.8)
    for a, b in zip(bp[:-1], bp[1:]):
        if b - a > L * 0.02:
            ax0.text((a + b) / 2, yd + 0.25, "%sm" % fmt(b - a), ha="center", va="bottom", fontsize=8, style="italic")

    # ---- Q va M ----
    def epure(ax, pts, ylab, scale_to, labels, signs=None):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        ymax = max(max(abs(y) for y in ys), 1e-9)
        sc = scale_to / ymax
        ax.set_ylim(-scale_to * 1.45, scale_to * 1.45)
        ax.plot([-padx * 0.3, L + padx * 0.3], [0, 0], color="black", lw=1.0)
        # shtrixovka (vertikal chiziqlar)
        import numpy as np
        xx = np.linspace(0, L, int(L / max(L / 160.0, 1e-6)) + 1)
        px, py = zip(*pts)
        yy = np.interp(xx, px, py)
        for x, y in zip(xx, yy):
            ax.plot([x, x], [0, y * sc], color="black", lw=0.35)
        ax.plot(px, [y * sc for y in py], color="black", lw=1.3)
        ax.plot([0, 0], [0, pts[0][1] * sc], color="black", lw=1.3)
        ax.plot([L, L], [0, pts[-1][1] * sc], color="black", lw=1.3)
        ax.text(-padx * 0.55, 0, ylab, ha="right", va="center", fontsize=11, style="italic")
        for (x, y, txt, dy) in labels(sc):
            ax.text(x, y, txt, ha="center", va="bottom" if dy > 0 else "top", fontsize=9, style="italic")
        # vertikal punktir chiziqlar
        for x in bp:
            ax.plot([x, x], [-scale_to * 1.45, scale_to * 1.45], color="black", lw=0.5, ls=(0, (8, 4)))
        return sc

    # Q
    Qp = d["Q"]
    qlabs = []

    def qlabels(sc):
        out, seen = [], set()
        for x, y in Qp:
            key = (round(x, 6), round(y, 4))
            if key in seen or abs(y) < 1e-9:
                continue
            seen.add(key)
            dy = 1 if y > 0 else -1
            off = 0.08 * (max(abs(v) for _, v in Qp) * sc)
            out.append((x, y * sc + dy * off, fmt(abs(y)), dy))
        return out
    scq = epure(axq, Qp, "$Q(z)$", 1.0, qlabels)
    # ishoralar (⊕ / ⊖)
    for a, b in zip(bp[:-1], bp[1:]):
        qa, qb = _Q(m, a, +1), _Q(m, b, -1)
        if abs(qa) < 1e-9 and abs(qb) < 1e-9:
            continue
        mid = (a + b) / 2
        qm = (qa + qb) / 2 * scq
        if qa * qb < 0:
            qm = (qa if abs(qa) > abs(qb) else qb) * scq / 2
        sign = "+" if (qa + qb) > 0 else "−"
        if (b - a) < L * 0.05:
            continue
        axq.text(mid, qm / 2 if qa * qb >= 0 else qm, sign, ha="center", va="center", fontsize=9, zorder=7,
                 bbox=dict(boxstyle="circle,pad=0.12", fc="white", ec="black", lw=0.8))

    # M (cho'zilgan tola tomonga: sagging pastga)
    Mp = [(x, -v) for x, v in d["M"]]
    Mext = [(x, -v) for x, v in d["Mext"]]

    def mlabels(sc):
        out, seen = [], set()
        cand = []
        for x in bp:
            cand.append((x, -_M(m, x, -1 if x > EPS else +1)))
            cand.append((x, -_M(m, x, +1 if x < L - EPS else -1)))
        cand += Mext
        mx = max(abs(v) for _, v in Mp)
        for x, y in cand:
            key = (round(x, 6), round(y, 4))
            if key in seen or abs(y) < 1e-9:
                continue
            seen.add(key)
            dy = 1 if y > 0 else -1
            out.append((x, y * sc + dy * 0.08 * sc * mx, fmt(abs(y)), dy))
        return out
    epure(axm, Mp, "$M(z)$", 1.0, mlabels)

    # ramka
    fig.add_artist(Rectangle((0.012, 0.008), 0.976, 0.984, transform=fig.transFigure, fill=False, edgecolor="black", lw=1.4))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


# ----------------------------------------------------------------------------- AI orqali sxemani o'qish
PROMPT = """Sen Materiallar qarshiligi (mexanika) bo'yicha mutaxassissan. Quyidagi masalada STATIK ANIQ balka (oddiy, konsolli yoki sharnirli/Gerber balka)
bormi? Agar bor bo'lsa, uning sxemasini JSON ko'rinishida yoz. Agar bu balka emas (rama, ferma, boshqa) bo'lsa: {"is_beam": false}.

Koordinata: z — balkaning chap uchidan o'ng tomonga (metr), 0 dan boshlab. Kuchlar kN, taqsimlangan yuk kN/m, moment kN*m.
JSON sxemasi:
{"is_beam": true, "length": <umumiy uzunlik m>,
 "supports": [{"x": <z>, "type": "roller|pin|fixed", "name": "A"}],       (fixed = qistirma, faqat balka uchida)
 "hinges": [{"x": <z>, "name": "Sh1"}],                                       (oraliq sharnirlar)
 "loads": [ {"type": "point", "x": <z>, "P": <kN, pastga musbat>, "name": "P1"},
            {"type": "udl", "x1": <z>, "x2": <z>, "q": <kN/m, pastga musbat>, "name": "q"},
            {"type": "moment", "x": <z>, "M": <kN*m, soat strelkasi bo'ylab musbat>, "name": "M"} ]}
QOIDALAR: tayanch/yuk/sharnir koordinatalarini masofalardan (o'lcham chizig'idan) yig'ib hisobla. Rasmdagi/matndagi belgilarni (P1, q, M, A, B, Sh1) saqla.
Faqat JSON qaytar.

MASALA MATNI:
%s"""


def extract(problem_text, photo_raw=None):
    """(model, None) yoki (None, sabab). AI rasm (bo'lsa) va matn bo'yicha sxemani o'qiydi."""
    import base64
    import ai_engine
    import config
    text = (PROMPT % (problem_text or "")[:2500])
    raw = None
    try:
        if photo_raw and getattr(config, "ANTHROPIC_API_KEY", ""):
            import visionread
            content = [{"type": "text", "text": text},
                       {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(visionread._jpeg(photo_raw)).decode("ascii")}}]
            models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
            out = ai_engine._anthropic_raw(models[0], content, 1500, "Faqat JSON qaytar.", 60)
            raw = ai_engine._parse_json(out) if hasattr(ai_engine, "_parse_json") else json.loads(out[out.find("{"):out.rfind("}") + 1])
        else:
            raw = ai_engine._json_call(text, max_tokens=1500, temperature=0.1)
    except Exception as exc:  # noqa: BLE001
        log.warning("balka sxemasi o'qilmadi: %s", str(exc)[:200])
        return None, "AI sxemani o'qiy olmadi"
    if not isinstance(raw, dict) or not raw.get("is_beam"):
        return None, "balka emas"
    return raw, None


def analyze(problem_text, photo_raw=None):
    """To'liq zanjir. Qaytaradi: dict {png, lines, rows, model} yoki None (balka emas / yechilmadi)."""
    raw, why = extract(problem_text, photo_raw)
    if raw is None:
        return None
    try:
        m = solve(raw)
        d = diagrams(m)
    except Exception as exc:  # noqa: BLE001
        log.warning("balka yechilmadi: %s", exc)
        return None
    lines, rows = report(m, d)
    qmax = max(d["Q"], key=lambda t: abs(t[1]))
    mmax = max(d["M"] + d["Mext"], key=lambda t: abs(t[1]))
    final = "; ".join("R_%s = %s kN" % (r["name"], fmt(r["V"])) + ("; M_%s = %s kN·m" % (r["name"], fmt(abs(r["M"]))) if r["type"] == "fixed" else "")
                      for r in m["react"]) + "; Q_max = %s kN; M_max = %s kN·m" % (fmt(abs(qmax[1])), fmt(abs(mmax[1])))
    return {"png": draw(m, d), "lines": lines, "rows": rows, "steps": steps(m, d), "final": final, "model": m}
