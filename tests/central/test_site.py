"""The public website (decision record 0016, section 5): the landing page at `/`, its static files and the cache rule.

No browser here: what the scene looks like and how fast it runs is checked by hand in a real browser (see the central
README, "The website scene"). These tests cover the markup, the headers, the files, the colours and the no-database rule.
"""
import gzip
import pathlib
import re
import struct

import pytest

from .test_a11y import unnamed
from .test_signin import _csrf, ada, clock, conn, signin  # noqa: F401  (fixtures)
from .test_theme import _lum, _ratio

CENTRAL = pathlib.Path(__file__).resolve().parents[2] / 'auto-runner' / 'central'
SITE = CENTRAL / 'static' / 'site'
TEMPLATES = [CENTRAL / 'templates' / 'site_base.html', CENTRAL / 'templates' / 'landing.html']
BUNDLE_BUDGET = 450 * 1024
ALLOWED_URLS = {'http://www.w3.org/1999/xhtml'}      # an XML namespace name three.js writes, never fetched


def page(client, **kw):
    resp = client.get('/', **kw)
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


# --- the landing page --------------------------------------------------------------------------------------------

def test_anonymous_home_is_the_landing_page(client):
    resp = client.get('/')
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('text/html')
    assert '<title>Central: Auto-Runner' in html and 'name="description"' in html
    assert re.match(r'<!doctype html>\s*<html lang="en" data-theme="light"', html)
    assert 'id="scene-canvas"' in html and 'aria-hidden="true"' in html
    assert resp.headers['Cache-Control'] == 'private, no-cache'


def test_a_signed_in_person_is_sent_to_now(client, conn, ada, clock):
    assert signin(client).status_code == 302
    resp = client.get('/')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/now')


def test_the_page_has_a_skip_link_first_one_main_and_one_h1(client):
    html = page(client)
    body = html[html.index('<body'):]
    assert re.match(r'<body[^>]*>\s*<a class="skip-link" href="#main">Skip to content</a>', body)
    assert len(re.findall(r'<main\b', html)) == 1 and '<main id="main" tabindex="-1"' in html
    assert len(re.findall(r'<h1\b', html)) == 1


def test_every_in_page_link_has_a_target_and_every_link_and_button_a_name(client):
    html = page(client)
    ids = set(re.findall(r'\sid="([^"]+)"', html))
    for target in re.findall(r'href="#([^"]+)"', html):
        assert target in ids, target
    assert unnamed(html) == []
    assert {'queue', 'worktree', 'tests', 'blocker', 'merge', 'keeps', 'teams', 'review', 'invite'} <= ids


def test_the_page_links_to_sign_in_and_to_the_invite_request(client):
    html = page(client)
    assert 'href="/signin"' in html
    assert 'href="/request-invite"' in html                      # the footer link
    assert re.search(r'<section[^>]*id="invite".*?<form[^>]*action="/request-invite"', html, re.S)


def test_no_inline_code_style_or_handlers_in_the_markup(client):
    rendered = page(client)
    for name, text in [('rendered page', rendered)] + [(p.name, p.read_text(encoding='utf-8')) for p in TEMPLATES]:
        assert not re.search(r'\sstyle=|<style', text), name
        assert not re.search(r'\son[a-z]+=|javascript:', text), name
        for tag in re.findall(r'<script\b[^>]*>', text):
            assert re.search(r'\ssrc=', tag), (name, tag)
    for body in re.findall(r'<script\b[^>]*>(.*?)</script>', rendered, re.S):
        assert body.strip() == ''


def test_the_security_headers_are_the_strict_global_ones(client):
    from central import CSP, SECURITY_HEADERS
    for path in ('/', '/static/site/site.css', '/robots.txt'):
        resp = client.get(path)
        for name, value in SECURITY_HEADERS.items():
            assert resp.headers[name] == value, (path, name)
    csp = client.get('/').headers['Content-Security-Policy']
    assert csp == CSP
    assert "script-src 'self'" in csp and "img-src 'self'" in csp and "style-src 'self'" in csp
    assert 'unsafe' not in csp and 'data:' not in csp and 'blob:' not in csp


def test_the_fallback_svgs_are_in_the_page_for_each_station(client):
    html = page(client)
    figures = re.findall(r'<figure class="fb-art" role="img" aria-label="[^"]+">\s*<svg', html)
    assert len(figures) == 5
    css = (SITE / 'site.css').read_text(encoding='utf-8')
    assert 'html.no-webgl .fb-art' in css and '@media (scripting:none)' in css       # shown with no WebGL or no JavaScript
    assert re.search(r'\.fb-art\{[^}]*display:none', css)


def test_the_page_does_not_depend_on_the_theme_cookie(client):
    plain = re.sub(r'name="csrf_token" value="[^"]+"', 'CSRF', page(client))
    client.set_cookie('theme', 'dark')
    other = re.sub(r'name="csrf_token" value="[^"]+"', 'CSRF', page(client))
    assert other == plain and 'data-theme="light"' in other


