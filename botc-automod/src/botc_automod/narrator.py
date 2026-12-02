"""Morning stories for the narrator: a twisted tale of how each victim died.

The story contains no secret. The only true facts are the names of the
players who died. Every other name in it is picked at random from the
living players, with its own random source, so a name in a story never
says anything about a character or a team. Players are "they" throughout.

中文说明：清晨旁白由模板随机拼成，除当晚死者姓名外不含任何真实信息；
其余名字均从存活玩家中随机抽取，与角色、阵营无关。玩家一律用名字指代。
"""

from __future__ import annotations

import random

_rng = random.SystemRandom()

OPENINGS = [
    "大雪落在鸦木崖镇，钟楼敲响了三下。",
    "冰冷的雾气从河上漫来，吞没了镇上每一盏灯笼。",
    "月亮躲到钟楼后面，仿佛不愿再看下去。",
    "不知何处传来一声犬吠，随后，戛然而止。",
    "风把鸦木崖镇的百叶窗一扇接一扇地吹得作响。",
    "小镇沉睡了。嗯，至少大部分人睡了。",
]

# {w1} 和 {w2} 是两名随机存活玩家；{h} 是一名随机存活玩家（干扰项）。
SETUPS = [
    "{w1}睡不着，便踏着雪出门去找{w2}。",
    "{w1}和{w2}正从酒馆走回家，一路争论着芜菁的价钱。",
    "{w1}悄悄溜出门，去还{w2}三年前借出的那本书。",
    "{w1}出门寻找走丢的猫，{w2}提着一盏灯笼跟了过来。",
    "{w1}在半夜叫醒了{w2}，断定自己听到了屋顶上的脚步声。",
    "{w1}和{w2}约好在井边见面，分享一个秘密。",
]

HERRINGS = [
    "路上，两人听到{h}家传来一声毛骨悚然的尖叫。他们冲进去，发现不过是{h}把薄饼煎糊了。",
    "他们路过{h}的地窖，看见一团诡异的绿光。原来只是{h}在煮一锅十分可疑的汤。",
    "一道影子掠过广场。是{h}穿着睡衣，在追一只跑掉的鹅。",
    "他们听到{h}的屋后有挖土的声音。{h}说自己在种芜菁。在半夜。在雪地里。",
    "{h}的窗里传出刺耳的怪声。{h}又在练小提琴，依旧难听。",
    "他们发现{h}一动不动地站在墓地里。{h}说自己在数星星。",
    "{h}的厨房里有人在磨刀。{h}说是用来切奶酪的。没人问是哪种奶酪。",
    "{h}的房门大开，屋里空无一人，可水壶还温着。",
]

DEATHS = [
    "但出门时，他们看见雪地上有几点血迹。循着血迹找到{v}，只见{v}站起身，低声说了句“是……”，便当场倒地而亡。",
    "随后教堂的钟自行响了一声。他们抬头，看见{v}吊在钟绳上，冷得像雪。",
    "随后他们发现{v}瘫倒在井边，脸上满是惊愕，再没有半点生气。",
    "在林边，他们找到{v}的灯笼，还亮着。再往前一点，他们找到了{v}。不再亮着，也不再有任何气息。",
    "接着一扇门吱呀作响。{v}走出来，脸色惨白，说了句“我不太舒服”，便脸朝下倒在雪里，死了。",
    "在钟楼旁，他们发现{v}躺在一圈整齐的黑色羽毛中。{v}再也不会站起来了。",
    "他们敲了敲{v}的门。门开了。{v}坐在桌前，晚餐一口未动，双眼圆睁，死得透透的。",
    "镇广场上一小片雪化了。下面躺着{v}，昨天已见过此生最后一次日出。",
]

MORE_DEATHS = [
    "而这还不算完。",
    "但这个夜晚还没有放过鸦木崖镇。",
    "还没等有人惊叫，更糟的消息就传来了。",
]

QUIET = [
    "他们搜遍了全镇，敲开每一扇门，每一扇门都开了。所有人都还活着。暂时如此。",
    "他们等一声尖叫，却始终没等到。昨夜无人死亡。某个角落里，有人正失望着呢。",
    "黎明时，他们数遍了广场上的每一张脸，一个不少。看来，恶魔今晚赖床了。",
]

