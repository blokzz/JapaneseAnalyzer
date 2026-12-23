import pytest

from scripts.import_tatoeba import _batch_insert_tx
from scripts.retokenize import retokenize

pytestmark = pytest.mark.asyncio


async def _lemmas(driver) -> set[str]:
    async with driver.session() as s:
        result = await s.run("MATCH (w:Word) RETURN w.lemma AS l")
        return {r["l"] async for r in result}


async def _kanji_of(driver, lemma: str) -> set[str]:
    async with driver.session() as s:
        result = await s.run(
            "MATCH (:Word {lemma: $l})-[:CONTAINS_KANJI]->(k:Kanji) RETURN k.character AS c",
            l=lemma,
        )
        return {r["c"] async for r in result}


async def test_tatoeba_import_links_kanji(test_driver):
    record = {
        "id": "t1", "text": "学生", "translations": ["student"], "source": "tatoeba",
        "embedding": [0.1] * 768,
        "tokens": [{"lemma": "学生", "reading": "ガクセイ", "pos": "noun", "position": 0}],
    }
    async with test_driver.session() as s:
        await s.execute_write(_batch_insert_tx, records=[record])

    assert await _kanji_of(test_driver, "学生") == {"学", "生"}


@pytest.fixture
async def stale_graph(test_driver):
    async with test_driver.session() as s:
        await s.run("""
            CREATE (s:Sentence {id: "s1", text: "私は学生です", embedding: [0.5]})
            CREATE (s)-[:CONTAINS {position: 0}]->(:Word {lemma: "私-代名詞", frequency: 9})
            CREATE (:Word {lemma: "お疲れ様でした", type: "phrase", created_at: datetime()})
            CREATE (:Word {lemma: "猫", frequency: 1})
        """)
    return test_driver


async def test_retokenize_replaces_stale_words(stale_graph, mock_tokenizer):
    for _ in range(2):  
        await retokenize(stale_graph, mock_tokenizer, keep=["猫"])

    assert await _lemmas(stale_graph) == {"私", "は", "学生", "です", "お疲れ様でした", "猫"}
    assert await _kanji_of(stale_graph, "私") == {"私"}
    async with stale_graph.session() as s:
        row = await (await s.run("""
            MATCH (s:Sentence)-[r:CONTAINS]->(w:Word)
            RETURN count(r) AS rels, max(w.frequency) AS freq, head(collect(s.embedding)) AS emb
        """)).single()
    assert (row["rels"], row["freq"], row["emb"]) == (4, 1, [0.5])


async def test_retokenize_dry_run_changes_nothing(stale_graph, mock_tokenizer):
    before = await _lemmas(stale_graph)
    await retokenize(stale_graph, mock_tokenizer, dry_run=True)
    assert await _lemmas(stale_graph) == before


async def test_unknown_kanji_returns_404(test_app):
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://t") as c:
        assert (await c.get("/kanji/x")).status_code == 404


async def test_list_kanji_by_jlpt(test_app, test_driver):
    from httpx import ASGITransport, AsyncClient

    async with test_driver.session() as s:
        await s.run("""
            UNWIND [["勉", "N4", null], ["人", "N5", 5], ["日", "N5", 1], ["雨", "N5", null]] AS k
            CREATE (:Kanji {character: k[0], jlpt: k[1], frequency: k[2],
                            meanings: ["m"], onyomi: [], kunyomi: []})
        """)

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://t") as c:
        async def chars(query: str) -> list[str]:
            return [k["character"] for k in (await c.get(f"/kanji?{query}")).json()]

        assert await chars("jlpt=N5") == ["日", "人", "雨"]
        assert await chars("jlpt=N5&limit=1&offset=1") == ["人"]
        assert (await c.get("/kanji?jlpt=N9")).status_code == 422
