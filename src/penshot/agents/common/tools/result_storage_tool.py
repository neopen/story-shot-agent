"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: result_storage_tool.py
@Description: 结果存储工具模块，提供智能体结果的保存、加载和管理功能
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/12/18
"""

import json
import os
from datetime import datetime
from typing import Any

from penshot.config.config import get_settings
from penshot.logger import debug, error, warning
from penshot.utils.obj_utils import obj_to_dict


class ResultStorage:
    """
    结果存储管理类
    负责智能体结果的保存、加载和管理
    """

    def __init__(self, base_output_dir: str | None = None):
        """
        初始化结果存储管理器

        Args:
            base_output_dir: 基础输出目录路径，默认为配置文件中的data_output路径
        """
        # 延迟导入以避免循环导入
        self.base_output_dir = (
            base_output_dir or get_settings().get_data_paths()["data_output"]
        )
        debug(f"结果存储初始化完成，基础目录: {self.base_output_dir}")

    def get_result_path(
        self,
        script_id: str,
        task_id: str,
        result_filename: str = "script_parser_result.json",
    ) -> str:
        """
        获取特定结果文件的完整路径

        Args:
            script_id: 剧本ID
            task_id: 请求的唯一标识符
            result_filename: 结果文件名

        Returns:
            结果文件的完整路径
        """
        # 创建以uuid命名的子目录
        uuid_dir = os.path.join(self.base_output_dir, script_id, task_id)
        os.makedirs(uuid_dir, exist_ok=True)

        # 返回完整的结果文件路径
        return os.path.join(uuid_dir, result_filename)

    def save_obj(self, script_id: str, task_id: str, result_data: Any):
        # 转换为字典
        return self.save_json_result(
            script_id, task_id, obj_to_dict(result_data), f"{task_id}.json"
        )

    def save_obj_result(
        self, script_id: str, task_id: str, result_data: Any, result_filename: str
    ):
        # 转换为字典
        return self.save_json_result(
            script_id, task_id, obj_to_dict(result_data), result_filename
        )

    def save_json_result(
        self,
        script_id: str,
        task_id: str,
        data_dict: dict[str, Any],
        result_filename: str,
    ):
        """保存json"""
        try:
            # 递归检查并处理可能被截断的字符串
            self._ensure_string_integrity(data_dict)

            save_result = self.save_result(
                script_id, task_id, data_dict, result_filename
            )
            debug(f"成功保存: data/output/{script_id}/{task_id}/{result_filename}")
            return save_result
        except Exception as save_error:
            error(f"保存{result_filename}失败: {save_error!s}")
            # 抛出异常以便上层处理
            raise

    def save_result(
        self,
        script_id: str,
        task_id: str,
        result_data: dict[str, Any],
        result_filename: str = "script_parser_result.json",
        add_timestamp: bool = True,
    ) -> str:
        """
        保存智能体结果到指定文件

        Args:
            script_id: 剧本ID
            task_id: 请求的唯一标识符
            result_data: 要保存的结果数据
            result_filename: 结果文件名
            add_timestamp: 是否添加时间戳

        Returns:
            保存的文件路径

        Raises:
            IOError: 保存文件失败时抛出
        """
        try:
            # 获取保存路径
            result_path = self.get_result_path(script_id, task_id, result_filename)

            # 创建要保存的数据副本
            save_data = result_data.copy()

            # 添加时间戳信息
            if add_timestamp:
                save_data["metadata"] = save_data.get("metadata", {})
                save_data["metadata"]["saved_at"] = datetime.now().isoformat()
                save_data["metadata"]["uuid"] = task_id

            # === 保存数据到JSON文件（增强版）===
            with open(result_path, "w", encoding="utf-8") as f:
                # 使用更安全的JSON序列化设置
                json.dump(
                    save_data,
                    f,
                    ensure_ascii=False,  # 确保中文正常显示
                    indent=2,  # 保持缩进以便阅读
                    separators=(",", ": "),  # 使用标准分隔符，不压缩
                    default=str,  # 处理不可序列化的对象
                )
                # 确保所有数据都被写入
                f.flush()
                os.fsync(f.fileno())  # 强制写入磁盘

            # 验证文件是否成功写入
            if os.path.exists(result_path) and os.path.getsize(result_path) > 0:
                debug(
                    f"结果保存成功: {result_path} (大小: {os.path.getsize(result_path)} 字节)"
                )
            else:
                warning(f"结果文件可能未正确写入: {result_path}")

            return result_path

        except Exception as e:
            error(f"保存结果失败 (UUID: {task_id}): {e!s}")
            raise OSError(f"无法保存结果: {e!s}")

    def _ensure_string_integrity(self, data: Any, context: str = "") -> None:
        """
        递归检查并确保字符串完整性
        主要检查是否有截断标记，区分合法截断和异常情况

        Args:
            data: 要检查的数据
            context: 上下文路径（用于精确定位）
        """
        # 合法截断标记的特征
        # 提示词中的省略号、台词截断等都是合法的
        valid_truncation_patterns = [
            "...",  # 标准省略号
            "…",  # 中文省略号
            "[truncated]",
            "(截断)",
            "ta hu...",  # 台词截断示例
            "ten minutes ...",  # 英文截断示例
        ]

        if isinstance(data, dict):
            for key, value in data.items():
                new_context = f"{context}.{key}" if context else key
                if isinstance(value, str):
                    # 检查是否以截断标记结尾
                    ends_with_truncation = any(
                        value.endswith(pattern) for pattern in valid_truncation_patterns
                    )

                    # 检查是否包含截断标记在末尾附近
                    has_truncation_near_end = any(
                        pattern in value[-20:] for pattern in valid_truncation_patterns
                    )

                    if ends_with_truncation or has_truncation_near_end:
                        # 合法截断标记，降级为 DEBUG 级别
                        debug(
                            f"合法截断标记: {new_context} 以 '...' 结尾 (长度: {len(value)})"
                        )
                    else:
                        # 其他以 ... 结尾但不在合法模式中的情况才发出警告
                        if value.endswith("...") or value.rstrip().endswith("..."):
                            warning(
                                f"检测到可能的异常截断: {new_context} 以 '...' 结尾"
                            )
                else:
                    self._ensure_string_integrity(value, new_context)
        elif isinstance(data, list):
            for idx, item in enumerate(data):
                new_context = f"{context}[{idx}]"
                self._ensure_string_integrity(item, new_context)

    def _safe_json_dumps(self, data: Any) -> str:
        """
        安全地将数据转换为JSON字符串，处理长字符串

        Args:
            data: 要转换的数据

        Returns:
            JSON字符串
        """
        try:
            # 尝试标准序列化
            return json.dumps(data, ensure_ascii=False, default=str)
        except Exception as e:
            warning(f"JSON序列化失败，尝试分段处理: {e!s}")

            # 如果失败，可能是由于字符串过长，尝试手动处理
            if isinstance(data, dict):
                result = {}
                for k, v in data.items():
                    if isinstance(v, str) and len(v) > 10000:
                        # 对于超长字符串，确保不被截断
                        result[k] = v
                    else:
                        result[k] = v
                return json.dumps(result, ensure_ascii=False, default=str)
            return json.dumps(
                {"error": "序列化失败", "original": str(data)}, ensure_ascii=False
            )

    def load_result(
        self,
        script_id: str,
        task_id: str,
        result_filename: str = "script_parser_result.json",
    ) -> dict[str, Any] | None:
        """
        从文件加载智能体结果

        Args:
             script_id: 剧本ID
            task_id: 请求的唯一标识符
            result_filename: 结果文件名

        Returns:
            加载的结果数据，如果文件不存在则返回None

        Raises:
            IOError: 加载文件失败时抛出
        """
        try:
            # 获取文件路径
            result_path = self.get_result_path(script_id, task_id, result_filename)

            # 检查文件是否存在
            if not os.path.exists(result_path):
                warning(f"结果文件不存在: {result_path}")
                return None

            # 检查文件大小
            file_size = os.path.getsize(result_path)
            debug(f"加载结果文件: {result_path} (大小: {file_size} 字节)")

            # 加载JSON文件
            with open(result_path, "r", encoding="utf-8") as f:
                result_data = json.load(f)

            debug(f"结果加载成功: {result_path}")
            return result_data

        except json.JSONDecodeError as e:
            error(f"解析结果文件失败 (UUID: {task_id}): {e!s}")
            raise OSError(f"无法解析结果文件: {e!s}")
        except Exception as e:
            error(f"加载结果失败 (UUID: {task_id}): {e!s}")
            raise OSError(f"无法加载结果: {e!s}")

    def result_exists(
        self,
        script_id: str,
        task_id: str,
        result_filename: str = "script_parser_result.json",
    ) -> bool:
        """
        检查特定UUID的结果文件是否存在

        Args:
             script_id: 剧本ID
            task_id: 请求的唯一标识符
            result_filename: 结果文件名

        Returns:
            文件是否存在
        """
        result_path = self.get_result_path(script_id, task_id, result_filename)
        return os.path.exists(result_path)

    def delete_result(
        self,
        script_id: str,
        task_id: str,
        result_filename: str = "script_parser_result.json",
    ) -> bool:
        """
        删除特定UUID的结果文件

        Args:
            script_id: 剧本ID
            task_id: 请求的唯一标识符
            result_filename: 结果文件名

        Returns:
            删除是否成功
        """
        try:
            result_path = self.get_result_path(script_id, task_id, result_filename)

            if os.path.exists(result_path):
                os.remove(result_path)
                debug(f"结果文件已删除: {result_path}")
                return True
            else:
                warning(f"要删除的结果文件不存在: {result_path}")
                return False

        except Exception as e:
            error(f"删除结果失败 (UUID: {task_id}): {e!s}")
            return False

    def list_available_results(self) -> dict[str, dict[str, str]]:
        """
        列出所有可用的结果文件

        Returns:
            包含UUID和相关信息的字典
        """
        results = {}

        try:
            # 遍历所有UUID子目录
            if not os.path.exists(self.base_output_dir):
                return results

            for uuid_dir in os.listdir(self.base_output_dir):
                uuid_path = os.path.join(self.base_output_dir, uuid_dir)

                # 确保是目录
                if not os.path.isdir(uuid_path):
                    continue

                # 查找结果文件
                parser_result_path = os.path.join(
                    uuid_path, "script_parser_result.json"
                )

                if os.path.exists(parser_result_path):
                    try:
                        # 加载元数据信息
                        with open(parser_result_path, "r", encoding="utf-8") as f:
                            data = json.load(f)

                        metadata = data.get("metadata", {})
                        results[uuid_dir] = {
                            "result_path": parser_result_path,
                            "saved_at": metadata.get("saved_at", "未知"),
                            "last_modified": datetime.fromtimestamp(
                                os.path.getmtime(parser_result_path)
                            ).isoformat(),
                        }

                    except Exception as e:
                        warning(f"无法读取结果元数据 (UUID: {uuid_dir}): {e!s}")
                        results[uuid_dir] = {
                            "result_path": parser_result_path,
                            "saved_at": "未知",
                            "last_modified": datetime.fromtimestamp(
                                os.path.getmtime(parser_result_path)
                            ).isoformat(),
                        }

            debug(f"找到{len(results)}个可用结果")
            return results

        except Exception as e:
            error(f"列出可用结果失败: {e!s}")
            return results


def create_result_storage(base_output_dir: str | None = None) -> ResultStorage:
    """
    创建结果存储实例的工厂函数

    Args:
        base_output_dir: 基础输出目录路径，默认为配置文件中的data_output路径

    Returns:
        ResultStorage实例
    """
    return ResultStorage(base_output_dir)
