"""Frozen generation contract and final native HTML regression; no LLM or SMTP."""
import contextlib
import hashlib
import html
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_risk_subscription as integration_cases
from risk_result_validator import digest, validate, validate_action_plan

ROOT = Path(__file__).resolve().parent
CASES = json.loads((ROOT/'tests/fixtures/risk_care_cases.json').read_text())['cases']
OUTPUTS = json.loads((ROOT/'tests/fixtures/risk_care_generated.json').read_text())['outputs']


class Writing(unittest.TestCase):
    def test_verified_market_action_uses_portfolio_credit_without_company_attribution(self):
        for has_credit in (True, False):
            with self.subTest(has_credit=has_credit):
                Path('seen_news.json').write_bytes(self.integration.before)
                queue=self.integration.fixture()
                job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
                body='코스피가 급락하며 서킷브레이커가 발동했다.'
                item=job['input']['items'][0]
                item.update(title=body,description=body,desc=body,keyword='증시 급락')
                job['input']['raw_articles']=[dict(item)]
                job['body_manifest'][0]['body']=body
                action=('시장 급락 관련 보유 여신종목의 종가와 담보평가 반영을 거래소 시세·당사 계좌기준으로 대조한다. '
                        '추가 하락으로 담보부족이 발생하면 해당 계좌의 반대매매 예정 내역과 고객 안내를 확인한다.')
                plan={'event_anchor':'급락','current_task':'보유 여신종목의 종가와 담보평가 반영',
                      'check_source':'거래소 시세·당사 계좌기준','followup_condition':'추가 하락으로 담보부족이 발생하면',
                      'followup_task':'해당 계좌의 반대매매 예정 내역과 고객 안내를 확인한다'}
                analysis=result['analyses']['one']
                analysis.update(entity='',entities=[],event_type='기타리스크',base_grade='긴급',
                    fact_summary=body,action=action,action_plan=plan,customer_notice=None,
                    judgment={'핵심사건':'국내 증시 급락','손실주체':'주주','당사연관':'직접','확정여부':'확정'},
                    evidence=[{'source_segment':'body','source_hash':hashlib.sha256(body.encode()).hexdigest(),'quote':body}])
                job['action_quality_version']=1
                job['input_hash']=result['input_hash']=digest(job['input'])
                job['body_manifest_hash']=result['body_manifest_hash']=digest(job['body_manifest'])
                rows=[{'종목명':'가상기업','종목코드':'990001','종목유형':'주식','잔고(억)':'150','고객수':'1'}]
                if has_credit:
                    rows.append({**rows[0],'종목유형':'여신','잔고(억)':'40'})
                smtp=integration_cases.SMTP()
                with patch.object(self.bot,'load_exposure_data',return_value={'가상기업':rows}), \
                     contextlib.redirect_stdout(io.StringIO()):
                    if has_credit:
                        self.integration.run_consume(queue,smtp)
                    else:
                        with self.assertRaisesRegex(ValueError,'최종 문구 불일치'):
                            self.integration.run_consume(queue,smtp)
                if has_credit:
                    self.assertNotIn('대응방안 미완결 의심', queue.data['logs/test.json']['log'])
                    self.assertTrue(smtp.calls)
                    self.assertIn(html.escape(action,quote=True),queue.data['previews/test.json']['html'])
                    self.assertEqual(result['analyses']['one']['entity'],'')
                else:
                    self.assertEqual(smtp.calls,[])

    def action_plan_fixture(self):
        queue=self.integration.fixture()
        job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        body=('가상방산은 입찰제한 대상 사업과 적용 기간을 공시했다. '
              '집행정지 여부는 법원의 판단을 기다리고 있으며 신규 수주 영향은 아직 확정되지 않았다.')
        action=('가상방산 보유 주식의 평가손을 재산출 → 입찰제한 대상 사업·기간을 회사 공시와 대조 → '
                '법원의 집행정지 결정이 나오면 신규 수주에 미치는 영향을 재검토')
        plan={'event_anchor':'입찰제한','current_task':'가상방산 보유 주식의 평가손을 재산출',
              'check_source':'회사 공시','followup_condition':'법원의 집행정지 결정이 나오면',
              'followup_task':'신규 수주에 미치는 영향을 재검토'}
        item=job['input']['items'][0]
        item.update(title='가상방산 입찰제한 공시, 집행정지 법원 판단 대기',description=body,desc=body,keyword='입찰제한')
        job['input']['raw_articles']=[dict(item)]
        job['body_manifest'][0].update(body=body,body_status='verified')
        a=result['analyses']['one']
        a.update(entity='가상방산',entities=['가상방산'],event_type='금감원제재',base_grade='주의',
                 fact_summary=body,action=action,action_plan=plan,customer_notice=None,
                 judgment={'핵심사건':'입찰제한','손실주체':'주주','당사연관':'직접','확정여부':'확정'},
                 evidence=[{'source_segment':'body','source_hash':hashlib.sha256(body.encode()).hexdigest(),'quote':body}])
        job['action_quality_version']=1
        job['input_hash']=result['input_hash']=digest(job['input'])
        job['body_manifest_hash']=result['body_manifest_hash']=digest(job['body_manifest'])
        return queue

    def test_new_caution_card_keeps_action_and_care_without_changing_legacy_scope(self):
        notice='가상방산의 입찰제한이 공시됐습니다. 회사 공시의 대상 사업과 적용 기간, 보유 수량과 주문 가능 상태를 확인해 주세요.'
        observations=[]
        for enabled in (False,True):
            with self.subTest(enabled=enabled):
                Path('seen_news.json').write_bytes(self.integration.before)
                queue=self.action_plan_fixture()
                job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
                job['action_quality_version']=2
                if enabled:job['caution_care_version']=1
                a=result['analyses']['one'];a.pop('action_plan');a['customer_notice']=notice
                exposure={'가상방산':[{'종목명':'가상방산','종목코드':'990001','종목유형':'주식',
                                       '잔고(억)':'150','고객수':'1'}]}
                smtp=integration_cases.SMTP()
                with patch.object(self.bot,'load_exposure_data',return_value=exposure),contextlib.redirect_stdout(io.StringIO()):
                    self.integration.run_consume(queue,smtp)
                document=queue.data['previews/test.json']['html']
                self.assertIn(html.escape(a['action'],quote=True),document)
                self.assertEqual(html.escape(notice,quote=True) in document,enabled)
                self.assertEqual(queue.data['filter-logs/test.json']['final'][0]['grade'],'주의')
                self.assertTrue(smtp.calls)
                final=queue.data['filter-logs/test.json']['final'][0]
                observations.append((final['grade'],final['_risk_score'],[c[0] for c in smtp.calls]))
        self.assertEqual(observations[0],observations[1])

    def test_market_event_demoted_to_caution_keeps_both_writing_blocks(self):
        queue=self.integration.fixture();job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        job.update(action_quality_version=2,caution_care_version=1)
        body='코스피가 급락하며 서킷브레이커가 발동했다.'
        item=job['input']['items'][0];item.update(title='반도체가 끌고 외국인이 결정…시장 시험대',
            description='검색 요약은 사건 설명을 대신하지 않는다.',
            desc='검색 요약은 사건 설명을 대신하지 않는다.',keyword='증시 급락')
        job['input']['raw_articles']=[dict(item)];job['body_manifest'][0]['body']=body
        action='거래소 시세와 보유계좌의 평가금액을 대조하고, 신용거래 계좌의 담보부족·반대매매 예정 내역을 확인한다.'
        notice='시장 변동성이 커졌습니다. 보유자산의 평가금액과 주문 가능 상태를 확인해 주세요.'
        a=result['analyses']['one'];a.update(entity='',entities=[],event_type='기타리스크',base_grade='긴급',
            fact_summary=body,action=action,customer_notice=notice,
            judgment={'핵심사건':'국내 증시 급락','손실주체':'주주','당사연관':'직접','확정여부':'확정'},
            evidence=[{'source_segment':'body','source_hash':hashlib.sha256(body.encode()).hexdigest(),'quote':body}])
        job['input_hash']=result['input_hash']=digest(job['input'])
        job['body_manifest_hash']=result['body_manifest_hash']=digest(job['body_manifest'])
        stock={'종목명':'가상기업','종목코드':'990001','종목유형':'주식','잔고(억)':'150','고객수':'1'}
        exposure={'가상기업':[stock,{**stock,'종목유형':'여신','잔고(억)':'40'}]}
        with patch.object(self.bot,'load_exposure_data',return_value=exposure),contextlib.redirect_stdout(io.StringIO()):
            self.integration.run_consume(queue,integration_cases.SMTP())
        final=queue.data['filter-logs/test.json']['final'][0]
        self.assertEqual(final['grade'],'주의')
        document=queue.data['previews/test.json']['html']
        self.assertIn(html.escape(body,quote=True),document)
        self.assertNotIn(item['desc'],document)
        self.assertIn(html.escape(action,quote=True),document)
        self.assertIn(html.escape(notice,quote=True),document)

    def test_new_care_contract_keeps_broker_notice_prohibition(self):
        queue=self.integration.fixture();job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        job.update(action_quality_version=2,caution_care_version=1)
        result['analyses']['one']['customer_notice']='당사 장애에 대해 사과드리며 복구를 보장합니다.'
        smtp=integration_cases.SMTP()
        with contextlib.redirect_stdout(io.StringIO()):self.integration.run_consume(queue,smtp)
        document=queue.data['previews/test.json']['html']
        self.assertNotIn('사과드리며',document)
        self.assertNotIn('고객케어 안내 추천 문구',document)
        self.assertTrue(smtp.calls)

    def test_caution_narrative_checkpoint_survives_finalize_and_native_html(self):
        from risk_review_session import begin,save_checkpoint,finalize
        queue=self.action_plan_fixture();job=queue.data['jobs/test.json']
        result=queue.data.pop('results/test.json');a=result['analyses']['one']
        action=a['action'];a.update(action='',customer_notice=None);a.pop('action_plan')
        job.update(action_quality_version=2,caution_care_version=1,review_evidence_version=1,
                   delivery_focus_version=2,review_pass_version=2,exclusion_review_version=2)
        cp={k:job[k] for k in ('job_id','input_hash','policy_hash','body_manifest_hash')}
        cp.update(covered_ids=['one'],classifications=result['classifications'],analyses=result['analyses'],event_groups=[])
        from risk_continuity import freeze_exposure
        from risk_queue import now
        queue.data.update(freeze_exposure(job,Path('exposure_data.csv').read_bytes(),now().isoformat()))
        begin(queue,'test','writer','a'*40,'automation')
        save_checkpoint(queue,'test','writer',cp)
        notice='가상방산의 입찰제한이 공시됐습니다. 보유 수량과 회사 공시의 대상 사업·적용 기간을 확인해 주세요.'
        writing={k:job[k] for k in ('job_id','input_hash','policy_hash','body_manifest_hash')}
        writing.update(covered_ids=[],classifications=[],analyses={},event_groups=[],
                       narratives={'one':{'action':action,'customer_notice':notice}})
        save_checkpoint(queue,'test','writer',writing)
        finalize(queue,'test','writer')
        stock={'종목명':'가상방산','종목코드':'990001','종목유형':'주식','잔고(억)':'150','고객수':'1'}
        smtp=integration_cases.SMTP()
        with patch.object(self.bot,'load_exposure_data',return_value={'가상방산':[stock]}),contextlib.redirect_stdout(io.StringIO()):
            self.integration.run_consume(queue,smtp)
        document=queue.data['previews/test.json']['html']
        self.assertIn(html.escape(action,quote=True),document)
        self.assertIn(html.escape(notice,quote=True),document)
        self.assertIn('고객케어 안내 추천 문구',document)
        self.assertEqual(queue.data['jobs/test.json']['status'],'delivery_complete')
        self.assertTrue(smtp.calls)

    def test_caution_care_keeps_solicitation_and_unsupported_credit_guards(self):
        queue=self.action_plan_fixture();job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        job.update(action_quality_version=2,caution_care_version=1)
        result['analyses']['one'].pop('action_plan')
        result['analyses']['one']['customer_notice']='가상방산 공시와 보유 수량을 확인해 주세요. 지금 매수하셔야 합니다. 신용계좌의 반대매매 일정을 점검하세요.'
        stock={'종목명':'가상방산','종목코드':'990001','종목유형':'주식','잔고(억)':'150','고객수':'1'}
        with patch.object(self.bot,'load_exposure_data',return_value={'가상방산':[stock]}),contextlib.redirect_stdout(io.StringIO()):
            self.integration.run_consume(queue,integration_cases.SMTP())
        document=queue.data['previews/test.json']['html']
        self.assertIn('가상방산 공시와 보유 수량을 확인해 주세요.',document)
        self.assertNotIn('지금 매수하셔야',document)
        self.assertNotIn('신용계좌의 반대매매 일정을',document)

    def test_execution_plan_rejects_missing_generic_or_ungrounded_parts(self):
        import copy
        queue=self.action_plan_fixture()
        job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        validate(result,job,job['input'],job['body_manifest'])
        for fault in ('missing','generic','nominal','source','condition','final_trim'):
            a=copy.deepcopy(result['analyses']['one'])
            with self.subTest(fault=fault):
                if fault=='missing': a.pop('action_plan')
                elif fault=='generic':
                    a['action_plan']['followup_task']='평가 영향 점검'
                    a['action']+=' → 평가 영향 점검'
                elif fault=='nominal':
                    previous=a['action_plan']['current_task']
                    a['action_plan']['current_task']='가상방산 보유 주식의 평가 변동과 입찰제한 효력을 회사 공시로 대조'
                    a['action']=a['action'].replace(previous,a['action_plan']['current_task'])
                elif fault=='source':
                    a['action_plan']['event_anchor']='확정 부도'
                    a['action']+=' → 확정 부도'
                elif fault=='condition': a['action_plan']['followup_condition']='회사 공시'
                with self.assertRaises(ValueError):
                    validate_action_plan(a,job['body_manifest'][0]['body'],
                                         action=a['action'][:25] if fault=='final_trim' else None)

    def test_native_action_plan_survives_and_trimmed_action_blocks_smtp(self):
        queue=self.action_plan_fixture()
        exposure={'가상방산':[{'종목명':'가상방산','종목코드':'990001','종목유형':'주식','잔고(억)':'150','고객수':'1'}]}
        smtp=integration_cases.SMTP()
        with patch.object(self.bot,'load_exposure_data',return_value=exposure),contextlib.redirect_stdout(io.StringIO()):
            self.integration.run_consume(queue,smtp)
        action=queue.data['results/test.json']['analyses']['one']['action']
        document=queue.data['previews/test.json']['html']
        self.assertIn(html.escape(action,quote=True),document)
        self.assertNotIn('action_plan',document)
        self.assertTrue(smtp.calls)
        # Recreate pristine synthetic history and mutate the real sanitizer path.
        Path('seen_news.json').write_bytes(self.integration.before)
        queue2=self.action_plan_fixture()
        smtp2=integration_cases.SMTP()
        with patch.object(self.bot,'load_exposure_data',return_value=exposure), \
             patch.object(self.bot,'dedup_action_phrases',return_value=('가상방산 평가 영향 점검',[])), \
             contextlib.redirect_stdout(io.StringIO()), \
             self.assertRaisesRegex(ValueError,'최종 문구 불일치'):
            self.integration.run_consume(queue2,smtp2)
        self.assertEqual(smtp2.calls,[])
        self.assertEqual(Path('seen_news.json').read_bytes(),self.integration.before)

    def test_action_rows_preserve_asset_types_splits_and_deduplicate_alias_references(self):
        credit={'종목명':'가상방산','종목코드':'990001','종목유형':'여신','잔고(억)':'40'}
        stock={'종목명':'가상방산','종목코드':'990001','종목유형':'주식','잔고(억)':'150'}
        split=dict(stock, **{'잔고(억)':'30'})
        exposure={'가상방산':[credit,stock,split]}
        rows=self.bot.action_exposure_rows(['가상방산','(주)가상방산','가상방산'],exposure)
        self.assertEqual([id(r) for r in rows],[id(credit),id(stock),id(split)])
        self.assertEqual(sum(float(r['잔고(억)']) for r in rows if r['종목유형']=='주식'),180)

    def test_same_code_credit_first_retains_native_plan_and_html(self):
        queue=self.action_plan_fixture()
        analysis=queue.data['results/test.json']['analyses']['one']
        analysis['action']+='하고 고객 안내 준비'
        analysis['action_plan']['followup_task']+='하고 고객 안내 준비'
        rows=[{'종목명':'가상방산','종목코드':'990001','종목유형':kind,
               '잔고(억)':balance,'고객수':'1'} for kind,balance in [('여신','40'),('주식','150')]]
        smtp=integration_cases.SMTP()
        with patch.object(self.bot,'load_exposure_data',return_value={'가상방산':rows}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.integration.run_consume(queue,smtp)
        document=queue.data['previews/test.json']['html']
        for key in ('followup_condition','followup_task'):
            self.assertIn(html.escape(analysis['action_plan'][key],quote=True),document)
        self.assertEqual(len(smtp.calls),3)

    def test_notice_removal_preserves_condition_and_unrelated_task_but_guard_still_blocks(self):
        action=('가상방산 평가손을 재산출하고 회사 공시와 대조 → '
                '추가 어닝쇼크가 공시되면 담보부족 대응 대상을 재분류하고 고객 안내 준비')
        plan={'event_anchor':'어닝쇼크','current_task':'가상방산 평가손을 재산출',
              'check_source':'회사 공시','followup_condition':'추가 어닝쇼크가 공시되면',
              'followup_task':'담보부족 대응 대상을 재분류하고 고객 안내 준비'}
        credit=[{'종목유형':'여신','잔고(억)':'40'}]
        cleaned,removed=self.bot.strip_unsupported_action_clauses(action,credit)
        self.assertIn(plan['followup_condition'],cleaned)
        self.assertIn('담보부족 대응 대상을 재분류',cleaned)
        self.assertNotIn('고객 안내 준비',cleaned)
        self.assertTrue(removed)
        analysis={'action':action,'action_plan':plan,'body_status':'verified','base_grade':'주의'}
        with self.assertRaisesRegex(ValueError,'followup_task'):
            validate_action_plan(analysis,'추가 어닝쇼크가 공시됐다',action=cleaned)
        stock=credit+[{'종목유형':'주식','잔고(억)':'150'}]
        self.assertEqual(self.bot.strip_unsupported_action_clauses(action,stock),(action,[]))

    def test_unheld_hsbc_native_reference_path_does_not_invent_exposure(self):
        queue=self.action_plan_fixture()
        job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        # Synthetic event text; exercise the real no-exposure downgrade before
        # action generation, rather than treating an isolated sanitizer as send scope.
        old=json.dumps({'job':job,'result':result},ensure_ascii=False)
        pair=json.loads(old.replace('가상방산','HSBC'))
        job,result=pair['job'],pair['result']
        body=job['body_manifest'][0]['body']
        result['analyses']['one']['evidence'][0]['source_hash']=hashlib.sha256(body.encode()).hexdigest()
        job['input_hash']=result['input_hash']=digest(job['input'])
        job['body_manifest_hash']=result['body_manifest_hash']=digest(job['body_manifest'])
        queue.data.update({'jobs/test.json':job,'results/test.json':result})
        smtp=integration_cases.SMTP()
        with patch.object(self.bot,'load_exposure_data',return_value={}),contextlib.redirect_stdout(io.StringIO()):
            self.integration.run_consume(queue,smtp)
        final=queue.data['filter-logs/test.json']['final']
        self.assertTrue(final)
        self.assertEqual(final[0]['grade'],'참고')
        self.assertTrue(final[0]['_grade_locked'])
        self.assertNotIn(html.escape(result['analyses']['one']['action'],quote=True),
                         queue.data['previews/test.json']['html'])
        self.assertEqual(queue.data['metrics/test.json']['provider_route_calls'].get('action',0),0)
        self.assertEqual(self.bot.find_exposure('HSBC',{}),[])

    def test_same_ticker_stock_and_credit_keep_their_supported_actions(self):
        # A ticker can have both stock and credit positions. Neither row is a
        # duplicate of the other, even when the issuer name is also identical.
        stock={'종목명':'가상방산','종목코드':'990001','종목유형':'주식',
               '잔고(억)':'150','고객수':'1'}
        credit={**stock,'종목유형':'여신','잔고(억)':'68'}
        for positions in ([credit,stock,credit],[stock,credit,stock]):
            with self.subTest(first_type=positions[0]['종목유형']):
                Path('seen_news.json').write_bytes(self.integration.before)
                queue=self.action_plan_fixture()
                analysis=queue.data['results/test.json']['analyses']['one']
                previous=analysis['action_plan']['followup_task']
                analysis['action_plan']['followup_task']=previous+'하고 고객 안내 준비'
                analysis['action']=analysis['action'].replace(
                    previous,analysis['action_plan']['followup_task'])
                captured=[]
                native_strip=self.bot.strip_unsupported_action_clauses
                def capture(action,rows):
                    captured.append([r['종목유형'] for r in rows])
                    return native_strip(action,rows)
                smtp=integration_cases.SMTP()
                with patch.object(self.bot,'load_exposure_data',
                        return_value={'가상방산':positions}), \
                     patch.object(self.bot,'strip_unsupported_action_clauses',capture), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.integration.run_consume(queue,smtp)
                self.assertTrue(captured)
                self.assertTrue(all(sorted(kinds)==['여신','주식'] for kinds in captured))
                self.assertIn(html.escape(analysis['action'],quote=True),
                              queue.data['previews/test.json']['html'])
                self.assertEqual(queue.data['jobs/test.json']['status'],'delivery_complete')
                self.assertTrue(smtp.calls)

    def setUp(self):
        self.integration = integration_cases.Integration()
        self.integration.setUp()
        self.bot = self.integration.bot

    def tearDown(self):
        self.integration.tearDown()

    def test_action_truncation_warning_distinguishes_complete_endings(self):
        for text in ('영향을 재검토한다.', '잔고를 확인한다', '담보비율 점검.', '고객에게 일정을 안내하세요.', '공시를 확인하세요'):
            with self.subTest(text=text):
                self.assertFalse(self.bot._action_looks_incomplete(text))
        for text in ('영향을 재검토한', '지정 확정 시 상', '잔고를 확인하고', '고객에게 안내하세', '안내하세요한다', '하세요.'):
            with self.subTest(text=text):
                self.assertTrue(self.bot._action_looks_incomplete(text))

    def article(self, case):
        output = OUTPUTS[case['id']]
        return {'id':1,'article_id':'care','title':case['title'],
                'body':case['body'],'url':'https://example.invalid/care',
                'keyword':case['event_type'],'event_type':case['event_type'],
                'entity':case['entity'],'entities':[case['entity']],
                'grade':case['grade'],'_risk_score':8.2 if case['grade']=='긴급' else 2.0,
                '_ai_confidence':0.95,'pub_str':'가상 검수',**output}

    def render(self, article):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.bot.build_email_html([article],1,'가상 검수',exposure_data={},
                                            ref_date='',today_str='가상 검수')

    def test_frozen_generation_covers_every_fixed_source_and_keeps_uncertainty(self):
        self.assertEqual(set(OUTPUTS),{c['id'] for c in CASES})
        for case in CASES:
            with self.subTest(case=case['id']):
                out=OUTPUTS[case['id']]
                self.assertLessEqual(len(out['action']),120)
                self.assertLessEqual(out['action'].count('→'),2)
                if case.get('must_suppress_notice'):
                    self.assertIsNone(out['customer_notice'])
                    continue
                notice=out['customer_notice']
                self.assertLessEqual(len(notice),190)
                self.assertLessEqual(len(notice.splitlines()),5)
                for required in case['notice_required']:
                    self.assertIn(required,notice)
                for forbidden in case['notice_forbidden']:
                    self.assertNotIn(forbidden,notice)
                self.assertIn(case['entity'],out['action'])
                self.assertNotRegex(out['action']+notice,r'담보비율|신용융자|OB 진행|추가 납입')

    def test_native_html_keeps_complete_customer_care_and_action(self):
        for case in CASES:
            if case.get('must_suppress_notice'):
                continue
            with self.subTest(case=case['id']):
                article=self.article(case)
                document=self.render(article)
                # Check exact payload, including the final customer instruction;
                # a badge or a successful HTML build is insufficient.
                self.assertTrue(html.escape(article['action'],quote=True) in document,
                                case['id']+': complete action payload missing from native HTML')
                self.assertTrue(html.escape(article['customer_notice'],quote=True) in document,
                                case['id']+': complete customer care/final instruction missing from native HTML')
                self.assertIn('고객케어 안내 추천 문구',document)

    def test_notice_suppression_and_html_escaping_are_preserved(self):
        for case in CASES:
            if not case.get('must_suppress_notice'):
                continue
            document=self.render(self.article(case))
            self.assertNotIn('고객케어 안내 추천 문구',document)
        article=self.article(CASES[0])
        article['customer_notice']+='<script>bad()</script>'
        document=self.render(article)
        self.assertNotIn('<script>bad()',document)
        self.assertIn('&lt;script&gt;',document)

    def test_source_contract_and_native_consumer_keep_care_payload(self):
        case=CASES[0]
        queue=self.integration.fixture()
        job,result=queue.data['jobs/test.json'],queue.data['results/test.json']
        item=job['input']['items'][0]
        item.update(title=case['title'],description=case['body'],desc=case['body'],keyword=case['event_type'])
        job['input']['raw_articles']=[dict(item)]
        job['body_manifest'][0].update(body=case['body'],body_status='verified')
        out=OUTPUTS[case['id']]
        analysis=result['analyses']['one']
        analysis.update(entity=case['entity'],entities=[case['entity']],event_type=case['event_type'],
                        fact_summary=case['body'],action=out['action'],customer_notice=out['customer_notice'],
                        judgment={'핵심사건':case['judgment_event'],'손실주체':'주주','당사연관':'직접','확정여부':'확정'},
                        evidence=[{'source_segment':'body','source_hash':hashlib.sha256(case['body'].encode()).hexdigest(),'quote':case['body']}])
        job['input_hash']=result['input_hash']=digest(job['input'])
        job['body_manifest_hash']=result['body_manifest_hash']=digest(job['body_manifest'])
        validate(result,job,job['input'],job['body_manifest'])
        # Use a matching synthetic stock holding; there are no credit/loan rows.
        exposure={case['entity']:[{'종목명':case['entity'],'종목코드':'990001','종목유형':'주식','잔고(억)':'150','고객수':'1'}]}
        with patch.object(self.bot,'load_exposure_data',return_value=exposure):
            smtp=integration_cases.SMTP()
            with contextlib.redirect_stdout(io.StringIO()):
                self.integration.run_consume(queue,smtp)
        document=queue.data['previews/test.json']['html']
        self.assertTrue(html.escape(out['customer_notice'],quote=True) in document,
                        'native consume removed or truncated the complete customer care payload')
        self.assertIn(case['entity'],document)
        self.assertEqual(queue.data['jobs/test.json']['status'],'delivery_complete')

    def test_action_prompt_cannot_restore_the_known_over_compression_instruction(self):
        # This is a policy regression, not a semantic quality score.
        prompt=(ROOT/'action_prompt.txt').read_text()
        self.assertFalse('한 조치는 25자 안팎으로 끊는다' in prompt,
                         'known over-compression instruction was restored')
        self.assertFalse("'무슨 일 + 무엇을 확인하라'만 담는다" in prompt,
                         'customer impact/method explanation was removed from writing instructions')
        policy=json.loads((ROOT/'risk_policy.json').read_text())
        self.assertEqual(policy['action_rules']['sha256'],hashlib.sha256(prompt.encode()).hexdigest())


if __name__=='__main__':
    unittest.main()
