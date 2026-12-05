# -*- coding: utf-8 -*-
"""
Masala yechish moduli (Telegramga bog'liq emas).

1. analyze() - masala rasmini o'qiydi, mavzuga mosligini tekshiradi va
               murakkablik darajasini aniqlaydi (narx shundan olinadi).
2. solve()   - masalani Claude bilan yechadi (JSON tuzilma qaytaradi).
3. make_pdf()- tuzilmadan chiroyli PDF yasaydi (sxema, epyura va grafiklar bilan).

Claude chaqiruvi uchun config.ANTHROPIC_API_KEY ishlatiladi.
Ixtiyoriy muhit o'zgaruvchilari (Railway Variables):
  SOLVE_MODEL           - yechish modeli (standart: config.ANTHROPIC_MODEL)
  SOLVE_MODEL_HARD      - "qiyin" masalalar uchun model (standart: SOLVE_MODEL)
  SOLVE_ANALYZE_MODEL   - rasmni baholash modeli (standart: SOLVE_MODEL)
  SOLVE_THINKING_BUDGET - Claude "o'ylab" yechishi uchun token (standart 5000; 0 = o'chiq)
  SOLVE_VERIFY          - 1 (standart) = yechim ikkinchi marta mustaqil tekshiriladi; 0 = o'chiq
"""

import ast
import base64
import html
import io
import json
import logging
import math
import os
import re
import time
import unicodedata

import config
from ai_engine import AIError, _http_json, _parse_json

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Fanlar va narxlar
# ---------------------------------------------------------------------------
SUBJECTS = {
    "mq": {"name": "Materiallar qarshiligi", "icon": "🏗", "mech": True,
           "hint": "Masalan: cho'zilish-siqilish (N va σ epyuralari), buralish, egilish "
                   "(Q va M epyuralari), kesim geometrik xarakteristikalari, mustahkamlikka hisob."},
    "tm": {"name": "Nazariy mexanika", "icon": "⚙️", "mech": True,
           "hint": "Masalan: statika (tayanch reaksiyalari), kinematika (nuqta va qattiq jism harakati), "
                   "dinamika, Dalamber prinsipi, virtual ko'chishlar."},
    "om": {"name": "Oliy matematika", "icon": "➕", "mech": False,
           "hint": "Masalan: matematik analiz (limit, hosila, aniq/aniqmas integral, qatorlar, "
                   "differensial tenglamalar) yoki analitik geometriya (to'g'ri chiziq, tekislik, egri chiziqlar)."},
    "fiz": {"name": "Fizika", "icon": "⚛️", "mech": False,
            "hint": "Masalan: mexanika, molekulyar fizika va termodinamika, elektr va magnetizm, optika."},
    "other": {"name": "Boshqa fan", "icon": "📚", "mech": False, "hint": ""},
}

DIFFICULTY = ("oson", "ortacha", "qiyin")
DIFF_LABEL = {"oson": "Oson", "ortacha": "O'rtacha", "qiyin": "Qiyin"}

# so'mda. Fizika va boshqa fanlar uchun murakkablikdan qat'i nazar bitta narx.
PRICES = {
    "om": {"oson": 15000, "ortacha": 18000, "qiyin": 20000},
    "mq": {"oson": 20000, "ortacha": 22000, "qiyin": 25000},
    "tm": {"oson": 20000, "ortacha": 22000, "qiyin": 25000},
    "fiz": {"oson": 15000, "ortacha": 15000, "qiyin": 15000},
    "other": {"oson": 15000, "ortacha": 15000, "qiyin": 15000},
}


def fmt(n):
    return f"{int(n):,}".replace(",", " ")


def price_for(code, difficulty):
    tiers = PRICES.get(code) or PRICES["other"]
    return int(tiers.get(difficulty) or tiers["ortacha"])


def prices_html():
    mq, om = PRICES["mq"], PRICES["om"]
    return (
        "💵 <b>Narxlar</b> (masala murakkabligini AI aniqlaydi):\n"
        f"• Materiallar qarshiligi va Nazariy mexanika: oson <b>{fmt(mq['oson'])}</b> · "
        f"o'rtacha <b>{fmt(mq['ortacha'])}</b> · qiyin <b>{fmt(mq['qiyin'])}</b> so'm\n"
        f"• Oliy matematika: oson <b>{fmt(om['oson'])}</b> · "
        f"o'rtacha <b>{fmt(om['ortacha'])}</b> · qiyin <b>{fmt(om['qiyin'])}</b> so'm\n"
        f"• Fizika va boshqa fanlar: <b>{fmt(PRICES['fiz']['oson'])}</b> so'm"
    )


def fixed_price(code):
    tiers = PRICES.get(code) or PRICES["other"]
    return len(set(tiers.values())) == 1


# ---------------------------------------------------------------------------
# Namuna (materiallar qarshiligi / nazariy mexanika uchun)
# ---------------------------------------------------------------------------
MECH_SAMPLE = """\
NAMUNA (Materiallar qarshiligi, 1-topshiriq: cho'zilish-siqilish, 7-sxema, 16-variant)
Sarlavha: "Materiallar qarshiligi. 1-topshiriq: cho'zilish-siqilish" / "7-sxema, 16-variant: N va σ epyuralari (xususiy og'irlik hisobga olingan)"
Berilgan: a = 1,8 m; b = c = 2,4 m; F = 18 sm² = 18·10⁻⁴ m²; k = 2,2 (kF = 39,6·10⁻⁴ m²); P1 = 0,2 kN; P2 = 0,5 kN; P3 = 0; γ = 78 kN/m³.
1-bet: SXEMA (a, b, c qismlari, kF, F, kF kesim yuzalari, P1, P2 kuchlar, o'lchamlar) va yonida N, kN hamda σ, kN/m² EPYURALARI (qiymatlar yozilgan),
       belgi qoidasi (+) cho'zilish, so'ng jadval: Kesim | z, m | N, kN | σ, kN/m².
2-bet: "Hisob"
  1) Xususiy og'irliklar (G = A·L·γ): G(a) = kF·a·γ = 39,6·10⁻⁴·1,8·78 = 0,556 kN ...
  2) Bo'ylama kuch N (z — erkin uchdan; cho'zilish +):
     I-I (a qismi), 0 ≤ z1 ≤ 1,8 m: N(z1) = kF·γ·z1; N(0) = 0; N(1,8) = 0,556 kN
     II-II (b qismi), 0 ≤ z2 ≤ 2,4 m: N(z2) = G(a) − P2 + F·γ·z2; N(0) = 0,556 − 0,5 = 0,056 kN ...
  3) Normal kuchlanish σ = N / A: har bir qism uchun boshi va oxiridagi qiymatlar
  4) Tekshiruv: R = G(a) + G(b) + G(c) − P1 − P2 = 0,934 kN = N(c, yuqori) ✓
  5) Xulosa: σmax = 235,9 kN/m² (≈ 0,236 MPa), tayanchda; epyuradagi sakrashlar sabablari
  Qabul qilinganlar: γ = 78 kN/m³; P3 = 0 (jadval katagi bo'sh); P1 va P2 qo'yilgan joylar va yo'nalishlari.
3-bet: "Mutlaq uzayish va ko'chishlar": sxema va u(z) epyurasi, har qism uchun Δl formulasi va hisobi,
       umumiy Δl, chegaralardagi ko'chishlar.
USLUB: har bir bosqichda formula + o'rniga qo'yilgan sonlar + natija (birligi bilan); oxirida tekshiruv va xulosa.
"""

GENERAL_STRUCTURE = (
    "Tuzilma: Berilgan → Yechish (raqamlangan bosqichlar: nima qilinyapti, formula, o'rniga qo'yish, natija) "
    "→ Tekshiruv → Javob."
)

# ---------------------------------------------------------------------------
# Claude chaqiruvi
# ---------------------------------------------------------------------------


