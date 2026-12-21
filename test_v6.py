#!/usr/bin/env python3
"""v6 地基测试：4 任务/2 worker 并行/进度/限流/失败重提/本地存储降级。
渲染为占位实现（placeholder_render），只验队列与存储逻辑。"""
import json, os, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).parent
env = {**os.environ, "PORT": "18765", "ACCESS_TOKEN": "test-token",
       "JOBS_DB": str(ROOT / "test_jobs.db"), "LOCAL_STORAGE_DIR": str(ROOT / "test_storage"),
       "WORK_ROOT": str(ROOT / "test_work"), "WORKER_COUNT": "2"}
for k in ("BOS_ENDPOINT", "BOS_REGION", "BOS_BUCKET", "BOS_AK", "BOS_SK"):
    env.pop(k, None)
for p in ("test_jobs.db",):
    (ROOT / p).unlink(missing_ok=True)

srv = subprocess.Popen([sys.executable, "server_v6.py"], cwd=ROOT, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
BASE = "http://127.0.0.1:18765"
def req(method, path, data=None, token="test-token"):
    r = urllib.request.Request(BASE + path, method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-Access-Token": token})
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def sb(n=3, **kw):
    return {"scenes": [{"text": f"幕{i+1}", "duration": 2} for i in range(n)], **kw}

def wait_status(jid, want, timeout=60):
    t0 = time.time(); seen = []
    while time.time() - t0 < timeout:
        _, j = req("GET", f"/jobs/{jid}")
        seen.append((j["status"], j["scene_cur"], j["scene_total"]))
        if j["status"] == want: return j, seen
        time.sleep(0.3)
    raise AssertionError(f"{jid} 未在 {timeout}s 内到达 {want}，轨迹 {seen[-5:]}")

try:
    for _ in range(50):
        try:
            code, h = req("GET", "/health"); break
        except Exception: time.sleep(0.2)
    assert h["storage"] == "local", h
    print("health ok, storage=local（无 BOS 凭证降级）")

    code, _ = req("POST", "/jobs", {"user": "u1", "storyboard": sb()}, token="wrong")
    assert code == 401, code
    print("口令鉴权 ok")

    # 4 个任务：u1 三个（1 渲染+2 排队上限内）、u2 一个；2 worker 并行
    ids = []
    for user in ("u1", "u1", "u1", "u2"):
        code, r = req("POST", "/jobs", {"user": user, "storyboard": sb(4, placeholder_scene_seconds=0.5)})
        assert code == 202, (code, r)
        ids.append(r["id"]); print(f"submit {user} -> {r['id']} queue_position={r['queue_position']}")

    # 限流：u1 已满 1+2，再交一个应 429（趁渲染未完）
    code, r = req("POST", "/jobs", {"user": "u1", "storyboard": sb()})
    assert code == 429, (code, r)
    print("限流拒绝 ok:", r["error"][:60])

    results = {}
    for jid in ids:
        j, seen = wait_status(jid, "done")
        results[jid] = seen
        assert j["scene_cur"] == j["scene_total"] == 4, j
    prog = [s for s in results[ids[0]] if s[0] == "rendering"]
    print(f"4 任务全部 done，进度回写轨迹（任务1渲染中）: {prog}")

    code, r = req("GET", f"/jobs/{ids[0]}/result")
    assert code == 200 and r["url"].startswith("file://"), r
    local = Path(r["url"].removeprefix("file://"))
    assert local.exists() and local.stat().st_size > 0
    assert (local.parent / "cover.jpg").exists() and (local.parent / "storyboard.json").exists()
    print("本地存储降级 ok: final.mp4/cover.jpg/storyboard.json 均已落盘，链接可达")

    # 失败 + 重提（改分镜去掉失败标记）
    code, r = req("POST", "/jobs", {"user": "u3", "storyboard": sb(2, placeholder_fail=True)})
    fid = r["id"]
    j, _ = wait_status(fid, "failed")
    print("失败任务 ok, error:", j["error"][:40])
    code, r = req("POST", f"/jobs/{fid}/retry", {"storyboard": sb(2)})
    assert code == 200, (code, r)
    wait_status(fid, "done")
    print("失败重提（改分镜）ok -> done")
    print("ALL TESTS PASSED")
finally:
    srv.terminate()
    out = srv.stdout.read() if srv.stdout else ""
    print("server log tail:", out.strip().splitlines()[-1] if out.strip() else "(empty)")
