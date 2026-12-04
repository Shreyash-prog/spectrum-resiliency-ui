"""Learned lookups: a field with ``learn_from`` gets a derive only for a strict 1:1 pairing."""
from app.services.config_scanner import learn_maps

F = [{"path": "e.recipient", "learn_from": "e.gpg_home"}]


def _cfg(home, rcpt):
    return {"e": {"gpg_home": home, "recipient": rcpt}}


def test_one_to_one_becomes_map():
    out = learn_maps(F, [_cfg("/k/prd", "AB12"), _cfg("/k/prd", "AB12"), _cfg("/k/dev", "CD34")])
    assert out["e.recipient"]["derive"] == "{e.gpg_home|map:/k/dev=CD34,/k/prd=AB12}"
    assert out["e.recipient"]["learned_pairs"] == 2


def test_ambiguous_is_not_learned():
    assert learn_maps(F, [_cfg("/k/prd", "AB12"), _cfg("/k/prd", "ZZ99")]) == {}


def test_unsafe_characters_skipped():
    assert learn_maps(F, [_cfg("/k/prd", "a,b")]) == {}
