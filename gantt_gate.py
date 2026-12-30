"""甘特圖驗收關卡：改副本 → 檢查 → 通過才換掉正式檔。只用標準庫。

用法：
  gantt_gate.py init [--empty]   第一次使用：建立正式檔（--empty 不帶範例資料）
  gantt_gate.py stage [--force]  複製正式檔成副本 board.draft.html（--force 蓋掉舊副本）
  gantt_gate.py check [選項]     只檢查副本
  gantt_gate.py apply [選項]     檢查通過 → 蓋上電腦時間 → 備份 → 換掉正式檔
選項：--allow-delete <id>（可重複，明確指定要刪的項目）、--allow-layout（這次有改版面）、
      --no-browser（不跑瀏覽器檢查；環境變數 GANTT_NO_BROWSER=1 同效）
結束碼：0＝通過；1＝沒過；2＝用法錯誤。
正式檔位置：環境變數 GANTT_BOARD，預設 ~/.claude/gantt-board/board.html
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BLOCK = re.compile(r'(<script type="application/json" id="board">)(.*?)(</script>)', re.S)
STATUSES = ("done", "doing", "needs_you", "queued", "blocked")
CONTAINERS = ("updated", "todos", "decisions", "chart", "requests")
FIELDS = {  # 區塊: (必填文字欄, 必填清單欄)
    "todos": (("id", "title"), ("steps",)),
    "decisions": (("id", "question", "recommend", "reply"), ("options",)),
    "projects": (("id", "name"), ("tasks",)),
    "tasks": (("id", "name", "status", "start", "end"), ()),
    "requests": (("id", "req", "text", "status"), ()),
}


def board_path():
    return os.path.abspath(os.path.expanduser(os.environ.get("GANTT_BOARD") or "~/.claude/gantt-board/board.html"))


def beside(name):
    return os.path.join(os.path.dirname(board_path()), name)


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def write(path, text):
    """先寫暫存檔再改名，中途失敗不會留下半個檔。"""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def load(html):
    """讀出版面裡的資料；讀不到丟 ValueError。"""
    blocks = BLOCK.findall(html)
    if len(blocks) != 1:
        raise ValueError(f"資料區塊應該剛好 1 個，找到 {len(blocks)} 個")
    try:
        data = json.loads(blocks[0][1])
    except ValueError as ex:
        raise ValueError(f"清單不是合法 JSON：{ex}") from None
    if not isinstance(data, dict):
        raise ValueError("JSON 最外層要是物件")
    return data


def items(data):
    """(區塊, 項目) 逐一列出，專案底下的細項也算。結構不對丟 ValueError。"""
    for key in ("todos", "decisions", "projects", "requests"):
        if not isinstance(data.get(key), list):
            raise ValueError(f"缺少清單 {key}")
        for it in data[key]:
            yield key, it
            if key == "projects" and isinstance(it, dict):
                for task in it.get("tasks") or []:
                    yield "tasks", task


def schema_errors(data):
    errors, seen = [], set()
    if data.get("unit", "day") not in ("day", "week", "month"):
        errors.append("unit 只能是 day／week／month")
    if not isinstance(data.get("updated"), str):
        errors.append("缺少 updated")
    for kind, it in items(data):
        texts, lists = FIELDS[kind]
        if not isinstance(it, dict):
            errors.append(f"{kind} 裡有不是物件的項目")
            continue
        name = it.get("id") or "(沒有 id)"
        errors += [f"{kind} {name}：缺少 {k}" for k in texts if not (isinstance(it.get(k), str) and it[k])]
        errors += [f"{kind} {name}：{k} 要是清單" for k in lists if not isinstance(it.get(k), list)]
        if name in seen:
            errors.append(f"id 重複：{name}")
        seen.add(name)
        if kind == "tasks":
            if it.get("status") not in STATUSES:
                errors.append(f"{name}：status 只能是 {'／'.join(STATUSES)}")
            try:
                start, end = (dt.datetime.strptime(str(it.get(k)), "%Y-%m-%d") for k in ("start", "end"))
                if end < start:
                    errors.append(f"{name}：end 早於 start")
            except ValueError:
                errors.append(f"{name}：日期要寫 YYYY-MM-DD")
    return errors


def browser_check(path, data):
    """選用：有裝 Playwright 才跑。回傳 (True／False／None＝跳過, 說明)。"""
    if os.environ.get("GANTT_NO_BROWSER"):
        return None, "已指定不跑瀏覽器檢查"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, "沒有安裝 Playwright"
    want = {"[data-task]": sum(len(p["tasks"]) for p in data["projects"]),
            "[data-card]": len(data["todos"]), "[data-decision]": len(data["decisions"])}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.route(re.compile(r"^https?://"), lambda route: route.abort())
                page.goto(pathlib.Path(path).as_uri())
                got = {sel: page.locator(sel).count() for sel in want}
            finally:
                browser.close()
    except Exception as ex:  # 例如沒下載瀏覽器本體
        return None, f"瀏覽器啟動或操作失敗（{type(ex).__name__}）"
    if errors or got != want:
        return False, f"頁面錯誤 {errors[:3]}；畫面項目數 {got}，應為 {want}"
    return True, f"畫面項目數相符 {got}"


def check(allow_delete=(), allow_layout=False, use_browser=True):
    """回傳 (是否通過, 被刪掉的要求列)。過程直接印出。"""
    board, draft = board_path(), beside("board.draft.html")
    if not os.path.exists(draft):
        print("✘ 沒有副本，先跑 stage")
        return False, []
    try:
        if json.loads(read(beside("draft.json")))["base"] != sha(board):
            print("✘ stage 之後正式檔被改過，重新 stage --force 再改一次")
            return False, []
        old_html, new_html = read(board), read(draft)
        old, new = load(old_html), load(new_html)
        errors = schema_errors(new)
        before = {it["id"]: it for _, it in items(old) if isinstance(it, dict) and it.get("id")}
    except (OSError, KeyError, ValueError) as ex:
        print(f"✘ {ex}")
        return False, []
    if errors:
        print("\n".join(f"✘ {e}" for e in errors))
        return False, []
    print("✔ 清單是合法 JSON，欄位、狀態、日期、id 正確")
    after = {it["id"] for _, it in items(new)}
    gone = [i for i in before if i not in after]
    ok = True
    blocked = [i for i in gone if i not in allow_delete]
    if blocked:
        ok = False
        print(f"✘ 項目不見了：{'、'.join(blocked)}（確定要刪就加 --allow-delete <id>）")
    else:
        print(f"✔ 沒有誤刪（原 {len(before)} 項、現 {len(after)} 項、指定刪除 {len(gone)} 項）")
    missing = [c for c in CONTAINERS if f'id="{c}"' not in new_html]
    if missing:
        ok = False
        print(f"✘ 版面缺少區塊：{'、'.join(missing)}")
    if not allow_layout and BLOCK.sub("", old_html) != BLOCK.sub("", new_html):
        ok = False
        print("✘ 資料區塊以外的版面被改過（真的要改版面就加 --allow-layout）")
    if ok and use_browser:
        result, why = browser_check(draft, new)
        ok = result is not False
        print(f"{'－ 跳過瀏覽器檢查' if result is None else '✔ 瀏覽器' if result else '✘ 瀏覽器'}：{why}")
    elif ok:
        print("－ 跳過瀏覽器檢查：已指定 --no-browser")
    return ok, [before[i] for i in gone if "req" in before[i]]


def publish(text):
    """寫正式檔並記下驗收紀錄（停下檢查靠它判斷有沒有更新、有沒有被直接改）。"""
    board = board_path()
    write(board, text)
    write(beside("applied.json"), json.dumps({"ts": time.time(), "sha": sha(board)}))


def stamp(html, data):
    data["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    body = json.dumps(data, ensure_ascii=False, indent=1).replace("</", "<\\/")
    return BLOCK.sub(lambda m: f"{m[1]}\n{body}\n{m[3]}", html)


def cmd_init(empty):
    board = board_path()
    if os.path.exists(board):
        print(f"正式檔已存在，不覆蓋：{board}")
        return 1
    os.makedirs(os.path.dirname(board), exist_ok=True)
    html = read(os.path.join(HERE, "template.html"))
    data = load(html)
    if empty:
        data.update(todos=[], decisions=[], projects=[], requests=[])
    publish(stamp(html, data))
    print(f"已建立 {board}")
    return 0


def cmd_stage(force):
    board, draft = board_path(), beside("board.draft.html")
    if not os.path.exists(board):
        print("沒有正式檔，先跑 init")
        return 1
    if os.path.exists(draft) and not force:
        print(f"副本已存在（要丟掉舊副本加 --force）：{draft}")
        return 1
    shutil.copyfile(board, draft)
    write(beside("draft.json"), json.dumps({"base": sha(board)}))
    print(f"副本：{draft}")
    return 0


def cmd_apply(args):
    ok, dropped = check(args.allow_delete, args.allow_layout, not args.no_browser)
    if not ok:
        print("沒通過，正式檔沒有變動")
        return 1
    board, draft = board_path(), beside("board.draft.html")
    html = read(draft)
    data = load(html)
    shutil.copyfile(board, beside("board.bak.html"))
    publish(stamp(html, data))
    os.remove(draft)
    # 指定刪掉的要求列：記為已銷帳，停下檢查才不會說它沒登記
    left = {r["req"] for r in data["requests"]}
    with open(beside("acks.jsonl"), "a", encoding="utf-8") as f:
        for row in dropped:
            if row["req"] not in left:
                f.write(json.dumps({"id": row["req"], "reason": "指定刪除"}, ensure_ascii=False) + "\n")
    print(f"✔ 已換掉正式檔（{data['updated']}），上一版在 {beside('board.bak.html')}")
    return 0


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="甘特圖驗收關卡")
    ap.add_argument("cmd", choices=("init", "stage", "check", "apply"))
    ap.add_argument("--empty", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--allow-delete", action="append", default=[], metavar="ID")
    ap.add_argument("--allow-layout", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "init":
        return cmd_init(args.empty)
    if args.cmd == "stage":
        return cmd_stage(args.force)
    if args.cmd == "apply":
        return cmd_apply(args)
    return 0 if check(args.allow_delete, args.allow_layout, not args.no_browser)[0] else 1


if __name__ == "__main__":
    sys.exit(main())
