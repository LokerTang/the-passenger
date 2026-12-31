# 高铁旅人 · The Passenger

> 以**车程**丈量周末，而不是公里。

选一个城市，选一个「高铁直达几小时以内」，然后看看那些你叫不出名字的县城都在哪儿。

不卖票、不抢票、不推送余票。它只回答一个问题：**这个周末，我能去哪些没去过的地方。**

支持 Windows 桌面端、网页 PWA（手机加到主屏幕可离线打开）与 Android APK。

![界面](docs/screenshot-v0.7.1.png)

<sub>深圳出发、3 小时以内：60 个站、40 个区县。默认按省份展示可达范围，视野自动聚焦并锁定；点「查看明细」（或按空格）看省内车站。</sub>

![明细](docs/screenshot-detail-v0.7.1.png)

<sub>明细态：可达省份淡色描边，黛蓝菱形是可直达车站，可在可达范围内自由拖动缩放。</sub>

---

## 为什么做这个

我在深圳。周末想去周边走走，但打开地图，看到的是一圈以公里计的同心圆——那没有意义。

真正决定"能不能去"的不是 300 公里，而是"高铁 2 小时 40 分"。而热门攻略翻来覆去只有那几个网红目的地，那些藏在高铁线上的小县城——昆山、绩溪、婺源、阳朔、桐庐、龙游——没有人替你列出来。

**所以这个工具的输出不是"景点"，是"县市 + 车站 + 车次 + 票价"。** 剩下怎么玩，交给你。

---

## 它怎么工作

### 三段式漏斗

```
   深圳 + 3 小时
        │
        ├─ ① 地理粗筛（本地，0 请求）
        │     按 210km/h × 1.3 冗余算出半径，3411 个车站收敛到半径内的候选站
        │     这一步只用来"少发请求"，绝不用来砍结果 —— 不做数量截断
        │
        ├─ ② 逐城核对时刻表（限速抓取 + 本地缓存）
        │     关键发现：12306 会把车站自动扩展成整座城市 ——
        │     查「深圳北→东莞东」，返回的其实是深圳全城 ↔ 东莞全城的车次。
        │     所以一座城市只查一个代表出发站就够，请求量降到按站查的 1/10。
        │     v16 起抓取固定只扫 5 小时档（单城最多约 267 组线路），
        │     1–4 小时档由同一批车次按分钟截取、分别重算并分档写入缓存。
        │
        └─ ③ 聚合（本地，毫秒级）
              按每趟车真实的到达站归集，再组织成 省 → 市 → 区县 → 车站 → 车次
```

第二条是这个项目最重要的性能事实：**按城市查，而不是按车站查。**

### 车站 → 区县的归属

12306 的车站字典只告诉你「义乌站属于金华市」，但你想知道的其实是**义乌**。

所以项目自建了一份数据集（`backend/data/stations.csv`）：

1. 从 12306 拉全量车站字典（3411 站，含电报码与所属地级市）
2. 从阿里 DataV 拉全国省/市/区县行政区划（含中心点坐标）
3. 用「去方向后缀 + 去民族词 + 前后缀匹配」把站名对齐到区县，例如
   `绩溪北 → 绩溪县`、`石柱县 → 石柱土家族自治县`、`彭水西 → 彭水苗族土家族自治县`
4. 名称搞不定的站，写进 `backend/data/overrides.csv` 人工兜底

覆盖率：3411 站中约 47% 能定位到区县（其余本身就在市区，属正常）。区县判定直接决定"小县城"能不能被看见，这是整个项目最花心思的地方。

### 算法亮点

