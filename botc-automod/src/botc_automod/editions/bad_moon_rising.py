"""Bad Moon Rising, the intermediate edition: death, resurrection and protection."""

from .chars_bmr import CHARS
from .rules import ScriptEdition


class BadMoonRising(ScriptEdition):
    id = "bmr"
    name = "Bad Moon Rising"
    wiki_name = "bad_moon_rising"
    chars = {c.id: c for c in CHARS}
    first_order = ["lunatic", "sailor", "courtier", "godfather", "devilsadvocate", "pukka", "grandmother",
                   "chambermaid"]
    # 旅店老板在侍臣之前、教授在造谣者之前（均为官方顺序）。这两处有实质差别：
    # 旅店老板会让两名目标之一醉酒，它先动，被弄醉的侍臣当晚就能力失效；反过来
    # 侍臣就能成功放出一次「醉酒三夜三天」。造谣者白天声明为真会致死，教授先动
    # 意味着那次死亡当晚救不回来；反过来教授就能把刚死的人复活，把死亡抹掉。
    other_order = ["sailor", "innkeeper", "courtier", "gambler", "devilsadvocate", "lunatic", "exorcist",
                   "zombuul", "pukka", "shabaloth", "po", "assassin", "godfather", "professor", "gossip",
                   "tinker", "moonchild", "grandmother", "chambermaid"]
