#!/usr/bin/env python3
"""文本 MD + 素材 link → 分镜 JSON。两条路径：
- LLM：配了 LLM_API_KEY 时调 OpenAI 兼容接口切分定呈现；
- 规则：无配置时按段落/句号切分，数字句用数字滚动、首幕逐字弹跳、结尾盖章砸入+粒子爆开。
生成结果只回前端编辑确认，不直接渲染（确认门在用户手里）。
"""
import json, math, os, re, urllib.request

from motions import MOTION_DEFS, TRANSITIONS

MOTION_NAMES = [m["name"] for m in MOTION_DEFS]
NUM_RE = re.compile(r"(\d[\d,]*\.?\d*)\s*(%|％|万|亿|元|家|个|倍|秒|分钟|小时|天|年)?")
CN_NUM = {"两千": 2000, "一千": 1000, "上百": 100, "几百": 100, "上万": 10000,
          "两万": 20000, "一万": 10000, "上千": 1000, "几千": 1000}
def find_number(sent):
    m = NUM_RE.search(sent)
    if m and float(m.group(1).replace(",", "")) >= 10:
        return float(m.group(1).replace(",", "")), m.group(2) or ""
    for word, val in CN_NUM.items():
        if word in sent:
            return float(val), ""
    return None
IMG_RE = re.compile(r"!\[[^\]]*\]\((https?://[^)\s]+)\)")

def extract_images(md):
    return IMG_RE.findall(md or "")

