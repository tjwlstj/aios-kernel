"""Read-only independent replay of the short-pause and link-down worker experiments."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from .vm_fleet_evidence import _json, _positive, _qemu_fields, _same, _uuid, require
from .vm_worker_pxe import verify_pxe
from .vm_worker_wire import inspect_worker_wire


FILES = ("boot.ipxe", "vmlinuz", "initrd.gz")
MACS = ("52:54:00:12:34:56", "52:54:00:12:34:57")
TARGET = ("worker_id", "boot_id", "job_id", "lease_id")


def _read(path):
    return _json(path.read_bytes())


def _rows(path):
    return [_json(line) for line in path.read_bytes().splitlines()]


def _qmp(rows, pause):
    require(rows and rows[0]["direction"] == "qemu" and "QMP" in rows[0]["message"], "missing QMP greeting")
    commands, events = [], {}
    outstanding = None
    last = 0
    for i, row in enumerate(rows):
        at, direction, message = row["monotonic_ns"], row["direction"], row["message"]
        require(_positive(at) and at >= last, "QMP clock regressed")
        last = at
        if i == 0:
            continue
        if direction == "host":
            require(outstanding is None and type(message["id"]) is int and message["id"] == len(commands) + 1,
                    "ambiguous QMP request")
            outstanding = (message, at)
        elif direction == "qemu" and "event" in message:
            if message["event"] in ("STOP", "RESUME"):
                event = message["event"]
                require(event not in events and outstanding is not None and outstanding[0]["execute"] in
                        (("stop", "query-status") if event == "STOP" else ("cont", "query-status")),
                        "uncorrelated QMP " + event)
                events[event] = at
        else:
            require(direction == "qemu" and outstanding is not None and type(message.get("id")) is int
                    and message["id"] == outstanding[0]["id"] and set(message) == {"return", "id"}, "invalid QMP reply")
            commands.append((*outstanding, message["return"], at))
            outstanding = None
    sequence = ["qmp_capabilities", "query-status"] + (
        ["stop", "query-status", "cont", "query-status"] if pause else ["set_link", "query-status"])
    require(outstanding is None and [r[0]["execute"] for r in commands] == sequence, "QMP command sequence")
    for i, (command, _, response, _) in enumerate(commands):
        kind = command["execute"]
        args = {"name": "aiosnic", "up": False} if kind == "set_link" else {}
        require(_same(command.get("arguments", {}), args), "unexpected QMP arguments")
        if kind == "query-status":
            paused = pause and i == 3
            require(response.get("status") == ("paused" if paused else "running")
                    and response.get("running") is (not paused), "incorrect QMP status")
        else:
            require(response == {}, "incorrect QMP action acknowledgement")
    if pause:
        require(set(events) == {"STOP", "RESUME"} and
                commands[2][1] <= events["STOP"] <= commands[3][3] <= commands[4][1]
                <= events["RESUME"] <= commands[5][3], "pause/resume event timing")
        return {"pause_ns": events["STOP"], "resume_ns": events["RESUME"],
                "pause_seconds": (events["RESUME"] - events["STOP"]) / 1e9}
    require(not events, "NIC loss also stopped the CPU")
    return {"link_down_ack_ns": commands[2][3], "running_query_ns": commands[3][3]}


def _health(history, wire, disposition, qmp):
    expected = [("listening","listener-ready"), ("ready","first-heartbeat")]
    if disposition != "survivor":
        expected.append(("suspect","heartbeat-delayed"))
    if disposition == "recover":
        expected.append(("ready","heartbeat-recovered"))
    expected.append(("lost","heartbeat-timeout") if disposition == "lost" else ("stopped","guest-stopped"))
    require([(h["state"],h["reason"]) for h in history] == expected, "incorrect terminal or intermediate health history")
    ready, total = wire["ready"], len(wire["heartbeats"])
    previous_seq, previous_time, previous_beat = 0, 0, None
    summary = {}
    for index, h in enumerate(history):
        at, beat, seq = h["monotonic_ns"], h["last_heartbeat_ns"], h["last_seq"]
        require(_positive(at) and at >= previous_time and type(seq) is int and previous_seq <= seq <= total
                and h["worker_id"] == ready["worker_id"] and h["boot_id"] == (ready["boot_id"] if index else None),
                "health timeline/identity mismatch")
        if index == 0:
            require(beat is None and seq == 0, "heartbeat before HELLO")
        else:
            require(_positive(beat) and beat <= at and 1 <= seq <= total, "missing heartbeat reception time")
            if previous_beat is not None:
                require((seq == previous_seq and beat == previous_beat) or (seq > previous_seq and beat >= previous_beat),
                        "heartbeat time/sequence changed inconsistently")
        if index == 1:
            require(seq == 1 and beat >= history[0]["monotonic_ns"], "first heartbeat sequence/time")
            summary["first_heartbeat_ns"] = beat
        if h["state"] == "suspect":
            require(2e9 <= at - beat < 6e9, "suspect outside heartbeat deadline")
            summary.update(suspect_ns=at, suspect_after_last_heartbeat_s=(at-beat)/1e9)
            if disposition == "recover":
                require(qmp["pause_ns"] <= at <= qmp["resume_ns"], "suspect outside QMP pause")
            else:
                require(qmp["link_down_ack_ns"] <= at, "suspect precedes disconnected NIC")
        if h["reason"] == "heartbeat-recovered":
            require(seq > previous_seq and qmp["resume_ns"] <= at and beat >= qmp["resume_ns"], "recovery before QMP resume")
            summary.update(recovered_ns=at, recovery_after_resume_s=(at-qmp["resume_ns"])/1e9,
                           observed_heartbeat_gap_s=(beat-previous_beat)/1e9)
        if h["state"] == "lost":
            require(seq == previous_seq and at-beat >= 6e9 and qmp["running_query_ns"] <= at, "premature loss decision")
            summary.update(lost_ns=at, lost_after_last_heartbeat_s=(at-beat)/1e9)
        previous_seq, previous_time, previous_beat = seq, at, beat
    require(previous_seq == total, "wire and health terminal heartbeat differ")
    return {**summary, "terminal": history[-1]["state"], "terminal_ns": history[-1]["monotonic_ns"],
            "heartbeats": total}


def _guest(folder, slot, disposition, qmp):
    mac = MACS[slot-1]
    lost = disposition == "lost"
    argv = _read(folder / "launch.json")
    started, proc = _read(folder / "started.json"), _read(folder / "process.json")
    require(_same(started["argv"], argv) and _positive(proc["pid"]) and started["pid"] == proc["pid"]
            and type(proc["process_exit_code"]) is int and (proc["process_exit_code"] != 0) is lost
            and proc["host_killed"] is lost and proc["runner_error"] is None, "unexpected QEMU lifetime")
    fixed = ["-machine","q35","-accel","tcg","-cpu","max","-smp","2","-m","512","-display","none","-serial","stdio",
             "-monitor","none","-no-reboot","-boot","strict=on"]
    tail = argv[1+len(fixed):]
    require(argv[1:1+len(fixed)] == fixed and tail[::2] == ["-netdev","-device","-object"] + (["-qmp"] if slot == 2 else [])
            and len(tail) == (8 if slot == 2 else 6), "unexpected QEMU boot/disk/control path")
    net, nic, capture = [_qemu_fields(a) for a in tail[1:6:2]]
    require(len(net) == 7 and set(net) >= {"user","id=lab","restrict=on","ipv6=off","bootfile=boot.ipxe"}
            and any(n.startswith("tftp=") and n.replace("\\","/").endswith("/worker-"+str(slot)+"/tftp") for n in net)
            and any(re.fullmatch(r"guestfwd=tcp:10\.0\.2\.100:4100-tcp:127\.0\.0\.1:\d+", n) for n in net)
            and set(nic) == {"e1000","netdev=lab","mac="+mac,"bootindex=1","id=aiosnic"} and len(nic) == 5
            and set(capture) >= {"filter-dump","id=wire","netdev=lab"} and len(capture) == 4
            and any(n.startswith("file=") and n.replace("\\","/").endswith("/worker-"+str(slot)+"/network.pcap") for n in capture),
            "unexpected network, virtual endpoint or capture")
    if slot == 2:
        require(re.fullmatch(r"tcp:127\.0\.0\.1:\d+,server=off", tail[-1]), "QMP not local")
    proof = verify_pxe(folder/"network.pcap", FILES, guest_mac=mac)
    wire = inspect_worker_wire(folder/"network.pcap", mac, allow_loss=lost)
    require(_same(proof, _read(folder/"pxe.json")) and _same(wire, _read(folder/"wire.json"))
            and proof["pcap_sha256"] == wire["pcap_sha256"], "saved evidence differs from raw PCAP")
    image = _read(folder/"image.json")
    require(image["profile"] == "network" and image["worker_id"] == wire["ready"]["worker_id"] == started["worker_id"]
            and wire["ready"]["cpu_count"] == 2 and 0 < wire["ready"]["mem_total_kib"] <= 512 * 1024,
            "guest differs from image or virtual hardware")
    for file, key in (("vmlinuz","kernel_sha256"),("initrd.gz","initramfs_sha256")):
        with (folder/"tftp"/file).open("rb") as stream:
            require(hashlib.file_digest(stream,"sha256").hexdigest() == image[key], "TFTP asset mismatch")
    nonce = wire["hello"]["session"].encode()
    script = (folder/"tftp/boot.ipxe").read_bytes()
    boot_args = b"initrd=initrd.gz console=ttyS0,115200n8 rdinit=/init panic=-1 loglevel=7 aios_session=" + nonce
    require(script.splitlines() == [b"#!ipxe", b"kernel tftp://10.0.2.2/vmlinuz " + boot_args + b" || exit",
            b"initrd tftp://10.0.2.2/initrd.gz || exit", b"boot"], "HELLO nonce or script differs from boot input")
    serial = (folder/"serial.log").read_bytes().splitlines()
    kernel_args = [ln.split(b"Kernel command line: ", 1)[1] for ln in serial
                   if re.match(rb"^\[\s*\d+\.\d+\] Kernel command line: ", ln)]
    require(kernel_args == [boot_args], "HELLO nonce differs from booted Linux command line")
    powers = [i for i, line in enumerate(serial) if re.fullmatch(rb"\[\s*\d+\.\d+\] reboot: Power down",line)]
    markers = [i for i, line in enumerate(serial) if line == b"AIOS_VM_WORKER_POWEROFF"]
    warnings = [i for i, line in enumerate(serial) if b"WSAEventSelect" in line]
    require(any(re.match(rb"^\[\s*0\.0+\] Linux version ",line) for line in serial)
            and not any(b"Kernel panic" in line for line in serial), "uncertain Linux boot")
    if lost:
        require(not powers and not markers and wire["stopped"] is None, "reported loss after normal shutdown")
    else:
        require(len(powers) == len(markers) == 1 and markers[0] < powers[0] and wire["stopped"] is not None,
                "application/OS shutdown disagreement")
    history = _read(folder/"health.json")
    h = _health(history, wire, disposition, qmp)
    require(_same(history, _rows(folder/"health.jsonl")), "live health observations differ from final snapshot")
    return wire, {**h, "pid":proc["pid"], "exit_code":proc["process_exit_code"], "pcap_sha256":wire["pcap_sha256"],
                  "worker_id":wire["ready"]["worker_id"],"boot_id":wire["ready"]["boot_id"],
                  "session":wire["hello"]["session"],"jobs_on_wire":len(wire["jobs"]),"results_on_wire":len(wire["results"]),
                  "wsa_warning_lines":[i+1 for i in warnings],
                  "wsa_warnings_after_powerdown":sum(bool(powers) and i > powers[0] for i in warnings)}


def _scenario(folder, pause):
    run = folder / "run"
    qmp = _qmp(_rows(folder/"qmp.jsonl"), pause)
    inputs = _rows(folder/"input.jsonl")
    require(len(inputs) == 4 and all(set(r) == {"job_id","payload"} and _uuid(r["job_id"],4)
            and isinstance(r["payload"],str) for r in inputs), "invalid experiment inputs")
    payloads = {r["job_id"]:r["payload"] for r in inputs}
    require(len(payloads) == 4, "duplicate input job")
    vms, wires = [], []
    for slot, disposition in enumerate(("survivor", "recover" if pause else "lost"),1):
        wire, vm = _guest(run/"boot-1"/("worker-"+str(slot)),slot,disposition,qmp)
        vms.append(vm)
        wires.append(wire)
    require(all(len({w[k] for w in vms}) == 2 for k in ("pid","worker_id","boot_id","session")), "duplicate VM identity")
    affected_at = qmp["pause_ns"] if pause else qmp["link_down_ack_ns"]
    fault_end = qmp["resume_ns"] if pause else vms[1]["lost_ns"]
    require(vms[0]["first_heartbeat_ns"] <= affected_at <= fault_end <= vms[0]["terminal_ns"]
            and vms[0]["heartbeats"] > 1, "survivor did not span the controlled fault")
    report = _read(run/"results.json")
    require(report["transport"] == "tcp" and type(report["vm_boots"]) is int and report["vm_boots"] == 2
            and report["cache_hit"] is False and not report["errors"]
            and _same(report["workers"], [w["ready"] for w in wires])
            and _same(report["worker_ids"], [w["worker_id"] for w in vms]), "run/VM observations differ")
    events = _rows(run/"events.jsonl")
    event_times = [e["time_ns"] for e in events]
    require(all(_positive(t) for t in event_times) and event_times == sorted(event_times), "host event chronology")
    for e in events:
        require(e["event"] in ("ready","assigned","sent","lost") and type(e["slot"]) is int and e["slot"] in (1,2),
                "unknown host event")
        vm = vms[e["slot"]-1]
        require(all(e[k] == vm[k] for k in ("pid","worker_id","boot_id")), "event does not belong to guest")
    require([(e["event"], e["slot"]) for e in events[:2]] == [("ready",1),("ready",2)]
            and sum(e["event"]=="ready" for e in events)==2, "missing or duplicate ready")
    assigned = [e for e in events if e["event"]=="assigned"]
    require(len(assigned)==(4 if pause else 5) and len({e["lease_id"] for e in assigned})==len(assigned)
            and all(_uuid(e["lease_id"],4) and e["job_id"] in payloads for e in assigned), "assignment accounting")
    for slot, wire in enumerate(wires,1):
        scheduled = [e for e in assigned if e["slot"]==slot]
        sent = [e for e in events if e["slot"]==slot and e["event"]=="sent"]
        ordered = [{k:e[k] for k in TARGET} for e in scheduled]
        require([{k:e[k] for k in TARGET} for e in sent] == ordered
                and all(events.index(a)<events.index(b) for a,b in zip(scheduled,sent)), "send and assignment chronology")
        expected = [{**e,"v":1,"type":"JOB","payload":payloads[e["job_id"]]} for e in ordered]
        observed = wire["jobs"]
        require(_same(observed, expected[:len(observed)] if slot==2 and not pause else expected), "wire dispatch mismatch")
    losses = [e for e in events if e["event"]=="lost"]
    target = next(e for e in assigned if e["slot"]==2)
    require(len(losses)==(0 if pause else 1) and len(report["losses"])==len(losses),"loss accounting")
    if not pause:
        loss = losses[0]
        require(loss["slot"]==2 and loss["qemu_alive_at_retirement"] is True and loss["exit_code"] is None
                and loss["reason"]=="heartbeat-timeout" and all(loss[k]==target[k] for k in TARGET)
                and _same(report["losses"][0],{k:v for k,v in loss.items() if k not in ("event","time_ns")}),
                "retirement/active lease mismatch")
        retry = [e for e in assigned if e["job_id"]==target["job_id"] and e["slot"]==1]
        require(len(retry)==1 and events.index(target)<events.index(loss)<events.index(retry[0])
                and not wires[1]["results"] and sum(e["slot"]==2 for e in assigned)==1, "missing survivor retry")
    p = folder/"master.sqlite"
    for suffix in ("-journal", "-wal"):
        path = p.with_name(p.name + suffix)
        require(not path.exists() or path.stat().st_size==0, "unsettled coordinator SQLite")
    with closing(sqlite3.connect(p.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        db.row_factory = sqlite3.Row
        require(db.execute("pragma integrity_check").fetchone()[0]=="ok" and not db.execute("pragma foreign_key_check").fetchall()
                and db.execute("pragma application_id").fetchone()[0]==0x4149564D and db.execute("pragma user_version").fetchone()[0]==1,
                "coordinator database integrity or identity")
        rows = [dict(r) for r in db.execute("select * from jobs order by sequence")]
        boots = {b["boot_id"]:dict(b) for b in db.execute("select * from boots")}
        require(len(boots)==2 and {r[0] for r in db.execute("select worker_id from workers")}=={v["worker_id"] for v in vms},
                "stored worker roster")
        manifest = db.execute("select digest from batch_manifest").fetchall()
    fixed = json.dumps([1,[w["worker_id"] for w in vms],list(payloads.items())],ensure_ascii=False,separators=(",",":")).encode()
    require(len(manifest)==1 and manifest[0][0]==report["manifest_sha256"]==hashlib.sha256(fixed).hexdigest(),
            "input/roster fingerprint")
    for v, w in zip(vms,wires):
        b = boots[v["boot_id"]]
        require(b["worker_id"]==v["worker_id"] and b["online"]==0 and _same(_json(b["ready"]),w["ready"])
                and b["assignments"]==sum(e["boot_id"]==v["boot_id"] for e in assigned), "stored boot/assignment state")
    results = [r for w in wires for r in w["results"]]
    require(len(results)==len(rows)==len(report["jobs"])==len(payloads), "result count")
    for (jid, payload), row, claimed in zip(payloads.items(),rows,report["jobs"]):
        raw = payload.encode()
        require(row["job_id"]==jid and row["payload"]==payload and row["state"]=="done" and claimed["cached"] is False
                and all(row[k]==claimed[k] for k in (*TARGET,"state","size_bytes")) and type(claimed["size_bytes"]) is int
                and len(raw)==row["size_bytes"] and hashlib.sha256(raw).hexdigest()==row["digest"]==claimed["sha256"],
                "stored result differs from authored input")
        require(sum(all(r[k]==row[k] for k in (*TARGET,"size_bytes")) and r["sha256"]==row["digest"] for r in results)==1,
                "database result lacks a unique matching on-wire RESULT")
    require(len(wires[1]["results"])==2 if pause else len(wires[0]["results"])==4, "unexpected workload distribution")
    return {"jobs_done":len(rows),"qmp":qmp,"workers":vms,"reassigned_jobs":len(losses),
            "affected_job_id":target["job_id"],"original_lease_id":target["lease_id"],
            "final_lease_id":next(row["lease_id"] for row in rows if row["job_id"]==target["job_id"])}


def verify_network_check(root: Path) -> dict:
    """Read only preserved files. The prior verdict is never an input to replay."""
    try:
        root = Path(root)
        scenarios = {name:_scenario(root/name, name=="short-pause") for name in ("short-pause","link-down")}
        all_vms = [v for s in scenarios.values() for v in s["workers"]]
        require(len({v["boot_id"] for v in all_vms})==len({v["session"] for v in all_vms})==4,
                "reused guest boot or session nonce across scenarios")
        require([s["worker_id"] for s in scenarios["short-pause"]["workers"]]
                == [s["worker_id"] for s in scenarios["link-down"]["workers"]], "provisioned roster changed between scenarios")
        return {"outcome":"PASS","scenarios":scenarios}
    except (KeyError, TypeError, StopIteration, IndexError, OSError, sqlite3.Error) as exc:
        raise ValueError("missing or invalid network experiment evidence: " + str(exc)) from exc
