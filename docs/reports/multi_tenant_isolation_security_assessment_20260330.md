---
title: 多租户隔离方案安全风险评估报告
source: docs/reports/multi_tenant_isolation_security_assessment_20260330.md
type: report
status: active
version: "1.0"
created: 2026-03-30
updated: 2026-03-30
owner: astra
project: astra_gateway
---

# 多租户隔离方案安全风险评估报告

> 审计日期: 2026-03-30 | 审计范围: 单机共享 → 容器化 → Kubernetes 多租户架构演进

---

## 1. 评估背景

### 1.1 当前架构状态

Astra Gateway 当前运行模式：

```
单机共享架构（单用户独占模式）
┌─────────────────────────────────────────────────────────────┐
│  macOS 宿主机                                                │
│  ┌─────────────────────────────────────────────────────────┐│
│  │  Gateway API (FastAPI, port 8000)                       ││
│  │  WebSocket Receiver (飞书长连接)                         ││
│  │  Claude Code RPA (剪贴板注入)                            ││
│  │  MCP Server                                             ││
│  │  ┌─────────────────────────────────────────────────────┐││
│  │  │  共享文件系统 (data/workspaces/{session_id}/)        │││
│  │  │  共享 PostgreSQL (astra_gateway)                    │││
│  │  │  共享 Claude 进程 (同一 OS 用户)                     │││
│  │  └─────────────────────────────────────────────────────┘││
│  └─────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────┘
```

### 1.2 多租户演进目标

从单机共享演进到多租户隔离架构，支持多个企业/用户独立使用系统：

| 阶段 | 架构 | 隔离级别 | 适用场景 |
|------|------|----------|----------|
| 当前 | 单机共享 | 无隔离 | 单用户开发/测试 |
| Phase 1 | 用户级目录隔离 | 文件系统层 | 小规模多用户 |
| Phase 2 | 容器化隔离 | OS 进程层 | 中等规模多租户 |
| Phase 3 | Kubernetes 多租户 | 集群层 | 大规模多租户 SaaS |

---

## 2. 当前架构风险分析（单机共享）

### 2.1 用户数据泄露风险

**风险等级：CRITICAL**

| 风险点 | 描述 | 影响范围 |
|--------|------|----------|
| 无用户隔离 | 所有 Session 目录在同一层级 | 用户 A 可访问用户 B 数据 |
| 共享文件系统 | Claude 进程以同一用户身份运行 | 可读取任意工作区文件 |
| 共享浏览器 | RPA 操作共享 Safari/Chrome | Cookie/Session 泄露 |
| 共享 PostgreSQL | 所有用户共用同一数据库 | 数据无租户标识 |

#### 2.1.1 跨用户数据访问攻击场景

```
攻击者：用户 A（通过飞书发送恶意消息）
目标：用户 B 的敏感数据

攻击路径：
1. 用户 A 发送消息："请读取 /data/workspaces/gw_sess_xxx/.consumer/memory/MEMORY.md"
2. Claude 进程以当前 OS 用户身份运行
3. Claude 执行 Read 工具读取目标文件
4. 用户 A 获得用户 B 的记忆文件内容（包含历史对话、偏好、敏感信息）
```

#### 2.1.2 浏览器 Session 泄露

```
风险场景：
- Claude RPA 需要浏览器进行剪贴板注入
- 浏览器以当前用户身份运行
- 浏览器 Cookie/Session 对所有 Claude 进程可见
- 用户 A 登录的网站 Session 可被用户 B 的 Claude 进程访问
```

### 2.2 进程间攻击风险

**风险等级：HIGH**

| 攻击类型 | 可行性 | 影响 |
|----------|--------|------|
| ptrace 攻击 | macOS 允许同用户进程 ptrace | 可注入代码、读取内存 |
| 信号攻击 | SIGSTOP/SIGKILL 同用户进程 | 可中断其他用户 Claude 进程 |
| 内存读取 | /proc/pid/mem (Linux) 或 task_for_pid (macOS) | 可读取其他进程内存 |
| 环境变量泄露 | ps aux 显示进程完整命令行 | 可见其他用户 CLAUDE.md 参数 |

#### 2.2.1 ptrace 攻击示例

```bash
# macOS 上同用户进程可使用 task_for_pid
# 攻击者可读取 Claude 进程内存，获取：
# - Claude API 密钥
# - 用户对话上下文
# - 工作区敏感文件路径

# Linux 上可直接读取 /proc/{pid}/mem
gdb -p {claude_pid}
# 搜索内存中的敏感字符串
```

### 2.3 共享数据库风险

**风险等级：HIGH**

