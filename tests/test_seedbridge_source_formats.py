"""The local connector and installable companion must interpret sources alike."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive_store
import connector_store
from cli.cli_anything.seedreflections.core import seedbridge_anywhere


class SeedBridgeSourceFormatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "archive.db"
        self.patches = [patch.object(archive_store, "DB_PATH", self.db), patch.object(connector_store, "DB_PATH", self.db)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def _check_both_paths(self, provider, file_name, content, expected_messages):
        folder = self.root / provider
        folder.mkdir()
        (folder / file_name).write_text(content, encoding="utf-8")
        desktop = seedbridge_anywhere.local_preview(provider, folder)
        local = connector_store.preview_source(provider, folder)
        self.assertEqual(desktop["items"][0]["conversation_count"], local["items"][0]["conversation_count"])
        self.assertEqual(desktop["items"][0]["message_count"], expected_messages)
        self.assertEqual(local["items"][0]["message_count"], expected_messages)
        connected = connector_store.connect_preview(local["preview_id"], [file_name], False)
        self.assertEqual(connected["sync"]["files_changed"], 1)
        self.assertEqual(connector_store.sync_connector(connected["connector"]["id"])["files_changed"], 0)
        rows = [c for c in archive_store.list_conversations() if c["platform"] == provider]
        self.assertEqual(sum(c["depth"] for c in rows), expected_messages)
        return folder, rows

    def test_jan_nested_text_jsonl(self):
        content = "\n".join(json.dumps(row) for row in [
            {"id": "u1", "role": "user", "content": [{"type": "text", "text": {"value": "Continue the design"}}]},
            {"id": "a1", "role": "assistant", "content": [{"type": "text", "text": {"value": "Here is the plan"}}]},
        ])
        _, rows = self._check_both_paths("jan", "messages.jsonl", content, 2)
        self.assertEqual(len(rows), 1)
        messages = archive_store.get_conversation(rows[0]["id"])["messages"]
        self.assertEqual([(m["role"], m["content"]) for m in messages],
                         [("user", "Continue the design"), ("assistant", "Here is the plan")])

    def test_gemini_cli_session_jsonl(self):
        content = "\n".join(json.dumps(row) for row in [
            {"$set": {"sessionId": "gemini-session"}},
            {"id": "u1", "type": "user", "timestamp": "2026-01-01T00:00:00Z", "content": [{"text": "What changed?"}]},
            {"id": "g1", "type": "gemini", "timestamp": "2026-01-01T00:01:00Z", "content": [{"text": "The design changed."}]},
        ])
        _, rows = self._check_both_paths("gemini_cli", "session-1.jsonl", content, 2)
        self.assertEqual(rows[0]["source_id"], "gemini-session")
        messages = archive_store.get_conversation(rows[0]["id"])["messages"]
        self.assertEqual([(m["role"], m["content"]) for m in messages],
                         [("user", "What changed?"), ("assistant", "The design changed.")])

    def test_aider_markdown_separate_sessions(self):
        content = "# aider chat started at 2026-01-01 12:00:00\n\n#### Fix the login\n\nI fixed it.\n\n# aider chat started at 2026-01-02 13:00:00\n\n#### Add a test\n\nTest added.\n"
        _, rows = self._check_both_paths("aider", ".aider.chat.history.md", content, 4)
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["title"] for r in rows}, {"Fix the login", "Add a test"})
        first = next(r for r in rows if r["title"] == "Fix the login")
        self.assertEqual([(m["role"], m["content"]) for m in archive_store.get_conversation(first["id"])["messages"]],
                         [("user", "Fix the login"), ("assistant", "I fixed it.")])

    def test_open_webui_export_message_tree(self):
        content = json.dumps([{"id": "ow-1", "chat": {"title": "Prototype", "models": ["qwen"], "history": {"messages": {
            "m1": {"id": "m1", "role": "user", "content": "Make a prototype", "timestamp": 1},
            "m2": {"id": "m2", "parentId": "m1", "role": "assistant", "content": "Draft ready", "timestamp": 2},
        }}}}])
        _, rows = self._check_both_paths("open_webui", "chats.json", content, 2)
        self.assertEqual(rows[0]["source_id"], "ow-1")
        self.assertEqual([m["source_id"] for m in archive_store.get_conversation(rows[0]["id"])["messages"]], ["m1", "m2"])

    def test_gemini_cli_replays_patches_rewinds_and_checkpoints(self):
        folder = self.root / "gemini_cli"
        folder.mkdir()
        records = [
            {"$set": {"sessionId": "g1", "messages": [
                {"id": "u1", "type": "user", "content": [{"text": "Original"}]},
                {"id": "a1", "type": "gemini", "content": [{"text": "Old answer"}]},
            ]}},
            {"$patch": {"id": "u1", "content": [{"text": "Updated"}], "removeIds": ["a1"]}},
            {"id": "a2", "type": "gemini", "content": [{"text": "New answer"}]},
            {"id": "u2", "type": "user", "content": [{"text": "Discard this"}]},
            {"$rewindTo": "u2"},
            {"$patch": {"updates": [{"id": "a2", "content": [{"text": "Final answer"}]}]}},
        ]
        (folder / "session.jsonl").write_text('\n\n'.join(json.dumps(row) for row in records), encoding="utf-8")
        preview = seedbridge_anywhere.local_preview("gemini_cli", folder)
        self.assertEqual(preview["items"][0]["message_count"], 2)
        local = connector_store.preview_source("gemini_cli", folder)
        connected = connector_store.connect_preview(local["preview_id"], ["session.jsonl"], False)
        self.assertEqual(connected["sync"]["files_changed"], 1)
        row = next(c for c in archive_store.list_conversations() if c["platform"] == "gemini_cli")
        messages = archive_store.get_conversation(row["id"])["messages"]
        self.assertEqual([(m["source_id"], m["content"]) for m in messages],
                         [("u1", "Updated"), ("a2", "Final answer")])

    def test_unrelated_json_is_not_claimed_as_a_conversation(self):
        folder = self.root / "folder"
        folder.mkdir()
        (folder / "settings.json").write_text('{"theme":"dark"}', encoding="utf-8")
        preview = seedbridge_anywhere.local_preview("folder", folder)
        self.assertEqual(preview["items"], [])
        self.assertEqual(preview["unreadable"], ["settings.json"])

    def test_generic_folder_keeps_chatgpt_source_label(self):
        folder = self.root / "folder"
        folder.mkdir()
        (folder / "history.json").write_text(json.dumps([{
            "id": "chatgpt-original", "title": "Original project", "mapping": {
                "one": {"message": {"id": "one", "author": {"role": "user"}, "content": {"parts": ["Continue the idea"]}}}
            }
        }]), encoding="utf-8")
        preview = connector_store.preview_source("folder", folder)
        connected = connector_store.connect_preview(preview["preview_id"], ["history.json"], False)
        self.assertEqual(connected["sync"]["files_changed"], 1)
        rows = archive_store.list_conversations()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["platform"], "chatgpt")


if __name__ == "__main__":
    unittest.main()