def _model(kind, difficulty=None):
    base = (os.environ.get("SOLVE_MODEL") or config.ANTHROPIC_MODEL or "claude-sonnet-5-5").strip()
    if kind == "analyze":
        return (os.environ.get("SOLVE_ANALYZE_MODEL") or base).strip()
    if difficulty == "qiyin":
        return (os.environ.get("SOLVE_MODEL_HARD") or base).strip()
    return base


def _models(primary):
    out = [primary]
    for m in config.ANTHROPIC_MODEL_FALLBACKS:
        if m and m not in out:
            out.append(m)
    return out


def _claude(model, system, content, max_tokens, timeout=240, thinking_budget=0):
    if not config.ANTHROPIC_API_KEY:
        raise AIError("Claude kaliti (ANTHROPIC_API_KEY) sozlanmagan")
    url = config.ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages"
    payload = {
        "model": model,
        "max_tokens": int(max_tokens),
        "system": system,
        "messages": [{"role": "user", "content": content}],
    }
    if thinking_budget and thinking_budget >= 1024:
        payload["thinking"] = {"type": "enabled", "budget_tokens": int(thinking_budget)}
        payload["max_tokens"] = int(max_tokens) + int(thinking_budget)
    else:
        payload["thinking"] = {"type": "disabled"}
    headers = {
        "content-type": "application/json",
        "x-api-key": config.ANTHROPIC_API_KEY,
        "anthropic-version": config.ANTHROPIC_VERSION,
    }
    data = None
    for attempt in range(4):
        try:
            data = _http_json(url, payload, headers, timeout=timeout)
            break
        except AIError as exc:
            low = str(exc).lower()
            if exc.status == 400 and "thinking" in low and "thinking" in payload:
                payload.pop("thinking", None)
                continue
            if exc.status in (429, 500, 502, 503, 529) and attempt < 3:
                time.sleep(3 + attempt * 4)
                continue
            raise
    if data is None:
        raise AIError("Tizim javob bermadi")
    text = "".join(
        b.get("text", "") for b in (data.get("content") or [])
        if isinstance(b, dict) and b.get("type") == "text"
    )
    if data.get("stop_reason") == "max_tokens":
        raise AIError("Javob juda uzun bo'lib kesilib qoldi")
    if not text.strip():
        raise AIError("Bo'sh javob")
    return text


def _call_models(primary, system, content, max_tokens, timeout=240, thinking_budget=0):
    last = None
    for m in _models(primary):
        try:
            return _claude(m, system, content, max_tokens, timeout, thinking_budget)
        except AIError as exc:
            last = exc
            log.warning("Claude (%s) xato: %s", m, str(exc)[:200])
    raise last or AIError("Tizim javob bermadi")


def prep_image(raw):
    """Rasmni Claude uchun tayyorlaydi: JPEG, eng uzun tomoni 1800 px. (bytes, media_type)."""
    from PIL import Image, ImageOps
    img = Image.open(io.BytesIO(raw))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((1800, 1800))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue(), "image/jpeg"


def _img_block(raw, mt):
    return {"type": "image", "source": {"type": "base64", "media_type": mt,
                                        "data": base64.b64encode(raw).decode()}}


def _lang_word(lang):
    return {"ru": "rus tilida", "en": "ingliz tilida"}.get(lang, "o'zbek tilida (lotin yozuvi)")


# ---------------------------------------------------------------------------
# 1. Tahlil: o'qiladimi, mavzuga mosmi, qanchalik qiyin
# ---------------------------------------------------------------------------
_ANALYZE_SYSTEM = (
    "Sen universitet o'qituvchisisan. Talaba masalaning rasmini yubordi. Rasmni baholab, "
    "FAQAT bitta JSON ob'ekti qaytar (markdown va izohsiz):\n"
    '{"readable": true|false, "on_topic": true|false, "difficulty": "oson"|"ortacha"|"qiyin", '
    '"summary": "masala mazmuni 1-2 gapda", "reason": "readable yoki on_topic false bo\'lsa qisqa sabab"}\n'
    "Qoidalar:\n"
    "- readable=false: rasmda masala yo'q, juda xira/kesilgan yoki shartini o'qib bo'lmaydi.\n"
    "- on_topic=true: masala berilgan fan va mavzuga tegishli. Faqat aniq boshqa fan/mavzu bo'lsa false.\n"
    "- difficulty: oson = 1-3 qadam, bitta formula/amal; ortacha = 4-7 qadam, bir necha formula yoki bo'lim; "
    "qiyin = 8+ qadam, bir necha qism (masalan: bir nechta epyura, ko'p bosqichli hisob, murakkab integral/tenglama, "
    "bir nechta savol), yoki chizma/grafik talab qilinadi.\n"
    "- Masalani yechma, faqat bahola."
)


def analyze(code, fan, topic, raw_img, mt, lang="uz"):
    content = [
        {"type": "text", "text": f"Fan: {fan}\nMavzu: {topic}\nSummary va reason {_lang_word(lang)} yoz."},
        _img_block(raw_img, mt),
    ]
    text = _call_models(_model("analyze"), _ANALYZE_SYSTEM, content, 600, timeout=60)
    data = _parse_json(text)
    diff = str(data.get("difficulty") or "").lower().replace("'", "").replace("’", "")
    if diff not in DIFFICULTY:
        diff = "ortacha"
    return {
        "readable": bool(data.get("readable", True)),
        "on_topic": bool(data.get("on_topic", True)),
        "difficulty": diff,
        "summary": str(data.get("summary") or "")[:400],
        "reason": str(data.get("reason") or "")[:300],
    }


