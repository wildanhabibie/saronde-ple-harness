"""Mock-protocol tests: no model, no network, no Docker.

Stubs the `websockets` module, feeds serve.py a fake evaluator, and a fake
model that tries to finish immediately. The audit gate must refuse the first
finish, and the second finish must succeed.
"""
import asyncio
import json
import sys
import types

sys.modules.setdefault("websockets", types.ModuleType("websockets"))
sys.path.insert(0, __file__.rsplit("/tests/", 1)[0])
import serve  # noqa: E402


class FakeWS:
    def __init__(self):
        self.sent = []
        self.inbox = asyncio.Queue()

    async def send(self, text):
        obj = json.loads(text)
        self.sent.append(obj)
        if obj.get("type") in ("exec", "read_file", "write_file", "http"):
            await self.inbox.put(json.dumps({
                "type": "result", "id": obj["id"], "exit_code": 0,
                "output": "input.pdf\nREADME.md", "ok": True,
                "content_b64": "", "size": 0, "headers": {}, "body_b64": ""}))

    async def recv(self):
        return await self.inbox.get()


def fake_model_factory():
    calls = {"n": 0}

    def fake_model(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            tool = {"id": "c1", "type": "function", "function": {
                "name": "finish",
                "arguments": json.dumps({"summary": "too early"})}}
        else:
            tool = {"id": "c2", "type": "function", "function": {
                "name": "finish",
                "arguments": json.dumps({"summary": "audited; report.md delivered"})}}
        return {"choices": [{"message": {"role": "assistant", "content": None,
                                         "tool_calls": [tool]}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    return fake_model


async def main():
    serve.model_call = fake_model_factory()
    ws = FakeWS()
    task = {"type": "task", "protocol": 1, "instruction": "Write report.md",
            "workdir": "/app", "limits": {"agent_timeout_sec": 3600},
            "mcp_servers": []}
    session = serve.Session(ws, task)
    summary = await serve.solve(session)
    assert summary == "audited; report.md delivered", summary
    types_sent = [m["type"] for m in ws.sent]
    assert types_sent[0] == "exec", types_sent  # forced inventory first
    assert "usage" in types_sent, types_sent
    assert serve.cap("x" * 100, 10).count("truncated") == 1
    print("PASS audit gate, forced inventory, usage reporting, output cap")


if __name__ == "__main__":
    asyncio.run(main())
