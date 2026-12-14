"""Fresh-process diagnostics for episode two. Never changes its gate or its weights."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import json
from fit import torch, Tokenizer, Qwen3Config, Qwen3ForCausalLM, PeftModel, request_body, safe_open
import work as w
import lesson
from verify import cross


def run(case,dest):
    folder=w.RUN
    fit=folder/'fit01'
    out=folder/'fit02'
    parts,choice=lesson.lesson(fit,folder/'guest64')
    sel=w.read(out/'selection.json')
    path=(fit/('step'+str(choice['step']))) if case=='control' else out/'candidate'
    file=path/'adapter_model.safetensors'
    w.check(w.sha(file)==sel['parent' if case=='control' else 'sha'],'weights')
    torch.set_num_threads(4)
    tok=Tokenizer.from_file(str(w.BASE/'tokenizer.json'))
    cfg=Qwen3Config.from_json_file(str(w.BASE/'config.json'))
    base=Qwen3ForCausalLM.from_pretrained(str(w.BASE),config=cfg,dtype=torch.bfloat16,
                   local_files_only=True,use_safetensors=True,attn_implementation='sdpa').to('cuda').eval()
    net=PeftModel.from_pretrained(base,str(path),is_trainable=False,local_files_only=True).eval()
    from peft import get_peft_model_state_dict
    actual=get_peft_model_state_dict(net)
    with safe_open(file,framework='pt',device='cpu') as f:
        w.check(len(f.keys())==32 and set(f.keys())==set(actual),'state')
        for k in actual:
            w.check(torch.equal(actual[k].cpu(),f.get_tensor(k)) and torch.isfinite(actual[k]).all(),'tensor mismatch')
    eos,pad=cfg.eos_token_id,cfg.bos_token_id
    @torch.inference_mode()
    def evaluate(rows):
        result=[]
        for j in range(0,len(rows),6):
            seq=[tok.encode(json.loads(request_body(row['prompt']))['prompt'],add_special_tokens=False).ids
                 for row in rows[j:j+6]]
            n=max(map(len,seq))
            x=torch.tensor([[pad]*(n-len(s))+s for s in seq],device='cuda')
            gen=net.generate(input_ids=x,attention_mask=x.ne(pad).long(),eos_token_id=eos,pad_token_id=pad,
                      do_sample=False,max_new_tokens=24,use_cache=True)
            for sample in gen[:,n:].tolist():
                result.append(tok.decode(sample[:sample.index(eos)] if eos in sample else sample,skip_special_tokens=False))
        return cross(rows,result)
    gate=evaluate(parts['gate'])
    repeat=evaluate(parts['gate'])
    w.check(gate==repeat,'cold replay inconsistent')
    diffs=[i for i,(a,b) in enumerate(zip(gate['answers'],sel[case]['answers'])) if a!=b]
    test=evaluate(parts['test'])
    w.dump(dest,dict(case=case,digest=w.sha(file),source=w.sha(Path(__file__)),
               selection=w.sha(out/'selection.json'),equal_tensors=32,gate=gate,diffs=diffs,
               repeat=repeat,test=test))
    print(case,'gate',gate['trace'],'diffs',diffs,'test',test['trace'],test['retention'])


if __name__=='__main__':
    run(sys.argv[1],Path(sys.argv[2]))
