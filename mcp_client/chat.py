"""독서 도우미 챗봇. MCP 서버에 연결해 도구 목록을 받고, AI가 고른 도구를 서버에서 실행한다."""

import asyncio
import getpass
import json
import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters
from openai import AsyncOpenAI

# 연결할 서버 파일과 사용할 AI. 환경변수로 다른 AI를 고를 수 있다
SERVER = Path(__file__).resolve().parent.parent / "mcp_server" / "server.py"
BASE_URL = os.getenv("AI_BASE_URL", "https://hackathon.jitda.io/llm/v1")
MODEL = os.getenv("AI_MODEL", "jitda-chat")
RULES = (
    "너는 내 독서 생활을 돕는 도우미다. 내 책 기록과 책 정보는 추측하지 말고 도구로 찾아보고, 없으면 없다고 답한다. "
    "find_books로 찾은 책을 소개할 때는 '출처: YES24'와 링크를 함께 보여 준다. 내가 저장해 달라고 한 책만 저장한다. 책을 삭제하기 전에는 제목을 말하고 정말 지울지 먼저 묻는다. API 키를 채팅으로 묻지 않는다. 한국어로 짧게 답한다."
)


MAX_TOOL_TURNS = 15  # 질문 하나에 도구를 부를 수 있는 횟수


async def ask(ai: AsyncOpenAI, mcp: Client, tools: list[dict], messages: list[dict]) -> str:
    """AI에게 대화와 도구 목록을 보낸다. AI가 도구를 고르면 MCP 서버에서 실행하고 다시 묻는다."""
    for turn in range(MAX_TOOL_TURNS + 1):  # 마지막 한 번은 도구 결과를 보고 답하는 차례다
        response = await ai.chat.completions.create(
            model=MODEL, messages=messages, tools=tools, reasoning_effort="none"
        )
        message = response.choices[0].message
        if message.tool_calls and turn == MAX_TOOL_TURNS:
            break
        messages.append(message.model_dump(exclude_none=True))
        if not message.tool_calls:
            return message.content or ""
        for call in message.tool_calls:
            print(f"  [도구] {call.function.name} {call.function.arguments}")
            result = await mcp.call_tool(call.function.name, json.loads(call.function.arguments or "{}"))
            text = "\n".join(part.text for part in result.content if part.type == "text")
            messages.append({"role": "tool", "tool_call_id": call.id, "content": text or "결과 없음"})
    return f"도구를 {MAX_TOOL_TURNS}번 넘게 부르려고 해서 멈췄습니다. 질문을 나눠서 다시 해 주세요."


async def get_tools(mcp: Client) -> list[dict]:
    """서버의 도구 목록을 AI가 읽는 모양으로 바꾼다. 웹사이트(web.py)도 함께 쓴다."""
    listed = await mcp.list_tools()
    return [
        {
            "type": "function",
            "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema},
        }
        for tool in listed.tools
    ]


async def main() -> None:
    # 키는 화면에 보이지 않게 입력받고, 파일에 저장하지 않는다
    key = os.getenv("AI_API_KEY") or getpass.getpass("AI 키 (화면에 안 보임): ").strip()
    ai = AsyncOpenAI(base_url=BASE_URL, api_key=key)

    # 1. MCP 서버를 켜고 연결한다
    async with Client(StdioServerParameters(command=sys.executable, args=[str(SERVER)])) as mcp:
        # 2. 서버에 어떤 도구가 있는지 물어보고, AI가 읽는 모양으로 바꾼다
        tools = await get_tools(mcp)
        print("연결된 도구:", ", ".join(tool["function"]["name"] for tool in tools))
        print("질문을 입력하세요. 그냥 Enter를 누르면 끝납니다.\n")

        # 3. 질문을 받아 AI에게 묻는다
        messages: list[dict] = [{"role": "system", "content": RULES}]
        while question := input("나: ").strip():
            messages.append({"role": "user", "content": question})
            print(f"AI: {await ask(ai, mcp, tools, messages)}\n")


if __name__ == "__main__":
    asyncio.run(main())