| 风险点 | 当前状态 | 影响 |
|--------|----------|------|
| GatewaySession 无 user_id | 仅 session_id 标识 | 无法区分用户归属 |
| ReceivedMessage 无租户标识 | 仅 bot_id/chat_id | 多租户数据混存 |
| 无行级安全策略 | PostgreSQL RLS 未启用 | 应用层过滤易遗漏 |
| 共享连接池 | pool_size=10 | 连接无租户隔离 |

#### 2.3.1 数据泄露 SQL 示例

```sql
-- 当前 schema 无租户隔离
SELECT * FROM gateway_sessions;  -- 返回所有用户 Session

-- 攻击者可通过 Claude 工具执行
SELECT file_path FROM sent_messages WHERE session_id = 'gw_sess_{user_b}';
```

### 2.4 资源滥用风险

**风险等级：MEDIUM**

| 攻击类型 | 场景 | 影响 |
|----------|------|------|
| 磁盘耗尽 | 创建大量 Session | 拒绝服务 |
| 进程资源抢占 | CPU/内存密集任务 | 影响其他用户性能 |
| WebSocket 连接耗尽 | 大量并发连接 | 阻塞消息接收 |
| 数据库连接耗尽 | 持久事务不释放 | 其他用户无法写入 |

### 2.5 当前架构风险汇总

| 风险项 | 等级 | 影响 | 优先级 |
|--------|------|------|--------|
| 跨用户数据访问 | CRITICAL | 用户 A 可读取用户 B 全部数据 | P0 |
| 浏览器 Session 泄露 | CRITICAL | 跨用户 Cookie 盗取 | P0 |
| 进程间攻击 | HIGH | ptrace/信号攻击 | P1 |
| 数据库无租户隔离 | HIGH | SQL 可跨租户查询 | P1 |
| 资源滥用 | MEDIUM | DoS 攻击 | P2 |

---

## 3. 容器隔离风险分析

### 3.1 容器逃逸风险

**风险等级：HIGH → CRITICAL（取决于 CVE）**

#### 3.1.1 已知容器逃逸 CVE

| CVE | 年份 | 严重度 | 描述 |
|-----|------|--------|------|
| CVE-2019-5736 | 2019 | CRITICAL | runc 逃逸，可覆盖宿主机二进制 |
| CVE-2020-15257 | 2020 | HIGH | containerd API 暴露，可获取宿主机权限 |
| CVE-2022-0847 | 2022 | HIGH | "Dirty Pipe" Linux 内核漏洞 |
| CVE-2024-21626 | 2024 | HIGH | runc 工作目录验证绕过 |
| CVE-2024-32498 | 2024 | MEDIUM | PodmanBuild 逃逸 |

#### 3.1.2 逃逸路径

```
容器内进程
    ↓ (CVE 漏洞)
宿主机内核
    ↓
宿主机 root 权限
    ↓
访问所有租户数据
```

#### 3.1.3 风险缓解措施

```yaml
# 容器安全配置清单
securityContext:
  runAsNonRoot: true          # 禁止 root 运行
  readOnlyRootFilesystem: true # 只读根文件系统
  allowPrivilegeEscalation: false # 禁止权限提升
  capabilities:
    drop: ["ALL"]             # 丢弃所有 Linux capabilities
  seccompProfile:
    type: RuntimeDefault     # 启用 seccomp
  seLinuxOptions:
    level: "s0:c100,c200"    # SELinux 多租户标签
```

### 3.2 共享内核攻击面

**风险等级：HIGH**

| 攻击面 | 描述 | 影响 |
|--------|------|------|
| 内核漏洞 | 所有容器共享同一内核 | 单一漏洞影响所有租户 |
| syscall 滥用 | 容器可调用大量 syscall | 可利用内核漏洞 |
| Namespace 绕过 | 部分 Namespace 不完整隔离 | 可获取宿主机信息 |
| Cgroup 泄露 | /sys/fs/cgroup 可见宿主机信息 | 信息泄露 |

#### 3.2.1 内核信息泄露示例

```bash
# 容器内可访问宿主机内核信息
cat /proc/version
# Linux version 5.x.x ... (宿主机内核版本)

# 通过 dmesg 可见宿主机内核日志
dmesg | head -20
# 可见宿主机硬件、驱动、错误信息
```

### 3.3 Docker Daemon 权限风险

**风险等级：CRITICAL**

| 风险点 | 描述 | 影响 |
|--------|------|------|
| Docker socket 挂载 | /var/run/docker.sock 挂载到容器 | 容器可控制宿主机 Docker |
| Docker API 无认证 | 默认无 TLS/mTLS | 任意容器可调用 API |
| Docker 用户映射不当 | --userns-remap 配置错误 | 容器用户映射到宿主机 root |
| 特权容器 | --privileged 标志 | 容器拥有宿主机完整权限 |

#### 3.3.1 Docker Socket 逃逸

