"""독서 도우미 MCP 서버. 예스24에서 책을 찾고, 내 서재(산 책, 읽은 책, 읽고 싶은 책)를 저장하고, 보여 주고, 지운다."""

import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dotenv import dotenv_values
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# 실행 위치와 상관없이 항상 프로젝트 폴더(my-mcp-lab)를 기준으로 파일을 찾는다
PROJECT = Path(__file__).resolve().parent.parent
DB = PROJECT / "books.db"
ENV_FILE = PROJECT / ".env"

API = "https://apis.yes24.com/v1"
SOURCE = "출처: YES24"  # 예스24 약관에 따라 책 정보를 보여 줄 때 함께 표시한다
KEY_GUIDE = (
    "find_books를 쓰려면 예스24 API 키가 필요합니다. https://developers.yes24.com 에서 무료로 발급받아 "
    f"{ENV_FILE} 파일의 YES24_API_KEY= 뒤에 직접 넣어 주세요. 키를 채팅에 적지 마세요. "
    "키가 없어도 save_book, get_my_library, delete_book은 쓸 수 있습니다."
)

# search에서 고를 수 있는 분야. 왼쪽은 우리가 쓰는 말, 오른쪽은 예스24가 쓰는 값
SEARCH_CATEGORIES = {"국내도서": "BOOK", "외국도서": "FOREIGN", "전자책": "EBOOK"}

# 책 상태는 이 네 가지만 쓸 수 있다
Status = Literal["위시리스트", "구매함", "읽는 중", "완독"]

server = MCPServer("reading-helper")


def connect() -> sqlite3.Connection:
    """내 서재 파일(books.db)을 연다. 파일이나 표가 없으면 새로 만든다."""
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row  # 결과를 {"title": ...} 모양으로 바꾸기 쉽게 한다
    conn.execute(
        """CREATE TABLE IF NOT EXISTS books (
            isbn TEXT PRIMARY KEY, title TEXT, author TEXT, status TEXT,
            rating INTEGER, review TEXT, finished_date TEXT
        )"""
    )
    # 발췌 문장은 책 한 권에 여러 개일 수 있어서 따로 저장한다. 같은 문장은 한 번만 들어간다
    conn.execute("CREATE TABLE IF NOT EXISTS quotes (isbn TEXT, text TEXT, UNIQUE (isbn, text))")
    return conn


def with_quotes(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """책 한 권에 발췌 문장 목록(저장한 순서)을 붙인다."""
    quotes = conn.execute("SELECT text FROM quotes WHERE isbn = ? ORDER BY rowid", (row["isbn"],))
    return {**dict(row), "quotes": [quote["text"] for quote in quotes]}


def squash(text: str | None) -> str:
    """띄어쓰기와 대소문자를 무시하고 비교할 수 있게 바꾼다. 예: "해리 포터" → "해리포터"."""
    return "".join((text or "").split()).lower()


def call_yes24(path: str, **params) -> dict:
    """예스24 API를 부르고 결과의 data 부분을 돌려준다. 결과가 없으면 빈 dict를 돌려준다."""
    # 부를 때마다 .env를 읽으므로, 키를 넣은 뒤 서버를 다시 켜지 않아도 된다
    # utf-8-sig: 메모장이 파일 맨 앞에 붙이는 보이지 않는 글자(BOM)도 처리한다
    key = (dotenv_values(ENV_FILE, encoding="utf-8-sig").get("YES24_API_KEY") or "").strip()
    if not key:
        raise ToolError(KEY_GUIDE)
    if not key.isascii():
        raise ToolError("YES24_API_KEY에 한글 등 키에 쓸 수 없는 글자가 있습니다. .env를 확인해 주세요.")

    request = Request(f"{API}/{path}?{urlencode(params)}", headers={"X-Api-Key": key})
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response).get("data") or {}
    except HTTPError as error:
        if error.code == 404:  # 예스24는 "결과 없음"을 404로 알려 준다
            return {}
        if error.code == 401:
            raise ToolError("예스24가 API 키를 거절했습니다. .env의 YES24_API_KEY 값이 맞는지 확인해 주세요.")
        if error.code == 429:
            raise ToolError("예스24 호출 한도를 넘었습니다. 잠시 뒤 다시 시도해 주세요.")
        raise ToolError(f"예스24에서 오류가 났습니다. (HTTP {error.code})")
    except (OSError, ValueError):  # 인터넷 끊김, 시간 초과, 이상한 응답
        raise ToolError("예스24에 연결하지 못했습니다. 인터넷 연결을 확인하고 잠시 뒤 다시 시도해 주세요.")


