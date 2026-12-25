"""Request translation for Mistral 5 Nano, loaded by `vllm serve --middleware`.

The callers of the spark-llm slot were written for models that can switch
thinking off. This one has no such switch, and its tokenizer answers 400 to any
request carrying `chat_template_kwargs`. Translating here keeps that out of
every app:

  thinking off (enable_thinking=false, or effort none/minimal/off)
      -> the reply is started for the model with its thinking already closed,
         so it goes straight to the answer (measured 2026-12-25: 0.8 s for a
         chat title instead of 8.6 s; JSON schemas and tool calls still work)
  effort medium / xhigh  -> high (the model has low, high and max)
  no effort given        -> high, the model card's default
  system message after the first turn -> a user message, marked as a note
      (this chat format allows them only at the start)

The Responses API (Firecrawl uses it) gets less: text parts are joined into
plain strings, because this tokenizer rejects `input_text`, and the effort is
mapped. Its thinking can't be skipped, only set to low.

`thinking_token_budget` looks like the obvious tool, but this build accepts it
and then ignores it (700 tokens of thinking on a budget of 32).

Everything else in the request passes through untouched.
"""

import json

EFFORT = {"medium": "high", "xhigh": "high"}
OFF = ("none", "minimal", "off")
SYSTEM = ("system", "developer")
CLOSED = {"role": "assistant", "content": [
    {"type": "thinking", "thinking": "I will answer directly.", "closed": True}]}


def _note(message: dict) -> dict:
    content = message.get("content")
    if isinstance(content, list):
        content = [{"type": "text", "text": "[System note]"}, *content]
    else:
        content = f"[System note] {content}"
    return {"role": "user", "content": content}


def translate(body: dict) -> dict:
    kwargs = body.pop("chat_template_kwargs", None) or {}
    effort = body.get("reasoning_effort") or kwargs.get("reasoning_effort")
    thinking = kwargs.get("enable_thinking", kwargs.get("thinking"))

    messages, started = [], False
    for m in body.get("messages") or []:
        started = started or m.get("role") not in SYSTEM
        messages.append(_note(m) if started and m.get("role") in SYSTEM else m)
    if messages:
        body["messages"] = messages

    if thinking is False or effort in OFF:
        body["reasoning_effort"] = "low"
        # A caller that already started the reply keeps its own start.
        if messages and messages[-1].get("role") != "assistant":
            body["messages"] = [*messages, CLOSED]
            body["add_generation_prompt"] = False
            body["continue_final_message"] = True
    else:
        # An unknown value is left alone, so vLLM reports it to the caller.
        body["reasoning_effort"] = EFFORT.get(effort, effort) if effort else "high"
    return body


def _plain(content):
    if isinstance(content, list) and content and all(p.get("type") in ("input_text", "output_text") for p in content):
        return "\n".join(p.get("text") or "" for p in content)
    return content


def translate_responses(body: dict) -> dict:
    body.pop("chat_template_kwargs", None)
    if isinstance(body.get("input"), list):
        body["input"] = [{**i, "content": _plain(i["content"])} if i.get("role") and "content" in i else i
                         for i in body["input"]]
    effort = (body.get("reasoning") or {}).get("effort")
    if effort:
        body["reasoning"] = {**body["reasoning"], "effort": "low" if effort in OFF else EFFORT.get(effort, effort)}
    return body


ROUTES = {"/v1/chat/completions": translate, "/v1/responses": translate_responses}


class Compat:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        change = ROUTES.get(scope.get("path")) if scope["type"] == "http" and scope["method"] == "POST" else None
        if change is None:
            return await self.app(scope, receive, send)
        raw = b""
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            raw += message.get("body", b"")
            if not message.get("more_body"):
                break
        try:
            body = json.loads(raw)
            if isinstance(body, dict):
                raw = json.dumps(change(body)).encode()
        except (ValueError, TypeError, AttributeError):
            pass  # not something we understand: vLLM gives the error
        headers = [(k, v) for k, v in scope["headers"] if k.lower() not in (b"content-length", b"transfer-encoding")]
        scope = {**scope, "headers": headers + [(b"content-length", str(len(raw)).encode())]}
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()  # later messages are client disconnects
            sent = True
            return {"type": "http.request", "body": raw, "more_body": False}

        await self.app(scope, replay, send)
