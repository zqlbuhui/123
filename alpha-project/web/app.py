"""
WorldQuant Brain Alpha 因子搜索引擎 — Web 前端
基于 Flask + Bootstrap 5 + Chart.js
"""
import os
import sys
import json
import csv
import time
import sqlite3
import threading
import hashlib
import secrets
import requests as http_requests
from collections import defaultdict
from functools import wraps
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)  # 用于 session 加密

# ── Web 登录配置 ─────────────────────────────────────────────
WEB_USERNAME = os.environ.get("WEB_USERNAME", "admin")
WEB_PASSWORD = os.environ.get("WEB_PASSWORD", "admin123")  # 默认密码，建议修改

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
PENDING_OOS_PATH = os.path.join(DATA_DIR, "pending_oos_fundamental6.json")

# ── WQ Brain 认证 ───────────────────────────────────────────
_wq_sess = None
_wq_sess_lock = threading.Lock()
WQ_EMAIL = os.environ.get("WQ_EMAIL", "3135988588@qq.com")
WQ_PASSWORD = os.environ.get("WQ_PASSWORD", "159357258QLYY*")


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


# ── 启动 ────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"📊 数据库路径: {DB_PATH}")
    print(f"📊 数据库 Alpha 数量: "
          f"{query_one('SELECT COUNT(*) as cnt FROM alphas')['cnt']}")
    print("🚀 启动 Web 服务器: http://localhost:5000")
    app.run(debug=True, host="0.0.0.0", port=5000)
