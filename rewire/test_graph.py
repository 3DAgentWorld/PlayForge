import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import graph_policy as gp
import graph_review as gr
import graph_api
import graph_evidence

class GraphTests(unittest.TestCase):
    def test_no_visual_graph_evidence_is_isolated_from_shared_packet(self):
        public={'instruction':'make a game','checks':[{'id':'a'}],'frames':['frame:one'],'traces':[], 'source_excerpts':[], 'execution':{'build_ok':True}}
        def execute(executor,graph):
            self.assertEqual(executor.images,[])
            self.assertEqual(executor.public['frames'],[])
            return {'graph':graph,'available':True,'utility':.2,'log_reward':.2,'verification':{}}
        with tempfile.TemporaryDirectory() as tmp,patch.object(gr.Executor,'execute',execute):
            result=gr.optimize('ds1017-gftext','sample',1,tmp,public,[('frame:one',Path('/unused'))],'trained',evidence_mode='text')
            self.assertEqual(result['draws'],16)
            self.assertEqual(result['review_evidence_mode'],'text')
            self.assertEqual(public['frames'],['frame:one'])

    def test_dag_legality_reset_and_real_gradient(self):
        p=gp.Policy();q=gp.Policy();self.assertEqual(p.fingerprint(),q.fingerprint())
        ctx=np.zeros(24);rng=np.random.default_rng(12)
        graphs=[p.sample(ctx,rng) for _ in range(16)]
        self.assertTrue(all(gp.valid(g) for g in graphs))
        examples=[(g,2. if g[0]['op']=='visual' else .2) for g in graphs]
        initial=p.fingerprint();loss,grad=p.loss_grad(ctx,examples)
        for key,idx in [('w2',(1,0)),('b2',(1,)),('z',())]:
            original=p.p[key][idx].copy();eps=1e-5
            p.p[key][idx]=original+eps;plus=p.loss_grad(ctx,examples)[0]
            p.p[key][idx]=original-eps;minus=p.loss_grad(ctx,examples)[0]
            p.p[key][idx]=original
            self.assertAlmostEqual(float(grad[key][idx]),(plus-minus)/(2*eps),places=5)
        curve=p.fit(ctx,examples,50)
        self.assertLess(curve[-1],curve[0]);self.assertNotEqual(initial,p.fingerprint())
        self.assertEqual(q.fingerprint(),gp.Policy().fingerprint())
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'weights.npz';p.save(path);q.load(path)
            self.assertEqual(p.fingerprint(),q.fingerprint())
    def test_edges_control_actual_inputs(self):
        public={'instruction':'public task','checks':[{'id':'c','item':'works'}],'frames':[], 'traces':[], 'source_excerpts':[], 'execution':{'build_ok':True}}
        seen=[]
        def call(condition,task,r,prompt,images,folder,validator=None):
            seen.append(prompt)
            return {'checks':[{'id':'c','status':'supported','evidence':['runtime:public-execution']}],'findings':[],'recommendations':[]}
        with tempfile.TemporaryDirectory() as tmp,patch.object(gr,'call',call):
            e=gr.Executor('ds1017-gftta','task',1,tmp,public,[])
            result=e.execute([{'op':'visual','parents':1},{'op':'crosscheck','parents':2}])
            self.assertTrue(result['available'])
            self.assertIn('"public_evidence"',seen[0]);self.assertNotIn('"public_evidence"',seen[1])
            self.assertIn('"upstream_reports": [{',seen[1])
            count=len(seen);e.execute(result['graph']);self.assertEqual(len(seen),count)
    def test_unknown_evidence_cannot_receive_credit(self):
        public={'checks':[{'id':'a'}],'frames':['frame:real'],'traces':[],'source_excerpts':[]}
        result=gr.grounded({'checks':[{'id':'a','status':'issue','evidence':['fake']}],
            'findings':[{'check_id':'a','severity':'high','evidence':['fake']}],'recommendations':[]},public)
        self.assertEqual(result['checks'][0]['status'],'unknown');self.assertFalse(result['findings'])
    def test_partial_stream_is_not_valid_json_call(self):
        raw='data: '+json.dumps({'type':'message_start','message':{'model':'x'}})+'\n'
        with self.assertRaises(graph_api.InvalidReview):graph_api.parse_stream(raw)
    def test_training_is_task_local_and_resume_is_identical(self):
        public={'instruction':'make a game','checks':[{'id':'a'}],'frames':[],'traces':[], 'source_excerpts':[], 'execution':{'build_ok':True}}
        def execute(self,graph):
            reward=1. if graph[0]['op']=='visual' else .2
            return {'graph':graph,'available':True,'utility':reward,'log_reward':reward,'verification':{}}
        with tempfile.TemporaryDirectory() as tmp,patch.object(gr.Executor,'execute',execute):
            root=Path(tmp);a=gr.optimize('ds1017-gftta','sample',1,root/'a',public,[],'trained')
            frozen=gr.optimize('ds1017-gffrozen','sample',1,root/'b',public,[],'frozen')
            self.assertEqual(a['initial_parameters'],frozen['initial_parameters'])
            self.assertEqual(frozen['initial_parameters'],frozen['final_parameters'])
            self.assertNotEqual(a['initial_parameters'],a['final_parameters'])
            (root/'a/selection.json').unlink()
            resumed=gr.optimize('ds1017-gftta','sample',1,root/'a',public,[],'trained')
            self.assertEqual(a['final_parameters'],resumed['final_parameters'])
            self.assertEqual(a['selected'],resumed['selected'])
    def test_packet_does_not_include_old_qa_scores_or_judge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);game=root/'dev/workspace/game';game.mkdir(parents=True);evidence=root/'public';evidence.mkdir()
            (root/'instruction.txt').write_text('Create a game.')
            (evidence/'public_execution.json').write_text(json.dumps({'build_ok':True,'num_demos':0,'errors':[]}))
            public,images=graph_evidence.prepare(root/'packet',root/'instruction.txt',root/'dev',evidence,
                {'score':99,'judge':'private','acceptance_checklist':[{'id':'c','item':'works','status':'pass'}]})
            self.assertNotIn('score',json.dumps(public));self.assertNotIn('private',json.dumps(public))

    def test_public_checklist_accepts_strings_without_copying_qa_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'dev/workspace/game').mkdir(parents=True);(root/'public').mkdir()
            (root/'instruction.txt').write_text('Build a game')
            qa={'score':123,'acceptance_checklist':['Controls work',{'id':'level','item':'Reach level 2','score':999},None]}
            public,_=graph_evidence.prepare(root/'packet',root/'instruction.txt',root/'dev',root/'public',qa)
            self.assertEqual(public['checks'],[{'id':'public-0','item':'Controls work'},{'id':'level','item':'Reach level 2'}])
            self.assertNotIn('score',json.dumps(public))
            malformed,_=graph_evidence.prepare(root/'malformed',root/'instruction.txt',root/'dev',root/'public',{'acceptance_checklist':None})
            self.assertEqual(malformed['checks'],[{'id':'public-task','item':'Build a game'}])

if __name__=='__main__':unittest.main()
