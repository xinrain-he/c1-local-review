# CL Review（Capture Local Review）

Capture One 拍摄现场的**局域网看片服务**。不上云、不经 Capture One 渲染，直接把相机写进 RAW 里的内嵌 JPEG 推给浏览器 / 安卓。

解决的是 Capture Pilot 网页版"刷新慢"的问题：慢的根源是它每张图都让 Capture One 现场渲染全尺寸 JPEG，还带 `timestamp` 破缓存、用 base64 传输。这个服务把这三件事全部绕开。

> **V5.0.0 测试版（2027-01-01）**：在 V3 Phase 0 硬化与 V4 选片/XMP 之上，落地 V5 服务端运行时：状态修订号 `srev`、SSE `Last-Event-ID` 断线续传与 `resync`、渲染并发上限（4）与排队计数、原生文件事件（需 `pip install watchfiles`，否则自动回退轮询）、新图落盘稳定判定（`--stable-secs`）、缩略图后台预热、磁盘缓存配额与孤儿回收、`/api/health` 运行指标。默认仍是 embedded、XMP 写入默认关闭；不改 RAW/ICC/EXIF 输出。见 [docs/V5-blueprint.md](docs/V5-blueprint.md)、[docs/v4-selection-xmp-notes.md](docs/v4-selection-xmp-notes.md)。

> **5.0.1 服务端补丁**：状态目录不可写时回退到可写位置（Windows `%LOCALAPPDATA%`/临时目录、macOS Application Support），`/api/meta` 异常不再静默断连；XMP 写入兼容 Capture One 的元素写法（`<xmp:Rating>`），不再产生属性+元素重复 Rating。详见 [docs/v5.0.1-notes.md](docs/v5.0.1-notes.md)。

## 快速开始

### 图形界面

```powershell
python gui.py
```

或双击 `CLReview-v<版本>.exe`（免安装 Python）。

界面里选文件夹、设端口，点 **▶ 启动**，下面会显示手机可访问的局域网地址；
点 **打开浏览器** / **复制地址** 把手机接上。日志实时滚动，关窗口自动停服务。

![控制面板](shot-gui.png)

### 命令行

```powershell
python server.py --folder "D:\Shoot\2026-12-11\Capture" --port 6866
```

打包后的程序也支持无界面模式：

```powershell
CLReview-v<版本>.exe --serve --folder "D:\Shoot\Capture" --port 6866
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--folder` | 必填 | 要监听的文件夹或 Capture One 目录包 |
| `--port` | 6866 | 端口 |
| `--host` | 0.0.0.0 | 绑定地址，局域网访问必须 0.0.0.0 |
| `--interval` | 0.5 | 目录扫描间隔（秒） |
| `--depth` | 6 | 递归扫描的最大层数 |
| `--quality` | 90 | JPEG 输出质量（界面已隐藏该项，固定 90；命令行可显式覆盖） |
| `--all-images` | 关 | 连 JPG/TIFF/PNG 一起列出（默认只列相机 RAW） |
| `--data` | `~/.c1-local-review` | 本地状态（已看/已见等）存储位置 |

## 自动找会话（不用插件）

点 **自动检测**：扫描系统的"图片 / 文档 / 桌面"（Windows 从注册表读真实位置，
所以照片放在 D 盘也能找到），按以下顺序判断：

| 情况 | 判断依据 | 结果 |
|---|---|---|
| **正在拍摄**（15 分钟内落盘） | 最新图片所在目录 | 那个目录 |
| **打开着的 Session / Catalog** | 最近 2 小时被写过的文档，按**数据库修改时间**排序（越近越优先），并列时看最新图片时间 | 会话的 `Capture/`；目录的整个包 |
| 只有一个旧文档 | 最新的 `*.cosessiondb` / `*.cocatalogdb` | 同上 |
| 都判断不出来 | 最近 30 天内最新图片目录 | 那个目录；再不行留空，手动选 |

> 以前按"图片数量"排序，结果是：一个 5000 张的旧 Catalog 会压过你刚开的新会话。
> 现在按"Capture One 最近写了哪个数据库"判断，那个才是你正在用的文档。
> 日志里会写明来源，例如 `自动检测: D:\Shoot\Capture（会话（2 个活跃文档））`。

第三层是为"目录拍摄"准备的：Catalog 默认把联机拍摄的文件放在目录包内部，
一旦你改过存储位置（引用式工作流，文件放在 `D:\Pictures\test` 这种外部目录），
数据库里就没有可直接读的路径，所以改成**看哪里正在落盘**。

勾上 **跟随当前会话**：运行中每 2.5 秒检查一次，换了会话或落盘目录就自动切换并重启服务。
该项**默认关闭**（升级后旧设置里的开启状态也不再沿用）。
勾上 **启动时自动运行** 且文件夹为空时，启动后先自动检测，再直接开服务。

