# 数据层风险清单（The Passenger）

> 起因：2026-12-08 ~ 12-10 连续修了十余个数据层面的 bug，全都是「不报错、只是数字悄悄不对」。
> 这份清单把它们按成因归类，并标明**现在由哪条测试守住**、**还有哪些没守住**。
>
> 配套：`docs/testing.md`（怎么跑测试）、`tools/check.py`（一条命令）。

## 一、已经发生过的 bug 与对应的守卫

| 事故 | 成因类别 | 现在的守卫 |
|---|---|---|
| 贵阳 4h 比 3h 少 10 站，安顺整城消失 | 空响应当成「没有高铁」的证据 | `unit/test_non_hsr_learning.py`（空响应/回放/失败线路/同城已有高铁） |
| 重庆 5h 63 站（实际 74） | 离线导出走了「按站名选入口站」的旁路 | `unit/test_origin_offline.py`、`unit/test_origin_pick.py` |
| 南京 111 个候选只命中 43 条 | 目的地代表站漂移 → 缓存键失效 | `unit/test_dest_rep.py`（缓存优先、记住的代表站、剪枝条件） |
| 石家庄/兰州这些城选了次站 | 探测口径把旧版布尔当趟数 | `unit/test_probe_cache_version.py` |
| 代表站被村级小站抢走（大理） | 自治州城市键是全称，站名是简称 | `unit/test_budget_and_pairs.py::test_prefecture_rep_is_station` |
| 死站当入口 → 整城归零 | 入口站不验证「能否触发同城扩展」 | `unit/test_anchor_guard.py`、`unit/test_origin_pick.py` |
| 旧结果继续命中（残缺数据） | 缓存键里没有口径版本 | `unit/test_result_cache_key.py` |
| APK 分组全变「其他」 | 前端 schema 与导出 schema 不同步 | `unit/test_contracts.py::test_export_schema_matches_frontend` |
| 首页默认深圳查不到 | 导出队列漏了首页城市 | `unit/test_contracts.py::test_home_cities_have_static_data` |
| 发版后内置数据与远程清单不同代 | 数据包/清单/版本号三处不同步 | `test_bundle_matches_manifest`、`test_app_version_is_consistent`、`test_android_version_code_formula` |
| 安装包 107MB 传不上 Gitee | 快照瘦身规则 | `unit/test_snapshot_slim.py` |
| 派生档位站点/价格与独立档位不一致 | 抓取只扫最高档、其余档位派生（v16） | `unit/test_derive_tiers.py` |

## 二、还没爆、但会爆的点

### A. 口径与版本（最容易忘、后果最隐蔽）

1. **结果缓存键不含入口站**（v17 已修）
   - 换入口站后 2 小时内会命中旧结果 —— 缓存键原先只有 `城市|分钟|日期|车种`。
   - v17 起键带入口站、v19 起为 `v19|城市|入口站|分钟|日期|车种`（车种默认 `XGTKDC`）。入口站不能现算（现算要先联网探测，
     命缓存也得等网络），所以把「上次选中的入口站」记在 meta 里（`origin_hint:<城市>`），
     读缓存时先用它拼键；没有记录时用本地 `od_counts_from` 猜一个（与选站函数的
     缓存优先分支同口径，不联网）；选完站再写回 meta。
   - 由 `unit/test_result_cache_key.py`（`test_key_shape_carries_all_dimensions`、
     `test_origin_hint_changes_cache_key`）与 `test_derive_tiers.py` 守住。
   - 改扫描档位/派生口径/半径公式时仍须同步升版本前缀。

2. **三处版本号 × 两个 schema**（version.json / `__version__` / gradle；导出 SCHEMA / 前端 SUPPORTED_SCHEMA）
   - 已由 `test_contracts.py` 全部锁住。**改任何一处都要同时改三处**，否则测试会先失败。

3. **`PROBE_VER` / `REP_RULE_VERSION` 升版本不等于清洗**
   - `REP_RULE_VERSION` 变更会触发 `clear_reps` + `clear_non_hsr`（有测试）。
   - `PROBE_VER` 只是让旧记录「读不到」，脏行仍留在库里，不影响结果但会占体积。
   - 若以后改「负标记」的语义，必须同时升 `REP_RULE_VERSION`，否则存量库里的旧结论不重学。

### B. 证据与学习