# ---------------------------------------------------------------------------
# 2. Yechish
# ---------------------------------------------------------------------------
_SOLVE_SYSTEM = """\
Sen {fan} fanidan tajribali universitet o'qituvchisisan (O'zbekiston, transport oliy ta'limi talabalari uchun). \
Talaba masalaning rasmini va MAVZUsini yubordi. Masalani to'liq, aniq va tushunarli yechib, FAQAT bitta JSON ob'ekti qaytar \
(markdown, ``` belgilari va qo'shimcha izohsiz). Yechim {lang} yoziladi.

QOIDALAR
1. Faqat berilgan MAVZU doirasidagi usul va formulalardan foydalan. Mavzudan tashqari usulga o'tma.
2. Rasmdagi hamma berilganlarni (sonlar, birliklar, sxema, o'lchamlar, kuchlar) diqqat bilan o'qi. \
Aniq o'qib bo'lmaydigan yoki yetishmayotgan qiymatni o'ylab topma: eng mantiqiy qiymatni qabul qil va "assumptions" ga yoz.
3. ANIQLIK: oraliqlar (intervallar), chegaralar va sonli natijalar aniq bo'lsin, har bir kattalik birligi bilan. \
Yaxlitlash: 3-4 ta ma'noli raqam (bir xil qoidada). Oraliqlar ko'rsatilgan joyda ularni aniq yoz (masalan 0 ≤ z ≤ 1,8 m).
4. TUSHUNARLILIK: oddiy tilda. Har bir bosqich: qisqa izoh (nima qilinyapti va nima uchun), keyin formula, \
o'rniga qo'yilgan sonlar va natija. Qisqa, lekin bosqich tashlab ketilmasin.
5. Oxirida albatta TEKSHIRUV (mustaqil usul bilan: muvozanat, teskari qo'yish, chegaraviy holat) va JAVOB.
6. Formulalar oddiy Unicode matnda: x², x₁, √(…), ∫, Σ, π, σ, τ, Δ, ≤, ≥, ≠, ≈, ·, ×, →, ∞, ⁻⁶. \
LaTeX ($, \\frac, \\sqrt) ISHLATMA. Emoji ishlatma. Kasr: (a+b)/(c+d). Qatorlar qisqa bo'lsin.
7. Hisoblarni ehtiyotkorlik bilan bajar; natijalarni ikki marta tekshir.
8. Hujjat TOZA YAKUNIY yechim bo'lsin. Hisoblash paytida xato yoki ziddiyat topsang, uni avval o'zing ichingda to'g'rila, hujjatga faqat to'g'ri yechimni yoz. "Tuzatilgan hisob", "qayta tekshirish natijasi", "xato bo'lsa..." kabi bo'limlar yoki o'zini tuzatuvchi gaplar BO'LMASIN. Tekshiruv bandi muvaffaqiyatli bajarilgan bo'lsin (natijalar mos kelsin).
9. ANIQ KATTALIK VA ANIQ QIYMAT: to'ldirilmagan belgi ('?', '...', 'P?', 'N_tepa') va noaniq iboralar ('taxminan', 'sxemadagi strelkalar bo'yicha', 'rasmga qarab') ishlatma. Har bir kuch, uzunlik, yuza, burchak, yo'nalish (yuqoriga/pastga, cho'zilish/siqilish) aniq son va birlik bilan yozilsin. Rasmdagi qiymat noaniq bo'lsa, eng ehtimolli qiymatni tanla, "assumptions" da ayt, ammo hujjat matnida aniq son ishlat.
10. MATRITSA: matritsani ro'yxat ([[1,2],[3,4]]) yoki to'g'ri chiziqli matn ko'rinishida yozma. Matritsa yoki determinant bor \
qatorni {{"row": ["A =", {{"m": [[1,0,1],[3,1,2],[0,1,-1]]}}, ", det A = 0"]}} shaklida ber (PDF da qavslar bilan chiziladi). \
"m" — qatorlar ro'yxati; determinant uchun {{"m": [...], "br": "bar"}}, kvadrat qavs uchun "br": "bracket". \
Bir qatorga bir nechta matritsa qo'yish mumkin: ["A·B =", {{"m":...}}, "=", {{"m":...}}]. Bunday "row" elementlari \
"given", "lines" va "answer" ichida ishlaydi.
11. INDEKS: pastki va yuqori indekslarni a_ij, x_1, P_2, A^T, A^(-1), 10^(-4) ko'rinishida yoz — PDF ularni haqiqiy \
indeks qilib chizadi. Matritsa elementlarida ham shunday (a_11, a_ij).
{sample_rule}

JSON TUZILMASI
{{
 "title": "sarlavha (fan, topshiriq/mavzu)",
 "subtitle": "qisqa tavsif (variant, nima topiladi)",
 "given": ["Berilgan qiymatlar, har biri alohida qator"],
 "sections": [
   {{"heading": "1) Bosqich nomi",
     "lines": ["qator", "§ kichik sarlavha (bold bo'ladi)", "• ro'yxat elementi"],
     "table": {{"headers": ["Kesim", "z, m"], "rows": [["a", "0"]]}},
     "figure": {{...}}
   }}
 ],
 "answer": ["Javob / xulosa qatorlari (yakuniy natijalar birligi bilan)"],
 "assumptions": ["Qabul qilinganlar (bo'sh bo'lishi mumkin)"]
}}
"table" va "figure" ixtiyoriy. Birinchi bo'limga masala sxemasi/chizmasini (mavjud bo'lsa) "figure" qilib qo'y.

CHIZMA (figure) — ikki xil:
A) "kind": "draw" — sxema, epyura, kuch diagrammasi. Koordinata: boshi chap-pastda, y yuqoriga, 1 birlik ≈ 1 pt. \
"width" ≤ 480, "height" ≤ 320 (odatda 420x240). "caption" — rasm osti yozuvi.
   "items": [
     {{"t":"rect","x":10,"y":10,"w":40,"h":80,"fill":"#e8eef7"}}  (rect: w, h = o'lcham; chiziq qalinligi "lw"),
     {{"t":"line","x1":0,"y1":0,"x2":100,"y2":0,"lw":1,"dash":true}},
     {{"t":"arrow","x1":50,"y1":100,"x2":50,"y2":70}},
     {{"t":"dim","x1":10,"y1":5,"x2":90,"y2":5,"s":"a = 1,8 m"}},
     {{"t":"poly","pts":[[0,0],[40,30],[80,30]],"fill":"#cfe3ff","closed":true}},
     {{"t":"circle","x":30,"y":30,"r":3,"fill":"#000000"}},
     {{"t":"hatch","x1":0,"y1":200,"x2":80,"y2":200,"dx":5,"dy":6}},
     {{"t":"text","x":50,"y":20,"s":"P₁ = 0,2 kN","size":9,"anchor":"middle","bold":false}}
   ]
   Epyuralarni "poly" bilan (o'q chizig'idan qiymatgacha yopiq shakl) chiz va qiymatlarni "text" bilan yoz. \
Bir nechta epyurani yonma-yon joylashtir. Matnlar bir-birining ustiga tushmasin.
B) "kind": "graph" — funksiya grafigi:
   {{"kind":"graph","caption":"y = x² − 4","xmin":-3,"xmax":3,"ymin":-5,"ymax":6,
     "curves":[{{"expr":"x**2-4","label":"y = x² − 4"}}, {{"points":[[0,0],[1,2]],"label":"..."}}],
     "points":[{{"x":2,"y":0,"label":"(2; 0)"}}], "vlines":[0], "hlines":[0]}}
   "expr" faqat x bilan, Python sintaksisida: + - * / ** sin cos tan exp log sqrt abs pi e.
Chizma kerak bo'lmasa (oddiy hisob) "figure" qo'shma. Mexanika masalalarida sxema va epyuralar odatda KERAK.
"""


def _sample_rule(code, has_sample):
    if has_sample:
        return ("12. Talaba NAMUNA yubordi (yuqorida). Yechimni aynan shu namunaning tuzilishi, bo'limlari va "
                "yozilish uslubiga qarab yoz. " + GENERAL_STRUCTURE)
    if SUBJECTS.get(code, {}).get("mech"):
        return ("12. Yechim quyidagi NAMUNAga qarab yoziladi (tuzilishi, bo'limlar, sxema va epyuralar, "
                "tekshiruv, xulosa, qabul qilinganlar):\n" + MECH_SAMPLE)
    return "12. " + GENERAL_STRUCTURE


_REVIEW_PROMPT = (
    "Quyida shu masalaning YECHIM LOYIHASI (JSON). Uni mustaqil, bosqichma-bosqich tekshir:\n"
    "1) Rasmdagi har bir berilgan qiymat (son, birlik, yo'nalish, o'lcham) loyihaga to'g'ri ko'chirilganmi;\n"
    "2) har bir formula va har bir hisobni QAYTADAN hisobla, natijalar mos keladimi;\n"
    "3) birliklar, ishoralar va yo'nalishlar (yuqoriga/pastga, cho'zilish/siqilish) to'g'rimi;\n"
    "4) tekshiruv bandi haqiqatan bajarilganmi va natijalari mos keladimi;\n"
    "5) '?', '...', 'taxminan', 'tuzatilgan hisob', to'ldirilmagan belgilar yoki o'zini tuzatuvchi joylar yo'qmi.\n"
    "Xato yoki kamchilik topsang: TO'LIQ TUZATILGAN yakuniy yechimni xuddi shu JSON tuzilmasida qaytar "
    "(hujjatda xato yoki tuzatish haqida gap bo'lmasin, faqat to'g'ri yakuniy yechim). "
    "Xato topmasang: loyihani o'zgartirmasdan, shu JSON ni qaytar. Faqat JSON qaytar.\n"
)

