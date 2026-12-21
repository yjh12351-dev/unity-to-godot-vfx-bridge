# VFX-IR Bridge — Unity 粒子预制体转 Godot 4

[![CI](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/yjh12351-dev/unity-to-godot-vfx-bridge?label=Release)](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Demos: CC0 1.0](https://img.shields.io/badge/Demos-CC0%201.0-lightgrey.svg)](examples/cc0-demo-vfx/README.md)
[![Python 3.11–3.13](https://img.shields.io/badge/Python-3.11%E2%80%933.13-3776AB.svg)](requirements.txt)

[English](README.md) · [下载最新发行版](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/releases/latest) · [参数映射表](docs/engine_mapping_matrix.md) · [架构设计](docs/architecture.md) · [验证规范与口径](docs/verification_policy.md) · [排错指南](docs/troubleshooting.md)

**离线将 Unity 2022.3 的 Force Text Shuriken 粒子预制体转换为原生可编辑的 Godot 4 `GPUParticles3D` 场景**——纯本地数据解析，无需启动 Unity；遇到不支持的 ShaderGraph、脚本驱动或模块时通过 `runtime_contracts` 明确拦截，绝不静默丢层。

![MagicRing_CC0 Unity 与 Godot 双端对比](examples/cc0-demo-vfx/MagicRing_CC0/evidence/comparison.png)
*`MagicRing_CC0` 程序化确定性对照例 — Godot 4.7.2 Forward+ 对比团结/Unity 2022.3.62t19 Direct3D11（**L1–L5 全通**，`mask_iou >= 0.9956`、`aabb_iou >= 0.999999`、`color_error <= 0.0014`）。真实 Shuriken 预制体转换例见下方[实机双引擎对比](#真实-shuriken-预制体转换例)。*

## `v0.4.0` 更新亮点

- **新增 `UberFXSG` 属性契约 ShaderGraph 离线转译**：独立重写的 Godot 4 `.gdshader` 模板，支持 4 贴图槽（主贴图 `main_texture`、噪波 `detail_noise`、遮罩覆盖 `alpha_override`、流场 `flow`）、双 UV 滚动、流场扭曲、径向羽化与 `CustomDataModule` 动态溶解（零包含第三方源码或贴图）。
- **新增 2 套原创 CC0 实机粒子示例（共 6 套）**：`PlasmaRing_CC0`（Circle `BurstSpread` + 速度拉伸射线，双引擎对比）与 `ArcaneDissolve_CC0`（`UberFXSG` 4 槽贴图 + `CustomData` 动态溶解全链路，Godot 4.7.2 Forward+ 实机 L1/L2/L4/L5 全通）。
- **跨平台 CI 与实机加固**：GitHub Actions 已在 Linux（Python 3.11 & 3.12）全绿运行 130 项单测、6 组 CC0 示例重建与全仓脱敏门禁（`0` 命中），并修复 Godot 4 `INSTANCE_CUSTOM.w` 过早溶解、Windows 短路径及跨平台浮点/PNG 校验问题。

## 快速上手

**环境要求**：Python 3.11–3.13（Windows 与 Linux CI 已实测 Python 3.11–3.12）· 产出面向 **Godot 4.x**（已实测 **Godot 4.7.2 Forward+**）。

> 不想用 git？可直接从 **[Releases（`v0.4.0` 压缩包）](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/releases/latest)** 下载解压，跳过下面的 `git clone` 即可。

```sh
git clone https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge.git
cd unity-to-godot-vfx-bridge
python -B -m pip install -r requirements.txt

# 转换标准 URP Unlit Shuriken 预制体
python -B -m vfx_ir_bridge convert examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets/Bridge/Effect.prefab --unity-root examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets --name MySmoke --to godot -o ../my-smoke
python -B -m vfx_ir_bridge verify ../my-smoke

# 或体验 v0.4.0 新增的 UberFXSG 4 槽溶解 + 流场扭曲预制体
python -B -m vfx_ir_bridge convert examples/cc0-demo-vfx/ArcaneDissolve_CC0/unity/Assets/Bridge/Effect.prefab --unity-root examples/cc0-demo-vfx/ArcaneDissolve_CC0/unity/Assets --name MyArcane --to godot -o ../my-arcane
python -B -m vfx_ir_bridge verify ../my-arcane
```

将输出的**整个目录**（含 `effect.tscn`、`assets/` 与生成的 `.gdshader`）复制到 Godot 4 工程即可直接编辑 `GPUParticles3D` 节点；若源预制体使用 URP 包内置 Unlit 着色器，可附加 `--urp-root <本地 URP 14 包目录>`。

## 给 AI Agent 接入

- **最小校验入口**：在仓库根目录直接跑 `python -B -m unittest discover -s tests -q`（130 项离线测试）或 `python -B -m vfx_ir_bridge convert ...` + `verify <输出目录>`。
- **退出码契约**：`0` = 转换成功 · `2` = 合同拦截（含显式 `runtime_contracts`）· `1` = 输入或 IO 错误。
- **遇 `exit 2` 处理**：必须读取 `conversion_report.json` 中的 `runtime_contracts` 并如实上报被拦截的模块/着色器，严禁静默丢层或瞎猜未支持属性。
- **参考文档**：[参数映射表](docs/engine_mapping_matrix.md) · [着色器移植指南](adapters/prompts/shader_translation.md) · [验证规范与口径](docs/verification_policy.md)。

## 实机双引擎对比与预览

实测环境：**Godot 4.7.2 Forward+** 对比 **团结/Unity 2022.3.62t19（URP 14.2.0-t1，Direct3D11）**，采样时刻 `0.10 / 0.30 / 0.60 / 1.00 / 1.60 / 2.80 / 5.00 s`（固定种子 `5237`，完整回执见 [review-index.json](examples/cc0-demo-vfx/review-index.json)）：

### 真实 Shuriken 预制体转换例

**SmokeBurst_CC0** — 烟雾与加色余烬双独立发射层。L1/L2/L4/L5 全通（`energy_error <= 0.011`、`coverage_error <= 0.058`、`mask_iou` 最高 `0.834`）；因 16 粒跨引擎随机序列差异导致严格 L3 包围盒阈值（`aabb_iou ~0.62` vs `0.90`）如实保留 `fail` 记录。

![SmokeBurst_CC0 Unity 与 Godot 双端对比](examples/cc0-demo-vfx/SmokeBurst_CC0/evidence/comparison.png)

**SparkFlipbook_CC0** — 4 格序列帧火花 + Death 子发射器（`1.60 s` 子层 `layer_1 = 32` 粒实测翻页）。以下为最新 **Godot 4.7.2 Forward+** 实机预览（L2/L4/L5 通过）；Unity/团结侧 `1.60 s` 离屏子层采图当前作为已知 L2 问题持续跟进（`L3 blocked`）。

![SparkFlipbook_CC0 Godot 4.7.2 实机预览](examples/cc0-demo-vfx/SparkFlipbook_CC0/evidence/godot-strip.png)

**PlasmaRing_CC0** — Circle `BurstSpread` 等分冲击波光环 + 16 条速度拉伸等离子射线（URP Unlit）。双引擎实机 L1/L2/L4/L5 全通（`1.60 s` 光环 `mask_iou` 达 `0.898`、`aabb_iou` 达 `0.901`）；因速度拉伸射线长度存在跨引擎近似，严格 L3 如实保留 `fail` 记录。

![PlasmaRing_CC0 Unity 与 Godot 双端对比](examples/cc0-demo-vfx/PlasmaRing_CC0/evidence/comparison.png)

**ArcaneDissolve_CC0** — **`UberFXSG` 属性契约模板**全链路示例：4 槽纯程序化 CC0 贴图（`_MainTex`、`_DetailNoise`、`_AlphaOverride`、`_Flow`）+ 双 UV 滚动 + 流场扭曲 + `CustomDataModule` 动态溶解（`1.60 s` 呈现紫红溶解碎屑）。**Godot 4.7.2 Forward+** 实机 L1 / L2(Godot) / L4(PCK 冷导包) / L5 全通且零着色器错误（公开 CC0 仓仅含元信息 `.shadergraph` 占位、不含第三方源码，故 Unity 侧如实标记 `L3 blocked`）。

![ArcaneDissolve_CC0 Godot 4.7.2 实机预览](examples/cc0-demo-vfx/ArcaneDissolve_CC0/evidence/godot-strip.png)

### 程序化确定性对照例

**FlameCone_CC0** — 9 层程序化火焰与地面涟漪。**L1–L5 全量通过**（`mask_iou >= 0.9966`、`aabb_iou >= 0.999999`、`color_error <= 0.0010`）。

![FlameCone_CC0 Unity 与 Godot 双端对比](examples/cc0-demo-vfx/FlameCone_CC0/evidence/comparison.png)

**MagicRing_CC0** — 9 层同心法阵与螺旋溶解。**L1–L5 全量通过**（`mask_iou >= 0.9956`、`aabb_iou >= 0.999999`、`color_error <= 0.0014`），双端对比图见页首展示。

## 支持特性与拦截边界

| 维度 | 已支持（生成原生 Godot 4 节点） | 明确拦截（退出码 `2`，输出 `runtime_contracts`） |
|---|---|---|
| **发射与时序** | Force Text Shuriken `ParticleSystem`、Burst/Rate 发射、时长/延迟/循环、Birth & Death 子发射器 | VFX Graph、脚本/动画/Timeline 驱动、Prewarm/自定义时钟、循环或歧义子发射图 |
| **形状与运动** | Sphere / Hemisphere / Cone / Circle（含 `BurstSpread`）/ Edge / Box / Point、初速、重力、角速度、尺寸/颜色曲线、`CustomData` 溶解（配合 `UberFXSG` 模板） | SkinnedMesh/Mesh 表面发射、Collision / Trigger 模块、非 `UberFXSG` 材质的 `CustomData`、外力场 |
| **材质与渲染** | URP Unlit / `Particles/Unlit`（透明与加色）、**`UberFXSG` 属性契约 ShaderGraph**（独立重写 Godot `.gdshader`：4 贴图槽、双滚动、流场扭曲、动态溶解、径向羽化，不含任何第三方源码/贴图）、2D 序列帧图集、Billboard 与拉伸面片 | 未知/任意 ShaderGraph、自定义 HLSL/CG 着色器、未声明的多贴图通道、自定义顶点流、未支持 FBX 网格 |
| **输出与健壮性** | 可编辑 `effect.tscn`（`GPUParticles3D` + `.gdshader`）、`ir.json`、`conversion_report.json` | 零静默掉层；大型素材库中未被引用的损坏 `.meta` 不会阻断正常转换 |

完整模块与属性对照见 [参数映射表](docs/engine_mapping_matrix.md)。

## 常用命令

| 命令 | 用途 |
|---|---|
| `python -B -m vfx_ir_bridge convert <Effect.prefab> --unity-root <Assets> --name <名称> --to godot -o <输出目录>` | 离线转换 Shuriken 预制体（`0`=成功，`2`=合同拦截，`1`=输入错误） |
| `python -B -m vfx_ir_bridge verify <输出目录> [--godot]` | 校验转换产物的 IR、散列、资源闭包、确定性重建及可选 Godot 4 加载 |
| `python -B -m scripts.check_examples [--new-root <外部目录>]` | 校验六组原创 CC0 示例重建一致性（或导出可编辑预览副本） |
| `python -B -m unittest discover -s tests -q` | 运行离线单元测试套件（130 项测试） |
| `python -B scripts/sanitize_check.py` | 校验零敏感凭据、零绝对路径及 PNG 来源指纹闭环 |

## 文档与开源许可

- [架构设计](docs/architecture.md) · [参数映射表](docs/engine_mapping_matrix.md) · [跨引擎迁移方法论](docs/unity_to_godot_methodology.md)
- [验证规范与 L1–L5 门禁](docs/verification_policy.md) · [着色器移植指南](adapters/prompts/shader_translation.md) · [排错指南](docs/troubleshooting.md)
- **桥接工具与脚本**：[MIT License](LICENSE) · **六项原创示例资产与渲染图**：[CC0 1.0 Universal](examples/cc0-demo-vfx/README.md)
