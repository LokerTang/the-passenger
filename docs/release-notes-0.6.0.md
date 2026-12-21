### 这一版改了什么

#### 算法升级

- **热度自适应 SLA：增量差分 + 7 天指数衰减（EWMA）**
  - 前端 `trackCity` 每城一个匿名 Abacus 计数器（不认人、不存设备 id，DNT 生效）；累计
    计数只作基线，调度每轮求 `Δ = 当前 - 上次`（计数被重置时取当前值），维护
    `score = score·e^(-Δt/7天) + Δ`，首轮只建基线，不把历史累计当成本轮热度，避免
    早期领先锁死排名。
  - 按 `score` 排名：Top 6 → 1 天、其后 12 城 → 2 天、再后 10 城 → 4 天、其余有热度
    的 → 7 天；近 7 天加权样本不足 30 或计数服务不可达时自动回退手工分层表。
  - 读取健壮性：单城 2 次退避重试、并发 4；任一城市失败整轮结果作废并沿用上次完整
    分数，不再把残缺样本写进 6 小时缓存（`--no-heat` 可强制静态表）。
  - **修复 v0.5.0 隐藏故障**：Abacus 键只接受 `^[A-Za-z0-9_\-.]{3,64}$`，原来的
    `encodeURIComponent(city)` 百分号编码一直返回 HTTP 400，导致热度统计从未生效、
    `visit_stats.py` 还会直接崩溃。现统一改为 UTF-8 十六进制键（深圳 →
    `city-e6b7b1e59cb3`），前后端与统计脚本一致，并新增键格式单测。
- **低产方向剪枝：阶梯 TTL + 最旧优先复验配额**
  - 空响应方向的复用窗口按确认次数分档：首次 4 天、二次 7 天、三次及以上 14 天
    （`empty_reuse_first_days / empty_reuse_second_days / empty_reuse_days`），新出现
    的空方向不再一口气被藏 14 天。
  - 超过 7 天未确认的旧空方向，每轮最多抽 `empty_probe_budget`（默认 3）条，按
    `fetched_at` 最旧优先绕过复用重新联网（`empty_probe_days` 可调），用于及时发现
    新开直达车；任何窗口内只要出现过非空车次仍优先于空响应；离线模式不探测。
  - 由 `test_low_yield.py` 覆盖阶梯、配额排序、强制复验、超窗口重抓与非空保护。
- **可逆的快照瘦身：保留字段从解析器 SCHEMA 派生 + 母本冷备**
  - `SLIM_KEEP_FIELDS` 不再手抄，直接由 `parser.SCHEMA`（排除 `secret`）派生，解析器
    以后新增/调整字段会自动纳入，不会出现「解析器要了但瘦身丢了」；新增契约测试锁定。
  - 快照清单增加 `slim / slim_version / kept_fields` 元信息，便于升级判断与排障。
  - 新增 `tools/backup_full_snapshot.py`：把抓取库导出为未裁字段的全量母本并 gzip 到
    `backups/`（不入库、不上传 Gitee，建议同步到私有存储）；会拒绝把已瘦身库误当母本。
    分发仍只发约 4.9 MB 的瘦身 `snapshot.db.gz`。

#### 修复与杂项

- **CI 修复**：`backend/requirements.txt` 补齐 `pypinyin==0.55.0`（此前 `data-layer` job
  在干净环境导出静态包时拼音为空，`test_static_dir_contract` 连续失败）；`export_static.py`
  缺库时直接明确报错，`audit_static.py` 增加索引 `province / pinyin / py_initials` 校验。
- **CI 数据准备加严**：`tools/ci_data_env.py` 要求清单必须带 64 位十六进制 `sha256` 与
  正整数 `size`，缺失/非法时在下载前就拒绝；校验函数本身也不再允许空值跳过。
- `visit_stats.py` 遇到非重试类 HTTP 错误返回失败标记而不是让整张表崩溃；设置诊断信息
  补充新的低产剪枝配置项。
- 离线数据刷新到 **29 城 / 7814 站**（数据版本 `202612211409`）；桌面快照同步刷新为
  **9808 对线路**（约 4.9 MB），数据层体检全绿。

#### 测试与文档

- 新增/更新单测：热度 EWMA 首轮基线/增量/衰减/计数重置/失败沿用/部分失败拒收/重试、
  低产阶梯与复验配额、快照字段派生契约、母本冷备保留未裁字段并拒绝瘦身源、CI 清单必填。
- README 新增「算法亮点」章节，并同步热度 SLA、低产剪枝、快照瘦身的说明与发版步骤；
  `docs/data-risks.md`、`docs/testing.md` 同步到新口径。

### 下载与更新

- Android：`ThePassenger-v0.6.0-android.apk`（`versionCode 600`，debug 签名，安装需允许「未知来源」）
- Windows：`ThePassenger-v0.6.0-win64.zip`（约 22 MB；首次启动会后台下载约 4.9 MB 离线快照）
- 网页版 PWA：微信扫描下方二维码打开（微信里点右上角「在浏览器中打开」，再用 Safari「添加到主屏幕」）

<img src="qr-link.png" width="240" alt="网页版 PWA 二维码" />
