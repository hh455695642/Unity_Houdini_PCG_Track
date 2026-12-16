"""Capture and compare the current Houdini Live Scene for PCG change gates.

This script is invoked by ``.agents/scripts/Invoke-PcgRegression.ps1``.
It connects to the already-running Houdini GUI through hrpyc and performs
read-only inspection.  Capture also creates byte-for-byte backups of the
scoped HDA/HIP in ``.codex_tmp``; it never updates an HDA definition or HIP.

The comparison code deliberately has no dependency on ``hou`` so it can be
covered by ordinary Python unit tests.
"""

from __future__ import annotations

import argparse
import copy
import datetime as _datetime
import fnmatch
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import traceback
from typing import Any, Iterable


SCHEMA_VERSION = 1

MODULES: dict[str, dict[str, Any]] = {
    "CityRoad": {
        "asset_path": "/obj/CityRoad_DEV",
        "asset_type": "pcgbike::CityRoad::1.0",
        "definition": "Assets/PCG/HDA/City/CityRoad.hda",
        "hip": "HoudiniProject/PCG_Track_21.0.440/PCG_Bike_CityRoad.hip",
        "network_roots": ["CityRoadCore"],
        "outputs": [
            "CityRoadCore/OUT_ROAD_SURFACE",
            "CityRoadCore/OUT_SIDEWALK_CURB",
            "CityRoadCore/OUT_ROAD_COLLISION",
            "CityRoadCore/OUT_ROAD_MARKINGS",
        ],
    },
    "Track": {
        "asset_path": "/obj/Track1",
        "asset_type": "pcgbike::Track::1.0",
        "definition": "Assets/PCG/HDA/Track.hda",
        "hip": "HoudiniProject/PCG_Track_21.0.440/PCG_Bike_Track.hip",
        "network_roots": ["Road"],
        "outputs": ["Road/OUT_ROAD_MESH", "Road/OUT_ROAD_COLLISION"],
    },
    "Terrain": {
        "asset_path": "/obj/Terrain1",
        "asset_type": "pcgbike::Terrain::1.0",
        "definition": "Assets/PCG/HDA/Terrain.hda",
        "hip": "HoudiniProject/PCG_Track_21.0.440/PCG_Bike_Terrain.hip",
        "network_roots": ["TerrainCore", "TerrainCore/10_TERRAIN_SOURCE"],
        "outputs": ["TerrainCore/10_TERRAIN_SOURCE/OUT_BASE_HEIGHTFIELD"],
    },
    "StreetBuilding": {
        # Current StreetBuilding Live Scene is authoritative. Never replay an
        # historical builder when persisting an incremental task.
        "isolated": False,
        "asset_path": "/obj/StreetBuilding_DEV",
        "asset_type": "pcgbike::StreetBuilding::1.0",
        "definition": "Assets/PCG/HDA/City/StreetBuilding.hda",
        "hip": "HoudiniProject/PCG_Track_21.0.440/PCG_Bike_StreetBuilding.hip",
        "restore_files": ["Assets/PCG/HDA/City/StreetBuilding.hda.meta"],
        "network_roots": ["StreetBuildingCore"],
        "outputs": [
            "StreetBuildingCore/OUT_BUILDING_LOD0",
            "StreetBuildingCore/OUT_BUILDING_LOD1",
            "StreetBuildingCore/OUT_BUILDING_LOD2",
            "StreetBuildingCore/OUT_DETAIL_INSTANCES",
            "StreetBuildingCore/OUT_BUILDING_COLLISION",
            "StreetBuildingCore/OUT_BUILDING_METADATA",
        ],
    },
}


