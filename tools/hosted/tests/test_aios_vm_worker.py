import hashlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hosted/linux"))
import aios_vm_worker as vm


class VMWorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, "worker.example"))
        self.boot_id = str(uuid.uuid4())
        self.target = {"v": 1, "worker_id": self.worker_id, "boot_id": self.boot_id}
        self.ready = {**self.target, "type": "READY"}
        self.stop = {**self.target, "type": "STOP"}
        self.worker = vm.Worker(self.ready)

    def job(self, payload="한글 👋\n"):
        return {**self.target, "type": "JOB", "job_id": str(uuid.uuid4()),
                "lease_id": str(uuid.uuid4()), "payload": payload}

    def send(self, request):
        return self.worker.handle(json.dumps(request).encode())

    def test_guest_facts_from_provisioned_identity_and_proc(self):
        with tempfile.TemporaryDirectory() as root, patch.object(vm.os, "getuid", return_value=1000, create=True):
            directory = Path(root)
            worker_path = directory / "worker-id"
            proc = directory / "proc"
            boot_path = proc / "sys/kernel/random/boot_id"
            boot_path.parent.mkdir(parents=True)
            boot_path.write_text(self.boot_id + "\n", encoding="ascii")
            (proc / "cpuinfo").write_text("processor : 0\n\nprocessor : 1\n", encoding="ascii")
            (proc / "meminfo").write_text("MemTotal:  392672 kB\n", encoding="ascii")
            with self.assertRaises(FileNotFoundError):
                vm.identify(worker_path, proc)
            worker_path.write_text("unknown\n", encoding="ascii")
            with self.assertRaises(ValueError):
                vm.identify(worker_path, proc)
            worker_path.write_text(self.worker_id + "\n", encoding="ascii")
            first = vm.identify(worker_path, proc)
            self.assertEqual(first, {**self.ready, "capabilities": ["sha256"], "uid": 1000,
                                     "pid": vm.os.getpid(), "cpu_count": 2, "mem_total_kib": 392672})
            next_boot = str(uuid.uuid4())
            boot_path.write_text(next_boot, encoding="ascii")
            self.assertEqual(vm.identify(worker_path, proc), {**first, "boot_id": next_boot})
            (proc / "meminfo").write_text("MemAvailable: 1000 kB\n", encoding="ascii")
            with self.assertRaises(ValueError):
                vm.identify(worker_path, proc)

    def test_result_replay_does_not_reexecute_and_conflicts_preserve_result(self):
        job = self.job()
        payload = job["payload"].encode()
        expected = {**self.target, "type": "RESULT", "job_id": job["job_id"], "lease_id": job["lease_id"],
                    "size_bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(), "replayed": False}
        self.assertEqual(self.send(job), expected)
        with patch.object(vm.hashlib, "sha256", side_effect=AssertionError("repeated work")):
            self.assertEqual(self.send(job), {**expected, "replayed": True})
            self.assertEqual(self.send({**job, "payload": "changed"})["code"], "job-conflict")
            self.assertEqual(self.send({**job, "lease_id": str(uuid.uuid4())})["code"], "job-conflict")
            self.assertEqual(self.send({**job, "job_id": str(uuid.uuid4())})["code"], "lease-conflict")
            self.assertEqual(self.send(job), {**expected, "replayed": True})
        self.assertEqual(self.send(self.stop), {**self.target, "type": "STOPPED", "completed": 1})

    def test_only_matching_generation_target_and_bounded_utf8_accepted(self):
        job = self.job()
        cases = (({**job, "boot_id": str(uuid.uuid4())}, "stale-boot"),
                 ({**self.stop, "boot_id": str(uuid.uuid4())}, "stale-boot"),
                 ({**job, "worker_id": str(uuid.uuid4())}, "wrong-worker"),
                 ({**job, "lease_id": job["job_id"]}, "invalid-id"),
                 ({**job, "job_id": job["job_id"].upper()}, "invalid-id"),
                 ({**job, "v": True}, "invalid-request"),
                 ({**job, "type": "EXEC"}, "invalid-request"),
                 ({**job, "extra": 1}, "invalid-request"),
                 ({**job, "payload": 123}, "invalid-payload"),
                 ({**job, "payload": "\ud800"}, "invalid-payload"),
                 ({**job, "payload": "😀" * 1024 + "x"}, "payload-too-large"))
        for request, error in cases:
            with self.subTest(error=error):
                self.assertEqual(self.send(request)["code"], error)
        self.assertEqual(self.send(self.stop)["completed"], 0)
        self.assertEqual(self.send(self.job("😀" * 1024))["size_bytes"], vm.MAX_PAYLOAD)

    def test_capacity_keeps_all_seen_ids_for_replay(self):
        with patch.object(vm, "MAX_JOBS", 2):
            first, second = self.job(""), self.job()
            self.assertEqual(self.send(first)["size_bytes"], 0)
            self.assertFalse(self.send(second)["replayed"])
            self.assertEqual(self.send(self.job())["code"], "capacity")
            self.assertTrue(self.send(first)["replayed"])
            self.assertEqual(self.send(self.stop)["completed"], 2)

    def test_framing_recovers_after_garbage_and_stops_once(self):
        job = self.job()
        input_data = (b"x" * (vm.MAX_FRAME * 2) + b"\n" + b'{"v":1,"v":1}\n' + b'\xff\n'
                      + json.dumps(job).encode() + b"\n" + json.dumps(self.stop).encode() + b"\n")
        output = io.BytesIO()
        self.assertEqual(vm.serve(self.ready, io.BytesIO(input_data), output), 0)
        ready, long_frame, duplicate, bad_utf8, result, stopped = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(ready, self.ready)
        self.assertEqual([m["code"] for m in (long_frame, duplicate, bad_utf8)],
                         ["frame-too-large", "invalid-json", "invalid-json"])
        self.assertEqual(result["job_id"], job["job_id"])
        self.assertEqual(stopped, {**self.target, "type": "STOPPED", "completed": 1})
        output = io.BytesIO()
        self.assertEqual(vm.serve(self.ready, io.BytesIO(b"{}"), output), 2)
        self.assertEqual(json.loads(output.getvalue().splitlines()[-1])["code"], "incomplete-frame")


if __name__ == "__main__":
    unittest.main()
