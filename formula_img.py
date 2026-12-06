# -*- coding: utf-8 -*-
"""
LaTeX formulalarni aniq matematik shaklda (yig'indi belgisi, kasr, ildiz, integral,
yuqori/pastki indekslar) shaffof PNG rasmga aylantiradi. Slaydga rasm sifatida qo'yiladi,
shuning uchun PowerPoint, telefon va boshqa dasturlarda bir xil ko'rinadi.

Kerak: matplotlib (requirements.txt ga qo'shing).

render(latex, color="1B2A41", out_dir=...) -> (rasm_yo'li, kenglik_dyuym, balandlik_dyuym) yoki None
"""

import hashlib
import os
import re
import threading

_LOCK = threading.Lock()
BASE_PT = 30          # formula shrifti (pt); slaydga kiritishda masshtablanadi
DPI = 300


def available():
    try:
        import matplotlib  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


_CASES = re.compile(r"\\begin\{cases\}(.*?)\\end\{cases\}", re.S)


def _cases(m):
    rows = [r.strip() for r in m.group(1).split("\\\\") if r.strip()]
    parts = []
    for r in rows:
        cells = [c.strip() for c in r.split("&")]
        parts.append(r",\ ".join(c for c in cells if c))
    return r"\left\{\ " + r";\ \ ".join(parts) + r"\ \right."


