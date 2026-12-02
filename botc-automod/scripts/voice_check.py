"""配音：该念哪几句、按什么顺序念、什么时候停，以及没有语音时按钮根本不出现。

浏览器里没有语音包，念出来的声音听不到，所以能验的只有机制：念了哪些句子、
顺序对不对、换故事/进白天时停不停。注入一个假的 speechSynthesis 把每次 speak()
记下来，句子的先后就变成了可断言的东西。

夜里主持页是点不到的：.night 浮层盖住了整个标签栏。所以顺序是先进白天验黎明页，
再在白天验主持页。

Usage: uv run python scripts/voice_check.py OUTDIR [BASE_URL]
"""
import asyncio
import sys

from playwright.async_api import async_playwright

OUT = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

# A stand-in for the browser's speech synthesis that records every utterance and ends it
# after DELAY ms - slow enough that the test can catch the line being highlighted, fast
# enough that reading eight lines does not take all day.
#
# speechSynthesis has to be installed with defineProperty: on the Window prototype it is
# an accessor with a getter and no setter, so a plain assignment silently does nothing in
# a non-strict script and every call would land on the real API - which in a headless
# browser has no voices and never fires onend, so the test would hang on the first line.
INIT = """
window.__spoken = [];
window.__cancels = 0;
window.__DELAY = %d;
class FakeUtterance {
  constructor(text) { this.text = text; this.lang = ""; this.voice = null; this.rate = 1;
                      this.onend = null; this.onerror = null; }
}
Object.defineProperty(window, "SpeechSynthesisUtterance",
                      { value: FakeUtterance, configurable: true, writable: true });
Object.defineProperty(window, "speechSynthesis", { configurable: true, writable: true, value: {
  getVoices: () => [{ lang: "en-US", name: "English", localService: true },
                    { lang: "zh-CN", name: "普通话", localService: true },
                    { lang: "zh-TW", name: "國語", localService: false }],
  speak(u) {
    window.__spoken.push({ text: String(u.text), lang: u.lang,
                           voice: u.voice && u.voice.name, rate: u.rate });
    setTimeout(() => u.onend && u.onend(), window.__DELAY);
  },
  cancel() { window.__cancels++; },
  addEventListener() {},
} });
"""
# No speech synthesis at all: the buttons must not be drawn rather than drawn and dead.
# Added after INIT on purpose, so this page starts with a working one and then loses it.
NO_SPEECH = """
Object.defineProperty(window, "SpeechSynthesisUtterance",
                      { value: class { constructor(t) { this.text = t; } }, configurable: true });
Object.defineProperty(window, "speechSynthesis", { value: undefined, configurable: true });
"""

# What an element says, minus the 🔊 buttons inside it, so what the page shows can be
# compared with what was handed to the speech synthesis.


async def spoken(pg) -> list:
    return await pg.evaluate("window.__spoken")


async def cancels(pg) -> int:
    return await pg.evaluate("window.__cancels")


async def texts(pg, selector: str) -> list:
    """What each matching element says, in page order, minus the 🔊 buttons."""
    return await pg.evaluate(
        "sel => [...document.querySelectorAll(sel)].map(node => {"
        "  const c = node.cloneNode(true);"
        "  c.querySelectorAll('.lbl, .say').forEach(x => x.remove());"
        "  return c.textContent.trim(); })", selector)


