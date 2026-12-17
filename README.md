# Unity to Godot VFX Bridge (`vfx-ir-bridge`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **将 Unity Shuriken 粒子特效转换为原生可编辑的 Godot 4 场景（`.tscn`），并提供跨引擎 L1–L5 量化对齐质检工作流。**
>
> **Convert Unity Shuriken `.prefab` particle effects into native, editable Godot 4 `.tscn` scenes with a cross-engine L1–L5 verification workflow.**

---

## 项目状态 / Status

🚧 **仓库已就绪（MIT 开源协议） / Repository Initialized (MIT License)**

首个公开发布版本（**R3**）正在进行最终跨引擎实机验收，完成后将立即推送完整源码与示例工程：

- 🎯 目标覆盖约 **80% 常规 Shuriken 粒子模块**（运动/力场/旋转/噪声/序列帧 Flipbook/子发射器/混合模式/贴图与 Mesh 粒子等）
- 🛠️ 原生可编辑 **Godot 4 `.tscn`** 输出（`GPUParticles3D` + `ParticleProcessMaterial` + `StandardMaterial3D` / 轻量 Uber Shader）
- 🖥️ 开箱即用的 **`convert` / `verify` CLI 工具**与显式兼容性报告（`conversion_report.json`，不支持模块明确标注、不静默丢件）
- 🧪 **L1–L5 跨引擎定量视觉与几何对齐校验**框架
- ✨ 内置 **4 个 100% 原创 CC0 特效示例**

*(The first public R3 release is currently in final cross-engine verification and will be pushed here shortly.)*

---

## 工作原理 / How It Works

```text
Unity (.prefab / .mat / textures)
        │
        ▼  Parse
  Unified VFX-IR  ──▶  Compatibility & Runtime Contract Report
        │
        ▼  Emit
Godot 4 Native (.tscn / GPUParticles3D / Materials / Textures)
        │
        ▼  L1–L5 Verify
Cross-Engine Alignment & Anti-False-Positive Checks
```

---

## 快速安装预览 / Quick Start (Preview)

> 以下为即将发布的 CLI 预览命令，正式代码推送后即可直接运行：

```bash
git clone https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge.git
cd unity-to-godot-vfx-bridge
pip install -r requirements.txt

# 将 Unity 粒子预制体转换为原生 Godot 4 场景
python -m vfx_ir_bridge convert Fire.prefab --to godot -o ./out
```

---

## 开源协议 / License

本项目基于 [MIT License](LICENSE) 开源。
