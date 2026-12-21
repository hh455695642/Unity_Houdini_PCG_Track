#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace PCGBike.Editor.Buildings
{
    // 只处理静态发布副本。保留原顶点布局和每个三角形的索引顺序，不重建法线、UV 或切线。
    internal static class StreetBuildingMobileMesh
    {
        // 字典只存顶点编号。哈希碰撞时必须比较全部字节，包括 UV 接缝、硬边、颜色及附加通道。
        private sealed class VertexComparer : IEqualityComparer<int>
        {
            private readonly byte[] bytes;
            private readonly int stride;
            internal VertexComparer(byte[] bytes, int stride) { this.bytes = bytes; this.stride = stride; }

            public bool Equals(int a, int b) => bytes.AsSpan(a * stride, stride).SequenceEqual(bytes.AsSpan(b * stride, stride));

            public int GetHashCode(int vertex)
            {
                unchecked
                {
                    int hash = (int)2166136261u;
                    int start = vertex * stride;
                    for (int i = start; i < start + stride; i++) hash = (hash ^ bytes[i]) * 16777619;
                    return hash;
                }
            }
        }

        internal static long Bytes(Mesh mesh)
        {
            using var data = MeshUtility.AcquireReadOnlyMeshData(mesh);
            var view = data[0];
            long total = view.GetIndexData<byte>().Length;
            for (int stream = 0; stream < view.vertexBufferCount; stream++)
                total += view.GetVertexData<byte>(stream).Length;
            return total;
        }

        // 未审核的着色器可能读取顶点编号，不能因数据相同就重排。
        internal static bool CanWeld(Material[] slots) => slots.All(m =>
            AssetDatabase.GetAssetPath(m.shader) is "Packages/com.unity.render-pipelines.universal/Shaders/Lit.shader"
                or "Assets/PCG/Shaders/PCG_CityRoad_SimpleSurface.shader");

        internal static Mesh Build(Mesh source, int[] slots, bool weld, bool compactIndices)
        {
            if (source == null || source.vertexCount == 0 || source.subMeshCount == 0 || slots.Length != source.subMeshCount)
                throw new InvalidOperationException("网格、子网格与材质槽不匹配。");
            if (source.vertexBufferCount != 1 || source.bindposeCount != 0 || source.blendShapeCount != 0
                || source.HasVertexAttribute(VertexAttribute.BlendIndices) || source.HasVertexAttribute(VertexAttribute.BlendWeight))
                throw new InvalidOperationException(source.name + " 需要单流静态网格，保留源文件。");

            using var data = MeshUtility.AcquireReadOnlyMeshData(source);
            var input = data[0];
            var bytes = input.GetVertexData<byte>().ToArray();
            int stride = source.GetVertexBufferStride(0);
            var remap = new int[input.vertexCount];
            Array.Fill(remap, -1);
            var unique = weld ? new Dictionary<int, int>(input.vertexCount, new VertexComparer(bytes, stride)) : null;
            var output = weld ? new byte[bytes.Length] : bytes;
            int count = weld ? 0 : input.vertexCount;
            int Remap(int old)
            {
                if ((uint)old >= (uint)remap.Length) throw new InvalidOperationException(source.name + " 顶点索引越界。");
                if (!weld) return old;
                if (remap[old] >= 0) return remap[old];
                if (!unique.TryGetValue(old, out int index))
                {
                    index = count++;
                    unique.Add(old, index);
                    Buffer.BlockCopy(bytes, old * stride, output, index * stride, stride);
                }
                return remap[old] = index;
            }

            var parts = new List<SubMeshDescriptor>(slots.Length);
            // 编辑器只读视图也能读取关闭 Read/Write 的 FBX，不触发重新导入。
            bool narrow = input.indexFormat == IndexFormat.UInt16;
            var small = narrow ? input.GetIndexData<ushort>() : default;
            var wide = narrow ? default : input.GetIndexData<int>();
            var indices = new List<int>(narrow ? small.Length : wide.Length);
            for (int i = 0; i < slots.Length; i++)
            {
                var sub = input.GetSubMesh(i);
                if (sub.topology != MeshTopology.Triangles || sub.indexCount == 0 || sub.indexCount % 3 != 0 || sub.baseVertex != 0)
                    throw new InvalidOperationException($"{source.name} 子网格 {i} 要求非空三角面和零基址。");
                int start = indices.Count, low = int.MaxValue, high = -1;
                // 每个槽只追加，不跨材质重排。底层 Unity 缓冲可含对齐空隙，按描述符读取。
                for (int j = sub.indexStart; j < sub.indexStart + sub.indexCount; j++)
                {
                    int vertex = Remap(narrow ? small[j] : wide[j]);
                    low = Math.Min(low, vertex); high = Math.Max(high, vertex);
                    indices.Add(vertex);
                }

                Bounds bounds = sub.bounds;
                if (i > 0 && slots[i] == parts.Count - 1)
                {
                    var previous = parts[parts.Count - 1];
                    start = previous.indexStart;
                    low = Math.Min(low, previous.firstVertex);
                    high = Math.Max(high, previous.firstVertex + previous.vertexCount - 1);
                    bounds.Encapsulate(previous.bounds);
                    parts.RemoveAt(parts.Count - 1);
                }
                if (slots[i] != parts.Count) throw new InvalidOperationException("材质映射改变了绘制次序。");
                parts.Add(new SubMeshDescriptor(start, indices.Count - start)
                    { firstVertex = low, vertexCount = high - low + 1, bounds = bounds });
            }

            // 部分移动 GPU 保留 0xffff，不把它作为有效的 UInt16 顶点编号。
            var format = compactIndices && count <= ushort.MaxValue ? IndexFormat.UInt16 : source.indexFormat;
            var result = new Mesh { name = source.name + "_Mobile" };
            try
            {
                const MeshUpdateFlags flags = MeshUpdateFlags.DontRecalculateBounds;
                result.SetVertexBufferParams(count, source.GetVertexAttributes());
                if (result.GetVertexBufferStride(0) != stride || !result.GetVertexAttributes().SequenceEqual(source.GetVertexAttributes())
                    || source.GetVertexAttributes().Any(a => source.GetVertexAttributeOffset(a.attribute) != result.GetVertexAttributeOffset(a.attribute)))
                    throw new InvalidOperationException(source.name + " 顶点布局无法逐字节保留。");
                result.SetVertexBufferData(output, 0, 0, count * stride, 0, flags);
                result.SetIndexBufferParams(indices.Count, format);
                if (format == IndexFormat.UInt16)
                    result.SetIndexBufferData(indices.ConvertAll(v => checked((ushort)v)), 0, 0, indices.Count, flags);
                else result.SetIndexBufferData(indices, 0, 0, indices.Count, flags);
                result.subMeshCount = parts.Count;
                for (int i = 0; i < parts.Count; i++) result.SetSubMesh(i, parts[i], flags);
                result.bounds = source.bounds;
                return result;
            }
            catch
            {
                UnityEngine.Object.DestroyImmediate(result);
                throw;
            }
        }
    }
}
#endif
