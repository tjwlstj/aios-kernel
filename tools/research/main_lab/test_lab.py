"""No network, GPU, guest or stored weights required."""
import unittest
import work
import tasks
from lesson import passes
from program import grade,cli


class Contracts(unittest.TestCase):
    def test_expression(self):
        for i,row in enumerate(work.TASKS):
            self.assertEqual(work.recognized(row[0]),i)
        self.assertEqual(work.recognized('return (sum(x))'),0)
        self.assertEqual(work.recognized('sorted(x, reverse = True)'),11)
        for text in ('sum(x) + 1', 'x.count(0)==0', 'print(sum(x))','x.sort()', 'x[1]',
                     'sum(x)\npass', 'def f(x): return sum(x)', 'not an answer', ''):
            self.assertIsNone(work.recognized(text))

    def test_source(self):
        reviewed=[{'id':'code-'+str(i)+'-7','adapter':r[0]} for i,r in enumerate(work.TASKS)]
        data=cli(reviewed)
        self.assertIn(b'"zeros": x.count(0)',data)
        reviewed[10]['adapter']='x.count(0)==0'
        with self.assertRaises(ValueError):
            cli(reviewed)
        with self.assertRaises(ValueError):
            grade([0,1],[0,'{}',''])

    def test_teacher(self):
        for x in work.inputs(371)+work.inputs(8849):
            # Trusted built-in catalogue only, never student strings.
            self.assertEqual([eval(r[0],{'x':x}) for r in work.TASKS],work.answers(x))
        self.assertTrue(set(map(tuple,work.inputs(371))) & set(map(tuple,work.inputs(8849)))=={(0,0)})

    def test_thresholds(self):
        base={'code':[1,12],'event':[2,10]}
        self.assertFalse(tasks.gate(base,{'code':[8,12],'event':[10,10]}))
        self.assertTrue(tasks.gate(base,{'code':[9,12],'event':[10,10]}))
        control={'trace':[8,30],'retention':{'code':[9,12],'event':[10,10]}}
        self.assertFalse(passes(control,dict(control,trace=[26,30])))
        self.assertTrue(passes(control,dict(control,trace=[27,30])))
        self.assertFalse(passes(control,dict(trace=[30,30],retention={'code':[8,12],'event':[10,10]})))


if __name__=='__main__':
    unittest.main()
