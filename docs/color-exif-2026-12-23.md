# 颜色/ICC 与 EXIF 元数据实测（2026-12-23）

对应版本：CL Review 服务端 **v2.4.7**（`RENDER_REV = 10`；v2.4.6 的颜色/EXIF 改动 + v2.4.7 Panasonic RW2 ISO）；样本 `D:\Desktop\test\sample`：
**206 个 RAW / 201 型号 / 11 品牌 / 约 7.17GB**。样本只读，未复制进仓库。

## 1. 颜色 / ICC 结论

### 1.1 真实样张现状

- 206/206 的内嵌预览均为 **RGB**（203 个 JPEG + 3 个 Hasselblad Pillow 直读 TIFF）。
- **206/206 均无 ICC profile**（`icc_profile` 长度 0）。因此按 sRGB 处理；服务器输出不带 ICC，
  浏览器/查看器按默认 sRGB 解释（无额外转换）。
- 说明：这里的“内嵌图无 ICC”只代表这批样张；代码已支持有 ICC 的 RGB 预览，见 1.2 合成验证。

### 1.2 修复：ICC 保留 + 4:4:4 重编码

旧 `preview.render()` 在 `thumbnail()` 后保存 JPEG 时没有传 `icc_profile`，也没有指定色度采样：
- 源内嵌图带 Adobe RGB / Display P3 等 ICC 时，重新编码的缩略图/大图会**丢失 ICC**，浏览器按 sRGB 显示而偏色；
- Pillow 默认 q90 走 4:2:0，相当于再次损失色度；改为 `subsampling=0`（4:4:4）。

```python
# preview.render()（v2.4.6）
save_args = {"quality": quality, "optimize": True, "progressive": True, "subsampling": 0}
icc = getattr(im, "info", {}).get("icc_profile")
if icc:
    save_args["icc_profile"] = icc
im.save(out, "JPEG", **save_args)
```

- 合成的 sRGB / Adobe RGB / Display P3 JPEG（分别带 3144 / 560 / 536 字节 ICC），
  经**直接 JPEG 路径**和**伪 RAW 内嵌 JPEG 路径**、`360px` 与 `800px` 渲染后：
  **输出 ICC 均与输入逐字节一致**（`icc_identical = true`）。
- 用 ImageCms 将源与输出都转换为 sRGB 后，用 sRGB→Lab 计算 ΔE76：

| 测试配置 | 丢弃 ICC（旧行为，按 sRGB 显示）均值 ΔE76 / P95 | 保留 ICC + 4:4:4（现行为）均值 ΔE76 / P95 | 均值 \|ΔRGB\| 旧 → 新 |
|---|---|---|---|
| Adobe RGB · 360px | 2.685 / 8.286 | **1.689 / 5.067** | 3.832 → 2.076 |
| Adobe RGB · 800px | 2.530 / 7.853 | **1.397 / 4.058** | 3.775 → 1.828 |
| Display P3 · 360px | 2.043 / 6.721 | **1.668 / 5.031** | 2.455 → 2.035 |
| Display P3 · 800px | 1.832 / 6.164 | **1.374 / 3.969** | 2.264 → 1.787 |
| sRGB · 360px | 1.516 / 4.474 | 1.516 / 4.474（同色域） | 1.967 → 1.967 |
| sRGB · 800px | 1.256 / 3.584 | 1.256 / 3.584（同色域） | 1.736 → 1.736 |

合成测试源为 R5 Mark II 内嵌预览缩到最长边 1200，挂上 Windows 自带的三个 ICC 后保存/回读。
无 ICC 的真实 R5 II 对照：输出仍无 ICC、240×360，`icc bytes = 0`。

### 1.3 206 个真实样本的全量色差（缩放、重编码后 vs 原内嵌 JPEG）

按与 `render()` 相同的方向转正、LANCZOS 缩略、sRGB 解释；
逐图像素 mean absolute RGB + 每图抽样约 8 万像素的 ΔE76：

| 输出 | mean \|ΔRGB\|（206 均值） | mean ΔE76（206 均值 / 中位） | P95 ΔE76（每图计算的 206 均值） | 4:2:0 旧值（均值 ΔE76） |
|---|---:|---:|---:|---:|
| 缩略图 360px | 2.369 | **2.107 / 1.843** | 5.461 | 2.831 |
| 大图 2560px | 1.397 | **1.066 / 0.942** | 2.869 | 1.492 |

- 206/206 均成功比较，无失败；输入/output ICC 全为 0（符合 1.1）。
- 极值：大图 mean ΔE76 最大 2.973（X2D 100C，Pillow 直读回退）；缩略图最大 4.847（EOS M6 Mark II）。
- 色差来源：JPEG q90 重编码 + LANCZOS 缩放（缩略图更小，相对误差更大）；不是 gamma/色域误改。
  4:4:4 相对默认 4:2:0 把均值 ΔE76 降低约 25%（缩略图）/ 29%（大图）。
