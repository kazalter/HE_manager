import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import database, models
from app.routers import dot_audit

@unittest.skipUnless(shutil.which("openssl"), "openssl is required only when signed audit lane is enabled")
class DotAuditTest(unittest.TestCase):
    def test_signed_metadata_preview_apply_and_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            engine = create_engine("sqlite:///" + str(directory/"fixture.db"))
            Session = sessionmaker(bind=engine)
            database.Base.metadata.create_all(engine)
            private, public = directory/"key.pem", directory/"pub.pem"
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(private)],check=True)
            subprocess.run(["openssl","pkey","-in",str(private),"-pubout","-out",str(public)],check=True)
            sentinel = directory/"fixture.media"
            sentinel.write_bytes(b"synthetic no-media sentinel")
            with Session() as db:
                folder = models.Folder(path=str(directory))
                media = models.Media(folder=folder,title="Fixture original",artist=None,media_type="manga",relative_path="fixture.media",absolute_path=str(sentinel),is_missing=False,duplicate_status="unique")
                db.add_all([folder,media]);db.commit();mid=media.id
            app=FastAPI();app.include_router(dot_audit.router)
            client=TestClient(app)
            def call(action,p,nonce=None):
                body=json.dumps(p,separators=(",",":")).encode()
                stamp=str(int(time.time()));nonce=nonce or uuid4().hex
                msg="\n".join(("POST",f"/v1/he/actions/{action}",stamp,nonce,hashlib.sha256(body).hexdigest())).encode()
                message_path=directory/"message";message_path.write_bytes(msg)
                signature=base64.b64encode(subprocess.check_output(["openssl","pkeyutl","-sign","-rawin","-inkey",str(private),"-in",str(message_path)])).decode()
                return client.post("/assistant/internal/dot-audit/"+action,content=body,headers={"Content-Type":"application/json","X-Audit-Timestamp":stamp,"X-Audit-Nonce":nonce,"X-Audit-Signature":signature})
            with patch.dict(os.environ,{"HE_DOT_AUDIT_PUBLIC_KEY_FILE":str(public)}),patch.object(database,"SessionLocal",Session):
                self.assertEqual(client.post("/assistant/internal/dot-audit/snapshot",json={"media_id":mid}).status_code,401)
                r=call("snapshot",{"media_id":mid});self.assertEqual(r.status_code,200,r.text)
                edit={"media_id":mid,"revision":r.json()["revision"],"patch":{"artist":"Fixture Artist","title":"Fixture corrected","add_tags":[{"name":"fixture tag","namespace":"general"}]},"evidence":"Synthetic fixture metadata correction","confidence":.99}
                r=call("preview",edit);self.assertEqual(r.status_code,200,r.text);self.assertFalse(r.json()["applied"])
                with Session() as db:
                    self.assertEqual(db.get(models.Media,mid).title,"Fixture original")
                bad=dict(edit,patch={"absolute_path":"/dev/null"});self.assertEqual(call("apply",bad).status_code,422)
                self.assertEqual(call("apply",dict(edit,revision="0"*64)).status_code,409)
                nonce=uuid4().hex
                applied=call("apply",edit,nonce);self.assertEqual(applied.status_code,200,applied.text);self.assertTrue(applied.json()["applied"])
                self.assertEqual(call("apply",edit,nonce).status_code,401)
                self.assertEqual(call("apply",edit).status_code,409)
                self.assertEqual(client.delete("/assistant/internal/dot-audit/apply").status_code,405)
                with Session() as db:
                    m=db.get(models.Media,mid);self.assertEqual(m.title,"Fixture corrected");self.assertEqual(m.artist,"Fixture Artist")
                    self.assertEqual([t.name for t in m.tags],["fixture tag"])
                    self.assertEqual(m.absolute_path,str(sentinel)); self.assertEqual(len(list(db.scalars(select(models.Media.id)))),1)
                    log=db.scalars(select(dot_audit.DotAuditEntry)).one()
                    self.assertEqual(log.id,applied.json()["audit_id"])
                    self.assertEqual(json.loads(log.changes_json)["before"]["title"],"Fixture original")
                self.assertEqual(sentinel.read_bytes(),b"synthetic no-media sentinel")
            engine.dispose()
