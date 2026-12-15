import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from fastmcp import Client

rules = ("You work with a microscope workflow library through tools. A workflow is a graph that runs without you. "
         "Use the tools for every fact; never guess a name. When a tool reports problems, fix them and try again. "
         "Finish with a short plain report of what you made and what the run returned, including any failure.")


broken = ("Your last tool call was not valid JSON, so it never reached the tool. Write it again with less in one call: "
          "create the workflow with its first few nodes and edges, then add the rest with draft_workflow action patch.")


def tool_schema(tool):
    return {"type": "function", "function": {"name": tool.name, "description": tool.description or "", "parameters": tool.input_schema}}


def reply_text(result):
    return "\n".join(part.text for part in result.content if getattr(part, "text", None)) or "(empty)"


async def ask(http, options, messages, tools):
    body = {"model": options.model, "messages": messages, "tools": tools, "stream": False, "think": False, "keep_alive": "30m",
            "options": {"num_ctx": options.context, "temperature": 0, "seed": options.seed}}
    for attempt in range(3):
        reply = await http.post(f"{options.ollama}/api/chat", json=body)
        if reply.status_code == 200:
            return reply.json()
        print(f"  the model server refused: {reply.text[:600]}", flush=True)
        body["options"].update(seed=options.seed + attempt + 1, temperature=0.3)
    return {"refused": reply.text[:600]}


async def again(options, calls):
    saved = [call["arguments"].get("name") for call in calls if call["tool"] == "run_workflow"]
    if not saved:
        return {"ok": False, "error": "the model ran no workflow"}
    inputs = next(call["arguments"].get("inputs") for call in reversed(calls) if call["tool"] == "run_workflow")
    async with Client(options.server) as client:
        shown = json.loads(reply_text(await client.call_tool("find_nodes", {"query": saved[-1], "kind": "workflow"}, raise_on_error=False)))
        card = next((one for one in shown.get("workflows", []) if one["name"] == saved[-1]), {})
        made = any(call["tool"] == "draft_workflow" and saved[-1] in json.dumps(call["arguments"]) for call in calls)
        runs = []
        for _ in range(options.repeat):
            got = json.loads(reply_text(await client.call_tool("run_workflow", {"name": saved[-1], **({"inputs": inputs} if inputs else {})}, raise_on_error=False)))
            while got.get("state") == "running":
                got = json.loads(reply_text(await client.call_tool("workflow_status", {"run_id": got["run_id"], "wait_s": 60}, raise_on_error=False)))
            runs.append(got)
        return {"name": saved[-1], "written_by_the_model": made, "deterministic": card.get("deterministic"), "ok": all(run.get("state") == "done" for run in runs), "runs": runs}


async def work(options, task):
    messages = [{"role": "system", "content": rules}, {"role": "user", "content": task}]
    log, started = [], time.time()
    async with Client(options.server) as client, httpx.AsyncClient(timeout=900) as http:
        tools = [tool_schema(tool) for tool in await client.list_tools()]
        for turn in range(options.turns):
            got = await ask(http, options, messages, tools)
            if "refused" in got:
                log.append({"turn": turn + 1, "tool": "", "arguments": {}, "reply": f"the model server refused three times: {got['refused']}"})
                if sum(entry["tool"] == "" for entry in log) > 2:
                    break
                messages.append({"role": "user", "content": broken})
                continue
            message = got["message"]
            messages.append(message)
            calls = message.get("tool_calls") or []
            print(f"[{turn + 1}] {got.get('prompt_eval_count')} tokens read, {got.get('eval_count')} written", flush=True)
            if message.get("content"):
                print(message["content"], flush=True)
            if not calls:
                break
            for call in calls:
                name, args = call["function"]["name"], call["function"]["arguments"]
                try:
                    text = reply_text(await client.call_tool(name, args, raise_on_error=False))
                except Exception as problem:
                    text = f"the call failed: {problem}"
                print(f"  {name} {json.dumps(args)[:600]}\n  -> {text[:600]}", flush=True)
                log.append({"turn": turn + 1, "tool": name, "arguments": args, "reply": text})
                messages.append({"role": "tool", "tool_name": name, "content": text[:options.reply_limit]})
    return {"model": options.model, "task": task, "seconds": round(time.time() - started, 1), "calls": log, "messages": messages}


def main():
    parser = argparse.ArgumentParser(description="Let a local Ollama model write and run a workflow through the library server.")
    parser.add_argument("task", nargs="?", help="one request in plain words")
    parser.add_argument("--requests", help="JSON file of name to request, instead of one task")
    parser.add_argument("--only", nargs="*", help="names to take from the file")
    parser.add_argument("--repeat", type=int, default=2, help="how often to run the saved workflow again without the model")
    parser.add_argument("--server", default="http://127.0.0.1:8006/mcp")
    parser.add_argument("--model", default="gemma4:31b")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--turns", type=int, default=30)
    parser.add_argument("--context", type=int, default=32768)
    parser.add_argument("--reply-limit", type=int, default=12000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", help="file for the conversations and the repeated runs")
    options = parser.parse_args()
    if bool(options.task) == bool(options.requests):
        parser.error("give one task, or --requests FILE")
    given = json.loads(Path(options.requests).read_text(encoding="utf-8")) if options.requests else {"task": options.task}
    results = {}
    for name in options.only or given:
        print(f"=== {name}", flush=True)
        result = asyncio.run(work(options, given[name]))
        result["again"] = asyncio.run(again(options, result["calls"]))
        results[name] = result
        shown = {key: value for key, value in result["again"].items() if key != "runs"}
        print(f"=== {name}: {len(result['calls'])} tool calls in {result['seconds']} s, run again without the model: {shown}", flush=True)
        if options.out:
            Path(options.out).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
