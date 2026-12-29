"""How much of the graphics card and the processor may be used."""
import ctypes
import os
import subprocess
import time

from common import ToolError

# gpu: share of the AI model that runs on the graphics card. cpu: share of the processor cores.
MODES = {"fast": {"gpu": 100, "cpu": 100}, "balanced": {"gpu": 75, "cpu": 50},
         "light": {"gpu": 40, "cpu": 25}}


def shares(config):
    u = config.get("usage") or {}
    return MODES.get(u.get("mode"), u if u.get("mode") == "custom" else MODES["fast"])


def gpu_share(config):
    return shares(config)["gpu"]


def gentle(config):
    """Below full speed, our programs also step aside for others."""
    return shares(config)["cpu"] < 100


def cores():
    n = os.cpu_count() or 4
    return n // 2 if n >= 8 else n           # two threads per core on most desktop processors


def threads(config):
    """0 means: no limit."""
    share = shares(config)["cpu"]
    return 0 if share >= 100 else max(round(cores() * share / 100), 1)


def check(value):
    if not isinstance(value, dict) or value.get("mode") not in (*MODES, "custom"):
        raise ToolError("Unknown usage setting.")
    if value["mode"] != "custom":
        return {"mode": value["mode"]}
    out = {"mode": "custom"}
    for k in ("gpu", "cpu"):
        if type(value.get(k)) not in (int, float) or not 0 <= value[k] <= 100:
            raise ToolError("Usage must be between 0 and 100.")
        out[k] = int(value[k])
    return out


def options(config, layers):
    """Settings for Ollama. layers = how many layers the model has, or 0 if unknown."""
    out, share = {}, gpu_share(config)
    if share == 0:
        out["num_gpu"] = 0
    elif share < 100 and layers:
        out["num_gpu"] = max(round(layers * share / 100), 1)
    if threads(config):
        out["num_thread"] = threads(config)
    return out


def memory():
    """(free, total) working memory in GB. Windows counts its page file, as it refuses more only when that is full too."""
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                    [(n, ctypes.c_ulonglong) for n in ("total", "free", "all_total", "all_free", "v", "w", "x")]
            s = Status(length=ctypes.sizeof(Status))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return min(s.free, s.all_free) / 2**30, s.total / 2**30
        pages = os.sysconf("SC_AVPHYS_PAGES")
        return pages * os.sysconf("SC_PAGE_SIZE") / 2**30, os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30
    except (AttributeError, ValueError, OSError):
        return 0, 0


def _cpu_times():
    if os.name == "nt":
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        ctypes.windll.kernel32.GetSystemTimes(*map(ctypes.byref, (idle, kernel, user)))
        return idle.value, kernel.value + user.value          # kernel time includes idle
    with open("/proc/stat") as f:
        t = [int(x) for x in f.readline().split()[1:9]]
    return t[3] + t[4], sum(t)


class Meter:
    """Current load of this computer, for the Settings page."""

    def __init__(self):
        self.last = None

    def read(self):
        out = {}
        try:
            now, before = _cpu_times(), self.last
            if before is None:
                before = now
                time.sleep(.2)
                now = _cpu_times()
            self.last = now
            if now[1] > before[1]:
                out["cpu"] = round(100 * (1 - (now[0] - before[0]) / (now[1] - before[1])))
        except (OSError, ValueError, AttributeError):
            pass
        free, total = memory()
        if total:
            out["ram"] = {"free": round(free, 1), "total": round(total)}
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,power.draw",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            name, use, used, total, power = [x.strip() for x in r.stdout.splitlines()[0].split(",")]
            out["gpu"] = {"name": name, "use": int(use), "used": round(int(used) / 1024, 1),
                          "total": round(int(total) / 1024, 1), "power": round(float(power))}
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
        return out
