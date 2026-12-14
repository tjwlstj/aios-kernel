"""Teacher uses guest-confirmed behaviour; signatures and inputs differ by split."""
from work import TASKS, check, recognized

def tasks(observations):
    splits={s:[] for s in ('train','gate','test')}
    for i, row in enumerate(TASKS):
        check(str(i) in observations['answers'],'missing program evidence')
        expr,ko,ko2,ko3,en=row
        prompts=[f"비어 있지 않은 정수 리스트 x의 {ko}. 파이썬 식 하나만.",
                 f"Python 한 줄 식만. 정수 목록 x에서 {ko2}.",
                 f"리스트 x의 {ko3}. 코드 블록 없이 Python 식만 써.",
                 f"Nonempty list x of ints. {en}. Return a Python expression only.",
                 f"Python 식만 답해. x는 정수 리스트. 원하는 결과는 {ko}.",
                 f"정수 리스트 x로 {ko2}. Python 표현식 하나.",
                 f"비어 있지 않은 정수 목록 x로 {ko3}. Python 식만 출력.",
                 f"정수 리스트 x가 있어. {ko2} 구하기. 파이썬 식만.",
                 f"Write only one Python expression for {en} of integer list x."]
        for j,prompt in enumerate(prompts):
            s='train' if j<6 else 'gate' if j==6 else 'test'
            splits[s].append(dict(id=f'code-{i}-{j}',prompt=prompt,target=expr,kind='code'))
    for j,(wanted,got,rc,error) in enumerate(observations['events']):
        label = ('OK' if wanted==got else 'WRONG') if rc==0 else ('SYNTAX' if error=='SyntaxError' else 'RUNTIME')
        prompt=f"실행 기록 판정. OK/WRONG/SYNTAX/RUNTIME 중 하나만. 기대={wanted} 실제={got} 상태={rc} 예외={error}"
        s='train' if j<30 else 'gate' if j<40 else 'test'
        splits[s].append(dict(id=f'event-{j}',prompt=prompt,target=label,kind='event'))
    all_rows=sum(splits.values(),[])
    check(len({r['id'] for r in all_rows})==len({r['prompt'] for r in all_rows})==len(all_rows),'duplicate task')
    return splits


def score(rows,answers):
    check(len(rows)==len(answers),'missing results')
    counts={'code':[0,0],'event':[0,0]}
    for r,text in zip(rows,answers):
        target=r['target']
        correct=recognized(text)==recognized(target) if r['kind']=='code' else text.strip()==target
        pair=counts[r['kind']]
        pair[0]+=int(correct)
        pair[1]+=1
    return counts


def gate(before,after):
    return all(after[k][0]>=before[k][0] and 4*after[k][0]>=3*after[k][1] for k in after) and any(
        after[k][0]>before[k][0] for k in after)
