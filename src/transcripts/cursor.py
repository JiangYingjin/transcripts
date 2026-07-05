"""Cursor agent-transcripts: 遍历 ~/.cursor/projects/*/agent-transcripts/ 下的文件，支持 rg 搜索。"""

import json
import os
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

PROJECTS_BASE = os.path.expanduser("~/.cursor/projects")
AGENT_TRANSCRIPTS = "agent-transcripts"
CHINA_TZ = ZoneInfo("Asia/Shanghai")
TIME_FMT = "%Y-%m-%d %H:%M:%S"


def iter_transcript_files():
    for project_name in os.listdir(PROJECTS_BASE):
        transcript_dir = os.path.join(PROJECTS_BASE, project_name, AGENT_TRANSCRIPTS)
        if not os.path.isdir(transcript_dir):
            continue
        transcript_dir = os.path.abspath(transcript_dir)
        for root, _dirs, names in os.walk(transcript_dir):
            for name in names:
                full = os.path.join(root, name)
                if not os.path.isfile(full):
                    continue
                try:
                    rel = os.path.relpath(full, transcript_dir)
                except ValueError:
                    continue
                if rel.startswith("..") or os.path.isabs(rel):
                    continue
                yield (project_name, rel, full)


def rg_matching_filekeys(pattern: str) -> set[tuple[str, str]] | None:
    if not pattern or not os.path.isdir(PROJECTS_BASE):
        return None
    try:
        r = subprocess.run(
            [
                "rg", "-l", "-i", "-F",
                "-g", "**/agent-transcripts/**",
                "--", pattern, PROJECTS_BASE,
            ],
            capture_output=True, text=True, timeout=60,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return set()
    out = set()
    prefix = os.path.abspath(PROJECTS_BASE) + os.sep
    for line in (r.stdout or "").strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        full = os.path.abspath(line)
        if not full.startswith(prefix):
            continue
        rest = full[len(prefix):].lstrip(os.sep)
        parts = rest.split(os.sep)
        if len(parts) < 2 or parts[0] == ".." or parts[1] != AGENT_TRANSCRIPTS:
            continue
        rel_path = os.sep.join(parts[2:])
        if ".." in rel_path:
            continue
        out.add((parts[0], rel_path))
    return out


def list_files(search_q: str | None = None) -> list[dict]:
    allowed = None
    if search_q and search_q.strip():
        allowed = rg_matching_filekeys(search_q.strip())
        if allowed is not None and not allowed:
            return []
    out = []
    for project_name, rel_path, full_path in iter_transcript_files():
        key = f"{project_name}/{rel_path.replace(os.sep, '/')}"
        if allowed is not None and (project_name, rel_path) not in allowed:
            continue
        try:
            mtime = os.path.getmtime(full_path)
            size = os.path.getsize(full_path)
        except OSError:
            mtime = 0
            size = 0
        out.append({
            "name": key,
            "project": project_name,
            "rel_path": rel_path,
            "path": full_path,
            "mtime_ts": mtime,
            "mtime_display": datetime.fromtimestamp(mtime, tz=CHINA_TZ).strftime(TIME_FMT),
            "size": size,
        })
    out.sort(key=lambda x: x["mtime_ts"], reverse=True)
    return out


def resolve_filekey(filekey: str) -> tuple[str | None, str | None]:
    if not filekey or ".." in filekey or filekey.startswith("/"):
        return None, None
    parts = filekey.replace("\\", "/").strip("/").split("/")
    if not parts:
        return None, None
    project_name = parts[0]
    if not project_name or project_name in (".", ".."):
        return None, None
    rel_parts = parts[1:]
    if any(p in ("", ".", "..") for p in rel_parts):
        return None, None
    rel_path = os.path.join(*rel_parts) if rel_parts else ""
    transcript_dir = os.path.abspath(os.path.join(PROJECTS_BASE, project_name, AGENT_TRANSCRIPTS))
    full_path = os.path.abspath(os.path.join(transcript_dir, rel_path))
    if not full_path.startswith(transcript_dir + os.sep) and full_path != transcript_dir:
        return None, None
    if not os.path.isfile(full_path):
        return None, None
    return full_path, os.path.basename(full_path)


def jsonl_to_plain_text(raw: str) -> str:
    lines = [s.strip() for s in raw.strip().split("\n") if s.strip()]
    parts = []
    prev_role = None
    for line in lines:
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        role = (obj.get("role") or "").strip().lower()
        text = ""
        msg = obj.get("message") or {}
        for block in msg.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                text += block.get("text") or ""
        text = (text or "").strip()
        if not role:
            continue
        if prev_role is None:
            label = "## User\n\n" if role == "user" else "## Assistant\n\n"
            parts.append(label + text)
        elif prev_role != role:
            label = "## User\n\n" if role == "user" else "## Assistant\n\n"
            parts.append("\n\n" + label + text)
        else:
            parts.append("\n\n" + text)
        prev_role = role
    return "".join(parts)


def read_file(filekey: str, download: bool = False) -> tuple[str | bytes | None, str | None]:
    full_path, basename = resolve_filekey(filekey)
    if not full_path:
        return None, None
    with open(full_path, "rb") as f:
        body = f.read()
    if download:
        return body, basename
    try:
        body_str = body.decode("utf-8")
    except UnicodeDecodeError:
        body_str = body.decode("utf-8", errors="replace")
    if (basename.endswith(".jsonl") or basename.endswith(".json")) and not download:
        body_str = jsonl_to_plain_text(body_str)
    return body_str, basename
