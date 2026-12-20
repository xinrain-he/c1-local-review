# 真实相机 RAW 兼容性实测（2026-12-21）

样本目录：`D:\Desktop\test\sample`（206 个 RAW，201 个型号，11 个品牌，约 7.70 GB / 7.17 GiB）。
对应程序：**CL Review 服务端 v2.4.4**（`RENDER_REV = 9`）。本报告不包含、不复制样本照片。

## 1. 范围与方法

- 初始通知为 199 个文件（194 型号）；实测期间“RAW学习”工作区在 2026-12-21 00:00 左右补入了
  DPReview 样张并更新了 `_manifest.csv` / `_VERIFICATION.md`。最终按当前 **206 个文件（201 型号）** 全部复测，
  不修改样本目录和清单。
- 用项目自身代码逐文件检查：
  1. `server.iter_images(root, 6)` 递归扫描（默认 RAW 扩展名、隐藏文件/目录、跳过缓存目录）；
  2. `preview.embedded_jpeg()` 提取内嵌预览（JPEG span、TIFF/DNG 预览标签、CR3 HEVC）；
  3. `preview.raw_orientation()` / `orientation_for()` 与 `render()`：
     缩略图 `360px`、质量 90；大图 `2560px`、质量 90；检查解码、尺寸、空白图；
  4. `preview.camera_info()` 的容器元数据 Make/Model；
  5. 另做空文件、随机损坏、伪 SOI、截断 CR3、隐藏文件、过深目录、坏图请求后的服务恢复等容错测试。
- 逐文件结果见同目录 `raw-compatibility-2026-12-21.csv`（206 行）。

## 2. 最终回归结果

| 项目 | 结果 |
|---|---|
| 递归扫描 | **206 / 206**（`iter_images`；修 `.ori` 前漏 4 个） |
| 内嵌预览提取 | **203 / 206**：普通 JPEG span 201 + CR3 HEVC 解码 2（最终都表现为 `embedded_jpeg` 返回 JPEG） |
| Pillow 直接打开回退 | **3 / 206**（Hasselblad X1D / X1D II / X2D 100C，无可用内嵌 JPEG） |
| 缩略图 + 大图渲染 | **206 / 206 成功**，无空图（`thumb_stddev` 全部 > 3） |
| 解码方向 | 13 张按方向旋转后输出竖幅（6 或 8），其余 193 张方向 1；无 2/3/4/5/7 样本 |
| 相机元数据 | **204 / 206** 识别到型号；只有 2 个 Sigma X3F 未解析型号（品牌识别为 SIGMA） |
| 耗时（4 线程、无渲染缓存、冷取完整内嵌 JPEG） | 提取中位 34.2 ms（最大 383 ms）；缩略图中位 72.7 ms（最大 327 ms）；大图中位 612.7 ms（最大 2145 ms） |

### 按格式汇总

| 扩展名 | 数量 | 预览方式 | 备注 |
|---|---:|---|---|
| `.cr2` | 6 | 内嵌 JPEG | 全部正常 |
| `.cr3` | 21 | 内嵌 JPEG 19 + HEVC 解码 2 | EOS R8、EOS R5 Mark II 各一个 HEVC 样本，解码裁回 1620×1080 |
| `.nef` | 20 | 内嵌 JPEG | 覆盖 Z5II、Z6III、Z8、Zf、ZR、Z5IIC 等 |
| `.arw` | 35 | 内嵌 JPEG | 覆盖 α7 V、α7R VI、α9 III、α7R V 等；最小预览 1440×1080（见覆盖表） |
| `.raf` | 40 | RAF 头定位预览 | 覆盖 X-E5、X-T50、X-S20、X-T6、GFX 系列等 |
| `.rw2` | 34 | 内嵌 JPEG | 覆盖 G9 II、GH7 等 |
| `.orf` / `.ori` | 17 / 4 | 内嵌 JPEG | `.ori` 原先漏扫；现已加入默认 RAW 扩展名 |
| `.dng` | 15 | 内嵌 JPEG / TIFF 标签 | SL3、SL3-S、M EV1、SL3-P、fp 等；Leica T、TL 仅 720×480（文件本身限制） |
| `.3fr` / `.fff` | 4 / 2 | 3 个内嵌 JPEG；3 个 Pillow 回退 | X1D、X1D II 50C、X2D 100C 无可用内嵌 JPEG，回退低分辨率预览 |
| `.srw` | 6 | 内嵌 JPEG | 正常 |
| `.x3f` | 2 | 内嵌 JPEG | 正常出图；方向无信息（手动旋转），型号未解析 |

