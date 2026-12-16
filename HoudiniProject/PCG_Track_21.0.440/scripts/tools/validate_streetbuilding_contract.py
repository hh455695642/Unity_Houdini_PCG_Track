"""Validate persisted StreetBuilding V12 from a fresh locked HDA instance."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

import hou


ASSET_TYPE = "pcgbike::StreetBuilding::1.0"
REVISION = "STREETBUILDING_V12_HDA_PANEL_GENERATION"
CONTRACT_VERSION = "StreetBuilding.HdaPanelGeneration.12.0"
SOURCE_PREFIX = "Assets/PCG/Art/Downtown City MegaKit[Standard]/Exports/FBX (Unity)/"
DETAIL_PREFIX = "Assets/PCG/Art/StreetBuilding/NA_Brick_MixedUse_01/Prefabs/ValidationDetails/"
OUTPUTS = ("OUT_BUILDING_LOD0", "OUT_BUILDING_LOD1", "OUT_BUILDING_LOD2",
           "OUT_DETAIL_INSTANCES", "OUT_BUILDING_COLLISION", "OUT_BUILDING_METADATA")

ROLE_NAMES = ("GroundShop", "GroundShopDoor", "GroundWall", "Entrance",
              "MiddleWindow", "MiddleBlank", "CornerConvex", "CornerConcave",
              "Cornice", "Parapet", "SideWall", "RearWall", "FacadeColumn",
              "FloorBand", "Awning", "Sign", "FireEscape", "ACUnit", "RoofProp",
              "RoofSurface", "ParapetCorner", "ParapetConcaveCorner")
ATTACHMENT_TOKENS = ("awning", "sign", "fire_escape", "wall_ac", "roof_props")


def prefab_filename(path: str) -> str:
    """Match Unity's Prefab.name: the asset filename without its final extension."""
    return Path(path.replace("\\", "/")).stem


def style_row(role: int, path: str, width: int = 1, height: float = 3,
              weight: float = 1, facades: int = 15, floors: int = 7) -> str:
    variant = prefab_filename(path)
    return (f"M|0|{role}|{variant}|{path}|{width}|1|2|{height}|{weight}|"
            f"{facades}|{floors}|2|{height}|.2|-1|0|-.1")


STYLE_CATALOG = "\n".join((
    "STYLE|2|4|3",
    style_row(3, SOURCE_PREFIX + "DoorFrame_Metal_Single.fbx", height=4),
    style_row(3, SOURCE_PREFIX + "DoorFrame_Trim.fbx", height=4, weight=.6),
    style_row(0, SOURCE_PREFIX + "Metal_FirstFloor_Window.fbx", height=4),
    style_row(0, SOURCE_PREFIX + "Trim_FirstFloor_Window_001.fbx", height=4),
    style_row(1, SOURCE_PREFIX + "Door_2.fbx", height=4),
    style_row(2, SOURCE_PREFIX + "Brick_Plain_4.fbx", height=4),
    style_row(4, SOURCE_PREFIX + "Brick_Window_Trim.fbx"),
    style_row(4, SOURCE_PREFIX + "Brick_Window_Trim_Single.fbx"),
    style_row(4, SOURCE_PREFIX + "Brick_Window_CurvedDouble.fbx",
              width=2, weight=.35),
    style_row(5, SOURCE_PREFIX + "Brick_Plain_3.fbx"),
    style_row(5, SOURCE_PREFIX + "Brick_Plain_3_noWear.fbx", weight=.5),
    style_row(6, SOURCE_PREFIX + "Brick_Plain_4.fbx", height=4),
    style_row(6, SOURCE_PREFIX + "Brick_Plain_3.fbx"),
    style_row(7, SOURCE_PREFIX + "Brick_Plain_4.fbx", height=4),
    style_row(7, SOURCE_PREFIX + "Brick_Plain_3.fbx"),
    style_row(8, SOURCE_PREFIX + "Cornice_Brick_Center.fbx", height=1),
    style_row(8, SOURCE_PREFIX + "Cornice_Metal_Center.fbx", height=1, weight=.3),
    # Explicit role fixture: a complete catalog now includes the generated band.
    style_row(13, SOURCE_PREFIX + "Cornice_Trim_Center.fbx", height=.2, floors=1),
    style_row(10, SOURCE_PREFIX + "Brick_Plain_4.fbx", height=4),
    style_row(10, SOURCE_PREFIX + "Brick_Plain_3.fbx"),
    style_row(10, SOURCE_PREFIX + "Brick_Plain_3_noWear.fbx", weight=.5),
    style_row(11, SOURCE_PREFIX + "Brick_Plain_4.fbx", height=4),
    style_row(11, SOURCE_PREFIX + "Brick_Plain_3.fbx"),
    style_row(11, SOURCE_PREFIX + "Brick_Plain_3_noWear.fbx", weight=.5),
    style_row(12, SOURCE_PREFIX + "Trim_Column_Center.fbx", height=4),
    style_row(12, SOURCE_PREFIX + "Brick_Column_Small.fbx"),
    style_row(19, SOURCE_PREFIX + "Roof_2x2.fbx", height=2, floors=4),
    style_row(9, DETAIL_PREFIX + "PF_SB_NAB01_Parapet_Straight.prefab",
              height=.6, floors=4),
    style_row(20, DETAIL_PREFIX + "PF_SB_NAB01_Parapet_Corner.prefab",
              height=.6, floors=4),
    style_row(21,
              "Assets/PCG/Art/StreetBuilding/urban_brick_mixeduse_01/Prefabs/"
              "PF_SB_urban_brick_mixeduse_01_Parapet_ConcaveCorner.prefab",
              height=.6, floors=4),
    style_row(14, DETAIL_PREFIX + "PF_SB_NAB01_Awning_Validation.prefab",
              height=1),
    style_row(15, DETAIL_PREFIX + "PF_SB_NAB01_Sign_Validation.prefab",
              height=1),
    style_row(16,
              DETAIL_PREFIX + "PF_SB_NAB01_FireEscape_Validation.prefab", width=2, height=6),
    style_row(17, SOURCE_PREFIX + "Prop_ACUnit.fbx", height=1),
    style_row(18, DETAIL_PREFIX + "PF_SB_NAB01_Roof_WaterTank.prefab",
              height=2),
    style_row(18, DETAIL_PREFIX + "PF_SB_NAB01_Roof_Vent.prefab",
              height=2, weight=.7),
    style_row(18, DETAIL_PREFIX + "PF_SB_NAB01_Roof_MechanicalBox.prefab",
              height=2, weight=.5),
))


