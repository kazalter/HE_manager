#!/usr/bin/env python3
"""Authenticated bounded metadata review service, no arbitrary file/SQL/proxy endpoint."""
import base64, hashlib, json, os, re, sqlite3, subprocess, tempfile, threading, time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import urllib.request, urllib.error
BASE=Path(__file__).resolve().parent
STATE=Path(os.environ.get("DOT_AUDIT_STATE_DIR",str(BASE)))
PUB=STATE/"client-public.pem"
HF=Path(os.environ.get("HE_AUDIT_DB","/opt/stacks/he-manager/data/library.db"))
MF=Path(os.environ.get("MF_AUDIT_DB","/opt/stacks/mangafinder/data/mangafinder.db"))
REPORT=Path(os.environ.get("DOT_AUDIT_REPORT",str(Path.home()/".local/share/he-manager-dot-audit/reports/latest.json")))
MAX_BYTES=2*1024*1024
class Reject(Exception):
    def __init__(self,status=400,msg="invalid request"): self.status=status;self.msg=msg
def db(p):
    c=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=5)
    c.row_factory=sqlite3.Row;c.execute("PRAGMA query_only=ON");return c
def data(c,q,args=()): return [dict(row) for row in c.execute(q,args)]
def scalar(c,q,args=()): return c.execute(q,args).fetchone()[0]
def clean_url(s):
    if not s: return None
    try:
        u=urlsplit(s)
        if u.scheme not in ("http","https") or not u.hostname or u.username or u.password: return None
        # URLs with query/fragment may contain authentication material; retain only canonical path.
        return u._replace(query="",fragment="").geturl()
    except ValueError:return None
def parsed(v,default):
    try:return json.loads(v) if isinstance(v,str) else (v if v is not None else default)
    except ValueError:return default
def numeric(v,lo,hi):
    if not isinstance(v,str) or not re.fullmatch(r"[0-9]{1,12}",v): raise Reject()
    n=int(v)
    if not lo<=n<=hi: raise Reject()
    return n
def qint(q,k,d,lo,hi):
    if k not in q:return d
    if len(q[k])!=1:raise Reject()
    return numeric(q[k][0],lo,hi)
def verify(pub,method,path,timestamp,nonce,signature,body):
    if not re.fullmatch(r"\d{10}",timestamp) or abs(time.time()-int(timestamp))>120: return False
    if not re.fullmatch(r"[0-9a-f]{32}",nonce) or len(signature)>100:return False
    try: sig=base64.b64decode(signature,validate=True)
    except Exception:return False
    if len(sig)!=64:return False
    message="\n".join((method,path,timestamp,nonce,hashlib.sha256(body).hexdigest())).encode()
    with tempfile.NamedTemporaryFile() as m, tempfile.NamedTemporaryFile() as s:
        m.write(message);m.flush();s.write(sig);s.flush()
        p=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(pub),"-in",m.name,"-sigfile",s.name],timeout=3,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return p.returncode==0
def reserve_nonce(nonce):
    # A separate local DB only for request replay protection; never write library DBs.
    with sqlite3.connect(STATE/"nonce.sqlite",timeout=3) as c:
        c.execute("CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY, at INTEGER NOT NULL)")
        c.execute("DELETE FROM nonces WHERE at < ?",(int(time.time())-300,))
        try:c.execute("INSERT INTO nonces VALUES (?,?)",(nonce,int(time.time())))
        except sqlite3.IntegrityError:return False
    return True
