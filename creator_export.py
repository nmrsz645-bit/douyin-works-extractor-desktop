"""导出已添加的作者快照。只依赖主页资料，不需要任何作品或网络请求。"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import quote


HEADERS = (
    "作者主页链接", "作者昵称", "抖音号", "粉丝数", "关注数", "总获赞数",
    "个人简介", "头像链接", "作者唯一ID", "添加时间", "最后提取时间", "资料状态",
)
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _text(value) -> str:
    return _INVALID_XML.sub("", str(value)) if value is not None else ""


def _local_time(value, *, utc: bool = False) -> datetime | None:
    """SQLite CURRENT_TIMESTAMP 是 UTC，update_last_fetched 写的是本地 ISO 时间。"""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if utc and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.replace(tzinfo=None, microsecond=0)
    except (ValueError, OverflowError, OSError):
        return None


def creator_workbook(creators: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "作者主页"
    sheet.freeze_panes = "C2"
    sheet.sheet_view.showGridLines = False
    widths = (45, 22, 24, 15, 14, 17, 44, 44, 36, 24, 24, 15)
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.append(HEADERS)
    sheet.row_dimensions[1].height = 26
    center = Alignment(horizontal="center", vertical="center")
    wrap = Alignment(vertical="center", wrap_text=True)
    number = Alignment(horizontal="right", vertical="center", indent=1)
    header_fill = PatternFill("solid", fgColor="1F4E78")
    stripe = PatternFill("solid", fgColor="F1F6FB")
    header_font = Font(bold=True, color="FFFFFF")
    link_font = Font(color="165CA0", underline="single")
    unread_font = Font(color="935100")
    for cell in sheet[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center

    for index, creator in enumerate(creators, 2):
        uid = _text(creator["sec_uid"])
        homepage = "https://www.douyin.com/user/" + quote(uid, safe="")
        nickname = _text(creator.get("nickname"))
        avatar = _text(creator.get("avatar_url")).strip()
        # 旧库里未读作者的三个计数默认为 0，不能当作实际读到的零值。
        counts = [creator.get(key) if nickname else None
                  for key in ("follower_count", "following_count", "total_likes")]
        values = (
            homepage, nickname, _text(creator.get("douyin_id")), *counts,
            _text(creator.get("bio")), avatar, uid,
            _local_time(creator.get("added_at"), utc=True),
            _local_time(creator.get("last_fetched_at")),
            "已读取" if nickname else "未读取",
        )
        for col, value in enumerate(values, 1):
            cell = sheet.cell(index, col)
            if isinstance(value, str):
                # 保留前导零，昵称/签名中的等号、错误码等一律按字面文本写入。
                if value:
                    cell.value = value
                    cell.data_type = "s"
            else:
                cell.value = value
            cell.alignment = wrap
            if index % 2 == 1:
                cell.fill = stripe
            if col in (1, 8) and value.lower().startswith(("https://", "http://")):
                cell.hyperlink = value
                cell.font = link_font
            elif col in (3, 9):
                cell.number_format = "@"
            elif col in (4, 5, 6):
                cell.number_format = "#,##0"
                cell.alignment = number
            elif col in (10, 11):
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
                cell.alignment = center
            elif col == 12:
                cell.alignment = center
                if not nickname:
                    cell.font = unread_font

    sheet.auto_filter.ref = sheet.dimensions
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
