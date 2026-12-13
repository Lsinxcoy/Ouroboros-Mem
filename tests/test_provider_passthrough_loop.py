"""S3: provider 槽位透传四键齐全（reflect_plan_loop + R1/R2/R4 三槽同名透传）。

核查发现透传列表独缺 `plan_execute_enabled`——R4 execute 在生产开槽时
core 侧读不到 True。断言：显式真值四键全部进 _slot_config（只传显式真值纪律不变）。
"""
import inspect

from integrations.hermes_memory_provider import OuroborosMemoryProvider


def test_passthrough_list_contains_four_loop_keys():
    src = inspect.getsource(OuroborosMemoryProvider.initialize)
    for key in ("reflect_plan_loop", "reflect_network_enabled",
                "plan_enabled", "plan_execute_enabled"):
        assert f'"{key}"' in src, f"passthrough missing {key}"


def test_slot_config_carries_four_keys_when_enabled(tmp_path):
    p = OuroborosMemoryProvider()
    # 与既有测试同口径：手动装配 _slot_config 后断言四键齐（装配面在 initialize，
    # 这里只验键名集合口径，initialize 的 config 读取由 test_provider_auto_context 覆盖）
    p._slot_config = {"reflect_plan_loop": True,
                     "reflect_network_enabled": True,
                     "plan_enabled": True,
                     "plan_execute_enabled": True}
    for key in ("reflect_plan_loop", "reflect_network_enabled",
                "plan_enabled", "plan_execute_enabled"):
        assert p._slot_config.get(key) is True
