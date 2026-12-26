# Unity Shuriken → VFX-IR → Godot 4 参数映射矩阵

## 转换器实际输出

这是**单向**转换。以下为 `convert` 的边界，不是双端测试结果：

- **默认可靠离线模式（`strict=False`，退出码 `0`）**：对常见商业/扩展 Unity 粒子特性（自定义 `.shader`/`.shadergraph`、多贴图槽、`m_Parent` 材质变体、`TrailModule`、畸变/折射盘、Fresnel 护盾、`CustomDataModule`、`.fbx` 静态网格、`simulationSpeed`/`prewarm`、伴生脚本/渲染器等）不再做防御性硬拦截，而是通过静态分析尽可能落地到 VFX-IR v1.1 与 Godot 4 原生图元，在 `conversion_report.json` 中以 `status: "converted" | "ok_with_warnings"`、`warnings`、`approximations` 和按层 `shader_translation_hints` 如实报告精确映射与近似项。
- **严格拦截模式（`--strict` / `strict=True`，退出码 `2`）**：保留 fail-closed 契约拦截，若存在未绑定 `runtime_contracts` 则不产出 `effect.tscn`，适用于 CI 审计或严格基线回归。
- **硬错误（退出码 `1` 或无粒子层 `2`）**：损坏/不可读 YAML、不安全路径或符号链接逃逸、缺失预制体、引用 GUID 冲突或零可转换 `ParticleSystem`（如纯 VFX Graph 预制体）始终拒绝。无关 `.meta` 的所有权冲突不影响当前预制体。

|输入|目标或处理|须注意|
|---|---|---|
|Force Text 预制体、层级和局部 TRS|`Node3D` 与分层 `GPUParticles3D`；`nodes` 保存相对根节点路径|合并非粒子祖先；无法以 TRS 表示的剪切在默认模式下退化为列范数缩放并告警，在 `--strict` 下阻塞。|
|单次爆发、延迟、速率、多次爆发、`simulationSpeed`、`prewarm`|原生周期或 `emission_schedule.gd`、`speed_scale` 与 `preprocess`；固定种子，60 Hz，不插值|调度量化到处理帧，不能保证跨引擎随机序列相同；每例转换上限 50,000 个声明出生量及 50,000 个分配槽位。|
|点、线、盒、圆、球、半球、锥|原生形状或 256 个有方向的采样点|部分旋转形状取局部包围盒。球体使用同一个样本的出生点和径向法线，体积采样按半径立方分布。Mesh 表面发射在默认模式下退化为球体积采样并告警（`--strict` 下阻塞）。|
|寿命、大小、颜色、透明度|`ParticleProcessMaterial`、`CurveTexture`、`GradientTexture1D`（`use_hdr=true`）|非线性曲线分段采样；保留 Unity Linear HDR 颜色（>1.0 不截断、不重复伽马解码）；渐变颜色按 sRGB 解码。|
|速度、径向、轨道、重力、推力、限速、拖曳、噪声、旋转|速度曲线、重力向量、阻尼、原生湍流和角速度|部分加速度曲线取时域均值，噪声不复刻源算法，面片自转主要保留 Z。|
|普通或拉伸面片|`QuadMesh`、空间着色器与按速度缩放曲线|拉伸使用有界速度坡度，相机速度及自由拉伸不完整。|
|粒子渲染网格（内置 / OBJ / GLB / FBX）|内置几何体或纯 Python 解析外部 OBJ、静态 GLB 及 **FBX 7.x（二进制/ASCII）**；输出仅含几何的 OBJ|FBX 自动结合 `GlobalSettings.UnitScaleFactor`、`UpAxis` 与 `.fbx.meta`（`globalScale`/`useFileScale`/`fileScale`）归一化到米制右手坐标系，避免厘米导出放大 100 倍；损坏或不支持的 FBX 在默认模式下回退到 `QuadMesh` 并记录警告。|
|PNG、JPEG、TGA|PNG/JPEG 保留字节，TGA 转 PNG；按成品 SHA-256 命名|自动检测无有效透明通道的 RGB/全不透明贴图，在透明/加色材质上启用 `straight_white_alpha`（亮度转 Alpha）避免出现纯色方块。|
|静态 `.shader` / `.shadergraph`、`m_Parent` 材质变体与多槽自定义材质|纯静态解析 `Blend` / `Cull` / `ZWrite`、Legacy `2.0 * _TintColor` 系数、`.shadergraph` 透明/混合模式与 `m_Parent` 继承链；单槽落 `vfx_uber.gdshader`（含 `EMISSION` 与 `intensity`），多槽自动升级 `vfx_uberfxsg.gdshader`|绝不执行 HLSL；无 `_SrcBlend`/`_DstBlend` 时从 `.shader` 静态还原 `blend_add`，避免加色层退化为灰暗 `blend_mix`。|
|畸变/折射材质（`GrabPass` / `_CameraOpaqueTexture` / `SampleSceneColor`）|自动路由至 VFX-IR v1.1 `vfx_refract.gdshader` 并锁定 `render_priority <= -2`|避免透明折射盘渲染成不透明灰片。|
|Fresnel / 边缘光护盾材质（`_FresnelPower` / `_RimIntensity` / `_FresnelInvert`）|映射至 `vfx_uber.gdshader` / `vfx_uberfxsg.gdshader` 的 Fresnel 边缘透射参数|球体/穹顶护盾保留透明中心与发光边缘，不糊成死白球。|
|`TrailModule`（含 `m_Materials[1]` 拖尾材质槽）|发射伴生拖尾层（`layer_i_trail`，或 `m_RenderMode=5` 时直接为主层），使用 Godot 4 `GPUParticles3D.trail_enabled` + `RibbonTrailMesh`|映射 `ratio`、`lifetime`、`minVertexDistance`、`widthOverTrail`、`worldSpace` 与 `colorOverTrail`。|
|`CustomDataModule`|在默认可靠模式下若材质为多槽溶解型则自动映射至 `custom_data_dissolve` 动态溶解曲线|任意非溶解自定义顶点流记录非阻塞警告；`--strict` 保持拦截。|
|Birth / Death 子发射器|相对 `NodePath`、原生开始或结束事件|默认模式下超出单出边或单次 >32 粒时自动截断并记录近似，不阻断场景产出；`--strict` 保持拦截。|
|纯 VFX Graph（零 `ParticleSystem`）|直接返回 `blocked`（退出码 `2`）|无可用粒子层时不生成空壳场景。|

