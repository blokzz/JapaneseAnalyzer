from fastapi import APIRouter, Depends, HTTPException, Query
from neo4j import AsyncDriver
from app.models.kanji import Kanji, KanjiDetail
from app.models.sentence import JLPTLevel

from app.api.deps import get_neo4j_driver

router = APIRouter()

@router.get("", response_model=list[Kanji])
async def list_kanji_by_jlpt(
    jlpt: JLPTLevel,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    driver: AsyncDriver = Depends(get_neo4j_driver),
):
    async with driver.session() as s:
        result = await s.run("""
            MATCH (k:Kanji {jlpt: $jlpt})
            RETURN k {.character, .meanings, .onyomi, .kunyomi, .stroke_count,
                      .grade, .jlpt, .radical, .frequency} AS k
            ORDER BY k.frequency, k.character
            SKIP $offset LIMIT $limit
        """, jlpt=jlpt.value, limit=limit, offset=offset)
        return [Kanji(**r["k"]) async for r in result]

@router.get("/{character}", response_model=KanjiDetail)
async def get_kanji(character: str, driver: AsyncDriver = Depends(get_neo4j_driver)):
    async with driver.session() as s:
        result = await s.run("""
            MATCH (k:Kanji {character: $ch})
            OPTIONAL MATCH (k)<-[:CONTAINS_KANJI]-(w:Word)
            RETURN k, collect(DISTINCT w.lemma)[..20] AS words, count(DISTINCT w) AS word_count
        """, ch=character)
        r = await result.single()
    
    if not r:
        raise HTTPException(404, f"Kanji {character} not found")
    
    k = r["k"]
    return KanjiDetail(
        character=k["character"],
        meanings=k.get("meanings", []),
        onyomi=k.get("onyomi", []),
        kunyomi=k.get("kunyomi", []),
        stroke_count=k.get("stroke_count"),
        grade=k.get("grade"),
        jlpt=k.get("jlpt"),
        radical=k.get("radical"),
        frequency=k.get("frequency"),
        in_words=r["words"],
        word_count=r["word_count"],
    )

@router.get("/for-word/{lemma}", response_model=list[KanjiDetail])
async def kanji_for_word(lemma: str, driver: AsyncDriver = Depends(get_neo4j_driver)):
    async with driver.session() as s:
        result = await s.run("""
            MATCH (:Word {lemma: $lemma})-[:CONTAINS_KANJI]->(k:Kanji)
            OPTIONAL MATCH (k)<-[:CONTAINS_KANJI]-(other:Word)
            WHERE other.lemma <> $lemma
            RETURN k, collect(DISTINCT other.lemma)[..10] AS in_words, count(DISTINCT other) AS word_count
        """, lemma=lemma)
        records = [r async for r in result]

    return [
        KanjiDetail(
            character=r["k"]["character"],
            meanings=r["k"].get("meanings", []),
            onyomi=r["k"].get("onyomi", []),
            kunyomi=r["k"].get("kunyomi", []),
            stroke_count=r["k"].get("stroke_count"),
            grade=r["k"].get("grade"),
            jlpt=r["k"].get("jlpt"),
            in_words=r["in_words"],
            word_count=r["word_count"],
        )
        for r in records
    ]