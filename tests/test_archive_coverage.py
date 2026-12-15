import json
import sqlite3
from contextlib import closing

import pytest

from scripts.archive_coverage import audit


@pytest.mark.parametrize("hosted", [True, False])
def test_coverage_separates_phrase_order_and_conflicts(hosted):
    prefix = "tenant_" if hosted else ""
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(f"CREATE TABLE {prefix}conversations(workspace_id,id,source_id,platform,raw_json)")
        db.execute(f"CREATE TABLE {prefix}messages(workspace_id,conversation_id,source_id,role,content,ordinal)")
        for i in range(3):
            turns = [dict(id="a", role="user", content="violet"), dict(id="b", role="assistant", content="bird")]
            if i == 0:
                turns[0]["content"] = "violet bird"
            db.execute(f"INSERT INTO {prefix}conversations VALUES(?,?,?,?,?)",
                       ("team", i, i, "private-label", json.dumps(dict(messages=turns))))
            for pos, m in enumerate(turns):
                db.execute(f"INSERT INTO {prefix}messages VALUES(?,?,?,?,?,?)",
                           ("team", i, m["id"], m["role"], m["content"] if i != 2 else "changed",
                            1-pos if i == 1 else pos))
        if hosted:
            db.execute("INSERT INTO tenant_messages VALUES('another',1,'z','user','violet bird',3)")
        db.execute("PRAGMA query_only=ON")
        result = audit(db, "Violet Bird")
        assert result["platforms"]["other"] == dict(
            threads=3, ordered_match=1, different_order=1, different_messages=1, changed_text=1,
            phrase_threads=1, all_words_threads=2)
        assert result["totals"] == dict(messages=6, phrase_messages=1)
        assert "private-label" not in json.dumps(result)
