# 독서 도우미 MCP (reading-helper)

<p align="center">
  <img src="./assets/_main.png" width="45%">
  <img src="./assets/_recommend1.png" width="45%">
</p>
<p align="center">
  <img src="./assets/_recommend2.png" width="45%">
  <img src="./assets/_recommend3.png" width="45%">
</p>

AI는 내가 산 책, 읽은 책, 읽고 싶은 책과 지금의 베스트셀러를 혼자서는 모릅니다. 이 MCP 서버가 도구 네 개로 알려 줍니다.

| 폴더 | 하는 일 |
|---|---|
| `mcp_server/` | **도구를 가진 쪽.** 책을 찾고, 내 서재를 저장하고 보여 주고 지우는 서버 |
| `mcp_client/` | **도구를 쓰는 쪽.** AI가 도구를 쓰게 하는 챗봇(`chat.py`)과 웹사이트(`web.py`) |

```
나 → Claude Code, chat.py, web.py(웹사이트) ⇄ AI (어떤 도구를 쓸지 고름)
                    ⇅ MCP
          mcp_server/server.py (도구를 실행함) → books.db, 예스24 Open API
```

책 정보는 [예스24 Open API](https://developers.yes24.com)에서 가져옵니다. (출처: YES24)

## 도구

| 도구 | 하는 일 | 예스24 키 |
|---|---|---|
| `find_books(mode, query, category)` | 책 검색(`search`) 또는 종합 베스트셀러(`bestseller`) | 필요 |
| `save_book(isbn, title, author, status, rating, review, finished_date, quote, remove_quote)` | 내 서재에 저장하거나 고치기 | 필요 없음 |
| `get_my_library(status, keyword)` | 내 서재를 상태나 제목, 저자로 찾기. 조건이 없으면 전체 | 필요 없음 |
| `delete_book(isbn, title)` | 내 서재에서 책 한 권 지우기 | 필요 없음 |

**find_books**
- 제목, 저자, 출판사, 출간일(`published`), ISBN13, 판매가(`price`), 정가(`list_price`), 링크, 표지 주소(`cover`)를 10권까지 돌려주고, "출처: YES24"를 함께 표시합니다. (예스24 약관에 필요한 표시입니다)
- `search`의 `category`는 국내도서(기본), 외국도서, 전자책 중 하나입니다.
- `bestseller`의 `category`에는 "소설", "경제"처럼 분야 이름을 넣습니다. 비우면 국내도서 전체입니다.
- 베스트셀러에서는 이미 내 서재에 있는 책을 뺍니다. 그래서 순위 번호가 중간에 빌 수 있습니다.

**save_book**
- `status`는 위시리스트, 구매함, 읽는 중, 완독 중 하나입니다.
- 새 책은 ISBN13, 제목, 상태가 꼭 필요합니다.
- 같은 ISBN이 있으면 입력한 항목만 고칩니다. 기존 별점과 감상은 지워지지 않습니다.
- `quote`에 책 속 문장을 넣으면 발췌 문장으로 하나씩 추가됩니다. `remove_quote`에 같은 문장을 넣으면 지웁니다.
- 내가 저장해 달라고 한 책만 저장합니다. 검색 결과나 베스트셀러 목록을 통째로 저장하지 않습니다.
- 가격은 바뀔 수 있어서 저장하지 않습니다. 필요할 때 `find_books`로 다시 조회합니다.
- 별점은 1.0~5.0점이고 소수점 한 자리까지 넣을 수 있습니다(예: 4.3). 날짜는 `2026-01-31` 모양입니다.

**delete_book**
- 책과 함께 별점, 감상, 발췌 문장도 지워지고 **되돌릴 수 없습니다.**
- ISBN과 제목이 같은 책일 때만 지웁니다. 한 번에 한 권만 지웁니다.
- AI는 지우기 전에 정말 지울지 먼저 묻도록 안내받습니다.

## 설치

파이썬 3.10 이상이 필요합니다. Windows PowerShell에서 프로젝트 폴더를 열고 한 줄씩 실행합니다.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

macOS는 `python3 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`입니다.

## 예스24 API 키 넣기

1. [예스24 개발자센터](https://developers.yes24.com)에 예스24 계정으로 로그인합니다.
2. **API Key 신청**에서 활용 목적을 적고 약관에 동의하면 바로 발급됩니다.
3. `.env.example`을 복사해 `.env`를 만듭니다. (이미 있으면 건너뜁니다)

   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```

4. `.env`를 열어 `=` 뒤에 키를 붙여넣고 저장합니다.

   ```
   YES24_API_KEY=발급받은키
   ```

키를 넣은 뒤 서버를 다시 켤 필요는 없습니다. **키를 채팅이나 코드에 적지 마세요.** `.env`는 `.gitignore`에 있어 GitHub에 올라가지 않습니다.

키가 없어도 서버는 켜지고 `save_book`, `get_my_library`, `delete_book`은 작동합니다.

## 실행

### Claude Code에서 쓰기

프로젝트 폴더에서 한 번만 실행합니다.

```powershell
claude mcp add --scope user reading-helper -- "$PWD\.venv\Scripts\python.exe" "$PWD\mcp_server\server.py"
```

Claude Code를 껐다 켜고 새 대화에서 말하면 됩니다. 서버는 Claude Code가 알아서 켭니다.

### 웹사이트에서 쓰기

```powershell
.venv\Scripts\python mcp_client\web.py
```

1. `AI 키 (화면에 안 보임):`이 나오면 짓다 AI 키를 붙여넣고 Enter를 누릅니다.
2. 브라우저가 저절로 열립니다. 안 열리면 주소창에 `http://127.0.0.1:8321`을 입력합니다.
3. 왼쪽 책장에서 책을 누르면 책장 위의 **책 정보**에 표지, 출판사, 출간년도, 감상이 보입니다. **구매한 책**에서는 별점을 4.3처럼 적어 저장하고(별을 누르면 1~5점으로 바로 저장), 발췌한 문장을 저장하거나 지울 수 있습니다. 오른쪽에서 대화합니다. 저장한 책은 책장에 바로 나타납니다.
   책 정보 창에서 **위시리스트, 구매함, 읽는 중, 완독** 버튼을 누르면 상태가 바로 바뀌고, 완독한 책에는 다 읽은 날도 적을 수 있습니다. 맨 아래 **서재에서 삭제**를 누르면 한 번 더 물어본 뒤 책을 지웁니다. **책 정보** 제목 줄의 화살표를 누르면 내용이 펼쳐지거나 접힙니다.
   책장은 **위시 리스트**와 **구매한 책** 두 영역입니다. 위시 리스트는 연한 회색입니다. 구매한 책은 읽는 중(초록색, 책갈피) → 구매함(보라색) → 완독(파란색, 체크 마크) 순서로 꽂히고, 같은 상태끼리는 최근에 추가한 책이 앞에 옵니다.
4. 끌 때는 터미널에서 **Ctrl + C**를 누릅니다. 터미널을 닫아도 꺼집니다.

- **내 컴퓨터에서만 열립니다.** 다른 사람이나 휴대폰에서는 접속할 수 없고, 키는 브라우저로 보내지 않습니다.
- 켤 때마다 키를 입력하기 귀찮으면 `.env`에 `AI_API_KEY=짓다AI키` 한 줄을 추가합니다. (선택)
- 책 표지, 출판사, 출간년도는 저장하지 않고 예스24에서 그때그때 가져옵니다. 예스24 키가 없거나 예스24에 없는 책은 "표지 없음", "출판 정보 없음"으로 나옵니다.
- 대화 내용은 새로고침하거나 웹사이트를 끄면 사라집니다. 저장한 책은 남습니다.
- `8321` 번호를 이미 쓰고 있다는 오류가 나면 웹사이트가 이미 켜져 있는지 봅니다. 다른 번호를 쓰려면 먼저 `$env:WEB_PORT = "8322"`를 실행합니다.

### 터미널 챗봇에서 쓰기

```powershell
.venv\Scripts\python mcp_client\chat.py
```

짓다 AI 키를 붙여넣고 물어봅니다. 이 키는 예스24 키와 다른 것이며, 화면에 보이지 않고 저장되지도 않습니다. 다른 AI를 쓰려면 환경변수 `AI_BASE_URL`, `AI_MODEL`, `AI_API_KEY`를 정합니다.

## 사용 예시

- "채식주의자 책 찾아서 위시리스트에 넣어 줘"
- "요즘 소설 베스트셀러 중에 내가 안 가진 책 알려 줘"
- "채식주의자 어제 다 읽었어. 별점 5점, 감상은 '문장이 강렬하다'로 저장해 줘"
- "내 서재 보여 줘" / "완독한 책만 보여 줘" / "한강 책 중에 내가 가진 거 있어?"
- "모순은 위시리스트에서 빼 줘"

## 내 데이터

내 서재는 프로젝트 폴더의 `books.db`에 저장됩니다. 껐다 켜도 남고, GitHub에는 올라가지 않습니다. 백업하려면 이 파일을 복사해 두세요.

## 막혔을 때

- **도구가 안 보임**: Claude Code를 껐다 켭니다. `claude mcp get reading-helper`로 연결 상태를 봅니다.
- **폴더를 옮겼거나 이름을 바꿈**: 연결은 절대 경로를 쓰므로 `.venv`를 새로 만들고 다시 연결합니다.
- **API 키를 거절했다고 나옴**: `.env`의 키를 다시 확인합니다.
- **연결 끊기**: `claude mcp remove --scope user reading-helper`

[pekopekopekopayo/my-mcp-lab](https://github.com/pekopekopekopayo/my-mcp-lab)의 구조와 코드 방식을 참고했습니다.
