#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace PCGBike.Editor.Buildings
{
    // 每次审查或发布创建一个实例。缓存只在同一次编辑器操作内有效，绝不跨发布复用引用。
    internal sealed class StreetBuildingMobileMaterials
    {
        private const string LitPath = "Packages/com.unity.render-pipelines.universal/Shaders/Lit.shader";
        private static readonly Regex ObjectName = new(@"""m_Name""\s*:\s*""(?:[^""\\]|\\.)*""");
        private readonly Dictionary<Material, string> signatures = new();

        internal int[] Map(Material[] slots, bool merge, out Material[] compact)
        {
            if (slots == null) throw new ArgumentNullException(nameof(slots));
            var map = new int[slots.Length];
            var kept = new List<Material>(slots.Length);
            string last = null;
            for (int i = 0; i < slots.Length; i++)
            {
                var material = slots[i];
                if (material == null || material.shader == null || material.shader.name == "Hidden/InternalErrorShader")
                    throw new InvalidOperationException($"建筑材质槽 {i} 缺少材质或 Shader。");

                // 只合并连续等价的不透明槽，保持原始索引及重合面的绘制顺序。透明槽即使引用相同也独立保留。
                string key = merge && slots.Length > 1 ? Signature(material) : null;
                if (key == null || key != last || !SameTextures(kept[kept.Count - 1], material))
                    kept.Add(material);
                map[i] = kept.Count - 1;
                last = key;
            }
            compact = kept.ToArray();
            return map;
        }

        private string Signature(Material material)
        {
            if (signatures.TryGetValue(material, out var key)) return key;
            if (CanMerge(material))
            {
                // 直接比较完整序列化内容，包括关键字、禁用 Pass、GI、Instancing、纹理 ST 和隐藏属性。
                // 只忽略唯一的对象名称，遇到无法识别的序列化结构则保持原槽。
                string json = EditorJsonUtility.ToJson(material);
                Match name = ObjectName.Match(json);
                if (name.Success && !name.NextMatch().Success && json.Contains("\"m_SavedProperties\""))
                    key = json.Remove(name.Index, name.Length);
            }
            return signatures[material] = key;
        }

        // 扩展 Shader 白名单前需单独核实混合、深度、模板及与顶点/图元编号相关的行为。
        private static bool CanMerge(Material m)
            => m.shader.name == "Universal Render Pipeline/Lit" && AssetDatabase.GetAssetPath(m.shader) == LitPath
                && EditorUtility.IsPersistent(m) && AssetDatabase.IsMainAsset(m) && !m.isVariant
                && AssetDatabase.GetAssetPath(m).EndsWith(".mat", StringComparison.OrdinalIgnoreCase)
                && m.renderQueue == (int)RenderQueue.Geometry && m.GetTag("RenderType", false) == "Opaque"
                && !m.IsKeywordEnabled("_SURFACE_TYPE_TRANSPARENT") && !m.IsKeywordEnabled("_ALPHATEST_ON")
                && m.GetFloat("_Surface") == 0 && m.GetFloat("_AlphaClip") == 0 && m.GetFloat("_AlphaToMask") == 0
                && m.GetFloat("_ZWrite") == 1 && m.GetFloat("_Cull") == (float)CullMode.Back
                && m.GetFloat("_SrcBlend") == 1 && m.GetFloat("_DstBlend") == 0
                && m.GetFloat("_SrcBlendAlpha") == 1 && m.GetFloat("_DstBlendAlpha") == 0;

        private static bool SameTextures(Material a, Material b)
        {
            if (a == b) return true;
            if (a.shader != b.shader || a.enableInstancing != b.enableInstancing) return false;
            // 额外核对 Unity 中实际绑定的纹理对象，避免仅靠相同的纹理名或资源路径判断子资产。
            var shader = a.shader;
            for (int i = 0; i < shader.GetPropertyCount(); i++)
            {
                if (shader.GetPropertyType(i) != ShaderPropertyType.Texture) continue;
                int id = shader.GetPropertyNameId(i);
                if (a.GetTexture(id) != b.GetTexture(id)) return false;
            }
            return true;
        }
    }
}
#endif
