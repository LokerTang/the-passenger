# 苹果端开发计划（iOS 0.5）

> 目标：让「高铁旅人」在 iPhone 上能用，且不为了 iOS 另起一套代码。
> 现状：Android 侧已发到 0.3.3，Capacitor 7 壳 + 静态只读数据，无后端。

---

## 0. 先说三件决定成败的事

| # | 事实 | 影响 |
|---|---|---|
| 1 | **Windows 上编不出 iOS 包** | 必须有一台 macOS（本地或云端）+ Xcode，这一步无法绕开 |
| 2 | **装到别人手机上需要开发者账号** | Apple Developer Program 99 美元/年；没有账号只能自己用模拟器或 7 天签名的侧载 |
| 3 | **国内上架 App Store 要 APP 备案** | 工信部要求，Apple 会核验备案号；备案号拿不到，App Store 这条路直接堵死 |

所以真正要先定的是**分发路径**，不是技术。三条路差别极大：

| 路径 | 成本 | 门槛 | 能触达谁 | 适合 |
|---|---|---|---|---|
| **A. PWA（加到主屏幕）** | 0 | 只要 HTTPS 域名 | 任何 iPhone 用户 | 先验证「有人愿意在 iPhone 上用」 |
| **B. TestFlight** | 99 美元/年 + Mac | 账号 + 构建 + 内部测试无需审核（外部测试需一轮 Beta 审核） | 最多 100（内部）/ 10000（外部） | 自己 + 朋友 + 小范围真实反馈 |
| **C. App Store 上架** | 99 美元/年 + 备案 + 审核 | 账号 + 备案 + 审核（含 4.2 条风险） | 全体 iPhone 用户 | 真正公开分发 |

我的建议：**A 先做（一周内能上线，用来验证）→ B 给核心用户 → C 视备案与审核结果再定**。
下面计划按「B 为目标、C 为可选延伸」写，A 作为可并行的快验。

---

## 1. 现状盘点（已核实）

- **技术栈**：Capacitor `7.6.11`，`package.json` 里只有 `@capacitor/android`，
  仓库里**没有 `frontend/ios` 目录** —— iOS 是全新加，不是改造。
- **移动端是静态模式**：`VITE_STATIC=1` 构建，`static-data/` 打进包里，不连后端。
  这是 iOS 端最省事的地方：没有服务端要适配，`capacitor.config.ts` 里连 `server.url` 都没有。
- **已经做过的移动端适配可以直接继承**：
  - `App.vue` 的 `isMobile && STATIC_MODE` 分支、`MobilePager` 两页转场、下拉/左滑返回
  - 安全区 padding（`env(safe-area-inset-*)`）、`100dvh`（`styles.css:1036`）
  - 只读地图（关 roam、去涟漪）、省→市→站三级列表、离线数据更新抽屉

### 1.1 iOS 与 Android 的差异点（提前列清，避免边做边踩）

| # | 差异 | 现状 | 要做什么 |
|---|---|---|---|
| a | 输入框聚焦自动放大整页（字号 < 16px 触发） | 选择器输入框 `font-size: 15px` | 提到 16px，或用 `maximum-scale=1` + 不放大策略 |
| b | 安全区：没有 `viewport-fit=cover` 时 `env()` 全是 0 | `index.html` 的 viewport 缺这一项 | 补 `viewport-fit=cover`，否则刘海与底部条处理失效 |
| c | WKWebView 的橡皮筋回弹、`overscroll-behavior` 支持有限 | 列表与抽屉都依赖它 | 真机验证，必要时在容器层关掉回弹 |
| d | 键盘弹起后 `100vh` 不重算 | 仅一处用了 `dvh` | 表单页与抽屉统一改用 `dvh` + 焦点滚动 |
| e | 没有系统返回键 | 左滑/下拉返回是唯一退路 | 保留手势，并把「‹」按钮做成 44×44 命中区 |
| f | 日期/时间选择器是原生 wheel | 结果页「修改」里的日期在桌面用 `input[type=date]` | 静态包里没有日期维度，iOS 上直接不显示这一项 |
| g | 没有「打开文件夹」概念 | 分享图导出写到本地路径 | 改成调用系统分享面板（Share Sheet）存到相册/发微信 |
| h | 隐私清单（iOS 17+） | 无 | 补 `PrivacyInfo.xcprivacy`：声明 `UserDefaults`、文件时间戳等 API 用途 |
| i | 图标与启动图规格不同 | 只有 Android 的 mipmap 与 `icon-256.png` | 出 `AppIcon.appiconset`（1024 主图 + 全尺寸）与 LaunchScreen |
| j | 状态栏与 Home Indicator 区域 | 由 CSS 自己留白 | 配 `contentInset: 'never'` + 安全区变量，别双重留白 |

