"""PenShot 领域产物 schema 版本常量。

``PENSHOT_SCHEMA_VERSION`` 标注 PenShot 自身产出的 schema 版本，用于资产清单、
指令集与模板元数据的 ``schema_version`` 字段。

该值直接取安装包版本（``penshot.version.__version__``），由 release-please
在发布时统一递增。仓库内不得再单独维护字面量，否则产物会写入过期版本。

注意区分以下彼此独立的版本，切勿混用：

- ``PENSHOT_SCHEMA_VERSION``（本常量）：PenShot 领域产物版本，等于发布版本。
- ``CONTRACT_REPOSITORY_VERSION``（0.2.0）：共享契约仓库快照版本，
  见 ``core.contracts.shared._source``。
- shared contracts 生成的 ``FilmPlan``/``Fragment`` 的 ``schema_version``
  （"1.0"）：共享契约 schema 版本，见 ``core.contracts.shared.generated``。
"""

from penshot.version import __version__

PENSHOT_SCHEMA_VERSION = __version__