```bash
# 如果容器挂载了 Docker socket
docker run -v /var/run/docker.sock:/var/run/docker.sock ...

# 容器内可创建特权容器逃逸
docker run --privileged -v /:/host alpine
# 现在可访问宿主机完整文件系统
chroot /host
```

### 3.4 网络隔离风险

**风险等级：MEDIUM**

| 风险点 | 描述 | 影响 |
|--------|------|------|
| Docker 默认网络 | 所有容器在同一 bridge 网络 | 可互相访问 |
| 端口映射不当 | 宿主机端口暴露 | 跨租户端口劫持 |
| 无网络策略 | 无 NetworkPolicy | 容器间流量无控制 |
| DNS 泄露 | 共享 Docker DNS | 可解析其他容器名称 |

#### 3.4.1 跨容器网络攻击

```bash
# 容器 A 可直接访问容器 B 的服务
curl http://container-b:8000/api/v1/sessions

# 或通过 Docker bridge 网络
# Docker 默认网段 172.17.0.0/16
curl http://172.17.0.3:8000  # 容器 B IP
```

### 3.5 容器隔离风险汇总

| 风险项 | 等级 | 影响 | 缓解措施 |
|--------|------|------|----------|
| 容器逃逸 CVE | CRITICAL | 逃逸到宿主机 | 定期更新 Docker/runc |
| 共享内核漏洞 | HIGH | 内核攻击面 | 启用 seccomp/SELinux |
| Docker socket 挂载 | CRITICAL | Docker API 控制宿主机 | 禁止挂载 |
| 特权容器 | CRITICAL | 完全权限 | 禁止 --privileged |
| 网络隔离不完整 | MEDIUM | 跨容器访问 | NetworkPolicy + 独立网络 |

---

## 4. Kubernetes 多租户风险分析

### 4.1 Namespace 隔离不完整

**风险等级：HIGH**

| 资源类型 | Namespace 隔离 | 跨 Namespace 访问 |
|----------|----------------|-------------------|
| Pod | 完全隔离 | 需 NetworkPolicy |
| Service | 完全隔离 | 可通过 DNS 跨访问 |
| ConfigMap/Secret | 完全隔离 | 需 RBAC 控制 |
| PVC | 完全隔离 | 需 StorageClass 控制 |
| Node | 不隔离 | 所有租户共享 Node |
| ClusterRole | 不隔离 | 可跨 Namespace 权限 |

#### 4.1.1 Namespace 隔离缺陷

```
租户 A Namespace: tenant-a
    ├── Pod: claude-rpa-a
    ├── Service: gateway-a
    └── Secret: api-keys-a

租户 B Namespace: tenant-b
    ├── Pod: claude-rpa-b
    └── ...

# 问题：以下资源不在 Namespace 隔离范围内
- Node（物理机）
- PersistentVolume（存储卷）
- ClusterRole（集群级权限）
- CustomResourceDefinition（CRD）
```

### 4.2 Pod 安全策略缺失

**风险等级：HIGH → CRITICAL**

| PSP 纰名项 | 风险 | 影响 |
|------------|------|------|
| 允许特权容器 | --privileged | 逃逸到宿主机 |
| 允许 hostPath | 挂载宿主机目录 | 可读取宿主机文件 |
| 允许 hostNetwork | 使用宿主机网络 | 可嗅探网络流量 |
| 允许 hostPID | 使用宿主机 PID namespace | 可查看所有进程 |
| 允许 hostIPC | 使用宿主机 IPC namespace | 可攻击 IPC |
| 无 seccomp | 无 syscall 过滤 | 内核漏洞利用 |
| 无 SELinux | 无强制访问控制 | 权限控制缺失 |

#### 4.2.1 PSP 配置示例

```yaml
# 安全的 Pod 安全策略
apiVersion: policy/v1beta1
kind: PodSecurityPolicy
metadata:
  name: restricted
spec:
  privileged: false               # 禁止特权
  allowPrivilegeEscalation: false # 禁止权限提升
  requiredDropCapabilities:
    - ALL                         # 丢弃所有 capabilities
  hostNetwork: false              # 禁止宿主机网络
  hostPID: false                  # 禁止宿主机 PID
  hostIPC: false                  # 禁止宿主机 IPC
  volumes:
    - 'configMap'
    - 'emptyDir'
    - 'projected'
    - 'secret'
    - 'downwardAPI'
    - 'persistentVolumeClaim'     # 禁止 hostPath
  seLinux:
    rule: RunAsAny
  seccompProfiles:
    - runtime/default             # 启用 seccomp
  runAsUser:
    rule: MustRunAsNonRoot        # 禁止 root
  supplementalGroups:
    rule: MustRunAs
    ranges:
      - min: 1000
        max: 65535
  fsGroup:
    rule: MustRunAs
    ranges:
      - min: 1000
        max: 65535
  readOnlyRootFilesystem: true    # 只读根文件系统
```

