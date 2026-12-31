# CLReview V5.0.0-alpha1 实现记录

日期：2026-12-31
基线：v4.0.0（`06ea525`，选片 + XMP）
版本：`5.0.0`
范围：服务端运行时（macOS / Windows 同一套）+ 网页/Android/鸿蒙共用的客户端 UI；不做安全配对（按用户决定沿用旧 LAN 行为），不碰 HDR，不改 RAW 色彩。

## 1. 做了什么

### 服务端（`server.py`）

| 能力 | 实现 | 兼容性 |
|---|---|---|
| 状态修订号 | `STATE_REV` 单调递增；`/api/state`、SSE 快照新增 `srev` | 旧字段 `rev` 仍是 `RENDER_REV`，`/img?...&r=` 不变 |
| 事件日志 | 环形缓冲 1000 条 `(srev, event)` | 新增，旧客户端忽略 |
| SSE 续传 | 事件发 `id: <srev>`；支持 `Last-Event-ID` 与 `?since=`；缺口过大或慢客户端发 `resync` | 旧客户端照常收 `data:` |
| 慢客户端处理 | 队列满时清空该队列并投入 `resync`，不再静默丢事件 | 不影响其它客户端 |
| 有界渲染 | `RENDER_SEM = 4`，等待数计入健康指标 | 渲染结果不变，只限并发 |
| 文件稳定判定 | 新文件 size/mtime 在 `--stable-secs`（默认 0.75s）内变化则暂缓发布 | 首次全量扫描立即发布，不延迟启动 |
| 缩略图预热 | `added` 后后台渲染 360px 并广播 `preview_ready` | 新事件，旧客户端忽略；`--no-prewarm` 可关 |
| 磁盘缓存配额 | 默认 4GiB/目录，超限删最旧 `.jpg`；健康指标暴露字节数 | 不删源文件；`--disk-cache-mb` 可调 |
| 原生文件事件 | 可选 `watchfiles`（FSEvents / ReadDirectoryChangesW），失败回退轮询 | `--watch-backend auto|native|poll` |
| 健康指标 | `/api/health` 与 `/api/v5/health` 增加 `state_rev`、`clients`、`watcher`、`queues`、`cache` | 旧字段全部保留 |
| 新接口 | `/api/v5/health`、`/api/v5/state`、`/api/v5/events` | 纯增量 |

### 客户端（`static/`，网页 / Android WebView / 鸿蒙 ArkWeb 共用）

- 顶栏新增「筛选」：星级阈值（全部、★1+ … ★5）与颜色标签（任意 / 红黄绿蓝紫 / 无色），网格与查看器导航都按筛选集工作，计数显示 `已显示 / 总数`。
- 卡片左上角徽章：星级 `★` 与颜色圆点；选片后立即更新。
- 查看器新增「信息」抽屉：文件名、相机、镜头、ISO、快门、光圈、焦距、拍摄时间、方向、星级、颜色、XMP 状态；空字段自动省略。
- 收到 `resync` 自动拉取 `/api/state`；SSE 断线由浏览器带 `Last-Event-ID` 续传。
- 保留 V2/V3/V4 行为：跟随、滑动、双指缩放、热力图/直方图/高光、V4 选片与 XMP 状态显示。

## 2. 验收记录（本机）

### 单元测试

```powershell
python -m unittest discover -s tests -v
```

- **Ran 22 tests, OK (skipped=1)**。skip 是 Windows 下无法创建 symlink 的第三方用例。
- 新增 `tests/test_server_v5_runtime.py` 6 项：srev 单调与日志、快照含 srev、`?since` 补发带 id、过期 backlog 触发 resync、稳定判定先挂起后发布、磁盘配额按最旧回收。

### 原生监听 / 预热（真实进程）

`--watch-backend native`（watchfiles 1.3.0）：

```text
watcher native prewarm True
native_add_seconds 0.25 items 2
cache {memory_bytes: 9131, memory_items: 1, disk_bytes: 9131}
```

新照片 0.25s 出现在 `/api/v5/state`，缩略图已被后台预热进缓存。

### 客户端（Edge headless，390×844）

```text
CARDS_INITIAL 3
HEALTH_JS {"srev":1,"watcher":"poll","clients":1,...}
VIEWER_OPEN true
SELECTED {"rating":true,"color":true,"xmp":"仅本地保存"}
EXIF_ROWS 4
BADGE {"text":"★★★★★","dot":1}
FILTER_5STAR_CARDS 1
COUNT_TEXT 1 / 3 张
FILTER_ALL_CARDS 3
RESYNC_OK true
```

（该次客户端探测用的是 `--watch-backend` 默认 auto 且当时未装 watchfiles；装好后另测为 native，见上。）

### 兼容

- V2/V3/V4 客户端所需的 `/api/state`、`/events`、`/img`、`/raw`、`/api/meta` 全部保留；`/api/meta` 的 rating/color 与 XMP 队列未改。
- 默认预览仍 `embedded`；`cache`、`raw` 仍为显式选择；SL3 基线未动。
- 安全模型按用户要求维持旧版：不做配对/令牌，`X-CLReview-Pro` 仍只是 RAW 下载的附加头。

## 3. 已知限制

- alpha1 未做 1000 张目录 / 8 客户端 / 30 分钟长跑压测，因此不宣称具体吞吐数字。
- 事件日志仅保留最近 1000 条；离线很久的客户端会收到 `resync` 并整表刷新（预期行为）。
- 缩略图预热只做 `thumb`；`grid`/`full` 仍按需渲染，避免开机即大量解码。
- 原生监听在部分网络盘（SMB）可能不触发事件；轮询回退仍按 `--interval` 工作，可用 `--watch-backend poll` 强制。
- `raw` 预览模式不预热（每张 60MP 解码约 14s），需用户打开时按需渲染。

## 4. 下一步（V5.0.0 正式）

1. 压测与调参：1000 张目录、8 客户端、30 分钟；按实测调整 worker 数、`--interval`、缓存配额默认值。
2. 批量选片与快捷键（网格多选、1–5 直接打分、X 拒绝）。
3. Android/Harmony 客户端独立 V5 包（当前共用网页 UI，已可用）。
4. macOS `.app` 由 GitHub Actions `macos-15` 构建并验证；公证仍需 Apple 凭据。
5. 若要 Leica Look：仅在有 SL3 DNG + 官方 Look JPEG 成对样本后按 Look 训练，不提取 FOTOS LUT。
