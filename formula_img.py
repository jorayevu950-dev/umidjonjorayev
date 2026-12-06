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


# ---------------------------------------------------------------------------
# Matnli zaxira: matplotlib bo'lmasa yoki formula chizilmasa, formula o'qiladigan oddiy matn bo'ladi
# ---------------------------------------------------------------------------
_SYM = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "infty": "∞", "sum": "Σ", "prod": "∏", "int": "∫", "iint": "∬", "oint": "∮", "partial": "∂", "nabla": "∇",
    "pm": "±", "mp": "∓", "cdot": "·", "times": "×", "div": "÷", "ast": "*",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠", "approx": "≈", "equiv": "≡",
    "sim": "∼", "propto": "∝", "ll": "≪", "gg": "≫",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔", "Rightarrow": "⇒", "Leftarrow": "⇐",
    "Leftrightarrow": "⇔", "implies": "⇒", "iff": "⇔", "mapsto": "↦",
    "ldots": "…", "cdots": "⋯", "dots": "…", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃", "emptyset": "∅", "angle": "∠", "degree": "°",
    "circ": "°", "perp": "⊥", "parallel": "∥", "prime": "′", "quad": " ", "qquad": "  ",
}
_SUB_FROM, _SUB_TO = "0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"
_SUP_FROM, _SUP_TO = "0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"
_SUBMAP = str.maketrans(_SUB_FROM, _SUB_TO)
_SUPMAP = str.maketrans(_SUP_FROM, _SUP_TO)
_SCRIPT_TOKEN = re.compile(
    r"(?<=[A-Za-z0-9\u0370-\u03ff)\]])(?:_(\{[^{}]*\}|\([^()]*\)|[A-Za-z0-9\u0370-\u03ff]+)"
    r"|\^(\{[^{}]*\}|\([^()]*\)|[+\-\u2212]?[A-Za-z0-9\u0370-\u03ff]+))")


def _script(group, kind):
    """a_n -> aₙ, x^2 -> x² (imkon bo'lsa); bo'lmasa a_(...) / x^(...)."""
    inner = group[1:-1] if group[:1] in "{(" else group
    inner = inner.replace("\u2212", "-")
    table, frm = (_SUBMAP, _SUB_FROM) if kind == "sub" else (_SUPMAP, _SUP_FROM)
    if inner and all(ch in frm for ch in inner):
        return inner.translate(table)
    return ("_" if kind == "sub" else "^") + ("(" + inner + ")" if len(inner) > 1 else inner)


def unicode_scripts(text):
    """Oddiy matndagi a_n, x^2, 10^-4 ni Unicode indeksga aylantiradi: aₙ, x², 10⁻⁴; <=, >=, -> ni ≤, ≥, → ga."""
    def fn(m):
        if m.group(1) is not None:
            return _script(m.group(1), "sub")
        return _script(m.group(2), "sup")
    t = _SCRIPT_TOKEN.sub(fn, str(text or ""))
    for a, b in (("<=", "≤"), (">=", "≥"), ("!=", "≠"), ("->", "→")):
        t = t.replace(a, b)
    return t


def _single(tok):
    """Qavssiz yozsa bo'ladigan bitta ko'paytuvchimi (aₙ, n^p, 12, π)."""
    return bool(re.fullmatch(r"[^\s+\-\u2212*/=<>()|,;]+", tok.strip() or "("))


def to_text(tex):
    r"""LaTeX formulani o'qiladigan oddiy matnga aylantiradi: \sum_{n=1}^{\infty} a_n -> Σ(n=1..∞) aₙ."""
    s = normalize(tex)
    s = s.replace("\\{", "\x01").replace("\\}", "\x02").replace("\\|", "|")
    s = re.sub(r"\\(?:left|right)\s*", "", s)
    for _ in range(4):  # \text{..}, \mathrm{..} ... -> ichidagi matn
        s = re.sub(r"\\(?:text|mathrm|mathbf|mathit|operatorname|textbf|boldsymbol)\s*\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\vec\s*\{([^{}]*)\}", "\\1\u20d7", s)
    s = re.sub(r"\\(?:bar|overline)\s*\{([^{}]*)\}", "\\1\u0304", s)
    s = re.sub(r"\\(?:hat|tilde|dot)\s*\{([^{}]*)\}", r"\1", s)
    # bir belgili indekslar -> {..}
    s = re.sub(r"_([A-Za-z0-9])", r"_{\1}", s)
    s = re.sub(r"\^([A-Za-z0-9])", r"^{\1}", s)
    s = re.sub(r"([_^])(\\[A-Za-z]+)", r"\1{\2}", s)

    # 1) yig'indi / integral / limit chegaralari: Σ(n=1..∞) , ∫(0..1) , lim(n→∞)
    def limits(m):
        return "%s(%s..%s) " % (_SYM.get(m.group(1), m.group(1)), m.group(2), m.group(3))
    s = re.sub(r"\\(sum|prod|int|oint)\s*_\{([^{}]*)\}\s*\^\{([^{}]*)\}", limits, s)
    s = re.sub(r"\\lim\s*_\{([^{}]*)\}", r"lim(\1) ", s)
    s = re.sub(r"\\(sum|prod|int|oint)\s*_\{([^{}]*)\}",
               lambda m: "%s(%s) " % (_SYM.get(m.group(1), m.group(1)), m.group(2)), s)

    # 2) indekslar (ichkaridan tashqariga), shunda kasr/ildiz ichida {} qolmaydi
    for _ in range(4):
        n = re.sub(r"_\{([^{}]*)\}", lambda m: _script("{" + m.group(1) + "}", "sub"), s)
        n = re.sub(r"\^\{([^{}]*)\}", lambda m: _script("{" + m.group(1) + "}", "sup"), n)
        if n == s:
            break
        s = n

    # 3) kasr va ildiz
    def frac(m):
        a, b = m.group(1).strip(), m.group(2).strip()
        return "%s/%s" % (a if _single(a) else "(" + a + ")", b if _single(b) else "(" + b + ")")
    for _ in range(6):  # ildiz va kasr bir-birining ichida bo'lishi mumkin
        n = re.sub(r"\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}",
                   lambda m: "%s√(%s)" % (unicode_scripts("a^" + m.group(1))[1:], m.group(2)), s)
        n = re.sub(r"\\sqrt\s*\{([^{}]*)\}",
                   lambda m: "√" + (m.group(1) if _single(m.group(1)) else "(" + m.group(1) + ")"), n)
        n = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", frac, n)
        if n == s:
            break
        s = n

    # 4) buyruqlar -> belgilar (funksiya nomlari o'zgarmaydi), tozalash
    s = re.sub(r"\\([A-Za-z]+)", lambda m: _SYM.get(m.group(1), m.group(1)), s)
    s = re.sub(r"\\[,;:!]", " ", s).replace("\\ ", " ").replace("\\\\", "; ")
    s = s.replace("{", "").replace("}", "").replace("\x01", "{").replace("\x02", "}")
    s = re.sub(r"\s*(=|≤|≥|≠|≈|<|>)\s*", r" \1 ", s)
    s = re.sub(r"(?<=[\w)\u2070-\u209f])\s*-\s*(?=[\w(])", " − ", s)
    s = re.sub(r"\(\s*([^()]*?)\s*\)", lambda m: "(" + re.sub(r"\s*([=])\s*", r"\1", m.group(1)) + ")", s)
    if s.count("|") == 2:  # |  x  |  ->  |x|
        s = re.sub(r"\|\s*(.*?)\s*\|", r"|\1|", s)
    return re.sub(r"\s+", " ", s).strip()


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
