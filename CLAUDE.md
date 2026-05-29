# WorldQuant Brain Alpha 搜索引擎项目

<project_identity>
你正在协助开发一个 WorldQuant Brain 平台的 Alpha 因子自动搜索引擎。
核心代码: `我的量化分析代码/5.23.py`（约 5700 行 Python）
用户语言: 中文，偏好直接修改代码，不需要反复确认授权。
</project_identity>

<architecture>
四段式流水线:
  Stage 1: 静态检查（AST 解析，零 API 消耗）
  Stage 2: IS 模拟（每轮 15 代 generate + Top20 sweep）
  Stage 3: OOS 衰减检查（Sharpe+Fitness 双重衰减）
  Stage 4: 归因持久化（SQLite + CSV）

数据集: analyst4（分析师预期数据集，主要使用）
LLM: mimo-v2.5-pro（通过 API 调用，用于因子灵感生成）
</architecture>

<development_rules>
1. 修改代码不需要确认授权，直接改
2. 每次修改完代码后，必须同步更新记忆文件 `C:\Users\l\.claude\projects\F----\memory\project-alpha-engine.md`
3. 修改前先读取相关代码段，确保精准定位
4. 修改后必须运行语法检查: `python -c "import ast; ast.parse(open('我的量化分析代码/5.23.py', encoding='utf-8').read())"`
</development_rules>

<key_files>
- 数据库: alpha_db_analyst4.sqlite3
- 漏斗: alpha_funnel_analyst4.csv
- 种子: alpha_seeds_analyst4.csv
- 缓存: fields_cache_analyst4.json, sim_cache_analyst4.json
- 记忆: C:\Users\l\.claude\projects\F----\memory\
</key_files>

<roadmap>
第一阶段: 自动搜索 alpha（已完成，已修复 8 个 bug + 金融逻辑重构）
第二阶段（未实施）: 从平台拉取已有 alpha → AI 判断质量 → 整改测试
</roadmap>
