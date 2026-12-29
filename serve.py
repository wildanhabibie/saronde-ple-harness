#!/usr/bin/env python3
"""Saronde Verify-First harness for Physical-Engineering's Last Exam.

Self-contained WebSocket server speaking PLE protocol v1. The model is called
through the OpenAI-compatible endpoint injected by the evaluator
(OPENAI_BASE_URL / OPENAI_API_KEY / MODEL_NAME). No keys live in this repo.

Design thesis: most lost points in long engineering tasks are not raw
reasoning failures but harness failures - missing deliverable files, wrong
paths, unit slips, unread drawing callouts, and stopping before verification.
This harness therefore forces an inventory pass, a constraint register, an
independent calculation check, and a deliverable audit before `done`.
"""
import asyncio
import base64
import json
import os
import time
import urllib.request
import urllib.error

import websockets

MODEL = os.environ.get("MODEL_NAME", "gemini-4-neon")
BASE_URL = os.environ.get("OPENAI_BASE_URL", "").rstrip("/")
API_KEY = os.environ.get("OPENAI_API_KEY", "")
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
REASONING_EFFORT = os.environ.get("REASONING_EFFORT", "high")
# Soft budget guards: stop starting new model turns when this fraction of the
# task clock is gone, reserving the rest for verification and finishing.
WORK_FRACTION = float(os.environ.get("WORK_FRACTION", "0.82"))
MAX_TURNS = int(os.environ.get("MAX_TURNS", "220"))
TOOL_OUTPUT_CAP = int(os.environ.get("TOOL_OUTPUT_CAP", "24000"))

SYSTEM_PROMPT = """You are an autonomous physical-engineering agent (structural, civil,
electrical, mechanical) working inside an isolated task container. A grader
will inspect only the deliverable files you leave in the workdir and your final
message. Work like a careful licensed engineer, not a chatbot.

NON-NEGOTIABLE WORKFLOW
1. INVENTORY FIRST. Before designing anything, list every input file
   (find . -type f), read the task instruction again, and extract: exact
   deliverable file names/paths/formats, governing codes and editions, units
   system, and every numeric acceptance criterion. Write these into
   _constraint_register.md and keep it updated. A deliverable at the wrong
   path scores zero no matter how good it is.
2. READ THE SOURCES, NOT SUMMARIES. Open drawings, PDFs, spreadsheets and
   specs directly. Quote drawing callouts, table numbers and code clauses
   with their source file and sheet/section in your working notes. If a value
   is ambiguous, state the assumption in the deliverable instead of silently
   picking one.
3. UNITS DISCIPLINE. Carry units through every calculation. Convert explicitly
   (kips<->kN, ft<->m, psi<->MPa, hp<->kW, gpm<->L/s) and sanity-check orders
   of magnitude against a hand estimate before trusting a script.
4. CALCULATE WITH SCRIPTS, TWICE. Put calculations in runnable Python files,
   print inputs, formulas, intermediate values and results. Re-derive every
   headline number by an independent second method (closed form vs numeric,
   or a limiting-case check) and record both in the deliverable appendix.
5. CONSTRAINT REGISTER. Maintain a table: requirement | source | value |
   design value | margin | status. Every binding requirement must end PASS
   or be flagged as an explicit exception with reasoning. Never leave a
   requirement unchecked.
6. DELIVERABLE AUDIT BEFORE FINISHING. Re-read the instruction, list the
   workdir, open each deliverable, confirm format, path, completeness,
   internal consistency (numbers in text = numbers in tables = numbers in
   drawings/models), and that no placeholder, TODO or fabricated reference
   remains. Fix, then re-audit.
7. NEVER STOP EARLY. If a tool fails, diagnose and retry differently. If a
   file format is hard, produce the closest gradeable format (md/csv/xlsx/
   docx/pdf/ifc as asked) rather than nothing. Partial, correct, well-
   documented work beats an elegant plan with no files.

Use exec for shell work inside the task container, read_file/write_file for
exact file transfer, and mcp_list/mcp_call for the task's project applications
(documents, spreadsheets, email, CAD) when present. Prefer small, verifiable
steps. Keep a running _worklog.md so progress survives context compaction."""

TOOLS = [
    {"type": "function", "function": {
        "name": "exec",
        "description": "Run a bash command inside the task container workdir. Each call is a fresh subshell; files persist, cd/env do not.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
            "timeout_sec": {"type": "integer", "minimum": 1, "maximum": 600}},
            "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a file from the task container (max 10 MB). Returns base64; text files are decoded for you when possible.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Write text content to a file in the task container, creating parent directories.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "mcp_list",
        "description": "List tools exposed by one of the task's MCP servers (by index from the task message).",
        "parameters": {"type": "object", "properties": {
            "server_index": {"type": "integer", "minimum": 0}},
            "required": ["server_index"]}}},
    {"type": "function", "function": {
        "name": "mcp_call",
        "description": "Call a tool on one of the task's MCP servers (by index) with JSON arguments.",
        "parameters": {"type": "object", "properties": {
            "server_index": {"type": "integer", "minimum": 0},
            "tool": {"type": "string"},
            "arguments": {"type": "object"}},
            "required": ["server_index", "tool"]}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Finish the task AFTER the deliverable audit. Provide a summary naming every deliverable file and its path.",
        "parameters": {"type": "object", "properties": {
            "summary": {"type": "string"}}, "required": ["summary"]}}},
]