FIRST_NIGHT = [
    "陌生人来到了鸦木崖镇，恶魔就混迹其中。",
    "今天，鸦木崖镇来了些新面孔。其中一个，并不是看上去的那样。",
    "今夜是第一个夜晚。恶魔才刚刚安顿下来。",
]

FIRST_NIGHT_ENDS = [
    "这第一个夜晚无人死亡。恶魔不过是在熟悉邻居罢了。",
    "天亮时，所有人都活着。每个人也都在隐瞒着什么。",
    "无人死亡。但如今人人都有嫌疑。",
]

CLOSINGS = [
    "太阳升起了。镇上有人清楚地知道发生了什么。",
    "醒醒吧，鸦木崖镇。凶手就在你们中间。",
    "天亮了。那么：是谁干的？",
    "钟声为新的一天敲响。看好你身边的朋友。",
]


# Jo Jo 的中秋聚会：在 Ames 的公寓里，一个阴冷多雨的秋夜，月亮躲在雨云之后。
# 专名 Jo Jo / Ames 保留原文。
JOJO_OPENINGS = [
    "雨点敲打着 Jo Jo 在 Ames 的公寓窗户，满月躲在云后，生着闷气。",
    "那是 Ames 一个又冷又湿的中秋夜。Jo Jo 阳台上的纸灯笼滴着水，轻轻摇晃。",
    "林肯大道上，一辆 CyRide 公交车嘶嘶地驶过水洼。Jo Jo 的公寓里，月饼正等着被切开。",
    "Jo Jo 公寓里的暖气片哐当响了两声，便罢工了。雨却丝毫没有要停的意思。",
    "湿叶子贴在每扇窗上。Ames 城外的玉米地一片漆黑，月亮迟迟不肯露面。",
    "Jo Jo 点亮一盏灯笼，雨把它浇灭。Jo Jo 又点了一次。就是这样的夜晚。",
]

JOJO_SETUPS = [
    "{w1}在 Jo Jo 的沙发上睡不着，便拉着{w2}去厨房，想再偷一块月饼。",
    "{w1}和{w2}走到阳台上，盼着云散开，好看看月亮。",
    "{w1}拽着{w2}下楼去洗衣房，因为有人把一件装着手机的湿外套扔进了烘干机。",
    "{w1}和{w2}冒雨跑向林肯大道上的 Hy-Vee，因为 Jo Jo 的茶喝完了。",
    "{w1}叫醒{w2}，说咸蛋黄月饼不见了。全都不见了。",
    "{w1}和{w2}抬着最后一盏纸灯笼下楼，一路争论着嫦娥和玉兔的故事。",
]

JOJO_HERRINGS = [
    "浴室里传来一声惨叫。是{h}，咬开莲蓉月饼，结果咬到一整颗蛋黄。",
    "他们发现{h}站在倾盆大雨的阳台上，对着本该有月亮的云层嚎叫。",
    "{h}拿着一把大刀在厨房里。{h}说是用来切柚子的。可一整晚都没人见过柚子。",
    "烟雾报警器响了。是{h}，试图用 Jo Jo 的烤面包机烤月饼。",
    "他们听到门边花盆里有挖土声。是{h}在埋五仁月饼，省得有人不得不吃。",
    "{h}独自站在停车场，浑身湿透，举着一盏兔子灯笼。{h}说自己在等车。",
    "{h}在楼梯间压低声音打电话。等人走近，{h}便挂断，说是妈妈打来的。",
    "公寓里每盏灯都在闪。黑暗中，他们看见{h}扶着配电箱的门，微笑着。",
]

JOJO_DEATHS = [
    "但回来时，他们在门边踩到什么湿滑的东西。不是雨水。是{v}，脸朝下趴在 Jo Jo 的门垫上，死得透透的。",
    "随后，一盏灯笼独自飘过窗前。阳台下的水洼里躺着{v}，雨还在落在{v}身上。",
    "在厨房，他们发现{v}坐在桌前，手里拿着半块月饼，冷得像爱荷华的雨。那已是{v}吃的最后一块。",
    "烘干机停了。他们打开一看，还好{v}不在里面。{v}在机器后面，已经没有了呼吸。",
    "外面被淹的人行道上，一盏纸灯笼绕着{v}打转。{v}今年见不到月亮了，以后也见不到了。",
    "云散开了一瞬。月光下，他们看见{v}横躺在台阶上，像月上的玉兔一样一动不动。",
    "他们发现{v}躺在 Jo Jo 的沙发上，裹着毯子，睁着眼盯着吊扇。吊扇还在转，{v}却不动了。",
    "楼梯间底部，闪烁的出口标志下躺着{v}。{v}的伞还撑开着，却没能帮上忙。",
]

