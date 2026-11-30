-- Astra Gateway 数据库 Schema（参考文档）
-- 版本: 3.3.0
-- 生成自: src/models/ ORM 模型定义
-- 更新时间: 2026-03-29
-- 说明: 此文件仅作参考文档，实际迁移由 Alembic 管理
--
-- 表清单（12 项）:
--   consumers, received_messages, sent_messages, notifications,
--   audit_logs, chat_members, gateway_sessions, bots, chats,
--   watchdog_tasks, mcp_idempotency, routing (dataclass, 无表)

-- ============================================================
-- 1. consumers — 消费端注册表
-- ============================================================
CREATE TABLE consumers (
    id SERIAL PRIMARY KEY,
    consumer_id VARCHAR(64) UNIQUE NOT NULL,
    name VARCHAR(128) NOT NULL,
    description TEXT,
    type VARCHAR(32) NOT NULL,
    status VARCHAR(16) DEFAULT 'active',
    is_default BOOLEAN DEFAULT FALSE NOT NULL,
    can_capture_session BOOLEAN DEFAULT FALSE NOT NULL,

    -- 认证信息
    api_key VARCHAR(128) UNIQUE NOT NULL,
    api_secret VARCHAR(256) NOT NULL,
    webhook_url TEXT,

    -- 联系信息
    owner_name VARCHAR(64),
    owner_email VARCHAR(128),
    contact_info JSON,

    -- 权限配置
    permissions JSON DEFAULT '[]',
    rate_limit INTEGER DEFAULT 100,

    -- 审计信息
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ,
    last_accessed_at TIMESTAMPTZ,
    created_by VARCHAR(64),

    -- 元数据
    consumer_metadata JSON DEFAULT '{}'
);

CREATE INDEX idx_consumers_consumer_id ON consumers(consumer_id);
CREATE INDEX idx_consumers_type ON consumers(type);
CREATE INDEX idx_consumers_status ON consumers(status);
CREATE INDEX idx_consumers_is_default ON consumers(is_default);
CREATE INDEX idx_consumers_can_capture_session ON consumers(can_capture_session);
CREATE INDEX idx_consumers_api_key ON consumers(api_key);

-- ============================================================
-- 2. received_messages — 接收消息表
-- ============================================================
CREATE TABLE received_messages (
    id SERIAL PRIMARY KEY,
    message_id VARCHAR(128) UNIQUE NOT NULL,
    consumer_id VARCHAR(64) NOT NULL REFERENCES consumers(consumer_id),
    bot_id VARCHAR(32) NOT NULL,

    -- 消息内容
    message_type VARCHAR(16) NOT NULL,
    content JSON NOT NULL,
    raw_content TEXT,

    -- 发送者信息
    sender_id VARCHAR(64),
    chat_id VARCHAR(128),
    thread_id VARCHAR(128),

    -- 状态跟踪
    status VARCHAR(16) DEFAULT 'pending',
    retry_count INTEGER DEFAULT 0,
    max_retries INTEGER DEFAULT 3,
    error_message TEXT,

    -- 时间戳
    created_at TIMESTAMPTZ DEFAULT NOW(),
    sent_at TIMESTAMPTZ,
    delivered_at TIMESTAMPTZ,

    -- 审计信息
    ip_address VARCHAR(45),
    user_agent TEXT,
    request_id VARCHAR(64),

    -- 附件信息
    has_attachments BOOLEAN DEFAULT FALSE,
    attachments JSON,

    -- 路由信息扩展
    parent_id VARCHAR(128) DEFAULT '',
    chat_type VARCHAR(32) DEFAULT '',
    sender_name VARCHAR(128) DEFAULT '',
    channel_code INTEGER,
    session_id VARCHAR(128)
);

CREATE INDEX idx_received_messages_bot_id ON received_messages(bot_id);
CREATE INDEX idx_received_messages_status ON received_messages(status);
CREATE INDEX idx_received_messages_session_id ON received_messages(session_id);
CREATE INDEX idx_received_message_consumer_status ON received_messages(consumer_id, status);
CREATE INDEX idx_received_message_bot_created ON received_messages(bot_id, created_at);
CREATE INDEX idx_received_message_status_created ON received_messages(status, created_at);
CREATE INDEX idx_received_message_has_attachments ON received_messages(has_attachments);
CREATE INDEX idx_received_message_session ON received_messages(session_id);

