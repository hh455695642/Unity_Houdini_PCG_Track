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
        [MenuItem("Assets/Create/PCG/Street Building/Style Config")]
        private static void CreateStyleAsset()
        {
            ProjectWindowUtil.CreateAsset(CreateStyle(), "SBStyle_New.asset");
        }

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

        // Do not save automatically: the regression gate owns persistence.
        [MenuItem("PCG/Street Building/Migrate All Styles To Layers")]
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
