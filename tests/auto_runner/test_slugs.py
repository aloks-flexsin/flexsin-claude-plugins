"""auto-runner plugin: request slugs and branch briefs end on a whole word."""
import pytest

from tests.auto_runner.test_runner import ar

tasks = ar.autotasks


@pytest.mark.parametrize('title,expected', [
    ('PR description rules fro autorunner', 'pr-description-rules-fro'),
    ('Supervisor P0 – P1 (decision record 0010)', 'supervisor-p0-p1-decision'),
    ('Short title', 'short-title'),
    ('a' * 50, 'a' * 30),                                  # one long word is still cut at the limit
    ('', 'task'),
])
def test_task_brief_ends_on_a_whole_word(title, expected):
    assert tasks.brief(title) == expected
    assert len(tasks.brief(title)) <= 30


@pytest.mark.parametrize('title', ['PR description rules fro autorunner', 'Supervisor P0 – P1 (decision record 0010)'])
def test_branch_brief_of_a_task_slug_is_not_cut_again(title):
    slug = f'task-36-{tasks.brief(title)}'
    assert ar.branch_brief(slug) == slug
    long_number = f'task-123456-{tasks.brief(title)}'
    assert ar.branch_brief(long_number) == long_number


def test_branch_brief_cuts_a_plain_slug_at_a_whole_word():
    assert ar.branch_brief('add-a-very-long-feature-name-that-goes-on-and-on') == 'add-a-very-long-feature-name-that-goes'
    assert ar.branch_brief('x' * 60) == 'x' * 40
    assert ar.branch_brief('') == 'work'
