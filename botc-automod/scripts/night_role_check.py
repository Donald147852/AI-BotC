"""Night 1 must tell a player who they are, even with nothing to do.

Before the fix the night screen was a full-page overlay over the tabs, so a
player whose only night task was a decoy saw "夜晚任务: 37 - 5 = ?" and had no
way to learn their character until dawn. Checks both halves of the fix: the
night-1 identity card, and the role line that stays on screen every night.

Usage: uv run python scripts/night_role_check.py OUTDIR [BASE_URL]
Needs a running server. Screenshots go to OUTDIR.
"""
import asyncio
import sys

from playwright.async_api import async_playwright

OUT = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
NAMES = ["Emma", "Tommy", "Jess", "Kofi", "Lena", "Pip", "Ruth"]


async def main():
    async with async_playwright() as pw:
        # The bundled Chromium is a separate download; Edge is already on Windows.
        for kw in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
            try:
                b = await pw.chromium.launch(**kw)
                break
            except Exception:
                continue
        else:
            sys.exit("没有可用的浏览器（试过 Edge、Chrome、Playwright 自带的 Chromium）")
        pages, errors = [], []
        for n in NAMES:
            ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e, n=n: errors.append(f"{n}: {e}"))
            pg.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await pg.goto(BASE)
            pages.append(pg)

        host = pages[0]
        await host.fill("#name", NAMES[0])
        await host.click('[data-act="host"]')
        await host.wait_for_selector(".top .code")
        code = (await host.inner_text(".top .code")).strip()
        for pg, n in zip(pages[1:], NAMES[1:]):
            await pg.fill("#name", n)
            await pg.fill("#code", code)
            await pg.click('[data-act="joincode"]')
            await pg.wait_for_selector(".top .code")
        for i, pg in enumerate(pages):
            await pg.click(f'[data-act="seat"][data-seat="{i}"]')
        await host.wait_for_selector('[data-act="start"]:not([disabled])', timeout=20000)
        await host.click('[data-act="start"]')

        bad = []
        for pg, n in zip(pages, NAMES):
            await pg.wait_for_selector(".night", timeout=15000)
            # 1. night 1 opens on the identity card, not on the task
            await pg.wait_for_selector(".nightintro", timeout=15000)
            if not await pg.locator(".nightintro .card.role h2").count():
                bad.append(f"{n}: night-1 card has no character name")
            name = (await pg.inner_text(".nightintro .card.role h2")).strip()
            ability = (await pg.inner_text(".nightintro .card.role p")).strip()
            if not name or not ability:
                bad.append(f"{n}: night-1 card is empty")
            await pg.screenshot(path=f"{OUT}/night1_intro_{n}.png")

            # 2. acknowledging it reveals the task, with the role line on top
            await pg.click('[data-act="roleseen"]')
            await pg.wait_for_selector(".nightrole", timeout=15000)
            line = (await pg.inner_text(".nightrole")).strip().replace("\n", " ")
            if name not in line:
                bad.append(f"{n}: role line {line!r} does not name {name!r}")
            if await pg.locator(".nightintro").count():
                bad.append(f"{n}: identity card still showing after acknowledging")
            await pg.screenshot(path=f"{OUT}/night1_task_{n}.png")
            print(f"  {n:6} {name:8} | 任务: {(await pg.inner_text('.night h2')).strip()}")

            # 3. a reload must not ask again (the phone may reload mid-night)
            await pg.reload()
            await pg.wait_for_selector(".night", timeout=15000)
            if await pg.locator(".nightintro").count():
                bad.append(f"{n}: identity card came back after a reload")
            if not await pg.locator(".nightrole").count():
                bad.append(f"{n}: role line missing after a reload")

        for e in errors:
            bad.append(f"page error: {e}")
        await b.close()
        if bad:
            print("\n失败：")
            for x in bad:
                print("  -", x)
            sys.exit(1)
        print(f"\nOK  7 台手机都先看到身份，再看到任务；刷新后不再重复。截图在 {OUT}")


asyncio.run(main())
