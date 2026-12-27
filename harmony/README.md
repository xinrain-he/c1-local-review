# CL Review · HarmonyOS 客户端（普通版）

ArkUI + ArkWeb 的鸿蒙客户端，复用服务端同一份 `static/` 界面（构建时打进 HAP 的 rawfile）。
`bundleName` 为 **`com.CLReview.hmos`**，版本跟随 `version.py`（当前 2.5.1）。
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

# 加上 -Signed：用本地发布证书/Profile 签 .app 容器（本机有 signing/release 材料时）
powershell -NoProfile -ExecutionPolicy Bypass -File .\harmony\build-app.ps1 -Signed
```

`build-app.ps1` 调 `hvigorw assembleApp --mode project -p product=default -p buildMode=release`，输出
`../dist/CLReview-Harmony-v<版本>-release-unsigned.app`；`-Signed` 另输出
`../dist/CLReview-Harmony-v<版本>-release-signed.app`。**AGC 校验的是 `.app` 容器签名**：用
`hap-sign-tool sign-app -inForm zip` 对 unsigned `.app` 容器签名（不要把 HAP 替换后手工重压，
那会变成 991 非法软件包）。`pack.info` 中 `releaseType=Release`、内含 HAP 的
`debug=false/buildMode=release`。Android 包仍叫 `CLReview-v<安卓版本>.apk`，鸿蒙包名统一为
`CLReview-Harmony-v<版本>-*`（版本跟随 `version.py`；bundleName 固定 `com.CLReview.hmos`，不随版本变动）。

**AGC 实测（2026-12-26，2.4.9）**：`...-release-signed.app`（121,024 B）上传 `仅测试` 后，合法性
`已达标`（包名 `com.CLReview.hmos`、版本 `2.4.9 / 1020409`、手机/平板）。旧 unsigned 包
991、用 debug Profile 的 signed 包 993，均不能上传。2.5.1 新包已按同样流程签好，待重新上传自检。

`build-hap.ps1` 会从 `version.py` 写 `versionName` / `versionCode` 到暂存工程的 `AppScope/app.json5`，同步 `../static/*` 到 `resources/rawfile/www/`，调 `hvigorw assembleHap --mode module -p product=default -p buildMode=debug --no-daemon`，再复制为
`../dist/CLReview-Harmony-v<版本>-unsigned.hap`。加 `-Signed` 时以 release 模式构建并用
hap-sign-tool 以发布证书/Profile 签为 `../dist/CLReview-Harmony-v<版本>-signed.hap`。
暂存目录用 `.stage-build` / `.appbuild`，不污染签入源码。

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

- 2026-12-26 已在华为开发者中心创建 APP ID `6917625515267307011`（CL Review / `com.CLReview.hmos`，手机+平板）。
- 已申请并下载**发布证书** `CLReview-release-20261226`（到 2029-12-26）和
  **发布 Profile** `CLReview-release-profile-20261226`（类型发布，app-identifier = 6917625515267307011，到 2029-12-26）。
- 本地签名目录 `signing/`（**已 gitignore**，不进公开仓库）：
  - `release/CLReview-release.cer`、`release/CLReview-release.p7b`
  - `release/CLReview-release.p12`（alias `clreview-release`，密码 `release/password.txt`）
  - `release/CLReview-release.csr`（申请发布证书时的 CSR）
  - 另有自动调试证书 `CLReview-debug.cer/.p7b/.p12`，仅绑定一个调试设备 UDID，容易 993，不是发布用
- 构建脚本用 SDK `hap-sign-tool.jar` 直接签名（hvigor signingConfigs 要 DevEco 加密口令，脚本里不用）：
  `build-app.ps1 -Signed` 签 `.app` 容器；`build-hap.ps1 -Signed` 签 HAP。
- 验证：`hap-sign-tool verify-app` 通过；AGC 合法性 `已达标`（仅测试，上传 2026-12-26 22:29:39）。

## 当前未验证 / 边界

- 没有连接实体 HarmonyOS 设备 / 模拟器；只做了 hvigor 编译、HAP 结构、包名、版本、标签和 rawfile 一致性验证；ArkWeb 加载、桥接尚未真机点按。
- 目前是手动输入 IP + 端口，暂无 Android 版那种局域网自动扫描。
- 与 Android 网页端一样：界面层禁止下载不等于 DRM，不能阻止截图、系统级录屏或抓包。
