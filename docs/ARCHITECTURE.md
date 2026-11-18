# ARCHITECTURE.md

## 项目定位

`transcripts` 是一个面向 Agent 的 CLI 工具，从 Django Web 视图 `app/cursor_transcripts/views.py` 中提取核心逻辑，以命令行方式提供会话记录的查询、查看、搜索、导出与收藏功能。**零运行时依赖**（pymysql 仅用于收藏，为可选）。

## 设计原则

- **业务数据只读，派生索引可写**：对 KiloCode/ZCode 业务表只做读取；ZCode 检索索引写入其 DB 内的 `transcripts_recall_*` 派生表（可随时 DROP），另外的写入只有收藏表（MySQL）和保存到本地文件。
- **原样提取**：核心逻辑直接从 Django 视图复制，保持 SQL、格式化逻辑、路径规则完全一致。
- **惰性初始化**：MySQL 连接、项目名称映射等开销较高者均为惰性加载。
- **快速失败**：路径穿越、会话不存在、DB 不可达等错误立即报错退出。
- **无状态 CLI**：每次调用独立执行，不依赖配置文件或缓存。

## 模块职责

```
transcripts/
├── cli.py          # 入口：argparse 解析 + 子命令注册 + 回调分派
├── cursor.py       # 数据源 A：文件系统 agent-transcripts
│                   #   - 遍历 ~/.cursor/projects/*/agent-transcripts/**
│                   #   - rg 按内容搜索
│                   #   - JSONL → 纯文本格式化
│                   #   - 路径穿越安全防护
├── kilocode.py    # 数据源 B：KiloCode SQLite DB
│                   #   - 多 DB 聚合读取（本机 + server）
│                   #   - CJK 检索走 recall_bigram + 精确校验
│                   #   - 会话格式化（text/tool/reasoning/patch 五种 part type）
│                   #   - 保存到 /var/lib/kilo/exports/
│                   #   - MySQL 收藏功能（惰性初始化）
├── zcode.py       # 数据源 C：ZCode SQLite DB
│                   #   - 会话列表/格式化/导出
│                   #   - 检索入口（索引 + 过滤 synthetic + fork 去重）
├── zcode_index.py # ZCode part 级索引
│                   #   - transcripts_recall_* 建表/增量/重建
│                   #   - CJK bigram 倒排 + text_fold 精确校验/片段
└── textutil.py    # 共享 fold / CJK bigram / 分词
```

## 模块间数据流

```
CLI 调用
  │
  ├── cursor 子命令
  │     │
  │     ├── cursor list
  │     │     → cursor.list_files(search_q)
  │     │         → cursor.iter_transcript_files()     文件系统遍历
  │     │         → cursor.rg_matching_filekeys()       rg 搜索（可选）
  │     │     ← list[dict] 打印到 stdout
  │     │
  │     ├── cursor view
  │     │     → cursor.read_file(filekey, download)
  │     │         → cursor.resolve_filekey()            路径穿越防护
  │     │         → cursor.jsonl_to_plain_text()        格式化
  │     │     ← str / bytes → stdout 或保存文件
  │     │
  │     └── cursor search
  │           → cursor.rg_matching_filekeys(pattern)
  │           ← set[tuple] 打印到 stdout
  │
  └── kilo 子命令
        │
        ├── kilo list
        │     → kilocode.list_sessions(search_q, show_all, fav_only)
        │         → _each_db() 遍历所有可用 SQLite DB
        │         → get_favorited_ids() → _init_mysql()（可选）
        │     ← list[dict] 打印到 stdout
        │
        ├── kilo view / kilo save
        │     → kilocode.format_session(session_id)
        │         → _each_db() 遍历 DB 找到会话
        │         → _session_title / _project_name
        │         → 逐 message → 逐 part 格式化（5 种类型）
        │     ← str → stdout（view）或文件（save）
        │
        ├── kilo favorite / kilo favorites
        │     → kilocode.toggle_favorite / list_favorites
        │         → _init_mysql() 惰性加载 MySQL 连接
        │     ← bool / list[dict]
        │
        └── kilo search
              → kilocode.list_sessions(search_q=pattern)
              ← list[dict]（同 list，仅输出部分字段）
```

## 关键设计决策

| 问题 | 方案 A | 方案 B | 决定 | 理由 |
|------|--------|--------|------|------|
| MySQL 凭证获取 | 从 Django env.py 导入 | 从 `~/.env` 读取 | A | Django 项目已有完整凭证，复用不新增配置点 |
| Pymysql 依赖 | 列为必须依赖 | 列为可选，try-import | B（实际已列为必须） | 收藏功能非核心，但 pymysql 为纯 Python 包，开销低 |
| 路径遍历防护 | 用 `realpath` 解析 + `startswith` 检查 | 沙箱 chroot | A | 简单可靠，与 Django 视图实现一致 |
| 会话格式化位置 | 在 SQLite 层用 SQL 拼接 | 在 Python 层逐行组装 | B | part 数据的 JSON 解析和 5 种类型分发在 Python 处理更灵活 |
| 多 DB 聚合 | CLI 内部循环+排序 | 统一 UNION ALL SQL | A | DB 分布在多个 SQLite 文件，无法跨 DB 查询 |

## ADR 表

