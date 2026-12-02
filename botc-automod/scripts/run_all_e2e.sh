#!/bin/sh
# 9 个浏览器端到端检查，串行跑。前 6 个对着同一个新起的服务（127.0.0.1:8000），
# 由调用方先起好；后 3 个自己起服务，得给它们没人占的端口。
#
# 参数形状不统一，逐个核对过脚本本身（不是看注释猜的）：
#   ui/night_role/narrator/voice/rejoin 收完整 URL（argv[2]，用现成的服务）
#   agent_chat                          只收端口号（argv[2]，自己拼 BASE，仍用现成的服务）
#   arcade/archive                      收端口号，而且脚本内部 Popen 自己起一个服务
#                                         （arcade_check.py:31 / archive_check.py:30）
#   artist_ui                           只用 OUT，服务起在固定的 8777
#
# arcade/archive 曾经也收 8000——那正是共用服务的端口。两个服务抢一个端口的后果不是
# 报错而是「看起来在跑」：它们自己的子进程绑不上，检查就静默打到共用服务上，于是
# 「删掉房间后房主回到首页」「pool shot reached the server」这两个检查随机失败，
# 而单独拿一个空端口跑都是全绿。所以这两个必须另给端口。
set -u
BASE="http://127.0.0.1:8000"
PORT="8000"
OUT="${BOTC_E2E_OUT:-temp/e2e}"
mkdir -p "$OUT"
LOG="${BOTC_E2E_LOG:-$OUT/e2e_all.log}"
: > "$LOG"
pass=0; fail=0
run() {
  s="$1"; shift
  echo "=== $s ===" >> "$LOG"
  if PYTHONUTF8=1 uv run python "scripts/$s.py" "$@" >> "$LOG" 2>&1; then
    echo "  PASS $s" >> "$LOG"; pass=$((pass+1)); echo "  PASS $s"
  else
    echo "  FAIL $s" >> "$LOG"; fail=$((fail+1)); echo "  FAIL $s"
  fi
}
# 让内核挑一个空端口。raciness 在这里无所谓：挑完到 bind 之间就那么一下。
free_port() {
  uv run python -c "import socket;s=socket.socket();s.bind(('127.0.0.1',0));print(s.getsockname()[1]);s.close()"
}
ARCADE_PORT="$(free_port)"
ARCHIVE_PORT="$(free_port)"
echo "自起服务的端口：arcade=$ARCADE_PORT archive=$ARCHIVE_PORT"
run ui_check            "$OUT/ui_check"            "$BASE" human
run night_role_check    "$OUT/night_role_check"    "$BASE"
run narrator_chat_check "$OUT/narrator_chat_check" "$BASE"
run voice_check         "$OUT/voice_check"         "$BASE"
run agent_chat_check    "$OUT/agent_chat_check"    "$PORT"
run rejoin_check        "$OUT/rejoin_check"        "$BASE"
run archive_check       "$OUT/archive_check"       "$ARCHIVE_PORT"
run arcade_check        "$OUT/arcade_check"        "$ARCADE_PORT"
run artist_ui_check     "$OUT/artist_ui_check"
echo "---- $pass pass / $fail fail ----" >> "$LOG"
echo "---- $pass pass / $fail fail ----"
