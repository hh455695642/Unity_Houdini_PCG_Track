# Phase 45 开发日志：骑楼 URP 材质校验、海岸建筑贴图与 Unity MCP 依赖

> 记录日期：2026-12-17
>
> 主提交：`48ec5a3459a8f719aa77e9f8bc8ed30b3810c0e3`（`45`）
>
> 对比基线：`22028cc40464e4dfbdb483d241bc412fbda5a4d9`（`Phase44`）

提交 45 修正了首帧渲染前可能误判骑楼材质的问题，并补齐 Phase 44 六款海岸建筑共用的立面贴图。Unity MCP 改为读取本地源码包，但压缩包没有随提交入库，仍需单独提供。

## 1. 环境与范围

Unity `6000.3.22f1`、URP `17.3.0`、Unity Pipeline `1.0.1`。本期项目代码改动集中在编辑器程序集的 `StreetBuildingStyleCompiler.cs`。未修改 HDA、HIP、Unity 场景、整城 Bake 或 Shader。以下结论依据提交差异、资产 GUID 和本地环境检查；不把代码检查当作批处理或真机测试结果。

## 2. 骑楼材质：首帧前如何判断 URP 兼容性

原校验直接比较材质的活动 `RenderPipeline` 标签。在批处理 EditMode 等首帧尚未渲染的环境中，即使 Shader 声明了 URP，活动标签也可能暂时为空，导致正式素材校验误报。

提交 45 在 `ValidateArcadeMaterial` 中改用 `HasArcadeUrpTag`，按以下顺序判定：

1. Shader 缺失时不通过。活动标签非空时，直接与 `UniversalRenderPipeline.k_ShaderTagName` 比较；明确声明其他管线的材质不会转入备用判断。
2. 只有活动标签为空、渲染管线实例尚未建立、当前配置为 URP 且 Shader 至少有一个 SubShader 时，才读取第 0 个 SubShader 的声明。
3. 主 SubShader 必须明确声明 URP。不能因为后续 SubShader 或 Fallback 支持 URP，就放行以其他管线为主的 Shader。

原有约束保持不变：材质必须来自项目资产，渲染队列不得高于 `AlphaTest`，正式校验还要求启用 GPU Instancing。该改动只影响编辑器判断，没有新增运行时分支、纹理采样、Shader 关键字或变体。

## 3. 海岸建筑：补齐共享立面贴图

本次新增 `Assets/PCG/Texture/CoastalCityModels/CoastalFacade.png`、贴图及目录的 `.meta`。贴图 GUID 为 `32391c3602d051d4d9f763681f77ec4c`，与既有材质 `M_CoastalFacade.mat` 的 `_BaseMap` 引用一致。六款 FBX 的材质重映射均指向这份共享材质，无需逐个修改模型或场景。

源图为 **1024 × 1024 RGB**，启用 sRGB、Mip Map 和双线性过滤，关闭 Read/Write。导入上限 2048 是配置上限，不是源图尺寸；Android 未启用单独覆盖。实际设备上的压缩格式与显存占用尚未测量。

这次补齐的是**贴图依赖**。Phase 44 的 135 条建筑实例记录属于编辑器场景；提交 45 没有更新 `CityRoad1.prefab`，不能据此认定这些建筑已进入整城 Bake。

## 4. Unity MCP 与 NuGet 导入配置

- `Packages/manifest.json` 和 `packages-lock.json` 将 Unity MCP 从注册表版本 `1.14.3` 改为本地包 `file:com.ivanmurzak.unity.mcp-2.1.0-source.tgz`。锁文件不再列出 `extensions.unity.playerprefsex`，项目脚本定义由 `UNITY_MCP_DEPS_52` 更新为 `UNITY_MCP_DEPS_63`。
- 35 份 NuGet DLL 导入配置有变动，其中 32 份设置了 `UNITY_EDITOR || UNITY_MCP_RUNTIME` 条件。普通 Player 未定义 `UNITY_MCP_RUNTIME` 时，这些 DLL 不满足导入条件。另移除 `ReflectorNet.dll` 及其 `.meta`。未实测包体变化。
- **交付缺口**：`Packages/com.ivanmurzak.unity.mcp-2.1.0-source.tgz` 在当前工作区存在，但未被 Git 跟踪。仅检出提交 45 无法从指定相对路径取得依赖；要在新工作区复现，需先提供同一压缩包或改用可获取的包源。

## 5. 验证记录与待复验事项

| 状态与证据 | 结果 |
|---|---|
| 已完成 · 已验证（静态） | 对比父提交，核对材质判定分支、6 个 FBX 的材质映射、贴图 GUID 与图片尺寸。确认本次没有场景和生成目录变更。 |
| 已完成 · 已验证（本地环境） | `Ensure-UnityPipeline.ps1` 在当前工作区确认 Editor 就绪、Pipeline 可达。该结果不能证明缺少本地压缩包的全新检出也能完成依赖解析。 |
| 部分完成 · 待复验（首帧前校验） | 本地有针对 Style2 骑楼的 `Style2_ArcadeMaterials_PassProductionValidationWithoutRendering` 用例，但其所在测试目录未随提交入库。本轮未运行无首帧 EditMode 测试或正式 Bake；仍需验证合法 URP 材质通过、仅 Fallback 支持 URP 的材质被拒绝。 |
| 待复验（移动端） | 未制作 Android／iOS Player，未验证 NuGet 条件导入后的构建结果、贴图压缩与真机显示。 |
