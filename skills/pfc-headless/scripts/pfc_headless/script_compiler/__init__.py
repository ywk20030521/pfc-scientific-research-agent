"""HL embedded script compiler package (spec -> FISH/Python -> execution plan)."""
from .spec import PROGRAM_SPEC_SCHEMA, COMPILER_VERSION, ProgramCompileError
from .manual import DEFAULT_ENGINE_VERSION, ingest_manual_docs, plan_manual_queries
from .compiler import is_program_spec, compile_program_spec, write_script_bundle
from .presets import (
    PRESET_BUILDERS,
    build_brazilian_spec,
    build_direct_shear_spec,
    build_preset,
    build_triaxial_spec,
    build_ucs_spec,
)
from .planner import (
    plan_from_compiled,
    PLAN_CONTRACT,
    PLAN_FILE_NAME,
    apply_execution_plan_to_config,
    build_execution_plan,
    compile_to_plan,
    is_execution_plan,
    load_execution_plan,
    verify_execution_plan,
    write_execution_plan,
)

__all__ = [
    "PROGRAM_SPEC_SCHEMA", "COMPILER_VERSION", "DEFAULT_ENGINE_VERSION", "ProgramCompileError",
    "is_program_spec", "compile_program_spec", "write_script_bundle",
    "ingest_manual_docs", "plan_manual_queries",
    "PRESET_BUILDERS", "build_preset", "build_ucs_spec", "build_brazilian_spec",
    "build_triaxial_spec", "build_direct_shear_spec",
    "PLAN_CONTRACT", "PLAN_FILE_NAME", "build_execution_plan", "compile_to_plan", "plan_from_compiled", "is_execution_plan",
    "load_execution_plan", "verify_execution_plan", "write_execution_plan",
    "apply_execution_plan_to_config",
]
