"""发版工具：默认双源（Gitee 主 + GitHub 备）、向后兼容字段与保留策略。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import make_release as mr  # noqa: E402
import prune_releases as pr  # noqa: E402
import publish_mobile_data as pmd  # noqa: E402


def test_default_release_is_gitee_primary_github_mirror():
    assert mr.PRIMARY_HOST == "gitee" and mr.MIRROR_HOST == "github"
    assert mr.DEFAULT_HOST == "gitee"
    assert mr.resolve_hosts() == ("gitee", "github")
    args = mr.build_parser().parse_args(["0.4.4"])
    assert args.host == "both"
    assert mr.resolve_hosts(args.host) == ("gitee", "github")
    assert mr.resolve_hosts("gitee") == ("gitee",)
    assert mr.resolve_hosts("github") == ("github",)


def test_release_urls_follow_host():
    assert mr.target_remote("github") == "github"
    assert mr.target_remote("gitee") == "origin"

    assert (
        mr.release_tag_url("v0.4.4", "github")
        == "https://github.com/LokerTang/the-passenger/releases/tag/v0.4.4"
    )
    assert (
        mr.release_asset_url("v0.4.4", "ThePassenger-v0.4.4-win64.zip", "github")
        == "https://github.com/LokerTang/the-passenger/releases/download/v0.4.4/ThePassenger-v0.4.4-win64.zip"
    )
    assert (
        mr.release_asset_url("data-202612210853", "mobile-data.json", "github")
        == "https://github.com/LokerTang/the-passenger/releases/download/data-202612210853/mobile-data.json"
    )
    assert (
        mr.release_asset_url("v0.4.4", "app.zip", "gitee")
        == "https://gitee.com/loker2077/the-passenger/releases/download/v0.4.4/app.zip"
    )
    assert (
        mr.release_asset_url("data-202612210853", "mobile-data.json")
        == "https://gitee.com/loker2077/the-passenger/releases/download/data-202612210853/mobile-data.json"
    ), "默认下载地址必须是 Gitee 主源"


def test_token_env_prefers_github(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GH_TOKEN", "gh-fallback")
    assert mr.token_from_env("github") == "gh-fallback"

    monkeypatch.setenv("GITHUB_TOKEN", "gh-primary")
    assert mr.token_from_env("github") == "gh-primary"

    monkeypatch.setenv("GITEE_TOKEN", "gt-token")
    assert mr.token_from_env("gitee") == "gt-token"


def test_write_manifest_dual_host_is_backward_compatible(tmp_path, monkeypatch):
    monkeypatch.setattr(mr, "ROOT", tmp_path)
    zip_path = tmp_path / "ThePassenger-v0.4.4-win64.zip"
    zip_path.write_bytes(b"x")

    meta = mr.write_manifest("0.4.4", zip_path, "abc", 1, hosts=("gitee", "github"))
    saved = json.loads((tmp_path / "version.json").read_text(encoding="utf-8"))
    assert saved == meta
    # 老客户端只读 page / package.url：必须是 Gitee
    assert meta["page"] == "https://gitee.com/loker2077/the-passenger/releases/tag/v0.4.4"
    assert meta["package"]["url"] == (
        "https://gitee.com/loker2077/the-passenger/releases/download/v0.4.4/"
        "ThePassenger-v0.4.4-win64.zip"
    )
    assert meta["package"]["name"] == "ThePassenger-v0.4.4-win64.zip"
    assert meta["package"]["sha256"] == "abc" and meta["package"]["size"] == 1
    # 新客户端才认识的回退地址
    assert meta["page_mirrors"] == [
        "https://github.com/LokerTang/the-passenger/releases/tag/v0.4.4"
    ]
    assert meta["package"]["mirrors"] == [
        "https://github.com/LokerTang/the-passenger/releases/download/v0.4.4/"
        "ThePassenger-v0.4.4-win64.zip"
    ]

    single = mr.write_manifest("0.4.4", zip_path, "abc", 1, host="github")
    assert single["page"].startswith("https://github.com/LokerTang/the-passenger/")
    assert "page_mirrors" not in single and "mirrors" not in single["package"]


def test_write_manifest_includes_android_update_info(tmp_path, monkeypatch):
    """version.json 的 android 块：版本 / versionCode / 大小 / sha256 / 主备地址。"""
    monkeypatch.setattr(mr, "ROOT", tmp_path)
    zip_path = tmp_path / "ThePassenger-v0.7.0-win64.zip"
    zip_path.write_bytes(b"zip")
    apk_path = tmp_path / "ThePassenger-v0.7.0-android.apk"
    apk_path.write_bytes(b"fake-apk-bytes")

    meta = mr.write_manifest(
        "0.7.0", zip_path, "abc", 3, hosts=("gitee", "github"), apk_path=apk_path
    )
    android = meta["android"]
    assert android["version"] == "0.7.0"
    assert android["version_code"] == 700
    assert android["name"] == "ThePassenger-v0.7.0-android.apk"
    assert android["url"] == (
        "https://gitee.com/loker2077/the-passenger/releases/download/"
        "v0.7.0/ThePassenger-v0.7.0-android.apk"
    )
    assert android["mirrors"] == [
        "https://github.com/LokerTang/the-passenger/releases/download/"
        "v0.7.0/ThePassenger-v0.7.0-android.apk"
    ]
    assert android["size"] == len(b"fake-apk-bytes")
    assert android["sha256"] == hashlib.sha256(b"fake-apk-bytes").hexdigest()

    single = mr.write_manifest(
        "0.7.0", zip_path, "abc", 3, host="gitee", apk_path=apk_path
    )
    assert "mirrors" not in single["android"], "单平台发布没有镜像地址"
    # 不传 APK 时保持旧清单结构（老脚本/老测试兼容）
    legacy = mr.write_manifest("0.7.0", zip_path, "abc", 3, hosts=("gitee",))
    assert "android" not in legacy


def test_gitee_api_asset_download_url_is_browser_cors_friendly():
    """Gitee 普通 Release 下载有 302 CORS 问题；API 附件下载接口带 ACAO:*，是 PWA 的下载源。"""
    url = mr.gitee_api_asset_download_url(1530826, 4407809)
    assert url == (
        "https://gitee.com/api/v5/repos/loker2077/the-passenger/releases/"
        "1530826/attach_files/4407809/download"
    )
    assert pmd.gitee_attach_files is mr.gitee_attach_files


def test_build_manifest_prepends_gitee_api_url_to_mirrors():
    kwargs = dict(
        schema=3,
        version="202612281642",
        generated_at="2026-12-28 16:42",
        city_count=35,
        points=9644,
        tag="data-202612281642",
        bundle_name="mobile-data.json",
        digest="abc",
        size=100,
        min_app_version="0.3.1",
        notes="测试",
    )
    api_url = mr.gitee_api_asset_download_url(1530826, 4407809)
    both = pmd.build_manifest(hosts=("gitee", "github"), gitee_api_url=api_url, **kwargs)
    assert both["bundle_url"].startswith(
        "https://gitee.com/loker2077/the-passenger/releases/download/data-202612281642/"
    )
    assert both["bundle_mirrors"][0] == api_url, "浏览器跨域地址排在镜像第一位"
    assert both["bundle_mirrors"][1].startswith(
        "https://github.com/LokerTang/the-passenger/releases/download/data-202612281642/"
    )
    only_gitee = pmd.build_manifest(hosts=("gitee",), gitee_api_url=api_url, **kwargs)
    assert only_gitee["bundle_mirrors"] == [api_url], "只发 Gitee 时仍保留跨域下载地址"
    # 老调用不传 gitee_api_url 时保持原行为
    legacy = pmd.build_manifest(hosts=("gitee",), **kwargs)
    assert "bundle_mirrors" not in legacy


def test_find_gitee_api_url_resolves_attach_file_id(monkeypatch):
    monkeypatch.setattr(
        pmd,
        "find_release",
        lambda tag, token, host: {
            "id": 99,
            "assets": [{"name": "mobile-data.json", "browser_download_url": "https://x"}],
        },
    )
    monkeypatch.setattr(
        pmd,
        "gitee_attach_files",
        lambda rid, token: [{"id": 123, "name": "mobile-data.json"}],
    )
    url = pmd.find_gitee_api_url("data-x", "mobile-data.json", "t")
    assert url == (
        "https://gitee.com/api/v5/repos/loker2077/the-passenger/releases/"
        "99/attach_files/123/download"
    )


def test_gitee_api_asset_download_url_is_browser_cors_friendly():
    """Gitee 普通 Release 下载有 302 CORS 问题；API 附件下载接口带 ACAO:*，是 PWA 的下载源。"""
    url = mr.gitee_api_asset_download_url(1530826, 4407809)
    assert url == (
        "https://gitee.com/api/v5/repos/loker2077/the-passenger/releases/"
        "1530826/attach_files/4407809/download"
    )
    assert pmd.gitee_attach_files is mr.gitee_attach_files


def test_build_manifest_prepends_gitee_api_url_to_mirrors():
    kwargs = dict(
        schema=3,
        version="202612281642",
        generated_at="2026-12-28 16:42",
        city_count=35,
        points=9644,
        tag="data-202612281642",
        bundle_name="mobile-data.json",
        digest="abc",
        size=100,
        min_app_version="0.3.1",
        notes="测试",
    )
    api_url = mr.gitee_api_asset_download_url(1530826, 4407809)
    both = pmd.build_manifest(hosts=("gitee", "github"), gitee_api_url=api_url, **kwargs)
    assert both["bundle_url"].startswith(
        "https://gitee.com/loker2077/the-passenger/releases/download/data-202612281642/"
    )
    assert both["bundle_mirrors"][0] == api_url, "浏览器跨域地址排在镜像第一位"
    assert both["bundle_mirrors"][1].startswith(
        "https://github.com/LokerTang/the-passenger/releases/download/data-202612281642/"
    )
    only_gitee = pmd.build_manifest(hosts=("gitee",), gitee_api_url=api_url, **kwargs)
    assert only_gitee["bundle_mirrors"] == [api_url], "只发 Gitee 时仍保留跨域下载地址"
    # 老调用不传 gitee_api_url 时保持原行为
    legacy = pmd.build_manifest(hosts=("gitee",), **kwargs)
    assert "bundle_mirrors" not in legacy


def test_find_gitee_api_url_resolves_attach_file_id(monkeypatch):
    monkeypatch.setattr(
        pmd,
        "find_release",
        lambda tag, token, host: {
            "id": 99,
            "assets": [{"name": "mobile-data.json", "browser_download_url": "https://x"}],
        },
    )
    monkeypatch.setattr(
        pmd,
        "gitee_attach_files",
        lambda rid, token: [{"id": 123, "name": "mobile-data.json"}],
    )
    url = pmd.find_gitee_api_url("data-x", "mobile-data.json", "t")
    assert url == (
        "https://gitee.com/api/v5/repos/loker2077/the-passenger/releases/"
        "99/attach_files/123/download"
    )


def test_build_manifest_has_gitee_primary_and_github_mirror():
    kwargs = dict(
        schema=3,
        version="202612211200",
        generated_at="2026-12-21 12:00",
        city_count=29,
        points=7779,
        tag="data-202612211200",
        bundle_name="mobile-data.json",
        digest="abc",
        size=100,
        min_app_version="0.3.1",
        notes="测试",
    )
    both = pmd.build_manifest(hosts=("gitee", "github"), **kwargs)
    assert both["bundle_url"] == (
        "https://gitee.com/loker2077/the-passenger/releases/download/"
        "data-202612211200/mobile-data.json"
    )
    assert both["bundle_mirrors"] == [
        "https://github.com/LokerTang/the-passenger/releases/download/"
        "data-202612211200/mobile-data.json"
    ]
    # 老客户端字段保持不变
    assert both["sha256"] == "abc" and both["size"] == 100

    only_gitee = pmd.build_manifest(hosts=("gitee",), **kwargs)
    assert "bundle_mirrors" not in only_gitee


def _rel(tag: str, day: int, assets: list[tuple[int, str, int]]) -> dict:
    return {
        "id": f"id-{tag}",
        "tag_name": tag,
        "created_at": f"2026-12-{day:02d}T00:00:00Z",
        "assets": [{"id": a, "name": n, "size": s} for a, n, s in assets],
    }


def test_prune_plan_keeps_latest_three_and_protects_manifest_release():
    releases = [
        _rel("v0.4.1", 1, [(1, "ThePassenger-v0.4.1-win64.zip", 100), (2, "ThePassenger-v0.4.1-android.apk", 10)]),
        _rel("v0.4.2", 2, [(3, "ThePassenger-v0.4.2-win64.zip", 100)]),
        _rel("v0.4.3", 3, [(4, "ThePassenger-v0.4.3-win64.zip", 100)]),
        _rel("v0.4.4", 4, [(5, "ThePassenger-v0.4.4-win64.zip", 100)]),
        _rel("v0.4.5", 5, [(6, "ThePassenger-v0.4.5-win64.zip", 100)]),
        _rel("data-202612010000", 1, [(7, "mobile-data.json", 3)]),
        _rel("data-202612020000", 2, [(8, "mobile-data.json", 3)]),
        _rel("data-202612030000", 3, [(9, "mobile-data.json", 3)]),
        _rel("data-202612040000", 4, [(10, "mobile-data.json", 3)]),
        _rel("data-manifest", 5, [(11, "manifest.json", 1)]),
    ]
    plan = pr.plan_prune("gitee", releases, keep=3, keep_data=3)
    deleted = [(p["tag"], p["asset_id"]) for p in plan]
    assert ("v0.4.1", 1) in deleted and ("v0.4.1", 2) in deleted, "老版本整套安装包都清"
    assert ("v0.4.2", 3) in deleted
    assert all(tag not in ("v0.4.3", "v0.4.4", "v0.4.5") for tag, _ in deleted), "最新 3 套保留"
    assert ("data-202612010000", 7) in deleted, "最旧数据包清理"
    assert all(tag not in ("data-202612020000", "data-202612030000", "data-202612040000") for tag, _ in deleted)
    assert all(tag != "data-manifest" for tag, _ in deleted), "固定 CORS 清单 Release 永不清理"
    assert all(p["host"] == "gitee" for p in plan)

    # GitHub 用同一套规则，互不影响
    plan_gh = pr.plan_prune("github", releases, keep=3, keep_data=3)
    assert len(plan_gh) == len(plan) and all(p["host"] == "github" for p in plan_gh)


def test_release_notes_use_qr_instead_of_pwa_link():
    """Release 正文不放网页版 PWA 地址链接，只贴二维码（自动作为附件上传）。"""
    notes = (ROOT / "docs" / "release-notes-0.4.3.md").read_text(encoding="utf-8")
    assert "rail-weekend-trip.app.workbuddy.host" not in notes
    assert "qr-link.png" in notes
    assert mr.PWA_QR.exists(), "docs/qr-link.png 必须在，发版时会自动作为 release 附件上传"


def test_prune_lists_github_with_repo_prefix_and_query_params(monkeypatch):
    """真实冒烟踩过的坑：GitHub 列表少了 /repos/<repo> 前缀会 404；
    per_page 必须走 params 传递，拼进 path 会被 httpx 合并/丢弃后只拿到默认 20 条。"""
    import httpx

    seen: dict = {}

    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return []

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, params=None, **kw):
            seen["url"] = url
            seen["params"] = params
            return Resp()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    assert pr._fetch_json("github", "/releases", "tok", params={"per_page": 100, "page": 2}) == []
    assert seen["url"] == "https://api.github.com/repos/LokerTang/the-passenger/releases"
    assert seen["params"] == {"per_page": 100, "page": 2}

    pr._fetch_json("gitee", "/releases", "gtok", params={"per_page": 100, "page": 1})
    assert seen["url"] == "https://gitee.com/api/v5/repos/loker2077/the-passenger/releases"
    assert seen["params"] == {"per_page": 100, "page": 1, "access_token": "gtok"}

    calls = []
    monkeypatch.setattr(
        pr,
        "_fetch_json",
        lambda host, path, token, params=None: (calls.append((path, params)) or []),
    )
    assert pr.list_releases("github", "tok") == []
    assert calls == [("/releases", {"per_page": 100, "page": 1})]


def test_build_desktop_snapshot_manifest_gitee_primary_and_github_mirror(tmp_path):
    import publish_desktop_snapshot as pds

    db = tmp_path / "snapshot.db"
    db.write_bytes(b"raw-sqlite-bytes")
    both = pds.build_snapshot_manifest(
        db_path=db,
        digest="abc",
        size=123,
        version="202612211200",
        generated_at="2026-12-21 12:00",
        tag="snapshot-202612211200",
        hosts=("gitee", "github"),
        min_app_version="0.4.3",
        notes="测试",
    )
    assert both["schema"] == 1
    assert both["url"] == (
        "https://gitee.com/loker2077/the-passenger/releases/download/"
        "snapshot-202612211200/snapshot.db.gz"
    )
    assert both["mirrors"] == [
        "https://github.com/LokerTang/the-passenger/releases/download/"
        "snapshot-202612211200/snapshot.db.gz"
    ]
    assert both["sha256"] == "abc" and both["size"] == 123 and both["raw_size"] == 16
    assert both["slim"] is True and both["slim_version"] == 1
    assert both["kept_fields"] == len(pds.SLIM_KEEP_FIELDS)
    single = pds.build_snapshot_manifest(
        db_path=db,
        digest="abc",
        size=123,
        version="202612211200",
        generated_at="2026-12-21 12:00",
        tag="snapshot-202612211200",
        hosts=("gitee",),
        min_app_version="0.4.3",
    )
    assert "mirrors" not in single
    full = pds.build_snapshot_manifest(
        db_path=db,
        digest="abc",
        size=123,
        version="202612211200",
        generated_at="2026-12-21 12:00",
        tag="snapshot-202612211200",
        hosts=("gitee", "github"),
        min_app_version="0.4.3",
        slim=False,
    )
    assert full["slim"] is False and full["slim_version"] == 0
    assert full["kept_fields"] == pds.EXPECTED_FIELDS


def test_prune_keeps_latest_snapshots_and_protects_manifest_release():
    releases = [
        _rel("snapshot-202612011200", 1, [(21, "snapshot.db.gz", 60)]),
        _rel("snapshot-202612021200", 2, [(22, "snapshot.db.gz", 60)]),
        _rel("snapshot-202612031200", 3, [(23, "snapshot.db.gz", 60)]),
        _rel("snapshot-202612041200", 4, [(24, "snapshot.db.gz", 60)]),
        _rel("snapshot-202612051200", 5, [(25, "snapshot.db.gz", 60)]),
        _rel("snapshot-manifest", 6, [(26, "manifest.json", 1)]),
        _rel("v0.4.5", 7, [(27, "ThePassenger-v0.4.5-win64.zip", 26)]),
        _rel("data-202612051200", 8, [(28, "mobile-data.json", 3)]),
    ]
    plan = pr.plan_prune("github", releases, keep=3, keep_data=3, keep_snapshot=3)
    deleted = [(p["tag"], p["asset_id"]) for p in plan]
    assert ("snapshot-202612011200", 21) in deleted
    assert ("snapshot-202612021200", 22) in deleted
    assert all(
        tag not in ("snapshot-202612031200", "snapshot-202612041200", "snapshot-202612051200",
                    "snapshot-manifest", "v0.4.5", "data-202612051200")
        for tag, _ in deleted
    )


def test_desktop_spec_does_not_bundle_snapshot():
    """安装包不再内置 snapshot.db：datas 列表里不能出现它（首次运行联网下载）。"""
    spec = (ROOT / "desktop" / "the-passenger.spec").read_text(encoding="utf-8")
    datas_block = spec.split("datas = [", 1)[1].split("]", 1)[0]
    assert "snapshot.db" not in datas_block, "snapshot.db 不应再打进 exe"
    assert "stations.csv" in datas_block and "web" in datas_block


def test_release_body_qr_relative_becomes_host_absolute_url():
    """Release 正文里的相对二维码必须按平台替换成绝对附件地址。

    实测发布 v0.5.0 时正文原样上传了 `src="qr-link.png"`：Release 页不解析相对路径，
    图片裂开；两平台各自的附件 URL 又不同，必须分别替换。
    """
    body = '下载见下方\n\n<img src="qr-link.png" width="240" />\n'
    gh = mr.render_release_body(body, "v0.5.0", "github")
    gitee = mr.render_release_body(body, "v0.5.0", "gitee")
    assert 'src="https://github.com/LokerTang/the-passenger/releases/download/v0.5.0/qr-link.png"' in gh
    assert 'src="https://gitee.com/loker2077/the-passenger/releases/download/v0.5.0/qr-link.png"' in gitee
    assert 'src="qr-link.png"' not in gh and 'src="qr-link.png"' not in gitee
    assert mr.render_release_body("没有二维码", "v0.5.0", "github") == "没有二维码"


def test_prune_never_deletes_full_backup_assets_or_releases():
    """全量母本/备份（GitHub 保留的全量数据）不计入保留份数也永不清理。"""
    releases = [
        _rel("snapshot-full-202612010000", 1, [(31, "snapshot-full.db.gz", 400)]),
        _rel("data-full-202612020000", 2, [(32, "passenger-full.db.gz", 400)]),
        _rel("data-202612010000", 1, [(33, "mobile-data.json", 3), (38, "full-backup.tar.gz", 50)]),
        _rel("data-202612020000", 2, [(34, "mobile-data.json", 3)]),
        _rel("data-202612030000", 3, [(35, "mobile-data.json", 3)]),
        _rel("data-202612040000", 4, [(36, "mobile-data.json", 3)]),
        _rel("data-202612050000", 5, [(37, "mobile-data.json", 3)]),
    ]
    plan = pr.plan_prune("github", releases, keep=3, keep_data=3)
    deleted_ids = {p["asset_id"] for p in plan}
    assert 31 not in deleted_ids and 32 not in deleted_ids, "全量备份 Release 不动"
    assert 33 in deleted_ids and 34 in deleted_ids, "普通旧数据包照常清理（只留最近 3 份）"
    assert all(i not in deleted_ids for i in (35, 36, 37)), "最近 3 份数据包保留"
    assert 38 not in deleted_ids, "同 Release 里的全量附件也豁免"