JOJO_MORE_DEATHS = [
    "而这场雨还没打算放过 Jo Jo 的聚会。",
    "但还没等有人拨打 911，又有事发生了。",
    "接着，Jo Jo 在另一个房间尖叫起来。",
]

JOJO_QUIET = [
    "他们搜遍了 Jo Jo 公寓的每个房间。所有人都活着，湿漉漉，脾气不太好。暂时如此。",
    "他们等一声尖叫，却只听到雨声。无人死亡。月饼可就没这么走运了。",
    "黎明时，他们数遍了 Jo Jo 聚会上的每位客人，一个不少。看来恶魔也讨厌这场雨。",
]

JOJO_FIRST_NIGHT = [
    "Jo Jo 请大家来家里过中秋节。其中一位客人是恶魔。",
    "客人们带着湿鞋、月饼和秘密来到 Jo Jo 的公寓。主要是秘密。",
    "今夜是聚会的第一个夜晚。有人可不是冲着月饼来的。",
]

JOJO_FIRST_NIGHT_ENDS = [
    "这第一个夜晚无人死亡。恶魔不过是在挑自己最爱的月饼。",
    "天亮时，所有人都活着。每个人也都有十足的理由待在厨房。",
    "无人死亡。但 Jo Jo 的聚会上，没人能置身嫌疑之外。",
]

JOJO_CLOSINGS = [
    "灰白的晨光漫过 Ames。这场聚会上，有人清楚地知道发生了什么。",
    "雨还在下。Jo Jo 的客人里有个凶手。",
    "Ames 的天亮了。那么：是谁干的？",
    "Jo Jo 烧上了水。看好你的朋友，更要看好你的月饼。",
]

THEMES = {
    "default": {"name": "渡鸦林", "openings": OPENINGS, "setups": SETUPS, "herrings": HERRINGS,
                "deaths": DEATHS, "more_deaths": MORE_DEATHS, "quiet": QUIET, "first_night": FIRST_NIGHT,
                "first_night_ends": FIRST_NIGHT_ENDS, "closings": CLOSINGS},
    "jojo": {"name": "Jo Jo 的中秋之夜", "openings": JOJO_OPENINGS, "setups": JOJO_SETUPS,
             "herrings": JOJO_HERRINGS, "deaths": JOJO_DEATHS, "more_deaths": JOJO_MORE_DEATHS,
             "quiet": JOJO_QUIET, "first_night": JOJO_FIRST_NIGHT, "first_night_ends": JOJO_FIRST_NIGHT_ENDS,
             "closings": JOJO_CLOSINGS},
}


def story(deaths: list[str], living: list[str], night: int, theme: str = "default") -> list[str]:
    """Paragraphs for the narrator to read aloud. `deaths` are tonight's victims."""
    t = THEMES.get(theme, THEMES["default"])
    pool = [n for n in living if n not in deaths] or list(living) or ["一位陌生人"]
    decks: dict[str, list[str]] = {}

    def draw(kind: str) -> str:
        """A random line; no line comes twice in one story."""
        deck = decks.setdefault(kind, [])
        if not deck:
            deck.extend(_rng.sample(t[kind], len(t[kind])))
        return deck.pop()

    def scene() -> list[str]:
        w1, w2, h = (_rng.sample(pool, 3) if len(pool) >= 3 else [_rng.choice(pool) for _ in range(3)])
        return [draw("setups").format(w1=w1, w2=w2), draw("herrings").format(h=h)]

    out = [draw("openings")]
    if not deaths:
        if night <= 1:
            out += [draw("first_night"), *scene(), draw("first_night_ends")]
        else:
            out += [*scene(), draw("quiet")]
    for i, v in enumerate(deaths):
        if i:
            out.append(draw("more_deaths"))
        out += [*scene(), draw("deaths").format(v=v)]
    out.append(draw("closings"))
    return out
