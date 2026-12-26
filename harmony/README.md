# CL Review · HarmonyOS 客户端（普通版）

ArkUI + ArkWeb 的鸿蒙客户端，复用服务端同一份 `static/` 界面（构建时打进 HAP 的 rawfile）。
`bundleName` 为 **`com.CLReview.hmos`**，版本跟随 `version.py`（当前 2.4.9）。
按 2026-12-26 用户决定：**鸿蒙只做普通版，不做 Pro 版**（Android Pro 版保留）。

## 能力

- 仅查看：与网页 / Android 普通版一样，禁长按保存、右键、拖拽、选区与 Ctrl+S；ArkWeb 原生右键菜单被拦截，`CacheMode.Online` 不缓存图片；服务端 `/img` 为 `no-store`。
- ArkUI 原生连接页填写服务端 IP / 端口；连接后 `WebviewController.loadData(..., baseUrl=serverUrl)` 内联打包的 HTML/CSS/JS，界面不依赖服务端静态文件版本；同源 `/api`、`/img`、`/events` 请求发回该服务端。
- `network_config.json` 放行 ArkWeb 与 Network Kit 的明文 HTTP（局域网服务端是 `http://IP:port`）。
- 不接入 RAW 下载：`C1Bridge.isPro()` 固定返回 `false`，不注册 `downloadRaw`；共享页面里的「下载 RAW」胶囊永远隐藏。

## 构建

前置：DevEco Studio 26.0.1 / HarmonyOS SDK 26.0.1（API 26）。

```powershell
# 只构建鸿蒙普通版（输出到 ../dist/）
powershell -NoProfile -ExecutionPolicy Bypass -File .\harmony\build-hap.ps1

# 全部客户端（Android 普通 + Pro，鸿蒙普通）
.\build-clients.ps1

# AGC 上传用 Release App Pack（.app）
powershell -NoProfile -ExecutionPolicy Bypass -File .\harmony\build-app.ps1
```

`build-app.ps1` 调 `hvigorw assembleApp --mode project -p product=default -p buildMode=release`，输出
`../dist/CLReview-Harmony-v<版本>-release-unsigned.app`。这是 SDK 26.0.0+ 的 Release `.app` 上传包：
`pack.info` 中 `releaseType=Release`、内含 HAP 的 `debug=false/buildMode=release`；Android 包仍叫
`CLReview-v<安卓版本>.apk`，鸿蒙包名统一为 `CLReview-Harmony-v<版本>-*`（版本跟随 `version.py`；
bundleName 固定 `com.CLReview.hmos`，不随版本变动）。`.app` 本地不签名，按 AGC 26.0.0+ 流程在
AppGallery Connect 使用云管理证书与 Profile 重新签名。

`build-hap.ps1` 会从 `version.py` 写 `versionName` / `versionCode` 到暂存工程的 `AppScope/app.json5`，同步 `../static/*` 到 `resources/rawfile/www/`，调 `hvigorw assembleHap --mode module -p product=default -p buildMode=debug --no-daemon`，再复制为
`../dist/CLReview-Harmony-v<版本>-unsigned.hap`。暂存目录用 `.stage-build`，不污染签入源码。

**当前没有签名配置**，产物是 unsigned HAP，不能直接装到真机：

- 用 DevEco Studio 打开 `harmony/`，在 Project Structure → Signing Configs 用华为开发者账号为 `com.CLReview.hmos` 配置签名，再构建/安装；
- 或提供该 bundle 的 developer certificate + profile 后在 `build-profile.json5` 配 `signingConfigs`。

## 图标与 AGC 素材

- 运行时分层图标：`AppScope/resources/base/media/`（并同步 `entry/.../media/`）
  - `background.png`：1024×1024 纯色不透明背景
  - `foreground.png`：1024×1024 透明背景相机图形
  - `startIcon.png`：1024×1024 合成图标
  - 未自行裁圆角或加内边距，系统按 HarmonyOS 分层图标规范遮罩
- `agc-assets/` 给 AGC 上传：
  - `CLReview-AppIcon-1024.png`（推荐）
  - `CLReview-AppIcon-216.png`
  - `CLReview-AppIcon-512.png`
  - `CLReview-LayeredForeground-1024.png` / `CLReview-LayeredBackground-1024.png`
- `icon-preview.png`：图标多尺寸与圆角遮罩预览（仅供参考，不上传 AGC）

## 签名（2026-12-26）

- 已用 DevEco 自动签名为 `com.CLReview.hmos` 生成 **debug 证书 / profile / keystore**，并验证 signed HAP（`hap-sign-tool verify-app success`）。
- 材料在本地 `signing/`（**已 gitignore**，不入公开仓库，也不提交 GitHub）：
  - `CLReview-debug.cer/.p7b/.p12`
  - `build-profile.signed.json5`（供 `harmony\build-hap.ps1 -Signed` 使用）
  - `release/CLReview-release.p12/.csr/password.txt`：发布证书申请密钥与 CSR
- 调试 Profile 类型是 `debug`，**绑定了一个设备的 UDID**；只用于该调试设备。AGC 发布/邀请测试必须用账号在 AGC 控制台为 `com.CLReview.hmos` 申请**发布证书 + 发布 Profile**；CSR 已备好，步骤见 `signing/README.md`。
- 带 `-Signed` 才产出 `dist/CLReview-Harmony-v<版本>-signed.hap`；默认构建仍为 unsigned（没有签名的机器可构建）。

## 当前未验证 / 边界

- 没有连接实体 HarmonyOS 设备 / 模拟器；只做了 hvigor 编译、HAP 结构、包名、版本、标签和 rawfile 一致性验证；ArkWeb 加载、桥接尚未真机点按。
- 目前是手动输入 IP + 端口，暂无 Android 版那种局域网自动扫描。
- 与 Android 网页端一样：界面层禁止下载不等于 DRM，不能阻止截图、系统级录屏或抓包。