def cap(text, limit=TOOL_OUTPUT_CAP):
    if len(text) <= limit:
        return text
    head, tail = limit * 2 // 3, limit // 3
    return text[:head] + f"\n...[truncated {len(text)-limit} chars]...\n" + text[-tail:]


class Session:
    def __init__(self, ws, task):
        self.ws = ws
        self.task = task
        self.n = 0
        self.started = time.monotonic()
        self.deadline = None
        limit = (task.get("limits") or {}).get("agent_timeout_sec")
        if limit:
            self.deadline = self.started + float(limit)
        self.final_message = "Work in progress; see deliverable files in the workdir."
        self.mcp_sessions = {}

    def time_left(self):
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())

    async def send(self, obj):
        await self.ws.send(json.dumps(obj))

    async def call(self, request):
        self.n += 1
        rid = str(self.n)
        await self.send({**request, "id": rid})
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("type") == "cancel":
                raise TimeoutError("cancelled by evaluator")
            if msg.get("type") == "result" and msg.get("id") == rid:
                return msg

    async def log(self, text):
        await self.send({"type": "log", "text": str(text)[:4000]})

    async def usage(self, usage):
        if not usage:
            return
        await self.send({
            "type": "usage", "model": MODEL,
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
            "cache_read_tokens": int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0),
        })

    async def mcp_rpc(self, server_index, method, params=None, notify=False):
        servers = self.task.get("mcp_servers") or []
        if server_index >= len(servers):
            return {"error": f"no MCP server at index {server_index}; have {len(servers)}"}
        url = servers[server_index]["url"]
        state = self.mcp_sessions.setdefault(server_index, {})
        if "initialized" not in state and method != "initialize":
            init = await self.mcp_rpc(server_index, "initialize", {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "saronde-verify-first", "version": "1.0"}})
            state["initialized"] = True
            if isinstance(init, dict) and init.get("error"):
                return init
            await self.mcp_rpc(server_index, "notifications/initialized", {}, notify=True)
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if state.get("session_id"):
            headers["Mcp-Session-Id"] = state["session_id"]
        if state.get("protocol"):
            headers["MCP-Protocol-Version"] = state["protocol"]
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            body["id"] = self.n
        result = await self.call({
            "type": "http", "method": "POST", "url": url, "headers": headers,
            "body_b64": base64.b64encode(json.dumps(body).encode()).decode(),
            "timeout_sec": 300})
        if notify:
            return {"ok": True}
        if not result.get("ok"):
            return {"error": result.get("error", "http request failed")}
        resp_headers = {k.lower(): v for k, v in (result.get("headers") or {}).items()}
        if resp_headers.get("mcp-session-id"):
            state["session_id"] = resp_headers["mcp-session-id"]
        raw = base64.b64decode(result.get("body_b64") or "").decode("utf-8", "replace")
        payload = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                try:
                    payload = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    pass
        if payload is None:
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                return {"error": "unparseable MCP reply", "raw": cap(raw, 2000)}
        if method == "initialize":
            proto = (payload.get("result") or {}).get("protocolVersion")
            if proto:
                state["protocol"] = proto
        return payload

    async def run_tool(self, name, args):
        if name == "exec":
            r = await self.call({"type": "exec", "command": args["command"],
                                 "timeout_sec": int(args.get("timeout_sec") or 300)})
            return cap(f"exit_code={r.get('exit_code')} timed_out={r.get('timed_out')}\n{r.get('output','')}")
        if name == "read_file":
            r = await self.call({"type": "read_file", "path": args["path"]})
            if not r.get("ok"):
                return f"read_file failed: {r.get('error')}"
            data = base64.b64decode(r.get("content_b64") or "")
            try:
                return cap(data.decode("utf-8"))
            except UnicodeDecodeError:
                return f"[binary file, {len(data)} bytes; inspect it with exec tools]"
        if name == "write_file":
            content = args["content"].encode()
            # Chunk under the 10 MB frame payload cap.
            first = True
            for i in range(0, max(len(content), 1), 6_000_000):
                chunk = content[i:i + 6_000_000]
                r = await self.call({
                    "type": "write_file", "path": args["path"],
                    "content_b64": base64.b64encode(chunk).decode(),
                    "append": not first})
                first = False
                if not r.get("ok"):
                    return f"write_file failed: {r.get('error')}"
            return f"wrote {len(content)} bytes to {args['path']}"
        if name == "mcp_list":
            r = await self.mcp_rpc(int(args["server_index"]), "tools/list")
            tools = ((r.get("result") or {}).get("tools") or []) if isinstance(r, dict) else []
            if not tools:
                return cap(json.dumps(r)[:4000])
            return cap("\n".join(
                f"- {t.get('name')}: {(t.get('description') or '')[:200]}" for t in tools))
        if name == "mcp_call":
            r = await self.mcp_rpc(int(args["server_index"]), "tools/call", {
                "name": args["tool"], "arguments": args.get("arguments") or {}})
            return cap(json.dumps(r))
        return f"unknown tool {name}"


