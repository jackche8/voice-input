"""本地组件看护（逻辑层）：启动规格 spec、只读探针 probes、状态机 machine、进程记录 records、端口 ports、显存预检 gpu_preflight。

本包严格位于 `_v3` 业务层之下，仅单向依赖 `_platform` 与根核心模块，不在包初始化时隐式导入子模块。
"""
