"""Recheck unmodified inputs and decision counts. Does not train, boot or send requests."""
import argparse
import json
import math
import sys
from pathlib import Path
import vm
import transfer
import tasks
import audit
import lesson
import program
import work as w
from work import check,read,sha


def cross(rows,outputs):
    check(len(rows)==len(outputs),'prediction count')
    return dict(answers=outputs,trace=tasks.score(rows[:30],outputs[:30])['event'],
                retention=tasks.score(rows[30:],outputs[30:]))


def episode(fit,guest,out):
    parts,prior=lesson.lesson(fit,guest)
    sel=read(out/'selection.json')
    final={}
    changed={}
    check(sel['source']==sha(w.HERE/'lesson.py') and sel['parent']==prior['sha256']
          and sel['guest']==sha(guest/'result.json') and sel['train']==sha(out/'train.json')
          and read(out/'train.json')==parts['train'],'episode provenance')
    check(sel['sha']==sha(out/'candidate/adapter_model.safetensors') and sel['sha']!=prior['sha256']
          and len(sel['losses'])==80 and all(math.isfinite(x) for x in sel['losses']),'second adapter')
    for k in ('control','candidate'):
        check(sel[k]==cross(parts['gate'],sel[k]['answers']),'second gate')
        cold=read(out/(k+'-cold.json'))
        check(cold['source']==sha(w.HERE/'recheck.py') and cold['selection']==sha(out/'selection.json')
              and cold['digest']==sel['parent' if k=='control' else 'sha'] and cold['case']==k
              and cold['equal_tensors']==32,'isolated adapter lineage')
        check(cold['gate']==cold['repeat']==cross(parts['gate'],cold['gate']['answers']),'gate replay')
        changed[k]=[i for i,(a,b) in enumerate(zip(cold['gate']['answers'],sel[k]['answers'])) if a!=b]
        check(changed[k]==cold['diffs'],'drift')
        final['parent' if k=='control' else 'candidate']=cold['test']
    for k in ('parent','candidate'):
        check(final[k]==cross(parts['test'],final[k]['answers']),'second final')
    check(lesson.passes(sel['control'],sel['candidate']) is sel['approved'],'second decision')
    short=lambda row: {k:v for k,v in row.items() if k!='answers'}
    return dict(gate=[short(sel[k]) for k in ('control','candidate')],
                fresh=[short(final[k]) for k in ('parent','candidate')],gate_passed=sel['approved'],cold_diffs=changed,sha=sel['sha'])


def verify(folder):
    iso=folder/'baseline'
    base=read(iso/'verdict.json')
    check(base['outcome']=='PASS' and base['mode']=='smoke' and
          set(base['sha256'])=={'process.json','exchanges.json','launch.json','serial.log'} and
          all(sha(iso/name)==v for name,v in base['sha256'].items()),'baseline hashes')
    vm.fw.check_serial((iso/'serial.log').read_bytes())
    expected,_=vm.fw.check_inputs(vm.axis.IMAGE,vm.axis.ISO)
    check(read(iso/'launch.json')['sha256']==expected,'changed baseline')
    p=read(iso/'process.json')
    check(p['process_exit_code']==0 and p['host_killed'] is False and p['runner_error'] is None,'baseline exit')
    events=read(iso/'exchanges.json')
    check(tuple(e['command'] for e in events)==vm.fw.SMOKE,'baseline commands')
    state={}
    for e in events:
        vm.fw.smoke_answer(e['command'],e['response'],state)
    fit=folder/'fit01'
    audit.run(fit,folder/'probe64',folder/'guest64',True)
    program.main(fit,folder/'probe64',folder/'series-vm',True)
    cold=read(folder/'cold.json')
    check(cold==dict(source=sha(w.HERE/'reload.py'),heldout=sha(fit/'heldout.json'),
          candidate=sha(fit/'step70/adapter_model.safetensors'),records=34,
          base=True,loaded=True,restored=True),'cold check')
    for arm in ('probe64','transfer64'):
        q=folder/arm
        m=read(q/'metadata.json')
        rows=read(q/'results.json')
        check(m['outcome']=='PASS' and m['count']==len(rows) and sha(q/'results.json')==m['results_sha256'],'Q8 results')
        for label in ('base','adapter'):
            side=m['arms'][label]
            check(side['owner_stopped'] and side['exit_code'] is not None and
                  len(side['requests'])==len(rows) and side['command'][side['command'].index('--host')+1]=='127.0.0.1',
                  'endpoint')
            check(len(side['lora'])==int(label=='adapter'),'Q8 arms')
            for request,r in zip(side['requests'],rows):
                check(request['id']==r['id'] and request['request_sha256']==audit.inference.digest(
                    audit.inference.request_body(r['prompt'])) and
                    request['text_sha256']==audit.inference.digest(r[label].encode('utf8')),'Q8 reply')
    extra=transfer.evaluate(folder/'transfer64',folder/'probe64')
    print('transfer',extra)
    follow=episode(fit,folder/'guest64',folder/'fit02')
    print('episode 2',json.dumps(follow))
    print('inputs, guest programs, model checks and decision records OK')


if __name__=='__main__':
    verify(w.RUN)
