from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String, Text

from database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class CodeReviewRequest(BaseModel):
    code: str
    language: Optional[str] = None


class Review(Base):
    __tablename__ = "reviews"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(Text, nullable=False)
    review = Column(Text, nullable=False)
    language = Column(String(50), nullable=True)
    model = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=_utc_now, nullable=False)


class ReviewResponse(BaseModel):
    id: int
    code: str
    review: str
    language: str
    model: str
    created_at: datetime
