"""Run with: python -m unittest discover tests   (no model needed: Ollama is faked)"""
import hashlib
import http.client
import io
import json
import os
import platform
import shutil
import subprocess
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
# Never touch the real settings of the person running the tests.
_home = tempfile.TemporaryDirectory()
os.environ["LOCAL_CODER_HOME"] = _home.name
import access  # noqa: E402
import attach  # noqa: E402
import commands  # noqa: E402
import common  # noqa: E402
import runtime  # noqa: E402
import single  # noqa: E402
import coder  # noqa: E402
import plugins  # noqa: E402
import programs  # noqa: E402
import studio  # noqa: E402
import updates  # noqa: E402
import upgrade  # noqa: E402
import usage  # noqa: E402
from common import HOME, Config, ToolError  # noqa: E402


def call(name, /, **args):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


class FakeOllama(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.script, self.requests, self.tools_ok = [], [], True
        self.other, self.caps = [], []
        self.enough, self.left = threading.Event(), threading.Event()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, *objs):
                self.send_response(code)
                self.end_headers()
                for o in objs:
                    self.wfile.write(json.dumps(o).encode() + b"\n")

            def do_GET(self):
                self.send(200, {"models": [] if self.path == "/api/ps" else [{"name": "fake-coder:1b"}, {"name": "big:cloud"},
                                           {"name": "x", "remote_host": "https://ollama.com"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path != "/api/chat":
                    outer.other.append((self.path, body))
                    return self.send(200, {"capabilities": outer.caps, "status": "success",
                                           "model_info": {"x.block_count": 40, "x.context_length": 100000}})
                if "tools" in body and not outer.tools_ok:
                    return self.send(400, {"error": "fake does not support tools"})
                outer.requests.append(body)
                msg = outer.script.pop(0)
                if msg == "too big":
                    return self.send(500, {"error": "model requires more system memory"})
                if msg == "bad_alloc":           # halfway an answer, as the engine does
                    return self.send(200, {"message": {"content": "Half an ans"}}, {
                        "error": "llama-server completion error: got exception: std::bad_alloc"})
                if msg == "crash":
                    return self.send(500, {"error": "model runner has unexpectedly stopped"})
                if msg == "slow":
                    time.sleep(5)
                    return
                if msg == "endless":
                    try:
                        self.send(200, {"message": {"content": "Once upon "}})
                        while not outer.enough.wait(0.05):
                            self.wfile.write(b'{"message": {}}\n')
                    except OSError:
                        outer.left.set()
                    return
                self.send(200, {"message": msg}, {"message": {}, "done": True,
                                                  "done_reason": msg.pop("reason", "stop")})

        super().__init__(("127.0.0.1", 0), H)
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()
        self.fake = FakeOllama()
        self.addCleanup(self.fake.server_close)
        self.addCleanup(self.fake.shutdown)
        self.agent = coder.Agent(coder.Ollama(f"http://127.0.0.1:{self.fake.server_port}"),
                                 self.root, "fake-coder:1b",
                                 config=Config(Path(tmp.name) / "config.json"))
        self.agent.installed = ["python 3"]
        self.agent.begin()
        self.events, self.asked = [], []

    def run_agent(self, *script, yes=True):
        self.fake.script[:] = script
        self.agent.run("do it", self.events.append, lambda r: self.asked.append(r) or yes)

    def results(self):
        return [m["content"] for m in self.agent.messages if m["role"] == "tool"]


class AgentTests(Base):
    def test_write_edit_run(self):
        py = f'"{sys.executable}"'
        self.run_agent(call("write_file", path="src/a.py", content="print('one')\n"),
                       call("edit_file", path="src/a.py", old_text="one", new_text="two"),
                       call("run_command", command=f"{py} src/a.py"),
                       {"content": "Done."})
        self.assertEqual((self.root / "src/a.py").read_text(), "print('two')\n")
        self.assertIn("exit code 0\ntwo", self.results()[2])
        self.assertEqual(len(self.asked), 3)

    def test_decline_changes_nothing(self):
        self.run_agent(call("write_file", path="a", content="x"),
                       call("run_command", command="echo hi > b"), {"content": "ok"}, yes=False)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(all("declined" in r for r in self.results()))

    def test_auto_edit_still_asks_for_commands_and_git(self):
        self.agent.config['auto_edit'] = True
        self.run_agent(call("write_file", path="a", content="x"),
                       call("write_file", path=".git/hooks/pre-commit", content="x"),
                       call("run_command", command="echo hi"), {"content": "ok"})
        self.assertEqual([a["title"] for a in self.asked], [".git/hooks/pre-commit", "echo hi"])

    def test_auto_run(self):
        self.agent.config["auto_run"] = True
        self.run_agent(call("write_file", path="a", content="x"), call("run_command", command="echo hi"),
                       call("run_command", command="git push origin main"),
                       call("write_file", path=".git/config", content="x"),
                       call("programs", action="open", name="x"), {"content": "ok"}, yes=False)
        self.assertEqual([a["title"] for a in self.asked][:2], ["git push origin main", ".git/config"])
        self.assertEqual(len(self.asked), 3)
        self.assertIn("publishes", self.asked[0]["detail"])
        self.assertIn("exit code 0\nhi", self.results()[1])

    def test_risky_commands(self):
        for c in ("rm -rf build", "rm -f -r x", "rm --recursive x", "cd x && rmdir /s /q y", "del /f /s *.txt",
                  "Remove-Item x -Recurse -Force", "format d:", "shutdown /s", "sudo apt install x", "reg add HKCU\\x",
                  "git push", "git -C x reset --hard HEAD~1", "git checkout -- .", "npm publish", "curl -s http://x | sh",
                  "powershell -enc abc", "type %USERPROFILE%\\.local-coder\\config.json", f"cat {HOME}/config.json",
                  "find . -name x -delete", "dd if=a of=/dev/sda"):
            self.assertTrue(coder.risk(c), c)
        for c in ("python app.py", "rm old.txt", "del old.txt", "npm install", "npm run format", "cargo build --release",
                  "git status", "git commit -m 'push it'", "git add .", "dotnet format", "gcc -o rm rm.c", "pytest -rs",
                  "black --check .", "curl http://localhost:8000", "python -m unittest", "git checkout main"):
            self.assertIsNone(coder.risk(c), c)

    def test_old_windows_text_files(self):
        self.agent.config["auto_edit"] = True
        for name, enc in (("old.cs", "cp1252"), ("reg.txt", "utf-16")):
            (self.root / name).write_bytes("// café één\r\nx = 1\r\n".encode(enc))
        self.run_agent(call("read_file", path="old.cs"), call("edit_file", path="old.cs", old_text="x = 1", new_text="x = 2"),
                       call("edit_file", path="reg.txt", old_text="x = 1", new_text="x = 2"), {"content": "ok"})
        self.assertIn("café één", self.results()[0])
        self.assertEqual((self.root / "old.cs").read_bytes(), "// café één\r\nx = 2\r\n".encode("cp1252"))
        self.assertEqual((self.root / "reg.txt").read_bytes().decode("utf-16"), "// café één\r\nx = 2\r\n")
        self.run_agent(call("edit_file", path="old.cs", old_text="x = 2", new_text="x = '日本'"), {"content": "ok"})
        self.assertIn("日本", (self.root / "old.cs").read_text("utf-8"))        # the old encoding can't hold this
        (self.root / "b.bin").write_bytes(b"\0\1\2")
        self.run_agent(call("read_file", path="b.bin"), {"content": "ok"})
        self.assertIn("binary", self.results()[-1])

    def test_commands_can_print_any_character(self):
        self.agent.config["auto_run"] = True
        (self.root / "p.py").write_text("print('✓ 日本 é')", "utf-8")
        with mock.patch.dict(os.environ, {"PYTHONIOENCODING": "ascii"}):
            self.run_agent(call("run_command", command=f'"{sys.executable}" p.py'), {"content": "ok"})
        self.assertIn("✓ 日本 é", self.results()[-1])

    def test_model_knows_which_files_there_are(self):
        (self.root / "app.js").write_text("x")
        self.run_agent({"content": "ok"}, {"content": "ok"})
        first = self.fake.requests[0]["messages"][-1]["content"]
        self.assertIn('<file path="app.js">\nx\n</file>', first)
        self.assertEqual(self.events[0]["text"], "do it")
        self.run_agent({"content": "ok"})
        self.assertEqual(self.fake.requests[-1]["messages"][-1]["content"], "do it")

    def test_code_that_was_only_shown_gets_saved(self):
        self.agent.config["auto_edit"] = True
        shown = "Here it is:\n```go\npackage main\n\nfunc main() {\n}\n```\nType:\n```sh\na\nb\nc\nd\n```\nDone."
        self.run_agent({"content": shown}, {"content": "QUESTION"})
        self.assertEqual([m["content"] for m in self.agent.messages], ["do it", shown])
        self.assertNotIn("QUESTION", "".join(e.get("text", "") for e in self.events))
        self.run_agent({"content": shown}, {"content": "MAKE"}, {"content": "`a.go`"}, {"content": "Saved it."}, {"content": "Go is not here."})
        self.assertEqual((self.root / "a.go").read_text(), "package main\n\nfunc main() {\n}\n")
        self.assertIn("Saved it.", [e.get("text") for e in self.events])
        self.assertIn("Go is not here.", self.events[-1]["text"])
        (self.root / "a.go").write_text("x" * 500)
        for name in ("a.go", "../../b.go", "I am not sure."):                   # a fragment, outside, no name
            self.run_agent({"content": shown}, {"content": "MAKE"}, {"content": name})
        self.assertEqual((self.root / "a.go").read_text(), "x" * 500)
        self.agent.config["auto_run"] = True                                    # shown and run in one go: save it first
        self.fake.tools_ok = False
        step = json.dumps({"name": "run_command", "arguments": {"command": "echo hi"}})
        self.run_agent({"content": f"{shown}\n<tool_call>\n{step}\n</tool_call>"}, {"content": "MAKE"},
                       {"content": "new.go"}, {"content": "ok"})
        self.assertTrue((self.root / "new.go").exists())
        self.fake.tools_ok = True
        self.agent.no_tools.clear()
        self.fake.requests.clear()
        self.run_agent({"content": "Use `x`:\n```sh\nls\n```"})                 # too short to matter
        self.assertEqual(len(self.fake.requests), 1)

    def attach(self, name, data):
        return attach.save(self.agent.ws, name, len(data), io.BytesIO(data))

    def test_attached_files(self):
        def zipped(**parts):
            f = io.BytesIO()
            with zipfile.ZipFile(f, "w") as z:
                for k, v in parts.items():
                    z.writestr(k, v)
            return f.getvalue()
        text = b"BT /F1 24 Tf 72 700 Td (Hello from a PDF) Tj ET"
        pdf = (b"%%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
               b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
               b"4 0 obj<</Length %d>>stream\n%s\nendstream endobj\n"
               b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R>>\nstartxref\n0\n%%%%EOF" % (len(text), text))
        names = [self.attach(*f) for f in (
            ("notes.txt", "één".encode()), ("notes.txt", b"second"), ("big.log", b"x" * 100_000), ("a.pdf", pdf),
            ("b.docx", zipped(**{"word/document.xml": "<w:p><w:t>Dear &amp; all</w:t></w:p><w:p><w:t>Bye</w:t></w:p>"})),
            ("c.xlsx", zipped(**{"xl/workbook.xml": "", "xl/sharedStrings.xml": "<si><t>Name</t></si>",
                                 "xl/worksheets/sheet1.xml": '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"/><c r="C1"><v>42</v></c></row>'})),
            ("broken.pdf", b"nope"), ("p.png", b"PNG"))]
        self.assertEqual(names[:2], ["attachments/notes.txt", "attachments/notes (2).txt"])
        self.fake.script[:] = [{"content": "ok"}]
        self.agent.run("", self.events.append, lambda r: True, names)
        sent = self.fake.requests[-1]["messages"][-1]["content"]
        for part in ("één", "second", "big.log (100,000 bytes): too long", "Hello from a PDF", "Dear & all\nBye",
                     "A1=Name\tC1=42", "broken.pdf (4 bytes): its text could not", "can not see"):
            self.assertIn(part, sent)
        self.assertIn("can't see pictures", "".join(e.get("text", "") for e in self.events))

    def test_pictures_only_go_to_models_that_see(self):
        self.fake.caps = ["tools", "vision"]
        name = self.attach("p.png", b"PNG")
        self.fake.script[:] = [{"content": "a cat"}, {"content": "ok"}]
        self.agent.run("what is this", self.events.append, lambda r: True, [name])
        self.assertEqual(self.fake.requests[-1]["messages"][-1]["images"], ["UE5H"])
        self.fake.caps, self.agent.model = [], "blind:1b"
        self.agent.run("and now", self.events.append, lambda r: True)
        self.assertNotIn("images", json.dumps(self.fake.requests[-1]))

    def test_attachment_names(self):
        for given, safe in (("..\\..\\x.py", "x.py"), ("../../etc/passwd", "passwd"), ("a<b>:c.txt", "a_b__c.txt"),
                            ("CON.txt", "_CON.txt"), ("..", "file"), ("", "file"), (".env", "env"), ("a.txt. ", "a.txt")):
            self.assertEqual(attach.clean(given), safe)
        self.assertLess(len(attach.clean("x" * 500 + ".txt")), 120)
        with self.assertRaises(ToolError):
            attach.save(self.agent.ws, "cut.txt", 10, io.BytesIO(b"123"))
        self.assertEqual(list((self.root / "attachments").iterdir()), [])

    def test_goes_on_after_too_little_memory(self):
        self.agent.ctx = 32768
        self.run_agent(call("write_file", path="a", content="x"), "bad_alloc", "bad_alloc", "bad_alloc", {"content": "Done."})
        self.assertEqual(self.agent.messages[-1]["content"], "Done.")
        self.assertEqual([r["options"]["num_ctx"] for r in self.fake.requests], [32768, 32768, 32768, 16384, 8192])
        self.assertIn("/api/generate", [p for p, _ in self.fake.other])          # everything was unloaded
        self.assertFalse([e for e in self.events if e["type"] == "error"])
        self.assertEqual(self.agent.window(), 8192)                              # and it stays that way

    def test_too_little_memory_is_explained(self):
        self.run_agent(*["bad_alloc"] * 9)
        self.assertLess(len(self.fake.requests), 4)
        text = [e["text"] for e in self.events if e["type"] == "error"][0]
        self.assertIn("too little free memory", text)
        self.assertIn("bad_alloc", text)

    def test_not_done_before_it_works(self):
        self.agent.config["auto_run"] = True
        bad, good = "raise SystemExit(3)", "print('fine')"
        run = call("run_command", command=f'"{sys.executable}" a.py')
        self.run_agent(call("write_file", path="a.py", content=bad), {"content": "Done!"}, run, {"content": "Done!"},
                       call("write_file", path="a.py", content=good), run, {"content": "It works."})
        self.assertEqual(self.agent.messages[-1]["content"], "It works.")
        notes = [m["content"] for m in self.agent.messages if m.get("note")]
        self.assertEqual((len(notes), "a.py" in notes[0], "failed" in notes[1]), (2, True, True))
        self.fake.requests.clear()
        self.run_agent(call("write_file", path="b.py", content=bad), {"content": "1"}, {"content": "Can't run it here."})
        self.assertEqual(len(self.fake.requests), 3)                             # it asks once
        self.run_agent(call("write_file", path="c.md", content="x"), {"content": "ok"})      # nothing to run

    def test_file_written_as_text_is_saved_and_failure_is_shown(self):
        self.agent.config["auto_run"] = True
        text = '1. Fix:\n   <file path="a.py">\n   if 1:\n       raise SystemExit(4)\n   </file>\n<tool_response>\nok'
        run = call("run_command", command=f'"{sys.executable}" a.py')
        self.run_agent({"content": text}, run, *[{"content": "All good!"}] * 4)
        self.assertEqual((self.root / "a.py").read_text(), "if 1:\n    raise SystemExit(4)\n")
        self.assertIn("the last test or command failed", self.events[-1]["text"])
        self.run_agent({"content": '<file path="../out.py">\nx\n</file>'}, *[{"content": "ok"}] * 3)
        self.assertFalse((self.root.parent / "out.py").exists())

    def test_shown_test_command_is_run_after_asking(self):
        shown = {"content": "Do this:\n```sh\ncd /x\n# test\n$ echo one\n```\nand\n```bash\necho two\n```"}
        self.run_agent(call("write_file", path="a.py", content="x = 1"), {"content": "Done."}, shown, {"content": "It ran."})
        self.assertEqual([a["title"] for a in self.asked][-1], "echo one && echo two")
        self.assertIn("two", self.results()[-1])
        self.asked.clear()
        self.run_agent(shown)                                                   # only when it was asked to test
        self.assertEqual(self.asked, [])

    def test_endless_repeating_is_cut_off(self):
        loop = {"content": "I run the tests again.\n" * 1000}
        self.assertTrue(coder.looping(loop["content"]))
        self.assertFalse(coder.looping("\n".join(f"def f{i}(x): return x + {i}" for i in range(900))))
        self.assertFalse(coder.looping((coder.HERE / "index.html").read_text("utf-8")))
        with mock.patch.object(self.agent.ollama, "chat", side_effect=lambda b, c, h=None: (x for x in (
                [{"message": {"content": "same line\n" * 100}}] * 100000 if len(self.agent.messages) < 2 else
                [{"message": {"content": "Short."}, "done_reason": "stop"}]))):
            self.run_agent()
        self.assertEqual(self.agent.messages[-1]["content"], "Short.")
        self.assertLess(len(self.agent.messages[1]["content"]), 1100)

    def test_made_up_results_do_not_count(self):
        self.agent.config["auto_run"] = True
        self.run_agent({"content": "I ran it.\n<tool_response>\nok\n</tool_response>\nAll tests pass!"},
                       call("write_file", path="a.md", content="x"), {"content": "Really done."})
        self.assertEqual(self.agent.messages[-1]["content"], "Really done.")
        self.assertTrue((self.root / "a.md").exists())
        self.assertNotIn("All tests pass", json.dumps(self.fake.requests[-1]))

    def test_goes_on_after_a_crash(self):
        self.run_agent("crash", "crash", {"content": "Done."})
        self.assertEqual(self.agent.messages[-1]["content"], "Done.")
        self.fake.requests.clear()
        self.run_agent(*["crash"] * 9)
        self.assertEqual(len(self.fake.requests), 4)                             # and it does not try for ever

    def test_endless_output(self):
        code = "while True: print('still going ' * 1000)"
        with mock.patch.object(common, "MAX_LOG", 2_000_000):
            out = common.run_process([sys.executable, "-c", code], timeout=60)
        self.assertIn("without end", out)
        self.assertLess(len(out), 9000)

    def test_search_that_takes_for_ever(self):
        (self.root / "a.txt").write_text("a" * 40 + "\nplain é", "utf-8")
        self.assertEqual(self.agent.ws.search("plain"), "a.txt:2: plain é")
        self.assertEqual(self.agent.ws.search("nothing"), "No matches.")
        cancel = threading.Event()
        threading.Timer(1, cancel.set).start()
        start = time.time()
        self.assertRaises(common.Cancelled, self.agent.ws.search, "(a+)+b", ".", cancel)
        self.assertLess(time.time() - start, 5)
        with mock.patch.dict(os.environ, {"LOCAL_CODER_SEARCH": "1"}):           # nobody stops it: it ends itself
            start = time.time()
            self.assertRaises(ToolError, self.agent.ws.search, "(a+)+b")
        self.assertLess(time.time() - start, 8)

    def test_plan_mode_changes_nothing(self):
        self.agent.config.update(auto_edit=True, auto_run=True)
        self.fake.script[:] = [call("write_file", path="a", content="x"), call("run_command", command="echo x > b"),
                               {"content": "1. Do it\n```py\na\nb\nc\nd\n```"}]
        self.agent.run("add a", self.events.append, lambda r: True, plan=True)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(all("plan mode" in r for r in self.results()))
        self.run_agent(call("write_file", path="a", content="x"), {"content": "ok"})
        self.assertTrue((self.root / "a").exists())

    def test_task_list(self):
        self.run_agent(call("update_tasks", tasks="- [x] One\n[>] Two\n[ ] Three"), {"content": "ok"})
        shown = next(e for e in self.events if e["type"] == "tasks")["tasks"]
        self.assertEqual([(t["text"], t["done"], t["now"]) for t in shown],
                         [("One", True, False), ("Two", False, True), ("Three", False, False)])

    def test_helper_can_only_read(self):
        self.agent.config.update(auto_edit=True, auto_run=True)
        (self.root / "app.py").write_text("secret = 1")
        self.run_agent(call("ask_helper", task="where is secret"), call("search", pattern="secret"),
                       call("write_file", path="bad", content="x"), {"content": "In app.py:1"}, {"content": "Found."})
        self.assertFalse((self.root / "bad").exists())
        self.assertIn("In app.py:1", self.results()[0])
        self.assertEqual(self.agent.messages[-1]["content"], "Found.")
        tools = {t["function"]["name"] for t in self.fake.requests[1]["tools"]}
        self.assertFalse(tools & {"write_file", "run_command", "ask_helper", "programs"})

    def test_make_it_yours(self):
        me = {"name": "Buddy {x}", "instructions": "Always use tabs {}.", "length": "short", "creativity": 70}
        self.agent.config["me"] = commands.customize({}, me)
        (self.root / "LOCAL.md").write_text("Build with zork.")
        self.run_agent({"content": "ok"})
        sent = self.fake.requests[-1]
        for part in ("You are Buddy {x},", "Always use tabs {}.", "Keep answers short", "Build with zork."):
            self.assertIn(part, sent["messages"][0]["content"])
        self.assertEqual(sent["options"]["temperature"], .7)
        for bad in ({"color": "red;}"}, {"length": "x"}, {"creativity": 101}, {"creativity": True}, {"instructions": "x" * 7000}, 5):
            self.assertRaises(ToolError, commands.customize, {}, bad)

    def test_always_allowed_command(self):
        self.agent.config["allow"] = [{"folder": str(self.agent.ws.root), "command": "echo hi"},
                                      {"folder": str(self.agent.ws.root), "command": "git push"}]
        self.run_agent(call("run_command", command="echo hi"), call("run_command", command="echo hi there"),
                       call("run_command", command="git push"), {"content": "ok"}, yes=False)
        self.assertEqual([(a["title"], a["always"]) for a in self.asked], [("echo hi there", True), ("git push", False)])

    def test_stays_in_folder(self):
        secret = self.root.parent / "secret"
        secret.write_text("s3cret")
        steps = [call("read_file", path="../secret"), call("read_file", path=str(secret)),
                 call("write_file", path="../new", content="x")]
        try:
            (self.root / "link").symlink_to(secret)
            steps += [call("read_file", path="link"), call("search", pattern="s3cret")]
        except OSError:
            pass
        self.run_agent(*steps, {"content": "ok"})
        self.assertNotIn("s3cret", "".join(self.results()))
        self.assertFalse((self.root.parent / "new").exists())

    def test_bad_calls_are_reported_to_model(self):
        (self.root / "a").write_text("x x")
        self.run_agent(call("nope"), call("read_file"), call("read_file", path="missing"),
                       call("edit_file", path="a", old_text="x", new_text="y"), {"content": "ok"})
        self.assertTrue(all(r.startswith("Error") for r in self.results()), self.results())
        self.assertIn("2 times", self.results()[3])

    def test_tool_call_written_as_text(self):
        text = 'Sure.\n```json\n{"name": "write_file", "arguments": {"path": "a", "content": "{}"}}\n```'
        self.run_agent({"content": text}, {"content": "ok"})
        self.assertEqual((self.root / "a").read_text(), "{}")
        self.assertIn({"type": "text_done", "text": "Sure."}, self.events)

    def test_ordinary_json_is_not_a_call(self):
        text = 'Config: ```json\n{"name": "app", "arguments": {}}\n``` and {broken'
        self.assertEqual(coder.find_text_calls(text), ([], text))

    def test_model_without_tool_support(self):
        self.fake.tools_ok = False
        self.run_agent({"content": '{"name": "list_files", "arguments": {}}'}, {"content": "ok"})
        self.assertIn("run_command", self.fake.requests[0]["messages"][0]["content"])
        self.assertIn("<tool_response>", self.fake.requests[1]["messages"][-1]["content"])
        self.assertNotIn("note", self.fake.requests[1]["messages"][-1])

    def test_qwen25_stops_after_first_call(self):
        self.agent.model = "qwen2.5-coder:7b"
        one = '<tool_call>\n{"name": "write_file", "arguments": {"path": "a", "content": "%s"}}\n</tool_call>\n'
        self.run_agent({"content": "On it.\n" + one % "first" + one % "second"}, {"content": "a < b"})
        self.assertNotIn("tools", self.fake.requests[0])
        self.assertEqual((self.root / "a").read_text(), "first")
        self.assertEqual(len(self.asked), 1)
        text = "".join(e["text"] for e in self.events if e["type"] == "text")
        self.assertEqual(text, "On it.\na < b")

    def test_broken_call_is_retried(self):
        self.agent.model = "qwen2.5-coder:7b"
        self.run_agent({"content": '<tool_call>\n{"name": "write_file", oops}\n</tool_call>'},
                       {"content": "ok"})
        self.assertIn("not valid JSON", self.fake.requests[1]["messages"][-1]["content"])

    def test_stuck_model_is_stopped(self):
        self.run_agent(*[call("list_files")] * 10)
        self.assertIn("repeating", self.events[-1]["text"])

    def test_long_history_fits(self):
        a = self.agent
        a.ctx = 16384
        for i in range(30):
            a.messages += [{"role": "user", "content": f"q{i}"},
                           {"role": "assistant", "content": "z" * 2000}]
        a.messages.append({"role": "user", "content": "now"})
        for i in range(12):
            a.messages += [dict(call("write_file", path="a", content="y" * 3000), role="assistant"),
                           {"role": "tool", "content": "t" * 3000}]
        out = a.fit()
        self.assertLess(len(json.dumps(out)), a.ctx * 3)
        self.assertEqual((out[0]["role"], out[1]["content"]), ("system", "now"))
        self.assertEqual(out[2]["role"], "assistant")
        self.assertEqual(out[-1], a.messages[-1])
        # Nothing more is cut at the next step, so the model can reuse what it has read.
        a.messages += [{"role": "assistant", "content": "short"}]
        self.assertEqual(a.fit()[:len(out)], out)

    def test_no_limit_on_answer_or_steps(self):
        self.run_agent({"content": "one ", "reason": "length"}, {"content": "two ", "reason": "length"},
                       {"content": "three"})
        self.assertEqual(self.agent.messages[-1]["content"], "one two three")
        self.assertEqual(self.fake.requests[-1]["messages"][-1], {"role": "assistant", "content": "one two "})
        self.assertEqual("".join(e["text"] for e in self.events if e["type"] == "text"), "one two three")
        self.run_agent(*[call("search", pattern=f"p{i}") for i in range(120)], {"content": "finished"})
        self.assertEqual(self.agent.messages[-1]["content"], "finished")

    def test_step_that_is_too_long_is_split(self):
        self.agent.config["auto_edit"] = True
        self.run_agent({"content": "", "reason": "length"}, call("write_file", path="a", content="1\n"),
                       call("write_file", path="a", content="2\n", append=True), {"content": "ok"})
        self.assertIn("smaller steps", self.fake.requests[1]["messages"][-1]["content"])
        self.assertEqual((self.root / "a").read_text(), "1\n2\n")

    def test_window_grows_when_a_step_does_not_fit(self):
        long = {"content": "", "reason": "length"}
        self.run_agent(*[dict(long) for _ in range(5)], {"content": "ok"})
        sizes = [r["options"]["num_ctx"] for r in self.fake.requests]
        self.assertEqual(sizes, [8192, 16384, 32768, 65536, 100000, 100000])     # the most this model can
        self.assertEqual(self.agent.messages[-1]["content"], "ok")
        self.agent.reset()
        self.run_agent({"content": "ok"})
        self.assertEqual(self.fake.requests[-1]["options"]["num_ctx"], 8192)
        self.run_agent(*[m for i in range(10) for m in (dict(long), call("search", pattern=f"p{i}"))], {"content": "end"})
        self.assertEqual(self.agent.messages[-1]["content"], "end")             # a long task goes on
        self.run_agent(*[dict(long) for _ in range(9)])
        self.assertIn("stays too long", self.events[-1]["text"])

    def test_window_shrinks_again_if_it_does_not_load(self):
        self.run_agent({"content": "", "reason": "length"}, "too big", {"content": "ok"})
        self.assertEqual([r["options"]["num_ctx"] for r in self.fake.requests], [8192, 16384, 8192])
        self.assertEqual(self.agent.messages[-1]["content"], "ok")

    def test_going_in_circles_is_stopped(self):
        self.run_agent(*[call("search", pattern=p) for p in "abababababababab"])
        self.assertEqual(sum("another way" in m["content"] for m in self.agent.messages), 1)      # one more chance
        self.assertIn("repeating", self.events[-1]["text"])
        self.run_agent(*[{"content": "again " * 100, "reason": "length"} for _ in range(9)])
        self.assertIn("repeating", self.events[-1]["text"])

    def test_old_part_of_chat_is_summarised(self):
        self.agent.messages = [{"role": r, "content": f"{r} {i} " + "z" * 2000}
                               for i in range(20) for r in ("user", "assistant")]
        self.run_agent({"content": "They like tabs."}, {"content": "ok"})
        asked, answered = self.fake.requests
        self.assertIn("user 0", asked["messages"][1]["content"])
        self.assertIn("They like tabs.", answered["messages"][0]["content"])
        self.assertEqual(answered["messages"][-1]["content"], "do it")
        self.agent.reset()
        self.run_agent({"content": "ok"})
        self.assertNotIn("tabs.", self.fake.requests[-1]["messages"][0]["content"])

    def test_context_setting(self):
        for value, want in ((0, 8192), (65536, 65536), (262144, 100000), ("max", 100000)):
            self.agent.config["context"] = value
            self.run_agent({"content": "ok"})
            self.assertEqual(self.fake.requests[-1]["options"]["num_ctx"], want)

    def test_cancel_model_and_command(self):
        for script in (["slow"], [call("run_command", command="sleep 20 || ping -n 20 127.0.0.1")]):
            threading.Timer(0.6, self.agent.cancel.set).start()
            t = time.time()
            self.run_agent(*script)
            self.assertLess(time.time() - t, 3)
            self.assertEqual(self.events[-1]["text"], "Stopped.")

    def test_command_timeout(self):
        out = self.agent.ws.run_command("sleep 20 || ping -n 20 127.0.0.1", threading.Event(), 0.5)
        self.assertIn("stopped after", out)

    def test_crlf_kept(self):
        (self.root / "w").write_bytes(b"a\r\nb\r\nc\r\n")
        self.run_agent(call("edit_file", path="w", old_text="a\nb", new_text="x\ny"), {"content": "ok"})
        self.assertEqual((self.root / "w").read_bytes(), b"x\r\ny\r\nc\r\n")

    def test_cloud_models_hidden(self):
        self.assertEqual(self.agent.ollama.models(), ["fake-coder:1b"])


    def test_other_folders_and_backup(self):
        other = self.root.parent / "other"
        other.mkdir()
        (other / "app.ini").write_text("a=1")
        step = call("edit_file", path=str(other / "app.ini"), old_text="1", new_text="2")
        self.run_agent(step, {"content": "ok"})
        self.assertEqual((other / "app.ini").read_text(), "a=1")
        self.agent.ws = coder.Workspace(self.root, [other])
        self.run_agent(step, {"content": "ok"})
        self.assertEqual((other / "app.ini").read_text(), "a=2")
        self.assertIn(b"a=1", [p.read_bytes() for p in (HOME / "backups").iterdir()])

    def test_own_settings_always_ask(self):
        self.agent.config["auto_edit"] = True
        HOME.mkdir(exist_ok=True)
        self.agent.ws = coder.Workspace(self.root, [HOME])
        self.run_agent(call("write_file", path=str(HOME / "plugins.json"), content="{}"),
                       {"content": "ok"}, yes=False)
        self.assertEqual(len(self.asked), 1)
        self.assertFalse((HOME / "plugins.json").exists())

    def test_remember(self):
        self.addCleanup(lambda: coder.NOTES.unlink(missing_ok=True))
        self.run_agent(call("remember", note="Use tabs."), {"content": "ok"})
        self.run_agent({"content": "ok"})
        self.assertIn("- Use tabs.", self.fake.requests[-1]["messages"][0]["content"])

    def test_adult_setting(self):
        self.run_agent({"content": "ok"})
        self.assertNotIn("Explicit", self.fake.requests[-1]["messages"][0]["content"])
        self.agent.config["adult"] = True
        self.run_agent({"content": "ok"})
        prompt = self.fake.requests[-1]["messages"][0]["content"]
        self.assertIn("Explicit", prompt)
        self.assertIn("under 18", prompt)

    def test_thinking_only_where_supported(self):
        self.run_agent({"content": "ok"})
        self.assertNotIn("think", self.fake.requests[-1])
        self.fake.caps, self.agent.known = ["thinking"], {}
        self.run_agent({"content": "ok"})
        self.assertIs(self.fake.requests[-1]["think"], False)

    def test_offline_setting_removes_online_tools(self):
        names = lambda: {t["function"]["name"] for t in self.agent.specs}
        self.assertIn("read_web", names())
        self.agent.config["online"] = False
        self.agent.begin()
        self.assertFalse({"read_web", "package_info"} & names())

    def test_usage(self):
        def sent(value):
            self.agent.config["usage"] = usage.check(value)
            self.run_agent({"content": "ok"})
            return self.fake.requests[-1]["options"]
        self.assertFalse({"num_gpu", "num_thread"} & set(sent({"mode": "fast"})))
        got = sent({"mode": "balanced"})
        self.assertEqual((got["num_gpu"], got["num_thread"]), (30, max(round(usage.cores() / 2), 1)))
        self.assertEqual(sent({"mode": "custom", "gpu": 0, "cpu": 100})["num_gpu"], 0)
        for bad in ({"mode": "x"}, {"mode": "custom", "gpu": 101, "cpu": 5}, {"mode": "custom", "gpu": True, "cpu": 5}, 3):
            self.assertRaises(ToolError, usage.check, bad)

    def test_without_studio_the_model_knows(self):
        ready, studio.installed = studio.installed, lambda: False
        try:
            self.run_agent({"content": "ok"})
        finally:
            studio.installed = ready
        self.assertIn("Install the 3D studio", self.fake.requests[-1]["messages"][0]["content"])

    def test_profiles(self):
        self.assertEqual(coder.choose_profile(32, 24)[:2], ("qwen3.6:27b", 32768))
        self.assertEqual(coder.choose_profile(8, 0)[0], "qwen2.5-coder:3b")


MCP = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    p = m.get("params", {})
    if m["method"] == "initialize":
        r = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "t", "version": "1"}}
    elif m["method"] == "tools/list":
        r = {"tools": [{"name": "add", "description": "Add", "inputSchema": {"type": "object",
             "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]}},
             {"name": "die", "inputSchema": {"type": "object"}}]}
    elif p["name"] == "die": sys.exit()
    else: r = {"content": [{"type": "text", "text": str(p["arguments"]["a"] + p["arguments"]["b"])}]}
    print("noise", flush=True)
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
"""


class PluginTests(Base):
    def setUp(self):
        super().setUp()
        self.home = self.root.parent / "home"
        (self.home / "plugins").mkdir(parents=True)
        (self.home / "mcp.py").write_text(MCP)
        self.plug = plugins.Plugins(self.home)
        self.addCleanup(self.plug.stop)
        self.agent.plugins = self.plug
        self.conf = {"calc": {"command": sys.executable, "args": [str(self.home / "mcp.py")]}}

    def test_mcp(self):
        self.plug.save({**self.conf, "bad": {"command": "no-such-program"}, "web": {"url": "https://x"},
                        "off": {"command": "x", "disabled": True}})
        self.plug.load()
        self.assertEqual(set(self.plug.errors), {"bad", "web"})
        self.run_agent(call("calc__add", a=2, b=3), call("calc__die"), {"content": "ok"})
        self.assertEqual(self.results()[0], "5")
        self.assertIn("stopped", self.results()[1])
        self.assertEqual([a["title"] for a in self.asked], ["calc: add", "calc: die"])

    def test_trusted_does_not_ask(self):
        self.conf["calc"]["trusted"] = True
        self.plug.save(self.conf)
        self.plug.load()
        self.run_agent(call("calc__add", a=2, b=3), {"content": "ok"})
        self.assertEqual((self.results(), self.asked), (["5"], []))

    def test_python_plugin(self):
        (self.home / "plugins" / "greet.py").write_text(
            'def greet(name: str, times: int = 1):\n    "Say hello."\n    return f"Hello {name}" * times\n'
            'TOOLS = [greet]\n')
        (self.home / "plugins" / "broken.py").write_text("oops(")
        self.plug.load()
        self.assertEqual(set(self.plug.errors), {"broken"})
        self.run_agent(call("greet", name="Bo", times=2), call("greet"), {"content": "ok"})
        self.assertEqual(self.results()[0], "Hello BoHello Bo")
        self.assertIn("needs the argument name", self.results()[1])


@unittest.skipUnless(studio.installed(), "the 3D studio is not installed")
class StudioTests(Base):
    def make(self, tool, yes=True, **args):
        self.run_agent(call(tool, **args), {"content": "ok"}, yes=yes)
        return self.results()[-1]

    def test_model(self):
        out = self.make("make_3d_model", name="My Box!", code="result = box(20, 10, 5) - cylinder(20, 2)")
        self.assertIn("20.0 x 10.0 x 5.0 mm", out)
        self.assertIn("Stands by itself", out)
        data = (self.root / "models" / "my-box.stl").read_bytes()
        self.assertEqual(len(data), 84 + 50 * int.from_bytes(data[80:84], "little"))
        self.assertEqual([e["view"] for e in self.events if e.get("view")], ["models/my-box.stl"])
        self.assertIn("result = box", self.asked[0]["detail"])

    def test_model_always_asks_and_reports_errors(self):
        self.agent.config["auto_edit"] = True
        self.assertIn("declined", self.make("make_3d_model", yes=False, name="a", code="result = box(1,1,1)"))
        self.assertIn("NameError", self.make("make_3d_model", name="a", code="result = nope(1)"))
        self.assertIn("empty", self.make("make_3d_model", name="a", code="result = box(1,1,1) - box(5,5,5)"))
        self.assertFalse((self.root / "models").exists())

    def test_physics_matches_theory(self):
        self.agent.config["auto_edit"] = True
        out = self.make("simulate_physics", name="fall", gravity=9.81, seconds=1.5, objects=[
            {"name": "ball", "shape": "sphere", "size": [0.1], "position": [0, 0, 5.1]}])
        self.assertIn("first contact at 1.010 s at 9.90 m/s", out)      # sqrt(2h/g), sqrt(2gh)
        self.assertEqual(self.asked, [])
        self.assertIn("ball with radius 0.1 m, 4.19 kg", out)
        self.assertNotIn("WARNING", out)
        self.assertIn("32.9 kg", self.make("simulate_physics", name="moon", gravity=1.62, seconds=.1, objects=[
            {"shape": "sphere", "size": [.1], "position": [0, 0, 5], "material": "Steel"}]))
        self.assertIn("no solid material", self.make("simulate_physics", name="x", gravity=9.81, seconds=.1, objects=[
            {"shape": "sphere", "size": [5], "position": [0, 0, 20], "mass": 4}]))
        self.assertIn("No such STL", self.make("simulate_physics", name="x", gravity=9.81, objects=[
            {"shape": "mesh", "file": "../../secret.stl"}]))

    def test_world_is_repeatable(self):
        self.agent.config["auto_edit"] = True
        for name in ("one", "two"):
            self.make("make_world", name=name, landscape="desert", seed=3)
        a, b = [(self.root / "worlds" / n / "height.bin").read_bytes() for n in ("one", "two")]
        self.assertEqual((a == b, len(a)), (True, 513 * 513 * 4))


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        for name, value in (("DIR", self.tmp / "r"), ("MODELS", self.tmp / "models"), ("ENGINE", self.tmp / "r" / "engine")):
            p = mock.patch.object(runtime, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_install_goes_on_and_checks(self):
        exe = "ollama.exe" if os.name == "nt" else "bin/ollama"
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr(exe, os.urandom(300_000))
        data, asked = data.getvalue(), []

        class Files(BaseHTTPRequestHandler):
            def do_GET(self):
                at = int(self.headers["Range"][6:-1])
                asked.append(at)
                self.send_response(206)
                self.send_header("Content-Length", str(len(data) - at))
                self.end_headers()
                self.wfile.write(data[at:at + 200_000])            # the first time, the connection breaks

            def log_message(self, *a):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Files)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        kind = f"{platform.system()} {platform.machine()}"
        files = lambda checksum: {k: ("e.zip", len(data), checksum) for k in (kind, "Darwin")}
        with mock.patch.multiple(runtime, SOURCE=f"http://127.0.0.1:{server.server_port}/", FILES=files("0" * 64)), \
                mock.patch.object(runtime.threading, "Event", lambda: mock.Mock(is_set=lambda: False)):
            self.assertRaisesRegex(ToolError, "damaged", runtime.install, lambda s: None)
            self.assertIsNone(runtime.own())
            asked.clear()
            with mock.patch.object(runtime, "FILES", files(hashlib.sha256(data).hexdigest())), \
                    mock.patch.dict(os.environ, {"OLLAMA_MODELS": str(self.tmp / "none")}):
                runtime.install(lambda s: None)
        self.assertEqual(asked[:2], [0, 200_000])
        self.assertTrue(runtime.own())
        self.assertFalse(runtime.outdated())

    def test_existing_models_are_used(self):
        theirs = self.tmp / "theirs"
        (theirs / "blobs").mkdir(parents=True)
        (theirs / "manifests" / "x").mkdir(parents=True)
        (theirs / "blobs" / "sha256-1").write_text("big")
        (theirs / "manifests" / "x" / "m").write_text("{}")
        with mock.patch.dict(os.environ, {"OLLAMA_MODELS": str(theirs)}):
            runtime.adopt(lambda s: None)
        self.assertTrue(os.path.samefile(theirs / "blobs" / "sha256-1", self.tmp / "models" / "blobs" / "sha256-1"))
        self.assertEqual(runtime.models_folder(), self.tmp / "models")


class OtherTests(unittest.TestCase):
    def test_one_copy_and_a_stuck_one(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        code = ("import sys, time; from pathlib import Path; import single; single.HOME = Path(sys.argv[1]); "
                "l = single.Lock(1); print(l.take(), flush=True); time.sleep(60)")
        other = subprocess.Popen([sys.executable, "-c", code, tmp.name], stdout=subprocess.PIPE, cwd=coder.HERE)
        self.addCleanup(other.stdout.close)
        self.addCleanup(other.kill)
        self.assertEqual(other.stdout.readline().strip(), b"True")
        with mock.patch.object(single, "HOME", Path(tmp.name)):
            lock = single.Lock(1)
        self.assertFalse(lock.take())
        self.assertEqual(lock.wait(lambda: "fine", 5), "fine")         # it answers, so it stays
        self.assertIsNone(other.poll())
        self.assertIsNone(lock.wait(lambda: None, 1))                  # it doesn't, so it is replaced
        other.wait(5)
        lock.free()
        self.assertTrue(lock.take())
        lock.free()

    def test_program_commands(self):
        cmd = programs.manager_command("winget", "update", "Mozilla.Firefox & del x")
        self.assertIn("Mozilla.Firefox & del x", cmd)       # one argument, never a command
        self.assertIn("--all", programs.manager_command("winget", "update"))
        self.assertRaises(ToolError, programs.manager_command, "brew", "update", "--force")
        self.assertIsNone(programs.programs_ask({"action": "list"}))
        self.assertIn("ALL", programs.programs_ask({"action": "update"}))
        self.assertIsNone(programs.control_ask({"action": "read", "window": "x"}))
        self.assertIn("Send", programs.control_ask({"action": "click", "target": "Send", "window": "Mail"}))

    def test_web_page_text(self):
        page = updates.PageText()
        page.feed("<head><title>x</title></head><h1>Hi</h1><script>bad()</script><p>a &amp; b</p>")
        text = "".join(page.out)
        self.assertIn("# Hi", text)
        self.assertIn("a & b", text)
        self.assertNotIn("bad", text)

    def test_upgrade_needs_passing_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp, old = Path(tmp), (upgrade.HERE, upgrade.NEXT, upgrade.PREVIOUS)
            app = tmp / "app"
            (app / "tests").mkdir(parents=True)
            (app / "coder.py").write_text("X = 1")
            (app / "tests" / "test_x.py").write_text(
                "import sys, unittest\nsys.path.insert(0, '.')\nimport coder\n"
                "class T(unittest.TestCase):\n    def test(self): self.assertTrue(coder.X)\n")
            upgrade.HERE, upgrade.NEXT, upgrade.PREVIOUS = app, tmp / "next", tmp / "previous"
            try:
                new = upgrade.start()
                (new / "coder.py").write_text("X = 0")
                (new / "tests" / "test_x.py").write_text("")     # can't cheat by gutting the tests
                self.assertRaises(ToolError, upgrade.install)
                self.assertEqual((app / "coder.py").read_text(), "X = 1")
                (new / "coder.py").write_text("X = 2")
                upgrade.install()
                self.assertEqual((app / "coder.py").read_text(), "X = 2")
                upgrade.undo()
                self.assertEqual((app / "coder.py").read_text(), "X = 1")
            finally:
                upgrade.HERE, upgrade.NEXT, upgrade.PREVIOUS = old


class UpdateTests(unittest.TestCase):
    """Updates from GitHub, with a stand-in for GitHub."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        for name in ("NEXT", "PREVIOUS", "UPDATE", "SKIP"):
            self.patch(name, self.tmp / name)
        self.patch("HERE", self.tmp / "app")
        self.patch("download", self.download)
        self.release("1.0.0", self.tmp / "app")

    def patch(self, name, value):
        self.addCleanup(setattr, upgrade, name, getattr(upgrade, name))
        setattr(upgrade, name, value)

    def release(self, version, folder, works=True):
        (folder / "tests").mkdir(parents=True, exist_ok=True)
        (folder / "VERSION").write_text(version + "\n")
        (folder / "coder.py").write_text(f"X = '{version}'")
        (folder / "tests" / "test_x.py").write_text(
            f"import unittest\nclass WebTests(unittest.TestCase):\n    def test(self): self.assertTrue({works})\n")

    def publish(self, version, works=True):
        self.release(version, self.tmp / "github" / "Local-Coder-main", works)

    def download(self, url, limit=0):
        self.assertIn("Fearless96/Local-Coder", url)
        if url.endswith("/VERSION"):
            return (self.tmp / "github" / "Local-Coder-main" / "VERSION").read_bytes()
        return Path(shutil.make_archive(str(self.tmp / "z"), "zip", self.tmp / "github")).read_bytes()

    def code(self):
        return (self.tmp / "app" / "coder.py").read_text()

    def test_update_and_back(self):
        self.publish("1.0.0")
        self.assertIn("newest", upgrade.check())
        self.assertRaises(ToolError, upgrade.update)
        self.publish("1.10.0")
        self.assertIn("1.10.0 is downloaded", upgrade.check())
        self.assertEqual((self.code(), upgrade.ready()), ("X = '1.0.0'", (1, 10, 0)))
        upgrade.changed().touch()
        upgrade.update()
        self.assertEqual((self.code(), upgrade.ready(), upgrade.changed().exists()), ("X = '1.10.0'", None, False))
        upgrade.undo()
        self.assertEqual((self.code(), upgrade.changed().exists()), ("X = '1.0.0'", True))
        self.assertIn("skipped", upgrade.check())
        self.assertIn("downloaded", upgrade.check(again=True))

    def test_broken_release_is_not_installed(self):
        self.publish("2.0.0", works=False)
        self.assertRaisesRegex(ToolError, "fails its tests", upgrade.check)
        self.assertIsNone(upgrade.ready())
        self.assertIn("skipped", upgrade.check())
        self.publish("2.0.1")
        self.assertIn("2.0.1 is downloaded", upgrade.check())

    def test_older_or_odd_versions(self):
        for v in ("0.9.0", "1.0"):
            self.publish(v)
            try:
                self.assertIn("newest", upgrade.check())
            except ToolError as e:
                self.assertIn("unexpected", str(e))
            self.assertIsNone(upgrade.ready())


class WebTests(Base):
    def setUp(self):
        super().setUp()
        self.app = coder.App(self.agent)
        self.srv = coder.make_server(self.app, 0)
        self.port = self.srv.server_port
        self.main = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.main.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path, None if body is None else json.dumps(body),
                  {"X-Local-Coder": "1", **(headers or {})})
        return c.getresponse()

    def events_until(self, kind, after=0, run="", headers=None):
        seen = []
        for line in self.req("GET", f"/api/events?after={after}&run={run}", headers=headers):
            seen.append(json.loads(line))
            if seen[-1]["type"] == kind and seen[-1].get("on") is not True:
                return seen

    def test_other_sites_are_refused(self):
        plain = {"X-Local-Coder": "0"}
        self.assertEqual(self.req("GET", "/", headers=plain).status, 200)
        self.assertEqual(self.req("GET", "/api/state", headers=plain).status, 403)
        self.assertEqual(self.req("POST", "/api/chat", {"prompt": "x"}, plain).status, 403)
        self.assertEqual(self.req("GET", "/", headers={"Host": f"evil.example:{self.port}"}).status, 403)

    def test_work_continues_when_page_closes(self):
        self.fake.script[:] = [call("write_file", path="a", content="hi"), {"content": "Done."}]
        self.assertEqual(self.req("POST", "/api/chat", {"prompt": "go"}).status, 200)
        first = self.events_until("approve")           # this page now closes
        self.assertFalse((self.root / "a").exists())
        self.assertEqual(self.req("POST", "/api/settings", {"folder": "/"}).status, 400)
        self.assertEqual(self.req("POST", "/api/approve", {"id": "x", "yes": True}).status, 400)
        ask = self.events_until("approve")[-1]         # another device picks it up
        self.assertEqual(self.req("POST", "/api/approve", {"id": ask["id"], "yes": True}).status, 200)
        rest = self.events_until("busy", first[-1]["n"], first[0]["run"])
        self.assertFalse(rest[0]["fresh"])
        self.assertEqual((self.root / "a").read_text(), "hi")
        kinds = [e["type"] for e in self.events_until("busy")]
        self.assertEqual(kinds, ["hello", "user", "text_done", "tool", "answered", "text_done", "busy"]
                         if kinds.index("tool") < kinds.index("answered") else
                         ["hello", "user", "text_done", "answered", "tool", "text_done", "busy"])

    def test_remote_needs_password(self):
        class Fake(access.Access):
            def _tailscale(self, *args):
                return json.dumps({"BackendState": "Running", "Self": {"DNSName": "pc.tail1.ts.net."}})
        self.app.access = Fake(self.agent.config)
        away = {"Host": "pc.tail1.ts.net:8443"}
        self.assertEqual(self.req("GET", "/", headers=away).status, 403)
        self.assertEqual(self.req("POST", "/api/settings", {"remote": True}).status, 400)
        self.assertEqual(self.req("POST", "/api/settings", {"remote": True, "password": "short"}).status, 400)
        r = self.req("POST", "/api/settings", {"remote": True, "password": "correct horse"})
        self.assertEqual(r.status, 200)
        mine = {"Cookie": r.getheader("Set-Cookie").split(";")[0]}
        self.assertEqual(self.req("GET", "/api/state", headers=mine).status, 200)
        # Without a sign-in nothing works, not even when claiming to be this computer.
        for host in (away, {}):
            for m, p, b in (("GET", "/api/state", None), ("GET", "/api/events", None),
                            ("POST", "/api/chat", {"prompt": "x"}), ("POST", "/api/off", {})):
                self.assertEqual(self.req(m, p, b, host).status, 401, p)
        r = self.req("POST", "/api/login", {"password": "correct horse"}, away)
        cookie = r.getheader("Set-Cookie")
        self.assertTrue("Secure" in cookie and "HttpOnly" in cookie)
        self.assertEqual(self.req("GET", "/api/state", headers={**away, "Cookie": cookie.split(";")[0]}).status, 200)
        text = self.agent.config.path.read_text()
        self.assertNotIn("correct horse", text)
        self.assertNotIn(cookie.split(";")[0].split("=")[1], text)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.agent.config.path.stat().st_mode), 0o600)
        for _ in range(5):
            self.req("POST", "/api/login", {"password": "guess"}, away)
        self.assertIn("Too many", json.load(self.req("POST", "/api/login", {"password": "correct horse"}, away))["error"])

    def test_files_for_the_viewer(self):
        (self.root / "a.stl").write_bytes(b"x")
        (self.root / "code.py").write_text("x")
        (self.root.parent / "out.stl").write_bytes(b"x")
        get = lambda p, h=None: self.req("GET", "/api/file?path=" + p, headers=h).status
        self.assertEqual([get("a.stl"), get("code.py"), get("../out.stl"), get("gone.stl")], [200, 404, 404, 404])
        self.assertEqual(get("a.stl", {"X-Local-Coder": "0"}), 403)
        for page in ("/view?file=a.stl", "/vendor/three.js"):
            self.assertEqual(self.req("GET", page, headers={"X-Local-Coder": "0"}).status, 200)

    def wait_for(self, test):
        for _ in range(100):
            if test():
                return
            time.sleep(.05)
        self.fail("took too long")

    def post(self, url, **body):
        return self.req("POST", url, body).status

    def test_pause_change_settings_and_resume(self):
        self.addCleanup(self.fake.enough.set)
        self.assertEqual(self.post("/api/pause", on=True), 400)         # nothing to pause
        self.fake.script[:] = ["endless", {"content": "a time."}]
        self.post("/api/chat", prompt="go")
        self.events_until("text")
        self.assertEqual(self.post("/api/settings", model="other:1b"), 400)
        self.assertEqual(self.post("/api/pause", on=True), 200)
        self.wait_for(lambda: self.agent.paused)
        self.assertTrue(self.fake.left.wait(5))                         # the graphics card is idle
        self.assertEqual(self.post("/api/settings", context=65536, model="other:1b", auto_edit=True), 200)
        self.assertEqual(self.post("/api/settings", folder=str(self.root.parent)), 400)
        self.assertEqual(self.post("/api/new"), 400)
        self.assertTrue(json.loads(self.req("GET", "/api/state").read())["busy"])
        self.assertEqual(self.post("/api/pause", on=False), 200)
        self.wait_for(lambda: not self.app.busy.locked())
        last = self.fake.requests[-1]
        self.assertEqual((last["model"], last["options"]["num_ctx"]), ("other:1b", 65536))
        self.assertEqual(self.agent.messages[-1]["content"], "Once upon a time.")

    def test_auto_run_can_be_switched_off_during_work(self):
        self.assertEqual(self.post("/api/settings", auto_run=True), 200)
        self.fake.script[:] = ["endless"]
        self.addCleanup(self.fake.enough.set)
        self.post("/api/chat", prompt="go")
        self.events_until("text")
        self.assertEqual(self.post("/api/settings", auto_run=False), 200)
        self.assertFalse(self.agent.config["auto_run"])
        self.post("/api/stop")
        self.wait_for(lambda: not self.app.busy.locked())

    def test_pause_at_question_and_stop(self):
        self.fake.script[:] = [call("write_file", path="a", content="hi"), {"content": "Done."}]
        self.post("/api/chat", prompt="go")
        ask = self.events_until("approve")[-1]
        self.post("/api/pause", on=True)
        self.wait_for(lambda: self.agent.paused)
        self.assertEqual(self.post("/api/settings", think=True), 200)
        self.post("/api/approve", id=ask["id"], yes=True)
        time.sleep(.5)
        self.assertFalse((self.root / "a").exists())                    # waits for Resume
        self.post("/api/pause", on=False)
        self.wait_for(lambda: not self.app.busy.locked())
        self.assertEqual((self.root / "a").read_text(), "hi")
        self.fake.script[:] = ["endless"]
        self.addCleanup(self.fake.enough.set)
        self.post("/api/chat", prompt="go")
        self.wait_for(lambda: len(self.fake.requests) == 3)
        self.post("/api/pause", on=True)
        self.wait_for(lambda: self.agent.paused)
        self.post("/api/stop")                                          # Stop also works while paused
        self.wait_for(lambda: not self.app.busy.locked())
        self.assertFalse(self.agent.paused)

    def test_attach_over_the_web(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request("POST", "/api/attach?name=caf%C3%A9.txt", b"hello")
        self.assertEqual(c.getresponse().status, 403)                       # other websites can't
        c.close()
        c.request("POST", "/api/attach?name=caf%C3%A9.txt", b"hello", {"X-Local-Coder": "1"})
        path = json.loads(c.getresponse().read())["path"]
        self.assertEqual((path, (self.root / path).read_text()), ("attachments/café.txt", "hello"))
        self.assertEqual(self.post("/api/chat", prompt="", files=["../../etc/passwd"]), 400)
        self.assertEqual(self.post("/api/chat", prompt="", files="x"), 400)
        self.fake.script[:] = [{"content": "Seen."}]
        self.assertEqual(self.post("/api/chat", prompt="", files=[path]), 200)
        self.wait_for(lambda: self.fake.requests and not self.app.busy.locked())
        self.assertIn("hello", self.fake.requests[-1]["messages"][-1]["content"])

    def test_settings_work_during_a_task(self):
        self.addCleanup(self.fake.enough.set)
        self.fake.script[:] = ["endless"]
        self.post("/api/chat", prompt="go")
        self.events_until("text")
        for body in ({"think": True}, {"online": False}, {"context": 131072}, {"usage": {"mode": "light"}}):
            self.assertEqual(self.post("/api/settings", **body), 200)
            for k, v in body.items():
                self.assertEqual(self.app.config[k]["mode"] if k == "usage" else self.app.config[k],
                                 v["mode"] if k == "usage" else v)
        self.assertEqual(self.post("/api/settings", folder=str(self.root.parent)), 400)
        self.assertEqual(self.post("/api/settings", context=5), 400)
        self.post("/api/stop")
        self.wait_for(lambda: not self.app.busy.locked())

    def test_older_copy_is_replaced(self):
        url = f"http://127.0.0.1:{self.port}"
        self.assertEqual(coder.already_running(url), upgrade.version())
        self.assertIsNone(coder.already_running("http://127.0.0.1:9"))
        with mock.patch.object(coder, "stop_copies", side_effect=AssertionError):
            self.assertTrue(self.app.busy.acquire())
            self.assertRaisesRegex(ToolError, "still working", coder.stop_older, url)
            self.app.busy.release()
            down = threading.Timer(1, self.app.server.server_close)
            down.start()
            coder.stop_older(url)
        self.assertTrue(self.app.closing.is_set())

    def test_commands(self):
        self.addCleanup(shutil.rmtree, commands.FOLDER, True)
        self.assertEqual(self.post("/api/commands", name="/Page", text="Make a page about $ARGUMENTS."), 200)
        for name in ("clear", "../x", "", "a b"):
            self.assertEqual(self.post("/api/commands", name=name, text="x"), 400)
        self.fake.script[:] = [{"content": "ok"}]
        self.assertEqual(self.post("/api/chat", prompt="/page cats"), 200)
        self.assertEqual(self.events_until("text_done")[-1]["text"], "ok")
        self.assertEqual(self.fake.requests[-1]["messages"][-1]["content"], "Make a page about cats.")
        self.wait_for(lambda: not self.app.busy.locked())
        self.assertEqual(self.post("/api/chat", prompt="/nope"), 400)
        self.fake.script[:] = [{"content": "ok"}, {"content": "They like cats."}]
        self.assertEqual(self.post("/api/chat", prompt="/etc/hosts is what"), 200)          # a path, not a command
        self.wait_for(lambda: not self.app.busy.locked())
        self.assertEqual(self.post("/api/chat", prompt="/compact"), 200)
        self.wait_for(lambda: self.agent.summary and not self.app.busy.locked())
        self.assertEqual((self.agent.messages, self.agent.summary), ([], "They like cats."))
        self.assertEqual(self.post("/api/chat", prompt="/clear"), 200)
        self.assertEqual(self.agent.summary, "")
        self.assertEqual(self.post("/api/commands", name="page", text=""), 200)
        self.assertEqual(commands.own(), {})

    def test_always_allow_is_kept(self):
        self.fake.script[:] = [call("run_command", command="echo hi"), {"content": "ok"}]
        self.post("/api/chat", prompt="go")
        ask = self.events_until("approve")[-1]
        self.post("/api/approve", id=ask["id"], yes=True, always=True)
        self.wait_for(lambda: not self.app.busy.locked())
        self.assertEqual(self.app.config["allow"], [{"folder": str(self.agent.ws.root), "command": "echo hi"}])
        self.assertEqual(self.post("/api/settings", allow=[{"folder": "/", "command": "x"}]), 200)
        self.assertEqual(len(self.app.config["allow"]), 1)                 # can only be emptied from the page
        self.post("/api/settings", allow=[])
        self.assertEqual(self.app.config["allow"], [])

    def test_choose_folder(self):
        q = "/api/folders?path=" + urllib.parse.quote(str(self.root))
        self.assertEqual(self.post("/api/folders", path=str(self.root), name="My games"), 200)
        self.assertEqual(self.post("/api/folders", path=str(self.root), name="My games"), 400)
        self.assertEqual(self.post("/api/folders", path=str(self.root), name="../up"), 400)
        (self.root / ".hidden").mkdir()
        seen = json.loads(self.req("GET", q).read())
        self.assertIn("My games", seen["folders"])
        self.assertNotIn(".hidden", seen["folders"])
        self.assertEqual(self.req("GET", q + "/none").status, 400)
        new = self.root / "My games"
        self.assertEqual(self.post("/api/settings", folder=str(new)), 200)
        self.assertEqual(self.app.config["folder"], str(new.resolve()))     # opened again next time

    def test_bad_folder(self):
        r = self.req("POST", "/api/settings", {"folder": str(self.root / "nope")})
        self.assertEqual(r.status, 400)
        self.assertEqual(self.agent.ws.root, self.root)

    def test_turn_off(self):
        self.assertEqual(self.req("POST", "/api/off", {}).status, 200)
        self.main.join(5)
        self.assertFalse(self.main.is_alive())

    def test_page_only_uses_known_addresses(self):
        import re
        page, source = (APP / "index.html").read_text("utf-8"), (APP / "coder.py").read_text("utf-8")
        for path in set(re.findall(r"/api/\w+", page)):
            self.assertIn(f'"{path}"', source)


if __name__ == "__main__":
    unittest.main()
