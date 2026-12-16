#!/usr/bin/env python3
"""文章转视频工具：文本/图片 + 风格 + 旁白 + BGM -> MP4 (HyperFrames)"""
import html, json, os, re, shutil, subprocess, threading, time, urllib.parse, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent
JOBS = ROOT / "jobs"; JOBS.mkdir(exist_ok=True)
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "")
FISH_API_KEY = os.environ.get("FISH_API_KEY", "")
LLM_BASE = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")
HYPERFRAMES = os.environ.get("HYPERFRAMES_CMD", "hyperframes@0.10.46")
CHROME = os.environ.get("CHROME") or next(
    (str(p) for p in Path.home().glob(
        "workspace/hyperframes-test/browsers/chrome-headless-shell/*/chrome-headless-shell-linux64/chrome-headless-shell")),
    shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome") or "")
FISH_CLI = Path(os.environ.get(
    "FISH_CLI",
    str(Path.home() / "workspace/custom-connectors/custom.legacy-fish-audio/bin/fish-audio.py")))
CAREFREE = ROOT / "assets" / "carefree.mp3"
VOICES = {
 "male": "638db318c9574fecbffc42b212ccdbc5",        # 纪实男声
 "mature": "c56da0374cec42ccb7603577f3e9db5c",      # 成熟男声
 "magnetic": "48cce9c01c9a481e90c397d802ed8375",    # 磁性男声
 "young": "54bb123f256947d08eb184541793926d",       # 青年男声
 "female": "fbe02f8306fc4d3d915e9871722a39d5",      # 嘉岚3.0
 "gentle": "26c259f0f07247c98899ae4cfa1774be",      # 温柔女声
 "news": "55ed5fcc586f4fd083ddef03c4019021",        # 新闻女声
 "sweet": "5a5f9f8cd244462493916d5652e7c913",       # 甜美女声
}
BGM = {"light": "carefree.mp3", "sneaky": "sneaky.mp3", "shuffle": "shuffle.mp3",
       "elevator": "elevator.mp3", "forecast": "forecast.mp3"}
STYLES = {
 "light": dict(bg="#f6f3ec", fg="#1c2733", sub="#4a5866", acc="#b5502f", kick="#2f6f6a", card="#ffffff", line="#ddd6c8"),
 "dark":  dict(bg="#0b1020", fg="#f2f4ff", sub="#b8c2e0", acc="#38bdf8", kick="#7dd3fc", card="#151c36", line="#26315c"),
 "black": dict(bg="#000000", fg="#ffffff", sub="#aaaaaa", acc="#f59e0b", kick="#fbbf24", card="#141414", line="#333333"),
 "warm":  dict(bg="#fdf6ec", fg="#3d2c1e", sub="#7a6350", acc="#d97706", kick="#b45309", card="#ffffff", line="#ead9c2"),
 "mint":  dict(bg="#eef7f2", fg="#17352a", sub="#4d6b5e", acc="#059669", kick="#047857", card="#ffffff", line="#cfe5d8"),
 "violet":dict(bg="#17122b", fg="#f3efff", sub="#c4b8e8", acc="#a78bfa", kick="#c4b5fd", card="#241b45", line="#3b2f6b"),
 "bluepro":dict(bg="#fdfae7", fg="#111111", sub="#6b6b6b", acc="#1e2bfa", kick="#1e2bfa", card="rgba(30,43,250,0.04)", line="rgba(30,43,250,0.2)"),
}
jobs = {}

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def fish_tts(text, voice_id, out):
    """Fish Audio TTS. On a server set FISH_API_KEY in the environment;
    in the Muse sandbox the connected-credential CLI is used instead.
    The key is read from the environment only and never logged."""
    if FISH_API_KEY:
        body = json.dumps({"text": text, "format": "mp3",
                           "reference_id": voice_id}).encode()
        req = urllib.request.Request(
            "https://api.fish.audio/v1/tts", data=body, method="POST",
            headers={"Authorization": f"Bearer {FISH_API_KEY}",
                     "Content-Type": "application/json",
                     "model": "s2.1-pro-free"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            Path(out).write_bytes(resp.read())
        return
    if FISH_CLI.exists():
        r = run(["python3", str(FISH_CLI), "tts", "--text", text,
                 "--voice", voice_id, "--out", str(out)])
        if r.returncode != 0 or not Path(out).exists():
            raise RuntimeError("Fish Audio TTS failed: " + (r.stderr or r.stdout)[-300:])
        return
    raise RuntimeError("旁白未配置：在服务器环境变量里设置 FISH_API_KEY，或选择无旁白")

def duration(p):
    r = run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",str(p)])
    return float(r.stdout.strip() or 0)

def parse_scenes(title, text):
    scenes = [("开场", title)]
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        if not block: continue
        lines = block.splitlines()
        if lines[0].startswith("##"):
            scenes.append((lines[0].lstrip("# ").strip(), " ".join(lines[1:]).strip()))
        else:
            scenes.append(("", " ".join(lines).strip()))
    return [(h,b) for h,b in scenes if b]

def ai_scenes(title, text):
    """Call an OpenAI-compatible LLM to polish text into video scenes.
    Key from environment only. Returns list of scene dicts."""
    if not LLM_KEY:
        raise RuntimeError("AI 润色未配置：在服务器 .env 里设置 LLM_API_KEY（可选 LLM_BASE_URL / LLM_MODEL）")
    prompt = (
        "把下面文章改写成短视频分镜。要求：提炼不扩写，保留原意和关键数字；"
        "每幕旁白 40-90 字，口语化、短句；画面文字比旁白更短。共 6-10 幕，含开场和结尾。"
        "layout 从 cover/statement/bullets/quote/number 里选：cover 只用于第一幕，"
        "bullets 时给 3-4 条短要点，number 时 title 放大数字，quote 时 body 放一句金句。"
        '只输出 JSON：{"scenes":[{"kicker":"小标题","title":"画面大标题","body":"画面正文","bullets":["要点"],"layout":"statement","narration":"旁白稿"}]}'
        f"\n标题：{title}\n正文：\n{text[:12000]}")
    body = json.dumps({"model": LLM_MODEL, "temperature": 0.4,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(LLM_BASE + "/chat/completions", data=body, method="POST",
        headers={"Authorization": f"Bearer {LLM_KEY}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read())
    scenes = json.loads(data["choices"][0]["message"]["content"])["scenes"]
    out = []
    for sc in scenes[:12]:
        out.append({"kicker": str(sc.get("kicker",""))[:30], "title": str(sc.get("title",""))[:60],
                    "body": str(sc.get("body",""))[:300],
                    "bullets": [str(x)[:40] for x in (sc.get("bullets") or [])][:4],
                    "layout": sc.get("layout") if sc.get("layout") in ("cover","statement","bullets","quote","number") else "statement",
                    "narration": str(sc.get("narration") or sc.get("body",""))[:400]})
    if not out: raise RuntimeError("AI 返回为空")
    return out

def build(job_id, cfg):
    job = jobs[job_id]; d = JOBS / job_id; d.mkdir(parents=True, exist_ok=True)
    try:
        if cfg.get("ai"):
            job["status"] = "AI 润色分镜"
            scenes = ai_scenes(cfg["title"], cfg["text"])
        else:
            scenes = [{"kicker": h if h != "开场" else "", "title": b if i == 0 else "",
                       "body": "" if i == 0 else b, "bullets": [],
                       "layout": "cover" if i == 0 else "statement",
                       "narration": b}
                      for i, (h, b) in enumerate(parse_scenes(cfg["title"], cfg["text"]))]
        if cfg.get("image"):
            scenes.insert(1, {"kicker":"__IMAGE__","title":"","body":"","bullets":[],"layout":"image","narration":""})
        job["status"] = "生成旁白" if cfg["voice"] != "none" else "排版"
        durs, audios = [], []
        for i,sc in enumerate(scenes):
            if cfg["voice"] != "none" and sc["layout"] != "image":
                raw, trim = d/f"s{i}.mp3", d/f"t{i}.mp3"
                txt = sc["narration"]
                fish_tts(txt, VOICES[cfg["voice"]], raw)
                run(["ffmpeg","-y","-v","error","-i",str(raw),"-af",
                     "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.05:stop_periods=-1:stop_threshold=-42dB:stop_silence=0.18,atempo=1.08",
                     str(trim)])
                durs.append(round(duration(trim),2)); audios.append(trim.name)
            else:
                durs.append(4.0 if sc["layout"]=="image" else max(4.0, min(9.0, len(sc["narration"])/14)))
                audios.append(None)
        gap = 0.35; starts=[]; t=0.0
        for du in durs:
            starts.append(round(t,2)); t += du + gap
        total = round(t - gap + 1.2, 2)
        st = STYLES[cfg["style"]]
        vert = cfg.get("orientation") == "vertical"
        W, Hh = (1080, 1920) if vert else (1920, 1080)
        # subtitle chunks: split narration by punctuation, time by char share
        subs = []
        if cfg.get("subtitles"):
            for sc, s0, du in zip(scenes, starts, durs):
                if sc["layout"] == "image" or not sc["narration"].strip():
                    continue
                # cover narration that just repeats the on-screen title needs no subtitle
                if sc["layout"] == "cover" and sc["narration"].strip() == sc["title"].strip():
                    continue
                parts = [x for x in re.split(r"(?<=[。！？；，、])", sc["narration"]) if x.strip()]
                merged = []
                for x in parts:
                    if merged and len(merged[-1]) < 14:
                        merged[-1] += x
                    else:
                        merged.append(x)
                total_chars = sum(len(x) for x in merged) or 1
                tcur = s0
                for x in merged:
                    seg = du * len(x) / total_chars
                    subs.append((round(tcur, 2), round(seg, 2), x.strip()))
                    tcur += seg
        secs, aud = [], []
        n = len(scenes)
        for i,(sc,s0,du,au) in enumerate(zip(scenes,starts,durs,audios)):
            e = html.escape
            kick = f'<div class="kicker">{e(sc["kicker"])}</div>' if sc["kicker"] else ""
            counter = f'<div class="counter">{i+1:02d} / {n:02d}</div>'
            prog = f'<div class="prog"><i style="width:{round((i+1)/n*100)}%"></i></div>'
            if sc["layout"] == "image":
                inner = f'<img src="poster.png" style="max-width:{W-160}px;max-height:{Hh-300}px;border-radius:14px">'
                cls = "scene center"
            elif sc["layout"] == "cover":
                inner = ('<div class="diag"></div><div class="dots"></div>'
                         f'<div class="coverbox"><div class="aline"></div>{kick}'
                         f'<h1>{e(sc["title"])}</h1>'
                         + (f'<p class="body">{e(sc["body"])}</p>' if sc["body"] else "") + '</div>')
                cls = "scene cover"
            elif sc["layout"] == "bullets":
                items = "".join(f'<div class="bitem"><span class="step">{j+1}</span>{e(x)}</div>'
                                for j, x in enumerate(sc["bullets"]))
                inner = f'<div class="head">{kick}</div><h2>{e(sc["title"])}</h2><div class="blist">{items}</div>'
                cls = "scene left"
            elif sc["layout"] == "quote":
                inner = ('<div class="rings"></div><div class="qmark">“</div>'
                         f'<p class="quote">{e(sc["body"] or sc["title"])}</p>' + kick)
                cls = "scene center"
            elif sc["layout"] == "number":
                inner = f'<div class="head">{kick}</div><div class="num">{e(sc["title"])}</div><p class="body">{e(sc["body"])}</p>'
                cls = "scene left"
            else:
                hl = f'<div class="highlight">{e(sc["body"])}</div>' if sc["title"] else f'<p class="body big">{e(sc["body"])}</p>'
                inner = f'<div class="head">{kick}</div>' + (f'<h2>{e(sc["title"])}</h2>' if sc["title"] else "") + hl
                cls = "scene left"
            secs.append(f'<section class="{cls} clip" id="s{i}" data-start="{s0}" data-duration="{round(du+gap,2)}" data-track-index="0">{inner}{counter}{prog}</section>')
            if au: aud.append(f'<audio data-start="{s0}" data-duration="{du}" data-track-index="1" src="{au}"></audio>')
        if cfg["bgm"] in BGM and (ROOT/"assets"/BGM[cfg["bgm"]]).exists():
            shutil.copy(ROOT/"assets"/BGM[cfg["bgm"]], d/"bgm.mp3")
            aud.append(f'<audio data-start="0" data-duration="{total}" data-track-index="2" data-volume="0.07" src="bgm.mp3"></audio>')
        elif cfg["bgm"] == "pad":
            run(["ffmpeg","-y","-v","error","-f","lavfi","-i",f"sine=frequency=110:duration={total}",
                 "-f","lavfi","-i",f"sine=frequency=220:duration={total}","-f","lavfi","-i",f"sine=frequency=329.63:duration={total}",
                 "-filter_complex","[0][1][2]amix=inputs=3:normalize=0,volume=0.14,lowpass=f=600",str(d/"bgm.mp3")])
            aud.append(f'<audio data-start="0" data-duration="{total}" data-track-index="2" data-volume="0.5" src="bgm.mp3"></audio>')
        sub_html = "".join(
            f'<div class="sub clip" data-start="{a}" data-duration="{b}" data-track-index="3"><span>{html.escape(x)}</span></div>'
            for a, b, x in subs)
        page = f"""<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width={W}, height={Hh}">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Space+Grotesk:wght@500;600;700&display=swap" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
<style>*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{W}px;height:{Hh}px;overflow:hidden;background:{st['bg']};color:{st['fg']};
font-family:"Inter","Noto Sans CJK SC","PingFang SC","Microsoft YaHei",sans-serif}}
#root{{position:relative;width:100%;height:100%}}
.scene{{position:absolute;inset:0;display:flex;flex-direction:column;justify-content:center;
padding:{'150px 84px 200px' if vert else '96px 150px 160px'};overflow:hidden}}
.scene.left{{align-items:flex-start;text-align:left}}
.scene.center{{align-items:center;text-align:center}}
.scene.cover{{align-items:flex-start;text-align:left;{'justify-content:flex-start;padding-top:240px' if vert else ''}}}
.diag{{position:absolute;background:{st['acc']};opacity:.07;
{'left:0;right:0;bottom:0;width:100%;height:36%;clip-path:polygon(0 34%,100% 0,100% 100%,0 100%)' if vert else 'top:0;right:0;width:38%;height:100%;clip-path:polygon(38% 0,100% 0,100% 100%,0 100%)'}}}
.dots{{position:absolute;top:{'4.5%' if vert else '11%'};right:9%;width:132px;height:132px;
background-image:radial-gradient({st['acc']} 5px,transparent 6px);background-size:44px 44px;opacity:.55}}
.coverbox{{position:relative;max-width:{'900px' if vert else '1280px'}}}
.aline{{width:72px;height:6px;border-radius:3px;background:{st['acc']};margin-bottom:44px}}
.head{{margin-bottom:30px}}
.kicker{{font-family:"Space Grotesk","Noto Sans CJK SC",sans-serif;font-size:30px;font-weight:600;
letter-spacing:.18em;color:{st['kick']};text-transform:uppercase}}
h1{{font-family:"Space Grotesk","Noto Sans CJK SC",sans-serif;font-size:{'88px' if vert else '104px'};
line-height:1.22;font-weight:700;letter-spacing:-.01em;margin-bottom:36px}}
h2{{font-family:"Space Grotesk","Noto Sans CJK SC",sans-serif;font-size:{'64px' if vert else '72px'};
line-height:1.3;font-weight:700;letter-spacing:-.01em;margin-bottom:44px;max-width:{'920px' if vert else '1400px'}}}
.body{{font-size:{'42px' if vert else '44px'};line-height:1.65;color:{st['sub']};max-width:{'900px' if vert else '1280px'}}}
.body.big{{font-size:{'52px' if vert else '56px'};color:{st['fg']};line-height:1.6;font-weight:500}}
.highlight{{background:{st['card']};border:1.5px solid {st['line']};border-left:6px solid {st['acc']};
border-radius:14px;padding:44px 52px;font-size:{'44px' if vert else '46px'};line-height:1.65;
color:{st['sub']};max-width:{'920px' if vert else '1320px'}}}
.quote{{position:relative;font-family:"Space Grotesk","Noto Sans CJK SC",sans-serif;
font-size:{'58px' if vert else '64px'};line-height:1.5;font-weight:600;max-width:{'880px' if vert else '1340px'}}}
.qmark{{font-family:"Space Grotesk",serif;font-size:190px;line-height:.45;color:{st['acc']};opacity:.16;margin-bottom:36px}}
.rings{{position:absolute;left:50%;top:50%;width:980px;height:980px;transform:translate(-50%,-50%);
border:2px solid {st['acc']};border-radius:50%;opacity:.1;
box-shadow:0 0 0 130px transparent, inset 0 0 0 2px {st['acc']}}}
.num{{font-family:"Space Grotesk","Noto Sans CJK SC",sans-serif;font-size:{'160px' if vert else '190px'};
font-weight:700;color:{st['acc']};line-height:1.05;margin-bottom:36px}}
.blist{{display:flex;flex-direction:column;gap:24px;width:100%}}
.bitem{{display:flex;align-items:center;gap:30px;background:{st['card']};
border:1.5px solid {st['line']};border-radius:14px;padding:34px 44px;
font-size:{'40px' if vert else '42px'};line-height:1.45;max-width:{'920px' if vert else '1380px'}}}
.step{{flex:none;width:58px;height:58px;border-radius:50%;background:{st['acc']};color:{st['bg']};
display:flex;align-items:center;justify-content:center;font-family:"Space Grotesk",sans-serif;
font-size:28px;font-weight:700}}
.counter{{position:absolute;right:{'64px' if vert else '90px'};bottom:44px;
font-family:"Space Grotesk",sans-serif;font-size:24px;letter-spacing:.08em;color:{st['sub']}}}
.prog{{position:absolute;left:0;right:0;bottom:0;height:6px;background:{st['line']}}}
.prog i{{display:block;height:100%;background:{st['acc']}}}
.sub{{position:absolute;left:0;right:0;bottom:{'130px' if vert else '72px'};display:flex;justify-content:center;pointer-events:none;z-index:5}}
.sub span{{background:rgba(10,12,18,.8);color:#fff;font-size:{'42px' if vert else '40px'};line-height:1.45;
padding:14px 36px;border-radius:100px;max-width:{'920px' if vert else '1500px'};text-align:center;font-weight:600}}
</style></head>
<body><div id="root" data-composition-id="main" data-start="0" data-duration="{total}" data-width="{W}" data-height="{Hh}">
{''.join(secs)}{''.join(aud)}{sub_html}</div>
<script>const tl=gsap.timeline({{paused:true}});const starts={starts};
starts.forEach((t,i)=>{{const s="#s"+i;
tl.fromTo(s,{{opacity:0}},{{opacity:1,duration:.6}},t);
tl.from(s+" > *",{{opacity:0,y:46,duration:.9,stagger:.16,ease:"power3.out"}},t+.1);
if(i<starts.length-1)tl.to(s,{{opacity:0,duration:.5}},starts[i+1]-.5);}});
window.__timelines=window.__timelines||{{}};window.__timelines["main"]=tl;tl.seek(0);</script>
</body></html>"""
        (d/"index.html").write_text(page)
        (d/"hyperframes.json").write_text("{}")
        job["status"] = "渲染中（约 1-3 分钟）"
        env = dict(os.environ, TMPDIR=str(d))
        if CHROME:
            env["PUPPETEER_EXECUTABLE_PATH"] = CHROME
        out = d/"video.mp4"
        r = run(["npx","-y",HYPERFRAMES,"render","-o",str(out)], cwd=d, env=env, timeout=900)
        if out.exists():
            job.update(status="完成", file=f"/jobs/{job_id}/video.mp4", seconds=total)
        else:
            job.update(status="失败", error=(r.stdout+r.stderr)[-800:])
    except Exception as e:
        job.update(status="失败", error=str(e))

PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>文章转视频</title>
<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 20px;background:#f6f3ec;color:#1c2733}
label{display:block;margin:18px 0 6px;font-weight:600}input,textarea,select{width:100%;padding:12px;font-size:16px;border:1px solid #ccc;border-radius:10px;box-sizing:border-box}
.row{display:flex;gap:16px}.row>div{flex:1}button{margin-top:26px;padding:16px 40px;font-size:18px;background:#b5502f;color:#fff;border:0;border-radius:12px;cursor:pointer}
#msg{margin-top:20px;font-size:17px}video{width:100%;margin-top:16px;border-radius:12px}</style></head><body>
<h1>文章转视频</h1>
<label>标题</label><input id="title" placeholder="一句话标题">
<label>正文（空行分段，每段一幕；## 开头是小标题）</label><textarea id="text" rows="12"></textarea>
<label>配图（可选，开场幕）</label><input id="image" type="file" accept="image/*">
<div class="row"><div><label>风格</label><select id="style"><option value="bluepro">钴蓝专业</option><option value="light">米白编辑</option><option value="dark">深蓝科技</option><option value="black">纯黑极简</option><option value="warm">暖橙</option><option value="mint">薄荷</option><option value="violet">紫夜</option></select></div>
<div><label>旁白</label><select id="voice"><option value="male">纪实男声</option><option value="mature">成熟男声</option><option value="magnetic">磁性男声</option><option value="young">青年男声</option><option value="female">嘉岚女声</option><option value="gentle">温柔女声</option><option value="news">新闻女声</option><option value="sweet">甜美女声</option><option value="none">无旁白</option></select></div>
<div><label>背景音乐</label><select id="bgm"><option value="light">轻松 Carefree</option><option value="sneaky">诙谐 Sneaky Snitch</option><option value="shuffle">爵士 Shuffle</option><option value="elevator">舒缓 Elevator</option><option value="forecast">轻快 Forecast</option><option value="pad">低音垫</option><option value="none">无</option></select></div></div>
<div class="row"><div><label>画幅</label><select id="orientation"><option value="horizontal">横版 16:9</option><option value="vertical">竖版 9:16</option></select></div>
<div><label>字幕</label><select id="subtitles"><option value="on">开启字幕</option><option value="off">关闭字幕</option></select></div></div>
<label style="font-weight:400"><input type="checkbox" id="ai" checked style="width:auto"> AI 润色分镜（提炼文案、自动分幕选版式）</label><button onclick="go()">生成视频</button><div id="msg"></div><div id="out"></div>
<script>
let token=localStorage.getItem('avt_token')||'';
async function api(url,opts={}){opts.headers={...(opts.headers||{}),'X-Access-Token':token};
let r=await fetch(url,opts);
if(r.status===401){token=prompt('访问口令')||'';localStorage.setItem('avt_token',token);
opts.headers['X-Access-Token']=token;r=await fetch(url,opts)}return r}
async function go(){const msg=document.getElementById('msg');msg.textContent='提交中…';
let image=null;const f=document.getElementById('image').files[0];
if(f){image=await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result.split(',')[1]);fr.readAsDataURL(f)})}
const cfg={orientation:orientation.value,subtitles:subtitles.value==='on',ai:document.getElementById('ai').checked,title:title.value,text:text.value,style:style.value,voice:voice.value,bgm:bgm.value,image};
const r=await api('/make',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(cfg)});
if(!r.ok){msg.textContent='提交失败：'+(await r.text());return}
const {id}=await r.json();
const timer=setInterval(async()=>{const s=await(await api('/status/'+id)).json();
msg.textContent=s.status+(s.seconds?' · '+s.seconds+' 秒':'');
if(s.status==='完成'){clearInterval(timer);const src=s.file+(token?'?token='+encodeURIComponent(token):'');
document.getElementById('out').innerHTML='<video controls src="'+src+'"></video><p><a href="'+src+'" download>下载 MP4</a></p>'}
if(s.status==='失败'){clearInterval(timer);msg.textContent='失败：'+(s.error||'')}} ,3000)}
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send_body(self, body, ctype="text/html; charset=utf-8", code=200):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def authorized(self):
        if not ACCESS_TOKEN: return True
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return (self.headers.get("X-Access-Token") == ACCESS_TOKEN
                or q.get("token", [""])[0] == ACCESS_TOKEN)
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/": return self.send_body(PAGE)
        if path == "/health":
            return self.send_body(json.dumps({
                "ok": True, "voice_configured": bool(FISH_API_KEY or FISH_CLI.exists()),
                "chrome": bool(CHROME), "auth": bool(ACCESS_TOKEN), "ai_configured": bool(LLM_KEY)}), "application/json")
        if not self.authorized():
            return self.send_body('{"error":"unauthorized"}', "application/json", 401)
        if path.startswith("/status/"):
            return self.send_body(json.dumps(jobs.get(path[8:], {"status":"未知"})), "application/json")
        if path.startswith("/jobs/") and path.endswith(".mp4"):
            p = (ROOT / path.lstrip("/")).resolve()
            if p.is_relative_to(JOBS.resolve()) and p.exists():
                return self.send_body(p.read_bytes(), "video/mp4")
        self.send_body("not found", code=404)
    def do_POST(self):
        if self.path != "/make": return self.send_body("{}", "application/json", 404)
        if not self.authorized():
            return self.send_body('{"error":"unauthorized"}', "application/json", 401)
        length = int(self.headers.get("Content-Length") or 0)
        if length > 20 * 1024 * 1024:
            return self.send_body('{"error":"请求过大（图片请压到 15MB 以内）"}', "application/json", 413)
        cfg = json.loads(self.rfile.read(length))
        cfg = {"title": str(cfg.get("title", ""))[:200],
               "text": str(cfg.get("text", ""))[:20000],
               "style": cfg.get("style") if cfg.get("style") in STYLES else "light",
               "voice": cfg.get("voice") if cfg.get("voice") in (*VOICES, "none") else "none",
               "bgm": cfg.get("bgm") if cfg.get("bgm") in (*BGM, "pad", "none") else "none",
               "image": cfg.get("image"), "ai": bool(cfg.get("ai")),
               "orientation": cfg.get("orientation") if cfg.get("orientation") in ("horizontal","vertical") else "horizontal",
               "subtitles": bool(cfg.get("subtitles", True))}
        if not cfg["title"].strip() and not cfg["text"].strip():
            return self.send_body('{"error":"标题和正文至少填一个"}', "application/json", 400)
        job_id = uuid.uuid4().hex[:10]
        jobs[job_id] = {"status": "排队"}
        if cfg.get("image"):
            import base64
            d = JOBS/job_id; d.mkdir(parents=True, exist_ok=True)
            (d/"poster.png").write_bytes(base64.b64decode(cfg.pop("image")))
            cfg["image"] = True
        threading.Thread(target=build, args=(job_id, cfg), daemon=True).start()
        self.send_body(json.dumps({"id": job_id}), "application/json")

if __name__ == "__main__":
    if HOST not in ("127.0.0.1", "localhost") and not ACCESS_TOKEN:
        raise SystemExit("拒绝启动：对外监听必须先设置 ACCESS_TOKEN")
    print(f"http://{HOST}:{PORT}  auth={'on' if ACCESS_TOKEN else 'off'}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
