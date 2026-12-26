"""The chat stream says when the model starts each round, so the activity panel can show what the agent is doing."""
from testing import events, final, tool_call


def test_each_model_round_is_announced_before_its_output(client, provider, mail, llm):
    llm.responses = [tool_call("mail_list", {"unread_only": True}), final("You have 1 mail.")]
    evs = events(client.post("/api/chat", json={"content": "any new mail?"}))
    kinds = [e["type"] for e in evs if e["type"] in ("step", "tool_call", "tool_result", "delta", "done")]
    assert kinds[:3] == ["step", "tool_call", "tool_result"] and kinds[3] == "step" and kinds[-1] == "done"
    steps = [e for e in evs if e["type"] == "step"]
    assert [s["round"] for s in steps] == [1, 2]
    assert steps[0]["phase"] == "thinking" and steps[0]["model"] == "llama" and steps[0]["provider"] == "local"
    assert steps[0]["tools"] >= 3  # mail tools are offered


def test_step_events_carry_no_conversation_content(client, provider, llm):
    llm.responses = [final("secret answer text")]
    evs = events(client.post("/api/chat", json={"content": "my private question"}))
    step = [e for e in evs if e["type"] == "step"][0]
    assert set(step) == {"type", "phase", "round", "provider", "model", "tools", "prompt_tokens", "context",
                         "cpu_only", "eta_seconds"}
    assert all(isinstance(step[k], (int, type(None))) for k in ("prompt_tokens", "context", "eta_seconds"))
    assert "private" not in str(step) and "secret" not in str(step)
