"""view 的内容投影：工具/推理的渲染档位与总字符预算降级。

各来源（ZCode / Kilo）的轮次切片与消息渲染各自实现，这里只放与来源无关的
档位定义、工具块渲染和预算降级阶梯。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

TOOL_MODES = ("off", "errors", "summary", "short", "full")
REASONING_MODES = ("off", "short", "full")
DEFAULT_TOOL_IN_LIMIT = 1000
DEFAULT_TOOL_OUT_LIMIT = 2000
DEFAULT_TOOL_ERR_LIMIT = 1000
DEFAULT_REASONING_LIMIT = 500
# summary 模式下优先取这些字段作为「工具在做什么」的一行摘要
BRIEF_KEYS = (
    "command",
    "file_path",
    "path",
    "pattern",
    "query",
    "url",
    "sessionId",
    "description",
    "prompt",
    "task",
)


def trunc(text: str, limit: int | None) -> str:
    if limit is None or len(text) <= limit:
        return text
    return text[:limit] + "…"


def first_line(text: str, limit: int = 120) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:limit] + ("…" if len(line) > limit else "")


def count_lines(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def input_brief(inp) -> str:
    """工具输入的一行摘要：优先语义字段，否则 JSON 截断。"""
    if not inp:
        return ""
    if isinstance(inp, dict):
        for key in BRIEF_KEYS:
            value = inp.get(key)
            if value:
                return first_line(str(value), 100)
        return first_line(json.dumps(inp, ensure_ascii=False), 100)
    return first_line(str(inp), 100)


@dataclass
class RenderOpts:
    """渲染投影：内容类型 + 各段截断上限（None = 不截断）。"""

    tools: str = "short"
    reasoning: str = "short"
    tool_in_limit: int | None = DEFAULT_TOOL_IN_LIMIT
    tool_out_limit: int | None = DEFAULT_TOOL_OUT_LIMIT
    tool_err_limit: int | None = DEFAULT_TOOL_ERR_LIMIT
    reasoning_limit: int | None = DEFAULT_REASONING_LIMIT

    @classmethod
    def from_flags(
        cls,
        *,
        full: bool = False,
        brief: bool = False,
        tools: str | None = None,
        reasoning: str | None = None,
        source: str = "zcode",
    ) -> RenderOpts:
        if full:
            return cls(
                tools="full",
                reasoning="full",
                tool_in_limit=None,
                tool_out_limit=None,
                tool_err_limit=None,
                reasoning_limit=None,
            )
        mode_t = tools or ("summary" if brief else "short")
        mode_r = reasoning or ("off" if brief else "short")
        opts = cls(tools=mode_t, reasoning=mode_r)
        # Kilo 的历史截断更短：保持默认输出兼容（工具输出 300 / 推理 200）
        if source == "kilo":
            opts.tool_in_limit = None
            opts.tool_out_limit = 300
            opts.tool_err_limit = 300
            opts.reasoning_limit = 200
        if mode_t == "full":
            opts.tool_in_limit = opts.tool_out_limit = opts.tool_err_limit = None
        if mode_r == "full":
            opts.reasoning_limit = None
        return opts


def render_tool_summary(pdata: dict) -> str:
    """工具块的一行摘要：做了什么 + 结果规模/错误。"""
    name = pdata.get("tool") or "unknown_tool"
    state = pdata.get("state") or {}
    out = state.get("output") or ""
    err = state.get("error") or ""
    line = f"[工具: {name}]"
    brief = input_brief(state.get("input"))
    if brief:
        line += f" {brief}"
    if err:
        line += f" → 错误: {first_line(err)}"
    elif out:
        line += f" → {count_lines(out)} 行 / {len(out)} 字符"
    return line


def render_tool(pdata: dict, opts: RenderOpts, *, strip_agent: bool = False) -> str:
    """渲染一个 tool part；strip_agent 用于 ZCode 的 Agent 输出框架剥离。"""
    if opts.tools == "off":
        return ""
    if opts.tools == "errors":
        if not (pdata.get("state") or {}).get("error"):
            return ""
        return render_tool_summary(pdata)
    if opts.tools == "summary":
        return render_tool_summary(pdata)
    name = pdata.get("tool") or "unknown_tool"
    state = pdata.get("state") or {}
    inp = state.get("input")
    out = state.get("output") or ""
    err = state.get("error") or ""

    snippet = f"[工具: {name}]"
    if inp:
        snippet += f" 输入: {trunc(json.dumps(inp, ensure_ascii=False), opts.tool_in_limit)}"
    if out:
        if strip_agent and name == "Agent":
            from .zcode import strip_agent_frame

            out = strip_agent_frame(out)
        snippet += f"\n输出: {trunc(out, opts.tool_out_limit)}"
    if err:
        snippet += f"\n错误: {trunc(err, opts.tool_err_limit)}"
    return snippet


def render_patch(pdata: dict, opts: RenderOpts) -> str:
    """渲染 patch part。

    Kilo/OpenCode 的 patch 只有 `files` 文件列表（无 diff 文本），ZCode 无此类型；
    旧格式可能带 `text`/`patch` 字段。文件列表本身是高价值信息（改了什么），
    因此在 summary 档保留一行，off/errors 档省略。
    """
    if opts.tools in ("off", "errors"):
        return ""
    files = pdata.get("files") or []
    if not isinstance(files, list):
        files = []
    text = pdata.get("text") or pdata.get("patch") or ""
    if opts.tools == "summary":
        if not files:
            return ""
        shown = ", ".join(str(f) for f in files[:5])
        more = "…" if len(files) > 5 else ""
        return f"[编辑: {shown}{more}]"
    if not text:
        if not files:
            return ""
        return "[编辑: " + ", ".join(str(f) for f in files) + "]"
    header = "[编辑差异]"
    if files:
        header = "[编辑差异: " + ", ".join(str(f) for f in files) + "]"
    return f"{header}\n{text}"


def fmt_kb(chars: int) -> str:
    if chars >= 1024 * 1024:
        return f"{chars / 1024 / 1024:.1f} MB"
    return f"{chars / 1024:.1f} KB"


@dataclass(eq=False)
class Part:
    kind: str
    pdata: dict


@dataclass(eq=False)
class Message:
    role: str
    parts: list[Part] = field(default_factory=list)


@dataclass(eq=False)
class Turn:
    index: int  # 0 = 首个真实 user prompt 之前；>=1 为 prompt 轮次
    is_prompt: bool
    messages: list[Message] = field(default_factory=list)


def select_turns(
    turns: list[Turn],
    *,
    last: int | None = None,
    turn: int | None = None,
    turns_range: tuple[int, int] | None = None,
) -> tuple[list[Turn], str | None]:
    """按轮次切片；返回 (选中的 turns, 范围描述)。描述为 None 表示未切片。"""
    prompts = [t for t in turns if t.is_prompt]
    total = len(prompts)
    if last is not None:
        if last <= 0 or not prompts:
            return [], f"最近 0/{total} 轮"
        kept = prompts[-last:]
        start = turns.index(kept[0])
        return turns[start:], f"最近 {len(kept)}/{total} 轮"
    if turn is not None:
        if turn < 1 or turn > total:
            return [], f"第 {turn}/{total} 轮（不存在）"
        start = turns.index(prompts[turn - 1])
        end = turns.index(prompts[turn]) if turn < total else len(turns)
        return turns[start:end], f"第 {turn}/{total} 轮"
    if turns_range is not None:
        a, b = turns_range
        a = max(1, a)
        b = min(total, b)
        if a > b:
            return [], f"第 {a}-{b}/{total} 轮（空区间）"
        start = turns.index(prompts[a - 1])
        end = turns.index(prompts[b]) if b < total else len(turns)
        return turns[start:end], f"第 {a}-{b}/{total} 轮"
    return turns, None


def shrink_to_budget(
    turns,
    render_fn,
    opts: RenderOpts,
    budget: int,
) -> tuple[list, int, bool]:
    """按「工具输出 → 推理 → 工具输入 → 旧轮次」顺序降级。

    render_fn(turns, opts) 返回当前投影的正文；返回 (裁剪后 turns, 丢弃轮次数, 是否降级)。
    """

    def length() -> int:
        return len(render_fn(turns, opts))

    if length() <= budget:
        return turns, 0, False

    def step_tool_out_400() -> None:
        opts.tool_out_limit = 400

    def step_reasoning_300() -> None:
        opts.reasoning = "short"
        opts.reasoning_limit = 300

    def step_tool_out_120() -> None:
        opts.tool_out_limit = 120

    def step_reasoning_off() -> None:
        opts.reasoning = "off"

    def step_tools_summary() -> None:
        opts.tools = "summary"

    def step_tool_in_200() -> None:
        opts.tool_in_limit = 200

    steps = [
        step_tool_out_400,
        step_reasoning_300,
        step_tool_out_120,
        step_reasoning_off,
        step_tools_summary,
        step_tool_in_200,
    ]
    for apply in steps:
        apply()
        if length() <= budget:
            return turns, 0, True
    dropped = 0
    while len(turns) > 1 and length() > budget:
        turns = turns[1:]
        dropped += 1
    return turns, dropped, True
