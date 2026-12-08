# 리스크봇 발송 실패·표시·보류·지연 점검 (2026-12-08)

## 조사 범위와 근거

12/4 14시~12/8 21시 정규 14개 회차를 같은 범위로 대조했다. 12/8 23시 KST 점검 시점의 GitHub Actions run/jobs·공지 잡 로그, 비공개 `subscription/risk/jobs`의 수신자별 접수·이력/ACK, analysis-attempt 시각/중단 사유가 근거다. 아래 표는 원문·수신자 주소·잔고를 포함하지 않는 집계다. 실제 받은편지함 도착·화면 검수는 하지 않았다. 각 유형은 중복 집계할 수 있으며 분모를 따로 적었다.

## 유형별 빈도와 원인

- (a) 실제 정규 보고 미접수 **1/14**: 12/7 14시 [47753146413](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47753146413). 수집은 성공했고 370건 전수 분석·13개 체크포인트와 로컬 검증은 끝났지만, 15:03:56 KST owner가 `blocked`로 종료됐다. 사유는 자동 승인 검토의 비공개 insight-bot-data 전체 결과 저장 거부로 consume/SMTP가 시작되지 않은 것이다. TTL은 17:03:32 KST였고 다음 수집이 expired를 기록했다. 기사 보류나 NH 실패가 직접 차단한 사례로 분류하지 않는다. 당시 체크포인트 보류는 74건이었다. 12/7 이후 정확한 비공개 저장소/경로에 대한 추가 명시 승인이 예약에 반영돼 있다. 자동 승인 검토는 앞으로도 우회하지 않는다. 만료 회차를 재발송하지 않는다.
- (b) 발송됐으나 부수 잡 때문에 failure 표시 **13/14**: 나머지 13개 회차는 전부 SMTP accepted·seen·ACK·completed를 확인했다. 이 14개 수집 workflow는 모두 본체 `crawl-and-notify=success`, `crawl-broker-notices=failure`였다. 즉 부수 잡 오류는 14/14이며, 그중 실제 접수가 확인된 표시 문제는 13/14다. NH SSL은 14/14, KB ConnectTimeout 10초는 10/14, 신한 ConnectTimeout 5초는 1/14 로그에 있다. 각 소스 빈도는 서로 중복된다. NH의 현재 EV 중간 CA 누락은 별도 진단 [48003788015](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/48003788015)의 관측이다. 과거 모든 NH 오류의 체인이 같았다고 소급 단정하지 않는다. KB IP 대역 차단은 확정되지 않았다.
- (c) 기사 본문/검증 보류: **발송 완료 13/13회차에서 일부 보류**가 있었고, 중단 회차도 체크포인트상 74건 보류였다. 보류가 전체 회차 발송을 막았다고 확인된 사례는 **0/14**다. 보류는 정상 후보와 분리돼 있고, 21시 회차는 82건(본문 미확보 73 + 기타 검증 9)을 보류한 채 본인한정 1건 접수·ACK됐다. 메일의 ‘확인 보류 9건’은 전체 82건과 다른 표시 범위다. 본인한정은 미발송으로 세지 않는다. 수신자 5명 접수와 본인한정 1명 접수를 구분하고 별도 담당자 알림은 표의 정규 접수 건수에서 제외했다.
- (d) 지연: 접수 완료 13개에서 **입력 준비→SMTP 접수 34.1~147.3분, 중앙값 53.6분**이었다. 비교를 위한 60분 이상은 6/13이며 기존 SLA나 새 정책 기준이 아니다. 본체 수집 잡은 1.8~5.4분이다. 입력 준비→owner 시작 20.9~119.5분, owner 시작→로컬 result ready 8.4~40.8분, ready→SMTP 접수 2.6~5.9분이었다. owner 구간은 실제 모델 연산만의 시간이 아니며 저장·검증·대기 등이 포함된다. 긴 시작 대기의 세부 원인을 예약 누락·승인 대기·서비스 중단 중 하나로 확정할 기록은 모든 회차에 있지 않다. 예약 도구의 last_run_time만으로 실제 실행/성공을 단정하지 않는다.

## 회차별 근거

시각은 KST 입력 준비 시각이다. 분 단위 값은 반올림했다. ‘접수/ACK’는 정규 보고의 수신자별 SMTP 접수 건수이며 별도 운영 알림 건수가 아니다.

