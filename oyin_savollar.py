# -*- coding: utf-8 -*-
"""Kunlik qiziqarli viktorina savollari: (savol, [variantlar], to'g'ri_indeks, qiziqarli_fakt)."""
BANK = [
    ("Quruqlikdagi eng tez hayvon qaysi?", ["Gepard", "Sher", "Ot", "Yo'lbars"], 0, "Gepard bir necha soniyada soatiga 100 km dan oshiq tezlikka erishadi."),
    ("Qaysi sayyora «Qizil sayyora» deb ataladi?", ["Venera", "Mars", "Yupiter", "Merkuriy"], 1, "Marsning qizilligi yuzasidagi temir oksidi (zang) tufayli."),
    ("Oktopusning nechta yuragi bor?", ["1 ta", "2 ta", "3 ta", "8 ta"], 2, "Ikkitasi jabralarga, bittasi butun tanaga qon haydaydi."),
    ("Kamalakda qaysi rang yo'q?", ["Qizil", "Sariq", "Pushti", "Yashil"], 2, "Kamalakda 7 rang bor: qizil, to'q sariq, sariq, yashil, ko'k, zangori, binafsha."),
    ("Algoritm so'zi qaysi buyuk bobokalonimiz nomidan kelib chiqqan?", ["Ibn Sino", "Al-Xorazmiy", "Beruniy", "Ulug'bek"], 1, "Al-Xorazmiy ismining lotincha shakli «Algorizmi» — algoritm so'zi shundan."),
    ("3 ta mushuk 3 ta sichqonni 3 daqiqada tutadi. 100 ta mushuk 100 ta sichqonni necha daqiqada tutadi?", ["100", "33", "3", "1"], 2, "Har bir mushuk 3 daqiqada bitta sichqon tutadi. Mushuk ham, sichqon ham 100 ta — vaqt o'sha 3 daqiqa."),
    ("Qaysi hayvon kuniga taxminan 20 soat uxlaydi?", ["Jirafa", "Koala", "Fil", "Ot"], 1, "Koala evkalipt bargi bilan oziqlanadi, u kam energiya beradi — shuning uchun ko'p uxlaydi."),
    ("Kitobning 1-betidan 100-betigacha jami nechta raqam yoziladi?", ["189", "190", "192", "200"], 2, "1–9 dan 9 ta, 10–99 dan 180 ta, 100 dan 3 ta: jami 192."),
    ("Tarvuzning taxminan necha foizi suv?", ["50%", "70%", "92%", "100%"], 2, "Tarvuz 90 foizdan ko'proq suvdan iborat."),
    ("Qaysi qush uchmaydi?", ["Burgut", "Qaldirg'och", "Tuyaqush", "Kaptar"], 2, "Tuyaqush uchmaydi, lekin soatiga 70 km gacha yugura oladi."),
    ("Rubik kubi qaysi mamlakatda ixtiro qilingan?", ["Yaponiya", "Vengriya", "AQSh", "Germaniya"], 1, "Uni 1974-yilda vengriyalik me'mor Ernő Rubik o'ylab topgan."),
    ("Mirzo Ulug'bek nima bilan mashhur?", ["Rassomlik", "Astronomiya", "Tibbiyot", "Harbiy san'at"], 1, "U Samarqandda rasadxona qurdirib, yulduzlar katalogini tuzgan."),
    ("Eng kichik tub son qaysi?", ["0", "1", "2", "3"], 2, "2 — yagona juft tub son."),
    ("Koinotda eng ko'p tarqalgan element qaysi?", ["Kislorod", "Vodorod", "Temir", "Uglerod"], 1, "Yulduzlar asosan vodoroddan iborat."),
    ("Yer yuzasining taxminan necha foizini suv qoplagan?", ["51%", "61%", "71%", "81%"], 2, "Shuning uchun Yerni «ko'k sayyora» deyishadi."),
    ("Eng katta quruqlikdagi hayvon qaysi?", ["Karkidon", "Afrika fili", "Begemot", "Jirafa"], 1, "Afrika fili 6 tonnadan ham og'ir bo'lishi mumkin."),
    ("Qaysi hayvon sutemizuvchi emas?", ["Delfin", "Ko'rshapalak", "Kit", "Akula"], 3, "Akula — baliq, delfin va kit esa sutemizuvchi."),
    ("Toshkent metropoliteni qaysi yili ochilgan?", ["1967", "1977", "1987", "1997"], 1, "Markaziy Osiyodagi birinchi metro 1977-yil 6-noyabrda ochilgan."),
    ("Amir Temur qaysi shaharda tug'ilgan?", ["Buxoro", "Xiva", "Shahrisabz", "Termiz"], 2, "Shahrisabz (qadimgi Kesh) — Amir Temurning vatani."),
    ("Nima doim oldinda, lekin uni hech qachon ko'ra olmaysiz?", ["Soya", "Kelajak", "Shamol", "Tush"], 1, "Klassik topishmoq: kelajak har doim oldinda."),
    ("Nima yoshi ulg'aygan sari kichrayadi?", ["Sham", "Daraxt", "Bola", "Tosh"], 0, "Sham yonib, qisqarib boradi."),
    ("Bir kunda soat strelkalari necha marta ustma-ust tushadi?", ["12", "22", "24", "44"], 1, "Har 12 soatda 11 marta, ya'ni sutkada 22 marta."),
    ("1 dan 10 gacha bo'lgan sonlar yig'indisi nechaga teng?", ["45", "50", "55", "60"], 2, "Yosh Gauss ham shunday yig'indilarni tez hisoblagan: (1+10)·10/2 = 55."),
    ("Dunyodagi eng baland tog' qaysi?", ["K2", "Everest", "Elbrus", "Kilimanjaro"], 1, "Everest dengiz sathidan taxminan 8849 m balandlikda."),
    ("Oltinning kimyoviy belgisi qaysi?", ["Ag", "Fe", "Au", "Go"], 2, "Au — lotincha «aurum» (oltin) so'zidan."),
    ("Olimpiada o'yinlari necha yilda bir o'tkaziladi?", ["2", "3", "4", "5"], 2, "Yozgi va qishki o'yinlar har 4 yilda, navbat bilan o'tadi."),
    ("Shaxmatda eng kuchli figura qaysi?", ["Fil", "Ot", "Rux", "Farzin"], 3, "Farzin (ferz) istalgan yo'nalishda istalgan masofaga yura oladi."),
    ("Qaysi shahar Buyuk Ipak yo'lidagi mashhur shahar?", ["Oslo", "Madrid", "Samarqand", "London"], 2, "Samarqand va Buxoro Ipak yo'lining eng muhim markazlari bo'lgan."),
    ("Eng ko'p kishi ona tili sifatida so'zlashadigan til qaysi?", ["Ingliz", "Ispan", "Xitoy (mandarin)", "Rus"], 2, "Mandarin tilida milliardga yaqin odam so'zlashadi."),
    ("Insonning kattalikdagi skeletida nechta suyak bor?", ["106", "156", "206", "306"], 2, "Bolalarda suyak ko'proq, ular o'sish jarayonida qo'shilib ketadi."),
    ("Eng yengil gaz qaysi?", ["Kislorod", "Azot", "Vodorod", "Geliy"], 2, "Vodorod eng yengil, geliy esa ikkinchi."),
    ("Yer o'z o'qi atrofida taxminan necha soatda aylanadi?", ["12", "24", "48", "365"], 1, "Bir aylanish — bir sutka."),
    ("Qaysi sayyora eng katta?", ["Saturn", "Yupiter", "Neptun", "Yer"], 1, "Yupiterga 1300 ga yaqin Yer sig'adi."),
    ("Suv dengiz sathida necha darajada qaynaydi?", ["90°C", "100°C", "110°C", "120°C"], 1, "Balandlikda bosim kamayadi, suv pastroq haroratda qaynaydi."),
    ("Olimpiya futbolida maydonga har jamoadan nechta o'yinchi chiqadi?", ["9", "10", "11", "12"], 2, "Darvozabon bilan birga 11 nafar."),
    ("Bir yilda necha hafta bor?", ["48", "50", "52", "56"], 2, "365 kun ÷ 7 = 52 hafta va 1 kun."),
    ("Oyga birinchi odam qaysi yili qadam qo'ygan?", ["1959", "1969", "1979", "1989"], 1, "1969-yil, «Apollon-11» ekspeditsiyasi."),
    ("Kabisa yilida fevral necha kun bo'ladi?", ["28", "29", "30", "31"], 1, "Kabisa yili har 4 yilda bir marta keladi."),
    ("Eng katta okean qaysi?", ["Atlantika", "Hind", "Tinch", "Shimoliy Muz"], 2, "Tinch okeani Yer yuzasining uchdan bir qismiga yaqinini egallaydi."),
    ("Asalarining nechta oyog'i bor?", ["4", "6", "8", "10"], 1, "Barcha hasharotlar kabi asalari ham 6 oyoqli."),
]


