from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import auth, models
from ..services import viewing, preferences
from .. import stats as stats_mod
from ..database import get_db

router = APIRouter()


@router.get("/stats/overview")
def stats_overview(db: Session = Depends(get_db)):
    return stats_mod.overview(db)


@router.get("/stats/distribution")
def stats_distribution(db: Session = Depends(get_db)):
    return stats_mod.distribution(db)


@router.get("/stats/activity")
def stats_activity(days: int = 365, db: Session = Depends(get_db)):
    # Default 365 matches StatsView's heatmap. Cap it to avoid expensive scans.
    days = max(1, min(days, 730))
    return stats_mod.activity(db, days=days)


@router.get("/stats/attention")
def stats_attention(db: Session = Depends(get_db)):
    return stats_mod.attention(db)


@router.get("/stats/highlights")
def stats_highlights(limit: int = 10, db: Session = Depends(get_db)):
    return stats_mod.highlights(db, limit=limit)


@router.get("/stats/viewing")
def viewing_rules(db: Session = Depends(get_db), user=Depends(auth.get_current_user)):
    return viewing.rules(db)


@router.put("/stats/viewing")
def set_viewing_rules(policy: viewing.Rules, db: Session = Depends(get_db), user=Depends(auth.require_admin)):
    db.merge(models.ViewingSettings(id=1, config=policy.model_dump_json()))
    db.commit()
    return policy


@router.get("/stats/viewing/{media_id}")
def get_viewing(media_id: int, db: Session = Depends(get_db), user=Depends(auth.get_current_user)):
    return {"rules": viewing.rules(db), "viewing": viewing.summary(db, user.id, media_id)}


@router.post("/stats/viewing/{media_id}")
def report_viewing(media_id: int, report: viewing.Report, db: Session = Depends(get_db), user=Depends(auth.get_current_user)):
    accepted = viewing.record(db, user.id, media_id, report)
    return {"accepted": accepted, "viewing": viewing.summary(db, user.id, media_id)}


@router.get("/stats/preferences")
def personal_preferences(days: int = 30, db: Session = Depends(get_db), user=Depends(auth.get_current_user)):
    return preferences.dashboard(db, user.id, days)