def find_category(name: str) -> tuple[str, str]:
    """분야 이름으로 예스24 분야 번호와 전체 이름을 찾는다. 이름이 비어 있으면 국내도서 전체다."""
    if not name.strip():
        return "001", "국내도서"
    word = squash(name)
    rows = call_yes24("category/list").get("data") or []
    found = [row for row in rows if word in squash(row["categoryName"])]
    if not found:
        raise ToolError(f"'{name}' 분야를 찾지 못했습니다. '소설', '경제', '인문'처럼 짧게 바꿔 보세요.")
    # 국내도서(001로 시작) → 이름이 똑같은 것 → 더 큰 분야(번호가 짧음) 순서로 고른다
    best = min(
        found,
        key=lambda row: (
            not row["categoryId"].startswith("001"),
            squash(row["categoryName"]) != word,
            len(row["categoryId"]),
        ),
    )
    return best["categoryId"], best.get("categoryFullPath") or best["categoryName"]


def to_book(item: dict) -> dict:
    """예스24 결과에서 필요한 항목만 고른다."""
    return {
        "title": item.get("title"),
        "author": item.get("author"),
        "publisher": item.get("publisher"),
        "published": item.get("publishDate"),  # 출간일. 예: 20220328
        "isbn13": item.get("isbn13"),
        "price": item.get("salePrice"),  # 판매가
        "list_price": item.get("shopPrice"),  # 정가
        "link": item.get("link"),
        "cover": item.get("cover"),  # 표지 그림 주소
    }


@server.tool()
def find_books(mode: Literal["search", "bestseller"], query: str = "", category: str = "") -> dict:
    """예스24에서 책을 검색하거나 지금의 베스트셀러를 가져온다.

    언제 쓰나: 책의 저자, 출판사, ISBN, 가격, 링크가 필요할 때, 요즘 잘 팔리는 책이나 읽을 책 추천을 물을 때,
    책을 저장하기 전에 ISBN13을 알아낼 때. 기억에 의존하지 말고 이 도구로 확인한다.

    mode="search": query에 제목, 저자 같은 검색어를 넣는다. category는 국내도서(기본), 외국도서, 전자책 중 하나다.
    mode="bestseller": 종합 베스트셀러 10권. category에 "소설", "경제"처럼 분야 이름을 넣을 수 있고, 비우면 국내도서 전체다.
        이미 내 서재에 있는 책은 빼고 돌려준다. rank는 원래 순위라서 중간 번호가 빌 수 있다.
    price는 판매가, list_price는 정가(원)다. 책을 보여 줄 때는 "출처: YES24"와 각 책의 링크를 꼭 함께 보여 준다.
    cover는 화면에 표지를 그릴 때 쓰는 주소다. 답에 글자로 적지 않는다.
    검색 결과가 없으면 예스24가 검색어를 고쳐서 찾을 수 있으니, 찾던 책이 맞는지 확인한다.
    찾은 책을 save_book으로 자동 저장하지 않는다. 사용자가 저장해 달라고 한 책만 저장한다.

    사용자가 할 만한 말: "채식주의자 책 찾아 줘", "한강 작가 책 뭐 있어?", "요즘 베스트셀러 뭐야?", "소설 베스트셀러 중에 안 읽은 거 추천해 줘"
    """
    if mode == "search":
        if not query.strip():
            raise ToolError("search에는 검색어(query)가 필요합니다. 책 제목이나 저자를 넣어 주세요.")
        name = category.strip() or "국내도서"
        if name not in SEARCH_CATEGORIES:
            raise ToolError(f"search의 category는 {', '.join(SEARCH_CATEGORIES)} 중 하나여야 합니다.")
        data = call_yes24("goods/itemList", query=query.strip(), category=SEARCH_CATEGORIES[name], pageSize=10)
        return {"source": SOURCE, "category": name, "books": [to_book(item) for item in data.get("items") or []]}

    category_id, name = find_category(category)
    # 내 서재에 있는 책을 빼도 10권이 남도록 넉넉하게 100권을 가져온다
    data = call_yes24("category/bestseller", categoryId=category_id, pageSize=100)
    with closing(connect()) as conn:
        mine = {row["isbn"] for row in conn.execute("SELECT isbn FROM books")}
    books = [
        {"rank": item.get("sortOrder"), **to_book(item)}
        for item in data.get("items") or []
        if item.get("isbn13") not in mine
    ]
    return {"source": SOURCE, "category": name, "books": books[:10]}


