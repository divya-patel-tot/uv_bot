"""LangGraph orchestration for a single chat turn.

Two nodes: `retrieve` (KB similarity search, skipped entirely if the bot has
no indexed documents) -> `generate` (LLM call via the LLMProvider interface,
streamed token-by-token out of the graph via LangGraph's custom stream
writer). Kept as an explicit graph rather than a plain function chain
because this is the seam where Phase 2 additions (e.g. a moderation node, a
tool-calling node, a lead-capture-prompt node) slot in as new graph nodes
without restructuring the request-handling code that drives it.
"""

import time
from typing import Any, AsyncIterator, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, StateGraph

from app.llm.base import LLMProvider
from app.services.chroma_service import query_similar_chunks


class ChatState(TypedDict):
    bot_id: str
    system_prompt: str
    history: list[dict]  # [{"role": "user"|"assistant", "content": str}, ...] windowed, oldest first
    user_message: str
    kb_has_documents: bool
    provider: LLMProvider
    llm_config: dict

    retrieved_chunks: list[dict]
    response_content: str
    tokens_used: int | None
    latency_ms: int


async def retrieve_node(state: ChatState) -> dict:
    if not state["kb_has_documents"]:
        return {"retrieved_chunks": []}
    chunks = query_similar_chunks(state["bot_id"], state["user_message"], top_k=4)
    return {"retrieved_chunks": chunks}


def _build_messages(state: ChatState) -> list[dict]:
    system_prompt = state["system_prompt"]
    chunks = state["retrieved_chunks"]
    if chunks:
        context = "\n\n".join(f"- {c['text']}" for c in chunks)
        system_prompt = f"{system_prompt}\n\nRelevant knowledge base context:\n{context}"

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(state["history"])
    messages.append({"role": "user", "content": state["user_message"]})
    return messages


async def generate_node(state: ChatState) -> dict:
    writer = get_stream_writer()
    messages = _build_messages(state)

    start = time.monotonic()
    content_parts: list[str] = []
    tokens_used: int | None = None

    async for chunk in state["provider"].stream(messages, state["llm_config"]):
        if chunk.delta:
            content_parts.append(chunk.delta)
            writer({"type": "token", "delta": chunk.delta})
        if chunk.tokens_used is not None:
            tokens_used = chunk.tokens_used

    latency_ms = int((time.monotonic() - start) * 1000)
    return {
        "response_content": "".join(content_parts),
        "tokens_used": tokens_used,
        "latency_ms": latency_ms,
    }


def build_chat_graph():
    graph = StateGraph(ChatState)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("generate", generate_node)
    graph.set_entry_point("retrieve")
    graph.add_edge("retrieve", "generate")
    graph.add_edge("generate", END)
    return graph.compile()


_chat_graph = build_chat_graph()


async def run_chat_turn_streaming(initial_state: ChatState) -> AsyncIterator[tuple[str, Any]]:
    """Drives the graph and yields (kind, payload) tuples:

    - ("token", str)        one streamed content delta, in order
    - ("final", ChatState)  the fully-updated state after the graph finishes

    Callers (the public SSE chat endpoint, the authenticated test-message
    endpoint) consume "token" events to stream to the client and read
    "final" for persistence (retrieved_chunks, tokens_used, latency_ms).
    """
    final_state: dict = dict(initial_state)

    async for mode, payload in _chat_graph.astream(initial_state, stream_mode=["custom", "updates"]):
        if mode == "custom" and payload.get("type") == "token":
            yield ("token", payload["delta"])
        elif mode == "updates":
            for node_output in payload.values():
                final_state.update(node_output)

    yield ("final", final_state)