-- ============================================================
-- 3. sent_messages — 发送消息表
-- ============================================================
CREATE TABLE sent_messages (
    id SERIAL PRIMARY KEY,
    message_id VARCHAR(128) UNIQUE NOT NULL,
    consumer_id VARCHAR(64) NOT NULL REFERENCES consumers(consumer_id),
    bot_id VARCHAR(32) NOT NULL,

    -- 消息内容
    message_type VARCHAR(16) NOT NULL,
    content JSON NOT NULL,
    raw_content TEXT,

    -- 发送者信息
    sender_id VARCHAR(64),

    -- 目标信息
    target_chat_id VARCHAR(128),
    target_thread_id VARCHAR(128),
    parent_id VARCHAR(128),

    -- 发送状态跟踪
    status VARCHAR(16) DEFAULT 'pending',
    retry_count INTEGER DEFAULT 0,
    max_retries INTEGER DEFAULT 3,
    error_message TEXT,

    -- 飞书返回信息
    feishu_message_id VARCHAR(128),
    feishu_msg_key VARCHAR(128),

    -- 时间戳
    created_at TIMESTAMPTZ DEFAULT NOW(),
    sent_at TIMESTAMPTZ,

    -- 审计信息
    ip_address VARCHAR(45),
    user_agent TEXT,
    request_id VARCHAR(64),

    -- 元数据
    message_metadata JSON DEFAULT '{}'
);

CREATE INDEX idx_sent_messages_message_id ON sent_messages(message_id);
CREATE INDEX idx_sent_messages_bot_id ON sent_messages(bot_id);
CREATE INDEX idx_sent_messages_status ON sent_messages(status);
CREATE INDEX idx_sent_message_consumer_status ON sent_messages(consumer_id, status);
CREATE INDEX idx_sent_message_bot_created ON sent_messages(bot_id, created_at);
CREATE INDEX idx_sent_message_status_created ON sent_messages(status, created_at);

