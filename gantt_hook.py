"""甘特圖停下前檢查（Claude Code hook）。只用標準庫、不連網。

  gantt_hook.py userprompt     UserPromptSubmit：記下使用者每則訊息的編號
  gantt_hook.py stop           Stop：下列情形擋下（同一組問題最多擋 2 次）
                                 1. 交代的事沒登記到甘特圖
                                 2. 最後一則訊息或最後一次改檔之後，甘特圖沒更新
                                 3. 正式檔沒經過 gantt_gate.py 就被改了
  gantt_hook.py ack <id> <原因>  不需要上甘特圖的訊息（例如閒聊）手動銷帳

停用：在甘特圖資料夾建立名為 OFF 的檔案。
只在某個資料夾底下的對話啟用：設環境變數 GANTT_SCOPE。
任何例外一律放行（結束碼 0），hook 壞掉不會卡住你的對話。
"""
import datetime as dt
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gantt_gate as gate  # noqa: E402

MAX_BLOCKS = 2
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SECRET = re.compile(r"(?:sk-|ghp_|gho_|github_pat_|xox[bp]-|AIza|AKIA)[A-Za-z0-9_\-]{12,}"
                    r"|(?=[A-Za-z0-9_\-+=]*\d)[A-Za-z0-9_\-+=]{32,}"
                    r"|(?i:(?<=password[:=])|(?<=密碼[:：=]))\s*\S+")


def read_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return [d for d in out if isinstance(d, dict)]


def append(name, rec):
    with open(gate.beside(name), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def in_scope(data):
    scope = os.environ.get("GANTT_SCOPE")
    if not scope:
        return True
    norm = lambda p: os.path.normcase(os.path.abspath(os.path.expanduser(p))).rstrip("\\/")
    cwd, scope = norm(str(data.get("cwd") or ".")), norm(scope)
    return cwd == scope or cwd.startswith(scope + os.sep)


def userprompt(data):
    text = str(data.get("prompt") or "")
    head = text.lstrip()
    if (not head or "<task-notification>" in text or head.startswith("[SYSTEM NOTIFICATION")
            or "Stop hook feedback" in text):
        return None
    rid = f"r{int(time.time() * 1000)}"
    # 先遮再截，避免金鑰被截短後遮不到
    clean = SECRET.sub("***", text[:2000])[:200].encode("utf-8", "replace").decode("utf-8")
    append("requests.jsonl", {"id": rid, "ts": time.time(), "session": str(data.get("session_id") or ""),
                              "text": clean})
    ctx = (f"這則訊息登記為 {rid}。停下前照 gantt-board skill 更新甘特圖：在 requests 清單加一列 "
           f'"req": "{rid}"（一則多件就拆多列，req 相同），再用 gantt_gate.py apply。')
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ctx}}


def last_edit(transcript):
    """對話紀錄裡最後一次改檔工具的時間；改甘特圖資料夾裡的檔不算。
    只看改檔工具，用指令（Bash 等）改的檔看不到。"""
    last = 0
    home = os.path.normcase(os.path.dirname(gate.board_path())) + os.sep
    if not transcript or not os.path.exists(transcript):
        return last
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"tool_use"' not in line:
                continue
            try:
                d = json.loads(line)
                for c in d["message"]["content"]:
                    if c.get("type") != "tool_use" or c.get("name") not in EDIT_TOOLS:
                        continue
                    inp = c.get("input") or {}
                    target = str(inp.get("file_path") or inp.get("notebook_path") or "")
                    if not os.path.normcase(os.path.abspath(target)).startswith(home):
                        last = max(last, dt.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp())
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return last


def problems(data):
    """回傳 [(代號, 說明)]。"""
    session = str(data.get("session_id") or "")
    acked = {a.get("id") for a in read_jsonl(gate.beside("acks.jsonl"))}
    reqs = [r for r in read_jsonl(gate.beside("requests.jsonl"))
            if r.get("session") == session and r.get("id") not in acked]
    need = max([r.get("ts", 0) for r in reqs] + [last_edit(data.get("transcript_path"))])
    if not need:
        return []
    found = []
    try:
        logged = {r.get("req") for r in gate.load(gate.read(gate.board_path()))["requests"]}
        me = os.path.abspath(__file__).replace("\\", "/")
        for r in reqs:
            if r["id"] not in logged:
                found.append((r["id"], f"訊息 {r['id']} 還沒登記到甘特圖：{' '.join(r['text'].split())[:40]}"
                                       f"（不需要上圖就跑 python \"{me}\" ack {r['id']} <原因>）"))
    except (ValueError, KeyError, TypeError, AttributeError) as ex:
        found.append(("broken", f"甘特圖正式檔讀不懂：{ex}"))
    try:
        applied = json.loads(gate.read(gate.beside("applied.json")))
    except (OSError, ValueError):
        applied = {}
    if applied.get("sha") and applied["sha"] != gate.sha(gate.board_path()):
        found.append(("direct", "正式檔被直接改過，沒經過驗收：stage 後在副本改，再 apply"))
    if applied.get("ts", 0) < need:
        found.append(("stale", "最後一次動作（訊息或改檔）之後甘特圖還沒更新：stage → 改副本 → apply"))
    return found


def stop(data):
    found = problems(data)
    if not found:
        return None
    key = f"{data.get('session_id')}|{','.join(sorted(k for k, _ in found))}"
    try:
        state = json.loads(gate.read(gate.beside("hook_state.json")))
    except (OSError, ValueError):
        state = {}
    if state.get(key, 0) >= MAX_BLOCKS:
        return None
    state[key] = state.get(key, 0) + 1
    gate.write(gate.beside("hook_state.json"), json.dumps(state))  # 寫不進去就丟例外放行，避免無限擋
    return {"decision": "block", "reason": "\n".join(["【甘特圖收尾檢查】停下前請處理："] + [f"- {m}" for _, m in found])}


def main():
    try:
        for s in (sys.stdout, sys.stderr):
            s.reconfigure(encoding="utf-8", errors="replace")
        mode = sys.argv[1] if len(sys.argv) > 1 else ""
        if not os.path.exists(gate.board_path()) or os.path.exists(gate.beside("OFF")):
            return 0
        if mode == "ack":
            if len(sys.argv) < 4:
                print("用法：gantt_hook.py ack <id> <原因>（未寫入）")
                return 0
            append("acks.jsonl", {"id": sys.argv[2], "reason": " ".join(sys.argv[3:])[:200]})
            print(f"已銷帳 {sys.argv[2]}")
        elif mode in ("userprompt", "stop"):
            data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace"))
            if in_scope(data):
                out = {"userprompt": userprompt, "stop": stop}[mode](data)
                if out:
                    print(json.dumps(out, ensure_ascii=False))
    except Exception as ex:  # fail-open
        print(f"gantt_hook 略過：{type(ex).__name__}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
