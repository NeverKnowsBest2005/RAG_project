"""第二层：问答质量用例。

用例内容定义在 `tests/fixtures/questions.yaml`，这里只负责把它们挂成测试方法。
改用例请改 yaml，不要改这个文件。
"""

from __future__ import annotations

import unittest

from tests.base import base_url, is_live, register_cases


class QualityCases(unittest.TestCase):
    """模拟真实用户提问，检查"答案对不对、引用准不准"。"""

    @classmethod
    def setUpClass(cls) -> None:
        mode = "真实后端" if is_live() else "契约参考实现(fake_server)"
        print(f"\n[问答质量] 测试目标：{base_url()}  模式：{mode}")


register_cases(QualityCases, "quality")


if __name__ == "__main__":
    unittest.main()