- **热度自适应的分层 SLA（增量 + EWMA）**：前端每次查询成功按出发城市打一个匿名计数（不认人、不存设备 id，DNT 生效）；后端不直接用累计值排名，而是以累计值为基线求每轮增量 `Δ = 当前 - 上次`（计数被重置时取当前值），维护近 7 天指数衰减分 `score = score·e^(-Δt/7天) + Δ`。首轮只建基线，避免早期累计锁死排名；`score` Top 6 / 其后 12 城 / 再后 10 城分别对应 T0 / T1 / T2 三档（5 / 7 / 10 天），其余有热度的落到 T3（13 天）；深圳、济南、邵阳、常州、西安五座亲友城市固定锁在 T0，不随热度排名降档；近 7 天加权样本不足 30 时回退手工分层表。读数带 2 次退避重试、并发 4；任一城市失败就整轮作废并沿用上次完整结果，不把残缺样本写进 6 小时缓存。
- **低产方向剪枝（阶梯 TTL + 复验配额）**：快照库里约三成 OD 方向确认没有直达车（空响应）。它们不再每轮重抓，而是按确认次数阶梯复用：首次确认 4 天、二次 7 天、三次及以上 14 天；超过 7 天未确认的旧空方向，每轮最多抽 3 条（按上次抓取时间最旧优先）绕过复用重新联网，专门用来及时发现新开直达车。任何窗口内只要出现过非空车次，永远优先于空响应；过期照常重抓，`empty_reuse_days=0` 可整体关闭。
- **可逆的快照瘦身（不靠手抄防呆 + 母本分离）**：分发快照只保留解析器 `SCHEMA` 实际引用的字段（0 号 `secret` 等置空，59 段结构不变），原始 119.5 → 27.9 MB、gzip 63 → **4.9 MB**，9717 对线路一条不丢；保留字段集合直接从 `parser.SCHEMA` 派生，解析器以后新增字段会自动纳入，不会出现「解析器要了但瘦身丢了」。清单写入 `slim / slim_version / kept_fields` 供排障与升级判断；真正的全量母本留在抓取库，用 `tools/backup_full_snapshot.py` 冷备到 `backups/`（不入库、不发 Gitee，可自行同步到私有存储）。
- **三段式漏斗 + 一次抓取五档派生**：地理粗筛宁松勿紧 → 并发抓取按城查而非按站查（请求量降到按站查的 1/20）→ 时长精筛聚合；只扫 5 小时档，1–4 小时档从同一批车次按分钟截断派生并分档缓存，换档 0 请求、五档口径一致。缓存键带城市、入口站、档位、日期与车种，入口站记在 meta 里，命缓存不额外联网。
- **一次中转估算（零额外请求）**：只用本地已缓存的别城 OD 拼 `A → 枢纽 → C`，两段限高速字头 X/G/T/K/D/C、同站换乘留 20 分钟（同城异站 60 分钟）、总时长不超过当前档位，只替代该档没有直达的城市（每档最多 30 个），零额外抓取量；结果明确标「估算」。
- **站标自愈体检**：`station_hsr` 负标记在构建快照 / 导出静态包前自动按 `od_cache` 反查 —— 有高速字头（X/G/T/K/D/C）正面证据的误标直接翻正，只由空响应推断且无证据的负标记删除回「未知」，有证据的保留；无法翻正风险，最坏只是回到未标记状态。
- **2026 版车次编排适配（v0.6.1）**：按 2026 版《列车车次编排规定》（第二批 2026-12-28 生效）把高速口径扩为 **X（>350 预留）/ G（350）/ T（300）/ K（200–250）/ D（动集）/ C（城际）** —— 注意 T/K 不再是普速，普速改为 Z/N/V；S（市郊通勤）明确**不纳入且以后也不加**。前端把 X/G/T/K 合并为一个「G/T/K 高速」标签，另留「D 动集」「C 城际」；结果缓存键升 `v19`（默认后缀 `XGTKDC`），中转估算、站标体检、静态导出与快照构建自动沿用同一口径。
- **离线快照的开箱即用与防封兜底（v0.6.2）**：桌面端首次启动的快照没有下载完时，查询会先等它就绪（最多 25 秒，超时给「正在准备离线数据」提示），不再在空库状态下直接整城探测+抓取；已有快照的桌面端每 12 小时比对一次清单版本，发新数据后后台增量导入（失败保留旧快照，不打扰用户）。交互查询在 7 天复用窗内找不到时，45 天内查过的同一对线路先复用并如实标 `reference_date`，不再为几十上百对旧线路现场全城抓取（构建/导出脚本显式设为 0，仍按未命中重抓刷新）。

---

## 关于限速：这一节请务必读

12306 的拦截是 **IP 级**的。实测：以 1.8 次/秒连续查询约 150 次后，所有请求（包括换新 Cookie、换新会话）都会被 302 重定向到 `error.html`，持续约 20–30 分钟。

所以这个项目把「礼貌」做进了架构里，而不是写在注释里：

| 机制 | 默认值 | 作用 |
|---|---|---|
| 令牌桶限速 | 桌面查询 0.8 次/秒；快照构建压到 0.33 次/秒 | 控制瞬时速率 |
| 占空比 | 桌面每 25 次歇 25 秒；快照构建每 20 次歇 45 秒 | 模拟真人浏览的间歇 |
| 拦截识别 | 302 / HTML / 验证文案 | 立刻停，不硬刚 |
| 熔断冷却 | 30 分钟 | 冷却期内不再发任何请求 |
| 双层缓存 | OD + 结果（按档位分存） | 一次查询填几百条，之后换档/重复查询直接复用 |

还有一条更重要的设计：**快照优先**。

用户第一次查询如果要从零抓几百条线路，既慢又容易踩线。所以项目支持把攒好的数据导出成 `snapshot.db`（发布时先裁剪未用字段再压成 `snapshot.db.gz` 放 Release，约 **4.9 MB**），桌面端**首次启动时后台联网下载并导入**（不随安装包分发，安装包因此从 ~99 MB 降到 ~22 MB）；下载期间可照常在线查询，缺失的部分由后台慢速补全（`scripts/build_snapshot.py`，可断点续传）。

如果你要自己建快照，建议：

```bash
# 一轮跑一个城市：只扫 5 小时档，速率 0.33 次/秒，单轮最多 280 个请求
python backend/scripts/build_snapshot.py --cities 深圳 --budget 280

# 跑完歇 25 分钟以上再来下一轮，或者换一座城市
python backend/scripts/build_snapshot.py --cities 广州 --budget 280

# 看现在攒到哪儿了（覆盖 + 参考日期）
python backend/scripts/report_coverage.py

# 把缓存导出成移动端静态包（1–5 档，逐城 JSON + 整包）
python backend/scripts/export_static.py
```

`--budget` 是这一轮请求数的硬上限：到点主动收工，而不是撞到风控才停。
中途被拦也没关系，已抓到都在库里，下一轮接着跑。

