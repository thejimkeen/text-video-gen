#!/usr/bin/env python3
"""Skia 动效引擎：storyboard JSON -> 参数化动效 -> 流式编码 MP4。

接 worker 的 render_fn 接口：render_skia(job, workdir, on_scene) -> (final, cover)
动效名字来自《动效词表》已验证部分；未知名字直接报错并列出可用词表，不静默降级。
转场 bands/split/coarse_cut 用 vendored 的 cinetic_fx.py（Cinetic, MIT）。
配乐 assets/*.mp3 为 Kevin MacLeod (incompetech.com), CC BY 4.0，发布需署名。
旁白走 Fish Audio API，key 只读环境变量 FISH_API_KEY；无 key 时跳过旁白
（只出画面+配乐），原因写进 workdir/render_notes.json 与 mp4 comment 元数据。
"""
import json, math, os, subprocess, urllib.request
from pathlib import Path

import numpy as np
import skia as sk

import cinetic_fx as fx

ASSETS = Path(__file__).parent / "assets"
FONT = os.environ.get("FONT_BOLD", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
FONT_R = os.environ.get("FONT_REGULAR", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
VOICES = {
    "纪实男声": "638db318c9574fecbffc42b212ccdbc5",
    "成熟男声": "c56da0374cec42ccb7603577f3e9db5c",
    "磁性男声": "48cce9c01c9a481e90c397d802ed8375",
    "青年男声": "54bb123f256947d08eb184541793926d",
    "嘉岚女声": "fbe02f8306fc4d3d915e9871722a39d5",
    "温柔女声": "26c259f0f07247c98899ae4cfa1774be",
    "新闻女声": "55ed5fcc586f4fd083ddef03c4019021",
    "甜美女声": "5a5f9f8cd244462493916d5652e7c913",
    "男声": "638db318c9574fecbffc42b212ccdbc5",   # 旧名兼容
    "女声": "fbe02f8306fc4d3d915e9871722a39d5",
}
BGM_FILES = {"carefree": "carefree.mp3", "sneaky": "sneaky.mp3",
             "shuffle": "shuffle.mp3", "elevator": "elevator.mp3",
             "forecast": "forecast.mp3"}
TRANSITIONS = ["硬切", "条带", "分屏弯折", "粗像素切割"]


def _num(params, key, default):
    """参数容错：LLM/前端可能给字符串或非数字（如 target='A8 A9'），转不了就用默认，不打死渲染。
    inf/nan 也算无效（float('inf') 能转，但 int() 时会崩）。"""
    v = (params or {}).get(key, default) if isinstance(params, dict) else default
    try:
        out = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return float(default)
    return out if math.isfinite(out) else float(default)

def _clamp(params, key, default, lo, hi):
    """数字参数再夹到合理区间：防 bars=0 除零、count=1e9 把渲染拖死这类值。"""
    return max(lo, min(hi, _num(params, key, default)))

def _seed(params, default):
    return int(abs(_num(params, "seed", default))) % (2 ** 31)

def C(r, g, b): return sk.Color(r, g, b)
PAPER, INK, BG = C(253, 250, 231), C(18, 18, 24), C(16, 16, 22)
COBALT, AQUA, CORAL, GOLD = C(70, 90, 255), C(133, 206, 209), C(255, 107, 107), C(255, 197, 66)
GREY = C(110, 110, 118)
COLORS = {"钴蓝": COBALT, "Aqua": AQUA, "珊瑚": CORAL, "金": GOLD,
          "纸": PAPER, "墨": INK, "灰": GREY, "白": C(255, 255, 255)}
STYLES = {
    "纸面": dict(bg=PAPER, fg=INK, sub=GREY, accent=COBALT, accent2=CORAL, dark=False),
    "深底": dict(bg=BG, fg=PAPER, sub=AQUA, accent=AQUA, accent2=CORAL, dark=True),
    "钴蓝": dict(bg=COBALT, fg=PAPER, sub=AQUA, accent=GOLD, accent2=AQUA, dark=True),
    "墨黑金": dict(bg=C(10,10,12), fg=C(245,240,225), sub=C(200,170,90), accent=GOLD, accent2=C(200,170,90), dark=True),
    "暖橙": dict(bg=C(255,243,230), fg=C(60,32,18), sub=C(160,100,70), accent=C(230,110,40), accent2=C(200,60,50), dark=False),
    "青绿": dict(bg=C(8,40,36), fg=C(235,250,245), sub=C(140,220,200), accent=C(60,200,170), accent2=GOLD, dark=True),
    "雾紫": dict(bg=C(38,30,58), fg=C(240,238,255), sub=C(190,180,230), accent=C(170,140,255), accent2=AQUA, dark=True),
    "报纸红": dict(bg=C(250,248,244), fg=C(25,25,25), sub=C(120,110,105), accent=C(200,35,45), accent2=INK, dark=False),
    "海军蓝": dict(bg=C(10,25,55), fg=C(240,246,255), sub=C(150,180,225), accent=C(80,160,255), accent2=GOLD, dark=True),
}

_tf = {}
def tf(font):
    if font not in _tf:
        _tf[font] = sk.Typeface.MakeFromFile(font)
        if _tf[font] is None:
            raise RuntimeError(f"字体加载失败: {font}（Docker 需 fonts-noto-cjk）")
    return _tf[font]

def clamp(x): return max(0.0, min(1.0, x))
def ease(p): return 1 - (1 - p) ** 3
def back(p):
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (p - 1) ** 3 + c1 * (p - 1) ** 2
def seg(t, a, b): return ease(clamp((t - a) / max(1e-6, b - a)))
def paint(color, alpha=1.0):
    p = sk.Paint(AntiAlias=True, Color=color)
    p.setAlphaf(clamp(alpha)); return p
def tw(s, size, font=FONT):
    return sk.Font(tf(font), size).measureText(s)
def text(c, s, x, y, size, color, font=FONT, alpha=1.0):
    if not str(s):
        return
    c.drawTextBlob(sk.TextBlob(s, sk.Font(tf(font), size)), x, y, paint(color, alpha))

class Ctx:
    def __init__(self, W, H, style_name):
        self.W, self.H = W, H
        self.portrait = H > W
        self.st = STYLES[style_name]
        self.t, self.dur = 0.0, 1.0
        self.page_t, self.page_dur = 0.0, 1.0
        self.start_offset = 0.0
    @property
    def margin(self): return int(self.W * 0.09)
    def fit_size(self, lines, want, max_w=None):
        """只给数字、卡片标签这类不能分页的短槽位用；正文走 wrap_lines + 分页，不缩字。"""
        max_w = max_w or self.W * 0.84
        try:
            size = float(str(want).replace(",", "").strip())
            if not math.isfinite(size):
                raise ValueError
        except (TypeError, ValueError):
            size = 110.0
        size = max(28.0, min(340.0, size))
        for ln in lines:
            w = tw(str(ln), size)
            if w > max_w:
                size = int(size * max_w / w)
        return max(28, size)
    def wrap_lines(self, value, size, max_w=None, font=FONT):
        """按固定字号换行。优先在标点/空格后断，避免标点落到下一行开头。"""
        max_w = max_w or self.W * 0.84
        out = []
        for raw in str(value or "").split("\n"):
            s = raw.strip()
            if not s:
                continue
            while s and tw(s, size, font) > max_w:
                cut = 0
                for i in range(1, len(s) + 1):
                    if tw(s[:i], size, font) <= max_w:
                        cut = i
                    else:
                        break
                cut = max(1, cut)
                # 断点附近有标点或空格时退到那里，句子读起来不断在词中间。
                floor = max(1, int(cut * 0.82))
                for i in range(cut, floor - 1, -1):
                    if s[i - 1] in "，。；：、,.!?！？;:)）】」』 ":
                        cut = i
                        break
                out.append(s[:cut].strip())
                s = s[cut:].strip()
            if s:
                out.append(s)
        return out
    def paginate(self, lines, max_lines, active_dur=None, start_offset=0.0):
        """把行分成页，按本幕进度切换；页时长按字数分配，最后一页留到幕尾。"""
        if not lines:
            self.page_t, self.page_dur = self.t, max(0.1, self.dur)
            return []
        pages = [lines[i:i + max_lines] for i in range(0, len(lines), max_lines)]
        if len(pages) == 1:
            self.page_t, self.page_dur = self.t, max(0.1, self.dur)
            return pages[0]
        active = max(0.1, float(active_dur if active_dur is not None else self.dur))
        weights = [max(1, sum(len(ln) for ln in page)) for page in pages]
        total = sum(weights)
        starts, acc = [], max(0.0, float(start_offset or 0.0))
        for w in weights:
            starts.append(acc)
            acc += active * w / total
        idx = 0
        for i, start in enumerate(starts):
            if self.t >= start:
                idx = i
        self.page_t = max(0.0, self.t - starts[idx])
        self.page_dur = max(0.1, active * weights[idx] / total)
        return pages[idx]
    def title_block(self, scene, size=None, max_w=None, max_lines=None):
        prm = scene.get("params") if isinstance(scene.get("params"), dict) else {}
        want = size if size is not None else _clamp(prm, "size", 150 if not self.portrait else 130, 28, 340)
        try:
            size = float(str(want).replace(",", "").strip())
            if not math.isfinite(size):
                raise ValueError
        except (TypeError, ValueError):
            size = 150.0 if not self.portrait else 130.0
        size = max(28.0, min(340.0, size))
        lines = self.wrap_lines(scene.get("screen_text", ""), size, max_w)
        has_sub = bool(scene.get("sub_text") or prm.get("sub_text"))
        if max_lines is None:
            max_lines = (3 if has_sub else 4) if self.portrait else (2 if has_sub else 3)
        lines = self.paginate(lines, max_lines)
        lh = size * 1.28
        total = lh * len(lines)
        default_y = self.H * (0.42 if has_sub and self.portrait else
                              0.40 if has_sub else 0.46)
        cy = _clamp(prm, "y", default_y, 0, self.H)
        return lines, size, cy - total / 2 + size * 0.82, lh
    def draw_lines(self, c, lines, size, y0, lh, color, alpha=1.0, dx=0.0, align="left"):
        for i, ln in enumerate(lines):
            x = self.margin + dx
            if align == "center":
                x = (self.W - tw(ln, size)) / 2 + dx
            text(c, ln, x, y0 + i * lh, size, color, alpha=alpha)
    def sub(self, c, scene, y, alpha=1.0, align="left"):
        prm = scene.get("params") if isinstance(scene.get("params"), dict) else {}
        s = scene.get("sub_text") or prm.get("sub_text")
        if not s: return
        size = 52 if not self.portrait else 46
        lines = self.paginate(self.wrap_lines(s, size, font=FONT_R), 2)
        for i, ln in enumerate(lines):
            x = self.margin if align == "left" else (self.W - tw(ln, size, FONT_R)) / 2
            text(c, ln, x, y + i * size * 1.28, size, self.st["sub"],
                 font=FONT_R, alpha=alpha)
    def base(self, c):
        c.clear(self.st["bg"])
        dp = paint(AQUA if self.st["dark"] else COBALT, 0.20)
        for i in range(8):
            for j in range(4):
                c.drawCircle(self.margin * 0.6 + i * 44, 90 + j * 44, 5, dp)
    def subtitle(self, c, s, start_offset=0.0):
        if not s: return
        size = 40 if not self.portrait else 42
        max_w = self.W - 156
        # 有旁白时音频在幕首 0.35 秒后开始，幕尾约留 0.55 秒；字幕在播报区间内按字数切换。
        active = max(0.5, self.dur - start_offset - (0.55 if start_offset else 0.0))
        lines = self.paginate(self.wrap_lines(s, size, max_w, font=FONT_R), 2,
                              active_dur=active, start_offset=start_offset)
        if not lines: return
        w = max(tw(ln, size, FONT_R) for ln in lines) + 56
        h = 68 if len(lines) == 1 else 116
        bottom = self.H - (40 if not self.portrait else 142)
        x, y = (self.W - w) / 2, bottom - h
        p = sk.Paint(AntiAlias=True, Color=C(10, 10, 14)); p.setAlphaf(0.72)
        c.drawRoundRect(sk.Rect.MakeXYWH(x, y, w, h), 28, 28, p)
        for i, ln in enumerate(lines):
            text(c, ln, (self.W - tw(ln, size, FONT_R)) / 2,
                 y + 47 + i * 48, size, PAPER, font=FONT_R)

def stagger(ctx, c, lines, size, y0, lh, color, t, step=0.09, align="left"):
    total = sum(len(ln) for ln in lines) or 1
    # 长页不能逐字入场拖完整页：把入场总时长压在页时长的 45% 内，字号不变。
    step = min(step, max(0.012, min(2.2, ctx.page_dur * 0.45) / total))
    line_delay = min(0.35, step * 4)
    seen = 0
    for li, ln in enumerate(lines):
        x = ctx.margin if align == "left" else (ctx.W - tw(ln, size)) / 2
        cx = x
        for i, ch in enumerate(ln):
            p = clamp((t - 0.25 - li * line_delay - seen * step) / 0.5)
            seen += 1
            text(c, ch, cx, y0 + li * lh + (1 - back(p)) * 120, size, color, alpha=p)
            cx += tw(ch, size)

# ---------- 动效组件：fn(ctx, c, scene, t, dur, img) ----------
def m_stagger(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    stagger(ctx, c, lines, size, y0, lh, ctx.st["fg"], ctx.page_t,
            step=_clamp(s["params"],"step",0.09,0,1))
    ctx.sub(c, s, y0 + lh * len(lines) + 40, alpha=seg(ctx.page_t, 1.4, 2.1))

def m_slide(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    p = seg(ctx.page_t, 0.1, 0.8); dist = _clamp(s["params"],"distance",90,-1000,1000)
    ctx.draw_lines(c, lines, size, y0, lh, ctx.st["fg"], alpha=p, dx=(1 - p) * -dist)
    ctx.sub(c, s, y0 + lh * len(lines) + 40, alpha=seg(ctx.page_t, 0.9, 1.6))

def m_fade(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    ctx.draw_lines(c, lines, size, y0, lh, ctx.st["fg"], alpha=seg(ctx.page_t, 0, 0.7))
    ctx.sub(c, s, y0 + lh * len(lines) + 40, alpha=seg(ctx.page_t, 0.6, 1.3))

def m_stamp(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    p = clamp(ctx.page_t / 0.55)
    fs = _clamp(s["params"],"from_scale",2.6,0.1,6)
    scale = fs - (fs - 1) * back(p)
    shake = (1 - p) * _clamp(s["params"],"shake",13,0,100) * math.sin(ctx.page_t * 90)
    c.save(); c.translate(ctx.W / 2 + shake, ctx.H * 0.46); c.scale(scale, scale)
    for i, ln in enumerate(lines):
        text(c, ln, -tw(ln, size) / 2, (i - (len(lines) - 1) / 2) * lh + size * 0.36,
             size, ctx.st["fg"], alpha=p)
    c.restore()
    ctx.sub(c, s, ctx.H * 0.46 + lh * len(lines) / 2 + 90,
            alpha=seg(ctx.page_t, 0.9, 1.6), align="center")

def m_count(ctx, c, s, t, dur, img):
    prm = s["params"]; target = _clamp(prm,"target",100,-1e9,1e9)
    label = str(s.get("screen_text", "") or "")
    size = _clamp(prm,"size",110,28,340)
    if label:
        lines = ctx.paginate(ctx.wrap_lines(label, size), 2)
        y0 = ctx.H * (0.30 if len(lines) == 1 else 0.22)
        ctx.draw_lines(c, lines, size, y0, size * 1.28, ctx.st["fg"],
                       alpha=seg(ctx.page_t, 0, 0.5))
    n = target * seg(t, 0.5, 0.5 + _clamp(prm,"count_seconds",2.0,0.1,10))
    num = f"{int(round(n)):,}" if target >= 100 else f"{n:.0f}"
    num = f"{prm.get('prefix','') or ''}{num}{prm.get('suffix','') or ''}"
    nsize = ctx.fit_size([num], _clamp(prm,"number_size",210,28,420))
    text(c, num, ctx.margin, ctx.H * 0.56, nsize, COLORS.get(prm.get("color"), ctx.st["accent"]))
    ctx.sub(c, s, ctx.H * 0.56 + 110, alpha=seg(t, 1.4, 2.1))

def m_bars(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s, max_lines=2, size=_clamp(s["params"],"size",110,28,340))
    ctx.draw_lines(c, lines, size, ctx.H * 0.30, lh, ctx.st["fg"], alpha=seg(t, 0, 0.5))
    n = int(_clamp(s["params"],"bars",24,1,64)); amp = _clamp(s["params"],"amplitude",150,0,600)
    bw = min(32, (ctx.W - ctx.margin * 2) / n)
    for i in range(n):
        h = 50 + amp * abs(math.sin(t * 3 + i * 0.7)) * seg(t, 0.4, 1.2)
        c.drawRect(sk.Rect.MakeXYWH(ctx.margin + i * bw, ctx.H * 0.82 - h, bw * 0.62, h),
                   paint([COBALT, AQUA, CORAL, GOLD][i % 4]))
    ctx.sub(c, s, ctx.H * 0.30 + lh * len(lines) + 30, alpha=seg(t, 1.0, 1.7))

def m_particles(ctx, c, s, t, dur, img):
    rng = np.random.default_rng(_seed(s["params"],7))
    n = int(_clamp(s["params"],"count",90,0,400))
    for i in range(n):
        px, py, sp, r = rng.uniform(0, ctx.W), rng.uniform(0, ctx.H), rng.uniform(8, 40), rng.uniform(1.5, 4)
        c.drawCircle(px + math.sin(t + i) * 12, (py - t * sp) % ctx.H, r,
                     paint(AQUA, _clamp(s["params"],"alpha",0.35,0,1)))
    m_stagger(ctx, c, s, t, dur, img)

def m_ring(ctx, c, s, t, dur, img):
    cx = ctx.W * 0.80 if not ctx.portrait else ctx.W * 0.5
    cy = ctx.H * 0.28 if not ctx.portrait else ctx.H * 0.24
    R = _clamp(s["params"],"radius",150,10,600)
    c.save(); c.translate(cx, cy); c.rotate(t * _clamp(s["params"],"speed",24,-360,360))
    rp = paint(COBALT if not ctx.st["dark"] else AQUA, 0.9)
    rp.setStyle(sk.Paint.kStroke_Style); rp.setStrokeWidth(10)
    rp.setPathEffect(sk.DashPathEffect.Make([46, 30], 0))
    c.drawCircle(0, 0, R, rp); c.restore()
    c.drawCircle(cx, cy, 26 + 8 * math.sin(t * 4), paint(GOLD))
    m_slide(ctx, c, s, t, dur, img)

def m_morph(ctx, c, s, t, dur, img):
    cx = ctx.W * 0.74 if not ctx.portrait else ctx.W * 0.5
    cy = ctx.H * 0.32 if not ctx.portrait else ctx.H * 0.26
    R = _clamp(s["params"],"radius",130,10,600); period = _clamp(s["params"],"period",3,0.5,30)
    ph = (t % period) / period * 3
    path = sk.Path()
    for k in range(72):
        a = k / 72 * 2 * math.pi
        rs = [R, R * 0.82 / max(abs(math.cos(a)), abs(math.sin(a))),
              R * 0.72 / max(0.35, math.cos((a + math.pi / 2) % (2 * math.pi / 3) - math.pi / 3))]
        i0, frac = int(ph) % 3, ph - int(ph)
        r = rs[i0] * (1 - ease(frac)) + rs[(i0 + 1) % 3] * ease(frac)
        x, y = cx + r * math.cos(a + t * 0.4), cy + r * math.sin(a + t * 0.4)
        path.moveTo(x, y) if k == 0 else path.lineTo(x, y)
    path.close()
    c.drawPath(path, paint(CORAL, 0.92))
    m_slide(ctx, c, s, t, dur, img)

def m_marquee(ctx, c, s, t, dur, img):
    word = str(s["params"].get("text") or s.get("screen_text", "") or " ")
    size = int(_clamp(s["params"],"size",64,16,200)); speed = _clamp(s["params"],"speed",260,-2000,2000)
    unit = word + " · " if not word.endswith("·") else word + " "
    uw = max(1.0, tw(unit, size))
    rep = unit * (int(ctx.W / uw) + 3)
    off = -(t * speed) % uw
    text(c, rep, off, ctx.H * 0.14, size, ctx.st["fg"], alpha=0.55)
    text(c, rep, off - uw / 2, ctx.H * 0.93, size, ctx.st["fg"], alpha=0.55)
    if s["params"].get("title"):
        sz = 130 if ctx.portrait else 150
        lines = ctx.paginate(ctx.wrap_lines(s["params"]["title"], sz),
                             4 if ctx.portrait else 3)
        y0 = ctx.H * 0.52 - (len(lines) - 1) * sz * 0.64
        stagger(ctx, c, lines, sz, y0, sz * 1.28, ctx.st["fg"], ctx.page_t, align="center")

def m_cards(ctx, c, s, t, dur, img):
    prm = s["params"]
    raw_cards = prm.get("cards")
    cards = []
    if isinstance(raw_cards, list):
        for card in raw_cards[:6]:  # LLM 可能给字符串列表，统一成 {big, small}
            if isinstance(card, dict):
                cards.append(card)
            elif card is not None:
                cards.append({"big": str(card), "small": ""})
    if not cards:
        parts = [p.strip() for p in str(s.get("screen_text", "") or "").replace("→", "|").split("|") if p.strip()]
        cards = [{"big": p, "small": ""} for p in parts[:6]] or [{"big": "", "small": ""}]
    n = len(cards)
    gap = 40; cw = (ctx.W - ctx.margin * 2 - gap * (n - 1)) / n if not ctx.portrait else ctx.W - ctx.margin * 2
    ch = 340 if not ctx.portrait else 260
    y_base = ctx.H * 0.38 if not ctx.portrait else ctx.H * 0.30
    if prm.get("title") or s.get("sub_text"):
        ttl = str(prm.get("title") or s.get("sub_text"))
        sz = 96
        ttl_lines = ctx.paginate(ctx.wrap_lines(ttl, sz), 2)
        for j, ln in enumerate(ttl_lines):
            text(c, ln, ctx.margin, ctx.H * 0.24 - (len(ttl_lines) - 1 - j) * sz * 1.28,
                 sz, ctx.st["fg"], alpha=seg(ctx.page_t, 0, 0.5))
    for i, card in enumerate(cards):
        p = clamp((t - 0.4 - i * _clamp(prm,"step",0.45,0,2)) / 0.7)
        x = ctx.margin + i * (cw + gap) if not ctx.portrait else ctx.margin
        y = y_base + (i * (ch + 36) if ctx.portrait else 0) + (1 - back(p)) * 420
        hot = card.get("hot") or prm.get("hot_index") == i
        grow = 1 + (0.08 * seg(t, 2.2, 2.9) if hot else 0)
        c.save(); c.translate(x + cw / 2, y + ch / 2)
        c.rotate((1 - p) * -8 + math.sin(t * 1.6 + i) * 1.2); c.scale(grow, grow)
        c.drawRoundRect(sk.Rect.MakeXYWH(-cw / 2, -ch / 2, cw, ch), 32, 32,
                        paint(CORAL if hot else C(255, 255, 255)))
        big = str(card.get("big", "")); bsz = 96
        big_lines = ctx.paginate(ctx.wrap_lines(big, bsz, cw * 0.86), 2)
        for j, ln in enumerate(big_lines):
            text(c, ln, -tw(ln, bsz) / 2,
                 10 - (len(big_lines) - 1) * bsz * 0.64 + j * bsz * 1.28,
                 bsz, PAPER if hot else INK, alpha=p)
        small = str(card.get("small", ""))
        if small:
            ssz = 46
            small_lines = ctx.paginate(
                ctx.wrap_lines(small, ssz, cw * 0.86, font=FONT_R), 2)
            for j, ln in enumerate(small_lines):
                text(c, ln, -tw(ln, ssz, FONT_R) / 2,
                     95 + j * ssz * 1.28, ssz,
                     PAPER if hot else GREY, font=FONT_R, alpha=p)
        c.drawCircle(0, -ch / 2 + 56, 26, paint([CORAL, GOLD, AQUA][i % 3], p))
        c.restore()
        if i < n - 1 and not ctx.portrait:
            text(c, "→", x + cw + 2, y_base + ch / 2 + 30, 72, ctx.st["accent"],
                 alpha=seg(t, 1.2 + i * 0.45, 1.7 + i * 0.45))

def m_underline(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    stagger(ctx, c, lines, size, y0, lh, ctx.st["fg"], ctx.page_t)
    w = _clamp(s["params"],"length",700,0,3000) * seg(t, 1.2, 2.0)
    c.drawRect(sk.Rect.MakeXYWH(ctx.margin + 6, y0 + lh * (len(lines) - 1) + 46, w, 14),
               paint(COLORS.get(s["params"].get("color"), CORAL)))
    ctx.sub(c, s, y0 + lh * len(lines) + 110, alpha=seg(t, 1.6, 2.3))

def m_diagonal(ctx, c, s, t, dur, img):
    p = seg(t, 0, 1.0); bw = _clamp(s["params"],"width",520,0,3000) * p
    x0 = ctx.W - bw
    path = sk.Path()
    path.moveTo(x0 + 220, 0); path.lineTo(ctx.W, 0)
    path.lineTo(ctx.W, ctx.H); path.lineTo(x0 - 220, ctx.H); path.close()
    c.drawPath(path, paint(COLORS.get(s["params"].get("color"), AQUA)))
    m_slide(ctx, c, s, t, dur, img)

def m_dots(ctx, c, s, t, dur, img):
    cols, rows = int(_clamp(s["params"],"cols",14,0,60)), int(_clamp(s["params"],"rows",8,0,60))
    for i in range(cols):
        for j in range(rows):
            r = 6 + 3 * math.sin(t * 2 + i * 0.5 + j * 0.4)
            c.drawCircle(ctx.W * 0.55 + i * 56, ctx.H * 0.18 + j * 56, max(2, r),
                         paint(ctx.st["accent"], 0.35))
    m_slide(ctx, c, s, t, dur, img)

def _img_card(ctx, c, img, x, y, w, h, zoom=1.0, alpha=1.0):
    c.save()
    clip = sk.RRect.MakeRectXY(sk.Rect.MakeXYWH(x, y, w, h), 28, 28)
    c.clipRRect(clip, sk.ClipOp.kIntersect, True)
    iw, ih = img.width(), img.height()
    sc = max(w / iw, h / ih) * zoom
    dw, dh = iw * sc, ih * sc
    p = sk.Paint(AntiAlias=True); p.setAlphaf(clamp(alpha))
    c.drawImageRect(img, sk.Rect.MakeXYWH(x + (w - dw) / 2, y + (h - dh) / 2, dw, dh),
                    sk.SamplingOptions(sk.FilterMode.kLinear, sk.MipmapMode.kLinear), p)
    c.restore()
    bp = paint(COBALT, 0.35 * alpha); bp.setStyle(sk.Paint.kStroke_Style); bp.setStrokeWidth(3)
    c.drawRRect(clip, bp)

def _image_layout(ctx, s, t, dur, img, kenburns):
    if img is None:
        raise RuntimeError("卡片嵌入/Ken Burns 需要 asset_url")
    if ctx.portrait:
        iw, ih = ctx.W - ctx.margin * 2, ctx.H * 0.42
        ix, iy = ctx.margin, ctx.H * 0.14
        zoom = 1.0 + 0.15 * seg(t, 0, dur) if kenburns else 1.0
        _img_card(ctx, ctx._c, img, ix, iy, iw, ih, zoom=zoom, alpha=seg(t, 0.2, 0.9))
        lines, size, y0, lh = ctx.title_block(s, max_lines=2, max_w=ctx.W * 0.84)
        stagger(ctx, ctx._c, lines, size, ctx.H * 0.66, lh, ctx.st["fg"], ctx.page_t)
        ctx.sub(ctx._c, s, ctx.H * 0.66 + lh * len(lines) + 30, alpha=seg(t, 1.2, 1.9))
    else:
        iw = _clamp(s["params"],"image_width",700,100,1600); ih = iw * 0.72
        if s["params"].get("image_height"): ih = _clamp(s["params"],"image_height",ih,50,1000)
        ix, iy = ctx.W - ctx.margin - iw, (ctx.H - ih) / 2 - 40
        p = clamp((t - 0.4) / 0.7)
        zoom = (_clamp(s["params"],"from_zoom",1.0,0.2,4) +
                (_clamp(s["params"],"to_zoom",1.15,0.2,4) - _clamp(s["params"],"from_zoom",1.0,0.2,4))
                * seg(t, 0, dur)) if kenburns else 1.0
        _img_card(ctx, ctx._c, img, ix, iy + (1 - back(p)) * 200, iw, ih, zoom=zoom, alpha=p)
        lines, size, y0, lh = ctx.title_block(s, max_lines=2, max_w=ix - ctx.margin - 60)
        stagger(ctx, ctx._c, lines, size, y0, lh, ctx.st["fg"], ctx.page_t)
        ctx.sub(ctx._c, s, y0 + lh * len(lines) + 40, alpha=seg(t, 1.2, 1.9))

def m_img_card(ctx, c, s, t, dur, img):
    ctx._c = c; _image_layout(ctx, s, t, dur, img, kenburns=False)
def m_kenburns(ctx, c, s, t, dur, img):
    ctx._c = c; _image_layout(ctx, s, t, dur, img, kenburns=True)

def m_bg_image(ctx, c, s, t, dur, img):
    """全屏铺底：图片铺满整幕作底图，压暗后标题压在上面，缓慢推近。"""
    if img is None:
        raise RuntimeError("全屏铺底 需要 asset_url")
    iw, ih = img.width(), img.height()
    zoom = 1.0 + 0.05 * seg(t, 0, dur)
    sc = max(ctx.W / iw, ctx.H / ih) * zoom
    dw, dh = iw * sc, ih * sc
    c.drawImageRect(img, sk.Rect.MakeXYWH((ctx.W-dw)/2, (ctx.H-dh)/2, dw, dh),
                    sk.SamplingOptions(sk.FilterMode.kLinear, sk.MipmapMode.kLinear))
    dim = _clamp(s["params"], "dim", 0.45, 0, 0.85)
    c.drawRect(sk.Rect.MakeXYWH(0, 0, ctx.W, ctx.H), paint(C(8,8,14), dim))
    lines, size, y0, lh = ctx.title_block(s, max_w=ctx.W * 0.84)
    stagger(ctx, c, lines, size, y0, lh, PAPER, ctx.page_t)
    prm = s["params"]
    sub = s.get("sub_text") or prm.get("sub_text")
    if sub:
        ssize = 52 if not ctx.portrait else 46
        sub_lines = ctx.paginate(ctx.wrap_lines(sub, ssize, font=FONT_R), 2)
        for i, ln in enumerate(sub_lines):
            text(c, ln, ctx.margin,
                 y0 + lh * len(lines) + 40 + i * ssize * 1.28, ssize, AQUA,
                 font=FONT_R, alpha=seg(ctx.page_t, 1.2, 1.9))

def m_highlight(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    hl_word = str(s["params"].get("highlight", "") or "")
    stagger(ctx, c, lines, size, y0, lh, ctx.st["fg"], ctx.page_t)
    if hl_word:
        for li, ln in enumerate(lines):
            idx = ln.find(hl_word)
            if idx >= 0:
                hx = ctx.margin + tw(ln[:idx], size)
                hp = seg(ctx.page_t, 1.0, 1.8)
                hl = sk.Paint(AntiAlias=True, Color=GOLD); hl.setAlphaf(0.45)
                c.drawRect(sk.Rect.MakeXYWH(hx, y0 + li * lh - size * 0.82,
                                            tw(hl_word, size) * hp, size * 1.05), hl)
                text(c, hl_word, hx, y0 + li * lh, size, ctx.st["fg"])
    ctx.sub(c, s, y0 + lh * len(lines) + 60, alpha=seg(t, 1.6, 2.3))

def m_burst(ctx, c, s, t, dur, img):
    rng = np.random.default_rng(_seed(s["params"],3))
    bp = clamp((t - 0.55) / 1.8); n = int(_clamp(s["params"],"count",130,0,500))
    for i in range(n):
        a, sp = rng.uniform(0, 2 * math.pi), rng.uniform(180, 700)
        x = ctx.W / 2 + math.cos(a) * sp * ease(bp)
        y = ctx.H * 0.44 + math.sin(a) * sp * ease(bp) * 0.6 + 150 * bp * bp
        c.drawCircle(x, y, rng.uniform(2, 6),
                     paint([AQUA, GOLD, CORAL, PAPER][i % 4], 1 - bp * 0.7))
    m_stamp(ctx, c, s, t, dur, img)

def m_cover(ctx, c, s, t, dur, img):
    lines, size, y0, lh = ctx.title_block(s)
    a = seg(ctx.page_t, 0, 0.8)
    ctx.draw_lines(c, lines, size, y0, lh, ctx.st["fg"], alpha=a, align="center")
    w = 420 * seg(ctx.page_t, 0.5, 1.3)
    c.drawRect(sk.Rect.MakeXYWH((ctx.W - w) / 2, y0 + lh * (len(lines) - 1) + 56, w, 12),
               paint(ctx.st["accent2"], a))
    ctx.sub(c, s, y0 + lh * len(lines) + 130, alpha=seg(t, 0.9, 1.6), align="center")

# ---------- v6.7 新增动效（源自 Cinetic 工具箱概念，参数化实现） ----------
def m_readalong(ctx, c, s, t, dur, img):
    """逐词跟读：整句先淡显，按本幕时长逐字点亮为强调色，当前字下有色块。"""
    lines, size, y0, lh = ctx.title_block(s)
    total = sum(len(ln) for ln in lines) or 1
    read = seg(ctx.page_t, 0.3, max(0.6, ctx.page_dur - 0.4)) * total
    idx = 0
    for li, ln in enumerate(lines):
        x = ctx.margin
        for ch in ln:
            on = idx < read
            if on and idx >= read - 1:  # 当前字色块
                c.drawRoundRect(sk.Rect.MakeXYWH(x - 4, y0 + li * lh - size * 0.86,
                                                 tw(ch, size) + 8, size * 1.12), 12, 12,
                                paint(ctx.st["accent2"], 0.35))
            text(c, ch, x, y0 + li * lh, size,
                 ctx.st["accent"] if on else ctx.st["fg"], alpha=1.0 if on else 0.28)
            x += tw(ch, size); idx += 1
    ctx.sub(c, s, y0 + lh * len(lines) + 40, alpha=seg(t, 0.6, 1.3))

def m_rollwords(ctx, c, s, t, dur, img):
    """滚动换词：screen_text 写成「前缀{}后缀」，params.words 逗号分隔轮换词，上下滚动替换。"""
    raw = str(s.get("screen_text", "") or "")
    words = [w.strip() for w in str(s["params"].get("words", "") or "").replace("，", ",").split(",") if w.strip()]
    if not words:
        words = ["一", "二", "三"]
    if "{}" not in raw:
        raw = raw + "{}"
    pre, post = raw.split("{}", 1)
    interval = _clamp(s["params"], "interval", 1.2, 0.4, 5)
    size = ctx.fit_size([pre + max(words, key=len) + post],
                        _clamp(s["params"], "size", 150, 28, 340))
    slot_w = max(tw(w, size) for w in words)
    total_w = tw(pre, size) + slot_w + tw(post, size)
    x0 = (ctx.W - total_w) / 2; y = ctx.H * 0.46 + size * 0.36
    a = seg(t, 0, 0.5)
    text(c, pre, x0, y, size, ctx.st["fg"], alpha=a)
    text(c, post, x0 + tw(pre, size) + slot_w, y, size, ctx.st["fg"], alpha=a)
    k = int(t // interval); frac = (t % interval) / interval
    roll = seg(frac, 0.72, 1.0) if k > 0 or frac > 0.72 else 0.0
    cur, nxt = words[k % len(words)], words[(k + 1) % len(words)]
    sx = x0 + tw(pre, size)
    c.save()
    c.clipRect(sk.Rect.MakeXYWH(sx - 6, y - size * 0.95, slot_w + 12, size * 1.3))
    for w, off in ((cur, -roll * size * 1.25), (nxt, (1 - roll) * size * 1.25)):
        if off < size * 1.25:
            text(c, w, sx + (slot_w - tw(w, size)) / 2, y + off, size,
                 ctx.st["accent"], alpha=a)
    c.restore()
    c.drawRect(sk.Rect.MakeXYWH(sx, y + size * 0.22, slot_w, 8),
               paint(ctx.st["accent2"], 0.8 * a))
    ctx.sub(c, s, y + size * 0.9, alpha=seg(t, 0.8, 1.5), align="center")

def m_contour(ctx, c, s, t, dur, img):
    """轮廓描边：线条沿形状轮廓生长。params.shape: 圆/方/三角/箭头/走势。"""
    shape = str(s["params"].get("shape", "走势") or "走势")
    cx, cy = ctx.W / 2, ctx.H * 0.40
    R = _clamp(s["params"], "radius", 240, 60, 520)
    if shape == "圆":
        pts = [(cx + R * math.cos(a), cy + R * 0.72 * math.sin(a))
               for a in [i / 60 * 2 * math.pi - math.pi / 2 for i in range(61)]]
    elif shape == "方":
        pts = [(cx - R, cy - R * .7), (cx + R, cy - R * .7), (cx + R, cy + R * .7),
               (cx - R, cy + R * .7), (cx - R, cy - R * .7)]
    elif shape == "三角":
        pts = [(cx, cy - R * .8), (cx + R, cy + R * .65), (cx - R, cy + R * .65), (cx, cy - R * .8)]
    elif shape == "箭头":
        pts = [(cx - R * 1.3, cy + R * .5), (cx + R * .55, cy - R * .45),
               (cx + R * .2, cy - R * .5), (cx + R * 1.25, cy - R * .85),
               (cx + R * .95, cy + R * .25), (cx + R * .62, cy - R * .05)]
    else:  # 走势
        pts = [(cx - R * 1.4 + i * R * 0.4, cy + [90, 40, 70, -10, 20, -40, -90, -140][i] * R / 240)
               for i in range(8)]
    segs = [math.hypot(pts[i+1][0]-pts[i][0], pts[i+1][1]-pts[i][1]) for i in range(len(pts)-1)]
    total = sum(segs) or 1
    budget = seg(t, 0.2, max(0.8, dur - 0.8)) * total
    p = paint(ctx.st["accent"], 1.0); p.setStyle(sk.Paint.kStroke_Style)
    p.setStrokeWidth(_clamp(s["params"], "width", 10, 2, 40))
    p.setStrokeCap(sk.Paint.kRound_Cap); p.setStrokeJoin(sk.Paint.kRound_Join)
    path = sk.Path(); path.moveTo(*pts[0]); done = 0.0; tip = pts[0]
    for i, ln in enumerate(segs):
        if done + ln <= budget:
            path.lineTo(*pts[i+1]); tip = pts[i+1]; done += ln
        else:
            f = (budget - done) / ln if ln else 0
            tip = (pts[i][0] + (pts[i+1][0]-pts[i][0]) * f,
                   pts[i][1] + (pts[i+1][1]-pts[i][1]) * f)
            path.lineTo(*tip); break
    c.drawPath(path, p)
    if budget < total:
        c.drawCircle(tip[0], tip[1], 14, paint(ctx.st["accent2"], 0.9))
    lines, size, y0, lh = ctx.title_block(s, max_lines=2)
    ctx.draw_lines(c, lines, size, cy + R * 0.95 + size * 0.8, lh,
                   ctx.st["fg"], alpha=seg(t, 0.8, 1.5), align="center")
    ctx.sub(c, s, cy + R * 0.95 + size * 0.8 + lh * len(lines) + 30,
            alpha=seg(t, 1.2, 1.9), align="center")

def m_rack(ctx, c, s, t, dur, img):
    """焦点转移：画面先虚化位移、再拉回清晰（有素材图时作用于图+标题）。"""
    peak = math.sin(clamp(t / max(0.8, min(dur, 2.2))) * math.pi)
    sigma = _clamp(s["params"], "blur", 14, 0, 40) * peak
    shift = _clamp(s["params"], "shift", 26, 0, 120) * peak
    layer = sk.Paint()
    if sigma > 0.3:
        layer.setImageFilter(sk.ImageFilters.Blur(sigma, sigma, sk.TileMode.kClamp))
    c.save(); c.translate(0, shift)
    c.saveLayer(None, layer)
    if img is not None:
        iw, ih = img.width(), img.height()
        sc = max(ctx.W / iw, ctx.H / ih)
        c.drawImageRect(img, sk.Rect.MakeXYWH((ctx.W-iw*sc)/2, (ctx.H-ih*sc)/2, iw*sc, ih*sc),
                        sk.SamplingOptions(sk.FilterMode.kLinear, sk.MipmapMode.kLinear))
        c.drawRect(sk.Rect.MakeXYWH(0, 0, ctx.W, ctx.H), paint(C(8, 8, 14), 0.45))
        lines, size, y0, lh = ctx.title_block(s)
        ctx.draw_lines(c, lines, size, y0, lh, PAPER, align="left")
    else:
        lines, size, y0, lh = ctx.title_block(s)
        ctx.draw_lines(c, lines, size, y0, lh, ctx.st["fg"], align="left")
        ctx.sub(c, s, y0 + lh * len(lines) + 40)
    c.restore(); c.restore()

def m_glow(ctx, c, s, t, dur, img):
    """接触光晕：标题砸入落点发光扩散，配一圈扩散环。"""
    cx, cy = ctx.W / 2, ctx.H * 0.46
    gp = clamp((t - 0.45) / 1.6)
    radius = _clamp(s["params"], "radius", 460, 100, 1000)
    for i in range(5, 0, -1):
        r = radius * ease(gp) * i / 5
        c.drawCircle(cx, cy, r, paint(ctx.st["accent2"], 0.10 * (1 - gp) + 0.02))
    ring = paint(ctx.st["accent2"], 0.75 * (1 - gp))
    ring.setStyle(sk.Paint.kStroke_Style); ring.setStrokeWidth(6)
    c.drawCircle(cx, cy, radius * 1.15 * ease(gp), ring)
    m_stamp(ctx, c, s, t, dur, img)

_board_img = None
def _default_board_img():
    global _board_img
    if _board_img is None:
        path = ASSETS / "lightboard-teacher.jpg"
        _board_img = sk.Image.open(str(path)) if path.exists() else False
    return _board_img or None

def _glow_text(c, value, x, y, size, color, glow, alpha=1.0):
    if not value:
        return
    if glow > 0:
        for sigma, a in ((glow, 0.55), (glow * 0.45, 0.75)):
            p = paint(color, alpha * a)
            p.setImageFilter(sk.ImageFilters.Blur(sigma, sigma, sk.TileMode.kClamp))
            c.drawTextBlob(sk.TextBlob(value, sk.Font(tf(FONT), size)), x, y, p)
    text(c, value, x, y, size, color, alpha=alpha)

def m_lightboard(ctx, c, s, t, dur, img):
    """板书模板：人物层在后，荧光板书逐字写出；screen_text 第一行标题、其余逐行要点。

    人物图可选：选了素材用素材，没选使用内置老师图。板书按本幕旁白进度逐字揭示，
    长行固定字号换行，超过一页后切页；人物缓慢推近并带轻微呼吸位移。
    """
    prm = s["params"]
    person = img if img is not None else _default_board_img()
    side = str(prm.get("person_side", "右") or "右").strip().lower()
    person_right = side not in ("左", "left", "l")
    c.clear(C(0, 0, 0))
    if person is not None:
        iw, ih = person.width(), person.height()
        zoom_end = _clamp(prm, "person_zoom", 1.06, 1.0, 1.35)
        zoom = 1.0 + (zoom_end - 1.0) * clamp(t / max(dur, 0.01))
        if ctx.portrait and iw > ih:
            # 竖版不把横版人物图裁成半张脸：整图压到下半部，板书占上半部。
            dw = ctx.W * 1.50 * zoom
            dh = dw * ih / iw
            dx = ctx.W - dw if person_right else 0
            dy = ctx.H - dh + 4 * math.sin(t * 1.4)
        elif not ctx.portrait and ih > iw:
            dh = ctx.H * zoom
            dw = dh * iw / ih
            dx = ctx.W - dw if person_right else 0
            dy = ctx.H - dh + 4 * math.sin(t * 1.4)
        else:
            sc = max(ctx.W / iw, ctx.H / ih) * zoom
            dw, dh = iw * sc, ih * sc
            focus = 0.72 if person_right else 0.28
            dx = ctx.W * focus - dw * focus
            dx = max(ctx.W - dw, min(0, dx))
            dy = (ctx.H - dh) / 2 + 4 * math.sin(t * 1.4)
            dy = max(ctx.H - dh, min(0, dy))
        c.drawImageRect(person, sk.Rect.MakeXYWH(dx, dy, dw, dh),
                        sk.SamplingOptions(sk.FilterMode.kLinear, sk.MipmapMode.kLinear))
    dim = _clamp(prm, "dim", 0.18, 0, 0.8)
    if dim:
        c.drawRect(sk.Rect.MakeXYWH(0, 0, ctx.W, ctx.H), paint(C(0, 0, 0), dim))
    # 板书侧加一层横向暗渐变，保证自定义人物图较亮时字仍可读。
    board_w = ctx.W * (0.82 if ctx.portrait else 0.62)
    grad_x0 = 0 if person_right else ctx.W - board_w
    grad = sk.Paint(AntiAlias=True)
    dark = sk.ColorSetARGB(107, 0, 0, 0)
    clear = sk.ColorSetARGB(0, 0, 0, 0)
    grad.setShader(sk.GradientShader.MakeLinear(
        [(grad_x0, 0), (grad_x0 + board_w, 0)],
        [dark, clear] if person_right else [clear, dark],
        [0.0, 1.0],
        sk.TileMode.kClamp))
    c.drawRect(sk.Rect.MakeXYWH(grad_x0, 0, board_w, ctx.H), grad)

    raw = str(s.get("screen_text", "") or "").replace("|", "\n")
    logical = [ln.strip() for ln in raw.splitlines() if ln.strip()] or ["板书"]
    title_size = _clamp(prm, "title_size", 84 if not ctx.portrait else 72, 36, 160)
    body_size = _clamp(prm, "body_size", 56 if not ctx.portrait else 52, 30, 120)
    glow = _clamp(prm, "glow", 12, 0, 30)
    pen = _clamp(prm, "pen_size", 7, 2, 20)
    line_gap = _clamp(prm, "line_gap", 170 if not ctx.portrait else 150, 80, 280)
    x = 110 if person_right else ctx.W - board_w + 70
    if ctx.portrait:
        x = 72 if person_right else ctx.W - board_w + 48
    text_w = board_w - (x - grad_x0) - 50

    title_lines = ctx.wrap_lines(logical[0], title_size, text_w)
    body_lines = []
    for ln in logical[1:]:
        body_lines.extend(ctx.wrap_lines(ln, body_size, text_w))
    max_body = 4 if ctx.portrait else 3
    # 标题每页保留；正文分页。页切换按字数分配，页内再逐字写。
    pages = [body_lines[i:i + max_body] for i in range(0, len(body_lines), max_body)] or [[]]
    active = max(0.5, dur - ctx.start_offset - (0.55 if ctx.start_offset else 0.0))
    weights = [max(1, sum(len(ln) for ln in (title_lines if i == 0 else []) + page))
               for i, page in enumerate(pages)]
    starts, acc = [], ctx.start_offset
    for w in weights:
        starts.append(acc)
        acc += active * w / sum(weights)
    page_idx = 0
    for i, start in enumerate(starts):
        if t >= start:
            page_idx = i
    page_t = max(0.0, t - starts[page_idx])
    page_dur = max(0.1, active * weights[page_idx] / sum(weights))
    ctx.page_t, ctx.page_dur = page_t, page_dur

    palette = [C(255, 255, 255), C(120, 240, 255), C(255, 240, 140),
               C(170, 255, 190), C(255, 170, 220)]
    color_names = {"白": palette[0], "青": palette[1], "黄": palette[2],
                   "绿": palette[3], "粉": palette[4], "蓝": C(130, 190, 255),
                   "橙": C(255, 190, 110)}
    requested = [v.strip() for v in str(prm.get("colors", "") or "").replace("，", ",").split(",")]
    custom = [color_names[v] for v in requested if v in color_names]
    if custom:
        palette = [palette[0]] + custom

    rows = [(ln, title_size, palette[0], True) for ln in title_lines]
    rows += [(ln, body_size, palette[1 + (page_idx * max_body + i) % (len(palette) - 1)], False)
             for i, ln in enumerate(pages[page_idx])]
    total_chars = sum(len(ln) for ln, _, _, is_title in rows
                      if page_idx == 0 or not is_title) or 1
    # 留出下划线扫过的时间；没有旁白时也按本幕时长写完。
    reveal = clamp(page_t / max(0.1, page_dur * 0.88)) * total_chars
    y = 150 if not ctx.portrait else 170
    seen = 0
    for row_idx, (ln, size, color, is_title) in enumerate(rows):
        if row_idx:
            y += line_gap if not rows[row_idx - 1][3] else line_gap * 1.08
            if len(title_lines) > 1 and row_idx < len(title_lines):
                y -= line_gap * 0.28
        if is_title and page_idx > 0:
            local = float(len(ln))  # 标题只在第一页写，后续页直接保留
        else:
            local = max(0.0, min(float(len(ln)), reveal - seen))
            seen += len(ln)
        if local <= 0:
            continue
        whole = int(math.floor(local))
        frac = local - whole
        visible = ln[:whole]
        clip_w = tw(visible, size)
        if frac > 0 and whole < len(ln):
            clip_w += tw(ln[whole], size) * frac
            visible += ln[whole]
        c.save()
        c.clipRect(sk.Rect.MakeXYWH(x - glow * 2, y - size * 1.25,
                                    clip_w + glow * 4, size * 1.7))
        _glow_text(c, visible, x, y, size, color, glow)
        c.restore()
        if local < len(ln):
            px, py = x + clip_w, y - size * 0.38
            for r, a in ((pen * 3.2, 0.22), (pen * 1.9, 0.45), (pen, 1.0)):
                c.drawCircle(px, py, r, paint(C(255, 255, 220), a))
        else:
            # 写完后下划线扫过；最后一行也保留短暂扫线，不抢字幕区。
            line_done_at = page_dur * 0.88 * seen / total_chars
            up = clamp((page_t - line_done_at) / 0.6)
            if up > 0:
                uy = y + size * 0.32
                c.drawRect(sk.Rect.MakeXYWH(x, uy, tw(ln, size) * up, 5),
                           paint(C(255, 255, 255), 0.78))
    sub = s.get("sub_text") or prm.get("sub_text")
    if sub and page_idx == len(pages) - 1 and page_t > page_dur * 0.72:
        ssize = 42 if not ctx.portrait else 40
        lines = ctx.paginate(ctx.wrap_lines(sub, ssize, text_w, font=FONT_R), 2)
        sy = ctx.H - (190 if not ctx.portrait else 330)
        for i, ln in enumerate(lines):
            _glow_text(c, ln, x, sy + i * ssize * 1.3, ssize,
                       C(220, 245, 255), glow * 0.6,
                       alpha=seg(page_t, page_dur * 0.72, page_dur * 0.86))


MOTIONS = {
    "逐字弹跳": m_stagger, "整行滑入": m_slide, "淡入": m_fade, "盖章砸入": m_stamp,
    "数字滚动": m_count, "均衡器柱": m_bars, "粒子场": m_particles,
    "旋转虚线环": m_ring, "形状变形": m_morph, "跑马灯": m_marquee,
    "卡片弹入": m_cards, "下划线生长": m_underline, "斜切色块": m_diagonal,
    "点阵": m_dots, "卡片嵌入": m_img_card, "Ken Burns": m_kenburns, "全屏铺底": m_bg_image,
    "荧光笔划线": m_highlight, "粒子爆开": m_burst, "定格封面": m_cover,
    "逐词跟读": m_readalong, "滚动换词": m_rollwords, "轮廓描边": m_contour,
    "焦点转移": m_rack, "接触光晕": m_glow, "板书模板": m_lightboard,
}

# ---------- 素材 / 旁白 ----------
UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR",
    Path(os.environ.get("WORK_ROOT", Path(__file__).parent / "work")) / "uploads"))
def resolve_upload(url):
    """upload:<id>.<ext> -> 本地文件路径（id 只允许字母数字，防路径穿越）。"""
    import re as _re
    name = str(url)[len("upload:"):]
    if not _re.fullmatch(r"[A-Za-z0-9_-]+\.(png|jpg|jpeg|webp|gif)", name):
        raise RuntimeError(f"上传素材标识不合法: {url}")
    p = UPLOAD_DIR / name
    if not p.exists():
        raise RuntimeError(f"上传素材不存在（可能已清理）: {name}")
    return p

def fetch_asset(url, dest, scene_idx):
    if str(url).startswith("upload:"):
        src = resolve_upload(url)
        dest.write_bytes(src.read_bytes())
        img = sk.Image.open(str(dest))
        if img is None:
            raise RuntimeError(f"第{scene_idx+1}幕上传素材无法解码为图片: {url}")
        return img, (img.width(), img.height())
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "video-v6/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(30 * 1024 * 1024 + 1)
    except Exception as e:
        raise RuntimeError(f"第{scene_idx+1}幕素材下载失败 {url}: {e}")
    if len(data) > 30 * 1024 * 1024:
        raise RuntimeError(f"第{scene_idx+1}幕素材超过 30MB: {url}")
    dest.write_bytes(data)
    img = sk.Image.open(str(dest))
    if img is None:
        raise RuntimeError(f"第{scene_idx+1}幕素材无法解码为图片: {url}")
    return img, (img.width(), img.height())

def fish_tts(text_, voice_id, out):
    key = os.environ.get("FISH_API_KEY", "")
    body = json.dumps({"text": text_, "format": "mp3", "reference_id": voice_id}).encode()
    req = urllib.request.Request(
        "https://api.fish.audio/v1/tts", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "model": os.environ.get("FISH_MODEL", "s2.1-pro-free")})
    with urllib.request.urlopen(req, timeout=120) as resp:
        out.write_bytes(resp.read())

def probe_dur(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return float(r.stdout.strip() or 0)

# ---------- 主渲染 ----------
def validate(sb):
    if not isinstance(sb, dict):
        raise ValueError("storyboard 不是对象")
    scenes = sb.get("scenes") or []
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("storyboard.scenes 为空")
    for i, s in enumerate(scenes):
        if not isinstance(s, dict):
            raise ValueError(f"第{i+1}幕不是对象")
        if not isinstance(s.get("params"), dict):  # LLM 可能给字符串/列表，归一成空对象
            s["params"] = {}
        for field in ("screen_text", "narration", "sub_text"):
            if s.get(field) is not None and not isinstance(s[field], str):
                s[field] = str(s[field])
        if s.get("asset_url") is not None and not isinstance(s["asset_url"], str):
            s.pop("asset_url", None)
        motion = str(s.get("motion") or "逐字弹跳")
        s["motion"] = motion
        if motion not in MOTIONS:
            raise ValueError(f"第{i+1}幕未知动效「{motion}」。可用词表: {'、'.join(MOTIONS)}")
        tr = str(s.get("transition") or sb.get("transition") or "硬切")
        s["transition"] = tr
        if tr not in TRANSITIONS:
            raise ValueError(f"第{i+1}幕未知转场「{tr}」。可用: {'、'.join(TRANSITIONS)}")
        style = str(s.get("style") or sb.get("style") or "纸面")
        s["style"] = style
        if style not in STYLES:
            raise ValueError(f"第{i+1}幕未知 style。可用: {'、'.join(STYLES)}")
    return scenes

def render_skia(job, workdir, on_scene):
    sb = job["storyboard"]
    scenes = validate(sb)
    portrait = sb.get("orientation", "横版") in ("竖版", "portrait", "vertical")
    W, H = (1080, 1920) if portrait else (1920, 1080)
    fps = int(_clamp(sb, "fps", 30, 12, 60))
    notes = {"engine": "skia", "voice": sb.get("voice", "无"), "warnings": []}
    workdir = Path(workdir); workdir.mkdir(parents=True, exist_ok=True)

    # 素材
    imgs = []
    for i, s in enumerate(scenes):
        if s.get("asset_url"):
            img, (iw, ih) = fetch_asset(s["asset_url"], workdir / f"asset{i}.img", i)
            if max(iw, ih) < 960:
                notes["warnings"].append(f"第{i+1}幕素材长边 {max(iw,ih)}px 偏小，建议卡片嵌入")
            imgs.append(img)
        elif s.get("asset_path"):  # 本地测试用
            img = sk.Image.open(s["asset_path"])
            if img is None: raise RuntimeError(f"第{i+1}幕 asset_path 无法解码")
            imgs.append(img)
        else:
            imgs.append(None)

    # 旁白
    voice = sb.get("voice", "无")
    vo_files, vo_durs = [], []
    want_voice = voice in VOICES
    if want_voice and not os.environ.get("FISH_API_KEY") and not isinstance(sb.get("voice_files"), list):
        notes["warnings"].append("未配置 FISH_API_KEY，跳过旁白，只出画面+配乐")
        want_voice = False
    for i, s in enumerate(scenes):
        narration = (s.get("narration") or "").strip()
        vf = None
        if want_voice and narration:
            vf = workdir / f"vo{i}.mp3"
            if isinstance(sb.get("voice_files"), list) and i < len(sb["voice_files"]):  # 测试模拟
                src = Path(str(sb["voice_files"][i]))
                vf.write_bytes(src.read_bytes())
            else:
                fish_tts(narration, VOICES[voice], vf)
        vo_files.append(vf)
        vo_durs.append(probe_dur(vf) if vf else 0.0)

    durations = []
    for i, s in enumerate(scenes):
        d = _clamp(s, "duration", 0, 0, 60) if s.get("duration") else 0
        if vo_durs[i]:
            d = max(d, vo_durs[i] + 0.9)
        if not d:
            n = len(s.get("narration") or s.get("screen_text") or "")
            d = min(9.0, max(2.5, n / 4.5))
        durations.append(d)
    cover_img, cover_dur = None, 0.0
    if sb.get("cover_url"):
        cover_img, _ = fetch_asset(sb["cover_url"], workdir / "cover_src.img", -1)
        cover_dur = max(0.5, min(3.0, _num(sb, "cover_seconds", 1.5)))
        notes["cover"] = {"url": str(sb["cover_url"])[:120], "seconds": cover_dur}
    back_img, back_dur = None, 0.0
    if not sb.get("back_cover_url") and sb.get("default_back", True):
        cand = ASSETS / ("endcard-9x16.png" if portrait else "endcard-16x9.png")
        if cand.exists():
            back_img = sk.Image.open(str(cand))
            back_dur = max(0.5, min(3.0, _num(sb, "back_seconds", 1.5)))
            notes["back_cover"] = {"url": "default:" + cand.name, "seconds": back_dur}
    if sb.get("back_cover_url"):
        back_img, _ = fetch_asset(sb["back_cover_url"], workdir / "back_src.img", -2)
        back_dur = max(0.5, min(3.0, _num(sb, "back_seconds", 1.5)))
        notes["back_cover"] = {"url": str(sb["back_cover_url"])[:120], "seconds": back_dur}
    starts = (np.cumsum([0] + durations[:-1]) + cover_dur).tolist()
    total = cover_dur + sum(durations) + back_dur
    notes.update({"durations": [round(d, 2) for d in durations], "total_seconds": round(total, 2)})

    def plate(i, t):
        s = scenes[i]
        ctx = Ctx(W, H, s.get("style", sb.get("style", "纸面")))
        ctx.t, ctx.dur = t, durations[i]
        ctx.start_offset = 0.35 if vo_files[i] else 0.0
        surf = sk.Surface(W, H); c = surf.getCanvas()
        ctx.base(c)
        MOTIONS[s.get("motion", "逐字弹跳")](ctx, c, s, t, durations[i], imgs[i])
        if s.get("narration") and s["params"].get("subtitle", True):
            ctx.subtitle(c, s["narration"].strip(),
                         start_offset=0.35 if vo_files[i] else 0.0)
        img = surf.makeImageSnapshot()
        arr = np.frombuffer(img.tobytes(), dtype=np.uint8).reshape(H, W, 4)
        return arr[:, :, [2, 1, 0]].copy()  # Skia BGRA -> RGB

    def cover_plate(t, img=None, dur=None, show_title=True):
        surf = sk.Surface(W, H); c = surf.getCanvas()
        c.clear(BG)
        img = img if img is not None else cover_img
        dur = dur if dur is not None else cover_dur
        iw, ih = img.width(), img.height()
        zoom = 1.0 + 0.04 * clamp(t / max(dur, 0.01))
        scale = max(W / iw, H / ih) * zoom
        dw, dh = iw * scale, ih * scale
        c.drawImageRect(img, sk.Rect.MakeXYWH((W-dw)/2, (H-dh)/2, dw, dh),
                        sk.SamplingOptions(sk.FilterMode.kLinear))
        title = str(sb.get("title") or "").strip() if show_title else ""
        if title:
            size = 92 if not portrait else 76
            ctx = Ctx(W, H, "纸面"); ctx.t, ctx.dur = t, dur
            lines = ctx.paginate(ctx.wrap_lines(title, size, W * 0.84), 2)
            tw_ = max(tw(ln, size) for ln in lines)
            pad_x, pad_y = 44, 30
            box_h = size + pad_y * 2 + (len(lines) - 1) * size * 1.28
            bx, by = (W - tw_) / 2 - pad_x, H * 0.80 - (box_h - (size + pad_y * 2))
            c.drawRoundRect(sk.Rect.MakeXYWH(bx, by, tw_ + pad_x*2, box_h),
                28, 28, paint(C(10,10,16), 0.55 * seg(t, 0.15, 0.7)))
            for i, ln in enumerate(lines):
                text(c, ln, (W-tw(ln, size))/2,
                     by + pad_y + size*0.82 + i * size * 1.28, size, PAPER,
                     alpha=seg(t, 0.15, 0.7))
        img = surf.makeImageSnapshot()
        arr = np.frombuffer(img.tobytes(), dtype=np.uint8).reshape(H, W, 4)
        return arr[:, :, [2, 1, 0]].copy()

    picture = workdir / "picture.mp4"
    threads = os.environ.get("RENDER_THREADS", "2")
    ff = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-threads", threads, str(picture)],
        stdin=subprocess.PIPE)
    try:
        prev_last = None
        if cover_img is not None:
            for f in range(max(1, round(cover_dur * fps))):
                frame = cover_plate(f / fps)
                ff.stdin.write(frame.tobytes())
                prev_last = frame
        for i in range(len(scenes)):
            nframes = max(1, round(durations[i] * fps))
            tr = scenes[i].get("transition", sb.get("transition", "硬切"))
            tr_frames = round(0.6 * fps) if (i > 0 and tr != "硬切") else 0
            for f in range(nframes):
                t = f / fps
                frame = plate(i, min(t, durations[i] - 0.001))
                if f < tr_frames and prev_last is not None:
                    p = (f + 1) / (tr_frames + 1)
                    if tr == "条带":
                        frame = fx.bands(prev_last, frame, p,
                                         cuts=[H // 4, H // 2, 3 * H // 4])
                    elif tr == "分屏弯折":
                        frame = fx.split(prev_last, frame, p, axis="x")
                    elif tr == "粗像素切割":
                        frame = fx.coarse_cut(prev_last, frame, p, cell=48)
                ff.stdin.write(frame.tobytes())
                if f == nframes - 1:
                    prev_last = frame
            on_scene(i + 1, len(scenes))
        if back_img is not None:
            for f in range(max(1, round(back_dur * fps))):
                frame = cover_plate(f / fps, img=back_img, dur=back_dur, show_title=False)
                ff.stdin.write(frame.tobytes())
    finally:
        ff.stdin.close(); ff.wait()
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg 编码失败 rc={ff.returncode}")

    # 音频混音
    final = workdir / "final.mp4"
    bgm_name = sb.get("bgm", "carefree")
    bgm = ASSETS / BGM_FILES[bgm_name] if bgm_name in BGM_FILES else None
    if bgm_name not in ("无", None) and bgm_name not in BGM_FILES:
        raise ValueError(f"未知 bgm「{bgm_name}」。可用: {'、'.join(BGM_FILES)}、无")
    inputs, fc, labels = ["-i", str(picture)], [], []
    idx = 1
    for i, vf in enumerate(vo_files):
        if vf:
            inputs += ["-i", str(vf)]
            fc.append(f"[{idx}:a]adelay={int((starts[i]+0.35)*1000)}:all=1[a{idx}]")
            labels.append(f"[a{idx}]"); idx += 1
    if bgm and bgm.exists():
        inputs += ["-stream_loop", "-1", "-i", str(bgm)]
        fc.append(f"[{idx}:a]volume={_clamp(sb, 'bgm_volume', 0.10, 0, 1)},atrim=0:{total:.3f}[bg]")
        labels.append("[bg]"); idx += 1
        notes["bgm"] = f"{bgm_name} (Kevin MacLeod, CC BY 4.0)"
    if labels:
        fc.append("".join(labels) +
                  f"amix=inputs={len(labels)}:normalize=0,loudnorm=I=-15:TP=-1.5[aout]")
        cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(fc),
               "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac",
               "-b:a", "160k", "-t", f"{total:.3f}",
               "-metadata", f"comment={'; '.join(notes['warnings']) or 'skia engine'}",
               str(final)]
    else:
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(picture),
               "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
               "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
               "-t", f"{total:.3f}", str(final)]
    subprocess.run(cmd, check=True)

    cover = workdir / "cover.jpg"
    cover_ss = min(0.8, cover_dur / 2) if cover_img is not None else max(0, total - 0.3)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{cover_ss:.2f}",
                    "-i", str(final), "-frames:v", "1", "-q:v", "3", str(cover)], check=True)
    (workdir / "render_notes.json").write_text(
        json.dumps(notes, ensure_ascii=False, indent=2))
    return final, cover
