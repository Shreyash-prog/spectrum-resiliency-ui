

def test_ask_numbers_with_ranges_and_labels_never_leave_fragments():
    """Real server: 'Asks 14-17' became 'this-17', 'Asks 7 and ask 8: HTML report' became 'this and this: HTML report', and a '(this-6, 8, 13-15)' heading appeared."""
    from app.copilot import voice
    assert voice.scrub_text("## Key check (asks 1–6, 8, 13–15)") == "## Key check"
    assert voice.scrub_text("Asks 2, 13, 17, 20 and 25 are delivered below") == "these are delivered below"
    assert voice.scrub_text("the lookup contents (asks 14–17) and the staging (ask 40)") == "the lookup contents and the staging"
    assert voice.scrub_text("Open asks 7 and ask 8: HTML report (not built)") == "Open HTML report (not built)"
    assert voice.scrub_text("ask 6 is done") == "this is done"
    assert "this–" not in voice.scrub_text("Asks 14–17 are partly delivered")
    assert voice.scrub_text("Ask 3 rows were returned") == "Ask 3 rows were returned"          # a count, not a reference
    assert voice.scrub_text("`ask 6` stays in code") == "`ask 6` stays in code"
