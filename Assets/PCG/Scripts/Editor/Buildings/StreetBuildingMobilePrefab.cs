#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using HoudiniEngineUnity;
using PCGBike.Buildings;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    // 原生 Bake 保留嵌套模块。不要假设其结构与已经整理好的城市 LOD 预制体相同。
    internal static class StreetBuildingMobilePrefab
    {
        // 只影响当前编辑会话中的这个实例，不写入风格、HDA 参数或场景。
        private static string Key(StreetBuildingAuthoring author) => "PCG.MobilePrefab." + author.GetEntityId();

        internal static void DrawSettings(StreetBuildingAuthoring author)
        {
            using (new EditorGUI.DisabledScope(EditorApplication.isPlayingOrWillChangePlaymode || EditorUtility.IsPersistent(author)))
            {
                string key = Key(author);
                bool enabled = SessionState.GetBool(key, false);
                bool next = EditorGUILayout.ToggleLeft("烘焙预制体时另存移动端副本（本次会话）", enabled);
                if (next != enabled) SessionState.SetBool(key, next);
                if (next)
                    EditorGUILayout.HelpBox("仅当前建筑。BAKE → Prefab 或更新预制体时，合并相邻等价的不透明材质槽、去重顶点并压缩索引。嵌套模块优先复用共享网格。有收益才另存副本，不创建新 LOD，不处理场景对象。", MessageType.Info);
            }
        }

        internal static void AfterBake(HEU_BakedEventData data)
        {
            if (!data.CookSuccess || !data.Asset || data.OutputObjects == null || EditorApplication.isPlayingOrWillChangePlaymode) return;
            var author = data.Asset.GetComponentInParent<StreetBuildingAuthoring>(true);
            if (!author || !SessionState.GetBool(Key(author), false)) return;

            // Standalone 更新可返回一组场景子件。只接收持久化的主 Prefab，避免把子件误作整栋。
            foreach (var output in data.OutputObjects)
            {
                if (!output || !EditorUtility.IsPersistent(output) || !AssetDatabase.IsMainAsset(output)) continue;
                string source = AssetDatabase.GetAssetPath(output);
                if (!source.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase)) continue;
                try
                {
                    string target = Publish(source);
                    if (target == null)
                        Debug.Log("当前建筑没有可精简的网格或材质槽，已保留原始 Bake，未创建重复副本。", output);
                    else Debug.Log("移动端副本已保存到 " + target, AssetDatabase.LoadMainAssetAtPath(target));
                }
                catch (Exception e)
                {
                    // 原生 Bake 已成功。独立发布失败不得干扰插件清理对象或原生返回值。
                    Debug.LogWarning($"原始 Bake 已完成，未能另存移动端副本。{source}\n{e.Message}", author);
                }
            }
        }

        internal static string Publish(string source)
        {
            if (!source.StartsWith("Assets/", StringComparison.Ordinal)
                || source.StartsWith(StreetBuildingMobileBake.Root + "/Mobile_", StringComparison.Ordinal)
                || PrefabUtility.GetPrefabAssetType(AssetDatabase.LoadMainAssetAtPath(source)) != PrefabAssetType.Regular)
                throw new InvalidOperationException("只接受原生 Bake 生成的独立预制体。");

            var pending = new List<Mesh>();
            var root = PrefabUtility.LoadPrefabContents(source);
            try
            {
                if (root.GetComponentsInChildren<MonoBehaviour>(true).Length != 0)
                    throw new InvalidOperationException("预制体含脚本或缺失组件，不能安全改写槽位。");
                Optimize(StreetBuildingCityBakeOutputs.GetVisualMeshFilters(root), pending);
                if (pending.Count == 0) return null;
                return StreetBuildingMobileBake.InNewFolder(folder =>
                {
                    for (int i = 0; i < pending.Count; i++)
                    {
                        string file = folder + "/Mesh_" + i + ".asset";
                        AssetDatabase.CreateAsset(pending[i], file);
                        if (AssetDatabase.GetAssetPath(pending[i]) != file) throw new IOException("网格保存失败。");
                    }
                    // 在网格持久化后登记嵌套实例的覆盖，否则引用可能被序列化为 null。
                    var changed = new HashSet<Mesh>(pending);
                    foreach (var filter in root.GetComponentsInChildren<MeshFilter>(true))
                        if (changed.Contains(filter.sharedMesh) && PrefabUtility.IsPartOfPrefabInstance(filter))
                            PrefabUtility.RecordPrefabInstancePropertyModifications(filter);
                    string path = folder + "/" + Path.GetFileName(source);
                    var copy = PrefabUtility.SaveAsPrefabAsset(root, path, out bool saved);
                    if (!saved || !copy) throw new IOException("无法保存移动端预制体。");
                    var actual = copy.GetComponentsInChildren<MeshFilter>(true);
                    var expected = root.GetComponentsInChildren<MeshFilter>(true);
                    var actualRenderers = copy.GetComponentsInChildren<MeshRenderer>(true);
                    var renderers = root.GetComponentsInChildren<MeshRenderer>(true);
                    if (!actual.Select(f => f.sharedMesh).SequenceEqual(expected.Select(f => f.sharedMesh))
                        || actualRenderers.Length != renderers.Length
                        || renderers.Where((r, i) => !actualRenderers[i].sharedMaterials.SequenceEqual(r.sharedMaterials)).Any())
                        throw new IOException("移动端副本的网格或材质引用与预期不一致。");
                    return path;
                });
            }
            finally
            {
                PrefabUtility.UnloadPrefabContents(root);
                foreach (var mesh in pending)
                    if (mesh && !EditorUtility.IsPersistent(mesh)) UnityEngine.Object.DestroyImmediate(mesh);
            }
        }

        private static void Optimize(MeshFilter[] filters, List<Mesh> pending)
        {
            var materials = new StreetBuildingMobileMaterials();
            // 同一模块的重复实例共用网格。几何只依赖槽映射和顶点策略，材质引用则逐 Renderer 保留。
            var meshes = new Dictionary<(Mesh mesh, string map, bool weld), Mesh>();
            foreach (var filter in filters)
            {
                var renderer = filter.GetComponent<MeshRenderer>();
                if (renderer.additionalVertexStreams || renderer.HasPropertyBlock() || renderer.isPartOfStaticBatch)
                    throw new InvalidOperationException(renderer.name + " 含额外渲染数据。");
                var source = filter.sharedMesh;
                var slots = renderer.sharedMaterials;
                int[] map = materials.Map(slots, true, out var compact);
                // 无法减少槽数或缩短索引时，嵌套模块保持原网格身份，便于跨楼实例化。
                // 即使复制完全相同的墙面，也可能改变共面模块的绘制次序。
                if (compact.Length == slots.Length && source.subMeshCount == slots.Length &&
                    source.indexFormat == UnityEngine.Rendering.IndexFormat.UInt16 && PrefabUtility.IsPartOfPrefabInstance(filter))
                    continue;
                bool weld = StreetBuildingMobileMesh.CanWeld(slots);
                var key = (source, string.Join(",", map), weld);
                if (!meshes.TryGetValue(key, out var mesh))
                {
                    var optimized = StreetBuildingMobileMesh.Build(source, map, weld, true);
                    // 不复制没有收益的共享 FBX 网格，避免拆散已有的实例化批次。
                    mesh = source;
                    if (optimized.vertexCount < source.vertexCount || optimized.indexFormat != source.indexFormat
                        || compact.Length < slots.Length)
                    {
                        pending.Add(optimized);
                        mesh = optimized;
                    }
                    else UnityEngine.Object.DestroyImmediate(optimized);
                    meshes.Add(key, mesh);
                }
                if (mesh == source) continue;
                filter.sharedMesh = mesh;
                if (compact.Length == slots.Length) continue;
                renderer.sharedMaterials = compact;
                if (PrefabUtility.IsPartOfPrefabInstance(renderer))
                    PrefabUtility.RecordPrefabInstancePropertyModifications(renderer);
            }
        }
    }
}
#endif
