# -*- coding: utf-8 -*-
"""Chizma varag'i: A1–A4 ramka + asosiy yozuv (shtamp), DXF (AutoCAD) va PDF ko'rinishi.

Hech qanday tashqi kutubxona kerak emas (DXF R12 matn formatida yoziladi; PDF uchun matplotlib).
Hamma o'lchamlar millimetrda, varaq burchagi (0,0) pastki chap.
"""
import io
import math

FORMATS = {"A1": (841, 594), "A2": (594, 420), "A3": (420, 297), "A4": (297, 210)}

# qatlamlar: nom -> (AutoCAD rang indeksi, matplotlib rangi)
LAYERS = {
    "FRAME": (7, "#000000"), "THICK": (7, "#000000"), "THIN": (7, "#000000"),
    "CENTER": (1, "#cc0000"), "DIM": (3, "#007700"), "TEXT": (7, "#000000"), "HIDDEN": (5, "#0000aa"),
}
_LAYER_ALIAS = {"asosiy": "THICK", "yo'g'on": "THICK", "thick": "THICK", "ingichka": "THIN", "thin": "THIN",
                "o'q": "CENTER", "center": "CENTER", "razmer": "DIM", "dim": "DIM", "text": "TEXT",
                "yashirin": "HIDDEN", "hidden": "HIDDEN"}


def _layer(name):
    n = str(name or "THICK").strip()
    if n.upper() in LAYERS:
        return n.upper()
    return _LAYER_ALIAS.get(n.lower(), "THICK")


