# -*- coding: utf-8 -*-
"""Sxema xizmati (Visio uchun): blok-sxema, UML sinf diagrammasi, ER diagramma, tashkiliy tuzilma.

Tizim tugun va bog'lanishlarni JSON qilib beradi. Joylashtirishni Graphviz (dot) bajaradi.
Natija: draw.io fayli (.drawio: tahrirlanadi, Visio (.vsdx), PNG, PDF ga eksport qilinadi) va tayyor PNG rasm.
"""
import html
import json
import logging
import re
import shutil
import subprocess
import textwrap

log = logging.getLogger("sxema")

KINDS = ("start", "end", "process", "decision", "io", "class", "entity", "rel", "box", "usecase")
FONT = "Liberation Sans"

STYLE = {  # kind: (dot shape, dot extra, drawio style)
    "start": ("box", 'style="rounded,filled" fillcolor="#d5e8d4" color="#82b366"',
              "rounded=1;arcSize=50;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;"),
    "end": ("box", 'style="rounded,filled" fillcolor="#f8cecc" color="#b85450"',
            "rounded=1;arcSize=50;whiteSpace=wrap;html=1;fillColor=#f8cecc;strokeColor=#b85450;"),
    "process": ("box", 'style="filled" fillcolor="#dae8fc" color="#6c8ebf"',
                "rounded=0;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;"),
    "decision": ("diamond", 'style="filled" fillcolor="#fff2cc" color="#d6b656"',
                 "rhombus;whiteSpace=wrap;html=1;fillColor=#fff2cc;strokeColor=#d6b656;"),
    "io": ("parallelogram", 'style="filled" fillcolor="#e1d5e7" color="#9673a6"',
           "shape=parallelogram;perimeter=parallelogramPerimeter;whiteSpace=wrap;html=1;fillColor=#e1d5e7;strokeColor=#9673a6;"),
    "class": ("record", 'style="filled" fillcolor="#ffffff" color="#333333"',
              "rounded=0;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacingLeft=6;fillColor=#ffffff;strokeColor=#333333;"),
    "entity": ("record", 'style="filled" fillcolor="#dae8fc" color="#6c8ebf"',
               "rounded=0;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacingLeft=6;fillColor=#dae8fc;strokeColor=#6c8ebf;"),
    "rel": ("diamond", 'style="filled" fillcolor="#fff2cc" color="#d6b656"',
            "rhombus;whiteSpace=wrap;html=1;fillColor=#fff2cc;strokeColor=#d6b656;"),
    "box": ("box", 'style="filled" fillcolor="#dae8fc" color="#6c8ebf"',
            "rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;"),
    "usecase": ("ellipse", 'style="filled" fillcolor="#d5e8d4" color="#82b366"',
                "ellipse;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;"),
}


def clean(d):
    """JSON -> (tugunlar, bog'lanishlar)."""
    nodes, seen = [], set()
    for n in (d.get("nodes") or [])[:45]:
        if not isinstance(n, dict):
            continue
        nid = re.sub(r"[^A-Za-z0-9_]", "", str(n.get("id", "")))[:20]
        text = str(n.get("t", "")).strip()[:300]
        if not nid or not text or nid in seen:
            continue
        k = str(n.get("k", "process")).lower()
        k = k if k in KINDS else "process"
        seen.add(nid)
        nodes.append({"id": nid if not nid[0].isdigit() else "n" + nid, "t": text, "k": k})
    ids = {n["id"] for n in nodes}
    edges = []
    for e in (d.get("edges") or [])[:90]:
        if not isinstance(e, dict):
            continue
        a = re.sub(r"[^A-Za-z0-9_]", "", str(e.get("a", "")))
        b = re.sub(r"[^A-Za-z0-9_]", "", str(e.get("b", "")))
        a = a if a in ids else ("n" + a if ("n" + a) in ids else "")
        b = b if b in ids else ("n" + b if ("n" + b) in ids else "")
        if a and b:
            kind = str(e.get("s", "")).lower()
            edges.append({"a": a, "b": b, "t": str(e.get("t", "")).strip()[:60],
                          "s": kind if kind in ("inherit", "dep", "plain") else ""})
    if len(nodes) < 2:
        raise ValueError("Sxema tuzilmadi")
    return nodes, edges


def _dq(s):
    return str(s).replace("\\", "/").replace('"', "'")


