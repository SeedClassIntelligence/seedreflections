"""Check a companion's quoted source passage before storing its draft.

This proves one quote matches a server-recorded MCP read. It does not prove
that every statement in model-generated text is supported by the archive.
"""


def verify(conversation, ordinal, quote, output):
    if type(ordinal) is not int or ordinal < 0:
        raise ValueError("Source message number is required")
    if not isinstance(quote,str) or not 12 <= len(quote) <= 1200 or quote != quote.strip():
        raise ValueError("A specific source quote is required")
    if not isinstance(output,str) or not output.strip() or len(output) > 20000:
        raise ValueError("Draft text is empty or too large")
    if quote not in output:
        raise ValueError("Draft does not include the cited quote")
    if not isinstance(conversation,dict) or not isinstance(conversation.get("messages"),list):
        raise ValueError("Selected conversation is unavailable")
    matches = [message for message in conversation["messages"] if message.get("ordinal") == ordinal]
    if len(matches) != 1 or quote not in str(matches[0].get("content") or "")[:1200]:
        raise ValueError("Quote does not match the source passage shown to the runner")
    return {"conversation_id":conversation["conversation"]["id"],
            "title":conversation["conversation"].get("title") or "Untitled",
            "message":ordinal,"quote":quote}
