# STRUCTURE.md

> 代码地图 — 修改前读此文件。

## 📂 文件映射

| 文件 | 行数 | 职责 | 如果你要... |
|------|------|------|------------|
| `cli.py` | 466 | 入口 + argparse 子命令 + 分派 | 加子命令、改参数、调输出格式 |
| `cursor.py` | 165 | Cursor agent-transcripts 文件系统操作 | 改文件遍历方式、调 rg 搜索、改格式化输出 |
| `kilocode.py` | 446 | KiloCode SQLite 查询 + MySQL 收藏 | 改 SQL 查询、调格式化规则、改收藏逻辑 |
| `codex.py` | 278 | Codex JSONL / JSONL.ZST 会话查询与格式化 | 改 Codex 会话路径、搜索、解压方式或导出格式 |
| `textutil.py` | — | fold / CJK bigram / 查询分词 / LIKE 转义 | 改检索文本规范化 |
| `zcode.py` | 469 | ZCode SQLite 会话查询、格式化、导出、检索入口 | 改 ZCode 会话字段/过滤/输出 |
| `zcode_index.py` | 578 | ZCode part 级索引（建表、增量同步、检索、片段） | 改索引 schema/语料规则/同步策略 |
| `tests/test_zcode_index.py` | — | ZCode 索引单元测试（stdlib unittest） | 改测试 fixture / 增加回归用例 |
| `tests/test_search_space_semantics.py` | — | Kilo/Codex 空格 AND / 无空格连续语义测试 | 改跨来源语义回归 |
| `tests/test_codex_zst.py` | — | Codex `.jsonl.zst` 解压 / session id / list-search-view 回归 | 改压缩 rollout 兼容性 |
| `pyproject.toml` | 12 | 包元数据 + 入口点 | 改版本、加依赖、改命令名 |

## 🧠 关键函数指引

### `cursor.py`

| 函数 | 行 | 签名 | 说明 | 调用链 |
|------|----|------|------|--------|
| `iter_transcript_files` | 15 | `() -> Generator[tuple[str, str, str]]` | 遍历 `~/.cursor/projects/*/agent-transcripts/`，产出 `(project, rel, full_path)` | 被 `list_files` 调用 |
| `rg_matching_filekeys` | 35 | `(pattern: str) -> set[tuple[str, str]] \| None` | 用 ripgrep 按内容搜索，返回 `(project, rel_path)` 集合 | 被 `list_files` 调用；rg 不可用时返回 `set()` |
| `list_files` | 69 | `(search_q: str \| None = None) -> list[dict]` | 聚合列表，mtime 降序 | 被 `cmd_cursor_list`、`cmd_cursor_search` 调用 |
| `resolve_filekey` | 99 | `(filekey: str) -> tuple[str \| None, str \| None]` | 路径穿越防护解析，返回 `(full_path, basename)` | 被 `read_file` 调用 |
| `jsonl_to_plain_text` | 121 | `(raw: str) -> str` | JSONL → `## User / ## Assistant` 纯文本 | 被 `read_file` 调用 |
| `read_file` | 151 | `(filekey: str, download: bool = False) -> tuple` | 读取文件，JSONL 自动格式化 | 被 `cmd_cursor_view` 调用 |

#### 调用链

```
cmd_cursor_list → list_files → iter_transcript_files
                             → rg_matching_filekeys
cmd_cursor_view → read_file → resolve_filekey
                             → jsonl_to_plain_text
cmd_cursor_search → rg_matching_filekeys
```

### `kilocode.py`

| 函数 | 行 | 签名 | 说明 | 调用链 |
|------|----|------|------|--------|
| `_each_db` | 22 | `() -> Generator[tuple[str, Connection]]` | 遍历可用 KiloCode DB，产出 `(label, db_conn)` | 被 `list_sessions`、`format_session` 等调用 |
| `_load_projects_for_db` | 31 | `(db) -> dict[str, tuple[str, str]]` | 加载 project_id → `(name, worktree)` 映射 | 被 `_ensure_projects` 调用 |
| `_ensure_projects` | 43 | `() -> None` | 惰性加载所有 DB 的项目映射 | 被 `_project_name` 调用 |
| `_session_title` | 56 | `(session_row) -> str` | 取标题，降级为 slug/id | 被 `list_sessions`、`format_session` 调用 |
| `_project_name` | 63 | `(project_id: str, db_label: str) -> str` | 查项目名 | 被 `list_sessions`、`format_session` 调用 |
| `_message_count` | 70 | `(db, session_id: str) -> int` | 统计消息数 | 被 `list_sessions` 调用 |
| `list_sessions` | 80 | `(search_q=None, show_all=False, fav_only=False) -> list[dict]` | 聚合多 DB 会话列表 | 被 `cmd_kilo_list`、`cmd_kilo_search` 调用 |
| `format_session` | 126 | `(session_id: str) -> str` | 格式化完整会话为可读文本 | 被 `cmd_kilo_view`、`save_session` 调用 |
| `save_session` | 205 | `(session_id: str, output_dir="/var/lib/kilo/exports") -> str` | 保存到磁盘 | 被 `cmd_kilo_save` 调用 |
| `_init_mysql` | 220 | `() -> None` | 初始化 MySQL 连接（惰性） | 被 `get_favorited_ids`、`toggle_favorite`、`list_favorites` 调用 |
| `get_favorited_ids` | 253 | `() -> set[str]` | 查收藏列表 | 被 `list_sessions`（fav_only）、`cmd_kilo_list` 调用 |
| `toggle_favorite` | 264 | `(session_id: str, title: str = "") -> bool` | 收藏/取消收藏 | 被 `cmd_kilo_favorite` 调用 |
| `list_favorites` | 279 | `() -> list[dict]` | 列出收藏 | 被 `cmd_kilo_favorites` 调用 |