**让它自己跑**：`build_queue.py` 按**分层 SLA** 自动挑下一座城市 ——
T0（深圳/北京/上海/广州/杭州/成都 + 亲友城市济南/邵阳/常州/西安）5 天、T1 省会与热门
7 天、T2 长尾 10 天、T3 远西 13 天；其中深圳、济南、邵阳、常州、西安固定锁在 T0。
按「落后天数 / SLA 天数」选最超期的；同一天内没到 SLA 的城不刷。
单轮预算 280、请求速率不变，配合每小时一次定时任务即可覆盖每日新鲜度需求：

```bash
python backend/scripts/build_queue.py --by sla --budget 280            # 跑一轮
python backend/scripts/build_queue.py --by sla --budget 280 --dry-run  # 只说要跑哪座
```

**按真实热度调 SLA**：`--by sla` 读取前端匿名城市计数（`analytics.ts trackCity`，
每城一个 Abacus 计数器，不认人、不存设备 id，DNT 生效）。累计值只作基线，按增量
做 7 天指数衰减（EWMA）；近 7 天加权样本 Top 6 落 T0（5 天）、其后 12 城 T1（7 天）、
再后 10 城 T2（10 天）、其余有热度的 T3（13 天）；加权样本不足 30 或计数服务不可达时
自动回退上面的手工分层表；`--no-heat` 可强制不用热度。深圳/济南/邵阳/常州/西安
五城无论热度排名都被强制锁回 T0。`tools/visit_stats.py` 会多打印一张
「城市查询热度」表。**低产方向剪枝**：确认无直达（空响应）的 OD 方向按确认次数
阶梯复用（首次 4 / 二次 7 / 三次及以上 14 天），超过 7 天未确认的旧空方向每轮最多
抽 3 条最旧优先重新联网复验，出现非空结果或过期照常重抓（`empty_reuse_days`、
`empty_probe_days`、`empty_probe_budget` 可调，`empty_reuse_days=0` 关闭）。

口径与背后的供给账见 [`docs/数据采集与限速策略.md`](docs/数据采集与限速策略.md)，
每轮结果记在 [`docs/数据覆盖-流水.md`](docs/数据覆盖-流水.md)。

## 发版

```bash
# 默认双源发布：Gitee 主（国内直连）+ GitHub 镜像/备份
export GITEE_TOKEN=xxxx          # Gitee 令牌（勾 projects 权限）
export GITHUB_TOKEN=xxxx         # GitHub 令牌；fine-grained 给 Contents 读写，或 classic 勾 repo

# ① 发应用版本（桌面 zip + Android APK + 重建 PWA）—— 推荐一条命令
python tools/release_all.py 0.7.1 --notes docs/release-notes-0.7.1.md
# 内部顺序：bump 三处版本号 → check.py --full → gradlew 打 APK → make_release --publish
#           → 用已发布整包搭临时 public 目录重建移动包 frontend/dist（不改工作区 static-data）
# 跑完后仍需人工部署 PWA（workbuddy_sites_deploy）+ pwa_check 验收，脚本会打印命令

# ② 只发数据版本（离线数据包 + 桌面快照 + 用新数据重建 PWA；不改 APP 版本号）
python tools/publish_data.py --notes "v0.7.0 离线数据：35 城 / 9834 站"
python tools/publish_data.py --from-next --notes "..."    # 定时任务产出在 release/mobile-data-next.json 时

# ③ 只同步版本号（一般不用单独跑，release_all 已包含）
python tools/bump_version.py 0.7.1

# ④ 底层脚本（排查/应急，仍可单独用）
python tools/make_release.py 0.7.1             # 只构建：出 zip + 更新 version.json
python tools/make_release.py 0.7.1 --upload    # 构建 + 提交打 tag + 双平台建 Release 传附件（不推 main）
python tools/make_release.py 0.7.1 --publish   # 一条命令发完：上面全做 + 双平台推 main（含 APK 用 --apk）
python tools/make_release.py 0.7.1 --host gitee --publish   # 应急单发 Gitee
python tools/make_release.py 0.7.1 --host github --publish  # 应急单发 GitHub
```

产物是 `release/ThePassenger-v0.7.1-win64.zip`，Release 页主入口在
`gitee.com/loker2077/the-passenger/releases`，镜像在 `github.com/LokerTang/the-passenger/releases`。
`version.json` 的 `page` / `package.url` 永远写 **Gitee 主地址**（老客户端只读这两个字段，
无需升级就走 Gitee），`page_mirrors` / `package.mirrors` 写 GitHub 备地址（新客户端下载失败时回退）。
`--publish` 的顺序是刻意这样排的：

1. 提交并推 **tag** 到两个平台（tag 不会触发客户端更新）
2. 双平台建 Release、上传 zip/APK/二维码、各自验证下载地址与大小
3. 最后才推 **main**（先推 GitHub 镜像、最后推 Gitee 主源）—— `version.json` 一上线，老用户立刻能看到新版本

反过来先推 main 的话，会出现"用户看到更新、点下载却 404"的空窗。同理，重试上传用
`--upload --skip-build`，复用已有 zip，不重新构建。

> **配额与保留策略**：Gitee 仓库附件配额 1 GB、单附件上限 100 MB（当前桌面 zip 约 99 MB，
> 接近上限；脚本 >95 MB 告警、>100 MB 直接拒绝上传）。发版成功后会自动清理旧附件：
> 两个平台都只保留最新 **3 套**应用版本安装包与最新 **3 份**离线数据包；`data-manifest`
> 固定清单 Release 永不清理。也可手动 `python tools/prune_releases.py [--apply]`（默认只预览）。