4. **`station_hsr` 只有布尔，没有证据强度、也不区分出发城市**（已补自动体检）
   - `app/services/station_health.py::fix_station_hsr` 按 od_cache 反查：该站自身确有
     X/G/T/K/D/C（2026 版高速字头）→ 翻正为 1；只由空响应得出、无非空证据 → 删除；有非空证据且确实没高铁 → 保留。
   - `build_snapshot.py`（导出前）与 `export_static.py`（导出前）自动调用
     `CacheRepo.audit_station_hsr()`；`tools/fix_station_hsr.py` 仍可手动单跑。
   - 由 `unit/test_station_health.py` 覆盖三种结论与无 row_factory 的直连场景。
   - 遗留：仍是布尔、不区分出发城市；单站误标若未被缓存证据命中，仍要靠升规则版本清洗。

5. **「整城无高铁」的判定仍依赖当次抓取覆盖到的目的地集合**
   - 若某次只查了少数几条线路且都没高铁，理论上仍可能误标。现在的门槛是
     「必须联网取回且有车次 + 整城都没出现 X/G/T/K/D/C」，实测误标率已很低。

### C. 缓存与复用

6. **跨日复用「非空优先」是新引入的取舍**
   - 好处：空响应不再遮蔽更早日期的真实数据（同 12-09 事故同型）。
   - 代价：某条线路真的取消直达后，30 天内仍会复用旧时刻表。结果里已有
     `reference_date` 字段说明借用了哪一天，前端应展示。

7. **`enforce_size_limit` 的 VACUUM / checkpoint 顺序非常脆弱**（已补测试）
   - 顺序错了会「越删越大，一路删到空表」。
   - `unit/test_cache_hygiene.py::test_enforce_size_limit_shrinks_db` 用 220 条
     4KB 记录 + 50KB 阈值真删、真量磁盘文件体积，并确认主连接之后仍可读写。

8. **快照导入的表结构兼容**（已修）
   - 老快照缺 `reach_cache` 表时原先直接 SELECT 会抛 `no such table`，
     整份快照（连 OD）都导入失败；现在先查 `snap.sqlite_master`，缺表只跳过
     派生结果缓存，OD 照常导入。由 `unit/test_snapshot_import.py::test_import_snapshot_without_reach_table` 守住。

### D. 并发与事务

9. **`CacheRepo` 维护操作不再改主连接事务状态**（已修）
   - `import_snapshot` / `enforce_size_limit` / `clear_all` 原先临时把共享主连接的
     `isolation_level` 改成 None；若另一协程此刻在写，事务边界会混。
   - 现在统一走 `_maintenance_conn()`（独立短命连接，自动提交，用完即关），
     主连接隔离级别不变。由 `test_cache_hygiene.py::test_import_snapshot_does_not_touch_main_connection` 守住。

10. **进度事件的遍历已改成锁内快照**（本次修）
    - `found.values()` 曾在锁外被遍历，而其它 worker 同时在往 dict 里塞站，
      会撞 `dictionary changed size during iteration`，把整次查询打断。

### E. 地理与命名

11. **同城扩展是外部假设**：一城一查能成立，全靠 12306 把车站扩展成城市
    - 已实测（济南四站差集为 0），但这是**对方的实现细节**。一旦它改成按站返回，
      覆盖率会骤降而不是报错。
    - 建议：加一条「抽样一致性巡检」—— 用两个同城站查同一目的地，比较差集；
      差集明显变大就说明假设失效。

12. **1024 个站没有真实站址**（回落到城市/区县中心；仍未补齐）
    - 影响：地图叠点、按距离的粗筛略偏。属于数据源限制，不是逻辑错误。
    - 现状：3411 站中 2387 站为真实站址；1024 站近似（466 区县中心 + 558 城市中心）。
      `stations.csv` 的 `geo_precision`（`station/county/city`）已随静态包导出为
      `precision` 字段，前端类型可识别；`test_station_repo.py::test_station_coords_stay_near_own_region`
      守住不串位。补录需外部权威站址源写进 `station_geo.json` 后重跑
      `build_station_dataset.py`（构建期仍有 120/300km 锚点 + 140km 省界双重校验）。

13. **「超速」点**（广州→罗浮山 11 分钟）
    - 实际是从增城/练塘这类郊区站发车，按城市中心算距离才离谱。若要更直观，
      应在点上补「实际出发站」。