@server.tool()
def save_book(
    isbn: str,
    title: str | None = None,
    author: str | None = None,
    status: Status | None = None,
    rating: float | None = None,
    review: str | None = None,
    finished_date: str | None = None,
    quote: str | None = None,
    remove_quote: str | None = None,
) -> dict:
    """내 서재에 책을 저장하거나, 이미 있는 책의 상태, 별점, 감상, 발췌 문장을 고친다.

    언제 쓰나: 사용자가 책을 저장해 달라고 하거나, 샀다, 읽기 시작했다, 다 읽었다고 알려 주거나, 별점, 감상, 책 속 문장을 남길 때.
    사용자가 말한 책만 저장한다. 검색 결과나 베스트셀러 목록을 통째로 저장하지 않는다.
    가격은 저장하지 않는다. 가격이 필요하면 find_books로 다시 조회한다.

    isbn은 13자리 ISBN이다. 모르면 지어내지 말고 get_my_library나 find_books로 먼저 찾고, 그래도 없으면 사용자에게 묻는다.
    처음 저장하는 책은 title과 status가 꼭 필요하다. status는 위시리스트, 구매함, 읽는 중, 완독 중 하나다.
    이미 있는 책은 바꿀 항목만 넣는다. 넣지 않은 항목(별점, 감상 등)은 그대로 남는다.
    rating은 1.0~5.0점이고 소수점 한 자리까지 넣는다(예: 4.3). finished_date는 다 읽은 날짜(YYYY-MM-DD)다.
    quote는 책에서 발췌한 문장 하나다. 넣을 때마다 기존 문장 뒤에 추가된다. 내 생각은 quote가 아니라 review에 넣는다.
    remove_quote는 지울 발췌 문장이다. 사용자가 지워 달라고 할 때만, 저장된 문장을 그대로 넣는다.
    별점, 감상, 날짜, 발췌 문장은 사용자가 말한 것만 넣고 추측하거나 지어내지 않는다.

    사용자가 할 만한 말: "이 책 위시리스트에 넣어 줘", "채식주의자 샀어", "어제 다 읽었어. 별점 4.3점!", "감상은 '문장이 아름답다'로 적어 줘", "이 문장 발췌해서 저장해 줘"
    """
    isbn = isbn.replace("-", "").replace(" ", "")
    if not (len(isbn) == 13 and isbn.isascii() and isbn.isdigit()):
        raise ToolError("isbn은 숫자 13자리(ISBN13)여야 합니다. find_books로 찾거나 책 뒷면을 확인해 주세요.")
    if rating is not None and not (1 <= rating <= 5 and round(rating, 1) == rating):
        raise ToolError("별점은 1.0~5.0점 사이에서 소수점 한 자리까지만 넣을 수 있습니다. 예: 4.3")
    if finished_date:
        try:
            finished_date = date.fromisoformat(finished_date).isoformat()
        except ValueError:
            raise ToolError("finished_date는 2026-01-31처럼 YYYY-MM-DD 모양의 실제 날짜여야 합니다.")

    given = {
        "title": title,
        "author": author,
        "status": status,
        "rating": rating,
        "review": review,
        "finished_date": finished_date,
    }
    # 입력하지 않은 항목(None)과 빈 글자는 뺀다. 그래야 기존 별점과 감상이 지워지지 않는다
    given = {name: value for name, value in given.items() if value is not None and str(value).strip()}

    # with conn: 끝까지 성공하면 저장하고, 중간에 오류가 나면 되돌린다
    with closing(connect()) as conn, conn:
        exists = conn.execute("SELECT 1 FROM books WHERE isbn = ?", (isbn,)).fetchone()
        if not exists:
            if "title" not in given or "status" not in given:
                raise ToolError("내 서재에 없는 책입니다. 처음 저장할 때는 title과 status가 필요합니다.")
            conn.execute("INSERT INTO books (isbn) VALUES (?)", (isbn,))
        # 입력한 항목만 바꾼다. 항목 이름은 위의 given에서만 오고, 값은 ?로 넣으므로 안전하다
        for name, value in given.items():
            conn.execute(f"UPDATE books SET {name} = ? WHERE isbn = ?", (value, isbn))
        if quote and quote.strip():
            conn.execute("INSERT OR IGNORE INTO quotes VALUES (?, ?)", (isbn, quote.strip()))
        if remove_quote and remove_quote.strip():
            removed = conn.execute("DELETE FROM quotes WHERE isbn = ? AND text = ?", (isbn, remove_quote.strip()))
            if not removed.rowcount:
                raise ToolError("그 발췌 문장을 찾지 못했습니다. get_my_library로 저장된 문장을 확인해 주세요.")
        book = with_quotes(conn, conn.execute("SELECT * FROM books WHERE isbn = ?", (isbn,)).fetchone())
    return {"result": "수정함" if exists else "새로 저장함", "book": book}


