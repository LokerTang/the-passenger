### 这一版改了什么

#### 修复：从浏览器下载解压后，双击 exe 变成打开浏览器 `http://127.0.0.1:<端口>/`

- **现象**：v0.6.4 从 Gitee 网页下载 zip、用 Windows 自带的「全部解压缩」解压后双击运行，
  不再弹原生窗口，而是打开系统默认浏览器访问 `http://127.0.0.1:<随机端口>/`。
- **原因**：浏览器下载的压缩包解压后，Windows 会给每个文件写入 `Zone.Identifier`
  （Mark of the Web，表示「来自 Internet」）。.NET Framework 会拒绝从带此标记的路径加载
  `Python.Runtime.dll`，pywebview 报
  `Failed to resolve Python.Runtime.Loader.Initialize from ...\pythonnet\runtime\Python.Runtime.dll`，
  launcher 按兜底逻辑改用默认浏览器打开（`console.log` 里有这条 WARNING）。
  另外，兜底打开浏览器时进程会保持本地服务运行，连续双击会留下多个后台进程。
- **修复**：桌面端启动时（在加载 .NET / pywebview 之前）自动清除自身目录下所有文件上的
  `Zone.Identifier` 标记，恢复原生窗口。清理失败也不影响启动（最坏仍回退浏览器）。
  覆盖 `desktop/launcher.py` 与回归测试 `unit/test_launcher_unblock.py`。
- **旧版临时绕法**（如果暂时不升级）：右键压缩包 → 属性 → 勾选「解除锁定」再解压；
  已解压目录在 PowerShell 里执行：
  `Get-ChildItem "D:\Desktop\ThePassenger-v0.6.4-win64" -Recurse | Unblock-File`
  然后重新双击 exe；已残留的后台 `ThePassenger.exe` 可在任务管理器结束。

#### 其他

- 本版包含 v0.6.4 的桌面启动修复（缓存维护移出启动路径、默认上限 1 GB、恢复被误删缓存）。
- 离线数据保持 **32 城 / 8720 站**（`202612251506`），桌面快照 `snapshot-202612251508`；
  分层 SLA 5/7/10/13、亲友五城锁 T0、数据包只留最近 3 份等规则不变。
- 移动端本次仅版本号同步（`versionCode 650`），APK 内离线数据沿用最新 32 城包；
  APK 自身暂不支持应用内自助升级（需从发布页重新下载安装，方案见后续规划）。

### 下载与更新

- Android：`ThePassenger-v0.6.5-android.apk`（`versionCode 650`，debug 签名，安装需允许「未知来源」）
- Windows：`ThePassenger-v0.6.5-win64.zip`（约 22 MB；首次启动会后台下载约 3 MB 离线快照）
- 网页版 PWA：微信扫描下方二维码打开（微信里点右上角「在浏览器中打开」，再用 Safari「添加到主屏幕」）

<img src="qr-link.png" width="240" alt="网页版 PWA 二维码" />
