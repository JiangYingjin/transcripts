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

### 宽容调用（别名 / 前缀 / ID 直呼）

子命令与来源都支持别名、大小写不敏感和唯一前缀；会话 ID 可跳过 `view` 直接给：

| 写法 | 等价于 |
|---|---|
| `transcripts zcode show <id>` / `cat` / `read` / `get` | `transcripts zcode view <id>` |
| `transcripts zcode ls` / `l` | `transcripts zcode list` |
| `transcripts zcode find 词` / `grep` | `transcripts zcode search 词` |
| `transcripts zcode dump <id>` / `export` | `transcripts zcode save <id>` |
| `transcripts zc ...` | `transcripts zcode ...` |
| `transcripts kc ...` / `kilocode ...` | `transcripts kilo ...` |
| `transcripts cx ...` | `transcripts codex ...` |
| `transcripts find 词` | `transcripts search 词` |
| `transcripts zcode <sess_id>` | `transcripts zcode view <sess_id>` |
| `transcripts <sess_id>` / `<ses_id>` / `<uuid>` | 按 ID 形态自动选来源并 `view` |
| `transcripts zcode` / `transcripts zc -n 5` | `transcripts zcode list [-n 5]` |

- 唯一前缀可用：`ind` → `index`、`vi` → `view`；有歧义（如 `s` 同时匹配 `search`/`save`）会报错并列出候选。
- 拼错时给出建议（`viwe` → 你是不是想用 `view`）；未知子命令不会执行任何动作。
- 只有**唯一前缀**会自动解析；有歧义时不猜，避免把 `save` 之类的写操作误执行成别的动作。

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
`docs/COMMANDS.md` 的「检索语义」一节。

### 测试

```bash
cd transcripts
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

查看或下载单个会话的完整对话。默认截断：工具输入不截断、输出/错误 300 字、推理 200 字（历史行为）。

```bash
transcripts kilo view <session_id> [-d] [-o PATH] [--last [N]] [--turn N] [--turns A-B]
                       [--tools MODE] [--reasoning MODE] [--brief] [--max-chars N]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | 来自 `list` 输出的 `(id)` |
| `-d`, `--download` | flag | — | 下载为 `.txt` 文件 |
| `-o`, `--output` | str | `{session_id}.txt` | 下载保存路径 |
| `--last [N]` | int | — | 只保留最近 N 轮（不带值 = 1） |
| `--turn N` | int | — | 只保留第 N 轮（1-based） |
| `--turns A-B` | str | — | 轮次区间，如 `2-4` 或 `3` |
| `--tools` | `off`/`errors`/`summary`/`short`/`full` | `short` | 工具块投影（errors 只看失败调用） |
| `--reasoning` | `off`/`short`/`full` | `short` | 推理投影 |
| `--brief` | flag | — | 速读预设 = `--tools summary --reasoning off` |
| `--max-chars N` | int | — | 正文总预算，超出按「工具输出→推理→工具输入→旧轮次」降级 |

投影语义与 `zcode view` 一致；带投影参数时头部多一行 `投影：…` 统计。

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

## `kilo dialog`

查看 Kilo/OpenCode 会话的全部对话正文，参数与默认值同 `zcode dialog`（工具/推理 off）。

```bash
transcripts kilo dialog <session_id> [--tools MODE] [--reasoning MODE] [--max-chars N]
```

## `kilo tail`

查看最后 N 轮对话正文，参数与默认值同 `zcode tail`（默认 3 轮、工具/推理 off）。

```bash
transcripts kilo tail <session_id> [-n N] [--tools MODE] [--reasoning MODE] [--max-chars N]
```

## `kilo info`

会话概览，参数与输出结构同 `zcode info`（规模 + 轮次目录 + 最后回复）。

```bash
transcripts kilo info <session_id> [-n N]
```

## `kilo save`

保存会话到 `~/.local/share/transcripts/exports/` 目录。

```bash
transcripts kilo save <session_id>
```

输出：`~/.local/share/transcripts/exports/{session_id}.txt` 的完整路径。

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

**默认走正文索引**（`~/.local/share/transcripts/codex_index.sqlite`）：首次自动构建约 20s，之后约 0.1s；未变化文件按 `mtime_ns + size` 跳过，不再解压。

```bash
transcripts codex list [-s PATTERN]
```

## `codex index`

维护 Codex 正文索引。只缓存 user/assistant message 正文（Codex rollout 的绝大部分是 reasoning/tool 输出，不入库），并记录每个文件的 `mtime_ns + size` 做增量。

```bash
transcripts codex index [--rebuild] [--json]
```

- 首次全量：本机 1105 个 rollout 约 21s，正文约 7.4MB，索引库约 42MB。
- 增量：未变化文件直接跳过，约 0.03s。
- 删除/归档 rollout 后，下次同步自动清理对应行。
- 索引不可写时自动回退旧的全量扫描（慢但结果一致）。

