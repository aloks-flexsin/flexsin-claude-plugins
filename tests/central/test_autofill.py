"""Central service: autofill for the Now page (decision record 0014). The rules guess a note's project, priority and
labels from the person's projects and to-dos; a correction counts double next time; guesses are kept per to-do."""
import datetime
import json

import pytest

from central import autofill, todos

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_todos import NOW, acct, make

ALPHA = {"id": "p1", "slug": "alpha", "name": "Alpha"}
BILLING = {"id": "p2", "slug": "billing-portal", "name": "Billing Portal"}


def todo(title, project=None, labels=(), priority=None, id=None):
    return {"id": id or title, "title": title, "project_name": project, "labels": json.dumps(list(labels)),
            "priority": priority}


def test_words_drop_stop_words_and_stem():
    assert autofill.words("Fixes for the meetings, 2 invoices") == ["fix", "meeting", "invoice"]


def test_project_from_its_name_and_slug():
    got = autofill.guess_from("send invoice from the billing portal", [ALPHA, BILLING], [])
    assert got["project"] == "Billing Portal" and got["confidence"]["project"] >= autofill.LOW
    assert got["source"] == "rules"


def test_project_from_past_todos_and_tasks():
    history = [todo("Vendor invoice reconciliation", "Billing Portal"), todo("Landing page copy", "Alpha")]
    got = autofill.guess_from("call vendor about invoice", [ALPHA, BILLING], history)
    assert got["project"] == "Billing Portal"
    tasks = [{"project_id": "p1", "title": "Onboarding wizard"}]
    assert autofill.guess_from("wizard step two", [ALPHA, BILLING], [], tasks)["project"] == "Alpha"


def test_a_plain_project_name_on_a_todo_is_a_candidate():
    history = [todo("Prospect demo prep", "Acme pitch")]
    assert autofill.guess_from("demo for prospect", [ALPHA], history)["project"] == "Acme pitch"


def test_no_matching_word_falls_back_to_the_most_used_project_at_low_confidence():
    history = [todo("x one", "Alpha"), todo("x two", "Alpha"), todo("y", "Billing Portal")]
    got = autofill.guess_from("lunch", [ALPHA, BILLING], history)
    assert got["project"] == "Alpha" and got["confidence"]["project"] < autofill.LOW
    assert autofill.guess_from("lunch", [], [])["project"] is None


def test_a_corrected_todo_counts_double():
    history = [todo("report numbers", "Alpha", id="a"), todo("report numbers", "Billing Portal", id="b")]
    assert autofill.guess_from("report", [ALPHA, BILLING], history, corrected={"b"})["project"] == "Billing Portal"
    assert autofill.guess_from("report", [ALPHA, BILLING], history, corrected={"a"})["project"] == "Alpha"


@pytest.mark.parametrize("note, want", [("URGENT prod outage", 1), ("client deadline review", 2),
                                        ("someday explore graphs", 4), ("write notes", 3)])
def test_priority_from_words(note, want):
    assert autofill.guess_from(note, [], [])["priority"] == want


def test_priority_from_the_projects_usual_one():
    history = [todo("alpha thing %d" % i, "Alpha", priority=2) for i in range(3)]
    got = autofill.guess_from("alpha banner", [ALPHA], history)
    assert got["priority"] == 2 and got["confidence"]["priority"] == 0.5


def test_labels_come_from_the_persons_own_labels_and_everyday_words():
    history = [todo("Quarterly tax filing", labels=["finance"]), todo("Tax receipts", labels=["finance"])]
    assert autofill.guess_from("tax summary", [], history)["labels"] == ["finance"]
    got = autofill.guess_from("call with Ravi", [], [])
    assert got["labels"] == ["meeting"] and got["confidence"]["labels"] > 0
    assert autofill.guess_from("tidy desk", [], history)["labels"] == []


def test_unsure_is_only_for_a_low_guess_that_filled_the_field_and_was_not_changed():
    info = {"confidence": {"project": 0.2, "priority": 0.9}, "applied": ["project", "priority"], "corrected": []}
    assert autofill.unsure(info, "project") and not autofill.unsure(info, "priority")
    assert not autofill.unsure(info, "labels") and not autofill.unsure(None, "project")
    assert not autofill.unsure(dict(info, corrected=["project"]), "project")


# ---------- with the database ----------

def test_create_slot_fills_what_was_not_typed_and_keeps_the_guess(conn, world):
    me = acct(conn, "owner")
    make(conn, title="Alpha release notes", project="alpha")
    row = todos.create_slot(conn, me, "3-4pm release notes !2", NOW, tz_offset=0)
    assert (row["due_on"], row["due_time"], row["est_minutes"]) == ("2026-12-02", "15:00", 60)
    assert row["title"] == "release notes" and row["priority"] == 2 and row["project_name"] == "Alpha"
    g = conn.query_one("SELECT * FROM todo_guess WHERE todo_id = ?", (row["id"],))
    assert g["source"] == "rules" and g["shown"] == 1 and json.loads(g["applied"]) == ["project", "labels"]
    assert g["project_name"] == "Alpha"


def test_create_slot_takes_a_dragged_slot_and_a_day(conn, world):
    me = acct(conn, "owner")
    row = todos.create_slot(conn, me, "Plan the sprint", NOW, tz_offset=0, day="2026-12-03", start="09:30", end="10:15")
    assert (row["due_on"], row["due_time"], row["est_minutes"]) == ("2026-12-03", "09:30", 45)
    late = todos.create_slot(conn, me, "Deploy", NOW, tz_offset=0, start="23:00", end="00:00")
    assert late["est_minutes"] == 60
    typed = todos.create_slot(conn, me, "tomorrow 2-3pm Retro", NOW, tz_offset=0, day="2026-12-02")
    assert (typed["due_on"], typed["due_time"]) == ("2026-12-03", "14:00")          # a typed date beats the day shown
    plain = todos.create_slot(conn, me, "Read the spec", NOW, tz_offset=0)
    assert plain["due_on"] == "2026-12-02" and plain["due_time"] is None
    with pytest.raises(todos.TodoError):
        todos.create_slot(conn, me, "x", NOW, start="25:00")


def test_a_long_note_keeps_its_full_text_in_the_notes(conn, world):
    text = "word " * 60
    row = todos.create_slot(conn, acct(conn, "owner"), text, NOW)
    assert len(row["title"]) <= todos.MAX_TITLE and row["title"].endswith("…") and row["notes"] == text.strip()


def test_changing_a_guessed_field_marks_the_guess_corrected(conn, world):
    me = acct(conn, "owner")
    row = todos.create_slot(conn, me, "10-11am lunch", NOW)
    todos.update(conn, me, row["number"], {"title": "Lunch out"}, NOW)
    assert conn.query_one("SELECT corrected_at FROM todo_guess WHERE todo_id = ?", (row["id"],))["corrected_at"] is None
    later = NOW + datetime.timedelta(minutes=5)
    todos.update(conn, me, row["number"], {"project": "alpha", "labels": "food"}, later)
    g = conn.query_one("SELECT corrected, corrected_at FROM todo_guess WHERE todo_id = ?", (row["id"],))
    assert json.loads(g["corrected"]) == ["project", "labels"] and g["corrected_at"]
    info = autofill.shown_for(conn, me["id"])[row["id"]]
    assert info["corrected"] == ["project", "labels"]
    assert autofill.rows_for(conn, me)[3] == {row["id"]}
