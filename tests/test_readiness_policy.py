from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))

import readiness  # noqa: E402


def _decision(topic: str, content: str = "") -> dict:
    return {
        "topic": topic,
        "status": "CONFIRMED",
        "user_response": {
            "content": content,
            "confirmed": True,
            "source": "USER_INPUT",
        },
    }


class ReadinessPolicyTests(unittest.TestCase):
    def test_p1_first_group_is_three_related_mandatory_topics(self) -> None:
        evaluation = readiness.evaluate("P1")
        self.assertEqual(
            evaluation["next_question_group"],
            ["材料对象", "科学问题", "实验类型"],
        )
        self.assertEqual(len(evaluation["next_question_group"]), 3)
        self.assertEqual(
            evaluation["mandatory_missing"],
            ["材料对象", "科学问题", "实验类型", "仿真维度", "验证基准"],
        )
        self.assertEqual(evaluation["conditional_missing"], [])

    def test_untriggered_conditional_topic_is_not_required(self) -> None:
        evaluation = readiness.evaluate("P1", decisions=[
            _decision("材料对象", "花岗岩试样"),
            _decision("科学问题", "强度劣化规律"),
            _decision("实验类型", "单轴压缩"),
            _decision("仿真维度", "PFC3D"),
            _decision("验证基准", "数值可复现"),
        ])
        self.assertEqual(evaluation["required"], [])
        self.assertEqual(
            evaluation["skipped_conditional"],
            ["观测通道", "对照与反证", "几何量级"],
        )

    def test_triggered_conditional_topic_becomes_required(self) -> None:
        evaluation = readiness.evaluate("P1", decisions=[
            _decision("材料对象", "花岗岩试样"),
            _decision("科学问题", "强度劣化规律"),
            _decision("实验类型", "单轴压缩"),
            _decision("仿真维度", "PFC3D"),
            _decision("验证基准", "室内试验应力应变曲线"),
        ])
        self.assertIn("观测通道", evaluation["required"])
        self.assertNotIn("观测通道", evaluation["skipped_conditional"])

    def test_mandatory_topic_cannot_be_closed_as_not_applicable(self) -> None:
        evaluation = readiness.evaluate("P1", decisions=[
            _decision("材料对象", "花岗岩试样"),
            _decision("科学问题", "强度劣化规律"),
            _decision("实验类型", "不适用：本次不做实验"),
            _decision("仿真维度", "PFC3D"),
            _decision("验证基准", "数值可复现"),
        ])
        self.assertIn("实验类型", evaluation["invalid_not_applicable"])
        self.assertIn("实验类型", evaluation["required"])

    def test_conditional_topic_accepts_explicit_not_applicable(self) -> None:
        evaluation = readiness.evaluate("P1", decisions=[
            _decision("材料对象", "花岗岩试样"),
            _decision("科学问题", "强度劣化规律"),
            _decision("实验类型", "单轴压缩"),
            _decision("仿真维度", "PFC3D"),
            _decision("验证基准", "室内试验应力应变曲线"),
            _decision("观测通道", "不适用：本研究不采集观测通道"),
        ])
        self.assertIn("观测通道", evaluation["not_applicable"])
        self.assertNotIn("观测通道", evaluation["required"])

    def test_p1_confirms_dimension_topic_but_p3_hard_checks_content(self) -> None:
        """The P1 gate checks the question was answered; P3 parses the answer.

        A P1 answer like "单轴压缩" confirms the 仿真维度 topic, so P1 does not
        re-open it. The same answer is rejected by the P3 launch-path gate,
        which must extract one unambiguous PFC2D/PFC3D choice.
        """
        evaluation = readiness.evaluate("P1", decisions=[
            _decision("材料对象", "花岗岩试样"),
            _decision("科学问题", "强度劣化规律"),
            _decision("实验类型", "单轴压缩"),
            _decision("仿真维度", "单轴压缩"),
            _decision("验证基准", "数值可复现"),
        ])
        self.assertNotIn("仿真维度", evaluation["required"])

        import stop_guard

        self.assertIsNone(stop_guard._engine_dimension("单轴压缩"))
        self.assertEqual(
            stop_guard._engine_dimension("PFC3D 单轴压缩"),
            "pfc3d",
        )

    def test_particle_scale_is_mandatory_for_pfc(self) -> None:
        evaluation = readiness.evaluate("P2")
        self.assertIn("颗粒尺度匹配", evaluation["mandatory_missing"])
        self.assertNotIn("颗粒尺度匹配", evaluation["skipped_conditional"])

    def test_p2_first_group_does_not_reopen_p1(self) -> None:
        evaluation = readiness.evaluate("P2")
        self.assertEqual(
            evaluation["next_question_group"],
            ["强度目标", "几何尺寸"],
        )
        self.assertNotIn("材料对象", evaluation["required"])
        self.assertIn("标定参数", evaluation["skipped_conditional"])


if __name__ == "__main__":
    unittest.main()
