"""Official manual evidence verification delegated to Itasca MCP (PFC 9.0)."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable

from .spec import DEFAULT_ENGINE_VERSION, PROGRAM_SPEC_SCHEMA, ProgramCompileError, _tokens

STATIC_VERIFIED_HEADS_9_0 = frozenset({
    "model new", "model domain", "model random", "model large-strain",
    "model clean", "model save", "model restore", "model solve", "model energy",
    "ball generate", "ball distribute", "ball delete", "ball attribute",
    "wall generate", "wall attribute", "wall servo",
    "contact cmat", "contact model", "contact method", "contact property",
    "cycle", "program call", "fish define", "fish callback",
})


def _literal_stage_commands(spec: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for stage in spec.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        for key in ("commands", "setup", "post_solve"):
            value = stage.get(key)
            if isinstance(value, list):
                texts.extend(str(v) for v in value if v)
    solve = spec.get("solve")
    if solve:
        texts.extend(solve if isinstance(solve, list) else [str(solve)])
    return texts


def _command_texts_from_spec(spec_or_compiled: dict[str, Any]) -> list[str]:
    """Extract command text for query planning.

    config_patch / compiled / ExecutionPlan inputs never recompile. A raw program_spec
    without config_patch is compiled locally ONCE (pure offline function) to obtain the
    exact command heads; on compile failure falls back to literal stage commands.
    """
    if not isinstance(spec_or_compiled, dict):
        return []
    if isinstance(spec_or_compiled.get("compiled"), dict):
        return _command_texts_from_spec(spec_or_compiled["compiled"])
    cp = spec_or_compiled.get("config_patch")
    if isinstance(cp, dict):
        setup = cp.get("setup") or []
        solve = cp.get("solve") or []
        return list(setup if isinstance(setup, list) else [setup]) + (
            list(solve) if isinstance(solve, list) else [solve]
        )
    if "stages" in spec_or_compiled:
        try:
            from .compiler import compile_program_spec
            compiled_once = compile_program_spec(spec_or_compiled, _check_manual=False)
            return _command_texts_from_spec({"config_patch": compiled_once["config_patch"]})
        except ProgramCompileError:
            return _literal_stage_commands(spec_or_compiled)
    return []


def plan_manual_queries(
    spec_or_compiled: dict[str, Any],
    *,
    software: str = "pfc",
    version: str = DEFAULT_ENGINE_VERSION,
    tool_surface: str = "merged",
) -> list[dict[str, Any]]:
    """Build real Itasca MCP tool call specs for command manual verification.

    tool_surface="merged" targets upstream >=0.11 (itasca_browse_doc with source="commands");
    tool_surface="legacy" targets upstream <=0.8 (itasca_browse_commands). Explicit version is
    always included because upstream defaults differ across versions (7.0 vs 9.0).
    Never recompiles program_spec internally.
    """
    command_texts = _command_texts_from_spec(spec_or_compiled)
    heads = _unique_command_heads(command_texts, [])
    queries: list[dict[str, Any]] = []
    for chosen in heads:
        if tool_surface == "legacy":
            queries.append({
                "service": "itasca-mcp",
                "tool": "itasca_browse_commands",
                "operation": "browse_commands",
                "arguments": {"software": software, "command": chosen, "version": version},
            })
        else:
            queries.append({
                "service": "itasca-mcp",
                "tool": "itasca_browse_doc",
                "operation": "browse_doc",
                "arguments": {
                    "software": software,
                    "source": "commands",
                    "path": chosen,
                    "version": version,
                },
            })
    return queries


def ingest_manual_docs(docs: Iterable[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Normalize raw Itasca MCP query/browse responses or entries into a lookup map.

    Accepts raw MCP payloads (``{"ok": true, "data": {"entries": [...]}}``),
    single entries (``{"doc": {"command": ...}, "category": ...}``), or query
    entries (``{"path": "wall servo", ...}``).
    """
    index: dict[str, dict[str, Any]] = {}

    def add_entry(entry: dict[str, Any], fallback_version: str) -> None:
        if not isinstance(entry, dict):
            return
        doc = entry.get("doc") if isinstance(entry.get("doc"), dict) else {}
        path = str(
            entry.get("command_path")
            or entry.get("path")
            or doc.get("command_path")
            or doc.get("path")
            or ""
        ).strip()
        cat = str(entry.get("category") or doc.get("category") or "").strip()
        cmd = str(entry.get("command") or doc.get("command") or "").strip()
        if not path and cmd:
            # Upstream itasca_browse_doc (>=0.11) puts the FULL command in `command`
            # (e.g. category="wall", command="wall servo"); do not prepend category twice.
            if not cat or cmd.lower() == cat.lower() or cmd.lower().startswith(cat.lower() + " "):
                path = cmd.strip()
            else:
                path = f"{cat} {cmd}".strip()
        if not path and entry.get("name") and (doc.get("syntax") or entry.get("syntax")):
            path = str(entry.get("name")).strip()
        if not path:
            return
        version = str(entry.get("version") or doc.get("version") or fallback_version)
        syntax = str(doc.get("syntax") or entry.get("syntax") or "")
        raw_kw = doc.get("keywords") or entry.get("keywords") or []
        clean_kw: set[str] = set()
        if isinstance(raw_kw, list):
            for item in raw_kw:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                syn = str(item.get("syntax") or "")
                # Ignore scraper noise like "kwd:..." or single-token keyword mislabels.
                if name and not name.startswith("kwd:") and " " not in name and len(name) > 1:
                    if name not in {"add", "remove", "mechanical", "thermal", "subspringnetwork"}:
                        clean_kw.add(name.lower())
        key = " ".join(path.lower().split())
        rec = index.setdefault(key, {
            "command_path": key, "versions": [], "keywords": set(), "syntax": syntax, "sources": []
        })
        rec_versions = [version]
        raw_vers = entry.get("versions") or doc.get("versions") or entry.get("available_versions")
        if isinstance(raw_vers, list) and raw_vers:
            rec_versions = [str(v) for v in raw_vers if v]
        if not rec.get("versions"):
            rec["versions"] = []
        for v_item in rec_versions:
            if v_item not in rec["versions"]:
                rec["versions"].append(v_item)
        rec["keywords"].update(clean_kw)
        if syntax and not rec["syntax"]:
            rec["syntax"] = syntax
        rec["sources"].append("itasca-mcp-official-manual")

    def walk(node: Any, ver: str = DEFAULT_ENGINE_VERSION) -> None:
        if isinstance(node, dict):
            if "entries" in node and isinstance(node["entries"], list):
                for e in node["entries"]:
                    add_entry(e, str(node.get("summary", {}).get("version") or ver))
            elif isinstance(node.get("data"), dict) and isinstance(node["data"].get("entries"), list):
                walk(node["data"], ver)
            else:
                add_entry(node, ver)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item, ver)

    if docs:
        walk(docs)
    return index


