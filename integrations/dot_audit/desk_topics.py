"""Fixed, paginated projections of semantic decisions. No private paths or raw model dumps."""

import gateway as g

HE = {
    "external_favorite": """SELECT id,source_type,title,category_name,va_names FROM external_favorite_items""",
    "creator_post": """SELECT id,service,title,creator_name,observed_at FROM pawchive_posts""",
    "import_post": """SELECT id,author_screen_name,author_name,posted_at,media_count,status,substr(full_text,1,400) excerpt FROM x_posts""",
    "import_item": """SELECT rowid id,media_type,media_index,status,author_name,post_created_at FROM x_import_items""",
    "sync_result": """SELECT id,source_type,action,status,synced_count,downloaded_count,failed_count,finished_at FROM auto_sync_logs""",
    "he_job": """SELECT rowid id,kind,status,created_at,finished_at FROM background_jobs""",
    "manga": """SELECT m.id,m.title,m.artist,m.page_count,m.source_site,m.duplicate_status,
m.cover_path IS NOT NULL has_cover,p.confidence,p.updated_at metadata_updated,
a.updated_at profile_updated,c.page_count indexed_pages,c.revision chapters_revision,
(SELECT group_concat(t.namespace||'/'||t.name,'|') FROM media_tag mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id=m.id) tags
FROM media m LEFT JOIN manga_metadata_profiles p ON p.media_id=m.id
LEFT JOIN manga_ai_profiles a ON a.media_id=m.id LEFT JOIN manga_chapter_indexes c ON c.media_id=m.id
WHERE m.media_type='manga' AND m.is_missing=0 AND m.duplicate_status!='dedup_excluded'""",
    "other_media": """SELECT m.id,m.media_type,m.title,m.artist,m.source_site,m.width,m.height,m.duration,
m.duplicate_status,m.cover_path IS NOT NULL has_cover,
(SELECT group_concat(t.namespace||'/'||t.name,'|') FROM media_tag mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id=m.id) tags,
(SELECT x.author_screen_name FROM x_media_items i JOIN x_posts x ON x.id=i.post_id WHERE i.library_media_id=m.id LIMIT 1) source_author
FROM media m WHERE m.media_type!='manga' AND m.is_missing=0 AND m.duplicate_status!='dedup_excluded'""",
    "unavailable_media": """SELECT id,media_type,title,artist,page_count,source_site,is_missing,duplicate_status
FROM media WHERE is_missing=1 OR duplicate_status='dedup_excluded'""",
    "comic_pairs": """SELECT d.id,d.existing_media_id left_id,d.candidate_media_id right_id,d.status,d.level,d.similarity,
a.title left_title,b.title right_title,a.duplicate_status left_state,b.duplicate_status right_state
FROM duplicate_candidates d JOIN media a ON a.id=d.existing_media_id JOIN media b ON b.id=d.candidate_media_id
WHERE a.media_type='manga' OR b.media_type='manga'""",
    "other_pairs": """SELECT d.id,d.existing_media_id left_id,d.candidate_media_id right_id,d.status,d.level,d.similarity,
a.media_type,a.duplicate_status left_state,b.duplicate_status right_state
FROM duplicate_candidates d JOIN media a ON a.id=d.existing_media_id JOIN media b ON b.id=d.candidate_media_id
WHERE a.media_type!='manga' AND b.media_type!='manga'""",
    "tag_identity": """SELECT t.id,t.name,t.namespace,coalesce(u.n,0) uses FROM tags t LEFT JOIN (SELECT tag_id,count(*) n FROM media_tag GROUP BY tag_id) u ON u.tag_id=t.id""",
    "chapters": """SELECT c.media_id id,c.page_count,c.revision chapter_revision,substr(c.chapters_json,1,1600) chapter_index FROM manga_chapter_indexes c""",
    "volumes": """SELECT v.rowid id,s.title series,v.title,v.media_id,v.position FROM wnacg_volumes v JOIN wnacg_series s ON s.aid=v.series_aid""",
}

