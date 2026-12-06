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
