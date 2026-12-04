"""v7.4.1: the "How it works" graph (static/flow.js) is level with v7.2-v7.4 -- the critique layer and the evaluation
layer are nodes of the bottom row, the repair run and the grade are animated, the memory block / compiled skill /
run modes of the brief are shown, the skills event after the answer is read, and the panel header carries the modes."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "daa_home" / "static"


def test_flow_graph_covers_v72_to_v74():
    js = (STATIC / "flow.js").read_text(encoding="utf-8"); css = (STATIC / "styles.css").read_text(encoding="utf-8")
    sprite = (STATIC / "vendor" / "icons.svg").read_text(encoding="utf-8")
    nodes_block = js.split("const NODES = [", 1)[1].split("];", 1)[0]
    ids = dict(re.findall(r'\["([a-z]+)", (\d+), \d+, "([a-z0-9-]+)"', nodes_block) and [(m.group(1), (int(m.group(2)), m.group(3))) for m in re.finditer(r'\["([a-z]+)", (\d+), \d+, "([a-z0-9-]+)"', nodes_block)])
    # the bottom row, left to right: curation -> critique -> evaluation -> answer, with icons that exist
    assert [k for k in ("curation", "critique", "evaluation", "answer")] == sorted(["curation", "critique", "evaluation", "answer"], key=lambda k: ids[k][0])
    for k in ("critique", "evaluation"):
        assert f'id="i-{ids[k][1]}"' in sprite
    for e in ('"e_curation_critique"', '"e_critique_evaluation"', '"e_evaluation_answer"'):
        assert e in js
    assert '"e_curation_answer"' not in js
    # the in-run critique tool belongs to the critique node; curate stays with curation
    block = js.split("const TOOL_NODE = {}", 1)[1].split("const VERB =", 1)[0]
    assert 'map("critique", ["critique"])' in block and 'map("curation", ["curate"])' in block
    # events and statuses it reacts to
    for s in ('case "replace_answer"', 'case "critique"', 'case "skills"', "/^Modes --/", "/^Thinking: a critic/", "/repairing once/", "/^Not checked/", "/^Memory off/", "/^Skill /", "setModes(ev.modes)", "ev.skill && ev.skill.name", "mem.off"):
        assert s in js, s
    # the header chip and the muted legend state
    assert "flow-modes" in js and ".flow-modes" in css and '["idle", "off / not used"]' in js and ".flow-legend .idle i" in css
    # the end of a run settles the whole bottom row and reports the grade or "not checked"
    assert 'edge("e_evaluation_answer"' in js and "not checked" in js and "grade ${r.grade}" in js
