#!/usr/bin/env python3
"""v6 渲染 worker：循环领任务、逐幕渲染回写进度、超时判定、上传存储。

render_fn 接口（接 Skia 管线时实现这个签名即可）：
    render_fn(job, workdir, on_scene) -> (final_mp4_path, cover_jpg_path_or_None)
    - job: jobs.get() 返回的 dict，job["storyboard"]["scenes"] 为分镜列表
    - on_scene(cur, total): 每幕完成时调用，worker 据此回写进度
默认实现 placeholder_render 是占位渲染（ffmpeg 生成纯色片），只测队列逻辑，
不代表真实渲染质量。真实引擎：HyperFrames 路径复用 v5 build()，Skia 管线另接。
"""
import json, os, subprocess, threading, time
from pathlib import Path

import jobs as jobq
from storage import Storage, job_keys

WORK_ROOT = Path(os.environ.get("WORK_ROOT", Path(__file__).parent / "work"))
TIMEOUT_FACTOR = float(os.environ.get("RENDER_TIMEOUT_FACTOR", "6"))  # 超时 = 片长 × 6

def placeholder_render(job, workdir, on_scene):
    """占位渲染：逐幕 sleep 后用 ffmpeg 出纯色 MP4 + 封面帧。仅测队列。"""
    scenes = job["storyboard"].get("scenes", []) or [{}]
    per = float(job["storyboard"].get("placeholder_scene_seconds", 0.4))
    for i, _ in enumerate(scenes, 1):
        time.sleep(per)
        on_scene(i, len(scenes))
    if job["storyboard"].get("placeholder_fail"):
        raise RuntimeError("占位渲染故意失败（测失败重提）")
    dur = max(1.0, sum(_scene_seconds(s) for s in scenes))
    final = workdir / "final.mp4"; cover = workdir / "cover.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c=0x1e2bfa:s=640x360:r=30:d={dur}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(final)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(final),
                    "-frames:v", "1", str(cover)], check=True)
    return final, cover

def _scene_seconds(s):
    """估算幕时长：与引擎一致。LLM 分镜通常不带 duration，
    按旁白字数估（约4.5字/秒，夹2.5~9秒），否则片长低估、超时误杀。"""
    if not isinstance(s, dict):
        return 2.0
    try:
        d = float(s.get("duration") or 0)
    except (TypeError, ValueError):
        d = 0
    if d:
        return d
    n = len(s.get("narration") or s.get("screen_text") or "")
    return min(9.0, max(2.5, n / 4.5)) if n else 4.0

def film_seconds(storyboard):
    return sum(_scene_seconds(s) for s in storyboard.get("scenes", [])) or 60.0

def dispatch_render(job, workdir, on_scene):
    """storyboard.engine="skia" 走 Skia 动效引擎；缺省占位/HyperFrames 接口不变。"""
    if job["storyboard"].get("engine") == "skia":
        from engine_skia import render_skia
        return render_skia(job, workdir, on_scene)
    return placeholder_render(job, workdir, on_scene)

def run_one(job, render_fn, storage):
    jid, user = job["id"], job["user"]
    workdir = WORK_ROOT / jid
    workdir.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + max(600, film_seconds(job["storyboard"]) * TIMEOUT_FACTOR + 120)  # 旁白合成+渲染，至少给10分钟
    result = {}
    def target():
        try:
            result["paths"] = render_fn(job, workdir,
                                         lambda cur, tot: jobq.progress(jid, cur, tot))
        except Exception as e:  # noqa: BLE001
            result["error"] = e
    th = threading.Thread(target=target, daemon=True)
    th.start(); th.join(timeout=max(1, deadline - time.time()))
    if th.is_alive():
        jobq.fail(jid, f"渲染超时（片长×{TIMEOUT_FACTOR:g}），分镜已保留可重提")
        return False
    if "error" in result:
        jobq.fail(jid, result["error"])
        return False
    final, cover = result["paths"]
    keys = job_keys(user, jid)
    storage.upload(final, keys["final"], "video/mp4")
    if cover and Path(cover).exists():
        storage.upload(cover, keys["cover"], "image/jpeg")
    storage.upload_bytes(json.dumps(job["storyboard"], ensure_ascii=False).encode(),
                         keys["storyboard"])
    jobq.complete(jid, keys["final"])
    return True

def worker_loop(worker_id, render_fn=dispatch_render, storage=None, stop=None, poll=1.0):
    storage = storage or Storage()
    while stop is None or not stop.is_set():
        job = jobq.claim(worker_id)
        if job is None:
            time.sleep(poll); continue
        try:
            run_one(job, render_fn, storage)
        except Exception as e:  # 兜底：标失败，不让 worker 线程死掉
            try:
                jobq.fail(job["id"], f"worker 异常: {e}")
            except Exception:
                pass

def start_workers(n=None, render_fn=dispatch_render):
    n = int(n or os.environ.get("WORKER_COUNT", "2"))  # 8核4GB 先开 2，实测内存后再加
    stop = threading.Event()
    threads = [threading.Thread(target=worker_loop, args=(f"worker-{i+1}", render_fn, None, stop),
                                daemon=True) for i in range(n)]
    for t in threads: t.start()
    return stop, threads

if __name__ == "__main__":
    print(f"workers={os.environ.get('WORKER_COUNT', '2')} storage={Storage().backend}")
    stop, threads = start_workers()
    try:
        while True: time.sleep(3600)
    except KeyboardInterrupt:
        stop.set()
