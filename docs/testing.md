# 测试约定

一句话：**改完代码先跑 `python tools/check.py`，提交前跑 `--full`，发版前跑 `--full --blackbox`。**

```bash
python tools/check.py            # 后端单元测试 + 前端数据层测试      ~13s
python tools/check.py --full     # 再加集成测试 + 静态包体检            ~20s
python tools/check.py --full --blackbox
                                 # 发版前必跑：再真构建 + 无头浏览器黑盒实测 +
                                 # 网页 PWA 跨域下载 E2E + 桌面 exe 启动冒烟 ~70s
python tools/check.py --backend  # 只跑后端
python tools/check.py --frontend # 只跑前端
python tools/check.py --full --db "$LOCALAPPDATA/ThePassenger/passenger.db"
                                 # 额外把静态包与线上缓存逐站比对
```

退出码 0 = 全绿，1 = 有失败，可以直接接 CI 或 git hook。

**CI（GitHub Actions）** 分三个 job：
- `backend`：`compileall` + 后端单元测试 + 集成测试（契约、缓存口径、中转估算、天气降级都在其中）
- `frontend`：`npm ci` + `npm run test:unit`（纯逻辑，不依赖静态数据产物）+ 桌面/移动两套生产构建
- `data-layer`：`tools/ci_data_env.py` 按仓库 `desktop-snapshot/manifest.json` 下载快照
  （Gitee 主源失败回退 GitHub mirrors，sha256/大小校验、gzip 解压）→ 真跑
  `export_static.py --bundle` → `npm run test:data` → `audit_static.py` 数据体检 →
  静态数据相关契约抽查。静态数据包仍不入库，CI 用已发布快照现生成；本地等价命令
  是先 `python tools/ci_data_env.py && python backend/scripts/export_static.py --bundle release/mobile-data.json`
  再跑 `npm run test:data`。

## 提交前自动拦一道

仓库里已启用 pre-commit 钩子（`.githooks/pre-commit`，`git config core.hooksPath .githooks`）：
每次 `git commit` 先跑 `tools/check.py --full`，**失败就阻止提交**。

- 换机器/新克隆后要重新启用一次：`git config core.hooksPath .githooks`
- 只改文案、确认不影响数据层时，可临时绕过：`git commit --no-verify`
- 钩子只覆盖测试，不跑前端构建；界面改动建议顺手 `npm run build`

## 目录

```
backend/tests/
  conftest.py        路径装配（backend/ 与 tests/ 进 sys.path）
  helpers.py         make_settings / make_service / load_sample / station_pairs
  fixtures/          线上真实响应样本（解析器回归用）
  unit/              纯逻辑与仓储层：零网络、零子进程
  integration/       起子进程、跑整条搜索链路
frontend/test/
  data-overlay.ts    内置数据 vs IndexedDB 覆盖层
  train-types.ts     车种标签：G/T/K 高速合并一组（含 X 预留）、D 动集、C 城际；S 不纳入
  update-flow.ts     清单多源（Gitee CORS/慢源不拖累）→ 主源失败/校验不过换镜像 → 落库 → 回退
  weather-key.ts     天气索引的省|市|县复合键（同名区县不串）
  back-stack.ts      Android 返回键处理器栈（先关浮层再退页，栈空才退出）
  query-cards.ts     本地日期/深链解析、卡片与省摘要、目标日期天气与晴好排序（纯逻辑）
  weather-direct.ts  移动端直连天气：daily 预报解析、本地缓存、失败回落 stale（mock fetch）
  blind-box.ts       「周末去哪儿」：候选池归并/排除、打分与中转降权、确定性抽样、放宽档位、日期、深链分享
  run.mjs            npm run test:data / npm run test:unit 的入口（--unit 只跑纯逻辑）
tools/
  blackbox_check.mjs 发版前黑盒体检（自动构建 + 无头浏览器，见 docs/黑盒测试.md）
  e2e_pwa_download.mjs 真实浏览器：PWA 页面跨域下载数据包并校验 sha256（需联网）
  desktop_smoke.py   桌面 exe 启动冒烟（解压 release zip → --serve → 校验接口）
  layout_audit.mjs   移动端 8 尺寸排版体检
  release_all.py / publish_data.py / bump_version.py / static_sync.py 发版与数据发布编排
```

`unit/` 与 `integration/` 的用例由各自目录的 `conftest.py` **按路径**打标记，
所以 `pytest -m unit` / `-m integration` 可用。注意那个 hook 是全局的，
必须按路径过滤，否则会把另一层也标上（踩过一次，等于筛选失效）。

## 每层测什么

**unit（后端）** —— 数据层的正确性都在这一层：

