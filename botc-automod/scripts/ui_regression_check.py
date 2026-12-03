"""回归验证两个前端缺陷：Escape 关弹窗、说书人聊天缓存按玩家隔离。

自启隔离服务器，不调用外部模型。说书人缓存测试直接向真实前端函数喂入
两名玩家的服务端状态，验证同一切换序列下缓存不会串号。

Usage: uv run python scripts/ui_regression_check.py OUTDIR
"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

from playwright.async_api import async_playwright

from e2e_helpers import open_feature

REPO = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def wait_server(base: str, proc: subprocess.Popen) -> None:
    for _ in range(100):
        try:
            with urllib.request.urlopen(base, timeout=1):
                return
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("测试服务器提前退出：" + (proc.stdout.read() if proc.stdout else ""))
            await asyncio.sleep(0.1)
    raise RuntimeError("测试服务器启动超时")


async def check_escape(page) -> dict:
    await page.goto(f"{BASE}/")
    await page.fill("#name", "EscapeRegression")
    await page.click('[data-act="host"]')
    await page.wait_for_selector(".top .code")
    await open_feature(page, "host")
    await page.evaluate("document.activeElement?.blur()")
    focus = await page.evaluate("document.activeElement?.tagName")
    await page.keyboard.press("Escape")
    try:
        await page.wait_for_selector(".feature-modal", state="detached", timeout=2000)
        closed = True
    except Exception:
        closed = False
    return {"focus": focus, "closed": closed, "ok": focus == "BODY" and closed}


async def check_narrator_cache(page) -> dict:
    state = await page.evaluate(
        """() => {
          const bob = {log: [
            {role: 'user', content: 'BOB_ONE'},
            {role: 'assistant', content: 'BOB_ANSWER_ONE'},
            {role: 'user', content: 'BOB_TWO'},
            {role: 'assistant', content: 'BOB_ANSWER_TWO'},
          ], total: 4};
          const alice = {log: [
            {role: 'user', content: 'ALICE_SECRET'},
            {role: 'assistant', content: 'ALICE_ANSWER'},
          ], total: 2};
          ui.narratorHistory = []; ui.narratorTotal = 0; ui.narratorGame = null;
          S = {game: {code: 'CACHE'}, me: {id: 'bob', narrator: bob}};
          syncNarratorHistory();
          const afterBob = [...ui.narratorHistory];
          S = {game: {code: 'CACHE'}, me: {id: 'alice', narrator: alice}};
          syncNarratorHistory();
          const afterAlice = [...ui.narratorHistory];
          S = {game: {code: 'CACHE'}, me: {id: 'bob', narrator: bob}};
          syncNarratorHistory();
          return {
            afterBob, afterAlice, afterBobAgain: [...ui.narratorHistory],
            cacheKey: ui.narratorGame,
          };
        }"""
    )
    contents = lambda messages: [m.get("content") for m in messages]
    state["leaked"] = "ALICE_SECRET" in contents(state["afterBobAgain"])
    state["ok"] = (
        contents(state["afterBob"]) == ["BOB_ONE", "BOB_ANSWER_ONE", "BOB_TWO", "BOB_ANSWER_TWO"]
        and contents(state["afterAlice"]) == ["ALICE_SECRET", "ALICE_ANSWER"]
        and contents(state["afterBobAgain"]) == ["BOB_ONE", "BOB_ANSWER_ONE", "BOB_TWO", "BOB_ANSWER_TWO"]
        and not state["leaked"]
    )
    return state


async def main(out: Path) -> int:
    global BASE
    out.mkdir(parents=True, exist_ok=True)
    port = free_port()
    BASE = f"http://127.0.0.1:{port}"
    env = {**os.environ, "BOTC_DATA": str(out / "data"), "BOTC_DEBUG": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "botc_automod", "--host", "127.0.0.1",
         "--port", str(port), "--no-qr"],
        cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    result = {"ok": False}
    try:
        await wait_server(BASE, proc)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 844})
            page.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
            result["escape"] = await check_escape(page)
            result["narrator_cache"] = await check_narrator_cache(page)
            await page.screenshot(path=str(out / "ui_regression.png"), full_page=True)
            await browser.close()
        result["ok"] = result["escape"]["ok"] and result["narrator_cache"]["ok"]
    except Exception as exc:
        result["exception"] = repr(exc)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        if not result["ok"] and proc.stdout:
            result["server_log"] = proc.stdout.read()[-4000:]
    (out / "ui_regression.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(Path(sys.argv[1]))))