## 3. 发现的问题、原因、修复与回归

### 问题 1：Olympus / OM SYSTEM 的 `.ORI` 文件被漏扫

- 文件（相对 `sample/`）：
  - `Olympus/Olympus - E-M5 Mark II - 16bit 16bit -normal- (4-3).ORI`
  - `Olympus/Olympus - E-M1MarkIII - 16bit (4-3).ORI`
  - `OM System/OM System - OM-1 - 16bit (4-3).ORI`
  - `OM System/OM System - OM-5 Mark II - 16bit (4-3).ORI`
- 原因：`preview.RAW_EXTS` 有 `.orf` 但没有 `.ori`；扫描只按扩展名过滤。
- 修复：`.ori` 加入 `RAW_EXTS`。
- 回归：加入前首轮扫描 195/199；加入后 199/199，最终 206/206；4 个 ORI 都成功提取并渲染。

### 问题 2：两个 CR3 的预览是 HEVC，不是 JPEG

- 文件：
  - `Canon/Canon - EOS R5 Mark II - RAW (3-2).CR3`
  - `Canon/Canon - EOS R8 - 3-2.CR3`
- 现象：`embedded_jpeg()` 返回 None；界面无图。文件并非损坏，RAW 信息正常。
- 原因：预览 uuid (`eaf42b5e-1c98-4b88-b9fb-b7dc406e4d16`) 内是 `PRVW → CISZ / hvcC / colr / pixi / IMGD`；
  `IMGD` 里是 4 个 HEVC NAL（不是带 EOI 的 JPEG），原逻辑只找 JPEG。
- 修复：`_cr3_hevc_jpeg()` 解析 PRVW，按 hvcC + 4 个长度前缀 NAL 组装最小 HEIF（`hvcC`、`ispe`、`colr`、`pixi`、`iloc`、`mdat`），
  交给 `pillow-heif` 解码；把 1664×1088 编码帧裁回 PRVW 声明的可见 **1620×1080**。
  依赖加入 `requirements.txt`：`pillow-heif>=1.5,<1.9`（本机用 1.8.0 验证；1.9.0 需要 Pillow 13，避免强制升级）。
  未安装 pillow-heif 时保持原来的“无预览”，不影响其他格式。
- 回归：两个文件均得到 JPEG (1620×1080)，缩略图 (360×240)/(360×240)，大图 (1620×1080)；
  耗时约 200–280 ms（首次，含 HEVC 解码）；其余 19 个 CR3 不受影响。
- 说明：解码后的 HEVC 预览不带 EXIF 方向，方向回退到 CR3 `CMT1`（两文件均为 1）。

### 问题 3：JPEG span 扫描遇到伪 SOI 或缺少 EOI 就停止 → 只取到小缩略图

- 文件：`Sony/Sony - ILCE-6500 - 14bit 14bit compressed (3-2).ARW`
- 现象：选中 160×120 的内嵌缩略图，大图也只有 160×120。
- 原因：原 `_scan_jpegs()` 从第一个 SOI 起找 EOI；RAW 数据里出现缺少 EOI 的伪 SOI 时直接 `break`，
  漏掉后面真正的 636,581 字节预览（1616×1080）。