| 文件 | 守的东西 |
|---|---|
| `test_parser.py` / `test_parse_multicity.py` / `test_train_numbering.py` | 字段下标、时刻零填充、同城扩展解析；2026 版车种口径（X/G/T/K/D/C、T/K 高速、S 永久排除、默认车种与 v19 键后缀） |
| `test_station_repo.py` | 城市解析、候选半径（宁松勿紧）、站址不串位 |
| `test_origin_pick.py` / `test_origin_station.py` / `test_origin_offline.py` / `test_anchor_guard.py` | 入口站：缓存优先、离线同源、死站跳过、邻市站拒绝 |
| `test_dest_rep.py` / `test_budget_and_pairs.py` | 目的地代表站：缓存优先、粘性、剪枝条件、自治州前缀、抓取预算 |
| `test_transfer.py` | 一次中转估算：换乘留白（同站 20/异站 60 分）、跨零点、车种过滤（含 2026 版 T/K 高速可选、未选车种排除）、总价与分档裁剪、枢纽 OD 30 天窗口 |
| `test_cache_hygiene.py` | 超限裁剪真缩体积、维护操作独立连接不改主连接、od_rows_from 优先非空与近日期 |
| `test_weather.py` | WMO 映射、daily 预报解析、缓存命中、上游失败回落旧值标 stale |
| `test_probe_cache_version.py` / `test_cross_day_cache.py` | 探测口径版本、跨日复用 |
| `test_non_hsr_learning.py` | 负标记的证据要求（空响应/回放/失败/同城已有高铁） |
| `test_fetch_guards.py` | 异地车次、超半径、未知编码、车种时长过滤、限流/预算 |
| `test_result_cache_key.py` | 结果缓存键维度（v19）、车种归一、TTL、force_refresh、限流不写缓存 |
| `test_derive_tiers.py` | **v16 档位派生**：只扫 5h、五档分别入缓存、价格/车次数按档重算、单调性、换档 0 请求、partial 按请求档位过滤 |
| `test_od_cache_semantics.py` | 精确日期优先、复用窗口、空响应不遮蔽、坏数据容错 |
| `test_aggregate.py` | 三层计数自洽、最便宜车次必列、逐档单调 |
| `test_snapshot_slim.py` / `test_snapshot_import.py` | 瘦身不丢线路、未用字段置空但解析结果逐项一致（59 段结构）、保留字段从 `parser.SCHEMA` 派生、坏 payload 原样保留、导入不覆盖本地、全量母本冷备保留 secret 且拒绝瘦身源 |
| `test_station_health.py` | `station_hsr` 自动体检：误标翻正 / 无证据删除 / 有证据保留，兼容直连 sqlite |
| `test_heat_sla.py` | 真实热度 SLA：Abacus 键为 ASCII 十六进制（满足服务端键规则）、增量差分 + 7 天 EWMA 衰减、计数重置容错、完整样本才覆盖（部分失败忽略）、重试、Top 6/12/10 分层、样本门槛、6h 缓存与断网回落 |
| `test_low_yield.py` | 低产方向剪枝：4/7/14 天阶梯复用、复验配额按 `fetched_at` 最旧优先、复验绕过复用强制联网、超窗口重抓、非空历史不误用、可关闭 |
| `test_ci_data_env.py` | CI 数据准备：清单主备源排序、sha256/大小必填校验、gzip 解压、回退镜像 |
| `test_cache_purge.py` / `test_diagnostics.py` | 过期清理、LRU 封顶（体积不降时立即停）、清缓存与诊断导出 |
| `test_startup_maintenance.py` | 桌面启动不等待缓存维护：后台按代清理（写入事件防抖触发），主流程立即返回；`cache_gc_enabled=false` 不执行 |
| `test_release_tools.py` | `bump_version` 三处版本同步 / versionCode 公式 / 非法版本号拒绝；`static_sync.materialize_static_data` 用整包回填并清掉旧城市文件 |
| `test_cache_gc.py` | 按代清理（更新才删旧代）：od 同组多代删旧留新、同代多行保留、只有一代不删；reach 同维度留最新、旧键不碰；dry-run/关闭/锁冲突/meta 记录 |
| `test_launcher_unblock.py` | 桌面启动自动清除下载文件的 Zone.Identifier（Mark of the Web） |
| `app-update.ts`（前端） | Android 应用内更新纯逻辑：版本比较、清单判定、多源取最新、下载源去重 |
| `test_contracts.py` | schema / 版本号 / gradle / 清单 / 首页城市 / 深色主题令牌 的跨文件一致性 |
| `test_update_apply.py` | 更新脚本只替换 exe + `_internal`（真跑系统脚本验证个人文件不受影响）、结构不对拒绝动手 |
| `test_update_fallback.py` | 桌面更新：清单多源回退、安装包主源 HTTP 失败/校验不过换镜像、全部失败不留残包 |
| `test_snapshot_service.py` | 首次运行快照：清单/主源多源回退、真实 gzip 解压 + SQLite 导入、校验失败不落库不留残包、已有标记跳过；新版本后台增量更新、同版本跳过、更新失败保留旧快照并静默；本地 HTTP 服务，不连外网 |
| `test_snapshot_gate.py` | 首次启动查询闸门：快照下载/导入期间等待至 ready、超时提示稍候、已有快照/失败/无服务不阻塞 |
| `test_cache_stale_fallback.py` | 交互查询旧缓存兜底：45 天内旧线路复用并带参考日期、不联网；上限外/置 0 仍重抓；构建与导出脚本显式置 0 |
| `test_release_hosts.py` | 双源发版：Gitee 主 URL + GitHub mirrors（向后兼容）、固定 CORS 清单地址、prune 保留最新 3 套且保护 `data-manifest` |
| `test_script_settings.py` | 数据/构建脚本跟随 config.json 的数据目录，显式 offline=False 优先 |
| `test_build_queue_sla.py` | 分层 SLA 挑城：逾期比例优先、平局热门优先、SLA 窗口内不刷、skip/缺失城 |
| `test_ci_data_env.py` | CI 快照下载/校验/解压契约（见上） |
| `test_release_hosts.py` | 发版默认 GitHub：默认 host、GitHub/Gitee 下载地址、token 读取优先级、version.json 链接 |
| `test_isochrone.py`、`test_weather.py`、`test_settings_and_offline.py`、`test_migrate.py`、`test_session_lifecycle.py`、`test_progress_heartbeat.py` | 其余纯逻辑 |

