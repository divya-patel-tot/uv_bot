import json
import logging
import re

from app.llm.base import LLMProvider, LLMProviderError

logger = logging.getLogger(__name__)

_TEMPLATE_RE = re.compile(r"\{\{\s*contact\.([a-zA-Z0-9_]+)\s*\}\}")


def render_contact_template(text: str, fields: dict | None) -> str:
    """Substitutes `{{contact.<key>}}` placeholders in a bot's system prompt
    with values already collected for this conversation. Unknown/unanswered
    keys resolve to an empty string rather than leaking the raw `{{...}}`
    syntax into what the model sees.
    """
    values = fields or {}
    return _TEMPLATE_RE.sub(lambda m: str(values.get(m.group(1)) or ""), text)


def resolve_doctor_link(doctors_config: list[dict], branch: str | None, doctor_name: str | None) -> str | None:
    """Deterministic lookup, never left to the LLM - the same doctor name can
    appear under multiple branches with different links, so an exact
    (branch, name) match is preferred; falls back to a name-only match if
    branch isn't known yet.
    """
    if not doctors_config or not doctor_name:
        return None
    name_l = doctor_name.strip().lower()
    branch_l = (branch or "").strip().lower()

    for d in doctors_config:
        if d.get("name", "").strip().lower() == name_l and d.get("branch", "").strip().lower() == branch_l:
            return d.get("appointment_link")
    for d in doctors_config:
        if d.get("name", "").strip().lower() == name_l:
            return d.get("appointment_link")
    return None


def _coerce_json_object(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw[:4].lower() == "json":
            raw = raw[4:]
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def extract_contact_fields(
    provider: LLMProvider,
    llm_config: dict,
    field_defs: list[dict],
    known_values: dict | None,
    history: list[dict],
    user_message: str,
) -> dict[str, str]:
    """Runs a small, separate LLM call whose only job is to read the
    visitor's latest message and decide whether it fills in any of the
    bot's configured contact fields.

    Deliberately kept out of the visitor-facing streaming reply: a bad or
    slow extraction should never corrupt or delay the actual conversation,
    so every failure mode here (bad JSON, provider error, unexpected
    exception) just skips field-saving for this turn rather than
    propagating.
    """
    if not field_defs:
        return {}

    field_lines = []
    for f in field_defs:
        line = f"- {f['key']}: {f.get('label', f['key'])}"
        if f.get("options"):
            line += f" (must be exactly one of: {', '.join(f['options'])})"
        field_lines.append(line)

    known = {k: v for k, v in (known_values or {}).items() if v}

    system = (
        "You are a silent data-extraction step in a chat backend - not the assistant the visitor is "
        "talking to. Given the recent conversation and the visitor's latest message, decide whether that "
        "latest message provides a value for any of these fields:\n"
        f"{chr(10).join(field_lines)}\n\n"
        f"Already-known values (do not re-extract these unless the visitor is clearly correcting one): "
        f"{json.dumps(known)}\n\n"
        "Reply with ONLY a compact JSON object mapping field keys to the value the visitor just gave. "
        "Only include a field if the LATEST message clearly answers it - never guess or invent values, "
        "and never include a field key that isn't in the list above. For fields with a fixed option list, "
        "the value you return must be one of those options verbatim. "
        "If the latest message doesn't answer anything, reply with {}."
    )

    messages = [{"role": "system", "content": system}]
    messages.extend(history[-6:])
    messages.append({"role": "user", "content": user_message})

    extraction_config = {**llm_config, "temperature": 0, "max_tokens": 300}

    try:
        response = await provider.generate(messages, extraction_config)
    except LLMProviderError:
        return {}
    except Exception:
        logger.exception("contact field extraction failed")
        return {}

    data = _coerce_json_object(response.content)
    allowed = {f["key"]: f for f in field_defs}
    result: dict[str, str] = {}
    for key, value in data.items():
        if key not in allowed or not isinstance(value, str):
            continue
        value = value.strip()
        if not value:
            continue
        options = allowed[key].get("options")
        if options:
            match = next((o for o in options if o.lower() == value.lower()), None)
            if not match:
                continue
            value = match
        result[key] = value
    return result
