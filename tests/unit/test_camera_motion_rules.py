"""T-112 运镜规则：冲突标记与运镜词表对齐，同族运镜不告警。

覆盖：
- ``镜头跟随`` / ``camera follow`` / ``camera track`` 能探测为 dolly 族运镜，
  不再被判定为 static 并触发冲突告警；
- ``pull-back`` 与 ``zoom`` 同属 dolly 族，不产生关键词冲突；
- 跨族运镜（pan 与 zoom）仍如实告警。
"""

import logging

from penshot.core.domain.camera_builder import (
    build_camera_control,
    check_motion_consistency,
    detect_motion_from_text,
    repair_motion_conflict,
)
from penshot.core.domain.prompt_converter_models import (
    CameraMotion,
)


def _warnings(caplog) -> str:
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    )


def test_follow_phrase_detected_as_dolly_family():
    """镜头跟随属于 dolly 族，不再被误判为 static"""
    motion, keyword = detect_motion_from_text("镜头跟随主角穿过走廊")

    assert motion == CameraMotion.DOLLY
    assert keyword == "镜头跟随"


def test_follow_phrase_does_not_trigger_static_conflict(caplog):
    """镜头跟随已入运镜词表，构镜时不得再报 static 冲突"""
    caplog.set_level(logging.WARNING, logger="PenShot")

    camera = build_camera_control("镜头跟随主角穿过走廊")

    assert camera.motion == CameraMotion.DOLLY
    assert "运镜判定为 static" not in _warnings(caplog)


def test_english_follow_phrases_detected():
    """camera follow / camera track / camera pull 归入 dolly 族"""
    for text in (
        "camera follow the runner down the alley",
        "camera track beside the car",
        "camera pull back from the window",
    ):
        motion, keyword = detect_motion_from_text(text)
        assert motion == CameraMotion.DOLLY, (text, motion, keyword)


def test_same_family_motions_do_not_warn(caplog):
    """pull-back 与 zoom 同属 dolly 族，不产生关键词冲突"""
    caplog.set_level(logging.WARNING, logger="PenShot")

    camera = build_camera_control("slow pull-back then zoom in on her face")

    assert camera.motion in {CameraMotion.DOLLY, CameraMotion.ZOOM}
    assert "运镜关键词冲突" not in _warnings(caplog)


def test_cross_family_motions_still_warn(caplog):
    """跨族运镜仍需如实告警，规则收紧不得吞掉真实冲突"""
    caplog.set_level(logging.WARNING, logger="PenShot")

    build_camera_control("pan left then zoom in on the door")

    assert "运镜关键词冲突" in _warnings(caplog)


def test_english_words_containing_pan_or_tilt_are_not_motion():
    """apartment/pants/panic/head tilted 属于名词或人物姿态，不是运镜（真实剧本误报回归）"""
    for text in (
        "pressing the doorbell on an old apartment door",
        "wearing a dark uniform with work pants",
        "eyes filled with extreme fear and panic",
        "a figure slumped on cushions, head tilted unnaturally",
    ):
        motion, keyword = detect_motion_from_text(text)
        assert motion is None, (text, motion, keyword)


def test_substring_motion_words_do_not_warn(caplog):
    """无关单词命中 pan/tilt 时不得报运镜冲突，camera.motion 保持 static"""
    caplog.set_level(logging.WARNING, logger="PenShot")

    camera = build_camera_control(
        "medium shot inside the apartment, dark work pants, panic in his eyes"
    )

    assert camera.motion == CameraMotion.STATIC
    assert "运镜关键词冲突" not in _warnings(caplog)


def test_word_boundary_still_detects_real_pan():
    """按词边界匹配后，真实 pan 运镜仍能识别"""
    motion, keyword = detect_motion_from_text("slow pan left across the room")

    assert motion == CameraMotion.PAN
    assert keyword == "pan"


def test_static_motion_with_follow_text_is_consistency_warning():
    """结构化为 static 但提示词写跟随，反向校验仍应告警"""
    result = check_motion_consistency("镜头跟随主角", CameraMotion.STATIC)

    assert result is not None
    level, message = result
    assert level == "warning"
    assert "镜头跟随" in message


def test_repair_motion_conflict_follows_follow_phrase():
    """运镜冲突修复按提示词具体短语收敛到 dolly"""
    repaired = repair_motion_conflict("镜头跟随主角", CameraMotion.STATIC)

    assert repaired is not None
    motion, detail = repaired
    assert motion == CameraMotion.DOLLY
    assert "镜头跟随" in detail


def test_head_pose_tilt_is_not_camera_conflict(caplog):
    """“tilts his head”是人物姿态，不得与 push-in 构成运镜冲突"""
    caplog.set_level(logging.WARNING, logger="PenShot")

    camera = build_camera_control(
        "Medium shot, slow push-in. Li Ming tilts his head and listens."
    )

    assert camera.motion == CameraMotion.DOLLY
    assert "运镜关键词冲突" not in _warnings(caplog)


def test_real_camera_tilt_still_detected():
    """明确写 camera tilts 时仍按 tilt 运镜识别"""
    motion, keyword = detect_motion_from_text("camera tilts up to reveal the sky")

    assert motion == CameraMotion.TILT
    assert keyword == "tilts"


def test_surrounding_phrase_is_not_orbit_camera_motion():
    """“周围环绕贴纸”是场景描述，不是环绕运镜"""
    motion, keyword = detect_motion_from_text("贴纸周围环绕着照片")
    assert motion is None and keyword == ""

    camera = build_camera_control("特写镜头：贴纸周围环绕着照片", "close_up")
    assert camera.motion == CameraMotion.STATIC
    assert camera.shot_type == "close_up"


def test_explicit_orbit_camera_phrase_is_still_detected():
    motion, keyword = detect_motion_from_text("镜头环绕主角缓慢拍摄")

    assert motion == CameraMotion.ORBIT
    assert "环绕" in keyword
