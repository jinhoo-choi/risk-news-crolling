import hashlib
import unittest
import risk_analysis_guard as guard
from risk_market_evidence import has_market_event_evidence as evidence
from risk_market_evidence import has_credit_policy_change

class ContractTests(unittest.TestCase):

    def entry(self):
        return {'id': 1, 'relevant': True, 'grade': '주의', 'confidence': 0.9, 'entity': '', 'entities': [], 'event_type': '기타리스크'}

    def check(self, title, expected, desc='', **kwargs):
        a = {'title': title, 'desc': desc, 'url': 'https://example.invalid/source', **kwargs}
        if expected:
            guard.validate_grade_map([self.entry()], [a])
        else:
            with self.assertRaises(guard.AnalysisIncompleteError):
                guard.validate_grade_map([self.entry()], [a])

    def test_ordinary_index_declines(self):
        for s in ['코스피는 1.82% 내린 5580.09로 출발했다', '코스닥이 2% 하락했다', '코스피가 내렸다', '코스피가 내려 5500선', '코스피\n1.82% 하락', '사이드카 발동', '서킷 브레이커 발동', '코스피는 전 거래일보다 242.97포인트(4.27%) 내린 5440.83', '코스닥도 29.29포인트(4.09%) 하락한 685.66']:
            with self.subTest(s=s):
                self.check(s, True)

    def test_company_only_or_rising_index(self):
        for s in ['삼성전자 급락', '코스피 상승했지만 삼성전자 하락', '코스피 상승, 한편 삼성전자 하락', '코스피 상승과 달리 삼성전자 하락', '코스피 상승에도 삼성전자 주가는 하락했다', '코스닥 상승 그러나 현대차 하락', '코스피 상승 반대로 기아 하락', '코스피 상장사 삼성전자 주가는 하락했다', '코스피는 올랐고 삼성전자만 내렸다', '코스피가 하락하지 않았다', '코스닥 하락한 것은 아니다', '코스피가 내려가지 않았다', '코스피가 내린 것이 아니다', '코스피가 하락세는 아니다', '코스피가 하락하지는 않았다', '주가가 하락한 코스피 상장사 삼성전자는 반등했다', '하락한 코스피 상장사 삼성전자', '코스피가 2% 하락했다고 알려졌으나 사실이 아니다', '코스피가 하락할 수 있다', '코스피 하락 가능성이 제기됐다', '삼성전자는 코스피보다 2% 하락했다', '삼성전자는 코스피 대비 2% 하락했다', '현대차는 코스닥지수보다 2% 내렸다', '삼성전자는 코스피(0.5%) 대비 2% 하락했다', '삼성전자는 코스피 지수(1%)보다 2% 하락했다', '삼성전자는 코스피 종가 대비 2% 하락했다', '코스피 ' + '전일 ' * 1000 + '상승']:
            with self.subTest(s=s):
                self.check(s, False)

    def test_segments_cannot_cross_match(self):
        self.check('코스피 상승', False, desc='삼성전자 급락')

    def test_unverified_body_rejected(self):
        self.check('회사 동향', False, body='코스피 2% 하락')

    def test_source_hash_and_url_required(self):
        body = '코스피 2% 하락'
        kw = {'body': body, '_body_risk_confirmed': True, '_body_source_hash': hashlib.sha256(body.encode()).hexdigest(), '_body_source_url': 'https://example.invalid/source'}
        self.check('회사 동향', True, **kw)
        self.check('회사 동향', False, **{**kw, '_body_source_hash': 'bad'})
        self.check('회사 동향', False, **{**kw, '_body_source_url': 'https://other.invalid/'})
        self.check('회사 동향', False, **{**kw, '_body_failed': True})

    def test_entity_array_cannot_disagree(self):
        with self.assertRaises(guard.AnalysisIncompleteError):
            guard.validate_grade_map([{**self.entry(), 'entities': ['삼성전자']}], [{'title': '코스피 급락', 'desc': ''}])

    def test_summary_is_not_evidence(self):
        self.check('회사 동향', False, summary='코스피 급락')

    def test_non_market_event_rejected(self):
        self.assertFalse(evidence('파산부도', ['코스피 급락']))

    def test_forced_liquidation_unchanged(self):
        self.assertTrue(evidence('반대매매', ['미수금 반대매매 증가']))

    def test_confirmed_credit_policy_requires_authority_terms_decision_and_period(self):
        body = '정부는 증권사 신용융자 담보비율 유지의무를 9일부터 3개월간 면제하기로 했다.'
        self.assertTrue(has_credit_policy_change([body]))
        self.assertTrue(has_credit_policy_change(['금융위원회는 반대매매를 3일간 유예한다고 발표했다.']))
        for text in (body.replace('정부는', '전문가는'), body.replace('9일부터 3개월간 ', ''),
                     body.replace('면제하기로 했다', '면제를 검토한다'),
                     body.replace('면제하기로 했다', '면제한다고 알려졌으나 사실이 아니다'),
                     '정부는 시장 상황을 점검했다. 개별 증권사는 반대매매를 3일간 유예하기로 했다.',
                     '금융당국은 증권사 담보비율을 3개월간 면제하지 않기로 했다.',
                     '정부는 부동산PF 익스포저 한도 규제를 3개월간 완화하기로 했다.'):
            with self.subTest(text=text):
                self.assertFalse(has_credit_policy_change([text]))

    def test_current_exemption_needs_an_explicit_authority_period_and_duty(self):
        body = ('금융당국은 지난달 2일부터 내년 2월 15일까지 증권사의 신용공여 '
                '담보비율 135% 이상 유지 의무를 한시적으로 면제한 상태다.')
        for ending in ('상태다', '상황이다'):
            sentence = body.replace('상태다', ending)
            self.assertTrue(has_credit_policy_change([sentence]))
            article = '시장 동향이다. ' + sentence.replace('지난달', '반대매매 확산을 막기 위해 지난달')
            self.check('시장 동향', True, body=article, _body_risk_confirmed=True,
                       _body_source_hash=hashlib.sha256(article.encode()).hexdigest(),
                       _body_source_url='https://example.invalid/source')
            self.assertTrue(has_credit_policy_change([
                sentence.replace('지난달', '조정 장세가 지속되자 급격한 반대매매 확산을 방지하기 위해 지난달')
            ]))
            self.check(sentence, False)
            self.check('시장 동향', False, body=article)
        for other in (body.replace('금융당국은', '개별 증권사는'),
                      body.replace('금융당국은', '금융당국은 점검에 나섰다.'),
                      body.replace('지난달 2일부터', ''),
                      body.replace('내년 2월 15일까지', ''),
                      body.replace('담보비율', '수수료'),
                      body.replace('면제한', '면제를 검토 중인'),
                      body.replace('면제한', '면제하지 않은'),
                      body.replace('상태다.', '상태라는 보도는 사실이 아니다.'),
                      body.replace('상태다.', '상태다?')):
            with self.subTest(other=other):
                self.assertFalse(has_credit_policy_change([other]))

    def test_market_context_before_authority_preserves_quote_and_body_match(self):
        quote = ('금융당국은 급격한 반대매매 확산을 막기 위해 이달 2일부터 내년 2월 15일까지 '
                 '증권사의 신용공여 담보비율 135% 이상 유지 의무를 한시적으로 면제한 상태다.')
        self.assertTrue(has_credit_policy_change([quote]))
        body = '시장 동향이다. 조정 장세가 이어지자 ' + quote
        self.assertTrue(has_credit_policy_change([body]))
        kw = {'body': body, '_body_risk_confirmed': True,
              '_body_source_hash': hashlib.sha256(body.encode()).hexdigest(),
              '_body_source_url': 'https://example.invalid/source'}
        self.check('시장 동향', True, **kw)
        self.check('시장 동향', False, **{**kw, '_body_source_hash': 'bad'})
        self.check(body, False)

    def test_market_context_cannot_supply_missing_exemption_terms(self):
        body = ('조정 장세가 이어지자 금융당국은 이달 2일부터 내년 2월 15일까지 '
                '증권사의 신용공여 담보비율 135% 이상 유지 의무를 한시적으로 면제한 상태다.')
        for other in (body.replace('금융당국은 ', ''),
                      body.replace('금융당국은', '금융당국은 점검했다. 증권사는'),
                      body.replace('135% 이상 ', ''),
                      body.replace('이달 2일부터 ', ''),
                      body.replace('내년 2월 15일까지 ', ''),
                      body.replace('면제한 상태다.', '면제한 상태라는 소식은 사실이 아니다.'),
                      '가정해 보자. 만약 ' + body):
            with self.subTest(other=other):
                self.assertFalse(has_credit_policy_change([other]))

    def test_ongoing_exemption_requires_complete_verified_statement(self):
        purpose = '이 같은 반대매매에 따른 시장 충격을 완화하기 위해 '
        quote = ('금융당국은 ' + purpose + '이달 3일부터 올해 8월 20일까지 '
                 '증권사의 신용공여 담보비율 135% 이상 유지 의무를 한시적으로 면제하고 있다.')
        for sentence in (quote, quote.replace(purpose, '')):
            with self.subTest(sentence=sentence):
                self.assertTrue(has_credit_policy_change([sentence]))
                body = '시장 동향이다. ' + sentence + ' 다음 소식이다.'
                kw = {'body': body, '_body_risk_confirmed': True,
                      '_body_source_hash': hashlib.sha256(body.encode()).hexdigest(),
                      '_body_source_url': 'https://example.invalid/source'}
                self.check('신용공여 동향', True, **kw)
                self.check('신용공여 동향', False, **{**kw, '_body_source_hash': 'bad'})
                self.check(sentence, False)
        for other in (quote.replace('금융당국은', '증권사는'),
                      quote.replace('이달 3일부터 ', ''),
                      quote.replace('올해 8월 20일까지 ', ''),
                      quote.replace('135% 이상 ', ''),
                      quote.replace('유지 의무', '관련 수수료'),
                      quote.replace('면제하고 있다.', '면제를 검토하고 있다.'),
                      quote.replace('면제하고 있다.', '면제하고 있지 않다.'),
                      quote.replace('있다.', '있다는 보도는 사실이 아니다.'),
                      quote.replace('있다.', '있다?'),
                      quote.replace(purpose, '점검했다. 개별 증권사는 '),
                      '만약 ' + quote):
            with self.subTest(other=other):
                self.assertFalse(has_credit_policy_change([other]))
        self.assertFalse(has_credit_policy_change(quote.split(purpose)))

    def test_credit_policy_needs_authenticated_body_not_headline_or_summary(self):
        body = '정부는 증권사 신용융자 담보비율 유지의무를 9일부터 3개월간 면제하기로 했다.'
        self.check(body, False)
        self.check('제도 변경', False, body=body)
        kw = {'body': body, '_body_risk_confirmed': True,
              '_body_source_hash': hashlib.sha256(body.encode()).hexdigest(),
              '_body_source_url': 'https://example.invalid/source'}
        self.check('제도 변경', True, **kw)
        self.check('제도 변경', False, **{**kw, '_body_source_hash': 'bad'})
        self.check('제도 변경', False, **{**kw, '_body_failed': True})
if __name__ == '__main__':
    unittest.main(verbosity=2)