> ⚠️ 重发时务必确认 `version.json` 里的 sha256/size 与**实际上传的 zip** 一致。
> 曾经在 `--skip-build` 下漏提交 version.json，导致清单指向旧包、客户端校验失败；
> 现在脚本已改为幂等（无变更跳过提交、tag 已存在跳过重打），但仍建议发完核对一次。

客户端只读仓库里的 `version.json`（Gitee raw 主源，失败回退 jsDelivr / GitHub raw），
不打 API、不受限流；下载优先 Gitee、失败按 `package.mirrors` 换 GitHub 镜像；下载后校验 SHA256，
替换交给一个独立脚本在退出后执行（exe 自己被锁着，不能原地覆盖）。

> GitHub Release 正文不放网页版 PWA 地址链接，改用二维码：`make_release.py` 会自动把
> `docs/qr-link.png` 作为附件 `qr-link.png` 上传，正文里引用该 release 附件地址即可。

> 快照文件百 MB 级（存的是原始响应，便于解析器升级后零网络重算），因此不进 Git 仓库。
> 本地构建后放在 `backend/data/snapshot.db`；**安装包不再内置它**，发布流程用
> `tools/publish_desktop_snapshot.py` 先导出 slim 副本（清掉解析器不用的字段，
> 如 `secret` 占 payload ~60%，线路一条不丢）再压成 `snapshot.db.gz`（约 4.9 MB）
> 上传到 Release，桌面端首次运行后台下载并导入（本地已有快照标记时每 12 小时比对一次清单，
> 有新版本就后台增量导入，失败保留旧数据）。

**脚本内部做了什么**（`release_all.py` / `publish_data.py` 已按这个顺序串好，手工兜底时按此检查）：

1. **发版前体检**：`python tools/check.py --full --blackbox`（单测 + 集成 + 前端数据层 +
   静态包体检 + 黑盒体检 + **网页 PWA 跨域下载 E2E** + **桌面 exe 启动冒烟**，
   见 [`docs/黑盒测试.md`](docs/黑盒测试.md)）
2. **Android APK**：`cd frontend && APP_VERSION=0.7.1 npm run sync:android`，再
   `gradlew assembleDebug`（需 JDK 21 + Android SDK），复制为
   `release/ThePassenger-v0.7.1-android.apk`，随 `make_release.py --apk ...` 一起上传。
   `release_all.py` 会自动做这些并透传 `--apk`
3. **离线数据包 + PWA**：`python tools/publish_mobile_data.py --bundle release/mobile-data.json --notes "..."`
   双源上传到 Gitee 与 GitHub Release（数据包独立 tag `data-<版本>`，`bundle_url` 写 Gitee、
   `bundle_mirrors` 首位写 Gitee API 跨域下载地址、另含 GitHub 地址）并更新
   `mobile-data/manifest.json`；同时覆盖上传 Gitee 固定 `data-manifest` Release 里的
   `manifest.json`（带 CORS，网页 PWA 读取最新清单用）。`publish_data.py` 会把移动数据、
   桌面快照、**用已发布整包搭临时 public 目录并重建 `frontend/dist`**（只写临时目录
   `frontend/.publish-public/`，不动 `frontend/public/static-data`）
   串起来；之后人工部署 PWA 并跑 `node tools/pwa_check.mjs --url "..."` 验收
   （`make_release.py` 会把 `frontend/dist` 换成桌面包，所以 PWA 必须最后重打）
4. **桌面首次运行快照**：发版前按需 `python tools/backup_full_snapshot.py` 把抓取库
   冷备为未裁字段的全量母本（`backups/`，不入库不发布）；`python tools/publish_desktop_snapshot.py --notes "..."`
   先把 `backend/data/snapshot.db` 导出 slim 副本（自动裁剪未用字段）再压成
   `snapshot.db.gz`（约 4.9 MB）双源上传（tag `snapshot-<版本>`，`url` 写 Gitee、
   `mirrors` 写 GitHub），并把清单覆盖上传到两个平台的固定 `snapshot-manifest` Release；
   桌面客户端首次启动读取该清单下载、校验 sha256 后解压导入本地缓存。安装包已不再内置
   `snapshot.db`，不发这一步时首次启动拿不到快照（在线查询仍可用，可稍后重试）。
   CI 的 `data-layer` job 会读取 `desktop-snapshot/manifest.json` 下载同一份快照现导出静态包
   并跑数据层测试

最近一版：**v0.7.3**（2026-12-31）—— 修复发版把工作目录 `static-data` 回填成已发布
旧包、导致数据调度连续 0 请求空转的问题；PWA 与 APK 构建改用临时 public 目录
（`TP_PUBLIC_DIR`），不再改动工作目录的 `static-data`。
详见 [发行说明 v0.7.3](docs/release-notes-0.7.3.md)，上一版见
[发行说明 v0.7.2](docs/release-notes-0.7.2.md)。

---

## 事故复盘：2026-12-31 发布回填 `static-data` 导致数据调度连续空转

