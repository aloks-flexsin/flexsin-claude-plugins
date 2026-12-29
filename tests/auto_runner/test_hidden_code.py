"""Guard against hidden code (the December 2026 attack): a payload pushed off screen behind a long run of spaces, or a
known marker of it, in any tracked file; and the other hiding places researchers report for the same malware family
(PolinRider): fake fonts, editor tasks that run when a folder opens, its batch file and its npm packages. Runs in the `tests` check. It reads files as text and never runs them."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_LINE = 1000
CODE = {".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx", ".py", ".sh", ".ps1", ".yml", ".yaml"}
MINIFIED = {"auto-runner/central/static/site/cairnwright.js"}       # built bundle: exempt from the line length only
PADDING = re.compile(r"[ \t\u00a0]{120,}\S")
# written in two parts so this file does not match itself
MARKERS = re.compile("|".join([r"_\$" + r"_[0-9a-f]{4}\b", r"global\.o" + r"\s*=\s*['\"]", r"global\[[^\]]{1,80}\]" + r"\s*=\s*require\b",
    r"global\[['\"](?:!|_V)['\"]\]" + r"\s*=", "rmcej" + "%otb%", "Cot%3t" + "=shtP"]))
BATCH = "temp_auto" + "_push.bat"
FONTS = {".woff": (b"wOFF",), ".woff2": (b"wOF2",), ".ttf": (b"\0\1\0\0", b"true", b"ttcf"), ".otf": (b"OTTO", b"\0\1\0\0")}
AUTORUN = re.compile(r'"runOn"\s*:\s*"folderOpen"')
PACKAGES = re.compile(r"\b(?:tailwind-(?:mainanimation|autoanimation|animationbased)"
                      r"|tailwindcss-(?:style-animate|typography-style|style-modify|animate-style))\b")
PACKAGE_FILES = {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}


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


def file_problems(name, data):
    """-> what is wrong with one file, from its name and bytes."""
    path, text, out = Path(name), data.decode("utf-8", "replace"), []
    if path.name.lower() == BATCH:
        out.append(f"{name}: the malware's own batch file")
    if path.name == ".gitignore" and re.search(re.escape(BATCH) + r"|^/?config\.bat\s*$", text, re.M):
        out.append(f"{name}: hides the malware's batch file")
    if path.suffix.lower() in FONTS and not data.startswith(FONTS[path.suffix.lower()]):
        out.append(f"{name}: not a real font file")
    if path.parent.name == ".vscode" and AUTORUN.search(text):
        out.append(f"{name}: a task that runs when the folder opens")
    if path.name in PACKAGE_FILES and PACKAGES.search(text):
        out.append(f"{name}: a known malicious npm package")
    if b"\0" not in data:
        return out + problems(name, text)
    if path.suffix in CODE:
        out.append(f"{name}: a NUL byte in a code file")
    if MARKERS.search(text):
        out.append(f"{name}: a known malware marker")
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
        found += file_problems(name, path.read_bytes())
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


def test_the_guard_sees_the_other_variants_and_hiding_places():
    for marker in ("global['!']" + "='8-1'", "global['_V']" + "='8-st1'", '("rmcej' + '%otb%",1)', "Cot%3t" + "=shtP"):
        assert problems("postcss.config.mjs", marker), marker
    bad = {
        "tools/" + BATCH: b"@echo off", ".gitignore": b"node_modules\nconfig.bat\n", "public/fa-solid-400.woff2": b"var a=1",
        ".vscode/tasks.json": b'{"runOptions": {"runOn": "folderOpen"}}', "web/package.json": b'{"tailwindcss-style-animate": "1"}',
        "a.mjs": b"x()\0", "logo.png": b"\x89PNG\0" + b"_$" + b"_934d",
    }
    for name, data in bad.items():
        assert len(file_problems(name, data)) == 1, name
    good = {
        ".gitignore": b"node_modules\n", "a.woff2": b"wOF2\0\1", "a.ttf": b"\0\1\0\0\0", "logo.png": b"\x89PNG\0",
        ".vscode/tasks.json": b'{"tasks": []}', "package.json": b'{"tailwindcss-animate": "1", "tailwindcss": "4"}',
    }
    for name, data in good.items():
        assert not file_problems(name, data), name
