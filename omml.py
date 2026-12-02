# -*- coding: utf-8 -*-
"""
LaTeX ko'rinishidagi formulani Word'ning haqiqiy tenglamasiga (OMML) aylantiradi.

Word'da formula alohida qatorda, markazda, katta shriftda (Cambria Math) chiqadi va
foydalanuvchi uni Word ichida tahrirlay oladi.

Qo'llab-quvvatlanadi: kasr (\\frac), daraja/indeks (^ _), ildiz (\\sqrt), integral/yig'indi/
ko'paytma (\\int \\sum \\prod, chegaralari bilan), limit, yunon harflari, \\left \\right qavslar,
\\text, \\vec \\bar \\hat, funksiyalar (sin cos ln ...), asosiy belgilar.

'@' belgisi ham '\\' o'rnida qabul qilinadi (JSON ichida teskari chiziq buzilmasligi uchun).
Tushunarsiz joy bo'lsa - oddiy matn sifatida chiqariladi, hech qachon xato bermaydi.
"""

import re

from lxml import etree

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

FONT = "Cambria Math"
SIZE_HALF_POINTS = 32  # 16 pt - "katta"


def _m(tag):
    return "{%s}%s" % (M_NS, tag)


def _w(tag):
    return "{%s}%s" % (W_NS, tag)


GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}

SYMBOLS = {
    "cdot": "·", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "le": "≤", "leq": "≤",
    "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠", "approx": "≈", "equiv": "≡", "sim": "∼",
    "propto": "∝", "infty": "∞", "partial": "∂", "nabla": "∇", "to": "→", "rightarrow": "→",
    "leftarrow": "←", "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔",
    "leftrightarrow": "↔", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "supset": "⊃", "cup": "∪", "cap": "∩", "emptyset": "∅", "forall": "∀", "exists": "∃",
    "ldots": "…", "cdots": "⋯", "dots": "…", "circ": "∘", "degree": "°", "angle": "∠",
    "perp": "⊥", "parallel": "∥", "prime": "′", "ll": "≪", "gg": "≫", "oplus": "⊕",
    "otimes": "⊗", "neg": "¬", "land": "∧", "lor": "∨", "hbar": "ℏ", "ell": "ℓ",
    "mid": "∣", "star": "⋆", "bullet": "•",
}

FUNCTIONS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh",
    "tanh", "coth", "ln", "log", "lg", "exp", "min", "max", "det", "dim", "ker", "gcd",
    "sup", "inf", "arg", "deg", "mod", "Pr",
}

NARY = {"int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮", "sum": "∑", "prod": "∏",
        "bigcup": "⋃", "bigcap": "⋂"}

SPACES = {",": "\u2009", ";": "\u2005", ":": "\u2005", "!": "", " ": " ", "quad": "\u2003",
          "qquad": "\u2003\u2003"}

