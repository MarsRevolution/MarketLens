import unittest
import io
from urllib.error import HTTPError
from app.analysis import extract_v43 as scoped, llm_v43


def version(title,body,source='cninfo_announcement'):
    return {'title':title,'clean_content':body,'source':source,'body_kind':'body','version_id':'v','intel_id':'d',
            'url':'https://example.com/a','published_at':'2026-01-05T08:00:00+08:00','seen_at':'2026-01-05T09:00:00+08:00',
            'time_precision':'minute','body_hash':'h'}


def llm_event(quote,kind='contract',numeric=None):
    return {'type':kind,'quote':quote,'stage':'announced','subject':'测试公司','object':'采购合同','target_company':'测试公司',
            'sentiment':1.,'impact_strength':.6,'duration_days':None,'confidence':.9,'relevance':.9,
            'numeric_quotes':numeric or [],'novelty':'new','impact_channel':'revenue','condition':''}


class ExtractionV43Tests(unittest.TestCase):
    def test_repeated_buyback_is_one_transaction(self):
        v=version('关于回购公司股份方案的公告','公司拟回购股份。公司拟回购股份10亿元。回购股份价格为100元。回购股份数量为100万股。')
        events,_=scoped.extract_version(v,'600000','测试公司')
        self.assertEqual(len(events),1); self.assertEqual(events[0]['type'],'buyback'); self.assertEqual(events[0]['stage'],'proposed')
        self.assertGreater(events[0]['suppressed_mentions'],0)

    def test_report_background_not_new_buyback(self):
        v=version('2026年半年度报告','回购专用账户中已回购股份100万股。公司报告期内营业收入100亿元，同比增长20%。')
        events,_=scoped.extract_version(v,'600000','测试公司')
        self.assertNotIn('buyback',[e['type'] for e in events]); self.assertIn('earnings',[e['type'] for e in events])

    def test_numeric_comparison(self):
        facts=scoped.numbers('净利润100亿元，同比增长20%')
        self.assertEqual(facts[-1]['comparison'],'同比'); self.assertEqual(facts[-1]['direction'],1)
        self.assertEqual(scoped.numbers('净利润100亿元，同比下降20%')[-1]['direction'],-1)

    def test_plan_and_progress_share_explicit_reference(self):
        plan=version('关于回购股份方案的公告','公告编号：2026-01。公司拟回购股份10亿元。')
        update=version('关于回购股份进展的公告','公告编号：2026-02。详见此前披露的公告（公告编号：2026-01）。公司已回购股份1亿元。')
        e1,_=scoped.extract_version(plan,'600000','测试公司'); e2,_=scoped.extract_version(update,'600000','测试公司')
        self.assertEqual(e1[0]['lifecycle_id'],e2[0]['lifecycle_id']); self.assertNotEqual(e1[0]['stage'],e2[0]['stage'])

    def test_multi_event_rejects_invented_number(self):
        q='测试公司签订采购合同10亿元'; v=version('测试公司签订合同',q+'。测试公司签订销售合同20亿元。','eastmoney_news')
        good=llm_event(q,numeric=['10亿元']); bad=llm_event(q,numeric=['99亿元']); second=llm_event('测试公司签订销售合同20亿元',numeric=['20亿元'])
        events,rejects=llm_v43.checked({'events':[good,bad,second],'no_event_reason':''},v,'600000','测试公司')
        self.assertEqual(len(events),2); self.assertIn('numeric_evidence_mismatch',rejects)

    def test_gateway_diagnostic_does_not_emit_response_body(self):
        exc=HTTPError('https://example.com/responses',403,'Forbidden',{},io.BytesIO(b'{"error":{"code":"permission_denied","message":"permission denied private-token-123"}}'))
        result=llm_v43.error_details(exc)
        self.assertEqual(result['status_code'],403); self.assertEqual(result['provider_code'],'permission_denied')
        self.assertNotIn('private-token-123',str(result))


if __name__=='__main__': unittest.main()
