"""Central service: the accessibility pass (phase 4d of the board redesign). Text colours meet WCAG AA (4.5:1) on the
backgrounds they sit on in both themes, every page starts with a skip link to `main`, and every button and link on the
main pages has a name a screen reader can say (its text, an aria-label, or a labelled icon inside)."""
import re
from html.parser import HTMLParser

import pytest

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import add, clock, team  # noqa: F401  (fixtures)
from .test_theme import CSS, _ratio, _tokens


def tokens(theme):
    """The theme's colours, the to-do colours (set on `html`) included."""
    t = _tokens(theme)
    css = CSS.read_text(encoding='utf-8')
    for block in re.findall(r'(?<![\w\]-])(?:html|:root)(\[data-theme="dark"\])?\{([^}]*)\}', css):
        if not block[0] or theme == 'dark':
            t.update(re.findall(r'--(td-[\w-]+):\s*(#[0-9a-fA-F]{6})', block[1]))
    t.setdefault('surface', '#ffffff')
    return t


TEXT_ON = [('text', 'bg'), ('text', 'surface'), ('muted', 'bg'), ('muted', 'surface'), ('muted', 'neutral-soft'),
           ('brand', 'bg'), ('brand', 'surface'), ('bad', 'bg'), ('ok', 'bg'), ('attn', 'bg'),
           ('td-p1', 'bg'), ('td-p1', 'surface'), ('td-p2', 'bg'), ('td-p2', 'surface')]


@pytest.mark.parametrize('theme', ['light', 'dark'])
@pytest.mark.parametrize('fg,bg', TEXT_ON)
def test_text_colours_have_aa_contrast(theme, fg, bg):
    t = tokens(theme)
    assert _ratio(t[fg], t[bg]) >= 4.5, '%s on %s in %s: %.2f' % (fg, bg, theme, _ratio(t[fg], t[bg]))


class Names(HTMLParser):
    """Each <a href> and <button> with the text a screen reader would say for it."""
    def __init__(self):
        super().__init__()
        self.open, self.found = [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.open and (a.get('aria-label') and tag in ('svg', 'span')):
            self.open[-1]['name'] += ' ' + a['aria-label']
        if self.open and tag == 'img' and a.get('alt'):
            self.open[-1]['name'] += ' ' + a['alt']
        if tag == 'button' or (tag == 'a' and 'href' in a):
            self.open.append({'tag': tag, 'attrs': a, 'name': a.get('aria-label') or a.get('aria-labelledby') or ''})

    def handle_endtag(self, tag):
        if tag in ('a', 'button') and self.open and self.open[-1]['tag'] == tag:
            self.found.append(self.open.pop())

    def handle_data(self, data):
        if self.open:
            self.open[-1]['name'] += data


def unnamed(page):
    p = Names()
    p.feed(page)
    return [(e['tag'], e['attrs']) for e in p.found if not e['name'].strip()]


def test_every_page_starts_with_a_skip_link(team):
    page = team['clients']['dev'].get('/my').get_data(as_text=True)
    body = page[page.index('<body'):]
    assert re.match(r'<body[^>]*>\s*<a class="skip-link" href="#main">Skip to content</a>', body)
    assert '<main id="main" tabindex="-1"' in page


@pytest.mark.parametrize('path', ['/projects/alpha/tasks?view=board&group=none', '/projects/alpha/tasks?view=board&group=priority',
                                  '/projects/alpha/tasks?view=list', '/projects/alpha/tasks/1', '/my', '/todos', '/now',
                                  '/projects/alpha/blockers', '/projects/alpha/runs'])
def test_every_button_and_link_has_a_name(team, path):
    add(team, title='Named things', priority='1', labels='bug', est='1h')
    assert unnamed(team['clients']['dev'].get(path).get_data(as_text=True)) == []


def test_the_name_check_catches_an_icon_only_link():
    assert unnamed('<a href="/x"><svg aria-hidden="true"></svg></a><button type="button"> </button>') == [
        ('a', {'href': '/x'}), ('button', {'type': 'button'})]
    assert unnamed('<a href="/x"><svg role="img" aria-label="Runs"></svg></a><button aria-label="Close">x</button>') == []


def test_the_dark_theme_reads_its_own_todo_colours():
    assert tokens('dark')['td-p2'] != tokens('light')['td-p2']
