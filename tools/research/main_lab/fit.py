"""Train an isolated LoRA. Only the development gate selects a snapshot."""
import os
import sys
import json
import argparse
import time
import random
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import work as w
from tasks import tasks, score, gate
sys.path.insert(0,str(w.ROOT/'hosted/linux'))
from aios_agent.inference import request_body
from aios_room import weight_model as wm

os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
                  TOKENIZERS_PARALLELISM='false',HF_HUB_DISABLE_PROGRESS_BARS='1')
import torch
from transformers import Qwen3Config, Qwen3ForCausalLM
from peft import LoraConfig, PeftModel, get_peft_model
from tokenizers import Tokenizer
from safetensors import safe_open


def main(out,seed,steps):
    out.mkdir(exist_ok=False,parents=True)
    records=w.verify(w.RUN/'collect',371,range(len(w.TASKS)))
    split=tasks(records)
    for file,digest in wm.FILES.items():
        w.check(w.sha(w.BASE/file)==digest,'pinned base mismatch')
    w.check(torch.cuda.is_available() and torch.cuda.mem_get_info()[0]>2_700_000_000,'CUDA headroom')
    torch.manual_seed(seed)
    torch.set_num_threads(4)
    rng=random.Random(seed)
    tok=Tokenizer.from_file(str(w.BASE/'tokenizer.json'))
    cfg=Qwen3Config.from_json_file(str(w.BASE/'config.json'))
    raw=Qwen3ForCausalLM.from_pretrained(str(w.BASE),config=cfg,dtype=torch.bfloat16,
          local_files_only=True,use_safetensors=True,attn_implementation='sdpa').to('cuda').eval()
    raw.requires_grad_(False)
    eos=cfg.eos_token_id
    pad=cfg.bos_token_id
    raw.generation_config.do_sample=False
    raw.generation_config.pad_token_id=pad
    def encode(text):
        return tok.encode(text,add_special_tokens=False).ids
    def prompt(r):
        return encode(json.loads(request_body(r['prompt']))['prompt'])
    def teacher(row):
        prefix=prompt(row)
        answer=encode(row['target'])+[eos]
        return prefix+answer, len(prefix)
    @torch.inference_mode()
    def predict(net,rows):
        net.eval()
        texts=[]
        for start in range(0,len(rows),6):
            batch=[prompt(r) for r in rows[start:start+6]]
            width=max(map(len,batch))
            ids=torch.tensor([[pad]*(width-len(row))+row for row in batch],device='cuda')
            result=net.generate(input_ids=ids,attention_mask=(ids!=pad).long(),do_sample=False,
                       max_new_tokens=24,pad_token_id=pad,eos_token_id=eos,use_cache=True)
            for seq in result[:,width:].tolist():
                texts.append(tok.decode(seq[:seq.index(eos)] if eos in seq else seq,skip_special_tokens=False))
        return texts
    train=split['train']
    prepared=[teacher(r) for r in train]
    dev=split['gate']
    w.dump(out/'train.json',train)
    baseline=predict(raw,dev)
    dev0=score(dev,baseline)
    print('base gate',dev0,flush=True)
    settings=LoraConfig(r=8,lora_alpha=16,target_modules=['q_proj','v_proj'],
                        layers_to_transform=list(range(cfg.num_hidden_layers-8,cfg.num_hidden_layers)),
                        lora_dropout=0.0,bias='none',task_type='CAUSAL_LM')
    net=get_peft_model(raw,settings)
    params=[p for p in net.parameters() if p.requires_grad]
    w.check(len(params)==32 and all(p.dtype==torch.float32 for p in params),'unexpected LoRA')
    opt=torch.optim.AdamW(params,lr=0.00085,weight_decay=0.01)
    schedule=torch.optim.lr_scheduler.CosineAnnealingLR(opt,T_max=steps,eta_min=0.00005)
    data={'seed':seed,'base':wm.FILES,'collect_sha':w.sha(w.RUN/'collect/result.json'),
          'train_sha':w.sha(out/'train.json'),'numel':sum(p.numel() for p in params),
          'baseline':dev0,'gate_answers':baseline,'candidates':[],'steps':steps,
          'prompt_sha':w.sha(w.ROOT/'hosted/linux/aios_agent/inference.py'),
          'sources':{n:w.sha(w.HERE/n) for n in ('tasks.py','fit.py','guest.py','work.py')},
          'device':torch.cuda.get_device_name(),'torch':str(torch.__version__)}
    losses=[]
    indices=[]
    started=time.perf_counter()
    for step in range(1,steps+1):
        net.train()
        if len(indices)<5:
            order=list(range(len(train)))
            rng.shuffle(order)
            indices.extend(order)
        batch=[prepared[indices.pop(0)] for _ in range(5)]
        width=max(len(x) for x,_ in batch)
        ids=torch.tensor([x+[pad]*(width-len(x)) for x,_ in batch],device='cuda')
        h=raw.model(input_ids=ids,attention_mask=ids.ne(pad).long(),use_cache=False).last_hidden_state
        pos=[(i,t) for i,(row,prefix) in enumerate(batch) for t in range(prefix-1,len(row)-1)]
        i,t=torch.tensor(pos,device='cuda').T
        logits=raw.lm_head(h[i,t]).float()
        loss=torch.nn.functional.cross_entropy(logits,ids[i,t+1])
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params,1.0,error_if_nonfinite=True)
        opt.step()
        schedule.step()
        losses.append(float(loss.detach()))
        if step%20==0:
            print('step',step,'last20',round(sum(losses[-20:])/20,4),'seconds',
                  round(time.perf_counter()-started,1),flush=True)
        if step in (steps//2,steps):
            answers=predict(net,dev)
            devscore=score(dev,answers)
            place=out/('step'+str(step))
            net.save_pretrained(place,safe_serialization=True,save_embedding_layers=False)
            weights=place/'adapter_model.safetensors'
            with safe_open(weights,framework='pt',device='cpu') as f:
                w.check(len(f.keys())==32 and all(torch.isfinite(f.get_tensor(k)).all() for k in f.keys()),'weights')
            item=dict(step=step,gate=devscore,answers=answers,accepted=gate(dev0,devscore),
                     sha256=w.sha(weights),config_sha=w.sha(place/'adapter_config.json'))
            data['candidates'].append(item)
            print('gate',step,devscore,item['accepted'],flush=True)
    best=max(data['candidates'], key=lambda c:(c['accepted'],sum(x[0] for x in c['gate'].values()),-c['step']))
    data.update(winner=best['step'],qualified=best['accepted'],peak_bytes=torch.cuda.max_memory_allocated(),
                losses=losses,elapsed=time.perf_counter()-started)
    # Freeze the gate choice before opening the separate test set. Reload saved tensors.
    w.dump(out/'selection.json',data)
    net.unload()
    trained=PeftModel.from_pretrained(raw,str(out/('step'+str(best['step']))),is_trainable=False,
                                      local_files_only=True).eval()
    w.check(predict(trained,dev)==best['answers'],'reload behaviour changed')
    final=split['test']
    candidate=predict(trained,final)
    with trained.disable_adapter():
        control=predict(trained,final)
        w.check(predict(trained,dev)==baseline,'base rollback')
    result=dict(selection=w.sha(out/'selection.json'),test=final,base=control,adapter=candidate,
                base_score=score(final,control),candidate_score=score(final,candidate),
                reload=True,rollback=True)
    w.dump(out/'heldout.json',result)
    w.dump(out/'input.json',[dict(id=r['id'],prompt=r['prompt']) for r in final])
    print('heldout',result['base_score'],result['candidate_score'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--seed',type=int,default=61214)
    p.add_argument('--steps',type=int,default=140)
    args=p.parse_args()
    main(args.out.resolve(),args.seed,args.steps)