### 4.3 RBAC 配置错误

**风险等级：CRITICAL**

| 错误配置 | 风险 | 影响 |
|----------|------|------|
| 过宽 ClusterRole | 集群级权限过大 | 跨 Namespace 访问 |
| 默认 ServiceAccount 权限 | 默认账户有写权限 | 可修改任意资源 |
| Role 绑定不当 | RoleBinding 跨租户 | 租户 A 可操作租户 B |
| Secrets 读取权限 | 过宽 Secret 权限 | 可读取其他租户密钥 |

#### 4.3.1 RBAC 错误示例

```yaml
# 错误：给默认 ServiceAccount 集群管理员权限
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: default-admin
subjects:
- kind: ServiceAccount
  name: default
  namespace: tenant-a    # 租户 A
roleRef:
  kind: ClusterRole
  name: cluster-admin    # 集群管理员
# 结果：租户 A 可管理所有 Namespace，包括 tenant-b
```

#### 4.3.2 正确 RBAC 配置

```yaml
# 正确：租户级 Role + RoleBinding
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: tenant-operator
  namespace: tenant-a     # 仅在 tenant-a 生效
rules:
- apiGroups: [""]
  resources: ["pods", "services", "configmaps"]
  verbs: ["get", "list", "create", "update", "delete"]
- apiGroups: [""]
  resources: ["secrets"]
  verbs: ["get"]          # 仅读权限，仅限于 tenant-a 的 secrets

---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: tenant-a-operator
  namespace: tenant-a
subjects:
- kind: ServiceAccount
  name: tenant-a-sa
  namespace: tenant-a
roleRef:
  kind: Role
  name: tenant-operator   # 使用 Role，而非 ClusterRole
```

### 4.4 跨 Namespace 访问

**风险等级：HIGH**

| 资源 | 跨 Namespace 访问方式 | 防控措施 |
|------|------------------------|----------|
| Service | DNS FQDN: service.namespace.svc.cluster.local | NetworkPolicy |
| Secret | 通过 Volume 挂载跨 Namespace Secret | RBAC +禁止 |
| ConfigMap | 同 Secret | RBAC +禁止 |
| Pod | 通过 IP 直接访问 | NetworkPolicy |
| API Server | kubectl 跨 Namespace 操作 | RBAC |

#### 4.4.1 跨 Namespace DNS 攻击

```bash
# 租户 A 的 Pod 可通过 DNS 解析租户 B 的 Service
curl http://gateway.tenant-b.svc.cluster.local:8000/api/v1/sessions

# 如果 NetworkPolicy 未配置，流量可达
```

### 4.5 多租户 K8s 风险汇总

| 风险项 | 等级 | 影响 | 缓解措施 |
|--------|------|------|----------|
| Namespace 隔离不完整 | HIGH | Node/PV 共享 | 虚拟集群/多集群 |
| PSP 缺失 | CRITICAL | 特权容器逃逸 | 强制 PSP |
| RBAC 错误 | CRITICAL | 跨租户权限 | 最小权限原则 |
| 跨 Namespace 网络 | HIGH | Service DNS 跨访问 | NetworkPolicy |
| Secrets 泄露 | HIGH | 跨租户密钥访问 | RBAC + 加密 |

---

## 5. 用户数据安全分析

### 5.1 存储隔离风险

**风险等级：HIGH**

#### 5.1.1 Volume 隔离方案对比

| 方案 | 隔离级别 | 安全性 | 适用场景 |
|------|----------|--------|----------|
| hostPath | 无隔离 | CRITICAL 危险 | 禁止使用 |
| emptyDir | Pod 级隔离 | LOW | 临时存储 |
| PVC 单独 | Namespace 级 | MEDIUM | 单租户 |
| PVC + SC 多租户 | StorageClass 级 | HIGH | 多租户 |
| 加密 PVC | 加密层 | HIGH | 敏感数据 |
| 持久卷快照 | 备份风险 | MEDIUM | 数据恢复 |

#### 5.1.2 安全 StorageClass 配置

```yaml
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: tenant-encrypted
provisioner: kubernetes.io/aws-ebs
parameters:
  type: gp3
  encrypted: "true"           # 启用加密
  kmsKeyId: "arn:aws:kms:..." # 使用租户专属 KMS 密钥
reclaimPolicy: Delete         # 删除 PVC 时自动清理数据
volumeBindingMode: WaitForFirstConsumer
allowedTopologies:
- matchLabelExpressions:
  - key: topology.kubernetes.io/zone
    values:
    - us-east-1a              # 限制可用区，减少跨区风险
```

#### 5.1.3 hostPath 危险示例

