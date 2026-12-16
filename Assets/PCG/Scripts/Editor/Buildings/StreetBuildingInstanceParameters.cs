#if UNITY_EDITOR
using System;
using System.Reflection;
using System.Collections.Generic;
using HoudiniEngineUnity;
using UnityEditor;

namespace PCGBike.Editor.Buildings
{
    // HEU omits hidden parameters from its Inspector cache. Read/write the real
    // HAPI node when absent, without changing plugin code or exposing bridge data.
    internal static class StreetBuildingInstanceParameters
    {
        // 附件重抽仍须采纳其它分组尚未提交的编辑。仅在同步提交期间比较 HAPI 的真实值，
        // 不以 Inspector 缓存代替实例，也不让同值写入使上游 SOP 再次失效。
        private static HEU_HoudiniAsset compareAsset;
        internal readonly struct ChangedValuesOnly : IDisposable
        {
            private readonly HEU_HoudiniAsset previous;
            internal ChangedValuesOnly(HEU_HoudiniAsset asset)
            {
                previous = compareAsset;
                compareAsset = asset;
            }
            public void Dispose() => compareAsset = previous;
        }

        // 编辑期故障注入点；默认为空，累计回归验证 preset 提交失败的事务边界。
        internal static Action BeforeSavePreset;
        internal static Dictionary<string, UnityEngine.Object> CaptureReferences(UnityEngine.Object target)
        {
            var refs = new Dictionary<string, UnityEngine.Object>();
            var iterator = new SerializedObject(target).GetIterator();
            while (iterator.Next(true)) if (iterator.propertyType == SerializedPropertyType.ObjectReference)
                refs[iterator.propertyPath] = iterator.objectReferenceValue;
            return refs;
        }
        internal static void RestoreReferences(UnityEngine.Object target, Dictionary<string, UnityEngine.Object> refs)
        {
            var serialized = new SerializedObject(target);
            foreach (var pair in refs)
            {
                var property = serialized.FindProperty(pair.Key);
                if (property?.propertyType == SerializedPropertyType.ObjectReference) property.objectReferenceValue = pair.Value;
            }
            serialized.ApplyModifiedPropertiesWithoutUndo();
        }
        internal static byte[] SavedPreset(HEU_HoudiniAsset a) =>
            typeof(HEU_Parameters).GetMethod("GetPresetData", BindingFlags.Instance | BindingFlags.NonPublic)
                ?.Invoke(a.Parameters, null) as byte[];

        internal static void SavePreset(HEU_HoudiniAsset a)
        {
            BeforeSavePreset?.Invoke();
            var session = a.GetAssetSession(false);
            if (session == null || !session.GetPreset(a.AssetID, out byte[] data))
                throw new InvalidOperationException("无法保存实例参数预设。");
            typeof(HEU_Parameters).GetMethod("SetPresetData", BindingFlags.Instance | BindingFlags.NonPublic)
                .Invoke(a.Parameters, new object[] { data });
        }

        internal static void RestorePreset(HEU_HoudiniAsset a)
        {
            var data = SavedPreset(a);
            if (data?.Length > 0 && !a.GetAssetSession(false).SetPreset(a.AssetID, data))
                throw new InvalidOperationException("无法恢复实例参数预设。");
        }

        internal static bool Exists(HEU_HoudiniAsset a, string name) => TryParameterId(a, name, out _);

        private static bool TryParameterId(HEU_HoudiniAsset a, string name, out int id)
        {
            id = -1;
            if (a == null || a.AssetID < 0) return false;
            var session = a.GetAssetSession(false);
            // HAPI can succeed with an invalid ID when an optional multiparm row no longer exists.
            return session != null && session.GetParmIDFromName(a.AssetID, name, out id) && id >= 0;
        }

        internal static int Int(HEU_HoudiniAsset a, string name, int fallback = 0)
        {
            if (a == null || a.AssetID < 0 || a.Parameters == null) return fallback;
            var p = a.Parameters.GetParameter(name);
            if (p?._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_MULTIPARMLIST) return p._parmInfo.instanceCount;
            if (p?._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_TOGGLE) return p._toggle ? 1 : 0;
            if (p?._intValues?.Length > 0) return p._intValues[0];
            var session = a.GetAssetSession(false);
            if (session == null || !TryParameterId(a, name, out int id)) return fallback;
            // HAPI 以布局信息报告多参数行数。字段隐藏时 HEU 不再存行数。
            if (StreetBuildingParameterTransaction.IsStructure(name))
                return FindInfo(a, name, id).instanceCount;
            return session.GetParamIntValue(a.AssetID, name, 0, out int value) ? value : fallback;
        }

        internal static string String(HEU_HoudiniAsset a, string name)
        {
            if (a == null || a.AssetID < 0 || a.Parameters == null) return string.Empty;
            var p = a.Parameters.GetParameter(name);
            if (p?._stringValues?.Length > 0) return p._stringValues[0];
            var s = a.GetAssetSession(false);
            return s != null && s.GetParmStringValue(a.AssetID, name, 0, false, out int handle)
                ? HEU_SessionManager.GetString(handle, s) : string.Empty;
        }

