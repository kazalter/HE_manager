"""Virtual video folders, derived only from the filtered library index."""
from sqlalchemy import String, case, cast, func, literal_column
from sqlalchemy.orm import selectinload

from ..models import Media
from ..schemas import VideoCollection


def folder_key():
    # Keep the scan root in the identity. A loose file has no collection.
    # Use the same constant expression in queries and the SQLite expression index.
    path = func.replace(Media.relative_path, literal_column(r"'\'"), literal_column("'/'"))
    slash = func.instr(path, literal_column("'/'"))
    one = literal_column("1")
    name = func.substr(path, one, slash - one)
    return case(
        ((slash > one) & (name != literal_column("'.'")) & (name != literal_column("'..'")),
         cast(Media.folder_id, String) + literal_column("':'", String) + name),
    )


def install_index(connection):
    expression = folder_key().compile(dialect=connection.dialect, compile_kwargs={"include_table": False})
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS ix_media_video_folder ON media (media_type, {expression})"
    )


def page(query, order, offset, limit):
    """Return cards in first-match order, hydrating only visible singles."""
    db = query.session
    # SQLite keeps the integer keys for loose files distinct from folder strings.
    key = func.coalesce(folder_key(), Media.id)
    ordered = query.with_entities(
        Media.id, Media.cover_path, key.label("bucket"),
        func.row_number().over(order_by=order).label("position"),
    ).subquery()
    window = dict(partition_by=ordered.c.bucket, order_by=ordered.c.position)
    ranked = db.query(
        ordered,
        func.row_number().over(**window).label("seq"),
        func.count().over(**window, rows=(None, None)).label("size"),
        func.lead(ordered.c.cover_path).over(**window).label("second"),
        func.lead(ordered.c.cover_path, 2).over(**window).label("third"),
    ).subquery()
    # Count the representatives, not a second copy of the filtered timeline.
    rows = (db.query(ranked, func.count().over().label("buckets"),
                     func.sum(ranked.c.size).over().label("videos"))
            .filter(ranked.c.seq == 1).order_by(ranked.c.position)
            .offset(offset).limit(limit).all())
    if rows:
        total, count = rows[0].buckets, rows[0].videos
    elif offset:
        count, total = query.with_entities(func.count(Media.id), func.count(func.distinct(key))).one()
    else:
        count = total = 0

    ids = [row.id for row in rows if row.size == 1]
    singles = (db.query(Media).options(selectinload(Media.tags))
               .filter(Media.id.in_(ids)).all()) if ids else []
    by_id = {item.id: item for item in singles}
    cards = []
    for row in rows:
        if row.size == 1:
            if row.id in by_id:
                cards.append(by_id[row.id])
        else:
            cards.append(VideoCollection(
                id=row.bucket, title=row.bucket.split(":", 1)[1], count=row.size,
                covers=[cover for cover in (row.cover_path, row.second, row.third) if cover],
            ))
    return cards, singles, total, count
