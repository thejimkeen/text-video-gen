#!/usr/bin/env python3
"""长文本回归：固定字号换行、分页切换，不把整段旁白压成一行小字。"""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
os.environ.pop("FISH_API_KEY", None)
from engine_skia import Ctx, FONT_R, render_skia, tw

NARRATION = (
    "第一部分先把背景交代清楚，第二部分再讲数据为什么发生变化，"
    "第三部分落到具体动作，最后提醒观众不要只看表面数字，"
    "还要看数字背后的口径、时间和责任人。"
    "如果一段话播报很久，画面就按播报进度切换下一页，字号保持不变，"
    "观众不用眯着眼睛读一整行被压小的话。"
)
SCREEN = "保持文字大小然后分页切换不要把整段话压成一行小字观众读起来才不费劲"


def check_layout(W, H):
    portrait = H > W
    size = 42 if portrait else 40
    pages = []
    for t in (0.4, 4.0, 8.0, 11.5):
        ctx = Ctx(W, H, "纸面")
        ctx.t, ctx.dur = t, 12.0
        lines = ctx.paginate(
            ctx.wrap_lines(NARRATION, size, W - 156, font=FONT_R), 2,
            active_dur=11.1, start_offset=0.35)
        assert 1 <= len(lines) <= 2, lines
        assert all(tw(ln, size, FONT_R) <= W - 156 + 1 for ln in lines), lines
        pages.append(tuple(lines))
    assert len(set(pages)) >= 2, pages

    title_pages = []
    for t in (0.2, 11.5):
        ctx = Ctx(W, H, "纸面")
        ctx.t, ctx.dur = t, 12.0
        lines, got_size, _, _ = ctx.title_block(
            {"screen_text": SCREEN, "params": {}})
        assert got_size == (130 if portrait else 150), got_size
        assert all(tw(ln, got_size) <= W * 0.84 + 1 for ln in lines), lines
        title_pages.append(tuple(lines))
    assert title_pages[0] != title_pages[1], title_pages


def render_case(orientation, out):
    sb = {
        "engine": "skia", "title": "长文本分页测试", "orientation": orientation,
        "style": "深底", "voice": "无", "bgm": "无", "fps": 12,
        "default_back": False,
        "scenes": [{
            "screen_text": SCREEN,
            "sub_text": "副文案也很长的时候同样保持字号，换行之后再分页切换，不缩成一行。",
            "narration": NARRATION,
            "motion": "逐字弹跳", "params": {}, "transition": "硬切",
            "duration": 12,
        }],
    }
    job = {"id": f"pagination-{orientation}", "user": "test", "storyboard": sb}
    final, _ = render_skia(job, out, lambda c, t: None)
    assert final.exists() and final.stat().st_size > 10000, final
    return final


if __name__ == "__main__":
    check_layout(1920, 1080)
    check_layout(1080, 1920)
    print("固定字号换行与分页切换 ok")
    if "--render" in sys.argv:
        for orientation in ("横版", "竖版"):
            out = Path(f"/tmp/inkframe-pagination-{orientation}")
            print(orientation, render_case(orientation, out))