**现象**：当天的每小时「数据覆盖推进」定时任务连续 **4 轮**（13:09 / 14:29 / 15:09 / 16:29）
发出 0 个请求、无导出，数据版本卡在 `202612311233`。每轮都选中同一批城市——南宁 / 呼和浩特 /
贵阳（工作区静态包里的参考日期停在 12-25 / 12-25 / 12-26，滞后 5–6 天），但它们的 5 小时档
候选（178 / 192 / 228 组）全部命中当天 10:24 / 11:09 / 12:12 刚抓完的 `reach_cache`
（3 天复用窗口内），于是 0 请求；脚本按规则试满 3 座收工，下一小时原样重演。

**时间线**：

| 时间 | 事件 |
|---|---|
| 10:24 / 11:09 / 12:12 | 定时任务正常推进：南宁、呼和浩特、贵阳依次补刷成功并导出 `202612311233`（贵阳 +3 点，整包 9843 点），五档 `reference_date` 均为当天新鲜值 |
| 12:50 | **v0.7.1 发版**：`release_all.py` 最后一步调用 `materialize_static_data()`，用已发布的 `release/mobile-data.json`（旧包 `202612310936`）整目录覆盖 `frontend/public/static-data` |
| 13:09 / 14:29 | 定时任务按 `static-data` 的参考日期判定三城滞后 5–6 天 → 选中后全命中新缓存 → 0 请求；流水日志已记下「static-data 被外部进程写回旧版，待人工核对」 |
| 15:08 | **v0.7.2 发版**：同一个 `materialize_static_data()` 再次把 `static-data` 整目录覆盖成旧包 `202612310936` |
| 15:09 / 16:29 | 继续 0 请求空转（共 4 轮） |
| 17:02–17:06 | 修复 `51c3fab`（发布构建改用临时 public 目录）并发布 **v0.7.3**（versionCode 730）；工作区 `static-data` 恢复为调度/导出自己的产物 |

**根因**：

1. **两个流程共享同一个可变目录、语义冲突**：`frontend/public/static-data` 既是定时任务
   写出的工作产物、也是调度器 `build_queue.freshness()` 判城市新旧的**唯一依据**
   （`exported_points()` 同样读它），却被发布脚本当成「构建用中间目录」擅自回填；
   发布动作改写了调度器的输入，且两边没有任何互斥或版本校验。
2. **回填写入的版本比工作区旧**：发布用的 `release/mobile-data.json` 是上一次对外发布的包，
   而定时任务已在工作区导出了更新的 `202612311233`；一覆盖等于把调度器的参考日期拨回去。
3. **调度器判新鲜度不看实际缓存，空转又没有熔断**：`reach_cache` 里三城当天已刷成新鲜，但
   `freshness()` 只看 `static-data` 的 `reference_date`；「试满 3 座即收工」不会换下一座城，
   0 请求也不触发导出，参考日期永远刷新不了 → 每小时复现死循环；连续 0 请求没有告警，
   流水日志里的「版本不一致」提示也没有升级为失败。

**修复（v0.7.3）**：

- 发布构建不再碰工作区 `static-data`：`static_sync.prepare_publish_public()` 把 `frontend/public`
  复制到临时目录 `frontend/.publish-public/`，**仅把其中的 `static-data` 替换为已发布整包**；
  `vite.config.ts` 读取 `TP_PUBLIC_DIR` 作为 `publicDir`，Android APK（`sync:android`）与 PWA
  构建共用这份临时 public，结束后 `finally` 清理；`release_all.py` / `publish_data.py` 均改走该路径。
- 新增单测锁定：发布构建不改工作目录 `static-data`、`TP_PUBLIC_DIR` 注入与临时目录清理。
- 数据口径不变：PWA / APK 里烤的仍是已发布整包；工作区 `static-data` 只由定时任务与
  `export_static.py` 写。

**教训（已固化为约定）**：

- **工作目录里的状态只能有一个所有者**：调度产物 `static-data` 只由导出流程写；构建需要的
  变体数据（已发布整包）一律放临时目录、用环境变量注入、用完即删。
- **构建脚本不得回写它的输入目录**，尤其是别的自动化还要读取的目录。
- 两个自动化共用工作区时，发版前后核对 `release/mobile-data-next.json` 与
  `frontend/public/static-data/index.json` 的 `data_version` 是否一致；流水日志一旦出现
  「被外部进程写回旧版」这类不一致，应升级为显式告警而非继续空转。

---

## 快速开始

### 环境

- Python 3.11+
- Node.js 18+

### 开发模式

```bash
# 1. 后端
cd backend
python -m venv ../.venv
../.venv/Scripts/pip install -r requirements.txt   # Windows
../.venv/Scripts/python -m uvicorn app.main:app --port 8000

# 2. 前端（另开一个终端）
cd frontend
npm install
npm run dev        # http://localhost:5173
```

首次运行会自动构建内存索引；车站数据集已经随仓库提供，无需重新生成。

### 离线模式（验证 / 截图 / 断网演示）

只想看界面、跑测试或截图时，用环境变量强制离线，绝不碰 12306：

```bash
cd backend
TP_OFFLINE=1 ../.venv/Scripts/python -m uvicorn app.main:app --port 8000
```

离线模式下只读本地缓存：命中就出结果，未命中的线路记为 `offline_miss` 跳过、不去抓。

