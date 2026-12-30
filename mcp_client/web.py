"""독서 도우미 웹사이트. chat.py의 챗봇을 내 컴퓨터의 브라우저에서 쓰게 해 준다."""

import asyncio
import contextlib
import getpass
import json
import os
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn
from dotenv import dotenv_values
from mcp import Client, StdioServerParameters
from openai import APIConnectionError, AsyncOpenAI, AuthenticationError, OpenAIError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from chat import BASE_URL, RULES, SERVER, ask, get_tools

FOLDER = Path(__file__).resolve().parent
ENV_FILE = FOLDER.parent / ".env"
HOST = "127.0.0.1"  # 내 컴퓨터에서만 열린다. 키와 서재를 지키려면 바꾸지 않는다
PORT = int(os.getenv("WEB_PORT", "8321"))


def read_ai_key() -> str:
    """짓다 AI 키를 환경변수 → .env → 직접 입력 순서로 찾는다. 키는 브라우저로 보내지 않는다."""
    saved = os.getenv("AI_API_KEY") or dotenv_values(ENV_FILE, encoding="utf-8-sig").get("AI_API_KEY")
    return (saved or getpass.getpass("AI 키 (화면에 안 보임): ")).strip()


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    """웹사이트가 켜질 때 MCP 서버를 함께 켜고, 꺼질 때 함께 끈다."""
    async with Client(StdioServerParameters(command=sys.executable, args=[str(SERVER)])) as mcp:
        app.state.mcp = mcp
        app.state.tools = await get_tools(mcp)
        app.state.found = {}  # ISBN별 표지, 링크, 출판사, 출간일. 같은 책을 여러 번 찾지 않게 잠깐 기억한다
        app.state.chats = {}  # 대화 번호별로 나눈 대화. 웹사이트를 끄면 사라진다
        app.state.lock = asyncio.Lock()  # 질문을 한 번에 하나씩 처리한다
        yield


async def home(request: Request) -> FileResponse:
    """화면(index.html)을 보낸다."""
    return FileResponse(FOLDER / "index.html", headers={"Cache-Control": "no-cache"})


async def library(request: Request) -> JSONResponse:
    """내 서재 전체를 get_my_library 도구로 가져온다."""
    result = await request.app.state.mcp.call_tool("get_my_library", {})
    text = result.content[0].text if result.content else ""
    if result.is_error:
        return JSONResponse({"error": "서재를 불러오지 못했습니다."}, status_code=500)
    return JSONResponse(json.loads(text))


async def book(request: Request) -> JSONResponse:
    """ISBN으로 예스24에서 표지, 링크, 출판사, 출간일을 찾는다. 파일이나 DB에는 저장하지 않는다."""
    isbn, state = request.query_params.get("isbn", ""), request.app.state
    if not (len(isbn) == 13 and isbn.isascii() and isbn.isdigit()):
        return JSONResponse({"error": "잘못된 요청입니다."}, status_code=400)
    if isbn not in state.found:
        found = {}
        for category in ("국내도서", "외국도서", "전자책"):
            result = await state.mcp.call_tool("find_books", {"mode": "search", "query": isbn, "category": category})
            if result.is_error:  # 키가 없거나 연결이 안 되면 표지 없이 보여 준다. 다음에 다시 찾는다
                return JSONResponse({})
            found = next((item for item in books_in(result.content[0].text) if item["isbn13"] == isbn), {})
            if found:
                break
        state.found[isbn] = {name: found[name] for name in ("cover", "link", "publisher", "published") if found.get(name)}
    return JSONResponse(state.found[isbn])


async def read_json(request: Request) -> dict | None:
    """JSON 요청만 읽는다. 다른 웹사이트가 몰래 요청을 보내는 것을 브라우저가 막아 준다."""
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        return None
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def save(request: Request) -> JSONResponse:
    """책 정보 창에서 바꾼 상태, 날짜, 별점, 발췌 문장을 save_book 도구로 저장한다."""
    body = await read_json(request)
    if not body or not isinstance(body.get("isbn"), str):
        return JSONResponse({"error": "잘못된 요청입니다."}, status_code=400)
    # 이 화면에서 바꿀 수 있는 항목만 넘긴다
    allowed = ("isbn", "status", "finished_date", "rating", "quote", "remove_quote")
    given = {name: body[name] for name in allowed if name in body}
    result = await request.app.state.mcp.call_tool("save_book", given)
    text = result.content[0].text if result.content else ""
    if result.is_error:
        print(f"  [오류] {text}")
        return JSONResponse({"error": "저장하지 못했습니다. 다시 시도해 주세요."}, status_code=400)
    return JSONResponse(json.loads(text))