-- ============================================================
-- 4. notifications — 通知记录表
-- ============================================================
CREATE TABLE notifications (
    id SERIAL PRIMARY KEY,
    notification_id VARCHAR(64) UNIQUE NOT NULL,
    consumer_id VARCHAR(64) NOT NULL REFERENCES consumers(consumer_id),

    -- 通知内容
    notification_type VARCHAR(32) NOT NULL,
    title VARCHAR(256) NOT NULL,
    content TEXT NOT NULL,
    severity VARCHAR(16) DEFAULT 'info',

    -- 发送状态
    status VARCHAR(16) DEFAULT 'pending',
    sent_at TIMESTAMPTZ,
    read_at TIMESTAMPTZ,

    -- 通知方式
    email_sent BOOLEAN DEFAULT FALSE,
    webhook_sent BOOLEAN DEFAULT FALSE,
    in_app_sent BOOLEAN DEFAULT TRUE,

    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- 5. audit_logs — 审计日志表
-- ============================================================
CREATE TABLE audit_logs (
    id SERIAL PRIMARY KEY,
    log_id VARCHAR(64) UNIQUE NOT NULL,
    consumer_id VARCHAR(64) REFERENCES consumers(consumer_id),
    action VARCHAR(64) NOT NULL,
    resource_type VARCHAR(32),
    resource_id VARCHAR(128),

    -- 操作详情
    action_details JSON,
    old_values JSON,
    new_values JSON,

    -- 上下文信息
    ip_address VARCHAR(45),
    user_agent TEXT,
    request_id VARCHAR(64),
    session_id VARCHAR(128),

    -- 结果信息
    status VARCHAR(16) DEFAULT 'success',
    error_message TEXT,

    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- 6. chat_members — 群成员信息表
-- ============================================================
CREATE TABLE chat_members (
    id SERIAL PRIMARY KEY,
    chat_id VARCHAR(128) NOT NULL,
    bot_id VARCHAR(128) NOT NULL,
    user_id VARCHAR(128) NOT NULL,
    name VARCHAR(128) NOT NULL,
    tenant_key VARCHAR(128),
    role VARCHAR(32) DEFAULT 'member' NOT NULL,
    joined_at TIMESTAMP NOT NULL DEFAULT NOW(),
    status VARCHAR(32) DEFAULT 'active' NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),

    CONSTRAINT uix_chat_member_chat_user UNIQUE (chat_id, user_id)
);

CREATE INDEX idx_chat_members_chat_id ON chat_members(chat_id);
CREATE INDEX idx_chat_members_bot_id ON chat_members(bot_id);
CREATE INDEX idx_chat_members_user_id ON chat_members(user_id);
CREATE INDEX idx_chat_members_chat_role ON chat_members(chat_id, role);

-- ============================================================
-- 7. gateway_sessions — 网关会话表
-- ============================================================
CREATE TABLE gateway_sessions (
    id SERIAL PRIMARY KEY,
    session_id VARCHAR(64) UNIQUE NOT NULL,

    -- 路由绑定
    bot_id VARCHAR(64) NOT NULL,
    channel_code INTEGER NOT NULL,
    chat_id VARCHAR(128),
    chat_type VARCHAR(32),

    -- 消费者绑定
    consumer_id VARCHAR(64),
    consumer_session_id VARCHAR(128),

    -- 进程绑定
    pid INTEGER,
    process_name VARCHAR(64),
    last_heartbeat TIMESTAMP DEFAULT NOW(),

    -- 状态与周期
    status VARCHAR(16) DEFAULT 'active' NOT NULL,
    ttl_minutes INTEGER DEFAULT 60 NOT NULL,

    -- 审计信息
    created_at TIMESTAMP DEFAULT NOW(),
    last_active_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_gateway_sessions_session_id ON gateway_sessions(session_id);
CREATE INDEX idx_gateway_sessions_bot_id ON gateway_sessions(bot_id);
CREATE INDEX idx_gateway_sessions_chat_id ON gateway_sessions(chat_id);
CREATE INDEX idx_gateway_sessions_consumer_id ON gateway_sessions(consumer_id);
CREATE INDEX idx_gateway_sessions_pid ON gateway_sessions(pid);
CREATE INDEX idx_gateway_sessions_status ON gateway_sessions(status);
CREATE INDEX idx_gw_session_bot_chat ON gateway_sessions(bot_id, chat_id);
CREATE INDEX idx_gw_session_consumer_status ON gateway_sessions(consumer_id, status);

-- ============================================================
-- 8. bots — 机器人注册表
-- ============================================================
CREATE TABLE bots (
    id SERIAL PRIMARY KEY,
    bot_id VARCHAR(64) UNIQUE NOT NULL,

    -- 注册必填字段
    name VARCHAR(128) NOT NULL,
    app_id VARCHAR(128) NOT NULL,
    app_secret_encrypted VARCHAR(512),
    channel_code INTEGER NOT NULL,
    channel_name VARCHAR(32) NOT NULL,
    status VARCHAR(16) DEFAULT 'active',

    -- 注册可选字段
    description TEXT,
    connection_type VARCHAR(32) DEFAULT 'websocket' NOT NULL,
    direction VARCHAR(32) DEFAULT 'receive' NOT NULL,
    default_chat_id VARCHAR(128),
    owner_consumer_id VARCHAR(64),
    config JSONB DEFAULT '{}',
    created_by VARCHAR(64),
    created_at TIMESTAMP DEFAULT NOW(),

    -- 能力声明字段
    supports_text BOOLEAN DEFAULT TRUE,
    supports_card BOOLEAN DEFAULT FALSE,
    supports_image BOOLEAN DEFAULT FALSE,
    supports_file BOOLEAN DEFAULT FALSE,
    supports_audio BOOLEAN DEFAULT FALSE,
    supports_video BOOLEAN DEFAULT FALSE,
    supports_markdown BOOLEAN DEFAULT FALSE,

    -- 业务统计字段
    is_connected BOOLEAN DEFAULT FALSE,
    last_heartbeat TIMESTAMP,
    total_messages_sent INTEGER DEFAULT 0,
    total_messages_received INTEGER DEFAULT 0,
    total_errors INTEGER DEFAULT 0,
    updated_at TIMESTAMP DEFAULT NOW(),
    last_used_at TIMESTAMP
);

CREATE INDEX idx_bots_bot_id ON bots(bot_id);
CREATE INDEX idx_bots_status ON bots(status);
CREATE INDEX idx_bots_owner_consumer_id ON bots(owner_consumer_id);

-- ============================================================
-- 9. chats — 聊天窗口表
-- ============================================================
CREATE TABLE chats (
    id SERIAL PRIMARY KEY,
    chat_id VARCHAR(128) UNIQUE NOT NULL,

    -- 基本信息
    name VARCHAR(256),
    description TEXT,
    bot_id VARCHAR(64) NOT NULL,
    channel_code INTEGER NOT NULL,
    chat_type VARCHAR(32) DEFAULT 'group',
    is_active BOOLEAN DEFAULT TRUE,
    config JSONB DEFAULT '{}',

    -- 统计
    total_messages INTEGER DEFAULT 0,
    last_message_at TIMESTAMP,

    -- 审计
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    created_by VARCHAR(64)
);

CREATE INDEX idx_chats_chat_id ON chats(chat_id);
CREATE INDEX idx_chats_bot_id ON chats(bot_id);
CREATE INDEX idx_chats_is_active ON chats(is_active);

-- ============================================================
-- 10. watchdog_tasks — Watchdog 任务队列表
-- ============================================================
CREATE TABLE watchdog_tasks (
    id SERIAL PRIMARY KEY,
    parent_task VARCHAR(255) DEFAULT '' NOT NULL,
    sequence INTEGER DEFAULT 0 NOT NULL,
    content TEXT NOT NULL,
    status VARCHAR(50) DEFAULT 'pending' NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    injected_at TIMESTAMP,
    completed_at TIMESTAMP
);

-- ============================================================
-- 11. mcp_idempotency — MCP 幂等性记录表
-- ============================================================
CREATE TABLE mcp_idempotency (
    id SERIAL PRIMARY KEY,
    request_hash VARCHAR(64) UNIQUE NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMP NOT NULL
);

CREATE INDEX idx_mcp_idempotency_request_hash ON mcp_idempotency(request_hash);