class Sheet:
    def __init__(self, fmt="A3", title="", subtitle="", author="", scale="1:1", number="1", landscape=True):
        fmt = fmt if fmt in FORMATS else "A3"
        w, h = FORMATS[fmt]
        if not landscape:
            w, h = h, w
        self.fmt, self.W, self.H = fmt, w, h
        self.title, self.subtitle, self.author, self.scale, self.number = title, subtitle, author, scale, number
        self.ents = []
        self.conv = None
        # ish maydoni (GOST ramka: chapdan 20, qolganidan 5; pastda shtamp 55 mm)
        self.x0, self.y0, self.x1, self.y1 = 20, 5, w - 5, h - 5
        self.stamp_h = 55
        self.ax0, self.ay0 = self.x0 + 3, self.y0 + self.stamp_h + 3      # chizish maydoni
        self.ax1, self.ay1 = self.x1 - 3, self.y1 - 3
        self._frame()

    # ---- primitivlar
    def line(self, x1, y1, x2, y2, layer="THICK"):
        self.ents.append(("L", _layer(layer), float(x1), float(y1), float(x2), float(y2)))

    def rect(self, x, y, w, h, layer="THICK"):
        for a, b, c, d in ((x, y, x + w, y), (x + w, y, x + w, y + h), (x + w, y + h, x, y + h), (x, y + h, x, y)):
            self.line(a, b, c, d, layer)

    def circle(self, cx, cy, r, layer="THICK"):
        if r > 0:
            self.ents.append(("C", _layer(layer), float(cx), float(cy), float(r)))

    def arc(self, cx, cy, r, a1, a2, layer="THICK"):
        if r > 0:
            self.ents.append(("A", _layer(layer), float(cx), float(cy), float(r), float(a1) % 360, float(a2) % 360))

    def text(self, x, y, s, h=3.5, layer="TEXT", angle=0):
        s = str(s or "")
        if s:
            self.ents.append(("T", _layer(layer), float(x), float(y), float(h), s, float(angle)))

    def polyline(self, pts, closed=False, layer="THICK"):
        pts = list(pts)
        for i in range(len(pts) - 1):
            self.line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], layer)
        if closed and len(pts) > 2:
            self.line(pts[-1][0], pts[-1][1], pts[0][0], pts[0][1], layer)

    def dim(self, x1, y1, x2, y2, offset=8, text=None, h=3.0):
        """Chiziqli o'lcham (GOST: strelka, chiqarish chiziqlari, matn)."""
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-6:
            return
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        nx, ny = -uy, ux
        ax, ay, bx, by = x1 + nx * offset, y1 + ny * offset, x2 + nx * offset, y2 + ny * offset
        e = 2 if offset >= 0 else -2
        self.line(x1 + nx * 1.5 * (1 if offset >= 0 else -1), y1 + ny * 1.5 * (1 if offset >= 0 else -1),
                  ax + nx * e, ay + ny * e, "DIM")
        self.line(x2 + nx * 1.5 * (1 if offset >= 0 else -1), y2 + ny * 1.5 * (1 if offset >= 0 else -1),
                  bx + nx * e, by + ny * e, "DIM")
        self.line(ax, ay, bx, by, "DIM")
        for (px, py, s) in ((ax, ay, 1), (bx, by, -1)):
            for sg in (1, -1):
                self.line(px, py, px + s * ux * 3 + sg * nx * 0.6, py + s * uy * 3 + sg * ny * 0.6, "DIM")
        label = text if text is not None else ("%g" % round(L, 1))
        ang = math.degrees(math.atan2(uy, ux))
        if ang > 90 or ang < -90:
            ang += 180
        mx, my = (ax + bx) / 2 + nx * 1.2, (ay + by) / 2 + ny * 1.2
        self.text(mx - len(label) * h * 0.3 * ux, my - len(label) * h * 0.3 * uy, label, h, "DIM", ang)

    # ---- ramka va shtamp
    def _frame(self):
        self.ents.append(("L", "FRAME", 0.0, 0.0, float(self.W), 0.0))
        self.ents.append(("L", "FRAME", float(self.W), 0.0, float(self.W), float(self.H)))
        self.ents.append(("L", "FRAME", float(self.W), float(self.H), 0.0, float(self.H)))
        self.ents.append(("L", "FRAME", 0.0, float(self.H), 0.0, 0.0))
        x0, y0, x1, y1 = self.x0, self.y0, self.x1, self.y1
        for a, b, c, d in ((x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)):
            self.ents.append(("L", "THICK", float(a), float(b), float(c), float(d)))
        # shtamp 185 x 55, o'ng pastda
        sw, sh = 185.0, float(self.stamp_h)
        sx, sy = x1 - sw, y0
        self.ents.append(("L", "THICK", sx, sy + sh, x1, sy + sh))
        self.ents.append(("L", "THICK", sx, sy, sx, sy + sh))
        cols = [sx + 7, sx + 17, sx + 40, sx + 55, sx + 65, sx + 120]
        for c in cols[:4]:
            self.ents.append(("L", "THIN", c, sy, c, sy + 30))
        rows = [sy + 5 * i for i in range(1, 6)]
        for r in rows:
            self.ents.append(("L", "THIN", sx, r, sx + 65, r))
        self.ents.append(("L", "THICK", sx + 65, sy, sx + 65, sy + sh))
        self.ents.append(("L", "THIN", sx + 65, sy + 15, x1, sy + 15))
        self.ents.append(("L", "THIN", sx + 65, sy + 30, x1, sy + 30))
        self.ents.append(("L", "THIN", sx, sy + 30, x1, sy + 30))
        self.ents.append(("L", "THIN", sx + 120, sy, sx + 120, sy + 30))
        self.ents.append(("L", "THIN", sx + 135, sy, sx + 135, sy + 15))
        self.ents.append(("L", "THIN", sx + 150, sy, sx + 150, sy + 15))
        for i, lab in enumerate(("Chizdi", "Tekshirdi", "", "T.kontr.", "Tasdiq.")):
            if lab:
                self.ents.append(("T", "TEXT", sx + 1.0, sy + 5 * (4 - i) + 1.2, 2.2, lab, 0.0))
        self.ents.append(("T", "TEXT", sx + 66.5, sy + 40, 6.0, self.title[:46], 0.0))
        self.ents.append(("T", "TEXT", sx + 66.5, sy + 33, 3.5, self.subtitle[:60], 0.0))
        self.ents.append(("T", "TEXT", sx + 66.5, sy + 20, 4.0, self.author[:30], 0.0))
        self.ents.append(("T", "TEXT", sx + 66.5, sy + 2, 3.0, "Masshtab: " + str(self.scale), 0.0))
        self.ents.append(("T", "TEXT", sx + 121.5, sy + 20, 3.0, "Varaq: " + str(self.number), 0.0))
        self.ents.append(("T", "TEXT", sx + 121.5, sy + 2, 3.0, self.fmt, 0.0))
        if self.author:
            self.ents.append(("T", "TEXT", sx + 18.0, sy + 21.2, 2.4, self.author[:14], 0.0))

    # ---- chiqarish
    def to_dxf(self):
        out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4",
               "0", "ENDSEC", "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", str(len(LAYERS))]
        for name, (col, _) in LAYERS.items():
            out += ["0", "LAYER", "2", name, "70", "0", "62", str(col), "6", "CONTINUOUS"]
        out += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
        for e in self.ents:
            k, ly = e[0], e[1]
            if k == "L":
                out += ["0", "LINE", "8", ly, "10", "%.3f" % e[2], "20", "%.3f" % e[3], "30", "0",
                        "11", "%.3f" % e[4], "21", "%.3f" % e[5], "31", "0"]
            elif k == "C":
                out += ["0", "CIRCLE", "8", ly, "10", "%.3f" % e[2], "20", "%.3f" % e[3], "30", "0", "40", "%.3f" % e[4]]
            elif k == "A":
                out += ["0", "ARC", "8", ly, "10", "%.3f" % e[2], "20", "%.3f" % e[3], "30", "0", "40", "%.3f" % e[4],
                        "50", "%.3f" % e[5], "51", "%.3f" % e[6]]
            elif k == "T":
                out += ["0", "TEXT", "8", ly, "10", "%.3f" % e[2], "20", "%.3f" % e[3], "30", "0", "40", "%.3f" % e[4],
                        "1", _dxf_text(self._c(e[5])), "50", "%.3f" % e[6]]
        out += ["0", "ENDSEC", "0", "EOF"]
        return ("\r\n".join(out) + "\r\n").encode("ascii", "replace")

    def _c(self, t):
        try:
            return self.conv(t) if self.conv else t
        except Exception:  # noqa: BLE001
            return t

    def draw_mpl(self, ax):
        ax.set_xlim(0, self.W)
        ax.set_ylim(0, self.H)
        ax.set_aspect("equal")
        ax.axis("off")
        lw = {"THICK": 1.0, "FRAME": 0.3, "THIN": 0.35, "CENTER": 0.35, "DIM": 0.35, "TEXT": 0.3, "HIDDEN": 0.4}
        for e in self.ents:
            k, ly = e[0], e[1]
            col = LAYERS.get(ly, (7, "#000"))[1]
            if k == "L":
                st = "--" if ly == "HIDDEN" else ("-." if ly == "CENTER" else "-")
                ax.plot([e[2], e[4]], [e[3], e[5]], color=col, lw=lw.get(ly, 0.6), ls=st, solid_capstyle="butt")
            elif k == "C":
                t = [i * math.pi / 90 for i in range(181)]
                ax.plot([e[2] + e[4] * math.cos(a) for a in t], [e[3] + e[4] * math.sin(a) for a in t],
                        color=col, lw=lw.get(ly, 0.6))
            elif k == "A":
                a1, a2 = e[5], e[6]
                if a2 <= a1:
                    a2 += 360
                n = max(8, int((a2 - a1) / 2))
                ts = [math.radians(a1 + (a2 - a1) * i / n) for i in range(n + 1)]
                ax.plot([e[2] + e[4] * math.cos(a) for a in ts], [e[3] + e[4] * math.sin(a) for a in ts],
                        color=col, lw=lw.get(ly, 0.6))
            elif k == "T":
                ax.text(e[2], e[3], self._c(e[5]), fontsize=max(2.0, e[4] * 72 / 25.4 * 0.95), color=col,
                        rotation=e[6], rotation_mode="anchor", va="baseline", ha="left")


