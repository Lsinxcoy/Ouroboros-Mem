"""记忆核心事件类型（单一事实源，供 EventBus 注册）。"""

MEMORY_EVENTS = (
    "memory.write",
    "memory.query",
    "memory.forget",
    "memory.consolidate",
    "memory.reflect",
)


def register_all(bus, producer: str = "memory") -> None:
    """幂等注册；重复调用安全。"""
    for type_name in MEMORY_EVENTS:
        bus.register_type(type_name, {}, [producer])
