"""PenShot 领域产物 schema 版本常量。

``PENSHOT_SCHEMA_VERSION`` 标注 PenShot 自身产出的契约版本，用于资产清单、
指令集、路由计划与模板元数据的 ``schema_version`` 字段。

该值是**固定契约版本**，与发行版号（``penshot.version.__version__``）解耦：
升级发行版不会改变产物字段，只有产物结构发生不兼容调整时才提升，并按
契约治理流程评审。发行版号只用于包元数据与发布说明。

注意区分以下彼此独立的版本，切勿混用：

- ``PENSHOT_SCHEMA_VERSION``（本常量，``1.0``）：PenShot 领域产物契约版本，
  与发行版号无关；同一主版本内产物可被下游按兼容方式消费。
- ``CONTRACT_REPOSITORY_VERSION``（0.2.0）：共享契约仓库快照版本，
  见 ``core.contracts.shared._source``。
- shared contracts 生成的 ``FilmPlan``/``Fragment`` 的 ``schema_version``
  （``1.0``）：共享契约 schema 版本，见 ``core.contracts.shared.generated``，
  与上面的产物契约版本保持同一主版本。
"""

PENSHOT_SCHEMA_VERSION = "1.0"