#### 调用链

```
cmd_kilo_list → list_sessions → _each_db → _ensure_projects → _load_projects_for_db
                               → _session_title / _project_name / _message_count
                               → get_favorited_ids → _init_mysql
cmd_kilo_view → format_session → _each_db → _session_title / _project_name
cmd_kilo_save → save_session → format_session
cmd_kilo_favorite → toggle_favorite → _init_mysql
cmd_kilo_favorites → list_favorites → _init_mysql
cmd_kilo_search → list_sessions
```

### `cli.py`

| 函数 | 行 | 说明 |
|------|----|------|
| `build_parser` | 106 | 构建 argparse 解析器 + 所有子命令 |
| `main` | 167 | 入口：`parse_args` → `args.func(args)` |
| 7 个 `cmd_*` 函数 | 10–103 | 子命令回调 |

## 🗄️ 存储路径

| 路径 | 用途 | 硬编码位置 |
|------|------|------------|
| `~/.cursor/projects/*/agent-transcripts/**` | Cursor 会话文件 | `cursor.py:9` |
| `~/.local/share/kilo/kilo.db` | 本机 KiloCode DB | `kilocode.py:13` |
| `~/.local/share/opencode/opencode.db` | 本机 OpenCode DB | `kilocode.py:14` |
| `~/.local/share/kilo-server/kilo/kilo.db` | server KiloCode DB | `kilocode.py:15` |
| `~/.local/share/kilo-server/opencode/opencode.db` | server OpenCode DB | `kilocode.py:16` |
| `~/.codex/session_index.jsonl` | Codex 会话索引 | `codex.py` |
| `~/.codex/sessions/`、`~/.codex/archived_sessions/` | Codex JSONL 会话 | `codex.py` |
| `~/.zcode/cli/db/db.sqlite` | ZCode 会话正文 + 索引派生表 | `zcode.py` / `zcode_index.py` |
| `TRANSCRIPTS_ZCODE_DB` | 覆盖 ZCode DB 路径 | `zcode.py` |
| `transcripts_recall_bigram` | CJK 双字倒排（写在 ZCode DB） | `zcode_index.py` |
| `transcripts_recall_text` | 可检索正文缓存（写在 ZCode DB） | `zcode_index.py` |
| `transcripts_recall_meta` | 水位/版本/重建状态 | `zcode_index.py` |
| MySQL `default.kilo_favorite` | 收藏表 | `kilocode.py:234-235`（DSN 硬编码） |
| `/var/lib/kilo/exports/` | 保存会话文件 | `kilocode.py:205` |
| `/www/django/env.py` | MySQL 凭证来源 | `kilocode.py:227` |

## 📦 依赖

| 包 | 用途 | 引入位置 |
|----|------|----------|
| Python 标准库 `argparse` | CLI 参数解析 | `cli.py:3` |
| Python 标准库 `sqlite3` | 读取 KiloCode DB | `kilocode.py:5` |
| Python 标准库 `subprocess` | 调用 ripgrep | `cursor.py:5` |
| Python 标准库 `json` / `os` / `datetime` / `zoneinfo` | 通用 | 各模块 |
| `pymysql >= 1.0` | MySQL 收藏功能 | `kilocode.py:228` |

外部命令依赖：**ripgrep**（`rg`），仅用于 `cursor search`。

## 🧪 测试验证

