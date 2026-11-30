"""MCP 幂等性记录模型

存储请求指纹，用于跨进程幂等去重。
替代原先的 /tmp/astra_gateway_mcp_idempotency.json 文件方案。
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String

from src.core.database import Base


class MCPIdempotency(Base):
    """MCP 幂等性记录"""

    __tablename__ = "mcp_idempotency"

    id = Column(Integer, primary_key=True)
    request_hash = Column(String(64), unique=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)

    def __repr__(self) -> str:
        return f"<MCPIdempotency hash={self.request_hash[:12]}... expires={self.expires_at}>"
