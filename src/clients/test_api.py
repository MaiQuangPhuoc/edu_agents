import os, sys
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from src.configs import env_config
from src.clients.llm import LLMClient

client = LLMClient(model=env_config.plan_model, api_provider=env_config.plan_provider)
print("Client:", env_config.plan_provider, env_config.plan_model)

try:
    r = client._llm.invoke("Ai là tổng thống Mỹ năm 2022? Trả lời ngắn gọn.")
    print("Trả lời:", r.content)
except Exception as e:
    print("LỖI:", type(e).__name__, str(e)[:300])