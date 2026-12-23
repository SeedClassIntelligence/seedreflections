"""Derived subject-to-passage directory. No message bodies or project assignments copied."""
from collections import defaultdict
from hashlib import sha256
import json
import re
import struct
import zlib

from scia_api import knowledge

VERSION = 3
# One address per subject per turn. Turn identity, position and content digest are
# stored once regardless of how many subjects were found in the same message.
REF = struct.Struct('>IIHH')
CATEGORIES = ('purpose','proposal','decision','revision','question','method','implementation',
              'rejected','final','evolution','correction')
SCHEMA = """
CREATE TABLE IF NOT EXISTS subject_threads(
    tid INTEGER PRIMARY KEY, owner BLOB, cid TEXT, app TEXT, turns BLOB,
    UNIQUE(owner,cid));
CREATE TABLE IF NOT EXISTS subject_terms(
    name TEXT, tid INTEGER, refs BLOB, PRIMARY KEY(name,tid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_subject_thread ON subject_terms(tid);
CREATE TABLE IF NOT EXISTS subject_directory(
    owner BLOB, rank INTEGER, name TEXT, threads INTEGER, apps INTEGER, messages INTEGER,
    PRIMARY KEY(owner,rank)) WITHOUT ROWID;
"""
_IGNORE = set("""openai chatgpt claude codex gemini assistant system user http https html json
true false none null self this that what when where then else return from type error data function
import export file name text string class root content path windows users python powershell
command code usage model response output input tool results status todo done unknown date time
only must stop read write here about with into just some more make need should would could want have
your their they will them were our does this there like dont really working look using youre
these those other been know think give please there thing thanks very same lets which first than
also able because going said being right something everything thing last much through back different
good continue change build check next still where start over take after before under such each
help today doing following within work without actual another people dont well come ahead sure
since never again even from when data user long keep looking mean tell understand going""".split())
# Word boundaries exclude prefixes of long opaque identifiers and paths.
_WORD = re.compile(r"(?<![\w./@-])[^\W\d_][\w-]{2,47}(?![\w/@-])")
_PHRASE = re.compile(
    r"\b(?:project (?:called|named)|called|named|topic is|working on|(?:aim|goal|purpose) is"
    r"|(?:want|need) to (?:build|create|design|implement|improve|develop)"
    r"|we decided (?:on|to use)|(?:propose|discuss|explore|building|developing|designing))"
    r"\s+(?:(?:a|an|the|our|my|new)\s+)?([^\W\d_][\w-]+(?:[ \t]+[^\W\d_][\w-]+){0,4})",re.I)
_BREAK = set("for to in as is of and on by but at how or an the a so it if we can my was are be".split())
_NOISE = re.compile(r"(?:[0-9a-f]{12,}|[a-z]+[-_]\d{6,}|.*(?:_key|_token|_secret|_password))$",re.I)
_UPPER = re.compile('[A-Z]')


def _usable(name):
    return (name not in _IGNORE and name not in _BREAK and not _NOISE.fullmatch(name)
            and name.count('_') <= 1 and not name.startswith(('sk-','sr_live','ghp_','aiza')))


def mentions(body, human, known):
    """High-signal names, explicit descriptions and repeated human phrases."""
    found = {}
    previous = None
    for match in _WORD.finditer(body):
        word = match[0]
        lower = word.lower()
        if (lower in known or (_UPPER.search(word,1) and len(word)<=36 and
                               (word.isupper() or ('_' not in word and not word.istitle())))):
            if _usable(lower):
                found.setdefault(lower,match.start())
        if not human or len(body)>5000:
            continue
        # Ordinary lower-case compounds become topics only after independent turns.
        if len(word)<4 or not word.isalpha() or not _usable(lower):
            previous=None
            continue
        if previous and match.start()==previous[1]+1 and body[previous[1]]==' ':
            phrase=previous[0]+' '+lower
            if len(phrase)<=70:
                yield phrase,previous[2],False
        previous=(lower,match.end(),match.start())
    if human:
        for m in _PHRASE.finditer(body):
            parts=[]
            for word in m[1].lower().split(' '):
                if not word or word in _BREAK or not _usable(word):
                    break
                parts.append(word)
            phrase=' '.join(parts)
            if 4<=len(phrase)<=90 and '\t' not in phrase:
                found.setdefault(phrase,m.start(1))
    for name,start in found.items():
        yield name,start,True


