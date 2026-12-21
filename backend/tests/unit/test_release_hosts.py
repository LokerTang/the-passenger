"""发版工具默认目标：GitHub（Gitee 仅保留为 --host gitee 的旧通道）。

这些断言防止再次出现「代码推了 GitHub、Release 附件却发到 Gitee」或改默认 host
后下载地址/版本清单仍指向旧域名的回归。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import make_release as mr  # noqa: E402


def test_default_release_host_is_github():
    assert mr.DEFAULT_HOST == "github"
    assert mr.GH_REPO == "LokerTang/the-passenger"
    args = mr.build_parser().parse_args(["0.4.4"])
    assert args.host == "github"
    assert mr.build_parser().parse_args(["0.4.4", "--host", "gitee"]).host == "gitee"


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
    # 旧 Gitee 通道保持原地址
    assert (
        mr.release_asset_url("v0.4.4", "app.zip", "gitee")
        == "https://gitee.com/loker2077/the-passenger/releases/download/v0.4.4/app.zip"
    )


def test_token_env_prefers_github(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GH_TOKEN", "gh-fallback")
    assert mr.token_from_env("github") == "gh-fallback"

    monkeypatch.setenv("GITHUB_TOKEN", "gh-primary")
    assert mr.token_from_env("github") == "gh-primary"

    monkeypatch.setenv("GITEE_TOKEN", "gt-token")
    assert mr.token_from_env("gitee") == "gt-token"


def test_write_manifest_points_to_selected_host(tmp_path, monkeypatch):
    monkeypatch.setattr(mr, "ROOT", tmp_path)
    zip_path = tmp_path / "ThePassenger-v0.4.4-win64.zip"
    zip_path.write_bytes(b"x")

    meta = mr.write_manifest("0.4.4", zip_path, "abc", 1)
    saved = json.loads((tmp_path / "version.json").read_text(encoding="utf-8"))
    assert saved == meta
    assert meta["page"] == "https://github.com/LokerTang/the-passenger/releases/tag/v0.4.4"
    assert meta["package"]["url"] == (
        "https://github.com/LokerTang/the-passenger/releases/download/v0.4.4/"
        "ThePassenger-v0.4.4-win64.zip"
    )

    gitee = mr.write_manifest("0.4.4", zip_path, "abc", 1, host="gitee")
    assert gitee["page"] == "https://gitee.com/loker2077/the-passenger/releases/tag/v0.4.4"
    assert gitee["package"]["url"].startswith("https://gitee.com/loker2077/the-passenger/")


def test_release_notes_use_qr_instead_of_pwa_link():
    """GitHub Release 正文不放网页版 PWA 地址链接，只贴二维码（自动作为附件上传）。"""
    notes = (ROOT / "docs" / "release-notes-0.4.3.md").read_text(encoding="utf-8")
    assert "rail-weekend-trip.app.workbuddy.host" not in notes
    assert "qr-link.png" in notes
    assert mr.PWA_QR.exists(), "docs/qr-link.png 必须在，发版时会自动作为 release 附件上传"