- 修复：`_scan_jpegs()` 遇到伪 SOI（EOI 前出现下一个 SOI）时跳到下一个 SOI 重试；不再因尾部无 EOI 直接放弃前面的候选。
- 回归：ILCE-6500 现在提取 1616×1080 JPEG；缩略图 (360×241)、大图 (1616×1080)。其余格式全量复测通过。

### 问题 4：大型 JPEG 头部含 `FF D9` 字节，被误判为 EOI → Leica SL 只取到缩略图

- 文件：`Leica/Leica - SL (Typ 601) - 14bit (3-2).DNG`
- 现象：只提取到 IFD0 的 720×480 缩略图，未用到文件内更大的预览。
- 原因：DNG 的 IFD 中实际有 1620×1080 和 6000×4000 的 JPEG；大 JPEG 头部的量化表等数据里恰好出现 `FF D9`，
  单纯搜索 EOI 得到只有 51 字节的“伪 JPEG”，验证失败后回退到 720×480。
- 修复：新增 `_tiff_preview_spans()` 解析 TIFF/EXIF IFD 链与 SubIFD：
  - `JPEGInterchangeFormat` / `JPEGInterchangeFormatLength` (0x0201 / 0x0202)；
  - 压缩方式为 JPEG (7) 的 Strip/Tile (0x0111/0x0117, 0x0144/0x0145)。
  这些精确 byte range 与字节扫描候选合并后取最大的有效 JPEG。
- 回归：Leica SL 现选中 6000×4000 内嵌 JPEG（1,413,120 字节）；缩略图 (360×240)，大图 (2560×1707)。
  全量 206 个文件复测无回归。DNG 的 1620×1080 JPEG 仍保留在候选里，但优先使用更大的有效预览。

### 问题 5：品牌/型号识别不足

- 现象：此前内嵌 JPEG EXIF 仅在 39/199 文件中带 Make/Model；其它 RAW 没有可直接显示的相机型号，项目也没有读取容器头。
- 修复：新增 `preview.camera_info(path)`，读取：
  - TIFF/DNG/ARW/NEF/CR2/ORF/ORI/SRW/RW2 等的 IFD0 Make (0x010f) / Model (0x0110)；
  - Canon CR3 的 `moov/uuid(CMT)/CMT1` TIFF IFD0；
  - Fujifilm RAF 文件头型号字段；
  - Sigma X3F：识别品牌 `SIGMA`（型号未解析）。
  `server.scan_once()` 对新加入/变化的条目写入 `make`、`model` 字段，随 `/api/state` 和 SSE 事件返回。
- 回归：206 个中 **204 个识别到型号**；2 个 X3F 只有品牌；服务端 API 正常返回额外字段，旧前端/APK 忽略即可。
- 局限：`X3F` 的型号段未实现；`camera_info` 读文件头部（最多 2MB）作尽力识别。

### 问题 6（非故障，记录局限）：Hasselblad 三个文件没有可用内嵌 JPEG

文件：
- `Hasselblad/Hasselblad - X1D - 16bit (4-3).3FR`：回退 Pillow 直接打开 TIFF 预览，1440×1080；
- `Hasselblad/Hasselblad - X1D II 50C - 16bit (4-3).fff`：1181×885；
- `Hasselblad/Hasselblad - X2D 100C - 16bit (4-3).fff`：1295×971。

原因：这些文件不包含标准 JPEG 流（X1D 无 SOI；X1D II/X2D 中扫描到的 `FF D8` 候选均无法解码成图片）；
但 Pillow 可以直接打开其中的 TIFF 预览页。因此不列为失败，仍可显示，只是全屏分辨率受限。
同目录新增的 `Hasselblad - X2D II 100C - dpreview_9470944008.3FR` 是正常的 3888×2918 内嵌 JPEG。

另：`Leica/Leica - T (Typ 701) - photographyblog_01.dng` 与 `Leica/Leica - TL - photographyblog_01.dng`
文件自身只有 720×480 内嵌预览（Pillow 直接打开也是 720×480），为样本限制。

### 问题 7（未支持记录）：Sigma X3F 的方向和型号

