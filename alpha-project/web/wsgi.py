"""
WSGI 入口点 — 用于 gunicorn/waitress 生产部署
同时支持 `python wsgi.py` 直接运行和 `gunicorn wsgi:app` WSGI 模式
"""
import os
import sys

# 确保项目根目录在 Python 路径中
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, project_root)
sys.path.insert(0, os.path.join(project_root, 'engine'))
sys.path.insert(0, os.path.join(project_root, 'tools'))

# 切换工作目录到 web 目录
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from app import app, scheduler, _load_scheduled_tasks, _init_lineage_db


def init_app():
    """初始化应用（调度器 + 数据库）"""
    _init_lineage_db()
    _load_scheduled_tasks()
    if not scheduler.running:
        scheduler.start()
        print("⏰ APScheduler 已启动")


# gunicorn --post-fork 钩子
@app.before_request
def _ensure_scheduler():
    """确保调度器已启动（兼容 WSGI 多 worker 场景）"""
    if not scheduler.running:
        try:
            scheduler.start()
        except Exception:
            pass


# 直接运行时初始化
init_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    print(f"🚀 启动 Web 服务器: http://0.0.0.0:{port}")
    app.run(debug=debug, host="0.0.0.0", port=port)
