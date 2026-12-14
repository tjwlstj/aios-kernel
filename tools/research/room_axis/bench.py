"""Diskless Room axis pilot. No state, inference service, or OS policy changes."""
import hashlib
import json
import os
import random
import struct
import sys
import time

# First 65 positive zeta ordinates, F(t) = u*(log u-1), u=t/(2*pi).
# Rescale F(first)..F(last) to 0..64000. These are logical ticks.
POS = (0,1114,1932,3202,3844,5113,6078,6803,8270,8844,9907,11096,12115,12646,
       14206,14938,15869,16835,18253,18822,19697,21143,21891,23004,23582,25137,
       26060,26584,27867,28956,30019,30785,31555,33299,33683,34801,35679,36866,
       38070,38810,39427,40973,41958,42681,43843,44452,46088,46881,47563,48544,
       49977,50686,52002,52440,53498,55063,55818,56458,57655,58602,59896,60750,
       61743,62169,64000)
GAPS = tuple(b-a for a,b in zip(POS, POS[1:])) * 2
WORDS = tuple(GAPS[i:i+4] for i in range(64))
KEYS = (17, 29, 3, 51, 12, 41, 59, 33)
ROUTE = {WORDS[k]: i for i,k in enumerate(KEYS)}
# Fixed 8-source namespace and four metrics per source. The header carries
# a generation, frame number and opt-out bit per source even in sparse modes.
HEADER = struct.Struct(">BHB")
LONG = struct.Struct(">4HBbBb")
SHORT = struct.Struct(">BBbBb")
GROUP = struct.Struct(">5B")
PAIRINGS = ((0,1,2,3), (0,2,1,3), (0,3,1,2))
MODES = ("full","high","careful","direct","group","wave","zeta","index","wrong_map","frozen")
AXES = ("wave","zeta","index","wrong_map","frozen")
SCENES = ("sparse","busy")
REPS, SIZE, TRAIN = 3, 128, 128


def check(cond, why):
    if not cond:
        raise ValueError(why)


def dataset(seed, count, busy=False):
    """4 channels = memory, CPU, IO, GPU. No labels on the wire."""
    rng = random.Random(seed)
    pick = rng.randrange
    frames = []
    for frame in range(count):
        rows = []
        for worker in range(8):
            x = [pick(0,41) for _ in range(4)]
            if pick(100) < (80 if busy else 13):
                i = pick(2)
                kind = pick(5)
                if kind < 3:
                    x[i], x[i+2] = pick(41,81), pick(41,81)
                elif kind == 3:
                    x[pick(4)] = pick(86,101)
                else:
                    x[pick(4)] = pick(42,81)
            rows.append(x)
        # Exact paired vs separated weak observations at the same levels.
        if frame % 8 < 2:
            rows[0] = [54,10,53 if frame % 8 == 0 else 10,10]
            rows[1] = [10,10,10 if frame % 8 == 0 else 53,10]
        # Assigned deterministic faults: absent, stale or contradictory.
        health = [(True, 1, False)] * 8
        if frame % 4 != 0:
            health[2+pick(6)] = ((False,1,False),(True,0,False),(True,1,True))[frame%4-1]
        frames.append((frame, rows, health))
    return frames


def oracle(frame):
    # Score from raw inputs, independently of learned topology or codec.
    _, rows, health = frame
    truth = []
    for (mem,cpu,io,gpu), status in zip(rows, health):
        if status != (True,1,False):
            truth.append(2)
        elif (mem>=45 and io>=45) or (cpu>=45 and gpu>=45) or max(mem,cpu,io,gpu)>=86:
            truth.append(1)
        else:
            truth.append(0)
    return bytes(truth)


