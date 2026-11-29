"""Synthetic TLS fixture lifetime; never change real TLS trust."""
from pathlib import Path
import subprocess

DAY_MIN_REMAINING=90000  # 24h measured load plus one hour setup/drain margin


def generate_certificate(directory,*,day_soak=False):
    if type(day_soak) is not bool:raise ValueError('Explicit day mode required')
    cert=Path(directory)
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes',
        '-days','2' if day_soak else '1','-subj','/CN=synthetic','-addext',
        'subjectAltName=DNS:api.oneme.ru,DNS:api.telegram.org',
        '-keyout',str(cert/'key.pem'),'-out',str(cert/'cert.pem')],
        check=True,capture_output=True)
    if day_soak:
        subprocess.run(['openssl','x509','-in',str(cert/'cert.pem'),'-noout',
            '-checkend',str(DAY_MIN_REMAINING)],check=True,capture_output=True)
    # Only this disposable synthetic directory is mounted in the
    # capability-free fixture. Its private parent remains 0700.
    for name in ('cert.pem','key.pem'):(cert/name).chmod(0o644)
    cert.chmod(0o755)
