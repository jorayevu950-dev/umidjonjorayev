# -*- coding: utf-8 -*-
"""3x4 rasm: odamning boshi (yuz, soch, bo'yin) ASL rasmdan o'zgarishsiz kesib olinadi va tayyor kostyum ustiga qo'yiladi.
Yuz piksellari faqat o'lchami moslanadi (retush, "yaxshilash", qayta chizish YO'Q)."""
import io
import logging
import os

import cv2
import numpy as np
from PIL import Image, ImageOps

log = logging.getLogger("foto34")

CW, CH = 600, 800                 # tayyor 3x4 rasm (piksel), nisbat 3:4
HEAD_FRAC = float(os.environ.get("FOTO_BOSH", "0.65"))   # tepa-iyak balandligi / rasm balandligi
TOP_FRAC = 0.06                  # soch tepasidan rasm tepasigacha
BG = {"oq": (255, 255, 255), "kok": (74, 127, 208)}


class FotoError(Exception):
    pass


# ------------------------------------------------------------------ yuz
def _cascade_dir():
    cands = []
    try:
        cands.append(cv2.data.haarcascades)
    except Exception:  # noqa: BLE001
        pass
    cands.append(os.path.join(os.path.dirname(cv2.__file__), "data"))
    for c in cands:
        if c and os.path.isdir(c) and os.path.exists(os.path.join(c, "haarcascade_frontalface_default.xml")):
            return c
    return None


