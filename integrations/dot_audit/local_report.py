#!/usr/bin/env python3
"""Metadata-only HE Manager audit. No media file opens, DB changes or deletes."""
import sqlite3, json, os, tempfile, unicodedata, shutil
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
DB = Path(os.environ.get("HE_AUDIT_DB","/opt/stacks/he-manager/data/library.db"))
OUT = Path(os.environ.get("HE_AUDIT_REPORT_DIR",str(Path.home()/".local/share/he-manager-dot-audit/reports")))
now = datetime.now(timezone.utc)
c = sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True, timeout=10)
c.execute("PRAGMA query_only=ON")
c.execute("BEGIN")
def count(query, args=()):
    return c.execute(query, args).fetchone()[0]
def rows(query, args=()):
    return [list(x) for x in c.execute(query, args)]
visible = "COALESCE(duplicate_status,'unique') != 'dedup_excluded' AND COALESCE(is_missing,0)=0"
result = {"schema_version":1, "checked_at_utc": now.isoformat(), "mode":"metadata-only, read-only", "media_records_total":count("SELECT count(*) FROM media"),
          "visible_present_records":count("SELECT count(*) FROM media WHERE "+visible),
          "missing_flagged_records":count("SELECT count(*) FROM media WHERE is_missing=1"),
          "hidden_duplicate_records":count("SELECT count(*) FROM media WHERE duplicate_status='dedup_excluded'"),
          "by_type":rows("SELECT coalesce(media_type,'unknown'), count(*) FROM media WHERE "+visible+" GROUP BY media_type ORDER BY media_type"),
          "tag_records":count("SELECT count(*) FROM tags"), "checks":{}, "disk":{}}
checks = {
 "untagged_visible_records": "SELECT m.id FROM media m WHERE "+visible+" AND NOT EXISTS (SELECT 1 FROM media_tag t WHERE t.media_id=m.id)",
 "blank_title": "SELECT id FROM media WHERE "+visible+" AND trim(coalesce(title,''))=''",
 "manga_artist_missing_candidate": "SELECT id FROM media WHERE "+visible+" AND media_type='manga' AND trim(coalesce(artist,''))=''",
 "cover_reference_missing_candidate": "SELECT id FROM media WHERE "+visible+" AND media_type IN ('manga','video','image') AND trim(coalesce(cover_path,''))=''",
 "external_source_url_missing_candidate": "SELECT id FROM media WHERE "+visible+" AND trim(coalesce(source_site,'')) NOT IN ('','local') AND trim(coalesce(source_url,''))=''",
 "orphan_tag_association": "SELECT mt.media_id FROM media_tag mt LEFT JOIN media m ON m.id=mt.media_id LEFT JOIN tags t ON t.id=mt.tag_id WHERE m.id IS NULL OR t.id IS NULL",
 "unused_tag": "SELECT t.id FROM tags t WHERE NOT EXISTS (SELECT 1 FROM media_tag mt WHERE mt.tag_id=t.id)",
 "blank_tag": "SELECT id FROM tags WHERE trim(coalesce(name,''))=''",
}
for name, sql in checks.items():
    candidate_count=count("SELECT count(*) FROM ("+sql+")")
    result["checks"][name]={"count":candidate_count, "sample_ids":[x[0] for x in rows(sql+" ORDER BY 1 LIMIT 50")]}
groups=defaultdict(list)
for tag_id, name, ns in c.execute("SELECT id,name,namespace FROM tags"):
    if not name: continue
    key=(ns, " ".join(unicodedata.normalize("NFKC",name).casefold().split()))
    groups[key].append(tag_id)
duplicate_groups=[v for v in groups.values() if len(v)>1]
result["checks"]["possible_duplicate_tag_groups"]={"count":len(duplicate_groups),"sample_tag_id_groups":duplicate_groups[:50]}
result["checks"]["pending_duplicate_candidates_by_level"]=rows("SELECT coalesce(level,'unknown'),count(*) FROM duplicate_candidates WHERE status='pending' GROUP BY level")
result["checks"]["background_failed_last_24h_by_kind"]=rows("SELECT kind,count(*) FROM background_jobs WHERE status IN ('failed','error') AND julianday(updated_at)>=julianday('now','-1 day') GROUP BY kind")
result["checks"]["folder_status_by_state"]=rows("SELECT status,count(*) FROM folders GROUP BY status")
c.rollback(); c.close()
for path in ("/opt/stacks/he-manager/data","/mnt/ssd","/mnt/heaux"):
    if Path(path).exists():
        usage=shutil.disk_usage(path)
        result["disk"][path]={"total_bytes":usage.total,"free_bytes":usage.free,"used_percent":round(100*(usage.total-usage.free)/usage.total,1)}
result["notes"]=["Counts are database records; no file integrity check or content classification was attempted.","Missing artist, cover reference and external source URL are candidates, not confirmed errors.","No metadata or media was changed."]
OUT.mkdir(parents=True,exist_ok=True)
with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=OUT,prefix=".latest-",delete=False) as f:
    json.dump(result,f,ensure_ascii=False,indent=2); f.write("\n"); temp=f.name
os.replace(temp,OUT/"latest.json")
print(json.dumps({k:v for k,v in result.items() if k!="checks"}))
print(json.dumps({k:(v.get("count") if isinstance(v,dict) else v) for k,v in result["checks"].items()}))
