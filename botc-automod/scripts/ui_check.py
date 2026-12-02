"""Drive 5 phone-sized browsers through lobby, night 1, a nomination and a vote.

Usage: uv run python scripts/ui_check.py OUTDIR [BASE_URL] [human]
With "human", a 6th browser is a human storyteller who checks the deal and
approves the night results.
Screenshots go to OUTDIR. Needs a running server (default port 8765).
"""
import asyncio
import sys

from playwright.async_api import async_playwright

OUT = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8765"
HUMAN = len(sys.argv) > 3 and sys.argv[3] == "human"
EDITION = sys.argv[4] if len(sys.argv) > 4 else "tb"
NAMES = (["Sam"] if HUMAN else []) + ["Emma", "Tommy", "Jess", "Kofi", "Lena"]


async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pages, errors = [], []
        for n in NAMES:
            ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e, n=n: errors.append(f"{n}: {e}"))
            pg.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await pg.goto(BASE)
            pages.append(pg)
        host = pages[0]
        await host.screenshot(path=f"{OUT}/01_home.png")
        await host.fill("#name", NAMES[0])
        await host.click('[data-act="host"]')
        await host.wait_for_selector(".top .code")
        code = (await host.inner_text(".top .code")).strip()
        if HUMAN:
            await host.click('[data-act="pref"][data-k="mode"][data-v="human"]')
            await host.wait_for_timeout(300)
        await host.wait_for_selector(f'[data-act="pref"][data-k="edition"][data-v="{EDITION}"]')
        await host.click(f'[data-act="pref"][data-k="edition"][data-v="{EDITION}"]')
        await host.wait_for_timeout(300)
        for pg, n in zip(pages[1:], NAMES[1:]):
            await pg.fill("#name", n)
            await pg.fill("#code", code)
            await pg.click('[data-act="joincode"]')
            await pg.wait_for_selector(".map")
        for _ in range(3):
            await host.click('[data-act="seats"][data-d="-1"]')
            await host.wait_for_timeout(250)
        players = pages[1:] if HUMAN else pages
        for i, pg in enumerate(players):
            await pg.click(f'.seat.empty[data-seat="{i}"]')
            await pg.wait_for_timeout(200)
            await pg.click('[data-act="pref"][data-k="team"][data-v="%s"]' % ("evil" if i == 1 else "good"))
            await pg.wait_for_timeout(200)
        await host.wait_for_timeout(400)
        await host.click('[data-act="toggle"][data-k="show_votes"][data-v="1"]')
        await host.wait_for_timeout(300)
        await host.click('[data-act="toggle"][data-k="scares"][data-v="3"]')
        await host.wait_for_timeout(300)
        print("pipe goes to (default):", await host.inner_text('[data-act="pipetarget"].sel'))
        await host.locator('[data-act="pipetarget"]').first.scroll_into_view_if_needed()
        await host.screenshot(path=f"{OUT}/02s_scare_options.png")
        await host.screenshot(path=f"{OUT}/02_lobby_host.png", full_page=True)
        await host.click('[data-act="start"]')
        if HUMAN:
            await host.wait_for_selector('[data-act="begin"]')
            await host.wait_for_timeout(500)
            await host.screenshot(path=f"{OUT}/h1_setup_grimoire.png", full_page=True)
            await pages[1].screenshot(path=f"{OUT}/h2_player_waiting.png")
            await host.click('[data-act="begin"]')
            host = pages[1]
        await host.wait_for_selector(".night")
        await host.wait_for_timeout(300)
        await host.screenshot(path=f"{OUT}/03_night.png")
        shot_choose = False
        for _ in range(90):
            all_day = True
            for i, pg in enumerate(pages):
                if not await pg.locator(".night").count():
                    continue
                all_day = False
                picks = pg.locator('[data-act="pick"]')
                # 第 1 夜先认身份，这一步不过去，后面的夜晚任务一个都不会出现。
                # （这条分支是这个脚本唯一落后于游戏的地方：身份卡是后来加的。）
                if await pg.locator('[data-act="roleseen"]').count():
                    await pg.click('[data-act="roleseen"]')
                elif await pg.locator('[data-act="narrationdone"].primary').count():   # this phone is the narrator
                    await pg.screenshot(path=f"{OUT}/05b_dawn_narrator.png", full_page=True)
                    listener = pages[(i + 1) % len(pages)]
                    await listener.screenshot(path=f"{OUT}/05c_dawn_listener.png")
                    await pg.click('[data-act="narrationdone"].primary')
                elif await picks.count():
                    if not shot_choose:
                        await pg.screenshot(path=f"{OUT}/04_night_choose.png")
                        shot_choose = True
                    await picks.nth(0).click()
                    if "/2" in await pg.inner_text(".night"):
                        await picks.nth(1).click()
                    await pg.click('[data-act="submit"]')
                elif await pg.locator('[data-act="submitchar"]').count():
                    await pg.screenshot(path=f"{OUT}/04b_night_character.png")
                    await pg.click('[data-act="submitchar"]')
                elif await pg.locator('[data-act="submitpc"]').count():
                    await pg.screenshot(path=f"{OUT}/04c_night_player_character.png")
                    await pg.click('[data-act="submitpc"]')
                elif await pg.locator('[data-act="decoy"]').count():
                    await pg.locator('[data-act="decoy"]').nth(0).click()
                elif await pg.locator('[data-act="ack"]').count():
                    await pg.screenshot(path=f"{OUT}/05_night_info_{NAMES[i]}.png")
                    await pg.click('[data-act="ack"]')
            reviewing = HUMAN and await pages[0].locator('[data-act="sendpending"]').count()
            if reviewing:
                await pages[0].wait_for_timeout(300)
                await pages[0].screenshot(path=f"{OUT}/h3_review.png", full_page=True)
                await pages[0].click('[data-act="sendpending"]')
            if all_day and not reviewing:
                break
            await asyncio.sleep(1)
        if HUMAN:
            await pages[0].screenshot(path=f"{OUT}/h4_day_grimoire.png", full_page=True)
            print("page errors:", errors or "none")
            await b.close()
            return
        await pages[2].screenshot(path=f"{OUT}/06_day_me.png", full_page=True)
        await pages[0].click('[data-act="tab"][data-v="me"]')
        await pages[0].wait_for_timeout(300)
        await pages[0].screenshot(path=f"{OUT}/06e_emma_me.png", full_page=True)
        print("annoy button on Emma's Me tab:", await pages[0].locator('button.egg[data-act="annoy"]').count())
        await pages[0].click('[data-act="tab"][data-v="chat"]')
        print("phone settings on the chat tab:", await pages[0].locator('[data-act="feel"]').count())
        await pages[0].click('[data-act="tab"][data-v="me"]')
        # Jump scares (high): every player has one planned today. Make Jess's due now.
        print("scares planned today:", [await pg.evaluate("S.me.scares.filter(s => s.kind === 'screen').length") for pg in pages])
        jess = pages[2]
        await jess.evaluate("scared.due.forEach(s => { if (s.kind === 'screen') s.when = 0; })")
        await jess.wait_for_selector("#scare", timeout=4000)
        await jess.wait_for_timeout(300)
        await jess.screenshot(path=f"{OUT}/06s_jess_scare.png")
        await jess.wait_for_selector("#scare", state="detached", timeout=5000)
        await pages[1].evaluate("unlockAudio(); pipeSound(); scareScreen()")
        await pages[1].wait_for_selector("#scare", state="detached", timeout=5000)
        print("scare shown on Jess and gone; pipe played on Tommy")
        lena = pages[4]
        await lena.click('[data-act="tab"][data-v="me"]')
        await lena.click('[data-act="arcade"]')
        await lena.wait_for_selector(".arc-card")
        await lena.screenshot(path=f"{OUT}/06l_arcade_in_game.png", full_page=True)
        await lena.click('[data-arc="play"][data-g="snake"]')
        await lena.keyboard.press("ArrowUp")
        await lena.wait_for_selector(".arc-over .row", timeout=15000)
        print("lena arcade result:", " ".join((await lena.locator(".arc-over").inner_text()).split()))
        await lena.wait_for_timeout(800)
        await pages[2].click('[data-act="tab"][data-v="town"]')
        await pages[2].screenshot(path=f"{OUT}/07_day_town.png", full_page=True)
        act = pages[2].locator('[data-act="dayact"]')
        if await act.count():
            await act.first.click()
            await pages[2].wait_for_timeout(500)
            await pages[2].click('[data-act="tab"][data-v="log"]')
            print("day action logged:", (await pages[2].inner_text(".log li")).replace("\n", " ")[:120])
            await pages[2].click('[data-act="tab"][data-v="town"]')
        await host.click('[data-act="tab"][data-v="host"]')
        # 新版白天逐人询问：只让当前被问到的玩家作答，问完后依次辩护、投票。
        nominated = False
        for _ in range(12):
            s = await host.evaluate("S")
            if s["game"]["phase"] == "vote":
                break
            if s["game"]["phase"] == "nominations":
                asking = s["day"]["asking"]
                idx = None
                for i, pg in enumerate(pages):
                    if await pg.evaluate("S.me.id") == asking:
                        idx = i
                        break
                assert idx is not None, "当前被询问的玩家没有对应浏览器页面"
                if not nominated:
                    target = next(p["id"] for p in s["players"] if p["name"] == "Kofi")
                    await pages[idx].evaluate("target => send({type:'nominate', target})", target)
                    nominated = True
                else:
                    await pages[idx].evaluate("send({type:'pass'})")
            elif s["game"]["phase"] == "defense":
                await host.click('[data-act="advance"]')
            await host.wait_for_timeout(250)
        await host.screenshot(path=f"{OUT}/08_host_panel.png", full_page=True)
        await host.wait_for_timeout(500)
        # Lena stays in the arcade during the game; a bar calls her to the vote.
        await lena.wait_for_selector("#arc-call", timeout=5000)
        print("lena call bar at the vote:", (await lena.inner_text("#arc-call")).replace("\n", " "),
              "| arcade still open:", await lena.locator("#arc-stage").count())
        await lena.screenshot(path=f"{OUT}/09c_lena_call_bar.png")
        await lena.click("#arc-call button")
        for pg in pages:
            if await pg.locator(".night").count():
                continue  # 个别随机牌面可能仍有夜间 overlay，不强行点到底下的 Tab
            await pg.evaluate("ui.tab='town'; render()")
        await pages[3].screenshot(path=f"{OUT}/09_vote.png", full_page=True)
        await pages[4].wait_for_timeout(300)
        print("lena back in the game at the vote:", await pages[4].locator(".vote").count(), "arcade stage:", await pages[4].locator("#arc-stage").count(),
              "bar gone:", await lena.locator("#arc-call").count() == 0)
        await pages[4].screenshot(path=f"{OUT}/09l_lena_vote.png", full_page=True)
        # Two votes to execute and one no, then look at the seats (host option show_votes is on).
        for i, pg in enumerate(pages[:3]):
            if await pg.locator('[data-act="vote"][data-v="1"]').count():
                await pg.click(f'[data-act="vote"][data-v="{0 if i == 2 else 1}"]')
                await pg.wait_for_timeout(200)
        await pages[3].wait_for_timeout(400)
        await pages[3].screenshot(path=f"{OUT}/09b_vote_marks.png", full_page=True)
        print("vote marks on seats:", await pages[3].locator(".seat .vmark").all_inner_texts())
        for pg in pages[3:]:
            if await pg.locator('[data-act="vote"][data-v="1"]').count():
                await pg.click('[data-act="vote"][data-v="1"]')
                await pg.wait_for_timeout(200)
        await pages[3].wait_for_timeout(500)
        if await pages[3].locator(".night").count():
            await pages[3].screenshot(path=f"{OUT}/10_log.png", full_page=True)
            print("投票结束后已自动进入夜晚")
        elif await pages[3].locator('[data-act="tab"][data-v="log"]').count():
            await pages[3].click('[data-act="tab"][data-v="log"]')
            await pages[3].screenshot(path=f"{OUT}/10_log.png", full_page=True)
        else:
            await pages[3].screenshot(path=f"{OUT}/10_log.png", full_page=True)
            print("投票结束后对局已结束")
        print("page errors:", errors or "none")
        await b.close()


asyncio.run(main())