### F. 覆盖率（不是 bug，但会被当成 bug 报上来）

14. **`max_pairs` 按距离截断**：超出预算的远端城市永远查不到，表现为「某城 5h 到不了某地」。
15. **空白城市**：海口/乌鲁木齐/呼和浩特(部分)/银川/西宁/拉萨 数据缺失或很薄。
    - 移动端要能解释「为什么这里没有」，而不是让用户以为程序坏了。
16. **短档首查也按 5h 半径抓取（v16 的代价）**
    - 请求 1 小时档时首次仍会扫 5 小时候选（单城最多约 267 组，实测未触顶
      `max_pairs=400`），换取一次抓取备齐五档、后续换档与离线导出 0 请求。
    - 风险点：若线上 5h 候选池超过 `max_pairs`，派生档位会按距离截断；
      改速度/距离系数或新增城市后看 `test_derive_tiers.py` 与导出台账。

### G. 展示口径

17. **首末班用字符串 min/max**（依赖零填充 `HH:MM`）
    - 已加 `test_parser.py::test_times_are_zero_padded`。上游若改成 `9:00` 会立刻失败。
18. **价格取「全部车次的最低价」，明细只列最快几趟 + 最便宜一趟**
    - 已由 `unit/test_aggregate.py::test_cheapest_train_is_always_listed` 锁住，
      保证卡片价格和明细对得上。
    - 折扣复核结论：12306 列表接口的 `yp_ex` 只给浮动票价「有无」标记（解析器存 1.0
      占位），不返回原价，无法计算折扣率。聚合层只接受 `<1` 的数值，当前 `discount`
      恒为 `None`，不展示折扣；`test_discount_marker_never_becomes_fake_rate` 锁定
      「不臆造 10 折」，界面残留的折数徽章不会亮起。需要真实折扣率得另查明细接口。

### H. 分发与更新

19. **网页 PWA 不能自助换数据包**（已修：多源清单 + 双源发布）
    - Gitee raw 清单无 ACAO；新增 Gitee 固定 Release 附件 `data-manifest/manifest.json`
      （foruda.gitee.com 带 `Access-Control-Allow-Origin: *`，每次发布覆盖），
      与同域烘焙清单、jsDelivr、GitHub raw 并行读取，`data_version` 最大的胜出；
      首个有效清单到达后只再等 0.7s，慢源（如 GitHub raw 挂起）不会拖住检查。
    - 数据包本体与桌面安装包改为双源发布：`bundle_url` / `package.url` 写 Gitee（老客户端
      自动走 Gitee），`bundle_mirrors` / `package.mirrors` 写 GitHub；下载失败或 sha256
      不符自动换源（`dataUpdate.ts`、`update_service.py`）。
    - 网页 PWA 重新开放离线数据入口（`CAN_UPDATE_DATA = STATIC_MODE`），
      静默检查节流从 7 天收到 24 小时；数据发布不再必须伴随应用重新部署。
    - 由 `frontend/test/update-flow.ts`、`backend/tests/unit/test_update_fallback.py`、
      `backend/tests/unit/test_release_hosts.py` 守住；黑盒体检验证网页 PWA 首页出现入口。

20. **Gitee 附件配额与 100 MB 单附件上限**（已通过快照瘦身缓解）
    - Gitee 仓库附件总配额 1 GiB、单附件约 100 MB。桌面安装包已拆掉 `snapshot.db`
      （zip 约 22 MB）；快照发布时自动导出 slim 副本再压 `snapshot.db.gz`：
      `export_snapshot(slim=True)` 把解析器不用的字段（0 号 `secret` 等 40 个字段）
      置空但保持 59 段结构，原始 119.5→27.9 MB、gzip 63→**4.9 MB**，9717 对线路一条不丢
      （`test_snapshot_slim.py::test_slim_blanks_unused_fields_but_parses_identically`）。
    - 发版脚本上传 Gitee 前 >95 MB 告警、>100 MB 拒绝；`prune_releases.py` 在两个平台
      各保留最新 3 套安装包、最新 3 份数据包与最新 3 份桌面快照（自动在发版后执行，
      单平台也清；保护 `data-manifest` 与 `snapshot-manifest`）。**全量母本/备份永不清理**：
      tag 或附件名含 `full` / `backup` / `全量` 的 Release/附件不计入保留份数、也不会被删
      （GitHub 空间里保留的全量数据不受数据包保留策略影响）。
    - 剩余空间风险很小；若未来车次量级大增，可再考虑去重 payload（快照里约 42.6 MB
      重复历史已由「每对线路只留最新一天」裁掉大部分，当前库为 9717 对）。
    - 可逆性 / 防呆（v0.6.0）：`SLIM_KEEP_FIELDS` 改为从 `parser.SCHEMA` 派生（排除
      `secret`），解析器新增字段自动保留；快照清单记录 `slim / slim_version /
      kept_fields`；全量母本留在抓取库，用 `tools/backup_full_snapshot.py` 冷备到
      `backups/`（不入库、不发 Gitee，需自行同步私有存储）。若未来确实需要旧的未解析
      字段，只能从母本恢复或重抓，瘦身包本身不可逆。

