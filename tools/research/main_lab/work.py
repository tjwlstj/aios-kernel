"""Fixed workload catalogue, separate inputs and independently computed answers."""
import ast
import hashlib
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RUN = ROOT / 'build/main-research-20261214'
BASE = ROOT / 'build/chesi-weight-base-c1899de'
# Identities stay stable across train, gate and sealed evaluation.
TASKS = (
    ('sum(x)', '합계', '총합', '모두 더한 값', 'sum'),
    ('len(x)', '길이', '원소 수', '항목 개수', 'length'),
    ('min(x)', '최솟값', '최소', '가장 작은 수', 'minimum'),
    ('max(x)', '최댓값', '최대', '가장 큰 수', 'maximum'),
    ('sorted(x)', '오름차순 정렬', '오름차순 목록', '작은 수부터 정렬한 리스트', 'ascending sort'),
    ('x[::-1]', '역순', '순서 뒤집기', '뒤에서부터 읽은 목록', 'reverse order'),
    ('x[0]', '첫 원소', '첫 값', '맨 앞 항목', 'first element'),
    ('x[-1]', '마지막 원소', '끝 값', '맨 뒤 항목', 'last element'),
    ('len(set(x))', '고유값 개수', '중복 제거 후 개수', '서로 다른 원소의 수', 'distinct count'),
    ('max(x)-min(x)', '범위 폭', '최대 최소 차이', '가장 큰 값에서 가장 작은 값을 뺀 결과', 'range width'),
    ('x.count(0)', '0의 개수', '0의 빈도', '영이 몇 번 나오는지', 'zero count'),
    ('sorted(x,reverse=True)', '내림차순 정렬', '내림차순 목록', '큰 수부터 정렬한 리스트', 'descending sort'),
)


def check(ok,msg):
    if not ok:
        raise ValueError(msg)


def dump(path,obj):
    with path.open('x',encoding='utf8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def answers(x):
    # Host oracle uses no dynamic code.
    y = sorted(x)
    return [sum(x),len(x),y[0],y[-1],y,list(reversed(x)),x[0],x[-1],
            len(dict.fromkeys(x)),y[-1]-y[0],sum(n==0 for n in x),list(reversed(y))]


def inputs(seed):
    rng=random.Random(seed)
    return [[rng.randrange(-70,71), 0, 0, *[rng.randrange(-90,91) for _ in range(n)]]
            for n in range(2,10)] + [[seed], [0,0], [-1,-1,0,seed]]


def recognized(text):
    # No model text is run. Match a small expression AST and retrieve reviewed source.
    text=text.strip()
    if text.startswith('```') and text.endswith('```') and '\n' in text:
        text=text.split('\n',1)[1][:-3].strip()
    if text.startswith("return "):
        text=text[7:].strip()
    if not text or len(text)>100 or '\n' in text or '#' in text:
        return None
    try:
        tree=ast.dump(ast.parse(text,mode='eval'))
    except (SyntaxError,ValueError,RecursionError):
        return None
    return next((j for j,r in enumerate(TASKS) if ast.dump(ast.parse(r[0],mode='eval'))==tree),None)


def source(seed, selected):
    workload = {'seed':seed,'lists':inputs(seed),
                'ops':{str(i): TASKS[i][0] for i in sorted(set(selected))}}
    return (b'WORK = '+repr(workload).encode('ascii')+b'\n'+(HERE/'guest.py').read_bytes())


def expected(seed,selected):
    return {str(i):[answers(x)[i] for x in inputs(seed)] for i in sorted(set(selected))}


def verify(out,seed,ids):
    import vm
    check((out/'program.py').read_bytes()==source(seed,ids), 'program drift')
    r=vm.replay(out)
    check(r['seed']==seed and r['uid']==1000 and r['kernel']=='6.18.35-0-virt','guest')
    check(r['answers']==expected(seed,ids),'arithmetic')
    check(r['processes']==[['python',0,str(seed*seed+1)],['busybox',0,'AIOS'],
                           ['json',0,str(seed+7)]],'child results')
    check(r['observed_cpu_ns']>0 and min(r['rss'])>0,'observations')
    check(len(r['events'])==5*10, 'event count')
    for i,event in enumerate(r['events']):
        target,got,rc,err=event
        if i%5==0:
            ok=(rc==0 and got==target and err=='-')
        elif i%5==1:
            ok=(rc==0 and got!=target and err=='-')
        else:
            ok=(rc==1 and got is None and err==('SyntaxError','ZeroDivisionError','IndexError')[i%5-2])
        check(ok,'event class')
    return r


if __name__=='__main__':
    import vm
    ids=list(range(len(TASKS)))
    seed=371
    out=RUN/'collect'
    vm.run(out,source(seed,ids))
    r=verify(out,seed,ids)
    print(r['processes'],len(r['events']),len(r['answers']),r['observed_cpu_ns'])
