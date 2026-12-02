"""Browser check: reload and rejoin in the lobby, and rejoin with host approval in a game.

The three checks look for what the page actually says now. They used to look for English
strings ("Leave my seat", "Asking to rejoin", "Night 1") left over from before the UI was
translated, so every one of them printed False while the feature worked - and because
nothing was ever asserted, the script still exited 0. A check that cannot fail is worse
than no check.

Usage: uv run python scripts/rejoin_check.py OUTDIR [BASE_URL]
"""
import asyncio
import sys

from playwright.async_api import async_playwright

OUT = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8777"
NAMES = ["Hana", "Ivo", "Jess", "Kofi", "Lena"]
SEATED = "离开我的座位"          # 大厅里「已入座」才会出现的按钮
ASKING = "正在申请重新加入"       # 清掉存储后重新加入，等主持人点头的那一屏
NIGHT = "第1夜"                  # 夜里顶栏的阶段标签


async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pages, errors = [], []
        for n in NAMES:
            ctx = await b.new_context(viewport={"width": 390, "height": 844})
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e, n=n: errors.append(f"{n}: {e}"))
            pg.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await pg.goto(BASE)
            pages.append(pg)
        host, jess = pages[0], pages[2]
        bad = []
        await host.fill("#name", "Hana")
        await host.click('[data-act="host"]')
        await host.wait_for_selector(".top .code")
        code = (await host.inner_text(".top .code")).strip()
        for pg, n in zip(pages[1:], NAMES[1:]):
            await pg.fill("#name", n)
            await pg.fill("#code", code)
            await pg.click('[data-act="joincode"]')
            await pg.wait_for_selector(".map")
        for _ in range(3):
            await host.click('[data-act="seats"][data-d="-1"]')
            await host.wait_for_timeout(250)
        for i, pg in enumerate(pages):
            await pg.click(f'.seat.empty[data-seat="{i}"]')
            await pg.wait_for_timeout(200)
        await host.screenshot(path=f"{OUT}/r1_lobby_options.png", full_page=True)

        # 1. A plain reload keeps the player in the lobby.
        await jess.reload()
        await jess.wait_for_selector(".map")
        ok = SEATED in await jess.inner_text("#app")
        print("reload keeps session:", ok)
        if not ok:
            bad.append("刷新之后 Jess 不在座位上了")

        # 2. Lost storage: join again with the same name, get the same seat back.
        await jess.evaluate("localStorage.clear()")
        await jess.reload()
        await jess.fill("#name", "jess")
        await jess.fill("#code", code)
        await jess.click('[data-act="joincode"]')
        await jess.wait_for_selector(".map")
        await jess.wait_for_timeout(300)
        ok = SEATED in await jess.inner_text("#app")
        print("lobby rejoin keeps seat:", ok)
        if not ok:
            bad.append("清掉 localStorage 再用同一个名字加入，没拿回原来的座位")

        # 3. In a game: rejoin needs the host.
        await host.click('[data-act="start"]')
        await host.wait_for_selector(".night")
        await jess.evaluate("localStorage.clear()")
        await jess.reload()
        await jess.fill("#name", "Jess")
        await jess.fill("#code", code)
        await jess.click('[data-act="joincode"]')
        await jess.wait_for_timeout(1500)
        ok = ASKING in await jess.inner_text("#app")
        print("waiting screen:", ok)
        if not ok:
            bad.append("对局中重新加入没有进入「等主持人同意」那一屏")
        await host.wait_for_selector('[data-act="rejoin"][data-v="1"]')
        await host.screenshot(path=f"{OUT}/r2_host_approval.png")
        await host.click('[data-act="rejoin"][data-v="1"]')
        await jess.wait_for_selector(".top .code", timeout=10000)
        await jess.wait_for_timeout(500)
        await jess.screenshot(path=f"{OUT}/r3_back_in_game.png")
        ok = NIGHT in await jess.inner_text("#app")
        print("back in game:", ok)
        if not ok:
            bad.append("主持人同意之后 Jess 没有回到对局里")
        print("page errors:", errors or "none")
        bad += [f"page error: {e}" for e in errors]
        await b.close()
        if bad:
            print("失败：")
            for x in bad:
                print("  -", x)
            sys.exit(1)
        print("OK  刷新不丢座位；清掉存储同名加入拿回座位；对局中重新加入要主持人点头，然后真的回去了。")


asyncio.run(main())