> `TP_OFFLINE` 的优先级**高于**设置面板 / `config.json` 里的 `offline` 开关——
> 它是操作者的显式指令。曾经这里是反的（config.json 会把它覆盖回 false），
> 导致"离线验证"其实在真实联网抓取；现已修正。
> 要确认自己真的在离线：查询后看 `offline_miss` 是否 > 0，且日志里没有
> `查询端点已发现` / `占空比休息`。

### 重新生成车站数据集

```bash
python backend/scripts/build_station_dataset.py --offline
```

（`--offline` 用 `backend/data/raw/` 里的缓存，不带该参数则联网补全区划文件。）

### 打包成 exe

```bash
cd frontend && npm run build && cd ..
.venv/Scripts/pyinstaller desktop/the-passenger.spec --noconfirm
# 产物：dist/ThePassenger/ThePassenger.exe
```

打包后的程序：启动本地服务（仅监听 127.0.0.1 随机端口）→ 用系统 WebView2 开原生窗口。
数据库默认落在 `%LOCALAPPDATA%\ThePassenger\`，可在「设置 → 数据存放位置」里改到任意目录（改动后自动迁移、源目录不残留）。

---

## 项目结构

```
backend/
  app/
    api/routes/       HTTP 层：只做参数解析与响应格式化
    services/         业务层：漏斗编排、聚合、任务管理、一次中转估算（transfer.py）
    crawler/          12306 客户端：会话、端点发现、解析、限速
    repos/            数据层：车站索引、SQLite 缓存
    core/             配置、错误体系、结构化日志
  data/               stations.csv / regions.json / overrides.csv
  scripts/            数据集构建、快照构建、覆盖队列/报告、静态数据导出
  tests/              单元 / 集成测试（缓存键、5h 派生档位、SLA 调度、更新脚本等）
frontend/             Vue 3 + Vite + ECharts（桌面 + 移动 PWA + Capacitor Android）
  src/composables/    查询状态机 / 天气 / 离线数据 / 在线更新 / 设置 / 收藏（从 App.vue 拆出）
  test/               前端 node 测试（覆盖层、更新流、天气键、返回栈、深链与卡片、天气直连）
desktop/              pywebview 壳 + PyInstaller 配置
tools/                发版（release_all / bump_version / make_release）、数据发布（publish_data /
                      publish_mobile_data / publish_desktop_snapshot）、体检与 E2E（check /
                      blackbox_check / e2e_pwa_download / desktop_smoke / pwa_check / layout_audit）
