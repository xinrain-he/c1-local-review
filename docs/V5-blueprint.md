# CLReview V5 蓝图：Local-first Review Hub

日期：2026-12-31
参考：ChatGPT 分享「源码优化建议」<https://chatgpt.com/share/6b35de9c-4df0-83e8-b0a8-0fcd332d7272>
基线：CLReview v2.6.0（main）+ 已完成的 V3 Phase 0 硬化（`v3-phase0-test`，commit `4f1e96e`）

## 0. 读完分享后的判断

ChatGPT 分享里最值得保留的判断：

1. **不要推倒重写**。现有 RAW 解析、SL3 色彩、Capture One 目录识别、EXIF/ICC 是核心资产。
2. **速度与稳定性先于选片功能**：文件监听、渲染任务、缓存、SSE 慢客户端必须先可控。
3. **选片不要直接改 Capture One Catalog**；CLReview 自己保存选片结果，同名 XMP 是交换层，写入要后台队列 + 冲突保护。
4. **手机/平板（Android/Harmony）不是附属品**：缩略图优先、加载优先级、断线重连、多设备一致。
5. **安全不能只靠 `X-CLReview-Pro` 头**；需要真正的设备配对/访问令牌，但必须给旧客户端留兼容模式。

它只实际落了 Stage 0 的四项硬化。分享里提到的「选片源码 ZIP」只是 ChatGPT 沙箱链接，不在分享数据中，不能当作我们已经拿到的代码。其 Stage 0 的 `server.py` 我们也发现并修复了一个真实 bug：mtime_ns 先被覆盖再比较，同大小、仅子秒 mtime 变化会漏检 `updated`。

**V5 定位**：不是把 ChatGPT 的「3.0」阶段表照搬成新代码，而是在 v2.6.0 的验证资产上做一次产品代际升级：

> **CLReview V5 = 本地优先的专业联机审片中枢**  
> Mac/Windows 服务端负责索引、RAW/色彩、缓存和事件；Android/Harmony 客户端负责浏览、筛选、选片和现场协作。

## 1. V5 的范围（先做“现场闭环”，不做大而全）

### 必做（V5.0）

- **服务端运行时**：有界 HTTP/渲染任务、单写者状态、事件 revision、SSE 断线续传。
- **双平台服务端**：macOS、Windows 同一套 Python 核心、同一 API；Windows 本地构建，macOS GitHub Actions/GitHub runner 构建。
- **文件摄取**：原生文件事件 + 低频全量 reconciliation，文件“大小/mtime 稳定”后发布；换目录、删除、重命名不丢状态。
- **预览与缓存**：保留 embedded / cache / raw 三条路径；新图后台预生成缩略图；内存 256MiB，磁盘可配置配额 + 孤儿回收；不改颜色/ICC/EXIF 输出。
- **选片**：0–5 星、颜色标签、拒绝标记（本地 source of truth）；可选 XMP 写入。先本地保存，再异步写 XMP；状态区分「本地已保存 / 待写 XMP / 已写 XMP / XMP 冲突」。
- **客户端**：现有 v2.6 网页/Android 1.5.5/Harmony 2.6.0 继续可连；V5 客户端共享一个 UI，增加选片、筛选、EXIF 面板、缩略图优先、断线恢复。
- **安全**：可选配对模式（短时配对码/二维码 → 设备 token）；默认保持 LAN 兼容模式以免打断旧客户端。RAW 原图下载有独立能力/授权。
- **可观测**：health 返回 queue depth / cache bytes / watcher backend / revision；JSONL 日志与 GUI 显示。

### 暂不做（V5.0 之外）

- HDR/增益图（用户已明确暂不考虑）、Capture One 插件、直接改 Catalog 数据库。
- FOTOS 加密 LUT 提取/打包；Leica Look 仅在有官方成对样张时按 Look 自研校准，且仅 SL3。
- 云端、账号系统、主持人/只读角色完整协同：作为 V5.x 讨论，不进入第一版。
- 推倒重写 RAW 引擎或换语言重写整个服务端。

## 2. 目标架构

