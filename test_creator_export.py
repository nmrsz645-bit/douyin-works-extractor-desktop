"""作者主页表格回归测试，全部使用临时库和虚构资料。"""
import asyncio
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import UploadFile
from openpyxl import load_workbook

import db
from creator_export import creator_workbook
from spider import DouyinSpider, Profile
from web import app as web


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "authors.db")
    db.init_db()


def test_all_profiles_without_works_and_reimport(tmp_path, monkeypatch):
    first = db.add_creator("自定义名字", "sec-1")
    other = db.add_creator("同名作者", "sec-2")
    db.add_creator("博主_占位", "sec-3")
    assert db.add_creator("重复输入", "sec-1") == first
    profile = web._profile_from_user({
        "nickname": "同名作者", "unique_id": "00012345678901234567",
        "follower_count": 57001, "following_count": 0, "total_favorited": "12345678",
        "avatar_medium": {"url_list": ["https://example.org/a.jpg?a=1&b=2"]},
        "signature": "作者简介\n第二行 🌻",
    })
    db.update_creator_profile(first, profile)
    db.update_creator_profile(other, {"nickname": "同名作者", "total_likes": 0})
    with db.get_db() as conn:
        conn.execute("UPDATE creators SET added_at='2026-12-24 18:15:03' WHERE id=?", (first,))
        conn.execute("UPDATE creators SET enabled=0 WHERE id=?", (other,))
        assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 0

    before = db.list_creators()
    path = tmp_path / "导出主页.xlsx"
    monkeypatch.setattr(web, "_choose_creator_export_path", lambda: str(path))
    assert web.api_save_creators_xlsx() == {"ok": True, "count": 3, "unread": 1, "path": str(path)}
    assert db.list_creators() == before
    sheet = load_workbook(path).active
    assert sheet.max_row == 4 and sheet.max_column == 12
    assert [cell.value for cell in sheet[1]] == [
        "作者主页链接", "作者昵称", "抖音号", "粉丝数", "关注数", "总获赞数",
        "个人简介", "头像链接", "作者唯一ID", "添加时间", "最后提取时间", "资料状态",
    ]
    links = [f"https://www.douyin.com/user/sec-{i}" for i in range(1, 4)]
    assert [c.value for c in sheet["A"][1:]] == links
    assert [c.hyperlink.target for c in sheet["A"][1:]] == links
    assert [c.value for c in sheet[2][1:9]] == [
        "同名作者", "00012345678901234567", 57001, 0, 12345678, "作者简介\n第二行 🌻",
        "https://example.org/a.jpg?a=1&b=2", "sec-1",
    ]
    assert sheet["H2"].hyperlink.target == sheet["H2"].value
    assert sheet["J2"].value == datetime(2026, 12, 24, 18, 15, 3, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    assert sheet["K2"].value is None and sheet["L2"].value == "已读取"
    assert sheet["D3"].value is None and sheet["F3"].value == 0
    assert sheet["I3"].value == "sec-2" and sheet["B3"].value == "同名作者"
    assert [c.value for c in sheet[4][1:8]] == [None] * 7
    assert sheet["I4"].value == "sec-3" and isinstance(sheet["J4"].value, datetime)
    assert sheet["K4"].value is None and sheet["L4"].value == "未读取"
    assert sheet.auto_filter.ref == "A1:L4" and sheet.freeze_panes == "C2"
    # 走软件现有导入入口，表头不能成为第 4 个网址。
    upload = UploadFile(filename=path.name, file=BytesIO(path.read_bytes()))
    result = asyncio.run(web.api_import_file(upload))
    assert result == {"urls": "\n".join(links), "count": 3}


def test_sparse_profile_and_literal_text():
    cid = db.add_creator("旧名", "sec-x")
    db.update_creator_profile(cid, web._profile_from_user({
        "nickname": "=1+1", "short_id": "0004", "signature": "=2+2\x01",
        "follower_count": "30", "following_count": 10, "total_favorited": 77,
        "avatar_medium": None, "avatar_thumb": {"url_list": ["file:///invalid"]},
    }))
    db.ingest_crawl_results(cid, [], Profile.from_user({"nickname": "=1+1", "following_count": 0}).to_dict())
    with db.get_db() as conn:
        conn.execute("UPDATE creators SET last_fetched_at='2026-12-25T13:04:05.654321'")
    db.update_creator_profile(cid, {"follower_count": 50})
    sheet = load_workbook(BytesIO(creator_workbook(db.list_creators()))).active
    assert [c.value for c in sheet[2][1:7]] == ["=1+1", "0004", 50, 0, 77, "=2+2"]
    assert sheet["B2"].data_type == sheet["G2"].data_type == "s"
    assert sheet["H2"].hyperlink is None
    assert sheet["K2"].value == datetime(2026, 12, 25, 13, 4, 5)


def test_empty_cancel_and_write_failure_do_not_damage_files(tmp_path, monkeypatch):
    choose = Mock(return_value="")
    monkeypatch.setattr(web, "_choose_creator_export_path", choose)
    assert web.api_save_creators_xlsx().status_code == 400
    choose.assert_not_called()
    db.add_creator("待补读", "sec-1")
    assert web.api_save_creators_xlsx() == {"ok": False, "cancelled": True}
    choose.return_value = str(tmp_path / "wrong.csv")
    assert web.api_save_creators_xlsx().status_code == 400
    assert not (tmp_path / "wrong.csv").exists()
    existing = tmp_path / "原表.xlsx"
    existing.write_bytes(b"original")
    choose.return_value = str(existing)
    monkeypatch.setattr(Path, "replace", Mock(side_effect=PermissionError))
    assert web.api_save_creators_xlsx().status_code == 500
    assert existing.read_bytes() == b"original"
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("outcome", ["ok", "failed", "incomplete"])
def test_update_extraction_time_only_after_success(monkeypatch, outcome):
    import sys

    cid = db.add_creator("作者", "sec-a")
    with db.get_db() as conn:
        conn.execute("UPDATE creators SET last_fetched_at='2025-01-01T01:02:03'")

    class FakeSpider:
        profile = None
        _error = "读取失败" if outcome == "failed" else None

        def __init__(self, **options):
            self.save = options["on_videos"]

        async def fetch(self, sec_uid, max_retries):
            video = DouyinSpider._parse_aweme({"aweme_id": "V1", "desc": "测试作品"}).to_dict()
            if outcome == "ok":
                self.save([video])
            return [video]

    monkeypatch.setattr(web, "_extract_state", web._extract_state.copy())
    monkeypatch.setattr(web, "DouyinSpider", FakeSpider)
    monkeypatch.setitem(sys.modules, "transcriber", SimpleNamespace(WHISPER_AVAILABLE=False))
    if not hasattr(asyncio, "ProactorEventLoop"):
        monkeypatch.setattr(asyncio, "ProactorEventLoop", asyncio.new_event_loop, raising=False)
    result = asyncio.run(web.api_run_fetch(creator_ids=[cid], start_at="", end_at="", max_per_creator=1))
    assert bool(result["failed"]) == (outcome != "ok")
    last = db.list_creators()[0]["last_fetched_at"]
    assert (last != "2025-01-01T01:02:03") == (outcome == "ok")
    sheet = load_workbook(BytesIO(creator_workbook(db.list_creators()))).active
    assert sheet["K2"].value == datetime.fromisoformat(last).replace(microsecond=0)
