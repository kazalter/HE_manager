# HE Manager / MangaFinder independent AI audit

Opt-in personal maintenance, **no media deletion, moving, or arbitrary filesystem/SQL/HTTP proxy**.
The HE Manager interactive assistant's approval policy is unchanged. The new
independent lane has only signed, typed media metadata actions and its own
atomic `dot_audit_entries` receipts. MangaFinder actions use its native
catalog lock, aggregation and reversible history. Source works/editions and
source rows must remain unchanged or the transaction rolls back.

## Deployment

- Linux host: install OpenSSL (Ed25519 support) and Python 3.10+; the
  MangaFinder action worker uses the deployed MangaFinder API Python
  environment and source revision. Keep the deployed source matched to the
  running image and rerun tests after upgrades.
- Keep `gateway.py`, `finder_actions.py` in a private service directory, and
  `local_report.py` in a private report directory. Set permissions 0700.
  Defaults assume the two Docker stack paths under `/opt/stacks`.
  Optional env: `HE_AUDIT_DB`, `MF_AUDIT_DB`, `MF_AUDIT_API_ROOT`,
  `MF_AUDIT_PYTHON`, `DOT_AUDIT_STATE_DIR`, `DOT_AUDIT_REPORT`,
  `HE_AUDIT_REPORT_DIR`, `DOT_AUDIT_PORT`. HE's local HTTP backend is fixed
  at loopback port 8010; expose only the gateway, never the applications,
  DB or files through this service.
- Generate Ed25519 keypair on the authorized client: `openssl genpkey -algorithm ED25519 -out signer.pem`;
  `chmod 600 signer.pem`; `openssl pkey -in signer.pem -pubout -out client-public.pem`.
  Copy only the public key to gateway state dir and to the HE Manager
  container's `/data/dot-audit/client-public.pem` (or configure
  `HE_DOT_AUDIT_PUBLIC_KEY_FILE`). Without that file, HE's dedicated lane
  rejects requests. Never put keys, user metadata, reports, keys' fingerprints,
  endpoint credentials or private device DNS in Git.
- Rebuild existing HE backend image, take verified SQLite online backup,
  ensure no active scans/file operations/assistant runs, then recreate only
  backend with existing Compose configuration. Backend startup creates the
  additive audit table. Normal auth and interactive proposal routes unchanged.
  Keep previous tagged image for rollback; do not restore a whole DB merely
  to undo one metadata edit.
- Example user services/timer are in this folder. Install files under
  `~/.config/systemd/user`, adapt paths, enable linger if desired.
  Gateway binds to 127.0.0.1 and verifies signatures, body digest, timestamp,
  and one-time nonce. Only after unsigned local requests fail closed, arrange
  approved HTTPS ingress with valid TLS and recheck signed/unsigned access
  from a separate network. Limit network access to this dedicated service;
  not raw storage, SSH, admin UI, or database.

## Use

Set `DOT_AUDIT_URL` to private approved HTTPS origin, and
`DOT_AUDIT_PRIVATE_KEY` to the local client key. Example:
`python3 client.py GET /v1/status`.

Read: `/v1/he/untagged?after=0&limit=20`, `/v1/he/media/{id}`,
`/v1/finder/groups?after=0&limit=20&multi=1`, `/v1/finder/groups/{id}`,
`/v1/finder/suggestions?status=pending&after=0&limit=20`, `/v1/finder/history?before=2147483647&limit=20`.
Responses include bounded database records and source links, never original
media or arbitrary URLs supplied by the caller. Source sites may require
separate authorized access: report unavailable inner pages rather than
inventing a match. Stored cover hash alone is insufficient.

HE write: POST `/v1/he/actions/snapshot` with `{"media_id":123}` gives a
revision. POST `/v1/he/actions/preview` and then `/v1/he/actions/apply`
with `media_id`, current `revision`, `confidence` >= 0.90, evidence text
and `patch` containing only title, artist, source_url, add_tags, remove_tag_ids.
For example `{"media_id":123,"revision":"<current 64 hex>","confidence":0.99,
"evidence":"Verified authoritative title and author","patch":{"add_tags":[{"name":"example","namespace":"general"}]}}`.
The live revision includes file identity and all tags. There is no media
delete or file operation, or global irreversible tag merge endpoint. Successful
write returns audit_id and before/after; re-read the snapshot to verify.
Treat unsafe old source URL as protected.

MangaFinder write: POST `/v1/finder/actions/preview` and then
`/v1/finder/actions/apply` with operation merge/split, group_id,
group_revision, confidence >= .95, and evidence list. Merge also needs
other_group_id and other_group_revision; split needs work_id. Each evidence
item has kind, note and work_ids spanning the proposed comparison. Allowed
kinds: inner_page_match, inner_page_conflict, canonical_work_identity,
source_crossref, edition_scope, creator_title, page_count. Merge requires
inner page agreement, or authoritative work identity + cross-source
reference; split requires actual inner page conflict or edition scope +
distinct canonical identity. At least two independent actual signals.
Preview is non-mutating; if version changed, obtain fresh evidence and
snapshot. Never apply with test/placeholder evidence. Confirm returned
operation_id/readback and inspect native catalog operation history to undo
if needed. If a request times out, read back history/snapshot before any
retry, because it might have committed.

For nightly AI audit, use paginated queues; save reviewed IDs/revisions
and historical cursor, check new candidates and prior multi-edition
groups. Prioritize actual inner pages or reliable source identity; merely
a matching cover/name, shared author, translation or similar page count
is not proof. Distinguish series, sequential chapters and collections
from alternate editions of a single work. HE rule-based daily report is
only candidate extraction, not automated semantic classification.

## Tests

HE backend: `python -m unittest discover -s backend/tests -p test_dot_audit.py`
with backend app on PYTHONPATH, dependencies and OpenSSL available. The
test uses an isolated fixture DB, signed snapshot/preview/apply, stale and
replay rejection, blocked path writes, and unchanged media sentinel.
MangaFinder: use its API environment and
`PYTHONPATH=/path/to/mangafinder/apps/api python integrations/dot_audit/test_finder_actions.py`.
This temp-DB fixture checks preview, stale rejection, merge, split, undo,
and original work/source preservation (no real library write). Also rerun
MangaFinder's native test_operation_history.py.

Stop gateway with `systemctl --user stop he-manga-audit-gateway.service`.
Stop and disable Funnel/ingress separately. Revoke client public key from
gateway and HE backend data to deny access. Disable local report timer
independently; do not remove existing audit receipts or library records.