- **体积代价**（相对 4:2:0 的 v2.4.5 输出，206 样本平均）：缩略图 **+25.2%**（26,736→33,563 字节/张，最大 +42.5%）；
  大图 **+21.4%**（810,269→975,569 字节/张，最大 +48.3%）。

### 1.4 边界与未验证项

- 当前 206 个真实样张**无一带 ICC**，真实相机 ICC 的保留能力只能由合成 ICC 测试证明。
- 仅处理 RGB 内嵌图；CMYK/灰度等非 RGB ICC 与嵌入预览不在本次样本中，未实现通用跨色彩空间转换。
- HEVC/HDR 预览（EOS R8、R5 Mark II 两个样本）由 pillow-heif `convert_hdr_to_8bit=True` 解码为 RGB，
  无原始 SDR JPEG 参考、无 ICC，输出按 sRGB 处理；“HDR 到 SDR 的绝对颜色准确性”未做外部参考验证。
- 若以后相机内嵌 JPEG 带非 sRGB ICC，服务器会原样透传；Android WebView/BitmapFactory 是否按 ICC 显示
  取决于客户端颜色管理，需在实体 Android 设备上再验证（本次未测实体机型）。
- `RENDER_REV` 从 9→10：旧缓存自动失效一次；这是有 ICC 保留/4:4:4 改动后的预期行为。

## 2. EXIF / 拍摄参数读取

### 2.1 实现

新增 `preview.raw_metadata(path)`（`camera_info()` 保留为 `(make, model)` 兼容包装）。
每张新加入/变化的 RAW 由 `server.scan_once()` 调用一次，并把以下字段放入每个 `GET /api/state` 的条目
（也随 SSE `added` / `updated` 事件发送）：

| 字段 | 类型 / 单位 | 说明 |
|---|---|---|
| `make`, `model` | string | 原有字段保留；未知为 `""` |
| `iso` | int \| null | 标准 ISO 感光度；0/占位值 → null |
| `shutter_s` | float \| null | 快门时间（秒）；优先 ExposureTime，缺失时由 ShutterSpeedValue = 2^-Tv 推导 |
| `aperture` | float \| null | 光圈 f 值；优先 FNumber，缺失时由 ApertureValue = 2^(Av/2) 推导 |
| `focal_mm` | float \| null | 焦距（毫米） |
| `lens` | string \| null | 镜头型号；去掉 NUL/空白，`----` 等占位 → null |
| `taken_at` | string \| null | 相机本地拍摄时间，`YYYY-MM-DDTHH:MM:SS`，**无时区**；缺失时回退 DateTime |
| `orientation` | int \| null | 相机方向 1–8（来自 RAW/EXIF）；X3F 为 null，预览绘制时按默认 1 处理 |

提取来源（直接读 RAW 容器，不依赖内嵌 JPEG EXIF）：
- **TIFF 系**（ARW / NEF / CR2 / ORF / ORI / RW2 / DNG / SRW / 3FR / FFF 等）：读 TIFF IFD0 的 Make/Model/Orientation
  和 ExifIFD（0x8769）的曝光字段；读取文件头最多 4MB。
- **Canon CR3**：`moov/uuid(85c0…)/CMT1` 的 TIFF IFD0（Make/Model/Orientation）；
  `CMT2` 作为 Exif IFD 直接读取（Tv、Av、ISO、焦距、镜头、DateTimeOriginal 等）；共 21 个 CR3 全部有全部字段。
- **Fujifilm RAF**：文件头只用于品牌/型号 + 预览定位；完整拍摄 EXIF 从内嵌 JPEG 读取（40/40 RAF 有全部字段）。
- **Sigma X3F**：仅从文件头识别 `make = SIGMA`；不解析其 CAM 元数据表（2/2 全部为 null，`model` 为空）。
- 缺失/占位值统一为 `null`，不会输出 `NaN` / 0 光圈等假值（已用 `json.dumps(..., allow_nan=False)` 验证）。

### 2.2 覆盖率（206 个真实样本，实测）

