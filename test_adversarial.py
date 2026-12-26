"""回归测试：LLM 给出畸形参数时渲染不崩（A8 A9 一类问题的同类全覆盖）。"""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
os.environ.pop("FISH_API_KEY", None)
import skia as sk
from engine_skia import render_skia, MOTIONS
from storyboard_gen import sanitize_scenes

import tempfile
out = Path(tempfile.mkdtemp(prefix="v6-adversarial-"))
out.mkdir(parents=True, exist_ok=True)
# 本地测试图
surf = sk.Surface(800, 600); c = surf.getCanvas()
c.clear(sk.Color(70, 90, 255))
img_path = out / "asset.png"
surf.makeImageSnapshot().save(str(img_path), sk.EncodedImageFormat.kPNG)

junk = {"size":"大","y":"中间","step":"快","distance":None,"from_scale":"inf","shake":"nan",
        "target":"A8 A9","count_seconds":"2秒","number_size":"huge","bars":0,"amplitude":-50,
        "count":"inf","seed":-3,"alpha":5,"radius":-10,"speed":"fast","period":0,
        "length":-1,"width":"宽","cols":100000,"rows":-2,"image_width":"700px",
        "image_height":"高","from_zoom":0,"to_zoom":"inf","highlight":123,
        "cards":["甲","乙",42,{"big":"丙","small":7}],"title":99,"text":12345,
        "prefix":None,"suffix":None,"hot_index":"2","title_size":"大","body_size":None,
        "glow":"inf","pen_size":-3,"line_gap":"宽","person_side":123,"person_zoom":"inf",
        "dim":9,"colors":456}
scenes = []
for motion in MOTIONS:
    s = {"motion": motion, "screen_text": "测试信任|A8 A9", "narration": "旁白一句。",
         "sub_text": 123, "params": dict(junk), "duration": "0.4", "transition": "硬切"}
    if motion in ("卡片嵌入", "Ken Burns", "全屏铺底"):
        s["asset_path"] = str(img_path)
    scenes.append(s)
# 再加 params 非 dict、字段非字符串的幕
scenes.append({"motion":"淡入","screen_text":12345,"narration":None,"params":"junk","duration":-5})
sb = {"engine":"skia","orientation":"横版","style":"纸面","voice":"无","bgm":"无",
      "fps":"30fps","scenes":scenes}
final, cover = render_skia({"storyboard": sb}, out, lambda c,t: print(f"scene {c}/{t}"))
print("RENDER OK", final, final.stat().st_size, cover.stat().st_size)

# sanitize 侧
cleaned = sanitize_scenes([
    {"motion":"数字滚动","params":{"target":"A8 A9"}},
    {"motion":"粒子场","params":{"count":"inf","seed":-3}},
    "junk", {"motion":"淡入","params":[1,2]},
])
assert cleaned[0]["motion"] == "整行滑入", cleaned
assert "count" not in cleaned[1]["params"] and cleaned[1]["params"]["seed"] == -3.0
assert len(cleaned) == 3
print("SANITIZE OK", cleaned)
