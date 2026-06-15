# ═══════════════════════════════════════════════════════════
# Alpha 搜索引擎 — Docker 镜像
# ═══════════════════════════════════════════════════════════
FROM python:3.13-slim

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ && \
    rm -rf /var/lib/apt/lists/*

# 工作目录
WORKDIR /app

# 先复制依赖文件，利用 Docker 缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制项目文件
COPY web/ ./web/
COPY engine/ ./engine/
COPY tools/ ./tools/
COPY data/ ./data/
COPY docs/ ./docs/

# 创建必要目录
RUN mkdir -p /app/data/analyst4 /app/data/fundamental6

# 环境变量（运行时通过 .env 或 docker-compose 覆盖）
ENV FLASK_SECRET_KEY=change-me
ENV FLASK_DEBUG=0
ENV PORT=5000
ENV PYTHONUNBUFFERED=1

# 暴露端口
EXPOSE 5000

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f http://localhost:5000/login || exit 1

# 启动命令
CMD ["gunicorn", "wsgi:app", \
     "--bind", "0.0.0.0:5000", \
     "--workers", "1", \
     "--threads", "4", \
     "--timeout", "300", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