| 日期 | 决策 | 理由 |
|------|------|------|
| 2026-07-05 | 采用 argparse + `set_defaults(func=)` 模式 | 与 ical/arxiv/vai 等既有 CLI 工具一致，降低维护心智 |
| 2026-07-05 | MySQL DSN 硬编码为 unix socket | 仅在 server 上运行，无需可配置性 |
| 2026-07-05 | Cursor 文件通过 `filekey` 标识，格式为 `project/rel/path` | 与 Django 视图 URL 设计一致 |
| 2026-11-19 | ZCode 索引写在 `~/.zcode/cli/db/db.sqlite` 的 `transcripts_recall_*` 派生表 | 与 Kilo 的 `recall_bigram` 模式一致，Django/CLI 共用；短事务 + 命名空间化，可 DROP 回滚 |
| 2026-11-19 | ZCode 只索引非 synthetic 的 text + 附件名 + tool error + Agent hand-back | 92% 的 text 是每轮系统注入；reasoning/成功工具输出噪声大且体积占 202MB |
| 2026-11-19 | fork/selection_side_chat 只索引 `time_created >= session.time_created` 的新内容 | 继承前缀由父会话覆盖，避免搜索结果重复 |
| 2026-11-19 | 检索语法统一为**空格 AND、无空格连续子串**，只按空白分词 | 符合“聊过 A 和 B”的意图；无空格保留精确短语能力；逗号/顿号不作为分隔符，避免歧义 |
| 2026-11-19 | Kilo 纯 2 字 CJK 跳过二次校验，3+/混合词用正文 SQL LIKE；Codex 逐词 AND | 2 字 bigram 本身精确；混合词必须校验完整串；Codex 原字面串语义与其它源不一致 |


## 与外部系统关系

```
┌─────────────────────────────────────────────────┐
│                  transcripts CLI                  │
│                                                   │
│  ┌──────────────┐    ┌──────────────────────┐    │
│  │  cursor.py    │    │     kilocode.py       │    │
│  │  (文件系统)    │    │     (SQLite + MySQL)   │    │
│  └──────┬───────┘    └────────┬─────────────┘    │
│         │                      │                   │
└─────────┼──────────────────────┼───────────────────┘
          │                      │
          ▼                      ▼
   ~/.cursor/projects/    ~/.local/share/kilo/kilo.db
   (文件系统)              ~/.local/share/kilo-server/
                          MySQL default.kilo_favorite
```

## 依赖表

| 依赖 | 类别 | 是否可选 |
|------|------|----------|
| Python 3.11+ | 运行时 | 否 |
| pymysql >= 1.0 | Python 包 | 收藏功能需要 |
| ripgrep（`rg`） | 外部命令 | Cursor 搜索需要 |
| MySQL unix socket | 外部服务 | 收藏功能需要 |
| KiloCode SQLite DB | 外部数据 | Kilo 子命令需要 |
| ZCode SQLite DB | 外部数据 | ZCode 子命令需要（默认 `~/.zcode/cli/db/db.sqlite`） |

## ZCode 数据流（2026-11-19）

```
transcripts zcode search "关键词"
  │
  ├── zcode.search_sessions()
  │     ├── _connect(readonly=False)
  │     ├── zcode_index.sync()           # rowid 水位 + 1500 行尾部重检
  │     │     ├── _searchable_rows()     # text/file/error/Agent + synthetic/fork 过滤
  │     │     ├── transcripts_recall_text / bigram（写在 ZCode DB）
  │     │     └── meta（schema_version/last_rowid/watermark_part_id/state）
  │     ├── zcode_index.search()
  │     │     ├── CJK: bigram 交集 → text_fold LIKE 精确校验
  │     │     ├── 英文/1 字: text_fold LIKE
  │     │     └── 标题 union + 相关度/时间排序 + 片段
  │     └── _attach_meta()               # 会话标题/消息数/类型
  │
  └── 失败降级：zcode_index.search_fallback()
        ├── 优先 transcripts_recall_text（约 40ms）
        └── 表缺失才回退 part.data LIKE（慢）
```

`transcripts zcode view` 读取一次 messages + 一次 parts（按 session_id），跳过
`synthetic` / `system_reminder` / `model-only`，再按 role/part 类型渲染；`save` 使用
`full=True` 导出完整正文（仍不含 synthetic）。

## 检索语义（2026-11-19 统一）

```
原始 query
  └── fold: NFKC + lower
        └── replace(U+3000, " ")
              └── split()            # 只按任意空白分词；逗号/顿号不分词
                    └── terms[]      # 去重保序
```

- **空格 = AND**：每个 term 独立匹配；每个 term 可命中不同 part/消息；session 级取交集。
- **无空格 = 连续子串**：`音频设备` 要求原文连续；`上游 TTFT` 与 `上游TTFT` 是不同查询。
- 标点不分词：`上游，TTFT` 是一个 term，基本搜不到；多词用空格。
- 全角空格归一化；ASCII 大小写不敏感；ZCode 额外 NFKC。

各来源实现：

| 来源 | CJK 2 字 | CJK 3+/混合 | Latin | 正文覆盖 |
|---|---|---|---|---|
| ZCode | bigram 精确 | bigram 候选 + `text_fold LIKE` | `text_fold LIKE` | 非 synthetic 全文 |
| Kilo | `recall_bigram` 精确 | bigram 候选 + `json_extract(text) LIKE` | 标题/slug/message 元数据逐词 LIKE | CJK/混合词全文；纯 Latin 仅 metadata |
| Codex | haystack 子串 | haystack 子串 | haystack 子串 | 全 JSONL |

测试：`tests/test_zcode_index.py`、`tests/test_search_space_semantics.py`（共 11 例）。
详见 `~/.cursor/docs/tools/transcripts-search-semantics.md`。
