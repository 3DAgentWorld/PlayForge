# PlayForge: Test-Time Training of Multimodal Agents for End-to-End Game Creation

**Zheng Zhang¹'*, Qi Chai¹'*, Yibo Gu¹'⁴, Yezhang Huang³, Lu Yang¹, Zixun Sun², [Hao Wang](https://wanghao.tech/)¹'†**

¹ The Hong Kong University of Science and Technology (Guangzhou) &nbsp;&nbsp; ² Tencent &nbsp;&nbsp; ³ Shenzhen University &nbsp;&nbsp; ⁴ Nanjing University  
*\* Equal contribution &nbsp;&nbsp; † Corresponding author*

[![Project Page](https://img.shields.io/badge/Project_Page-Voiced_Demo_%26_Playable_3D_Games-2e5aa8?style=for-the-badge)](https://3dagentworld.github.io/PlayForge/)
[![Play 3D Games](https://img.shields.io/badge/Play_Online-10_Interactive_3D_Web_Games-1c8257?style=for-the-badge)](https://3dagentworld.github.io/PlayForge/#playable-games)

---

![PlayForge Showcase](assets/hero_showcase.png)

## Highlights

- **Lightweight Online Test-Time Training vs. Brute-Force Agent Loops**: Rather than feeding long playtest recordings into costly multi-round frontier coding sessions, **PlayForge** offloads diagnostic frame routing to a **3B-active local sparse MoE selector** (**PlayRoute**, updating only **0.06%** router gate weights online) and optimizes a learnable multimodal review DAG (**ReWire**).
- **Higher Quality with 27.5% Fewer Verification Tokens**: On GameCraft-Bench (45 tasks), a single verification pass of **PlayRoute** (**83.98**) surpasses three rounds of unguided agentic self-refinement (**79.69**) while cutting acceptance verification call tokens by **27.5%** and multimodal verification traffic by **20.3%**.
- **Zero-Regression 2D & 3D Generalization**: Replay-rewarded topology optimization in **ReWire** leads across both DeepSeek and Qwen backbones and scales cleanly with **GPT-6.2-Astra** to build and refine playable 3D browser games across diverse genres.

![PlayForge Architecture](assets/playforge_pipeline.png)

## Live Project Page & Playable 3D Games

Visit our interactive project page to watch the voiced video demonstration, inspect the same-checkpoint mesh-clipping repair, and **play 10 generated 3D WebGL games directly in your browser**:

- **Project Page & Voiced Demo**: https://3dagentworld.github.io/PlayForge/
- **Playable 3D Browser Arcade**: https://3dagentworld.github.io/PlayForge/#playable-games

## Citation

```bibtex
@article{zhang2026playforge,
  title   = {PlayForge: Test-Time Training of Multimodal Agents for End-to-End Game Creation},
  author  = {Zheng Zhang and Qi Chai and Yibo Gu and Yezhang Huang and Lu Yang and Zixun Sun and Hao Wang},
  year    = {2026},
  url     = {https://3dagentworld.github.io/PlayForge/}
}
```
