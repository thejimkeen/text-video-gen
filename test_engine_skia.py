#!/usr/bin/env python3
"""Skia 引擎测试：老乡鸡 10 幕 storyboard JSON 真实渲染 + 竖版短片。
旁白用已有 vo 文件模拟（voice_files），不调 Fish API。"""
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
os.environ.pop("FISH_API_KEY", None)
from engine_skia import render_skia, MOTIONS, validate

LX = Path.home() / "workspace/cinetic-research/laoxiangji"
LINES = (LX / "lines.txt").read_text().strip().split("\n")
IMG1 = "https://my-file-image-bucket-1308254167.cos.ap-guangzhou.myqcloud.com/20261120165517358.png"
IMG2 = "https://my-file-image-bucket-1308254167.cos.ap-guangzhou.myqcloud.com/20261120163620932.png"

def sb_laoxiangji():
    scenes = [
        dict(screen_text="老乡鸡\n两件反常识的事", motion="粒子场", style="深底",
             params={"count": 80}),
        dict(screen_text="菜谱，开源了", sub_text="全部菜品 · 原料 · 做法 → GitHub",
             motion="卡片嵌入", asset_url=IMG1, params={"image_width": 700, "image_height": 326, "size": 128}),
        dict(screen_text="武功秘笈，人手一份", sub_text="不怕被抄吗？",
             motion="盖章砸入", style="深底", params={"size": 140, "from_scale": 2.4}),
        dict(screen_text="菜谱 ≠ 护城河", sub_text="家门店 · 客单价 20–30 元",
             motion="数字滚动", params={"target": 2000, "count_seconds": 2.0}),
        dict(screen_text="透明，换信任", motion="荧光笔划线",
             params={"highlight": "信任", "size": 190}),
        dict(screen_text="在收银台上", sub_text="三线城市 · 一家普通门店",
             motion="逐字弹跳", style="深底", transition="条带", params={"size": 190}),
        dict(screen_text="取盘|自选|结账", motion="卡片弹入",
             params={"title": "选菜并行，结账汇流", "hot_index": 2,
                     "cards": [{"big": "取盘", "small": "拿餐盘"},
                               {"big": "自选", "small": "沿菜架挑"},
                               {"big": "结账", "small": "瓶颈！", "hot": True}]}),
        dict(screen_text="一颗摄像头\n秒识菜", sub_text="托盘放下 → 明细总价秒出 → 扫码就走",
             motion="Ken Burns", asset_url=IMG2, transition="分屏弯折",
             params={"image_width": 680, "image_height": 680, "from_zoom": 1.0, "to_zoom": 1.15}),
        dict(screen_text="每道菜拍", sub_text="难的不是算法，是标准化底座",
             motion="数字滚动", params={"target": 100, "suffix": " 张图", "count_seconds": 1.5}),
        dict(screen_text="真生产力", sub_text="塞进流程的缝隙，打穿堵点",
             motion="粒子爆开", style="深底", params={"count": 130, "size": 220}),
    ]
    for s, ln in zip(scenes, LINES):
        s["narration"] = ln
    return {"engine": "skia", "title": "老乡鸡案例片", "orientation": "横版",
            "style": "纸面", "voice": "男声", "bgm": "carefree", "fps": 30,
            "voice_files": [str(LX / f"vo{i+1}.mp3") for i in range(10)],
            "scenes": scenes}

def sb_portrait():
    return {"engine": "skia", "title": "竖版测试", "orientation": "竖版",
            "style": "深底", "voice": "无", "bgm": "shuffle", "fps": 30,
            "scenes": [
                dict(screen_text="竖版\n也能出片", sub_text="1080×1920", motion="逐字弹跳", duration=3),
                dict(screen_text="门店数", motion="数字滚动", duration=3.5,
                     params={"target": 2000, "suffix": " 家"}),
                dict(screen_text="定格封面", sub_text="最后一帧当封面", motion="定格封面", duration=3),
            ]}

if __name__ == "__main__":
    # 未知动效必须报错
    try:
        validate({"scenes": [{"motion": "不存在的动效"}]})
        print("FAIL 未知动效未报错"); sys.exit(1)
    except ValueError as e:
        print("未知动效报错 ok:", str(e)[:60], "...")
    which = sys.argv[1] if len(sys.argv) > 1 else "lx"
    sb = sb_laoxiangji() if which == "lx" else sb_portrait()
    out = Path(f"/tmp/skia-test-{which}"); out.mkdir(exist_ok=True)
    job = {"id": f"test-{which}", "user": "ying", "storyboard": sb}
    t0 = time.time()
    final, cover = render_skia(job, out, lambda c, t: print(f"  scene {c}/{t}"))
    print(f"DONE {which} {time.time()-t0:.1f}s final={final} cover={cover}")
    print((out / "render_notes.json").read_text())
