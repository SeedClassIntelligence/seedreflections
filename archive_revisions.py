"""Keep existing evidence stable when the same source arrives in another export."""
import hashlib
import json


def target(db, workspace, platform, source_id, messages, raw_json):
    prefix = "tenant_" if workspace is not None else ""
    scope = " AND workspace_id=?" if prefix else ""
    bound = (workspace,) if prefix else ()

    def find(key):
        return db.execute(f"SELECT * FROM {prefix}conversations WHERE platform=? AND source_id=?{scope} "
                          "ORDER BY COALESCE(updated_at,created_at) DESC LIMIT 1",
                          (platform, key, *bound)).fetchone()

    existing = find(source_id)
    if not existing:
        return source_id, None, 0
    if json.loads(existing["raw_json"]) == json.loads(raw_json):
        # Replaying a retained source must preserve separately edited messages and derived paths.
        return source_id, existing, existing["message_count"]
    old = db.execute(f"SELECT ordinal,source_id,role,content,parent_source_id FROM {prefix}messages "
                     f"WHERE conversation_id=?{scope} ORDER BY ordinal", (existing["id"], *bound))
    # Only append to an existing thread when every old position and source ID survives.
    keep = 0
    compatible = True
    for row in old:
        if keep >= len(messages) or any(row[k] != messages[keep][k] for k in row.keys()):
            compatible = False
            break
        keep += 1
    old.close()
    if compatible:
        original = json.loads(existing["raw_json"])
        updated = json.loads(raw_json)
        if isinstance(original.get("messages"), list):
            turns = updated.get("messages")
            compatible = isinstance(turns, list) and turns[:len(original["messages"])] == original["messages"]
        if isinstance(original.get("chat_messages"), list):
            turns = updated.get("chat_messages")
            existing_turns = original["chat_messages"]
            compatible = (isinstance(turns, list) and turns[:len(existing_turns)] == existing_turns
                          and original.get("current_leaf_message_uuid") == updated.get("current_leaf_message_uuid"))
        if isinstance(original.get("mapping"), dict):
            nodes = updated.get("mapping")
            compatible = isinstance(nodes, dict) and all(
                key in nodes and isinstance(nodes[key], dict) and isinstance(value, dict)
                and nodes[key].get("message") == value.get("message")
                and nodes[key].get("parent") == value.get("parent")
                for key, value in original["mapping"].items())
    if compatible:
        return source_id, existing, keep
    # A shorter, edited or rearranged history is a separate revision. Preserve the native ID in raw_json.
    digest = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
    revision_id = f"{source_id}#revision-{digest}"
    prior = find(revision_id)
    if prior and prior["raw_json"] != raw_json:
        raise ValueError("Conflicting archive revision identity")
    return revision_id, prior, len(messages) if prior else 0
