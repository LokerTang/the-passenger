# 换托管到 Cloudflare Pages

现在这座 PWA 放在 WorkBuddy 托管上（`https://rail-weekend-trip.app.workbuddy.host/?sharecode=…`）。
它能用，但两个特性不适合长期公开：**裸域名 403**、**靠首访下发 Cookie 才放行子资源**，
清一次 Cookie 或换个浏览器就得重新点完整链接。

这份文档是「想换的时候照着做」的清单 —— 代码不用改，只换部署目标。
脚本已经写好：`tools/deploy_pages.mjs`。**没执行过任何步骤**，Cloudflare 账号还是要你自己开。

---

## 1. 为什么是 Pages

官方免费档（2026-08 价目，实测时会再核一次）：

| 项 | 免费档 |
|---|---|
| 静态请求 / 带宽 | **不限**（官方原文 unlimited requests & bandwidth） |
| 构建 | 500 次/月，1 个并发，单次 20 分钟 |
| 站点文件数 | 20,000 |
| 单文件 | 25 MiB |
| 自定义域名 | 每项目 100 个 |

我们的包：**47 个文件 / 4.5 MB / 最大 1.0 MB**（echarts 那个 chunk）。
每版重传一次，一年也碰不到任何上限，且静态请求不计费 —— 朋友点多少次都不花钱。

## 2. 唯一的真问题：`*.pages.dev` 在国内不稳定

`pages.dev` 这个共享域名在国内**间歇性**打不开（不同地区、不同时间结果不一样；
2026 年的公开测试记录里大量条目是「间歇性」，也有「已屏蔽」的）。`workers.dev` 同理。

两条路：

1. **绑自定义域名**（推荐）：Pages → Custom domains → 加一个你自己的子域
   （如 `trip.你的域名.com`），DNS 交给 Cloudflare（橙色小云朵代理）。
   走同一个 CDN，国内可达性明显好于 `pages.dev`，但仍**不保证** ——
   海外节点回源，延迟通常 100–300 ms。
2. 想再快就得国内节点，那要 **ICP 备案 + Cloudflare 中国网络（企业版）**，
   对个人项目不现实。这一条在小程序、iOS 那份文档里也是同一个结论：
   绕不开的是备案，不是技术。

**别在没有自定义域名的情况下把 `pages.dev` 链接发给朋友**，会有一半人打不开。

## 3. 一次性准备（只有第一次）

```bash
cd frontend
npm i -D wrangler            # 约 30 MB，只在这一步
npx wrangler login           # 浏览器授权；国内可能反复弹验证，重试即可
npx wrangler pages project create the-passenger --production-branch=main
```

项目的生产分支定成 `main`，以后每次部署都往这个分支推，
`pages.dev` 的正式地址才不会被算成「预览部署」。

## 4. 每次发版之后（顺序很重要）

```bash
# 1) 打桌面包 + APK、发 Gitee Release（它内部会跑 vite build，把 dist 换成桌面版）
python tools/make_release.py <版本> --apk release/ThePassenger-v<版本>-android.apk \
    --notes docs/release-notes-<版本>.md --publish

# 2) 重建移动包（必须在第 1 步之后，否则 dist 是桌面版）
cd frontend && APP_VERSION=<版本> npm run build:mobile && cd ..

# 3) 先体检再发
node tools/deploy_pages.mjs --project the-passenger --dry-run
node tools/deploy_pages.mjs --project the-passenger

# 4) 验一遍（含断网重开）
node tools/pwa_check.mjs --url "https://<你的域名或项目>.pages.dev/?mobile=1"
```

第 3 步的 `--dry-run` 不是客套：它会读 `dist/build-meta.json`，
**发现是桌面版（`static=false`）就拒绝上传**，并告诉你该重建什么。
这个坑在 0.4.0 发版时差点踩到 —— `make_release` 会把 `frontend/dist` 就地换成桌面包，
而两个构建的 `index.html`、`sw.js`、`manifest.json` 名字一模一样，光看文件列表分不出来。

## 5. 迁移时会发生什么（提前告诉朋友）

换域名 = 换 origin，浏览器按 origin 隔离存储，所以：

- **主屏幕图标要重加一次**（旧图标指向旧域名，旧域名关掉后打不开）
- **本机设置会清空**：`tp.v1.lastQuery`（上次查询）、`tp.v1.theme`（外观）、
  `tp.v1.pwaTip` 都不再可见；IndexedDB 里下载过的离线数据包也要重新下
- **旧 sharecode 链接作废**（下线 WorkBuddy 应用后 403）
- **访问统计不断档**：计数打的是 Abacus 的第三方地址，与站点 origin 无关，
  前后数据会连在一起

建议做法：先把新域名跑通、发一轮给两三个人确认能开，再下线旧的；
两个链接可以并存一段时间，互不影响。

## 6. 回滚

Cloudflare 侧不用重建项目 —— WorkBuddy 那边只要不主动下线，旧链接一直有效。
出问题时把新链接撤掉、继续发旧链接即可，代码和仓库都不受影响。

## 7. 没变的四件事

- `sw.js` 缓存版本仍由 `?v=<版本>` 控制，换域名后第一次访问会重新预缓存外壳
- 数据清单同域优先（`dist/mobile-data/manifest.json`），所以换域名不影响「离线数据」
- 图标、manifest、iOS meta 都不用动
- 桌面端、APK 与托管无关，不受这次迁移影响
