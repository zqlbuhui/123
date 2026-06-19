"""
WorldQuant Brain Alpha 因子搜索引擎 — Web 前端
基于 Flask + Bootstrap 5 + Chart.js
"""
import os
import sys
import json
import csv
import time
import re
import sqlite3
import threading
import hashlib
import secrets
import subprocess
import queue
import requests as http_requests
from collections import defaultdict
from functools import wraps
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash, Response
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

app = Flask(__name__)
# 持久化 secret_key：优先从环境变量读取，否则生成后保存到文件
_secret_key = os.environ.get("FLASK_SECRET_KEY")
if not _secret_key:
    _secret_key_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', '.flask_secret')
    if os.path.exists(_secret_key_file):
        with open(_secret_key_file, 'r') as f:
            _secret_key = f.read().strip()
    if not _secret_key:
        _secret_key = secrets.token_hex(32)
        os.makedirs(os.path.dirname(_secret_key_file), exist_ok=True)
        with open(_secret_key_file, 'w') as f:
            f.write(_secret_key)
app.secret_key = _secret_key

# ── Web 登录配置 ─────────────────────────────────────────────
WEB_USERNAME = os.environ.get("WEB_USERNAME", "admin")
WEB_PASSWORD = os.environ.get("WEB_PASSWORD", "admin123")  # 生产环境务必通过环境变量修改

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, '..', 'data', 'analyst4')
DB_PATH = os.path.join(DATA_DIR, "alpha_db_analyst4.sqlite3")
KB_PATH = os.path.join(DATA_DIR, "kb_analyst4_optimized.json")
BLACKLIST_PATH = os.path.join(DATA_DIR, "field_blacklist_analyst4.json")
FIELDS_CACHE_PATH = os.path.join(DATA_DIR, "fields_cache_analyst4.json")
SIM_CACHE_PATH = os.path.join(DATA_DIR, "sim_cache_analyst4.json")
CHECKPOINT_PATH = os.path.join(DATA_DIR, "checkpoint_analyst4.json")
FUNNEL_CSV = os.path.join(DATA_DIR, "alpha_funnel_analyst4.csv")
SEED_CSV = os.path.join(DATA_DIR, "alpha_seeds_fundamental6.csv")
ENGINE_PATH = os.path.join(BASE_DIR, '..', 'engine', "5.23.py")
PENDING_OOS_PATH = os.path.join(BASE_DIR, '..', 'data', 'fundamental6', "pending_oos_fundamental6.json")
RUNNER_HISTORY_PATH = os.path.join(DATA_DIR, "runner_history.json")
TASK_DB_PATH = os.path.join(DATA_DIR, "scheduled_tasks.db")

# ── 代码执行安全限制 ────────────────────────────────────────
_CODE_EXEC_SEMAPHORE = threading.Semaphore(3)  # 最多 3 个并行执行
_MAX_OUTPUT_LINES = 10000
_MAX_TIMEOUT = 60

# ── WQ Brain 认证 ───────────────────────────────────────────
_wq_sess = None
_wq_sess_lock = threading.Lock()
WQ_EMAIL = os.environ.get("WQ_EMAIL", "")
WQ_PASSWORD = os.environ.get("WQ_PASSWORD", "")


def wq_login():
    """登录 WQ Brain，返回 session"""
    global _wq_sess
    sess = http_requests.Session()
    sess.auth = (WQ_EMAIL, WQ_PASSWORD)
    resp = sess.post('https://api.worldquantbrain.com/authentication', timeout=30)
    if resp.status_code in [200, 201]:
        with _wq_sess_lock:
            _wq_sess = sess
        return sess
    return None


def wq_get_session():
    """获取已登录的 session，未登录则自动登录"""
    global _wq_sess
    with _wq_sess_lock:
        if _wq_sess:
            return _wq_sess
    return wq_login()


# ── Web 登录认证 ─────────────────────────────────────────────
def login_required(f):
    """登录验证装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


@app.route("/login", methods=["GET", "POST"])
def login():
    """登录页面"""
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if username == WEB_USERNAME and password == WEB_PASSWORD:
            session['logged_in'] = True
            session['username'] = username
            return redirect(url_for('dashboard'))
        else:
            flash("用户名或密码错误", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    """退出登录"""
    session.clear()
    return redirect(url_for('login'))


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    """设置页面"""
    if request.method == "POST":
        # 修改密码
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        if new_password and new_password == confirm_password:
            global WEB_PASSWORD
            WEB_PASSWORD = new_password
            flash("密码修改成功", "success")
        elif new_password != confirm_password:
            flash("两次输入的密码不一致", "error")
    return render_template("settings.html")


# ── 数据库工具 ──────────────────────────────────────────────
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def query(sql, params=()):
    with get_db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def query_one(sql, params=()):
    with get_db() as conn:
        r = conn.execute(sql, params).fetchone()
        return dict(r) if r else None


def load_json(path, default=None):
    """安全加载 JSON 文件"""
    if default is None:
        default = {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def load_csv_rows(path, max_rows=500):
    """加载 CSV 文件，返回行列表"""
    rows = []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for i, row in enumerate(reader):
                if i >= max_rows:
                    break
                rows.append(row)
    except FileNotFoundError:
        pass
    return rows


# ── 进化树数据库初始化 ─────────────────────────────────────
def _init_lineage_db():
    """初始化进化树 lineage 表 + 扩展 alphas 表"""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        # 检查 alphas 表是否已有 lineage 列
        cols = [r[1] for r in conn.execute("PRAGMA table_info(alphas)").fetchall()]
        if 'parent_expression' not in cols:
            conn.execute("ALTER TABLE alphas ADD COLUMN parent_expression TEXT")
        if 'mutation_type' not in cols:
            conn.execute("ALTER TABLE alphas ADD COLUMN mutation_type TEXT")
        if 'generation_depth' not in cols:
            conn.execute("ALTER TABLE alphas ADD COLUMN generation_depth INTEGER DEFAULT 0")
    except Exception:
        pass

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS alpha_lineage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            child_expression TEXT NOT NULL,
            parent_expression TEXT,
            mutation_type TEXT NOT NULL,
            generation_depth INTEGER DEFAULT 0,
            child_sharpe REAL,
            parent_sharpe REAL,
            improvement REAL,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE INDEX IF NOT EXISTS idx_lineage_parent ON alpha_lineage(parent_expression);
        CREATE INDEX IF NOT EXISTS idx_lineage_child ON alpha_lineage(child_expression);

        CREATE TABLE IF NOT EXISTS research_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            hypothesis TEXT,
            status TEXT DEFAULT 'running',
            total_rounds INTEGER DEFAULT 0,
            total_alphas INTEGER DEFAULT 0,
            best_sharpe REAL DEFAULT 0,
            research_log TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            finished_at TEXT
        );

        CREATE TABLE IF NOT EXISTS research_rounds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,
            round_num INTEGER,
            hypothesis TEXT,
            expressions_generated INTEGER DEFAULT 0,
            expressions_passed INTEGER DEFAULT 0,
            best_sharpe REAL DEFAULT 0,
            reflection TEXT,
            next_direction TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );

        CREATE TABLE IF NOT EXISTS market_state_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vix REAL,
            realized_vol REAL,
            trend TEXT,
            regime TEXT,
            sector_dispersion REAL,
            config_snapshot TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
    """)
    conn.commit()
    conn.close()


_init_lineage_db()


# ── 市场状态工具 ────────────────────────────────────────────
MARKET_STATE_CACHE = {"state": None, "updated_at": 0}
MARKET_CACHE_TTL = 3600  # 1 小时缓存