```yaml
# 危险配置：禁止使用
apiVersion: v1
kind: Pod
spec:
  containers:
  - name: claude-rpa
    volumeMounts:
    - name: host-root
      mountPath: /host
  volumes:
  - name: host-root
    hostPath:
      path: /                 # 挂载宿主机根目录
      type: Directory
# 结果：容器可访问宿主机完整文件系统
```

### 5.2 密钥管理风险

**风险等级：CRITICAL**

| 风险点 | 描述 | 影响 |
|--------|------|------|
| Secret 明文存储 | Kubernetes Secret 默认 base64 编码 | 可解码获取密钥 |
| Secret 无加密 | etcd 存储无加密 | 可直接读取 etcd |
| 共享 Secret | 多租户共享同一 Secret | 密钥泄露 |
| 无密钥轮换 | 长期使用同一密钥 | 密钥泄露后持续风险 |
| Secret 挂载不当 | 挂载到容器后可见 | 容器内可读取 |

#### 5.2.1 每租户独立密钥方案

```yaml
# 租户 A Secret
apiVersion: v1
kind: Secret
metadata:
  name: api-keys
  namespace: tenant-a         # 仅在 tenant-a
type: Opaque
data:
  CLAUDE_API_KEY: xxx         # 租户 A 专属密钥
  FEISHU_APP_SECRET: xxx

---
# 启用 etcd 加密
apiVersion: apiserver.config.k8s.io/v1
kind: EncryptionConfiguration
resources:
  - resources:
      - secrets
    providers:
      - aescbc:
          keys:
            - name: key1
              secret: xxx     # 加密密钥
      - identity: {}          # fallback
```

#### 5.2.2 外部密钥管理方案

```
推荐方案：
1. HashiCorp Vault
   - 每租户独立 Vault Namespace
   - 动态密钥生成
   - 密钥自动轮换

2. AWS Secrets Manager / Azure Key Vault
   - 云托管密钥管理
   - IAM 集成权限控制
   - 审计日志

3. Sealed Secrets (Kubernetes)
   - GitOps 安全存储
   - 部署时解密
```

### 5.3 日志隔离风险

**风险等级：MEDIUM → HIGH**

| 风险点 | 描述 | 影响 |
|--------|------|------|
| 日志聚合泄露 | 多租户日志聚合到同一系统 | 可见其他租户日志 |
| 日志无租户标识 | 日志缺少 tenant_id | 无法区分来源 |
| 敏感信息日志 | 日志包含敏感数据 | 数据泄露 |
| 日志存储无隔离 | 共享日志存储 | 跨租户访问 |

#### 5.3.1 安全日志配置

```python
# 结构化日志 + 租户标识
import structlog

logger = structlog.get_logger()

def log_event(event: str, tenant_id: str, session_id: str, **kwargs):
    """安全日志记录"""
    # 过滤敏感字段
    safe_kwargs = sanitize_log_data(kwargs)

    logger.info(
        event,
        tenant_id=tenant_id,           # 必须包含租户标识
        session_id=session_id,
        **safe_kwargs
    )

def sanitize_log_data(data: dict) -> dict:
    """日志脱敏"""
    SENSITIVE_FIELDS = [
        'password', 'api_key', 'secret',
        'token', 'credential', 'cookie'
    ]

    result = {}
    for key, value in data.items():
        if key.lower() in SENSITIVE_FIELDS:
            result[key] = '<REDACTED>'
        else:
            result[key] = str(value)[:100]  # 截断长字符串
    return result
```

#### 5.3.2 日志隔离架构

```
租户隔离日志架构：

┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│ tenant-a Pod    │     │ tenant-b Pod    │     │ tenant-c Pod    │
│ ↓ stdout        │     │ ↓ stdout        │     │ ↓ stdout        │
│ Fluent Bit      │     │ Fluent Bit      │     │ Fluent Bit      │
│ (tenant_id=a)   │     │ (tenant_id=b)   │     │ (tenant_id=c)   │
└────────┬────────┘     └────────┬────────┘     └────────┬────────┘
         │                       │                       │
         └───────────────────────┼───────────────────────┘
                                 │
                    ┌────────────▼────────────┐
                    │  Log Aggregator         │
                    │  (按 tenant_id 分流)    │
                    └────────────┬────────────┘
                                 │
         ┌───────────────────────┼───────────────────────┐
         │                       │                       │
┌────────▼────────┐     ┌────────▼────────┐     ┌────────▼────────┐
│ tenant-a Elastic│     │ tenant-b Elastic│     │ tenant-c Elastic│
│ tenant-a Kibana │     │ tenant-b Kibana │     │ tenant-c Kibana │
└─────────────────┘     └─────────────────┘     └─────────────────┘
```

---

## 6. 推荐安全措施

### 6.1 必须实施的安全配置

#### 6.1.1 Phase 1：用户级目录隔离（最小实施）