class GateFailure(RuntimeError):
    """Raised when a regression gate invariant is violated."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_path(path: str | Path) -> str:
    return str(path).replace("\\", "/")


def captured_manifest_hash(manifest: dict[str, Any]) -> str:
    """An explicit additive scope amendment retains the original Capture hash.

    Only exact existing-node names and additional contracts can be appended;
    original file/interface/diagnostic restrictions cannot be changed here.
    The manifest records the reason and original hash for review.
    """
    original = json.loads(json.dumps(manifest))
    amendment = original.pop("scope_amendment", None)
    if amendment:
        if not amendment.get("reason") or not amendment.get("capture_manifest_sha256"):
            raise GateFailure("Scope amendment requires an auditable reason and Capture hash")
        for field in ("allowed_nodes", "required_contracts", "allowed_files", "allowed_public_parameters", "allowed_parameters"):
            for value in amendment.get("added_" + field, []):
                if any(char in value for char in "*?[]") or original[field].count(value) != 1:
                    raise GateFailure("Scope amendments must append unique exact names")
                original[field].remove(value)
                if field == "allowed_files" and not amendment.get("added_file_backups", {}).get(value):
                    raise GateFailure("File scope amendment requires a pre-edit backup: " + value)
        digest = sha256_bytes(canonical_json(original).encode("utf-8"))
        if digest != amendment["capture_manifest_sha256"]:
            raise GateFailure("Scope amendment changed original Capture restrictions")
        return digest
    return sha256_bytes(canonical_json(original).encode("utf-8"))


def resolve_scoped_path(project_root: Path, relative_path: str) -> Path:
    candidate = (project_root / relative_path).resolve()
    try:
        candidate.relative_to(project_root.resolve())
    except ValueError as exc:
        raise GateFailure(f"Path escapes project root: {relative_path}") from exc
    return candidate


def load_manifest(path: Path, module: str) -> dict[str, Any]:
    if not path.is_file():
        raise GateFailure(f"Change manifest not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_VERSION:
        raise GateFailure(f"Unsupported manifest schema_version: {data.get('schema_version')}")
    if data.get("module") != module:
        raise GateFailure(
            f"Manifest module {data.get('module')!r} does not match requested {module!r}")
    required = (
        "task",
        "allowed_files",
        "allowed_nodes",
        "allowed_added_nodes",
        "allowed_removed_nodes",
        "allowed_connections",
        "allowed_parameters",
        "allowed_public_parameters",
        "allow_output_changes",
        "required_contracts",
    )
    missing = [name for name in required if name not in data]
    if missing:
        raise GateFailure("Manifest missing required fields: " + ", ".join(missing))
    if not str(data["task"]).strip():
        raise GateFailure("Manifest task must be non-empty")
    if not data["required_contracts"]:
        raise GateFailure("Manifest required_contracts must be non-empty")
    for field in required[1:-2]:
        if not isinstance(data[field], list):
            raise GateFailure(f"Manifest field {field} must be an array")
    if not isinstance(data["allow_output_changes"], bool):
        raise GateFailure("Manifest allow_output_changes must be boolean")
    if not isinstance(data.get("allowed_warning_signatures", []), list):
        raise GateFailure("Manifest allowed_warning_signatures must be an array")
    if not isinstance(data.get("authoritative_live_scene", False), bool):
        raise GateFailure("Manifest authoritative_live_scene must be boolean")
    if not isinstance(data.get("path_rewrites", []), list):
        raise GateFailure("Manifest path_rewrites must be an array")
    for rewrite in data.get("path_rewrites", []):
        if (not isinstance(rewrite, dict) or
                not isinstance(rewrite.get("from"), str) or
                not isinstance(rewrite.get("to"), str)):
            raise GateFailure("Each path_rewrites entry needs string from/to fields")
    if not isinstance(data.get("moved_parameter_exceptions", []), list):
        raise GateFailure("Manifest moved_parameter_exceptions must be an array")
    return data


def matches(value: str, patterns: Iterable[str]) -> bool:
    normalized = normalize_path(value)
    return any(fnmatch.fnmatchcase(normalized, normalize_path(pattern)) for pattern in patterns)


def _changed_keys(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    return {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}


def _rewrite_path(value: str, rewrites: list[dict[str, str]], reverse: bool = False) -> str:
    """Rewrite an exact authored node root and all descendants."""
    normalized = normalize_path(value)
    ordered = sorted(rewrites, key=lambda item: len(item["from"]), reverse=True)
    for item in ordered:
        source = normalize_path(item["to"] if reverse else item["from"])
        target = normalize_path(item["from"] if reverse else item["to"])
        if normalized == source:
            return target
        if normalized.startswith(source.rstrip("/") + "/"):
            return target.rstrip("/") + normalized[len(source):]
    return normalized


def _normalize_moved_state(
    state: dict[str, Any], rewrites: list[dict[str, str]]
) -> dict[str, Any]:
    result = copy.deepcopy(state)
    for connection in result.get("inputs", []):
        source = connection.get("source")
        if isinstance(source, str):
            connection["source"] = _rewrite_path(source, rewrites, reverse=True)
    return result


def _is_one_level_relative_rewrite(before: Any, after: Any) -> bool:
    """Accept Houdini's deterministic path-depth update after subnet collapse."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    if set(before) != set(after):
        return False
    def deepen(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        return re.sub(r"([\"'])(?=(?:\.\./)+)", r"\1../", value)
    expected = {key: deepen(value) for key, value in before.items()}
    return expected == after


def compare_snapshots(
    baseline: dict[str, Any], current: dict[str, Any], manifest: dict[str, Any]
) -> list[str]:
    """Return human-readable violations; an empty list means the fast gate passed."""

    violations: list[str] = []
    if baseline.get("schema_version") != current.get("schema_version"):
        violations.append("Snapshot schema changed")
    for field in ("module", "asset_path", "asset_type", "definition", "hip"):
        if baseline.get("houdini", {}).get(field) != current.get("houdini", {}).get(field):
            violations.append(f"Houdini identity changed: {field}")

    allowed_files = manifest["allowed_files"]
    for path in _changed_keys(baseline.get("files", {}), current.get("files", {})):
        if not matches(path, allowed_files):
            violations.append(f"File changed outside allowlist: {path}")

    before_interface = baseline.get("public_interface", {})
    after_interface = current.get("public_interface", {})
    for key in sorted(_changed_keys(before_interface, after_interface)):
        if not matches(key, manifest["allowed_public_parameters"]):
            violations.append(f"Public interface changed outside allowlist: {key}")

    before_nodes = baseline.get("nodes", {})
    after_nodes = current.get("nodes", {})
    before_names = set(before_nodes)
    after_names = set(after_nodes)
    rewrites = manifest.get("path_rewrites", [])
    moved_pairs = {
        before_name: _rewrite_path(before_name, rewrites)
        for before_name in before_names
        if _rewrite_path(before_name, rewrites) != before_name and
        _rewrite_path(before_name, rewrites) in after_nodes
    }
    moved_before = set(moved_pairs)
    moved_after = set(moved_pairs.values())
    for before_name, after_name in sorted(moved_pairs.items()):
        before = before_nodes[before_name]
        after = _normalize_moved_state(after_nodes[after_name], rewrites)
        if before.get("type") != after.get("type"):
            violations.append(f"Moved node type changed: {before_name} -> {after_name}")
        if before.get("inputs") != after.get("inputs"):
            violations.append(f"Moved node inputs changed: {before_name} -> {after_name}")
        if before.get("flags") != after.get("flags"):
            violations.append(f"Moved node flags changed: {before_name} -> {after_name}")
        # Comments are an intentional readability surface.  Parameters are
        # behavior and remain byte-for-byte stable except for named interface
        # labels and the three TutorialLab bridge paths declared by manifest.
        before_parms = before.get("parameters", {})
        after_parms = after.get("parameters", {})
        for parm in sorted(_changed_keys(before_parms, after_parms)):
            scoped_name = f"{after_name}:{parm}"
            if (not _is_one_level_relative_rewrite(
                    before_parms.get(parm), after_parms.get(parm)) and
                    not matches(scoped_name,
                                manifest.get("moved_parameter_exceptions", []))):
                violations.append(
                    f"Moved node parameter changed: {before_name}:{parm} -> {after_name}")
    before_names -= moved_before
    after_names -= moved_after
    for node in sorted(after_names - before_names):
        if not (
            matches(node, manifest["allowed_added_nodes"])
            or matches(node, manifest["allowed_nodes"])
        ):
            violations.append(f"Node added outside allowlist: {node}")
    for node in sorted(before_names - after_names):
        if not (
            matches(node, manifest["allowed_removed_nodes"])
            or matches(node, manifest["allowed_nodes"])
        ):
            violations.append(f"Node removed outside allowlist: {node}")

    for node in sorted(before_names & after_names):
        before = before_nodes[node]
        after = after_nodes[node]
        node_allowed = matches(node, manifest["allowed_nodes"])
        if before.get("type") != after.get("type") and not node_allowed:
            violations.append(f"Node type changed outside allowlist: {node}")
        if before.get("inputs") != after.get("inputs") and not (
            node_allowed or matches(node, manifest["allowed_connections"])
        ):
            violations.append(f"Node inputs changed outside allowlist: {node}")
        if before.get("flags") != after.get("flags") and not node_allowed:
            violations.append(f"Node flags changed outside allowlist: {node}")
        if before.get("comment") != after.get("comment") and not node_allowed:
            violations.append(f"Node comment changed outside allowlist: {node}")
        before_parms = before.get("parameters", {})
        after_parms = after.get("parameters", {})
        for parm in sorted(_changed_keys(before_parms, after_parms)):
            scoped_name = f"{node}:{parm}"
            if not (node_allowed or matches(scoped_name, manifest["allowed_parameters"])):
                violations.append(f"Node parameter changed outside allowlist: {scoped_name}")

    if not manifest["allow_output_changes"]:
        # needs_cook is transient cache state, not output semantics. A validator
        # or benchmark may cook one formal output without changing its graph,
        # geometry, attributes, or diagnostics.
        baseline_outputs = {
            path: {key: value for key, value in state.items()
                   if key != "needs_cook"}
            for path, state in baseline.get("outputs", {}).items()
        }
        current_outputs = {
            path: {key: value for key, value in state.items()
                   if key != "needs_cook"}
            for path, state in current.get("outputs", {}).items()
        }
        changed_outputs = _changed_keys(
            baseline_outputs, current_outputs)
        for output in sorted(changed_outputs):
            violations.append(f"Output changed without allow_output_changes: {output}")

    baseline_warnings = set(baseline.get("diagnostics", {}).get("warnings", []))
    current_warnings = set(current.get("diagnostics", {}).get("warnings", []))
    allowed_warning_patterns = manifest.get("allowed_warning_signatures", [])
    for warning in sorted(current_warnings - baseline_warnings):
        if not matches(warning, allowed_warning_patterns):
            violations.append(f"New Houdini warning: {warning}")
    for error in current.get("diagnostics", {}).get("errors", []):
        violations.append(f"Houdini error: {error}")
    return violations


REMOTE_CAPTURE_CODE = r'''
import hashlib
import json
import hou

def _pcg_safe(callable_value, default=None):
    try:
        return callable_value()
    except Exception:
        return default

def _pcg_json_value(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (tuple, list)):
        return [_pcg_json_value(item) for item in value]
    return str(value)

def _pcg_template_type(template):
    value = _pcg_safe(lambda: template.type(), None)
    return _pcg_safe(lambda: value.name(), str(value)) if value is not None else "unknown"

def _pcg_public_interface(asset):
    result = {}
    templates = asset.parmTemplateGroup()
    if asset.type().name() == 'pcgbike::StreetBuilding::1.0' and asset.parm('roof_props_layout_mode') is not None:
        # Only the new, definition-backed internal switcher identity is
        # projected. Existing parent folders and all controls stay exact.
        import importlib, sys
        from pathlib import Path
        tools = str(Path(hou.hipFile.path()).parent / 'scripts' / 'tools')
        if tools not in sys.path: sys.path.insert(0, tools)
        import streetbuilding_attachment_interface
        interface = importlib.reload(streetbuilding_attachment_interface)
        templates = interface.canonical_live_templates(asset)
    def visit(templates, folder):
        for template in templates:
            name = _pcg_safe(lambda: template.name(), "")
            label = _pcg_safe(lambda: template.label(), "")
            if asset.type().name() == 'pcgbike::CityRoad::1.0':
                # Houdini increments synthetic folder IDs on every spare-group edit.
                # Canonicalize only these identities; compare every child field as before.
                folders = {'Transform':'stdswitcher9','Subnet':'stdswitcher9_1',
                    'City Road / 城市道路':'stdswitcher9_2','Unity Inputs / Unity 输入':'stdswitcher9_3',
                    'Street Furniture / 街道设施':'street_furniture_folder5',
                    'Street Buildings / 沿街建筑':'street_buildings_folder'}
                folders.update({'Debug / 调试':'debug_folder6','Graph / 道路图':'graph_folder6',
                    'Intersection / 路口':'intersection_folder6','Road Marking / 道路标线':'marking_folder6',
                    'Material / 材质':'material_folder6','Road / 道路':'road_folder6','Sidewalk / 人行道':'sidewalk_folder6'})
                if _pcg_template_type(template) == 'Folder':
                    name = folders.get(label,name)
            kind = _pcg_template_type(template)
            key = ("/".join(folder + [name])) if name else ("/".join(folder + ["@" + label]))
            entry = {
                "name": name,
                "label": label,
                "type": kind,
                "folder": folder,
                "components": _pcg_safe(lambda: template.numComponents(), None),
                "default": _pcg_json_value(_pcg_safe(lambda: template.defaultValue(), None)),
                "min": _pcg_safe(lambda: template.minValue(), None),
                "max": _pcg_safe(lambda: template.maxValue(), None),
                "min_strict": _pcg_safe(lambda: template.minIsStrict(), None),
                "max_strict": _pcg_safe(lambda: template.maxIsStrict(), None),
                "menu_items": _pcg_json_value(_pcg_safe(lambda: template.menuItems(), None)),
                "menu_labels": _pcg_json_value(_pcg_safe(lambda: template.menuLabels(), None)),
                "hidden": _pcg_safe(lambda: template.isHidden(), None),
                "conditionals": str(_pcg_safe(lambda: template.conditionals(), {})),
            }
            result[key] = entry
            children = _pcg_safe(lambda: template.parmTemplates(), None)
            if children:
                visit(children, folder + [name or ("@" + label)])
    visit(templates.parmTemplates(), [])
    return result

def _pcg_parameter_state(node):
    always = {
        "snippet", "group", "class", "entity", "negate", "grouptype",
        "switcher", "input", "output", "method", "operation", "path"
    }
    result = {}
    for parm in node.parms():
        name = parm.name()
        include = name in always or not _pcg_safe(lambda: parm.isAtDefault(), True)
        expression = _pcg_safe(lambda: parm.expression(), None)
        if expression:
            include = True
        if not include:
            continue
        # rawValue/unexpandedString are structural reads.  eval() can trigger
        # dependency cooks and must not be used during Capture.
        raw = _pcg_safe(lambda: parm.rawValue(), None)
        if raw is None:
            raw = _pcg_safe(lambda: parm.unexpandedString(), None)
        result[name] = {
            "raw": raw,
            "expression": expression,
        }
    return result

def _pcg_relative(asset_path, path):
    if path == asset_path:
        return "."
    prefix = asset_path.rstrip("/") + "/"
    return path[len(prefix):] if path.startswith(prefix) else path

def _pcg_node_state(asset, node):
    asset_path = asset.path()
    inputs = []
    for connection in node.inputConnections():
        source_node = connection.inputNode()
        source_path = source_node.path() if source_node is not None else "<indirect>"
        inputs.append({
            "input": connection.inputIndex(),
            "source": _pcg_relative(asset_path, source_path),
            "output": connection.outputIndex(),
        })
    inputs.sort(key=lambda item: (item["input"], item["source"], item["output"]))
    node_type = node.type()
    return {
        "type": node_type.name(),
        "category": node_type.category().name(),
        "inputs": inputs,
        "parameters": _pcg_parameter_state(node),
        "flags": {
            "bypass": _pcg_safe(lambda: node.isBypassed(), None),
            "display": _pcg_safe(lambda: node.isDisplayFlagSet(), None),
            "render": _pcg_safe(lambda: node.isRenderFlagSet(), None),
        },
        "comment": _pcg_safe(lambda: node.comment(), ""),
    }

def _pcg_detail_values(geometry):
    result = {}
    for attrib in geometry.globalAttribs():
        name = attrib.name()
        value = _pcg_safe(lambda: geometry.attribValue(attrib), None)
        converted = _pcg_json_value(value)
        if isinstance(converted, (bool, int, float, str)) or (
                isinstance(converted, list) and len(converted) <= 16):
            result[name] = converted
    return result

def _pcg_output_state(asset, relative_path):
    node = asset.node(relative_path)
    if node is None:
        return {"missing": True, "errors": [], "warnings": []}
    needs_cook = _pcg_safe(lambda: node.needsToCook(), True)
    state = {
        "missing": False,
        "needs_cook": needs_cook,
        "type": node.type().name(),
        "errors": [],
        "warnings": [],
    }
    # Full validators own geometry and diagnostic checks.  Accessing geometry
    # or errors here may cook and dirty an editable production HDA.
    return state

def _pcg_find_asset(expected_path, expected_type):
    candidate = hou.node(expected_path)
    if candidate is not None and candidate.type().name() == expected_type:
        return candidate
    matches = [
        node for node in hou.node("/obj").children()
        if node.type().name() == expected_type
    ]
    if len(matches) != 1:
        raise RuntimeError(
            "Expected one {} instance, found {}: {}".format(
                expected_type, len(matches), [node.path() for node in matches]))
    return matches[0]

def _pcg_capture_live(module, config_json):
    config = json.loads(config_json)
    asset = _pcg_find_asset(config["asset_path"], config["asset_type"])
    initial_unsaved_changes = hou.hipFile.hasUnsavedChanges()
    definition = asset.type().definition()
    if definition is None:
        raise RuntimeError("Target asset has no HDA definition: " + asset.path())
    nodes = {".": _pcg_node_state(asset, asset)}
    # Capture authored CR_* navigation/function subnets recursively, but never
    # walk Wrangle/VOP internals.  V46 adds CR_MAIN_PIPELINE above the existing
    # function subnets; recursion keeps their leaf parameters/VEX protected.
    for network_path in config["network_roots"]:
        network = asset.node(network_path)
        if network is None:
            raise RuntimeError("Configured network root is missing: " + network_path)
        nodes[_pcg_relative(asset.path(), network.path())] = _pcg_node_state(asset, network)
        queue = [network]
        while queue:
            authored_network = queue.pop(0)
            for node in authored_network.children():
                nodes[_pcg_relative(asset.path(), node.path())] = _pcg_node_state(asset, node)
                if node.name().startswith("CR_") and node.type().name() == "subnet":
                    queue.append(node)
    outputs = {
        path: _pcg_output_state(asset, path) for path in config["outputs"]
    }
    diagnostics = {"errors": [], "warnings": []}
    for path, state in outputs.items():
        diagnostics["errors"].extend(path + ": " + value for value in state.get("errors", []))
        diagnostics["warnings"].extend(path + ": " + value for value in state.get("warnings", []))
    payload = {
        "schema_version": 1,
        "module": module,
        "houdini": {
            "module": module,
            "hip": hou.hipFile.path().replace("\\", "/"),
            "hip_unsaved_changes": initial_unsaved_changes,
            "hip_unsaved_changes_after_capture": hou.hipFile.hasUnsavedChanges(),
            "asset_path": asset.path(),
            "asset_type": asset.type().name(),
            "definition": definition.libraryFilePath().replace("\\", "/"),
            "editable": asset.isEditable(),
            "locked": asset.isLockedHDA(),
        },
        "public_interface": _pcg_public_interface(asset),
        "nodes": nodes,
        "outputs": outputs,
        "diagnostics": diagnostics,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)

def _pcg_reload_current_clean():
    path = hou.hipFile.path()
    hou.hipFile.load(path, suppress_save_prompt=True, ignore_load_warnings=False)
    return {
        "hip": hou.hipFile.path().replace("\\", "/"),
        "unsaved": hou.hipFile.hasUnsavedChanges(),
    }
'''


def connect_live(host: str, port: int):
    try:
        import hrpyc
    except ImportError as exc:
        raise GateFailure("hrpyc is unavailable; run this script with Houdini hython") from exc
    connection, _remote_hou = hrpyc.import_remote_module(host, port, "hou")
    return connection


def eval_live(connection, expression):
    """HOM scene work on RPC worker threads can crash Houdini's parameter UI."""
    connection.execute("import hdefereval")
    return connection.eval(
        "hdefereval.executeInMainThreadWithResult(lambda: " + expression + ")")


def capture_live(module: str, config: dict[str, Any], host: str, port: int) -> dict[str, Any]:
    connection = connect_live(host, port)
    try:
        connection.execute(REMOTE_CAPTURE_CODE)
        payload = eval_live(connection,
            "_pcg_capture_live({!r}, {!r})".format(module, canonical_json(config)))
        result = json.loads(str(payload))
        houdini_state = result.get("houdini", {})
        if (not houdini_state.get("hip_unsaved_changes")
                and houdini_state.get("hip_unsaved_changes_after_capture")):
            reload_result = dict(eval_live(connection, "_pcg_reload_current_clean()"))
            if reload_result.get("unsaved"):
                raise GateFailure("Capture dirtied the Live Scene and automatic reload stayed dirty")
            houdini_state["capture_reloaded_clean"] = True
        return result
    finally:
        connection.close()


def capture_disk(module: str, config: dict[str, Any], project_root: Path) -> dict[str, Any]:
    """Capture the saved HIP in this disposable hython process, never the GUI."""

    try:
        import hou
    except ImportError as exc:
        raise GateFailure("Disk comparison requires Houdini hython") from exc
    hip_path = resolve_scoped_path(project_root, config["hip"])
    hou.hipFile.load(str(hip_path), suppress_save_prompt=True, ignore_load_warnings=False)
    namespace: dict[str, Any] = {}
    exec(REMOTE_CAPTURE_CODE, namespace)
    return json.loads(namespace["_pcg_capture_live"](module, canonical_json(config)))


def serialize_live_scene_backup(
    config: dict[str, Any], backup_root: Path, host: str, port: int
) -> Path:
    """Serialize a dirty GUI scene without changing its current HIP path.

    This is only used when a change manifest explicitly declares the Live
    Scene authoritative.  ``saveAsBackup`` preserves the current scene name,
    allowing Capture to protect approved unsaved work before any mutation.
    """

    backup_root.mkdir(parents=True, exist_ok=True)
    connection = connect_live(host, port)
    try:
        connection.execute(
            """
import hou
def _pcg_serialize_live_backup(backup_dir):
    original_hip = hou.hipFile.path().replace('\\\\', '/')
    old_backup_dir = hou.getenv('HOUDINI_BACKUP_DIR')
    try:
        hou.putenv('HOUDINI_BACKUP_DIR', backup_dir)
        backup_path = hou.hipFile.saveAsBackup()
    finally:
        if old_backup_dir is None:
            hou.unsetenv('HOUDINI_BACKUP_DIR')
        else:
            hou.putenv('HOUDINI_BACKUP_DIR', old_backup_dir)
    current_hip = hou.hipFile.path().replace('\\\\', '/')
    if current_hip.lower() != original_hip.lower():
        raise RuntimeError('saveAsBackup changed current HIP path: {} -> {}'.format(
            original_hip, current_hip))
    return backup_path
"""
        )
        backup_path = Path(str(eval_live(connection,
            "_pcg_serialize_live_backup({!r})".format(normalize_path(backup_root)))))
    finally:
        connection.close()
    if not backup_path.is_file():
        raise GateFailure(f"Live Scene backup was not created: {backup_path}")
    return backup_path.resolve()


def assert_live_matches_disk(live: dict[str, Any], disk: dict[str, Any]) -> None:
    """Fail closed when a dirty Live Scene contains any structural edit."""

    differences = []
    for field in ("asset_type", "definition"):
        if os.path.normcase(live["houdini"].get(field, "")) != os.path.normcase(
                disk["houdini"].get(field, "")):
            differences.append(f"identity:{field}")
    if live.get("public_interface") != disk.get("public_interface"):
        differences.append("public_interface")
    live_nodes = live.get("nodes", {})
    disk_nodes = disk.get("nodes", {})
    for node in sorted(set(live_nodes) | set(disk_nodes)):
        if live_nodes.get(node) != disk_nodes.get(node):
            differences.append("node:" + node)
            if len(differences) >= 21:
                break
    if differences:
        raise GateFailure(
            "Dirty Live Scene differs from the saved HIP; reconcile before Capture:\n- "
            + "\n- ".join(differences))


def git_status(project_root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "status", "--short"],
        cwd=project_root,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise GateFailure("git status failed: " + result.stderr.strip())
    return [line for line in result.stdout.splitlines() if line]


def file_state(project_root: Path, relative_paths: Iterable[str]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for relative in relative_paths:
        path = resolve_scoped_path(project_root, relative)
        result[normalize_path(relative)] = {
            "exists": path.is_file(),
            "size": path.stat().st_size if path.is_file() else None,
            "sha256": sha256_file(path) if path.is_file() else None,
        }
    return result


def assert_identity(snapshot: dict[str, Any], project_root: Path, config: dict[str, Any]) -> None:
    houdini = snapshot["houdini"]
    expected_hip = normalize_path(resolve_scoped_path(project_root, config["hip"]))
    expected_definition = normalize_path(resolve_scoped_path(project_root, config["definition"]))
    if os.path.normcase(houdini["hip"]) != os.path.normcase(expected_hip):
        raise GateFailure(
            f"Live HIP mismatch: expected {expected_hip}, got {houdini['hip']}")
    if os.path.normcase(houdini["definition"]) != os.path.normcase(expected_definition):
        raise GateFailure(
            "Live HDA definition mismatch: "
            f"expected {expected_definition}, got {houdini['definition']}")
    if houdini["asset_type"] != config["asset_type"]:
        raise GateFailure(
            f"Live asset type mismatch: expected {config['asset_type']}, got {houdini['asset_type']}")


def default_snapshot_path(project_root: Path, module: str, task: str) -> Path:
    safe_task = "".join(character if character.isalnum() or character in "-_" else "-" for character in task)
    safe_task = safe_task.strip("-") or "task"
    stamp = _datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return project_root / ".codex_tmp" / "regression" / f"{stamp}-{module}-{safe_task}" / "baseline.json"


def isolated_snapshot(
    project_root: Path, module: str, config: dict[str, Any]
) -> dict[str, Any]:
    """Describe an isolated module without reading or mutating the live GUI."""

    return {
        "schema_version": SCHEMA_VERSION,
        "module": module,
        "houdini": {
            "module": module,
            "hip": normalize_path(resolve_scoped_path(project_root, config["hip"])),
            "hip_unsaved_changes": False,
            "asset_path": config["asset_path"],
            "asset_type": config["asset_type"],
            "definition": normalize_path(
                resolve_scoped_path(project_root, config["definition"])),
            "editable": False,
            "locked": True,
            "isolated_process": True,
        },
        "public_interface": {},
        "nodes": {},
        "outputs": {},
        "diagnostics": {"errors": [], "warnings": []},
    }


def write_capture(
    project_root: Path,
    module: str,
    config: dict[str, Any],
    manifest: dict[str, Any],
    snapshot_path: Path,
    host: str,
    port: int,
) -> dict[str, Any]:
    backup_root = snapshot_path.parent / "backup"
    backup_root.mkdir(parents=True, exist_ok=True)
    authoritative_live_backup: Path | None = None
    if config.get("isolated"):
        snapshot = isolated_snapshot(project_root, module, config)
        assert_identity(snapshot, project_root, config)
    else:
        snapshot = capture_live(module, config, host, port)
        assert_identity(snapshot, project_root, config)
        if snapshot["houdini"].get("hip_unsaved_changes"):
            disk_snapshot = capture_disk(module, config, project_root)
            if manifest.get("authoritative_live_scene", False):
                authoritative_live_backup = serialize_live_scene_backup(
                    config, backup_root, host, port)
                snapshot["houdini"]["authoritative_live_scene"] = True
                snapshot["houdini"]["live_backup"] = normalize_path(
                    authoritative_live_backup.relative_to(project_root))
            else:
                assert_live_matches_disk(snapshot, disk_snapshot)
                snapshot["houdini"]["unsaved_changes_verified_against_disk"] = True
        if (snapshot["houdini"].get("hip_unsaved_changes_after_capture")
                and not snapshot["houdini"].get("capture_reloaded_clean")
                and not snapshot["houdini"].get("unsaved_changes_verified_against_disk")
                and not snapshot["houdini"].get("authoritative_live_scene")):
            raise GateFailure(
                "Capture left an unverified dirty Live Scene; no baseline was written. "
                "Reload the HIP and inspect the capture path.")

    scoped_files = sorted(set([config["definition"], config["hip"], *manifest["allowed_files"]]))
    snapshot["captured_at"] = _datetime.datetime.now(_datetime.timezone.utc).isoformat()
    snapshot["git_status"] = git_status(project_root)
    snapshot["files"] = file_state(project_root, scoped_files)
    snapshot["manifest_sha256"] = sha256_bytes(canonical_json(manifest).encode("utf-8"))

    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    backups: dict[str, str] = {}
    backup_sha256: dict[str, str] = {}
    for relative in (config["definition"], config["hip"], *config.get("restore_files", [])):
        source = resolve_scoped_path(project_root, relative)
        if relative == config["hip"] and authoritative_live_backup is not None:
            source = authoritative_live_backup
        if not source.is_file() and config.get("isolated"):
            # A missing HDA/HIP pair is the valid baseline for a new isolated
            # asset. Restore will remove only these exact files if needed.
            continue
        if not source.is_file():
            raise GateFailure(f"Required baseline file not found: {source}")
        destination = backup_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        backups[relative] = normalize_path(destination.relative_to(project_root))
        backup_sha256[relative] = sha256_file(destination)
    snapshot["backups"] = backups
    snapshot["backup_sha256"] = backup_sha256
    snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


def load_baseline(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise GateFailure(f"Baseline snapshot not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def verify_fast(
    project_root: Path,
    module: str,
    config: dict[str, Any],
    manifest: dict[str, Any],
    snapshot_path: Path,
    host: str,
    port: int,
) -> dict[str, Any]:
    baseline = load_baseline(snapshot_path)
    expected_manifest_hash = captured_manifest_hash(manifest)
    if baseline.get("manifest_sha256") != expected_manifest_hash:
        raise GateFailure("Change manifest differs from the one used by Capture")
    current = (
        isolated_snapshot(project_root, module, config)
        if config.get("isolated")
        else capture_live(module, config, host, port)
    )
    assert_identity(current, project_root, config)
    scoped_files = baseline.get("files", {}).keys()
    current["files"] = file_state(project_root, scoped_files)
    # Additive file scopes never rewrite Capture. Compare against the preserved
    # pre-edit copies and keep the original manifest hash verifiable.
    amendment = manifest.get("scope_amendment", {})
    for relative in amendment.get("added_allowed_files", []):
        backup = resolve_scoped_path(project_root, amendment["added_file_backups"][relative])
        if not backup.is_file():
            raise GateFailure("Missing file scope backup: " + relative)
        if relative not in baseline["files"]:
            baseline["files"][relative] = {"exists": True, "sha256": sha256_file(backup)}
        current["files"].update(file_state(project_root, [relative]))
    violations = compare_snapshots(baseline, current, manifest)
    if violations:
        raise GateFailure("VerifyFast failed:\n- " + "\n- ".join(violations))
    return {
        "status": "PASS",
        "module": module,
        "stage": "VerifyFast",
        "snapshot": normalize_path(snapshot_path),
        "live_unsaved_changes": current["houdini"].get("hip_unsaved_changes", False),
        "node_count": len(current.get("nodes", {})),
        "required_contracts": manifest["required_contracts"],
    }


def persist_isolated(
    project_root: Path,
    module: str,
    config: dict[str, Any],
    manifest: dict[str, Any],
    snapshot_path: Path,
) -> dict[str, Any]:
    """Create a new asset in a disposable hython process, never in Live GUI."""

    baseline = load_baseline(snapshot_path)
    expected_manifest_hash = captured_manifest_hash(manifest)
    if baseline.get("manifest_sha256") != expected_manifest_hash:
        raise GateFailure("Change manifest differs from the one used by Capture")
    definition = config["definition"]
    hip = config["hip"]
    definition_allowed = matches(definition, manifest["allowed_files"])
    hip_allowed = matches(hip, manifest["allowed_files"])
    if definition_allowed != hip_allowed:
        raise GateFailure(
            "Isolated persistence must authorize both HDA and HIP, or neither")

    # Unity-only authoring tasks deliberately leave the persisted Houdini files
    # outside the modification whitelist. Verify their exact Capture hashes and
    # run the remaining cumulative validators without needlessly re-saving the
    # binary HIP through the historical builder.
    if not definition_allowed:
        states = file_state(project_root, (definition, hip))
        changed = [
            relative
            for relative, state in states.items()
            if state.get("sha256")
            != baseline.get("files", {}).get(relative, {}).get("sha256")
        ]
        if changed:
            raise GateFailure(
                "Unity-only VerifyFull detected unauthorized Houdini file changes: "
                + ", ".join(changed))
        return {
            "status": "PASS",
            "module": module,
            "stage": "Persist",
            "persistence": "not-required",
            "snapshot": normalize_path(snapshot_path),
            "files": states,
            "houdini": {"isolated_process": True, "live_scene_untouched": True},
        }

    builder = resolve_scoped_path(project_root, config["builder"])
    if module == "StreetBuilding":
        # The gate already runs in a disposable hython. Launching another
        # hython here can fail silently on Windows when Unity and Houdini GUI
        # also own Engine sessions. Execute the project builder in this same
        # isolated process and retain byte-exact rollback on any exception.
        import hou
        definition_path = resolve_scoped_path(project_root, definition)
        hip_path = resolve_scoped_path(project_root, hip)
        before_definition = definition_path.read_bytes()
        before_hip = hip_path.read_bytes()
        try:
            spec = importlib.util.spec_from_file_location(
                "pcg_streetbuilding_isolated_builder", builder)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"Cannot load isolated builder: {builder}")
            builder_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(builder_module)
            hou.hipFile.load(str(hip_path), suppress_save_prompt=True,
                             ignore_load_warnings=False)
            hou.hda.installFile(str(definition_path),
                                change_oplibraries_file=False,
                                force_use_assets=True)
            asset = hou.node(config["asset_path"])
            result_data = builder_module.apply_loaded(asset, save=True)
            print(json.dumps(result_data, ensure_ascii=False, indent=2))
        except Exception as exc:
            definition_path.write_bytes(before_definition)
            hip_path.write_bytes(before_hip)
            raise GateFailure("Isolated builder failed:\n" + traceback.format_exc()) from exc
    else:
        result = subprocess.run(
            [
                sys.executable,
                str(builder),
                "--project-root",
                str(project_root),
                "--save",
                "true",
            ],
            cwd=project_root,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        if result.stdout:
            print(result.stdout, end="")
        if result.returncode != 0:
            raise GateFailure(
                "Isolated builder failed:\n" + (result.stderr or result.stdout).strip())
    states = file_state(project_root, (config["definition"], config["hip"]))
    missing = [path for path, state in states.items() if not state["exists"]]
    if missing:
        raise GateFailure("Isolated builder did not create: " + ", ".join(missing))
    return {
        "status": "PASS",
        "module": module,
        "stage": "Persist",
        "persistence": "completed",
        "snapshot": normalize_path(snapshot_path),
        "files": states,
        "houdini": {"isolated_process": True, "live_scene_untouched": True},
    }


def prepare_cityroad_actual_frontage_templates(group, hou):
    """Keep archived inputs available for serialization and expose the native ranges."""
    legacy = ("building_fit_frontage", "building_gap_range_enabled", "building_spacing",
              "building_gap_max", "building_width", "building_depth", "building_layout_enabled",
              "building_setback_max", "building_empty_ratio", "building_group_length",
              "building_within_group_jitter")
    disable_when = hou.parmCondType.DisableWhen
    for name in legacy:
        field = group.find(name)
        field.hide(True)
        field.setConditional(disable_when, "")
        group.replace(name, field)
    for name in ("building_gap_min_m", "building_gap_max_m"):
        field = group.find(name)
        field.setConditional(disable_when, "")
        group.replace(name, field)
    return prepare_cityroad_effective_layout_panel(group, hou)


def prepare_cityroad_effective_layout_panel(group, hou):
    """Expose setback endpoints, optional groups and a shared fixed base height."""
    group_is_inactive = "{ building_setback_grouped == 0 }"
    conditions = {
        "building_setback_grouped": "",
        "building_setback_min_m": "",
        "building_setback_max_m": "",
        "building_empty_min_pct": "",
        "building_empty_max_pct": "",
        "building_group_length_min_m": group_is_inactive,
        "building_group_length_max_m": group_is_inactive,
        "building_group_offset_min_m": group_is_inactive,
        "building_group_offset_max_m": group_is_inactive,
    }
    labels = {
        "building_setback_min_m": "人行道外退距最小值（米）",
        "building_setback_max_m": "人行道外退距最大值（米）",
    }
    for name, condition in conditions.items():
        field = group.find(name)
        field.setConditional(hou.parmCondType.DisableWhen, "")
        field.setConditional(hou.parmCondType.HideWhen, condition)
        if name in labels:
            field.setLabel(labels[name])
        if name == "building_setback_grouped":
            field.setHelp("最大退距大于最小退距时，同组普通楼共享退距基准，并叠加组内偏移。两端相等时直接固定退距。")
        group.replace(name, field)

    height = group.find("building_ground_height")
    height.setDefaultValue((0.0,))
    height.setMinValue(-3.0)
    height.setMinIsStrict(False)
    height.hide(False)
    height.setConditional(hou.parmCondType.DisableWhen, "")
    height.setConditional(hou.parmCondType.HideWhen, "")
    height.setHelp("建筑根节点相对对应路面的竖向偏移。正值抬高，负值下沉，0 米与路面基准对齐。普通楼和角楼共用。")
    group.replace(height.name(), height)
    for name in ("building_setback", "building_layout_ranges_enabled",
                 "building_height_offset_min_m", "building_height_offset_max_m"):
        retired = group.find(name)
        retired.hide(True)
        retired.setConditional(hou.parmCondType.DisableWhen, "")
        retired.setConditional(hou.parmCondType.HideWhen, "")
        group.replace(name, retired)
    return group


def persist_live(
    project_root: Path,
    module: str,
    config: dict[str, Any],
    manifest: dict[str, Any],
    snapshot_path: Path,
    host: str,
    port: int,
) -> dict[str, Any]:
    """Persist the already-verified Live Scene to its exact HDA/HIP targets."""

    if config.get("isolated"):
        return persist_isolated(project_root, module, config, manifest, snapshot_path)

    baseline = load_baseline(snapshot_path)
    expected_manifest_hash = captured_manifest_hash(manifest)
    if baseline.get("manifest_sha256") != expected_manifest_hash:
        raise GateFailure("Change manifest differs from the one used by Capture")
    definition_allowed = matches(config["definition"], manifest["allowed_files"])
    hip_allowed = matches(config["hip"], manifest["allowed_files"])
    if module in ("CityRoad", "StreetBuilding") and not definition_allowed and not hip_allowed:
        # 美术任务仍运行完整累计验证；没有持久化权限时必须保留 HDA/HIP 原字节。
        protected_files = (config["definition"], config["hip"], *config.get("restore_files", []))
        states = file_state(project_root, protected_files)
        changed = [
            relative for relative, state in states.items()
            if not state.get("exists") or state.get("sha256") != (
                baseline.get("files", {}).get(relative, {}).get("sha256")
                or baseline.get("backup_sha256", {}).get(relative))
        ]
        if changed:
            raise GateFailure(
                "Unity-only VerifyFull detected unauthorized Houdini file changes: "
                + ", ".join(changed))
        return {
            "status": "PASS", "module": module, "stage": "Persist",
            "persistence": "not-required", "snapshot": normalize_path(snapshot_path),
            "files": states, "houdini": {"live_scene_untouched": True},
        }
    for relative in (config["definition"], config["hip"], *config.get("restore_files", [])):
        if not matches(relative, manifest["allowed_files"]):
            raise GateFailure(
                f"VerifyFull persistence requires allowed_files to include {relative}")

    expected_hip = normalize_path(resolve_scoped_path(project_root, config["hip"]))
    expected_definition = normalize_path(
        resolve_scoped_path(project_root, config["definition"]))
    connection = connect_live(host, port)
    try:
        preserve_public_interface = not bool(manifest.get("allowed_public_parameters", []))
        connection.execute(
            """
import hou
def _pcg_persist_live(expected_path, expected_type, expected_hip, expected_definition,
                      preserve_public_interface):
    asset = hou.node(expected_path)
    if asset is None or asset.type().name() != expected_type:
        matches = [node for node in hou.node('/obj').children() if node.type().name() == expected_type]
        if len(matches) != 1:
            raise RuntimeError('Unable to resolve one persistence target: {}'.format([node.path() for node in matches]))
        asset = matches[0]
    definition = asset.type().definition()
    if definition is None:
        raise RuntimeError('Persistence target has no HDA definition')
    actual_hip = hou.hipFile.path().replace('\\\\', '/')
    actual_definition = definition.libraryFilePath().replace('\\\\', '/')
    if actual_hip.lower() != expected_hip.lower():
        raise RuntimeError('HIP changed before persistence: {} != {}'.format(actual_hip, expected_hip))
    if actual_definition.lower() != expected_definition.lower():
        raise RuntimeError('Definition changed before persistence: {} != {}'.format(actual_definition, expected_definition))
    original_templates = definition.parmTemplateGroup()
    promoted_templates = asset.parmTemplateGroup()
    if expected_type == 'pcgbike::StreetBuilding::1.0' and promoted_templates.find('sb_unity_authoring_hint') is not None:
        # Keep the verified artist-only layout and the definition's canonical folder names.
        import importlib, sys
        from pathlib import Path
        tools = str(Path(expected_hip).parent / 'scripts' / 'tools')
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import streetbuilding_authoring_interface
        ui = importlib.reload(streetbuilding_authoring_interface)
        if preserve_public_interface:
            ui.validate(original_templates)
        templates = ui.canonical_templates(hou, asset, original_templates)
        values = ui.instance_values(hou, asset)
        definition.updateFromNode(asset)
        definition.setParmTemplateGroup(templates)
        ui.validate(asset.parmTemplateGroup())
        if values != ui.instance_values(hou, asset):
            raise RuntimeError('Persisting the StreetBuilding interface changed instance data')
        hou.hipFile.save()
        return {
            'asset_path': asset.path(),
            'hip': actual_hip,
            'definition': actual_definition,
            'hip_unsaved_changes': hou.hipFile.hasUnsavedChanges(),
        }
    cityroad_height_before = None
    if expected_type == 'pcgbike::CityRoad::1.0' and asset.parm('building_ground_height') is not None:
        base_height = asset.parm('building_ground_height')
        cityroad_height_before = (base_height.rawValue(), base_height.eval(), base_height.keyframes())
    if expected_type == 'pcgbike::CityRoad::1.0' and asset.parm('building_enabled') is not None:
        # Preserve legacy definition folder identities when adding the building UI.
        addition = next(t for t in promoted_templates.entries() if t.label() == 'Street Buildings / 沿街建筑')
        addition.setName('street_buildings_folder')
        if asset.parm('building_prefabs') is not None:
            # Node-level inherited fields keep old labels until definition promotion.
            # Keep the native Prefab list canonical; discard no artist slot values.
            fields = list(addition.parmTemplates())
            for field in fields:
                if field.name() in ('building_width','building_depth'):
                    field.setLabel('Footprint Width / 最大占地宽度（米）' if field.name() == 'building_width' else 'Footprint Depth / 最大占地进深（米）')
                    field.hide(False)
                    field.setHelp('手动填写所有 Prefab 的最大占地范围。Prefab 原点在占地中心，基座 y=0，正面朝本地 +Z。')
                elif field.name() == 'building_spacing':
                    field.setLabel('Minimum Gap / 最小建筑净间距（米）')
                elif field.name() == 'building_prefabs':
                    slots = [t for t in field.parmTemplates() if t.name() == 'building_prefab#']
                    if len(slots) != 1: raise RuntimeError('Direct Prefab template is ambiguous')
                    field.setParmTemplates(slots)
                if (not preserve_public_interface and asset.parm('building_gap_range_enabled') is not None
                        and field.name() in ('building_spacing', 'building_gap_max')):
                    # HOM ignores inherited template condition changes on the Live instance.
                    field.setConditional(hou.parmCondType.DisableWhen,
                        '{ building_fit_frontage == 1 building_corners_enabled == 0 building_gap_range_enabled == 1 }')
                if (not preserve_public_interface and asset.parm('building_layout_ranges_enabled') is not None
                        and field.name() in ('building_setback', 'building_ground_height',
                            'building_layout_enabled', 'building_setback_max', 'building_empty_ratio',
                            'building_group_length', 'building_within_group_jitter')):
                    field.setConditional(hou.parmCondType.DisableWhen,
                        '{ building_fit_frontage == 1 building_corners_enabled == 0 building_layout_ranges_enabled == 1 }')
            addition.setParmTemplates(fields)
        promoted_templates = hou.ParmTemplateGroup(original_templates.entries())
        existing_buildings = next((t for t in promoted_templates.entries()
            if t.label() == 'Street Buildings / 沿街建筑'), None)
        if existing_buildings is None:
            promoted_templates.append(addition)
        else:
            addition.setName(existing_buildings.name())
            promoted_templates.replace(existing_buildings.name(),addition)
    if expected_type == 'pcgbike::StreetBuilding::1.0' and asset.parm('style_rule_source') is not None:
        # Preserve canonical existing definition folders. Unlocked instances
        # synthesize folder ids; promoting those would rename the public API.
        # Keep the preservation snapshot independent: promotion replaces fields
        # (including conditionals) before preserve_public_interface is applied.
        promoted_templates = hou.ParmTemplateGroup(original_templates.entries())
        layer = next(t for t in asset.parmTemplateGroup().entries()
                     if isinstance(t, hou.FolderParmTemplate)
                     and any(p.name() == 'style_rule_source' for p in t.parmTemplates()))
        layer.setName('sb_layers')
        if promoted_templates.find('style_rule_source') is None:
            promoted_templates.append(layer)
        if asset.parm('preview_missing_modules') is not None:
            preview = next(t for t in asset.parmTemplateGroup().entries()
                           if isinstance(t, hou.FolderParmTemplate)
                           and any(p.name() == 'preview_missing_modules' for p in t.parmTemplates()))
            preview.setName('sb_preview')
            if promoted_templates.find('preview_missing_modules') is None:
                promoted_templates.append(preview)
            else:
                promoted_templates.replace('preview_missing_modules', asset.parmTemplateGroup().find('preview_missing_modules'))
            promoted_templates.replace('site_source', asset.parmTemplateGroup().find('site_source'))
    if expected_type == 'pcgbike::StreetBuilding::1.0':
        # Keep canonical folder identities while promoting the verified independent control.
        if asset.parm('parapet_enabled') is not None:
            parapet = asset.parmTemplateGroup().find('parapet_enabled')
            if promoted_templates.find('parapet_enabled') is None:
                promoted_templates.insertBefore('parapet_height', parapet)
            else:
                promoted_templates.replace('parapet_enabled', parapet)
            # Node-level setParmTemplateGroup retains inherited HDA conditionals.
            # Construct the verified definition template without the roof HideWhen.
            old_height = asset.parmTemplateGroup().find('parapet_height')
            height = hou.FloatParmTemplate(old_height.name(), old_height.label(), 1,
                default_value=old_height.defaultValue(), min=old_height.minValue(), max=old_height.maxValue(),
                min_is_strict=old_height.minIsStrict(), max_is_strict=old_height.maxIsStrict(),
                look=old_height.look(), naming_scheme=old_height.namingScheme())
            height.setHelp(old_height.help())
            height.setTags(old_height.tags())
            promoted_templates.replace('parapet_height', height)
        for name in ('unified_ground_walls', 'layout_seed', 'previous_entrance_cell',
                     'unity_generation_policy', 'generation_sequence'):
            template = asset.parmTemplateGroup().find(name)
            if template is not None:
                if promoted_templates.find(name) is None:
                    promoted_templates.append(template)
                else:
                    promoted_templates.replace(name, template)
    if expected_type == 'pcgbike::StreetBuilding::1.0' and asset.parm('l_notch_width_cells') is not None:
        import sys
        from pathlib import Path
        notch_tools = str(Path(expected_hip).parent / 'scripts' / 'tools')
        if notch_tools not in sys.path: sys.path.insert(0, notch_tools)
        from streetbuilding_notch_interface import promote
        promoted_templates = promote(hou, promoted_templates, asset)
        # Interface compiler files may change while the GUI/RPC process stays
        # alive. Use current disk code exactly as the fresh candidate process
        # does; never persist a previously imported template implementation.
        import importlib
        import streetbuilding_instance_interface
        importlib.reload(streetbuilding_instance_interface)
    removing_heights = (expected_type == 'pcgbike::StreetBuilding::1.0'
        and 'STREETBUILDING_STYLE_HEIGHT_SINGLE_SOURCE_20260914' in asset.node('StreetBuildingCore/PARSE_UNITY_INSTANCE_CATALOG').evalParm('snippet'))
    if removing_heights:
        for name in ('floor_height_ground','floor_height_typical'):
            if promoted_templates.find(name) is not None: promoted_templates.remove(name)
    simplifying_facades = (expected_type == 'pcgbike::StreetBuilding::1.0'
        and 'STREETBUILDING_FACADE_MODES_SIMPLIFIED_20260914' in asset.node('StreetBuildingCore/PARSE_GENERATION_RULES').evalParm('snippet'))
    if simplifying_facades:
        from streetbuilding_facade_interface import promote as promote_facades
        promoted_templates = promote_facades(promoted_templates, asset)
    if expected_type == 'pcgbike::StreetBuilding::1.0':
        from streetbuilding_arrangement_interface import promote as promote_arrangement
        promoted_templates = promote_arrangement(promoted_templates, asset)
        # Core cleanup hides this compatibility field without changing its value
        # or the canonical output-folder identity. Preserve the verified Live flag.
        promoted_templates.replace('lod_outputs_enabled', asset.parmTemplateGroup().find('lod_outputs_enabled'))
        if asset.parm('roof_props_layout_mode') is not None:
            # Promote the verified instance-owned attachment controls while
            # preserving the existing canonical folder identities. The same
            # helper is used by the fresh candidate validator.
            import importlib
            import streetbuilding_attachment_interface
            importlib.reload(streetbuilding_attachment_interface)
            from streetbuilding_attachment_interface import promote as promote_attachments
            promoted_templates = promote_attachments(promoted_templates, asset)
        if asset.parm('wall_lamp_enabled') is not None:
            # 仅提升已在 Live 验证的自有附件接口，保留旧文件夹身份与实例请求。
            import importlib
            import streetbuilding_style3_attachments
            importlib.reload(streetbuilding_style3_attachments)
            promoted_templates = streetbuilding_style3_attachments.promote(promoted_templates, asset)
        if not preserve_public_interface and asset.parm('ground_arcade') is not None:
            from patch_streetbuilding_arcade import promote_arcade
            promoted_templates = promote_arcade(promoted_templates, asset)
        if not preserve_public_interface:
            import importlib, streetbuilding_setback_interface
            promoted_templates = importlib.reload(streetbuilding_setback_interface).promote(
                promoted_templates, asset)
    if expected_type == 'pcgbike::CityRoad::1.0' and not preserve_public_interface:
        # Preserve canonical definition identities while promoting the categorized UI.
        if len(asset.parmTemplateGroup().findIndices('road_network_source')) > 1:
            import importlib, cityroad_parameter_layout
            layout = importlib.reload(cityroad_parameter_layout)
            promoted_templates = layout.organize(promoted_templates)
            layout.validate(promoted_templates)
        source = asset.node('CityRoadCore/CR_BUILDINGS/BUILD_FRONTAGE')
        if source and 'CITYROAD_ALWAYS_ACTUAL_FRONTAGE' in source.evalParm('snippet'):
            import importlib, os, sys
            sys.path.insert(0, os.path.join(os.path.dirname(expected_hip),'scripts','tools'))
            import pcg_regression_gate
            panel_gate = importlib.reload(pcg_regression_gate)
            promoted_templates = panel_gate.prepare_cityroad_actual_frontage_templates(promoted_templates, hou)
    if expected_type == 'pcgbike::CityRoad::1.0' and asset.parm('block_interior_enabled') is not None and not preserve_public_interface:
        # Add just the validated interior folder to the original definition. Copying
        # the entire live building tab also promotes Houdini's synthesized spare aliases.
        new_folder = asset.parmTemplateGroup().findFolder(('Street Buildings / 沿街建筑','地块内部建筑'))
        new_folder.setName('block_interiors_folder')
        canonical = hou.ParmTemplateGroup(original_templates.entries())
        old_folder = canonical.findFolder(('Street Buildings / 沿街建筑','地块内部建筑'))
        if old_folder is not None:
            canonical.replace(old_folder,new_folder)
        else:
            canonical.appendToFolder(canonical.findFolder(('Street Buildings / 沿街建筑',)),new_folder)
        promoted_templates = canonical
    definition.updateFromNode(asset)
    if preserve_public_interface:
        # Internal network edits can make Houdini synthesize instance-only
        # baseparm/folder ids on the unlocked implementation node.  They are
        # not public API and must never leak into a definition when the
        # manifest allows no public parameter changes.
        definition.setParmTemplateGroup(original_templates)
    else:
        # Only a manifest with an explicit public-parameter allowlist may
        # promote the verified Live template group into the definition.
        definition.setParmTemplateGroup(promoted_templates)
        if expected_type == 'pcgbike::StreetBuilding::1.0' and asset.parm('l_notch_width_cells') is not None:
            from streetbuilding_notch_interface import install_events
            install_events(definition)
    if simplifying_facades:
        from streetbuilding_facade_interface import install_events as install_facade_events, migrate_facade
        install_facade_events(definition)
        migrate_facade(asset)
    if removing_heights:
        # Strip residual spare controls using the Live group only; do not promote
        # synthesized folders back into the public definition.
        live_templates = asset.parmTemplateGroup()
        changed = False
        for name in ('floor_height_ground','floor_height_typical'):
            if live_templates.find(name) is not None:
                live_templates.remove(name); changed = True
        if changed: asset.setParmTemplateGroup(live_templates)
    if expected_type == 'pcgbike::CityRoad::1.0' and asset.parm('building_prefabs') is not None:
        # Promoting a formerly spare multiparm can synthesize an untagged #_2
        # child on the unlocked instance. Keep the HIP as clean as a fresh HDA.
        count = asset.parm('building_prefabs').evalAsInt()
        assigned = [asset.parm('building_prefab%d' % i).evalAsString() for i in range(1,count+1)]
        live_templates = asset.parmTemplateGroup()
        slots = live_templates.find('building_prefabs')
        stale = [t.name() for t in slots.parmTemplates() if t.name().startswith('building_prefab#_')]
        for name in stale + ['building_library','building_variants']:
            if live_templates.find(name) is not None: live_templates.remove(name)
        asset.setParmTemplateGroup(live_templates)
        if assigned != [asset.parm('building_prefab%d' % i).evalAsString() for i in range(1,count+1)]:
            raise RuntimeError('Prefab slot assignments changed during spare-template cleanup')
        base_height = asset.parm('building_ground_height')
        if cityroad_height_before is not None and base_height.rawValue() != cityroad_height_before[0]:
            _, value, keys = cityroad_height_before
            base_height.deleteAllKeyframes()
            if keys:
                base_height.setKeyframes(keys)
            else:
                base_height.set(value)
        import importlib, sys, os
        sys.path.insert(0, os.path.join(os.path.dirname(expected_hip),'scripts','tools'))
        importlib.reload(__import__('validate_cityroad_frontage')).validate(asset)
    if expected_type == 'pcgbike::StreetBuilding::1.0' and asset.parm('roof_props_layout_mode') is not None:
        # A node-owned switcher alias is a HOM layout representation, not a
        # second public field. Validate the same strict read-only projection
        # used by Capture; never rename native/spare UI or alter instance values.
        from streetbuilding_attachment_interface import canonical_live_templates, validate_reference_templates
        validate_reference_templates(definition.parmTemplateGroup())
        validate_reference_templates(canonical_live_templates(asset))
    hou.hipFile.save()
    return {
        'asset_path': asset.path(),
        'hip': hou.hipFile.path().replace('\\\\', '/'),
        'definition': definition.libraryFilePath().replace('\\\\', '/'),
        'hip_unsaved_changes': hou.hipFile.hasUnsavedChanges(),
    }
"""
        )
        payload = eval_live(connection,
            "_pcg_persist_live({!r}, {!r}, {!r}, {!r}, {!r})".format(
                config["asset_path"], config["asset_type"], expected_hip,
                expected_definition, preserve_public_interface))
        persisted = dict(payload)
    finally:
        connection.close()
    if persisted.get("hip_unsaved_changes"):
        raise GateFailure("Houdini still reports unsaved changes after persistence")
    return {
        "status": "PASS",
        "module": module,
        "stage": "Persist",
        "snapshot": normalize_path(snapshot_path),
        "files": file_state(project_root, (config["definition"], config["hip"])),
        "houdini": persisted,
    }


def restore_baseline(
    project_root: Path,
    module: str,
    config: dict[str, Any],
    snapshot_path: Path,
    host: str,
    port: int,
) -> dict[str, Any]:
    """Restore only the two scoped files captured for this gate and reload Live Scene."""

    baseline = load_baseline(snapshot_path)
    restored: dict[str, str] = {}
    restore_targets = [config["definition"], config["hip"], *config.get("restore_files", [])]
    for relative in restore_targets:
        backup_relative = baseline.get("backups", {}).get(relative)
        if not backup_relative:
            expected_state = baseline.get("files", {}).get(relative, {})
            destination = resolve_scoped_path(project_root, relative)
            if config.get("isolated") and not expected_state.get("exists", False):
                if destination.is_file():
                    destination.unlink()
                    restored[relative] = "REMOVED_NEW_FILE"
                continue
            raise GateFailure(f"Baseline has no backup entry for {relative}")
        source = resolve_scoped_path(project_root, backup_relative)
        destination = resolve_scoped_path(project_root, relative)
        if not source.is_file():
            raise GateFailure(f"Baseline backup is missing: {source}")
        expected_hash = baseline.get("backup_sha256", {}).get(relative)
        if expected_hash is None:
            expected_hash = baseline.get("files", {}).get(relative, {}).get("sha256")
        if expected_hash and sha256_file(source) != expected_hash:
            raise GateFailure(f"Baseline backup hash mismatch: {source}")
        shutil.copy2(source, destination)
        restored[relative] = sha256_file(destination)

    if config.get("isolated"):
        return {
            "status": "RESTORED",
            "module": module,
            "stage": "Restore",
            "snapshot": normalize_path(snapshot_path),
            "files": restored,
            "houdini": {"isolated_process": True, "live_scene_untouched": True},
        }

    hip_path = normalize_path(resolve_scoped_path(project_root, config["hip"]))
    hda_path = normalize_path(resolve_scoped_path(project_root, config["definition"]))
    connection = connect_live(host, port)
    try:
        connection.execute(
            """
import hou
def _pcg_reload_restored(hip_path, hda_path):
    hou.hda.installFile(hda_path)
    hou.hipFile.load(hip_path, suppress_save_prompt=True, ignore_load_warnings=False)
    return {
        'hip': hou.hipFile.path().replace('\\\\', '/'),
        'unsaved': hou.hipFile.hasUnsavedChanges(),
    }
"""
        )
        live = dict(eval_live(connection,
            "_pcg_reload_restored({!r}, {!r})".format(hip_path, hda_path)))
    finally:
        connection.close()
    return {
        "status": "RESTORED",
        "module": module,
        "stage": "Restore",
        "snapshot": normalize_path(snapshot_path),
        "files": restored,
        "houdini": live,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", choices=sorted(MODULES), required=True)
    parser.add_argument(
        "--stage", choices=("capture", "verify-fast", "persist", "restore"), required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18811)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    project_root = args.project_root.resolve()
    manifest_path = args.manifest.resolve()
    manifest = load_manifest(manifest_path, args.module)
    config = dict(MODULES[args.module])
    config["asset_path"] = manifest.get("asset_path", config["asset_path"])
    snapshot_path = (
        args.snapshot.resolve()
        if args.snapshot
        else default_snapshot_path(project_root, args.module, manifest["task"])
    )

    if args.stage == "capture":
        snapshot = write_capture(
            project_root, args.module, config, manifest, snapshot_path, args.host, args.port)
        result = {
            "status": "PASS",
            "module": args.module,
            "stage": "Capture",
            "snapshot": normalize_path(snapshot_path),
            "node_count": len(snapshot.get("nodes", {})),
            "backups": snapshot["backups"],
        }
    elif args.stage == "verify-fast":
        if args.snapshot is None:
            raise GateFailure("--snapshot is required for verify-fast")
        result = verify_fast(
            project_root, args.module, config, manifest, snapshot_path, args.host, args.port)
    elif args.stage == "persist":
        if args.snapshot is None:
            raise GateFailure("--snapshot is required for persist")
        try:
            result = persist_live(
                project_root, args.module, config, manifest,
                snapshot_path, args.host, args.port)
        except Exception:
            baseline = load_baseline(snapshot_path)
            current_files = file_state(
                project_root, (config["definition"], config["hip"]))
            baseline_files = baseline.get("files", {})
            changed = any(
                current_files.get(path, {}).get("sha256")
                != baseline_files.get(path, {}).get("sha256")
                for path in (config["definition"], config["hip"])
            )
            persistence_authorized = all(
                matches(config[field], manifest["allowed_files"])
                for field in ("definition", "hip"))
            if changed and (args.module not in ("CityRoad", "StreetBuilding") or persistence_authorized):
                restore_baseline(
                    project_root, args.module, config,
                    snapshot_path, args.host, args.port)
            raise
    else:
        if args.snapshot is None:
            raise GateFailure("--snapshot is required for restore")
        result = restore_baseline(
            project_root, args.module, config, snapshot_path, args.host, args.port)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (GateFailure, OSError, ValueError, json.JSONDecodeError) as exception:
        print(f"GATE_FAIL: {exception}", file=sys.stderr)
        raise SystemExit(1)