_BAD_PATTERNS = (
    (re.compile(r"\?"), "'?' belgisi"),
    (re.compile(r"\.\.\.|…"), "'...' (to'ldirilmagan joy)"),
    (re.compile(r"tuzatilgan hisob|qayta tekshir|qayta hisobla|ziddiyat|mos kelmaydi|mos kelishi kerak|xatoni ko'rsatadi",
                re.I), "o'zini tuzatuvchi ibora"),
    (re.compile(r"_(tepa|past|yuqori|pastki|chap|ong)\b", re.I), "to'ldirilmagan belgi (masalan N_tepa)"),
    (re.compile(r"sxemadagi strelkalar bo'yicha|sxemaga qarab|rasmga qarab|taxminan to'g'ri", re.I), "noaniq ibora"),
)


def _flat(items):
    out = []
    for x in items:
        if isinstance(x, dict):
            for p in x.get("row", []):
                out += [c for r in p["m"] for c in r] if isinstance(p, dict) else [p]
        else:
            out.append(x)
    return out


def _all_strings(data):
    out = [data.get("title", ""), data.get("subtitle", "")]
    out += _flat(data.get("given", []) + data.get("answer", [])) + data.get("assumptions", [])
    for sec in data.get("sections", []):
        out.append(sec.get("heading", ""))
        out += _flat(sec.get("lines", []))
        tb = sec.get("table")
        if tb:
            out += tb.get("headers", []) + [c for r in tb.get("rows", []) for c in r]
        fig = sec.get("figure")
        if isinstance(fig, dict):
            out.append(str(fig.get("caption", "")))
            out += [str(it.get("s", "")) for it in (fig.get("items") or []) if isinstance(it, dict)]
    return [str(x) for x in out if x]


def quality_issues(data):
    """Yechimdagi to'ldirilmagan yoki o'zini tuzatuvchi joylarni topadi (bo'sh ro'yxat = toza)."""
    found = []
    for text in _all_strings(data):
        for rx, label in _BAD_PATTERNS:
            m = rx.search(text)
            if m and not any(label in f for f in found):
                a = max(0, m.start() - 25)
                found.append("%s: «…%s…»" % (label, text[a:m.end() + 25].replace("\n", " ")))
    return found


def _thinking_budget():
    try:
        return max(0, int(os.environ.get("SOLVE_THINKING_BUDGET", "5000")))
    except ValueError:
        return 5000


def _solve_once(model, system, content, budget):
    try:
        text = _call_models(model, system, content, 12000, timeout=300, thinking_budget=budget)
        return _normalize(_parse_json(text))
    except AIError as exc:
        if "JSON" not in str(exc) and "kesilib" not in str(exc) and "to'liq emas" not in str(exc):
            raise
        content = content + [{"type": "text", "text": (
            "MUHIM: oldingi javob buzuq yoki to'liq emas chiqdi. Yechimni ixchamroq qil (chizma elementlarini kamaytir) "
            "va faqat to'liq, yaroqli JSON qaytar.")}]
        text = _call_models(model, system, content, 12000, timeout=300, thinking_budget=budget)
        return _normalize(_parse_json(text))


def _review(model, system, fan, topic, raw_img, mt, draft, issues, budget):
    note = ""
    if issues:
        note = "Avtomatik tekshiruv quyidagi kamchiliklarni topdi, ularni albatta tuzat: " + "; ".join(issues[:8]) + "\n"
    content = [
        {"type": "text", "text": "Fan: %s\nMAVZU: %s\nMasala rasmi:" % (fan, topic)},
        _img_block(raw_img, mt),
        {"type": "text", "text": _REVIEW_PROMPT + note + "\nYECHIM LOYIHASI (JSON):\n"
                                + json.dumps(draft, ensure_ascii=False)},
    ]
    try:
        return _normalize(_parse_json(_call_models(model, system, content, 12000, timeout=300, thinking_budget=budget)))
    except AIError as exc:
        log.warning("Tekshiruv bosqichi o'xshamadi, loyiha ishlatiladi: %s", exc)
        return draft


def solve(code, fan, topic, raw_img, mt, difficulty, sample=None, lang="uz"):
    """sample: None yoki {"kind": "image"|"pdf"|"text", "data": bytes|str, "mt": str}."""
    system = _SOLVE_SYSTEM.format(fan=fan, lang=_lang_word(lang),
                                  sample_rule=_sample_rule(code, bool(sample)))
    content = []
    if sample:
        content.append({"type": "text", "text": "NAMUNA (shu fandagi yechilgan masala). Yechim shunga qarab yoziladi:"})
        if sample["kind"] == "image":
            content.append(_img_block(sample["data"], sample["mt"]))
        elif sample["kind"] == "pdf":
            content.append({"type": "document", "source": {
                "type": "base64", "media_type": "application/pdf",
                "data": base64.b64encode(sample["data"]).decode()}})
        else:
            content.append({"type": "text", "text": str(sample["data"])[:12000]})
    content.append({"type": "text", "text": (
        f"Fan: {fan}\nMAVZU (majburiy): {topic}\nMurakkablik: {DIFF_LABEL.get(difficulty, '')}\n"
        "Quyida YECHILISHI KERAK BO'LGAN masala rasmi:")})
    content.append(_img_block(raw_img, mt))
    content.append({"type": "text", "text": "Masalani mavzu doirasida yech va faqat JSON qaytar."})

    budget = _thinking_budget()
    model = _model("solve", difficulty)
    data = _solve_once(model, system, content, budget)

    issues = quality_issues(data)
    verify = os.environ.get("SOLVE_VERIFY", "1") not in ("0", "false", "False")
    simple = difficulty == "oson" and not SUBJECTS.get(code, {}).get("mech")
    if issues or (verify and not simple):
        data = _review(model, system, fan, topic, raw_img, mt, data, issues, budget)
        left = quality_issues(data)
        if left:
            log.warning("Tekshiruvdan keyin ham kamchilik qoldi: %s", left[:3])
    return data


def _lines(v, rows=False):
    """Qatorlar ro'yxati. rows=True bo'lsa {"row": [matn, {"m": [[...]]}, ...]} elementlari saqlanadi."""
    if isinstance(v, (str, dict)):
        v = [v]
    out = []
    for x in v or []:
        if isinstance(x, dict):
            if not rows:
                continue
            raw = x["row"] if isinstance(x.get("row"), list) else [x]
            parts = [q for q in (_norm_part(p) for p in raw) if q not in (None, "")]
            if parts:
                out.append({"row": parts})
        elif str(x).strip():
            out.append(str(x))
    return out


def _normalize(data):
    if not isinstance(data, dict):
        raise AIError("Yechim tuzilmasi noto'g'ri")
    secs = []
    for s in data.get("sections") or []:
        if not isinstance(s, dict):
            continue
        sec = {"heading": str(s.get("heading") or ""), "lines": _lines(s.get("lines"), True)}
        t = s.get("table")
        if isinstance(t, dict) and t.get("headers") and t.get("rows"):
            sec["table"] = {"headers": [str(h) for h in t["headers"]],
                            "rows": [[str(c) for c in r] for r in t["rows"] if isinstance(r, (list, tuple))]}
        if isinstance(s.get("figure"), dict):
            sec["figure"] = s["figure"]
        secs.append(sec)
    out = {
        "title": str(data.get("title") or "Masala yechimi"),
        "subtitle": str(data.get("subtitle") or ""),
        "given": _lines(data.get("given"), True),
        "sections": secs,
        "answer": _lines(data.get("answer"), True),
        "assumptions": _lines(data.get("assumptions")),
    }
    if not secs or not out["answer"]:
        raise AIError("Yechim to'liq emas")
    return out


