"""Extract plain text from an LLM response safely across model versions.

Gemini 3 / reasoning models return `AIMessage.content` (and therefore
`ChatGeneration.text`) as a **list of content parts** — e.g.
``[{"type": "text", "text": "..."}]`` or a mix of ``thinking`` / ``text``
parts. Older models return a plain string. Any code that does
``response.content.strip()`` breaks the moment the backend switches.

This helper normalises the response to a single text string:

  - str           → returned as-is
  - list          → concatenate any ``text`` parts, skip ``thinking`` and
                    other non-text parts (we don't want to surface the
                    model's internal reasoning to users)
  - anything else → ``str(x)`` fallback so callers still get SOMETHING
                    (avoids AttributeError; callers can decide to reject)
"""

from __future__ import annotations

from typing import Any


def extract_text(obj: Any) -> str:
    """Return the user-visible text from an AIMessage / ChatGeneration / raw content.

    Accepts any of:
      - ``AIMessage``-like (anything with a ``.content`` attribute)
      - ``ChatGeneration``-like (anything with a ``.text`` attribute)
      - a raw ``str`` or ``list`` content value
    """
    # AIMessage → dig out .content; ChatGeneration → dig out .text
    content = getattr(obj, "content", None)
    if content is None:
        content = getattr(obj, "text", None)
    if content is None:
        content = obj

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
                continue
            if isinstance(p, dict):
                # Gemini part shape: {"type": "text", "text": "..."}
                # Thinking / reasoning parts are dropped on purpose — the user
                # prompt asked for the answer, not the model's scratchpad.
                ptype = p.get("type")
                if ptype in (None, "text"):
                    t = p.get("text")
                    if isinstance(t, str):
                        parts.append(t)
        return "".join(parts)

    return str(content)