## `codex view`

```bash
transcripts codex view <session_id> [-d] [-o PATH]
```

## `codex save`

```bash
transcripts codex save <session_id>
```

保存到 `~/.local/share/transcripts/exports/`。

## `codex search`

```bash
transcripts codex search <pattern...>
```

**空格 = AND**，每个词独立匹配；**无空格 = 连续子串**（与 ZCode/Kilo 一致）。走正文索引，不再逐文件解压；首次查询会自动建索引（约 20s），之后约 0.1s。

> 索引只收录 user/assistant 的真实对话文本，不再把 `developer` 系统消息、`event_msg` 副本计入正文——旧版全 JSONL 搜索会因系统提示普遍含某些词（如 MCP）而命中几乎所有会话。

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

查看/下载会话。默认跳过 `synthetic` 系统注入文本、`system_reminder`/`model-only` 消息；工具输入 1000 字、输出 2000 字、错误 1000 字、推理 500 字。`--full` 关闭截断，`--include-synthetic` 仅调试用。

```bash
transcripts zcode view <session_id> [-d] [-o PATH] [--full] [--include-synthetic]
                       [--last [N]] [--turn N] [--turns A-B]
                       [--tools MODE] [--reasoning MODE] [--brief] [--max-chars N]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | ZCode 会话 ID |
| `-d`, `--download` | flag | — | 下载为 Markdown |
| `-o`, `--output` | str | 自动命名 | 下载保存路径 |
| `--full` | flag | — | = `--tools full --reasoning full` |
| `--include-synthetic` | flag | — | 显示系统注入文本（调试用） |
| `--last [N]` | int | — | 只保留最近 N 轮（不带值 = 1） |
| `--turn N` | int | — | 只保留第 N 轮（1-based） |
| `--turns A-B` | str | — | 轮次区间，如 `2-4` 或 `3` |
| `--tools` | `off`/`errors`/`summary`/`short`/`full` | `short` | 工具块：省略 / 只看失败 / 一行摘要 / 默认截断 / 全文 |
| `--reasoning` | `off`/`short`/`full` | `short` | 推理：省略 / 500 字 / 全文 |
| `--brief` | flag | — | 速读预设 = `--tools summary --reasoning off` |
| `--max-chars N` | int | — | 正文总预算，超出按「工具输出→推理→工具输入→旧轮次」降级 |

### 轮次与投影

- **一轮** = 一条真实 user prompt 起，到下一条真实 user prompt 之前（含中间的 assistant 消息、工具往返）。`compact_summary` 不占轮次。
- 带任一投影参数时，头部多一行统计：
  `投影：最近 1/5 轮 ｜ 工具=summary ｜ 推理=off ｜ 正文 545.9 KB → 25.6 KB（-95.3%）`
- `--tools summary` 输出 `[工具: Bash] 命令 → 24 行 / 1200 字符`；有错误时优先显示 `→ 错误: …`。
- `--max-chars` 降级顺序固定：工具输出 400 → 推理 300 → 工具输出 120 → 省略推理 → 工具块降为摘要 → 工具输入 200 → 从最早轮次整轮丢弃。走完仍超预算时头部标注「已到最小投影仍超预算」。
- 不带投影参数时输出与旧版逐字节一致。

## `zcode dialog`

查看会话**全部轮次的对话正文**：工具与推理默认都省略。价值密度最高的入口，日常读会话的推荐默认。

```bash
transcripts zcode dialog <session_id> [--tools MODE] [--reasoning MODE] [--max-chars N]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | ZCode 会话 ID |
| `--tools` | `off`/`errors`/`summary`/`short`/`full` | `off` | 需要执行轨迹时用 `summary`；排错用 `errors` |
| `--reasoning` | `off`/`short`/`full` | `off` | 需要推理过程时打开 |
| `--max-chars N` | int | — | 正文总预算 |

默认给全部轮次的依据：最近 40 个会话实测，全量正文（工具/推理 off）P50 6.1 KB、P90 28.0 KB、最大 45.3 KB，超 20 KB 仅占 12%；单轮正文 P50 1.9 KB。砍掉工具与推理后，整段对话本身很小，无需按轮数截取。`dialog` 支持别名 `dlg` / `chat`。

## `zcode tail`

查看会话**最后 N 轮**的对话正文，默认 3 轮；工具与推理默认都省略。用于只看末尾状态。

