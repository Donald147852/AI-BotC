"""The frontend only understands a fixed set of task and action kinds.

A character that emits a kind app.js has no branch for renders as a blank card on the
phone, and nothing else would catch it: the engine tests never look at the frontend.
So the kinds are read out of app.js itself and every character of every edition is
put in a real game and made to produce its night task and its day action.
"""

import json
import random
import re
import subprocess
from pathlib import Path

import pytest
from test_editions import answer, lobby

from botc_automod.editions import EDITIONS

APP = Path(__file__).resolve().parent.parent / "src/botc_automod/static/app.js"


def test_agent_players_are_not_shown_as_disconnected():
    """AI 没有浏览器连接，大厅列表不能因此误报已断线。"""
    src = APP.read_text(encoding="utf-8")
    helper = src[src.index("function connectionStatus(p)"):src.index("// A live vote")]
    script = helper + """
const cases = [
  [{agent: true, connected: false}, 'AI 玩家'],
  [{agent: false, connected: true}, ''],
  [{agent: false, connected: false}, '已断线'],
];
for (const [player, expected] of cases) {
  const result = connectionStatus(player);
  if (!result.includes(expected) || result.includes('已断线') && !expected.includes('已断线')) {
    throw new Error(`状态显示错误：${JSON.stringify(player)} -> ${result}`);
  }
}
"""
    result = subprocess.run(["node", "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_room_and_agent_controls_respect_the_player_limit():
    """座位、方格和 Agent 填充都按剧本人数上限提前限制。"""
    src = APP.read_text(encoding="utf-8")
    helper = src[src.index("function hostLobby(seated)"):src.index("// ---------- 右上角")]
    script = (
        "const esc = x => String(x);\n"
        "let S = {game: {min_players: 5, max_players: 15, mode: 'auto'}, "
        "room: {shape: 'circle', seats: 15}, layout: Array.from({length: 15}, (_, i) => ({index: i})), "
        "players: Array.from({length: 15}, (_, i) => ({id: `p${i}`, seat: i, agent: false}))};\n"
        "const ui = {shapeDraft: null};\n"
        + helper + """
let html = hostLobby(15);
if (!html.includes('data-act="seats" data-d="1" disabled')) throw new Error('15 座位的加号未禁用');
if (!html.includes('data-act="addagent" disabled')) throw new Error('满员后仍能加 Agent');
if (!html.includes('填满 0 个空位')) throw new Error('Agent 空位数没有归零');
ui.shapeDraft = 'grid';
ui.grid = {rows: 4, cols: 5, cells: Array.from({length: 20}, (_, i) => [Math.floor(i / 5), i % 5])};
html = hostLobby(15);
if (!html.includes('data-act="gapply" disabled')) throw new Error('超过 15 格仍能应用');
if (!html.includes('最多选择 15 个座位')) throw new Error('缺少超限提示');
"""
    )
    result = subprocess.run(["node", "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_topbar_shows_public_role_counts_only_during_the_day():
    """白天顶栏显示开局角色构成，夜晚自动隐藏。"""
    src = APP.read_text(encoding="utf-8")
    helper = src[src.index("function roleCountsVisible()"):src.index("function drawTimer()")]
    script = (
        "const esc = x => String(x), wsOpen = true, ui = {}, ICON = {gear: '⚙'};\n"
        "const unread = () => ({total: 0}), nameOf = x => x, EDITION_ZH = {};\n"
        "const S = {game: {phase: 'day', stage: '', label: '第1天', code: 'TEST', edition: {id: 'tb'}, "
        "role_counts: {demon: 1, minion: 1, townsfolk: 3, outsider: 0}}, day: {}};\n"
        + helper + """
let html = topBar();
for (const text of ['role-counts', '恶魔 <b>1</b>', '爪牙 <b>1</b>', '镇民 <b>3</b>', '外来者 <b>0</b>']) {
  if (!html.includes(text)) throw new Error(`顶栏缺少：${text}`);
}
S.game.phase = 'night';
if (topBar().includes('role-counts')) throw new Error('夜晚不应显示角色人数条');
"""
    )
    result = subprocess.run(["node", "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    css = (APP.parent / "style.css").read_text(encoding="utf-8")
    assert ".role-counts" in css and "body.has-role-counts .settings-fan" in css


def test_night_town_shows_the_previous_day_summary():
    """夜晚城镇弹窗必须能回看上一轮提名、投票和白天结果。"""
    src = APP.read_text(encoding="utf-8")
    helper = src[src.index("function lastDayCard()"):src.index("function townView()")]
    script = (
        "const esc = x => String(x), nameOf = id => ({p1: '曹斌', p2: 'Milo', p3: 'Dorian'})[id] || id;\n"
        "const S = {game: {phase: 'night'}, last_day: {day: 1, ended_early: true, "
        "nominations: [{nominator: 'p1', nominee: 'p2'}, {nominator: 'p3', nominee: 'p2'}], "
        "votes: [], result: 'Dorian被立即处决！白天结束。'}};\n"
        + helper + "\nconsole.log(lastDayCard());"
    )
    result = subprocess.run(["node", "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    for text in ("上一轮提名与投票", "曹斌", "Milo", "Dorian", "本轮未进入投票", "立即处决"):
        assert text in result.stdout, result.stdout


@pytest.mark.parametrize("kind", ["choose", "character", "player_character"])
def test_optional_active_tasks_render_a_pass_button(kind):
    """三类主动任务都必须在真实渲染函数里提供放弃按钮，而不只是任务带字段。"""
    src = APP.read_text(encoding="utf-8")
    night_view = src[src.index("function nightView()"):src.index("// ---------- chat ----------")]
    task = {
        "id": "t1", "kind": kind, "title": "测试技能", "text": "选择目标。",
        "pick": 1, "candidates": ["p2"],
        "options": [{"id": "chef", "name": "厨师", "type": "townsfolk"}],
        "allow_none": True,
    }
    script = (
        "const source = " + repr(night_view) + ";\n"
        "const S = { task: " + json.dumps(task) + ", game: {night: 2, label: '测试'}, me: {id: 'p1'} };\n"
        "const ui = {picks: []}, roleSeen = new Set();\n"
        "const esc = x => String(x), nameOf = x => x;\n"
        "const rejoinBanner = () => '', forcedActions = () => '', nightRoleLine = () => '';\n"
        "const nightIntro = () => '', roleCard = () => '';\n"
        "const roleSelect = () => '角色选择', playerSelect = () => '玩家选择';\n"
        + night_view + "\nconsole.log(nightView());"
    )
    result = subprocess.run(["node", "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert 'data-act="none">放弃 / 本夜不使用</button>' in result.stdout


def test_optional_death_target_action_renders_a_pass_button():
    """死亡触发的目标动作也必须能在真实渲染函数里放弃。"""
    src = APP.read_text(encoding="utf-8")
    card = src[src.index("function dayActionCard(a)"):src.index("function voteCard()")]
    action = {
        "key": "moonchild", "kind": "target", "label": "月之子", "help": "选择一名玩家。",
        "candidates": ["p2"], "forced": True, "public": True, "allow_none": True,
    }
    script = (
        "const action = " + json.dumps(action) + ";\n"
        "const S = {me: {day_actions: [action]}, game: {mode: 'human'}};\n"
        "const almanac = {roles: []}, ui = {}, fv = () => '', opt = () => '';\n"
        "const esc = x => String(x), playerSelect = () => '玩家选择', roleSelect = () => '', alivePlayers = () => [];\n"
        + card + "\nconsole.log(dayActionCard(action));"
    )
    result = subprocess.run(["node", "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert 'data-act="daypass" data-key="moonchild">放弃 / 不使用</button>' in result.stdout


def test_day_flow_shows_all_six_steps():
    """白天页面完整展示自由讨论、提名、统一辩护、顺序投票四段进度。"""
    src = APP.read_text(encoding="utf-8")
    assert "① 自由讨论" in src
    assert "② 依次收集提名" in src
    assert "③ 统一讨论/辩护" in src
    assert "④ 按提名顺序投票" in src
    assert "白天自由讨论" in src
    assert 'day: "开始提名"' in src
    assert 'set("discussion", "白天自由讨论")' in src


def test_shared_defense_shows_the_complete_nomination_table():
    """统一辩护页必须展示完整提名表，而不是只显示当前第一名被提名者。"""
    src = APP.read_text(encoding="utf-8")
    assert "③ 统一讨论/辩护" in src
    assert "今天的提名表" in src
    assert "d.queue.map" in src
    assert "结束统一讨论/辩护" in src
    assert 'set("defense", "统一讨论与辩护")' in src


def handled(variable: str) -> set[str]:
    """The kinds app.js branches on, e.g. `t.kind === "choose"` in nightView."""
    return set(re.findall(rf'{variable}\.kind === "(\w+)"', APP.read_text(encoding="utf-8")))


NIGHT_OK = handled("t")          # nightView: choose / character / player_character / decoy
DAY_OK = handled("a")            # dayActionCard: question / target / statement / guesses (+ visit)
# The night falls through to an information card for anything it does not name.
NIGHT_FALLBACK = {"info"}
# A day action with no branch still renders a confirm button; these are the ones that
# need a form, so a new kind would silently submit nothing.
DAY_NEEDS_FORM = {"target", "statement", "question", "guesses"}


def every_role(edition: str):
    """(role id, a roster with someone playing it) for each character of the edition.

    The roster always contains a demon and a minion. Without a demon the game ends the
    moment it begins, no day action is ever offered, and the test quietly checks
    nothing - which is exactly the failure it exists to catch.
    """
    R = EDITIONS[edition]
    by_type = lambda t: [r for r in R.roles if R.roles[r].type == t]
    demons, minions = by_type("demon"), by_type("minion")
    rest = by_type("townsfolk") + by_type("outsider")
    for rid in R.roles:
        own = R.roles[rid].type
        demon = rid if own == "demon" else demons[0]
        minion = rid if own == "minion" else minions[0]
        roster = [rid]
        for r in (demon, minion, *rest, *minions, *demons):
            if r not in roster:
                roster.append(r)
        yield rid, roster[: max(R.min_players, 7)]


def play_to_day(g, edition: str, roles: list[str]) -> None:
    """Rig the roster and get the game to a day where actions are offered."""
    R = EDITIONS[edition]
    for p, r in zip(g.seated(), roles):
        p.role = p.shown = r
        p.alignment = R.roles[r].team
    good = [p for p in g.seated() if R.roles[p.role].team == "good"]
    g.estate.update({"bluffs": [], "red_herring": good[-1].id, "status": [], "used": {}, "abnormal": []})
    for p in g.seated():
        R.chars[p.role].setup(R, g, p)
    g.artist_ready = True          # 否则艺术家的「问一个是非题」根本不会出现在列表里
    g.begin_night()
    rng = random.Random(1)
    for _ in range(20):
        if g.phase in ("day", "nominations"):
            return
        answer(g, rng)
        g.advance()
    raise AssertionError(f"{edition} 没打到白天：phase={g.phase}")


@pytest.mark.parametrize("edition", list(EDITIONS))
def test_every_night_task_kind_is_one_the_phone_can_draw(edition):
    R, seen, bad = EDITIONS[edition], set(), []
    for rid, roles in every_role(edition):
        for seed in (1, 2):
            g = lobby(len(roles), edition, seed)
            for p, r in zip(g.seated(), roles):
                p.role = p.shown = r
                p.alignment = R.roles[r].team
            good = [p for p in g.seated() if R.roles[p.role].team == "good"]
            g.estate.update({"bluffs": [], "red_herring": good[-1].id, "status": [], "used": {}, "abnormal": []})
            for p in g.seated():
                R.chars[p.role].setup(R, g, p)
            g.begin_night()
            for p in g.seated():
                for t in p.tasks:
                    seen.add(t["kind"])
                    if t["kind"] not in NIGHT_OK | NIGHT_FALLBACK:
                        bad.append(f"{edition}/{rid}: 夜晚任务 kind={t['kind']!r} 前端没有分支")
    assert not bad, "\n".join(sorted(set(bad)))
    assert len(seen) >= 3, f"夜晚任务只收集到 {seen}，这个测试基本是空的"


@pytest.mark.parametrize("edition", list(EDITIONS))
def test_every_day_action_kind_is_one_the_phone_can_draw(edition):
    R, seen, bad = EDITIONS[edition], set(), []
    for rid, roles in every_role(edition):
        g = lobby(len(roles), edition)
        play_to_day(g, edition, roles)
        for p in g.seated():
            for a in R.day_actions(g, p):
                seen.add(a["kind"])
                if a["kind"] not in DAY_OK:
                    bad.append(f"{edition}/{rid}: 白天动作 kind={a['kind']!r} 前端没有分支")
    assert not bad, "\n".join(sorted(set(bad)))
    assert seen, "一个白天动作都没收集到，这个测试就是空的"


@pytest.mark.parametrize("edition", list(EDITIONS))
def test_every_death_prompt_kind_is_one_the_phone_can_draw(edition):
    """月之子、呆瓜这类「死后才能用」的动作走另一条路，活着的时候测不到。"""
    R, seen, bad = EDITIONS[edition], set(), []
    for rid, roles in every_role(edition):
        if not getattr(R.chars.get(rid), "death_prompt", None):
            continue
        g = lobby(len(roles), edition)
        play_to_day(g, edition, roles)
        me = g.seated()[0]
        me.alive = False
        g.estate.setdefault("death_prompts", []).append(me.id)
        for a in R.day_actions(g, me):
            seen.add(a["kind"])
            if a["kind"] not in DAY_OK:
                bad.append(f"{edition}/{rid}: 死后动作 kind={a['kind']!r} 前端没有分支")
    assert not bad, "\n".join(sorted(set(bad)))


def test_the_audit_reaches_every_kind_the_frontend_has_a_branch_for():
    """反面检查：前端有的分支，审计得真的走到过，否则上面几条就是摆设。"""
    reached = set()
    for edition in EDITIONS:
        R = EDITIONS[edition]
        for rid, roles in every_role(edition):
            g = lobby(len(roles), edition)
            play_to_day(g, edition, roles)
            me = g.seated()[0]
            reached |= {a["kind"] for p in g.seated() for a in R.day_actions(g, p)}
            me.alive = False
            g.estate.setdefault("death_prompts", []).append(me.id)
            reached |= {a["kind"] for a in R.day_actions(g, me)}
    assert reached == DAY_OK, f"前端认 {sorted(DAY_OK)}，审计只走到 {sorted(reached)}"


@pytest.mark.parametrize("edition", list(EDITIONS))
def test_every_character_has_a_card_and_an_almanac_entry(edition):
    """角色卡（名字/技能/类型）和角色页的词条，缺一个前端就是一片空白。"""
    R = EDITIONS[edition]
    missing = []
    for rid, role in R.roles.items():
        card = role.card()
        for field in ("id", "name", "type", "team", "ability"):
            if not card.get(field):
                missing.append(f"{edition}/{rid}: 角色卡缺 {field}")
        if not R.wiki.get(rid, {}).get("summary") and not role.ability:
            missing.append(f"{edition}/{rid}: 角色页没有词条")
    assert not missing, "\n".join(missing)


def test_retired_entry_points_are_really_removed():
    """旧入口不能只靠 CSS 藏起来，否则脚本和缓存都能再次点到。"""
    src = APP.read_text(encoding="utf-8")
    index = (APP.parent / "index.html").read_text(encoding="utf-8")
    for old in ('data-act="joincode"', 'data-act="tab"', 'data-act="arcade"',
                "Arcade.", "ui.tab", "夜晚不能聊天"):
        assert old not in src, f"前端仍残留旧入口：{old}"
    assert 'id="code"' not in src
    assert "arcade.js" not in index


def test_settings_fan_and_feature_modal_are_wired():
    src = APP.read_text(encoding="utf-8")
    for required in ('id="settings-button"', "function settingsFan()", "function featureModal()",
                     'data-act="feature"', 'data-act="closefeature"', "ui.settingsOpen", "ui.modal"):
        assert required in src, f"设置菜单缺少：{required}"
    css = (APP.parent / "style.css").read_text(encoding="utf-8")
    assert "rgba(0, 0, 0, .25)" in css
    assert ".feature-backdrop" in css and ".settings-fan" in css


def test_night_chat_and_priority_are_reachable():
    src = APP.read_text(encoding="utf-8")
    assert 'data-v="chat">聊天' in src
    assert '["priority", "技能优先级"]' in src
    assert "function priorityView()" in src
    assert "S.priority" in src
    assert "死亡与顺序怎么理解" in src
    assert "第 2 夜占卜师先完成占卜" in src
    assert "守鸦人是死亡触发的例外" in src
    assert 'data-act="sendchat"' in src
    assert 'el.textContent = "等待完成"' in src
    assert 'a.id === "chat-text"' in src
    assert "input.setSelectionRange(caret[0], caret[1])" in src
    assert "function scrollChatToBottom()" in src
    assert "scrollChatToBottom();" in src
    assert 'set("night_min"' not in src and 'set("night_max"' not in src


def test_escape_key_handler_is_global():
    """焦点回到 body 时事件也要能到；只挂在 #app 会漏掉 Escape。"""
    src = APP.read_text(encoding="utf-8")
    assert 'document.addEventListener("keydown"' in src
    assert 'app.addEventListener("keydown"' not in src


def test_narrator_history_request_survives_unrelated_state_broadcast():
    """历史分页进行中，state 只能解除回复锁，不能解除分页锁而发出重复请求。"""
    script = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const connect = source.slice(source.indexOf("function connect()"),
    source.indexOf("// 对局结束：", source.indexOf("function connect()")));
const load = source.slice(source.indexOf("async function loadNarratorEarlier()"),
    source.indexOf("function narratorCard()", source.indexOf("async function loadNarratorEarlier()")));
const requests = [], pending = [];
let socket;
const context = {
  location: { protocol: "http:", host: "localhost" },
  session: { get: () => ({ code: "ROOM", token: "TOKEN" }) },
  WebSocket: class { constructor(url) { this.url = url; socket = this; } },
  ui: { narratorBusy: false, narratorLoading: false, narratorTotal: 300,
        narratorHistory: Array.from({ length: 200 }, (_, id) => ({ id })) },
  render() {}, onState() {}, toast() {},
  api(url) { requests.push(url); return new Promise(resolve => pending.push(resolve)); },
};
vm.createContext(context);
vm.runInContext(connect + "\n" + load, context);
vm.runInContext("connect(); loadNarratorEarlier();", context);
vm.runInContext("ui.narratorBusy = true;", context);
socket.onmessage({ data: JSON.stringify({ type: "state", state: {} }) });
vm.runInContext("loadNarratorEarlier();", context);
console.log(JSON.stringify({ requests: requests.length,
  replyBusy: context.ui.narratorBusy, historyBusy: context.ui.narratorLoading }));
"""
    proc = subprocess.run(
        ["node", "-e", script, str(APP)], text=True, capture_output=True, check=True,
    )
    result = json.loads(proc.stdout)
    assert result == {"requests": 1, "replyBusy": False, "historyBusy": True}


def test_narrator_history_cache_is_scoped_to_the_current_player():
    """同一房间换玩家后，不能沿用上一名玩家的说书人聊天缓存。"""
    src = APP.read_text(encoding="utf-8")
    assert "S.me.id" in src
    assert "ui.narratorGame = `${S.game.code}:${S.me.id}`" in src
