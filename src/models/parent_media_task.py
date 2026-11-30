"""
ParentMediaTask 模型 - 测试渲染管线 v4
AIService 异步媒体渲染适配器契约的 gateway 侧任务表。
契约真源：AIService 仓库 docs/parent-media-async-adapter-contract.md（2026-10-07 冻结版）。

生命周期：queued → running → succeeded/failed（终态不可变，由 service 层守卫；
Agent daemon 出图后直接回写本表，规则见 docs/design/parent_media_workorder_contract_20261007.md）
"""

from typing import Any, Dict

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from src.core.database import Base

# 契约规定的合法状态机
TERMINAL_STATUSES = ("succeeded", "failed")
VALID_STATUSES = ("queued", "running", *TERMINAL_STATUSES)


class ParentMediaTask(Base):
    """一条异步渲染任务：(principal, idempotency_key) 原子绑定一行。

    幂等语义（契约 §6）：同 key 同 payload → 返回同一 task_id；
    同 key 不同 payload → 拒绝（409）。request_digest 是含 idempotency_key
    在内的完整请求 canonical JSON 的 sha256 指纹。
    """

    __tablename__ = "parent_media_tasks"
    __table_args__ = (
        UniqueConstraint(
            "principal", "idempotency_key", name="uq_parent_media_task_key"
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="ck_parent_media_task_status",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    # 契约：^[A-Za-z0-9][A-Za-z0-9_-]{0,159}$，路径段，绝不是 URL
    task_id = Column(String(160), unique=True, nullable=False, index=True)
    principal = Column(String(64), nullable=False)
    idempotency_key = Column(String(160), nullable=False)
    # "sha256:" + 64 hex
    request_digest = Column(String(71), nullable=False)
    status = Column(String(16), nullable=False, default="queued", index=True)
    capability = Column(String(32), nullable=False)

    # 完整验证后的请求体 / 终态结果与回执（Agent 回写，形状见契约 §5）
    request_payload = Column(JSONB, nullable=False)
    result_payload = Column(JSONB, nullable=True)
    receipt_payload = Column(JSONB, nullable=True)
    response_metadata = Column(JSONB, nullable=True)
    error_code = Column(String(80), nullable=True)
    error_message = Column(Text, nullable=True)

    # 关联的 received_messages 工单票（svc_media / media.workorder.v1）
    ticket_message_id = Column(String(128), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # 终态固定时间；契约要求终态内容至少留存 7 天
    terminal_at = Column(DateTime(timezone=True), nullable=True)

    def is_terminal(self) -> bool:
        """是否已进入终态（终态行不可再变更）"""
        return self.status in TERMINAL_STATUSES

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "task_id": self.task_id,
            "principal": self.principal,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "capability": self.capability,
            "ticket_message_id": self.ticket_message_id,
            "error_code": self.error_code,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "terminal_at": self.terminal_at.isoformat() if self.terminal_at else None,
        }

    def __repr__(self) -> str:
        return (
            f"<ParentMediaTask(task_id='{self.task_id}', "
            f"status='{self.status}', capability='{self.capability}')>"
        )


def new_task_id() -> str:
    """生成契约合法的 task_id：pmt_ + uuid4 hex（32 字符，总计 36 < 160）"""
    import uuid

    return f"pmt_{uuid.uuid4().hex}"
