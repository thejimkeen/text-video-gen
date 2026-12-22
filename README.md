# 言象 InkFrame（video.chizon.ai）

![言象 InkFrame](assets/logo.png)

> 落笔成章，抬眼成片。Where ink meets motion.

言成象：把一段文字变成一支动效视频。创作方式是**分镜确认制**：
交文本 MD 和图片 link → 系统切分生成分镜脚本 → 人在网页上改行确认 → 进队列渲染 → 成片存对象存储、链接播放下载。

确认这道门在渲染之前：错在分镜表上改一行是几秒钟，错在成片上是整片重来。
每一幕用什么动效实现，都从已验证的动效词表里选名字、填数字参数，不靠猜。

线上地址：https://video-v6.chizon.ai （与 v5 的 video.chizon.ai 并行，验证后切换）

## 功能

- **分镜编辑页**（三步向导）：输入文本与素材 → 分镜表逐幕编辑（旁白、画面文案、动效、参数、素材、转场），验证门实时标红 → 确认提交、看进度、页面内播放下载。
- **文本切分生成分镜**：配 LLM 时用模型切分定呈现；没配走规则切分（段落/句号切分、数字句用数字滚动、首幕逐字弹跳、结尾盖章砸入）。页面标明走的哪条路径，生成结果只进编辑表，不直接渲染。
- **Skia 动效引擎**：25 个参数化动效 + 4 种转场，逐帧流式编码。横版 1920×1080、竖版 1080×1920，默认 30fps。
- **旁白与字幕**：Fish Audio 8 种声音（纪实/成熟/磁性/青年男声，嘉岚/温柔/新闻/甜美女声）逐幕合成，幕时长按旁白实际长度对齐，字幕 pill 跟随；配乐低音量混音并做响度归一。
- **9 种风格**：纸面、深底、钴蓝、墨黑金、暖橙、青绿、雾紫、报纸红、海军蓝；全局选一套，每幕可单独覆盖。
- **封面片头**：cover link 或直接上传图片，合成时做成片头 1–2 秒（全屏铺满、缓慢推近、标题浮现），封面帧也用这张图；旁白从封面后开始。封底同理，link 或上传做成片尾 1–2 秒；留空默认用言象品牌封底（横版 endcard-16x9、竖版 endcard-9x16 自动选），界面可关。
- **实拍素材嵌入**：图片 link 或直接上传（POST /uploads，20MB 内，png/jpg/webp/gif），下载/解码校验后嵌入（卡片嵌入、Ken Burns 缓推等），失败报到具体哪一幕。只有卡片嵌入、Ken Burns、全屏铺底显示图片（全屏铺底：图片铺满整幕压暗、标题压上、缓慢推近，压暗程度可调）：分镜表里动效下拉标注「显示图片」，选其他动效时素材下拉禁用变灰，已选素材又换成不显示图片的动效时验证门标红拦截。分镜确认里每幕素材带缩略图预览（上传图经服务器回读、link 图直载），配图前先看清是哪张。
- **异步任务队列**：提交即返回排队位置，逐幕回写进度，关页面不丢任务；单用户限 1 个渲染中 + 2 个排队；失败保留分镜，改行一键重提；进程重启自动恢复卡住的任务。
- **对象存储**：成片、封面帧、分镜 JSON 存百度 BOS（S3 兼容），私有桶 + 预签名链接（默认 24 小时）。

## 动效词表

分镜里写动效名字加数字参数。词表外的名字直接报错并列出可用词表，不静默降级。

| 类别 | 动效 |
|---|---|
| 文字入场 | 逐字弹跳、整行滑入、淡入、盖章砸入 |
| 数据呈现 | 数字滚动、均衡器柱 |
| 图形背景 | 粒子场、旋转虚线环、形状变形、跑马灯、卡片弹入、下划线生长、斜切色块、点阵 |
| 素材嵌入 | 卡片嵌入、Ken Burns、全屏铺底 |
| 强调结尾 | 荧光笔划线、粒子爆开、定格封面、接触光晕 |
| 跟读与轮换 | 逐词跟读、滚动换词（画面文案写「前缀{}后缀」，params.words 逗号分隔） |
| 线条与焦点 | 轮廓描边（走势/箭头/圆/方/三角）、焦点转移（虚化位移再拉回清晰） |
| 转场 | 硬切、条带、分屏弯折、粗像素切割 |

