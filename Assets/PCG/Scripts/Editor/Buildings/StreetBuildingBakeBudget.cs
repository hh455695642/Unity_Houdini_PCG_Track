#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Linq;
using HoudiniEngineUnity;

namespace PCGBike.Editor.Buildings
{
    // 预算只约束正式 Bake。按骑楼追加后的实际实例点计数，不改生成请求或预览。
    internal static class StreetBuildingBakeBudget
    {
        internal const int Limit = 64;
        const string Output = "OUT_DETAIL_INSTANCES";
        const HAPI_AttributeOwner Point = HAPI_AttributeOwner.HAPI_ATTROWNER_POINT;

        internal static void EnsureCanBake(HEU_HoudiniAsset asset) => Read(asset, true);

        // 仅在成功 Cook 后读取一次。预览诊断失败不撤销已有生成结果。
        internal static string Describe(HEU_HoudiniAsset asset)
        {
            try { return Read(asset, false); }
            catch (Exception error) { return "细节实例预算待核验。" + error.Message; }
        }

        static string Read(HEU_HoudiniAsset asset, bool forBake)
        {
            var session = asset.GetAssetSession(false);
            var core = asset.GetObjectNodeByName("StreetBuildingCore");
            if (session == null || core == null)
                throw new InvalidOperationException("无法读取建筑输出，请重新生成后 Bake。");
            return Evaluate(session, core.GeoNodes.Where(g => g.GeoName == Output).Select(g => g.GeoID), forBake);
        }

        internal static string Evaluate(HEU_SessionBase session, IEnumerable<int> geoIds, bool forBake)
        {
            var counts = new SortedDictionary<int, (int normal, int arcade)>();
            bool found = false;
            foreach (int geo in geoIds.Distinct())
            {
                found = true;
                var info = new HAPI_GeoInfo();
                if (!session.GetGeoInfo(geo, ref info, false) || info.partCount < 0)
                    throw new InvalidOperationException($"无法读取 {Output} 的分块数量。");
                // HEU 可省略零点 Part。直接读 HAPI，避免依赖层级中已合并或隐藏的物体数。
                for (int part = 0; part < info.partCount; ++part)
                {
                    var data = new HAPI_PartInfo();
                    if (!session.GetPartInfo(geo, part, ref data) || data.pointCount < 0)
                        throw InvalidPart(part, "pointCount");
                    if (data.pointCount == 0) continue;
                    int count = data.pointCount;
                    var ids = new int[count];
                    var roles = new int[count];
                    var idInfo = Attribute(session, geo, part, "building_id", count, HAPI_StorageType.HAPI_STORAGETYPE_INT);
                    if (!session.GetAttributeIntData(geo, part, "building_id", ref idInfo, ids, 0, count))
                        throw InvalidPart(part, "building_id");
                    var roleInfo = Attribute(session, geo, part, "module_role", count, HAPI_StorageType.HAPI_STORAGETYPE_STRING);
                    if (!session.GetAttributeStringData(geo, part, "module_role", ref roleInfo, roles, 0, count))
                        throw InvalidPart(part, "module_role");

                    // 每个分块内相同句柄只解码一次，避免逐点跨进程查询。新骑楼角色沿用 Arcade 前缀。
                    var byHandle = new Dictionary<int, bool>();
                    for (int i = 0; i < count; ++i)
                    {
                        if (!byHandle.TryGetValue(roles[i], out bool arcade))
                        {
                            string role = HEU_SessionManager.GetString(roles[i], session);
                            if (string.IsNullOrWhiteSpace(role)) throw InvalidPart(part, "module_role");
                            arcade = role.StartsWith("Arcade", StringComparison.Ordinal);
                            byHandle.Add(roles[i], arcade);
                        }
                        counts.TryGetValue(ids[i], out var row);
                        if (arcade) ++row.arcade;
                        else ++row.normal;
                        counts[ids[i]] = row;
                    }
                }
            }
            if (!found) throw new InvalidOperationException($"缺少 {Output} 输出，无法核验细节实例预算。");

            var lines = new List<string>();
            foreach (var building in counts)
            {
                var (normal, arcade) = building.Value;
                int total = normal + arcade;
                if (forBake && total <= Limit) continue;
                lines.Add($"建筑 {building.Key} 普通附件 {normal} 个，骑楼构件 {arcade} 个，合计 {total}/{Limit} 个实例点（每栋）"
                    + (total > Limit ? "，超出预算，不能正式 Bake。" : "。"));
            }
            string report = string.Join("\n", lines);
            if (forBake && lines.Count != 0) throw new InvalidOperationException(report);
            return report;
        }

        static HAPI_AttributeInfo Attribute(HEU_SessionBase session, int geo, int part, string name,
            int count, HAPI_StorageType storage)
        {
            var info = new HAPI_AttributeInfo { owner = Point };
            if (!session.GetAttributeInfo(geo, part, name, Point, ref info) || !info.exists
                || info.owner != Point || info.storage != storage || info.tupleSize != 1 || info.count != count)
                throw InvalidPart(part, name);
            return info;
        }

        static InvalidOperationException InvalidPart(int part, string field)
            => new($"无法核验 {Output} 分块 {part} 的 {field}，请重新生成后 Bake。");
    }
}
#endif