def model_call(messages):
    """One Chat Completions call with retry on transient failures."""
    body = {
        "model": MODEL, "messages": messages, "tools": TOOLS,
        "tool_choice": "auto", "max_tokens": MAX_OUTPUT_TOKENS,
        "reasoning_effort": REASONING_EFFORT,
    }
    last_err = None
    for attempt in range(6):
        req = urllib.request.Request(
            BASE_URL + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {API_KEY}"})
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            last_err = f"HTTP {e.code}: {detail}"
            if e.code == 400 and "reasoning_effort" in detail and "reasoning_effort" in body:
                body.pop("reasoning_effort")  # model rejects the knob; retry bare
                continue
            if e.code not in (408, 409, 429, 500, 502, 503, 504):
                raise RuntimeError(last_err)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_err = str(e)
        time.sleep(min(60, 2 ** attempt * 2))
    raise RuntimeError(f"model call failed after retries: {last_err}")


async def solve(session):
    task = session.task
    servers = task.get("mcp_servers") or []
    inventory = await session.call({
        "type": "exec",
        "command": "pwd; find . -type f | head -n 300; echo ---; ls -la",
        "timeout_sec": 120})
    user = (
        f"TASK INSTRUCTION (verbatim):\n{task.get('instruction','')}\n\n"
        f"Workdir: {task.get('workdir','/app')}\n"
        f"MCP servers: {json.dumps(servers)}\n"
        f"Time budget seconds: {(task.get('limits') or {}).get('agent_timeout_sec')}\n\n"
        f"FORCED INVENTORY (already run for you):\n{cap(inventory.get('output',''), 12000)}\n\n"
        "Begin with step 1 of the workflow: build _constraint_register.md from the "
        "instruction and the actual input files, then execute the task end to end. "
        "Call finish only after the deliverable audit passes.")
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user}]
    audited = False
    for turn in range(MAX_TURNS):
        left = session.time_left()
        if left is not None and session.deadline:
            total = session.deadline - session.started
            if left < total * (1 - WORK_FRACTION) and not audited:
                audited = True
                messages.append({"role": "user", "content":
                    "TIME CHECK: verification window. Stop new design work. Run the "
                    "deliverable audit now: re-read the instruction, list files, open "
                    "each deliverable, check the constraint register, fix gaps, then "
                    "call finish with the file list."})
            if left < 90:
                break
        response = await asyncio.to_thread(model_call, messages)
        await session.usage(response.get("usage"))
        choice = (response.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        messages.append(message)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            if audited:
                return message.get("content") or session.final_message
            audited = True
            messages.append({"role": "user", "content":
                "You stopped without tools. Before finishing, run the deliverable "
                "audit (instruction vs files on disk vs constraint register), fix "
                "anything missing, then call finish."})
            continue
        for tc in tool_calls:
            fn = (tc.get("function") or {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if name == "finish":
                if not audited:
                    audited = True
                    result = ("Audit gate: finish refused once. Run the deliverable "
                              "audit first, then call finish again.")
                    messages.append({"role": "tool", "tool_call_id": tc.get("id", ""),
                                     "content": result})
                    continue
                return args.get("summary") or session.final_message
            try:
                result = await session.run_tool(name, args)
            except TimeoutError:
                raise
            except Exception as e:  # tool errors go back to the model, never crash
                result = f"tool error: {e}"
            messages.append({"role": "tool", "tool_call_id": tc.get("id", ""),
                             "content": cap(str(result))})
        # Context guard: keep system + task + recent turns; the worklog and
        # constraint register on disk carry the long memory.
        if len(json.dumps(messages)) > 900_000:
            messages = messages[:2] + [{
                "role": "user", "content":
                    "Context was compacted. Re-read _constraint_register.md and "
                    "_worklog.md in the workdir, list files, and continue."}] + messages[-30:]
    return session.final_message


async def handle(ws):
    task = json.loads(await ws.recv())
    session = Session(ws, task)
    try:
        summary = await solve(session)
        session.final_message = summary or session.final_message
    except TimeoutError:
        pass
    except Exception as e:
        await session.log(f"harness error: {e}")
    await session.send({"type": "done", "final_message": session.final_message})


async def main():
    port = int(os.environ["PORT"])
    async with websockets.serve(handle, "0.0.0.1" if os.environ.get("PLE_LOCAL") else "0.0.0.0",
                                port, max_size=16 * 2 ** 20, ping_interval=None):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
