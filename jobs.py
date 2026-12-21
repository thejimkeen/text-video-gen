#!/usr/bin/env python3
"""v6 任务队列：SQLite jobs 表，提交/原子领取/进度/完成/失败/重提，单用户限流。"""
import json, os, sqlite3, threading, time, uuid
from pathlib import Path

DB_PATH = Path(os.environ.get("JOBS_DB", Path(__file__).parent / "jobs.db"))
MAX_RENDERING_PER_USER = int(os.environ.get("MAX_RENDERING_PER_USER", "1"))
MAX_QUEUED_PER_USER = int(os.environ.get("MAX_QUEUED_PER_USER", "2"))
_lock = threading.Lock()

class RateLimited(Exception):
    pass

def _conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, user TEXT NOT NULL, status TEXT NOT NULL,
        storyboard TEXT NOT NULL, scene_cur INTEGER DEFAULT 0, scene_total INTEGER DEFAULT 0,
        result_key TEXT, error TEXT, worker TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL, started_at REAL)""")
    return c

def _row(r):
    if r is None: return None
    d = dict(r); d["storyboard"] = json.loads(d["storyboard"]); return d

def submit(user, storyboard):
    """提交任务。超限（1 渲染中 + 2 排队）抛 RateLimited。返回 (job_id, 排队位置)。"""
    scenes = storyboard.get("scenes", [])
    with _lock, _conn() as c:
        n_r = c.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND status='rendering'", (user,)).fetchone()[0]
        n_q = c.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND status='queued'", (user,)).fetchone()[0]
        if n_r + n_q >= MAX_RENDERING_PER_USER + MAX_QUEUED_PER_USER:
            raise RateLimited(f"用户 {user} 已有 {n_r} 个渲染中、{n_q} 个排队，达到上限"
                              f"（{MAX_RENDERING_PER_USER} 渲染中 + {MAX_QUEUED_PER_USER} 排队），请等现有任务完成再提交")
        jid = uuid.uuid4().hex[:16]; now = time.time()
        c.execute("INSERT INTO jobs(id,user,status,storyboard,scene_total,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                  (jid, user, "queued", json.dumps(storyboard, ensure_ascii=False), len(scenes), now, now))
        pos = c.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND created_at<=?", (now,)).fetchone()[0]
        return jid, pos

def claim(worker_id):
    """原子领取最早的 queued 任务（单用户同时只渲染 1 个：跳过已有渲染中任务的用户）。
    用 UPDATE...WHERE status='queued' 的行数判定抢占，防两个 worker 抢同一任务。"""
    with _lock, _conn() as c:
        rows = c.execute("""SELECT id, user FROM jobs WHERE status='queued'
            AND user NOT IN (SELECT user FROM jobs WHERE status='rendering')
            ORDER BY created_at LIMIT 5""").fetchall()
        for r in rows:
            cur = c.execute("UPDATE jobs SET status='rendering', worker=?, started_at=?, updated_at=? "
                            "WHERE id=? AND status='queued'", (worker_id, time.time(), time.time(), r["id"]))
            if cur.rowcount == 1:
                c.commit()
                return get(r["id"])
        return None

def progress(job_id, scene_cur, scene_total=None):
    with _lock, _conn() as c:
        if scene_total is None:
            c.execute("UPDATE jobs SET scene_cur=?, updated_at=? WHERE id=?", (scene_cur, time.time(), job_id))
        else:
            c.execute("UPDATE jobs SET scene_cur=?, scene_total=?, updated_at=? WHERE id=?",
                      (scene_cur, scene_total, time.time(), job_id))

def complete(job_id, result_key):
    with _lock, _conn() as c:
        c.execute("UPDATE jobs SET status='done', result_key=?, error=NULL, updated_at=? WHERE id=?",
                  (result_key, time.time(), job_id))

def fail(job_id, error):
    with _lock, _conn() as c:
        c.execute("UPDATE jobs SET status='failed', error=?, updated_at=? WHERE id=?",
                  (str(error)[:2000], time.time(), job_id))

def retry(job_id, storyboard=None):
    """失败重提：保留原分镜（或用改过的分镜），状态回 queued。"""
    with _lock, _conn() as c:
        r = c.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if r is None: raise KeyError(job_id)
        if r["status"] not in ("failed", "done"):
            raise ValueError(f"任务状态 {r['status']} 不能重提，只有 failed/done 可以")
        if storyboard is not None:
            c.execute("UPDATE jobs SET storyboard=?, scene_total=? WHERE id=?",
                      (json.dumps(storyboard, ensure_ascii=False), len(storyboard.get("scenes", [])), job_id))
        c.execute("UPDATE jobs SET status='queued', scene_cur=0, error=NULL, worker=NULL, updated_at=? WHERE id=?",
                  (time.time(), job_id))

def get(job_id):
    with _conn() as c:
        return _row(c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

def queue_position(job_id):
    with _conn() as c:
        r = c.execute("SELECT status, created_at FROM jobs WHERE id=?", (job_id,)).fetchone()
        if r is None or r["status"] != "queued": return 0
        return c.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND created_at<=?",
                         (r["created_at"],)).fetchone()[0]


def recover_stuck():
    """启动时把上次进程遗留的 rendering 任务打回 queued，避免永久卡住。"""
    with _lock, _conn() as c:
        n = c.execute("UPDATE jobs SET status='queued', scene_cur=0, worker=NULL, updated_at=? "
                      "WHERE status='rendering'", (time.time(),)).rowcount
    return n
