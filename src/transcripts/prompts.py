"""最近 user prompts：跨源时间解析与统一渲染。

各源模块只负责从自己的存储里取出用户消息；本模块提供统一的时间窗口
解析、异常文本清理和终端渲染，保证 `transcripts prompts` 输出一致。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CHINA_TZ = ZoneInfo("Asia/Shanghai")


def parse_since_ms(since: str | None, days: int | None) -> int | None:
    """`--since 7d|YYYY-MM-DD` 优先；否则用 `--days N`（0/None = 不限）。"""
    now = datetime.now(CHINA_TZ)
    if since:
        value = since.strip()
        try:
            if value.endswith("d"):
                return int((now - timedelta(days=int(value[:-1]))).timestamp() * 1000)
            dt = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=CHINA_TZ)
            return int(dt.timestamp() * 1000)
        except (ValueError, TypeError):
            return None
    if not days:
        return None
    return int((now - timedelta(days=days)).timestamp() * 1000)


def _flatten(text: str) -> str:
    return " ".join(text.split())


def render(rows: list[dict], *, full: bool = False, width: int = 300) -> str:
    """每条 prompt 一行标题 + 缩进正文；默认单行截断，`full` 保留原文。"""
    lines: list[str] = []
    for row in rows:
        title = _flatten(row.get("session_title") or row.get("session_id") or "")
        if not full and len(title) > 60:
            title = title[:60] + "…"
        project = row.get("project") or ""
        head = f"{row['time']}  [{row['source']}]"
        if project:
            head += f" {project} ·"
        head += f" {title}  ({row['session_id']})"
        lines.append(head)

        text = (row.get("text") or "").strip()
        if full:
            lines.extend(f"  {line}" for line in text.splitlines())
        else:
            flat = _flatten(text)
            if len(flat) > width:
                flat = flat[:width] + "…"
            lines.append(f"  {flat}")

        assistant = (row.get("assistant") or "").strip()
        if assistant:
            flat = _flatten(assistant)
            if not full and len(flat) > width:
                flat = flat[:width] + "…"
            lines.append(f"  ↳ {flat}")
        lines.append("")
    return "\n".join(lines).rstrip()