21. **Android 返回键依赖 `@capacitor/app` 插件**
    - `backStack.ts` 纯逻辑有单测，但「物理返回键」只在原生壳里触发；升级
      Capacitor 或重装 android 依赖后要确认插件仍被 `cap sync` 注册
      （`android/capacitor.settings.gradle` / `capacitor.build.gradle`）。

22. **自动更新只替换 `exe` + `_internal`**
    - 不要退回整目录改名：PyInstaller onedir 的安装目录可能混有用户个人文件。
      结构预检失败就不动手；脚本行为由 `test_update_apply.py` 真跑验证。

23. **低产方向剪枝：空响应阶梯复用 + 抽样复验**
    - `ReachService._get_od` 先按 `cache_reuse_days`（桌面 7 / 构建 3）找；找不到再按
      空响应**确认次数阶梯**复用：1 次 4 天（`empty_reuse_first_days`）、2 次 7 天
      （`empty_reuse_second_days`）、3 次及以上到上限 14 天（`empty_reuse_days`）。
      只有空响应才走这条，窗口内出现非空历史仍优先走联网；日期差超过阶梯 TTL 即重抓。
    - 复验配额：`_fetch_all` 每轮最多抽 `empty_probe_budget`（默认 3）条超过
      `empty_probe_days`（默认 7 天）未确认的空方向，按上次 `fetched_at` 最旧优先，
      即使仍在复用窗口内也强制联网重查（`CacheRepo.pick_empty_probe_targets`）。
    - 残余风险：新开直达车最坏仍需等到阶梯 TTL 或复验配额轮转才被看到；离线模式不探、
      `empty_reuse_days=0` 可整体关闭。由 `unit/test_low_yield.py` 覆盖阶梯、配额排序、
      绕过复用与关闭开关；`report_coverage.py` 输出空响应占比与低产方向榜单。

24. **真实热度 SLA 依赖第三方匿名计数器（Abacus）**
    - 前端查询成功后 `trackCity()` 打点 `city-<简称 UTF-8 十六进制>`（如 深圳 →
      `city-e6b7b1e59cb3`，不认人、不存设备 id，DNT 生效）；`build_queue --by sla` 与
      `visit_stats.py` 用同一键。**不能用 `encodeURIComponent`**：Abacus 的键只接受
      `^[A-Za-z0-9_\-.]{3,64}$`，百分号编码会 400（v0.5.0 曾因此让热度统计完全失效，
      已修复并由 `test_heat_sla.py` / 前端 `test/heat-key.ts` 校验键格式）。
    - **累计计数只做基线**：`load_heat` 把累计值存 `heat_json`，每轮求
      `delta = 当前 - 上次`（计数被重置时取当前值），维护近 7 天指数衰减分
      `score = score·e^(-Δt/τ) + delta`（`τ=7 天`，存 `heat_ewma_json`）。首轮只建基线
      不把历史累计当热度，避免早期领先锁死排名；`sla_from_heat` 按 `score` 排名。
    - 抓取健壮性：单城 2 次退避重试、并发 4；`fetch_heat` 任一城市失败即整体返回 None，
      `load_heat` 不覆盖 `heat_json/heat_ewma_json`，沿用上次完整分数；从未成功过返回
      None 回退手工 `SLA_DAYS`。`--no-heat` 可强制静态表；成功结果 meta 缓存 6 小时。
    - 残余风险：EWMA 首次升级需从基线起重新积累样本（近 7 天加权分 <30 仍回退手工表）；
      Abacus 不可达期间无新热度，恢复后 `delta` 可能包含整段离线期的查询一起计入；
      `load_heat` 的缓存新鲜期内返回的是上次衰减后的分数（每 6 小时才衰减一次）。
    - 注意：动态结果 `query.origin` 为「深圳市」，前端统一 strip 尾部「市」；
      若以后新增自治州等非「市」后缀城市，需同步 `cityKey`/`heat_key` 与 QUEUE 口径。
      由 `unit/test_heat_sla.py`（键格式/排名/样本门槛/缓存与断网回落）守住。

