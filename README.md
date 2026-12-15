# mytrade

매매일기·매매기록·보유주식 데이터를 관리하는 프로그램 저장소(private).

`src/sync_trading_log.py`는 Notion **My Trading Log** 페이지를 매매일기·매매일지 데이터베이스와 항상 같은 내용으로 유지합니다.
모든 시간 표기는 한국 표준시(KST, UTC+9) 기준입니다.

## 하는 일

GitHub Actions가 **매시 30분**에 한 번 실행하며, 새 기록이 있는지·가격이 바뀌었는지 따지지 않고 매번 아래를 모두 처리합니다.

1. **매매일기·매매일지 데이터베이스를 읽기만 합니다.** 기존 기록은 수정하거나 삭제하지 않습니다. 코드에서도 이 두 데이터베이스에 쓰려고 하면 예외가 나도록 막아 두었습니다.
2. **매매일지 전체를 날짜순으로 다시 적용해 보유주식을 계산합니다.**
   - 매수: 이미 보유한 종목이면 보유수량을 더하고, 매입가를 수량 가중평균으로 다시 계산합니다. 처음 사는 종목이면 새 행을 추가합니다.
   - 매도: 보유수량에서 매도수량을 뺍니다. 0이 되면 그 종목 행을 지우고, 매입가는 바꾸지 않습니다.
3. **FinanceDataReader로 최신 가격(평가단가)을 조회합니다.**
   - 평가금액 = 평가단가 × 보유수량
   - 수익 = 평가금액 − 매입가 × 보유수량
   - 수익률 = 수익 ÷ (매입가 × 보유수량) × 100
   - 원 단위와 수익률은 사사오입(0.5 이상 올림)으로 반올림합니다.
4. **보유주식을 갱신합니다.**
   - '보유주식' 데이터베이스가 없으면 처음 실행할 때 만듭니다. 열은 종목이름·티커·평가금액·수익·수익률·보유수량·매입가·평가단가·분류입니다.
   - 만든 직후에 실제로 생긴 열을 확인하고, 빠진 열이 있으면 채웁니다.
   - '종목이름'은 새 열로 만들지 않고, 기본 제목 열의 이름을 바꿔서 만듭니다.
   - 본문의 **💼 보유주식** 표는 매매일기·매매일지 기록 섹션(more 링크) 바로 아래에 둡니다. 없으면 처음 실행할 때 만들고, 그다음부터는 표 블록을 그대로 두고 행 내용만 바꿉니다.
5. **페이지 본문을 갱신합니다.**
   - 맨 위 요약: 작성일자(갱신 시각, KST), 총평가금액, 총수익, 총수익률(총수익 ÷ 총매입금액 × 100)
   - 최근 매매일기와 그 매매일지 표
   - more 페이지: 모든 매매일기를 최근순으로 보여주고, 각 일기 바로 아래에 해당 매매일지 표를 붙입니다.
6. **분류별 비율을 갱신합니다.**
   - 보유주식을 분류별로 묶어 평가금액을 더합니다. 평가금액이 0원인 분류는 이미지에서 뺍니다.
   - 왼쪽에 원형(파이) 차트, 오른쪽에 분류·평가금액·비율 표를 그린 이미지 1장을 만듭니다.
   - 그 이미지를 공개 저장소 **mychart**의 `category-ratio.png`에 매번 덮어씁니다. mychart에는 차트 이미지만 올라가고 매매 데이터는 없습니다.
   - 노션의 **📊 분류별 비율** 이미지 블록(보유주식 표 바로 아래)은 그 공개 링크 끝에 실행 시각(`?t=YYYYMMDDHHMMSS`, KST)을 붙여 가리킵니다. 블록이 없으면 처음 실행할 때 만들고, 그다음부터는 블록을 그대로 두고 링크만 바꿉니다.
   - 이미지 업로드에 실패해도 보유주식·요약 갱신은 끝까지 진행합니다. 다만 실행 결과는 실패(빨간 X)로 표시해서 바로 알 수 있게 합니다.

| 저장소 | 공개 범위 | 역할 |
|---|---|---|
| mytrade | Private | 프로그램 코드와 실행 |
| mychart | Public | 차트 이미지만 보관 (매매 데이터 없음) |

### 가격 조회
- **국내종목·국내ETF·국내ETF-해외:** 6자리 티커(예: `360750`)로 원화 종가를 조회합니다.
- **해외종목·해외ETF:** 미국 티커(예: `AAPL`)의 달러 가격에 `USD/KRW` 환율을 곱해 원화로 바꿉니다. 그래서 매매일지의 단가는 원화로 입력합니다.
- 조회에 실패하면 직전 평가단가를 쓰고, 그것도 없으면 매입가를 씁니다. 실패 내용은 실행 로그에 경고로 남습니다.

## 설정 (14강 실습 순서)

### A. 처음 설정 (보유주식)
1. **Notion Integration을 만듭니다.**
   - https://www.notion.so/profile/integrations 에서 Internal integration을 만들고 토큰을 복사합니다.
   - 권한은 Read content, Update content, Insert content가 필요합니다.
   - My Trading Log 페이지 오른쪽 위의 `•••` → **연결(Connections)**에서 이 Integration을 추가합니다.
2. **mytrade 저장소(Private)를 만들고 코드를 올립니다.** **Add file → Upload files**에서 `src` 폴더, `.github` 폴더(숨김 폴더), `requirements.txt`를 함께 올리고 **Commit changes**를 누릅니다.
3. **Secret을 등록합니다.** mytrade의 **Settings → Secrets and variables → Actions → New repository secret**에서 Name은 `NOTION_TOKEN`, Value는 Integration Token으로 저장합니다.