def _first_meaningful_tokens(block: str) -> list[str]:
    for line in block.splitlines():
        s = line.strip()
        if s and not s.startswith(";") and not s.startswith("#"):
            return _tokens(s)
    return []


def _verify_manual(
    setup_blocks: list[str],
    solve_commands: list[str],
    manual_docs: Any,
    manual_lookup: Callable[..., Any] | None,
    strict_manual: bool,
    *,
    version: str = DEFAULT_ENGINE_VERSION,
    tool_surface: str = "merged",
) -> dict[str, Any]:
    index = ingest_manual_docs(manual_docs)
    if manual_lookup is not None:
        # Optional live host callback: given (command_path, version) -> doc entry
        try:
            extra_docs = []
            candidates = _unique_command_heads(setup_blocks, solve_commands)
            for head in candidates:
                reply = manual_lookup(head, version)
                if reply is not None:
                    extra_docs.append(reply)
            live_idx = ingest_manual_docs(extra_docs)
            for key, rec in live_idx.items():
                if key not in index:
                    index[key] = rec
        except Exception as exc:  # Never hide lookup failure behind fake PASS
            return {
                "status": "MANUAL_LOOKUP_ERROR",
                "error": str(exc),
                "checked": [],
                "unverified": _unique_command_heads(setup_blocks, solve_commands),
                "suggested_queries": plan_manual_queries({"config_patch": {"setup": setup_blocks, "solve": solve_commands}}, version=version, tool_surface=tool_surface),
            }

    if not index:
        return {
            "status": "NOT_VERIFIED_OFFLINE",
            "note": "No Itasca MCP manual evidence supplied; compiler does not claim manual PASS.",
            "checked": [],
            "unverified": _unique_command_heads(setup_blocks, solve_commands),
            "suggested_queries": plan_manual_queries({"config_patch": {"setup": setup_blocks, "solve": solve_commands}}, version=version, tool_surface=tool_surface),
        }

    checked: list[dict[str, Any]] = []
    unverified: list[str] = []
    rejected: list[dict[str, Any]] = []
    for block in list(setup_blocks) + list(solve_commands):
        toks = _first_meaningful_tokens(block)
        if not toks:
            continue
        low = [t.lower() for t in toks]
        # Determine candidate 2-word / 1-word command paths in index.
        candidates = []
        if len(low) >= 2 and low[0] != "fish":
            candidates.append(" ".join(low[:2]))
        if low[0] == "fish" and len(low) >= 2:
            candidates.append("fish " + low[1])
        candidates.append(low[0])
        matched_key = next((c for c in candidates if c in index), None)
        if matched_key is None:
            label = " ".join(low[:2]) if len(low) >= 2 else low[0]
            # A fish define block body is not top-level command syntax; skip blocks.
            if block.lstrip().startswith("fish define") and block.count("\n") > 1:
                continue
            unverified.append(label)
            continue
        rec = index[matched_key]
        if version not in rec["versions"] and rec["versions"]:
            rejected.append({
                "command": matched_key, "reason": "manual_evidence_version_mismatch",
                "documented_versions": rec["versions"],
            })
            continue
        # Keyword scraping in some manual docs has noisy entries; proofread at
        # command-path + documented version level and say so explicitly.
        checked.append({
            "command": matched_key,
            "scope": "command_path_and_version",
            "evidence": "itasca-mcp-manual",
            "versions": rec["versions"],
        })

    dedup_unverified = sorted(set(unverified))
    if rejected:
        status = "REJECTED_BY_MANUAL_EVIDENCE"
    elif strict_manual and dedup_unverified:
        status = "INCOMPLETE_MANUAL_COVERAGE"
    elif dedup_unverified:
        status = "PARTIAL_VERIFIED_WITH_UNVERIFIED_COMMANDS"
    else:
        status = "PASS_AGAINST_ITASCA_MCP_MANUAL"
    return {
        "status": status,
        "checked_count": len({c["command"] for c in checked}),
        "checked": sorted({c["command"] for c in checked}),
        "unverified": dedup_unverified,
        "rejected": rejected,
        "suggested_queries": plan_manual_queries(
            {"config_patch": {"setup": [u for u in dedup_unverified], "solve": []}},
            version=version,
            tool_surface=tool_surface,
        ),
    }


def _unique_command_heads(setup_blocks: list[str], solve_commands: list[str]) -> list[str]:
    heads: list[str] = []
    for block in list(setup_blocks) + list(solve_commands):
        toks = [t.lower() for t in _first_meaningful_tokens(block)]
        if not toks:
            continue
        head = " ".join(toks[:2]) if len(toks) >= 2 and toks[0] != "fish" else ("fish define" if toks[0] == "fish" else toks[0])
        if head not in heads:
            heads.append(head)
    return heads


