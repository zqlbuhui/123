# WorldQuant Brain Alpha 因子自动搜索引擎

## 项目结构

```
alpha-project/
├── engine/              # 核心引擎
│   ├── 5.23.py          # 主引擎（最新版，~5700行）
│   ├── alpha_engine.py  # 模块化引擎
│   ├── alpha_optimizer.py  # 优化器
│   └── get_alphas_from_platform.py  # 第二阶段：平台Alpha拉取
│
├── web/                 # 前后端
│   ├── app.py           # Flask后端（Python）
│   ├── backend/         # Spring Boot后端（Java）
│   ├── templates/       # HTML模板
│   └── static/          # CSS + JS
│
├── data/                # 数据文件
│   ├── analyst4/        # 主数据集（分析师预期）
│   ├── fundamental6/    # 旧数据集（基本面）
│   └── optimizer_history.db
│
├── tools/               # 工具脚本
│   ├── stock_data_collector.py  # 美股数据采集
│   ├── us_stock_data.db         # 美股数据库（126MB）
│   ├── ticker_list.json         # 股票列表
│   ├── generate_report.py       # 报告生成
│   ├── generate_report_v2.py
│   ├── sync_from_cloud.py       # 云端同步
│   ├── add_uml_diagrams.py      # UML图生成
│   └── test_semantic.py         # 语义测试
│
├── docs/                # 文档和课程设计报告
│   ├── 课程设计报告.md
│   ├── 课程设计报告.docx
│   └── ...
│
├── archive/             # 旧版本归档
│   ├── 5.10.py / 5.21.py / 6.8.py
│   └── ...
│
├── requirements.txt     # Python依赖
└── README.md
```

## 四段式流水线

1. **Stage 1** — 静态检查（AST解析，零API消耗）+ 预模拟过滤器（5层规则引擎）
2. **Stage 2** — IS模拟（每轮15代 generate + Top20 sweep）+ 复合评分（A/B/C/D）
3. **Stage 3** — OOS衰减检查（Sharpe+Fitness 双重衰减）
4. **Stage 4** — 归因持久化（SQLite + CSV）

## 数据集

- **analyst4** — 分析师预期数据集（主用）
- **fundamental6** — 基本面数据集（旧）

## 启动

```bash
cd engine
python 5.23.py
```
