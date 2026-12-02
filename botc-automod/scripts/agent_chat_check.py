"""Browser check: agents answer the chat (fixed lines, or a chat model if the server has one).

A human storyteller hosts a game of agents, then asks the town, names an
agent, and sends an agent a private message.
Usage: uv run python scripts/agent_chat_check.py OUTDIR [PORT]
"""
import asyncio
import sys

from playwright.async_api import async_playwright

from e2e_helpers import close_feature, open_feature

OUT = sys.argv[1]
BASE = f"http://127.0.0.1:{sys.argv[2] if len(sys.argv) > 2 else '8777'}"


async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pg = await (await b.new_context(viewport={"width": 390, "height": 844})).new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
        await pg.goto(BASE)
        await pg.fill("#name", "Hana")
        await pg.click('[data-act="host"]')
        await pg.wait_for_selector(".top .code")
        await pg.click('[data-act="pref"][data-k="mode"][data-v="human"]')
        await pg.wait_for_timeout(300)
        await pg.click('[data-act="toggle"][data-k="narrator"][data-v="0"]')
        await pg.click('[data-act="fillagents"]')
        await pg.wait_for_timeout(500)
        await pg.click('[data-act="start"]')
        await pg.wait_for_selector('[data-act="begin"]')
        await pg.click('[data-act="begin"]')
        for _ in range(240):                       # the storyteller confirms each night stage
            if "讨论" in await pg.inner_text(".top"):
                break
            send = pg.locator('[data-act="sendpending"]')
            if await send.count():
                await send.first.click()
            await pg.wait_for_timeout(500)
        await open_feature(pg, "chat")
        await pg.wait_for_timeout(8000)            # let the agents make their claims first

        async def ask(text, to=None, wait=16000):
            await pg.click(f'[data-act="thread"][data-v="{to or ""}"]')
            before = await pg.evaluate("S.chat.length")
            await pg.fill("#chat-text", text)
            await pg.click('[data-act="sendchat"]')
            await pg.wait_for_timeout(wait)
            new = await pg.evaluate(f"S.chat.slice({before} + 1).map(m => [S.players.find(p => p.id === m.from)?.name, m.to ? 'private' : 'group', m.text])")
            print(f"Hana: {text!r}", *(f"\n   {n} ({w}): {t}" for n, w, t in new))
            return new

        agents_ = await pg.evaluate("S.players.filter(p => p.agent).map(p => [p.id, p.name])")
        group = await ask("Anyone learn anything last night?")
        named = await ask(f"{agents_[0][1]}, what's your character?")
        private = await ask("hey, who do you suspect?", to=agents_[1][0], wait=30000)

        bad = [f"page error: {e}" for e in errors]
        # 群里发问要有 agent 接话，这才说明「玩家说话 → agent 回答」这条路通着。不指定
        # 必须是谁接：模型每次都自己挑人开口，钉死某个名字只会让检查时红时绿。
        if not any(w == "group" for _, w, _ in group + named):
            bad.append("在群里问了两句，一个 agent 都没接话")
        # 私聊答没答、答在哪，这里只打印不断言：被私聊的人同时也会在白天自发声明角色，
        # 那条群消息和「私聊漏到群里」在聊天记录里长得一样，浏览器侧分不出来。真正的
        # 不变式（私聊的回复一定落在私聊里）由 tests/test_agents.py::
        # test_model_reply_to_a_private_message_stays_private 确定性地守着。
        got_private = [t for n, w, t in private if n == agents_[1][1] and w == "private"]
        print(f"私聊 {agents_[1][1]} 的回复：{got_private or '这一轮没接到（_replies 有间隔和排队，正常）'}")
        await pg.screenshot(path=f"{OUT}/agent_chat.png", full_page=True)
        await close_feature(pg)
        print("page errors:", errors or "none")
        await b.close()
        if bad:
            print("失败：")
            for x in bad:
                print("  -", x)
            sys.exit(1)
        print("OK  群里发问有 agent 接话；私聊回复见上（不变式由 test_agents.py 守着）。")

asyncio.run(main())
