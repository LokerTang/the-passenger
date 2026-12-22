"""首次运行离线快照下载与导入（快照不再随桌面包分发）。

安装包只带程序（约 22MB）：首次启动若本地缓存还没有导入过任何快照
（meta 里没有 `snapshot_stamp`），后台按桌面快照清单从 Gitee 主源 / GitHub 镜像下载
`snapshot.db.gz`（当前约 63MB），sha256 校验通过后解压并并入本地 OD 缓存。

  * 下载在后台线程进行，不阻塞 FastAPI 启动与在线查询；查询照常可用，只是未命中快照。
  * 清单与数据包形式跟移动端离线数据一致：清单 + Release 附件 + sha256 校验 + 多源回退。
  * 清单默认读 Gitee 固定 Release 附件 `snapshot-manifest/manifest.json`，再回退 GitHub
    固定附件 / jsDelivr / GitHub raw，保证不依赖某一条链路。
  * 成功导入后 `cache.import_snapshot()` 会写 `snapshot_stamp`；下次启动不再下载。
  * 旧版本覆盖升级的用户本地库里已有 OD 记录/快照标记，也会直接跳过。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import threading
import time
from pathlib import Path

import httpx

from app.core.config import Settings
from app.repos.cache_repo import CacheRepo

log = logging.getLogger(__name__)

SNAPSHOT_SCHEMA = 1

# 清单多源：Gitee 固定 Release 附件为主（国内），GitHub 固定附件 / jsDelivr / GitHub raw 兜底
DEFAULT_SNAPSHOT_MANIFESTS = (
    "https://gitee.com/loker2077/the-passenger/releases/download/snapshot-manifest/manifest.json",
    "https://github.com/LokerTang/the-passenger/releases/download/snapshot-manifest/manifest.json",
    "https://cdn.jsdelivr.net/gh/LokerTang/the-passenger@main/desktop-snapshot/manifest.json",
    "https://raw.githubusercontent.com/LokerTang/the-passenger/main/desktop-snapshot/manifest.json",
)
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 压缩包（gzip）上限
MAX_RAW_BYTES = 600 * 1024 * 1024  # 解压后 SQLite 上限
CHUNK = 1 << 16
UA = "ThePassenger-snapshot/1"
# 已导入快照的本地版本与最近一次「检查清单」时间（meta 键）。
# 每次启动只做一次轻量清单检查（12 小时内不重复查）：有新版就在后台增量导入，
# 让桌面端也能收到后续发布的数据包（以前只有首次启动会下载，之后永远停在旧数据）。
SNAPSHOT_VERSION_META = "snapshot_version"
SNAPSHOT_CHECKED_META = "snapshot_checked_at"
SNAPSHOT_CHECK_TTL_SECONDS = 12 * 3600


class SnapshotError(RuntimeError):
    pass


class SnapshotService:
    def __init__(self, settings: Settings, cache: CacheRepo):
        self.settings = settings
        self.cache = cache
        self.dir = Path(settings.user_data_dir)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict = {
            "state": "idle",
            "mode": "first_run",
            "progress": 0.0,
            "error": "",
            "data_version": "",
            "source": "",
            "imported": 0,
        }

    # ---------------------------------------------------------------- #
    def has_local_snapshot(self) -> bool:
        """本地是否已经导入过快照（旧版随包导入也会写 snapshot_stamp）。"""
        try:
            return bool(self.cache.get_meta("snapshot_stamp"))
        except Exception:  # noqa: BLE001
            return False

    def manifest_urls(self) -> list[str]:
        custom = (self.settings.snapshot_manifest_url or "").strip()
        if custom:
            return [custom]
        return list(DEFAULT_SNAPSHOT_MANIFESTS)

    def status(self) -> dict:
        with self._lock:
            out = dict(self._state)
        has = self.has_local_snapshot()
        # 重启后进程内状态是 idle，但本地已有快照标记：对外视为 ready（UI 不显示卡片）
        if out["state"] == "idle" and has:
            out["state"] = "ready"
            out["progress"] = 1.0
        out["has_snapshot"] = has
        out["needed"] = not has
        return out

    def _check_due(self) -> bool:
        """距上次检查超过 12 小时（或记录损坏/缺失）才再查一次清单。"""
        try:
            raw = self.cache.get_meta(SNAPSHOT_CHECKED_META)
            if not raw:
                return True
            return time.time() - float(raw) >= SNAPSHOT_CHECK_TTL_SECONDS
        except (TypeError, ValueError):
            return True
        except Exception:  # noqa: BLE001
            return False

    def _mark_checked(self) -> None:
        try:
            self.cache.set_meta(SNAPSHOT_CHECKED_META, str(int(time.time())))
        except Exception:  # noqa: BLE001
            pass

    def start(self, force: bool = False) -> bool:
        """启动后台准备/更新。

        - 首次（本地无快照）：下载并导入，失败时展示重试卡片。
        - 已有快照：每 12 小时轻量检查一次清单；版本变化就后台下载新版并增量导入，
          同版本或网络失败都保持旧数据可用（不弹失败卡片）。
        """
        has = self.has_local_snapshot()
        if not force and has and not self._check_due():
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._state.update(
                state="checking",
                mode="update" if has and not force else "first_run",
                progress=0.0,
                error="",
                data_version="",
                source="",
                imported=0,
            )
            self._stop = threading.Event()
            thread = threading.Thread(target=self._run, name="snapshot-provision", daemon=True)
            self._thread = thread
        thread.start()
        return True

    def retry(self) -> bool:
        """用户点重试：只有本地仍没有快照标记时才重新下载。"""
        if self.has_local_snapshot():
            return False
        return self.start(force=True)

    def close(self) -> None:
        """应用退出时通知下载线程尽快停下（daemon 线程不阻塞退出）。"""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.8)

    # ---------------------------------------------------------------- #
    def _set(self, **kw) -> None:
        with self._lock:
            self._state.update(kw)

    def _run(self) -> None:
        has = self.has_local_snapshot()
        try:
            self._provision(has_local=has)
        except Exception as exc:  # noqa: BLE001
            self._cleanup_files()
            if has:
                # 更新失败：保留旧快照与可用状态，12 小时内不再重复打扰
                self._mark_checked()
                self._set(state="ready", progress=1.0, error="")
                log.warning("离线快照更新失败（继续使用本地旧快照）：%s", exc)
            else:
                self._set(state="failed", progress=0.0, error=str(exc)[:300])
                log.warning("离线快照准备失败：%s", exc)

    def _cleanup_files(self) -> None:
        for name in ("snapshot.db.gz.part", "snapshot.download.gz", "snapshot.import.db"):
            try:
                (self.dir / name).unlink(missing_ok=True)
            except OSError:
                pass

    def _fetch_manifest(self) -> tuple[dict, str]:
        errors: list[str] = []
        timeout = httpx.Timeout(8.0, connect=8.0, read=15.0)
        with httpx.Client(timeout=timeout, follow_redirects=True) as cli:
            for url in self.manifest_urls():
                if self._stop.is_set():
                    raise SnapshotError("已取消")
                try:
                    resp = cli.get(url, headers={"User-Agent": UA})
                    resp.raise_for_status()
                    meta = resp.json()
                    if not isinstance(meta, dict):
                        raise SnapshotError("清单格式不对")
                    if int(meta.get("schema") or 0) != SNAPSHOT_SCHEMA:
                        raise SnapshotError(f"快照清单 schema {meta.get('schema')} 与当前应用不兼容")
                    if not meta.get("url") or not meta.get("sha256"):
                        raise SnapshotError("清单缺少 url 或 sha256")
                    if int(meta.get("size") or 0) > MAX_DOWNLOAD_BYTES:
                        raise SnapshotError("快照体积超出上限")
                    return meta, url
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{url}: {exc}")
        raise SnapshotError("无法获取离线快照清单：" + "；".join(errors)[-260:])

    def _download_one(self, url: str, part: Path, sha256: str, size_hint: int) -> None:
        digest = hashlib.sha256()
        done = 0
        timeout = httpx.Timeout(30.0, connect=10.0, read=60.0)
        with httpx.Client(timeout=timeout, follow_redirects=True) as cli:
            with cli.stream("GET", url, headers={"User-Agent": UA}) as resp:
                resp.raise_for_status()
                total = size_hint or int(resp.headers.get("content-length") or 0)
                if total > MAX_DOWNLOAD_BYTES:
                    raise SnapshotError("快照体积超出上限")
                with open(part, "wb") as fh:
                    for chunk in resp.iter_bytes(CHUNK):
                        if self._stop.is_set():
                            raise SnapshotError("已取消")
                        done += len(chunk)
                        if done > MAX_DOWNLOAD_BYTES:
                            raise SnapshotError("下载内容超出体积上限")
                        fh.write(chunk)
                        digest.update(chunk)
                        if total:
                            self._set(
                                state="downloading",
                                progress=round(min(0.9, done / total * 0.9), 3),
                            )
        got = digest.hexdigest()
        if sha256 and got != sha256.lower():
            raise SnapshotError(f"快照校验失败（期望 {sha256[:8]}…，实际 {got[:8]}…）")
        if size_hint and done != size_hint:
            raise SnapshotError(f"快照大小不一致（期望 {size_hint}，实际 {done}）")

    def _decompress(self, gz_path: Path, out_path: Path) -> int:
        raw_done = 0
        try:
            with gzip.open(gz_path, "rb") as fi, open(out_path, "wb") as fo:
                while True:
                    if self._stop.is_set():
                        raise SnapshotError("已取消")
                    chunk = fi.read(1 << 20)
                    if not chunk:
                        break
                    raw_done += len(chunk)
                    if raw_done > MAX_RAW_BYTES:
                        raise SnapshotError("解压后快照体积超出上限")
                    fo.write(chunk)
                    self._set(
                        state="importing",
                        progress=round(0.9 + 0.05 * min(1.0, raw_done / MAX_RAW_BYTES), 3),
                    )
        except SnapshotError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise SnapshotError(f"快照解压失败：{exc}") from exc
        return raw_done

    def _provision(self, has_local: bool = False) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_files()
        self._set(state="checking", progress=0.0, error="", data_version="", source="", imported=0)

        meta, manifest_src = self._fetch_manifest()
        version = str(meta.get("data_version") or "")
        sha256 = str(meta.get("sha256") or "").lower()
        size_hint = int(meta.get("size") or 0)
        self._set(data_version=version)

        # 已导入的版本与清单相同：什么都不下，只记检查时间
        if has_local and self.cache.get_meta(SNAPSHOT_VERSION_META) == version:
            self._mark_checked()
            self._set(state="ready", progress=1.0, error="")
            log.info("离线快照已是最新（数据版本 %s）", version)
            return

        urls: list[str] = []
        for u in [meta.get("url"), *(meta.get("mirrors") or [])]:
            if isinstance(u, str) and u and u not in urls:
                urls.append(u)
        if not urls:
            raise SnapshotError("快照清单里没有下载地址")

        part = self.dir / "snapshot.db.gz.part"
        gz_path = self.dir / "snapshot.download.gz"
        import_db = self.dir / "snapshot.import.db"

        errors: list[str] = []
        downloaded = False
        for url in urls:
            if self._stop.is_set():
                raise SnapshotError("已取消")
            try:
                self._set(state="downloading", progress=0.0)
                self._download_one(url, part, sha256, size_hint)
                part.replace(gz_path)
                self._set(source=url)
                downloaded = True
                log.info("离线快照已下载：%s（%d 字节，清单来自 %s）", url, size_hint or gz_path.stat().st_size, manifest_src)
                break
            except Exception as exc:  # noqa: BLE001
                part.unlink(missing_ok=True)
                if self._stop.is_set():
                    raise SnapshotError("已取消") from exc
                errors.append(f"{url}: {exc}")
                log.warning("离线快照下载失败（换下一个源）：%s - %s", url, exc)
        if not downloaded:
            raise SnapshotError("离线快照下载失败：" + "；".join(errors)[-280:])

        try:
            self._set(state="importing", progress=0.9)
            self._decompress(gz_path, import_db)
            self._set(state="importing", progress=0.97)
            moved = self.cache.import_snapshot(import_db)
        finally:
            for p in (gz_path, import_db, part):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

        # 记录版本与检查时间：下次启动同版本直接跳过，换版本才增量更新
        self.cache.set_meta(SNAPSHOT_VERSION_META, version)
        self._mark_checked()
        self._set(state="ready", progress=1.0, imported=int(moved), error="")
        log.info("离线快照已导入：%d 条 OD 记录（数据版本 %s）", moved, version)