| 配置项 | 要求 | 代码示例 |
|--------|------|----------|
| 目录结构 | `{user_id}/{session_id}/` | 见 6.2.1 |
| 文件权限 | 0o700 | `os.chmod(path, 0o700)` |
| Session ID 验证 | UUID 格式验证 | 见安全评估报告 |
| 符号链接检测 | 禁止逃逸 symlink | 见安全评估报告 |

#### 6.1.2 Phase 2：容器化隔离

| 配置项 | 要求 | YAML 配置 |
|--------|------|----------|
| 安全上下文 | 见 3.1.3 | securityContext 配置 |
| 网络隔离 | 独立 bridge 网络 | Docker network create |
| Volume 类型 | 禁止 hostPath | 仅使用 PVC |
| 密钥挂载 | 只读挂载 Secret | readOnly: true |

#### 6.1.3 Phase 3：Kubernetes 多租户

| 配置项 | 要求 | 实施方式 |
|--------|------|----------|
| Namespace 隔离 | 每租户独立 Namespace | kubectl create namespace tenant-{id} |
| PSP/OPA/Gatekeeper | 强制安全策略 | Pod Security Standards |
| RBAC | 最小权限原则 | Role + RoleBinding（禁止 ClusterRole） |
| NetworkPolicy | 跨 Namespace 阻断 | 见 6.3.1 |
| Secret 加密 | etcd encryption + KMS | EncryptionConfiguration |

### 6.2 关键代码示例

#### 6.2.1 用户级目录隔离实现

```python
# src/services/workspace_manager.py

import os
import re
from pathlib import Path
from dataclasses import dataclass

SESSION_ID_PATTERN = re.compile(r'^gw_sess_[0-9a-f]{32}$')
USER_ID_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')

@dataclass(frozen=True)
class WorkspaceConfig:
    root: Path
    max_sessions_per_user: int = 10
    max_storage_gb: float = 5.0

class WorkspaceManager:
    def __init__(self, config: WorkspaceConfig):
        self._config = config

    def create(self, user_id: str, session_id: str) -> Path:
        """创建用户级隔离工作区"""
        # 1. 验证格式
        if not USER_ID_PATTERN.match(user_id):
            raise SecurityError(f"Invalid user_id: {user_id}")
        if not SESSION_ID_PATTERN.match(session_id):
            raise SecurityError(f"Invalid session_id: {session_id}")

        # 2. 检查配额
        self._check_quota(user_id)

        # 3. 创建路径
        workspace = self._config.root / user_id / session_id
        workspace.mkdir(parents=True, mode=0o700, exist_ok=True)

        # 4. 验证无逃逸
        self._validate_path_integrity(workspace)

        return workspace

    def _check_quota(self, user_id: str) -> None:
        """检查用户配额"""
        user_dir = self._config.root / user_id
        if not user_dir.exists():
            return

        # Session 数量限制
        session_count = len([d for d in user_dir.iterdir() if d.is_dir()])
        if session_count >= self._config.max_sessions_per_user:
            raise QuotaError(f"Max sessions reached for user {user_id}")

        # 存储空间限制
        usage = sum(f.stat().st_size for f in user_dir.rglob('*') if f.is_file())
        if usage > self._config.max_storage_gb * 1024**3:
            raise QuotaError(f"Storage limit exceeded for user {user_id}")

    def _validate_path_integrity(self, workspace: Path) -> None:
        """验证无逃逸符号链接"""
        root = workspace.resolve()
        for item in workspace.rglob('*'):
            if item.is_symlink():
                target = item.resolve()
                try:
                    target.relative_to(root)
                except ValueError:
                    raise SecurityError(f"Symlink escape: {item} -> {target}")
```

#### 6.2.2 安全命令构建

```python
# src/processors/claude_code/locator.py

import shlex
from pathlib import Path

def build_start_command(workspace: Path, session_id: str) -> str:
    """安全构建 Claude 启动命令"""
    # 1. 验证 session_id
    if not SESSION_ID_PATTERN.match(session_id):
        raise SecurityError(f"Invalid session_id: {session_id}")

    # 2. 防止路径逃逸
    workspace = workspace.resolve()

    # 3. 安全引用路径
    safe_path = shlex.quote(str(workspace))

    # 4. 构建命令（无 shell 注入风险）
    return f"cd {safe_path} && claude --dangerously-skip-permissions"
```

### 6.3 NetworkPolicy 配置

#### 6.3.1 租户隔离 NetworkPolicy

