# Dongbak Ggomantle (Python stdlib + SQLite)

Semantle 스타일의 연속 라운드 단어 게임 서버입니다.

핵심 룰:
- 하루 1회 교체 아님
- 누군가 정답을 맞히는 즉시 다음 단어로 전환
- 전환 이벤트를 SSE(`/api/stream`)로 전체 클라이언트에 브로드캐스트

구현 특징:
- 외부 파이썬 패키지 없음 (stdlib only)
- DB 서버 없음 (SQLite 파일만 사용)

## YCC 레퍼런스 반영

UI는 `https://www.ycc.club` 기준으로 다음을 반영했습니다.
- 메인 컬러: `#00205B` (네이비)
- 포인트 컬러: `#FFC72C` (골드)
- 로고: `public/assets/logo_ver1.png` (ycc.club 공개 로고 파일 참조)

## 파일

- `app/server.py`: 메인 서버
- `sql/001_init.sql`: SQLite 스키마
- `sql/002_seed_core.sql`: 기본 시드
- `scripts/init_db.py`: DB 초기화
- `scripts/seed_words.py`: 단어 파일 적재
- `data/words_ko.txt`: 샘플 단어
- `public/index.html`: UI
- `deploy/dongbak.service`: systemd 서비스 파일

## 바로 실행

```bash
cd /home/hj/ycc/sms_sender/dongbak
cp .env.example .env
python3 scripts/init_db.py
python3 app/server.py
```

확인:
- 웹: `http://<LXC_IP>:8080`
- 헬스: `http://<LXC_IP>:8080/health`

## API

- `GET /health`
- `GET /`
- `GET /assets/logo_ver1.png`
- `GET /api/state`
- `GET /api/stream` (SSE)
- `GET /api/leaderboard`
- `POST /api/guess`

요청 예시:

```json
{
  "userId": "alice",
  "guess": "사과"
}
```

## systemd 등록

1. 서비스 파일 복사

```bash
sudo cp /home/hj/ycc/sms_sender/dongbak/deploy/dongbak.service /etc/systemd/system/
```

2. 반영/시작/자동시작

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dongbak.service
sudo systemctl status dongbak.service
```

로그 확인:

```bash
journalctl -u dongbak.service -f
```

## 단어 DB 확장

외부 단어 파일 적재:

```bash
python3 scripts/seed_words.py ./my_words.txt
```

추천 소스:
- 우리말샘 Open API: https://opendict.korean.go.kr/service/openApiInfo
- 공공데이터포털 안내: https://www.data.go.kr/data/15107471/openapi.do
