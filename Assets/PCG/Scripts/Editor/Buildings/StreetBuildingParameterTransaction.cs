#if UNITY_EDITOR
using System;
using System.Globalization;
using System.Linq;
using HoudiniEngineUnity;
using PCGBike.Buildings;
using UnityEditor;
using UnityEditor.SceneManagement;

namespace PCGBike.Editor.Buildings
{
    // 单一参数事务入口。只操作实例原生参数和插件已有缓存／preset，不维护第二份生成配置。
    [InitializeOnLoad]
    internal static class StreetBuildingParameterTransaction
    {
        static StreetBuildingParameterTransaction() => Undo.undoRedoEvent += SyncUndo;

        // Unity 的 Undo 栈跨域重载保留。只在同一 Editor 会话按组索引参数对象，不保存第二份参数。
        private static string UndoKey(int group) => "PCGBike.StreetBuilding.Undo." + group;
        internal static int[] UndoTargets(int group) => SessionState.GetIntArray(UndoKey(group), Array.Empty<int>());
        internal static void ForgetUndo(int group) => SessionState.EraseIntArray(UndoKey(group));
        internal static void TrackUndo(HEU_Parameters parameters)
        {
            int group = Undo.GetCurrentGroup(), id = parameters.GetEntityId();
            var targets = UndoTargets(group);
            if (Array.IndexOf(targets, id) >= 0) return;
            Array.Resize(ref targets, targets.Length + 1);
            targets[targets.Length - 1] = id;
            SessionState.SetIntArray(UndoKey(group), targets);
        }

        internal static void Run(HEU_HoudiniAsset asset, string label, Action mutation, bool structural = false)
        {
            var owner = asset?.GetComponentInParent<StreetBuildingAuthoring>(true);
            var session = asset?.GetAssetSession(false);
            if (owner == null || asset.AssetID < 0 || session?.IsSessionValid() != true)
                throw new InvalidOperationException("实例未连接，参数尚未写入。");
            if (!session.GetPreset(asset.AssetID, out byte[] native)) throw new InvalidOperationException("无法保全原生参数。");
            string cacheJson = EditorJsonUtility.ToJson(asset.Parameters);
            var nodeInfo = asset.NodeInfo; bool auto = asset.AutoCookOnParameterChange, sync = asset.SessionSyncAutoCook;
            var cache = asset.Parameters;
            var cacheReferences = StreetBuildingInstanceParameters.CaptureReferences(cache);
            int group = -1;
            try
            {
                // 先上传原生 Inspector 尚未提交的缓存值，避免结构刷新吞掉用户输入。
                var pending = StreetBuildingPanelState.CaptureParameterRows(asset, owner);
                Apply(asset, pending, false);
                StreetBuildingInstanceParameters.SavePreset(asset);
                Undo.IncrementCurrentGroup(); group = Undo.GetCurrentGroup();
                Undo.RegisterCompleteObjectUndo(new UnityEngine.Object[] { asset, asset.Parameters }, label);
                TrackUndo(asset.Parameters);
                asset.AutoCookOnParameterChange = false; asset.SessionSyncAutoCook = false;
                mutation();
                // 删除中间行之后以 HAPI 的移位结果为准，绝不回写旧索引的参数。
                if (structural) StreetBuildingInstanceParameters.RefreshCache(asset);
                StreetBuildingInstanceParameters.SavePreset(asset);
                Dirty(asset, owner); Undo.FlushUndoRecordObjects();
            }
            catch (Exception failure)
            {
                string rollback = null;
                if (group >= 0)
                {
                    ForgetUndo(group);
                    Undo.RevertAllDownToGroup(group);
                }
                // 只恢复本事务写入的技术字段；全量 JSON 回填会丢失 HEU 对象引用。
                asset.AutoCookOnParameterChange = auto; asset.SessionSyncAutoCook = sync;
                typeof(HEU_HoudiniAsset).GetField("_nodeInfo", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic).SetValue(asset, nodeInfo);
                EditorJsonUtility.FromJsonOverwrite(cacheJson, cache);
                StreetBuildingInstanceParameters.RestoreReferences(cache, cacheReferences);
                try { if (!session.SetPreset(asset.AssetID, native)) rollback = "原生参数回滚失败"; }
                catch (Exception e) { rollback = e.Message; }
                StreetBuildingPanelState.Observe(owner);
                throw new InvalidOperationException(failure.Message + (rollback == null ? "；参数已回滚。" : "；" + rollback), failure);
            }
        }

