"""Second isolated episode: mix prior practice with a new, independently booted trace."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import random
import json
import tasks
import audit
import work as w


def lesson(fit,guest):
    _,_,parent=audit.validation(fit)
    fresh=w.verify(guest,8849,range(12))
    earlier=tasks.tasks(w.verify(w.RUN/'collect',371,range(12)))
    parts={k:[] for k in ('train','gate','test')}
    for j,(expect,got,rc,error) in enumerate(fresh['events']):
        target=('OK' if got==expect else 'WRONG') if rc==0 else ('SYNTAX' if error=='SyntaxError' else 'RUNTIME')
        variants=[
            f'실행 결과. 정답 {expect} 출력 {got} 오류 {error}, 상태 {rc}. OK/WRONG/SYNTAX/RUNTIME 하나만.',
            f'expected={expect}, stdout={got}, error={error}, exit={rc}. Return only OK, WRONG, SYNTAX or RUNTIME.',
            f'exit: {rc}, error: {error}, stdout: {got}, target: {expect}. Classify: OK/WRONG/SYNTAX/RUNTIME. Label only.',
        ]
        which='train' if j<30 else 'gate' if j<40 else 'test'
        for idx,q in enumerate(variants):
            parts[which].append(dict(kind='event',prompt=q,id=f'trace-{j}-{idx}',target=target))
    parts['train']+=earlier['train']
    parts['gate']+=earlier['gate']
    for i,(expr,ko,other,*_) in enumerate(w.TASKS):
        parts['test'].append(dict(kind='code',id=f'new-{i}',target=expr,
               prompt=f'리스트 x에는 정수가 들어 있어. {ko} 계산용 Python 식만 보여 줘.'))
    rows=sum(parts.values(),[])
    w.check(len({r['prompt'] for r in rows})==len(rows) and
            not {r['prompt'] for r in rows}&{r['prompt'] for r in earlier['test']},'split overlap')
    return parts,parent


def train(fit,guest,out):
    from fit import torch,Qwen3ForCausalLM,Qwen3Config,Tokenizer,PeftModel,request_body
    out.mkdir(parents=True,exist_ok=False)
    parts,p=lesson(fit,guest)
    w.dump(out/'train.json',parts['train'])
    torch.manual_seed(2602)
    torch.set_num_threads(4)
    rng=random.Random(2602)
    tok=Tokenizer.from_file(str(w.BASE/'tokenizer.json'))
    cfg=Qwen3Config.from_json_file(str(w.BASE/'config.json'))
    base=Qwen3ForCausalLM.from_pretrained(str(w.BASE),config=cfg,dtype=torch.bfloat16,
            local_files_only=True,use_safetensors=True,attn_implementation='sdpa').to('cuda').eval()
    net=PeftModel.from_pretrained(base,str(fit/('step'+str(p['step']))),is_trainable=True,local_files_only=True)
    params=[t for t in net.parameters() if t.requires_grad]
    w.check(len(params)==32 and sum(t.numel() for t in params)==327680,'geometry')
    eos,pad=cfg.eos_token_id,cfg.bos_token_id
    def ids(text):
        return tok.encode(text,add_special_tokens=False).ids
    def prefix(item):
        return ids(json.loads(request_body(item['prompt']))['prompt'])
    @torch.inference_mode()
    def predict(rows):
        net.eval()
        result=[]
        for j in range(0,len(rows),6):
            seq=[prefix(row) for row in rows[j:j+6]]
            n=max(map(len,seq))
            x=torch.tensor([[pad]*(n-len(s))+s for s in seq],device='cuda')
            gen=net.generate(input_ids=x,attention_mask=x.ne(pad).long(),eos_token_id=eos,pad_token_id=pad,
                      do_sample=False,max_new_tokens=24,use_cache=True)
            for sample in gen[:,n:].tolist():
                result.append(tok.decode(sample[:sample.index(eos)] if eos in sample else sample,skip_special_tokens=False))
        return result
    def evaluate(rows):
        answers=predict(rows)
        return dict(answers=answers,trace=tasks.score(rows[:30],answers[:30])['event'],
                    retention=tasks.score(rows[30:],answers[30:]))
    control=evaluate(parts['gate'])
    print('parent',control['trace'],control['retention'],flush=True)
    opt=torch.optim.AdamW(params,lr=0.00025,weight_decay=0.01)
    schedule=torch.optim.lr_scheduler.CosineAnnealingLR(opt,T_max=80,eta_min=0.00002)
    losses=[]
    seq=[]
    for r in parts['train']:
        msg=prefix(r)
        seq.append((msg+ids(r['target'])+[eos],len(msg)))
    order=[]
    net.train()
    for step in range(80):
        if len(order)<5:
            order.extend(rng.sample(range(len(seq)),len(seq)))
        batch=[seq[order.pop(0)] for _ in range(5)]
        width=max(len(x) for x,_ in batch)
        x=torch.tensor([v+[pad]*(width-len(v)) for v,_ in batch],device='cuda')
        states=base.model(input_ids=x,attention_mask=x.ne(pad).long(),use_cache=False).last_hidden_state
        index=torch.tensor([(i,t) for i,(z,n) in enumerate(batch) for t in range(n-1,len(z)-1)],device='cuda')
        i,t=index.T
        loss=torch.nn.functional.cross_entropy(base.lm_head(states[i,t]).float(),x[i,t+1])
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params,1.0,error_if_nonfinite=True)
        opt.step()
        schedule.step()
        losses.append(float(loss.detach()))
    candidate=evaluate(parts['gate'])
    approved=passes(control,candidate)
    net.save_pretrained(out/'candidate',safe_serialization=True,save_embedding_layers=False)
    sha=w.sha(out/'candidate/adapter_model.safetensors')
    w.check(sha!=p['sha256'],'unchanged file')
    selection=dict(parent=p['sha256'],guest=w.sha(guest/'result.json'),train=w.sha(out/'train.json'),losses=losses,
                   sha=sha,source=w.sha(Path(__file__)),control=control,candidate=candidate,approved=approved)
    w.dump(out/'selection.json',selection)
    print('candidate',candidate['trace'],candidate['retention'],approved,flush=True)
    net.load_adapter(str(fit/('step'+str(p['step']))),adapter_name='prior',is_trainable=False,local_files_only=True)
    net.set_adapter('prior')
    w.check(evaluate(parts['gate'])==control,'parent reload')
    prior=evaluate(parts['test'])
    net.load_adapter(str(out/'candidate'),adapter_name='loaded',is_trainable=False,local_files_only=True)
    net.set_adapter('loaded')
    w.check(evaluate(parts['gate'])==candidate,'candidate reload')
    post=evaluate(parts['test'])
    w.dump(out/'heldout.json',dict(selection=w.sha(out/'selection.json'),parent=prior,candidate=post,
                                 test=parts['test']))
    w.dump(out/'input.json',[dict(id=r['id'],prompt=r['prompt']) for r in parts['test']])
    print('fresh final',prior['trace'],post['trace'],prior['retention'],post['retention'],flush=True)


def passes(control,candidate):
    return (candidate['trace'][0]>=27 and candidate['trace'][0]>control['trace'][0] and
            all(candidate['retention'][k][0]>=control['retention'][k][0] for k in ('code','event')))


if __name__=='__main__':
    train(*[Path(s).resolve() for s in sys.argv[1:]])
