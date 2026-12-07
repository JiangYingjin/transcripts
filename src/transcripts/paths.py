"""默认路径：避免把个人主机路径写死，便于开源后他人直接运行。"""

from __future__ import annotations

import os


def export_dir() -> str:
    """会话导出目录；``TRANSCRIPTS_EXPORT_DIR`` 可覆盖。"""
    return os.path.expanduser(
        os.environ.get("TRANSCRIPTS_EXPORT_DIR")
        or "~/.local/share/transcripts/exports"
    )
