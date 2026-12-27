#!/usr/bin/env python3
"""Single reversible catalog merge/split. No file or work/source deletion API."""
import json, re, sys, hashlib
from pathlib import Path
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from app.db.models import Work, WorkSource, WorkGroup, WorkGroupMember
from app.modules.catalog.aggregation import AggregationService
from app.modules.catalog.group_repository import WorkGroupRepository
from app.modules.catalog.operation_history import lock_catalog_write, record_operation
from gateway import db, group_detail, Reject, MF
TYPES={"catalog_identity","cover_page_agreement","inner_page_match","inner_page_conflict","canonical_work_identity","source_crossref","edition_scope","creator_title","page_count"}
def reject(msg="invalid action",status=400): raise Reject(status,msg)
def ident(x):
    if type(x) is not int or not 1<=x<=2147483647:reject()
    return x
def rev(x):
    if type(x) is not str or not re.fullmatch(r"[0-9a-f]{64}",x):reject("invalid revision")
    return x
def validate(p):
    if type(p) is not dict or p.get("operation") not in ("merge","split"):reject()
    op=p["operation"]
    fields={"operation","group_id","group_revision","evidence","confidence"}
    fields|={"other_group_id","other_group_revision"} if op=="merge" else {"work_id"}
    if set(p)!=fields:reject("unknown or missing field")
    ident(p["group_id"]);rev(p["group_revision"])
    if op=="merge":
        ident(p["other_group_id"]);rev(p["other_group_revision"])
        if p["group_id"]==p["other_group_id"]:reject("same group")
    else:ident(p["work_id"])
    confidence=p["confidence"]
    if type(confidence) not in (float,int) or not .95<=confidence<=1:reject("high confidence required")
    ev=p["evidence"]
    if type(ev) is not list or not 2<=len(ev)<=5:reject("two independent evidence signals required")
    kinds=set()
    for e in ev:
        if type(e) is not dict or set(e)!={"kind","note","work_ids"} or e["kind"] not in TYPES:reject("invalid evidence")
        if e["kind"] in kinds:reject("duplicate evidence kind")
        kinds.add(e["kind"])
        if type(e["note"]) is not str or not 12<=len(e["note"])<=400 or any(ord(c)<32 for c in e["note"]):reject("invalid evidence note")
        w=e["work_ids"]
        if type(w) is not list or not 2<=len(w)<=16 or len(set(w))!=len(w):reject("invalid evidence work IDs")
        for i in w:ident(i)
    if op=="merge" and not ({"catalog_identity","cover_page_agreement"}<=kinds or "inner_page_match" in kinds or {"canonical_work_identity","source_crossref"}<=kinds):reject("requires inner-page or authoritative cross-source evidence")
    if op=="split" and not ("inner_page_conflict" in kinds or {"edition_scope","canonical_work_identity"}<=kinds):reject("requires inner-page conflict or confirmed distinct work/scope")
    return op
def engine_for(path):
    e=create_engine("sqlite:///"+str(path),connect_args={"timeout":15})
    @event.listens_for(e,"connect")
    def fk(conn,_):
        conn.execute("PRAGMA foreign_keys=ON");conn.execute("PRAGMA busy_timeout=15000")
    return e
def preserve_rows(session):
    return (set(session.scalars(select(Work.id))),set(session.execute(select(WorkSource.id,WorkSource.work_id,WorkSource.provider,WorkSource.external_id,WorkSource.source_url)).all()))
