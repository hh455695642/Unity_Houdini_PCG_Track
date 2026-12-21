#if UNITY_EDITOR
using System;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace PCGBike.Editor.Buildings
{
    /// <summary>只新建风格配置。手动命名和按目录命名使用同一份分层初始化逻辑。</summary>
    public static class StreetBuildingProjectOwnedStyleBuilder
    {
        public const string BrickStyleFolder = "urban_brick_mixeduse_01";
        public const string StuccoStyleFolder = "urban_stucco_residential_01";
        public const string ScenePath = "Assets/PCG/Scenes/PCG_Building.unity";
        public const string ShowcaseRootName = "Phase4_ProjectOwned_Showcase";

        [MenuItem("Assets/Create/PCG/沿街建筑/新建风格配置…")]
        private static void CreateStyleAsset()
        {
            string folder = SelectedFolder();
            if (IsStyleFolder(folder))
            {
                int choice = EditorUtility.DisplayDialogComplex("新建风格配置",
                    $"目标目录\n{folder}\n\n按目录命名将创建 {StyleFileName(folder)}。目录或子目录已有风格时不会创建。",
                    "手动命名", "取消", "按目录命名");
                if (choice == 1) return;
                if (choice == 2)
                {
                    try { CreateForFolder(folder); }
                    catch (InvalidOperationException e) { EditorUtility.DisplayDialog("未创建风格配置", e.Message, "确定"); }
                    return;
                }
            }
            // 未选中 PCG 子目录时沿用 Project 的原生命名操作，不猜测目标路径。
            ProjectWindowUtil.CreateAsset(StreetBuildingLayerMigration.CreateStyle(), "SBStyle_New.asset");
        }

        private static bool IsStyleFolder(string folder) =>
            !string.IsNullOrEmpty(folder) && folder.StartsWith("Assets/PCG/", StringComparison.Ordinal)
            && AssetDatabase.IsValidFolder(folder);

        private static string StyleFileName(string folder) => "SBStyle_" + Path.GetFileName(folder).ToLowerInvariant() + ".asset";

        // 保留原有自动化调用入口，不弹出交互窗口。
        public static void CreateStyleConfigWizard()
            => CreateForFolder(SelectedFolder());

        private static void CreateForFolder(string folder)
        {
            if (!IsStyleFolder(folder))
                throw new InvalidOperationException("请选择 Assets/PCG 下的目标文件夹。");
            string[] existing = AssetDatabase.FindAssets("t:StreetBuildingStyleConfig", new[] { folder });
            if (existing.Length > 0)
                throw new InvalidOperationException("目标目录或子目录已有风格配置。\n"
                                                    + AssetDatabase.GUIDToAssetPath(existing[0]));

            string path = folder + "/" + StyleFileName(folder);
            if (File.Exists(path) || File.Exists(path + ".meta") || AssetDatabase.GenerateUniqueAssetPath(path) != path)
                throw new InvalidOperationException("目标名称已被占用。\n" + path);
            var style = StreetBuildingLayerMigration.CreateStyle();
            AssetDatabase.CreateAsset(style, path);
            AssetDatabase.SaveAssetIfDirty(style);
            Selection.activeObject = style;
            EditorGUIUtility.PingObject(style);
            Debug.Log("已新建风格配置 " + path, style);
        }

        private static string SelectedFolder()
        {
            string path = AssetDatabase.GetAssetPath(Selection.activeObject);
            if (string.IsNullOrEmpty(path)) return null;
            if (AssetDatabase.IsValidFolder(path)) return path.Replace('\\', '/');
            return Path.GetDirectoryName(path)?.Replace('\\', '/');
        }
    }
}
#endif
