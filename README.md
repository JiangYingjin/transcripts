# transcripts

![CI](https://github.com/JiangYingjin/transcripts/actions/workflows/ci.yml/badge.svg)

查询与导出 **ZCode** / **KiloCode** / **OpenCode** / **Codex** / **Cursor agent-transcripts** 会话记录的 CLI 工具。

**主仓库：[gitea.jyj.cx/j/transcripts](https://gitea.jyj.cx/j/transcripts)** · 镜像：[github.com/JiangYingjin/transcripts](https://github.com/JiangYingjin/transcripts)

## 安装

```bash
git clone https://gitea.jyj.cx/j/transcripts
cd transcripts
uv tool install --editable .
```

依赖：Python >=3.11，`pymysql`（仅收藏功能需要）。ZCode 正文检索索引使用标准库 `sqlite3`，无额外依赖。

## 快速开始

```bash
# 列出最新 ZCode 会话
transcripts zcode list | head -5

# 按正文搜索 ZCode 会话（自动维护 part 级 CJK bigram 索引）
# 空格 = AND（词可跨消息）；"音频设备" 才是连续子串
transcripts zcode search "音频 设备"

# 跨来源搜索 ZCode / Kilo / Codex
transcripts search "上游 TTFT"
# 多词也可以直接跟写，等价于引号合并
transcripts search 上游 TTFT

# 最近用户 prompts（跨来源合并、按时间倒序；默认最近 7 天 50 条）
transcripts prompts
transcripts prompts --days 3 -n 20 --source zcode
transcripts prompts --with-assistant --json

# 查看 ZCode 会话（自动跳过 synthetic 系统注入文本）
transcripts zcode view sess_xxx
# 宽容写法：别名 / 唯一前缀 / ID 直呼
transcripts zc show sess_xxx        # = transcripts zcode view sess_xxx
transcripts sess_xxx                # 按 ID 形态自动选来源并 view
transcripts zcode                   # = transcripts zcode list

# 保存会话到 ~/.local/share/transcripts/exports/（TRANSCRIPTS_EXPORT_DIR 可覆盖）
transcripts zcode save sess_xxx

# 列出最新 KiloCode / Codex 会话
transcripts kilo list | head -5
transcripts codex list | head -5
# Codex 首次查询会自动建正文索引（约 20s），之后 list/search/prompts 约 0.1s
transcripts codex index
```

## 检索语义

**空格 = AND；无空格 = 连续子串；只按空白分词。**

| 写法 | 语义 |
|---|---|
| `音频 设备` | “音频”和“设备”独立匹配，可出现在不同消息/part |
| `音频设备` | 原文必须连续包含“音频设备” |
| `上游 TTFT` | “上游” + “TTFT” 的 AND |
| `上游TTFT` | 连续字符串；原文有空格则为 0 |
| `音频，设备` / `音频、设备` | 标点不分词，会当成一个词（不推荐） |

- 全角空格会归一化为普通空格；ASCII 大小写不敏感；ZCode 会做 NFKC。
- **多个词可直接跟写**：`search a b c` 与 `search "a b c"` 等价（位置参数会用空格合并），选项可写在词前或词后。
- 三来源（ZCode / Kilo / Codex）语义一致；数量差异来自语料范围。
- ZCode 覆盖正文（非 synthetic）；Kilo 纯 Latin 查询目前只覆盖标题/元数据；Codex 覆盖全 JSONL。
- 详细实测、边界与反例见 `docs/COMMANDS.md`。

## 快速阅读（投影）

`view` 默认输出完整转写，长会话很容易到几百 KB。**日常读会话用 `dialog`**，输出全部轮次的对话正文（工具与推理都省略）——价值密度最高的入口：

```bash
# 认定入口：全部对话正文
transcripts zcode dialog sess_xxx

# 只看末尾：最后 3 轮（附首轮请求摘要与范围提示）
transcripts zcode tail sess_xxx

# 要执行轨迹但不要内容：工具压成一行摘要（含改了哪些文件）
transcripts zcode dialog sess_xxx --tools summary

# 只看失败的工具调用
transcripts zcode dialog sess_xxx --tools errors
```

不知道会话里有什么时，先看概览：

```bash
transcripts zcode info sess_xxx   # 规模 + 每轮 prompt 首行 + 最后回复
```

为什么 `dialog` 直接给全部正文：最近 40 个会话实测，全量正文（工具/推理 off）P50 仅 6.1 KB、P90 28 KB、最大 45 KB——砍掉低价值内容后，剩下的对话本身很小。`tail -n N` 用于只看末尾，此时会额外附一行**首轮请求摘要**提供任务起点（首轮已在范围内则自动省略）。

`view` 的投影参数用于更细的控制：

```bash
# 只看最后一轮的对话正文（等价于 tail -n 1）
transcripts zcode view sess_xxx --last --tools off --reasoning off

# 速读：最近 2 轮，工具压成一行摘要、省略推理
transcripts zcode view sess_xxx --last 2 --brief

# 只看第 3 轮，工具与推理都保留全文
transcripts zcode view sess_xxx --turn 3 --tools full --reasoning full

# 总预算 20K 字符：超了按「工具输出→推理→工具输入→旧轮次」自动降级
transcripts zcode view sess_xxx --last 5 --max-chars 20000
```

| 参数 | 取值 | 说明 |
|---|---|---|
| `--last [N]` | 默认 1 | 只保留最近 N 轮 |
| `--turn N` / `--turns A-B` | 1-based | 只保留指定轮次 |
| `--tools` | `off`/`errors`/`summary`/`short`/`full` | 工具块：省略 / 只看失败 / 一行摘要 / 默认截断 / 全文 |
| `--reasoning` | `off`/`short`/`full` | 推理：省略 / 500 字 / 全文 |
| `--brief` | — | 速读预设 = `--tools summary --reasoning off` |
| `--max-chars N` | — | 正文总预算，超出自动降级 |
| `--full` | — | = `--tools full --reasoning full` |

带投影参数时，输出头部会多一行统计：

```
投影：最近 1/5 轮 ｜ 工具=summary ｜ 推理=off ｜ 正文 545.9 KB → 25.6 KB（-95.3%）
```

`--tools summary` 保留“做了什么”的骨架而不带内容：

```
[工具: Bash] ls -la /root/... → 24 行 / 1200 字符
[工具: Bash] pytest → 错误: 3 failed
```

## 命令概览

```
transcripts
├── zcode                     # ZCode SQLite 会话
│   ├── list                  # 列出会话（默认 interactive + fork）
│   ├── search <pat>          # 按标题/正文搜索（空格分隔为 AND）
│   ├── dialog <session_id>   # 全部对话正文（工具/推理省略）
│   ├── tail <session_id>     # 最后 N 轮对话正文（默认 3）
│   ├── info <session_id>     # 会话概览：轮次目录 + 规模 + 最后回复
│   ├── view <session_id>     # 查看会话（跳过 synthetic / 系统提醒）
│   ├── save <session_id>     # 保存完整会话到磁盘
│   ├── prompts               # 最近的用户 prompts
│   └── index                 # 维护 transcripts_recall_* 派生索引
├── kilo                      # KiloCode / OpenCode SQLite 会话
│   ├── list                  # 列出会话
│   ├── dialog <session_id>   # 全部对话正文
│   ├── tail <session_id>     # 最后 N 轮对话正文（默认 3）
│   ├── info <session_id>     # 会话概览
│   ├── view <session_id>     # 查看会话详情
│   ├── save <session_id>     # 保存到磁盘
│   ├── favorite <session_id> # 收藏/取消收藏
│   ├── favorites             # 列出收藏
│   ├── prompts               # 最近的用户 prompts
│   └── search <pat>          # 按内容搜索（CJK 走 recall_bigram）
├── codex                     # Codex JSONL 会话
│   ├── list                  # 列出会话（走正文索引）
│   ├── view <session_id>     # 查看会话
│   ├── save <session_id>     # 保存到磁盘
│   ├── prompts               # 最近的用户 prompts
│   ├── search <pat>          # 按内容搜索
│   └── index                 # 维护 Codex 正文索引（增量）
├── cursor                    # Cursor agent-transcripts（历史数据）
│   ├── list
│   ├── view <filekey>
│   └── search <pat>
└── search <pat>              # 跨 ZCode / Kilo / Codex 检索
    prompts                   # 跨来源最近用户 prompts
```

## ZCode 检索索引

- **位置**：`~/.zcode/cli/db/db.sqlite` 内的 `transcripts_recall_meta`、`transcripts_recall_bigram`、`transcripts_recall_text` 三张派生表；可随时 `DROP`，不影响 ZCode 业务表。
- **语料**：非 `synthetic` 的 user/assistant text、附件文件名、tool error、`Agent` hand-back；不索引 reasoning、成功工具输出和系统注入文本。
- **去重**：fork / selection_side_chat 只索引 `session.time_created` 之后的新内容，继承前缀由父会话覆盖。
- **增量**：按 part rowid 水位 + 最近 1500 行尾部重检；首次全量约 3–5s，之后约 30ms。
- **降级**：索引不可写时自动回退为过滤 synthetic + fork 边界后的 LIKE。

## Codex 检索索引

- **位置**：`~/.local/share/transcripts/codex_index.sqlite`（`TRANSCRIPTS_CODEX_INDEX` 可覆盖）；删除后会自动重建。
- **语料**：只缓存 user/assistant 的 message 正文——Codex rollout 的绝大部分是 reasoning/tool 输出，不入库；本机 1105 个 rollout（压缩包 1.32 GB）正文仅约 7.4 MB。
- **搜索范围**：只搜真实对话，不把 `developer` 系统消息、`event_msg` 副本计入正文；旧版全 JSONL 搜索会因系统提示普遍含某些词（如 MCP）而命中几乎所有会话。
- **增量**：按文件 `mtime_ns + size` 判断；未变化文件直接跳过，不再解压。
- **效果**：`codex list` 19.3s → 0.12s，`codex search` 22.0s → 0.12s，`prompts --days 0` 23.2s → 0.11s。
- **降级**：索引不可写或损坏时自动回退全量扫描，结果一致只是慢。

## 故障排除

| 症状 | 原因 | 解决 |
|------|------|------|
| `rg` 搜索无结果 | 未安装 ripgrep | `apt install ripgrep` |
| MySQL 收藏不可用 | 未配置 MySQL 或缺少 pymysql | 设置 `TRANSCRIPTS_MYSQL_HOST/PORT/USER/PASSWORD/DATABASE`（或 `TRANSCRIPTS_MYSQL_SOCKET`）后重试；其余功能不依赖 MySQL |
| ZCode 搜索首次较慢 | 索引尚未建立 | 首次搜索会自动构建；也可 `transcripts zcode index --rebuild` |
| 无任何 ZCode 会话 | 未在本机使用过 ZCode | 检查 `~/.zcode/cli/db/db.sqlite` 是否存在 |

## 数据源

- **ZCode 会话**：SQLite DB `~/.zcode/cli/db/db.sqlite`（可用 `TRANSCRIPTS_ZCODE_DB` 覆盖）
- **KiloCode / OpenCode 会话**：`~/.local/share/kilo/kilo.db`、`~/.local/share/opencode/opencode.db`，以及可选 server DB
- **Codex 会话**：`~/.codex/session_index.jsonl`、`~/.codex/sessions/`、`~/.codex/archived_sessions/`
- **Cursor agent-transcripts**：`~/.cursor/projects/*/agent-transcripts/`（历史数据）
- **收藏**：MySQL `default.kilo_favorite` 表

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `TRANSCRIPTS_EXPORT_DIR` | `~/.local/share/transcripts/exports` | `save` 的导出目录 |
| `TRANSCRIPTS_ZCODE_DB` | `~/.zcode/cli/db/db.sqlite` | ZCode 会话数据库 |
| `TRANSCRIPTS_CODEX_INDEX` | `~/.local/share/transcripts/codex_index.sqlite` | Codex 正文索引 |
| `TRANSCRIPTS_MYSQL_HOST` / `PORT` | 空 / `3306` | 设置后走 TCP；否则用 socket |
| `TRANSCRIPTS_MYSQL_SOCKET` | `/var/run/mysqld/mysqld.sock` | 本地 MySQL socket |
| `TRANSCRIPTS_MYSQL_USER` / `PASSWORD` / `DATABASE` | 当前用户 / 空 / `default` | 收藏功能用 |

## License

MIT。见 `LICENSE`。
