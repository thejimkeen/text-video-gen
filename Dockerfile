FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 ffmpeg chromium fonts-noto-cjk ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && npx -y hyperframes@0.10.46 --version

WORKDIR /app
COPY server.py ./
COPY assets ./assets
RUN mkdir -p jobs

ENV HOST=0.0.0.0 PORT=8765 CHROME=/usr/bin/chromium
EXPOSE 8765
CMD ["python3", "server.py"]
