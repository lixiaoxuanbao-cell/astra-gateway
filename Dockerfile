FROM python:3.10-slim-bookworm

WORKDIR /app

# 安装必要的系统依赖 (如需额外包可在此添加)
# 强制 unset 代理环境变量，防止 Docker Desktop 默认注入的无效代理导致 apt-get 失败
RUN unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY && \
    apt-get update && apt-get install -y --no-install-recommends \
    curl \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖文件并安装
COPY requirements.txt .
RUN unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY && \
    pip install --no-cache-dir -r requirements.txt

# 复制代码
COPY . .

# 设置 PYTHONPATH
ENV PYTHONPATH=/app

# 默认启动 Gateway API
CMD ["python", "-m", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]