"""Community local lexical and script knowledge retrieval tests."""

from penshot.agents.base.base_models import ElementType
from penshot.agents.script_parser.script_parser_models import (
    BaseElement,
    CharacterInfo,
    ParsedScript,
    SceneInfo,
)
from penshot.engine.community.retrieval.lexical import (
    lexical_score,
    rank_documents,
    tokenize,
)
from penshot.engine.community.retrieval.script_knowledge import ScriptKnowledgeBase


def test_tokenize_supports_english_and_cjk():
    tokens = tokenize("Rainy Night 雨夜咖啡")

    assert {"rainy", "night", "雨", "夜", "咖", "啡", "雨夜", "夜咖", "咖啡"} <= set(
        tokens
    )


def test_cjk_single_character_query_matches_document():
    assert lexical_score("雨", "雨夜咖啡店") > 0


def test_lexical_score_rewards_phrase_and_metadata():
    phrase = lexical_score("雨夜咖啡", "雨夜咖啡店外的长镜头")
    partial = lexical_score("雨夜咖啡", "白天街道追车")
    metadata = lexical_score(
        "雨夜咖啡",
        "人物缓慢回头",
        {"location": "雨夜咖啡店"},
    )

    assert phrase > partial
    assert metadata > partial
    assert 0.0 <= phrase <= 1.0


def test_rank_documents_is_deterministic_and_thresholds():
    documents = [
        {"id": "b", "text": "雨夜咖啡店", "metadata": {}},
        {"id": "a", "text": "雨夜咖啡店", "metadata": {}},
        {"id": "c", "text": "白天街道", "metadata": {}},
    ]

    ranked = rank_documents("雨夜咖啡", documents, top_k=2, threshold=0.5)

    assert [item["id"] for item in ranked] == ["a", "b"]


def _parsed_script():
    return ParsedScript(
        title="雨夜咖啡",
        characters=[
            CharacterInfo(
                name="林晚",
                gender="female",
                role="主角",
                description="穿红色雨衣",
                key_traits=["冷静"],
            )
        ],
        scenes=[
            SceneInfo(
                id="scene_001",
                location="雨夜咖啡店",
                time_of_day="night",
                description="窗外下着大雨",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="林晚推开咖啡店的门",
                        character="林晚",
                    )
                ],
            ),
            SceneInfo(
                id="scene_002",
                location="白天街道",
                time_of_day="day",
                elements=[],
            ),
        ],
    )


def test_script_knowledge_persists_and_retrieves_scene_and_character(tmp_path):
    knowledge = ScriptKnowledgeBase("script_a", str(tmp_path))
    result = knowledge.add_parsed_script(_parsed_script(), "script_a")

    assert result["document_count"] == 3
    reloaded = ScriptKnowledgeBase("script_a", str(tmp_path))
    scenes = reloaded.query("雨夜咖啡店", similarity_top_k=1)["results"]
    assert scenes[0]["metadata"]["scene_id"] == "scene_001"
    assert reloaded.query_scene("scene_001")["location"] == "雨夜咖啡店"
    assert reloaded.query_character("林晚")["role"] == "主角"

    retriever = reloaded.create_retriever("script_a", similarity_top_k=1)
    assert retriever is not None
    assert retriever.retrieve("红色雨衣")[0].node.metadata["type"] == "character"
