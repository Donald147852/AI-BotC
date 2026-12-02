"""跨中英文的文本匹配小工具。

`\b` 依赖 `\\w`，而中英文交界处不构成词边界——`\\bBen\\b` 匹配不到
「Ben是恶魔」里的 Ben。所以任何基于 `\\b` 的玩家名过滤，在中文句子里都会
静默失效。这里改用「相邻字符不是字母或数字」作为边界；中文名没有词边界
可言，仍按子串匹配。
"""

from __future__ import annotations

import re

_CACHE: dict[tuple[str, bool], re.Pattern] = {}


def is_cjk(name: str) -> bool:
    """名字里是否含中日韩字符。"""
    return any("一" <= c <= "鿿" for c in name)


def name_re(name: str, plural: bool = False) -> re.Pattern:
    """匹配 `name`。`plural=True` 时允许英文名后跟一个 s（Spy → Spys）。"""
    key = (name, plural)
    pat = _CACHE.get(key)
    if pat is None:
        esc = re.escape(name) + ("s?" if plural else "")
        pat = re.compile(esc if is_cjk(name) else rf"(?<![0-9A-Za-z]){esc}(?![0-9A-Za-z])", re.I)
        _CACHE[key] = pat
    return pat


def has_name(text: str, name: str, plural: bool = False) -> bool:
    return bool(name_re(name, plural).search(text))
