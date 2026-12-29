"""Local Coder's own private copy of what it needs: Python and the engine that runs the AI model.

They live in "runtime" in the settings folder. Nothing is installed in Windows itself, nothing starts
with the computer, and the engine only listens to this computer. The engine is Ollama (MIT licence).
"""
import hashlib
import os
import platform
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import usage
from common import HOME, Cancelled, ToolError, kill_tree

DIR, MODELS = HOME / "runtime", HOME / "models"
ENGINE, PYTHON = DIR / "engine", DIR / "python"
ENGINE_VERSION = "0.40.26"
SOURCE = f"https://github.com/ollama/ollama/releases/download/v{ENGINE_VERSION}/"
FILES = {   # a fixed version and checksum, so that nothing else can be slipped in
    "Windows AMD64": ("ollama-windows-amd64.zip", 1812044673,
                      "29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891"),
    "Linux x86_64": ("ollama-linux-amd64.tar.zst", 1757318934,
                     "af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d"),
    "Darwin": ("ollama-darwin.tgz", 0, "9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c")}
process = None                          # the engine, if this program started it
OWN, SHARED = "http://127.0.0.1:11439", "http://127.0.0.1:11434"
# Settings that save graphics memory, and keep the engine offline apart from downloading models.
SETTINGS = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            # The engine keeps copies of earlier prompts in normal memory, by default up to 8 GB and 32 snapshots.
            # With a large model that fills a computer with 32 GB, and ends in "std::bad_alloc".
            "LLAMA_ARG_CACHE_RAM": "4096" if usage.memory()[1] > 60 else "0", "LLAMA_ARG_CTX_CHECKPOINTS": "4"}


def program():
    """The engine's program: our own, or else an Ollama that is installed on this computer."""
    return own() or shutil.which("ollama")


def own():
    name = "ollama.exe" if os.name == "nt" else "ollama"
    if not (ENGINE / "ready").is_file():
        return None
    return next((str(p) for p in (ENGINE / name, ENGINE / "bin" / name) if p.is_file()), None)


def outdated():
    return bool(own()) and (ENGINE / "ready").read_text("utf-8").strip() != ENGINE_VERSION


def models_folder():
    """Where our engine keeps the AI models."""
    try:
        there = Path((DIR / "models-are-in").read_text("utf-8"))
        if there.is_dir():
            return there
    except OSError:
        pass
    return MODELS


def serve(url):
    """Start the engine without a window, reachable from this computer only."""
    env = {**SETTINGS, **os.environ, "OLLAMA_HOST": url.split("//")[1], "OLLAMA_NO_CLOUD": "1"}
    if own():
        env.update(SETTINGS, OLLAMA_MODELS=str(models_folder()))
        models_folder().mkdir(parents=True, exist_ok=True)
    kw = {"start_new_session": True} if os.name == "posix" else {"creationflags": subprocess.CREATE_NO_WINDOW}
    return subprocess.Popen([program(), "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, env=env, **kw)


def occupied():
    """Whether something holds the address of our engine, answering or not."""
    try:
        socket.create_connection(("127.0.0.1", int(OWN.rsplit(":", 1)[1])), 1).close()
        return True
    except OSError as e:
        return isinstance(e, TimeoutError)


def stop_leftovers():
    """End our own engine if it still runs from an earlier time, so its files can be replaced."""
    if os.name == "nt":
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($env:LC_ENGINE, 'OrdinalIgnoreCase') }"
                        " | Stop-Process -Force"], env=dict(os.environ, LC_ENGINE=str(ENGINE)), capture_output=True)
    else:
        subprocess.run(["pkill", "-KILL", "-f", f"^{ENGINE}/"], capture_output=True)
    time.sleep(1)


