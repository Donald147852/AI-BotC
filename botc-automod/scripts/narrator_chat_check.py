"""Small talk with the narrator is unlimited, remembered, and never the daily tip.

Checks the split end to end in a browser: there is no daily tip button, several
exchanges still work, a follow-up question is understood (so the history really
reaches the model), and the conversation survives a reload because it lives on
the server. The paginated narrator API must report the complete history without
truncation when the requested page is large enough.

One human plus six agents, so the night passes on its own.

Usage: uv run python scripts/narrator_chat_check.py OUTDIR [BASE_URL]
Needs a running server with a chat model configured. Screenshots go to OUTDIR.
"""
import asyncio
import sys

from playwright.async_api import async_playwright

from e2e_helpers import open_feature

OUT = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
QUESTIONS = ["什么是酒鬼？", "那中毒和醉酒有什么区别？", "我刚才第一个问的是什么？"]


async def do_night(pg, rounds: int = 400) -> bool:
    """Play through whatever the night asks of this player, until the overlay goes away.

    The task shapes differ (pick players, pick a character, a decoy arithmetic question,
    or nothing but an acknowledgement), so this tries each in turn rather than assuming
    one. Two stages of up to night_max (120 s) each, so this waits a good while.
    Returns False if the night outlasted the patience budget.
    """
    for i in range(rounds):
        # 黎明也套在 .night 里（.night.dawn），别把它当成夜晚继续等
        if not await pg.locator(".night").count() or await pg.locator(".night.dawn").count():
            return True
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
            else:                                   # 选角色之类的：先随便选一个再确认
                c = pg.locator(".night .choice button").first
                if await c.count():
                    await c.click()
        await pg.wait_for_timeout(1500)
    await pg.screenshot(path=f"{OUT}/night_stuck.png", full_page=True)
    return False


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
        me = await ctx.new_page()
        errors = []
        me.on("pageerror", lambda e: errors.append(str(e)))
        me.on("dialog", lambda d: asyncio.ensure_future(d.accept()))

        await me.goto(BASE)
        await me.fill("#name", "Emma")
        await me.click('[data-act="host"]')
        await me.wait_for_selector(".top .code")
        await me.click('[data-act="seat"][data-seat="0"]')
        await me.click('[data-act="fillagents"]')            # 6 个 Agent 补满
        await me.click('[data-act="helper"][data-v="2"]')     # 提示说书人：所有人
        await me.wait_for_selector('[data-act="start"]:not([disabled])', timeout=20000)
        await me.click('[data-act="start"]')

        # 夜晚：先认身份，再做完自己的夜间任务；Agent 自己会行动
        await me.wait_for_selector(".night", timeout=30000)
        if not await do_night(me):
            sys.exit("夜晚迟迟不结束，测试没法继续（看看服务器窗口有没有报错）")

        # 黎明：轮到谁说书谁念完。抽到 Agent 的话它自己念，这里等着就行。
        for _ in range(60):
            if await me.locator('[data-act="narrationdone"]').count():
                await me.click('[data-act="narrationdone"]')
                break
            if await me.locator("#settings-button").count():
                break
            await me.wait_for_timeout(1500)

        await me.wait_for_selector("#settings-button", timeout=30000)
        await open_feature(me, "me")
        await me.wait_for_selector("#narrator-q", timeout=15000)

        bad = []
        # 服务端对每名玩家的闲聊有 NARRATOR_GAP=4 秒的间隔（每条都要花一次模型调用）。
        # 上一条答得比 4 秒快时，这一句会被「说书人还在想上一句」挡掉——服务端只回一个
        # toast， narrator-log 一个气泡都不长，于是这里干等满 90 秒超时。这是测试自己的
        # 竞态，不是引擎缺陷（间隔是故意的），所以：先等按钮可用，再等过间隔再点，
        # 没长出来就补点一次。
        for i, q in enumerate(QUESTIONS):
            await me.fill("#narrator-q", q)
            await me.wait_for_selector('[data-act="narrator"]:not([disabled])', timeout=30000)
            await me.wait_for_timeout(4500)
            for attempt in range(4):
                await me.click('[data-act="narrator"]')
                try:
                    await me.wait_for_function(               # 说书人每答一句，气泡多一对
                        "n => document.querySelectorAll('#narrator-log .msg').length >= n",
                        arg=i * 2 + 2, timeout=90000)
                    break
                except TimeoutError:
                    if attempt == 3:
                        raise
                    await me.wait_for_timeout(4500)
            said = (await me.inner_text("#narrator-log .msg:last-child")).strip()
            print(f"  问：{q}\n  答：{said}\n")
            if not said:
                bad.append(f"「{q}」没有得到回答")
            if await me.locator('[data-act="tip"]').count():
                bad.append("说书人聊天卡里仍残留每天一次的提示按钮")

        # 第三句是追问，答上来了才说明历史真的传给了模型
        last = (await me.inner_text("#narrator-log .msg:last-child")).strip()
        if any(w in last for w in ("说不了", "没听懂", "无法回答")):
            bad.append(f"追问「{QUESTIONS[-1]}」没接上：{last}")
        await me.screenshot(path=f"{OUT}/narrator_chat.png", full_page=True)

        await me.reload()                                     # 对话存在服务端，刷新不丢
        await me.wait_for_selector("#settings-button", timeout=20000)
        await open_feature(me, "me")
        await me.wait_for_selector("#narrator-log", timeout=15000)
        if await me.locator("#narrator-log .msg").count() != len(QUESTIONS) * 2:
            bad.append("刷新之后对话不见了")

        # 一页足够装下本次对话时，API 与本地缓存都必须保留完整历史。
        session = await me.evaluate("session.get()")
        response = await me.request.get(
            f"{BASE}/api/games/{session['code']}/narrator",
            params={"token": session["token"], "offset": 0, "limit": 100})
        if response.status != 200:
            bad.append(f"说书人历史接口返回 {response.status}")
        else:
            history = await response.json()
            for field in ("log", "total", "offset", "limit", "has_more"):
                if field not in history:
                    bad.append(f"说书人历史接口缺少 {field} 字段")
            if history.get("total") != len(QUESTIONS) * 2 or len(history.get("log", [])) != len(QUESTIONS) * 2:
                bad.append("说书人历史接口截断了完整对话")
            if history.get("has_more") is not False:
                bad.append("一页足够时 has_more 仍为真")
            state = await me.evaluate("({history: ui.narratorHistory, total: ui.narratorTotal, "
                                      "server: S.me.narrator})")
            if state["total"] != len(QUESTIONS) * 2 or len(state["history"]) != len(QUESTIONS) * 2:
                bad.append("前端没有缓存完整对话")
            if state["server"].get("total") != len(QUESTIONS) * 2 or not state["server"].get("on"):
                bad.append("S.me.narrator 未报告完整历史或未启用")
            if await me.locator('[data-act="narrator-earlier"]').count():
                bad.append("没有更早历史时仍显示加载按钮")

        for e in errors:
            bad.append(f"page error: {e}")
        await b.close()
        if bad:
            print("失败：")
            for x in bad:
                print("  -", x)
            sys.exit(1)
        print(f"OK  闲聊不限次数、记得前文、刷新还在，没有每日提示按钮，历史接口完整。截图在 {OUT}")


asyncio.run(main())
