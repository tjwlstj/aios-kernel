import copy
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import verify_chesi_cadence as replay


def fixed_three():
    events, actions = [], []
    prior = replay.zero()
    now = 20_000_000_000

    def emit(event, **record):
        nonlocal now
        now += 1_000_000
        events.append({"event":event,"run_id":"test","revision":1,"time_ns":now,"monotonic_ns":now,**record})

    emit("start",phase="active",round=1,weights="fixed",memory="on")
    for r in (1,2):
        for slot in (1,2,3):
            job = f"{r}-{slot}"
            emit("decision",round=r,slot=slot,action="health",raw_action="health",job_id=job,base_sha256=replay.wm.BASE_SHA,
                 adapter="a"*64,features=replay.features(prior,replay.KINDS),logits={"health":2.0,"recall":0.0,"brief":0.0},
                 decision_token=replay.obs.sha(replay.obs.canonical(["test",1,r,slot,"active",0,"a"*64,list(replay.KINDS),{},prior])))
            actual = {"job_id":job,"kind":"health","state":"completed","quality":[2,2],"result_sha256":"2"*64}
            emit("action",round=r,slot=slot,**actual)
            actions.append(actual)
        start = now
        emit("rest",round=r,raw_count=3,quiet_started_ns=start,quiet_until_ns=start+3_000_000_000)
        now = start + 3_000_000_000
        delta = replay.zero()
        for k,v in {"attempts":3,"successes":3,"earned":6,"possible":6}.items():
            delta["health"][k] = v
            prior["health"][k] += v
        emit("consolidated",round=r,last_compaction={"round":r,"before":3,"after":0,"elapsed_ms":3000,"history":delta},
             history=copy.deepcopy(prior),raw_count=0,compacted_count=r*3)
    emit("finish",round=2,phase="done",weight_mode="fixed",adapter="a"*64,actions_this_invocation=6,recovered_actions=0,
         imperfect_actions=0,imperfect_this_invocation=0,raw_count=0,history=prior,compacted_count=6)
    return dict(events=events,actions=actions,arm="fixed-3",run_id="test",revision=1,initial="a"*64,
                initial_gate={},policy=None,eligible=replay.KINDS,quiet_ms=3000)


class CadenceReplayTests(unittest.TestCase):
    def test_fixed_unchanged_actions_allowed_and_measured(self):
        data = fixed_three()
        outcome = replay.replay_windows(**data)
        self.assertEqual([(w["source_actions"],w["quiet_ms"]) for w in outcome["windows"]],[(3,3000),(3,3000)])
        self.assertEqual(outcome["first_adapter"],outcome["final_adapter"])
        self.assertEqual([d["kind"] for d in outcome["decisions"]],["health"]*6)

    def test_swapped_labels_early_compaction_and_forged_quality_fail(self):
        for mutation in ("width","weights","elapsed","source","history","token","job"):
            with self.subTest(mutation=mutation):
                d = fixed_three()
                if mutation == "width":
                    d["arm"] = "fixed-1"
                elif mutation == "weights":
                    d["events"][0]["weights"] = "adaptive"
                elif mutation == "elapsed":
                    d["events"][8]["last_compaction"]["elapsed_ms"] = 0
                elif mutation == "source":
                    d["events"][7]["raw_count"] = 1
                elif mutation == "history":
                    d["events"][1]["features"]["history"]["health"]["attempts"] = 99
                elif mutation == "token":
                    d["events"][3]["decision_token"] = d["events"][1]["decision_token"]
                else:
                    d["actions"][0]["result_sha256"] = "3"*64
                with self.assertRaises(ValueError):
                    replay.replay_windows(**d)

    def test_constant_checkpoint_or_header_only_change_is_not_training(self):
        def write(path, meta, value):
            header = json.dumps({"__metadata__":{"change":meta},"weight":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}).encode()
            path.write_bytes(struct.pack("<Q",len(header))+header+struct.pack("<f",value))
        with tempfile.TemporaryDirectory() as tmp:
            a,b = Path(tmp)/"a",Path(tmp)/"b"
            write(a,"first",1.0)
            write(b,"second",1.0)
            for candidate in (a,b):
                with self.assertRaisesRegex(ValueError,"unchanged tensor"):
                    replay.changed_tensors(a,candidate)
            write(b,"second",1.1)
            self.assertEqual(replay.changed_tensors(a,b),(1,1))

    def test_gate_gain_without_unreserved_feedback_retains_parent(self):
        feature = replay.wm.examples("gate", replay.wm.GATE_SEED, 96)[0]
        before = {"count":96,"correct":60,"raw_ineligible":0,"by_kind":{"health":20,"recall":20,"brief":20}}
        after = copy.deepcopy(before)
        after["correct"] += 1
        after["by_kind"]["brief"] += 1
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            def checkpoint(value):
                hdr = b'{"w":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'
                raw = struct.pack("<Q",len(hdr))+hdr+struct.pack("<f",value)
                digest = replay.obs.sha(raw)
                (directory/(digest+".safetensors")).write_bytes(raw)
                return digest
            parent, candidate = checkpoint(1),checkpoint(2)
            fitted = {"parent":parent,"candidate":candidate,"base_sha256":replay.wm.BASE_SHA,
                      "gate":{"set_sha256":replay.reserved()[0],"parent":before,"candidate":after},"seed":7332,
                      "feedback_rows":0,"reserved_feedback":1,"feedback_gradient_norm":0.0,"positive_feedback_rows":0,
                      "negative_feedback_rows":0,"reserved_observations":1,"observation_rows":0,"qualified":True,
                      "changed_tensors":1,"trainable_tensors":1,"tensor_delta_l2":1}
            event = {"round":1,"run_id":"trial","feedback_rows":1,"fit":fitted,
                     "published":{"round":1,"run_id":"trial","parent":parent,"candidate":candidate,"adapter":parent,"promoted":False}}
            selected, _, result = replay.update_lineage(event,parent,before,[(feature,1)],feature,directory)
            self.assertEqual(selected,parent)
            self.assertTrue(result["gate_qualified"])
            self.assertFalse(result["promoted"])
            event["published"].update(promoted=True,adapter=candidate)
            with self.assertRaisesRegex(ValueError,"publication"):
                replay.update_lineage(event,parent,before,[(feature,1)],feature,directory)


    def test_probes_must_match_one_generation_in_all_four_arms(self):
        good = {label:{"probe":{"request_sha256":"a"*64,"generations":1,"strategy":"direct"}} for label in replay.ARMS}
        replay.check_matched_probes(good)
        for key,value in (("request_sha256","b"*64),("generations",2),("strategy","labeled")):
            data = copy.deepcopy(good)
            data["adaptive-1"]["probe"][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,"matched"):
                replay.check_matched_probes(data)


if __name__ == "__main__":
    unittest.main()
