# -*- coding: utf-8 -*-
"""
Matematik diagrammalar uchun XAVFSIZ ifoda hisoblagichi.

AI diagramma uchun sonlarni o'zi yozmaydi (xato qilishi mumkin) - u faqat ifoda beradi,
masalan {"expr": "1/n", "start": 1, "end": 10, "cumulative": true}. Qiymatlarni shu modul
aniq hisoblaydi. Faqat sonlar, o'zgaruvchi, + - * / ** va ruxsat etilgan funksiyalar qabul qilinadi.
"""

import ast
import math

_FUNCS = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan, "exp": math.exp,
    "ln": math.log, "log": math.log10, "abs": abs, "factorial": math.factorial,
}
_CONSTS = {"pi": math.pi, "e": math.e}
_MAX_NODES = 60


class _Bad(Exception):
    pass


def _eval(node, env, depth=0):
    if depth > 20:
        raise _Bad("chuqur")
    if isinstance(node, ast.Expression):
        return _eval(node.body, env, depth + 1)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        raise _Bad("noto'g'ri son")
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise _Bad("noma'lum nom")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval(node.operand, env, depth + 1)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        a = _eval(node.left, env, depth + 1)
        b = _eval(node.right, env, depth + 1)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            return a / b
        if isinstance(node.op, ast.Pow):
            if abs(b) > 60 or abs(a) > 1e6:
                raise _Bad("daraja katta")
            return a ** b
        raise _Bad("amal")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        if len(node.args) != 1 or node.keywords:
            raise _Bad("argument")
        v = _eval(node.args[0], env, depth + 1)
        if node.func.id == "factorial":
            if not float(v).is_integer() or v < 0 or v > 100:
                raise _Bad("faktorial")
            v = int(v)
        return _FUNCS[node.func.id](v)
    raise _Bad("ruxsat etilmagan")


def evaluate(expr, var, value):
    text = str(expr).replace("^", "**").replace("×", "*").replace("−", "-").replace("÷", "/")
    tree = ast.parse(text, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
        raise _Bad("uzun ifoda")
    return float(_eval(tree, {var: value}))


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def plot_chart(spec):
    """
    spec: {"expr": "1/n", "var": "n", "start": 1, "end": 10, "cumulative": false,
           "type": "bar|line", "title": "...", "unit": ""}
    Qaytaradi: chart dict ({"type","title","labels","values","unit"}) yoki None.
    """
    if not isinstance(spec, dict) or not spec.get("expr"):
        return None
    var = str(spec.get("var") or "n").strip() or "n"
    if not var.isidentifier() or var in _FUNCS or var in _CONSTS:
        var = "n"
    start, end = _num(spec.get("start")), _num(spec.get("end"))
    if start is None or end is None:
        start, end = 1.0, 8.0
    start, end = int(start), int(end)
    if end < start or end - start > 400:
        return None
    count = end - start + 1
    step = max(1, -(-count // 10))          # ko'pi bilan ~10 ta nuqta
    points = list(range(start, end + 1, step))
    if points[-1] != end and step == 1:
        points.append(end)
    if len(points) < 2:
        return None
    values, labels = [], []
    running = 0.0
    try:
        if spec.get("cumulative"):
            # qisman yig'indilar: har bir qadamni hisobga olamiz (step bo'lsa ham to'liq yig'indi)
            acc = {}
            for n in range(start, end + 1):
                running += evaluate(spec["expr"], var, n)
                acc[n] = running
            for n in points:
                values.append(acc[n])
                labels.append(str(n))
        else:
            for n in points:
                values.append(evaluate(spec["expr"], var, n))
                labels.append(str(n))
    except (_Bad, SyntaxError, ValueError, ZeroDivisionError, OverflowError, TypeError):
        return None
    if any((v != v) or abs(v) > 1e9 for v in values):
        return None
    ctype = str(spec.get("type") or "line").lower()
    if ctype not in ("bar", "line"):
        ctype = "line"
    values = [round(v, 4) for v in values]
    return {"type": ctype, "title": str(spec.get("title") or "")[:70].strip(), "labels": labels,
            "values": values, "unit": str(spec.get("unit") or "")[:10].strip()}
