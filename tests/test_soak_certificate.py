import os
import stat
import subprocess

import pytest

from tests.soak_certificate import DAY_MIN_REMAINING,generate_certificate


@pytest.mark.parametrize('day',[False,True])
def test_real_synthetic_certificate_validity(tmp_path,day):
    generate_certificate(tmp_path,day_soak=day)
    path=str(tmp_path/'cert.pem')
    def valid_for(seconds):
        return subprocess.run(['openssl','x509','-in',path,'-noout','-checkend',str(seconds)],
            capture_output=True).returncode==0
    assert valid_for(3600)
    assert valid_for(DAY_MIN_REMAINING)==day
    assert not valid_for(3*86400)
    san=subprocess.run(['openssl','x509','-in',path,'-noout','-text'],check=True,capture_output=True,text=True).stdout
    assert 'DNS:api.oneme.ru' in san and 'DNS:api.telegram.org' in san
    assert (tmp_path/'key.pem').is_file()


def test_day_mode_must_be_explicit(tmp_path):
    with pytest.raises(ValueError):generate_certificate(tmp_path,day_soak=1)
    assert not list(tmp_path.iterdir())

def test_restrictive_service_umask_allows_unprivileged_fixture_only(tmp_path):
    parent=tmp_path/'private';parent.mkdir(mode=0o700)
    cert=parent/'cert'
    previous=os.umask(0o077)
    try:
        cert.mkdir()
        generate_certificate(cert,day_soak=True)
    finally:os.umask(previous)
    assert stat.S_IMODE(parent.stat().st_mode)==0o700
    assert stat.S_IMODE(cert.stat().st_mode)==0o755
    for name in ('key.pem','cert.pem'):
        assert stat.S_IMODE((cert/name).stat().st_mode)==0o644
