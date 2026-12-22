"""Rebuild Word nodes and CONTAINS relations from the text of stored sentences.

Run after changing the tokenizer. Embeddings are left untouched. Words created
by /ingest and words listed in --keep-file are never deleted.

Usage:
    python -m scripts.retokenize --dry-run
    python -m scripts.retokenize
    python -m scripts.retokenize --keep-file card_word_ids.txt
"""
import argparse
import asyncio
from pathlib import Path

from loguru import logger
from tqdm import tqdm

from app.db.neo4j import neo4j_client
from app.services.kanji import link_words_to_kanji
from app.services.tokenizer import TokenizerService

ORPHANS = """
    MATCH (w:Word)
    WHERE w.type IS NULL AND w.created_at IS NULL
      AND NOT w.lemma IN $keep
      AND NOT EXISTS { MATCH (w)-[r]-() WHERE type(r) <> 'CONTAINS_KANJI' }
"""


def tokenize_sentences(tokenizer: TokenizerService, sentences: list[dict]) -> list[dict]:
    return [
        {
            "id": s["id"],
            "tokens": [
                {"lemma": t.lemma, "reading": t.reading, "pos": t.pos.value, "position": i}
                for i, t in enumerate(tokenizer.tokenize(s["text"]))
            ],
        }
        for s in sentences
    ]


async def _replace_tokens_tx(tx, records: list[dict]) -> None:
    await tx.run(
        """
        UNWIND $ids AS id
        MATCH (:Sentence {id: id})-[r:CONTAINS]->()
        DELETE r
        """,
        ids=[r["id"] for r in records],
    )
    await tx.run(
        """
        UNWIND $records AS rec
        MATCH (s:Sentence {id: rec.id})
        UNWIND rec.tokens AS tok
        MERGE (w:Word {lemma: tok.lemma})
            ON CREATE SET w.reading = tok.reading, w.pos = tok.pos
        CREATE (s)-[:CONTAINS {position: tok.position}]->(w)
        """,
        records=records,
    )


async def _recount_tx(tx) -> None:
    await tx.run(
        """
        MATCH (w:Word)
        WITH w, COUNT { (w)<-[:CONTAINS]-() } AS n
        SET w.frequency = CASE WHEN n = 0 THEN 1 ELSE n END
        """
    )


async def _delete_orphans_tx(tx, keep: list[str]) -> int:
    result = await tx.run(ORPHANS + " DETACH DELETE w RETURN count(*) AS n", keep=keep)
    return (await result.single())["n"]


async def retokenize(
    driver,
    tokenizer: TokenizerService,
    keep: list[str] | None = None,
    batch_size: int = 500,
    dry_run: bool = False,
) -> None:
    keep = keep or []
    async with driver.session() as session:
        result = await session.run("MATCH (s:Sentence) RETURN s.id AS id, s.text AS text")
        sentences = await result.data()
        result = await session.run(
            """
            MATCH (w:Word)
            RETURN w.lemma AS lemma, w.type IS NULL AND w.created_at IS NULL AS imported
            """
        )
        words = await result.data()

    records = tokenize_sentences(tokenizer, sentences)
    new_lemmas = {t["lemma"] for r in records for t in r["tokens"]}
    old_lemmas = {w["lemma"] for w in words}
    stale = {w["lemma"] for w in words if w["imported"]} - new_lemmas - set(keep)

    logger.info(f"Sentences: {len(records)}, words now: {len(words)}")
    logger.info(f"Words to create: {len(new_lemmas - old_lemmas)}")
    logger.info(f"Words to delete: {len(stale)}, e.g. {sorted(stale)[:10]}")
    kept = (set(keep) & old_lemmas) - new_lemmas
    if kept:
        logger.info(f"Kept because of --keep-file: {sorted(kept)}")

    if dry_run:
        logger.info("Dry run, nothing written")
        return

    batches = [records[i : i + batch_size] for i in range(0, len(records), batch_size)]
    async with driver.session() as session:
        for batch in tqdm(batches, desc="Retokenizing", unit="batch"):
            await session.execute_write(_replace_tokens_tx, records=batch)
        await session.execute_write(_recount_tx)
        deleted = await session.execute_write(_delete_orphans_tx, keep=keep)

        result = await session.run("MATCH (w:Word) RETURN collect(w.lemma) AS lemmas")
        lemmas = (await result.single())["lemmas"]
        for i in range(0, len(lemmas), 1000):
            await session.execute_write(link_words_to_kanji, lemmas[i : i + 1000])

    logger.success(f"Retokenized {len(records)} sentences, deleted {deleted} stale words")


async def main(keep_file: Path | None, batch_size: int, dry_run: bool) -> None:
    keep = keep_file.read_text(encoding="utf-8").split("\n") if keep_file else []
    keep = [k.strip() for k in keep if k.strip()]
    await neo4j_client.connect()
    try:
        await retokenize(neo4j_client.driver, TokenizerService(), keep, batch_size, dry_run)
    finally:
        await neo4j_client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild words from stored sentences")
    parser.add_argument("--dry-run", action="store_true", help="Only report what would change")
    parser.add_argument("--keep-file", type=Path, help="Lemmas to never delete, one per line")
    parser.add_argument("--batch-size", type=int, default=500, help="Sentences per transaction")
    args = parser.parse_args()
    asyncio.run(main(args.keep_file, args.batch_size, args.dry_run))
