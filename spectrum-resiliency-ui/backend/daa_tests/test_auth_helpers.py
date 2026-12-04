"""Password and email helpers; no database needed."""
import pytest

from daa import auth


@pytest.fixture(autouse=True)
def _cfg(cfg):
    cfg.settings.allowed_email_domains = ["cox.com"]
    cfg.settings.min_password_length = 12


def test_hash_roundtrip():
    h = auth.hash_password("correct horse battery staple")
    assert h.startswith("$argon2id$")
    assert auth.verify_password(h, "correct horse battery staple")
    assert not auth.verify_password(h, "wrong")
    assert not auth.verify_password("garbage", "wrong")


def test_hash_is_salted():
    assert auth.hash_password("same-password-twice") != auth.hash_password("same-password-twice")


def test_password_policy():
    with pytest.raises(auth.AuthError):
        auth.validate_new_password("short")
    auth.validate_new_password("long enough password")


def test_email_domain():
    assert auth.validate_email("  Name@COX.com ") == "name@cox.com"
    with pytest.raises(auth.AuthError):
        auth.validate_email("name@gmail.com")
    with pytest.raises(auth.AuthError):
        auth.validate_email("not-an-email")
