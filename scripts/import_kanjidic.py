"""Import KANJIDIC2 into Neo4j to enrich Kanji nodes.

Usage:
    python -m scripts.import_kanjidic
    python -m scripts.import_kanjidic --path data/kanjidic/kanjidic2.xml

JLPT levels are NOT taken from KANJIDIC: it only has the pre-2010 levels 1-4,
and old level 2 was split into N2 and N3, so N3 cannot be derived from it.
Run `python -m scripts.import_jlpt_new` afterwards to set N5-N1.
"""
import argparse
import asyncio
import xml.etree.ElementTree as ET
from pathlib import Path

from loguru import logger
from tqdm import tqdm

from app.db.neo4j import neo4j_client


def parse_kanjidic(xml_path: Path) -> list[dict]:
    logger.info(f"Parsing {xml_path}...")
    tree = ET.parse(xml_path)
    root = tree.getroot()

    kanji_data = []
    for character in root.findall("character"):
        literal_el = character.find("literal")
        if literal_el is None or not literal_el.text:
            continue

        entry = {
            "character": literal_el.text,
            "meanings": [],
            "onyomi": [],
            "kunyomi": [],
            "stroke_count": None,
            "grade": None,
            "radical": None,
            "frequency": None,
        }

        misc = character.find("misc")
        if misc is not None:
            grade = misc.find("grade")
            if grade is not None and grade.text:
                entry["grade"] = int(grade.text)

            sc = misc.find("stroke_count")
            if sc is not None and sc.text:
                entry["stroke_count"] = int(sc.text)

            freq = misc.find("freq")
            if freq is not None and freq.text:
                entry["frequency"] = int(freq.text)

        radical_el = character.find("radical")
        if radical_el is not None:
            rv = radical_el.find("rad_value[@rad_type='classical']")
            if rv is not None and rv.text:
                entry["radical"] = rv.text

        rm = character.find("reading_meaning")
        if rm is not None:
            for rmgroup in rm.findall("rmgroup"):
                for reading in rmgroup.findall("reading"):
                    r_type = reading.get("r_type")
                    text = reading.text
                    if not text:
                        continue
                    if r_type == "ja_on":
                        entry["onyomi"].append(text)
                    elif r_type == "ja_kun":
                        entry["kunyomi"].append(text)

                for meaning in rmgroup.findall("meaning"):
                    if meaning.get("m_lang") is None and meaning.text:
                        entry["meanings"].append(meaning.text)

        kanji_data.append(entry)

    logger.info(f"Parsed {len(kanji_data)} kanji entries")
    return kanji_data


async def import_kanjidic(kanji_data: list[dict], batch_size: int = 500) -> None:
    driver = neo4j_client.driver
    batches = [kanji_data[i : i + batch_size] for i in range(0, len(kanji_data), batch_size)]

    for batch in tqdm(batches, desc="Importing", unit="batch"):
        async with driver.session() as session:
            await session.execute_write(_import_tx, batch=batch)


async def _import_tx(tx, batch: list[dict]) -> None:
    await tx.run(
        """
        UNWIND $items AS k
        MERGE (kn:Kanji {character: k.character})
        SET kn.meanings = k.meanings,
            kn.onyomi = k.onyomi,
            kn.kunyomi = k.kunyomi,
            kn.stroke_count = k.stroke_count,
            kn.grade = k.grade,
            kn.radical = k.radical,
            kn.frequency = k.frequency,
            kn.enriched_at = datetime()
        """,
        items=batch,
    )


async def main(xml_path: Path) -> None:
    await neo4j_client.connect()
    try:
        data = parse_kanjidic(xml_path)
        await import_kanjidic(data)
        logger.success(f"Enriched {len(data)} Kanji nodes")
        logger.info("JLPT levels are set separately: python -m scripts.import_jlpt_new")
    finally:
        await neo4j_client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=Path("data/kanjidic/kanjidic2.xml"))
    args = parser.parse_args()
    asyncio.run(main(args.path))