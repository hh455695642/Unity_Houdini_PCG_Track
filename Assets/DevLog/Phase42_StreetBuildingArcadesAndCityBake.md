# Phase 42 开发日志：首层骑楼、四风格构件与城市 Bake

> 记录日期：2026-12-01
>
> 主提交：`7aa9a0bf460ed72fecf148fe4dd5034955fa3072`（`42`）
>
> 对比基线：`bc961b6435b2450f5d6cd9cc98417f30b5c4881a`（`Phase41`）

提交 42 让 StreetBuilding 可以把首层店面内退，形成两端可通行的骑楼，同时保持上层立面不动。四套风格提供了柱、梁、廊顶底板和铺地模块；城市测试场景实际接入 6 个整栋骑楼 Prefab，并提交了整城 Bake。这里改变的是**建筑首层怎么生成**，不是重写 Phase 41 的 CityRoad 沿街排楼算法。

## 1. 版本与资产范围

Unity `6000.3.22f1`、URP `17.3.0`、Houdini `21.0.440`。生成实现位于 `Assets/PCG/HDA/City/StreetBuilding.hda` 和 `HoudiniProject/PCG_Track_21.0.440/PCG_Bike_StreetBuilding.hip`；建筑制作场景 `PCG_Building.unity` 和城市测试场景 `PCG_City_Test.unity` 均有更新。提交没有修改 CityRoad HDA、渲染管线或 Shader。

## 2. 首层骑楼：实例决定布局，风格只提供素材

| 实例参数 | 提交 42 的有效语义 |
|---|---|
| 首层形式 `ground_arcade` | 普通／骑楼为生成候选。普通模式不使用退深和骑楼临街范围；切回普通可恢复原立面，不残留骑楼结构或碰撞。 |
| 店面退深 `ground_arcade_depth` | 自有面板按 **1–2 个整数格**编辑，从外沿向内量，每栋取一次；等端点固定。用当前风格格宽换算为 HDA 米制值，整个请求区间须落在 **1.5–6 m** 内。旧米制请求不会因打开面板而自动取整，显式编辑或选择“采用当前格数”后才改用格数。 |
| 临街范围 `ground_arcade_frontage` | 可选主临街面，或主、次临街面一起生成；后者在转角共用一根角柱。沿用实例的候选、随机序号和重放机制，不从 StyleConfig 继承生成开关或数量。 |

HDA 按有效立面长度排整格墙面，不横向拉伸门窗来填余量。上层保持原位；首层廊道的可视构件与碰撞分开，端头不能被封墙或碰撞盒堵住。外部地块仍决定建筑尺寸。无法满足退深等约束时保留请求，实际应用情况与缺少的构件从 `OUT_BUILDING_METADATA` 的 `ground_arcade_report` 返回面板。

## 3. 四风格素材与缺件行为

Style1–Style4 各新增 4 个模块 Prefab 和 4 份对应 Mesh，共 **16 个 Prefab、16 份 Mesh**。基础风格配置接入这四类构件，Style4 的 3 m／4 m 首层配置均有更新；另有独立展示配置 `SBStyle1_ArcadeShowcase.asset`。

- StyleConfig 按角色管理可启用的候选，其权重、适配跨度和深度范围是**素材条件**，不是柱数、跨数或店面退深。编译器按角色检查静态网格、根变换、截面尺寸及项目内不透明 URP 材质；生产校验还要求材质启用 GPU Instancing。
- 默认权重且无额外适配条件的单候选保留原格式；需要权重或范围时才写入扩展素材记录。缺件按柱、梁、底板、铺地分别报告，合格的其他角色仍可使用，**不生成替代外观网格来掩盖缺件**。碰撞仍按有效布局生成。
- 在城市建筑 Bake 的可视输出列表中加入 `OUT_GROUND_ARCADE_STRUCTURE`，与楼体和细节实例一起处理；碰撞另行保存，不作为外观网格绘制。

## 4. 城市实际接入与交付产物

城市骑楼位于 `Assets/PCG/Generated/Buildings/PCG_City_Test/CityRoad1/Arcade/`。6 个整栋 Prefab 均有 Near／Middle／Far 网格和独立 Collision 网格，共 24 份；`CityRoadArcadeFrontages.asset` 为沿街排布单独标注立面与占地。城市测试场景的普通建筑候选由 32 个增至 **38 个**。

| 骑楼成品 | 风格 | 已提交整城 Bake 中的实例记录 |
|---|---|---:|
| A01、A02 | Style1 | 10、10 |
| A03、A04 | Style2 | 23、27 |
| A05 | Style3 | 30 |
| A06 | Style4 | 30 |
| **合计** | **4 种风格、6 个成品** | **130** |

数量按整城 `CityRoad1.prefab` 中指向各成品 GUID 的 `m_SourcePrefab` 统计，是序列化实例数，不是同屏数或 Draw Call。整城 Prefab 及网格已纳入 `Assets/PCG/Generated/Road/CityRoad/PCG_City_Test/CityRoad1/`，测试场景引用该 Prefab，实例名为 `CityRoad1_Bake`。另行提交的 `Style4/Baked/` 下 N3、L3、W3、W4 是四个独立展示成品，各带 Near、Far 和 Collision；不计入上述六栋骑楼或 130 条记录。

## 5. 编辑器与回归工具

CityRoad 的场景处理回调现在区分编辑器进入 Play Mode 和正式 Build：前者不误触仅用于构建的 Bake 校验，也不因临时切换可见性把编辑场景标脏；正式 Build 仍执行校验。StreetBuilding 对可选 HAPI 参数补充有效 ID 检查，避免把已不存在的多参数行当成有效参数。

Unity Pipeline 脚本兼容 CLI 1.1 的编辑器与命令列表、直接返回值和逐行 JSON，同时保留旧接口回退。异步测试若启动时无结果，不能仅凭旧任务的完成状态判为通过：必须核对本次新生成的测试 XML 和预期合约。

## 6. 验证结果与未验收项

| 状态与证据 | 结果 |
|---|---|
| 已完成 · 已验证：骑楼几何专项 | 独立 `hython` 进程加载提交版 HDA。12 m 主立面在 2／3／4 m 退深下均为 3 跨、4 柱；左右双面转角均为 6 柱，不重复放角柱。四种 L 形缺口、端头碰撞通行、外部地块尺寸、切回普通与重复 Cook 检查通过。未改动 Live HIP。 |
| 已完成 · 已验证：素材专项 | 构件候选与铺面专项通过，包括 4 个基础案例、7 个铺面案例，以及加权选材、缺件精确报告和不生成替代外观。两项专项调用的是工作区现有的 `streetbuilding_arcade_contract.py` 和 `streetbuilding_arcade_palette_contract.py`：提交 42 的验证入口引用它们，但**两个脚本本身未纳入该提交**。这次实测不等于干净检出可复现完整回归。 |
| 已完成 · 已验证：工具与资产 | `Test-UnityPipelineCompatibility.ps1` 的 11 项兼容用例、`Test-UnityPipelineStatusRecovery.ps1` 的 18 项状态恢复用例均通过；这些是工具测试，不是 29 项游戏运行测试。城市资产数量和绑定按提交文件及 GUID 核对。 |
| 待复验 | 本轮没有重新 Bake 整城、运行完整 VerifyFull、制作 Player 构建或测量真机性能。三级 LOD 和独立碰撞已落盘；Mali／Adreno／Apple GPU 上的可见三角数、Draw Call 和帧时收益仍需实测。 |
