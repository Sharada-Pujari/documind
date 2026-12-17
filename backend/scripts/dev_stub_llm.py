"""A tiny OpenAI-compatible server that answers *extractively* — FOR DEVELOPMENT PLUMBING ONLY.

It is NOT a language model. It exists so the whole stack (streaming endpoint, UI, SSE parsing, citation
validation, conversations) can be exercised end to end on a machine without an API key:

    python -m scripts.dev_stub_llm                       # listens on 127.0.0.1:9100
    LLM_PROVIDER=openai LLM_API_KEY=stub LLM_MODEL=stub-extractive LLM_BASE_URL=http://127.0.0.1:9100 \
        uvicorn app.main:app

What it does: reads the numbered excerpts from the prompt, picks the one that shares the most words
with the question and replies with its first sentence plus the citation ``[n]``. Follow-up rewriting
appends the previous question's topic. It cannot reason, summarise or judge relevance, so NOTHING
measured through it says anything about real answer quality (faithfulness, relevancy): the evaluation
module refuses to report generation metrics for a model named ``stub-*``.
"""

from __future__ import annotations

import json
import re
import sys
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="DocuMind dev stub LLM")

_EXCERPT = re.compile(r'<excerpt id="(\d+)" document="([^"]*)"[^>]*>\n(.*?)\n</excerpt>', re.DOTALL)
_QUESTION = re.compile(r"<question>\n(.*?)\n</question>", re.DOTALL)
_WORDS = re.compile(r"[a-z0-9]+")


def _first_sentence(text: str) -> str:
    flat = " ".join(text.split())
    body = re.sub(r"^\d+\.\s+[A-Z][\w ]{0,40}\s+(?=[A-Z])", "", flat)  # drop a leading "2. Annual Leave" heading
    match = re.search(r"(.+?[.!?])(\s|$)", body)
    return (match.group(1) if match else body)[:300]


def reply_for(system: str, user: str) -> str:
    if system.startswith("You rewrite a follow-up"):
        previous = re.findall(r"User: (.*)", user)
        follow_up = re.search(r"<follow_up>\n(.*?)\n</follow_up>", user, re.DOTALL)
        text = follow_up.group(1).strip() if follow_up else ""
        return f"{text} (regarding: {previous[-1].strip()})" if previous else text
    excerpts = [(int(i), name, body) for i, name, body in _EXCERPT.findall(user)]
    if not excerpts:
        return "INSUFFICIENT_EVIDENCE"
    if "compares documents" in system:
        seen, lines = set(), []
        for i, name, body in excerpts:
            if name not in seen:
                seen.add(name)
                lines.append(f"- {name}: {_first_sentence(body)} [{i}]")
        return "\n".join(lines)
    question = (_QUESTION.search(user) or [None, ""])[1].lower()
    wanted = set(_WORDS.findall(question))
    best = max(excerpts, key=lambda e: len(wanted & set(_WORDS.findall(e[2].lower()))))
    return f"{_first_sentence(best[2])} [{best[0]}]"


@app.post("/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    user = next((m["content"] for m in reversed(body["messages"]) if m["role"] == "user"), "")
    text = reply_for(system, user)
    usage = {"prompt_tokens": len((system + user).split()), "completion_tokens": len(text.split())}
    if not body.get("stream"):
        return JSONResponse(
            {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}], "usage": usage}
        )

    def events():
        words = text.split(" ")
        for i, word in enumerate(words):
            time.sleep(0.03)  # visible streaming in the UI
            piece = word if i == len(words) - 1 else word + " "
            yield f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n"
        yield f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]})}\n\n"
        yield f"data: {json.dumps({'choices': [], 'usage': usage})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9100
    # Loopback by default. Pass a host only to run it inside a container network, e.g. `... 9100 0.0.0.0`.
    host = sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"
    uvicorn.run(app, host=host, port=port, log_level="warning")
