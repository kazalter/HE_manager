"""Read-only chat tools and separate administrator approvals."""
import json
import unittest
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from app import models
from app.assistant import identity, internal_app, schemas, tool_catalog
from app.assistant.models import AssistantRun, AssistantAudit, AssistantProposal
from app.routers import assistant
from tests.assistant_fixtures import assistant_fixture, business_snapshot


class RoutinePermissionTests(unittest.TestCase):
    def setUp(self):
        self.f = assistant_fixture(self)
        app = FastAPI()
        app.include_router(assistant.router)

        def db():
            with self.f.factory() as local:
                yield local

        app.dependency_overrides[assistant.get_db] = db
        internal_app.app.dependency_overrides[internal_app.get_db] = db
        self.addCleanup(internal_app.app.dependency_overrides.clear)
        self.public = TestClient(app)
        self.private = TestClient(internal_app.app)
        self.addCleanup(self.public.close)
        self.addCleanup(self.private.close)

    def new_turn(self):
        old = self.f.db.get(AssistantRun, self.f.rid)
        old.status = 'completed'
        old.executor_exited_at = datetime.utcnow()
        old.deadline_at = datetime.utcnow() - timedelta(days=15)
        rid = str(uuid4())
        self.f.db.add(AssistantRun(id=rid, user_id=1, session_id=self.f.sid,
            client_request_id=str(uuid4()), input_hash='new', status='running', api_key_generation=1,
            deadline_at=datetime.utcnow() + timedelta(seconds=900)))
        self.f.db.commit()
        return rid

    def manage(self, operation, token=None):
        return self.public.post('/assistant/internal/manage-library', json={
            'context': self.f.context.model_dump(mode='json'), 'args': {'operation': operation}},
            headers={'Authorization': 'Bearer ' + (token or self.f.token)})

    def test_repeated_reads_with_fifteen_day_old_context_bind_to_current_run(self):
        rid = self.new_turn()
        before = business_snapshot(self.f.engine)
        for _ in range(5):
            response = self.private.post('/tools/search_media', json={
                'context': self.f.context.model_dump(mode='json'),
                'args': {'media_type': 'manga', 'view_status': 'unviewed', 'limit': 5}},
                headers={'Authorization': 'Bearer ' + self.f.token})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['context']['run_id'], rid)
            self.assertEqual(response.json()['result']['items'][0]['id'], 1)
        self.f.db.expire_all()
        self.assertEqual(self.f.db.get(AssistantRun, self.f.rid).tool_results_json, '[]')
        self.assertEqual(len(json.loads(self.f.db.get(AssistantRun, rid).tool_results_json)), 5)
        self.assertEqual(business_snapshot(self.f.engine), before)

    def test_no_current_executor_and_stopped_session_do_not_revive_reads(self):
        rid = self.new_turn()
        row = self.f.db.get(AssistantRun, rid)
        row.stop_requested_at = datetime.utcnow()
        self.f.db.commit()
        with self.assertRaises(HTTPException):
            identity.current_read_context(self.f.db, self.f.principal, self.f.context)

    def test_foreign_session_or_identity_cannot_rebind(self):
        self.new_turn()
        for context in (schemas.ToolContext(session_id=uuid4(), run_id=self.f.rid),
                        schemas.ToolContext(session_id=self.f.sid, run_id=uuid4())):
            with self.assertRaises(HTTPException):
                identity.current_read_context(self.f.db, self.f.principal, context)
        foreign = schemas.ToolPrincipal(user_id=2, profile_name='he-user-2')
        with self.assertRaises(HTTPException):
            identity.current_read_context(self.f.db, foreign, self.f.context)

    def test_no_direct_action_route_or_tool(self):
        before = business_snapshot(self.f.engine)
        self.assertEqual(set(tool_catalog.TOOL_CATALOG),
                         tool_catalog.READ_TOOLS | tool_catalog.PROPOSAL_TOOLS)
        for kind in ('media_update', 'media_batch_update', 'tag_rename', 'scan',
                     'maintenance', 'tag_merge', 'file_move', 'delete_media'):
            self.assertEqual(self.manage({'kind': kind}).status_code, 404)
        response = self.private.post('/tools/manage_library', json={
            'context': self.f.context.model_dump(mode='json'),
            'args': {'operation': {'kind': 'media_update', 'media_id': 1, 'patch': {'rating': 5}}}},
            headers={'Authorization': 'Bearer ' + self.f.token})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.f.db.query(AssistantProposal).count(), 0)
        self.assertEqual(business_snapshot(self.f.engine), before)

    def propose(self):
        return self.private.post('/tools/propose_media_update', json={
            'context': self.f.context.model_dump(mode='json'),
            'args': {'media_id': 1, 'patch': {'rating': 5}}},
            headers={'Authorization': 'Bearer ' + self.f.token})

    def test_tool_token_cannot_confirm_and_rejected_change_stays_unapplied(self):
        before = business_snapshot(self.f.engine)
        response = self.propose()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()['result']
        self.assertEqual(result['state'], 'pending')
        path = '/assistant/proposals/' + result['id']
        body = {'payload_hash': self.f.db.get(AssistantProposal, result['id']).normalized_payload_hash}
        denied = self.public.post(path + '/confirm', json=body,
                                  headers={'Authorization': 'Bearer ' + self.f.token})
        self.assertIn(denied.status_code, (401, 403), denied.text)
        self.assertEqual(business_snapshot(self.f.engine), before)
        admin = self.f.db.get(models.User, 1)
        self.public.app.dependency_overrides[assistant.auth.require_admin] = lambda: admin
        self.assertEqual(self.public.post(path + '/reject').json()['state'], 'rejected')
        self.assertEqual(self.public.post(path + '/confirm', json=body).status_code, 409)
        self.assertEqual(business_snapshot(self.f.engine), before)

    def test_only_separate_admin_confirmation_applies_once(self):
        result = self.propose().json()['result']
        self.f.db.expire_all()
        self.assertEqual(self.f.db.get(models.Media, 1).rating, 4)
        admin = self.f.db.get(models.User, 1)
        self.public.app.dependency_overrides[assistant.auth.require_admin] = lambda: admin
        for _ in range(2):
            response = self.public.post('/assistant/proposals/' + result['id'] + '/confirm',
                                        json={'payload_hash': self.f.db.get(AssistantProposal, result['id']).normalized_payload_hash})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['state'], 'applied')
        self.f.db.expire_all()
        self.assertEqual(self.f.db.get(models.Media, 1).rating, 5)
        self.assertEqual(self.f.db.query(AssistantAudit).count(), 1)

    def test_stale_proposal_is_not_rebound_to_a_new_run(self):
        self.new_turn()
        self.assertEqual(self.propose().status_code, 409)
        self.assertEqual(self.f.db.query(AssistantProposal).count(), 0)

    def test_sql_read_through_authenticated_tool_never_changes_business_data(self):
        before = business_snapshot(self.f.engine)
        for sql, ok in (("SELECT count(*) FROM media", True),
                        ("SELECT * FROM users", False),
                        ("UPDATE media SET rating=1", False)):
            response = self.private.post('/tools/query_sql', json={
                'context': self.f.context.model_dump(mode='json'), 'args': {'sql': sql}},
                headers={'Authorization': 'Bearer ' + self.f.token})
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()['result']
            self.assertEqual(bool(result['rows']), ok, result)
            self.assertEqual(bool(result['error']), not ok, result)
        self.assertEqual(business_snapshot(self.f.engine), before)
