# text-video-gen

把一篇文章变成带旁白、背景音乐的短视频。网页表单填标题和正文，选风格、音色、音乐，生成 1920×1080 MP4。

渲染基于开源的 [HyperFrames](https://github.com/heygen-com/hyperframes)（HTML 声明时间轴，无头 Chrome 逐帧截图，FFmpeg 编码）。服务本身是单个 Python 文件，无第三方依赖。

## 功能

- **AI 润色分镜**（可选）：接任意 OpenAI 兼容协议的 LLM，把文章提炼成 6-10 幕，画面文字短、旁白稿口语化，自动选版式——封面 / 论述 / 要点卡片 / 金句 / 大数字
- **不接 AI 也能用**：正文空行分段，每段一幕；`##` 开头是小标题
- **7 种模板风格**：钴蓝专业（Blue Professional frame 系统：暖米底、单一钴蓝强调、左对齐版式、斜切面板与点阵、淡色卡片无阴影、底部进度条与页码）、米白编辑 / 深蓝科技 / 纯黑极简 / 暖橙 / 薄荷 / 紫夜
- **8 种旁白音色**：Fish Audio 音色（纪实/成熟/磁性/青年男声，嘉岚/温柔/新闻/甜美女声），自动裁剪句间气口，画面时长按旁白实际长度对齐
- **5 首背景音乐**：Kevin MacLeod 作品（CC BY 4.0，见 `assets/ATTRIBUTION.md`），另有合成低音垫
- **字幕开关**：旁白稿按标点切分、按字数比例对时，深色半透明底白字，浅底深底都清晰
- **横版/竖版**：16:9（1920×1080）或 9:16（1080×1920），版式字号自动适配
- **可选配图**：上传一张图作为开场幕
- **口令保护**：对外监听时必须设置访问口令，否则拒绝启动

## 快速开始（Docker）

```bash
git clone https://github.com/thejimkeen/text-video-gen.git
cd text-video-gen
cp .env.example .env
# 编辑 .env，填 ACCESS_TOKEN（访问口令，自己定一串）和 FISH_API_KEY
docker compose up -d --build
curl http://127.0.0.1:8765/health
```

容器只监听宿主机 `127.0.0.1:8765`。对外提供服务时在前面加反向代理，例如 Caddy：

```
video.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

打开页面，首次提交时输入 `ACCESS_TOKEN`，浏览器会记住。

## 配置（.env）

| 变量 | 必填 | 说明 |
|---|---|---|
| `ACCESS_TOKEN` | 对外监听时必填 | 网页访问口令 |
| `FISH_API_KEY` | 用旁白时必填 | [Fish Audio](https://fish.audio) API key |
| `LLM_API_KEY` | 用 AI 润色时必填 | LLM 服务的 key |
| `LLM_BASE_URL` | 否 | 默认 `https://api.openai.com/v1`，任何 OpenAI 兼容端点都可 |
| `LLM_MODEL` | 否 | 默认 `gpt-4o-mini` |

密钥只放在服务器 `.env` 里，不要提交到仓库（`.gitignore` 已排除）。

## 本地运行（不用 Docker）

需要 Node 22+、FFmpeg、Chromium、中文字体（如 Noto Sans CJK）。

```bash
ACCESS_TOKEN=your-token FISH_API_KEY=your-key python3 server.py
# 打开 http://127.0.0.1:8765
```

## 说明

- 生成在服务器上渲染，2 分钟左右的视频约需 2-3 分钟，页面会显示状态
- 生成的视频在 `jobs/` 目录下（已 gitignore）
- 发布视频时请在简介里署名背景音乐：`Music: Kevin MacLeod (incompetech.com), CC BY 4.0`
- HyperFrames 版本锁定在 `hyperframes@0.10.46`（可用环境变量 `HYPERFRAMES_CMD` 覆盖）
