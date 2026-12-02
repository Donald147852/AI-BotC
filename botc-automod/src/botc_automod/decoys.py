"""Decoy night tasks.

Players with nothing to do at night still get a task on their phone, so
nobody at the table can tell who is acting from who is holding a phone.
"""

import random

TRIVIA = [
    ("蜘蛛有几条腿？", "8", ["6", "10", "12"]),
    ("蓝色和黄色混合会得到什么颜色？", "绿色", ["紫色", "橙色", "棕色"]),
    ("哪颗行星离太阳最近？", "水星", ["金星", "火星", "地球"]),
    ("闰年有多少天？", "366", ["365", "364", "367"]),
    ("水结冰后叫什么？", "冰", ["蒸汽", "雾", "露水"]),
    ("六边形有几条边？", "6", ["5", "7", "8"]),
    ("哪种动物被称为森林之王？", "狮子", ["老虎", "熊", "狼"]),
    ("地球上最大的海洋是哪个？", "太平洋", ["大西洋", "印度洋", "北冰洋"]),
    ("一小时有多少分钟？", "60", ["100", "30", "90"]),
    ("哪种鸟是和平的象征？", "鸽子", ["乌鸦", "老鹰", "猫头鹰"]),
    ("蜜蜂会酿造什么？", "蜂蜜", ["牛奶", "丝绸", "蜡纸"]),
    ("一把标准吉他有几根弦？", "6", ["4", "5", "8"]),
    ("冬季之后是哪个季节？", "春季", ["夏季", "秋季", "冬季"]),
    ("金的化学符号是什么？", "Au", ["Ag", "Go", "Gd"]),
    ("世界上有几个大洲？", "7", ["5", "6", "8"]),
    ("哪种乐器有 88 个琴键？", "钢琴", ["小提琴", "长笛", "竖琴"]),
    ("植物吸收什么气体？", "二氧化碳", ["氧气", "氦气", "氖气"]),
    ("一天有多少小时？", "24", ["12", "20", "36"]),
    ("哪种图形有三条边？", "三角形", ["正方形", "圆形", "五边形"]),
    ("最高的动物是什么？", "长颈鹿", ["大象", "马", "骆驼"]),
    ("哪种金属在室温下是液态？", "汞", ["铁", "锡", "铅"]),
    ("足球场上每队有多少名球员？", "11", ["9", "10", "12"]),
    ("“北”的反方向是什么？", "南", ["东", "西", "上"]),
    ("谚语说哪种水果能让医生远离？", "苹果", ["香蕉", "梨", "葡萄"]),
    ("三轮车有几个轮子？", "3", ["2", "4", "1"]),
    ("哪种花色形状像心形？", "红桃", ["黑桃", "梅花", "方块"]),
    ("标准大气压下水在摄氏多少度沸腾？", "100", ["90", "80", "120"]),
    ("哪个月份天数最少？", "二月", ["四月", "六月", "十一月"]),
    ("刚出生的猫叫什么？", "小猫", ["小狗", "幼崽", "小马驹"]),
    ("彩虹有几种颜色？", "7", ["5", "6", "8"]),
]


def _math(rng: random.Random) -> tuple[str, str, list[str]]:
    kind = rng.choice(["+", "-", "x"])
    if kind == "+":
        a, b = rng.randint(3, 40), rng.randint(3, 40)
        ans = a + b
    elif kind == "-":
        a, b = rng.randint(20, 60), rng.randint(2, 19)
        ans = a - b
    else:
        a, b = rng.randint(2, 9), rng.randint(2, 9)
        ans = a * b
    wrong: set[int] = set()
    while len(wrong) < 3:
        w = ans + rng.choice([-10, -2, -1, 1, 2, 10])
        if w != ans and w >= 0:
            wrong.add(w)
    return f"{a} {kind} {b} 等于多少？", str(ans), [str(w) for w in wrong]


def decoy_task(rng: random.Random) -> dict:
    """A tap-to-answer question. The answer does not matter to the game."""
    if rng.random() < 0.5:
        q, right, wrong = _math(rng)
    else:
        q, right, wrong = rng.choice(TRIVIA)
    options = [right, *wrong]
    rng.shuffle(options)
    return {
        "kind": "decoy",
        "title": "夜晚任务",
        "text": q,
        "options": options,
        "answer": right,
    }
