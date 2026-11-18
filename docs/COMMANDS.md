# COMMANDS.md

> 子命令完整参考。

## `cursor list`

列出 Cursor agent-transcripts 文件，按 mtime 倒序。

```bash
transcripts cursor list [-s PATTERN]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `-s`, `--search` | str | — | 按文件内容搜索（rg `-F` 固定字符串匹配） |

输出格式：

```
2026-07-05 14:13:50       343B  www-django/b42b9d4f-/b42b9d4f-.jsonl
2026-05-13 14:38:08       278B  root-cursor/79e16cb5-/79e16cb5-.jsonl
```

列：`mtime_display`  `size`  `name`（`project/rel_path`）。

## `cursor view`

查看或下载单文件。JSONL 文件自动格式化为 `## User / ## Assistant` 纯文本。

```bash
transcripts cursor view <filekey> [-d] [-o PATH]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `filekey` | str | **必填** | `project_name/rel_path`（来自 `list` 输出的 `name` 列） |
| `-d`, `--download` | flag | — | 下载原始文件（bytes），JSONL 不自动格式化 |
| `-o`, `--output` | str | `filekey` 的 basename | 下载文件的保存路径 |

输出模式：
- 无 `-d`：格式化文本 → stdout
- 有 `-d`：二进制文件 → 磁盘

示例：

```bash
# 查看
transcripts cursor view www-django/session123/session123.jsonl
# 下载原始文件
transcripts cursor view www-django/session123/session123.jsonl -d -o output.jsonl
```

## `cursor search`

按文件内容搜索（rg），输出匹配的文件标识。

```bash
transcripts cursor search <pattern>
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `pattern` | str | **必填** | rg `-F` 固定字符串匹配 |

输出格式：每行一个 `project/rel_path`，按 project 排序。

## `kilo list`

列出 KiloCode 会话，按更新时间倒序。

```bash
transcripts kilo list [-s PATTERN] [-a] [--fav]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `-s`, `--search` | str | — | 按标题/内容搜索（SQL LIKE `%keyword%`） |
| `-a`, `--all` | flag | — | 包含 server DB（默认仅本机 kilo + opencode） |
| `--fav` | flag | — | 仅显示收藏的会话 |

输出格式：

```
  2026-07-05 14:13:50   67条  [kilo]  Django Transcripts CLI  (ses_xxx)
★ 2026-06-19 14:17:01  597条  [kilo]  Claude Code 调研  (ses_yyy)
```

列：`fav_marker`  `time_updated`  `msg_count`  `db_label`  `title`  `(id)`。

`★` 表示已收藏。

## `kilo view`

查看或下载单个会话的完整对话。

```bash
transcripts kilo view <session_id> [-d] [-o PATH]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | 来自 `list` 输出的 `(id)` |
| `-d`, `--download` | flag | — | 下载为 `.txt` 文件 |
| `-o`, `--output` | str | `{session_id}.txt` | 下载保存路径 |

输出格式（示例）：

```
# Django Transcripts CLI
项目：.cursor ｜ 来源：kilo ｜ 创建时间：2026-07-05 14:00:15

## User

用户消息文本...

## Assistant

[推理] 中间推理过程...

[工具调用: grep] 输入: {"pattern": "..."}
输出: 匹配结果...

[编辑差异]
--- a/foo.py
+++ b/foo.py
...

普通文本内容...
```

## `kilo save`

保存会话到 `/var/lib/kilo/exports/` 目录。

```bash
transcripts kilo save <session_id>
```

输出：`/var/lib/kilo/exports/{session_id}.txt` 的完整路径。

## `kilo favorite`

收藏或取消收藏会话（切换式）。

```bash
transcripts kilo favorite <session_id> [-t TITLE]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | |
| `-t`, `--title` | str | `session_id` | 收藏标题 |

输出：`已收藏` / `已取消收藏`。

## `kilo favorites`

列出所有收藏的会话。

```bash
transcripts kilo favorites
```

输出格式：

```
ses_xxx  Claude Code 调研
ses_yyy  WSL 备份排查
```

## `kilo search`

按内容搜索会话（标题、slug、消息内容）。

```bash
transcripts kilo search <pattern> [-a]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `pattern` | str | **必填** | SQL LIKE `%keyword%` |
| `-a`, `--all` | flag | — | 包含 server DB |

输出格式：

```
2026-07-05 14:13:50  [kilo]  Django Transcripts CLI  (ses_xxx)
2026-07-04 12:00:00  [kilo]  Another Session  (ses_yyy)
```

## `codex list`

列出本机 Codex 会话，读取 `~/.codex/session_index.jsonl` 与 `~/.codex/sessions/`、`~/.codex/archived_sessions/`。

```bash
transcripts codex list [-s PATTERN]
```

## `codex view`

```bash
transcripts codex view <session_id> [-d] [-o PATH]
```

## `codex save`

```bash
transcripts codex save <session_id>
```

保存到 `/var/lib/kilo/exports/`。

## `codex search`

```bash
transcripts codex search <pattern>
```
