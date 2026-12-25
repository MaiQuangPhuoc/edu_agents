import os
import requests
API_KEY=""

# API_KEY = os.getenv("OPENROUTER_API_KEY")
if not API_KEY:
    raise SystemExit("Chưa có biến OPENROUTER_API_KEY")

r = requests.post(
    "https://openrouter.ai/api/v1/chat/completions",
    headers={"Authorization": f"Bearer {API_KEY}"},
    json={
        "model": "deepseek/deepseek-v4.1-flash-1214",
        # "model": "openai/gpt-6-luna",
        "messages": [{"role": "user", "content": "mệnh đề toán học nghĩa là sao , có các dạng nào , ví dụ rõ ràng"}],
        "max_tokens": 1000,
    },
    timeout=60,
)

if r.ok:
    data = r.json()
    print("Trả lời:", data["choices"][0]["message"]["content"])
    print("Token:", data.get("usage"))
else:
    print("LỖI:", r.status_code, r.text)



# import os

# from openai import OpenAI
# SUBQ_API_KEY = "sxx
# client = OpenAI(
#     api_key=SUBQ_API_KEY,
#     base_url="https://api.subq.ai/v1",
# )

# response = client.responses.create(
#     model="subq-savant-1.5",
#     input="ai là tổng thống mỹ năm 2022?",
# )

# print(response.output_text)