# ---------------------------------------------------------------- cheksiz savollar: har foydalanuvchiga har kuni boshqa savol
import datetime as _dt
import hashlib as _hl
import os as _os
import random as _rnd

_HAFTA = ["Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba"]
_OYLAR = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"]
_SOZLAR = ["kitob", "daryo", "maktab", "talaba", "O'zbekiston", "Samarqand", "kompyuter", "universitet", "bilim", "sayohat",
           "kutubxona", "matematika", "olma", "anor", "qalam", "daftar", "quyosh", "yulduz", "tabiat", "madaniyat",
           "Buxoro", "Toshkent", "Xorazm", "ilm", "fan", "savol", "javob", "musobaqa", "g'alaba", "do'stlik"]


def _nums(rng, correct, n=3, lo=None, spread=None):
    spread = spread or max(3, abs(correct) // 5 or 3)
    s = {correct}
    tries = 0
    while len(s) < n + 1 and tries < 200:
        tries += 1
        v = correct + rng.choice([-1, 1]) * rng.randint(1, spread)
        if v != correct and (lo is None or v >= lo):
            s.add(v)
    i = 1
    while len(s) < n + 1:
        s.add(correct + i)
        i += 1
    return s


def _pack(rng, text, correct, others, fact, fmt=str):
    opts = [fmt(correct)] + [fmt(o) for o in others if fmt(o) != fmt(correct)][:3]
    rng.shuffle(opts)
    return (text, opts, opts.index(fmt(correct)), fact)


def _g_arifmetika(rng):
    a, b, c = rng.randint(12, 49), rng.randint(3, 9), rng.randint(5, 60)
    if rng.random() < .5:
        r = a * b + c
        t = "%d × %d + %d = ?" % (a, b, c)
    else:
        r = a * b - c
        t = "%d × %d − %d = ?" % (a, b, c)
    return _pack(rng, t, r, _nums(rng, r) - {r}, "Hisob-kitobni ko'nglingizda bajarish xotirani mashq qildiradi.")


def _g_ketma(rng):
    a, d = rng.randint(2, 30), rng.randint(2, 9)
    if rng.random() < .6:
        seq = [a + d * i for i in range(5)]
        r = a + d * 5
        fact = "Bu arifmetik progressiya: har bir keyingi son %d taga ortadi." % d
    else:
        k = rng.choice([2, 3])
        a = rng.randint(1, 5)
        seq = [a * k ** i for i in range(5)]
        r = a * k ** 5
        fact = "Bu geometrik progressiya: har bir keyingi son %d marta katta." % k
    return _pack(rng, "Qatorni davom ettiring: %s, ?" % ", ".join(map(str, seq)), r, _nums(rng, r) - {r}, fact)


def _g_foiz(rng):
    x = rng.choice(range(40, 401, 20))
    p = rng.choice([10, 20, 25, 50, 5])
    r = x * p // 100 if x * p % 100 == 0 else None
    if r is None:
        return _g_arifmetika(rng)
    return _pack(rng, "%d ning %d foizi necha bo'ladi?" % (x, p), r, _nums(rng, r, lo=1) - {r}, "Foiz so'zi lotincha «yuzdan» degani.")


def _g_birlik(rng):
    kind = rng.choice(["soat", "km", "kg", "hafta"])
    n = rng.randint(2, 9)
    if kind == "soat":
        t, r, f = "%d soat necha daqiqa?" % n, n * 60, "1 soat = 60 daqiqa."
    elif kind == "km":
        t, r, f = "%d kilometr necha metr?" % n, n * 1000, "Kilo — ming degani."
    elif kind == "kg":
        t, r, f = "%d kilogramm necha gramm?" % n, n * 1000, "1 kg = 1000 g."
    else:
        t, r, f = "%d hafta necha kun?" % n, n * 7, "Hafta 7 kundan iborat."
    return _pack(rng, t, r, {r + rng.choice([-1, 1]) * x for x in (10, 20, 30, 100, 50)}, f)


def _g_hafta(rng):
    y = rng.choice([2027, 2028, 2029, 2030])
    d = _dt.date(y, rng.randint(1, 12), rng.randint(1, 28))
    ans = _HAFTA[d.weekday()]
    others = [h for h in _HAFTA if h != ans]
    rng.shuffle(others)
    return _pack(rng, "%d-yil %d-%s qaysi hafta kuniga to'g'ri keladi?" % (y, d.day, _OYLAR[d.month - 1]), ans, others[:3],
                 "Taqvimni hisoblash uchun 7 ga bo'lgandagi qoldiqdan foydalaniladi.")


def _g_harf(rng):
    w = rng.choice(_SOZLAR)
    ch = rng.choice([c for c in "aeiou" if c in w.lower()] or ["a"])
    r = w.lower().count(ch)
    return _pack(rng, "«%s» so'zida «%s» harfi necha marta uchraydi?" % (w, ch), r, _nums(rng, r, lo=0, spread=2) - {r},
                 "Diqqat bilan sanash — eng yaxshi mashq.")


def _g_yosh(rng):
    a, b = rng.randint(8, 16), rng.randint(2, 7)
    r = a + b
    return _pack(rng, "Ali %d yoshda. Vali undan %d yosh katta. Vali necha yoshda?" % (a, b), r, _nums(rng, r, spread=4) - {r},
                 "Oddiy masalalar ham diqqatni charxlaydi.")


def _g_soat(rng):
    h = rng.randint(1, 8)
    add = rng.randint(2, 9) * 15
    t0 = _dt.datetime(2027, 1, 1, h, rng.choice([0, 15, 30, 45]))
    t1 = t0 + _dt.timedelta(minutes=add)
    fmt = lambda t: t.strftime("%H:%M")
    r = fmt(t1)
    alt = {fmt(t1 + _dt.timedelta(minutes=m)) for m in (-15, 15, 30, -30, 45)}
    return _pack(rng, "Soat %s. %d daqiqadan keyin soat necha bo'ladi?" % (fmt(t0), add), r, sorted(alt - {r}), "Vaqtni hisoblash kundalik hayotda kerak bo'ladi.")


_GENS = [_g_arifmetika, _g_ketma, _g_foiz, _g_birlik, _g_hafta, _g_harf, _g_yosh, _g_soat]
_SALT = _os.environ.get("QUIZ_SALT", "mx-quiz")


def quiz_for(uid, day):
    """Har foydalanuvchiga har kuni boshqa savol (deterministik: shu kun ichida o'zgarmaydi).
    Yarmi qo'lda yozilgan bankdan, yarmi cheksiz avtomatik savollardan. Variantlar tartibi ham har kimga boshqacha."""
    seed = int(_hl.sha256(("%s:%s:%s" % (_SALT, uid, day)).encode()).hexdigest()[:16], 16)
    rng = _rnd.Random(seed)
    if rng.random() < .5:
        text, opts, c, fact = BANK[rng.randrange(len(BANK))]
        order = list(range(len(opts)))
        rng.shuffle(order)
        return (text, [opts[i] for i in order], order.index(c), fact)
    return rng.choice(_GENS)(rng)