def group_edit(p, apply, path):
    """Use the native group overrides and the same SQLite undo journal as catalog edits."""
    import os
    from app.modules.catalog.schemas import MetadataUpdate
    from app.modules.catalog.invalidation import bump_authors_for_groups

    if os.getenv("HE_DESK_PRIVATE_ADAPTER") != "1" or set(p) != {
        "operation", "group_id", "group_revision", "patch", "marker", "confidence"
    }:
        reject()
    gid = ident(p["group_id"])
    marker = p["marker"]
    if not re.fullmatch(r"desk:[0-9a-f]{32}",marker) or not .90 <= p["confidence"] <= 1:
        reject()
    patch = MetadataUpdate.model_validate(p["patch"]).model_dump(exclude_unset=True)
    if len(patch) != 1 or not patch.keys() <= {"title","language","year","description","tags"}:
        reject()
    field, value = next(iter(patch.items()))
    if value is None or (isinstance(value,str) and (not value.strip() or len(value)>1200)):
        reject()
    engine = engine_for(path)
    try:
        with Session(engine, expire_on_commit=False) as session:
            lock_catalog_write(session)
            with db(path) as c:
                current = group_detail(c,gid)
            group = WorkGroupRepository(session).get(gid)
            if not group or current["revision"] != rev(p["group_revision"]):
                reject("stale group",409)
            prior = dict(group.manual_metadata or {})
            if field in prior or getattr(group,field)==value:
                reject("fixed or unchanged",409)
            if field=="tags" and (not set(group.tags or []) < set(value) or
                len(set(value))!=len(value) or any(not v.strip() or len(v)>80 for v in value)):
                reject("only additive tags",409)
            members = sorted(x["work_id"] for x in current["members"])
            result = dict(operation="group_metadata", group_id=gid, patch=patch,
                          before_group_member_ids=members, source_or_split_member_ids=[],
                          before={field:current[field]}, applied=False)
            if not apply:
                return result
            before = preserve_rows(session)
            with record_operation(session,"group_metadata",[gid],f"Dot AI metadata / {marker}") as journal:
                group.manual_metadata = {**prior, **patch}
                AggregationService(session).recompute(group)
                bump_authors_for_groups(session,[gid],reason="manual_metadata_updated",full_reconcile=True)
                session.flush()
                if getattr(group,field)!=value or before!=preserve_rows(session):
                    reject("metadata invariant failed",409)
                journal.operation.after_group_ids=[gid]
            session.commit()
            result.update(applied=True,operation_id=journal.operation.id,after_group_ids=[gid])
            return result
    finally:
        engine.dispose()


def enforce_constraints(session, gid, other_id):
    from app.db.models import PairConstraint
    from app.modules.catalog.pair_identity import group_anchor_info, is_anchor_pair_constrained
    groups = WorkGroupRepository(session)
    left, right = groups.get(gid), groups.get(other_id)
    keys = set(session.scalars(select(PairConstraint.candidate_key).where(PairConstraint.decision=="different_work")))
    if is_anchor_pair_constrained(*group_anchor_info(left), *group_anchor_info(right), keys):
        reject("preserved separate-work decision",409)


