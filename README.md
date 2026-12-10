<div align="center">

<img src="docs/images/banner.svg" alt="Smart Campus IoT" width="100%" />

# 스마트 캠퍼스 IoT 통합 관제 시스템

**인천대학교 · 2026-2 네트워크 구조 및 설계 기말 프로젝트**

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![MQTT](https://img.shields.io/badge/MQTT-Mosquitto-660066) ![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite) ![Public grader](https://img.shields.io/badge/Public%20grader-70%2F70-238636)

[실행 방법](#실행-방법) · [시스템 구조](#시스템-구조) · [주요 기능](#주요-기능) · [평가 결과](docs/TEST_RESULTS.md) · [AI 활용 기록](AI_LOG.md)

</div>

## 프로젝트 소개

MQTT 기반 가상 캠퍼스 센서의 데이터를 수집·검증·저장하고, 웹에서 실시간 상태와 이상 상황을 확인하며 환기 장치를 원격 제어하는 시스템입니다. 공간명과 장치 목록은 수신 데이터에 따라 동적으로 구성합니다. 현재 시연 구성은 3개 공간, 7개 장치 유형, 12개 장치입니다.

![종합 현황](docs/images/dashboard.png)

## 평가 성과

| 공개 채점 | 저장률 | SSE p95 | 이상 구간 탐지 |
|---:|---:|---:|---:|
| **70/70** | **100%** (4,054건) | **40 ms** | **8/8** |

2026-12-10 GitHub fresh clone 공개 평가 기준입니다. 이후 경보 UI 표시 오류를 수정했으며 수정본 전체 재채점 결과는 아직 반영하지 않았습니다. 비공개 평가 및 설계 문서 점수는 미확정입니다. [상세 결과](docs/TEST_RESULTS.md)

## 실행 방법

Docker Desktop 또는 Docker Engine과 Compose v2가 필요합니다.

```bash
git clone https://github.com/kimmina1013/2026-2-smart-campus.git
cd 2026-2-smart-campus
docker compose up -d --build
```

브라우저에서 <http://localhost:8000> 접속. 별도의 `.env` 생성 없이 평가용 기본 설정으로 기동합니다.

| 계정 | 평가용 기본 비밀번호 | 권한 |
|---|---|---|
| viewer | viewer-pass | 조회 및 모니터링 |
| manager | manager-pass | 조회 및 환기 제어 |

위 계정은 로컬 평가 전용입니다. 실제 배포에서는 비밀번호를 변경하고 HTTPS 등 추가 보안 설정을 적용해야 합니다.

Windows에서 독립된 시연 세션을 시작하려면 (선택):

```powershell
powershell -ExecutionPolicy Bypass -File .\start-demo.ps1
```

기존 시연 프로젝트를 중지하고 새 프로젝트 및 데이터 볼륨을 사용합니다. 이전 볼륨은 삭제하지 않습니다. 일반 Compose 실행을 대체하는 필수 단계가 아닙니다.

## 시스템 구조

```mermaid
flowchart LR
    subgraph Docker[Docker Compose]
        S[Sensor simulator] <-->|MQTT 1883| M[Mosquitto]
        M <-->|MQTT 1883| A[FastAPI / MQTT bridge]
        A <-->|SQLite WAL| D[(appdata)]
    end
    B[Browser] <-->|HTTP 8000 / REST / SSE| A
    G[Public grader] -.->|MQTT read-only| M
```

| 통신 구간 | 프로토콜 / 포트 | 인증 |
|---|---|---|
| sim ↔ mosquitto | MQTT / 1883 내부 | sim 계정, ACL |
| app ↔ mosquitto | MQTT / 1883 내부 | bridge 계정, ACL |
| grader → mosquitto | MQTT / 1883 내부 | grader 읽기 전용 ACL |
| 브라우저 ↔ app | HTTP / 8000 공개 | JWT, 역할 기반 권한 |

## 주요 기능

| 공간별 실시간 모니터링 | 센서 데이터 분석 |
|---|---|
| ![공간별 모니터링](docs/images/monitoring.png) | ![센서 분석](docs/images/analytics.png) |
| 온습도, CO₂, 인원, 전력, 출입문, IMU, 환기 | 실제 수신 데이터의 시계열 및 통계 |

| 장치 상태 관리 | 환기 장치 제어 |
|---|---|
| ![장치 상태](docs/images/devices.png) | ![환기 제어](docs/images/control.png) |
| Online / Stale / Offline | Manager 전용 ON/OFF, 명령 이력 |

<details>
<summary>이상 상황 경보 화면</summary>

![경보 이력](docs/images/alerts.png)

온도 초과, CO₂ 초과, 전력 과부하, 인원 초과, 출입문 장시간 열림, 낙상을 감지합니다.
</details>

<details>
<summary>로그인 화면</summary>

![로그인](docs/images/login.png)
</details>

## 신뢰성 및 보안

- SQLite의 `(device_id, seq)` 유일성 제약으로 중복 저장 방지, 저장 전 입력 검증.
- 서버 수신 시각 기준 stale 판정: 일반 센서 30초, 환기 90초, 출입문 제외. MQTT offline 상태 우선.
- 경보 에피소드 종료 후 60초 이내 재발 병합, 출입문 열림 120초 기준.
- 명령 응답 대기 12초, ACK 또는 실제 상태 확인, 멱등성 키 600초 유지.
- MQTT 익명 접속 금지, ACL 분리, JWT 역할 검증, API 포트만 공개.

## API

기본 경로 `/api/v1`.

| Method | Endpoint | 설명 |
|---|---|---|
| GET | `/health` | 인증 없는 상태 확인 |
| POST | `/auth/login` | JWT 발급 |
| GET | `/devices` | 장치 목록 |
| GET | `/readings` | device_id, from/to, limit, cursor 조회 |
| GET | `/alerts` | 경보 이력 |
| GET | `/alerts/active` | 현재 경보 조회 |
| POST | `/devices/{id}/commands` | Manager 환기 제어 |
| GET | `/events?token=...` | SSE 이벤트 |

## 저장소 구조

```text
app/                 FastAPI, MQTT, DB, 검증, 경보, 제어, 인증
  static/            HTML / CSS / JavaScript 대시보드
mosquitto/           브로커 설정, ACL, 계정 초기화
sensor-sim/          제공된 시뮬레이터
tests/              단위 및 스트레스 테스트
docs/               화면 및 평가 결과
compose.yaml         서비스 실행 정의
sim.yaml             시뮬레이션 구성
grading.json         공개 채점 설정
.env.example         환경변수 예시
start-demo.ps1       선택적 Windows 시연 시작
AI_LOG.md            AI 활용 및 검증 기록
```

## 알려진 제한 사항

시뮬레이터만 재시작하면 seq가 초기화될 수 있어 기존 DB와 충돌할 수 있습니다. 원본 seq 보존 계약을 유지하며, 계획된 시연 재시작에는 별도 데이터 볼륨을 사용하는 스크립트를 제공합니다. 실행 중 임의 재시작에 대한 완전한 복구를 보장하지 않습니다. 경보 에피소드 및 명령 멱등성 캐시는 프로세스 메모리에 유지됩니다.
