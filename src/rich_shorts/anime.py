"""Yopi式アニメレイヤー: デフォルメキャラ・動き・台詞吹き出し・動くスライドを既存動画に重畳する。

手法の分解 (YopiのPCアトリエ系の常見テクニックを、当社の既存素材で再現可能に翻訳したもの):
- キャラのデフォルメ: 既存の表情イラスト (白背景スタジオ絵) を切り抜き、縦横比を潰して
  「ちびキャラ化」 (squash) / 縦長化 (stretch) をランタイム変形で作る。専用素材は不要。
- キャラの動き: ポップイン (overshoot)・バウンス待機・震え (panic)・横からスライドイン・
  ジャンプ・スピン強調・発話中の口パク風スカッシュ振動を時刻関数で与える。
- 台詞: 吹き出し + 話者名 + タイプライター表示。キャラ横にテールを向ける。
- 効果アイコン: ？！・汗・怒りマーク・キラキラ・ハートを頭上に浮かせる (ドローイング生成)。
- 動くスライド: パネルが横から滑り込み、箇条書きが1行ずつポップ表示され、
  現在行にマーカー (黄色下線) がスイープし、強調語に丸囲みが描かれる。
- ミニキャラ化: size を小さくして画面隅に常駐させる「マスコット」配置が基本形。
透過PNG連番をffmpegで重畳するため、YouTube側でアルファが落ちても完成形は保持される
(skill youtube-shorts-publishing の既存教訓どおり)。
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
_FONT_BOLD = _ASSETS / "ZenMaruGothic-Bold.ttf"


def _font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(_FONT_BOLD), size)
    except Exception:
        return ImageFont.load_default()


# ---------------------------------------------------------------- cutout/deform
def cutout(img: Image.Image, mode: str = "whitekey", thresh: int = 238) -> Image.Image:
    """白背景スタジオ絵を透過切り抜きする。mode='circle' は顔円形クロップ。"""
    im = img.convert("RGBA")
    # 既に透明背景の素材 (rembg等で切り抜き済み) はそのまま使う。
    _a = im.getchannel("A")
    _lo, _hi = _a.getextrema()
    if _lo < 200:
        _hist = _a.histogram()
        if sum(_hist[:200]) / (_a.size[0] * _a.size[1]) > 0.02:
            return im
    if mode == "circle":
        w, h = im.size
        d = int(min(w, h) * 0.92)
        cx, cy = w // 2, int(h * 0.34)
        box = (max(0, cx - d // 2), max(0, cy - d // 2), min(w, cx + d // 2), min(h, cy + d // 2))
        im = im.crop(box)
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, im.size[0], im.size[1]), fill=255)
        im.putalpha(mask)
        return im
    # whitekey v3: 辺から領域成長 (隣接色差<=18) で背景だけを透明化する。
    # PIL floodfill はシード色との差で判定するため、質感のある背景グラデーション
    # (範囲30超) で取り残しが出る実測があった。隣接比較ならなだらかな勾配を
    # たどれる。明るい画素 (min>=185) のみを辿るため暗い輪郭が壁になる。
    w, h = im.size
    px = im.load()
    from collections import deque
    bg = bytearray(w * h)
    q: deque = deque()

    def _light(x: int, y: int) -> bool:
        r, g, b, _a = px[x, y]
        # 背景は低彩度 (白/灰/淡青グラデ) が前提。肌・シャツ等の彩度ある画素への
        # 漏れを止めるため彩度差の上限も課す (v6キャラの首漏れ実測対応)。
        # さらに暖色画素 (R>B+12) は肌色として背景にしない (顎の明部が青白背景と
        # 隣接色差<=18で連通して漏れた実測対応)。
        return (min(r, g, b) >= light_min and max(r, g, b) - min(r, g, b) <= 48
                and b >= r - 12)

    # 背景の明るさは画像ごとに違う (純白/薄灰/青グラデ) ため、辺画素の中央値から適応させる
    border_mins = []
    for x in range(w):
        for y in (0, h - 1):
            r0, g0, b0, _a0 = px[x, y]
            border_mins.append(min(r0, g0, b0))
    for y in range(h):
        for x in (0, w - 1):
            r0, g0, b0, _a0 = px[x, y]
            border_mins.append(min(r0, g0, b0))
    border_mins.sort()
    light_min = max(120, border_mins[len(border_mins) // 2] - 25)

    seeds = ([(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] +
             [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)])
    for (x, y) in seeds:
        idx = y * w + x
        if not bg[idx] and _light(x, y):
            bg[idx] = 1; q.append((x, y))
    while q:
        x, y = q.popleft()
        cr, cg, cb, _ca = px[x, y]
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h:
                ni = ny * w + nx
                if bg[ni] or not _light(nx, ny):
                    continue
                nr, ng, nb, _na = px[nx, ny]
                if max(abs(nr - cr), abs(ng - cg), abs(nb - cb)) <= 14:
                    bg[ni] = 1; q.append((nx, ny))
    alpha = Image.new("L", (w, h), 255)
    ap = alpha.load()
    for yy in range(h):
        base = yy * w
        for xx in range(w):
            if bg[base + xx]:
                ap[xx, yy] = 0
    im.putalpha(alpha)
    out = _fill_enclosed_holes(im)
    # 頭頂・脇腹の白毛への漏れ込みを閉じる: 膨張19→縮小11 のネット膨張4px。
    # 純クロージング(5/5)では幅の広い脇腹の欠けが残り (実測)、
    # 純膨張では白フチが太くなるため、差し引き+4pxに調整した)。
    # 膨張リングのRGBは元の背景色のままになるため、前景色を外側へ延長して
    # 白フチを消す (プリマルチプライ+ぼかしの標準的な色延長)。
    from PIL import ImageFilter, ImageMath
    a_orig = out.getchannel("A")
    a2 = a_orig.filter(ImageFilter.MaxFilter(19)).filter(ImageFilter.MinFilter(11))
    blur_a = a_orig.filter(ImageFilter.GaussianBlur(6))
    ext_channels = []
    for ch in out.convert("RGB").split():
        premult = ImageMath.lambda_eval(lambda args: args["convert"](args["a"] * args["b"] / 255, "L"), a=a_orig, b=ch)
        blurred = premult.filter(ImageFilter.GaussianBlur(6))
        ext = ImageMath.lambda_eval(lambda args: args["convert"](args["b"] * 255 / (args["a"] + 1), "L"), a=blur_a, b=blurred)
        ext_channels.append(ext)
    ext_rgb = Image.merge("RGB", ext_channels)
    # 縁の内側数pxの画素自体も背景と混色しているため、ぼかしアルファが
    # ほぼ255の内部だけ元RGBを使い、縁帯は延長色で置く。
    mask = blur_a.point(lambda v: 255 if v >= 250 else 0)
    rgb = Image.composite(out.convert("RGB"), ext_rgb, mask)
    out = rgb.convert("RGBA")
    out.putalpha(a2)
    return out


def _fill_enclosed_holes(img: Image.Image) -> Image.Image:
    """キャラ内部の閉じた透明穴 (白シャツへのフラッド漏れ等) を不透明に戻す。

    辺に接続した透明領域だけを背景として残し、内部の穴は元のRGBで復元する。
    """
    a = img.getchannel("A")
    inv = Image.eval(a, lambda v: 255 - v)
    w, h = inv.size
    for seed in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
                 (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]:
        if inv.getpixel(seed) > 0:
            ImageDraw.floodfill(inv, seed, 0)
    from PIL import ImageChops
    filled = ImageChops.lighter(a, inv)
    out = img.copy()
    out.putalpha(filled)
    return out


def keep_main_components(img: Image.Image, min_ratio: float = 0.05) -> Image.Image:
    """背景フラッド後に残る影・床などの孤立小片を除去する。

    実測 (当社表情9点・360px換算): 主成分は全体の96.5-100%、第2成分の最大は
    主成分比2.3% (surpriseの影)。5%以上の成分は保持し、それ未満を落とすことで
    手持ち小物等の正当な分離パーツは守りつつ debris だけを消せる。
    """
    from collections import deque
    alpha = img.getchannel("A")
    small = alpha.resize((180, max(8, int(180 * alpha.size[1] / alpha.size[0]))), Image.BILINEAR)
    w, h = small.size
    px = small.load()
    seen = bytearray(w * h)
    comps: list[list[int]] = []
    for yy in range(h):
        for xx in range(w):
            idx = yy * w + xx
            if px[xx, yy] > 10 and not seen[idx]:
                q = deque([(xx, yy)]); seen[idx] = 1; pts = []
                while q:
                    x, y = q.popleft(); pts.append((x, y))
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h:
                            ni = ny * w + nx
                            if not seen[ni] and px[nx, ny] > 10:
                                seen[ni] = 1; q.append((nx, ny))
                comps.append(pts)
    if not comps:
        return img
    comps.sort(key=len, reverse=True)
    keep = comps[0]
    thresh = len(comps[0]) * min_ratio
    mask = Image.new("L", (w, h), 0)
    mp = mask.load()
    for pts in comps:
        if len(pts) >= thresh:
            for (x, y) in pts:
                mp[x, y] = 255
    mask = mask.resize(alpha.size, Image.BILINEAR)
    # 拡大にじみで孤立小片の周りに半透明ハローが残るため、閾値で硬く戻す
    mask = mask.point(lambda v: 255 if v > 64 else 0)
    new_alpha = ImageChops_multiply(alpha, mask)
    out = img.copy()
    out.putalpha(new_alpha)
    bbox = out.getchannel("A").getbbox()
    if bbox and bbox != (0, 0, out.size[0], out.size[1]):
        pad = 6
        box = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
               min(out.size[0], bbox[2] + pad), min(out.size[1], bbox[3] + pad))
        out = out.crop(box)
    return out


def ImageChops_multiply(a: Image.Image, b: Image.Image) -> Image.Image:
    return Image.composite(a, Image.new("L", a.size, 0), b)


def trim_floor(img: Image.Image) -> Image.Image:
    """足元の床・地平線帯・楕円影を落とす (実測で確定した3段処理)。

    当社スプライトの白背景には壁-床の地平線帯と足元の楕円影があり、
    フラッドフィル (thresh30) では影の輪に囲まれて残る。
    - 下部32%: min(RGB)>=210 の明るい画素を透明化 (床・地平線帯)
    - 最下部12%: 低彩度の明灰 (min>=175, 彩度差<28) も透明化 (楕円影)
    パンダの脚は黒・足裏は黒のため欠けず、moko/shachifuku でも体・足の
    欠けなしをマゼンタ合成+目視で確認 (2026-12-14)。
    """
    out = img.convert("RGBA").copy()
    w, h = out.size
    px = out.load()
    y0 = int(h * 0.68)
    for y in range(y0, h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a > 0 and min(r, g, b) >= 210:
                px[x, y] = (r, g, b, 0)
    y1 = int(h * 0.88)
    for y in range(y1, h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a > 0 and min(r, g, b) >= 175 and (max(r, g, b) - min(r, g, b)) < 28:
                px[x, y] = (r, g, b, 0)
    return out


def deform(img: Image.Image, mode: str | None) -> Image.Image:
    """デフォルメ変形: squash=横広・縦潰し (ちび化), stretch=縦長, flip=左右反転。"""
    if not mode:
        return img
    w, h = img.size
    if mode == "squash":
        return img.resize((int(w * 1.25), int(h * 0.78)), Image.LANCZOS)
    if mode == "stretch":
        return img.resize((int(w * 0.82), int(h * 1.22)), Image.LANCZOS)
    if mode == "flip":
        return img.transpose(Image.FLIP_LEFT_RIGHT)
    return img


# ---------------------------------------------------------------- motion curves
def _ease_out_back(p: float) -> float:
    c = 1.70158
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


def _ease_out(p: float) -> float:
    return 1 - (1 - p) ** 3


def motion_offset(motion: str, t: float, dur: float) -> tuple[float, float, float, float]:
    """(dx, dy, scale, rot_deg) を返す。t=track開始からの経過秒, dur=track尺。"""
    p = min(1.0, t / dur) if dur > 0 else 1.0
    if motion == "pop_in":
        s = _ease_out_back(min(1.0, t / 0.35))
        return 0.0, 0.0, max(0.05, s), 0.0
    if motion in ("pop_in_idle", "pop_in_bounce"):
        s = _ease_out_back(min(1.0, t / 0.35))
        idle = math.sin(t * 4.2) * 8 if t > 0.35 else 0.0
        return 0.0, idle, max(0.05, s), math.sin(t * 2.1) * 2 if t > 0.35 else 0.0
    if motion == "slide_in":
        e = _ease_out(min(1.0, t / 0.5))
        return (1 - e) * 700, 0.0, 1.0, 0.0
    if motion == "slide_in_left":
        e = _ease_out(min(1.0, t / 0.5))
        return -(1 - e) * 700, 0.0, 1.0, 0.0
    if motion == "shake":
        return math.sin(t * 55) * 10 * (1 - p * 0.6), 0.0, 1.0, math.sin(t * 55) * 3
    if motion == "jump":
        ph = (t % 0.9) / 0.9
        dy = -abs(math.sin(ph * math.pi)) * 90
        sq = 1 - 0.12 * math.cos(ph * 2 * math.pi)
        return 0.0, dy, sq, 0.0
    if motion == "spin":
        e = _ease_out(min(1.0, t / 0.6))
        return 0.0, 0.0, 1.0, e * 360
    if motion == "pulse":
        return 0.0, 0.0, 1 + 0.08 * math.sin(t * 6.0), 0.0
    if motion == "talk":
        # 発話中: 縦方向スカッシュ振動 + 小さな上下 (口パク代替)
        return 0.0, math.sin(t * 11) * 4, 1.0, math.sin(t * 5.5) * 1.5
    if motion == "bounce":
        return 0.0, -abs(math.sin(t * 3.2)) * 26, 1.0, 0.0
    return 0.0, 0.0, 1.0, 0.0


# ---------------------------------------------------------------- effects / bubbles
def _draw_effect(draw: ImageDraw.ImageDraw, kind: str, cx: int, cy: int, s: float, t: float) -> None:
    bob = math.sin(t * 4) * 6 * s
    cy = int(cy + bob)
    big = _font(int(110 * s))
    if kind == "question":
        draw.text((cx, cy), "？", font=big, fill=(255, 90, 90, 255), anchor="mm",
                  stroke_width=int(6 * s), stroke_fill=(255, 255, 255, 255))
    elif kind == "surprise":
        draw.text((cx, cy), "！", font=big, fill=(255, 170, 0, 255), anchor="mm",
                  stroke_width=int(6 * s), stroke_fill=(255, 255, 255, 255))
    elif kind == "sweat":
        sx, sy, r = cx, cy, int(26 * s)
        draw.ellipse((sx - r, sy - r // 2, sx + r, sy + r * 2), fill=(110, 190, 255, 255),
                     outline=(255, 255, 255, 255), width=max(2, int(4 * s)))
        draw.polygon([(sx - r // 2, sy - r // 2), (sx + r // 2, sy - r // 2), (sx, sy - r * 2)],
                     fill=(110, 190, 255, 255))
    elif kind == "anger":
        wdt = int(8 * s)
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            draw.line((cx + dx * 30 * s, cy + dy * 30 * s, cx + dx * 6 * s, cy + dy * 6 * s),
                      fill=(230, 40, 40, 255), width=wdt)
        draw.line((cx - 34 * s, cy, cx + 34 * s, cy), fill=(230, 40, 40, 255), width=wdt)
        draw.line((cx, cy - 34 * s, cx, cy + 34 * s), fill=(230, 40, 40, 255), width=wdt)
    elif kind == "sparkle":
        for dx, dy, r in ((-40, -20, 20), (45, 15, 26), (5, 50, 15)):
            x, y = cx + dx * s, cy + dy * s
            rr = r * s * (1 + 0.25 * math.sin(t * 6 + dx))
            draw.polygon([(x, y - rr), (x + rr * .3, y - rr * .3), (x + rr, y),
                          (x + rr * .3, y + rr * .3), (x, y + rr), (x - rr * .3, y + rr * .3),
                          (x - rr, y), (x - rr * .3, y - rr * .3)], fill=(255, 215, 60, 255),
                         outline=(255, 255, 255, 255))
    elif kind == "heart":
        draw.text((cx, cy), "♥", font=_font(int(90 * s)), fill=(255, 90, 140, 255), anchor="mm",
                  stroke_width=int(5 * s), stroke_fill=(255, 255, 255, 255))


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur); cur = ""; continue
        if draw.textlength(cur + ch, font=font) <= max_w:
            cur += ch
        else:
            lines.append(cur); cur = ch
    if cur:
        lines.append(cur)
    return lines


def _bubble(frame: Image.Image, bx: int, by: int, bw: int, text: str, speaker: str,
            tail_to: tuple[int, int], reveal: float) -> None:
    draw = ImageDraw.Draw(frame, "RGBA")
    fnt = _font(max(16, bw // 16))
    name_f = _font(max(14, bw // 20))
    shown = text[:max(0, int(len(text) * reveal))]
    lines = _wrap(draw, shown if shown else " ", fnt, bw - 44)
    lh = fnt.size + 12
    # 下余白はフォントのアセント分を確保する (末行が枠線に掛かるのを防ぐ実測対応)
    bh = len(lines) * lh + 72
    # tail
    tx, ty = tail_to
    mid = (bx + bw // 2, by + bh)
    draw.polygon([(mid[0] - 18, mid[1] - 4), (mid[0] + 18, mid[1] - 4), (tx, ty)],
                 fill=(255, 255, 255, 245), outline=(30, 30, 40, 255))
    draw.rounded_rectangle((bx, by, bx + bw, by + bh), radius=28,
                           fill=(255, 255, 255, 245), outline=(30, 30, 40, 255), width=5)
    if speaker:
        draw.rounded_rectangle((bx + 16, by + 8, bx + 16 + draw.textlength(speaker, font=name_f) + 28, by + 8 + name_f.size + 14),
                               radius=12, fill=(56, 189, 248, 255))
        draw.text((bx + 30, by + 14), speaker, font=name_f, fill=(255, 255, 255, 255))
    y = by + 52
    for ln in lines:
        draw.text((bx + 22, y), ln, font=fnt, fill=(25, 25, 35, 255))
        y += lh


# ---------------------------------------------------------------- slide panel
def _slide_panel(frame: Image.Image, sl: dict, t: float, W: int, H: int,
                 layout: dict | None = None) -> None:
    fade = _ease_out(min(1.0, t / 0.45))
    if layout:
        pw = int(W * float(layout.get("w", 0.86)))
        ph = int(H * float(layout.get("h", 0.34)))
        base_x = int(W * float(layout.get("x", 0.07)))
        py = int(H * float(layout.get("y", 0.30)))
    else:
        pw, ph = int(W * 0.86), int(H * 0.34)
        base_x = int((W - pw) / 2)
        py = int(H * 0.30)
    px = int(base_x - (1 - fade) * W * 0.9)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    a = int(232 * fade)
    d.rounded_rectangle((px, py, px + pw, py + ph), radius=36, fill=(12, 20, 38, a),
                        outline=(56, 189, 248, 255), width=6)
    fscale = float(layout.get("font_scale", 1.0)) if layout else 1.0
    title_text = sl.get("title", "")
    tsize = int(pw * 0.058 * fscale)
    title_f = _font(tsize)
    while tsize > 24 and d.textlength(title_text, font=title_f) > pw - 72:
        tsize -= 4
        title_f = _font(tsize)
    d.text((px + 36, py + 26), title_text, font=title_f, fill=(125, 211, 252, 255))
    pf = _font(int(pw * 0.047 * fscale))
    points = sl.get("points", [])
    # 長い箇条書きがパネルからはみ出さないよう、最大行幅に合わせて縮小する
    max_ptw = pw - 90
    while pf.size > 24 and points and max(d.textlength("・" + pt, font=pf) for pt in points) > max_ptw:
        pf = _font(pf.size - 4)
    y = py + 40 + title_f.size + 22
    lh = pf.size + 26
    points = sl.get("points", [])
    hi = sl.get("highlight", -1)
    for i, pt in enumerate(points):
        start_i = 0.35 + i * 0.55
        if t < start_i:
            continue
        pop = _ease_out_back(min(1.0, (t - start_i) / 0.3))
        scale = max(0.2, pop)
        x = px + int(36 * scale)
        yy = y + int((1 - scale) * 14)
        d.text((x, yy), "・" + pt, font=pf, fill=(255, 255, 255, 255))
        if i == hi:
            # マーカー下線スイープ + 丸囲み
            tw = d.textlength("・" + pt, font=pf)
            sweep = min(1.0, max(0.0, (t - start_i - 0.3) / 0.5))
            d.rounded_rectangle((x, yy + pf.size + 12, x + tw * sweep, yy + pf.size + 28),
                                radius=8, fill=(255, 220, 60, 235))
            if sweep >= 1.0:
                d.rounded_rectangle((x - 12, yy - 8, x + tw + 12, yy + pf.size + 30),
                                    radius=26, outline=(255, 80, 80, 255), width=6)
        y += lh
    frame.alpha_composite(layer)


# ---------------------------------------------------------------- core render
_cache: dict[str, Image.Image] = {}


def _load_sprite(track: dict) -> Image.Image:
    key = track.get("image", "")
    if key not in _cache:
        im = Image.open(key)
        # 純Python whitekey を速くする: 切り抜き前に720pxへ縮小 (表示は最大でも数百px)
        im.thumbnail((720, 720), Image.LANCZOS)
        im = cutout(im, track.get("cutout", "whitekey"))
        if track.get("cutout", "whitekey") == "whitekey":
            im = keep_main_components(im)
            # trim_floor は全身スプライトの床除去用。バストポートレートでは
            # 首・胸元まで食べるため track で無効化できるようにする (実測対応)。
            if track.get("trim_floor", True):
                im = keep_main_components(trim_floor(im))
        _cache[key + track.get("cutout", "")] = im
    im = _cache[key + track.get("cutout", "")]
    im = deform(im, track.get("deform"))
    fb = float(track.get("fade_bottom", 0) or 0)
    if fb > 0:
        # 画像下端を透明へグラデーション (バスト絵の直線カットを画面下端で自然に隠す)
        w2, h2 = im.size
        grad = Image.new("L", (1, h2), 255)
        gp = grad.load()
        start = int(h2 * (1 - fb))
        for yy in range(start, h2):
            gp[0, yy] = int(255 * (1 - (yy - start) / max(1, (h2 - start))))
        grad = grad.resize((w2, h2))
        a2 = im.getchannel("A")
        from PIL import ImageChops as _IC
        im.putalpha(_IC.multiply(a2, grad))
    return im


def render_frames(spec: dict, out_dir: str | Path, width: int = 1080, height: int = 1920,
                  fps: int = 24) -> dict:
    """spec の tracks/slides を時刻どおり描いた透過連番PNGを書き出す。"""
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    total = float(spec.get("duration", 0))
    if total <= 0:
        total = max([float(t.get("end", 0)) for t in spec.get("tracks", [])] +
                    [float(s.get("end", 0)) for s in spec.get("slides", [])] + [0])
    n = int(total * fps)
    tracks = spec.get("tracks", [])
    sprites = {id(t): _load_sprite(t) for t in tracks}
    for fi in range(n):
        t = fi / fps
        frame = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        for sl in spec.get("slides", []):
            if float(sl.get("start", 0)) <= t < float(sl.get("end", total)):
                _slide_panel(frame, sl, t - float(sl.get("start", 0)), width, height,
                             layout=spec.get("slide_layout"))
        for tr in tracks:
            start, end = float(tr.get("start", 0)), float(tr.get("end", total))
            if not (start <= t < end):
                continue
            lt = t - start
            dur = end - start
            # scale はフレーム幅基準 (height比ではない)
            scale_unit = width / 1080.0
            base = int(float(tr.get("size", 420)) * scale_unit)
            dx, dy, sc, rot = motion_offset(tr.get("motion", "pop_in_idle"), lt, dur)
            size = max(8, int(base * sc))
            spr = sprites[id(tr)]
            half = spr.resize((size, max(8, int(size * spr.size[1] / spr.size[0]))), Image.LANCZOS)
            if rot:
                half = half.rotate(rot, expand=True, resample=Image.BICUBIC)
            cx = int(float(tr.get("x", width * 0.2)) * scale_unit + dx * scale_unit)
            cy = int(float(tr.get("y", height * 0.6)) * (height / 1920.0) + dy * scale_unit)
            # talk は縦スカッシュを口パク風に加える
            if tr.get("motion") == "talk":
                sq = 1 + 0.10 * math.sin(lt * 11)
                half = half.resize((half.size[0], max(8, int(half.size[1] / sq))), Image.LANCZOS)
            # 足元の影 (接地感)。jump/spin では薄くする。小パッチに描いてから合成し全画面合成を避ける
            # 画面下端に立つバストキャラでは影が汚れに見えるため track で無効化できる
            sh_a = 45 if tr.get("motion") in ("jump", "spin") else 100
            if tr.get("shadow", True) and sh_a > 0:
                sw, shh = int(half.size[0] * 0.62), max(10, int(half.size[1] * 0.07))
                sh = Image.new("RGBA", (sw, shh * 2), (0, 0, 0, 0))
                ImageDraw.Draw(sh).ellipse((0, 0, sw, shh * 2), fill=(0, 0, 0, sh_a))
                frame.alpha_composite(sh, (cx - sw // 2, cy + half.size[1] // 2 - shh))
            frame.alpha_composite(half, (cx - half.size[0] // 2, cy - half.size[1] // 2))
            if tr.get("effect"):
                ex = min(max(90, cx + half.size[0] // 2 + 30), width - 150)
                ey = max(70, cy - half.size[1] // 2 - 20)
                _draw_effect(ImageDraw.Draw(frame, "RGBA"), tr["effect"],
                             ex, ey,
                             scale_unit * (0.7 + 0.3 * _ease_out(min(1.0, lt / 0.3))), lt)
            bub = tr.get("bubble")
            if bub:
                bw = int(float(bub.get("width", 560)) * scale_unit)
                bx = min(max(16, cx - bw // 2), width - bw - 16)
                by = max(16, cy - half.size[1] // 2 - int(float(bub.get("dy", 300)) * scale_unit))
                tw = float(bub.get("typewriter_seconds", 1.2))
                lt_b = lt - float(bub.get("delay", 0.25))
                reveal = 1.0 if tw <= 0 else min(1.0, max(0.0, lt_b / tw))
                if lt_b >= 0:
                    _bubble(frame, bx, by, bw, bub.get("text", ""), bub.get("speaker", ""),
                            (cx, cy - half.size[1] // 2), reveal)
        frame.save(out / f"f{fi:05d}.png")
    return {"frames": n, "fps": fps, "duration": total, "dir": str(out)}


def apply_anime(input_mp4: str, spec: dict | str, out_mp4: str, fps: int = 24,
                width: int | None = None, height: int | None = None) -> dict:
    """既存動画へアニメレイヤー (透過連番) を重畳する。音声はそのまま保持。"""
    if isinstance(spec, str):
        spec = json.loads(Path(spec).read_text(encoding="utf-8"))
    fps = int(spec.get("fps", fps))
    info = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                           "-show_entries", "stream=width,height", "-of", "json", input_mp4],
                          capture_output=True, text=True)
    wh = json.loads(info.stdout)["streams"][0]
    W = width or int(wh["width"]); H = height or int(wh["height"])
    import tempfile
    import shutil
    tmp = Path(tempfile.mkdtemp(prefix="anime_"))
    try:
        fr = render_frames(spec, tmp / "frames", W, H, fps)
        cmd = ["ffmpeg", "-y", "-i", input_mp4, "-framerate", str(fps), "-i", str(tmp / "frames" / "f%05d.png"),
               "-filter_complex", f"[0:v][1:v]overlay=0:0:format=auto[v]",
               "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-c:a", "copy", "-movflags", "+faststart", "-shortest", out_mp4]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-2000:])
        return {"out": out_mp4, "frames": fr["frames"], "fps": fps, "width": W, "height": H,
                "duration": fr["duration"]}
    finally:
        # 連番PNGは一時作業物。残すと長尺レンダーでディスクを圧迫する (実測で枯渇)。
        shutil.rmtree(tmp, ignore_errors=True)
