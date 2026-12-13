"""兼容入口：REST 应用已迁移至 penshot.adapters.rest.application。

采用惰性导入，避免仅导入兼容子模块时被迫加载 FastAPI。
"""

__all__ = ["app"]


def __getattr__(name: str):
    if name == "app":
        from penshot.adapters.rest.application import app

        globals()["app"] = app
        return app
    if name in {"application", "bootstrap"}:
        from importlib import import_module

        module = import_module(f"{__name__}.{name}")
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