def run(p,apply=False,path=MF):
    if isinstance(p,dict) and p.get("operation")=="group_metadata":
        return group_edit(p,apply,path)
    op=validate(p); engine=engine_for(path)
    try:
        with Session(engine,expire_on_commit=False) as s:
            lock_catalog_write(s)
            with db(path) as c:
                first=group_detail(c,p["group_id"])
                if first["revision"]!=p["group_revision"]:reject("stale group",409)
                a={m["work_id"] for m in first["members"]}
                other=None
                if op=="merge":
                    other=group_detail(c,p["other_group_id"])
                    if other["revision"]!=p["other_group_revision"]:reject("stale source group",409)
                    b={m["work_id"] for m in other["members"]}
                    if not a or not b or a&b or len(a|b)>100:reject("unsupported merge size or memberships",409)
                    if any(e["kind"]=="catalog_identity" for e in p["evidence"]):
                        import os
                        if os.getenv("HE_DESK_PRIVATE_ADAPTER")!="1":reject()
                        left,right=p["evidence"][0]["work_ids"]
                        l=next(x for x in first["members"] if x["work_id"]==left)
                        r=next(x for x in other["members"] if x["work_id"]==right)
                        if not l["cover_hash"] or l["cover_hash"]!=r["cover_hash"] or not l["page_count"] or l["page_count"]!=r["page_count"]:
                            reject("changed edition anchors",409)
                    enforce_constraints(s,p["group_id"],p["other_group_id"])
                    eligible=a|b
                else:
                    if p["work_id"] not in a or len(a)<2:reject("invalid split member",409)
                    b={p["work_id"]};eligible=a
            for e in p["evidence"]:
                w=set(e["work_ids"])
                if not w<=eligible:reject("evidence IDs outside affected groups")
                if op=="merge" and not(w&a and w&b):reject("evidence must compare both groups")
                if op=="split" and not(w&b and w&(a-b)):reject("evidence must compare split member and retained member")
            result={"operation":op,"group_id":p["group_id"],"before_group_member_ids":sorted(a),"source_or_split_member_ids":sorted(b),"confidence":p["confidence"],"applied":False}
            if not apply:return result
            repo=WorkGroupRepository(s);first_db=repo.get(p["group_id"])
            if first_db is None:reject("group removed",409)
            if {m.work_id for m in first_db.members}!=a:reject("membership changed",409)
            before=preserve_rows(s)
            note="; ".join(x["kind"]+": "+x["note"] for x in p["evidence"])
            digest=hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:16]
            summary="Dot AI "+op+" / "+digest+" / "+note
            if op=="merge":
                second_db=repo.get(p["other_group_id"])
                if second_db is None or {m.work_id for m in second_db.members}!=b:reject("source group changed",409)
                with record_operation(s,"merge",[first_db.id,second_db.id],summary) as j:
                    final=AggregationService(s).merge_groups(first_db,second_db)
                    s.flush()
                    if {m.work_id for m in final.members}!=a|b:reject("membership invariant failed",409)
                    j.operation.after_group_ids=[final.id]
                    after_ids=[final.id]
            else:
                with record_operation(s,"split",[first_db.id],summary) as j:
                    new=AggregationService(s).split_member(first_db,p["work_id"]);s.flush()
                    if {m.work_id for m in first_db.members}!=a-b or {m.work_id for m in new.members}!=b:reject("membership invariant failed",409)
                    j.operation.group_ids=[first_db.id,new.id];j.operation.after_group_ids=[first_db.id,new.id]
                    after_ids=[first_db.id,new.id]
            if preserve_rows(s)!=before:reject("original works or sources changed; rolled back",409)
            oid=j.operation.id
            s.commit()
            result.update({"applied":True,"operation_id":oid,"after_group_ids":after_ids,"original_records_preserved":True})
            return result
    finally:engine.dispose()
def undo(p,path=MF):
    from app.modules.catalog.operation_history import undo_operation
    from app.db.models import CatalogOperation
    if set(p)!={"operation_id","revisions","marker"} or not re.fullmatch("desk:[0-9a-f]{32}",p["marker"]):reject()
    engine=engine_for(path)
    try:
        with Session(engine) as s:
            lock_catalog_write(s)
            op=s.get(CatalogOperation,ident(p["operation_id"]))
            if not op or op.undone_at or p["marker"] not in op.summary or op.kind not in ("merge","split","group_metadata"):reject("stale operation",409)
            with db(path) as c:
                if {str(i):group_detail(c,i)["revision"] for i in op.after_group_ids}!=p["revisions"]:reject("changed group",409)
            before=preserve_rows(s)
            undo_operation(s,op.id)
            s.flush()
            if before!=preserve_rows(s):reject("unsafe undo",409)
            s.commit()
            return {"undone":True}
    finally:engine.dispose()

if __name__=="__main__":
    try:
        if len(sys.argv)!=2 or sys.argv[1] not in ("preview","apply","undo"):reject()
        payload=json.loads(sys.stdin.buffer.read(16385))
        print(json.dumps({"ok":True,"result":undo(payload) if sys.argv[1]=="undo" else run(payload,sys.argv[1]=="apply")}))
    except Reject as e:
        print(json.dumps({"ok":False,"status":e.status,"error":e.msg}))
    except (ValueError,TypeError,LookupError):
        print(json.dumps({"ok":False,"status":409,"error":"validation or catalog conflict"}))
    except Exception:
        print(json.dumps({"ok":False,"status":503,"error":"worker operation failed; read back before retry"}))