async def delete(request: Request) -> JSONResponse:
    """책 정보에서 삭제 버튼을 누른 책을 delete_book 도구로 지운다."""
    body = await read_json(request)
    if not body or not isinstance(body.get("isbn"), str) or not isinstance(body.get("title"), str):
        return JSONResponse({"error": "잘못된 요청입니다."}, status_code=400)
    result = await request.app.state.mcp.call_tool("delete_book", {"isbn": body["isbn"], "title": body["title"]})
    text = result.content[0].text if result.content else ""
    if result.is_error:
        print(f"  [오류] {text}")
        return JSONResponse({"error": "삭제하지 못했습니다. 다시 시도해 주세요."}, status_code=400)
    return JSONResponse(json.loads(text))


def books_in(text: str) -> list[dict]:
    """도구 결과 글자에서 책 목록을 꺼낸다. 책 목록이 아니면 빈 목록을 돌려준다."""
    try:
        return json.loads(text)["books"]
    except (ValueError, KeyError, TypeError):
        return []


async def chat(request: Request) -> JSONResponse:
    """질문을 AI에게 보내고, 답과 사용한 도구 이름을 돌려준다."""
    body = await read_json(request)
    if not body or "chat_id" not in body or "question" not in body:
        return JSONResponse({"error": "잘못된 요청입니다."}, status_code=400)
    chat_id, question = str(body["chat_id"]), str(body["question"]).strip()
    if not question:
        return JSONResponse({"error": "질문을 입력해 주세요."}, status_code=400)

    state = request.app.state
    async with state.lock:
        messages = state.chats.setdefault(chat_id, [{"role": "system", "content": RULES}])
        start = len(messages)
        messages.append({"role": "user", "content": question})
        try:
            answer = await ask(state.ai, state.mcp, state.tools, messages)
        except Exception as error:
            del messages[start:]  # 실패한 질문은 지워야 다음 질문이 꼬이지 않는다
            if isinstance(error, AuthenticationError):
                message = "AI 키가 맞지 않습니다. 터미널에서 웹사이트를 끄고 키를 다시 넣어 주세요."
            elif isinstance(error, APIConnectionError):
                message = "AI에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요."
            elif isinstance(error, OpenAIError):
                message = "AI가 답하지 못했습니다. 잠시 뒤 다시 시도해 주세요."
            else:
                message = "문제가 생겼습니다. 다시 시도해 주세요."
            print(f"  [오류] {type(error).__name__}")
            return JSONResponse({"error": message}, status_code=502)
        used = [call["function"]["name"] for m in messages[start:] for call in m.get("tool_calls") or []]
        # 화면에서 답 옆에 표지를 그릴 수 있게, 이번에 예스24에서 찾은 책의 표지를 함께 보낸다
        covers = [
            {"title": item["title"], "link": item["link"], "cover": item["cover"]}
            for m in messages[start:]
            if m["role"] == "tool"
            for item in books_in(m["content"])
            if item.get("cover") and item.get("link") and item.get("title")
        ]
    return JSONResponse({"answer": answer, "tools": used, "covers": covers})


app = Starlette(
    routes=[
        Route("/", home),
        Route("/api/library", library),
        Route("/api/book", book),
        Route("/api/save", save, methods=["POST"]),
        Route("/api/delete", delete, methods=["POST"]),
        Route("/api/chat", chat, methods=["POST"]),
    ],
    # 내 컴퓨터 주소로 들어온 요청만 받는다
    middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])],
    lifespan=lifespan,
)


if __name__ == "__main__":
    app.state.ai = AsyncOpenAI(base_url=BASE_URL, api_key=read_ai_key())
    address = f"http://{HOST}:{PORT}"
    print(f"독서 도우미: {address}  (끄려면 이 터미널에서 Ctrl + C)")
    if not os.getenv("WEB_NO_BROWSER"):
        threading.Timer(2, webbrowser.open, [address]).start()  # 2초 뒤 브라우저를 연다
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