---

## 2. 技术路线对比

| 方案 | 复用度 | 工作量 | 风险 |
|---|---|---|---|
| **Capacitor iOS**（推荐） | 前端 100% 复用 | 小 | 4.2 审核风险、Mac 依赖 |
| PWA | 100%（同一份 dist） | 极小 | 离线存储可能被系统回收；无原生分享；Safari 限制多 |
| React Native / 原生重写 | 0，列表与地图全重写 | 数月 | 不现实，两套 UI 走偏 |
| Tauri v2 iOS | 前端复用 | 中 | 生态与插件不成熟，ECharts/canvas 需验证 |

结论：**Capacitor iOS**。同一份 `dist`，只加一个壳工程和若干原生能力（分享、状态栏）。

---

## 3. 里程碑与工期

按「一个人、有 Mac」估算，不接其他需求时：

| 阶段 | 内容 | 工期 | 交付物 |
|---|---|---|---|
| **P0 决策** | 定分发路径；申请 Apple 账号；咨询/启动 APP 备案；准备 Mac（本地 / MacinCloud / Codemagic） | 1–2 周（账号审核 1–3 天，备案更久） | 账号可用、备案已提交 |
| **P1 骨架** | `cap add ios`、窗口与安全区、图标、启动图、构建脚本 | 0.5 天 | 模拟器能跑起来，页面与 Android 一致 |
| **P2 适配** | 第 1.1 节 a–j 逐条过；尺寸矩阵验证 | 3–5 天 | 真机各机型无溢出、无裁切、无放大 |
| **P3 打包签名** | 证书/描述文件、Archive、上传 TestFlight | 1–2 天 | TestFlight 内部可装 |
| **P4 分发** | TestFlight 外部测试（需一轮 Beta 审核）或 App Store | 1 天 / 1–3 周 | 链接可发给别人 |
| **P5 收尾** | 版本号三处同步扩到四处、发布脚本、文档 | 0.5 天 | `make_release` 支持 ipa |

合计：**P1–P3 约 1 周**（有 Mac 且账号在手），**P4 取决于审核与备案**。

---

## 4. 施工清单（文件级）

### P1 骨架

```
npm i @capacitor/ios@^7
npx cap add ios
npx cap sync ios
```

- `frontend/capacitor.config.ts` 增加 `ios` 段：
  ```ts
  ios: {
    contentInset: 'never',        // 安全区自己用 CSS 处理，别让 WebView 再留一次
    limitsNavigationsToAppBoundDomains: true,  // 只在自己域名/本地资源里导航
    backgroundColor: '#eeece5',   // 与纸面一致，避免启动闪白
  }
  ```
- `frontend/index.html`：`<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">`
- 图标：从 `docs/icon-256.png` 出 1024×1024 主图，生成 `AppIcon.appiconset`；
  启动图用纯纸底 + 站名字标（与 Android 启动页一致），不做渐变动画。
- 构建脚本：`package.json` 加 `sync:ios`（`VITE_STATIC=1 vite build --mode static && cap sync ios`）。

### P2 适配（逐条对应 1.1）

- `MobileCityPicker.vue`：`.input { font-size: 16px }`；输入框在键盘弹起时滚到可视区。
- `styles.css`：容器高度从 `100vh` 统一到 `100dvh`；`.mobile-list` 的
  `-webkit-overflow-scrolling: touch` 保留；`overscroll-behavior: contain` 在 iOS 上失效处补 JS 兜底。
