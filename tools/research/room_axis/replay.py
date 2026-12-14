"""Cross-check the local guest evidence, reproduce decisions, aggregate paired timings."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import bench
import run_vm as vm


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=vm.distinct)


def replay(path):
    c = bench.check
    verdict = read(path/"verdict.json")
    c(verdict["outcome"]=="PASS" and verdict["mode"]=="research-axis-direct-boot","not axis")
    required = ("launch.json","serial.log","exchanges.json","process.json","result.json")
    c(verdict["sha256"]=={n:vm.fw.digest(path/n) for n in required}, "evidence hashes")
    launch = read(path/"launch.json")
    c(launch["bench_sha256"]==vm.fw.digest(vm.BENCH) and
      launch["runner_sha256"]==vm.fw.digest(Path(vm.__file__)), "program changed")
    q = Path(launch["argv"][0])
    c(launch["qemu_sha256"] == vm.fw.digest(q), "QEMU changed")
    image = vm.IMAGE
    hashes, src = vm.fw.check_inputs(image,vm.ISO)
    c(hashes==launch["sha256"] and src==launch["source_sha256"], "base inputs")
    extra = vm.overlay((image/"initramfs.cpio.gz").read_bytes(),vm.BENCH.read_bytes(),
                       read(image/"framework.json")["init_sha256"])
    c(launch["initrd_sha256"]==hashlib.sha256(extra).hexdigest()==vm.fw.digest(path/"trial.initrd"),
      "overlay changed")
    expected = vm.fw.qemu_argv(q,image,None)
    expected[expected.index("-initrd")+1] = str(path.resolve()/"trial.initrd")
    expected[-1] = expected[-1].replace("rdinit=/init ", "rdinit=/axis-init ")
    c(launch["argv"]==expected, "boot args")
    process = read(path/"process.json")
    c(process["host_killed"] is False and process["runner_error"] is None and
      process["process_exit_code"]==0 and process["finished_ns"]>process["started_ns"],"shutdown")
    raw = (path/"serial.log").read_bytes()
    data = vm.result_from_serial(raw)
    events = read(path/"exchanges.json")
    c(tuple(x["command"] for x in events)==vm.fw.SMOKE,"smoke commands")
    state = {}
    serial = raw.replace(b"\r",b"").decode("utf8","replace")
    exchange = ""
    for event in events:
        vm.fw.smoke_answer(event["command"],event["response"],state)
        exchange += "aios> "+event["command"]+"\n"+"\n".join(event["response"])+"\n"
    c(exchange+vm.fw.EXIT+"\n" in serial and serial.count("aios> ")==len(vm.fw.SMOKE),"exchange log")
    c(data==read(path/"result.json"),"serial disagrees")
    bench.validate(data,guest=True)
    return data


def summary(samples):
    report = {}
    for scene in bench.SCENES:
        sets = [[r for r in sample["runs"] if r["scene"]==scene] for sample in samples]
        flat = sum(sets,[])
        for group in sets[1:]:
            for a,b in zip(group,sets[0]):
                bench.check(all(a["rows"][m][:4]==b["rows"][m][:4] for m in bench.MODES),"boot drift")
        avg = lambda a: round(median(a),2)
        fit = avg([r["train_ns"]/1e6 for r in flat])
        labels = list(map(sum,zip(*(r["labels"] for r in sets[0]))))
        out = report[scene] = dict(labels=labels, train_ms=fit, modes={},
              stress_missed=sum(r["interference"][1][1] for r in sets[0]))
        for mode in bench.MODES:
            base = [r["rows"][mode] for r in sets[0]]
            timed = [r["rows"][mode] for r in flat]
            fit_cost = mode in ("direct","index","zeta","wrong_map")
            cpu = [r[4]/1e6 for r in timed]
            out["modes"][mode] = dict(
                octets=sum(r[0] for r in base), miss=sum(r[1] for r in base), fp=sum(r[2] for r in base),
                cpu_ms=avg(cpu), cpu_range_ms=[round(min(cpu),2),round(max(cpu),2)],
                with_fit_ms=avg([v+(r["train_ns"]/1e6 if fit_cost else 0) for v,r in zip(cpu,flat)]),
                p50_us=avg([r[5]/1000 for r in timed]), p95_us=avg([r[6]/1000 for r in timed]))
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials",type=Path,nargs="+")
    args=parser.parse_args()
    trials=[p.resolve() for p in args.trials]
    bench.check(len(set(trials))==len(trials),"trial repeated")
    results = [replay(t) for t in trials]
    bench.check(len({vm.fw.digest(t/"serial.log") for t in trials})==len(trials),"duplicate logs")
    print(json.dumps(summary(results),indent=2))
