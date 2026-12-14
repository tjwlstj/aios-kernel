"""Independent cold-load check. Run separately from fit.py."""
import os
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
from fit import torch, request_body, Tokenizer, Qwen3Config, Qwen3ForCausalLM, PeftModel
import work as w
import json
import audit


def cold(fit):
    _,test,best=audit.validation(fit)
    torch.set_num_threads(4)
    tok=Tokenizer.from_file(str(w.BASE/'tokenizer.json'))
    cfg=Qwen3Config.from_json_file(str(w.BASE/'config.json'))
    net=Qwen3ForCausalLM.from_pretrained(str(w.BASE),config=cfg,dtype=torch.bfloat16,
          local_files_only=True,use_safetensors=True,attn_implementation='sdpa').to('cuda').eval()
    eos=cfg.eos_token_id
    pad=cfg.bos_token_id
    @torch.inference_mode()
    def responses(model):
        out=[]
        for i in range(0,len(test),6):
            items=[tok.encode(json.loads(request_body(r['prompt']))['prompt'],add_special_tokens=False).ids
                   for r in test[i:i+6]]
            limit=max(map(len,items))
            inputs=torch.tensor([[pad]*(limit-len(x))+x for x in items],device='cuda')
            text=model.generate(input_ids=inputs,attention_mask=inputs.ne(pad).long(),do_sample=False,
                                max_new_tokens=24,pad_token_id=pad,eos_token_id=eos,use_cache=True)
            for ids in text[:,limit:].tolist():
                out.append(tok.decode(ids[:ids.index(eos)] if eos in ids else ids,skip_special_tokens=False))
        return out
    ref=w.read(fit/'heldout.json')
    w.check(responses(net)==ref['base'],'fresh base differs')
    active=PeftModel.from_pretrained(net,str(fit/('step'+str(best['step']))),
                                     is_trainable=False,local_files_only=True).eval()
    w.check(len(active.peft_config)==1,'multiple adapters')
    w.check(responses(active)==ref['adapter'],'fresh LoRA differs')
    with active.disable_adapter():
        w.check(responses(active)==ref['base'],'rollback differs')
    return dict(source=w.sha(Path(__file__)),heldout=w.sha(fit/'heldout.json'),candidate=best['sha256'],
                records=len(test),base=True,loaded=True,restored=True)


if __name__=='__main__':
    r=cold(Path(sys.argv[1]))
    w.dump(Path(sys.argv[2]),r)
    print(r)
