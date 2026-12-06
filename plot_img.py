# -*- coding: utf-8 -*-
"""
Matematik grafiklar uchun ma'lumot hisoblagich. TASHQI KUTUBXONA KERAK EMAS (numpy ham, matplotlib ham).

AI faqat formulani (masalan "1/n") beradi, qiymatlarni shu modul HISOBLAYDI, grafikni esa make_pptx.py
PowerPoint'ning o'z (tahrirlanadigan) diagrammasi qilib chizadi. Shuning uchun grafik doim aniq.

spec turlari:
  {"kind": "sequence", "title": "...", "term": "1/n", "n": [1, 20], "limit": 2, "show": "both|terms|sums"}
      qator hadlari a(n) va qismiy yig'indilari S(n); limit - ixtiyoriy (hisoblangan yig'indiga mos kelsagina chiziladi)
  {"kind": "function", "title": "...", "x": [0.5, 5], "curves": [{"expr": "1/x", "label": "y=1/x"}], "points": [[1, 1]]}
      funksiya grafigi (1-3 ta egri chiziq)

Ifodalarda faqat x yoki n, + - * / ** ( ), sin cos tan exp log ln sqrt abs atan asin acos sinh cosh tanh
factorial, pi va e ruxsat etiladi (boshqa hech narsa bajarilmaydi).

validate(spec) -> tozalangan spec yoki None
data(spec)     -> grafik uchun hisoblangan nuqtalar
"""

import ast
import math
import re

MAX_TERMS = 60
MAX_NODES = 60
POINTS = 160


class _Bad(ValueError):
    """Ruxsat etilmagan ifoda."""


def available():
    return True


# ---------------------------------------------------------------------------
# Xavfsiz ifoda hisoblagich (eval ishlatilmaydi)
# ---------------------------------------------------------------------------
def _factorial(v):
    if v < 0 or v > 170 or abs(v - round(v)) > 1e-9:
        return float("nan")
    return float(math.factorial(int(round(v))))


_FUNCS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "exp": math.exp, "log": math.log, "ln": math.log,
    "log10": math.log10, "log2": math.log2, "sqrt": math.sqrt, "abs": abs,
    "atan": math.atan, "arctan": math.atan, "asin": math.asin, "arcsin": math.asin,
    "acos": math.acos, "arccos": math.acos, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "factorial": _factorial,
}


