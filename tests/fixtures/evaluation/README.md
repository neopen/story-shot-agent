# 评估样本夹具

此目录存放 PenShot Community 短剧本评估候选集。`community-short-script-cases.json` 当前包含 25 个案例，覆盖对白、动作因果、角色站位、画外音、道具状态、闪回、交叉剪辑、蒙太奇、氛围镜头和新增剧情等场景。

**当前全部 25 个案例均为 `draft`，尚未完成人工双标，不得计入正式质量基准。**

将案例升级为正式样本前，必须补全 `annotation`，由至少两名标注者独立审核，并在 `metadata` 中记录 `reviewer_ids` 和 `adjudication_note`，最后将 `metadata.status` 设为 `reviewed`。该约束由 `EvaluationCase` 模型校验与评估测试共同守护。
