# -*- coding: utf-8 -*-
"""
Informatikadan masala yechish: dastur tanlanadi (Python, C++, Excel, Word, MATLAB, Mathcad va h.k.),
AI shu dasturda ishlaydigan yechim beradi: kod, formulalar yoki menyu qadamlari.
"""
import ai_engine

try:
    import i18n
except Exception:  # noqa: BLE001
    i18n = None

PRICE = 10000   # so'm, barcha informatika masalalari uchun bir xil

# (callback kaliti, tugma matni, AI uchun nomi, AI uchun ko'rsatma)
TOOLS = [
    ("auto", "🤖 Masaladan aniqlansin", "", "Masala qaysi dasturga tegishli ekanini o'zing aniqla va shu dasturda yech."),
    ("python", "🐍 Python", "Python",
     "To'liq ishlaydigan Python 3 kodi yoz, har muhim qatorga qisqa izoh. Kirish/chiqish namunasini ko'rsat."),
    ("cpp", "⚙️ C++", "C++",
     "To'liq ishlaydigan C++ dasturini yoz (#include, main bilan), izohli. Kirish/chiqish namunasini ko'rsat."),
    ("java", "☕ Java", "Java", "To'liq ishlaydigan Java dasturini (class Main) yoz, izohli. Kirish/chiqish namunasini ko'rsat."),
    ("csharp", "🔷 C#", "C#", "To'liq ishlaydigan C# konsol dasturini yoz, izohli. Kirish/chiqish namunasini ko'rsat."),
    ("pascal", "📜 Pascal", "Pascal", "To'liq ishlaydigan Pascal dasturini yoz (program ... begin ... end.), izohli."),
    ("js", "🟨 JavaScript", "JavaScript", "To'liq ishlaydigan JavaScript kodi yoz, izohli. Natijani ko'rsat."),
    ("excel", "📊 Excel", "Microsoft Excel",
     "Katak manzillari (A1, B2...) bilan jadval tuzilmasini yoz, har katakka aniq formulani yoz (masalan =SUM(B2:B10), "
     "=IF(...), =VLOOKUP(...)). Kerak bo'lsa diagramma/saralash/filtr qadamlarini menyu yo'li bilan ko'rsat. "
     "Natijaviy qiymatlar jadvalini ber. Formulalar ingliz nomlarida bo'lsin."),
    ("word", "📝 Word", "Microsoft Word",
     "Qadamlarni Word menyusi bo'yicha yoz (masalan: Bosh sahifa → Abzats → ...). Stil, jadval, mundarija, "
     "sahifa raqami, maydonlar kabi amallarni aniq tugma nomlari bilan ko'rsat."),
    ("ppt", "📽 PowerPoint", "Microsoft PowerPoint",
     "Qadamlarni PowerPoint menyusi bo'yicha yoz (Qo'yish, Dizayn, O'tishlar, Animatsiya...) aniq tugma nomlari bilan."),
    ("access", "🗄 Access / SQL", "Microsoft Access / SQL",
     "Jadval tuzilmasi (maydonlar va turlari), kalitlar va SQL so'rovlarini yoz. Natija jadvalini ko'rsat."),
    ("matlab", "📈 MATLAB", "MATLAB",
     "To'liq MATLAB kodi yoz (skript), izohli. Chiqadigan natija va grafik buyruqlarini (plot, xlabel...) ko'rsat."),
    ("mathcad", "🧮 Mathcad", "Mathcad",
     "Mathcad hujjatidagi har bir qatorni ketma-ket yoz: o'zgaruvchi aniqlash (a := 5), tenglama/ifoda, "
     "solve/Given-Find bloki, matritsa va grafik (qaysi o'zgaruvchi bo'yicha). Natija qiymatlarini ko'rsat."),
    ("other", "💠 Boshqa dastur", "", "Masalada ko'rsatilgan dasturda yech; ko'rsatilmagan bo'lsa eng mosini tanla va nomini ayt."),
]
TOOL_BY_KEY = {t[0]: t for t in TOOLS}


def tool_name(key):
    t = TOOL_BY_KEY.get(key)
    return (t[2] if t else "") or ""


def solve(tool_key, problem, topic="", lang="uz"):
    """-> dict: tool, given, steps[], code[{title, text}], table[[...]], final"""
    problem = str(problem or "").strip()
    if len(problem) < 3:
        raise ai_engine.AIError("Masala matni juda qisqa")
    t = TOOL_BY_KEY.get(tool_key) or TOOL_BY_KEY["auto"]
    name, hint = t[2], t[3]
    try:
        directive = i18n.ai_directive(lang) if i18n else "Javobni o'zbek tilida yoz."
    except Exception:  # noqa: BLE001
        directive = "Javobni o'zbek tilida yoz."
    prompt = f"""Sen informatika fanidan tajribali o'qituvchisan. Talaba yuborgan masalani yechib ber.

DASTUR: {name or "masaladan aniqlanadi"}
MAVZU: {str(topic or "")[:200]}
MASALA:
{problem[:3000]}

TALABLAR:
1. {hint}
2. Avval yechim g'oyasini (algoritm yoki reja) qadamma-qadam, qisqa tushuntir (har qadam 1-2 gap).
3. Kod yoki formulalar `code` maydonida bo'lsin: har bir blok {{"title": "...", "text": "..."}}; matn ichida qatorlar \\n bilan,
   bo'shliqlar (indent) saqlansin. Kod bloklari to'liq va ishlaydigan bo'lsin, qisqartirma ("...") qo'yma.
4. Ma'lumot yetishmasa, shuni ayt va aniq taxmin qil.
5. Oxirida aniq natija/javob (agar son yoki matn chiqsa, uni yoz).
6. Izoh va tushuntirishlar {directive}. Kod identifikatorlari lotin harflarida bo'lsin.

JSON: {{"tool": "...", "given": "...", "steps": ["..."], "code": [{{"title": "...", "text": "..."}}],
"table": [["...", "..."]], "final": "..."}}
`table` — natijalar jadvali (birinchi qator sarlavha), kerak bo'lmasa bo'sh ro'yxat."""
    data = ai_engine._json_call(prompt, max_tokens=4500, temperature=0.2)
    if not isinstance(data, dict):
        raise ai_engine.AIError("AI yechim qaytarmadi")
    steps = [ai_engine._s(x, 500) for x in ai_engine._list(data.get("steps"), 14) if ai_engine._s(x)]
    code = []
    for blk in ai_engine._list(data.get("code"), 6):
        if isinstance(blk, dict):
            text = str(blk.get("text") or "").replace("\r", "").strip("\n")
            title = ai_engine._s(blk.get("title"), 80)
        else:
            text, title = str(blk or "").strip("\n"), ""
        if text.strip():
            code.append({"title": title, "text": text[:6000]})
    table = []
    for row in ai_engine._list(data.get("table"), 15):
        if isinstance(row, (list, tuple)) and row:
            table.append([ai_engine._s(c, 80) for c in list(row)[:6]])
    final = ai_engine._s(data.get("final"), 500)
    if not (steps or code or final):
        raise ai_engine.AIError("Yechim bo'sh chiqdi")
    return {"tool": ai_engine._s(data.get("tool"), 60) or name, "given": ai_engine._s(data.get("given"), 500),
            "formula": "", "steps": steps, "code": code, "table": table, "final": final,
            "difficulty": "o'rtacha"}
