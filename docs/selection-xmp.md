# CLReview 选片与 Capture One XMP 同步

## 功能

1. 审片大图支持 0–5 星、无/红/黄/绿/蓝/紫标签。
2. 评价先写入 CLReview 原有 JSON 持久化存储。
3. 可选启用后台 XMP 写入；默认关闭以保持 v2.6.0 既有行为。
4. 同一张照片的快速连续修改会合并，只写入最后一个状态。
5. XMP 写入失败最多重试 3 次，并通过界面状态显示。

## 启用

macOS 启动器勾选“同步评价到 Capture One (XMP)”，重新启动服务。命令行使用 `--write-xmp`。

## XMP 映射

- `xmp:Rating`: 0–5
- `xmp:Label`: 空、Red、Yellow、Green、Blue、Purple

写入器仅修改这两个属性，不主动删除其他可解析 XMP 属性。文件通过同目录临时文件写入后原子替换。

## Capture One 侧

Capture One 对外部 XMP 变化的读取取决于 Session/Catalog 与 Auto Sync Sidecar XMP 设置。可以使用 Full Sync 自动同步，或在需要时手动 Load Metadata。首次使用请在测试副本上确认行为；不要在正在进行大量元数据写入的正式项目中未经验证直接启用。

## 状态说明

- `仅本地保存`：XMP 同步未启用。
- `XMP写入中`：任务已进入后台队列。
- `XMP已写入`：Sidecar 文件写入成功，不代表 Capture One 已经重新读取。
- `XMP写入失败`：重试后仍失败，请检查文件权限、RAW 文件所在磁盘及 XMP 格式。
