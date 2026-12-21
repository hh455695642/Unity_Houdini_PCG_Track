#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace PCGBike.Editor.Buildings
{
    // 发布只接受已 Bake 的建筑。无需打开目标 Scene，不在 HEU 回调或导入回调中自动替换任何引用。
    public sealed class StreetBuildingMobileBake : EditorWindow
    {
        internal const string Root = "Assets/PCG/Generated/Buildings";
        [Flags] internal enum Options { Merge = 1, Weld = 2, ShortIndices = 4, Default = Merge | Weld | ShortIndices }

        [Serializable] internal sealed class Level
        {
            public string source, published, renderer;
            public int lod, triangles, slotsBefore, slotsAfter, verticesBefore, verticesAfter;
            public long bytesBefore, bytesAfter;
            public bool reducedIndices, instancing, overSlotBudget, overTriangleBudget;
        }

        [Serializable] internal sealed class Report
        {
            public string folder;
            public int buildings;
            public List<Level> levels = new();
            public string Summary() =>
                $"{buildings} 栋建筑，{levels.Count} 个可视网格\n" +
                $"材质槽 {levels.Sum(x => x.slotsBefore)} → {levels.Sum(x => x.slotsAfter)}，" +
                $"顶点 {levels.Sum(x => x.verticesBefore):N0} → {levels.Sum(x => x.verticesAfter):N0}\n" +
                $"原始缓冲减少 {levels.Sum(x => x.bytesBefore - x.bytesAfter) / 1048576.0:F2} MiB，" +
                $"{levels.Count(x => x.reducedIndices)} 个网格改用 16 位索引\n" +
                $"仍超过 3 槽的层级 {levels.Count(x => x.overSlotBudget)}，三角形超预算 {levels.Count(x => x.overTriangleBudget)}，" +
                $"未全部启用 Instancing 的层级 {levels.Count(x => !x.instancing)}";
        }

        [SerializeField] private Options options = Options.Default;
        private string message;
        private Vector2 scroll;
        private Report report;

        private const string Title = "移动端 Bake 发布";
        [MenuItem("PCG/沿街建筑/" + Title + "…", priority = 2200)]
        private static void Open() => GetWindow<StreetBuildingMobileBake>(Title);

        private void OnEnable() => titleContent = new GUIContent(Title);

        private void OnGUI()
        {
            EditorGUILayout.HelpBox("在项目窗口选已保存的场景、建筑预制体或目录。只处理 Generated/Buildings 下 Prefabs 目录中的 LOD 建筑。另存副本，不替换场景引用，不带入场景实例覆盖。", MessageType.Info);
            EditorGUI.BeginChangeCheck();
            Toggle(Options.Merge, "合并相邻等价的不透明 URP/Lit 槽");
            Toggle(Options.Weld, "删除未使用顶点并合并所有通道相同的顶点");
            Toggle(Options.ShortIndices, "容量允许时使用 16 位索引");
            if (EditorGUI.EndChangeCheck()) { report = null; message = null; }
            using (new EditorGUI.DisabledScope(EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.isCompiling))
            using (new EditorGUILayout.HorizontalScope())
            {
                if (GUILayout.Button("只读检查")) Run(false);
                if (GUILayout.Button("发布移动端副本")) Run(true);
            }
            if (!string.IsNullOrEmpty(message)) EditorGUILayout.HelpBox(message, MessageType.Info);
            if (report == null) return;
            scroll = EditorGUILayout.BeginScrollView(scroll);
            foreach (var level in report.levels)
            {
                string warning = (level.overSlotBudget ? "  槽位超预算" : "") + (level.overTriangleBudget ? "  三角形超预算" : "")
                    + (!level.instancing ? "  检查实例化" : "");
                var label = new GUIContent($"{Path.GetFileNameWithoutExtension(level.source)} · LOD{level.lod}   " +
                    $"{level.slotsBefore} → {level.slotsAfter} 槽   {level.triangles} 三角形{warning}", level.source);
                if (GUILayout.Button(label, EditorStyles.linkLabel))
                    EditorGUIUtility.PingObject(AssetDatabase.LoadMainAssetAtPath(level.published ?? level.source));
            }
            EditorGUILayout.EndScrollView();
        }

        private void Toggle(Options flag, string caption)
        {
            if (EditorGUILayout.ToggleLeft(caption, (options & flag) != 0)) options |= flag;
            else options &= ~flag;
        }

        private void Run(bool publish)
        {
            report = null;
            try
            {
                var inputs = Sources(Selection.assetGUIDs.Select(AssetDatabase.GUIDToAssetPath));
                report = Process(inputs, options, publish);
                message = report.Summary() + (publish ? "\n发布目录  " + report.folder : "\n仅审核，未写入资产。");
            }
            catch (Exception e) { message = (publish ? "发布失败。 " : "检查未完成。 ") + e.Message; }
        }

        internal static string[] Sources(IEnumerable<string> selection)
        {
            // 按完整路径区分同名 Prefab。场景只取直接依赖，排除备份、未使用的旧版本与发布目录。
            var paths = new SortedSet<string>(StringComparer.Ordinal);
            foreach (string path in selection)
            {
                if (string.IsNullOrEmpty(path)) continue;
                if (path.EndsWith(".unity", StringComparison.OrdinalIgnoreCase))
                    paths.UnionWith(AssetDatabase.GetDependencies(path, false));
                else if (AssetDatabase.IsValidFolder(path))
                    paths.UnionWith(AssetDatabase.FindAssets("t:Prefab", new[] { path }).Select(AssetDatabase.GUIDToAssetPath));
                else paths.Add(path);
            }
            return paths.Where(IsSource).ToArray();
        }

        private static bool IsSource(string path) => path.StartsWith(Root + "/", StringComparison.Ordinal)
            && !path.StartsWith(Root + "/Mobile_", StringComparison.Ordinal)
            && path.Contains("/Prefabs/") && path.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase);

        internal static Report Process(string[] paths, Options options, bool publish)
        {
            if (paths.Length == 0 || paths.Any(p => !IsSource(p)))
                throw new InvalidOperationException("请选择 Generated/Buildings 下的建筑 Prefab 或引用它们的场景。");
            var report = new Report();
            var materials = new StreetBuildingMobileMaterials();
            Report RunBatch(string folder)
            {
                report.folder = folder;
                foreach (var path in paths.Distinct())
                {
                    try { ProcessPrefab(path, materials, options, report); }
                    catch (Exception e) { throw new InvalidOperationException(path + "  " + e.Message, e); }
                    report.buildings++;
                }
                return report;
            }
            return publish ? InNewFolder(RunBatch) : RunBatch(null);
        }

        // 批量与原生 Prefab 发布共用失败回收逻辑，只能删除本次创建的目录。
        internal static T InNewFolder<T>(Func<string, T> publish)
        {
            string ownedGuid = AssetDatabase.CreateFolder(Root, "Mobile_" + DateTime.Now.ToString("yyyyMMdd_HHmmss"));
            string folder = AssetDatabase.GUIDToAssetPath(ownedGuid);
            if (string.IsNullOrEmpty(folder)) throw new IOException("无法创建独立发布目录。");
            try { return publish(folder); }
            catch
            {
                if (AssetDatabase.GUIDToAssetPath(ownedGuid) == folder
                    && folder.StartsWith(Root + "/Mobile_", StringComparison.Ordinal)
                    && !AssetDatabase.DeleteAsset(folder))
                    throw new IOException("发布失败，新建目录未能回收，请检查 " + folder);
                throw;
            }
        }

        internal static LOD[] Levels(GameObject root)
        {
            var group = root.GetComponent<LODGroup>();
            if (!group || root.GetComponentsInChildren<LODGroup>(true).Length != 1 || group.lodCount == 0)
                throw new InvalidOperationException("需要单栋、根节点带 LODGroup 的建筑。");
            var levels = group.GetLODs();
            var renderers = levels.SelectMany(l => l.renderers).ToArray();
            if (levels.Any(l => l.renderers.Length != 1)
                || renderers.Any(r => !r || !(r is MeshRenderer) || !r.transform.IsChildOf(root.transform))
                || renderers.Distinct().Count() != renderers.Length || root.GetComponentsInChildren<Renderer>(true).Length != renderers.Length)
                throw new InvalidOperationException("仅支持每级一个独立静态 Renderer 的建筑，未改动特殊布局。");
            return levels;
        }

        private static void ProcessPrefab(string path, StreetBuildingMobileMaterials materials, Options options, Report report)
        {
            bool publish = !string.IsNullOrEmpty(report.folder);
            var original = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!original || PrefabUtility.GetPrefabAssetType(original) != PrefabAssetType.Regular)
                throw new InvalidOperationException("缺失 Prefab 或包含变体继承。");
            var root = publish ? PrefabUtility.LoadPrefabContents(path) : original;
            string folder = null, target = null;
            try
            {
                // 脚本、嵌套 Prefab、额外顶点流或属性块可能依赖原槽号/顶点号，不自动改写。
                if (root.GetComponentsInChildren<Component>(true).Any(c => !c || c is MonoBehaviour
                    || (c.gameObject != root && PrefabUtility.IsAnyPrefabInstanceRoot(c.gameObject))))
                    throw new InvalidOperationException("含脚本、丢失组件或嵌套 Prefab，请单独审核。");
                var levels = Levels(root);
                if (publish)
                {
                    string guid = AssetDatabase.CreateFolder(report.folder, AssetDatabase.AssetPathToGUID(path));
                    folder = AssetDatabase.GUIDToAssetPath(guid);
                    if (string.IsNullOrEmpty(folder)) throw new IOException("创建建筑发布目录失败。");
                    target = folder + "/" + Path.GetFileName(path);
                }
                int near = 0;
                for (int i = 0; i < levels.Length; i++)
                {
                    var renderer = (MeshRenderer)levels[i].renderers[0];
                    var filter = renderer.GetComponent<MeshFilter>();
                    if (!filter || !filter.sharedMesh || renderer.additionalVertexStreams || renderer.HasPropertyBlock() || renderer.isPartOfStaticBatch)
                        throw new InvalidOperationException($"LOD{i} 缺失网格或有额外渲染数据。");
                    var mesh = filter.sharedMesh;
                    var slots = renderer.sharedMaterials;
                    var map = materials.Map(slots, (options & Options.Merge) != 0, out var output);
                    bool weld = (options & Options.Weld) != 0 && StreetBuildingMobileMesh.CanWeld(slots);
                    var copy = StreetBuildingMobileMesh.Build(mesh, map, weld, (options & Options.ShortIndices) != 0);
                    try
                    {
                        int triangles = Enumerable.Range(0, copy.subMeshCount).Sum(j => (int)copy.GetIndexCount(j)) / 3;
                        if (i == 0) near = triangles;
                        report.levels.Add(new Level
                        {
                            source = path, published = target, renderer = renderer.name, lod = i, triangles = triangles,
                            slotsBefore = slots.Length, slotsAfter = output.Length, verticesBefore = mesh.vertexCount,
                            verticesAfter = copy.vertexCount, reducedIndices = mesh.indexFormat != copy.indexFormat,
                            bytesBefore = StreetBuildingMobileMesh.Bytes(mesh), bytesAfter = StreetBuildingMobileMesh.Bytes(copy),
                            instancing = output.All(m => m.enableInstancing), overSlotBudget = output.Length > 3,
                            overTriangleBudget = i == 0 ? triangles > 12000 : i == 1 ? triangles * 100 > near * 35 : triangles > 200
                        });
                        if (!publish) continue;
                        string file = folder + "/LOD" + i + ".asset";
                        AssetDatabase.CreateAsset(copy, file);
                        if (AssetDatabase.GetAssetPath(copy) != file) throw new IOException("发布网格保存失败。");
                        filter.sharedMesh = copy;
                        renderer.sharedMaterials = output;
                    }
                    finally { if (!EditorUtility.IsPersistent(copy)) DestroyImmediate(copy); }
                }
                if (publish)
                {
                    var prefab = PrefabUtility.SaveAsPrefabAsset(root, target, out bool saved);
                    if (!saved || prefab == null)
                        throw new IOException("发布 Prefab 校验失败。");
                    var imported = Levels(prefab);
                    if (imported.Length != levels.Length) throw new IOException("发布副本的 LOD 数量不一致。");
                    for (int i = 0; i < levels.Length; i++)
                    {
                        var actual = imported[i].renderers[0];
                        var filter = actual.GetComponent<MeshFilter>();
                        if (!filter || AssetDatabase.GetAssetPath(filter.sharedMesh) != folder + "/LOD" + i + ".asset"
                            || !actual.sharedMaterials.SequenceEqual(levels[i].renderers[0].sharedMaterials))
                            throw new IOException($"发布副本 LOD{i} 的网格或材质引用不一致。");
                    }
                }
            }
            finally { if (publish) PrefabUtility.UnloadPrefabContents(root); }
        }
    }
}
#endif