def test_an_anonymous_visit_opens_no_database_connection(app, monkeypatch):
    from central import db

    def boom(*args, **kwargs):
        raise AssertionError('the landing page touched the database')
    monkeypatch.setattr(db, 'connect', boom)
    client = app.test_client()
    client.environ_base['wsgi.url_scheme'] = 'https'
    assert client.get('/').status_code == 200
    assert client.get('/robots.txt').status_code == 200
    assert client.get('/static/site/site.css').status_code == 200


def test_canonical_and_open_graph_image_need_public_url(app, client):
    html = page(client)
    assert 'rel="canonical"' not in html and 'og:image"' not in html          # no address known: nothing absolute is written
    assert 'property="og:title"' in html and 'property="og:description"' in html
    app.config['PUBLIC_URL'] = 'https://www.example.test/'
    html = page(client)
    assert '<link rel="canonical" href="https://www.example.test/">' in html
    assert '<meta property="og:image" content="https://www.example.test/static/site/og.png">' in html
    assert 'og:image:alt' in html


def test_robots_allows_the_page_and_asks_crawlers_to_leave_the_rest(client):
    resp = client.get('/robots.txt')
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('text/plain')
    text = resp.get_data(as_text=True)
    assert 'Allow: /\n' in text and 'Disallow: /admin/' in text and 'Disallow: /api/' in text
    assert 'noindex' not in page(client)


# --- the files and the cache rule ------------------------------------------------------------------------------

def test_the_script_is_same_origin_deferred_on_disk_and_served_with_a_long_cache(client):
    html = page(client)
    tags = re.findall(r'<script\b[^>]*>', html)
    assert len(tags) == 1
    src = re.search(r'\ssrc="([^"]+)"', tags[0]).group(1)
    assert re.match(r'^/static/site/scene\.js\?v=[0-9a-f]{12}$', src) and ' defer' in tags[0]
    assert (SITE / 'scene.js').is_file()
    resp = client.get(src)
    assert resp.status_code == 200 and 'javascript' in resp.headers['Content-Type']
    assert resp.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    assert resp.get_data() == (SITE / 'scene.js').read_bytes()


def test_the_stylesheet_is_linked_with_its_hash_and_cached_long(client):
    html = page(client)
    href = re.search(r'<link rel="stylesheet" href="([^"]+)"', html).group(1)
    assert re.match(r'^/static/site/site\.css\?v=[0-9a-f]{12}$', href)
    resp = client.get(href)
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('text/css')
    assert resp.headers['Cache-Control'] == 'public, max-age=31536000, immutable'


def test_the_cache_rule_is_only_for_site_files_and_only_with_a_version(client):
    bare = client.get('/static/site/site.css')
    assert bare.headers['Cache-Control'] == 'public, max-age=300, must-revalidate'
    assert client.get('/static/site/site.css?v=abc').headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    other = client.get('/static/style.css?v=abc')
    assert 'immutable' not in other.headers.get('Cache-Control', '')
    assert client.get('/static/site/missing.js?v=abc').status_code == 404


def test_the_asset_helpers(app):
    from central import site
    with app.test_request_context('/'):
        digest = site.asset_version('site.css')
        assert re.fullmatch(r'[0-9a-f]{12}', digest) and site.asset_version('nope.js') == ''
        assert site.site_asset('site.css') == '/static/site/site.css?v=' + digest
        assert site.site_asset('nope.js') == '/static/site/nope.js'
        assert site.canonical_url() is None and site.public_url('/x') is None
        app.config['PUBLIC_URL'] = 'https://a.example.test'
        assert site.canonical_url() == 'https://a.example.test/' and site.public_url('/x') == 'https://a.example.test/x'


def test_the_third_party_licence_is_served(client):
    resp = client.get('/static/site/THIRD-PARTY.txt')
    text = resp.get_data(as_text=True)
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('text/plain')
    assert 'three.js 0.170.0' in text and 'The MIT License' in text and 'esbuild 0.28.2' in text
    assert 'Permission is hereby granted' in text


def test_the_bundle_is_small_self_contained_and_pinned_to_the_licence_note():
    data = (SITE / 'scene.js').read_bytes()
    text = data.decode('utf-8')
    size, zipped = len(data), len(gzip.compress(data, 9))
    assert size < BUNDLE_BUDGET, 'bundle is %d bytes (%d gzipped)' % (size, zipped)
    assert zipped < size / 2
    assert set(re.findall(r'https?://[^\s"\'`)\\]+', text)) <= ALLOWED_URLS
    assert not re.search(r'\beval\s*\(|\bimport\s*\(|new Function\s*\(|importScripts|new Worker|WebAssembly|data:image|blob:', text)
    assert 'THIRD-PARTY.txt' in text[:300]
    package = (CENTRAL / 'site-src' / 'package.json').read_text(encoding='utf-8')
    assert '"three": "0.170.0"' in package and '"esbuild": "0.28.2"' in package         # exact pins, no ranges
    assert (CENTRAL / 'site-src' / 'package-lock.json').is_file()
    assert not (CENTRAL / 'site-src' / 'node_modules' / '.git').exists()