# Scan each turn once for history language, not once per subject in a long passage.
def cue_positions(body,role):
    if role not in ('user','human','model','assistant'):
        return []
    return sorted((hit.start(),1<<i) for i,category in enumerate(CATEGORIES)
                  for hit in knowledge._RULES[category].finditer(body))


def flags(positions,start,end,text):
    from bisect import bisect_left
    mask=0
    for i in range(bisect_left(positions,(start,)),len(positions)):
        p,bit=positions[i]
        if p>=end:
            break
        mask |= bit
    if mask & (4|128|256):
        if re.search(r"\b(?:not|never|wasn't|isn't|haven't|didn't) (?:yet )?(?:a |the )?(?:final|approved|decided|rejected|settled|finalized)",text,re.I):
            mask &= ~(4|128|256)
        if mask & 128:
            mask &= ~(4|256)
    return mask


def encode(rows, known):
    turns=[]
    refs=defaultdict(bytearray)
    pending={}
    promoted=set()
    seen=set()
    count=0
    for store,branch,cid,mid,num,role,date,body in rows:
        if mid in seen:
            continue
        seen.add(mid)
        count+=1
        human = role in ('user','human')
        idx=len(turns)
        # Distinguish literal repetition from independent mentions.
        fingerprint=sha256(body.encode()).digest()
        chosen={}
        for name,pos,strong in mentions(body,human,known):
            if name not in chosen or strong:
                chosen[name]=(pos,strong)
        if not chosen:
            continue
        positions=cue_positions(body,role)
        turns.append([mid,store,int(branch),num,role or 'unknown',knowledge.stamp(date),fingerprint.hex()])
        for name,(pos,strong) in chosen.items():
            if not strong and name not in promoted:
                old=pending.get(name)
                if not old:
                    pending[name]=(idx,pos,fingerprint)
                    continue
                if old[2]==fingerprint:
                    continue
                promoted.add(name)
            old=pending.pop(name,None)
            if old:
                # The first hit is a phrase address only. No claim about a decision.
                begin=max(0,old[1]-100)
                refs[name].extend(REF.pack(old[0],begin,old[1]-begin+len(name)+200,0))
            start=max(0,pos-100)
            excerpt=body[start:pos+len(name)+200]
            refs[name].extend(REF.pack(idx,start,len(excerpt),flags(positions,start,start+len(excerpt),excerpt)))
            if strong:
                promoted.add(name)
    return zlib.compress(json.dumps(turns,separators=(',',':')).encode(),1),refs,count


def stage(runtime,ws,changed,progress):
    """Encode one conversation at a time, including alternate branches."""
    apps={}
    factories=list(knowledge.sources(runtime,ws))
    from contextlib import ExitStack
    with ExitStack() as stack:
        dbs=[]
        known=set()
        for store,(factory,prefix,scoped) in enumerate(factories):
            db=stack.enter_context(factory())
            schema=knowledge.tables(db)
            if prefix+'messages' not in schema:
                continue
            info={}
            where=' WHERE workspace_id=?' if scoped else ''
            for cid,title,app in db.execute(f'SELECT id,title,platform FROM {prefix}conversations'+where,(ws,) if scoped else ()):
                for m in _WORD.finditer((title or '')[:240]):
                    if _UPPER.search(m[0],1) and _usable(m[0].lower()):
                        known.add(m[0].lower())
                if cid in changed:
                    info[cid]=app
                    apps.setdefault(cid,app)
            dbs.append((store,db,prefix,scoped,schema,info))
        scanned=0
        for cid,app in apps.items():
            def rows():
                for store,db,prefix,scoped,schema,info in dbs:
                    if cid in info:
                        for row in knowledge.message_rows(db,prefix,scoped,ws,schema,{cid:app},{cid}):
                            yield (store,*row)
            turns,refs,n=encode(rows(),known)
            scanned+=n
            if progress:
                progress(scanned)
            yield cid,app,turns,refs,n


def scope_sql(allowed):
    if allowed is None:
        return '',()
    return ' AND t.cid IN (SELECT value FROM json_each(?))',(json.dumps(sorted(allowed)),)


def rank_directory(db,shared):
    """Materialize workspace rankings once, atomically with the changed threads."""
    db.execute("DELETE FROM subject_directory WHERE owner=?",(shared,))
    db.execute("""INSERT INTO subject_directory
        SELECT ?,row_number() OVER (ORDER BY apps DESC,threads DESC,messages DESC,name),
               name,threads,apps,messages
        FROM (SELECT s.name,count(*) AS threads,count(DISTINCT t.app) AS apps,
              sum(length(s.refs)) / ? AS messages
              FROM subject_threads t JOIN subject_terms s ON t.tid=s.tid
              WHERE t.owner=? GROUP BY s.name)""",(shared,REF.size,shared))
    return db.execute("""SELECT coalesce(sum(messages),0), count(*) FROM subject_directory
                         WHERE owner=?""",(shared,)).fetchone()