```bash
# 单元测试（11 例：ZCode 索引 9 + Kilo/Codex 空格语义 2）
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 冒烟测试：所有子命令跑通
transcripts --help
transcripts cursor --help
transcripts kilo --help

# ZCode 列表/搜索/详情
transcripts zcode list | head -5
transcripts zcode search "网络"
transcripts zcode view sess_xxx | head -40
transcripts zcode index --rebuild

# KiloCode 列表
transcripts kilo list | head -5
transcripts kilo list -a | head -5         # 含 server DB
transcripts kilo list --fav | head -5      # 仅收藏
transcripts kilo list -s "transcripts"     # 按关键词搜索

# KiloCode 查看/保存
transcripts kilo view ses_xxx | head -20
transcripts kilo view ses_xxx -d           # 下载为 .txt
transcripts kilo save ses_xxx              # 保存到 /var/lib/kilo/exports/
transcripts kilo search "Django" -a        # 跨 DB 搜索

# KiloCode 收藏
transcripts kilo favorites                 # 列出收藏
transcripts kilo favorite ses_xxx -t "标题" # 收藏
transcripts kilo favorite ses_xxx          # 取消收藏

# Cursor agent-transcripts
transcripts cursor list | head -5
transcripts cursor list -s "Django"        # rg 搜索
transcripts cursor search "KiloCode"       # 按内容搜索
transcripts cursor view proj/path/file     # 查看文件
```

## 🔧 常见修改模式

### 1. 增加新的筛选参数（如 `--before` 日期过滤）

1. `cli.py` `build_parser` 中给对应子命令加 `add_argument`
2. 对应 `cmd_*` 函数中传参给模块函数
3. 模块函数（如 `list_sessions`）增加新参数并在 SQL 查询中实现

### 2. 调整会话格式化输出

修改 `kilocode.py` `format_session`（行 126–202）中的内容组装逻辑。参考现有五种 part type（text/tool/reasoning/patch/step）的处理方式。

### 3. 新增数据源（如除 SQLite 外的 DB）

1. 在 `kilocode.py` 中新增连接函数，遵循 `_each_db` 模式
2. 扩展 `KILO_DB_PATHS` 常量
3. 在 `list_sessions` 和 `format_session` 的 `for db_label, db in _each_db()` 循环中自然纳入

### 4. 新增导出格式（如 JSON 输出）

参考 `format_session`，新建 `format_session_json` 等函数，在 `cmd_kilo_view` 中判断 `--json` 标记后调用。


## 检索语义速查（2026-11-19）

- **空格 = AND**：每个词独立匹配，可跨消息/part；session 级取交集。
- **无空格 = 连续子串**：`音频设备` ≠ `音频 设备`。
- 只按空白分词；逗号/顿号/斜杠不分词；全角空格归一化；ASCII 大小写不敏感。
- ZCode 走 part 索引；Kilo CJK/混合词走 `recall_bigram` + 正文 LIKE，纯 Latin 仅 metadata；Codex 全 JSONL。
- 详细实测/反例：`~/.cursor/docs/tools/transcripts-search-semantics.md`。

## 检索关键函数

| 函数 | 文件 | 作用 |
|------|------|------|
| `parse_terms` / `fold` / `bigrams` / `like_escape` | `textutil.py` | 统一分词与 CJK gram |
| `zcode_index.sync` | `zcode_index.py` | rowid 水位 + 尾部重检，写 `transcripts_recall_*` |
| `zcode_index.search` | `zcode_index.py` | 逐词求会话集合、AND 交集、标题 union、排序/片段 |
| `zcode.search_sessions` | `zcode.py` | 打开 ZCode DB、同步索引、降级 |
| `kilocode._search_session_ids` | `kilocode.py` | Kilo CJK 候选、混合词校验、标题全词规则 |
| `kilocode._filter_candidates_like` | `kilocode.py` | 候选会话内按正文 SQL LIKE 收窄 |
| `codex.list_sessions` | `codex.py` | JSONL/`.jsonl.zst` 单次遍历 haystack 逐词 AND；续跑分段按 session_id 去重（显示最新段，命中取并集） |
| `codex._zstd_lines` | `codex.py` | `.jsonl.zst` 流式解压：优先 `zstandard` 包，退回系统 `zstd -dc` |

## ZCode 索引结构（2026-11-19）

```
part (ZCode 业务表)  ──扫描──►  transcripts_recall_text (rowid, part_id, session_id, role,
                                  source, text, text_fold, text_hash, time_updated)
                               transcripts_recall_bigram (gram, rowid)  ← CJK 双字倒排
                               transcripts_recall_meta  (schema_version / last_rowid /
                                  part_count / watermark_part_id / state)
```

- 只索引：`text`（`synthetic=0`）、`file.filename`、tool error、`Agent` hand-back。
- fork / `selection_side_chat` 只索引 `message.time_created >= session.time_created` 的新内容。
- 增量 = `rowid > last_rowid` 的新行 + 最近 `TAIL_ROWS=1500` 行按 `text_hash` 重检。
- 检索 = CJK bigram 交集 → `text_fold LIKE` 精确校验；英文/1 字走 `text_fold LIKE`。
- 索引写入 ZCode 生产库的派生表；`DROP TABLE transcripts_recall_*` 即回滚，CLI/Django 自动降级。