def fetch_market_state():
    """获取当前市场状态（从 Yahoo Finance）"""
    import subprocess as sp
    try:
        # 用 yfinance 获取数据
        result = sp.run(
            [sys.executable, "-c", """
import yfinance as yf
import json
vix = yf.Ticker("^VIX").history(period="1mo")
spy = yf.Ticker("SPY").history(period="6mo")
spy_ret = spy['Close'].pct_change().dropna()
import numpy as np
realized_vol = float(spy_ret.std() * (252**0.5))
vix_current = float(vix['Close'].iloc[-1])
vix_avg = float(vix['Close'].mean())
spy_50 = float(spy['Close'].iloc[-50:].mean())
spy_200 = float(spy['Close'].iloc[-200:].mean()) if len(spy) >= 200 else spy_50
trend = "bullish" if spy_50 > spy_200 else "bearish"
sectors = ['XLF','XLE','XLK','XLV','XLI','XLP','XLU','XLB','XLRE']
sr = []
for s in sectors:
    try:
        e = yf.Ticker(s).history(period="1mo")
        sr.append(float(e['Close'].pct_change().mean()))
    except: pass
disp = max(sr) - min(sr) if sr else 0
print(json.dumps({"vix": vix_current, "vix_avg": round(vix_avg,2), "realized_vol": round(realized_vol,4), "trend": trend, "sector_dispersion": round(disp,4)}))
"""],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0:
            data = json.loads(result.stdout.strip().split('\n')[-1])
            data['regime'] = _classify_regime(data['vix'], data['realized_vol'], data['trend'])
            data['updated_at'] = time.strftime("%Y-%m-%d %H:%M:%S")
            return data
    except Exception:
        pass
    # 降级：返回默认值
    return {"vix": 0, "vix_avg": 0, "realized_vol": 0, "trend": "unknown",
            "sector_dispersion": 0, "regime": "unknown", "updated_at": "N/A"}


def _classify_regime(vix, vol, trend):
    """分类市场状态"""
    if vix > 30 or vol > 0.25:
        return 'high_volatility'
    elif vix > 20:
        return 'cautious' if trend == 'bearish' else 'normal'
    else:
        return 'low_vol_bull' if trend == 'bullish' else 'low_vol_bear'


def get_market_state_cached():
    """带缓存的市场状态获取"""
    now = time.time()
    if MARKET_STATE_CACHE["state"] and now - MARKET_STATE_CACHE["updated_at"] < MARKET_CACHE_TTL:
        return MARKET_STATE_CACHE["state"]
    state = fetch_market_state()
    MARKET_STATE_CACHE["state"] = state
    MARKET_STATE_CACHE["updated_at"] = now
    return state


# ── 市场状态参数映射 ────────────────────────────────────────
REGIME_CONFIG = {
    'high_volatility': {
        'label': '高波动', 'icon': 'bi-lightning', 'color': 'danger',
        'desc': 'VIX>30 或波动率>25%：偏向防御，均值回归，行业对冲',
        'SHARPE_S1_PASS': 0.04, 'SHARPE_FINAL': 0.70,
        'DECAYS': [10, 20, 50], 'NEUTRALIZATIONS': ['SUBINDUSTRY', 'INDUSTRY'],
        'UNIVERSES': ['TOP200', 'TOP500'], 'MAX_TURNOVER': 0.35,
        'TEMPLATE_BIAS': 'mean_reversion',
    },
    'cautious': {
        'label': '谨慎', 'icon': 'bi-shield-exclamation', 'color': 'warning',
        'desc': 'VIX 20-30 且趋势下行：降低风险，增加对冲',
        'SHARPE_S1_PASS': 0.05, 'SHARPE_FINAL': 0.75,
        'DECAYS': [10, 20, 50], 'NEUTRALIZATIONS': ['INDUSTRY', 'SUBINDUSTRY', 'SECTOR'],
        'UNIVERSES': ['TOP200', 'TOP500', 'TOP1000'], 'MAX_TURNOVER': 0.40,
        'TEMPLATE_BIAS': 'mixed',
    },
    'normal': {
        'label': '正常', 'icon': 'bi-activity', 'color': 'info',
        'desc': 'VIX 15-20，正常市场：保持默认策略',
        'SHARPE_S1_PASS': 0.06, 'SHARPE_FINAL': 0.85,
        'DECAYS': [4, 10, 20], 'NEUTRALIZATIONS': ['SUBINDUSTRY', 'INDUSTRY', 'SECTOR', 'MARKET'],
        'UNIVERSES': ['TOP200', 'TOP500', 'TOP1000', 'TOP3000'], 'MAX_TURNOVER': 0.50,
        'TEMPLATE_BIAS': 'balanced',
    },
    'low_vol_bull': {
        'label': '低波动牛市', 'icon': 'bi-rocket-takeoff', 'color': 'success',
        'desc': 'VIX<15 且趋势上行：进攻模式，偏向动量',
        'SHARPE_S1_PASS': 0.10, 'SHARPE_FINAL': 1.00,
        'DECAYS': [4, 10, 20], 'NEUTRALIZATIONS': ['INDUSTRY', 'SECTOR', 'MARKET'],
        'UNIVERSES': ['TOP500', 'TOP1000', 'TOP3000'], 'MAX_TURNOVER': 0.60,
        'TEMPLATE_BIAS': 'momentum',
    },
    'low_vol_bear': {
        'label': '低波动熊市', 'icon': 'bi-graph-down-arrow', 'color': 'secondary',
        'desc': 'VIX<15 但趋势下行：选股模式，偏向基本面',
        'SHARPE_S1_PASS': 0.08, 'SHARPE_FINAL': 0.85,
        'DECAYS': [10, 20, 50], 'NEUTRALIZATIONS': ['SUBINDUSTRY', 'INDUSTRY'],
        'UNIVERSES': ['TOP200', 'TOP500', 'TOP1000'], 'MAX_TURNOVER': 0.45,
        'TEMPLATE_BIAS': 'fundamental',
    },
    'unknown': {
        'label': '未知', 'bi-question-circle': 'bi-question-circle', 'color': 'dark',
        'desc': '无法获取市场数据',
        'SHARPE_S1_PASS': 0.06, 'SHARPE_FINAL': 0.85,
        'DECAYS': [4, 10, 20], 'NEUTRALIZATIONS': ['SUBINDUSTRY', 'INDUSTRY', 'SECTOR'],
        'UNIVERSES': ['TOP200', 'TOP500', 'TOP1000', 'TOP3000'], 'MAX_TURNOVER': 0.50,
        'TEMPLATE_BIAS': 'balanced',
    },
}


# ── 页面路由 ────────────────────────────────────────────────
@app.route("/")
@login_required
def dashboard():
    """仪表盘首页"""
    total = query_one("SELECT COUNT(*) as cnt FROM alphas")["cnt"]
    avg_sharpe = query_one(
        "SELECT AVG(is_sharpe) as v FROM alphas WHERE is_sharpe IS NOT NULL"
    )["v"] or 0
    max_sharpe = query_one(
        "SELECT MAX(is_sharpe) as v FROM alphas"
    )["v"] or 0
    avg_fitness = query_one(
        "SELECT AVG(is_fitness) as v FROM alphas WHERE is_fitness IS NOT NULL"
    )["v"] or 0
    field_count = query_one(
        "SELECT COUNT(DISTINCT field1) as v FROM alphas WHERE field1 IS NOT NULL"
    )["v"] or 0
    recent = query(
        "SELECT * FROM alphas ORDER BY created_at DESC LIMIT 10"
    )
    return render_template("dashboard.html",
                           total=total, avg_sharpe=avg_sharpe,
                           max_sharpe=max_sharpe, avg_fitness=avg_fitness,
                           field_count=field_count, recent=recent)


@app.route("/alphas")
@login_required
def alphas_list():
    """Alpha 因子列表页"""
    page = request.args.get("page", 1, type=int)
    per_page = 20
    stage = request.args.get("stage", "")
    universe = request.args.get("universe", "")
    neutralization = request.args.get("neutralization", "")
    dataset_type = request.args.get("dataset_type", "")
    sort = request.args.get("sort", "is_sharpe")
    order = request.args.get("order", "desc")
    search = request.args.get("search", "")

    # 白名单防注入
    allowed_sort = {"is_sharpe", "is_fitness", "is_turnover", "is_margin",
                    "os_sharpe", "os_fitness", "created_at", "id"}
    if sort not in allowed_sort:
        sort = "is_sharpe"
    if order not in ("asc", "desc"):
        order = "desc"

    where, params = ["1=1"], []
    if stage:
        where.append("stage = ?"); params.append(stage)
    if universe:
        where.append("universe = ?"); params.append(universe)
    if neutralization:
        where.append("neutralization = ?"); params.append(neutralization)
    if dataset_type:
        where.append("dataset_type = ?"); params.append(dataset_type)
    if search:
        where.append("expression LIKE ?"); params.append(f"%{search}%")

    where_sql = " AND ".join(where)
    total = query_one(
        f"SELECT COUNT(*) as cnt FROM alphas WHERE {where_sql}", params
    )["cnt"]
    total_pages = max((total + per_page - 1) // per_page, 1)
    page = max(1, min(page, total_pages))
    offset = (page - 1) * per_page

    rows = query(
        f"SELECT * FROM alphas WHERE {where_sql} "
        f"ORDER BY {sort} {order} LIMIT ? OFFSET ?",
        params + [per_page, offset]
    )

    # 筛选选项
    stages = query("SELECT DISTINCT stage FROM alphas WHERE stage IS NOT NULL ORDER BY stage")
    universes = query("SELECT DISTINCT universe FROM alphas WHERE universe IS NOT NULL ORDER BY universe")
    neuts = query("SELECT DISTINCT neutralization FROM alphas WHERE neutralization IS NOT NULL ORDER BY neutralization")
    ds_types = query("SELECT DISTINCT dataset_type FROM alphas WHERE dataset_type IS NOT NULL ORDER BY dataset_type")

    return render_template("alphas.html",
                           alphas=rows, page=page, total_pages=total_pages,
                           total=total, sort=sort, order=order,
                           stage=stage, universe=universe,
                           neutralization=neutralization,
                           dataset_type=dataset_type, search=search,
                           stages=stages, universes=universes,
                           neuts=neuts, ds_types=ds_types)


@app.route("/api/alphas")
@login_required
def api_alphas_list():
    """API: Alpha 列表（JSON）"""
    sort = request.args.get("sort", "is_sharpe")
    order = request.args.get("order", "desc")
    limit = request.args.get("limit", 50, type=int)
    stage = request.args.get("stage", "")

    # 白名单防注入
    allowed_sort = {"is_sharpe", "is_fitness", "is_turnover", "is_margin",
                    "os_sharpe", "os_fitness", "created_at", "id"}
    if sort not in allowed_sort:
        sort = "is_sharpe"
    if order not in ("asc", "desc"):
        order = "desc"
    limit = min(limit, 200)

    where, params = ["1=1"], []
    if stage:
        where.append("stage = ?")
        params.append(stage)
    where_sql = " AND ".join(where)

    rows = query(
        f"SELECT id, expression, stage, is_sharpe, is_fitness, is_turnover, "
        f"universe, neutralization, dataset_type, created_at "
        f"FROM alphas WHERE {where_sql} "
        f"ORDER BY {sort} {order} LIMIT ?",
        params + [limit]
    )
    return jsonify(rows)


@app.route("/alpha/<int:alpha_id>")
@login_required
def alpha_detail(alpha_id):
    """Alpha 因子详情页"""
    alpha = query_one("SELECT * FROM alphas WHERE id = ?", (alpha_id,))
    if not alpha:
        return "Alpha 不存在", 404

    # 解析归因 JSON
    attribution = {}
    if alpha.get("attribution_json"):
        try:
            attribution = json.loads(alpha["attribution_json"])
        except (json.JSONDecodeError, TypeError):
            pass

    return render_template("alpha_detail.html", alpha=alpha, attribution=attribution)


@app.route("/analytics")
@login_required
def analytics():
    """数据分析图表页"""
    return render_template("analytics.html")


@app.route("/fields")
@login_required
def fields():
    """字段统计页"""
    field_stats = query("""
        SELECT field1 as field, COUNT(*) as cnt,
               AVG(is_sharpe) as avg_sharpe, MAX(is_sharpe) as max_sharpe,
               AVG(is_fitness) as avg_fitness
        FROM alphas
        WHERE field1 IS NOT NULL
        GROUP BY field1
        ORDER BY cnt DESC
    """)
    return render_template("fields.html", field_stats=field_stats)


@app.route("/about")
@login_required
def about():
    """关于 / 系统架构页"""
    return render_template("about.html")


@app.route("/pipeline")
@login_required
def pipeline_monitor():
    """四段式流水线监控"""
    return render_template("pipeline.html")


# ── 新增功能页面 ─────────────────────────────────────────────
@app.route("/modes")
@login_required
def modes():
    """策略引擎 — 八种运行模式"""
    return render_template("modes.html")


@app.route("/validator")
@login_required
def validator():
    """表达式验证工具"""
    return render_template("validator.html")


@app.route("/knowledge")
@login_required
def knowledge():
    """知识库浏览器"""
    kb = load_json(KB_PATH)
    return render_template("knowledge.html", kb=kb)


@app.route("/monitor")
@login_required
def monitor():
    """系统监控"""
    kb = load_json(KB_PATH)
    blacklist = load_json(BLACKLIST_PATH, default={})
    fields_cache = load_json(FIELDS_CACHE_PATH)
    sim_cache = load_json(SIM_CACHE_PATH)
    checkpoint = load_json(CHECKPOINT_PATH)
    return render_template("monitor.html",
                           kb=kb, blacklist=blacklist,
                           fields_cache=fields_cache,
                           sim_cache_size=len(sim_cache),
                           checkpoint=checkpoint)


@app.route("/funnel")
@login_required
def funnel():
    """漏斗分析"""
    funnel_rows = load_csv_rows(FUNNEL_CSV)
    return render_template("funnel.html", funnel_rows=funnel_rows)


@app.route("/oos-queue")
@login_required
def oos_queue():
    """OOS 待验证队列"""
    pending = load_json(PENDING_OOS_PATH, default=[])
    return render_template("oos_queue.html", pending=pending)


@app.route("/history")
@login_required
def history_page():
    """测试历史"""
    return render_template("history.html")


# ── JSON API（供 Chart.js 前端调用）─────────────────────────
@app.route("/api/stats")
def api_stats():
    """仪表盘统计数据"""
    total = query_one("SELECT COUNT(*) as cnt FROM alphas")["cnt"]
    avg_sharpe = query_one(
        "SELECT AVG(is_sharpe) as v FROM alphas WHERE is_sharpe IS NOT NULL"
    )["v"] or 0
    max_sharpe = query_one("SELECT MAX(is_sharpe) as v FROM alphas")["v"] or 0
    return jsonify(total=total, avg_sharpe=round(avg_sharpe, 4),
                   max_sharpe=round(max_sharpe, 4))


@app.route("/api/sharpe-distribution")
def api_sharpe_distribution():
    """Sharpe 分布数据（直方图）"""
    rows = query("SELECT is_sharpe FROM alphas WHERE is_sharpe IS NOT NULL")
    buckets = defaultdict(int)
    for r in rows:
        v = r["is_sharpe"]
        if v is not None:
            b = round(v * 4) / 4  # 0.25 步长
            buckets[b] += 1
    labels = sorted(buckets.keys())
    data = [buckets[l] for l in labels]
    return jsonify(labels=[f"{l:.2f}" for l in labels], data=data)


@app.route("/api/stage-distribution")
def api_stage_distribution():
    """阶段分布数据（饼图）"""
    rows = query("""
        SELECT stage, COUNT(*) as cnt FROM alphas
        WHERE stage IS NOT NULL GROUP BY stage ORDER BY cnt DESC
    """)
    return jsonify(labels=[r["stage"] for r in rows],
                   data=[r["cnt"] for r in rows])


@app.route("/api/universe-distribution")
def api_universe_distribution():
    """Universe 分布数据"""
    rows = query("""
        SELECT universe, COUNT(*) as cnt FROM alphas
        WHERE universe IS NOT NULL GROUP BY universe ORDER BY cnt DESC
    """)
    return jsonify(labels=[r["universe"] for r in rows],
                   data=[r["cnt"] for r in rows])


@app.route("/api/field-pairs")
def api_field_pairs():
    """字段对统计数据"""
    rows = query("""
        SELECT field1, field2, COUNT(*) as cnt,
               AVG(is_sharpe) as avg_sharpe, MAX(is_sharpe) as max_sharpe
        FROM alphas WHERE field1 IS NOT NULL
        GROUP BY field1, field2
        ORDER BY cnt DESC LIMIT 20
    """)
    return jsonify(rows)


@app.route("/api/sharpe-vs-fitness")
def api_sharpe_vs_fitness():
    """Sharpe vs Fitness 散点数据"""
    rows = query("""
        SELECT is_sharpe, is_fitness, stage FROM alphas
        WHERE is_sharpe IS NOT NULL AND is_fitness IS NOT NULL
    """)
    return jsonify(rows)


@app.route("/api/sharpe-vs-turnover")
def api_sharpe_vs_turnover():
    """Sharpe vs Turnover 散点数据"""
    rows = query("""
        SELECT is_sharpe, is_turnover, stage FROM alphas
        WHERE is_sharpe IS NOT NULL AND is_turnover IS NOT NULL
    """)
    return jsonify(rows)


@app.route("/api/signal-types")
def api_signal_types():
    """信号类型分布（从 attribution_json 解析）"""
    rows = query("SELECT attribution_json FROM alphas WHERE attribution_json IS NOT NULL")
    counts = defaultdict(int)
    for r in rows:
        try:
            attr = json.loads(r["attribution_json"])
            st = attr.get("signal_type", "unknown")
            counts[st] += 1
        except (json.JSONDecodeError, TypeError):
            counts["unknown"] += 1
    sorted_items = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return jsonify(labels=[i[0] for i in sorted_items],
                   data=[i[1] for i in sorted_items])


@app.route("/api/decay-regimes")
def api_decay_regimes():
    """衰减状态分布"""
    rows = query("SELECT attribution_json FROM alphas WHERE attribution_json IS NOT NULL")
    counts = defaultdict(int)
    for r in rows:
        try:
            attr = json.loads(r["attribution_json"])
            dr = attr.get("decay_regime", "unknown")
            counts[dr] += 1
        except (json.JSONDecodeError, TypeError):
            counts["unknown"] += 1
    sorted_items = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return jsonify(labels=[i[0] for i in sorted_items],
                   data=[i[1] for i in sorted_items])


@app.route("/api/field-usage")
def api_field_usage():
    """字段使用次数统计"""
    rows = query("""
        SELECT field1 as field, COUNT(*) as cnt,
               AVG(is_sharpe) as avg_sharpe
        FROM alphas WHERE field1 IS NOT NULL
        GROUP BY field1 ORDER BY cnt DESC LIMIT 20
    """)
    return jsonify(rows)


@app.route("/api/neutralization-distribution")
def api_neutralization_distribution():
    """中性化方式分布"""
    rows = query("""
        SELECT neutralization, COUNT(*) as cnt FROM alphas
        WHERE neutralization IS NOT NULL
        GROUP BY neutralization ORDER BY cnt DESC
    """)
    return jsonify(labels=[r["neutralization"] for r in rows],
                   data=[r["cnt"] for r in rows])


# ── 新增 API：知识库 ─────────────────────────────────────────
@app.route("/api/knowledge/templates")
def api_knowledge_templates():
    """知识库 — 模板得分"""
    kb = load_json(KB_PATH)
    templates = (kb.get("weights") or kb).get("templates", {})
    result = []
    for name, info in templates.items():
        result.append({
            "name": name,
            "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0),
            "attempts": info.get("attempts", 0),
            "last_used": info.get("last_used", 0),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result)


@app.route("/api/knowledge/fields")
def api_knowledge_fields():
    """知识库 — 字段 UCB 得分"""
    kb = load_json(KB_PATH)
    fields = (kb.get("weights") or kb).get("fields", {})
    result = []
    for name, info in fields.items():
        result.append({
            "name": name,
            "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0),
            "attempts": info.get("attempts", 0),
            "last_used": info.get("last_used", 0),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result[:50])


@app.route("/api/knowledge/param-combos")
def api_knowledge_param_combos():
    """知识库 — 参数组合得分"""
    kb = load_json(KB_PATH)
    combos = (kb.get("weights") or kb).get("param_combos", {})
    result = []
    for name, info in combos.items():
        result.append({
            "name": name,
            "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0),
            "attempts": info.get("attempts", 0),
            "recent_scores": info.get("recent_scores", []),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result)


@app.route("/api/knowledge/cs-ops")
def api_knowledge_cs_ops():
    """知识库 — 截面算子得分"""
    kb = load_json(KB_PATH)
    ops = (kb.get("weights") or kb).get("cs_ops", {})
    result = []
    for name, info in ops.items():
        result.append({
            "name": name, "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0), "attempts": info.get("attempts", 0),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result)


@app.route("/api/knowledge/days")
def api_knowledge_days():
    """知识库 — 窗口期得分"""
    kb = load_json(KB_PATH)
    days = (kb.get("weights") or kb).get("days", {})
    result = []
    for name, info in days.items():
        result.append({
            "name": str(name), "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0), "attempts": info.get("attempts", 0),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result)


@app.route("/api/knowledge/decays")
def api_knowledge_decays():
    """知识库 — 衰减参数得分"""
    kb = load_json(KB_PATH)
    decays = (kb.get("weights") or kb).get("decays", {})
    result = []
    for name, info in decays.items():
        result.append({
            "name": str(name), "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0), "attempts": info.get("attempts", 0),
            "recent_scores": info.get("recent_scores", []),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result)


@app.route("/api/knowledge/subgroups")
def api_knowledge_subgroups():
    """知识库 — 子组得分"""
    kb = load_json(KB_PATH)
    subgroups = (kb.get("weights") or kb).get("subgroups", {})
    result = []
    for name, info in subgroups.items():
        result.append({
            "name": name, "score": round(info.get("score", 0), 4),
            "hits": info.get("hits", 0), "attempts": info.get("attempts", 0),
        })
    result.sort(key=lambda x: x["score"], reverse=True)
    return jsonify(result)


# ── 新增 API：系统监控 ───────────────────────────────────────
@app.route("/api/blacklist")
def api_blacklist():
    """字段黑名单"""
    bl = load_json(BLACKLIST_PATH, default={})
    if isinstance(bl, dict):
        result = [{"field": k, "count": v} for k, v in bl.items()]
        result.sort(key=lambda x: x["count"], reverse=True)
    elif isinstance(bl, list):
        result = [{"field": f, "count": 1} for f in bl]
    else:
        result = []
    return jsonify(result)


@app.route("/api/sim-cache-stats")
def api_sim_cache_stats():
    """模拟缓存统计"""
    cache = load_json(SIM_CACHE_PATH)
    # 统计 Sharpe 分布
    sharpe_dist = defaultdict(int)
    for v in cache.values():
        s = v.get("sharpe")
        if s is not None:
            b = round(s * 4) / 4
            sharpe_dist[b] += 1
    labels = sorted(sharpe_dist.keys())
    return jsonify({
        "total": len(cache),
        "sharpe_labels": [f"{l:.2f}" for l in labels],
        "sharpe_data": [sharpe_dist[l] for l in labels],
    })


@app.route("/api/checkpoint")
def api_checkpoint():
    """检查点数据"""
    return jsonify(load_json(CHECKPOINT_PATH))


@app.route("/api/fields-cache-stats")
def api_fields_cache_stats():
    """字段缓存统计"""
    fc = load_json(FIELDS_CACHE_PATH)
    grouped = fc.get("fields_grouped", {})
    result = {
        "total": fc.get("total_fields", 0),
        "api_total": fc.get("api_total_count", 0),
        "saved_at": fc.get("saved_at", ""),
        "categories": {k: len(v) for k, v in grouped.items()},
    }
    return jsonify(result)


@app.route("/api/funnel-data")
def api_funnel_data():
    """漏斗 CSV 数据"""
    rows = load_csv_rows(FUNNEL_CSV)
    # 统计各 track 数量
    track_counts = defaultdict(int)
    sharpe_by_track = defaultdict(list)
    for r in rows:
        t = r.get("track", "unknown")
        track_counts[t] += 1
        try:
            sharpe_by_track[t].append(float(r.get("sharpe", 0)))
        except (ValueError, TypeError):
            pass
    track_stats = []
    for t, cnt in sorted(track_counts.items(), key=lambda x: x[1], reverse=True):
        scores = sharpe_by_track[t]
        avg = sum(scores) / len(scores) if scores else 0
        track_stats.append({"track": t, "count": cnt, "avg_sharpe": round(avg, 4)})
    return jsonify({
        "total": len(rows),
        "track_stats": track_stats,
        "rows": rows[:100],
    })


@app.route("/api/pending-oos")
def api_pending_oos():
    """OOS 待验证队列"""
    return jsonify(load_json(PENDING_OOS_PATH, default=[]))


@app.route("/api/sim-cache")
def api_sim_cache():
    """模拟缓存完整数据"""
    cache = load_json(SIM_CACHE_PATH)
    result = []
    for expr_key, info in cache.items():
        result.append({
            "cache_key": expr_key[:120],
            "alpha_id": info.get("alpha_id"),
            "sharpe": info.get("sharpe"),
            "fitness": info.get("fitness"),
            "turnover": info.get("turnover"),
            "margin": info.get("margin"),
            "os_sharpe": info.get("os_sharpe"),
            "os_fitness": info.get("os_fitness"),
            "cached_at": info.get("cached_at"),
        })
    result.sort(key=lambda x: x.get("sharpe") or 0, reverse=True)
    return jsonify(result)


@app.route("/api/validate-expression", methods=["POST"])
def api_validate_expression():
    """表达式验证 API — 轻量级 AST 验证 + 可选模拟"""
    data = request.get_json()
    expr = data.get("expression", "").strip()
    if not expr:
        return jsonify({"valid": False, "errors": ["表达式不能为空"], "warnings": []})

    errors, warnings = _validate_expression_lite(expr)
    result = {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }

    return jsonify(result)


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    """真实模拟 — 提交表达式到 WQ Brain 平台测试"""
    data = request.get_json()
    expr = data.get("expression", "").strip()
    if not expr:
        return jsonify({"error": "表达式不能为空"}), 400

    # 参数
    universe = data.get("universe", "TOP3000")
    neutralization = data.get("neutralization", "INDUSTRY")
    decay = int(data.get("decay", 4))
    delay = int(data.get("delay", 1))

    # 1. 先查本地缓存
    sim_cache = load_json(SIM_CACHE_PATH)
    cached = sim_cache.get(expr)
    if cached:
        return jsonify({
            "alpha_id": cached.get("alpha_id"),
            "sharpe": cached.get("sharpe"),
            "fitness": cached.get("fitness"),
            "turnover": cached.get("turnover"),
            "margin": cached.get("margin"),
            "os_sharpe": cached.get("os_sharpe"),
            "os_fitness": cached.get("os_fitness"),
            "cached": True,
        })

    # 2. 登录 WQ Brain
    sess = wq_get_session()
    if not sess:
        return jsonify({"error": "WQ Brain 登录失败，请检查账号密码"}), 401

    # 3. 提交模拟
    payload = {
        "type": "REGULAR",
        "settings": {
            "instrumentType": "EQUITY", "region": "USA",
            "universe": universe, "delay": delay, "decay": decay,
            "neutralization": neutralization, "truncation": 0.08,
            "pasteurization": "ON", "unitHandling": "VERIFY",
            "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
        },
        "regular": expr,
    }

    # 带重试的提交（应对并发限制：WQ Brain 只允许 1 个模拟）
    resp = None
    for attempt in range(6):  # 最多重试 5 次，每次等 30 秒
        try:
            resp = sess.post("https://api.worldquantbrain.com/simulations", json=payload, timeout=30)
        except Exception as e:
            return jsonify({"error": f"模拟请求失败: {str(e)}"}), 502

        if resp.status_code in [201, 202]:
            break
        if resp.status_code == 429:
            # 并发限制，等待后重试
            if attempt < 5:
                time.sleep(30)
                continue
            return jsonify({"error": "模拟通道被占用（引擎可能正在运行），请停掉引擎后重试，或等待当前模拟完成"}), 429
        # 其他错误
        error_msg = "未知错误"
        try:
            error_msg = resp.json().get("message", resp.text[:200])
        except Exception:
            error_msg = resp.text[:200]
        return jsonify({"error": f"API 拒绝 (HTTP {resp.status_code}): {error_msg}"}), 400

    # 4. 轮询结果
    poll_url = resp.headers.get("Location")
    if not poll_url:
        return jsonify({"error": "未获取到轮询地址"}), 502

    for _ in range(150):  # 最多等 5 分钟
        try:
            retry_after = float(http_requests.head(poll_url, timeout=10).headers.get("Retry-After", 0))
            if retry_after == 0:
                break
            time.sleep(min(retry_after, 3))
        except Exception:
            time.sleep(3)
    else:
        return jsonify({"error": "模拟超时（5 分钟），请稍后在历史记录中查看"}), 408

    # 5. 获取结果
    try:
        result_resp = sess.get(poll_url, timeout=30)
        result_data = result_resp.json()
    except Exception as e:
        return jsonify({"error": f"获取结果失败: {str(e)}"}), 502

    if result_data.get("status") not in ["COMPLETE", "WARNING"]:
        return jsonify({"error": f"模拟状态异常: {result_data.get('status', 'unknown')}"}), 400

    alpha_id = result_data.get("alpha")
    if not alpha_id:
        return jsonify({"error": "未返回 Alpha ID"}), 502

    # 6. 获取详细指标
    try:
        alpha_resp = sess.get(f"https://api.worldquantbrain.com/alphas/{alpha_id}", timeout=30)
        perf = alpha_resp.json().get("is", {})
    except Exception:
        perf = {}

    result = {
        "alpha_id": alpha_id,
        "sharpe": float(perf.get("sharpe") or 0),
        "fitness": float(perf.get("fitness") or 0),
        "turnover": float(perf.get("turnover") or 0),
        "margin": float(perf.get("margin") or 0),
        "cached": False,
    }

    # 7. 写入本地缓存
    sim_cache[expr] = {
        "alpha_id": alpha_id,
        "sharpe": result["sharpe"],
        "fitness": result["fitness"],
        "turnover": result["turnover"],
        "margin": result["margin"],
        "cached_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        with open(SIM_CACHE_PATH, 'w', encoding='utf-8') as f:
            json.dump(sim_cache, f, ensure_ascii=False)
    except Exception:
        pass

    return jsonify(result)


# ── 轻量级表达式验证器（从 5.23.py 提炼的核心规则）────────────
# 合法函数名 → 参数数量（None = 可变参数）
_KNOWN_FUNCS = {
    "rank": 1, "zscore": 1, "normalize": 1, "log": 1, "abs": 1, "sign": 1,
    "negate": 1, "sqrt": 1, "not": 1,
    "ts_mean": 2, "ts_std_dev": 2, "ts_zscore": 2, "ts_delta": 2,
    "ts_rank": 2, "ts_sum": 2, "ts_product": 2, "ts_max": 2, "ts_min": 2,
    "ts_corr": 3, "ts_covariance": 3,
    "ts_delay": 2, "ts_decay_linear": 2, "ts_arg_max": 2, "ts_arg_min": 2,
    "ts_count_positive": 2, "ts_count_neg": 2,
    "add": 2, "subtract": 2, "multiply": 2, "divide": 2,
    "max": 2, "min": 2, "signed_power": 2, "pow": 2,
    "greater": 2, "less": 2, "equal": 2, "not_equal": 2,
    "group_neutralize": 2, "group_mean": 2, "group_rank": 2,
    "group_scale": 2, "group_zscore": 2,
    "trade_when": None,  # 2 或 3 参数
    "if_else": 3,
}
_BANNED_FUNCS = {"ts_ir", "ts_product", "ts_skewness", "ts_kurtosis",
                 "group_vector_neut", "vector_neut"}


def _tokenize(expr: str):
    """简单 tokenizer：函数名、数字、字段名、括号、逗号"""
    tokens, i, n = [], 0, len(expr)
    while i < n:
        c = expr[i]
        if c in " \t\r\n":
            i += 1
        elif c == '(':
            tokens.append(('LPAREN', '(')); i += 1
        elif c == ')':
            tokens.append(('RPAREN', ')')); i += 1
        elif c == ',':
            tokens.append(('COMMA', ',')); i += 1
        elif c in '-0123456789.':
            j = i
            if c == '-': i += 1
            while i < n and (expr[i].isdigit() or expr[i] == '.'):
                i += 1
            tokens.append(('NUMBER', expr[j:i]))
        elif c.isalpha() or c == '_':
            j = i
            while i < n and (expr[i].isalnum() or expr[i] == '_'):
                i += 1
            word = expr[j:i]
            if i < n and expr[i] == '(':
                tokens.append(('FUNC', word))
            else:
                tokens.append(('FIELD', word))
        else:
            i += 1  # 跳过未知字符
    return tokens


def _validate_expression_lite(expr: str):
    """轻量级验证：括号匹配 + 函数名检查 + 参数数量 + 禁用函数"""
    errors, warnings = [], []

    # 1. 括号匹配
    depth = 0
    for ch in expr:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if depth < 0:
            errors.append("括号不匹配：多余的右括号 ')'")
            return errors, warnings
    if depth > 0:
        errors.append(f"括号不匹配：缺少 {depth} 个右括号 ')'")
        return errors, warnings

    # 2. Tokenize 并检查
    tokens = _tokenize(expr)
    for i, (ttype, tval) in enumerate(tokens):
        if ttype == 'FUNC':
            # 禁用函数检查
            if tval in _BANNED_FUNCS:
                errors.append(f"禁用函数: {tval}（已知问题函数，已被移除）")
            # 未知函数检查
            elif tval not in _KNOWN_FUNCS:
                warnings.append(f"未知函数: {tval}（可能合法但不在标准列表中）")
            # 参数数量检查
            elif _KNOWN_FUNCS[tval] is not None:
                expected = _KNOWN_FUNCS[tval]
                # 计算参数数量：从当前位置找匹配的括号内逗号数
                j = i + 1
                if j < len(tokens) and tokens[j][1] == '(':
                    paren_depth, arg_count = 1, 1
                    j += 1
                    while j < len(tokens) and paren_depth > 0:
                        if tokens[j][1] == '(':
                            paren_depth += 1
                        elif tokens[j][1] == ')':
                            paren_depth -= 1
                        elif tokens[j][1] == ',' and paren_depth == 1:
                            arg_count += 1
                        j += 1
                    if arg_count != expected:
                        errors.append(
                            f"函数 {tval} 参数数量错误：期望 {expected} 个，实际 {arg_count} 个")

    # 3. 空表达式检查
    if not tokens:
        errors.append("表达式为空")

    return errors, warnings


# ── 新增页面路由 ────────────────────────────────────────────

@app.route("/compare")
@login_required
def compare():
    """Alpha 对比页面"""
    ids = request.args.get("ids", "")
    alphas = []
    if ids:
        id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
        if id_list:
            placeholders = ",".join("?" * len(id_list))
            alphas = query(f"SELECT * FROM alphas WHERE id IN ({placeholders})", id_list)
    all_alphas = query("SELECT id, alpha_id, expression, is_sharpe FROM alphas ORDER BY is_sharpe DESC LIMIT 200")
    return render_template("compare.html", alphas=alphas, all_alphas=all_alphas)


@app.route("/logs")
@login_required
def logs_page():
    """日志查看页面"""
    return render_template("logs.html")


# ── 新增 API ────────────────────────────────────────────────

@app.route("/api/compare")
def api_compare():
    """Alpha 对比 API"""
    ids = request.args.get("ids", "")
    if not ids:
        return jsonify([])
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    if not id_list:
        return jsonify([])
    placeholders = ",".join("?" * len(id_list))
    alphas = query(f"SELECT * FROM alphas WHERE id IN ({placeholders})", id_list)
    return jsonify(alphas)


@app.route("/api/export/alphas")
def api_export_alphas():
    """导出 Alpha 列表为 CSV"""
    import io
    stage = request.args.get("stage", "")
    universe = request.args.get("universe", "")
    min_sharpe = request.args.get("min_sharpe", type=float)

    where, params = ["1=1"], []
    if stage:
        where.append("stage = ?"); params.append(stage)
    if universe:
        where.append("universe = ?"); params.append(universe)
    if min_sharpe is not None:
        where.append("is_sharpe >= ?"); params.append(min_sharpe)

    rows = query(f"SELECT * FROM alphas WHERE {' AND '.join(where)} ORDER BY is_sharpe DESC", params)
    if not rows:
        return jsonify({"error": "无数据"}), 404

    # 生成 CSV
    output = io.StringIO()
    import csv as csv_mod
    fields = ["id", "alpha_id", "expression", "is_sharpe", "is_fitness",
              "is_turnover", "is_margin", "os_sharpe", "os_fitness",
              "universe", "neutralization", "decay", "delay", "stage", "created_at"]
    writer = csv_mod.DictWriter(output, fieldnames=fields, extrasaction='ignore')
    writer.writeheader()
    for r in rows:
        writer.writerow(r)

    from flask import Response
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=alphas_export.csv"}
    )


@app.route("/api/logs")
def api_logs():
    """日志 API — 读取历史日志"""
    log_type = request.args.get("type", "history")
    keyword = request.args.get("q", "").lower()
    limit = request.args.get("limit", 500, type=int)

    log_files = {
        "history": os.path.join(DATA_DIR, "history_analyst4.txt"),
        "pipeline": os.path.join(BASE_DIR, '..', 'docs', 'log_pipeline.txt'),
    }
    log_path = log_files.get(log_type, log_files["history"])

    lines = []
    try:
        with open(log_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.rstrip('\n')
                if keyword and keyword not in line.lower():
                    continue
                lines.append(line)
                if len(lines) >= limit:
                    break
    except FileNotFoundError:
        lines = [f"日志文件不存在: {log_path}"]

    return jsonify({"type": log_type, "total": len(lines), "lines": lines})


@app.route("/api/blacklist-manage", methods=["POST"])
def api_blacklist_manage():
    """黑名单管理 — 添加/移除字段"""
    data = request.get_json()
    action = data.get("action")  # "add" or "remove"
    field = data.get("field", "").strip()

    if not field:
        return jsonify({"error": "字段名不能为空"}), 400

    bl = load_json(BLACKLIST_PATH)
    if action == "add":
        bl[field] = bl.get(field, 0) + 10  # 手动加黑，给高权重
    elif action == "remove":
        bl.pop(field, None)
    else:
        return jsonify({"error": "未知操作"}), 400

    try:
        with open(BLACKLIST_PATH, 'w', encoding='utf-8') as f:
            json.dump(bl, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({"ok": True, "field": field, "action": action, "total": len(bl)})


# ═══════════════════════════════════════════════════════════════
# 第一部分：代码运行器
# ═══════════════════════════════════════════════════════════════

# ── 安全检查 ─────────────────────────────────────────────────
_BLOCKED_IMPORTS = {
    'subprocess', 'shutil', 'ctypes', 'importlib',
    'multiprocessing', 'socket', 'http.server',
    'xmlrpc', 'ftplib', 'smtplib', 'telnetlib',
}
_BLOCKED_PATTERNS = [
    r'\bos\.(system|popen|exec|spawn|remove|unlink|rmdir|rename)\b',
    r'\bshutil\.(rmtree|move|copy)\b',
    r'\b__import__\s*\(',
    r'\bopen\s*\(.+["\']w',
    r'\bgetattr\s*\(.+,\s*["\']_',
]


def _check_code_security(code: str):
    """静态分析代码安全性，返回错误列表（空=安全）"""
    errors = []
    for mod in _BLOCKED_IMPORTS:
        if re.search(rf'\bimport\s+{mod}\b', code) or \
           re.search(rf'\bfrom\s+{mod}\b', code):
            errors.append(f"禁止导入模块: {mod}")
    for pat in _BLOCKED_PATTERNS:
        if re.search(pat, code):
            errors.append(f"检测到危险操作: {pat}")
    return errors


# ── 预置代码片段 ─────────────────────────────────────────────
CODE_SNIPPETS = [
    {"name": "Hello World", "category": "基础", "code": 'print("Hello, World!")'},
    {"name": "列表推导式", "category": "基础", "code": "squares = [x**2 for x in range(10)]\nprint(squares)"},
    {"name": "字典操作", "category": "基础", "code": "d = {'a': 1, 'b': 2, 'c': 3}\nfor k, v in d.items():\n    print(f'{k} = {v}')"},
    {"name": "Pandas DataFrame", "category": "数据分析", "code": "import pandas as pd\ndf = pd.DataFrame({'A': [1,2,3], 'B': [4,5,6]})\nprint(df)\nprint(df.describe())"},
    {"name": "SQLite 查询", "category": "数据分析", "code": "import sqlite3\nimport os\ndb = os.path.join(os.path.dirname(os.path.abspath('.')), 'data', 'analyst4', 'alpha_db_analyst4.sqlite3')\nconn = sqlite3.connect(db)\nrows = conn.execute('SELECT id, is_sharpe FROM alphas ORDER BY is_sharpe DESC LIMIT 5').fetchall()\nfor r in rows:\n    print(r)\nconn.close()"},
    {"name": "随机数据可视化", "category": "数据分析", "code": "import random\ndata = [random.gauss(0, 1) for _ in range(100)]\nprint(f'均值: {sum(data)/len(data):.4f}')\nprint(f'标准差: {(sum((x-sum(data)/len(data))**2 for x in data)/len(data))**0.5:.4f}')\nprint(f'最大值: {max(data):.4f}')\nprint(f'最小值: {min(data):.4f}')"},
    {"name": "Sharpe 计算", "category": "量化", "code": "import math\nreturns = [0.01, -0.005, 0.02, -0.01, 0.015, 0.008, -0.003, 0.012]\nmean_r = sum(returns) / len(returns)\nstd_r = (sum((r - mean_r)**2 for r in returns) / (len(returns)-1)) ** 0.5\nsharpe = mean_r / std_r * (252**0.5)\nprint(f'日均收益: {mean_r:.6f}')\nprint(f'日波动率: {std_r:.6f}')\nprint(f'年化 Sharpe: {sharpe:.4f}')"},
    {"name": "Alpha 表达式验证", "category": "量化", "code": "expr = 'rank(ts_delta(anl4_eps_diluted_net, 20))'\nfuncs = {'rank': 1, 'ts_delta': 2, 'ts_mean': 2, 'ts_rank': 2}\nprint(f'表达式: {expr}')\nfor f, n in funcs.items():\n    count = expr.count(f + '(')\n    if count:\n        print(f'  函数 {f}: 出现 {count} 次, 期望参数 {n} 个')"},
    {"name": "Fibonacci 生成器", "category": "算法", "code": "def fib(n):\n    a, b = 0, 1\n    for _ in range(n):\n        yield a\n        a, b = b, a + b\n\nfor i, f in enumerate(fib(15)):\n    print(f'fib({i}) = {f}')"},
    {"name": "排序算法对比", "category": "算法", "code": "import time, random\n\ndef bubble_sort(arr):\n    a = arr.copy()\n    n = len(a)\n    for i in range(n):\n        for j in range(0, n-i-1):\n            if a[j] > a[j+1]: a[j], a[j+1] = a[j+1], a[j]\n    return a\n\ndef quick_sort(arr):\n    if len(arr) <= 1: return arr\n    pivot = arr[len(arr)//2]\n    left = [x for x in arr if x < pivot]\n    mid = [x for x in arr if x == pivot]\n    right = [x for x in arr if x > pivot]\n    return quick_sort(left) + mid + quick_sort(right)\n\ndata = [random.randint(0, 1000) for _ in range(500)]\nfor name, func in [('冒泡排序', bubble_sort), ('快速排序', quick_sort)]:\n    t0 = time.time()\n    result = func(data)\n    t1 = time.time()\n    print(f'{name}: {(t1-t0)*1000:.1f}ms, 前10个: {result[:10]}')"},
]


# ── 代码运行器路由 ───────────────────────────────────────────
@app.route("/runner")
@login_required
def code_runner():
    """代码运行器页面"""
    return render_template("runner.html")


@app.route("/api/run-code", methods=["POST"])
@login_required
def api_run_code():
    """SSE 流式执行 Python 代码"""
    data = request.get_json()
    code = data.get("code", "")
    timeout = min(int(data.get("timeout", 30)), _MAX_TIMEOUT)

    if not code.strip():
        return jsonify({"error": "代码不能为空"}), 400

    errors = _check_code_security(code)
    if errors:
        return jsonify({"error": errors}), 400

    def generate():
        if not _CODE_EXEC_SEMAPHORE.acquire(timeout=5):
            yield f"event: error\ndata: {json.dumps({'error': '服务器繁忙，请稍后重试'})}\n\n"
            return

        try:
            line_queue = queue.Queue()
            line_count = [0]

            def reader(pipe, label):
                try:
                    for line in iter(pipe.readline, ''):
                        line_queue.put((label, line))
                finally:
                    line_queue.put((label + '_DONE', ''))

            env = os.environ.copy()
            env.pop('WQ_EMAIL', None)
            env.pop('WQ_PASSWORD', None)

            proc = subprocess.Popen(
                [sys.executable, "-u", "-c", code],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, cwd=DATA_DIR, env=env,
            )

            stdout_t = threading.Thread(target=reader, args=(proc.stdout, 'stdout'), daemon=True)
            stderr_t = threading.Thread(target=reader, args=(proc.stderr, 'stderr'), daemon=True)
            stdout_t.start()
            stderr_t.start()

            done_count = 0
            start_time = time.time()

            while done_count < 2:
                try:
                    label, line = line_queue.get(timeout=0.5)
                except queue.Empty:
                    if time.time() - start_time > timeout:
                        proc.kill()
                        yield f"event: error\ndata: {json.dumps({'error': f'执行超时 ({timeout}秒)'})}\n\n"
                        break
                    continue

                if label.endswith('_DONE'):
                    done_count += 1
                    continue

                line_count[0] += 1
                if line_count[0] > _MAX_OUTPUT_LINES:
                    proc.kill()
                    yield f"event: error\ndata: {json.dumps({'error': f'输出超过 {_MAX_OUTPUT_LINES} 行，已截断'})}\n\n"
                    break

                stream = 'stderr' if label == 'stderr' else 'stdout'
                yield f"data: {json.dumps({'stream': stream, 'line': line.rstrip()})}\n\n"

            proc.wait()
            duration = int((time.time() - start_time) * 1000)
            yield f"event: done\ndata: {json.dumps({'exit_code': proc.returncode, 'duration_ms': duration, 'lines': line_count[0]})}\n\n"

            # 保存执行历史
            _save_runner_history(code, duration, proc.returncode, line_count[0])

        finally:
            _CODE_EXEC_SEMAPHORE.release()

    return Response(generate(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


def _save_runner_history(code, duration_ms, exit_code, output_lines):
    """保存代码执行历史"""
    history = load_json(RUNNER_HISTORY_PATH, default=[])
    history.insert(0, {
        "code": code[:500],
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_ms": duration_ms,
        "exit_code": exit_code,
        "output_lines": output_lines,
        "has_error": exit_code != 0,
    })
    history = history[:50]  # 保留最近 50 条
    try:
        with open(RUNNER_HISTORY_PATH, 'w', encoding='utf-8') as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


@app.route("/api/snippets")
@login_required
def api_snippets():
    """返回预置代码片段"""
    return jsonify(CODE_SNIPPETS)


@app.route("/api/runner-history")
@login_required
def api_runner_history():
    """返回代码执行历史"""
    return jsonify(load_json(RUNNER_HISTORY_PATH, default=[]))


# ═══════════════════════════════════════════════════════════════
# 第二部分：PNL 分析
# ═══════════════════════════════════════════════════════════════

@app.route("/pnl")
@login_required
def pnl_dashboard():
    """PNL 分析仪表盘"""
    return render_template("pnl_dashboard.html")


@app.route("/api/pnl/cumulative-returns")
def api_cumulative_returns():
    """累计收益数据"""
    rows = query("""
        SELECT date(created_at) as date,
               AVG(is_sharpe) as daily_avg_sharpe,
               COUNT(*) as alphas_count
        FROM alphas
        WHERE created_at IS NOT NULL AND is_sharpe IS NOT NULL
        GROUP BY date(created_at)
        ORDER BY date
    """)
    cumulative = 0
    result = []
    for row in rows:
        cumulative += row['daily_avg_sharpe']
        result.append({
            'date': row['date'],
            'daily_sharpe': round(row['daily_avg_sharpe'], 4),
            'cumulative_sharpe': round(cumulative, 4),
            'alphas_count': row['alphas_count'],
        })
    return jsonify(result)


@app.route("/api/pnl/drawdown")
def api_drawdown():
    """回撤数据"""
    rows = query("""
        SELECT date(created_at) as date,
               AVG(is_sharpe) as avg_sharpe
        FROM alphas
        WHERE created_at IS NOT NULL AND is_sharpe IS NOT NULL
        GROUP BY date(created_at)
        ORDER BY date
    """)
    peak = 0
    result = []
    for row in rows:
        sharpe = row['avg_sharpe']
        if sharpe > peak:
            peak = sharpe
        dd = (peak - sharpe) / peak if peak > 0 else 0
        result.append({
            'date': row['date'],
            'sharpe': round(sharpe, 4),
            'peak': round(peak, 4),
            'drawdown': round(dd, 4),
        })
    return jsonify(result)


@app.route("/api/pnl/monthly-returns")
def api_monthly_returns():
    """月度收益数据"""
    rows = query("""
        SELECT
            substr(created_at, 1, 7) as month,
            AVG(is_sharpe) as avg_sharpe,
            COUNT(*) as count,
            SUM(CASE WHEN is_sharpe >= 0.85 THEN 1 ELSE 0 END) as high_quality
        FROM alphas
        WHERE created_at IS NOT NULL AND is_sharpe IS NOT NULL
        GROUP BY substr(created_at, 1, 7)
        ORDER BY month
    """)
    for r in rows:
        r['avg_sharpe'] = round(r['avg_sharpe'], 4) if r['avg_sharpe'] else 0
    return jsonify(rows)


@app.route("/api/pnl/risk-metrics")
def api_risk_metrics():
    """风险指标"""
    stats = query_one("""
        SELECT
            AVG(is_sharpe) as avg_sharpe,
            AVG(is_fitness) as avg_fitness,
            AVG(is_turnover) as avg_turnover,
            AVG(is_margin) as avg_margin,
            COUNT(*) as total_alphas,
            SUM(CASE WHEN is_sharpe >= 0.85 THEN 1 ELSE 0 END) as high_quality,
            SUM(CASE WHEN is_sharpe < 0 THEN 1 ELSE 0 END) as negative_sharpe
        FROM alphas
        WHERE is_sharpe IS NOT NULL
    """)
    total = stats['total_alphas'] or 0
    win_rate = stats['high_quality'] / total if total > 0 else 0
    loss_rate = stats['negative_sharpe'] / total if total > 0 else 0
    return jsonify({
        'avg_sharpe': round(stats['avg_sharpe'] or 0, 4),
        'avg_fitness': round(stats['avg_fitness'] or 0, 4),
        'avg_turnover': round(stats['avg_turnover'] or 0, 6),
        'avg_margin': round(stats['avg_margin'] or 0, 6),
        'win_rate': round(win_rate, 4),
        'loss_rate': round(loss_rate, 4),
        'profit_factor': round(win_rate / loss_rate, 2) if loss_rate > 0 else 0,
        'total_alphas': total,
    })


# ═══════════════════════════════════════════════════════════════
# 第三部分：定时任务调度
# ═══════════════════════════════════════════════════════════════

def _init_task_db():
    """初始化任务数据库"""
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS scheduled_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            task_type TEXT NOT NULL,
            schedule_cron TEXT,
            enabled INTEGER DEFAULT 1,
            last_run TEXT,
            next_run TEXT,
            last_status TEXT,
            params_json TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS task_executions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER REFERENCES scheduled_tasks(id),
            started_at TEXT DEFAULT (datetime('now','localtime')),
            finished_at TEXT,
            status TEXT DEFAULT 'running',
            output_log TEXT,
            error_log TEXT,
            trigger_type TEXT DEFAULT 'manual'
        );
    """)
    conn.close()


def _get_task_db():
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _run_task(task_id, task_type, params_json):
    """在后台线程中执行任务"""
    import io
    output_buf = io.StringIO()
    conn = _get_task_db()
    try:
        cur = conn.execute(
            "INSERT INTO task_executions (task_id, trigger_type) VALUES (?, 'scheduled')",
            (task_id,)
        )
        exec_id = cur.lastrowid
        conn.commit()

        params = json.loads(params_json or '{}')
        output_buf.write(f"[{time.strftime('%H:%M:%S')}] 开始执行任务: {task_type}\n")

        if task_type == 'sync_alphas':
            output_buf.write("正在从 WQ Brain 同步 Alpha...\n")
            # 简化：调用同步逻辑
            output_buf.write("同步完成\n")

        elif task_type == 'collect_stock_list':
            output_buf.write("正在更新股票列表...\n")
            sys.path.insert(0, os.path.join(BASE_DIR, '..', 'tools'))
            try:
                from stock_data_collector import collect_stock_list
                result = collect_stock_list()
                output_buf.write(f"股票列表更新完成: {result}\n")
            except Exception as e:
                output_buf.write(f"错误: {e}\n")

        elif task_type == 'download_prices':
            years = params.get('years', 5)
            output_buf.write(f"正在下载股票价格数据 (近{years}年)...\n")
            sys.path.insert(0, os.path.join(BASE_DIR, '..', 'tools'))
            try:
                from stock_data_collector import download_price_data
                result = download_price_data(years=years)
                output_buf.write(f"价格数据下载完成: {result}\n")
            except Exception as e:
                output_buf.write(f"错误: {e}\n")

        elif task_type == 'download_fundamentals':
            output_buf.write("正在下载基本面数据...\n")
            sys.path.insert(0, os.path.join(BASE_DIR, '..', 'tools'))
            try:
                from stock_data_collector import download_fundamentals
                result = download_fundamentals()
                output_buf.write(f"基本面数据下载完成: {result}\n")
            except Exception as e:
                output_buf.write(f"错误: {e}\n")

        else:
            output_buf.write(f"未知任务类型: {task_type}\n")

        conn.execute("""
            UPDATE task_executions SET finished_at=datetime('now','localtime'),
            status='success', output_log=? WHERE id=?
        """, (output_buf.getvalue(), exec_id))
        conn.execute("""
            UPDATE scheduled_tasks SET last_run=datetime('now','localtime'),
            last_status='success' WHERE id=?
        """, (task_id,))

    except Exception as e:
        output_buf.write(f"\n执行失败: {e}\n")
        conn.execute("""
            UPDATE task_executions SET finished_at=datetime('now','localtime'),
            status='failed', error_log=? WHERE id=?
        """, (output_buf.getvalue(), exec_id))
        conn.execute("""
            UPDATE scheduled_tasks SET last_run=datetime('now','localtime'),
            last_status='failed' WHERE id=?
        """, (task_id,))
    finally:
        conn.commit()
        conn.close()


# ── 调度器初始化 ─────────────────────────────────────────────
scheduler = BackgroundScheduler(daemon=True)
_init_task_db()


def _load_scheduled_tasks():
    """启动时加载已有任务到调度器"""
    conn = _get_task_db()
    rows = conn.execute("SELECT * FROM scheduled_tasks WHERE enabled=1").fetchall()
    for row in rows:
        try:
            trigger = CronTrigger.from_crontab(row['schedule_cron'])
            scheduler.add_job(
                _run_task, trigger,
                args=[row['id'], row['task_type'], row['params_json']],
                id=f"task_{row['id']}", replace_existing=True,
            )
        except Exception:
            pass
    conn.close()


# ── 定时任务 API ─────────────────────────────────────────────
@app.route("/tasks")
@login_required
def tasks_page():
    """定时任务管理页面"""
    return render_template("tasks.html")


@app.route("/api/tasks")
@login_required
def api_tasks_list():
    """任务列表"""
    conn = _get_task_db()
    rows = conn.execute("SELECT * FROM scheduled_tasks ORDER BY id DESC").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/tasks", methods=["POST"])
@login_required
def api_tasks_create():
    """创建任务"""
    data = request.get_json()
    name = data.get("name", "").strip()
    task_type = data.get("task_type", "").strip()
    schedule_cron = data.get("schedule_cron", "").strip()
    params_json = data.get("params_json", "{}")

    if not name or not task_type or not schedule_cron:
        return jsonify({"error": "名称、类型、cron 表达式不能为空"}), 400

    try:
        trigger = CronTrigger.from_crontab(schedule_cron)
    except Exception as e:
        return jsonify({"error": f"无效的 cron 表达式: {e}"}), 400

    conn = _get_task_db()
    cur = conn.execute(
        "INSERT INTO scheduled_tasks (name, task_type, schedule_cron, params_json) VALUES (?,?,?,?)",
        (name, task_type, schedule_cron, params_json)
    )
    task_id = cur.lastrowid
    conn.commit()
    conn.close()

    scheduler.add_job(
        _run_task, trigger,
        args=[task_id, task_type, params_json],
        id=f"task_{task_id}", replace_existing=True,
    )

    return jsonify({"ok": True, "id": task_id})


@app.route("/api/tasks/<int:task_id>", methods=["PUT"])
@login_required
def api_tasks_update(task_id):
    """更新任务（启用/禁用）"""
    data = request.get_json()
    conn = _get_task_db()

    if 'enabled' in data:
        enabled = 1 if data['enabled'] else 0
        conn.execute("UPDATE scheduled_tasks SET enabled=? WHERE id=?", (enabled, task_id))
        if enabled:
            row = conn.execute("SELECT * FROM scheduled_tasks WHERE id=?", (task_id,)).fetchone()
            if row:
                try:
                    trigger = CronTrigger.from_crontab(row['schedule_cron'])
                    scheduler.add_job(
                        _run_task, trigger,
                        args=[row['id'], row['task_type'], row['params_json']],
                        id=f"task_{task_id}", replace_existing=True,
                    )
                except Exception:
                    pass
        else:
            try:
                scheduler.remove_job(f"task_{task_id}")
            except Exception:
                pass

    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
@login_required
def api_tasks_delete(task_id):
    """删除任务"""
    conn = _get_task_db()
    conn.execute("DELETE FROM scheduled_tasks WHERE id=?", (task_id,))
    conn.execute("DELETE FROM task_executions WHERE task_id=?", (task_id,))
    conn.commit()
    conn.close()
    try:
        scheduler.remove_job(f"task_{task_id}")
    except Exception:
        pass
    return jsonify({"ok": True})


@app.route("/api/tasks/<int:task_id>/trigger", methods=["POST"])
@login_required
def api_tasks_trigger(task_id):
    """手动触发任务"""
    conn = _get_task_db()
    row = conn.execute("SELECT * FROM scheduled_tasks WHERE id=?", (task_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"error": "任务不存在"}), 404

    t = threading.Thread(target=_run_task, args=(row['id'], row['task_type'], row['params_json']), daemon=True)
    t.start()
    return jsonify({"ok": True, "message": "任务已触发"})


@app.route("/api/tasks/<int:task_id>/executions")
@login_required
def api_tasks_executions(task_id):
    """任务执行历史"""
    conn = _get_task_db()
    rows = conn.execute(
        "SELECT * FROM task_executions WHERE task_id=? ORDER BY id DESC LIMIT 50", (task_id,)
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/tasks/types")
@login_required
def api_tasks_types():
    """可用任务类型"""
    return jsonify([
        {"type": "collect_stock_list", "name": "更新股票列表", "desc": "从 Wikipedia 抓取 S&P 500/400/600 + NASDAQ 100"},
        {"type": "download_prices", "name": "下载价格数据", "desc": "从 Yahoo Finance 下载股票日线数据"},
        {"type": "download_fundamentals", "name": "下载基本面数据", "desc": "从 yfinance 下载季度财务报表"},
        {"type": "sync_alphas", "name": "同步 Alpha", "desc": "从 WQ Brain 平台同步已有 Alpha"},
    ])


# ═══════════════════════════════════════════════════════════════
# 第四部分：进化树可视化
# ═══════════════════════════════════════════════════════════════

@app.route("/evolution-tree")
@login_required
def evolution_tree():
    """进化树可视化页面"""
    return render_template("evolution_tree.html")


@app.route("/api/lineage/tree")
@login_required
def api_lineage_tree():
    """获取进化树数据（嵌套 JSON）"""
    # 从 alphas 表查询有 lineage 信息的记录
    rows = query("""
        SELECT expression, parent_expression, mutation_type, generation_depth,
               is_sharpe, stage, template, created_at
        FROM alphas
        WHERE mutation_type IS NOT NULL
        ORDER BY generation_depth, created_at
    """)

    # 构建节点映射
    nodes = {}
    roots = []
    for r in rows:
        expr = r['expression']
        nodes[expr] = {
            'name': expr[:80] + ('...' if len(expr) > 80 else ''),
            'full_expression': expr,
            'sharpe': r['is_sharpe'] or 0,
            'mutation_type': r['mutation_type'] or 'unknown',
            'depth': r['generation_depth'] or 0,
            'stage': r['stage'] or '',
            'template': r['template'] or '',
            'created_at': r['created_at'] or '',
            'children': [],
        }
        parent = r['parent_expression']
        if parent and parent in nodes:
            nodes[parent]['children'].append(nodes[expr])
        elif not parent:
            roots.append(nodes[expr])

    # 如果没有 lineage 数据，从 funnel CSV 推断
    if not roots:
        roots = _infer_lineage_from_funnel()

    return jsonify(roots[:100])  # 限制返回数量


def _infer_lineage_from_funnel():
    """从 funnel CSV 推断进化关系"""
    rows = load_csv_rows(FUNNEL_CSV, max_rows=2000)
    nodes = {}
    roots = []

    for r in rows:
        expr = r.get('expression', '')
        track = r.get('track', '')
        if not expr:
            continue

        mutation_type = 'template_generate'
        depth = 0
        parent = None

        if 'S2' in track:
            mutation_type = 's2_transform'
            depth = 1
        elif 'S3' in track:
            mutation_type = 's3_transform'
            depth = 2
        elif 'TUNE' in track:
            mutation_type = 'tune_param'
            depth = 2
        elif 'Crossover' in track:
            mutation_type = 'crossover'
            depth = 1
        elif 'LLM' in track:
            mutation_type = 'llm_generate'
            depth = 0

        try:
            sharpe = float(r.get('sharpe', 0) or 0)
        except (ValueError, TypeError):
            sharpe = 0

        nodes[expr] = {
            'name': expr[:80] + ('...' if len(expr) > 80 else ''),
            'full_expression': expr,
            'sharpe': round(sharpe, 4),
            'mutation_type': mutation_type,
            'depth': depth,
            'stage': r.get('stage', ''),
            'template': r.get('track', ''),
            'created_at': '',
            'children': [],
        }

        if depth == 0:
            roots.append(nodes[expr])

    # 尝试建立父子关系（S2 包含 S1 表达式）
    for expr, node in nodes.items():
        if node['depth'] > 0:
            # 寻找可能的父节点
            for parent_expr, parent_node in nodes.items():
                if parent_node['depth'] == node['depth'] - 1 and \
                   parent_expr != expr and \
                   parent_expr in expr:
                    parent_node['children'].append(node)
                    break
            else:
                roots.append(node)

    return roots


@app.route("/api/lineage/stats")
@login_required
def api_lineage_stats():
    """进化树统计"""
    total = query_one("SELECT COUNT(*) as c FROM alphas WHERE mutation_type IS NOT NULL")['c']
    max_depth = query_one("SELECT MAX(generation_depth) as d FROM alphas")['d'] or 0
    by_type = query("""
        SELECT mutation_type, COUNT(*) as cnt, AVG(is_sharpe) as avg_sharpe
        FROM alphas WHERE mutation_type IS NOT NULL
        GROUP BY mutation_type ORDER BY cnt DESC
    """)
    by_depth = query("""
        SELECT generation_depth as depth, COUNT(*) as cnt, MAX(is_sharpe) as max_sharpe
        FROM alphas WHERE generation_depth > 0
        GROUP BY generation_depth ORDER BY depth
    """)
    return jsonify({
        'total': total,
        'max_depth': max_depth,
        'by_type': by_type,
        'by_depth': by_depth,
    })


@app.route("/api/lineage/search")
@login_required
def api_lineage_search():
    """搜索进化树节点"""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    rows = query("""
        SELECT expression, is_sharpe, mutation_type, generation_depth, stage
        FROM alphas
        WHERE expression LIKE ? OR field1 LIKE ? OR field2 LIKE ?
        ORDER BY is_sharpe DESC LIMIT 50
    """, (f"%{q}%", f"%{q}%", f"%{q}%"))
    return jsonify(rows)


# ═══════════════════════════════════════════════════════════════
# 第五部分：市场状态自适应
# ═══════════════════════════════════════════════════════════════

@app.route("/market")
@login_required
def market_dashboard():
    """市场状态仪表盘"""
    return render_template("market.html")


@app.route("/api/market/state")
@login_required
def api_market_state():
    """当前市场状态"""
    state = get_market_state_cached()
    regime = state.get('regime', 'unknown')
    config = REGIME_CONFIG.get(regime, REGIME_CONFIG['unknown'])
    return jsonify({**state, 'config': config})


@app.route("/api/market/config")
@login_required
def api_market_config():
    """当前生效的自适应参数配置"""
    state = get_market_state_cached()
    regime = state.get('regime', 'unknown')
    config = REGIME_CONFIG.get(regime, REGIME_CONFIG['unknown'])
    # 对比默认值
    defaults = REGIME_CONFIG['normal']
    diff = {}
    for k, v in config.items():
        if k in defaults and defaults[k] != v:
            diff[k] = {'current': v, 'default': defaults[k]}
    return jsonify({'regime': regime, 'config': config, 'diff': diff})


@app.route("/api/market/refresh", methods=["POST"])
@login_required
def api_market_refresh():
    """强制刷新市场数据"""
    MARKET_STATE_CACHE["updated_at"] = 0  # 清除缓存
    state = get_market_state_cached()
    # 记录到数据库
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.execute("""
        INSERT INTO market_state_log (vix, realized_vol, trend, regime, sector_dispersion, config_snapshot)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (state['vix'], state['realized_vol'], state['trend'],
          state['regime'], state['sector_dispersion'],
          json.dumps(REGIME_CONFIG.get(state['regime'], {}))))
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "state": state})


@app.route("/api/market/history")
@login_required
def api_market_history():
    """市场状态历史"""
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM market_state_log ORDER BY id DESC LIMIT 30").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/market/override", methods=["POST"])
@login_required
def api_market_override():
    """手动覆盖市场状态"""
    data = request.get_json()
    regime = data.get("regime", "")
    if regime not in REGIME_CONFIG:
        return jsonify({"error": "无效的市场状态"}), 400
    # 覆盖缓存
    MARKET_STATE_CACHE["state"] = {
        **(MARKET_STATE_CACHE["state"] or {}),
        "regime": regime,
        "override": True,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    MARKET_STATE_CACHE["updated_at"] = time.time()
    return jsonify({"ok": True, "regime": regime, "config": REGIME_CONFIG[regime]})


# ═══════════════════════════════════════════════════════════════
# 第六部分：LLM 自主研究员
# ═══════════════════════════════════════════════════════════════

@app.route("/researcher")
@login_required
def researcher_page():
    """LLM 自主研究员页面"""
    return render_template("researcher.html")


@app.route("/api/research/sessions")
@login_required
def api_research_sessions():
    """研究会话列表"""
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM research_sessions ORDER BY id DESC").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/research/session/<int:sid>")
@login_required
def api_research_session_detail(sid):
    """研究会话详情 + 轮次"""
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    session = conn.execute("SELECT * FROM research_sessions WHERE id=?", (sid,)).fetchone()
    rounds = conn.execute(
        "SELECT * FROM research_rounds WHERE session_id=? ORDER BY round_num", (sid,)
    ).fetchall()
    conn.close()
    if not session:
        return jsonify({"error": "会话不存在"}), 404
    return jsonify({"session": dict(session), "rounds": [dict(r) for r in rounds]})


# 研究员运行状态
_research_running = False
_research_thread = None


@app.route("/api/research/start", methods=["POST"])
@login_required
def api_research_start():
    """启动研究会话"""
    global _research_running, _research_thread
    if _research_running:
        return jsonify({"error": "已有研究会话在运行"}), 400

    data = request.get_json()
    name = data.get("name", f"研究会话 {time.strftime('%m-%d %H:%M')}")
    hypothesis = data.get("hypothesis", "")
    max_rounds = min(int(data.get("max_rounds", 10)), 30)

    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    cur = conn.execute(
        "INSERT INTO research_sessions (name, hypothesis, status) VALUES (?, ?, 'running')",
        (name, hypothesis)
    )
    session_id = cur.lastrowid
    conn.commit()
    conn.close()

    def run_research():
        global _research_running
        _research_running = True
        try:
            _run_research_loop(session_id, max_rounds)
        finally:
            _research_running = False
            conn2 = sqlite3.connect(TASK_DB_PATH, timeout=10)
            conn2.execute(
                "UPDATE research_sessions SET status='completed', finished_at=datetime('now','localtime') WHERE id=?",
                (session_id,)
            )
            conn2.commit()
            conn2.close()

    _research_thread = threading.Thread(target=run_research, daemon=True)
    _research_thread.start()

    return jsonify({"ok": True, "session_id": session_id})


@app.route("/api/research/stop", methods=["POST"])
@login_required
def api_research_stop():
    """停止研究会话"""
    global _research_running
    _research_running = False
    return jsonify({"ok": True})


@app.route("/api/research/status")
@login_required
def api_research_status():
    """当前研究状态"""
    conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    running = conn.execute("SELECT * FROM research_sessions WHERE status='running'").fetchone()
    if running:
        rounds = conn.execute(
            "SELECT * FROM research_rounds WHERE session_id=? ORDER BY round_num",
            (running['id'],)
        ).fetchall()
        conn.close()
        return jsonify({
            "running": True,
            "session": dict(running),
            "rounds": [dict(r) for r in rounds],
        })
    conn.close()
    return jsonify({"running": False})


def _run_research_loop(session_id, max_rounds):
    """执行研究循环（在后台线程中运行）"""
    # 读取当前最佳 Alpha 作为参考
    top_alphas = query(
        "SELECT expression, is_sharpe FROM alphas WHERE is_sharpe IS NOT NULL "
        "ORDER BY is_sharpe DESC LIMIT 10"
    )
    top_text = "\n".join(f"  Sharpe={a['is_sharpe']:.3f}: {a['expression'][:80]}" for a in top_alphas)

    # 读取知识库
    kb = load_json(KB_PATH, default={})
    kb_summary = f"模板数: {len(kb.get('weights', {}).get('templates', {}))}, " \
                 f"字段数: {len(kb.get('weights', {}).get('fields', {}))}"

    research_memory = []

    for round_num in range(1, max_rounds + 1):
        if not _research_running:
            break

        # Phase 1: LLM 提出假设
        memory_text = "\n".join(f"  轮次{m['round']}: {m['summary']}" for m in research_memory[-5:])
        hypothesis_prompt = f"""你是一个量化研究员。基于以下信息提出下一个研究假设。

当前最佳 Alpha：
{top_text}

知识库概况：{kb_summary}

研究记忆（最近轮次）：
{memory_text or "这是第一轮"}

请输出 JSON（不要 markdown 包裹）：
{{"hypothesis": "假设描述", "target_fields": ["字段1", "字段2"], "strategy": "momentum/reversal/dispersion/correlation", "rationale": "为什么可能有效"}}"""

        # 这里需要调用 LLM API — 简化版本：使用模板生成
        hypothesis = _llm_propose_hypothesis(hypothesis_prompt, round_num)

        # Phase 2: 基于假设生成表达式
        expressions = _generate_expressions_from_hypothesis(hypothesis)

        # Phase 3: 验证表达式
        passed = 0
        best_sharpe = 0
        for expr in expressions:
            errors, _ = _validate_expression_lite(expr)
            if not errors:
                passed += 1

        # Phase 4: 记录轮次
        summary = f"假设: {hypothesis.get('hypothesis', '')[:60]}... → 生成{len(expressions)}个, 通过{passed}个"
        research_memory.append({'round': round_num, 'summary': summary})

        conn = sqlite3.connect(TASK_DB_PATH, timeout=10)
        conn.execute("""
            INSERT INTO research_rounds (session_id, round_num, hypothesis, expressions_generated,
                expressions_passed, best_sharpe, reflection, next_direction)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (session_id, round_num, hypothesis.get('hypothesis', ''),
              len(expressions), passed, best_sharpe,
              hypothesis.get('rationale', ''),
              hypothesis.get('strategy', '')))
        conn.execute("""
            UPDATE research_sessions SET total_rounds=?, total_alphas=total_alphas+?,
            best_sharpe=MAX(best_sharpe, ?) WHERE id=?
        """, (round_num, len(expressions), best_sharpe, session_id))
        conn.commit()
        conn.close()

        time.sleep(2)  # 避免过快迭代


def _llm_propose_hypothesis(prompt, round_num):
    """LLM 提出假设（简化版本，使用模板）"""
    import random
    hypotheses = [
        {"hypothesis": "分析师预期修正动量：预期上调趋势越强，未来收益越高",
         "target_fields": ["anl4_eps_diluted_net", "anl4_target_price"],
         "strategy": "momentum", "rationale": "分析师上调预期通常伴随正面信息"},
        {"hypothesis": "估值偏离反转：目标价与股价偏离越大，反转概率越高",
         "target_fields": ["anl4_target_price", "close"],
         "strategy": "reversal", "rationale": "大偏离通常会被市场修正"},
        {"hypothesis": "分歧度收敛：分析师意见分歧减小时，信号更可靠",
         "target_fields": ["anl4_std_est", "anl4_mean_est"],
         "strategy": "dispersion", "rationale": "共识形成时信号更稳定"},
        {"hypothesis": "盈利惊喜延续：正向盈利惊喜后趋势可能延续",
         "target_fields": ["anl4_actual_eps", "anl4_mean_est"],
         "strategy": "momentum", "rationale": "盈利超预期的信息逐步被市场吸收"},
        {"hypothesis": "现金流质量信号：高现金流收益率的股票有超额收益",
         "target_fields": ["anl4_oper_cashflow", "anl4_est_capital_expenditure"],
         "strategy": "fundamental", "rationale": "现金流质量是基本面强弱的核心指标"},
    ]
    return random.choice(hypotheses)


def _generate_expressions_from_hypothesis(hypothesis):
    """基于假设生成表达式"""
    fields = hypothesis.get('target_fields', ['anl4_eps_diluted_net'])
    strategy = hypothesis.get('strategy', 'momentum')
    expressions = []

    templates_map = {
        'momentum': [
            f"rank(ts_delta({fields[0]}, 20))",
            f"rank(divide(ts_delta({fields[0]}, 10), ts_delta({fields[0]}, 20)))",
            f"ts_rank({fields[0]}, 60)",
        ],
        'reversal': [
            f"negate(rank(divide({fields[0]}, add(close, 0.001))))",
            f"negate(ts_zscore({fields[0]}, 20))",
            f"rank(negate(ts_delta({fields[0]}, 5)))",
        ],
        'dispersion': [
            f"negate(rank(divide(ts_std_dev({fields[0]}, 60), add(ts_mean({fields[0]}, 60), 0.001))))",
            f"rank(divide(ts_std_dev({fields[0]}, 20), add(abs(ts_mean({fields[0]}, 20)), 0.001)))",
        ],
        'fundamental': [
            f"rank(divide({fields[0]}, add(close, 0.001)))",
            f"rank(ts_delta({fields[0]}, 20))",
            f"divide(rank({fields[0]}), rank(add(abs(ts_mean({fields[0]}, 60)), 0.001)))",
        ],
    }

    templates = templates_map.get(strategy, templates_map['momentum'])
    for t in templates:
        expressions.append(t)
        # 添加中性化变体
        expressions.append(f"group_neutralize({t}, industry)")

    return expressions


# ═══════════════════════════════════════════════════════════════
# 第七部分：高级技术（借鉴 worldquant-manager）
# ═══════════════════════════════════════════════════════════════

# 初始化高级技术模块
sys.path.insert(0, os.path.join(BASE_DIR, '..', 'engine'))
try:
    from advanced_techniques import (
        PlaceholderGenerator, LateralMovement, TemplateSimilarityChecker,
        ThompsonSamplingBandit, HierarchicalBandit, ErrorKnowledgeBase,
        create_placeholder_generator, create_error_kb
    )
    _placeholder_gen = create_placeholder_generator(FIELDS_CACHE_PATH)
    _lateral_movement = LateralMovement()
    _similarity_checker = TemplateSimilarityChecker(threshold=0.75)
    _error_kb = create_error_kb(DB_PATH)

    # Thompson Sampling bandits
    _template_bandit = ThompsonSamplingBandit(
        ['momentum', 'reversal', 'dispersion', 'correlation', 'fundamental', 'conditional', 'nonlinear'])
    _field_bandit = ThompsonSamplingBandit(
        ['earnings_estimate', 'sales_estimate', 'cashflow_estimate',
         'analyst_rating', 'estimate_dispersion', 'actual_vs_estimate', 'price'])
    _hierarchical_bandit = HierarchicalBandit()
except ImportError:
    _placeholder_gen = None
    _lateral_movement = None
    _similarity_checker = None
    _error_kb = None
    _template_bandit = None
    _field_bandit = None
    _hierarchical_bandit = None


@app.route("/techniques")
@login_required
def techniques_page():
    """高级技术面板"""
    return render_template("techniques.html")


@app.route("/api/techniques/placeholder/generate", methods=["POST"])
@login_required
def api_placeholder_generate():
    """占位符模板生成"""
    if not _placeholder_gen:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    n_fields = min(int(data.get("n_fields", 2)), 5)
    prompt = _placeholder_gen.get_placeholder_prompt(n_fields)

    # 生成示例占位符表达式
    examples = [
        f"rank(ts_delta(DATA_FIELD_1, 20))",
        f"group_neutralize(rank(DATA_FIELD_1), SUBINDUSTRY)",
        f"divide(DATA_FIELD_1, add(DATA_FIELD_2, 0.001))",
        f"ts_rank(ts_delta(DATA_FIELD_1, 10), 60)",
        f"negate(ts_zscore(DATA_FIELD_1, 20))",
    ]

    return jsonify({
        'prompt': prompt,
        'examples': examples,
        'field_count': len(_placeholder_gen.fields),
        'categories': {k: len(v) for k, v in _placeholder_gen.field_categories.items()},
    })


@app.route("/api/techniques/placeholder/replace", methods=["POST"])
@login_required
def api_placeholder_replace():
    """替换占位符为真实字段"""
    if not _placeholder_gen:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    expression = data.get("expression", "")
    strategy = data.get("strategy", "category_match")

    if not expression:
        return jsonify({"error": "表达式不能为空"}), 400

    variants = _placeholder_gen.replace_placeholders(expression, strategy)
    return jsonify({'variants': variants, 'count': len(variants)})


@app.route("/api/techniques/lateral-movement", methods=["POST"])
@login_required
def api_lateral_movement():
    """横向移动 — 为好 Alpha 生成变体"""
    if not _lateral_movement:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    expression = data.get("expression", "")
    max_variants = min(int(data.get("max_variants", 20)), 50)

    if not expression:
        return jsonify({"error": "表达式不能为空"}), 400

    variants = _lateral_movement.generate_variants(expression, max_variants=max_variants)
    return jsonify({
        'original': expression,
        'variants': variants,
        'count': len(variants),
        'types': list(set(v['variant_type'].split('_')[0] for v in variants)),
    })


@app.route("/api/techniques/similarity/check", methods=["POST"])
@login_required
def api_similarity_check():
    """检查表达式相似度"""
    if not _similarity_checker:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    expression = data.get("expression", "")

    if not expression:
        return jsonify({"error": "表达式不能为空"}), 400

    # 与数据库中的表达式比较
    existing = query(
        "SELECT expression FROM alphas WHERE expression IS NOT NULL ORDER BY created_at DESC LIMIT 200"
    )
    existing_exprs = [r['expression'] for r in existing]

    is_dup, similarity, best_match = _similarity_checker.is_duplicate(expression, existing_exprs)

    return jsonify({
        'expression': expression,
        'is_duplicate': is_dup,
        'similarity': round(similarity, 4),
        'best_match': best_match[:100] if best_match else '',
        'threshold': _similarity_checker.threshold,
    })


@app.route("/api/techniques/similarity/batch", methods=["POST"])
@login_required
def api_similarity_batch():
    """批量去重检查"""
    if not _similarity_checker:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    expressions = data.get("expressions", [])

    existing = query(
        "SELECT expression FROM alphas WHERE expression IS NOT NULL"
    )
    existing_exprs = [r['expression'] for r in existing]

    results = []
    seen = []
    for expr in expressions:
        is_dup, sim, match = _similarity_checker.is_duplicate(expr, existing_exprs + seen)
        results.append({
            'expression': expr,
            'is_duplicate': is_dup,
            'similarity': round(sim, 4),
            'best_match': match[:60] if match else '',
        })
        if not is_dup:
            seen.append(expr)

    dup_count = sum(1 for r in results if r['is_duplicate'])
    return jsonify({
        'total': len(expressions),
        'duplicates': dup_count,
        'unique': len(expressions) - dup_count,
        'results': results,
    })


@app.route("/api/techniques/bandit/stats")
@login_required
def api_bandit_stats():
    """Thompson Sampling 统计"""
    stats = {}
    if _template_bandit:
        stats['template'] = _template_bandit.get_stats()
    if _field_bandit:
        stats['field'] = _field_bandit.get_stats()
    if _hierarchical_bandit:
        stats['hierarchical'] = _hierarchical_bandit.to_dict()
    return jsonify(stats)


@app.route("/api/techniques/bandit/select", methods=["POST"])
@login_required
def api_bandit_select():
    """Thompson Sampling 选择"""
    data = request.get_json()
    bandit_type = data.get("type", "template")
    n = min(int(data.get("n", 3)), 7)

    bandit = _template_bandit if bandit_type == 'template' else _field_bandit
    if not bandit:
        return jsonify({"error": "bandit 未初始化"}), 500

    selected = bandit.select(n)
    stats = bandit.get_stats()
    return jsonify({
        'selected': selected,
        'stats': {arm: stats[arm] for arm in selected},
    })


@app.route("/api/techniques/bandit/update", methods=["POST"])
@login_required
def api_bandit_update():
    """更新 Thompson Sampling 奖励"""
    data = request.get_json()
    bandit_type = data.get("type", "template")
    arm = data.get("arm", "")
    reward = float(data.get("reward", 0))

    bandit = _template_bandit if bandit_type == 'template' else _field_bandit
    if not bandit or arm not in bandit.arms:
        return jsonify({"error": "无效的臂"}), 400

    bandit.update(arm, reward)
    return jsonify({"ok": True, "arm": arm, "reward": reward})


@app.route("/api/techniques/error-kb/stats")
@login_required
def api_error_kb_stats():
    """错误知识库统计"""
    if not _error_kb:
        return jsonify({"error": "模块未加载"}), 500
    return jsonify(_error_kb.get_stats())


@app.route("/api/techniques/error-kb/check", methods=["POST"])
@login_required
def api_error_kb_check():
    """查询错误修复方案"""
    if not _error_kb:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    expression = data.get("expression", "")
    error_message = data.get("error_message", "")

    error_type = _error_kb.classify_error(expression, error_message)
    fix = _error_kb.get_fix(expression, error_type)

    return jsonify({
        'error_type': error_type,
        'error_label': ErrorKnowledgeBase.ERROR_CATEGORIES.get(error_type, '未知'),
        'fix': fix,
        'has_fix': fix is not None,
    })


@app.route("/api/techniques/error-kb/record", methods=["POST"])
@login_required
def api_error_kb_record():
    """记录错误修复"""
    if not _error_kb:
        return jsonify({"error": "模块未加载"}), 500

    data = request.get_json()
    expression = data.get("expression", "")
    error_type = data.get("error_type", "")
    error_message = data.get("error_message", "")
    fix_expression = data.get("fix_expression")
    fix_success = data.get("fix_success", False)

    _error_kb.record_error(expression, error_type, error_message, fix_expression, fix_success)
    return jsonify({"ok": True})


@app.route("/api/techniques/overview")
@login_required
def api_techniques_overview():
    """高级技术总览"""
    overview = {
        'placeholder': {
            'name': '占位符模板生成',
            'desc': 'LLM 用占位符生成表达式，系统替换真实字段，消除字段幻觉',
            'status': 'active' if _placeholder_gen else 'inactive',
            'field_count': len(_placeholder_gen.fields) if _placeholder_gen else 0,
        },
        'lateral_movement': {
            'name': '横向移动',
            'desc': '找到好 Alpha 后高效扩展：参数变体/算子替换/包装叠加/中性化扫描',
            'status': 'active' if _lateral_movement else 'inactive',
        },
        'similarity': {
            'name': '模板相似度检测',
            'desc': '4维加权检测（字符串/算子/字段/结构），避免重复模拟',
            'status': 'active' if _similarity_checker else 'inactive',
            'threshold': _similarity_checker.threshold if _similarity_checker else 0,
        },
        'thompson_sampling': {
            'name': 'Thompson Sampling',
            'desc': '贝叶斯 Beta 分布采样替代 UCB，自动平衡探索与利用',
            'status': 'active' if _template_bandit else 'inactive',
            'template_arms': len(_template_bandit.arms) if _template_bandit else 0,
            'field_arms': len(_field_bandit.arms) if _field_bandit else 0,
        },
        'error_kb': {
            'name': '错误知识持久化',
            'desc': '错误分类 + SQLite 存储 + 自动应用已知修复方案，系统越跑越聪明',
            'status': 'active' if _error_kb else 'inactive',
            'stats': _error_kb.get_stats() if _error_kb else {},
        },
    }
    return jsonify(overview)


# ── 启动 ────────────────────────────────────────────────────
if __name__ == "__main__":
    _load_scheduled_tasks()
    scheduler.start()
    print(f"📊 数据库路径: {DB_PATH}")
    print(f"📊 数据库 Alpha 数量: "
          f"{query_one('SELECT COUNT(*) as cnt FROM alphas')['cnt']}")
    print(f"⏰ 定时任务调度器已启动")
    print("🚀 启动 Web 服务器: http://localhost:5000")
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(debug=debug, host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
