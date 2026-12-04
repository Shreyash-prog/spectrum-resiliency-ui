"""`bin/so cert` makes a usable self-signed certificate (names, key usage, permissions) and `bin/so start` turns https on from it."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is not installed")
def test_bin_so_cert_makes_a_self_signed_certificate_for_the_host(tmp_path):
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID
    env = {**os.environ, "SO_DATA_DIR": str(tmp_path), "SO_CERT_SANS": "DNS:extra.corp.cox.com"}
    r = subprocess.run(["bash", str(ROOT / "bin" / "so"), "cert", "dukebidc96.corp.cox.com"], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    crt, key = tmp_path / "tls" / "so.crt", tmp_path / "tls" / "so.key"
    assert crt.exists() and key.exists()
    assert oct(key.stat().st_mode & 0o777) == "0o600"                       # the private key is readable by its owner only
    assert oct((tmp_path / "tls").stat().st_mode & 0o777) == "0o700"
    c = x509.load_pem_x509_certificate(crt.read_bytes())
    assert c.issuer == c.subject                                             # self-signed
    names = [str(n.value) for n in c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value]
    assert "dukebidc96.corp.cox.com" in names and "localhost" in names and "127.0.0.1" in names and "extra.corp.cox.com" in names
    assert ExtendedKeyUsageOID.SERVER_AUTH in c.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert c.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    assert "BEGIN" in key.read_text()[:40] and "PRIVATE KEY" in key.read_text()[:40]
    # every extension appears once: on older openssl an -addext repeated basicConstraints and Chrome answered NET::ERR_CERT_INVALID with no way to continue
    txt = subprocess.run(["openssl", "x509", "-in", str(crt), "-noout", "-text"], capture_output=True, text=True, timeout=30).stdout
    assert txt.count("X509v3 Basic Constraints") == 1 and txt.count("X509v3 Subject Alternative Name") == 1 and txt.count("X509v3 Key Usage") == 1
    oids = [e.oid for e in c.extensions]
    assert len(oids) == len(set(oids))
    # a second run keeps the existing pair (nothing is replaced without FORCE=1)
    before = crt.read_bytes()
    subprocess.run(["bash", str(ROOT / "bin" / "so"), "cert", "other.example"], capture_output=True, text=True, env=env, timeout=60)
    assert crt.read_bytes() == before


def test_bin_so_start_turns_https_on_when_a_certificate_exists():
    s = (ROOT / "bin" / "so").read_text()
    assert 'tlsdir="${SO_DATA_DIR:-$HERE/data}/tls"' in s and "--ssl-certfile" in s
    assert "SO_COOKIE_SECURE=1" in s                                        # an https page always gets a Secure cookie
    assert 'SO_HTTPS:-1}" != 0' in s                                         # and it can be switched off


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is not installed")
def test_cert_goes_where_backend_env_points_the_data_dir():
    """Real server: backend/.env may set SO_DATA_DIR; `bin/so cert` and `bin/so start` must look in the same place (the first version wrote data/tls and then started plain http)."""
    import tempfile
    env_file = ROOT / "backend" / ".env"
    if env_file.exists():
        pytest.skip("a real backend/.env is present")
    with tempfile.TemporaryDirectory() as d:
        env_file.write_text(f"SO_DATA_DIR={d}\nSO_HTTPS=1  # a comment\n")
        try:
            clean = {k: v for k, v in os.environ.items() if k != "SO_DATA_DIR"}
            r = subprocess.run(["bash", str(ROOT / "bin" / "so"), "cert", "x.corp.cox.com"], capture_output=True, text=True, env=clean, timeout=60)
            assert r.returncode == 0, r.stdout + r.stderr
            assert (Path(d) / "tls" / "so.crt").exists()
            s = subprocess.run(["bash", str(ROOT / "bin" / "so"), "status"], capture_output=True, text=True, env={**clean, "SO_PORT": "8197"}, timeout=30)
            assert "tried https" in (s.stdout + s.stderr)                       # status looks for https because the certificate exists in the configured data dir
        finally:
            env_file.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is not installed")
def test_csr_then_install_cert_round_trip_and_mismatch_is_refused(tmp_path):
    """The company PKI route: `bin/so csr` makes a request (the key stays), `bin/so install-cert` accepts only a certificate that matches that key."""
    env = {**os.environ, "SO_DATA_DIR": str(tmp_path)}
    so = ["bash", str(ROOT / "bin" / "so")]
    run = lambda *a: subprocess.run([*so, *a], capture_output=True, text=True, env=env, timeout=60)  # noqa: E731
    assert run("csr", "svc.corp.cox.com").returncode == 0
    tls = tmp_path / "tls"
    assert (tls / "so.csr").exists() and oct((tls / "so-pending.key").stat().st_mode & 0o777) == "0o600"
    sh = lambda c: subprocess.run(c, shell=True, cwd=tls, capture_output=True, text=True, timeout=60)  # noqa: E731
    sh("openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -subj '/CN=Test CA' -days 5")
    sh("openssl x509 -req -in so.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out signed.pem -days 5 -copy_extensions copy")
    bad = run("install-cert", str(tls / "ca.crt"))                            # a certificate for a different key
    assert bad.returncode != 0 and "does not match" in (bad.stdout + bad.stderr)
    assert not (tls / "so.crt").exists()
    ok = run("install-cert", str(tls / "signed.pem"))
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert (tls / "so.crt").read_bytes() == (tls / "signed.pem").read_bytes() and (tls / "so.key").exists()
    # the san list has no duplicates when the name given equals this machine's name
    sans = subprocess.run(["bash", "-c", f'cd {ROOT}; source <(sed -n "/^sans() {{/,/^}}/p" bin/so); sans "$(hostname)"'], capture_output=True, text=True, timeout=30).stdout.split(",")
    assert len(sans) == len(set(sans))
