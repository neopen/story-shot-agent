"""提示词模板元数据裁剪测试。

验证提示词原文只写入本地文档正文，metadata 仅保留索引字段，避免无界膨胀。
"""

from pathlib import Path

import yaml

from penshot.agents.common.prompts.prompt_load_manager import PromptManager
from penshot.core.constants.recall import MAX_METADATA_LENGTH
from penshot.core.domain.shot_language import ShotLanguage
from penshot.engine.community.retrieval.metadata_policy import (
    PROMPT_TEMPLATE_METADATA_POLICY,
)
from penshot.engine.community.retrieval.prompt_template_manager import (
    PromptTemplateManager,
)

_TEMPLATE_ROOT = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "penshot"
    / "agents"
    / "common"
    / "prompts"
    / "v1"
)
_CONVERTER_FILE = "prompt_converter_prompt.yaml"


def test_prompt_template_metadata_policy():
    """元数据策略应移除提示词原文并截断长字段"""
    safe = PROMPT_TEMPLATE_METADATA_POLICY.sanitize(
        {
            "type": "wrong_type",
            "prompt": "x" * 600,
            "negative_prompt": "y" * 600,
            "scene": "z" * 400,
            "fragment_id": "f1",
            "description": "d" * 600,
            "nested": {"a": 1},
        }
    )

    assert safe["type"] == "prompt_template"
    assert "prompt" not in safe
    assert "negative_prompt" not in safe
    assert "description" not in safe
    assert "nested" not in safe
    assert safe["fragment_id"] == "f1"
    assert len(safe["scene"]) <= MAX_METADATA_LENGTH


def test_manager_doc_metadata_excludes_prompt(tmp_path):
    """管理器写入本地召回条目的 metadata 不应包含完整提示词"""
    manager = PromptTemplateManager(
        script_id="s1",
        storage_dir=str(tmp_path),
    )

    long_prompt = "cinematic shot, " * 60
    assert manager.add_template(
        long_prompt,
        {
            "fragment_id": "f1",
            "scene": "霓虹街道" * 80,
            "prompt": long_prompt,
            "description": "x" * 800,
            "quality_score": 90,
        },
        script_id="s1",
        save_to_memory=False,
    )

    document = manager._indices["s1"][0]
    metadata = document["metadata"]
    assert document["prompt"] == long_prompt
    assert "prompt" not in metadata
    assert "description" not in metadata
    assert metadata["type"] == "prompt_template"
    assert metadata["fragment_id"] == "f1"
    assert metadata["quality_score"] == 90
    assert len(metadata["scene"]) <= MAX_METADATA_LENGTH


def _load_converter_template(language: str) -> dict:
    """读取指定语言的提示词转换模板"""
    path = _TEMPLATE_ROOT / language / _CONVERTER_FILE
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_converter_templates_require_dialogue_language():
    """FR-084/AC-074：中英文模板版本升到 1.9，且都要求输出 dialogue_language"""
    for language in ("zh", "en"):
        data = _load_converter_template(language)
        system = data["prompt_converter_system"]["template"]
        user = data["prompt_converter_user"]["template"]

        assert data["version"] == "1.9"
        assert "dialogue_language" in system
        assert "dialogue_language" in user


def test_converter_templates_keep_audio_prompt_language_consistent():
    zh = _load_converter_template("zh")
    en = _load_converter_template("en")
    zh_system = zh["prompt_converter_system"]["template"]
    zh_user = zh["prompt_converter_user"]["template"]
    en_system = en["prompt_converter_system"]["template"]
    en_user = en["prompt_converter_user"]["template"]

    assert "不得在同一段混写中英文" in zh_system
    assert "不写“台词：”空标签" in zh_user
    assert "never mix English and Chinese in one paragraph" in en_system
    assert 'do not leave a bare "dialogue:" label' in en_user


def test_converter_templates_keep_video_prompt_consistent():
    """视频提示词源头约束：口头台词只进音频、光照/运镜自洽。"""
    zh = _load_converter_template("zh")
    en = _load_converter_template("en")
    zh_system = zh["prompt_converter_system"]["template"]
    zh_user = zh["prompt_converter_user"]["template"]
    en_system = en["prompt_converter_system"]["template"]
    en_user = en["prompt_converter_user"]["template"]

    assert "视频画面提示词不得写入角色口头台词的引号原文" in zh_system
    assert "禁止在同一提示词中叠加互斥光照" in zh_system
    assert "禁止同时写 static camera 与 push-in/drift" in zh_system
    assert "不写口头台词引号原文" in zh_user
    assert "never write quoted spoken lines into the video visual prompt" in en_system
    assert "never stack mutually exclusive lighting" in en_system
    assert "never combine static camera with push-in/drift" in en_system
    assert "without quoted spoken dialogue" in en_user


def test_converter_templates_forbid_example_character_ids_in_prompt():
    zh_system = _load_converter_template("zh")["prompt_converter_system"]["template"]
    en_system = _load_converter_template("en")["prompt_converter_system"]["template"]

    assert "禁止在提示词正文中写入 character_id" in zh_system
    assert "lin_xiaoyu/chen_yang" in zh_system
    assert "Never write character_id" in en_system
    assert "lin_xiaoyu or chen_yang" in en_system


def test_zh_template_requires_chinese_dialogue_and_voice():
    """FR-086：中文模板要求台词与 voice_description 使用中文"""
    user = _load_converter_template("zh")["prompt_converter_user"]["template"]

    assert "台词原文与 voice_description 必须为中文" in user
    assert "英文只允许出现在 negative_prompt、audio_style 等非台词字段" in user


def test_en_template_limits_chinese_to_comment_section():
    """FR-087：英文模板写明中文对照只进 \\n\\n 之后的注释段"""
    user = _load_converter_template("en")["prompt_converter_user"]["template"]

    assert "may only appear in the comment section after a blank line" in user
    assert "never in the dialogue description section" in user
    assert "\\n\\n" in user


def test_converter_templates_still_load_through_prompt_manager():
    """模板结构保持兼容，旧读取链路仍可召回两份模板"""
    for language in (ShotLanguage.ZH, ShotLanguage.EN):
        manager = PromptManager(language=language)
        system = manager.get_prompt("prompt_converter_system")
        user = manager.get_prompt("prompt_converter_user")

        assert "dialogue_language" in system
        assert "dialogue_language" in user


def test_script_parser_templates_distinguish_spoken_dialogue_from_written_text():
    """剧本解析模板必须在源头约束口头对白、动作拆分和书面引号。"""
    zh = PromptManager(language=ShotLanguage.ZH)
    zh_system = zh.get_prompt("script_parser_system")
    zh_natural = zh.get_prompt("natural_language_script")
    en = PromptManager(language=ShotLanguage.EN)
    en_system = en.get_prompt("script_parser_system")
    en_natural = en.get_prompt("natural_language_script")

    assert "角色口头说出的台词" in zh_system
    assert "拆成 action + dialogue" in zh_system
    assert "便利贴" in zh_system and "便利贴" in zh_natural
    assert "单字或极短回答" in zh_natural
    assert "spoken aloud" in en_system
    assert "split it into separate action and dialogue" in en_system
    assert "sticky notes" in en_system and "sticky notes" in en_natural
    assert "single-character or very short replies" in en_natural
