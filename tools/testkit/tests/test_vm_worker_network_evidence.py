import copy
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing

from lib.vm_worker_network_evidence import _health, _qmp, verify_network_check


def qmp_rows(pause):
    rows = [{"direction":"qemu","monotonic_ns":1,"message":{"QMP":{"version":{}}}}]
    sequence = [("qmp_capabilities",{}), ("query-status",{})]
    sequence += ([("stop",{}),("query-status",{}),("cont",{}),("query-status",{})] if pause else
                 [("set_link",{"name":"aiosnic","up":False}),("query-status",{})])
    for i, (name,args) in enumerate(sequence, 1):
        at = i * 100
        rows.append({"direction":"host","monotonic_ns":at,"message":{"execute":name,"arguments":args,"id":i}})
        if name in ("stop", "cont"):
            rows.append({"direction":"qemu","monotonic_ns":at+1,"message":{"event":"STOP" if name=="stop" else "RESUME"}})
        paused = pause and i==4
        response = {"running":not paused,"status":"paused" if paused else "running"} if name=="query-status" else {}
        rows.append({"direction":"qemu","monotonic_ns":at+2,"message":{"return":response,"id":i}})
    return rows


class NetworkEvidenceTests(unittest.TestCase):
    def test_qmp_requires_the_real_correlated_command_event_and_reply(self):
        pause = qmp_rows(True)
        self.assertEqual(_qmp(pause, True)["pause_ns"], 301)
        self.assertEqual(_qmp(qmp_rows(False), False)["link_down_ack_ns"], 302)
        for change in ("missing-resume", "duplicate-id", "wrong-state", "nic-up", "reordered-time"):
            trace = copy.deepcopy(qmp_rows(change != "nic-up"))
            if change=="missing-resume":
                trace = [r for r in trace if r["message"].get("event")!="RESUME"]
            elif change=="duplicate-id":
                trace[-1]["message"]["id"] = True
            elif change=="wrong-state":
                trace[-1]["message"]["return"]["status"] = "paused"
            elif change=="nic-up":
                trace[5]["message"]["arguments"]["up"] = True
            else:
                trace[-1]["monotonic_ns"] = 3
            with self.subTest(change=change), self.assertRaises(ValueError):
                _qmp(trace, change!="nic-up")

    def test_deadlines_come_from_last_heartbeat_and_stopped_is_terminal(self):
        wire = {"ready":{"worker_id":"w","boot_id":"b"},"heartbeats":[{},{}]}
        qmp = {"resume_ns":4_200_000_000,"pause_ns":1_200_000_000}
        def state(name, reason, t, seq, received):
            return {"state":name,"reason":reason,"monotonic_ns":t,"last_seq":seq,"last_heartbeat_ns":received,
                    "worker_id":"w","boot_id":"b" if seq else None}
        history = [state("listening","listener-ready",1,0,None),state("ready","first-heartbeat",10**9,1,10**9),
                   state("suspect","heartbeat-delayed",3_100_000_000,1,10**9),
                   state("ready","heartbeat-recovered",4_400_000_000,2,4_350_000_000),
                   state("stopped","guest-stopped",4_500_000_000,2,4_350_000_000)]
        result = _health(history,wire,"recover",qmp)
        self.assertEqual(result["suspect_after_last_heartbeat_s"],2.1)
        self.assertEqual(result["recovery_after_resume_s"],0.2)
        with self.assertRaisesRegex(ValueError,"terminal"):
            _health(history + [state("lost","connection-error",4_550_000_000,2,4_350_000_000)],wire,"recover",qmp)
        bad = copy.deepcopy(history)
        bad[2]["monotonic_ns"] = 2_999_999_999
        with self.assertRaisesRegex(ValueError,"deadline"):
            _health(bad,wire,"recover",qmp)
        bad = copy.deepcopy(history)
        bad[3]["last_heartbeat_ns"] = qmp["resume_ns"]-1
        with self.assertRaisesRegex(ValueError,"recovery"):
            _health(bad,wire,"recover",qmp)

    def test_recorded_network_faults_and_mutations(self):
        configured = os.environ.get("AIOS_VM_NETWORK_TEST_RUN")
        if not configured:
            self.skipTest("set AIOS_VM_NETWORK_TEST_RUN to a complete pair of fault experiments")
        source = Path(configured).resolve(strict=True)
        evidence = verify_network_check(source)
        self.assertEqual([s["jobs_done"] for s in evidence["scenarios"].values()], [4,4])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"copy"
            shutil.copytree(source, root)
            (root/"verdict.json").write_text('{"outcome":"FAIL"}')
            self.assertEqual(verify_network_check(root),evidence)
            for name in ("short-pause","link-down"):
                p=root/name/"run/boot-1/worker-2/health.jsonl"
                original=p.read_bytes()
                p.write_bytes(original.split(b"\n",1)[1])
                with self.assertRaisesRegex(ValueError,"live health"):
                    verify_network_check(root)
                p.write_bytes(original)
            p=root/"short-pause/run/boot-1/worker-2/process.json"
            original=p.read_bytes()
            p.write_text(json.dumps(dict(json.loads(original),process_exit_code=1)))
            with self.assertRaisesRegex(ValueError,"QEMU lifetime"):
                verify_network_check(root)
            p.write_bytes(original)
            p=root/"link-down/master.sqlite"
            with closing(sqlite3.connect(p)) as db:
                db.execute("update jobs set digest = ? where sequence=(select min(sequence) from jobs)", ("0"*64,))
                db.commit()
            with self.assertRaisesRegex(ValueError,"stored result"):
                verify_network_check(root)
        self.assertEqual(verify_network_check(source),evidence)
