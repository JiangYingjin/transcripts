# COMMANDS.md

> 子命令完整参考。

## 检索语义（所有 `search` / `list -s` 子命令）

**空格 = AND；无空格 = 连续子串；只按空白分词。**

| 写法 | 语义 | 说明 |
|---|---|---|
| `音频 设备` | 两个词独立匹配 | 可跨消息、跨 part；一段提“音频”、另一段提“设备”也算命中 |
| `音频设备` | 连续子串 | 原文必须紧挨着写 |
| `音频　设备` | 同普通空格 | 全角空格 U+3000 会归一化 |
| `音频，设备` / `音频、设备` | 一个词 | 逗号/顿号/斜杠不分词，基本搜不到 |
| `Audio Device` | ASCII 大小写不敏感 | ZCode 额外做 NFKC；Kilo/Codex 为 SQL LIKE/Python fold |
| `上游 TTFT` | `上游` 与 `TTFT` 的 AND | 两词可分布在不同 part |
| `上游TTFT` | 连续字符串 | 原文有空格就返回 0 |

### 入参形式

`search` 的查询串既可以用引号包成一个参数，也可以把多个词直接跟在命令后面：

```bash
transcripts search "国际 职位 5000"     # 引号写法
transcripts search 国际 职位 5000       # 裸多词写法，等价
transcripts search 国际 职位 -n 30      # 选项可写在词后（也可写在词前）
```

位置参数会在解析后用空格合并成一个查询串，因此两种写法语义完全一致，按上面的规则分词。
`cursor search` 例外：其参数直接交给 `rg`，多个词会合并为同一个 pattern（含空格）。

### 各来源覆盖范围

| 维度 | ZCode | Kilo/OpenCode | Codex |
|---|---|---|---|
| 正文检索 | ✅ part 级索引（非 synthetic） | ✅ CJK/混合词；⚠️ 纯 Latin 仅 metadata | ✅ 全 JSONL |
| CJK 2 字词 | bigram 精确 | `recall_bigram` 精确 | 子串 |
| CJK 3+ / 混合词 | bigram 候选 + `text_fold LIKE` | bigram 候选 + `json_extract(text) LIKE` | 子串 |
| 词可跨 part | ✅ session 级 AND | ✅ session 级 AND | ✅（同一 haystack） |
| 标题 | 全词命中才 union | 全词命中才 union | 标题并入 haystack |
| 当前会话 | 默认排除 `$ZCODE_SESSION_ID` | — | — |
| 排序 | 整句 > 标题 > 权重 > 时间 | 时间倒序 | 时间倒序 |
| 片段 | 最多 2 条 | — | — |

### 实测（2026-11-19）

| 查询 | ZCode | Kilo | Codex |
|---|---:|---:|---:|
| `音频 设备` | 19 | 10 | 13 |
| `音频设备` | 5 | 3 | 0 |
| `上游 TTFT` | 25 | 82 | 9 |
| `上游TTFT` | 0 | 0 | 0 |

数量差异来自语料范围，不是语义差异。详细机制、修复前后对比与反例见
`~/.cursor/docs/tools/transcripts-search-semantics.md`。

### 测试

```bash
cd ~/proj/transcripts
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

覆盖：ZCode synthetic/fork/title/跨 part/连续串/1 字/混合词/3 字假阳/增量/重建；
Kilo 跨 part + 标题部分命中；Codex 空格 AND / 无空格连续。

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
transcripts cursor search <pattern...>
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

按内容搜索会话（标题、slug、消息内容）。**空格 = AND**，每个词可跨 part 命中；**无空格 = 连续子串**。CJK 走 `recall_bigram`，3+ 字/混合词对正文做 SQL LIKE 精确校验；纯 Latin 查询目前只覆盖标题/slug/message 元数据。

```bash
transcripts kilo search <pattern...> [-a]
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
transcripts codex search <pattern...>
```

**空格 = AND**，每个词独立匹配；**无空格 = 连续子串**（与 ZCode/Kilo 一致）。

## `zcode list`

列出 ZCode 会话，按更新时间倒序。默认只显示 `interactive` + `fork`；`-a` 包含子代理/侧聊等辅助会话。

```bash
transcripts zcode list [-s PATTERN] [-a] [-n N] [--type interactive,fork,...] [--here] [--since 7d] [--json]
```

输出：

```
2026-11-19 00:10:25   84条  [zcode]  sleep guard 运行时间段查询  (sess_xxx)
2026-11-18 23:01:58   56条  [zcode]  活在当下骗局视频转录锐评  (sess_yyy)
```

## `zcode search`

按标题/正文搜索。**空格 = AND**：每个词独立匹配，可分布在不同消息/part 中；**不加空格 = 连续子串**（例如 `上游 TTFT` 与 `上游TTFT` 是两种不同查询）。只按空白分词，**逗号/顿号不会分词**（`上游，TTFT` 会被当成一个词），多词请用空格。CJK 走 part 级 bigram 倒排，英文走正文缓存；默认排除当前会话（`$ZCODE_SESSION_ID`）和 fork 继承前缀。

```bash
transcripts zcode search "音频 设备" [-n 20] [-a] [--here] [--since 7d] [--include-current] [--json]
transcripts zcode search 音频 设备 [-n 20]   # 裸多词等价写法
```

输出每个会话一行，并在下方给出最多 2 条命中片段：

```
2026-11-16 01:26:51  154条  [zcode]  隐藏 HDMI 转 USB 采集卡的音频设备  (sess_xxx)
    …它也给我无谓地增加了这个音频的输入输出设备。我想把音频的输入输出设备给隐藏掉。…
```

## `zcode view`

查看/下载会话。默认跳过 `synthetic` 系统注入文本、`system_reminder`/`model-only` 消息；工具输出 2000 字、推理 500 字。`--full` 关闭截断，`--include-synthetic` 仅调试用。

```bash
transcripts zcode view <session_id> [-d] [-o PATH] [--full] [--include-synthetic]
```

## `zcode save`

保存完整会话（不含 synthetic）到 `/var/lib/kilo/exports/`，文件名 `zcode_<标题>_<YYYYMMDD>.md`。

```bash
transcripts zcode save <session_id> [-o OUTPUT_DIR]
```

## `zcode index`

维护 ZCode 正文检索索引（写在 ZCode DB 的 `transcripts_recall_*` 派生表）。首次全量约 3–5s，之后增量约 30ms。

```bash
transcripts zcode index [--rebuild] [--json]
```

## `search`（跨来源）

一次搜索 ZCode / Kilo / Codex，按来源分组输出。语义统一为**空格 AND、无空格连续子串**；不同来源的命中数差异来自各自语料范围，不是语义差异。

```bash
transcripts search "上游 TTFT" [-n 10] [--source zcode,kilo,codex] [-a] [--here] [--since 7d]
transcripts search 上游 TTFT [-n 10]   # 裸多词等价写法
```

- ZCode：走索引，默认排除当前会话；`-a` 包含辅助会话。
- Kilo：CJK 走 `recall_bigram` 候选 + 精确校验；`-a` 包含 server DB。
- Codex：遍历 JSONL。