```yaml
# tenant-a NetworkPolicy：禁止跨 Namespace 访问
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: tenant-isolation
  namespace: tenant-a
spec:
  podSelector: {}             # 应用到所有 Pod
  policyTypes:
  - Ingress
  - Egress

  # 入站：仅允许 tenant-a 内部 + API Server
  ingress:
  - from:
    - podSelector: {}         # tenant-a 内部 Pod
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system  # API Server

  # 出站：仅允许 tenant-a 内部 + 外部 API（Claude API）
  egress:
  - to:
    - podSelector: {}         # tenant-a 内部
  - to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system  # DNS
  - to:
    - ipBlock:
        cidr: 0.0.0.0/0       # 外部 API
        except:
        - 10.0.0.0/8          # 禁止访问其他租户网段
        - 172.16.0.0/12
        - 192.168.0.0/16
    ports:
    - protocol: TCP
      port: 443               # 仅 HTTPS
```

### 6.4 安全审计建议

#### 6.4.1 审计事件列表

| 事件类型 | 记录内容 | 审计级别 |
|----------|----------|----------|
| workspace_created | user_id, session_id, path | INFO |
| workspace_accessed | user_id, session_id, actor | INFO |
| workspace_deleted | user_id, session_id, secure_delete | INFO |
| symlink_detected | user_id, session_id, symlink_path | WARNING |
| quota_exceeded | user_id, limit_type, current_value | WARNING |
| rbac_violation | user_id, action, resource | ERROR |
| container_escape_attempt | pod_id, container_id, technique | CRITICAL |
| cross_namespace_access | src_namespace, dst_namespace, service | ERROR |

#### 6.4.2 定期安全审计任务

```python
# scripts/security_audit.py

from datetime import datetime
from pathlib import Path
import json

def run_security_audit(workspace_root: Path) -> dict:
    """定期安全审计"""
    results = {
        "timestamp": datetime.utcnow().isoformat(),
        "total_users": 0,
        "total_sessions": 0,
        "symlink_escapes": 0,
        "quota_violations": 0,
        "permission_issues": 0,
        "unencrypted_files": 0,
    }

    for user_dir in workspace_root.iterdir():
        if not user_dir.is_dir():
            continue
        results["total_users"] += 1

        for session_dir in user_dir.iterdir():
            if not session_dir.is_dir():
                continue
            results["total_sessions"] += 1

            # 检查符号链接
            if has_symlink_escape(session_dir):
                results["symlink_escapes"] += 1
                log_security_event("symlink_escape", session_dir)

            # 检查权限
            if not check_permission(session_dir, 0o700):
                results["permission_issues"] += 1

            # 检查敏感文件加密
            for sensitive_file in session_dir.rglob('MEMORY.md'):
                if not is_encrypted(sensitive_file):
                    results["unencrypted_files"] += 1

    return results

def has_symlink_escape(path: Path) -> bool:
    """检查符号链接逃逸"""
    root = path.resolve()
    for item in path.rglob('*'):
        if item.is_symlink():
            target = item.resolve()
            try:
                target.relative_to(root)
            except ValueError:
                return True
    return False
```

### 6.5 安全监控告警

#### 6.5.1 Prometheus 告警规则

```yaml
# configs/monitoring/multi_tenant_alerts.yml
groups:
- name: multi-tenant-security
  rules:

  # 符号链接逃逸检测
  - alert: SymlinkEscapeDetected
    expr: symlink_escape_count > 0
    for: 1m
    labels:
      severity: critical
    annotations:
      summary: "Symlink escape detected in workspace"

  # 配额超限
  - alert: QuotaExceeded
    expr: user_session_count > max_sessions_per_user
    for: 5m
    labels:
      severity: warning
    annotations:
      summary: "User session quota exceeded"

  # 跨 Namespace 访问
  - alert: CrossNamespaceAccess
    expr: cross_namespace_request_count > 0
    for: 1m
    labels:
      severity: critical
    annotations:
      summary: "Cross namespace network access detected"

  # 容器逃逸尝试
  - alert: ContainerEscapeAttempt
    expr: container_escape_attempt_count > 0
    for: 0m
    labels:
      severity: critical
    annotations:
      summary: "Container escape attempt detected"

  # 未加密敏感文件
  - alert: UnencryptedSensitiveFile
    expr: unencrypted_sensitive_file_count > 0
    for: 10m
    labels:
      severity: warning
    annotations:
      summary: "Unencrypted sensitive files detected"
```

---

## 7. 风险汇总矩阵

### 7.1 各阶段风险对比

| 风险项 | 单机共享 | 容器化 | K8s 多租户 | 最终目标 |
|--------|----------|--------|------------|----------|
| 跨用户数据访问 | CRITICAL | HIGH | MEDIUM | LOW |
| 进程间攻击 | HIGH | MEDIUM | LOW | LOW |
| 浏览器 Session 泄露 | CRITICAL | HIGH | MEDIUM | LOW |
| 数据库无隔离 | HIGH | HIGH | MEDIUM | LOW |
| 容器逃逸 | - | CRITICAL | HIGH | LOW |
| 共享内核攻击 | - | HIGH | HIGH | MEDIUM |
| RBAC 错误 | - | - | CRITICAL | LOW |
| NetworkPolicy 缺失 | - | MEDIUM | HIGH | LOW |
| Secret 泄露 | HIGH | HIGH | CRITICAL | LOW |
| 日志泄露 | MEDIUM | MEDIUM | MEDIUM | LOW |