async def do_night(pg, rounds: int = 400) -> bool:
    """Play through whatever the night asks, until the dawn overlay shows up.

    必须先真的见过夜晚遮罩，才认「直接进了白天」这个信号。开局页（setup/lobby）一样有
    tab，所以原来那个守卫是空的：开始那次点击要是被重渲染吃掉，第一轮就把「还没开局」
    当成「夜已结束」返回，调用方转而去等一个根本不存在的黎明页，白等 30 秒后报一句
    摸不着头脑的 timeout——长得像引擎问题，其实是开局没成功。
    """
    saw_night = False
    missing = 0
    for i in range(rounds):
        if await pg.locator(".night.dawn").count():
            return True
        if not await pg.locator(".night").count():
            if saw_night and await pg.locator('[data-act="tab"]').count():
                return True                                     # 真的过了夜，现在在白天
            missing += 1
            if not saw_night and missing > 30:
                break                    # 40 秒还见不到夜晚遮罩：开局就没成，别硬撑到 400 轮
            await pg.wait_for_timeout(1000)
            continue
        saw_night = True
        if i and i % 25 == 0:
            head = (await pg.inner_text(".night h2")) if await pg.locator(".night h2").count() else "?"
            print(f"  …夜里第 {i * 3 // 2} 秒：{head.strip()}")
        for sel in ('[data-act="roleseen"]', '[data-act="ack"]', '[data-act="decoy"]', '[data-act="none"]'):
            b = pg.locator(sel).first
            if await b.count():
                await b.click()
                break
        else:
            picks = pg.locator('[data-act="pick"]')
            for j in range(await picks.count()):
                await picks.nth(j).click()
                if await pg.locator('[data-act="submit"]:not([disabled])').count():
                    break
            for sel in ('[data-act="submit"]', '[data-act="submitchar"]', '[data-act="submitpc"]'):
                b = pg.locator(f"{sel}:not([disabled])").first
                if await b.count():
                    await b.click()
                    break
            else:
                c = pg.locator(".night .choice button").first
                if await c.count():
                    await c.click()
        await pg.wait_for_timeout(1500)
    await pg.screenshot(path=f"{OUT}/night_stuck.png", full_page=True)
    return False


async def new_game(pg, name: str) -> None:
    """A fresh room with this player as host, so the narrator is always this player."""
    await pg.goto(BASE)
    await pg.fill("#name", name)
    await pg.click('[data-act="host"]')
    await pg.wait_for_selector(".top .code")
    await pg.click('[data-act="seat"][data-seat="0"]')
    await pg.click('[data-act="fillagents"]')
    await pg.wait_for_selector('[data-act="start"]:not([disabled])', timeout=20000)
    # 点完要确认真的开局了：fillagents 会触发重渲染，按钮可能在点击那一瞬间被换掉，
    # 点击就 silently 丢了，页面留在开局页（那里也有 tab），后面全乱。没见到夜晚遮罩
    # 就再点一次。
    for _ in range(3):
        await pg.click('[data-act="start"]')
        try:
            await pg.wait_for_selector(".night", timeout=15000)
            break
        except Exception:
            continue


async def host_script(pg) -> list:
    await pg.click('[data-act="tab"][data-v="host"]')
    await pg.wait_for_selector(".card.read .script li")
    return await pg.evaluate(
        "() => [...document.querySelectorAll('.card.read .script li')].map(li => {"
        "  const c = li.cloneNode(true);"
        "  c.querySelectorAll('.lbl, .say').forEach(x => x.remove());"
        "  return { n: li.dataset.voice, text: c.textContent.trim() }; })")


