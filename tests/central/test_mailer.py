"""Invite links by email (decision record 0019). A fake SMTP server; nothing reaches the network."""
import logging
import re
import smtplib

import pytest

from central import accounts, config, db as dbmod, workspaces

from .test_access import PW, post, signed_in
from .test_invite_requests import request_invite
from .test_mcp import ok
from .test_mcp import token as mcp_token
from .test_tasks import START

SETTINGS = {'CENTRAL_SMTP_HOST': 'smtp.example.com', 'CENTRAL_SMTP_USER': 'mailer@example.com',
            'CENTRAL_SMTP_PASSWORD': 'app-password-1', 'PUBLIC_URL': 'https://central.example.com'}


class FakeSMTP:
    log, fail = [], None

    def __init__(self, host, port, timeout=None, context=None):
        self.log.append(('connect', type(self).__name__, host, port, bool(timeout)))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.log.append(('starttls', context.check_hostname))

    def login(self, user, password):
        self.log.append(('login', user, password))

    def send_message(self, message, to_addrs=None):
        if FakeSMTP.fail:
            raise FakeSMTP.fail
        self.log.append(('send', to_addrs, message))


class FakeSSL(FakeSMTP):
    pass


@pytest.fixture(autouse=True)
def smtp(app, monkeypatch):
    app.config['CLOCK'] = lambda: START
    FakeSMTP.log.clear()
    FakeSMTP.fail = None
    monkeypatch.setattr(smtplib, 'SMTP', FakeSMTP)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', FakeSSL)
    return FakeSMTP.log


@pytest.fixture
def conn(app, db_url):
    c = dbmod.connect(db_url)
    yield c
    c.close()


@pytest.fixture
def root(conn):
    return accounts.create(conn, 'root@example.com', PW, role='admin')


def sent(log):
    return [e[1:] for e in log if e[0] == 'send']


def add_account(app, email='new@example.com'):
    c = signed_in(app, 'root@example.com')
    return c, post(c, '/admin/accounts', email=email, role='user')


def test_mail_is_off_until_everything_is_set():
    assert config.smtp({}) is None
    for name in SETTINGS:
        assert config.smtp({**SETTINGS, name: ' '}) is None, name
    got = config.smtp(SETTINGS)
    assert (got['port'], got['sender']) == (587, 'mailer@example.com')
    got = config.smtp({**SETTINGS, 'CENTRAL_SMTP_PORT': '465', 'CENTRAL_SMTP_FROM': 'Auto-Runner <hi@example.com>'})
    assert (got['port'], got['sender']) == (465, 'Auto-Runner <hi@example.com>')


def test_without_smtp_the_page_shows_the_link_and_nothing_is_sent(app, root, smtp):
    page = add_account(app)[1].get_data(as_text=True)
    assert '/invite/' in page and 'emailed' not in page and smtp == []


def test_an_invite_is_mailed_over_starttls_with_the_public_link(app, root, smtp):
    app.config.update(SETTINGS)
    page = add_account(app)[1].get_data(as_text=True)
    link = re.search(r'https://central\.example\.com/invite/[\w-]+', page).group(0)
    assert 'also emailed to new@example.com' in page
    assert [e[0] for e in smtp] == ['connect', 'starttls', 'login', 'send'] and smtp[0][1] == 'FakeSMTP' and smtp[1][1] is True
    (to, message), = sent(smtp)
    assert to == ['new@example.com'] == [message['To']] and message['From'] == 'mailer@example.com'
    assert link in message.get_content() and '72 hours' in message.get_content()


def test_the_product_name_works_as_the_sender_name(app, root, smtp):
    # the name has a colon, which starts an address group in a mail header unless the name is in quotes
    app.config.update(SETTINGS, CENTRAL_SMTP_FROM='"Central: Auto-Runner" <hi@example.com>')
    add_account(app)
    (_, message), = sent(smtp)
    (sender,) = message['From'].addresses
    assert (sender.display_name, sender.addr_spec) == ('Central: Auto-Runner', 'hi@example.com')
    assert message['Subject'] == 'Your invite to Central: Auto-Runner'
    assert 'invited to Central: Auto-Runner.' in message.get_content()


def test_port_465_uses_tls_from_the_start(app, root, smtp):
    app.config.update(SETTINGS, CENTRAL_SMTP_PORT='465')
    add_account(app)
    assert smtp[0][1] == 'FakeSSL' and [e[0] for e in smtp] == ['connect', 'login', 'send']


@pytest.mark.parametrize('error', [smtplib.SMTPAuthenticationError(535, b'no'), OSError('down'), TimeoutError()])
def test_a_failed_mail_keeps_the_account_and_the_link_and_logs_no_secret(app, root, conn, smtp, caplog, error):
    app.config.update(SETTINGS)
    FakeSMTP.fail = error
    with caplog.at_level(logging.DEBUG):
        response = add_account(app)[1]
    page = response.get_data(as_text=True)
    raw = re.search(r'/invite/([\w-]+)', page).group(1)
    assert response.status_code == 200 and 'could not be sent' in page
    assert accounts.find_by_email(conn, 'new@example.com') is not None
    assert type(error).__name__ in caplog.text
    for secret in (raw, 'app-password-1', 'new@example.com'):
        assert secret not in caplog.text


def test_a_reset_link_is_never_mailed(app, root, conn, smtp):
    app.config.update(SETTINGS)
    old = accounts.create(conn, 'old@example.com', PW)
    c = signed_in(app, 'root@example.com')
    page = post(c, '/admin/accounts/%s/password' % old['id']).get_data(as_text=True)
    assert '/invite/' in page and smtp == []


def test_approving_a_request_mails_a_new_person_and_not_one_with_an_account(app, root, conn, smtp):
    app.config.update(SETTINGS)
    accounts.create(conn, 'old@example.com', PW)
    request_invite(app)
    request_invite(app, email='old@example.com')
    assert smtp == []                                              # asking never sends anything
    c = signed_in(app, 'root@example.com')
    for r in conn.query('SELECT * FROM invite_request ORDER BY email'):
        post(c, '/admin/invite-requests/%s/approve' % r['id'], workspace='default', role='member')
    assert [to for to, _ in sent(smtp)] == [['ada@example.com']]


def test_a_workspace_member_and_a_new_link_are_mailed(app, root, conn, smtp):
    app.config.update(SETTINGS)
    workspaces.create(conn, 'Acme', 'acme', 'team', root['id'], '2026-11-02T09:00:00Z')
    c = signed_in(app, 'root@example.com')
    post(c, '/workspaces/acme/members', email='w@example.com', role='member')
    target = accounts.find_by_email(conn, 'w@example.com')
    post(c, '/workspaces/acme/members/%s/invite' % target['id'])
    assert [to for to, _ in sent(smtp)] == [['w@example.com']] * 2


def test_the_mcp_tools_mail_too_and_say_so(app, root, conn, smtp):
    app.config.update(SETTINGS)
    raw = mcp_token(conn, 'root')
    got = ok(app, raw, 'create_account', email='m@example.com')
    assert 'also emailed' in got['invite']['note'] and [to for to, _ in sent(smtp)] == [['m@example.com']]
    FakeSMTP.fail = OSError('down')
    assert 'could not be sent' in ok(app, raw, 'create_account', email='n@example.com')['invite']['note']
