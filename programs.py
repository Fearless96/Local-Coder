"""List, update, open and operate other programs on this computer."""
import json
import os
import platform
import shutil
import subprocess

from common import HERE, Tool, ToolError, run_process, spec

SYSTEM = platform.system()
UPDATE_TIMEOUT = 1800


def manager():
    for exe in ("winget",) if SYSTEM == "Windows" else ("brew", "apt-get"):
        if shutil.which(exe):
            return exe
    raise ToolError("No supported program manager found (winget, brew or apt).")


def manager_command(exe, action, name=""):
    """The command line for one action. A list, so a name can never become a command."""
    if name.startswith("-"):
        raise ToolError("That is not a program name.")
    if exe == "winget":
        quiet = ["--accept-source-agreements", "--disable-interactivity"]
        return {"list": ["winget", "list", *([name] if name else []), *quiet],
                "updates": ["winget", "upgrade", *quiet],
                "update": ["winget", "upgrade", *(["--id", name, "--exact"] if name else ["--all"]),
                           "--silent", "--accept-package-agreements", *quiet]}[action]
    if exe == "brew":
        return ["brew", {"list": "list", "updates": "outdated", "update": "upgrade"}[action],
                *([name] if name and action == "update" else [])]
    return {"list": ["apt", "list", "--installed", *([f"*{name}*"] if name else [])],
            "updates": ["apt", "list", "--upgradable"],
            "update": ["sudo", "-n", "apt-get", "-y",
                       *(["install", "--only-upgrade", name] if name else ["upgrade"])]}[action]


def powershell(cancel, timeout=60, **request):
    return run_process(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(HERE / "windows.ps1")], cancel, timeout,
                       env={"LOCAL_CODER_REQUEST": json.dumps(request)})


def open_program(name, cancel):
    if SYSTEM == "Windows":
        return powershell(cancel, action="open", window=name)
    if SYSTEM == "Darwin":
        return run_process(["open", "-a", name], cancel, 30)
    exe = shutil.which(name)
    if not exe:
        raise ToolError(f"{name} was not found.")
    subprocess.Popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Opened {name}."


def programs(args, cancel):
    action, name = args["action"], args.get("name", "").strip()
    if action == "open":
        if not name:
            raise ToolError("Give the name of the program to open.")
        return open_program(name, cancel)
    if action not in ("list", "updates", "update"):
        raise ToolError("action must be list, updates, update or open.")
    return run_process(manager_command(manager(), action, name), cancel,
                       UPDATE_TIMEOUT if action == "update" else 120)


def programs_ask(args):
    action, name = args["action"], args.get("name", "")
    if action == "update":
        return f"Update {name or 'ALL installed programs'}"
    return f"Open {name}" if action == "open" else None


def control(args, cancel):
    return powershell(cancel, **args)


def control_ask(args):
    what = {"click": "Click \"{target}\"", "type": "Put \"{text}\" in \"{target}\"",
            "keys": "Press {text}"}.get(args["action"])
    if what is None:
        return None
    return what.format(target=args.get("target", ""), text=args.get("text", "")) + \
        f" in {args.get('window', '?')}"


def tools():
    out = [Tool(spec("programs", "See, update or open the programs installed on this computer.",
                     ["action"], action=("string", "list, updates (which can be updated), update, or open"),
                     name=("string", "Program name or id. Leave out with update to update all.")),
                programs, programs_ask)]
    if os.name == "nt":
        out.append(Tool(spec(
            "control_window", "Operate another program's window. First use action windows, then "
            "read to see its buttons and fields, then click, type or keys.", ["action"],
            action=("string", "windows, read, click, type or keys"),
            window=("string", "Part of the window title"),
            target=("string", "Name of the button, menu item or field, as given by read"),
            text=("string", "Text for type; for keys, SendKeys codes such as ^s or {ENTER}")),
            control, control_ask))
    return out
