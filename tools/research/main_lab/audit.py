"""Reconstruct the recorded prompts and run a fresh guest on reviewed equivalents."""
import argparse
import json
import math
import sys
from pathlib import Path
import work as w
import vm
import tasks

sys.path.insert(0,str(w.ROOT/'hosted/linux'))
from aios_agent import inference
from aios_backend import MODEL_SHA
from aios_room.weight_model import FILES
from work import check, read, sha

# Out-of-domain canaries are excluded from training, gate, routing and checkpoint choice.
CANARIES=[
    ('Reply with only the word BLUE.', 'BLUE'),
    ('한 글자 A만 출력해.', 'A'),
    ('What is 7+8? Reply with only the number.', '15'),
    ('관측한 CPU 개수는 2개야. 개수만 숫자로 답해.', '2'),
    ('Given RAM=512 MiB. Return only the number in MiB.', '512'),
    ('Observed state is STOPPED. Repeat this state exactly.', 'STOPPED'),
    ('숫자 382만 그대로 적어 줘.', '382'),
    ('Return just the first word from: Room Cell Node', 'Room'),
]


def validation(fit):
    obs=w.verify(w.RUN/'collect',371,range(len(w.TASKS)))
    split=tasks.tasks(obs)
    sel=read(fit/'selection.json')
    check(sel['collect_sha']==sha(w.RUN/'collect/result.json') and sel['train_sha']==sha(fit/'train.json')
          and read(fit/'train.json')==split['train'], 'provenance')
    check(sel['base']==FILES and all(sha(w.BASE/n)==v for n,v in FILES.items()),'base')
    check(sel['prompt_sha']==sha(Path(inference.__file__)), 'request format')
    check(set(sel['sources'])=={'guest.py','fit.py','tasks.py','work.py'} and
          all(sha(w.HERE/n)==v for n,v in sel['sources'].items()),'training scripts')
    check(len(sel['losses'])==sel['steps'] and all(math.isfinite(loss) and loss>=0 for loss in sel['losses']),'loss')
    gate=split['gate']
    check(tasks.score(gate,sel['gate_answers'])==sel['baseline'],'base scores')
    check([v['step'] for v in sel['candidates']]==[sel['steps']//2,sel['steps']],'checkpoints')
    for c in sel['candidates']:
        check(c['gate']==tasks.score(gate,c['answers']) and
              c['accepted']==tasks.gate(sel['baseline'],c['gate']),'gate scores')
        path=fit/('step'+str(c['step']))
        check(sha(path/'adapter_model.safetensors')==c['sha256'] and
              sha(path/'adapter_config.json')==c['config_sha'],'adapter integrity')
    best=max(sel['candidates'],key=lambda r:(r['accepted'],sum(x[0] for x in r['gate'].values()),-r['step']))
    check(best['step']==sel['winner'] and best['accepted']==sel['qualified'],'selection')
    check(best['accepted'] is True, 'candidate did not qualify')
    sealed=read(fit/'heldout.json')
    check(sealed['selection']==sha(fit/'selection.json') and sealed['test']==split['test']
          and sealed['rollback'] and sealed['reload'],'heldout linkage')
    check(tasks.score(split['test'],sealed['base'])==sealed['base_score'] and
          tasks.score(split['test'],sealed['adapter'])==sealed['candidate_score'],'heldout scores')
    rows=[{'id':r['id'],'prompt':r['prompt']} for r in split['test']]
    check(rows==read(fit/'input.json'),'test prompts')
    rows.extend(dict(id='control-'+str(i),prompt=p) for i,(p,_) in enumerate(CANARIES))
    return rows,split['test'],best


def inspect(fit,q):
    rows,test,best=validation(fit)
    meta=read(q/'metadata.json')
    raw=read(q/'results.json')
    check(meta['outcome']=='PASS' and meta['count']==len(rows)==len(raw)
          and meta['results_sha256']==sha(q/'results.json'),'run')
    check(rows==[dict(id=r['id'],prompt=r['prompt']) for r in raw],'different inputs')
    pinned=w.ROOT/'build/room-model-20261128/models/blobs'/('sha256-'+MODEL_SHA)
    adapter=fit/('step'+str(best['step']))
    for p in (pinned, q/'main-lora.gguf',adapter/'adapter_model.safetensors',adapter/'adapter_config.json',
              w.HERE/'gguf_probe.py',Path(inference.__file__),fit/'extended.json'):
        check(meta['sha256'][str(p.resolve())]==sha(p),'source mismatch '+p.name)
    check(sha(pinned)==MODEL_SHA and read(fit/'extended.json')==rows,'q8 model')
    outputs={}
    for arm in ('base','adapter'):
        table=meta['arms'][arm]
        check(table['owner_stopped'] and table['exit_code'] is not None,'lifetime')
        check(len(table['requests'])==len(rows),'requests')
        if arm=='base':
            check(table['lora']==[],'base')
        else:
            check(len(table['lora'])==1 and table['lora'][0]['scale']==1 and
                  Path(table['lora'][0]['path']).resolve()==(q/'main-lora.gguf').resolve(),'candidate')
        for request,row in zip(table['requests'],raw):
            body=inference.request_body(row['prompt'])
            check(request['request_sha256']==inference.digest(body) and
                  request['text_sha256']==inference.digest(row[arm].encode()) and request['id']==row['id'],
                  'prediction linkage')
        scores=tasks.score(test,[r[arm] for r in raw[:len(test)]])
        scores['canary']=[sum(r[arm].strip()==target for r,(_,target) in zip(raw[len(test):],CANARIES)),
                          len(CANARIES)]
        outputs[arm]=scores
    return raw,test,outputs


def run(fit,q,out,verify_only):
    raw,test,scores=inspect(fit,q)
    selected={arm:[w.recognized(r[arm]) for r,t in zip(raw,test) if t['kind']=='code']
              for arm in ('base','adapter')}
    choices=sorted({idx for ids in selected.values() for idx in ids if idx is not None})
    check(choices,'nothing recognized')
    seed=8849
    if not verify_only:
        vm.run(out,w.source(seed,choices))
    record=w.verify(out,seed,choices)
    ref=w.expected(seed,range(len(w.TASKS)))
    for arm,ids in selected.items():
        counts=[0,0,0]
        for i,idx in enumerate(ids):
            counts[2]+=1
            if idx is not None:
                counts[1]+=1
                numbered=[t for t in test if t['kind']=='code'][i]
                correct_id=w.recognized(numbered['target'])
                counts[0]+=int(record['answers'][str(idx)]==ref[str(correct_id)])
        scores[arm]['guest_correct_recognized_total']=counts
    report=dict(scope='offline Q8 research, reviewed expression equivalence only',
                trials=scores,selected=selected,guest_seed=seed,checks_per_expression=len(w.inputs(seed)),
                reused_ids=choices,results=sha(q/'results.json'),serial=sha(out/'serial.log'),
                selection=sha(fit/'selection.json'),gguf=sha(q/'main-lora.gguf'),
                code_sha=sha(Path(__file__)))
    if verify_only:
        check(read(out/'grading.json')==report,'score replay')
    else:
        w.dump(out/'grading.json',report)
    print(json.dumps(scores))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['prepare','run','verify'])
    p.add_argument('fit',type=Path)
    p.add_argument('probe',type=Path,nargs='?')
    p.add_argument('guest',type=Path,nargs='?')
    a=p.parse_args()
    if a.action=='prepare':
        rows,_,best=validation(a.fit)
        w.dump(a.fit/'extended.json',rows)
        print('selection',best['step'],best['accepted'],len(rows))
    else:
        run(a.fit,a.probe,a.guest,a.action=='verify')