### B. 분류별 비율 추가
4. **mychart 저장소를 만듭니다.** **+ → New repository**에서 이름은 `mychart`, 공개 범위는 **Public**으로 선택하고 **Create repository**를 누릅니다.
5. **Token을 발급합니다.** 프로필 → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**으로 들어갑니다.
   - Repository access: **Only select repositories → mychart** 하나만
   - Permissions: **Contents → Read and write**
   - 만든 Token은 다시 볼 수 없으니 바로 복사합니다.
6. **mytrade에 Secret을 등록합니다.** mychart가 아니라 **mytrade**의 Settings → Secrets and variables → Actions에서 Name은 `GH_CHART_TOKEN`, Value는 5번 Token으로 저장합니다.
7. **mychart가 다른 계정에 있다면 (선택):** 같은 화면의 **Variables** 탭에 `CHART_REPO`를 `계정이름/mychart`로 등록합니다. 등록하지 않으면 mytrade와 같은 계정의 `mychart`를 씁니다.
8. **(선택) 다른 노션 페이지를 쓰려면** Variables 탭에 `NOTION_PAGE_ID`를 등록합니다. 등록하지 않으면 현재 My Trading Log 페이지를 씁니다.

## 실행과 결과 확인

- **수동 실행:** mytrade의 **Actions → Hourly sync (trades + prices) → Run workflow**를 누릅니다. 기록을 등록한 직후 바로 반영하고 싶을 때도 이렇게 실행합니다.
- **자동 실행:** 그다음부터는 매시 30분(KST)에 자동으로 실행됩니다. GitHub 사정으로 몇 분 늦을 수 있습니다.
- **결과 확인**
  - Actions 화면에 초록 체크가 뜨면 성공입니다. 빨간 X가 뜨면 `sync` 작업의 로그를 열어 에러 메시지를 확인합니다.
  - mychart 저장소에 `category-ratio.png` 파일이 올라왔는지 확인합니다.
  - 노션 페이지의 보유주식 표 아래에 **📊 분류별 비율** 이미지가 보이는지 확인합니다.
  - 이미지가 보이지 않으면 `GH_CHART_TOKEN`의 권한을 확인합니다(mychart 선택, Contents: Read and write).
- **로컬 실행**
  ```bash
  pip install -r requirements-dev.txt
  NOTION_TOKEN=... python src/sync_trading_log.py --dry-run   # 계산 결과만 출력하고 Notion에는 쓰지 않음
  NOTION_TOKEN=... GH_CHART_TOKEN=... CHART_REPO=계정이름/mychart python src/sync_trading_log.py
  pytest -q
  ```

## 페이지에서 찾는 표식

프로그램은 아래 표식으로 페이지 블록을 찾습니다. 직접 편집할 때 이 문구는 바꾸지 마세요.

| 위치 | 표식 |
|---|---|
| 상단 1줄 | `📅 작성일자`로 시작하는 제목 |
| 상단 2줄 | `💰 총평가금액`으로 시작하는 제목 |
| 최근 매매일기 | `📝 매매일기`로 시작하는 제목2 → 문단 → 표 |
| 보유주식 표 | `💼 보유주식` 제목2 → 표 |
| 분류별 비율 | `📊 분류별 비율` 제목2 → 이미지 |
| 전체 매매일기 | 제목이 `more`인 하위 페이지 |
| 데이터베이스 | `매매일기`, `매매일지`, `보유주식` |

## 파일

- `.github/workflows/hourly-sync.yml`: Hourly sync (trades + prices). 매시 30분 자동 실행과 수동 실행
- `src/sync_trading_log.py`: 동기화 실행(진입점)
- `src/holdings.py`: 보유주식, 수익, 수익률 계산(순수 함수)
- `src/prices.py`: FinanceDataReader 가격 조회
- `src/category_chart.py`: 분류별 합산, 차트·표 이미지 생성, mychart 업로드
- `src/notion_api.py`: Notion API 클라이언트(읽기 전용 보호 포함)
- `src/timeutil.py`: KST 시간
- `tests/`: 계산 로직과 가짜 Notion·가짜 GitHub를 이용한 전체 동기화 테스트

## 기말 프로젝트 추가 블록 (분류별 비율 아래, 매시 30분 함께 갱신)

| 블록 | 무엇을 하나 | 근거 강의 |
|---|---|---|
| 🎯 목표 비중 점검 | 목표 40:30:30과 현재 비중 비교, 한 상품 50% 상한 확인, 다음 달 28만원으로 살 수량 계산(팔지 않고 매수로 조정), 다음 리밸런싱 점검일 | 9강 가계부, 11강 기본 포트폴리오 |
| 📈 내 수익률 vs 한 종목만 샀다면 | 매매일지를 날짜별로 다시 적용해 매일의 수익률을 계산하고, 같은 날 같은 돈을 한 ETF에만 넣었을 때와 비교 | 10강 분산·분할·장기 |
| 💸 계좌별 세금 비교 | 사유의 (ISA)/(일반계좌)로 계좌를 나눠, 지금 팔 때와 목표 8% 달성 때의 세금, ISA로 아낀 세금 계산 | 13강 종목별 사용계좌 |

- 각 블록의 인용문("왜 만들었나")은 처음 한 번만 만들고 이후에는 건드리지 않는다 → 직접 고쳐 써도 된다.
- 차트는 mychart 저장소의 `rebalance.png`, `performance.png`에 덮어쓴다.
- 세금은 매매차익만 단순 계산(분배금 제외)한 참고값이다.