| 扩展名 | 数量 | make | model | ISO | 快门 | 光圈 | 焦距 | 镜头 | 拍摄时间 | orientation |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `.3fr` | 4 | 4 | 4 | 4 | 4 | 3 | 3 | 2 | 4 | 4 |
| `.arw` | 35 | 35 | 35 | 35 | 35 | 33 | 33 | 33 | 35 | 35 |
| `.cr2` | 6 | 6 | 6 | 6 | 6 | 5 | 5 | 5 | 6 | 6 |
| `.cr3` | 21 | 21 | 21 | 21 | 21 | 21 | 21 | 21 | 21 | 21 |
| `.dng` | 15 | 15 | 15 | 15 | 15 | 15 | 14 | 12 | 15 | 15 |
| `.fff` | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| `.nef` | 20 | 20 | 20 | 19 | 20 | 19 | 19 | 20 | 20 | 20 |
| `.orf` | 17 | 17 | 17 | 17 | 17 | 17 | 17 | 17 | 17 | 17 |
| `.ori` | 4 | 4 | 4 | 4 | 4 | 4 | 4 | 4 | 4 | 4 |
| `.raf` | 40 | 40 | 40 | 40 | 40 | 40 | 40 | 40 | 40 | 40 |
| `.rw2` | 34 | 34 | 34 | 34 | 34 | 33 | 34 | 8 | 34 | 34 |
| `.srw` | 6 | 6 | 6 | 6 | 6 | 6 | 6 | 5 | 6 | 6 |
| `.x3f` | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| **合计** | **206** | **206** | **204** | **203** | **204** | **198** | **198** | **169** | **204** | **204** |

- **204/206 个文件的 `orientation` 与预览实际采用的 `orientation_for()` 完全一致**；仅 X3F 两个无方向信息
  （预览按 1，API 为 null）。
- 两个 RAF（X-A3 方向 8、X-H2 方向 6）的 RAW 头方向为 1，但我们从内嵌 JPEG EXIF 读方向，已与预览一致。
- `make` 206 个（X3F 为 `SIGMA`）；v2.4.7 为 Panasonic RW2 增加私有 IFD0 ISO 回退：
  `0x0017`（旧机）/ `0x0037`（部分新机）在标准 Exif 0x8827 缺失时使用，34/34 与 LibRaw 真值一致，RW2 的 ISO 从 10/34 提升到 **34/34**；
  RW2 仍有 26 个缺镜头（标准 EXIF/可用标签无镜头型号，未解析私有 MakerNote）。
  仅剩 Nikon Z fc 缺 ISO（MakerNote 中无可直接映射的 0x0002/0x0013 字段）+ 2 个 X3F 无 ISO；
  部分 ARW/CR2/NEF 的 `FNumber=0` / `FocalLength=0` / 镜头 `----` 是相机占位，统一归一化为 null；
  Hasselblad 3 个回退文件也读到各自可用的镜头/参数（X1D 3FR 缺镜头名）。
- 7 个未收集型号（见样本 `_missing.csv`）未实测。

### 2.3 与 `raw-learning/reference/raw-reference.csv` 的独立真值核对

参考表 `truth_iso / truth_shutter_s / truth_fnumber / truth_focal_mm` 来自 LibRaw 0.23 `rawinfo`（204/206 有值，缺 2 个 X3F）。逐文件比较结果：

| 字段 | 可比较真值 | 与 API 一致 | 差异说明 |
|---|---:|---:|---|
| `shutter_s` | 204 | **204 / 204** | 相对 2% 内完全一致 |
| `aperture` | 204（其中 6 个真值 0 占位） | **198 / 198 有效值**；6 个占位双方均为空 | 无差异 |
| `focal_mm` | 204（其中 6 个真值 0） | **198 / 198 有效值** | 12 个仅因真值取整（如 18.2→18.0、26.5→26.0、95.6→96.0），差 ≤0.8mm；原 EXIF 带小数，API 保留小数 |
| `iso` | 204 | **203 / 204** | 补 Panasonic RW2 私有 0x0017/0x0037 后已对齐；仍缺 1 个 Nikon Z fc（MakerNote 无标准/可映射 ISO 标签，LibRaw 真值 204800） |
| `orientation` | 参考表 `cl_orientation` 206 | **206 / 206 一致** | 使用同一实测结果作交叉验证 |

- 参考表的 `embedded JPEG 标准 EXIF 仅 40 个（全部 RAF）` 与我们的实测一致；
  之前交接中“43 个内嵌 JPEG 有 EXIF”的说法已更正：另外 3 个 Hasselblad 是 Pillow 直读 TIFF/EXIF，不是内嵌 JPEG。
- `lens` 在参考表中没有独立真值列，未做该表的交叉核对；镜头 169/206 来自 RAW/JPEG EXIF。
- 参考表的 `raw_shooting` 可作为后续补 Nikon MakerNote ISO 的测试真值；Panasonic RW2 已用 0x0017/0x0037 回退补齐（34/34 真值一致），服务端仍不依赖 LibRaw。
- 没有修改 `raw-learning/reference/` 中的参考表；关联键为 `relative_path`。

