#!/bin/bash
# ═══════════════════════════════════════════════════════════
# Alpha 搜索引擎 — 一键部署脚本
# 使用方法：chmod +x deploy.sh && ./deploy.sh
# ═══════════════════════════════════════════════════════════

set -e

echo "🚀 Alpha 搜索引擎 — 云端部署"
echo "================================"

# ── 检查 Docker ─────────────────────────────────────────────
if ! command -v docker &> /dev/null; then
    echo "❌ 未安装 Docker，正在安装..."
    curl -fsSL https://get.docker.com | sh
    sudo usermod -aG docker $USER
    echo "✅ Docker 已安装，请重新登录后再次运行此脚本"
    exit 1
fi

if ! command -v docker-compose &> /dev/null && ! docker compose version &> /dev/null; then
    echo "❌ 未安装 docker-compose"
    sudo apt-get install -y docker-compose
fi

# ── 检查 .env 文件 ──────────────────────────────────────────
if [ ! -f .env ]; then
    echo "⚠️  未找到 .env 文件"
    if [ -f .env.example ]; then
        cp .env.example .env
        echo "📝 已从 .env.example 复制为 .env"
        echo ""
        echo "请编辑 .env 文件修改以下敏感配置："
        echo "  - FLASK_SECRET_KEY（随机字符串）"
        echo "  - WEB_PASSWORD（登录密码）"
        echo "  - WQ_EMAIL（WQ Brain 邮箱）"
        echo "  - WQ_PASSWORD（WQ Brain 密码）"
        echo ""
        read -p "按 Enter 继续（已修改 .env）或 Ctrl+C 退出..."
    else
        echo "❌ 缺少 .env.example，请检查项目完整性"
        exit 1
    fi
fi

# ── 生成随机 secret_key（如果还是默认值）──────────────────
if grep -q "change-me-to-a-random-string" .env; then
    NEW_KEY=$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))")
    sed -i "s/change-me-to-a-random-string/$NEW_KEY/" .env
    echo "✅ 已自动生成 FLASK_SECRET_KEY"
fi

# ── 创建必要目录 ────────────────────────────────────────────
mkdir -p data/analyst4 data/fundamental6 logs ssl

# ── 构建并启动 ──────────────────────────────────────────────
echo ""
echo "🔨 构建 Docker 镜像..."
docker compose build --no-cache

echo ""
echo "🚀 启动服务..."
docker compose up -d

# ── 等待健康检查 ────────────────────────────────────────────
echo ""
echo "⏳ 等待服务启动..."
for i in $(seq 1 30); do
    if curl -sf http://localhost:5000/login > /dev/null 2>&1; then
        echo ""
        echo "================================"
        echo "✅ 部署成功！"
        echo ""
        echo "🌐 访问地址: http://$(hostname -I | awk '{print $1}'):5000"
        echo "👤 默认账号: $(grep WEB_USERNAME .env | cut -d= -f2)"
        echo "🔑 默认密码: $(grep WEB_PASSWORD .env | cut -d= -f2)"
        echo ""
        echo "常用命令："
        echo "  查看日志: docker compose logs -f web"
        echo "  重启服务: docker compose restart"
        echo "  停止服务: docker compose down"
        echo "  更新部署: docker compose up -d --build"
        echo "================================"
        exit 0
    fi
    printf "."
    sleep 2
done

echo ""
echo "❌ 服务启动超时，请检查日志："
echo "   docker compose logs web"
exit 1
