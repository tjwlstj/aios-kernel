"""Continuous state pilot. Standard library only. Synthetic normalized loads, no device access."""
import json
import math
import random
from pathlib import Path
import argparse

N = 12
EPSILON = .05
LIMIT = .8
HORIZON = 2


def clamp(x):
    return max(0., min(1., x))


def layers():
    r = random.Random(374)
    # x gain, slope gain, recurrent edge, bias and time constant
    return [[r.uniform(-1, 1), r.uniform(-5, 5), r.uniform(-.5, .5),
             r.uniform(-.4, .4), (.5, 1., 3., 7.)[i%4]] for i in range(N)]


def trace(values, block, dt=1.):
    if not 0 < dt <= 4:
        raise ValueError('unusable interval')
    h = [0.]*N
    last = values[0]
    smooth = 0.
    for x in values:
        if not math.isfinite(x) or not 0 <= x <= 1:
            raise ValueError('unusable sample')
        slope = (x-last)/dt
        prev = h[:]
        smooth = .5*smooth+.5*slope
        for i,(wx,wd,u,b,tau) in enumerate(block):
            a = math.exp(-dt/tau)
            drive = wx*(2*x-1) + wd*slope + u*prev[(i-1)%N] + b
            h[i] = a*prev[i]+(1-a)*math.tanh(drive)
        yield [1.,2*x-1,slope,*h],smooth
        last=x


def paths(seed,count,abrupt=False):
    r = random.Random(seed)
    for j in range(count):
        x, speed = r.uniform(.2,.8), 0.
        path=[]
        for t in range(48):
            if t%10==0:
                speed = r.uniform(-.065,.065) if j%4 else 0.
            if abrupt and r.random()<.18:
                x=r.random()
            path.append(clamp(x+r.gauss(0,.012)))
            x = clamp(x+speed)
            if x in (0.,1.):
                speed = -speed
        yield path


def solve(a):
    # Ridge normal equations, pivoted elimination
    n = len(a)
    for i in range(n):
        j = max(range(i,n),key=lambda k: abs(a[k][i]))
        a[i],a[j] = a[j],a[i]
        a[i] = [v/a[i][i] for v in a[i]]
        for j in range(n):
            if j!=i:
                c=a[j][i]
                a[j]=[x-c*y for x,y in zip(a[j],a[i])]
    return [row[-1] for row in a]


def train(block, n=N+3):
    gram=[[.1 if i==j else 0. for j in range(n+1)] for i in range(n)]
    for seq in paths(4201,120):
        for t,(feat,_) in enumerate(trace(seq,block)):
            if 6<=t<len(seq)-HORIZON:
                for i,v in enumerate(feat[:n]):
                    for j,z in enumerate(feat[:n]+[seq[t+HORIZON]-seq[t]]):
                        gram[i][j]+=v*z
    return solve(gram)


def prediction(value,feat,readout):
    return clamp(value+sum(x*y for x,y in zip(feat,readout)))


def publish(last,x,p,t):
    # Threshold crossings always publish. Dead band refers to the last published state.
    return (last is None or t-last[2]>=4 or (last[0]>=LIMIT)!=(x>=LIMIT)
            or (last[1]>=.65)!=(p>=.65)
            or (last[1]>=LIMIT)!=(p>=LIMIT) or max(abs(last[0]-x),abs(last[1]-p))>=EPSILON)


def evaluate(model,abrupt):
    errs=dict(hold=0.,linear=0.,smooth=0.,no_state=0.,recurrent=0.,published=0.)
    count=sends=omitted=urgent=0
    for seq in paths(9402 if abrupt else 8102,60,abrupt):
        last=None
        for t,(feat,trend) in enumerate(trace(seq,model['block'])):
            if not 6<=t<len(seq)-HORIZON:
                continue
            count+=1
            x,y=seq[t],seq[t+HORIZON]
            p=prediction(x,feat,model['readout'])
            if publish(last,x,p,t):
                sends+=1
                last=(x,p,t)
            if ((x>=LIMIT)!=(last[0]>=LIMIT) or (p>=LIMIT)!=(last[1]>=LIMIT)
                    or (p>=.65)!=(last[1]>=.65)):
                raise AssertionError('suppressed crossing')
            urgent+=int(y>=LIMIT)
            omitted+=int(y>=LIMIT and last[1]<LIMIT)
            for k,v in zip(errs,(x,clamp(x+2*feat[2]),clamp(x+2*trend),prediction(x,feat[:3],model['simple']),p,last[1])):
                errs[k]+=abs(y-v)
    return dict(points=count,writes=sends,actual_high=urgent,forecast_misses=omitted,
                mae_points={k:round(100*v/count,3) for k,v in errs.items()})


def scene(slope):
    return [round(.6+slope*min(0,max(-6,i-12)),6) for i in range(13)]


def inspect(values,model):
    last=None
    rows=[]
    for t,(feat,_) in enumerate(trace(values,model['block'])):
        x=values[t]
        p=prediction(x,feat,model['readout'])
        send=publish(last,x,p,t)
        if send:
            last=(x,p,t)
        rows.append(dict(x=x,p=p,h=feat[3:],send=send,shared=last[:2]))
    return rows


def read_pair(a,b,linked,age=0,same_generation=True):
    if not same_generation or not 0<=age<4 or a is None or b is None:
        return 'refresh'
    if max(a['shared'][0],b['shared'][0])>=LIMIT:
        return 'mandatory'
    if linked and min(a['shared'][1],b['shared'][1])>=.65:
        return 'together'
    return 'separate'


def observe(a,b,linked,age=0,same_generation=True):
    # A and B are separate publishers. Only the B source can be stale in this toy.
    verified_a = a is not None
    verified_b = b is not None and same_generation and 0 <= age < 4
    alert = ((verified_a and a['shared'][0]>=LIMIT) or
             (verified_b and b['shared'][0]>=LIMIT))
    query = read_pair(a,b,linked,age,same_generation)
    return alert, query


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    dest=parser.parse_args().out
    block=layers()
    model=dict(block=block,readout=train(block),simple=train(block,3))
    samples={key:inspect(scene(k),model) for key,k in [('rise',.06),('flat',0),('fall',-.06)]}
    a,f,b=(samples[k][-1] for k in ('rise','flat','fall'))
    assert a['x']==b['x']==f['x']==.6 and a['p']>f['p']>b['p']
    assert read_pair(a,a,True)=='together' and read_pair(a,a,False)=='separate'
    assert read_pair(a,None,True)==read_pair(a,b,True,4)==read_pair(a,b,True,0,False)=='refresh'
    assert read_pair(dict(shared=[.9,0]),b,False)=='mandatory'
    assert observe(dict(shared=[.9,0]),b,True,4)==(True,'refresh')
    assert observe(a,dict(shared=[.9,0]),True,0,False)==(False,'refresh')
    assert observe(a,a,True)==(False,'together')
    assert observe(a,a,False)==(False,'separate')
    assert publish((.799,.1,3),.80,.1,4) and publish((.79,.5,1),.79,.5,5)
    for invalid in (float('nan'),-.1,1.1):
        try:
            list(trace([invalid],block))
        except ValueError:
            continue
        raise AssertionError('non-finite or invalid sample accepted')
    result=dict(model=model,steady=evaluate(model,False),jumps=evaluate(model,True),
                example={k:round(100*v[-1]['p'],2) for k,v in samples.items()})
    dest.mkdir(parents=True,exist_ok=False)
    (dest/'results.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    (dest/'traces.json').write_text(json.dumps(samples),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='model'}))


if __name__=='__main__':
    main()