25. **2026 版《列车车次编排规定》车种口径（v0.6.1，第二批 2026-12-28 生效）**
    - 高速/动车组口径由 `G/D/C` 扩为 `X（>350 预留）/ G（350）/ T（300）/ K（200–250）/
      D（动集）/ C（城际）`。**T、K 不再是普速**（普速第一批已改为 Z/N/V，旅游 Y）；
      `S`（市郊通勤）明确不纳入，以后也不加入。`HSR_PREFIX` / `DEFAULT_TRAIN_TYPES`
      在 `backend/app/crawler/parser.py` 统一维护，接口默认、导出构建、过滤、中转、
      站标体检全部派生自它；前端 `frontend/src/trainTypes.ts` 把 X/G/T/K 合并成
      「G/T/K 高速」标签并同步默认车种。
    - 结果缓存键升 `v19`（默认后缀 `XGTKDC`）：旧版 `v17|…|GDC` 结果是旧编号口径，
      12-28 后必须重算；旧答案不会与新口径混用。新增 `unit/test_train_numbering.py` 与
      前端 `test/train-types.ts` 守住前缀、过滤、默认值与标签分组。
    - 结果缓存 v19 还修了一个中转估算口径问题：`_plan_transfers` 读枢纽 OD 固定至少 30 天
      窗口（`TRANSFER_HUB_REUSE_DAYS`），此前跟随 `cache_reuse_days`（快照构建 3 天），
      构建器会把「0 条中转」的结果写进共享 `reach_cache` 被桌面/导出复用 2 小时。
    - 旧缓存兼容：2026-11-25 第一批之后 12306 才会把普速 T/K 改成 N/V；若强行回放
      11-25 之前抓取的响应，旧 T/K 普速会被误当高速。正常复用窗口（7–14 天）远短于
      数周，存量不会命中；如导入极旧手工库需清 `od_cache`。12-28 前抓取的静态包/桌面
      快照仍是旧编号 G/D/C 车次（数据可用但显示旧号），调图后由定时抓取/在线查询刷新。

## 三、发现数据可疑时的排查顺序

1. `python tools/check.py --full` —— 先确认不是新引入的退化；发版前加 `--blackbox`。
2. `python tools/audit_static.py --db "$LOCALAPPDATA/ThePassenger/passenger.db"`
   —— 结构、单调性、与后端缓存逐站比对。
3. 单城复现：离线跑 `search()`，看 `stats.offline_miss / queried / station_count`。
4. `stats.offline_miss` 高 → 入口站或目的地代表站漂移（查 `city_rep`、`od_to_codes`）。
5. `station_count` 突然变小 → 查 `station_hsr` 是否被标了 `has_hsr=0`。
6. 4h/5h 非单调 → 几乎必然是代表站漂移或负标记，不是聚合逻辑。