        internal static float Float(HEU_HoudiniAsset a, string name, float fallback = 0)
        {
            if (a == null || a.AssetID < 0) return fallback;
            var p = a?.Parameters?.GetParameter(name);
            if (p?._floatValues?.Length > 0) return p._floatValues[0];
            var s = a?.GetAssetSession(false);
            return s != null && TryParameterId(a, name, out _)
                && s.GetParamFloatValue(a.AssetID, name, 0, out float value) ? value : fallback;
        }

        internal static HAPI_ParmInfo Info(HEU_HoudiniAsset a, string name)
        {
            var cached = a.Parameters.GetParameter(name);
            if (cached != null) return cached._parmInfo;
            if (!TryParameterId(a, name, out int id))
                throw new InvalidOperationException("Missing HDA parameter: " + name);
            // Hidden conditional fields have no HEU Inspector cache; their type
            // still comes from HAPI. Only queried during explicit generation.
            return FindInfo(a, name, id);
        }

        internal static void SetFloat(HEU_HoudiniAsset a, string name, float value)
        {
            var session = a.GetAssetSession(false);
            bool same = compareAsset == a && session.GetParamFloatValue(a.AssetID, name, 0, out float current)
                && current == value;
            if (!same && !session.SetParamFloatValue(a.AssetID, name, 0, value))
                throw new InvalidOperationException(name + " rejected by HAPI.");
            var p = a.Parameters.GetParameter(name);
            if (p?._floatValues?.Length > 0) p._floatValues[0] = value;
        }

        private static HAPI_ParmInfo FindInfo(HEU_HoudiniAsset a, string name, int id)
        {
            var node = new HAPI_NodeInfo(); var s = a.GetAssetSession(false);
            if (!s.GetNodeInfo(a.AssetID, ref node, false)) throw new InvalidOperationException("HAPI instance unavailable");
            var parms = new HAPI_ParmInfo[node.parmCount];
            if (!s.GetParams(a.AssetID, parms, 0, parms.Length)) throw new InvalidOperationException("HAPI parameters unreadable");
            foreach (var p in parms) if (p.id == id) return p;
            throw new InvalidOperationException($"HAPI parameter metadata missing: {name} (ID {id}).");
        }

        // Multiparm 结构变化只刷新缓存，不 Cook。项目适配层封装现有插件的私有缓存入口。
        // 扩展点：若 HEU 将来公开此 API，只替换此处；不修改插件文件或序列化结构。
        internal static void RefreshCache(HEU_HoudiniAsset a)
        {
            var method = typeof(HEU_HoudiniAsset).GetMethod("GenerateParameters", BindingFlags.Instance | BindingFlags.NonPublic);
            if (method == null) throw new InvalidOperationException("HEU parameter cache refresh API unavailable.");
            var session = a.GetAssetSession(false); var info = new HAPI_NodeInfo();
            if (!session.GetNodeInfo(a.AssetID, ref info, false)) throw new InvalidOperationException("HAPI instance unavailable");
            typeof(HEU_HoudiniAsset).GetField("_nodeInfo", BindingFlags.Instance | BindingFlags.NonPublic)?.SetValue(a, info);
            method.Invoke(a, new object[] { session });
            StreetBuildingPanelState.InvalidateSchema(a);
        }

        internal static void SetInt(HEU_HoudiniAsset a, string name, int value)
        {
            var session = a.GetAssetSession(false);
            bool same = compareAsset == a && !StreetBuildingParameterTransaction.IsStructure(name)
                && session.GetParamIntValue(a.AssetID, name, 0, out int current) && current == value;
            if (!same && !session.SetParamIntValue(a.AssetID, name, 0, value))
                throw new InvalidOperationException(name + " rejected by HAPI.");
            var p = a.Parameters.GetParameter(name);
            if (p == null) return;
            if (p._parmInfo.type == HAPI_ParmType.HAPI_PARMTYPE_MULTIPARMLIST) p._parmInfo.instanceCount = value;
            if (p._intValues?.Length > 0) p._intValues[0] = value;
            p._toggle = value != 0;
            if (p._choiceIntValues != null)
                p._choiceValue = Array.IndexOf(p._choiceIntValues, value);
            else p._choiceValue = value;
        }

        internal static void SetString(HEU_HoudiniAsset a, string name, string value)
        {
            var session = a.GetAssetSession(false);
            bool same = compareAsset == a && session.GetParmStringValue(a.AssetID, name, 0, false, out int handle)
                && HEU_SessionManager.GetString(handle, session) == (value ?? string.Empty);
            if (!same && !session.SetParamStringValue(a.AssetID, name, value ?? string.Empty, 0))
                throw new InvalidOperationException(name + " rejected by HAPI.");
            var p = a.Parameters.GetParameter(name);
            if (p?._stringValues?.Length > 0) p._stringValues[0] = value ?? string.Empty;
        }
    }
}
#endif
