# transcripts

查询与导出 **KiloCode** / **OpenCode** / **Codex** / **Cursor agent-transcripts** 会话记录的 CLI 工具。

## 安装

```bash
uv tool install --editable ~/proj/transcripts
```

依赖：Python >=3.11，`pymysql`（仅收藏功能需要）。

## 快速开始

```bash
# 列出最新 KiloCode 会话
transcripts kilo list | head -5

# 列出最新 Codex 会话
transcripts codex list | head -5

# 查看某个会话的完整对话
transcripts kilo view ses_xxx

# 保存会话到 /var/lib/kilo/exports/
transcripts kilo save ses_xxx

# 列出 Cursor agent-transcripts 文件
transcripts cursor list | head -5

# 按内容搜索文件名
transcripts cursor search "KiloCode"
```

## 命令概览

```
transcripts
├── cursor                    # Cursor agent-transcripts
│   ├── list                  # 列出文件（按 mtime 倒序）
│   ├── view <filekey>        # 查看/下载文件
│   └── search <pat>          # 按内容搜索（rg）
├── kilo                      # KiloCode / OpenCode SQLite 会话
│   ├── list                  # 列出会话
│   ├── view <session_id>     # 查看会话详情
│   ├── save <session_id>     # 保存到磁盘
│   ├── favorite <session_id> # 收藏/取消收藏
│   ├── favorites             # 列出收藏
│   └── search <pat>          # 按内容搜索
└── codex                     # Codex JSONL 会话
    ├── list                  # 列出会话
    ├── view <session_id>     # 查看会话
    ├── save <session_id>     # 保存到磁盘
    └── search <pat>          # 按内容搜索

```

## 故障排除

| 症状 | 原因 | 解决 |
|------|------|------|
| `rg` 搜索无结果 | 未安装 ripgrep | `apt install ripgrep` |
| MySQL 收藏不可用 | 未在 server 上运行 | 收藏功能仅限 server（需访问 `/var/run/mysqld/mysqld.sock`） |
| 无任何会话显示 | KiloCode/Cursor/Codex 未在本机使用过 | 检查 `~/.local/share/kilo/kilo.db`、`~/.cursor/projects/` 或 `~/.codex/` 是否存在 |

## 数据源

- **KiloCode / OpenCode 会话**：本机 SQLite DB `~/.local/share/kilo/kilo.db`、`~/.local/share/opencode/opencode.db`，以及可选 server DB
- **Codex 会话**：JSONL 文件 `~/.codex/session_index.jsonl`、`~/.codex/sessions/`、`~/.codex/archived_sessions/`
- **Cursor agent-transcripts**：文件系统 `~/.cursor/projects/*/agent-transcripts/`
- **收藏**：MySQL `default.kilo_favorite` 表
