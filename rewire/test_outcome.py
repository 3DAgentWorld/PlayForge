import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
import numpy as np
import graph_policy as gp
import outcome_policy as op
import outcome_evidence as oe
import outcome_worker as ow
from config import save,sha,read_json
from graph_api import InvalidReview


class OutcomeTests(unittest.TestCase):
    def test_gradient_matches_finite_difference(self):
        p=gp.Policy();ref=gp.Policy();rng=np.random.default_rng(4)
        p.p['w2']+=rng.normal(0,.01,p.p['w2'].shape);ctx=rng.normal(0,.1,24)
        examples=list(zip(ow.BOOTSTRAP_GRAPHS,[.7,-.7]));_,grad=op.objective(p,ref,ctx,examples)
        for key,index in [('w1',(2,3)),('b1',(3,)),('w2',(3,1)),('b2',(1,)),('b2',(0,))]:
            old=p.p[key][index];eps=1e-6
            p.p[key][index]=old+eps;plus=op.objective(p,ref,ctx,examples)[0]
            p.p[key][index]=old-eps;minus=op.objective(p,ref,ctx,examples)[0]
            p.p[key][index]=old
            self.assertAlmostEqual(grad[key][index],(plus-minus)/(2*eps),places=6)

    def test_actual_reward_order_changes_relative_policy_probability(self):
        p=gp.Policy();ctx=np.zeros(24)
        rows=[{'graph':g,'available':True,'reward':r} for g,r in zip(ow.BOOTSTRAP_GRAPHS,[.5,-.5])]
        def logp(graph):
            prefix=[];v=0
            for n in graph+[None]:
                _,_,probs=p.distribution(ctx,prefix)
                a=0 if n is None else 1+gp.OPS.index(n['op'])*gp.MASKS+n['parents']-1
                v+=np.log(probs[a])
                if n is not None:prefix=prefix+[n]
            return v
        before=logp(rows[0]['graph'])-logp(rows[1]['graph'])
        trained=op.fit(p,ctx,rows)
        self.assertGreater(logp(rows[0]['graph'])-logp(rows[1]['graph']),before)
        self.assertNotEqual(trained['initial'],trained['final'])
        self.assertEqual(trained['steps'],op.STEPS)

    def test_equal_rewards_and_provider_failures_do_not_manufacture_training(self):
        for rewards in [[.5,.5],[None,.5],[None,None]]:
            p=gp.Policy();before=p.fingerprint()
            rows=[{'graph':g,'available':r is not None,'reward':r} for g,r in zip(ow.BOOTSTRAP_GRAPHS,rewards)]
            result=op.fit(p,np.zeros(24),rows)
            self.assertEqual(p.fingerprint(),before);self.assertEqual(result['steps'],0)

    def test_selection_ignores_final_scores(self):
        prefix={'developer':'original','artifact':'a'}
        rows=[{'available':True,'accept':True,'reward':r,'trial':i,'condition':'new',
               'developer':str(i),'artifact':str(i),'score':score} for i,r,score in [(1,.5,1),(2,.2,100)]]
        self.assertEqual(ow.choose(prefix,rows)['developer'],'1')
        rows[0]['accept']=False;rows[1]['reward']=0
        self.assertEqual(ow.choose(prefix,rows)['selection'],'unchanged-prefix')

    def test_public_source_removes_private_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);g=root/'game-run/workspace/game';g.mkdir(parents=True);(g/'x').write_text('public')
            job=root/'jobs/ds1017-h0--example'
            save(job/'state.json',{'status':'completed','developer':str(g.parent.parent),'final_pass':1,'score':'SECRET','judge':'SECRET','categories':'SECRET'})
            save(job/'pass-1.json',{'evidence':'public-path','qa':{'judgment':'SECRET'}})
            with patch.object(ow,'ROOT',root):value=ow.public_source('ds1017','example')
            self.assertNotIn('SECRET',str(value));self.assertEqual(set(value),{'source_job','developer','evidence','artifact'})

    def test_failed_old_trace_replay_is_negative_without_model_comparison(self):
        old={'execution':{'build_ok':True,'num_demos':3}}
        new={'execution':{'build_ok':True,'num_demos':3}}
        failed={'execution':{'build_ok':True,'num_demos':2}}
        with tempfile.TemporaryDirectory() as tmp,patch.object(oe.ge,'load',side_effect=[(old,[]),(new,[]),(failed,[])]),patch.object(oe,'call') as call:
            r=oe.comparison('ds1017-x','example',1,Path(tmp),None,None,None,{'items':[]})
            self.assertFalse(r['accept']);self.assertEqual(r['reward'],-1);call.assert_not_called()

    def test_order_swap_and_material_loss_point_to_the_correct_version(self):
        public={'execution':{'build_ok':True,'num_demos':1},'frames':['frame:f'], 'traces':[],'source_excerpts':[]}
        def answer(preferred,loss):
            return {'preferred':preferred,'items':[{'id':'public-1','winner':preferred,'material_loss_in':loss,
                                                    'evidence_A':['frame:f'],'evidence_B':['frame:f']}]}
        for losses,expected in [(['A','B'],True),(['B','A'],False),(['none','none'],True)]:
            with tempfile.TemporaryDirectory() as tmp,patch.object(oe.ge,'load',return_value=(public,[])),patch.object(oe,'call',side_effect=[answer('B',losses[0]),answer('A',losses[1])]):
                r=oe.comparison('ds1017-x','example',1,Path(tmp),None,None,None,{'items':[{'id':'public-1'}]})
                self.assertEqual(r['accept'],expected)

    def test_pool_never_grades_and_final_selection_precedes_grading(self):
        with tempfile.TemporaryDirectory() as tmp,ExitStack() as stack:
            root=Path(tmp);original=root/'original';game=original/'workspace/game';game.mkdir(parents=True);(game/'project.godot').write_text('base')
            source={'source_job':'ds1017-h0--example','developer':str(original),'evidence':str(root/'evidence'),'artifact':'original'}
            save(root/'outcome-protocol.json',{'implementation':{}})
            save(root/'jobs/ds1017-h0--example/state.json',{'score':99999,'judge':'private','categories':{'private':99999}})
            job={'id':'ds1017-otpool--example','alias':'ds1017','task':'example','arm':'otpool',
                 'outcome_protocol_sha256':sha(root/'outcome-protocol.json')}
            stack.enter_context(patch.object(ow,'ROOT',root));stack.enter_context(patch.object(ow,'public_source',return_value=source))
            stack.enter_context(patch.object(ow.oe,'make_ledger',return_value={'items':[{'id':'public-1'}]}))
            stack.enter_context(patch.object(ow.oe,'prepare',return_value=({'instruction':'public','execution':{},'checks':[],'frames':[],'traces':[]},[])))
            stack.enter_context(patch.object(ow.engine,'copy_workspace'))
            stack.enter_context(patch.object(ow.engine,'MODEL','unused'))
            stack.enter_context(patch.object(ow.graph_api,'REVIEW_EFFORT','medium'))
            events=[]
            def trial(condition,task,index,path,graph,prefix,ledger,stage):
                self.assertNotIn('99999',str((prefix,ledger)))
                events.append(('candidate',condition,index))
                r={'graph':graph,'available':True,'accept':True,'reward':index*.2,'trial':index,'condition':condition,
                   'developer':str(root/f'candidate-{index}'),'artifact':f'candidate-{index}'}
                save(path/'trial.json',r);return r
            stack.enter_context(patch.object(ow,'candidate',side_effect=trial))
            grade=stack.enter_context(patch.object(ow.engine,'grade'))
            ow.run(job);grade.assert_not_called()
            self.assertEqual(len(events),2)
            for arm in ['otrain','ofrozen']:
                target=root/'local-outcome'/('ds1017-'+arm)/'example'
                def score(*args):
                    self.assertTrue((target/'selected.json').exists())
                    self.assertTrue((target/'training.json').exists())
                    return {'score':42.,'categories':{'example':42.}}
                grade.side_effect=score
                ow.run({**job,'id':'ds1017-'+arm+'--example','arm':arm})
                state=read_json(root/'jobs'/('ds1017-'+arm+'--example')/'state.json')
                self.assertEqual(state['score'],42.);self.assertEqual(state['selected']['trial'],3)
                self.assertEqual(state['training']['steps'],op.STEPS if arm=='otrain' else 0)
            self.assertEqual(grade.call_count,2)


if __name__=='__main__':unittest.main()
