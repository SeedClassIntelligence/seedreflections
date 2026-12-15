import hashlib
import pytest
from fastapi import HTTPException
import archive_store
import tenant_archive_store
import import_queue
from scia_api import upload_parts as parts


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("ws",["local","hosted"])
def test_resume_after_restart_and_lost_response(monkeypatch,tmp_path,ws):
    for store in (archive_store,tenant_archive_store):
        monkeypatch.setattr(store,"DB_PATH",tmp_path/"archive.db")
    monkeypatch.setattr(parts,"PART",4)
    data=b"123456"
    a,b=digest(data[:4]),digest(data[4:])
    manifest=digest((a+b).encode())
    start=lambda:parts.begin(ws,"test.zip",6,manifest,10)
    key=start()["id"]
    def part(user,offset,sha,content):
        return parts.accept(user,key,offset,sha,content,10)
    for args in [("other",0,a,data[:4]),(ws,4,b,data[4:]),(ws,0,b,data[:4])]:
        with pytest.raises(HTTPException):
            part(*args)
    assert part(ws,0,a,data[:4])["offset"]==4
    assert start()==dict(id=key,offset=4)
    assert part(ws,0,a,data[:4])["offset"]==4
    assert parts.begin(ws,"test.zip",6,"a"*64,10)["id"]!=key
    result=part(ws,4,b,data[4:])
    assert result["job_id"]
    assert part(ws,4,b,data[4:])==result
    with archive_store._connect() as db:
        rows=list(db.execute("select * from staged_imports"))
        assert len(rows)==1 and rows[0]["workspace"]==ws
        assert (import_queue.directory()/rows[0]["staged_name"]).read_bytes()==data