def _haar_face(bgr):
    d = _cascade_dir()
    if not d:
        log.warning("3x4: haarcascade fayllari topilmadi")
        return None
    h, w = bgr.shape[:2]
    k = min(1.0, 900.0 / max(h, w))
    sm = cv2.resize(bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else bgr
    g = cv2.equalizeHist(cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY))
    sh, sw = g.shape
    for name, nb in (("haarcascade_frontalface_default.xml", 5), ("haarcascade_frontalface_alt2.xml", 4),
                     ("haarcascade_frontalface_alt.xml", 3), ("haarcascade_frontalface_default.xml", 3)):
        p = os.path.join(d, name)
        if not os.path.exists(p):
            continue
        faces = cv2.CascadeClassifier(p).detectMultiScale(g, scaleFactor=1.08, minNeighbors=nb,
                                                           minSize=(max(40, sw // 16), max(40, sw // 16)))
        if len(faces):
            log.warning("3x4: Haar (%s, nb=%d): %d ta yuz", name, nb, len(faces))
            return [tuple(int(v / k) for v in f) for f in faces]
    return []


_YUNET = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"


def _yunet_face(bgr):
    """YuNet (kichik model, birinchi marta yuklab olinadi)."""
    import tempfile
    import urllib.request
    path = os.path.join(tempfile.gettempdir(), "yunet.onnx")
    if not os.path.exists(path) or os.path.getsize(path) < 100000:
        urllib.request.urlretrieve(_YUNET, path)
    h, w = bgr.shape[:2]
    k = min(1.0, 960.0 / max(h, w))
    sm = cv2.resize(bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else bgr
    det = cv2.FaceDetectorYN.create(path, "", (sm.shape[1], sm.shape[0]), 0.6, 0.3, 5000)
    _, res = det.detect(sm)
    if res is None or not len(res):
        return []
    out = []
    for r in res:
        x, y, bw, bh = [float(v) / k for v in r[:4]]
        # YuNet qutisi qoshdan iyakkacha emas, butun yuzni o'rab oladi: iyak taxminan pastki chegara
        out.append((int(x), int(y + 0.05 * bh), int(bw), int(0.97 * bh)))
    log.warning("3x4: YuNet: %d ta yuz", len(out))
    return out


def find_face(bgr, vision_fn=None):
    """(x, y, w, h) - qosh atrofidan iyakkacha bo'lgan yuz qutisi. Topilmasa FotoError."""
    faces = None
    for name, fn in (("haar", _haar_face), ("yunet", _yunet_face), ("vision", vision_fn)):
        if fn is None:
            continue
        try:
            res = fn(bgr)
        except Exception:  # noqa: BLE001
            log.warning("3x4: %s yuz qidirishda xato", name, exc_info=True)
            continue
        if res and isinstance(res, tuple):
            res = [res]
        if res:
            faces = res
            break
        log.warning("3x4: %s yuz topmadi", name)
    if not faces:
        raise FotoError("Yuz topilmadi. Yuzingiz aniq ko'ringan, old tomondan tushgan rasm yuboring.")
    faces = sorted(faces, key=lambda f: -f[2] * f[3])
    if len(faces) > 1 and faces[1][2] * faces[1][3] > 0.45 * faces[0][2] * faces[0][3]:
        raise FotoError("Rasmda bir nechta yuz bor. Faqat bitta odam tushgan rasm yuboring.")
    return faces[0]


# ------------------------------------------------------------------ odam maskasi
_SESS = {"s": None, "state": "new"}
_LOCK = __import__("threading").Lock()


def _session(wait=False):
    """rembg sessiyasi (model birinchi marta yuklab olinadi). Tayyor bo'lmasa None (GrabCut ishlatiladi)."""
    if _SESS["state"] == "ready":
        return _SESS["s"]
    if _SESS["state"] in ("failed",) or not wait:
        return None
    return warm()


def warm():
    with _LOCK:
        if _SESS["state"] == "ready":
            return _SESS["s"]
        if _SESS["state"] == "failed":
            return None
        try:
            from rembg import new_session
            _SESS["s"] = new_session(os.environ.get("FOTO_MODEL", "u2netp"))
            _SESS["state"] = "ready"
            log.warning("3x4: rembg modeli tayyor")
        except Exception:  # noqa: BLE001
            _SESS["state"] = "failed"
            log.warning("3x4: rembg modeli yuklanmadi, GrabCut ishlatiladi", exc_info=True)
        return _SESS["s"]

def person_mask(bgr, face):
    """0..1 float maska (odam = 1). rembg bo'lsa u, aks holda GrabCut."""
    h, w = bgr.shape[:2]
    sess = _session(wait=False)
    if sess is not None:
        try:
            from rembg import remove  # noqa: WPS433
            k = min(1.0, 1100.0 / max(h, w))
            small = cv2.resize(bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else bgr
            rgba = remove(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)), session=sess)
            a = np.asarray(rgba.split()[-1], dtype=np.float32) / 255.0
            if k < 1:
                a = cv2.resize(a, (w, h), interpolation=cv2.INTER_LINEAR)
            return a
        except Exception:  # noqa: BLE001
            log.warning("rembg ishlamadi, GrabCut ishlatiladi", exc_info=True)
    fx, fy, fw, fh = face
    scale = min(1.0, 700.0 / max(h, w))
    sm = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else bgr.copy()
    s = scale
    sh, sw = sm.shape[:2]
    x0 = max(0, int((fx - 0.9 * fw) * s)); x1 = min(sw, int((fx + 1.9 * fw) * s))
    y0 = max(0, int((fy - 0.9 * fh) * s)); y1 = min(sh, int((fy + 2.6 * fh) * s))
    mask = np.full((sh, sw), cv2.GC_BGD, np.uint8)
    mask[y0:y1, x0:x1] = cv2.GC_PR_BGD
    # ehtimol odam: yuz atrofi (soch + bo'yin + yelka)
    cx = fx + fw / 2
    mask[max(0, int((fy - 0.55 * fh) * s)):min(sh, int((fy + 2.4 * fh) * s)),
         max(0, int((cx - 0.75 * fw) * s)):min(sw, int((cx + 0.75 * fw) * s))] = cv2.GC_PR_FGD
    # aniq odam: yuzning markazi va bo'yin
    mask[int((fy + 0.15 * fh) * s):int((fy + 0.95 * fh) * s), int((cx - 0.3 * fw) * s):int((cx + 0.3 * fw) * s)] = cv2.GC_FGD
    mask[int((fy + 1.15 * fh) * s):min(sh, int((fy + 1.45 * fh) * s)), int((cx - 0.18 * fw) * s):int((cx + 0.18 * fw) * s)] = cv2.GC_FGD
    # fon: kadr chetlari
    bgd = np.zeros((1, 65), np.float64); fgd = np.zeros((1, 65), np.float64)
    cv2.grabCut(sm, mask, None, bgd, fgd, 6, cv2.GC_INIT_WITH_MASK)
    m = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    # eng katta bog'langan bo'lak (yuz markazini o'z ichiga olgan)
    n, lab = cv2.connectedComponents(m)
    key = lab[min(sh - 1, int((fy + 0.5 * fh) * s)), min(sw - 1, int(cx * s))]
    if key:
        m = np.where(lab == key, 255, 0).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
    return m.astype(np.float32) / 255.0


# ------------------------------------------------------------------ kostyum
def _runs(alpha, cx, thr=40):
    """Har qatorda markaz ustunini o'z ichiga olgan shaffof oraliq (l, r) yoki None."""
    H, W = alpha.shape
    out = []
    for y in range(H):
        row = alpha[y] < thr
        if not row[cx]:
            out.append(None)
            continue
        l = cx
        while l > 0 and row[l - 1]:
            l -= 1
        r = cx
        while r < W - 1 and row[r + 1]:
            r += 1
        out.append((l, r))
    return out


def costume_geometry(rgba):
    """y0 - yoqa boshlanadigan qator, ow - yoqa teshigi kengligi, cxo - teshik markazi, yb - teshik pastki qatori."""
    a = np.asarray(rgba)[:, :, 3]
    H, W = a.shape
    cx = W // 2
    runs = _runs(a, cx)
    y0 = None
    for y, r in enumerate(runs):
        if r and (r[1] - r[0]) <= 0.55 * W:
            y0 = y
            break
    if y0 is None:
        raise FotoError("Kostyum fayli noto'g'ri")
    ys = min(H - 1, y0 + max(3, int(0.03 * H)))
    r = runs[ys] or runs[y0]
    ow = r[1] - r[0]
    cxo = (r[0] + r[1]) / 2.0
    yb = y0
    for y in range(y0, H):
        if runs[y]:
            yb = y
        else:
            break
    return {"y0": y0, "ow": ow, "cx": cxo, "yb": yb, "runs": runs}


# ------------------------------------------------------------------ yig'ish
def _chin_row(bgr, face):
    """Iyak qatori: teri rangi yuz markazida qayerda tugashiga qarab (yoqa/kiyim boshlangan joy), ko'rinadigan bo'yin bo'lsa quti pastidan."""
    fx, fy, fw, fh = face
    H, W = bgr.shape[:2]
    box_chin = fy + 0.93 * fh
    try:
        y1, y2 = int(fy + 0.40 * fh), int(fy + 0.70 * fh)
        x1, x2 = int(fx + 0.22 * fw), int(fx + 0.78 * fw)
        ycc = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb).astype(np.float32)
        ref = ycc[y1:y2, x1:x2].reshape(-1, 3)
        cr, cb = np.median(ref[:, 1]), np.median(ref[:, 2])
        cx = int(fx + fw / 2)
        bx1, bx2 = int(cx - 0.12 * fw), int(cx + 0.12 * fw)
        gap_ok = int(0.12 * fh)
        last, gap = int(fy + 0.55 * fh), 0
        for y in range(int(fy + 0.55 * fh), min(H, int(fy + 1.45 * fh))):
            band = ycc[y, bx1:bx2]
            d = np.sqrt((band[:, 1] - cr) ** 2 + (band[:, 2] - cb) ** 2)
            if (d < 18).mean() >= 0.55:
                last, gap = y, 0
            else:
                gap += 1
                if gap > gap_ok:
                    break
        chin = min(box_chin, float(last)) if last < box_chin else box_chin
    except Exception:  # noqa: BLE001
        chin = box_chin
    return max(chin, fy + 0.72 * fh)


def _neck_width(mask, face, rows):
    fx, fy, fw, fh = face
    y = int(min(mask.shape[0] - 1, fy + fh * 0.93 + 0.12 * fh))
    cx = int(fx + fw / 2)
    row = mask[y] > 0.5
    if not row[min(cx, len(row) - 1)]:
        return 0.58 * fw
    l = r = cx
    while l > 0 and row[l - 1]:
        l -= 1
    while r < len(row) - 1 and row[r + 1]:
        r += 1
    wd = r - l
    if wd < 0.38 * fw or wd > 0.85 * fw:
        return 0.58 * fw
    return float(wd)


def compose(bgr, face, mask, costume_rgba, bg="oq"):
    """Tayyor 3x4 rasm (PIL RGB, CW x CH)."""
    fx, fy, fw, fh = face
    H0, W0 = bgr.shape[:2]
    cxf = fx + fw / 2.0
    chin = _chin_row(bgr, face)
    # soch tepasi
    colx0, colx1 = int(max(0, cxf - 0.5 * fw)), int(min(W0, cxf + 0.5 * fw))
    ys = np.where((mask[:int(fy + 0.5 * fh), colx0:colx1] > 0.5).any(axis=1))[0]
    crown = float(ys.min()) if len(ys) else fy - 0.25 * fh
    crown = max(crown, fy - 0.9 * fh)
    D = chin - crown
    if D < 60:
        raise FotoError("Yuz juda kichik. Yuzga yaqinroq tushgan rasm yuboring.")
    if fw < 90:
        raise FotoError("Rasm sifati past (yuz juda mayda). Aniqroq rasm yuboring.")
    k = HEAD_FRAC * CH / D
    nw = _neck_width(mask, face, None) * k

    cos = costume_rgba
    geo = costume_geometry(cos)
    Wc, Hc = cos.size
    s_c = max(0.5, nw * 1.12 / max(40, geo["ow"]))
    # kostyum pastgacha yetib borishi uchun
    chin_out = TOP_FRAC * CH + HEAD_FRAC * CH
    y0_out = chin_out - 0.005 * HEAD_FRAC * CH
    need = (CH - y0_out) / max(1, (Hc - geo["y0"]))
    s_c = max(s_c, need)
    s_c = min(s_c, 2.6)
    # kostyum kengligi yelkalar uchun yetarli (kadrdan kengroq)
    s_c = max(s_c, (CW * 1.02) / Wc)
    cw_, ch_ = int(round(Wc * s_c)), int(round(Hc * s_c))
    cos_s = cos.resize((cw_, ch_), Image.LANCZOS)
    ox = int(round(CW / 2.0 - geo["cx"] * s_c))
    oy = int(round(y0_out - geo["y0"] * s_c))

    # --- fon
    canvas = Image.new("RGB", (CW, CH), BG[bg])

    # --- bosh qatlami (asl piksel, faqat o'lcham)
    sc = k
    sx0 = cxf - (CW / 2.0) / sc
    sy0 = crown - (TOP_FRAC * CH) / sc
    M = np.float32([[sc, 0, -sx0 * sc], [0, sc, -sy0 * sc]])
    interp = cv2.INTER_AREA if sc < 1 else cv2.INTER_CUBIC
    head = cv2.warpAffine(bgr, M, (CW, CH), flags=interp, borderMode=cv2.BORDER_REPLICATE)
    mk = cv2.warpAffine(mask, M, (CW, CH), flags=cv2.INTER_LINEAR, borderValue=0)
    mk = cv2.erode(mk, np.ones((3, 3), np.uint8), iterations=1)
    mk = cv2.GaussianBlur(mk, (0, 0), 1.1)
    # yon cheklov: bosh shaklidan tashqaridagi begona narsalar (qo'l, ramka, buyum) olib tashlanadi
    yy0 = np.arange(CH, dtype=np.float32)[:, None]
    eye_o = (fy + 0.40 * fh - sy0) * sc
    chin_o = (chin - sy0) * sc
    t = np.clip((yy0 - eye_o) / max(1.0, chin_o - eye_o), 0, 1)
    lim = (0.86 - 0.32 * t) * fw * k
    xx0 = np.arange(CW, dtype=np.float32)[None, :]
    mk = mk * np.clip((lim - np.abs(xx0 - CW / 2.0)) / 6.0 + 0.5, 0, 1)
    # yuz terisi rangi (yonoq/peshona): bo'yin va yoqa orasidagi kiyim aralashmasligi uchun
    sy0_, sy1_ = int(fy + 0.42 * fh), int(fy + 0.72 * fh)
    sx0_, sx1_ = int(fx + 0.22 * fw), int(fx + 0.78 * fw)
    fp = bgr[sy0_:sy1_, sx0_:sx1_].reshape(-1, 3)
    ycc_f = cv2.cvtColor(fp.reshape(-1, 1, 3), cv2.COLOR_BGR2YCrCb).reshape(-1, 3).astype(np.float32)
    cr_m, cb_m = np.median(ycc_f[:, 1]), np.median(ycc_f[:, 2])
    skin_face = np.median(fp, axis=0)[::-1].astype(np.float32)          # RGB
    ycc_h = cv2.cvtColor(head, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    dist = np.sqrt((ycc_h[:, :, 1] - cr_m) ** 2 + (ycc_h[:, :, 2] - cb_m) ** 2)
    skin_like = np.clip((16.0 - dist) / 6.0, 0, 1)
    skin_like = cv2.GaussianBlur(skin_like, (0, 0), 2.0)
    # bo'yin chizig'idan pastini kesish + yon cheklov
    cut = int(y0_out + 0.03 * HEAD_FRAC * CH)
    yy = np.arange(CH, dtype=np.float32)[:, None]
    chin_row = int(chin_out + 0.03 * HEAD_FRAC * CH)
    fade = np.clip((cut + 12 - yy) / 14.0, 0, 1)
    mk = mk * fade
    band = 0.62 * nw
    xx = np.arange(CW, dtype=np.float32)[None, :]
    inband = np.clip((band - np.abs(xx - CW / 2.0)) / 6.0 + 0.5, 0, 1)
    below = (yy > chin_row + 2)
    # oq yoqa/ko'ylak (yorqin, teri rangida emas) iyak ostida: iyak egri chizig'i tabiiy qolishi uchun faqat shu olib tashlanadi
    collar = np.clip((dist - 12.0) / 6.0, 0, 1) * np.clip((ycc_h[:, :, 0] - 140.0) / 30.0, 0, 1)
    collar = cv2.GaussianBlur(collar.astype(np.float32), (0, 0), 1.2)
    row_gate = (fy + 0.84 * fh - sy0) * sc
    mk = np.where(yy > row_gate, mk * (1.0 - collar), mk)
    mk = np.where(below, mk * inband * skin_like, mk)
    # iyak yonidagi kiyim (yoqa, kurtka): pastki yuz qatorlarida markaziy qismdan tashqari faqat teri rangidagi piksellar qoladi
    jaw_row = (fy + 0.80 * fh - sy0) * sc
    side = (yy > jaw_row) & (np.abs(xx - CW / 2.0) > 0.30 * fw * k) & (~below)
    mk = np.where(side, mk * skin_like, mk)

    # --- teri to'ldirish (yoqa teshigi)
    skin = skin_face * 0.97
    fill = np.zeros((CH, CW), np.float32)
    for y in range(geo["y0"], geo["yb"] + 1):
        r = geo["runs"][y]
        if not r:
            continue
        yo = int(round(y * s_c + oy))
        if not (0 <= yo < CH):
            continue
        a = int(round(r[0] * s_c + ox)); b = int(round(r[1] * s_c + ox))
        fill[max(0, yo - 1):min(CH, yo + 2), max(0, a):max(0, min(CW, b + 1))] = 1.0
    # teshikdan yuqoridagi oraliq: yoqa teshigining yuqori kengligida
    r0_ = geo["runs"][geo["y0"]]
    xl = r0_[0] * s_c + ox; xr = r0_[1] * s_c + ox
    ytop = chin_out - 0.03 * HEAD_FRAC * CH
    yb_ = geo["y0"] * s_c + oy + 2
    tw = min(0.80 * nw, xr - xl)
    poly = np.array([[CW / 2.0 - tw / 2, ytop], [CW / 2.0 + tw / 2, ytop], [xr, yb_], [xl, yb_]], np.int32)
    cv2.fillPoly(fill, [poly], 1.0)
    fill = cv2.GaussianBlur(fill, (0, 0), 3.0)
    fill = fill * np.clip((yy - (chin_out - 0.05 * HEAD_FRAC * CH)) / (0.07 * HEAD_FRAC * CH), 0, 1)
    sh = np.clip((yy - chin_out) / (0.14 * HEAD_FRAC * CH), 0, 1)
    grad = 0.84 + 0.16 * (sh * sh * (3 - 2 * sh))
    skin_img = (np.ones((CH, CW, 3), np.float32) * skin[None, None, :]) * grad[:, :, None]
    base = np.asarray(canvas, np.float32)
    base = base * (1 - fill[:, :, None]) + skin_img * fill[:, :, None]

    head_rgb = cv2.cvtColor(head, cv2.COLOR_BGR2RGB).astype(np.float32)
    out = base * (1 - mk[:, :, None]) + head_rgb * mk[:, :, None]

    # --- kostyum (ustida)
    layer = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    layer.paste(cos_s, (ox, oy))
    res = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    res = Image.alpha_composite(res, layer).convert("RGB")
    return res


def load_image(raw):
    im = Image.open(io.BytesIO(raw))
    im = ImageOps.exif_transpose(im).convert("RGB")
    if max(im.size) > 2400:
        im.thumbnail((2400, 2400), Image.LANCZOS)
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def make_photo(raw, costume_path, bg="oq", vision_fn=None):
    import time
    t0 = time.time()
    bgr = load_image(raw)
    log.warning("3x4: rasm o'qildi %s (%.1fs)", bgr.shape[:2], time.time() - t0)
    face = find_face(bgr, vision_fn)
    log.warning("3x4: yuz topildi %s (%.1fs)", face, time.time() - t0)
    mask = person_mask(bgr, face)
    log.warning("3x4: maska tayyor (%.1fs, rembg=%s)", time.time() - t0, _SESS["state"])
    cos = Image.open(costume_path).convert("RGBA")
    out = compose(bgr, face, mask, cos, bg)
    log.warning("3x4: tayyor (%.1fs)", time.time() - t0)
    return out


# ------------------------------------------------------------------ varaq 10x15
def sheet(photo, copies=8, dpi=300):
    """10x15 sm (landscape 15x10) varaq: 4x2 = 8 ta 3x4."""
    W, H = int(15 / 2.54 * dpi), int(10 / 2.54 * dpi)
    pw, ph = int(3 / 2.54 * dpi), int(4 / 2.54 * dpi)
    sh = Image.new("RGB", (W, H), "white")
    one = photo.resize((pw, ph), Image.LANCZOS)
    cols, rows = 4, 2
    gx = (W - cols * pw) // (cols + 1)
    gy = (H - rows * ph) // (rows + 1)
    n = 0
    from PIL import ImageDraw
    d = ImageDraw.Draw(sh)
    for r in range(rows):
        for c in range(cols):
            if n >= copies:
                break
            x = gx + c * (pw + gx); y = gy + r * (ph + gy)
            sh.paste(one, (x, y))
            d.rectangle([x - 1, y - 1, x + pw, y + ph], outline=(200, 200, 200))
            n += 1
    return sh


def to_jpeg(im, dpi=300, q=95):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q, dpi=(dpi, dpi))
    return b.getvalue()


def sheets_pdf(sheet_im, n):
    b = io.BytesIO()
    sheet_im.save(b, "PDF", resolution=300, save_all=True, append_images=[sheet_im] * (max(1, n) - 1))
    return b.getvalue()
