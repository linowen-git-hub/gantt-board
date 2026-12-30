"""驗收程式與停下檢查的測試。執行：python -m unittest -v test_gantt
全部用子行程呼叫真正的指令列入口；不開瀏覽器、不連網，只寫暫存資料夾。"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BLOCK = re.compile(r'(<script type="application/json" id="board">)(.*?)(</script>)', re.S)
STATUSES = {"done", "doing", "needs_you", "queued", "blocked"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="claude_gantt_")
        self.addCleanup(self.tmp.cleanup)
        self.board = os.path.join(self.tmp.name, "board.html")
        self.draft = os.path.join(self.tmp.name, "board.draft.html")
        self.env = dict(os.environ, GANTT_BOARD=self.board, GANTT_NO_BROWSER="1", PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("GANTT_SCOPE", None)

    def run_py(self, script, *args, stdin=None):
        return subprocess.run([sys.executable, os.path.join(HERE, script), *args], env=self.env,
                              input=stdin, capture_output=True, text=True, encoding="utf-8")

    def gate(self, *args, code=0):
        p = self.run_py("gantt_gate.py", *args)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def write(self, path, text):
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def data(self, path):
        return json.loads(BLOCK.search(self.read(path)).group(2))

    def edit(self, fn):
        d = self.data(self.draft)
        fn(d)
        new = json.dumps(d, ensure_ascii=False, indent=1)
        self.write(self.draft, BLOCK.sub(lambda m: m[1] + new + m[3], self.read(self.draft)))


class GateTest(Base):
    def setUp(self):
        super().setUp()
        self.gate("init")
        self.gate("stage")

    def test_example_has_all_statuses(self):
        d = self.data(os.path.join(HERE, "template.html"))
        self.assertEqual({t["status"] for p in d["projects"] for t in p["tasks"]}, STATUSES)
        self.assertTrue(d["todos"] and d["decisions"])

    def test_normal_edit_passes(self):
        self.edit(lambda d: d["projects"][0]["tasks"][0].update(note="改過的說明"))
        self.gate("apply")
        d = self.data(self.board)
        self.assertEqual(d["projects"][0]["tasks"][0]["note"], "改過的說明")
        stamp = dt.datetime.strptime(d["updated"], "%Y-%m-%d %H:%M")
        self.assertLess(abs((dt.datetime.now() - stamp).total_seconds()), 120)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "board.bak.html")))
        self.assertFalse(os.path.exists(self.draft))

    def test_missing_item_blocked(self):
        before = self.read(self.board)
        for key in ("todos", "decisions", "requests"):
            self.gate("stage", "--force")
            gone = self.data(self.draft)[key][0]
            self.edit(lambda d: d[key].pop(0))
            self.assertIn(gone.get("id") or gone["req"], self.gate("apply", code=1))
        self.gate("stage", "--force")
        self.edit(lambda d: d["projects"][0]["tasks"].pop())
        self.gate("apply", code=1)
        self.assertEqual(self.read(self.board), before)

    def test_bad_json_blocked(self):
        before = self.read(self.board)
        self.write(self.draft, self.read(self.draft).replace('"todos":', '"todos"', 1))
        self.assertIn("JSON", self.gate("apply", code=1))
        self.assertEqual(self.read(self.board), before)

    def test_named_delete_passes(self):
        gone = self.data(self.draft)["projects"][0]["tasks"][-1]["id"]
        self.edit(lambda d: d["projects"][0]["tasks"].pop())
        self.gate("apply", "--allow-delete", gone)
        self.assertNotIn(gone, [t["id"] for t in self.data(self.board)["projects"][0]["tasks"]])

    def test_bad_status_date_duplicate_blocked(self):
        for change in ({"status": "maybe"}, {"start": "2026/01/01"}, {"end": "2000-01-01"}):
            self.gate("stage", "--force")
            self.edit(lambda d: d["projects"][0]["tasks"][0].update(change))
            self.gate("check", code=1)
        self.gate("stage", "--force")
        self.edit(lambda d: d["todos"].append(dict(d["todos"][0])))
        self.gate("check", code=1)

    def test_layout_change_needs_flag(self):
        self.write(self.draft, self.read(self.draft).replace('id="chart"', 'id="chart2"'))
        self.gate("check", code=1)
        self.write(self.draft, self.read(self.draft).replace('id="chart2"', 'id="chart"').replace("<h1>", "<h1>我的"))
        self.gate("check", code=1)
        self.gate("check", "--allow-layout")

    def test_board_changed_after_stage_blocked(self):
        self.write(self.board, self.read(self.board) + "\n")
        self.assertIn("stage", self.gate("apply", code=1))

    def test_browser_check_skips_without_playwright(self):
        code = ("import sys; sys.modules['playwright'] = None; sys.path.insert(0, sys.argv[1]); "
                "import gantt_gate; print(gantt_gate.browser_check('x', {}))")
        env = dict(self.env)
        env.pop("GANTT_NO_BROWSER")
        p = subprocess.run([sys.executable, "-c", code, HERE], env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        self.assertIn("None", p.stdout, p.stderr)

    def test_init_empty_and_no_overwrite(self):
        self.gate("init", code=1)
        os.remove(self.board)
        self.gate("init", "--empty")
        d = self.data(self.board)
        self.assertEqual((d["todos"], d["decisions"], d["projects"], d["requests"]), ([], [], [], []))


class HookTest(Base):
    def setUp(self):
        super().setUp()
        self.gate("init", "--empty")

    def hook(self, mode, **data):
        payload = dict({"session_id": "s1", "cwd": self.tmp.name}, **data)
        p = self.run_py("gantt_hook.py", mode, stdin=json.dumps(payload))
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def ask(self, text="請整理資料"):
        ctx = self.hook("userprompt", prompt=text)["hookSpecificOutput"]["additionalContext"]
        return re.search(r"r\d+", ctx).group(0)

    def log_and_apply(self, rid):
        self.gate("stage")
        self.edit(lambda d: d["requests"].append({"id": "n-1", "req": rid, "text": "整理資料", "status": "doing"}))
        self.gate("apply")

    def test_unlogged_blocked_twice_then_released(self):
        rid = self.ask()
        for _ in range(2):
            out = self.hook("stop")
            self.assertEqual(out["decision"], "block")
            self.assertIn(rid, out["reason"])
        self.assertIsNone(self.hook("stop"))

    def test_logged_and_applied_passes(self):
        self.log_and_apply(self.ask())
        self.assertIsNone(self.hook("stop"))

    def test_file_edit_after_apply_blocked(self):
        self.log_and_apply(self.ask())
        tr = os.path.join(self.tmp.name, "transcript.jsonl")
        later = dt.datetime.fromtimestamp(time.time() + 60, dt.timezone.utc).isoformat()

        def line(path):
            return json.dumps({"timestamp": later, "message": {"content": [
                {"type": "tool_use", "name": "Edit", "input": {"file_path": path}}]}}) + "\n"
        self.write(tr, line(self.draft))
        self.assertIsNone(self.hook("stop", transcript_path=tr))
        self.write(tr, line(os.path.join(HERE, "somewhere.py")))
        self.assertIn("最後一次動作", self.hook("stop", transcript_path=tr)["reason"])

    def test_direct_edit_blocked(self):
        self.log_and_apply(self.ask())
        self.write(self.board, self.read(self.board) + "\n")
        self.assertIn("沒經過驗收", self.hook("stop")["reason"])

    def test_ack_releases(self):
        rid = self.ask("哈囉")
        self.run_py("gantt_hook.py", "ack", rid, "閒聊")
        self.assertIsNone(self.hook("stop"))

    def test_off_scope_and_notifications_ignored(self):
        self.assertIsNone(self.hook("userprompt", prompt="<task-notification>done</task-notification>"))
        self.env["GANTT_SCOPE"] = os.path.join(self.tmp.name, "only-here")
        self.assertIsNone(self.hook("userprompt", prompt="hi"))
        self.env.pop("GANTT_SCOPE")
        self.write(os.path.join(self.tmp.name, "OFF"), "")
        self.assertIsNone(self.hook("userprompt", prompt="hi"))

    def test_secret_masked_and_bad_input_fails_open(self):
        self.ask("key sk-" + "a1" * 20)
        self.assertNotIn("a1a1", self.read(os.path.join(self.tmp.name, "requests.jsonl")))
        p = self.run_py("gantt_hook.py", "stop", stdin="not json")
        self.assertEqual((p.returncode, p.stdout), (0, ""))


class SkillDocTest(unittest.TestCase):
    def test_tidy_section_and_no_private_references(self):
        with open(os.path.join(HERE, "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        section = re.search(r"^## 整理（.*?(?=^## |\Z)", text, re.M | re.S)
        self.assertIsNotNone(section, "SKILL.md 缺少「整理」一節")
        for word in ("stage", "apply", "--allow-delete", "你要做的事", "等你決定", "背景", "最後更新"):
            self.assertIn(word, section.group(0))
        # 拆開寫，全資料夾搜尋這些字時才不會搜到測試自己
        for word in ("claude" + ".ai", "arti" + "fact", "in" + "box", "msg" + "done", "C:" + "\\", "Users" + "\\"):
            self.assertNotIn(word, text.lower() if word.islower() else text)


if __name__ == "__main__":
    unittest.main()
