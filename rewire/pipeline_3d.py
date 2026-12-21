import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence
import numpy as np
from PIL import Image


@dataclass
class Asset3DSpec:
    name: str
    prompt: str
    animated: bool = False
    target_faces: int = 12000
    texture_size: int = 1024
    stages: dict = field(default_factory=lambda: {
        'reference_image_model': 'gpt-image-1',
        'segmentation_model': 'RMBG-2.0',
        'geometry_model': 'hunyuan3d-dit-v2-0-turbo',
        'delight_model': 'hunyuan3d-delight-v2-0',
        'paint_model': 'hunyuan3d-paint-v2-0-turbo',
        'rigging_model': 'UniRig',
        'optimizer': 'blender-4.2',
    })


def despill_rgba_boundary(image_path: Path, output_path: Path, alpha_floor: int = 8) -> Path:
    with Image.open(image_path) as im:
        arr = np.asarray(im.convert('RGBA'), dtype=np.float32).copy()
    alpha = arr[..., 3] / 255.0
    rgb = arr[..., :3]
    interior = alpha > 0.92
    fringe = (alpha >= (alpha_floor / 255.0)) & (~interior)
    if np.any(interior) and np.any(fringe):
        mean_fg = rgb[interior].mean(axis=0)
        weight = np.clip((0.92 - alpha[fringe]) / 0.92, 0.0, 0.65)[:, None]
        rgb[fringe] = rgb[fringe] * (1.0 - weight) + mean_fg * weight
    rgb[alpha < (alpha_floor / 255.0)] = 0.0
    arr[..., :3] = np.clip(rgb, 0, 255)
    arr[alpha < (alpha_floor / 255.0), 3] = 0.0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr.astype(np.uint8), mode='RGBA').save(output_path)
    return output_path


def write_blender_optimization_script(script_path: Path, input_glb: Path, output_glb: Path, target_faces: int = 12000) -> Path:
    code = (
        "import bpy\n"
        f"IN_PATH = {str(input_glb)!r}\n"
        f"OUT_PATH = {str(output_glb)!r}\n"
        f"TARGET_FACES = {int(target_faces)}\n"
        "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "bpy.ops.import_scene.gltf(filepath=IN_PATH)\n"
        "for obj in list(bpy.context.scene.objects):\n"
        "    if obj.type != 'MESH':\n"
        "        continue\n"
        "    poly_count = len(obj.data.polygons)\n"
        "    if poly_count > TARGET_FACES:\n"
        "        bpy.context.view_layer.objects.active = obj\n"
        "        mod = obj.modifiers.new(name='Decimate', type='DECIMATE')\n"
        "        mod.ratio = max(0.08, float(TARGET_FACES) / float(poly_count))\n"
        "        if not obj.find_armature():\n"
        "            bpy.ops.object.modifier_apply(modifier=mod.name)\n"
        "bpy.ops.export_scene.gltf(filepath=OUT_PATH, export_format='GLB', export_yup=True)\n"
    )
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(code, encoding='utf-8')
    return script_path


def optimize_glb_headless(input_glb: Path, output_glb: Path, work_dir: Path, target_faces: int = 12000) -> dict:
    blender_bin = os.environ.get('PLAYFORGE_BLENDER_BIN', 'blender')
    script = write_blender_optimization_script(work_dir / 'optimize_mesh.py', input_glb, output_glb, target_faces)
    output_glb.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [blender_bin, '--background', '--python', str(script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
    )
    return {'returncode': proc.returncode, 'output_glb': str(output_glb), 'log': proc.stdout[-2000:]}


def build_asset_manifest(specs: Sequence[Asset3DSpec], out_path: Path) -> dict:
    manifest = {
        'pipeline': 'playforge-3d-v1',
        'assets': [
            {
                'name': s.name,
                'prompt': s.prompt,
                'animated': s.animated,
                'target_faces': s.target_faces,
                'texture_size': s.texture_size,
                'stages': s.stages,
            }
            for s in specs
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
    return manifest


def replay_webgl_project(project_dir: Path, out_dir: Path, frames_to_capture: Sequence[int] = (0, 150, 300, 600)) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    capture_tool = project_dir / 'tools' / 'capture.py'
    result = {'build_ok': False, 'num_demos': 0, 'errors': [], 'media': []}
    build = subprocess.run(
        ['npm', 'run', 'build'],
        cwd=project_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
    )
    (out_dir / 'build.log').write_text(build.stdout, encoding='utf-8')
    if build.returncode != 0:
        result['errors'].append('WebGL build failed')
        (out_dir / 'public_execution.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result
    result['build_ok'] = True
    if capture_tool.exists():
        cmd = ['python3', str(capture_tool)] + [str(int(f)) for f in frames_to_capture]
        cap = subprocess.run(cmd, cwd=project_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
        (out_dir / 'replay.log').write_text(cap.stdout, encoding='utf-8')
        if cap.returncode == 0:
            result['num_demos'] = 1
            trace_out = out_dir / 'webgl_trace'
            trace_out.mkdir(exist_ok=True)
            for idx, f_no in enumerate(frames_to_capture, 1):
                cand = project_dir / 'tools' / f'{int(f_no):04d}.jpg'
                if cand.exists():
                    dst = trace_out / f'frame-{idx:03d}.png'
                    Image.open(cand).convert('RGB').save(dst)
                    result['media'].append({'path': str(dst), 'kind': 'screenshot'})
        else:
            result['errors'].append('WebGL capture exited with errors')
    (out_dir / 'public_execution.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result
