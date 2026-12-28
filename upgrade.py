"""New versions of Local Coder: its own improvements, and releases from GitHub.

Its own improvements happen on a copy. The copy only replaces the running version after your
OK and after it passes the current version's own tests. A release is downloaded and tested in
the same way. The old version is always kept, so you can go back.
"""
import os
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import studio
from common import HERE, HOME, ToolError, run_process, write_private

REPO = "Fearless96/Local-Coder"          # new versions come from the main branch here
NEXT, PREVIOUS = HOME / "next", HOME / "previous"
UPDATE, SKIP = HOME / "update", HOME / "skip-version"
IGNORE = shutil.ignore_patterns("__pycache__", ".git", "*.pyc", "*.tmp")


def copy_app(src, dst):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=IGNORE)


def start():
    copy_app(HERE, NEXT)
    return NEXT


# A version from GitHub passed every test there, on Windows too. Here it must start, answer and update.
QUICK = ["-k", "WebTests", "-k", "UpdateTests"]


def test(folder, tests=None, only=None):
    """Run the tests against a version, always using the trusted copy of the tests."""
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp) / "app"
        copy_app(folder, trial)
        copy_app(tests or HERE / "tests", trial / "tests")
        return run_process([sys.executable, "-m", "unittest", "discover", "tests", *(only or [])], timeout=180,
                           cwd=trial, env={"LOCAL_CODER_HOME": str(Path(tmp) / "home"),
                                          "LOCAL_CODER_PACK": str(studio.PACK)})


def replace(src):
    if not os.access(HERE, os.W_OK):
        raise ToolError(f"No permission to change {HERE}.")
    for item in src.iterdir():
        target = HERE / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def install():
    if not (NEXT / "coder.py").is_file():
        raise ToolError("There is no new version yet. Choose \"Improve this app\" first.")
    result = test(NEXT)
    if not result.startswith("exit code 0"):
        raise ToolError("Not installed: the new version fails its tests.\n" + result[-1500:])
    copy_app(HERE, PREVIOUS)
    replace(NEXT)
    changed().touch()
    shutil.rmtree(NEXT)


def undo():
    if not (PREVIOUS / "coder.py").is_file():
        raise ToolError("There is no previous version to go back to.")
    left = version()
    replace(PREVIOUS)
    if not (PREVIOUS / changed().name).exists():
        changed().unlink(missing_ok=True)
    if left != version():
        write_private(SKIP, text(left))  # don't install it again by itself
    shutil.rmtree(PREVIOUS)


# ---------------------------------------------------------------- Releases from GitHub

def changed():
    """This file is there when Local Coder has changed its own code."""
    return HERE / "changed-by-itself"


def parse(words):
    m = re.fullmatch(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})", words.strip())
    return tuple(map(int, m.groups())) if m else None


def text(numbers):
    return ".".join(map(str, numbers)) if numbers else ""


def version(folder=None):
    """Without a folder: the version that is running, also when newer files were put in its place."""
    if folder is None and HERE == RUNNING[0]:
        return RUNNING[1]
    try:
        return parse(((folder or HERE) / "VERSION").read_text("utf-8")) or (0, 0, 0)
    except (OSError, ValueError):
        return 0, 0, 0


RUNNING = None, None
RUNNING = HERE, version()


def replaced():
    """The version on disk, if that is no longer the one that is running."""
    return version(HERE) if version(HERE) != version() else None


def ready():
    """The version that is downloaded and tested, if it is newer than this one."""
    return version(UPDATE) if version(UPDATE) > version() else None


def download(url, limit=50_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": "local-coder"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read(limit + 1)
    except (OSError, ValueError) as e:
        raise ToolError(f"New versions could not be checked ({getattr(e, 'reason', e)}).") from None
    if len(data) > limit:
        raise ToolError("The new version is far too big; not installed.")
    return data


def unpack(data, folder):
    """Unpack GitHub's zip, which has everything in one folder. Returns that folder."""
    file = folder / "new.zip"
    file.write_bytes(data)
    try:
        with zipfile.ZipFile(file) as z:
            if sum(i.file_size for i in z.infolist()) > 200_000_000:
                raise ToolError("The new version is far too big; not installed.")
            for item in z.infolist():
                done = Path(z.extract(item, folder / "new"))     # never leaves this folder
                if item.external_attr >> 16 & 0o100 and done.is_file():
                    done.chmod(0o755)
    except zipfile.BadZipFile:
        raise ToolError("The download of the new version was damaged.") from None
    found = list((folder / "new").glob("*/coder.py"))
    if len(found) != 1:
        raise ToolError("The download of the new version was not complete.")
    return found[0].parent


def check(again=False):
    """Download and test a newer version. Returns a line for the user.

    again = also a version that failed or was undone before.
    """
    if (HERE / ".git").exists():
        git = True
    else:
        git = False
    newest = parse(download(f"https://raw.githubusercontent.com/{REPO}/main/VERSION", 100).decode("utf-8", "replace"))
    if not newest:
        raise ToolError("New versions could not be checked: unexpected answer from GitHub.")
    if newest <= version():
        return f"Local Coder {text(version())} is the newest version."
    if git:
        return f"Local Coder {text(newest)} is available. This copy is a Git folder: update it with git pull."
    if ready() != newest:
        skip = parse(SKIP.read_text("utf-8")) if SKIP.exists() else None
        if skip == newest and not again:
            return f"Local Coder {text(newest)} is skipped, as it did not work here before."
        with tempfile.TemporaryDirectory() as tmp:
            new = unpack(download(f"https://codeload.github.com/{REPO}/zip/refs/heads/main"), Path(tmp))
            if version(new) <= version():
                raise ToolError("GitHub is still preparing the new version; try again later.")
            newest, result = version(new), test(new, new / "tests", QUICK)
            if not result.startswith("exit code 0"):
                write_private(SKIP, text(newest))
                raise ToolError(f"Local Coder {text(newest)} fails its tests on this computer, so it "
                                "is not installed.")
            copy_app(new, UPDATE)
        SKIP.unlink(missing_ok=True)
    return f"Local Coder {text(newest)} is downloaded and tested."


def update():
    if not ready():
        raise ToolError("There is no new version to install.")
    copy_app(HERE, PREVIOUS)
    replace(UPDATE)
    changed().unlink(missing_ok=True)
    shutil.rmtree(UPDATE)
