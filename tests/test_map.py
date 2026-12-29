import json
import pytest
from relay import maps
from test_core import desk, signin


def test_map_protected_same_origin_and_narrow_csp(desk):
    client, password = desk
    assert client.get('/api/map').status_code == 401
    signin(client, password)
    assert client.get('/api/map').json() == maps.OSM
    csp = client.get('/').headers['content-security-policy']
    assert "img-src 'self' data: https://tile.openstreetmap.org;" in csp
    assert "connect-src 'self';" in csp and "script-src 'self';" in csp
    assert 'https:' not in client.get('/api/jobs').headers['content-security-policy']


def test_provider_switch(monkeypatch, tmp_path):
    monkeypatch.setenv('RELAY_MAP_PROVIDER', 'off')
    assert maps.configuration() == ({}, '')
    monkeypatch.setenv('RELAY_MAP_PROVIDER', 'custom')
    file = tmp_path / 'provider.json'
    monkeypatch.setattr(maps, 'CUSTOM', file)
    config = dict(template='https://raster.example/base/{z}/{x}/{y}.png',
                  credit='Provider credit', copyright='https://raster.example/terms')
    file.write_text(json.dumps(config))
    assert maps.configuration() == (config, 'https://raster.example')
    for change in (
        dict(template='http://raster.example/{z}/{x}/{y}.png'),
        dict(template=config['template']+'?id=1'),
        dict(template=config['template'].replace('{x}', '42')),
        dict(template=maps.OSM['template']),
        dict(credit=''), dict(copyright='javascript:alert(1)'),
        dict(template='https://*.example/{z}/{x}/{y}.png'),
        dict(template='https://user@raster.example/{z}/{x}/{y}.png'),
    ):
        file.write_text(json.dumps(config | change))
        with pytest.raises(ValueError):
            maps.configuration()
