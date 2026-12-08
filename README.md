# 🔥 핫딜 알림봇

국내·해외 핫딜 커뮤니티와 내가 찍어둔 상품 가격을 감시하다가, **카테고리별 할인 기준**을 넘으면 텔레그램으로 알려줍니다.

| 감시 대상 | 방식 |
|---|---|
| 뽐뿌 · 해외뽐뿌 · 루리웹 · 퀘이사존 · 클리앙 · Slickdeals | 새 글 제목에서 키워드·할인율 확인 |
| 내가 등록한 상품 URL (아마존·쿠팡·11번가·G마켓·이베이·라쿠텐·뉴에그·알리 등) | 페이지 가격 vs 정가/평소가(내 기록 중앙값) |
| Keepa (아마존, 유료 API) | 현재가 vs 90일 평균 |

---

## 1. 텔레그램 봇 만들기 (5분)

1. 텔레그램에서 **@BotFather** → `/newbot` → 이름 정하면 **토큰**(`123456:ABC...`)을 줌
2. 만든 봇과 대화방 열고 아무 말이나 보내기
3. 브라우저로 `https://api.telegram.org/bot<토큰>/getUpdates` 열기 → `"chat":{"id": 숫자}` 의 숫자가 **채팅 ID**

---

## 2-A. GitHub Actions로 돌리기 (무료, 서버 없음)

1. GitHub에서 새 저장소 만들기 (**Public 추천**: 비공개는 Actions 무료 시간이 월 2,000분이라 10분 간격이면 모자람) → 이 폴더 파일 전부 업로드
   (`.github/workflows/hotdeal.yml` 경로 그대로 유지해야 함)
2. 저장소 **Settings → Secrets and variables → Actions → New repository secret**
   - `TELEGRAM_TOKEN` = 봇 토큰
   - `TELEGRAM_CHAT_ID` = 채팅 ID
   - `KEEPA_KEY` = (선택) Keepa API 키
3. **Actions** 탭 → `hotdeal-alert` → **Run workflow** 로 첫 실행
   (첫 실행은 기존 글을 "본 것"으로 기록만 하고 알림 안 보냄)
4. 이후 10분마다 자동 실행. 텔레그램에서 `/test` 보내면 다음 실행 때 답장 옴

**장단점**: 공짜·관리 불필요. 대신 10분 간격(가끔 더 밀림)이라 순식간에 품절되는 딜은 놓칠 수 있고, 명령어 답장도 다음 실행 때 옴. 또 GitHub 서버 IP는 쿠팡·아마존이 자주 차단해서 **상품 URL 추적은 실패할 수 있음** (커뮤니티 감시와 Keepa는 잘 됨).

**공개 저장소여도 숨겨지는 것**
- 텔레그램 토큰·채팅 ID·Keepa 키: Secrets에 있어서 안 보임
- 기록(`state.json`: `/add`로 등록한 상품, 가격 기록, `/setcat` 기준 등): 저장소에 커밋하지 않고 **Actions 캐시**에 보관해서 안 보임
- 공개 실행 로그에는 등록 상품 링크 대신 "추적상품 1번"처럼 번호만 찍힘
- 보이는 것: 코드와 `config.yaml`(키워드 설정)

**60일 규칙**: 공개 저장소는 60일 동안 커밋이 없으면 GitHub가 예약 실행을 끔. 50일째에 텔레그램으로 경고가 오니, 그때 README 한 줄이라도 고쳐 커밋하면 됨. 이미 꺼졌으면 Actions 탭에서 **Enable workflow**.

> 캐시는 7일 넘게 안 쓰이면 지워짐. 봇이 일주일 이상 멈춰 있었다면 기록이 초기화되고, 다음 실행은 첫 실행처럼 기존 글을 기록만 함(`/add` 목록도 다시 등록 필요).

---

## 2-B. 오라클 클라우드 무료 서버로 돌리기 (24시간, 추천)

오라클 클라우드는 **"Always Free"** 등급으로 작은 리눅스 서버를 **기간 제한 없이 무료**로 줍니다. 내 PC를 꺼도 서버가 계속 돌아가고, 1분 간격 감시도 가능하고, 텔레그램 명령에 30초 안에 반응합니다.