_GENERIC = frozenset("""
all not you new one two three four five six seven eight nine ten create complete document review
current design live original run open verification platform report map record reference quality
page task completed updated product flow production package management operational master url website
gap pattern post now get key wiring urls brief account signed summary displayname mix step primary
port delete table set settimeout overview utf-8 control copy every left doctype svg userid setup
center view build update use yes first pro its let can see who out any how why our just end has
add full was got will new more make here line only need our say day way final find right real all
button div span click value true null false input src href public static read file files tool tools
session sessions script style size version local default main return html json class body result
viewbox currentcolor tabularnums strokewidth fontsize textanchor fillopacity strokeopacity classname fontweight tabindex onclick xmlns fillrule clippath tabid available tabs browser open automatically supplied ambient explicitly selected
state comprehensive actually process systems exact project single instructions implementation
""".split())


def discovery_term(name):
    # Applied at read time so existing directories benefit without rebuilding.
    return _usable(name) and name not in _GENERIC and name not in {
        "available tabs", "browser open", "automatically supplied", "supplied ambient",
        "explicitly selected", "planned action", "approval request", "state matters",
        "transcript delta", "agent history", "approval assessment", "history added",
        "review conversation", "action below", "exact planned", "local state",
        "call arguments", "retry reason", "untrusted evidence", "exec result",
        "script completed", "open policy", "exec call",
    }


def subjects(db,shared,allowed=None,search='',start=0,limit=24,scope='all'):
    # Recount within project boundaries. Global ranks and counts stay private.
    query=search.strip().lower()
    conditions={'all':'1','recurring':'threads>1','across':'apps>1'}
    include=conditions[scope]
    if not query:
        db.create_function("discovery_term", 1, discovery_term, deterministic=True)
        include += " AND discovery_term(name)"
    # Smooth tiny samples and cap platform weight so ubiquitous boilerplate
    # cannot win just by appearing once on every platform.
    order = ("messages*1.0*min(apps,4)/(threads+25) DESC, " if not query else "")
    if allowed is None and 'subject_directory' in knowledge.tables(db) and db.execute(
            "SELECT 1 FROM subject_directory WHERE owner=? LIMIT 1",(shared,)).fetchone():
        rows=db.execute("""SELECT name,threads,apps,messages FROM subject_directory
            WHERE owner=? AND """+include+""" AND instr(name,?)>0 ORDER BY """+order+"""rank LIMIT ? OFFSET ?""",
            (shared,query,limit,start))
    else:
        # Also supports reading unranked indexes built by the previous version.
        clause,args=scope_sql(allowed)
        rows=db.execute("""SELECT s.name,count(*) AS threads,count(DISTINCT t.app) AS apps,
            sum(length(s.refs)) / ? AS messages FROM subject_threads t JOIN subject_terms s ON t.tid=s.tid
            WHERE t.owner=? AND instr(s.name,?)>0"""+clause+"""
            GROUP BY s.name HAVING """+include+"""
            ORDER BY """+order+"""apps DESC, threads DESC, messages DESC, s.name LIMIT ? OFFSET ?""",
            (REF.size,shared,query,*args,limit,start))
    return [dict(name=name,threads=n,apps=apps,messages=size) for name,n,apps,size in rows]


def addresses(db,shared,allowed,topic):
    clause,args=scope_sql(allowed)
    for cid,app,packed,refs in db.execute("""SELECT t.cid,t.app,t.turns,s.refs
        FROM subject_terms s JOIN subject_threads t ON t.tid=s.tid
        WHERE s.name=? AND t.owner=?"""+clause,(topic,shared,*args)):
        turns=json.loads(zlib.decompress(packed))
        for idx,start,width,mask in REF.iter_unpack(refs):
            mid,store,branch,num,role,date,digest=turns[idx]
            yield dict(cid=cid,app=app,mid=mid,store=store,supplemental=branch,ordinal=num,role=role,
                       recorded=date,digest=bytes.fromhex(digest),start=start,width=width,pin='',
                       cues=','.join(g for i,g in enumerate(CATEGORIES) if mask & (1<<i)),repeated=0)
