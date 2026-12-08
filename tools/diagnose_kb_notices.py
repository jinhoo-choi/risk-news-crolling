"""Read-only KB connectivity probe; never calls main/CSV/SMTP/subscription code."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import socket
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
from bs4 import BeautifulSoup
import broker_notices as notices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    broker = next(x for x in notices.BROKERS if x['type'] == 'kb')
    real_get = requests.get
    report = dict(checked_at=datetime.now(timezone.utc).isoformat(), url=broker['url'],
                  tls_verification=True, attempts=[])
    try:
        report['runner_public_ip'] = real_get('https://api.ipify.org?format=json',
                                             timeout=(5, 5)).json()['ip']
    except (requests.RequestException, ValueError, KeyError) as exc:
        report['runner_public_ip_error'] = type(exc).__name__
    try:
        report['dns_addresses'] = sorted({x[4][0] for x in socket.getaddrinfo(
            'www.kbsec.com', 443, type=socket.SOCK_STREAM)})
    except OSError as exc:
        report['dns_error'] = str(exc)
    # Compare two observed KB DNS answers at TCP only, without overriding DNS
    # or routing production HTTPS to a hard-coded address.
    report['tcp_checks'] = []
    for address in sorted(set(report.get('dns_addresses', [])) | {'39.120.128.48', '117.52.184.48'}):
        start = time.monotonic()
        record = dict(address=address, port=443)
        try:
            with socket.create_connection((address, 443), timeout=5):
                record['connected'] = True
        except OSError as exc:
            record.update(connected=False, error_type=type(exc).__name__, error=str(exc))
        record['elapsed_seconds'] = round(time.monotonic() - start, 3)
        report['tcp_checks'].append(record)

    responses = []
    phase = 'baseline_10s'

    def get(url, **kwargs):
        # Preserve inherited proxy/CA settings and normal requests TLS checks.
        assert url == broker['url'] and kwargs.get('verify', True) is not False
        record = dict(phase=phase, timeout=kwargs.get('timeout'))
        start = time.monotonic()
        try:
            response = real_get(url, **kwargs)
            record.update(http_status=response.status_code, response_url=response.url)
            responses.append(response)
            return response
        except requests.RequestException as exc:
            record.update(error_type=type(exc).__name__, error=str(exc))
            raise
        finally:
            record['elapsed_seconds'] = round(time.monotonic() - start, 3)
            report['attempts'].append(record)

    try:
        get(broker['url'], headers=notices.HEADERS, timeout=10)
    except requests.RequestException:
        pass
    phase = 'kb_crawl_20s_backoff'
    state = {}
    output = io.StringIO()
    start = time.monotonic()
    with patch.object(notices.requests, 'get', get), redirect_stdout(output):
        notices.crawl_broker(broker, state)
    report.update(crawl_status=state, crawl_elapsed_seconds=round(time.monotonic() - start, 3),
                  crawl_log=output.getvalue().strip())
    # Keep source-health semantics: these are legacy parser rows, not a claim
    # that a menu-only HTTP 200 response is a complete official notice list.
    good = [x for x in responses if x.status_code == 200]
    if good:
        response = good[-1]
        rows = notices.parse_notices(response, broker)
        soup = BeautifulSoup(response.content, 'html.parser')
        report.update(response_title=soup.title.get_text(' ', strip=True) if soup.title else '',
                      parsed_original_count=len(rows),
                      dated_row_count=sum(bool(x['published_date']) for x in rows),
                      sample_rows=[{k: x[k] for k in ('title', 'published_date', 'url')}
                                   for x in rows[:3]])
    report['notice_list_completeness'] = 'unverified_legacy_generic_parser'
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if state.get('http_status') == 200 and state['status'] in ('ok', 'empty') else 1


if __name__ == '__main__':
    raise SystemExit(main())
