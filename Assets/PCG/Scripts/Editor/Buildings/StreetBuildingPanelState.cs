#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using HoudiniEngineUnity;
using PCGBike.Buildings;
using Unity.Profiling;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    [Serializable] public sealed class StreetBuildingPanelInput
    {
        public string name, value;
        public bool floating;
        public bool textual;
    }

    [Serializable] public sealed class StreetBuildingPanelResult
    {
        public int version = 1, actualUse;
        public string inputHash, completedUtc, facades, attachments, referenceAttachments, style3Attachments, style3Hosts, summary, ruleRevision;
        public bool setbackApplied;
        public string setback, setbackRequest;
        // 仅作验收，保存上次显式求值的摘要。普通 Cook 不能用当前编辑值生成新凭据。
        public string appliedPolicyHash;
        internal StreetBuildingPanelState.SetbackSelection SetbackSelection;
        public List<StreetBuildingPanelInput> inputs = new();
    }

    // 快照只用于比较和呈现；HDA 实例始终是生成参数事实源。
    // 性能关键点：仅选中实例节流检查；几何 metadata 仅在成功 Cook 后读取。
    [InitializeOnLoad]
    public static class StreetBuildingPanelState
    {
        internal const string RuleRevision = "active_fields_v2";
        internal const string ArcadeReportAttribute = "ground_arcade_report";
        internal const string SetbackReportAttribute = "setback_report";
        internal static readonly string[] SetbackModes = { "关闭", "转角露台", "立面竖槽", "L 型一翼降高" };
        internal static readonly string[] SetbackCorners = { "后左", "后右", "前左", "前右" };
        internal static readonly string[] SetbackFaces = { "正面", "左侧", "右侧", "背面" };
        internal static readonly string[] SetbackWings = { "沿宽轴伸出的翼", "沿深轴伸出的翼" };
        internal readonly struct SetbackSelection
        {
            public readonly int Mode, Floor, Width, Depth, Direction;
            public SetbackSelection(int mode, int floor, int width, int depth, int direction)
            { Mode = mode; Floor = floor; Width = width; Depth = depth; Direction = direction; }
        }
        internal sealed class State
        {
            public StreetBuildingPanelResult Result;
            public StreetBuildingAttachmentDiagnostics AttachmentDiagnostics;
            public List<StreetBuildingPanelInput> Current = new(), Submitted;
            internal Dictionary<string, HAPI_ParmInfo> ParameterInfos = new(StringComparer.Ordinal);
            internal HEU_HoudiniAsset SchemaAsset;
            internal HAPI_NodeInfo SchemaNode;
            internal long SchemaSession;
            internal int DebugMetadataEnabled;
            internal int InspectorCount;
            internal bool RefreshRequested, NodeWasAvailable;
            internal readonly HashSet<int> ObservedObjects = new();
            public readonly Dictionary<string, string> DuringCook = new();
            public readonly HashSet<string> DuringCookFloats = new();
            public readonly HashSet<string> DuringCookStrings = new();
            internal byte[] UndoPreset;
            internal int RandomUndoGroup = -1;
            public string CurrentHash, Error, ReferenceDiagnosticText, Style3DiagnosticText;
            public bool Cooking, Requested, Valid, Retained, ConnectionAvailable, NeedsResultValidation;
            public bool SetbackGenerated, PolicyGenerated;
            internal string CurrentPolicyHash, CurrentSetbackRequest;
            public StreetBuildingOutputRetention Backup;
        }
        private static readonly Dictionary<StreetBuildingAuthoring, State> States = new();
        private static double nextPoll;
        internal static event Action<StreetBuildingAuthoring> Changed;

        static StreetBuildingPanelState()
        {
            EditorApplication.update += PollInspectors;
            EditorApplication.projectChanged += RequestInspectorRefresh;
            EditorApplication.hierarchyChanged += RequestInspectorRefresh;
            ObjectChangeEvents.changesPublished += OnObjectsChanged;
            Undo.postprocessModifications += TrackNativeEdits;
        }

        internal static void Watch(StreetBuildingAuthoring author)
        {
            Get(author).InspectorCount++;
            Observe(author);
        }

        internal static void Unwatch(StreetBuildingAuthoring author)
        {
            if (States.TryGetValue(author, out var state)) state.InspectorCount--;
        }

        internal static void RequestRefresh(StreetBuildingAuthoring author)
        {
            if (author != null && States.TryGetValue(author, out var state))
                state.RefreshRequested = true;
        }

        private static void RequestInspectorRefresh()
        {
            foreach (var state in States.Values)
                if (state.InspectorCount > 0) state.RefreshRequested = true;
        }

        private static void OnObjectsChanged(ref ObjectChangeEventStream changes)
        {
            for (int i = 0; i < changes.length; i++)
            {
                int id;
                switch (changes.GetEventType(i))
                {
                    case ObjectChangeKind.ChangeGameObjectOrComponentProperties:
                        changes.GetChangeGameObjectOrComponentPropertiesEvent(i, out var sceneObject);
                        id = sceneObject.instanceId;
                        break;
                    case ObjectChangeKind.ChangeAssetObjectProperties:
                        changes.GetChangeAssetObjectPropertiesEvent(i, out var assetObject);
                        id = assetObject.instanceId;
                        break;
                    default:
                        continue;
                }
                foreach (var state in States.Values)
                    if (state.InspectorCount > 0 && state.ObservedObjects.Contains(id))
                        state.RefreshRequested = true;
            }
        }

        private static UndoPropertyModification[] TrackNativeEdits(UndoPropertyModification[] modifications)
        {
            // Native HEU Inspector 通过 SerializedObject 编辑。事件发生时只读它的缓存，
            // 捕获小于轮询间隔的编辑；无需等待／查询正在 Cook 的 HAPI。
            if (Undo.isProcessing) return modifications;
            foreach (var parameters in modifications.Select(m => m.currentValue?.target ?? m.previousValue?.target)
                         .OfType<HEU_Parameters>().Distinct())
            {
                var asset = parameters.ParentAsset;
                if (asset == null || asset.Parameters != parameters) continue;
                var owner = asset.GetComponentInParent<StreetBuildingAuthoring>(true);
                if (owner == null) continue;
                // 原生 Inspector 编辑不要求项目面板处于选中状态。
                StreetBuildingParameterTransaction.TrackUndo(parameters);
                if (!States.TryGetValue(owner, out var state)) continue;
                if (state.UndoPreset != null || state.Cooking && state.Submitted != null)
                    RecordDuringCook(state, CachedInputs(parameters));
                else state.RefreshRequested = true;
            }
            return modifications;
        }

        internal static State Get(StreetBuildingAuthoring author)
        {
            if (States.TryGetValue(author, out var state)) return state;
            state = new State { Result = ReadSnapshot(author.PanelSuccessfulResultJson) };
            if (author.LastCookDiagnostic?.StartsWith("Cook FAIL", StringComparison.Ordinal) == true)
                state.Error = "上次生成失败；结果保留状态需重新验证，上次成功记录见诊断。";
            state.NeedsResultValidation = state.Result != null && (author.PanelVerification != 3 || state.Result.ruleRevision != RuleRevision);
            if (state.Result != null)
            {
                state.AttachmentDiagnostics = StreetBuildingAttachmentDiagnostics.Parse(state.Result.attachments);
                state.ReferenceDiagnosticText = string.IsNullOrEmpty(state.Result.referenceAttachments) ? null
                    : StreetBuildingAttachmentDiagnostics.FormatReference(state.Result.referenceAttachments);
                state.Style3DiagnosticText = StreetBuildingAttachmentDiagnostics.FormatStyle3(state.Result.style3Attachments);
            }
            if (author.PanelVerification == 2) state.Error = "上次生成被会话或脚本重载中断；结果版本尚未验证，请重新生成。";
            States[author] = state;
            return state;
        }

        internal static HAPI_ParmInfo? ParameterInfo(StreetBuildingAuthoring author, string name)
            => Get(author).ParameterInfos.TryGetValue(name, out var info) ? info : null;

        internal static int ObservedInt(StreetBuildingAuthoring author, string name, int fallback = 0)
        {
            var state = Get(author);
            if (name == "debug_metadata_enabled") return state.DebugMetadataEnabled;
            var row = state.Current.Find(value => value.name == name);
            return row != null && int.TryParse(row.value, NumberStyles.Integer, CultureInfo.InvariantCulture, out int value)
                ? value : fallback;
        }

        private static readonly ProfilerMarker ObserveMarker = new("StreetBuilding.Observe");
        private static readonly ProfilerMarker ReadParameterNameMarker = new("StreetBuilding.ReadParameterName");

        private static void PollInspectors()
        {
            if (EditorApplication.timeSinceStartup < nextPoll || EditorApplication.isCompiling
                || EditorApplication.isPlayingOrWillChangePlaymode) return;
            nextPoll = EditorApplication.timeSinceStartup + .35;
            List<StreetBuildingAuthoring> dead = null;
            foreach (var pair in States)
            {
                var author = pair.Key;
                var state = pair.Value;
                if (author == null)
                {
                    (dead ??= new()).Add(author);
                    continue;
                }
                if (state.InspectorCount == 0) continue;
                var asset = author.GetComponent<HEU_HoudiniAssetRoot>()?.HoudiniAsset;
                if (state.Cooking)
                {
                    // 旧定义可在生成中保有原生 Inspector 编辑缓存。
                    if (asset != null && state.Submitted != null && state.UndoPreset == null)
                        RecordDuringCook(state, CachedInputs(asset.Parameters));
                    continue;
                }
                if (state.Requested) continue;

                // 空闲只探测连接。全量快照由用户编辑、结果回调及节点代际变化触发。
                Connection(asset, out bool available, out bool nodeAvailable);
                if (state.RefreshRequested || available != state.ConnectionAvailable || nodeAvailable != state.NodeWasAvailable
                    || (nodeAvailable && !MatchesSchema(state, asset, asset.NodeInfo)))
                    ObserveConnected(author, asset, available, nodeAvailable);
            }
            if (dead == null) return;
            foreach (var author in dead)
            {
                States[author].Backup?.Dispose();
                States.Remove(author);
            }
        }

        private static void Connection(HEU_HoudiniAsset asset, out bool available, out bool nodeAvailable)
        {
            var session = asset?.GetAssetSession(false);
            // 使用 HEU 已校验的会话。节点可能在 SessionSync 中被删除，而 Unity 仍保留旧 ID。
            nodeAvailable = session != null && asset.AssetID >= 0
                && session.IsNodeValid(asset.AssetID, asset.NodeInfo.uniqueHoudiniNodeId);
            available = session != null || HEU_SessionManager.GetDefaultSession()?.IsSessionValid() == true;
        }

        internal static void Observe(StreetBuildingAuthoring author)
        {
            var asset = author.GetComponent<HEU_HoudiniAssetRoot>()?.HoudiniAsset;
            var state = Get(author);
            if (state.Cooking)
            {
                if (asset != null && state.Submitted != null && state.UndoPreset == null)
                    RecordDuringCook(state, CachedInputs(asset.Parameters));
                return;
            }
            Connection(asset, out bool available, out bool nodeAvailable);
            ObserveConnected(author, asset, available, nodeAvailable);
        }

        private static void ObserveConnected(StreetBuildingAuthoring author, HEU_HoudiniAsset asset, bool available, bool nodeAvailable)
        {
            using var measurement = ObserveMarker.Auto();
            var state = Get(author);
            state.RefreshRequested = false;
            state.ConnectionAvailable = available;
            state.Valid = state.NodeWasAvailable = nodeAvailable;
            try
            {
                if (!state.Valid)
                {
                    state.SchemaAsset = null;
                    return;
                }
                if (author.PanelVerification == 3 && (author.PanelVerifiedSession != asset.SessionID
                    || author.PanelVerifiedNode != asset.NodeInfo.uniqueHoudiniNodeId)) MarkNeedsValidation(author);
                state.Current = ReadInputs(asset, author, state);
                state.CurrentHash = InputHash(state.Current, out state.CurrentPolicyHash, out state.CurrentSetbackRequest);
            }
            catch
            {
                state.Valid = false;
                // A failed value read may be transient even while the session remains valid.
                state.SchemaAsset = null;
            }
            finally { Changed?.Invoke(author); }
        }

        internal static void ObserveForBake(StreetBuildingAuthoring author)
        {
            // Bake compares the live request and result. Discover native rows and indices again.
            Get(author).SchemaAsset = null;
            var style = author.ResolveStyle();
            if (style != null) MaterialCache.Remove(style);
            Observe(author);
        }

        private static bool MatchesSchema(State state, HEU_HoudiniAsset asset, HAPI_NodeInfo node)
            => state.SchemaAsset == asset && state.SchemaSession == asset.SessionID
                && state.SchemaNode.id == node.id && state.SchemaNode.uniqueHoudiniNodeId == node.uniqueHoudiniNodeId;

        internal static void InvalidateSchema(HEU_HoudiniAsset asset)
        {
            var author = asset.GetComponentInParent<StreetBuildingAuthoring>(true);
            if (author != null && States.TryGetValue(author, out var state))
            {
                state.SchemaAsset = null;
                state.RefreshRequested = true;
            }
        }

        private static Dictionary<string, HAPI_ParmInfo> ReadParameterInfos(
            HEU_HoudiniAsset asset, HEU_SessionBase session, HAPI_NodeInfo node)
        {
            var parms = new HAPI_ParmInfo[node.parmCount];
            if (!session.GetParams(asset.AssetID, parms, 0, parms.Length))
                throw new InvalidOperationException("HAPI parameter schema unreadable");
            var result = new Dictionary<string, HAPI_ParmInfo>(StringComparer.Ordinal);
            foreach (var p in parms)
            {
                string name;
                using (ReadParameterNameMarker.Auto())
                    name = HEU_SessionManager.GetString(p.nameSH, session);
                if (!string.IsNullOrEmpty(name)) result[name] = p;
            }
            return result;
        }

        internal static List<StreetBuildingPanelInput> CachedInputs(HEU_Parameters parameters) => parameters.GetParameters()
            .Where(p => IsInput(p._name)).Select(p => new StreetBuildingPanelInput
            {
                name = p._name, floating = p._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_FLOAT,
                textual = p._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_STRING,
                value = p._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_MULTIPARMLIST ? p._parmInfo.instanceCount.ToString(CultureInfo.InvariantCulture)
                    : p._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_TOGGLE ? (p._toggle ? "1" : "0")
                    : p._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_STRING ? p._stringValues?.FirstOrDefault()
                    : p._floatValues?.Length > 0 ? p._floatValues[0].ToString("R", CultureInfo.InvariantCulture)
                    : p._intValues?.Length > 0 ? p._intValues[0].ToString(CultureInfo.InvariantCulture) : null
            }).Where(r => r.value != null).ToList();

        // Cook 完成前仅复制已被 Unity 还原的缓存和隐藏字段 preset。HEU 下载会替换它们，
        // 所以等待期间只接收真实的 Native 编辑事件，轮询不能把下载值当作后续编辑。
        internal static void DeferUndo(State state, HEU_HoudiniAsset asset)
        {
            state.UndoPreset = StreetBuildingInstanceParameters.SavedPreset(asset)?.ToArray() ?? Array.Empty<byte>();
            state.DuringCook.Clear(); state.DuringCookFloats.Clear(); state.DuringCookStrings.Clear();
            RecordDuringCook(state, CachedInputs(asset.Parameters));
        }

        private static void RecordDuringCook(State state, List<StreetBuildingPanelInput> rows)
        {
            var submitted = state.UndoPreset == null ? state.Submitted.ToDictionary(r => r.name, r => r.value) : null;
            foreach (var row in rows)
            {
                if (submitted != null && submitted.TryGetValue(row.name, out string value) && value == row.value)
                { state.DuringCook.Remove(row.name); state.DuringCookFloats.Remove(row.name); state.DuringCookStrings.Remove(row.name); }
                else
                {
                    state.DuringCook[row.name] = row.value;
                    if (row.floating) state.DuringCookFloats.Add(row.name); else state.DuringCookFloats.Remove(row.name);
                    if (row.textual) state.DuringCookStrings.Add(row.name); else state.DuringCookStrings.Remove(row.name);
                }
            }
        }

        internal static void MarkNeedsValidation(StreetBuildingAuthoring author)
        {
            Get(author).NeedsResultValidation = true;
            SetAudit(author, 1);
        }
        private static void SetAudit(StreetBuildingAuthoring author, int value)
        {
            var asset = author.GetComponent<HEU_HoudiniAssetRoot>()?.HoudiniAsset;
            author.SetEditorPanelVerification(value, asset?.SessionID ?? 0, asset?.NodeInfo.uniqueHoudiniNodeId ?? -1);
            EditorUtility.SetDirty(author);
            if (author.gameObject.scene.IsValid()) UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(author.gameObject.scene);
        }

        // ReferenceFields 只补齐附件输入身份；字段是否参与本次抽样由 policy 的语义活性决定。
        internal static bool IsInput(string name) => name.StartsWith("facade_override", StringComparison.Ordinal)
            || name.StartsWith("attachment_override", StringComparison.Ordinal)
            || name.StartsWith("random_", StringComparison.Ordinal)
            || StreetBuildingGenerationPolicy.IsSetbackField(name)
            || InputNames.Contains(name) || StreetBuildingGenerationPolicy.ReferenceFields.Contains(name);
        private static readonly HashSet<string> InputNames = new(StringComparer.Ordinal)
        {
            "building_width", "building_depth", "massing_shape", "l_notch_width_cells", "l_notch_depth_cells",
            "l_notch_units", "l_notch_width", "l_notch_depth", "l_notch_side", "floor_count", "rear_facade_mode",
            "ground_floor_use", "residential_door_enabled", "ground_quantity_mode", "entrance_count_min", "entrance_count_max",
            StreetBuildingGenerationPolicy.ArcadeModeParameter, StreetBuildingGenerationPolicy.ArcadeDepthParameter,
            StreetBuildingGenerationPolicy.ArcadeFrontageParameter,
            "shopfront_control", "shopfront_quantity_mode", "shopfront_count", "shopfront_count_min", "shopfront_count_max",
            "shopfront_ratio", "shopfront_face_0", "shopfront_face_1", "shopfront_face_2", "shopfront_face_3", "ground_rhythm",
            "facade_layout_mode", "window_count_min", "window_count_max", "facade_rhythm", "roof_enabled", "parapet_enabled",
            "parapet_height", "architectural_trim_enabled", "corner_building", "corner_street_side", "attachments_enabled",
            "attachment_global_density", "ground_attachment_placement", "awning_density", "awning_max_count", "sign_density",
            "sign_max_count", "fire_escape_density", "fire_escape_max_count", "wall_ac_density", "wall_ac_max_count",
            "roof_props_density", "roof_props_max_count", "variation_seed", "layout_seed", "site_source_auto", "site_source"
            , "wall_lamp_enabled", "wall_lamp_count", "wall_lamp_layout", "balcony_enabled", "balcony_count",
            "balcony_floor_start", "balcony_floor_end"
            , StreetBuildingGenerationPolicy.Parameter, StreetBuildingGenerationPolicy.SequenceParameter
        };

        internal static List<StreetBuildingPanelInput> CaptureInputs(HEU_HoudiniAsset asset, StreetBuildingAuthoring author)
            => ReadInputs(asset, author, null);

        // 参数事务只回写原生字段，保留原排序与待上传值，不计算素材、地块及网格指纹。
        internal static List<StreetBuildingPanelInput> CaptureParameterRows(HEU_HoudiniAsset asset, StreetBuildingAuthoring author)
            => ReadInputs(asset, author, null, parametersOnly: true);

        private static List<StreetBuildingPanelInput> ReadInputs(HEU_HoudiniAsset asset, StreetBuildingAuthoring author, State observation,
            bool parametersOnly = false)
        {
            var session = asset.GetAssetSession(false);
            var node = new HAPI_NodeInfo();
            if (session == null || !session.GetNodeInfo(asset.AssetID, ref node, false))
                throw new InvalidOperationException("HAPI instance unavailable");
            // 显式生成和 Bake 始终取新结构。面板观察复用同一节点代际和行布局。
            bool reuseSchema = observation != null && MatchesSchema(observation, asset, node)
                && observation.SchemaNode.parmCount == node.parmCount
                && observation.SchemaNode.parmIntValueCount == node.parmIntValueCount
                && observation.SchemaNode.parmFloatValueCount == node.parmFloatValueCount
                && observation.SchemaNode.parmStringValueCount == node.parmStringValueCount;
            var infos = reuseSchema ? observation.ParameterInfos : ReadParameterInfos(asset, session, node);
            var ints = new int[node.parmIntValueCount];
            var floats = new float[node.parmFloatValueCount];
            if (!session.GetParamIntValues(asset.AssetID, ints, 0, ints.Length)
                || !session.GetParamFloatValues(asset.AssetID, floats, 0, floats.Length))
                throw new InvalidOperationException("HAPI parameters unreadable");
            var rows = new List<StreetBuildingPanelInput>();
            int debugMetadataEnabled = 0;
            foreach (var parameter in infos)
            {
                string name = parameter.Key;
                var p = parameter.Value;
                if (name == "debug_metadata_enabled" && p.intValuesIndex >= 0 && p.intValuesIndex < ints.Length)
                    debugMetadataEnabled = ints[p.intValuesIndex];
                if (!IsInput(name)) continue;
                var cached = asset.Parameters.GetParameter(name);
                string value;
                if (p.type == HAPI_ParmType.HAPI_PARMTYPE_FLOAT && p.floatValuesIndex >= 0 && p.floatValuesIndex < floats.Length && p.size > 0)
                    value = (cached?._floatValues?.Length > 0 ? cached._floatValues[0] : floats[p.floatValuesIndex]).ToString("R", CultureInfo.InvariantCulture);
                else if (p.type == HAPI_ParmType.HAPI_PARMTYPE_MULTIPARMLIST)
                    value = (cached?._parmInfo.instanceCount ?? p.instanceCount).ToString(CultureInfo.InvariantCulture);
                else if ((p.type == HAPI_ParmType.HAPI_PARMTYPE_INT || p.type == HAPI_ParmType.HAPI_PARMTYPE_TOGGLE)
                    && p.intValuesIndex >= 0 && p.intValuesIndex < ints.Length && p.size > 0)
                    value = (p.type == HAPI_ParmType.HAPI_PARMTYPE_TOGGLE && cached != null ? (cached._toggle ? 1 : 0)
                        : cached?._intValues?.Length > 0 ? cached._intValues[0] : ints[p.intValuesIndex]).ToString(CultureInfo.InvariantCulture);
                else if (p.type == HAPI_ParmType.HAPI_PARMTYPE_STRING && p.size > 0)
                    value = StreetBuildingInstanceParameters.String(asset, name);
                else continue;
                rows.Add(new StreetBuildingPanelInput { name = name, value = value, floating = p.type == HAPI_ParmType.HAPI_PARMTYPE_FLOAT,
                    textual = p.type == HAPI_ParmType.HAPI_PARMTYPE_STRING });
            }
            if (parametersOnly) return rows.OrderBy(r => r.name, StringComparer.Ordinal).ToList();
            var style = author.ResolveStyle();
            if (observation != null)
            {
                observation.ObservedObjects.Clear();
                observation.ObservedObjects.Add(author.GetInstanceID());
                observation.ObservedObjects.Add(asset.GetInstanceID());
                observation.ObservedObjects.Add(asset.Parameters.GetInstanceID());
                if (style != null) observation.ObservedObjects.Add(style.GetInstanceID());
            }
            string path = style == null ? null : AssetDatabase.GetAssetPath(style);
            Hash128 dependencies = string.IsNullOrEmpty(path) ? default : AssetDatabase.GetAssetDependencyHash(path);
            rows.Add(new StreetBuildingPanelInput { name = "__material", value = style == null ? "missing"
                : MaterialFingerprint(style, dependencies, forceRead: observation == null) });
            if (style != null && !string.IsNullOrWhiteSpace(rows.Find(row => row.name == StreetBuildingGenerationPolicy.Parameter)?.value))
                rows.Add(new StreetBuildingPanelInput { name = "__material_cell_width", value = style.CellWidth.ToString("R", CultureInfo.InvariantCulture) });
            if (rows.Find(row => row.name == "random_algorithm")?.value == "2")
            {
                // 方案复现依赖内容版本，不只依赖 Prefab 引用身份；修改网格/材质也会使结果过期。
                rows.Add(new StreetBuildingPanelInput { name = "__random_dependencies", value = style == null ? "missing" : dependencies.ToString() });
                rows.Add(new StreetBuildingPanelInput { name = "__random_generator", value = AssetDatabase.GetAssetDependencyHash(asset.AssetPath).ToString() });
            }
            for (int i = 0; i < 2; i++)
            {
                var input = asset.GetInputNodeByIndex(i);
                if (i == 0 && StreetBuildingBakeInputs.HasSource(input))
                    rows.Add(new StreetBuildingPanelInput { name = "__input0_connected", value = "1" });
                string descriptor = StreetBuildingBakeInputs.DescribeInput(input, observation?.ObservedObjects);
                rows.Add(new StreetBuildingPanelInput { name = "__input" + i, value = descriptor });
            }
            if (observation != null)
            {
                observation.ParameterInfos = infos;
                observation.SchemaAsset = asset;
                observation.SchemaNode = node;
                observation.SchemaSession = asset.SessionID;
                observation.DebugMetadataEnabled = debugMetadataEnabled;
            }
            return rows.OrderBy(r => r.name, StringComparer.Ordinal).ToList();
        }

        private const string MaterialPrefix = "sbmat1:";
        private sealed class MaterialEntry
        {
            internal int Dirty;
            internal Hash128 Dependencies;
            internal string Signature;
        }
        // 同一素材的多个 Inspector 共享摘要，弱键不阻止卸载。依赖版本覆盖磁盘变更，脏计数覆盖未保存编辑。
        private static readonly ConditionalWeakTable<StreetBuildingStyleConfig, MaterialEntry> MaterialCache = new();

        internal static string MaterialFingerprint(StreetBuildingStyleConfig style, Hash128 dependencies, bool forceRead)
        {
            var entry = MaterialCache.GetOrCreateValue(style);
            int dirty = EditorUtility.GetDirtyCount(style);
            if (!forceRead && entry.Signature != null && entry.Dirty == dirty && entry.Dependencies == dependencies)
                return entry.Signature;

            // 使用稳定资产标识，避免重开后 Unity instanceID 改变造成伪修改。
            using var properties = new SerializedObject(style);
            using var iterator = properties.GetIterator();
            var text = new StringBuilder();
            while (iterator.Next(true))
            {
                string value = iterator.propertyType switch
                {
                    SerializedPropertyType.ObjectReference => iterator.objectReferenceValue == null ? "null" : GlobalObjectId.GetGlobalObjectIdSlow(iterator.objectReferenceValue).ToString(),
                    SerializedPropertyType.Integer => iterator.longValue.ToString(CultureInfo.InvariantCulture),
                    SerializedPropertyType.Boolean => iterator.boolValue ? "1" : "0",
                    SerializedPropertyType.Float => iterator.doubleValue.ToString("R", CultureInfo.InvariantCulture),
                    SerializedPropertyType.Enum => iterator.enumValueIndex.ToString(CultureInfo.InvariantCulture),
                    SerializedPropertyType.String => iterator.stringValue,
                    _ => null
                };
                if (value != null) text.Append(iterator.propertyPath).Append('=').Append(value).Append('\n');
            }
            string signature = CompactMaterial(text.ToString());
            entry.Dirty = dirty;
            entry.Dependencies = dependencies;
            entry.Signature = signature;
            return signature;
        }

        private static string CompactMaterial(string text)
        {
            // 保留旧格式中的精确格宽，供无生成策略的历史尺寸比较。其余属性及稳定引用只留摘要。
            var width = Regex.Match(text, @"(?:^|\n)_cellWidth=([^\n]+)");
            return MaterialPrefix + Digest(text) + (width.Success ? "\n_cellWidth=" + width.Groups[1].Value + "\n" : "");
        }

        internal static StreetBuildingPanelResult ReadSnapshot(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            try
            {
                var result = JsonUtility.FromJson<StreetBuildingPanelResult>(json);
                // 先核验原始凭据。转换只发生在内存，禁止因重开场景或迁移而认可损坏的数据。
                if (result?.inputs == null || result.inputs.Count == 0 || result.inputHash != SnapshotHash(result)) return null;
                var material = result.inputs.Find(r => r.name == "__material");
                if (material != null && material.value != "missing" && !material.value.StartsWith(MaterialPrefix, StringComparison.Ordinal))
                {
                    material.value = CompactMaterial(material.value);
                    result.inputHash = SnapshotHash(result);
                }
                return result;
            }
            catch (Exception) { return null; } // 旧／无效快照不可以冒充成功。
        }

        // v1 直接签名当时的原始 JSON，v2 才按生效字段规范化。沿用各自算法，不能借压缩升级 Bake 凭据。
        private static string SnapshotHash(StreetBuildingPanelResult result)
            => result.version == 1
                ? Digest(string.Join("\n", result.inputs.Select(r => r.name + "=" + r.value)))
                : Hash(result.inputs);

        internal static string Hash(List<StreetBuildingPanelInput> rows)
            => InputHash(rows, out _, out _);

        private static string Digest(string text)
        {
            using var hash = SHA256.Create();
            return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-", "").ToLowerInvariant();
        }

        private static string InputHash(List<StreetBuildingPanelInput> rows, out string policyHash, out string setback)
        {
            // 完整 JSON 保留给撤销和诊断。仅在比较时忽略无效分支、字段排列与 JSON 格式。
            const string name = StreetBuildingGenerationPolicy.Parameter;
            string json = rows.Find(row => row.name == name)?.value;
            policyHash = setback = string.Empty;
            if (!string.IsNullOrWhiteSpace(json))
            {
                string request = StreetBuildingGenerationPolicy.RequestSignature(json,
                    rows.ToDictionary(row => row.name, row => row.value, StringComparer.Ordinal), out setback);
                if (request.Length > 0) policyHash = Digest(request);
            }
            string effective = policyHash + setback;
            // 格宽已包含在素材摘要内。辅助行只用于区间换算，不能让首次写入失活规则改变签名。
            return Digest(string.Join("\n", rows.Where(r => r.name != "__material_cell_width")
                .Select(r => r.name + "=" + (r.name == name ? effective : r.value))));
        }

        private const int PolicyResultVersion = 2;
        private static bool PolicyApplied(StreetBuildingPanelResult result, string policyHash)
            => string.IsNullOrEmpty(policyHash) || result?.version == PolicyResultVersion
                && result.ruleRevision == RuleRevision && result.appliedPolicyHash == policyHash;

        // 调用方先 ObserveForBake 一次。这里仅消费该快照，不能重新读取 HAPI 或推进随机序列。
        internal static void EnsurePolicyCanBake(HEU_HoudiniAsset asset, StreetBuildingAuthoring author)
        {
            var state = Get(author);
            if (!state.Valid || state.SchemaAsset != asset || state.Cooking || state.Requested)
                throw new InvalidOperationException("无法确认建筑实例的当前生成请求，请恢复连接并等待生成完成。");
            // 兼容没有实例策略的原生绑定。已有凭据时，删除策略也须等待一次真实 Cook。
            if (string.IsNullOrEmpty(state.CurrentPolicyHash) && string.IsNullOrEmpty(state.Result?.appliedPolicyHash)) return;
            if (state.NeedsResultValidation || state.Result == null || state.Result.inputHash != state.CurrentHash
                || !PolicyApplied(state.Result, state.CurrentPolicyHash))
                throw new InvalidOperationException("当前建筑生成请求尚未显式生成验证，请先点击「生成」再 Bake。");
        }

        internal static void Begin(HEU_HoudiniAsset asset, StreetBuildingAuthoring author)
        {
            var state = Get(author);
            if (state.Cooking) throw new InvalidOperationException("生成中，请等待本次结果。");
            state.Submitted = CaptureInputs(asset, author);
            state.SetbackGenerated = state.PolicyGenerated = false;
            if (state.UndoPreset == null)
            {
                state.DuringCook.Clear();
                state.DuringCookFloats.Clear();
                state.DuringCookStrings.Clear();
            }
            state.Requested = false;
            state.Backup?.Dispose();
            state.Backup = StreetBuildingOutputRetention.Capture(asset);
            state.Cooking = true; state.Error = null; state.Retained = false;
            SetAudit(author, 2);
            Changed?.Invoke(author);
        }

        internal static void Commit(HEU_HoudiniAsset asset, StreetBuildingAuthoring author)
        {
            var state = Get(author);
            var result = ReadResult(asset);
            var outputs = new List<GameObject>(); asset.GetOutputGameObjects(outputs);
            if (outputs.Count == 0 || outputs.Any(o => o == null)
                || outputs.SelectMany(o => o.GetComponentsInChildren<MeshFilter>(true)).Any(f => f.sharedMesh == null))
                throw new InvalidOperationException("生成输出或网格引用未通过校验。");
            result.inputs = state.Submitted ?? CaptureInputs(asset, author);
            if (StreetBuildingInstanceParameters.Int(asset, StreetBuildingGenerationPolicy.SetbackUsePolicyParameter) != 0)
                CommitSetbackSelection(asset, result.inputs, result.SetbackSelection);
            result.version = PolicyResultVersion;
            result.inputHash = InputHash(result.inputs, out var policyHash, out var setback);
            result.setbackRequest = state.SetbackGenerated ? setback : state.Result?.setbackRequest;
            // 只认提交快照，生成中发生的编辑在 RestoreDuringCookInputs 后继续显示为待生成。
            result.appliedPolicyHash = state.PolicyGenerated || policyHash.Length == 0 ? policyHash
                : state.Result?.version == PolicyResultVersion && state.Result.ruleRevision == RuleRevision
                    ? state.Result.appliedPolicyHash : null;
            result.completedUtc = DateTime.UtcNow.ToString("o");
            // 先完成 metadata、后续输入和 preset 提交；任一步失败仍保有上次真实输出备份。
            RestoreDuringCookInputs(asset, state);
            author.SetEditorPanelSuccessfulResult(JsonUtility.ToJson(result));
            state.Result = result; state.AttachmentDiagnostics = StreetBuildingAttachmentDiagnostics.Parse(result.attachments);
            state.ReferenceDiagnosticText = string.IsNullOrEmpty(result.referenceAttachments) ? null
                : StreetBuildingAttachmentDiagnostics.FormatReference(result.referenceAttachments);
            state.Style3DiagnosticText = StreetBuildingAttachmentDiagnostics.FormatStyle3(result.style3Attachments);
            state.Cooking = false; state.Requested = false; state.Error = null;
            state.RandomUndoGroup = -1;
            state.NeedsResultValidation = !PolicyApplied(result, policyHash);
            SetAudit(author, state.NeedsResultValidation ? 1 : 3);
            state.Backup?.Dispose(); state.Backup = null;
            Observe(author);
        }

        private static void CommitSetbackSelection(HEU_HoudiniAsset asset, List<StreetBuildingPanelInput> inputs, SetbackSelection selected)
        {
            void Apply(string name, int value)
            {
                StreetBuildingInstanceParameters.SetInt(asset, name, value);
                var input = inputs.Find(row => row.name == name);
                if (input == null) { input = new StreetBuildingPanelInput { name = name }; inputs.Add(input); }
                input.value = value.ToString(CultureInfo.InvariantCulture);
            }
            Apply(StreetBuildingGenerationPolicy.SetbackModeParameter, selected.Mode);
            if (selected.Mode != 0)
                Apply(StreetBuildingGenerationPolicy.SetbackStartFloorParameter, selected.Floor);
            switch (selected.Mode)
            {
                case 1:
                    Apply("setback_corner", selected.Direction);
                    Apply("setback_corner_width_cells", selected.Width);
                    Apply("setback_corner_depth_cells", selected.Depth);
                    break;
                case 2:
                    Apply("setback_slot_face", selected.Direction);
                    Apply("setback_slot_width_cells", selected.Width);
                    Apply("setback_slot_depth_cells", selected.Depth);
                    break;
                case 3:
                    Apply("setback_wing", selected.Direction);
                    break;
            }
            inputs.Sort((left, right) => StringComparer.Ordinal.Compare(left.name, right.name));
            // 已采用值由原生字段保存。普通 Recook／素材 Apply 继续用这些值，只有显式生成重新求候选。
            StreetBuildingInstanceParameters.SetInt(asset, StreetBuildingGenerationPolicy.SetbackUsePolicyParameter, 0);
        }

        internal static void RestoreDuringCookInputs(HEU_HoudiniAsset asset, State state)
        {
            // HEU 下载完成时可能重建参数缓存；保留已经观察到的 Native 后续编辑。
            if (state.UndoPreset?.Length > 0 && !asset.GetAssetSession(false).SetPreset(asset.AssetID, state.UndoPreset))
                throw new InvalidOperationException("撤销后无法恢复实例参数预设。");
            var rows = state.DuringCook.Select(p => new StreetBuildingPanelInput { name = p.Key, value = p.Value, floating = state.DuringCookFloats.Contains(p.Key), textual = state.DuringCookStrings.Contains(p.Key) }).ToArray();
            StreetBuildingParameterTransaction.Apply(asset, rows, state.UndoPreset != null || rows.Any(r => StreetBuildingParameterTransaction.IsStructure(r.name)));
            StreetBuildingInstanceParameters.SavePreset(asset);
            state.UndoPreset = null;
            state.DuringCook.Clear(); state.DuringCookFloats.Clear(); state.DuringCookStrings.Clear();
        }

        internal static void Fail(StreetBuildingAuthoring author, string error)
        {
            var state = Get(author);
            if (state.RandomUndoGroup >= 0)
            {
                StreetBuildingParameterTransaction.ForgetUndo(state.RandomUndoGroup);
                state.RandomUndoGroup = -1;
            }
            state.Cooking = false; state.Requested = false;
            state.Error = string.IsNullOrWhiteSpace(error) ? "生成失败；未能读取错误详情。" : error;
            MarkNeedsValidation(author);
            try { state.Retained = state.Backup != null && state.Backup.Restore(); }
            catch (Exception failure) { state.Error += "\n上次结果恢复失败：" + failure.Message; state.Retained = false; }
            finally { state.Backup?.Dispose(); state.Backup = null; }
            var asset = author.GetComponent<HEU_HoudiniAssetRoot>()?.HoudiniAsset;
            try
            {
                if (asset != null && asset.AssetID >= 0 && asset.GetAssetSession(false)?.IsSessionValid() == true) RestoreDuringCookInputs(asset, state);
                else if (asset != null)
                {
                    // 原生会话不可写时仍保全缓存中的最终用户请求，恢复连接时再上传。
                    foreach (var pair in state.DuringCook)
                    {
                        var p = asset.Parameters.GetParameter(pair.Key); if (p == null) continue;
                        if (state.DuringCookStrings.Contains(pair.Key) && p._stringValues?.Length > 0) p._stringValues[0] = pair.Value;
                        else if (state.DuringCookFloats.Contains(pair.Key) && p._floatValues?.Length > 0) p._floatValues[0] = float.Parse(pair.Value, CultureInfo.InvariantCulture);
                        else if (StreetBuildingParameterTransaction.IsStructure(pair.Key)) p._parmInfo.instanceCount = int.Parse(pair.Value, CultureInfo.InvariantCulture);
                        else { int value = int.Parse(pair.Value, CultureInfo.InvariantCulture); if (p._intValues?.Length > 0) p._intValues[0] = value; p._toggle = value != 0; }
                    }
                    EditorUtility.SetDirty(asset.Parameters);
                }
            }
            catch (Exception failure) { state.Error += "\n用户参数同步失败：" + failure.Message; }
            finally { state.UndoPreset = null; }
            Observe(author);
        }

        internal static string Status(State state)
        {
            if (state.Cooking || state.Requested) return "生成中";
            if (!string.IsNullOrEmpty(state.Error)) return (state.Retained ? "失败，保留上次结果" : "失败；上次结果未能确认保留")
                + (state.Valid ? "" : "；会话不可用，请恢复实例连接");
            if (!state.Valid) return state.ConnectionAvailable ? "实例未载入；请恢复实例连接" : "Houdini Engine 会话不可用；请恢复实例连接";
            if (state.Result == null) return "结果版本无法确认；请生成一次";
            if (state.Result.ruleRevision != RuleRevision) return "规则版本待生成验证；请重建当前实例后生成";
            if (!PolicyApplied(state.Result, state.CurrentPolicyHash)
                || (state.Result.setbackRequest ?? string.Empty) != (state.CurrentSetbackRequest ?? string.Empty))
                return "生成请求尚未应用，请点击「生成」更新结果";
            if (state.NeedsResultValidation) return "实例连接已恢复；上次结果待生成验证";
            return state.CurrentHash == state.Result.inputHash ? "结果已更新" : "参数已修改";
        }

        internal static StreetBuildingPanelResult ReadResult(HEU_HoudiniAsset asset)
        {
            var session = asset.GetAssetSession(false);
            var core = asset.GetObjectNodeByName("StreetBuildingCore");
            if (session == null || core == null) throw new InvalidOperationException("输出对象不可读");
            foreach (var geo in core.GeoNodes.Where(g => g.GeoName == "OUT_BUILDING_METADATA"))
            foreach (var part in geo.GetParts())
            {
                string revision = DetailString(session, geo.GeoID, part.PartID, "panel_rule_revision");
                if (revision != RuleRevision) throw new InvalidOperationException("当前实例定义未更新，请重建当前实例后生成。");
                string mapping = DetailString(session, geo.GeoID, part.PartID, "panel_facade_segments");
                // 旧 definition 可以呈现历史诊断，但不能伪装成已验证的新版本。
                if (!mapping.StartsWith("v1\n", StringComparison.Ordinal)) throw new InvalidOperationException("墙段 metadata 不可读；请 Rebuild 新 definition。");
                var segments = StreetBuildingFacadeDiagram.Parse(mapping);
                if (segments.Count == 0) throw new InvalidOperationException("墙段 metadata 为空");
                if (StreetBuildingInstanceParameters.Int(asset, StreetBuildingGenerationPolicy.ArcadeModeParameter) == 1
                    && string.IsNullOrWhiteSpace(DetailString(session, geo.GeoID, part.PartID, ArcadeReportAttribute)))
                    throw new InvalidOperationException("缺少骑楼生成结果与冲突诊断，请重建当前实例后生成。");
                bool nativeSetback = StreetBuildingInstanceParameters.Int(asset, StreetBuildingGenerationPolicy.SetbackModeParameter) != 0;
                bool policySetback = StreetBuildingInstanceParameters.Int(asset, StreetBuildingGenerationPolicy.SetbackUsePolicyParameter) != 0;
                string setback = ValidateSetbackReport(DetailString(session, geo.GeoID, part.PartID, SetbackReportAttribute),
                    nativeSetback || policySetback, out var setbackSelection);
                if (nativeSetback && !policySetback && setbackSelection.Mode == 0)
                    throw new InvalidOperationException("上层退台请求已启用，HDA 没有生成退台。");
                string reference = DetailString(session, geo.GeoID, part.PartID, "reference_attachment_diagnostics");
                bool referenceMode = StreetBuildingInstanceParameters.Int(asset, "roof_props_layout_mode") != 0
                    || StreetBuildingInstanceParameters.Int(asset, "fire_escape_layout_mode") != 0
                    || StreetBuildingInstanceParameters.Int(asset, "drainpipe_enabled") != 0;
                if (referenceMode || !string.IsNullOrEmpty(reference))
                {
                    var report = StreetBuildingAttachmentDiagnostics.ParseReference(reference);
                    if (report.Error != null) throw new InvalidOperationException(report.Error);
                }
                string style3 = DetailString(session, geo.GeoID, part.PartID, "style3_attachment_diagnostics");
                string style3Hosts = DetailString(session, geo.GeoID, part.PartID, "style3_balcony_host_diagnostics");
                if (HasStyle3Request(asset) || !string.IsNullOrEmpty(style3) || !string.IsNullOrEmpty(style3Hosts))
                {
                    var parsed = StreetBuildingAttachmentDiagnostics.ParseStyle3(style3);
                    string error = parsed.Error
                        ?? StreetBuildingAttachmentDiagnostics.ValidateStyle3Hosts(style3Hosts, parsed.Balcony);
                    if (error != null) throw new InvalidOperationException(error);
                }
                return new StreetBuildingPanelResult
                {
                    actualUse = DetailInt(session, geo.GeoID, part.PartID, "effective_ground_use"), facades = mapping, ruleRevision = revision,
                    attachments = DetailString(session, geo.GeoID, part.PartID, "attachment_diagnostics"),
                    referenceAttachments = reference,
                    style3Attachments = style3, style3Hosts = style3Hosts,
                    setback = setback, setbackApplied = setbackSelection.Mode != 0, SetbackSelection = setbackSelection,
                    summary = StreetBuildingRecook.ReadGroundSummary(asset, StreetBuildingRecook.ReadEntranceCell(asset), StreetBuildingInstanceParameters.Int(asset, "layout_seed"))
                        + "\n" + StreetBuildingBakeBudget.Describe(asset)
                };
            }
            throw new InvalidOperationException("缺少可验证的 metadata 输出");
        }

        internal static string ValidateSetbackReport(string report, bool required, out SetbackSelection selection)
        {
            selection = default;
            if (string.IsNullOrWhiteSpace(report) && !required) return null;
            if (string.IsNullOrWhiteSpace(report))
                throw new InvalidOperationException("缺少上层退台生成诊断，请重建 HDA 后重新生成。");
            report = report.Trim();
            if (report == "v1|disabled") return "上层退台关闭。";
            const string invalid = "v1|invalid|";
            if (report.StartsWith(invalid, StringComparison.Ordinal) && report.Length > invalid.Length)
                throw new InvalidOperationException("上层退台无法生成：" + report.Substring(invalid.Length));
            string[] row = report.Split('|');
            if (row.Length != 9 || row[0] != "v1" || row[1] != "ok"
                || !int.TryParse(row[2], NumberStyles.Integer, CultureInfo.InvariantCulture, out int mode) || mode is < 1 or > 3
                || !int.TryParse(row[3], NumberStyles.Integer, CultureInfo.InvariantCulture, out int floor) || floor is < 2 or > 12
                || !int.TryParse(row[4], NumberStyles.Integer, CultureInfo.InvariantCulture, out int width) || width <= 0
                || !int.TryParse(row[5], NumberStyles.Integer, CultureInfo.InvariantCulture, out int depth) || depth <= 0
                || !int.TryParse(row[6], NumberStyles.Integer, CultureInfo.InvariantCulture, out int removed) || removed <= 0
                || !float.TryParse(row[7], NumberStyles.Float, CultureInfo.InvariantCulture, out float area) || !float.IsFinite(area) || area <= 0
                || !int.TryParse(row[8], NumberStyles.Integer, CultureInfo.InvariantCulture, out int direction) || direction < 0 || direction >= (mode == 3 ? 2 : 4))
                throw new InvalidOperationException("上层退台生成诊断与实际采用参数不符。");
            selection = new SetbackSelection(mode, floor, width, depth, direction);
            string location = (mode == 1 ? SetbackCorners : mode == 2 ? SetbackFaces : SetbackWings)[direction];
            return FormattableString.Invariant($"{SetbackModes[mode]} · {location}。从第 {floor} 层起切，保留 {floor - 1} 层完整体块。")
                + FormattableString.Invariant($"切盒 {width} × {depth} 格，移除 {removed} 格层，露台面积 {area:0.##} 平方米。");
        }

        internal static bool HasSetbackRequest(HEU_HoudiniAsset asset)
        {
            const string mode = StreetBuildingGenerationPolicy.SetbackModeParameter;
            if (!StreetBuildingInstanceParameters.Exists(asset, mode)) return false;
            var rule = StreetBuildingGenerationPolicy.Find(StreetBuildingGenerationPolicy.Load(asset), mode);
            return StreetBuildingInstanceParameters.Int(asset, mode) != 0 || rule != null && rule.mask != 1;
        }

        internal static bool HasStyle3Request(HEU_HoudiniAsset asset)
            => StreetBuildingInstanceParameters.Int(asset, "attachments_enabled") != 0
                && ((StreetBuildingInstanceParameters.Int(asset, "wall_lamp_enabled") != 0
                        && StreetBuildingInstanceParameters.Int(asset, "wall_lamp_count") > 0)
                    || (StreetBuildingInstanceParameters.Int(asset, "balcony_enabled") != 0
                        && StreetBuildingInstanceParameters.Int(asset, "balcony_count") > 0));

        internal static string DetailString(HEU_SessionBase session, int geo, int part, string name)
        {
            var info = new HAPI_AttributeInfo { owner = HAPI_AttributeOwner.HAPI_ATTROWNER_DETAIL };
            if (!session.GetAttributeInfo(geo, part, name, info.owner, ref info) || !info.exists || info.count < 1) return string.Empty;
            var handles = new int[info.count * info.tupleSize];
            return session.GetAttributeStringData(geo, part, name, ref info, handles, 0, info.count)
                ? HEU_SessionManager.GetString(handles[0], session) : string.Empty;
        }
        private static int DetailInt(HEU_SessionBase session, int geo, int part, string name)
        {
            var info = new HAPI_AttributeInfo { owner = HAPI_AttributeOwner.HAPI_ATTROWNER_DETAIL };
            if (!session.GetAttributeInfo(geo, part, name, info.owner, ref info) || !info.exists || info.count < 1) return 0;
            var values = new int[info.count * info.tupleSize];
            return session.GetAttributeIntData(geo, part, name, ref info, values, 0, info.count) ? values[0] : 0;
        }
    }
}
#endif
