"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: mcp_server.py
@Description: MCP Server - 所有日志输出到 stderr
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/23 18:39
"""

import contextlib
import json
import logging
import sys
from collections.abc import Iterator

from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.tasks import TaskStatus
from penshot.version import __version__


class _SkipSelfConfiguredFilter(logging.Filter):
    """丢弃已由 logger 自身处理器输出的记录

    root 处理器会接管所有传播到顶层的记录，而 PenShot、NeoTask 这类已自建
    控制台处理器的 logger 仍保持 propagate=True，导致同一条日志被打印两次。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not logging.getLogger(record.name).handlers


def setLog():
    # 重定向所有日志到 stderr
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    for handler in logging.getLogger().handlers:
        handler.addFilter(_SkipSelfConfiguredFilter())

    # 禁用其他模块的日志输出
    logging.getLogger("PenShot").setLevel(logging.WARNING)
    logging.getLogger("langchain").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _redirect_stdout_log_handlers() -> None:
    """把绑定到 stdout 的日志处理器改写到 stderr

    MCP stdio 传输中 stdout 只允许承载 JSON-RPC 消息，任何日志文本都会破坏协议。
    NeoTask 等依赖会在导入时安装指向 stdout 的处理器，因此需要在初始化后统一迁移。
    """
    loggers = [logging.getLogger()]
    loggers.extend(
        obj
        for obj in logging.Logger.manager.loggerDict.values()
        if isinstance(obj, logging.Logger)
    )
    for logger in loggers:
        for handler in list(logger.handlers):
            if (
                isinstance(handler, logging.StreamHandler)
                and handler.stream is sys.stdout
            ):
                handler.setStream(sys.stderr)


@contextlib.contextmanager
def _stdout_redirected_to_stderr() -> Iterator[None]:
    """初始化期间临时把 sys.stdout 指向 stderr

    第三方依赖（如 NeoTask）创建日志处理器时直接绑定当时的 sys.stdout，
    事后迁移无法消除初始化期间已经写入 stdout 的日志。临时替换 sys.stdout
    可让这些处理器从创建起就绑定 stderr，从根上避免污染 MCP stdio 协议流。
    """
    original_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        yield
    finally:
        sys.stdout = original_stdout


