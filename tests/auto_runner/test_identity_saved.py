"""auto-runner plugin: the runner's identity is kept once per computer (central task T-39, O1): `identity.json` beside the
credentials file is used when AUTO_RUNNER_USER or AUTO_RUNNER_ACCOUNT is unset; the environment still wins."""
import json
import os
import stat
import sys

import pytest

from tests.auto_runner.test_init_central import ac, ai

safe = ai.autosafe


def home(tmp_path):
    return {'AUTO_RUNNER_CREDENTIALS': str(tmp_path / 'cfg' / 'credentials')}


def test_no_environment_uses_the_saved_identity(tmp_path):
    env = home(tmp_path)
    assert safe.runner_identity(env) == ('', '') and safe.runner_name(env) == ''
    path = safe.save_identity('alok', 'bhawish', env)
    assert path == tmp_path / 'cfg' / 'identity.json'
    assert json.loads(path.read_text(encoding='utf-8')) == {'user': 'alok', 'account': 'bhawish'}
    assert safe.runner_identity(env) == ('alok', 'bhawish')
    assert safe.runner_name(env) == 'alok/bhawish-claude-auto-runner' and safe.runner_name_problems(env) == []


@pytest.mark.skipif(sys.platform.startswith('win'), reason='POSIX file modes')
def test_the_file_is_readable_only_by_its_person(tmp_path):
    path = safe.save_identity('alok', 'bhawish', home(tmp_path))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700


def test_the_environment_wins_one_part_at_a_time(tmp_path):
    env = home(tmp_path)
    safe.save_identity('alok', 'bhawish', env)
    assert safe.runner_identity({**env, 'AUTO_RUNNER_USER': 'sara', 'AUTO_RUNNER_ACCOUNT': 'team'}) == ('sara', 'team')
    assert safe.runner_identity({**env, 'AUTO_RUNNER_ACCOUNT': 'team'}) == ('alok', 'team')


@pytest.mark.parametrize('user,account', [('', 'bhawish'), ('Alok', 'bhawish'), ('alok', 'b h'), ('alok', '../x')])
def test_a_bad_name_is_refused_and_nothing_written(tmp_path, user, account):
    env = home(tmp_path)
    with pytest.raises(ValueError):
        safe.save_identity(user, account, env)
    assert not safe.identity_path(env).exists()


def test_an_unreadable_file_counts_as_none(tmp_path):
    env = home(tmp_path)
    safe.identity_path(env).parent.mkdir(parents=True)
    safe.identity_path(env).write_text('not json', encoding='utf-8')
    assert safe.runner_identity(env) == ('', '')
    safe.identity_path(env).write_text('["alok"]', encoding='utf-8')
    assert safe.runner_identity(env) == ('', '')


def test_the_identity_command_saves_and_shows(tmp_path):
    env, said = home(tmp_path), []
    assert ac.identity_main('', '', env, said.append) == 1 and 'No identity yet' in said[-1]
    assert ac.identity_main('alok', 'bhawish', env, said.append) == 0 and 'alok/bhawish-claude-auto-runner' in said[-1]
    assert ac.identity_main('', '', env, said.append) == 0 and 'identity.json' in said[-1]
    assert ac.identity_main('', '', {**env, 'AUTO_RUNNER_USER': 'alok', 'AUTO_RUNNER_ACCOUNT': 'bhawish'},
                            said.append) == 0 and 'the environment' in said[-1]
    assert ac.identity_main('Bad Name', 'x', env, said.append) == 1 and said[-1].startswith('Not saved')


def test_the_sign_in_sends_the_saved_identity(tmp_path):
    from tests.auto_runner.test_sign_in import connected_repo
    env = home(tmp_path)
    safe.save_identity('alok', 'bhawish', env)
    sent = []

    def send(method, url, headers, body, timeout):
        sent.append(json.loads(body.decode('utf-8')))
        return 200, json.dumps({'device_code': 'd', 'user_code': 'ABCD-EFGH', 'verification_uri': 'https://c/device',
                                    'interval': 5, 'expires_in': 600}).encode()
    ac.login_start(connected_repo(tmp_path), env=env, send=send)
    assert sent[0]['user'] == 'alok' and sent[0]['claude_account'] == 'bhawish'
