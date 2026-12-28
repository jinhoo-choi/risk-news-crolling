"""Optional one-shot notice for the executive report. Never initiates delivery."""
import base64
import hashlib
import html
import json
import os
import re
import time
from pathlib import Path

import requests

from risk_analysis_guard import strict_json

NOTICE = Path('executive_update_notice.json')
HEADER = '<!-- 헤더 H-3 -->'
CATEGORIES = {'탐지 범위', '탐지 정확도', '알림 체계', '운영 안정성', '수집 채널'}
FORBIDDEN = (
    '크롤링 정규식 파싱 배포 머지 브랜치 커밋 워크플로 스크립트 로그 디버깅 예외 쿠키 세션 캐시 '
    '인덱스 서버 클라우드 파이프라인 엔드포인트 응답코드 타임아웃 리팩터링 테스트 유닛 헤더 '
    '프리플라이트 재로그인 코드 버그 패치 수정사항 오류코드 상태코드 쿼리 토큰 스토리지 백엔드 프론트'
).split()
ERROR_NUMBER = re.compile(r'(?<![0-9])(?:401|403|404|429|500|502|503)(?![0-9])')


def validate(value):
    if not isinstance(value, dict) or set(value) != {'enabled', 'date', 'category', 'summary', 'consumed'}:
        return None
    if value['enabled'] is not True or value['consumed'] is not False:
        return None
    if not all(isinstance(value[k], str) for k in ('date', 'category', 'summary')):
        return None
    if value['category'] not in CATEGORIES or not re.fullmatch(r'[0-9]{2}/[0-9]{2}', value['date']):
        return None
    # Only trim permitted spaces. A leading tab or trailing newline must still fail.
    summary = value['summary'].strip(' ')
    if not re.fullmatch(r'[가-힣0-9 ·,.()→/]{1,45}', summary):
        return None
    if ERROR_NUMBER.search(summary) or any(word in summary for word in FORBIDDEN):
        return None
    return dict(value, summary=summary)


def banner(value):
    summary = html.escape(value['summary'])
    date = html.escape(value['date'])
    return (
        '<tr><td><div style="background:#F3F6FB;border-left:4px solid #2563EB;'
        'border-radius:6px;padding:11px 14px;margin-bottom:16px;color:#1E293B;">'
        '<strong style="color:#1D4ED8;">시스템 업데이트</strong> '
        f'{summary} <span style="color:#64748B;">({date})</span></div></td></tr>'
    )


def pending_row():
    raw = NOTICE.read_bytes()
    value = validate(strict_json(raw.decode('utf-8')))
    if not value:
        return None, None
    # The fingerprint travels with the immutable HTML, including during recovery.
    fingerprint = hashlib.sha256(raw).hexdigest()
    return f'<!--{fingerprint}-->' + banner(value), fingerprint


def insert(document):
    """Insert before the report heading only, never into a status template."""
    try:
        row, _ = pending_row()
        if row and document.count(HEADER) == 1 and row not in document:
            return document.replace(HEADER, row + HEADER, 1)
    except Exception:
        pass
    return document


def accepted(packet):
    """Called only after Delivery.complete(). Match the actual frozen report on recovery."""
    try:
        if (packet['self_only'] or packet['self_test']
                or packet['recipient_route'] != 'executives_to_groups_cc'):
            return
        row, fingerprint = pending_row()
        if not row or row + HEADER not in packet['html']:
            return
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as stream:
            stream.write(f'notice_accepted={fingerprint}\n')
    except Exception:
        print('RISK_NOTICE consumption signal unavailable')


def consume_notice(fingerprint):
    """Persist only this notice, outside the history commit, using GitHub's blob CAS."""
    for attempt in range(3):
        try:
            return _consume_current(fingerprint)
        except requests.RequestException as error:
            # A lost PUT response may mean it was already applied. Re-read before
            # retrying, and never resend SMTP or overwrite a replacement notice.
            if error.response is not None and error.response.status_code not in (409, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def _consume_current(fingerprint):
    url = 'https://api.github.com/repos/jinhoo-choi/risk-news-crolling/contents/' + NOTICE.name
    headers = {'Authorization': 'Bearer ' + os.environ['GH_TOKEN'], 'Cache-Control': 'no-cache'}
    response = requests.get(url, params={'ref': 'main'}, headers=headers, timeout=5)
    response.raise_for_status()
    current = response.json()
    raw = base64.b64decode(current['content'])
    if hashlib.sha256(raw).hexdigest() != fingerprint:
        return
    value = strict_json(raw.decode('utf-8'))
    if not validate(value):
        return
    value['consumed'] = True
    updated = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()
    requests.put(url, headers=headers, timeout=5, json={
        'branch': 'main', 'sha': current['sha'],
        'message': 'chore: mark executive update consumed [skip ci]',
        'content': base64.b64encode(updated).decode('ascii'),
    }).raise_for_status()


if __name__ == '__main__':
    consume_notice(os.environ['NOTICE_ACCEPTED'])
