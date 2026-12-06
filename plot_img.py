# -*- coding: utf-8 -*-
"""
Matematik grafiklar: AI faqat formulani (masalan "1/n") beradi, grafikni esa shu modul HISOBLAB chizadi.
Shuning uchun rasm doim aniq bo'ladi (internetdan tasodifiy rasm qidirilmaydi).

spec turlari:
  {"kind": "sequence", "title": "...", "term": "1/n", "n": [1, 20], "limit": 2, "show": "both|terms|sums"}
      qator hadlari a_n va qismiy yig'indilari S_n grafigi (limit - ixtiyoriy, yig'indi unga yaqin bo'lsagina chiziladi)
  {"kind": "function", "title": "...", "x": [0.5, 5], "curves": [{"expr": "1/x", "label": "y=1/x"}],
   "shade": [1, 5], "points": [[1, 1]]}
      funksiya grafigi (shade - birinchi egri chiziq ostidagi yuza)

Ifodalarda faqat x yoki n, + - * / ** ( ), sin cos tan exp log ln sqrt abs atan asin acos
sinh cosh tanh factorial, pi va e ruxsat etiladi (boshqa hech narsa bajarilmaydi).

validate(spec) -> tozalangan spec yoki None
render(spec, w_in, h_in, colors, text, muted, grid, out_dir) -> (yo'l, w_in, h_in) yoki None
"""

import ast
import hashlib
import json
import math
import os
import re
import threading

_LOCK = threading.Lock()
DPI = 200
MAX_TERMS = 60
MAX_NODES = 60

try:
    import numpy as np
except Exception:  # noqa: BLE001
    np = None


def available():
    if np is None:
        return False
    try:
        import matplotlib  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# Xavfsiz ifoda hisoblagich (eval ishlatilmaydi)
# ---------------------------------------------------------------------------
def _factorial(v):
    f = np.vectorize(lambda t: math.exp(math.lgamma(t + 1.0)) if t < 170 else float("inf"))
    return f(v)


def _funcs():
    return {
        "sin": np.sin, "cos": np.cos, "tan": np.tan, "exp": np.exp, "log": np.log, "ln": np.log,
        "log10": np.log10, "log2": np.log2, "sqrt": np.sqrt, "abs": np.abs,
        "atan": np.arctan, "arctan": np.arctan, "asin": np.arcsin, "arcsin": np.arcsin,
        "acos": np.arccos, "arccos": np.arccos, "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh,
        "factorial": _factorial,
    }


