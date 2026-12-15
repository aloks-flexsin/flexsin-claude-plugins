"""The workflows the plugin ships (decision record 0017): format, guard rails and docs. No network, no live Claude."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "auto-runner"
WORKFLOWS = PLUGIN / "workflows"
NAMES = ["understand", "implement", "verify"]
FILES = sorted(WORKFLOWS.glob("*.js"))

META_RE = re.compile(r"\Aexport const meta = (\{.*?\n\})\n", re.S)
FORBIDDEN = [r"Date\.now", r"Math\.random", r"new Date\(\s*\)", r"\bimport\b", r"\brequire\s*\(", r"\bprocess\.",
             r"\bfetch\s*\(", r"\beval\s*\(", r"new Function"]
# phrases every guard-rail block must carry
GUARD_PHRASES = ["Never push", "never merge", "central tools", "never approve a plan", "orchestrating session"]


def read(path):
    return path.read_text(encoding="utf-8")


def test_the_three_workflows_exist():
    assert [p.stem for p in FILES] == sorted(NAMES)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_meta_is_a_pure_literal_with_name_and_phases(path):
    text = read(path)
    m = META_RE.match(text)
    assert m, "the file must begin with export const meta = {...}"
    literal = m.group(1)
    for bad in ("`", "${", "..."):
        assert bad not in literal
    assert not re.search(r"\w\s*\(", re.sub(r"'[^']*'", "''", literal)), "no function call in meta"
    if shutil.which("node"):
        code = "const m = new (require('vm').Script)('(' + process.argv[1] + ')').runInNewContext({}); console.log(JSON.stringify(m))"
        out = subprocess.run(["node", "-e", code, literal], capture_output=True, text=True, timeout=30)
        assert out.returncode == 0, out.stderr
        meta = json.loads(out.stdout)
    else:
        meta = None
    names = re.findall(r"name:\s*'([^']+)'", literal)
    assert names and names[0] == path.stem
    assert re.search(r"description:\s*'[^']{10,}'", literal)
    titles = re.findall(r"title:\s*'([^']+)'", literal)
    calls = re.findall(r"^phase\('([^']+)'\)", text, re.M)
    used = set(re.findall(r"phase:\s*'([^']+)'", text))
    assert titles and calls and calls == titles[: len(calls)], "phase() calls must match meta.phases titles, in order"
    assert set(titles) == set(calls) | used, "every meta phase is entered by phase() or an agent's phase option"
    if meta is not None:
        assert meta["name"] == path.stem and [p["title"] for p in meta["phases"]] == titles


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_syntax_with_node(path, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    body = read(path).replace("export const meta", "const meta", 1)
    wrapped = tmp_path / (path.stem + ".js")
    # the runtime runs the body in an async context, so wrap it the same way
    wrapped.write_text("(async function () {\n" + body + "\n})\n", encoding="utf-8")
    out = subprocess.run([node, "--check", str(wrapped)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_forbidden_apis_are_absent(path):
    code = "\n".join(l for l in read(path).splitlines() if not l.lstrip().startswith("//"))
    code = META_RE.sub("", code + "\n", count=1)
    for pat in FORBIDDEN:
        assert not re.search(pat, code), pat
    assert "args" in code, "inputs come from args"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_prompt_carries_the_guard_rails(path):
    text = read(path)
    m = re.search(r"const GUARD = \[(.*?)\]\.join", text, re.S)
    assert m, "a GUARD block is required"
    for phrase in GUARD_PHRASES:
        assert phrase in m.group(1), phrase
    # agent() is called once, inside ask(), which prepends GUARD; every other call goes through ask()
    assert re.findall(r"\bagent\(", text) == ["agent("]
    assert "const ask = (text, opts) => agent(GUARD + text, opts)" in text
    assert len(re.findall(r"\bask\(", text)) >= 2 or path.stem == "implement"
    assert not re.search(r"\bpipeline\(\s*[^,]+,\s*\(?\w*\)?\s*=>\s*agent\(", text)


def test_implement_isolates_writers_and_readers_do_not_write():
    impl = read(WORKFLOWS / "implement.js")
    assert "isolation: 'worktree'" in impl
    for name in ("understand", "verify"):
        text = read(WORKFLOWS / (name + ".js"))
        assert "isolation" not in text
        assert "read-only" in text


def test_readme_lists_the_workflows():
    readme = read(PLUGIN / "README.md")
    for name in NAMES:
        assert "workflows/" + name + ".js" in readme
        assert "/auto-runner:" + name in readme


def test_guidance_names_the_workflows():
    for rel in ("commands/auto.md", "central/work-rules.md"):
        text = read(PLUGIN / rel)
        for name in NAMES:
            assert "auto-runner:" + name in text, (rel, name)
