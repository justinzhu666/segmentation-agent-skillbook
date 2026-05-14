"""Segment agent state."""

from typing import Any, Dict, List, Optional

from langgraph.graph import MessagesState


class SegmentState(MessagesState):
    thread_id: str
    user_input: str
    intent: Optional[str]
    history: List[Dict[str, Any]]
    # Full JSON payloads for tools marked stores_resource_payload (key = tool name).
    resources: Dict[str, Any]
    error: Optional[str]
    attempt_count: int
    final_output: Optional[str]
