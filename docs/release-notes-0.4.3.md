### 这一版改了什么

#### Android 桌面图标与启动闪屏修复

- **桌面图标**：此前 APK 沿用了 Capacitor 模板的默认蓝白图标（`mipmap-*` 从未替换成品牌图），
  手机上显示不出桌面端同款图标。本版已从 `frontend/public/icons` 重新生成：
  - API 26+ 自适应图标：`ic_launcher_foreground`（108dp 安全区，5 套密度），底色改为图标同款
    `#F6F1E7`（原模板 `#FFFFFF`）
  - 旧版方形 `ic_launcher.png` 与圆形 `ic_launcher_round.png`（48–192px 五档）
  - 图案与桌面端 / 网页 PWA 一致：奶油底 + 小火车 + 彩色风车
- **启动闪屏**：原 `drawable*/splash.png` 是白底 Capacitor 标志，已换成奶油底品牌图标
  （竖屏 / 横屏各五档，图标居中）
- 若安装后桌面仍显示旧图标：先卸载旧版再装本版（部分桌面会缓存旧图标，重装后即可刷新）

#### 离线数据

- 随包数据更新到 `202612210853`：**29 城 / 7779 站**（0.4.2 为 7776 站）
- 数据包 `data-202612210853` 已同步发布，Android 可在「离线数据」里单独更新

#### 其他

- 功能与 0.4.2 相同；本版仅修复 Android 图标/闪屏并带上最新离线数据

### 下载与更新

- Android：`ThePassenger-v0.4.3-android.apk`（`versionCode 430`，debug 签名，安装需允许「未知来源」）
- Windows：`ThePassenger-v0.4.3-win64.zip`，解压覆盖后运行 `ThePassenger.exe`
- 网页版 PWA：https://rail-weekend-trip.app.workbuddy.host/?sharecode=6JPC4PQOCU
  （链接要带 `?sharecode=`，只发域名会 403；iOS 在微信里「在浏览器中打开」后用 Safari 添加到主屏幕）
