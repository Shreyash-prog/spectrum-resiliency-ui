"""Edits inside CONFIG_JSON lists and the white-space-tolerant find and replace (app/services/config_patch.py). Synthetic configs."""
import copy

from app.services import config_patch as cp

CFG = {
    "export": {"s3_destinations": [{"name": "ct-dev", "bucket": "b-dev", "path": "a/dev/"}, {"name": "ct-prod", "bucket": "b-prod", "path": "a/prod/"}, {"name": "ct-qa", "bucket": "b-qa"}],
               "select_list": ["ACCOUNT_KEY", "  site_id ", "STATUS_CD"]},
    "rules": [{"rule_id": 7, "dq_sql": "SELECT a,\n       b\n  FROM   t  WHERE  x = 1"}, {"rule_id": 8, "dq_sql": "SELECT 1 FROM dual"}],
    "jobs": [{"name": "j1", "s3_destinations": ["ct-prod", "ct-dev"]}, {"name": "j2", "s3_destinations": ["ct-prod"]}],
    "named": {"ct-prod": {"bucket": "x"}, "ct-qa": {"bucket": "y"}},
}


def test_one_entry_of_a_list_is_removed_and_the_rest_is_untouched():
    c = copy.deepcopy(CFG)
    assert cp.list_remove(c, "export.s3_destinations", "ct-prod") == 1                    # by any value of the entry
    assert [d["name"] for d in c["export"]["s3_destinations"]] == ["ct-dev", "ct-qa"]
    assert c["rules"] == CFG["rules"] and c["export"]["select_list"] == CFG["export"]["select_list"]
    assert cp.list_remove(c, "export.s3_destinations", {"name": "CT-QA ", "bucket": "b-qa"}) == 1     # by key and value, case and spaces ignored
    assert cp.list_remove(c, "export.s3_destinations", "ct-prod") == 0                    # nothing left to remove: 0, not an error


def test_plain_values_numbers_wildcards_and_named_entries():
    c = copy.deepcopy(CFG)
    assert cp.list_remove(c, "export.select_list", "SITE_ID") == 1 and c["export"]["select_list"] == ["ACCOUNT_KEY", "STATUS_CD"]
    assert cp.list_remove(c, "rules", {"rule_id": "7"}) == 1 and [r["rule_id"] for r in c["rules"]] == [8]
    assert cp.list_remove(c, "jobs.*.s3_destinations", "ct-prod") == 2                    # the same entry in every job
    assert [j["s3_destinations"] for j in c["jobs"]] == [["ct-dev"], []]
    assert cp.list_remove(c, "named", "ct-prod") == 1 and list(c["named"]) == ["ct-qa"]   # an object used as a list of named entries
    assert cp.list_remove(c, "no.such.path", "x") == 0


def test_add_once_and_update_in_place():
    c = copy.deepcopy(CFG)
    assert cp.list_add(c, "export.select_list", "status_cd") == 0                          # already there (case ignored)
    assert cp.list_add(c, "export.select_list", "NEW_COL") == 1 and c["export"]["select_list"][-1] == "NEW_COL"
    assert cp.list_add(c, "export.tags", "x") == 1 and c["export"]["tags"] == ["x"]       # the list is made when it is missing
    assert cp.list_update(c, "export.s3_destinations", "ct-prod", {"bucket": "b-prod-2"}) == 1
    prod = next(d for d in c["export"]["s3_destinations"] if d["name"] == "ct-prod")
    assert prod == {"name": "ct-prod", "bucket": "b-prod-2", "path": "a/prod/"}           # merged: the other keys of the entry stay


def test_find_and_replace_does_not_depend_on_spacing():
    c, n = cp.loose_replace(copy.deepcopy(CFG), "FROM t WHERE x = 1", "FROM t WHERE x = 2")
    assert n == 1 and c["rules"][0]["dq_sql"] == "SELECT a,\n       b\n  FROM t WHERE x = 2"
    c, n = cp.loose_replace(copy.deepcopy(CFG), "b-prod", "b-live")
    assert n == 1 and c["export"]["s3_destinations"][1]["bucket"] == "b-live"
    same, n = cp.loose_replace(copy.deepcopy(CFG), "not in here", "x")
    assert n == 0 and same == CFG
