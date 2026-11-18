"""检索文本工具：fold / CJK bigram / 查询分词（与 Kilo recall 语义一致）。"""

import re
import unicodedata

CJK = re.compile(r"[\u4e00-\u9fff]")


def fold(value: str) -> str:
    """NFKC 规范化 + 小写。"""
    return unicodedata.normalize("NFKC", value or "").lower()


def bigrams(text: str) -> list[int]:
    """提取 CJK 连续双字 gram（32 位编码：高 16 位前字、低 16 位后字）。"""
    out: list[int] = []
    prev = None
    for ch in text:
        if CJK.match(ch):
            if prev is not None:
                out.append((ord(prev) << 16) | ord(ch))
            prev = ch
        else:
            prev = None
    return out


def term_grams(term: str) -> list[int]:
    """查询词的全部 CJK bigram（去重保序）。"""
    return list(dict.fromkeys(bigrams(fold(term))))


def parse_terms(query: str) -> list[str]:
    """fold + 空格分词 + 去重（保持顺序）。"""
    phrase = fold(query.strip()).replace("\u3000", " ")
    return list(dict.fromkeys(t for t in phrase.split() if t))


def like_escape(value: str) -> str:
    """转义 LIKE 通配符，配合 ESCAPE '\\' 使用。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")