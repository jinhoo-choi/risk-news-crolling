"""Failed history/ACK notification stays owner-only and avoids receipt mutations."""
import contextlib
import copy
import io
import os
import runpy
import tempfile
import unittest
from datetime import timedelta
from email import message_from_string
from email.header import decode_header, make_header
from email.utils import parseaddr
from pathlib import Path
from unittest.mock import MagicMock,patch
import risk_subscription as bridge
from risk_owner_verification import OWNER, ERROR_EMAIL
from risk_queue import now
import test_risk_continuity as fixtures


class Notification(unittest.TestCase):
    def test_owner_notification_confirms_acceptance_without_public_details(self):
        bot=MagicMock(); bot.send_email_error.return_value=True
        capture=io.StringIO()
        with patch.dict(os.environ,{'EMAIL_PASSWORD':'offline','GITHUB_RUN_ID':'123'}), \
             patch.object(bridge,'import_bot',return_value=bot), \
             patch.object(bridge,'Queue',side_effect=AssertionError('queue write forbidden')), \
             contextlib.redirect_stdout(capture):
            self.assertTrue(bridge.notify_error(RuntimeError('private source'), 'private context'))
        self.assertEqual(bot.NO_RESULT_RECEIVER,OWNER)
        bot.send_email_error.assert_called_once()
        self.assertIn('actions/runs/123',bot.send_email_error.call_args.args[1])
        self.assertNotIn('private',capture.getvalue())
        self.assertNotIn(OWNER,capture.getvalue())
        self.assertIn('SMTP accepted 1건',capture.getvalue())
    def test_unconfirmed_notification_never_claims_accepted(self):
        bot=MagicMock();bot.send_email_error.return_value=False
        capture=io.StringIO()
        with patch.dict(os.environ,{'EMAIL_PASSWORD':'offline'}), \
             patch.object(bridge,'import_bot',return_value=bot),contextlib.redirect_stdout(capture):
            self.assertFalse(bridge.notify_error(RuntimeError('offline')))
        self.assertNotIn('SMTP accepted',capture.getvalue())
    def test_missing_credentials_cannot_send(self):
        with patch.dict(os.environ,{'EMAIL_PASSWORD':''}),patch.object(bridge,'import_bot') as loader:
            self.assertFalse(bridge.notify_error(RuntimeError('offline')))
            loader.assert_not_called()
    def test_notify_command_does_not_read_queue_or_resend_delivery(self):
        previous=Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp);Path('risk_subscription_config.json').write_text('{"engine":"subscription"}')
                with patch('sys.argv',['risk_subscription.py','notify-error']), \
                     patch.object(bridge,'notify_error') as notify, \
                     patch.object(bridge,'Queue',side_effect=AssertionError('receipt mutation forbidden')):
                    bridge.main();notify.assert_called_once()
            finally:os.chdir(previous)

