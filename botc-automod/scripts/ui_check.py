"""用手机视口验证大厅、设置弹窗、夜晚聊天、提名、投票与结算。

Usage: uv run python scripts/ui_check.py OUTDIR [BASE_URL] [human]
传入 human 时，第六个浏览器由真人说书人主持并核对发牌。
截图写入 OUTDIR；需要先启动服务（默认 8765）。
"""
import asyncio
import sys

from playwright.async_api import async_playwright

from e2e_helpers import close_feature, close_settings, join_from_list, open_feature

OUT = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8765"
HUMAN = len(sys.argv) > 3 and sys.argv[3] == "human"
EDITION = sys.argv[4] if len(sys.argv) > 4 else "tb"
NAMES = (["Sam"] if HUMAN else []) + ["Emma", "Tommy", "Jess", "Kofi", "Lena"]


async def check_menu_viewport(pg, width, out):
    """真实打开扇形菜单，检查每个入口都在视口内并截图。"""
    await pg.set_viewport_size({"width": width, "height": 844})
    await pg.click("#settings-button")
    await pg.wait_for_selector("#settings-fan .fan-item")
    box = await pg.locator("#settings-button").bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, "设置按钮溢出视口"
    overflow = []
    for item in await pg.locator("#settings-fan .fan-item").all():
        b = await item.bounding_box()
        label = (await item.inner_text()).strip()
        if not b or b["x"] < -0.5 or b["x"] + b["width"] > width + 0.5 or b["y"] < 0 or b["y"] + b["height"] > 844:
            overflow.append((label, b))
    await pg.screenshot(path=f"{out}/settings_{width}.png", full_page=True)
    assert not overflow, f"{width}px 视口下设置菜单溢出：{overflow}"
    await close_settings(pg)


