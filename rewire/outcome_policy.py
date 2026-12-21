import numpy as np
import graph_policy as gp

STEPS=80
KL_COEF=.05
LEARNING_RATE=.001


def objective(policy,reference,context,examples):
    grads={k:np.zeros_like(v) for k,v in policy.p.items()};loss=0.
    for graph,advantage in examples:
        prefix=[];states=[]
        for node in graph+[None]:
            x,h,p=policy.distribution(context,prefix)
            _,_,q=reference.distribution(context,prefix)
            action=0 if node is None else 1+gp.OPS.index(node['op'])*gp.MASKS+node['parents']-1
            mask=p>0;ratio=np.zeros_like(p);ratio[mask]=np.log(p[mask]/q[mask])
            kl=float(np.sum(p[mask]*ratio[mask]))
            states.append((x,h,p,action,ratio,kl))
            if node is not None:prefix=prefix+[node]
        for x,h,p,action,ratio,kl in states:
            loss+=-advantage*np.log(max(p[action],1e-300))+KL_COEF*kl/len(states)
            dl=advantage*p.copy();dl[action]-=advantage
            dl+=KL_COEF*p*(ratio-kl)/len(states)
            grads['w2']+=np.outer(h,dl);grads['b2']+=dl
            dh=(policy.p['w2']@dl)*(1-h*h)
            grads['w1']+=np.outer(x,dh);grads['b1']+=dh
    n=max(1,len(examples))
    return loss/n,{k:v/n for k,v in grads.items()}


def fit(policy,context,observations,steps=STEPS):
    reference=gp.Policy();available=[r for r in observations if r['available']]
    rewards=np.array([r['reward'] for r in available],dtype=float)
    advantages=(rewards-rewards.mean())/max(.2,float(rewards.std())) if len(rewards)>1 else np.zeros(len(rewards))
    examples=[(r['graph'],float(np.clip(a,-2,2))) for r,a in zip(available,advantages)]
    initial=policy.fingerprint();history=[]
    if any(abs(a)>1e-12 for _,a in examples):
        for _ in range(steps):
            loss,grads=objective(policy,reference,context,examples);history.append(float(loss));policy.step+=1
            norm=np.sqrt(sum(np.sum(g*g) for k,g in grads.items() if k!='z'));scale=min(1.,1./max(norm,1e-12))
            for k,g in grads.items():
                if k=='z':continue
                g=g*scale;policy.m[k]=.9*policy.m[k]+.1*g;policy.v[k]=.999*policy.v[k]+.001*g*g
                m=policy.m[k]/(1-.9**policy.step);v=policy.v[k]/(1-.999**policy.step)
                policy.p[k]-=LEARNING_RATE*m/(np.sqrt(v)+1e-8)
    return {'initial':initial,'final':policy.fingerprint(),'loss':history,'observed_rewards':rewards.tolist(),
            'advantages':advantages.tolist(),'available_examples':len(examples),'steps':len(history),
            'objective':'Group-centered policy gradient with KL to the task-independent initial graph policy.',
            'trainable_parameters':sum(v.size for k,v in policy.p.items() if k!='z'),
            'note':'Equal public outcomes produce zero update. Provider failures are missing observations.'}
