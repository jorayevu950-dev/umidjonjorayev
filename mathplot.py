# -*- coding: utf-8 -*-
"""
Matematik grafik uchun ma'lumot: AI faqat ifoda yozadi (masalan «1/n»), qiymatlarni KOD hisoblaydi.
Natija slaydning odatiy diagrammasi (chart) formatida qaytadi - matplotlib shart emas.
Ifoda AST orqali xavfsiz baholanadi (import, atribut, chaqiruv - faqat ruxsat etilgan funksiyalar).
"""
import ast
import math
import operator as op
import re

_BIN = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv,
        ast.Pow: op.pow, ast.Mod: op.mod}
_UN = {ast.USub: op.neg, ast.UAdd: op.pos}
_FUN = {"sin": math.sin, "cos": math.cos, "tan": math.tan, "exp": math.exp, "ln": math.log,
        "log": math.log, "sqrt": math.sqrt, "abs": abs, "atan": math.atan, "sinh": math.sinh,
        "cosh": math.cosh, "tanh": math.tanh, "factorial": math.factorial}
_CONST = {"pi": math.pi, "e": math.e}
_VARS = ("n", "x", "k", "t")


def _ev(node, var, val, depth=0):
    if depth > 30:
        raise ValueError("chuqur")
    if isinstance(node, ast.Expression):
        return _ev(node.body, var, val, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == var:
            return val
        if node.id in _CONST:
            return _CONST[node.id]
        raise ValueError("noma'lum nom")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _ev(node.left, var, val, depth + 1), _ev(node.right, var, val, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(b) > 60 or abs(a) > 1e6):
            raise ValueError("katta daraja")
        return _BIN[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
        return _UN[type(node.op)](_ev(node.operand, var, val, depth + 1))
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUN
            and len(node.args) == 1 and not node.keywords):
        a = _ev(node.args[0], var, val, depth + 1)
        if node.func.id == "factorial":
            if not (0 <= a <= 20) or a != int(a):
                raise ValueError("factorial")
            a = int(a)
        return _FUN[node.func.id](a)
    raise ValueError("ruxsat yo'q")


def _prep(expr):
    s = str(expr or "").strip().lower().replace("^", "**").replace("·", "*").replace("×", "*")
    s = s.replace("−", "-").replace(",", ".")
    s = re.sub(r"(\d)\s*([a-z(])", r"\1*\2", s)          # 2n -> 2*n
    s = re.sub(r"\)\s*(\(|[a-z\d])", r")*\1", s)            # (a)(b)
    if len(s) > 80 or not s:
        raise ValueError("uzun")
    return s


def _fmt(v):
    return f"{v:.3g}" if abs(v) < 1000 else f"{v:.0f}"


def build_chart(plot):
    """plot: {"expr","kind":"terms|partial_sums|function","start","end","title","unit"} -> chart dict yoki None."""
    if not isinstance(plot, dict):
        return None
    try:
        expr = _prep(plot.get("expr"))
        tree = ast.parse(expr, mode="eval")
        var = next((v for v in _VARS if re.search(rf"\b{v}\b", expr)), "n")
        kind = str(plot.get("kind") or "terms").lower()
        start = float(plot.get("start", 1))
        end = float(plot.get("end", start + 7))
        if kind in ("terms", "partial_sums"):
            a, b = int(start), int(end)
            b = min(b, a + 11)
            if b - a < 2:
                b = a + 7
            xs = list(range(a, b + 1))
            ys, acc = [], 0.0
            for n in xs:
                t = _ev(tree, var, n)
                acc += t
                ys.append(acc if kind == "partial_sums" else t)
            labels = [str(n) for n in xs]
        else:
            if not end > start:
                end = start + 6
            steps = 8
            xs = [start + (end - start) * i / steps for i in range(steps + 1)]
            ys = [_ev(tree, var, x) for x in xs]
            labels = [_fmt(x) for x in xs]
    except Exception:  # noqa: BLE001
        return None
    if any((not isinstance(y, (int, float))) or y != y or abs(y) > 1e9 for y in ys):
        return None
    if max(ys) - min(ys) < 1e-9:
        return None
    ys = [round(float(y), 4) for y in ys]
    title = str(plot.get("title") or "").strip()[:70]
    if not title:
        title = {"terms": f"a({var}) = {plot.get('expr')}", "partial_sums": f"S({var}) qismiy yig'indilar"}.get(kind, f"y = {plot.get('expr')}")
    return {"type": "line", "title": title, "labels": labels, "values": ys,
            "unit": str(plot.get("unit") or "").strip()[:10], "computed": True}
