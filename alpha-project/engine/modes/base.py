# modes/base.py
"""
基础模块 —— 定义所有模式的接口和分发器

这个文件是八大模式的"骨架"，定义了：
1. IEngineMode —— 所有模式必须实现的抽象接口
2. ModeDispatcher —— 根据命令行参数选择并执行对应的模式
"""

from abc import ABC, abstractmethod
import importlib


class IEngineMode(ABC):
    """
    引擎模式抽象接口（策略模式）

    所有八大模式都必须继承这个类，并实现 execute() 方法。
    这样做的好处：
    - 新增模式只需继承 + 实现 execute()
    - 模式之间互不干扰
    - 可以统一调用方式

    用法示例：
        class MyMode(IEngineMode):
            def execute(self):
                print("我的模式逻辑")
    """

    @abstractmethod
    def execute(self) -> None:
        """
        执行该模式的全部逻辑（必须实现）

        这是每个模式的"主函数"，所有业务逻辑都写在这里。
        调用方式：MyMode().execute()
        """
        ...

    @property
    def name(self) -> str:
        """返回模式类名（用于日志显示）"""
        return self.__class__.__name__


class ModeDispatcher:
    """
    策略分发器 —— 根据命令行参数选择并执行对应的模式

    工作原理：
    1. 维护一个注册表 REGISTRY：模式名 → 模式类的路径
    2. 用户输入模式名（如 'generate'）
    3. 动态导入对应的模式类
    4. 实例化并执行

    用法：
        dispatcher = ModeDispatcher()
        dispatcher.dispatch('generate')  # 执行 Generate 模式
    """

    # 注册表：模式名 → 模式类的完整路径
    # 格式：'模式名': '模块路径.类名'
    # 延迟导入：只在真正需要时才加载，避免启动时加载所有依赖
    REGISTRY = {
        'generate': 'modes.generate.GenerateMode',      # 主搜索模式
        'sweep': 'modes.sweep.SweepMode',                # 参数扫荡模式
        'mutate': 'modes.mutate.MutateMode',              # 字段变异模式
        'evolve': 'modes.evolve.EvolveMode',              # 结构进化模式
        'tune': 'modes.tune.TuneMode',                    # 参数调优模式
        'pipeline': 'modes.pipeline.PipelineMode',        # 全自主流水线模式
        'retry_oos': 'modes.retry_oos.RetryOosMode',      # OOS 重试模式
        'migrate': 'modes.migrate.MigrateMode',            # 数据迁移模式
    }

    # 缓存已加载的模式类，避免重复导入
    _loaded_classes = {}

    @classmethod
    def list_modes(cls) -> list:
        """返回所有可用模式名（排序后）"""
        return sorted(cls.REGISTRY.keys())

    @classmethod
    def _load_mode_class(cls, mode_name: str):
        """
        延迟导入模式类

        工作原理：
        1. 先检查缓存，如果有直接返回
        2. 从 REGISTRY 获取模式类的路径（如 'modes.generate.GenerateMode'）
        3. 用 importlib 动态导入模块
        4. 从模块中获取类
        5. 缓存并返回

        好处：
        - 启动时不加载所有模式，只加载用户选择的那个
        - 减少启动时间和内存占用
        - 避免循环导入问题
        """
        # 1. 检查缓存
        if mode_name in cls._loaded_classes:
            return cls._loaded_classes[mode_name]

        # 2. 获取模式类路径
        class_path = cls.REGISTRY.get(mode_name)
        if class_path is None:
            return None

        # 3. 动态导入
        # 拆分路径：'modes.generate.GenerateMode' → 模块='modes.generate', 类名='GenerateMode'
        module_path, class_name = class_path.rsplit('.', 1)
        try:
            # 导入模块
            module = importlib.import_module(module_path)
            # 从模块中获取类
            mode_class = getattr(module, class_name)
            # 4. 缓存
            cls._loaded_classes[mode_name] = mode_class
            return mode_class
        except (ImportError, AttributeError) as e:
            print(f"❌ 无法加载模式 {mode_name}: {e}")
            return None

    def dispatch(self, mode_name: str) -> None:
        """
        根据模式名分派执行

        这是整个系统的"总入口"，用户输入模式名，这里负责：
        1. 加载对应的模式类
        2. 实例化模式对象
        3. 调用 execute() 执行

        Args:
            mode_name: 模式名，如 'generate', 'sweep', 'pipeline'
        """
        # 1. 加载模式类
        mode_cls = self._load_mode_class(mode_name)
        if mode_cls is None:
            print(f"❌ 未知模式: {mode_name}")
            print(f"   可用模式: {', '.join(self.list_modes())}")
            import sys
            sys.exit(1)

        # 2. 实例化
        strategy = mode_cls()

        # 3. 执行
        print(f"\n🎯 执行策略: {strategy.name} (模式: {mode_name})")
        strategy.execute()
