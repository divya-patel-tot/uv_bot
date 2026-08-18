"""Standalone OpenAI-compatible fake LLM server used only for the live E2E
smoke test - lets us exercise the real CustomAPIProvider streaming path
(SSE parsing, httpx.AsyncClient.stream, response_path extraction) over an
actual network socket without needing a real Groq API key.
"""

import json
import time

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

app = FastAPI()


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    reply = "Hello from the fake LLM! I received your message."

    if not body.get("stream"):
        return {
            "choices": [{"message": {"role": "assistant", "content": reply}}],
            "usage": {"total_tokens": 17},
        }

    def event_stream():
        for word in reply.split(" "):
            chunk = {"choices": [{"delta": {"content": word + " "}}]}
            yield f"data: {json.dumps(chunk)}\n\n"
            time.sleep(0.01)
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