26. **新装桌面首查慢/封 IP 的兜底（v0.6.2）**
    - 现象：快照里每对线路只保留最新一天，部分线路最新日期已超过 7 天复用窗；
      新装桌面查深圳「明天」会为约 40–46 对线路现场联网（`_pick_origin_stations`
      在空库竞态下还会多轮探测），约 2~4 分钟且易触发 12306 IP 限制；查元旦等
      远期日期更是 190+ 对全冷抓。并且旧版桌面导入过快照后永不检查新版。
    - 修复 1（首次启动闸门）：`reach.py::wait_for_snapshot_ready` 在本地无快照且
      后台处于 checking/downloading/importing 时先等它导入（`SNAPSHOT_WAIT_SECONDS=25`），
      超时返回 503 文案「首次启动正在准备离线数据，请稍等几秒后再查询」；
      已有快照的更新下载不阻塞查询。由 `unit/test_snapshot_gate.py` 守住。
    - 修复 2（旧缓存兜底）：`_get_od` 在 7 天窗口与空响应阶梯都未命中时，继续在
      `stale_fallback_days=45` 天内找同对线路的最新缓存并允许跨日复用（带真实
      `reference_date`，界面展示「时刻表参考 X」）；`build_snapshot.py` 与
      `export_static.py` 显式设 0，保持「旧缓存算未命中 → 重抓」的覆盖推进。
      残余取舍：交互查询不再为旧线路自动刷新数据，靠定时任务与发版快照更新。
    - 修复 3（快照自动更新）：成功导入后写 meta `snapshot_version` 与
      `snapshot_checked_at`；启动时若距上次检查 ≥12 小时则只拉清单比对版本，
      版本变化才下载（同版本不重复下 5 MB）。更新失败保留旧快照并静默记一次
      检查时间，不展示 failed 卡片；首次失败仍展示重试卡片。由
      `unit/test_snapshot_service.py` 覆盖版本更新/同版本跳过/失败保留。
    - 残余：快照里完全没有的候选线路（v0.6.1 扩车种后深圳约 20 对）首次仍会
      联网补齐，约 20~30 秒；后续命中缓存。桌面端需升级到 v0.6.2 才有自动更新。


27. **本地库超限维护阻塞桌面启动 / 并发抓取下启动超时（v0.6.4）**
    - 现象：v0.6.3 下载解压后双击无窗口，`console.log` 只写到「车站数据集加载完成」，
      约 40 秒后 launcher 记录「本地服务启动失败」；数据库当时约 400.2 MB。
    - 根因：`cache_max_mb` 默认 400 MB，`od_cache` 一越线，启动路径同步调用
      `enforce_size_limit()`；400 MB 库的 `VACUUM` 本就需约 6 秒且要独占锁，恰逢
      每小时抓取任务在写同一个库时，`wal_checkpoint(TRUNCATE)` 拿不到锁、主文件
      不缩小，旧 `while size > max_mb` 便反复「删 500 行 + VACUUM」无限循环，
      40 秒窗口内服务永远起不来；`CacheRepo._init_schema` 每次启动还无条件写
      `schema_version`，并发写库时会抢写锁。
    - 修复 1（启动非阻塞）：过期清理 + 体积封顶移到守护线程
      `main.start_cache_maintenance()`，服务先就绪，维护失败只告警。
    - 修复 2（初始化零写事务）：已初始化库在 `_init_schema` 只读校验表和版本，
      不再执行 `PRAGMA journal_mode`/建表/写 meta；后台抓取持写锁时也能秒开。
    - 修复 3（封顶有限且可放弃）：`enforce_size_limit` 最多 5 轮、维护连接
      `busy_timeout=1000`；某轮删完若主文件大小没下降（checkpoint busy）立刻停止，
      绝不继续删；VACUUM/checkpoint 被锁时安全返回。
    - 修复 4（默认上限）：`cache_max_mb` 默认 400 → **1024 MB**；31 城正常库约
      400 MB，不应每次启动都触发全库 VACUUM（扩城后仍由 1 GB 上限兜底）。
    - 守住：`unit/test_startup_maintenance.py`（启动立即返回、维护后台执行）、
      `unit/test_cache_hygiene.py::test_cache_repo_init_does_not_need_write_lock_when_schema_ready`、
      `::test_enforce_size_limit_stops_when_size_cannot_shrink`。