def compile_expr(expr, var):
    """expr ni tekshirib, f(qiymat) -> float funksiyasini qaytaradi. Ruxsat etilmasa ValueError."""
    src = str(expr or "").strip()
    if not src or len(src) > 120:
        raise _Bad("ifoda bo'sh yoki juda uzun")
    src = src.replace("^", "**").replace("\u00b7", "*").replace("\u2212", "-").replace("\u00d7", "*")
    src = re.sub(r"(?<=\d)(?=[A-Za-z(])", "*", src)      # 2n -> 2*n, 3(x+1) -> 3*(x+1)
    tree = ast.parse(src, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise _Bad("ifoda murakkab")

    def ev(node, v):
        if isinstance(node, ast.Expression):
            return ev(node.body, v)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id == var:
                return v
            if node.id == "pi":
                return math.pi
            if node.id == "e":
                return math.e
            raise _Bad("noma'lum belgi: " + node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            r = ev(node.operand, v)
            return -r if isinstance(node.op, ast.USub) else r
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            a, b = ev(node.left, v), ev(node.right, v)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
            if abs(b) > 400:
                raise OverflowError("daraja juda katta")
            r = a ** b
            if isinstance(r, complex):
                raise ValueError("kompleks natija")
            return r
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS \
                and len(node.args) == 1 and not node.keywords:
            return _FUNCS[node.func.id](ev(node.args[0], v))
        raise _Bad("ruxsat etilmagan ifoda")

    # ruxsat etilmagan konstruksiyalar (noma'lum nom, chaqiruv va h.k.) darhol xato bersin
    for probe in (1.0, 2.0, 0.5, 3.0):
        try:
            ev(tree, probe)
        except _Bad:
            raise
        except (ValueError, ZeroDivisionError, OverflowError, TypeError):
            continue

    def f(value):
        try:
            r = float(ev(tree, float(value)))
        except (ValueError, ZeroDivisionError, OverflowError, TypeError):
            return float("nan")
        return r if math.isfinite(r) else float("nan")

    return f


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
    if not isinstance(spec, dict):
        return None
    kind = str(spec.get("kind") or "").lower().strip()
    try:
        if kind == "sequence":
            n = spec.get("n") or [1, 20]
            n1, n2 = int(_num(n[0], 1)), int(_num(n[1], 20))
            n2 = min(n2, n1 + MAX_TERMS - 1)
            if n2 - n1 < 4:
                return None
            f = compile_expr(spec.get("term"), "n")
            terms = [f(k) for k in range(n1, n2 + 1)]
            if any(not math.isfinite(t) or abs(t) > 1e9 for t in terms):
                return None
            total = sum(terms)
            limit = _num(spec.get("limit"))
            if limit is not None and abs(total - limit) > 0.25 * abs(limit) + 0.3:
                limit = None        # AI limiti hisoblangan yig'indiga mos kelmasa, noto'g'ri chiziq chizmaymiz
            show = str(spec.get("show") or "both").lower()
            return {"kind": "sequence", "title": _text(spec.get("title"), 70), "term": str(spec["term"]).strip(),
                    "n": [n1, n2], "limit": limit, "show": show if show in ("both", "terms", "sums") else "both"}
        if kind == "function":
            x = spec.get("x") or [0, 1]
            a, b = _num(x[0]), _num(x[1])
            if a is None or b is None or not a < b or (b - a) > 1e6:
                return None
            curves = []
            for c in (spec.get("curves") or [])[:3]:
                if not isinstance(c, dict):
                    continue
                f = compile_expr(c.get("expr"), "x")
                ok = sum(1 for i in range(40) if math.isfinite(f(a + (b - a) * i / 39.0)))
                if ok < 24:
                    continue
                curves.append({"expr": str(c["expr"]).strip(), "label": _text(c.get("label"), 40)})
            if not curves:
                return None
            pts = []
            for p in (spec.get("points") or [])[:4]:
                if isinstance(p, (list, tuple)) and len(p) >= 2 and _num(p[0]) is not None and _num(p[1]) is not None:
                    pts.append([_num(p[0]), _num(p[1])])
            return {"kind": "function", "title": _text(spec.get("title"), 70), "x": [a, b], "curves": curves,
                    "points": pts}
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------------------------------------------------------------------
# Grafik uchun nuqtalar
# ---------------------------------------------------------------------------
def _nice_range(lo, hi):
    if hi - lo < 1e-12:
        hi = lo + 1.0
    span = hi - lo
    step = 10 ** math.floor(math.log10(span))
    for m in (0.2, 0.5, 1, 2, 2.5, 5, 10):
        if span / (step * m) <= 6:
            step *= m
            break
    return math.floor(lo / step) * step, math.ceil(hi / step) * step, step


def data(spec):
    """validate() dan o'tgan spec uchun: {'series': [(nom, rol, [(x, y), ...])], 'xrange', 'yrange', 'xstep', 'ystep'}"""
    if spec["kind"] == "sequence":
        n1, n2 = spec["n"]
        f = compile_expr(spec["term"], "n")
        ns = list(range(n1, n2 + 1))
        terms = [f(k) for k in ns]
        sums, acc = [], 0.0
        for t in terms:
            acc += t
            sums.append(acc)
        series = []
        if spec["show"] in ("both", "terms"):
            series.append(("a(n)", "terms", list(zip(ns, terms))))
        if spec["show"] in ("both", "sums"):
            series.append(("S(n)", "sums", list(zip(ns, sums))))
        if spec["limit"] is not None and spec["show"] != "terms":
            series.append(("S = %g" % spec["limit"], "limit", [(n1, spec["limit"]), (n2, spec["limit"])]))
        ys = [y for _, _, pts in series for _, y in pts]
        lo, hi = min(0.0, min(ys)), max(0.0, max(ys))
        pad = 0.06 * (hi - lo if hi > lo else 1.0)
        y0, y1, ystep = _nice_range(lo - (pad if lo < 0 else 0), hi + pad)
        xstep = 1 if n2 - n1 <= 12 else (2 if n2 - n1 <= 24 else (5 if n2 - n1 <= 60 else 10))
        return {"series": series, "xrange": (n1 - 1 if n1 > 0 else n1, n2 + 1), "yrange": (y0, y1),
                "xstep": xstep, "ystep": ystep}
    a, b = spec["x"]
    xs = [a + (b - a) * i / (POINTS - 1) for i in range(POINTS)]
    cols = [[compile_expr(cv["expr"], "x")(x) for x in xs] for cv in spec["curves"]]
    vals = sorted(v for col in cols for v in col if math.isfinite(v))
    lo = vals[int(0.01 * (len(vals) - 1))]
    hi = vals[int(0.99 * (len(vals) - 1))]
    pad = 0.1 * (hi - lo if hi > lo else 1.0)
    lo2, hi2 = lo - pad, hi + pad
    if lo >= 0 and lo2 < 0:
        lo2 = 0.0
    if hi <= 0 and hi2 > 0:
        hi2 = 0.0
    y0, y1, ystep = _nice_range(lo2, hi2)
    series = []
    for cv, col in zip(spec["curves"], cols):
        pts = [(x, y) for x, y in zip(xs, col) if math.isfinite(y) and y0 - 1e-9 <= y <= y1 + 1e-9]
        series.append((cv["label"] or cv["expr"], "curve", pts))
    for px, py in spec["points"]:
        series.append(("(%g; %g)" % (px, py), "point", [(px, py)]))
    x0, x1, xstep = _nice_range(a, b)
    return {"series": series, "xrange": (a, b), "yrange": (y0, y1), "xstep": xstep, "ystep": ystep}