```text
Android APK / Harmony ArkWeb / PWA
        │  /api/v5/*  (JSON + SSE Last-Event-ID)
        ▼
┌──────────────────── CLReview V5 Server (macOS / Windows) ────────────────────┐
│ Transport      HTTP Router │ Auth/Pairing │ SSE Streams │ Compatibility Shim   │
│ Runtime        Runtime/State(单写者, rev) │ Event Bus │ Bounded Task Scheduler │
│ Ingest         FsEventBackend(FSEvents/ReadDirectoryChangesW) + Reconciler     │
│ Domain         Folder/Item/Selection/XMP state + SQLite WAL                     │
│ Imaging        PreviewEngine(embedded/cache/raw) │ DiskCache │ MemoryCache     │
│ Observability  health metrics │ JSONL logs │ diagnostics                        │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 为什么要新运行时，而不继续在 `ThreadingHTTPServer` 上叠补丁

当前 v2.6/V3 的服务端已有缓存、单飞、watcher 等硬功夫，值得保留；但状态更新、广播、渲染线程、SSE 都在同一层附近，随着并发上量会出现：

- 无界线程（每个 HTTP/SSE 一个线程）没有总量控制；
- `clients` 集合没有独立锁，慢 SSE 客户端靠 `queue.Full` 丢弃，没有事件序号/续传；
- 渲染任务没有队列优先级、没有取消/合并策略；
- 轮询扫描在 5k 张目录上做反复 I/O；
- 状态/选片/XMP 没有版本化，XMP 写入和外部修改容易互相覆盖。

V5 保留 `preview.py` 的算法，把**协调层**重新写为：

- **Runtime 单写者**：状态变更经一个 command/事件循环，生成单调 `rev`；API 只读快照。
- **事件日志**：事件带 `id/rev`；SSE 客户端带 `Last-Event-ID` 重连，按 rev 补发/回退到 snapshot。慢客户端有独立队列上限，超限返回明确的 `resync`。
- **有界任务队列**：渲染队列（thumb/grid/full 优先级，按内容 key 合并）、XMP 写入队列（同 key 合并）、扫描引用计数；默认 worker 数可配，超载返回 429/503 而不是无限起线程。
- **HTTP 并发配额**：限制同时请求数；健康检查/静态资源走轻量路径，重渲染不占满全部槽位。
- **文件稳定性**：`added` 仅在 size/mtime 连续两次稳定后发布；收到写事件可短暂 debounce；文件在渲染时读取前再核对 size/mtime，变化则废弃本次渲染并重排。

### 2.2 文件摄取

- adapter：`watchfiles`（Rust notify 后端，maciOS FSEvents / Windows ReadDirectoryChangesW；有 wheel）或相应平台原生 API；**必须有轮询 fallback**。
- 事件仅作为“线索”，不直接把事件内容当最终清单：
  - FS event → 标记 dirty path → 有界 reconcile；
  - 周期/空闲时做全量 reconciliation，处理漏事件、休眠恢复、网络盘。
- 保持现有递归深度、RAW 扩展名、隐藏目录过滤、sorted/latest 语义。
- 新增 `watcher_backend`、`last_reconcile_at`、`pending_paths` 健康指标。
- 切换目录：显式清空内存索引；磁盘缓存按 folder hash 隔离（已有 tag 机制保留）。

### 2.3 预览与缓存

- 默认仍 `embedded`；`cache`、`raw` 保持显式选择（用户之前已确认）。
- 预览分层：
  - on `added`：优先排队缩略图（target 360），完成后 SSE `preview_ready`（新增可选事件；旧客户端忽略未知事件即可）；
  - 用户打开网格/大图再排 grid/full；同 key single-flight。
  - 支持取消/合并：同一照片多次更新只排最后一次；同一 key 的多个请求合并。
- 缓存：
  - 内存：100 图片 + 256MiB 字节双限制（V3 Phase 0 已实现）。
  - 磁盘：可配置配额（默认建议 4–8GB）、LRU 统计、孤儿 GC、损坏缓存检测后删除重排。
  - 缓存键：`id|mtime_ns|size|kind|rotate|RENDER_REV|quality|preview_source|profile`。`profile` 为未来 SL3 Look/暖冷色调等预留；默认 none，不影响 embedded/cache。
  - `/api/v5/health` 给 cache stats；GUI 显示清理按钮/占用。
- 色彩：
  - embedded 不套 SL3 +1EV，cache 原样保留 C1 ICC，raw 用当前 C1 校准；V5 不改这些事实。
  - Leica Look 仅当有 SL3 DNG + 官方 Look JPEG 成对数据时按 Look 训练；不提取 FOTOS 加密 LUT，不把 C1 ICC 当 Look。

### 2.4 选片与 XMP（专业能力核心）

- **本地选片 store 是 source of truth**：字段 `folder_id, rel, rating(0-5), label(red/yellow/green/blue/purple/none), reject(bool), op_id, updated_at, rev, xmp_state, xmp_hash`。
- API：`PATCH /api/v5/items/{id}/selection`（支持 `op_id` 幂等）、批量 `POST /api/v5/selections`。
  选择操作立即可见，不等待磁盘/XMP。
- 客户端离线队列：点击先落本地（best-effort localStorage/SQLite），重连后按 op_id 重放；服务端按修订号处理冲突。
- XMP 交换层：
  - folder 级明确开关（例如 `--write-xmp` / `--xmp-policy=off|on`），默认 off，避免意外改文件。
  - 只改 `xmp:Rating` 与 `xmp:Label`；保留其他属性；写入前备份已有 sidecar（如 `.xmp.clreview.bak`）；临时文件 + `os.replace`。
  - 外部 XMP 变化：记录上次 hash/stat；若变化则先重读解析；无法安全合并就暂停该文件并显示 `conflict`，不静默覆盖。
  - 状态显示：`saved_local` / `pending_xmp` / `written_xmp` / `xmp_conflict`；**“已写入 XMP”不等于 Capture One 已读取**。
  - 任何设置改 XMP 的 UI 都要明确提示“可能影响 Capture One/XMP 元数据”。
- V5 不直接改 Capture One Catalog/数据库；XMP 双向同步仍取决于 Capture One 的 Auto Sync Sidecar XMP 设置。
- 兼容 v2.6 的 `/api/meta` 继续存在，但不把旧客户端缺失的选片能力当成失败；V5 新 UI 用新 API。

### 2.5 安全与配对

- 默认 **legacy LAN mode**：保持 v2.6/当前客户端兼容（打开即用），但在 GUI/health 明示 LAN 可见。
- `--paired` 或设置中的配对模式：
  - 控制台/GUI 显示一次性 6 位配对码 + QR（包含主机、端口、一次性 nonce，不把长期 token 放 URL）。
  - 手机/平板用新 token 请求；服务端保存哈希；设备可命名/撤销；服务重启后按策略保留 token（可选“停止即失效”）。
  - 文件读取/SSE/元数据均要求授权；V5 客户端存储 token。
  - RAW 下载是独立 capability（Pro 或显式授权），`X-CLReview-Pro: raw-v1` 只能作为额外门，不再当作认证。
  - 老 v2.6 客户端在 paired 模式下可能不可用；这是明确取舍，默认不开启以保持兼容。
- 速率限制：配对尝试、重渲染、RAW 下载分开桶；不引入公网依赖。

### 2.6 客户端（Android + Harmony）与共享 UI

- Android/Harmony 壳继续保留原生网络/文件能力，但界面统一来自同一 `static/`（V5 UI 模块）。
- 首屏：先占位图缩略图 → 网格 → 点开全屏；不等待 2.5k 大图。
- 选片工具条：星级/颜色/拒绝、只看已选、筛选器；EXIF 抽屉（ISO/快门/光圈/焦距/镜头/时间）。
- 断线重连：`Last-Event-ID` + `rev`；重连拿增量，拿不到就快照；离线选片队列。
- 平板布局：宽屏双栏/多列；手机单栏；现有双指缩放/滑动/跟随/热力图保留。
- 发布：V5 是产品代际；服务端 5.0.0；新 Android/Harmony 客户端同代发，旧客户端仍能在 legacy 模式连接。
- 不做：Android 原生重写全部 UI、JNI LibRaw 自解码（V5 后端可 raw；客户端只显示服务端图）。

## 3. 接口与兼容

- 保留 v2.6 的全部 URL/字段语义：`/api/state`、`/api/health`、`/events`、`/img/{id}`、`/raw/{id}`、`/api/meta`。现有 Android 1.5.5 / Harmony 2.6.0 / PWA 在 legacy LAN mode 可继续用。
- 新接口 `/api/v5/*`，不侵入旧 JSON：
  - `GET /api/v5/snapshot?since=<rev>`：revision、items、folders、selection、watcher state（无事件重放时回退全量）。
  - `GET /api/v5/events?since=<rev>`：SSE，带 `id:`；`resync` 表示必须重新 snapshot。
  - `PATCH /api/v5/items/{id}/selection`、`POST /api/v5/selections/batch`。
  - `GET /api/v5/health`：版本、队列、缓存字节、watcher backend、client count、last error。
  - `POST /api/v5/pair/*`（配对模式）。
- `/api/health` 的 `version/preview/app/port/folder` 字段保持；新增字段只加不改。
- 版本策略：V5 server `5.0.0`；三个客户端的 V5 代际包同步发布；旧客户端版本保留向后兼容窗口。

## 4. 里程碑（我建议的执行顺序）

| 里程碑 | 内容 | 完成定义 |
|---|---|---|
| **M0 基础冻结** | 吸收 V3 Phase 0 硬化；模块拆分为 `core/server/image/watcher/gui`（先包装旧 `preview.py`，不重写算法）；测试跑在 CI | 旧 API 契约测试/v2.6 客户端 smoke 通过；无功能回归 |
| **M1 服务端运行时** | 单写者 Runtime/rev、SSE Last-Event-ID、有界任务/HTTP 并发、文件稳定判定、优雅关闭、health 指标 | 1000 张目录、8 客户端、连续 30 分钟不失控；事件不丢/可重连；队列有上限 |
| **M2 缓存与摄取** | `watchfiles` 事件 + 对账；thumb 预热；内存 256MiB + disk quota/GC；缓存统计 | 新 RAW→缩略图目标延迟有实测基线；缓存不超预算；漏事件最终补齐 |
| **M3 选片/XMP** | 本地 selection store、幂等 API、批量；异步 XMP 队列、备份/冲突状态 | 选片可离线重放；外部 XMP 修改不被静默覆盖；XMP 写入报告不等于 C1 同步 |
| **M4 客户端/安全** | Android/Harmony V5 UI：选片、filter、EXIF、断线恢复；配对 token；RAW 权限 | 旧 v2.6 客户端 legacy 模式兼容；新客户端配对后可用；错误提示明确 |
| **M5 交付** | Windows onedir 优先、onefile 可选；macOS `.app` 构建；签名/公证（需凭据）；现状迁移/回滚 | 两端 fresh install + 升级安装通过；版本/许可证/manifest 一致 |

**这次建议先做 M1（服务端运行时）**，因为 ChatGPT 的 Stage 1 也是这个方向，而 V3 Phase 0 已经把边界/缓存测试打好底。没有 M1，后面的选片 UI 只是叠在不可控的线程/SSE 上的功能。

### 建议首批验收数字（是目标，不是当前实测）

- 本地 SSD、1000 张混合 RAW、默认 embedded：新文件稳定后 **p95 SSE `added` ≤ 1.0s**；后台上传完成后 thumb 可用。
- 8 个客户端同时在线 + 每 5 秒新增 1 张：30 分钟无无界线程增长；queue depth 有峰值上限，超载有 429/503。
- SSE 强制断开后 5 秒内重连：无重复错位、无丢失；慢客户端被标记 `resync`，不影响其它客户端。
- 内存缓存 bytes 始终 ≤ 256MiB；磁盘缓存达到配额有 LRU/孤儿 GC；清理不删源文件。
- 旧 v2.6 客户端所有接口 smoke 100% 通过；SL3 embedded 9/9 与 raw C1 mean 2.97/worst 3.93 保持。
- 选片：离线 50 次评分后重放无丢失；外部 XMP 同时修改会被检测为冲突，不能静默覆盖。

## 5. 我能直接落地的部分与需要确认的边界

我能直接做并验证的：

- Python 模块化、Runtime/SSE/缓存/队列实现，Windows 本地测试、GitHub Actions 的 macOS build 验证。
- 现有 Windows/Linux? 无 mac 本机；macOS 实机只能在 CI/用户环境验证。签名/公证需要 Apple Developer ID 与凭据，当前没有。
- Windows/Harmony HAP/AGC 签名材料在本机；可用于测试版打包，但没有在真实设备上跑压力。
- 若选片接 Capture One 同步，必须有真实 Capture One Session/Catalog 的测试样本；只能验证 XMP 结构与幂等，不能替用户承诺 C1 一定读取。

需要用户决定的：

1. V5 的“选片同步”是否作为 V5.0 必做？我建议是本地选片必做、XMP 写入默认关 + 可选开。
2. 安全默认：保持 LAN 兼容无配对（我建议），还是 V5 默认配对（会要求客户端升级）？
3. V5 是否接受“服务端运行时重写 + 旧 API 兼容层”的路线（不推倒 RAW/预览算法）？
4. 是否有实际 Capture One Session 可用于 XMP 冲突/自动同步验收？

## 6. 不做 / 风险

- 不做 HDR、不用 FOTOS 加密 LUT、不将 `X-CLReview-Pro` 头宣称认证、不直接写 Catalog。
- 不把 v2.6/V3 的 1EV SL3 raw 基线推广到其它机型或相机 Look。
- 不在 V5.0 承诺多主持人/角色协作与联网远程访问；先做可靠局域网。
- 风险最大的是并发/事件重构与 watcher 跨平台差异，因此先做 M1 并留下旧 API 兼容层与可回退开关。模块化也采用“薄包装旧引擎”的渐进方式，而不是一次重写 `preview.py`。
