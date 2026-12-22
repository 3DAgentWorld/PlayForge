# PlayForge: Test-Time Training of Multimodal Agents for End-to-End Game Creation

**Zheng Zhang¹'\*, Qi Chai¹'\*, Yibo Gu¹'⁴, Yezhang Huang³, Lu Yang¹'², Zixun Sun², [Hao Wang](https://wanghao.tech/)¹'†**

¹ The Hong Kong University of Science and Technology (Guangzhou) &nbsp;&nbsp; ² Tencent &nbsp;&nbsp; ³ Shenzhen University &nbsp;&nbsp; ⁴ Nanjing University  
*\* Equal contribution &nbsp;&nbsp; † Corresponding author*

[![Project Page](https://img.shields.io/badge/Project_Page-Demo_%26_Playable_3D_Games-2e5aa8?style=for-the-badge)](https://3dagentworld.github.io/PlayForge/)
[![Play Online](https://img.shields.io/badge/Play_Online-3D_Web_Games-1c8257?style=for-the-badge)](https://3dagentworld.github.io/PlayForge/#playable-games)

![PlayForge Showcase](assets/hero_showcase.png)

Official repository for **PlayForge**, unifying online MoE router training for diagnostic frame selection (**PlayRoute**) and replay-rewarded review graph topology optimization (**ReWire**).

![PlayForge Pipeline](assets/playforge_pipeline.png)

## Structure

```text
PlayForge/
├── playroute/          # Stage II: Online MoE router training for frame selection
└── rewire/             # Stage I & III: Construction, attributed review DAGs & replay-rewarded topology optimization
```

## Usage (`rewire/`)

Start the local evaluation gateway and campaign controller, or execute a single task worker:

```bash
cd rewire
export PLAYFORGE_ROOT=/path/to/workspace
export GAMECRAFT_BENCH_DIR=/path/to/gamecraft-bench
export PLAYFORGE_API_KEY=your_api_key

python campaign.py prepare
python campaign.py start
python job_worker.py ds1017-rewire--<task_id>
```

Main workflow arms (`arm` field in `job.json`):
- `h0`: Stage I play-guided construction.
- `rewire`: Replay-rewarded review topology optimization on recursive anchor $g^*$.
- `rw_on_g0` / `rw_notargets` / `rw_random_g0` / `rw_text` / `rw_report`: Topology and directive ablations.

Run unit tests:

```bash
cd rewire && python -m unittest test_graph.py test_outcome.py test_rewire.py
```

## Citation

```bibtex
@article{zhang2026playforge,
  title   = {PlayForge: Test-Time Training of Multimodal Agents for End-to-End Game Creation},
  author  = {Zheng Zhang and Qi Chai and Yibo Gu and Yezhang Huang and Lu Yang and Zixun Sun and Hao Wang},
  year    = {2026},
  url     = {https://3dagentworld.github.io/PlayForge/}
}
```