| 입력 준비(KST) | 수집 run | 실패 소스 | 접수/ACK | 보류 | 본체 수집(분) | 입력 준비→접수(분) |
|---|---|---|---|---|---:|---:|
| 12-04 14:03 | [47270652064](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47270652064) | NH | 5 / 완료 | 43 | 2.8 | 47.8 |
| 12-04 21:05 | [47330255892](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47330255892) | NH·KB | 5 / 완료 | 76 | 4.8 | 53.6 |
| 12-05 07:03 | [47434029166](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47434029166) | NH·KB·신한 | 5 / 완료 | 22 | 2.9 | 102.0 |
| 12-05 14:03 | [47481557637](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47481557637) | NH·KB | 5 / 완료 | 26 | 3.3 | 46.9 |
| 12-05 21:02 | [47517340661](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47517340661) | NH·KB | 1 / 완료 | 5 | 1.8 | 99.5 |
| 12-06 07:02 | [47574367580](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47574367580) | NH·KB | 5 / 완료 | 13 | 1.9 | 101.7 |
| 12-06 14:02 | [47610920555](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47610920555) | NH·KB | 5 / 완료 | 26 | 2.8 | 49.7 |
| 12-06 21:03 | [47646812248](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47646812248) | NH·KB | 5 / 완료 | 20 | 2.8 | 42.9 |
| 12-07 07:02 | [47707350708](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47707350708) | NH | 1 / 완료 | 20 | 2.3 | 34.1 |
| 12-07 14:03 | [47753146413](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47753146413) | NH | 0 / 만료 | 74(체크포인트) | 3.2 | 미접수 |
| 12-07 21:04 | [47815641253](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47815641253) | NH·KB | 1 / 완료 | 56 | 4.3 | 147.3 |
| 12-08 07:02 | [47929235850](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47929235850) | NH·KB | 5 / 완료 | 41 | 2.6 | 48.4 |
| 12-08 14:04 | [47990851000](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/47990851000) | NH | 5 / 완료 | 80 | 4.5 | 71.9 |
| 12-08 21:05 | [48055248162](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/48055248162) | NH·KB | 1 / 완료 | 82 | 5.4 | 70.0 |

12/8 14시 실제 소비는 [48000632939](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/48000632939), 21시는 [48067845191](https://github.com/jinhoo-choi/risk-news-crolling/actions/runs/48067845191)에서 success다. 본체 수집 성공을 발송 성공으로 대신 쓰지 않고 이 consume 및 원장과 대조했다.

## 수정과 적용 경계

1. 정상 후보 발송을 우선하고 개별 소스·기사 실패는 분리한다. 전수 1차 처리는 완료하며 미검증 기사는 보내지 않는다. 기존 점수·등급·수신자·정책·TTL·소유권·accepted/uncertain 보호는 유지한다.
2. PR #89의 일부/전 공지 소스 실패 경고·exit 0 변경을 재사용한다. status=error/degraded·실패 소스 CSV 보존·artifact 관측은 유지한다. 공지 부가 잡 자체의 오류도 본체/정규 workflow 결론에 전파하지 않되 실제 결과를 Summary·warning으로 남긴다. 본체와 consume은 공통 risk-monitor, 공지는 별도 잠금이며 본체가 공지 잡을 의존하지 않는다.
3. 외부 NH HTTPS 진단은 TLS 검증/파싱 assertion을 유지하고 실패 사실을 warning/Summary에 남기는 비차단 진단으로 분리한다. 오프라인 회귀 CI는 계속 필수이며 실패를 통과시키지 않는다. NH EV 체인과 KB 연결 원인 자체를 해결한 수정은 아니다. PR #88의 타임아웃 변경은 포함하지 않는다.
4. seen 검증과 durable ACK 전 오류는 계속 차단한다. durable ACK 후 별도 담당자 알림 실패는 기존 sending/uncertain 예약을 보존하고 비공개 진단/경고로 남긴다. 원래 보고의 완료를 실패로 되돌리거나 재발송하지 않는다. 발송 후 선택적 진단/감사 저장 실패도 실제 단계 결과와 구분한다.
5. 예약 문구는 다음 정규 실행부터 적용한다. 저장소 코드는 PR 검토/머지 후부터 적용되며 이 변경 작업은 main·일정·수신자·진행 중/종결 회차를 바꾸지 않는다. 정기 발송 처리 도중 코드 수정·공지 복구·보류 해소를 기다리지 않는다. 이후 별도 브랜치 PR로 보완한다. 관측되지 않은 지연 감소율·장애율 개선은 주장하지 않는다.

