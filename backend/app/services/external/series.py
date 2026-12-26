"""WNACG directories refer to independent books by AID, never by title."""
from html.parser import HTMLParser
import re
from threading import RLock

from ... import external_sources as site
from ...models import Media, WnacgSeries, WnacgVolume, HIDDEN_DUP_STATUSES, DiscardedIdentity

# One writer per download destination, including ordinary downloads of a volume.
_locks = [RLock() for _ in range(64)]


def book_lock(aid):
    return _locks[hash(aid) % len(_locks)]


class Directory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.header = None
        self.books = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id") == "sr_pub":
            self.header = a
        aid = a.get("data-chid")
        if self.header and tag == "a" and aid and re.fullmatch(r"[0-9]{1,16}", aid):
            sid = self.header.get("data-aid")
            if (a.get("href") or "").split("?")[0] != f"/photos-slide-aid-{aid}-sid-{sid}.html":
                return
            title = a.get("title") or ""
            name = re.search("《(.+)》", title)
            self.books.setdefault(aid, (name[1] if name else title).strip() or f"WNACG #{aid}")


def read_directory(aid, cookie, first=None):
    """Return None for an ordinary album. Fail closed on partial or reordered pages."""
    books = {}
    page = 1
    while True:
        if page > 100:
            raise ValueError("合集目录超过 100 页")
        path = f"photos-index-aid-{aid}" + (f"-page-{page}" if page > 1 else "")
        html = first if page == 1 and first is not None else site.fetch_html(
            site.WNACG_BASE_URL + path + ".html?order=asc&mode=list", cookie)
        parser = Directory()
        parser.feed(html)
        header = parser.header
        if not header and page == 1:
            return None
        if not header or header.get("data-aid") != aid or header.get("data-order") != "asc" or header.get("data-page") != str(page):
            raise ValueError("无法确认合集目录顺序")
        if page == 1:
            total = int(header["data-total"])
            per = int(header["data-per"])
            title = site.parse_wnacg_work_detail(html).title or f"WNACG #{aid}"
        if not 0 < total <= 2000 or per <= 0 or int(header["data-total"]) != total or not parser.books or aid in parser.books:
            raise ValueError("合集目录无效")
        books.update(parser.books)
        if page * per >= total:
            if len(books) != total:
                raise ValueError("合集分册数不符，请刷新后重试")
            return title, books
        page += 1


def existing_books(db, aids):
    # Match across mirrors, including legacy paths. Never rewrite an existing book.
    result = {}
    rows = db.query(Media.id, Media.source_url).filter(
        Media.media_type == "manga", Media.source_site == "wnacg",
        Media.is_missing.is_not(True), Media.source_url.is_not(None),
    ).order_by(Media.id)
    for mid, url in rows:
        aid = site.extract_wnacg_aid(url)
        if aid in aids:
            result.setdefault(aid, mid)
    return result


def discarded_books(db, books):
    keys = [f"wnacg:{aid}" for aid in books]
    return {k.split(":", 1)[1] for k, in db.query(DiscardedIdentity.key).filter(DiscardedIdentity.key.in_(keys))}


def save_directory(db, aid, title, books):
    db.merge(WnacgSeries(aid=aid, title=title))
    db.flush()
    known = existing_books(db, books)
    discarded = discarded_books(db, books)
    db.query(WnacgVolume).filter_by(series_aid=aid).delete(synchronize_session="fetch")
    for pos, (child, name) in enumerate(books.items(), 1):
        db.add(WnacgVolume(series_aid=aid, aid=child, position=pos, title=name,
                           media_id=known.get(child) if child not in discarded else None))
    db.commit()


def shelf(db):
    rows = db.query(WnacgSeries, WnacgVolume, Media).join(
        WnacgVolume, WnacgVolume.series_aid == WnacgSeries.aid
    ).outerjoin(Media, Media.id == WnacgVolume.media_id).order_by(WnacgSeries.title, WnacgVolume.position)
    groups = {}
    for series, volume, media in rows:
        group = groups.setdefault(series.aid, dict(aid=series.aid, title=series.title, volumes=[]))
        visible = media and not media.is_missing and media.duplicate_status not in HIDDEN_DUP_STATUSES
        group["volumes"].append(dict(
            position=volume.position, title=media.title if visible else volume.title,
            id=media.id if visible else None, cover_path=media.cover_path if visible else None,
            progress=media.progress if visible else None, page_count=media.page_count if visible else None,
            favorite=media.favorite if visible else False,
        ))
    return list(groups.values())
