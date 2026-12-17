#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using PCGBike.Buildings;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace PCGBike.Editor.Buildings
{
    public sealed class StreetBuildingStyleValidationReport
    {
        private readonly List<string> _errors = new();
        private readonly List<string> _warnings = new();
        public IReadOnlyList<string> Errors => _errors;
        public IReadOnlyList<string> Warnings => _warnings;
        public bool IsValid => _errors.Count == 0;
        internal void Error(string value) => _errors.Add(value);
        internal void Warning(string value) => _warnings.Add(value);
        public override string ToString() => string.Join("\n",
            new[] { IsValid ? "StyleConfig validation PASS" : "StyleConfig validation FAIL" }
                .Concat(_errors.Select(value => "ERROR: " + value))
                .Concat(_warnings.Select(value => "WARNING: " + value)));
    }

    public sealed class StreetBuildingCompiledStyle
    {
        public StreetBuildingCompiledStyle(string payload, string sha256, int moduleCount)
        {
            Payload = payload; Sha256 = sha256; ModuleCount = moduleCount;
        }
        public string Payload { get; }
        public string Sha256 { get; }
        public int ModuleCount { get; }
    }

    internal readonly struct StreetBuildingArcadeSlot
    {
        public StreetBuildingArcadeRole Role { get; }
        public string Label { get; }
        public string Kind { get; }
        public Vector3 MaxSize { get; }
        public string Placement { get; }

        public StreetBuildingArcadeSlot(StreetBuildingArcadeRole role, string label, string kind,
            Vector3 maxSize, string placement)
        {
            Role = role;
            Label = label;
            Kind = kind;
            MaxSize = maxSize;
            Placement = placement;
        }
    }

    internal sealed class StreetBuildingArcadeCandidate
    {
        public StreetBuildingArcadeCandidate(int index, StreetBuildingArcadeModule module, string path,
            Bounds bounds, StreetBuildingStyleValidationReport report)
        {
            Index = index;
            Module = module;
            Path = path;
            Bounds = bounds;
            Report = report;
        }

        public int Index { get; }
        public StreetBuildingArcadeModule Module { get; }
        public string Path { get; }
        public Bounds Bounds { get; }
        public StreetBuildingStyleValidationReport Report { get; }
        public bool IsUsable => Module != null && Module.Enabled && Report.IsValid;
    }

    public static class StreetBuildingStyleValidator
    {
        internal static IReadOnlyList<StreetBuildingArcadeSlot> ArcadeSlots { get; } = new StreetBuildingArcadeSlot[]
        {
            new(StreetBuildingArcadeRole.Column, "廊柱", "column", new Vector3(.54f, 0, .54f),
                "每个柱位一件。柱脚落地，Y 轴按首层净高适配，保留柱身截面。"),
            new(StreetBuildingArcadeRole.Beam, "廊梁", "beam", new Vector3(0, .24f, .30f),
                "每跨一件。局部 X 沿街，按实际跨宽适配，保留梁截面。"),
            new(StreetBuildingArcadeRole.Soffit, "廊顶底板", "soffitPrefab", new Vector3(0, .14f, 0),
                "每跨一件。局部 X 沿街，Z 沿进深，按实际跨宽与廊深适配，保留厚度。"),
            new(StreetBuildingArcadeRole.Paving, "廊下铺地", "pavingPrefab", new Vector3(0, .12f, 0),
                "每跨一件。局部 X 沿街，Z 沿进深，顶面齐地，按实际跨宽与廊深适配。"),
        };

        public static string[] GetMissingArcadePrefabs(StreetBuildingStyleConfig style)
        {
            var usable = GetUsableArcadeRoles(style);
            return ArcadeSlots.Where(slot => !usable.Contains(slot.Role)).Select(slot => slot.Label).ToArray();
        }

        internal static StreetBuildingArcadeRole[] GetUsableArcadeRoles(StreetBuildingStyleConfig style) =>
            InspectArcadeModules(style).Where(candidate => candidate.IsUsable)
                .Select(candidate => candidate.Module.Role).Distinct().ToArray();

        internal static string MissingArcadePrefabMessage(StreetBuildingStyleConfig style) =>
            MissingArcadePrefabMessage(InspectArcadeModules(style));

        internal static string MissingArcadePrefabMessage(IReadOnlyList<StreetBuildingArcadeCandidate> candidates) =>
            string.Join("\n", ArcadeSlots.Select(slot => ArcadeCoverageIssue(slot, candidates))
                .Where(message => !string.IsNullOrEmpty(message)));

        internal static string ArcadeCoverageIssue(StreetBuildingArcadeSlot slot,
            IReadOnlyList<StreetBuildingArcadeCandidate> candidates)
        {
            var entries = candidates.Where(candidate => candidate.Module?.Role == slot.Role).ToArray();
            if (entries.Any(candidate => candidate.IsUsable)) return string.Empty;
            if (entries.Length > 0 && entries.All(candidate => !candidate.Module.Enabled))
                return slot.Label + "的素材已全部停用。";
            if (entries.Any(candidate => candidate.Module.Enabled && candidate.Module.Prefab != null))
                return slot.Label + "没有通过配置校验的候选素材。";
            return "缺少" + slot.Label + " Prefab";
        }

        internal static IReadOnlyList<StreetBuildingArcadeCandidate> InspectArcadeModules(
            StreetBuildingStyleConfig style, bool production = false)
        {
            if (style == null) return Array.Empty<StreetBuildingArcadeCandidate>();
            var modules = style.Arcade.Modules;
            var candidates = new List<StreetBuildingArcadeCandidate>(modules.Count);
            for (int index = 0; index < modules.Count; index++)
            {
                var module = modules[index];
                var report = new StreetBuildingStyleValidationReport();
                Bounds bounds = default;
                string path = string.Empty;
                if (module == null)
                    report.Error("骑楼模块记录缺失。");
                else if (module.Enabled)
                {
                    if (!Enum.IsDefined(typeof(StreetBuildingArcadeRole), module.Role))
                        report.Error("请选择有效的模块用途。");
                    else
                    {
                        var slot = ArcadeSlots[(int)module.Role];
                        if (module.Prefab == null)
                            report.Error("缺少" + slot.Label + " Prefab");
                        else
                        {
                            path = AssetDatabase.GetAssetPath(module.Prefab);
                            ValidateArcadePrefab(report, module.Prefab, path, module.Prefab.name,
                                slot.MaxSize, production, out bounds);
                        }
                        if (!float.IsFinite(module.Weight) || module.Weight < .001f)
                            report.Error("随机选中权重须为有限数值且至少为 0.001。");
                        if (!ValidArcadeRange(module.FitRange))
                            report.Error("净高或跨宽的适配范围无效。");
                        if (!ValidArcadeRange(module.DepthRange))
                            report.Error("廊深适配范围无效。");
                    }
                }
                candidates.Add(new StreetBuildingArcadeCandidate(index, module, path, bounds, report));
            }
            foreach (var duplicates in candidates.Where(candidate => candidate.IsUsable)
                         .GroupBy(candidate => (candidate.Module.Role, candidate.Path)).Where(group => group.Count() > 1))
                foreach (var candidate in duplicates)
                    candidate.Report.Error("同一用途重复引用了该 Prefab。请保留一条记录。");
            return candidates;
        }

        private static bool ValidArcadeRange(Vector2 range) =>
            float.IsFinite(range.x) && float.IsFinite(range.y) && range.x >= 0f && range.y >= 0f &&
            (range.y == 0f || range.x <= range.y);

        // 各角色可单独配置。正式 Bake 会额外校验已配置构件的素材规格。
        public static StreetBuildingStyleValidationReport Validate(StreetBuildingStyleConfig style, bool requireComplete = false) =>
            Validate(style, requireComplete, out _);

        internal static StreetBuildingStyleValidationReport Validate(StreetBuildingStyleConfig style, bool requireComplete,
            out IReadOnlyList<StreetBuildingArcadeCandidate> arcadeCandidates)
        {
            arcadeCandidates = Array.Empty<StreetBuildingArcadeCandidate>();
            var report = new StreetBuildingStyleValidationReport();
            if (style == null) { report.Error("StyleConfig is null."); return report; }
            if (style.NeedsLayerMigration) { report.Error("StyleConfig requires layer migration."); return report; }
            if (style.CellWidth <= 0 || style.GroundFloorHeight <= 0 || style.TypicalFloorHeight <= 0)
                report.Error("Cell/floor dimensions must be positive.");

            var keys = new HashSet<string>(StringComparer.Ordinal);
            var roleCounts = new Dictionary<StreetBuildingModuleRole, int>();
            int index = 0;
            foreach ((StreetBuildingFloorMask floor, StreetBuildingModuleGroup group, StreetBuildingModuleDefinition module) in style.EnumerateLayerModules())
            {
                string label = $"{floor}/{group}[{index++}]";
                if (module == null) { report.Error(label + " is null."); continue; }
                if (!module.Enabled) continue;
                if (module.Prefab == null) { report.Error(label + " has no Prefab."); continue; }
                string prefabName = module.Prefab.name;
                if (string.IsNullOrWhiteSpace(prefabName) || prefabName.Contains("|")
                    || prefabName.Contains("\n") || prefabName.Contains("\r"))
                {
                    report.Error(label + $" has invalid Prefab.name '{prefabName}'; it must be non-empty and cannot contain '|', CR, or LF.");
                }
                string key = floor + "|" + module.ModuleRole + "|" + prefabName + "|" + module.AllowedFacades;
                if (!keys.Add(key)) report.Error("Duplicate Role/Prefab.name: " + key);
                if (module.Weight <= 0) report.Error(key + " weight must be positive.");
                ValidateAttachmentMetadata(report, module, key);
                if (module.AllowedFacades == StreetBuildingFacadeMask.None)
                    report.Error(key + " has no allowed facade.");
                if (!RoleMatchesGroup(module.ModuleRole, group))
                    report.Error($"{key} is in incompatible group {group}.");

                string path = (AssetDatabase.GetAssetPath(module.Prefab) ?? string.Empty).Replace('\\', '/');
                // Imported FBX Model Prefabs are valid native Unity assets too.
                if (!PrefabUtility.IsPartOfPrefabAsset(module.Prefab))
                    report.Error(key + " must reference one project Prefab or Model Prefab: " + path);
                if (path.Contains("|") || path.Contains("\n") || path.Contains("\r"))
                    report.Error(key + " path contains a payload delimiter.");

                ValidatePrefab(report, style, module, key, requireComplete);
                roleCounts[module.ModuleRole] = roleCounts.TryGetValue(module.ModuleRole, out int count) ? count + 1 : 1;
            }

            arcadeCandidates = InspectArcadeModules(style, requireComplete);
            foreach (var candidate in arcadeCandidates)
                foreach (string issue in candidate.Report.Errors)
                {
                    string message = $"{style.name} / 首层 / 骑楼构件 [{candidate.Index + 1}] {issue}";
                    if (requireComplete && candidate.Module?.Prefab != null) report.Error(message);
                    else report.Warning(message);
                }

            StreetBuildingModuleRole[] required =
            {
                StreetBuildingModuleRole.MiddleWindow, StreetBuildingModuleRole.MiddleBlank,
                StreetBuildingModuleRole.SideWall, StreetBuildingModuleRole.RearWall,
                StreetBuildingModuleRole.Cornice, StreetBuildingModuleRole.RoofSurface,
                StreetBuildingModuleRole.Parapet,
            };
            if (style.HalfBayParapetCorners)
                ValidateHalfBayParapet(style, report);
            if (!requireComplete) return report;
            foreach (StreetBuildingModuleRole role in required)
                if (!roleCounts.ContainsKey(role) && !HasUnifiedWallCoverage(style, role))
                    report.Error("Required role is missing: " + role);
            foreach (StreetBuildingModuleRole role in new[]
                     { StreetBuildingModuleRole.CornerConvex, StreetBuildingModuleRole.CornerConcave })
                if (!roleCounts.ContainsKey(role))
                    report.Warning("Optional dedicated body corner role is missing; HDA will use semantic corner fallback: " + role);
            return report;
        }

        private static void ValidateHalfBayParapet(StreetBuildingStyleConfig style, StreetBuildingStyleValidationReport report)
        {
            var roles = new[] { StreetBuildingModuleRole.Parapet, StreetBuildingModuleRole.ParapetCorner,
                StreetBuildingModuleRole.ParapetConcaveCorner };
            var roofModules = style.EnumerateLayerModules()
                .Where(entry => entry.Floor == StreetBuildingFloorMask.Roof && entry.Module is { Enabled: true })
                .Select(entry => entry.Module).ToArray();
            const float tolerance = .002f;
            float halfBay = style.CellWidth * .5f;
            foreach (var role in roles)
            {
                var candidates = roofModules.Where(module => module.ModuleRole == role).ToArray();
                if (candidates.Length == 0) report.Error("Half-bay parapet requires a roof module: " + role);
                foreach (var module in candidates)
                {
                    if (module.Prefab == null || !TryGetLocalBounds(module.Prefab, out var bounds))
                        continue;
                    float otherEnd = role switch
                    {
                        StreetBuildingModuleRole.ParapetCorner => -bounds.min.z,
                        StreetBuildingModuleRole.ParapetConcaveCorner => bounds.max.z,
                        _ => -bounds.min.x,
                    };
                    if (module.WidthSpan != 1 || Mathf.Abs(bounds.max.x - halfBay) > tolerance ||
                        Mathf.Abs(otherEnd - halfBay) > tolerance)
                        report.Error(module.Prefab.name + " does not reach both half-bay parapet joins.");
                }
            }
        }

        // Legacy role requirements are fulfilled by direction-compatible walls in both layers.
        internal static bool HasUnifiedWallCoverage(StreetBuildingStyleConfig style, StreetBuildingModuleRole role)
        {
            if (role is not (StreetBuildingModuleRole.SideWall or StreetBuildingModuleRole.RearWall)) return false;
            var facade = role == StreetBuildingModuleRole.SideWall ? StreetBuildingFacadeMask.Side : StreetBuildingFacadeMask.Rear;
            return new[] { StreetBuildingFloorMask.Ground, StreetBuildingFloorMask.Upper }.All(floor =>
                style.EnumerateLayerModules().Any(item => item.Floor == floor && item.Module != null
                    && item.Module.Enabled && item.Module.Prefab != null && item.Module.Weight > 0
                    && (item.Module.AllowedFacades & facade) != 0
                    && item.Module.ModuleRole == (floor == StreetBuildingFloorMask.Ground
                        ? StreetBuildingModuleRole.GroundWall : StreetBuildingModuleRole.MiddleBlank)));
        }

        internal static bool ValidWindowModuleRange(int mode, int minimum, int maximum)
            => minimum >= 0 && minimum <= 64 && (mode != 1 || (maximum >= minimum && maximum <= 64));

        private static void ValidateAttachmentMetadata(StreetBuildingStyleValidationReport report,
            StreetBuildingModuleDefinition module, string key)
        {
            var subtype = module.AttachmentSubtype;
            if (!Enum.IsDefined(typeof(StreetBuildingAttachmentSubtype), subtype))
                report.Error(key + " has an unknown attachment subtype.");
            if (float.IsNaN(module.ConnectionHeight) || float.IsInfinity(module.ConnectionHeight)
                || module.ConnectionHeight < 0) report.Error(key + " connection height must be finite and nonnegative.");
            bool Finite(float v) => !float.IsNaN(v) && !float.IsInfinity(v);
            bool FiniteVector(Vector3 v) => Finite(v.x) && Finite(v.y) && Finite(v.z);
            if (module.HasAttachmentMount && !FiniteVector(module.AttachmentMount))
                report.Error(key + " attachment mount must be finite.");
            var anchors = new Dictionary<string, Vector3>(StringComparer.Ordinal);
            string[] semantics = new[] { "lamp_left", "lamp_right", "threshold", "mount", "opening_min", "opening_max", "wall_contact_min", "wall_contact_max" }
                .Concat(Enumerable.Range(0, 3).SelectMany(i => new[] { "solid_" + i + "_min", "solid_" + i + "_max" })).ToArray();
            foreach (var anchor in module.Style3Anchors)
            {
                if (anchor == null || !semantics.Contains(anchor.Semantic) || !FiniteVector(anchor.Position))
                { report.Error(key + " named local anchor is unknown or non-finite."); continue; }
                if (!anchors.TryAdd(anchor.Semantic, anchor.Position))
                    report.Error(key + " duplicates named local anchor: " + anchor.Semantic);
            }
            var role = module.ModuleRole;
            ValidateStyle3Volumes(report, module, key, anchors);
            if (role is StreetBuildingModuleRole.WallLamp or StreetBuildingModuleRole.Balcony)
            {
                if (!anchors.ContainsKey("mount")) report.Error(key + " requires a named mount anchor.");
                if (module.WidthSpan != 1) report.Error(key + " supports a single facade bay only.");
            }
            if (role == StreetBuildingModuleRole.BalconyDoor)
            {
                if (module.WidthSpan != 1) report.Error(key + " balcony door must occupy one bay.");
                foreach (string semantic in new[] { "threshold", "opening_min", "opening_max" })
                    if (!anchors.ContainsKey(semantic)) report.Error(key + " balcony door requires " + semantic + ".");
                if (anchors.TryGetValue("threshold", out var threshold) && Mathf.Abs(threshold.y) > .02f)
                    report.Error(key + " balcony threshold must touch the floor placement plane.");
            }
            if (anchors.TryGetValue("opening_min", out var openingMin)
                && anchors.TryGetValue("opening_max", out var openingMax)
                && (openingMax.x <= openingMin.x || openingMax.y <= openingMin.y || openingMax.z < openingMin.z))
                report.Error(key + " opening bounds must be ordered and have positive width/height.");
            if (anchors.ContainsKey("opening_min") != anchors.ContainsKey("opening_max"))
                report.Error(key + " opening bounds require both min and max anchors.");
            if (anchors.ContainsKey("lamp_left") || anchors.ContainsKey("lamp_right"))
                foreach (string required in new[] { "lamp_left", "lamp_right", "opening_min", "opening_max" })
                    if (!anchors.ContainsKey(required)) report.Error(key + " lamp host requires " + required + ".");
            if (module.HasConnectionPoints && (!FiniteVector(module.ConnectionStart)
                || !FiniteVector(module.ConnectionEnd) || !Finite(module.ConnectionRadius)
                || module.ConnectionRadius <= 0 || !Finite(module.ConnectionLengthRange.x)
                || !Finite(module.ConnectionLengthRange.y) || module.ConnectionLengthRange.x <= 0
                || module.ConnectionLengthRange.y < module.ConnectionLengthRange.x))
                report.Error(key + " connection endpoints/radius/length range are invalid.");
            bool compatible = subtype switch
            {
                StreetBuildingAttachmentSubtype.Generic => true,
                StreetBuildingAttachmentSubtype.WaterTower or StreetBuildingAttachmentSubtype.Chimney
                    => module.ModuleRole == StreetBuildingModuleRole.RoofProp,
                >= StreetBuildingAttachmentSubtype.FireEscapeStoreyLeft and <= StreetBuildingAttachmentSubtype.RoofAccess
                    => module.ModuleRole == StreetBuildingModuleRole.FireEscape,
                >= StreetBuildingAttachmentSubtype.DrainStraight and <= StreetBuildingAttachmentSubtype.DrainOffset
                    => module.ModuleRole == StreetBuildingModuleRole.DrainPipe,
                >= StreetBuildingAttachmentSubtype.FireEscapePlatform and <= StreetBuildingAttachmentSubtype.FireEscapeFlightRight
                    => module.ModuleRole == StreetBuildingModuleRole.FireEscape,
                _ => false,
            };
            if (!compatible) report.Error(key + " attachment subtype does not match its module role.");
            if ((subtype is StreetBuildingAttachmentSubtype.FireEscapeStoreyLeft
                or StreetBuildingAttachmentSubtype.FireEscapeStoreyRight or StreetBuildingAttachmentSubtype.DrainStraight)
                && !(module.ConnectionHeight > 0)) report.Error(key + " connecting segment requires a positive connection height.");
        }

        private static void ValidateStyle3Volumes(StreetBuildingStyleValidationReport report,
            StreetBuildingModuleDefinition module, string key, Dictionary<string, Vector3> anchors)
        {
            bool authored = anchors.Keys.Any(a => a.StartsWith("solid_", StringComparison.Ordinal) || a.StartsWith("wall_contact_", StringComparison.Ordinal));
            if (!authored) return; // Old kits retain their conservative whole-source bounds.
            if (module.ModuleRole != StreetBuildingModuleRole.Balcony)
            { report.Error(key + " authored solid/contact volumes are supported only by Balcony."); return; }
            if (!TryGetLocalBounds(module.Prefab, out var source)) return;
            var tolerance = source; tolerance.Expand(.004f);
            var solids = new List<Bounds>(3);
            bool gap = false;
            bool Pair(string prefix, out Bounds box)
            {
                box = default;
                bool hasMin = anchors.TryGetValue(prefix + "_min", out var min);
                bool hasMax = anchors.TryGetValue(prefix + "_max", out var max);
                if (!hasMin && !hasMax) return false;
                if (!hasMin || !hasMax || max.x <= min.x || max.y <= min.y || max.z <= min.z)
                { report.Error(key + " requires a complete ordered volume pair: " + prefix); return false; }
                if (!tolerance.Contains(min) || !tolerance.Contains(max))
                { report.Error(key + " authored volume exceeds source bounds: " + prefix); return false; }
                box.SetMinMax(min, max); return true;
            }
            for (int i = 0; i < 3; i++)
            {
                if (Pair("solid_" + i, out var box))
                {
                    if (gap) report.Error(key + " solid volume indices must be contiguous from zero.");
                    box.Expand(.004f); solids.Add(box);
                }
                else gap = true;
            }
            if (Pair("wall_contact", out var contact))
            {
                if (solids.Count == 0) report.Error(key + " wall contact requires authored solid volumes.");
                if (!anchors.TryGetValue("mount", out var mount) || contact.max.y > mount.y + .01f)
                    report.Error(key + " wall contact must stay below the balcony threshold.");
            }
            if (solids.Count == 0) return;
            // Editor-only material validation: bounded three-box union must cover the
            // actual source mesh, so authored metadata cannot hide colliding geometry.
            foreach (var filter in module.Prefab.GetComponentsInChildren<MeshFilter>(true))
            {
                var mesh = filter.sharedMesh;
                if (mesh == null) continue;
                if (!mesh.isReadable)
                { report.Error(key + " authored solid volumes require readable authoring meshes."); return; }
                var matrix = module.Prefab.transform.worldToLocalMatrix * filter.transform.localToWorldMatrix;
                var vertices = mesh.vertices.Select(matrix.MultiplyPoint3x4).ToArray();
                var triangles = mesh.triangles;
                for (int i = 0; i < triangles.Length; i += 3)
                    if (!solids.Any(b => b.Contains(vertices[triangles[i]]) && b.Contains(vertices[triangles[i + 1]]) && b.Contains(vertices[triangles[i + 2]])))
                    { report.Error(key + " authored solid volumes must cover source geometry triangles."); return; }
            }
        }

        public static bool TryGetLocalBounds(GameObject prefab, out Bounds bounds)
        {
            bounds = default;
            if (prefab == null) return false;
            bool initialized = false;
            Transform root = prefab.transform;
            foreach (MeshFilter filter in prefab.GetComponentsInChildren<MeshFilter>(true))
            {
                if (filter.sharedMesh == null) continue;
                Matrix4x4 localToRoot = root.worldToLocalMatrix * filter.transform.localToWorldMatrix;
                Bounds source = filter.sharedMesh.bounds;
                for (int x = -1; x <= 1; x += 2)
                for (int y = -1; y <= 1; y += 2)
                for (int z = -1; z <= 1; z += 2)
                {
                    Vector3 point = localToRoot.MultiplyPoint3x4(source.center + Vector3.Scale(
                        source.extents, new Vector3(x, y, z)));
                    if (!initialized) { bounds = new Bounds(point, Vector3.zero); initialized = true; }
                    else bounds.Encapsulate(point);
                }
            }
            return initialized;
        }

        public static bool RoleMatchesGroup(StreetBuildingModuleRole role, StreetBuildingModuleGroup group)
        {
            return group switch
            {
                StreetBuildingModuleGroup.GroundFacade => role is StreetBuildingModuleRole.GroundShop
                    or StreetBuildingModuleRole.GroundShopDoor or StreetBuildingModuleRole.GroundWall
                    or StreetBuildingModuleRole.Entrance,
                StreetBuildingModuleGroup.UpperFacade => role is StreetBuildingModuleRole.MiddleWindow
                    or StreetBuildingModuleRole.MiddleBlank or StreetBuildingModuleRole.BalconyDoor,
                StreetBuildingModuleGroup.SideRear => role is StreetBuildingModuleRole.SideWall
                    or StreetBuildingModuleRole.RearWall,
                StreetBuildingModuleGroup.ConvexConcaveCorner => role is StreetBuildingModuleRole.CornerConvex
                    or StreetBuildingModuleRole.CornerConcave,
                StreetBuildingModuleGroup.ColumnTrimCornice => role is StreetBuildingModuleRole.FacadeColumn
                    or StreetBuildingModuleRole.FloorBand or StreetBuildingModuleRole.Cornice
                    or StreetBuildingModuleRole.FloorBandCorner,
                StreetBuildingModuleGroup.RoofParapet => role is StreetBuildingModuleRole.RoofSurface
                    or StreetBuildingModuleRole.Parapet or StreetBuildingModuleRole.ParapetCorner
                    or StreetBuildingModuleRole.ParapetConcaveCorner,
                StreetBuildingModuleGroup.Attachments => role is StreetBuildingModuleRole.Awning
                    or StreetBuildingModuleRole.Sign or StreetBuildingModuleRole.FireEscape
                    or StreetBuildingModuleRole.ACUnit or StreetBuildingModuleRole.RoofProp
                    or StreetBuildingModuleRole.DrainPipe or StreetBuildingModuleRole.WallLamp or StreetBuildingModuleRole.Balcony,
                _ => false,
            };
        }

        private static void ValidateArcadePrefab(StreetBuildingStyleValidationReport report,
            GameObject prefab, string path, string label, Vector3 maxSize, bool production, out Bounds bounds)
        {
            bounds = default;
            if (!PrefabUtility.IsPartOfPrefabAsset(prefab) || !IsArcadeAssetPath(path) ||
                AssetDatabase.LoadMainAssetAtPath(path) != prefab)
                report.Error(label + "必须引用项目内 Prefab 或 Model Prefab 的根资产。");
            var root = prefab.transform;
            if (root.localPosition.sqrMagnitude > 1e-8f || Quaternion.Angle(root.localRotation, Quaternion.identity) > .001f ||
                (root.localScale - Vector3.one).sqrMagnitude > 1e-8f)
                report.Error(label + "的根节点必须使用零位置、零旋转和单位缩放。");
            if (prefab.GetComponentsInChildren<Component>(true).Any(component =>
                component is not (Transform or MeshRenderer or MeshFilter)))
                report.Error(label + "只接受静态网格；碰撞随骑楼布局生成。");
            if (!TryGetLocalBounds(prefab, out bounds) || !FiniteVector(bounds.min) || !FiniteVector(bounds.size) ||
                bounds.size.x < .001f || bounds.size.y < .001f || bounds.size.z < .001f)
                report.Error(label + "必须包含三轴尺寸有效的可见网格。");
            else if ((maxSize.x > 0 && bounds.size.x > maxSize.x + .0001f) ||
                     (maxSize.y > 0 && bounds.size.y > maxSize.y + .0001f) ||
                     (maxSize.z > 0 && bounds.size.z > maxSize.z + .0001f))
            {
                string Limit(float value) => value > 0 ? value.ToString("0.###", CultureInfo.InvariantCulture) : "不限";
                report.Error(label + $"模型截面超出安装范围。实测 X/Y/Z {bounds.size:F3} 米。"
                    + $"允许上限 X/Y/Z 为 {Limit(maxSize.x)} / {Limit(maxSize.y)} / {Limit(maxSize.z)} 米。");
            }
            var renderers = prefab.GetComponentsInChildren<MeshRenderer>(true);
            if (renderers.Length == 0 || renderers.Any(renderer => renderer.sharedMaterials.Length == 0 ||
                renderer.sharedMaterials.Any(material => material == null)))
                report.Error(label + "必须包含已绑定材质的 MeshRenderer。");
            foreach (var material in renderers.SelectMany(renderer => renderer.sharedMaterials).Where(m => m != null).Distinct())
                ValidateArcadeMaterial(report, material, label, production);
        }

        private static bool FiniteVector(Vector3 value) =>
            float.IsFinite(value.x) && float.IsFinite(value.y) && float.IsFinite(value.z);

        private static void ValidateArcadeMaterial(StreetBuildingStyleValidationReport report, Material material, string label, bool production)
        {
            if (material == null) return;
            if (!IsArcadeAssetPath(AssetDatabase.GetAssetPath(material)) || !HasArcadeUrpTag(material) ||
                material.renderQueue > (int)RenderQueue.AlphaTest)
                report.Error(label + "需要项目内可复用的不透明 URP 材质。");
            if (production && !material.enableInstancing)
                report.Error(label + "的 Prefab 材质需要启用 GPU Instancing。");
        }

        private static bool HasArcadeUrpTag(Material material)
        {
            var shader = material.shader;
            if (shader == null) return false;
            const string tag = "RenderPipeline";
            string pipeline = material.GetTag(tag, false);
            if (!string.IsNullOrEmpty(pipeline)) return pipeline == UniversalRenderPipeline.k_ShaderTagName;

            // 首帧渲染前（如批处理 EditMode）活动标签可能为空。只认主 SubShader 的声明，
            // 避免其他管线的 Shader 仅因 Fallback 支持 URP 而通过正式 Bake 校验。
            return RenderPipelineManager.currentPipeline == null &&
                   GraphicsSettings.currentRenderPipeline is UniversalRenderPipelineAsset &&
                   shader.subshaderCount > 0 &&
                   shader.FindSubshaderTagValue(0, new ShaderTagId(tag)).name == UniversalRenderPipeline.k_ShaderTagName;
        }

        private static bool IsArcadeAssetPath(string path) => !string.IsNullOrEmpty(path) &&
            path.StartsWith("Assets/", StringComparison.Ordinal) && path.IndexOfAny(new[] { '|', '\r', '\n' }) < 0;

        private static void ValidatePrefab(StreetBuildingStyleValidationReport report,
            StreetBuildingStyleConfig style, StreetBuildingModuleDefinition module, string key, bool production)
        {
            Transform root = module.Prefab.transform;
            if (root.localPosition.sqrMagnitude > 1e-8f
                || Quaternion.Angle(root.localRotation, Quaternion.identity) > .001f
                || (root.localScale - Vector3.one).sqrMagnitude > 1e-8f)
                report.Error(key + " Prefab root must be position 0 / rotation 0 / scale 1.");
            Component[] components = module.Prefab.GetComponentsInChildren<Component>(true);
            foreach (Component component in components)
                if (component == null) report.Error(key + " contains a missing script.");
                else if (component is not Transform && component is not MeshFilter && component is not MeshRenderer)
                    report.Error(key + " contains unsupported component " + component.GetType().Name + ".");
            MeshRenderer[] renderers = module.Prefab.GetComponentsInChildren<MeshRenderer>(true);
            if (renderers.Length == 0 || !TryGetLocalBounds(module.Prefab, out Bounds bounds))
            {
                report.Error(key + " has no renderable Bounds.");
                return;
            }
            const float tolerance = .02f;
            float declaredWidth = module.WidthSpan * style.CellWidth;
            bool cornerEnvelope = module.ModuleRole is StreetBuildingModuleRole.ParapetCorner
                or StreetBuildingModuleRole.ParapetConcaveCorner
                or StreetBuildingModuleRole.CornerConvex or StreetBuildingModuleRole.CornerConcave;
            if (!cornerEnvelope && bounds.size.x > declaredWidth + tolerance)
                report.Error(key + $" Bounds width {bounds.size.x:R} exceeds {declaredWidth:R}m grid span.");
            if (module.ModuleRole != StreetBuildingModuleRole.RoofSurface
                && module.HeightType != StreetBuildingModuleHeightType.AttachmentBounds)
            {
                float height = module.ResolveHeight(style);
                if (height <= 0 || bounds.size.y > height + tolerance)
                    report.Error(key + $" Bounds height {bounds.size.y:R} exceeds declared {height:R}m.");
                if (Mathf.Abs(bounds.min.y) > tolerance)
                    report.Error(key + $" pivot must touch placement plane (minY={bounds.min.y:R}).");
            }
            foreach (Material material in renderers.SelectMany(value => value.sharedMaterials))
            {
                if (material == null) { report.Error(key + " has a missing material."); continue; }
                if (material.shader == null || material.shader.name != "Universal Render Pipeline/Lit")
                    report.Error(key + " material must use URP/Lit: " + material.name);
                if (production && !material.enableInstancing) report.Error(key + " material must enable GPU Instancing: " + material.name);
            }
            int slots = renderers.SelectMany(value => value.sharedMaterials).Where(value => value != null)
                .Distinct().Count();
            if (production && slots > 3) report.Warning(key + $" uses {slots} materials; mobile target recommends <= 3.");
        }
    }

    public static class StreetBuildingStyleCompiler
    {
        public static StreetBuildingCompiledStyle Compile(StreetBuildingStyleConfig style)
        {
            StreetBuildingStyleValidationReport report = StreetBuildingStyleValidator.Validate(
                style, false, out var arcadeCandidates);
            if (!report.IsValid) throw new InvalidOperationException(report.ToString());
            string F(float value) => value.ToString("R", CultureInfo.InvariantCulture);
            var lines = new List<string>
            {
                string.Join("|", "STYLE", F(style.CellWidth),
                    F(style.GroundFloorHeight), F(style.TypicalFloorHeight))
            };
            var rows = new List<string>();
            var metadata = new SortedDictionary<string, string>(StringComparer.Ordinal);
            foreach ((StreetBuildingFloorMask floor, StreetBuildingModuleGroup group, StreetBuildingModuleDefinition module) in style.EnumerateLayerModules())
            {
                if (module == null || !module.Enabled) continue;
                StreetBuildingStyleValidator.TryGetLocalBounds(module.Prefab, out Bounds bounds);
                rows.Add(string.Join("|", "M", (int)group, (int)module.ModuleRole, module.Prefab.name,
                    AssetDatabase.GetAssetPath(module.Prefab).Replace('\\', '/'), module.WidthSpan,
                    module.DepthSpan, (int)module.HeightType, F(module.ResolveHeight(style)),
                    F(module.Weight), (int)module.AllowedFacades, (int)floor,
                    F(bounds.size.x), F(bounds.size.y), F(bounds.size.z),
                    F(bounds.min.x), F(bounds.min.y), F(bounds.min.z)));
                // 扩展点：独立、带版本的素材规格行；旧 M 行和 Generic 目录保持字节兼容。
                if (module.AttachmentSubtype != StreetBuildingAttachmentSubtype.Generic)
                {
                    string path = AssetDatabase.GetAssetPath(module.Prefab).Replace('\\', '/');
                    string row = string.Join("|", "X", "1", path, (int)module.AttachmentSubtype, F(module.ConnectionHeight));
                    if (metadata.TryGetValue(path, out string existing) && existing != row)
                        throw new InvalidOperationException("Conflicting attachment metadata for Prefab: " + path);
                    metadata[path] = row;
                }
                string geometryPath = AssetDatabase.GetAssetPath(module.Prefab).Replace('\\', '/');
                foreach (var anchor in module.Style3Anchors.OrderBy(a => a.Semantic, StringComparer.Ordinal))
                {
                    Vector3 a = anchor.Position;
                    string row = string.Join("|", "S3", "1", geometryPath, anchor.Semantic, F(a.x), F(a.y), F(a.z));
                    string key = "S3|" + geometryPath + "|" + anchor.Semantic;
                    if (metadata.TryGetValue(key, out string existing) && existing != row)
                        throw new InvalidOperationException("Conflicting named local anchor: " + key);
                    metadata[key] = row;
                }
                if (module.HasAttachmentMount)
                {
                    Vector3 a = module.AttachmentMount;
                    string row = string.Join("|", "A", "1", geometryPath, F(a.x), F(a.y), F(a.z));
                    string key = "A|" + geometryPath;
                    if (metadata.TryGetValue(key, out string existing) && existing != row)
                        throw new InvalidOperationException("Conflicting attachment mount: " + geometryPath);
                    metadata[key] = row;
                }
                if (module.HasConnectionPoints)
                {
                    Vector3 a = module.ConnectionStart, b = module.ConnectionEnd;
                    string row = string.Join("|", "P", "1", geometryPath, F(a.x), F(a.y), F(a.z),
                        F(b.x), F(b.y), F(b.z), F(module.ConnectionRadius),
                        F(module.ConnectionLengthRange.x), F(module.ConnectionLengthRange.y));
                    string key = "P|" + geometryPath;
                    if (metadata.TryGetValue(key, out string existing) && existing != row)
                        throw new InvalidOperationException("Conflicting connection geometry: " + geometryPath);
                    metadata[key] = row;
                }
            }
            lines.AddRange(rows.OrderBy(value => value, StringComparer.Ordinal));
            lines.AddRange(metadata.Values);
            if (style.HalfBayParapetCorners) lines.Add("R|1|half_bay_parapet");
            int arcadeCount = 0;
            foreach (var slot in StreetBuildingStyleValidator.ArcadeSlots)
            {
                var candidates = arcadeCandidates.Where(candidate => candidate.IsUsable && candidate.Module.Role == slot.Role)
                    .OrderBy(candidate => candidate.Path, StringComparer.Ordinal).ToArray();
                foreach (var candidate in candidates)
                {
                    var module = candidate.Module;
                    Bounds bounds = candidate.Bounds;
                    Vector2 fit = module.FitRange;
                    Vector2 depth = module.DepthRange;
                    // Retain byte-identical catalogs for migrated singleton roles.
                    bool legacy = candidates.Length == 1 && module.Weight == 1f && fit.Equals(Vector2.zero) &&
                        depth.Equals(Vector2.zero);
                    string row = string.Join("|", "AR", legacy ? "1" : "2", slot.Kind, candidate.Path.Replace('\\', '/'),
                        F(bounds.min.x), F(bounds.min.y), F(bounds.min.z), F(bounds.size.x), F(bounds.size.y), F(bounds.size.z));
                    if (!legacy)
                        row += "|" + string.Join("|", F(module.Weight), F(fit.x), F(fit.y), F(depth.x), F(depth.y));
                    lines.Add(row);
                    arcadeCount++;
                }
            }
            string payload = string.Join("\n", lines);
            using SHA256 sha = SHA256.Create();
            string digest = string.Concat(sha.ComputeHash(Encoding.UTF8.GetBytes(payload))
                .Select(value => value.ToString("x2", CultureInfo.InvariantCulture)));
            return new StreetBuildingCompiledStyle(payload, digest, rows.Count + arcadeCount);
        }

    }
}
#endif