新动效先跑小样验证、起名字定参数，再进词表上架。

## 架构

```
浏览器 ──> Caddy (HTTPS, video-v6.chizon.ai) ──> 127.0.0.1:8766 容器
                                                    │
        ┌───────────────────────────────────────────┤
        │ server_v6.py  页面托管 + API + 口令鉴权    │
        │ storyboard_gen.py  文本 → 分镜 JSON        │
        │ jobs.py  SQLite 任务表（原子领取、限流）   │
        │ worker.py ×2  领任务、逐幕回写进度         │
        │ engine_skia.py  参数化动效渲染             │
        │ storage.py  BOS 上传 / 预签名链接          │
        └───────────────────────────────────────────┘
```

- 8766 只绑 127.0.0.1，不开防火墙，外部一律经 Caddy 域名访问。
- 渲染 worker 默认 2 个（8 核 4GB 服务器，内存是瓶颈；单任务峰值约 490MB）。
- 实测：62 秒横版片渲染约 57 秒（1.5 核沙箱、30fps）；2 worker 并行约 1GB 内存内。

## 快速开始（使用者）

1. 打开 https://video-v6.chizon.ai ，输入口令。
2. 第一步填标题、画幅、声音、风格，正文贴文本（一段一个意思，数字写准确，画面数字以文本为准），素材填图片 link。
3. 点生成分镜，逐幕检查：旁白一句话、画面文案短、动效和参数对不对。验证门标红的先改掉。
4. 确认提交，看排队位置和逐幕进度；完成后页面内播放，可下载。
5. 哪一幕不对，改那一行重提，只重渲受影响的部分。

输入模板见《视频文本MD模板》，动效表述查《动效词表》。

## API

全部接口带口令：请求头 `X-Access-Token: <口令>`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 分镜编辑页 |
| GET | `/health` | 健康检查（ok / auth / storage 状态） |
| GET | `/motions` | 动效词表（名字、说明、参数定义） |
| POST | `/uploads` | 上传图片（base64），返回 `upload:<id>` 标识，素材与封面通用 |
| POST | `/storyboard/generate` | 文本+素材 → 分镜 JSON（只生成不渲染，响应标明切分路径） |
| POST | `/jobs` | 提交任务，返回 id 与排队位置；超限 429 |
| GET | `/jobs/{id}` | 状态、逐幕进度、分镜 |
| GET | `/jobs/{id}/result` | 成片预签名播放链接 |
| POST | `/jobs/{id}/retry` | 失败重提，可带改过的分镜 |

分镜 JSON 示例见 `storyboard.example.json`（老乡鸡案例 10 幕）。

## 部署

压缩包路线，Docker Compose：

```bash
cd /opt
tar -xzf video-v6.tar.gz
cd text-video-gen-v6
cp .env.example .env   # 填口令与 BOS、Fish、LLM 配置
docker compose up -d --build
curl -s http://127.0.0.1:8766/health
```

Caddy 加一块并 reload（证书自动签）：

```
video-v6.chizon.ai {
    reverse_proxy 127.0.0.1:8766
}
```

DNS：A 记录指向服务器 IP，DNS-only（不开代理，Caddy 直签证书）。

升级：解压新包覆盖代码（`.env`、`data/` 不动），`docker compose up -d --build`。
任务数据在 `data/` 卷里，升级不丢。

## 环境变量

全部只进服务器 `.env`，不进代码、不进仓库。

| 变量 | 说明 | 默认 |
|---|---|---|
| ACCESS_TOKEN | 访问口令，对外必填 | 空（仅本机） |
| HOST / PORT | 容器内监听 | 0.0.0.0 / 8765（compose 映射 127.0.0.1:8766） |
| WORKER_COUNT | 渲染 worker 数 | 2 |
| JOBS_DB / WORK_ROOT | 任务库与渲染临时目录 | /data/jobs.db、/data/work |
| BOS_ENDPOINT / BOS_REGION | 如 https://s3.bj.bcebos.com / bj | 空=本地存储降级 |
| BOS_BUCKET / BOS_AK / BOS_SK | 桶与凭证 | 空 |
| PRESIGN_EXPIRES | 预签名链接有效期（秒） | 86400 |
| FISH_API_KEY | Fish Audio 旁白；无则跳过旁白并在结果注明 | 空 |
| LLM_API_KEY / LLM_BASE_URL / LLM_MODEL | 分镜切分模型（OpenAI 兼容）；无则规则切分 | 空 |
| MAX_RENDERING_PER_USER / MAX_QUEUED_PER_USER | 单用户限流 | 1 / 2 |
| RENDER_TIMEOUT_FACTOR | 渲染超时 = 片长 × 倍数 | 6 |