# ---------------------------------------------------------------------------
# 3. PDF
# ---------------------------------------------------------------------------
LABELS = {
    "uz": {"given": "Berilgan", "answer": "Javob", "assump": "Qabul qilinganlar", "subject": "Fan",
           "topic": "Mavzu", "level": "Murakkabligi", "page": "Sahifa"},
    "ru": {"given": "Дано", "answer": "Ответ", "assump": "Принятые допущения", "subject": "Предмет",
           "topic": "Тема", "level": "Сложность", "page": "Страница"},
    "en": {"given": "Given", "answer": "Answer", "assump": "Assumptions", "subject": "Subject",
           "topic": "Topic", "level": "Difficulty", "page": "Page"},
}
LEVEL_NAMES = {
    "uz": DIFF_LABEL,
    "ru": {"oson": "Лёгкая", "ortacha": "Средняя", "qiyin": "Сложная"},
    "en": {"oson": "Easy", "ortacha": "Medium", "qiyin": "Hard"},
}

_FONT = {"ok": None, "src": "", "reg": "Helvetica", "bold": "Helvetica-Bold", "glyphs": None}


def _setup_fonts():
    """Shrift: 1) pdffonts.py ichiga joylangan DejaVu, 2) fonts/ papkasi, 3) tizim shrifti.
    Hech biri bo'lmasa - Helvetica (belgilar ASCII ga o'giriladi, "?" chiqmaydi)."""
    if _FONT["ok"] is not None:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    reg = bold = None
    src = ""
    try:
        import pdffonts
        reg = base64.b64decode(pdffonts.REGULAR_B64)
        bold = base64.b64decode(pdffonts.BOLD_B64)
        src = "embedded"
    except Exception as exc:  # noqa: BLE001
        log.warning("pdffonts.py topilmadi (%s): shrift fayllari qidiriladi", exc)

    if not reg:
        base = os.path.dirname(os.path.abspath(__file__))
        dirs = [os.path.join(base, "fonts"), "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
                "/usr/share/fonts/TTF", "/usr/local/share/fonts"]
        try:
            import matplotlib
            dirs.append(os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf"))
        except Exception:  # noqa: BLE001
            pass

        def find(name):
            for d in dirs:
                p = os.path.join(d, name)
                if os.path.exists(p):
                    return p
            return None

        rp, bp = find("DejaVuSans.ttf"), find("DejaVuSans-Bold.ttf")
        if rp and bp:
            reg, bold = open(rp, "rb").read(), open(bp, "rb").read()
            src = "file"

    if reg and bold:
        pdfmetrics.registerFont(TTFont("DJ", io.BytesIO(reg)))
        pdfmetrics.registerFont(TTFont("DJ-B", io.BytesIO(bold)))
        pdfmetrics.registerFont(TTFont("DJ-I", io.BytesIO(reg)))
        pdfmetrics.registerFontFamily("DJ", normal="DJ", bold="DJ-B", italic="DJ-I", boldItalic="DJ-B")
        _FONT.update(ok=True, src=src, reg="DJ", bold="DJ-B",
                     glyphs=set(pdfmetrics.getFont("DJ").face.charToGlyph.keys()))
    else:
        log.warning("PDF shrifti topilmadi: pdffonts.py ni bot papkasiga qo'ying. Belgilar ASCII ga o'giriladi.")
        _FONT.update(ok=False, src="none")


_ASCII_MAP = {
    "−": "-", "–": "-", "—": "-", "×": "x", "·": "*", "⋅": "*", "÷": "/", "≤": "<=", "≥": ">=", "≠": "!=",
    "≈": "~", "→": "->", "←": "<-", "⇒": "=>", "↔": "<->", "∞": "inf", "√": "sqrt", "∑": "sum", "Σ": "Sum",
    "∫": "int", "∂": "d", "Δ": "Delta", "π": "pi", "σ": "sigma", "τ": "tau", "ε": "eps", "γ": "gamma",
    "α": "alpha", "β": "beta", "δ": "delta", "θ": "theta", "λ": "lambda", "μ": "mu", "ν": "nu", "ρ": "rho",
    "φ": "phi", "ϕ": "phi", "ω": "omega", "Ω": "Omega", "η": "eta", "κ": "kappa", "ψ": "psi", "ξ": "xi",
    "ζ": "zeta", "Π": "Pi", "Φ": "Phi", "Ψ": "Psi", "Γ": "Gamma", "Θ": "Theta", "Λ": "Lambda",
    "°": "deg", "±": "+-", "✓": "(OK)", "‘": "'", "’": "'", "ʻ": "'", "ʼ": "'", "“": '"', "”": '"',
    "«": '"', "»": '"', "…": "...", "•": "*", "№": "No", "\u00a0": " ",
}


def _renderable(ch):
    g = _FONT["glyphs"]
    return (ord(ch) in g) if g is not None else ord(ch) < 256


def _ascii_piece(ch):
    if ch in _ASCII_MAP:
        return _ASCII_MAP[ch]
    out = "".join(_ASCII_MAP.get(c, c) for c in unicodedata.normalize("NFKD", ch))
    return out if out and all(ord(c) < 128 for c in out) else ""


def _sup_sub_kind(ch):
    name = unicodedata.name(ch, "")
    return "^" if "SUPERSCRIPT" in name else "_" if "SUBSCRIPT" in name else ""


def _clean(s):
    """PDF ga yoziladigan matnni tozalaydi. Shriftda yo'q belgi "?" bo'lmaydi: ASCII ga o'giriladi yoki tashlanadi."""
    s = str(s).replace("\r", "").replace("\t", "    ").replace("$", "")
    s = s.replace("\\cdot", "·").replace("\\times", "×")
    chars = list(s)
    out, i, n = [], 0, len(chars)
    while i < n:
        ch = chars[i]
        if ch in "\n ":
            out.append(ch)
            i += 1
        elif ord(ch) < 32:
            i += 1
        elif _renderable(ch):
            out.append(ch)
            i += 1
        else:
            kind = _sup_sub_kind(ch)
            if kind:  # yuqori/pastki indeks qatori: x⁻⁴ -> x^-4, P₁ -> P_1
                run = ""
                while i < n and _sup_sub_kind(chars[i]) == kind and not _renderable(chars[i]):
                    run += _ascii_piece(chars[i])
                    i += 1
                out.append(kind + run)
            else:
                out.append(_ascii_piece(ch))
                i += 1
    return "".join(out)


_SUB_RX = re.compile(r"(?<=[A-Za-z0-9\u0370-\u03ff)\]])_(\{[^}]*\}|\([^)]*\)|[A-Za-z0-9\u0370-\u03ff]+)")
_SUP_RX = re.compile(r"\^(\{[^}]*\}|\([^)]*\)|[+\-\u2212]?[A-Za-z0-9\u0370-\u03ff]+)")


def _script_tag(tag):
    def fn(m):
        g = m.group(1)
        if g[0] in "{(":
            g = g[1:-1]
        return "<%s>%s</%s>" % (tag, g, tag)
    return fn


def _esc(s):
    """Paragraph uchun matn: HTML-escape + a_ij -> aᵢⱼ (pastki), x^2 -> x² (yuqori indeks)."""
    t = html.escape(_clean(s), quote=False)
    t = _SUB_RX.sub(_script_tag("sub"), t)
    return _SUP_RX.sub(_script_tag("super"), t)


_SUBMAP = str.maketrans("0123456789+-=()aeoxhklmnpst", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ")
_SUPMAP = str.maketrans("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ")


def _dclean(s):
    """Chizma yozuvlari uchun (markup yo'q): a_1 -> a₁, x^2 -> x² (imkon bo'lsa), aks holda o'zgarmaydi."""
    t = _clean(s)

    def conv(table):
        def fn(m):
            g = m.group(1)
            if g[0] in "{(":
                g = g[1:-1]
            if g and all(ch in "0123456789+-=()aeoxhklmnpstni" for ch in g.replace("−", "-")):
                return g.replace("−", "-").translate(table)
            return m.group(0)
        return fn
    t = _SUB_RX.sub(conv(_SUBMAP), t)
    return _SUP_RX.sub(conv(_SUPMAP), t)


def _num(v, default=0.0):
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _col(v, default=None):
    from reportlab.lib import colors
    if v is None:
        return default
    s = str(v).strip().lower()
    if s in ("none", "", "transparent"):
        return None
    try:
        if s.startswith("#"):
            return colors.HexColor(s)
        return getattr(colors, s) if hasattr(colors, s) else default
    except Exception:  # noqa: BLE001
        return default


# ---- xavfsiz formula hisoblagich (grafiklar uchun) --------------------------
_FUNCS = {"sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos,
          "atan": math.atan, "exp": math.exp, "log": math.log, "ln": math.log, "log10": math.log10,
          "sqrt": math.sqrt, "abs": abs, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh}
_CONSTS = {"pi": math.pi, "e": math.e}


def _compile_expr(expr):
    expr = str(expr).replace("^", "**").replace("²", "**2").replace("³", "**3")
    if len(expr) > 200:
        raise ValueError("expr juda uzun")
    tree = ast.parse(expr, mode="eval")

    def ev(n, x):
        if isinstance(n, ast.Expression):
            return ev(n.body, x)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.Name):
            if n.id == "x":
                return x
            if n.id in _CONSTS:
                return _CONSTS[n.id]
            raise ValueError(n.id)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand, x)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left, x), ev(n.right, x)
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            if isinstance(n.op, ast.Div):
                return a / b
            if isinstance(n.op, ast.Mod):
                return a % b
            if isinstance(n.op, ast.Pow):
                if abs(b) > 60:
                    raise ValueError("daraja")
                return a ** b
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS
                and 1 <= len(n.args) <= 2 and not n.keywords):
            return _FUNCS[n.func.id](*[ev(a, x) for a in n.args])
        raise ValueError("ruxsat etilmagan ifoda")

    return lambda x: ev(tree, x)


