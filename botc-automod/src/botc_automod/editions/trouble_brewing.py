"""Trouble Brewing, the beginner edition."""

from .chars_tb import CHARS
from .rules import DISTRIBUTION, ScriptEdition


class TroubleBrewing(ScriptEdition):
    id = "tb"
    name = "Trouble Brewing"
    wiki_name = "trouble_brewing"
    chars = {c.id: c for c in CHARS}
    first_order = ["poisoner", "spy", "washerwoman", "librarian", "investigator", "chef", "empath",
                   "fortuneteller", "butler"]
    # 其他夜晚的间谍在僧侣之后、红唇女郎之前（官方实体魔典顺序；首夜那行
    # 「与电子魔典有区别」的注只针对首夜）。test_zh.py 的夜晚顺序测试对着
    # 官方文档逐项比，别再把间谍挪到末尾。
    other_order = ["poisoner", "monk", "spy", "scarletwoman", "imp", "ravenkeeper", "undertaker",
                   "empath", "fortuneteller", "butler"]


ROLES = TroubleBrewing().roles

__all__ = ["DISTRIBUTION", "ROLES", "TroubleBrewing"]
