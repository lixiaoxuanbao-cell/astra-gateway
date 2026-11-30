"""
Watchdog 任务数据模型

定义 watchdog 任务的数据库模型。
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, Text

from src.core.database import Base


class WatchdogTask(Base):
    """Watchdog 任务队列模型"""

    __tablename__ = "watchdog_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    parent_task = Column(String(255), default="", nullable=False)
    sequence = Column(Integer, default=0, nullable=False)
    content = Column(Text, nullable=False)
    status = Column(String(50), default="pending", nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    injected_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    def to_dict(self):
        """转换为字典"""
        return {
            "id": self.id,
            "parent_task": self.parent_task,
            "sequence": self.sequence,
            "content": self.content,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "injected_at": self.injected_at.isoformat() if self.injected_at else None,
            "completed_at": (
                self.completed_at.isoformat() if self.completed_at else None
            ),
        }
