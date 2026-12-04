"""The config inventory: what stored configs agree on, a config assembled from it without a model, the measured accuracy and the confidence figure.
SYNTHETIC configs throughout (invented tables, example.com recipients); nothing here is real metadata."""
import copy

from app.services import config_inventory as inv

TABLES = ("ALPHA_ORDERS", "BETA_USAGE", "GAMMA_CALLS", "DELTA_VISITS", "OMEGA_BILLS")


def eh(table, load="A", mail="team-one@example.com", chunk=1000000):
    low = table.lower()
    cfg = {"load": {"type": load, "granularity": "daily" if load == "A" else "monthly", "timezone": "America/New_York"},
           "source": {"schema": "SYNTH", "table": f"{table}_INT", "system": "PEDW"},
           "target": {"schema": "SYNTH", "table": table, "partition_key": "SNAPSHOT_DT" if table != "GAMMA_CALLS" else "CALL_DT", "partition_mode": "AUTO"},
           "error": {"schema": "SYNTH", "table": f"ERR_{table}"}, "sp_load": {"mode": "BULK", "chunk_size": chunk, "parallel_level": 8},
           "retry": {"retry_no": 3, "retryable_oracle_errors": [54, 60]}, "logging": {"log_dir": f"/synthetic/logs/{low}"},
           "email": {"to": mail, "smtp_password": "never-counted"},
           "dq_sql": f"SELECT A.* FROM SYNTH.{table}_INT A WHERE A.ID_{table[:3]} IS NOT NULL"}
    if load == "M":
        cfg["load"].update(start="2026-01-01", end="2026-02-01", monthly_batch_size=1)
    tag = "inc" if load == "A" else "hist"
    return {"workflow_nm": f"wf_synth_{low}_{'inc' if load == 'A' else 'history'}_load", "mapping_nm": f"cmd_{low}_eh_{tag}", "job_nm": f"synth_{low}_eh_{tag}",
            "config_json": cfg, "last_upd_iso": "2026-01-01"}


def rows():
    out = [eh(t) for t in TABLES] + [eh(t, "M") for t in TABLES[:4]]
    out[1]["config_json"]["email"]["to"] = "team-two@example.com"           # a table of its own team
    out[6]["config_json"]["email"]["to"] = "team-two@example.com"
    return out


def test_a_history_config_is_assembled_from_the_convention_and_the_same_table():
    items = inv.items_of(rows(), "eh")
    b = inv.assemble(items, "eh:hist", "OMEGA_BILLS", {"load.type": "M"})
    c = b["config"]
    assert c["load"]["granularity"] == "monthly" and c["load"]["monthly_batch_size"] == 1                    # what history loads do, not what OMEGA's daily load does
    assert c["error"]["table"] == "ERR_OMEGA_BILLS" and c["logging"]["log_dir"] == "/synthetic/logs/omega_bills" and c["source"]["table"] == "OMEGA_BILLS_INT"
    assert c["dq_sql"].startswith("SELECT A.* FROM SYNTH.OMEGA_BILLS_INT") and b["source"]["dq_sql"] == ["same table", "cmd_omega_bills_eh_inc"]
    assert b["identity"] == {"workflow_nm": "wf_synth_omega_bills_history_load", "mapping_nm": "cmd_omega_bills_eh_hist", "job_nm": "synth_omega_bills_eh_hist"}
    assert "load.start" in b["open"] and "load.end" in b["open"] and "start" not in c["load"]              # a run's window is never copied
    assert "smtp_password" not in str(b) and b["sibling"] == "cmd_omega_bills_eh_inc" and b["n"] == 4


def test_a_value_only_the_table_knows_comes_from_its_other_config_and_is_open_without_one():
    items = inv.items_of(rows(), "eh")
    b = inv.assemble(items, "eh:hist", "BETA_USAGE", skip=next(i for i in items if i["name"] == "cmd_beta_usage_eh_hist"))
    assert b["config"]["email"]["to"] == "team-two@example.com"                                             # every other history config says team-one, but this table's daily config departs from the daily habit: it is the table's own
    new = inv.assemble(items, "eh:inc", "BRAND_NEW")
    assert "dq_sql" not in new["config"] and "dq_sql" in new["open"] and "target.partition_key" in new["open"]
    assert new["config"]["sp_load"]["chunk_size"] == 1000000 and new["source"]["sp_load.chunk_size"] == ["convention", 1.0]
    assert new["config"]["error"]["table"] == "ERR_BRAND_NEW"


def test_the_accuracy_is_measured_by_rebuilding_every_config_from_the_others():
    r = rows()
    r[2]["config_json"]["sp_load"]["chunk_size"] = 250000                                                  # one config off the convention
    m = inv.score(inv.items_of(r, "eh"))
    assert m["configs"] == 9 and m["wrong"] >= 1 and 90 < m["accuracy_pct"] < 100
    assert any(h["path"] == "sp_load.chunk_size" for h in m["hardest"]) and m["table_keys"] > 0 and "rebuilt from the other" in m["how"]
    assert set(m["by_kind"]) == {"eh:inc", "eh:hist"}
    s = inv.summary(inv.items_of(r, "eh"))
    assert s["configs"] == 9 and s["tables"] == 5 and {k["kind"] for k in s["kinds"]} == {"eh:inc", "eh:hist"}


