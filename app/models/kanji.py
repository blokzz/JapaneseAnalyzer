from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.models.sentence import JLPTLevel


class Kanji(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    character: str = Field(min_length=1, max_length=1)
    meanings: list[str] = Field(default_factory=list)
    onyomi: list[str] = Field(default_factory=list) 
    kunyomi: list[str] = Field(default_factory=list)
    stroke_count: int | None = None
    grade: int | None = None
    jlpt: JLPTLevel | None = None
    radical: str | None = None
    frequency: int | None = None
    created_at: datetime | None = None

class KanjiDetail(Kanji):
    in_words: list[str] = Field(default_factory=list)
    word_count: int = 0