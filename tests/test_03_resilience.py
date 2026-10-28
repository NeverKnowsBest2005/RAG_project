"""第三层：健壮性用例。

覆盖四类故障：参数错误、模型故障、工具故障、流中断。
这些用例是"页面能打开"和"系统真的能用"之间的分界线。

大部分用例依赖 `tests/fake_server.py` 的 `__TRIGGER_XXX__` 触发标记。
连真实后端时它们会被自动跳过 —— 这不代表不用测，而是要求你换一种注入方式：

    # 模型超时：把 base_url 指向一个黑洞端口，或把 LLM 配置改成不可达地址
    $env:RAG_BASE_URL="http://127.0.0.1:8000"

真实后端的故障注入方法见 tests/README.md 的"如何测异常路径"。
"""

from __future__ import annotations

import unittest

from tests.base import base_url, is_live, register_cases


class ResilienceCases(unittest.TestCase):
    """参数错误 / 模型故障 / 工具故障 / 流中断。"""

    @classmethod
    def setUpClass(cls) -> None:
        mode = "真实后端" if is_live() else "契约参考实现(fake_server)"
        print(f"\n[健壮性] 测试目标：{base_url()}  模式：{mode}")


class DeployCases(unittest.TestCase):
    """部署类用例。这类用例是人工执行的，自动跑会直接跳过。

    跳过不是"通过"。请按 docs/验收清单.md 里的步骤真正做一遍，并留下记录。
    """


register_cases(ResilienceCases, "resilience")
register_cases(DeployCases, "deploy")


if __name__ == "__main__":
    unittest.main()
