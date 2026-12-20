import unittest
from datetime import date,timedelta
import numpy as np
from app.analysis.v41_evaluate import calibrate, sigmoid, logit, evaluate


class V41Tests(unittest.TestCase):
    def test_intercept_calibration(self):
        x=np.full(100,.2); y=np.array([0,1]*50)
        b=calibrate(x,y)
        self.assertGreater(b,0)
        p=sigmoid(logit(x)+b)
        self.assertLess(np.mean((p-y)**2),np.mean((x-y)**2))
        self.assertTrue(np.all((p>0)&(p<1)))

    def test_purged_heldout(self):
        start=date(2025,1,1)
        days=[(start+timedelta(days=i)).isoformat() for i in range(151)]
        rows=[]
        for i,day in enumerate(days[:-1]):
            for j in range(2):
                rows.append(dict(id=f"{i}-{j}",code=str(j),anchor_ts=day,target_ts=days[i+1],
                    label=(i+j)%2,market=[float(i),float(j)],text=[float(j)],events=j,
                    p0=.3,raw_kit=.2,old_rule=.35,new_rule=.35))
        r=evaluate(rows,1)
        self.assertEqual(len(r["folds"]),3)
        self.assertEqual(r["n"],60)
        self.assertEqual(r["folds"][0]["train"],158)
        self.assertEqual(r["folds"][0]["calibration"],68)
        self.assertEqual(len({p["id"] for p in r["predictions"]}),60)

if __name__=="__main__": unittest.main()
