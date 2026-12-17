# VFX-IR Bridge · Unity 粒子预制体转 Godot 4

[English](README.md) · [参数映射](docs/engine_mapping_matrix.md) · [迁移方法](docs/unity_to_godot_methodology.md) · [架构](docs/architecture.md) · [排错](docs/troubleshooting.md)

把 **Unity 2022.3 的 Shuriken 文本预制体**单向转换成 **Godot 4 可编辑的 `.tscn`**。转换器在本地读取文本、材质和资源，不启动 Unity，也不执行源工程脚本。它只支持明确列出的子集，不能导入整个 Unity 工程或反向还原预制体。

**0.3.0 候选版尚待四例完整实测。** [四条预览图](examples/cc0-demo-vfx/README.md)来自此前的 Godot 4.7.2 运行。它们不代表本包已经跑过双端核验。当前没有 Unity 实拍、跨引擎分数或人工签收。[验收索引](examples/cc0-demo-vfx/review-index.json)将未测项标为 `blocked`。

## 用随包烟雾跑一次转换

在源码根目录执行。使用 Python 3.11–3.13 和独立环境，依赖见 [requirements.txt](requirements.txt)。未安装依赖时可在独立环境执行 `python -B -m pip install -r requirements.txt`。环境、缓存和产物都放在源码目录外。

```sh
git clone https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge.git
cd unity-to-godot-vfx-bridge
python -B -m pip install -r requirements.txt

python -B -m vfx_ir_bridge convert examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets/Bridge/Effect.prefab --unity-root examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets --name MySmoke --to godot -o ../my-smoke
python -B -m vfx_ir_bridge verify ../my-smoke
```

换成自己的特效时，把命令里的预制体路径和 `--unity-root` 一起替换。后者指 **Assets 目录**，不是 Unity 工程根目录。请先用 Force Text 保存并展开嵌套预制体和变体，保留所用材质、贴图和 `.meta`。使用包内置的 URP Unlit 或 Particles/Unlit 时，可加 `--urp-root <本地包目录>`，指向含 `package.json` 的 URP 14 包。工具读取元数据识别着色器，不搜索缓存或下载包。输出目录必须尚不存在。

|命令结果|如何处理|
|---|---|
|`converted`，退出码 0|复制输出**整个目录**到 Godot 工程。打开 `effect.tscn`，在 `Node3D` 下编辑 `GPUParticles3D`、过程材质、曲线、渐变和着色器。摄像机由宿主提供。不要只复制 `.tscn`。|
|`blocked`，退出码 2|查看 `conversion_report.json` 的 `runtime_contracts`，补齐依赖或简化输入再转。不会生成可播场景；只有 VFX Graph 等无粒子系统的输入可能只生成报告。|
|`fail`，退出码 1|排查文本格式、重复 GUID、越界路径、资源和预算。命令行参数错误也会返回 2。|

`ir.json` 保存统一坐标和单位下的特效数据。报告列出已识别模块、目标属性、各层节点路径、文件散列和 `approximations`。形状采样、随机数、渐变、运动积分及子发射时机都可能有偏差。脚本驱动、复杂 Shader、碰撞宿主、无法解析的网格和不支持的子发射图会阻止出场景。转换不授予素材使用权，原图还可能含元数据，请另行审查。

`verify <目录>` 面向**未经编辑或导入的转换产物**，校验结构、散列、依赖和按 IR 重建的一致性。它不会回读原 Unity 工程，也不能证明画面相同。加 `--godot` 会在临时工程内导入和加载副本，核对贴图与粒子节点，不做双端画面对比。随包示例的 `godot/` 多了预览外壳，应使用下面的示例命令。

## 四个示例，两种用途

|示例|用途|
|---|---|
|[SmokeBurst_CC0](examples/cc0-demo-vfx/SmokeBurst_CC0/godot/conversion_report.json)|真实文本粒子预制体。烟雾和余烬各自发射，使用两张贴图、普通透明和加色混合。|
|[SparkFlipbook_CC0](examples/cc0-demo-vfx/SparkFlipbook_CC0/godot/conversion_report.json)|真实文本粒子预制体。四格火花图集、Death 子发射器；重点看 1.6 秒时的子层数量。|
|[FlameCone_CC0](examples/cc0-demo-vfx/FlameCone_CC0/ir.json)|共用出生表的程序化火焰对照，不是 Shuriken 转换样本。|
|[MagicRing_CC0](examples/cc0-demo-vfx/MagicRing_CC0/ir.json)|共用出生表的光环和溶解对照，不是 Shuriken 转换样本。|

```sh
python -B -m scripts.check_examples
python -B -m scripts.check_examples --new-root ../bridge-preview
```

第一条不启动引擎，在临时目录重建四组工程并比对。第二条在外部新目录生成可编辑副本。打开副本中的 `godot/project.godot` 播放，或在可信的 Unity 副本还原依赖后，选 **Bridge → Instantiate preview and camera** 进入播放模式。不要直接在候选目录内用编辑器导入。

## 在验证机上采集新证据

使用干净、可写的解压副本。`GODOT_BIN` 指向 Godot **4.7.2**，需要 Forward+、可绘制桌面及匹配的 Windows Desktop 导出支持。`UNITY_EDITOR` 指向已授权的 **2022.3 Editor**，不是 Hub；`UNITY_WORK_ROOT` 指向外部临时目录。

URP 基线是 **14.0.11**。允许具体的 `14.x.y` 版本和 `-tN` 后缀；需要指定包时，设置 `VFX_URP_VERSION`，只修改临时工程。回执记录实际解析到的 `urp_version`。团结引擎 2022.3.62t19、URP 14.2.0-t1 仅有此前的定向兼容性反馈，不能据此宣称本包或全部 14.x 版本已通过。

```sh
python -B -m unittest discover -s tests -q
python -B -m vfx_ir_bridge verify --case all --timeout 300
python -B scripts/sanitize_check.py
```

测试中有按环境启用的 Godot 和独立 C# 检查。第二条命令等价于 `python -B -m verifier.run_all --case all --refine 0`，会更新 `evidence/`、图片来源清单、扫描报告及索引。也可以指定单个示例。每次只运行一个写入进程。限时按子进程计算。退出码 0 表示该次机器检查通过，1 表示有失败，2 表示缺条件或参数错误。预检失败时，旧报告不能替代本轮结果。

- **L1**：结构、运行契约和工程可重建性。**L2**：每端各采两次，检查 100、300、600、1000、1600、2800、5000 毫秒，最后两个时刻应无活粒子和残留亮像素。
- **L3**：双端健康后才逐层、逐时刻比较数量、空间范围和像素。**L4**：Godot 预算和导出包独立加载。**L5**：非 ASCII 路径迁移与全树扫描。[打包脱敏报告](examples/cc0-demo-vfx/sanitize-report.json)不是 L5 的完整结论。
- 私有规则放在包外，通过 `VFX_PRIVATE_TERMS` 或 `--private-terms` 指向同一份 UTF-8 清单。没有原清单时，应使用自己的规则重跑，不要沿用旧版本。
- 只有实际审阅过指定版本的人员才应使用 `python -B -m verifier.review --help` 所列入口。技术可播、近似实现、人工视觉接受和原生核验分别记录。`native_verified` 指 L1–L3 及播放条件成立；`eligible_for_release_review` 还要求人工接受、非近似、L4/L5 通过和私有扫描。两者都不代表获得发布许可。

[MIT 工具和文档](LICENSE) · [四项 CC0 原创作品及来源](examples/cc0-demo-vfx/README.md) · [着色器移植指南](adapters/prompts/shader_translation.md)
