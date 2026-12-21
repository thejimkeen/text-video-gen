#!/usr/bin/env python3
"""v6 对象存储抽象：百度 BOS（S3 兼容，boto3）优先，无凭证降级本地目录。接口一致。

环境变量：BOS_ENDPOINT / BOS_REGION / BOS_BUCKET / BOS_AK / BOS_SK
例：BOS_ENDPOINT=https://s3.bj.bcebos.com BOS_REGION=bj
凭证只走环境变量，不进代码、不进仓库。
"""
import os, shutil, time
from pathlib import Path

ROOT = Path(__file__).parent
LOCAL_DIR = Path(os.environ.get("LOCAL_STORAGE_DIR", ROOT / "storage"))
PRESIGN_EXPIRES = int(os.environ.get("PRESIGN_EXPIRES", "86400"))  # 预签名默认 24h

def _bos_config():
    cfg = {k: os.environ.get(k, "") for k in
           ("BOS_ENDPOINT", "BOS_REGION", "BOS_BUCKET", "BOS_AK", "BOS_SK")}
    return cfg if all(cfg.values()) else None

class Storage:
    """key 形如 videos/{user}/{job_id}/final.mp4"""
    def __init__(self):
        self.cfg = _bos_config()
        self.backend = "bos" if self.cfg else "local"
        self._client = None
        if self.cfg:
            import boto3  # 延迟导入：本地降级模式不需要 boto3
            from botocore.config import Config
            self._client = boto3.client(
                "s3", endpoint_url=self.cfg["BOS_ENDPOINT"], region_name=self.cfg["BOS_REGION"],
                aws_access_key_id=self.cfg["BOS_AK"], aws_secret_access_key=self.cfg["BOS_SK"],
                config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))

    def upload(self, local_path, key, content_type=None):
        if self.backend == "bos":
            extra = {"ContentType": content_type} if content_type else {}
            self._client.upload_file(str(local_path), self.cfg["BOS_BUCKET"], key, ExtraArgs=extra)
        else:
            dst = LOCAL_DIR / key
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local_path, dst)
        return key

    def upload_bytes(self, data, key, content_type="application/json"):
        if self.backend == "bos":
            self._client.put_object(Bucket=self.cfg["BOS_BUCKET"], Key=key,
                                    Body=data, ContentType=content_type)
        else:
            dst = LOCAL_DIR / key
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        return key

    def presigned_url(self, key, expires=PRESIGN_EXPIRES):
        """BOS 返回带签名的临时 URL；本地降级返回 file:// 路径（仅开发测试）。"""
        if self.backend == "bos":
            return self._client.generate_presigned_url(
                "get_object", Params={"Bucket": self.cfg["BOS_BUCKET"], "Key": key},
                ExpiresIn=expires)
        return (LOCAL_DIR / key).as_uri()

    def exists(self, key):
        if self.backend == "bos":
            try:
                self._client.head_object(Bucket=self.cfg["BOS_BUCKET"], Key=key); return True
            except Exception:
                return False
        return (LOCAL_DIR / key).exists()

def job_keys(user, job_id):
    base = f"videos/{user}/{job_id}"
    return {"final": f"{base}/final.mp4", "cover": f"{base}/cover.jpg",
            "storyboard": f"{base}/storyboard.json"}
