# Unity Shuriken → VFX-IR → Godot 4 参数映射矩阵

## 转换器实际输出

这是**单向**转换。以下为 `convert` 的边界，不是双端测试结果。已实现但有偏差的项写入 `approximations`；缺少必要行为的项写入 `runtime_contracts` 并停止出场景。输入损坏、实际引用的 GUID 对应多个资源、无效引用图和超出硬上限等情况直接报错。无关 `.meta` 的所有权冲突不影响当前预制体。

|输入|目标或处理|须注意|
|---|---|---|
|Force Text 预制体、层级和局部 TRS|`Node3D` 与分层 `GPUParticles3D`；`nodes` 保存相对根节点路径|合并非粒子祖先；无法以 TRS 表示的剪切会阻塞。|
|单次爆发、延迟、速率、多次爆发|原生周期或 `emission_schedule.gd`；固定种子，60 Hz，不插值|调度量化到处理帧，不能保证跨引擎随机序列相同；每例转换上限 50,000 个声明出生量及 50,000 个分配槽位。|
|点、线、盒、圆、球、半球、锥|原生形状或 256 个有方向的采样点|部分旋转形状取局部包围盒。球体使用同一个样本的出生点和径向法线，体积采样按半径立方分布。GPU 随机选点仍可能重复，两端的点位和粒子边界可能不同。|
|寿命、大小、颜色、透明度|`ParticleProcessMaterial`、`CurveTexture`、`GradientTexture1D`|非线性曲线分段采样；部分随机范围取上界，渐变颜色按 sRGB 解码。|
|速度、径向、轨道、重力、推力、限速、拖曳、噪声、旋转|速度曲线、重力向量、阻尼、原生湍流和角速度|部分加速度曲线取时域均值，噪声不复刻源算法，面片自转主要保留 Z。|
|普通或拉伸面片|`QuadMesh`、空间着色器与按速度缩放曲线|拉伸使用有界速度坡度，相机速度及自由拉伸不完整。|
|粒子渲染网格|内置几何体或外部 OBJ、单内嵌缓冲的静态 GLB；输出仅含几何的 OBJ|不复制模型内嵌素材，不还原源模型导入选项；不等于网格表面发射。|
|PNG、JPEG、TGA|PNG/JPEG 保留字节，TGA 转 PNG；按成品 SHA-256 命名|不支持未解析的子资源。原图可能保留元数据。|
|受支持的 Unlit 材质、整图网格序列帧|`ShaderMaterial`、主贴图、UV 变换、滚动、切片和有限溶解|按保存的属性近似；`--urp-root` 可指定本机 URP 14 包供 GUID 识别，不能编译任意源 Shader。|
|匹配 `UberFXSG` 属性契约的 `.shadergraph` + 可选 `CustomDataModule`|独立重写的 `vfx_uberfxsg_*.gdshader`、4 贴图槽（`main_texture` / `detail_noise` / `alpha_override` / `flow`）、双滚动、动态溶解与流场扭曲|仅按公开属性名映射，不含第三方 ShaderGraph 源码或贴图；未知 `.shadergraph`、额外未声明贴图槽及非 `UberFXSG` 的 `CustomDataModule` 仍明确阻塞。|
|Birth / Death|相对 `NodePath`、原生开始或结束事件|每父层最多一个出边，每子层一个拥有者，每次事件最多 32 个粒子。冷启动和相邻帧时差需实测；概率、接触和共享子层不直接生成。|
|VFX Graph、脚本、未知 ShaderGraph / 复杂材质、碰撞、触发、外部力场、未绑定网格|报告必要的宿主或翻译工作|无独立 ParticleSystem 时可仅生成阻塞报告。不会用通用面片代替缺口。|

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