- `Sigma/Sigma - sd Quattro - 3-2.X3F`、`Sigma/Sigma - sd Quattro H - 3-2.X3F`：
  - 预览提取/渲染正常，但方向信息不可读（输出不旋转，必要时手动旋转）；与既有说明一致；
  - 品牌识别 `SIGMA`，型号字段为空；未解析 X3F CAM 元数据。

### 未覆盖：样本库缺失型号

样本库当前 `_missing.csv` 尚缺 **7 个型号**，没有样张，本版未实测；不将其记为通过。

## 4. 异常文件容错实测

在临时目录（不碰样本）构造：空 `.cr3`、20KB 随机 `.nef`、伪 SOI `.ARW`、截断为 20KB 的真实 R5 Mark II `.cr3`、
隐藏 `._hidden.ARW` / `.hidden_dir/` / `CaptureOne/Cache/` 内的 RAW、非图片 `.txt`、第 3 层子目录 RAW、第 7 层过深 RAW、
含空格和中文的 `.ori`。结果：

- 扫描只列出 7 个应列文件：合法 `.CR3`、中文 `.ori`、第 3 层 `.arw`、4 个损坏文件；
  隐藏文件/隐藏目录/缓存目录/`.txt`/第 7 层（超过 `--depth 6`）均被忽略；
- 4 个损坏文件渲染都抛出可预期异常（`UnidentifiedImageError`），没有卡死/崩溃；
- 通过 HTTP 实测：坏图请求返回 **500**（仅该请求失败），紧接着合法图请求 **200** 且 JPEG 正常，
  `/api/health` 仍为 200、服务继续工作；空/随机文件的 `make/model` 为空字符串。

## 5. 改动文件

- `preview.py`：`.ori`、健壮 `_scan_jpegs`、TIFF 预览 span、CR3 HEVC→HEIF 解码、`camera_info`、`RENDER_REV = 9`
- `server.py`：新/变更条目写入 `make` / `model`
- `requirements.txt`：新增 `pillow-heif>=1.5,<1.9`
- `build.ps1` / `build-macos.sh`：PyInstaller 收集 `pillow_heif`（及 `pillow_jxl`）
- `version.py`：`2.4.4`；`README.md`：更新已验证范围、限制与第三方组件说明

## 6. 许可提醒（重要）

- 样本均仅在本机本地学习，**没有复制进项目仓库或对外分发**；本报告和覆盖表只记录文件名、路径和测试结论。
- raw.pixls.us 样本大部分为 CC0；`Nikon/Nikon - 1 S2 - ...NEF` 为 **CC-BY-NC-SA**（非商业）。
- DPReview、photographyblog.com、fotopolis.pl 的样张以及桌面 `test` 原有复制样本仅为本地学习，
  许可受限/未知，不得再分发。来源与许可以样本 `_manifest.csv` 为准。

## 7. 复测工具与建议命令

仓库已加入只读审计脚本 `tools/audit_raw_samples.py`（不复制/修改样本）：

```powershell
python tools\audit_raw_samples.py --root "D:\Desktop\test\sample" `
  --csv docs\raw-coverage-latest.csv --json .tmp\raw-audit-latest.json
```

脚本会递归扫描、逐个提取/解码/渲染缩略图与大图、识别 make/model，并统计预览方式；有文件失败时退出码为 1。
本报告发布前用该脚本复跑：`recursive scan: 206; manifest: 206; not scanned: 0; ok=206 error=0;
methods={'embedded_jpeg': 203, 'pillow_direct_fallback': 3}`（4 线程约 40 秒）。

只测扫描数量也可以：

```powershell
python -c "import preview,server; server.cfg.exts=preview.RAW_EXTS; print(sum(1 for _ in server.iter_images(r'D:\Desktop\test\sample',6)))"
```

逐文件覆盖结果在 `raw-compatibility-2026-12-21.csv`：206 行，包含目标型号、识别到的 make/model、来源/许可标识、
预览方式、JPEG/缩略图/大图尺寸、字节数和方向。
