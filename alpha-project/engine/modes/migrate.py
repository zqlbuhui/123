# modes/migrate.py
"""
Migrate 模式 — 数据迁移模式

功能：将现有的 CSV 文件（漏斗 + 种子）一键迁移到 SQLite 数据库

使用场景：
- 首次部署时，把旧的 CSV 数据导入数据库
- 数据格式升级时，重新导入
- 备份恢复时

代码行数：69 行
"""

import os
import sys

# 导入基类，所有模式都必须继承 IEngineMode
from .base import IEngineMode

# 添加父目录到 Python 路径，这样可以导入 alpha_search.py 中的函数
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class MigrateMode(IEngineMode):
    """
    数据迁移模式

    工作流程：
    1. 读取漏斗 CSV (alpha_funnel_analyst4.csv)
    2. 读取种子 CSV (alpha_seeds_analyst4.csv)
    3. 逐行解析，计算归因信息
    4. 写入 SQLite 数据库
    5. 打印统计信息
    """

    def execute(self):
        """
        执行数据迁移（主函数）

        这个方法是模式的入口，由 ModeDispatcher.dispatch() 调用
        """
        # ── 延迟导入：只在执行时才导入，避免启动时加载所有依赖 ──
        import pandas as pd
        from alpha_search import (
            Config,              # 配置对象（包含 DATASETID 等）
            get_db,              # 获取数据库实例的函数
            _compute_attribution, # 计算归因信息的函数
            RESULTS_FILE,        # 漏斗 CSV 文件路径
            SEED_FILE            # 种子 CSV 文件路径
        )

        # ── 初始化 ──
        db = get_db()  # 获取 SQLite 数据库实例
        migrated = 0   # 成功迁移的记录数
        skipped = 0    # 跳过的记录数

        # ── 遍历两个 CSV 文件 ──
        # RESULTS_FILE = "alpha_funnel_analyst4.csv" (漏斗)
        # SEED_FILE = "alpha_seeds_analyst4.csv" (种子)
        for csv_path, label in [(RESULTS_FILE, "漏斗"), (SEED_FILE, "种子")]:

            # 检查文件是否存在
            if not os.path.exists(csv_path):
                print(f"⏭️ {label} CSV 不存在: {csv_path}")
                continue

            # 读取 CSV 文件
            # on_bad_lines='skip'：遇到格式错误的行跳过，不报错
            # engine='python'：使用 Python 解析器（更宽容）
            # encoding='utf-8'：指定编码（避免中文乱码）
            df = pd.read_csv(csv_path, on_bad_lines='skip', engine='python', encoding='utf-8')

            # 检查是否为空
            if len(df) == 0:
                print(f"⏭️ {label} CSV 为空")
                continue

            print(f"📥 迁移 {label} CSV: {len(df)} 条记录...")

            # ── 逐行处理 ──
            for _, row in df.iterrows():
                # 将 DataFrame 行转为字典
                record = row.to_dict()

                # 兼容旧格式：旧版用 'sharpe'，新版用 'is_sharpe'
                if 'sharpe' in record and 'is_sharpe' not in record:
                    record['is_sharpe'] = record['sharpe']

                try:
                    # 计算归因信息（信号类型、字段类别、衰减regime等）
                    attribution = _compute_attribution(record)#3771

                    # 保存到 SQLite 数据库
                    db.save(record, attribution)
                    migrated += 1
                except Exception as e:
                    # 出错时跳过，只打印前3个错误
                    skipped += 1
                    if skipped <= 3:
                        print(f"  ⚠️ 跳过: {str(record.get('expression', ''))[:60]}... ({e})")

        # ── 打印统计信息 ──
        print(f"\n✅ 迁移完成: {migrated} 条入库, {skipped} 条跳过")
        print(f"🗄️  数据库当前总量: {db.count()} 条")

        # 打印字段对统计（哪些字段组合产出最多）
        try:
            stats = db.get_field_pair_stats()
            if stats:
                print(f"📊 Top 5 字段对:")
                for s in stats[:5]:
                    print(f"    {s['field1']} × {s['field2']}: {s['cnt']}个 "
                          f"均值Sharpe={s['avg_sharpe']:.2f} 最佳={s['max_sharpe']:.2f}")
        except Exception:
            pass
