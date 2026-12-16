#if UNITY_EDITOR
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using HoudiniEngineUnity;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    // 仅在编辑器观察失效、提交或 Bake 时运行。复用 HEU 的实际上传顺序与 LOD 筛选。
    internal static class StreetBuildingBakeInputs
    {
        // PreCook 时 GetConnectedInputCount 可能仍对应上一次 Cook。以本次提交的输入列表为准。
        internal static bool HasSource(HEU_InputNode input)
            => input?.GetInputEntryGameObjects() is { } entries && System.Array.Exists(entries, go => go != null);

        internal static string DescribeInput(HEU_InputNode input, HashSet<int> observed)
        {
            if (input == null) return "none";
            observed?.Add(input.GetInstanceID());
            var objects = input.GetInputEntryGameObjects();
            if (objects == null || objects.Length == 0) return string.Empty;
            var preset = new HEU_InputPreset();
            input.PopulateInputPreset(preset, false);
            var text = new StringBuilder().Append(input.ObjectType).Append('|')
                .Append(input.KeepWorldTransform).Append('|').Append(input.PackGeometryBeforeMerging);
            for (int index = 0; index < objects.Length; ++index)
            {
                var go = objects[index];
                text.Append(';').Append(go == null ? "null" : Describe(go, observed));
                if (go == null || index >= preset._inputObjectPresets.Count) continue;
                var entry = preset._inputObjectPresets[index];
                if (!entry._useTransformOffset) continue;
                text.Append(entry._translateOffset.ToString("R", CultureInfo.InvariantCulture))
                    .Append(entry._rotateOffset.ToString("R", CultureInfo.InvariantCulture))
                    .Append(entry._scaleOffset.ToString("R", CultureInfo.InvariantCulture));
            }
            return text.ToString();
        }

        // HEU 自动检查变换，不检查原地改写的顶点或索引。复用 Inspector 的上传标志，
        // 保留输入对象、偏移及连接，仅在输入确实改变时请求本次 Cook 重传。
        internal static void PrepareUpload(HEU_HoudiniAsset asset, StreetBuildingPanelState.State state)
        {
            for (int i = 0; i < 2; i++)
            {
                var input = asset.GetInputNodeByIndex(i);
                if (input == null || input.ObjectType != HEU_InputObjectTypeWrapper.UNITY_MESH) continue;
                string key = "__input" + i;
                string current = state.Submitted.Find(row => row.name == key)?.value;
                if (current == state.Result?.inputs?.Find(row => row.name == key)?.value
                    || (!HasSource(input) && input.GetConnectedInputCount() == 0)) continue;
                using var serialized = new SerializedObject(input);
                var upload = serialized.FindProperty("_requiresUpload");
                if (upload == null) throw new System.InvalidOperationException($"无法标记建筑输入 {i} 重新上传。");
                upload.boolValue = true;
                serialized.ApplyModifiedPropertiesWithoutUndo();
            }
        }

        internal static string Describe(GameObject root, HashSet<int> observed)
        {
            var hash = new Hash128();
            void Track(Object obj)
            {
                if (obj != null) observed?.Add(obj.GetInstanceID());
            }

            void IncludeTransform(Transform transform)
            {
                hash.Append(GlobalObjectId.GetGlobalObjectIdSlow(transform.gameObject).ToString());
                hash.Append(transform.localToWorldMatrix.ToString("R", CultureInfo.InvariantCulture));
                for (var t = transform; observed != null && t != null; t = t.parent)
                {
                    Track(t);
                    Track(t.gameObject);
                }
            }

            IncludeTransform(root.transform);
            Track(root.GetComponent<LODGroup>());
            var reader = HEU_InputUtility.GetInputInterfaceByType(typeof(HEU_InputInterfaceMesh)) as HEU_InputInterfaceMesh;
            if (reader == null) throw new System.InvalidOperationException("Houdini 网格输入接口不可用。");
            var meshes = reader.GenerateMeshDatasFromGameObject(root);
            foreach (var entry in meshes._inputMeshes)
            {
                var t = entry._transform;
                IncludeTransform(t);
                Track(t.GetComponent<MeshFilter>());
                Track(t.GetComponent<SkinnedMeshRenderer>());
                var mesh = entry._mesh;
                Track(mesh);
                hash.Append(entry._meshName);
                hash.Append(entry._LODScreenTransition);
                hash.Append(GlobalObjectId.GetGlobalObjectIdSlow(mesh).ToString());
                var path = AssetDatabase.GetAssetPath(mesh);
                if (!string.IsNullOrEmpty(path) && !EditorUtility.IsDirty(mesh))
                {
                    hash.Append(AssetDatabase.GetAssetDependencyHash(path).ToString());
                    continue;
                }
                // 未保存的网格没有可靠的资产依赖哈希。直接散列原生数据，避免复制顶点数组。
                using var data = MeshUtility.AcquireReadOnlyMeshData(mesh);
                var view = data[0];
                hash.Append(view.vertexCount);
                for (int i = 0; i < view.vertexBufferCount; ++i)
                    hash.Append(view.GetVertexData<byte>(i));
                hash.Append(view.GetIndexData<byte>());
                for (int i = 0; i < view.subMeshCount; ++i)
                {
                    var sub = view.GetSubMesh(i);
                    hash.Append((int)sub.topology);
                    hash.Append(sub.baseVertex);
                    hash.Append(sub.indexStart);
                    hash.Append(sub.indexCount);
                }
            }
            return hash.ToString();
        }
    }
}
#endif
