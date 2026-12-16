# Phase 44 开发日志：CityRoad 街区填充与 StreetBuilding 生成、Bake 校验

> 记录日期：2026-12-16
>
> 主提交：`6f7772961f58a9e8e792b02131bd34ab584e2791`（`44`）
>
> 对比基线：`fab793cf8fc5507eeff277c0c2dc6991e346ec72`（`Phase43`）

CityRoad 在沿街建筑之外，开始利用封闭街区和外侧铺装空地放置建筑。StreetBuilding 则把 Unity 编辑入口集中到 Authoring 面板，并在正式 Bake 前核对生成请求、外部网格和每栋细节数量。**城市测试场景已保存 135 个新增建筑实例，提交中的整城 Bake 尚未包含它们。**

## 1. 版本与核对范围

Unity `6000.3.22f1`、URP `17.3.0`、Houdini `21.0.440`。本次更新了 `Assets/PCG/HDA/City/` 下的 `CityRoad.hda`、`StreetBuilding.hda`，对应的两份 HIP，以及 `PCG_City_Test.unity`、`PCG_Building.unity`。以下资产状态按提交 44 核对；第 5 节单列本地实测及未入库依赖。

## 2. CityRoad：沿街排楼之后，哪些空地还能放楼

新增的 `CR_BLOCK_INTERIORS` 分支读取清理后的道路三角面、已排好的沿街建筑和铺装面，输出独立实例点 `OUT_BLOCK_INTERIORS`。它不替换沿街排布，也不把内部建筑计入沿街墙缝。

- **封闭街区**：`CLOSED_BLOCKS` 从道路边界识别闭环。放置时检查整栋占地，避开道路、沿街楼和已经放下的建筑。开口道路不会被当成完整街区。
- **外侧空地**：`OUTER_SITES` 根据实际人行道铺装识别可用范围。路缘、未铺装凹口不能只因落在外包矩形内就用于放楼。先保留闭环内的排布，再补外侧建筑；第 6 槽地标不参与外侧填充。
- **素材与开关**：CityRoad 实例的“地块内部建筑”分组提供开关和 6 个模型槽。Unity 编辑器从启用的 MeshRenderer 计算根局部空间的水平占地，去重后写入隐藏规格字段 `block_interior_specs`。无有效占地的模型会报出路径；选择和摆放仍由 HDA 完成。

### 城市测试场景中实际使用的资产

提交新增 `Assets/PCG/Art/CoastalCityModels/` 下 6 个 FBX。测试场景已打开 `block_interior_enabled`。下表按场景里各模型的源 Prefab GUID 计数，并用 `OUT_BLOCK_INTERIORS` 实例名复核总数。

| 模型槽 | FBX | 场景实例 |
|---|---|---:|
| 1 | `01_FlatRoofApartments.fbx` | 42 |
| 2 | `02_RibbonOffice.fbx` | 23 |
| 3 | `03_SlimResidence.fbx` | 19 |
| 4 | `04_CourtyardBlock.fbx` | 18 |
| 5 | `05_WedgeBlock.fbx` | 32 |
| 6 | `06_SetbackLandmark.fbx` | 1 |
| **合计** | **6 款** | **135** |

场景里的该输出标记为 `EditorOnly`，保存时 `CityRoad1_Bake` 实例处于关闭状态。虽然 `CityRoadBakeWorkflow` 已把新输出识别为建筑，但本次没有更新 `Assets/PCG/Generated/Road/CityRoad/PCG_City_Test/CityRoad1/CityRoad1.prefab`。逐个核对六个 GUID，旧 Bake 中均为 0。表中的 135 不能当作 Player 已交付数量。

六款模型共用 `M_CoastalFacade.mat`，使用 URP Simple Lit、不透明、启用 GPU Instancing，材质没有启用额外关键字。本次未新增 Shader 或 RenderPass。**资产依赖不完整**：材质引用的 `Assets/PCG/Texture/CoastalCityModels/CoastalFacade.png` 及其 `.meta` 在本地存在，但不在提交 44 中。仅检出该提交不能还原这张贴图。

## 3. StreetBuilding：统一编辑入口与面板刷新