**가입·서버 만들기**
1. cloud.oracle.com 가입 (신용카드 본인확인 필요, 무료 등급만 쓰면 과금 없음). 홈 리전은 **Korea Central(서울)** 또는 **Chuncheon(춘천)** 선택 — 나중에 못 바꿈
2. 메뉴 → Compute → **Instances → Create instance**
   - Image: **Ubuntu 22.04/24.04**
   - Shape: `VM.Standard.E2.1.Micro`(AMD, 무료) 또는 `VM.Standard.A1.Flex`(ARM, 무료 한도 내 1~4코어)
   - **SSH key**: "Save private key" 눌러서 키 파일 받아두기
3. 생성 후 나오는 **Public IP** 확인

**접속·설치** (PC 터미널에서)
```bash
ssh -i 받은키.key ubuntu@<Public IP>

sudo apt update && sudo apt install -y python3-venv git unzip
# 파일 올리기: PC에서  scp -i 받은키.key hotdeal-alert.zip ubuntu@<IP>:~
unzip hotdeal-alert.zip && cd hotdeal-alert
python3 -m venv venv && venv/bin/pip install -r requirements.txt

cat > .env <<EOF
TELEGRAM_TOKEN=봇토큰
TELEGRAM_CHAT_ID=채팅ID
KEEPA_KEY=
EOF

venv/bin/python main.py          # 한 번 테스트
sudo cp hotdeal.service /etc/systemd/system/
sudo systemctl enable --now hotdeal   # 이제 재부팅해도 자동 실행
journalctl -u hotdeal -f              # 로그 보기
```
간격은 `config.yaml`의 `loop_interval_sec` (기본 300초=5분). 바꾼 뒤 `sudo systemctl restart hotdeal`.

> 폰만 있다면: 안드로이드 **Termux** 앱으로 ssh 접속 가능. 무료 ARM(A1) 서버는 인기가 많아 "Out of capacity"가 뜨면 AMD Micro로 만들거나 잠시 후 재시도.

**장단점**: 빠르고 안정적, 명령 반응 즉시. 초기 설정이 30분 정도 걸리고, 오라클 IP도 쿠팡엔 막힐 수 있음.

---

## 3. 텔레그램 명령어

| 명령 | 설명 |
|---|---|
| `/add URL [카테고리] [목표가]` | 상품 가격 추적. 예: `/add https://www.amazon.com/dp/B0… 게임 300` |
| `/keepa ASIN [com/co.jp/de] [카테고리]` | Keepa로 아마존 상품 추적 |
| `/list`, `/del 번호` | 추적 목록 / 삭제 |
| `/cat` | 카테고리별 할인 기준 보기 |
| `/setcat 게임 25` | 게임 카테고리 기준을 25%로 |
| `/setcat 기본 20` | 기본 기준 변경 |
| `/pause`, `/resume` | 알림 잠시 끄기/켜기 |

---

## 4. 카테고리·키워드 바꾸기

`config.yaml`의 `categories`에서 키워드와 `min_discount`를 수정하거나 새 카테고리를 추가하세요.

- 커뮤니티 글은 제목에 할인율이 적혀 있지 않은 경우가 많아서, 기본값은 **키워드만 맞아도 알림**(`alert_without_discount: true`). 제목에 `30%`나 `39,900→19,900` 같은 게 있으면 기준 미달 글은 걸러짐. 알림이 너무 많으면 `false`로.
- 카테고리에 안 걸리는 글도 받고 싶으면 `alert_uncategorized: true`.
- 상품 추적의 "할인율"은 **페이지에 표시된 정가** 또는 **내가 기록한 평소가(중앙값)** 중 큰 값 대비로 계산. 등록 직후엔 기록이 없어서 정가 표시가 있는 사이트에서만 바로 계산되고, 3회 이상 기록이 쌓이면 평소가 기준이 동작함.
- 같은 상품은 가격이 더 내려갈 때만 다시 알림.

## 5. 알아둘 점

- 커뮤니티·쇼핑몰 페이지 구조가 바뀌면 일부 소스가 멈출 수 있음 (로그에 `수집 실패`로 표시, 다른 소스는 계속 동작).
- 쿠팡은 봇 차단이 특히 강함. 쿠팡 상품은 뽐뿌 등 커뮤니티 키워드 감시로 잡는 걸 추천.
- 다나와는 공개 API가 없어 직접 연동하지 않음. 다나와 상품 페이지 URL을 `/add` 해볼 수는 있지만 성공은 보장 못 함.
- 감시 간격을 너무 짧게(1분 미만) 하면 사이트에서 IP가 막힐 수 있음.