def _dxf_text(s):
    """AutoCAD TEXT: ASCII bo'lmagan belgilar \\U+XXXX ko'rinishida (kirill, Ö Ğ Ş Ç ham to'g'ri ochiladi)."""
    s = str(s).replace("\n", " ")[:200]
    return "".join(ch if ord(ch) < 128 else "\\U+%04X" % ord(ch) for ch in s)


def sheets_to_pdf(sheets):
    """Hamma varaqlar -> bitta PDF (har varaq o'z o'lchamida). Baytlar yoki None."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages
    except Exception:  # noqa: BLE001
        return None
    buf = io.BytesIO()
    with PdfPages(buf) as pdf:
        for sh in sheets:
            fig = plt.figure(figsize=(sh.W / 25.4, sh.H / 25.4))
            ax = fig.add_axes([0, 0, 1, 1])
            sh.draw_mpl(ax)
            pdf.savefig(fig)
            plt.close(fig)
    return buf.getvalue()


def from_spec(spec, fmt, author="", landscape=True):
    """AI bergan JSON (varaq tavsifi) -> Sheet. Noto'g'ri elementlar tashlab yuboriladi."""
    sh = Sheet(fmt, title=str(spec.get("title") or "Chizma")[:60], subtitle=str(spec.get("subtitle") or "")[:80],
               author=author, scale=str(spec.get("scale") or "1:1"), number=str(spec.get("number") or "1"),
               landscape=landscape)

    def num(v, d=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return d

    for e in (spec.get("entities") or [])[:600]:
        if not isinstance(e, dict):
            continue
        t = str(e.get("t") or "").lower()
        ly = e.get("layer") or "THICK"
        # koordinatalar chizish maydoniga nisbatan (0,0 = maydonning pastki chap burchagi)
        ox, oy = sh.ax0, sh.ay0
        if t == "line":
            sh.line(ox + num(e.get("x1")), oy + num(e.get("y1")), ox + num(e.get("x2")), oy + num(e.get("y2")), ly)
        elif t == "rect":
            sh.rect(ox + num(e.get("x")), oy + num(e.get("y")), num(e.get("w")), num(e.get("h")), ly)
        elif t == "circle":
            sh.circle(ox + num(e.get("cx")), oy + num(e.get("cy")), num(e.get("r")), ly)
        elif t == "arc":
            sh.arc(ox + num(e.get("cx")), oy + num(e.get("cy")), num(e.get("r")), num(e.get("a1")), num(e.get("a2")), ly)
        elif t == "text":
            sh.text(ox + num(e.get("x")), oy + num(e.get("y")), e.get("s"), num(e.get("h"), 3.5), "TEXT")
        elif t == "dim":
            sh.dim(ox + num(e.get("x1")), oy + num(e.get("y1")), ox + num(e.get("x2")), oy + num(e.get("y2")),
                   num(e.get("offset"), 8), e.get("text"))
        elif t == "polyline":
            pts = [(ox + num(p[0]), oy + num(p[1])) for p in (e.get("pts") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
            sh.polyline(pts, bool(e.get("closed")), ly)
    return sh