def _nice_ticks(lo, hi, target=8):
    rng = hi - lo
    if rng <= 0:
        return [lo]
    raw = rng / target
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for m in (1, 2, 5, 10):
        step = m * mag
        if raw <= step:
            break
    first = math.ceil(lo / step - 1e-9) * step
    ticks, v = [], first
    while v <= hi + 1e-9 and len(ticks) < 40:
        ticks.append(round(v, 10))
        v += step
    return ticks


def _fmt_tick(v):
    s = ("%.6g" % v)
    return "0" if s in ("-0", "0") else s


# ---- chizmalar --------------------------------------------------------------
def _arrow_head(d, x1, y1, x2, y2, color, size=6, w=1):
    from reportlab.graphics.shapes import Line
    ang = math.atan2(y2 - y1, x2 - x1)
    for s in (+0.45, -0.45):
        d.add(Line(x2, y2, x2 - size * math.cos(ang + s), y2 - size * math.sin(ang + s),
                   strokeColor=color, strokeWidth=w))


def _add_item(d, it):
    from reportlab.graphics.shapes import Circle, Line, Polygon, PolyLine, Rect, String
    from reportlab.lib import colors
    t = str(it.get("t") or "").lower()
    stroke = _col(it.get("stroke"), colors.black)
    w = _clamp(_num(it.get("lw"), 1.0), 0.3, 4)
    dash = [3, 2] if it.get("dash") else None
    if t == "line":
        d.add(Line(_num(it.get("x1")), _num(it.get("y1")), _num(it.get("x2")), _num(it.get("y2")),
                   strokeColor=stroke, strokeWidth=w, strokeDashArray=dash))
    elif t == "arrow":
        x1, y1, x2, y2 = (_num(it.get(k)) for k in ("x1", "y1", "x2", "y2"))
        d.add(Line(x1, y1, x2, y2, strokeColor=stroke, strokeWidth=w))
        _arrow_head(d, x1, y1, x2, y2, stroke, w=w)
    elif t == "dim":
        x1, y1, x2, y2 = (_num(it.get(k)) for k in ("x1", "y1", "x2", "y2"))
        d.add(Line(x1, y1, x2, y2, strokeColor=stroke, strokeWidth=0.8))
        _arrow_head(d, x1, y1, x2, y2, stroke, size=5, w=0.8)
        _arrow_head(d, x2, y2, x1, y1, stroke, size=5, w=0.8)
        if it.get("s"):
            d.add(String((x1 + x2) / 2, (y1 + y2) / 2 + 3, _dclean(it["s"]), fontName=_FONT["reg"],
                         fontSize=_clamp(_num(it.get("size"), 8), 5, 14), textAnchor="middle"))
    elif t == "rect":
        d.add(Rect(_num(it.get("x")), _num(it.get("y")), _num(it.get("w")), _num(it.get("h")),
                   strokeColor=stroke, strokeWidth=w, fillColor=_col(it.get("fill"), None),
                   strokeDashArray=dash))
    elif t == "circle":
        d.add(Circle(_num(it.get("x")), _num(it.get("y")), _clamp(_num(it.get("r"), 3), 0.5, 80),
                     strokeColor=stroke, strokeWidth=w, fillColor=_col(it.get("fill"), None)))
    elif t == "poly":
        pts = []
        for p in it.get("pts") or []:
            pts += [_num(p[0]), _num(p[1])]
        if len(pts) >= 4:
            if it.get("closed", True):
                d.add(Polygon(pts, strokeColor=stroke, strokeWidth=w, fillColor=_col(it.get("fill"), None),
                              strokeDashArray=dash))
            else:
                d.add(PolyLine(pts, strokeColor=stroke, strokeWidth=w, strokeDashArray=dash))
    elif t == "hatch":
        x1, y1, x2, y2 = (_num(it.get(k)) for k in ("x1", "y1", "x2", "y2"))
        dx, dy = _num(it.get("dx"), 5), _num(it.get("dy"), 6)
        d.add(Line(x1, y1, x2, y2, strokeColor=stroke, strokeWidth=1.2))
        n = int(_clamp(math.hypot(x2 - x1, y2 - y1) / 6, 1, 60))
        for i in range(n + 1):
            px, py = x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n
            d.add(Line(px, py, px + dx, py + dy, strokeColor=stroke, strokeWidth=0.7))
    elif t == "text":
        anchor = it.get("anchor") if it.get("anchor") in ("start", "middle", "end") else "start"
        d.add(String(_num(it.get("x")), _num(it.get("y")), _dclean(it.get("s", "")),
                     fontName=_FONT["bold"] if it.get("bold") else _FONT["reg"],
                     fontSize=_clamp(_num(it.get("size"), 9), 5, 16), textAnchor=anchor,
                     fillColor=_col(it.get("color"), colors.black)))


def _draw_drawing(fig):
    from reportlab.graphics.shapes import Drawing
    W, H = _clamp(_num(fig.get("width"), 420), 100, 480), _clamp(_num(fig.get("height"), 240), 60, 330)
    d = Drawing(W, H)
    for it in (fig.get("items") or [])[:400]:
        try:
            if isinstance(it, dict):
                _add_item(d, it)
        except Exception as exc:  # noqa: BLE001
            log.debug("chizma elementi o'tkazib yuborildi: %s", exc)
    return d


