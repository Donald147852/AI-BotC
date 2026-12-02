"""浏览器端到端脚本共用的真实交互：列表加入、设置扇形菜单和功能弹窗。"""

FEATURE_TITLES = {
    "me": "我", "town": "城镇", "almanac": "角色", "log": "日志",
    "chat": "聊天", "settings": "本机设置", "priority": "角色技能优先级",
    "host": "主持游戏", "grim": "魔典",
}


async def join_from_list(pg, code, ready=".map", name=None, timeout=15000):
    """在首页直接点房间列表；保留 name 参数以便清存储后同名重新加入。"""
    assert await pg.locator("#code, #joincode").count() == 0, "首页不应再显示手动房间码输入框"
    if name is not None:
        await pg.fill("#name", name)
    join = pg.locator(f'[data-act="join"][data-code="{code}"]')
    await join.wait_for(state="visible", timeout=timeout)
    await join.click()
    await pg.wait_for_selector(ready, timeout=timeout)


async def close_feature(pg):
    """只在功能弹窗确实打开时关闭，不误点右上角设置。"""
    if not await pg.locator(".feature-modal").count():
        return
    await pg.locator('.feature-modal [data-act="closefeature"]').first.click()
    await pg.wait_for_selector(".feature-modal", state="detached")


async def open_feature(pg, key, timeout=15000):
    """经右上角设置扇形打开功能；已打开目标弹窗时不重复开关。"""
    item = pg.locator(f'.fan-item[data-act="feature"][data-v="{key}"]')
    title = FEATURE_TITLES[key]
    if await pg.locator(".feature-modal").count():
        current = (await pg.locator(".feature-modal #feature-title").inner_text()).strip()
        if current == title or (key == "host" and current == "主持大厅"):
            return
        await close_feature(pg)
    if not await pg.locator("#settings-fan").count():
        await pg.click("#settings-button")
    await item.wait_for(state="visible", timeout=timeout)
    await item.click()
    modal = pg.locator(".feature-modal")
    await modal.wait_for(state="visible", timeout=timeout)
    await pg.wait_for_function(
        "want => document.querySelector('.feature-modal #feature-title')?.textContent.trim() === want",
        arg=title, timeout=timeout)


async def close_settings(pg):
    """收起扇形菜单；不把设置按钮当成弹窗关闭按钮。"""
    if await pg.locator("#settings-fan").count():
        await pg.locator("#settings-fan .fan-center").click()
        await pg.wait_for_selector("#settings-fan", state="detached")


__all__ = ["join_from_list", "open_feature", "close_feature", "close_settings"]
