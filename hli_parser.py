#!/usr/bin/env python3
"""DuckHLI v2.0 Parser, Type/Modifier Validator, and Skill Dispatch Planner.

Zero external dependencies (Python 3.12 stdlib only).
Supports BOTH:
  1. Canonical DuckHLI syntax & '|>' pipelines:
     MODIFY_3D(workbench_console.glb) + REFS[a.png, b.png] + SHAPES[ADD(box1), CARVE(cyl1)] @STRICT_REF @GROUND_Z0 | make console deeper
     CREATE_3D(stone_lantern.glb) @GROUND_Z0 |> MOVE_PLACE($CARRY, zone_alpha@(12, 0, -4)) |> ADD_LORE($CARRY) @INSPECTABLE @CONCISE_VOICE
  2. Studio emitted shorthand:
     HLI[MODIFY_3D] workbench_console.glb + 2 ref(s) + 2 shape(s) @STRICT_REF @GROUND_Z0 | optional note

CLI:
  python hli_parser.py "<expr>"
  python hli_parser.py --test
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent / "hli_language.json"
VALID_SHAPE_KINDS = ("ADD", "CARVE", "PROPORTION")
CONTEXT_BINDINGS = ("$TARGET", "$CARRY", "$REFS", "$SHAPES", "$WORLD")

_SHORTHAND_RE = re.compile(r"^\s*HLI\[\s*([A-Za-z0-9_]+)\s*\]\s*(.*)$", re.DOTALL)
_CANONICAL_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.DOTALL)
_MODIFIER_RE = re.compile(r"(?<![A-Za-z0-9_./\\])(@[A-Za-z_][A-Za-z0-9_]*)")
_REF_COUNT_RE = re.compile(r"^(\d+)\s*ref(?:\(s\)|s)?$", re.IGNORECASE)
_SHAPE_COUNT_RE = re.compile(r"^(\d+)\s*shape(?:\(s\)|s)?$", re.IGNORECASE)
_REGION_COUNT_RE = re.compile(r"^(\d+)\s*region(?:\(s\)|s)?$", re.IGNORECASE)
_MAP_SHORTHAND_RE = re.compile(r"^map\s*:\s*(.+)$", re.IGNORECASE)
_SHAPE_ITEM_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)\s*$", re.DOTALL)
_CLAUSE_BRACKET_RE = re.compile(r"^\s*(REFS|SHAPES)\s*\[(.*)\]\s*$", re.IGNORECASE | re.DOTALL)
_CLAUSE_PAREN_RE = re.compile(r"^\s*(REGION|MAP)\s*\((.*)\)\s*$", re.IGNORECASE | re.DOTALL)


def load_schema(schema_path: Path | str | None = None) -> dict[str, Any]:
    path = Path(schema_path) if schema_path else DEFAULT_SCHEMA_PATH
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "verbs" not in data or "modifiers" not in data:
        raise ValueError(f"Invalid HLI schema at {path}")
    return data


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def _split_top_level(text: str, delimiter: str) -> list[str]:
    """Split text by delimiter outside (), [], {}, and quotes."""
    parts: list[str] = []
    buf: list[str] = []
    depth_paren = depth_brack = depth_brace = 0
    quote: str | None = None
    i = 0
    dlen = len(delimiter)
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_brack += 1
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        if depth_paren == 0 and depth_brack == 0 and depth_brace == 0:
            if text[i : i + dlen] == delimiter:
                # Special guard: when splitting on single '|', do NOT split on '|>'
                if delimiter == "|" and i + 1 < n and text[i + 1] == ">":
                    buf.append(ch)
                    i += 1
                    continue
                parts.append("".join(buf))
                buf = []
                i += dlen
                continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    quote: str | None = None
    i = open_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1


def _extract_modifiers_outside_delimiters(text: str) -> tuple[str, list[str]]:
    """Extract @MODIFIER tokens appearing outside (), [], {}, and quotes."""
    mods: list[str] = []
    out: list[str] = []
    depth_paren = depth_brack = depth_brace = 0
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_brack += 1
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)

        if depth_paren == 0 and depth_brack == 0 and depth_brace == 0 and ch == "@":
            prev = text[i - 1] if i > 0 else " "
            # Distinguish @MODIFIER from world@(x,y,z) or email/path tokens
            if prev.isspace() or prev in ("", ")", "]", ","):
                m = re.match(r"@([A-Za-z_][A-Za-z0-9_]*)", text[i:])
                if m:
                    mods.append("@" + m.group(1).upper())
                    i += len(m.group(0))
                    continue
        out.append(ch)
        i += 1
    return "".join(out).strip(), mods


def _parse_clauses(
    clauses: list[str],
    stage_idx: int,
    diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    refs: list[str] = []
    ref_count: int | None = None
    shapes: list[dict[str, Any]] = []
    shape_count: int | None = None
    regions: list[dict[str, Any]] = []
    region_count: int | None = None
    map_target: str | None = None
    extra_clauses: list[str] = []

    for raw_clause in clauses:
        clause = raw_clause.strip()
        if not clause:
            continue

        m_br = _CLAUSE_BRACKET_RE.match(clause)
        if m_br:
            kind = m_br.group(1).upper()
            inner = m_br.group(2).strip()
            items = [_strip_quotes(x) for x in _split_top_level(inner, ",") if x.strip()]
            if kind == "REFS":
                refs.extend(items)
            elif kind == "SHAPES":
                for item in items:
                    ms = _SHAPE_ITEM_RE.match(item)
                    if ms:
                        skind = ms.group(1).upper()
                        sarg = _strip_quotes(ms.group(2))
                        if skind not in VALID_SHAPE_KINDS:
                            diagnostics.append({
                                "severity": "error",
                                "code": "UNKNOWN_SHAPE_KIND",
                                "stage": stage_idx,
                                "message": f"Unknown shape primitive '{skind}' in SHAPES[...]; expected one of {', '.join(VALID_SHAPE_KINDS)}.",
                            })
                        shapes.append({"kind": skind, "label": sarg})
                    else:
                        token_up = item.upper()
                        if token_up in VALID_SHAPE_KINDS:
                            shapes.append({"kind": token_up, "label": ""})
                        else:
                            diagnostics.append({
                                "severity": "error",
                                "code": "MALFORMED_SHAPE",
                                "stage": stage_idx,
                                "message": f"Malformed shape guide '{item}'; expected ADD(name), CARVE(name), or PROPORTION(name).",
                            })
            continue

        m_pr = _CLAUSE_PAREN_RE.match(clause)
        if m_pr:
            kind = m_pr.group(1).upper()
            inner = m_pr.group(2).strip()
            items = [_strip_quotes(x) for x in _split_top_level(inner, ",") if x.strip()]
            if kind == "REGION":
                regions.append({
                    "pos": items[0] if len(items) > 0 else "",
                    "radius": items[1] if len(items) > 1 else "",
                    "action": items[2] if len(items) > 2 else "",
                    "raw": inner,
                })
            elif kind == "MAP":
                map_target = items[0] if items else inner
            continue

        m_rc = _REF_COUNT_RE.match(clause)
        if m_rc:
            ref_count = int(m_rc.group(1))
            continue

        m_sc = _SHAPE_COUNT_RE.match(clause)
        if m_sc:
            shape_count = int(m_sc.group(1))
            continue

        m_rgc = _REGION_COUNT_RE.match(clause)
        if m_rgc:
            region_count = int(m_rgc.group(1))
            continue

        m_mp = _MAP_SHORTHAND_RE.match(clause)
        if m_mp:
            map_target = _strip_quotes(m_mp.group(1))
            continue

        extra_clauses.append(clause)

    return {
        "refs": refs,
        "ref_count": ref_count if ref_count is not None else len(refs),
        "shapes": shapes,
        "shape_count": shape_count if shape_count is not None else len(shapes),
        "regions": regions,
        "region_count": region_count if region_count is not None else len(regions),
        "map_target": map_target,
        "extra_clauses": extra_clauses,
    }


def _extract_bindings(tokens: list[str]) -> list[str]:
    found: list[str] = []
    for tok in tokens:
        for b in CONTEXT_BINDINGS:
            if b in tok and b not in found:
                found.append(b)
    return found


def _parse_stage(
    raw_stage: str,
    stage_idx: int,
    diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    text = raw_stage.strip()
    # Split trailing note on single top-level '|' (never '|>')
    note_split = _split_top_level(text, "|")
    head = note_split[0].strip()
    note = _strip_quotes("|".join(note_split[1:]).strip()) if len(note_split) > 1 else ""

    m_short = _SHORTHAND_RE.match(head)
    if m_short:
        syntax = "shorthand"
        verb = m_short.group(1).upper()
        rest = m_short.group(2).strip()
        rest_no_mods, modifiers = _extract_modifiers_outside_delimiters(rest)
        plus_parts = [p.strip() for p in _split_top_level(rest_no_mods, "+") if p.strip()]
        args: list[str] = []
        clause_parts: list[str] = []
        if plus_parts:
            first = plus_parts[0]
            # First part is target unless it's itself a clause like "2 ref(s)"
            if (
                _REF_COUNT_RE.match(first)
                or _SHAPE_COUNT_RE.match(first)
                or _REGION_COUNT_RE.match(first)
                or _MAP_SHORTHAND_RE.match(first)
                or _CLAUSE_BRACKET_RE.match(first)
                or _CLAUSE_PAREN_RE.match(first)
            ):
                clause_parts = plus_parts
            else:
                args = [_strip_quotes(a) for a in _split_top_level(first, ",") if a.strip()]
                clause_parts = plus_parts[1:]
        clauses = _parse_clauses(clause_parts, stage_idx, diagnostics)
        bindings = _extract_bindings(args + clauses["refs"] + ([clauses["map_target"]] if clauses["map_target"] else []))
        return {
            "index": stage_idx,
            "syntax": syntax,
            "verb": verb,
            "args": args,
            "target": args[0] if args else ("$CARRY" if stage_idx > 0 else "$TARGET"),
            "refs": clauses["refs"],
            "ref_count": clauses["ref_count"],
            "shapes": clauses["shapes"],
            "shape_count": clauses["shape_count"],
            "regions": clauses["regions"],
            "map_target": clauses["map_target"],
            "extra_clauses": clauses["extra_clauses"],
            "modifiers": modifiers,
            "bindings": bindings,
            "note": note,
            "raw": text,
        }

    m_canon = _CANONICAL_RE.match(head)
    if m_canon:
        syntax = "canonical"
        verb = m_canon.group(1).upper()
        open_idx = head.find("(")
        close_idx = _find_matching_paren(head, open_idx)
        if close_idx == -1:
            diagnostics.append({
                "severity": "error",
                "code": "UNCLOSED_PAREN",
                "stage": stage_idx,
                "message": f"Unclosed '(' in stage {stage_idx}: {head}",
            })
            arg_str = head[open_idx + 1 :]
            tail = ""
        else:
            arg_str = head[open_idx + 1 : close_idx]
            tail = head[close_idx + 1 :].strip()

        args = [_strip_quotes(a) for a in _split_top_level(arg_str, ",") if a.strip()]
        tail_no_mods, modifiers = _extract_modifiers_outside_delimiters(tail)
        plus_parts = [p.strip() for p in _split_top_level(tail_no_mods, "+") if p.strip()]
        clauses = _parse_clauses(plus_parts, stage_idx, diagnostics)
        bindings = _extract_bindings(args + clauses["refs"] + ([clauses["map_target"]] if clauses["map_target"] else []))
        return {
            "index": stage_idx,
            "syntax": syntax,
            "verb": verb,
            "args": args,
            "target": args[0] if args else ("$CARRY" if stage_idx > 0 else "$TARGET"),
            "refs": clauses["refs"],
            "ref_count": clauses["ref_count"],
            "shapes": clauses["shapes"],
            "shape_count": clauses["shape_count"],
            "regions": clauses["regions"],
            "map_target": clauses["map_target"],
            "extra_clauses": clauses["extra_clauses"],
            "modifiers": modifiers,
            "bindings": bindings,
            "note": note,
            "raw": text,
        }

    diagnostics.append({
        "severity": "error",
        "code": "SYNTAX_ERROR",
        "stage": stage_idx,
        "message": f"Could not parse stage {stage_idx} as canonical 'VERB(...)' or shorthand 'HLI[VERB] ...': {text!r}",
    })
    return {
        "index": stage_idx,
        "syntax": "unknown",
        "verb": "",
        "args": [],
        "target": "",
        "refs": [],
        "ref_count": 0,
        "shapes": [],
        "shape_count": 0,
        "regions": [],
        "map_target": None,
        "extra_clauses": [],
        "modifiers": [],
        "bindings": [],
        "note": note,
        "raw": text,
    }


def _extract_primary_param_types(verb_spec: dict[str, Any]) -> set[str]:
    params = verb_spec.get("params") or []
    if not params:
        return set()
    raw_type = str(params[0].get("type", ""))
    out: set[str] = set()
    for part in raw_type.split("|"):
        cleaned = part.strip().rstrip("[]")
        if cleaned:
            out.add(cleaned)
    return out


def parse_hli(
    expr: str,
    schema_path: Path | str | None = None,
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse and validate a DuckHLI statement or '|>' pipeline."""
    spec = schema if schema is not None else load_schema(schema_path)
    verbs_by_id: dict[str, dict[str, Any]] = {
        str(v["id"]).upper(): v for v in spec.get("verbs", []) if isinstance(v, dict) and v.get("id")
    }
    mods_by_id: dict[str, dict[str, Any]] = {
        str(m["id"]).upper(): m for m in spec.get("modifiers", []) if isinstance(m, dict) and m.get("id")
    }

    cleaned = "\n".join(
        line for line in expr.strip().splitlines() if line.strip() and not line.strip().startswith("#")
    ).strip()
    diagnostics: list[dict[str, Any]] = []

    if not cleaned:
        diagnostics.append({
            "severity": "error",
            "code": "EMPTY_EXPRESSION",
            "stage": 0,
            "message": "Empty DuckHLI expression.",
        })
        return {
            "valid": False,
            "schema_version": spec.get("version", "unknown"),
            "is_pipeline": False,
            "stages": [],
            "dispatch_plan": [],
            "diagnostics": diagnostics,
        }

    raw_stages = [s.strip() for s in _split_top_level(cleaned, "|>") if s.strip()]
    stages: list[dict[str, Any]] = []
    dispatch_plan: list[dict[str, Any]] = []

    for idx, raw_stage in enumerate(raw_stages):
        node = _parse_stage(raw_stage, idx, diagnostics)
        verb = node["verb"]
        verb_spec = verbs_by_id.get(verb)

        if verb and verb_spec is None:
            suggestion = difflib.get_close_matches(verb, list(verbs_by_id.keys()), n=1, cutoff=0.5)
            hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
            diagnostics.append({
                "severity": "error",
                "code": "UNKNOWN_VERB",
                "stage": idx,
                "message": f"Unknown DuckHLI verb '{verb}'.{hint}",
            })
        elif verb_spec is not None:
            node["signature"] = verb_spec.get("signature", "")
            node["returns"] = verb_spec.get("returns", "GoalReview")
            node["skill_name"] = verb_spec.get("skill_name", "")
            node["skill_path"] = verb_spec.get("skill_path", "")
            node["mirror_skill_path"] = verb_spec.get("mirror_skill_path", "")
            node["verify_gate"] = verb_spec.get("verify_gate", "")

            allowed_mods = {str(m).upper() for m in verb_spec.get("allowed_modifiers", [])}
            for mod in node["modifiers"]:
                if mod not in mods_by_id:
                    suggestion = difflib.get_close_matches(mod, list(mods_by_id.keys()), n=1, cutoff=0.5)
                    hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
                    diagnostics.append({
                        "severity": "error",
                        "code": "UNKNOWN_MODIFIER",
                        "stage": idx,
                        "message": f"Unknown modifier '{mod}'.{hint}",
                    })
                elif allowed_mods and mod not in allowed_mods:
                    diagnostics.append({
                        "severity": "error",
                        "code": "MODIFIER_NOT_ALLOWED",
                        "stage": idx,
                        "message": f"Modifier '{mod}' is not valid for verb '{verb}' (allowed: {', '.join(sorted(allowed_mods))}).",
                    })

            dispatch_plan.append({
                "stage": idx,
                "verb": verb,
                "skill_name": verb_spec.get("skill_name", ""),
                "skill_path": verb_spec.get("skill_path", ""),
                "mirror_skill_path": verb_spec.get("mirror_skill_path", ""),
                "target": node["target"],
                "modifiers": node["modifiers"],
                "returns": verb_spec.get("returns", "GoalReview"),
                "verify_gate": verb_spec.get("verify_gate", ""),
                "routes_to_functions": verb_spec.get("routes_to_functions", []),
                "pauses_for_user_pick": verb_spec.get("returns") == "OptionSet" and idx < len(raw_stages) - 1,
            })

        stages.append(node)

    # Validate pipeline compatibility across consecutive stages
    for idx in range(len(stages) - 1):
        left = stages[idx]
        right = stages[idx + 1]
        left_spec = verbs_by_id.get(left["verb"])
        right_spec = verbs_by_id.get(right["verb"])
        if not left_spec or not right_spec:
            continue
        allowed_next = {str(v).upper() for v in left_spec.get("pipes_into", [])}
        if right["verb"] not in allowed_next:
            diagnostics.append({
                "severity": "error",
                "code": "INCOMPATIBLE_PIPELINE",
                "stage": idx + 1,
                "message": (
                    f"Pipeline type mismatch: '{left['verb']}' ({left_spec.get('returns', 'GoalReview')}) "
                    f"cannot pipe into '{right['verb']}'. Compatible downstream verbs: {', '.join(sorted(allowed_next))}."
                ),
            })
        else:
            carries = set(left_spec.get("carries_types", []))
            accepts = _extract_primary_param_types(right_spec)
            if carries and accepts and not (carries & accepts):
                diagnostics.append({
                    "severity": "warning",
                    "code": "IMPLICIT_TYPE_COERCION",
                    "stage": idx + 1,
                    "message": (
                        f"Stage {idx} ({left['verb']}) carries {sorted(carries)} while stage {idx + 1} "
                        f"({right['verb']}) expects {sorted(accepts)}; ensure explicit target/context binding."
                    ),
                })

    has_errors = any(d["severity"] == "error" for d in diagnostics)
    core_skill = spec.get("core_skill", {})
    return {
        "valid": not has_errors,
        "schema_version": spec.get("version", "unknown"),
        "is_pipeline": len(stages) > 1,
        "core_runtime_skill": core_skill.get("skill_name", "hli-lang"),
        "core_runtime_skill_path": core_skill.get("skill_path", ""),
        "stages": stages,
        "dispatch_plan": dispatch_plan,
        "diagnostics": diagnostics,
    }


