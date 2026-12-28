"""Guard against hidden code (the December 2026 attack): a payload pushed off screen behind a long run of spaces, or a
known marker of it, in any tracked file. Runs in the `tests` check. It reads files as text and never runs them."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_LINE = 1000
CODE = {".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx", ".py", ".sh", ".ps1", ".yml", ".yaml"}
MINIFIED = {"auto-runner/central/static/site/cairnwright.js"}       # built bundle: exempt from the line length only
PADDING = re.compile(r"[ \t\u00a0]{120,}\S")
# written in two parts so this file does not match itself
MARKERS = re.compile("|".join([r"_\$" + r"_[0-9a-f]{4}\b", r"global\.o" + r"\s*=\s*['\"]", r"global\[[^\]]{1,80}\]" + r"\s*=\s*require\b"]))


def problems(name, text):
    """-> what is wrong with one file, as `name:line: reason`."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if PADDING.search(line):
            out.append(f"{name}:{n}: code after a long run of spaces")
        if MARKERS.search(line):
            out.append(f"{name}:{n}: a known malware marker")
        if len(line) > MAX_LINE and Path(name).suffix in CODE and name not in MINIFIED:
            out.append(f"{name}:{n}: a line of {len(line)} characters")
    return out


def test_no_tracked_file_hides_code():
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    names = [n for n in listed.split("\0") if n]
    assert len(names) > 100
    found = []
    for name in names:
        path = ROOT / name
        if path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" not in data:
            found += problems(name, data.decode("utf-8", "replace"))
    assert not found, "\n".join(found)


def test_the_guard_sees_the_attack_and_leaves_normal_code_alone():
    marker = "_$" + "_934d"
    assert problems("a.mjs", "console.log(1)" + " " * 300 + "x()") == ["a.mjs:1: code after a long run of spaces"]
    assert problems("a.mjs", f"var {marker}=1") and problems("a.md", "global.o" + "='5-1'")
    assert problems("a.mjs", "global[k]" + " = require")
    assert problems("a.ts", "x" * 1001) and not problems("a.md", "x" * 1001)
    bundle = next(iter(MINIFIED))
    assert not problems(bundle, "x" * 5000) and problems(bundle, f"{marker}=1")
    assert not problems("a.py", "x = 1" + " " * 40 + "# aligned comment")
