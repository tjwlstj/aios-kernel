"""Guest side only. WORK comes from work.source, with fixed host-reviewed expressions."""
import json
import os
import subprocess
import sys
from aios_resources.proc import ProcessReader

def run():
    seed=WORK["seed"]
    with ProcessReader(os.getpid()) as observer:
        start=observer.sample()
        # Compile the actual reviewed programs from files in ephemeral guest RAM.
        results={}
        for ident,expr in WORK["ops"].items():
            path="work"+ident+".py"
            with open(path,'x') as f:
                f.write("def solve(x):\n    return "+expr+"\n")
            ns={}
            with open(path) as f:
                exec(compile(f.read(),path,'exec'),ns)
            results[ident]=[ns["solve"](x) for x in WORK["lists"]]
        processes=[]
        with open("test_data.json","x") as f:
            json.dump({"counter":seed},f)
        children=[
            ("python",[sys.executable,"-IBS","-c","import sys; n=int(sys.argv[1]); print(n*n+1)",str(seed)],""),
            ("busybox",["/bin/busybox","tr","a-z","A-Z"],"aios"),
            ("json",[sys.executable,"-IBS","-c","import json; print(json.load(open('test_data.json'))['counter']+7)"],"")]
        for name,cmd,stdin in children:
            proc=subprocess.run(cmd,input=stdin, capture_output=True,timeout=20,text=True)
            if proc.stderr or proc.returncode:
                raise RuntimeError((name,proc.returncode,proc.stderr[:128]))
            processes.append([name,proc.returncode,proc.stdout.strip()])
        events=[]
        for j in range(10):
            n=seed+13*j
            for expr in ("n+3","n-2","n+","n//0","[n][2]"):
                try:
                    val=eval(compile(expr,'<arithmetic>','eval'),{'__builtins__':{}},{'n':n})
                    events.append([n+3,val,0,'-'])
                except (SyntaxError,ZeroDivisionError,IndexError) as err:
                    events.append([n+3,None,1,type(err).__name__])
        end=observer.sample()
    return dict(seed=seed,uid=os.getuid(),kernel=os.uname().release,answers=results,processes=processes,
        events=events,observed_cpu_ns=end["cpu_total_ns"]-start["cpu_total_ns"],
        rss=[start["rss_bytes_estimate"],end["rss_bytes_estimate"]])

if __name__=="__main__":
    print("MAIN_LAB_JSON "+json.dumps(run(),allow_nan=False,separators=(',',':')),flush=True)
