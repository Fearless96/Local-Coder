"""Search files for a pattern: find.py LIST PATTERN. A program of its own, as some patterns take forever:
then it can be stopped without holding up Local Coder. LIST is a JSON file with [name to show, path] pairs."""
import json
import re
import sys


def text(path):
    with open(path, "rb") as f:
        data = f.read(2_000_001)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if len(data) > 2_000_000 or b"\0" in data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def main(files, pattern):
    try:
        rx = re.compile(pattern)
    except re.error:
        rx = re.compile(re.escape(pattern))
    found = 0
    for name, path in json.load(open(files, encoding="utf-8")):
        try:
            lines = text(path).splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            if rx.search(line[:20_000]):
                print(f"{name}:{n}: {line.strip()[:200]}", flush=True)
                found += 1
                if found == 100:
                    return print("... more matches not shown")
    if not found:
        print("No matches.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main(*sys.argv[1:])
