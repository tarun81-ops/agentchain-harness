"""Plain ReAct loop: think, call tools, read results, repeat. No extras."""
import json

from agents.llm import BudgetExceeded

SYSTEM = ("You are an assistant that completes tasks by calling the available tools. "
          "Act step by step using the tools. When the task is fully complete, reply with a final "
          "message that starts with 'DONE:' and a short summary. If it cannot be completed, reply "
          "with a message that starts with 'FAILED:' and the reason.")


def parse_call(tc: dict) -> tuple[str, dict]:
    try:
        args = json.loads(tc["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        args = None
    return tc["function"]["name"], args if isinstance(args, dict) else None


def claims_done(text: str) -> bool:
    return text.strip().upper().startswith("DONE")


def run(task: dict, env, llm, cfg=None) -> dict:
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task["instruction"]}]
    tools = env.tool_schemas()
    try:
        while True:
            msg = llm.chat(messages, tools)
            messages.append(msg)
            if not msg["tool_calls"]:
                done = claims_done(msg["content"])
                return {"claimed_success": done, "reason": "" if done else "agent_gave_up", "messages": messages}
            for tc in msg["tool_calls"]:
                name, args = parse_call(tc)
                result = env.call(name, args) if args is not None else {"error": "arguments were not valid JSON"}
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result)})
    except BudgetExceeded as e:
        return {"claimed_success": False, "reason": str(e) or "max_steps", "messages": messages}