## 核心库与诊断约定

下表的 `执行` 表示核心库有可调用的数学实现或检查，**不表示转换器逐项等价还原**。`约定` 是适配时应保持的语义，`外验` 需要真实宿主或原生对照。共享出生表的两个对照例不等于 Shuriken 原生模拟。

|Unity 输入|IR 规范|Godot 4 输出与检查|范围|
|---|---|---|---|
|Transform position / velocity|`origin_m`, m/s，反射 Z|`Vector3(x,y,-z)`，点和速度分开|执行|
|localRotation|`rotation_xyzw`，虚部映射 `(-x,-y,z)`|`Basis`，比较三根轴|执行|
|Euler angles|外在 ZXY 后做改基|先构造矩阵，避免复用 Inspector 顺序|执行|
|localScale、父级|`scale`、`parent`，保留矩阵乘积|矩阵运算可表达剪切；折叠到 TRS 时不可表达则阻塞|执行|
|FBX file units、globalScale|先消解为米，记录资产散列|对照导入后包围盒与单位边|约定|
|Shape SingleSidedEdge|`edge` 位置 X，速度 Y|出生样本经 `basis` 变换，负初速反号|执行|
|Shape cone|`cone` 半径 m、半顶角 deg，`forward_z` 默认为 +1，Unity 文本导入写 −1|只反射一次局部正 Z，再组合已改基的旋转，比较三层前后界|执行|
|Circle arc|`circle`，`arc_deg`|归一相位乘弧角，闭环无重复端点|执行|
|Radius/Arc Random|`mode=random`，独立随机流|散列输入为种子、层、出生序号、通道|执行，随机序列外验|
|Radius/Arc Loop|`mode=loop`，`cycles_per_s`|积分相位模 1，支持负速|执行|
|PingPong|`ping_pong`|奇数周期折返，无边界瞬跳|执行|
|BurstSpread|`burst_spread`|开区段单粒子置中，整圆按组内序号等分|执行|
|Spread、speed curve|`spread`、`speed_curve`|曲线分段积分再分箱|执行，分箱外验|
|Shape.alignToDirection|`align_to_direction`|保存形状方向，`aim` 先于局部初转组合|执行，零速外验|
|startRotation3D|`initial_euler_deg`，源弧度先转度|非对称网格三轴针检查 roll|执行，组合外验|
|Renderer.pivot|`pivot`，锚点到中心的全尺寸系数|`pivot_center`，±半单位对照|执行，符号外验|
|Stretched Billboard|`stretched`，长度倍率和速度秒数|`stretch` 构造面片，验证视向退化|执行，相机速度外验|
|Renderer.flip|局部 UV 镜像，保持中心与时钟|用单层 A/B 验证像素变化范围|约定|
|sortingOrder、queue|`priority`，保留相对序|核心库提供 `transparent_order` 分桶；原生转换将优先级限制在 −128 至 127 并报告截断|执行，宿主组合外验|
|sortingFudge|`sort_bias_m` 定义为移近相机为正|`sorting_offset` 候选为源值取负|外验|
|ZWrite / ZTest|`depth_write` 独立于优先级|透明层默认 `depth_draw_never`，用遮挡面复核|约定|
|Cull、双面|按材质实例解析|`cull_back` 或 `cull_disabled`，负缩放复核绕序|约定|
|Start Delay / bursts|`start_s`、`span_s`、`count`|按出生时刻寻址，单次喷发用零窗口|执行|
|lifetime / infinite|`lifetime_s` 有限，`loop` 单列|循环源须有停发事件，拒绝窗外空帧|执行|
|size / color over lifetime|`appearance.size`、`opacity`、`color_linear`|键域 `[0,1]`，分段重采样|执行|
|MinMaxCurve、Gradient|烘焙出独立数值曲线|保留随机插值因子及切线误差，复杂曲线需外验|约定|
|sRGB Color|线性 RGB，Alpha 原样|采样与写出各转一次，记录实际色域|执行|
|SrcAlpha / One 或 One / One|`add`，后者输入亮度已含不透明度|`blend_add`，勿重复乘 Alpha，查看暗底和白底|执行|
|SrcAlpha / OneMinusSrcAlpha|`alpha`|`blend_mix`，比较直通 Alpha|执行|
|One / OneMinusSrcAlpha|`premultiplied`|预乘输入，禁止二次乘 Alpha|执行|
|DstColor / Zero|`multiply`|`blend_mul`，白底夹具|执行|
|Sheet Animation|`atlas` 列行，帧号从 0 起|`atlas_uv` 内缩半纹素，检查低 mip 串色|执行|
|TextureImporter、Sampler|`encoding` 为 `srgb`、`linear` 或 `data`|对照源像素、采样声明和导入后 mip 数|外验|
|Sub Emitters|`sub_emitters`，按事件与层建立有向图|检测循环；接触事件需要独立的碰撞宿主|图检查执行，派发外验|
|MonoBehaviour|`driver`|时间线与目标更新未绑定时禁止整例签收|执行|
|MeshRenderer / SkinnedMesh|`unsupported_module`；粒子形状或粒子渲染网格缺口为 `target_mesh`|缺宿主时禁止替代为 Quad|执行|
|Collision / Trigger|`collider`|实际启用的场景形状、接触记录与层掩码|执行，物理外验|
|External Forces|`force_field`|强度、位置、范围及宿主版本必须绑定|执行，物理外验|
|GUID / fileID|`resources` 与 `external_resource`|已解析路径和内容散列，内置项按类型核验|执行，内置项外验|

## 不支持自动往返

反射和单位转换是可逆操作。分段烘焙、排序桶压缩、曲线抽样和默认补值会损失信息。需要往返时保留输入关键帧、版本和原序列化记录。已改动的目标场景需重新取证。仅回读嵌入配方不能证明重建了所有原生编辑器属性。

## 推荐的最小控制实验

固定正交视口和种子，按顺序改变一个变量。每次将旧状态重新载入后再做下一组。

1. 关闭形状旋转，线段沿 X 排列且正速度向上。只改速度符号，观测 Y 位移符号。
2. 切换三个非随机模式，在边界两侧和第一、最后一个出生序号上比较相位。
3. 在非均匀缩放的父节点下旋转子节点，将局部正负 Pivot 与世界边界对照。
4. 在同一对半透明层上分别只改偏置、深度写入或渲染优先级。保留未变化的粒子位置记录。
5. 移除网格或地面绑定，确认索引明确记录缺口，恢复绑定后换版本重验。
