from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "skills" / "pfc-interaction" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

import dedup_check  # noqa: E402
from pfc_headless.model_build import ModelBuildError, compile_spec  # noqa: E402
from pfc_plugin import stage_policy  # noqa: E402
from pfc_plugin.host_questions import resolve_host_question_transport  # noqa: E402
from pfc_plugin.installation import project_roots_status  # noqa: E402
from pfc_plugin.runtime import WorkflowStore  # noqa: E402
from pfc_plugin.transition_validators import run_validators  # noqa: E402


def _brazilian_spec() -> dict:
    return {
        "spec_version": "1.0.0",
        "recipe_id": "brazilian_disc",
        "dimension": 3,
        "seed": 20261207,
        "geometry": {
            "shape": "cylinder",
            "radius_m": 0.025,
            "height_m": 0.025,
        },
        "particles": {
            "radius_m": 0.0012,
            "density_kg_m3": 2500.0,
            "damping": 0.7,
        },
        "contact_model": {
            "type": "linearpbond",
            "emod_pa": 1.0e10,
            "kratio": 2.0,
            "friction": 0.5,
            "pb_tensile_pa": 5.0e6,
            "pb_cohesion_pa": 1.0e7,
            "pb_friction_deg": 30.0,
        },
        "loading": {"axis": "x", "target_strain": 0.01, "duration_s": 20.0},
        "solve": {
            "settle_cycles": 1000,
            "segment_cycles": 5000,
            "max_segments": 200,
        },
        "sampling": {
            "interval_cycles": 5000,
            "capture_contacts": False,
            "fracture_observer": True,
        },
    }


