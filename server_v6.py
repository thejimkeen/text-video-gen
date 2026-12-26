#!/usr/bin/env python3
"""v6 入口：分镜编辑 GUI + 异步任务 API。
GET / 分镜编辑页；GET /motions 动效词表；POST /storyboard/generate 文本→分镜（只生成不渲染）；
POST /jobs、GET /jobs/{id}、GET /jobs/{id}/result、POST /jobs/{id}/retry、GET /health。
口令鉴权 ACCESS_TOKEN（同 v5 约定）；页面本身不鉴权，API 鉴权。
"""
import base64, json, os, re, secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import jobs as jobq
from motions import motions_payload
from storyboard_gen import generate as gen_storyboard
from pathlib import Path
GUI = Path(__file__).parent / "gui.html"
VERSION = "6.8.0"
from storage import Storage
from worker import start_workers

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "")
storage = Storage()

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def authorized(self):
        if not ACCESS_TOKEN: return True
        q = parse_qs(urlparse(self.path).query)
        return (self.headers.get("X-Access-Token") == ACCESS_TOKEN
                or q.get("token", [""])[0] == ACCESS_TOKEN)
    def body_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/gui.html"):
            body = GUI.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        if path == "/logo.png":
            f = Path(__file__).parent / "assets" / "logo.png"
            if f.exists():
                body = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers(); self.wfile.write(body); return
            return self.send_json({"error": "no logo"}, 404)
        if path in ("/favicon.ico", "/favicon-180.png", "/favicon-32.png",
                    "/endcard-16x9.png", "/endcard-9x16.png",
                    "/lightboard-teacher.jpg"):
            f = Path(__file__).parent / "assets" / path.lstrip("/")
            if f.exists():
                body = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type",
                    "image/x-icon" if path.endswith(".ico") else
                    "image/jpeg" if path.endswith(".jpg") else "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers(); self.wfile.write(body); return
            return self.send_json({"error": "no favicon"}, 404)
        if path == "/health":
            return self.send_json({"ok": True, "auth": bool(ACCESS_TOKEN),
                                   "storage": storage.backend,
                                   "version": VERSION})
        if not self.authorized():
            return self.send_json({"error": "unauthorized"}, 401)
        if path.startswith("/uploads/"):
            name = path[len("/uploads/"):]
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.(png|jpg|jpeg|webp|gif)", name):
                return self.send_json({"error": "bad name"}, 400)
            updir = Path(os.environ.get("UPLOAD_DIR",
                Path(os.environ.get("WORK_ROOT", Path(__file__).parent / "work")) / "uploads"))
            f = updir / name
            if not f.exists():
                return self.send_json({"error": "not found"}, 404)
            body = f.read_bytes()
            ctype = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "webp": "image/webp", "gif": "image/gif"}[name.rsplit(".",1)[-1]]
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers(); self.wfile.write(body); return
        if path == "/motions":
            return self.send_json(motions_payload())
        parts = path.strip("/").split("/")
        if len(parts) == 2 and parts[0] == "jobs":
            job = jobq.get(parts[1])
            if not job: return self.send_json({"error": "job not found"}, 404)
            return self.send_json({
                "id": job["id"], "user": job["user"], "status": job["status"],
                "scene_cur": job["scene_cur"], "scene_total": job["scene_total"],
                "queue_position": jobq.queue_position(job["id"]),
                "error": job["error"], "storyboard": job["storyboard"]})
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "result":
            job = jobq.get(parts[1])
            if not job: return self.send_json({"error": "job not found"}, 404)
            if job["status"] != "done":
                return self.send_json({"error": f"任务状态 {job['status']}，尚无成片"}, 409)
            return self.send_json({"id": job["id"],
                                   "url": storage.presigned_url(job["result_key"])})
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        if not self.authorized():
            return self.send_json({"error": "unauthorized"}, 401)
        path = urlparse(self.path).path
        parts = path.strip("/").split("/")
        try:
            data = self.body_json()
        except Exception:
            return self.send_json({"error": "body 必须是 JSON"}, 400)
        if path == "/uploads":
            name = str(data.get("name") or "image.png")
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in ("png", "jpg", "jpeg", "webp", "gif"):
                return self.send_json({"error": "只支持 png/jpg/webp/gif 图片"}, 400)
            try:
                raw = base64.b64decode(str(data.get("data_base64") or ""), validate=True)
            except Exception:
                return self.send_json({"error": "data_base64 不合法"}, 400)
            if not raw or len(raw) > 20 * 1024 * 1024:
                return self.send_json({"error": "图片为空或超过 20MB"}, 400)
            updir = Path(os.environ.get("UPLOAD_DIR",
                Path(os.environ.get("WORK_ROOT", Path(__file__).parent / "work")) / "uploads"))
            updir.mkdir(parents=True, exist_ok=True)
            fid = secrets.token_hex(8) + "." + ext
            (updir / fid).write_bytes(raw)
            return self.send_json({"url": f"upload:{fid}", "name": name}, 201)
        if path == "/storyboard/generate":
            try:
                return self.send_json(gen_storyboard(data))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            except Exception as e:
                return self.send_json({"error": f"分镜生成失败: {e}"}, 502)
        if path == "/jobs":
            user = data.get("user", "default")
            storyboard = data.get("storyboard") or {}
            if not storyboard.get("scenes"):
                return self.send_json({"error": "storyboard.scenes 不能为空"}, 400)
            try:
                jid, pos = jobq.submit(user, storyboard)
            except jobq.RateLimited as e:
                return self.send_json({"error": str(e)}, 429)
            return self.send_json({"id": jid, "queue_position": pos}, 202)
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "retry":
            try:
                jobq.retry(parts[1], data.get("storyboard"))
            except KeyError:
                return self.send_json({"error": "job not found"}, 404)
            except ValueError as e:
                return self.send_json({"error": str(e)}, 409)
            return self.send_json({"id": parts[1], "status": "queued"})
        return self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    if HOST not in ("127.0.0.1", "localhost") and not ACCESS_TOKEN:
        raise SystemExit("拒绝启动：对外监听必须先设置 ACCESS_TOKEN")
    if os.environ.get("START_WORKERS", "1") == "1":
        jobq.recover_stuck()
        start_workers()
    print(f"http://{HOST}:{PORT} auth={'on' if ACCESS_TOKEN else 'off'} storage={storage.backend}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
