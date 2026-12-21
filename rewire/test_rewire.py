import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import numpy as np

import graph_policy as gp
import graph_review as gr
import graph_reviser as grv
import outcome_evidence as oe
import outcome_worker as ow
import pipeline_3d as p3d
from graph_api import InvalidReview


class ReWireAlignmentTests(unittest.TestCase):
    def test_attributed_graph_normalization_and_directives(self):
        c_ids = ['r1', 'r2', 'r3']
        raw = [
            {'op': 'Visual', 'parent_mask': 1, 'focus_ids': ['r1', 'r2'], 'preserve_ids': ['r3']},
            {'op': 'Progress', 'parent_mask': 1, 'focus_ids': ['r2'], 'preserve_ids': ['r3']},
            {'op': 'Controls', 'parent_mask': 6, 'focus_ids': ['r1'], 'preserve_ids': ['r3']},
            {'op': 'Cross-check', 'parent_mask': 15, 'focus_ids': ['r1', 'r2'], 'preserve_ids': ['r3']},
        ]
        norm = gp.normalize_graph(raw, checklist_ids=c_ids, require_root_first=True)
        self.assertEqual([n['op'] for n in norm], ['visual', 'progress', 'controls', 'crosscheck'])
        self.assertEqual([n['parents'] for n in norm], [1, 1, 6, 15])
        self.assertEqual(norm[2]['focus_ids'], ['r1'])
        self.assertEqual(norm[2]['preserve_ids'], ['r3'])
        with self.assertRaises(ValueError):
            gp.normalize_graph([{'op': 'visual', 'parent_mask': 2}], checklist_ids=c_ids, require_root_first=True)
        with self.assertRaises(ValueError):
            gp.normalize_graph([{'op': 'visual', 'parent_mask': 1, 'focus_ids': ['unknown']}], checklist_ids=c_ids)

    def test_executor_routes_node_directives_and_respects_text_only_mode(self):
        public = {
            'instruction': 'Build a siege game',
            'checks': [{'id': 'r1', 'item': 'parry'}, {'id': 'r2', 'item': 'gate'}],
            'frames': ['frame:trace/frame-001.png'],
            'traces': [],
            'source_excerpts': [],
            'execution': {'build_ok': True},
        }
        seen = []

        def fake_call(condition, task, r, prompt, images, folder, validator=None, max_repairs=1):
            seen.append((prompt, list(images)))
            return {
                'checks': [{'id': 'r1', 'status': 'issue', 'evidence': ['runtime:public-execution'], 'reason': 'clip'}],
                'findings': [{'check_id': 'r1', 'severity': 'high', 'description': 'clip', 'evidence': ['runtime:public-execution'], 'reproduce': 'block'}],
                'recommendations': ['fix collider'],
            }

        graph = [
            {'op': 'visual', 'parent_mask': 1, 'focus_ids': ['r1'], 'preserve_ids': ['r2']},
            {'op': 'crosscheck', 'parent_mask': 2, 'focus_ids': ['r1'], 'preserve_ids': ['r2']},
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.object(gr, 'call', fake_call):
            img_path = Path(tmp) / 'frame-001.png'
            img_path.write_bytes(b'png')
            res_full = gr.Executor('ds1017-rewire', 'siege', 1, Path(tmp) / 'full', public, [('frame:trace/frame-001.png', img_path)]).execute(graph)
            self.assertTrue(res_full['available'])
            self.assertIn('"focus_ids": ["r1"]', seen[0][0])
            self.assertIn('"preserve_ids": ["r2"]', seen[0][0])
            self.assertEqual(len(seen[0][1]), 1)
            self.assertEqual(len(seen[1][1]), 0)

            seen.clear()
            res_text = gr.Executor('ds1017-rw_text', 'siege', 1, Path(tmp) / 'txt', public, [('frame:trace/frame-001.png', img_path)], evidence_mode='text').execute(graph)
            self.assertTrue(res_text['available'])
            self.assertEqual(len(seen[0][1]), 0)

    def test_recursive_anchor_selection_and_history_directive_extraction(self):
        prefix = {'developer': '/g0', 'evidence': '/e0', 'artifact': 'sha0'}
        ledger = {'items': [{'id': 'r1', 'requirement': 'shield'}, {'id': 'r2', 'requirement': 'winch'}, {'id': 'r3', 'requirement': 'hud'}]}
        t1 = {
            'trial': 1,
            'available': True,
            'accept': True,
            'reward': 0.65,
            'developer': '/g1',
            'evidence': '/e1',
            'artifact': 'sha1',
            'orders': [
                {'preferred': 'B', 'items': [
                    {'id': 'r1', 'winner': 'B', 'material_loss_in': 'none', 'reason': 'fixed parry'},
                    {'id': 'r2', 'winner': 'tie', 'material_loss_in': 'none', 'reason': 'same'},
                    {'id': 'r3', 'winner': 'tie', 'material_loss_in': 'none', 'reason': 'same'},
                ]},
                {'preferred': 'A', 'items': [
                    {'id': 'r1', 'winner': 'A', 'material_loss_in': 'none', 'reason': 'fixed parry'},
                    {'id': 'r2', 'winner': 'tie', 'material_loss_in': 'none', 'reason': 'same'},
                    {'id': 'r3', 'winner': 'tie', 'material_loss_in': 'none', 'reason': 'same'},
                ]},
            ],
        }
        t2 = {
            'trial': 2,
            'available': True,
            'accept': False,
            'reward': -0.5,
            'developer': '/g2',
            'evidence': '/e2',
            'artifact': 'sha2',
            'orders': [
                {'preferred': 'A', 'items': [
                    {'id': 'r1', 'winner': 'tie', 'material_loss_in': 'none', 'reason': ''},
                    {'id': 'r2', 'winner': 'B', 'material_loss_in': 'none', 'reason': ''},
                    {'id': 'r3', 'winner': 'A', 'material_loss_in': 'B', 'reason': 'broke hud'},
                ]},
                {'preferred': 'B', 'items': [
                    {'id': 'r1', 'winner': 'tie', 'material_loss_in': 'none', 'reason': ''},
                    {'id': 'r2', 'winner': 'A', 'material_loss_in': 'none', 'reason': ''},
                    {'id': 'r3', 'winner': 'B', 'material_loss_in': 'A', 'reason': 'broke hud'},
                ]},
            ],
        }
        anchor = grv.select_anchor(prefix, [t1, t2])
        self.assertEqual(anchor['version_id'], 'g1')
        self.assertEqual(grv.select_anchor(prefix, [t1, t2], force_starting_game=True)['version_id'], 'g0')
        hist = grv.extract_history_directives(ledger, [t1, t2], anchor)
        self.assertEqual(hist['focus_ids'], ['r2', 'r3'])
        self.assertEqual(hist['preserve_ids'], ['r1', 'r3'])

    def test_reviser_validates_schema_and_falls_back_cleanly(self):
        ledger = {'items': [{'id': 'r1', 'requirement': 'shield'}, {'id': 'r2', 'requirement': 'winch'}]}
        anchor = {'version_id': 'g1', 'trial': 1, 'developer': '/g1', 'evidence': '/e1', 'artifact': 'sha1'}
        pub = {'instruction': 'Siege task', 'execution': {'build_ok': True}, 'frames': [], 'traces': []}

        def valid_reviser(*args, **kwargs):
            return {
                'diagnosis': 'Route visual into controls before cross-check',
                'nodes': [
                    {'op': 'visual', 'parent_mask': 1, 'focus_ids': ['r2'], 'preserve_ids': ['r1']},
                    {'op': 'controls', 'parent_mask': 3, 'focus_ids': ['r2'], 'preserve_ids': ['r1']},
                    {'op': 'crosscheck', 'parent_mask': 6, 'focus_ids': ['r2'], 'preserve_ids': ['r1']},
                ],
            }

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(grv, 'call', side_effect=valid_reviser):
                rev = grv.revise_graph('ds1017-rewire', 'siege', 3, Path(tmp) / 'ok', ledger, anchor, pub, [], [])
                self.assertFalse(rev['used_fallback'])
                self.assertEqual([n['parents'] for n in rev['graph']], [1, 3, 6])
            with patch.object(grv, 'call', side_effect=valid_reviser):
                stripped = grv.revise_graph('ds1017-rw_notargets', 'siege', 3, Path(tmp) / 'strip', ledger, anchor, pub, [], [], strip_targets=True)
                self.assertEqual(stripped['graph'][0]['focus_ids'], ['r1', 'r2'])
                self.assertEqual(stripped['graph'][0]['preserve_ids'], [])
            with patch.object(grv, 'call', side_effect=InvalidReview('bad mask')):
                fb = grv.revise_graph('ds1017-rewire', 'siege', 3, Path(tmp) / 'fb', ledger, anchor, pub, [], [])
                self.assertTrue(fb['used_fallback'])
                self.assertEqual([n['op'] for n in fb['graph']], ['visual', 'controls', 'progress', 'crosscheck'])
                self.assertEqual(fb['graph'][-1]['parents'], 15)

    def test_dual_order_delta_and_recursive_retention(self):
        orders = [
            {'preferred': 'B', 'items': [{'id': 'r1', 'winner': 'B', 'material_loss_in': 'none'}, {'id': 'r2', 'winner': 'tie', 'material_loss_in': 'none'}]},
            {'preferred': 'A', 'items': [{'id': 'r1', 'winner': 'A', 'material_loss_in': 'none'}, {'id': 'r2', 'winner': 'tie', 'material_loss_in': 'none'}]},
        ]
        scored = oe.score_dual_orders(orders, {'r1', 'r2'})
        self.assertAlmostEqual(scored['delta'], 0.5)
        self.assertTrue(scored['accept'])

        anchor = {'version_id': 'g1', 'developer': '/g1', 'artifact': 'sha1', 'reward': 0.4, 'trial': 1}
        rejected_third = {'available': True, 'accept': False, 'reward': -0.5, 'developer': '/g3', 'artifact': 'sha3', 'condition': 'c', 'trial': 3}
        retained = ow.choose_recursive(anchor, rejected_third)
        self.assertEqual(retained['developer'], '/g1')
        self.assertFalse(retained['adopted_third_trial'])

    def test_3d_pipeline_despill_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rgba = np.zeros((16, 16, 4), dtype=np.uint8)
            rgba[4:12, 4:12] = [180, 140, 90, 255]
            rgba[3, 4:12] = [20, 240, 20, 90]
            src = root / 'raw.png'
            Image.fromarray(rgba, mode='RGBA').save(src)
            out = p3d.despill_rgba_boundary(src, root / 'clean.png')
            self.assertTrue(out.exists())
            manifest = p3d.build_asset_manifest([p3d.Asset3DSpec(name='shield', prompt='medieval heater shield', animated=False)], root / 'assets3d.json')
            self.assertEqual(manifest['assets'][0]['stages']['geometry_model'], 'hunyuan3d-dit-v2-0-turbo')
            script = p3d.write_blender_optimization_script(root / 'opt.py', root / 'in.glb', root / 'out.glb', 8000)
            self.assertIn('DECIMATE', script.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
