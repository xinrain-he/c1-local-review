# CLReview V4.0.0 测试版：选片评价与 Capture One XMP 同步

日期：2026-12-31
来源：`D:\DOWNLOAD\CLReview-v2.6.0-selection-xmp-source.zip` 中的 `docs/selection-xmp.md` 与 `tests/test_server_hardening.py`
分支：`v4-selection-xmp-test`（从 `v3-phase0-test` 分支继续）
基线：V3 Phase 0 路径边界 / POST 64KiB / 256MiB 内存缓存 / 完整缓存键（保留）

## 可行性结论

**可行，采纳为 V4 测试版。** 这个参考补丁在 v2.6.0 上恢复选片评价和可选 XMP 写入；它不改默认 preview、不改 RAW/ICC/EXIF，也不直接改 Capture One Catalog。既有 API 继续兼容；只有 `--write-xmp` / GUI 勾选才碰源文件旁边的 `.xmp`。

需要保留 V3 的修复、不能直接整包覆盖：

1. 参考包基于旧 Phase 0，会丢掉我们的高精度 mtime 比较修复、`/img` 和 `get_image` 边界检查、POST 超限关闭连接等加固；V4 保留了这些。
2. 参考补丁把 `rotate` 重新加入 `/api/meta` 允许字段；但 v2.5 起手动旋转已移除、`get_image` 固定按 EXIF 方向，`rotate` 不会生效。V4 只接受 `rating`/`color`，`rotate` 返回 400。
3. 参考包的 XMP worker 在“检查是否还有新任务”和“标记 written”之间释放队列锁，快速连点时旧写入可能把新状态标成 written；V4 已修复并有回归测试。
4. 参考包初始 `xmp_status` 未赋值，界面在未启用同步时可能是空白；V4 在新 item 初始化为 `local`，前端有 `local` 兜底。

## V4 实际行为

### 选片 UI / API

- 大图 HUD 新增：`☆` 清除 + 1★–5★；颜色 无/红/黄/绿/蓝/紫。
- `POST /api/meta`：id 必填字符串；只接受 `rating`/`color`，整数 0–5；其它字段或非法值 → 400。
- 评价先写 `items[id]` 与本地 `ratings` JSON，再（若启用）进入 XMP 后台队列；SSE 发 `updated`。
- 大图状态：`local`→「仅本地保存」、`pending`→「XMP写入中」、`written`→「XMP已写入」、`error`→「XMP写入失败」。
- 本地 JSON 为 source of truth；XMP 只是交换层。

### XMP sidecar（默认关闭）

- 开关：CLI `--write-xmp`，或 macOS GUI 的「同步评价到 Capture One (XMP)」勾选框（保存到 `write_xmp` 设置，默认 false）。
- 目标：`os.path.splitext(photo_path)[0] + ".xmp"`，同目录。
- 只写 `xmp:Rating`（0–5）与 `xmp:Label`（空/Red/Yellow/Green/Blue/Purple）。
- 已有 XMP：`xml.etree.ElementTree` 解析后修改 `rdf:Description` 的两个属性，保留能解析的其它属性/元素；写入前 path boundary 校验；临时文件 `sidecar + ".tmp"` 后 `os.replace`。
- 后台队列：同一 iid 的连续修改覆盖为最新任务；单 worker 顺序写；失败最多 3 次尝试（0.25/0.50/0.75 秒退避）；成功后 `written`，仍失败 `error`。
- 快速连点修复：worker 在队列锁+state lock 内核对当前 rating/color/是否还有 pending；旧写入不能覆盖新状态。若打印旧任务成功但已无新任务，仍以最后修改为准。
- 初始/未启用：`xmp_status="local"`；XMP 写入状态是进程内状态，不写回本地 JSON，重启后从 `local` 开始。
- **不直接改 Capture One Catalog**；也不保证 Capture One 会读取，需要它启用 Auto Sync Sidecar XMP 或手动 Load Metadata。

## 测试结果（V4 分支）

`python -m unittest discover -s tests -v`：

- **Ran 16 tests in ~2.7s，OK (skipped=1)**；skip 是当前 Windows 无 symlink 创建权限的 `test_rejects_symlink_escape`。
- 覆盖：V3 的 path boundary / memory byte LRU / cache key / mtime / POST 64KiB，加 XMP writer 两测、选片 API 三测、XMP worker 竞态一测。
- **端到端 `--write-xmp`**（真实 server + sample JPG）：
  - 初始 `xmp_status=local`；
  - POST 4★/绿返回 `pending` → sidecar 出现 `Rating=4 / Label=Green`；
  - 连发 1★/红 → 5★/紫，经过等待后状态 `written`，最终 sidecar 是 **Rating=5 / Label=Purple**（修复前会停在 1/Red）。
  - 默认 `--write-xmp` 关闭的 API 测试：POST 4★/黄只写本地 JSON，`xmp_status=local`，**不生成 .xmp**。
- **UI**（无头 Edge，390×844 手机视口）：6 个星级按钮、6 个颜色按钮存在；默认显示「仅本地保存」；点击 3★/红后都高亮；HUD 高 155px、无水平溢出。
- V4 没改 `preview.py`；SL3 既有 C1 raw 评估（2.97/3.93）及 embedded 校验未受影响。

## 兼容性与风险

- 旧 v2.6 客户端继续可用：`/api/state` 只是多了可选 `xmp_status`；`/api/meta` 兼容 rating/color；SSE 事件类型不变；默认 preview 仍 embedded，raw 仍显式。
- **XMP 不是字节级保留**：ElementTree 重新序列化 XML，会丢注释、xpacket 处理指令/格式（但保留能解析的属性/元素）。启用前请先在测试 Session/副本确认 Capture One 行为，且建议备份 `.xmp`。
- **暂时没有外部 XMP 冲突检测/备份/恢复**（V5 架构蓝图建议的 `xmp_hash`、冲突状态、`.bak` 等尚未实现）；这版依据参考补丁只做简单 merge，不宣称无冲突。Capture One 同时写同一 `.xmp` 时请勿默认启用。
- XMP 写入状态只在进程内，重启不保留；队列不持久化，进程退出会丢尚未写完的 pending 任务。
- 本次只做 V4 测试版，不包含 V5 的 SQLite 本地选片 store、离线重放、幂等 op_id、外部 XMP 冲突、客户端 V5 UI 或安全模型；V5 蓝图仍见 `docs/V5-blueprint.md`。
- V4 未构建/上传二进制客户端；这是 Mac 服务端源码测试版。`version.py=4.0.0`；V3 Phase 0 的 10-test 记录见 `docs/v3-phase0-test-notes.md`。
