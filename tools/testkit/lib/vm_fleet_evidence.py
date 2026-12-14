"""Independently replay one two-guest SHA-256 failover and cancellation experiment."""

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from uuid import UUID

from .vm_worker_pxe import verify_pxe


MAC = {"a": "52:54:00:12:34:56", "b": "52:54:00:12:34:57"}
FILES = ("boot.ipxe", "vmlinuz", "initrd.gz")


def require(truth, message):
    if not truth:
        raise ValueError(message)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON field: " + key)
        result[key] = value
    return result


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique)


def _same(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def _positive(value):
    return type(value) is int and value > 0


def _uuid(value, version=None):
    parsed = UUID(value)
    return str(parsed) == value and (version is None or parsed.version == version)


def _qemu_fields(argument):
    # QEMU represents a literal comma in an option value with two consecutive commas.
    # A NUL cannot occur in a real argv element, so it can protect those pairs during splitting.
    require("\0" not in argument, "invalid NUL in QEMU argument")
    protected = argument.replace(",,", "\0")
    fields = [field.replace("\0", ",") for field in protected.split(",")]
    require(all("," not in field or field.startswith(("tftp=", "file=")) for field in fields),
            "unexpected escaped comma outside a QEMU path")
    return fields


def _check_guest(folder, side, events):
    worker = folder / ("worker-" + side)
    mac = MAC[side]
    argv = _json((worker / "launch.json").read_bytes())
    require(isinstance(argv, list) and all(isinstance(a, str) for a in argv), "invalid QEMU launch")
    fixed = ["-machine", "q35", "-accel", "tcg", "-cpu", "max", "-smp", "2", "-m", "512",
             "-display", "none", "-serial", "stdio", "-monitor", "none", "-no-reboot", "-boot", "strict=on"]
    tail = argv[1 + len(fixed):]
    require(argv[1:1 + len(fixed)] == fixed and len(tail) == 6 and tail[::2] == ["-netdev", "-device", "-object"],
            "unexpected QEMU disk, network, or boot configuration")
    net, device, capture = (_qemu_fields(argument) for argument in tail[1::2])
    require(net[0] == "user" and len(net) == 6 and set(net[1:]) >= {"restrict=on", "ipv6=off", "bootfile=boot.ipxe"}
            and any(n.startswith("tftp=") and n.replace("\\", "/").endswith("/worker-" + side + "/tftp") for n in net),
            "private TFTP boot network")
    ids = [n[3:] for n in net if n.startswith("id=")]
    require(len(ids) == 1 and set(device) == {"e1000", "netdev=" + ids[0], "mac=" + mac, "bootindex=1"}
            and len(device) == 4, "unexpected NIC or MAC")
    require(len(capture) == 4 and capture[0] == "filter-dump" and "netdev=" + ids[0] in capture and "id=wire" in capture
            and any(i.replace("\\", "/").endswith("/worker-" + side + "/network.pcap") for i in capture if i.startswith("file=")),
            "capture/console/boot configuration")
    proof = verify_pxe(worker / "network.pcap", FILES, guest_mac=mac)
    require(_same(proof, _json((worker / "pxe.json").read_bytes())), "PXE copy disagrees with raw capture")

    log = (worker / "serial.log").read_bytes()
    lines = log.splitlines()
    expected = [e["frame"] for e in events if e.get("worker") == side and e["event"] in ("ready", "worker-result", "stopped")]
    observed = [_json(line) for line in lines if line.startswith(b"{")]
    require(_same(observed, expected), "raw guest frame mismatch: " + side)
    require(any(re.match(rb"^\[\s*0\.0+\] Linux version ", ln) for ln in lines)
            and b"Kernel panic" not in log, "incomplete or panicked Linux guest")
    ready = observed[0]
    require(ready["type"] == "READY" and type(ready["v"]) is int and ready["v"] == 1
            and _uuid(ready["worker_id"]) and _uuid(ready["boot_id"], 4) and ready["worker_id"] != ready["boot_id"]
            and type(ready["uid"]) is int and ready["uid"] == 1000 and _positive(ready["pid"])
            and _positive(ready["cpu_count"]) and _positive(ready["mem_total_kib"]) and ready["capabilities"] == ["sha256"],
            "unexpected worker identity/credentials/capabilities")
    image = _json((worker / "image.json").read_bytes())
    require(image["worker_id"] == ready["worker_id"], "guest differs from provisioned image")
    for filename, field in (("vmlinuz", "kernel_sha256"), ("initrd.gz", "initramfs_sha256")):
        with (worker / "tftp" / filename).open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == image[field], "changed TFTP asset " + filename)
    shutdown = [i for i, ln in enumerate(lines) if ln == b"AIOS_VM_WORKER_POWEROFF"]
    power_down = [i for i, ln in enumerate(lines) if re.fullmatch(rb"\[\s*\d+\.\d+\] reboot: Power down", ln)]
    proc = _json((worker / "process.json").read_bytes())
    require(_positive(proc["pid"]) and proc["runner_error"] is None and type(proc["process_exit_code"]) is int,
            "missing VM process evidence")
    if side == "a":
        require(proc["host_killed"] is True and proc["process_exit_code"] != 0 and not shutdown and not power_down,
                "worker A lacks expected host-initiated loss")
    else:
        frame_end = max(i for i, ln in enumerate(lines) if ln.startswith(b"{"))
        require(proc["host_killed"] is False and proc["process_exit_code"] == 0 and len(shutdown) == len(power_down) == 1
                and frame_end < shutdown[0] < power_down[0], "worker B lacks orderly shutdown")
    return ready, proc, {"pcap_sha256": proof["pcap_sha256"], "serial_sha256": hashlib.sha256(log).hexdigest(),
                         "qemu_pid": proc["pid"], "boot_id": ready["boot_id"], "worker_id": ready["worker_id"]}


