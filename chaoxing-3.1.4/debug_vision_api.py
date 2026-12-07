import os
import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, ".")

from backend.service import Service, Settings, create_app

directory = tempfile.TemporaryDirectory()
settings = Settings(state_dir=Path(directory.name))
service = Service(settings, client_factory=Mock)
app = create_app(service)
app.config["PROPAGATE_EXCEPTIONS"] = True
client = app.test_client()
headers = {"Authorization": "Bearer " + service.secrets.token}

steps = [
    ("put provider", lambda: client.put("/v1/ai/provider", headers=headers, json={
        "endpoint": "https://api.example.com/v1", "model": "api-text", "protocol": "chat",
        "api_key": os.environ.get("OFFLINE_ANSWER_API_KEY", ""),
    })),
    ("get vision provider", lambda: client.get("/v1/ai/vision-provider", headers=headers)),
    ("put vision provider", lambda: client.put("/v1/ai/vision-provider", headers=headers,
                                               json={"model": "api-vision"})),
    ("vision channel", lambda: client.put("/v1/ai/channel", headers=headers,
                                          json={"channel": "api", "kind": "vision"})),
    ("vision bench", lambda: client.post("/v1/ai/vision-bench", headers=headers,
                                         json={"limit": 6, "mode": "direct"})),
]
for name, step in steps:
    try:
        response = step()
        print(name, "->", response.status_code, str(response.json)[:160])
    except Exception:
        print(name, "-> EXCEPTION")
        traceback.print_exc()
        break
service.close()

