FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libegl1 libgl1 libfontconfig1 fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir boto3 skia-python numpy scipy uharfbuzz opencv-python-headless
WORKDIR /app
COPY jobs.py worker.py storage.py server_v6.py engine_skia.py cinetic_fx.py motions.py storyboard_gen.py gui.html ./
COPY assets/ ./assets/
ENV HOST=0.0.0.0 PORT=8765 WORKER_COUNT=2 JOBS_DB=/data/jobs.db WORK_ROOT=/data/work
VOLUME ["/data"]
EXPOSE 8765
CMD ["python3", "server_v6.py"]
