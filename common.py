"""Things every part of Local Coder shares: settings, tool definitions, running programs."""
import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path(os.environ.get("LOCAL_CODER_HOME") or Path.home() / ".local-coder").resolve()
MAX_LOG = 100_000_000     # a command that prints more than this is in an endless loop
MAX_OUTPUT = 8000         # characters of tool output given back to the model


class Cancelled(Exception):
    pass


class ToolError(Exception):
    pass


class Config(dict):
    """Settings, kept in config.json. Only this user can read the file."""
    DEFAULTS = {"online": True, "adult": False, "think": False, "auto_edit": False,
                "folders": [], "remote": False, "usage": {"mode": "fast"},
                "context": 0, "auto_update": True, "auto_run": False, "me": {}, "allow": []}

    def __init__(self, path=None):
        super().__init__(self.DEFAULTS)
        self.path, self.lock = Path(path or HOME / "config.json"), threading.Lock()
        try:
            self.update(json.loads(self.path.read_text("utf-8")))
        except FileNotFoundError:
            pass
        except ValueError as e:
            raise ToolError(f"{self.path} is not valid JSON: {e}") from None

    def save(self, **changes):
        with self.lock:
            self.update(changes)
            write_private(self.path, json.dumps(self, indent=2))


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                   encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def spec(name, description, required=(), /, **props):
    """A tool description in the form that models expect."""
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "required": list(required), "properties": {
            k: {"type": t, "description": d} for k, (t, d) in props.items()}}}}


class Tool:
    """An extra tool. run(args, cancel) -> text. ask(args) -> what to ask, or None to go ahead.
    view(args) -> a file to show in 3D or as a picture."""

    def __init__(self, spec, run, ask=None, view=None):
        self.spec, self.run, self.ask = spec, run, ask or (lambda args: None)
        self.view = view
        self.name = spec["function"]["name"]


def clip(text, limit=MAX_OUTPUT):
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} characters left out] ...\n{text[-half:]}"


def run_process(command, cancel=None, timeout=120, cwd=None, env=None, low=False):
    """Run a shell command (text) or a program (list). Returns 'exit code N' and its output."""
    kw = {"start_new_session": True} if os.name == "posix" else {}
    if low:                                      # give other programs on this computer priority
        if os.name == "posix":
            command = ["nice", "-n", "10", *command] if isinstance(command, list) else command
        else:
            kw["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS
    # A file rather than a pipe, so a leftover background process can't hang us.
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(command, shell=isinstance(command, str), cwd=cwd, stdout=log,
                                env=dict(os.environ, **env) if env else None,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
        deadline, note = time.time() + timeout, ""
        while proc.poll() is None:
            stopped = cancel is not None and cancel.is_set()
            flood = os.fstat(log.fileno()).st_size > MAX_LOG
            if stopped or flood or time.time() > deadline:
                kill_tree(proc)
                if stopped:
                    raise Cancelled
                note = "\n[stopped: it kept printing without end]" if flood else f"\n[stopped after {timeout} seconds]"
                break
            time.sleep(0.05)
        size = log.seek(0, 2)
        log.seek(0)
        if size > 400_000:                       # only the start and the end, cut at whole lines
            start = log.read(100_000).rpartition(b"\n")
            log.seek(size - 100_000)
            end = log.read(100_000).partition(b"\n")
            out = (start[0] or start[2]) + b"\n[...]\n" + (end[2] or end[0])
        else:
            out = log.read()
    try:
        out = out.decode("utf-8")
    except UnicodeDecodeError:                   # older Windows programs use the console's own characters
        out = out.decode("oem" if os.name == "nt" else "utf-8", "replace")
    out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
    return f"exit code {proc.returncode}{note}\n{clip(out)}".rstrip()


def kill_tree(proc):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
    else:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    proc.wait()