docs/                 数据覆盖、限速策略、测试、黑盒体检、部署 runbook、发行说明
```

分层原则：控制器不写业务逻辑，服务层不碰 HTTP 类型，解析器是纯函数。

---

## 数据来源与合规

- 数据来自 12306 的**公开查询页面**，仅用于个人出行参考
- **不提供**任何购票、代购、抢票、候补能力，不与 12306 账号体系交互
- 请求频率严格控制在人工浏览量级，被拦截即停止
- 不转售数据，不提供公开 API 服务
- 界面与文档均标注：实时余票与票价请以 12306 官方为准
- 地图底图含台湾、香港、澳门，边界数据符合中国标准

本项目采用 MIT 协议。使用即表示你了解并自行承担抓取行为带来的风险。

---

## 已知限制

- **数据覆盖是逐渐攒出来的**：仓库不附带原始快照，需要本地跑 `build_snapshot.py` 抓取，生成的快照在调图周期内可跨日复用。当前离线数据为 **35 城 / 9834 站**（1–5 档合计，数据版本 `202612311737`；OD 库覆盖 40 座出发城市，含邵阳、常州、苏州、东莞、佛山与无锡），进度见 [`docs/数据覆盖.md`](docs/数据覆盖.md)
- 每个目的地城市只查 1 个代表站（优先选**已确认有高铁停靠**的站，其次才看站名像不像枢纽），少数只在小站停靠的车次可能漏掉
- 遇到问题先看 [`docs/常见问题.md`](docs/常见问题.md)（图标变白板、闪退、查询慢都在里面）
- 坐标：2387/3411 站已用真实站址；其余 1024 站（多为 2021 年后新开站）仍用区县/城市中心近似（466 站区县中心 + 558 站城市中心），边界附近会有几十公里误差（不影响可达判定，粗筛留了 1.3 倍冗余）。静态包新增 `precision` 字段标明 `station/county/city`；无公开权威站址源，暂无法自动补齐
- 全国重名站极多（黄村、通州西、沙河、军粮城北…），按站名匹配真实坐标可能串到外省同名站。构建期做了两级校验：一是离区县/城市中心过远即拒绝，二是离**本省**任何中心超过 140km 即判定跨省串位。宁可回落到区县中心，也不让一个站跑到千里之外
- 区县归属靠名称匹配，极少数新建站或同名站会落到市级
- 折扣：12306 列表接口只给 `yp_ex` 浮动票价「有无」标记、不返回原价，无法计算折扣率 —— 因此界面不展示折扣、`discount` 恒为 `null`（`test_aggregate.py::test_discount_marker_never_becomes_fake_rate` 锁定不臆造假折扣）；需要折扣率得另查明细
- 首次查询未缓存的城市会慢：v16 起任何档位首查都按 5 小时档扫描（深圳约 189 组、武汉最多 267 组，0.8 次/秒 + 间歇休息约数分钟），之后同城换档与重复查询直接命中缓存；换来的是切档 0 请求、五档口径一致。等待期间首条线路完成即回传渐进点，地图与桌面列表随抓取同步补全
- 交互查询有旧缓存兜底：优先用 7 天内数据；没有时复用 45 天内查过的同一对线路（界面标 `reference_date`，车次可能微调），避免为少量旧线路整城现场抓取触发风控。构建快照/导出静态包不受此兜底影响（仍把旧缓存算未命中刷新）
- **一次中转是估算**：只用本地已缓存的别城 OD 拼「A → 枢纽 → C」，两段均限高速字头 X/G/T/K/D/C（不含 S 市郊）、同站换乘留 20 分钟/同城异站 60 分钟、总时长不超过当前档位，且只替代该档没有直达的城市（每档最多 30 个）。未校验接续购票、站台与当日余票；缓存里没有的枢纽线路不会为它发请求
- **天气**：Open-Meteo 实时 + 16 天每日预报；30 分钟缓存，上游失败时回落到 24 小时内的旧缓存并标 `stale`。桌面端「晴好优先」按查询日期当天的目的地天气排序（不隐藏任何地方），移动端按当前天气排序；预报窗口外不臆造天气
- 离线数据档位缓存键为 `v19|城市|入口站|分钟|日期|车种`（车种为 `X/G/T/K/D/C` 的子集，按速度从高到低拼接；入口站由上次选站记在 meta，读缓存不额外联网）；`reference_date` 为空表示全部是当天新抓数据。Android APK 与网页 PWA 都支持页内「离线数据」更新：清单多源取最新（原生 Gitee raw / Gitee CORS 清单 / jsDelivr / GitHub raw；网页同域清单 + Gitee CORS 清单 + CDN/GitHub 兜底），首个有效结果到达后只补看 0.7 秒不无限等慢源；数据包主源 Gitee、备源 GitHub，下载失败或 sha256 不符自动换源；静默检查每日最多一次；网页端资源本身仍随部署更新
- **Gitee 附件限制**：免费仓库附件总配额 1 GiB、单附件 100 MB。桌面安装包已拆掉 `snapshot.db`（zip 约 22 MB）；快照 slim 后 `snapshot.db.gz` 约 4.9 MB，余量充足。发布脚本在 >95 MB 时告警、>100 MB 时拒绝上传；历史附件按保留策略自动清理（每个平台各留最新 3 套安装包 / 3 份数据包 / 3 份桌面快照）
- **桌面首次启动需要联网下载快照**：首次启动（或本地库里还没有快照标记）会在后台从 Gitee 主源 / GitHub 镜像下载约 4.9 MB 的 `snapshot.db.gz`，sha256 校验后解压导入；此时发起查询会先等快照导入完成（最多 25 秒，超时提示稍候再查），不会在空库状态下直接整城抓取；下载失败时界面显示卡片可重试，下次启动也会自动重试。已有快照的桌面端每 12 小时比对一次清单版本，发新版数据时后台增量导入（失败保留旧数据）。已有本地数据的老用户升级不受影响
- 「离线模式」是**不抓新数据**，不是断网保证：它只读本地缓存，未命中的线路直接跳过。想验证完全离线的行为，用开发说明里的 `TP_OFFLINE=1`
- **桌面端本地缓存按代清理（不按日期）**：同一 `(出发站,到达站)` 线路或同一查询维度**出现更新数据后**才删除旧代；从未更新过的老数据永远保留。启动后台延迟 60 秒跑一次、之后写入防抖 30 秒再跑；不自动 VACUUM（删行后的空闲页会被后续写入复用）。需要立刻缩小文件时手动跑 `python tools/compact_db.py --yes`（先备份到 `backups/`）；手动预览清理 `python tools/gc_cache.py`。规则与边界见 [`docs/本地缓存清理-详细设计.md`](docs/本地缓存清理-详细设计.md)

## Roadmap

已完成：

- [x] 可达性地图（散点 + 时长渐变 + 点击定位）
- [x] 冷启动快照 + 断点续传 + 请求预算/冷却闸
- [x] 按城市查询（请求量降到按站查的 1/20）
- [x] 代表站改为"已确认真有高铁"的站，不再靠站名猜
- [x] 应用图标（小火车 + 彩色风车）
- [x] 在线更新（检查 / 下载校验 / 重启生效）
- [x] 数据目录可配置 + 迁移；离线模式；设置面板 + 快捷键 + 关于页
- [x] 时刻表跨日复用（第二天打开不再重抓）
- [x] 首末班时间展示（每张卡片「首班 xx · 末班 xx」）
- [x] 站点坐标精修为真实站址（2387/3411 站，其余回落中心近似）
- [x] 代表站规则改为「站名以城市名开头即按主站算」，修掉昆明这类被乡镇站抢位的问题
- [x] 车站坐标串位修正（200 站）+ 构建期两级锚点校验，防止同名站互相覆盖
- [x] 一键生成分享图（地图 + 统计合成 PNG）
- [x] 地图改为「概览 / 明细」两态：概览自动聚焦可达省份（淡色、锁定视野），明细看红点车站、可在可达范围内自由漫游（空格切换）
- [x] 时长档位收敛到 1–5 小时整数档（去掉半小时档与 6 小时档，减少无谓的数据抓取）
- [x] 去掉候选站 600 硬截断（真正预算由 max_pairs 兜底；济南 5 小时覆盖城市从 62 恢复到 233）
- [x] 深色主题（日常 / 深色 / 跟随系统）+ 移动端外观抽屉；控件色与文字色拆分
- [x] 移动端查询页、结果列表与 8 尺寸排版体检（`tools/layout_audit.mjs`）
- [x] 网页 PWA（离线可开、加到主屏幕、分享卡）+ Android APK（物理返回键、离线数据更新）
- [x] 桌面端自动更新只替换 exe + `_internal`，失败可重试/关闭，不碰同目录个人文件
- [x] 档位架构 v16：只扫 5 小时档，1–4 小时档由同一批车次派生并分档缓存
- [x] 离线数据包 + 移动静态包一键部署 + 发版前黑盒体检
- [x] 覆盖调度分层 SLA + 单轮预算 280，按 `reference_date` 落后比例维护新鲜度
- [x] 网页 PWA 离线数据热更新（多源清单取最新 + 24h 静默检查，数据发布与发版解耦）
- [x] 首查等待体验：首条线路即回传渐进点，桌面列表随抓取同步补全（渐进卡片与正式结果同口径）
- [x] 一次中转估算（基于已缓存线路，桌面实时查询与离线导出同口径；结果明确标注估算）
- [x] 天气：16 天每日预报 + 本地持久化缓存/失败回落；桌面与移动「晴好优先」排序、卡片天气标签
- [x] 缓存键 v17 带入入口站（meta 提示，不增网络延迟）；缓存维护改为独立连接；超限裁剪补测试
- [x] CI 补后端单元/集成、前端纯逻辑单测与桌面/移动两套构建；前端 App.vue 拆 composables 与纯模块
- [x] 发布双源：Gitee 主 / GitHub 备（向后兼容清单 + 桌面/移动客户端回退与多源超时优化）；两平台各保留最新 3 套附件
- [x] 桌面快照与安装包拆分：安装包 ~99→~22 MB；首次运行后台下载 `snapshot.db.gz`（双源清单 + sha256 + 解压导入 + 失败重试）
- [x] 快照瘦身：导出时裁剪解析器未用字段（`secret` 等，保持 59 段结构）、gzip 从 ~63 MB 降到 ~4.9 MB（原始 ~119→27.9 MB，9717 对线路一条不丢）；`SLIM_KEEP_FIELDS` 从解析器 SCHEMA 派生防漂移；清单带 slim 元信息；`tools/backup_full_snapshot.py` 可冷备未裁字段的全量母本
- [x] 按真实查询热度调 SLA（累计计数增量 + 7 天 EWMA 衰减，重试/完整样本才覆盖，样本不足回退手工表）；低产方向剪枝升级为阶梯复用（4/7/14 天）+ 每轮最旧优先复验配额（默认 3 条）
- [x] 数据层遗留：`station_hsr` 构建/导出时自动体检翻正；折扣率复核确认列表接口无原价、锁定不展示假折扣；坐标精度 `precision` 随包导出
- [x] CI 增加 `data-layer` job：读已发布快照 sha256 校验 → 真实导出静态包 → `test:data` + `audit_static.py`
- [x] 适配 2026 版《列车车次编排规定》：车种扩为 X/G/T/K/D/C（T/K 成为高速、S 市郊永久不纳入）；前端合并「G/T/K 高速」标签；缓存键 v19（默认 `XGTKDC`）
- [x] 发版/数据发布脚本一体化（`release_all.py` / `publish_data.py` / `bump_version.py`）；两条真实 E2E（网页 PWA 跨域下载数据包、桌面 exe 启动冒烟）接入 `check.py --full --blackbox`
- [x] 本地缓存按代清理（更新才删旧代、未更新永不动、不按日期、不自动 VACUUM；`tools/gc_cache.py` / `compact_db.py`）
- [x] 「周末去哪儿」随机推荐 + 分享主选链接（M1：静态包本地抽取、设置可开「避开去过的县」、中转降权、桌面 `B` 快捷键）
- [x] 地图站点配色/形状调整：黛蓝菱形（`--map-station`，深色主题另配浅蓝）
- [x] 网页 PWA 离线数据下载改走 Gitee API 跨域地址（修复 iOS 主屏幕 PWA 报 `Load failed`）
- [x] 发布构建改用临时 public 目录（`TP_PUBLIC_DIR`），不再回写工作区 `static-data`（修复 2026-12-31 数据调度连续空转，v0.7.3）

待办：

- [ ] 剩余约 1024 站真实站址补齐（无公开权威站址源；已用 `precision` 标注近似来源，补录 `station_geo.json` 后可重跑构建）
- [ ] 往返组合与过夜可行性（首末班已展示，反向查询 + 当天往返判定）
- [ ] 双城串联行程（两天一夜串相邻小城，依赖往返与中转能力）
- [ ] 「周末去哪儿」M2/M3：天气加权、偏好标签、节日主题（M1 已上线，详见 [docs/周末盲盒-详细设计.md](docs/周末盲盒-详细设计.md)）
- [ ] 行程小抄 / 分享卡升级（去程推荐车次、返程、票价、天气）
- [ ] 数据扩城到 50–100 城（按实际热度定顺序）
- [ ] iOS 壳（见 `docs/ios-开发计划.md`，按验证结果再定）

## License

MIT
