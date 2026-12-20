import unittest
from unittest.mock import patch
import numpy as np

from app.analysis.quality_evaluate import conservative_select, temporal_features
from app.analysis import llm_extract


class QualityTests(unittest.TestCase):
    def test_validation_prefers_constant_on_tie(self):
        y=[0,1]*10; days=[str(i//2) for i in range(20)]
        key,_=conservative_select({'constant':np.full(20,.5),'duplicate':np.full(20,.5)},y,days)
        self.assertEqual(key,'constant')

    def test_validation_can_select_informative_probability(self):
        y=np.array([0,1]*10); days=[str(i//2) for i in range(20)]
        key,_=conservative_select({'constant':np.full(20,.5),'informative':.1+.8*y},y,days)
        self.assertEqual(key,'informative')

    def test_event_decay_and_horizon(self):
        e={'available_at':'2026-01-01T16:00:00+08:00','quality':1.,'intensity':1.,
           'sentiment':1.,'type':'earnings','half_life_hours':24,'duration_days':None}
        recent=temporal_features([e],'2026-01-02T16:00:00+08:00',1)
        older=temporal_features([e],'2026-01-04T16:00:00+08:00',1)
        long=temporal_features([e],'2026-01-04T16:00:00+08:00',5)
        self.assertGreater(recent[0],older[0]); self.assertGreater(long[0],older[0])
        self.assertEqual(len(recent),24)

    def test_cache_only_does_not_call_api(self):
        # Unsupported source exits before any cache or network I/O.
        with patch.object(llm_extract,'request',side_effect=AssertionError('network not allowed')):
            result=llm_extract.extract_cached({'source':'unknown','body_kind':'body'},'600000','test')
        self.assertEqual(result,([],['no_rule_match']))


if __name__=='__main__': unittest.main()