## 3. 复测与验证命令

```powershell
# 项目内只读审计（206/206）：扫描、预览、方向、缩略/大图、ICC、拍摄元数据
python tools\audit_raw_samples.py --root "D:\Desktop\test\sample" `
  --csv .tmp\audit_color_exif_206.csv --json .tmp\audit_color_exif_206.json --jobs 4
```

2026-12-23 结果：
```
recursive scan: 206 files; manifest: 206; not scanned: 0
result: ok=206 error=0; methods={'embedded_jpeg': 203, 'pillow_direct_fallback': 3}; elapsed=86.0s
```
- 所有 206 个源 ICC=0、输出 ICC=0（符合真实样本无 ICC）；元数据覆盖见 2.2。
- `GET /api/state` 实测 206 项，字段与类型符合 2.1；例：
  - EOS R8：`iso=200, shutter_s=0.01, aperture=16.0, focal_mm=42.0, lens='EF24-105mm f/4L IS II USM', taken_at='2023-05-20T15:48:57', orientation=1`
  - EOS R5 Mark II：`iso=100, shutter_s=0.0125, aperture=5.6, focal_mm=45.0, lens='RF24-70mm F2.8 L IS USM', taken_at='2024-09-08T14:03:00', orientation=8`
  - Fujifilm X-T6：`iso=125, shutter_s=0.01333333, aperture=2.8, focal_mm=24.0, lens='XF16-55mm F2.8 R LM WR II', taken_at='2026-11-25T19:14:10', orientation=1`
  - Hasselblad X1D II 50C：`iso=100, shutter_s=0.003125, aperture=11.0, focal_mm=21.0, lens='XCD 21', taken_at='2019-05-31T14:59:00', orientation=1`
  - Sigma X3F：`make='SIGMA', model='', iso=null, shutter_s=null, aperture=null, focal_mm=null, lens=null, taken_at=null, orientation=null`

改变渲染/元数据后建议先清缓存（退出时选“清空缓存”或点「清空缓存」），因为 `RENDER_REV` 已变为 10。

## 4. 改动文件

- `preview.py`：`render()` 保留 ICC + 4:4:4；`RENDER_REV=10`；新增标准化 `raw_metadata()`（TIFF/ExifIFD、CR3 CMT1+CMT2、
  RAF 内嵌 EXIF、X3F 品牌）；`camera_info()` 兼容包装。
- `server.py`：新/变化条目写入 `iso/shutter_s/aperture/focal_mm/lens/taken_at/orientation`（保留 `make/model`）。
- `tools/audit_raw_samples.py`：新增上述元数据、源/输出 ICC 字节数等列到审计输出。
- `README.md`：v2.4.6/2.4.7 颜色/API 字段与边界说明；`version.py` 2.4.7。
- 新增覆盖表 `docs/raw-metadata-2026-12-23.csv`（206 行）；本报告。
- 未改静态界面/APK（最新仍 v1.5.1），未改样本库。

## 5. 交接给平板/其它工作区的要点

1. **只读 RAW 的拍摄参数不要依赖 `ExifInterface` 读 JPG**：服务器 `/api/state` 已直接提供
   `make, model, iso, shutter_s, aperture, focal_mm, lens, taken_at, orientation`；旧 APK 会忽略新字段，新客户端可直接用。
   缺失时显示“—/未知”，不要把 `shutter_s` 的秒值当毫秒，`aperture` 是 F 值不是 T 值。
2. **方向不要重复应用**：`orientation` 是相机给出的方向值（1–8，需旋转后才能正立）；服务端 `/img` 输出已经转正，
   客户端只负责显示，不能再按 `orientation` 旋转一次。`rotate` 是用户手动旋转角度，与相机方向独立。
3. **时间**：`taken_at` 是相机本地时间、无时区；需要显示/排序时不要在无信息的情况下臆造 UTC。
4. **颜色**：原厂内嵌 JPG 可能是 sRGB/Adobe RGB/Display P3，服务器保留 ICC；无 ICC 按 sRGB。
   Android WebView/BitmapFactory 对 ICC 的支持需真机确认；若平板自己重编码，请保留 ICC 或显式转 sRGB。
5. **格式边界**：X3F 只认品牌、无型号/方向/拍摄参数；RW2 的镜头仍缺 26 个（ISO 已补到 34/34）；Nikon Z fc 的 ISO 未取出；Hasselblad 3 个文件只有低分辨率 Pillow 直读预览；
   Leica T/TL 仅 720×480 内嵌预览。206/206 均可出图，但并非每个字段都有值。
6. **颜色成本**：4:4:4 让缩略图/大图磁盘缓存和传输平均增大 25.2% / 21.4%（最大 +42.5% / +48.3%）。