def member_digest(members):
    return hashlib.sha256(json.dumps(members,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
def group_detail(c,gid):
    group=data(c,"SELECT id,title,status,year,language,tags,updated_at FROM work_groups WHERE id=?",(gid,))
    if not group:raise Reject(404,"group not found")
    g=group[0];g["tags"]=parsed(g["tags"],[])
    ms=data(c,"SELECT m.work_id,m.match_method,m.confidence,m.is_manual,w.title,w.year,w.language,w.tags,w.updated_at,f.page_count,f.cover_hash,f.variant_labels FROM work_group_members m JOIN works w ON w.id=m.work_id LEFT JOIN work_fingerprints f ON f.work_id=w.id WHERE m.group_id=? ORDER BY m.work_id",(gid,))
    if len(ms)>200:raise Reject(409,"group too large; review locally")
    for m in ms:
        m["tags"]=parsed(m["tags"],[]);m["variant_labels"]=parsed(m["variant_labels"],[])
        m["sources"]=data(c,"SELECT provider,external_id,source_url,detail_fetched_at FROM work_sources WHERE work_id=? ORDER BY provider,external_id LIMIT 30",(m["work_id"],))
        for s in m["sources"]: s["source_url"]=clean_url(s["source_url"])
    g["members"]=ms
    context={"group_updated_at":g["updated_at"],"members":ms}
    if os.getenv("HE_DESK_PRIVATE_ADAPTER")=="1":
        # Include human decisions and identities in the optimistic lock.
        context["manual"]=scalar(c,"SELECT manual_metadata FROM work_groups WHERE id=?",(gid,))
        aliases=dict(c.execute("SELECT f.work_id,f.title_aliases FROM work_fingerprints f JOIN work_group_members m ON f.work_id=m.work_id WHERE m.group_id=?",(gid,)))
        for m in ms:
            m["title_aliases"]=(parsed(aliases.get(m["work_id"]),[]) or [])[:10]
        g["locked_fields"]=sorted(parsed(context["manual"],{}) or {})
        g["description"]=scalar(c,"SELECT substr(description,1,1200) FROM work_groups WHERE id=?",(gid,))
        g["relations"]=data(c,"SELECT source_group_id,target_group_id,relation_type,is_manual FROM work_relations WHERE source_group_id=? OR target_group_id=? ORDER BY id LIMIT 40",(gid,gid))
        context["relations"]=g["relations"]
        context["fields"]={k:g[k] for k in ("title","language","year","status","tags","description")}
        context["authors"]=data(c,"SELECT aw.work_id,a.id,a.name FROM author_works aw JOIN authors a ON a.id=aw.author_id JOIN work_group_members m ON m.work_id=aw.work_id WHERE m.group_id=? ORDER BY aw.work_id,a.id",(gid,))
        context["rejections"]=data(c,"SELECT source_group_id,target_group_id FROM merge_suggestions WHERE status='rejected' AND (source_group_id=? OR target_group_id=?) UNION SELECT source_group_id,target_group_id FROM work_relations WHERE is_manual AND (source_group_id=? OR target_group_id=?) ORDER BY 1,2",(gid,)*4)
        g["authors"]=context["authors"]
        g["protected"]=context["rejections"]
    g["revision"]=member_digest(context)
    return g
def route(path,q):
    if path=="/v1/status":
        with db(MF) as c:
            finder={t:scalar(c,"SELECT count(*) FROM "+t) for t in ("works","work_groups","work_group_members","catalog_operations","merge_suggestions","agent_reviews")}
            finder["suggestions_by_status"]=data(c,"SELECT status,count(*) AS count FROM merge_suggestions GROUP BY status")
            finder["multi_edition_groups"]=scalar(c,"SELECT count(*) FROM (SELECT group_id FROM work_group_members GROUP BY group_id HAVING count(*)>1)")
        report=json.loads(REPORT.read_text())
        checks=report["checks"]
        report["checks"]={k:(v.get("count") if isinstance(v,dict) else v) for k,v in checks.items()}
        return {"version":3,"mode":"review+finder-merge-split+he-metadata","he_write_enabled":True,"checked_at_utc":datetime.now(timezone.utc).isoformat(),"he_manager":report,"mangafinder":finder}
    if path=="/v1/he/untagged":
        after=qint(q,"after",0,0,2**31-1);limit=qint(q,"limit",20,1,50)
        with db(HF) as c:
            result=data(c,"SELECT id,title,artist,media_type,source_site,source_url,page_count FROM media m WHERE id>? AND (media_type='manga' OR ?=0) AND coalesce(is_missing,0)=0 AND coalesce(duplicate_status,'unique')!='dedup_excluded' AND NOT EXISTS (SELECT 1 FROM media_tag mt WHERE mt.media_id=m.id) ORDER BY id LIMIT ?",(after,int(os.getenv("HE_DESK_PRIVATE_ADAPTER")=="1"),limit))
        for x in result:x["source_url"]=clean_url(x["source_url"])
        return {"items":result,"next_after":result[-1]["id"] if len(result)==limit else None}
    m=re.fullmatch(r"/v1/he/media/([0-9]{1,12})",path)
    if m:
        mid=numeric(m.group(1),1,2**31-1)
        with db(HF) as c:
            selected=data(c,"SELECT id,title,artist,media_type,source_site,source_url,page_count,file_size,is_missing,duplicate_status FROM media WHERE id=?",(mid,))
            if not selected:raise Reject(404,"media not found")
            v=selected[0];v["source_url"]=clean_url(v["source_url"])
            v["tags"]=data(c,"SELECT t.id,t.name,t.namespace FROM tags t JOIN media_tag mt ON mt.tag_id=t.id WHERE mt.media_id=? ORDER BY t.namespace,t.name",(mid,))
            v["stored_page_fingerprint"]=data(c,"SELECT page_count,hash_first,hash_middle,hash_last,computed_at FROM media_fingerprints WHERE media_id=?",(mid,))
        return v
    if path=="/v1/finder/groups":
        after=qint(q,"after",0,0,2**31-1);limit=qint(q,"limit",20,1,50)
        multi=q.get("multi",["0"])
        if multi not in (["0"],["1"]):raise Reject()
        with db(MF) as c:
            result=data(c,"SELECT g.id,g.title,g.updated_at,count(m.work_id) AS editions FROM work_groups g JOIN work_group_members m ON m.group_id=g.id WHERE g.id>? GROUP BY g.id "+("HAVING count(m.work_id)>1 " if multi==["1"] else "")+"ORDER BY g.id LIMIT ?",(after,limit))
        return {"items":result,"next_after":result[-1]["id"] if len(result)==limit else None}
    m=re.fullmatch(r"/v1/finder/groups/([0-9]{1,12})",path)
    if m:
        with db(MF) as c:return group_detail(c,numeric(m.group(1),1,2**31-1))
    if path=="/v1/finder/suggestions":
        after=qint(q,"after",0,0,2**31-1);limit=qint(q,"limit",20,1,50)
        status=q.get("status",["pending"])
        if len(status)!=1 or status[0] not in ("pending","deferred","rejected","accepted"):raise Reject()
        with db(MF) as c:
            result=data(c,"SELECT id,source_group_id,target_group_id,confidence,reasons,status,created_at FROM merge_suggestions WHERE status=? AND id>? ORDER BY id LIMIT ?",(status[0],after,limit))
            for x in result:
                x["reasons"]=parsed(x["reasons"],[])
                x["latest_review"]=data(c,"SELECT status,decision,confidence,relation,evidence_codes,conflict_codes,created_at FROM agent_reviews WHERE suggestion_id=? ORDER BY id DESC LIMIT 1",(x["id"],))
        return {"items":result,"next_after":result[-1]["id"] if len(result)==limit else None}
    if path=="/v1/finder/history":
        before=qint(q,"before",2**31-1,1,2**31-1);limit=qint(q,"limit",20,1,50)
        with db(MF) as c:result=data(c,"SELECT id,kind,group_ids,before_group_ids,after_group_ids,created_at,undone_at FROM catalog_operations WHERE id<? ORDER BY id DESC LIMIT ?",(before,limit))
        for x in result:
            for k in ("group_ids","before_group_ids","after_group_ids"):x[k]=parsed(x[k],[])
        return {"items":result,"next_before":result[-1]["id"] if len(result)==limit else None}
    raise Reject(404,"unknown route")
def finder_action(path,body):
    if path not in ("/v1/finder/actions/preview","/v1/finder/actions/apply"):raise Reject(404,"unknown action")
    which=path.rsplit("/",1)[-1]
    env=dict(os.environ, PYTHONPATH=os.environ.get("MF_AUDIT_API_ROOT","/opt/stacks/mangafinder/apps/api"), PYTHONDONTWRITEBYTECODE="1")
    try:
        p=subprocess.run([os.environ.get("MF_AUDIT_PYTHON","/opt/stacks/mangafinder/.venv/bin/python"),str(BASE/"finder_actions.py"),which],input=body,capture_output=True,timeout=45,env=env,cwd=BASE)
        if p.returncode or len(p.stdout)>MAX_BYTES:raise Reject(503,"worker outcome unknown; inspect history before retry")
        r=json.loads(p.stdout)
    except (ValueError,subprocess.TimeoutExpired):raise Reject(503,"worker outcome unknown; inspect history before retry")
    if not r.get("ok"):raise Reject(r.get("status",503),r.get("error","action rejected"))
    result=r["result"]
    if result.get("applied"):
        try:
            with db(MF) as c:
                operation=data(c,"SELECT id,kind,after_group_ids,undone_at FROM catalog_operations WHERE id=?",(result["operation_id"],))
                groups=[group_detail(c,i) for i in result["after_group_ids"]]
                if not operation or operation[0]["kind"]!=result["operation"] or operation[0]["undone_at"]:raise ValueError()
                ids={m["work_id"] for group in groups for m in group["members"]}
                if ids!=set(result["before_group_member_ids"])|set(result["source_or_split_member_ids"]):raise ValueError()
                result["readback"]={"operation_id":operation[0]["id"],"groups":[{"id":g["id"],"member_ids":[m["work_id"] for m in g["members"]]} for g in groups]}
        except Exception:raise Reject(503,"apply may have committed; inspect operation history before retry")
    return result
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def he_action(path,body,headers):
    action=path.rsplit("/",1)[-1]
    if path not in ("/v1/he/actions/snapshot","/v1/he/actions/preview","/v1/he/actions/apply"):
        raise Reject(404,"unknown action")
    # Fixed loopback backend, fixed routes, no user-defined URL or general proxy.
    url="http://127.0.0.1:8010/assistant/internal/dot-audit/"+action
    forwarded={"Content-Type":"application/json",**{k:headers.get(k,"") for k in ("X-Audit-Timestamp","X-Audit-Nonce","X-Audit-Signature")}}
    req=urllib.request.Request(url,data=body,headers=forwarded,method="POST")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    try:
        with opener.open(req,timeout=35) as r:
            result=r.read(MAX_BYTES+1)
            if len(result)>MAX_BYTES:raise Reject(413,"backend response too large")
            return json.loads(result)
    except urllib.error.HTTPError as e:
        try:detail=json.loads(e.read(4096)).get("detail","metadata request rejected")
        except Exception:detail="metadata request rejected"
        if not isinstance(detail,str):detail="metadata request rejected"
        raise Reject(e.code,detail)
    except Reject:raise
    except Exception:raise Reject(503,"backend outcome unknown; read snapshot before retry")
class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="AuditGateway"
    sys_version=""
    def log_message(self,*args):pass
    def setup(self):
        self.request.settimeout(10);super().setup()
    def reply(self,status,obj):
        payload=json.dumps(obj,separators=(",",":"),ensure_ascii=False).encode()
        if len(payload)>MAX_BYTES:status=413;payload=b'{"error":"response too large"}'
        self.send_response(status);self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)
    def do_GET(self):self.handle_request()
    def do_POST(self):self.handle_request()
    def do_DELETE(self):self.reply(405,{"error":"method not allowed"})
    do_PUT=do_DELETE;do_PATCH=do_DELETE
    def handle_request(self):
        try:
            if len(self.path)>512:raise Reject(414)
            if self.headers.get("Transfer-Encoding"):raise Reject(400)
            vals=self.headers.get_all("Content-Length",[])
            if len(vals)>1:raise Reject(400)
            n=vals[0] if vals else "0"
            if not re.fullmatch(r"[0-9]{1,6}",n):raise Reject(400)
            size=int(n)
            if size>16384:raise Reject(413)
            if self.command=="GET" and size:raise Reject(400)
            if self.command=="POST" and (not size or self.headers.get("Content-Type","").split(";",1)[0]!="application/json"):raise Reject(400)
            body=self.rfile.read(size)
            if len(body)!=size:raise Reject(400)
            timestamp=self.headers.get("X-Audit-Timestamp","");nonce=self.headers.get("X-Audit-Nonce","");signature=self.headers.get("X-Audit-Signature","")
            if not verify(PUB,self.command,self.path,timestamp,nonce,signature,body) or not reserve_nonce(nonce):raise Reject(401,"authentication required")
            u=urlsplit(self.path)
            if u.netloc or u.scheme or u.fragment:raise Reject()
            q=parse_qs(u.query,strict_parsing=True,max_num_fields=4)
            if self.command=="GET":self.reply(200,route(u.path,q))
            elif self.command=="POST" and not q:
                self.reply(200,he_action(u.path,body,self.headers) if u.path.startswith("/v1/he/actions/") else finder_action(u.path,body))
            else:raise Reject(405,"method not allowed")
        except Reject as e:self.reply(e.status,{"error":e.msg})
        except (ValueError,TypeError):self.reply(400,{"error":"invalid request"})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception:self.reply(503,{"error":"local service unavailable"})
class Server(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    slots=threading.BoundedSemaphore(8)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except BaseException:self.slots.release();raise
    def process_request_thread(self,*args):
        try:super().process_request_thread(*args)
        finally:self.slots.release()
if __name__=="__main__":
    Server(("127.0.0.1",int(os.environ.get("DOT_AUDIT_PORT","18761"))),Handler).serve_forever()
