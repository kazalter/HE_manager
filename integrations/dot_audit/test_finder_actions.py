"""Integration fixture. Requires MangaFinder app package on PYTHONPATH."""
from pathlib import Path
import tempfile
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.base import Base
from app.db.models import Work, WorkSource, WorkFingerprint, WorkGroup, WorkGroupMember
from app.modules.catalog.operation_history import undo_operation
from finder_actions import engine_for, run
from gateway import db, group_detail, Reject

def test_fixture():
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"fixture.db"; engine=engine_for(p);Base.metadata.create_all(engine)
        with Session(engine,expire_on_commit=False) as session:
            w1=Work(title="Synthetic work",tags=[]);w2=Work(title="Synthetic translation",tags=[])
            g1=WorkGroup(title="Synthetic work",tags=[],manual_metadata={})
            g2=WorkGroup(title="Synthetic translation",tags=[],manual_metadata={})
            session.add_all([w1,w2,g1,g2,WorkGroupMember(group=g1,work=w1),WorkGroupMember(group=g2,work=w2),
                WorkFingerprint(work=w1,normalized_title="synthetic"),WorkFingerprint(work=w2,normalized_title="synthetic"),
                WorkSource(work=w1,provider="test",external_id="1",source_url="https://example.test/1"),
                WorkSource(work=w2,provider="test",external_id="2",source_url="https://example.test/2")])
            session.commit()
            a,b,i,j=g1.id,g2.id,w1.id,w2.id
        with db(p) as c:
            rev1,rev2=group_detail(c,a)["revision"],group_detail(c,b)["revision"]
        ev=[{"kind":"inner_page_match","note":"Synthetic fixture matching middle page","work_ids":[i,j]},
            {"kind":"creator_title","note":"Synthetic fixture same original title","work_ids":[i,j]}]
        payload={"operation":"merge","group_id":a,"group_revision":rev1,"other_group_id":b,"other_group_revision":rev2,"evidence":ev,"confidence":.99}
        assert not run(payload,path=p)["applied"]
        try:run(dict(payload,group_revision="0"*64),True,p);raise AssertionError("stale accepted")
        except Reject as ex:assert ex.status==409
        assert run(payload,True,p)["original_records_preserved"]
        with db(p) as c:current=group_detail(c,a);assert len(current["members"])==2
        split={"operation":"split","group_id":a,"group_revision":current["revision"],"work_id":j,
            "evidence":[{"kind":"inner_page_conflict","note":"Synthetic fixture distinct middle page","work_ids":[i,j]},
                {"kind":"edition_scope","note":"Synthetic fixture separate chapter","work_ids":[i,j]}],"confidence":.99}
        assert not run(split,path=p)["applied"]
        applied=run(split,True,p);assert applied["original_records_preserved"]
        with Session(engine) as session:
            undo_operation(session,applied["operation_id"]);session.commit()
            assert len(list(session.scalars(select(Work.id))))==2
            assert len(list(session.scalars(select(WorkSource.id))))==2
        with db(p) as c:assert len(group_detail(c,a)["members"])==2
        engine.dispose()
if __name__=="__main__":
    test_fixture()
    print("isolated merge/split/undo + stale rejection passed")