MF = {
    "catalog_event": """SELECT id,author_id,group_id,work_id,provider,event_type,title,state,created_at FROM catalog_events""",
    "finder_job": """SELECT id,kind,status,attempts,finished_at FROM jobs WHERE status!='SUCCEEDED'""",
    "provider_scan": """SELECT id,discovery_run_id,provider,status,found_count,new_count,updated_count,excluded_count,
scan_mode,pages_covered,total_pages_hint,reached_end,budget_truncated,finished_at FROM provider_scan_runs""",
    "post_processing": """SELECT post_id id,status,ocr_status,backfill_only,updated_at FROM social_post_processing""",
    "archive_asset": """SELECT a.id,a.post_id,a.media_index,a.width,a.height,a.status,a.importance,a.pinned,a.content_hash
FROM social_media_assets a JOIN social_posts p ON p.id=a.post_id JOIN social_accounts c ON c.id=p.account_id WHERE c.status='confirmed'""",
    "activity_source": """SELECT rowid id,activity_id,post_id,relation FROM activity_item_posts""",
    "event_dates": """SELECT rowid id,code,name,aliases,starts_at,ends_at,venue,timezone FROM events""",
    "operation": """SELECT id,kind,group_ids,before_group_ids,after_group_ids,created_at,undone_at FROM catalog_operations""",
    "edition": """SELECT w.id,w.title,w.language,w.year,w.status,w.updated_at,
w.cover_url IS NOT NULL has_cover,f.page_count,f.variant_labels,f.cover_failure_count,
m.group_id,m.confidence,m.match_method,m.is_manual,
(SELECT group_concat(author_id) FROM author_works WHERE work_id=w.id) authors
FROM works w LEFT JOIN work_group_members m ON m.work_id=w.id LEFT JOIN work_fingerprints f ON f.work_id=w.id""",
    "source_match": """SELECT s.id,s.work_id,s.provider,s.detail_failure_count,s.source_updated_at,
json_extract(s.raw_metadata,'$.author_match') author_match,w.title
FROM work_sources s JOIN works w ON w.id=s.work_id""",
    "catalog_group": """SELECT id,title,language,year,substr(tags,1,900) tags,length(description) description_length,
cover_url IS NOT NULL has_cover,updated_at FROM work_groups""",
    "model_merge": """SELECT id,suggestion_id,model,status,decision,confidence,relation,canonical_title,
substr(rationale,1,600) reason,json_extract(input_snapshot,'$.left.group_id') left_group_id,
json_extract(input_snapshot,'$.right.group_id') right_group_id,created_at FROM agent_reviews""",
    "merge_queue": """SELECT id,source_group_id,target_group_id,confidence,status,substr(reasons,1,600) reasons FROM merge_suggestions""",
    "constraints": """SELECT p.id,p.origin,p.decision,p.review_id,r.suggestion_id,
json_extract(r.input_snapshot,'$.left.group_id') left_group_id,json_extract(r.input_snapshot,'$.right.group_id') right_group_id
FROM pair_constraints p LEFT JOIN agent_reviews r ON r.id=coalesce(p.review_id,(SELECT max(a.id) FROM agent_reviews a WHERE a.candidate_key=p.candidate_key))""",
    "relations": """SELECT id,source_group_id,target_group_id,relation_type,is_manual FROM work_relations""",
    "series": """SELECT m.rowid id,s.id series_id,s.title,m.group_id,m.volume_number,m.label,m.confidence,m.is_manual FROM series_members m JOIN series s ON m.series_id=s.id""",
    "author": """SELECT id,name,aliases,circle_names,provider_query_names FROM authors""",
    "identities": """SELECT id,author_id,provider,normalized_query,resolved_name,rule_version,expires_at FROM provider_author_identities""",
    "aliases": """SELECT id,author_id,provider,name FROM author_identity_suggestions""",
    "exclusions": """SELECT id,author_id,provider,title,substr(reason,1,500) reason FROM author_work_exclusions""",
    "social_account": """SELECT id,author_id,platform,handle,display_name,account_type,status,match_score FROM social_accounts""",
    "post": """SELECT p.id,p.post_type,p.posted_at,p.availability_status,p.content_hash,a.author_id,s.id signal_id,s.status,
s.planned_release_id,substr(p.text,1,240) excerpt FROM social_posts p JOIN social_accounts a ON a.id=p.account_id
LEFT JOIN release_signals s ON s.primary_post_id=p.id WHERE a.status='confirmed'""",
    "signal": """SELECT id,author_id,primary_post_id,kind,title,release_date,event_code,booth,confidence,status,
planned_release_id,linked_group_id,reviewed_by,updated_at FROM release_signals""",
    "social_model": """SELECT id,post_id,signal_id,status,model,json_extract(verdict,'$.kind') kind,
json_extract(verdict,'$.has_new_work') has_new_work,substr(json_extract(verdict,'$.rationale'),1,600) reason FROM social_agent_reviews WHERE prompt_version!='dot-vision-v1'""",
    "release_plan": """SELECT id,author_id,title,status,release_date,event_code,booth,linked_group_id,suggested_group_id,
(SELECT group_concat(primary_post_id) FROM release_signals WHERE planned_release_id=p.id) posts,updated_at FROM planned_releases p""",
    "activity": """SELECT id,author_id,primary_post_id,category,headline,substr(summary,1,600) summary,importance,confidence FROM activity_items""",
    "digest": """SELECT id,author_id,period_type,period_start,period_end,substr(summary,1,900) summary,substr(highlights,1,600) highlights,
substr(uncertainties,1,400) uncertainties,substr(evidence_post_ids,1,800) post_ids,generated_by,model FROM author_digests""",
    "discovery": """SELECT id,author_id,status,found_count,new_count,updated_count,excluded_count,finished_at FROM discovery_runs""",
    "link_repair": """SELECT event_id id,work_id,previous_group,repaired_group,through_operation FROM discovery_link_repairs""",
}


def scan(topic, after, limit):
    if topic not in HE and topic not in MF:
        raise g.Reject(404)
    with g.db(g.HF if topic in HE else g.MF) as c:
        sql = " FROM (" + (HE.get(topic) or MF[topic]) + ")"
        c.execute("BEGIN")
        count = c.execute("SELECT count(*)" + sql).fetchone()[0]
        recent = []
        if (
            topic
            in {
                "manga",
                "other_media",
                "comic_pairs",
                "edition",
                "source_match",
                "catalog_group",
                "model_merge",
                "merge_queue",
                "post",
                "signal",
                "release_plan",
                "activity",
                "catalog_event",
                "social_model",
                "operation",
                "external_favorite",
                "author",
                "aliases",
                "exclusions",
                "digest",
                "he_job",
                "finder_job",
                "sync_result",
            }
            and count > limit
        ):
            recent = g.data(c, "SELECT *" + sql + " ORDER BY id DESC LIMIT 12")
        rows = g.data(
            c, "SELECT *" + sql + " WHERE id>? ORDER BY id LIMIT ?", (after, limit + 1)
        )
        for row in rows + recent:
            for k, v in row.items():
                if isinstance(v, str) and len(v) > 1600:
                    row[k] = v[:1600]
                    row["truncated"] = True
        return dict(
            recent=recent,
            total=count,
            next=rows[limit - 1]["id"] if len(rows) > limit else 0,
            items=rows[:limit],
        )