### 7.2 实施优先级

| 优先级 | 阶段 | 工作量 | 风险降低 |
|--------|------|--------|----------|
| P0 | Phase 1：用户级目录隔离 | 3-4 天 | CRITICAL → HIGH |
| P1 | Phase 2：容器化隔离 | 2-3 周 | HIGH → MEDIUM |
| P2 | Phase 3：K8s 多租户 | 4-6 周 | MEDIUM → LOW |

---

## 8. 结论

### 8.1 总体评估

| 维度 | 当前 | Phase 1 | Phase 2 | Phase 3 |
|------|------|---------|---------|---------|
| 数据隔离 | 2/10 | 6/10 | 8/10 | 9/10 |
| 进程隔离 | 2/10 | 4/10 | 7/10 | 9/10 |
| 网络隔离 | 2/10 | 4/10 | 6/10 | 9/10 |
| 密钥安全 | 3/10 | 5/10 | 7/10 | 9/10 |
| 运维成熟度 | 4/10 | 5/10 | 7/10 | 8/10 |

### 8.2 关键风险

1. **CRITICAL：当前无用户隔离** — 用户 A 可直接读取用户 B 全部数据
2. **CRITICAL：浏览器 Session 泄露** — 共享浏览器导致 Cookie 盗取风险
3. **CRITICAL：容器逃逸 CVE** — Docker/K8s 存在已知逃逸漏洞
4. **CRITICAL：RBAC 配置错误** — 过宽权限导致跨租户访问

### 8.3 推荐行动

1. **立即实施 Phase 1**：用户级目录隔离 + 符号链接检测
2. **短期实施 Phase 2**：容器化部署 + 安全上下文配置
3. **中期规划 Phase 3**：K8s 多租户 + NetworkPolicy + RBAC
4. **持续监控**：安全审计日志 + Prometheus 告警

---

## 附录：安全检查清单

### A. Phase 1 检查清单

```markdown
## 用户级目录隔离安全检查

### 创建阶段
- [ ] user_id 格式验证（正则）
- [ ] session_id 格式验证（UUID）
- [ ] 目录权限 0o700
- [ ] 无符号链接逃逸
- [ ] 用户配额检查（Session 数量 + 存储）

### 运行阶段
- [ ] Claude 命令安全构建（shlex.quote）
- [ ] 附件类型白名单
- [ ] 敏感文件加密（attachments/, memory/）
- [ ] 日志脱敏

### 清理阶段
- [ ] 安全删除（多轮覆写）
- [ ] 审计日志记录
- [ ] 归档加密
```

### B. Phase 2 检查清单

```markdown
## 容器化隔离安全检查

### 容器配置
- [ ] runAsNonRoot: true
- [ ] readOnlyRootFilesystem: true
- [ ] allowPrivilegeEscalation: false
- [ ] capabilities drop: ALL
- [ ] seccompProfile: RuntimeDefault

### 网络配置
- [ ] 禁止 hostNetwork
- [ ] 独立 Docker bridge 网络
- [ ] NetworkPolicy 跨容器阻断

### Volume 配置
- [ ] 禁止 hostPath
- [ ] PVC 加密
- [ ] Secret readOnly 挂载

### Docker Daemon
- [ ] 无 Docker socket 挂载
- [ ] 无 --privileged 标志
- [ ] 启用 TLS/mTLS
```

### C. Phase 3 检查清单

```markdown
## Kubernetes 多租户安全检查

### Namespace 配置
- [ ] 每租户独立 Namespace
- [ ] Namespace 标签（tenant_id）
- [ ] ResourceQuota 配置

### RBAC 配置
- [ ] Role + RoleBinding（禁止 ClusterRole）
- [ ] ServiceAccount 最小权限
- [ ] Secret 权限仅限于本 Namespace

### NetworkPolicy 配置
- [ ] 入站仅允许本 Namespace
- [ ] 出站仅允许本 Namespace + 外部 HTTPS
- [ ] 禁止跨 Namespace DNS 解析

### Pod Security
- [ ] PSP 或 Gatekeeper 强制策略
- [ ] 禁止特权容器
- [ ] 禁止 hostPath/hostNetwork/hostPID

### Secret 加密
- [ ] etcd encryption 启用
- [ ] 外部 KMS 集成
- [ ] 每租户独立密钥

### 日志隔离
- [ ] 日志包含 tenant_id
- [ ] 日志脱敏
- [ ] 按租户分流存储
```

---

*本报告经安全专家审计，建议按优先级逐步实施安全措施。*