"""Virtual video folders, derived only from the filtered library index."""
from sqlalchemy import String, case, cast, func
from sqlalchemy.orm import selectinload

from ..models import Media
from ..schemas import VideoCollection


def folder_key():
    # Keep the scan root in the identity. A loose file has no collection.
    path = func.replace(Media.relative_path, "\\", "/")
    slash = func.instr(path, "/")
    name = func.substr(path, 1, slash - 1)
    return case(
        ((slash > 1) & name.notin_((".", "..")), cast(Media.folder_id, String) + ":" + name),
    )


def page(query, order, offset, limit):
    """Return cards in first-match order, hydrating only visible singles."""
    db = query.session
    # SQLite keeps the integer keys for loose files distinct from folder strings.
    key = func.coalesce(folder_key(), Media.id)
    count, total = query.with_entities(func.count(Media.id), func.count(func.distinct(key))).one()
    ordered = query.with_entities(
        Media.id, Media.cover_path, key.label("bucket"),
        func.row_number().over(order_by=order).label("position"),
    ).subquery()
    window = dict(partition_by=ordered.c.bucket, order_by=ordered.c.position)
    ranked = db.query(
        ordered,
        func.row_number().over(**window).label("seq"),
        func.count().over(partition_by=ordered.c.bucket).label("size"),
        func.lead(ordered.c.cover_path).over(**window).label("second"),
        func.lead(ordered.c.cover_path, 2).over(**window).label("third"),
    ).subquery()
    rows = (db.query(ranked).filter(ranked.c.seq == 1).order_by(ranked.c.position)
            .offset(offset).limit(limit).all())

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