def clean_md(md):
    """去掉标题符号、表格、图片、链接语法，留下正文段落。"""
    lines = []
    for ln in (md or "").splitlines():
        s = ln.strip()
        if not s or s.startswith("|") or re.fullmatch(r"[-:|\s]+", s):
            continue
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^[-*>]\s*", "", s)
        s = IMG_RE.sub("", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = s.replace("**", "").replace("`", "").strip()
        if s:
            lines.append(s)
    return lines

def split_sentences(lines):
    out = []
    for ln in lines:
        for part in re.split(r"(?<=[。！？!?])", ln):
            part = part.strip()
            if len(part) >= 4:
                out.append(part)
    return out

def screen_text_of(sentence):
    """画面文案：取标点前短语，压到 14 字内。"""
    s = re.split(r"[，。；：、,.!?！？]", sentence)[0].strip()
    return s[:14] if len(s) > 14 else s

def _seconds(meta):
    """时长容错：前端/LLM 可能给 '60秒' 这类带单位的值，取其中数字，取不到用 60。"""
    v = meta.get("seconds") if isinstance(meta, dict) else None
    try:
        out = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        m = re.search(r"\d+(?:\.\d+)?", str(v or ""))
        out = float(m.group()) if m else 60.0
    if not math.isfinite(out) or out <= 0:
        out = 60.0
    return max(10.0, min(300.0, out))

def _asset_urls(assets):
    return [a["url"] for a in (assets or []) if isinstance(a, dict) and a.get("url")]

def rule_generate(meta, assets):
    lines = clean_md(meta.get("text", ""))
    sents = split_sentences(lines)
    if not sents:
        raise ValueError("正文为空或太短，切不出幕")
    # 目标时长决定幕数：每幕约 6 秒，夹在 4..12 幕；句子多则合并相邻短句
    target = _seconds(meta)
    want = max(4, min(12, round(target / 6)))
    if len(sents) > want:
        merged, per = [], len(sents) / want
        for i in range(want):
            merged.append("".join(sents[round(i * per):round((i + 1) * per)]))
        sents = [s for s in merged if s]
    asset_urls = _asset_urls(assets)
    board_mode = any(k in f"{meta.get('title','')} {meta.get('purpose','')} {meta.get('text','')}"
                     for k in ("板书模板", "Lightboard", "lightboard", "板书"))
    scenes = []
    for i, sent in enumerate(sents):
        first, last = i == 0, i == len(sents) - 1
        scene = {"narration": sent, "screen_text": screen_text_of(sent),
                 "params": {}, "transition": "硬切"}
        num = find_number(sent)
        if board_mode:
            scene["motion"] = "板书模板"; scene["style"] = "深底"
            heading = meta.get("title") or "板书"
            scene["screen_text"] = f"{heading}\n{screen_text_of(sent)}"
            scene["params"] = {"title_size": 84, "body_size": 56, "glow": 12,
                               "pen_size": 7, "person_side": "右"}
        elif first:
            scene["motion"] = "逐字弹跳"; scene["style"] = "深底"
            scene["screen_text"] = meta.get("title") or scene["screen_text"]
        elif last:
            scene["motion"] = "盖章砸入"; scene["style"] = "深底"
            scene["params"] = {"from_scale": 2.4}
            scene["sub_text"] = "粒子爆开收尾"  # 提示行，前端可改
        elif num:
            scene["motion"] = "数字滚动"
            scene["params"] = {"target": num[0], "suffix": num[1], "count_seconds": 2.0}
        elif asset_urls and i % 3 == 1:
            scene["motion"] = ["卡片嵌入", "Ken Burns", "全屏铺底"][i % 3]
            scene["asset_url"] = asset_urls[(i // 3) % len(asset_urls)]
        else:
            scene["motion"] = ["整行滑入", "下划线生长", "淡入", "斜切色块"][i % 4]
        scenes.append(scene)
    return scenes

NUMERIC_PARAMS = {"target","from","count_seconds","step","stagger","distance","from_scale","shake",
 "bars","amplitude","alpha","radius","speed","period","size","length","width","image_width",
 "image_height","from_zoom","to_zoom","font_size","duration","count","cols","rows","seed","y",
 "number_size","hot_index","title_size","body_size","glow","pen_size","line_gap",
 "person_zoom","dim"}
def sanitize_scenes(scenes):
    """LLM 输出清洗：数字参数转 float，转不了/inf/nan 的丢弃；数字滚动 target 无效则换整行滑入。
    非对象幕直接丢弃（留着只会在渲染时崩），params 非对象归一成空对象。"""
    scenes = [s for s in (scenes or []) if isinstance(s, dict)]
    if not scenes:
        raise ValueError("LLM 没有给出可用的分镜幕，请重生成")
    for s in scenes:
        p = s.get("params") if isinstance(s.get("params"), dict) else {}
        clean = {}
        for k, v in p.items():
            if k in NUMERIC_PARAMS:
                try:
                    num = float(str(v).replace(",", "").strip())
                except (TypeError, ValueError):
                    continue
                if math.isfinite(num):
                    clean[k] = num
            else:
                clean[k] = v
        if "stagger" in clean and "step" not in clean:
            clean["step"] = clean.pop("stagger")
        s["params"] = clean
        if s.get("motion") == "数字滚动" and not isinstance(clean.get("target"), (int, float)):
            s["motion"] = "整行滑入"
            s["params"] = {}
    return scenes

def llm_generate(meta, assets):
    key = os.environ["LLM_API_KEY"]
    base = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
    asset_urls = _asset_urls(assets)
    prompt = f"""把下面文本切分成视频分镜。要求：
- 切分点在论点转换、数字出现、结论落点处，不按字数平均切；一幕只讲一件事。
- 幕数约 {max(4, min(12, round(_seconds(meta) / 6)))} 幕。
- 每幕字段：narration（旁白一句，保留原文数字不编造）、screen_text（画面大字，14字内；板书模板例外，见下）、
  sub_text（可选副文案）、motion（只能从词表选）、params（数字参数对象）、
  asset_url（可选，只能用给定素材）、transition（进入本幕转场）、style（可选 纸面/深底/钴蓝）。
- 动效词表：{'、'.join(MOTION_NAMES)}。转场：{'、'.join(TRANSITIONS)}。
- 首幕逐字弹跳或粒子场，结尾盖章砸入或粒子爆开；有具体数字的幕优先数字滚动并填 params.target，target 必须是纯数字（如 2000），像 A8、A9、20-30 这种不是可滚动的数字，不要用数字滚动，改用整行滑入或淡入。params 里数值不要带单位；例外：滚动换词的 params.words 是逗号分隔的文字、screen_text 写成「前缀{{}}后缀」，轮廓描边的 params.shape 是 走势/箭头/圆/方/三角 之一。并列论点优先滚动换词，长句强调优先逐词跟读，趋势结论可用轮廓描边。讲解、授课、步骤拆解可用板书模板：screen_text 第一行是标题、其余每行一个要点（用换行分隔，每行18字内，最多标题加3个要点），人物图可选、不选使用默认老师，只有给定素材明确是人物图时才填 asset_url；params 可填 title_size/body_size/glow/pen_size/person_side（右或左）。
- 素材 link：{json.dumps(asset_urls, ensure_ascii=False)}
- 只输出 JSON：{{"scenes":[...]}}，不要解释。

标题：{meta.get('title','')}
正文：
{meta.get('text','')[:12000]}"""
    body = json.dumps({"model": model, "temperature": 0.4,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(base + "/chat/completions", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read())
    content = data["choices"][0]["message"]["content"]
    content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
    scenes = json.loads(content).get("scenes")
    if not isinstance(scenes, list):
        raise ValueError("LLM 输出里没有 scenes 列表，请重生成")
    scenes = [s for s in scenes if isinstance(s, dict)]
    for s in scenes:  # 词表外动效不静默降级：报错让前端标红改行
        if s.get("motion") not in MOTION_NAMES:
            raise ValueError(f"LLM 给出词表外动效「{s.get('motion')}」，请改行或重生成")
        s.setdefault("params", {}); s.setdefault("transition", "硬切")
    return sanitize_scenes(scenes)

def generate(meta):
    """meta: title/purpose/seconds/orientation/voice/style/text/assets[{url,use}]"""
    assets = [a for a in (meta.get("assets") or []) if isinstance(a, dict)]
    known = {a.get("url") for a in assets}
    for url in extract_images(meta.get("text", "")):  # 正文里嵌的 pic link 自动收进素材
        if url not in known:
            assets.append({"url": url, "use": "正文图片"})
    if os.environ.get("LLM_API_KEY"):
        scenes, path = llm_generate(meta, assets), "llm"
    else:
        scenes, path = rule_generate(meta, assets), "rule"
    storyboard = {
        "engine": "skia",
        "title": meta.get("title") or "未命名",
        "orientation": meta.get("orientation") or "横版",
        "style": meta.get("style") or "纸面",
        "voice": meta.get("voice") or "纪实男声",
        "bgm": meta.get("bgm") or "carefree",
        "fps": 30,
        "cover_url": meta.get("cover_url") or "",
        "cover_seconds": meta.get("cover_seconds") or 1.5,
        "back_cover_url": meta.get("back_cover_url") or "",
        "back_seconds": meta.get("back_seconds") or 1.5,
        "default_back": meta.get("default_back", True),
        "scenes": scenes,
    }
    return {"storyboard": storyboard, "assets": assets, "path": path,
            "note": "LLM 切分" if path == "llm" else "规则切分（未配 LLM_API_KEY）"}