def _label(n):
    k, t = n["k"], n["t"]
    if k in ("class", "entity"):
        lines = [x.strip() for x in re.split(r"[\n|]+", t) if x.strip()]
        name, rest = lines[0], lines[1:]
        clean_ = lambda x: re.sub(r"[{}|<>\"\\]", " ", x)  # noqa: E731
        body = "".join(clean_(x) + "\\l" for x in rest) or " "
        return "{%s|%s}" % (clean_(name), body)
    return "\\n".join(_dq(x) for x in textwrap.wrap(t.replace("\n", " "), 22)) or _dq(t)


def to_dot(nodes, edges, rankdir="TB"):
    L = ['digraph G {', 'rankdir=%s; nodesep=0.55; ranksep=0.6; bgcolor="white";' % rankdir,
         'node [fontname="%s" fontsize=12 margin="0.18,0.1"];' % FONT,
         'edge [fontname="%s" fontsize=11 color="#333333"];' % FONT]
    for n in nodes:
        shape, extra, _ = STYLE[n["k"]]
        L.append('%s [label="%s" shape=%s %s];' % (n["id"], _label(n), shape, extra))
    for e in edges:
        attrs = []
        if e["t"]:
            attrs.append('label="%s"' % _dq(e["t"]))
        if e["s"] == "inherit":
            attrs.append("arrowhead=empty")
        elif e["s"] == "dep":
            attrs.append('style=dashed')
        elif e["s"] == "plain":
            attrs.append("arrowhead=none")
        L.append("%s -> %s [%s];" % (e["a"], e["b"], " ".join(attrs)))
    L.append("}")
    return "\n".join(L)


def _dot(src, fmt):
    exe = shutil.which("dot")
    if not exe:
        raise RuntimeError("Graphviz (dot) o'rnatilmagan")
    r = subprocess.run([exe, "-T" + fmt, "-Gdpi=130"], input=src.encode("utf-8"), capture_output=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("dot xatosi: " + r.stderr.decode("utf-8", "ignore")[:150])
    return r.stdout


def _drawio_value(n):
    k, t = n["k"], n["t"]
    if k in ("class", "entity"):
        lines = [x.strip() for x in re.split(r"[\n|]+", t) if x.strip()]
        return "<b>%s</b>%s" % (html.escape(lines[0]), ("<hr/>" + "<br/>".join(html.escape(x) for x in lines[1:])) if len(lines) > 1 else "")
    return html.escape(t.replace("\n", " "))


def render(d, rankdir="TB"):
    """(drawio_xml_bayt, png_bayt)"""
    nodes, edges = clean(d)
    src = to_dot(nodes, edges, rankdir)
    png = _dot(src, "png")
    js = json.loads(_dot(src, "json").decode("utf-8"))
    bb = [float(x) for x in js.get("bb", "0,0,100,100").split(",")]
    H = bb[3]
    geo = {}
    for o in js.get("objects", []):
        nm = o.get("name")
        if "pos" not in o or nm is None:
            continue
        px, py = [float(x) for x in o["pos"].split(",")]
        w, h = float(o["width"]) * 72.0, float(o["height"]) * 72.0
        geo[nm] = (px - w / 2.0 + 20, (H - py) - h / 2.0 + 20, w, h)
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    for n in nodes:
        if n["id"] not in geo:
            continue
        x, y, w, h = geo[n["id"]]
        cells.append('<mxCell id="%s" value="%s" style="%s" vertex="1" parent="1"><mxGeometry x="%.0f" y="%.0f" width="%.0f" height="%.0f" as="geometry"/></mxCell>'
                     % (n["id"], html.escape(_drawio_value(n), quote=True), STYLE[n["k"]][2], x, y, max(w, 60), max(h, 40)))
    for i, e in enumerate(edges):
        if e["a"] not in geo or e["b"] not in geo:
            continue
        st = "edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;endFill=1;"
        if e["s"] == "inherit":
            st = "edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;endFill=0;"
        elif e["s"] == "dep":
            st += "dashed=1;"
        elif e["s"] == "plain":
            st = "edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=none;"
        cells.append('<mxCell id="e%d" value="%s" style="%s" edge="1" parent="1" source="%s" target="%s"><mxGeometry relative="1" as="geometry"/></mxCell>'
                     % (i, html.escape(e["t"], quote=True), st, e["a"], e["b"]))
    xml = ('<mxfile host="app.diagrams.net"><diagram name="Sxema" id="sxema1"><mxGraphModel dx="1000" dy="700" grid="1" gridSize="10" '
           'guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="827" pageHeight="1169" math="0" shadow="0">'
           '<root>%s</root></mxGraphModel></diagram></mxfile>' % "".join(cells))
    return xml.encode("utf-8"), png
