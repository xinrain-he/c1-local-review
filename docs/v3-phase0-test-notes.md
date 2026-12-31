# CLReview V3.0.0 Phase 0 测试版：评估与实现说明

日期：2026-12-31
来源：`CLReview-v2.6.0-compatible-upgrade-phase0.zip` 中的 `docs/upgrade-plan-v2.6.0-compatible.md` 与 `tests/test_server_hardening.py`
分支：`v3-phase0-test`
基线：CLReview v2.6.0（`a54a7c7` 的 Mac 服务端源码状态）

## 可行性结论

**Stage 0 可行，且应作为 V3 的第一小步。** 四项要求都是服务端局部硬化，不改 URL、JSON 字段语义、SSE 事件类型、CLI 默认值、embedded/cache/raw 的预览策略，也不改任何 RAW/ICC/EXIF/颜色输出；适合作为向后兼容的 `3.0.0` 测试版先发布。

- **接受并实现**：路径边界、POST JSON 64KiB 上限、内存缓存 256MiB 字节上限、缓存键补全。
- **未接受为本次范围**：Stage 1–5（并发队列、FSEvents/ReadDirectoryChangesW、HTTP MITM、团队角色、HDR 等）都是较大的演进，不在本次测试版里。本版没有改扫描算法、没有改图像渲染算法、没有改 API 路由或默认预览模式。
- 第三方提供的 `tests/test_server_hardening.py` 已纳入；另外补了 4 个 Phase 0 回归测试。

## 实际改动

### 1. 路径边界（realpath + commonpath）

- 新增 `server._is_path_within(path, root)`：`os.path.realpath` 后 `os.path.commonpath`，拒绝同前缀兄弟目录 `/photos-evil` 和 symlink 逃出。
- `serve_static` 改用 realpath + `_is_path_within`，阻止 `../`、兄弟 `static-evil`、静态目录 symlink 逃逸。
- `/raw/<id>` 用 `_is_path_within` 替代字符串前缀判断。
- **额外加固**：`/img/<id>` 与 `get_image()` 也校验真实路径仍在 `cfg.folder` 内（不是第三方补丁原有内容；与“仅限监看目录”原则一致）。

### 2. POST JSON ≤ 64 KiB

- 新增 `server.MAX_POST_BYTES = 64 * 1024`。
- `do_POST`：负 Content-Length / 非法 JSON / 非对象 JSON → 400；超过 64KiB → **413 `request too large`**，并设置 `close_connection=True`，不读取超限正文；64KiB 以内正常读取。
- 原先代码无上限直接 `rfile.read(length)`，会被巨型 POST 占内存；现在固定上限。

### 3. 内存图片缓存有字节上限

- 新增 `MEM_IMAGE_BYTES_MAX = 256 * 1024 * 1024` 与 `_image_cache_bytes = [0]`。
- `_remember_image` 同时维持：最多 100 个不同图片的 LRU（既有语义）+ 最多 256 MiB 的已缓存 JPEG 字节；按 LRU 移除直到两个限制都满足。
- 替换同一 key 会先扣除旧字节再计入新字节；`clear_memory_cache` 归零 `_image_cache_bytes` 并清空计数。
- 原有 `image_cache`、`_image_key_counts`、`MEM_IMAGE_MAX` 保留。

### 4. 缓存键补全 + 高精度 mtime

- `_image_cache_key(item, kind, rotate=0)` 统一产出 8 元组：  
  `(id, mtime_ns, size, kind, rotate, RENDER_REV, quality, preview_source)`。
- 内存缓存 key 和磁盘 `_disk_cache_path` 的 hash 使用同一个 helper；因此 size、同一秒内的 mtime、`RENDER_REV`、`quality`、preview source 任一变化都不会命中旧图。
- 新增内部 `_item_mtime_ns` 映射（不放进 `items`，`/api/state` 不增加/改变字段）；`scan_once` 读取 `st_mtime_ns`，`_prepare` 和删除项时清理。
- **修正第三方补丁的一个 bug**：原补丁在比较前就把 `_item_mtime_ns[iid]` 覆盖成新值，随后的 `cur` 与 `info` 两边都读新值，导致“size 相同、仅 mtime 变化”永远不会发 `updated`。现在用局部 `found_mtime_ns`建立本轮新值，和上一轮 `prev_ns` 比较后再更新。并新增 `test_mtime_only_change_with_same_size_emits_updated`。
- **额外加固**：POST 超限时关闭连接；JSON 顶层必须对象；/img/get_image 也校验边界。

## 测试结果

在 `v3-phase0-test` 分支（Python 3.12，Windows）运行：

```powershell
python -m unittest discover -s tests -v
```

- **Ran 10 tests, OK (skipped=1)**
  - 第三方 `test_server_hardening.py` 6 项：5 通过，`test_rejects_symlink_escape` 因当前 Windows 无创建 symlink 权限被 unittest skip（不是失败）；`_is_path_within` 的 realpath/commonpath 实现已覆盖该语义。
  - 补测 `tests/test_server_phase0_extra.py` 4 项全通过：缓存键 5 个维度变化、同大小 mtime 子秒变化发 updated、精确 64KiB JSON 可读、超 64KiB 返回 413。
- 未跑 Stage 1–5 的大目录/多客户端压力；本版不宣称这些性能数字。
- 复跑既有 SL3 专项：`verify_sl3_dng.py` PASS（embedded 9/9，9520×6336→6336×9520，ICC0，cache隔离）；`verify_sl3_raw.py --samples D:\Desktop\test\SL3\1` PASS（mean MAE 2.97 / worst 3.93，auto EV 0）。Phase 0 没有改 `preview.py`，颜色结果与 v2.6.0 一致。

## 兼容性 / 风险

- 路由与 JSON/SSE 字段不变；`/api/state` 仍不含 mtime_ns。`/api/health` 的字段不变；默认 preview 仍为 embedded。
- 磁盘缓存 hash 因新增 size/mtime_ns/quality/rev/preview_source 的完整键而改变：首次访问会重新生成图片，旧缓存成为未引用文件（不删除、不破坏用户源文件）。缓存清理仍由原功能负责。
- `_item_mtime_ns` 是进程内映射，只覆盖当前已扫描文件；`_prepare` 会清空，删除项会 pop。若调用 `get_image` 时没有该项（如测试/外部直接调用），回退到 `int(mtime*1e9)`，仍比原来的整秒精度高。
- 未改 `preview.py` 的 SL3 基线、ICC、orientation、raw/embedded 选择逻辑；SL3 现有 C1 评估结论仍有效。
- 仍需后续阶段：并发/任务队列、SSE 独立锁和慢客户端策略、FSEvents/ReadDirectoryChangesW、缩略图预热、缓存统计、专业审片能力与安全模型。详见原 `docs/upgrade-plan-v2.6.0-compatible.md`。
- 本次为了做测试版把 `version.py` 设为 `3.0.0`；不改现有 v2.6.0 发布产物。未重新发布 Android/Harmony 客户端二进制。

## 结论一句话

Stage 0 方向正确、兼容性可控、改动已在 `v3-phase0-test` 落地并用 10 项测试覆盖；建议先以此 V3.0.0 Phase 0 测试源码包验证接口兼容，再决定是否推进 Stage 1 的并发/SSE 队列。
