"""Compose a read-only integer-series CLI from reviewed Q8 decisions; no free-form code execution."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
import audit
import vm
from work import TASKS, check, dump, read, recognized, sha

FIELDS = {'count':1,'sum':0,'min':2,'max':3,'spread':9,'zeros':10,'distinct':8}
CASES = [[0,11,30,11,0,52,18], [-40,9,2,9], [0], [8,8,8], [], [True], [1.5], ['code']]
HEADER = '''"""AIOS series summary. Read a JSON integer array on stdin."""
import json
import sys


def summarize(x):
    if (type(x) is not list or not 1 <= len(x) <= 4096 or
            any(type(n) is not int or abs(n) > 10**12 for n in x)):
        raise ValueError("integer array expected")
    return {
'''
FOOTER = '''    }


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError("input size")
        print(json.dumps(summarize(json.loads(raw)), sort_keys=True))
    except (ValueError, RecursionError):
        print("Expected a nonempty JSON list of up to 4096 integers.", file=sys.stderr)
        sys.exit(2)
'''
DRIVER = '''
import json, subprocess, sys, os
from aios_resources.proc import ProcessReader
with open("summary.py","xb") as f:
    f.write(SOURCE)
with ProcessReader(os.getpid()) as reader:
    memory=[reader.sample()["rss_bytes_estimate"] for _ in range(4)]
tests=[]
for xs in CASES+[memory]:
    p=subprocess.run([sys.executable,"-IBS","summary.py"],input=json.dumps(xs),text=True,
                     capture_output=True,timeout=10)
    tests.append([p.returncode,p.stdout,p.stderr])
print("MAIN_LAB_JSON "+json.dumps(dict(uid=os.getuid(),tests=tests,rss=memory)),flush=True)
'''


def cli(rows):
    index={r['id']:r['adapter'] for r in rows}
    body=''
    for name,i in FIELDS.items():
        check(recognized(index[f'code-{i}-7'])==i,'unverified component '+name)
        body+=f'        "{name}": {TASKS[i][0]},\n'
    return (HEADER+body+FOOTER).encode('ascii')


def grade(x,out):
    rc,stdout,stderr=out
    if not x or not all(type(n) is int for n in x):
        check(rc==2 and stdout=='' and 'Expected a nonempty' in stderr,'invalid input not rejected')
        return
    y=sorted(x)
    wanted=dict(count=len(x),sum=sum(x),min=y[0],max=y[-1],spread=y[-1]-y[0],
                zeros=sum(n==0 for n in x),distinct=len(dict.fromkeys(x)))
    check(rc==0 and stderr=='' and json.loads(stdout)==wanted,'bad summary')


def main(fit,probe,out,verify):
    rows,_,_=audit.inspect(fit,probe)
    data=cli(rows)
    program=b'SOURCE='+repr(data).encode('ascii')+b'\nCASES='+repr(CASES).encode('ascii')+DRIVER.encode('ascii')
    if not verify:
        vm.run(out,program)
        with (out/'summary.py').open('xb') as f:
            f.write(data)
    check((out/'summary.py').read_bytes()==data and (out/'program.py').read_bytes()==program,'script changed')
    guest=vm.replay(out)
    check(guest['uid']==1000 and len(guest['tests'])==len(CASES)+1 and
          len(guest['rss'])==4 and all(type(n) is int and n>0 for n in guest['rss']),'guest')
    for x,result in zip(CASES+[guest['rss']],guest['tests']):
        grade(x,result)
        p=subprocess.run([sys.executable,'-IBS',str(out/'summary.py')],input=json.dumps(x),text=True,
                         timeout=10,capture_output=True)
        grade(x,(p.returncode,p.stdout,p.stderr))
    summary=dict(components=FIELDS,source=sha(out/'summary.py'),probe=sha(probe/'results.json'),
                 serial=sha(out/'serial.log'),synthetic=4,rejected=4,guest_rss=guest['rss'])
    if verify:
        check(read(out/'checks.json')==summary,'invalid scores')
    else:
        dump(out/'checks.json',summary)
    print(json.dumps(summary))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('fit',type=Path)
    p.add_argument('probe',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--verify',action='store_true')
    a=p.parse_args()
    main(a.fit,a.probe,a.out,a.verify)