服务端**递归扫描子目录**（默认 6 层），因为 Catalog 的导入结构是
`Originals/<年>/<月>/<日>/<批次>/`，只扫一层会漏掉。

## 打包（Windows）

```powershell
.\build.ps1
```

版本号只有一个来源：[version.py](version.py)。脚本读它，输出两个带版本号的产物：

| 文件 | 说明 |
|---|---|
| `dist\CLReview-v<版本>.exe` | 单文件，双击即用；启动时解压到 `%TEMP%` |
| `dist\CLReview-v<版本>-portable\` + `.zip` | 免解压目录版，**不写 TEMP、不复制自身**，受限电脑优先用这个 |

**每个新版本的文件名都带版本号。**

## macOS（Apple Silicon / M2）

**PyInstaller 不能交叉编译**，`.app` 必须在 Mac 上生成（Windows 上打不出来）。

```bash
xcode-select --install        # 只需一次
./build-macos.sh
```

脚本会建虚拟环境、装 `requirements.txt`（含 rawpy/LibRaw）、PyInstaller，并收集 `rawpy`，产出
`dist/CLReview-v<版本>.app` 和 `dist/CLReview-v<版本>-macos-arm64.zip`。

服务端-only（不打开 GUI）在 macOS 上的 raw 自解码入口：

```bash
dist/CLReview-v5.0.0.app/Contents/MacOS/CLReview-v5.0.0 --serve \
  --folder "/Volumes/Photos/拍摄目录" --preview raw
