"""Bounded, extractive semantic discovery. A suggested link never changes source data."""
from hashlib import sha256
from pathlib import Path
import sqlite3

from scia_api.semantic_model import Encoder, REVISION


def windows(body):
    for start in range(0,len(body),480):
        yield body[start:start+600]
        if start+600>=len(body):
            break


class Discovery:
    def __init__(self, db_path, workspace, terms):
        self.encoder = Encoder()
        self.np = self.encoder.np
        self.query = self.encoder.encode(terms)
        self.terms = terms
        self.best = {}
        self.stats = dict(encoded=0, reused=0, chunks=0, cache_full=False)
        folder = Path(db_path).parent/'semantic-v1'
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        key = sha256((REVISION+':'+workspace).encode()).hexdigest()
        self.db = sqlite3.connect(folder/(key+'.sqlite3'), timeout=5)
        self.db.execute('CREATE TABLE IF NOT EXISTS vectors(k BLOB PRIMARY KEY,v BLOB) WITHOUT ROWID')
        self.db.execute('CREATE TEMP TABLE used(k BLOB PRIMARY KEY) WITHOUT ROWID')
        self.room = max(0,512*1024**2 - (folder/(key+'.sqlite3')).stat().st_size)

    def consider(self, cid, mid, ordinal, role, when, body, title, platform):
        if role not in ('user','human','assistant','model') or len(body)<12:
            return
        key = sha256(body.encode()).digest()
        np = self.np
        cache = self.db.execute("SELECT v FROM vectors WHERE k=?", (key,)).fetchone()
        self.db.execute("INSERT OR IGNORE INTO used VALUES(?)",(key,))
        if cache:
            self.stats['reused'] += 1
            encoded = np.frombuffer(cache[0], dtype=np.int8).reshape(-1,256)
        else:
            self.stats['encoded'] += 1
            encoded = np.rint(self.encoder.encode(list(windows(body))) * 127).astype(np.int8)
            if encoded.nbytes+100 <= self.room:
                self.db.execute("INSERT INTO vectors VALUES(?,?)",(key,encoded.tobytes()))
                self.room -= encoded.nbytes+100
            else:
                self.stats['cache_full'] = True
        if (self.stats['encoded']+self.stats['reused']) % 500 == 0:
            self.db.commit()
        self.stats['chunks'] += len(encoded)
        vectors = encoded.astype(np.float32)
        scores = (vectors @ self.query.T) / np.maximum(1,np.linalg.norm(vectors,axis=1,keepdims=True))
        idx, term = divmod(int(scores.argmax()), len(self.terms))
        score = float(scores[idx,term])
        if score < 0.30 or score <= self.best.get(cid,{}).get('score',0):
            return
        start = idx*480
        snippet = body[start:start+600]
        self.best[cid] = dict(cid=cid,mid=mid,ordinal=ordinal,role=role,date=when,title=title,
            platform=platform,score=score,snippet=snippet,reason=self.terms[term],offset=start,
            repeat=False,semantic=True,exploratory=score < 0.46)

    def finish(self, exact, full):
        if full:
            self.db.execute("DELETE FROM vectors WHERE k NOT IN (SELECT k FROM used)")
        self.db.commit()
        seen = set()
        out = []
        for e in sorted(self.best.values(),key=lambda r:(-r['score'],r['cid'])):
            if e['cid'] in exact:
                continue
            text = e['snippet'].strip()
            if text in seen:
                continue
            seen.add(text)
            out.append(e)
            if len(out)==100:
                break
        return out

    def close(self):
        self.db.close()
