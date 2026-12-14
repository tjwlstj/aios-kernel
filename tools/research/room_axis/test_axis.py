"""Host-only failure probes. Never changes AIOS policy, model or user state."""
import json
import unittest
from copy import deepcopy
import bench as b


def accept(cuts, order, frames):
    # Disjoint labelled validation; compare against explicit task semantics.
    observed = b.execute("index",frames,cuts,order,False)[0]
    return observed == b"".join(map(b.oracle,frames))


def candidate_check():
    results = []
    for rep in range(b.REPS):
        train = b.dataset(9000+rep,b.TRAIN,True)
        val = b.dataset(5400+rep,16,True)
        clean = b.learn(train)[2][-1]
        # Stress returns the learned parameters before seeing any eval records.
        skew = b.stress(train,[],b"")[0]
        for source,(cuts,_,order) in (("base",clean),("interference",skew)):
            approved = accept(cuts,order,val)
            mode = "index" if approved else "group"
            evals = []
            for scene in range(2):
                holdout = b.dataset(7200+rep+100*scene,b.SIZE,bool(scene))
                truth = b"".join(map(b.oracle,holdout))
                raw = b.execute("index",holdout,cuts,order,False)[0]
                pred = b.execute(mode,holdout,cuts,order,False)[0]
                evals.append(dict(total=len(truth),raw_errors=sum(x!=y for x,y in zip(truth,raw)),
                                  final_errors=sum(x!=y for x,y in zip(truth,pred))))
            results.append(dict(rep=rep,source=source,accepted=approved,policy=mode,holdout=evals))
    return results


class TestAxis(unittest.TestCase):
    def test_words(self):
        self.assertEqual(len(set(b.WORDS)),64)
        self.assertEqual(b.WORDS[17],(1418,569,875,1446))
        self.assertEqual(len(b.ROUTE),8)

    def test_superposition(self):
        # Exercise all pairs of amplitudes and all decision boundaries.
        for x in range(101):
            for y in range(101):
                p,q=x+y,x-y
                self.assertEqual(((p+q)//2,(p-q)//2),(x,y))
                self.assertEqual((p-abs(q)>=90 or p+abs(q)>=172),
                                 ((x>=45 and y>=45) or x>=86 or y>=86))

    def test_packets(self):
        valid=b.HEADER.pack(1,10,0)
        token=b.SHORT.pack(17,107,1,0,0)
        self.assertEqual(b.receive(valid+token,10,"index"),bytes([1]+[0]*7))
        self.assertEqual(b.receive(b.HEADER.pack(1,10,1),10,"index"),bytes([2]+[0]*7))
        for raw in (valid+token+token,b.HEADER.pack(1,10,1)+token,
                    b.HEADER.pack(1,9,0)+token,b.HEADER.pack(0,10,0)+token,
                    valid+bytes([7])+token[1:],valid+token[:-1],valid+b.SHORT.pack(17,1,0,0,0)):
            with self.assertRaises((KeyError,ValueError,b.struct.error)):
                b.receive(raw,10,"index")

    def test_gate(self):
        rows=candidate_check()
        self.assertEqual(len(rows),2*b.REPS)
        for row in rows:
            self.assertIs(row["accepted"],row["source"]=="base")
            for scene in row["holdout"]:
                self.assertEqual(scene["final_errors"],0)
                self.assertEqual(scene["raw_errors"]>0,not row["accepted"])

    def test_replay(self):
        data = dict(guest=False,version=2,runs=[b.single(i,j,True) for i in range(2)
                                               for j in range(b.REPS)])
        b.validate(data,False)
        for idx,value in [(0,999),(1,50),(3,"bad hash"),(4,-1),(5,0),(6,float("nan"))]:
            altered=deepcopy(data)
            altered["runs"][0]["rows"]["index"][idx]=value
            with self.assertRaises(ValueError):
                b.validate(altered,False)


if __name__=="__main__":
    print(json.dumps(candidate_check(),indent=2))
    unittest.main()
