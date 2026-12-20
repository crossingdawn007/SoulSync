"""lucida.* settings can be saved through /api/settings.

The Lucida download source reads lucida.flaresolverr_url / home / service, and
the Settings panel posts them, but the legacy settings POST only persists the
sections named in its service list - an unnamed section is dropped with a 200.
Without this, GitOps and the panel both looked like they saved while the app
kept reading the defaults.
"""

from __future__ import annotations

import os
import tempfile

import pytest

# Redirect the DB before importing web_server so it never touches a real library.
_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-lucida-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'lucida.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')


@pytest.fixture
def client():
    return web_server.app.test_client()


def test_the_lucida_section_is_saved(client):
    from core.settings import config_manager
    before = config_manager.get('lucida')
    try:
        resp = client.post('/api/settings', json={
            'lucida': {
                'flaresolverr_url': 'http://solver:8191',
                'home': '/tmp/lucidadl',
                'service': 'amazon',
            },
        })
        assert resp.status_code == 200 and resp.get_json()['success']
        assert config_manager.get('lucida.flaresolverr_url') == 'http://solver:8191'
        assert config_manager.get('lucida.home') == '/tmp/lucidadl'
        assert config_manager.get('lucida.service') == 'amazon'
    finally:
        config_manager.set('lucida', before if isinstance(before, dict) else {})
