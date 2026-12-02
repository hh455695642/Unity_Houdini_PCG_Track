# Phase 43 开发日志：上层退台、立面竖槽与 L 型降高翼

> 记录日期：2026-12-02
>
> 主提交：`210ac53e90ed407064694a86ccf47c7cb348bdaf`（`43`）
>
> 对比基线：`a4a5573907534f242daaf044c3bea5a4be3e0421`（`Phase42`）

提交 43 让 StreetBuilding 能从指定楼层向上切除部分体块，并据此重建立面、露台、屋面和碰撞。它改变的是**同一栋楼上下层的轮廓**，不改变 CityRoad 的沿街退距，也不是上一阶段的首层骑楼。新实例默认关闭退台，保持原有体块。

## 1. 环境与交付范围

Unity `6000.3.22f1`、URP `17.3.0`、Houdini `21.0.440`。本次更新 `Assets/PCG/HDA/City/StreetBuilding.hda`、`PCG_Bike_StreetBuilding.hip`、Unity 生成面板和局部 Bake 校验；同步更新建筑制作场景 `PCG_Building.unity`、变体制作场景 `CityRoad1_BuildingVariants.unity`、城市测试场景 `PCG_City_Test.unity` 及其整城 Bake。没有修改 CityRoad HDA、StyleConfig、Shader 或运行时渲染管线。

## 2. 生成规则：从哪一层开始切、切哪一块

| 造型 | 实例请求 | 实际几何 |
|---|---|---|
| 转角露台 | 选择前左、前右、后左或后右外角，以及沿宽、深两轴的格数 | 从起切层到屋顶移除该角的矩形区域；在下层顶面铺露台，女儿墙只沿暴露边布置，不封住与高墙相接的边。 |
| 立面竖槽 | 选择正面、背面、左侧或右侧，以及槽宽、槽深 | 所选立面从起切层向内凹进。外墙分段与槽底墙仍共享该层该物理立面的窗配额，不因分段而多生成一份窗。 |
| L 型一翼降高 | 在已有 L 型体块上选择沿宽轴或沿深轴伸出的翼 | 只降低选中的翼，另一翼保持原高度；四种 L 型缺口方向均可处理。矩形体块不能直接指定降翼。 |

起切楼层按整栋计，面板允许第 **2–12 层**，且不得高于实际楼层；第 N 层起切表示前 N−1 层保持完整。宽深参数以 **1–50 个整数格**表达，这只是面板可输入范围，不是任何地块都能容纳的尺寸。等端点固定，不等端点为整数闭区间；方向与造型使用非空候选。实例保存请求，StyleConfig 不承担生成规则。

V2 在 SOP 中根据实际地块、楼层数和 L 形缺口筛选可行候选。退台属于体块组：整栋或体块重生成时求值，重放沿用同一随机序号，仅重生成附件不改变退台。外部输入地块决定实际尺寸，不覆盖实例保存的独栋宽深。若指定外角不存在、槽切穿整栋、起切层越界或整个楼层会被移除，输出失败原因，保留原请求。

## 3. 输出与 Bake：不把旧结果当作新造型

`RESOLVE_SETBACK` 求出实际切除范围；`BUILD_SETBACK_ENVELOPE` 构造退台外壳，`SELECT_SETBACK_PROXY` 只在切除生效时选用该外壳作为代理几何。退台碰撞和骑楼碰撞分别构建，再汇入 `OUT_BUILDING_COLLISION`。HDA 的 `OUT_BUILDING_LOD1`、`OUT_BUILDING_LOD2` 仍是空兼容端口，本次没有交付两级新远景网格。

面板从 `OUT_BUILDING_METADATA.setback_report` 读取关闭、失败或成功结果。成功时列出造型、方向、实际起切层、宽深格数、移除的**格层数**和露台面积；格层数是跨楼层累计量，不是平面格数。

局部 Bake 同时校验输入、当前造型候选与区间，以及 Cook 输出的退台报告。若只改了候选却没有重新生成体块，或当前输出与上次成功结果不一致，就阻止 Bake；其他模式下收起的字段不单独造成请求失效。

## 4. 城市中实际使用的成品

三个成品位于 `Assets/PCG/Generated/Buildings/PCG_City_Test/CityRoad1/Setbacks/`。按城市测试场景的 HDA 候选路径与整城 `CityRoad1.prefab` 中的源 Prefab GUID 交叉核对：

| 造型 | 成品（相对上述目录） | 普通楼候选槽 | 整城 Bake 实例数 |
|---|---|---:|---:|
| 转角露台 | `Terrace/StreetBuilding1.prefab` | 39 | 8 |
| 立面竖槽 | `Slot/StreetBuilding2.prefab` | 40 | 7 |
| L 型一翼降高 | `Wing/StreetBuilding3.prefab` | 41 | 12 |

普通楼候选由 **38 增至 41**，其中三种新成品合计 **27 条实例记录**。城市测试场景中可核对到相同分布，不与 Bake 重复相加。`CityRoadSetbackFrontages.asset` 为三栋分别登记了 12 m 主立面、12 × 10 m 占地：高层轮廓不同，沿街排楼仍以首层规格为准。每个成品含一个 MeshRenderer 和一个 MeshCollider，没有 LODGroup；上述数量不是同屏建筑数或 Draw Call。

## 5. 验证记录与边界

| 状态与证据 | 本次结果 |
|---|---|
| 已完成 · 已验证：几何与诊断 | 以独立 Houdini 进程加载提交版 HDA，运行 `validate_streetbuilding_setback.validate_setback`，结果 PASS。6 层、8 × 6 格、格宽 2 m 的样例从第 3 层切去 2 × 2 格转角：累计移除 16 格层，露台 16 m²，58 个首层立面模块保持不变。前向竖槽移除 8 格层；窗数请求为 30 时，实出 8 个并报告容量不足。 |
| 已完成 · 已验证：边界与重放 | 四种 L 形缺口 × 两个翼向均通过；7 种不可行请求被拒绝且原值保留。外部 7 × 4 格地块的屋顶与露台共 28 格。锁定实例临时序列化后重新载入，参数与几何一致；仅重生成附件不扰动体块，关闭退台恢复原结果。 |
| 部分完成 · 待复验：干净检出 | 提交登记 `StreetBuilding.Setback.Geometry` 和 `StreetBuilding.Setback.InstanceReplayAndDiagnostics` 两项合约，但调用的 `validate_streetbuilding_setback.py` 和 `streetbuilding_setback_interface.py` 仅在当前工作区，未随提交 43 入库。上述 PASS 是本地专项实测，不是干净检出的完整 VerifyFull。 |
| 待复验：Unity 与移动端 | 资产统计来自已提交的场景、Prefab 和网格引用；本轮未重做 Unity Bake、Player 构建或移动端性能测试。退台求解发生在开发期，运行时使用原生网格与碰撞；新成品没有独立远景 LOD，其远距离渲染成本仍需实测。 |
