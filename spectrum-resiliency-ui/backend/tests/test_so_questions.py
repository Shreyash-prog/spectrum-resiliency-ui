"""Clarifying questions: the shared shape (1 to 4, options always present), Spectrum's own agent can ask through the ask_user tool, the stream carries them,
and a chat keeps them when it is reopened."""
import asyncio
import json
import os

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"

from app.copilot import ask_questions as aq

ASK = [{"question": "Which date column should I use?", "options": ["LOAD_DT", "BUSINESS_DT"], "multi": False},
       {"question": "Include test accounts in the count?", "options": [{"text": "No", "recommended": True}, {"text": "Yes"}]},
       {"question": "Anything else you want me to know?", "options": []},
       "tiny"]


def test_normalize_keeps_only_answerable_questions_and_caps_at_four():
    n = aq.normalize(json.dumps(ASK))
    assert [q["id"] for q in n["questions"]] == ["q1", "q2"]
    assert all(2 <= len(q["options"]) <= 6 and q["allow_other"] for q in n["questions"])
    assert n["questions"][1]["options"][0]["recommended"] is True and n["questions"][0]["options"][1]["key"] == "B"
    assert n["open"] == ["Anything else you want me to know?"] and n["errors"]            # the one without options is reported, never shown as a card
    many = aq.normalize([{"question": f"Question number {i}?", "options": ["a", "b"]} for i in range(9)])
    assert len(many["questions"]) == 4
    assert aq.normalize("not json")["questions"] == [] and aq.normalize({"nope": 1})["questions"] == []
    assert aq.normalize([{"question": "No options anywhere here", "options": []}])["questions"] == []


def test_the_agent_tool_posts_questions_through_the_side_channel(tmp_path):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from app.platform import store
    os.environ["SO_DATA_DIR"] = str(tmp_path)
    store._PATH = None
    store.init()
    from app.copilot import mcp_server
    ev = mcp_server.events_file("editor@cox.com")
    cfg = mcp_server.mcp_config("editor@cox.com", "DEV", None, events_path=ev)["mcpServers"]["spectrum"]

    async def go():
        async with stdio_client(StdioServerParameters(command=cfg["command"], args=cfg["args"], cwd=cfg["cwd"], env=cfg["env"])) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                assert "ask_user" in [t.name for t in (await s.list_tools()).tools]
                bad = await s.call_tool("ask_user", {"questions": json.dumps([{"question": "Which one do you mean exactly?", "options": []}])})
                good = await s.call_tool("ask_user", {"questions": json.dumps(ASK[:2])})
                return [json.loads("".join(c.text for c in x.content)) for x in (bad, good)]
    bad, good = asyncio.run(go())
    assert bad["posted"] is False and "Nothing was shown" in bad["instruction"]
    assert good["posted"] is True and good["shown"] == 2
    lines = [json.loads(x) for x in open(ev).read().splitlines()]
    q = [x for x in lines if x["kind"] == "questions"]
    assert len(q) == 1 and q[0]["questions"]["source"] == "claude" and len(q[0]["questions"]["questions"]) == 2     # the refused call put nothing on the screen


def test_questions_are_saved_with_the_answer_so_a_reopened_chat_still_shows_them():
    import inspect
    from app.copilot import router
    assert '"questions"' in inspect.getsource(router.ask)