- 分享图：新增 `src/native/share.ts`，iOS 走 `@capacitor/share`（系统分享面板），
  Android 保持现有「保存到文件夹」；两端用一个 `shareImage()` 入口分流。
- 手势：iOS 上 WebView 内没有系统侧滑返回，现有左滑返回可保留；
  但**起手判定要把屏幕左缘 0–20px 让出来**，避免以后加原生侧滑时打架。
- 隐私清单 `ios/App/App/PrivacyInfo.xcprivacy`：声明 `NSPrivacyAccessedAPICategoryUserDefaults`
  （主题选择 `tp.v1.theme`、收藏/去过）与文件时间戳。

### P3 分发

- Bundle ID 与 Android 保持一致：`com.loker2077.thepassenger`（方便统一文档与客服口径）。
- 版本号：`Info.plist` 的 `CFBundleShortVersionString` / `CFBundleVersion`
  （后者用 `major*10000+minor*100+patch*10`，与 Android `versionCode` 同规则）。
- 契约测试要扩一条：`test_app_version_is_consistent` 增加 `Info.plist` 校验，
  否则发 iOS 时忘了改版本号是必然事件。

---

## 5. 风险表

| 风险 | 概率 | 影响 | 对策 |
|---|---|---|---|
| App Store 4.2「最低功能」被判为 WebView 套壳 | 中 | 上架失败 | 先走 TestFlight；强化原生能力（分享、离线数据管理、手势）；提交时说明「离线数据工具，非网站镜像」 |
| APP 备案拿不到/周期长 | 中 | 无法在国区上架 | 先 TestFlight 或 PWA；备案与开发并行启动 |
| 没有 Mac / Xcode 版本跟不上 | 高 | 完全阻塞 | 提前租 MacinCloud 或用 Codemagic 云端构建（可走 CI，但首次签名仍需人工） |
| 刘海与底部条适配遗漏 | 中 | 内容被挡 | 用 `tools/layout_audit.mjs` 加 iPhone 尺寸矩阵（375×667、393×852、430×932） |
| 静态包 + WebView 首屏偏慢 | 低 | 体验差 | ECharts 已独立 chunk，首屏不加载；iOS 上额外验证冷启动 |
| 审核反复（隐私清单、权限描述） | 中 | 延迟 | 一次把 `PrivacyInfo.xcprivacy`、`Info.plist` 权限文案写全 |

---

## 6. 验收清单（DoD）

- [ ] 模拟器 + 至少一台真机（含刘海机型）冷启动 < 2s，首页可直接查询
- [ ] 8 个 iPhone 尺寸全部通过 `tools/layout_audit.mjs`，无溢出、无裁切、无折行
- [ ] 查询页 / 结果页 / 图例 / 抽屉在深色与日常两套配色下都验过
- [ ] 左滑、下拉返回可用；「‹」与「修改」命中区 ≥ 44×44
- [ ] 输入城市不触发页面缩放；键盘弹起后输入框可见
- [ ] 分享图能通过系统分享面板发出（微信/相册）
- [ ] 离线数据更新（Gitee 拉包）在真机网络下成功，断网时给得出人话提示
- [ ] 版本号四处一致：`version.json` / `__version__` / gradle / `Info.plist`
- [ ] 断网冷启动仍可用（核心功能不依赖网络）

---

## 7. 明确不做（本期）

- 不做 iOS 专属视觉稿：同一套「站牌 × 时刻表」直接复用，避免两端走偏
- 不做推送、Apple 登录、iCloud 同步
- 不做 iPad 分栏布局（先按大号手机处理）
- 不改数据层：iOS 与 Android 用同一份静态包与同一套 `manifest.json`

---

## 8. 需要你定的三件事

1. **分发目标**：只自己用（免费 7 天签名/模拟器）？给朋友（TestFlight，99 美元/年）？还是公开上架（要备案 + 审核）？
2. **Mac 从哪来**：借一台 / 租 MacinCloud / 用 Codemagic 云端（三者在工期与月成本上差很多）。
3. **是否并行做 PWA**：一周内能上线、零成本，可以先回答「iPhone 上到底有没有人用」，再决定要不要为 iOS 花 99 美元和备案的功夫。