async def main():
    async with async_playwright() as pw:
        for kw in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
            try:
                b = await pw.chromium.launch(**kw)
                break
            except Exception:
                continue
        else:
            sys.exit("没有可用的浏览器（试过 Edge、Chrome、Playwright 自带的 Chromium）")
        ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        await ctx.add_init_script(INIT % 250)
        me = await ctx.new_page()
        errors = []
        me.on("pageerror", lambda e: errors.append(str(e)))
        me.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
        bad = []

        # ---------- 黎明播报页 ----------
        await new_game(me, "Emma")
        if not await do_night(me):
            sys.exit("夜晚迟迟不结束，测试没法继续")
        await me.wait_for_selector(".night.dawn", timeout=30000)
        head = (await me.inner_text(".night.dawn h2")).strip()
        if head != "你是说书人":
            # 说书人是从 connected 的玩家里抽的，Agent 不开 websocket，所以一定是这个人。
            # 真出现了别的情况，说明这个前提变了，测试不能再装没看见。
            sys.exit(f"黎明页显示的是「{head}」，不是「你是说书人」——说书人的抽取规则可能变了")

        paras = await me.locator(".night.dawn .lines.story p").count()
        if not paras:
            sys.exit("黎明播报页没有故事段落")
        if await me.locator(".night.dawn .lines.story p .say").count() != paras:
            bad.append("故事段落里不是每段都有 🔊")
        if not await me.locator('[data-act="voiceread"][data-what="story"]').count():
            bad.append("没有「朗读故事」按钮")
        # 公告不一定有：第一夜可能无人死亡，而 on_dawn 也可能一句都不加。
        has_facts = await me.locator('[data-act="voiceread"][data-what="facts"]').count()
        announced = await me.locator(".night.dawn h3", has_text="然后宣布").count()
        if announced and not has_facts:
            bad.append("有「然后宣布」却没有「念死亡公告」按钮")
        if has_facts and not announced:
            bad.append("没有「然后宣布」却有「念死亡公告」按钮")
        print(f"黎明播报页：{paras} 段故事，{'有' if announced else '没有'}死亡公告")

        await me.evaluate("window.__spoken = []")
        await me.click('[data-act="voiceread"][data-what="story"]')
        await me.wait_for_function(f"window.__spoken.length >= {paras}", timeout=30000)
        story_said = await spoken(me)
        if len(story_said) != paras:
            bad.append(f"「朗读故事」念了 {len(story_said)} 段，故事有 {paras} 段")
        elif [s["text"] for s in story_said] != await texts(me, ".night.dawn .lines.story p"):
            bad.append("「朗读故事」念的段落和页面上的不一致")
        await me.wait_for_function("!document.querySelector('.speaking')", timeout=10000)

        # 念到一半的样子：高亮在哪一段，一眼要看得出来
        await me.evaluate("window.__spoken = []")
        await me.click('[data-act="voiceread"][data-what="story"]')
        await me.wait_for_selector(".night.dawn .lines.story p.speaking", timeout=15000)
        await me.screenshot(path=f"{OUT}/voice_dawn.png", full_page=True)
        await me.click('[data-act="voicestop"]')
        await me.wait_for_timeout(500)

        # 换个故事：旧的不能接着念
        await me.evaluate("window.__spoken = []")
        await me.locator(".night.dawn .lines.story p .say").first.click()
        await me.wait_for_function("window.__spoken.length >= 1", timeout=10000)
        await me.click('[data-act="newstory"]')
        await me.wait_for_timeout(900)
        if await me.locator(".speaking").count():
            bad.append("换了故事之后朗读没有停")
        if len(await spoken(me)) > 1:
            bad.append("换了故事之后还在念")

        # 结束播报：进白天，声音必须停。重置之后点过一次单行，所以「没多念」是 <= 1。
        await me.evaluate("window.__spoken = []")
        await me.locator(".night.dawn .lines.story p .say").first.click()
        await me.wait_for_function("window.__spoken.length >= 1", timeout=10000)
        await me.click('[data-act="narrationdone"]')
        await me.wait_for_selector('[data-act="tab"]', timeout=30000)
        await me.wait_for_timeout(900)
        if await me.locator(".speaking").count():
            bad.append("播报结束进了白天，朗读没有停")
        if len(await spoken(me)) > 1:
            bad.append("播报结束之后还在念，又念了 " +
                       " | ".join(x["text"][:16] for x in await spoken(me)))

        # ---------- 主持页「照读」 ----------
        lines = await host_script(me)
        if not lines:
            sys.exit("主持页一句台词都没有，测试没法继续")
        print(f"主持页有 {len(lines)} 句台词，最新的一句是：{lines[0]['text'][:40]}")

        if not await me.locator(".card.read .script li .say").count():
            bad.append("照读卡片里没有行内 🔊 按钮")
        if not await me.locator('[data-act="voiceread"][data-what="script"]').count():
            bad.append("照读卡片里没有「朗读全部」按钮")

        # 只念一句：点第一行（最新的一句），只该念它
        await me.evaluate("window.__spoken = []")
        await me.locator(".card.read .script li .say").first.click()
        await me.wait_for_function("window.__spoken.length >= 1", timeout=10000)
        said = await spoken(me)
        if len(said) != 1:
            bad.append(f"点单行 🔊 念了 {len(said)} 句，应该只念 1 句")
        elif lines[0]["text"] != said[0]["text"]:
            bad.append(f"念的不是点的那一行：念了「{said[0]['text'][:30]}」，点是「{lines[0]['text'][:30]}」")
        if said and (said[0]["lang"] != "zh-CN" or said[0]["voice"] != "普通话"):
            bad.append(f"没有用中文音色念：lang={said[0]['lang']!r} voice={said[0]['voice']!r}")
        if not await me.locator(".card.read .script li.speaking").count():
            bad.append("正在念的那一行没有 .speaking 高亮")
        await me.wait_for_function("!document.querySelector('.speaking')", timeout=10000)

        # 朗读全部：按时间正序，也就是显示的倒序
        lines = await host_script(me)
        await me.evaluate("window.__spoken = []")
        await me.click('[data-act="voiceread"][data-what="script"]')
        await me.wait_for_function(f"window.__spoken.length >= {len(lines)}", timeout=30000)
        said = await spoken(me)
        order = [s["text"] for s in said]
        want = [l["text"] for l in reversed(lines)]        # 卡片是最新在上，念是最旧在先
        if order != want:
            bad.append("「朗读全部」的顺序不对：\n    念了 " + " | ".join(x[:14] for x in order) +
                       "\n    应该 " + " | ".join(x[:14] for x in want))

        # 停止：队列清空，不再有新的 speak
        await me.evaluate("window.__spoken = []")
        await me.locator(".card.read .script li .say").first.click()
        await me.wait_for_function("window.__spoken.length >= 1", timeout=10000)
        before = await cancels(me)
        await me.click('[data-act="voicestop"]')
        await me.wait_for_timeout(900)                      # 比一句的 250ms 长得多
        if await cancels(me) <= before:
            bad.append("点了「停止朗读」但没有调用 speechSynthesis.cancel()")
        if await me.locator(".speaking").count():
            bad.append("停止之后高亮还在")
        if len(await spoken(me)) > 1:
            extra = await spoken(me)
            bad.append(f"停止之后还在念，又念了 {len(extra) - 1} 句：" +
                       " | ".join(x["text"][:16] for x in extra))

        # 语速设置要真的传下去
        await me.click('[data-act="tab"][data-v="me"]')
        await me.wait_for_selector('[data-act="rate"]')
        await me.click('[data-act="rate"][data-v="slow"]')
        await me.evaluate("window.__spoken = []")
        await me.click('[data-act="tab"][data-v="host"]')
        await me.locator(".card.read .script li .say").first.click()
        await me.wait_for_function("window.__spoken.length >= 1", timeout=10000)
        said = await spoken(me)
        if said and abs(said[0]["rate"] - 0.85) > 1e-6:
            bad.append(f"选了「慢」，念的时候 rate={said[0]['rate']}")

        # 配音关掉：按钮要消失，不能留一个点了没反应的。开关在「我」页的本机设置里。
        await me.screenshot(path=f"{OUT}/voice_host.png", full_page=True)
        await me.click('[data-act="tab"][data-v="me"]')
        await me.click('[data-act="feel"][data-k="voice"][data-v="0"]')
        await me.click('[data-act="tab"][data-v="host"]')
        await me.wait_for_function("!document.querySelector('.card.read .script li .say')", timeout=10000)
        if await me.locator('[data-act="voiceread"]').count():
            bad.append("配音关掉之后「朗读全部」还在")
        await me.screenshot(path=f"{OUT}/voice_off.png", full_page=True)
        # 再打开，按钮要回来
        await me.click('[data-act="tab"][data-v="me"]')
        await me.click('[data-act="feel"][data-k="voice"][data-v="1"]')
        await me.click('[data-act="tab"][data-v="host"]')
        await me.wait_for_selector(".card.read .script li .say", timeout=10000)

        # ---------- 没有语音的浏览器 ----------
        # 刷新时挂上第二个 init script：这个页面本来有语音，然后失去它。
        await me.add_init_script(NO_SPEECH)
        await me.reload()
        await me.wait_for_selector('[data-act="tab"]', timeout=20000)
        await host_script(me)
        if await me.locator(".card.read .script li .say").count():
            bad.append("没有语音的浏览器里还是画出了行内 🔊")
        if await me.locator('[data-act="voiceread"]').count():
            bad.append("没有语音的浏览器里还是画出了「朗读全部」")
        await me.click('[data-act="tab"][data-v="me"]')
        if await me.locator('[data-act="rate"]').count():
            bad.append("没有语音的浏览器里还是画出了语速设置")
        if await me.locator('[data-act="feel"][data-k="voice"]').count():
            bad.append("没有语音的浏览器里还是画出了配音开关")
        await me.screenshot(path=f"{OUT}/voice_none.png", full_page=True)

        for e in errors:
            bad.append(f"page error: {e}")
        await b.close()
        if bad:
            print("失败：")
            for x in bad:
                print("  -", x)
            sys.exit(1)
        print("OK  主持页和黎明播报页都能念；顺序是时间正序；换故事、结束播报、点停止都会停；"
              "没有语音时按钮不出现。截图在 " + OUT)


if __name__ == "__main__":
    asyncio.run(main())
