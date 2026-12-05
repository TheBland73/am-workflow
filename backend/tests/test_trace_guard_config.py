"""可追溯守门的配置解析：``strict`` 写 "false" 必须真的关闭严格模式。

``RoleContext.cfg`` 只做取值不做类型转换，节点 config 里的布尔一般写成字符串；
过去用 ``bool("false")`` 判断，结果是 True，降级开关形同虚设。
"""

from app.engine.roles.handlers.gates.traceability import _as_bool


def test_explicit_false_strings_close_strict_mode() -> None:
    for value in ("false", "False", "FALSE", "0", "no", "off", "none", "null", ""):
        assert _as_bool(value) is False, value
    assert _as_bool(0) is False
    assert _as_bool(False) is False


def test_absent_value_uses_call_site_default() -> None:
    assert _as_bool(None) is True
    assert _as_bool(None, False) is False


def test_true_like_values_stay_true() -> None:
    for value in ("true", "True", "1", "yes", "on", 1, 2.5, True):
        assert _as_bool(value) is True, value