拖入或重开 StreetBuilding 时，编辑器识别项目 HDA 并补齐缺少的 `StreetBuildingAuthoring`。原生参数页只显示转往 Authoring 面板的提示，隐藏参数仍用于保存实例值、预设和 Cook 输入。其他 HDA 和可编辑曲线继续使用插件原有界面；未修改 Houdini Engine Unity 插件。

面板按正在查看的实例跟踪相关输入、素材及节点状态。空闲时检查连接，编辑、结果回调或节点变化时再读取完整快照；绘制复用参数信息，避免每次重绘逐字段查询 HAPI。首次绑定通过“生成”提交，已有实例仍支持普通 Recook。生成期间再次编辑的内容保留为待生成请求，不算入刚返回的结果。

## 4. 正式 Bake：三类会拦截旧结果的检查

| 风险 | 提交 44 的处理 |
|---|---|
| 改了实例请求，却仍在使用上一次输出 | V1、V2 的新建和更新 Bake 共用一次现场快照。比较有效分支、实际采用值、已显式应用的策略摘要和输出状态。普通 Recook 不能替未应用的新策略补发通过记录；仍在生成、读不到现场或结果不匹配时拒绝 Bake。 |
| 地块或临街输入的 Transform 没动，但 Mesh 已编辑 | `StreetBuildingBakeInputs` 按 HEU 实际上传顺序和 LOD 筛选核对输入。已保存网格使用资产依赖哈希；未保存或已改动网格直接读取顶点、索引和子网格信息。输入变化时标记重传，保留对象、偏移和连接。 |
| 普通附件未超限，追加骑楼构件后却超限 | `StreetBuildingBakeBudget` 从最终 `OUT_DETAIL_INSTANCES` 跨分块按 `building_id` 统计普通附件和骑楼构件。**每栋合计最多 64 个实例点**，不是每类各 64 个。预览只报告，不裁剪；超限或无法可靠计数时阻止正式 Bake。 |

以上检查发生在编辑器，不增加移动端运行时 Cook。64 是细节实例点预算，不是 Draw Call 上限。材质启用 Instancing 也不等于真机已经合批。

## 5. 验证结果与遗留事项

本轮用独立 `hython` 加载两份已提交的 HDA，在新建锁定实例上执行专项，不切换或保存当前 Live HIP。下列测试场景为合成输入，数量与第 2 节的 Unity 场景统计分开。

| 状态与证据 | 结果 |
|---|---|
| 已完成 · 已验证：街区放置 | `validate_cityroad_block_interiors.validate` 通过。闭环内 25 栋，其中地标 1 栋；外侧铺装增加 11 栋，原 25 栋顺序和位置不变。开口道路和空输入各为 0；沿街避让、铺装缺口和重复 Cook 检查通过。 |
| 已完成 · 已验证：立面配额与重放 | `validate_facade_cook` 通过。L 形正面两段共用窗配额，修改指定层正面的窗数不影响其他楼层或立面；恢复请求后输出顺序和属性一致，超出 LOD0 点数预算的用例按预期被拒绝。 |
| 部分完成 · 已验证：附件重抽未实现预期隔离 | `validate_attachment_cook` 两次均未通过。首次把附件序号从 1 改到 2 时，规则解析、立面格生成、容量分配、变体选择、模块选择这 5 个节点的 Cook 次数均从 1 增至 2。测试在复用断言处停止，不能认定附件重抽已省去立面重算。 |
| 待复验：完整回归与运行时 | 回归脚本新增 17 个 EditMode 测试类的最低覆盖要求，合计 263 项，另强制核对 6 个指定用例；这些是门槛，不是本轮通过数。新增 `Test-CityRoadBakedPlay.ps1` 检查进入 Play 后唯一激活的 Bake 根及新增 Console 错误。本轮未运行该脚本、完整 VerifyFull、整城重烘或移动端性能测试。 |

本地专项依赖的 `validate_cityroad_block_interiors.py`、`validate_streetbuilding_facade_cook.py`，以及验证入口引用的 `streetbuilding_authoring_interface.py` 和 Unity 测试目录 `Assets/PCG/Tests/` 均未随提交 44 入库。后续复验应先补齐依赖，再核对附件重抽的节点计数，并在整城重新 Bake 后确认新模型进入运行时结果。