27. **本地库超限维护阻塞桌面启动 / 并发抓取下启动超时（v0.6.4）**
    - 现象：v0.6.3 下载解压后双击无窗口，`console.log` 只写到「车站数据集加载完成」，
      约 40 秒后 launcher 记录「本地服务启动失败」；数据库当时约 400.2 MB。
    - 根因：`cache_max_mb` 默认 400 MB，`od_cache` 一越线，启动路径同步调用
      `enforce_size_limit()`；400 MB 库的 `VACUUM` 本就需约 6 秒且要独占锁，恰逢
      每小时抓取任务在写同一个库时，`wal_checkpoint(TRUNCATE)` 拿不到锁、主文件
      不缩小，旧 `while size > max_mb` 便反复「删 500 行 + VACUUM」无限循环，
      40 秒窗口内服务永远起不来；`CacheRepo._init_schema` 每次启动还无条件写
      `schema_version`，并发写库时会抢写锁。
    - 修复 1（启动非阻塞）：过期清理 + 体积封顶移到守护线程
      `main.start_cache_maintenance()`，服务先就绪，维护失败只告警。
    - 修复 2（初始化零写事务）：已初始化库在 `_init_schema` 只读校验表和版本，
      不再执行 `PRAGMA journal_mode`/建表/写 meta；后台抓取持写锁时也能秒开。
    - 修复 3（封顶有限且可放弃）：`enforce_size_limit` 最多 5 轮、维护连接
      `busy_timeout=1000`；某轮删完若主文件大小没下降（checkpoint busy）立刻停止，
      绝不继续删；VACUUM/checkpoint 被锁时安全返回。
    - 修复 4（默认上限）：`cache_max_mb` 默认 400 → **1024 MB**；31 城正常库约
      400 MB，不应每次启动都触发全库 VACUUM（扩城后仍由 1 GB 上限兜底）。
    - 守住：`unit/test_startup_maintenance.py`（启动立即返回、维护后台执行）、
      `unit/test_cache_hygiene.py::test_cache_repo_init_does_not_need_write_lock_when_schema_ready`、
      `::test_enforce_size_limit_stops_when_size_cannot_shrink`。

28. **浏览器下载的桌面包因 Zone.Identifier 无法创建原生窗口（v0.6.5）**
    - 现象：v0.6.4 从 Gitee 网页下载 zip 解压后运行，不弹窗口而是打开默认浏览器
      `http://127.0.0.1:<端口>/`；`console.log` 有
      `原生窗口不可用（Failed to resolve Python.Runtime.Loader.Initialize from
      ...\pythonnet\runtime\Python.Runtime.dll）`。
    - 根因：Windows 资源管理器解压浏览器下载包时给每个文件加 `Zone.Identifier`（MotW），
      .NET Framework 拒绝从带此标记的路径加载 `Python.Runtime.dll`，pywebview 初始化失败。
      另：兜底打开浏览器期间 launcher 会保持本地服务常驻，连续双击会残留多个进程。
    - 修复：`desktop/launcher.py::_unblock_bundled_files()` 在 frozen 启动、加载 CLR 之前
      递归删除自身目录的 `Zone.Identifier` ADS（失败静默），恢复原生窗口。
      回归 `unit/test_launcher_unblock.py`；旧版手动解除锁定或 `Unblock-File` 的绕法
      写入 `docs/常见问题.md`。

28. **浏览器下载的桌面包因 Zone.Identifier 无法创建原生窗口（v0.6.5）**
    - 现象：v0.6.4 从 Gitee 网页下载 zip 解压后运行，不弹窗口而是打开默认浏览器
      `http://127.0.0.1:<端口>/`；`console.log` 有
      `原生窗口不可用（Failed to resolve Python.Runtime.Loader.Initialize from
      ...\pythonnet\runtime\Python.Runtime.dll）`。
    - 根因：Windows 资源管理器解压浏览器下载包时给每个文件加 `Zone.Identifier`（MotW），
      .NET Framework 拒绝从带此标记的路径加载 `Python.Runtime.dll`，pywebview 初始化失败。
      另：兜底打开浏览器期间 launcher 会保持本地服务常驻，连续双击会残留多个进程。
    - 修复：`desktop/launcher.py::_unblock_bundled_files()` 在 frozen 启动、加载 CLR 之前
      递归删除自身目录的 `Zone.Identifier` ADS（失败静默），恢复原生窗口。
      回归 `unit/test_launcher_unblock.py`；旧版手动解除锁定或 `Unblock-File` 的绕法
      写入 `docs/常见问题.md`。