```
默认仍是 `embedded`（机内嵌 JPEG）；`--preview raw` 是可选 SL3 专项 LibRaw/rawpy 自解码（约 14s/60MP）。

前置条件：

- macOS 12 或更新
- Python 3.9+（python.org 的 universal2 安装包，或 Homebrew 的 arm64 Python）
- 用 Homebrew Python 时先装 tkinter：`brew install python-tk`
- 确认架构：`python3 -c "import platform; print(platform.machine())"` 要输出 `arm64`

首次打开会被 Gatekeeper 拦一次：右键 → 打开，或
`xattr -dr com.apple.quarantine /Applications/CLReview-v<版本>.app`。
系统问"是否允许接受传入网络连接"时选**允许**，否则手机连不上。

也可以用 `.github/workflows/build-macos.yml` 在 GitHub 的 `macos-15`（Apple Silicon）
上构建，推 `v*` 标签即可下载产物。

> 未签名/公证的 app 在别人机器上仍会被拦。对外分发需要 Apple Developer ID + 公证。

## 预览来源

默认使用**相机写进 RAW 的内嵌 JPEG**（颜色就是相机渲染，最快，不依赖 Capture One）。
GUI 固定 `embedded`；CLI `--preview` 默认 `embedded`。另有一个**显式开启的实验性 RAW 自解码**：

```powershell
CLReview-v5.0.0.exe --serve --folder "D:\拍摄目录" --preview raw
```

`--preview raw` 走 rawpy 0.28.0 / LibRaw 0.22.2 线性 16 位解码（相机 WB、`no_auto_bright=1`、`gamma=(1,1)`、sRGB），
目前**只为 Leica SL3 做了 C1 成片校准**（精确匹配 make 含 LEICA 且 model = `LEICA SL3`）：+1.00 EV、
contrast 0.33 的二次采样 LUT 预映射，再走默认 shoulder / saturation 1.10 / sRGB / contrast 1.08；自动曝光固定 0 EV。
**这套基线不会套到 embedded 或 cache 上**。9 张 SL3 对 C1 JPG 的平均 MAE 2.97、最差 3.93（512 长边比较；阈值 <5）。
raw 模式首张较慢（约 14 秒/60 MP，之后同一尺寸走缓存）；不想用 raw 时保持默认 `embedded` 即可，`cache` 仍是 C1 代理路径。

> Nikon 的 HE / HE*（Zf、Z8、Z9 的“高效压缩”）只嵌了 160×120 缩略图，
> 这类文件会很小；想根本解决，请在相机里改用“无损压缩”。

> 源码提醒：`preview.PREVIEW_MODE` 的模块级默认值是 `cache`（直接 import `preview` 调 `render()` 会优先 `.cop`，并保留其 ICC）；但 CL 的程序入口会显式覆盖：CLI `--preview` 默认 `embedded`，GUI 固定传入 `embedded`。只有显式 `--preview cache` 才走 Capture One 代理——它是 C1 调整后的代理，不是 RAW 自解码；`embedded` 是相机 RAW 里内嵌的 JPEG，不套任何自解码曝光基线/颜色曲线。

## 功能

- 新文件进目录后约 0.5 秒出现在页面（SSE 推送，不用刷新）
- 直出预览：抽取 RAW 内嵌 JPEG，单张几十毫秒，**不受 Capture One 渲染速度限制**
- **默认只显示相机 RAW**（DNG / CR3 / ARW / RW2 / NEF / RAF / ORF / PEF …），
  JPG、TIFF、PNG 不列出；需要时取消勾选"只显示 RAW"，或命令行加 `--all-images`
- 递归扫描子目录（默认 6 层），Catalog 的 `Originals/年/月/日/批次/` 也能读到
- **自动忽略隐藏文件**：macOS 在移动硬盘上生成的 AppleDouble 资源文件 `._xxxxx.ARW` / `._xxxxx.JPG`、
  `.DS_Store`、`__MACOSX` 等不会出现在列表里（提示：这些是 macOS 的资源分叉文件，不是照片）
- **已验证的 RAW**（v2.4.4–v2.4.7，用 206 个真实样本 / 11 个品牌 / 201 个型号 / 约 7.17GB 实测）：
  Sony ARW、Canon CR2/CR3、Nikon NEF、Fujifilm RAF、Panasonic RW2、Olympus/OM System ORF/ORI、DNG、
  Leica、Hasselblad 3FR/FFF、Samsung SRW、Sigma X3F；`.ORI` 也加入默认 RAW 扫描
  - **CR3 HEVC/HDR 预览**：部分新机（如 EOS R8、EOS R5 Mark II 的某些 RAW）的 `PRVW` 不是 JPEG 而是
    `hvcC + IMGD` HEVC；v2.4.4 用 pillow-heif 解码并裁回可见的 1620×1080（此前无预览）
  - TIFF/DNG 预览优先读 `JPEGInterchangeFormat`/JPEG strip 元数据；修复了大型 JPEG 头里出现 `FF D9`
    导致 Leica SL 只取 720×480 缩略图的问题（现取到 6000×4000 内嵌 JPEG）
  - `GET /api/state` 的每项含 `make` / `model`（204/206 有型号；X3F 仅识别 `SIGMA`，型号未解析），以及
    **v2.4.6 新增拍摄参数**（v2.4.7 补 Panasonic RW2 ISO）：`iso`（ISO 整数）、`shutter_s`（快门秒，浮点）、`aperture`（光圈 F 值）、
    `focal_mm`（焦距 mm）、`lens`（镜头型号）、`taken_at`（相机本地时间 ISO 格式、无时区）、
    `orientation`（1–8；X3F 无方向信息为 `null`，预览按 1 处理）；未知/占位值统一 `null`
    - 实测 206：`make` 206、`model` 204、`iso` 203、`shutter_s` 204、`aperture` 198、`focal_mm` 198、
      `lens` 169、`taken_at` 204、`orientation` 204；Panasonic RW2 的 ISO 用私有 IFD0 标签 0x0017/0x0037 回退补齐；字段来源和缺失边界见专项报告
  - **颜色（v2.4.6）**：内嵌预览带 RGB ICC（sRGB / Adobe RGB / Display P3 等）时，缩略图和大图**原样保留 ICC**；
    无 ICC（当前 206 个真实样本全部无 ICC、全部 RGB）按 sRGB 处理，输出不带 ICC。重编码改用 **4:4:4（subsampling=0）**
    避免二次色度损失；实测全量均值 ΔE76 从缩略图 2.83→**2.11**、大图 1.49→**1.07**，体积平均 +25.2% / +21.4%。
    `RENDER_REV = 10` 自动让旧缓存失效。HDR HEVC 预览由 pillow-heif 转 8bit RGB，输出按 sRGB、无 ICC
    - 颜色/EXIF 专项报告：`docs/color-exif-2026-12-23.md`；206 行新覆盖表：`docs/raw-metadata-2026-12-23.csv`
  - 详细 RAW 兼容性报告与覆盖表：`docs/raw-compatibility-2026-12-21.md` / `.csv`（样本本身不随仓库分发）
- 复测脚本：`python tools\audit_raw_samples.py --root <样本根目录>`（只读扫描、提取、方向、缩略/大图、ICC、元数据，失败返回非零）
- SL3 DNG 隔离回归：`python tools\verify_sl3_dng.py --samples D:\Desktop\test\SL3\1`（原 9 张 SL3+C1 样本现在在 `SL3\1`；复制 9 个唯一 DNG 到无 `CaptureOne/`/C1 JPG 的临时目录，核对内嵌 9520×6336 → 方向 8 后 6336×9520、metadata、cache 代理 ICC 536 vs embedded ICC 0）
- SL3 稳定性评估（2026-12-29，不改基线）：`python tools\evaluate_sl3_stability.py --samples D:\Desktop\test\SL3`（旧 9 张 C1 + `SL3\2` 新增 5 张 SL3；8 张 DNG 中另有 3 张非 SL3 会被跳过；新 5 张无 C1 参考，只能量 raw↔机内 JPEG）
- 网格 / 全屏 / 双指缩放 / 滚轮缩放 / 双击缩放
- **触屏手势**：大图**左右滑动切上一张/下一张**；放大后单指拖动平移、双指捏合缩放。左右方向键和两侧箭头切图已取消
- **曝光辅助**（全屏底部按键）：**亮度**直方图、**RGB** 直方图、**热力图**（按亮度着色的伪彩色，蓝暗红亮）、**高光**警告（亮度 > 250 的区域红色闪烁）；快捷键 `H` / `R` / `T` / `C`
  - 打开**热力图**（`T`）时同步显示颜色—亮度图例，标出 **0 / 64 / 128 / 192 / 255**；标尺与热力图使用同一张 LUT。
    与直方图同时打开时，竖屏上下排列、横屏并排，不遮挡图例或直方图
  - v2.4.5 新增（安卓客户端 v1.5.1 同步内置）；服务端旧版配合新版 APK 时也显示图例
- **列表缩略图优化**（v2.3.4）：网格改用 360px 缩略图（比之前的 1200px 小约 5–8 倍）
- **磁盘缓存（v2.4.2+）**：列表图（360px）和大图（2560px）渲染后都缓存到
  `~/.c1-local-review/imgcache/<文件夹哈希>/`，多客户端/多次查看共享；
  同一张图同尺寸被多个客户端同时请求时会合并为一次渲染（单飞锁），避免重复解码
- **缓存保留与清理（v2.4.3）**：
  - 磁盘缓存**跨运行保留**，启动时不再清空；程序**退出时会询问是否清空缓存**，可选保留或清空
  - 界面有 **清空缓存** 按钮可手动清空
  - 缓存键包含文件 mtime/size/`RENDER_REV`/JPEG 质量；只升级程序版本不会让缓存失效，
    改动渲染逻辑并提升 `RENDER_REV` 后旧缓存自动不再命中（可清空回收）
  - 内存缓存按最近使用顺序保留最近 **100 张图**（含大图/缩略图变体，LRU）
- 大图仍按需加载 2560px；JPEG 默认质量 90
- **方向修正**：内嵌 JPEG 的 EXIF 方向优先，没有就用 RAW 的方向（0x0112）；
  Canon CR3 从 `moov/uuid/CMT1` 的 TIFF IFD0 读取（R5 Mark II 的 `.cr3` 方向 8 已验证）；
  HEVC CR3 解码出的预览没有 EXIF，同样回退到 CMT1；两种预览模式走同一套规则
- **方向**：只跟随拍摄的 EXIF 方向自动转正。手动旋转按钮 `↺` / `↻`、键盘 `[` `]` 和旧的手动旋转记录已移除/不再生效，适合配合 XC 联机拍摄跟随相机角度
- 按名称或时间排序
- **跟随模式**：点亮「跟随」胶囊即可（只切换点亮状态，不再显示「跟随中」文字），自动切到最新拍摄的那张；手动打开旧图会自动熄灭，再点亮就跳回最新并继续跟随。**跟随中若当前文件被删除，不跳回列表**：保持查看器并切到剩余最新一张（没有剩余也留在查看器）；非跟随模式删除当前文件仍回列表
- **开机自启**：勾选后写入 `HKCU\...\Run`，取消勾选即移除；启动后按"自动开服务"直接开拍
- 记住窗口位置和大小
- PWA，可安装到安卓桌面

## 安卓客户端的界面已内置（v1.2.0 起）

APK 自带整套网页界面（`assets/web/`，由构建脚本从 `static/` 复制）。
v1.4.0 起打开时由原生直接构造完整页面（内联 CSS/JS）并通过
`loadDataWithBaseURL(服务端地址, …)` 加载，页面来源固定在 APK 内，
`/api/*`、`/img/*`、`/events` 仍发往服务端（同源）。

- **界面/交互更新只需升级 APK**，服务端不用跟着重编（v2.2.0 / v2.3.0 / v2.3.1 均可配合使用）
- 即使旧服务端的首页/JS/CSS 是旧版本（甚至缺失）也不会影响 APK 显示新功能
- 服务端升级只影响数据能力（解码、切图、扫描、端口），已发布 APK 不受影响
- 改界面流程：更新 `static/` → 运行 `build-clients.ps1`（Android 普通/Pro + 鸿蒙普通版一起重建）→ 安装新客户端
- 浏览器 / iPad PWA 仍读取服务端页面，界面更新仍需升级服务端
- v1.5.0（CL Review）起，横屏 / 宽屏时底部工具栏变成 44px 高的独立底栏，
  图片区域自动让出底栏高度，按键不再压在照片上
- **v1.5.2 / 服务端 v2.4.8**：顶栏「刷新」右侧新增「服务器」胶囊（仅 APK 的 `C1Host` 原生桥存在时显示），
  点击回到「选择服务器」页面；移除原来覆盖在刷新上的半透明齿轮悬浮按钮。浏览器 / PWA 不显示该按钮。
- **v1.5.3 / 服务端 v2.4.9**：
  - **只查看，不下载图片**：网页和普通 APK 禁止长按/右键/拖拽保存图片、禁止选区与 `Ctrl/Cmd+S`；
    APK WebView 额外关闭长按菜单、缓存并拦截网页下载。图片请求 `/img/...` 响应改为 `private, no-store`，
    WebView 关闭图片磁盘缓存并在切换/退出时清理；服务端渲染缓存仍在用户隐藏目录中（Windows/macOS 设置隐藏属性）。
    说明：这是界面/客户端层面限制，不能阻止截图、开发者工具或抓包；不具备 DRM 强度。
  - **高规格版 APK（`CL Review Pro`，文件名 `CLReview-v1.5.3-Pro.apk`）**：查看器底部多一个「下载 RAW」胶囊，
    用 Android `DownloadManager` 下载当前照片对应的原始 RAW（保存到 `Downloads/CLReview/`）。请求走独立
    `GET /raw/<id>`，服务端要求 `X-CLReview-Pro: raw-v1` 且流式返回原文件（`application/octet-stream` +
    `Content-Disposition: attachment`，支持单段 Range 断点续传）；没有该请求头的 `/raw` 请求返回 403。
    高规格版与普通版同包名同签名，只能装其一；**RAW 下载需要服务端 v2.4.9+**。该请求头是可被伪造的客户端能力门，
    不是账号/密码级权限。构建：`android\build-apk.ps1`（普通）或 `android\build-apk.ps1 -Pro`。
- **v1.5.4 / 服务端 v2.5.0**：跟随中删除当前文件不跳列表（切到剩余最新或保持查看器）；跟随胶囊仅点亮、不显示「跟随中」；移除手动旋转（含旧旋转记录），只按拍摄 EXIF 方向
- **v1.5.5 / 服务端 v2.5.1**：纠正上一版误取消的左右滑动——**触摸左右滑动切图恢复**；左右方向键与两侧箭头仍取消
- **服务端 v2.6.0（2026-12-28）**：新增可选 `--preview raw` SL3 专项 LibRaw/rawpy 自解码（+1.00 EV / contrast 0.33，9 张 C1 MAE 均值 2.97 / 最差 3.93）；默认 embedded 与 `cache` 的 C1 代理路径不变，raw 缓存与 embedded/cache 分开
- 程序显示名统一为 **CL Review（Capture Local Review）**；内部包名 `com.c1review`、
  API 标识 `c1-local-review`、数据目录 `~/.c1-local-review` 等保持不变，旧版设置与 APK 可继续覆盖升级
- v1.3.0 起按系统状态栏 / 导航栏真实安全区留白（全面屏顶部不再压状态栏，底部按键不会再被导航条挡住）；
  查看器功能键分两组居中排列：曝光分析（亮度 / RGB / 热力图）+ 浏览（跟随），
  暗色半透明底在亮画面上也清晰可辨

## 鸿蒙客户端（ArkUI + ArkWeb，v5.0.0）

独立工程在 [`harmony/`](harmony/)，`bundleName` 为 **`com.CLReview.hmos`**，复用同一份 `static/` 界面（构建时打进 rawfile）。

- **普通版** `dist/CLReview-Harmony-v5.0.0-unsigned.hap`（CL Review）：只读，图片不可下载/保存
- 按用户决定，鸿蒙不做 Pro 版（Android Pro 版保留，见上文）
- 原生 ArkUI 连接页填写 IP/端口；连接后 ArkWeb 用 `loadData` + 服务端 origin 加载内联的打包界面，不依赖服务端静态页面版本
- `network_config.json` 放行 ArkWeb / Network Kit 明文 HTTP；ArkWeb 禁止长按菜单、不缓存图片；共享 `static` 的禁保存逻辑同样生效
- 默认产出 **unsigned HAP**；本机有发布证书/Profile 时 `-Signed` 产出 **signed HAP**，详见 [harmony/README.md](harmony/README.md)
- AGC 上传用 **Release App Pack 必须签 `.app` 容器**：`dist/CLReview-Harmony-v<版本>-release-signed.app`（`harmony\build-app.ps1 -Signed`；未签名 `.app` 会被 AGC 判 991）。2.4.9 包已在 AGC `仅测试` 验证合法性 `已达标`；2.6.0 新 signed 包待上传/自检。应用身份固定 `com.CLReview.hmos`，包文件名跟随项目 `CLReview` 与 `version.py` 版本
- 另配有正式 **1024 分层图标**和 AGC 用 1024 / 216 图标（`harmony/agc-assets/`，预览 `harmony/icon-preview.png`）；本机已有华为发布证书/发布 Profile，签名材料在本地 `harmony/signing/`（已 gitignore）
- 当前尚未接真机测试；连接页仅手动 IP/端口，还没有 Android 版的局域网自动扫描

**以后每次生成客户端**：运行 `powershell -ExecutionPolicy Bypass -File .\build-clients.ps1`，会同时构建 Android 普通版、Android Pro、鸿蒙普通版（带本地签名配置时含 signed HAP，以及 Release `.app` 上传包）。只重建鸿蒙 HAP 可用 `.\harmony\build-hap.ps1`，只重建 `.app` 可用 `.\harmony\build-app.ps1`；只重建 Android 可用 `.\android\build-apk.ps1`（加 `-Pro` 为高规格版）。版本号统一读 `version.py`。

## 为什么不做成 Capture One 插件

Capture One 确实有[开发者门户和插件 SDK](https://www.captureone.com/en/partnerships/developer)，但它的插件是**文件进、文件出**型：
插件在导出或导入时拿到一批文件路径，处理完回报状态。它**拿不到当前会话路径、拿不到目录树、
拿不到选中的图，也给不了自己的窗口**。所以"插件自动指定拍摄文件夹"这件事，插件接口本身做不到。

反过来看，这件事根本不需要插件：Session 是带 `*.cosessiondb` 的文件夹，Catalog 是带
`*.cocatalogdb` 的目录包，Capture One 工作时会不断更新它们。读文件系统比插件更稳：
不依赖未公开 SDK、不用申请、不会随版本失效。

## 限制（诚实版）

- **预览是直出**，不含 Capture One 的调色、裁剪。要成片效果需要另接导出流程。
- **跟随的是"最新文件"**，不是"摄影师当前选中哪张"。后者需要 Mac 上的 AppleScript 桥。
- **内嵌预览的分辨率取决于相机/文件**：Panasonic RW2 常见 1920×1440，Sony ARW 常见 1616×1080；
  Leica T / TL 的 DNG 内只有 720×480 预览（Pillow 直接打开也一样），全屏放大就到这个上限，不是程序压缩的。
- **Hasselblad 的 3FR/FFF 没有可用的标准内嵌 JPEG**（X1D、X1D II 50C、X2D 100C 三个样本）：
  会回退到 Pillow 直接打开 TIFF 中的预览帧，分别只有 1440×1080、1181×885、1295×971，画质有限；
  新增的 X2D II 100C 3FR 有 3888×2918 内嵌 JPEG 可正常取到。
- **X3F 没有可读的方向信息，只能手动**；品牌可识别为 SIGMA，型号未从 X3F 解析。
- CR3 等新容器的内嵌预览抽取是尽力而为；HEVC CR3 需要 `pillow-heif`（requirements.txt 已包含），
  未安装时会退回“无预览”，不会崩溃。样本库仍缺 7 个型号（见样本 `_missing.csv`），未在本版实测。
- 单机服务，适合一个拍摄现场；不做多机同步。
- macOS 版未签名，首次打开需要手动放行。

## 与 Live for Studio 的差距

| 功能 | 本服务 | Live for Studio |
|---|---|---|
| 局域网、不上云 | ✅ | ✅ |
| 推送式、无需刷新 | ✅ | ✅ |
| 网格/全屏/缩放 | ✅ | ✅ |
| 跟随最新拍摄 | ✅ | ✅ |
| 跟随摄影师当前选中 | ❌（需 Mac 桥） | ✅ |
| 带调色的成片预览 | ❌（直出） | ✅ |
| 评分回写 Capture One | ❌（Windows） | ✅ |
| 平台 | Windows / macOS / 任意浏览器 | iPad |

## 接 Capture One 的方式

**Session**：`--folder` 指向该 Session 的 `Capture` 子目录。

```
2026-12-11_Shoot/
  Capture/     ← 监听这里
  Selects/
  Output/
  Trash/
```

**Catalog**：直接指向目录包本身（`名字.cocatalog` 所在的文件夹）。

- 默认联机位置：文件在包内 `Capture/`
- 导入的照片：文件在包内 `Originals/<年>/<月>/<日>/<批次>/`
- 引用式工作流：文件在你指定的外部目录，靠"最近落盘"判断

服务递归扫描，所以指向目录包即可覆盖以上所有位置。

## 故障排查

### 提示需要以管理员身份运行

v1.0.2 起服务与界面跑在**同一进程**，不再复制自身（杀软最容易误判的行为），也避免写 `%TEMP%` 解压。
若仍然必须管理员才能启动，通常是：

1. **文件夹权限**：当前用户对拍摄目录没有读取权限。程序会直接弹窗说明。
2. **杀软拦截**：换 `-portable` 目录版，并把整个目录加入白名单。

点 **打开日志**：日志记录是否管理员、exe 路径、文件夹、端口、启动结果。

### Defender / SmartScreen 拦了一下

程序没有代码签名，Windows 会当成“未知来源”。分两种情况：

| 现象 | 原因 | 处理 |
|---|---|---|
| 第一次运行弹“Windows 已保护你的电脑” | SmartScreen，未签名 | 点“更多信息 → 仍要运行”，或右键 exe → 属性 → 解除锁定 |
| 每次启动都卡几秒、风扇转 | 单文件版解压到 TEMP，Defender 实时扫描 34 MB | 用 **portable 目录版**，或加排除项（见下） |
| 直接报毒/删文件 | 启发式误报（PyInstaller 常见） | 加排除项 + 向微软提交误报 |

**加排除项**（管理员 PowerShell，一次即可）：

```powershell
cd c1-local-review\tools
.\add-defender-exclusion.ps1
```

它会把程序目录、`%TEMP%\C1LocalReview`、`%LOCALAPPDATA%\C1LocalReview` 加入 Defender 排除列表。
撤销加 `-Remove`。

**根治**只能做代码签名：买一张代码签名证书（OV/EV），用 `signtool` 签 exe，
SmartScreen 立刻不再提示，杀软误报也会大幅减少。这一步需要证书，我没法代做。

如果确实被报毒，可以在 https://www.microsoft.com/en-us/wdsi/filesubmission
提交文件申诉，通常几天内会解除误报。

### 手机能连上，别的设备打不开

几乎都是 **Windows 防火墙拦了入站连接**，而不是程序没启动。判断方法：

- 本机浏览器打开 `http://127.0.0.1:6866` 正常，但手机打开 `http://192.168.x.x:6866` 转圈 → 防火墙
- 以管理员身份运行就正常 → 也是防火墙（管理员运行时系统会弹“允许访问”）

用管理员 PowerShell 放行一次：

```powershell
cd c1-local-review\tools
.\add-firewall-rule.ps1 -Port 6866
```

撤销：`.\add-firewall-rule.ps1 -Remove`。

注意：脚本只对 **专用(Private)/域(Domain)** 网络放行。如果你的 Wi-Fi 被识别成
“公用(Public)”，需要在「设置 → 网络和 Internet → 属性」里改成专用，否则仍然连不上。

### 升级后画面还是旧的

图片 URL 里带了**渲染版本号**（`r=`），服务端换了渲染逻辑，URL 就变，浏览器不会再用旧缓存。
页面右上角还有 **刷新** 按钮；Service Worker 也改成了网络优先，升级后打开就是新版。

如果仍看到旧图，先点刷新；还不行就用 `Ctrl+F5`（手机上是清站点数据）。

> **v2.3.2 修复**：v2.3.1 及之前 `app.js`/`style.css` 被浏览器缓存 1 小时而 `index.html` 不缓存，
> 升级后可能出现“新按钮显示了，但点了没反应、也不点亮”（HTML 是新的、JS 还是旧的）。
> v2.3.2 起静态文件改为 `no-store`，且首页里的 JS/CSS 地址带版本号（`/app.js?v=2.3.2`），
> 不会再出现新旧混用。从旧版升级后首次打开会自然加载新 JS，无需手动清缓存。

### 放了新照片但客户端没刷新

1. 确认监听的是**目录包**（或 Session 的 `Capture`），服务递归扫描 6 层。
2. 看界面日志有没有 `[watch] +1`。有就是服务看到了，问题在预览或网络；没有就是文件不在监听范围内。
3. 客户端顶部出现红色"连接断开"提示时，服务重启后会自动重连并补拉列表。

## V4 选片评价与 Capture One XMP 同步

- 审片大图支持 0–5 星，以及无/红/黄/绿/蓝/紫颜色标签；评价先写入 CLReview 本地 JSON，再做可选 XMP 写入。
- XMP 写入默认关闭；macOS GUI 勾选「同步评价到 Capture One (XMP)」或命令行加 `--write-xmp` 才开启。
- 后台队列合并同一照片的连续修改（只写最后状态），失败最多重试 3 次，大图底部显示「仅本地保存 / XMP写入中 / XMP已写入 / XMP写入失败」。
- 只更新同名 `.xmp` 的 `xmp:Rating` 与 `xmp:Label`，保留可解析的其它属性；临时文件 + `os.replace` 原子替换。首次启用请先在测试 Session/副本验证 Capture One 的 Sidecar XMP / Load Metadata 行为。
- 不直接写 Capture One Catalog；「XMP已写入」只表示 sidecar 落盘成功，不代表 Capture One 已读取。
- 详细实现与风险见 [docs/v4-selection-xmp-notes.md](docs/v4-selection-xmp-notes.md)；V3 的 Phase 0 硬化仍在，回归汇总 [docs/v3-phase0-test-notes.md](docs/v3-phase0-test-notes.md)。

## V5 服务端运行时与客户端（5.0.0-alpha1）

**兼容策略**：V2/V3/V4 客户端与新版共用同一套 `/api/state`、`/events`、`/img`、`/raw`、`/api/meta`；所有新字段只增不改，默认预览仍是 `embedded`。旧客户端无需升级即可连接 V5 服务端。

- **状态修订号 `srev`**：每次 added / updated / removed / latest 都递增；`/api/state` 与 `/events` 快照都带 `srev`。
- **SSE 断线续传**：事件带 `id: <srev>`；浏览器自动带 `Last-Event-ID`，原生客户端可用 `/events?since=<srev>`。服务端从事件环形缓冲补发；缺口过大或慢客户端会收到 `resync`，客户端改拉全量快照。
- **有界渲染**：最多 4 个并发 RAW/JPEG 渲染，其余排队；`/api/v5/health` 的 `queues.render_waiting` 可观测。
- **文件落盘稳定判定**：新文件在 `--stable-secs`（默认 0.75s）内仍可能被写入时不发布，避免客户端打开半成品 RAW。
- **缩略图预热**：新照片加入后后台先生成 360px 缩略图（`--no-prewarm` 可关闭；`raw` 模式不预热）。
- **磁盘缓存配额**：默认每目录 4 GiB（`--disk-cache-mb`，0 为不限），超出按最旧文件回收；内存仍是 100 张 + 256 MiB。
- **原生文件事件**：安装 `watchfiles` 后自动使用 FSEvents / ReadDirectoryChangesW（`--watch-backend auto|native|poll`），失败自动回退轮询。
- **新接口**：`/api/v5/health`、`/api/v5/state`、`/api/v5/events`（旧 `/api/health` 也扩展了同样的运行指标）。
- **客户端（网页 / Android WebView / 鸿蒙 ArkWeb 共用）**：新增筛选条（星级阈值 + 颜色标签）、卡片星级/色标徽章、EXIF 信息抽屉、慢客户端自动 `resync`。V2 的 `/api/meta` 选片协议不变，V4 的 XMP 队列继续工作。
- **安全模型不变**：仍按旧版 LAN 行为，不引入配对/令牌；RAW 原图仍走 Pro 头检查。V5 明确不把 `X-Review-Pro` 头当认证。

本版为 **alpha1**：接口与指标可用，但尚未做 1000 张目录 / 多客户端长时间压测；`docs/V5-blueprint.md` 的 M2–M5 仍在后续。

## 测试与兼容回归

- `python -m unittest discover -s tests -v`：当前 **25 tests**（1 项 Windows symlink 权限相关 skip），覆盖 V3 Phase 0 硬化、V4 选片/XMP、V5 修订号/SSE 续传/稳定判定/磁盘配额、XMP 元素/属性两种写法。
- 测试覆盖：path boundary（sibling 前缀 / symlink escape）、内存缓存字节 LRU、替换与清空计数、缓存键各维度、子秒 mtime 变化、POST 64KiB 精确边界与 413、评分/色标取值校验、XMP 可选项、保留既有 XMP 属性。
- V5.0 服务端运行时已落地：渲染并发上限与排队计数、单写者状态修订号 `srev`、SSE `Last-Event-ID` 续传与慢客户端 `resync`、文件落盘稳定判定、缩略图后台预热、磁盘缓存配额/孤儿回收、可选原生文件事件（`pip install watchfiles`）、`/api/health` 运行指标。
- 已用无头浏览器实测：3 张样本 → 选中 5★/绿色 → 卡片徽章 `★★★★★` + 色点 → 「★5」筛选 1 张、计数 `1 / 3 张` → 「全部」恢复 3 张；EXIF 抽屉可打开/关闭。
- 仍未做：设备配对/令牌安全模型（按用户要求不做）、多设备主持人角色、1000 张/多客户端压测、Android/Harmony 独立 V5 包（当前共用网页 UI，走兼容模式）。路线见 [docs/V5-blueprint.md](docs/V5-blueprint.md)。

## 许可证

程序代码采用 **MIT License** 授权：Copyright (c) 2026 **乜X野R**，完整条款见 [LICENSE](LICENSE)。
你可以自由使用、修改、分发和商用，只需保留版权声明与许可证文本。

- **示例照片例外**：`samples/` 目录中的 JPG/ARW 示例文件仅用于功能测试与演示，**不随 MIT 许可证授权**，版权归原拍摄者所有。
- **第三方组件**：Pillow、pillow-jxl-plugin、pillow-heif（含 libheif/libde265 等）、PyInstaller 等依赖遵循各自许可证；再分发打包产物时请保留它们的许可声明。
- **名称与图标**：CL Review 的名称、图标不随代码许可证授予商标或品牌使用权；本项目为独立工具，与 Capture One 官方无关。
