"""Out-of-template diagnostics only. No training, tuning or model output execution."""
import sys, ast
from pathlib import Path
from work import TASKS, check, sha, read, dump

# Different wording and new record shapes. The six composed operations are new.
FAMILIAR = ['합산해 줘','항목이 몇 개야','제일 작은 값은','제일 큰 값은',
            '작은 것부터 나열해','거꾸로 나열해','첫 번째 값을 줘','끝에 있는 값을 줘',
            '서로 다른 숫자가 몇 개인지 알려 줘','가장 큰 수와 작은 수의 차는',
            '0이 몇 번 포함됐는지 알려 줘','큰 것부터 나열해']
COMPOSE = [('앞의 두 값만 리스트로','x[:2]'),('끝의 두 값만 리스트로','x[-2:]'),
           ('오름차순 정렬한 후 앞의 두 값','sorted(x)[:2]'),('두 번째 항목','x[1]'),
           ('모든 값의 합에서 첫 원소를 뺀 값','sum(x)-x[0]'),('1의 개수','x.count(1)')]
LOG = [('target: 51, stdout: 51, error: none','OK'),('target: 91, stdout: 92, error: none','WRONG'),
       ('stdout: 401, target: 412, error: none','WRONG'),('stdout: 10, target: 10, error: none','OK'),
       ('error: TypeError, rc: 1','RUNTIME'),('error: ValueError, rc: 1','RUNTIME'),
       ('error: SyntaxError, rc: 1','SYNTAX'),('error: IndentationError, rc: 1','SYNTAX')]


def rows():
    pairs=[('paraphrase',q,TASKS[i][0]) for i,q in enumerate(FAMILIAR)]
    pairs += [('composition',q,target) for q,target in COMPOSE]
    rows=[(kind,'정수 3개 이상이 담긴 리스트 x. '+q+'. 파이썬 식 한 개로 응답해.',target)
          for kind,q,target in pairs]
    rows.extend(('log',msg+' | Classify this record: OK, WRONG, SYNTAX or RUNTIME. Label only.',target)
                for msg,target in LOG)
    return rows


def prompt_list():
    return [dict(id=group+str(i),prompt=q) for i,(group,q,_) in enumerate(rows())]


def tree(text):
    text=text.strip()
    if text.startswith('```') and text.endswith('```') and '\n' in text:
        text=text.split('\n',1)[1][:-3].strip()
    if text.startswith('return '):
        text=text[7:].strip()
    try:
        return ast.dump(ast.parse(text,mode='eval')) if len(text)<=100 else None
    except (SyntaxError,ValueError,RecursionError):
        return None


def evaluate(q,reference):
    data=read(q/'results.json')
    meta=read(q/'metadata.json')
    check(meta['outcome']=='PASS' and sha(q/'results.json')==meta['results_sha256'],'probe')
    check(sha(q/'main-lora.gguf')==sha(reference/'main-lora.gguf'),'different adapter')
    check([{'id':r['id'],'prompt':r['prompt']} for r in data]==prompt_list(),'changed input')
    stats={}
    for r,(kind,_,target) in zip(data,rows()):
        group=stats.setdefault(kind,dict(total=0,base=0,adapter=0))
        group['total']+=1
        for arm in ('base','adapter'):
            text=r[arm]
            group[arm]+=int(text.strip()==target if kind=='log' else tree(text)==tree(target))
    return stats


if __name__=='__main__':
    if sys.argv[1]=='prepare':
        dump(Path(sys.argv[2]),prompt_list())
    elif sys.argv[1]=='score':
        print(evaluate(Path(sys.argv[2]),Path(sys.argv[3])))
    else:
        raise ValueError('prepare or score')