29. **Android 应用内更新（v0.7.0）**
    - 清单：`version.json` 新增 `android` 块（`version / version_code / name / url /
      size / sha256 / mirrors`），由 `make_release.py --apk` 写入；`unit/test_contracts.py`
      校验它与 gradle `versionCode`、版本号一致，`unit/test_release_hosts.py` 锁定主备地址与哈希。
    - 原生：`AppUpdaterPlugin`（`getInfo / canInstall / openInstallPermissionSettings /
      downloadAndInstall`）经 `MainActivity.registerPlugin` 注册；下载到 `cache/updates/`，
      按 sha256 逐源校验，通过后经现有 `FileProvider` 拉起系统安装器；
      Manifest 声明 `REQUEST_INSTALL_PACKAGES`，`file_paths.xml` 增加 `updates/`。
    - 边界：普通 Android 应用没有静默安装权限，最后「安装」必须用户确认；首次需在
      系统设置允许「安装未知应用」。APK 签名必须与已装版本一致（目前统一 debug 签名），
      否则系统安装器会拒绝覆盖 —— 换正式签名时需提醒用户先卸载旧版。
    - 防呆：`frontend/test/app-update.ts` 守住版本比较、清单缺失报错、多源取最高版本、
      下载源去重与镜像回退顺序；前端只在 `isNativeApp()` 且 `version_code` 更大时亮标，
      12 小时缓存清单避免每次启动打网络。原生插件在真机/模拟器验证；无设备时至少保证
      gradle 编译通过。

30. **网页 PWA 离线数据下载被浏览器 CORS 拦截（2026-12-30 修复）**
    - 现象：iOS 主屏幕 PWA 能检测到新数据，点“下载并更新”却报 `Load failed` / `download failed`；
      重新扫码打开新版 PWA 后因内置数据已是最新，看起来“又好了”。
    - 根因：数据包只有 Gitee/GitHub 两个 Release 附件地址。浏览器 `fetch` 会被 CORS 拦截：
      Gitee 普通 Release 的 302 跳转链（gitee.com → attach_files → foruda）前两跳没有
      `Access-Control-Allow-Origin`；GitHub Release 302 到 `release-assets.githubusercontent.com`
      后最终响应也没有 ACAO。清单检测能成功是因为 jsDelivr / GitHub raw 带 `ACAO:*`，
      所以出现“能发现更新、但下载不了”。APK（CapacitorHttp）与桌面（httpx）不受 CORS 影响。
    - 修复：`publish_mobile_data.py` 通过 Gitee API v5 查询附件 id，把
      `https://gitee.com/api/v5/repos/loker2077/the-passenger/releases/<rid>/attach_files/<aid>/download`
      （302 与最终响应均带 `ACAO:*`，实测浏览器可取完整包）写入 `manifest.bundle_mirrors` 首位；
      保留原 Release 地址给原生/桌面，旧版 PWA 也能经 mirrors 自动回退成功。
      `dataUpdate.ts::prioritizeBundleSources` 让浏览器端优先走带 CORS 的地址，原生端保持原顺序。
      守住：`test_release_hosts.py`（API 地址拼接、mirrors 顺序）、`frontend/test/update-flow.ts`
      （浏览器/原生排序）。本次只改清单与 PWA 静态资源，不需要发新 APK/桌面版本。


31. **本地缓存改按代清理（不按日期，v0.7.1 规划/2026-12-31 实现）**
    - 背景：本机库 550 MB（`reach_cache` 400 MB / 4,062 行；`od_cache` 110 MB / 14,663 行，88% 的 `travel_date` 已过去）；
      旧 `purge_expired` 按 21 天 TTL 且只在启动跑，`od_cache` 不按日期删只在 1 GB 上限 LRU。
    - 口径（用户定）：**不按系统日期删**；同一 `(from_code,to_code)` 线路或同一查询维度出现更新数据后才删被取代的旧代；
      从未更新过的老数据永远保留。`od_cache` 用 `DENSE_RANK() OVER (PARTITION BY from_code,to_code ORDER BY fetched_at DESC)`
      保留最新代（同代多行全留；只有一代不删）；`reach_cache` 按 `(vN|城市|入口站|分钟|车种)` 维度保留最新 `created_at` 代，
      旧版本/畸形键不碰。实测副本 15029→8803 od、3405→1905 reach，`quick_check=ok`。
    - 运行：启动后台 60s 后跑一次，`put_od/put_reach` 置事件防抖 30s 再跑；`build_snapshot` 结束也跑；维护连接 `busy_timeout=800`、
      500 行短事务、锁冲突停止不抛错；`build_snapshot` 的快照导出在 GC 之前完成；**不自动 VACUUM**（新库 `auto_vacuum=INCREMENTAL` 留待后续），
      缩文件用显式 `tools/compact_db.py --yes`（先备份 `backups/`）。`export_static.py` 不触发 GC。
    - 回归：`unit/test_cache_gc.py`、`test_startup_maintenance.py`；**不要改回按日期 TTL 删 od/reach**。