def _graph_drawing(fig):
    from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
    from reportlab.lib import colors
    xmin, xmax = _num(fig.get("xmin"), -5), _num(fig.get("xmax"), 5)
    ymin, ymax = _num(fig.get("ymin"), -5), _num(fig.get("ymax"), 5)
    if xmax <= xmin or ymax <= ymin:
        raise ValueError("grafik chegaralari noto'g'ri")
    W, H = _clamp(_num(fig.get("width"), 420), 220, 480), _clamp(_num(fig.get("height"), 260), 140, 330)
    L, R, T, B = 38, 14, 12, 24
    pw, ph = W - L - R, H - T - B
    X = lambda x: L + (x - xmin) / (xmax - xmin) * pw  # noqa: E731
    Y = lambda y: B + (y - ymin) / (ymax - ymin) * ph  # noqa: E731
    d = Drawing(W, H)
    grid = colors.Color(0.86, 0.86, 0.86)
    d.add(Rect(L, B, pw, ph, strokeColor=colors.grey, strokeWidth=0.6, fillColor=None))
    for tx in _nice_ticks(xmin, xmax):
        d.add(Line(X(tx), B, X(tx), B + ph, strokeColor=grid, strokeWidth=0.4))
        d.add(String(X(tx), B - 10, _fmt_tick(tx), fontName=_FONT["reg"], fontSize=7, textAnchor="middle"))
    for ty in _nice_ticks(ymin, ymax):
        d.add(Line(L, Y(ty), L + pw, Y(ty), strokeColor=grid, strokeWidth=0.4))
        d.add(String(L - 4, Y(ty) - 2.5, _fmt_tick(ty), fontName=_FONT["reg"], fontSize=7, textAnchor="end"))
    if ymin <= 0 <= ymax:
        d.add(Line(L, Y(0), L + pw, Y(0), strokeColor=colors.black, strokeWidth=1))
    if xmin <= 0 <= xmax:
        d.add(Line(X(0), B, X(0), B + ph, strokeColor=colors.black, strokeWidth=1))
    for v in fig.get("vlines") or []:
        v = _num(v, None)
        if v is not None and xmin <= v <= xmax:
            d.add(Line(X(v), B, X(v), B + ph, strokeColor=colors.grey, strokeWidth=0.8, strokeDashArray=[3, 2]))
    for v in fig.get("hlines") or []:
        v = _num(v, None)
        if v is not None and ymin <= v <= ymax:
            d.add(Line(L, Y(v), L + pw, Y(v), strokeColor=colors.grey, strokeWidth=0.8, strokeDashArray=[3, 2]))
    palette = [colors.HexColor("#1f5fbf"), colors.HexColor("#c0392b"),
               colors.HexColor("#2e8b57"), colors.HexColor("#8e44ad")]
    legend_y = B + ph - 11
    for ci, cv in enumerate((fig.get("curves") or [])[:4]):
        if not isinstance(cv, dict):
            continue
        pts = []
        if cv.get("expr"):
            f = _compile_expr(cv["expr"])
            n = 400
            for i in range(n + 1):
                x = xmin + (xmax - xmin) * i / n
                try:
                    y = f(x)
                    pts.append((x, y if math.isfinite(y) and abs(y) < 1e9 else None))
                except (ValueError, ZeroDivisionError, OverflowError):
                    pts.append((x, None))
        else:
            pts = [(_num(p[0]), _num(p[1])) for p in cv.get("points") or []]
        color = palette[ci % len(palette)]
        seg, rng = [], ymax - ymin
        for x, y in pts + [(0, None)]:
            if y is None or y < ymin - 0.02 * rng or y > ymax + 0.02 * rng:
                if len(seg) >= 2:
                    d.add(PolyLine(seg, strokeColor=color, strokeWidth=1.5))
                seg = []
            else:
                seg += [X(x), Y(y)]
        if cv.get("label"):
            d.add(Line(L + pw - 150, legend_y + 2.5, L + pw - 135, legend_y + 2.5, strokeColor=color, strokeWidth=1.8))
            d.add(String(L + pw - 132, legend_y, _dclean(cv["label"])[:34], fontName=_FONT["reg"], fontSize=8))
            legend_y -= 11
    for p in (fig.get("points") or [])[:30]:
        if isinstance(p, dict):
            px, py = X(_num(p.get("x"))), Y(_num(p.get("y")))
            d.add(Circle(px, py, 2.6, fillColor=colors.black, strokeColor=colors.black))
            if p.get("label"):
                d.add(String(px + 4, py + 4, _dclean(p["label"]), fontName=_FONT["reg"], fontSize=8))
    return d


def _figure_flowables(fig, styles):
    from reportlab.platypus import KeepTogether, Paragraph, Spacer
    try:
        d = _graph_drawing(fig) if str(fig.get("kind")).lower() == "graph" else _draw_drawing(fig)
    except Exception as exc:  # noqa: BLE001
        log.warning("Chizma chizilmadi: %s", exc)
        return []
    d.hAlign = "CENTER"
    cap = [Paragraph("<i>%s</i>" % _esc(fig["caption"]), styles["cap"])] if fig.get("caption") else []
    return [KeepTogether([Spacer(1, 4), d] + cap), Spacer(1, 4)]


def make_pdf(data, fan, topic, difficulty, lang="uz"):
    """Yechim tuzilmasidan PDF baytlarini yaratadi."""
    _setup_fonts()
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    lb = LABELS.get(lang, LABELS["uz"])
    reg, bold = _FONT["reg"], _FONT["bold"]
    navy = colors.HexColor("#1f3a5f")
    st = {
        "title": ParagraphStyle("title", fontName=bold, fontSize=15, leading=19, textColor=navy, spaceAfter=2),
        "sub": ParagraphStyle("sub", fontName=reg, fontSize=10.5, leading=14, textColor=colors.HexColor("#333333")),
        "meta": ParagraphStyle("meta", fontName=reg, fontSize=8.5, leading=12, textColor=colors.HexColor("#666666")),
        "h": ParagraphStyle("h", fontName=bold, fontSize=11.5, leading=15, textColor=navy, spaceBefore=9, spaceAfter=2),
        "sh": ParagraphStyle("sh", fontName=bold, fontSize=10, leading=14, spaceBefore=4),
        "body": ParagraphStyle("body", fontName=reg, fontSize=9.8, leading=14),
        "cell": ParagraphStyle("cell", fontName=reg, fontSize=9, leading=12),
        "cellb": ParagraphStyle("cellb", fontName=bold, fontSize=9, leading=12),
        "cap": ParagraphStyle("cap", fontName=reg, fontSize=8.5, leading=11, alignment=TA_CENTER,
                              textColor=colors.HexColor("#444444")),
    }

    def para_lines(lines):
        out = []
        for raw in lines:
            if isinstance(raw, dict):
                out.append(_mathrow_class()(raw["row"]))
                continue
            s = str(raw)
            parts = _split_matrices(s)
            if parts:
                out.append(_mathrow_class()(parts))
                continue
            lead = len(s) - len(s.lstrip(" "))
            s = s.strip()
            if not s:
                continue
            if s.startswith("§"):
                out.append(Paragraph(_esc(s.lstrip("§ ").strip()), st["sh"]))
            elif s[0] in "•-–":
                style = ParagraphStyle("b", parent=st["body"], leftIndent=14, bulletIndent=3)
                out.append(Paragraph(_esc(s[1:].strip()), style, bulletText="•"))
            else:
                style = st["body"] if lead < 2 else ParagraphStyle(
                    "i", parent=st["body"], leftIndent=min(60, lead * 3))
                out.append(Paragraph(_esc(s), style))
        return out

    def heading(text):
        return [Paragraph(_esc(text), st["h"]),
                HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#b8c4d6"), spaceAfter=3)]

    story = [Paragraph(_esc(data["title"]), st["title"])]
    if data.get("subtitle"):
        story.append(Paragraph(_esc(data["subtitle"]), st["sub"]))
    level = LEVEL_NAMES.get(lang, DIFF_LABEL).get(difficulty, "")
    story.append(Paragraph(_esc("%s: %s  ·  %s: %s  ·  %s: %s" % (lb["subject"], fan, lb["topic"], topic,
                                                                  lb["level"], level)), st["meta"]))
    story.append(HRFlowable(width="100%", thickness=1.2, color=navy, spaceBefore=4, spaceAfter=4))

    if data.get("given"):
        story += heading(lb["given"]) + para_lines(data["given"])

    for sec in data["sections"]:
        if sec.get("heading"):
            story += heading(sec["heading"])
        if sec.get("figure"):
            story += _figure_flowables(sec["figure"], st)
        story += para_lines(sec.get("lines") or [])
        tb = sec.get("table")
        if tb:
            ncol = max(len(tb["headers"]), 1)
            rows = [[Paragraph(_esc(h), st["cellb"]) for h in tb["headers"]]]
            for r in tb["rows"][:60]:
                r = (list(r) + [""] * ncol)[:ncol]
                rows.append([Paragraph(_esc(c), st["cell"]) for c in r])
            t = Table(rows, colWidths=[(A4[0] - 33 * mm) / ncol] * ncol, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9aa8bd")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
            story += [Spacer(1, 3), t, Spacer(1, 3)]

    ans = Table([[[Paragraph("<b>%s</b>" % _esc(lb["answer"]), st["body"])] + para_lines(data["answer"])]],
                colWidths=[A4[0] - 33 * mm])
    ans.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eaf6ee")),
        ("BOX", (0, 0), (-1, -1), 0.9, colors.HexColor("#3b8d5a")),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story += [Spacer(1, 8), KeepTogether([ans])]

    if data.get("assumptions"):
        story += heading(lb["assump"]) + para_lines(["• " + a.lstrip("•-– ") for a in data["assumptions"]])

    bot_name = getattr(config, "BOT_NAME", "")

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(reg, 8)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawString(18 * mm, 9 * mm, _clean(bot_name))
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, "%s %d" % (lb["page"], doc.page))
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=15 * mm, topMargin=15 * mm,
                            bottomMargin=16 * mm, title=_clean(data["title"]), author=_clean(bot_name))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