def safe_eval(expr, var, values):
    """expr ni values (numpy massiv) bo'yicha hisoblaydi. Ruxsat etilmagan narsada ValueError."""
    src = str(expr or "").strip()
    if not src or len(src) > 120:
        raise ValueError("ifoda bo'sh yoki juda uzun")
    src = src.replace("^", "**").replace("\u00b7", "*").replace("\u2212", "-").replace("\u00d7", "*")
    src = re.sub(r"(?<=\d)(?=[A-Za-z(])", "*", src)      # 2n -> 2*n, 3(x+1) -> 3*(x+1)
    tree = ast.parse(src, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise ValueError("ifoda murakkab")
    funcs = _funcs()

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id == var:
                return values
            if node.id == "pi":
                return math.pi
            if node.id == "e":
                return math.e
            raise ValueError("noma'lum belgi: " + node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            a, b = ev(node.left), ev(node.right)
            with np.errstate(all="ignore"):
                if isinstance(node.op, ast.Add):
                    return a + b
                if isinstance(node.op, ast.Sub):
                    return a - b
                if isinstance(node.op, ast.Mult):
                    return a * b
                if isinstance(node.op, ast.Div):
                    return np.true_divide(a, b)
                if np.ndim(b) == 0 and abs(float(b)) > 400:
                    raise ValueError("daraja juda katta")
                return np.power(a, b)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funcs \
                and len(node.args) == 1 and not node.keywords:
            with np.errstate(all="ignore"):
                return funcs[node.func.id](ev(node.args[0]))
        raise ValueError("ruxsat etilmagan ifoda")

    out = ev(tree)
    return np.broadcast_to(np.asarray(out, dtype=float), np.shape(values)).copy()


def _num(v, default=None):
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _text(v, limit):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:limit]


# ---------------------------------------------------------------------------
# Tekshirish
# ---------------------------------------------------------------------------
def validate(spec):
    """AI bergan grafik tavsifini tekshiradi: ifodalar hisoblanadigan va natija chekli bo'lishi shart."""
    if np is None or not isinstance(spec, dict):
        return None
    kind = str(spec.get("kind") or "").lower().strip()
    try:
        if kind == "sequence":
            n = spec.get("n") or [1, 20]
            n1, n2 = int(_num(n[0], 1)), int(_num(n[1], 20))
            n2 = min(n2, n1 + MAX_TERMS - 1)
            if n2 - n1 < 4:
                return None
            ns = np.arange(n1, n2 + 1, dtype=float)
            terms = safe_eval(spec.get("term"), "n", ns)
            if not np.all(np.isfinite(terms)) or np.max(np.abs(terms)) > 1e9:
                return None
            sums = np.cumsum(terms)
            limit = _num(spec.get("limit"))
            if limit is not None and abs(sums[-1] - limit) > 0.25 * abs(limit) + 0.3:
                limit = None        # AI limiti hisoblangan yig'indiga mos kelmasa, noto'g'ri chiziq chizmaymiz
            show = str(spec.get("show") or "both").lower()
            return {"kind": "sequence", "title": _text(spec.get("title"), 70), "term": str(spec["term"]).strip(),
                    "n": [n1, n2], "limit": limit, "show": show if show in ("both", "terms", "sums") else "both",
                    "xlabel": _text(spec.get("xlabel"), 20) or "n"}
        if kind == "function":
            x = spec.get("x") or [0, 1]
            a, b = _num(x[0]), _num(x[1])
            if a is None or b is None or not a < b or (b - a) > 1e6:
                return None
            xs = np.linspace(a, b, 120)
            curves = []
            for c in (spec.get("curves") or [])[:3]:
                if not isinstance(c, dict):
                    continue
                y = safe_eval(c.get("expr"), "x", xs)
                if np.sum(np.isfinite(y)) < 0.6 * len(xs):
                    continue
                curves.append({"expr": str(c["expr"]).strip(), "label": _text(c.get("label"), 40)})
            if not curves:
                return None
            shade = spec.get("shade")
            if isinstance(shade, (list, tuple)) and len(shade) == 2 and _num(shade[0]) is not None \
                    and _num(shade[1]) is not None and a <= _num(shade[0]) < _num(shade[1]) <= b:
                shade = [_num(shade[0]), _num(shade[1])]
            else:
                shade = None
            pts = []
            for p in (spec.get("points") or [])[:4]:
                if isinstance(p, (list, tuple)) and len(p) >= 2 and _num(p[0]) is not None and _num(p[1]) is not None:
                    pts.append([_num(p[0]), _num(p[1])])
            return {"kind": "function", "title": _text(spec.get("title"), 70), "x": [a, b], "curves": curves,
                    "shade": shade, "points": pts, "xlabel": _text(spec.get("xlabel"), 20) or "x",
                    "ylabel": _text(spec.get("ylabel"), 20) or "y"}
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------------------------------------------------------------------
# Chizish
# ---------------------------------------------------------------------------
def _mathlabel(s):
    s = str(s or "").strip()
    if not s:
        return ""
    if "$" in s:
        return s
    if re.fullmatch(r"[A-Za-z0-9_^{}=+\-*/().,\s\\]+", s):
        s = re.sub(r"(?<!\\)\b(sin|cos|tan|ln|log|exp)\b", r"\\\1", s)
        return "$" + s.replace("*", r"\cdot ") + "$"
    return s


def _title(s):
    """Sarlavhadagi a_n, S_n, x^2 kabi belgilarni matematik shaklga o'tkazadi."""
    s = str(s or "")
    if "$" in s:
        return s
    return re.sub(r"\b([A-Za-z])([_^])(\(?[A-Za-z0-9+\-]{1,6}\)?)", lambda m: "$%s%s{%s}$" % (m.group(1), m.group(2), m.group(3).strip("()")), s)


def _style_axes(ax, text, muted, grid):
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color("#" + muted)
    ax.tick_params(colors="#" + muted, labelsize=11)
    ax.grid(True, color="#" + grid, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.xaxis.label.set_color("#" + text)
    ax.yaxis.label.set_color("#" + text)


def render(spec, w_in, h_in, colors, text="1B2A41", muted="5B6B82", grid="D3DEEE", out_dir=None):
    """Grafikni berilgan o'lchamda shaffof PNG qiladi. Muvaffaqiyatsiz bo'lsa None."""
    if not available():
        return None
    spec = validate(spec)
    if spec is None:
        return None
    out_dir = out_dir or os.path.join(os.getcwd(), "_plots")
    os.makedirs(out_dir, exist_ok=True)
    key = hashlib.md5(json.dumps([spec, round(w_in, 2), round(h_in, 2), colors[:3], text], sort_keys=True,
                                 ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    path = os.path.join(out_dir, f"plot_{key}.png")
    if os.path.exists(path):
        return path, w_in, h_in
    try:
        import matplotlib
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure

        c0 = "#" + colors[0]
        c1 = "#" + colors[1 % len(colors)]
        c2 = "#" + colors[2 % len(colors)]
        with _LOCK, matplotlib.rc_context({"mathtext.fontset": "cm", "font.family": "DejaVu Sans"}):
            fig = Figure(figsize=(w_in, h_in), dpi=DPI)
            FigureCanvasAgg(fig)
            ax = fig.add_subplot(111)
            _style_axes(ax, text, muted, grid)
            if spec["kind"] == "sequence":
                n1, n2 = spec["n"]
                ns = np.arange(n1, n2 + 1, dtype=float)
                terms = safe_eval(spec["term"], "n", ns)
                sums = np.cumsum(terms)
                show = spec["show"]
                if show in ("both", "terms"):
                    ax.vlines(ns, 0, terms, colors=c1, linewidth=1.6, alpha=0.8)
                    ax.plot(ns, terms, "o", color=c1, markersize=5, label=r"$a_n$")
                if show in ("both", "sums"):
                    ax.plot(ns, sums, "-o", color=c0, linewidth=2.2, markersize=5, label=r"$S_n$")
                if spec["limit"] is not None and show != "terms":
                    ax.axhline(spec["limit"], color=c2, linestyle="--", linewidth=1.6,
                               label="$S=%s$" % ("%g" % spec["limit"]))
                ax.axhline(0, color="#" + muted, linewidth=0.8)
                ax.set_xlabel(spec["xlabel"], fontsize=11)
                ax.set_xlim(n1 - 0.8, n2 + 0.8)
            else:
                a, b = spec["x"]
                xs = np.linspace(a, b, 600)
                ys_all = []
                cols = [c0, c1, c2]
                for i, cv in enumerate(spec["curves"]):
                    y = safe_eval(cv["expr"], "x", xs)
                    y = np.where(np.abs(y) > 1e6, np.nan, y)
                    ys_all.append(y[np.isfinite(y)])
                    ax.plot(xs, y, color=cols[i % 3], linewidth=2.4, label=_mathlabel(cv["label"]) or None)
                    if i == 0 and spec["shade"]:
                        lo, hi = spec["shade"]
                        m = (xs >= lo) & (xs <= hi)
                        ax.fill_between(xs[m], 0, y[m], color=cols[0], alpha=0.22, linewidth=0)
                for px, py in spec["points"]:
                    ax.plot([px], [py], "o", color=c2, markersize=7, zorder=5)
                allv = np.concatenate([v for v in ys_all if v.size]) if any(v.size for v in ys_all) else None
                if allv is not None and allv.size:
                    lo_, hi_ = np.percentile(allv, 1), np.percentile(allv, 99)
                    pad = 0.12 * (hi_ - lo_ if hi_ > lo_ else 1.0)
                    ax.set_ylim(min(lo_, 0 if spec["shade"] else lo_) - pad, hi_ + pad)
                ax.axhline(0, color="#" + muted, linewidth=0.8)
                ax.set_xlabel(spec["xlabel"], fontsize=11)
                ax.set_ylabel(spec["ylabel"], fontsize=11)
                ax.set_xlim(a, b)
            if spec["title"]:
                ax.set_title(_title(spec["title"]), fontsize=13, fontweight="bold", color="#" + text, pad=10, loc="left")
            handles, labels = ax.get_legend_handles_labels()
            if labels:
                leg = ax.legend(frameon=False, fontsize=12, loc="best")
                for t in leg.get_texts():
                    t.set_color("#" + text)
            fig.tight_layout(pad=0.6)
            fig.savefig(path, dpi=DPI, transparent=True)
        return path, w_in, h_in
    except Exception:  # noqa: BLE001
        try:
            os.remove(path)
        except OSError:
            pass
        return None
