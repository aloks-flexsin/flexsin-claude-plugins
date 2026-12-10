"""Central service: autofill through Groq and the comparison with the rules (decision record 0014, decision 7). Every
call goes to a fake sender: tests never reach the network."""
import datetime
import io
import json
import urllib.error

import pytest

from central import autofill, cli, config, todos

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_todos import NOW, acct, make

ALPHA = {"id": "p1", "slug": "alpha", "name": "Alpha"}
BILLING = {"id": "p2", "slug": "billing-portal", "name": "Billing Portal"}
GROQ = {"mode": "groq", "asked": "groq", "key": "gsk_test", "model": "openai/gpt-oss-20b"}


def reply(**answer):
    return {"choices": [{"message": {"content": json.dumps(answer)}}]}


class Fake:
    """Answers each call with the next item of `answers` (a dict reply, or an exception to raise) and keeps the calls."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": headers, "body": body, "timeout": timeout})
        got = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(got, Exception):
            raise got
        return got


def rules_for(note, projects=(ALPHA, BILLING), history=()):
    return autofill.guess_from(note, list(projects), list(history))


# ---------- settings ----------

@pytest.mark.parametrize("env, mode, asked", [
    ({}, "rules", "rules"), ({"CENTRAL_AUTOFILL": "nonsense"}, "rules", "rules"),
    ({"CENTRAL_AUTOFILL": "groq"}, "rules", "groq"), ({"CENTRAL_AUTOFILL": "Compare"}, "rules", "compare"),
    ({"CENTRAL_AUTOFILL": "groq", "GROQ_API_KEY": "k"}, "groq", "groq"),
    ({"CENTRAL_AUTOFILL": "compare", "GROQ_API_KEY": "k", "CENTRAL_GROQ_MODEL": "m"}, "compare", "compare"),
])
def test_the_mode_needs_a_key_for_groq(env, mode, asked):
    got = config.autofill(env)
    assert (got["mode"], got["asked"]) == (mode, asked)
    assert got["model"] == env.get("CENTRAL_GROQ_MODEL", config.GROQ_DEFAULT_MODEL)
    assert set(config.AUTOFILL_VARS) <= set(config.ENV_VARS)


# ---------- the Groq guess ----------

def test_a_good_answer_is_used_and_only_names_labels_and_the_redacted_note_go_out():
    note = "deploy billing with token sk-" + "a" * 30
    rules = rules_for(note)
    fake = Fake(reply(project="billing portal", priority=1, labels=["bug"],
                      confidence={"project": 0.9, "priority": 0.7, "labels": 2}))
    history = [{"id": "h", "title": "Fix the cart", "project_name": "Shop", "priority": 2, "labels": '["urgent-fix"]'}]
    ticks = iter([10.0, 10.25])
    got = autofill.groq_guess_from(note, [ALPHA, BILLING], history, rules, GROQ, fake, clock=lambda: next(ticks))
    assert (got["project"], got["priority"], got["labels"], got["source"]) == ("Billing Portal", 1, ["bug"], "groq")
    assert got["confidence"] == {"project": 0.9, "priority": 0.7, "labels": 1.0} and got["kept"] == [] and got["ms"] == 250
    call = fake.calls[0]
    assert call["url"] == autofill.GROQ_URL and call["headers"]["Authorization"] == "Bearer gsk_test"
    assert call["timeout"] == autofill.GROQ_TIMEOUT and call["body"]["model"] == GROQ["model"]
    assert call["body"]["max_tokens"] == autofill.MAX_REPLY
    sent = call["body"]["messages"][1]["content"]
    assert "sk-aaaa" not in sent and "[redacted]" in sent
    assert '"Alpha"' in sent and '"Billing Portal"' in sent and '"Shop"' in sent and '"urgent-fix"' in sent
    assert "Fix the cart" not in sent                                           # past to-do titles never go out


def test_an_invented_project_or_label_and_a_bad_priority_take_the_rules_value():
    note = "alpha banner"
    rules = rules_for(note)
    got = autofill.groq_guess_from(note, [ALPHA, BILLING], [], rules, GROQ,
                                   Fake(reply(project="Mars Base", priority=2, labels=["made-up"])))
    assert got["project"] == rules["project"] == "Alpha" and got["priority"] == 2 and got["labels"] == rules["labels"]
    assert got["kept"] == ["project", "labels"]
    got = autofill.groq_guess_from(note, [ALPHA], [], rules, GROQ, Fake(reply(project=None, priority="9", labels=[])))
    assert got["project"] is None and got["priority"] == rules["priority"] and got["kept"] == ["priority"]


@pytest.mark.parametrize("answer", [{"choices": []}, {"choices": [{"message": {"content": "not json"}}]},
                                    {"choices": [{"message": {"content": "[1, 2]"}}]},
                                    reply(project="Nope", priority=7, labels="x"),
                                    autofill.LLMError("HTTP 429")])
def test_nothing_usable_is_an_error(answer):
    with pytest.raises(autofill.LLMError):
        autofill.groq_guess_from("x", [ALPHA], [], rules_for("x"), GROQ, Fake(answer))


def test_the_real_sender_turns_failures_into_llm_errors(monkeypatch):
    seen = {}

    def refuse(request, timeout):
        seen["agent"] = request.get_header("User-agent")
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, io.BytesIO(b'{"error": "rate  limit"}'))
    monkeypatch.setattr("urllib.request.urlopen", refuse)
    with pytest.raises(autofill.LLMError, match=r'HTTP 429: \{"error": "rate limit"\}'):
        autofill.groq_sender(autofill.GROQ_URL, {"Authorization": "Bearer gsk_x"}, {"a": 1}, 1)
    assert seen["agent"] == autofill.USER_AGENT and "Python-urllib" not in seen["agent"]

    def offline(request, timeout):
        raise TimeoutError()
    monkeypatch.setattr("urllib.request.urlopen", offline)
    with pytest.raises(autofill.LLMError, match="TimeoutError"):
        autofill.groq_sender(autofill.GROQ_URL, {}, {"a": 1}, 1)


def test_a_reasoning_model_gets_a_short_reasoning_effort_and_room_for_the_json():
    fake = Fake(reply(project="Alpha", priority=2, labels=[]))
    autofill.groq_guess_from("x", [ALPHA], [], rules_for("x"), dict(GROQ, model="openai/gpt-oss-20b"), fake)
    autofill.groq_guess_from("x", [ALPHA], [], rules_for("x"), dict(GROQ, model="some/other-model"), fake)
    reasoning, other = fake.calls[0]["body"], fake.calls[1]["body"]
    assert reasoning["reasoning_effort"] == "low" and reasoning["max_tokens"] >= 1000
    assert "reasoning_effort" not in other


# ---------- the mode, with the database ----------

def settings(mode, fake=None):
    cfg = {"CENTRAL_AUTOFILL": mode, "GROQ_API_KEY": "gsk_test"}
    if fake is not None:
        cfg["LLM_SENDER"] = fake
    return cfg


def guesses_of(conn, todo_id):
    return {r["source"]: dict(r) for r in conn.query("SELECT * FROM todo_guess WHERE todo_id = ?", (todo_id,))}


def test_rules_mode_never_calls_out(conn, world):
    fake = Fake(reply(project="Alpha", priority=1, labels=[]))
    row = todos.create_slot(conn, acct(conn, "owner"), "3-4pm alpha notes", NOW, cfg={"LLM_SENDER": fake})
    assert fake.calls == [] and set(guesses_of(conn, row["id"])) == {"rules"}


def test_groq_mode_applies_the_llm_and_keeps_both(conn, world):
    fake = Fake(reply(project="Alpha", priority=1, labels=[], confidence={"project": 0.3, "priority": 0.9}))
    row = todos.create_slot(conn, acct(conn, "owner"), "2pm 30m lunch", NOW, cfg=settings("groq", fake))
    assert row["project_name"] == "Alpha" and row["priority"] == 1
    g = guesses_of(conn, row["id"])
    assert g["groq"]["shown"] == 1 and g["rules"]["shown"] == 0 and g["groq"]["model"] == config.GROQ_DEFAULT_MODEL
    assert autofill.unsure(autofill.shown_for(conn, row["account_id"])[row["id"]], "project")   # 0.3: shows "?"


def test_a_failed_call_shows_the_rules_and_keeps_the_error(conn, world):
    row = todos.create_slot(conn, acct(conn, "owner"), "10am 1h write", NOW,
                            cfg=settings("groq", Fake(autofill.LLMError("HTTP 429"))))
    g = guesses_of(conn, row["id"])
    assert g["rules"]["shown"] == 1 and g["groq"]["shown"] == 0 and g["groq"]["error"] == "HTTP 429"
    assert row["priority"] == g["rules"]["priority"]


def test_compare_mode_alternates_which_guess_is_shown(conn, world):
    me = acct(conn, "owner")
    fake = Fake(reply(project="Alpha", priority=4, labels=[]))
    first = todos.create_slot(conn, me, "9am 1h one", NOW, cfg=settings("compare", fake))
    second = todos.create_slot(conn, me, "11am 1h two", NOW, cfg=settings("compare", fake))
    assert first["number"] == 1 and first["priority"] == 4                     # odd: the LLM's
    assert guesses_of(conn, first["id"])["groq"]["shown"] == 1
    assert second["priority"] == 3 and guesses_of(conn, second["id"])["rules"]["shown"] == 1   # even: the rules'
    assert len(fake.calls) == 2


# ---------- the comparison ----------

def test_report_judges_settled_guesses_on_the_fields_they_filled(conn, world):
    me = acct(conn, "owner")
    fake = Fake(reply(project="Alpha", priority=1, labels=[]))
    one = todos.create_slot(conn, me, "9am 1h alpha planning", NOW, cfg=settings("compare", fake))   # Groq shown
    two = todos.create_slot(conn, me, "11am 1h lunch !2", NOW, cfg=settings("compare", fake))        # rules shown
    todos.update(conn, me, one["number"], {"priority": "3"}, NOW)              # the person fixes Groq's priority
    assert autofill.report(conn, NOW) ["groq"]["judged"] == 0                  # nothing settled yet
    todos.set_status(conn, me, two["number"], "done", NOW)
    later = autofill.report(conn, NOW + datetime.timedelta(hours=25))
    groq, rules = later["groq"], later["rules"]
    assert groq["guesses"] == 2 and groq["judged"] == 2 and rules["judged"] == 2
    assert groq["rate"]["project"] == 100              # Alpha on both; "lunch" kept the rules' fallback, Alpha too
    assert groq["rate"]["priority"] == 0               # 1 on #1 (changed to 3); typed !2 on #2 is no test
    assert rules["rate"]["priority"] == 100            # the rules said 3 on #1
    assert groq["corrected_rate"] == 100 and rules["corrected_rate"] == 0
    assert autofill.report(conn, NOW, account_id=acct(conn, "viewer")["id"]) == {}
    lines = autofill.report_lines(later)
    assert lines[0].split()[:3] == ["source", "guesses", "judged"] and lines[1].startswith("groq")


def test_replay_scores_both_on_past_todos(conn, world):
    """Each past to-do is guessed with itself left out, so its project must also be on another to-do (or be a project)."""
    me = acct(conn, "owner")
    for title, project in (("alpha launch email", "alpha"), ("alpha launch checklist", "alpha"),
                           ("tax filing", "Taxes"), ("tax receipts", "Taxes")):
        make(conn, title=title, project=project, priority=2)
    fake = Fake(reply(project="Taxes", priority=2, labels=[]), reply(project="Taxes", priority=2, labels=[]),
                autofill.LLMError("HTTP 429"), reply(project="Alpha", priority=2, labels=[]))        # newest first
    slept = []
    stats = autofill.replay(conn, me, GROQ, send=fake, pause=2.1, sleep=slept.append)
    assert stats["rules"]["guesses"] == 4 and stats["groq"]["errors"] == 1 and slept == [2.1, 2.1, 2.1]
    assert stats["groq"]["rate"]["project"] == 100 and stats["groq"]["error_rate"] == 25
    assert stats["groq"]["reasons"] == {"HTTP 429": 1}
    assert "groq failed 1 time: HTTP 429" in autofill.report_lines(stats)
    only_rules = autofill.replay(conn, me, dict(GROQ, key=None))
    assert set(only_rules) == {"rules"} and only_rules["rules"]["rate"]["priority"] is not None


def test_the_cli_commands(conn, world, db_url):
    out = io.StringIO()
    assert cli.main(["autofill-report"], environ={"DATABASE_URL": db_url}, out=out) == 0
    assert "no guesses yet" in out.getvalue()
    make(conn, title="alpha docs", project="alpha")
    out = io.StringIO()
    assert cli.autofill_eval(db_url, "owner@example.com", 10, 0, {}, out=out) == 0
    assert "the rules only" in out.getvalue() and "rules" in out.getvalue().splitlines()[-1]
    fake = Fake(reply(project="Alpha", priority=3, labels=[]))
    out = io.StringIO()
    assert cli.autofill_eval(db_url, "owner@example.com", 10, 0, {"GROQ_API_KEY": "k"}, out=out, send=fake) == 0
    assert out.getvalue().splitlines()[1].startswith("groq") and len(fake.calls) == 1
    err = io.StringIO()
    assert cli.autofill_eval(db_url, "nobody@example.com", 10, 0, {}, err=err) == 1


def test_the_admin_page_shows_the_mode_but_never_the_key(app, world):
    app.config.update(CENTRAL_AUTOFILL="compare", GROQ_API_KEY="gsk_secret_value", LLM_SENDER=Fake(reply()))
    page = world["clients"]["admin"].get("/admin/autofill")
    text = page.get_data(as_text=True)
    assert page.status_code == 200 and "Rules and Groq side by side" in text and "gsk_secret_value" not in text
    assert "No guesses yet" in text
    assert world["clients"]["owner"].get("/admin/autofill").status_code == 404
    app.config["GROQ_API_KEY"] = None
    assert "is not set, so the rules are used" in world["clients"]["admin"].get("/admin/autofill").get_data(as_text=True)
