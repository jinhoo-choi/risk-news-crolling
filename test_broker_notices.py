"""공지 파서·부분 실패 회귀. 공개 응답 fixture와 mock만 사용하며 네트워크/메일 호출 없음."""
import csv
from contextlib import ExitStack
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import requests
import broker_notices as b
from notice_filter import NOTICE_KEYWORDS, matches_notice_title

FIXTURES = Path(__file__).parent / 'tests/fixtures/broker_notices'


def response(kind, *, status=200, body=None):
    res = requests.Response()
    res.status_code = status
    res.url = next(x['url'] for x in b.BROKERS if x['type'] == kind)
    if body is None:
        suffix = '.html' if kind in ('miraeasset', 'nhqv', 'shinhan') else '.json'
        text = (FIXTURES / (kind + suffix)).read_text(encoding='utf-8')
        res._content = text.encode('euc-kr' if suffix == '.html' else 'utf-8')
    else:
        res._content = body.encode('euc-kr' if kind == 'shinhan' else 'utf-8')
    res.encoding = 'utf-8'
    return res


class BrokerNoticeTests(unittest.TestCase):
    def setUp(self):
        self.brokers = {x['type']: x for x in b.BROKERS}
        self.io_stack = ExitStack()
        self.addCleanup(self.io_stack.close)
        self.guards = [self.io_stack.enter_context(patch(target, side_effect=AssertionError(
            'Unexpected external I/O in offline test: ' + target))) for target in (
                'requests.sessions.Session.request', 'smtplib.SMTP', 'smtplib.SMTP_SSL',
                'socket.create_connection', 'socket.socket.connect')]

    def tearDown(self):
        for guard in self.guards:
            guard.assert_not_called()

    def test_public_html_lists_and_real_detail_links(self):
        for kind, count, title, key, value in [
            ('miraeasset', 10, '㈜엘리스그룹 기업공개 공모 안내', 'messageId', '2343188'),
            ('nhqv', 12, '홈페이지 내 국내주식 등 거래서비스 종료 안내', 'main_no', '12818'),
        ]:
            with self.subTest(kind=kind):
                items = b.parse_notices(response(kind), self.brokers[kind])
                self.assertEqual(len(items), count)
                self.assertEqual(items[0]['title'], title)
                self.assertEqual(parse_qs(urlparse(items[0]['url']).query)[key], [value])
                self.assertTrue(all(set(x) == {'date', 'company', 'title', 'url', 'published_date'} for x in items))
                self.assertTrue(all(x['url'].startswith('https://') for x in items))
                self.assertFalse(any('.pdf' in x['title'] for x in items))

    def test_public_json_lists_and_case_mixed_notice_types(self):
        for kind, count, title, key, value in [
            ('samsung', 10, '㈜엘리스그룹 코스닥시장 상장 공모 안내', 'MenuSeqNo', '24571'),
            ('toss', 20, '국내/해외 상장 단일종목 레버리지 상품 모의거래 이수 의무화 안내', 'id', '23890'),
        ]:
            with self.subTest(kind=kind):
                items = b.parse_notices(response(kind), self.brokers[kind])
                self.assertEqual(len(items), count)
                self.assertEqual(items[0]['title'], title)
                self.assertEqual(parse_qs(urlparse(items[0]['url']).query)[key], [value])
        self.assertIn('[국내] 종목등급 및 증거금률 변경 안내', [x['title'] for x in items])

    def test_official_publication_dates_are_not_collection_dates(self):
        for kind, expected in [('miraeasset', '2026-10-06'), ('nhqv', '2026-04-15')]:
            items = b.parse_notices(response(kind), self.brokers[kind])
            self.assertEqual(items[0]['published_date'], expected)
        matched = [x for x in b.parse_notices(response('shinhan'), self.brokers['shinhan'])
                   if matches_notice_title(x['title'])]
        self.assertEqual([x['published_date'] for x in matched],
                         ['2026-10-15', '2026-10-14', '2026-10-13', '2026-10-12'])

    def test_json_uses_publication_field_not_update_or_title_date(self):
        for kind, field in [('samsung', 'procDTime2'), ('toss', 'displayDt')]:
            data = response(kind).json()
            row = data['list'][0] if kind == 'samsung' else data['result']['list'][0]
            row[field] = '2026-10-15T16:30:00Z'
            row['updatedAt'] = '2026-10-17T09:00:00'
            items = b.parse_notices(response(kind, body=json.dumps(data)), self.brokers[kind])
            self.assertEqual(items[0]['published_date'], '2026-10-16')
            row[field] = None
            items = b.parse_notices(response(kind, body=json.dumps(data)), self.brokers[kind])
            self.assertEqual(items[0]['published_date'], '')

    def test_date_validation_and_kst_boundary(self):
        for value in ('2026-10-16', '2026.10.16', '2026/10/16', '20261016',
                      '2026-10-16 00:00:00.0', '2026-10-15T15:00:00Z'):
            self.assertEqual(b.publication_date(value), '2026-10-16')
        self.assertEqual(b.publication_date('2026-10-15T14:59:59Z'), '2026-10-15')
        for value in (None, '', 20261016, '2026-02-30', '대출 변경(2026/10/16)'):
            self.assertEqual(b.publication_date(value), '')

    def test_legacy_parser_requires_a_separate_unambiguous_row_date(self):
        html = '<tbody><tr><td><a href="/1">대출 변경(2026/10/16)</a></td><td>2026.10.15</td></tr>' \
               '<tr><td><a href="/2">신용 변경(2026/10/16)</a></td></tr></tbody>'
        items = b.parse_generic(html, 'https://example.invalid', 'KB증권')
        self.assertEqual([x['published_date'] for x in items], ['2026-10-15', ''])

    def test_legacy_csv_gets_verified_date_and_newest_same_title_url(self):
        today = b.datetime.now(b.KST).strftime('%Y-%m-%d')
        base = dict(date=today, company='신한투자증권', title='신용 변경', url='https://example.invalid/old')
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'DATA_DIR', tmp):
            path = Path(tmp)/'신한투자증권.csv'
            with open(path, 'w', encoding='utf-8-sig', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=list(base))
                writer.writeheader()
                writer.writerow(base)
            current = dict(base, published_date=today, url='https://example.invalid/new')
            b.save_csv(base['company'], [current])
            b.save_csv(base['company'], [dict(base, published_date='2020-01-01')])
            with open(path, encoding='utf-8-sig') as f:
                self.assertEqual(list(csv.DictReader(f)), [current])

    def test_samsung_fixed_rows_are_included_once(self):
        res = response('samsung')
        data = res.json()
        data['fixlist'] = [data['list'][0]]
        res._content = json.dumps(data).encode()
        self.assertEqual(len(b.parse_notices(res, self.brokers['samsung'])), 10)

    def test_explicit_zero_json_is_empty(self):
        for kind, data in [('samsung', {'list': [], 'fixlist': [], 'totalCount': 0}),
                           ('toss', {'result': {'list': [], 'pagingParam': {'totalRowSize': 0}}})]:
            self.assertEqual(b.parse_notices(response(kind, body=json.dumps(data)), self.brokers[kind]), [])

    def test_unexpected_structure_is_error_not_zero(self):
        for kind in ('miraeasset', 'nhqv', 'samsung', 'toss', 'shinhan'):
            with self.subTest(kind=kind):
                state = {}
                with patch.object(b.requests, 'get', return_value=response(kind, body='<html>로그인</html>')):
                    self.assertEqual(b.crawl_broker(self.brokers[kind], state), [])
                self.assertEqual(state['status'], 'error')
                self.assertEqual(state['http_status'], 200)

    def test_nonempty_total_with_zero_rows_is_error(self):
        res = response('samsung', body='{"list":[],"fixlist":[],"totalCount":10}')
        with self.assertRaises(ValueError):
            b.parse_notices(res, self.brokers['samsung'])

    def test_malformed_html_detail_link_is_error(self):
        for kind in ('miraeasset', 'nhqv'):
            res = response(kind)
            res._content = res.content.replace(b'view(', b'changed(').replace(b'viewUp(', b'changed(')
            with self.assertRaises(ValueError):
                b.parse_notices(res, self.brokers[kind])

    def test_http_404_and_timeout_are_distinct(self):
        for effect, expected, code in [(response('samsung', status=404), 'HTTPError', 404),
                                       (requests.Timeout('timeout'), 'Timeout', None)]:
            state = {}
            args = {'side_effect': effect} if isinstance(effect, Exception) else {'return_value': effect}
            with patch.object(b.requests, 'get', **args):
                self.assertEqual(b.crawl_broker(self.brokers['samsung'], state), [])
            self.assertEqual((state['status'], state['error_type'], state['http_status']), ('error', expected, code))

    def test_legacy_paths_and_parser_are_preserved(self):
        urls = {'kb': 'https://www.kbsec.com/go.able?linkcd=s10503',
                'kiwoom': 'https://www.kiwoom.com/h/customer/board/VNoticeTypeHView'}
        for kind, url in urls.items():
            self.assertEqual(self.brokers[kind]['url'], url)
            res = response(kind, body='<table><tbody><tr><td><a href="/notice/1">기존 공지사항 안내</a></td></tr></tbody></table>')
            self.assertEqual(b.parse_notices(res, self.brokers[kind]), b.parse_generic(res.text, url, self.brokers[kind]['company']))

    def test_csv_published_date_and_existing_dedup(self):
        item = {'date': b.datetime.now(b.KST).strftime('%Y-%m-%d'), 'company': '삼성증권', 'title': '신용 테스트 공지', 'url': 'https://example.com/1', 'published_date': ''}
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'DATA_DIR', tmp):
            b.save_csv(item['company'], [item])
            b.save_csv(item['company'], [dict(item, url='https://example.com/2')])
            with open(Path(tmp)/'삼성증권.csv', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, ['date', 'company', 'title', 'url', 'published_date'])
                self.assertEqual(list(reader), [item])

    def test_exact_or_keywords_and_title_normalization(self):
        self.assertEqual(NOTICE_KEYWORDS, ('신용', '대출', '오류'))
        for title in ('신용 안내', '담보대출 조건 변경', '주문오류 안내',
                      '한국신용정보원 안내', '신용·대출·오류 안내',
                      '일반 행사 및 대출 변경 안내', '  신 용\n거래 안내  ',
                      '대&nbsp;출 안내', '오\t류 정정',
                      '전산 &lt;Error 대출&gt; 수정', 'API<Error 오류>안내',
                      '&#50724;&#47448; 정정'):
            with self.subTest(title=title):
                self.assertTrue(matches_notice_title(title))
        for title in (None, '', '  ', 0, 12, {}, '공모주 청약 안내',
                      '증거금률 변경', '담보비율 변경', '전산장애 복구 안내',
                      '한도 축소', '반대매매 급증', '오-류 안내'):
            with self.subTest(title=title):
                self.assertFalse(matches_notice_title(title))

    def test_legacy_html_extracts_title_text_before_filtering(self):
        html = '<tbody><tr><td><a href="/1"><b>오</b>류 정정 안내</a></td></tr>' \
               '<tr><td><a href="/2" title="신용">일반 행사 안내</a></td></tr>' \
               '<tr><td><a href="/3">대&nbsp;출 조건 안내</a></td></tr></tbody>'
        for kind in ('kb', 'kiwoom'):
            state = {}
            with patch.object(b.requests, 'get', return_value=response(kind, body=html)):
                rows = b.crawl_broker(self.brokers[kind], state)
            self.assertEqual([r['title'] for r in rows], ['오류 정정 안내', '대\xa0출 조건 안내'])
            self.assertEqual((state['count'], state['retained_count']), (3, 2))

    def test_shared_crawl_filter_is_applied_to_all_seven_feeds(self):
        titles = ['신용융자 안내', '담보대출 안내', '주문오류 정정', '일반 이벤트',
                  '담보 변경', '전산장애 안내', None, '']
        for broker in b.BROKERS:
            with self.subTest(company=broker['company']):
                rows = [dict(date='2026-10-08', company=broker['company'], title=t,
                             url=f'https://example.invalid/{i}') for i, t in enumerate(titles)]
                state = {}
                with patch.object(b.requests, 'get', return_value=response(broker['type'], body='')), \
                     patch.object(b, 'parse_notices', return_value=rows):
                    result = b.crawl_broker(broker, state)
                self.assertEqual(result, rows[:3])
                self.assertEqual((state['status'], state['count'], state['retained_count']),
                                 ('ok', 8, 3))

    def test_public_fixtures_raw_and_retained_counts(self):
        for kind, raw_count, retained_count in [('miraeasset', 10, 3), ('samsung', 10, 1),
                                               ('nhqv', 12, 1), ('toss', 20, 1), ('shinhan', 21, 4)]:
            with self.subTest(kind=kind):
                state = {}
                with patch.object(b.requests, 'get', return_value=response(kind)):
                    items = b.crawl_broker(self.brokers[kind], state)
                self.assertEqual((state['status'], state['count'], state['retained_count']),
                                 ('ok', raw_count, retained_count))
                self.assertEqual(len(items), retained_count)

    def test_valid_nonmatching_lists_stay_healthy(self):
        for broker in b.BROKERS:
            with self.subTest(company=broker['company']):
                rows = [dict(title='이벤트 공지', body='신용 대출 오류', company=broker['company'])]
                state = {}
                with patch.object(b.requests, 'get', return_value=response(broker['type'], body='')), \
                     patch.object(b, 'parse_notices', return_value=rows):
                    self.assertEqual(b.crawl_broker(broker, state), [])
                self.assertEqual((state['status'], state['count'], state['retained_count']),
                                 ('ok', 1, 0))

    def test_null_json_titles_remain_schema_errors(self):
        for kind in ('samsung', 'toss'):
            data = response(kind).json()
            row = data['list'][0] if kind == 'samsung' else data['result']['list'][0]
            row['ntcTitle1' if kind == 'samsung' else 'title'] = None
            state = {}
            with patch.object(b.requests, 'get', return_value=response(kind, body=json.dumps(data))):
                self.assertEqual(b.crawl_broker(self.brokers[kind], state), [])
            self.assertEqual(state['status'], 'error')
            self.assertEqual(state['error_type'], 'ValueError')

    def write_rows(self, path, rows):
        with open(path, 'w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=['date', 'company', 'title', 'url', 'published_date'])
            writer.writeheader()
            writer.writerows(rows)

    def test_csv_filters_new_and_existing_even_without_new_hits(self):
        today = b.datetime.now(b.KST).strftime('%Y-%m-%d')
        old = (b.datetime.now(b.KST) - b.timedelta(days=31)).strftime('%Y-%m-%d')
        base = dict(date=today, company='삼성증권', title='신용융자 안내', url='https://example.invalid/1', published_date='')
        irrelevant = dict(base, title='일반 이벤트')
        matching = dict(base, title='시스템 오류 정정', url='https://example.invalid/2')
        for incoming in ([], [irrelevant], [base], [irrelevant, matching]):
            with self.subTest(incoming=incoming), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(b, 'DATA_DIR', tmp):
                path = Path(tmp)/'삼성증권.csv'
                self.write_rows(path, [base, irrelevant, dict(base, title='대출 만료', date=old)])
                b.save_csv('삼성증권', incoming)
                expected = [base] + ([matching] if matching in incoming else [])
                with open(path, encoding='utf-8-sig') as f:
                    self.assertEqual(list(csv.DictReader(f)), expected)
                before = path.read_bytes()
                b.save_csv('삼성증권', [])
                self.assertEqual(path.read_bytes(), before)

    def test_expired_matching_title_is_refreshed_on_recollection(self):
        today = b.datetime.now(b.KST).strftime('%Y-%m-%d')
        cutoff = (b.datetime.now(b.KST) - b.timedelta(days=30)).strftime('%Y-%m-%d')
        old = (b.datetime.now(b.KST) - b.timedelta(days=31)).strftime('%Y-%m-%d')
        base = dict(date=today, company='삼성증권', title='신용융자 안내', url='https://example.invalid/1', published_date='')
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'DATA_DIR', tmp):
            path = Path(tmp)/'삼성증권.csv'
            boundary = dict(base, date=cutoff, title='대출 조건 안내')
            self.write_rows(path, [dict(base, date=old), boundary])
            b.save_csv('삼성증권', [base, dict(boundary, date=today)])
            with open(path, encoding='utf-8-sig') as f:
                self.assertEqual(list(csv.DictReader(f)), [boundary, base])

    def test_all_nonmatching_csv_becomes_header_only_on_healthy_save(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'DATA_DIR', tmp):
            path = Path(tmp)/'삼성증권.csv'
            self.write_rows(path, [dict(date='2026-10-08', company='삼성증권',
                                       title='일반 공지', url='https://example.invalid/1')])
            b.save_csv('삼성증권', [])
            with open(path, encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, ['date', 'company', 'title', 'url', 'published_date'])
                self.assertEqual(list(reader), [])

    def test_main_cleans_healthy_no_match_but_preserves_failed_source_csv(self):
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                Path('data').mkdir()
                today = b.datetime.now(b.KST).strftime('%Y-%m-%d')
                for company in ('KB증권', '삼성증권'):
                    self.write_rows(Path('data')/(company + '.csv'), [dict(
                        date=today, company=company, title='일반 이벤트', url='https://example.invalid/1')])
                failed_path = Path('data/삼성증권.csv')
                before = failed_path.read_bytes()
                def get(url, **kwargs):
                    kind = next(x['type'] for x in b.BROKERS if x['url'] == url)
                    return response(kind, status=404, body='Not Found') if kind == 'samsung' else response(kind, body='')
                with patch.object(b.requests, 'get', side_effect=get), \
                     patch.object(b, 'parse_notices', return_value=[{'title': '일반 이벤트'}]), \
                     patch.object(b.time, 'sleep'), patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': ''}):
                    self.assertEqual(b.main(), 0)
                self.assertEqual(failed_path.read_bytes(), before)
                with open('data/KB증권.csv', encoding='utf-8-sig') as f:
                    self.assertEqual(list(csv.DictReader(f)), [])
                report = json.loads(Path('broker_notices_status.json').read_text())
                self.assertEqual(report['failed_sources'], 1)
                self.assertEqual(report['sources'][3]['status'], 'ok')
                self.assertEqual(report['sources'][3]['retained_count'], 0)
            finally:
                os.chdir(old)

    def test_unreadable_existing_csv_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'DATA_DIR', tmp):
            path = Path(tmp)/'삼성증권.csv'
            path.write_bytes(b'\xff\xfe\x00')
            with self.assertRaises(UnicodeDecodeError):
                b.save_csv('삼성증권', [])
            self.assertEqual(path.read_bytes(), b'\xff\xfe\x00')

    def test_output_requires_today_publication_date_and_shared_title_filter(self):
        # Import the actual monitor with synthetic settings, without repository maps.
        env = {k: 'offline@example.invalid' for k in (
            'EMAIL_SENDER', 'EMAIL_PASSWORD', 'EMAIL_RECEIVER', 'ANTHROPIC_API_KEY',
            'NAVER_CLIENT_ID', 'NAVER_CLIENT_SECRET')}
        spec = importlib.util.spec_from_file_location('_offline_notice_monitor',
                                                     Path(__file__).with_name('naver_news_monitor.py'))
        monitor = importlib.util.module_from_spec(spec)
        real_exists = os.path.exists
        with patch.dict(os.environ, env), patch('os.path.exists', side_effect=lambda p:
                False if os.path.basename(p) in ('group_map.json', 'ticker_map.json') else real_exists(p)):
            spec.loader.exec_module(monitor)
        today = b.datetime.now(b.KST).strftime('%Y-%m-%d')
        yesterday = (b.datetime.now(b.KST) - b.timedelta(days=1)).strftime('%Y-%m-%d')
        stale = (b.datetime.now(b.KST) - b.timedelta(days=2)).strftime('%Y-%m-%d')
        base = dict(date=today, company='삼성증권', title='신용 안내', url='https://example.invalid/1', published_date=today)
        good = [base, dict(base, title='담보대출 안내', date=yesterday),
                dict(base, title='주문 오류 안내'), dict(base, title='신 용 거래 안내')]
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                Path('data').mkdir()
                bad = [dict(base, title=t) for t in ('이벤트 안내', '증거금률 변경', '담보 변경', '전산장애', None)]
                excluded = [dict(base, title='대출 오래된 공지', published_date=stale),
                            dict(base, title='대출 어제 등록', published_date=yesterday),
                            dict(base, title='대출 등록일 미확인', published_date=''),
                            dict(base, title='대출 미래 공지', published_date=(b.datetime.now(b.KST)+b.timedelta(days=1)).strftime('%Y-%m-%d'))]
                self.write_rows('data/dated.csv', good + bad + excluded)
                # Actual old four-column rows must not inherit collection date.
                with open('data/legacy.csv', 'w', encoding='utf-8-sig', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=['date', 'company', 'title', 'url'])
                    writer.writeheader()
                    writer.writerow({k: v for k, v in dict(base, title='대출 구형 행').items() if k != 'published_date'})
                self.write_rows('data/삼성증권.csv', [base])
                self.write_rows('data/broker_notices_merged.csv', [dict(base, title='신용 중복 합본')])
                notices = monitor.load_competitor_notices()
                self.assertEqual(notices, [{k: v for k, v in item.items() if k != 'published_date'}
                                           | {'date': item['published_date']} for item in good])
                html = monitor.build_competitor_html(notices, today)
                self.assertIn('경쟁사 신용·대출·오류 공지', html)
                self.assertIn('주문 오류 안내', html)
                self.assertNotIn('증거금률 변경', html)
                self.assertNotIn('대출 오래된 공지', html)
                for item in excluded:
                    self.assertNotIn(item['title'], html)
                self.assertNotIn('대출 구형 행', html)
            finally:
                os.chdir(old)

    def run_main(self, errors, *, error_status=404):
        def get(url, **kwargs):
            kind = next(x['type'] for x in b.BROKERS if x['url'] == url)
            if kind in errors:
                return response(kind, status=error_status, body='HTTP error')
            if kind in ('kb', 'kiwoom'):
                return response(kind, body='<tbody></tbody>')
            return response(kind)
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                summary = str(Path(tmp)/'summary.md')
                with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': summary}), patch.object(b.requests, 'get', side_effect=get), patch.object(b.time, 'sleep'), patch.object(b, 'save_csv') as save:
                    rc = b.main()
                return rc, json.loads(Path('broker_notices_status.json').read_text()), Path(summary).read_text(), save.call_count
            finally:
                os.chdir(old)

    def test_four_404s_are_degraded_after_all_seven_attempts(self):
        rc, report, summary, saved = self.run_main({'miraeasset', 'samsung', 'nhqv', 'toss'})
        self.assertEqual((rc, report['status'], report['failed_sources'], report['total_sources']), (0, 'degraded', 4, 7))
        self.assertEqual(len(report['sources']), 7)
        self.assertIn('degraded', summary)
        self.assertIn('404', summary)
        self.assertEqual(saved, 3)  # Healthy empty feeds may clean old nonmatching rows.

    def test_kiwoom_403_reports_access_denied_and_continues(self):
        rc, report, summary, saved = self.run_main({'kiwoom'}, error_status=403)
        self.assertEqual((rc, report['status'], report['failed_sources'], saved),
                         (0, 'degraded', 1, 6))
        source = next(s for s in report['sources'] if s['company'] == '키움증권')
        self.assertEqual((source['status'], source['error_type'], source['http_status']),
                         ('error', 'HTTPError', 403))
        self.assertEqual(source['failure_reason'], 'access_denied')
        self.assertEqual(source['attempts'], 1)
        self.assertIn('HTTP 403 접근 거부', summary)

    def test_samsung_410_is_skipped_without_touching_csv(self):
        def get(url, **kwargs):
            kind = next(x['type'] for x in b.BROKERS if x['url'] == url)
            if kind == 'samsung':
                return response(kind, status=410, body='Gone')
            if kind in ('kb', 'kiwoom'):
                return response(kind, body='<tbody></tbody>')
            return response(kind)

        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                Path('data').mkdir()
                history = Path('data/삼성증권.csv')
                original = b'legacy history must remain byte-for-byte unchanged\n'
                history.write_bytes(original)
                summary = Path(tmp)/'summary.md'
                with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(summary)}), \
                     patch.object(b.requests, 'get', side_effect=get), \
                     patch.object(b.time, 'sleep'), \
                     patch.object(b, 'save_csv', wraps=b.save_csv) as save:
                    rc = b.main()
                report = json.loads(Path('broker_notices_status.json').read_text())
                self.assertEqual((rc, report['status'], report['failed_sources']), (0, 'success', 0))
                source = next(s for s in report['sources'] if s['company'] == '삼성증권')
                self.assertEqual((source['status'], source['http_status'], source['count']), ('skipped', 410, 0))
                self.assertIn('HTTP 410 Gone', source['error'])
                self.assertIn('수집 제외', source['error'])
                self.assertEqual(save.call_count, 6)
                self.assertNotIn('삼성증권', [call.args[0] for call in save.call_args_list])
                self.assertEqual(history.read_bytes(), original)
                self.assertIn('| 삼성증권 | skipped | 410 |', summary.read_text())
                self.assertIn('삼성증권 공지 410 Gone은 수집 제외', summary.read_text())
            finally:
                os.chdir(old)

    def test_other_sources_404_and_410_remain_degraded(self):
        for kind in self.brokers:
            if kind == 'samsung':
                continue
            for code in (404, 410):
                with self.subTest(kind=kind, code=code):
                    rc, report, _, saved = self.run_main({kind}, error_status=code)
                    self.assertEqual((rc, report['status'], report['failed_sources'], saved),
                                     (0, 'degraded', 1, 6))
                    source = next(s for s in report['sources'] if s['company'] == self.brokers[kind]['company'])
                    self.assertEqual((source['status'], source['http_status']), ('error', code))

    def test_single_failure_preserves_successful_sources(self):
        rc, report, _, saved = self.run_main({'miraeasset'})
        self.assertEqual((rc, report['failed_sources'], saved), (0, 1, 6))

    def test_shinhan_failure_is_degraded_without_saving_failed_source(self):
        rc, report, _, saved = self.run_main({'shinhan'})
        self.assertEqual((rc, report['status'], report['failed_sources'], saved),
                         (0, 'degraded', 1, 6))
        self.assertEqual(report['sources'][4]['status'], 'error')

    def test_cli_source_failures_warn_and_exit_zero(self):
        # Execute the production __main__ entry point in a separate process.
        # Real CSV/status/Summary writes stay in a temporary directory; every
        # HTTP request is a fixture or failure and network/SMTP are forbidden.
        script = r'''
import json, os, runpy, socket, smtplib, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import broker_notices as notices
from test_broker_notices import response
failures = json.loads(sys.argv[2])
def get(url, **kwargs):
    assert kwargs.get('verify') is not False
    kind = next(b['type'] for b in notices.BROKERS if b['url'] == url)
    failure = failures.get(kind)
    if failure == 'SSLError':
        raise notices.requests.exceptions.SSLError('certificate verify failed')
    if failure == 'ConnectTimeout':
        raise notices.requests.exceptions.ConnectTimeout('connect timeout=10')
    if failure == 'HTTPError':
        code = 403 if kind == 'kiwoom' else 503
        return response(kind, status=code, body='HTTP error')
    if kind in ('kb', 'kiwoom'):
        return response(kind, body='<tbody></tbody>')
    return response(kind)
def forbidden(*args, **kwargs):
    raise AssertionError('External network/SMTP forbidden')
with patch('requests.get', side_effect=get), patch('time.sleep'), \
     patch.object(socket.socket, 'connect', forbidden), \
     patch.object(smtplib, 'SMTP', forbidden), \
     patch.object(smtplib, 'SMTP_SSL', forbidden):
    runpy.run_path(notices.__file__, run_name='__main__')
'''
        scenarios = [
            {'nhqv': 'SSLError'},
            {'kb': 'ConnectTimeout'},
            {'nhqv': 'SSLError', 'kb': 'ConnectTimeout'},
            {kind: 'HTTPError' for kind in self.brokers},
        ]
        for failures in scenarios:
            with self.subTest(failures=failures), tempfile.TemporaryDirectory() as tmp:
                data = Path(tmp) / 'data'
                data.mkdir()
                original = b'failed source history must remain unchanged\n'
                for kind in failures:
                    (data / (self.brokers[kind]['company'] + '.csv')).write_bytes(original)
                summary = Path(tmp) / 'summary.md'
                env = dict(os.environ, GITHUB_STEP_SUMMARY=str(summary))
                result = subprocess.run(
                    [sys.executable, '-c', script, str(Path(b.__file__).parent), json.dumps(failures)],
                    cwd=tmp, env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                report = json.loads((Path(tmp) / 'broker_notices_status.json').read_text())
                self.assertEqual((report['status'], report['failed_sources'], report['total_sources']),
                                 ('degraded', len(failures), 7))
                self.assertEqual(len(report['sources']), 7)
                for kind, broker in self.brokers.items():
                    source = next(s for s in report['sources'] if s['company'] == broker['company'])
                    history = data / (broker['company'] + '.csv')
                    if kind in failures:
                        self.assertEqual((source['status'], source['error_type']),
                                         ('error', failures[kind]))
                        self.assertEqual(history.read_bytes(), original)
                    else:
                        self.assertIn(source['status'], ('ok', 'empty'))
                        self.assertEqual(history.exists(), source['retained_count'] > 0)
                self.assertIn('::warning::', result.stdout)
                self.assertNotIn('::error::', result.stdout)
                self.assertIn(f"degraded ({len(failures)}/7 소스 실패)", summary.read_text())

    def test_notice_workflow_stays_independent_and_preserves_observability(self):
        workflow = (Path(b.__file__).parent / '.github/workflows/news_monitor.yml').read_text()
        notices, core = workflow.split('  crawl-and-notify:', 1)
        self.assertNotRegex(core, r'(?m)^\s+needs:')
        self.assertIn('group: risk-broker-notices', notices)
        self.assertIn('group: risk-monitor', core)
        self.assertIn('run: python broker_notices.py', notices)
        self.assertIn('path: broker_notices_status.json', notices)
        self.assertIn('retention-days: 7', notices)
        self.assertIn('if: always()\n        uses: actions/upload-artifact@v4', notices)
        self.assertIn('git add data/*.csv', notices)
        self.assertIn('if: always()  # 일부 소스 실패 시에도 정상 수집분은 보존', notices)

    def test_shinhan_public_board_links_encoding_and_pinned_dedup(self):
        items = b.parse_notices(response('shinhan'), self.brokers['shinhan'])
        self.assertEqual(len(items), 21)  # 7 pinned + 15 ordinary, one repeated ID.
        self.assertEqual(items[0]['title'], '비대면 타사출고 서비스 정상화 안내')
        ids = [parse_qs(urlparse(x['url']).query)['messageId'][0] for x in items]
        self.assertEqual(ids.count('942506'), 1)
        self.assertEqual(len(set(ids)), len(ids))
        self.assertTrue(all(x['date'] == b.datetime.now(b.KST).strftime('%Y-%m-%d') for x in items))
        for item in items:
            link = urlparse(item['url'])
            self.assertEqual((link.scheme, link.netloc, link.path),
                             ('https', 'bbs2.shinhansec.com', '/siw/board/message/view.do'))
            self.assertEqual(parse_qs(link.query)['boardName'], ['nNoticeCFM'])
        matched = [x for x in items if matches_notice_title(x['title'])]
        self.assertEqual([parse_qs(urlparse(x['url']).query)['messageId'][0] for x in matched],
                         ['942553', '942493', '942444', '942389'])

    def test_shinhan_wrong_board_broken_links_dates_and_unconfirmed_empty_fail(self):
        text = (FIXTURES / 'shinhan.html').read_text(encoding='utf-8')
        variants = [text.replace('nNoticeCFM', 'otherBoard'),
                    text.replace('javascript:view(', 'javascript:changed('),
                    text.replace('2026.10.15', 'not-a-date'),
                    text.replace('비대면 타사출고 서비스 정상화 안내', ''),
                    '<input name="boardName" value="nNoticeCFM"><table class="bbs_list_type1"></table>']
        for body in variants:
            with self.subTest(body=body[:80]), self.assertRaises(ValueError):
                b.parse_notices(response('shinhan', body=body), self.brokers['shinhan'])

    def test_shinhan_transient_read_failures_retry_once(self):
        for error in (requests.ConnectTimeout('connect'), requests.ReadTimeout('read'),
                      requests.ConnectionError('connection reset')):
            state = {}
            with self.subTest(error=type(error).__name__), \
                 patch.object(b.requests, 'get', side_effect=[error, response('shinhan')]) as get, \
                 patch.object(b.time, 'sleep') as sleep:
                self.assertEqual(len(b.crawl_broker(self.brokers['shinhan'], state)), 4)
            self.assertEqual((get.call_count, state['attempts'], state['status']), (2, 2, 'ok'))
            self.assertEqual(state['parser'], 'shinhan_board')
            sleep.assert_called_once_with(1)
            self.assertTrue(all(c.kwargs['timeout'] == (5, 15) for c in get.call_args_list))

    def test_shinhan_persistent_timeout_stops_after_two_reads(self):
        state = {}
        with patch.object(b.requests, 'get', side_effect=requests.ConnectTimeout('connect')) as get, \
             patch.object(b.time, 'sleep') as sleep:
            self.assertEqual(b.crawl_broker(self.brokers['shinhan'], state), [])
        self.assertEqual((get.call_count, state['attempts'], state['status'], state['error_type']),
                         (2, 2, 'error', 'ConnectTimeout'))
        sleep.assert_called_once_with(1)

    def test_shinhan_http_structure_and_tls_errors_are_not_retried(self):
        for effect, expected in ((response('shinhan', status=404), 'HTTPError'),
                                 (response('shinhan', status=503), 'HTTPError'),
                                 (response('shinhan', body='<html>오류</html>'), 'ValueError'),
                                 (requests.exceptions.SSLError('certificate'), 'SSLError')):
            state = {}
            args = {'side_effect': effect} if isinstance(effect, Exception) else {'return_value': effect}
            with patch.object(b.requests, 'get', **args) as get, patch.object(b.time, 'sleep') as sleep:
                self.assertEqual(b.crawl_broker(self.brokers['shinhan'], state), [])
            self.assertEqual((get.call_count, state['status'], state['error_type']), (1, 'error', expected))
            sleep.assert_not_called()

    def test_other_five_sources_keep_single_read_and_timeout(self):
        for broker in b.BROKERS:
            if broker['type'] in ('shinhan', 'kb'):
                continue
            state = {}
            with self.subTest(company=broker['company']), \
                 patch.object(b.requests, 'get', side_effect=requests.ConnectTimeout('connect')) as get, \
                 patch.object(b.time, 'sleep') as sleep:
                self.assertEqual(b.crawl_broker(broker, state), [])
            if broker['type'] == 'nhqv':
                self.assertEqual(get.call_count, 1)
                self.assertEqual(get.call_args.args, (broker['url'],))
                self.assertEqual(get.call_args.kwargs['timeout'], 10)
                self.assertIsInstance(get.call_args.kwargs['verify'], str)
                self.assertFalse(Path(get.call_args.kwargs['verify']).exists())
            else:
                get.assert_called_once_with(broker['url'], headers=b.HEADERS, timeout=10)
            sleep.assert_not_called()

    def test_kb_transient_connection_and_read_errors_recover_with_backoff(self):
        for error in (requests.ConnectTimeout, requests.ReadTimeout, requests.ConnectionError):
            for failures in (1, 2):
                with self.subTest(error=error.__name__, failures=failures):
                    state = {}
                    res = response('kb', body='<tbody><tr><td><a href="/notice/1">대출 조건 안내</a>'
                                   '</td><td>2026.12.08</td></tr></tbody>')
                    with patch.object(b.requests, 'get', side_effect=[error('transient')] * failures + [res]) as get, \
                         patch.object(b.time, 'sleep') as sleep:
                        items = b.crawl_broker(self.brokers['kb'], state)
                    self.assertEqual((get.call_count, state['attempts'], state['status']),
                                     (failures + 1, failures + 1, 'ok'))
                    self.assertEqual([c.args for c in sleep.call_args_list], [(1,), (2,)][:failures])
                    for call in get.call_args_list:
                        self.assertEqual(call.args, (self.brokers['kb']['url'],))
                        self.assertEqual(call.kwargs, dict(headers=b.HEADERS, timeout=(20, 10)))
                    self.assertEqual((state['http_status'], state['count'], state['retained_count'],
                                      state['parser']), (200, 1, 1, 'legacy_generic'))
                    self.assertEqual((items[0]['title'], items[0]['published_date'], items[0]['url']),
                                     ('대출 조건 안내', '2026-12-08', 'https://www.kbsec.com/notice/1'))

    def test_kb_persistent_timeout_remains_error_after_three_attempts(self):
        state = {}
        with patch.object(b.requests, 'get', side_effect=requests.ConnectTimeout('connect')) as get, \
             patch.object(b.time, 'sleep') as sleep:
            self.assertEqual(b.crawl_broker(self.brokers['kb'], state), [])
        self.assertEqual((get.call_count, state['attempts'], state['status'], state['error_type'],
                          state['http_status'], state['count'], state['retained_count']),
                         (3, 3, 'error', 'ConnectTimeout', None, 0, 0))
        self.assertEqual([c.args for c in sleep.call_args_list], [(1,), (2,)])

    def test_kb_http_parse_and_tls_errors_are_not_retried(self):
        for effect, error in ((response('kb', status=503, body='unavailable'), 'HTTPError'),
                              (response('kb', status=410, body='gone'), 'HTTPError'),
                              (requests.exceptions.SSLError('certificate'), 'SSLError')):
            with self.subTest(error=error, effect=effect):
                state = {}
                args = {'side_effect': effect} if isinstance(effect, Exception) else {'return_value': effect}
                with patch.object(b.requests, 'get', **args) as get, patch.object(b.time, 'sleep') as sleep:
                    self.assertEqual(b.crawl_broker(self.brokers['kb'], state), [])
                self.assertEqual((get.call_count, state['status'], state['error_type']), (1, 'error', error))
                sleep.assert_not_called()
        state = {}
        with patch.object(b.requests, 'get', return_value=response('kb', body='')) as get, \
             patch.object(b, 'parse_notices', side_effect=ValueError('parse')), \
             patch.object(b.time, 'sleep') as sleep:
            self.assertEqual(b.crawl_broker(self.brokers['kb'], state), [])
        self.assertEqual((get.call_count, state['status'], state['error_type']), (1, 'error', 'ValueError'))
        sleep.assert_not_called()

    def test_kb_exhausted_connection_failure_preserves_csv_and_degraded_status(self):
        def get(url, **kwargs):
            kind = next(x['type'] for x in b.BROKERS if x['url'] == url)
            if kind == 'kb':
                raise requests.ConnectTimeout('connect')
            return response(kind, body='')
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                Path('data').mkdir()
                path = Path('data/KB증권.csv')
                before = b'keep existing KB history\n'
                path.write_bytes(before)
                with patch.object(b.requests, 'get', side_effect=get), \
                     patch.object(b, 'parse_notices', return_value=[]), \
                     patch.object(b.time, 'sleep'), patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': ''}):
                    self.assertEqual(b.main(), 0)
                self.assertEqual(path.read_bytes(), before)
                report = json.loads(Path('broker_notices_status.json').read_text())
                source = next(s for s in report['sources'] if s['company'] == 'KB증권')
                self.assertEqual((report['status'], report['failed_sources'], source['status'],
                                  source['attempts'], source['error_type']),
                                 ('degraded', 1, 'error', 3, 'ConnectTimeout'))
            finally:
                os.chdir(old)

    def test_nh_complete_chain_bundle_keeps_verified_notice_parsing(self):
        state = {}
        def get(url, **kwargs):
            self.assertEqual(url, self.brokers['nhqv']['url'])
            bundle = Path(kwargs['verify']).read_bytes()
            roots = Path(requests.certs.where()).read_bytes()
            issuer = (Path(b.__file__).parent / 'certs/nh-globalsign-rsa-ov-2018.pem').read_bytes()
            ev = (Path(b.__file__).parent / 'certs/nh-globalsign-gcc-r3-ev-2025.pem').read_bytes()
            self.assertEqual(bundle, roots.rstrip() + b'\n' + issuer.rstrip() + b'\n' + ev)
            return response('nhqv')
        with patch.object(b.requests, 'get', side_effect=get) as call:
            items = b.crawl_broker(self.brokers['nhqv'], state)
        self.assertFalse(Path(call.call_args.kwargs['verify']).exists())
        self.assertEqual((state['status'], state['http_status'], state['count']), ('ok', 200, 12))
        self.assertTrue(items)
        self.assertTrue(all(x['title'] and x['published_date'] and
                            x['url'].startswith('https://www.nhsec.com/') for x in items))

    def test_nh_missing_bundle_and_invalid_certificates_fail_closed(self):
        state = {}
        with patch.object(b.Path, 'read_bytes', side_effect=OSError('CA bundle missing')), \
             patch.object(b.requests, 'get') as get:
            self.assertEqual(b.crawl_broker(self.brokers['nhqv'], state), [])
        get.assert_not_called()
        self.assertEqual((state['status'], state['error_type']), ('error', 'OSError'))
        for reason in ('certificate has expired', 'hostname mismatch',
                       'unable to get local issuer certificate'):
            state = {}
            with self.subTest(reason=reason), \
                 patch.object(b.requests, 'get', side_effect=requests.exceptions.SSLError(reason)) as get, \
                 patch.object(b.time, 'sleep') as sleep:
                self.assertEqual(b.crawl_broker(self.brokers['nhqv'], state), [])
            self.assertEqual(get.call_count, 1)
            self.assertTrue(get.call_args.kwargs['verify'])
            self.assertEqual((state['status'], state['error_type']), ('error', 'SSLError'))
            sleep.assert_not_called()

    @unittest.skipUnless(shutil.which('openssl'), 'OpenSSL CLI required for certificate fixtures')
    def test_nh_real_chain_requires_trusted_root_hostname_and_validity(self):
        # Public leaf captured from the failing server. Fixed historical time
        # keeps this offline regression valid after the leaf expires/rotates.
        leaf = str(FIXTURES / 'nh-leaf-20261207.pem')
        issuer = str(Path(b.__file__).parent / 'certs/nh-globalsign-rsa-ov-2018.pem')
        base = ['openssl', 'verify', '-attime', '1796644800', '-no-CApath', '-no-CAstore',
                '-CAfile', requests.certs.where()]
        def verify(arguments):
            return subprocess.run(arguments + [leaf], capture_output=True, text=True)
        missing = verify(base + ['-verify_hostname', 'www.nhsec.com'])
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('unable to get local issuer certificate', missing.stderr)
        full = base + ['-untrusted', issuer]
        self.assertEqual(verify(full + ['-verify_hostname', 'www.nhsec.com']).returncode, 0)
        self.assertNotEqual(verify(full + ['-verify_hostname', 'wrong.example']).returncode, 0)
        expired = full.copy(); expired[3] = '1893456000'
        self.assertNotEqual(verify(expired + ['-verify_hostname', 'www.nhsec.com']).returncode, 0)
        # An intermediate alone must not become a new trust root.
        self.assertNotEqual(verify(['openssl', 'verify', '-attime', '1796644800',
                                   '-no-CApath', '-no-CAstore',
                                   '-CAfile', issuer]).returncode, 0)

    @unittest.skipUnless(shutil.which('openssl'), 'OpenSSL CLI required for certificate fixtures')
    def test_nh_bundle_verifies_both_server_chains(self):
        # Public leaf from the NH read-only diagnostic run 49131043181.
        # Use a fixed date common to both certificates' validity periods.
        def verify(bundle, fixture, host='www.nhsec.com'):
            return subprocess.run([
                'openssl', 'verify', '-no-CApath', '-no-CAstore', '-attime', '1796644800',
                '-CAfile', bundle, '-verify_hostname', host, str(FIXTURES / fixture)
            ], capture_output=True, text=True)

        ev_leaf = 'nh-leaf-20261214.pem'
        with b._nh_ca_bundle() as bundle:
            for fixture in ('nh-leaf-20261207.pem', ev_leaf):
                with self.subTest(fixture=fixture):
                    result = verify(bundle, fixture)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotEqual(verify(bundle, fixture, 'wrong.example').returncode, 0)
        issuer = Path(b.__file__).parent / 'certs/nh-globalsign-gcc-r3-ev-2025.pem'
        self.assertNotEqual(verify(str(issuer), ev_leaf).returncode, 0)

    def test_healthy_run_and_legacy_empty_are_distinguished(self):
        rc, report, summary, saved = self.run_main(set())
        self.assertEqual((rc, report['status'], saved), (0, 'success', 7))
        self.assertEqual(report['sources'][5]['status'], 'empty')
        self.assertEqual(report['sources'][5]['parser'], 'legacy_generic')
        self.assertIn('| 원본 | 키워드 일치 |', summary)
        self.assertEqual(report['sources'][0]['count'], 10)
        self.assertEqual(report['sources'][0]['retained_count'], 3)


if __name__ == '__main__':
    unittest.main()