## 文件清单

| 文件 | 作用 |
|---|---|
| gui.html | 分镜编辑页（单文件，无构建） |
| server_v6.py | 页面托管、API、口令鉴权 |
| storyboard_gen.py | 文本 → 分镜（LLM / 规则双路径） |
| motions.py | 动效词表单一数据源 |
| engine_skia.py | 参数化动效渲染引擎 |
| cinetic_fx.py | 转场实现（源自 Cinetic，MIT，文件头保留出处） |
| jobs.py / worker.py | 任务队列与渲染 worker |
| storage.py | BOS 对象存储抽象（无凭证降级本地） |
| assets/ | 配乐（Kevin MacLeod，CC BY 4.0，见 ATTRIBUTION.md）、logo.png、矢量源文件 inkframe-logo.svg / inkframe-logo-transparent.svg、favicon.ico 与 favicon-*.png、默认品牌封底 endcard-16x9.png / endcard-9x16.png |
| storyboard.example.json | 分镜示例 |
| Dockerfile / docker-compose.yml | 部署（镜像含 libegl1 等系统库与中文字体） |

## 验证状态（2026-12-21）

已真机跑通：提交、排队、worker 渲染、逐幕进度、失败保留分镜重提、BOS 上传与预签名播放、
Skia 引擎生成成片、域名 HTTPS 访问分镜编辑页、LLM 切分生成分镜。

2026-12-21 真机故障修复：LLM 把"A8 A9"填进数字滚动 target 崩掉渲染、
分镜不带每幕时长导致超时误杀。现生成端清洗畸形参数（无效 target 自动换动效）、
引擎参数统一容错加区间夹取（inf/nan 视为无效，防除零与巨大 count）、
片长估算按旁白字数对齐、超时下限 10 分钟。25 个动效畸形参数真实渲染回归
（test_adversarial.py）与队列、GUI 回归全过。
v6.7 五个新动效（逐词跟读、滚动换词、轮廓描边、焦点转移、接触光晕）
已真实渲染抽帧验证，并做成竖版样片看节奏；线上部署待确认。

待验：浏览器与手机真实交互细节、2 worker 真并发的内存与 CPU 争抢。

## 版本沿革

- v5：HyperFrames 模板渲染，video.chizon.ai，代码 server.py（保留在仓库）。
- v6：分镜确认制 + Skia 参数化动效引擎 + 异步队列 + BOS 存储，
  video-v6.chizon.ai 与 v5 并行，验证后切换。
- v6.1：Fish Audio 8 种声音、9 种风格（全局/逐幕）、封面片头、素材上传。
- v6.2：封底图片、图片动效与素材的可见性区分（下拉标注、验证门拦截）。
- v6.3：素材缩略图预览、全屏铺底（第 20 个动效）。
- v6.4：定名言象 InkFrame，slogan「落笔成章，抬眼成片。Where ink meets motion」上界面。
- v6.5：Logo 定稿（取景框 + Aqua 象头气泡 + 卷尾鼻尖 + 眼睛）。
- v6.6：横竖版默认品牌封底（留空自动用、自定义优先、界面可关）。
- v6.7：五个新动效上架（逐词跟读、滚动换词、轮廓描边、焦点转移、接触光晕），
  词表 20 → 25；LLM 切分提示词同步（并列论点用滚动换词、长句用逐词跟读）。

## 版权与署名

- 配乐 Kevin MacLeod (incompetech.com)，CC BY 4.0，发布成片需署名：
  `Music: Kevin MacLeod (incompetech.com), CC BY 4.0`
- 转场代码源自 Cinetic（Leonxlnx/cinetic，MIT）。
- 用户素材（图片 link）的版权由提供方确认；人脸、车牌需打码提前说明。
