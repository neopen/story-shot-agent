"""PenShot 运行时版本。

发行元数据是唯一权威来源；直接从源码树导入时没有安装元数据，
使用 ``+source`` 本地版本标记，插件发行版兼容校验会据此跳过。
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("penshot")
except PackageNotFoundError:
    __version__ = "0.0.0+source"