_MATH_CLS = {}
_MATRIX_RX = re.compile(r"\[\s*\[[^\[\]]*\](?:\s*,\s*\[[^\[\]]*\])*\s*\]")


def _norm_part(p):
    """{"row": [...]} dagi bo'lak: matn (str) yoki matritsa {"m": [[...]], "br": "paren|bracket|bar"}."""
    if isinstance(p, dict) and isinstance(p.get("m"), list):
        rows = [[str(c) for c in r][:8] for r in p["m"] if isinstance(r, (list, tuple)) and r][:8]
        if not rows:
            return None
        br = p.get("br") if p.get("br") in ("paren", "bracket", "bar") else "paren"
        return {"m": rows, "br": br}
    if isinstance(p, (str, int, float)):
        return str(p).strip()
    return None


def _split_matrices(text):
    """«A = [[1,2],[3,4]]» ko'rinishidagi ro'yxatli yozuvni [matn, matritsa, ...] ga ajratadi (yo'q bo'lsa None)."""
    parts, pos, found = [], 0, False
    for m in _MATRIX_RX.finditer(text):
        rows = [[c.strip() for c in r.split(",")] for r in re.findall(r"\[([^\[\]]*)\]", m.group(0)[1:-1])]
        if not rows or any((not c or len(c) > 14) for r in rows for c in r):
            continue
        before = text[pos:m.start()].strip()
        if before:
            parts.append(before)
        parts.append({"m": rows, "br": "paren"})
        pos, found = m.end(), True
    if not found:
        return None
    after = text[pos:].strip()
    if after:
        parts.append(after)
    return parts


def _mathrow_class():
    if "c" in _MATH_CLS:
        return _MATH_CLS["c"]
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Flowable, Paragraph

    class MathRow(Flowable):
        """Bir qator: matn va matritsalar (qavslar bilan chiziladi): A = ( 1 0 1 / 3 1 2 / 0 1 -1 )."""

        def __init__(self, parts, size=10.5):
            Flowable.__init__(self)
            self.parts, self.size = parts, size
            self.hAlign = "LEFT"
            self.spaceBefore = 3
            self.spaceAfter = 3
            self.scale = 1.0
            self._build()

        def _para(self, text):
            st = ParagraphStyle("mr", fontName=_FONT["reg"], fontSize=self.size, leading=self.size * 1.3)
            p = Paragraph(_esc(text), st)
            p.wrap(3000, 400)
            return p, max(p.getActualLineWidths0() or [0]) + 0.6, p.height

        def _build(self):
            size, self.rowh, self.bw = self.size, self.size * 1.8, 7
            self.items, total, first = [], 0.0, True
            for part in self.parts:
                gap = 0 if first else 6
                if isinstance(part, dict):
                    rows = part["m"]
                    ncol = max(len(r) for r in rows)
                    cells = [[self._para(c) for c in (r + [""] * (ncol - len(r)))] for r in rows]
                    colw = [max(cells[i][j][1] for i in range(len(rows))) + 10 for j in range(ncol)]
                    w = sum(colw) + 2 * self.bw + 4
                    h = len(rows) * self.rowh + 4
                    self.items.append({"k": "m", "gap": gap, "w": w, "h": h, "cells": cells, "colw": colw,
                                       "br": part["br"]})
                else:
                    if not part:
                        continue
                    p, w, h = self._para(part)
                    if part[0] in ",.;:)":
                        gap = 1
                    self.items.append({"k": "t", "gap": gap, "w": w, "h": h, "p": p})
                total += gap + self.items[-1]["w"]
                first = False
            self.W = max(total, 1.0)
            self.H = max([it["h"] for it in self.items] + [size * 1.4])

        def wrap(self, availWidth, availHeight):
            self.scale = min(1.0, availWidth / self.W)
            self.width, self.height = self.W * self.scale, self.H * self.scale
            return self.width, self.height

        def _bracket(self, c, x, y0, y1, side, kind):
            c.setLineWidth(0.9)
            bw = self.bw
            if kind == "bar":
                xm = x + bw / 2.0
                c.line(xm, y0, xm, y1)
            elif kind == "bracket":
                xe = x + bw - 1 if side == "l" else x + 1
                xi = xe + (4 if side == "l" else -4)
                c.line(xe, y0, xe, y1)
                c.line(xe, y1, xi, y1)
                c.line(xe, y0, xi, y0)
            else:
                xe = x + bw - 1 if side == "l" else x + 1
                dx = -(bw - 1.5) if side == "l" else (bw - 1.5)
                path = c.beginPath()
                path.moveTo(xe, y1)
                path.curveTo(xe + dx, y1 - (y1 - y0) * 0.18, xe + dx, y0 + (y1 - y0) * 0.18, xe, y0)
                c.drawPath(path, stroke=1, fill=0)

        def draw(self):
            c = self.canv
            c.saveState()
            c.scale(self.scale, self.scale)
            x, mid = 0.0, self.H / 2.0
            for it in self.items:
                x += it["gap"]
                if it["k"] == "t":
                    it["p"].drawOn(c, x, mid - it["h"] / 2.0)
                else:
                    top, bot = mid + it["h"] / 2.0 - 1, mid - it["h"] / 2.0 + 1
                    self._bracket(c, x, bot, top, "l", it["br"])
                    x0 = x + self.bw + 2
                    for i, row in enumerate(it["cells"]):
                        yc = top - 2 - self.rowh * (i + 0.5)
                        cx = x0
                        for j, (p, w, h) in enumerate(row):
                            p.drawOn(c, cx + (it["colw"][j] - w) / 2.0, yc - h / 2.0)
                            cx += it["colw"][j]
                    self._bracket(c, x0 + sum(it["colw"]) + 2, bot, top, "r", it["br"])
                x += it["w"]
            c.restoreState()

    _MATH_CLS["c"] = MathRow
    return MathRow


def pdf_filename(fan, topic):
    base = re.sub(r"[^\w\-]+", "_", "%s_%s" % (fan, topic), flags=re.UNICODE).strip("_")[:45] or "yechim"
    return base + ".pdf"


def solve_to_pdf(code, fan, topic, raw_img, mt, difficulty, sample=None, lang="uz"):
    """Hammasini birlashtiradi: (pdf_baytlari, fayl_nomi)."""
    data = solve(code, fan, topic, raw_img, mt, difficulty, sample=sample, lang=lang)
    return make_pdf(data, fan, topic, difficulty, lang), pdf_filename(fan, topic)
