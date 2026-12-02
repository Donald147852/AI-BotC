"""B/C/D/E 四类边界守卫的反向控制：把每条守卫拆掉，确认守护它的测试抓得到。

每条变异的形状：在 game.py 里把守卫行改写掉（pass / False / 范围放宽），
让「坏输入」不再被拒绝，然后看守护它的测试是否变红。

覆盖目标：test_engine_boundaries.py 里的 37 个测试，每个至少有一条变异；
同一条守卫在多处被测试时，挑判别力最强的那一条。

用法：uv run python tests/negative_control_engine_boundaries.py
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent

def _venv_python() -> str:
    """本仓 .venv 里的 python。写死 ".venv/bin/python" 只有 POSIX 能跑，Windows 上
    是 .venv/Scripts/python.exe——所以按布局找，找不到就退回当前解释器（至少还能跑，
    只是变异的是同一份源码，结论要打折看）。
    """
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe", ".venv/Scripts/python"):
        cand = project_root / rel
        if cand.exists():
            return str(cand)
    return sys.executable


VENV_PY = _venv_python()

GAME = project_root / "src/botc_automod/game.py"

# (说明, 原串, 破坏串, 期望变红的测试)
MUTATIONS = [
    # ── B 类：说书人模式操作 ──
    (
        "st_answer 的「已答过」守卫被拆 → 可以重复回答请求",
        "        req = next((r for r in reqs if r[\"id\"] == req_id), None)\n"
        "        if not req:\n"
        "            raise GameError(\"这个请求已经回答过了。\")",
        "        req = next((r for r in reqs if r[\"id\"] == req_id), None)\n"
        "        if not req and False:\n"
        "            raise GameError(\"这个请求已经回答过了。\")",
        "test_storyteller_answer_resolves_request_and_rejects_repeats",
    ),
    (
        "_storyteller_view 的 choose 答案渲染被拆 → 答案不再渲染成玩家名",
        "            if t[\"kind\"] == \"choose\":\n"
        "                return \", \".join(name(x) for x in r)",
        "            if t[\"kind\"] == \"choose\":\n"
        "                return str(r)",
        "test_storyteller_view_reports_night_answers_and_messages",
    ),
    (
        "_storyteller_view 的「未答」分支被拆 → 没答的夜问也报告 read",
        "            if not t[\"done\"]:\n                return None",
        "            if False:\n                return None",
        "test_storyteller_view_reports_night_answers_and_messages",
    ),
    (
        "_storyteller_view 的 decoy 标记被拆 → 所有人都标成 decoy=False",
        "choices.append({\"pid\": p.id, \"name\": p.name, \"decoy\": not real,",
        "choices.append({\"pid\": p.id, \"name\": p.name, \"decoy\": False,",
        "test_storyteller_view_reports_night_answers_and_messages",
    ),
    (
        "_storyteller_view 的阶段门被拆 → review/review_b 也列出夜问",
        "        if self.phase == \"night\" and self.stage in (\"A\", \"B\"):",
        "        if True:",
        "test_storyteller_view_reports_night_answers_and_messages",
    ),
    (
        "_storyteller_view 的 review_b 分支被拆 → messages 不再列出",
        "        elif self.stage == \"review_b\":\n"
        "            for pid, lines in self.pending[\"messages\"].items():",
        "        elif False:\n"
        "            for pid, lines in self.pending[\"messages\"].items():",
        "test_storyteller_view_reports_night_answers_and_messages",
    ),
    (
        "st_revive 的「还活着」守卫被拆 → 能复活活人",
        "        if p.alive:\n            raise GameError(f\"{p.name} 还活着。\")",
        "        if p.alive and False:\n            raise GameError(f\"{p.name} 还活着。\")",
        "test_st_revive_rejects_living_player_and_clears_tonight_death",
    ),
    (
        "st_revive 的 tonight_deaths 摘除被拆 → 复活后仍算今晚死亡",
        "        if pid in self.tonight_deaths:\n            self.tonight_deaths.remove(pid)",
        "        if pid in self.tonight_deaths:\n            pass  # BROKEN",
        "test_st_revive_rejects_living_player_and_clears_tonight_death",
    ),
    (
        "st_win 的阵营非法守卫被拆 → 能裁定第三方阵营获胜",
        "        if team not in (\"good\", \"evil\"):\n"
        "            raise GameError(\"胜者是善良或邪恶。\")",
        "        if team not in (\"good\", \"evil\") and False:\n"
        "            raise GameError(\"胜者是善良或邪恶。\")",
        "test_st_win_rejects_bad_team_and_finished_game",
    ),
    (
        "st_win 的对局阶段守卫被拆 → 已结束的对局还能重新裁决",
        "        if self.phase in (\"lobby\", \"ended\"):\n"
        "            raise GameError(\"没有正在进行的对局。\")",
        "        if self.phase in (\"lobby\", \"ended\") and False:\n"
        "            raise GameError(\"没有正在进行的对局。\")",
        "test_st_win_rejects_bad_team_and_finished_game",
    ),
    (
        "st_kill 的「已经死了」守卫被拆 → 能重复处决死人",
        "        if not p.alive:\n"
        "            raise GameError(f\"{p.name}已经死了。\")",
        "        if not p.alive and False:\n"
        "            raise GameError(f\"{p.name}已经死了。\")",
        "test_st_kill_rejects_dead_player",
    ),
    (
        "st_message 的空消息守卫被拆 → 能发空白笔记",
        "        text = str(text).strip()\n"
        "        if not text:\n"
        "            raise GameError(\"消息为空。\")\n"
        "        self.p(pid).note(\"说书人\", text)",
        "        text = str(text).strip()\n"
        "        if not text and False:\n"
        "            raise GameError(\"消息为空。\")\n"
        "        self.p(pid).note(\"说书人\", text)",
        "test_st_message_rejects_empty_text",
    ),
    # ── C 类：大厅与房间管理 ──
    (
        "set_room 的非大厅守卫被拆 → 开局后还能改房间",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"房间只能在大厅里修改。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"房间只能在大厅里修改。\")",
        "test_set_room_validates_phase_shape_and_grid",
    ),
    (
        "set_room 的座位数缩小时踢人分支被拆 → 超出的玩家留在原位",
        "        for p in self.players.values():\n"
        "            if p.seat is not None and p.seat >= seats:\n"
        "                p.seat = None",
        "        for p in self.players.values():\n"
        "            pass  # BROKEN",
        "test_set_room_validates_phase_shape_and_grid",
    ),
    (
        "set_prefs 的非大厅守卫被拆 → 开局后还能改偏好",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"角色已经发过了。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"角色已经发过了。\")",
        "test_set_prefs_validates_phase_and_values",
    ),
    (
        "set_prefs 的偏好值守卫被拆 → 任何值都通过",
        "        if team not in (\"good\", \"evil\", \"any\") or style not in (\"chill\", \"think\", \"any\"):\n"
        "            raise GameError(\"未知的偏好。\")",
        "        if False:\n"
        "            raise GameError(\"未知的偏好。\")",
        "test_set_prefs_validates_phase_and_values",
    ),
    (
        "set_edition 的开局守卫被拆 → 开局后还能换剧本",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"对局开始后剧本就固定了。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"对局开始后剧本就固定了。\")",
        "test_set_edition_locked_after_start",
    ),
    (
        "set_edition 的未知剧本守卫被拆 → 任何剧本都接受",
        "        if edition_id not in EDITIONS:\n"
        "            raise GameError(\"未知剧本。\")",
        "        if edition_id not in EDITIONS and False:\n"
        "            raise GameError(\"未知剧本。\")",
        "test_set_edition_locked_after_start",
    ),
    (
        "new_code 的「避开已占用」守卫被拆 → 固定返回一个已占用的房间号",
        "        if code not in taken:\n            return code",
        "        if code not in taken:\n            return \"AAAA\"",
        "test_new_code_avoids_taken_codes",
    ),
    (
        "claim_seat 的开局守卫被拆 → 开局后还能换座",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"对局开始后座位就固定了。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"对局开始后座位就固定了。\")",
        "test_claim_seat_validates_phase_and_bounds",
    ),
    (
        "claim_seat 的座位越界守卫被拆 → 任何座位号都接受",
        "        if not 0 <= seat < len(self.layout):\n"
        "            raise GameError(\"没有这个座位。\")",
        "        if False:\n"
        "            raise GameError(\"没有这个座位。\")",
        "test_claim_seat_validates_phase_and_bounds",
    ),
    (
        "join 的空名字守卫被拆 → 空白名字也能加入",
        "        if not name:\n            raise GameError(\"请输入名字。\")",
        "        if not name and False:\n            raise GameError(\"请输入名字。\")",
        "test_join_rejects_empty_name_started_and_full",
    ),
    (
        "join 的「对局已经开始」守卫被拆 → 开局后还能加入",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"对局已经开始。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"对局已经开始。\")",
        "test_join_rejects_empty_name_started_and_full",
    ),
    (
        "join 的满员守卫被拆 → 可以无限加入",
        "        if len(self.players) >= self.edition.max_players + 1:\n"
        "            raise GameError(\"对局已满员。\")",
        "        if len(self.players) >= self.edition.max_players + 1 and False:\n"
        "            raise GameError(\"对局已满员。\")",
        "test_join_rejects_empty_name_started_and_full",
    ),
    (
        "add_agent 的非大厅守卫被拆 → 开局后还能加 Agent",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"Agent 只能在大厅加入。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"Agent 只能在大厅加入。\")",
        "test_add_agent_validates_phase_and_seat",
    ),
    (
        "add_agent 的「座位已占」守卫被拆 → 任何座位都接受（claim_seat 兜底报错）",
        "        elif seat not in free:\n            raise GameError(\"那个座位有人了。\")",
        "        elif seat not in free and False:\n            raise GameError(\"那个座位有人了。\")",
        "test_add_agent_validates_phase_and_seat",
    ),
    (
        "set_mode 的开局守卫被拆 → 开局后还能切模式",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"对局开始后说书人模式就固定了。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"对局开始后说书人模式就固定了。\")",
        "test_set_mode_validates_phase_and_name",
    ),
    (
        "set_mode 的未知模式守卫被拆 → 任何模式都接受",
        "        if mode not in (\"auto\", \"human\"):\n"
        "            raise GameError(\"未知的说书人模式。\")",
        "        if mode not in (\"auto\", \"human\") and False:\n"
        "            raise GameError(\"未知的说书人模式。\")",
        "test_set_mode_validates_phase_and_name",
    ),
    (
        "kick 的非大厅守卫被拆 → 开局后还能踢人",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"玩家只能在大厅移除。\")",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"玩家只能在大厅移除。\")",
        "test_kick_validates_phase_and_host",
    ),
    (
        "kick 的「房主不能踢自己」守卫被拆 → 房主能踢掉自己",
        "        if p.is_host:\n            raise GameError(\"房主不能移除自己。\")",
        "        if p.is_host and False:\n            raise GameError(\"房主不能移除自己。\")",
        "test_kick_validates_phase_and_host",
    ),
    (
        "start 的「已经开始」守卫被拆 → 能二次 start",
        "        if self.phase != \"lobby\":\n"
        "            raise GameError(\"对局已经开始。\")\n"
        "        unseated = [p.name for p in self.players.values() if p.seat is None and not self.is_storyteller(p.id)]",
        "        if self.phase != \"lobby\" and False:\n"
        "            raise GameError(\"对局已经开始。\")\n"
        "        unseated = [p.name for p in self.players.values() if p.seat is None and not self.is_storyteller(p.id)]",
        "test_start_rejects_second_call",
    ),
    (
        "begin_game 的 setup 守卫被拆 → 任何阶段都能 begin_game",
        "        if self.phase != \"setup\":\n"
        "            raise GameError(\"对局没有在等待说书人。\")",
        "        if self.phase != \"setup\" and False:\n"
        "            raise GameError(\"对局没有在等待说书人。\")",
        "test_begin_game_requires_setup",
    ),
    # ── D 类：夜晚结果编辑与游戏控制 ──
    (
        "edit_pending 的非 review 分支守卫被拆 → 非 review 阶段也能编辑",
        "        else:\n            raise GameError(\"现在没有可编辑的夜晚结果。\")",
        "        else:\n            pass  # BROKEN",
        "test_edit_pending_validates_stage_index_and_empty",
    ),
    (
        "edit_pending 的「没有这条消息」守卫被拆 → 越界索引不报错",
        "            if not 0 <= index < len(tasks) or tasks[index][\"kind\"] != \"info\":\n"
        "                raise GameError(\"没有这条消息。\")",
        "            if False:\n"
        "                raise GameError(\"没有这条消息。\")",
        "test_edit_pending_validates_stage_index_and_empty",
    ),
    (
        "edit_pending 的 review_b 分支被拆 → messages 路径不工作",
        "        elif self.stage == \"review_b\":\n"
        "            if lines:\n"
        "                self.pending[\"messages\"][pid] = lines",
        "        elif False:\n"
        "            if lines:\n"
        "                self.pending[\"messages\"][pid] = lines",
        "test_edit_pending_validates_stage_index_and_empty",
    ),
    (
        "add_pending 的非 review 守卫被拆 → 非 review 阶段也能添加",
        "        else:\n            raise GameError(\"现在没有可添加的夜晚结果。\")",
        "        else:\n            pass  # BROKEN",
        "test_add_pending_validates_stage_and_text",
    ),
    (
        "add_pending 的空消息守卫被拆 → 能添加空白消息",
        "        if not text:\n            raise GameError(\"消息为空。\")\n        if self.stage == \"review\":",
        "        if not text and False:\n            raise GameError(\"消息为空。\")\n        if self.stage == \"review\":",
        "test_add_pending_validates_stage_and_text",
    ),
    (
        "send_pending 的非 review 守卫被拆 → 任何阶段都能发送",
        "        else:\n            raise GameError(\"现在没有可发送的夜晚结果。\")",
        "        else:\n            pass  # BROKEN",
        "test_send_pending_validates_stage",
    ),
    (
        "set_setting 的未知设置守卫被拆 → 任何 key 都接受",
        "        if key not in DEFAULT_SETTINGS:\n            raise GameError(\"未知设置。\")",
        "        if False:\n            raise GameError(\"未知设置。\")",
        "test_set_setting_validates_key_and_ranges",
    ),
    (
        "set_setting 的开关范围守卫被拆 → 开关能设为 5",
        "            if value not in (0, 1):\n                raise GameError(\"这个选项是开（1）或关（0）。\")",
        "            if value not in (0, 1) and False:\n                raise GameError(\"这个选项是开（1）或关（0）。\")",
        "test_set_setting_validates_key_and_ranges",
    ),
    (
        "set_setting 的 helper 范围守卫被拆 → 任何 helper 值都接受",
        "            if value not in (helper.OFF, helper.LEARNERS, helper.EVERYONE):\n"
        "                raise GameError(\"协助说书人是关（0）、学习者（1）或所有人（2）。\")",
        "            if False:\n"
        "                raise GameError(\"协助说书人是关（0）、学习者（1）或所有人（2）。\")",
        "test_set_setting_validates_key_and_ranges",
    ),
    (
        "set_setting 的惊吓范围守卫被拆 → 任何惊吓值都接受",
        "            if value not in (scares.OFF, scares.LOW, scares.MEDIUM, scares.HIGH):\n"
        "                raise GameError(\"惊吓是关（0）、低（1）、中（2）或高（3）。\")",
        "            if False:\n"
        "                raise GameError(\"惊吓是关（0）、低（1）、中（2）或高（3）。\")",
        "test_set_setting_validates_key_and_ranges",
    ),
    (
        "set_setting 的概率范围守卫被拆 → 概率能设为 1.5",
        "            if not 0 <= value <= 1:\n                raise GameError(\"概率在 0 到 1 之间。\")",
        "            if False:\n                raise GameError(\"概率在 0 到 1 之间。\")",
        "test_set_setting_validates_key_and_ranges",
    ),
    (
        "set_setting 的时间范围守卫被拆 → 时间能设为 1",
        "        elif not 5 <= value <= 3600:\n            raise GameError(\"时间是 5 到 3600 秒。\")",
        "        elif False:\n            raise GameError(\"时间是 5 到 3600 秒。\")",
        "test_set_setting_validates_key_and_ranges",
    ),
    (
        "add_time 的暂停分支被拆 → 暂停状态下加时不生效",
        "        if self.paused_left is not None:\n"
        "            self.paused_left = max(0.0, self.paused_left + seconds)",
        "        if self.paused_left is not None:\n"
        "            pass  # BROKEN",
        "test_add_time_covers_paused_and_live_timer",
    ),
    (
        "pause 的暂停逻辑被拆 → pause 不再冻结剩余时间",
        "    def pause(self) -> None:\n"
        "        if self.paused_left is None and self.deadline is not None:\n"
        "            self.paused_left = self.remaining()\n"
        "            self.deadline = None",
        "    def pause(self) -> None:\n"
        "        pass  # BROKEN",
        "test_pause_resume_round_trip",
    ),
    (
        "resume 的恢复逻辑被拆 → resume 不再重启计时",
        "    def resume(self) -> None:\n"
        "        if self.paused_left is not None:\n"
        "            self.deadline = time.time() + self.paused_left\n"
        "            self.paused_left = None",
        "    def resume(self) -> None:\n"
        "        pass  # BROKEN",
        "test_pause_resume_round_trip",
    ),
    (
        "force_end 的「无人获胜」被拆 → 改成善良获胜",
        "        self.winner = \"nobody\"\n"
        "        self.win_reason = \"主持人结束了对局。\"",
        "        self.winner = \"good\"\n"
        "        self.win_reason = \"主持人结束了对局。\"",
        "test_force_end_declares_nobody_wins",
    ),
    (
        "answer_rejoin 的重复回答守卫被拆 → 能反复批准",
        "        if req is None or req[\"status\"] != \"pending\":\n"
        "            raise GameError(\"这个请求已经回答过了。\")",
        "        if req is None or req[\"status\"] != \"pending\" and False:\n"
        "            raise GameError(\"这个请求已经回答过了。\")",
        "test_answer_rejoin_grants_and_denies",
    ),
    # ── E 类：防御性守卫与杂项边界 ──
    (
        "p() 的未知玩家错误被拆 → 变成 KeyError",
        "            raise GameError(\"没有这名玩家。\") from None",
        "            raise KeyError(pid) from None",
        "test_p_rejects_unknown_player",
    ),
    (
        "_near 的「差一个字母也判相等」被拆 → 单字符差异直接 False",
        "    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))",
        "    return False",
        "test_near_requires_edit_distance_one",
    ),
    (
        "_need_seat 的说书人守卫被拆 → 说书人能参与需要座位的操作",
        "        if p.seat is None:\n            raise GameError(\"说书人不参与游戏。\")",
        "        if p.seat is None and False:\n            raise GameError(\"说书人不参与游戏。\")",
        "test_need_seat_rejects_the_storyteller",
    ),
    (
        "kill 的「已死跳过」守卫被拆 → 重复计入 tonight_deaths",
        "    def kill(self, pid: str, cause: str) -> None:\n        p = self.p(pid)\n        if not p.alive:\n            return",
        "    def kill(self, pid: str, cause: str) -> None:\n        p = self.p(pid)\n        if False:\n            return",
        "test_kill_ignores_already_dead_player",
    ),
    (
        "remaining 的「暂停时返回冻结值」被拆 → 暂停时也看 deadline",
        "        if self.paused_left is not None:\n            return self.paused_left",
        "        if False:\n            return self.paused_left",
        "test_remaining_reports_paused_left",
    ),
    (
        "rejoin 的「找不到这个名字」守卫被拆 → 任何名字都走后续分支",
        "        if p is None:\n            raise GameError(\"这里没有这个名字的玩家。\")",
        "        if p is None and False:\n            raise GameError(\"这里没有这个名字的玩家。\")",
        "test_rejoin_rejects_unknown_name",
    ),
    (
        "rejoin_status 的「未知请求」守卫被拆 → 任何 rid 都走后续分支",
        "        if req is None:\n            raise GameError(\"未知请求。\")",
        "        if req is None and False:\n            raise GameError(\"未知请求。\")",
        "test_rejoin_status_rejects_unknown_id",
    ),
    (
        "set_character 的「未知角色」守卫被拆 → 任何角色都接受",
        "        if role not in roles:\n            raise GameError(\"未知角色。\")",
        "        if role not in roles and False:\n            raise GameError(\"未知角色。\")",
        "test_set_character_validates_role_and_drunk",
    ),
    (
        "set_character 的「醉鬼必须信镇民」守卫被拆 → 醉鬼能信恶魔",
        "            if shown not in roles or roles[shown].type != \"townsfolk\":\n"
        "                raise GameError(\"醉鬼必须相信自己是镇民。\")",
        "            if False:\n"
        "                raise GameError(\"醉鬼必须相信自己是镇民。\")",
        "test_set_character_validates_role_and_drunk",
    ),
    (
        "set_character 的「角色变了」通知被拆 → 局中改角色玩家不知情",
        "        if self.phase not in (\"lobby\", \"setup\") and changed:\n"
        "            p.note(\"说书人\", f\"你的角色变了。你现在是{roles[shown].name}。\"",
        "        if False:\n"
        "            p.note(\"说书人\", f\"你的角色变了。你现在是{roles[shown].name}。\"",
        "test_set_character_validates_role_and_drunk",
    ),
    (
        "_fits 的「候选不足时缩小 pick」被拆 → pick 不缩",
        "            t[\"pick\"] = len(t[\"candidates\"])\n        if t[\"kind\"] == \"player_character\" and not t[\"candidates\"]:",
        "            pass  # BROKEN\n        if t[\"kind\"] == \"player_character\" and not t[\"candidates\"]:",
        "test_fits_shrinks_or_drops_starved_choices",
    ),
    (
        "_fits 的「无候选 + 不允许空 → 丢弃」被拆 → 永远保留",
        "            if not t[\"candidates\"]:\n                return bool(t.get(\"allow_none\"))",
        "            if not t[\"candidates\"]:\n                return True",
        "test_fits_shrinks_or_drops_starved_choices",
    ),
    (
        "_fits 的 player_character 无候选丢弃被拆 → 永远保留",
        "        if t[\"kind\"] == \"player_character\" and not t[\"candidates\"]:\n            return False",
        "        if t[\"kind\"] == \"player_character\" and not t[\"candidates\"]:\n            return True",
        "test_fits_shrinks_or_drops_starved_choices",
    ),
    (
        "_need_narration 的阶段守卫被拆 → 叙述结束后还能访问",
        "        if self.phase != \"day\" or self.stage != \"narration\" or n is None:\n"
        "            raise GameError(\"早晨的故事结束了。\")",
        "        if False:\n"
        "            raise GameError(\"早晨的故事结束了。\")",
        "test_narration_rejects_after_the_story_ends",
    ),
    (
        "slayer_claim 的「已声明过」守卫被拆 → 能无限声明",
        "        if p.slayer_claimed:\n            raise GameError(\"你已经声明过猎人射击了。\")",
        "        if p.slayer_claimed and False:\n            raise GameError(\"你已经声明过猎人射击了。\")",
        "test_slayer_claim_rejects_a_second_shot",
    ),
    (
        "advance 的 setup 分支被拆 → setup 阶段 advance 不会开局",
        "        if self.phase == \"setup\":\n            self.begin_game()",
        "        if self.phase == \"setup\":\n            pass  # BROKEN",
        "test_advance_from_setup_begins_the_game",
    ),
]


def clear_caches():
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def run(test_name):
    # 变异可能恰好与原文同长（例如 `self.winner = "nobody"` 和 `self.winner = "good"`
    # 长度差 3 但加上引号后长度差仍可能同长），加上同秒 mtime，CPython 会直接吃旧
    # .pyc——所以每次跑之前清掉 src 下全部 __pycache__，并禁止再写新的。
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    r = subprocess.run(
        [VENV_PY, "-m", "pytest",
         f"tests/test_engine_boundaries.py::{test_name}", "-q",
         "-p", "no:cacheprovider"],
        cwd=project_root, capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode == 0, r.stdout + r.stderr


def main():
    original = GAME.read_text(encoding="utf-8")
    ok = True
    try:
        for what, old, new, must_fail in MUTATIONS:
            print(f"\n=== {what} ===")
            if old not in original:
                print(f"  ✗ 原串未找到，变异无效（改写已过时？）：{old[:60]!r}")
                ok = False
                continue
            GAME.write_text(original.replace(old, new, 1), encoding="utf-8")
            clear_caches()
            try:
                passed, out = run(must_fail)
                if passed:
                    print(f"  ✗ {must_fail} 仍然通过，测试没有判别力")
                    ok = False
                else:
                    print(f"  ✓ {must_fail} 变红")
            finally:
                # 每条变异跑完立刻还原本文件：跨变异会互相残留。
                GAME.write_text(original, encoding="utf-8")
                clear_caches()
    finally:
        GAME.write_text(original, encoding="utf-8")
        clear_caches()
    print("\n" + ("✓ 全部反向控制通过：每条守卫都拆得掉，测试抓得到。"
                  if ok else "✗ 有反向控制未通过，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
