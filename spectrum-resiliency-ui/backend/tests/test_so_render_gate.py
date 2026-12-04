from daa.render import gate
from daa import filegen


def _rep(*blocks):
    return {"sections": [{"id": 1, "blocks": [{"id": i + 1, **b} for i, b in enumerate(blocks)]}]}


def test_unrendered_mermaid_fails_the_build():
    rep = _rep({"type": "diagram", "code": "flowchart TD\n A-->B"})
    assert gate.check(rep, [], draw_diagram=lambda c: None)                       # cannot draw -> blocked
    assert gate.check(rep, [], draw_diagram=lambda c: b"png") == []                # drawn -> fine


def test_mermaid_or_fence_leaking_into_text_fails():
    assert any("Mermaid" in p for p in gate.check(_rep({"type": "markdown", "text": "```mermaid\ngraph TD\nA-->B\n```"}), []))
    assert any("never closed" in p for p in gate.check(_rep({"type": "markdown", "text": "x\n```sql\nselect 1"}), []))
    assert gate.check(_rep({"type": "markdown", "text": "x\n```sql\nselect 1\n```"}), []) == []              # a closed fence is rendered as code, not leaked
    assert gate.check(_rep({"type": "markdown", "text": "plain words"}), []) == []


def test_chart_without_data_and_missing_appendix_fail():
    assert any("no data" in p for p in gate.check(_rep({"type": "chart", "spec": {"title": "t"}}), []))
    assert gate.check(_rep({"type": "chart", "spec": {"title": "t", "series": [{"name": "a", "data": [1]}]}}), []) == []
    assert any("appendix" in p for p in gate.check(_rep({"type": "markdown", "text": "ok"}), [], queries_ran=True))
    assert gate.check(_rep({"type": "markdown", "text": "ok"}), [{"query_id": 1}], queries_ran=True) == []


def test_axis_labels_are_readable_and_palette_has_no_purple():
    assert filegen.compact(3_500_000, "$") == "$3.5M" and filegen.compact(12_000) == "12K" and filegen.compact(950) == "950" and filegen.compact(2_000_000_000) == "2B"
    for c in filegen.PALETTE:
        r, g, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
        assert not (b > r and b > g and r > g and abs(r - b) < 120 and b > 150 and r > 80 and g < 120), c      # violet/purple range
    assert filegen.CONTRACT["current"] == "#0076BC" and filegen.CONTRACT["defect"] == "#E8730C"