class ReviewNotifications(unittest.TestCase):
    setUp = fixtures.NativeContinuity.setUp
    tearDown = fixtures.NativeContinuity.tearDown
    fixture = fixtures.NativeContinuity.fixture
    frozen = fixtures.NativeContinuity.frozen
    mixed = fixtures.NativeContinuity.mixed
    run_consume = fixtures.NativeContinuity.run_consume
    ack = fixtures.NativeContinuity.ack

    def delivered(self):
        queue, smtp = self.mixed(), fixtures.native_fixtures.SMTP()
        self.run_consume(queue, smtp)
        return queue, smtp

    def message(self, call):
        recipients, raw = call
        message = message_from_string(raw)
        self.assertEqual(recipients, [ERROR_EMAIL])
        self.assertEqual(parseaddr(message['To'])[1], ERROR_EMAIL)
        self.assertIsNone(message['Cc'])
        self.assertIsNone(message['Bcc'])
        subject = str(make_header(decode_header(message['Subject'])))
        body = message.get_payload()[0].get_payload(decode=True).decode()
        return subject, body

    def test_mixed_report_ack_keeps_review_pending_without_extra_smtp(self):
        queue, smtp = self.delivered()
        job = queue.data['jobs/test.json']
        self.assertEqual(len(smtp.calls), 3)
        packet = queue.data['outbox/test.json']
        self.assertNotIn('확인 보류', packet['subject'] + packet['html'])
        self.assertNotIn('https://example.invalid/held', packet['html'])
        receipts = copy.deepcopy(job['receipts'])
        before = Path('seen_news.json').read_bytes()
        held = copy.deepcopy(queue.data['review/held.json'])
        with patch.object(self.bot, 'send_email_error') as alert:
            self.ack(queue, smtp)
            alert.assert_not_called()
        self.assertEqual(len(smtp.calls), 3)
        job = queue.data['jobs/test.json']
        self.assertEqual(job['status'], 'completed')
        self.assertTrue(job['ack'] and job['history_saved'])
        self.assertFalse(job['analysis_complete'])
        self.assertEqual(job['receipts'], receipts)
        self.assertEqual(job['deferred_ids'], ['held'])
        self.assertEqual(queue.data['review/held.json'], held)
        self.assertEqual(held['status'], 'pending')
        self.assertEqual(Path('seen_news.json').read_bytes(), before)
        self.assertNotIn('https://example.invalid/held', self.bot.load_seen_urls())
        self.assertFalse(any(p.startswith('notifications/') for p in queue.data))

    def test_all_held_only_one_routine_owner_body_no_warning_subject(self):
        queue, smtp = self.mixed(), fixtures.native_fixtures.SMTP()
        result = queue.data['results/test.json']
        result['classifications'][0].update(relevant=None, reason='본문과 사건 불일치')
        result['analyses'] = {}
        self.run_consume(queue, smtp)
        self.ack(queue, smtp)
        self.assertEqual(len(smtp.calls), 1)
        subject, body = self.message(smtp.calls[0])
        self.assertNotIn('운영 알림', subject)
        self.assertNotIn('확인 보류', subject)
        self.assertIn('검증 완료 발송 후보 없음', subject)
        self.assertEqual(body.count('확인 보류 2건'), 1)
        self.assertNotIn('해당하는 뉴스가 없습니다.', body)
        self.assertNotIn('https://example.invalid/held', body)
        self.assertEqual(set(queue.data['review/index.json']['pending']), {'one', 'held'})
        self.assertFalse(queue.data['jobs/test.json']['analysis_complete'])
        self.assertTrue(queue.data['jobs/test.json']['ack'])
        self.assertFalse(any(p.startswith('notifications/') for p in queue.data))

    def test_self_only_keeps_report_and_adds_one_body_count(self):
        queue, smtp = self.mixed(), fixtures.native_fixtures.SMTP()
        queue.data['jobs/test.json']['delivery_focus_version'] = 2
        with patch.object(self.bot, 'FORCE_SELF_ONLY', True):
            self.run_consume(queue, smtp)
        self.ack(queue, smtp)
        self.assertEqual(len(smtp.calls), 1)
        packet = queue.data['outbox/test.json']
        self.assertTrue(packet['self_only'])
        self.assertEqual(packet['recipient_route'], 'configured')
        self.assertNotIn('확인 보류', packet['subject'])
        self.assertEqual(packet['html'].count('확인 보류 1건'), 1)
        self.assertIn('https://example.invalid/test/one', packet['html'])
        self.assertNotIn('https://example.invalid/held', packet['html'])

    def test_overdue_and_terminal_replays_leave_legacy_notifications_untouched(self):
        queue, smtp = self.delivered()
        queue.data['review/held.json']['first_seen_at'] = (now()-timedelta(days=2)).isoformat()
        old = {'notifications/review-'+state+'.json': {'status': state}
               for state in ('sending', 'uncertain', 'accepted')}
        queue.data.update(copy.deepcopy(old))
        queue.data['review/notification-groups.json'] = {'schema_version': 1, 'groups': []}
        self.ack(queue, smtp)
        snapshot = copy.deepcopy(queue.data)
        self.run_consume(queue, smtp)
        with patch.object(bridge.smtplib, 'SMTP_SSL', return_value=smtp):
            bridge.recover(queue, 'test')
        self.assertEqual(len(smtp.calls), 3)
        self.assertEqual(queue.data, snapshot)
        self.assertEqual({p:v for p,v in queue.data.items() if p.startswith('notifications/')}, old)
        self.assertTrue(queue.data['jobs/test.json']['ack'])

    def test_operational_failure_still_reaches_only_owner_with_review_pending(self):
        queue, smtp = self.mixed(), fixtures.native_fixtures.SMTP()
        self.bot._OWNER_WARNINGS.add('가격 조회 미완료 5종목: 조회 오류 5개')
        self.run_consume(queue, smtp)
        self.ack(queue, smtp)
        self.assertEqual(len(smtp.calls), 4)
        subject, body = self.message(smtp.calls[-1])
        self.assertIn('[리스크봇 운영 알림]', subject)
        self.assertIn('가격 조회 미완료', body)
        self.assertNotIn('https://example.invalid/held', body)
        self.assertEqual(len(queue.data['jobs/test.json']['receipts']), 3)

    def test_expired_cycle_is_preserved_without_error_or_repeated_operational_warning(self):
        queue = self.fixture()
        queue.data['jobs/test.json']['expires_at'] = (now()-timedelta(seconds=1)).isoformat()
        with patch.object(bridge, 'notify_error') as error, patch.object(self.bot, 'send_email_error') as send:
            bridge.expire_and_check(queue)
            bridge.expire_and_check(queue)
        error.assert_not_called()
        send.assert_not_called()
        self.assertEqual(queue.data['jobs/test.json']['status'], 'expired')
        self.assertEqual(queue.data['review/index.json']['pending'], ['one'])
        self.assertEqual(queue.data['review/one.json']['reason'], 'expired_unprocessed')

    def test_actual_delivery_exception_with_hold_stays_exception_without_review_notice(self):
        queue, smtp = self.mixed(), fixtures.native_fixtures.SMTP(fail_at=1)
        with patch.object(self.bot, 'send_email_error') as notify:
            with self.assertRaisesRegex(RuntimeError, 'SMTP DATA'):
                self.run_consume(queue, smtp)
        notify.assert_not_called()
        self.assertEqual(queue.data['jobs/test.json']['status'], 'uncertain')
        self.assertEqual(queue.data['review/held.json']['status'], 'pending')

    def test_history_failure_cannot_announce_completed_review(self):
        queue, smtp = self.delivered()
        queue.remote_seen = b'{}'
        with patch.object(self.bot, 'send_email_error') as notify:
            with self.assertRaisesRegex(RuntimeError, '이력'):
                bridge.acknowledge(queue, 'test')
        notify.assert_not_called()
        self.assertEqual(queue.data['jobs/test.json']['status'], 'delivery_complete')
        self.assertEqual(len(smtp.calls), 3)

    def test_durable_ack_write_failure_propagates_without_inline_review_notice(self):
        queue, smtp = self.delivered()
        with patch.object(queue, 'put', side_effect=RuntimeError('ACK storage unavailable')), \
                patch.object(self.bot, 'send_email_error') as notify, \
                self.assertRaisesRegex(RuntimeError, 'ACK storage unavailable'):
            self.ack(queue, smtp)
        notify.assert_not_called()
        self.assertEqual(queue.data['jobs/test.json']['status'], 'delivery_complete')
        self.assertEqual(len(smtp.calls), 3)

    def test_cli_failed_ack_with_hold_alerts_owner_once_preserving_receipts(self):
        Path('risk_subscription_config.json').write_text('{"engine":"subscription"}')
        for fault in ('history', 'uncertain', 'storage'):
            with self.subTest(fault=fault):
                Path('seen_news.json').write_bytes(self.before)
                queue, smtp = self.delivered()
                queue.preflight = MagicMock()
                job = queue.data['jobs/test.json']
                if fault != 'history':
                    queue.remote_seen = Path('seen_news.json').read_bytes()
                if fault == 'uncertain':
                    job['receipts'][next(iter(job['receipts']))] = 'uncertain'
                if fault == 'storage':
                    put = queue.put
                    def fail_ack(path, value, sha=None):
                        if path == 'jobs/test.json':
                            raise RuntimeError('ACK storage unavailable')
                        return put(path, value, sha)
                    queue.put = fail_ack
                snapshot = copy.deepcopy(job)
                with patch('sys.argv', ['risk_subscription.py', 'ack', '--job-id', 'test']), \
                        patch('risk_queue.Queue', return_value=queue), \
                        patch.dict(os.environ, {'GITHUB_OUTPUT': 'offline-output'}), \
                        patch.object(bridge.smtplib, 'SMTP_SSL', return_value=smtp), \
                        self.assertRaises(SystemExit) as exit_code:
                    runpy.run_path(str(fixtures.native_fixtures.ROOT/'risk_subscription.py'), run_name='__main__')
                self.assertEqual(exit_code.exception.code, 1)
                self.assertEqual(len(smtp.calls), 4)
                subject, body = self.message(smtp.calls[-1])
                self.assertIn('[리스크봇 오류]', subject)
                self.assertIn({'history': '이력 저장', 'uncertain': '전원 accepted',
                               'storage': 'ACK storage unavailable'}[fault], body)
                self.assertEqual(queue.data['jobs/test.json'], snapshot)
                self.assertFalse(any(p.startswith('notifications/') for p in queue.data))

    def test_runtime_error_keeps_error_template_and_private_destination(self):
        smtp = fixtures.native_fixtures.SMTP()
        with patch.object(bridge.smtplib, 'SMTP_SSL', return_value=smtp):
            self.assertTrue(bridge.notify_error(RuntimeError('SMTP test failure'), 'test traceback'))
        subject, body = self.message(smtp.calls[0])
        self.assertIn('[리스크봇 오류]', subject)
        self.assertIn('런타임 오류 발생', subject)
        self.assertIn('스택 트레이스', body)

    def test_cli_error_reports_notified_only_after_smtp_acceptance(self):
        Path('risk_subscription_config.json').write_text('{"engine":"subscription"}')
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                output = Path('ack-output-'+str(accepted))
                with patch.dict(os.environ, {'GITHUB_OUTPUT': str(output)}), \
                        patch('sys.argv', ['risk_subscription.py', 'ack', '--job-id', 'test']), \
                        patch('risk_queue.Queue', side_effect=RuntimeError('queue offline')), \
                        patch.object(self.bot, 'send_email_error', return_value=accepted), \
                        self.assertRaises(SystemExit) as exit_code:
                    runpy.run_path(str(fixtures.native_fixtures.ROOT/'risk_subscription.py'), run_name='__main__')
                self.assertEqual(exit_code.exception.code, 1)
                self.assertEqual(output.read_text() if output.exists() else '',
                                 'error_notified=true\n' if accepted else '')


if __name__=='__main__':unittest.main()
