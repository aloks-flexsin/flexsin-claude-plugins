"""Central service: the Now page (decision record 0014): home, the present slot and the next, the day's layout, adding a
slot from a time and a note, and the chips that correct a guess."""
import datetime
import json
import os
import shutil
import subprocess

import pytest

from central import now, todos

from .test_access import post
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)
from .test_todos_browser import server  # noqa: F401  (fixture)
from .test_todos import NOW, acct, make

LOCAL = NOW.replace(tzinfo=None)          # 10:00 on 2026-12-02 with offset 0


def item(number, start, end):
    return {"number": number, "start": start, "end": end}


def test_layout_puts_overlapping_slots_side_by_side():
    got = {i["number"]: (i["col"], i["cols"]) for i in now.layout([item(1, 600, 660), item(2, 630, 690),
                                                                    item(3, 660, 720), item(4, 800, 830)])}
    assert got == {1: (0, 2), 2: (1, 2), 3: (0, 2), 4: (0, 1)}


def rows_with(conn, **slots):
    me = acct(conn, "owner")
    for title, (time, est) in slots.items():
        make(conn, title=title, due_on="2026-12-02", due_time=time, est=est)
    return todos.all_of(conn, me, NOW)


def test_day_view_finds_now_and_next(conn, world):
    rows = rows_with(conn, Standup=("09:45", "30m"), Review=("11:00", None), Early=("06:00", "1h"))
    v = now.day_view(rows, LOCAL.date(), LOCAL)
    assert v["current"]["title"] == "Standup" and v["next"]["title"] == "Review" and v["free_until"] is None
    assert v["start"] == 6 * 60 and v["end"] == 21 * 60                     # widened for the 06:00 slot
    review = [t for t in v["timed"] if t["title"] == "Review"][0]
    assert review["no_length"] and review["end_text"] == "11:30"


def test_day_view_free_until_and_no_time_yet(conn, world):
    rows = rows_with(conn, Later=("14:00", "1h"))
    make(conn, title="Untimed", due_on="2026-12-02")
    make(conn, title="Overdue", due_on="2026-11-30")
    v = now.day_view(todos.all_of(conn, acct(conn, "owner"), NOW), LOCAL.date(), LOCAL)
    assert v["current"] is None and v["free_until"] == "14:00"
    assert {t["title"] for t in v["untimed"]} == {"Untimed", "Overdue"}
    other = now.day_view(rows, datetime.date(2026, 12, 3), LOCAL)
    assert not other["is_today"] and other["current"] is None and other["timed"] == []


def test_home_is_now_and_the_page_shows_the_day(app, world, conn):
    app.config["CLOCK"] = lambda: NOW
    c = world["clients"]["owner"]
    resp = c.get("/")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/now")
    make(conn, title="Write the brief", due_on="2026-12-02", due_time="09:30", est="1h")
    page = c.get("/now").get_data(as_text=True)
    assert "data-now-grid" in page and "Write the brief" in page and 'aria-current="page">' in page and '<span class="grow side-text">Now</span>' in page
    assert "<h1 class=\"now-title\"><a href=\"/todos/1\">Write the brief</a>" in page        # now: 09:30-10:30
    assert 'data-start="570" data-end="630"' in page


def test_adding_a_slot_from_the_box_and_from_a_drag(app, world, conn):
    app.config["CLOCK"] = lambda: NOW
    c = world["clients"]["owner"]
    assert post(c, "/now/slots", text="3-4pm call the vendor about the invoice", tz_offset="0").status_code == 302
    resp = post(c, "/now/slots", text="Plan", day="2026-12-05", start="09:00", end="09:45")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/now?day=2026-12-05")
    me = acct(conn, "owner")
    first, second = todos.get(conn, me, 1), todos.get(conn, me, 2)
    assert (first["title"], first["due_time"], first["est_minutes"]) == ("call the vendor about the invoice", "15:00", 60)
    assert (second["due_on"], second["due_time"], second["est_minutes"]) == ("2026-12-05", "09:00", 45)
    bad = post(c, "/now/slots", text="x", start="99:00")
    assert bad.status_code == 302 and "error=" in bad.headers["Location"]


def test_a_chip_changes_one_field_and_done_finishes(app, world, conn):
    app.config["CLOCK"] = lambda: NOW
    c = world["clients"]["owner"]
    post(c, "/now/slots", text="10-11am lunch", tz_offset="0")
    me = acct(conn, "owner")
    assert post(c, "/now/todos/1/chip", field="project", value="alpha").status_code == 302
    assert post(c, "/now/todos/1/chip", field="priority", value="1").status_code == 302
    t = todos.get(conn, me, 1)
    assert t["project_name"] == "Alpha" and t["priority"] == 1
    assert "error=" in post(c, "/now/todos/1/chip", field="title", value="x").headers["Location"]
    assert post(c, "/now/todos/1/done").status_code == 302 and todos.get(conn, me, 1)["status"] == "done"


def test_someone_elses_todo_is_not_found(world, conn):
    make(conn, title="Mine")
    other = world["clients"]["viewer"]
    assert post(other, "/now/todos/1/chip", field="priority", value="1").status_code == 404
    assert post(other, "/now/todos/1/done").status_code == 404


def test_before_init_db_adds_the_guess_table_the_page_still_works(app, world, conn):
    app.config["CLOCK"] = lambda: NOW
    conn.execute("DROP TABLE todo_guess")
    conn.commit()
    c = world["clients"]["owner"]
    assert post(c, "/now/slots", text="9-11am plan the week", tz_offset="0").status_code == 302
    assert post(c, "/now/todos/1/chip", field="priority", value="2").status_code == 302
    page = c.get("/now").get_data(as_text=True)
    assert "plan the week" in page and todos.get(conn, acct(conn, "owner"), 1)["priority"] == 2


def test_the_page_has_a_full_screen_button_for_the_script(app, world):
    app.config["CLOCK"] = lambda: NOW
    page = world["clients"]["owner"].get("/now").get_data(as_text=True)
    assert "data-now-full" in page and "Full screen" in page


FULL = os.path.join(os.path.dirname(__file__), "browser", "now_full.js")
DRAG = os.path.join(os.path.dirname(__file__), "browser", "now_drag.js")


def test_drag_down_the_day_adds_a_slot(server, conn):
    """In Chromium: drag from 15:00 to 16:00 on today's timeline, type a note, and the slot is saved with that time."""
    if not shutil.which("node"):
        pytest.skip("no Node")
    run = subprocess.run(["node", DRAG, server, "owner@example.com", PW, str(15 * 60), str(16 * 60)],
                         capture_output=True, text=True, timeout=120)
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get("ok"), result.get("error") or run.stderr[-2000:]
    row = todos.get(conn, acct(conn, "owner"), 1)
    assert (row["title"], row["due_time"], row["est_minutes"]) == ("Dragged slot", "15:00", 60)


def test_full_screen_hides_the_menus_and_esc_leaves_it(server):
    """In Chromium: the button hides the top bar and sidebar and makes the day taller; Esc and a reload behave."""
    if not shutil.which("node"):
        pytest.skip("no Node")
    run = subprocess.run(["node", FULL, server, "owner@example.com", PW], capture_output=True, text=True, timeout=120)
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get("ok"), result.get("error") or run.stderr[-2000:]