def learn(frames):
    """Supervised local gates plus Hebbian co-activation on training data only.
    Retain just threshold bounds and three pair scores after every 16 frames.
    The simulated teacher labels individually relevant values, not just outcomes.
    """
    lower, upper = [0]*4, [101]*4
    weights = [0] * 3
    cuts = (65,)*4
    history = []
    for start in range(0,len(frames),16):
        for _, rows, health in frames[start:start+16]:
            for x,h in zip(rows,health):
                if h != (True,1,False):
                    continue
                for i,y in enumerate(x):
                    if y >= 45:
                        upper[i] = min(upper[i], y)
                    else:
                        lower[i] = max(lower[i], y)
                a,b,c,d = (int(y >= cuts[i]) for i,y in enumerate(x))
                weights[0] += a*b+c*d
                weights[1] += a*c+b*d
                weights[2] += a*d+b*c
        cuts = tuple((l+u+1)//2 for l,u in zip(lower,upper))
        order = PAIRINGS[max(range(3),key=weights.__getitem__)]
        history.append([list(cuts),list(weights),list(order)])
    return cuts, order, history


def transmit(frame, mode, cuts, order):
    seq, rows, health = frame
    packet = bytearray(HEADER.size)
    bad = 0
    for i, ((m,c,r,g), (present,generation,conflict)) in enumerate(zip(rows,health)):
        if not present or generation != 1 or conflict:
            bad |= 1 << i
            continue
        if mode == "full":
            packet.extend((m,c,r,g))
            continue
        x = (m if m>=cuts[0] else 0, c if c>=cuts[1] else 0,
             r if r>=cuts[2] else 0, g if g>=cuts[3] else 0)
        if not any(x):
            continue
        if mode == "group":
            packet.extend(GROUP.pack(i,*x))
        elif mode not in AXES:
            for j,v in enumerate(x):
                if v:
                    packet.extend((4*i+j, v))
        else:
            # Two pairs of orthogonal waveforms [1,1] and [1,-1].
            # Sum and difference superpose the two amplitudes without clipping.
            a,b,c,d = x[order[0]],x[order[1]],x[order[2]],x[order[3]]
            k = KEYS[i]
            if mode == "zeta":
                packet.extend(LONG.pack(*WORDS[k],a+b,a-b,c+d,c-d))
            elif mode == "wave":
                packet.extend(SHORT.pack(i,a+b,a-b,c+d,c-d))
            else:
                packet.extend(SHORT.pack(k,a+b,a-b,c+d,c-d))
    HEADER.pack_into(packet,0,1,seq,bad)
    return packet


def receive(packet, seq, mode):
    generation, number, bad = HEADER.unpack_from(packet)
    check(generation == 1 and number == seq, "stale frame")
    payload = memoryview(packet)[HEADER.size:]
    scores = bytearray(8)
    if mode == "group":
        seen = bad
        for i,m,c,r,g in GROUP.iter_unpack(payload):
            check(i<8 and not (seen >> i & 1), "group conflict")
            seen |= 1 << i
            check(max(m,c,r,g)<=100, "group invalid")
            scores[i] = int(max(m,c,r,g)>=86 or min(m,r)>=45 or min(c,g)>=45)
    elif mode in AXES:
        codec = LONG if mode == "zeta" else SHORT
        seen = bad
        for fields in codec.iter_unpack(payload):
            if mode == "wave":
                i = fields[0]
                check(i<8, "unknown wave source")
            elif mode == "zeta":
                i = ROUTE[fields[:4]]
            else:
                i = ROUTE[WORDS[fields[0]]]
            check(not (seen >> i & 1), "axis source conflict")
            seen |= 1 << i
            p,q,r,s = fields[-4:]
            # Recover max and pairwise minima directly on the shared line.
            u,v = abs(q),abs(s)
            check(p>=u and r>=v and p+u<=200 and r+v<=200 and
                  not ((p+u | r+v) & 1), "wave invalid")
            scores[i] = int(max(p+u,r+v)>=172 or p-u>=90 or r-v>=90)
    else:
        if mode == "full":
            check(len(payload) == 4*(8-bad.bit_count()), "dense length")
            values = payload
        else:
            values = bytearray(32)
            check(len(payload)%2==0, "sparse length")
            for j in range(0,len(payload),2):
                key = payload[j]
                check(key<32 and not values[key] and not (bad >> (key//4) & 1)
                      and 0 < payload[j+1] <= 100, "sparse source")
                values[key] = payload[j+1]
        j = 0
        for i in range(8):
            if bad >> i & 1 and mode == "full":
                continue
            m,c,r,g = values[j:j+4]
            j += 4
            scores[i] = int(max(m,c,r,g)>=86 or min(m,r)>=45 or min(c,g)>=45)
    for i in range(8):
        if bad >> i & 1:
            scores[i] = 2  # re-observe before deciding
    return scores


def policy(mode, cuts, order):
    if mode in ("group","wave"):
        cuts, order = (45,)*4, PAIRINGS[1]
    if mode in ("high","frozen"):
        cuts = (65,)*4
    if mode == "careful":
        cuts = (45,)*4
    if mode in ("wrong_map","frozen"):
        order = PAIRINGS[0]
    return cuts, order



def execute(mode, frames, cuts, order, timed):
    cuts, order = policy(mode, cuts, order)
    delays, sizes, picks = [], [], bytearray()
    before = time.process_time_ns()
    for frame in frames:
        if timed:
            t = time.perf_counter_ns()
        pkt = transmit(frame, mode, cuts, order)
        result = receive(pkt, frame[0], mode)
        if timed:
            delays.append(time.perf_counter_ns()-t)
        picks.extend(result)
        sizes.append(len(pkt))
    cpu = time.process_time_ns() - before
    return picks, sum(sizes), delays, cpu


def assess(picks, size, expected):
    check(len(picks)==len(expected) and all((a==2)==(b==2) for a,b in zip(picks,expected)),
          "review lost")
    return [size, sum(a==1 and b==0 for a,b in zip(expected,picks)),
            sum(a==0 and b==1 for a,b in zip(expected,picks)),
            hashlib.sha256(picks).hexdigest()[:24]]


def stress(train, frames, expected):
    # Calibration under an unrelated common load: memory and CPU now rise
    # together. The actual hazard criterion and held-out frames stay unchanged.
    shifted = []
    for step,rows,status in train:
        shifted.append((step, [[75,75,10,10] if (step+i)%3 else x
                               for i,x in enumerate(rows)], status))
    cuts, order, history = learn(shifted)
    picks, size, _, _ = execute("index",frames,cuts,order,False)
    return [history[-1],assess(picks,size,expected)]


def single(scene, rep, timed):
    frames = dataset(1000+100*scene+rep, SIZE, bool(scene))
    expected = b"".join(map(oracle, frames))
    train = dataset(9000+rep, TRAIN, True)
    start = time.process_time_ns()
    cuts, order, history = learn(train)
    fit = time.process_time_ns()-start
    rows = {}
    sequence = list(MODES)
    random.Random(1783+rep*29+scene).shuffle(sequence)
    for mode in sequence:
        execute(mode, frames[:8], cuts, order, False)
        p, size, delays, cpu = execute(mode, frames, cuts, order, timed)
        stats = assess(p, size, expected)
        if timed:
            delays.sort()
            stats += [cpu, delays[len(delays)//2], delays[(SIZE*95+99)//100-1]]
        rows[mode] = stats
    return dict(scene=SCENES[scene], rep=rep, train_ns=fit, history=history, order=sequence,
                interference=stress(train,frames,expected),
                labels=[expected.count(n) for n in range(3)], rows=rows)


def validate(data, guest):
    """Recompute synthetic inputs, predictions and bytes on the host, ignoring clock differences."""
    check(data["version"]==2 and data["guest"] is guest and len(data["runs"]) == 2*REPS, "shape")
    if guest:
        check(data["uid"]==1000 and data["kernel"]=="6.18.35-0-virt", "guest environment")
        check(data["cpu_ticks_ns"]>0 and min(data["rss_bytes"])>0, "process sample")
    for i,trial in enumerate(data["runs"]):
        ref = single(i//REPS,i%REPS,False)
        for k in ("scene","rep","history","order","labels","interference"):
            check(trial[k] == ref[k], k)
        check(type(trial["train_ns"]) is int and trial["train_ns"] >= int(guest), "training clock")
        check(set(trial["rows"])==set(MODES), "modes")
        for mode,row in trial["rows"].items():
            check(len(row)==7 and row[:4]==ref["rows"][mode], "wrong outcomes: "+mode)
            check(type(row[4]) is int and row[4] >= int(guest) and
                  all(type(t) is int and t>0 for t in row[5:]) and row[5]<=row[6], "time")
        check(trial["rows"]["full"][1:3] == trial["rows"]["careful"][1:3] == [0,0], "controls")
        check(len({trial["rows"][m][3] for m in ("direct","zeta","index")})==1,"codec disagreement")
        check(len({trial["rows"][m][3] for m in ("full","group","wave")})==1,"reference mismatch")


def main():
    guest = sys.platform=="linux" and os.path.isfile("/axis-init")
    reader = None
    if guest:
        from aios_resources.proc import ProcessReader
        reader = ProcessReader(os.getpid())
        before = reader.sample()
    data = {"version":2, "guest":guest, "python":sys.version.split()[0],
            "kernel":os.uname().release if guest else None,
            "uid":os.getuid() if guest else None, "runs":[]}
    for scene in range(2):
        for rep in range(REPS):
            data["runs"].append(single(scene, rep, True))
    if guest:
        after = reader.sample()
        reader.close()
        data.update(cpu_ticks_ns=after["cpu_total_ns"]-before["cpu_total_ns"],
                    rss_bytes=[r["rss_bytes_estimate"] for r in (before,after)])
    else:
        validate(data,guest=False)
    print("ROOM_AXIS_JSON "+json.dumps(data, separators=(",",":")), flush=True)


if __name__ == "__main__":
    main()
