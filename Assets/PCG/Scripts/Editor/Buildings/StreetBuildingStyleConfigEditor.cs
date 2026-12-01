#if UNITY_EDITOR
using System;
using System.Linq;
using System.Collections.Generic;
using PCGBike.Buildings;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    [CustomEditor(typeof(StreetBuildingStyleConfig))]
    public sealed class StreetBuildingStyleConfigEditor : UnityEditor.Editor
    {
        private readonly HashSet<string> _advanced = new();
        private string _auditReport;
        private bool _audited;
        private string _missingFocusPath;
        private bool _scrollToMissing;
        private static readonly (string Property, string Label)[] Groups =
        {
            ("_ground", "首层"),
            ("_upper", "上层"),
            ("_roof", "屋顶"),
        };

        public override void OnInspectorGUI()
        {
            var currentStyle = (StreetBuildingStyleConfig)target;
            if (currentStyle.Ground.Enumerate(StreetBuildingFloorMask.Ground).Any(x => x.Group == StreetBuildingModuleGroup.SideRear)
                || currentStyle.Upper.Enumerate(StreetBuildingFloorMask.Upper).Any(x => x.Group == StreetBuildingModuleGroup.SideRear))
            {
                Undo.RecordObject(currentStyle, "迁移统一墙面");
                if (currentStyle.MigrateGroundWalls() | currentStyle.MigrateUpperWalls()) EditorUtility.SetDirty(currentStyle);
            }
            serializedObject.Update();
            if (((StreetBuildingStyleConfig)target).NeedsLayerMigration)
            {
                EditorGUILayout.HelpBox("此风格需要迁移为首层 / 上层 / 屋顶配置。", MessageType.Info);
                if (GUILayout.Button("迁移当前风格（保留 Prefab 引用）"))
                    StreetBuildingLayerMigration.Migrate((StreetBuildingStyleConfig)target);
                return;
            }
            EditorGUILayout.LabelField("风格总配置", EditorStyles.boldLabel);
            EditorGUILayout.PropertyField(serializedObject.FindProperty("_cellWidth"), new GUIContent("单元宽度 (m)"));
            var arcadeCandidates = StreetBuildingStyleValidator.InspectArcadeModules(currentStyle);

            foreach ((string property, string label) in Groups)
            {
                EditorGUILayout.Space(4);
                var layer = serializedObject.FindProperty(property);
                int count = StreetBuildingModuleAuthoring.Lists.Sum(n => layer.FindPropertyRelative(n).arraySize);
                if (property == "_ground") count += arcadeCandidates.Count;
                layer.isExpanded = EditorGUILayout.Foldout(layer.isExpanded, $"{label} · {count} 个模块", true);
                if (!layer.isExpanded) continue;
                EditorGUI.indentLevel++;
                if (property != "_roof")
                    EditorGUILayout.PropertyField(layer.FindPropertyRelative("_height"), new GUIContent("楼层高度 (m)"));
                else
                    EditorGUILayout.PropertyField(serializedObject.FindProperty("_halfBayParapetCorners"),
                        new GUIContent("女儿墙半格转角", "阴阳角两臂各长半格，直件在格线居中拼接。仅用于配套模块。"));
                foreach (var field in new[] { ("_facade", "正面墙面 / 门窗"), ("_sideRear", "侧墙 / 背墙"),
                             ("_corners", "阴角 / 阳角"), ("_trim", "柱 / 腰线 / 檐口"),
                             ("_roofSurface", "屋面 / 女儿墙及转角"), ("_attachments", "配件") })
                {
                    var list = layer.FindPropertyRelative(field.Item1);
                    if (property != "_roof" && field.Item1 == "_sideRear") continue;
                    if (property == "_roof" && (field.Item1 is "_facade" or "_sideRear" or "_corners") && list.arraySize == 0) continue;
                    if (property != "_roof" && field.Item1 == "_roofSurface" && list.arraySize == 0) continue;
                    DrawModules(list, property, field.Item1,
                        property != "_roof" && field.Item1 == "_facade" ? "墙面 / 门窗" : field.Item2);
                    if (property == "_ground" && field.Item1 == "_facade")
                        DrawArcadeModules(layer.FindPropertyRelative("_arcade"), currentStyle, arcadeCandidates);
                }
                EditorGUI.indentLevel--;
            }
            if (serializedObject.ApplyModifiedProperties())
            {
                InvalidateAudit();
                arcadeCandidates = StreetBuildingStyleValidator.InspectArcadeModules(currentStyle);
            }

            StreetBuildingStyleConfig style = (StreetBuildingStyleConfig)target;
            string arcadeMissing = StreetBuildingStyleValidator.MissingArcadePrefabMessage(arcadeCandidates);
            if (!string.IsNullOrEmpty(arcadeMissing))
                EditorGUILayout.HelpBox(arcadeMissing, MessageType.Warning);
            var modules = style.EnumerateModules().ToArray();
            int total = modules.Length + arcadeCandidates.Count;
            int enabled = modules.Count(item => item.Module != null && item.Module.Enabled)
                + arcadeCandidates.Count(item => item.Module?.Enabled == true);
            int missing = modules.Count(item => item.Module == null || (item.Module.Enabled && item.Module.Prefab == null))
                + arcadeCandidates.Count(item => item.Module == null || (item.Module.Enabled && item.Module.Prefab == null));
            EditorGUILayout.HelpBox($"模块总数 {total} / 启用 {enabled} / 启用但缺失 Prefab {missing} / " +
                $"骑楼用途可用 {UsableRoleCount(arcadeCandidates)}/{StreetBuildingStyleValidator.ArcadeSlots.Count}",
                missing == 0 ? MessageType.Info : MessageType.Error);

            using (new EditorGUILayout.HorizontalScope())
            {
                if (GUILayout.Button("定位首个缺失模块")) LocateFirstMissing(style);
            }
            using (new EditorGUILayout.HorizontalScope())
            {
                if (GUILayout.Button("校验配置")) LogValidation(style);
                if (GUILayout.Button("查看编译结果")) CompilePreview(style);
            }
            if (GUILayout.Button("配置审计（只读）")) Audit();
            if (!string.IsNullOrEmpty(_auditReport))
                EditorGUILayout.HelpBox(_auditReport, MessageType.Info);
            using (new EditorGUI.DisabledScope(!_audited))
                if (GUILayout.Button("修复可确定的问题（支持撤销）"))
                {
                    int fixedCount = StreetBuildingModuleAuthoring.Repair(serializedObject);
                    Audit();
                    _auditReport = $"已修复 {fixedCount} 项；未自动保存。\n" + _auditReport;
                }
        }

        private static int UsableRoleCount(IReadOnlyList<StreetBuildingArcadeCandidate> candidates) =>
            candidates.Where(candidate => candidate.IsUsable).Select(candidate => candidate.Module.Role).Distinct().Count();

        private static string ArcadeRoleName(int role) =>
            StreetBuildingStyleValidator.ArcadeSlots.FirstOrDefault(slot => (int)slot.Role == role).Label
                ?? $"未知 ({role})";

        private void DrawArcadeModules(SerializedProperty arcade, StreetBuildingStyleConfig style,
            IReadOnlyList<StreetBuildingArcadeCandidate> candidates)
        {
            int total = StreetBuildingStyleValidator.ArcadeSlots.Count;
            arcade.isExpanded = EditorGUILayout.Foldout(arcade.isExpanded,
                $"骑楼构件 · {candidates.Count} 条模块 · {UsableRoleCount(candidates)}/{total} 种用途可用", true);
            if (!arcade.isExpanded) return;
            using var indent = new EditorGUI.IndentLevelScope();
            if (style.NeedsArcadeMigration)
            {
                DrawMissingFocus(arcade.propertyPath);
                EditorGUILayout.HelpBox("当前素材仍存放在旧版字段。本组显示现有 Prefab，迁移后可编辑。", MessageType.Info);
                if (GUILayout.Button("迁移骑楼构件（保留 Prefab 引用）"))
                {
                    serializedObject.ApplyModifiedProperties();
                    StreetBuildingLayerMigration.MigrateArcade(style);
                    serializedObject.Update();
                    InvalidateAudit();
                    GUIUtility.ExitGUI();
                }
                using (new EditorGUI.DisabledScope(true))
                    foreach (var candidate in candidates)
                        if (candidate.Module != null)
                            EditorGUILayout.ObjectField(ArcadeRoleName((int)candidate.Module.Role),
                                candidate.Module.Prefab, typeof(GameObject), false);
                return;
            }

            var list = arcade.FindPropertyRelative("_modules");
            int[] roles = StreetBuildingStyleValidator.ArcadeSlots.Select(slot => (int)slot.Role).ToArray();
            for (int index = 0; index < list.arraySize; index++)
            {
                var entry = list.GetArrayElementAtIndex(index);
                var prefab = entry.FindPropertyRelative("_prefab");
                var role = entry.FindPropertyRelative("_role");
                var enabled = entry.FindPropertyRelative("_enabled");
                var weight = entry.FindPropertyRelative("_weight");
                using var row = new EditorGUILayout.VerticalScope(EditorStyles.helpBox);
                DrawMissingFocus(entry.propertyPath);
                if (DrawModuleHeader(list, index, entry, prefab, enabled)) return;
                EditorGUILayout.LabelField($"{ArcadeRoleName(role.intValue)} · 权重 {weight.floatValue:0.###}" +
                    (enabled.boolValue ? "" : " · 已停用"), EditorStyles.miniLabel);
                var candidate = candidates[index];
                foreach (string issue in candidate.Report.Errors)
                    EditorGUILayout.HelpBox(issue, MessageType.Warning);
                if (!entry.isExpanded) continue;

                EditorGUILayout.PropertyField(prefab, new GUIContent("模块 Prefab"));
                Popup(role, "模块用途", roles, ArcadeRoleName);
                EditorGUILayout.PropertyField(weight, new GUIContent("随机选中权重",
                    "满足整栋安装条件的同用途素材之间的相对权重。每栋按用途选一次。"));
                bool advanced = EditorGUILayout.Foldout(_advanced.Contains(entry.propertyPath), "高级约束", true);
                if (advanced) _advanced.Add(entry.propertyPath); else _advanced.Remove(entry.propertyPath);
                if (advanced && roles.Contains(role.intValue))
                    DrawArcadeConstraints(entry, StreetBuildingStyleValidator.ArcadeSlots[role.intValue], candidate);
            }

            foreach (var slot in StreetBuildingStyleValidator.ArcadeSlots)
            {
                string issue = StreetBuildingStyleValidator.ArcadeCoverageIssue(slot, candidates);
                if (string.IsNullOrEmpty(issue)) continue;
                DrawMissingFocus(MissingArcadeRolePath(list, slot.Role));
                using var status = new EditorGUILayout.HorizontalScope();
                EditorGUILayout.HelpBox(issue, MessageType.Warning);
                if (GUILayout.Button("添加" + slot.Label, GUILayout.Width(95)))
                {
                    AddArcadeModule(arcade, list, slot.Role);
                    return;
                }
            }

            if (GUILayout.Button("添加骑楼模块"))
            {
                var menu = new GenericMenu();
                foreach (var slot in StreetBuildingStyleValidator.ArcadeSlots)
                    menu.AddItem(new GUIContent(slot.Label), false, () =>
                    {
                        serializedObject.Update();
                        var config = serializedObject.FindProperty("_ground").FindPropertyRelative("_arcade");
                        AddArcadeModule(config, config.FindPropertyRelative("_modules"), slot.Role);
                        if (serializedObject.ApplyModifiedProperties()) InvalidateAudit();
                        Repaint();
                    });
                menu.ShowAsContext();
            }
        }

        private static string MissingArcadeRolePath(SerializedProperty list, StreetBuildingArcadeRole role) =>
            $"{list.propertyPath}.missing.{(int)role}";

        private static void AddArcadeModule(SerializedProperty arcade, SerializedProperty list, StreetBuildingArcadeRole role)
        {
            arcade.FindPropertyRelative("_listMigrated").boolValue = true;
            int index = list.arraySize;
            list.InsertArrayElementAtIndex(index);
            var entry = list.GetArrayElementAtIndex(index);
            entry.FindPropertyRelative("_prefab").objectReferenceValue = null;
            entry.FindPropertyRelative("_role").intValue = (int)role;
            entry.FindPropertyRelative("_enabled").boolValue = true;
            entry.FindPropertyRelative("_weight").floatValue = 1f;
            entry.FindPropertyRelative("_fitRange").vector2Value = Vector2.zero;
            entry.FindPropertyRelative("_depthRange").vector2Value = Vector2.zero;
            entry.isExpanded = true;
        }

        private static void DrawArcadeConstraints(SerializedProperty entry, StreetBuildingArcadeSlot slot,
            StreetBuildingArcadeCandidate candidate)
        {
            EditorGUILayout.LabelField(slot.Placement, EditorStyles.wordWrappedLabel);
            Bounds bounds = candidate.Bounds;
            if (candidate.Module?.Enabled == false)
                StreetBuildingStyleValidator.TryGetLocalBounds(candidate.Module.Prefab, out bounds);
            EditorGUILayout.LabelField("模型尺寸 (m)", bounds.size.Equals(Vector3.zero) ? "—"
                : $"宽 X {bounds.size.x:0.###} / 高 Y {bounds.size.y:0.###} / 深 Z {bounds.size.z:0.###}");
            string Limit(float size) => size > 0f ? size.ToString("0.###") : "—";
            EditorGUILayout.LabelField("安装尺寸上限 (m)",
                $"宽 X {Limit(slot.MaxSize.x)} / 高 Y {Limit(slot.MaxSize.y)} / 深 Z {Limit(slot.MaxSize.z)}");
            DrawArcadeRange(entry.FindPropertyRelative("_fitRange"),
                slot.Role == StreetBuildingArcadeRole.Column ? "可适配净高 (m)" : "可适配跨宽 (m)");
            if (slot.Role is StreetBuildingArcadeRole.Soffit or StreetBuildingArcadeRole.Paving)
                DrawArcadeRange(entry.FindPropertyRelative("_depthRange"), "可适配廊深 (m)");
        }

        private static void DrawArcadeRange(SerializedProperty property, string label)
        {
            var title = new GUIContent(label, "作用于本栋全部安装位置。最大值为 0 时不限上限。");
            Rect rect = EditorGUILayout.GetControlRect();
            using var propertyScope = new EditorGUI.PropertyScope(rect, title, property);
            rect = EditorGUI.PrefixLabel(rect, title);
            using var indent = new EditorGUI.IndentLevelScope(-EditorGUI.indentLevel);
            Vector2 range = property.vector2Value;
            float fieldWidth = Mathf.Max(1f, (rect.width - 8f) * .5f);
            float labelWidth = EditorGUIUtility.labelWidth;
            EditorGUIUtility.labelWidth = 33f;
            EditorGUI.BeginChangeCheck();
            float minimum = EditorGUI.FloatField(new Rect(rect.x, rect.y, fieldWidth, rect.height), "最小", range.x);
            float maximum = EditorGUI.FloatField(new Rect(rect.x + fieldWidth + 8f, rect.y, fieldWidth, rect.height), "最大", range.y);
            if (EditorGUI.EndChangeCheck()) property.vector2Value = new Vector2(minimum, maximum);
            EditorGUIUtility.labelWidth = labelWidth;
        }

        private void DrawMissingFocus(string path)
        {
            if (_missingFocusPath != path) return;
            EditorGUILayout.LabelField("已定位的缺失项", EditorStyles.boldLabel);
            if (Event.current.type != EventType.Repaint) return;
            var rect = GUILayoutUtility.GetLastRect();
            EditorGUI.DrawRect(new Rect(rect.x, rect.y, 3f, rect.height), new Color(1f, .66f, .16f));
            if (_scrollToMissing)
            {
                GUI.ScrollTo(rect);
                _scrollToMissing = false;
            }
        }

        private void InvalidateAudit()
        {
            _audited = false;
            _auditReport = null;
            _missingFocusPath = null;
            _scrollToMissing = false;
        }

        private void Audit()
        {
            serializedObject.Update();
            var style = (StreetBuildingStyleConfig)target;
            var lines = StreetBuildingModuleAuthoring.Audit(serializedObject).Select(issue =>
                $"{issue.Path}: {issue.Message}" + (issue.Fix != null ? " [可修复]" : " [需手动处理]")).ToList();
            var candidates = StreetBuildingStyleValidator.InspectArcadeModules(style);
            foreach (var candidate in candidates)
                lines.AddRange(candidate.Report.Errors.Select(error =>
                    $"首层 / 骑楼构件 [{candidate.Index + 1}] {error} [需手动处理]"));
            string missing = StreetBuildingStyleValidator.MissingArcadePrefabMessage(candidates);
            if (!string.IsNullOrEmpty(missing)) lines.Add(missing);
            _auditReport = lines.Count == 0 ? "未发现配置问题。" : string.Join("\n", lines);
            _audited = true;
        }

        private void DrawModules(SerializedProperty list, string layer, string group, string label)
        {
            int[] roles = StreetBuildingModuleAuthoring.Roles(layer, group);
            list.isExpanded = EditorGUILayout.Foldout(list.isExpanded, $"{label} ({list.arraySize})", true);
            if (!list.isExpanded) return;
            float cell = serializedObject.FindProperty("_cellWidth").floatValue;
            for (int i = 0; i < list.arraySize; i++)
            {
                var e = list.GetArrayElementAtIndex(i);
                var prefab = e.FindPropertyRelative("_prefab");
                var role = e.FindPropertyRelative("_moduleRole");
                var width = e.FindPropertyRelative("_widthSpan");
                var weight = e.FindPropertyRelative("_weight");
                var enabled = e.FindPropertyRelative("_enabled");
                using (new EditorGUILayout.VerticalScope(EditorStyles.helpBox))
                {
                    DrawMissingFocus(e.propertyPath);
                    if (DrawModuleHeader(list, i, e, prefab, enabled)) break;
                    EditorGUILayout.LabelField($"{StreetBuildingModuleAuthoring.RoleName(role.intValue)} · 宽 {width.intValue} 格 ({width.intValue * cell:0.##}m) · 权重 {weight.floatValue:0.##}" +
                        (enabled.boolValue ? "" : " · 已停用"), EditorStyles.miniLabel);
                    if (!roles.Contains(role.intValue))
                        EditorGUILayout.HelpBox("当前用途不属于本分组，已有值已保留。请选择有效用途或手动调整所属分组。", MessageType.Warning);
                    if (!e.isExpanded) continue;
                    EditorGUILayout.PropertyField(prefab, new GUIContent("模块 Prefab", "参与生成的 Prefab 或 FBX Model Prefab。复合几何在 Prefab 内组织。"));
                    Popup(role, "模块用途", roles, StreetBuildingModuleAuthoring.RoleName);
                    EditorGUILayout.PropertyField(width, new GUIContent("横向占用格数", "模块在立面横向占用的网格数量；实际宽度 = 格数 × 单元宽度。"));
                    EditorGUILayout.PropertyField(weight, new GUIContent("随机选中权重", "同层、同用途且满足尺寸与立面条件的候选项之间的相对权重。不是生成数量或百分比。"));
                    if (role.intValue is 16 or 18 or 23)
                    {
                        EditorGUILayout.PropertyField(e.FindPropertyRelative("_attachmentSubtype"),
                            new GUIContent("附件素材子类型", "显式素材语义；Generic 保持旧生成行为。水塔/烟囱/梯段/管件不得按文件名猜测。"));
                        EditorGUILayout.PropertyField(e.FindPropertyRelative("_connectionHeight"),
                            new GUIContent("竖向连接高度 (m)", "源件连接基准的高度差；梯段或直管必须大于零。不是层高覆盖；仅显式管道长度规范允许直段轴向适配。"));
                    }
                    string key = e.propertyPath;
                    bool expanded = EditorGUILayout.Foldout(_advanced.Contains(key), "高级约束", true);
                    if (expanded) _advanced.Add(key); else _advanced.Remove(key);
                    if (!expanded) continue;
                    if (role.intValue is 1 or 3 or 24 or 25 or 26)
                        EditorGUILayout.PropertyField(e.FindPropertyRelative("_style3Anchors"),
                            new GUIContent("命名局部锚点", "素材几何规格（米）：lamp_left/right、opening_min/max、threshold、mount。阳台可选 solid_0..2_min/max 分体实体盒（须覆盖全部三角形）及 wall_contact_min/max 墙面接触区；不填写时使用整件 Bounds 保守避让。"), true);
                    if (role.intValue is 0 or 1 or 3 or 14 or 15)
                    {
                        var useMount = e.FindPropertyRelative("_hasAttachmentMount");
                        EditorGUILayout.PropertyField(useMount, new GUIContent("显式局部挂点", "素材连接规格；未设置时使用实际包围盒推导。"));
                        if (useMount.boolValue)
                            EditorGUILayout.PropertyField(e.FindPropertyRelative("_attachmentMount"), new GUIContent("局部挂点 (m)"));
                    }
                    if (role.intValue == 23)
                    {
                        var useConnections = e.FindPropertyRelative("_hasConnectionPoints");
                        EditorGUILayout.PropertyField(useConnections, new GUIContent("显式管道端点"));
                        if (useConnections.boolValue)
                            foreach (string field in new[] { "_connectionStart", "_connectionEnd", "_connectionRadius", "_connectionLengthRange" })
                                EditorGUILayout.PropertyField(e.FindPropertyRelative(field));
                    }
                    var height = e.FindPropertyRelative("_heightType");
                    string[] heights = { "跟随首层高度", "跟随标准层高度", "固定高度", "使用 Prefab 包围盒" };
                    Popup(height, "高度适配方式", StreetBuildingModuleAuthoring.Heights(layer, role.intValue),
                        v => v >= 0 && v < heights.Length ? heights[v] : $"未知 ({v})");
                    if (height.intValue == 2)
                        EditorGUILayout.PropertyField(e.FindPropertyRelative("_absoluteHeight"), new GUIContent("固定高度 (m)", "声明模块高度，用于尺寸校验与候选匹配；不表示自动缩放模型。"));
                    else
                        EditorGUILayout.LabelField("高度来源", height.intValue == 3 ? "模型自身包围盒" :
                            serializedObject.FindProperty((height.intValue == 0 ? "_ground" : "_upper") + "._height").floatValue.ToString("0.##") + " m");
                    if (role.intValue is not (18 or 19 or 9 or 20 or 21))
                        DrawFacades(e.FindPropertyRelative("_allowedFacades"), StreetBuildingModuleAuthoring.Facades(role.intValue));
                    else EditorGUILayout.LabelField("放置范围", "屋顶（由所在分组决定）");
                    using (new EditorGUI.DisabledScope(true))
                        EditorGUILayout.PropertyField(e.FindPropertyRelative("_depthSpan"),
                            new GUIContent("进深占格（预留）", "保留旧数据兼容；当前面板不提供编辑。此字段不是模型厚度。"));
                }
            }
            using (new EditorGUI.DisabledScope(roles.Length == 0))
                if (GUILayout.Button("添加" + label + "模块"))
                {
                    int index = list.arraySize;
                    list.InsertArrayElementAtIndex(index);
                    var entry = list.GetArrayElementAtIndex(index);
                    StreetBuildingModuleAuthoring.Initialize(entry, layer, roles[0]);
                    entry.isExpanded = true;
                }
        }

        private static bool DrawModuleHeader(SerializedProperty list, int index, SerializedProperty entry,
            SerializedProperty prefab, SerializedProperty enabled)
        {
            using var row = new EditorGUILayout.HorizontalScope();
            // Use separate rectangles so nested indent does not push the foldout into the toggle.
            Rect header = EditorGUILayout.GetControlRect();
            using (new EditorGUI.IndentLevelScope(-EditorGUI.indentLevel))
            {
                EditorGUI.PropertyField(new Rect(header.x, header.y, 18, header.height),
                    enabled, new GUIContent(string.Empty, "参与生成"));
                Rect foldout = new Rect(header.x + 40, header.y, Mathf.Max(0, header.width - 40), header.height);
                entry.isExpanded = EditorGUI.Foldout(foldout, entry.isExpanded,
                    prefab.objectReferenceValue != null ? prefab.objectReferenceValue.name : "未指定 Prefab", true);
            }
            using (new EditorGUI.DisabledScope(index == 0))
                if (GUILayout.Button("↑", GUILayout.Width(24))) { list.MoveArrayElement(index, index - 1); return true; }
            using (new EditorGUI.DisabledScope(index == list.arraySize - 1))
                if (GUILayout.Button("↓", GUILayout.Width(24))) { list.MoveArrayElement(index, index + 1); return true; }
            if (!GUILayout.Button("−", GUILayout.Width(24))) return false;
            list.DeleteArrayElementAtIndex(index);
            return true;
        }

        private static void Popup(SerializedProperty property, string label, int[] values, Func<int, string> name)
        {
            // 未知旧值保留为可见项；只在明确交互后写入，避免 Repaint 隐式迁移。
            var options = values.Contains(property.intValue) ? values : new[] { property.intValue }.Concat(values).ToArray();
            var labels = options.Select(v => new GUIContent(name(v) + (values.Contains(v) ? "" : "（旧值，需调整）"),
                property.name == "_moduleRole" ? ((StreetBuildingModuleRole)v).ToString() : name(v))).ToArray();
            EditorGUI.BeginChangeCheck();
            int index = EditorGUILayout.Popup(new GUIContent(label), Array.IndexOf(options, property.intValue), labels);
            if (EditorGUI.EndChangeCheck() && index >= 0) property.intValue = options[index];
        }

        internal static void DrawFacades(SerializedProperty property, int allowed)
        {
            string[] labels = { "主正面", "次正面", "侧面", "背面", "临街侧面（首层转角）" };
            EditorGUILayout.LabelField(new GUIContent("可用立面", "限制候选模块可放置的立面；实际生成还受用途与生成规则约束。"));
            for (int bit = 0; bit < labels.Length; bit++)
            {
                int flag = 1 << bit;
                if ((allowed & flag) == 0) continue;
                EditorGUI.BeginChangeCheck();
                bool value = EditorGUILayout.ToggleLeft(labels[bit], (property.intValue & flag) != 0);
                if (EditorGUI.EndChangeCheck()) property.intValue = value ? property.intValue | flag : property.intValue & ~flag;
            }
            if ((property.intValue & allowed) == 0 || (property.intValue & ~allowed) != 0)
                EditorGUILayout.HelpBox("已有立面范围与用途不匹配。配置审计可列出可修复项。", MessageType.Warning);
        }

        private void LocateFirstMissing(StreetBuildingStyleConfig style)
        {
            _missingFocusPath = null;
            var ground = serializedObject.FindProperty("_ground");
            var arcade = ground.FindPropertyRelative("_arcade");
            var arcadeList = arcade.FindPropertyRelative("_modules");
            var candidates = StreetBuildingStyleValidator.InspectArcadeModules(style);
            var missingEntry = candidates.FirstOrDefault(candidate => candidate.Module?.Enabled == true &&
                candidate.Module.Prefab == null);
            if (missingEntry != null && !style.NeedsArcadeMigration)
            {
                Focus(ground, arcade, arcadeList.GetArrayElementAtIndex(missingEntry.Index));
                return;
            }
            foreach (var slot in StreetBuildingStyleValidator.ArcadeSlots)
            {
                if (string.IsNullOrEmpty(StreetBuildingStyleValidator.ArcadeCoverageIssue(slot, candidates))) continue;
                var affected = candidates.FirstOrDefault(candidate => candidate.Module?.Role == slot.Role);
                if (affected != null && !style.NeedsArcadeMigration)
                    Focus(ground, arcade, arcadeList.GetArrayElementAtIndex(affected.Index));
                else
                {
                    Focus(ground, arcade, arcade);
                    if (!style.NeedsArcadeMigration) _missingFocusPath = MissingArcadeRolePath(arcadeList, slot.Role);
                }
                return;
            }
            foreach (var (property, _) in Groups)
            {
                var layer = serializedObject.FindProperty(property);
                foreach (string listName in StreetBuildingModuleAuthoring.Lists)
                {
                    if (property != "_roof" && listName == "_sideRear") continue;
                    var list = layer.FindPropertyRelative(listName);
                    for (int i = 0; i < list.arraySize; i++)
                    {
                        var entry = list.GetArrayElementAtIndex(i);
                        if (!entry.FindPropertyRelative("_enabled").boolValue ||
                            entry.FindPropertyRelative("_prefab").objectReferenceValue != null) continue;
                        Focus(layer, list, entry);
                        return;
                    }
                }
            }
            Debug.Log("StyleConfig 没有缺失 Prefab。", style);
        }

        private void Focus(SerializedProperty layer, SerializedProperty list, SerializedProperty entry)
        {
            layer.isExpanded = true;
            list.isExpanded = true;
            entry.isExpanded = true;
            _missingFocusPath = entry.propertyPath;
            _scrollToMissing = true;
            Repaint();
        }

        private static void LogValidation(StreetBuildingStyleConfig style)
        {
            StreetBuildingStyleValidationReport report = StreetBuildingStyleValidator.Validate(style);
            string missing = StreetBuildingStyleValidator.MissingArcadePrefabMessage(style);
            string text = report + (string.IsNullOrEmpty(missing) ? "" : "\n" + missing);
            if (!report.IsValid) Debug.LogError(text, style);
            else if (!string.IsNullOrEmpty(missing)) Debug.LogWarning(text, style);
            else Debug.Log(text, style);
        }

        private static void CompilePreview(StreetBuildingStyleConfig style)
        {
            try
            {
                StreetBuildingCompiledStyle result = StreetBuildingStyleCompiler.Compile(style);
                var arcade = StreetBuildingStyleValidator.InspectArcadeModules(style).Select(candidate =>
                    candidate.Module == null ? $"[{candidate.Index + 1}] 记录缺失" :
                    $"[{candidate.Index + 1}] {ArcadeRoleName((int)candidate.Module.Role)} · 权重 {candidate.Module.Weight:0.###} · " +
                    $"{(candidate.IsUsable ? candidate.Path : candidate.Module.Enabled ? "未通过校验" : "已停用")}");
                Debug.Log($"风格编译通过 · {result.ModuleCount} 个模块 · SHA-256 {result.Sha256}\n" +
                    string.Join("\n", arcade) + "\n" + result.Payload, style);
            }
            catch (Exception exception) { Debug.LogError("风格编译失败。\n" + exception, style); }
        }
    }
}
#endif
