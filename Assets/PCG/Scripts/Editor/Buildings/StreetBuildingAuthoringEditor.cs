#if UNITY_EDITOR
using System;
using HoudiniEngineUnity;
using PCGBike.Buildings;
using Unity.Profiling;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    // HEU 通过 Editor.CreateCachedEditor 绘制参数。旧场景的参数树可能来自早期 HDA，
    // 因此在绘制入口识别资产，保留序列化缓存、预设和 Cook 输入。
    [CustomEditor(typeof(HEU_Parameters))]
    [UnityEngine.Rendering.SupportedOnRenderPipeline(typeof(UnityEngine.Rendering.Universal.UniversalRenderPipelineAsset))]
    public sealed class StreetBuildingNativeParameterEditor : UnityEditor.Editor
    {
        private UnityEditor.Editor pluginEditor;

        internal static bool ShowsAuthoringHint(HEU_Parameters parameters)
        {
            var asset = parameters.ParentAsset;
            return asset != null && asset.Parameters == parameters && StreetBuildingRecook.IsStreetBuilding(asset);
        }

        public override void OnInspectorGUI()
        {
            if (ShowsAuthoringHint((HEU_Parameters)target))
            {
                EditorGUILayout.HelpBox("请在 Unity 的 StreetBuilding Authoring 面板编辑建筑。", MessageType.Info);
                return;
            }

            // 其他 HDA 和可编辑曲线沿用插件自己的参数控件与生命周期。
            CreateCachedEditor(target, typeof(HEU_ParameterUI), ref pluginEditor);
            pluginEditor.OnInspectorGUI();
        }

        private void OnDisable()
        {
            if (pluginEditor != null) DestroyImmediate(pluginEditor);
        }
    }

    [CustomEditor(typeof(StreetBuildingAuthoring))]
    public sealed class StreetBuildingAuthoringEditor : UnityEditor.Editor
    {
        private static readonly ProfilerMarker InspectorDraw = new("StreetBuilding.Inspector");
        private readonly StreetBuildingParameterPanel panel = new();
        private StreetBuildingAuthoring observedAuthor;

        private void OnEnable()
        {
            observedAuthor = target as StreetBuildingAuthoring;
            if (observedAuthor == null) return;
            StreetBuildingPanelState.Changed += OnStateChanged;
            StreetBuildingPanelState.Watch(observedAuthor);
        }

        private void OnDisable()
        {
            StreetBuildingPanelState.Changed -= OnStateChanged;
            panel.EndDrag();
            if (observedAuthor != null) StreetBuildingPanelState.Unwatch(observedAuthor);
        }

        private void OnStateChanged(StreetBuildingAuthoring author)
        {
            if (author == observedAuthor) Repaint();
        }

        public override bool RequiresConstantRepaint()
        {
            if (observedAuthor == null) return false;
            var state = StreetBuildingPanelState.Get(observedAuthor);
            return state.Requested || state.Cooking;
        }
        public override void OnInspectorGUI()
        {
            using var measurement = InspectorDraw.Auto();
            serializedObject.Update();
            EditorGUILayout.LabelField("风格 / Style", EditorStyles.boldLabel);
            EditorGUILayout.PropertyField(serializedObject.FindProperty("_fixedStyleConfig"),
                new GUIContent("固定风格配置 / Fixed StyleConfig"));
            bool styleChanged = serializedObject.ApplyModifiedProperties();

            StreetBuildingAuthoring authoring = (StreetBuildingAuthoring)target;
            if (styleChanged) StreetBuildingPanelState.Observe(authoring);
            StreetBuildingMobilePrefab.DrawSettings(authoring);
            panel.Draw(authoring);
            if (!string.IsNullOrEmpty(authoring.MissingModuleSummary))
                EditorGUILayout.HelpBox("自动缺项占位（上次成功应用）：\n" + authoring.MissingModuleSummary, MessageType.Info);
            StreetBuildingStyleConfig style = authoring.ResolveStyle();
            var root = authoring.GetComponent<HEU_HoudiniAssetRoot>();
            var asset = root?.HoudiniAsset;
            if (!string.IsNullOrEmpty(authoring.LastCookDiagnostic)
                && authoring.LastCookDiagnostic.Contains("实际首层：住宅")
                && authoring.LastCookDiagnostic.Contains("入户门 0"))
                EditorGUILayout.HelpBox("当前实际用途为住宅，且住宅入户门已关闭；商业门数不会在住宅首层生成门。需要商铺时将本实例首层用途设为“商业”并 Recook。",
                    MessageType.Warning);
            if (StreetBuildingPanelState.ObservedInt(authoring, "rear_facade_mode", -1) == 0)
                EditorGUILayout.HelpBox("后立面当前关闭：额外商业门只能在可用的左、右立面抽取。开启后立面后才会参与后门抽取。",
                    MessageType.Info);
            int automatic = StreetBuildingPanelState.ObservedInt(authoring, "site_source_auto", -1);
            var siteInput = asset?.GetInputNodeByIndex(0);
            string resolvedSite = siteInput != null && siteInput.GetConnectedInputCount() > 0
                ? "输入地块（有效性由 Cook 检查）" : "独栋（宽度、进深和轮廓参数）";
            if (automatic == 0)
            {
                EditorGUILayout.HelpBox("旧实例使用手动地块来源。按当前连接迁移后：" + resolvedSite + "。无效输入报错。", MessageType.Info);
                using (new EditorGUI.DisabledScope(!StreetBuildingPanelState.Get(authoring).Valid))
                    if (GUILayout.Button("迁移为自动地块来源"))
                        StreetBuildingParameterPanel.Edit(asset, "site_source_auto", 1);
            }
            else if (automatic == 1)
                EditorGUILayout.HelpBox("地块来源：自动 → " + resolvedSite, MessageType.Info);
            if (style != null)
            {
                if (GUILayout.Button("完整建筑检查"))
                    EditorUtility.DisplayDialog("完整建筑检查", StreetBuildingStyleValidator.Validate(style, true).ToString(), "确定");
            }
            EditorGUILayout.HelpBox(style == null
                    ? "必须为当前 HDA 显式指定 StyleConfig。"
                    : $"当前风格：{style.name}\n点击生成以应用当前请求。",
                style == null ? MessageType.Error : MessageType.Info);

            using (new EditorGUI.DisabledScope(style == null))
            using (new EditorGUILayout.HorizontalScope())
            {
                if (GUILayout.Button("验证 / Validate")) Validate(authoring, style);
                if (GUILayout.Button("编译预览 / Compile Preview")) CompilePreview(authoring, style);
                if (GUILayout.Button("定位 StyleConfig")) EditorGUIUtility.PingObject(style);
            }
            if (!string.IsNullOrEmpty(authoring.LastAppliedPayloadSha256))
                EditorGUILayout.HelpBox("最后 Style Payload SHA-256:\n" + authoring.LastAppliedPayloadSha256,
                    MessageType.None);
            if (!string.IsNullOrEmpty(authoring.LastCookDiagnostic))
            {
                var state = StreetBuildingPanelState.Get(authoring);
                bool failed = asset?.LastCookResult == HEU_AssetCookResultWrapper.ERRORED || !string.IsNullOrEmpty(state.Error);
                EditorGUILayout.HelpBox("Cook 诊断：\n" + StreetBuildingRecook.FormatCookState(
                    authoring.LastCookDiagnostic, state.Valid, state.Cooking || state.Requested, failed), MessageType.Info);
            }
        }

        private static void Validate(StreetBuildingAuthoring authoring, StreetBuildingStyleConfig style)
        {
            string result = StreetBuildingStyleApplier.Validate(style);
            if (string.IsNullOrEmpty(result)) Debug.Log("StreetBuilding StyleConfig validation PASS.", authoring);
            else Debug.LogError(result, authoring);
        }

        private static void CompilePreview(StreetBuildingAuthoring authoring, StreetBuildingStyleConfig style)
        {
            try
            {
                StreetBuildingCompiledStyle compiled = StreetBuildingStyleCompiler.Compile(style);
                Debug.Log($"StreetBuilding style compile PASS\n{compiled.ModuleCount} modules / {compiled.Sha256}\n"
                          + compiled.Payload, authoring);
            }
            catch (Exception exception) { Debug.LogError("StreetBuilding style compile failed.\n" + exception, authoring); }
        }

    }
}
#endif