def test_the_social_card_is_a_1200_by_630_png():
    head = (SITE / 'og.png').read_bytes()[:24]
    assert head[:8] == b'\x89PNG\r\n\x1a\n' and struct.unpack('>II', head[16:24]) == (1200, 630)


# --- colour: WCAG AA for every text colour of site.css ---------------------------------------------------------

CSS = SITE / 'site.css'


def _site_tokens():
    css = CSS.read_text(encoding='utf-8')
    root = re.search(r':root\{([^}]*)\}', css).group(1)
    return dict(re.findall(r'--([\w-]+):\s*(#[0-9a-fA-F]{6})', root)), css


LIGHT, NAVY = ['ground', 'surface', 'pale'], 'navy'
TEXT_ON_LIGHT = ['ink', 'muted', 'blue']


@pytest.mark.parametrize('fg', TEXT_ON_LIGHT)
@pytest.mark.parametrize('bg', LIGHT)
def test_site_text_colours_have_aa_contrast(fg, bg):
    t, _ = _site_tokens()
    assert _ratio(t[fg], t[bg]) >= 4.5, '%s on %s: %.2f' % (fg, bg, _ratio(t[fg], t[bg]))


@pytest.mark.parametrize('fg,bg', [('on-navy', 'navy'), ('on-navy-muted', 'navy'), ('on-navy', 'blue')])
def test_text_on_the_footer_and_the_main_button_has_aa_contrast(fg, bg):
    t, _ = _site_tokens()
    assert _ratio(t[fg], t[bg]) >= 4.5


@pytest.mark.parametrize('bg', ['ground', 'surface'])
def test_field_borders_can_be_seen(bg):
    t, _ = _site_tokens()
    assert _ratio(t['field'], t[bg]) >= 3


def test_every_text_colour_in_site_css_is_one_the_tests_cover():
    t, css = _site_tokens()
    used = set(re.findall(r'(?<![-\w])color:\s*var\(--([\w-]+)\)', css))
    assert used <= set(TEXT_ON_LIGHT) | {'on-navy', 'on-navy-muted'}, used           # orange is for shapes, never text
    assert not re.findall(r'(?<![-\w])color:\s*(?!var\(|inherit|currentColor|transparent)[^;}]+', css)    # no literal text colour
    # backgrounds a text colour can sit on: only tokens the tests above cover
    assert not re.findall(r'(?<![-\w])background:\s*#[0-9a-fA-F]{3,8}\b', css)
    assert set(re.findall(r'(?<![-\w])background:\s*var\(--([\w-]+)\)', css)) <= set(LIGHT) | {NAVY, 'blue'}
    assert all(_lum(t[k]) > 0.85 for k in LIGHT) and _lum(t[NAVY]) < 0.2


def test_the_scene_is_drawn_on_the_page_colour():
    t, _ = _site_tokens()
    world = (CENTRAL / 'site-src' / 'src' / 'world.js').read_text(encoding='utf-8')
    floor = [float(x) for x in re.search(r'const FLOOR = \[([^\]]+)\]', world).group(1).split(',')]
    assert '#%02x%02x%02x' % tuple(round(x * 255) for x in floor) == t['ground']
    assert '0x' + t['ground'][1:] in (CENTRAL / 'site-src' / 'src' / 'main.js').read_text(encoding='utf-8')


# --- the logo -------------------------------------------------------------------------------------------------

def test_the_icon_has_a_title_and_its_shapes_are_the_inline_marks():
    from central import ui
    svg = (CENTRAL / 'static' / 'brand' / 'icon.svg').read_text(encoding='utf-8')
    assert '<title>Central: Auto-Runner</title>' in svg
    inner = svg.split('</title>', 1)[1].rsplit('</svg>', 1)[0]
    assert re.sub(r'>\s+<', '><', inner.strip()) == ui.BRAND_MARK_SHAPES
    mark = ui.brand_mark(28)
    assert 'aria-hidden="true"' in str(mark) and ui.BRAND_MARK_SHAPES in str(mark)


def test_the_icon_is_served_with_the_site_files(client):
    resp = client.get('/icon.svg')
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('image/svg+xml')


# --- the name -------------------------------------------------------------------------------------------------

def test_the_old_name_is_only_in_the_history():
    import subprocess
    root = CENTRAL.parents[1]
    out = subprocess.run(['git', 'grep', '-il', 'cairn' + 'wright'], cwd=root, capture_output=True, text=True, encoding='utf-8')
    assert set(out.stdout.split()) <= {'CHANGELOG.md', 'docs/decisions/0016-cairn' + 'wright-workspaces-and-invite-requests.md',
                                       'docs/decisions/0021-central-auto-runner-brand.md'}
