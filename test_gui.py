#!/usr/bin/env python3
"""GUI 后端测试：词表与引擎一致、规则切分、提交-进度-结果全流程、页面完整性。"""
import json, os, subprocess, sys, time, urllib.request

os.environ.update({"JOBS_DB": "test_gui_jobs.db", "WORK_ROOT": "test_gui_work",
                   "ACCESS_TOKEN": "test-token", "HOST": "127.0.0.1", "PORT": "18766"})
for f in ["test_gui_jobs.db", "test_gui_jobs.db-wal", "test_gui_jobs.db-shm"]:
    try: os.remove(f)
    except FileNotFoundError: pass

# 词表单一数据源与引擎一致（engine 需 skia，缺失时只比对 motions 自身）
from motions import MOTION_DEFS, TRANSITIONS
try:
    sys.path.insert(0, ".")
    import engine_skia
    assert [m["name"] for m in MOTION_DEFS] == list(engine_skia.MOTIONS), "词表与引擎不一致"
    assert TRANSITIONS == engine_skia.TRANSITIONS
    print("词表与引擎一致 ok")
except ImportError as e:
    print("skia 不可用，跳过引擎比对:", e)

proc = subprocess.Popen([sys.executable, "server_v6.py"],
                        env={**os.environ}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:18766"
def req(path, data=None, token="test-token"):
    r = urllib.request.Request(BASE + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-Access-Token": token})
    with urllib.request.urlopen(r, timeout=30) as resp:
        return resp.status, resp.read().decode(errors="replace")
try:
    for _ in range(50):
        try: req("/health"); break
        except Exception: time.sleep(0.2)
    code, html = req("/")
    assert code == 200 and "分镜确认" in html and "生成分镜" in html and "</html>" in html
    # v6.7.2 流程：第一步确认封面/封底，配图移到分镜确认逐幕添加并实时预览
    assert 'id="coverPreview"' in html and 'id="backPreview"' in html
    assert 'id="assets"' not in html and "addAsset" not in html
    assert "配图在这里逐幕添加" in html and "uploadScene" in html
    assert "setSceneAsset" in html and "scenePreview" in html
    print("gui.html 完整 ok", len(html), "bytes")
    code, body = req("/health")
    assert json.loads(body)["version"] == "6.7.2", body
    for path in ["/favicon.ico", "/endcard-16x9.png", "/endcard-9x16.png"]:
        code, _ = req(path)
        assert code == 200, path
    print("health version 与品牌图路由 ok")
    code, body = req("/motions")
    d = json.loads(body)
    assert len(d["motions"]) == 25 and d["transitions"] and all(m["params"] is not None for m in d["motions"])
    print("/motions ok", len(d["motions"]), "个动效")
    try:
        req("/motions", token="wrong"); assert False
    except urllib.error.HTTPError as e:
        assert e.code == 401; print("口令鉴权 ok")

    text = """一家卖二十多块工作餐的快餐店，做了两件反常识的事。
第一件：全行业怕人问预制菜，它把全部菜谱开源到了 GitHub。
配方人手一份，不怕被抄吗？
菜谱不是护城河。两千家店、二十到三十块的价格，靠的是供应链和标准化。
把信息不对称清零，换来的是信任。
第二件，在三线城市一家普通门店的收银台上。
选菜是并行的，结账全挤到一个口。收银员要背上百个菜品编码，午高峰排长龙。
现在，收银机顶部多了一颗摄像头。托盘放下，菜品和总价秒出，扫码就走。
每道菜拍几十上百张图训练就够了。难的不是算法，是十年标准化打下的底座。
AI 不在于炫酷。塞进流程的缝隙、打穿堵点，才是真生产力。
![POS](https://example.com/pos.png)"""
    code, body = req("/storyboard/generate", {
        "title": "老乡鸡案例片", "seconds": 60, "orientation": "横版",
        "voice": "男声", "style": "纸面", "text": text,
        "assets": [{"url": "https://example.com/a.png", "use": "卡片嵌入"}]})
    d = json.loads(body)
    sb = d["storyboard"]
    assert d["path"] == "rule" and 4 <= len(sb["scenes"]) <= 12, d
    assert sb["scenes"][0]["motion"] == "逐字弹跳"
    assert sb["scenes"][-1]["motion"] == "盖章砸入"
    assert any(s["motion"] == "数字滚动" for s in sb["scenes"]), sb["scenes"]
    assert any(a["url"].endswith("pos.png") for a in d["assets"]), "正文图片未收进素材"
    names = {m["name"] for m in MOTION_DEFS}
    assert all(s["motion"] in names for s in sb["scenes"])
    print("规则切分 ok", len(sb["scenes"]), "幕，动效:", [s["motion"] for s in sb["scenes"]])

    # 提交（去掉 engine 走占位渲染测队列；真实 skia 渲染已在引擎期验过）
    sb2 = dict(sb); sb2.pop("engine", None)
    for s in sb2["scenes"]: s.pop("asset_url", None)
    code, body = req("/jobs", {"user": "web", "storyboard": sb2})
    jid = json.loads(body)["id"]; print("提交 ok", jid)
    for _ in range(60):
        code, body = req(f"/jobs/{jid}")
        j = json.loads(body)
        if j["status"] in ("done", "failed"): break
        time.sleep(0.5)
    assert j["status"] == "done", j
    assert j["storyboard"]["title"] == "老乡鸡案例片"
    code, body = req(f"/jobs/{jid}/result")
    assert json.loads(body)["url"]
    print("进度/结果 ok ->", j["status"], f"{j['scene_cur']}/{j['scene_total']}")
    print("ALL GUI TESTS PASSED")
finally:
    proc.terminate()
