# PlayForge: Test-Time Training of Multimodal Agents for End-to-End Game Creation

**Qi Chai¹'*, Zheng Zhang¹'*, Yibo Gu¹'⁴, Yezhang Huang³, Lu Yang², Zixun Sun², [Hao Wang](https://wanghao.tech/)¹'†**

¹ The Hong Kong University of Science and Technology (Guangzhou) &nbsp;&nbsp; ² Tencent &nbsp;&nbsp; ³ Shenzhen University &nbsp;&nbsp; ⁴ Nanjing University  
*\* Equal contribution &nbsp;&nbsp; † Corresponding author*

[![Project Page](https://img.shields.io/badge/Project_Page-Live_Demo_%26_Playable_3D_Games-2e5aa8?style=for-the-badge)](https://3dagentworld.github.io/PlayForge/)
[![Play 3D Games](https://img.shields.io/badge/Play_Online-10_Interactive_3D_Web_Games-1f845a?style=for-the-badge)](https://3dagentworld.github.io/PlayForge/#playable-games)

---

![PlayForge Showcase](assets/hero_showcase.png)

## Overview

**PlayForge** is an online test-time training framework for end-to-end 2D and 3D game creation. Instead of relying on a static prompt-only pipeline with frozen visual perception and fixed critic sequences, PlayForge runs each game creation task as a self-contained closed-loop online training episode:

1. **Stage I — Play-Guided World and 3D Asset Construction**: Coordinates Designer, Builder, automated 3D asset generation (orthographic view synthesis, soft cutout, 3D mesh reconstruction, skeletal rigging, and custom GLSL/PBR shaders), and input-probed initial playtesting.
2. **Stage II — PlayRoute (Online 0.06% MoE Router Training)**: Scores view-matched *detail*, *transition*, and *overview* candidates on a frozen sparse MoE backbone while updating only **0.06%** internal router gate weights online from agent zoom and citation traces, cutting multimodal verification token traffic by **20.3%**.
3. **Stage III — ReWire (Replay-Rewarded Review Graph Optimization)**: Models multimodal diagnosis and repair as an attributed directed acyclic graph with explicit target defect and preservation guard sets, optimizing graph topology and local Python verification tools under dual-order gameplay replay comparisons with zero feature regression.

![PlayForge Architecture](assets/playforge_pipeline.png)

## Live Project Page & Playable 3D Games

Visit our interactive project page to watch the full video demonstration and **play 10 generated 3D WebGL games directly in your browser**:

- **Project Page & Video Demo**: https://3dagentworld.github.io/PlayForge/
- **Playable 3D Browser Games**: https://3dagentworld.github.io/PlayForge/#playable-games
  - *Banner Keep* (First-Person Medieval Siege)
  - *Iron Breach* (Sci-Fi Tactical FPS)
  - *Aetherborne Sanctum* (First-Person Arcane Action)
  - *Neon Drift Apex* (Urban Street Racing)
  - *Starfall Dogfight* (3D Orbital Space Combat)
  - *Aether Bastion* (3D Real-Time Strategy)
  - *Abyssal Leviathan* (Deep-Sea Submersible Action)
  - *Mecha Core Overdrive* (3D Armored Mecha Action)
  - *Rift Citadel* (3D Arcane Tower Defense)
  - *Skyborne Sanctum* (3D Dragon Aerial Combat)

## Code Release

Core training and evaluation code for **PlayForge** (`PlayRoute` online MoE router selector and `ReWire` replay-rewarded graph optimizer) is being organized in this repository for public release. The interactive project page and playable 3D builds are hosted on the [`gh-pages`](https://github.com/3DAgentWorld/PlayForge/tree/gh-pages) branch.

## Citation

```bibtex
@article{chai2026playforge,
  title   = {PlayForge: Test-Time Training of Multimodal Agents for End-to-End Game Creation},
  author  = {Qi Chai and Zheng Zhang and Yibo Gu and Yezhang Huang and Lu Yang and Zixun Sun and Hao Wang},
  year    = {2026},
  url     = {https://3dagentworld.github.io/PlayForge/}
}
```