def normalize(tex):
    """AI yozuvini (@ belgisi, $$ ... $$, qo'shimcha buyruqlar) mathtext tushunadigan holatga keltiradi."""
    s = str(tex or "").strip()
    s = re.sub(r"^\${1,2}|\${1,2}$", "", s).strip()
    s = s.replace("\\\\[", "").replace("\\[", "").replace("\\]", "")
    # AI teskari chiziq o'rniga '@' yozadi: @sum -> \sum, @{ -> \{
    s = re.sub(r"@([A-Za-z]+)", r"\\\1", s)
    s = re.sub(r"@(?=[,;:!{}| ])", r"\\", s)
    s = s.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    # AI ba'zan «lim_{n->inf}» ni «limn\to\infty» deb yozadi: tiklaymiz
    s = re.sub(r"\\lim([A-Za-z])\\to\s*(\\infty|[0-9A-Za-z+\-]+)", r"\\lim_{\1\\to \2}", s)
    s = re.sub(r"\\(displaystyle|textstyle|scriptstyle|limits|nolimits|big|Big|bigg|Bigg)\b\s*", "", s)
    s = re.sub(r"\\(left|right)\.", "", s) if "\\left\\{" not in s else s
    s = _CASES.sub(_cases, s)
    s = s.replace("\\operatorname", "\\mathrm").replace("\\mathbf", "\\mathbf")
    s = s.replace("\\le ", "\\leq ").replace("\\ge ", "\\geq ").replace("\\ne ", "\\neq ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _save(text, path, color, size):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(0.1, 0.1), dpi=DPI)
    FigureCanvasAgg(fig)
    fig.text(0, 0, "$" + text + "$", fontsize=size, color="#" + color.lstrip("#"),
             math_fontfamily="cm")
    fig.savefig(path, dpi=DPI, transparent=True, bbox_inches="tight", pad_inches=0.03)


def render(tex, color="1B2A41", out_dir=None, size=BASE_PT):
    """Formulani PNG qiladi. Muvaffaqiyatsiz bo'lsa (noto'g'ri LaTeX) None qaytaradi."""
    if not available():
        return None
    s = normalize(tex)
    if len(s) < 2:
        return None
    out_dir = out_dir or os.path.join(os.getcwd(), "_formulas")
    os.makedirs(out_dir, exist_ok=True)
    key = hashlib.md5(f"{s}|{color}|{size}".encode("utf-8")).hexdigest()[:16]
    path = os.path.join(out_dir, f"fx_{key}.png")
    try:
        with _LOCK:
            if not os.path.exists(path):
                _save(s, path, color, size)
        from PIL import Image

        with Image.open(path) as im:
            w, h = im.size
        if w < 8 or h < 8:
            return None
        return path, w / float(DPI), h / float(DPI)
    except Exception:  # noqa: BLE001
        try:
            os.remove(path)
        except OSError:
            pass
        return None


# ---------------------------------------------------------------------------
# Zaxira: matplotlib yo'q bo'lsa formulani o'qiladigan matn ko'rinishiga keltiradi
# ---------------------------------------------------------------------------
_SYMBOLS = {
    "infty": "\u221e", "sum": "\u2211", "prod": "\u220f", "int": "\u222b", "to": "\u2192", "rightarrow": "\u2192",
    "leq": "\u2264", "le": "\u2264", "geq": "\u2265", "ge": "\u2265", "neq": "\u2260", "ne": "\u2260",
    "pm": "\u00b1", "cdot": "\u00b7", "times": "\u00d7", "ldots": "\u2026", "cdots": "\u2026", "dots": "\u2026",
    "partial": "\u2202", "approx": "\u2248", "in": "\u2208", "forall": "\u2200", "exists": "\u2203",
    "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4", "epsilon": "\u03b5", "varepsilon": "\u03b5",
    "theta": "\u03b8", "lambda": "\u03bb", "mu": "\u03bc", "pi": "\u03c0", "sigma": "\u03c3", "phi": "\u03c6",
    "omega": "\u03c9", "rho": "\u03c1", "tau": "\u03c4", "eta": "\u03b7", "Delta": "\u0394", "Sigma": "\u03a3",
    "Omega": "\u03a9", "Pi": "\u03a0", "Phi": "\u03a6", "nabla": "\u2207",
}
_FUNC_NAMES = ("sin", "cos", "tan", "cot", "ln", "log", "exp", "lim", "max", "min", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh")


_SUPERS = {"0": "\u2070", "1": "\u00b9", "2": "\u00b2", "3": "\u00b3", "4": "\u2074", "5": "\u2075", "6": "\u2076",
           "7": "\u2077", "8": "\u2078", "9": "\u2079", "n": "\u207f", "i": "\u2071"}


def _root_index(idx):
    """sqrt[n]{x}: ildiz darajasi yuqori indeks shaklida (ⁿ√, ³√)."""
    idx = str(idx).strip()
    if idx and all(c in _SUPERS for c in idx):
        return "".join(_SUPERS[c] for c in idx)
    return "^(" + idx + ")"


def to_text(tex):
    """LaTeX -> oddiy matn (yuqori/pastki indekslar _ va ^ bilan, keyin slaydda haqiqiy indeksga aylanadi)."""
    s = normalize(tex)
    for _ in range(5):  # ichma-ich qavslar: avval indekslar, so'ng kasr va ildiz
        s = re.sub(r"([_^])\{([^{}]*)\}", r"\1(\2)", s)
        s = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", lambda m: "(%s)/(%s)" % (m.group(1), m.group(2)), s)
        s = re.sub(r"\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}", lambda m: _root_index(m.group(1)) + "\u221a(%s)" % m.group(2), s)
        s = re.sub(r"\\sqrt\s*\{([^{}]*)\}", lambda m: "\u221a(%s)" % m.group(1), s)
    s = re.sub(r"\\(?:left|right|big|Big)\s*", "", s)
    s = re.sub(r"\\[,;:! ]|\\quad|\\qquad", " ", s)
    s = re.sub(r"\\(?:mathrm|text|mathbf|operatorname)\s*\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\overline\s*\{([^{}]*)\}", lambda m: m.group(1) + "\u0305", s)
    s = re.sub(r"\\vec\s*\{([^{}]*)\}", lambda m: m.group(1) + "\u20d7", s)

    def cmd(m):
        name = m.group(1)
        if name in _SYMBOLS:
            return _SYMBOLS[name]
        return name

    s = re.sub(r"\\([A-Za-z]+)", cmd, s)
    s = re.sub(r"([_^])\{([^{}]*)\}", r"\1(\2)", s)
    s = s.replace("{", "").replace("}", "").replace("\\", "")
    return re.sub(r"\s+", " ", s).strip()
