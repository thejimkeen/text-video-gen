#!/usr/bin/env python3
"""板书模板回归：默认人物、自定义人物、长行换行分页、横竖版真实渲染。"""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
os.environ.pop("FISH_API_KEY", None)
from engine_skia import MOTIONS, render_skia
from motions import MOTION_DEFS
from storyboard_gen import rule_generate, sanitize_scenes

SCREEN = ("Lightboard 怎么用\n"
          "① 站在玻璃后，面对镜头正常写\n"
          "② 荧光笔加边缘灯光，字自己发光\n"
          "③ 视频水平翻转，字变正向\n"
          "④ 长一点的板书保持字号，换行之后再分页切换")
NARRATION = "第一，站在玻璃后面正常写。第二，荧光笔让字发光。第三，水平翻转后字变正向。"


def render_case(orientation, out, custom=False):
    scene = {
        "screen_text": SCREEN,
        "sub_text": "人物在后，板书在前，旁白同步推进。",
        "narration": NARRATION,
        "motion": "板书模板",
        "style": "深底",
        "params": {"title_size": 84, "body_size": 56, "glow": 12,
                   "pen_size": 7, "person_side": "右"},
        "transition": "硬切",
        "duration": 9,
    }
    if custom:
        scene["asset_path"] = str(Path(__file__).parent / "assets/lightboard-teacher.jpg")
    sb = {"engine": "skia", "title": "板书模板测试", "orientation": orientation,
          "style": "深底", "voice": "无", "bgm": "无", "fps": 12,
          "default_back": False, "scenes": [scene]}
    final, _ = render_skia({"storyboard": sb}, out, lambda c, t: None)
    assert final.exists() and final.stat().st_size > 10000, final
    return final


if __name__ == "__main__":
    assert "板书模板" in MOTIONS
    assert [m["name"] for m in MOTION_DEFS] == list(MOTIONS)
    cleaned = sanitize_scenes([{"motion": "板书模板", "params": {
        "title_size": "84", "body_size": "大", "glow": "inf", "person_side": "左"}}])
    assert cleaned[0]["params"]["title_size"] == 84.0
    assert "body_size" not in cleaned[0]["params"]
    assert "glow" not in cleaned[0]["params"]
    scenes = rule_generate(
        {"title": "Lightboard 怎么用", "purpose": "板书模板", "seconds": 30,
         "text": "站在玻璃后正常写。荧光笔让字发光。水平翻转后字变正向。"}, [])
    assert scenes and all(s["motion"] == "板书模板" for s in scenes), scenes
    assert all("\n" in s["screen_text"] for s in scenes), scenes
    print("板书词表、参数清洗与规则切分 ok")
    if "--render" in sys.argv:
        print("横版", render_case("横版", Path("/tmp/inkframe-lightboard-横版")))
        print("竖版", render_case("竖版", Path("/tmp/inkframe-lightboard-竖版"), custom=True))