def fetch(url, target, checksum, say, cancel=None):
    """Download a big file. It goes on where it stopped, and must match the checksum."""
    cancel, shown = cancel or threading.Event(), -1
    for attempt in range(8):
        have = target.stat().st_size if target.exists() else 0
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "local-coder", "Range": f"bytes={have}-"})
            with urllib.request.urlopen(request, timeout=60) as r:
                if r.status != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                with open(target, "ab" if have else "wb") as f:
                    while True:
                        if cancel.is_set():
                            raise Cancelled
                        part = r.read(1 << 20)
                        if not part:
                            break
                        f.write(part)
                        have += len(part)
                        if total and have * 20 // total != shown:
                            shown = have * 20 // total
                            say(f"AI engine: {shown * 5}% of {total / 1e9:.1f} GB")
            if have >= total:
                break
        except urllib.error.HTTPError as e:
            if e.code == 416:                    # everything is there already
                break
            if e.code < 500:
                raise ToolError(f"The AI engine could not be downloaded: GitHub answered {e.code}.") from None
        except OSError as e:
            if getattr(e, "errno", None) == 28:
                raise ToolError("The disk is full.") from None
            say("The connection was interrupted; trying again")
            cancel.wait(min(30, 2 ** attempt))
    else:
        raise ToolError("The AI engine could not be downloaded. Check the internet connection and try again; "
                        "it goes on where it stopped.")
    say("Checking the download")
    h = hashlib.sha256()
    with open(target, "rb") as f:
        for part in iter(lambda: f.read(1 << 22), b""):
            h.update(part)
    if h.hexdigest() != checksum:
        target.unlink()
        raise ToolError("The download was damaged. Try again.")


def unpack(archive, folder):
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(folder)                 # never writes outside the folder
    elif archive.suffix == ".zst":
        subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(folder)], check=True)
    else:
        with tarfile.open(archive) as t:
            t.extractall(folder, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))


def install(say=print, cancel=None):
    """Get our own engine, or bring it up to date."""
    kind = platform.system() if platform.system() == "Darwin" else f"{platform.system()} {platform.machine()}"
    if kind not in FILES:
        raise ToolError(f"There is no built-in AI engine for {kind}. Install Ollama from https://ollama.com/download.")
    if not own() or outdated():
        name, size, checksum = FILES[kind]
        DIR.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(DIR).free
        if free < size * 3.5:
            raise ToolError(f"Not enough disk space: the AI engine needs {size * 3.5 / 1e9:.0f} GB while installing, "
                            f"and {free / 1e9:.0f} GB is free.")
        archive, new = DIR / f"{ENGINE_VERSION}-{name}", DIR / "engine-new"
        fetch(SOURCE + name, archive, checksum, say, cancel)
        say("Unpacking the AI engine")
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir()
        try:
            unpack(archive, new)
        except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError, subprocess.CalledProcessError) as e:
            raise ToolError(f"The AI engine could not be unpacked: {e}") from None
        (new / "ready").write_text(ENGINE_VERSION, "utf-8")
        if ENGINE.exists():
            stop_leftovers()
            shutil.rmtree(ENGINE)
        new.rename(ENGINE)
        archive.unlink()
    adopt(say)
    return "The AI engine is ready."


def adopt(say=print):
    """Use the AI models that an installed Ollama already downloaded, without taking up space twice."""
    theirs = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
    if MODELS.exists() or (DIR / "models-are-in").exists() or not (theirs / "manifests").is_dir():
        return
    new = MODELS.with_name("models-new")
    shutil.rmtree(new, ignore_errors=True)
    try:
        for p in theirs.rglob("*"):
            if p.is_file() and "-partial" not in p.name:
                to = new / p.relative_to(theirs)
                to.parent.mkdir(parents=True, exist_ok=True)
                if "blobs" in p.relative_to(theirs).parts:
                    os.link(p, to)               # the same file under a second name: no extra space
                else:
                    shutil.copy2(p, to)
        new.rename(MODELS)
        say("Your existing AI models are kept.")
    except OSError:                              # for example on another drive: use them where they are
        shutil.rmtree(new, ignore_errors=True)
        (DIR / "models-are-in").write_text(str(theirs), "utf-8")
        say(f"Your existing AI models are used where they are, in {theirs}.")


def path():
    """PATH for commands. Our own Python is there for computers that have no other."""
    old = os.environ.get("PATH", "")
    if os.name != "nt" or not (PYTHON / "python.exe").is_file():
        return old
    parts = old.split(os.pathsep)
    # Before the Microsoft Store's stand-in, which only opens the Store; after any real Python.
    at = next((i for i, p in enumerate(parts) if "windowsapps" in p.lower()), len(parts))
    return os.pathsep.join(parts[:at] + [str(PYTHON), str(PYTHON / "Scripts")] + parts[at:])


def stop(process):
    """Stop the engine we started, with the parts that hold the model."""
    kill_tree(process)
