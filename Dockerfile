# ==========================================
# 1. 构建阶段 (Builder)
# ==========================================
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 安装底层 C/C++ 编译依赖（满足 Pillow, numpy, cffi 等包的编译依赖）
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc build-essential libffi-dev libssl-dev git curl \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖声明文件、许可证与项目源码（license-files 要求 LICENSE / NOTICE 存在）
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src/ ./src/
COPY scripts/sync_contracts_bundle.py ./scripts/

# 构建期从版本化契约站点拉取并校验共享契约包，运行镜像自带契约、无需联网
ARG CONTRACTS_VERSION=0.4.0
ARG CONTRACTS_BASE_URL=https://contracts.helpenx.com
RUN python scripts/sync_contracts_bundle.py \
    --version "${CONTRACTS_VERSION}" \
    --base-url "${CONTRACTS_BASE_URL}"

# 安装全量依赖（full 组），构建镜像所需的 wheel
RUN python -m pip install --upgrade pip setuptools build \
    && pip wheel --no-cache-dir --wheel-dir /app/wheels .[full]


# ==========================================
# 2. 运行阶段 (Runner)
# ==========================================
FROM python:3.11-slim AS runner

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PENSHOT_API__HOST=0.0.0.0 \
    PENSHOT_API__PORT=8000

WORKDIR /app

# 安装运行基础工具
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# 从 builder 复制预编译好的全量依赖包并安装
COPY --from=builder /app/wheels /wheels
RUN python -m pip install --upgrade pip \
    && pip install --no-cache-dir /wheels/* \
    && rm -rf /wheels

# 安全配置：创建 appuser 非 root 专属用户
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# 拷贝全量代码
COPY --chown=appuser:appuser . .

EXPOSE 8000

# 容器健康检查
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD curl -f http://localhost:8000/health || exit 1

# 直接以已安装的 CLI 启动 REST 服务；镜像内不创建虚拟环境、不在启动时联网装依赖
ENTRYPOINT ["penshot", "serve-rest"]