class PenshotMCPServer:
    """Penshot MCP Server"""

    def __init__(self, max_concurrent: int = 10, queue_size: int = 1000):
        # 延迟导入
        from penshot import ShotLanguage
        from penshot.sdk import create_penshot_agent

        setLog()

        # 所有初始化日志输出到 stderr
        sys.stderr.write("Penshot MCP Server initializing...\n")
        sys.stderr.flush()

        # 初始化期间 sys.stdout 指向 stderr：NeoTask 等依赖会在此阶段创建绑定
        # stdout 的日志处理器并立即写日志，必须在它们创建前就完成重定向
        with _stdout_redirected_to_stderr():
            self.penshot = create_penshot_agent(
                max_concurrent=max_concurrent,
                queue_size=queue_size,
                language=ShotLanguage.ZH,
            )
            self.task_factory = self.penshot.task_factory
            self._tools: dict = {}
            self._register_tools()

        # 兜底迁移此前已存在的 stdout 处理器（含初始化期间被临时替换之外的路径）
        _redirect_stdout_log_handlers()

        sys.stderr.write("Penshot MCP Server ready\n")
        sys.stderr.flush()

    def _register_tools(self):
        """注册 MCP 工具"""
        self._tools = {
            "breakdown_script": {
                "description": "将剧本拆分为分镜序列",
                "handler": self._handle_breakdown_script,
            },
            "get_task_status": {
                "description": "获取任务状态",
                "handler": self._handle_get_task_status,
            },
            "get_task_result": {
                "description": "获取任务结果",
                "handler": self._handle_get_task_result,
            },
            "cancel_task": {
                "description": "取消任务",
                "handler": self._handle_cancel_task,
            },
            "list_tasks": {
                "description": "列出任务",
                "handler": self._handle_list_tasks,
            },
            "get_queue_status": {
                "description": "获取队列状态",
                "handler": self._handle_get_queue_status,
            },
            "get_stats": {
                "description": "获取统计信息",
                "handler": self._handle_get_stats,
            },
        }

    def get_tools_list(self) -> list:
        # breakdown_script 需要显式声明参数，才能让 MCP 客户端传入 asset_manifest
        schemas = {
            "breakdown_script": {
                "type": "object",
                "properties": {
                    "script": {"type": "string", "description": "剧本文本"},
                    "language": {
                        "type": "string",
                        "enum": ["zh", "en"],
                        "default": "zh",
                        "description": "剧本语言",
                    },
                    "wait": {
                        "type": "boolean",
                        "default": False,
                        "description": "是否同步等待完成",
                    },
                    "timeout": {
                        "type": "number",
                        "default": 300,
                        "description": "同步等待超时时间（秒）",
                    },
                    "asset_manifest": {
                        "type": "object",
                        "description": "下游回填的资产清单（asset_id -> asset_ref），可选",
                    },
                },
                "required": ["script"],
            }
        }
        return [
            {
                "name": name,
                "description": tool["description"],
                "parameters": schemas.get(name, {"type": "object", "properties": {}}),
            }
            for name, tool in self._tools.items()
        ]

    def _handle_breakdown_script(self, arguments: dict) -> dict:
        from penshot.core.domain.shot_language import ShotLanguage

        script = arguments.get("script")
        if not script:
            raise ValueError("script is required")

        language = arguments.get("language", "zh")
        wait = arguments.get("wait", False)
        asset_manifest = arguments.get("asset_manifest")
        lang = ShotLanguage.ZH if language == "zh" else ShotLanguage.EN

        if wait:
            # 同步等待：走社区版原生流水线，不经过任务队列
            from penshot.engine.community.response import plan_to_breakdown

            outcome = plan_to_breakdown(
                script,
                language=lang.value,
                asset_manifest=asset_manifest,
            )
            return {
                "task_id": outcome.task_id,
                "status": TaskStatus.SUCCEEDED.value,
                "success": True,
                "data": outcome.data,
                "error": None,
                "processing_time_ms": outcome.processing_time_ms,
            }
        else:
            task_id = self.penshot.breakdown_script_async(
                script, language=lang, asset_manifest=asset_manifest
            )
            return {
                "task_id": task_id,
                "status": TaskStatus.PENDING.value,
                "message": "任务已提交",
            }

    def _handle_get_task_status(self, arguments: dict) -> dict:
        """获取任务状态（增强版）"""
        task_id = arguments.get("task_id")
        if not task_id:
            raise ValueError("task_id is required")

        status = self.penshot.get_task_status(task_id)
        if not status:
            return {"task_id": task_id, "status": "not_found"}

        # 转换 datetime 对象为字符串
        result = {}
        for key, value in status.items():
            if hasattr(value, "isoformat"):
                result[key] = value.isoformat()
            elif hasattr(value, "value"):
                result[key] = value.value
            else:
                result[key] = value

        # 获取详细进度信息
        task = self.task_factory.get_task(task_id)
        if task:
            # 添加当前阶段
            current_stage_code = task.get("current_stage")
            if current_stage_code:
                result["current_stage"] = current_stage_code

                # 添加阶段中文名称
                stage = PlanStage.from_code(current_stage_code)
                if stage:
                    result["stage_name"] = stage.name

            # 添加阶段进度详情
            progress_details = task.get("progress_details")
            if progress_details:
                # 转换阶段代码为中文名称
                formatted_details = {}
                for stage_code, detail in progress_details.items():
                    stage = PlanStage.from_code(stage_code)
                    if stage:
                        formatted_details[stage.name] = {
                            "code": stage_code,
                            "progress": detail.get("progress", 0),
                            "status": detail.get("status", "pending"),
                            "started_at": detail.get("started_at"),
                            "completed_at": detail.get("completed_at"),
                            "details": detail.get("details"),
                        }
                    else:
                        formatted_details[stage_code] = detail
                result["stages_progress"] = formatted_details

        return result

    def _handle_get_task_result(self, arguments: dict) -> dict:
        """获取任务结果"""
        task_id = arguments.get("task_id")
        if not task_id:
            raise ValueError("task_id is required")

        result = self.penshot.get_task_result(task_id)
        if not result:
            return {"task_id": task_id, "status": "not_found"}

        # 转换 datetime 对象为字符串
        def convert_datetime(obj):
            if hasattr(obj, "isoformat"):
                return obj.isoformat()
            return obj

        result_dict = {
            "task_id": result.task_id,
            "success": result.success,
            "status": getattr(result.status, "value", result.status),
            "data": result.data,
            "error": result.error,
            "error_info": result.error_info,
            "agent_result": result.agent_result,
            "execution_result": result.execution_result,
            "processing_time_ms": result.processing_time_ms,
        }

        # 处理可能存在的 datetime
        if hasattr(result, "created_at") and result.created_at:
            result_dict["created_at"] = convert_datetime(result.created_at)
        if hasattr(result, "completed_at") and result.completed_at:
            result_dict["completed_at"] = convert_datetime(result.completed_at)

        return result_dict

    def _handle_cancel_task(self, arguments: dict) -> dict:
        task_id = arguments.get("task_id")
        if not task_id:
            raise ValueError("task_id is required")

        success = self.penshot.cancel_task(task_id)
        return {"task_id": task_id, "cancelled": success}

    def _handle_list_tasks(self, arguments: dict) -> dict:
        limit = arguments.get("limit", 20)
        task_ids = self.task_factory.list_tasks()
        tasks = []
        for task_id in task_ids[:limit]:
            status = self.penshot.get_task_status(task_id)
            if status:
                tasks.append(
                    {
                        "task_id": task_id,
                        "status": status.get("status"),
                        "stage": status.get("stage"),
                        "progress": status.get("progress"),
                        "created_at": status.get("created_at"),
                    }
                )
        return {"total": len(tasks), "limit": limit, "tasks": tasks}

    def _handle_get_queue_status(self, arguments: dict) -> dict:
        return self.penshot.get_queue_status()

    def _handle_get_stats(self, arguments: dict) -> dict:
        return self.penshot.get_stats()

    def run(self):
        """运行服务器"""
        while True:
            try:
                # 每轮请求前迁移一次，覆盖工具调用期间延迟安装到 stdout 的日志处理器
                _redirect_stdout_log_handlers()
                # 读取请求
                line = sys.stdin.buffer.readline()
                if not line:
                    break

                request = json.loads(line.decode("utf-8"))
                request_id = request.get("id")
                method = request.get("method")
                params = request.get("params", {})

                # 处理请求
                if method == "tools/list":
                    response = {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {"tools": self.get_tools_list()},
                    }
                elif method == "tools/call":
                    tool_name = params.get("name")
                    arguments = params.get("arguments", {})
                    tool = self._tools.get(tool_name)

                    if tool:
                        try:
                            handler_result = tool["handler"](arguments)
                            response = {
                                "jsonrpc": "2.0",
                                "id": request_id,
                                "result": {
                                    "content": [
                                        {
                                            "type": "text",
                                            "text": json.dumps(
                                                handler_result, ensure_ascii=False
                                            ),
                                        }
                                    ]
                                },
                            }
                        except Exception as e:
                            response = {
                                "jsonrpc": "2.0",
                                "id": request_id,
                                "error": {"code": -32000, "message": str(e)},
                            }
                    else:
                        response = {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "error": {
                                "code": -32601,
                                "message": f"Tool not found: {tool_name}",
                            },
                        }
                elif method == "initialize":
                    response = {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "protocolVersion": "0.1.0",
                            "serverInfo": {
                                "name": "penshot-mcp-server",
                                "version": __version__,
                            },
                            "capabilities": {"tools": {}},
                        },
                    }
                else:
                    response = {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {
                            "code": -32601,
                            "message": f"Method not found: {method}",
                        },
                    }

                # 只输出 JSON 到 stdout
                sys.stdout.buffer.write((json.dumps(response) + "\n").encode("utf-8"))
                sys.stdout.buffer.flush()

            except json.JSONDecodeError as e:
                sys.stderr.write(f"JSON decode error: {e}\n")
                sys.stderr.flush()
            except Exception as e:
                sys.stderr.write(f"Error: {e}\n")
                sys.stderr.flush()


def run_mcp_server(max_concurrent: int = 10, queue_size: int = 1000):
    """启动 MCP 服务器"""
    server = PenshotMCPServer(max_concurrent=max_concurrent, queue_size=queue_size)
    server.run()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Penshot MCP Server")
    parser.add_argument("--max-concurrent", type=int, default=10)
    parser.add_argument("--queue-size", type=int, default=1000)
    args = parser.parse_args()
    run_mcp_server(max_concurrent=args.max_concurrent, queue_size=args.queue_size)