BLACKBOARD = {"R": "ℝ", "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "C": "ℂ", "P": "ℙ"}

ACCENTS = {"vec": "⃗", "bar": "̄", "overline": "̄", "hat": "̂", "tilde": "̃", "dot": "̇",
           "ddot": "̈"}

OPEN_DELIMS = {"(": "(", "[": "[", "\\{": "{", "{": "{", "|": "|", "\\|": "‖",
               "\\langle": "⟨", "langle": "⟨", ".": ""}
CLOSE_DELIMS = {")": ")", "]": "]", "\\}": "}", "}": "}", "|": "|", "\\|": "‖",
                "\\rangle": "⟩", "rangle": "⟩", ".": ""}


# ---------------------------------------------------------------------------
# XML yordamchilari
# ---------------------------------------------------------------------------
def _ctrl_pr(parent):
    """Belgi o'lchami: integral, kasr va qavslar ham katta chiqishi uchun."""
    ctrl = etree.SubElement(parent, _m("ctrlPr"))
    rpr = etree.SubElement(ctrl, _w("rPr"))
    fonts = etree.SubElement(rpr, _w("rFonts"))
    for a in ("ascii", "hAnsi", "cs", "eastAsia"):
        fonts.set(_w(a), FONT)
    etree.SubElement(rpr, _w("sz")).set(_w("val"), str(SIZE_HALF_POINTS))
    etree.SubElement(rpr, _w("szCs")).set(_w("val"), str(SIZE_HALF_POINTS))
    return ctrl


def _el(tag, with_pr=None):
    """with_pr: 'fPr' kabi - xususiyat bloki ochilib, ctrlPr qo'shiladi."""
    e = etree.Element(_m(tag))
    return e


def _run(text, upright=False, bold=False):
    r = etree.Element(_m("r"))
    if upright or bold:
        rpr = etree.SubElement(r, _m("rPr"))
        if upright or bold:
            sty = etree.SubElement(rpr, _m("sty"))
            sty.set(_m("val"), "bi" if (bold and not upright) else ("b" if bold else "p"))
    wpr = etree.SubElement(r, _w("rPr"))
    fonts = etree.SubElement(wpr, _w("rFonts"))
    for a in ("ascii", "hAnsi", "cs", "eastAsia"):
        fonts.set(_w(a), FONT)
    etree.SubElement(wpr, _w("sz")).set(_w("val"), str(SIZE_HALF_POINTS))
    etree.SubElement(wpr, _w("szCs")).set(_w("val"), str(SIZE_HALF_POINTS))
    t = etree.SubElement(r, _m("t"))
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return r


def _holder(tag, children):
    """<m:tag> ichiga elementlar ro'yxatini joylaydi (bo'sh bo'lsa - bo'sh run)."""
    h = etree.Element(_m(tag))
    items = [c for c in children if c is not None]
    if not items:
        items = [_run("")]
    for c in items:
        h.append(c)
    return h


# ---------------------------------------------------------------------------
# Tahlilchi
# ---------------------------------------------------------------------------
class _Parser:
    def __init__(self, source):
        self.s = source
        self.i = 0

    # -- past darajali --
    def eof(self):
        return self.i >= len(self.s)

    def skip_ws(self):
        while not self.eof() and self.s[self.i] in " \t\r\n":
            self.i += 1

    def peek(self):
        self.skip_ws()
        return self.s[self.i] if not self.eof() else ""

    def read_command_name(self):
        """'\\' dan keyingi nomni o'qiydi (i '\\' dan keyin turibdi)."""
        start = self.i
        while not self.eof() and self.s[self.i].isalpha():
            self.i += 1
        if self.i == start and not self.eof():
            self.i += 1  # \, \; \{ kabi bitta belgi
        return self.s[start:self.i]

    def read_raw_group(self):
        """{...} ichidagi xom matn (\\text uchun)."""
        self.skip_ws()
        if self.peek() != "{":
            return ""
        self.i += 1
        depth, start = 1, self.i
        while not self.eof() and depth:
            ch = self.s[self.i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            self.i += 1
        return self.s[start:self.i - 1]

    # -- ketma-ketlik --
    def parse_seq(self, stop_brace=False):
        """Elementlar ro'yxati (lxml yoki ('t', matn))."""
        out = []
        while True:
            ch = self.peek()
            if ch == "":
                break
            if ch == "}" and stop_brace:
                break
            if self._at_command("right"):
                break
            if ch in "^_":
                base = []
            else:
                base = self.parse_atom(stop_brace)
                if base is None:
                    continue
            out.extend(self.parse_scripts(base))
        return out

    def _at_command(self, name):
        self.skip_ws()
        for marker in ("\\", "@"):
            tok = marker + name
            if self.s.startswith(tok, self.i):
                nxt = self.s[self.i + len(tok): self.i + len(tok) + 1]
                if not nxt.isalpha():
                    return True
        return False

    def parse_scripts(self, base):
        sub = sup = None
        while True:
            ch = self.peek()
            if ch == "^" and sup is None:
                self.i += 1
                sup = self.parse_arg()
            elif ch == "_" and sub is None:
                self.i += 1
                sub = self.parse_arg()
            elif ch == "'":
                self.i += 1
                base = base + [("t", "′")]
            else:
                break
        if sub is None and sup is None:
            return base
        return [self._scripted(base, sub, sup)]

    def _scripted(self, base, sub, sup):
        base_el = _holder("e", self._runs(base))
        if sub is not None and sup is not None:
            node = _el("sSubSup")
            pr = etree.SubElement(node, _m("sSubSupPr"))
            _ctrl_pr(pr)
            node.append(base_el)
            node.append(_holder("sub", self._runs(sub)))
            node.append(_holder("sup", self._runs(sup)))
        elif sup is not None:
            node = _el("sSup")
            pr = etree.SubElement(node, _m("sSupPr"))
            _ctrl_pr(pr)
            node.append(base_el)
            node.append(_holder("sup", self._runs(sup)))
        else:
            node = _el("sSub")
            pr = etree.SubElement(node, _m("sSubPr"))
            _ctrl_pr(pr)
            node.append(base_el)
            node.append(_holder("sub", self._runs(sub)))
        return node

    def parse_arg(self):
        """Daraja/indeks argumenti: {...} yoki bitta belgi/buyruq."""
        ch = self.peek()
        if ch == "{":
            self.i += 1
            seq = self.parse_seq(stop_brace=True)
            if self.peek() == "}":
                self.i += 1
            return seq
        atom = self.parse_atom(False)
        return atom or []

    # -- atom --
    def parse_atom(self, stop_brace):
        ch = self.peek()
        if ch == "{":
            self.i += 1
            seq = self.parse_seq(stop_brace=True)
            if self.peek() == "}":
                self.i += 1
            return seq
        if ch in ("\\", "@"):
            self.i += 1
            if self.eof():
                return [("t", "\\")]
            return self.parse_command()
        if ch == "}":
            self.i += 1
            return None
        self.i += 1
        return [("t", self._plain(ch))]

    @staticmethod
    def _plain(ch):
        return {"-": "−", "*": "∗", "<": "<", ">": ">"}.get(ch, ch)

    def parse_command(self):
        name = self.read_command_name()

        if name in ("frac", "dfrac", "tfrac"):
            num = self.parse_arg()
            den = self.parse_arg()
            node = _el("f")
            pr = etree.SubElement(node, _m("fPr"))
            _ctrl_pr(pr)
            node.append(_holder("num", self._runs(num)))
            node.append(_holder("den", self._runs(den)))
            return [node]

        if name == "sqrt":
            deg = None
            if self.peek() == "[":
                self.i += 1
                start = self.i
                while not self.eof() and self.s[self.i] != "]":
                    self.i += 1
                deg_text = self.s[start:self.i]
                self.i += 1
                deg = [("t", deg_text)]
            body = self.parse_arg()
            node = _el("rad")
            pr = etree.SubElement(node, _m("radPr"))
            if deg is None:
                etree.SubElement(pr, _m("degHide")).set(_m("val"), "1")
            _ctrl_pr(pr)
            node.append(_holder("deg", self._runs(deg) if deg else []))
            node.append(_holder("e", self._runs(body)))
            return [node]

        if name in NARY:
            return [self._nary(NARY[name])]

        if name == "lim":
            sub = None
            if self.peek() == "_":
                self.i += 1
                sub = self.parse_arg()
            word = _run("lim", upright=True)
            if sub is None:
                return [word]
            node = _el("limLow")
            pr = etree.SubElement(node, _m("limLowPr"))
            _ctrl_pr(pr)
            node.append(_holder("e", [word]))
            node.append(_holder("lim", self._runs(sub)))
            return [node]

        if name in FUNCTIONS:
            return [_run(name, upright=True), ("t", "\u2009")]

        if name in ("text", "mathrm", "operatorname", "mbox", "textrm"):
            return [_run(self.read_raw_group(), upright=True)]

        if name in ("mathbf", "boldsymbol", "bf"):
            return [_run(self._flatten(self.parse_arg()), bold=True)]

        if name == "mathbb":
            raw = self._flatten(self.parse_arg())
            return [("t", "".join(BLACKBOARD.get(c, c) for c in raw))]

        if name in ("mathcal", "mathit", "mathscr", "it"):
            return self.parse_arg()

        if name in ACCENTS:
            body = self.parse_arg()
            node = _el("acc")
            pr = etree.SubElement(node, _m("accPr"))
            etree.SubElement(pr, _m("chr")).set(_m("val"), ACCENTS[name])
            _ctrl_pr(pr)
            node.append(_holder("e", self._runs(body)))
            return [node]

        if name == "left":
            return [self._delimited()]

        if name in GREEK:
            return [("t", GREEK[name])]

        if name in SYMBOLS:
            return [("t", SYMBOLS[name])]

        if name in SPACES:
            return [("t", SPACES[name])] if SPACES[name] else []

        if name in ("\\", "newline", "hline", "limits", "nolimits", "displaystyle", "textstyle"):
            return []

        if name in ("{", "}", "%", "&", "_", "#", "$"):
            return [("t", name)]

        return [("t", name)]  # noma'lum buyruq: nomini matn sifatida chiqaramiz

    def _nary(self, char):
        sub = sup = None
        for _ in range(2):
            ch = self.peek()
            if ch == "_" and sub is None:
                self.i += 1
                sub = self.parse_arg()
            elif ch == "^" and sup is None:
                self.i += 1
                sup = self.parse_arg()
        body = self.parse_seq_until_boundary()
        node = _el("nary")
        pr = etree.SubElement(node, _m("naryPr"))
        etree.SubElement(pr, _m("chr")).set(_m("val"), char)
        is_integral = char in "∫∬∭∮"
        etree.SubElement(pr, _m("limLoc")).set(_m("val"), "subSup" if is_integral else "undOvr")
        etree.SubElement(pr, _m("grow")).set(_m("val"), "1")
        if sub is None:
            etree.SubElement(pr, _m("subHide")).set(_m("val"), "1")
        if sup is None:
            etree.SubElement(pr, _m("supHide")).set(_m("val"), "1")
        _ctrl_pr(pr)
        node.append(_holder("sub", self._runs(sub) if sub else []))
        node.append(_holder("sup", self._runs(sup) if sup else []))
        node.append(_holder("e", self._runs(body)))
        return node

    def parse_seq_until_boundary(self):
        """Integral/yig'indi asosi: guruh yoki qator oxirigacha."""
        out = []
        depth_stop = False
        while True:
            ch = self.peek()
            if ch == "" or ch == "}" or self._at_command("right"):
                break
            if ch in "^_":
                base = []
            else:
                base = self.parse_atom(depth_stop)
                if base is None:
                    continue
            out.extend(self.parse_scripts(base))
        return out

    def _delimited(self):
        self.skip_ws()
        open_tok = self._read_delim()
        seq = self.parse_seq(stop_brace=False)
        close_tok = ""
        if self._at_command("right"):
            self.i += 1
            self.read_command_name()
            self.skip_ws()
            close_tok = self._read_delim()
        node = _el("d")
        pr = etree.SubElement(node, _m("dPr"))
        etree.SubElement(pr, _m("begChr")).set(_m("val"), OPEN_DELIMS.get(open_tok, open_tok))
        etree.SubElement(pr, _m("endChr")).set(_m("val"), CLOSE_DELIMS.get(close_tok, close_tok))
        _ctrl_pr(pr)
        node.append(_holder("e", self._runs(seq)))
        return node

    def _read_delim(self):
        if self.eof():
            return "."
        ch = self.s[self.i]
        if ch in ("\\", "@"):
            self.i += 1
            name = self.read_command_name()
            return "\\" + name if len(name) == 1 and not name.isalpha() else name
        self.i += 1
        return ch

    # -- ro'yxatni XML ga aylantirish --
    @staticmethod
    def _flatten(items):
        text = []
        for it in items or []:
            if isinstance(it, tuple):
                text.append(it[1])
        return "".join(text)

    @staticmethod
    def _runs(items):
        """('t', matn) bo'laklarini birlashtirib, run yasaydi."""
        out, buf = [], []

        def flush():
            if buf:
                out.append(_run("".join(buf)))
                buf.clear()

        for it in items or []:
            if isinstance(it, tuple):
                buf.append(it[1])
            else:
                flush()
                out.append(it)
        flush()
        return out


def latex_to_omath(latex):
    """LaTeX -> <m:oMathPara> elementi (markazlangan, alohida qator formula)."""
    latex = (latex or "").strip()
    parser = _Parser(latex)
    items = parser.parse_seq()
    para = etree.Element(_m("oMathPara"))
    ppr = etree.SubElement(para, _m("oMathParaPr"))
    etree.SubElement(ppr, _m("jc")).set(_m("val"), "center")
    omath = etree.SubElement(para, _m("oMath"))
    for el in _Parser._runs(items):
        omath.append(el)
    if len(omath) == 0:
        raise ValueError("bo'sh formula")
    return para


# ---------------------------------------------------------------------------
# Oddiy matn ko'rinishi (slaydlar va zaxira uchun)
# ---------------------------------------------------------------------------
_SUP = str.maketrans("0123456789+-n()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ⁽⁾")
_SUB = str.maketrans("0123456789+-()", "₀₁₂₃₄₅₆₇₈₉₊₋₍₎")


def _script_text(inner, table, marker):
    """Daraja/indeksni Unicode yuqori/quyi belgilar bilan yozadi; bo'lmasa ^(..) / _(..)."""
    inner = inner.strip()
    converted = inner.translate(table)
    if all(ch not in "0123456789+-n()" or converted_ch != ch
           for ch, converted_ch in zip(inner, converted)) and converted != inner:
        return converted
    if len(inner) == 1 and inner.isalpha():
        return marker + inner
    return marker + "(" + inner + ")"


def latex_to_text(latex):
    """Formulani bir qatorli oddiy Unicode matnga aylantiradi (slaydlar va zaxira uchun)."""
    s = str(latex or "").replace("@", "\\")

    s = re.sub(r"\\(?:left|right)\s*", "", s)
    for _ in range(3):
        s = re.sub(r"\\d?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"(\1)/(\2)", s)
        s = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"√(\1)", s)
        s = re.sub(r"\\(?:text|mathrm|operatorname|mathbf)\s*\{([^{}]*)\}", r"\1", s)

    def cmd(m):
        n = m.group(1)
        if n in GREEK:
            return GREEK[n]
        if n in SYMBOLS:
            return SYMBOLS[n]
        if n in NARY:
            return NARY[n]
        if n in SPACES:
            return " "
        return n  # sin, cos, lim ...

    # buyruqlar AVVAL (keyin daraja/indeks), aks holda \int_{a} kabilar yopishib qoladi
    s = re.sub(r"\\([A-Za-z]+)\s?", lambda m: cmd(m) + (" " if m.group(1) in FUNCTIONS else ""), s)
    s = re.sub(r"\^\s*\{([^{}]*)\}", lambda m: _script_text(m.group(1), _SUP, "^"), s)
    s = re.sub(r"\^\s*([0-9n])", lambda m: m.group(1).translate(_SUP), s)
    s = re.sub(r"_\s*\{([^{}]*)\}", lambda m: _script_text(m.group(1), _SUB, "_"), s)
    s = re.sub(r"_\s*([0-9])", lambda m: m.group(1).translate(_SUB), s)
    s = re.sub(r"[{}]", "", s)
    s = re.sub(r"\\.", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.replace("-", "−")


_DISPLAY_RE = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]", re.S)


def split_math(text):
    """
    Matnni [('text', ...), ('math', latex), ...] bo'laklariga ajratadi.
    $$...$$ - alohida qatordagi formula.
    """
    parts, pos = [], 0
    text = str(text or "")
    for m in _DISPLAY_RE.finditer(text):
        if m.start() > pos:
            parts.append(("text", text[pos:m.start()]))
        parts.append(("math", (m.group(1) or m.group(2)).strip()))
        pos = m.end()
    if pos < len(text):
        parts.append(("text", text[pos:]))
    return parts


def strip_math(text):
    """Matndagi $$..$$ formulalarni oddiy matnga aylantiradi (slaydlar uchun)."""
    def repl(m):
        return latex_to_text(m.group(1) or m.group(2))

    out = _DISPLAY_RE.sub(repl, str(text or ""))
    # bitta $...$ ham oddiy matnga
    out = re.sub(r"\$([^$]+)\$", lambda m: latex_to_text(m.group(1)), out)
    return out