async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pages, errors, arcade_requests = [], [], []
        for n in NAMES:
            ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e, n=n: errors.append(f"{n}: {e}"))
            pg.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            pg.on("request", lambda r: arcade_requests.append(r.url) if "arcade.js" in r.url else None)
            await pg.goto(BASE)
            pages.append(pg)
        host = pages[0]
        assert await host.locator("#code, #joincode").count() == 0, "首页不应再出现手动房间码输入框"
        assert await host.locator('.tabs, [data-act="tab"], [data-act="arcade"]').count() == 0, "首页不应再有底部标签或游戏厅入口"
        await host.screenshot(path=f"{OUT}/01_home.png")
        await host.fill("#name", NAMES[0])
        await host.click('[data-act="host"]')
        await host.wait_for_selector(".top .code")
        code = (await host.inner_text(".top .code")).strip()

        # 新交互：320/390 像素都能完整看到扇形菜单，功能页只以弹窗打开。
        await check_menu_viewport(host, 320, OUT)
        await check_menu_viewport(host, 390, OUT)
        await open_feature(host, "host")
        assert "开始对局" in await host.inner_text(".feature-modal"), "主持人菜单没有主持大厅入口"
        await open_feature(host, "host")  # 已打开时不应把设置当成关闭按钮再关一次。
        assert await host.locator(".feature-modal").count() == 1
        await host.keyboard.press("Escape")
        await host.wait_for_selector(".feature-modal", state="detached")
        await open_feature(host, "chat")
        await host.fill("#chat-text", "关闭草稿")
        await host.keyboard.press("Escape")
        await host.wait_for_selector(".feature-modal", state="detached")
        await open_feature(host, "chat")
        await host.click(".feature-head h2")
        assert await host.locator(".feature-modal").count() == 1, "点击功能页内容被误当成遮罩关闭"
        await host.locator(".feature-backdrop").click(position={"x": 4, "y": 100})
        await host.wait_for_selector(".feature-modal", state="detached")
        await open_feature(host, "me")
        await close_feature(host)
        await open_feature(host, "priority")
        await host.wait_for_selector(".feature-modal .priority-grid")
        assert "首夜顺序" in await host.inner_text(".feature-modal")
        await close_feature(host)
        await host.screenshot(path=f"{OUT}/01b_settings_modals.png", full_page=True)

        if HUMAN:
            await host.click('[data-act="pref"][data-k="mode"][data-v="human"]')
            await host.wait_for_timeout(300)
        await host.wait_for_selector(f'[data-act="pref"][data-k="edition"][data-v="{EDITION}"]')
        await host.click(f'[data-act="pref"][data-k="edition"][data-v="{EDITION}"]')
        await host.wait_for_timeout(300)
        for pg, n in zip(pages[1:], NAMES[1:]):
            await join_from_list(pg, code, name=n)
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
        night_chat_checked = False
        for _ in range(90):
            all_day = True
            for i, pg in enumerate(pages):
                if not await pg.locator(".night").count():
                    continue
                all_day = False
                picks = pg.locator('[data-act="pick"]')
                # 第 1 夜先认身份；顶栏和设置仍可用，角色与聊天都能从弹窗打开。
                if await pg.locator('[data-act="roleseen"]').count():
                    await pg.click('[data-act="roleseen"]')
                    await pg.wait_for_selector(".nightrole")
                    if not night_chat_checked:
                        assert await pg.locator("#settings-button").is_visible(), "夜晚顶栏没有设置按钮"
                        await open_feature(pg, "me")
                        assert await pg.locator(".nightrole").count(), "夜晚打开角色弹窗时失去了身份提示"
                        await close_feature(pg)
                        await pg.locator('.night-shortcuts [data-act="feature"][data-v="chat"]').click()
                        await pg.wait_for_selector(".feature-modal #chat-text")
                        message = f"夜晚群聊验收-{code}"
                        await pg.fill("#chat-text", message)
                        await pg.click('[data-act="sendchat"]')
                        await pg.wait_for_function(
                            "text => (S.chat || []).some(m => m.text === text && !m.to)",
                            arg=message)
                        assert message in await pg.inner_text(".feature-modal #msgs")
                        await pg.screenshot(path=f"{OUT}/03b_night_chat.png", full_page=True)
                        await close_feature(pg)
                        night_chat_checked = True
                elif await pg.locator('[data-act="narrationdone"].primary').count():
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
        assert night_chat_checked, "没有在夜晚完成群聊验收"
        if HUMAN:
            await pages[0].screenshot(path=f"{OUT}/h4_day_grimoire.png", full_page=True)
            assert not arcade_requests, f"仍加载了游戏厅脚本：{arcade_requests}"
            print("page errors:", errors or "none")
            await b.close()
            return

        # 主页面默认城镇；「我」和「聊天」都是设置弹窗。
        await pages[2].screenshot(path=f"{OUT}/06_day_me.png", full_page=True)
        await open_feature(pages[0], "me")
        await pages[0].wait_for_timeout(300)
        await pages[0].screenshot(path=f"{OUT}/06e_emma_me.png", full_page=True)
        print("annoy button on Emma's Me popup:", await pages[0].locator('button.egg[data-act="annoy"]').count())
        await open_feature(pages[0], "chat")
        print("phone settings on the chat popup:", await pages[0].locator('[data-act="feel"]').count())
        await close_feature(pages[0])

        # 惊吓按服务端安排的真实时间出现，不再修改前端内部计时器。
        print("scares planned today:", [await pg.evaluate("S.me.scares.filter(s => s.kind === 'screen').length") for pg in pages])
        scared_page = None
        for _ in range(240):
            for pg in pages:
                if await pg.locator("#scare").count():
                    scared_page = pg
                    break
            if scared_page:
                break
            await asyncio.sleep(0.5)
        assert scared_page is not None, "等待 120 秒仍未出现计划中的屏幕惊吓"
        await scared_page.screenshot(path=f"{OUT}/06s_jess_scare.png")
        await scared_page.locator("#scare").click(position={"x": 10, "y": 10})
        await scared_page.wait_for_selector("#scare", state="detached", timeout=5000)
        # 配音机制属于内部状态检查；页面交互仍全部通过真实按钮完成。
        await pages[1].evaluate("unlockAudio(); pipeSound()")
        print("scare shown and dismissed; pipe audio mechanism invoked on Tommy")

        # 游戏厅已退役：只检查入口与脚本请求都不存在。
        assert await pages[4].locator('[data-act="arcade"], #arc-stage, .arc-card').count() == 0
        assert not arcade_requests, f"仍加载了游戏厅脚本：{arcade_requests}"
        await pages[2].screenshot(path=f"{OUT}/07_day_town.png", full_page=True)
        act = pages[2].locator('[data-act="dayact"]')
        if await act.count():
            await act.first.click()
            await pages[2].wait_for_timeout(500)
            await open_feature(pages[2], "log")
            print("day action logged:", (await pages[2].inner_text(".feature-modal .log li")).replace("\n", " ")[:120])
            await close_feature(pages[2])
        # 新版白天逐人询问：只让当前被问到的玩家通过地图和确认按钮作答。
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
                    await pages[idx].locator(f'[data-act="player"][data-pid="{target}"]').click()
                    await pages[idx].click('[data-act="nominate-ok"]')
                    nominated = True
                else:
                    await pages[idx].click('[data-act="pass"]')
            elif s["game"]["phase"] == "defense":
                await open_feature(host, "host")
                await host.locator('.feature-modal [data-act="advance"]').click()
                await close_feature(host)
            await host.wait_for_timeout(250)
        await open_feature(host, "host")
        await host.screenshot(path=f"{OUT}/08_host_panel.png", full_page=True)
        await close_feature(host)
        await host.wait_for_timeout(500)
        await pages[3].screenshot(path=f"{OUT}/09_vote.png", full_page=True)
        await pages[4].wait_for_timeout(300)
        await pages[4].screenshot(path=f"{OUT}/09l_lena_vote.png", full_page=True)
        # 两票处决、一票弃权，随后查看座位上的投票标记。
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
        elif await pages[3].locator(".winner, [data-act='home']").count():
            # 被处决者可能是恶魔，真实规则会立即结束对局并收起游戏顶栏。
            await pages[3].screenshot(path=f"{OUT}/10_log.png", full_page=True)
            print("投票处决了恶魔，对局按规则结束")
        else:
            await open_feature(pages[3], "log")
            await pages[3].screenshot(path=f"{OUT}/10_log.png", full_page=True)
        assert not arcade_requests, f"仍加载了游戏厅脚本：{arcade_requests}"
        print("page errors:", errors or "none")
        await b.close()


asyncio.run(main())