class TestDuckHLIParser(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = load_schema(DEFAULT_SCHEMA_PATH)

    def test_schema_v2_backwards_compatible_and_complete(self) -> None:
        self.assertEqual(self.schema["version"], "2.0.0")
        for key in ("mined_from", "grammar", "verbs", "modifiers", "types", "operators"):
            self.assertIn(key, self.schema)
        self.assertEqual(len(self.schema["verbs"]), 10)
        for v in self.schema["verbs"]:
            for req in (
                "id",
                "short",
                "tip",
                "empirical_hits",
                "routes_to_functions",
                "verify_gate",
                "skill_name",
                "skill_path",
                "signature",
                "params",
                "returns",
                "allowed_modifiers",
                "pipes_into",
            ):
                self.assertIn(req, v, f"Missing {req} on verb {v.get('id')}")

    def test_canonical_single_statement_full(self) -> None:
        expr = (
            "MODIFY_3D(workbench_console.glb) + REFS[a.png, b.png] "
            "+ SHAPES[ADD(box1), CARVE(cyl1), PROPORTION(trim)] "
            "@STRICT_REF @GROUND_Z0 | make console deeper"
        )
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        self.assertFalse(res["is_pipeline"])
        st = res["stages"][0]
        self.assertEqual(st["syntax"], "canonical")
        self.assertEqual(st["verb"], "MODIFY_3D")
        self.assertEqual(st["target"], "workbench_console.glb")
        self.assertEqual(st["refs"], ["a.png", "b.png"])
        self.assertEqual(len(st["shapes"]), 3)
        self.assertEqual(st["shapes"][1], {"kind": "CARVE", "label": "cyl1"})
        self.assertEqual(st["modifiers"], ["@STRICT_REF", "@GROUND_Z0"])
        self.assertEqual(st["note"], "make console deeper")
        self.assertEqual(res["dispatch_plan"][0]["skill_name"], "hli-modify-3d")

    def test_world_coord_at_sign_not_misparsed_as_modifier(self) -> None:
        expr = "FIX_CLIP_BUG(zone_alpha@(18.4, 0.2, -9.1)) @NO_CLIP @APPLY_ALL | clear rock archway clip"
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        st = res["stages"][0]
        self.assertEqual(st["target"], "zone_alpha@(18.4, 0.2, -9.1)")
        self.assertEqual(st["modifiers"], ["@NO_CLIP", "@APPLY_ALL"])
        self.assertEqual(res["dispatch_plan"][0]["skill_name"], "hli-fix-clip-bug")

    def test_canonical_multi_stage_pipeline(self) -> None:
        expr = (
            "CREATE_3D(cracked_stone_lantern.glb) + REFS[dial_ref.png] @STRICT_REF @GROUND_Z0 "
            "|> RETEXTURE($CARRY, assets/textures/sandstone.png) @STRICT_REF "
            "|> MOVE_PLACE($CARRY, zone_alpha@(12, 0, -4)) @NO_CLIP "
            "|> ADD_LORE($CARRY) @INSPECTABLE @CONCISE_VOICE | sun dial puzzle clue"
        )
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        self.assertTrue(res["is_pipeline"])
        self.assertEqual(len(res["stages"]), 4)
        self.assertEqual(
            [d["skill_name"] for d in res["dispatch_plan"]],
            ["hli-create-3d", "hli-retexture", "hli-move-place", "hli-add-lore"],
        )
        self.assertIn("$CARRY", res["stages"][3]["bindings"])
        self.assertEqual(res["stages"][3]["note"], "sun dial puzzle clue")

    def test_opt_variants_pipeline_pauses_for_user_pick(self) -> None:
        expr = (
            "OPT_VARIANTS(slate_ending_beat) @OPTIONS_3 @CONCISE_VOICE "
            "|> ADD_LORE($CARRY) @CONCISE_VOICE"
        )
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        self.assertEqual(res["dispatch_plan"][0]["returns"], "OptionSet")
        self.assertTrue(res["dispatch_plan"][0]["pauses_for_user_pick"])
        self.assertEqual(res["dispatch_plan"][1]["skill_name"], "hli-add-lore")

    def test_duckstudio_shorthand_syntax(self) -> None:
        expr = "HLI[MODIFY_3D] workbench_console.glb + 2 ref(s) + 2 shape(s) @STRICT_REF @GROUND_Z0"
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        st = res["stages"][0]
        self.assertEqual(st["syntax"], "shorthand")
        self.assertEqual(st["verb"], "MODIFY_3D")
        self.assertEqual(st["target"], "workbench_console.glb")
        self.assertEqual(st["ref_count"], 2)
        self.assertEqual(st["shape_count"], 2)
        self.assertEqual(st["modifiers"], ["@STRICT_REF", "@GROUND_Z0"])
        self.assertEqual(res["dispatch_plan"][0]["skill_name"], "hli-modify-3d")

    def test_duckstudio_shorthand_with_map_and_note_and_pipe(self) -> None:
        expr = (
            "HLI[MOVE_PLACE] lantern_post.glb + 1 ref(s) + map:zone_alpha @NO_CLIP @GROUND_Z0 | align to path "
            "|> LIGHT_MOOD($WORLD) @KEEP_EXPOSURE"
        )
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        self.assertEqual(res["stages"][0]["map_target"], "zone_alpha")
        self.assertEqual(res["stages"][0]["note"], "align to path")
        self.assertEqual(res["stages"][1]["skill_name"], "hli-light-mood")
        self.assertIn("$WORLD", res["stages"][1]["bindings"])

    def test_region_clause_parsing(self) -> None:
        expr = "MODIFY_3D(console.glb) + REGION((0.1, 0.8, 0.0), 0.35, deepen) @STRICT_REF"
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        self.assertEqual(len(res["stages"][0]["regions"]), 1)
        self.assertEqual(res["stages"][0]["regions"][0]["action"], "deepen")

    def test_invalid_verb_diagnostic(self) -> None:
        res = parse_hli("MODFY_3D(workbench_console.glb)", schema=self.schema)
        self.assertFalse(res["valid"])
        codes = [d["code"] for d in res["diagnostics"]]
        self.assertIn("UNKNOWN_VERB", codes)
        self.assertIn("MODIFY_3D", res["diagnostics"][0]["message"])

    def test_unknown_modifier_diagnostic(self) -> None:
        res = parse_hli("ADD_LORE(slate_intro) @concise_VOIC", schema=self.schema)
        self.assertFalse(res["valid"])
        codes = [d["code"] for d in res["diagnostics"]]
        self.assertIn("UNKNOWN_MODIFIER", codes)
        self.assertIn("@CONCISE_VOICE", res["diagnostics"][0]["message"])

    def test_disallowed_modifier_for_verb_diagnostic(self) -> None:
        res = parse_hli("AUDIO_TUNE(bgm_belt.wav) @GROUND_Z0", schema=self.schema)
        self.assertFalse(res["valid"])
        codes = [d["code"] for d in res["diagnostics"]]
        self.assertIn("MODIFIER_NOT_ALLOWED", codes)

    def test_incompatible_pipeline_diagnostic(self) -> None:
        res = parse_hli("LIGHT_MOOD(cozy_bone) |> CREATE_3D($CARRY)", schema=self.schema)
        self.assertFalse(res["valid"])
        codes = [d["code"] for d in res["diagnostics"]]
        self.assertIn("INCOMPATIBLE_PIPELINE", codes)

    def test_multiline_spec_pipeline_example(self) -> None:
        expr = (
            "CREATE_3D(crystal_lantern.glb) + REFS[$REFS] + SHAPES[PROPORTION(lantern_env)] @STRICT_REF @GROUND_Z0\n"
            "  |> RETEXTURE($TARGET, assets/foss/polyhaven_pbr/dark_stone, REGION((0, 0.25, 0), 0.30, base_stone))\n"
            "  |> MOVE_PLACE($TARGET, (0.312, 0.845, -0.434), zone_alpha) @NO_CLIP @INSPECTABLE\n"
            "  |> ADD_LORE($TARGET) @CONCISE_VOICE\n"
            "  | \"Craft stone lantern near Courtyard steps with short Guide quip\""
        )
        res = parse_hli(expr, schema=self.schema)
        self.assertTrue(res["valid"], res["diagnostics"])
        self.assertEqual(len(res["stages"]), 4)
        self.assertEqual(res["stages"][0]["bindings"], ["$REFS"])
        self.assertEqual(res["stages"][3]["note"], "Craft stone lantern near Courtyard steps with short Guide quip")

    def test_unknown_shape_kind_diagnostic(self) -> None:
        res = parse_hli("MODIFY_3D(rock.glb) + SHAPES[EXTRUDE(top)]", schema=self.schema)
        self.assertFalse(res["valid"])
        codes = [d["code"] for d in res["diagnostics"]]
        self.assertIn("UNKNOWN_SHAPE_KIND", codes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DuckHLI v2.0 parser, validator, and skill dispatch planner.")
    parser.add_argument("expression", nargs="?", help="DuckHLI statement or '|>' pipeline expression to parse.")
    parser.add_argument("--schema", default=str(DEFAULT_SCHEMA_PATH), help="Path to hli_language.json schema.")
    parser.add_argument("--test", action="store_true", help="Run built-in unit test suite.")
    args = parser.parse_args(argv)

    if args.test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestDuckHLIParser)
        runner = unittest.TextTestRunner(verbosity=2)
        result = runner.run(suite)
        return 0 if result.wasSuccessful() else 1

    if not args.expression:
        parser.print_help()
        return 2

    output = parse_hli(args.expression, schema_path=args.schema)
    print(json.dumps(output, indent=2))
    return 0 if output["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