class ContractFailure(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ContractFailure(message)


def catalog_module_rows(catalog: str) -> list[list[str]]:
    """Return validated module rows from the versionless Unity style payload."""
    rows = []
    for row in catalog.splitlines():
        fields = row.split("|")
        if fields[0] != "M":
            continue
        require(len(fields) == 18, f"Malformed module catalog row: {row}")
        rows.append(fields)
    require(rows, "Style catalog does not contain module rows")
    return rows


def variants_for_role(catalog: str, role: str) -> set[str]:
    role_index = ROLE_NAMES.index(role)
    return {fields[3] for fields in catalog_module_rows(catalog)
            if int(fields[2]) == role_index}


def assert_prefab_filename_variant(asset: hou.Node) -> dict[str, Any]:
    """Require the payload and generated points to derive Variant from asset filenames."""
    catalog_rows = catalog_module_rows(STYLE_CATALOG)
    for fields in catalog_rows:
        expected = prefab_filename(fields[4])
        require(fields[3] == expected,
                f"Catalog variant {fields[3]!r} must equal asset filename {expected!r}")

    configure(asset, STYLE_CATALOG, density=1)
    for token in ATTACHMENT_TOKENS:
        asset.parm(f"{token}_density").set(1)

    checked = 0
    for output in ("OUT_BUILDING_LOD0", "OUT_DETAIL_INSTANCES"):
        for point in geometry(asset, output).points():
            path = point.stringAttribValue("unity_instance")
            variant = point.stringAttribValue("module_variant")
            expected = prefab_filename(path)
            require(path and variant == expected,
                    f"{output} variant {variant!r} must equal asset filename {expected!r}: {path}")
            checked += 1
    require(checked > 0, "Prefab filename variant contract emitted no instance points")
    return {"catalog_rows": len(catalog_rows), "instance_points": checked}


def node(asset: hou.Node, name: str) -> hou.Node:
    result = asset.node(f"StreetBuildingCore/{name}")
    require(result is not None, f"Missing node {name}")
    return result


def geometry(asset: hou.Node, name: str = "OUT_BUILDING_LOD0") -> hou.Geometry:
    output = node(asset, name)
    try:
        output.cook(force=True)
    except hou.OperationFailed as exception:
        raise ContractFailure(f"{name} cook failed: {output.errors()}") from exception
    require(not output.errors(), f"{name} errors: {output.errors()}")
    require(not output.warnings(), f"{name} warnings: {output.warnings()}")
    return output.geometry()


def signature(value: hou.Geometry) -> str:
    def canonical(component):
        # SIMD instruction scheduling may produce -0.0; it is geometrically identical.
        if isinstance(component, float) and component == 0:
            return 0.0
        if isinstance(component, (list, tuple)):
            return [canonical(x) for x in component]
        if isinstance(component, dict):
            return {k: canonical(v) for k, v in component.items()}
        return component
    names = sorted(attribute.name() for attribute in value.pointAttribs())
    payload = {
        "P": [[round(float(component), 6) for component in point.position()] for point in value.points()],
        "a": {name: [point.attribValue(name) for point in value.points()] for name in names},
        "prims": value.intrinsicValue("primitivecount"),
    }
    return hashlib.sha256(json.dumps(canonical(payload), sort_keys=True, default=list).encode()).hexdigest()


def quaternion_matches(actual, yaw_degrees: float) -> bool:
    half = math.radians(yaw_degrees) * .5
    expected = (0.0, math.sin(half), 0.0, math.cos(half))
    dot = sum(float(a) * b for a, b in zip(actual, expected))
    return abs(abs(dot) - 1.0) <= 1e-4


def assert_ac_support_plane(point: hou.Point, width: float, depth: float, asset=None) -> None:
    face = point.intAttribValue("face_index")
    x, _, z = (float(value) for value in point.position())
    surface = point.stringAttribValue('surface_role')
    if surface in ('notch_inner', 'notch_rear'):
        require(asset is not None, 'Notch support verification requires the current asset')
        hosts = geometry(asset, 'SELECT_FACADE_MODULES')
        matching = [h for h in hosts.points() if h.stringAttribValue('surface_role') == surface
                    and h.intAttribValue('face_index') == face
                    and h.intAttribValue('floor_index') == point.intAttribValue('floor_index')]
        require(matching and any(abs(x-h.position()[0]) <= .001 if face < 3
                                 else abs(z-h.position()[2]) <= .001 for h in matching),
                'Notch AC is detached from its actual host plane')
        return
    plane_error = abs(x - width * .5) if face == 1 else (
        abs(x + width * .5) if face == 2 else abs(z + depth))
    require(plane_error <= .001,
            f"ACUnit pivot is {plane_error:.4f}m away from face {face} support plane")


def configure(asset: hou.Node, catalog: str, *, width: float = 12, depth: float = 10,
              floors: int = 4, seed: int = 29, rhythm: int = 3, rear: int = 2,
              roof: int = 1, density: float = .6,
              attachments: int = 1, module_source: int = 1, shape: int = 0,
              notch_width: float = 4, notch_depth: float = 4, notch_side: int = 0) -> None:
    values = {
        "module_source": module_source, "unity_style_catalog": catalog,
        "building_width": width,
        "building_depth": depth, "floor_count": floors, "parapet_height": .6,
        "facade_rhythm": rhythm, "attachment_global_density": density,
        "attachments_enabled": attachments, "rear_facade_mode": rear,
        "roof_enabled": roof, "lod_outputs_enabled": 0,
        "variation_seed": seed, "massing_shape": shape, "l_notch_width": notch_width,
        "l_notch_depth": notch_depth, "l_notch_side": notch_side,
        "site_source": 0, "site_source_auto": 0, "l_notch_units": 0,
    }
    for name, value in values.items():
        asset.parm(name).set(value)
    # Historical contracts exercise the frozen V1 allocation path. New ground
    # contracts opt in to V2 explicitly; this keeps cumulative coverage intact.
    if asset.parm("ground_rule_schema_version") is not None:
        asset.parm("ground_rule_schema_version").set(0)


def assert_ground_use_v2(asset: hou.Node) -> dict[str, Any]:
    """Cumulative fixture for the unified V2 ground-use and shopfront rules."""
    configure(asset, STYLE_CATALOG, attachments=0)
    asset.parm("ground_rule_schema_version").set(2)
    asset.parm("ground_floor_use").set(1)
    asset.parm("ground_quantity_mode").set(0)
    asset.parm("residential_door_enabled").set(0)
    cells = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
    ground = [p for p in cells.points() if p.intAttribValue("floor_index") == 0]
    require(ground and all(p.stringAttribValue("semantic_role") == "window" for p in ground),
            "Residential ground floor without a door must fill all eligible bays with windows")
    style = geometry(asset, "PARSE_UNITY_INSTANCE_CATALOG")
    require(abs(style.floatAttribValue("style_ground_height")
                - style.floatAttribValue("style_typical_height")) < 1e-5,
            "Residential ground floor did not use typical-floor height")
    selected = geometry(asset, "SELECT_FACADE_VARIANTS")
    require(sum(p.intAttribValue("is_building_entrance") for p in selected.points()) == 0,
            "Zero-door residence emitted an entrance")

    door_catalog = STYLE_CATALOG + "\n" + style_row(3, SOURCE_PREFIX + "Door_2.fbx",
                                                    height=3, facades=1, floors=1)
    asset.parm("unity_style_catalog").set(door_catalog)
    asset.parm("residential_door_enabled").set(1)
    selected = geometry(asset, "SELECT_FACADE_VARIANTS")
    entrances = [p for p in selected.points() if p.intAttribValue("is_building_entrance")]
    require(len(entrances) == 1 and entrances[0].intAttribValue("face_index") == 0,
            "Enabled residential entrance did not create exactly one front door")
    require(entrances[0].intAttribValue("preview_missing") == 0
            and bool(entrances[0].stringAttribValue("unity_instance")),
            "Residential entrance resolved to a missing preview instead of a Prefab")

    asset.parm("unity_style_catalog").set(STYLE_CATALOG)
    asset.parm("residential_door_enabled").set(0)
    asset.parm("ground_floor_use").set(2)
    asset.setParms(dict(shopfront_control=1,ground_quantity_mode=0))
    observed = {}
    for requested in (1, 2, 3, 4):
        asset.parm("entrance_count_min").set(requested)
        asset.parm("entrance_count_max").set(requested)
        for ratio in (0.0, 0.5, 1.0):
            asset.parm("shopfront_ratio").set(ratio)
            cells = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
            eligible = cells.intAttribValue("ground_eligible_shopfront_count")
            shops = cells.intAttribValue("ground_shopfront_count")
            face_cells = {}
            for p in cells.points():
                if p.intAttribValue("floor_index")==0 and p.stringAttribValue("semantic_role")!="commercial_door":
                    f=p.intAttribValue("face_index");face_cells[f]=face_cells.get(f,0)+1
            require(shops == sum(int(n * ratio + 0.5) for n in face_cells.values()),
                    f"Shopfront ratio {ratio} produced {shops}/{eligible}")
            chosen = geometry(asset, "SELECT_FACADE_VARIANTS")
            doors = [p for p in chosen.points() if p.intAttribValue("floor_index") == 0
                     and p.intAttribValue("is_shop_entrance")]
            faces = [p.intAttribValue("face_index") for p in doors]
            require(len(doors) == requested and len(set(faces)) == requested
                    and faces.count(0) == 1,
                    f"Commercial {requested} doors did not occupy unique physical faces: {faces}")
            require(all(p.intAttribValue("preview_missing") == 0
                        and bool(p.stringAttribValue("unity_instance")) for p in doors),
                    "Commercial door count included missing Prefab previews")
            meta = geometry(asset, "BUILD_METADATA")
            require(meta.intAttribValue("commercial_door_count") == requested
                    and meta.intAttribValue("shopfront_count") == shops
                    and meta.intAttribValue("eligible_shopfront_count") == eligible
                    and abs(meta.floatAttribValue("effective_shopfront_ratio") - ratio) < 1e-5,
                    "Metadata does not report the actual door/shopfront allocation")
            observed[f"{requested}:{ratio}"] = [faces, shops, eligible]

    # The hidden random minimum must not change the precise door count.
    asset.parm("entrance_count_min").set(4)
    asset.parm("entrance_count_max").set(1)
    chosen = geometry(asset, "SELECT_FACADE_VARIANTS")
    require(sum(p.intAttribValue("is_shop_entrance") for p in chosen.points()) == 1,
            "Precise commercial count was raised by the random minimum")
    asset.parm("entrance_count_min").set(1)
    asset.parm("entrance_count_max").set(2)

    # Closing the rear removes that physical face from door capacity. Exact
    # requests must fail; random requests must stay within the remaining faces.
    asset.parm("rear_facade_mode").set(0)
    asset.parm("entrance_count_max").set(4)
    target = node(asset, "ALLOCATE_FACADE_CAPACITY")
    try:
        target.cook(force=True)
    except hou.OperationFailed:
        pass
    require(any("exceeds" in message for message in target.errors()),
            "Exact four-door layout accepted a closed rear face")
    asset.parm("ground_quantity_mode").set(1)
    asset.parm("entrance_count_min").set(4)
    for seed in range(8):
        asset.parm("layout_seed").set(seed)
        chosen = geometry(asset, "SELECT_FACADE_VARIANTS")
        doors = [p for p in chosen.points() if p.intAttribValue("floor_index") == 0
                 and p.intAttribValue("is_shop_entrance")]
        require(1 <= len(doors) <= 3 and all(p.intAttribValue("face_index") != 3 for p in doors),
                "Random layout exceeded closed-rear physical capacity")
        parsed = geometry(asset, "PARSE_GENERATION_RULES")
        ratio = parsed.floatAttribValue("effective_shopfront_ratio")
        require(0 <= ratio <= 1 and
                ratio == geometry(asset, "PARSE_GENERATION_RULES").floatAttribValue("effective_shopfront_ratio"),
                "Random shopfront ratio escaped [0,1] or changed for a fixed seed")
    asset.parm("rear_facade_mode").set(2)
    asset.parm("ground_quantity_mode").set(0)
    asset.parm("entrance_count_min").set(1)
    asset.parm("entrance_count_max").set(2)

    # A secondary L frontage belongs to the same physical front. It cannot
    # receive a second front door even when both frontage runs have cells.
    asset.parm("massing_shape").set(1)
    chosen = geometry(asset, "SELECT_FACADE_VARIANTS")
    doors = [p for p in chosen.points() if p.intAttribValue("floor_index") == 0
             and p.intAttribValue("is_shop_entrance")]
    require(len(doors) == 2 and sum(p.intAttribValue("face_index") == 0 for p in doors) == 1,
            "L footprint received two doors on its physical front")
    asset.parm("massing_shape").set(0)

    asset.parm("ground_floor_use").set(0)
    uses = set()
    commercial_seed = None
    for seed in range(20):
        asset.parm("variation_seed").set(seed)
        first = geometry(asset, "PARSE_GENERATION_RULES").intAttribValue("effective_ground_use")
        second = geometry(asset, "PARSE_GENERATION_RULES").intAttribValue("effective_ground_use")
        require(first == second, "Random ground use changed without a variation seed change")
        uses.add(first)
        if first == 2 and commercial_seed is None:
            commercial_seed = seed
    require(uses == {1, 2}, f"Random ground use did not cover both choices: {uses}")
    missing_shop = "\n".join(row for row in STYLE_CATALOG.splitlines()
                             if not (row.startswith("M|") and row.split("|")[2] == "2"))
    asset.parm("unity_style_catalog").set(missing_shop)
    asset.parm("variation_seed").set(commercial_seed)
    parsed = geometry(asset, "PARSE_GENERATION_RULES")
    require(parsed.intAttribValue("effective_ground_use") == 1
            and parsed.stringAttribValue("ground_fallback_reason") == "commercial_modules_missing",
            "Random ground use did not record its residential fallback")
    asset.parm("ground_floor_use").set(2)
    parser = asset.node("StreetBuildingCore/PARSE_GENERATION_RULES")
    try:
        parser.cook(force=True)
    except hou.OperationFailed:
        pass
    require(any("explicit Commercial" in message for message in parser.errors()),
            "Explicit Commercial accepted a missing GroundWall module")
    asset.parm("unity_style_catalog").set(STYLE_CATALOG)
    asset.parm("layout_seed").set(-1)
    asset.parm("variation_seed").set(1)
    asset.parm("ground_floor_use").set(1)
    return {"residential_windows": len(ground), "commercial_cases": observed,
            "random_uses": sorted(uses)}


def assert_ground_use_seed_isolation(asset: hou.Node) -> dict[str, Any]:
    """A commercial door redraw cannot silently turn its ground floor residential."""
    configure(asset, STYLE_CATALOG, attachments=0, rear=2)
    asset.parm("ground_rule_schema_version").set(2)
    asset.parm("ground_floor_use").set(0)
    choices = set()
    for use_seed in range(24):
        asset.parm("variation_seed").set(use_seed)
        asset.parm("layout_seed").set(0)
        expected = geometry(asset, "PARSE_GENERATION_RULES").intAttribValue("effective_ground_use")
        choices.add(expected)
        for door_seed in (1, 2, 19, 32767):
            asset.parm("layout_seed").set(door_seed)
            parsed = geometry(asset, "PARSE_GENERATION_RULES")
            require(parsed.intAttribValue("effective_ground_use") == expected,
                    f"Door-layout seed {door_seed} changed ground use for variation seed {use_seed}")
            require(parsed.intAttribValue("ground_use_seed") == use_seed,
                    "Ground-use seed metadata does not identify the stable choice")
    require(choices == {1, 2}, f"Variation seeds did not sample both ground uses: {choices}")
    asset.parm("ground_floor_use").set(2)
    asset.parm("entrance_count_max").set(1)
    for door_seed in (0, 1, 2, 19):
        asset.parm("layout_seed").set(door_seed)
        selected = geometry(asset, "SELECT_FACADE_VARIANTS")
        doors = [p for p in selected.points() if p.intAttribValue("floor_index") == 0
                 and p.intAttribValue("is_shop_entrance")]
        require(len(doors) == 1 and doors[0].intAttribValue("face_index") == 0,
                f"Explicit Commercial with one door lost its front door at seed {door_seed}")
    return {"random_uses": sorted(choices), "door_seeds_checked": 4}


def assert_side_door_seed_diversity(asset: hou.Node) -> dict[str, Any]:
    """A fixed seed reproduces the choice; seeds cover all eligible side faces."""
    configure(asset, STYLE_CATALOG, attachments=0, rear=2)
    asset.parm("ground_rule_schema_version").set(2)
    asset.parm("ground_floor_use").set(2)
    asset.parm("facade_layout_mode").set(0)
    asset.parm("entrance_count_max").set(2)
    counts = {1: 0, 2: 0, 3: 0}
    for seed in range(48):
        asset.parm("layout_seed").set(seed)
        def door_faces() -> tuple[int, ...]:
            selected = geometry(asset, "SELECT_FACADE_VARIANTS")
            return tuple(sorted(p.intAttribValue("face_index") for p in selected.points()
                                if p.intAttribValue("floor_index") == 0
                                and p.intAttribValue("is_shop_entrance")))
        faces = door_faces()
        require(faces == door_faces(), f"Seed {seed} changed side-door face on recook")
        require(len(faces) == 2 and faces[0] == 0 and faces[1] in counts,
                f"Seed {seed} did not place one front and one eligible side/rear door: {faces}")
        counts[faces[1]] += 1
    require(all(count >= 8 for count in counts.values()),
            f"Fixed-seed side-door selection is biased or excludes a face: {counts}")
    asset.parm("rear_facade_mode").set(0)
    for seed in range(12):
        asset.parm("layout_seed").set(seed)
        faces = tuple(sorted(p.intAttribValue("face_index") for p in
                             geometry(asset, "SELECT_FACADE_VARIANTS").points()
                             if p.intAttribValue("floor_index") == 0
                             and p.intAttribValue("is_shop_entrance")))
        require(3 not in faces, f"Closed rear accepted a side door at seed {seed}: {faces}")
    return {"seed_count": 48, "face_counts": counts}


def assert_interface(asset: hou.Node, contract: dict[str, Any]) -> None:
    require(asset.type().name() == ASSET_TYPE, f"Wrong type {asset.type().name()}")
    require(asset.type().maxNumInputs() == 3, "StreetBuilding must retain three inputs")
    definition = asset.type().definition()
    require(definition and REVISION in (definition.comment() or ""), "V12 marker is missing")
    group = asset.parmTemplateGroup()
    for name, expected in contract["public_defaults"].items():
        parameter = asset.parm(name)
        require(parameter is not None, f"Missing public parameter {name}")
        actual = parameter.eval()
        require(abs(float(actual) - expected) <= 1e-6 if isinstance(expected, float)
                else actual == expected, f"Default mismatch {name}: {actual!r} != {expected!r}")
    for name, expected in contract["menus"].items():
        template = group.find(name)
        require(template is not None and list(template.menuItems()) == expected,
                f"Menu mismatch for {name}")
    require(isinstance(group.find("unity_style_catalog"), hou.StringParmTemplate),
            "Catalog transport parameter is missing")
    require(isinstance(group.find("unity_bridge_end_marker"), hou.StringParmTemplate),
            "Unity bridge HAPI end marker is missing")
    require(isinstance(group.find("unity_generation_policy"), hou.StringParmTemplate)
            and group.find("unity_generation_policy").isHidden()
            and isinstance(group.find("generation_sequence"), hou.IntParmTemplate)
            and group.find("generation_sequence").isHidden(),
            "Hidden instance generation policy interface is missing")
    require(group.find("unity_generation_rules") is None
            and group.find("style_id") is None
            and group.find("unity_bridge_revision") is None,
            "Removed generation/style bridge parameters are still public")
    for name in ('unity_style_catalog','unity_bridge_end_marker','ground_rule_schema_version',
                 'shop_door_count_min','shop_door_count_max','unity_style_rules','style_rule_source'):
        require(group.find(name) is not None and group.find(name).isHidden(),
                'Internal compatibility parameter must be hidden: '+name)
    require(group.find('sb_internal').isHidden(), 'Internal bridge folder is visible')
    require(group.find('sb_ground') is not None and group.find('sb_upper') is not None,
            'Task-based instance groups missing')
    floor_template = group.find("floor_count")
    require(floor_template.maxValue() == 12 and floor_template.maxIsStrict(),
            "Floor Count must be strictly limited to 12")
    require("massing_shape == rectangle" in str(group.find("l_notch_width").conditionals()),
            "L-notch controls must be conditional")
    from streetbuilding_setback_interface import validate as validate_setback_interface
    validate_setback_interface(group)
    require(asset.evalParm("setback_mode") == 0 and not asset.evalParm("setback_use_policy"),
            "New instances must retain the original massing by default")


def assert_network(asset: hou.Node, contract: dict[str, Any]) -> None:
    core = asset.node(contract["core_node"])
    require(core is not None, "StreetBuildingCore is missing")
    for name, expected in contract["required_nodes"].items():
        target = core.node(name)
        require(target is not None and target.type().name() == expected,
                f"Required node/type mismatch: {name}/{expected}")
    require(core.node("PARSE_GENERATION_RULES").inputs()[:2] == (
        core.node("RESOLVE_FRONTAGES"), core.node("EMPTY_GEOMETRY")),
        "Generation-rule parser wiring failed")
    require(core.node("RESOLVE_MASSING").input(0) == core.node("PARSE_GENERATION_RULES"),
            "Massing rule wiring failed")
    require(core.node("BUILD_FACADE_CELLS").inputs()[:2] == (
        core.node("PARSE_GENERATION_RULES"), core.node("PARSE_UNITY_INSTANCE_CATALOG")),
        "Facade-cell wiring failed")
    grid = core.node("FIT_GROUND_ARCADE_CELLS")
    require(grid is not None and grid.inputs()[:2] == (
        core.node("BUILD_FACADE_CELLS"), core.node("PLAN_GROUND_ARCADE")) and
            core.node("ALLOCATE_FACADE_CAPACITY").input(0) == grid and
            core.node("SELECT_FACADE_VARIANTS").input(2) == core.node("BUILD_FACADE_CELLS"),
            "Facade allocator wiring failed")
    require(core.node("SELECT_FACADE_MODULES").inputs()[:2] == (
        core.node("SELECT_FACADE_VARIANTS"), core.node("ALLOCATE_FACADE_CAPACITY")),
        "Final arrangement wiring failed")
    require(core.node("SELECT_FACADE_VARIANTS").inputs()[:2] == (
        core.node("ALLOCATE_FACADE_CAPACITY"), core.node("PARSE_UNITY_INSTANCE_CATALOG")),
        "Facade selector wiring failed")
    from validate_streetbuilding_maintenance import assert_native_network
    assert_native_network(asset)
    require(core.node("MERGE_DIRECT_BUILDING_INSTANCES").inputs()[:4] == (
        core.node("DIRECT_UNITY_INSTANCE_FACADE"),
        core.node("BUILD_DIRECT_SIDE_REAR_INSTANCES"),
        core.node("BUILD_DIRECT_ROOF_INSTANCES"),
        core.node("BUILD_DIRECT_ROOF_EDGE_INSTANCES")), "Full-envelope merge wiring failed")
    commit = core.node("COMMIT_STYLE3_BALCONY_PAIRS")
    require(commit.evalParm("class") == 0 and commit.inputs() == (
            core.node("FILTER_REAL_INSTANCES"), core.node("PLAN_STYLE3_ATTACHMENTS")),
            "Balcony commit must read the production shell and accepted attachment plan")
    require(core.node("VALIDATE_DIRECT_BUILDING_INSTANCES").input(0)
            == commit, "Balcony commit/validator wiring failed")
    require(core.node("LOD0_MODULE_SOURCE_SWITCH").input(1)
            == core.node("VALIDATE_DIRECT_BUILDING_INSTANCES"), "V6 shell switch wiring failed")
    require(core.node("DETAIL_INSTANCE_POINTS").input(0)
            == core.node("PARSE_UNITY_INSTANCE_CATALOG"), "Detail parser wiring failed")
    require(core.node("DETAIL_INSTANCE_POINTS").input(1)
            == core.node("SELECT_ATTACHMENT_MODULES"), "Attachment-rule wiring failed")
    require(core.node("DETAIL_INSTANCE_POINTS").input(2)
            == core.node("SELECT_FACADE_MODULES"), "AC actual-wall input wiring failed")
    require(core.node("ATTACHMENT_SUPPORT_CANDIDATES").inputs()[:2] == (
            core.node("EMPTY_GEOMETRY"), core.node("SELECT_FACADE_MODULES")),
            "Reference support wiring failed")
    require(core.node("PLAN_CONTINUOUS_ATTACHMENTS").inputs()[:3] == (
            core.node("EMPTY_GEOMETRY"), core.node("ATTACHMENT_SUPPORT_CANDIDATES"),
            core.node("SELECT_FACADE_MODULES")), "Continuous attachment planning wiring failed")
    require(core.node("PLAN_TYPED_ROOF_PROPS").input(0)
            == core.node("PLAN_CONTINUOUS_ATTACHMENTS"), "Typed roof planning wiring failed")
    require(core.node("ASSEMBLE_CONTINUOUS_ATTACHMENTS").inputs()[:2] == (
            core.node("DETAIL_INSTANCE_POINTS"), core.node("PLAN_TYPED_ROOF_PROPS")),
            "Reference attachment assembly wiring failed")
    require(core.node("VALIDATE_REFERENCE_ATTACHMENTS").input(0)
            == core.node("ASSEMBLE_CONTINUOUS_ATTACHMENTS"),
            "Reference attachment validator wiring failed")
    require(core.node("ATTACHMENT_DIAGNOSTICS").input(0)
            == core.node("VALIDATE_REFERENCE_ATTACHMENTS"),
            "Reference attachment diagnostic wiring failed")
    require(core.node("PLAN_STYLE3_ATTACHMENTS").inputs() == (
            core.node("ATTACHMENT_DIAGNOSTICS"), core.node("SELECT_FACADE_MODULES")),
            "Style3 attachment planner wiring failed")
    require(core.node("VALIDATE_DIRECT_DETAIL_INSTANCES").input(0)
            == core.node("PLAN_STYLE3_ATTACHMENTS"), "Detail validator wiring failed")
    require(core.node("METADATA_ATTACHMENT_INPUTS").input(1)
            == core.node("PROJECT_REFERENCE_METADATA_INPUT")
            and core.node("PROJECT_REFERENCE_METADATA_INPUT").input(0)
            == core.node("ATTACHMENT_DIAGNOSTICS"),
            "Reference metadata wiring failed")
    require(core.node("DETAIL_MODULE_SOURCE_SWITCH").input(1)
            == core.node("VALIDATE_DIRECT_DETAIL_INSTANCES"), "Detail switch wiring failed")
    arcade_instances = core.node("BUILD_GROUND_ARCADE_PREFAB_INSTANCES")
    require(arcade_instances is not None and arcade_instances.inputs() == (
        core.node("DETAIL_MODULE_SOURCE_SWITCH"), core.node("PLAN_GROUND_ARCADE"),
        core.node("SELECT_FACADE_MODULES")), "Arcade Prefab wiring failed")
    require(core.node("OUT_DETAIL_INSTANCES").input(0) == arcade_instances,
            "Detail output wiring failed")
    empty = core.node("EMPTY_GEOMETRY")
    envelope = core.node("BUILD_SETBACK_ENVELOPE")
    for lod in (1, 2):
        require(core.node(f"BUILD_SETBACK_LOD{lod}") is None
                and node(asset, f"OUT_BUILDING_LOD{lod}").inputs() == (empty,),
                f"Retired visual LOD{lod} must remain an empty compatibility port")
    collision = core.node("MERGE_SETBACK_COLLISION")
    setback_collision = core.node("BUILD_SETBACK_COLLISION")
    require(node(asset, "OUT_BUILDING_COLLISION").input(0) == collision
            and set(collision.inputs()) == {core.node("BUILD_GROUND_ARCADE_COLLISION"), setback_collision}
            and setback_collision.input(0) == envelope,
            "Setback shell and independent arcade collision must meet at the native collision output")
    proxy = core.node("SELECT_SETBACK_PROXY")
    require(core.node("LOD0_MODULE_SOURCE_SWITCH").input(0) == proxy
            and proxy.inputs() == (core.node("NORMAL_LOD0"), envelope),
            "Setback proxy must select the authored shell only when a cut is active")
    require(node(asset, "OUT_GROUND_ARCADE_STRUCTURE").input(0) == empty and
            core.node("BUILD_GROUND_ARCADE_STRUCTURE") is None,
            "Arcade structure output is an empty compatibility socket")
    require(node(asset, "OUT_BUILDING_METADATA").input(0) == core.node("BUILD_METADATA"),
            "Metadata output must expose rule diagnostics")


def assert_internal(asset: hou.Node) -> dict[str, int]:
    asset.parm("module_source").set(0)
    value = geometry(asset)
    require(value.intrinsicValue("primitivecount") > 0, "Internal Proxy no longer emits geometry")
    require(all(math.isfinite(float(c)) for point in value.points() for c in point.position()),
            "Internal Proxy contains NaN/Inf")
    details = geometry(asset, "OUT_DETAIL_INSTANCES")
    require(not details.points() and not details.prims(),
            "Internal Proxy must not emit direct detail instances")
    return {"points": len(value.points()), "primitives": len(value.prims())}


def assert_full_envelope(asset: hou.Node) -> dict[str, Any]:
    configure(asset, STYLE_CATALOG)
    value = geometry(asset)
    require(len(geometry(asset, "OUT_BUILDING_PREVIEW").prims()) == 0,
            "Complete style must not emit missing cells")
    count = len(value.points())
    require(len(value.prims()) == 0 and count > 0, "Versionless shell output is empty")
    faces = {point.intAttribValue("face_index") for point in value.points()}
    require(faces == {0, 1, 2, 3, 4}, f"Full envelope missing faces: {faces}")
    require(sum(point.intAttribValue("is_building_entrance") for point in value.points()) == 1,
            "Full envelope must contain exactly one logical entrance")
    require(all(point.intAttribValue("face_index") == 0 for point in value.points()
                if point.intAttribValue("is_building_entrance")), "Entrance escaped front face")
    span_seed = 29 if any(point.intAttribValue("module_span") == 2 for point in value.points()) else None
    if span_seed is None:
        for candidate_seed in range(1, 65):
            configure(asset, STYLE_CATALOG, seed=candidate_seed)
            if any(point.intAttribValue("module_span") == 2
                   for point in geometry(asset).points()):
                span_seed = candidate_seed
                break
    require(span_seed is not None, "Two-cell solver was not reachable across deterministic seeds")
    configure(asset, STYLE_CATALOG)
    value = geometry(asset)
    require(all(tuple(round(float(c), 5) for c in point.attribValue("scale")) == (1.0, 1.0, 1.0)
                for point in value.points()), "Versionless payload emitted non-unit scale")
    require(all(abs(math.sqrt(sum(float(c) ** 2 for c in point.attribValue("orient"))) - 1) < .001
                for point in value.points()), "Versionless payload emitted non-unit orientation")
    roles = [point.stringAttribValue("module_role") for point in value.points()]
    require(roles.count("RoofSurface") == 30, "12x10 roof must contain 30 2x2 tiles")
    require(roles.count("Parapet") == 14 and roles.count("ParapetCorner") == 4,
            "12x10 parapet must contain 14 straight modules and four corners")
    roof_points = [point for point in value.points()
                   if point.stringAttribValue("module_role") == "RoofSurface"]
    require({round(point.position()[0], 3) for point in roof_points}
            == {-5.0, -3.0, -1.0, 1.0, 3.0, 5.0},
            "Roof X centers do not cover the full 12m footprint")
    require({round(point.position()[2], 3) for point in roof_points}
            == {-1.0, -3.0, -5.0, -7.0, -9.0},
            "Roof Z centers do not cover the full 10m footprint")
    roof_y = 13.0
    height_by_variant = {}
    for row in STYLE_CATALOG.splitlines():
        fields = row.split("|")
        if len(fields) == 18 and fields[0] == "M":
            height_by_variant[(ROLE_NAMES[int(fields[2])], fields[3])] = float(fields[8])
    for point in value.points():
        role = point.stringAttribValue("module_role")
        if role in ("RoofSurface", "Parapet", "ParapetCorner"):
            continue
        height = height_by_variant[(role, point.stringAttribValue("module_variant"))]
        require(point.position()[1] + height <= roof_y + .01,
                f"{role} exceeds roof plane at {point.position()}")
    first = signature(value)
    # Preserve the exact legacy signature when side/rear windows are disabled.
    # The new mask-enabled behavior is covered independently by assert_upper_windows.
    legacy_rows = catalog_module_rows(STYLE_CATALOG)
    for row in legacy_rows:
        if int(row[2]) == 4:
            row[10] = '3'
    configure(asset, 'STYLE|2|4|3\n' + '\n'.join('|'.join(row) for row in legacy_rows))
    legacy_geometry = hou.Geometry()
    legacy_geometry.merge(geometry(asset))
    legacy_geometry.deletePoints([p for p in legacy_geometry.points()
        if p.stringAttribValue('module_role') in ('Cornice', 'FacadeColumn', 'FloorBand')])
    # Arrangement intentionally changes positions. Preserve the original trim-isolation
    # behavior contract by comparing on/off output, rather than freezing old placement.
    asset.parm('architectural_trim_enabled').set(0)
    without_trim = geometry(asset).freeze()
    without_trim.deletePoints([p for p in without_trim.points()
        if p.stringAttribValue('module_role') in ('Cornice', 'FacadeColumn', 'FloorBand')])
    require(signature(legacy_geometry) == signature(without_trim),
            'Trim toggle changed non-trim instances')
    asset.parm('architectural_trim_enabled').set(1)
    configure(asset, STYLE_CATALOG)
    require(signature(geometry(asset)) == first, "Weighted selection is not deterministic")
    configure(asset, STYLE_CATALOG, seed=47)
    second = signature(geometry(asset))
    require(second != first, "Different seeds did not change variant distribution")
    configure(asset, STYLE_CATALOG, rear=0, roof=0)
    disabled = geometry(asset)
    require({point.intAttribValue("face_index") for point in disabled.points()
             if not point.stringAttribValue('module_role').startswith('Parapet')
             and point.stringAttribValue('module_role') != 'Cornice'} == {0, 1, 2},
            "Rear/roof switches must retain the automatic side facades")
    require(any(p.stringAttribValue('module_role').startswith('Parapet') for p in disabled.points()),
            'Roof switch incorrectly disabled the independent parapet')
    for output in ("OUT_BUILDING_LOD1", "OUT_BUILDING_LOD2", "OUT_BUILDING_COLLISION"):
        other = geometry(asset, output)
        require(not other.points() and not other.prims(), f"{output} is not empty")
    metadata = geometry(asset, "OUT_BUILDING_METADATA")
    require(metadata.findGlobalAttrib("streetbuilding_rule_report") is not None
            and metadata.findGlobalAttrib("streetbuilding_rule_source") is not None,
            "Metadata output is missing rule diagnostics")
    configure(asset, STYLE_CATALOG)
    with_parapet = len(geometry(asset).points())
    asset.parm("parapet_height").set(0)
    require(len(geometry(asset).points()) == with_parapet - 18,
            "parapet_height=0 must remove only the 18 roof-edge modules")
    return {"points": count, "faces": 5, "roof_tiles": 30,
            "parapet_straights": 14, "parapet_corners": 4,
            "unique_assets": len({point.stringAttribValue('unity_instance') for point in value.points()}),
            "sha256": first, "different_seed_sha256": second}


def assert_details(asset: hou.Node, contract: dict[str, Any]) -> dict[str, Any]:
    configure(asset, STYLE_CATALOG, density=1)
    for token in ATTACHMENT_TOKENS:
        asset.parm(f"{token}_density").set(1)
    shell = geometry(asset)
    shell_sha = signature(shell)
    value = geometry(asset, "OUT_DETAIL_INSTANCES")
    count = len(value.points())
    budget = int(contract["budgets"]["detail_instances_per_building"])
    require(0 < count <= budget, f"Detail point budget failed: {count}/{budget}")
    require(not value.prims(), "Detail output must contain instance points only")

    required = set(contract["required_attributes"])
    actual = {attribute.name() for attribute in value.pointAttribs()}
    require(not required - actual, f"Details missing attributes: {sorted(required - actual)}")
    roles = [point.stringAttribValue("module_role") for point in value.points()]
    expected_wall_roles = {"Awning", "Sign", "FireEscape", "ACUnit"}
    require(expected_wall_roles.issubset(set(roles)),
            f"Wall detail role coverage failed: {sorted(set(roles))}")
    require(roles.count("FireEscape") <= 1, "A building emitted multiple fire escapes")
    require(all(point.stringAttribValue("unity_instance").startswith((SOURCE_PREFIX, DETAIL_PREFIX))
                for point in value.points()), "Detail output contains an unapproved asset path")
    require(all(tuple(round(float(c), 5) for c in point.attribValue("scale")) == (1.0, 1.0, 1.0)
                for point in value.points()), "Detail output emitted non-unit scale")
    require(all(abs(math.sqrt(sum(float(c) ** 2 for c in point.attribValue("orient"))) - 1) < .001
                for point in value.points()), "Detail output emitted non-unit orientation")
    require(all(point.stringAttribValue("pcg_kind") == "streetbuilding_detail_instance"
                for point in value.points()), "Detail pcg_kind contract changed")
    wall_ac_variants = variants_for_role(STYLE_CATALOG, "ACUnit")

    width_cells, depth_cells = 6, 5
    entrance_cell = width_cells // 2
    for point in value.points():
        role = point.stringAttribValue("module_role")
        face = point.intAttribValue("face_index")
        floor = point.intAttribValue("floor_index")
        cell = point.intAttribValue("cell_index")
        if role in ("Awning", "Sign"):
            require(face in (0, 2) and 0 <= floor < 4
                    and (floor != 0 or face != 0 or cell != entrance_cell),
                    f"{role} overlaps the entrance or escaped its eligible frontage")
        elif role == "FireEscape":
            require(face == 3 and floor == 1,
                    "FireEscape must attach to the rear and start above ground")
        elif role == "ACUnit":
            require(face in (1, 2, 3) and floor >= 1,
                    "ACUnit must attach to an upper side/rear surface")
            assert_ac_support_plane(point, 12, 10, asset)
        elif role == "RoofProp":
            x_cell = cell % width_cells
            z_cell = cell // width_cells
            require(face == 4 and 1 <= x_cell <= width_cells - 2
                    and 1 <= z_cell <= depth_cells - 2,
                    "RoofProp escaped the one-cell roof safety margin")
            require(point.stringAttribValue("module_variant") not in wall_ac_variants,
                    "RoofProp must not reuse a wall AC asset filename")
            require(abs(point.position()[1] - 13.0) <= .01,
                    "RoofProp pivot must sit directly on roofY")

    detail_sha = signature(value)
    require(signature(geometry(asset, "OUT_DETAIL_INSTANCES")) == detail_sha,
            "Same-seed detail output is not deterministic")
    seen_roof_variants = set()
    for seed in range(1, 65):
        configure(asset, STYLE_CATALOG, seed=seed, density=1)
        for token in ATTACHMENT_TOKENS:
            asset.parm(f"{token}_density").set(1)
        for point in geometry(asset, "OUT_DETAIL_INSTANCES").points():
            if point.stringAttribValue("module_role") == "RoofProp":
                variant = point.stringAttribValue("module_variant")
                require(variant not in wall_ac_variants and abs(point.position()[1] - 13.0) <= .01,
                        f"Invalid roof detail {variant}")
                seen_roof_variants.add(variant)
    require(len(seen_roof_variants) >= 2,
            f"Roof detail seed coverage failed: {sorted(seen_roof_variants)}")

    configure(asset, STYLE_CATALOG, seed=47, density=1)
    for token in ATTACHMENT_TOKENS:
        asset.parm(f"{token}_density").set(1)
    different_seed_sha = signature(geometry(asset, "OUT_DETAIL_INSTANCES"))
    require(different_seed_sha != detail_sha, "Different seed did not change any detail")

    configure(asset, STYLE_CATALOG, density=1, attachments=0)
    require(not geometry(asset, "OUT_DETAIL_INSTANCES").points(),
            "attachments_enabled=false did not empty Detail output")
    require(signature(geometry(asset)) == shell_sha,
            "attachments_enabled=false changed the LOD0 shell")
    configure(asset, STYLE_CATALOG, density=0)
    require(not geometry(asset, "OUT_DETAIL_INSTANCES").points(),
            "attachment_global_density=0 did not empty Detail output")
    require(signature(geometry(asset)) == shell_sha,
            "attachment_global_density=0 changed the LOD0 shell")
    configure(asset, STYLE_CATALOG, density=1, module_source=0)
    require(not geometry(asset, "OUT_DETAIL_INSTANCES").points(),
            "Internal module source emitted direct detail instances")

    return {"points": count, "roles": sorted(set(roles)), "budget": budget,
            "roof_prop_variants": sorted(seen_roof_variants),
            "sha256": detail_sha, "different_seed_sha256": different_seed_sha,
            "toggle_isolated_from_lod0": True}


def assert_l_shape(asset: hou.Node) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for side, label in ((0, "rear_left"), (1, "rear_right")):
        configure(asset, STYLE_CATALOG, density=1, shape=1, notch_width=4, notch_depth=4,
                  notch_side=side)
        for token in ATTACHMENT_TOKENS:
            asset.parm(f"{token}_density").set(1)
        value = geometry(asset)
        roles = [point.stringAttribValue("module_role") for point in value.points()]
        require(len(value.points()) > 0, f"{label} L output is empty")
        require(roles.count("RoofSurface") == 26,
                f"{label} L must remove exactly four roof tiles")
        require(roles.count("Parapet") == 10
                and roles.count("ParapetCorner") == 5
                and roles.count("ParapetConcaveCorner") == 1,
                f"{label} L parapet topology is incomplete")
        corner_points = [point for point in value.points()
                         if point.stringAttribValue("module_role") in
                         ("ParapetCorner", "ParapetConcaveCorner")]
        by_cell = {point.intAttribValue("cell_index"): point for point in corner_points}
        require(set(by_cell) == set(range(6)),
                f"{label} corner serials changed: {sorted(by_cell)}")
        expected_roles = ["ParapetCorner"] * 6
        expected_roles[4 if side == 0 else 3] = "ParapetConcaveCorner"
        expected_yaws = ([0, -90, -180, 90, -180, 90]
                         if side == 0 else [0, -90, -180, -90, -180, 90])
        for cell in range(6):
            point = by_cell[cell]
            require(point.stringAttribValue("module_role") == expected_roles[cell],
                    f"{label} corner {cell} has the wrong convex/concave role")
            require(quaternion_matches(point.attribValue("orient"), expected_yaws[cell]),
                    f"{label} corner {cell} has the wrong orientation")
        convex_paths = {point.stringAttribValue("unity_instance") for point in corner_points
                        if point.stringAttribValue("module_role") == "ParapetCorner"}
        concave_paths = {point.stringAttribValue("unity_instance") for point in corner_points
                         if point.stringAttribValue("module_role") == "ParapetConcaveCorner"}
        require(not convex_paths.intersection(concave_paths),
                f"{label} convex and concave corners share an asset")
        for point in value.points():
            if point.stringAttribValue("module_role") != "RoofSurface":
                continue
            unity_x = -float(point.position()[0])
            z = float(point.position()[2])
            in_notch = z < -6.0 and (unity_x < -2.0 if side == 0 else unity_x > 2.0)
            require(not in_notch, f"{label} roof tile entered the notch")
        first = signature(value)
        require(signature(geometry(asset)) == first,
                f"{label} same-seed selection is not deterministic")
        details_value = geometry(asset, "OUT_DETAIL_INSTANCES")
        ac_points = [point for point in details_value.points()
                     if point.stringAttribValue("module_role") == "ACUnit"]
        require(ac_points, f"{label} did not exercise AC placement")
        for point in ac_points:
            assert_ac_support_plane(point, 12, 10, asset)
            if point.stringAttribValue('surface_role') in ('notch_inner', 'notch_rear'):
                # Concave runs have their own local cells; validate full footprints
                # through the independent spatial oracle, not outer-envelope cells.
                from validate_streetbuilding_ac_notches import assert_notch_support
                assert_notch_support(asset)
                continue
            face = point.intAttribValue("face_index")
            cell = point.intAttribValue("cell_index")
            unity_x = -float(point.position()[0])
            if side == 0 and face == 1:
                require(cell >= 2, "Rear-left AC entered removed left-side cells")
            if side == 1 and face == 2:
                require(cell < 3, "Rear-right AC entered removed right-side cells")
            if face == 3:
                in_notch = unity_x < -2.0 if side == 0 else unity_x > 2.0
                require(not in_notch, f"{label} rear AC entered the notch")
        results[label] = {"points": len(value.points()), "roof_tiles": 26,
                          "parapet_straights": 10, "convex_corners": 5,
                          "concave_corners": 1, "ac_units": len(ac_points),
                          "corner_assets_distinct": True, "sha256": first}

    configure(asset, STYLE_CATALOG, shape=1, notch_width=12, notch_depth=4)
    rejected = False
    try:
        target = node(asset, "OUT_BUILDING_LOD0")
        target.cook(force=True)
        rejected = bool(target.errors())
    except hou.OperationFailed:
        rejected = True
    require(rejected, "L shape accepted a notch that leaves no module cell")
    results["invalid_notch"] = "rejected"
    return results


def assert_half_bay_parapet(asset: hou.Node) -> dict[str, Any]:
    """Verify compact parapets against the exposed edges of occupied roof cells."""
    test = asset.parent().createNode(ASSET_TYPE, "VERIFY_HALF_BAY_PARAPET")
    marker = "\nR|1|half_bay_parapet"
    edge_directions = {(1, 0): 0, (0, 1): -90, (-1, 0): -180, (0, -1): 90}
    width, depth, cell = 6, 5, 2
    results = {}

    def edge(doubled_x, doubled_z):
        # Work on a half-cell lattice before converting from Unity to Houdini.
        return (width * cell / 2 - doubled_x * cell / 2, -doubled_z * cell / 2)

    def expected_outline(notch):
        occupied = {(x, z) for x in range(width) for z in range(depth)}
        if notch is not None:
            notch_x = range(2) if notch in (0, 2) else range(width - 2, width)
            notch_z = depth - 1 if notch in (0, 1) else 0
            occupied.difference_update((x, notch_z) for x in notch_x)
        incoming, outgoing = {}, {}
        for x, z in occupied:
            for neighbor, a, b in (
                ((x, z - 1), (x, z), (x + 1, z)),
                ((x + 1, z), (x + 1, z), (x + 1, z + 1)),
                ((x, z + 1), (x + 1, z + 1), (x, z + 1)),
                ((x - 1, z), (x, z + 1), (x, z)),
            ):
                if neighbor in occupied:
                    continue
                heading = (b[0] - a[0], b[1] - a[1])
                outgoing[a], incoming[b] = heading, heading

        corners, legacy, half_bay = {}, {}, {}
        for a, heading in outgoing.items():
            x, z = a
            dx, dz = heading
            px, pz = incoming[a]
            yaw = edge_directions[heading]
            if (px, pz) == heading:
                half_bay[edge(2 * x, 2 * z)] = ("Parapet", yaw)
                if outgoing[x + dx, z + dz] == heading:
                    legacy[edge(2 * x + dx, 2 * z + dz)] = ("Parapet", yaw)
            else:
                role = "ParapetCorner" if px * dz - pz * dx > 0 else "ParapetConcaveCorner"
                corners[edge(2 * x, 2 * z)] = (role, yaw)
        return corners, legacy, half_bay, occupied

    def role(point):
        return point.stringAttribValue("module_role")

    def verify_edges(output, expected, label):
        found = set()
        for point in output.points():
            if not role(point).startswith("Parapet"):
                continue
            x, y, z = point.position()
            key = (round(x, 4), round(z, 4))
            require(key not in found and key in expected, f"{label} unexpected/duplicate edge {key}")
            found.add(key)
            expected_role, yaw = expected[key]
            require(role(point) == expected_role and quaternion_matches(point.attribValue("orient"), yaw),
                    f"{label} {key} expected {expected_role}, yaw {yaw}")
            require(abs(y - 10) <= 1e-4 and tuple(point.attribValue("scale")) == (1, 1, 1),
                    f"{label} {key} changed roof elevation or module scale")
        require(found == expected.keys(), f"{label} missing edge points: {expected.keys() - found}")

    def stable_records(output):
        names = sorted(attribute.name() for attribute in output.pointAttribs())
        return [tuple(point.attribValue(name) for name in names)
                for point in output.points() if role(point) != "Parapet"]

    def straight_selections(output):
        return {(point.intAttribValue("face_index"), point.intAttribValue("cell_index")):
                (point.intAttribValue("selection_seed"), point.stringAttribValue("module_variant"),
                 point.stringAttribValue("unity_instance"), point.stringAttribValue("name"))
                for point in output.points() if role(point) == "Parapet"}

    try:
        require(not test.isEditable(), "Half-bay fixture must exercise a fresh locked asset")
        for notch, label in ((None, "rectangle"), (0, "rear_left"), (1, "rear_right"),
                             (2, "front_left"), (3, "front_right")):
            configure(test, STYLE_CATALOG, width=width * cell, depth=depth * cell, floors=3,
                      shape=int(notch is not None), notch_width=4, notch_depth=2,
                      notch_side=notch if notch is not None else 0, attachments=0)
            test.parm("parapet_enabled").set(1)
            corners, full_runs, half_runs, occupied = expected_outline(notch)
            full = geometry(test)
            verify_edges(full, corners | full_runs, f"{label} legacy")
            full_sha = signature(full)
            full_stable = stable_records(full)
            full_selection = straight_selections(full)
            test.parm("unity_style_catalog").set(STYLE_CATALOG + marker)
            half = geometry(test)
            verify_edges(half, corners | half_runs, f"{label} half-bay")
            require(stable_records(half) == full_stable, f"{label} opt-in changed non-straight output")
            half_selection = straight_selections(half)
            require(all(half_selection.get(key) == value for key, value in full_selection.items()),
                    f"{label} opt-in changed an existing straight selection")
            require(sum(role(point) == "RoofSurface" for point in half.points()) == len(occupied),
                    f"{label} opt-in changed roof footprint tile count")
            half_sha = signature(half)
            require(signature(geometry(test)) == half_sha, f"{label} opt-in did not replay")

            test.parm("roof_enabled").set(0)
            roof_off = geometry(test)
            require(not any(role(point) == "RoofSurface" for point in roof_off.points()),
                    f"{label} roof surface survived roof disable")
            verify_edges(roof_off, corners | half_runs, f"{label} independent parapet")
            test.parm("parapet_enabled").set(0)
            verify_edges(geometry(test), {}, f"{label} parapet disabled")
            test.setParms(dict(roof_enabled=1, parapet_enabled=1, unity_style_catalog=STYLE_CATALOG))
            require(signature(geometry(test)) == full_sha, f"{label} removing opt-in changed legacy output")
            results[label] = {"corners": len(corners), "legacy_straights": len(full_runs),
                              "half_bay_straights": len(half_runs), "roof_cells": len(occupied),
                              "legacy_sha256": full_sha, "half_bay_sha256": half_sha}
        return results
    finally:
        test.destroy()


def semantic_counts(value: hou.Geometry, target: int, floor_one_based: int) -> dict[str, int]:
    result: dict[str, int] = {}
    for point in value.points():
        if (point.intAttribValue("facade_target") != target
                or point.intAttribValue("floor_1based") != floor_one_based):
            continue
        role = point.stringAttribValue("semantic_role")
        result[role] = result.get(role, 0) + 1
    return result


def assert_override_add_defaults(asset: hou.Node) -> dict[str, Any]:
    """A newly inserted UI multiparm must cook before any child is edited."""
    test = asset.parent().createNode(asset.type().name(), "VERIFY_FACADE_OVERRIDE_ADD")
    try:
        return _assert_override_add_defaults(test)
    finally:
        test.destroy()


def _assert_override_add_defaults(asset: hou.Node) -> dict[str, Any]:
    configure(asset, STYLE_CATALOG, attachments=0)
    asset.parm("style_rule_source").set(0)
    asset.parm("unified_ground_walls").set(1)
    asset.parm("facade_layout_mode").set(0)
    asset.parm("facade_overrides").set(0)

    def roles() -> list[tuple[int, int, int, str]]:
        value = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
        return sorted((p.intAttribValue("facade_target"),
                       p.intAttribValue("floor_1based"),
                       p.intAttribValue("cell_index"),
                       p.stringAttribValue("semantic_role")) for p in value.points())

    baseline = roles()
    asset.parm("facade_overrides").set(1)
    require(roles() == baseline, "Adding a default facade override changed the building")
    asset.parm("facade_overrides").set(2)
    require(roles() == baseline, "Adding a second default facade override changed the building")
    for name, value in {
        "facade_override_floor_start1": 3,
        "facade_override_floor_end1": 3,
        "facade_override_layout_mode1": 2,
        "facade_override_window_min1": 2,
        "facade_override_window_max1": 2,
    }.items():
        asset.parm(name).set(value)
    allocated = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
    require(semantic_counts(allocated, 0, 3).get("window", 0) == 2,
            "Third-floor window override was not applied")
    require(semantic_counts(allocated, 0, 1).get("entrance", 0) == 1,
            "Adding an override changed the single ground-floor entrance")
    asset.parm("facade_overrides").set(0)
    require(roles() == baseline, "Removing facade overrides did not restore the original layout")
    return {"default_adds": 2, "upper_windows": 2, "single_entrance": 1}


def generation_global(seed: int, mode: int = 2, corner: int = 1) -> str:
    return (f"SBR1\nG|12|10|0|4|4|0|4|{corner}|3|{mode}|2|.65|2|2|1|.6|1|1|1|{seed}")


def set_facade_override(asset: hou.Node, *, floor_from: int, floor_to: int,
                        mode: int, rhythm: int, entrance: tuple[int, int] = (0, 0),
                        shop_door: tuple[int, int] = (0, 0),
                        shopfront: tuple[int, int] = (0, 0),
                        window: tuple[int, int] = (0, 0),
                        blank: tuple[int, int] = (0, 0)) -> None:
    asset.parm("facade_overrides").set(1)
    values = {
        "facade_override_target1": 0,
        "facade_override_floor_start1": floor_from,
        "facade_override_floor_end1": floor_to,
        "facade_override_layout_mode1": mode,
        "facade_override_rhythm1": rhythm,
        "facade_override_entrance_min1": entrance[0],
        "facade_override_entrance_max1": entrance[1],
        "facade_override_shop_door_min1": shop_door[0],
        "facade_override_shop_door_max1": shop_door[1],
        "facade_override_shopfront_min1": shopfront[0],
        "facade_override_shopfront_max1": shopfront[1],
        "facade_override_window_min1": window[0],
        "facade_override_window_max1": window[1],
        "facade_override_blank_min1": blank[0],
        "facade_override_blank_max1": blank[1],
    }
    for name, value in values.items():
        asset.parm(name).set(value)


def set_attachment_overrides(asset: hou.Node, rows: list[tuple[int, float, int, int, int, int]]) -> None:
    asset.parm("attachment_overrides").set(len(rows))
    for index, (kind, density, maximum, mask, floor_from, floor_to) in enumerate(rows, 1):
        values = {
            f"attachment_override_kind{index}": kind,
            f"attachment_override_density{index}": density,
            f"attachment_override_max_count{index}": maximum,
            f"attachment_override_front{index}": 1 if mask & 1 else 0,
            f"attachment_override_secondary_front{index}": 1 if mask & 2 else 0,
            f"attachment_override_side{index}": 1 if mask & 4 else 0,
            f"attachment_override_rear{index}": 1 if mask & 8 else 0,
            f"attachment_override_floor_start{index}": floor_from,
            f"attachment_override_floor_end{index}": floor_to,
        }
        for name, value in values.items():
            asset.parm(name).set(value)


def make_external_input(name: str, points: list[tuple[float, float, float]], *,
                        closed: bool, payload: str = "") -> hou.Node:
    container = hou.node("/obj").createNode("geo", name)
    for child in container.children():
        child.destroy()
    source = container.createNode("python", "BUILD_CONTRACT_GEOMETRY")
    source.parm("python").set(
        "geo=hou.pwd().geometry()\n"
        f"coords={points!r}\n"
        "pts=[geo.createPoint() for _ in coords]\n"
        "for p,c in zip(pts,coords): p.setPosition(c)\n"
        "poly=geo.createPolygon()\n"
        "for p in pts: poly.addVertex(p)\n"
        f"poly.setIsClosed({closed!r})\n"
        "bid=geo.addAttrib(hou.attribType.Prim,'building_id',0)\n"
        "poly.setAttribValue(bid,77)\n"
        + ("rule=geo.addAttrib(hou.attribType.Prim,'streetbuilding_rule_payload','')\n"
           f"poly.setAttribValue(rule,{payload!r})\n" if payload else ""))
    source.setDisplayFlag(True); source.setRenderFlag(True)
    return container


def assert_generation_rules(asset: hou.Node, contract: dict[str, Any]) -> dict[str, Any]:
    configure(asset, STYLE_CATALOG, density=1)
    for token in ("awning", "sign", "fire_escape", "wall_ac", "roof_props"):
        asset.parm(f"{token}_density").set(1)

    parser = geometry(asset, "PARSE_UNITY_INSTANCE_CATALOG")
    require(int(parser.attribValue("catalog_module_rows")) > 0,
            "Versionless payload did not emit module rows")
    require(parser.findGlobalAttrib("catalog_schema") is None
            and parser.findGlobalAttrib("module_family") is None,
            "Removed schema/family metadata was emitted")

    asset.parm("variation_seed").set(29)
    asset.parm("facade_layout_mode").set(0)
    set_facade_override(asset, floor_from=1, floor_to=1, mode=2, rhythm=0,
                        entrance=(1, 1), shop_door=(1, 1), shopfront=(2, 2),
                        window=(0, 0), blank=(2, 2))
    allocated = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
    counts = semantic_counts(allocated, 0, 1)
    require(counts == {"entrance": 1, "shop_door": 1, "shopfront": 2, "blank": 2},
            f"Manual exact allocation failed: {counts}")
    selected = geometry(asset, "SELECT_FACADE_MODULES")
    require(selected.findPointAttrib("catalog_schema") is None
            and selected.findPointAttrib("module_family") is None,
            "Removed schema/family metadata reached module selection")
    require({point.intAttribValue("facade_target") for point in selected.points()} == {0, 2, 3},
            "Rectangle must expose front, side and rear targets without artificial frontage")

    set_facade_override(asset, floor_from=1, floor_to=1, mode=2, rhythm=0,
                        entrance=(2, 2), shop_door=(2, 2), shopfront=(4, 4),
                        window=(0, 0), blank=(3, 3))
    compressed = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
    report = str(compressed.attribValue("streetbuilding_rule_report"))
    require(int(compressed.attribValue("streetbuilding_rule_compressed")) == 1
            and "functional_priority" in report,
            "Functional-priority compression report is missing")
    compressed_counts = semantic_counts(compressed, 0, 1)
    require(compressed_counts.get("entrance", 0) >= 1
            and compressed_counts.get("shop_door", 0) >= 1,
            "Overflow compression discarded required functional doors")
    metadata = geometry(asset, "OUT_BUILDING_METADATA")
    require(int(metadata.attribValue("streetbuilding_rule_compressed")) == 1
            and "functional_priority" in str(metadata.attribValue("streetbuilding_rule_report")),
            "Compression diagnostics did not reach Metadata output")

    asset.parm("facade_layout_mode").set(0)
    set_facade_override(asset, floor_from=3, floor_to=3, mode=2, rhythm=1,
                        window=(2, 2))
    floor_value = geometry(asset, "ALLOCATE_FACADE_CAPACITY")
    require(semantic_counts(floor_value, 0, 3).get("window", 0) == 2,
            "Front third-floor sparse override did not resolve exactly two windows")

    asset.parm("facade_overrides").set(0)
    asset.parm("facade_layout_mode").set(1)
    asset.parm("variation_seed").set(41)
    for name, value in {
        "entrance_count_min": 0, "entrance_count_max": 1,
        "shop_door_count_min": 0, "shop_door_count_max": 1,
        "shopfront_count_min": 1, "shopfront_count_max": 4,
        "window_count_min": 1, "window_count_max": 5,
        "blank_count_min": 0, "blank_count_max": 3,
    }.items(): asset.parm(name).set(value)
    random_a = signature(geometry(asset, "SELECT_FACADE_MODULES"))
    random_b = signature(geometry(asset, "SELECT_FACADE_MODULES"))
    require(random_a == random_b, "Random Range is not deterministic for the same seed")
    asset.parm("variation_seed").set(47)
    random_c = signature(geometry(asset, "SELECT_FACADE_MODULES"))
    require(random_c != random_a, "Random Range did not react to a different seed")

    set_attachment_overrides(asset, [
        (0, 1, 8, 3, 1, 1), (1, 1, 8, 3, 1, 1), (2, 1, 4, 8, 2, 4),
        (3, 1, 16, 12, 2, 4), (4, 1, 8, 15, 1, 13),
    ])
    details = geometry(asset, "OUT_DETAIL_INSTANCES")
    roles = {point.stringAttribValue("module_role") for point in details.points()}
    require({"Awning", "Sign", "FireEscape", "ACUnit", "RoofProp"}.issubset(roles),
            f"Independent attachment groups are incomplete: {sorted(roles)}")
    require(len(details.points()) <= contract["budgets"]["detail_instances_per_building"],
            "Attachment groups exceeded the 64-instance budget")

    set_attachment_overrides(asset, [(3, 1, 16, 8, 3, 3)])
    restricted = geometry(asset, "OUT_DETAIL_INSTANCES")
    ac_points = [point for point in restricted.points()
                 if point.stringAttribValue("module_role") == "ACUnit"]
    require(ac_points and all(point.intAttribValue("face_index") == 3
                              and point.intAttribValue("floor_index") == 2
                              for point in ac_points),
            "Attachment facade/floor override escaped Rear floor 3")

    parcel = frontage = None
    try:
        parcel_payload = "SBR1\nG|16|10|0|4|4|0|4|0|3|0|0|.65|2|2|1|.6|1|1|1|73"
        parcel = make_external_input("VERIFY_VERSIONLESS_PARCEL",
            [(-8, 0, 0), (8, 0, 0), (8, 0, -10), (-8, 0, -10)],
            closed=True, payload=parcel_payload)
        frontage = make_external_input("VERIFY_VERSIONLESS_FRONTAGE",
            [(-8, 0, 0), (8, 0, 0)], closed=False)
        asset.setInput(0, parcel); asset.setInput(1, frontage)
        asset.parm("variation_seed").set(29)
        asset.parm("site_source").set(0)
        internal = geometry(asset, "PARSE_GENERATION_RULES")
        require(int(internal.attribValue("effective_seed")) == 29
                and str(internal.attribValue("rule_source")) == "hda",
                "Internal mode incorrectly consumed streetbuilding_rule_payload")
        asset.parm("site_source").set(1)
        resolved = geometry(asset, "PARSE_GENERATION_RULES")
        parcel_actual = {"width": float(resolved.attribValue("effective_width")),
                         "seed": int(resolved.attribValue("effective_seed")),
                         "source": str(resolved.attribValue("rule_source")),
                         "primitives": len(resolved.prims())}
        require(abs(parcel_actual["width"] - 16) <= 1e-6
                and parcel_actual["seed"] == 73
                and parcel_actual["source"] == "parcel",
                f"External parcel payload did not override HDA defaults: {parcel_actual}")
    finally:
        asset.setInput(0, None); asset.setInput(1, None)
        if parcel is not None: parcel.destroy()
        if frontage is not None: frontage.destroy()
        asset.parm("site_source").set(0)

    return {"payload_header": "STYLE", "manual_counts": counts,
            "compression_reported": True, "third_floor_windows": 2,
            "random_same_seed": random_a, "random_different_seed": random_c,
            "attachment_roles": sorted(roles), "internal_ignores_parcel": True,
            "external_parcel_priority": True}


def assert_dimension_contract() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for width, depth in ((10.0, 8.0), (12.0, 10.0), (16.0, 12.0)):
        instance = hou.node("/obj").createNode(ASSET_TYPE, f"VERIFY_{int(width)}_{int(depth)}")
        configure(instance, STYLE_CATALOG, width=width, depth=depth)
        result[f"{width}x{depth}"] = len(geometry(instance).points())
        instance.destroy()
    for width in (7.0, 11.0, 15.0):
        instance = hou.node("/obj").createNode(ASSET_TYPE, f"REJECT_{int(width)}")
        configure(instance, STYLE_CATALOG, width=width)
        failed = False
        try:
            target = node(instance, "OUT_BUILDING_LOD0")
            target.cook(force=True)
            failed = bool(target.errors())
        except hou.OperationFailed:
            failed = True
        require(failed, f"Invalid width {width}m was accepted")
        result[str(width)] = "rejected"
        instance.destroy()
    return result


def assert_layer_rules(asset: hou.Node) -> dict[str, Any]:
    """Independent behavior contracts for style defaults and floor ownership."""
    import copy
    def defaults():
        result = dict(groundUse=0, layoutMode=0, rhythm=0, shopfrontRatio=.65,
                      entranceMin=1, entranceMax=1, shopDoorMin=0, shopDoorMax=1,
                      shopfrontMin=1, shopfrontMax=4, windowMin=2, windowMax=8,
                      blankMin=0, blankMax=4, trimEnabled=True, roofEnabled=True,
                      attachmentsEnabled=True, parapetHeight=.6, density=1)
        for key in ('awning', 'sign', 'fireEscape', 'wallAC', 'roofProps'):
            result[key] = dict(enabled=True, density=1, maxCount=4, facades=15)
        return result
    rules = dict(version=1, ground=defaults(), upper=defaults(), roof=defaults())
    lines = [STYLE_CATALOG.splitlines()[0]]
    for fields in catalog_module_rows(STYLE_CATALOG):
        role = int(fields[2])
        mask = 1 if role in (0, 1, 2, 3, 14, 15) else 2 if role in (4, 5, 16, 17) else 4 if role in (9, 18, 19, 20, 21) else 3
        for band in (1, 2, 4):
            if mask & band:
                row = fields.copy(); row[11] = str(band); lines.append('|'.join(row))
    catalog = '\n'.join(lines)
    def setup(payload=catalog, floors=4, seed=31):
        configure(asset, payload, density=1)
        asset.parm('floor_count').set(floors)
        asset.parm('variation_seed').set(seed)
        asset.parm('style_rule_source').set(1)
        for layer in ('ground', 'upper', 'roof'):
            asset.parm('style_override_' + layer).set(0)
        asset.parm('unity_style_rules').set(json.dumps(rules, sort_keys=True))
    def records():
        return [(p.stringAttribValue('module_role'), p.intAttribValue('floor_index'),
                 p.stringAttribValue('unity_instance'), tuple(p.position()),
                 tuple(p.attribValue('orient'))) for p in geometry(asset, 'OUT_DETAIL_INSTANCES').points()]
    def apply_rules():
        asset.parm('unity_style_rules').set(json.dumps(rules, sort_keys=True))
    cases=0
    for floors in (1, 2, 4, 12):
        for seed in (1, 31, 97):
            setup(floors=floors, seed=seed)
            points=records()
            require(len(points)<=64, 'Layer rules exceeded final instance budget')
            require(all(floor==0 for role,floor,*_ in points if role in ('Awning','Sign')), 'Ground attachments leaked')
            require(all(0<floor<floors for role,floor,*_ in points if role in ('FireEscape','ACUnit')), 'Upper attachments leaked')
            require(all(floor==floors for role,floor,*_ in points if role=='RoofProp'), 'Roof attachment band leaked')
            require(points==records(), 'Layer style determinism failed')
            geometry(asset, 'OUT_BUILDING_LOD0')
            cases+=1
    # Same Prefab can be referenced again in Upper, independent of Ground.
    upper_rows=[]
    for row in catalog_module_rows(catalog):
        if int(row[2]) in (14,15):
            row[11]='2'; upper_rows.append('|'.join(row))
    setup(catalog+'\n'+'\n'.join(upper_rows))
    points=records()
    require(any(role=='Awning' and floor>0 for role,floor,*_ in points), 'Explicit upper awning did not generate')
    require(any(role=='Sign' and floor>0 for role,floor,*_ in points), 'Explicit upper sign did not generate')
    unaffected=points
    rules['ground']['density']=0; apply_rules()
    reduced=records()
    require(reduced==unaffected, 'Retired ground density still affects instances')
    rules['upper']['attachmentsEnabled']=False; apply_rules()
    require(records()==unaffected, 'Retired upper toggle still affects instances')
    rules['roof']['roofProps']['maxCount']=0; apply_rules()
    require(records()==unaffected, 'Retired roof limit still affects instances')
    asset.parm('attachments_enabled').set(0)
    require(not records(), 'Instance attachment toggle ignored')
    setup()
    rules['ground']['groundUse']=3; apply_rules()
    asset.parm('ground_floor_use').set(1)
    require(geometry(asset,'PARSE_GENERATION_RULES').intAttribValue('effective_ground_use')==1,
            'Instance ground use did not win')
    setup()
    asset.parm('massing_shape').set(1)
    rules['roof']['roofEnabled']=True; apply_rules()
    asset.parm('roof_enabled').set(0)
    require(not any(p.stringAttribValue('module_role') == 'RoofSurface'
                    for p in geometry(asset,'OUT_BUILDING_LOD0').points()), 'Disabled L roof still emitted roof modules')
    require(not any(p[0]=='RoofProp' for p in records()), 'Disabled L roof still emitted props')
    asset.parm('roof_enabled').set(1); asset.parm('parapet_height').set(0)
    require(not any(p.stringAttribValue('module_role').startswith('Parapet')
                    for p in geometry(asset,'OUT_BUILDING_LOD0').points()), 'L parapet zero still emitted edges')
    return {'status':'PASS','seed_floor_cases':cases,'upper_awning_sign':True,
            'independent_layers':True,'density_toggle_budget':True,'instance_override':True}


def assert_preview_normals_and_corners(asset: hou.Node) -> None:
    """Measure actual polygon normals and corner envelopes, independent of VEX text."""
    core = asset.node('StreetBuildingCore')
    preview = core.node('PREVIEW_MISSING_MODULES')
    preview.cook(force=True)
    require(not preview.errors() and not preview.warnings(), 'Preview cook diagnostics')
    slots = preview.inputs()[0].geometry().points()
    groups = {}
    for prim in preview.geometry().prims():
        groups.setdefault(prim.intAttribValue('preview_slot'), []).append(prim)
    for slot, faces in groups.items():
        point = slots[slot]
        role = point.stringAttribValue('module_role')
        corner = role in ('ParapetCorner', 'ParapetConcaveCorner')
        require(len(faces) == (60 if corner else 30), 'Missing corner must contain both wall arms')
        for start in range(0, len(faces), 30):
            arm = faces[start:start+30]
            positions = [v.point().position() for f in arm for v in f.vertices()]
            lo = hou.Vector3(tuple(min(p[i] for p in positions) for i in range(3)))
            hi = hou.Vector3(tuple(max(p[i] for p in positions) for i in range(3)))
            center = (lo + hi) * .5
            for face in arm:
                vertices = [v.point().position() for v in face.vertices()]
                face_center = sum(vertices, hou.Vector3()) / len(vertices)
                require(face.normal().dot(face_center-center) > 1e-5,
                        'Inward or degenerate preview normal: ' + role)
        if corner:
            inverse = hou.Quaternion(point.attribValue('orient')).inverse()
            positions = [inverse.rotate(v.point().position()-point.position())
                         for f in faces for v in f.vertices()]
            actual = [min(p[i] for p in positions) for i in (0,2)] + [max(p[i] for p in positions) for i in (0,2)]
            expected = [-2, -.08, .08, 2] if role == 'ParapetConcaveCorner' else [-2, -2, .08, .08]
            require(all(abs(a-b)<1e-4 for a,b in zip(actual,expected)),
                    'Parapet corner extends outside its two reserved cells: ' + str(actual))


def assert_partial_preview(asset: hou.Node) -> dict[str, Any]:
    """Empty/sparse catalogs are valid; generated placeholders never enter real instances."""
    configure(asset, "STYLE|2|4|3", attachments=0)
    asset.parm("style_rule_source").set(0)
    asset.parm("site_source_auto").set(1)
    core=asset.node("StreetBuildingCore")
    real=core.node("OUT_BUILDING_LOD0")
    preview=core.node("OUT_BUILDING_PREVIEW")
    real.cook(force=True); preview.cook(force=True)
    require(not real.errors() and not preview.errors(), "Empty catalog cook failed")
    require(len(real.geometry().points())==0, "Empty catalog emitted real instances")
    require(len(preview.geometry().prims())>0, "Empty catalog graybox is missing")
    metadata=geometry(asset,"OUT_BUILDING_METADATA")
    missing=metadata.intAttribValue("preview_missing_count")
    assert_preview_normals_and_corners(asset)
    corner_count = sum(p.intAttribValue('preview_missing') and p.stringAttribValue('module_role') in
                       ('ParapetCorner', 'ParapetConcaveCorner')
                       for p in core.node('PREVIEW_MISSING_MODULES').inputs()[0].geometry().points())
    require(missing>0 and len(preview.geometry().prims())==(missing+corner_count)*30,
            "Zero-instance diagnostics and merged cell faces disagree")
    summary=metadata.stringAttribValue("preview_missing_summary")
    require(sum(int(row.split('|')[2]) for row in summary.splitlines())==missing,
            "Grouped missing counts disagree")
    for attr in ("building_id","floor_index","face_index","cell_index","module_role","preview_slot"):
        require(preview.geometry().findPrimAttrib(attr) is not None, "Missing cell locator: "+attr)
    materials={p.stringAttribValue('unity_material') for p in preview.geometry().prims()}
    require(materials=={'Assets/PCG/Materials/SB_MissingCell.mat','Assets/PCG/Materials/SB_MissingCellEdge.mat'},
            "Cells must use their own face and border materials")
    require(asset.parmTemplateGroup().find("preview_missing_modules").isHidden(), "Legacy preview selector remains visible")
    for notch_side in (0, 1):
        asset.parm('massing_shape').set(1)
        asset.parm('l_notch_side').set(notch_side)
        assert_preview_normals_and_corners(asset)
    asset.parm('massing_shape').set(0)
    asset.parm('roof_enabled').set(0)
    preview.cook(force=True)
    require(not any(p.stringAttribValue('module_role') == 'RoofSurface'
                    for p in preview.geometry().prims()), "Disabled roof emitted missing cells")
    asset.parm('roof_enabled').set(1)
    asset.parm("preview_missing_modules").set(1)
    preview.cook(force=True)
    require(len(preview.geometry().prims())>0, "Legacy leave-empty must now show automatic cells")
    row=style_row(2, SOURCE_PREFIX+"Brick_Plain_4.fbx",height=4,floors=1,facades=1)
    asset.parm("unity_style_catalog").set("STYLE|2|4|3\n"+row)
    asset.parm("ground_floor_use").set(2)
    real.cook(force=True)
    points=real.geometry().points()
    require(len(points)>0, "Sparse ground module did not generate")
    require(all(p.stringAttribValue("module_role")=="GroundWall" and p.intAttribValue("floor_index")==0 for p in points), "Sparse catalog borrowed another floor/role")
    before=[tuple(p.position()) for p in points]
    asset.parm("preview_missing_modules").set(0)
    real.cook(force=True); preview.cook(force=True)
    require(before==[tuple(p.position()) for p in real.geometry().points()], "Preview display changed real instances")
    require(len(preview.geometry().prims())>0, "Sparse missing modules have no grayboxes")
    require(preview.geometry().intAttribValue("streetbuilding_preview_only")==1, "Preview output lacks Bake exclusion marker")
    # A connected empty input is invalid, not an implicit standalone fallback.
    site=asset.parent().createNode("geo", "VERIFY_PARTIAL_SITE")
    try:
        empty=site.createNode("null")
        asset.setInput(0,site)
        canonical=core.node("CANONICALIZE_PARCELS")
        try: canonical.cook(force=True)
        except hou.OperationFailed: pass
        require(bool(canonical.errors()), "Connected empty site silently fell back")
        grid=site.createNode("grid")
        grid.parm("rows").set(2); grid.parm("cols").set(2)
        grid.setDisplayFlag(True); grid.setRenderFlag(True)
        canonical.cook(force=True)
        require(not canonical.errors() and len(canonical.geometry().prims())==1,
                "Connected valid parcel was not consumed")
        line=site.createNode("line")
        line.setDisplayFlag(True); line.setRenderFlag(True)
        try: canonical.cook(force=True)
        except hou.OperationFailed: pass
        require(bool(canonical.errors()), "Invalid line site silently fell back")
        asset.setInput(0,None)
        canonical.cook(force=True)
        require(not canonical.errors(), "Disconnected standalone did not recover")
    finally:
        asset.setInput(0,None); site.destroy()
    return {"empty":True,"sparse_real_instances":len(before),"preview_isolated":True,"auto_site":True}


def assert_unified_ground(parent_asset: hou.Node) -> dict[str, Any]:
    asset = parent_asset.parent().createNode(ASSET_TYPE, 'VERIFY_UNIFIED_GROUND')
    try:
        rows = []
        for row in catalog_module_rows(STYLE_CATALOG):
            if int(row[2]) in (0, 1, 2, 3):
                row[11] = '1'
            rows.append('|'.join(row))
        payload = STYLE_CATALOG.splitlines()[0] + '\n' + '\n'.join(rows)
        configure(asset, payload, rhythm=0)
        asset.parm('unified_ground_walls').set(1)
        previous = -1
        variants = set()
        positions = []
        for seed in range(20):
            asset.parm('layout_seed').set(seed * 311 + 7)
            asset.parm('previous_entrance_cell').set(previous)
            geo = geometry(asset, 'SELECT_FACADE_MODULES')
            points = list(geo.points())
            entrances = [p for p in points if p.intAttribValue('is_building_entrance')]
            require(len(entrances) == 1, 'Unified entrance must be exactly one')
            entry = entrances[0]
            require(entry.intAttribValue('preview_missing') == 0, 'Unified entrance is a placeholder')
            current = entry.intAttribValue('cell_index')
            require(current != previous, 'Unified entrance repeats previous legal cell')
            previous = current
            positions.append(current)
            variants.add(entry.stringAttribValue('module_variant'))
            ground = [p for p in points if p.intAttribValue('floor_index') == 0]
            front = [p for p in ground if p.intAttribValue('facade_target') == 0]
            roles = {p.stringAttribValue('module_role') for p in front}
            require({'Entrance', 'GroundShop', 'GroundWall'} <= roles, 'Unified front omitted door/window/wall')
            for target in (2, 3):
                walls = [p for p in ground if p.intAttribValue('facade_target') == target and p.stringAttribValue('module_role') == 'GroundWall']
                require(walls and all(p.intAttribValue('preview_missing') == 0 for p in walls), 'Unified side/rear walls missing')
            signature = [(p.stringAttribValue('name'), tuple(p.position())) for p in points]
            same = geometry(asset, 'SELECT_FACADE_MODULES')
            require(signature == [(p.stringAttribValue('name'), tuple(p.position())) for p in same.points()], 'Locked layout is not deterministic')
            geometry(asset, 'OUT_BUILDING_LOD0')
        require(len(variants) > 1 and len(set(positions)) > 1, 'Entrance variants/positions do not vary')
        # Unity legacy instances can retain random-range/manual rules instead of style defaults.
        for mode in (1, 2):
            asset.parm('facade_layout_mode').set(mode)
            asset.parm('entrance_count_min').set(1)
            asset.parm('entrance_count_max').set(1)
            previous = -1
            for seed in range(20):
                asset.parm('layout_seed').set(30000 + seed * 137)
                asset.parm('previous_entrance_cell').set(previous)
                geo = geometry(asset, 'OUT_BUILDING_LOD0')
                entries = [p for p in geo.points() if p.intAttribValue('is_building_entrance')]
                require(len(entries) == 1, 'Legacy rule mode lost unique entrance')
                cell = entries[0].intAttribValue('cell_index')
                require(cell != previous, 'Legacy rule mode repeats previous entrance')
                previous = cell
        asset.parm('facade_layout_mode').set(0)
        # A two-cell entrance must occupy real adjacent cells without swallowing walls/windows.
        wide = []
        for row in catalog_module_rows(payload):
            if int(row[2]) == 3: row[5] = '2'
            wide.append('|'.join(row))
        asset.parm('unity_style_catalog').set('STYLE|2|4|3\n' + '\n'.join(wide))
        geo = geometry(asset, 'SELECT_FACADE_MODULES')
        entrances = [p for p in geo.points() if p.intAttribValue('is_building_entrance')]
        require(len(entrances) == 1 and entrances[0].intAttribValue('module_span') == 2, 'Wide entrance span lost')
        front = [p for p in geo.points() if p.intAttribValue('floor_index') == 0 and p.intAttribValue('facade_target') == 0 and p.stringAttribValue('module_role') in ('GroundWall', 'GroundShop', 'GroundShopDoor', 'Entrance')]
        occupied = []
        for p in front: occupied.extend(range(p.intAttribValue('cell_index'), p.intAttribValue('cell_index') + p.intAttribValue('module_span')))
        require(sorted(occupied) == list(range(6)), 'Unified spans overlap or leave holes')
        asset.parm('unity_style_catalog').set('STYLE|2|4|3\n' + '\n'.join(row for row in wide if row.split('|')[2] != '3'))
        failed = False
        try:
            target = node(asset, 'SELECT_FACADE_MODULES')
            target.cook(force=True)
            failed = bool(target.errors())
        except hou.OperationFailed:
            failed = True
        require(failed, 'Missing entrance was accepted')
        return dict(cases=20, positions=positions, entrance_variants=len(variants), wide_entrance=True, missing_entrance='rejected')
    finally:
        asset.destroy()


def assert_upper_wall_fallback(parent_asset: hou.Node) -> dict[str, Any]:
    asset = parent_asset.parent().createNode(ASSET_TYPE, 'VERIFY_UPPER_WALLS')
    try:
        rows = [r for r in catalog_module_rows(STYLE_CATALOG) if int(r[2]) not in (10, 11)]
        for r in rows:
            if int(r[2]) == 5:
                r[10], r[11] = '15', '2'
        def check(mask):
            for r in rows:
                if int(r[2]) == 5: r[10] = str(mask)
            configure(asset, 'STYLE|2|4|3\n' + '\n'.join('|'.join(r) for r in rows))
            points = list(geometry(asset, 'SELECT_FACADE_MODULES').points())
            for target in (2, 3):
                walls = [p for p in points if p.intAttribValue('floor_index') > 0
                         and p.intAttribValue('facade_target') == target
                         and p.stringAttribValue('module_role') in ('SideWall', 'RearWall', 'MiddleBlank')]
                require(walls, 'Upper side/rear output absent')
                allowed = bool(mask & (1 << target))
                require(all((p.intAttribValue('preview_missing') == 0) == allowed for p in walls),
                        'Upper wall direction filtering/fallback failed')
                if allowed:
                    require(all(p.stringAttribValue('module_role') == 'MiddleBlank' for p in walls),
                            'Upper fallback used wrong floor role')
        check(15)
        check(4)
        check(3)
        return dict(all_faces=True, side_only=True, front_only_excluded=True)
    finally:
        asset.destroy()


def assert_upper_windows(parent_asset: hou.Node) -> dict[str, Any]:
    """Reproduce ignored facade masks and reject cross-run window footprints."""
    asset = parent_asset.parent().createNode(ASSET_TYPE, 'VERIFY_UPPER_WINDOWS')
    cases = 0
    try:
        for shape in (0, 1):
            for target in (2, 3):
                for mask, width, walls in ((3, 1, True), (4, 1, True), (8, 1, True),
                                            (12, 1, True), (15, 2, True), (15, 2, False)):
                    rows = [r for r in catalog_module_rows(STYLE_CATALOG) if int(r[2]) != 4
                            and (walls or int(r[2]) not in (5, 10, 11))]
                    path = SOURCE_PREFIX + ('Brick_Window_CurvedDouble.fbx' if width == 2
                                            else 'Brick_Window_Trim_Single.fbx')
                    catalog = 'STYLE|2|4|3\n' + '\n'.join('|'.join(r) for r in rows)
                    catalog += '\n' + style_row(4, path, width=width, facades=mask, floors=2)
                    configure(asset, catalog, shape=shape, attachments=0)
                    set_facade_override(asset, floor_from=2, floor_to=4, mode=2,
                                        rhythm=1, window=(64, 64))
                    asset.parm('facade_override_target1').set(target)
                    source = geometry(asset, 'ALLOCATE_FACADE_CAPACITY').freeze()
                    output = geometry(asset, 'SELECT_FACADE_MODULES').freeze()
                    eligible = [p for p in source.points() if p.intAttribValue('floor_index') > 0
                                and p.intAttribValue('facade_target') == target]
                    emitted = [p for p in output.points() if p.intAttribValue('floor_index') > 0
                               and p.intAttribValue('facade_target') == target
                               and p.stringAttribValue('semantic_role') in ('window', 'blank')]
                    require(eligible and emitted, 'Upper-window fixture has no facade cells')
                    occupied = set()
                    windows = 0
                    for p in emitted:
                        cell, floor = p.intAttribValue('cell_index'), p.intAttribValue('floor_index')
                        first = next(q for q in eligible if q.intAttribValue('cell_index') == cell
                                     and q.intAttribValue('floor_index') == floor)
                        span = p.intAttribValue('module_span')
                        role = p.stringAttribValue('module_role')
                        if role == 'MiddleWindow':
                            windows += 1
                            require(mask & (1 << target), 'Disabled side/rear window was emitted')
                            require(span == width and not p.intAttribValue('preview_missing'),
                                    'Window span or instance path was lost')
                        origin = hou.Vector3(first.attribValue('placement_origin'))
                        right = hou.Vector3(first.attribValue('placement_right'))
                        run_cell = first.intAttribValue('run_local_cell')
                        require(run_cell + span <= first.intAttribValue('run_cell_count'),
                                'Window crosses the end of its wall run')
                        for offset in range(span):
                            candidates = [q for q in eligible
                                          if q.intAttribValue('floor_index') == floor
                                          and q.intAttribValue('face_index') == first.intAttribValue('face_index')
                                          and q.intAttribValue('run_local_cell') == run_cell + offset
                                          and q.attribValue('placement_origin') == first.attribValue('placement_origin')
                                          and q.attribValue('placement_right') == first.attribValue('placement_right')]
                            require(len(candidates) == 1, 'Window crossed a corner or disconnected wall run')
                            q = candidates[0]
                            require(q.stringAttribValue('semantic_role') == first.stringAttribValue('semantic_role'),
                                    'Window consumed a blank cell')
                            key = (floor, q.intAttribValue('cell_index'))
                            require(key not in occupied, 'Two modules occupy the same facade cell')
                            occupied.add(key)
                        expected = origin + right * (first.floatAttribValue('local_u') + (span - 1))
                        expected[1] = 4 + (floor - 1) * 3
                        expected[0] = -expected[0]
                        require((p.position() - expected).length() < .001, 'Window pivot is not centered on its span')
                        if role != 'MiddleWindow':
                            require(bool(p.intAttribValue('preview_missing')) == (not walls),
                                    'Missing window broke wall fallback/preview isolation')
                    require(len(occupied) == len(eligible), 'Facade cells were lost during span consumption')
                    require((windows > 0) == bool(mask & (1 << target)),
                            'Allowed side/rear windows were ignored in favor of walls')
                    if width == 1 and mask & (1 << target):
                        require(windows == len(eligible), 'Single-cell windows did not honor all window semantics')
                    require(signature(output) == signature(geometry(asset, 'SELECT_FACADE_MODULES')),
                            'Upper side/rear windows are nondeterministic')
                    geometry(asset)  # final instance validation, including no Cook diagnostics
                    cases += 1
        return {'cases': cases, 'facade_masks': True, 'continuous_spans': True,
                'wall_and_preview_fallback': True, 'deterministic': True}
    finally:
        asset.destroy()


def assert_ac_wall_records(asset: hou.Node, host_name: str = 'SELECT_FACADE_MODULES') -> int:
    """Independent oracle: each AC footprint must be covered by final solid walls."""
    hosts = geometry(asset, host_name).freeze()
    details = geometry(asset, 'OUT_DETAIL_INSTANCES').freeze()
    ac = [p for p in details.points() if p.stringAttribValue('module_role') == 'ACUnit']
    from validate_streetbuilding_ac_notches import assert_notch_support
    notch_count = assert_notch_support(asset, host_name)
    ac = [p for p in ac if p.stringAttribValue('surface_role') not in ('notch_inner', 'notch_rear')]
    catalog = catalog_module_rows(asset.parm('unity_style_catalog').evalAsString())
    cw = float(asset.parm('unity_style_catalog').evalAsString().splitlines()[0].split('|')[1])
    occupied = set()
    for p in ac:
        face, floor, cell = (p.intAttribValue(k) for k in ('face_index', 'floor_index', 'cell_index'))
        building = p.intAttribValue('building_id')
        require(face in (1, 2, 3) and floor > 0, 'AC escaped an upper side/rear facade')
        row = next(r for r in catalog if int(r[2]) == 17 and r[4] == p.stringAttribValue('unity_instance'))
        span = int(row[5])
        require(p.intAttribValue('module_span') == span, 'AC metadata lost declared width span')
        matching = [h for h in hosts.points() if h.intAttribValue('building_id') == building
                    and h.intAttribValue('face_index') == face and h.intAttribValue('floor_index') == floor]
        width, depth = asset.parm('building_width').eval(), asset.parm('building_depth').eval()
        def interval(h):
            x, _, z = h.position()
            plane_error = abs(x-width*.5) if face == 1 else abs(x+width*.5) if face == 2 else abs(z+depth)
            if plane_error > .001: return (-1000., -1000.)
            u = z+depth if face == 1 else -z if face == 2 else x+width*.5
            half_width = h.intAttribValue('module_span')*cw*.5
            return (u-half_width, u+half_width)
        for c in range(cell, cell + span):
            covering = [h for h in matching if interval(h)[0] <= c*cw+.001
                        and interval(h)[1] >= (c+1)*cw-.001]
            require(any(h.stringAttribValue('module_role') in ('MiddleBlank', 'SideWall', 'RearWall')
                        and not h.intAttribValue('preview_missing') and h.stringAttribValue('unity_instance')
                        and h.intAttribValue('facade_target') in (2, 3) for h in covering),
                    f'AC has no actual solid wall support: face={face}, floor={floor}, cell={c}')
            require(not any(h.stringAttribValue('module_role') in
                            ('MiddleWindow', 'GroundShop', 'GroundShopDoor', 'Entrance') for h in covering),
                    f'AC overlaps an opening: face={face}, floor={floor}, cell={c}')
            key = (building, face, floor, c)
            require(key not in occupied, 'AC footprints overlap each other')
            occupied.add(key)
        assert_ac_support_plane(p, width, depth)
        expected_u = (cell + span * .5) * cw
        actual_u = p.position()[2] + depth if face == 1 else -p.position()[2] if face == 2 else p.position()[0] + width * .5
        require(abs(actual_u - expected_u) < .001, 'AC pivot is not centered within its supported footprint')
    return len(ac) + notch_count


def assert_ac_solid_walls(parent_asset: hou.Node) -> dict[str, Any]:
    """Regression for AC on windows, missing walls, and multi-cell footprints."""
    asset = parent_asset.parent().createNode(ASSET_TYPE, 'VERIFY_AC_SOLID_WALLS')
    cases = total = 0
    def setup(*, shape=0, seed=29, window_count=2, window_span=1, ac_span=1,
              walls=True, floors=4, cell_width=2):
        rows = [r for r in catalog_module_rows(STYLE_CATALOG) if int(r[2]) not in (4, 17)
                and (walls or int(r[2]) not in (5, 10, 11))]
        catalog = f'STYLE|{cell_width}|4|3\n' + '\n'.join('|'.join(r) for r in rows)
        catalog += '\n' + style_row(4, SOURCE_PREFIX+'Brick_Window_Trim_Single.fbx', width=window_span, floors=2)
        catalog += '\n' + style_row(17, DETAIL_PREFIX+'PF_AC_WallFixture.prefab', width=ac_span, height=.6, facades=12, floors=2)
        configure(asset, catalog, shape=shape, seed=seed, density=1, floors=floors,
                  width=6*cell_width, depth=5*cell_width, notch_width=2*cell_width, notch_depth=2*cell_width)
        asset.parm('style_rule_source').set(0)
        asset.parm('attachment_overrides').set(0)
        for token in ATTACHMENT_TOKENS:
            asset.parm(token+'_density').set(1 if token == 'wall_ac' else 0)
        asset.parm('wall_ac_max_count').set(64)
        set_facade_override(asset, floor_from=2, floor_to=12, mode=2, rhythm=1,
                            window=(window_count, window_count), blank=(0, 64))
        values = {p.name()[:-1]: p.eval() for p in asset.parms()
                  if p.name().startswith('facade_override_') and p.name().endswith('1')}
        asset.parm('facade_overrides').set(2)
        for i, target in ((1, 2), (2, 3)):
            for key, value in values.items(): asset.parm(key+str(i)).set(value)
            asset.parm('facade_override_target'+str(i)).set(target)
    try:
        for shape in (0, 1):
            for window_span in (1, 2):
                for ac_span in (1, 2, 3):
                    for seed in (1, 29, 97):
                        setup(shape=shape, window_span=window_span, ac_span=ac_span, seed=seed)
                        count = assert_ac_wall_records(asset)
                        total += count; cases += 1
                        before = signature(geometry(asset, 'OUT_DETAIL_INSTANCES'))
                        require(before == signature(geometry(asset, 'OUT_DETAIL_INSTANCES')), 'AC wall selection is not deterministic')
        require(total > 0, 'Mixed-wall fixtures did not exercise AC generation')
        for options in (dict(window_count=64), dict(window_count=0, walls=False), dict(floors=1),
                        dict(window_count=0, ac_span=7)):
            setup(**options)
            require(assert_ac_wall_records(asset) == 0, f'AC generated without usable wall capacity: {options}')
            cases += 1
        setup(window_count=0)
        shell = signature(geometry(asset))
        require(assert_ac_wall_records(asset) > 0, 'Solid wall fixture emitted no AC')
        for toggle in ('attachments_enabled', 'attachment_global_density', 'wall_ac_density', 'wall_ac_max_count'):
            p = asset.parm(toggle); old = p.eval(); p.set(0)
            require(assert_ac_wall_records(asset) == 0, 'AC ignored '+toggle)
            require(signature(geometry(asset)) == shell, 'AC toggle changed the wall/window layout')
            p.set(old); cases += 1
        set_attachment_overrides(asset, [(3, 1, 2, 8, 3, 3)])
        require(0 < assert_ac_wall_records(asset) <= 2, 'AC rear/floor/max fixture failed')
        for p in geometry(asset, 'OUT_DETAIL_INSTANCES').points():
            require(p.intAttribValue('face_index') == 3 and p.intAttribValue('floor_index') == 2,
                    'AC ignored facade/floor override')
        cases += 1
        setup(window_count=0, shape=1)
        asset.parm('l_notch_side').set(1)
        require(assert_ac_wall_records(asset) > 0, 'Corner L fixture emitted no AC')
        require(all(p.stringAttribValue('surface_role') != 'secondary_front' for p in geometry(asset, 'OUT_DETAIL_INSTANCES').points() if p.stringAttribValue('module_role') == 'ACUnit'),
                'AC appeared on a natural secondary frontage')
        cases += 1
        # Contract fixture models a single three-cell wall module. Production
        # wall selection is untouched; this probes the consumer's span interface.
        setup(window_count=0, ac_span=2)
        asset.allowEditingOfContents()
        core = asset.node('StreetBuildingCore')
        fixture = core.createNode('attribwrangle', 'TEST_MULTICELL_WALL')
        fixture.parm('class').set(0)
        fixture.setInput(0, core.node('SELECT_FACADE_MODULES'))
        fixture.parm('snippet').set('''
int kept=0;
for(int p=npoints(0)-1;p>=0;p--) {
    if(!kept && point(0,"face_index",p)==1 && point(0,"floor_index",p)==1
        && point(0,"module_role",p)=="SideWall") {
        setpointattrib(0,"module_span",p,3,"set");
        vector pos=point(0,"P",p);pos.z=-5;setpointattrib(0,"P",p,pos,"set");kept=1;
    } else removepoint(0,p);
}
''')
        core.node('DETAIL_INSTANCE_POINTS').setInput(2, fixture)
        require(assert_ac_wall_records(asset, fixture.name()) == 1, 'Multi-cell wall host was not expanded correctly')
        cases += 1
        return dict(cases=cases, checked_instances=total, actual_walls=True, no_windows=True,
                    missing_walls_rejected=True, continuous_spans=True, deterministic=True)
    finally:
        asset.destroy()


def assert_roof_trim(asset: hou.Node) -> dict[str, Any]:
    """Exercise actual outputs, independent of patch text and historical builders."""
    test = asset.parent().createNode(ASSET_TYPE, 'VERIFY_ROOF_TRIM')
    cases = 0
    trim_roles = {'Cornice', 'FloorBand', 'FacadeColumn'}
    try:
        require(test.parm('parapet_enabled') is not None, 'Independent parapet toggle is missing')
        require('roof_enabled' not in str(test.parmTemplateGroup().find('parapet_height').conditionals()),
                'Parapet height must remain accessible when the roof is disabled')
        for shape in (0, 1):
            for catalog in (STYLE_CATALOG, 'STYLE|2|4|3'):
                configure(test, catalog, shape=shape)
                test.parm('preview_missing_modules').set(1)
                for roof in (0, 1):
                    for parapet in (0, 1):
                        for height in (0, .6):
                            for trim in (0, 1):
                                test.setParms(dict(roof_enabled=roof, parapet_enabled=parapet,
                                                   parapet_height=height, architectural_trim_enabled=trim))
                                slots = geometry(test, 'MERGE_DIRECT_BUILDING_INSTANCES')
                                roles = [p.stringAttribValue('module_role') for p in slots.points()]
                                require(('RoofSurface' in roles) == bool(roof), 'Roof switch ignored')
                                require(any(r.startswith('Parapet') for r in roles) == bool(parapet and height),
                                        'Independent parapet switch/zero height ignored')
                                require(bool(set(roles) & trim_roles) == bool(trim), 'Trim switch ignored')
                                if trim:
                                    require({'FloorBand','FacadeColumn'}.issubset(roles), 'Retained trim positions are missing')
                                    require('Cornice' not in roles, 'Removed lower cornice remains')
                                previews = geometry(test, 'OUT_BUILDING_PREVIEW')
                                if catalog == 'STYLE|2|4|3' and trim:
                                    require({'FloorBand','FacadeColumn'}.issubset(p.stringAttribValue('module_role') for p in previews.prims()),
                                            'Missing trim modules are not previewed')
                                if not parapet or not height:
                                    require(not any(p.stringAttribValue('module_role').startswith('Parapet') for p in previews.prims()),
                                            'Parapet preview survived disable/zero')
                                if not roof:
                                    require(not any(p.stringAttribValue('module_role') == 'RoofProp'
                                                    for p in geometry(test, 'OUT_DETAIL_INSTANCES').points()),
                                            'Roof props survived disabled roof')
                                geometry(test)
                                cases += 1
                # Uniform panel constraints also apply after style inheritance.
                rules = dict(trimEnabled=True, roofEnabled=True, parapetHeight=.6)
                test.setParms(dict(style_rule_source=1, unity_style_rules=json.dumps(
                    dict(version=1, ground=rules, upper=rules, roof=rules)),
                    roof_enabled=0, parapet_enabled=1, parapet_height=0, architectural_trim_enabled=0))
                parsed = geometry(test, 'PARSE_GENERATION_RULES')
                require(parsed.intAttribValue('effective_generate_roof') == 0 and
                        parsed.floatAttribValue('effective_parapet') == 0 and
                        parsed.intAttribValue('effective_trim') == 0, 'Inherited rules overrode panel disable')
                test.setParms(dict(roof_enabled=1, parapet_height=.6))
                require(geometry(test, 'PARSE_GENERATION_RULES').intAttribValue('effective_generate_parapet') == 1,
                        'Legacy JSON without parapetEnabled must preserve parapets')
                rules['parapetEnabled'] = False
                test.parm('unity_style_rules').set(json.dumps(dict(version=1, ground=rules, upper=rules, roof=rules)))
                require(abs(geometry(test, 'PARSE_GENERATION_RULES').floatAttribValue('effective_parapet')-.6)<1e-5,
                        'Retired style rules still override panel parapets')
                # Upper wall and roof layer must not both allocate the same cornice.
                test.parm('architectural_trim_enabled').set(1)
                cornices = [p for p in geometry(test, 'MERGE_DIRECT_BUILDING_INSTANCES').points()
                            if p.stringAttribValue('module_role') == 'Cornice']
                locations = [(tuple(round(v, 4) for v in p.position()),
                              tuple(round(v, 4) for v in p.attribValue('orient'))) for p in cornices]
                require(len(locations) == len(set(locations)), 'Upper/roof layers emitted overlapping cornices')
                test.parm('style_rule_source').set(0)
        # The graybox main model must use the same resolved controls as instances.
        configure(test, STYLE_CATALOG, module_source=0, attachments=0)
        test.parm('style_rule_source').set(0)
        test.parm('lod_outputs_enabled').set(1)
        for roof in (0, 1):
            for parapet in (0, 1):
                for height in (0, .6):
                    test.setParms(dict(roof_enabled=roof, parapet_enabled=parapet, parapet_height=height))
                    for output in ('BUILD_LOD0',):
                        g = geometry(test, output)
                        roles = [p.stringAttribValue('module_role') for p in g.prims()]
                        require(any(r.startswith('Parapet') for r in roles) == bool(parapet and height),
                                'Graybox parapet control ignored: ' + output)
                        require(any(p.stringAttribValue('surface_role') == 'roof' for p in g.prims()) == bool(roof),
                                'Graybox roof control ignored: ' + output)
        parcel = frontage = None
        try:
            configure(test, STYLE_CATALOG)
            parcel = make_external_input('VERIFY_ROOF_TRIM_PARCEL',
                [(-8,0,0),(8,0,0),(8,0,-10),(-8,0,-10)], closed=True,
                payload='SBR1\nG|16|10|0|4|4|0|4|0|3|0|0|.65|2|2|1|.6|1|1|1|73')
            frontage = make_external_input('VERIFY_ROOF_TRIM_FRONTAGE', [(-8,0,0),(8,0,0)], closed=False)
            test.setInput(0, parcel); test.setInput(1, frontage)
            test.setParms(dict(site_source=1, roof_enabled=0, parapet_enabled=1,
                               parapet_height=0, architectural_trim_enabled=0))
            parsed = geometry(test, 'PARSE_GENERATION_RULES')
            require(parsed.stringAttribValue('rule_source') == 'parcel', 'Parcel test did not use external rules')
            require(parsed.intAttribValue('effective_generate_roof') == 0 and
                    parsed.floatAttribValue('effective_parapet') == 0 and
                    parsed.intAttribValue('effective_trim') == 0, 'Parcel rules overrode panel disable')
            roles = {p.stringAttribValue('module_role') for p in geometry(test, 'MERGE_DIRECT_BUILDING_INSTANCES').points()}
            require(not roles.intersection(trim_roles | {'RoofSurface','Parapet','ParapetCorner','ParapetConcaveCorner'}),
                    'Disabled parcel geometry survived final output')
        finally:
            test.setInput(0, None); test.setInput(1, None)
            if parcel is not None: parcel.destroy()
            if frontage is not None: frontage.destroy()
        return dict(cases=cases, graybox_cases=24, independent=True, panel_disable=True,
                    external_parcel_disable=True, missing_trim_preview=True)
    finally:
        test.destroy()


def assert_attachment_diagnostics(parent: hou.Node) -> dict[str, Any]:
    """Probe real locked outputs, including removal of previous Cook objects."""
    asset = parent.parent().createNode(parent.type().name(), 'VERIFY_ATTACHMENT_DIAGNOSTICS')
    rows = [r for r in STYLE_CATALOG.splitlines() if not (r.startswith('M|') and int(r.split('|')[2]) in (14, 15, 16))]
    rows += [style_row(role, DETAIL_PREFIX + name + '.prefab', height=.30, facades=1, floors=1)
             for role, name in ((14, 'AwningDiagnostic'), (15, 'SignDiagnostic'))]
    configure(asset, '\n'.join(rows), floors=6, roof=0, attachments=1, density=1)
    asset.setParms(dict(ground_attachment_placement=1, ground_floor_use=2,
        ground_rule_schema_version=2, entrance_count_max=1, shopfront_control=0,
        shopfront_quantity_mode=0, shopfront_count=3, shopfront_face_0=1,
        shopfront_face_1=0, shopfront_face_2=0, shopfront_face_3=0,
        awning_density=1, sign_density=1, fire_escape_density=1,
        awning_max_count=2, sign_max_count=2, rear_facade_mode=0))
    set_attachment_overrides(asset, [])
    cases = 0
    def result():
        nonlocal cases
        report = geometry(asset, 'BUILD_METADATA').stringAttribValue('attachment_diagnostics')
        require(report.startswith('v1\n'), 'Missing diagnostics on empty output')
        records = {(int(f[0]), int(f[1])): f for r in report.splitlines()[1:] if len(f := r.split('|')) == 16}
        require(len(records) == 15, 'Diagnostics must cover all types and bands')
        counts = {}
        for p in geometry(asset, 'DETAIL_INSTANCE_POINTS').points():
            role = p.stringAttribValue('module_role')
            if role not in ('Awning', 'Sign', 'FireEscape', 'ACUnit', 'RoofProp'): continue
            kind = ('Awning', 'Sign', 'FireEscape', 'ACUnit', 'RoofProp').index(role)
            band = 2 if p.intAttribValue('face_index') == 4 else 0 if p.intAttribValue('floor_index') == 0 else 1
            counts[kind, band] = counts.get((kind, band), 0) + 1
        for key, f in records.items(): require(int(f[14]) == counts.get(key, 0), f'Actual diagnostic count differs: {key}')
        cases += 1
        return records
    initial = result()
    require(initial[0, 0][14] == '2' and initial[1, 0][14] == '2', 'Probability one must fill cap with sufficient hosts')
    asset.parm('sign_density').set(0)
    zero = result()
    require(zero[1, 0][14] == '0' and 'probability_zero' in zero[1, 0][15], 'Zero probability kept previous signs')
    require(zero[1, 0][6] == 'instance', 'Incorrect base parameter source')
    require('no_material' in zero[2, 1][15] and 'rear_facade_condition' in zero[2, 1][15], 'Missing fire escape conditions')
    asset.parm('awning_max_count').set(0)
    cap = result()
    require(cap[0, 0][14] == '0' and 'maximum_zero' in cap[0, 0][15], 'Cap zero kept previous awnings')
    set_attachment_overrides(asset, [(0, 1, 2, 1, 1, 1), (1, 1, 2, 1, 1, 1)])
    override = result()
    require(override[1, 0][14] == '2' and override[1, 0][6] == 'attachment_override:2', 'Explicit override precedence/source changed')
    asset.parm('attachments_enabled').set(0)
    off = result()
    require(all(f[14] == '0' and 'attachments_disabled' in f[15] for f in off.values()), 'Switch did not clear or explain outputs')
    asset.parm('attachments_enabled').set(1)
    set_attachment_overrides(asset, [(0, 1, 2, 8, 4, 4)])
    limited = result()
    require(limited[0, 0][14] == '0' and 'scope_restricted' in limited[0, 0][15], 'Range rejection not reported')
    set_attachment_overrides(asset, [])
    asset.setParms(dict(awning_max_count=2, awning_density=1, ground_floor_use=1, residential_door_enabled=0, shopfront_count=0))
    no_host = result()
    require(no_host[0, 0][14] == '0' and 'no_eligible_host' in no_host[0, 0][15], 'No-opening diagnosis inaccurate')
    set_attachment_overrides(asset, [(1, 1, 2, 1, 1, 1)])
    parcel = make_external_input('VERIFY_ATTACHMENT_DIAG_PARCEL', [(-6, 0, 0), (6, 0, 0), (6, 0, -10), (-6, 0, -10)], closed=True, payload='A|1|0|0|1|1|1')
    asset.setInput(0, parcel)
    asset.parm('site_source_auto').set(1)
    parcel_result = result()
    require(parcel_result[1, 0][6] == 'parcel:1' and parcel_result[1, 0][14] == '0', 'Parcel authority/source differs')
    asset.setInput(0, None); parcel.destroy(); asset.destroy()
    return dict(status='PASS', cases=cases)


def assert_generation_policy(asset: hou.Node) -> dict[str, Any]:
    """Real output contract: advancing generations affects ranged counts, not fixed counts."""
    configure(asset, STYLE_CATALOG)
    asset.parm('ground_rule_schema_version').set(2)
    asset.parm('layout_seed').set(23)
    asset.parm('variation_seed').set(7)
    asset.parm('facade_layout_mode').set(1)
    asset.parm('window_count_min').set(2)
    asset.parm('window_count_max').set(2)
    fixed_reports = []
    for sequence in range(4):
        asset.parm('generation_sequence').set(sequence)
        fixed_reports.append(geometry(asset, 'OUT_BUILDING_METADATA').stringAttribValue('upper_window_report'))
    require(len(set(fixed_reports)) == 1, 'Equal window endpoints changed with generation sequence')
    asset.parm('window_count_max').set(4)
    random_reports = []
    for sequence in range(16):
        asset.parm('generation_sequence').set(sequence)
        random_reports.append(geometry(asset, 'OUT_BUILDING_METADATA').stringAttribValue('upper_window_report'))
    require(len(set(random_reports)) > 1, 'Window range did not redraw across explicit generations')
    return {'fixed_reports': len(set(fixed_reports)), 'ranged_reports': len(set(random_reports))}


def assert_reference_attachments(asset: hou.Node) -> dict[str, Any]:
    """Independent behavior fixture: quotas count groups; joints use real points.

    Deliberately constructs catalog semantics without importing the migration.
    Unknown filenames prove that subtype selection never guesses asset names.
    """
    from streetbuilding_attachment_interface import FIELDS, EXPECTED_TYPES
    for name in FIELDS:
        require(asset.parm(name) is not None, 'Missing reference attachment field: ' + name)
        expected_type = getattr(hou.parmTemplateType, EXPECTED_TYPES[name])
        template = asset.type().definition().parmTemplateGroup().find(name)
        require(template is not None and template.type() == expected_type and not template.isHidden(),
                'Reference definition storage type/visibility is invalid: ' + name)
    old = {p.name(): p.rawValue() for p in asset.parms() if not p.isMultiParmParent()}
    rows = []
    roof_source_bounds = {}
    def fixture(role, subtype, name, size, minimum, joint=0, floors=7):
        path = DETAIL_PREFIX + name + '.prefab'
        rows.extend((f'M|7|{role}|{name}|{path}|2|1|3|0|1|15|{floors}|'
                     + '|'.join(str(x) for x in (*size, *minimum)), f'X|1|{path}|{subtype}|{joint}'))
        if role == 18:
            roof_source_bounds[path] = (tuple(minimum), tuple(size))
    fixture(18, 1, 'UnknownA', (1.8,3.5,1.8), (-.9,0,-.9), floors=4)
    fixture(18, 2, 'UnknownB', (.6,1.4,.6), (-.3,0,-.3), floors=4)
    fixture(16, 3, 'UnknownC', (3,3.9,1), (-1.5,0,.45), 3, floors=2)
    fixture(16, 4, 'UnknownD', (3,3.9,1), (-1.5,0,.45), 3, floors=2)
    fixture(16, 5, 'UnknownE', (3,.9,1), (-1.5,0,.45), floors=2)
    fixture(16, 6, 'UnknownF', (3,.1,1), (-1.5,0,.45), floors=2)
    fixture(16, 7, 'UnknownRoofAccess', (.65,4.625,.72), (-.325,-3,-.15), floors=4)
    # The same straight asset explicitly supports both occupied floor bands.
    # An all-floor fixture would hide the real Style1 scope failure in HAPI.
    fixture(23, 8, 'UnknownG', (.1,1,.1), (-.05,0,.5), 1, floors=1)
    fixture(23, 8, 'UnknownG', (.1,1,.1), (-.05,0,.5), 1, floors=2)
    fixture(23, 9, 'UnknownH', (.1,.1,.5), (-.05,-.05,.05), floors=4)
    fixture(23, 10, 'UnknownI', (.1,.1,.3), (-.05,0,.5), floors=1)
    catalog = STYLE_CATALOG + '\n' + '\n'.join(rows)
    result = {}
    def assert_roof_prop_separation(value, expected_count):
        # Reconstruct from the fixture's independent source bounds and real P.
        # The wrangle's own attachment_bounds/accepted-count metadata cannot
        # prove that multiple addpoint() calls reserved distinct roof space.
        footprints = []
        for point in value.points():
            if point.stringAttribValue('module_role') != 'RoofProp':
                continue
            path = point.stringAttribValue('unity_instance')
            require(path in roof_source_bounds, 'Typed roof output used an unverified source: ' + path)
            # This typed fixture has no yaw option; current RoofProp contract
            # uses identity orientation and unit scale, with Houdini P.x mirrored.
            orient = tuple(point.attribValue('orient'))
            require(all(abs(v) <= 1e-6 for v in orient[:3]) and abs(abs(orient[3])-1) <= 1e-6,
                    'Typed roof fixture unexpectedly rotated a source footprint')
            require(tuple(point.attribValue('scale')) == (1,1,1), 'Typed roof source footprint was scaled')
            minimum, size = roof_source_bounds[path]
            p = tuple(point.position())
            origin = (-p[0], p[1], p[2])
            low = tuple(origin[axis] + minimum[axis] for axis in range(3))
            high = tuple(low[axis] + size[axis] for axis in range(3))
            footprints.append((path, low, high))
        require(len(footprints) == expected_count, 'Roof separation requires every actual source footprint')
        pairs = 0
        minimum_separation = None
        for index, (path_a, low_a, high_a) in enumerate(footprints):
            for path_b, low_b, high_b in footprints[index+1:]:
                overlap_x = min(high_a[0],high_b[0]) - max(low_a[0],low_b[0])
                overlap_z = min(high_a[2],high_b[2]) - max(low_a[2],low_b[2])
                require(overlap_x <= .001 or overlap_z <= .001,
                        f'Actual RoofProp footprints overlap: {path_a} / {path_b}; '
                        f'overlapX={overlap_x:.6f}m, overlapZ={overlap_z:.6f}m')
                separation = max(-overlap_x, -overlap_z)
                minimum_separation = separation if minimum_separation is None else min(minimum_separation,separation)
                pairs += 1
        return dict(actual_props=len(footprints),pairs=pairs,minimum_axis_separation=minimum_separation,
                    overlap_tolerance=.001,independent_source_bounds=True)
    def verified_records(value):
        report = value.attribValue('reference_attachment_diagnostics')
        records = {f[1]: (int(f[2]), int(f[3]), f[4]) for row in report.splitlines()
                   if len(f := row.split('|')) == 6 and f[0] == 'R'}
        kinds = ('WaterTower', 'Chimney', 'FireEscape', 'DrainPipe')
        require(set(records) == set(kinds), 'Reference diagnostic kinds are incomplete')
        actual_groups = {kind: set() for kind in kinds}
        actual_parts = {kind: 0 for kind in kinds}
        has_subtype = value.findPointAttrib('attachment_subtype') is not None
        for point in value.points():
            subtype = point.intAttribValue('attachment_subtype') if has_subtype else 0
            kind = ('WaterTower' if subtype == 1 else 'Chimney' if subtype == 2 else
                    'FireEscape' if 3 <= subtype <= 7 else 'DrainPipe' if 8 <= subtype <= 12 else None)
            if kind is None:
                continue
            group = point.stringAttribValue('attachment_group_id')
            require(bool(group) and bool(point.stringAttribValue('unity_instance')),
                    'Reference output has a missing group or asset path')
            actual_groups[kind].add(group)
            actual_parts[kind] += 1
        for kind, token in zip(kinds, ('water', 'chimney', 'fire', 'drain')):
            require(records[kind][1] == len(actual_groups[kind]),
                    f'{kind} diagnostic does not match final output groups')
            require(value.intAttribValue('reference_' + token + '_parts') == actual_parts[kind],
                    f'{kind} part metadata does not match final output points')
        # The separate metadata branch must agree with the actual Engine output.
        metadata_report = geometry(asset, 'OUT_BUILDING_METADATA').attribValue('reference_attachment_diagnostics')
        require(metadata_report == report, 'Metadata reports attachments absent from the final detail output')
        return records, actual_parts
    try:
        configure(asset, catalog, width=8, depth=10, floors=3, density=0)
        asset.setParms(dict(roof_props_layout_mode=1, water_tower_count=1, chimney_count=2,
                            fire_escape_layout_mode=1, fire_escape_group_count=1,
                            fire_escape_face_mask=8, fire_escape_floor_start=2,
                            fire_escape_floor_end=3, drainpipe_enabled=1, drainpipe_count=2,
                            drainpipe_face_mask=12, facade_layout_mode=0))
        value = geometry(asset, 'OUT_DETAIL_INSTANCES')
        records, actual_parts = verified_records(value)
        projection = geometry(asset, 'PROJECT_REFERENCE_METADATA_INPUT')
        require(len(projection.points()) == len(value.points()),
                'Metadata projection lost final attachment points used by diagnostics')
        for attribute in ('attachment_group_id','attachment_part_index','attachment_subtype',
                          'connection_start','connection_end','attachment_bounds_min','attachment_bounds_max'):
            require(projection.findPointAttrib(attribute) is None,
                    'Attachment-only point schema leaked into metadata merge: ' + attribute)
        require(projection.attribValue('reference_attachment_diagnostics') == value.attribValue('reference_attachment_diagnostics'),
                'Metadata projection lost reference detail diagnostics')
        for role, count in [('WaterTower',1),('Chimney',2),('FireEscape',1),('DrainPipe',2)]:
            require(records[role][:2] == (count,count), f'{role} request/actual mismatch: {records[role]}')
        result['roof_prop_separation'] = {'benchmark':assert_roof_prop_separation(value,3)}
        groups = {}
        for p in value.points():
            require(tuple(p.attribValue('scale')) == (1,1,1), 'Reference attachment must use unit scale')
            key = p.stringAttribValue('attachment_group_id')
            if key:
                groups.setdefault(key, []).append(p)
        for key, points in groups.items():
            links = [p for p in points if p.intAttribValue('attachment_subtype') in (3,4,8)]
            links.sort(key=lambda p:p.intAttribValue('attachment_part_index'))
            for a,b in zip(links,links[1:]):
                require(hou.Vector3(a.attribValue('connection_end')).distanceTo(hou.Vector3(b.attribValue('connection_start'))) <= .005,
                        'Disconnected reference attachment: ' + key)
        result['benchmark'] = records
        result['benchmark_parts'] = actual_parts
        header = STYLE_CATALOG.splitlines()[0].split('|')
        ground_height, typical_height = float(header[2]), float(header[3])
        for point in value.points():
            if point.intAttribValue('attachment_subtype') != 8:
                continue
            y = point.position().y()
            floor = 0 if y < ground_height - .001 else min(2, 1 + math.floor((y - ground_height) / typical_height))
            require(point.intAttribValue('floor_index') == floor,
                    'Pipe segment floor metadata does not match its physical height')
        fixed = lambda g: [(p.attribValue('P'),p.attribValue('unity_instance')) for p in g.points()
                          if p.stringAttribValue('attachment_group_id')]
        baseline_fixed = fixed(value)
        # Native Inspector/Recook must enforce the same wall scope as the Unity
        # policy. Keep these raw requests independent of its candidate sampler.
        face_scope_cases = []
        for face_mask in (1, 2, 3):
            asset.setParms(dict(fire_escape_face_mask=face_mask, drainpipe_face_mask=face_mask))
            scoped = geometry(asset, 'OUT_DETAIL_INSTANCES')
            scoped_records, scoped_parts = verified_records(scoped)
            for kind, token, request, quantity_name, mask_name in (
                ('FireEscape', 'fire', 1, 'fire_escape_group_count', 'fire_escape_face_mask'),
                ('DrainPipe', 'drain', 2, 'drainpipe_count', 'drainpipe_face_mask'),
            ):
                require(scoped_records[kind] == (request, 0, 'face_scope'),
                        f'Native front-only {kind} request lacks an explicit face-scope rejection: '
                        f'{scoped_records[kind]}')
                require(scoped.intAttribValue('reference_' + token + '_actual') == 0
                        and scoped_parts[kind] == 0,
                        f'Native front-only {kind} request emitted attachment parts')
                require(asset.evalParm(mask_name) == face_mask and asset.evalParm(quantity_name) == request,
                        f'Native face-scope rejection rewrote the {kind} request')
            face_scope_cases.append(face_mask)
        asset.setParms(dict(fire_escape_face_mask=15, drainpipe_face_mask=15))
        mixed_scope = geometry(asset, 'OUT_DETAIL_INSTANCES')
        mixed_records, _ = verified_records(mixed_scope)
        for kind in ('FireEscape', 'DrainPipe'):
            require(mixed_records[kind][1] > 0, f'Native mixed-face {kind} fixture is vacuous')
        for point in mixed_scope.points():
            if point.stringAttribValue('module_role') not in ('FireEscape', 'DrainPipe'):
                continue
            face, surface = point.intAttribValue('face_index'), point.stringAttribValue('surface_role')
            require(surface != 'secondary_front' and face in (1, 2, 3),
                    f'Native mixed candidate escaped side/rear scope: face={face}, surface={surface}')
        require(asset.evalParm('fire_escape_face_mask') == 15 and asset.evalParm('drainpipe_face_mask') == 15
                and asset.evalParm('fire_escape_group_count') == 1 and asset.evalParm('drainpipe_count') == 2,
                'Native mixed-face adoption rewrote the original mask or quantity request')
        result['native_side_rear_scope'] = dict(
            contract='StreetBuilding.Attachments.SideRearFaceSubsets', rejected_masks=face_scope_cases,
            mixed_mask=15, mixed_actual={kind: mixed_records[kind][1] for kind in ('FireEscape', 'DrainPipe')})
        asset.setParms(dict(fire_escape_face_mask=8, drainpipe_face_mask=12))
        # A valid roof range emits one access piece in the same complete group.
        asset.parm('fire_escape_roof_access').set(1)
        access_value = geometry(asset, 'OUT_DETAIL_INSTANCES')
        access_records, _ = verified_records(access_value)
        access_points = [p for p in access_value.points() if p.intAttribValue('attachment_subtype') == 7]
        require(access_records['FireEscape'] == (1,1,'none') and len(access_points) == 1,
                'Valid roof access did not produce one complete escape group')
        access_group = access_points[0].stringAttribValue('attachment_group_id')
        access_subtypes = {p.intAttribValue('attachment_subtype') for p in access_value.points()
                           if p.stringAttribValue('attachment_group_id') == access_group}
        require({5,6,7}.issubset(access_subtypes) and bool(access_subtypes & {3,4}),
                'Roof access is detached from the storey and termination pieces')
        require(access_points[0].intAttribValue('floor_index') == 3 and
                abs(access_points[0].position().y() - (ground_height + 2 * typical_height)) <= .005,
                'Roof access is not anchored at the actual roof plane')
        result['roof_access_success'] = access_records['FireEscape']
        # An access ladder must reach the actual roof. A shorter floor range
        # rejects the whole group; emitting a partial escape would strand it.
        asset.setParms(dict(fire_escape_roof_access=1, fire_escape_floor_end=2))
        rejected = geometry(asset, 'OUT_DETAIL_INSTANCES')
        verified_records(rejected)
        fire_rows = [row.split('|') for row in rejected.attribValue('reference_attachment_diagnostics').splitlines()
                     if row.startswith('R|FireEscape|')]
        require(len(fire_rows)==1 and fire_rows[0][2:5]==['1','0','roof_access_floor_range'],
                'Roof access floor range did not reject the complete group')
        require(not any(p.stringAttribValue('module_role')=='FireEscape' and
                        p.stringAttribValue('attachment_group_id') for p in rejected.points()),
                'Rejected roof access left orphan escape parts')
        result['roof_access_range_rejection'] = fire_rows[0][2:5]
        asset.setParms(dict(fire_escape_roof_access=0, fire_escape_floor_end=3))
        # An upper-only straight cannot silently be used for the ground portion.
        ground_straight = next(row for row in rows if row.startswith('M|') and
                               row.split('|')[4] == DETAIL_PREFIX + 'UnknownG.prefab' and row.split('|')[11] == '1')
        missing_ground_catalog = STYLE_CATALOG + '\n' + '\n'.join(row for row in rows if row != ground_straight)
        asset.parm('unity_style_catalog').set(missing_ground_catalog)
        missing_ground = geometry(asset, 'OUT_DETAIL_INSTANCES')
        missing_records, missing_parts = verified_records(missing_ground)
        require(missing_records['DrainPipe'] == (2,0,'no_material') and missing_parts['DrainPipe'] == 0,
                'Missing ground pipe scope did not reject complete pipe groups')
        require(asset.evalParm('drainpipe_count') == 2, 'Pipe scope rejection rewrote the instance request')
        result['missing_ground_scope'] = missing_records['DrainPipe']
        asset.parm('unity_style_catalog').set(catalog)
        # Fixed mode bypasses all legacy densities, while hidden maxima cannot
        # create a second quota. Repeated cooks must be stable.
        asset.setParms(dict(roof_props_max_count=0,fire_escape_max_count=0,attachment_global_density=1))
        again = geometry(asset, 'OUT_DETAIL_INSTANCES')
        verified_records(again)
        require(baseline_fixed == fixed(again), 'Legacy maxima/densities changed fixed layout')
        asset.parm('attachments_enabled').set(0)
        require(len(geometry(asset,'OUT_DETAIL_INSTANCES').points())==0, 'Master attachment switch ignored')
        asset.parm('attachments_enabled').set(1)
        # All four concave footprints: expanded support bounds must never cross
        # the removed rectangle even when the center remains on the roof.
        for side in range(4):
            asset.setParms(dict(massing_shape=1,l_notch_side=side,l_notch_width=4,l_notch_depth=4))
            g = geometry(asset,'OUT_DETAIL_INSTANCES')
            for p in g.points():
                if p.stringAttribValue('module_role')!='RoofProp': continue
                lo,hi = hou.Vector3(p.attribValue('attachment_bounds_min')),hou.Vector3(p.attribValue('attachment_bounds_max'))
                # Bounds are expressed in Unity coordinates (x conversion is
                # intentionally explicit so HAPI-handedness errors are caught).
                require(lo.x()>=-4-.001 and hi.x()<=4+.001 and lo.z()>=-10-.001 and hi.z()<=.001,'Roof footprint escaped outer polygon')
                nx0,nx1=(-4,0) if side%2==0 else (0,4)
                nz0,nz1=(-10,-6) if side<2 else (-4,0)
                require(not (hi.x()>nx0 and lo.x()<nx1 and hi.z()>nz0 and lo.z()<nz1),'Roof footprint crossed concave notch')
        # More than one tower must reserve space during the same detail-wrangle
        # execution, not just avoid input points from the preceding SOP.
        asset.setParms(dict(massing_shape=0,building_width=16,building_depth=12,
                            water_tower_count=2,chimney_count=4))
        multiple = geometry(asset,'OUT_DETAIL_INSTANCES')
        multiple_records, _ = verified_records(multiple)
        require(multiple_records['WaterTower'] == (2,2,'none') and multiple_records['Chimney'] == (4,4,'none'),
                'Spacious typed multi-prop fixture did not satisfy its independent requests')
        result['roof_prop_separation']['typed_multiple'] = assert_roof_prop_separation(multiple,6)
        # Old catalogs remain valid and requested counts are retained when the
        # explicitly typed material is missing.
        asset.setParms(dict(massing_shape=0,unity_style_catalog=STYLE_CATALOG,water_tower_count=1,chimney_count=2))
        g=geometry(asset,'OUT_DETAIL_INSTANCES')
        require('no_material' in g.attribValue('reference_attachment_diagnostics'),'Missing material not diagnosed')
        require(asset.evalParm('water_tower_count')==1,'Catalog rewrote instance quota')
        result['groups_checked']=len(groups)
    finally:
        # New test runs last but still restore all instance values for callers.
        for name, value in old.items():
            p=asset.parm(name)
            if p is not None:
                try: p.set(value)
                except (hou.Error,TypeError): pass
    return result


def validate(hda: Path, hip: Path, contract_path: Path) -> dict[str, Any]:
    require(hda.is_file() and hip.is_file(), "StreetBuilding HDA/HIP is missing")
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    # The integration runner executes the isolation assertion for every case;
    # keep its registered contract visible to cumulative validation too.
    require("StreetBuilding.Tests.PerCaseHapiIsolation" in contract["contract_ids"],
            "Per-case HAPI isolation contract is missing")
    require("StreetBuilding.Tests.NativeCookThreadIsolation" in contract["contract_ids"],
            "Owned HARS native threading isolation contract is missing")
    require(contract["revision"] == REVISION and contract["contract_version"] == CONTRACT_VERSION,
            "Contract revision/version mismatch")
    coverage = contract["unity_editmode"]
    require(sum(coverage["minimum_per_fixture"].values()) >= 263 and len(set(coverage["required_cases"])) >= 6,
            "StreetBuilding Unity fixture or Bake coverage is missing")
    expected = {"StreetBuilding.Facade.AttachmentCookIsolation",
                "StreetBuilding.Tests.EditModeCoverage", "StreetBuilding.Bake.AppliedPolicy",
                "StreetBuilding.Bake.ExternalMeshSignature", "StreetBuilding.Bake.FinalDetailBudget",
                "StreetBuilding.V5.WeightedDeterminism",
                "StreetBuilding.V5.FullEnvelopeFaces", "StreetBuilding.V5.SpanSolver",
                "StreetBuilding.V5.SurfaceOrientation", "StreetBuilding.V5.SideRearRoofModes",
                "StreetBuilding.V5.UnityThreeBuildingShowcase",
                "StreetBuilding.V6.DetailOutputIsolation",
                "StreetBuilding.V6.DetailToggleAndDensity",
                "StreetBuilding.V6.DetailDeterminism",
                "StreetBuilding.V6.DetailSurfacePlacement",
                "StreetBuilding.V6.DetailInstanceBudget",
                "StreetBuilding.V6.ProjectOwnedValidationPrefabs",
                "StreetBuilding.V6.UnityThreeBuildingDetails",
                "StreetBuilding.V6_1.RoofFootprintCoverage",
                "StreetBuilding.V6_1.ShellTopAlignment",
                "StreetBuilding.V6_1.ParapetContinuity",
                "StreetBuilding.V6_1.RoofDetailGrounding",
                "StreetBuilding.V6_1.RoofDetailSemantics",
                "StreetBuilding.V6_1.CatalogBounds",
                "StreetBuilding.V7.RectangleAndLShapeOnly",
                "StreetBuilding.V7.LShapeConcaveCorner",
                "StreetBuilding.V7.LShapeRoofAndParapetCoverage",
                "StreetBuilding.V8.CornerTopologyOrientation",
                "StreetBuilding.V8.DedicatedConcaveCornerAsset",
                "StreetBuilding.V8.ACWallSupportPlane",
                "StreetBuilding.V8.ACLShapeCellContainment",
                "StreetBuilding.V10.VersionlessStylePayload",
                "StreetBuilding.V9.GenerationModes",
                "StreetBuilding.V9.FacadeFloorOverrides",
                "StreetBuilding.Facade.OverrideAddNoop",
                "StreetBuilding.V9.FunctionPriorityCompression",
                "StreetBuilding.V9.ParcelFrontageRulePayload",
                "StreetBuilding.V9.AttachmentGroups",
                "StreetBuilding.V9.RuleDeterminism",
                "StreetBuilding.V9.UnityBridgeHapiVisible",
                "StreetBuilding.V12.HdaPanelSingleSource",
                "StreetBuilding.V12.ExternalParcelOnlyOverride",
                "StreetBuilding.V12.StyleBridgeHapiVisible",
                "StreetBuilding.V13.PrefabFilenameVariant",
                "StreetBuilding.Layers.StyleDefaultsAndOverrides", "StreetBuilding.Layers.FloorOwnership",
                "StreetBuilding.Layers.IndependentSelection", "StreetBuilding.Layers.MigrationAndTransactions",
                "StreetBuilding.Panel.GenerationPolicy", "StreetBuilding.Arcade.StylePalette"}
    expected.update({"StreetBuilding.Roof.CountModes", "StreetBuilding.Roof.LegacyPlacement",
                     "StreetBuilding.Roof.SeededDeterminism", "StreetBuilding.Roof.IndependentRandomDomains",
                     "StreetBuilding.Roof.CapacityRetainsRequest", "StreetBuilding.Roof.SourceBoundsAndReservations",
                     "StreetBuilding.Roof.InstanceDefaults", "StreetBuilding.Roof.GroupNamespace",
                     "StreetBuilding.Roof.V2AttachmentRedraw", "StreetBuilding.Roof.HalfBayCornerContinuity"})
    expected.update({"StreetBuilding.Setback.Geometry", "StreetBuilding.Setback.InstanceReplayAndDiagnostics"})
    require(expected.issubset(contract["contract_ids"]), "Cumulative behavior IDs are missing")
    hou.hipFile.clear(suppress_save_prompt=True)
    hou.hipFile.load(str(hip), suppress_save_prompt=True, ignore_load_warnings=False)
    hou.hda.installFile(str(hda), change_oplibraries_file=False, force_use_assets=True)
    fresh = hou.node("/obj").createNode(ASSET_TYPE, "VERIFY_STREETBUILDING_V12_LOCKED")
    require(not fresh.isEditable(), "Fresh validation instance must remain locked")
    assert_interface(fresh, contract)
    assert_network(fresh, contract)
    from streetbuilding_arcade_contract import validate_arcade
    arcade = validate_arcade(fresh, STYLE_CATALOG)
    from streetbuilding_arcade_palette_contract import validate_arcade_palette
    arcade_palette = validate_arcade_palette(fresh, STYLE_CATALOG)
    half_bay_parapet = assert_half_bay_parapet(fresh)
    from validate_streetbuilding_random import validate_random
    random_v2 = validate_random(fresh)
    from validate_streetbuilding_core_cleanup import validate_core_cleanup
    core_cleanup = validate_core_cleanup(fresh)
    from validate_streetbuilding_maintenance import validate_maintenance
    maintenance = validate_maintenance(fresh)
    from validate_streetbuilding_notches import validate_notches
    from validate_streetbuilding_parameters import validate_parameters
    from validate_streetbuilding_facade_modes import validate_facade_modes
    from validate_streetbuilding_arrangement import validate_arrangement
    arrangement = validate_arrangement(fresh)
    from validate_streetbuilding_window_counts import validate_window_counts
    window_counts = validate_window_counts(fresh)
    from validate_streetbuilding_instance_rules import validate_instance_rules
    instance_rules = validate_instance_rules(fresh)
    from validate_streetbuilding_doors import validate_doors
    door_weight_placement = validate_doors(fresh)
    from validate_streetbuilding_panel import validate_panel
    from validate_streetbuilding_facade_cook import validate_facade_cook, validate_attachment_cook
    panel = validate_panel(fresh)
    panel["facade_cook_ordered_replay"] = validate_facade_cook(fresh)
    panel["attachment_cook_isolation"] = validate_attachment_cook(fresh)
    panel['generation_policy'] = assert_generation_policy(fresh)
    from validate_streetbuilding_active_fields import validate_active_fields
    panel['active_fields'] = validate_active_fields(fresh)
    from validate_streetbuilding_trim_endpoints import validate_trim_endpoints
    trim_endpoints = validate_trim_endpoints(fresh)
    from validate_streetbuilding_single_ground_trim import validate_single_ground_trim
    single_ground_trim = validate_single_ground_trim(fresh)
    from validate_streetbuilding_roof_lower_trim import validate_roof_lower_trim
    roof_lower_trim = validate_roof_lower_trim(fresh)
    from validate_streetbuilding_ground_attachment_hosts import validate_ground_attachment_hosts
    ground_attachment_hosts = validate_ground_attachment_hosts(fresh)
    from validate_streetbuilding_ground_corner import validate_ground_corner
    ground_corner = validate_ground_corner(fresh)
    from validate_streetbuilding_trim_missing import validate_trim_missing
    trim_missing = validate_trim_missing(fresh)
    attachment_diagnostics = assert_attachment_diagnostics(fresh)
    from validate_streetbuilding_ac_notches import validate_ac_notches
    ac_notches = validate_ac_notches(fresh)
    reference_attachments = assert_reference_attachments(fresh)
    from validate_streetbuilding_pipe_placement import run_pipe_placement_contract
    pipe_placement = run_pipe_placement_contract(fresh)
    from validate_streetbuilding_roof_placement import assert_roof_placement
    roof_placement = assert_roof_placement(fresh, configure, geometry, STYLE_CATALOG)
    from validate_streetbuilding_style3 import run_style3_contract
    style3_attachments = run_style3_contract(fresh)
    from validate_streetbuilding_setback import validate_setback
    setback = validate_setback(fresh)
    return {"setback": setback, "ground_arcade": arcade, "arcade_palette": arcade_palette, "style3_attachments": style3_attachments, "pipe_placement": pipe_placement, "random_v2": random_v2, "attachment_diagnostics": attachment_diagnostics, "reference_attachments": reference_attachments, "roof_placement": roof_placement, "trim_missing": trim_missing, "ground_corner": ground_corner, "trim_endpoints": trim_endpoints, "core_cleanup": core_cleanup, "maintenance": maintenance, "instance_rules": instance_rules, "facade_modes": validate_facade_modes(fresh), "parameters": validate_parameters(fresh), "notches": validate_notches(fresh), "status": "PASS", "asset_type": fresh.type().name(), "instance": fresh.path(),
            "locked": not fresh.isEditable(), "internal_proxy": assert_internal(fresh),
            "prefab_filename_variant": assert_prefab_filename_variant(fresh),
            "versionless_full_envelope": assert_full_envelope(fresh),
            "v6_1_modular_details": assert_details(fresh, contract),
            "l_shape_topology": assert_l_shape(fresh),
            "override_add_defaults": assert_override_add_defaults(fresh),
            "generation_rules": assert_generation_rules(fresh, contract),
            "dimension_contract": assert_dimension_contract(),
            "three_layer_rules": assert_layer_rules(fresh),
            "partial_preview": assert_partial_preview(fresh),
            "unified_ground": assert_unified_ground(fresh),
            "upper_wall_fallback": assert_upper_wall_fallback(fresh),
            "upper_windows": assert_upper_windows(fresh), "window_module_counts": window_counts,
            "roof_trim": assert_roof_trim(fresh), "half_bay_parapet": half_bay_parapet,
            "single_ground_trim": single_ground_trim,
            "roof_lower_trim": roof_lower_trim,
            "ground_attachment_hosts": ground_attachment_hosts,
            "ac_solid_walls": assert_ac_solid_walls(fresh), "ac_notches": ac_notches, "arrangement": arrangement,
            "ground_use_v2": assert_ground_use_v2(fresh),
            "door_weight_placement": door_weight_placement,
            "parameter_panel": panel,
            "ground_use_seed_isolation": assert_ground_use_seed_isolation(fresh),
            "side_door_seed_diversity": assert_side_door_seed_diversity(fresh)}


def validate_live_candidate(root: Path, hda: Path, contract: Path, host: str, port: int) -> dict[str, Any]:
    """Export Live to scratch files, verify fresh locked candidate before persistence.

    Uses the regression harness RPC connection, never an old patch/builder.
    This hython process owns only its disposable HIP and definition.
    """
    import uuid
    from pcg_regression_gate import connect_live, eval_live
    candidate = root / '.codex_tmp' / 'regression' / ('streetbuilding-candidate-' + uuid.uuid4().hex)
    candidate.mkdir(parents=True)
    items = candidate / 'live.cpio'
    connection = connect_live(host, port)
    try:
        connection.execute('''
import hou
def _sb_export_candidate(path):
    a=hou.node('/obj/StreetBuilding_DEV')
    if a is None or a.type().name()!='pcgbike::StreetBuilding::1.0':
        raise RuntimeError('Live StreetBuilding instance changed')
    a.parent().saveItemsToFile((a,),path)
    return a.type().definition().libraryFilePath()
''')
        definition_path = str(eval_live(connection, '_sb_export_candidate({!r})'.format(str(items))))
        require(Path(definition_path).resolve() == hda, 'Candidate definition differs from expected production HDA')
    finally:
        connection.close()
    hou.hda.installFile(str(hda), change_oplibraries_file=False, force_use_assets=True)
    hou.node('/obj').loadItemsFromFile(str(items))
    asset = hou.node('/obj/StreetBuilding_DEV')
    definition = asset.type().definition()
    templates = definition.parmTemplateGroup()
    from streetbuilding_authoring_interface import HINT_NAME, canonical_templates
    single_authoring = asset.parmTemplateGroup().find(HINT_NAME) is not None
    if single_authoring:
        templates = canonical_templates(hou, asset, templates)
    else:
        layer = next(t for t in asset.parmTemplateGroup().entries()
                     if isinstance(t, hou.FolderParmTemplate)
                     and any(p.name()=='style_rule_source' for p in t.parmTemplates()))
        layer.setName('sb_layers')
        if templates.find('style_rule_source') is None:
            templates.append(layer)
        # Candidate interface must include the new Live preview controls; do not
        # silently validate new node code against an old definition interface.
        preview = next(t for t in asset.parmTemplateGroup().entries()
                       if isinstance(t, hou.FolderParmTemplate)
                       and any(p.name() == 'preview_missing_modules' for p in t.parmTemplates()))
        preview.setName('sb_preview')
        if templates.find('preview_missing_modules') is None:
            templates.append(preview)
        else:
            templates.replace('preview_missing_modules', asset.parmTemplateGroup().find('preview_missing_modules'))
        templates.replace('site_source', asset.parmTemplateGroup().find('site_source'))
        old_height = asset.parmTemplateGroup().find('parapet_height')
        height = hou.FloatParmTemplate(old_height.name(), old_height.label(), 1,
            default_value=old_height.defaultValue(), min=old_height.minValue(), max=old_height.maxValue(),
            min_is_strict=old_height.minIsStrict(), max_is_strict=old_height.maxIsStrict(),
            look=old_height.look(), naming_scheme=old_height.namingScheme())
        height.setHelp(old_height.help())
        height.setTags(old_height.tags())
        templates.replace('parapet_height', height)
        parapet = asset.parmTemplateGroup().find('parapet_enabled')
        if parapet is not None:
            if templates.find('parapet_enabled') is None:
                templates.insertBefore('parapet_height', parapet)
            else:
                templates.replace('parapet_enabled', parapet)
        for name in ('unified_ground_walls', 'layout_seed', 'previous_entrance_cell',
                     'unity_generation_policy', 'generation_sequence'):
            template = asset.parmTemplateGroup().find(name)
            require(template is not None, 'Unified ground interface is missing: ' + name)
            if templates.find(name) is None:
                templates.append(template)
            else:
                templates.replace(name, template)
        from streetbuilding_notch_interface import promote, install_events
        templates = promote(hou, templates, asset)
        for name in ('floor_height_ground', 'floor_height_typical'):
            if templates.find(name) is not None: templates.remove(name)
        from streetbuilding_facade_interface import promote as promote_facades, install_events as install_facade_events
        templates = promote_facades(templates, asset)
        from streetbuilding_arrangement_interface import promote as promote_arrangement
        templates = promote_arrangement(templates, asset)
        from streetbuilding_attachment_interface import promote as promote_attachments
        templates = promote_attachments(templates, asset)
        if asset.parm('wall_lamp_enabled') is not None:
            from streetbuilding_style3_attachments import promote as promote_style3
            templates = promote_style3(templates, asset)
        # Promote only the approved field, preserving canonical definition folders.
        templates.replace('lod_outputs_enabled', asset.parmTemplateGroup().find('lod_outputs_enabled'))
        if asset.parm('ground_arcade') is not None:
            from patch_streetbuilding_arcade import promote_arcade
            templates = promote_arcade(templates, asset)
        from streetbuilding_setback_interface import promote as promote_setback
        templates = promote_setback(templates, asset)
    candidate_hda = candidate / 'StreetBuilding.hda'
    candidate_hip = candidate / 'StreetBuilding.hip'
    definition.copyToHDAFile(str(candidate_hda))
    hou.hda.installFile(str(candidate_hda), change_oplibraries_file=False, force_use_assets=True)
    candidate_definition = hou.hda.definitionsInFile(str(candidate_hda))[0]
    candidate_definition.updateFromNode(asset)
    candidate_definition.setParmTemplateGroup(templates)
    if not single_authoring:
        install_events(candidate_definition)
        install_facade_events(candidate_definition)
    candidate_definition.setIsPreferred(True)
    hou.hipFile.save(str(candidate_hip))
    result = validate(candidate_hda, candidate_hip, contract)
    result['candidate_directory'] = str(candidate)
    result['production_saved'] = False
    (root / '.codex_tmp/regression/streetbuilding-validated-candidate.json').write_text(
        json.dumps(dict(hda=str(candidate_hda),sha256=hashlib.sha256(candidate_hda.read_bytes()).hexdigest(),status='PASS')),encoding='utf-8')
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    default_root = Path(__file__).resolve().parents[4]
    parser.add_argument("--project-root", type=Path, default=default_root)
    parser.add_argument("--hda", type=Path)
    parser.add_argument("--hip", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--source", choices=('fresh', 'live-candidate'), default='fresh')
    parser.add_argument("--host", default='127.0.0.1')
    parser.add_argument("--port", type=int, default=18811)
    args = parser.parse_args()
    root = args.project_root.resolve()
    hda = (args.hda or root / "Assets/PCG/HDA/City/StreetBuilding.hda").resolve()
    hip = (args.hip or root / "HoudiniProject/PCG_Track_21.0.440/PCG_Bike_StreetBuilding.hip").resolve()
    contract = (args.contract or root / "HoudiniProject/PCG_Track_21.0.440/scripts/contracts/streetbuilding_contract.json").resolve()
    result = (validate_live_candidate(root, hda, contract, args.host, args.port)
              if args.source == 'live-candidate' else validate(hda, hip, contract))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ContractFailure, OSError, ValueError, json.JSONDecodeError) as exception:
        print(f"STREETBUILDING_CONTRACT_FAIL: {exception}", file=sys.stderr)
        raise SystemExit(1)