def test_a_draft_is_filled_never_overwritten_and_rated():
    items = inv.items_of(rows(), "eh")
    built = inv.assemble(items, "eh:hist", "OMEGA_BILLS", {"load.type": "M", "target.table": "OMEGA_BILLS"})
    entry = {"config": {"load": {"type": "M", "start": "2026-01-01", "end": "2026-11-26"}, "sp_load": {"chunk_size": 2000000}, "target": {"table": "OMEGA_BILLS"},
                        "volume_check": {"enabled": "true"}}, "identity": {"is_active": "N"}}
    before = copy.deepcopy(entry["config"])
    added = inv.fill(entry, built)
    c = entry["config"]
    assert c["sp_load"]["chunk_size"] == 2000000 and c["sp_load"]["mode"] == "BULK" and c["error"]["table"] == "ERR_OMEGA_BILLS"   # kept, and completed
    assert "sp_load.mode" in added and "dq_sql" in added and all(c[k] == v or isinstance(v, dict) for k, v in before.items() if k in ("volume_check",))
    assert entry["identity"]["is_active"] == "N" and entry["identity"]["mapping_nm"] == "cmd_omega_bills_eh_hist"
    conf = inv.rate(c, built, unsure=["load.end"], added=added)
    assert 60 <= conf["pct"] < 100 and conf["level"] in ("medium", "high", "low") and conf["by_source"]["unsure"] == 1 and conf["by_source"]["differs"] == 1
    assert "volume_check.enabled" in conf["check"] and any("sp_load.chunk_size" in d for d in conf["differs"])
    assert conf["notes"][0].startswith(f"Confidence {conf['pct']}%") and conf["same_table"] == "cmd_omega_bills_eh_inc"
    full = inv.rate(built["config"], built)
    assert full["pct"] >= 95 and full["level"] == "high"
    assert inv.rate({}, built) == {} and inv.fill({"config": None}, built) == []


def test_the_prompt_carries_the_starting_draft_and_what_is_open():
    built = inv.assemble(inv.items_of(rows(), "eh"), "eh:inc", "BRAND_NEW")
    p = inv.prompt_block(built)
    assert p.startswith("STARTING DRAFT, assembled from the 5 existing configs") and '"ERR_BRAND_NEW"' in p and "STILL OPEN" in p and "dq_sql" in p
    assert inv.prompt_block({}) == "" and "never-counted" not in p
    assert inv.kind_for({"load_type": "M"}, "eh") == "eh:hist" and inv.kind_for({}, "s3", "history export, s3 to s3") == "s3:s3_to_s3:hist"
    assert inv.kind_of({"mode": "TABLE_TO_S3", "table_to_s3_config": {"load": {"type": "A"}, "source": {"table": "SYNTH.ALPHA_ORDERS"}}}, "s3") == "s3:table_to_s3:inc"
    assert inv.subject_of({"mode": "TABLE_TO_S3", "table_to_s3_config": {"source": {"table": "SYNTH.ALPHA_ORDERS"}}}, "s3") == "ALPHA_ORDERS"


CODE = '''
def read(cfg):
    vc = cfg.get("volume_check", {}) or {}
    mode = str(vc.get("mode", "PERCENT")).strip().upper()
    if mode not in ("PERCENT", "COUNT"):
        raise ValueError("bad mode")
    if str(vc.get("enabled", "false")).lower() not in ("true", "y"):
        return None
    return int((cfg.get("retry") or {}).get("retry_no", 3))
'''


def test_framework_code_is_parsed_for_defaults_and_choices_kept_and_never_run(tmp_path, monkeypatch):
    from app.services import config_scanner as cs, field_registry
    monkeypatch.setattr(field_registry, "state_dir", lambda: tmp_path)
    f = cs.extract_code_facts(CODE)
    assert f["choices"] == {"volume_check.mode": ["PERCENT", "COUNT"]} and f["defaults"]["retry.retry_no"] == 3 and f["defaults"]["volume_check.mode"] == "PERCENT"
    meta = cs.store_code("eh", CODE, "admin@example.com", "../../eh_framework.py")
    assert meta["file"] == "eh_framework.py" and meta["choices"] == 1 and len(meta["sha256"]) == 64 and cs.code_status()["eh"]["uploaded_by"] == "admin@example.com"
    assert cs.stored_code("eh") == CODE and cs._code_sources("eh") == CODE and cs.code_status()["s3"] is None
    assert [p.name for p in sorted((tmp_path / "framework_code").iterdir())] == ["eh.json", "eh.py.txt"]          # text, never an importable module
    cs._FACTS.clear()
    assert cs.code_facts("eh")["choices"] == f["choices"]
    bad = CODE + '\nPASSWORD = "Synthetic-Not-Real-9"\n'
    try:
        cs.store_code("eh", bad, "admin@example.com")
        raise AssertionError("stored a file with a credential")
    except ValueError as exc:
        assert "line(s) 11" in str(exc) and "Synthetic-Not-Real" not in str(exc)                                # the line number, never the text
    assert cs.stored_code("eh") == CODE
    try:
        cs.store_code("eh", "def broken(:", "admin@example.com")
        raise AssertionError("stored code that does not parse")
    except SyntaxError:
        pass
    assert inv.code_notes({"volume_check": {"mode": "RATIO"}}, f) == ['volume_check.mode is "RATIO", but the framework code accepts only PERCENT, COUNT. Change it before saving.']
    assert inv.code_notes({"volume_check": {"mode": "count"}}, f) == [] and "volume_check.mode accepts only: PERCENT, COUNT" in inv.code_block(f) and inv.code_block({}) == ""