@server.tool()
def get_my_library(status: Status | None = None, keyword: str = "") -> dict:
    """내 서재에 저장된 책을 상태나 제목, 저자로 찾아 보여 준다. 조건이 없으면 전체를 보여 준다.

    언제 쓰나: 사용자가 산 책, 읽은 책, 읽는 중인 책, 읽고 싶은 책이나 전에 남긴 별점, 감상, 발췌 문장을 물을 때.
    내 취향에 맞는 책을 추천하기 전에도 먼저 쓴다. 사용자의 책 기록은 추측하지 말고 이 도구로 확인한다.

    status는 위시리스트, 구매함, 읽는 중, 완독 중 하나다. keyword는 제목이나 저자의 일부다. 둘 다 넣으면 모두 맞는 책만 나온다.

    사용자가 할 만한 말: "내 서재 보여 줘", "내가 읽은 책 뭐 있지?", "위시리스트에 뭐 있어?", "한강 책 중에 내가 가진 거 있어?", "채식주의자에서 적어 둔 문장 보여 줘"
    """
    with closing(connect()) as conn:
        books = [with_quotes(conn, row) for row in conn.execute("SELECT * FROM books ORDER BY rowid DESC").fetchall()]
    word = squash(keyword)
    found = [
        book
        for book in books
        if (status is None or book["status"] == status)
        and (word in squash(book["title"]) or word in squash(book["author"]))
    ]
    return {"count": len(found), "books": found}


@server.tool()
def delete_book(isbn: str, title: str) -> dict:
    """내 서재에서 책 한 권을 지운다. 별점, 감상, 발췌 문장도 함께 지워지고 되돌릴 수 없다.

    언제 쓰나: 사용자가 위시리스트나 내 서재에서 책을 삭제하거나 빼 달라고 분명히 말했을 때만.
    지우기 전에 get_my_library로 책을 찾아 제목과 함께 지워질 기록을 알려 주고, 정말 지울지 묻는다. 사용자가 그렇다고 답한 다음에 쓴다.
    샀거나 다 읽었다는 말은 삭제가 아니다. 그때는 save_book으로 상태를 바꾼다. 발췌 문장만 지울 때도 save_book의 remove_quote를 쓴다.

    isbn과 title은 get_my_library에 나온 그대로 넣는다. 둘이 같은 책이 아니면 지우지 않는다. 한 번에 한 권만 지운다.

    사용자가 할 만한 말: "모순은 위시리스트에서 빼 줘", "내 서재에서 이 책 삭제해 줘", "잘못 저장한 책 지워 줘"
    """
    isbn = isbn.replace("-", "").replace(" ", "")
    with closing(connect()) as conn, conn:
        row = conn.execute("SELECT * FROM books WHERE isbn = ?", (isbn,)).fetchone()
        if not row:
            raise ToolError("내 서재에 없는 책입니다. get_my_library로 저장된 책을 확인해 주세요.")
        # ISBN을 잘못 넣어 엉뚱한 책을 지우지 않게 제목도 맞는지 본다
        if squash(title) != squash(row["title"]):
            raise ToolError(f"이 ISBN은 '{row['title']}'입니다. 제목이 달라서 지우지 않았습니다.")
        book = with_quotes(conn, row)
        conn.execute("DELETE FROM quotes WHERE isbn = ?", (isbn,))
        conn.execute("DELETE FROM books WHERE isbn = ?", (isbn,))
    return {"result": "삭제함", "book": book}


if __name__ == "__main__":
    server.run()