def _check_db(folder, jobs, answers, submitted, ready):
    states = _json((folder / "final-jobs.json").read_bytes())
    require(set(states) == set(submitted), "missing final job status")
    dbfile = folder / "master.sqlite"
    for suffix in ("-wal", "-journal"):
        sidecar = dbfile.with_name(dbfile.name + suffix)
        require(not sidecar.exists() or sidecar.stat().st_size == 0, "unsettled SQLite journal")
    db = sqlite3.connect(dbfile.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        require(db.execute("pragma integrity_check").fetchall() == [("ok",)]
                and not db.execute("pragma foreign_key_check").fetchall(), "SQLite integrity check")
        require(db.execute("pragma application_id").fetchone()[0] == 0x4149564D
                and db.execute("pragma user_version").fetchone()[0] == 1, "incorrect coordinator DB format")
        require({r[0] for r in db.execute("select worker_id from workers")} == {r["worker_id"] for r in ready.values()},
                "SQLite worker roster")
        boots = {row[0]: row[1:] for row in db.execute("select boot_id,worker_id,ready,online,assignments from boots")}
        require(set(boots) == {r["boot_id"] for r in ready.values()}, "SQLite boot roster")
        for side, record in ready.items():
            worker, saved_ready, online, assignments = boots[record["boot_id"]]
            require(worker == record["worker_id"] and _same(_json(saved_ready), record) and online == 0
                    and assignments == (1 if side == "a" else 3), "SQLite guest/assignment evidence")
        rows = db.execute("select job_id,payload,state,worker_id,boot_id,lease_id,digest,size_bytes from jobs order by sequence").fetchall()
        require(len(rows) == 3, "unexpected persisted jobs")
        for k, row in zip(sorted(submitted, key=lambda key: submitted[key]["seq"]), rows):
            frame, ans = jobs[k + "b"], answers[k + "b"]
            done = k != "z"
            state = "done" if done else "cancelled"
            digest = ans["sha256"] if done else None
            size = ans["size_bytes"] if done else None
            require(row == (frame["job_id"], frame["payload"], state, frame["worker_id"], frame["boot_id"],
                            frame["lease_id"], digest, size), "SQLite final assignment or result differs: " + k)
            expected = {key: frame[key] for key in ("worker_id","boot_id","job_id","lease_id")}
            expected.update(state=state, result={"sha256": digest, "size_bytes": size} if done else None)
            require(_same(states[k], expected), "final status differs from SQLite and guest result: " + k)
    finally:
        db.close()
    return states


def _check_masters(folder, events, ready, jobs, states, reopen, proc):
    targets = {s: {k: r[k] for k in ("worker_id","boot_id")} for s, r in ready.items()}
    expected = [[], []]
    run = 0
    def pair(op, arguments, value=None, error=None):
        reply = {"ok": False, "error": error} if error else {"ok": True, "value": value}
        expected[run].append(({"op": op, **arguments}, reply))

    for e in events:
        kind, frame, side = e["event"], e.get("frame"), e.get("worker")
        if kind == "ready":
            pair("register", {"ready": frame})
        elif kind in ("submitted", "resubmitted"):
            args = {"payload": e["payload"]}
            if e["name"] == "x":
                args["job_id"] = e["job_id"]
            pair("submit", args, e["job_id"])
            if kind == "resubmitted":
                pair("pending", targets["a"], jobs["xa"])
        elif kind == "assigned":
            pair("claim", targets[side], frame)
        elif kind == "master-reopened":
            run = 1
            for s, job in (("a", jobs["xa"]), ("b", jobs["yb"])):
                pair("pending", targets[s], job)
        elif kind == "accepted":
            pair("accept", {"frame": frame}, True)
        elif kind == "duplicate":
            pair("accept", {"frame": frame}, False)
        elif kind == "rejected":
            pair("accept", {"frame": frame}, error=e["reason"])
        elif kind == "offline":
            pair("offline", targets[side])
        elif kind == "cancelled":
            pair("cancel", {"job_id": e["job_id"]})
        elif kind == "stopped":
            for k in ("x", "y", "z"):
                pair("status", {"job_id": states[k]["job_id"]}, states[k])
    counts = []
    db_args = []
    for index, pid in enumerate((reopen["previous_pid"], reopen["pid"])):
        location = folder / ("master-" + str(index + 1))
        process = _json((location / "process.json").read_bytes())
        require(process["pid"] == pid and type(process["pid"]) is int and process["host_killed"] is (index == 0)
                and process["runner_error"] is None and type(process["process_exit_code"]) is int
                and (process["process_exit_code"] == 0) == (index == 1), "coordinator lifetime mismatch")
        argv = _json((location / "launch.json").read_bytes())
        require(isinstance(argv, list) and argv.count("--db") == 1 and argv.count("--worker-id") == 2
                and {argv[i+1] for i, flag in enumerate(argv) if flag == "--worker-id"} == {r["worker_id"] for r in ready.values()}
                and any(a.replace("\\", "/").endswith("/tools/hosted/vm_worker_master.py") for a in argv),
                "coordinator launch mismatch")
        db_arg = argv[argv.index("--db") + 1].replace("\\", "/")
        require(db_arg.endswith("/master.sqlite"), "wrong coordinator database")
        db_args.append(db_arg)
        messages = []
        for filename in ("requests.jsonl", "replies.jsonl"):
            messages.append([_json(ln) for ln in (location / filename).read_bytes().splitlines()])
        require(len(messages[0]) == len(messages[1]) and _same(list(zip(*messages)), expected[index]),
                "raw coordinator request/reply disagreement in master-" + str(index+1))
        counts.append(len(messages[0]))
    require(db_args[0] == db_args[1] and len({proc["a"]["pid"], proc["b"]["pid"], reopen["pid"], reopen["previous_pid"]}) == 4,
            "duplicate process identity or coordinator reopened another database")
    return counts


def _replay(folder):
    event_bytes = (folder / "events.jsonl").read_bytes()
    events = [_json(row) for row in event_bytes.splitlines()]
    require(all(type(e["seq"]) is int and e["seq"] == i for i, e in enumerate(events, 1)), "noncontiguous event sequence")
    claimed = set()

    def event(kind, **conditions):
        found = [e for e in events if e["event"] == kind and all(_same(e.get(k), v) for k, v in conditions.items())]
        require(len(found) == 1, "missing or ambiguous " + kind)
        claimed.add(found[0]["seq"])
        return found[0]

    ready, proc, vms = {}, {}, {}
    for side in MAC:
        ready[side], proc[side], vms[side] = _check_guest(folder, side, events)
    require(len({ready[s][k] for s in MAC for k in ("worker_id", "boot_id")}) == 4
            and proc["a"]["pid"] != proc["b"]["pid"], "guest/VM identities overlap")
    rdy = [event("ready", worker=s)["seq"] for s in MAC]
    submit = {k: event("submitted", name=k) for k in ("x", "y", "z")}
    require(len({s["job_id"] for s in submit.values()}) == 3, "job ID reuse")
    jobs, answers, assignments, result_events = {}, {}, {}, {}
    for name, side in (("x","a"), ("y","b"), ("x","b"), ("z","b")):
        sub = submit[name]
        issued = [e for e in events if e["event"] == "assigned" and e["worker"] == side
                  and e["frame"]["job_id"] == sub["job_id"]]
        require(len(issued) == 1, "missing or ambiguous assignment")
        row = event("assigned", worker=side, frame=issued[0]["frame"])
        job = row["frame"]
        target = {k: ready[side][k] for k in ("v", "worker_id", "boot_id")}
        payload = sub["payload"].encode("utf-8")
        require(_uuid(sub["job_id"], 4) and _uuid(job["lease_id"], 4)
                and _same(job, {**target, "type": "JOB", "job_id": sub["job_id"], "lease_id": job["lease_id"],
                                "payload": sub["payload"]}), "invalid lease/job/worker/payload")
        sol = {**target, "type": "RESULT", "job_id": sub["job_id"], "lease_id": job["lease_id"],
               "sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload), "replayed": False}
        result = event("worker-result", worker=side, frame=sol)
        require(max(rdy) < row["seq"] and sub["seq"] < row["seq"] < result["seq"], "job evidence order")
        key = name + side
        jobs[key], answers[key], assignments[key], result_events[key] = job, sol, row["seq"], result["seq"]
    require(len({j["lease_id"] for j in jobs.values()} | {s["job_id"] for s in submit.values()}) == 7,
            "lease reused or overlaps job identity")
    restart = event("master-reopened")
    require(_positive(restart["previous_pid"]) and _positive(restart["pid"]) and restart["pid"] != restart["previous_pid"],
            "coordinator process did not change")
    require(max(assignments["xa"], assignments["yb"]) < restart["seq"] < min(result_events["xa"], result_events["yb"]),
            "both unfinished leases must span coordinator restart")
    pending = restart["pending"]
    require(isinstance(pending, list) and len(pending) == 2
            and all(any(_same(entry, jobs[k]) for entry in pending) for k in ("xa", "yb")), "reopened leases differ")
    retry = event("resubmitted", name="x", job_id=submit["x"]["job_id"], payload=submit["x"]["payload"])
    require(restart["seq"] < retry["seq"] < min(result_events["xa"], result_events["yb"]), "submission retry did not span restart")
    accepted_y = event("accepted", worker="b", frame=answers["yb"])["seq"]
    lost = event("lost", worker="a")
    require(type(lost["exit_code"]) is int and lost["exit_code"] == proc["a"]["process_exit_code"], "unobserved process loss")
    stale = event("rejected", reason="stale-lease", frame=answers["xa"])["seq"]
    accepted_x = event("accepted", worker="b", frame=answers["xb"])["seq"]
    duplicate = event("duplicate", frame=answers["xb"])["seq"]
    require(result_events["yb"] < accepted_y < lost["seq"] and result_events["xa"] < lost["seq"]
            < event("offline", worker="a")["seq"] < assignments["xb"] < stale < accepted_x < duplicate
            and stale < result_events["xb"] < accepted_x, "loss/reassignment/late-result order")
    cancelled = event("cancelled", job_id=submit["z"]["job_id"])["seq"]
    late = event("rejected", reason="cancelled", frame=answers["zb"])["seq"]
    stop = {**{k: ready["b"][k] for k in ("v", "worker_id", "boot_id")}, "type":"STOPPED", "completed":3}
    stopped = event("stopped", worker="b", frame=stop)["seq"]
    require(duplicate < submit["z"]["seq"] and result_events["zb"] < cancelled < late < stopped < event("offline", worker="b")["seq"],
            "cancelled late result or orderly stop missing")
    require(len(claimed) == len(events), "unexpected or duplicate master event")
    states = _check_db(folder, jobs, answers, submit, ready)
    counts = _check_masters(folder, events, ready, jobs, states, restart, proc)
    return {"outcome": "PASS", "events_sha256": hashlib.sha256(event_bytes).hexdigest(), "event_count": len(events),
            "workers": vms, "coordinator_pids": [restart["previous_pid"], restart["pid"]],
            "master_request_reply_counts": counts, "committed_jobs": 2, "cancelled_jobs": 1,
            "distinct_leases": 4, "rejected_late_results": 2}


def verify_fleet(folder: Path) -> dict:
    try:
        return _replay(Path(folder))
    except (IndexError, KeyError, AttributeError, TypeError, OSError, sqlite3.Error) as exc:
        raise ValueError("missing or invalid fleet evidence: " + str(exc)) from exc
