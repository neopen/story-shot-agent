"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: cli.py
@Description: 命令行工具 - Penshot 智能分镜生成
使用方式:
    story-shot-agent --help
    story-shot-agent breakdown "剧本内容" -o output.json
    story-shot-agent breakdown -f script.txt -o result.json
    story-shot-agent serve          # 启动 MCP 服务器
    story-shot-agent serve-rest     # 启动 REST API 服务器
    story-shot-agent status <task_id>      # 查询任务状态
    story-shot-agent result <task_id>      # 获取任务结果
    story-shot-agent cancel <task_id>      # 取消任务
    story-shot-agent batch -f scripts.txt  # 批量处理
    story-shot-agent-serve                 # 直接启动 REST API 服务器
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/3/23 18:56
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import TextIO

from penshot import __version__
from penshot.core.domain.shot_language import ShotLanguage


def _create_agent(**kwargs):
    """惰性创建 PenshotFunction 实例（避免 --version/--help 等轻量命令触发全量重依赖初始化）"""
    from penshot.sdk import PenshotFunction

    return PenshotFunction(**kwargs)


class Colors:
    """终端颜色"""

    HEADER = "\033[95m"
    BLUE = "\033[94m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    END = "\033[0m"
    BOLD = "\033[1m"


def print_colored(text: str, color: str = Colors.END, file: TextIO | None = None):
    """彩色打印；file 可控输出流，stdio 场景需重定向到 stderr 保持 stdout 纯净"""
    print(f"{color}{text}{Colors.END}", file=file)


def print_success(text: str, file: TextIO | None = None):
    """打印成功信息"""
    print_colored(f"✓ {text}", Colors.GREEN, file=file)


def print_error(text: str, file: TextIO | None = None):
    """打印错误信息"""
    print_colored(f"✗ {text}", Colors.RED, file=file)


def print_warning(text: str, file: TextIO | None = None):
    """打印警告信息"""
    print_colored(f"⚠ {text}", Colors.YELLOW, file=file)


def print_info(text: str, file: TextIO | None = None):
    """打印信息"""
    print_colored(f"ℹ {text}", Colors.BLUE, file=file)


def print_header(text: str, file: TextIO | None = None):
    """打印标题"""
    print_colored(f"\n{'=' * 60}\n{text}\n{'=' * 60}", Colors.HEADER, file=file)


def read_script_from_file(file_path: str) -> str:
    """从文件读取剧本"""
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        print_error(f"文件不存在: {file_path}")
        sys.exit(1)
    except Exception as e:
        print_error(f"读取文件失败: {e!s}")
        sys.exit(1)


def save_result_to_file(result, output_path: str):
    """保存结果到文件"""
    try:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print_success(f"结果已保存到: {output_path}")
    except Exception as e:
        print_error(f"保存失败: {e!s}")


def _extract_summary(data: dict) -> tuple:
    """从 workflow 输出中提取镜头列表与统计摘要。

    workflow 最终输出结构为 shot_sequence / fragment_sequence / instructions，
    而 CLI 历史版本读取的是 shots / stats 字段，两者已漂移，这里做结构对齐与兼容。

    Returns:
        (shots, stats)：shots 为用于预览/落盘的镜头（或片段）列表，
        stats 含 shot_count / total_duration / dialogue_count / action_count。
    """
    if not data:
        data = {}

    shots = data.get("shots") or []
    if not shots:
        shots = (data.get("shot_sequence") or {}).get("shots", [])

    fragments = (data.get("instructions") or {}).get("fragments", [])
    if not fragments:
        fragments = (data.get("fragment_sequence") or {}).get("fragments", [])

    shot_count = len(shots) if shots else len(fragments)
    total_duration = sum(float(s.get("duration", 0)) for s in shots)
    if not total_duration:
        total_duration = sum(float(f.get("duration", 0)) for f in fragments)

    stats = {
        "shot_count": shot_count,
        "total_duration": total_duration,
        "dialogue_count": 0,
        "action_count": 0,
    }

    return shots, stats


def format_duration(seconds: float) -> str:
    """格式化时长"""
    if seconds < 60:
        return f"{seconds:.1f}秒"
    elif seconds < 3600:
        minutes = int(seconds // 60)
        secs = seconds % 60
        return f"{minutes}分{secs:.0f}秒"
    else:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return f"{hours}小时{minutes}分"


def format_progress_bar(progress: float, width: int = 30) -> str:
    """格式化进度条"""
    filled = int(width * progress / 100)
    bar = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {progress:.1f}%"


def wait_for_task_with_progress(
    agent,
    task_id: str,
    timeout: float = 300,
    poll_interval: float = 1.0,
) -> dict:
    """等待任务完成并显示进度"""
    from penshot.core.domain.tasks import TaskStatus

    print_info(f"任务ID: {task_id}")
    print_info(f"开始处理... (超时时间: {format_duration(timeout)})")

    start_time = time.time()
    last_progress = -1

    while time.time() - start_time < timeout:
        task = agent.get_task_status(task_id)

        if not task:
            print_error("任务不存在")
            return {"success": False, "error": "任务不存在"}

        status = task.get("status")
        progress = task.get("progress", 0)

        # 显示进度
        if progress != last_progress and progress > 0:
            bar = format_progress_bar(progress)
            print(f"\r{bar} {progress:.1f}%", end="", flush=True)
            last_progress = progress

        if status in {"SUCCEEDED", TaskStatus.SUCCEEDED}:
            print()  # 换行
            print_success(
                f"任务完成！耗时: {format_duration(time.time() - start_time)}"
            )
            result = agent.get_task_result(task_id)
            return {"success": True, "result": result}

        if status in {"FAILED", TaskStatus.FAILED}:
            print()  # 换行
            error_msg = task.get("error", "未知错误")
            print_error(f"任务失败: {error_msg}")
            return {"success": False, "error": error_msg}

        if status in {"CANCELLED", TaskStatus.CANCELLED}:
            print()  # 换行
            print_warning("任务已取消")
            return {"success": False, "error": "任务已取消"}

        time.sleep(poll_interval)

    print()  # 换行
    print_error(f"等待超时 ({format_duration(timeout)})")
    return {"success": False, "error": "等待超时"}


def cmd_breakdown(args):
    """执行分镜拆分命令"""
    print_header("Penshot - 智能分镜生成")

    # 读取剧本
    if args.file:
        script = read_script_from_file(args.file)
        print_info(f"从文件读取剧本: {args.file} ({len(script)}字符)")
    else:
        script = args.script
        print_info(f"剧本长度: {len(script)}字符")

    # 执行分镜
    print_info("正在处理...")

    if args.sync:
        # 同步模式：社区版原生流水线，不依赖任务队列或工作流适配器
        from penshot.engine.community.response import plan_to_breakdown

        try:
            outcome = plan_to_breakdown(script, language=args.language)
        except Exception as e:
            print_error(f"分镜生成失败: {e}")
            sys.exit(1)

        print_success("分镜生成成功")

        # 统计信息
        data = outcome.data
        shots, stats = _extract_summary(data)

        print_info(f"镜头数量: {stats.get('shot_count', len(shots))}")
        print_info(f"总时长: {stats.get('total_duration', 0):.1f}秒")
        print_info(f"处理时间: {outcome.processing_time_ms}ms")

        # 输出结果
        output_data = {
            "task_id": outcome.task_id,
            "success": True,
            "shots_count": stats.get("shot_count", len(shots)),
            "total_duration": stats.get("total_duration", 0),
            "shots": shots[:10] if args.verbose else shots[:3],
            "full_result": data if args.verbose else None,
        }

        if args.output:
            save_result_to_file(output_data, args.output)
        else:
            print("\n预览 (前3个镜头):")
            for i, shot in enumerate(shots[:3], 1):
                desc = shot.get("description", "无描述")
                print(f"  {i}. {desc[:80]}..." if len(desc) > 80 else f"  {i}. {desc}")

            if args.verbose:
                print("\n完整结果:")
                print(json.dumps(output_data, ensure_ascii=False, indent=2))
    else:
        # 异步模式（可选任务队列适配器）
        language = ShotLanguage.ZH if args.language == "zh" else ShotLanguage.EN
        agent = _create_agent(language=language, max_concurrent=5)
        task_id = agent.breakdown_script_async(script)
        print_info(f"任务已提交: {task_id}")
        print_info(f"查询状态: story-shot-agent status {task_id}")
        print_info(f"获取结果: story-shot-agent result {task_id}")

        if args.wait:
            # 等待完成
            result = wait_for_task_with_progress(agent, task_id, timeout=args.timeout)
            if result.get("success"):
                r = result["result"]
                print_success(f"任务完成，结果: {r.task_id}")
            else:
                sys.exit(1)


def cmd_status(args):
    """查询任务状态"""
    from penshot.core.domain.tasks import TaskStatus

    agent = _create_agent(max_concurrent=5)
    task = agent.get_task_status(args.task_id)

    if not task:
        print_error(f"任务不存在: {args.task_id}")
        sys.exit(1)

    status = task.get("status", "unknown")
    stage = task.get("stage", "unknown")
    progress = task.get("progress", 0)
    created_at = task.get("created_at")
    updated_at = task.get("updated_at")

    print_header(f"任务状态: {args.task_id}")
    print(f"状态: {status}")
    print(f"阶段: {stage}")

    if progress > 0:
        print(f"进度: {progress:.1f}%")
        print(format_progress_bar(progress))

    if created_at:
        print(f"创建时间: {created_at}")
    if updated_at:
        print(f"更新时间: {updated_at}")

    if status in {"FAILED", TaskStatus.FAILED}:
        error_msg = task.get("error")
        if error_msg:
            print_error(f"错误: {error_msg}")

    if status in {"SUCCEEDED", TaskStatus.SUCCEEDED}:
        print_success("任务已完成")
    elif status in {
        "RUNNING",
        "WAITING",
        "PAUSED",
        TaskStatus.RUNNING,
        TaskStatus.WAITING,
        TaskStatus.PAUSED,
    }:
        print_info("任务处理中")
    elif status in {"PENDING", "SCHEDULED", TaskStatus.PENDING, TaskStatus.SCHEDULED}:
        print_info("任务等待中")


def cmd_result(args):
    """获取任务结果"""
    agent = _create_agent(max_concurrent=5)
    result = agent.get_task_result(args.task_id)

    if not result:
        print_error(f"任务不存在或未完成: {args.task_id}")
        sys.exit(1)

    if not result.success:
        print_error(f"任务失败: {result.error}")
        sys.exit(1)

    print_header(f"任务结果: {args.task_id}")
    print_success(f"处理成功 (耗时: {result.processing_time_ms}ms)")

    data = result.data or {}
    shots, stats = _extract_summary(data)

    print("\n统计信息:")
    print(f"  镜头数量: {stats.get('shot_count', len(shots))}")
    print(f"  总时长: {stats.get('total_duration', 0):.1f}秒")
    print(f"  对话数量: {stats.get('dialogue_count', 0)}")
    print(f"  动作数量: {stats.get('action_count', 0)}")

    print("\n镜头列表:")
    for i, shot in enumerate(shots[: args.limit], 1):
        print(
            f"\n  {i}. [{shot.get('shot_type', 'medium')}] {shot.get('description', '无描述')}"
        )
        print(f"     时长: {shot.get('duration', 0):.1f}秒")
        if shot.get("main_character"):
            print(f"     角色: {shot.get('main_character')}")

    if len(shots) > args.limit:
        print(f"\n  ... 还有 {len(shots) - args.limit} 个镜头")

    if args.output:
        save_result_to_file(data, args.output)


def cmd_cancel(args):
    """取消任务"""
    agent = _create_agent(max_concurrent=5)
    success = agent.cancel_task(args.task_id)

    if success:
        print_success(f"任务已取消: {args.task_id}")
    else:
        print_error("取消失败: 任务不存在或已完成")


def cmd_batch(args):
    """批量处理"""
    print_header("Penshot - 批量分镜生成")

    # -f 与位置参数 scripts 互斥校验（argparse 互斥组不支持位置参数，故手动校验）
    if args.file and args.scripts:
        print_error("-f/--file 与直接提供的剧本列表不能同时使用，请二选一")
        sys.exit(1)
    if not args.file and not args.scripts:
        print_error("请提供剧本列表（--file 或直接提供）")
        sys.exit(1)

    # 读取剧本列表
    scripts = []
    if args.file:
        try:
            with open(args.file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        scripts.append(line)
        except FileNotFoundError:
            print_error(f"文件不存在: {args.file}")
            sys.exit(1)
        except Exception as e:
            print_error(f"读取文件失败: {e!s}")
            sys.exit(1)
    elif args.scripts:
        scripts = args.scripts
    else:
        print_error("请提供剧本列表 (--file 或直接提供)")
        sys.exit(1)

    print_info(f"批量处理 {len(scripts)} 个剧本")

    language = ShotLanguage.ZH if args.language == "zh" else ShotLanguage.EN
    agent = _create_agent(language=language, max_concurrent=5)

    # 执行批量处理
    if args.sync:
        results = agent.batch_breakdown(scripts, wait_timeout=args.timeout)

        success_count = sum(1 for r in results if r.success)
        print_header("批量处理完成")
        print(f"成功: {success_count}/{len(scripts)}")

        for i, result in enumerate(results, 1):
            if result.success:
                _shots, stats = _extract_summary(result.data or {})
                print_success(f"  {i}. 成功 - {stats.get('shot_count', 0)}个镜头")
            else:
                print_error(f"  {i}. 失败 - {result.error}")

        if args.output:
            output_data = [
                {
                    "index": i,
                    "success": r.success,
                    "task_id": r.task_id,
                    "shots_count": _extract_summary(r.data or {})[1].get(
                        "shot_count", 0
                    ),
                    "error": r.error,
                }
                for i, r in enumerate(results, 1)
            ]
            save_result_to_file(output_data, args.output)
    else:
        # 异步批量提交
        task_ids = []
        for script in scripts:
            task_id = agent.breakdown_script_async(script)
            task_ids.append(task_id)

        print_info(f"已提交 {len(task_ids)} 个任务:")
        for i, tid in enumerate(task_ids, 1):
            print(f"  {i}. {tid}")

        if args.wait:
            print_info("等待所有任务完成...")
            results = []
            for tid in task_ids:
                result = wait_for_task_with_progress(agent, tid, timeout=args.timeout)
                if result.get("success"):
                    results.append(result["result"])
                else:
                    results.append(None)

            success_count = sum(1 for r in results if r and r.success)
            print_header(f"完成: {success_count}/{len(task_ids)}")


def cmd_serve(args):
    """启动 MCP 服务器"""
    # MCP stdio 传输要求 stdout 只承载 JSON-RPC 消息，启动提示必须写入 stderr，
    # 否则客户端会把提示文本当成协议数据而解析失败
    print_header("Penshot MCP Server", file=sys.stderr)
    print_info("启动中... (按 Ctrl+C 停止)", file=sys.stderr)

    try:
        from penshot.adapters.mcp.server import run_mcp_server

        run_mcp_server()
    except KeyboardInterrupt:
        sys.stderr.write("\n")
        print_warning("服务器已停止", file=sys.stderr)
    except ImportError as e:
        print_error(f"导入 MCP 模块失败: {e!s}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print_error(f"启动失败: {e!s}", file=sys.stderr)
        sys.exit(1)


def cmd_serve_rest(args):
    """启动 REST API 服务器"""
    print_header("Penshot REST API Server")
    print_info(f"启动中... http://{args.host}:{args.port}")
    print_info("按 Ctrl+C 停止")

    try:
        from penshot.adapters.rest.server import run_rest_server

        run_rest_server(
            args.host,
            args.port,
            reload=False,
            log_level="info",
        )
    except KeyboardInterrupt:
        print("\n")
        print_warning("服务器已停止")
    except ImportError as e:
        print_error(f"导入 FastAPI 模块失败: {e!s}")
        print_info("请确保已安装 fastapi 和 uvicorn")
        sys.exit(1)
    except Exception as e:
        print_error(f"启动失败: {e!s}")
        sys.exit(1)


def cmd_queue_status(args):
    """查看队列状态"""
    agent = _create_agent(max_concurrent=5)
    queue_status = agent.get_queue_status()
    stats = agent.get_stats()

    print_header("Penshot - 队列状态")
    print("\n队列状态:")
    print(f"  队列长度: {queue_status.get('queue_length', 0)}")
    print(f"  等待任务数: {queue_status.get('queue_waiting', 0)}")
    print(f"  活跃任务数: {queue_status.get('active_tasks', 0)}")
    print(f"  最大并发数: {queue_status.get('max_concurrent', 0)}")
    print(f"  队列使用率: {queue_status.get('queue_usage_percent', 0):.1f}%")

    print("\n统计信息:")
    print(f"  总提交: {stats.get('total_submitted', 0)}")
    print(f"  已完成: {stats.get('total_completed', 0)}")
    print(f"  失败: {stats.get('total_failed', 0)}")
    print(f"  已取消: {stats.get('total_cancelled', 0)}")
    print(f"  平均等待时间: {stats.get('avg_wait_time_ms', 0):.0f}ms")


def cmd_version(args):
    """显示版本信息"""
    print(f"Penshot v{__version__}")
    print("作者: neopen")
    print("GitHub: https://github.com/neopen/story-shot-agent")


def create_parser() -> argparse.ArgumentParser:
    """创建命令行参数解析器"""
    parser = argparse.ArgumentParser(
        description="Penshot - 智能分镜视频生成工具（官网: https://shot.helpenx.com）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
官网: https://shot.helpenx.com

示例:
  story-shot-agent breakdown "深夜，客厅里，张三紧张地环顾四周..." -o result.json
  story-shot-agent breakdown -f script.txt --sync -o result.json
  story-shot-agent status <task_id>
  story-shot-agent result <task_id> -o output.json
  story-shot-agent cancel <task_id>
  story-shot-agent batch -f scripts.txt --sync
  story-shot-agent serve-rest --port 8080
  story-shot-agent queue-status
        """,
    )

    parser.add_argument("-v", "--version", action="store_true", help="显示版本信息")

    subparsers = parser.add_subparsers(dest="command", help="命令")

    # breakdown 命令
    breakdown_parser = subparsers.add_parser("breakdown", help="剧本分镜拆分")
    input_group = breakdown_parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument("script", nargs="?", help="剧本文本")
    input_group.add_argument("-f", "--file", help="从文件读取剧本")
    breakdown_parser.add_argument("-o", "--output", help="输出文件路径")
    breakdown_parser.add_argument(
        "--language", default="zh", choices=["zh", "en"], help="输出语言"
    )
    breakdown_parser.add_argument(
        "--sync", action="store_true", help="同步模式（等待完成）"
    )
    breakdown_parser.add_argument(
        "--wait", action="store_true", help="异步模式等待完成"
    )
    breakdown_parser.add_argument(
        "--timeout", type=float, default=300, help="超时时间（秒）"
    )
    breakdown_parser.add_argument(
        "--verbose", "-v", action="store_true", help="显示详细信息"
    )

    # status 命令
    status_parser = subparsers.add_parser("status", help="查询任务状态")
    status_parser.add_argument("task_id", help="任务ID")

    # result 命令
    result_parser = subparsers.add_parser("result", help="获取任务结果")
    result_parser.add_argument("task_id", help="任务ID")
    result_parser.add_argument("-o", "--output", help="输出文件路径")
    result_parser.add_argument("--limit", type=int, default=10, help="显示镜头数量限制")

    # cancel 命令
    cancel_parser = subparsers.add_parser("cancel", help="取消任务")
    cancel_parser.add_argument("task_id", help="任务ID")

    # batch 命令
    # 注意：argparse 互斥组只允许 optional 参数，位置参数 scripts 不能放入互斥组，
    # 因此 -f 与 scripts 的二选一在 cmd_batch 中手动校验
    batch_parser = subparsers.add_parser("batch", help="批量处理")
    batch_parser.add_argument("-f", "--file", help="剧本列表文件（每行一个剧本）")
    batch_parser.add_argument("scripts", nargs="*", help="多个剧本文本（与 -f 二选一）")
    batch_parser.add_argument("-o", "--output", help="输出文件路径")
    batch_parser.add_argument(
        "--language", default="zh", choices=["zh", "en"], help="输出语言"
    )
    batch_parser.add_argument("--sync", action="store_true", help="同步模式")
    batch_parser.add_argument("--wait", action="store_true", help="异步模式等待完成")
    batch_parser.add_argument(
        "--timeout", type=float, default=600, help="超时时间（秒）"
    )

    # queue-status 命令
    subparsers.add_parser("queue-status", help="查看队列状态")

    # serve 命令
    subparsers.add_parser("serve", help="启动 MCP 服务器")

    # serve-rest 命令
    rest_parser = subparsers.add_parser("serve-rest", help="启动 REST API 服务器")
    rest_parser.add_argument("--host", default="0.0.0.0", help="监听地址")
    rest_parser.add_argument("--port", type=int, default=8000, help="监听端口")

    return parser


def main():
    """主入口"""
    parser = create_parser()
    args = parser.parse_args()

    # 版本信息
    if args.version:
        cmd_version(args)
        return

    # 无命令时显示帮助
    if not args.command:
        parser.print_help()
        return

    # 执行命令
    command_map = {
        "breakdown": cmd_breakdown,
        "status": cmd_status,
        "result": cmd_result,
        "cancel": cmd_cancel,
        "batch": cmd_batch,
        "queue-status": cmd_queue_status,
        "serve": cmd_serve,
        "serve-rest": cmd_serve_rest,
    }

    if args.command in command_map:
        command_map[args.command](args)
    else:
        parser.print_help()


def serve():
    """console_scripts 入口：直接启动 REST API 服务器

    对应 pyproject 中的 `story-shot-agent-serve = "penshot.adapters.cli:serve"`。
    用法: story-shot-agent-serve [--host HOST] [--port PORT]
    """
    parser = argparse.ArgumentParser(
        prog="story-shot-agent-serve", description="启动 Penshot REST API 服务器"
    )
    parser.add_argument("--host", default="0.0.0.0", help="监听地址")
    parser.add_argument("--port", type=int, default=8000, help="监听端口")
    cmd_serve_rest(parser.parse_args())


if __name__ == "__main__":
    main()
