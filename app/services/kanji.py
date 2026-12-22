import re

KANJI_PATTERN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def extract_kanji(text: str) -> list[str]:
    seen = set()
    result = []
    for ch in KANJI_PATTERN.findall(text):
        if ch not in seen:
            seen.add(ch)
            result.append(ch)
    return result


async def link_words_to_kanji(tx, lemmas: list[str]) -> None:
    items = [{"lemma": lemma, "chars": extract_kanji(lemma)} for lemma in set(lemmas)]
    await tx.run(
        """
        UNWIND $items AS item
        MATCH (w:Word {lemma: item.lemma})
        UNWIND item.chars AS ch
        MERGE (k:Kanji {character: ch})
            ON CREATE SET k.created_at = datetime()
        MERGE (w)-[:CONTAINS_KANJI]->(k)
        """,
        items=[i for i in items if i["chars"]],
    )
