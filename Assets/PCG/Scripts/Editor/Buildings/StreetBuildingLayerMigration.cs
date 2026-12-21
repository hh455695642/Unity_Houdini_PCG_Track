#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using PCGBike.Buildings;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    public static class StreetBuildingLayerMigration
    {
        internal static StreetBuildingStyleConfig CreateStyle()
        {
            var style = ScriptableObject.CreateInstance<StreetBuildingStyleConfig>();
            style.MigrateLayers();
            return style;
        }

        public static void Migrate(StreetBuildingStyleConfig style)
        {
            Undo.RecordObject(style, "迁移建筑三层配置");
            if (style.MigrateLayers()) EditorUtility.SetDirty(style);
        }

        public static void MigrateArcade(StreetBuildingStyleConfig style)
        {
            if (style == null || !style.NeedsArcadeMigration) return;
            Undo.RecordObject(style, "迁移首层骑楼构件");
            if (style.MigrateArcade()) EditorUtility.SetDirty(style);
        }

        // 保留旧配置批处理接口。日常迁移由 Inspector 按需提示，避免误触全项目迁移。
        public static void MigrateAll()
        {
            var originals = new Dictionary<StreetBuildingStyleConfig, string>();
            try
            {
                foreach (string guid in AssetDatabase.FindAssets("t:StreetBuildingStyleConfig"))
                {
                    string path = AssetDatabase.GUIDToAssetPath(guid);
                    if (!path.StartsWith("Assets/PCG/", StringComparison.Ordinal))
                        throw new InvalidOperationException("Style outside authorized PCG scope: " + path);
                    var style = AssetDatabase.LoadAssetAtPath<StreetBuildingStyleConfig>(path);
                    originals[style] = EditorJsonUtility.ToJson(style);
                    Migrate(style);
                }
                Debug.Log($"StreetBuilding layer migration PASS: {originals.Count} styles; assets not saved yet.");
            }
            catch
            {
                foreach (var item in originals) EditorJsonUtility.FromJsonOverwrite(item.Value, item.Key);
                throw;
            }
        }
    }
}
#endif