        internal static void Apply(HEU_HoudiniAsset asset, System.Collections.Generic.IEnumerable<StreetBuildingPanelInput> input, bool refresh)
        {
            var rows = input.Where(r => !r.name.StartsWith("__", StringComparison.Ordinal)).ToArray();
            foreach (var row in rows.Where(r => IsStructure(r.name))) Write(asset, row);
            if (refresh) StreetBuildingInstanceParameters.RefreshCache(asset);
            foreach (var row in rows.Where(r => !IsStructure(r.name) && r.name != "l_notch_units"))
                if (StreetBuildingInstanceParameters.Exists(asset, row.name)) Write(asset, row);
            // 格数字段的 HDA 回调会切换单位。最后恢复显式单位选择，防止批量上传把旧米制请求改成格制。
            foreach (var row in rows.Where(r => r.name == "l_notch_units"))
                if (StreetBuildingInstanceParameters.Exists(asset, row.name)) Write(asset, row);
        }
        internal static bool IsStructure(string name) => name == "facade_overrides" || name == "attachment_overrides";
        private static void Write(HEU_HoudiniAsset asset, StreetBuildingPanelInput row)
        {
            if (row.textual) StreetBuildingInstanceParameters.SetString(asset, row.name, row.value);
            else if (row.floating) StreetBuildingInstanceParameters.SetFloat(asset, row.name, float.Parse(row.value, CultureInfo.InvariantCulture));
            else StreetBuildingInstanceParameters.SetInt(asset, row.name, int.Parse(row.value, CultureInfo.InvariantCulture));
        }
        private static void SyncUndo(in UndoRedoInfo info)
        {
            // 无关编辑到此结束。Redo 继续使用原组，不能在第一次 Undo 后删除索引。
            foreach (int id in UndoTargets(info.undoGroup))
            {
                var parameters = EditorUtility.EntityIdToObject(id) as HEU_Parameters;
                if (parameters == null) continue;
                var asset = parameters.ParentAsset;
                if (asset == null || asset.Parameters != parameters) continue;
                var owner = asset.GetComponentInParent<StreetBuildingAuthoring>(true);
                if (owner == null || !owner.gameObject.scene.isLoaded ||
                    owner.GetComponent<HEU_HoudiniAssetRoot>()?.HoudiniAsset != asset) continue;
                try
                {
                    var state = StreetBuildingPanelState.Get(owner);
                    if (state.Cooking || state.Requested || Busy(asset) || state.UndoPreset != null)
                    {
                        bool schedule = !state.Cooking && state.UndoPreset == null;
                        StreetBuildingPanelState.DeferUndo(state, asset);
                        // 排队请求可能取消，原生重载可能没有项目 Cook 回调。
                        if (schedule)
                            EditorApplication.delayCall += () => FinishNativeUndo(asset, parameters, owner, state);
                        continue;
                    }
                    if (!Connected(asset)) continue;
                    StreetBuildingInstanceParameters.RestorePreset(asset);
                    var rows = StreetBuildingPanelState.CaptureParameterRows(asset, owner);
                    Apply(asset, rows, true);
                    StreetBuildingInstanceParameters.SavePreset(asset);
                    Dirty(asset, owner);
                }
                catch (Exception failure) { StreetBuildingPanelState.Get(owner).Error = "撤销同步失败：" + failure.Message; }
            }
        }

        private static bool Busy(HEU_HoudiniAsset asset) => asset.CookStatus is HEU_AssetCookStatusWrapper.COOKING
            or HEU_AssetCookStatusWrapper.LOADING or HEU_AssetCookStatusWrapper.PRELOAD;

        private static bool Connected(HEU_HoudiniAsset asset)
        {
            if (asset.AssetID < 0) return false;
            var session = asset.GetAssetSession(false);
            return session?.IsSessionValid() == true && session.IsNodeValid(asset.AssetID, asset.NodeInfo.uniqueHoudiniNodeId);
        }

        private static void FinishNativeUndo(HEU_HoudiniAsset asset, HEU_Parameters parameters, StreetBuildingAuthoring owner,
            StreetBuildingPanelState.State state)
        {
            if (state.UndoPreset == null || state.Cooking) return; // Begin 后由 Commit 或 Fail 接管。
            if (owner != null && asset != null && (state.Requested || Busy(asset)))
            {
                EditorApplication.delayCall += () => FinishNativeUndo(asset, parameters, owner, state);
                return;
            }
            try
            {
                if (owner == null || asset == null || parameters == null || asset.Parameters != parameters
                    || owner.GetComponent<HEU_HoudiniAssetRoot>()?.HoudiniAsset != asset || !Connected(asset)) return;
                StreetBuildingPanelState.RestoreDuringCookInputs(asset, state);
                Dirty(asset, owner);
            }
            catch (Exception failure) { state.Error = "撤销同步失败：" + failure.Message; }
            finally { state.UndoPreset = null; }
        }
        internal static void Dirty(HEU_HoudiniAsset asset, StreetBuildingAuthoring owner)
        {
            EditorUtility.SetDirty(asset); EditorUtility.SetDirty(asset.Parameters);
            EditorSceneManager.MarkSceneDirty(owner.gameObject.scene); StreetBuildingPanelState.Observe(owner);
        }
    }
}
#endif
