"""Checks that the DeepSeek API key in .env works. Run: python scripts/check_deepseek.py"""

import os
import sys

from dotenv import load_dotenv
from langchain_deepseek import ChatDeepSeek

load_dotenv()

key = os.getenv("DEEPSEEK_API_KEY", "")
model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")

if not key or key == "sk-your-key-here":
    sys.exit("❌ DEEPSEEK_API_KEY is missing. Put your real key in .env")

print(f"Key loaded: {key[:5]}...{key[-4:]}  (length {len(key)})")
print(f"Model: {model}")

llm = ChatDeepSeek(model=model, temperature=0)

try:
    reply = llm.invoke([
        ("system", "You are a friendly restaurant assistant."),
        ("human", "Reply with exactly this sentence: DeepSeek connection OK"),
    ])
except Exception as exc:
    text = str(exc)
    if "401" in text:
        sys.exit("❌ 401: the API key is wrong. Copy it again from platform.deepseek.com")
    if "402" in text:
        sys.exit("❌ 402: insufficient balance. Top up at platform.deepseek.com")
    sys.exit(f"❌ Call failed: {type(exc).__name__}: {text[:300]}")

print("✅ Reply:", reply.content)
print("Model used:", reply.response_metadata.get("model_name"))
print("Tokens:", reply.usage_metadata)
