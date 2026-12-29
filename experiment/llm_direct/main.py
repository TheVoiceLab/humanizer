"""Rewrite Elon.txt to read as much as possible like responses-to-love.txt. Run this file."""
import os
import re
from pathlib import Path

from openai import OpenAI

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "Elon.txt"
TARGET = HERE / "responses-to-love.txt"
MODEL = "DeepSeek-V4-Pro"                 # or "gpt-6-luna", "gpt-6.2-sol"
OUTPUT = HERE / f"elon.simple.{MODEL}.txt"

PROMPT = """Rewrite the SOURCE text so it is written as MUCH as possible like the TARGET text:
its rare-word rate, sentence structure, tone, emotion, and everything else, as close to the
TARGET as possible. Only keep the content ideas of the SOURCE the same.
Return only the rewritten text."""

# Key and endpoint from the same .env the other scripts use.
for line in Path(r"C:\Users\minru\PycharmProjects\hope_in_steps\hope_in_steps\writing\.env").read_text(encoding="utf-8").splitlines():
    m = re.match(r"\s*([A-Z_]+)\s*=\s*(.*)", line)
    if m:
        os.environ.setdefault(m.group(1), m.group(2).strip())

client = OpenAI(base_url=os.environ.get("FOUNDRY_OPENAI_ENDPOINT", "https://asr-research.openai.azure.com/openai/v1/"),
                api_key=os.environ["FOUNDRY_API_KEY"], timeout=600)

response = client.responses.create(
    model=MODEL,
    instructions=PROMPT,
    input=f"TARGET:\n{TARGET.read_text(encoding='utf-8')}\n\nSOURCE:\n{SOURCE.read_text(encoding='utf-8')}",
    max_output_tokens=16000,
)
OUTPUT.write_text(response.output_text, encoding="utf-8")
print(response.output_text)
print(f"\nSaved to {OUTPUT}")
