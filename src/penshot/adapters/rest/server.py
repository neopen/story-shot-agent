"""PenShot REST 服务的模块级启动入口。"""

import argparse
import sys
from pathlib import Path

# 未安装包时，允许直接从源码树运行
sys.path.insert(0, str(Path(__file__).parents[3]))

from penshot.config.config import get_settings
from penshot.logger import debug, error, get_logging_manager, info
from penshot.utils.log_utils import print_log_exception

APP_IMPORT_PATH = "penshot.adapters.rest.application:app"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PenShot REST 服务启动脚本")
    parser.add_argument("--host", type=str, help="服务器监听地址")
    parser.add_argument("--port", type=int, help="服务器监听端口")
    parser.add_argument("--max-concurrent", type=int, default=10, help="最大并发数")
    parser.add_argument("--queue-size", type=int, default=1000, help="队列大小")
    parser.add_argument("--reload", action="store_true", help="开发模式自动重载")
    return parser


def run_rest_server(
    host: str,
    port: int,
    *,
    reload: bool = False,
    log_level: str | None = None,
    max_concurrent: int | None = None,
    queue_size: int | None = None,
) -> bool:
    """供 CLI 与模块入口共用的 uvicorn 启动函数。"""
    import os

    import uvicorn

    if max_concurrent is not None:
        os.environ["PENSHOT_MAX_CONCURRENT"] = str(max_concurrent)
    if queue_size is not None:
        os.environ["PENSHOT_QUEUE_SIZE"] = str(queue_size)

    if log_level is None:
        log_level = get_logging_manager().get_level("uvicorn").lower()

    if reload:
        # 热重载必须使用导入字符串，uvicorn 才能在子进程中监视源码
        uvicorn.run(
            APP_IMPORT_PATH,
            host=host,
            port=port,
            reload=True,
            log_level=log_level,
            access_log=True,
        )
        return True

    from penshot.adapters.rest.application import app

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        reload=False,
        log_level=log_level,
        access_log=True,
    )
    server = uvicorn.Server(config)
    server.run()
    return True


class HttpServer:
    """模块级 REST 启动器；不再自动创建虚拟环境或安装依赖。"""

    def start_application(self) -> bool:
        args = _build_parser().parse_args()
        api_config = get_settings().api
        host = args.host if args.host else api_config.host
        port = args.port if args.port else api_config.port

        info("正在启动 PenShot REST 服务......")
        print("\n" + "=" * 60)
        print("PenShot 分镜生成服务")
        print("=" * 60)
        print(f"服务地址: http://{host}:{port}")
        print(f"最大并发: {args.max_concurrent}")
        print(f"队列大小: {args.queue_size}")
        print()
        print("API 端点:")
        print("  POST /api/v1/storyboard     - 提交剧本生成分镜")
        print("  GET  /api/v1/status/{id}    - 查询任务状态")
        print("  GET  /api/v1/result/{id}    - 获取任务结果")
        print("  POST /api/v1/cancel/{id}    - 取消任务")
        print()
        print("按 Ctrl+C 停止服务器")
        print("=" * 60 + "\n")

        return run_rest_server(
            host,
            port,
            reload=args.reload,
            max_concurrent=args.max_concurrent,
            queue_size=args.queue_size,
        )

    def main(self) -> bool:
        try:
            return self.start_application()
        except ImportError as exc:
            error(f"导入错误: {exc}")
            error('请安装 REST 依赖: pip install "penshot[rest]"')
            return False
        except KeyboardInterrupt:
            debug("服务已被用户中断。")
            return True
        except Exception as exc:
            error(f"启动失败: {exc}")
            print_log_exception()
            return False


if __name__ == "__main__":
    HttpServer().main()