class AuditFixTests(unittest.TestCase):
    def setUp(self) -> None:
        self._key_dir = tempfile.TemporaryDirectory()
        self.previous_key = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self._key_dir.name) / "workflow-state.key"
        )
        self.temp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp.name) / "state"

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        else:
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = self.previous_key
        self.temp.cleanup()
        self._key_dir.cleanup()

    def _store(self, **kwargs) -> WorkflowStore:
        return WorkflowStore(
            self.state_dir,
            project_id=kwargs.pop("project_id", "p1"),
            root=ROOT,
            **kwargs,
        )

    def test_experiment_id_is_adopted_once_and_then_immutable(self) -> None:
        created = self._store().create()
        self.assertIsNone(created["experiment_id"])
        adopted = self._store(experiment_id="exp1").create()
        self.assertEqual(adopted["experiment_id"], "exp1")
        self.assertTrue(adopted["experiment_id_adopted"])
        with self.assertRaises(ValueError) as caught:
            self._store(experiment_id="exp2").create()
        self.assertIn("WORKFLOW_EXPERIMENT_ID_IMMUTABLE", str(caught.exception))

    def test_brazilian_disc_compiles_diametral_loading(self) -> None:
        compiled = compile_spec(_brazilian_spec())
        commands = compiled["config_patch"]["setup"]
        self.assertEqual(compiled["recipe_id"], "brazilian_disc")
        self.assertEqual(compiled["config_patch"]["load_axis"], "x")
        self.assertTrue(
            any(
                command.startswith("wall generate name 'bottom' polygon (-0.025,")
                for command in commands
            )
        )
        self.assertIn(
            "wall attribute velocity-x -2.5e-05 range name 'top'", commands
        )
        self.assertAlmostEqual(
            compiled["manifest"]["loading"]["characteristic_length_m"], 0.05
        )
        self.assertEqual(compiled["manifest"]["estimated_ball_count"], 3142)

    def test_unknown_recipe_returns_model_recipe_unknown(self) -> None:
        spec = _brazilian_spec()
        spec["recipe_id"] = "not_a_recipe"
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_RECIPE_UNKNOWN")
        self.assertIn(
            "brazilian_disc", caught.exception.details["supported_recipes"]
        )

    def test_project_roots_status_is_not_pass_when_unset(self) -> None:
        policy = ROOT / "config" / "policies" / "execution_boundary.json"
        original = json.loads(policy.read_text(encoding="utf-8"))
        env_name = str(original.get("project_root_env") or "PFC_PROJECT_ROOTS")
        previous = os.environ.pop(env_name, None)
        try:
            result = project_roots_status(ROOT)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["detail"], "PROJECT_ROOTS_UNSET")
        finally:
            if previous is not None:
                os.environ[env_name] = previous

    def test_design_review_must_exist_and_has_no_conflict(self) -> None:
        store = self._store()
        store.create()
        results = run_validators(
            [{"id": "research.design.verify", "version": "1.0.0"}],
            record=store.load(),
        )
        self.assertEqual(results[0]["status"], "FAIL")
        review = Path(self.temp.name) / "review.json"
        review.write_text(
            json.dumps(
                {
                    "stage": "P1",
                    "capability_baseline": {"M1_M6": "NOT_IMPLEMENTED"},
                    "slots": [{"topic": "材料对象", "verdict": "PASS"}],
                }
            ),
            encoding="utf-8",
        )
        store.bind_object(object_type="re_design_review", object_ref=str(review))
        results = run_validators(
            [{"id": "research.design.verify", "version": "1.0.0"}],
            record=store.load(),
        )
        self.assertEqual(results[0]["status"], "PASS")
        self.assertEqual(results[0]["verification"], "NOT_VERIFIED")

    def test_approval_topic_is_not_asked_before_calibration_plan_exists(self) -> None:
        decisions = [
            {
                "topic": "强度目标",
                "status": "CONFIRMED",
                "user_response": {
                    "confirmed": True,
                    "source": "USER_INPUT",
                    "content": "数值复现",
                },
            }
        ]
        plan = stage_policy.build_stage_entry_plan(
            "RESEARCH_PLANNING",
            "CALIBRATION_READY",
            {"objects": {}, "record_version": 1},
            decisions,
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertIn("calibration_plan", plan["missing_objects"])
        self.assertNotIn("参数方案批准", plan["next_question_group"])
        self.assertEqual(plan["next_tool_calls"], ["workflow_bind"])

    def test_bind_rejects_paths_outside_the_project_and_skips_noops(self) -> None:
        store = self._store()
        store.create()
        project = Path(self.temp.name) / "project"
        project.mkdir()
        outside = Path(self.temp.name) / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            store.bind_object(
                object_type="model",
                object_ref=str(outside),
                project_path=str(project),
            )
        self.assertIn("OBJECT_OUTSIDE_PROJECT", str(caught.exception))
        inside = project / "model.json"
        inside.write_text("{}", encoding="utf-8")
        store.bind_object(
            object_type="model",
            object_ref=str(inside),
            project_path=str(project),
        )
        version = store.load()["record_version"]
        store.bind_object(
            object_type="model",
            object_ref=str(inside),
            project_path=str(project),
        )
        self.assertEqual(store.load()["record_version"], version)

    def test_dimension_alias_is_not_asked_again(self) -> None:
        verdict = dedup_check.check("仿真维度", "console3D", set())
        self.assertFalse(verdict["should_ask"])
        self.assertEqual(verdict["topic_key"], "引擎维度")
        self.assertEqual(verdict["value"], "pfc3d")

    def test_claude_prefers_native_agent_question_over_elicitation(self) -> None:
        resolution = resolve_host_question_transport(
            {
                "client_info": {"name": "Claude Code", "version": "2.1.337"},
                "capability_keys": ["elicitation"],
            }
        )
        self.assertEqual(resolution["transport"], "agent-handoff")
        self.assertEqual(resolution["host_tool"], "AskUserQuestion")

    def test_handoff_without_pending_decision_tells_agent_to_propose_first(self) -> None:
        from pfc_plugin.ask_user import run_ask_user

        result = run_ask_user(
            {
                "questions": [
                    {
                        "id": "q1",
                        "title": "确认",
                        "prompt": "请选择",
                        "options": [{"label": "A"}, {"label": "B"}],
                    }
                ],
                "fallback": "agent",
            },
            elicitor=None,
            host_context={
                "client_info": {"name": "Claude Code"},
                "capability_keys": ["elicitation"],
            },
        )
        self.assertEqual(result["outcome"], "host_handoff")
        self.assertFalse(result["decision_pending"])
        self.assertIn(
            "action=propose", result["host_handoff"]["instruction"]
        )


if __name__ == "__main__":
    unittest.main()