```bash
transcripts zcode tail <session_id> [-n N] [--tools MODE] [--reasoning MODE] [--max-chars N]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | ZCode 会话 ID |
| `-n`, `--last` | int | `3` | 保留最后 N 轮 |
| `--tools` | `off`/`errors`/`summary`/`short`/`full` | `off` | 需要执行轨迹时用 `summary`；排错用 `errors` |
| `--reasoning` | `off`/`short`/`full` | `off` | 需要推理过程时打开 |
| `--max-chars N` | int | — | 正文总预算 |

输出在投影统计行后额外给一行 **`首轮请求：…`**（第一条真实 user prompt 的前 120 字）：实测长会话的最后 2 轮经常是「还是不行」「继续」这类碎片反馈，只看末尾无法判断任务全貌。若首轮本身就在选中的 N 轮内（短会话），该行自动省略。

若未显示全部轮次，末尾再给一行范围提示：`提示：仅显示最后 3/12 轮。更多轮次用 -n N；全部对话正文用 dialog <id>。` `tail` 支持别名 `t`，也支持 `transcripts zc t <id>`。

## `zcode info`

会话概览：规模统计 + 每轮 user prompt 首行 + 最后一条回复的末尾 300 字。用于「拿到一个会话 ID，先判断要不要读、读哪段」。

```bash
transcripts zcode info <session_id> [-n N]
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `session_id` | str | **必填** | ZCode 会话 ID |
| `-n`, `--max-turns` | int | `20` | 最多列出的轮次数 |

输出示例（1.6 KB 即可看清 11 轮会话的全貌）：

```
# 导出360浏览器历史记录
项目：.agents ｜ 类型：interactive ｜ 来源：zcode
创建：2026-12-10 16:33:07 ｜ 更新：2026-12-10 18:53:04
规模：11 轮 ｜ 消息 306 条 ｜ 正文 15.2 KB ｜ 工具 294 次（失败 7）

## 轮次
1. 你能看到和导出我的 360 浏览器的这个历史记录吗？
2. 导出一次的话，资源占用多少？
...
11. 不行，不行，这个还是发生了焦点切换。

## 最后回复
数据完全一致（3 条差异是滑出一年的旧记录）。更新文档并提交。
```

## `zcode save`

保存完整会话（不含 synthetic）到 `~/.local/share/transcripts/exports/`，文件名 `zcode_<标题>_<YYYYMMDD>.md`。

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

## `prompts`（跨来源最近用户 prompts）

快速拉出最近一段时间内**用户真实发出的 prompts**，跨 ZCode / Kilo / Codex 合并后按时间倒序。适合「我最近问了什么 / 最近的关注点 / 给 LLM 提炼高频意图」这类回顾。

```bash
transcripts prompts [--source zcode,kilo,codex] [-n 50] [--days 7] [--since 7d]
                    [--min-len N] [-a] [--here] [--with-assistant] [--full] [--json]
```

各源也支持等价子命令（`--source` 固定）：

```bash
transcripts zcode prompts -n 20
transcripts kilo prompts --days 3
transcripts codex prompts -n 20
```

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `--source` | str | `zcode,kilo,codex` | 来源，逗号分隔；支持 `zc`/`kc`/`cx` 别名 |
| `-n`, `--limit` | int | `50` | 合并后最多返回条数 |
| `--days` | int | `7` | 最近 N 天；`0` 表示不限 |
| `--since` | str | — | `7d` 或 `YYYY-MM-DD`，优先于 `--days` |
| `--min-len` | int | `0` | 过滤过短消息（如「继续」） |
| `-a`, `--all` | flag | — | 包含子代理/侧聊/子会话 |
| `--here` | flag | — | ZCode 仅当前工作区 |
| `--with-assistant` | flag | — | 附同 turn 最后一条 assistant 回复的头尾摘要 |
| `--full` | flag | — | 不截断 prompt 文本 |
| `--json` | flag | — | 输出 JSON（便于交给 LLM 分析） |

**过滤规则**：

- ZCode：只取 `semantics.kind = 'user_prompt'`，排除 `system_reminder`、`todo_reminder`、`compact_summary`、model-only 消息、synthetic text part；默认排除 `subagent_child`/`selection_side_chat`/`workflow_child`（`-a` 放开）。
- Kilo：`message.role = 'user'` + 非 synthetic/ignored text part；默认排除 `parent_id` 非空的子会话与标题含 `subagent` 的会话（`-a` 放开）。
- Codex：`response_item.payload.type = 'message'` + `role = 'user'`；排除 AGENTS.md、`<environment_context>` 等系统注入文本（与 `search`/`view` 同一套规则）。

**输出**：

```
2026-12-04 09:59:42  [zcode] .agents · 长时运行机制与跨会话能力  (sess_xxx)
  关于长时运行机制，还有这个跨绘画能力，我想新增一个功能：在这个 transcripts 里面……
```

加 `--with-assistant` 时，每条 prompt 下方多一行 `↳` 摘要（assistant 回复头 100 + 尾 100 字符）：

```
  ↳ 已完成：新增顶层 transcripts prompts……
```

**性能**（本机实测）：ZCode/Kilo 直接走 SQLite，默认 7 天窗口合计约 0.3s；Codex 走正文索引，首次构建约 21s，之后 `<0.1s`（`--days 0` 也不再解压）。

**JSON 字段**：`time`、`time_ts`、`source`、`session_id`、`session_title`、`project`、`text`、`assistant`。