**integration（后端）** —— 只有两条：起 uvicorn 的无头启动、离线跑完整 `search()`。

**前端** —— 数据层：覆盖层读写/回退、更新链路（含 sha256 不匹配、陌生 schema 拒收、
清单 404、清单按平台取源）、天气复合键、热度城市键（Abacus 键规则/前后端一致）、车种标签分组（G/T/K/X 合并、至少留一组、S 不纳入）、返回键处理器栈。

## 写新测试的规矩

1. **只测行为，不测实现**：断言「3h 能到的站 4h 必须在」，而不是「函数返回了这个列表」。
2. **用 `helpers.make_service(tmp_path)` 装配**，不要在测试里手写 `Settings + Repo + Cache + Client`。
   忘记 `offline=True` 会写出一个「看起来在测离线、其实在联网」的假测试。
3. **不写死随数据变化的数字**（站点数、城市数）。从数据里取期望值 —— 深圳 3h 的
   站数已经从 57 变到 58 一次，写死的断言当场假失败。
4. **每个测试的 docstring 写「为什么」，不是「做什么」**：附上当初的事故现场，
   半年后才知道这条断言值不值钱。
5. **负向用例和信息一样重要**：限流不写缓存、校验失败不污染数据、陌生 schema 拒收。

## 多机型尺寸体检

移动端排版 bug 几乎全是「宽度不够」引起的：列被挤歪、文字被裁半截、一窄就折行。
设计稿是 390 宽，这类问题在那儿永远看不见。所以有一支专门的体检脚本：

```bash
cd frontend && npm run build:mobile && npx vite preview --port 4173 &
node tools/layout_audit.mjs --url "http://localhost:4173/?mobile=1" --shots "320x568,844x390"
```

默认扫 8 个尺寸（320×568 / 360×640 / 360×780 / 393×852 / 412×915 / 480×854 /
768×1024 / 844×390），对「首页 + 结果页（含展开的站点行）」逐项断言：

- 横向溢出、越界元素
- 固定宽字槽被裁（`scrollWidth > clientWidth`）
- 该单行的槽被折行（高度 > 一行 1.8 倍）
- 同名列右边缘是否只剩一个取值（多于一个就是没对齐）
- 城市名是否被右侧数字列挤到 < 36px

它不是像素比对，所以不会因为字体渲染差异误报。**改移动端列表的列宽、
字号或内边距后必须跑一遍** —— 已经靠它抓出两处真问题：
844×390 横屏下信息卡被压成 2px，320 宽下「东莞南」被裁掉。

## 发版前黑盒体检

单测通过不代表用户打开构建产物是对的（SW 劫持 API、宽屏落桌面布局、网页 PWA 露出
永远不更新的入口都只有真跑才暴露）。发版前固定再跑：

```bash
python tools/check.py --full --blackbox
```

它会构建移动静态包 + 桌面包、起两个本地服务和无头 Edge，自动断言三十余项
（PWA 断网重开、图标/manifest、搜索→结果→返回→最近查询、桌面无 SW、API 直读、
宽屏静态布局、构建类型标记等）。完整清单、排查方式与替代不了的真机手工项见
`docs/黑盒测试.md`。改完体检脚本用 `node tools/blackbox_check.mjs --skip-build` 快速重跑。

## 已知缺口

- 同城扩展假设（一城一查）没有自动巡检，只有文档记录。
- 黑盒体检覆盖主流程与上述盲区，但组件级交互/手势仍靠 `tools/pager_test.mjs` 手工跑。
- 尺寸体检只覆盖静态布局，覆盖不到滚动惯性与软键盘弹起后的重排；APK 返回键与安装包需真机验证。
