"""Sects & Violets, the intermediate edition: madness and character changes."""

from .chars_snv import CHARS
from .rules import ScriptEdition


class SectsAndViolets(ScriptEdition):
    id = "snv"
    name = "Sects & Violets"
    wiki_name = "sects_and_violets"
    chars = {c.id: c for c in CHARS}
    first_order = ["philosopher", "snakecharmer", "eviltwin", "witch", "cerenovus", "clockmaker", "dreamer",
                   "seamstress", "mathematician"]
    # 亡骨魔在诺-达鲺之前（官方顺序）。两个恶魔同场时（麻脸巫婆能造出第二个），
    # 这一先一后决定谁能出手，也决定被亡骨魔杀掉的爪牙还保不保留能力。
    other_order = ["philosopher", "snakecharmer", "witch", "cerenovus", "pithag", "fanggu", "vigormortis",
                   "nodashii", "vortox", "barber", "sweetheart", "sage", "dreamer", "flowergirl",
                   "towncrier", "oracle", "seamstress", "juggler", "mathematician"]
