"""Set post-2010 JLPT levels (N5-N1) on Kanji nodes.

KANJIDIC2 only has the old 1-4 levels, and old level 2 was split into N2 and N3,
so N3 cannot be derived from it. This script takes `jlpt_new` from
davidluzgouveia/kanji-data (MIT; levels from Jonathan Waller's JLPT lists) and
makes it the only source of `Kanji.jlpt`: listed kanji get their level, every
other Kanji node gets `jlpt = null`.

Run after `scripts.import_kanjidic` (which no longer writes `jlpt`).

Usage:
    python -m scripts.import_jlpt_new --dry-run
    python -m scripts.import_jlpt_new
    python -m scripts.import_jlpt_new --path data/kanji-data/kanji.json

Data: https://raw.githubusercontent.com/davidluzgouveia/kanji-data/master/kanji.json
"""
import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path

from loguru import logger

from app.db.neo4j import neo4j_client

DEFAULT_PATH = Path("data/kanji-data/kanji.json")
VALID = {1, 2, 3, 4, 5}


def load_levels(path: Path) -> dict[str, str]:
    """character -> "N1".."N5" for every kanji that has a new JLPT level."""
    data = json.loads(path.read_text(encoding="utf-8"))
    levels: dict[str, str] = {}
    for char, entry in data.items():
        n = entry.get("jlpt_new")
        if n in VALID:
            levels[char] = f"N{n}"
    counts = dict(sorted(Counter(levels.values()).items()))
    logger.info(f"Loaded {len(levels)} kanji with a JLPT level: {counts}")
    return levels


async def current_levels() -> dict[str, str | None]:
    async with neo4j_client.driver.session() as s:
        result = await s.run("MATCH (k:Kanji) RETURN k.character AS ch, k.jlpt AS jlpt")
        return {r["ch"]: r["jlpt"] async for r in result}


def plan(
    levels: dict[str, str], current: dict[str, str | None]
) -> tuple[list[dict], list[str], list[str]]:
    to_set = [
        {"character": ch, "jlpt": lv}
        for ch, lv in levels.items()
        if ch in current and current[ch] != lv
    ]
    to_clear = [ch for ch, lv in current.items() if lv is not None and ch not in levels]
    missing = [ch for ch in levels if ch not in current]
    return to_set, to_clear, missing


async def apply(to_set: list[dict], to_clear: list[str]) -> None:
    async with neo4j_client.driver.session() as s:
        await s.execute_write(_apply_tx, to_set=to_set, to_clear=to_clear)


async def _apply_tx(tx, to_set: list[dict], to_clear: list[str]) -> None:
    await tx.run(
        """
        UNWIND $items AS it
        MATCH (k:Kanji {character: it.character})
        SET k.jlpt = it.jlpt
        """,
        items=to_set,
    )
    await tx.run(
        """
        UNWIND $chars AS ch
        MATCH (k:Kanji {character: ch})
        REMOVE k.jlpt
        """,
        chars=to_clear,
    )


async def main(path: Path, dry_run: bool) -> None:
    levels = load_levels(path)
    await neo4j_client.connect()
    try:
        current = await current_levels()
        before = Counter(v for v in current.values() if v)
        to_set, to_clear, missing = plan(levels, current)

        transitions = Counter((current[i["character"]], i["jlpt"]) for i in to_set)
        logger.info(f"Kanji nodes in graph: {len(current)}")
        logger.info(f"Levels before: {dict(sorted(before.items()))}")
        logger.info(f"Will set/change: {len(to_set)}  {dict(sorted(transitions.items(), key=str))}")
        logger.info(f"Will clear (not in any JLPT level): {len(to_clear)}")
        if missing:
            sample = "".join(missing[:30])
            logger.warning(f"{len(missing)} JLPT kanji have no Kanji node (skipped): {sample}")

        if dry_run:
            logger.info("Dry run — nothing written.")
            return

        await apply(to_set, to_clear)
        after = Counter(v for v in (await current_levels()).values() if v)
        logger.success(f"Levels after: {dict(sorted(after.items()))}")
    finally:
        await neo4j_client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.path, args.dry_run))
